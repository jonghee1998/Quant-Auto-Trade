"""매일 장부 공용 안전 확인 — 한국 거래일 d의 신호에 쓸 미국 자료가 다 왔는지(us_ready), 실행 결과를 실패로 끝낼지(exit_code)만 본다. 주문 코드 없음.

round10.us_on_kr은 d보다 이른 마지막 미국 종가 × 환율을 쓰고, 그 종가가 아직 없으면 더 옛 값을 이어 쓴다. 장부는 한 번 적은 날을
고치지 않으므로, 적기 전에 필요한 날의 값이 실제로 왔는지 여기서 확인한다. 값은 준비 여부 판단에만 쓰고 신호 계산에는 쓰지 않는다.
(파일 이름을 ledger로 시작하지 않는다 — tests/test_ledger_health.py가 quant/forecast/ledger*.py를 모두 장부로 센다.)
"""
from __future__ import annotations

from datetime import timedelta

import numpy as np
import pandas as pd

from quant.kr_calendar import kr_sessions
from quant.market_calendar import us_sessions

FX_MAX_LAG_DAYS = 21        # 달력 날. FRED는 원/달러를 한 주치씩 한꺼번에 내므로 며칠 늦는 것은 정상이다
LOOKBACK_DAYS = 10
BEHIND_MAX = 5              # 거래일. KRX 받기가 새 거래일의 빈 응답을 기다리는 7일(krx_index.WAIT_DAYS)과 빠진 날 점검의 평일 5일에 맞춘 값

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


def kst_today(now: pd.Timestamp | None = None) -> pd.Timestamp:
    """한국 시각 오늘(날짜만). now는 시간대가 있는 시각(테스트용, 기본은 지금)."""
    now = pd.Timestamp.now(tz="UTC") if now is None else now
    return now.tz_convert("Asia/Seoul").tz_localize(None).normalize()


def behind(last, start, today) -> int:
    """마지막 기록 날(없으면 start 하루 전) 다음 날부터 today 하루 전까지의 한국 거래일 수. 달력 밖 연도는 평일 수."""
    day = timedelta(days=1)
    first = pd.Timestamp(start).date() if last is None else pd.Timestamp(last).date() + day
    end = pd.Timestamp(today).date()
    try:
        return len(kr_sessions(first, end - day))
    except ValueError:
        return int(np.busday_count(first, end))


def exit_code(summary: dict, start, today=None, log=print) -> int:
    """장부 record 요약 → 종료 코드. 이유가 있어 멈췄거나, 달말 결정이 미뤄진 채거나, BEHIND_MAX거래일 넘게 밀렸으면 1."""
    if "이유" in summary:
        log(f"장부 실패: {summary['이유']}")
        return 1
    if "결정 미룸" in summary:                                              # 결정에 쓰는 값이 이미 한 달 이상 지난 자료라 정상 기다림이 아니다
        log(f"장부 실패: {summary['결정 미룸']} 결정 미룸")
        return 1
    n = behind(summary["마지막 날"], start, kst_today() if today is None else today)
    if n > BEHIND_MAX:
        log(f"장부 실패: {n}거래일 밀림")
        return 1
    return 0
