"""1년 구간 평가(최종 목표 2026-12-02, 설계 #259): 매달 시작하는 1년 구간, 시작 달별 사슬 연복리, 한 번 덕 빼기, 블록 부트스트랩.

- 구간: 매달 첫 거래일 종가에 시작해 12개월 뒤 첫 거래일 종가에 끝난다. 월 수익(첫 거래일 → 다음 달 첫 거래일) 12개를 곱하면 1년 구간 수익이다.
- 구간을 시작할 때 그날 들고 있는 자산을 산다고 보고 편도 비용을 한 번 뺀다(start_cost, 현금이면 0).
- (a) 이긴 비율: 같은 시작일의 1년 수익이 기준선보다 높은 구간의 비율(같으면 진 것).
- (b) 사슬: 시작 달(1~12월)마다 겹치지 않는 1년 구간을 이어 붙여 연복리를 구하고 12개를 평균한다.
- (d) 한 번 덕: 기준선 대비 초과가 가장 큰 '시작 달이 연속인 12개' 구간을 빼도 (b)가 유지되나(12개를 빼면 사슬마다 하나씩 빠진다).
- 구간이 겹쳐 독립 1년은 (월 수 ÷ 12)개뿐 → 정상 블록 부트스트랩(Politis·Romano 1994)으로 불확실성을 같이 적는다.
- 합격 판정(사람 결정 2026-12-05·2026-12-11, 앞으로의 라운드에만): `verdict` — 아래 '판정 기준' 상수와 docs/LAB.md 규칙 7.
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


# ── 판정 기준(사람 결정 2026-12-05 세 조건 + 2026-12-11 3년 구간·보고 칸·손절 짝 비교) ──────────────
# 값을 바꾸려면 사람 결정을 받고 docs/LAB.md 규칙 7·docs/PROJECT_PLAN.md '최종 목표'·tests/test_windows.py의 고정값을 함께 고친다.
WIN_RATE_MIN = 0.55          # ⓐ·ⓓ 이긴 비율 문턱(같으면 짐)
DSR_MIN = 0.5                # ⓒ
ONE_YEAR = 12                # ⓐⓑ 보유 기간(개월)
LONG_HOLD = 36               # ⓓ 3년 구간: 발견 자료(미국 1927~1999)에서만 판정, 국내·확인 자료는 보고만
REPORT_HOLDS = (12, 36, 60)  # 보고용 보유 기간(1년 미만은 연복리로 바꾸지 않는다)
ERAS = (("2011-01", "2019-12"), ("2020-01", "2025-06"), ("2025-07", None))  # 시대별 이긴 비율(보고)


def _align(a: pd.Series, b: pd.Series) -> pd.DataFrame:
    return pd.concat([a, b], axis=1, keys=["r", "b"]).dropna()


def chain_cagr_n(wret: pd.Series, months: int = ONE_YEAR) -> dict[int, float]:
    """months개월 구간을 겹치지 않게 이어 붙인 사슬 연복리. 시작 자리(달 번호 mod months)마다 하나. months=12면 chain_cagr와 같다."""
    if months < ONE_YEAR:
        raise ValueError("1년 미만 구간은 연복리로 바꾸지 않는다")
    w = wret.dropna()
    keys = (w.index.year * 12 + w.index.month - 1) % months
    out = {}
    for k, g in w.groupby(keys):
        out[int(k)] = float(np.prod(1 + g.to_numpy()) ** (ONE_YEAR / (months * len(g))) - 1)
    return out


def chain_mean_n(wret: pd.Series, months: int = ONE_YEAR) -> float:
    c = chain_cagr_n(wret, months)
    return float(np.mean(list(c.values()))) if c else float("nan")


def annualized(w: pd.Series, months: int) -> pd.Series:
    """months개월 구간 수익 → 연복리. 1년 미만은 숫자가 튀므로 막는다."""
    if months < ONE_YEAR:
        raise ValueError("1년 미만 구간은 연복리로 바꾸지 않는다")
    return (1 + w) ** (ONE_YEAR / months) - 1


def excess_tail(rule_w: pd.Series, bench_w: pd.Series, months: int = ONE_YEAR) -> dict:
    """같은 시작일 초과 연복리(규칙 − 기준선)의 분포 아래쪽(보고만, 문턱 없음 — 2026-12-11 결정 2)."""
    j = _align(rule_w, bench_w)
    if not len(j):
        return {"months": months, "n": 0}
    ex = annualized(j["r"], months) - annualized(j["b"], months)
    worst = ex.idxmin()
    return {"months": months, "n": int(len(ex)), "median": float(ex.median()),
            "q25": float(ex.quantile(0.25)), "q10": float(ex.quantile(0.10)),
            "worst": float(ex.min()), "worst_start": worst.strftime("%Y-%m-%d")}


def era_win_rates(rule_w: pd.Series, bench_w: pd.Series, eras=ERAS) -> dict:
    """시작 시점 시대별 이긴 비율(보고). one_era_only: 자료가 있는 시대가 둘 이상인데 문턱을 넘는 시대가 딱 하나."""
    j = _align(rule_w, bench_w)
    out, passing, with_data = {}, 0, 0
    for a, b in eras:
        lo = pd.Timestamp(a + "-01")
        hi = pd.Timestamp(b + "-01") + pd.offsets.MonthEnd(0) if b else None
        g = j[(j.index >= lo) & ((j.index <= hi) if hi is not None else True)]
        wr = float((g["r"] > g["b"]).mean()) if len(g) else float("nan")
        out[f"{a}~{b or ''}"] = {"win_rate": wr, "n": int(len(g))}
        if len(g):
            with_data += 1
            passing += int(wr >= WIN_RATE_MIN)
    return {"eras": out, "one_era_only": with_data >= 2 and passing == 1}


def stop_pair(stop_w: pd.Series, nostop_w: pd.Series) -> dict:
    """손절 판 대 같은 규칙에서 손절만 뺀 판, 같은 시작일끼리 짝(2026-12-11 결정 3). chain_diff > 0이어야 손절을 남길 수 있다."""
    j = _align(stop_w, nostop_w)
    if not len(j):
        return {"n": 0, "chain_diff": float("nan"), "win_rate": float("nan")}
    return {"n": int(len(j)), "chain_diff": chain_mean(j["r"]) - chain_mean(j["b"]),
            "win_rate": float((j["r"] > j["b"]).mean())}


def verdict(rule_w: pd.Series, bench_w: pd.Series, dsr: float, *, judge_long: bool, rule_w3: pd.Series | None = None,
            bench_w3: pd.Series | None = None, rule_w5: pd.Series | None = None, bench_w5: pd.Series | None = None,
            stop: dict | None = None) -> dict:
    """합격 판정. rule_w·bench_w: 1년 구간 수익, rule_w3·bench_w3: 3년 구간 수익(window_returns(months=36)),
    rule_w5·bench_w5: 5년 구간 수익(보고만). judge_long은 기본값이 없다 — 발견 자료면 True, 국내·확인 자료면 False를
    부르는 쪽이 꼭 적는다(빠뜨려서 ⓓ가 조용히 빠지는 일을 막음).

    판정: ⓐ 1년 이긴 비율 ≥ 55% ⓑ 1년 사슬 연복리 > 기준선 ⓒ DSR ≥ 0.5
          ⓓ judge_long(발견 자료)일 때만 3년 이긴 비율 ≥ 55%. 국내·확인 자료는 3년을 보고만 한다.
    stop(stop_pair 결과)을 주면 손절 줄: 위 조건을 다 넘고 짝 비교 사슬 차이 > 0일 때만 keep_stop.
    분포 아래쪽(하위 25%·10%·최악 시작)·시대별 이긴 비율·낙폭은 보고만 — passed에 영향 없음.
    """
    j = _align(rule_w, bench_w)
    checks = {"a_win_1y": bool(len(j)) and float((j["r"] > j["b"]).mean()) >= WIN_RATE_MIN,
              "b_chain_1y": bool(len(j)) and chain_mean(j["r"]) > chain_mean(j["b"]),
              "c_dsr": bool(dsr is not None and not math.isnan(dsr) and dsr >= DSR_MIN)}
    report = {"win_1y": win_rate(rule_w, bench_w),
              "chain_diff_1y": chain_mean(j["r"]) - chain_mean(j["b"]) if len(j) else float("nan"),
              "tail_1y": excess_tail(rule_w, bench_w, ONE_YEAR), "eras_1y": era_win_rates(rule_w, bench_w)}
    if judge_long and (rule_w3 is None or bench_w3 is None):
        raise ValueError("발견 자료 판정에는 3년 구간(rule_w3·bench_w3)이 필요하다")
    if rule_w3 is not None and bench_w3 is not None:
        j3 = _align(rule_w3, bench_w3)
        wr3 = float((j3["r"] > j3["b"]).mean()) if len(j3) else float("nan")
        report.update({"win_3y": wr3, "tail_3y": excess_tail(rule_w3, bench_w3, LONG_HOLD),
                       "chain_diff_3y": chain_mean_n(j3["r"], LONG_HOLD) - chain_mean_n(j3["b"], LONG_HOLD) if len(j3) else float("nan")})
        if judge_long:
            checks["d_win_3y"] = bool(len(j3)) and wr3 >= WIN_RATE_MIN
    if rule_w5 is not None and bench_w5 is not None:
        report.update({"win_5y": win_rate(rule_w5, bench_w5), "tail_5y": excess_tail(rule_w5, bench_w5, 60)})
    passed = all(checks.values())
    out = {"checks": checks, "passed": passed, "judge_long": judge_long, "report": report}
    if stop is not None:
        out["stop"] = stop
        out["keep_stop"] = passed and bool(stop.get("chain_diff", float("nan")) > 0)
    return out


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
