"""매일 장부 공용 안전 확인 — 한국 거래일 d의 신호에 쓸 미국 자료가 다 왔는지만 본다. 주문 코드 없음.

round10.us_on_kr은 d보다 이른 마지막 미국 종가 × 환율을 쓰고, 그 종가가 아직 없으면 더 옛 값을 이어 쓴다. 장부는 한 번 적은 날을
고치지 않으므로, 적기 전에 필요한 날의 값이 실제로 왔는지 여기서 확인한다. 값은 준비 여부 판단에만 쓰고 신호 계산에는 쓰지 않는다.
(파일 이름을 ledger로 시작하지 않는다 — tests/test_ledger_health.py가 quant/forecast/ledger*.py를 모두 장부로 센다.)
"""
from __future__ import annotations

from datetime import timedelta

import numpy as np
import pandas as pd

from quant.market_calendar import us_sessions

FX_MAX_LAG_DAYS = 21        # 달력 날. FRED는 원/달러를 한 주치씩 한꺼번에 내므로 며칠 늦는 것은 정상이다
LOOKBACK_DAYS = 10

US_LATE, FX_LATE, NO_CALENDAR = "미국 시세 늦음", "환율 늦음", "미국 달력 밖"


def _finite_days(s: pd.Series | None) -> pd.DatetimeIndex:
    """유한한 값이 있는 날들."""
    if s is None or not len(s):
        return pd.DatetimeIndex([])
    v = pd.to_numeric(s, errors="coerce").to_numpy(dtype=float)
    return pd.DatetimeIndex(s.index[np.isfinite(v)])


def us_ready(spy: pd.Series | None, fx: pd.Series | None, d: pd.Timestamp) -> tuple[bool, str]:
    """한국 거래일 d에 쓸 미국 종가와 환율이 왔는지 (준비됨, 이유). 필요한 날 t = d보다 이른 마지막 미국 거래일.

    t의 종가가 없으면 뒤 날 값이 있어도 늦음이다 — SPY 한 줄로는 '달력에 없는 임시 휴장'과 '수집 구멍'을 구별할 수 없다.
    진짜 임시 휴장이면 market_calendar.SPECIAL_CLOSURES에 날짜를 더한다(t가 앞 거래일로 바뀐다)."""
    day = pd.Timestamp(d).date()
    try:
        sessions = us_sessions(day - timedelta(days=LOOKBACK_DAYS), day - timedelta(days=1))
    except ValueError:
        return False, NO_CALENDAR
    if not sessions:
        return False, NO_CALENDAR
    t = pd.Timestamp(sessions[-1])
    if t not in _finite_days(spy):
        return False, US_LATE
    known = _finite_days(fx)
    known = known[known <= t]
    if not len(known) or (t - known.max()).days > FX_MAX_LAG_DAYS:
        return False, FX_LATE
    return True, ""
