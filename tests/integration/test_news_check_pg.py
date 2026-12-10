"""실제 Postgres(CI 일회용 DB)에서 news_check의 SQL 상수를 실제 psycopg 드라이버로 실행해 확인.

- 접속 가드(safe_connect_kwargs)와 그 테스트는 DB 없이 항상 실행한다(test_fundamentals_check_pg.py와 같은 내용).
- DB 테스트는 TEST_DATABASE_URL이 없을 때만 건너뛴다. URL이 있으면 건너뛰는 길이 없다:
  로컬 _test DB가 아니면 실패로 끝난다.
- 실제 public news·ingest_runs는 읽지도 쓰지도 않는다: 연결마다 db/migrations/0001_init.sql 정의 그대로의
  임시 표를 만들고(기본 search_path에서 pg_temp가 먼저 찾아져 이름만 쓴 표가 임시 표를 가리킨다) 합성 행만 넣는다.
- 임시 표의 bigserial은 임시 스키마의 자기 시퀀스를 쓰므로 public ingest_runs 시퀀스 상태는 그대로다.
- 확인하는 것: 두 시장·ALL 정상 run, KR·US RUNS_SQL의 LIKE 분기, MARKET_SQL 위반 열 경계(future 10분,
  bad_hash, bad_url, empty_title, bad_tickers 1차원·다차원), UNKNOWN_SQL, SOURCE_SQL의 미래 행 제외,
  RUNS_SQL 구간 안·밖 실패 집계와 run의 '최근 수집 실패 n건', run의 읽기 전용(SNAPSHOT_SQL·select만, commit 0회).
- 시장별 한 스냅샷은 두 연결과 테스트 전용 고유 스키마(같은 DDL)로 확인하고, 끝나면 스키마를 drop한다.
"""
import secrets
import os
import re
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

KST = ZoneInfo("Asia/Seoul")
NY = ZoneInfo("America/New_York")
UTC = timezone.utc
NOW = datetime(2024, 1, 18, 3, 0, tzinfo=UTC)  # KST 1/18 12:00, NY 1/17 22:00
DAYS = 7
SINCE_TS = {"KR": datetime(2024, 1, 12, tzinfo=KST), "US": datetime(2024, 1, 11, tzinfo=NY)}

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

TABLES = ("news", "ingest_runs")

# db/migrations/0001_init.sql 정의 그대로(임시 표)
NEWS_DDL = """
create temp table news (
  url_hash      text primary key,
  url           text not null,
  title         text not null,
  publisher     text,
  published_at  timestamptz not null,
  tickers       text[] not null default '{}',
  cluster_id    text,
  source        text not null
)
"""

RUNS_DDL = """
create temp table ingest_runs (
  id            bigserial primary key,
  source        text not null,
  dataset       text not null,
  started_at    timestamptz not null,
  finished_at   timestamptz,
  rows          integer,
  status        text not null check (status in ('running', 'success', 'partial', 'failed')),
  error         text
)
"""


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
        with c.cursor() as cur:
            cur.execute(NEWS_DDL)
            cur.execute(RUNS_DDL)
        c.commit()
        with c.cursor() as cur:
            for name in TABLES:
                cur.execute("select n.nspname from pg_class k join pg_namespace n on n.oid = k.relnamespace "
                            "where k.oid = to_regclass(%s)", (name,))
                assert cur.fetchone()[0].startswith("pg_temp_")
                cur.execute(f"select count(*) from {name}")
                assert cur.fetchone()[0] == 0
            # id 시퀀스도 임시 스키마의 것(public ingest_runs 시퀀스를 건드리지 않음)
            # pg_get_serial_sequence는 자기 임시 스키마를 별칭 'pg_temp'로 돌려주므로 실제 스키마 이름을 pg_class로 본다
            cur.execute("select n.nspname from pg_class k join pg_namespace n on n.oid = k.relnamespace "
                        "where k.oid = to_regclass(pg_get_serial_sequence('ingest_runs', 'id'))")
            assert cur.fetchone()[0].startswith("pg_temp_")
        c.commit()
        yield c
        c.rollback()
    finally:
        c.close()


def _nc():
    from quant.ingest import news_check as nc
    return nc


def _hash(url):
    from quant.ingest.sources import url_hash
    return url_hash(url)


def add_news(conn, url, source, published_at, tickers=(), title="가짜 제목A", tickers_sql=None, url_hash=None):
    """합성 뉴스 행. tickers_sql이 있으면 그 SQL 식(고정 문자열)을 tickers 값으로 쓴다."""
    tick = tickers_sql if tickers_sql is not None else "%s::text[]"
    params = [url_hash if url_hash is not None else _hash(url), url, title, "가짜언론사", published_at]
    if tickers_sql is None:
        params.append(list(tickers))
    params.append(source)
    with conn.cursor() as cur:
        cur.execute("insert into news (url_hash, url, title, publisher, published_at, tickers, source) "
                    f"values (%s, %s, %s, %s, %s, {tick}, %s)", params)
    conn.commit()


def add_run(conn, source, dataset, status="success", started_at=None, error=None):
    started_at = started_at or NOW - timedelta(hours=1)
    with conn.cursor() as cur:
        cur.execute("insert into ingest_runs (source, dataset, started_at, finished_at, rows, status, error) "
                    "values (%s, %s, %s, %s, 0, %s, %s)",
                    (source, dataset, started_at, started_at + timedelta(minutes=1), status, error))
    conn.commit()


def base_rows(conn, markets=("KR", "US")):
    """시장별 정상 합성 뉴스 행과 성공 수집 기록(KR 2회, US 3회)."""
    if "KR" in markets:
        add_news(conn, "https://example.com/fake-a", "google_news", NOW - timedelta(hours=3))
        add_news(conn, "https://example.com/fake-n", "naver", NOW - timedelta(hours=4))
        add_run(conn, "google_news", "가짜질의")
        add_run(conn, "naver", "가짜질의")
    if "US" in markets:
        add_news(conn, "https://example.com:8443/fake-b?x=1", "google_news_en", NOW - timedelta(hours=5))
        add_news(conn, "https://example.com/fake-c", "finnhub", NOW - timedelta(hours=6), tickers=["TEST"])
        add_news(conn, "https://example.com/fake-m", "finnhub_market", NOW - timedelta(hours=7))
        add_run(conn, "google_news", "en:fake query")
        add_run(conn, "finnhub", "market")
        add_run(conn, "finnhub", "TEST")


def market_stats(conn, market):
    nc = _nc()
    with conn.cursor() as cur:
        cur.execute(nc.MARKET_SQL, nc.market_params(market, NOW, SINCE_TS[market]))
        stats = dict(zip(nc.MARKET_COLUMNS, cur.fetchone()))
    conn.rollback()
    return stats


def runs_row(conn, market):
    nc = _nc()
    with conn.cursor() as cur:
        cur.execute(nc.RUNS_SQL[market], nc.runs_params(market, SINCE_TS[market], NOW))
        r = cur.fetchone()
    conn.rollback()
    return {"failed": r[0], "total": r[1], "last_at": r[2]}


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
        if hook is not None and sql == _nc().MARKET_SQL:
            self.owner.after_market_sql = None  # 첫 MARKET_SQL 뒤 한 번만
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
        self.after_market_sql = after_market_sql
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


BANNED_TEXT = ("가짜", "example", "TEST", "en:", "postgres://", "postgresql://")


def test_run_normal_both_markets_and_all(conn):
    nc = _nc()
    base_rows(conn)
    proxy = ProxyConn(conn)
    lines: list[str] = []
    res = nc.run(proxy, ["KR", "US"], DAYS, NOW, lines.append)
    assert res == {"ok": 3, "problem": 0, "problems": {"KR": [], "US": [], "ALL": []}}, lines
    assert proxy.commits == 0 and proxy.rollbacks == 6
    assert proxy.sqls == [nc.SNAPSHOT_SQL, nc.MARKET_SQL, nc.SOURCE_SQL, nc.RUNS_SQL["KR"],
                          nc.SNAPSHOT_SQL, nc.MARKET_SQL, nc.SOURCE_SQL, nc.RUNS_SQL["US"],
                          nc.SNAPSHOT_SQL, nc.UNKNOWN_SQL]
    for prefix in ("KR news:", "US news:", "ALL news:"):
        got = [x for x in lines if x.startswith(prefix)]
        assert len(got) == 1 and got[0].endswith("→ 정상"), got
    assert "최근 수집 2회 중 실패 0" in lines[0]
    assert "최근 수집 3회 중 실패 0" in lines[1]
    assert lines[-1] == "합계: 정상 3, 점검 0"
    text = "\n".join(lines)
    banned = list(BANNED_TEXT)
    if os.environ.get("TEST_DATABASE_URL"):
        banned.append(os.environ["TEST_DATABASE_URL"])
    for bad in banned:
        assert bad not in text


def test_runs_sql_like_branches(conn):
    base_rows(conn)
    add_run(conn, "opendart", "가짜작업", status="failed")  # 뉴스 출처 아님: 어느 시장에도 안 셈
    kr = runs_row(conn, "KR")
    us = runs_row(conn, "US")
    assert kr["total"] == 2 and kr["failed"] == 0  # google_news 질의어·naver
    assert us["total"] == 3 and us["failed"] == 0  # google_news 'en:'·finnhub 2건
    add_run(conn, "google_news", "en:fake fail", status="failed")
    assert runs_row(conn, "US")["failed"] == 1 and runs_row(conn, "KR")["failed"] == 0
    add_run(conn, "google_news", "가짜실패", status="failed")
    assert runs_row(conn, "KR")["failed"] == 1 and runs_row(conn, "US")["failed"] == 1


def test_multidim_tickers_counted_without_error(conn):
    base_rows(conn)
    assert market_stats(conn, "US")["bad_tickers"] == 0
    add_news(conn, "https://example.com/fake-d", "finnhub", NOW - timedelta(hours=2),
             tickers_sql="ARRAY[['TEST', NULL],['TEST','bad']]::text[]")
    stats = market_stats(conn, "US")
    assert stats["bad_tickers"] == 1
    assert stats["total"] == 4
    assert market_stats(conn, "KR")["bad_tickers"] == 0


def test_bad_url_regex(conn):
    base_rows(conn)
    for m in ("KR", "US"):
        assert market_stats(conn, m)["bad_url"] == 0  # 포트·질의 있는 정상 주소 포함
    add_news(conn, "https://:443/fake", "google_news", NOW - timedelta(hours=2))
    assert market_stats(conn, "KR")["bad_url"] == 1
    add_news(conn, "https://ex ample.test/fake", "google_news", NOW - timedelta(hours=2))
    assert market_stats(conn, "KR")["bad_url"] == 2
    assert market_stats(conn, "US")["bad_url"] == 0


# ---- MARKET_SQL 위반 열 경계 ---------------------------------------------------------

def violations(stats):
    return {k: stats[k] for k in _nc().MARKET_COLUMNS[2:]}


def zero_except(**want):
    d = {k: 0 for k in _nc().MARKET_COLUMNS[2:]}
    assert set(want) <= set(d)
    d.update(want)
    return d


def test_base_rows_have_no_violations(conn):
    base_rows(conn)
    kr, us = market_stats(conn, "KR"), market_stats(conn, "US")
    assert violations(kr) == zero_except() and kr["total"] == 2 and kr["recent"] == 2
    assert violations(us) == zero_except() and us["total"] == 3 and us["recent"] == 3


def test_future_slack_boundary(conn):
    base_rows(conn)
    add_news(conn, "https://example.com/fake-f1", "google_news", NOW + timedelta(minutes=10))  # 경계 안
    assert violations(market_stats(conn, "KR")) == zero_except()
    add_news(conn, "https://example.com/fake-f2", "google_news", NOW + timedelta(minutes=10, seconds=1))  # 밖
    kr = market_stats(conn, "KR")
    assert violations(kr) == zero_except(future=1)
    assert kr["total"] == 4 and kr["recent"] == 2  # 지금 이후 행은 최근 구간에 들지 않음
    assert violations(market_stats(conn, "US")) == zero_except()


@pytest.mark.parametrize("kind", ["upper", "len31"])
def test_bad_hash(conn, kind):
    base_rows(conn)
    url = "https://example.com/fake-h"
    h = _hash(url)
    assert re.fullmatch(r"[0-9a-f]{32}", h) and re.search(r"[a-f]", h)
    bad = h.upper() if kind == "upper" else h[:31]
    add_news(conn, url, "google_news", NOW - timedelta(hours=2), url_hash=bad)
    assert violations(market_stats(conn, "KR")) == zero_except(bad_hash=1)
    assert violations(market_stats(conn, "US")) == zero_except()


@pytest.mark.parametrize("url", [
    "ftp://example.com/fake",
    "https://",
    "https://:443/fake",
    "https://ex ample.test/fake",
    "https://example.com/fa ke",
    "https://example.com/fake-nl\n",
])
def test_bad_url_each_counted_once(conn, url):
    base_rows(conn)
    add_news(conn, url, "google_news", NOW - timedelta(hours=2))
    assert violations(market_stats(conn, "KR")) == zero_except(bad_url=1)
    assert violations(market_stats(conn, "US")) == zero_except()


@pytest.mark.parametrize("url", [
    "https://example.com/fake-a",
    "http://example.com",
    "https://example.com:8443/fake?x=1#y",
])
def test_good_url_not_counted(conn, url):
    add_news(conn, url, "google_news", NOW - timedelta(hours=2))
    kr = market_stats(conn, "KR")
    assert kr["total"] == 1 and violations(kr) == zero_except()


@pytest.mark.parametrize("title", ["   ", "\t\n", ""])
def test_empty_title(conn, title):
    base_rows(conn)
    add_news(conn, "https://example.com/fake-t", "google_news", NOW - timedelta(hours=2), title=title)
    assert violations(market_stats(conn, "KR")) == zero_except(empty_title=1)
    assert violations(market_stats(conn, "US")) == zero_except()


@pytest.mark.parametrize("kw", [
    {"tickers": []},
    {"tickers": ["test"]},
    {"tickers_sql": "ARRAY['TEST', NULL]::text[]"},
    {"tickers_sql": "ARRAY[['TEST', NULL],['TEST','TEST']]::text[]"},
    {"tickers_sql": "ARRAY[['TEST','TEST'],['TEST','bad']]::text[]"},
], ids=["empty", "lower", "null", "multidim-null", "multidim-bad"])
def test_bad_tickers_finnhub(conn, kw):
    base_rows(conn)
    add_news(conn, "https://example.com/fake-k", "finnhub", NOW - timedelta(hours=2), **kw)
    us = market_stats(conn, "US")
    assert violations(us) == zero_except(bad_tickers=1)
    assert us["total"] == 4
    assert violations(market_stats(conn, "KR")) == zero_except()


def test_good_tickers_not_counted(conn):
    base_rows(conn)
    add_news(conn, "https://example.com/fake-k1", "finnhub", NOW - timedelta(hours=2),
             tickers_sql="ARRAY[['TEST','TEST2'],['A.B','C-1']]::text[]")
    # 저장이 tickers만 합쳐 finnhub_market·google_news_en 행에도 티커가 붙을 수 있다: 위반 아님
    add_news(conn, "https://example.com/fake-k2", "finnhub_market", NOW - timedelta(hours=2), tickers=["TEST"])
    add_news(conn, "https://example.com/fake-k3", "google_news_en", NOW - timedelta(hours=2),
             tickers=["TEST", "TEST2"])
    us = market_stats(conn, "US")
    assert violations(us) == zero_except() and us["total"] == 6


# ---- run 도우미 ----------------------------------------------------------------------

def check_run(conn, markets=("KR", "US"), after_market_sql=None, banned_extra=()):
    """run을 ProxyConn으로 부르고 읽기 전용(SNAPSHOT_SQL·select만, commit 0회)·출력 비공개를 확인한다."""
    nc = _nc()
    proxy = ProxyConn(conn, after_market_sql)
    lines: list[str] = []
    res = nc.run(proxy, list(markets), DAYS, NOW, lines.append)
    assert proxy.commits == 0
    assert proxy.rollbacks == 2 * (len(markets) + 1)
    want = []
    for m in markets:
        want += [nc.SNAPSHOT_SQL, nc.MARKET_SQL, nc.SOURCE_SQL, nc.RUNS_SQL[m]]
    want += [nc.SNAPSHOT_SQL, nc.UNKNOWN_SQL]  # 전역 점검도 같은 규칙
    assert proxy.sqls == want
    for s in proxy.sqls:
        assert s == nc.SNAPSHOT_SQL or s.strip().lower().startswith("select")
    for ps in res["problems"].values():
        assert not any(p.startswith("점검 실패") for p in ps)
    text = "\n".join(lines)
    banned = list(BANNED_TEXT) + list(banned_extra)
    if os.environ.get("TEST_DATABASE_URL"):
        banned.append(os.environ["TEST_DATABASE_URL"])
    for bad in banned:
        assert bad not in text
    return res, lines


def one_line(lines, prefix):
    got = [x for x in lines if x.startswith(prefix)]
    assert len(got) == 1, lines
    return got[0]


def table_snapshot(conn):
    out = []
    with conn.cursor() as cur:
        for name in TABLES:
            cur.execute(f"select count(*), md5(coalesce(string_agg(t::text, '|' order by t::text), '')) "
                        f"from {name} t")
            out.append(tuple(cur.fetchone()))
    conn.commit()
    return out


@pytest.mark.parametrize("markets", [("KR", "US"), ("US",), ("KR",)])
def test_run_read_only_including_global(conn, markets):
    base_rows(conn)
    add_run(conn, "google_news", "가짜실패", status="failed", error="가짜 오류")
    before = table_snapshot(conn)
    res, lines = check_run(conn, markets)
    assert set(res["problems"]) == set(markets) | {"ALL"}
    assert one_line(lines, "ALL news:").endswith("→ 정상")
    conn.rollback()
    assert table_snapshot(conn) == before


# ---- UNKNOWN_SQL ---------------------------------------------------------------------

def test_unknown_source_only_in_global(conn):
    nc = _nc()
    base_rows(conn)
    add_news(conn, "https://example.com/fake-u", "가짜출처", NOW - timedelta(hours=2))
    with conn.cursor() as cur:
        cur.execute(nc.UNKNOWN_SQL, nc.unknown_params())
        assert cur.fetchone()[0] == 1
    conn.rollback()
    assert market_stats(conn, "KR")["total"] == 2
    assert market_stats(conn, "US")["total"] == 3
    res, lines = check_run(conn, banned_extra=("가짜출처",))
    assert res == {"ok": 2, "problem": 1, "problems": {"KR": [], "US": [], "ALL": ["bad_source 1"]}}, lines
    assert one_line(lines, "KR news:").endswith("→ 정상")
    assert one_line(lines, "US news:").endswith("→ 정상")
    assert one_line(lines, "ALL news:") == "ALL news: 시장 출처 밖 1행 → 점검: bad_source 1"
    assert lines[-1] == "합계: 정상 2, 점검 1"


# ---- SOURCE_SQL ----------------------------------------------------------------------

def source_rows(conn, market):
    nc = _nc()
    with conn.cursor() as cur:
        cur.execute(nc.SOURCE_SQL, nc.market_params(market, NOW, SINCE_TS[market]))
        rows = {s: (a, v, last) for s, a, v, last in cur.fetchall()}
    conn.rollback()
    return rows


def test_source_sql_excludes_future_rows(conn):
    # KR 필수 출처 google_news는 미래 허용(10분) 안 행만, naver는 정상 행
    add_news(conn, "https://example.com/fake-a", "google_news", NOW + timedelta(minutes=5))
    add_news(conn, "https://example.com/fake-n", "naver", NOW - timedelta(hours=4))
    add_run(conn, "google_news", "가짜질의")
    base_rows(conn, markets=("US",))
    add_news(conn, "https://example.com/fake-e2", "google_news_en", NOW + timedelta(minutes=5))
    kr = source_rows(conn, "KR")
    assert kr["google_news"] == (1, 0, None)
    assert kr["naver"] == (1, 1, NOW - timedelta(hours=4))
    us = source_rows(conn, "US")
    assert us["google_news_en"] == (2, 1, NOW - timedelta(hours=5))
    assert violations(market_stats(conn, "KR")) == zero_except()  # 허용 안이라 future 0
    res, lines = check_run(conn)
    assert res["problems"] == {"KR": ["출처 없음(google_news)"], "US": [], "ALL": []}, lines
    kr_line = one_line(lines, "KR news:")
    assert "google_news 1(마지막 없음)" in kr_line and kr_line.endswith("→ 점검: 출처 없음(google_news)")


# ---- RUNS_SQL 실패 집계 -----------------------------------------------------------------

def test_failed_run_in_kr_window(conn):
    base_rows(conn)
    add_run(conn, "google_news", "가짜질의어", status="failed", error="가짜 오류",
            started_at=NOW - timedelta(hours=2))
    kr, us = runs_row(conn, "KR"), runs_row(conn, "US")
    assert kr["failed"] == 1 and kr["total"] == 3
    assert us["failed"] == 0 and us["total"] == 3
    res, lines = check_run(conn, banned_extra=("가짜 오류", "가짜질의어"))
    assert res == {"ok": 2, "problem": 1,
                   "problems": {"KR": ["최근 수집 실패 1건"], "US": [], "ALL": []}}, lines
    kr_line = one_line(lines, "KR news:")
    assert "최근 수집 3회 중 실패 1" in kr_line and kr_line.endswith("→ 점검: 최근 수집 실패 1건")
    us_line = one_line(lines, "US news:")
    assert us_line.endswith("→ 정상") and "최근 수집 실패" not in us_line
    assert one_line(lines, "ALL news:").endswith("→ 정상")
    assert lines[-1] == "합계: 정상 2, 점검 1"


def test_failed_run_in_us_window(conn):
    base_rows(conn)
    add_run(conn, "finnhub", "TEST", status="failed", error="가짜 오류", started_at=NOW - timedelta(hours=2))
    assert runs_row(conn, "US")["failed"] == 1
    assert runs_row(conn, "KR")["failed"] == 0
    res, lines = check_run(conn, banned_extra=("가짜 오류",))
    assert res["problems"] == {"KR": [], "US": ["최근 수집 실패 1건"], "ALL": []}, lines
    assert one_line(lines, "KR news:").endswith("→ 정상")


def test_failed_runs_window_bounds(conn):
    base_rows(conn)
    one_sec = timedelta(seconds=1)
    # 구간 밖: since_ts 직전, 지금 이후
    add_run(conn, "google_news", "가짜질의", status="failed", started_at=SINCE_TS["KR"] - one_sec)
    add_run(conn, "finnhub", "TEST", status="failed", started_at=SINCE_TS["US"] - one_sec)
    add_run(conn, "google_news", "가짜질의", status="failed", started_at=NOW + one_sec)
    add_run(conn, "finnhub", "market", status="failed", started_at=NOW + one_sec)
    kr, us = runs_row(conn, "KR"), runs_row(conn, "US")
    assert (kr["failed"], kr["total"]) == (0, 2)
    assert (us["failed"], us["total"]) == (0, 3)
    res, _ = check_run(conn)
    assert res["problem"] == 0
    # 구간 시작 시각 정각은 구간 안
    add_run(conn, "naver", "가짜질의", status="failed", started_at=SINCE_TS["KR"])
    add_run(conn, "google_news", "en:fake", status="failed", started_at=SINCE_TS["US"])
    kr, us = runs_row(conn, "KR"), runs_row(conn, "US")
    assert (kr["failed"], kr["total"]) == (1, 3)
    assert (us["failed"], us["total"]) == (1, 4)


@pytest.mark.parametrize("dataset", ["TEST-en", "fake en:query", "EN:fake"])
def test_dataset_with_en_but_not_prefix_goes_kr(conn, dataset):
    base_rows(conn)
    add_run(conn, "google_news", dataset, status="failed", started_at=NOW - timedelta(hours=2))
    assert runs_row(conn, "KR")["failed"] == 1
    assert runs_row(conn, "US")["failed"] == 0


# ---- 시장별 한 스냅샷(두 연결, 고유 스키마) -------------------------------------------

@pytest.fixture
def schema_conns():
    """(점검 연결, 쓰기 연결). 둘 다 search_path를 테스트 전용 스키마 하나로 둔다(표는 같은 DDL)."""
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL 없음")
    kwargs = safe_connect_kwargs(url, os.environ)
    if kwargs is None:
        pytest.fail("TEST_DATABASE_URL이 로컬 _test DB가 아님", pytrace=False)
    import psycopg
    from psycopg import sql

    name = f"nc_snap_{secrets.token_hex(6)}"
    ident = sql.Identifier(name)
    writer = psycopg.connect(**kwargs)
    reader = None
    try:
        with writer.cursor() as cur:
            cur.execute(sql.SQL("create schema {}").format(ident))
            cur.execute(sql.SQL("set search_path to {}").format(ident))
            for ddl in (NEWS_DDL, RUNS_DDL):
                assert "create temp table" in ddl
                cur.execute(ddl.replace("create temp table", "create table"))
        writer.commit()
        reader = psycopg.connect(**kwargs)
        with reader.cursor() as cur:
            cur.execute(sql.SQL("set search_path to {}").format(ident))
        reader.commit()
        for c in (writer, reader):
            with c.cursor() as cur:
                for t in TABLES:
                    cur.execute("select n.nspname from pg_class k join pg_namespace n on n.oid = k.relnamespace "
                                "where k.oid = to_regclass(%s)", (t,))
                    assert cur.fetchone()[0] == name
                    cur.execute(sql.SQL("select count(*) from {}").format(sql.Identifier(t)))
                    assert cur.fetchone()[0] == 0
                cur.execute("select pg_get_serial_sequence('ingest_runs', 'id')")
                assert cur.fetchone()[0].startswith(name + ".")
            c.commit()
        yield reader, writer
        reader.rollback()
        writer.rollback()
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
    base_rows(writer, markets=("US",))
    fired = []

    def commit_kr_rows():
        add_news(writer, "https://example.com/fake-a", "google_news", NOW - timedelta(hours=3))
        add_news(writer, "https://example.com/fake-n", "naver", NOW - timedelta(hours=4))
        add_run(writer, "google_news", "가짜질의", status="failed", error="가짜 오류",
                started_at=NOW - timedelta(hours=2))
        fired.append(True)

    res, lines = check_run(reader, after_market_sql=commit_kr_rows)
    assert fired == [True]
    # KR 줄의 숫자는 모두 MARKET_SQL 시점(커밋 전): 출처 행·수집 실패가 보이지 않는다
    assert res == {"ok": 2, "problem": 1, "problems": {"KR": ["행 없음"], "US": [], "ALL": []}}, lines
    kr = one_line(lines, "KR news:")
    assert "전체 0행" in kr and "최근 7일 0행" in kr
    assert "google_news 0(마지막 없음)" in kr and "naver 0(마지막 없음, 선택)" in kr
    assert "최근 수집 0회 중 실패 0" in kr
    assert kr.endswith("→ 점검: 행 없음")
    assert one_line(lines, "US news:").endswith("→ 정상")
    assert lines[-1] == "합계: 정상 2, 점검 1"
    # run 뒤 새 트랜잭션에서는 커밋된 행이 보인다(훅이 실제로 커밋했음)
    reader.rollback()
    assert market_stats(reader, "KR")["total"] == 2
    assert runs_row(reader, "KR")["failed"] == 1
