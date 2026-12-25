"""계산 오류를 '유망 아니오'로 숨기지 않기(규칙 8 (23)): 오류 판·complete·종료 코드 3. 합성 값·가짜 저장소·가짜 연결만 — 인터넷·DB 없음."""
import dataclasses
from pathlib import Path

import pytest

from quant.lab.track import cutcheck as CC
from quant.lab.track import run as TR
from quant.lab.track import scores_etc as ETC
from quant.lab.track import spec as SP
from quant.lab.track import windows3 as W3
from tests import test_track_conn as TRC
from tests import test_track_run as TRN
from tests import test_track_run2 as TR2
from tests import test_track_scores as TRS

ROOT = Path(__file__).resolve().parent.parent
SECRET = TRC.HOST                                      # 예외 메시지 원문에 넣는 가짜 주소 — 공개 산출물에 나오면 안 된다
R1, R2 = "TK_RULE_1", "TK_RULE_2"
M, Q = f"{R1}_M_rule", f"{R1}_Q_rule"
GATES = "lab/track/gates.json"


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.delenv("TK_RERUN", raising=False)
    monkeypatch.setattr(SP, "REGISTRY", {})


class World:
    """이기는 합성 시세 위의 가짜 테스트. fail(knobs) → 올릴 예외|None(부를 때마다 읽으므로 실행 사이에 바꿀 수 있다)."""

    def __init__(self, monkeypatch, tmp_path):
        self.mp, self.out = monkeypatch, tmp_path
        self.conn, self.store, self.logs = TRN.FakeConn(), TR2.Store2(), []
        self.fail = {}
        TRN.patch_load(monkeypatch, TR2.strong_frame())

    def add(self, sid=R1, fail=None, **kw):
        self.fail[sid] = fail or (lambda knobs: None)

        def score(d, data, knobs, model):
            e = self.fail[sid](knobs)
            if e is not None:
                raise e
            return TRN.score_bowl(d, data, knobs, model)
        TRN.register(self.mp, TRN.mk(sid, **{"score": score, **kw}))
        return self

    def go(self, *ids, stage="disc"):
        self.logs.clear()
        return TR.run(self.conn, self.store, list(ids), stage, "t", self.out, self.logs.append)

    def disc(self, sid=R1):
        return self.store.puts[f"lab/track/{sid}/disc.json"]

    def md(self, sid=R1):
        return (self.out / f"track-{sid}-disc.md").read_text(encoding="utf-8")

    def errors(self):
        return {r["strategy"]: r["metrics"]["error"] for r in self.conn.results()}

    def assert_public_clean(self):
        TRC.assert_clean(self.logs)
        files = list(self.out.glob("track-*"))
        assert files and not any(SECRET in p.read_text(encoding="utf-8") for p in files)
        assert SECRET not in repr(self.store.puts)


@pytest.fixture
def w(monkeypatch, tmp_path):
    return World(monkeypatch, tmp_path)


def always(exc):
    return lambda knobs: exc(f"원문 {SECRET}")


def when_a(value, exc):
    return lambda knobs: exc(f"원문 {SECRET}") if knobs["a"] == value else None


# ---------------------------------------------------------------- fail_kind

def test_fail_kind_table():
    ok = {"year": 1997, "diff": 0.01}
    assert TR.CALC_ERROR == 3
    assert TR.fail_kind([], "ValueError") == "ValueError" and TR.fail_kind([ok], "KeyError") == "KeyError"
    assert TR.fail_kind([{"diff": None}], "KeyError") == "KeyError"                       # 예외 이름이 먼저
    assert TR.fail_kind([], None) is None and TR.fail_kind(None, None) is None
    bad = [{"diff": None}, {"diff": float("nan")}, {"diff": float("inf")}, {"diff": float("-inf")}, {"year": 1997}, {"diff": True}, {"diff": "자료 대기"}, None, 0.01]
    for row in bad:
        for table in ([row], [ok, row], [row, ok], [ok, row, ok]):
            assert TR.fail_kind(table, None) == "NotFinite", row
    assert TR.fail_kind([ok, {"diff": 0}, {"diff": -0.5}, {"diff": 1e308}, {"diff": 5e-324}], None) is None


# ---------------------------------------------------------------- 탐색

def test_always_failing_score_is_visible(w):
    w.add(fail=always(ValueError))
    assert w.go(R1) == 3
    assert len(w.conn.results()) == 14 and set(w.errors().values()) == {"ValueError"}
    js = w.disc()
    assert js["complete"] is False and js["promising"] is False and js["promising_cells"] == []
    for name in (M, Q):
        c = js["cells"][name]
        assert c["error"] == "ValueError" and len(c["neighbor_errors"]) == 6 and set(c["neighbor_errors"].values()) == {"ValueError"}
    line = f"{R1}: 계산 오류 판 2개 — {R1}@M_rule(기본 ValueError · 이웃 6개 ValueError), {R1}@Q_rule(기본 ValueError · 이웃 6개 ValueError)"
    assert w.logs.count(line) == 1 and w.md().count(line) == 1
    assert f"- {M}: " in w.md() and "계산 오류(ValueError)" in w.md() and "이웃 계산 오류 6개" in w.md()
    assert not any("판 모임 완료" in s for s in w.logs)
    assert any("남은 판 없음" in s for s in w.logs)                                          # 저장은 됐으므로 남은 목록에는 없다
    w.assert_public_clean()


def test_one_neighbor_error_blocks_confirmation(w):
    w.add(fail=when_a(1, KeyError))
    assert w.go(f"{R1}@M_rule") == 3 and w.go(f"{R1}@Q_rule") == 3
    js = w.disc()
    for name in (M, Q):
        c = js["cells"][name]
        assert c["error"] is None and c["neighbor_errors"] == {f"{name}_a_lo": "KeyError"}
        assert c["promising"] is True                                                      # 판 하나의 유망 규칙(이웃 2/3)은 그대로
    assert js["complete"] is False and js["promising"] is False and len(js["promising_cells"]) == 2
    assert {k for k, v in w.errors().items() if v} == {f"{M}_a_lo", f"{Q}_a_lo"}
    assert "이웃 계산 오류 1개" in w.md() and "· 계산 오류(" not in w.md() and f"{R1}@M_rule(이웃 1개 KeyError)" in w.md()
    w.assert_public_clean()
    TRN.register(w.mp, TRN.oos_spec())
    TRN.patch_load(w.mp, TRN.oos_frame())
    n = len(w.conn.rows)
    assert w.go(R1, stage="oos") == 0
    assert w.conn.locks() == [] and len(w.conn.rows) == n and f"lab/track/{R1}/oos.json" not in w.store.puts


def test_neighbor_kinds_are_counted(w):
    def fail(knobs):
        exc = KeyError if knobs["a"] != 2 else ValueError if knobs["b"] == 4 else None
        return exc and exc(SECRET)
    w.add(fail=fail)
    assert w.go(f"{R1}@M_rule") == 3
    assert w.disc()["cells"][M]["neighbor_errors"] == {f"{M}_a_lo": "KeyError", f"{M}_a_hi": "KeyError", f"{M}_b_lo": "ValueError"}
    line = f"{R1}: 계산 오류 판 1개 — {R1}@M_rule(이웃 2개 KeyError · 이웃 1개 ValueError)"
    assert line in w.logs and line in w.md() and "이웃 계산 오류 3개" in w.md()


def test_nan_diff_without_exception_is_not_finite(w):
    w.add()
    rows = [{"year": 1995, "strat": 0.1, "bench": 0.1, "diff": 0.02, "mdd": -0.1, "swaps": 1}, {"year": 1996, "strat": 0.1, "bench": 0.1, "diff": float("nan"), "mdd": -0.1, "swaps": 1}]
    w.mp.setattr(W3, "table", lambda *a, **k: [dict(r) for r in rows])
    assert w.go(R1) == 3
    assert set(w.errors().values()) == {"NotFinite"} and len(w.conn.results()) == 14
    c = w.disc()["cells"][M]
    assert c["error"] == "NotFinite" and set(c["neighbor_errors"].values()) == {"NotFinite"} and c["mean"] is None
    assert w.disc()["complete"] is False


@pytest.mark.parametrize("bad, good", [(R1, R2), (R2, R1)], ids=["앞 id 오류", "뒤 id 오류"])
def test_two_ids_error_in_either_order(w, bad, good):
    w.add(bad, fail=always(ValueError)).add(good)
    assert w.go(R2, R1) == 3                                                              # run()이 정렬하므로 넣은 순서는 상관없다
    assert w.disc(good)["complete"] is True and w.disc(good)["promising"] is True and w.disc(bad)["complete"] is False
    assert sum(r["strategy"].startswith(good) for r in w.conn.results()) == 14 and len(w.conn.results()) == 28
    assert any(s.startswith(f"{good} 탐색") and "판 모임 완료" in s for s in w.logs)
    assert [s.split(":")[0] for s in w.logs if "계산 오류 판" in s] == [bad] and "계산 오류" not in w.md(good)


def test_rerun_after_error_cell(w):
    w.add(fail=always(ValueError))
    assert w.go(f"{R1}@Q_rule") == 3
    w.fail[R1] = lambda knobs: None
    assert w.go(f"{R1}@M_rule") == 0                                                       # 이번에 잰 판은 정상 — 옛 오류 판만 남음
    js = w.disc()
    assert set(js["cells"]) == {M, Q} and js["complete"] is False and js["promising"] is False and js["promising_cells"] == [M]
    assert sum(f"계산 오류 판 1개 — {R1}@Q_rule(기본 ValueError" in s for s in w.logs) == 1 and not any("판 모임 완료" in s for s in w.logs)
    assert w.go(f"{R1}@Q_rule") == 0
    js = w.disc()
    assert js["complete"] is True and js["promising"] is True and js["cells"][Q]["error"] is None and js["cells"][Q]["neighbor_errors"] == {}
    assert not any("계산 오류" in s for s in w.logs) and any("판 모임 완료" in s for s in w.logs)
    assert len(w.conn.results()) == 21                                                     # 다시 잰 판의 줄은 또 쌓인다


def test_success_then_error_replaces_cell(w):
    w.add()
    assert w.go(R1) == 0 and w.disc()["complete"] is True
    w.fail[R1] = when_a(3, KeyError)
    assert w.go(f"{R1}@M_rule") == 3
    assert w.disc()["complete"] is False and w.disc()["promising"] is False and w.disc()["cells"][M]["neighbor_errors"] == {f"{M}_a_hi": "KeyError"}
    w.fail[R1] = lambda knobs: None
    assert w.go(f"{R1}@M_rule") == 0 and w.disc()["complete"] is True


@pytest.mark.parametrize("gone", [("error",), ("neighbor_errors",), ("error", "neighbor_errors")])
def test_old_shape_cell_is_unknown(w, gone):
    w.add()
    assert w.go(R1) == 0 and w.disc()["complete"] is True and w.disc()["promising"] is True
    for k in gone:
        del w.disc()["cells"][Q][k]
    assert w.go(f"{R1}@M_rule") == 0
    assert set(w.disc()["cells"]) == {M, Q} and w.disc()["complete"] is False and w.disc()["promising"] is False
    assert not any("판 모임 완료" in s for s in w.logs)


@pytest.mark.parametrize("fail", [
    lambda k: ETC.IngredientWait("가짜 재료 없음"),
    lambda k: ETC.IngredientWait("가짜 재료 없음") if k["b"] == 4 else None,
    lambda k: KeyError("가짜") if k["a"] == 1 else ETC.IngredientWait("가짜 재료 없음") if k["b"] == 4 else None,
], ids=["기본", "이웃", "이웃 오류 뒤 대기"])
def test_ingredient_wait_is_not_calc_error(w, fail):
    w.add(fail=fail)
    assert w.go(R1) == 0
    assert w.conn.rows == [] and w.store.puts == {} and not any("계산 오류" in s for s in w.logs)


def test_zero_windows_is_failure_not_calc_error(w):
    w.add(first_year=1998)
    assert w.go(R1) == 0
    js = w.disc()
    assert js["promising"] is False and all(c["error"] is None and c["neighbor_errors"] == {} and c["windows"] == {} for c in js["cells"].values())
    assert set(w.errors().values()) == {None} and "계산 오류" not in w.md()


# ---------------------------------------------------------------- 보고만

@pytest.mark.parametrize("which", ["no_drop", "equal_hold"])
def test_report_only_error_is_noted_only(w, which):
    w.add(**({"drop_col": TRN.BOWL} if which == "no_drop" else {"equal_hold": (TRN.BOWL,)}))
    real = TR._safe_table

    def report_fails(spec, *a, **k):
        if spec is SP.REGISTRY[R1]:                                                      # 기본·이웃은 그대로, 보고만 스펙(바꿔 만든 것)만 예외
            return real(spec, *a, **k)
        return real(TR._dc.replace(spec, score=lambda *x: 1 / 0), *a, **k)
    w.mp.setattr(TR, "_safe_table", report_fails)
    assert w.go(R1) == 0
    js = w.disc()
    assert js["complete"] is True and js["promising"] is True
    for c in js["cells"].values():
        assert c["report_only"]["errors"] == {which: "ZeroDivisionError"} and c["error"] is None and c["neighbor_errors"] == {}
    assert f"보고만 계산 오류({which}: ZeroDivisionError)" in w.md() and set(w.errors().values()) == {None}
    w.mp.setattr(TR, "_safe_table", real)
    assert w.go(R1) == 0 and w.disc()["cells"][M]["report_only"]["errors"] == {} and "계산 오류" not in w.md()


@pytest.mark.parametrize("which", ["no_drop", "equal_hold"])
def test_report_only_nan_diff_is_not_finite(w, which):
    """보고만 계산이 예외 없이 끝났지만 구간표에 유한하지 않은 diff가 섞인 경우도 종류를 적는다."""
    w.add(**({"drop_col": TRN.BOWL} if which == "no_drop" else {"equal_hold": (TRN.BOWL,)}))
    real = TR._safe_table

    def report_nan(spec, *a, **k):
        table, err = real(spec, *a, **k)
        if spec is not SP.REGISTRY[R1]:                                                  # 기본·이웃은 정상 표 그대로
            table = [*table, {**table[0], "diff": float("nan")}]
        return table, err
    w.mp.setattr(TR, "_safe_table", report_nan)
    assert w.go(R1) == 0
    js = w.disc()
    assert js["complete"] is True and js["promising"] is True and set(w.errors().values()) == {None}
    for c in js["cells"].values():
        assert c["report_only"]["errors"] == {which: "NotFinite"} and c["error"] is None and c["neighbor_errors"] == {}
    assert w.md().count(f"보고만 계산 오류({which}: NotFinite)") == 2


def test_disc_md_starts_with_heading(w):
    w.add()
    assert w.go(R1) == 0
    assert w.md().startswith(f"# {R1} 탐색(")                                              # '#' 뒤 빈칸이 없으면 마크다운 제목이 아니다


# ---------------------------------------------------------------- 모델 해

ML = "TK_ML_1"


def ml_world(w, **kw):
    TRN.register(w.mp, TR2.ml_spec([], **kw))
    TRN.patch_load(w.mp, TR2.ml_frame())


def test_feature_start_error_is_recorded(w, capsys):
    def boom(score_data):
        raise LookupError(f"원문 {SECRET}")
    ml_world(w, feature_start=boom)
    assert w.go(ML) == 3
    assert len(w.conn.results()) == 6 and set(w.errors().values()) == {"LookupError"}
    js = w.disc(ML)
    assert js["complete"] is False and len(js["cells"]) == 2
    assert all(c["model_years"] == [] and c["error"] == "LookupError" for c in js["cells"].values())
    assert any("계산 오류 판 2개" in s for s in w.logs) and "계산 오류(LookupError)" in w.md(ML)
    w.assert_public_clean()
    got = capsys.readouterr()
    assert SECRET not in got.out + got.err


def years_fail(*a, **k):
    raise LookupError(f"원문 {SECRET}")


def test_model_years_only_error_reaches_ledger(w):
    ml_world(w)
    w.mp.setattr(TR, "_model_years", years_fail)
    assert w.go(f"{ML}@M_all") == 3
    name = f"{ML}_M_all"
    c = w.disc(ML)["cells"][name]
    assert w.errors() == {name: "LookupError", f"{name}_a_lo": None, f"{name}_a_hi": None}
    assert c["error"] == "LookupError" and c["model_years"] == [] and c["neighbor_errors"] == {} and c["mean"] is not None
    assert w.disc(ML)["complete"] is False
    w.assert_public_clean()


def test_score_error_kind_wins_over_model_years(w):
    w.add(fail=lambda k: ValueError(SECRET) if k["a"] == 2 and k["b"] == 5 and k["c"] == 0.5 else None)       # 기본 조절값만 점수 오류
    w.mp.setattr(TR, "_model_years", years_fail)
    assert w.go(f"{R1}@M_rule") == 3
    assert w.disc()["cells"][M]["error"] == "ValueError" and w.errors()[M] == "ValueError" and w.disc()["cells"][M]["neighbor_errors"] == {}
    assert TR._safe_model_years(None, None, None, None) == ([], "LookupError")


# ---------------------------------------------------------------- 관문

def gate_world(w, **scores):
    TRN.patch_load(w.mp, TRN.disc_frame())
    for sid, score in scores.items():
        TRN.register(w.mp, TRN.mk(sid, score=score, gated=True))


def verdict_of(t):
    """관문 결과의 pass·reasons만(다른 칸은 '연결 함수 없음' cut과 자료 지문뿐이어야 한다)."""
    assert set(t) == {"pass", "reasons", "cut", "data_key"} and t["cut"] == {"ok": False, "ver": CC.VERSION, "why": "연결 함수 없음"}
    return {"pass": t["pass"], "reasons": t["reasons"]}


def boom_score(d, data, knobs, model):
    raise ValueError(f"원문 {SECRET}")


@pytest.mark.parametrize("bad, good", [(R1, R2), (R2, R1)], ids=["앞 테스트 오류", "뒤 테스트 오류"])
def test_gates_exception_returns_calc_error(w, bad, good):
    gate_world(w, **{bad: boom_score, good: TR2.clean_score})
    assert w.go("TK_GATES") == 3
    t = w.store.puts[GATES]["tests"]
    assert verdict_of(t[bad]) == {"pass": False, "reasons": ["관문 오류(ValueError)"]} and t[good]["pass"] is True
    assert "관문 오류(ValueError)" in (w.out / "track-gates.md").read_text(encoding="utf-8") and (w.out / "track-gates.json").exists()
    assert w.conn.rows == []
    w.assert_public_clean()


def test_gates_ordinary_failures_return_zero(w):
    def wait_score(d, data, knobs, model):                                               # ETC_5처럼 관문에서 재료 예측을 읽지 못하는 점수
        raise ETC.IngredientWait("가짜 재료 없음")
    gate_world(w, **{R1: TR2.blind_score, R2: wait_score, "TK_RULE_3": TR2.clean_score})
    assert w.go("TK_GATES") == 0
    t = w.store.puts[GATES]["tests"]
    assert t[R1]["pass"] is False and "흔들기" in t[R1]["reasons"][0]
    assert verdict_of(t[R2]) == {"pass": False, "reasons": [f"{TR.WAIT}: 재료 예측 없음"]} and t["TK_RULE_3"]["pass"] is True
    TRN.patch_load(w.mp, TRN.disc_frame(), missing=["가짜자료"])
    assert w.go("TK_GATES") == 0
    assert all(v["pass"] is False and TR.WAIT in v["reasons"][0] for v in w.store.puts[GATES]["tests"].values())


def test_gates_real_etc5_spec_is_wait_not_error(w):
    """등록된 진짜 TK_ETC_5(합성 시세): 관문은 재료 예측 저장을 묶지 않으므로 늘 재료 대기 — 이것만으로 TK_GATES가 빨간색이 되면 안 된다."""
    rets, fx, div, x = TRS._fake_b6_frame()
    TRN.register(w.mp, dataclasses.replace(TRS.specs()["TK_ETC_5"], first_year=1995, feature_start=None, extra_load=lambda c, s: ({"x": x}, [])))
    TRN.patch_load(w.mp, (rets, fx, div))
    ETC._SRC.clear()
    assert w.go("TK_GATES") == 0
    assert w.store.puts[GATES]["tests"]["TK_ETC_5"]["reasons"] == [f"{TR.WAIT}: 재료 예측 없음"]


# ---------------------------------------------------------------- 문서

def test_docs_describe_exit_code_3():
    lines = (ROOT / "docs" / "LAB.md").read_text(encoding="utf-8").splitlines()

    def item(n):
        got = [s for s in lines if s.lstrip().startswith(f"- ({n})")]
        assert len(got) == 1, n
        return got[0]

    def indent(s):
        return s[:len(s) - len(s.lstrip())]
    assert indent(item(23)) == indent(item(22)) == "   "
    assert "종료 코드 3" in item(23) and "tests/test_track_errors.py" in item(23)
    assert "종료 코드 3" in (ROOT / "docs" / "LAB_RUN.md").read_text(encoding="utf-8")
