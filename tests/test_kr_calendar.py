from datetime import date

import pytest

from quant.kr_calendar import (
    KR_MAX_YEAR,
    KR_MIN_YEAR,
    KR_SPECIAL_CLOSURES,
    is_kr_session,
    is_kr_weekend,
    kr_holidays,
    kr_sessions,
    next_kr_session,
)


def test_supported_range():
    assert (KR_MIN_YEAR, KR_MAX_YEAR) == (2024, 2027)


def test_2024_weekday_holidays_exact():
    expected = {
        # 고정 9일 (5/5는 일요일이라 빠짐)
        date(2024, 1, 1), date(2024, 3, 1), date(2024, 5, 1), date(2024, 6, 6),
        date(2024, 8, 15), date(2024, 10, 3), date(2024, 10, 9), date(2024, 12, 25),
        date(2024, 12, 31),
        # 표 9일
        date(2024, 2, 9), date(2024, 2, 12), date(2024, 4, 10), date(2024, 5, 6),
        date(2024, 5, 15), date(2024, 9, 16), date(2024, 9, 17), date(2024, 9, 18),
        date(2024, 10, 1),
    }
    got = kr_holidays(2024)
    assert set(got) == expected
    assert len(got) == 18
    assert all(isinstance(n, str) and n for n in got.values())


@pytest.mark.parametrize("year,count", [(2024, 244), (2025, 242), (2026, 245), (2027, 247)])
def test_session_counts(year, count):
    assert len(kr_sessions(date(year, 1, 1), date(year, 12, 31))) == count


@pytest.mark.parametrize(
    "d", [date(2025, 1, 27), date(2025, 10, 8), date(2026, 8, 17), date(2024, 12, 31)]
)
def test_representative_closures(d):
    assert is_kr_session(d) is False


@pytest.mark.parametrize("d", [date(2025, 12, 30), date(2026, 2, 19)])
def test_representative_sessions(d):
    assert is_kr_session(d) is True


def test_weekend_holiday_not_in_holidays():
    d = date(2026, 6, 6)  # 현충일, 토요일
    assert d.weekday() == 5
    assert d not in kr_holidays(2026)
    assert is_kr_session(d) is False


def test_weekend_is_not_session():
    assert is_kr_session(date(2025, 12, 27)) is False  # 토
    assert is_kr_session(date(2025, 12, 28)) is False  # 일


@pytest.mark.parametrize("d", [date(2023, 12, 29), date(2028, 1, 3)])
def test_out_of_range_raises(d):
    with pytest.raises(ValueError, match="2024~2027"):
        is_kr_session(d)
    with pytest.raises(ValueError):
        kr_holidays(d.year)
    with pytest.raises(ValueError):
        kr_sessions(d, d)


def test_kr_sessions_spanning_out_of_range_raises():
    with pytest.raises(ValueError):
        kr_sessions(date(2027, 12, 1), date(2028, 1, 10))


def test_kr_sessions_empty_and_inclusive():
    assert kr_sessions(date(2025, 3, 5), date(2025, 3, 4)) == []
    # 2025-03-04(화)~2025-03-07(금): 양 끝 포함 4일
    got = kr_sessions(date(2025, 3, 4), date(2025, 3, 7))
    assert got == [date(2025, 3, 4), date(2025, 3, 5), date(2025, 3, 6), date(2025, 3, 7)]
    # 휴장일만 있는 구간은 빈 목록
    assert kr_sessions(date(2025, 10, 6), date(2025, 10, 8)) == []
    # 주말 포함 구간: 금~월
    assert kr_sessions(date(2025, 12, 26), date(2025, 12, 29)) == [
        date(2025, 12, 26), date(2025, 12, 29)
    ]


def test_cross_year_sessions():
    got = kr_sessions(date(2024, 12, 30), date(2025, 1, 2))
    assert got == [date(2024, 12, 30), date(2025, 1, 2)]


def test_is_kr_weekend_no_year_limit():
    assert is_kr_weekend(date(2030, 1, 5)) is True  # 토
    assert is_kr_weekend(date(2030, 1, 6)) is True  # 일
    assert is_kr_weekend(date(2030, 1, 7)) is False  # 월


def test_special_table_size():
    # 2024년 9일 + 2025년 10일 + 2026년 10일 + 2027년 10일
    assert len(KR_SPECIAL_CLOSURES) == 39


def test_2027_weekday_holidays_exact():
    expected = {
        # 고정 4일 (5/1 토, 6/6 일, 8/15 일, 10/3 일, 10/9 토, 12/25 토는 빠짐)
        date(2027, 1, 1), date(2027, 3, 1), date(2027, 5, 5), date(2027, 12, 31),
        # 표 10일 (규정으로 계산한 대체공휴일 포함)
        date(2027, 2, 8), date(2027, 2, 9), date(2027, 5, 13), date(2027, 8, 16),
        date(2027, 9, 14), date(2027, 9, 15), date(2027, 9, 16), date(2027, 10, 4),
        date(2027, 10, 11), date(2027, 12, 27),
    }
    assert set(kr_holidays(2027)) == expected


@pytest.mark.parametrize("d", [date(2027, 2, 9), date(2027, 12, 27)])
def test_2027_representative_closures(d):
    assert is_kr_session(d) is False


def test_2027_representative_session():
    assert is_kr_session(date(2027, 2, 10)) is True


def test_next_kr_session():
    # 토(2/6) → 일(2/7) → 설날(2/8) → 대체공휴일(2/9) → 2/10(수)
    assert next_kr_session(date(2027, 2, 6)) == date(2027, 2, 10)
    # 거래일은 그대로
    assert next_kr_session(date(2027, 2, 10)) == date(2027, 2, 10)
    assert next_kr_session(date(2025, 12, 30)) == date(2025, 12, 30)
    # 연말 휴장 → 다음 해 첫 거래일
    assert next_kr_session(date(2024, 12, 31)) == date(2025, 1, 2)


def test_next_kr_session_out_of_range_raises():
    with pytest.raises(ValueError):
        next_kr_session(date(2027, 12, 31))  # 다음 거래일이 2028년
    with pytest.raises(ValueError):
        next_kr_session(date(2023, 12, 29))
    with pytest.raises(ValueError):
        next_kr_session(date(2028, 1, 3))
