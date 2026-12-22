"""새 기준 트랙 1차(Fable 설계 #626) 룰 테스트 4개의 점수(TK_RULE_1~4). 시도 0, 주문 없음.

score(d, data, knobs, model) → {자산: 점수}(SPX 포함). 결정 날 d까지 알 수 있던 값만(특성은 feats.Panel). 특성이 없는 그릇은 NaN.
- RULE_1: w_val × v순위 + (1 − w_val)/2 × (m순위 + r순위) — 순위는 그날 SPX 포함 백분위(round21 V1_VMT와 같은 방식).
- RULE_2: (m > 0) + (r > 0), SPX 1 → 둘 다 좋을 때만 SPX 위.
- RULE_3: RULE_1(w_val 1/3) + SPX가 filter_m개 달말 평균 아래면 모든 그릇 점수를 SPX 아래로.
- RULE_4: 업종 10개(+ 한국 확인 때 K) (m순위 + r순위)/2.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from quant.lab.track import feats as FE
from quant.lab.track import kr as KR

SPX = FE.SPX
W_VAL_FIXED = 1.0 / 3.0            # RULE_3은 RULE_1의 w_val을 1/3로 고정
BELOW = 2.0                      # 필터가 켜지면 그릇 점수에서 빼는 값(순위 점수는 0~1이라 SPX 아래로 간다)


def _knob(knobs, name, kind=float):
    v = knobs[name]
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise ValueError(f"조절값 {name}가 숫자가 아님: {v!r}")
    return kind(v)


def _out(s: pd.Series) -> dict:
    return {str(a): float(v) for a, v in s.items()}


def _vmt(p, d, w_val: float) -> pd.Series:
    f = p.at(d)
    rk = {k: f[k].rank(pct=True) for k in ("v", "m", "r")}              # 값이 없는 그릇은 NaN(순위에서 빠짐)
    return w_val * rk["v"] + (1.0 - w_val) / 2.0 * (rk["m"] + rk["r"])


def rule1(d, data, knobs, model) -> dict:
    p = FE.panel_for(data, FE.B6_COLS, _knob(knobs, "mom_m", int), _knob(knobs, "trend_m", int))
    return _out(_vmt(p, d, _knob(knobs, "w_val")))


def spx_below_avg(p, d, filter_m: int):
    """SPX 결정 날 수준이 최근 filter_m개 달말 평균 아래인가. 모르면(달말이 모자람·값 없음) None."""
    me = getattr(p, "_spx_me", None)
    if me is None:
        me = p._spx_me = p.lv[SPX][FE.month_end_mask(p.days)]            # 달말 로그 수준(결정 날은 d까지)
    i = p.pos(d)
    if i < 0:
        return None
    hist = me[me.index <= p.days[i]].iloc[-filter_m:]
    cur = p.lv[SPX].iloc[i]
    if len(hist) < filter_m or not np.isfinite(cur) or not np.isfinite(hist.to_numpy(float)).all():
        return None
    return bool(np.exp(cur) < np.exp(hist.to_numpy(float)).mean())


def rule3(d, data, knobs, model) -> dict:
    p = FE.panel_for(data, FE.B6_COLS, _knob(knobs, "mom_m", int), _knob(knobs, "trend_m", int))
    s = _vmt(p, d, W_VAL_FIXED)
    below = spx_below_avg(p, d, _knob(knobs, "filter_m", int))
    if below is None:                                                     # 필터를 모르면 고르지 않는다
        s = s.where(s.index == SPX)
    elif below:
        s = s.where(s.index == SPX, s - BELOW)
    return _out(s)


def rule2(d, data, knobs, model) -> dict:
    p = FE.panel_for(data, [FE.QUAL_COL, FE.LVOL_COL], _knob(knobs, "mom_m", int), _knob(knobs, "trend_m", int))
    f = p.at(d)
    good = (f["m"] > 0).astype(float) + (f["r"] > 0).astype(float)
    s = good.where(f[["m", "r"]].notna().all(axis=1))
    s[SPX] = 1.0
    return _out(s)


def rule4_cols(data) -> list[str]:
    cols = list(FE.RULE4_ETF)
    rets = data.get("rets")
    if rets is not None and KR.K_COL in rets.columns:                     # 한국 확인 때만 코스피200(K)이 11번째 후보
        cols.append(KR.K_COL)
    return cols


def rule4(d, data, knobs, model) -> dict:
    p = FE.panel_for(data, rule4_cols(data), _knob(knobs, "mom_m", int), _knob(knobs, "trend_m", int))
    f = p.at(d)
    return _out((f["m"].rank(pct=True) + f["r"].rank(pct=True)) / 2.0)


def rule4_kind(c):
    """업종 열은 그릇, 한국 K는 국내 주식형 ETF. 그 밖(SPY 같은 ETF 가격 열)은 후보가 아님."""
    if c == KR.K_COL:
        return "kr_etf"
    return "bowl" if "/" in str(c) else None
