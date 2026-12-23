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


def since_year(d: dict, year: int = 1985):
    """보고만: 시작 해 ≥ year 구간만의 {'mean','nw_t','n'}. 그런 구간이 없거나 전부가 그렇다면(비교할 앞 구간이 없음, 확인 구간) None."""
    ys = sorted(y for y in d if y >= year)
    if not ys or len(ys) == len(d):
        return None
    v = [d[y] for y in ys]
    return {"mean": float(sum(v) / len(v)), "nw_t": newey_west_t(v), "n": len(v)}


def paired(mine: dict, other: dict):
    """같은 시작 해끼리의 (내 diff − 상대 diff): {'n', 'mean', 't'}. 겹치는 해가 없으면 None."""
    ys = sorted(set(mine) & set(other or {}))
    if not ys:
        return None
    d = [mine[y] - other[y] for y in ys]
    return {"n": len(d), "mean": float(sum(d) / len(d)), "t": newey_west_t(d)}


def nonoverlap_t(d: dict, step: int = 3):
    """보고만: 안 겹치는 구간(시작 해를 step년씩 건너뜀, #738 방식)의 평균 t = 평균 / (표준편차/√n). 표본이 3개 미만이거나 분산 0이면 None."""
    ys = sorted(d)
    v = [d[y] for y in ys[::step] if _fin(d[y])]
    if len(v) < 3:
        return None
    a = np.asarray(v, dtype=float)
    sd = float(a.std(ddof=1))
    return float(a.mean() / (sd / math.sqrt(len(a)))) if sd > 0 else None


def split_means(d: dict, cut: int = 2012) -> dict:
    """보고만: 시작 해 < cut / ≥ cut 따로 평균과 구간 수(해당 구간이 없으면 None)."""
    out = {}
    for name, ys in (("early", [y for y in d if y < cut]), ("late", [y for y in d if y >= cut])):
        v = [d[y] for y in ys if _fin(d[y])]
        out[name] = {"mean": float(sum(v) / len(v)) if v else None, "n": len(v)}
    return out


PAIR_BAND = 0.003      # 짝 차이가 ±0.3%p 안이면 '한국 넣어도 손해도 이득도 없음'


def pair_reading(mean) -> str:
    """읽는 법(보고만): 짝 차이(넣은 − 뺀) 평균 → 문장. 모르면 '모름'."""
    if not _fin(mean):
        return "모름"
    if abs(mean) <= PAIR_BAND:
        return "한국 넣어도 손해도 이득도 없음 → 한국 뺀 판을 쓴다"
    return "한국 넣은 쪽이 낫다" if mean > 0 else "한국 뺀 쪽이 낫다"


PAIR_WORDS = {   # 짝 상대와 무엇을 비교했나 → (이긴 쪽 문장 앞뒤 이름: 짝 차이 > 0 쪽, < 0 쪽, 밴드 안 문장)
    "stock": ("한국 주식 넣은 쪽(상대: 한국 주식 뺀 RULE_5)이 낫다", "한국 주식 뺀 쪽(RULE_5)이 낫다", "한국 주식을 넣어도 손해도 이득도 없음"),
    "gate": ("시장 관문을 둔 쪽이 낫다(상대: 관문 없는 RULE_6)", "관문 없는 쪽(RULE_6)이 낫다", "시장 관문이 있어도 없어도 차이 없음"),
    "stop": ("주식 손절을 끈 쪽이 낫다(상대: 손절을 둔 RULE_6)", "주식 손절을 둔 쪽(RULE_6)이 낫다", "주식 손절 유무 차이 없음"),
}


def pair_reading_kind(kind, mean) -> str:
    """보고만: 짝 차이 평균 → 문장. kind = 'kr'(한국 넣은 − 뺀, 한국 뺀 판과 비교하는 RULE_5·9 — 기존 pair_reading 문장),
    'stock'(RULE_6: 한국 주식 넣음), 'gate'(RULE_7: 시장 관문), 'stop'(RULE_8: 주식 손절 끔). 모르는 kind·모름은 '모름'."""
    if kind == "kr":
        return pair_reading(mean)
    words = PAIR_WORDS.get(kind)
    if words is None or not _fin(mean):
        return "모름"
    if abs(mean) <= PAIR_BAND:
        return words[2]
    return words[0] if mean > 0 else words[1]


def vs_tax_matched(table, harvest):
    """보고만: 구간마다 (전략 연율 − 세금 맞춘 기준 연율). paired와 같은 모양 {'n','mean','t','nw_t','wins'}.
    table = 구간표(year·strat), harvest = {시작 해: 세금 맞춘 기준 연율}. 둘 다 유한한 해만 쓰고 해 오름차순. 없으면 None."""
    rows = {int(r["year"]): r["strat"] for r in (table or []) if isinstance(r, dict) and _fin(r.get("strat"))}
    ys = sorted(y for y in rows if y in (harvest or {}) and _fin(harvest[y]))
    if not ys:
        return None
    d = [float(rows[y] - harvest[y]) for y in ys]
    nw = newey_west_t(d)
    return {"n": len(d), "mean": float(sum(d) / len(d)), "t": nw, "nw_t": nw, "wins": sum(1 for x in d if x > 0)}


def common_window_mean(table, first_valid: dict):
    """ETF 판: 후보 열이 모두 상장해 있던 구간(시작 해 1월 1일 ≥ 가장 늦은 첫 유효일)만 평균. 없으면 None.
    first_valid = {열: 첫 유효 날짜(Timestamp)|None}. 하나라도 모르면(None) None."""
    if not first_valid or any(v is None for v in first_valid.values()):
        return None
    latest = max(pd.Timestamp(v) for v in first_valid.values())
    ds = [r["diff"] for r in (table or []) if isinstance(r, dict) and _fin(r.get("diff")) and pd.Timestamp(year=int(r["year"]), month=1, day=1) >= latest]
    return float(sum(ds) / len(ds)) if ds else None


_NOT_ASKED = object()


def extras(table, *, no_drop=None, equal_hold=None, pair=None, common=None, tax_matched=_NOT_ASKED) -> dict:
    """보고만 묶음. table = 판의 구간표. no_drop/equal_hold = 같은 시작 해끼리 비교용 구간표(없으면 None).
    tax_matched = vs_tax_matched() 결과(못 만들었으면 None — 키는 남긴다). 인자를 안 주면 키를 만들지 않는다."""
    d = diffs_by_year(table)
    out = {"nw_t": newey_west_t(list(d.values())), "n_windows": len(d), "since1985": since_year(d)}
    if no_drop is not None:
        dd = diffs_by_year(no_drop)
        out["no_drop_mean"] = float(sum(dd.values()) / len(dd)) if dd else None
    if equal_hold is not None:
        out["vs_equal_hold"] = paired(d, diffs_by_year(equal_hold))
    if tax_matched is not _NOT_ASKED:
        out["vs_tax_matched"] = tax_matched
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
    tm = (ex.get("vs_tax_matched") or {}).get("mean")
    if _fin(tm) and tm <= 0:
        out.append("세금 덕")                         # 보유 기준보다만 이기고 해마다 공제를 쓴 기준에는 못 이김(판정에 안 씀)
    for p in (ex.get("pairs") or {}).values():
        if isinstance(p, dict) and _fin(p.get("mean")) and p["mean"] <= 0:
            out.append("덧붙임 효과 없음")
            break
    return list(dict.fromkeys(out))
