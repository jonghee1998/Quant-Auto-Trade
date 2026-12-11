"""실제 Postgres(CI 일회용 DB)에서 coverage_check.run 확인(가짜 대상·합성 날짜만).

- 접속 가드(safe_connect_kwargs)와 그 테스트는 DB 없이 항상 실행한다(test_prices_check_pg.py와 같은 내용).
- DB 테스트는 TEST_DATABASE_URL이 없을 때만 건너뛴다. URL이 있으면 로컬 _test DB가 아니면 실패로 끝난다.
- 실제 instruments·prices_daily는 건드리지 않는다: 연결마다 같은 모양의 임시 표를 만들고(이름만 쓴 표가
  pg_temp를 먼저 가리킨다) 합성 줄만 넣는다. id는 직접 넣어 public 시퀀스를 건드리지 않는다.
- run은 항상 ProxyConn으로 부르고 실행된 SQL·commit 호출을 기록해 읽기 전용임을 확인한다.
- 휴장일은 하드코딩하지 않고 coverage_check.confirmed_holidays·is_us_session으로 고른다.
"""
import os
import re
from datetime import date, datetime, timedelta, timezone

import pytest

UTC = timezone.utc
NOW = datetime(2027, 1, 20, 17, 0, tzinfo=UTC)  # NY 2027-01-20(수) 12:00, KST 1/21(목) 02:00
US_TODAY = date(2027, 1, 20)
KR_TODAY = date(2027, 1, 21)
OLD_VALID = date(2024, 1, 17)  # 회귀 사례의 유효 평일(아래에서 is_us_session으로 확인)

IDS = {"TEST01": 9101, "TEST02": 9102, "ZZOTHER": 9103, "TESTIDX": 9104}
MARKET_OF = {"TEST01": "US", "TEST02": "US", "ZZOTHER": "US", "TESTIDX": "KR"}
NAME = "가짜종목A"
PRICE = 1234.5
PRICE_TEXTS = ("1234.5", "98765")
US2 = {"US": ("TEST01", "TEST02")}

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


def test_now_local_today():
    from quant.ingest.coverage_check import local_today
    assert local_today("US", NOW) == US_TODAY and local_today("KR", NOW) == KR_TODAY


# ---- 날짜 도우미(달력 함수로 계산) --------------------------------------------------------

def us_session(d: date) -> bool:
    from quant.market_calendar import is_us_session
    return d.weekday() < 5 and is_us_session(d)


def session_on_or_before(d: date) -> date:
    while not us_session(d):
        d -= timedelta(days=1)
    return d


def wd(a: date, b: date) -> int:
    from quant.ingest.filings_check import weekdays_after
    return weekdays_after(a, b)


# ---- DB fixture -------------------------------------------------------------------

TABLES = ("instruments", "prices_daily")


def seq_state(c):
    with c.cursor() as cur:
        cur.execute("select pg_get_serial_sequence('public.instruments', 'id')")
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
        assert c.autocommit is False
        seq_before = seq_state(c)
        with c.cursor() as cur:
            cur.execute("create temp table instruments (like public.instruments including all)")
            cur.execute("create temp table prices_daily (like public.prices_daily including all)")
        c.commit()
        with c.cursor() as cur:
            for name in TABLES:
                cur.execute("select n.nspname from pg_class k join pg_namespace n on n.oid = k.relnamespace "
                            "where k.oid = to_regclass(%s)", (name,))
                assert cur.fetchone()[0].startswith("pg_temp_")
                cur.execute(f"select count(*) from {name}")
                assert cur.fetchone()[0] == 0
        c.commit()
        with c.cursor() as cur:
            for code, id_ in IDS.items():
                kind = "index" if MARKET_OF[code] == "KR" else "stock"
                cur.execute("insert into instruments (id, market, code, name, kind) values (%s, %s, %s, %s, %s)",
                            (id_, MARKET_OF[code], code, NAME, kind))
        c.commit()
        yield c
        c.rollback()
        assert seq_state(c) == seq_before
    finally:
        c.close()


def add(conn, code, *days):
    src = "data.go.kr" if MARKET_OF[code] == "KR" else "tiingo"
    with conn.cursor() as cur:
        for d in days:
            cur.execute("insert into prices_daily (instrument_id, date, open, high, low, close, adj_factor, volume, "
                        "source) values (%s, %s, %s, %s, %s, %s, 1, 98765, %s)",
                        (IDS[code], d, PRICE, PRICE, PRICE, PRICE, src))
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

    def fetchall(self):
        return self.real.fetchall()


class ProxyConn:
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

    def commit(self):
        self.commits += 1
        raise AssertionError("commit 호출")


def check(conn, targets, markets=("US",), now=NOW, days=7):
    from quant.ingest import coverage_check as cc
    before = snapshot(conn)
    proxy = ProxyConn(conn)
    lines: list[str] = []
    res = cc.run(proxy, markets=markets, days=days, now=now, out=lines.append, targets=targets)
    assert proxy.commits == 0 and proxy.rollbacks == 0
    assert proxy.sqls and all(s is cc.COVERAGE_SQL for s in proxy.sqls)
    for ps in res["problems"].values():
        assert not any(p.startswith("점검 실패") for p in ps)
    conn.rollback()
    assert snapshot(conn) == before
    text = "\n".join(lines)
    banned = ["ZZOTHER", "가짜종목", "postgresql://", "tiingo", "data.go.kr", *PRICE_TEXTS]
    url = os.environ.get("TEST_DATABASE_URL")
    if url:
        banned.append(url)
    for bad in banned:
        assert bad not in text
    return res, lines


# ---- 사례 -------------------------------------------------------------------------

def test_all_fresh_ok(conn):
    r = session_on_or_before(US_TODAY)
    add(conn, "TEST01", r)
    add(conn, "TEST02", r)
    res, lines = check(conn, US2)
    assert res == {"ok": 1, "problem": 0, "problems": {"US": []}}
    assert lines[0] == (f"US coverage: 대상 2개, 기준일 {r.isoformat()}, 최근 7일 안에 마지막 날짜가 있는 대상 2개 → 정상")
    assert lines[-1] == "합계: 정상 1, 점검 0"


def test_missing(conn):
    add(conn, "TEST01", session_on_or_before(US_TODAY))
    res, _ = check(conn, US2)
    assert res["problems"]["US"] == ["없음 1개(TEST02)"]


def test_stale(conn):
    r = session_on_or_before(US_TODAY)
    old = session_on_or_before(r - timedelta(days=10))
    gap = wd(old, r)
    assert gap > 3
    add(conn, "TEST01", r)
    add(conn, "TEST02", old)
    res, _ = check(conn, US2)
    assert res["problems"]["US"] == [f"뒤처짐 1개(TEST02 마지막 {old.isoformat()} 평일 {gap}일)"]


def test_weekend_row_excluded(conn):
    r = session_on_or_before(US_TODAY)
    sat = r - timedelta(days=(r.weekday() - 5) % 7)
    assert sat.weekday() == 5 and sat < r and wd(sat, r) <= 3
    old = session_on_or_before(sat - timedelta(days=3))
    gap = wd(old, r)
    assert gap > 3
    add(conn, "TEST01", r)
    add(conn, "TEST02", old, sat)
    res, _ = check(conn, US2)
    assert res["problems"]["US"] == [f"뒤처짐 1개(TEST02 마지막 {old.isoformat()} 평일 {gap}일)"]


def test_holiday_row_does_not_move_ref(conn):
    from quant.ingest.coverage_check import confirmed_holidays
    h = confirmed_holidays("US", US_TODAY)[-1]
    v = session_on_or_before(h - timedelta(days=6))
    assert wd(v, h) > 3
    add(conn, "TEST01", v)
    add(conn, "TEST02", v, h)
    res, lines = check(conn, US2)
    assert res["problems"]["US"] == []
    assert f"기준일 {v.isoformat()}," in lines[0]


def test_out_of_target_ignored(conn):
    r = session_on_or_before(US_TODAY)
    old = session_on_or_before(r - timedelta(days=14))
    add(conn, "TEST01", old)
    add(conn, "TEST02", old)
    add(conn, "ZZOTHER", r)
    res, lines = check(conn, US2)
    assert res["problems"]["US"] == [] and f"기준일 {old.isoformat()}," in lines[0]


def test_only_out_of_target_fresh_means_all_missing(conn):
    add(conn, "ZZOTHER", session_on_or_before(US_TODAY))
    res, lines = check(conn, US2)
    assert res["problems"]["US"] == ["없음 2개(TEST01,TEST02)"]
    assert "기준일 없음" in lines[0]


def test_kr_target_and_datestyle(conn):
    with conn.cursor() as cur:
        cur.execute("set datestyle to 'SQL, DMY'")  # 테스트 연결 설정 — 출력 날짜는 to_char 텍스트라 영향 없음
    conn.commit()
    add(conn, "TESTIDX", KR_TODAY - timedelta(days=1), KR_TODAY)
    res, lines = check(conn, {"KR": ("TESTIDX",)}, markets=("KR",))
    assert res["problems"]["KR"] == []
    assert lines[0].startswith(f"KR coverage: 대상 1개, 기준일 {KR_TODAY.isoformat()},")


def test_empty_holiday_array(conn):
    from quant.ingest.coverage_check import confirmed_holidays
    now = datetime(1999, 6, 2, 17, 0, tzinfo=UTC)  # 미국 달력(2000~) 앞 → 휴장일 목록 빈 배열
    assert confirmed_holidays("US", date(1999, 6, 2)) == []
    add(conn, "TEST01", date(1999, 6, 1))
    add(conn, "TEST02", date(1999, 6, 2))
    res, lines = check(conn, US2, now=now)
    assert res["problems"]["US"] == [] and "기준일 1999-06-02," in lines[0]


def test_valid_day_behind_21_holiday_rows(conn):
    """감사 3라운드 지적 1 회귀: 유효일 뒤에 확인된 휴장일 행이 21개 넘게 쌓여도 그 유효일로 판정한다."""
    from quant.ingest.coverage_check import confirmed_holidays
    assert us_session(OLD_VALID)
    hols = [d for d in confirmed_holidays("US", US_TODAY) if d > OLD_VALID]
    assert len(hols) >= 21
    r = session_on_or_before(US_TODAY)
    add(conn, "TEST01", r)
    add(conn, "TEST02", OLD_VALID, *hols)
    gap = wd(OLD_VALID, r)
    res, _ = check(conn, US2)
    assert res["problems"]["US"] == [f"뒤처짐 1개(TEST02 마지막 {OLD_VALID.isoformat()} 평일 {gap}일)"]

    with conn.cursor() as cur:
        cur.execute("delete from prices_daily where instrument_id = %s", (IDS["TEST01"],))
    conn.commit()
    res, lines = check(conn, {"US": ("TEST02",)})
    assert res["problems"]["US"] == []
    assert lines[0].startswith(f"US coverage: 대상 1개, 기준일 {OLD_VALID.isoformat()},")
