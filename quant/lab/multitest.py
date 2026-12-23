"""대량 탐색의 다중검정(설계 #274): 가족 안 Romano-Wolf 단계 검정 + 프로그램 전체 DSR + 시도 수별 문턱 표.

- Romano-Wolf(2005) 단계 검정: 같은 가족 칸들은 조절값만 다른 이웃이라 서로 닮았다 → 같은 달을 함께 다시 뽑는(정상 블록 부트스트랩)
  최대 통계량 분포로 '어느 칸이' 가족별 FWER(기본 10%) 안에서 유의한지 고른다. 한쪽 검정(초과수익 > 0).
  통계량 = 월 초과수익 평균 ÷ 표준오차(칸마다 자기 표본 길이 — 시작이 다른 칸은 빈 달을 빼고 잰다).
- DSR: `metrics.deflated_sharpe_excess`(N = 장부의 누적 시도 수, 분산 = max(1/T, 칸들의 일 초과 샤프 분산)).
- 문턱 표: 시도 N개가 서로 독립·귀무일 때 '우연한 최고' 기대값과 DSR 0.95를 넘는 초과 샤프(연)(Bailey-López de Prado 2014).
"""
from __future__ import annotations

import math
from statistics import NormalDist

import numpy as np
import pandas as pd

from .windows import stationary_index

EULER = 0.5772156649


def expected_max_sr(n: int, years: float) -> float:
    """시도 n번(독립, 참 샤프 0)의 최고 샤프 기대값(연). 샤프 추정 분산 ≈ 1/년수."""
    if n <= 1:
        return 0.0
    nd = NormalDist()
    z = (1 - EULER) * nd.inv_cdf(1 - 1 / n) + EULER * nd.inv_cdf(1 - 1 / (n * math.e))
    return z / math.sqrt(years)


def dsr_bar(n: int, years: float, p: float = 0.95) -> float:
    """DSR ≥ p를 넘으려면 필요한 초과 샤프(연): 우연 최고 + z_p × √(1/년수)."""
    return expected_max_sr(n, years) + NormalDist().inv_cdf(p) / math.sqrt(years)


def threshold_table(ns=(100, 1000, 10000), years=(26, 74, 100)) -> dict:
    return {f"N={n}": {f"{y}년": [round(expected_max_sr(n, y), 2), round(dsr_bar(n, y), 2)] for y in years} for n in ns}


def _stats(x: np.ndarray) -> tuple[float, float]:
    """빈 값을 뺀 평균과 표준오차."""
    v = x[~np.isnan(x)]
    if len(v) < 3:
        return float("nan"), float("nan")
    return float(v.mean()), float(v.std(ddof=1) / math.sqrt(len(v)))


def romano_wolf(excess: pd.DataFrame, reps: int = 2000, block: float = 12.0, seed: int = 20261203, alpha: float = 0.10) -> pd.DataFrame:
    """excess: 달 × 칸(월 초과수익, 칸마다 시작이 달라 빈 칸 있음). 반환: 칸마다 t, 조정 p, 통과(reject).
    부트스트랩 통계량은 평균을 뺀(귀무로 옮긴) 값을 원래 표준오차로 나눈다(Romano-Wolf 2005, 학생화)."""
    cols = list(excess.columns)
    X = excess.to_numpy(dtype=float)
    n, m = X.shape
    st = [_stats(X[:, j]) for j in range(m)]
    mu = np.array([s[0] for s in st])
    se = np.array([s[1] for s in st])
    t = mu / se
    rng = np.random.default_rng(seed)
    boot = np.empty((reps, m))
    for b in range(reps):
        ix = stationary_index(n, block, rng)
        Y = X[ix]
        with np.errstate(invalid="ignore"):
            mb = np.nanmean(Y, axis=0)
        boot[b] = (mb - mu) / se
    valid = np.isfinite(t)
    order = [j for j in np.argsort(-np.where(valid, t, -np.inf)) if valid[j]]
    p_adj = np.full(m, np.nan)
    prev = 0.0
    for r, j in enumerate(order):                              # 조정 p(Romano-Wolf 2016): 아직 남은 칸들의 부트스트랩 최대가 t_j 이상일 확률, 단조로
        mx = np.nanmax(boot[:, order[r:]], axis=1)
        prev = max(prev, float(np.mean(mx >= t[j])))
        p_adj[j] = prev
    reject = np.where(np.isfinite(p_adj), p_adj <= alpha, False)
    return pd.DataFrame({"mean": mu, "se": se, "t": t, "p_adj": p_adj, "reject": reject}, index=cols)


def program_dsr(navs: dict[str, pd.Series], bench: pd.Series, n_trials: int) -> pd.DataFrame:
    """칸마다 DSR(누적 시도 n_trials). 분산 = max(1/T, 칸들의 일 초과 샤프 분산)."""
    from .metrics import deflated_sharpe_excess, excess_sharpe
    srs = {k: excess_sharpe(v, bench.reindex(v.index)) for k, v in navs.items()}
    good = [s for s in srs.values() if s == s]
    T = max((len(v.dropna()) for v in navs.values()), default=1)
    var = max(float(np.var(good, ddof=1)) if len(good) > 1 else 0.0, 1.0 / max(T, 1))
    rows = {k: {"ex_sharpe_ann": srs[k] * math.sqrt(252) if srs[k] == srs[k] else float("nan"),
                "dsr": deflated_sharpe_excess(v, bench.reindex(v.index), n_trials, var)} for k, v in navs.items()}
    out = pd.DataFrame(rows).T
    out.attrs["trial_var"], out.attrs["T"] = var, T
    return out


def dsr_cells(ex: dict[str, pd.Series], family: dict[str, str], n_trials: int, t_eff: int | None = None) -> dict[str, float]:
    """칸마다 DSR(판정 #318 ②, 14차 뒤 라운드부터): 그 칸의 달 초과수익으로, T = 그 칸의 달 수, 시도들의 샤프 분산 =
    max(1/T, 같은 가족 칸들의 달 초과 샤프 분산) — 표에 적는 '우연 최고 샤프(N, 칸의 년수)'와 같은 기준이 되게."""
    from .metrics import deflated_sharpe
    srs = {k: float(v.dropna().mean() / v.dropna().std()) for k, v in ex.items() if len(v.dropna()) > 2 and v.dropna().std() > 0}
    out = {}
    for k, v in ex.items():
        x = v.dropna()
        if len(x) < 3:
            out[k] = float("nan")
            continue
        peers = [srs[j] for j in srs if family.get(j) == family.get(k)]
        t_n = len(x) if t_eff is None else min(len(x), int(t_eff))
        var = max(float(np.var(peers, ddof=1)) if len(peers) > 1 else 0.0, 1.0 / t_n)
        out[k] = deflated_sharpe(pd.Series(np.r_[1.0, np.cumprod(1 + x.to_numpy(float))]), n_trials, var, t_eff)
    return out

