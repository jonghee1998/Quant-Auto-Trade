"""미국(NYSE) 정규장 휴장일 달력. 인터넷·외부 패키지 없이 규칙과 작은 특별 휴장 표로 계산한다.

- 조기 폐장(13:00)은 반영하지 않는다(그날도 거래일로 본다).
- 한국 달력은 quant/kr_calendar.py(2024~2027).
- 지원 연도 2000~2035(MIN_YEAR~MAX_YEAR). 특별 휴장은 미리 알 수 없으므로 범위 밖은 ValueError.

규칙: 신정(1/1), MLK(1월 셋째 월), Presidents Day(2월 셋째 월), Good Friday(부활절 이틀 전),
Memorial Day(5월 마지막 월), Juneteenth(6/19, 2022년부터), 독립기념일(7/4), Labor Day(9월 첫 월),
추수감사절(11월 넷째 목), 성탄절(12/25). 고정 날짜 휴일이 토요일이면 전날 금요일, 일요일이면
다음 월요일에 쉰다. 단 신정이 토요일이면 전년 12/31 금요일은 쉬지 않는다(NYSE 규칙).
"""
from __future__ import annotations

from datetime import date, timedelta
from functools import lru_cache

MIN_YEAR = 2000
MAX_YEAR = 2035

# 규칙으로 계산할 수 없는 특별 휴장(국가 애도일·재난 등).
SPECIAL_CLOSURES: dict[date, str] = {
    date(2001, 9, 11): "9/11 테러",
    date(2001, 9, 12): "9/11 테러",
    date(2001, 9, 13): "9/11 테러",
    date(2001, 9, 14): "9/11 테러",
    date(2004, 6, 11): "레이건 전 대통령 애도일",
    date(2007, 1, 2): "포드 전 대통령 애도일",
    date(2012, 10, 29): "허리케인 샌디",
    date(2012, 10, 30): "허리케인 샌디",
    date(2018, 12, 5): "조지 H. W. 부시 전 대통령 애도일",
    date(2025, 1, 9): "카터 전 대통령 애도일",
}


def _check_year(year: int) -> None:
    if not (MIN_YEAR <= year <= MAX_YEAR):
        raise ValueError(f"지원하지 않는 연도 {year}: 지원 범위는 {MIN_YEAR}~{MAX_YEAR}")


def _easter(year: int) -> date:
    """그레고리력 부활절(익명 그레고리력 계산식, Meeus/Jones/Butcher)."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month, day = divmod(h + l - 7 * m + 114, 31)
    return date(year, month, day + 1)


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    """month의 n번째 weekday(월=0). n은 1부터."""
    first = date(year, month, 1)
    return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))


def _last_weekday(year: int, month: int, weekday: int) -> date:
    nxt = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    last = nxt - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def _observed(d: date) -> date | None:
    """고정 날짜 휴일의 대체 휴장일. 신정이 토요일이면 대체 없음(None)."""
    if d.weekday() == 5:
        if d.month == 1 and d.day == 1:
            return None
        return d - timedelta(days=1)
    if d.weekday() == 6:
        return d + timedelta(days=1)
    return d


@lru_cache(maxsize=None)
def _holidays(year: int) -> tuple[tuple[date, str], ...]:
    out: dict[date, str] = {}

    def fixed(month: int, day: int, name: str) -> None:
        obs = _observed(date(year, month, day))
        if obs is not None:
            out[obs] = name

    fixed(1, 1, "New Year's Day")
    out[_nth_weekday(year, 1, 0, 3)] = "Martin Luther King Jr. Day"
    out[_nth_weekday(year, 2, 0, 3)] = "Presidents Day"
    out[_easter(year) - timedelta(days=2)] = "Good Friday"
    out[_last_weekday(year, 5, 0)] = "Memorial Day"
    if year >= 2022:
        fixed(6, 19, "Juneteenth")
    fixed(7, 4, "Independence Day")
    out[_nth_weekday(year, 9, 0, 1)] = "Labor Day"
    out[_nth_weekday(year, 11, 3, 4)] = "Thanksgiving Day"
    fixed(12, 25, "Christmas Day")
    for d, name in SPECIAL_CLOSURES.items():
        if d.year == year:
            out[d] = name
    return tuple(sorted(out.items()))


def us_holidays(year: int) -> dict[date, str]:
    """그해 NYSE 정규장 휴장일(평일)과 이름. 범위 밖 연도는 ValueError."""
    _check_year(year)
    return dict(_holidays(year))


@lru_cache(maxsize=None)
def _holiday_set(year: int) -> frozenset[date]:
    return frozenset(d for d, _ in _holidays(year))


def _is_session(d: date) -> bool:
    return d.weekday() < 5 and d not in _holiday_set(d.year)


def is_us_session(d: date) -> bool:
    """평일이고 휴장일이 아니면 True. 범위 밖 연도는 주말이어도 ValueError."""
    _check_year(d.year)
    return _is_session(d)


def next_us_session(d: date) -> date:
    """d가 거래일이면 d, 아니면 다음 거래일. 2035-12-31을 넘어가면 ValueError."""
    _check_year(d.year)
    while True:
        _check_year(d.year)
        if _is_session(d):
            return d
        d += timedelta(days=1)


def us_sessions(start: date, end: date) -> list[date]:
    """start~end(양 끝 포함) 거래일 오름차순. 끝점 연도를 먼저 검사하고, start > end면 빈 목록."""
    _check_year(start.year)
    _check_year(end.year)
    out: list[date] = []
    d = start
    while d <= end:
        if _is_session(d):
            out.append(d)
        d += timedelta(days=1)
    return out
