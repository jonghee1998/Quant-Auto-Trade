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


# ---------------------------------------------------------------- 밀린 거래일(behind)과 종료 코드(exit_code)
START = "2026-12-07"


def code(summary, today, start=START):
    logs = []
    return G.exit_code(summary, start, today, log=logs.append), logs


def test_behind_without_records_counts_from_start():
    assert G.behind(None, START, "2026-12-07") == 0                         # 시작일 자료는 다음 날 온다
    assert G.behind(None, START, "2026-12-10") == 3                         # 7·8·9일
    assert code({"적음": 0, "마지막 날": None}, "2026-12-14")[0] == 0       # 7~11일 = 5
    assert code({"적음": 0, "마지막 날": None}, "2026-12-15")[0] == 1       # 6


def test_exit_code_behind_boundary():
    assert G.BEHIND_MAX == 5
    s = {"적음": 1, "마지막 날": "2026-12-09"}
    assert code(s, "2026-12-10") == (0, [])                                # 어제까지 적음
    assert G.behind("2026-12-09", START, "2026-12-17") == 5 and code(s, "2026-12-17") == (0, [])
    got, logs = code(s, "2026-12-18")
    assert G.behind("2026-12-09", START, "2026-12-18") == 6 and got == 1
    assert len(logs) == 1 and "6" in logs[0]


def test_behind_skips_korean_holidays():
    # 2027-02-06~09는 주말과 설날 연휴 → 다음 거래일은 10일
    assert G.behind("2027-02-05", START, "2027-02-10") == 0
    assert G.behind("2027-02-05", START, "2027-02-11") == 1


def test_behind_outside_calendar_uses_weekdays():
    assert G.behind("2027-12-30", START, "2028-01-05") == 3                 # 12-31·1-3·1-4(달력 밖이면 휴장일을 모른다)
    assert code({"마지막 날": "2028-01-07"}, "2028-01-17")[0] == 0          # 평일 5
    assert code({"마지막 날": "2028-01-07"}, "2028-01-18")[0] == 1          # 평일 6


def test_behind_never_negative():
    for today in ("2026-12-09", "2026-12-08"):
        assert G.behind("2026-12-09", START, today) == 0
    assert G.behind("2028-01-10", START, "2028-01-05") == 0


def test_exit_code_reason_always_fails():
    for today in ("2026-12-10", "2026-12-31"):
        got, logs = code({"적음": 0, "이유": "기록에 상태 없음", "마지막 날": "2026-12-09"}, today)
        assert got == 1 and len(logs) == 1 and "기록에 상태 없음" in logs[0]
    assert code({"적음": 0, "이유": "K 없음"}, "2026-12-07")[0] == 1


def test_exit_code_pending_month_is_failure():
    s = {"적음": 1, "적은 날 수(전체)": 3, "마지막 날": "2027-01-06", "결정 미룸": "2026-12"}
    got, logs = code(s, "2027-01-07")
    assert got == 1 and len(logs) == 1
    assert "2026-12" in logs[0] and "2027-01-06" not in logs[0]             # 달 이름만
    del s["결정 미룸"]
    assert code(s, "2027-01-07") == (0, [])


def test_today_default_is_korean_date(monkeypatch):
    at = lambda s: G.kst_today(pd.Timestamp(s, tz="UTC"))  # noqa: E731
    assert at("2026-12-17 14:59") == pd.Timestamp("2026-12-17") and at("2026-12-17 15:00") == pd.Timestamp("2026-12-18")
    assert G.kst_today() == G.kst_today(pd.Timestamp.now(tz="UTC"))
    monkeypatch.setattr(G, "kst_today", lambda: pd.Timestamp("2026-12-18"))
    assert G.exit_code({"마지막 날": "2026-12-09"}, START, log=lambda *_: None) == 1
    monkeypatch.setattr(G, "kst_today", lambda: pd.Timestamp("2026-12-17"))
    assert G.exit_code({"마지막 날": "2026-12-09"}, START, log=lambda *_: None) == 0


@pytest.mark.parametrize("name", ["ledger10", "ledger_cand", "ledger16", "ledger18", "ledger21"])
def test_ledger_versions_unchanged(name):
    import importlib
    assert importlib.import_module(f"quant.forecast.{name}").VERSION == "v1"
