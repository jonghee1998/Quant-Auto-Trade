"""새 기준 테스트 등록 틀(규칙 8). 테스트 하나 = TestSpec 하나. REGISTRY에는 tests14가 1차 테스트(룰 4·ML 4, 이어서 DL·ETC)를 등록한다.

'판' = rebal × train 한 조합(룰은 train 없음 → rebal만). '이웃' = 같은 판에서 조절값 하나만 한 칸 위·아래로 바꾼 것.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable

from quant.lab.track import rules as R
from quant.lab.track import schedule as SC
from quant.lab.track import verdict as V

TRACKS = ("rule", "ml", "dl", "etc")
UNIVERSES = ("bowl", "stock", "mixed")
ID_RE = re.compile(r"^TK_(RULE|ML|DL|ETC)_[0-9]+$")


@dataclass
class TestSpec:
    __test__ = False                                  # pytest가 테스트 클래스로 모으지 않게

    id: str                                           # 'TK_<트랙>_<번호>' 예 'TK_RULE_1'
    track: str                                        # 'rule'|'ml'|'dl'|'etc'
    name: str
    hypothesis: str
    universe: str                                     # 'bowl'|'stock'|'mixed'
    n_e: int
    n_s: int
    knobs: dict                                       # {이름: (값, 한 칸 아래, 한 칸 위)} 최대 3개
    score: Callable                                   # score(d, data, knobs, model) → {자산: 점수}(SPX 포함)
    rebal: tuple = R.REBAL                            # ('M', 'Q')
    train: tuple | None = None                        # ('all','y10','y5') 또는 None(룰)
    fit: Callable | None = None                       # fit(train_data, knobs, ctx) → model|None. train_data = score_data의 모든 표를 학습 끝 날에서 자른 사전, ctx = {rebal, h, train, feature_start, tr_s, tr_e}
    korea: bool = False                               # 한국 자산을 고르는 테스트(한국 확인 필요)
    etf_map: dict | None = None                       # {그릇 열: 미국 ETF 티커} — ETF 대응(확인의 실제 ETF 판)
    ff_names: list = field(default_factory=list)
    etf_tickers: list = field(default_factory=list)
    needs_data: list = field(default_factory=list)
    first_year: int = 1927                            # 준비 기간이 끝나 첫 구간이 시작할 수 있는 해
    kind_of: Callable | None = None                   # 자산 → 종류(rules.KINDS). 없으면 기본 규칙
    extra_load: Callable | None = None                # extra_load(conn, store) → ({이름: 날짜 인덱스 표}, 못 읽은 이름 목록). score_data에 이름 그대로 들어간다
    feature_start: Callable | None = None             # feature_start(score_data) → 특성이 다 있는 첫 날(학습 길이를 그날부터 셈). 없으면 수익표 첫 날
    kr_load: Callable | None = None                   # kr_load(conn, store) → (한국 자산 일 수익표, 같은 열의 일 배당률표, 못 읽은 이름 목록)
    etf_lag_extra: tuple = ()                         # 확인의 실제 ETF 판에서 6개월 늦춰 쓸 추가 표 이름(BE/ME)
    gated: bool = False                               # True면 관문(TK_GATES)이 gates.json에 '통과'를 적은 테스트만 탐색·확인이 돈다
    drop_col: str | None = None                       # 보고만: 이 열을 후보에서 뺀 판(예 HITEC 뺀 판)
    equal_hold: tuple | None = None                   # 보고만: 이 그릇들을 고루 든 기준(칸 수 = 그릇 수)
    pair_with: tuple = ()                             # 보고만: 짝 비교할 다른 테스트 id(같은 판·같은 시작 해끼리)
    badges: tuple = ()                                # 고정 딱지(예 '이미 본 구간')
    mix: dict | None = None                           # 통합 바구니 판(#701) 설정(대표 판·짝 상대·한국 뺀 판·손절 끄기 등). None이면 기존 14개 테스트

    def __post_init__(self):
        V.check_spec(self.knobs)                      # 4개 이상이면 ValueError
        if not ID_RE.match(self.id):
            raise ValueError(f"id는 'TK_<트랙>_<번호>' 꼴: {self.id!r}")
        if self.track not in TRACKS or self.universe not in UNIVERSES:
            raise ValueError("track·universe 값이 틀림")
        if not self.rebal or any(r not in R.REBAL for r in self.rebal):
            raise ValueError(f"rebal은 {R.REBAL} 중에서")
        if self.train is not None and (not self.train or any(t not in SC.TRAIN_KINDS for t in self.train)):
            raise ValueError(f"train은 {SC.TRAIN_KINDS} 중에서 또는 None")
        for k, v in self.knobs.items():
            if not (isinstance(v, tuple) and len(v) == 3):
                raise ValueError(f"조절값 {k}: (값, 한 칸 아래, 한 칸 위) 세 개가 필요")
        if self.track in ("ml", "dl") and (self.train is None or self.fit is None):
            raise ValueError("ML·DL은 train과 fit이 필요")


REGISTRY: dict = {}                                   # 등록은 파일 끝의 tests14가 한다


def variants(spec: TestSpec) -> list[tuple]:
    """판 목록 [(rebal, train|None)]. 룰(train 없음)은 rebal만."""
    trains = list(spec.train) if spec.train else [None]
    return [(r, t) for r in spec.rebal for t in trains]


def neighbors(spec: TestSpec, cell: tuple) -> list[dict]:
    """판과 같은 rebal·train에서 조절값 하나씩 위·아래로 바꾼 이웃(판당 최대 2×조절값 수).
    [{'knob', 'side'('lo'|'hi'), 'values'(조절값 전체 {이름: 값})}] — 기록 이름은 verdict.neighbor_names 순서(조절값마다 lo, hi)."""
    if cell not in variants(spec):
        raise ValueError(f"이 스펙의 판이 아님: {cell!r}")
    base = {k: v[0] for k, v in spec.knobs.items()}
    out = []
    for k, v in spec.knobs.items():
        for side, val in (("lo", v[1]), ("hi", v[2])):
            out.append({"knob": k, "side": side, "values": {**base, k: val}})
    return out


from quant.lab.track import tests14  # noqa: E402,F401  (Fable 설계 #626 1차 테스트 등록 — REGISTRY가 만들어진 뒤에 불러온다)
from quant.lab.track import tests_mix  # noqa: E402,F401  (Fable 설계 #701 통합 바구니 판 RULE_5~9 등록)
