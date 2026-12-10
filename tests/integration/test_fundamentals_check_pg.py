"""실제 Postgres(CI 일회용 DB)에서 fundamentals_check의 네 SQL 상수를 직접 실행해 확인.

- 접속 가드(safe_connect_kwargs)와 그 테스트는 DB 없이 항상 실행한다(test_prices_check_pg.py와 같은 내용).
- DB 테스트는 TEST_DATABASE_URL이 없을 때만 건너뛴다. URL이 있으면 건너뛰는 길이 없다:
  로컬 _test DB가 아니면 실패로 끝난다.
- 실제 fundamentals·ingest_runs는 건드리지 않는다: 연결마다 같은 모양의 임시 표를 만들고
  (기본 search_path에서 pg_temp가 먼저 찾아져 이름만 쓴 표가 임시 표를 가리킨다) 합성 줄만 넣는다.
  ingest_runs 임시 표는 public 시퀀스를 기본값으로 복사하므로 합성 id를 명시하고, 시퀀스 상태가 그대로인지 본다.
- 이 스텝은 run 없이 MARKET_SQL·CONCEPT_SQL·LATEST_SQL·RUNS_SQL을 market_params·runs_params로 실행한다.
"""
import os
import re
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

KST = ZoneInfo("Asia/Seoul")
NY = ZoneInfo("America/New_York")
UTC = timezone.utc
NOW = datetime(2024, 1, 18, 3, 0, tzinfo=UTC)  # KST 1/18 12:00, NY 1/17 22:00
TODAY = {"KR": date(2024, 1, 18), "US": date(2024, 1, 17)}
TZ = {"KR": KST, "US": NY}
DAYS = 7
CODES = {"US": "TEST", "KR": "TEST01"}
VALUE = 1234.5  # 합성 값

# ---- 접속 가드(DB 없이 항상 실행) ----------------------------------------------------

ALLOWED_KEYS = frozenset({"host", "port", "dbname", "user", "password"})
LOCAL_HOSTS = ("localhost", "127.0.0.1")
BLOCKED_ENV = ("PGHOSTADDR", "PGSERVICE", "PGSERVICEFILE", "PGOPTIONS")


def safe_connect_kwargs(url, environ):
    """로컬 _test DB를 가리키는 URL이면 psycopg.connect(**kwargs)에 넘길 사전, 아니면 None."""
    try:
        if not isinstance(url, str) or not url:
            return None
        if any(k in environ for k in BLOCKED_ENV):
            return None
        from psycopg.conninfo import conninfo_to_dict
        d = conninfo_to_dict(url)
        if not set(d) <= ALLOWED_KEYS:
            return None
        host = d.get("host")
        if not isinstance(host, str) or host not in LOCAL_HOSTS:
            return None
        port = d.get("port")
        if not isinstance(port, str) or not re.fullmatch(r"[0-9]{1,5}", port) or not 1 <= int(port) <= 65535:
            return None
        dbname = d.get("dbname")
        if not isinstance(dbname, str) or not dbname.endswith("_test"):
            return None
        return {k: d[k] for k in ALLOWED_KEYS if k in d}
    except Exception:  # noqa: BLE001 — 해석 실패도 거부
        return None


CI_URL = "postgresql://postgres:postgres@localhost:5432/app_test"


def test_safe_connect_ci_url_ok():
    k = safe_connect_kwargs(CI_URL, {})
    assert k is not None and k["port"] == "5432" and k["host"] == "localhost" and k["dbname"] == "app_test"


@pytest.mark.parametrize("url", [
    "postgresql://u:p@localhost/app_test",
    "postgresql://u:p@localhost:5432/app_test?host=db.example.invalid",
    "postgresql://u:p@localhost:5432/app_test?options=-csearch_path%3Dx",
    "postgresql://u:p@db.example.invalid:5432/app_test",
    "postgresql://u:p@localhost:5432/app",
    "",
])
def test_safe_connect_rejects(url):
    assert safe_connect_kwargs(url, {}) is None


@pytest.mark.parametrize("environ", [{"PGHOSTADDR": "192.0.2.1"}, {"PGSERVICE": "x"},
                                     {"PGSERVICEFILE": "x"}, {"PGOPTIONS": "-cx=1"}])
def test_safe_connect_rejects_env(environ):
    assert safe_connect_kwargs(CI_URL, environ) is None


# ---- DB fixture -------------------------------------------------------------------

TABLES = ("fundamentals", "ingest_runs")


def seq_state(c):
    with c.cursor() as cur:
        cur.execute("select pg_get_serial_sequence('public.ingest_runs', 'id')")
        name = cur.fetchone()[0]
        assert name
        cur.execute(f"select last_value, is_called from {name}")
        out = tuple(cur.fetchone())
    c.commit()
    return out


@pytest.fixture
def conn():
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL 없음")
    kwargs = safe_connect_kwargs(url, os.environ)
    if kwargs is None:
        pytest.fail("TEST_DATABASE_URL이 로컬 _test DB가 아님", pytrace=False)
    import psycopg
    c = psycopg.connect(**kwargs)
    try:
        seq_before = seq_state(c)
        with c.cursor() as cur:
            cur.execute("create temp table fundamentals (like public.fundamentals including all)")
            cur.execute("create temp table ingest_runs (like public.ingest_runs including all)")
        c.commit()
        with c.cursor() as cur:
            for name in TABLES:
                cur.execute("select n.nspname from pg_class k join pg_namespace n on n.oid = k.relnamespace "
                            "where k.oid = to_regclass(%s)", (name,))
                assert cur.fetchone()[0].startswith("pg_temp_")
                cur.execute(f"select count(*) from {name}")
                assert cur.fetchone()[0] == 0
        c.commit()
        yield c
        c.rollback()
        assert seq_state(c) == seq_before
    finally:
        c.close()


def _fc():
    from quant.ingest import fundamentals_check as fu
    return fu


def add_fund(conn, market, concept, **over):
    """합성 재무 행. 기본은 그 시장 주 출처의 정상 분기 행."""
    if market == "KR":
        row = {"code": CODES["KR"], "unit": "KRW", "period_start": date(2023, 7, 1), "period_end": date(2023, 9, 30),
               "period_days": 91, "fiscal_period": "2023Q3", "value": VALUE, "filed_date": date(2023, 11, 14),
               "form": "분기보고서", "source": "opendart"}
    else:
        row = {"code": CODES["US"], "unit": "USD", "period_start": date(2023, 7, 1), "period_end": date(2023, 9, 30),
               "period_days": 91, "fiscal_period": "Q3", "value": VALUE, "filed_date": date(2023, 11, 1),
               "form": "10-Q", "source": "sec"}
    row.update(over)
    with conn.cursor() as cur:
        cur.execute("insert into fundamentals (market, code, concept, unit, period_start, period_end, period_days, "
                    "fiscal_period, value, filed_date, form, source) "
                    "values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    (market, row["code"], concept, row["unit"], row["period_start"], row["period_end"],
                     row["period_days"], row["fiscal_period"], row["value"], row["filed_date"], row["form"],
                     row["source"]))
    conn.commit()


def add_kr_shares(conn, **over):
    """store.upsert_kr_shares 꼴: 시작일 없음·끝 날짜 = 접수일·period_days 0."""
    row = {"period_start": None, "period_end": date(2024, 1, 17), "period_days": 0, "fiscal_period": None,
           "filed_date": date(2024, 1, 17), "form": "data.go.kr", "source": "data.go.kr", "unit": "shares",
           "value": 5000.0}
    row.update(over)
    add_fund(conn, "KR", "shares", **row)


def base_rows(conn, markets=("KR", "US"), skip=(), kr_filed=None):
    fu = _fc()
    if "KR" in markets:
        for c in sorted(fu.RULES["KR"]["required_concepts"]):
            if c in skip:
                continue
            over = {} if kr_filed is None else {"filed_date": kr_filed, "period_end": kr_filed - timedelta(days=45),
                                                "period_start": kr_filed - timedelta(days=136)}
            if c in ("equity", "assets"):  # 잔액 항목: 시작일 없음
                over.update(period_start=None, period_days=0)
            add_fund(conn, "KR", c, **over)
        add_kr_shares(conn)
    if "US" in markets:
        units = {"eps_diluted": "USD/shares", "shares": "shares"}
        for c in sorted(fu.RULES["US"]["required_concepts"]):
            if c in skip:
                continue
            over = {"unit": units.get(c, "USD")}
            if c in ("equity", "shares"):
                over.update(period_start=None, period_days=0)
            add_fund(conn, "US", c, **over)


def add_run(conn, id_, source, dataset, started_at, status, finished_at=None):
    with conn.cursor() as cur:
        cur.execute("insert into ingest_runs (id, source, dataset, started_at, finished_at, rows, status) "
                    "values (%s, %s, %s, %s, %s, 0, %s)", (id_, source, dataset, started_at, finished_at, status))
    conn.commit()


def snapshot(conn):
    out = []
    with conn.cursor() as cur:
        for name in TABLES:
            cur.execute(f"select count(*), md5(coalesce(string_agg(t::text, '|' order by t::text), '')) "
                        f"from {name} t")
            out.append(tuple(cur.fetchone()))
    conn.commit()
    return out


def since_of(market):
    return TODAY[market] - timedelta(days=DAYS - 1)


def read_all(conn, market):
    """네 SQL을 실행해 (stats, concept_counts, latest, runs)."""
    fu = _fc()
    today, since = TODAY[market], since_of(market)
    p = fu.market_params(market, today, since)
    since_ts = datetime.combine(since, time(0, 0), tzinfo=TZ[market])
    with conn.cursor() as cur:
        cur.execute(fu.MARKET_SQL, p)
        stats = dict(zip(fu.MARKET_COLUMNS, cur.fetchone()))
        cur.execute(fu.CONCEPT_SQL, p)
        counts = {c: n for c, n in cur.fetchall()}
        cur.execute(fu.LATEST_SQL, p)
        latest = cur.fetchone()[0]
        cur.execute(fu.RUNS_SQL, fu.runs_params(market, since_ts, NOW))
        r = cur.fetchone()
    conn.rollback()
    runs = {"failed": r[0], "total": r[1], "last_at": r[2]}
    return stats, counts, latest, runs


def violations(stats):
    fu = _fc()
    return {k: stats[k] for k in fu.MARKET_COLUMNS[3:]}


def zero_except(**want):
    fu = _fc()
    d = {k: 0 for k in fu.MARKET_COLUMNS[3:]}
    d.update(want)
    return d


def judge_of(market, got):
    stats, counts, latest, runs = got
    return _fc().judge(market, stats, counts, latest, runs, TODAY[market])


# ---- 정상 ------------------------------------------------------------------------

def test_normal_no_violations(conn):
    base_rows(conn)
    before = snapshot(conn)
    for m in ("KR", "US"):
        got = read_all(conn, m)
        stats, counts, latest, runs = got
        assert violations(stats) == zero_except()
        assert stats["codes"] == 1 and stats["total"] > 0
        assert judge_of(m, got) == []
        assert runs == {"failed": 0, "total": 0, "last_at": None}
    assert read_all(conn, "KR")[0]["bad_shares"] == 0
    assert snapshot(conn) == before


# ---- 위반 항목 하나씩 -------------------------------------------------------------

VIOLATIONS = [
    ("future", "KR", "revenue", {"filed_date": date(2024, 1, 19), "period_start": date(2023, 10, 1),
                                 "period_end": date(2023, 12, 31), "period_days": 91}),
    ("after_filed", "KR", "revenue", {"filed_date": date(2023, 12, 15), "period_start": date(2023, 10, 1),
                                      "period_end": date(2023, 12, 31), "period_days": 91}),
    ("bad_period", "KR", "revenue", {"period_start": date(2023, 10, 1), "period_end": date(2023, 10, 1),
                                     "period_days": 0, "filed_date": date(2023, 11, 20)}),
    ("bad_days", "KR", "revenue", {"period_start": date(2023, 10, 1), "period_end": date(2023, 12, 31),
                                   "period_days": 90, "filed_date": date(2024, 1, 10)}),
    ("bad_value", "KR", "revenue", {"value": float("nan"), "period_end": date(2023, 12, 31),
                                    "period_start": date(2023, 10, 1), "filed_date": date(2024, 1, 10)}),
    ("bad_value", "US", "revenue", {"value": float("inf"), "period_end": date(2023, 12, 31),
                                    "period_start": date(2023, 10, 1), "filed_date": date(2024, 1, 10)}),
    ("bad_value", "US", "net_income", {"value": float("-inf"), "period_end": date(2023, 12, 31),
                                       "period_start": date(2023, 10, 1), "filed_date": date(2024, 1, 10)}),
    ("bad_source", "KR", "revenue", {"source": "sec", "period_end": date(2023, 12, 31),
                                     "period_start": date(2023, 10, 1), "filed_date": date(2024, 1, 10)}),
    ("bad_source", "US", "shares", {"source": "data.go.kr", "unit": "shares", "period_start": None,
                                    "period_days": 0, "period_end": date(2024, 1, 10),
                                    "filed_date": date(2024, 1, 10)}),
    ("bad_concept", "KR", "가짜개념X", {}),
    ("bad_concept", "US", "가짜개념X", {}),
    ("bad_unit", "KR", "revenue", {"unit": "USD"}),
    ("bad_code", "KR", "revenue", {"code": "TEST1"}),
]


@pytest.mark.parametrize("col,market,concept,over", VIOLATIONS,
                         ids=[f"{v[0]}-{v[1]}-{i}" for i, v in enumerate(VIOLATIONS)])
def test_each_violation_counts_one(conn, col, market, concept, over):
    base_rows(conn)
    add_fund(conn, market, concept, **over)
    got = read_all(conn, market)
    assert violations(got[0]) == zero_except(**{col: 1})
    assert f"{col} 1" in judge_of(market, got)
    other = "US" if market == "KR" else "KR"
    assert violations(read_all(conn, other)[0]) == zero_except()


def test_bad_value_nan_and_infinity_kr(conn):
    base_rows(conn, markets=("KR",))
    add_fund(conn, "KR", "revenue", value=float("nan"), period_end=date(2023, 12, 31),
             period_start=date(2023, 10, 1), filed_date=date(2024, 1, 10))
    add_fund(conn, "KR", "op_income", value=float("inf"), period_end=date(2023, 12, 31),
             period_start=date(2023, 10, 1), filed_date=date(2024, 1, 10))
    assert violations(read_all(conn, "KR")[0]) == zero_except(bad_value=2)


# ---- 상장주식수 시점 규칙 ----------------------------------------------------------

SHARES_BAD = [
    # (가) 시작일 있고 period_days 일치, 끝 = 접수일 → 일반 검사로는 못 잡음
    ({"period_start": date(2024, 1, 10), "period_end": date(2024, 1, 16), "period_days": 6,
      "filed_date": date(2024, 1, 16)}, {"bad_shares": 1}),
    # (나) 끝 날짜가 접수일보다 하루 이름 → 일반 검사로는 못 잡음
    ({"period_start": None, "period_end": date(2024, 1, 15), "period_days": 0,
      "filed_date": date(2024, 1, 16)}, {"bad_shares": 1}),
    # (다) period_days 1 → bad_days도 함께 잡힘
    ({"period_start": None, "period_end": date(2024, 1, 16), "period_days": 1,
      "filed_date": date(2024, 1, 16)}, {"bad_shares": 1, "bad_days": 1}),
]


@pytest.mark.parametrize("over,want", SHARES_BAD, ids=["start_set", "end_before_filed", "days_nonzero"])
def test_shares_point_rule(conn, over, want):
    base_rows(conn, markets=("KR",))
    add_kr_shares(conn, **over)
    stats = read_all(conn, "KR")[0]
    assert violations(stats) == zero_except(**want)
    assert stats["after_filed"] == 0 and stats["bad_period"] == 0
    assert "bad_shares 1" in judge_of("KR", read_all(conn, "KR"))


# ---- 개념 없음·멈춤 ---------------------------------------------------------------

def test_missing_net_income(conn):
    base_rows(conn, markets=("KR",), skip=("net_income",))
    got = read_all(conn, "KR")
    assert "net_income" not in got[1]
    assert judge_of("KR", got) == ["개념 없음(net_income)"]


def test_net_income_only_future(conn):
    base_rows(conn, markets=("KR",), skip=("net_income",))
    add_fund(conn, "KR", "net_income", filed_date=date(2024, 1, 20), period_start=date(2023, 10, 1),
             period_end=date(2023, 12, 31), period_days=91)
    got = read_all(conn, "KR")
    assert violations(got[0]) == zero_except(future=1)
    assert "net_income" not in got[1]
    assert judge_of("KR", got) == ["future 1", "개념 없음(net_income)"]


def test_shares_rows_separate_from_concepts_and_latest(conn):
    old = date(2023, 6, 1)
    base_rows(conn, markets=("KR",), kr_filed=old)  # shares 행만 최근(2024-01-17)
    got = read_all(conn, "KR")
    stats, counts, latest, _ = got
    assert violations(stats) == zero_except()
    assert "shares" not in counts and set(counts) == _fc().RULES["KR"]["required_concepts"]
    assert latest == old
    gap = (TODAY["KR"] - old).days
    assert judge_of("KR", got) == [f"멈춤(마지막 접수일 {old.isoformat()}, {gap}일)"]


# ---- 수집 기록 --------------------------------------------------------------------

def test_runs_by_source_only(conn):
    base_rows(conn)
    kr_in = datetime(2024, 1, 16, 9, 0, tzinfo=KST)
    us_in = datetime(2024, 1, 16, 9, 0, tzinfo=NY)
    old = datetime(2023, 12, 1, 9, 0, tzinfo=UTC)
    add_run(conn, 990001, "opendart", "2024Q1 1/3", kr_in, "failed", kr_in + timedelta(minutes=5))
    add_run(conn, 990002, "opendart", "2024Q1 2/3", kr_in, "success", kr_in + timedelta(minutes=7))
    add_run(conn, 990003, "opendart_filings", "filings", kr_in, "failed")
    add_run(conn, 990004, "opendart", "2023Q4 1/3", old, "failed")
    add_run(conn, 990005, "data.go.kr", "prices", kr_in, "failed")
    add_run(conn, 990006, "sec", "TEST", us_in, "failed", us_in + timedelta(minutes=1))
    add_run(conn, 990007, "sec_filings", "filings", us_in, "failed")
    add_run(conn, 990008, "sec", "TEST", old, "failed")
    kr = read_all(conn, "KR")
    assert kr[3]["failed"] == 1 and kr[3]["total"] == 2
    assert kr[3]["last_at"] == kr_in + timedelta(minutes=7)
    assert judge_of("KR", kr) == ["최근 수집 실패 1건"]
    us = read_all(conn, "US")
    assert us[3]["failed"] == 1 and us[3]["total"] == 1
    assert judge_of("US", us) == ["최근 수집 실패 1건"]
