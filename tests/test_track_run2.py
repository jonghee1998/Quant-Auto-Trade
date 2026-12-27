"""새 기준 공통 틀 넓히기 ②(G~K): ETF 판 점수 자료·보고만 항목·'@' 판 하나 실행·예측 저장·관문 TK_GATES.
합성 값·가짜 저장소·가짜 연결·가짜 시간만 — 인터넷·DB 없음."""
import math
import re
import sys

import numpy as np
import pandas as pd
import pytest

from quant.lab.track import cache as CA
from quant.lab.track import gates as G
from quant.lab.track import report as RP
from quant.lab.track import run as TR
from quant.lab.track import spec as SP
from tests import test_track_run as TRN

FakeConn = TRN.FakeConn
BOWL, ETF = TRN.BOWL, TRN.ETF


class Store2(TRN.FakeStore):
    """저장한 json·표를 다시 읽을 수 있는 가짜 저장소."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.frames, self.boom_frames = {}, False

    def get_json(self, key, default=None):
        if self.raise_get:
            raise RuntimeError("읽기 실패(가짜)")
        if key in self.puts:
            return self.puts[key]
        return super().get_json(key, default)

    def get_frame(self, key):
        if self.boom_frames:
            raise RuntimeError("읽기 실패(가짜)")
        return self.frames.get(key)

    def put_frame(self, key, df):
        self.frames[key] = df.copy()


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.delenv("TK_RERUN", raising=False)
    monkeypatch.setattr(SP, "REGISTRY", {})


def run(conn, store, ids, stage, tmp_path, sha="t"):
    return TR.run(conn, store, ids, stage, sha, tmp_path, lambda s: None)


def strong_frame():
    return TRN.synth("1996-12-01", "1999-12-31", bowl_drift=0.003)


# ---------------------------------------------------------------- ① ETF 판 점수 자료

def listing_frame(first="2022-03-01"):
    rets, fx, div = TRN.oos_frame()
    rets = rets.copy()
    rets.loc[rets.index < first, [ETF]] = np.nan
    return rets, fx, div


def test_etf_score_data_splices_listing_and_book_stays_nan():
    spec = TRN.oos_spec()
    rets, fx, div = listing_frame()
    sd = TR._etf_score_data(spec, rets, {"rets": rets, "fx": fx, "div": div})
    book, cols = TR._etf_rets(spec, rets)
    first = rets[ETF].first_valid_index()
    pre, post = rets.index < first, rets.index >= first
    assert (sd["rets"].loc[pre, BOWL] == rets.loc[pre, BOWL]).all()               # 상장 전: 같은 그릇 수익
    assert (sd["rets"].loc[post, BOWL] == rets.loc[post, ETF]).all()              # 상장 뒤: ETF 수익
    assert (sd["rets"]["SPX"] == rets["SPY"]).all()                                  # SPY는 처음부터 있으니 SPX 열은 SPY 수익
    assert (sd["rets"].loc[pre, "SPX"] != rets.loc[pre, "SPX"]).any()
    assert sd["rets"][[BOWL, "SPX"]].notna().all().all()
    assert book.loc[pre, BOWL].isna().all() and (book.loc[post, BOWL] == rets.loc[post, ETF]).all()   # 장부는 ETF 수익만(상장 전 NaN)
    assert cols == {BOWL}


def test_etf_score_data_none_when_etf_column_missing_or_empty():
    spec = TRN.oos_spec()
    rets, fx, div = listing_frame()
    assert TR._etf_score_data(spec, rets.drop(columns=[ETF]), {"rets": rets}) is None
    assert TR._etf_score_data(spec, rets.assign(**{ETF: np.nan}), {"rets": rets}) is None


def test_etf_plate_used_in_oos_run(monkeypatch, tmp_path):
    seen = {"bowl": [], "etf": []}
    rets, fx, div = listing_frame("2022-03-01")
    probe = pd.Timestamp("2024-06-03")
    pre_probe = pd.Timestamp("2021-12-01")

    def score(d, data, knobs, model):
        r = data["rets"]
        if r.loc[probe, BOWL] == rets.loc[probe, ETF]:
            seen["etf"].append(float(r.loc[pre_probe, BOWL]))
        else:
            seen["bowl"].append(1)
        return TRN.score_bowl(d, data, knobs, model)
    TRN.register(monkeypatch, TRN.oos_spec(score=score))
    TRN.patch_load(monkeypatch, (rets, fx, div))
    assert run(FakeConn(), TRN.FakeStore(disc=TRN.prom_json()), ["TK_RULE_1"], "oos", tmp_path) == 0
    assert seen["etf"] and seen["bowl"]
    assert all(v == pytest.approx(float(rets.loc[pre_probe, BOWL])) for v in seen["etf"])     # ETF 판 점수 자료의 상장 전은 그릇 수익


# ---------------------------------------------------------------- ② ETF 판 BE/ME는 6개월 늦춤

def test_etf_plate_lags_be_me_six_months(monkeypatch, tmp_path):
    rets, fx, div = listing_frame("2022-01-03")
    bm_idx = pd.to_datetime(["2020-07-01", "2021-01-01", "2021-07-01"])
    bm = pd.DataFrame({"x": [1.0, 2.0, 3.0]}, index=bm_idx)
    spec = TRN.oos_spec()
    sd = TR._etf_score_data(TRN.oos_spec(etf_lag_extra=("bm",)), rets, {"rets": rets, "bm": bm})
    assert list(sd["bm"].index) == [pd.Timestamp("2021-01-01"), pd.Timestamp("2021-07-01"), pd.Timestamp("2022-01-01")]
    assert list(sd["bm"]["x"]) == [1.0, 2.0, 3.0] and list(bm.index) == list(bm_idx)         # 원본은 그대로
    assert TR._etf_score_data(spec, rets, {"rets": rets, "bm": bm})["bm"].index.equals(bm_idx)    # 지정 없으면 그대로
    firsts = []

    def score(d, data, knobs, model):
        firsts.append(data["bm"].index[0])
        return TRN.score_bowl(d, data, knobs, model)
    TRN.register(monkeypatch, TRN.oos_spec(etf_lag_extra=("bm",), score=score, extra_load=lambda c, s: ({"bm": bm}, [])))
    TRN.patch_load(monkeypatch, (rets, fx, div))
    assert run(FakeConn(), TRN.FakeStore(disc=TRN.prom_json()), ["TK_RULE_1"], "oos", tmp_path) == 0
    assert {pd.Timestamp("2020-07-01"), pd.Timestamp("2021-01-01")} <= set(firsts)           # 그릇 판은 그대로, ETF 판은 6개월 뒤


# ---------------------------------------------------------------- ③ 보고만 항목

def test_report_only_items_in_json_ledger_lines_unchanged(monkeypatch, tmp_path):
    TRN.register(monkeypatch, TRN.mk("TK_RULE_1", score=TRN.score_bowl, drop_col=BOWL, equal_hold=(BOWL,), pair_with=("TK_RULE_2",), badges=("이미 본 구간",)))
    TRN.register(monkeypatch, TRN.mk("TK_RULE_2"))
    TRN.patch_load(monkeypatch, strong_frame())
    conn, store = FakeConn(), Store2()
    assert run(conn, store, ["TK_RULE_2"], "disc", tmp_path) == 0                                # 상대를 실제로 먼저 돌려 disc.json을 만든다
    conn = FakeConn()
    assert run(conn, store, ["TK_RULE_1"], "disc", tmp_path) == 0
    assert len(conn.results()) == 14 and conn.locks() == []                                     # 판 + 이웃만(보고만은 줄로 세지 않음)
    assert {r["strategy"] for r in conn.results()} == {n for n in (r["strategy"] for r in conn.results())}
    js = store.puts["lab/track/TK_RULE_1/disc.json"]
    ro = js["cells"]["TK_RULE_1_M_rule"]["report_only"]
    assert {"nw_t", "no_drop_mean", "vs_equal_hold", "pairs", "badges"} <= set(ro)
    other = store.puts["lab/track/TK_RULE_2/disc.json"]["cells"]["TK_RULE_2_M_rule"]["windows"]
    mine = js["cells"]["TK_RULE_1_M_rule"]["windows"]
    ys = sorted(set(mine) & set(other))
    assert ro["vs_equal_hold"]["n"] >= 1 and ro["pairs"]["TK_RULE_2"] is not None and "이미 본 구간" in ro["badges"]
    assert ro["pairs"]["TK_RULE_2"]["n"] == len(ys) > 0
    assert ro["pairs"]["TK_RULE_2"]["mean"] == pytest.approx(sum(mine[y] - other[y] for y in ys) / len(ys))      # 손 계산 값
    assert js["n_trials"] == 14 + js["prior_trials"]
    json_text = (tmp_path / "track-TK_RULE_1-disc.json").read_text(encoding="utf-8")
    assert "NaN" not in json_text


def test_pair_compare_and_badges():
    a, b = {1997: 0.02, 1998: 0.01, 1999: 0.03}, {1997: 0.01, 1998: 0.02}
    p = RP.paired(a, b)
    assert p["n"] == 2 and p["mean"] == pytest.approx(0.0)                                       # 같은 시작 해끼리만
    assert RP.paired(a, {}) is None and RP.paired(a, None) is None
    ex = {"no_drop_mean": -0.01, "pairs": {"x": {"mean": 0.02}}}
    assert "그릇 덕" in RP.badges(("짧은 탐색",), ex) and "짧은 탐색" in RP.badges(("짧은 탐색",), ex)
    assert "덧붙임 효과 없음" in RP.badges((), {"pairs": {"x": {"mean": -0.001}}})
    assert RP.badges((), {"no_drop_mean": None, "pairs": {"x": None}}) == []                     # 모르면 딱지 없음
    assert "그릇 덕" in RP.badges((), {"vs_equal_hold": {"mean": 0.0}})                          # 정확히 0은 ≤ 0
    tab = [{"year": 2000, "diff": 0.1}, {"year": 2010, "diff": 0.3}, {"year": 2015, "diff": 0.5}]
    assert RP.common_window_mean(tab, {"A": pd.Timestamp("2005-01-01")}) == pytest.approx(0.4)
    assert RP.common_window_mean(tab, {"A": None}) is None


def _windows(store, tid, cell):
    return store.puts[f"lab/track/{tid}/disc.json"]["cells"][cell]["windows"]


def test_pair_lookup_uses_counterpart_cell_name(monkeypatch, tmp_path):
    """RULE_3 − RULE_1: 상대 disc.json의 판 이름은 상대 id로 만든 것 — 손으로 바꾼 값으로 평균을 확인."""
    TRN.register(monkeypatch, TRN.mk("TK_RULE_1", score=TRN.score_bowl))
    TRN.register(monkeypatch, TRN.mk("TK_RULE_3", score=TRN.score_bowl, pair_with=("TK_RULE_1",)))
    TRN.patch_load(monkeypatch, strong_frame())
    store = Store2()
    assert run(FakeConn(), store, ["TK_RULE_1"], "disc", tmp_path) == 0
    for c in ("TK_RULE_1_M_rule", "TK_RULE_1_Q_rule"):
        store.puts["lab/track/TK_RULE_1/disc.json"]["cells"][c]["windows"] = {y: 0.01 for y in _windows(store, "TK_RULE_1", c)}
    assert run(FakeConn(), store, ["TK_RULE_3"], "disc", tmp_path) == 0
    for rb in ("M", "Q"):
        ro = store.puts["lab/track/TK_RULE_3/disc.json"]["cells"][f"TK_RULE_3_{rb}_rule"]["report_only"]
        w = _windows(store, "TK_RULE_3", f"TK_RULE_3_{rb}_rule")
        assert ro["pairs"]["TK_RULE_1"]["n"] == len(w) > 0
        assert ro["pairs"]["TK_RULE_1"]["mean"] == pytest.approx(sum(w.values()) / len(w) - 0.01)


def test_pair_rule_ml_cell_mapping_and_best(monkeypatch, tmp_path):
    TRN.register(monkeypatch, TRN.mk("TK_RULE_1", score=TRN.score_bowl))
    TRN.register(monkeypatch, TRN.mk("TK_RULE_2", score=TRN.score_bowl))
    TRN.register(monkeypatch, TRN.mk("TK_ETC_1", "etc", train=("all", "y10", "y5"), score=TRN.score_bowl))
    TRN.register(monkeypatch, TRN.mk("TK_ETC_2", "etc", train=("all", "y10", "y5"), score=TRN.score_bowl,
                                     pair_with=("TK_RULE_1", "TK_RULE_2", "TK_ETC_1")))
    TRN.patch_load(monkeypatch, strong_frame())
    store = Store2()
    for tid in ("TK_RULE_1", "TK_RULE_2", "TK_ETC_1"):
        assert run(FakeConn(), store, [tid], "disc", tmp_path) == 0
    val = {"TK_RULE_1": 0.0, "TK_RULE_2": 0.5, "TK_ETC_1": 0.25}
    cells = {"TK_RULE_1": "TK_RULE_1_M_rule", "TK_RULE_2": "TK_RULE_2_M_rule", "TK_ETC_1": "TK_ETC_1_M_y10"}
    for tid in cells:
        cs = store.puts[f"lab/track/{tid}/disc.json"]["cells"]
        for k in cs:
            cs[k]["windows"] = {y: (val[tid] if k == cells[tid] else 9.0) for y in cs[k]["windows"]}      # 맞는 판만 손으로 정한 값, 나머지 판은 9.0
    assert run(FakeConn(), store, ["TK_ETC_2@M_y10"], "disc", tmp_path) == 0
    ro = store.puts["lab/track/TK_ETC_2/disc.json"]["cells"]["TK_ETC_2_M_y10"]["report_only"]
    w = _windows(store, "TK_ETC_2", "TK_ETC_2_M_y10")
    m = sum(w.values()) / len(w)
    assert ro["pairs"]["TK_RULE_1"]["mean"] == pytest.approx(m - 0.0)                  # 룰 상대: 같은 rebal의 'rule' 판
    assert ro["pairs"]["TK_RULE_2"]["mean"] == pytest.approx(m - 0.5)
    assert ro["pairs"]["TK_ETC_1"]["mean"] == pytest.approx(m - 0.25)                  # ML 상대: 같은 train(y10) 판(M_all의 9.0이 아님)
    assert ro["pairs"]["best"]["id"] == "TK_RULE_2" and ro["pairs"]["best"]["mean"] == pytest.approx(m - 0.5)
    assert ("덧붙임 효과 없음" in ro["badges"]) is (m - 0.5 <= 0)
    # 룰인 내가 ML 판을 짝으로 두면 맞는 판이 없다 → 모름(None)
    assert TR._pair_cell_name("TK_ETC_1", ("M", None)) is None and TR._pair_cell_name("TK_RULE_1", ("Q", "y5")) == "TK_RULE_1_Q_rule"


def test_pair_lookup_missing_counterpart_is_none(monkeypatch, tmp_path):
    TRN.register(monkeypatch, TRN.mk("TK_RULE_1", score=TRN.score_bowl, pair_with=("TK_RULE_2", "TK_RULE_9")))
    TRN.register(monkeypatch, TRN.mk("TK_RULE_2"))
    TRN.patch_load(monkeypatch, strong_frame())
    store = Store2()
    store.puts["lab/track/TK_RULE_2/disc.json"] = {"id": "TK_RULE_2", "cells": {"TK_RULE_1_M_rule": {"windows": {"1997": 0.5}}}}   # 자기 id로 만든 틀린 이름은 못 찾음
    assert run(FakeConn(), store, ["TK_RULE_1"], "disc", tmp_path) == 0
    ro = store.puts["lab/track/TK_RULE_1/disc.json"]["cells"]["TK_RULE_1_M_rule"]["report_only"]
    assert ro["pairs"] == {"TK_RULE_2": None, "TK_RULE_9": None} and "덧붙임 효과 없음" not in ro["badges"]
    class PairBoom(Store2):                                                                                          # 읽기 실패도 모름(상대의 disc.json만 못 읽음)
        def get_json(self, key, default=None):
            if key == "lab/track/TK_RULE_2/disc.json":
                raise RuntimeError("읽기 실패(가짜)")
            return super().get_json(key, default)
    store2 = PairBoom()
    assert run(FakeConn(), store2, ["TK_RULE_1"], "disc", tmp_path) == 0
    assert store2.puts["lab/track/TK_RULE_1/disc.json"]["cells"]["TK_RULE_1_M_rule"]["report_only"]["pairs"]["TK_RULE_2"] is None


# ---------------------------------------------------------------- ④ Newey-West t(시차 2)

def test_newey_west_t_lag2_hand_value():
    x = [1.0, 2.0, 3.0, 4.0, 5.0]       # 평균 3, γ0=2, γ1=0.8, γ2=−0.2 → 분산 = 2 + 2(2/3)(0.8) + 2(1/3)(−0.2) = 44/15
    assert RP.newey_west_t(x) == pytest.approx(3.0 * math.sqrt(5 / (44 / 15)), rel=1e-12)
    assert RP.newey_west_t(x, lag=0) == pytest.approx(3.0 / math.sqrt(2.0 / 5))
    assert RP.newey_west_t([1.0, 2.0, 3.0]) is None and RP.newey_west_t([]) is None and RP.newey_west_t(None) is None
    assert RP.newey_west_t([1.0, float("nan"), 3.0, 4.0]) is None and RP.newey_west_t([2.0] * 6) is None


# ---------------------------------------------------------------- ⑤ '@' 판 하나 실행

def etc_spec(**kw):
    return TRN.mk("TK_ETC_1", "etc", train=("all", "y10", "y5"), score=TRN.score_bowl, **kw)


CELLS6 = ["M_all", "M_y10", "M_y5", "Q_all", "Q_y10", "Q_y5"]


def test_at_cell_runs_only_that_cell_and_merges(monkeypatch, tmp_path):
    TRN.register(monkeypatch, etc_spec())
    TRN.patch_load(monkeypatch, strong_frame())
    conn, store = FakeConn(), Store2()
    assert run(conn, store, ["TK_ETC_1@M_all"], "disc", tmp_path) == 0
    assert len(conn.results()) == 7 and all(r["strategy"].startswith("TK_ETC_1_M_all") for r in conn.results())   # 기본 + 이웃 6
    js = store.puts["lab/track/TK_ETC_1/disc.json"]
    assert list(js["cells"]) == ["TK_ETC_1_M_all"] and js["complete"] is False and js["promising"] is False
    assert js["n_trials"] == 7 + js["prior_trials"]
    # 판이 다 모이기 전에는 확인 단계가 잠그지 않는다(유망 판이 있어도)
    assert TR._promising_cells(store, SP.REGISTRY["TK_ETC_1"]) == []
    TRN.register(monkeypatch, TRN.oos_spec(**{"id_": "TK_ETC_1"}) if False else etc_spec(first_year=2022, etf_map={BOWL: ETF}, etf_tickers=[ETF]))
    TRN.patch_load(monkeypatch, TRN.oos_frame())
    conn2 = FakeConn()
    assert run(conn2, store, ["TK_ETC_1"], "oos", tmp_path) == 0
    assert conn2.rows == [] and "lab/track/TK_ETC_1/oos.json" not in store.puts
    TRN.register(monkeypatch, etc_spec())
    TRN.patch_load(monkeypatch, strong_frame())
    # 나머지 판을 거꾸로(순서 B→A) + 같은 판 되풀이
    for c in reversed(CELLS6[1:]):
        assert run(conn, store, [f"TK_ETC_1@{c}"], "disc", tmp_path) == 0
    assert run(conn, store, ["TK_ETC_1@M_all"], "disc", tmp_path) == 0
    js = store.puts["lab/track/TK_ETC_1/disc.json"]
    assert sorted(js["cells"]) == sorted(f"TK_ETC_1_{c}" for c in CELLS6) and js["complete"] is True
    assert js["promising"] is bool(js["promising_cells"]) and js["promising"] is True
    assert len(conn.results()) == 7 * 7                                                         # 6판 + 되풀이 한 번 = 판마다 7줄
    assert len(TR._promising_cells(store, SP.REGISTRY["TK_ETC_1"])) == len(js["promising_cells"]) > 0


def test_oos_ignores_disc_json_marked_incomplete(monkeypatch, tmp_path):
    TRN.register(monkeypatch, TRN.oos_spec())
    TRN.patch_load(monkeypatch, TRN.oos_frame())
    for complete in (False, "no"):
        conn, store = FakeConn(), Store2(disc={**TRN.prom_json(), "complete": complete})
        assert run(conn, store, ["TK_RULE_1"], "oos", tmp_path) == 0
        assert conn.rows == [] and "lab/track/TK_RULE_1/oos.json" not in store.puts           # 판이 다 모이지 않은 disc.json은 잠그지 않음
    conn, store = FakeConn(), Store2(disc={**TRN.prom_json(), "complete": True})
    assert run(conn, store, ["TK_RULE_1"], "oos", tmp_path) == 0 and conn.locks()


def test_at_unknown_cell_returns_2(monkeypatch, tmp_path):
    TRN.register(monkeypatch, etc_spec())
    TRN.register(monkeypatch, TRN.mk("TK_RULE_1"))
    for ids in (["TK_ETC_1@M_zzz"], ["TK_ETC_1@"], ["TK_ETC_1@M"], ["TK_ETC_1@X_all"], ["TK_NOPE@M_all"], ["TK_RULE_1@M_all"], ["TK_ETC_1@M_rule"]):
        conn = FakeConn()
        assert run(conn, Store2(), ids, "disc", tmp_path) == 2 and conn.rows == []
    assert run(FakeConn(), Store2(), ["TK_GATES", "TK_RULE_1"], "disc", tmp_path) == 2


def test_at_disc_read_failure_does_not_run(monkeypatch, tmp_path):
    TRN.register(monkeypatch, etc_spec())
    TRN.patch_load(monkeypatch, strong_frame())
    conn, store = FakeConn(), Store2(raise_get=True)
    assert run(conn, store, ["TK_ETC_1@M_all"], "disc", tmp_path) == 0
    assert conn.rows == [] and store.puts == {}


def test_bare_id_with_at_runs_all_cells(monkeypatch, tmp_path):
    TRN.register(monkeypatch, etc_spec())
    TRN.patch_load(monkeypatch, strong_frame())
    conn, store = FakeConn(), Store2()
    assert run(conn, store, ["TK_ETC_1@M_all", "TK_ETC_1"], "disc", tmp_path) == 0
    assert len(conn.results()) == 42 and store.puts["lab/track/TK_ETC_1/disc.json"]["complete"] is True


def test_at_merge_drops_stale_cells(monkeypatch, tmp_path):
    """코드(sha)·조절값·자료가 다른 옛 판은 '@' 합치기에서 버려진다 — 새 sha 딱지를 달고 complete·promising이 되면 안 됨."""
    conn = FakeConn()

    def go(store, ids, sha="a", spec=None, frame=None):
        TRN.register(monkeypatch, spec or etc_spec())
        TRN.patch_load(monkeypatch, frame or strong_frame())
        assert run(conn, store, ids, "disc", tmp_path, sha) == 0
        return store.puts["lab/track/TK_ETC_1/disc.json"]

    base_cells = [f"@{c}" for c in CELLS6]
    for label, kw in (("sha", {"sha": "b"}), ("조절값", {"spec": etc_spec(knobs={"a": (2, 1, 3), "b": (5, 4, 6), "c": (0.7, 0.4, 0.6)})}),
                      ("자료", {"frame": TRN.synth("1996-12-01", "1999-12-31", bowl_drift=0.003, seed=7)})):
        store = Store2()
        go(store, [f"TK_ETC_1{c}" for c in base_cells[:-1]])                                        # 5판을 옛 설정으로
        js = go(store, [f"TK_ETC_1{base_cells[-1]}"], **kw)                                       # 마지막 판을 새 설정으로
        assert list(js["cells"]) == [f"TK_ETC_1_{CELLS6[-1]}"], label                              # 옛 판은 이어 쓰지 않음
        assert js["complete"] is False and js["promising"] is False, label
        assert TR._promising_cells(store, SP.REGISTRY["TK_ETC_1"]) == [], label
    store = Store2()                                                                                  # ident 없는 옛 형식도 버림
    go(store, ["TK_ETC_1@M_all"])
    for c in store.puts["lab/track/TK_ETC_1/disc.json"]["cells"].values():
        c.pop("ident")
    js = go(store, ["TK_ETC_1@M_y10"])
    assert list(js["cells"]) == ["TK_ETC_1_M_y10"]
    js = go(store, ["TK_ETC_1@M_all"])                                                              # 같은 설정이면 이어 쓴다
    assert sorted(js["cells"]) == ["TK_ETC_1_M_all", "TK_ETC_1_M_y10"]


# ---------------------------------------------------------------- ⑥ 예측 저장

def ml_spec(fits, base_a=2, **kw):
    def fit(train_data, knobs, ctx):
        fits.append((ctx["rebal"], ctx["tr_e"]))
        return {"v": 0.0}

    def score(d, data, knobs, model):
        return {"SPX": 0.1, BOWL: 0.9 + model["v"] + knobs["a"] * 1e-3 + float(data["rets"][BOWL].loc[:d].tail(5).sum())}
    return TRN.mk("TK_ML_1", "ml", train=("all",), fit=fit, score=score, first_year=1997, knobs={"a": (base_a, 1, 3)}, **kw)


def ml_frame():
    return TRN.synth("1980-01-01", "1999-12-31", bowl_drift=0.003)


def test_cache_hit_skips_fit_and_key_change_refits(monkeypatch, tmp_path):
    fits = []
    TRN.register(monkeypatch, ml_spec(fits))
    TRN.patch_load(monkeypatch, ml_frame())
    conn, store = FakeConn(), Store2()
    assert run(conn, store, ["TK_ML_1"], "disc", tmp_path, "sha1") == 0
    n1 = len(fits)
    assert n1 > 0 and store.frames
    mean1 = store.puts["lab/track/TK_ML_1/disc.json"]["cells"]["TK_ML_1_M_all"]["mean"]
    assert run(conn, store, ["TK_ML_1"], "disc", tmp_path, "sha1") == 0                          # 같은 키: 다시 학습하지 않음
    assert len(fits) == n1
    assert store.puts["lab/track/TK_ML_1/disc.json"]["cells"]["TK_ML_1_M_all"]["mean"] == mean1  # 읽어 온 점수로 같은 결과
    assert run(conn, store, ["TK_ML_1"], "disc", tmp_path, "sha2") == 0                          # 코드 sha가 다름: 다시 학습
    assert len(fits) == 2 * n1
    TRN.register(monkeypatch, ml_spec(fits, base_a=5))                                           # 조절값이 다름: 안 섞이고 다시 학습
    assert run(conn, store, ["TK_ML_1"], "disc", tmp_path, "sha2") == 0
    assert len(fits) > 2 * n1


def test_cache_invalidated_by_data_change(monkeypatch, tmp_path):
    fits = []
    TRN.register(monkeypatch, ml_spec(fits))
    TRN.patch_load(monkeypatch, ml_frame())
    conn, store = FakeConn(), Store2()
    assert run(conn, store, ["TK_ML_1"], "disc", tmp_path, "sha1") == 0
    n1 = len(fits)
    TRN.patch_load(monkeypatch, TRN.synth("1980-01-01", "1999-12-31", bowl_drift=0.003, seed=9))   # 코드·조절값은 같고 자료만 고쳐짐
    assert run(conn, store, ["TK_ML_1"], "disc", tmp_path, "sha1") == 0
    assert len(fits) == 2 * n1


def test_cache_key_dirs_do_not_mix():
    a = CA.cell_dir("TK_ML_1", ("M", "all"), {"a": 2})
    assert a != CA.cell_dir("TK_ML_1", ("M", "all"), {"a": 3}) and a != CA.cell_dir("TK_ML_1", ("M", "y5"), {"a": 2})
    assert a != CA.cell_dir("TK_ML_1", ("M", "all"), {"a": 2}, "etf") and a.startswith("lab/track/cache/TK_ML_1/M_all-")


def test_cache_read_failure_refits(monkeypatch, tmp_path):
    fits = []
    TRN.register(monkeypatch, ml_spec(fits))
    TRN.patch_load(monkeypatch, ml_frame())
    conn, store = FakeConn(), Store2()
    assert run(conn, store, ["TK_ML_1"], "disc", tmp_path) == 0
    n1 = len(fits)
    store.boom_frames = True                                                                     # 앞엔 읽혔다가 이번엔 읽기 실패
    assert run(conn, store, ["TK_ML_1"], "disc", tmp_path) == 0
    assert len(fits) == 2 * n1


def test_cache_skipped_when_score_takes_held(monkeypatch, tmp_path):
    fits = []

    def fit(td, knobs, ctx):
        fits.append(1)
        return {}

    def score(d, data, knobs, model, held):
        return {"SPX": 0.1, BOWL: 0.9}
    TRN.register(monkeypatch, TRN.mk("TK_ML_5", "ml", train=("all",), fit=fit, score=score, first_year=1997))
    TRN.patch_load(monkeypatch, ml_frame())
    store = Store2()
    assert run(FakeConn(), store, ["TK_ML_5"], "disc", tmp_path) == 0 and store.frames == {}   # 경로에 따라 달라지는 점수는 저장하지 않음


# ---------------------------------------------------------------- ⑦ TK_GATES

def clean_score(d, data, knobs, model):
    return {"SPX": 0.0, BOWL: float(data["rets"][BOWL].loc[:d].tail(20).sum())}


def leaky_score(d, data, knobs, model):
    r = data["rets"][BOWL]
    return {"SPX": 0.0, BOWL: float(r.iloc[r.index.get_loc(d) + 1])}                              # 다음 날 수익을 미리 봄


def blind_score(d, data, knobs, model):
    return {"SPX": 0.0, BOWL: 0.5}                                                                # 자료를 안 봄 → 하루 당겨도 같음


def test_gates_shake_catches_future_and_passes_clean(monkeypatch, tmp_path):
    TRN.register(monkeypatch, TRN.mk("TK_RULE_1", score=clean_score, gated=True))
    TRN.register(monkeypatch, TRN.mk("TK_RULE_2", score=leaky_score, gated=True))
    TRN.register(monkeypatch, TRN.mk("TK_RULE_3", score=blind_score, gated=True))
    TRN.patch_load(monkeypatch, TRN.disc_frame())
    conn, store = FakeConn(), Store2()
    logs = []
    assert TR.run(conn, store, ["TK_GATES"], "disc", "t", tmp_path, logs.append) == 0
    t = store.puts["lab/track/gates.json"]["tests"]
    assert t["TK_RULE_1"]["pass"] is True and t["TK_RULE_1"]["shake"]["leaks"] == 0 and t["TK_RULE_1"]["shake"]["sensitive"] is True
    assert t["TK_RULE_2"]["pass"] is False and t["TK_RULE_2"]["shake"]["leaks"] > 0 and any("흔들기" in r for r in t["TK_RULE_2"]["reasons"])
    assert t["TK_RULE_3"]["pass"] is False and t["TK_RULE_3"]["shake"]["sensitive"] is False
    assert conn.rows == [] and conn.locks() == []                                                  # 시도 0, 장부 기록 없음
    assert (tmp_path / "track-gates.md").exists() and (tmp_path / "track-gates.json").exists()
    assert t["TK_RULE_1"]["rows_after_seal"] == 0 and t["TK_RULE_1"]["disc_windows"] == {"M_rule": 1, "Q_rule": 1}
    assert t["TK_RULE_1"]["feature_start"] is None


def test_failed_gate_blocks_disc_and_oos(monkeypatch, tmp_path):
    TRN.register(monkeypatch, TRN.mk("TK_RULE_1", score=leaky_score, gated=True))
    TRN.patch_load(monkeypatch, TRN.disc_frame())
    store = Store2()
    conn = FakeConn()
    assert run(conn, store, ["TK_RULE_1"], "disc", tmp_path) == 0                                  # gates.json 없음 → 돌지 않음
    assert conn.rows == [] and "lab/track/TK_RULE_1/disc.json" not in store.puts
    assert run(conn, store, ["TK_GATES"], "disc", tmp_path) == 0
    assert store.puts["lab/track/gates.json"]["tests"]["TK_RULE_1"]["pass"] is False
    assert run(conn, store, ["TK_RULE_1"], "disc", tmp_path) == 0 and conn.rows == []              # 실패한 테스트는 disc가 돌지 않음
    TRN.register(monkeypatch, TRN.oos_spec(gated=True))
    TRN.patch_load(monkeypatch, TRN.oos_frame())
    store.puts["lab/track/gates.json"]["tests"]["TK_RULE_1"]["pass"] = False
    store.disc = TRN.prom_json()
    assert run(conn, store, ["TK_RULE_1"], "oos", tmp_path) == 0
    assert conn.rows == [] and "lab/track/TK_RULE_1/oos.json" not in store.puts                    # oos도 잠그지 않음
    # 통과로 바뀌면(순서 관문 → disc) 돈다
    store.puts["lab/track/gates.json"]["tests"]["TK_RULE_1"]["pass"] = True
    assert run(conn, store, ["TK_RULE_1"], "oos", tmp_path) == 0 and conn.locks()
    # gates.json 읽기 실패·모양 틀림은 통과가 아니다
    for bad in ({"tests": {"TK_RULE_1": {"pass": "yes"}}}, {"tests": []}, "x"):
        store2, conn2 = Store2(disc=TRN.prom_json()), FakeConn()
        store2.puts["lab/track/gates.json"] = bad
        assert run(conn2, store2, ["TK_RULE_1"], "oos", tmp_path) == 0 and conn2.rows == []
    conn3 = FakeConn()
    assert run(conn3, Store2(raise_get=True), ["TK_RULE_1"], "disc", tmp_path) == 0 and conn3.rows == []


def test_gate_approval_bound_to_sha(monkeypatch, tmp_path):
    TRN.register(monkeypatch, TRN.mk("TK_RULE_1", score=clean_score, gated=True))
    TRN.patch_load(monkeypatch, TRN.disc_frame())
    store, conn = Store2(), FakeConn()
    assert run(conn, store, ["TK_GATES"], "disc", tmp_path, "shaA") == 0
    assert run(conn, store, ["TK_RULE_1"], "disc", tmp_path, "shaB") == 0                 # 다른 코드: 승인 무효
    assert conn.rows == [] and "lab/track/TK_RULE_1/disc.json" not in store.puts
    TRN.register(monkeypatch, TRN.oos_spec(gated=True))
    TRN.patch_load(monkeypatch, TRN.oos_frame())
    store.disc = TRN.prom_json()
    assert run(conn, store, ["TK_RULE_1"], "oos", tmp_path, "shaB") == 0 and conn.locks() == []   # 확인도 잠그지 않음
    for bad in (None, "", 7):                                                             # sha가 없거나 형식 오류 → 모름 → 돌지 않음
        store.puts["lab/track/gates.json"]["sha"] = bad
        assert run(conn, store, ["TK_RULE_1"], "oos", tmp_path, "shaA") == 0 and conn.locks() == []
    store.puts["lab/track/gates.json"].pop("sha")
    assert run(conn, store, ["TK_RULE_1"], "oos", tmp_path, "") == 0 and conn.locks() == []   # 빈 sha끼리도 통과 아님
    store.puts["lab/track/gates.json"]["sha"] = "shaA"
    assert run(conn, store, ["TK_RULE_1"], "oos", tmp_path, "shaA") == 0 and conn.locks()    # 같은 코드: 돈다


def test_gated_clean_test_runs_after_gates(monkeypatch, tmp_path):
    TRN.register(monkeypatch, TRN.mk("TK_RULE_1", score=clean_score, gated=True))
    TRN.patch_load(monkeypatch, TRN.disc_frame())
    store, conn = Store2(), FakeConn()
    assert run(conn, store, ["TK_GATES"], "disc", tmp_path) == 0
    assert run(conn, store, ["TK_RULE_1"], "disc", tmp_path) == 0 and len(conn.results()) == 14


def test_gates_wait_when_data_missing_or_after_seal(monkeypatch, tmp_path):
    TRN.register(monkeypatch, TRN.mk("TK_RULE_1", score=clean_score, gated=True))
    TRN.patch_load(monkeypatch, TRN.disc_frame(), missing=["가짜자료"])
    store = Store2()
    assert run(FakeConn(), store, ["TK_GATES"], "disc", tmp_path) == 0
    t = store.puts["lab/track/gates.json"]["tests"]["TK_RULE_1"]
    assert t["pass"] is False and "자료 대기" in t["reasons"][0]
    rets, fx, div = TRN.synth("1996-12-01", "2025-08-29")
    TRN.patch_load(monkeypatch, (rets, fx, div))
    assert run(FakeConn(), store, ["TK_GATES"], "disc", tmp_path) == 0
    t = store.puts["lab/track/gates.json"]["tests"]["TK_RULE_1"]
    assert t["pass"] is False and t["rows_after_seal"] > 0


def test_gates_score_exception_is_failure(monkeypatch, tmp_path):
    def boom(d, data, knobs, model):
        raise RuntimeError("가짜")
    TRN.register(monkeypatch, TRN.mk("TK_RULE_1", score=boom, gated=True))
    TRN.patch_load(monkeypatch, TRN.disc_frame())
    store = Store2()
    assert run(FakeConn(), store, ["TK_GATES"], "disc", tmp_path) == 3
    assert store.puts["lab/track/gates.json"]["tests"]["TK_RULE_1"]["pass"] is False


# ---------------------------------------------------------------- ⑧ 시간 관문

class Clock:
    def __init__(self, step):
        self.t, self.step = 0.0, step

    def __call__(self):
        self.t += self.step
        return self.t


def test_time_gate_marks_over_150_min(monkeypatch, tmp_path):
    spec = ml_spec([])
    TRN.register(monkeypatch, spec)
    TRN.patch_load(monkeypatch, ml_frame())
    rets, fx, div = ml_frame()
    sd = {"rets": rets, "fx": fx, "div": div}
    base = G.time_check(spec, sd, Clock(60.0), limit=1e9)
    m = base["cells"]["M_all"]
    assert m and base["ok"] and base["total_min"] == pytest.approx(sum(base["cells"].values()), abs=0.02)
    assert G.time_check(spec, sd, Clock(60.0), limit=m)["ok"] is True                              # 정확히 한도는 통과
    over = G.time_check(spec, sd, Clock(60.0), limit=m - 0.01)
    assert over["ok"] is False and "M_all" in over["blocked"]
    # 가짜 시간으로 TK_GATES 전체: 한 번 학습이 10분이면 판 하나가 150분을 넘음
    for step, expect in ((1.0, True), (1200.0, False)):
        store = Store2()
        assert G.run(FakeConn(), store, "t", tmp_path, lambda s: None, clock=Clock(step)) == 0
        t = store.puts["lab/track/gates.json"]["tests"]["TK_ML_1"]
        assert t["time"]["ok"] is expect and (t["pass"] is expect)
        if not expect:
            assert any("실행 불가" in r for r in t["reasons"]) and t["time"]["blocked"]
    spec2 = TRN.mk("TK_RULE_1")
    assert G.time_check(spec2, sd, Clock(1e6))["ok"] is True                                       # 룰은 학습이 없어 0분


def test_time_gate_counts_report_only_runs(monkeypatch, tmp_path):
    """보고만 'HITEC 뺀 판'도 해마다 다시 학습하므로 시간 어림에 한 번 더 들어간다(조절값 1개: 3회 → 4회)."""
    rets, fx, div = ml_frame()
    sd = {"rets": rets, "fx": fx, "div": div}
    plain = ml_spec([])
    dropped = ml_spec([], drop_col=BOWL)
    a = G.time_check(plain, sd, Clock(60.0), limit=1e9)["cells"]["M_all"]
    b = G.time_check(dropped, sd, Clock(60.0), limit=1e9)["cells"]["M_all"]
    assert b == pytest.approx(a * 4 / 3, abs=0.02)
    assert G.time_check(dropped, sd, Clock(60.0), limit=a + 0.01)["ok"] is False and G.time_check(plain, sd, Clock(60.0), limit=a + 0.01)["ok"] is True


# ---------------------------------------------------------------- 연결

def test_kr_run_passes_at_and_gates_ids(monkeypatch, tmp_path):
    import psycopg
    import quant.kr.run as KR
    got = {}
    monkeypatch.setattr(KR, "configured", lambda: True)
    monkeypatch.setattr(KR, "R2", lambda: "store")
    monkeypatch.setattr(psycopg, "connect", lambda url: "conn")
    monkeypatch.setattr(TR, "run", lambda conn, store, ids, stage, sha, out, log, code: got.update(a=ids, code=code) or 0)
    monkeypatch.setenv("DATABASE_URL", "postgres://fake")
    for ids in ("TK_DL_3@M_all,TK_RULE_1", "TK_GATES"):
        monkeypatch.setattr(sys, "argv", ["x", "--mode", "run", "--period", "dev", "--ids", ids, "--out", str(tmp_path)])
        assert KR.main() == 0 and got["a"] == ids.split(",")
        assert got.pop("code").startswith("src-")


def test_public_outputs_have_no_six_digit_code(monkeypatch, tmp_path):
    TRN.register(monkeypatch, TRN.mk("TK_RULE_1", score=clean_score, gated=True))
    TRN.patch_load(monkeypatch, TRN.disc_frame())
    store, logs = Store2(), []
    TR.run(FakeConn(), store, ["TK_GATES"], "disc", "t", tmp_path, logs.append)
    texts = [p.read_text(encoding="utf-8") for p in tmp_path.glob("track-*")] + logs
    assert texts and not any(re.search(r"(?<!\d)\d{6}(?!\d)", t) for t in texts)
