"""골든크로스 진단(설계 #247, 사용자 제안): 50일 평균이 200일 평균 위면 '보유', 아래면 '피함'. 수익은 계산하지 않는다 — 상태·날짜·횟수만.

이미 탈락한 200일선 규칙(`rules.TrendState`, 띠 ±2%)과 같은 날 같은 상태인지, 큰 하락에서 피함 신호가 언제 나오는지만 본다.
상태는 그날 종가까지의 값으로만 정한다(d 뒤 가격을 바꿔도 d 상태는 같다).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from quant.lab.splits import GL_CRASHES

CRASHES = {**GL_CRASHES, "2018-09~12": ("2018-09-20", "2018-12-24")}


def cross_state(px: pd.Series, fast: int = 50, slow: int = 200) -> pd.Series:
    """True = 피함(50일 평균 < 200일 평균). 200일이 안 찬 날은 NaN."""
    s = px.dropna()
    f, sl = s.rolling(fast).mean(), s.rolling(slow).mean()
    out = (f < sl).astype(float)
    out[sl.isna()] = np.nan
    return out


def trend_state_series(px: pd.Series, window: int = 200, band: float = 0.02) -> pd.Series:
    """`rules.TrendState`를 날마다 돌린 상태(True = 피함). 띠 안에서는 앞 상태 유지, 시작은 보유."""
    s = px.dropna()
    ratio = (s / s.rolling(window).mean()).to_numpy()
    out, avoid = np.full(len(s), np.nan), False
    for i, r in enumerate(ratio):
        if np.isnan(r):
            continue
        if r < 1 - band:
            avoid = True
        elif r > 1 + band:
            avoid = False
        out[i] = float(avoid)
    return pd.Series(out, index=s.index)


def _episodes(x: pd.Series) -> list[tuple[int, int]]:
    """피함 구간들(시작 위치, 끝 위치)."""
    v = x.to_numpy()
    eps, start = [], None
    for i, a in enumerate(v):
        if a == 1 and start is None:
            start = i
        elif a != 1 and start is not None:
            eps.append((start, i - 1))
            start = None
    if start is not None:
        eps.append((start, len(v) - 1))
    return eps


def agreement(gc: pd.Series, ts: pd.Series) -> dict:
    """일치율, 피함 겹침(골든크로스 피함 날 중 200일선도 피함인 비율), 연 전환 횟수, 피함 시작·끝 날짜 차이 중앙값(거래일, + = 골든크로스가 늦음)."""
    d = pd.concat([gc, ts], axis=1, keys=["g", "t"]).dropna()
    if not len(d):
        return {"days": 0}
    g, t = d["g"], d["t"]
    years = len(d) / 252
    eg, et = _episodes(g), _episodes(t)

    def lag(which: int) -> float | None:
        if not eg or not et:
            return None
        tt = np.array([e[which] for e in et])
        return float(np.median([e[which] - tt[np.argmin(np.abs(tt - e[which]))] for e in eg]))
    return {"days": int(len(d)), "일치율": float((g == t).mean()), "피함 겹침": float(t[g == 1].mean()) if (g == 1).any() else None,
            "연 전환(골든크로스)": float(g.diff().abs().sum() / years), "연 전환(200일선)": float(t.diff().abs().sum() / years),
            "피함 시작 차이 중앙값": lag(0), "피함 끝 차이 중앙값": lag(1), "피함 비율(골든크로스)": float(g.mean()), "피함 비율(200일선)": float(t.mean())}


def crash_lags(state: pd.Series, crashes: dict) -> dict:
    """하락마다: 고점일 → 피함 신호일, 바닥일 → 다시 보유 신호일(거래일 수), 피함 신호가 바닥 뒤였나. 고점에 이미 피함이면 0일."""
    s = state.dropna()
    idx = s.index
    out = {}
    for k, (a, b) in crashes.items():
        pk, tr = pd.Timestamp(a), pd.Timestamp(b)
        if pk < idx[0] or tr > idx[-1]:
            out[k] = {"상태": "자료 없음"}
            continue
        ip, it = idx.searchsorted(pk), idx.searchsorted(tr)
        v = s.to_numpy()
        on = next((i for i in range(ip, len(v)) if v[i] == 1), None)
        back = next((i for i in range(max(it, on if on is not None else it), len(v)) if v[i] == 0), None) if on is not None else None
        out[k] = {"고점→피함(거래일)": (on - ip) if on is not None else None, "바닥→보유(거래일)": (back - it) if back is not None else None,
                  "피함이 바닥 뒤": bool(on is not None and on > it), "피함 신호 없음": on is None}
    return out


def report(spy: pd.Series | None, long: pd.Series | None, dev=("2004-01-01", "2017-12-31"), gl=("1980-01-01", "2003-12-31")) -> dict:
    """GC_D1(일치·겹침) 개발 SPY와 긴 과거 VFINX, GC_D2(하락 6번 지연) — 하락이 2004년 전이면 VFINX, 아니면 SPY."""
    out = {"GC_D1": {}, "GC_D2": {}}
    for name, s, (a, b) in (("SPY 2004~2017", spy, dev), ("VFINX 1980~2003", long, gl)):
        if s is None or s.dropna().empty:
            out["GC_D1"][name] = {"상태": "자료 없음"}
            continue
        s = s.dropna()
        g, t0, t2 = cross_state(s), trend_state_series(s, band=0.0), trend_state_series(s, band=0.02)
        cut = lambda x: x[(x.index >= a) & (x.index <= b)]  # noqa: E731
        out["GC_D1"][name] = {"200일선 띠 2%": agreement(cut(g), cut(t2)), "200일선 띠 0": agreement(cut(g), cut(t0))}
    for k, (a, b) in CRASHES.items():
        s = long if pd.Timestamp(a) < pd.Timestamp("2004-01-01") else spy
        if s is None or s.dropna().empty:
            out["GC_D2"][k] = {"상태": "자료 없음"}
            continue
        s = s.dropna()
        out["GC_D2"][k] = {"골든크로스": crash_lags(cross_state(s), {k: (a, b)})[k],
                           "200일선 띠 2%": crash_lags(trend_state_series(s, band=0.02), {k: (a, b)})[k]}
    return out


def conclude(r: dict) -> list[str]:
    """미리 적은 결론(설계 #247 표)."""
    d1 = [v.get("200일선 띠 2%", {}) for v in r["GC_D1"].values() if isinstance(v, dict) and "200일선 띠 2%" in v]
    same = bool(d1) and all((x.get("일치율") or 0) >= 0.85 and (x.get("피함 겹침") or 0) >= 0.70 and (x.get("피함 시작 차이 중앙값") or 0) > 0 for x in d1)
    out = ["같은 가족이고 더 느림 → 200일선 탈락(A02·A03·D01~D03·G01·G02·R6_G)이 그대로 적용. 미국 골든크로스는 닫는다." if same else
           "신호는 다르다. 그래도 S&P 원화 타이밍은 원화 완충·22% 세금·깨끗한 구간 없음 때문에 돌리지 않는다 — 미래 장부로만 볼지 사람에게 묻는다."]
    fast = [r["GC_D2"].get(k, {}).get("골든크로스", {}) for k in ("1990-07~10", "2020-02~03")]
    if any(x.get("피함이 바닥 뒤") for x in fast):
        out.append("골든크로스는 빠른 하락을 못 피한다(목표의 '잃을 땐 조금'을 만족하지 못함).")
    return out
