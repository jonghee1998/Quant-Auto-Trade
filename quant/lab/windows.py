"""1년 구간 평가(최종 목표 2026-12-02, 설계 #259): 매달 시작하는 1년 구간, 시작 달별 사슬 연복리, 한 번 덕 빼기, 블록 부트스트랩.

- 구간: 매달 첫 거래일 종가에 시작해 12개월 뒤 첫 거래일 종가에 끝난다. 월 수익(첫 거래일 → 다음 달 첫 거래일) 12개를 곱하면 1년 구간 수익이다.
- 구간을 시작할 때 그날 들고 있는 자산을 산다고 보고 편도 비용을 한 번 뺀다(start_cost, 현금이면 0).
- (a) 이긴 비율: 같은 시작일의 1년 수익이 기준선보다 높은 구간의 비율(같으면 진 것).
- (b) 사슬: 시작 달(1~12월)마다 겹치지 않는 1년 구간을 이어 붙여 연복리를 구하고 12개를 평균한다.
- (d) 한 번 덕: 기준선 대비 초과가 가장 큰 '시작 달이 연속인 12개' 구간을 빼도 (b)가 유지되나(12개를 빼면 사슬마다 하나씩 빠진다).
- 구간이 겹쳐 독립 1년은 (월 수 ÷ 12)개뿐 → 정상 블록 부트스트랩(Politis·Romano 1994)으로 불확실성을 같이 적는다.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd


def month_starts(index: pd.DatetimeIndex, first: str | None = None) -> pd.DatetimeIndex:
    """달마다 첫 거래일. first('YYYY-MM')보다 이른 달은 뺀다."""
    idx = pd.DatetimeIndex(index).sort_values()
    s = pd.Series(idx, index=idx).groupby(idx.to_period("M")).min()
    out = pd.DatetimeIndex(s.values)
    if first:
        out = out[out >= pd.Timestamp(first + "-01")]
    return out


def monthly_returns(nav: pd.Series, starts: pd.DatetimeIndex) -> pd.Series:
    """시작일 m → 다음 시작일 m+1 수익. 이름표는 m의 시작일. 마지막 시작일(다음 달이 없음)은 빠진다."""
    v = nav.reindex(starts).astype(float)
    r = v.shift(-1) / v - 1
    return r.iloc[:-1]


def window_returns(nav: pd.Series, starts: pd.DatetimeIndex, start_cost: pd.Series | None = None, months: int = 12) -> pd.Series:
    """시작일마다 1년(months개월) 구간 수익. 끝이 자료 안에 있는 구간만. start_cost: 시작일마다 편도 비용(없으면 0)."""
    v = nav.reindex(starts).astype(float)
    r = v.shift(-months) / v - 1
    r = r.iloc[:-months] if len(r) > months else r.iloc[:0]
    if start_cost is not None:
        c = start_cost.reindex(r.index).fillna(0.0)
        r = (1 + r) * (1 - c) - 1
    return r.dropna()


def win_rate(rule_w: pd.Series, bench_w: pd.Series) -> float:
    j = pd.concat([rule_w, bench_w], axis=1, keys=["r", "b"]).dropna()
    return float((j["r"] > j["b"]).mean()) if len(j) else float("nan")


def chain_cagr(wret: pd.Series) -> dict[int, float]:
    """시작 달(1~12)마다 겹치지 않는 1년 구간들을 이어 붙인 연복리."""
    out = {}
    for m, g in wret.groupby(wret.index.month):
        g = g.dropna()
        if len(g):
            out[int(m)] = float(np.prod(1 + g.to_numpy()) ** (1 / len(g)) - 1)
    return out


def chain_mean(wret: pd.Series) -> float:
    c = chain_cagr(wret)
    return float(np.mean(list(c.values()))) if c else float("nan")


def best_block(rule_w: pd.Series, bench_w: pd.Series, size: int = 12) -> tuple[pd.Timestamp, pd.Timestamp] | None:
    """초과(규칙 − 기준선) 합이 가장 큰 연속 size개 구간(시작일 순서)의 첫·마지막 시작일."""
    j = pd.concat([rule_w, bench_w], axis=1, keys=["r", "b"]).dropna()
    if len(j) < size:
        return None
    ex = (j["r"] - j["b"]).to_numpy()
    sums = np.convolve(ex, np.ones(size), "valid")
    i = int(np.argmax(sums))
    return j.index[i], j.index[i + size - 1]


def without_block(w: pd.Series, block: tuple[pd.Timestamp, pd.Timestamp] | None) -> pd.Series:
    if block is None:
        return w
    return w[(w.index < block[0]) | (w.index > block[1])]


def continuous_cagr(nav: pd.Series, start: pd.Timestamp, end: pd.Timestamp | None = None, start_cost: float = 0.0) -> float:
    s = nav.loc[start:end].dropna()
    if len(s) < 2:
        return float("nan")
    years = (s.index[-1] - s.index[0]).days / 365.25
    return float(((s.iloc[-1] / s.iloc[0]) * (1 - start_cost)) ** (1 / years) - 1) if years > 0 else float("nan")


def stationary_index(n: int, mean_block: float, rng: np.random.Generator) -> np.ndarray:
    """정상 블록 부트스트랩의 뽑을 자리(원형으로 이어 붙임). 블록 길이는 평균 mean_block인 기하분포."""
    p = 1.0 / mean_block
    out = np.empty(n, dtype=int)
    i = int(rng.integers(n))
    for t in range(n):
        if t > 0 and rng.random() < p:
            i = int(rng.integers(n))
        out[t] = i
        i = (i + 1) % n
    return out


def _windows_from_monthly(m: np.ndarray, months: int = 12) -> np.ndarray:
    """월 수익 배열 → 시작마다 1년 수익(완결 구간만)."""
    g = np.log1p(m)
    c = np.concatenate([[0.0], np.cumsum(g)])
    return np.expm1(c[months:] - c[:-months])


def _chain_mean_arr(w: np.ndarray, start_month0: int) -> float:
    """배열 순서의 구간들을 시작 달(첫 구간의 달 = start_month0, 0~11)로 나눠 사슬 연복리 평균."""
    vals = []
    for k in range(12):
        g = w[k::12]
        if len(g):
            vals.append(np.prod(1 + g) ** (1 / len(g)) - 1)
    return float(np.mean(vals)) if vals else float("nan")


def bootstrap(rule_m: pd.Series, bench_m: pd.Series, reps: int = 5000, mean_block: float = 12.0, seed: int = 20261202) -> dict:
    """같은 달끼리 짝지은 월 수익(규칙, 기준선)을 정상 블록 부트스트랩으로 다시 뽑아 (a) 이긴 비율과 (b) 사슬 연복리 차이의 90% 구간."""
    j = pd.concat([rule_m, bench_m], axis=1, keys=["r", "b"]).dropna()
    n = len(j)
    if n < 24:
        return {"n_months": n, "note": "월이 24개보다 적어 생략"}
    r, b = j["r"].to_numpy(), j["b"].to_numpy()
    rng = np.random.default_rng(seed)
    wins, diffs = np.empty(reps), np.empty(reps)
    for k in range(reps):
        ix = stationary_index(n, mean_block, rng)
        wr, wb = _windows_from_monthly(r[ix]), _windows_from_monthly(b[ix])
        wins[k] = float(np.mean(wr > wb))
        diffs[k] = _chain_mean_arr(wr, 0) - _chain_mean_arr(wb, 0)
    q = lambda a: [float(np.quantile(a, 0.05)), float(np.quantile(a, 0.95))]  # noqa: E731
    return {"n_months": n, "independent_years": n // 12, "reps": reps, "mean_block": mean_block, "seed": seed,
            "win_rate_90": q(wins), "chain_diff_90": q(diffs), "p_chain_diff_pos": float(np.mean(diffs > 0))}


def max_drawdown(nav: pd.Series) -> float:
    s = nav.dropna()
    return float((s / s.cummax() - 1).min()) if len(s) else float("nan")


def years_between(a: pd.Timestamp, b: pd.Timestamp) -> float:
    return max((b - a).days / 365.25, 1e-9)


def safe(v):
    """JSON용: NaN·무한대 → None."""
    if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
        return None
    return v
