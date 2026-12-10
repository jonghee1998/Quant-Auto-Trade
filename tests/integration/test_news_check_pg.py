"""실제 Postgres(CI 일회용 DB)에서 news_check의 SQL 상수를 실제 psycopg 드라이버로 실행해 확인(1단계: 최소).

- 접속 가드(safe_connect_kwargs)와 그 테스트는 DB 없이 항상 실행한다(test_fundamentals_check_pg.py와 같은 내용).
- DB 테스트는 TEST_DATABASE_URL이 없을 때만 건너뛴다. URL이 있으면 건너뛰는 길이 없다:
  로컬 _test DB가 아니면 실패로 끝난다.
- 실제 public news·ingest_runs는 읽지도 쓰지도 않는다: 연결마다 db/migrations/0001_init.sql 정의 그대로의
  임시 표를 만들고(기본 search_path에서 pg_temp가 먼저 찾아져 이름만 쓴 표가 임시 표를 가리킨다) 합성 행만 넣는다.
- 이 단계에서 확인하는 것: 두 시장·ALL 정상 run, KR·US RUNS_SQL의 LIKE 분기, 다차원 배열 bad_tickers,
  bad_url 정규식(호스트 빈 주소·공백 든 주소는 위반, 포트 있는 주소는 정상). 나머지 경계는 2단계에서 더한다.
"""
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


def add_news(conn, url, source, published_at, tickers=(), title="가짜 제목A", tickers_sql=None):
    """합성 뉴스 행. tickers_sql이 있으면 그 SQL 식(고정 문자열)을 tickers 값으로 쓴다."""
    tick = tickers_sql if tickers_sql is not None else "%s::text[]"
    params = [_hash(url), url, title, "가짜언론사", published_at]
    if tickers_sql is None:
        params.append(list(tickers))
    params.append(source)
    with conn.cursor() as cur:
        cur.execute("insert into news (url_hash, url, title, publisher, published_at, tickers, source) "
                    f"values (%s, %s, %s, %s, %s, {tick}, %s)", params)
    conn.commit()


def add_run(conn, source, dataset, status="success", started_at=None):
    started_at = started_at or NOW - timedelta(hours=1)
    with conn.cursor() as cur:
        cur.execute("insert into ingest_runs (source, dataset, started_at, finished_at, rows, status) "
                    "values (%s, %s, %s, %s, 0, %s)",
                    (source, dataset, started_at, started_at + timedelta(minutes=1), status))
    conn.commit()


def base_rows(conn):
    add_news(conn, "https://example.com/fake-a", "google_news", NOW - timedelta(hours=3))
    add_news(conn, "https://example.com/fake-n", "naver", NOW - timedelta(hours=4))
    add_news(conn, "https://example.com:8443/fake-b?x=1", "google_news_en", NOW - timedelta(hours=5))
    add_news(conn, "https://example.com/fake-c", "finnhub", NOW - timedelta(hours=6), tickers=["TEST"])
    add_news(conn, "https://example.com/fake-m", "finnhub_market", NOW - timedelta(hours=7))
    add_run(conn, "google_news", "가짜질의")
    add_run(conn, "naver", "가짜질의")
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
        return self.real.execute(sql, params)

    def fetchone(self):
        return self.real.fetchone()

    def fetchall(self):
        return self.real.fetchall()


class ProxyConn:
    """실행된 SQL·commit·rollback을 기록한다. rollback은 실제 연결로 넘기고, commit은 기록 뒤 AssertionError."""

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
