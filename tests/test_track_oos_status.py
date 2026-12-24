"""확인(한 번만) 결과 구분: 통과·탈락·측정 실패와 종료 코드 3(규칙 8 (25)). 합성 값·가짜 저장소·가짜 연결만 — 인터넷·DB 없음."""
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from quant.lab.track import run as TR
from quant.lab.track import scores_etc as ETC
from quant.lab.track import spec as SP
from quant.lab.track import verdict as V
from quant.lab.track import windows3 as W3
from tests import test_track_conn as TRC
from tests import test_track_oos_guard as TRG
from tests import test_track_run as TRN
from tests import test_track_scores_dl as TDL

ROOT = Path(__file__).resolve().parent.parent
SECRET = TRC.HOST                                      # 예외 메시지 원문에 넣는 가짜 주소 — 공개 산출물에 나오면 안 된다
BOWL, ETF, KA = TRN.BOWL, TRN.ETF, TRG.KA
SID = "TK_RULE_1"
PASS, LOSS, FAIL = "통과", "탈락", "측정 실패"
HINT = "잠금은 그대로 — 원인을 고친 뒤 사람이 TK_RERUN에 이유를 적어야 다시 잴 수 있음"
NAN = float("nan")


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.delenv("TK_RERUN", raising=False)
    monkeypatch.setattr(SP, "REGISTRY", {})
    ETC._SRC.clear()


def tag_of(data):
    """점수 자료가 어느 판 것인지: 한국 열이 있으면 'kr', SPX가 SPY 수익이면 'etf', 아니면 그릇('')."""
    r = data["rets"]
    return "kr" if KA in r.columns else "etf" if r["SPX"].equals(r["SPY"]) else ""


class World:
    """확인 한 번을 돌리는 가짜 세계. fail = {꼬리표: 예외 종류}(부를 때마다 읽으므로 실행 사이에 바꿀 수 있다)."""

    def __init__(self, monkeypatch, out, frame=None, sid=SID, cells=("M_rule",), score=None, store=None, **kw):
        self.mp, self.out, self.sid, self.fail, self.logs = monkeypatch, out, sid, {}, []
        self.names = [f"{sid}_{c}" for c in cells]
        self.conn, self.store = TRN.FakeConn(), store or TRC.TR2.Store2()
        self.store.puts[f"lab/track/{sid}/disc.json"] = {"id": sid, "promising": True, "promising_cells": self.names, "cells": {n: {"promising": True} for n in self.names}}

        def by_plate(d, data, knobs, model):
            e = self.fail.get(tag_of(data))
            if e is not None:
                raise e(f"원문 {SECRET}")
            return TRN.score_bowl(d, data, knobs, model)
        self.spec = TRN.register(monkeypatch, TRN.oos_spec(id_=sid, score=score or by_plate, **kw))
        TRN.patch_load(monkeypatch, frame or TRN.oos_frame())

    def go(self):
        self.logs.clear()
        return TR.run(self.conn, self.store, [self.sid], "oos", "t", self.out, self.logs.append)

    def js(self):
        return self.store.puts[f"lab/track/{self.sid}/oos.json"]

    def cell(self, i=0):
        return self.js()["cells"][self.names[i]]

    def md(self):
        return (self.out / f"track-{self.sid}-oos.md").read_text(encoding="utf-8")

    def log(self):
        return "\n".join(self.logs)

    def ledger(self):
        return {r["strategy"].removeprefix(f"{self.sid}_OOS_"): r["metrics"]["error"] for r in self.conn.results()}

    def assert_result(self, rc, status, passed):
        """종료 코드·전체 상태·잠금 1줄·md 끝줄·log 끝줄, 공개 산출물에 원문 없음."""
        assert self.go() == rc
        assert self.js()["status"] == status and self.js()["pass"] is passed
        assert self.conn.locks() == [f"{self.sid}_OOS_LOCK"]
        tail = f"통과 {'예' if passed else '아니오'} · {status}"
        assert f"\n{tail}\n" in self.md() and f"{self.sid} 확인: {tail}" in self.logs
        hinted = any(c["status"] == FAIL for c in self.js()["cells"].values())
        assert (HINT in self.md()) is hinted and (HINT in self.log()) is hinted
        assert ("TK_RERUN" in self.md()) is hinted and ("TK_RERUN" in self.log()) is hinted
        self.assert_public_clean()

    def assert_public_clean(self):
        TRC.assert_clean(self.logs)
        files = list(self.out.glob("track-*"))
        assert files and not any(s in p.read_text(encoding="utf-8") for p in files for s in (SECRET, KA))
        assert KA not in self.log() and SECRET not in repr(self.store.puts)


@pytest.fixture
def two_starts():
    """시작 해가 둘(2021·2022)인 표 — first_year=2021과 함께 쓴다."""
    return TRG.us_frame("2020-11-02", "2024-12-31")


@pytest.fixture
def judged(monkeypatch):
    """judge_pass가 돌려준 값 목록."""
    seen, real = [], V.judge_pass
    monkeypatch.setattr(V, "judge_pass", lambda *a: seen.append(real(*a)) or seen[-1])
    return seen


def cut_windows(monkeypatch, keep):
    """장부가 만드는 구간만 앞 keep개로 줄인다(잠그기 전 점검은 book의 원본을 보므로 지나간다)."""
    real = W3.window_bounds
    monkeypatch.setattr(W3, "window_bounds", lambda *a, **k: real(*a, **k)[:keep])


# ---------------------------------------------------------------- 순수 함수

def test_oos_status_table():
    up, down, err = (0.01, None), (-0.01, None), (NAN, "ValueError")
    table = [
        ([up, up], PASS), ([up, err], FAIL), ([down, err], LOSS), ([err, down], LOSS), ([(0, None)], LOSS), ([(NAN, None)], LOSS),
        ([(NAN, None, True)], FAIL), ([(-0.01, None, True)], LOSS), ([err], FAIL), ([], FAIL), ([(0.01, None, True)], FAIL), ([down, (0.01, None, True)], LOSS),
        # 순서·세 plate·3개짜리의 False
        ([err, up], FAIL), ([(0.01, None, True), down], LOSS), ([up, up, err], FAIL), ([up, err, down], LOSS), ([(0.01, None, False)], PASS), ([(NAN, None, False)], LOSS),
        ([(0, None, True)], LOSS), ([up, (NAN, None, True)], FAIL), ([err, (NAN, None)], LOSS), ([(NAN, None), up], LOSS),
        # 오류가 있는 plate의 평균은 탈락의 근거가 아니다
        ([(-0.01, "LookupError")], FAIL), ([(0.01, "LookupError"), up], FAIL), ([(NAN, "ValueError", True)], FAIL),
        # 유한하지 않은 값·아주 작은 값·아주 큰 값
        ([(None, None)], LOSS), ([(float("inf"), None)], LOSS), ([(float("inf"), None, True)], FAIL), ([(5e-324, None)], PASS), ([(1e308, None)], PASS), ([(-1e308, None)], LOSS),
    ]
    for plates, want in table:
        assert TR.oos_status(plates) == want, plates


def test_usable_years_table():
    years = [2000, 2001, 2002, 2003]
    every = set(range(1999, 2006))
    assert TR.usable_years(years, None) == years and TR.usable_years(years, every) == years
    assert TR.usable_years([2001], set(range(2000, 2004))) == [2001]                           # 필요한 해(y−1~y+2)가 딱 맞게 있음
    assert TR.usable_years(years, every - {1999}) == [2001, 2002, 2003]                        # 첫 예측 해가 2000: 2000 시작은 앞 해 12월 점수가 없다
    assert TR.usable_years(years, every - {2005}) == [2000, 2001, 2002]
    assert TR.usable_years(years, every - {2002}) == [] and TR.usable_years([*range(1999, 2008)], set(range(1998, 2010)) - {2002}) == [1999, 2004, 2005, 2006, 2007]
    assert TR.usable_years(years, set()) == [] and TR.usable_years([], every) == [] and TR.usable_years([], None) == []


def test_clean_pass(monkeypatch, tmp_path):
    w = World(monkeypatch, tmp_path, korea=True, kr_load=TRG.loader(TRG.kr_tab()))
    w.assert_result(0, PASS, True)
    c = w.cell()
    assert c["status"] == PASS and c["pass"] is True
    assert c["windows"] == {t: {"n": 1, "expected": 1} for t in ("", "etf", "kr")} and c["errors"] == {"": None, "etf": None, "kr": None}
    assert set(c["cache_keys"]) == set(c["errors"]) and c["model_years"] == []
    assert w.md().count("(구간 1/1)") == 3 and w.log().count("구간 1/1") == 3 and "오류" not in w.md() + w.log()


def test_only_measured_tags_are_reported(monkeypatch, tmp_path):
    w = World(monkeypatch, tmp_path, etf_map=None, etf_tickers=[])
    w.assert_result(0, PASS, True)
    assert w.cell()["errors"] == {"": None} and set(w.cell()["windows"]) == {""} and w.md().count("구간 ") == 1


@pytest.mark.parametrize("verdict", [False, None, 1])
def test_pass_needs_verdict_true(monkeypatch, tmp_path, verdict):
    """상태가 '통과'여도 판정 함수가 True를 주지 않으면(모름 포함) 판도 테스트 전체도 통과가 아니다."""
    monkeypatch.setattr(V, "judge_pass", lambda *a: verdict)
    w = World(monkeypatch, tmp_path)
    w.assert_result(0, PASS, False)
    assert w.cell()["status"] == PASS and w.cell()["pass"] is False


def test_korea_expected_uses_korean_start_years(monkeypatch, tmp_path, two_starts):
    """한국 확인은 미국보다 늦은 해부터 시작한다(진짜는 2002년과 2000년, 여기서는 2022년과 2021년)."""
    monkeypatch.setattr(TR.R, "KR_CONFIRM_FIRST_YEAR", 2022)
    w = World(monkeypatch, tmp_path, two_starts, first_year=2021, korea=True, kr_load=TRG.loader(TRG.kr_tab()))
    w.assert_result(0, PASS, True)
    assert w.cell()["windows"] == {"": {"n": 2, "expected": 2}, "etf": {"n": 2, "expected": 2}, "kr": {"n": 1, "expected": 1}}


# ---------------------------------------------------------------- 오류

def test_etf_error_is_measurement_failure(monkeypatch, tmp_path, capsys):
    w = World(monkeypatch, tmp_path)
    w.fail = {"etf": ValueError}
    w.assert_result(3, FAIL, False)
    c = w.cell()
    assert c["status"] == FAIL and c["pass"] is False and c["errors"] == {"": None, "etf": "ValueError"} and c["windows"]["etf"] == {"n": 0, "expected": 1}
    assert w.ledger() == {"US_BOWL_M_rule": None, "US_ETF_M_rule": "ValueError"}                # 오류 난 실행도 장부에 한 줄
    for text in (w.md(), w.log()):
        assert FAIL in text and "TK_RERUN" in text and "구간 0/1 · 오류 ValueError" in text
    got = capsys.readouterr()
    assert SECRET not in got.out + got.err
    n = len(w.conn.rows)
    with pytest.raises(SystemExit):                                                             # 자동으로 풀리거나 다시 재지 않는다
        w.go()
    assert len(w.conn.rows) == n and len(w.conn.locks()) == 1


def test_korea_error_is_measurement_failure(monkeypatch, tmp_path):
    w = World(monkeypatch, tmp_path, korea=True, kr_load=TRG.loader(TRG.kr_tab()))
    w.fail = {"kr": KeyError}
    w.assert_result(3, FAIL, False)
    assert w.cell()["errors"] == {"": None, "etf": None, "kr": "KeyError"} and w.ledger()["KR_M_rule"] == "KeyError"


def test_loss_with_error_stays_loss(monkeypatch, tmp_path):
    w = World(monkeypatch, tmp_path, TRN.synth("2021-11-01", "2024-12-31", bowl_drift=-0.002, with_etf=True))
    w.fail = {"etf": ValueError}
    w.assert_result(3, LOSS, False)
    assert w.cell()["us_bowl"] < 0 and w.cell()["status"] == LOSS and w.cell()["errors"]["etf"] == "ValueError"
    assert "오류 ValueError" in w.md() and "오류 ValueError" in w.log() and FAIL not in w.md() + w.log()


def test_nan_diff_is_not_finite_in_oos(monkeypatch, tmp_path):
    w, real = World(monkeypatch, tmp_path), W3.table
    monkeypatch.setattr(W3, "table", lambda *a, **k: [{**r, "diff": NAN} for r in real(*a, **k)])
    w.assert_result(3, FAIL, False)
    assert w.cell()["errors"] == {"": "NotFinite", "etf": "NotFinite"} and set(w.ledger().values()) == {"NotFinite"}


def test_plate_without_table_counts_as_error(monkeypatch, tmp_path):
    """장부·점수 자료를 만들지 못해 재지 않은 판(WAIT)은 성공도 구간 0개도 아닌 오류다."""
    w, real = World(monkeypatch, tmp_path), TR._etf_score_data
    monkeypatch.setattr(TR, "_etf_score_data", lambda *a: None)
    w.assert_result(3, FAIL, False)
    assert w.cell()["errors"] == {"": None, "etf": TR.WAIT} and w.cell()["windows"]["etf"] == {"n": 0, "expected": None} and set(w.cell()["cache_keys"]) == {""}
    monkeypatch.setattr(TR, "_etf_score_data", real)
    rets, fx, div = TRN.oos_frame()                                                             # 시작 해가 없으면 잠그기 전 빈 날 점검도 하지 않아 실제로 여기까지 온다
    w = World(monkeypatch, tmp_path, (rets.assign(**{ETF: np.nan}), fx, div), first_year=2023)
    w.assert_result(3, LOSS, False)
    assert w.cell()["errors"]["etf"] == TR.WAIT


def test_rerun_after_fix_replaces_result(monkeypatch, tmp_path):
    w = World(monkeypatch, tmp_path)
    w.fail = {"etf": ValueError}
    assert w.go() == 3 and w.js()["status"] == FAIL
    monkeypatch.setenv("TK_RERUN", "가짜 이유")
    w.fail = {}
    assert w.go() == 0 and w.js()["status"] == PASS and w.js()["pass"] is True and w.cell()["errors"] == {"": None, "etf": None} and HINT not in w.md() + w.log()
    w.fail = {"": KeyError}                                                                     # 통과 뒤 다시 재서 오류: 앞 값이 남지 않는다
    assert w.go() == 3 and w.js()["status"] == FAIL and w.js()["pass"] is False and w.cell()["us_bowl"] is None and w.cell()["errors"] == {"": "KeyError", "etf": None}


# ---------------------------------------------------------------- 구간 부족

def test_partial_windows_is_measurement_failure(monkeypatch, tmp_path, two_starts, judged):
    cut_windows(monkeypatch, 1)
    w = World(monkeypatch, tmp_path, two_starts, first_year=2021)
    w.assert_result(3, FAIL, False)
    c = w.cell()
    assert judged == [True] and c["pass"] is False and c["status"] == FAIL                      # 판정 함수는 그대로 True — 판의 pass만 막는다
    assert c["errors"] == {"": None, "etf": None} and c["windows"] == {t: {"n": 1, "expected": 2} for t in ("", "etf")}
    assert w.md().count("(구간 1/2)") == 2 and w.log().count("구간 1/2") == 2


def test_zero_of_expected_windows_is_measurement_failure(monkeypatch, tmp_path):
    cut_windows(monkeypatch, 0)
    w = World(monkeypatch, tmp_path)
    w.assert_result(3, FAIL, False)
    assert w.cell()["windows"][""] == {"n": 0, "expected": 1} and w.cell()["errors"] == {"": None, "etf": None}


def test_no_start_years_is_loss(monkeypatch, tmp_path):
    w = World(monkeypatch, tmp_path, first_year=2023)
    w.assert_result(0, LOSS, False)
    assert w.cell()["windows"] == {t: {"n": 0, "expected": 0} for t in ("", "etf")}


@pytest.mark.parametrize("short", ["M", "Q"])
def test_two_cells_are_judged_separately(monkeypatch, tmp_path, two_starts, judged, short):
    real = W3.table

    def table(rets, fx, div, years, decide, n_e, n_s, rebal, *a, **k):
        return real(rets, fx, div, years[:-1] if rebal == short else years, decide, n_e, n_s, rebal, *a, **k)
    monkeypatch.setattr(W3, "table", table)
    w = World(monkeypatch, tmp_path, two_starts, first_year=2021, cells=("M_rule", "Q_rule"))
    w.assert_result(3, PASS, True)
    cells = {n.split("_")[-2]: c for n, c in w.js()["cells"].items()}
    good = cells["Q" if short == "M" else "M"]
    assert judged == [True, True]
    assert good["pass"] is True and good["status"] == PASS and good["windows"][""] == {"n": 2, "expected": 2}
    assert cells[short]["pass"] is False and cells[short]["status"] == FAIL and cells[short]["windows"][""] == {"n": 1, "expected": 2}
    monkeypatch.setattr(W3, "table", real)
    w = World(monkeypatch, tmp_path, two_starts, first_year=2021, cells=("M_rule", "Q_rule"))
    w.assert_result(0, PASS, True)                                                              # 두 판 모두 통과
    assert all(c["pass"] is True and c["status"] == PASS for c in w.js()["cells"].values())


def test_mixed_cells_failure_beats_loss(monkeypatch, tmp_path):
    """통과한 판이 없고 측정 실패와 탈락이 섞이면 전체는 측정 실패."""
    real = W3.table
    monkeypatch.setattr(W3, "table", lambda *a, **k: [{**r, "diff": -0.01} for r in real(*a, **k)] if a[7] == "M" else 1 / 0)
    w = World(monkeypatch, tmp_path, cells=("M_rule", "Q_rule"))
    w.assert_result(3, FAIL, False)
    assert [w.cell(0)["status"], w.cell(1)["status"]] == [LOSS, FAIL]


# ---------------------------------------------------------------- 모델 해·기대 구간 수

ML = "TK_ML_1"


def ml_world(monkeypatch, out, frame, **kw):
    def score(d, data, knobs, model):
        assert model == {"v": 1}
        return TRN.score_bowl(d, data, knobs, model)
    k = dict(track="ml", train=("y5",), fit=lambda td, kn, ctx: {"v": 1}, score=score, first_year=2021)
    k.update(kw)
    return World(monkeypatch, out, frame, sid=ML, cells=("M_y5",), **k)


def bm_kw():
    """BE/ME 같은 추가 표: ETF 판은 6개월 늦춰 쓰므로 특성 시작일이 늦어지고 첫 예측 해도 2020 → 2021로 늦어진다."""
    idx = pd.date_range("2014-11-01", "2024-12-01", freq="MS")
    bm = pd.DataFrame({"x": np.arange(len(idx), dtype=float)}, index=idx)
    return dict(etf_lag_extra=("bm",), extra_load=lambda c, s: ({"bm": bm}, []), feature_start=lambda sd: sd["bm"].index[0])


@pytest.fixture
def long_frame():
    rets, fx, div = TRG.us_frame("2014-11-03", "2024-12-31")
    return rets.assign(**{c: rets[c] + 0.002 for c in (BOWL, ETF)}), fx, div                    # 그릇이 분명히 이기는 시세


def test_expected_uses_each_tags_own_model_years(monkeypatch, tmp_path, long_frame):
    w = ml_world(monkeypatch, tmp_path, long_frame, **bm_kw())
    w.assert_result(0, PASS, True)                                                              # 모델이 없는 해는 부족으로 세지 않는다
    c = w.cell()
    assert c["windows"] == {"": {"n": 2, "expected": 2}, "etf": {"n": 1, "expected": 1}} and c["status"] == PASS
    assert c["model_years"] == [2020, 2021, 2022, 2023, 2024]                                   # 그릇 판 기준


def test_table_and_expected_share_usable_years(monkeypatch, tmp_path, long_frame):
    calls, tables = [], []
    usable, table = TR.usable_years, W3.table

    def spy(years, have):
        calls.append(usable(years, have))
        return calls[-1]

    def spy_table(rets, fx, div, years, *a, **k):
        tables.append(list(years))
        return table(rets, fx, div, years, *a, **k)
    monkeypatch.setattr(TR, "usable_years", spy)
    monkeypatch.setattr(W3, "table", spy_table)
    w = ml_world(monkeypatch, tmp_path, long_frame, **bm_kw())
    assert w.go() == 0
    assert tables == [[2021, 2022], [2022]] and calls == [[2021, 2022], [2021, 2022], [2022], [2022]]      # 판마다 구간표 한 번 + 기대 구간 한 번
    assert [w.cell()["windows"][t]["expected"] for t in ("", "etf")] == [len(y) for y in tables]


def test_no_training_years_is_loss_not_failure(monkeypatch, tmp_path, two_starts):
    w = ml_world(monkeypatch, tmp_path, two_starts)                                             # 자료 4년 < 학습 5년
    w.assert_result(0, LOSS, False)
    assert w.cell()["windows"] == {t: {"n": 0, "expected": 0} for t in ("", "etf")} and w.cell()["model_years"] == [] and w.cell()["errors"] == {"": None, "etf": None}


@pytest.mark.parametrize("bad", [2, 3], ids=["그릇 판", "ETF 판"])
def test_expected_error_is_error_not_short(monkeypatch, tmp_path, long_frame, bad):
    """구간표는 정상인데 기대 구간 수를 세다 난 예외. bad = 예외를 낼 _expected 호출 번호의 판."""
    real, inside, n = TR._expected, [False], [1]
    kw = bm_kw()
    start = kw["feature_start"]

    def feature_start(sd):
        if inside[0] and n[0] == bad:
            raise LookupError(f"원문 {SECRET}")
        return start(sd)

    def expected(*a, **k):
        n[0] += 1
        inside[0] = True
        try:
            return real(*a, **k)
        finally:
            inside[0] = False
    monkeypatch.setattr(TR, "_expected", expected)
    w = ml_world(monkeypatch, tmp_path, long_frame, **{**kw, "feature_start": feature_start})
    w.assert_result(3, FAIL, False)
    tag, other, nw = ("", "etf", 2) if bad == 2 else ("etf", "", 1)
    c = w.cell()
    assert c["errors"] == {tag: "LookupError", other: None} and c["windows"][tag] == {"n": nw, "expected": None}
    assert sorted(w.ledger().values(), key=str) == ["LookupError", None]                        # 장부와 oos.json의 오류가 같다


def test_feature_start_error_is_contained(monkeypatch, tmp_path, long_frame, capsys):
    def boom(sd):
        raise LookupError(f"원문 {SECRET}")
    w = ml_world(monkeypatch, tmp_path, long_frame, feature_start=boom)
    w.assert_result(3, FAIL, False)
    c = w.cell()
    assert c["status"] == FAIL and c["errors"][""] == "LookupError" and c["model_years"] == []
    assert w.ledger() == {"US_BOWL_M_y5": "LookupError", "US_ETF_M_y5": "LookupError"}
    got = capsys.readouterr()
    assert SECRET not in got.out + got.err


def test_model_years_error_fills_only_empty_bowl_error(monkeypatch, tmp_path):
    def years_fail(*a, **k):
        raise LookupError(f"원문 {SECRET}")
    monkeypatch.setattr(TR, "_model_years", years_fail)
    w = World(monkeypatch, tmp_path)
    w.assert_result(3, FAIL, False)
    assert w.cell()["errors"] == {"": "LookupError", "etf": None} and w.cell()["model_years"] == [] and w.cell()["us_bowl"] > 0
    assert w.ledger() == {"US_BOWL_M_rule": "LookupError", "US_ETF_M_rule": None}
    w = World(monkeypatch, tmp_path)
    w.fail = {"": ValueError}
    w.assert_result(3, FAIL, False)
    assert w.cell()["errors"] == {"": "ValueError", "etf": None}                                # 점수 오류가 먼저


# ---------------------------------------------------------------- ETC_5

def etc_store(years, cell=("M", "y5"), tags=("", "etf")):
    store = TDL.MultiStore()
    TDL._oos_ingredients(store, cell, {t: f"k{t}" for t in tags}, years, lambda t: True)
    return store


def test_etc5_expected_uses_ingredient_years(monkeypatch, tmp_path, two_starts):
    seen, bound, bind = set(), [], ETC.bind

    def spy_bind(store, stage, tag, cell):
        bound.append((stage, tag))
        return bind(store, stage, tag, cell)
    monkeypatch.setattr(ETC, "bind", spy_bind)

    def score(d, data, knobs, model):
        seen.add((tag_of(data), ETC._SRC["tag"]))
        return TRN.score_bowl(d, data, knobs, model)
    score.__wrapped__ = ETC.score                                                               # 틀이 ETC_5로 알아보게만 한다(점수는 가짜)
    store = etc_store(range(2020, 2025))
    store.puts["lab/track/TK_DL_4/oos.json"]["cells"]["TK_DL_4_M_y5"]["model_years"] = [2021, 2022, 2023, 2024]     # 한 재료가 2020 예측이 없음 → 2021 시작은 빠짐
    w = World(monkeypatch, tmp_path, two_starts, sid="TK_ETC_5", cells=("M_y5",), score=score, store=store, track="etc", train=("y5",), first_year=2021)
    w.assert_result(0, PASS, True)
    assert w.cell()["model_years"] == [] and w.cell()["windows"] == {t: {"n": 1, "expected": 1} for t in ("", "etf")}
    assert seen == {("", ""), ("etf", "etf")}                                                   # 점수를 낼 때 묶인 재료가 그 판의 것
    assert bound == [("oos_us", "")] * 2 + [("oos_us", "etf")] * 2                              # 판마다 구간표 한 번 + 기대 구간 한 번


def test_cell_info_requires_error_free_tag():
    cell, years = ("M", "y5"), (2021, 2022)
    store = etc_store(years)
    for tid in ETC.INGREDIENTS:
        c = store.puts[f"lab/track/{tid}/oos.json"]["cells"][f"{tid}_M_y5"]
        for tag in ("", "etf"):
            assert ETC.cell_info(store, tid, cell, "oos_us", tag) == (f"k{tag}", frozenset(years))
        c["errors"] = {"": None, "etf": "ValueError"}                                           # 다른 꼬리표의 오류는 막지 않는다
        assert ETC.cell_info(store, tid, cell, "oos_us", "") == ("k", frozenset(years))
        for bad in ({"": None, "etf": "ValueError"}, {"": None}, {}, None, "missing"):
            c["errors"] = bad
            if bad == "missing":
                del c["errors"]
            with pytest.raises(ETC.IngredientWait):
                ETC.cell_info(store, tid, cell, "oos_us", "etf")


# ---------------------------------------------------------------- 문서

def test_docs_describe_oos_status():
    lines = (ROOT / "docs" / "LAB.md").read_text(encoding="utf-8").splitlines()
    new = [x for x in lines if x.lstrip().startswith("- (25)")]
    old = [x for x in lines if x.lstrip().startswith("- (22)")]
    assert len(new) == 1 and len(old) == 1
    assert len(new[0]) - len(new[0].lstrip()) == len(old[0]) - len(old[0].lstrip()) == 3
    assert "oos_status" in new[0] and "usable_years" in new[0] and "종료 코드 3" in new[0]
    text = (ROOT / "docs" / "LAB_RUN.md").read_text(encoding="utf-8")
    assert "확인이 측정 실패로 끝났을 때" in text and "종료 코드 3이어도 탈락이면 다시 재지 않는다" in text
