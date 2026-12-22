"""새 기준 트랙 1차(Fable 설계 #626) 머신러닝 테스트 4개의 fit·score(TK_ML_1·2·3·5). 시도 0, 주문 없음.

fit(train_data, knobs, ctx) → model|None. train_data는 점수 자료의 모든 표를 학습 끝 날에서 이미 자른 사전(모델이 스스로 자르지 않음).
학습 표본 = 매달 말 × 13그릇(feats.train_samples: 라벨이 학습 끝 날을 넘는 표본은 버림), 표준화·위아래 1% 자르기는 학습 창 값만(feats.Scaler).
score(d, data, knobs, model[, held]) → {자산: 예측 초과수익}(SPX 0). 모델이 없거나 특성이 없는 그릇은 NaN(고르지 않음).
같은 시드면 같은 예측: 릿지는 결정적, 트리 부스팅은 시드 5개 평균.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.ensemble import GradientBoostingRegressor
from sklearn.linear_model import Ridge

from quant.lab.track import feats as FE

SPX = FE.SPX
MIN_SAMPLES = 100                           # 이보다 적은 표본이면 학습하지 않는다(모름 → 점수 NaN)
SEEDS = tuple(20261222 + i for i in range(5))
GB = {"learning_rate": 0.05, "subsample": 0.7, "min_samples_leaf": 20}
ML5_BASE = {"max_depth": 2, "n_estimators": 100}      # ML_5는 ML_2 기본 모델(깊이 2·100그루)
ROUND_TRIP = 0.0036                                    # 왕복 비용(보유 보너스 단위)
_MEMO: dict = {}
MEMO_MAX = 160          # 한 칸(판)의 학습 해 수(최대 약 100)를 기본 판·이웃 두 판이 이어 돌아도 다 담는다


def _int(knobs, name):
    v = knobs[name]
    if isinstance(v, bool) or not isinstance(v, (int, float)) or int(v) != v or v < 1:
        raise ValueError(f"조절값 {name}는 1 이상의 정수: {v!r}")
    return int(v)


def _samples(train_data, ctx, macro):
    S = FE.train_samples(train_data, ctx, cols=FE.BOWL13, macro=macro)
    if len(S) < MIN_SAMPLES:
        return None
    return S


def _build(train_data, ctx, macro, makers):
    S = _samples(train_data, ctx, macro)
    if S is None:
        return None
    sc = FE.Scaler(S.X)
    X = sc.transform(S.X)
    return {"scaler": sc, "est": [m().fit(X, S.y) for m in makers], "macro": macro, "n": len(S)}


def fit_ridge(train_data, knobs, ctx):
    a = float(knobs["alpha"])
    if not np.isfinite(a) or a < 0:
        raise ValueError("alpha는 0 이상의 수")
    return _build(train_data, ctx, False, [lambda: Ridge(alpha=a)])


def _gbr_makers(depth, n_est):
    return [(lambda s=s: GradientBoostingRegressor(max_depth=depth, n_estimators=n_est, random_state=s, **GB)) for s in SEEDS]


def fit_gbr(train_data, knobs, ctx, macro=False):
    return _build(train_data, ctx, macro, _gbr_makers(_int(knobs, "max_depth"), _int(knobs, "n_estimators")))


def fit_gbr_macro(train_data, knobs, ctx):
    return fit_gbr(train_data, knobs, ctx, macro=True)


def _stamp(train_data) -> tuple:
    """학습 자료의 가벼운 지문(표 모양·합) — ML_5 이웃들이 같은 모델을 다시 학습하지 않게 하는 키."""
    out = []
    for k in sorted(train_data):
        v = train_data[k]
        if isinstance(v, (pd.DataFrame, pd.Series)):
            a = pd.DataFrame(v).apply(pd.to_numeric, errors="coerce").to_numpy(float)
            out.append((k, a.shape, float(np.nansum(a)), str(v.index[-1]) if len(v) else ""))
    return tuple(out)


def fit_ml5(train_data, knobs, ctx):
    """보너스(bonus_k)는 점수에서만 쓰므로 모델은 조절값과 무관 — 같은 해·판의 이웃 실행이 다시 학습하지 않는다."""
    key = (ctx["rebal"], ctx["train"], str(ctx["tr_s"]), str(ctx["tr_e"]), _stamp(train_data))
    if key in _MEMO:
        return _MEMO[key]
    m = fit_gbr(train_data, ML5_BASE, ctx)
    _MEMO[key] = m
    while len(_MEMO) > MEMO_MAX:                 # 가장 오래된 것부터 버림
        _MEMO.pop(next(iter(_MEMO)))
    return m


def predict(model, data, d, macro=None) -> dict:
    """결정 날 d의 {그릇: 예측 초과수익}. 특성이 없는 그릇은 빠진다."""
    macro = model["macro"] if macro is None else macro
    xs, _ = FE.score_inputs(data, d, FE.B6_COLS, macro=macro)
    if not xs:
        return {}
    names = list(xs)
    X = model["scaler"].transform(np.array([xs[c] for c in names], float))
    pred = np.mean([e.predict(X) for e in model["est"]], axis=0)
    return {c: float(v) for c, v in zip(names, pred)}


def _scores(d, data, model, bonus=None):
    out = {c: float("nan") for c in FE.B6_COLS}
    out[SPX] = 0.0
    if model is None:
        return out
    for c, v in predict(model, data, d).items():
        out[c] = v + (bonus.get(c, 0.0) if bonus else 0.0)
    return out


def score(d, data, knobs, model) -> dict:
    return _scores(d, data, model)


def score_ml5(d, data, knobs, model, held) -> dict:
    k = knobs["bonus_k"]
    if isinstance(k, bool) or not isinstance(k, (int, float)) or not np.isfinite(k):
        raise ValueError("bonus_k는 숫자")
    return _scores(d, data, model, {c: float(k) * ROUND_TRIP for c in (held or ())})
