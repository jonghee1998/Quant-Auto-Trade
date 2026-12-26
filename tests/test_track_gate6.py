"""누수 관문(G6): 여섯 줄기(룰·ML·DL·ETC·통합 바구니·추세선 돌파)의 확인은 gates.json의 cut.ok가 정확히 True이고 지금 VERSION·코드 지문일 때만 자료를 읽는다.
가짜 저장소·가짜 연결만 — 인터넷·DB 없음."""
import ast
import copy
import dataclasses
import json
from pathlib import Path

import pytest
from bohelp import gates_ok
from mixhelp import FakeConn

from quant.lab.track import bodata as BD
from quant.lab.track import cutcheck as CC
from quant.lab.track import mixdata as MD
from quant.lab.track import run as TR
from quant.lab.track import spec as SP
from tests import test_track_run as TRN

ROOT = Path(__file__).resolve().parents[1]
GATES = "lab/track/gates.json"
TRACKS = {"룰": "TK_RULE_1", "ML": "TK_ML_1", "DL": "TK_DL_1", "ETC": "TK_ETC_5", "통합 바구니": "TK_RULE_6", "추세선 돌파": "TK_RULE_10"}


class Read(BaseException):
    """종목·시세 자료 읽기에 들어섰다는 표시. 실행기가 읽기 예외를 '잠그기 전 멈춤'으로 바꿔도 여기까지 온 것이 드러나게 Exception이 아니다."""


class Store:
    """gates.json과 유망 판이 있는 disc.json만 답한다. gates가 예외면 읽을 때 낸다."""

    def __init__(self, gates):
        self.gates, self.puts = gates, {}

    def get_json(self, key, default=None):
        if key == GATES:
            if isinstance(self.gates, Exception):
                raise self.gates
            return default if self.gates is None else self.gates
        if key.endswith("/disc.json"):
            sid = key.split("/")[2]
            name = f"{sid}_M_{(SP.REGISTRY[sid].train or ['rule'])[0]}"
            return {"id": sid, "promising": True, "complete": True, "promising_cells": [name], "cells": {name: {"promising": True}}}
        return default

    def put_json(self, key, obj):
        self.puts[key] = obj


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("TK_RERUN", raising=False)


@pytest.fixture
def reads(monkeypatch):
    """자료 읽기 길 셋을 모두 가짜로: 부르면 적고 Read를 낸다."""
    seen = []

    def boom(*a, **k):
        seen.append(1)
        raise Read
    for mod, name in ((TR.TD, "load"), (TR, "_load"), (MD, "build_bundle"), (BD, "load")):
        monkeypatch.setattr(mod, name, boom)
    return seen


def confirm(sid, gates, out, said=None):
    conn, store = FakeConn(), Store(gates)
    rc = TR.run(conn, store, [sid], "oos", "sha", out, (said.append if said is not None else lambda s: None), code="CODE")
    return rc, conn, store


def _with(js, sid, **cut):
    js = copy.deepcopy(js)
    js["tests"][sid]["cut"].update(cut)
    return js


def _drop(js, sid):
    js = copy.deepcopy(js)
    del js["tests"][sid]["cut"]
    return js


def _test(js, sid, t):
    js = copy.deepcopy(js)
    js["tests"][sid] = t
    return js


def _no_ver(js, sid):
    js = copy.deepcopy(js)
    del js["tests"][sid]["cut"]["ver"]
    return js


BAD = {
    "cut 없음": _drop,
    "ok False": lambda js, s: _with(js, s, ok=False),
    "ok 글자 true": lambda js, s: _with(js, s, ok="true"),
    "ok 1": lambda js, s: _with(js, s, ok=1),
    "ok null": lambda js, s: _with(js, s, ok=None),
    "버전 다름": lambda js, s: _with(js, s, ver=CC.VERSION + 1),
    "버전 글자": lambda js, s: _with(js, s, ver=str(CC.VERSION)),
    "버전 True": lambda js, s: _with(js, s, ver=True),
    "버전 없음": _no_ver,
    "cut이 목록": lambda js, s: _test(js, s, {**js["tests"][s], "cut": [True]}),
    "cut이 True": lambda js, s: _test(js, s, {**js["tests"][s], "cut": True}),
    "코드 지문 다름": lambda js, s: {**js, "sha": "OLD"},
    "코드 지문 없음": lambda js, s: {"tests": js["tests"]},
    "테스트 없음": lambda js, s: {**js, "tests": {}},
    "테스트가 글자": lambda js, s: _test(js, s, "통과"),
    "tests가 목록": lambda js, s: {**js, "tests": []},
    "gates.json이 글자": lambda js, s: "x",
    "gates.json 없음": lambda js, s: None,
    "gates.json 읽기 예외": lambda js, s: RuntimeError("읽기 실패(가짜)"),
}
CUT_ONLY = [k for k in BAD if k.startswith(("cut", "ok", "버전"))]                             # 기존 관문은 통과한 경우


@pytest.mark.parametrize("track", list(TRACKS))
@pytest.mark.parametrize("case", list(BAD))
def test_bad_cut_never_reads_or_locks(reads, tmp_path, track, case):
    sid, said = TRACKS[track], []
    rc, conn, store = confirm(sid, BAD[case](gates_ok(sid), sid), tmp_path, said)
    assert rc == 0 and conn.rows == [] and store.puts == {} and reads == []                   # 잠금 0줄·장부 0줄·자료 읽기 0회
    js = json.loads((tmp_path / f"track-{sid}-oos.json").read_text(encoding="utf-8"))
    leak = case in CUT_ONLY or not SP.REGISTRY[sid].gated
    assert js["status"] == ("관문 미통과(누수 관문)" if leak else "관문 미통과") and js["pass"] is False
    assert any("관문 미통과" in s for s in said) and (not leak or any("누수 관문" in s for s in said))


@pytest.mark.parametrize("track", list(TRACKS))
def test_good_cut_reaches_the_data(reads, tmp_path, track):
    with pytest.raises(Read):
        confirm(TRACKS[track], gates_ok(TRACKS[track]), tmp_path)
    assert reads == [1]


def test_all_gated_flags_are_covered():
    assert SP.REGISTRY["TK_ETC_5"].gated is False and all(SP.REGISTRY[s].gated for k, s in TRACKS.items() if k != "ETC")
    assert {s.track for s in (SP.REGISTRY[x] for x in TRACKS.values())} == {"rule", "ml", "dl", "etc"}


def test_blank_code_is_not_cut_pass():
    spec = SP.REGISTRY["TK_ETC_5"]
    for written, now in (("", ""), (None, None), ("CODE", ""), ("CODE", "  "), ("  ", "CODE")):
        assert TR._cut_ok(Store({**gates_ok(spec.id), "sha": written}), spec, lambda s: None, now) is False, (written, now)
    assert TR._cut_ok(Store(gates_ok(spec.id)), spec, lambda s: None, "CODE") is True


def test_disc_runs_without_cut(monkeypatch, tmp_path):
    """탐색은 누수 관문을 보지 않는다."""
    monkeypatch.setattr(SP, "REGISTRY", {})
    TRN.register(monkeypatch, TRN.mk(gated=True))
    TRN.patch_load(monkeypatch, TRN.disc_frame())
    conn, store = TRN.FakeConn(), TRN.FakeStore()
    store.puts[GATES] = _drop(gates_ok("TK_RULE_1"), "TK_RULE_1")
    assert TR.run(conn, store, ["TK_RULE_1"], "disc", "sha", tmp_path, lambda s: None, code="CODE") == 0
    assert len(conn.results("disc")) == 14


# ---------------------------------------------------------------- 지운 이름

def _names(tree):
    """파일의 모든 이름: 변수·속성·정의·인자·import."""
    for n in ast.walk(tree):
        for a in ("id", "attr", "name", "arg", "asname"):
            if isinstance(getattr(n, a, None), str):
                yield getattr(n, a)


def test_old_names_are_gone_everywhere():
    """quant/ 아래에 _ends·reused·stock_of가 없고 Pack에 lock이 없다. quant/kr/fund_*.py의 stock_of는 '고유번호 → 종목코드' 사전 변수로 이 이름과 관계가 없어 그 세 파일의 변수·인자만 봐준다."""
    other = {ROOT / "quant/kr" / f for f in ("fund_backfill.py", "fund_xbrl.py", "fund_old.py")}
    files = sorted((ROOT / "quant").rglob("*.py"))
    assert len(files) > 50 and other <= set(files)
    for f in files:
        tree = ast.parse(f.read_text(encoding="utf-8"))
        old = {"_ends", "_after_end", "reused", "REUSE_DAYS", *(() if f in other else ("stock_of",))} & set(_names(tree))
        assert not old, (f.name, old)
        assert not [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.ClassDef)) and n.name == "stock_of"], f.name
    assert not {"lock", "last", "end", "delist"} & {x.name for x in dataclasses.fields(BD.Pack)}
    text = "\n".join(f.read_text(encoding="utf-8") for f in (ROOT / "quant/lab/track").glob("bo*.py"))
    assert '["stock"]' not in text and "'stock'" not in text and "Pack.lock" not in text
