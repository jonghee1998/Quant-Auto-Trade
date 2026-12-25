"""화면(lib/labRecordView.ts·lib/labTracks.ts)과 새 기준 트랙 실행기(quant/lab/track)의 약속이 같은지. 가짜 값만 — 인터넷·DB 없음."""
import inspect
import json
import re
from pathlib import Path

import pytest

from quant.lab.track import run as RUN
from quant.lab.track import spec as SP
from quant.lab.track import verdict as V

ROOT = Path(__file__).resolve().parents[1]
CASES = json.loads((ROOT / "tests" / "fixtures" / "track_promising.json").read_text(encoding="utf-8"))["cases"]
TRACKS_TS = (ROOT / "lib" / "labTracks.ts").read_text(encoding="utf-8")
VIEW_TS = (ROOT / "lib" / "labRecordView.ts").read_text(encoding="utf-8")


def _block(src: str, name: str) -> str:
    """`export const NAME: … = { … };`의 중괄호 안."""
    m = re.search(rf"export const {name}\b[^=]*= \{{(.*?)\}};", src, re.S)
    assert m, f"{name}을 찾지 못함"
    return m.group(1)


@pytest.mark.parametrize("c", CASES, ids=lambda c: c["name"])
def test_same_cases_as_screen_rule(c):
    assert V.is_promising(c["mean"], c["neighbors"]) is c["expect"]


def test_cases_cover_required_kinds():
    assert len(CASES) >= 10
    assert {c["expect"] for c in CASES} == {True, False}
    assert any(c["neighbors"] == [] for c in CASES)
    assert any(None in (c["neighbors"] or []) for c in CASES)
    assert {len(c["neighbors"]) % 2 for c in CASES if c["neighbors"]} == {0, 1}
    assert any(c["mean"] is None for c in CASES)
    assert any(c["mean"] == 0 for c in CASES)
    assert any(c["mean"] is not None and c["mean"] < 0 for c in CASES)


def test_record_names_match_docs():
    """화면이 읽는 기록 이름: 기본 '<id>_<rebal>_<train>', 이웃 '<기본>_<조절값>_lo|_hi', 검증 '<id>_OOS_<꼬리표>_<rebal>_<train>'."""
    spec = SP.TestSpec(id="TK_RULE_901", track="rule", name="가짜 테스트", hypothesis="가짜", universe="bowl", n_e=1, n_s=1,
                       knobs={"aa_m": (2, 1, 3), "bb_m": (5, 4, 6)}, score=lambda *a: {})
    cells = [V.cell_name(spec.id, *c) for c in SP.variants(spec)]
    assert cells == ["TK_RULE_901_M_rule", "TK_RULE_901_Q_rule"]
    assert V.cell_name("TK_ML_901", "Q", "y10") == "TK_ML_901_Q_y10"
    names = V.neighbor_names(cells[0], spec.knobs)
    assert names == ["TK_RULE_901_M_rule_aa_m_lo", "TK_RULE_901_M_rule_aa_m_hi", "TK_RULE_901_M_rule_bb_m_lo", "TK_RULE_901_M_rule_bb_m_hi"]
    # 이웃 줄의 params.neighbor를 기본 이름에 붙이면 그대로 이웃 이름이다(화면이 이 관계를 확인한다)
    assert names == [f"{cells[0]}_{n['knob']}_{n['side']}" for n in SP.neighbors(spec, SP.variants(spec)[0])]
    src = inspect.getsource(RUN)
    assert "{\"neighbor\": f\"{item['knob']}_{item['side']}\"}" in src
    assert "f\"{spec.id}_OOS_{tag}_{cell[0]}_{cell[1] or 'rule'}\"" in src
    assert set(re.findall(r'"(US_BOWL|US_ETF|KR)"', src)) == {"US_BOWL", "US_ETF", "KR"}
    assert "(US_BOWL|US_ETF|KR)" in VIEW_TS


def test_screen_names_are_registered():
    names = re.findall(r"^\s*(\w+): '[^']+',?$", _block(TRACKS_TS, "TRACK_TEST_NAMES"), re.M)
    assert names and len(names) == len(set(names))
    assert set(names) <= set(SP.REGISTRY), set(names) - set(SP.REGISTRY)      # REGISTRY에만 있는 새 id는 허용


def test_expected_combos_match_registry():
    expected = {k: int(v) for k, v in re.findall(r"(\w+): (\d+)", _block(VIEW_TS, "EXPECTED_COMBOS"))}
    assert set(expected) == set(SP.TRACKS)
    assert SP.REGISTRY
    for tid, spec in SP.REGISTRY.items():
        track = tid.split("_")[1].lower()                                       # 화면처럼 id 접두로 정한다
        assert len(SP.variants(spec)) == expected[track], tid
