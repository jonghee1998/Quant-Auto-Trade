"""Fable 설계 #626 1차 14개 등록(룰 4·머신러닝 4: Step 4/5, 딥러닝 5·ETC_5: Step 5/5). 이 모듈을 불러오면 REGISTRY에 들어간다(spec.py 끝에서 불러옴).

조절값·가설 문장·칸 수는 설계 그대로(결과를 본 뒤 바꾸지 않음). 모두 gated=True — 관문(ids=TK_GATES)이 gates.json에 통과를 적은 테스트만 탐색·확인이 돈다.
실행은 이 계획 밖(시도 0, 누적 시도 678 그대로). 딥러닝 5개·ETC_5는 build_dl_etc가 더한다(Step 5/5).
"""
from __future__ import annotations

import pandas as pd

from quant.lab.track import feats as FE
from quant.lab.track import kr as KR
from quant.lab.track import scores_dl as SD
from quant.lab.track import scores_etc as SE
from quant.lab.track import scores_ml as SM
from quant.lab.track import scores_rule as SR
from quant.lab.track import spec as SP

H0 = "SPX 보유보다 탐색 3년 구간 평균 세후 연율이 높다"
SEED_ROW = ("all", "y10", "y5")
IND_START = pd.Timestamp("1926-07-01")          # 켄 프렌치 산업·6포트 일 파일 첫 날(어림 — 관문이 실제 첫 날을 기록)
OP_START = pd.Timestamp("1963-07-01")           # 수익성(OP) 일 파일 첫 날
X_START = pd.Timestamp("1927-07-01")            # 달 파일 BE/ME 첫 값(t년 값은 t년 7월 1일부터)
WARM_MONTHS = 12                                # m(앞 11개 달 합 + 결정 달 제외)이 처음 생기는 때


def _warm(start) -> pd.Timestamp:
    return pd.Timestamp(start) + pd.DateOffset(months=WARM_MONTHS)


def _v_first() -> pd.Timestamp:
    """v(관측 10개 이상)가 처음 생기는 날."""
    return X_START + pd.DateOffset(years=FE.MIN_BM_YEARS - 1)


def rule_first_year(start, with_v: bool) -> int:
    """룰 테스트 첫 해 = 특성이 다 있는 첫 해의 다음 해(feats.first_year_after)."""
    fs = _warm(start)
    if with_v:
        fs = max(fs, _v_first())
    return FE.first_year_after(fs)


def ml_first_year(train: str, fs=None) -> int:
    """ML 첫 해: 학습 길이(all 15년·y10·y5)가 특성 첫 날부터 채워진 뒤 첫 예측 해(학습 끝 ≈ 앞 해 11월 말)의 다음 해."""
    fs = max(_warm(IND_START), _v_first()) if fs is None else pd.Timestamp(fs)
    need = {"all": 15, "y10": 10, "y5": 5}[train]
    ts = fs + pd.DateOffset(years=need)
    pred = ts.year + 1 if ts <= pd.Timestamp(ts.year, 11, 30) else ts.year + 2
    return pred + 1


def _fstart(cols, feats, macro=False):
    return lambda data: FE.feature_start(data, cols, macro=macro, feats=feats)


def _b6_report() -> dict:
    return {"drop_col": FE.B6["HITEC"], "equal_hold": tuple(FE.B6_COLS), "etf_map": FE.B6_ETF, "etf_lag_extra": ("x",)}


def _common(cols, **kw) -> dict:
    return {"universe": "bowl", "n_e": 2, "n_s": 0, "ff_names": FE.ff_names(cols), "needs_data": FE.ff_names(cols), "gated": True, **kw}


def build_specs() -> list:
    b6 = FE.B6_COLS
    first_b6 = rule_first_year(IND_START, True)
    rule_knobs = {"mom_m": (11, 9, 13), "trend_m": (10, 8, 12)}
    out = [
        SP.TestSpec(id="TK_RULE_1", track="rule", name="B6 가치·모멘텀·추세 순위 평균", hypothesis=H0,
                    knobs={**rule_knobs, "w_val": (1 / 3, 1 / 6, 1 / 2)}, score=SR.rule1, first_year=first_b6,
                    extra_load=FE.make_extra_load(b6), feature_start=_fstart(b6, ("v", "m", "r")), badges=("이미 본 구간",),
                    **_common(b6, **_b6_report())),
        SP.TestSpec(id="TK_RULE_2", track="rule", name="QUAL·LVOL 모멘텀·추세 둘 다", hypothesis=H0,
                    knobs=dict(rule_knobs), score=SR.rule2, first_year=rule_first_year(OP_START, False),
                    feature_start=_fstart([FE.QUAL_COL, FE.LVOL_COL], ("m", "r")), badges=("짧은 탐색", "국내 실행 확인 필요"),
                    **_common([FE.QUAL_COL, FE.LVOL_COL], etf_map=FE.RULE2_ETF)),
        SP.TestSpec(id="TK_RULE_3", track="rule", name="B6 순위 평균 + SPX 추세 필터", hypothesis=H0,
                    knobs={"filter_m": (10, 8, 12), **rule_knobs}, score=SR.rule3, first_year=first_b6,
                    extra_load=FE.make_extra_load(b6), feature_start=_fstart(b6, ("v", "m", "r")), badges=("이미 본 구간",),
                    pair_with=("TK_RULE_1",),           # 설계 H 짝 비교 RULE_3 − RULE_1(보고만, '덧붙임 효과 없음' 딱지의 근거)
                    **_common(b6, **_b6_report())),
    ]
    r4 = list(FE.RULE4_ETF)
    out.append(SP.TestSpec(id="TK_RULE_4", track="rule", name="업종 10개 모멘텀·추세 순위", hypothesis=H0,
                           knobs=dict(rule_knobs), score=SR.rule4, first_year=rule_first_year(IND_START, False),
                           feature_start=_fstart(r4, ("m", "r")), korea=True, kr_load=KR.kr_load, kind_of=SR.rule4_kind,
                           **_common(r4, n_e=3, etf_map=FE.RULE4_ETF)))
    ml_first = min(ml_first_year(t) for t in SEED_ROW)

    def ml(id_, name, hyp, knobs, score, fit, macro=False, pair=()):
        return SP.TestSpec(id=id_, track="ml", name=name, hypothesis=hyp, knobs=knobs, score=score, fit=fit, train=SEED_ROW,
                           first_year=ml_first, extra_load=FE.make_extra_load(FE.BOWL13, macro=macro),
                           feature_start=_fstart(FE.BOWL13, FE.FEATS, macro=macro), pair_with=pair,
                           **_common(FE.BOWL13, **_b6_report()))
    gb = {"max_depth": (2, 1, 3), "n_estimators": (100, 50, 200)}
    out += [
        ml("TK_ML_1", "릿지(v·m·r·vol·rev)", H0, {"alpha": (10, 1, 100)}, SM.score, SM.fit_ridge),
        ml("TK_ML_2", "트리 부스팅(시드 5개 평균)", H0, dict(gb), SM.score, SM.fit_gbr),
        ml("TK_ML_3", "트리 부스팅 + 거시 4개", H0[:-1] + "고, 거시 4개를 더한 효과가 있다(짝 비교 ML_3 − ML_2 > 0)", dict(gb), SM.score, SM.fit_gbr_macro,
           macro=True, pair=("TK_ML_2",)),
        ml("TK_ML_5", "트리 부스팅 + 보유 보너스", H0[:-1] + "고, 보유 보너스 효과가 있다(짝 비교 ML_5 − ML_2 > 0)", {"bonus_k": (2, 1, 4)}, SM.score_ml5, SM.fit_ml5,
           pair=("TK_ML_2",)),
    ]
    out += build_dl_etc(ml_first)
    return out


def build_dl_etc(first) -> list:
    """딥러닝 5개 + ETC_5(Step 5/5). 특성은 52주 창까지 다 있는 첫 날부터 센다(weekly)."""
    def fs(cols):
        return lambda data: FE.feature_start(data, cols, feats=FE.FEATS, weekly=True)

    def dl(id_, name, knobs, score, fit, cols, desc):
        return SP.TestSpec(id=id_, track="dl", name=name, hypothesis=H0, knobs=knobs, score=score, fit=fit, train=SEED_ROW, first_year=first,
                           extra_load=FE.make_extra_load(cols), feature_start=fs(cols), **_common(cols, **_b6_report()))
    flat, tok = FE.BOWL13, FE.B6_COLS
    out = [
        dl("TK_DL_1", "MLP(52주 + 특성)", {"hidden": (32, 16, 64), "weight_decay": (0.001, 0.0001, 0.01)}, SD.score_flat, SD.fit_mlp, flat, ""),
        dl("TK_DL_2", "1D CNN(52주 + 특성)", {"channels": (16, 8, 32), "kernel": (5, 3, 9)}, SD.score_flat, SD.fit_cnn, flat, ""),
        dl("TK_DL_3", "LSTM(52주 + 특성)", {"hidden": (16, 8, 32)}, SD.score_flat, SD.fit_lstm, flat, ""),
        dl("TK_DL_4", "트랜스포머(B6 토큰)", {"d_model": (16, 8, 32)}, SD.score_tokens, SD.fit_transformer, tok, ""),
        dl("TK_DL_5", "그릇 비중 softmax", {"hidden": (32, 16, 64)}, SD.score_tokens, SD.fit_softmax, tok, ""),
    ]
    hyp = H0[:-1] + "고, 세 재료를 섞은 효과가 있다(짝 비교 ETC_5 − 세 재료 중 최고 > 0)"
    # gated=False: 재료 예측 저장이 있어야 돌므로(없으면 판 자료 대기) 재료 테스트(룰·ML_2·DL_4)의 관문이 곧 이 테스트의 관문이다
    out.append(SP.TestSpec(id="TK_ETC_5", track="etc", name="룰·ML_2·DL_4 백분위 합치기", hypothesis=hyp,
                           knobs={"w_rule": (1, 0.5, 2), "w_dl": (1, 0.5, 2)}, score=SE.score, train=SEED_ROW, first_year=first,
                           extra_load=FE.make_extra_load(tok), feature_start=fs(tok), pair_with=("TK_RULE_1", "TK_ML_2", "TK_DL_4"),
                           **{**_common(tok, **_b6_report()), "gated": False}))
    return out


def register(registry: dict | None = None) -> dict:
    reg = SP.REGISTRY if registry is None else registry
    for s in build_specs():
        reg.setdefault(s.id, s)
    return reg


register()
