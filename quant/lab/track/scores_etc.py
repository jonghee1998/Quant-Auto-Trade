"""TK_ETC_5(Fable 설계 #626): RULE_1·ML_2·DL_4 기본 조절값 점수를 6개(B6 5개 + SPX) 사이 백분위로 바꿔
(w_rule × 규칙 + 1 × ML + w_dl × DL) ÷ 합. 시도 0, 주문 없음.

재료 점수: 규칙(RULE_1)은 자료로 바로 계산하고, ML_2·DL_4는 예측 저장(cache.py, 같은 판·기본 조절값)에서 읽는다.
틀(run._table)이 bind(저장소, 키, 꼬리표, 판)를 불러 주며, 저장이 없거나 그 날 점수가 없으면 IngredientWait를 올린다 → 그 판 '자료 대기'(고르지 않음).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from quant.lab.track import cache as CA
from quant.lab.track import feats as FE
from quant.lab.track import scores_rule as SR

SPX = FE.SPX
RULE_KNOBS = {"mom_m": 11, "trend_m": 10, "w_val": 1 / 3}
ML2_KNOBS = {"max_depth": 2, "n_estimators": 100}
DL4_KNOBS = {"d_model": 16}
_SRC: dict = {}


class IngredientWait(RuntimeError):
    """재료 예측 저장이 없다 → 그 판은 자료 대기."""


INGREDIENTS = {"TK_ML_2": ML2_KNOBS, "TK_DL_4": DL4_KNOBS}


def cell_info(store, test_id, cell, stage, tag) -> tuple[str, frozenset]:
    """재료 테스트가 자기 실행에서 R2에 적어 둔 (예측 저장 키, 예측 해 집합). 키는 재료의 자료 지문으로 만들어져
    ETC_5의 지문과 다르므로 재료의 disc.json(탐색)·oos.json(확인)에 적힌 값을 그대로 쓴다.
    확인은 재료 판의 errors에 그 꼬리표가 있고 오류가 없을 때만 받는다(규칙 8 (25)). 못 읽으면 IngredientWait(fail-closed)."""
    from quant.lab.track import verdict as V
    name = V.cell_name(test_id, *cell)
    try:
        oos = str(stage).startswith("oos")
        js = store.get_json(f"lab/track/{test_id}/{'oos' if oos else 'disc'}.json", None)
        if not isinstance(js, dict) or js.get("id") != test_id:
            raise KeyError("재료 결과 없음")
        c = js["cells"][name]
        if oos:
            if c["errors"][tag] is not None:                  # 키가 없으면(옛 모양·재지 않은 꼬리표) KeyError — 모름도 자료 대기
                raise ValueError("재료 판 오류")
            key = c["cache_keys"][tag]
        else:
            if c.get("error") is not None:
                raise ValueError("재료 판 오류")
            key = f"{c['ident']['sha']}|{c['ident']['data']}"
        years = frozenset(int(y) for y in c["model_years"])
        if not isinstance(key, str) or not years:
            raise ValueError("재료 키·예측 해 없음")
        return key, years
    except Exception as e:  # noqa: BLE001 — 읽기 실패·없음·형식 오류는 모두 자료 대기
        raise IngredientWait(f"{test_id}: 재료 결과를 읽지 못함({type(e).__name__})") from e


def ingredient_infos(store, cell, stage, tag) -> dict:
    return {tid: cell_info(store, tid, cell, stage, tag) for tid in INGREDIENTS}


def check_predictions(store, cell, stage, tag, need=None) -> None:
    """재료 결과 JSON만이 아니라 예측 저장(해별 parquet)이 실제로 읽히는지 확인한다. 예측 해가 없거나 한 해라도 비면 IngredientWait.
    확인(OOS) 잠금 전에 불러, 저장 쓰기 실패·읽기 불가로 일회성 평가를 쓰지 않게 한다(fail-closed)."""
    infos = ingredient_infos(store, tuple(cell), stage, tag)
    years = eligible_years(infos)
    if not years:
        raise IngredientWait("두 재료가 함께 예측한 해 없음")
    if need is not None:                              # 실제 구간이 쓰는 해만(모델이 학습했어도 쓰이지 않는 해의 저장은 만들어지지 않는다)
        years = frozenset(need) & years
    for tid, (key, _) in infos.items():
        for y in sorted(years):
            if not CA.read_year(store, tid, tuple(cell), INGREDIENTS[tid], key, y, tag):
                raise IngredientWait(f"{tid}: {y}년 예측 저장 없음")


def eligible_years(infos) -> frozenset:
    """두 재료가 모두 예측을 가진 해(교집합)."""
    sets = [y for _, y in infos.values()]
    return frozenset.intersection(*sets) if sets else frozenset()


def bind(store, stage, tag, cell):
    """run._table이 판마다 부른다: 재료 예측 저장을 읽을 저장소·판. 재료 결과를 못 읽으면 IngredientWait(→ 판 자료 대기)."""
    _SRC.clear()
    infos = ingredient_infos(store, tuple(cell), stage, tag)
    _SRC.update(store=store, tag=tag, cell=tuple(cell), mem={}, infos=infos)
    return infos


def _ingredient(test_id, knobs, d) -> dict:
    if not _SRC:
        raise IngredientWait(f"{test_id}: 예측 저장 연결 없음")
    y = int(pd.Timestamp(d).year)
    key = (test_id, y)
    if key not in _SRC["mem"]:
        _SRC["mem"][key] = CA.read_year(_SRC["store"], test_id, _SRC["cell"], knobs, _SRC["infos"][test_id][0], y, _SRC["tag"])
    sc = _SRC["mem"][key].get(pd.Timestamp(d))
    if not sc:
        raise IngredientWait(f"{test_id}: {pd.Timestamp(d).date()} 예측 저장 없음")
    return sc


def _pct(scores: dict) -> pd.Series:
    """6개 사이 백분위(값이 없는 그릇은 NaN)."""
    s = pd.Series({c: scores.get(c, float("nan")) for c in [*FE.B6_COLS, SPX]}, dtype=float)
    return s.rank(pct=True)


def blend(rule: dict, ml: dict, dl: dict, w_rule: float, w_dl: float) -> dict:
    tot = w_rule + 1.0 + w_dl
    s = (w_rule * _pct(rule) + _pct(ml) + w_dl * _pct(dl)) / tot
    return {str(a): float(v) for a, v in s.items()}


def _w(knobs, name):
    v = knobs[name]
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not np.isfinite(v) or v < 0:
        raise ValueError(f"조절값 {name}는 0 이상의 수: {v!r}")
    return float(v)


def score(d, data, knobs, model) -> dict:
    w_rule, w_dl = _w(knobs, "w_rule"), _w(knobs, "w_dl")
    rule = SR.rule1(d, data, RULE_KNOBS, None)
    ml = _ingredient("TK_ML_2", ML2_KNOBS, d)
    dl = _ingredient("TK_DL_4", DL4_KNOBS, d)
    return blend(rule, ml, dl, w_rule, w_dl)
