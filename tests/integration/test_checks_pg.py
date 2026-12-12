"""실제 Postgres(CI 일회용 DB)에서 quant.ingest.checks.run_all을 한 연결로 실제 CHECKS 아홉 개에 돌려 확인.

- 접속 가드(safe_connect_kwargs)와 그 테스트는 DB 없이 항상 실행한다(test_news_check_pg.py와 같은 내용).
- DB 테스트는 TEST_DATABASE_URL이 없을 때만 건너뛴다. URL이 있으면 로컬 _test DB가 아니면 실패로 끝난다.
- 실제 public 표는 읽지도 쓰지도 않는다(storage는 public 카탈로그의 표 크기만 읽는다(값 열 아님) — 작은 일회용
  DB라 ok): 한 연결(autocommit 꺼짐)에 여덟 점검이 읽는 표를 public 정의 그대로의
  임시 표로 만들고(이름만 쓴 표가 pg_temp를 먼저 가리킨다) 정상 합성 행만 넣는다. id는 직접 넣어 public
  시퀀스를 건드리지 않는다.
- 준비 단계(표·행)를 commit한 뒤 ProxyConn으로 감싸 기록을 시작한다 — run_all의 첫 rollback이 준비 데이터를
  지우지 않게.
- 확인하는 것: 어느 점검도 failed가 아님(특히 news·fundamentals·daily_brief·runs·detail의 SNAPSHOT_SQL이 앞 점검
  뒤에도 트랜잭션 첫 문장으로 성공), 정상 행을 넣은 점검은 by 'ok'(빈 표 통과가 아님), 기록에 insert·update·delete·
  commit이 없음. detail은 실행 기록에서 집계 SQL 바로 앞 문장이 자기 SNAPSHOT_SQL인지까지 본다(SNAPSHOT_SQL
  문자열은 여러 모듈이 같아 'in'만으로는 부족). 상세가 요약보다 하루 이른 사례는 detail만 problem이다.
- coverage는 run_all이 대상 인자를 넘기지 않아 모듈 TARGETS를 읽는다 — 픽스처는 가짜 코드만 있으므로 coverage가
  도는 테스트는 monkeypatch로 TARGETS를 픽스처 CODES로 바꾼다. 행 없는 가짜 대상을 더한 사례는 coverage만 problem.
"""
import json
import os
import re
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

KST = ZoneInfo("Asia/Seoul")
NY = ZoneInfo("America/New_York")
UTC = timezone.utc
NOW = datetime(2024, 1, 18, 3, 0, tzinfo=UTC)  # KST 1/18(목) 12:00, NY 1/17(수) 22:00
DAYS = 7
IDS = {"US": 9001, "KR": 9002}
CODES = {"US": "TEST", "KR": "TEST01"}
NAMES = {"US": "가짜종목US", "KR": "가짜종목A"}
PRICE_SOURCES = {"US": "tiingo", "KR": "data.go.kr"}
FAKE_SUMMARY = "가짜요약문구"
VALUE = 1234.5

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

TABLES = ("instruments", "prices_daily", "news", "fundamentals", "filings", "daily_brief", "ingest_runs",
          "item_detail")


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
        with c.cursor() as cur:
            for name in TABLES:
                cur.execute(f"create temp table {name} (like public.{name} including all)")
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
    finally:
        c.close()


def _exec(conn, sql, params):
    with conn.cursor() as cur:
        cur.execute(sql, params)


def add_prices(conn):
    for m in ("KR", "US"):
        _exec(conn, "insert into instruments (id, market, code, name, kind) values (%s, %s, %s, %s, 'stock')",
              (IDS[m], m, CODES[m], NAMES[m]))
    days = {"KR": [date(2024, 1, d) for d in (15, 16, 17, 18)], "US": [date(2024, 1, 16), date(2024, 1, 17)]}
    for m, ds in days.items():
        for d in ds:
            _exec(conn, "insert into prices_daily (instrument_id, date, open, high, low, close, adj_factor, volume, "
                        "source) values (%s, %s, 1230.25, 1240.75, 1220.125, 1234.5, 1.0, 98765.0, %s)",
                  (IDS[m], d, PRICE_SOURCES[m]))


def add_news(conn):
    from quant.ingest.sources import url_hash
    rows = [("https://example.com/fake-a", "google_news", 3, []),
            ("https://example.com/fake-n", "naver", 4, []),
            ("https://example.com/fake-b", "google_news_en", 5, []),
            ("https://example.com/fake-c", "finnhub", 6, ["TEST"]),
            ("https://example.com/fake-m", "finnhub_market", 7, [])]
    for url, source, hours, tickers in rows:
        _exec(conn, "insert into news (url_hash, url, title, publisher, published_at, tickers, source) "
                    "values (%s, %s, '가짜 제목A', '가짜언론사', %s, %s::text[], %s)",
              (url_hash(url), url, NOW - timedelta(hours=hours), tickers, source))


def add_fund(conn, market, concept, **over):
    if market == "KR":
        row = {"code": CODES["KR"], "unit": "KRW", "period_start": date(2023, 7, 1), "period_end": date(2023, 9, 30),
               "period_days": 91, "fiscal_period": "2023Q3", "value": VALUE, "filed_date": date(2023, 11, 14),
               "form": "분기보고서", "source": "opendart"}
    else:
        row = {"code": CODES["US"], "unit": "USD", "period_start": date(2023, 7, 1), "period_end": date(2023, 9, 30),
               "period_days": 91, "fiscal_period": "Q3", "value": VALUE, "filed_date": date(2023, 11, 1),
               "form": "10-Q", "source": "sec"}
    row.update(over)
    _exec(conn, "insert into fundamentals (market, code, concept, unit, period_start, period_end, period_days, "
                "fiscal_period, value, filed_date, form, source) values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
          (market, row["code"], concept, row["unit"], row["period_start"], row["period_end"], row["period_days"],
           row["fiscal_period"], row["value"], row["filed_date"], row["form"], row["source"]))


def add_fundamentals(conn):
    from quant.ingest import fundamentals_check as fu
    for c in sorted(fu.RULES["KR"]["required_concepts"]):
        over = {"period_start": None, "period_days": 0} if c in ("equity", "assets") else {}
        add_fund(conn, "KR", c, **over)
    add_fund(conn, "KR", "shares", period_start=None, period_end=date(2024, 1, 17), period_days=0,
             fiscal_period=None, filed_date=date(2024, 1, 17), form="data.go.kr", source="data.go.kr",
             unit="shares", value=5000.0)
    units = {"eps_diluted": "USD/shares", "shares": "shares"}
    for c in sorted(fu.RULES["US"]["required_concepts"]):
        over = {"unit": units.get(c, "USD")}
        if c in ("equity", "shares"):
            over.update(period_start=None, period_days=0)
        add_fund(conn, "US", c, **over)


def add_filings(conn):
    rows = [("20240118000001", "KR", "TEST01", "정기", datetime(2024, 1, 18, 23, 59, 59, tzinfo=KST), "opendart"),
            ("0000000000-24-000001", "US", "TEST", "8-K", datetime(2024, 1, 17, 23, 59, 59, tzinfo=NY), "sec")]
    for r in rows:
        _exec(conn, "insert into filings (receipt_no, market, code, kind, title, filed_at, source) "
                    "values (%s, %s, %s, %s, '합성 공시', %s, %s)", r)


BRIEF_DAY = date(2024, 1, 17)
FAKE_STOCK = {"market": "US", "code": "TEST01", "name": "가짜종목A", "r": [1.25, 2.5, 3.75]}
FAKE_QUOTE = {"id": "testq", "name": "가짜지표", "value": 98.765}
DETAIL_KEYS = ("US:TEST01", "Q:testq")


def add_brief(conn):
    d = BRIEF_DAY
    payload = {"asOf": d.isoformat(), "summary": FAKE_SUMMARY, "quotes": [FAKE_QUOTE], "universe": [FAKE_STOCK]}
    _exec(conn, "insert into daily_brief (date, summary, payload, generated_at) values (%s, %s, %s::jsonb, %s)",
          (d, FAKE_SUMMARY, json.dumps(payload, ensure_ascii=False), NOW))


def add_detail(conn):
    """화면 키(가짜 종목·지표)마다 요약일과 같은 날짜의 합성 상세 행."""
    for key in DETAIL_KEYS:
        _exec(conn, "insert into item_detail (key, date, data) values (%s, %s, %s::jsonb)",
              (key, BRIEF_DAY, json.dumps({"chart": [1.25, 2.5, 3.75]})))


def base_rows(conn):
    add_prices(conn)
    add_news(conn)
    add_fundamentals(conn)
    add_filings(conn)
    add_brief(conn)
    add_detail(conn)
    conn.commit()  # 준비 데이터 커밋 — run_all의 첫 rollback이 지우지 않게


# ---- ProxyConn ---------------------------------------------------------------------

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

    def cursor(self, *a, **k):
        return ProxyCursor(self, self.real.cursor(*a, **k))

    def rollback(self):
        self.rollbacks += 1
        self.real.rollback()

    def commit(self):
        self.commits += 1
        raise AssertionError("commit 호출")


def table_counts(conn):
    out = []
    with conn.cursor() as cur:
        for name in TABLES:
            cur.execute(f"select count(*) from {name}")
            out.append(cur.fetchone()[0])
    conn.rollback()
    return out


FAKE_TARGETS = {"US": (CODES["US"],), "KR": (CODES["KR"],)}


def use_fake_targets(monkeypatch, targets=None):
    from quant.ingest import coverage_check
    monkeypatch.setattr(coverage_check, "TARGETS", targets or FAKE_TARGETS)


def assert_coverage_after_detail(sqls):
    """COVERAGE_SQL은 시장 수만큼 실행됐고 모두 detail 쪽 SQL(스냅샷·집계) 뒤에 있다."""
    from quant.ingest import coverage_check, detail_check

    idx = [i for i, s in enumerate(sqls) if s == coverage_check.COVERAGE_SQL]
    assert len(idx) == len(coverage_check.MARKETS), len(idx)
    detail_idx = [i for i, s in enumerate(sqls) if s in (detail_check.DETAIL_SQL, detail_check.SNAPSHOT_SQL)]
    assert detail_idx and min(idx) > max(detail_idx)


def test_run_all_one_connection_real_checks(conn, monkeypatch):
    from quant.ingest import checks as ck
    from quant.ingest import daily_brief_check, detail_check, fundamentals_check, news_check, runs_check

    use_fake_targets(monkeypatch)
    base_rows(conn)
    before = table_counts(conn)
    counts = dict(zip(TABLES, before))
    assert counts["ingest_runs"] == 0  # ingest_runs만 비어 있다
    assert all(n > 0 for name, n in counts.items() if name != "ingest_runs"), counts
    proxy = ProxyConn(conn)
    lines: list[str] = []
    res = ck.run_all(proxy, days=DAYS, now=NOW, out=lines.append)
    text = "\n".join(lines)
    assert list(res["by"]) == ["prices", "news", "fundamentals", "filings", "daily_brief", "runs", "detail",
                               "coverage", "storage"], text
    assert res["failed"] == 0 and "failed" not in res["by"].values(), text
    assert "점검 실패" not in text and "연결 복구 실패" not in text
    assert res["by"] == {n: "ok" for n in res["by"]}, text
    assert res["ok"] == 9
    assert lines[-1] == "전체: 정상 9, 점검 0, 실패 0"
    brief = [x for x in lines if x.startswith("daily_brief:")]
    assert len(brief) == 1 and "전체 0건" not in brief[0] and brief[0].endswith("→ 정상"), text
    # 스냅샷 SQL은 각자 트랜잭션 첫 문장으로 실행됐다(실패 없음) — 그리고 실제로 실행됐다
    for mod in (news_check, fundamentals_check, daily_brief_check, runs_check):
        assert mod.SNAPSHOT_SQL in proxy.sqls
    assert_detail_snapshot_first(proxy.sqls)
    detail = [x for x in lines if x.startswith("detail:")]
    assert len(detail) == 1 and "전체 2건" in detail[0] and "오래됨 0" in detail[0], text
    assert detail[0].endswith("→ 정상"), text
    cov = [x for x in lines if " coverage: " in x]
    assert len(cov) == 2 and all(x.endswith("→ 정상") and "대상 1개" in x for x in cov), text
    assert_coverage_after_detail(proxy.sqls)
    # 읽기 전용
    assert proxy.commits == 0
    for s in proxy.sqls:
        low = s.lower()
        for word in ("insert ", "update ", "delete "):
            assert word not in low
    assert table_counts(conn) == before
    # 출력 비공개
    banned = ["TEST", "가짜", "example", "합성 공시", "1234.5", "postgresql://"]
    url = os.environ.get("TEST_DATABASE_URL")
    if url:
        banned.append(url)
    for bad in banned:
        assert bad not in text


def assert_detail_snapshot_first(sqls):
    """detail 집계 SQL은 실행 기록에 한 번 있고, 바로 앞 문장이 detail_check.SNAPSHOT_SQL이다."""
    from quant.ingest import detail_check

    idx = [i for i, s in enumerate(sqls) if s == detail_check.DETAIL_SQL]
    assert len(idx) == 1, len(idx)
    i = idx[0]
    assert i >= 1 and sqls[i - 1] == detail_check.SNAPSHOT_SQL
    # detail의 집계 SQL은 하나뿐이고 뒤 점검(coverage)은 스냅샷 없이 단일 SQL만 — 그 뒤에 다른 스냅샷 문장이 없다
    assert detail_check.SNAPSHOT_SQL not in sqls[i + 1:]


def test_detail_stale_only_detail_problem(conn, monkeypatch):
    """가짜 종목 상세가 요약일보다 하루 이르면 detail만 problem('오래됨 1'), 나머지 여덟은 ok."""
    from quant.ingest import checks as ck

    use_fake_targets(monkeypatch)
    base_rows(conn)
    _exec(conn, "update item_detail set date = %s where key = %s", (BRIEF_DAY - timedelta(days=1), "US:TEST01"))
    conn.commit()
    proxy = ProxyConn(conn)
    lines: list[str] = []
    res = ck.run_all(proxy, days=DAYS, now=NOW, out=lines.append)
    text = "\n".join(lines)
    assert res["by"]["detail"] == "problem", text
    assert {n: v for n, v in res["by"].items() if n != "detail"} == {n: "ok" for n in ck.NAMES if n != "detail"}, text
    assert res["failed"] == 0 and res["ok"] == 8 and res["problem"] == 1, text
    detail = [x for x in lines if x.startswith("detail:")]
    assert len(detail) == 1 and "오래됨 1" in detail[0], text
    assert lines[-1] == "전체: 정상 8, 점검 1, 실패 0 → detail"
    assert_detail_snapshot_first(proxy.sqls)
    assert proxy.commits == 0
    banned = ["TEST", "가짜", "testq", "example", "1234.5", "postgresql://"]
    for bad in banned:
        assert bad not in text


def test_coverage_missing_target_only_coverage_problem(conn, monkeypatch):
    """KR 대상에 행 없는 가짜 코드 TEST02를 더하면 coverage만 problem('없음 1개(TEST02)'), 나머지 여덟은 ok."""
    from quant.ingest import checks as ck

    targets = {"US": (CODES["US"],), "KR": (CODES["KR"], "TEST02")}
    use_fake_targets(monkeypatch, targets)
    base_rows(conn)
    before = table_counts(conn)
    proxy = ProxyConn(conn)
    lines: list[str] = []
    res = ck.run_all(proxy, days=DAYS, now=NOW, out=lines.append)
    text = "\n".join(lines)
    assert res["by"]["coverage"] == "problem", text
    assert {n: v for n, v in res["by"].items() if n != "coverage"} == {n: "ok" for n in ck.NAMES if n != "coverage"}, text
    assert res["failed"] == 0 and res["ok"] == 8 and res["problem"] == 1, text
    kr = [x for x in lines if x.startswith("KR coverage:")]
    assert len(kr) == 1 and "대상 2개" in kr[0] and "없음 1개(TEST02)" in kr[0], text
    us = [x for x in lines if x.startswith("US coverage:")]
    assert len(us) == 1 and us[0].endswith("→ 정상"), text
    assert lines[-1] == "전체: 정상 8, 점검 1, 실패 0 → coverage"
    assert_detail_snapshot_first(proxy.sqls)
    assert_coverage_after_detail(proxy.sqls)
    assert proxy.commits == 0
    for s in proxy.sqls:
        low = s.lower()
        for word in ("insert ", "update ", "delete "):
            assert word not in low
    assert table_counts(conn) == before
    # 출력에 나오는 코드는 바꾼 대상의 부분집합뿐
    allowed = {c for codes in targets.values() for c in codes}
    assert set(re.findall(r"TEST\w*", text)) <= allowed, text
    banned = ["가짜", "testq", "example", "합성 공시", "1234.5", "98765", "tiingo", "data.go.kr", "postgresql://"]
    url = os.environ.get("TEST_DATABASE_URL")
    if url:
        banned.append(url)
    for bad in banned:
        assert bad not in text


def test_runs_stale_required_source_is_ok_and_name_hidden(conn):
    """40일 전 완료 기록 하나뿐인 가짜 소스(오래 멈춤)는 점검 대상이 아니고 이름도 출력에 없다."""
    from quant.ingest import runs_check

    started = NOW - timedelta(days=40)
    _exec(conn, "insert into ingest_runs (id, source, dataset, started_at, finished_at, rows, status) "
                "values (%s, %s, %s, %s, %s, 1, 'success')",
          (9001, "fake_src_a", "fake_ds_a", started, started + timedelta(minutes=1)))
    conn.commit()
    proxy = ProxyConn(conn)
    lines: list[str] = []
    res = runs_check.run(proxy, days=DAYS, now=NOW, out=lines.append)
    text = "\n".join(lines)
    assert res["problem"] == 0, text
    assert "점검 실패" not in text and "fake_src_a" not in text and "fake_ds_a" not in text
    assert runs_check.SNAPSHOT_SQL in proxy.sqls
    assert proxy.commits == 0
