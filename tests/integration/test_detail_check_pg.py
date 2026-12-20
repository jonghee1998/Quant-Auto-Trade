"""실제 Postgres(CI 일회용 DB)에서 detail_check의 SQL 상수를 실제 psycopg 드라이버로 실행해 확인.

- 접속 가드(safe_connect_kwargs)와 그 테스트는 DB 없이 항상 실행한다(test_daily_brief_check_pg.py와 같은 내용).
- DB 테스트는 TEST_DATABASE_URL이 없을 때만 건너뛴다. URL이 있으면 건너뛰는 길이 없다:
  로컬 _test DB가 아니면 실패로 끝난다.
- 실제 public item_detail·daily_brief는 읽지도 쓰지도 않는다: 연결마다 마이그레이션 정의 그대로의 임시 표를
  명시적 DDL로 만들고(공용 스키마가 마이그레이션됐는지와 무관, 기본 search_path에서 pg_temp가 먼저 찾아진다)
  합성 행만 넣는다.
- 준비 단계(표·행·세션 설정)는 commit한 뒤 ProxyConn으로 run을 감싸 실행 SQL·commit을 기록한다.
- 확인하는 것: 정상, unreadable(chart 배열 아님·data JSON null·data 배열), 나쁜 키, 미래 행, 요약보다 오래됨·앞섬,
  일부·전부 없음, 목록 밖, 배열 아닌 universe·quotes, universe null 원소 혼합, quotes null 원소(지표 쪽만 생략),
  미래 날짜 화면 요약 행, 'SQL, DMY' DateStyle 회귀(기본 텍스트 결과 형식), 읽기 전용(SNAPSHOT_SQL·집계 SQL만,
  commit 0회, 표 건수 전후 같음).
"""
import json
import os
import re
from datetime import date, datetime, timedelta, timezone

import pytest

UTC = timezone.utc
NOW = datetime(2024, 1, 18, 3, 0, tzinfo=UTC)  # NY 2024-01-17(수) 22:00
TODAY = date(2024, 1, 17)
DAY = timedelta(days=1)
DAYS = 7
FAKE_SUMMARY = "가짜요약문구"
FAKE_NUM = 987.65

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

TABLES = ("item_detail", "daily_brief")

# db/migrations/0003_item_detail.sql 정의 그대로(임시 표)
ITEM_DETAIL_DDL = """
create temp table item_detail (
  key   text primary key,
  date  date not null,
  data  jsonb not null
)
"""

# db/migrations/0001_init.sql 정의 그대로(test_daily_brief_check_pg.py BRIEF_DDL과 같음)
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
            cur.execute(ITEM_DETAIL_DDL)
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


def _dc():
    from quant.ingest import detail_check as dc
    return dc


STOCK = {"market": "US", "code": "TEST01", "name": "가짜종목A", "r": [1.5, None, 2.5]}
STOCK_KR = {"market": "KR", "code": "TEST01", "name": "가짜종목A", "r": [None, None, None]}
QUOTE = {"id": "testq", "name": "가짜지표", "value": FAKE_NUM}


def payload(d: date, **kw):
    p = {"asOf": d.isoformat(), "summary": FAKE_SUMMARY, "quotes": [QUOTE], "universe": [STOCK, STOCK_KR]}
    p.update(kw)
    return p


def add_brief(conn, d: date, p=None, raw=None):
    body = raw if raw is not None else json.dumps(payload(d) if p is None else p, ensure_ascii=False)
    with conn.cursor() as cur:
        cur.execute("insert into daily_brief (date, summary, payload) values (%s, %s, %s::jsonb)",
                    (d, FAKE_SUMMARY, body))
    conn.commit()


def detail_data():
    return {"chart": [["2024-01-16", FAKE_NUM], ["2024-01-17", None]], "stats": {"days": 2}}


def add_detail(conn, key: str, d: date, data=None, raw=None):
    body = raw if raw is not None else json.dumps(detail_data() if data is None else data, ensure_ascii=False)
    with conn.cursor() as cur:
        cur.execute("insert into item_detail (key, date, data) values (%s, %s, %s::jsonb)", (key, d, body))
    conn.commit()


def normal(conn, d=TODAY):
    add_brief(conn, d)
    for key in ("US:TEST01", "KR:TEST01", "Q:testq"):
        add_detail(conn, key, d)


def counts(conn):
    with conn.cursor() as cur:
        got = {}
        for name in TABLES:
            cur.execute(f"select count(*) from {name}")
            got[name] = cur.fetchone()[0]
    conn.rollback()
    return got


def raw_stats(conn, days=DAYS):
    dc = _dc()
    with conn.cursor() as cur:
        cur.execute(dc.DETAIL_SQL, dc.detail_params(TODAY, days))
        row = cur.fetchone()
    conn.rollback()
    return dc.to_stats(row)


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

    커서는 binary 옵션 없이 기본(텍스트 결과 형식)으로 연다 — detail_check는 date 형 값을 결과 열로 내보내지 않는다.
    """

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


BANNED_TEXT = ("가짜", "TEST01", "testq", "postgres://", "postgresql://", str(FAKE_NUM))


def run_proxy(conn, days=DAYS):
    dc = _dc()
    before = counts(conn)
    proxy = ProxyConn(conn)
    lines: list[str] = []
    res = dc.run(proxy, days, NOW, lines.append)
    assert proxy.commits == 0 and proxy.rollbacks == 2, lines
    assert proxy.sqls == [dc.SNAPSHOT_SQL, dc.DETAIL_SQL]
    for sql in proxy.sqls:
        for word in ("insert", "update", "delete"):
            assert not re.search(rf"\b{word}\b", sql.lower())
    assert counts(conn) == before
    text = "\n".join(lines) + repr(res)
    for bad in BANNED_TEXT:
        assert bad not in text
    assert "점검 실패(" not in repr(res), lines
    return res, lines


def test_run_normal(conn):
    normal(conn)
    add_brief(conn, TODAY - DAY)  # 화면은 가장 큰 날짜 행만
    res, lines = run_proxy(conn)
    assert res == {"ok": 1, "problem": 0, "problems": {"detail": []}}, lines
    assert lines == ["detail: 전체 3건, 최근 7일 3건, 화면 요약일 2024-01-17, 화면 키 종목 2·지표 1, 오래됨 0, "
                     "앞섬 0, 없음 0(참고), 목록 밖 0(참고) → 정상", "합계: 정상 1, 점검 0"]


def test_unreadable_rows(conn):
    add_brief(conn, TODAY)
    add_detail(conn, "US:TEST01", TODAY, {"chart": {}})
    add_detail(conn, "KR:TEST01", TODAY, raw="null")
    add_detail(conn, "Q:testq", TODAY, raw="[1, 2]")
    s = raw_stats(conn)
    assert s["total"] == 3 and s["unreadable"] == 3 and s["bad_key"] == 0
    res, _ = run_proxy(conn)
    assert res["problems"]["detail"] == ["unreadable 3"]


def test_chart_key_missing_is_unreadable(conn):
    normal(conn)
    add_detail(conn, "W:TEST01", TODAY, {"stats": {"days": 1}})
    assert raw_stats(conn)["unreadable"] == 1


def test_bad_key(conn):
    normal(conn)
    add_detail(conn, "XX:TEST01", TODAY)
    add_detail(conn, "US:", TODAY)
    add_detail(conn, "Q:test q", TODAY)
    add_detail(conn, "W:TEST.01^-_", TODAY)  # 허용 글자
    s = raw_stats(conn)
    assert s["bad_key"] == 3 and s["orphan"] == 4
    res, _ = run_proxy(conn)
    assert res["problems"]["detail"] == ["bad_key 3"]


def test_future_and_recent_window(conn):
    normal(conn)
    add_detail(conn, "W:TEST01", TODAY + DAY)
    add_detail(conn, "W:TEST02", date(2024, 1, 11))  # since
    add_detail(conn, "W:TEST03", date(2024, 1, 10))  # since 하루 전
    s = raw_stats(conn)
    assert s["total"] == 6 and s["future"] == 1 and s["recent"] == 4
    assert raw_stats(conn, days=1)["recent"] == 3
    res, _ = run_proxy(conn)
    assert res["problems"]["detail"] == ["future 1"]


def test_stale_and_ahead(conn):
    add_brief(conn, TODAY - DAY)
    add_detail(conn, "US:TEST01", TODAY - 2 * DAY)  # 요약보다 오래됨
    add_detail(conn, "KR:TEST01", TODAY)  # 요약보다 앞섬(미래는 아님)
    add_detail(conn, "Q:testq", TODAY - DAY)
    add_detail(conn, "W:TEST01", TODAY - 5 * DAY)  # 목록 밖은 오래됨에 안 셈
    s = raw_stats(conn)
    assert (s["stale"], s["ahead"], s["missing"], s["orphan"]) == (1, 1, 0, 1)
    res, lines = run_proxy(conn)
    assert res["problems"]["detail"] == ["상세가 요약보다 오래됨 1개", "상세가 요약보다 앞섬 1개"]
    assert "화면 요약일 2024-01-16" in lines[0]


def test_partial_missing_is_note(conn):
    add_brief(conn, TODAY)
    add_detail(conn, "US:TEST01", TODAY)
    s = raw_stats(conn)
    assert s["missing"] == 2 and s["screen_stock"] == 2 and s["screen_q"] == 1
    res, lines = run_proxy(conn)
    assert res["problems"]["detail"] == []
    assert "없음 2(참고)" in lines[0]


def test_all_missing(conn):
    add_brief(conn, TODAY)
    add_detail(conn, "W:TEST01", TODAY)  # 목록 밖 한 줄뿐
    res, lines = run_proxy(conn)
    assert res["problems"]["detail"] == ["상세 전부 없음"]
    assert "없음 3(참고), 목록 밖 1(참고)" in lines[0]


def test_empty_detail_table(conn):
    add_brief(conn, TODAY)
    res, _ = run_proxy(conn)
    assert res["problems"]["detail"] == ["행 없음"]


def test_empty_everything(conn):
    res, lines = run_proxy(conn)
    assert res["problems"]["detail"] == []
    assert lines[0] == "detail: 전체 0건, 최근 7일 0건, 화면 요약일 없음, 화면 요약 없음(참고) → 정상"


def test_screen_key_rules(conn):
    # 객체가 아니거나 market·code·id가 문자열이 아닌 원소는 화면 키가 아니다. 중복 원소는 하나로.
    uni = [STOCK, STOCK, "x", 3, {"market": "US", "code": 7}, {"market": None, "code": "TEST02"}, STOCK_KR]
    quotes = [QUOTE, {"id": 5}, "testq", [1]]
    add_brief(conn, TODAY, payload(TODAY, universe=uni, quotes=quotes))
    add_detail(conn, "US:TEST01", TODAY)
    s = raw_stats(conn)
    assert (s["screen_stock"], s["screen_q"], s["missing"]) == (2, 1, 2)


def test_non_array_universe_and_quotes(conn):
    add_brief(conn, TODAY - DAY, payload(TODAY - DAY, quotes={}))
    add_brief(conn, TODAY, payload(TODAY, universe={"a": 1}))
    add_detail(conn, "Q:testq", TODAY)
    s = raw_stats(conn)  # 배열 아닌 universe는 빈 목록 — 쿼리 실패 없음
    assert s["list_status"] == "ok" and (s["screen_stock"], s["screen_q"]) == (0, 1)
    res, _ = run_proxy(conn)
    assert res["problems"]["detail"] == []


def test_list_unreadable_shown_row(conn):
    add_brief(conn, TODAY, payload(TODAY, quotes={"a": 1}))
    add_detail(conn, "US:TEST01", TODAY - DAY)
    res, lines = run_proxy(conn)
    assert res["problems"]["detail"] == []
    assert lines[0] == ("detail: 전체 1건, 최근 7일 1건, 화면 요약일 2024-01-17, 화면 목록 못 읽음(참고) → 정상")


def test_payload_not_object(conn):
    add_brief(conn, TODAY, raw='[{"quotes": [], "summary": "x"}]')
    add_brief(conn, TODAY - DAY, raw="null")
    add_detail(conn, "US:TEST01", TODAY)
    res, lines = run_proxy(conn)
    assert res["problems"]["detail"] == []
    assert "화면 목록 못 읽음(참고)" in lines[0]


def test_universe_null_mixed(conn):
    add_brief(conn, TODAY, payload(TODAY, universe=[STOCK, None]))
    add_detail(conn, "US:TEST01", TODAY - DAY)  # 비교했다면 오래됨
    add_detail(conn, "bad key", TODAY)
    s = raw_stats(conn)
    assert s["list_status"] == "universe_null"
    assert s["stale"] is None and s["missing"] is None and s["screen_stock"] is None
    assert s["total"] == 2 and s["bad_key"] == 1
    res, lines = run_proxy(conn)
    assert res["problems"]["detail"] == ["bad_key 1"]
    assert lines[0] == ("detail: 전체 2건, 최근 7일 2건, 화면 요약일 2024-01-17, 화면 목록 null 원소(참고) "
                        "→ 점검: bad_key 1")
    assert "오래됨" not in lines[0] and "없음 " not in lines[0]


def test_quotes_null_before_indicator(conn):
    add_brief(conn, TODAY, payload(TODAY, universe=[STOCK], quotes=[None, QUOTE]))
    add_detail(conn, "Q:testq", TODAY - DAY)
    add_detail(conn, "US:TEST01", TODAY - DAY)
    s = raw_stats(conn)
    assert s["list_status"] == "ok" and s["quotes_null"] is True
    assert s["screen_q"] is None and s["screen_stock"] == 1
    assert (s["stale"], s["ahead"], s["missing"], s["orphan"]) == (1, 0, 0, 0)  # Q: 행은 오래됨·목록 밖에 안 셈
    assert s["total"] == 2
    res, lines = run_proxy(conn)
    assert res["problems"]["detail"] == ["상세가 요약보다 오래됨 1개"]
    assert lines[0] == ("detail: 전체 2건, 최근 7일 2건, 화면 요약일 2024-01-17, 화면 키 종목 1·지표 목록 null 원소(참고), "
                        "오래됨 1, 앞섬 0, 없음 0(참고), 목록 밖 0(참고) → 점검: 상세가 요약보다 오래됨 1개")


def test_future_brief_row_is_shown(conn):
    fut = TODAY + 2 * DAY
    add_brief(conn, TODAY)
    add_brief(conn, fut)
    for key in ("US:TEST01", "KR:TEST01", "Q:testq"):
        add_detail(conn, key, TODAY)
    res, lines = run_proxy(conn)
    assert "화면 요약일 2024-01-19" in lines[0]
    assert res["problems"]["detail"] == ["상세가 요약보다 오래됨 3개"]


def test_datestyle_sql_dmy(conn):
    normal(conn)
    with conn.cursor() as cur:
        cur.execute("set datestyle to SQL, DMY")
    conn.commit()  # commit하지 않으면 run의 첫 rollback이 설정을 되돌린다
    with conn.cursor() as cur:
        cur.execute("show datestyle")
        assert cur.fetchone()[0] == "SQL, DMY"
        cur.execute("select '2024-01-02'::date::text")
        txt = cur.fetchone()[0]
    conn.rollback()
    assert not re.fullmatch(r"\d{4}-\d{2}-\d{2}", txt)
    res, lines = run_proxy(conn)  # 기본 텍스트 결과 형식 커서
    assert res["problems"]["detail"] == []
    assert "화면 요약일 2024-01-17" in lines[0] and lines[0].endswith("→ 정상")
    with conn.cursor() as cur:
        cur.execute("show datestyle")
        assert cur.fetchone()[0] == "SQL, DMY"
    conn.rollback()
