"""새 기준 트랙 1차(Fable 설계 #626) 딥러닝 5개·ETC_5 등록·점수·fit(Step 5/5). 합성 값·가짜 저장소·가짜 연결만 — 인터넷·DB 없음.
작게 돌린다: 바퀴 수를 줄이고(EPOCHS) 합성 자료(1930~1950)만 쓴다."""
import dataclasses
import importlib
import math

import numpy as np
import pandas as pd
import pytest
import torch

from quant.lab.track import cache as CA
from quant.lab.track import feats as FE
from quant.lab.track import run as TR
from quant.lab.track import scores_dl as SD
from quant.lab.track import scores_etc as SE
from quant.lab.track import scores_rule as SR
from quant.lab.track import spec as SP
from quant.lab.track import tests14 as T14
from tests import test_track_feats as TF
from tests import test_track_run as TRN

SPX = FE.SPX
SEEDS3 = SD.SEEDS
DATA, D = TF.DATA, TF.D
B6 = FE.B6_COLS
KN = {"TK_DL_1": {"hidden": 8, "weight_decay": 0.001}, "TK_DL_2": {"channels": 4, "kernel": 3}, "TK_DL_3": {"hidden": 4},
      "TK_DL_4": {"d_model": 8}, "TK_DL_5": {"hidden": 8}}


@pytest.fixture(autouse=True)
def _small(monkeypatch):
    monkeypatch.delenv("TK_RERUN", raising=False)
    monkeypatch.setattr(SP, "REGISTRY", {})
    monkeypatch.setattr(SD, "EPOCHS", 1)
    monkeypatch.setattr(SD, "SEEDS", SD.SEEDS[:1])                  # 시간 절약: 시드 1개(시드 3개 평균은 아래 한 테스트가 따로 확인)


def specs():
    return {s.id: s for s in T14.build_specs()}


CTX = {"rebal": "M", "h": 1, "train": "y5", "feature_start": None, "tr_s": DATA["rets"].index[0], "tr_e": pd.Timestamp("1946-11-30")}


def train_data(ctx=CTX):
    return {k: TR._cut_at(v, ctx["tr_e"]) for k, v in DATA.items()}


TD0 = train_data()                                       # 같은 표 객체를 다시 써서 특성 표(feats.panel_for)를 한 번만 만든다


def fit(sid, ctx=CTX, data=None):
    return specs()[sid].fit(TD0 if data is None else data, KN[sid], ctx)


# ---------------------------------------------------------------- ① 등록

def test_registry_has_14_with_line_counts(monkeypatch):
    monkeypatch.setattr(SP, "REGISTRY", {})
    importlib.reload(T14)
    assert len(SP.REGISTRY) == 14
    want = {"TK_RULE_1": 14, "TK_RULE_2": 10, "TK_RULE_3": 14, "TK_RULE_4": 10, "TK_ML_1": 18, "TK_ML_2": 30, "TK_ML_3": 30, "TK_ML_5": 18,
            "TK_DL_1": 30, "TK_DL_2": 30, "TK_DL_3": 18, "TK_DL_4": 18, "TK_DL_5": 18, "TK_ETC_5": 30}
    assert set(SP.REGISTRY) == set(want)
    for k, n in want.items():
        s = SP.REGISTRY[k]
        assert len(SP.variants(s)) * (1 + 2 * len(s.knobs)) == n, k
        assert s.universe == "bowl" and s.hypothesis.startswith("SPX 보유보다 탐색 3년 구간 평균 세후 연율이 높")
    assert sum(want.values()) == 288
    for k in ("TK_DL_1", "TK_DL_2", "TK_DL_3", "TK_DL_4", "TK_DL_5"):
        assert SP.REGISTRY[k].track == "dl" and SP.REGISTRY[k].gated
    assert SP.REGISTRY["TK_DL_1"].knobs == {"hidden": (32, 16, 64), "weight_decay": (0.001, 0.0001, 0.01)}
    assert SP.REGISTRY["TK_DL_2"].knobs == {"channels": (16, 8, 32), "kernel": (5, 3, 9)}
    assert SP.REGISTRY["TK_DL_4"].knobs == {"d_model": (16, 8, 32)} and SP.REGISTRY["TK_DL_5"].knobs == {"hidden": (32, 16, 64)}
    e = SP.REGISTRY["TK_ETC_5"]
    assert e.track == "etc" and e.knobs == {"w_rule": (1, 0.5, 2), "w_dl": (1, 0.5, 2)} and e.pair_with == ("TK_RULE_1", "TK_ML_2", "TK_DL_4")
    assert SEEDS3 == (20261222, 20261223, 20261224) and (SD.LR, SD.DROPOUT, SD.BATCH) == (0.001, 0.2, 256)


def test_dl_knob_validation():
    for fn, bad in ((SD.fit_mlp, {"hidden": 0, "weight_decay": 0.001}), (SD.fit_mlp, {"hidden": 2.5, "weight_decay": 0.001}),
                    (SD.fit_mlp, {"hidden": 8, "weight_decay": -1}), (SD.fit_cnn, {"channels": 4, "kernel": True}),
                    (SD.fit_transformer, {"d_model": 0})):
        with pytest.raises(ValueError):
            fn(train_data(), bad, CTX)
    with pytest.raises(ValueError):
        SD.TokenTransformer(7)                                       # 머리 2개로 나누어떨어지지 않음


# ---------------------------------------------------------------- ② 같은 시드 → 같은 예측

def test_same_seed_same_prediction_dl():
    for sid in KN:
        tok = sid in ("TK_DL_4", "TK_DL_5")
        sc = (lambda m: SD.score_tokens(D, DATA, KN[sid], m)) if tok else (lambda m: SD.score_flat(D, DATA, KN[sid], m))
        a = fit(sid)
        pa = sc(a)
        assert a is not None and len(a["nets"]) == 1 and all(math.isfinite(pa[c]) for c in B6), sid
        if sid in ("TK_DL_1", "TK_DL_3", "TK_DL_5"):                  # 같은 시드로 다시 학습하면 예측이 같다(대표 셋 — 시간 절약)
            assert sc(fit(sid)) == pa, sid
    # 시드 3개(20261222~4)를 평균: 시드 하나짜리와 예측이 다르고, 같은 시드 셋이면 같다
    seeds3 = (20261222, 20261223, 20261224)
    SD.SEEDS = seeds3
    m3 = fit("TK_DL_3")
    assert len(m3["nets"]) == 3 and SD.score_flat(D, DATA, {}, m3) == SD.score_flat(D, DATA, {}, fit("TK_DL_3"))
    SD.SEEDS = seeds3[:1]
    assert SD.score_flat(D, DATA, {}, m3) != SD.score_flat(D, DATA, {}, fit("TK_DL_3"))
    # 다른 조절값(은닉 수)이면 다른 예측
    other = SD.fit_mlp(train_data(), {"hidden": 16, "weight_decay": 0.001}, CTX)
    assert SD.score_flat(D, DATA, {}, other) != SD.score_flat(D, DATA, {}, fit("TK_DL_1"))


def test_dl_score_without_model_is_nan():
    sc = SD.score_flat(D, DATA, {}, None)
    assert sc[SPX] == 0.0 and all(np.isnan(sc[c]) for c in B6) and set(sc) == set(B6) | {SPX}
    tiny = {"rebal": "M", "h": 1, "train": "all", "feature_start": None, "tr_s": DATA["rets"].index[0], "tr_e": pd.Timestamp("1931-01-31")}
    assert SD.fit_mlp(train_data(tiny), KN["TK_DL_1"], tiny) is None and SD.fit_softmax(train_data(tiny), KN["TK_DL_5"], tiny) is None
    m = fit("TK_DL_1")
    early = DATA["rets"].index[100]                                   # 52주 창·특성이 생기기 전
    assert all(np.isnan(v) for c, v in SD.score_flat(early, DATA, {}, m).items() if c != SPX)
    m4 = fit("TK_DL_4")
    assert all(np.isnan(v) for c, v in SD.score_tokens(early, DATA, {}, m4).items() if c != SPX)


# ---------------------------------------------------------------- ③ 그릇 순서 무관

def test_dl4_dl5_scores_do_not_depend_on_bowl_order():
    rng = np.random.default_rng(4)
    for sid in ("TK_DL_4", "TK_DL_5"):
        m = fit(sid)
        base = SD.predict_tokens(m, DATA, D)
        assert set(base) == set(B6) | {SPX}
        for _ in range(3):
            order = [B6[i] for i in rng.permutation(len(B6))]
            got = SD.predict_tokens(m, DATA, D, order=order)
            for c in base:
                assert got[c] == pytest.approx(base[c], abs=1e-5), (sid, c)
        assert base != {c: 0.0 for c in base}
    w = SD.predict_tokens(fit("TK_DL_5"), DATA, D)
    assert sum(w.values()) == pytest.approx(1.0, abs=1e-5) and all(v > 0 for v in w.values())       # 비중 6개(SPX 포함) 합 1
    assert SD.predict_tokens(fit("TK_DL_4"), DATA, D)[SPX] == 0.0                                       # DL_4: SPX 0


# ---------------------------------------------------------------- ④ DL_5 손실

def test_dl5_loss_formula():
    w = torch.tensor([[0.5, 0.2, 0.3], [0.1, 0.1, 0.8]])
    y = torch.tensor([[0.04, -0.01, 0.0], [0.02, 0.03, 0.0]])             # 마지막 열 = SPX 초과수익(0)
    want = -float(np.mean([0.5 * 0.04 + 0.2 * -0.01 + 0.3 * 0.0 - 0.0, 0.1 * 0.02 + 0.1 * 0.03 + 0.8 * 0.0 - 0.0]))
    assert float(SD.dl5_loss(w, y)) == pytest.approx(want)
    raw = torch.tensor([[0.05, 0.00, 0.01]])                                # 그릇 수익 원값(SPX 0.01) — SPX 수익을 빼는 식
    wr = torch.tensor([[0.6, 0.1, 0.3]])
    assert float(SD.dl5_loss(wr, raw)) == pytest.approx(-((0.6 * 0.05 + 0.1 * 0.0 + 0.3 * 0.01) - 0.01))
    assert float(SD.dl5_loss(torch.tensor([[0.0, 0.0, 1.0]]), raw)) == pytest.approx(0.0)     # SPX만 들면 손실 0(초과수익 0)


# ---------------------------------------------------------------- ⑤ ETC_5

class FrameStore:
    def __init__(self):
        self.f = {}

    def put_frame(self, key, df):
        self.f[key] = df

    def get_frame(self, key):
        return self.f.get(key)


ML_SC = {B6[0]: 0.03, B6[1]: 0.01, B6[2]: -0.02, B6[3]: 0.0, B6[4]: 0.02, SPX: 0.0}
DL_SC = {B6[0]: -0.01, B6[1]: 0.02, B6[2]: 0.05, B6[3]: 0.01, B6[4]: 0.0, SPX: 0.0}


def _pct(s):
    return pd.Series(s).rank(pct=True)


class MultiStore(FrameStore):
    """json·frame 둘 다 되는 가짜 저장소(R2 대신)."""

    def __init__(self, raise_json=False):
        super().__init__()
        self.puts, self.raise_json = {}, raise_json

    def get_json(self, key, default=None):
        if self.raise_json:
            raise RuntimeError("읽기 실패(가짜)")
        return self.puts.get(key, default)

    def put_json(self, key, obj):
        self.puts[key] = obj


def _ingredient_json(store, cell=("M", "y5"), key="shaX|dataX", years=(1990, 1995)):
    """재료 disc.json 한 칸(재료가 자기 지문으로 적어 둔 키·예측 해)."""
    from quant.lab.track import verdict as V
    for tid, kn in SE.INGREDIENTS.items():
        store.puts[f"lab/track/{tid}/disc.json"] = {"id": tid, "cells": {V.cell_name(tid, *cell): {
            "ident": {"sha": key.split("|")[0], "data": key.split("|")[1]}, "error": None, "model_years": list(years)}}}


def test_etc5_is_weighted_sum_of_three_percentiles():
    store, cell, key = MultiStore(), ("M", "y5"), "shaX|dataX"
    assert CA.write_year(store, "TK_ML_2", cell, SE.ML2_KNOBS, key, D.year, {D: ML_SC})
    assert CA.write_year(store, "TK_DL_4", cell, SE.DL4_KNOBS, key, D.year, {D: DL_SC})
    _ingredient_json(store, cell, key)
    SE.bind(store, "disc", "", cell)
    rule = SR.rule1(D, DATA, SE.RULE_KNOBS, None)
    for knobs in ({"w_rule": 1, "w_dl": 1}, {"w_rule": 0.5, "w_dl": 2}, {"w_rule": 2, "w_dl": 0.5}):
        got = SE.score(D, DATA, knobs, None)
        want = (knobs["w_rule"] * _pct(rule) + _pct(ML_SC) + knobs["w_dl"] * _pct(DL_SC)) / (knobs["w_rule"] + 1 + knobs["w_dl"])
        assert set(got) == set(B6) | {SPX}
        for c in got:
            assert got[c] == pytest.approx(float(want[c])), (knobs, c)
    assert SE.score(D, DATA, {"w_rule": 2, "w_dl": 0.5}, None) != SE.score(D, DATA, {"w_rule": 0.5, "w_dl": 2}, None)
    with pytest.raises(ValueError):
        SE.score(D, DATA, {"w_rule": -1, "w_dl": 1}, None)


def test_etc5_ingredient_info_missing_waits():
    cell = ("M", "y5")
    SE._SRC.clear()
    with pytest.raises(SE.IngredientWait):                                 # 묶지 않음
        SE.score(D, DATA, {"w_rule": 1, "w_dl": 1}, None)
    store = MultiStore()
    with pytest.raises(SE.IngredientWait):                                 # 재료 결과 없음
        SE.bind(store, "disc", "", cell)
    _ingredient_json(store, cell)
    SE.bind(store, "disc", "", cell)                                        # 다시 묶어도 같다
    SE.bind(store, "disc", "", cell)
    with pytest.raises(SE.IngredientWait):                                 # 다른 판은 없음
        SE.bind(store, "disc", "", ("Q", "y5"))
    with pytest.raises(SE.IngredientWait):                                 # 확인 단계 키 없음
        SE.bind(store, "oos_us", "", cell)
    with pytest.raises(SE.IngredientWait):                                 # 읽기 실패
        SE.bind(MultiStore(raise_json=True), "disc", "", cell)
    for bad in ({"error": "ValueError"}, {"model_years": []}, {"ident": None}):
        s2 = MultiStore()
        _ingredient_json(s2, cell)
        s2.puts["lab/track/TK_ML_2/disc.json"]["cells"]["TK_ML_2_M_y5"].update(bad)
        with pytest.raises(SE.IngredientWait):
            SE.bind(s2, "disc", "", cell)
    SE.bind(store, "disc", "", cell)                                       # 묶었지만 저장 파일이 없으면 점수 때 대기
    with pytest.raises(SE.IngredientWait):
        SE.score(D, DATA, {"w_rule": 1, "w_dl": 1}, None)
    CA.write_year(store, "TK_ML_2", cell, SE.ML2_KNOBS, "다른 코드|dataX", D.year, {D: ML_SC})   # 키가 다르면 없는 것
    CA.write_year(store, "TK_DL_4", cell, SE.DL4_KNOBS, "shaX|dataX", D.year, {D: DL_SC})
    SE.bind(store, "disc", "", cell)
    with pytest.raises(SE.IngredientWait):
        SE.score(D, DATA, {"w_rule": 1, "w_dl": 1}, None)


# --- 실제 틀 경로: 재료(ML_2 x 13열, DL_4 x 5열) disc → ETC_5 disc. 지문이 서로 다르다.

def _etc_world(monkeypatch):
    rets, fx, div, x = _frame()
    sp = specs()
    cols = list(B6)

    def sc(d, data, knobs, model):
        base = (d.dayofyear + 7 * d.year) % 11
        return {SPX: 0.0, **{c: ((base * (i + 3)) % 7) / 100 for i, c in enumerate(cols)}}

    def mk(tid, xcols):
        return dataclasses.replace(sp[tid], first_year=1996, score=sc, fit=lambda td, kn, ctx: {"m": 1}, gated=False, feature_start=None,
                                   extra_load=lambda c, s, xc=xcols: ({"x": x[xc]}, []))
    ml2, dl4 = mk("TK_ML_2", list(FE.BOWL13)), mk("TK_DL_4", cols)
    etc = dataclasses.replace(sp["TK_ETC_5"], first_year=1996, feature_start=None, extra_load=lambda c, s: ({"x": x[cols]}, []))
    for s_ in (ml2, dl4, etc):
        TRN.register(monkeypatch, s_)
    TRN.patch_load(monkeypatch, (rets, fx, div))
    return ml2, dl4, etc


def _run(conn, store, ids, tmp_path, stage="disc"):
    return TR.run(conn, store, ids, stage, "shaT", tmp_path, lambda s: None)


def test_etc5_reads_real_ml2_dl4_caches_with_different_fingerprints(monkeypatch, tmp_path):
    ml2, dl4, etc = _etc_world(monkeypatch)
    conn, store = TRN.FakeConn(), MultiStore()
    assert _run(conn, store, ["TK_ML_2@M_y5", "TK_DL_4@M_y5"], tmp_path) == 0
    n_ing = len(conn.results("disc"))
    assert n_ing == 5 + 3                                                       # ML_2 기본 + 이웃 4, DL_4 기본 + 이웃 2
    ids = {t: store.puts[f"lab/track/{t}/disc.json"]["cells"][f"{t}_M_y5"] for t in ("TK_ML_2", "TK_DL_4")}
    assert ids["TK_ML_2"]["ident"]["data"] != ids["TK_DL_4"]["ident"]["data"]          # x 13열 vs 5열: 지문이 다르다
    assert ids["TK_ML_2"]["model_years"] and ids["TK_ML_2"]["windows"]
    assert _run(conn, store, ["TK_ETC_5@M_y5"], tmp_path) == 0
    rows = conn.results("disc")[n_ing:]
    assert len(rows) == 1 + 2 * 2 and all(r["metrics"]["error"] is None and r["metrics"]["n_windows"] > 0 for r in rows)
    c = store.puts["lab/track/TK_ETC_5/disc.json"]["cells"]["TK_ETC_5_M_y5"]
    assert c["windows"] and c["ident"]["data"] != ids["TK_ML_2"]["ident"]["data"]
    # 재료가 다른 코드로 다시 돌면 새 키로 읽는다(옛 키 캐시는 쓰지 않음)
    assert TR.run(conn, store, ["TK_ML_2@M_y5"], "disc", "shaNEW", tmp_path, lambda s: None) == 0
    assert store.puts["lab/track/TK_ML_2/disc.json"]["cells"]["TK_ML_2_M_y5"]["ident"]["sha"] == "shaNEW"
    before = len(conn.results("disc"))
    assert _run(conn, store, ["TK_ETC_5@M_y5"], tmp_path) == 0
    assert len(conn.results("disc")) == before + 5 and all(r["metrics"]["error"] is None for r in conn.results("disc")[before:])


def test_etc5_reads_code_keyed_ingredients_across_commits(monkeypatch, tmp_path):
    """재료를 커밋 c1에서 코드 지문으로 재고, 문서만 바뀐 c2에서 ETC_5를 돌려도 재료의 예측 저장을 읽는다."""
    _etc_world(monkeypatch)
    conn, store, code = TRN.FakeConn(), MultiStore(), "src-aaaaaaaaaaaa"
    assert TR.run(conn, store, ["TK_ML_2@M_y5", "TK_DL_4@M_y5"], "disc", "c1", tmp_path, lambda s: None, code) == 0
    n = len(conn.results("disc"))
    for tid in SE.INGREDIENTS:
        info_key, _ = SE.cell_info(store, tid, ("M", "y5"), "disc", "")
        ident = store.puts[f"lab/track/{tid}/disc.json"]["cells"][f"{tid}_M_y5"]["ident"]
        assert info_key == f"{code}|{ident['data']}"                          # 재료의 저장 키 = 코드 지문 + 자료(커밋 sha 아님)
    assert TR.run(conn, store, ["TK_ETC_5@M_y5"], "disc", "c2", tmp_path, lambda s: None, code) == 0
    rows = conn.results("disc")[n:]
    assert len(rows) == 5 and all(r["metrics"]["error"] is None and r["metrics"]["n_windows"] > 0 for r in rows)
    assert {r["code_version"] for r in rows} == {"c2"} and "TK_ETC_5_M_y5" in store.puts["lab/track/TK_ETC_5/disc.json"]["cells"]


def test_etc5_windows_limited_to_ingredient_years(monkeypatch, tmp_path):
    ml2, dl4, etc = _etc_world(monkeypatch)
    conn, store = TRN.FakeConn(), MultiStore()
    assert _run(conn, store, ["TK_ML_2@M_y5", "TK_DL_4@M_y5"], tmp_path) == 0
    yrs = store.puts["lab/track/TK_ML_2/disc.json"]["cells"]["TK_ML_2_M_y5"]["model_years"]
    assert {1995, 1996, 1997, 1998} <= set(yrs)
    spec = SP.REGISTRY["TK_ETC_5"]
    args = (spec, *_rd(), "disc", ("M", "y5"), {"w_rule": 1, "w_dl": 1})
    assert TR._table(*args, cache_ctx=(store, "", ""))                 # 두 재료 예측 해가 다 있으면 구간이 나온다
    cell = store.puts["lab/track/TK_DL_4/disc.json"]["cells"]["TK_DL_4_M_y5"]
    cell["model_years"] = [y for y in yrs if y != 1997]                # 한 재료가 1997 예측을 안 가짐 → 1996 시작 구간(1995~1998 필요)은 뺀다
    assert TR._table(*args, cache_ctx=(store, "", "")) == []           # 자료 대기로 끝나지 않고, 못 도는 구간만 빠진다
    assert SE.eligible_years(SE._SRC["infos"]) == frozenset(y for y in yrs if y != 1997)


def _rd():
    rets, fx, div, x = _frame()
    return rets, fx, div, {"rets": rets, "fx": fx, "div": div, "x": x[list(B6)]}


def test_etc5_disc_waits_without_ledger_rows(monkeypatch, tmp_path):
    ml2, dl4, etc = _etc_world(monkeypatch)
    conn, store = TRN.FakeConn(), MultiStore()
    assert _run(conn, store, ["TK_ETC_5@M_y5"], tmp_path) == 0           # 재료보다 먼저: 대기
    assert conn.results() == [] and "lab/track/TK_ETC_5/disc.json" not in store.puts
    assert "자료 대기" in (tmp_path / "track-TK_ETC_5-disc.md").read_text(encoding="utf-8")
    assert _run(conn, store, ["TK_ETC_5"], tmp_path) == 0                # 판 전부 대기
    assert conn.results() == [] and "lab/track/TK_ETC_5/disc.json" not in store.puts
    # 재료 결과는 있는데 예측 파일이 비어 있음(중간에 모자람) → 기록 0·합치지 않음
    _ingredient_json(store, ("M", "y5"), "shaX|dataX", years=(1994, 1995, 1996, 1997, 1998))
    assert _run(conn, store, ["TK_ETC_5@M_y5"], tmp_path) == 0
    assert conn.results() == [] and "lab/track/TK_ETC_5/disc.json" not in store.puts
    # 대기 때 합치지 않았으므로 재료가 생긴 뒤 다시 돌 수 있다
    assert _run(conn, store, ["TK_ML_2@M_y5", "TK_DL_4@M_y5"], tmp_path) == 0
    assert _run(conn, store, ["TK_ETC_5@M_y5"], tmp_path) == 0
    assert "TK_ETC_5_M_y5" in store.puts["lab/track/TK_ETC_5/disc.json"]["cells"]


def test_etc5_oos_waits_before_lock_without_ingredient_keys(monkeypatch, tmp_path):
    ml2, dl4, etc = _etc_world(monkeypatch)
    conn, store = TRN.FakeConn(), MultiStore()
    store.puts["lab/track/TK_ETC_5/disc.json"] = {"id": "TK_ETC_5", "promising": True, "complete": True, "promising_cells": ["TK_ETC_5_M_y5"],
                                                  "cells": {"TK_ETC_5_M_y5": {"promising": True}}}
    assert _run(conn, store, ["TK_ETC_5"], tmp_path, "oos") == 0
    assert conn.locks() == [] and conn.results() == []
    assert "재료 예측 없음" in (tmp_path / "track-TK_ETC_5-oos.md").read_text(encoding="utf-8")


def _oos_ingredients(store, cell, keys, years, write):
    """재료 확인(oos.json) 결과 + 꼬리표별 예측 저장 parquet. write(tag)가 거짓이면 그 꼬리표의 parquet은 만들지 않는다."""
    from quant.lab.track import verdict as V
    for tid, kn in SE.INGREDIENTS.items():
        store.puts[f"lab/track/{tid}/oos.json"] = {"id": tid, "cells": {V.cell_name(tid, *cell): {
            "cache_keys": dict(keys), "errors": {t: None for t in keys}, "model_years": list(years)}}}
        for tag, key in keys.items():
            if write(tag):
                for y in years:
                    assert CA.write_year(store, tid, cell, kn, key, y, {pd.Timestamp(y, 6, 30): ML_SC}, tag)


def test_check_predictions_requires_readable_parquet_per_tag_and_year():
    store, cell = MultiStore(), ("M", "y5")
    _oos_ingredients(store, cell, {"": "k1", "etf": "k2"}, (1995, 1996), lambda t: t == "")
    SE.check_predictions(store, cell, "oos_us", "")                                  # 그릇 꼬리표: 예측 저장 있음
    with pytest.raises(SE.IngredientWait):
        SE.check_predictions(store, cell, "oos_us", "etf")                           # ETF 꼬리표는 따로 — 파일 없음
    _oos_ingredients(store, cell, {"": "k1", "etf": "k2"}, (1995, 1996), lambda t: True)
    SE.check_predictions(store, cell, "oos_us", "etf")
    for tid in ("TK_ML_2", "TK_DL_4"):                                               # 한 재료의 한 해만 빠져도 대기
        s2 = MultiStore()
        _oos_ingredients(s2, cell, {"": "k1"}, (1995, 1996), lambda t: True)
        s2.f.pop(f"{CA.cell_dir(tid, cell, SE.INGREDIENTS[tid], '')}/1996.parquet")
        with pytest.raises(SE.IngredientWait):
            SE.check_predictions(s2, cell, "oos_us", "")
    s3 = MultiStore()                                                                # 키가 다른 parquet(옛 코드 저장)은 없는 것
    _oos_ingredients(s3, cell, {"": "k1"}, (1995, 1996), lambda t: True)
    s3.puts["lab/track/TK_ML_2/oos.json"]["cells"]["TK_ML_2_M_y5"]["cache_keys"][""] = "other"
    with pytest.raises(SE.IngredientWait):
        SE.check_predictions(s3, cell, "oos_us", "")
    s4 = MultiStore()                                                                # 두 재료의 예측 해 교집합이 비면 대기
    _oos_ingredients(s4, cell, {"": "k1"}, (1995,), lambda t: True)
    s4.puts["lab/track/TK_DL_4/oos.json"]["cells"]["TK_DL_4_M_y5"]["model_years"] = [2001]
    with pytest.raises(SE.IngredientWait):
        SE.check_predictions(s4, cell, "oos_us", "")


def test_etc5_oos_does_not_lock_when_prediction_parquet_missing(monkeypatch, tmp_path):
    ml2, dl4, etc = _etc_world(monkeypatch)
    cell = ("M", "y5")
    prom = {"id": "TK_ETC_5", "promising": True, "complete": True, "promising_cells": ["TK_ETC_5_M_y5"], "cells": {"TK_ETC_5_M_y5": {"promising": True}}}
    for label, write in (("전부 없음", lambda t: False), ("ETF 꼬리표만 없음", lambda t: t == "")):
        conn, store = TRN.FakeConn(), MultiStore()
        store.puts["lab/track/TK_ETC_5/disc.json"] = prom
        _oos_ingredients(store, cell, {"": "k1", "etf": "k2"}, tuple(range(1999, 2025)), write)       # 재료 결과 JSON은 있고 예측 파일만 없음(캐시 쓰기 실패 뒤)
        assert _run(conn, store, ["TK_ETC_5"], tmp_path, "oos") == 0, label
        assert conn.locks() == [] and conn.results() == [] and "lab/track/TK_ETC_5/oos.json" not in store.puts, label
        assert "재료 예측 없음" in (tmp_path / "track-TK_ETC_5-oos.md").read_text(encoding="utf-8"), label


# ---------------------------------------------------------------- ⑥ 학습 표본 정답 끝날 ≤ tr_e

@pytest.mark.parametrize("sid", ["TK_DL_1", "TK_DL_4"])
def test_dl_training_labels_end_by_tr_e(monkeypatch, sid):
    seen = []
    real = FE.train_samples

    def spy(td, ctx, **kw):
        s = real(td, ctx, **kw)
        seen.append((ctx["tr_e"], ctx["h"], s, kw))
        return s
    monkeypatch.setattr(FE, "train_samples", spy)
    spec = specs()[sid]
    models = TR._models(spec, DATA, "M", "y5", KN[sid])
    m = models[1946].get()
    tr_e, h, S, kw = seen[-1]
    assert m is not None and len(S) >= SD.MIN_SAMPLES and S.W is not None
    assert max(S.dates) + pd.DateOffset(months=h) <= tr_e                       # 정답 끝날 ≤ 학습 끝 날
    assert kw.get("weekly_samples", False) == (sid == "TK_DL_4") and set(S.cols) <= set(FE.BOWL13)
    if sid == "TK_DL_4":
        assert set(S.cols) <= set(B6)                                           # DL_4·5는 B6·매주
    ref = FE.Scaler(S.X)
    assert np.array_equal(m["sx"].mu, ref.mu)
    # 학습 끝 날 뒤 자료를 극단 값(1e6)으로 바꿔도 모델·예측이 같다
    bad = {k: (v.copy() if hasattr(v, "copy") else v) for k, v in DATA.items()}
    for k in ("rets", "x", "macro"):
        bad[k].loc[bad[k].index > tr_e] = 1e6
    m2 = TR._models(spec, bad, "M", "y5", KN[sid])[1946].get()
    assert np.array_equal(m["sx"].mu, m2["sx"].mu) and np.array_equal(m["sw"].sd, m2["sw"].sd)
    d = DATA["rets"].index[DATA["rets"].index <= "1946-06-30"][-1]
    f = SD.predict_tokens if sid == "TK_DL_4" else SD.predict_flat
    assert f(m, DATA, d) == f(m2, DATA, d)


# ---------------------------------------------------------------- ⑦ DL_1 disc 한 판 + 걸린 시간

def _frame():
    idx = pd.bdate_range("1983-06-01", "1999-12-31")
    rng = np.random.default_rng(12)
    cols = {c: rng.normal(0.0004, 0.01, len(idx)) for c in FE.BOWL13}
    cols[SPX] = rng.normal(0.0003, 0.008, len(idx))
    rets = pd.DataFrame(cols, index=idx)
    yrs = pd.DatetimeIndex([pd.Timestamp(y, 7, 1) for y in range(1970, 2000)])
    x = pd.DataFrame(np.cumsum(rng.normal(0, 0.2, (len(yrs), len(FE.BOWL13))), axis=0), index=yrs, columns=FE.BOWL13)
    return rets, pd.Series(1300.0, index=idx), pd.DataFrame(0.0, index=idx, columns=rets.columns), x


def test_dl1_disc_runs_and_records_elapsed(monkeypatch, tmp_path):
    rets, fx, div, x = _frame()
    spec = dataclasses.replace(specs()["TK_DL_1"], first_year=1996, extra_load=lambda c, s: ({"x": x}, []))
    TRN.register(monkeypatch, spec)
    TRN.patch_load(monkeypatch, (rets, fx, div))
    conn, store = TRN.FakeConn(), TRN.FakeStore()
    store.puts["lab/track/gates.json"] = {"sha": "t", "tests": {"TK_DL_1": {"pass": True}}}
    assert TR.run(conn, store, ["TK_DL_1@M_y5"], "disc", "t", tmp_path, lambda s: None) == 0
    rows = conn.results("disc")
    assert len(rows) == 1 + 2 * 2 and all(r["metrics"]["error"] is None for r in rows)          # 판 하나 = 기본 + 이웃 4
    js = store.puts["lab/track/TK_DL_1/disc.json"]
    assert list(js["cells"]) == ["TK_DL_1_M_y5"] and js["complete"] is False and js["promising"] is False
    c = js["cells"]["TK_DL_1_M_y5"]
    assert isinstance(c["elapsed_sec"], float) and 0 <= c["elapsed_sec"] < 600 and c["windows"]
    # 같은 코드 경로가 판 시간 어림(gates.time_check)에도 쓰이며, 가짜 시계로 분이 계산된다
    from quant.lab.track import gates as G
    ticks = iter([0.0, 30.0] * 20)
    tm = G.time_check(spec, {"rets": rets, "fx": fx, "div": div, "x": x}, clock=lambda: next(ticks))
    assert tm["cells"]["M_y5"] is not None and tm["cells"]["M_y5"] > 0
