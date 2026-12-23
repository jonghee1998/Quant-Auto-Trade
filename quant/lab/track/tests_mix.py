"""Fable 설계 #701 통합 바구니 판 5개 등록(TK_RULE_5~9). 이 모듈을 불러오면 REGISTRY에 들어간다(spec.py 끝에서 불러옴).

조절값·칸 수·대표 판은 설계 그대로(결과를 본 뒤 바꾸지 않음, 이웃 없음). 확인 한 번뿐(탐색 없음): 시작 해 2003~2022, '<id>_OOS' 잠금 1회.
모두 gated=True — 한국 자료 관문(TK_GATES)이 통과를 적은 테스트만 돈다. 무작위 맞수·고루 들기 같은 기준들은 장부 줄·시도 수에 넣지 않는다(시도 0).
mix 설정: pool = 무작위 점수 맞수가 쓰는 결정일 자격 후보(전략 점수로 거르기 전), pool_eq = 후보 고루 들기가 쓰는 후보(시장 관문 없이),
pair_kind = 짝 상대와 무엇을 비교하는지(결과 문장이 이 값을 따른다). ML_6~8은 등록하지 않는다(바탕 탈락, docs/LAB_FORECAST.md).
"""
from __future__ import annotations

from quant.lab.track import feats as FE
from quant.lab.track import rules as R
from quant.lab.track import scores_rule as SR
from quant.lab.track import spec as SP

HYP = "한국을 넣은 통합 바구니가 S&P 500 보유보다 확인 3년 구간 평균 세후 연율이 높다"
HYP_STOP = "RULE_6에서 주식 묶음 손절만 끄면 RULE_6보다 낮다(차이 < 0이 가설 맞음)"
REP = {"TK_RULE_5": "M", "TK_RULE_6": "Q", "TK_RULE_7": "Q", "TK_RULE_8": "Q", "TK_RULE_9": "M"}   # 대표 판(지금 고정): 나머지 판은 보고만
FIXED = {"mom_m": (11, 11, 11), "trend_m": (10, 10, 10)}                                           # 이웃 없음: (값, 값, 값)


def line_count() -> int:
    """장부 줄 수 = 넣은 판(테스트 × 판) + 한국 뺀 판(뺀 판이 있는 테스트 × 판)."""
    return sum(len(SP.variants(s)) * (2 if s.mix.get("no_kr_score") else 1) for s in SP.REGISTRY.values() if s.mix)


def build_specs() -> list:
    kw = {"track": "rule", "universe": "mixed", "first_year": R.MIX_FIRST_YEAR, "gated": True, "rebal": R.REBAL}
    us10, b5 = list(SR.US_SECTORS), list(SR.B6_ETF5)
    b6 = FE.B6_COLS
    base = {"hypothesis": HYP, "needs_data": [], "ff_names": []}
    return [
        SP.TestSpec(id="TK_RULE_5", name="통합: 미국 업종 10 + 코스피200 + 한국 주식형 ETF", knobs=dict(FIXED), score=SR.rule5, n_e=3, n_s=0,
                    etf_tickers=["SPY", *us10], mix={"rep": "M", "us": us10, "pair": "no_kr", "pair_kind": "kr", "no_kr_score": SR.rule5_nokr, "stock_stop": True,
                                                    "pool": SR.pool_rule5, "pool_eq": SR.pool_rule5, "kr_etf": True, "kr_stock": False}, **kw, **base),
        SP.TestSpec(id="TK_RULE_6", name="통합: RULE_5 + 한국 주식 상위 200", knobs=dict(FIXED), score=SR.rule6, n_e=3, n_s=10,
                    etf_tickers=["SPY", *us10], mix={"rep": "Q", "us": us10, "pair": "TK_RULE_5", "pair_kind": "stock", "stock_stop": True,
                                                    "pool": SR.pool_rule6, "pool_eq": SR.pool_rule6, "kr_etf": True, "kr_stock": True}, **kw, **base),
        SP.TestSpec(id="TK_RULE_7", name="통합: RULE_6 + 시장 관문", knobs=dict(FIXED), score=SR.rule7, n_e=3, n_s=10,
                    etf_tickers=["SPY", *us10], mix={"rep": "Q", "us": us10, "pair": "TK_RULE_6", "pair_kind": "gate", "stock_stop": True,
                                                    "pool": SR.pool_rule7, "pool_eq": SR.pool_rule6, "kr_etf": True, "kr_stock": True}, **kw, **base),
        SP.TestSpec(id="TK_RULE_8", name="통합: RULE_6에서 주식 손절 끔", knobs=dict(FIXED), score=SR.rule8, n_e=3, n_s=10,
                    etf_tickers=["SPY", *us10], mix={"rep": "Q", "us": us10, "pair": "TK_RULE_6", "pair_kind": "stop", "stock_stop": False, "expect_negative_pair": True,
                                                    "pool": SR.pool_rule6, "pool_eq": SR.pool_rule6, "kr_etf": True, "kr_stock": True},
                    **kw, **{**base, "hypothesis": HYP_STOP}),
        SP.TestSpec(id="TK_RULE_9", name="통합: B6 ETF 5 + 코스피200, 가치·모멘텀·추세", knobs={**FIXED, "w_val": (1 / 3, 1 / 3, 1 / 3)}, score=SR.rule9, n_e=2, n_s=0,
                    etf_tickers=["SPY", *b5], extra_load=FE.make_extra_load(b6),
                    mix={"rep": "M", "us": b5, "pair": "no_kr", "pair_kind": "kr", "no_kr_score": SR.rule9_nokr, "stock_stop": True,
                         "pool": SR.pool_rule9, "pool_eq": SR.pool_rule9, "kr_etf": False, "kr_stock": False, "b6_etf": FE.B6_ETF},
                    **kw, **base),
    ]


def register(registry: dict | None = None) -> dict:
    reg = SP.REGISTRY if registry is None else registry
    for s in build_specs():
        s.mix["rep"] = REP[s.id]
        reg.setdefault(s.id, s)
    return reg


register()
