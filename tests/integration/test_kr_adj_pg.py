"""한국 수정계수 다시 계산(store.refresh_kr_adj)을 실제 Postgres에서 확인. TEST_DATABASE_URL 없으면 건너뜀.
코드는 TESTKA*만 쓰고 모두 rollback한다."""
import os
from datetime import date

import pytest

from quant.ingest import store

URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL 없음")

A, B, C = "TESTKA1", "TESTKA2", "TESTKA3"
D9, D10, D11, D12, D13 = ("2026-03-09", "2026-03-10", "2026-03-11", "2026-03-12", "2026-03-13")  # 월~금, 모두 거래일


@pytest.fixture
def conn():
    import psycopg
    c = psycopg.connect(URL)
    with c.cursor() as cur:  # 다른 테스트가 commit해 둔 한국 포털 줄이 건수에 섞이지 않게(이 트랜잭션 안에서만)
        cur.execute("delete from prices_daily where source = 'data.go.kr'")
    yield c
    c.rollback()
    c.close()


def _row(code, day, close, base, **more):
    return {"market": "KR", "code": code, "name": "가짜종목", "kind": "stock", "date": day, "close": float(close),
            "adj_factor": 1.0, "base_price": None if base is None else float(base), "source": "data.go.kr", **more}


def _put(conn, code, *days, **more):
    store.upsert_prices(conn, [_row(code, d, close, base, **more) for d, close, base in days])


def _refresh(conn, min_rows=1):
    return store.refresh_kr_adj(conn, min_rows=min_rows)


def _stored(conn, code, market="KR"):
    with conn.cursor() as cur:
        cur.execute("""select p.date, p.close, p.adj_factor, p.base_price from prices_daily p
                       join instruments i on i.id = p.instrument_id where i.market = %s and i.code = %s order by p.date""", (market, code))
        return cur.fetchall()


def _adj(conn, code, market="KR"):
    return [r[2] for r in _stored(conn, code, market)]


def _set_adj(conn, code, value):
    with conn.cursor() as cur:
        cur.execute("""update prices_daily set adj_factor = %s
                       where instrument_id = (select id from instruments where market = 'KR' and code = %s)""", (value, code))


def _counts(**want):
    return {**dict.fromkeys(("events", "events_stock", "events_etf", "rows", "unlinked", "odd", "broken", "no_base"), 0), **want}


SPLIT = [(D9, 49000, 49000), (D10, 50000, 49000), (D11, 10100, 10000), (D12, 10200, 10100)]  # D11에 5대 1 분할


def test_split_adjusts_only_earlier_rows(conn):
    _put(conn, A, *SPLIT)
    assert _adj(conn, A) == [1.0] * 4
    assert _refresh(conn) == _counts(events=1, events_stock=1, rows=2)
    assert _adj(conn, A) == pytest.approx([0.2, 0.2, 1.0, 1.0], rel=1e-12)
    adjusted = [close * f for _, close, f, _ in _stored(conn, A)]
    assert adjusted[2] / adjusted[1] - 1 == pytest.approx(0.01)
    assert [r[1] for r in _stored(conn, A)] == [49000.0, 50000.0, 10100.0, 10200.0]  # 원래 종가는 그대로


def test_second_run_changes_nothing(conn):
    _put(conn, A, *SPLIT)
    _refresh(conn)
    before = _stored(conn, A)
    assert _refresh(conn) == _counts(events=1, events_stock=1, rows=0)
    assert _stored(conn, A) == before


def test_resaving_old_rows_keeps_factor(conn):
    _put(conn, A, *SPLIT)
    _refresh(conn)
    _put(conn, A, *SPLIT)  # 매일 수집은 최근 5일을 다시 받는다(계수 1.0인 줄)
    assert _adj(conn, A) == pytest.approx([0.2, 0.2, 1.0, 1.0], rel=1e-12)
    assert _refresh(conn)["rows"] == 0


def test_newest_first_gives_same_factors(conn):
    _put(conn, A, *SPLIT)
    _refresh(conn)
    for day in reversed(SPLIT):
        _put(conn, B, day)
        _refresh(conn)
    assert _adj(conn, B) == _adj(conn, A) == pytest.approx([0.2, 0.2, 1.0, 1.0], rel=1e-12)


def test_two_events_multiply(conn):
    _put(conn, A, (D9, 10000, 10000), (D10, 5000, 5000), (D11, 5000, 5000), (D12, 1000, 1000))  # 0.5, 0.2
    assert _refresh(conn) == _counts(events=2, events_stock=2, rows=3)
    assert _adj(conn, A) == pytest.approx([0.1, 0.2, 0.2, 1.0], rel=1e-12)


def test_missing_session_blocks_event_until_filled(conn):
    _put(conn, A, SPLIT[0], SPLIT[2])
    assert _refresh(conn) == _counts(broken=1)
    assert _adj(conn, A) == [1.0, 1.0]
    _put(conn, A, SPLIT[1])
    assert _refresh(conn) == _counts(events=1, events_stock=1, rows=2)
    assert _adj(conn, A) == pytest.approx([0.2, 0.2, 1.0], rel=1e-12)


def test_null_base_is_not_event_and_counted(conn):
    for code in (A, B):
        _put(conn, code, (D10, 50000, 50000), (D11, 10100, None))
    _put(conn, C, (D10, 1000, 1000), (D11, 1000, 1000))
    assert _refresh(conn) == _counts(no_base=2)
    assert _adj(conn, A) == [1.0, 1.0]


def test_known_base_survives_null_response(conn):
    _put(conn, A, *SPLIT)
    _put(conn, A, (D11, 10100, None))
    assert _stored(conn, A)[2][3] == 10000.0
    assert _refresh(conn)["events"] == 1


def test_corrected_base_returns_factor_to_one(conn):
    _put(conn, A, *SPLIT)
    _refresh(conn)
    _put(conn, A, (D11, 50500, 50000), (D12, 51000, 50500))
    assert _refresh(conn) == _counts(rows=2)
    assert _adj(conn, A) == [1.0] * 4


def test_unlinked_counts_only_missing_previous_row(conn):
    _put(conn, A, (D9, 1000, 1000), (D10, 1000, 1000), (D11, 1000, 1000))
    _put(conn, B, (D9, 50000, 50000), (D11, 10000, 10000))  # 바로 앞 거래일 줄만 없음
    _put(conn, C, (D11, 3000, 2000))                        # 그날 처음 나온 종목은 이을 것이 없음
    assert _refresh(conn) == _counts(unlinked=1)
    assert _adj(conn, B) == [1.0, 1.0] and _adj(conn, C) == [1.0]


def test_previous_row_from_other_source_is_unlinked(conn):
    _put(conn, A, (D9, 1000, 1000), (D10, 1000, 1000), (D11, 1000, 1000))
    _put(conn, B, (D9, 50000, 50000), (D11, 10000, 10000))
    _put(conn, B, (D10, 50000, None), source="fake")
    assert _refresh(conn) == _counts(unlinked=1)
    assert _adj(conn, B) == [1.0] * 3


def _flat(conn, code, *days, **more):
    """값이 변하지 않는 보통 날들."""
    _put(conn, code, *[(d, 1000, 1000) for d in days], **more)


def test_unlinked_ignores_gaps_before_latest_day(conn):
    _flat(conn, A, D9, D10, D11, D12, D13)
    _flat(conn, B, D9, D11, D12, D13)  # 지난 날에만 앞 줄이 빠졌던 종목은 날마다 다시 세지 않는다
    assert _refresh(conn) == _counts()


def test_unlinked_counted_even_when_latest_pair_is_broken(conn):
    _flat(conn, A, D9, D10, D12)
    _flat(conn, B, D9, D12)            # D11은 통째로 빠짐: 가장 늦은 날 기준은 짝 여부와 무관하다
    assert _refresh(conn) == _counts(broken=1, unlinked=1)


def test_null_base_without_previous_row_is_not_unlinked(conn):
    _flat(conn, A, D9, D10, D11)
    _put(conn, B, (D9, 1000, 1000), (D11, 1000, None))
    assert _refresh(conn) == _counts(no_base=1)


def test_unlinked_uses_own_kind_latest_days(conn):
    _flat(conn, A, D9, D10, D11)
    _flat(conn, B, D9, D11)
    _flat(conn, C, D9, D11, kind="etf")  # ETF의 앞 저장 날은 D9이라 줄이 있다
    assert _refresh(conn) == _counts(unlinked=1, broken=1)


def test_no_base_sums_each_kind_latest_day(conn):
    _put(conn, A, (D9, 1000, 1000), (D10, 1000, None))
    _put(conn, B, (D9, 1000, 1000), (D10, 1000, 1000), (D11, 1000, None), kind="etf")
    assert _refresh(conn) == _counts(no_base=2)


def test_event_day_row_from_other_source_is_ignored(conn):
    _flat(conn, A, D9, D10, D11)
    _put(conn, B, (D9, 50000, 50000), (D10, 50000, 50000))
    _put(conn, B, (D11, 10000, 10000), source="fake")
    assert _refresh(conn) == _counts()
    assert _adj(conn, B) == [1.0] * 3


def test_unlinked_ignores_rows_from_other_source(conn):
    _flat(conn, A, D9, D10, D11)
    _flat(conn, B, D9)
    _flat(conn, B, D11, source="fake")  # 가장 늦은 날 줄이 다른 출처
    _flat(conn, C, D9, source="fake")   # 이른 줄이 다른 출처뿐이면 새로 나온 종목과 같다
    _flat(conn, C, D11)
    assert _refresh(conn) == _counts()


def test_other_source_rows_do_not_fill_min_rows(conn):
    _put(conn, A, *SPLIT)
    _put(conn, B, *SPLIT, source="fake")
    assert _refresh(conn, min_rows=2) == _counts()
    assert _adj(conn, A) == [1.0] * 4


def test_outside_calendar_is_broken_not_event(conn):
    _put(conn, A, ("2028-03-06", 50000, 50000), ("2028-03-07", 10100, 10000))
    assert _refresh(conn) == _counts(broken=1)
    assert _adj(conn, A) == [1.0, 1.0]


def test_old_gap_without_base_is_not_broken(conn):
    _put(conn, A, (D9, 1000, None), (D11, 1000, None), (D12, 1000, 1000))
    assert _refresh(conn) == _counts()


def test_ratio_out_of_range_is_odd(conn):
    _put(conn, A, (D9, 50, 50), (D10, 10000, 10000))      # 200배
    assert _refresh(conn) == _counts(odd=1)
    _put(conn, B, (D9, 10000, 10000), (D10, 50, 50))      # 0.005배
    assert _refresh(conn) == _counts(odd=2)
    assert _adj(conn, A) == _adj(conn, B) == [1.0, 1.0]


def test_ratio_limits_are_inclusive(conn):
    _put(conn, A, (D9, 100, 100), (D10, 10000, 10000))
    _put(conn, B, (D9, 10000, 10000), (D10, 100, 100))
    assert _refresh(conn) == _counts(events=2, events_stock=2, rows=2)
    assert _adj(conn, A) == pytest.approx([100.0, 1.0]) and _adj(conn, B) == pytest.approx([0.01, 1.0])


def test_small_ratio_is_not_event(conn):
    _put(conn, A, (D9, 10000, 10000), (D10, 10004, 10004), (D11, 10000, 10000))
    _put(conn, B, (D9, 10000, 10000), (D10, 10005, 10005), (D11, 10000, 10005))
    _put(conn, C, (D9, 10000, 10000), (D10, 9995, 9995), (D11, 9995, 9995))
    assert _refresh(conn) == _counts()
    assert _adj(conn, A) == _adj(conn, B) == _adj(conn, C) == [1.0] * 3
    _put(conn, C, (D10, 9994, 9994), (D11, 9994, 9994))   # 문턱을 넘으면 사건
    assert _refresh(conn) == _counts(events=1, events_stock=1, rows=1)


def test_events_counted_per_kind_with_own_days(conn):
    _put(conn, A, *SPLIT)
    _put(conn, B, *SPLIT)
    _put(conn, C, *SPLIT, kind="etf")
    assert _refresh(conn) == _counts(events=3, events_stock=2, events_etf=1, rows=6)
    _put(conn, A, (D13, 10200, 10200))
    _put(conn, B, (D13, 10200, 10200))
    _put(conn, C, ("2026-03-16", 5100, 5100), kind="etf")  # ETF만 D13이 빠짐: 주식 날짜로 이어 주지 않는다
    assert _refresh(conn) == _counts(events=3, events_stock=2, events_etf=1, broken=1, unlinked=0)


def test_other_markets_index_and_sources_untouched(conn):
    _put(conn, A, *SPLIT)
    _put(conn, A, *SPLIT, market="US", kind="etf", source="tiingo", adj_factor=0.5)
    _put(conn, B, *SPLIT, kind="index", adj_factor=0.7)
    _put(conn, C, *SPLIT, source="fake", adj_factor=0.6)
    before = [_stored(conn, A, "US"), _stored(conn, B), _stored(conn, C)]
    _put(conn, A, ("2026-03-06", 48000, 48000), source="fake", adj_factor=0.6)  # 같은 종목의 다른 출처 줄도 그대로
    assert _refresh(conn) == _counts(events=1, events_stock=1, rows=2)
    assert _adj(conn, A) == pytest.approx([0.6, 0.2, 0.2, 1.0, 1.0], rel=1e-12)
    assert [_stored(conn, A, "US"), _stored(conn, B), _stored(conn, C)] == before
    assert _adj(conn, A, "US") == [0.5] * 4 and _adj(conn, B) == [0.7] * 4 and _adj(conn, C) == [0.6] * 4


def test_non_portal_source_still_overwrites_factor(conn):
    row = {"market": "US", "code": A, "kind": "etf", "date": D9, "close": 10.0, "source": "tiingo"}
    store.upsert_prices(conn, [{**row, "adj_factor": 0.5}])
    store.upsert_prices(conn, [{**row, "adj_factor": 0.25}])
    assert _adj(conn, A, "US") == [0.25]


def test_thin_day_is_not_a_stored_day(conn):
    _put(conn, A, *SPLIT)
    _put(conn, B, (D9, 1000, 1000), (D10, 1000, 1000), (D11, 1000, 1000))
    _put(conn, B, ("2026-03-17", 1000, None))             # 한 종목만 들어온 날: 가장 늦은 저장 날로 치지 않는다
    assert _refresh(conn, min_rows=2) == _counts(events=1, events_stock=1, rows=2)
    assert _refresh(conn, min_rows=3) == _counts(rows=2)  # 저장된 날이 없으면 사건도 없으므로 1로 되돌아온다


def test_empty_db_is_all_zero(conn):
    assert _refresh(conn) == _counts()


def test_statement_timeout_restored(conn):
    def show():
        with conn.cursor() as cur:
            cur.execute("show statement_timeout")
            return cur.fetchone()[0]
    before = show()
    _put(conn, A, *SPLIT)
    _refresh(conn)
    assert show() == before


def test_migration_adds_nullable_column_idempotently(conn):
    from pathlib import Path
    sql = (Path(__file__).resolve().parents[2] / "db/migrations/0014_prices_base_price.sql").read_text(encoding="utf-8")
    _put(conn, A, (D9, 1000, 990))
    with conn.cursor() as cur:
        cur.execute(sql)
        cur.execute("""select data_type, is_nullable, column_default from information_schema.columns
                       where table_schema = current_schema() and table_name = 'prices_daily' and column_name = 'base_price'""")
        assert cur.fetchall() == [("double precision", "YES", None)]
    assert _stored(conn, A) == [(date(2026, 3, 9), 1000.0, 1.0, 990.0)]
