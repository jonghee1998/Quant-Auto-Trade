"""수집 결과 품질 점검. 문제는 막지 않고 목록으로 돌려준다(ingest_runs에 기록)."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

from quant.kr_calendar import KR_MAX_YEAR, KR_MIN_YEAR, is_kr_session, kr_sessions
from quant.market_calendar import MAX_YEAR, MIN_YEAR, is_us_session, us_sessions


def check_prices(rows: list[dict], max_jump: float = 0.5) -> list[str]:
    issues: list[str] = []
    seen: set[tuple] = set()
    by_code: dict[tuple, list[dict]] = defaultdict(list)
    for r in rows:
        key = (r["market"], r["code"], r["date"])
        if key in seen:
            issues.append(f"중복 {r['market']}:{r['code']} {r['date']}")
        seen.add(key)
        hi, lo = r.get("high"), r.get("low")
        if hi is not None and lo is not None and hi < lo:
            issues.append(f"고가<저가 {r['code']} {r['date']}")
        by_code[(r["market"], r["code"])].append(r)
    for (_, code), rs in by_code.items():
        rs.sort(key=lambda r: r["date"])
        for a, b in zip(rs, rs[1:]):
            pa, pb = a["close"] * a.get("adj_factor", 1), b["close"] * b.get("adj_factor", 1)
            if pa > 0 and abs(pb / pa - 1) > max_jump:
                issues.append(f"급변 {code} {b['date']} {pb / pa - 1:+.0%}")
    for (market, code), rs in by_code.items():
        if market == "US":
            issues.extend(_us_calendar_issues(code, rs))
    issues.extend(_kr_calendar_issues(by_code))
    return issues


def _calendar_date(raw, min_year: int = MIN_YEAR, max_year: int = MAX_YEAR) -> date | None:
    """달력 점검에 쓸 수 있는 날짜만 돌려준다: 표준 YYYY-MM-DD이고 달력 지원 연도 안."""
    if not isinstance(raw, str):
        return None
    try:
        d = date.fromisoformat(raw)
    except ValueError:
        return None
    if d.isoformat() != raw or not min_year <= d.year <= max_year:
        return None
    return d


def is_us_holiday_date(raw) -> bool:
    """미국 시장이 쉰 날인가. 점검 문구·버리기·수정계수 이어 고치기가 모두 이 판단을 쓴다.
    표준 날짜가 아니거나 달력 밖 연도면 모르는 것이므로 False(버리지 않는다)."""
    d = _calendar_date(raw)
    try:
        return d is not None and not is_us_session(d)
    except ValueError:
        return False


def split_us_holiday_rows(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """(남길 줄, 버릴 줄). 미국 시세 가운데 휴장일 줄만 버린다. 다른 시장·모르는 날짜는 남긴다."""
    kept: list[dict] = []
    dropped: list[dict] = []
    for r in rows:
        (dropped if r.get("market") == "US" and is_us_holiday_date(r.get("date")) else kept).append(r)
    return kept, dropped


def _us_calendar_issues(code: str, rows: list[dict]) -> list[str]:
    """미국 시세: NYSE 휴장일 행과 관측 구간 안의 빠진 거래일. 예외를 밖으로 내지 않는다."""
    issues: list[str] = []
    try:
        raws = sorted({r["date"] for r in rows if isinstance(r["date"], str)})
        parsed = [(raw, _calendar_date(raw)) for raw in raws]
        for raw, d in parsed:
            if is_us_holiday_date(raw):
                issues.append(f"휴장일 행 {code} {raw}")
        missing: list[date] = []
        for (_, a), (_, b) in zip(parsed, parsed[1:]):
            if a is None or b is None:
                continue
            missing.extend(us_sessions(a + timedelta(days=1), b - timedelta(days=1)))
        if missing:
            issues.append(f"결측 {code} {len(missing)}일(첫 {missing[0].isoformat()})")
    except ValueError:
        pass
    return issues


def _kr_calendar_issues(by_code: dict) -> list[str]:
    """한국 시세: 휴장일 행(날짜별 묶음)과 코드별 관측 구간 안의 빠진 거래일. 예외를 밖으로 내지 않는다."""
    holiday_codes: dict[str, set] = defaultdict(set)
    missing_lines: list[str] = []
    for (market, code), rs in by_code.items():
        if market != "KR":
            continue
        try:
            raws = sorted({r["date"] for r in rs if isinstance(r["date"], str)})
            parsed = [_calendar_date(raw, KR_MIN_YEAR, KR_MAX_YEAR) for raw in raws]
            for raw, d in zip(raws, parsed):
                if d is not None and not is_kr_session(d):
                    holiday_codes[raw].add(code)
            missing: list[date] = []
            for a, b in zip(parsed, parsed[1:]):
                if a is None or b is None:
                    continue
                missing.extend(kr_sessions(a + timedelta(days=1), b - timedelta(days=1)))
            if missing:
                missing_lines.append(f"결측 {code} {len(missing)}일(첫 {missing[0].isoformat()})")
        except ValueError:
            continue
    out = [f"휴장일 행 KR {raw} {len(c)}종목" for raw, c in sorted(holiday_codes.items())]
    return out + missing_lines
