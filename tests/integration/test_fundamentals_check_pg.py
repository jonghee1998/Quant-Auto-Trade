"""실제 Postgres(CI 일회용 DB)에서 fundamentals_check의 네 SQL 상수를 직접 실행해 확인.

- 접속 가드(safe_connect_kwargs)와 그 테스트는 DB 없이 항상 실행한다(test_prices_check_pg.py와 같은 내용).
- DB 테스트는 TEST_DATABASE_URL이 없을 때만 건너뛴다. URL이 있으면 건너뛰는 길이 없다:
  로컬 _test DB가 아니면 실패로 끝난다.
- 실제 fundamentals·ingest_runs는 건드리지 않는다: 연결마다 같은 모양의 임시 표를 만들고
  (기본 search_path에서 pg_temp가 먼저 찾아져 이름만 쓴 표가 임시 표를 가리킨다) 합성 줄만 넣는다.
  ingest_runs 임시 표는 public 시퀀스를 기본값으로 복사하므로 합성 id를 명시하고, 시퀀스 상태가 그대로인지 본다.
- 위반 항목 테스트는 run 없이 MARKET_SQL·CONCEPT_SQL·LATEST_SQL·RUNS_SQL을 market_params·runs_params로 실행한다.
- run 테스트는 ProxyConn으로 부르고 실행된 SQL(SNAPSHOT_SQL과 select뿐)·commit 0회·rollback 횟수를 기록한다.
  run이 시장마다 rollback하므로 합성 행은 run 전에 commit한다.
- 스냅샷 테스트만 임시 표 대신(임시 표는 다른 연결에서 안 보임) 테스트마다 고유 스키마를 만들고 두 연결의
  search_path를 그 스키마로 둔다. public 표는 읽지도 쓰지도 않고 끝나면 스키마를 drop한다.
"""
import os
import re
import secrets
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


# ---- run (ProxyConn) ---------------------------------------------------------------

class ProxyCursor:
    def __init__(self, owner, real):
        self.owner = owner
        self.real = real

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.real.close()
        return False

    def execute(self, sql, params=None):
        self.owner.sqls.append(sql)
        r = self.real.execute(sql, params)
        hook = self.owner.after_market_sql
        if hook is not None and sql == _fc().MARKET_SQL and (params or {}).get("market") == "KR":
            self.owner.after_market_sql = None
            hook()
        return r

    def fetchone(self):
        return self.real.fetchone()

    def fetchall(self):
        return self.real.fetchall()


class ProxyConn:
    """실행된 SQL·commit·rollback을 기록한다. rollback은 실제 연결로 넘기고, commit은 기록 뒤 AssertionError."""

    def __init__(self, real, after_market_sql=None):
        self.real = real
        self.sqls: list = []
        self.commits = 0
        self.rollbacks = 0
        self.after_market_sql = after_market_sql

    def cursor(self):
        return ProxyCursor(self, self.real.cursor())

    def rollback(self):
        self.rollbacks += 1
        self.real.rollback()

    def commit(self):  # run은 부르지 않아야 한다
        self.commits += 1
        raise AssertionError("commit 호출")


BANNED_TEXT = ("TEST", "1234.5", "5000", "NaN", "inf", "Infinity", "postgres://", "postgresql://")


def check_run(conn, after_market_sql=None):
    """run을 ProxyConn으로 부르고 읽기 전용·출력 비공개를 확인한 뒤 (결과, 출력 줄, proxy)."""
    fu = _fc()
    proxy = ProxyConn(conn, after_market_sql)
    lines: list[str] = []
    res = fu.run(proxy, days=DAYS, now=NOW, out=lines.append)
    assert proxy.commits == 0
    assert proxy.rollbacks == 2 * len(fu.MARKETS)
    allowed = (fu.SNAPSHOT_SQL, fu.MARKET_SQL, fu.CONCEPT_SQL, fu.LATEST_SQL, fu.RUNS_SQL)
    assert proxy.sqls == list(allowed) * len(fu.MARKETS)
    for s in proxy.sqls:
        assert s == fu.SNAPSHOT_SQL or s.strip().lower().startswith("select")
    for ps in res["problems"].values():
        assert not any(p.startswith("점검 실패") for p in ps)
    text = "\n".join(lines)
    banned = list(BANNED_TEXT)
    url = os.environ.get("TEST_DATABASE_URL")
    if url:
        banned.append(url)
    for bad in banned:
        assert bad not in text
    return res, lines, proxy


def test_run_normal_both_markets(conn):
    base_rows(conn)
    before = snapshot(conn)
    res, lines, _ = check_run(conn)
    assert res == {"ok": 2, "problem": 0, "problems": {"KR": [], "US": []}}
    kr = [x for x in lines if x.startswith("KR fundamentals:")]
    us = [x for x in lines if x.startswith("US fundamentals:")]
    assert len(kr) == 1 and kr[0].endswith("→ 정상")
    assert len(us) == 1 and us[0].endswith("→ 정상")
    assert lines[-1] == "합계: 정상 2, 점검 0"
    conn.rollback()
    assert snapshot(conn) == before


def test_run_kr_future_violation(conn):
    base_rows(conn)
    add_fund(conn, "KR", "revenue", filed_date=date(2024, 1, 19), period_start=date(2023, 10, 1),
             period_end=date(2023, 12, 31), period_days=91)
    before = snapshot(conn)
    res, lines, _ = check_run(conn)
    assert res["ok"] == 1 and res["problem"] == 1
    assert "future 1" in res["problems"]["KR"]
    assert res["problems"]["US"] == []
    kr = [x for x in lines if x.startswith("KR fundamentals:")]
    us = [x for x in lines if x.startswith("US fundamentals:")]
    assert len(kr) == 1 and "→ 점검:" in kr[0] and "future 1" in kr[0]
    assert len(us) == 1 and us[0].endswith("→ 정상")
    assert lines[-1] == "합계: 정상 1, 점검 1"
    conn.rollback()
    assert snapshot(conn) == before


# ---- 시장별 한 스냅샷(두 연결, 고유 스키마) -------------------------------------------

@pytest.fixture
def schema_conns():
    """(점검 연결, 쓰기 연결). 둘 다 search_path를 테스트 전용 스키마 하나로 둔다."""
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL 없음")
    kwargs = safe_connect_kwargs(url, os.environ)
    if kwargs is None:
        pytest.fail("TEST_DATABASE_URL이 로컬 _test DB가 아님", pytrace=False)
    import psycopg
    from psycopg import sql

    name = f"fc_snap_{secrets.token_hex(6)}"
    ident = sql.Identifier(name)
    writer = psycopg.connect(**kwargs)
    reader = None
    try:
        seq_before = seq_state(writer)
        with writer.cursor() as cur:
            cur.execute(sql.SQL("create schema {}").format(ident))
            for t in TABLES:
                cur.execute(sql.SQL("create table {}.{} (like public.{} including all)").format(
                    ident, sql.Identifier(t), sql.Identifier(t)))
        writer.commit()
        reader = psycopg.connect(**kwargs)
        for c in (writer, reader):
            with c.cursor() as cur:
                cur.execute(sql.SQL("set search_path to {}").format(ident))
                for t in TABLES:
                    cur.execute("select n.nspname from pg_class k join pg_namespace n on n.oid = k.relnamespace "
                                "where k.oid = to_regclass(%s)", (t,))
                    assert cur.fetchone()[0] == name
                    cur.execute(sql.SQL("select count(*) from {}").format(sql.Identifier(t)))
                    assert cur.fetchone()[0] == 0
            c.commit()
        yield reader, writer
        reader.rollback()
        writer.rollback()
        assert seq_state(writer) == seq_before
    finally:
        if reader is not None:
            reader.close()
        try:
            writer.rollback()
            with writer.cursor() as cur:
                cur.execute(sql.SQL("drop schema if exists {} cascade").format(ident))
            writer.commit()
        finally:
            writer.close()


def test_run_snapshot_ignores_commit_after_market_sql(schema_conns):
    reader, writer = schema_conns
    fu = _fc()
    base_rows(writer, markets=("US",))
    kr_today = TODAY["KR"]
    fired = []

    def commit_kr_rows():
        for c in sorted(fu.RULES["KR"]["required_concepts"]):
            over = {"filed_date": kr_today, "period_end": kr_today - timedelta(days=18),
                    "period_start": kr_today - timedelta(days=109), "period_days": 91}
            if c in ("equity", "assets"):
                over.update(period_start=None, period_days=0)
            add_fund(writer, "KR", c, **over)
        add_kr_shares(writer, period_end=kr_today, filed_date=kr_today)
        started = datetime(2024, 1, 18, 9, 0, tzinfo=KST)
        add_run(writer, 990101, "opendart", "2024Q1 1/1", started, "failed", started + timedelta(minutes=1))
        fired.append(True)

    res, lines, _ = check_run(reader, after_market_sql=commit_kr_rows)
    assert fired == [True]
    assert res["problems"]["KR"] == ["행 없음"]
    assert res["problems"]["US"] == []
    assert res["ok"] == 1 and res["problem"] == 1
    (kr,) = [x for x in lines if x.startswith("KR fundamentals:")]
    assert "종목 0개" in kr and "전체 0행" in kr and "최근 7일 접수 0행" in kr
    assert "마지막 접수일 없음" in kr
    for c in sorted(fu.RULES["KR"]["required_concepts"]):
        assert f"{c} 0" in kr
    assert "최근 수집 0회 중 실패 0" in kr
    assert kr.endswith("→ 점검: 행 없음")
    assert lines[-1] == "합계: 정상 1, 점검 1"
    # run 뒤 새 트랜잭션에서는 커밋된 행이 보인다(훅이 실제로 커밋했음)
    reader.rollback()
    with reader.cursor() as cur:
        cur.execute("select count(*) from fundamentals where market = 'KR'")
        assert cur.fetchone()[0] == len(fu.RULES["KR"]["required_concepts"]) + 1
        cur.execute("select count(*) from ingest_runs where source = 'opendart' and status = 'failed'")
        assert cur.fetchone()[0] == 1
    reader.rollback()
