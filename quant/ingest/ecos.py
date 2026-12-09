"""한국은행 ECOS 통계(기준금리·국고채 3년·원/달러·소비자물가)를 macro_series용 행으로 바꾼다.

출처: ECOS `StatisticSearch` — https://ecos.bok.or.kr/api/StatisticSearch/{키}/json/kr/{시작}/{끝}/{통계표}/{주기}/{시작일}/{종료일}/{항목}
키는 `ECOS_KEY`(호출하는 쪽이 넘긴다). 키가 URL 경로에 들어가므로 URL·HttpError 메시지·응답 본문은 로그에 쓰지 않는다.
EcosError에는 응답 코드 문자열만 담는다(MESSAGE·키·URL 없음).

통계표·항목 코드는 틀릴 수 있다 — 첫 실행에서 계열별 건수로 확인한다(0건이면 코드를 의심).

계열 이름은 기존 FRED 계열(DEXKOUS 등)과 겹치지 않게 KR_ 접두어를 쓴다.

미래 데이터 금지(고정 규칙이라 같은 값을 다시 받아도 같은 키):
- 일(D): ref_date = 기준일, release_date = ref_date + 1일.
- 월(M): ref_date = 그 달 1일, release_date = 다음 달 1일 + 14일(보수적).
월 계열은 발표가 다음 달 중순쯤이라 days가 작아도 최근 MONTHLY_LOOKBACK개월을 늘 다시 받는다.

네트워크는 주입된 Fetch로만 한다.
"""
from __future__ import annotations

import math
import time
from datetime import date, datetime, timedelta
from typing import Callable
from urllib.parse import quote

from .http import Fetch, get_json

BASE_URL = "https://ecos.bok.or.kr/api/StatisticSearch"
SOURCE = "ecos"
MONTHLY_LOOKBACK = 3  # 월 계열은 시작 달에서 이만큼 앞의 달부터 받는다

# 이름 → (통계표코드, 주기 D|M, 항목코드, 설명)
SERIES: dict[str, tuple[str, str, str, str]] = {
    "KR_BASE_RATE": ("722Y001", "D", "0101000", "한국은행 기준금리 %"),
    "KR_KTB3Y": ("817Y002", "D", "010200000", "국고채 3년 %"),
    "KR_USDKRW": ("731Y001", "D", "0000001", "원/미국달러 매매기준율"),
    "KR_CPI": ("901Y009", "M", "0", "소비자물가지수 총지수"),
}


class EcosError(RuntimeError):
    """메시지에는 응답 코드 문자열만 담는다."""


def _add_months(d: date, n: int) -> date:
    idx = d.year * 12 + (d.month - 1) + n
    return date(idx // 12, idx % 12 + 1, 1)


def release_for(cycle: str, ref: date) -> tuple[date, date]:
    """(ref_date, release_date). D: ref+1일. M: ref는 그 달 1일, 발표는 다음 달 1일+14일."""
    if cycle == "D":
        return ref, ref + timedelta(days=1)
    if cycle == "M":
        first = ref.replace(day=1)
        return first, _add_months(first, 1) + timedelta(days=14)
    raise ValueError(f"주기는 D 또는 M: {cycle}")


def period_for(cycle: str, start: date, end: date) -> tuple[str, str]:
    if cycle == "D":
        return start.strftime("%Y%m%d"), end.strftime("%Y%m%d")
    if cycle == "M":
        return _add_months(start, -MONTHLY_LOOKBACK).strftime("%Y%m"), end.strftime("%Y%m")
    raise ValueError(f"주기는 D 또는 M: {cycle}")


def _parse_time(cycle: str, text) -> date | None:
    s = str(text or "").strip()
    fmt, n = ("%Y%m%d", 8) if cycle == "D" else ("%Y%m", 6)
    if len(s) != n or not s.isdigit():
        return None
    try:
        return datetime.strptime(s, fmt).date()
    except ValueError:
        return None


def _parse_value(text) -> float | None:
    try:
        v = float(str(text).strip().replace(",", ""))
    except ValueError:
        return None
    return v if math.isfinite(v) else None


def fetch_series(fetch: Fetch, key: str, name: str, start: date, end: date, *, page_size: int = 1000,
                 max_calls: int = 20, retries: int = 2,
                 sleep: Callable[[float], None] = time.sleep) -> tuple[list[dict], dict]:
    """계열 하나의 값을 받아 macro_series 행으로 바꾼다."""
    if name not in SERIES:
        raise ValueError(f"모르는 계열: {name}")
    if start > end:
        raise ValueError("기간은 시작 ≤ 끝이어야 한다")
    stat, cycle, item, _ = SERIES[name]
    p_start, p_end = period_for(cycle, start, end)
    meta: dict = {"calls": 0, "rows": 0, "truncated": False, "dropped_bad_value": 0, "dropped_bad_date": 0,
                  "dropped_future": 0, "duplicates": 0, "period": (p_start, p_end)}
    rows: list[dict] = []
    seen: set[date] = set()
    safe_key = quote(key, safe="")
    first, total = 1, 1
    while first <= total:
        if meta["calls"] >= max_calls:
            meta["truncated"] = True
            break
        last = first + page_size - 1
        url = f"{BASE_URL}/{safe_key}/json/kr/{first}/{last}/{stat}/{cycle}/{p_start}/{p_end}/{item}"
        meta["calls"] += 1
        data = get_json(fetch, url, None, None, source="ecos", retries=retries, sleep=sleep)
        if not isinstance(data, dict):
            raise EcosError("응답 형식")
        result = data.get("RESULT")
        body = data.get("StatisticSearch")
        if isinstance(result, dict) and not isinstance(body, dict):
            code = str(result.get("CODE"))
            if code == "INFO-200":
                break
            raise EcosError(f"ecos {code}")
        if not isinstance(body, dict):
            raise EcosError("응답 형식")
        try:
            total = int(body.get("list_total_count") or 0)
        except (TypeError, ValueError):
            total = 0
        items = body.get("row")
        for it in items if isinstance(items, list) else []:
            if not isinstance(it, dict):
                continue
            ref = _parse_time(cycle, it.get("TIME"))
            if ref is None:
                meta["dropped_bad_date"] += 1
                continue
            value = _parse_value(it.get("DATA_VALUE"))
            if value is None:
                meta["dropped_bad_value"] += 1
                continue
            ref, rel = release_for(cycle, ref)
            if ref > end:
                meta["dropped_future"] += 1
                continue
            if ref in seen:
                meta["duplicates"] += 1
                continue
            seen.add(ref)
            rows.append({"series": name, "ref_date": ref.isoformat(), "release_date": rel.isoformat(),
                         "value": value, "source": SOURCE})
        first = last + 1
    meta["rows"] = len(rows)
    return rows, meta
