"""한국(KRX) 정규장 휴장일 달력. 인터넷·외부 패키지 없이 고정 휴일과 작은 특별 휴장 표로 계산한다.

- 지원 연도 2024~2027(KR_MIN_YEAR~KR_MAX_YEAR). 범위 밖은 ValueError.
- 고정 날짜 휴장: 신정(1/1), 삼일절(3/1), 근로자의날(5/1), 어린이날(5/5), 현충일(6/6),
  광복절(8/15), 개천절(10/3), 한글날(10/9), 성탄절(12/25), 연말 휴장(12/31). 평일일 때만 의미가 있다.
- 음력 명절·선거일·대체공휴일·임시공휴일은 규칙으로 계산하지 않고 KR_SPECIAL_CLOSURES 표에만 둔다.
- 조기·지연 개장은 반영하지 않는다(그날도 거래일로 본다).
- 표가 틀릴 수 있으므로 수집 생략에는 is_kr_weekend(토·일)만 쓰고, 휴장일 표는 점검 경고에만 쓴다.
"""
from __future__ import annotations

from datetime import date, timedelta

KR_MIN_YEAR = 2024
KR_MAX_YEAR = 2027

# 매년 같은 날짜의 휴장일 (월, 일) -> 이름.
_FIXED_CLOSURES: dict[tuple[int, int], str] = {
    (1, 1): "신정",
    (3, 1): "삼일절",
    (5, 1): "근로자의날(노동절)",
    (5, 5): "어린이날",
    (6, 6): "현충일",
    (8, 15): "광복절",
    (10, 3): "개천절",
    (10, 9): "한글날",
    (12, 25): "성탄절",
    (12, 31): "연말",  # 화면 글이 뒤에 ' 휴장'을 붙인다
}

# 출처: KRX 연간 휴장일 공지·관공서 공휴일 규정(계획 작성 2026-12-06 기준, 인터넷 재확인 못함).
# 2026년 중 새로 정해진 공휴일·임시공휴일(예: 제헌절 7/17 재지정 여부)은 반영 안 됐을 수 있음
# — 확인되면 이 표에만 더한다. 2027은 규정으로 계산, KRX 공지(보통 12월 말) 확인 전,
# 제헌절 등 새 공휴일·임시공휴일 미반영. 조기·지연 개장은 반영 안 함.
KR_SPECIAL_CLOSURES: dict[date, str] = {
    # 2024
    date(2024, 2, 9): "설날",
    date(2024, 2, 12): "설날 대체공휴일",
    date(2024, 4, 10): "국회의원 선거",
    date(2024, 5, 6): "어린이날 대체공휴일",
    date(2024, 5, 15): "부처님오신날",
    date(2024, 9, 16): "추석",
    date(2024, 9, 17): "추석",
    date(2024, 9, 18): "추석",
    date(2024, 10, 1): "국군의날 임시공휴일",
    # 2025
    date(2025, 1, 27): "임시공휴일",
    date(2025, 1, 28): "설날",
    date(2025, 1, 29): "설날",
    date(2025, 1, 30): "설날",
    date(2025, 3, 3): "삼일절 대체공휴일",
    date(2025, 5, 6): "어린이날·부처님오신날 대체공휴일",
    date(2025, 6, 3): "대통령 선거",
    date(2025, 10, 6): "추석",
    date(2025, 10, 7): "추석",
    date(2025, 10, 8): "추석 대체공휴일",
    # 2026
    date(2026, 2, 16): "설날",
    date(2026, 2, 17): "설날",
    date(2026, 2, 18): "설날",
    date(2026, 3, 2): "삼일절 대체공휴일",
    date(2026, 5, 25): "부처님오신날 대체공휴일",
    date(2026, 6, 3): "지방선거",
    date(2026, 8, 17): "광복절 대체공휴일",
    date(2026, 9, 24): "추석",
    date(2026, 9, 25): "추석",
    date(2026, 10, 5): "개천절 대체공휴일",
    # 2027 (관공서 공휴일 규정으로 계산)
    date(2027, 2, 8): "설날",
    date(2027, 2, 9): "설날 대체공휴일",
    date(2027, 5, 13): "부처님오신날",
    date(2027, 8, 16): "광복절 대체공휴일",
    date(2027, 9, 14): "추석",
    date(2027, 9, 15): "추석",
    date(2027, 9, 16): "추석",
    date(2027, 10, 4): "개천절 대체공휴일",
    date(2027, 10, 11): "한글날 대체공휴일",
    date(2027, 12, 27): "성탄절 대체공휴일",
}


def _check_year(year: int) -> None:
    if not (KR_MIN_YEAR <= year <= KR_MAX_YEAR):
        raise ValueError(
            f"지원하지 않는 연도 {year}: 한국 달력 지원 범위는 {KR_MIN_YEAR}~{KR_MAX_YEAR}"
        )


def is_kr_weekend(d: date) -> bool:
    """토·일이면 True. 연도 제한 없음(수집 생략용)."""
    return d.weekday() >= 5


def kr_holidays(year: int) -> dict[date, str]:
    """그해 평일 휴장일 -> 이름. 주말에 걸친 공휴일은 넣지 않는다."""
    _check_year(year)
    out: dict[date, str] = {}
    for (m, dd), name in _FIXED_CLOSURES.items():
        d = date(year, m, dd)
        if not is_kr_weekend(d):
            out[d] = name
    for d, name in KR_SPECIAL_CLOSURES.items():
        if d.year == year and not is_kr_weekend(d):
            out.setdefault(d, name)
    return dict(sorted(out.items()))


def is_kr_session(d: date) -> bool:
    """KRX 정규장 거래일이면 True. 토·일·휴장일은 False, 범위 밖 연도는 ValueError."""
    _check_year(d.year)
    if is_kr_weekend(d):
        return False
    return d not in kr_holidays(d.year)


def next_kr_session(d: date) -> date:
    """d가 거래일이면 d, 아니면 그다음 첫 거래일. 지원 범위를 넘으면 ValueError."""
    _check_year(d.year)
    while not is_kr_session(d):  # 범위를 넘어가면 is_kr_session이 ValueError
        d += timedelta(days=1)
    return d


def kr_sessions(start: date, end: date) -> list[date]:
    """start~end(양 끝 포함) 거래일 목록. start > end면 빈 목록."""
    if start > end:
        return []
    for y in range(start.year, end.year + 1):
        _check_year(y)
    holidays: dict[date, str] = {}
    for y in range(start.year, end.year + 1):
        holidays.update(kr_holidays(y))
    out: list[date] = []
    d = start
    while d <= end:
        if not is_kr_weekend(d) and d not in holidays:
            out.append(d)
        d += timedelta(days=1)
    return out
