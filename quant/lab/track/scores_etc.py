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


def bind(store, sha_key, tag, cell):
    """run._table이 판마다 부른다: 재료 캐시를 읽을 저장소·키·판."""
    _SRC.clear()
    _SRC.update(store=store, sha=sha_key, tag=tag, cell=tuple(cell), mem={})


def _ingredient(test_id, knobs, d) -> dict:
    if not _SRC:
        raise IngredientWait(f"{test_id}: 예측 저장 연결 없음")
    y = int(pd.Timestamp(d).year)
    key = (test_id, y)
    if key not in _SRC["mem"]:
        _SRC["mem"][key] = CA.read_year(_SRC["store"], test_id, _SRC["cell"], knobs, _SRC["sha"], y, _SRC["tag"])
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
