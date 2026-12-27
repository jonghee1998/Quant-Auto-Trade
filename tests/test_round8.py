"""8차(계획 #109) 테스트: 합성 시세·작은 모델만. 인터넷·DB 접속 없음."""
import numpy as np
import pandas as pd
import pytest

from quant.forecast import features8 as F
from quant.forecast import models8 as M
from quant.forecast import round8 as R
from quant.forecast import walk8 as W
from quant.forecast.experiments import PLAN_ISSUE
from quant.forecast.rules8 import Exposure, Slots8, quantile_to_logvol, vol_to_exposure
from quant.lab.metrics import diebold_mariano, pinball, qlike


def synth(n=1800, seed=3, codes=("SPY", "QQQ", "SHY")):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("1998-01-05", periods=n)
    lv = np.zeros(n)
    for i in range(1, n):
        lv[i] = 0.97 * lv[i - 1] + 0.12 * rng.standard_normal()
    vol = 0.01 * np.exp(lv)
    out = {}
    for c in codes:
        r = (0.05 if c == "SHY" else 1.0) * vol * rng.standard_normal(n)
        close = 50 * np.exp(np.cumsum(r))
        w = np.abs(rng.standard_normal(n)) * vol + 0.001
        out[c] = pd.DataFrame({"o": close * (1 + w / 3), "h": close * (1 + w), "l": close * (1 - w), "c": close, "v": 1e6 * (1 + 50 * vol)}, index=idx)
    vix = pd.Series(100 * vol * np.sqrt(252), index=idx)
    macro = {k: vix for k in ("VIXCLS", "VXVCLS", "BAA10Y", "DGS10", "T10Y2Y", "T10Y3M", "DEXKOUS")}
    macro["DTB3"] = pd.Series(2.0, index=idx)
    return idx, out, macro


def test_plan_and_trial_count():
    assert PLAN_ISSUE == 808      # 지금은 추세선 돌파(설계 #808)가 이 계획 번호를 쓴다(그 전 통합 바구니는 #701, 21차는 #556)
    assert R.N_COMBOS == 68 and R.PREV_TRIALS8 + R.N_COMBOS + 3 + 17 + 3 + R.RERUN_TRIALS8 == R.N_TRIALS8 == 205
    assert len({c["name"] for s in R.ROUND8 for c in s.combos}) == sum(len(s.combos) for s in R.ROUND8)   # 조합 이름이 겹치지 않는다


def test_features_do_not_see_the_future():
    idx, o, macro = synth()
    cut = 1200
    o2 = {k: v.copy() for k, v in o.items()}
    for v in o2.values():
        v.iloc[cut + 1:] *= 1.7                       # 미래 가격을 바꿔도
    a, b = F.tab_features(o["SPY"]), F.tab_features(o2["SPY"])
    pd.testing.assert_frame_equal(a.iloc[:cut + 1], b.iloc[:cut + 1])          # 그날까지의 특성은 같다
    pd.testing.assert_frame_equal(F.seq_frame(o["SPY"], macro["VIXCLS"]).iloc[:cut + 1], F.seq_frame(o2["SPY"], macro["VIXCLS"]).iloc[:cut + 1])
    assert np.isnan(F.fwd_logvol(o["SPY"]["c"]).iloc[-F.H:]).all()               # 라벨은 끝 21일이 비어 있다


def test_purge_and_embargo_positions():
    idx, o, macro = synth()
    d = W.Data.build(o, macro, idx)
    rpos = 1500
    p = W.train_positions(d, "SPY", rpos, F.H, 5)
    assert p.max() + F.H + W.EMBARGO <= rpos and p.min() >= d.vf["SPY"] and set(np.diff(p)) == {5}
    X, aux, t_end = W.position_segments(d, ["SPY", "QQQ"], rpos, {"groups": ("g1", "g2"), "net": "mlp"}, "pos_mlp")
    assert t_end.max() <= rpos - W.EMBARGO and X.shape[1] == M.SEG and aux["r"].shape == X.shape[:2]


def test_candle_image_uses_window_only():
    idx, o, _ = synth()
    d = o["SPY"]
    end = 900
    img = F.candle_image(*F.bars(d, end, 20))
    d2 = d.copy()
    d2.iloc[:end - 19] *= 3.0
    d2.iloc[end + 1:] *= 0.2
    assert np.array_equal(img, F.candle_image(*F.bars(d2, end, 20)))             # 창 밖을 바꿔도 같은 그림
    assert img.shape == (F.IMG_H, F.IMG_W) and img.max() == 1.0 and img[-F.VOL_H:].sum() > 0
    assert F.candle_image(*F.bars(d, end, 60)).shape == (64, 60)                  # 60일은 3일 봉 20개


def test_net_returns_cost_and_tax_arithmetic():
    E = np.array([[1.0, 0.5, 1.2]])
    r = np.array([[0.0, 0.02, -0.01]])
    z = np.zeros_like(r)
    lev = np.full_like(r, 0.001)
    gain = np.full_like(r, 0.5)
    no_tax = M.net_returns(E, r, z, lev, gain, False)[0]
    assert no_tax[0] == pytest.approx(1.0 * 0.02 - M.COST * 0.5)                  # 노출 1 → 0.5: 비용 0.16% × 0.5
    assert no_tax[1] == pytest.approx(0.5 * -0.01 - M.COST * 0.7)                 # 0.5 → 1.2로 늘림(빌린 몫 비용은 다음 주부터)
    taxed = M.net_returns(E, r, z, lev, gain, True)[0]
    assert no_tax[0] - taxed[0] == pytest.approx(M.TAX * 0.5 * 0.5)               # 줄인 양 0.5 × 이익 대용 0.5 × 22%
    assert taxed[1] == pytest.approx(no_tax[1])                                   # 늘릴 때는 세금 없음
    lev_cost = M.net_returns(np.array([[1.2, 1.2]]), np.zeros((1, 2)), np.zeros((1, 2)), np.full((1, 2), 0.001), np.zeros((1, 2)), False)[0]
    assert lev_cost[0] == pytest.approx(-0.2 * 0.001)


def test_stitch_picks_combo_from_earlier_blocks_only():
    idx, o, macro = synth(n=2600)
    d = W.Data.build(o, macro, idx)
    dates = d.index[d.wpos]
    truth = pd.Series(np.sin(np.arange(len(dates)) / 9.0), index=dates)
    early = dates < pd.Timestamp("2004-01-01")
    good_then_bad = truth + np.where(early, 0.0, 5.0)      # 2004년 전에는 완벽, 그 뒤에는 엉망
    bad_then_good = truth + np.where(early, 5.0, 0.0)
    preds = {"A": pd.DataFrame({0: good_then_bad}), "B": pd.DataFrame({0: bad_then_good})}
    metric = lambda name, m: float(((m - truth.reindex(m.index)) ** 2).mean())  # noqa: E731
    st = W.stitch(preds, metric, d, (2000, 2002, 2004, 2006), "2007-12-31")
    assert st["chosen"][2004] == "A"                       # 2004년 블록은 그 전 성적만 보고 A를 고른다(그 블록에서 B가 낫더라도)
    assert st["chosen"][2006] == "A" and set(st["preds"]["_combo"]) == {"A"}   # 2000~2005를 합치면 아직 A가 낫다
    fixed = W.stitch(preds, metric, d, (2000, 2002, 2004, 2006), "2007-12-31", fixed_at=2004)
    assert set(fixed["chosen"].values()) == {"A"}          # 검증: 고른 조합을 바꾸지 않는다


def test_train_exp_saves_resumes_and_is_reproducible():
    idx, o, macro = synth()
    d = W.Data.build(o, macro, idx)
    spec = R.Spec("T_V", "V", "ridge", "합성", ({"name": "c1", "groups": ("g2",), "pool": True},))
    st = W.MemStore()
    r1 = W.train_exp(spec, d, st, (2003, 2004), "2004-12-31", version="v", log=lambda s: None)
    assert r1["blocks_done"] == 2 and not r1["stopped"]
    r2 = W.train_exp(spec, d, st, (2003, 2004), "2004-12-31", version="v", log=lambda s: None)
    assert r2["blocks_done"] == 0                           # 이미 저장된 것은 다시 학습하지 않는다
    f = W.frames(st.get("T_V"))["c1"]
    assert f.shape[1] == 5 and f.index.min() >= pd.Timestamp("2003-01-01") and np.isfinite(f.to_numpy()).all()
    mlp = R.Spec("T_M", "V", "mlp", "합성", ({"name": "m", "groups": ("g2",), "widths": (8, 4), "dropout": 0.0},))
    a = W.fit_predict(mlp, dict(mlp.combos[0]), d, d.year_start(2004), d.wpos[-5:], 1, {"step": 5, "epochs": 2})
    b = W.fit_predict(mlp, dict(mlp.combos[0]), d, d.year_start(2004), d.wpos[-5:], 1, {"step": 5, "epochs": 2})
    assert np.allclose(a, b)                                # 같은 시드면 같은 결과
    stop = W.train_exp(spec, d, W.MemStore(), (2003, 2004), "2004-12-31", version="v", limit_s=-1, log=lambda s: None)
    assert stop["stopped"] and stop["blocks_left"] == 2    # 시간이 다 되면 멈추고 남은 것을 알려 준다


def test_direct_position_training_runs_and_outputs_unit_interval():
    idx, o, macro = synth()
    d = W.Data.build(o, macro, idx)
    for kind, combo in (("pos_mlp", {"name": "p", "groups": ("g1", "g2"), "net": "mlp", "kw": {"widths": (8, 4), "dropout": 0.0}, "loss": "sharpe", "tax": True}),
                        ("pos_seq", {"name": "s", "net": "lstm_attn", "window": 21, "kw": {"hidden": 8}, "loss": "sortino", "tax": False})):
        spec = R.Spec("T_P", "P", kind, "합성", (combo,))
        z = W.fit_predict(spec, dict(combo), d, d.year_start(2004), d.wpos[-6:], 0, {"step": 5, "epochs": 1})
        assert z.shape == (6, 1) and ((z > 0) & (z < 1)).all()


def test_prediction_metrics():
    assert qlike([0.04, 0.09], [0.04, 0.09]) == pytest.approx(0.0)
    assert qlike([0.04], [0.02]) > 0 and qlike([0.04], [0.08]) > 0
    assert pinball([0.0, -0.1], [-0.05, -0.05], 0.1) == pytest.approx((0.1 * 0.05 + 0.9 * 0.05) / 2)
    rng = np.random.default_rng(0)
    worse = 1 + 0.1 * rng.standard_normal(300)
    better = worse - 0.5 + 0.05 * rng.standard_normal(300)
    assert diebold_mariano(better, worse) > 5 and diebold_mariano(worse, better) < -5


def test_exposure_rule_band_and_alloc():
    dates = pd.bdate_range("2020-01-06", periods=4, freq="W-FRI")
    ref = pd.Series(0.15, index=dates)
    e = vol_to_exposure(pd.Series(np.log([0.15, 0.16, 0.60, np.nan]), index=dates), ref)
    assert list(e.round(2)) == [1.0, 0.94, 0.3, 1.0]        # 범위 0.3~1.3, 예측이 없으면 1
    hist = pd.DataFrame({"SPY": [1.0], "SHY": [1.0], "SSO": [1.0]})
    rule = Exposure("t", e)
    assert rule.weights(dates[0], hist) == {"SPY": 1.0}
    assert rule.weights(dates[1], hist) is None             # 0.06 차이는 띠(0.15) 안 → 그대로
    w = rule.weights(dates[2], hist)
    assert w["SPY"] == pytest.approx(0.3) and w["SHY"] == pytest.approx(0.7)
    up = Exposure("u", pd.Series([1.3], index=dates[:1])).weights(dates[0], hist)
    assert up["SSO"] == pytest.approx(0.3) and up["SPY"] == pytest.approx(0.7)
    assert Exposure("c", pd.Series([1.3], index=dates[:1]), cap=1.0).weights(dates[0], hist) == {"SPY": 1.0}   # 상한 1.0 쌍둥이
    assert quantile_to_logvol(pd.Series([-0.0475]), 1.6449).iloc[0] == pytest.approx(np.log(0.0475 / 1.6449 * np.sqrt(12)))
    slots = Slots8("p5", pd.DataFrame({"SPY": [1.0], "TLT": [0.0]}, index=dates[:1]), assets=("SPY", "TLT"))
    assert slots.weights(dates[0], pd.DataFrame({"SPY": [1.0], "TLT": [1.0], "SHY": [1.0]})) == {"SPY": 0.5, "SHY": 0.5}


def test_oracle_and_closed_rows_are_never_promoted():
    row = lambda i, fam, kind, **kw: {"id": i, "family": fam, "kind": kind, "benchmark": False, "oracle": False, "score": 0.0,  # noqa: E731
                                      "elig": {k: True for k in "123456"}, "eligible": True, "closed_at": None, **kw}
    rows = [row("BVX", "V", "rule", benchmark=True, oracle=True, score=9.0), row("R8_V3", "V", "mlp", score=0.030),
            row("R8_V2", "V", "boost", score=0.0295), row("R8_P2", "P", "pos_mlp", eligible=False, closed_at="2단계(예측력)", score=5.0)]
    p = R.promotion(rows, {r["id"]: r for r in rows})
    assert p == {"VQ": "R8_V2", "P": None}                  # 신탁 상한은 빠지고, 점수가 비슷하면 단순한 쪽, 닫힌 것은 안 올린다
    assert R.verdict({"1": True, "2": True, "3": False}) == "탈락"
    assert R.verdict({k: True for k in "1234567"}) == "후보" and R.verdict({**{k: True for k in "12345"}, "6": False, "7": True}) == "보류"


def test_missing_shelter_history_falls_back_to_bill_rate_and_tiny_train_gives_nan():
    idx, o, macro = synth()
    o = {k: v.copy() for k, v in o.items()}
    o["SHY"].iloc[:900] = np.nan                           # 대피처 ETF가 아직 없던 때
    d = W.Data.build(o, macro, idx)
    y = d.label("SPY", "excess", 21)
    assert np.isfinite(y[400:800]).all()                   # 그때도 라벨이 있다(국채 금리로 대신)
    a = W.weekly_aux(d, "SPY", d.wpos[:150])
    assert np.allclose(a["shy"][:50], 0.02 / 52)           # 연 2% 금리 → 주 0.02/52
    spec = R.Spec("T_B", "V", "boost", "합성", ({"name": "b", "groups": ("g2",), "depth": 2, "lr": 0.05, "trees": 5},))
    out = W.fit_predict(spec, dict(spec.combos[0]), d, d.vf["SPY"] + 60, d.wpos[-3:], 0, {"step": 5, "epochs": 1})
    assert np.isnan(out).all()                             # 학습 표본이 200개도 안 되면 예측을 비운다


def test_nn_regression_reaches_the_target_level():
    """목표 평균이 0에서 먼 값(로그 변동성 ≈ −2)이어도 몇 에폭 만에 그 수준을 맞힌다(목표 표준화)."""
    rng = np.random.default_rng(1)
    X = rng.standard_normal((1500, 6)).astype(np.float32)
    y = -2.0 + 0.3 * X[:, 0] + 0.05 * rng.standard_normal(1500)
    f = M.train_reg("mlp", {"widths": (8, 4), "dropout": 0.0}, X, y, np.arange(1500), 0, epochs=12)
    pred = f(X[-200:])
    assert abs(pred.mean() - y[-200:].mean()) < 0.1 and np.corrcoef(pred, y[-200:])[0, 1] > 0.8


def test_mape_of_volatility_forecast():
    assert R.mape_vol(np.log([0.10, 0.20]), np.log([0.12, 0.15])) == pytest.approx((0.2 + 0.25) / 2)
