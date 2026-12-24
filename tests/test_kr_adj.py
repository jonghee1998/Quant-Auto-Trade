"""한국 기준가와 DB 수정계수(DB 없음). 실제 Postgres 확인은 tests/integration/test_kr_adj_pg.py."""
import json
import math
from datetime import date

import pytest

from quant.ingest import sources as S
from quant.ingest import store
from quant.ingest.http import Response


# ---------------------------------------------------------------- kr_base_price
@pytest.mark.parametrize("close, vs, flt, want", [
    (10100.0, 100.0, 1.00, 10000.0),    # 보통 날
    (9900.0, -100.0, -1.00, 10000.0),   # 내린 날
    (100.0, 0.0, 0.0, 100.0),           # 변화 없음
    (10033.0, 33.0, 0.33, 10000.0),     # 등락률은 소수 둘째 자리까지
])
def test_base_price_values(close, vs, flt, want):
    assert S.kr_base_price(close, vs, flt) == want


def test_base_price_on_split_day_differs_from_previous_close():
    previous_close = 50000.0
    base = S.kr_base_price(10100.0, 100.0, 1.00)
    assert base == 10000.0 and base / previous_close == pytest.approx(0.2)


@pytest.mark.parametrize("close, vs, flt", [
    (9900.0, 100.0, -1.00),             # 부호 빠짐
    (None, 100.0, 1.0),
    (10100.0, None, 1.0),
    (10100.0, 100.0, None),
    (math.nan, 100.0, 1.0),
    (10100.0, math.inf, 1.0),
    (10100.0, 100.0, math.nan),
    (0.0, -100.0, -100.0),              # 종가 0
    (-100.0, -200.0, -200.0),
    (100.0, 100.0, 0.0),                # 기준가 0
    (100.0, 150.0, -300.0),             # 기준가 음수(등락률은 맞아떨어져도 모름)
    (1e308, -1e308, -50.0),             # 넘침
    (1e308, 1e308 * (1 - 1e-15), 0.0),
    (5e-324, 0.0, 1.0),                 # 아주 작은 값
])
def test_base_price_unknown_is_none(close, vs, flt):
    assert S.kr_base_price(close, vs, flt) is None


def test_base_price_rate_tolerance():
    assert S.kr_base_price(10100.0, 100.0, 1.01) == 10000.0  # 0.0001 차이
    assert S.kr_base_price(10100.0, 100.0, 1.02) is None     # 0.0002 차이


# ---------------------------------------------------------------- kr_daily
def _daily(**fields):
    item = {"basDt": "20260310", "srtnCd": "TEST01", "itmsNm": "가짜종목A", "clpr": "1,010", **fields}
    body = {"response": {"body": {"totalCount": 1, "items": {"item": [item]}}}}
    [row] = S.kr_daily(lambda url, params=None, headers=None: Response(200, json.dumps(body)), "stock", date(2026, 3, 10), "FAKE")
    return row


def test_kr_daily_reads_base_from_comma_text():
    row = _daily(vs="10", fltRt="1.00")
    assert row["base_price"] == 1000.0 and row["close"] == 1010.0 and row["adj_factor"] == 1.0
    assert _daily(clpr="11,000", vs="1,000", fltRt="10.00")["base_price"] == 10000.0


@pytest.mark.parametrize("fields", [
    {}, {"vs": "10"}, {"fltRt": "1.00"}, {"vs": "-", "fltRt": "1.00"}, {"vs": "10", "fltRt": "-"},
    {"vs": "", "fltRt": "1.00"}, {"vs": "10", "fltRt": "  "}, {"vs": None, "fltRt": None},
])
def test_kr_daily_unknown_base_is_none(fields):
    row = _daily(**fields)
    assert "base_price" in row and row["base_price"] is None and row["close"] == 1010.0


# ---------------------------------------------------------------- kr_day_pairs
FRI, MON, TUE = date(2026, 3, 6), date(2026, 3, 9), date(2026, 3, 10)


def test_day_pairs_skip_only_closed_days():
    assert store.kr_day_pairs([FRI, MON]) == [(FRI, MON)]                                  # 금·월
    before, after = date(2026, 6, 2), date(2026, 6, 4)
    assert store.kr_day_pairs([before, after]) == [(before, after)]                        # 2026-06-03 평일 휴장
    assert store.kr_day_pairs([FRI, TUE]) == []                                            # 월요일이 빠짐
    assert store.kr_day_pairs([date(2026, 3, 5), FRI, TUE, date(2026, 3, 11)]) == [
        (date(2026, 3, 5), FRI), (TUE, date(2026, 3, 11))]


def test_day_pairs_outside_calendar_is_unknown():
    assert store.kr_day_pairs([date(2028, 3, 6), date(2028, 3, 7)]) == []
    assert store.kr_day_pairs([date(2027, 12, 30), date(2028, 1, 3)]) == []
    assert store.kr_day_pairs([date(2023, 12, 28), date(2024, 1, 2), date(2024, 1, 3)]) == [(date(2024, 1, 2), date(2024, 1, 3))]


def test_day_pairs_empty_and_single():
    assert store.kr_day_pairs([]) == [] and store.kr_day_pairs([MON]) == [] and store.kr_day_pairs([MON, MON]) == []


def test_day_pairs_order_and_duplicates():
    want = [(FRI, MON), (MON, TUE)]
    assert store.kr_day_pairs([FRI, MON, TUE]) == want
    assert store.kr_day_pairs([TUE, FRI, MON, TUE, FRI]) == want
    assert store.kr_day_pairs({MON, TUE, FRI}) == want


# ---------------------------------------------------------------- store (가짜 연결)
class Cur:
    """보낸 문장을 적어 두는 가짜 커서. fail_on이 든 문장에서 예외를 낸다."""
    rowcount = 0

    def __init__(self, fail_on=None):
        self.sent, self.fail_on = [], fail_on

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def _send(self, sql, params):
        self.sent.append((" ".join(sql.split()), params))
        if self.fail_on and self.fail_on in sql:
            raise RuntimeError("가짜 DB 오류")

    def execute(self, sql, params=None):
        self._send(sql, params)

    def executemany(self, sql, params):
        self._send(sql, list(params))

    def fetchall(self):
        return [("KR", "TEST01", 1)] if "instruments (market" in self.sent[0][0] else []

    def fetchone(self):
        return (0, 0, 0)


class Conn:
    def __init__(self, cur):
        self.cur = cur

    def cursor(self):
        return self.cur


def test_upsert_keeps_kr_factor_and_known_base():
    cur = Cur()
    row = {"market": "KR", "code": "TEST01", "name": "가짜종목A", "kind": "stock", "date": "2026-03-10", "close": 10100.0,
           "adj_factor": 1.0, "source": "data.go.kr"}
    assert store.upsert_prices(Conn(cur), [{**row, "base_price": 10000.0}, row]) == 2
    sql, params = cur.sent[-1]
    cols = sql.split("prices_daily (")[1].split(")")[0].split(", ")
    assert [dict(zip(cols, p))["base_price"] for p in params] == [10000.0, None]
    assert all(len(p) == len(cols) == sql.count("%s") for p in params)
    assert "base_price = coalesce(excluded.base_price, prices_daily.base_price)" in sql
    assert ("adj_factor = case when excluded.source = 'data.go.kr' then prices_daily.adj_factor "
            "else excluded.adj_factor end") in sql


def test_refresh_sets_and_restores_timeout():
    cur = Cur()
    got = store.refresh_kr_adj(Conn(cur))
    assert got == dict.fromkeys(("events", "events_stock", "events_etf", "rows", "unlinked", "odd", "broken", "no_base"), 0)
    assert cur.sent[0][0] == "set local statement_timeout = '60s'"
    assert cur.sent[-1][0] == "set local statement_timeout to default"


def test_refresh_error_propagates():
    cur = Cur(fail_on="update prices_daily")
    with pytest.raises(RuntimeError):
        store.refresh_kr_adj(Conn(cur))
    assert "update prices_daily" in cur.sent[-1][0]  # 멈춘 트랜잭션에 더 보내지 않는다(되돌리기는 부른 쪽 rollback)
