from datetime import date

import pytest

from quant.market_calendar import (
    MAX_YEAR,
    MIN_YEAR,
    is_us_session,
    next_us_session,
    us_holidays,
    us_sessions,
)


def test_supported_years():
    assert (MIN_YEAR, MAX_YEAR) == (2000, 2035)


def test_holidays_2024_exact():
    assert sorted(us_holidays(2024)) == [
        date(2024, 1, 1), date(2024, 1, 15), date(2024, 2, 19), date(2024, 3, 29),
        date(2024, 5, 27), date(2024, 6, 19), date(2024, 7, 4), date(2024, 9, 2),
        date(2024, 11, 28), date(2024, 12, 25),
    ]
    assert us_holidays(2024)[date(2024, 3, 29)] == "Good Friday"


def test_session_counts():
    assert len(us_sessions(date(2024, 1, 1), date(2024, 12, 31))) == 252
    assert len(us_sessions(date(2023, 1, 1), date(2023, 12, 31))) == 250


@pytest.mark.parametrize("d", [
    date(2021, 12, 24),  # 성탄절 토요일 → 금요일 대체
    date(2022, 6, 20),   # Juneteenth 일요일 → 월요일 대체
    date(2027, 7, 5),    # 독립기념일 일요일 → 월요일 대체
    date(2025, 4, 18),   # Good Friday
    date(2012, 10, 29),  # 특별 휴장
    date(2025, 1, 9),    # 특별 휴장
])
def test_closed(d):
    assert is_us_session(d) is False


@pytest.mark.parametrize("d", [
    date(2021, 12, 31),  # 2022 신정이 토요일 — 전년 금요일 대체 없음
    date(2021, 6, 18),   # Juneteenth 도입 전
    date(2000, 1, 3),    # 2000 신정이 토요일 — 대체 없음
])
def test_open(d):
    assert is_us_session(d) is True


def test_next_session():
    assert next_us_session(date(2024, 3, 29)) == date(2024, 4, 1)
    assert next_us_session(date(2024, 4, 1)) == date(2024, 4, 1)
    assert next_us_session(date(2035, 12, 29)) == date(2035, 12, 31)


def test_sessions_reversed_in_range_is_empty():
    assert us_sessions(date(2024, 1, 10), date(2024, 1, 1)) == []


def test_sessions_order_and_inclusive():
    got = us_sessions(date(2024, 3, 28), date(2024, 4, 2))
    assert got == [date(2024, 3, 28), date(2024, 4, 1), date(2024, 4, 2)]


@pytest.mark.parametrize("year", [1999, 2036])
def test_holidays_out_of_range(year):
    with pytest.raises(ValueError, match=str(year)):
        us_holidays(year)


@pytest.mark.parametrize("d,year", [
    (date(2036, 1, 5), 2036),    # 토요일
    (date(1999, 12, 26), 1999),  # 일요일
])
def test_is_session_out_of_range_raises_before_weekend(d, year):
    with pytest.raises(ValueError, match=str(year)):
        is_us_session(d)


@pytest.mark.parametrize("d,year", [
    (date(2036, 1, 5), 2036),
    (date(1999, 12, 31), 1999),
])
def test_next_session_out_of_range(d, year):
    with pytest.raises(ValueError, match=str(year)):
        next_us_session(d)


def test_next_session_last_supported_day():
    # 지원 범위 마지막 날(월요일)은 그 자체가 거래일.
    assert next_us_session(date(2035, 12, 31)) == date(2035, 12, 31)


@pytest.mark.parametrize("start,end,year", [
    (date(2035, 12, 28), date(2036, 1, 2), 2036),
    (date(1999, 12, 30), date(2000, 1, 5), 1999),
    (date(2036, 1, 10), date(2036, 1, 1), 2036),
])
def test_sessions_out_of_range(start, end, year):
    with pytest.raises(ValueError, match=str(year)):
        us_sessions(start, end)
