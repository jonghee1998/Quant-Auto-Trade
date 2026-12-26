"""새 기준 트랙 1차(Fable 설계 #626) 룰 4개·ML 4개 등록·점수·fit(Step 4/5). 합성 값·가짜 저장소·가짜 연결만 — 인터넷·DB 없음."""
import importlib

import numpy as np
import pandas as pd
import pytest

from quant.forecast import round21 as R21
from quant.lab.track import feats as FE
from quant.lab.track import kr as KR
from quant.lab.track import run as TR
from quant.lab.track import scores_ml as SM
from quant.lab.track import scores_rule as SR
from quant.lab.track import spec as SP
from quant.lab.track import tests14 as T14
from tests import test_track_feats as TF
from tests import test_track_run as TRN

SPX = FE.SPX
DATA, D = TF.DATA, TF.D
B6 = FE.B6_COLS
BASE = {"mom_m": 11, "trend_m": 10, "w_val": 1 / 3, "filter_m": 10}


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.delenv("TK_RERUN", raising=False)
    monkeypatch.setattr(SP, "REGISTRY", {})


def specs():
    return {s.id: s for s in T14.build_specs()}


# ---------------------------------------------------------------- ① 등록

def test_registry_has_eight_with_line_counts(monkeypatch):
    monkeypatch.setattr(SP, "REGISTRY", {})
    importlib.reload(T14)                                   # 불러오면 REGISTRY에 들어간다
    want = {"TK_RULE_1": 14, "TK_RULE_2": 10, "TK_RULE_3": 14, "TK_RULE_4": 10, "TK_ML_1": 18, "TK_ML_2": 30, "TK_ML_3": 30, "TK_ML_5": 18}
    assert set(want) <= set(SP.REGISTRY) and len(SP.REGISTRY) == 14      # 딥러닝 5개·ETC_5는 test_track_scores_dl.py
    for k, n in want.items():
        s = SP.REGISTRY[k]
        assert len(SP.variants(s)) * (1 + 2 * len(s.knobs)) == n, k
        assert s.gated and s.universe == "bowl" and s.hypothesis.startswith("SPX 보유보다 탐색 3년 구간 평균 세후 연율이 높")
    assert sum(want.values()) == 144
    # 설계 #626의 첫 해 어림과 같다(코드로 계산한 값)
    assert [SP.REGISTRY[k].first_year for k in ("TK_RULE_1", "TK_RULE_2", "TK_RULE_3", "TK_RULE_4")] == [1937, 1965, 1937, 1928]
    assert [T14.ml_first_year(t) for t in ("all", "y10", "y5")] == [1953, 1948, 1943]
    assert SP.REGISTRY["TK_ML_2"].first_year == 1943
    assert SP.REGISTRY["TK_RULE_4"].n_e == 3 and SP.REGISTRY["TK_RULE_4"].korea and SP.REGISTRY["TK_RULE_4"].kr_load is KR.kr_load
    assert SP.REGISTRY["TK_ML_3"].pair_with == SP.REGISTRY["TK_ML_5"].pair_with == ("TK_ML_2",)
    assert SP.REGISTRY["TK_RULE_3"].pair_with == ("TK_RULE_1",)              # 설계 H 짝 비교 RULE_3 − RULE_1
    assert set(FE.B6_ETF) == set(B6) and SP.REGISTRY["TK_RULE_1"].etf_map == FE.B6_ETF
    assert SP.REGISTRY["TK_RULE_2"].etf_map == {FE.QUAL_COL: "QUAL", FE.LVOL_COL: "USMV"}
    assert SP.REGISTRY["TK_RULE_1"].badges == SP.REGISTRY["TK_RULE_3"].badges == ("이미 본 구간",)
    assert set(SP.REGISTRY["TK_RULE_2"].badges) == {"짧은 탐색", "국내 실행 확인 필요"}
    assert SP.REGISTRY["TK_ML_2"].knobs == {"max_depth": (2, 1, 3), "n_estimators": (100, 50, 200)}
    assert SP.REGISTRY["TK_ML_3"].knobs == SP.REGISTRY["TK_ML_2"].knobs
    assert SP.REGISTRY["TK_RULE_1"].knobs["w_val"] == (1 / 3, 1 / 6, 1 / 2)


PAIRS_H = {"TK_RULE_1": (), "TK_RULE_2": (), "TK_RULE_3": ("TK_RULE_1",), "TK_RULE_4": (),
           "TK_ML_1": (), "TK_ML_2": (), "TK_ML_3": ("TK_ML_2",), "TK_ML_5": ("TK_ML_2",),
           "TK_DL_1": (), "TK_DL_2": (), "TK_DL_3": (), "TK_DL_4": (), "TK_DL_5": (), "TK_ETC_5": ("TK_RULE_1", "TK_ML_2", "TK_DL_4")}


def test_registry_pairs_match_design_h():
    """설계 #626 H의 짝 비교(RULE_3−RULE_1, ML_3−ML_2, ML_5−ML_2) 전체 — 빠지거나 다른 테스트에 붙으면 실패."""
    got = {k: s.pair_with for k, s in specs().items()}
    assert got == PAIRS_H
    for k, ps in got.items():                                  # 짝 상대는 같은 트랙의 등록된 테스트
        for p in ps:
            assert p in got and (specs()[p].track == specs()[k].track or k == "TK_ETC_5"), (k, p)   # ETC_5는 세 트랙 재료와 비교


def test_spec_imports_register_in_either_order():
    import subprocess
    import sys
    for first in ("quant.lab.track.tests14", "quant.lab.track.spec"):
        out = subprocess.run([sys.executable, "-c", f"import {first}; from quant.lab.track import spec; print(len(spec.REGISTRY))"],
                             capture_output=True, text=True, timeout=120)
        assert out.returncode == 0 and out.stdout.strip() == "21", out.stderr        # 기존 14개 + 통합 바구니 RULE_5~9(#701) + 추세선 돌파 RULE_10·11(#808)


# ---------------------------------------------------------------- ② RULE_1 = round21 V1_VMT

def test_rule1_matches_round21_vmt_rank():
    sc = SR.rule1(D, DATA, BASE, None)
    again = SR.rule1(D, DATA, BASE, None)                   # 표 캐시를 다시 써도 같다
    assert sc == again and set(sc) == set(B6) | {SPX}
    f = FE.Panel(DATA, B6).at(D)[["v", "m", "r"]].copy()
    assert f.notna().all().all()
    f["elig"] = True
    ref = R21.scores({D: f}, ["v", "m", "r"], list(f.index))[D]
    assert R21._order(ref) == sorted(sc, key=lambda a: (-sc[a], a))
    for a in sc:
        assert sc[a] == pytest.approx(float(ref[a]))
    # w_val이 다르면 가치 순위의 비중이 달라진다
    sc2 = SR.rule1(D, DATA, {**BASE, "w_val": 0.5}, None)
    assert sc2 != sc


def test_rule_scores_nan_without_features():
    no_x = {k: v for k, v in DATA.items() if k != "x"}      # BE/ME 없음 → v 없음
    sc = SR.rule1(D, no_x, BASE, None)
    assert all(np.isnan(sc[c]) for c in B6) and np.isfinite(sc[SPX])
    early = DATA["rets"].index[100]                         # m·r 이 생기기 전
    for fn in (SR.rule1, SR.rule3, SR.rule4):
        s = fn(early, DATA, BASE, None)
        assert all(np.isnan(v) for a, v in s.items() if a != SPX)


# ---------------------------------------------------------------- ③ RULE_2

class FakePanel:
    def __init__(self, m, r):
        self.m, self.r = m, r

    def at(self, d, macro=False):
        idx = [FE.QUAL_COL, FE.LVOL_COL, SPX]
        return pd.DataFrame({"m": [*self.m, 0.0], "r": [*self.r, 0.0]}, index=idx)


def test_rule2_beats_spx_only_when_both_positive(monkeypatch):
    cases = [((0.1, 0.1), (0.1, 0.1), 2.0), ((0.1, 0.1), (-0.1, -0.1), 1.0), ((-0.1, -0.1), (0.1, 0.1), 1.0),
             ((0.0, 0.0), (0.1, 0.1), 1.0), ((0.1, 0.1), (0.0, 0.0), 1.0), ((-0.1, -0.1), (-0.1, -0.1), 0.0)]
    for m, r, want in cases:
        monkeypatch.setattr(FE, "panel_for", lambda data, cols, mom, trend, m=m, r=r: FakePanel(m, r))
        sc = SR.rule2(D, DATA, {"mom_m": 11, "trend_m": 10}, None)
        assert sc[SPX] == 1.0 and sc[FE.QUAL_COL] == want, (m, r)
        assert (sc[FE.QUAL_COL] > sc[SPX]) == (want == 2.0)
    monkeypatch.setattr(FE, "panel_for", lambda *a: FakePanel((np.nan, 0.1), (0.1, 0.1)))
    sc = SR.rule2(D, DATA, {"mom_m": 11, "trend_m": 10}, None)
    assert np.isnan(sc[FE.QUAL_COL]) and sc[FE.LVOL_COL] == 2.0     # 값을 모르면 든 것으로 치지 않는다


# ---------------------------------------------------------------- ④ RULE_3

def _with_spx(drift):
    d = {k: (v.copy() if hasattr(v, "copy") else v) for k, v in DATA.items()}
    r = d["rets"]
    r.loc[r.index > "1946-01-01", SPX] = drift
    return d


def test_rule3_filter_puts_all_bowls_below_spx():
    on = SR.rule3(D, _with_spx(-0.004), BASE, None)                 # SPX가 달말 평균 아래
    assert all(on[c] < on[SPX] for c in B6)
    off_data = _with_spx(0.004)
    off = SR.rule3(D, off_data, BASE, None)
    ref = SR.rule1(D, off_data, {**BASE, "w_val": 1 / 3}, None)
    assert off == ref and any(off[c] > 0.5 for c in B6)
    # 필터 길이를 모르면(달말이 모자람) 그릇은 고르지 않는다
    s = SR.rule3(D, DATA, {**BASE, "filter_m": 10_000}, None)
    assert all(np.isnan(s[c]) for c in B6) and np.isfinite(s[SPX])


def test_rule4_korea_column_is_extra_candidate():
    base = SR.rule4(D, DATA, BASE, None)
    assert set(base) == set(FE.RULE4_ETF) | {SPX} and len(base) == 11
    d = {**DATA, "rets": DATA["rets"].assign(**{KR.K_COL: np.random.default_rng(5).normal(0.0004, 0.01, len(DATA["rets"]))})}
    with_k = SR.rule4(D, d, BASE, None)
    assert KR.K_COL in with_k and len(with_k) == 12
    assert SR.rule4_kind(KR.K_COL) == "kr_etf" and SR.rule4_kind(FE.col(FE.IND_D, "BusEq")) == "bowl" and SR.rule4_kind("SPY") is None
    assert specs()["TK_RULE_4"].kind_of is SR.rule4_kind


# ---------------------------------------------------------------- ⑤ ML 학습 표본

def _models_for(data, knobs):
    spec = specs()["TK_ML_2"]
    return TR._models(spec, data, "M", "y5", knobs), spec


def test_ml_fit_uses_only_training_window(monkeypatch):
    knobs = {"max_depth": 1, "n_estimators": 5}
    seen = []
    real = FE.train_samples

    def spy(td, ctx, **kw):
        s = real(td, ctx, **kw)
        seen.append((ctx["tr_e"], ctx["h"], s))
        return s
    monkeypatch.setattr(FE, "train_samples", spy)
    models, spec = _models_for(DATA, knobs)
    assert models and 1946 in models
    m = models[1946].get()
    tr_e, h, S = seen[-1]
    assert len(S) >= SM.MIN_SAMPLES and max(S.dates) + pd.DateOffset(months=h) <= tr_e      # 정답 끝날 ≤ 학습 끝 날
    ref = FE.Scaler(S.X)
    for a in ("lo", "hi", "mu", "sd"):
        assert np.array_equal(getattr(m["scaler"], a), getattr(ref, a))
    # 학습 끝 날 뒤 자료를 극단 값(1e6)으로 바꿔도 모델·예측이 같다(표준화·자르기·학습이 학습 창 값만 씀)
    bad = {k: (v.copy() if hasattr(v, "copy") else v) for k, v in DATA.items()}
    for k in ("rets", "x", "macro"):
        t = bad[k]
        t.loc[t.index > tr_e] = 1e6
    models2, _ = _models_for(bad, knobs)
    m2 = models2[1946].get()
    for a in ("lo", "hi", "mu", "sd"):
        assert np.array_equal(getattr(m["scaler"], a), getattr(m2["scaler"], a))
    d = DATA["rets"].index[DATA["rets"].index <= "1946-06-30"][-1]
    assert SM.predict(m, DATA, d) == SM.predict(m2, DATA, d)
    sc = SM.score(d, DATA, knobs, m)
    assert sc[SPX] == 0.0 and all(np.isfinite(sc[c]) for c in B6)
    # 1% 자르기: 학습 창 안 극단 값(1e6)은 표준화에서 잘려 점수를 유한하게 둔다
    X = np.vstack([np.random.default_rng(1).normal(size=(500, 5)), [[1e6] * 5]])
    assert np.isfinite(FE.Scaler(X).transform(X)).all() and np.abs(FE.Scaler(X).transform(X)).max() < 50


# ---------------------------------------------------------------- ⑥ ML_5 보너스

class _Const:
    def predict(self, X):
        return np.full(len(X), 0.01)


def test_ml5_bonus_only_for_held():
    model = {"scaler": FE.Scaler(np.random.default_rng(2).normal(size=(60, 5))), "est": [_Const()], "macro": False, "n": 60}
    spec = specs()["TK_ML_5"]
    assert TR.B.accepts_held(spec.score, 5, varargs=False)           # 틀이 보유 목록을 넘겨 준다
    none = SM.score_ml5(D, DATA, {"bonus_k": 2}, model, [])
    one = SM.score_ml5(D, DATA, {"bonus_k": 2}, model, [B6[0]])
    for c in B6:
        want = 0.01 + (2 * 0.0036 if c == B6[0] else 0.0)
        assert one[c] == pytest.approx(want) and none[c] == pytest.approx(0.01)
    assert one[SPX] == none[SPX] == 0.0
    four = SM.score_ml5(D, DATA, {"bonus_k": 4}, model, [B6[2], B6[0]])        # 순서와 무관, k 배
    assert four[B6[0]] == pytest.approx(0.01 + 4 * 0.0036) and four[B6[2]] == pytest.approx(0.01 + 4 * 0.0036) and four[B6[1]] == pytest.approx(0.01)
    assert SM.score_ml5(D, DATA, {"bonus_k": 2}, model, [SPX])[SPX] == 0.0       # SPX를 들고 있어도 SPX 점수는 그대로
    # 보너스만 다른 이웃은 같은 모델을 다시 학습하지 않는다
    ctx = {"rebal": "M", "h": 1, "train": "y5", "feature_start": None, "tr_s": DATA["rets"].index[0], "tr_e": pd.Timestamp("1946-11-30")}
    td = {k: TR._cut_at(v, ctx["tr_e"]) for k, v in DATA.items()}
    assert SM.fit_ml5(td, {"bonus_k": 2}, ctx) is SM.fit_ml5(td, {"bonus_k": 4}, ctx)


def test_ml5_memo_keeps_models_across_neighbor_runs(monkeypatch):
    """기본 판이 한 칸의 모든 해를 끝낸 뒤 이웃이 첫 해부터 다시 와도 다시 학습하지 않는다(48해 넘는 칸 포함)."""
    monkeypatch.setattr(SM, "_MEMO", {})
    calls = []
    monkeypatch.setattr(SM, "fit_gbr", lambda td, kn, ctx: calls.append(ctx["tr_e"]) or {"y": ctx["tr_e"]})
    years = range(1900, 1900 + 60)

    def ctx(y):
        return {"rebal": "M", "h": 1, "train": "all", "feature_start": None, "tr_s": pd.Timestamp("1880-01-31"), "tr_e": pd.Timestamp(f"{y}-11-30")}
    base = [SM.fit_ml5({}, {"bonus_k": 2}, ctx(y)) for y in years]
    nb = [SM.fit_ml5({}, {"bonus_k": 4}, ctx(y)) for y in years]
    assert len(calls) == 60 and all(a is b for a, b in zip(base, nb))
    for _ in range(SM.MEMO_MAX + 5):                      # 상한을 넘으면 오래된 것부터 버려 메모리가 끝없이 늘지 않는다
        SM.fit_ml5({}, {"bonus_k": 2}, {**ctx(1900), "tr_s": pd.Timestamp(f"1880-01-{len(calls) % 28 + 1:02d}"), "rebal": f"M{len(calls)}"})
    assert len(SM._MEMO) <= SM.MEMO_MAX


# ---------------------------------------------------------------- ⑦ RULE_1 disc 14줄

def _fake_b6_frame():
    idx = pd.bdate_range("1983-06-01", "1999-12-31")
    rng = np.random.default_rng(11)
    cols = {c: rng.normal(0.0004, 0.01, len(idx)) for c in B6}
    cols[SPX] = rng.normal(0.0003, 0.008, len(idx))
    rets = pd.DataFrame(cols, index=idx)
    yrs = pd.DatetimeIndex([pd.Timestamp(y, 7, 1) for y in range(1970, 2000)])
    x = pd.DataFrame(np.cumsum(rng.normal(0, 0.2, (len(yrs), len(B6))), axis=0), index=yrs, columns=B6)
    return rets, pd.Series(1300.0, index=idx), pd.DataFrame(0.0, index=idx, columns=rets.columns), x


def test_rule1_disc_runs_with_fake_data_14_rows(monkeypatch, tmp_path):
    import dataclasses
    rets, fx, div, x = _fake_b6_frame()
    spec = dataclasses.replace(specs()["TK_RULE_1"], first_year=1995, extra_load=lambda c, s: ({"x": x}, []))
    TRN.register(monkeypatch, spec)
    TRN.patch_load(monkeypatch, (rets, fx, div))
    conn, store = TRN.FakeConn(), TRN.FakeStore()
    store.puts["lab/track/gates.json"] = {"sha": "t", "tests": {"TK_RULE_1": {"pass": True}}}
    assert TR.run(conn, store, ["TK_RULE_1"], "disc", "t", tmp_path, lambda s: None) == 0
    rows = conn.results("disc")
    assert len(rows) == 14 and all(r["metrics"]["error"] is None for r in rows)
    assert len({r["strategy"] for r in rows}) == 14
    js = store.puts["lab/track/TK_RULE_1/disc.json"]
    assert js["complete"] is True and len(js["cells"]) == 2
    assert all(c["windows"] for c in js["cells"].values())
    # 관문이 통과를 적지 않으면(gates.json 없음) 돌지 않는다
    conn2, store2 = TRN.FakeConn(), TRN.FakeStore()
    assert TR.run(conn2, store2, ["TK_RULE_1"], "disc", "t", tmp_path, lambda s: None) == 0
    assert conn2.rows == []


def test_rule3_pair_with_rule1_in_disc_report(monkeypatch, tmp_path):
    """RULE_3 disc의 보고만 항목에 RULE_3 − RULE_1 짝 비교(같은 시작 해끼리)가 붙고, 평균 ≤ 0일 때만 '덧붙임 효과 없음'.
    상대 결과가 없거나 틀리면 미확정(None)·딱지 없음. 장부 14줄·평균·유망 판정은 짝 비교와 무관하다."""
    import copy
    import dataclasses
    rets, fx, div, x = _fake_b6_frame()
    ex = lambda c, s: ({"x": x}, [])                                          # noqa: E731
    s1 = dataclasses.replace(specs()["TK_RULE_1"], first_year=1995, extra_load=ex)
    s3 = dataclasses.replace(specs()["TK_RULE_3"], first_year=1995, extra_load=ex)
    TRN.register(monkeypatch, s1)
    TRN.register(monkeypatch, s3)
    TRN.patch_load(monkeypatch, (rets, fx, div))
    class PutStore(TRN.FakeStore):                                             # 쓴 disc.json을 다시 읽는 가짜 저장소
        def get_json(self, key, default=None):
            return self.puts.get(key, default)
    store = PutStore()
    store.puts["lab/track/gates.json"] = {"sha": "t", "tests": {"TK_RULE_1": {"pass": True}, "TK_RULE_3": {"pass": True}}}

    def run3():
        conn = TRN.FakeConn()
        assert TR.run(conn, store, ["TK_RULE_3"], "disc", "t", tmp_path, lambda s: None) == 0
        rows = conn.results("disc")
        assert len(rows) == 14 and all(r["strategy"].startswith("TK_RULE_3") for r in rows)
        js = store.puts["lab/track/TK_RULE_3/disc.json"]
        verdict = {k: (c["mean"], c["promising"], c["neighbors"]) for k, c in js["cells"].items()}
        return js["cells"], verdict, [r["metrics"]["mean"] for r in rows]

    # 순서 RULE_3 먼저(RULE_1 결과 없음) → 미확정, 0으로 대체하지 않음
    cells0, verdict0, means0 = run3()
    for c in cells0.values():
        assert c["report_only"]["pairs"] == {"TK_RULE_1": None}
        assert "덧붙임 효과 없음" not in c["report_only"]["badges"]
    # 순서 RULE_1 먼저 → RULE_3: RULE_1 실제 결과와 같은 시작 해끼리
    assert TR.run(TRN.FakeConn(), store, ["TK_RULE_1"], "disc", "t", tmp_path, lambda s: None) == 0
    d1 = copy.deepcopy(store.puts["lab/track/TK_RULE_1/disc.json"])
    cells, verdict, means = run3()
    assert verdict == verdict0 and means == means0
    for name, c in cells.items():
        p = c["report_only"]["pairs"]["TK_RULE_1"]
        mine = {int(y): v for y, v in c["windows"].items() if v is not None}
        other = {int(y): v for y, v in d1["cells"][name.replace("TK_RULE_3", "TK_RULE_1")]["windows"].items() if v is not None}
        ys = sorted(set(mine) & set(other))
        assert ys and p["n"] == len(ys)
        assert p["mean"] == pytest.approx(sum(mine[y] - other[y] for y in ys) / len(ys))
        assert ("덧붙임 효과 없음" in c["report_only"]["badges"]) == (p["mean"] <= 0)

    def with_rule1(fn):
        js = copy.deepcopy(d1)
        for nm, c in js["cells"].items():
            c["windows"] = {y: fn(nm, y, v) for y, v in c["windows"].items()}
        store.puts["lab/track/TK_RULE_1/disc.json"] = js
        return run3()

    # 경계: 상대가 크게 높음(평균 < 0) · 정확히 같음(= 0) → 딱지, 상대가 크게 낮음(> 0) → 딱지 없음
    mine_by = {nm.replace("TK_RULE_3", "TK_RULE_1"): c["windows"] for nm, c in cells.items()}
    for fn, want in ((lambda nm, y, v: 5.0, True), (lambda nm, y, v: mine_by[nm].get(y), True), (lambda nm, y, v: -5.0, False)):
        cs, vd, ms = with_rule1(fn)
        assert vd == verdict0 and ms == means0
        for c in cs.values():
            p = c["report_only"]["pairs"]["TK_RULE_1"]
            assert p is not None and (("덧붙임 효과 없음" in c["report_only"]["badges"]) is want), (want, p)
    # 빈 값: 상대 windows가 모두 None(겹치는 해 없음) → 미확정
    cs, _, _ = with_rule1(lambda nm, y, v: None)
    assert all(c["report_only"]["pairs"]["TK_RULE_1"] is None and "덧붙임 효과 없음" not in c["report_only"]["badges"] for c in cs.values())
    # 실패: 다른 id가 적힌 파일 → 모름
    store.puts["lab/track/TK_RULE_1/disc.json"] = {**d1, "id": "TK_RULE_2"}
    cs, _, _ = run3()
    assert all(c["report_only"]["pairs"] == {"TK_RULE_1": None} for c in cs.values())


# ---------------------------------------------------------------- ⑧ ML_3 거시 없음 → 자료 대기

def test_ml3_waits_without_macro(monkeypatch, tmp_path):
    monkeypatch.setattr(FE, "bm_x", lambda store, cols: (DATA["x"], []))        # BE/ME는 있고 거시만 없는 경우
    spec3, spec2 = specs()["TK_ML_3"], specs()["TK_ML_2"]
    TRN.register(monkeypatch, spec3)
    TRN.patch_load(monkeypatch, (DATA["rets"], DATA["fx"] if len(DATA["fx"]) else pd.Series(1300.0, index=DATA["rets"].index), pd.DataFrame(0.0, index=DATA["rets"].index, columns=DATA["rets"].columns)))
    _, _, _, _, missing3, _ = TR._load(None, TRN.FakeStore(), spec3)
    _, _, _, _, missing2, extra2 = TR._load(None, TRN.FakeStore(), spec2)
    assert missing2 == [] and "x" in extra2 and "macro" not in extra2             # ML_2는 거시를 요구하지 않는다
    assert missing3 and any("fred" in m or "ie_data" in m or "거시" in m for m in missing3)
    conn, store = TRN.FakeConn(), TRN.FakeStore()
    store.puts["lab/track/gates.json"] = {"sha": "t", "tests": {"TK_ML_3": {"pass": True}}}
    logs = []
    assert TR.run(conn, store, ["TK_ML_3"], "disc", "t", tmp_path, logs.append) == 0
    assert conn.rows == [] and any("자료 대기" in s for s in logs)
    assert "자료 대기" in (tmp_path / "track-TK_ML_3-disc.md").read_text(encoding="utf-8")


def test_ml_score_without_model_is_nan():
    sc = SM.score(D, DATA, {}, None)                                            # 모델이 없는 해: 아무것도 고르지 않는다
    assert sc[SPX] == 0.0 and all(np.isnan(sc[c]) for c in B6) and set(sc) == set(B6) | {SPX}
    ctx = {"rebal": "M", "h": 1, "train": "all", "feature_start": None, "tr_s": DATA["rets"].index[0], "tr_e": pd.Timestamp("1931-01-31")}
    td = {k: TR._cut_at(v, ctx["tr_e"]) for k, v in DATA.items()}
    assert SM.fit_ridge(td, {"alpha": 10}, ctx) is None and SM.fit_gbr(td, {"max_depth": 2, "n_estimators": 10}, ctx) is None
    with pytest.raises(ValueError):
        SM.fit_gbr(td, {"max_depth": 0, "n_estimators": 10}, ctx)


# ---------------------------------------------------------------- ⑨ 같은 시드면 같은 예측

def test_same_seed_same_prediction():
    ctx = {"rebal": "M", "h": 1, "train": "y5", "feature_start": None, "tr_s": DATA["rets"].index[0], "tr_e": pd.Timestamp("1946-11-30")}
    td = {k: TR._cut_at(v, ctx["tr_e"]) for k, v in DATA.items()}
    kn = {"max_depth": 2, "n_estimators": 20}
    a, b = SM.fit_gbr(td, kn, ctx), SM.fit_gbr(td, kn, ctx)
    assert [e.random_state for e in a["est"]] == list(SM.SEEDS) and len(set(SM.SEEDS)) == 5
    assert SM.predict(a, DATA, D) == SM.predict(b, DATA, D) and SM.predict(a, DATA, D)
    r1, r2 = SM.fit_ridge(td, {"alpha": 10}, ctx), SM.fit_ridge(td, {"alpha": 10}, ctx)
    assert SM.predict(r1, DATA, D) == SM.predict(r2, DATA, D)
    assert SM.predict(SM.fit_ridge(td, {"alpha": 100}, ctx), DATA, D) != SM.predict(r1, DATA, D)
    m3 = SM.fit_gbr_macro(td, kn, ctx)                                          # 거시 4개를 더한 모델도 같은 시드면 같다
    assert m3["macro"] and m3["scaler"].mu.shape == (9,) and SM.predict(m3, DATA, D) == SM.predict(SM.fit_gbr_macro(td, kn, ctx), DATA, D)
