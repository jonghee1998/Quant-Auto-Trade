"""실제 Postgres(CI 일회용 DB)에서 prices_check.run 확인.

- 접속 가드(safe_connect_kwargs)와 그 테스트는 DB 없이 항상 실행한다.
- DB 테스트는 TEST_DATABASE_URL이 없을 때만 건너뛴다(npm test가 이 폴더를 URL 없이 수집한다).
  URL이 있으면 건너뛰는 길이 없다: 로컬 _test DB가 아니면 실패로 끝난다.
- 실제 instruments·prices_daily·ingest_runs는 건드리지 않는다: 연결마다 같은 모양의 임시 표를 만들고
  (기본 search_path에서 pg_temp가 먼저 찾아져 이름만 쓴 표가 임시 표를 가리킨다) 합성 줄만 넣는다.
  임시 표는 public 시퀀스를 기본값으로 복사하므로 모든 삽입에 합성 id를 명시하고, 시퀀스 상태가 그대로인지 본다.
- run은 항상 ProxyConn으로 부르고 실행된 SQL·commit 호출을 기록해 읽기 전용임을 확인한다.
"""
import os
import re
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

KST = ZoneInfo("Asia/Seoul")
NY = ZoneInfo("America/New_York")
UTC = timezone.utc
NOW = datetime(2024, 1, 18, 3, 0, tzinfo=UTC)  # KST 1/18(목) 12:00, NY 1/17(수) 22:00
KR_TODAY = date(2024, 1, 18)
US_TODAY = date(2024, 1, 17)

IDS = {"US": 9001, "KR": 9002}
CODES = {"US": "TEST", "KR": "TEST01"}
NAMES = {"US": "가짜종목US", "KR": "가짜종목A"}
SOURCES = {"US": "tiingo", "KR": "data.go.kr"}
# 합성 가격(출력에 나오면 안 되는 문자열로 고른 값)
PRICE = {"open": 1230.25, "high": 1240.75, "low": 1220.125, "close": 1234.5, "adj_factor": 1.0, "volume": 98765.0}
PRICE_TEXTS = ("1230.25", "1240.75", "1220.125", "1234.5", "98765", "1111.5", "1333.5")
D12 = date(2024, 1, 12)  # 두 시장 모두 거래일(금), base_rows에 없는 날짜

# ---- 접속 가드(DB 없이 항상 실행) ----------------------------------------------------

ALLOWED_KEYS = frozenset({"host", "port", "dbname", "user", "password"})
LOCAL_HOSTS = ("localhost", "127.0.0.1")
# libpq가 이 환경변수로 접속 대상을 바꿀 수 있다. (PGPORT는 URL 포트를 명시적으로 넘기므로 무시된다.)
BLOCKED_ENV = ("PGHOSTADDR", "PGSERVICE", "PGSERVICEFILE", "PGOPTIONS")


def safe_connect_kwargs(url, environ):
    """로컬 _test DB를 가리키는 URL이면 psycopg.connect(**kwargs)에 넘길 사전, 아니면 None."""
    try:
        if not isinstance(url, str) or not url:
            return None
        if any(k in environ for k in BLOCKED_ENV):
            return None
        from psycopg.conninfo import conninfo_to_dict
        d = conninfo_to_dict(url)  # libpq와 같은 해석(쿼리 문자열의 연결 옵션까지 드러남)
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
    assert k is not None
    assert set(k) <= ALLOWED_KEYS
    assert k["port"] == "5432" and k["host"] == "localhost" and k["dbname"] == "app_test"


def test_safe_connect_pgport_does_not_change_port():
    k = safe_connect_kwargs(CI_URL, {"PGPORT": "6543"})
    assert k is not None and k["port"] == "5432"


@pytest.mark.parametrize("url", [
    "postgresql://u:p@localhost/app_test",
    "postgresql://u:p@localhost:abc/app_test",
    "postgresql://u:p@localhost:0/app_test",
    "postgresql://u:p@localhost:5432/app_test?host=db.example.invalid",
    "postgresql://u:p@localhost:5432/app_test?hostaddr=192.0.2.1",
    "postgresql://u:p@localhost:5432/app_test?dbname=prod",
    "postgresql://u:p@localhost:5432/app_test?service=x",
    "postgresql://u:p@localhost:5432/app_test?options=-csearch_path%3Dx",
    "postgresql://u:p@localhost:5432/app_test?sslmode=disable",
    "postgresql://u:p@db.example.invalid:5432/app_test",
    "postgresql://u:p@localhost,db.example.invalid:5432/app_test",
    "postgresql://u:p@localhost:5432/app",
    "postgresql://u:p@:5432/app_test",
    "postgresql://u:p@%2Ftmp:5432/app_test",
    "",
    "not a url = =",
])
def test_safe_connect_rejects(url):
    assert safe_connect_kwargs(url, {}) is None


@pytest.mark.parametrize("environ", [{"PGHOSTADDR": "192.0.2.1"}, {"PGSERVICE": "x"},
                                     {"PGSERVICEFILE": "x"}, {"PGOPTIONS": "-cx=1"}])
def test_safe_connect_rejects_env(environ):
    assert safe_connect_kwargs(CI_URL, environ) is None


def test_now_local_today():
    from quant.ingest.prices_check import local_today
    assert local_today("KR", NOW) == KR_TODAY
    assert local_today("US", NOW) == US_TODAY


# ---- DB fixture -------------------------------------------------------------------

TABLES = ("instruments", "prices_daily", "ingest_runs")


def seq_state(c):
    out = []
    with c.cursor() as cur:
        for t in ("public.instruments", "public.ingest_runs"):
            cur.execute("select pg_get_serial_sequence(%s, 'id')", (t,))
            name = cur.fetchone()[0]
            assert name
            cur.execute(f"select last_value, is_called from {name}")
            out.append(tuple(cur.fetchone()))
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
            cur.execute("create temp table instruments (like public.instruments including all)")
            cur.execute("create temp table prices_daily (like public.prices_daily including all)")
            cur.execute("create temp table ingest_runs (like public.ingest_runs including all)")
        c.commit()  # rollback 뒤에도 임시 표가 남게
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


def add_instruments(conn, markets=("KR", "US")):
    with conn.cursor() as cur:
        for m in markets:
            cur.execute("insert into instruments (id, market, code, name, kind) values (%s, %s, %s, %s, 'stock')",
                        (IDS[m], m, CODES[m], NAMES[m]))
    conn.commit()


def add_price(conn, market, d, **over):
    row = dict(PRICE, source=SOURCES[market])
    row.update(over)
    with conn.cursor() as cur:
        cur.execute("insert into prices_daily (instrument_id, date, open, high, low, close, adj_factor, volume, source) "
                    "values (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    (IDS[market], d, row["open"], row["high"], row["low"], row["close"], row["adj_factor"],
                     row["volume"], row["source"]))
    conn.commit()


def add_run(conn, id_, source, dataset, started_at, status, finished_at=None):
    with conn.cursor() as cur:
        cur.execute("insert into ingest_runs (id, source, dataset, started_at, finished_at, rows, status) "
                    "values (%s, %s, %s, %s, %s, 0, %s)", (id_, source, dataset, started_at, finished_at, status))
    conn.commit()


def base_rows(conn, markets=("KR", "US")):
    """정상 기준 행. 허용된 null(KR 1/16)과 거래량 0(US 1/17)을 포함한다."""
    add_instruments(conn)
    if "KR" in markets:
        add_price(conn, "KR", date(2024, 1, 15))
        add_price(conn, "KR", date(2024, 1, 16), open=None, high=None, low=None, volume=None)
        add_price(conn, "KR", date(2024, 1, 17))
        add_price(conn, "KR", date(2024, 1, 18))
    if "US" in markets:
        add_price(conn, "US", date(2024, 1, 16))
        add_price(conn, "US", date(2024, 1, 17), volume=0.0)


def snapshot(conn):
    """세 표의 건수와 내용 해시(정렬 후)."""
    out = []
    with conn.cursor() as cur:
        for name in TABLES:
            cur.execute(f"select count(*), md5(coalesce(string_agg(t::text, '|' order by t::text), '')) "
                        f"from {name} t")
            out.append(tuple(cur.fetchone()))
    conn.commit()
    return out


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
        return self.real.execute(sql, params)

    def fetchone(self):
        return self.real.fetchone()

    def fetchall(self):
        return self.real.fetchall()


class ProxyConn:
    """실행된 SQL과 commit 호출을 기록한다. commit은 기록 뒤 AssertionError를 던진다."""

    def __init__(self, real):
        self.real = real
        self.sqls: list = []
        self.commits = 0
        self.rollbacks = 0

    def cursor(self):
        return ProxyCursor(self, self.real.cursor())

    def rollback(self):
        self.rollbacks += 1
        self.real.rollback()

    def commit(self):  # run은 부르지 않아야 한다
        self.commits += 1
        raise AssertionError("commit 호출")


def check(conn, markets=("KR", "US"), days=7):
    """run을 ProxyConn으로 부르고 읽기 전용·출력 비공개를 확인한 뒤 (결과, 출력 줄)을 돌려준다."""
    from quant.ingest import prices_check as pc
    before = snapshot(conn)
    proxy = ProxyConn(conn)
    lines: list[str] = []
    res = pc.run(proxy, markets=markets, days=days, now=NOW, out=lines.append)
    assert proxy.commits == 0
    assert proxy.rollbacks == 0
    allowed = (pc.MARKET_SQL, pc.DATES_SQL, pc.RUNS_SQL)
    assert all(any(s is a or s == a for a in allowed) for s in proxy.sqls)
    for a in allowed:
        assert sum(1 for s in proxy.sqls if s is a or s == a) == len(markets)
    assert len(proxy.sqls) == 3 * len(markets)
    for ps in res["problems"].values():
        assert not any(p.startswith("점검 실패") for p in ps)
    conn.rollback()
    assert snapshot(conn) == before
    text = "\n".join(lines)
    banned = ["TEST", "가짜종목", "NaN", "inf", "Infinity", "postgresql://", *PRICE_TEXTS]
    url = os.environ.get("TEST_DATABASE_URL")
    if url:
        banned.append(url)
    for bad in banned:
        assert bad not in text
    return res, lines


# ---- (a) 정상 기준 -----------------------------------------------------------------

def test_a_base_rows_ok(conn):
    base_rows(conn)
    res, lines = check(conn)
    assert res["ok"] == 2 and res["problem"] == 0
    assert res["problems"] == {"KR": [], "US": []}
    assert lines[0] == ("KR prices: 종목 1개, 전체 4행, 최근 7일 4행, 마지막 거래일 2024-01-18(평일 0일 전), "
                        "최근 수집 0회 중 실패 0 → 정상")
    assert lines[1] == ("US prices: 종목 1개, 전체 2행, 최근 7일 2행, 마지막 거래일 2024-01-17(평일 0일 전), "
                        "최근 수집 0회 중 실패 0 → 정상")
    assert lines[2] == "합계: 정상 2, 점검 0"


# ---- (b)·(b2) 행 하나씩 더하기 -------------------------------------------------------

VARIANTS = [
    ("bad_hl", "KR", D12, {"high": 1111.5, "low": 1333.5}, ["bad_hl 1"]),
    ("close_zero", "US", D12, {"close": 0.0}, ["bad_price 1"]),
    ("adj_zero", "KR", D12, {"adj_factor": 0.0}, ["bad_adj 1"]),
    ("volume_negative", "US", D12, {"volume": -1.0}, ["bad_volume 1"]),
    ("bad_source", "KR", D12, {"source": "other"}, ["bad_source 1"]),
    ("weekend", "KR", date(2024, 1, 13), {}, ["weekend 1"]),
    ("us_holiday", "US", date(2024, 1, 15), {}, ["휴장일 1일(첫날 2024-01-15)"]),
    ("us_future", "US", date(2024, 1, 18), {}, ["future 1"]),
    ("kr_future", "KR", date(2024, 1, 19), {}, ["future 1"]),
    # 비유한 값(NaN은 모든 수보다 크게, +무한대는 0보다 크게 비교된다)
    ("close_nan", "KR", D12, {"close": float('nan')}, ["bad_price 1"]),
    ("high_pos_inf", "US", D12, {"high": float('inf')}, ["bad_price 1"]),  # low는 정상 → bad_hl 아님
    ("open_neg_inf", "KR", D12, {"open": float('-inf')}, ["bad_price 1"]),
    ("adj_nan", "US", D12, {"adj_factor": float('nan')}, ["bad_adj 1"]),
    ("adj_pos_inf", "KR", D12, {"adj_factor": float('inf')}, ["bad_adj 1"]),
    ("volume_nan", "US", D12, {"volume": float('nan')}, ["bad_volume 1"]),
    ("volume_pos_inf", "KR", D12, {"volume": float('inf')}, ["bad_volume 1"]),
]


@pytest.mark.parametrize("market,d,over,expected", [v[1:] for v in VARIANTS], ids=[v[0] for v in VARIANTS])
def test_b_one_bad_row(conn, market, d, over, expected):
    base_rows(conn)
    add_price(conn, market, d, **over)
    res, _ = check(conn)
    other = "US" if market == "KR" else "KR"
    assert res["problems"][market] == expected
    assert res["problems"][other] == []
    assert res["ok"] == 1 and res["problem"] == 1


# ---- (c) 최근 구간 밖 휴장일 ---------------------------------------------------------

def test_c_old_holiday_counts(conn):
    base_rows(conn)
    add_price(conn, "US", date(2024, 1, 1))
    res, lines = check(conn)
    assert res["problems"]["US"] == ["휴장일 1일(첫날 2024-01-01)"]
    assert res["problems"]["KR"] == []
    assert lines[1].startswith("US prices: 종목 1개, 전체 3행, 최근 7일 2행, ")


# ---- (d) 달력 밖 --------------------------------------------------------------------

def test_d_out_of_calendar_is_note_only(conn):
    from quant.kr_calendar import KR_MIN_YEAR
    d = date(KR_MIN_YEAR - 1, 12, 1)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    base_rows(conn)
    add_price(conn, "KR", d)
    res, lines = check(conn)
    assert res["problems"] == {"KR": [], "US": []}
    assert lines[0].endswith("→ 정상 (참고: 달력 밖 1일)")
    assert "달력 밖" not in lines[1]


# ---- (e)·(e2) 멈춤 ------------------------------------------------------------------

def weekdays_before(today, n):
    """weekdays_after(d, today) == n인 가장 늦은 평일 d."""
    from quant.ingest.filings_check import weekdays_after
    d = today
    while d.weekday() >= 5 or weekdays_after(d, today) < n:
        d -= timedelta(days=1)
    return d


def test_e_stale_four_weekdays(conn):
    kr, us = weekdays_before(KR_TODAY, 4), weekdays_before(US_TODAY, 4)
    assert (kr, us) == (date(2024, 1, 12), date(2024, 1, 11))
    add_instruments(conn)
    add_price(conn, "KR", kr)
    add_price(conn, "US", us)
    res, _ = check(conn)
    assert res["problems"]["KR"] == ["멈춤(마지막 날짜 2024-01-12, 평일 4일)"]
    assert res["problems"]["US"] == ["멈춤(마지막 날짜 2024-01-11, 평일 4일)"]


def test_e_three_weekdays_is_ok(conn):
    kr, us = weekdays_before(KR_TODAY, 3), weekdays_before(US_TODAY, 3)
    assert (kr, us) == (date(2024, 1, 15), date(2024, 1, 12))
    add_instruments(conn)
    add_price(conn, "KR", kr)
    add_price(conn, "US", us)
    res, _ = check(conn)
    assert res["problems"] == {"KR": [], "US": []}


def test_e2_weekend_row_does_not_hide_stale(conn):
    base_rows(conn, markets=("US",))
    add_price(conn, "KR", weekdays_before(KR_TODAY, 4))
    add_price(conn, "KR", date(2024, 1, 13))
    res, _ = check(conn)
    assert res["problems"]["KR"] == ["weekend 1", "멈춤(마지막 날짜 2024-01-12, 평일 4일)"]
    assert res["problems"]["US"] == []


# ---- (f)·(g) 수집 기록 ---------------------------------------------------------------

def test_f_run_window_bounds(conn):
    base_rows(conn)
    since_ts = datetime.combine(US_TODAY - timedelta(days=6), time(0, 0), tzinfo=NY)
    one = timedelta(seconds=1)
    add_run(conn, 9101, "tiingo", "TEST", since_ts - one, "failed")
    add_run(conn, 9102, "tiingo", "TEST", since_ts, "failed")
    add_run(conn, 9103, "tiingo", "TEST", NOW, "failed")
    add_run(conn, 9104, "tiingo", "TEST", NOW + one, "failed")
    res, lines = check(conn)
    assert res["problems"]["US"] == ["최근 수집 실패 2건"]
    assert res["problems"]["KR"] == []
    assert "최근 수집 2회 중 실패 2" in lines[1]


def test_g_no_rows_and_failed_run(conn):
    base_rows(conn, markets=("US",))
    add_run(conn, 9201, "data.go.kr", "stock:2024-01-18", NOW - timedelta(hours=1), "failed",
            finished_at=NOW - timedelta(minutes=50))
    res, lines = check(conn)
    assert res["problems"]["KR"] == ["행 없음", "최근 수집 실패 1건"]
    assert res["problems"]["US"] == []
    assert lines[0] == ("KR prices: 종목 0개, 전체 0행, 최근 7일 0행, 마지막 거래일 없음, "
                        "최근 수집 1회 중 실패 1 → 점검: 행 없음 · 최근 수집 실패 1건")


# ---- (h) 읽기 전용(여러 줄이 든 상태에서 건수·해시·SQL 기록) ---------------------------

def test_h_read_only_with_data(conn):
    base_rows(conn)
    add_price(conn, "KR", D12, close=float('nan'))
    add_run(conn, 9301, "tiingo", "TEST", NOW - timedelta(hours=2), "success", finished_at=NOW - timedelta(hours=1))
    before = snapshot(conn)
    assert [n for n, _ in before] == [2, 7, 1]
    res, _ = check(conn, days=30)
    assert res["problems"]["KR"] == ["bad_price 1"]
    assert snapshot(conn) == before
