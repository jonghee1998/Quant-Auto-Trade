"""실제 Postgres(CI 일회용 DB)에서 filings_check.run 확인. TEST_DATABASE_URL 없으면 건너뜀.

실제 filings·ingest_runs는 지우지도 쓰지도 않는다: 연결마다 같은 모양의 임시 표를 만들고
(기본 search_path에서 pg_temp가 먼저 찾아져 이름만 쓴 filings·ingest_runs가 임시 표를 가리킨다)
합성 줄만 넣는다. 임시 표는 연결을 닫으면 사라진다.
"""
import os
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL 없음")

KST = ZoneInfo("Asia/Seoul")
NY = ZoneInfo("America/New_York")
UTC = timezone.utc
NOW = datetime(2024, 1, 10, 3, 0, tzinfo=UTC)  # 수요일 UTC 03:00 → KST 1/10 12:00, NY 1/9 22:00


@pytest.fixture
def conn():
    import psycopg
    c = psycopg.connect(URL)
    try:
        with c.cursor() as cur:
            cur.execute("create temp table filings (like public.filings including all)")
            cur.execute("create temp table ingest_runs (like public.ingest_runs including all)")
        c.commit()  # rollback 뒤에도 임시 표가 남게
        with c.cursor() as cur:
            for name in ("filings", "ingest_runs"):
                cur.execute("select n.nspname from pg_class k join pg_namespace n on n.oid = k.relnamespace "
                            "where k.oid = to_regclass(%s)", (name,))
                assert cur.fetchone()[0].startswith("pg_temp_")
                cur.execute(f"select count(*) from {name}")
                assert cur.fetchone()[0] == 0
        c.commit()
        yield c
    finally:
        c.close()


def add_filing(conn, receipt_no, market, code, kind, filed_at, source, title="합성 공시"):
    with conn.cursor() as cur:
        cur.execute("insert into filings (receipt_no, market, code, kind, title, filed_at, source) "
                    "values (%s, %s, %s, %s, %s, %s, %s)", (receipt_no, market, code, kind, title, filed_at, source))
    conn.commit()


def add_run(conn, id_, source, started_at, finished_at, status):
    with conn.cursor() as cur:
        cur.execute("insert into ingest_runs (id, source, dataset, started_at, finished_at, rows, status) "
                    "values (%s, %s, 'filings', %s, %s, 0, %s)", (id_, source, started_at, finished_at, status))
    conn.commit()


def base_rows(conn):
    add_filing(conn, "20240110000001", "KR", "TEST01", "정기", datetime(2024, 1, 10, 23, 59, 59, tzinfo=KST), "opendart")
    add_filing(conn, "0000000000-24-000001", "US", "TEST", "8-K", datetime(2024, 1, 9, 23, 59, 59, tzinfo=NY), "sec")


def counts(conn):
    with conn.cursor() as cur:
        cur.execute("select (select count(*) from filings), (select count(*) from ingest_runs)")
        r = cur.fetchone()
    conn.commit()
    return r


def check(conn, **kw):
    """run 전후 건수가 같음(쓰기 없음)을 확인하고 (결과, 출력 줄)을 돌려준다."""
    from quant.ingest.filings_check import run
    before = counts(conn)
    lines: list[str] = []
    res = run(conn, now=NOW, out=lines.append, **kw)
    after = counts(conn)
    assert before == after
    text = "\n".join(lines)
    for bad in ("TEST01", "합성 공시", "20240110000001", "0000000000-24-000001", "TESTRCPT0001", URL):
        assert bad not in text
    return res, lines


def test_a_today_eod_is_ok(conn):
    base_rows(conn)
    # KST 오늘 23:59:59는 now보다 뒤, NY 오늘 23:59:59는 UTC로 이튿날이지만 둘 다 정상
    res, lines = check(conn)
    assert res == {"ok": 2, "problem": 0, "problems": {"KR": [], "US": []}}
    assert lines[0].startswith("KR filings: 전체 1건, 최근 7일 1건, 마지막 접수일 2024-01-10(평일 0일 전)")
    assert lines[1].startswith("US filings: 전체 1건, 최근 7일 1건, 마지막 접수일 2024-01-09(평일 0일 전)")


def test_b_tomorrow_is_future(conn):
    base_rows(conn)
    add_filing(conn, "20240111000001", "KR", "TEST01", "정기", datetime(2024, 1, 11, 23, 59, 59, tzinfo=KST), "opendart")
    res, lines = check(conn)
    assert res["problems"]["KR"] == ["future 1"]
    assert res["problems"]["US"] == []
    assert lines[0].startswith("KR filings: 전체 2건, 최근 7일 1건, 마지막 접수일 2024-01-10(")


def test_c_future_does_not_hide_stale(conn):
    add_filing(conn, "20231231000001", "KR", "TEST01", "정기", datetime(2023, 12, 31, 23, 59, 59, tzinfo=KST), "opendart")
    add_filing(conn, "20240111000001", "KR", "TEST01", "정기", datetime(2024, 1, 11, 23, 59, 59, tzinfo=KST), "opendart")
    res, _ = check(conn, markets=("KR",))
    assert res["problems"]["KR"] == ["future 1", "멈춤(마지막 접수일 2023-12-31, 평일 8일)"]


def test_d_rule_violations(conn):
    base_rows(conn)
    eod = datetime(2024, 1, 10, 23, 59, 59, tzinfo=KST)
    add_filing(conn, "20240110000002", "KR", "TEST01", "정기", datetime(2024, 1, 10, 12, 0, tzinfo=KST), "opendart")
    add_filing(conn, "20240110000003", "KR", "TEST01", "정기", eod, "sec")
    add_filing(conn, "20240110000004", "KR", "TEST01", "기타", eod, "opendart")
    add_filing(conn, "20240110000005", "KR", "BAD", "정기", eod, "opendart")
    add_filing(conn, "TESTRCPT0001", "KR", "TEST01", "정기", eod, "opendart")
    res, _ = check(conn)
    assert res["problems"]["KR"] == ["not_eod 1", "bad_source 1", "bad_kind 1", "bad_code 1", "bad_receipt 1"]
    assert res["problems"]["US"] == []


def test_e_latest_run_by_started_at_then_id(conn):
    base_rows(conn)
    t = lambda h, m=0: datetime(2024, 1, 9, h, m, tzinfo=UTC)  # noqa: E731
    # 먼저 시작한 failed(끝은 더 늦음) + 나중에 시작한 success → 문제 아님
    add_run(conn, 1, "sec_filings", t(10), t(12), "failed")
    add_run(conn, 2, "sec_filings", t(11), t(11, 30), "success")
    res, _ = check(conn)
    assert res["problems"]["US"] == []
    # 나중에 시작한 줄이 failed → 최근 수집 실패(NY 날짜)
    add_run(conn, 3, "sec_filings", t(13), t(13, 5), "failed")
    res, _ = check(conn)
    assert res["problems"]["US"] == ["최근 수집 실패(2024-01-09)"]
    # started_at이 같으면 id가 큰 쪽: success(5) > failed(4)
    add_run(conn, 4, "sec_filings", t(14), t(14, 5), "failed")
    add_run(conn, 5, "sec_filings", t(14), t(14, 5), "success")
    res, _ = check(conn)
    assert res["problems"]["US"] == []
    # failed(7) > success(6)
    add_run(conn, 6, "sec_filings", t(15), t(15, 5), "success")
    add_run(conn, 7, "sec_filings", t(15), t(15, 5), "failed")
    res, _ = check(conn)
    assert res["problems"]["US"] == ["최근 수집 실패(2024-01-09)"]
    assert res["problems"]["KR"] == []  # 다른 source는 영향 없음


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
        from quant.ingest.filings_check import MARKET_SQL
        if sql == MARKET_SQL and params and params.get("market") == "KR" and not self.owner.swapped:
            self.owner.swapped = True
            return self.real.execute("select 1 / 0")  # 서버가 실패시켜 트랜잭션이 aborted 상태가 된다
        return self.real.execute(sql, params)

    def fetchone(self):
        return self.real.fetchone()


class ProxyConn:
    def __init__(self, real):
        self.real = real
        self.swapped = False
        self.rollbacks = 0

    def cursor(self):
        return ProxyCursor(self, self.real.cursor())

    def rollback(self):
        self.rollbacks += 1
        self.real.rollback()

    def commit(self):  # run은 부르지 않아야 한다
        raise AssertionError("commit 호출")


def test_f_server_error_then_rollback_recovers(conn):
    base_rows(conn)
    proxy = ProxyConn(conn)
    from quant.ingest.filings_check import run
    before = counts(conn)
    lines: list[str] = []
    res = run(proxy, now=NOW, out=lines.append)
    assert counts(conn) == before
    assert proxy.swapped
    assert proxy.rollbacks == 1
    assert res["problems"]["KR"] == ["점검 실패(DivisionByZero)"]
    assert res["problems"]["US"] == []
    assert res["ok"] == 1 and res["problem"] == 1
    assert lines[0] == "KR filings: 점검 실패(DivisionByZero)"
    assert lines[1].startswith("US filings: 전체 1건, 최근 7일 1건, 마지막 접수일 2024-01-09(")
