"""매일 장부의 미국 자료 준비 확인(us_ready): 합성 시세와 가짜 환율만, 인터넷·DB 없음."""
from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from quant import market_calendar as MC
from quant.forecast import live_guard as G

D = pd.Timestamp("2026-12-09")                                             # 수요일 → 필요한 미국 날은 2026-12-08(화)
T = pd.Timestamp("2026-12-08")
LATE_US, LATE_FX, NO_CAL = (False, "미국 시세 늦음"), (False, "환율 늦음"), (False, "미국 달력 밖")


def ser(last, value=100.0, first="2026-11-02"):
    return pd.Series(value, index=pd.bdate_range(first, last))


def test_ready_and_one_day_late():
    assert G.us_ready(ser(T), ser(T), D)[0] is True
    assert G.us_ready(ser("2026-12-07"), ser(T), D) == LATE_US


def test_spy_missing_or_not_finite_is_late():
    assert G.us_ready(pd.Series(dtype=float), ser(T), D) == LATE_US
    assert G.us_ready(None, ser(T), D) == LATE_US
    for bad in (np.nan, np.inf):
        s = ser(T)
        s[T] = bad
        assert G.us_ready(s, ser(T), D) == LATE_US


def test_hole_with_later_close_is_late():
    s = ser("2026-12-11").drop(T)                                         # 필요한 날만 빠지고 뒤 날은 있음(수집 구멍)
    assert G.us_ready(s, ser("2026-12-11"), D) == LATE_US


def test_same_day_us_close_does_not_count():
    s = ser("2026-12-09").drop(T)                                         # 한국 날짜와 같은 미국 날 값은 아직 모르는 값
    assert G.us_ready(s, ser(T), D) == LATE_US


def test_us_holiday_uses_previous_session():
    mon = pd.Timestamp("2026-12-28")                                       # 앞 금요일 2026-12-25는 미국 휴장
    assert G.us_ready(ser("2026-12-24"), ser("2026-12-24"), mon)[0] is True
    assert G.us_ready(ser("2026-12-23"), ser("2026-12-24"), mon) == LATE_US


def test_special_closure_added_by_hand_unblocks(monkeypatch):
    def clear():
        MC._holidays.cache_clear()
        MC._holiday_set.cache_clear()

    s = ser("2026-12-07")
    assert G.us_ready(s, ser(T), D) == LATE_US
    try:
        with monkeypatch.context() as m:
            m.setitem(MC.SPECIAL_CLOSURES, date(2026, 12, 8), "가짜 임시 휴장")
            clear()
            assert G.us_ready(s, ser(T), D)[0] is True
            assert G.us_ready(ser("2026-12-04"), ser(T), D) == LATE_US     # 앞 거래일 값까지 없으면 여전히 기다림
    finally:
        clear()
    assert G.us_ready(s, ser(T), D) == LATE_US


def test_fx_lag_boundary():
    assert G.FX_MAX_LAG_DAYS == 21
    one = lambda day: pd.Series([1300.0], index=[pd.Timestamp(day)])  # noqa: E731
    assert G.us_ready(ser(T), one("2026-11-17"), D)[0] is True             # 21일
    assert G.us_ready(ser(T), one("2026-11-16"), D) == LATE_FX             # 22일
    assert G.us_ready(ser(T), one("2026-12-09"), D) == LATE_FX             # t 뒤 값만 있음 → 쓸 수 있는 값이 아니다


def test_fx_missing_is_late():
    assert G.us_ready(ser(T), pd.Series(dtype=float), D) == LATE_FX
    assert G.us_ready(ser(T), None, D) == LATE_FX
    assert G.us_ready(ser(T), ser(T, np.nan), D) == LATE_FX


def test_year_outside_calendar():
    for d in ("1999-06-01", "2036-06-02"):
        d = pd.Timestamp(d)
        s = pd.Series(100.0, index=pd.bdate_range(d - pd.Timedelta(days=20), d))
        assert G.us_ready(s, s, d) == NO_CAL


@pytest.mark.parametrize("name", ["ledger10", "ledger_cand", "ledger16", "ledger18"])
def test_ledger_versions_unchanged(name):
    import importlib
    assert importlib.import_module(f"quant.forecast.{name}").VERSION == "v1"
