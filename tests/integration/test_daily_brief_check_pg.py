"""실제 Postgres(CI 일회용 DB)에서 daily_brief_check의 SQL 상수를 실제 psycopg 드라이버로 실행해 확인.

- 접속 가드(safe_connect_kwargs)와 그 테스트는 DB 없이 항상 실행한다(test_news_check_pg.py와 같은 내용).
- DB 테스트는 TEST_DATABASE_URL이 없을 때만 건너뛴다. URL이 있으면 건너뛰는 길이 없다:
  로컬 _test DB가 아니면 실패로 끝난다.
- 실제 public daily_brief·prices_daily·instruments는 읽지도 쓰지도 않는다: 연결마다 db/migrations/0001_init.sql
  정의 그대로의 임시 표를 만들고(기본 search_path에서 pg_temp가 먼저 찾아진다) 합성 행만 넣는다.
- 준비 단계(표·행·세션 설정)는 commit한 뒤 ProxyConn으로 run을 감싸 실행 SQL·commit을 기록한다. autocommit 꺼진
  연결에서 commit하지 않은 SET은 run의 첫 rollback이 되돌리기 때문이다.
- 확인하는 것: 정상 run, unreadable(quotes 배열 아님·summary 숫자·payload 배열·payload JSON null),
  universe_null(배열의 null 원소만; 객체·JSON null·문자열 universe는 빈 목록이라 집계 성공·0), breadth 객체 값은
  범위 밖(0), summary_mismatch, bad_asof(다른 ISO·숫자·JSON null), early 경계, 최근 구간 경계, 시세가 요약보다 늦음,
  전부 미래 행, 화면 행 판정, 평일 멈춤, 'SQL, DMY' DateStyle 회귀, 읽기 전용(SNAPSHOT_SQL·select만, commit 0회).
"""
import json
import os
import re
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

NY = ZoneInfo("America/New_York")
UTC = timezone.utc
NOW = datetime(2024, 1, 18, 3, 0, tzinfo=UTC)  # NY 2024-01-17(수) 22:00
TODAY = date(2024, 1, 17)
DAYS = 7
FAKE_SUMMARY = "가짜요약문구"
FAKE_CLOSE = 123.45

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

TABLES = ("instruments", "prices_daily", "daily_brief")

# db/migrations/0001_init.sql 정의 그대로(임시 표)
INSTRUMENTS_DDL = """
create temp table instruments (
  id           bigserial primary key,
  market       text not null check (market in ('US', 'KR')),
  code         text not null,
  name         text,
  kind         text not null check (kind in ('stock', 'etf', 'index')),
  listed_on    date,
  delisted_on  date,
  unique (market, code)
)
"""

PRICES_DDL = """
create temp table prices_daily (
  instrument_id bigint not null references instruments(id),
  date          date not null,
  open          double precision,
  high          double precision,
  low           double precision,
  close         double precision not null,
  adj_factor    double precision not null default 1,
  volume        double precision,
  source        text not null,
  primary key (instrument_id, date)
)
"""

BRIEF_DDL = """
create temp table daily_brief (
  date          date primary key,
  summary       text not null,
  payload       jsonb not null default '{}'::jsonb,
  generated_at  timestamptz not null default now()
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
            cur.execute(INSTRUMENTS_DDL)
            cur.execute(PRICES_DDL)
            cur.execute(BRIEF_DDL)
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


def _bc():
    from quant.ingest import daily_brief_check as bc
    return bc


def payload(d: date, **kw):
    p = {"asOf": d.isoformat(), "summary": FAKE_SUMMARY, "quotes": [], "universe": []}
    p.update(kw)
    return p


def add_brief(conn, d: date, p=None, summary=FAKE_SUMMARY, generated_at=None, raw=None):
    """합성 요약 행. raw가 있으면 그 JSON 문자열을 payload로 쓴다(배열·null 등)."""
    body = raw if raw is not None else json.dumps(payload(d) if p is None else p, ensure_ascii=False)
    with conn.cursor() as cur:
        if generated_at is None:
            cur.execute("insert into daily_brief (date, summary, payload) values (%s, %s, %s::jsonb)",
                        (d, summary, body))
        else:
            cur.execute("insert into daily_brief (date, summary, payload, generated_at) values (%s, %s, %s::jsonb, %s)",
                        (d, summary, body, generated_at))
    conn.commit()


def add_price(conn, d: date, market="US", code="TEST"):
    with conn.cursor() as cur:
        cur.execute("insert into instruments (market, code, name, kind) values (%s, %s, %s, 'stock') "
                    "on conflict (market, code) do update set name = excluded.name returning id",
                    (market, code, f"가짜종목{market}"))
        iid = cur.fetchone()[0]
        cur.execute("insert into prices_daily (instrument_id, date, close, source) values (%s, %s, %s, 'tiingo')",
                    (iid, d, FAKE_CLOSE))
    conn.commit()


def brief_stats(conn, days=DAYS, binary=False):
    bc = _bc()
    with conn.cursor(binary=binary) as cur:
        cur.execute(bc.BRIEF_SQL, bc.brief_params(TODAY, days))
        stats = dict(zip(bc.BRIEF_COLUMNS, cur.fetchone()))
    conn.rollback()
    return stats


def price_day(conn):
    bc = _bc()
    with conn.cursor() as cur:
        cur.execute(bc.PRICES_SQL, bc.prices_params(TODAY))
        r = cur.fetchone()
    conn.rollback()
    return r[0]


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
    """실행된 SQL·commit·rollback을 기록한다. rollback은 실제 연결로 넘기고, commit은 기록 뒤 AssertionError.

    binary=True면 실제 커서를 이진 결과 형식으로 연다. psycopg 3의 텍스트 date 로더는 세션 DateStyle에 기대므로,
    ISO가 아닌 DateStyle 회귀 테스트는 결과를 이진 형식으로 받아 드라이버 해석과 무관하게 SQL만 검사한다.
    """

    def __init__(self, real, binary=False):
        self.real = real
        self.binary = binary
        self.sqls: list = []
        self.commits = 0
        self.rollbacks = 0

    def cursor(self):
        return ProxyCursor(self, self.real.cursor(binary=self.binary))

    def rollback(self):
        self.rollbacks += 1
        self.real.rollback()

    def commit(self):
        self.commits += 1
        raise AssertionError("commit 호출")


BANNED_TEXT = ("가짜", "TEST", "postgres://", "postgresql://", str(FAKE_CLOSE))


def run_proxy(conn, days=DAYS, binary=False):
    bc = _bc()
    proxy = ProxyConn(conn, binary=binary)
    lines: list[str] = []
    res = bc.run(proxy, days, NOW, lines.append)
    assert proxy.commits == 0 and proxy.rollbacks == 2, lines
    assert proxy.sqls == [bc.SNAPSHOT_SQL, bc.BRIEF_SQL, bc.PRICES_SQL]
    for sql in proxy.sqls:
        for word in ("insert", "update", "delete"):
            assert not re.search(rf"\b{word}\b", sql.lower())
    text = "\n".join(lines)
    for bad in BANNED_TEXT:
        assert bad not in text
    assert "점검 실패(" not in repr(res)
    return res, lines


def test_run_normal(conn):
    add_brief(conn, date(2024, 1, 16))
    add_brief(conn, TODAY)
    add_price(conn, TODAY)
    res, lines = run_proxy(conn)
    assert res == {"ok": 1, "problem": 0, "problems": {"daily_brief": []}}, lines
    assert lines == ["daily_brief: 전체 2건, 최근 7일 2건, 마지막 요약일 2024-01-17(평일 0일 전), "
                     "미국 시세 최신일 2024-01-17 → 정상", "합계: 정상 1, 점검 0"]


def test_unreadable_rows(conn):
    add_brief(conn, date(2024, 1, 10), payload(date(2024, 1, 10), quotes={}))
    add_brief(conn, date(2024, 1, 11), payload(date(2024, 1, 11), summary=7))
    add_brief(conn, date(2024, 1, 12), raw='[{"quotes": [], "summary": "x", "asOf": "2024-01-12"}]')
    add_brief(conn, date(2024, 1, 15), raw="null")
    add_brief(conn, date(2024, 1, 16), {"asOf": "2024-01-16", "summary": FAKE_SUMMARY})  # quotes 키 없음
    add_brief(conn, TODAY)
    add_price(conn, TODAY)
    s = brief_stats(conn)
    assert s["total"] == 6 and s["unreadable"] == 5
    assert s["summary_mismatch"] == 0  # unreadable 행은 summary 비교에서 뺀다
    assert s["universe_null"] == 0 and s["bad_asof"] == 0
    assert s["shown_unreadable"] is False and s["shown_date"] == TODAY
    res, _ = run_proxy(conn)
    assert res["problems"]["daily_brief"] == ["unreadable 5"]


def test_universe_null_and_non_array_universe(conn):
    add_brief(conn, date(2024, 1, 9), payload(date(2024, 1, 9), universe=[{"r": [1, 2, 3]}, None]))
    add_brief(conn, date(2024, 1, 10), payload(date(2024, 1, 10), universe={}))
    add_brief(conn, date(2024, 1, 11), payload(date(2024, 1, 11), universe=None))
    add_brief(conn, date(2024, 1, 12), payload(date(2024, 1, 12), universe="x"))
    p = payload(date(2024, 1, 15))
    del p["universe"]
    add_brief(conn, date(2024, 1, 15), p)
    # breadth.above 객체는 화면 35행 Number()에서 예외가 나지만 이 점검 범위 밖
    add_brief(conn, date(2024, 1, 16), payload(date(2024, 1, 16), breadth={"above": {"toString": None}, "total": 1}))
    # unreadable 행의 null 원소는 universe_null로 세지 않는다
    add_brief(conn, TODAY, payload(TODAY, quotes=None, universe=[None]))
    add_price(conn, TODAY)
    s = brief_stats(conn)
    assert s["total"] == 7 and s["universe_null"] == 1 and s["unreadable"] == 1
    assert s["shown_universe_null"] is False and s["shown_unreadable"] is True
    res, _ = run_proxy(conn)  # 배열 아닌 universe 행이 있어도 집계 성공
    assert res["problems"]["daily_brief"] == ["unreadable 1", "universe_null 1", "화면 행 형식 탈락"]


def test_only_non_array_universe_rows_ok(conn):
    add_brief(conn, date(2024, 1, 16), payload(date(2024, 1, 16), universe={}))
    add_brief(conn, TODAY, payload(TODAY, universe=None))
    add_price(conn, TODAY)
    s = brief_stats(conn)
    assert s["universe_null"] == 0 and s["shown_universe_null"] is False
    res, _ = run_proxy(conn)
    assert res["problems"]["daily_brief"] == []


def test_shown_row_universe_null(conn):
    add_brief(conn, date(2024, 1, 16))
    add_brief(conn, TODAY, payload(TODAY, universe=[None]))
    add_price(conn, TODAY)
    s = brief_stats(conn)
    assert s["universe_null"] == 1 and s["shown_universe_null"] is True
    res, _ = run_proxy(conn)
    assert res["problems"]["daily_brief"] == ["universe_null 1", "화면 행 universe null 원소"]


def test_summary_mismatch(conn):
    add_brief(conn, date(2024, 1, 16), summary="가짜요약문구B")
    add_brief(conn, TODAY)
    add_price(conn, TODAY)
    assert brief_stats(conn)["summary_mismatch"] == 1
    res, _ = run_proxy(conn)
    assert res["problems"]["daily_brief"] == ["summary_mismatch 1"]


def test_bad_asof(conn):
    add_brief(conn, date(2024, 1, 9), payload(date(2024, 1, 9), asOf="2024-01-08"))
    add_brief(conn, date(2024, 1, 10), payload(date(2024, 1, 10), asOf=20240110))
    add_brief(conn, date(2024, 1, 11), payload(date(2024, 1, 11), asOf=None))
    p = payload(date(2024, 1, 12))
    del p["asOf"]
    add_brief(conn, date(2024, 1, 12), p)  # asOf 키 없음은 위반 아님
    add_brief(conn, TODAY)
    add_price(conn, TODAY)
    s = brief_stats(conn)
    assert s["bad_asof"] == 3
    res, _ = run_proxy(conn)
    assert res["problems"]["daily_brief"] == ["bad_asof 3"]


def test_early_boundary(conn):
    add_brief(conn, date(2024, 1, 12), generated_at=datetime(2024, 1, 11, 23, 59, tzinfo=NY))  # 전날 밤 → early
    add_brief(conn, date(2024, 1, 16), generated_at=datetime(2024, 1, 16, 0, 0, tzinfo=NY))  # 정확히 0시 → 정상
    add_brief(conn, TODAY, generated_at=datetime(2024, 1, 17, 18, 0, tzinfo=NY))
    add_price(conn, TODAY)
    assert brief_stats(conn)["early"] == 1
    res, _ = run_proxy(conn)
    assert res["problems"]["daily_brief"] == ["early 1"]


def test_recent_window_boundary(conn):
    add_brief(conn, date(2024, 1, 10))  # since(1/11) 하루 전
    add_brief(conn, date(2024, 1, 11))  # since
    add_brief(conn, TODAY)
    s = brief_stats(conn)
    assert s["total"] == 3 and s["recent"] == 2
    assert brief_stats(conn, days=1)["recent"] == 1


def test_price_later_than_brief(conn):
    add_brief(conn, date(2024, 1, 16))
    add_price(conn, TODAY)
    add_price(conn, date(2024, 1, 19))  # 오늘 뒤 시세는 보지 않음
    add_price(conn, date(2024, 1, 19), market="KR", code="TEST01")
    assert price_day(conn) == TODAY
    res, lines = run_proxy(conn)
    assert res["problems"]["daily_brief"] == ["요약이 시세보다 늦음(시세 2024-01-17, 요약 2024-01-16)"]
    assert "미국 시세 최신일 2024-01-17" in lines[0]


def test_kr_price_only_is_ignored(conn):
    add_brief(conn, date(2024, 1, 16))
    add_price(conn, TODAY, market="KR", code="TEST01")
    assert price_day(conn) is None
    res, lines = run_proxy(conn)
    assert res["problems"]["daily_brief"] == []
    assert "미국 시세 최신일 없음" in lines[0]


def test_all_future_rows(conn):
    add_brief(conn, date(2024, 1, 18))
    add_brief(conn, date(2024, 1, 19), payload(date(2024, 1, 19), quotes={}))
    add_price(conn, TODAY)
    s = brief_stats(conn)
    assert s["total"] == 2 and s["future"] == 2 and s["latest_day"] is None
    assert s["shown_date"] == date(2024, 1, 19) and s["shown_unreadable"] is True
    res, lines = run_proxy(conn)
    got = res["problems"]["daily_brief"]
    assert "future 2" in got and "멈춤(마지막 요약일 없음)" in got
    assert not [x for x in got if x.startswith("요약이 시세보다 늦음")]
    assert got == ["future 2", "unreadable 1", "화면 행 형식 탈락", "멈춤(마지막 요약일 없음)"]
    assert "마지막 요약일 없음" in lines[0]


def test_stale_weekdays(conn):
    add_brief(conn, date(2024, 1, 11))
    add_price(conn, date(2024, 1, 11))
    res, _ = run_proxy(conn)
    assert res["problems"]["daily_brief"] == ["멈춤(마지막 요약일 2024-01-11, 평일 4일)"]


def test_empty_table(conn):
    s = brief_stats(conn)
    assert s["total"] == 0 and s["shown_date"] is None and s["shown_unreadable"] is False
    res, lines = run_proxy(conn)
    assert res["problems"]["daily_brief"] == ["행 없음"]


def test_datestyle_sql_dmy(conn):
    add_brief(conn, date(2024, 1, 16))
    add_brief(conn, TODAY)
    add_price(conn, TODAY)
    with conn.cursor() as cur:
        cur.execute("set datestyle to SQL, DMY")
    conn.commit()  # commit하지 않으면 run의 첫 rollback이 설정을 되돌린다
    with conn.cursor() as cur:
        cur.execute("show datestyle")
        assert cur.fetchone()[0] == "SQL, DMY"
        cur.execute("select '2024-01-02'::date::text")
        txt = cur.fetchone()[0]
    conn.rollback()
    assert not re.fullmatch(r"\d{4}-\d{2}-\d{2}", txt)  # 이 세션에서 date::text를 썼다면 틀렸을 것
    # 텍스트 date 결과는 드라이버가 DateStyle에 따라 해석하므로, 결과는 이진 형식으로 받는다(세션 설정은 그대로)
    res, _ = run_proxy(conn, binary=True)
    assert res["problems"]["daily_brief"] == []
    s = brief_stats(conn, binary=True)
    assert s["bad_asof"] == 0 and s["latest_day"] == TODAY and s["shown_date"] == TODAY
    with conn.cursor() as cur:
        cur.execute("show datestyle")
        assert cur.fetchone()[0] == "SQL, DMY"  # run 시점에도 설정이 적용돼 있었음
    conn.rollback()
