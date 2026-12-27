"""공시를 숫자 특성으로(종목×거래일 공시 건수·최근 공시 여부). 유료 AI 없음.

rows는 filings 표 모양(receipt_no, market, code, kind, title, filed_at). 미래 정보 방지를 위해
장 마감 뒤·휴장일에 나온 공시는 다음 거래일 특성이다. 배정 규칙은 filing_session_date 참고.
"""
from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta
from typing import Iterable

import pandas as pd

from quant.kr_calendar import next_kr_session
from quant.market_calendar import next_us_session
from quant.news_features import KST, ET, kr_session_date, session_date

_FILING_MARKETS = {
    "US": (ET, session_date, next_us_session),
    "KR": (KST, kr_session_date, next_kr_session),
}
_DATE_ONLY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
COLS = ["filing_count", "filing_recent"]


def _filing_market(market: str):
    if market not in _FILING_MARKETS:
        raise ValueError(f"지원하지 않는 market {market!r}: 'US' 또는 'KR'")
    return _FILING_MARKETS[market]


def filing_session_date(filed_at: str | date | datetime, market: str) -> date:
    """공시가 특성에 반영되는 거래일.

    (a) 날짜만 있는 공시 — 'YYYY-MM-DD' 문자열, date 객체(datetime 아님), 또는 그 시장 시간대
        (US America/New_York, KR Asia/Seoul)로 바꿨을 때 정확히 00:00:00인 시각 — 는 장 마감 뒤에
        낸 것으로 보고 그 날짜의 **다음 거래일**에 배정한다(그 날짜가 거래일이어도 다음 거래일).
        DB filings.filed_at은 timestamptz not null이라 OpenDART rcept_dt처럼 날짜만 있는 값이
        자정으로 저장되기 때문에 자정은 '날짜만'으로 본다(보수적, 미래 정보 방지).
    (b) 그 밖의 시각은 그 시장 경계로 배정한다(US 16:00 ET → session_date, KR 15:30 KST → kr_session_date).
    (c) 시간대 없는 시각은 ValueError. 배정 결과가 달력 지원 범위 밖이면 ValueError.
    """
    tz, to_session, next_session = _filing_market(market)
    if isinstance(filed_at, str):
        if _DATE_ONLY.match(filed_at):
            return next_session(date.fromisoformat(filed_at) + timedelta(days=1))
        filed_at = datetime.fromisoformat(filed_at)
    if not isinstance(filed_at, datetime):
        if isinstance(filed_at, date):
            return next_session(filed_at + timedelta(days=1))
        raise ValueError(f"filed_at 형식을 알 수 없다: {type(filed_at).__name__}")
    if filed_at.tzinfo is None:
        raise ValueError("filed_at에 시간대가 없다")
    local = filed_at.astimezone(tz)
    if local.time() == time(0, 0):
        return next_session(local.date() + timedelta(days=1))
    return to_session(filed_at)


def _empty() -> pd.DataFrame:
    idx = pd.MultiIndex.from_arrays([[], []], names=["code", "session_date"])
    return pd.DataFrame({c: pd.Series(dtype="int64") for c in COLS}, index=idx)


def filing_features(rows: Iterable[dict], market: str, kinds: Iterable[str] | None = None,
                    window: int = 5) -> pd.DataFrame:
    """종목×거래일 공시 특성: filing_count(그 거래일 건수), filing_recent(그날 포함 앞선 window 거래일 안에
    공시가 1건 이상이면 1, 아니면 0).

    - market은 'US'·'KR'(그 밖은 ValueError). rows의 market이 다른 줄은 무시한다.
    - 같은 receipt_no는 처음 것 하나만. kinds가 있으면 그 kind만(예: ['8-K']).
    - 거래일 배정은 filing_session_date: 날짜만 있는 공시('YYYY-MM-DD', date 객체, 그 시장 시간대 자정
      00:00:00 시각)는 그 날짜의 다음 거래일, 그 밖의 시각은 시장 마감 경계(US 16:00 ET, KR 15:30 KST).
      시간대 없는 시각·달력 범위 밖 배정은 ValueError(건너뛰지 않음).
    - 결과 인덱스 (code, session_date). 코드별로 첫 공시 거래일부터 마지막 공시 거래일 + window − 1
      거래일까지 모든 거래일 행을 낸다(그 시장 달력, 뒤쪽 채우기만 달력 범위 끝에서 자른다).
    - 빈 입력은 같은 열의 빈 DataFrame.
    """
    _, _, next_session = _filing_market(market)
    if window < 1:
        raise ValueError("window는 1 이상이어야 한다")
    kind_set = set(kinds) if kinds is not None else None
    seen: set = set()
    recs = []
    for r in rows:
        if r.get("market") != market:
            continue
        if r["receipt_no"] in seen:
            continue
        seen.add(r["receipt_no"])
        if kind_set is not None and r.get("kind") not in kind_set:
            continue
        recs.append((r["code"], filing_session_date(r["filed_at"], market)))
    if not recs:
        return _empty()

    counts: dict[str, dict[date, int]] = {}
    for code, d in recs:
        by_day = counts.setdefault(code, {})
        by_day[d] = by_day.get(d, 0) + 1

    out = []
    for code in sorted(counts):
        by_day = counts[code]
        days = [min(by_day)]
        last = max(by_day)
        while days[-1] < last:
            days.append(next_session(days[-1] + timedelta(days=1)))
        for _ in range(window - 1):
            try:
                days.append(next_session(days[-1] + timedelta(days=1)))
            except ValueError:  # 달력 범위 끝: 뒤쪽 채우기만 자른다
                break
        cnt = pd.Series([by_day.get(d, 0) for d in days], dtype="int64")
        recent = (cnt.rolling(window, min_periods=1).sum() > 0).astype("int64")
        idx = pd.MultiIndex.from_product([[code], pd.DatetimeIndex(days)], names=["code", "session_date"])
        out.append(pd.DataFrame({"filing_count": cnt.values, "filing_recent": recent.values}, index=idx))
    return pd.concat(out)
