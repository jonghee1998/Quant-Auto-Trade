"""기준가 없이 급변한 날 찾기(store.kr_suspect_days)를 실제 Postgres에서 확인. TEST_DATABASE_URL 없으면 건너뜀.
코드는 TESTKS*만 쓰고 모두 rollback한다."""
import os
from datetime import date

import pytest

from quant.ingest import store

URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL 없음")

A, B, C = "TESTKS1", "TESTKS2", "TESTKS3"
D9, D10, D11, D12, D13 = (date(2026, 3, d) for d in (9, 10, 11, 12, 13))  # 월~금, 모두 거래일
SINCE, BEFORE = date(2026, 3, 1), date(2026, 4, 1)


@pytest.fixture
def conn():
    import psycopg
    c = psycopg.connect(URL)
    with c.cursor() as cur:  # 다른 테스트가 commit해 둔 포털 줄·기록이 섞이지 않게(이 트랜잭션 안에서만)
        cur.execute("delete from prices_daily where source = 'data.go.kr'")
        cur.execute("delete from ingest_runs where source = 'data.go.kr'")
    yield c
    c.rollback()
    c.close()


def _put(conn, code, *days, kind="stock", source="data.go.kr"):
    """days: (날짜, 종가) 또는 (날짜, 종가, 기준가)."""
    store.upsert_prices(conn, [
        {"market": "KR", "code": code, "name": "가짜종목", "kind": kind, "date": d, "close": float(close), "adj_factor": 1.0,
         "base_price": float(base[0]) if base else None, "source": source} for d, close, *base in days])


def _suspects(conn, since=SINCE, before=BEFORE, limit=10, min_rows=1):
    return store.kr_suspect_days(conn, since, before, limit, min_rows=min_rows)


def _record(conn, dataset, status, days_ago, source="data.go.kr"):
    with conn.cursor() as cur:
        cur.execute("""insert into ingest_runs (source, dataset, started_at, finished_at, rows, status)
                       values (%s, %s, now() - make_interval(days => %s), now() - make_interval(days => %s), 0, %s)""",
                    (source, dataset, days_ago, days_ago, status))


@pytest.mark.parametrize("close,found", [
    (2000, True), (100000, True),        # −80% · +900%
    (7100, False), (13000, False),       # −29% · +30%
    (6900, False), (13100, False),       # 정확히 ±31%
    (6890, True), (13110, True)])
def test_only_big_jumps_are_suspect(conn, close, found):
    _put(conn, A, (D10, 10000), (D11, close))
    _put(conn, B, (D10, 5000), (D11, 5000))
    assert _suspects(conn) == ([("stock", D11)] if found else [])


def test_day_with_any_base_price_is_not_suspect(conn):
    _put(conn, A, (D10, 10000), (D11, 2000))
    _put(conn, B, (D10, 5000), (D11, 5000, 5000))
    assert _suspects(conn) == []


def test_base_price_of_other_kind_does_not_hide_day(conn):
    _put(conn, A, (D10, 10000), (D11, 2000))
    _put(conn, C, (D10, 5000), (D11, 5000, 5000), kind="etf")
    assert _suspects(conn) == [("stock", D11)]


def test_previous_day_with_base_price_still_links(conn):
    _put(conn, A, (D10, 10000, 10000), (D11, 2000))
    assert _suspects(conn) == [("stock", D11)]


def test_missing_session_between_is_not_suspect(conn):
    _put(conn, A, (D9, 10000), (D11, 2000))
    assert _suspects(conn) == []
    _put(conn, B, (D10, 5000))  # 가운데 날이 저장돼도 그 종목의 앞 날 줄이 없으면 모름
    assert _suspects(conn) == []


def test_thin_day_is_not_a_stored_day(conn):
    _put(conn, A, (D10, 10000), (D11, 2000))
    assert _suspects(conn, min_rows=2) == []
    assert store.kr_suspect_days(conn, SINCE, BEFORE, 10) == []  # 기본은 100줄 이상


def test_window_is_since_inclusive_before_exclusive(conn):
    _put(conn, A, (D9, 10000), (D10, 2000), (D11, 10000), (D12, 2000))
    assert _suspects(conn) == [("stock", D12), ("stock", D11), ("stock", D10)]
    assert _suspects(conn, since=D10, before=D12) == [("stock", D11), ("stock", D10)]  # 앞 날은 since보다 이르다
    assert _suspects(conn, since=D11, before=D12) == [("stock", D11)]


@pytest.mark.parametrize("status,days_ago,source,found", [
    ("failed", 1, "data.go.kr", False), ("success", 6, "data.go.kr", False), ("partial", 6, "data.go.kr", False),
    ("failed", 8, "data.go.kr", True), ("success", 8, "data.go.kr", True),
    ("running", 1, "data.go.kr", True), ("failed", 1, "fake_src", True)])
def test_recent_finished_run_hides_day(conn, status, days_ago, source, found):
    _put(conn, A, (D10, 10000), (D11, 2000))
    _record(conn, f"stock:{D11}", status, days_ago, source)
    _record(conn, f"etf:{D11}", "failed", 1)     # 다른 종류·다른 날의 기록은 상관없다
    _record(conn, f"stock:{D10}", "failed", 1)
    assert _suspects(conn) == ([("stock", D11)] if found else [])


def test_recent_failure_does_not_block_other_days(conn):
    _put(conn, A, (D9, 10000), (D10, 2000), (D11, 10000))
    _record(conn, f"stock:{D11}", "failed", 1)
    assert _suspects(conn, limit=1) == [("stock", D10)]


def test_limit_takes_latest_first_stock_before_etf(conn):
    prices = (D9, 10000), (D10, 2000), (D11, 10000)
    _put(conn, A, *prices)
    _put(conn, C, *prices, kind="etf")
    assert _suspects(conn) == [("stock", D11), ("etf", D11), ("stock", D10), ("etf", D10)]
    assert _suspects(conn, limit=3) == [("stock", D11), ("etf", D11), ("stock", D10)]


def test_index_and_other_source_are_ignored(conn):
    _put(conn, A, (D10, 10000), (D11, 2000), kind="index")
    _put(conn, B, (D10, 10000), (D11, 2000), source="fake")
    assert _suspects(conn) == []


def test_statement_timeout_restored_after_suspect_query(conn):
    def show():
        with conn.cursor() as cur:
            cur.execute("show statement_timeout")
            return cur.fetchone()[0]
    before = show()
    _put(conn, A, (D10, 10000), (D11, 2000))
    assert _suspects(conn) and show() == before


def test_empty_db_has_no_suspects(conn):
    assert _suspects(conn) == []
