"""Fable 설계 #808 추세선 돌파 규칙 판(TK_RULE_10 미국 주식, TK_RULE_11 한국 주식) 등록. 이 모듈을 불러오면 REGISTRY에 들어간다(spec.py 끝에서 불러옴).

설계 그대로(결과를 본 뒤 바꾸지 않음): 탐색 없음, id마다 판 7개를 확인 한 번에 잰다(장부 7줄씩, 합쳐 14줄). 대표 판은 S이고 이웃 6개는 S에만 보고만으로 돌린다.
첫 확인은 미래 정보를 쓴 계산 오류로 무효이고, 고친 설계 #816으로 한 번씩만 다시 잰다(RERUN).
규칙·읽기는 docs/LAB_FORECAST.md '추세선 돌파 규칙 판 TK_RULE_10·11', 관문은 bogates.py, 실행은 borun.py. 모두 gated=True.
"""
from __future__ import annotations

from dataclasses import dataclass

from quant.lab.track import rules as R
from quant.lab.track import spec as SP

PLAN_ISSUE = 808
REP = "S"                                       # 대표 판(판정은 이 판 하나로)
POST_WIN = {"P": 0.468, "PA": 0.271, "PB": 0.271}      # 게시물의 승률(절반 먼저 46.8%, 한 번에 27.1%) — 나란히 적기만 한다


@dataclass(frozen=True)
class BoInfo:
    market: str                                 # 'us' | 'kr'(bodata.load의 시장)
    label: str                                  # 공개 문장용 이름
    years: tuple                                # 시작 해


BO: dict[str, BoInfo] = {
    "TK_RULE_10": BoInfo("us", "미국 주식", tuple(range(2003, 2021))),
    "TK_RULE_11": BoInfo("kr", "한국 주식", tuple(range(2011, 2023))),
}
BO_IDS = tuple(BO)
MIN_CANDS = {"us": 50, "kr": 150}               # 하루 평균 후보 수가 이보다 적은 해가 하나라도 있으면 자료 대기

PLATES: dict[str, str] = {                      # 판 → 가설(결과 보기 전 고정)
    "P": "게시물 그대로 돌리면 S&P 보유보다 3년 구간 평균 세후 연율이 높다",
    "PA": "절반 매도를 없애면 P보다 높다(PA − P > 0)",
    "PB": "2R에서 모두 팔면 P보다 낮다(PB − P < 0)",
    "H": "52주 고점 가까운 종목만 사면 PA보다 높다(H − PA > 0)",
    "S": "다듬은 판이 S&P 보유보다 높다, 짝 S − H > 0",
    "W_M": "같은 신호를 우리 틀(월 교체, −10%p 손절, 다음 날 종가 체결)에 맞춰도 S&P 보유보다 높다",
    "W_Q": "같은 신호를 우리 틀(분기 교체, −10%p 손절, 다음 날 종가 체결)에 맞춰도 S&P 보유보다 높다",
}
PAIRS = (("PA", "P", ">"), ("PB", "P", "<"), ("H", "PA", ">"), ("S", "H", ">"))      # (판, 상대, 가설 부호)
OLD_KEY, NEW_KEY = "_OOS", "_OOS2"               # 첫 확인(무효)과 고친 뒤 다시 재는 확인의 장부 이름 앞부분: '<id><앞부분>_<판>', 잠금은 '<id><앞부분>_LOCK'
FIX_ISSUE = 816                                 # 고친 설계
# 다시 재기 승인 목록(사용자 승인 2026-12-25 '한 번씩 다시 재'). 여기 없는 id는 돌리지 않고, 새 줄이 하나라도 있으면 이유가 있어도 세 번째는 재지 않는다.
RERUN: dict[str, dict] = {
    "TK_RULE_10": {"nth": 2, "reason": "미래 정보 고침, 앞 숫자 안 봄", "approved": "2026-12-25", "fix_plan": FIX_ISSUE},
    "TK_RULE_11": {"nth": 2, "reason": "미래 정보 고침, 앞 숫자 안 봄", "approved": "2026-12-25", "fix_plan": FIX_ISSUE},
}
KNOBS = {"vol_mult": (1.5, 1.0, 3.0), "pivot": (5, 3, 10), "target_r": (2.0, 1.0, 3.0)}      # (값, 이웃 둘) — 이웃은 S에만


def is_bo(sid: str) -> bool:
    return sid in BO


def expected_ledger_lines(ids=BO_IDS) -> int:
    """확인 한 번에 장부에 쌓이는 줄: id마다 판 수(7). 고루 들기·무작위 맞수·이웃·보고만 판은 줄이 없다."""
    return len(PLATES) * len(list(ids))


def ledger_names(sid: str, key: str = NEW_KEY) -> list[str]:
    """그 id의 장부 줄 이름 7개(잠금 제외)."""
    return [f"{sid}{key}_{p}" for p in PLATES]


def trial_names() -> list[str]:
    """우연 보정(DSR)에 늘 넣는 이름 28개: 두 id의 옛 줄과 새 줄. 어느 id를 먼저 돌려도 시도 수가 같다."""
    return [n for sid in BO_IDS for key in (OLD_KEY, NEW_KEY) for n in ledger_names(sid, key)]


def _stub(d, data, knobs, model):
    raise NotImplementedError("추세선 돌파 판은 borun이 매일 장부로 잰다(spec.score를 부르지 않음)")


def build_specs() -> list:
    return [SP.TestSpec(
        id=sid, track="rule", name=f"{info.label} 추세선 돌파", universe="stock", n_e=1, n_s=10, knobs=dict(KNOBS), score=_stub,
        hypothesis=f"{info.label}에서 하락 추세선 돌파를 다듬은 판(S)이 S&P 500 원화 보유보다 3년 구간({info.years[0]}~{info.years[-1]} 시작) 평균 세후 연율이 높다",
        rebal=R.REBAL, first_year=info.years[0], etf_tickers=["SPY"], gated=True, badges=("확인 한 번뿐",)) for sid, info in BO.items()]


def register(registry: dict | None = None) -> dict:
    reg = SP.REGISTRY if registry is None else registry
    for s in build_specs():
        reg.setdefault(s.id, s)
    return reg


register()
