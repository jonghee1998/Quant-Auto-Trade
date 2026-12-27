"""Fable 설계 #701 통합 바구니 규칙 판 5개(TK_RULE_5~9) 등록. 이 모듈을 불러오면 REGISTRY에 들어간다(spec.py 끝에서 불러옴).

설계 그대로(결과를 본 뒤 바꾸지 않음): 이웃 없음(조절값 고정), 판 M·Q, 확인 한 번뿐(탐색 없음 — 한국 자료가 2000년 전에 없어 미국 탐색에서 정한 점수·숫자를 그대로 옮김).
실행은 mixrun.py(통과 기준 2~4·한국 뺀 판 짝 비교·무작위 맞수·고루 들기). 모두 gated=True — 관문이 통과를 적은 테스트만 돈다.
ML_6~8은 등록하지 않는다(바탕 탈락, 시도 0). RULE_12·13(미국 주식)은 이번 범위 밖.
"""
from __future__ import annotations

from dataclasses import dataclass

from quant.lab.track import feats as FE
from quant.lab.track import kr as KR
from quant.lab.track import rules as R
from quant.lab.track import spec as SP

H_BASE = "S&P 500 원화 보유보다 통합 3년 구간(2003~2022) 평균 세후 연율이 높다"


@dataclass(frozen=True)
class Variant:
    """통합 판의 규칙 하나. score 'r4' = (m순위+r순위)/2, 'r1' = 가치 1/3 + 모멘텀·추세 2/3(코스피200은 가치 순위 0.5).
    kr_etf: 'none'(미국 ETF만) | 'k'(코스피200만) | 'all'(코스피200 + 자격 통과 한국 주식형 ETF)."""
    score: str
    kr_etf: str
    stock: bool = False
    gate: bool = False
    stock_stop: bool = True
    n_e: int = 3
    n_s: int = 0


@dataclass(frozen=True)
class MixInfo:
    main: Variant
    rep: str                        # 대표 판(지금 고정): 'M' 또는 'Q'
    partner: Variant                # 짝 상대 규칙
    partner_kind: str               # 'kr_less'(한국 뺀 판: 같은 실행에서 따로 돌리고 장부에 판당 한 줄) | 'in_process'(앞 판을 같은 실행에서 다시 계산, 장부 줄 없음)
    pair_label: str                 # 짝 비교 이름(공개 문장용)
    negative: bool = False          # RULE_8: 짝 차이 < 0이 가설 맞음
    kr_less_reading: bool = False   # 'RULE_5·9만' 한국 넣은 쪽 vs 뺀 쪽 문장


STOCK_N = 10
_R5 = Variant("r4", "all")
_R5_LESS = Variant("r4", "none")
_R6 = Variant("r4", "all", stock=True, n_s=STOCK_N)
_R9 = Variant("r1", "k", n_e=2)
_R9_LESS = Variant("r1", "none", n_e=2)

MIX: dict[str, MixInfo] = {
    "TK_RULE_5": MixInfo(_R5, "M", _R5_LESS, "kr_less", "한국 뺀 판(RULE_4형)", kr_less_reading=True),
    "TK_RULE_6": MixInfo(_R6, "Q", _R5, "in_process", "RULE_5(한국 주식 뺀 판)"),
    "TK_RULE_7": MixInfo(Variant("r4", "all", stock=True, gate=True, n_s=STOCK_N), "Q", _R6, "in_process", "RULE_6(시장 관문 없음)"),
    "TK_RULE_8": MixInfo(Variant("r4", "all", stock=True, stock_stop=False, n_s=STOCK_N), "Q", _R6, "in_process", "RULE_6(주식 손절 켬)", negative=True),
    "TK_RULE_9": MixInfo(_R9, "M", _R9_LESS, "kr_less", "한국 뺀 판(RULE_1형)", kr_less_reading=True),
}
MIX_IDS = tuple(MIX)
R4_KR_EFFECT = (Variant("r4", "k"), _R5_LESS)       # 보고만(PM 지시 (나)): 업종 ETF 10개 + 코스피200 + SPX 판 − 한국 뺀 판. TK_RULE_5를 돌릴 때 같이 계산


def is_mix(sid: str) -> bool:
    return sid in MIX


def expected_ledger_lines(ids=MIX_IDS) -> int:
    """확인 한 번에 장부에 쌓이는 줄: 넣은 판(판 수) + 한국 뺀 판(판 수). 무작위 맞수·고루 들기·보고만 판·앞 판 다시 계산은 줄이 없다."""
    return sum(len(R.REBAL) * (2 if MIX[i].partner_kind == "kr_less" else 1) for i in ids)


def _stub(d, data, knobs, model):
    raise NotImplementedError("통합 판은 mixrun이 점수를 낸다(spec.score를 부르지 않음)")


def build_specs() -> list:
    out = []
    r4 = list(FE.RULE4_ETF)
    b6 = FE.B6_COLS
    for sid, info in MIX.items():
        r9 = info.main.score == "r1"
        cols = b6 if r9 else r4
        knobs = {"mom_m": (11, 11, 11), "trend_m": (10, 10, 10)}
        if r9:
            knobs["w_val"] = (1 / 3, 1 / 3, 1 / 3)
        what = {"TK_RULE_5": "미국 업종 ETF 10개에 코스피200·자격 통과 한국 주식형 ETF를 넣은",
                "TK_RULE_6": "RULE_5에 한국 주식 시총 상위 200(주식 10칸, 몫 50% 상한)을 더한",
                "TK_RULE_7": "RULE_6에 시장 관문(코스피200 점수가 SPX보다 높을 때만 한국 주식 후보)을 더한",
                "TK_RULE_8": "RULE_6에서 주식 묶음 손절만 끈",
                "TK_RULE_9": "B6 ETF 5개에 코스피200을 넣은 가치·모멘텀·추세"}[sid]
        hyp = f"{what} 판이 {H_BASE}" + (" — 짝 차이(이 판 − RULE_6)가 0보다 작다(이 판이 RULE_6보다 낮다 = 차이 < 0이 가설 맞음)" if info.negative else "")
        out.append(SP.TestSpec(
            id=sid, track="rule", name=f"통합 바구니 {sid[-1]}번", hypothesis=hyp, universe="mixed", n_e=info.main.n_e, n_s=info.main.n_s,
            knobs=knobs, score=_stub, rebal=R.REBAL, first_year=R.MIX_FIRST_YEAR, korea=True, kr_load=KR.kr_load,
            etf_map=FE.B6_ETF if r9 else FE.RULE4_ETF, ff_names=FE.ff_names(cols), needs_data=FE.ff_names(cols),
            extra_load=FE.make_extra_load(b6) if r9 else None, etf_lag_extra=("x",) if r9 else (), gated=True,
            badges=("확인 한 번뿐", "한국 자료 2000년 전 없음")))
    return out


def register(registry: dict | None = None) -> dict:
    reg = SP.REGISTRY if registry is None else registry
    for s in build_specs():
        reg.setdefault(s.id, s)
    return reg


register()
