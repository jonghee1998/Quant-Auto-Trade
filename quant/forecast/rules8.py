"""8차(계획 #109) 전략: 저장된 예측 → SPY 노출(주 1회 확인, 띠 0.15). 주문 코드 없음.

노출 E(0.3~1.3): E ≤ 1이면 SPY E + 대피처 1−E, E > 1이면 SSO (E−1) + SPY (2−E). 정보가 없는 날은 E = 1(= S&P 보유).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .rules import alloc
from .rules7 import ASSETS8

E_LO, E_HI, BAND = 0.3, 1.3, 0.15
SLOT_BAND = 0.025


def vol_to_exposure(pred_logvol: pd.Series, ref: pd.Series, lo: float = E_LO, hi: float = E_HI) -> pd.Series:
    """E = clip(기준 변동성 ÷ 예측 변동성, 0.3, 1.3). 예측이 없으면 1."""
    e = (ref.reindex(pred_logvol.index) / np.exp(pred_logvol)).clip(lo, hi)
    return e.where(np.isfinite(e), 1.0)


def inv_vol_matched(spy_close: pd.Series, window: int, dates: pd.DatetimeIndex, *, lo: float = E_LO, hi: float = 1.5, min_days: int = 252,
                    start: str = "1994-01-01") -> pd.Series:
    """9차 N 묶음: 평균 노출을 1로 맞춘 변동성 맞추기. E = clip((1 ÷ 변동성) ÷ (그날까지 '1 ÷ 변동성'의 평균), lo, hi).
    평균은 start부터 그날까지 늘려 가며 구한다(미래를 쓰지 않는다). min_days가 쌓이기 전은 E = 1."""
    r = np.log(spy_close / spy_close.shift(1))
    vol = np.sqrt((r ** 2).rolling(window, min_periods=window).mean() * 252).clip(lower=1e-4)      # features8.rv와 같은 식
    iv = (1.0 / vol).loc[pd.Timestamp(start):]
    avg = iv.expanding(min_periods=min_days).mean()
    e = (iv / avg).clip(lo, hi)
    return e.where(np.isfinite(e), 1.0).reindex(dates).fillna(1.0)


def quantile_to_logvol(q_pred: pd.Series, z: float, h: int = 21) -> pd.Series:
    """나쁜 쪽 분위수 예측 → 연율 변동성의 로그: |분위수| ÷ z값 × √(252/h)."""
    return np.log((q_pred.abs() / z * np.sqrt(252 / h)).clip(lower=1e-4))


def trend_exposure(spy: pd.Series, shy: pd.Series, dates: pd.DatetimeIndex) -> pd.Series:
    """BP0 단순 추세 규칙: SPY 252일 수익 > SHY면 1.3, 아니면 0.3."""
    up = (spy / spy.shift(252)) > (shy / shy.shift(252))
    return pd.Series(np.where(up.reindex(dates), E_HI, E_LO), index=dates)


class Exposure:
    """주마다 예측 노출을 보고, 직전에 낸 노출과 band 이상 다를 때만 바꾼다."""

    def __init__(self, name: str, expo: pd.Series, *, cap: float = E_HI, band: float = BAND, sso_ok: bool = True, shelter: str = "SHY",
                 lo: float = E_LO):
        self.name, self.expo, self.cap, self.band, self.sso_ok, self.shelter, self.lo = name, expo, cap, band, sso_ok, shelter, lo
        self.last: float | None = None
        self.path: list[tuple[pd.Timestamp, float]] = []

    def weights(self, as_of, history):
        e = self.expo.get(as_of, np.nan)
        e = 1.0 if e is None or not np.isfinite(e) else float(e)
        e = float(np.clip(e, self.lo, self.cap if self.sso_ok else min(self.cap, 1.0)))
        if self.last is not None and abs(e - self.last) < self.band:
            return None
        self.last = e
        self.path.append((as_of, e))
        w = alloc(e, self.sso_ok and "SSO" in history.columns and bool(np.isfinite(history["SSO"].iloc[-1])))
        if self.shelter != "SHY" and "SHY" in w:
            w[self.shelter] = w.pop("SHY")
        return w


class Slots8:
    """R8_P5: 8자산 칸(각 1/8)마다 노출 0~1, 꺼진 몫은 SHY. 자산별로 목표가 2.5%p 이상 달라질 때만 바꾼다."""

    def __init__(self, name: str, expo: pd.DataFrame, assets: tuple[str, ...] = ASSETS8, band: float = SLOT_BAND):
        self.name, self.expo, self.assets, self.band = name, expo, assets, band
        self.last: dict[str, float] = {}

    def weights(self, as_of, history):
        row = self.expo.loc[as_of] if as_of in self.expo.index else None
        live = [a for a in self.assets if a in history.columns and np.isfinite(history[a].iloc[-1])]
        changed = not self.last
        for a in self.assets:
            z = 1.0 if row is None or a not in row.index or not np.isfinite(row[a]) else float(np.clip(row[a], 0, 1))
            tgt = z / len(self.assets) if a in live else 0.0
            if a not in self.last or abs(tgt - self.last[a]) >= self.band:
                self.last[a], changed = tgt, True
        if not changed:
            return None
        w = {a: v for a, v in self.last.items() if v > 1e-9}
        rest = 1.0 - sum(w.values())
        if rest > 1e-9:
            w["SHY"] = rest
        return w
