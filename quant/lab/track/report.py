"""보고만 항목(규칙 8 H): 판정에 쓰지 않고 장부 줄로도 세지 않는다 — md·json에만.

겹침 감안 t값(Newey-West 시차 2)·짝 비교(같은 시작 해끼리)·ETF 판 '후보가 다 있던 구간만 평균'·딱지.
공개 산출물이므로 수익률·비율·건수·날짜만 쓴다."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

NW_LAG = 2


def _fin(x) -> bool:
    return isinstance(x, (int, float, np.integer, np.floating)) and not isinstance(x, bool) and math.isfinite(x)


def newey_west_t(xs, lag: int = NW_LAG):
    """평균의 t값(Bartlett 가중 Newey-West). 분산 = γ0 + 2·Σ_{l=1..lag}(1 − l/(lag+1))·γl, γl = Σ(x_t−m)(x_{t−l}−m)/n, t = m/√(분산/n).
    표본이 lag+2개 미만이거나 하나라도 모르면(NaN·None) None."""
    v = list(xs or [])
    if len(v) < lag + 2 or not all(_fin(x) for x in v):
        return None
    a = np.asarray(v, dtype=float)
    n = len(a)
    m = a.mean()
    d = a - m
    var = float(d @ d) / n
    for l in range(1, lag + 1):
        var += 2.0 * (1.0 - l / (lag + 1)) * float(d[l:] @ d[:-l]) / n
    if not var > 0:
        return None
    return float(m / math.sqrt(var / n))


def diffs_by_year(table) -> dict:
    """{시작 해: diff} — 유한한 값만."""
    return {int(r["year"]): float(r["diff"]) for r in (table or []) if isinstance(r, dict) and _fin(r.get("diff"))}


def paired(mine: dict, other: dict):
    """같은 시작 해끼리의 (내 diff − 상대 diff): {'n', 'mean', 't'}. 겹치는 해가 없으면 None."""
    ys = sorted(set(mine) & set(other or {}))
    if not ys:
        return None
    d = [mine[y] - other[y] for y in ys]
    return {"n": len(d), "mean": float(sum(d) / len(d)), "t": newey_west_t(d)}


def common_window_mean(table, first_valid: dict):
    """ETF 판: 후보 열이 모두 상장해 있던 구간(시작 해 1월 1일 ≥ 가장 늦은 첫 유효일)만 평균. 없으면 None.
    first_valid = {열: 첫 유효 날짜(Timestamp)|None}. 하나라도 모르면(None) None."""
    if not first_valid or any(v is None for v in first_valid.values()):
        return None
    latest = max(pd.Timestamp(v) for v in first_valid.values())
    ds = [r["diff"] for r in (table or []) if isinstance(r, dict) and _fin(r.get("diff")) and pd.Timestamp(year=int(r["year"]), month=1, day=1) >= latest]
    return float(sum(ds) / len(ds)) if ds else None


def extras(table, *, no_drop=None, equal_hold=None, pair=None, common=None) -> dict:
    """보고만 묶음. table = 판의 구간표. no_drop/equal_hold = 같은 시작 해끼리 비교용 구간표(없으면 None)."""
    d = diffs_by_year(table)
    out = {"nw_t": newey_west_t(list(d.values())), "n_windows": len(d)}
    if no_drop is not None:
        dd = diffs_by_year(no_drop)
        out["no_drop_mean"] = float(sum(dd.values()) / len(dd)) if dd else None
    if equal_hold is not None:
        out["vs_equal_hold"] = paired(d, diffs_by_year(equal_hold))
    if pair is not None:
        out["pairs"] = pair
    if common is not None:
        out["etf_common_mean"] = common
    return out


def badges(spec_badges, ex: dict) -> list[str]:
    """딱지: 스펙이 정한 고정 딱지 + 계산 딱지('그릇 덕', '덧붙임 효과 없음'). 모르는 값은 딱지를 붙이지 않는다(판정에 안 씀)."""
    out = list(spec_badges or ())
    nd, eh = ex.get("no_drop_mean"), (ex.get("vs_equal_hold") or {}).get("mean")
    if (_fin(nd) and nd <= 0) or (_fin(eh) and eh <= 0):
        out.append("그릇 덕")
    for p in (ex.get("pairs") or {}).values():
        if isinstance(p, dict) and _fin(p.get("mean")) and p["mean"] <= 0:
            out.append("덧붙임 효과 없음")
            break
    return list(dict.fromkeys(out))
