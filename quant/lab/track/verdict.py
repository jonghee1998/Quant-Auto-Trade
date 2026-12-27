"""새 기준 판정(규칙 8 (14)). '모름'(빈 값·NaN·None·'자료 대기'·형식 오류)은 늘 실패 쪽.

단위: '판' = rebal × train 한 조합(train 없는 룰은 rebal만, 이름의 train 자리는 'rule').
'이웃' = 판마다 같은 rebal·train에서 조절값 하나만 한 칸 위·아래로 바꾼 것(조절값 k개 → 판당 최대 2k개, k ≤ 3).
"""
from __future__ import annotations

import math
from statistics import median

import numpy as np
import pandas as pd

from quant.lab.multitest import dsr_bar, dsr_cells
from quant.lab.track import rules as R
from quant.lab.windows import safe

NEIGHBOR_SHARE = 2 / 3     # 유망: 이웃 중 > 0 인 몫이 이 이상(3a ≥ 2n으로 정수 비교)


def _num(x) -> bool:
    """유한한 실수(bool·문자열 '자료 대기'·None·NaN·inf는 아님)."""
    return isinstance(x, (int, float, np.integer, np.floating)) and not isinstance(x, bool) and math.isfinite(x)


def _pos(x) -> bool:
    """유한한 수이고 정확히 0보다 큼."""
    return _num(x) and x > 0


def check_spec(knobs) -> int:
    """조절값 목록을 받아 개수를 돌려준다. 4개 이상이면 스펙 거부(ValueError)."""
    n = len(list(knobs or []))
    if n > R.MAX_KNOBS:
        raise ValueError(f"조절값은 {R.MAX_KNOBS}개 이하: {n}개")
    return n


def cell_name(test_id: str, rebal: str, train) -> str:
    """판 기록 이름 '<id>_<rebal>_<train>'(train 없으면 'rule'). id에 접두어 'TK_'가 이미 있으므로 다시 붙이지 않는다."""
    return f"{test_id}_{rebal}_{train or 'rule'}"


def neighbor_names(cell: str, knobs) -> list[str]:
    """이웃 기록 이름: '<판>_<조절값>_lo' · '_hi'."""
    check_spec(knobs)
    return [f"{cell}_{k}_{side}" for k in knobs for side in ("lo", "hi")]


def trial_count(n_cells: int, n_neighbors: int, prior_trials: int) -> int:
    """DSR 시도 수 n = 판 수 + 이웃 수 + 누적 시도. 이웃 실행도 시도 한 번이다.

    prior_trials는 **실행 전에 읽은 값**(또는 문서의 678)을 넘긴다. 이번 기록을 쓴 뒤 DB에서 다시 세어 넘기면
    이번 줄이 두 번 들어가므로 그러지 않는다 — 이 함수는 넘겨받은 값에 판+이웃만 더한다."""
    for v in (n_cells, n_neighbors, prior_trials):
        if isinstance(v, bool) or not isinstance(v, int) or v < 0:
            raise ValueError(f"시도 수는 0 이상의 정수여야 한다: {v!r}")
    return n_cells + n_neighbors + prior_trials


def train_mean(table) -> float:
    """판의 성적 = 구간별 (전략 연율 − 기준 연율)의 평균. 구간 0개거나 하나라도 모르면 NaN."""
    diffs = [r.get("diff") if isinstance(r, dict) else None for r in (table or [])]
    if not diffs or not all(_num(d) for d in diffs):
        return float("nan")
    return float(sum(diffs) / len(diffs))


def judge_train(table) -> bool:
    """학습 통과 = 탐색 평균 > 0(정확히 0이면 실패)."""
    return _pos(train_mean(table))


def is_promising(train_mean_value, neighbor_means) -> bool:
    """유망 = 학습 통과이고, 그 판의 이웃의 2/3 이상이 > 0이고 이웃 중앙값 > 0. 이웃 목록이 비었거나 None이면 아님.
    이웃의 NaN·None·inf는 '> 0 아님'으로 센다(중앙값에서는 가장 나쁜 값)."""
    if not _pos(train_mean_value) or not neighbor_means:
        return False
    vals = list(neighbor_means)
    ok = [_pos(v) for v in vals]
    if 3 * sum(ok) < 2 * len(vals):
        return False
    return median(float(v) if _num(v) else -math.inf for v in vals) > 0


def judge_pass(spec_flags, promising, us_bowl, us_etf, kr) -> bool:
    """통과 = 유망 + 미국 확인 그릇 판 평균 > 0 + (ETF 대응이 있으면) 실제 ETF 판 평균 > 0 + (한국 자산을 고르면) 한국 확인 평균 > 0.
    spec_flags = {'knobs': 조절값 수, 'etf': ETF 대응 있음, 'korea': 한국 자산 선택}. 모르면(없음·'자료 대기'·NaN) 실패."""
    if not isinstance(spec_flags, dict):
        return False
    k = spec_flags.get("knobs")
    if isinstance(k, bool) or not isinstance(k, int) or not 0 <= k <= R.MAX_KNOBS:
        return False
    if promising is not True or not _pos(us_bowl):
        return False
    etf, korea = spec_flags.get("etf"), spec_flags.get("korea")
    if not isinstance(etf, bool) or not isinstance(korea, bool):   # 빠졌거나 bool이 아니면 모름 → 실패
        return False
    if etf and not _pos(us_etf):
        return False
    if korea and not _pos(kr):
        return False
    return True


def report(table, *, n_trials: int | None = None) -> dict:
    """보고만(판정에 쓰지 않음): 이긴 구간 수/전체, 중앙값, 최악 구간(시작 해), 최악 낙폭, 연 교체 횟수, DSR(시도 수 n_trials)."""
    rows = [r for r in (table or []) if isinstance(r, dict)]
    diffs = [r["diff"] for r in rows if _num(r.get("diff"))]
    out = {"n": len(rows), "wins": sum(1 for d in diffs if d > 0), "median": None, "worst_year": None, "worst": None,
           "mdd_worst": None, "swaps_per_year": None, "dsr": None, "dsr_bar": None,
           "dsr_overlap": None, "dsr_bar_overlap": None}
    if not rows:
        return out
    if diffs:
        out["median"] = float(median(diffs))
        w = min((r for r in rows if _num(r.get("diff"))), key=lambda r: r["diff"])
        out["worst_year"], out["worst"] = w["year"], float(w["diff"])
    mdds = [r["mdd"] for r in rows if _num(r.get("mdd"))]
    out["mdd_worst"] = min(mdds) if mdds else None
    out["swaps_per_year"] = sum(r.get("swaps", 0) for r in rows) / (len(rows) * R.WINDOW_YEARS)
    if n_trials is not None and len(diffs) > 2:
        out["dsr"] = safe(dsr_cells({"t": pd.Series(diffs, dtype=float)}, {"t": "t"}, n_trials)["t"])
        out["dsr_bar"] = safe(dsr_bar(n_trials, len(diffs) * R.WINDOW_YEARS))
    # 겹침 감안(보고만): 3년씩 1년 밀어 겹치므로 독립 표본은 구간 수 / WINDOW_YEARS개. 3개 미만(구간 9개 미만)이면 모름.
    # 평균·표준편차·왜도·첨도는 전체 diffs로 구하고 표본 수 T만 줄인다. 기존 dsr을 넘지 않게 min(보수적).
    n_eff = len(diffs) // R.WINDOW_YEARS
    if n_trials is not None and n_eff >= 3:
        ov = safe(dsr_cells({"t": pd.Series(diffs, dtype=float)}, {"t": "t"}, n_trials, t_eff=n_eff)["t"])
        if ov is not None and out["dsr"] is not None:
            ov = min(ov, out["dsr"])
        out["dsr_overlap"] = ov
        out["dsr_bar_overlap"] = safe(dsr_bar(n_trials, n_eff * R.WINDOW_YEARS))
    return out


# ---------------------------------------------------------------- 통합 바구니(#701) 통과 기준 2~4 — 이 5개 테스트(TK_RULE_5~9)만 쓴다. 기존 14개 판정(judge_pass)은 그대로.

def judge_mix(*, mean_diff, pair_mean, eq_mean, rand_p90, tax_mean, n_windows, expected, negative: bool = False) -> dict:
    """통합 판 통과 판정(대표 판 하나로, 넷 모두). 정확히 0·구간 0개·계산 오류(NaN·None)·자료 대기는 통과 아님.
    1. mean_diff = 20개 구간 (전략 세후 연율 − S&P 보유 세후 연율) 평균 > 0.
    2. pair_mean = 같은 시작 해끼리 짝 차이 평균 > 0 (negative=True인 RULE_8은 < 0이 가설 맞음).
    3. eq_mean = 후보 고루 들기 대비 평균 > 0 이고, mean_diff가 무작위 점수 맞수의 상위 10% 선(rand_p90)보다 높다.
    4. tax_mean = 세금 중립 기준(bench_window_harvest) 대비 평균 > 0.
    n_windows는 expected(만들어야 하는 구간 수)와 같아야 하고 0개면 안 된다."""
    ok_n = (isinstance(n_windows, int) and not isinstance(n_windows, bool) and isinstance(expected, int)
            and not isinstance(expected, bool) and expected > 0 and n_windows == expected)
    c1 = ok_n and _pos(mean_diff)
    c2 = ok_n and ((_num(pair_mean) and pair_mean < 0) if negative else _pos(pair_mean))
    c3 = ok_n and _pos(eq_mean) and _num(rand_p90) and _num(mean_diff) and mean_diff > rand_p90
    c4 = ok_n and _pos(tax_mean)
    flags = {"c1": bool(c1), "c2": bool(c2), "c3": bool(c3), "c4": bool(c4)}
    return {**flags, "pass": all(flags.values())}


def judge_bo(mean_diff, eq_mean, rand_p90, tax_mean, n_windows, expected) -> dict:
    """추세선 돌파(#808, TK_RULE_10·11) 통과 판정: 대표 판 S 하나로, 넷 모두. 모름(None·NaN·inf)·정확히 0·구간 0개·구간 모자람은 미달.
    1. S&P 보유 대비 구간 평균 > 0  2. 후보 고루 들기 대비 평균 > 0  3. 무작위 맞수의 90분위(rand_p90)보다 높음  4. 세금 중립 기준 대비 평균 > 0."""
    ok_n = (isinstance(n_windows, int) and not isinstance(n_windows, bool) and isinstance(expected, int)
            and not isinstance(expected, bool) and expected > 0 and n_windows == expected)
    flags = {"c1": bool(ok_n and _pos(mean_diff)), "c2": bool(ok_n and _pos(eq_mean)),
             "c3": bool(ok_n and _num(mean_diff) and _num(rand_p90) and mean_diff > rand_p90), "c4": bool(ok_n and _pos(tax_mean))}
    return {**flags, "pass": all(flags.values())}


def nonoverlap_t(diffs_by_year: dict):
    """보고만(#738 방식): 3년 구간이 안 겹치게 시작 해를 3년 간격으로 골라 평균의 t값. 표본이 3개 미만이거나 모르는 값이 있으면 None."""
    ys = sorted(diffs_by_year)[::R.WINDOW_YEARS]
    v = [diffs_by_year[y] for y in ys]
    if len(v) < 3 or not all(_num(x) for x in v):
        return None
    m = sum(v) / len(v)
    sd = math.sqrt(sum((x - m) ** 2 for x in v) / (len(v) - 1))
    return None if not sd > 0 else float(m / (sd / math.sqrt(len(v))))
