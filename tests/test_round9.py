"""9차(계획 #116, 8차 후속) 테스트: 합성 시세·작은 모델만. 인터넷·DB 접속 없음."""
import numpy as np
import pandas as pd
import pytest

from quant.forecast import models8 as M
from quant.forecast import round8 as R8
from quant.forecast import round9 as R
from quant.forecast import walk8 as W
from quant.forecast.experiments import PLAN_ISSUE
from quant.forecast.rules8 import E_HI, E_LO, Exposure, inv_vol_matched
from quant.lab.backtest import Costs, run_backtest
from tests.test_round8 import synth


def aux_of(n=120, seed=0, shy=0.0004):
    rng = np.random.default_rng(seed)
    r = 0.002 + 0.02 * rng.standard_normal((1, n))
    return {"r": r, "shy": np.full((1, n), shy), "lev": np.full((1, n), shy + M.LEV_FEE / 52), "gain": np.zeros((1, n))}


def test_plan_and_trial_count():
    assert PLAN_ISSUE == 808 and R.N_TRIALS9 == 237 and sum(len(s.combos) for s in R.ROUND9) == 22   # 808 = 추세선 돌파(설계 #808)가 이 계획 번호를 쓴다(그 전 통합 바구니는 #701, 21차는 #556)
    assert all(c["excess"] and c["mean_pen"] == 5.0 and c["delay"] == 1 and c["ann"] for s in R.ROUND9[1:] for c in s.combos)
    assert "delay" not in R.ROUND9[0].combos[0]                 # P1은 모델을 안 바꾼다(잣대만)
    assert set(R.RULES) == {"R9_S1", "R9_S1a", "R9_S1b", "R9_N1", "R9_N2"}


def test_default_loss_equals_round8_and_fixed_loss_properties():
    a = aux_of()
    E = np.full((1, 120), 1.0)
    nr = M.net_returns(E, a["r"], a["shy"], a["lev"], a["gain"], False).reshape(-1)
    assert M.pos_loss(E, a, loss="sharpe", tax=False) == pytest.approx(-nr.mean() / (nr.std(ddof=1) + 1e-6))      # ① 기본 인자면 8차 손실
    import torch
    T = lambda v: torch.from_numpy(v.astype(np.float32))  # noqa: E731
    assert float(M.pos_loss(T(E), {k: T(v) for k, v in a.items()}, loss="sharpe", tax=False, xp=torch)) == pytest.approx(-nr.mean() / (nr.std(ddof=1) + 1e-6), rel=1e-4)
    fix = dict(loss="sharpe", tax=False, excess=True, ann=True)
    shy_only = M.pos_loss(np.zeros((1, 120)), a, **fix)
    assert abs(shy_only) < 1e-3                                                         # ② SHY만 든 경로의 초과 샤프는 0
    vals = [M.pos_loss(np.full((1, 120), e), a, **fix) for e in (0.3, 1.0)]
    assert vals[0] == pytest.approx(vals[1], rel=1e-3)                                  # ③ 고정 비중(빌리지 않는 범위)의 초과 샤프는 서로 같다
    lev = M.pos_loss(np.full((1, 120), 1.3), a, **fix)
    assert lev == pytest.approx(vals[1], abs=0.1) and lev >= vals[1] - 1e-9            # 1.3배는 빌린 돈 비용만큼만 나쁘다
    pen = [M.pos_loss(np.full((1, 120), e), a, **fix, mean_pen=5.0) for e in (0.3, 1.0)]
    assert pen[0] == pytest.approx(vals[0] + 5.0 * 0.49, rel=1e-3) and pen[0] > pen[1]  # ④ 최저 노출에 붙으면 벌점 때문에 E = 1보다 나쁘다


def test_delay_one_matches_next_day_execution_in_engine():
    idx, o, macro = synth(n=900)
    d = W.Data.build(o, macro, idx)
    w = d.wpos[10:40]
    a0, a1 = W.weekly_aux(d, "SPY", w), W.weekly_aux(d, "SPY", w, delay=1)
    c = d.close["SPY"]
    assert a0["r"][3] == pytest.approx(c[w[4]] / c[w[3]] - 1) and a1["r"][3] == pytest.approx(c[w[4] + 1] / c[w[3] + 1] - 1)   # ⑤ w+1 종가 → 다음 주 w+1 종가
    X, aux, t_end = W.position_segments(d, ["SPY", "QQQ"], 800, {"groups": ("g1", "g2"), "net": "mlp", "delay": 1}, "pos_mlp")
    assert t_end.max() + 1 <= 800 - W.EMBARGO                                         # 학습 끝도 하루 당긴다
    px = pd.DataFrame({k: v["c"] for k, v in o.items()})
    fx = pd.Series(1200.0, index=idx)
    dates = d.index[w]
    expo = pd.Series(np.where(np.arange(len(dates)) % 2, 0.5, 1.0), index=dates)       # 매주 0.5 ↔ 1.0
    zero = Costs().scaled(0.0)
    zero = type(zero)(**{**zero.__dict__, "tax_rate": 0.0})
    res = run_backtest(px, fx, Exposure("t", expo, band=0.0), str(dates[0].date()), str(dates[-1].date()), capital_krw=1e8, rebalance="W", costs=zero)
    nav = res.nav
    k = 5
    eng = nav.loc[d.index[w[k + 1] + 1]] / nav.loc[d.index[w[k] + 1]] - 1               # 엔진: w[k]에 정한 비중이 다음 거래일 종가부터
    mine = expo.iloc[k] * a1["r"][k] + (1 - expo.iloc[k]) * a1["shy"][k]
    assert eng == pytest.approx(mine, abs=2e-4)


def test_inv_vol_matched_no_peeking_and_mean_one():
    idx, o, _ = synth(n=3000)
    spy = o["SPY"]["c"]
    dates = idx[::5]
    a = inv_vol_matched(spy, 21, dates, start="1998-01-01")
    spy2 = spy.copy()
    cut = 2000
    spy2.iloc[cut + 1:] *= np.linspace(1, 3, len(spy2) - cut - 1)
    b = inv_vol_matched(spy2, 21, dates, start="1998-01-01")
    keep = dates <= idx[cut]
    pd.testing.assert_series_equal(a[keep], b[keep])                                   # ⑥ 미래 가격을 바꿔도 오늘 값은 같다
    assert (a.iloc[:40] == 1.0).all() and a.min() >= E_LO and a.max() <= 1.5           # 252일이 쌓이기 전은 1
    assert 0.85 < a.iloc[60:].mean() < 1.1                                             # 긴 시세에서 평균은 1 근처


def test_gates_and_promotion_rules():
    idx, o, macro = synth(n=2600)
    d = W.Data.build(o, macro, idx)
    fr = R.Frame9(d)
    dates = fr.dates[fr.dates >= pd.Timestamp("2004-01-01")]
    flat = pd.DataFrame({i: 0.7 for i in range(5)}, index=dates).assign(_combo="c")    # 늘 E = 1.0 → S&P와 같은 초과 샤프
    spec = R.ROUND9[1]
    g = R.gate_pred9(spec, {"preds": flat}, fr, "dev")
    assert not g["pass"] and g["expo_sd"] < 0.05 and abs(g["gain"]) < 1e-9             # 안 움직이면 관문을 못 넘는다
    low = pd.DataFrame({i: 0.0 for i in range(5)}, index=dates).assign(_combo="c")     # 최저 노출에 붙음
    g2 = R.gate_pred9(spec, {"preds": low}, fr, "dev")
    assert g2["stuck"] and not g2["pass"]
    assert R.metric9(spec, fr)(low[0]) > R.metric9(spec, fr)(flat[0]) + 2.0            # 조합 고르기에도 평균 노출 벌점
    assert R.metric9(R.ROUND9[0], fr)(low[0]) == pytest.approx(-R.xsharpe(fr, R.to_expo(low[0])))      # 부스팅(P1)은 벌점 없음
    row = lambda i, fam, kind, score, **kw: {"id": i, "family": fam, "kind": kind, "benchmark": False, "eligible": True, "score": score, **kw}  # noqa: E731
    rows = [row("R9_P1", "P", "boostp", 0.010), row("R9_P3", "P", "pos_seq", 0.0115), row("R9_S1a", "S", "rule", 0.9), row("R9_N1", "N", "rule", 0.02),
            row("R9_N2", "N", "rule", 0.03, eligible=False), row("BV0", "S", "rule", 9.0, benchmark=True)]
    assert R.promotion9(rows) == {"P": "R9_P1", "규칙": "R9_N1"}                       # 점수 차 0.2%p 미만이면 단순한 쪽, 이웃·기준선·자격 미달은 안 올린다
    bt = lambda c: {"bt": {"c1t1": {"liq_cagr": c}}}  # noqa: E731
    by = {"BV0": bt(0.060), "R9_S1": {**bt(0.066), "struct": {"pass": True}}, "R9_S1a": bt(0.064), "R9_N1": {"struct": {"pass": False}}, "R9_N2": {"struct": {"pass": False}},
          "R9_P2": {"gate1": True, "struct": {"pass": False}}, "R9_P3": {"gate1": False, "struct": {"pass": True}}, "R9_P4": {"error": "x"}}
    c = R.conclusions(by)
    assert c["가설 4(느린 규칙)"].startswith("'V6는 우연'") and "닫는다" in c["가설 3(구조)"] and c["가설 1(직접 포지션 학습)"].startswith("판정 불가")
    by["R9_S1a"], by["R9_P4"] = bt(0.066), {"gate1": False, "struct": {"pass": False}}
    c = R.conclusions(by)
    assert c["가설 4(느린 규칙)"].startswith("인정") and "닫는다" in c["가설 1(직접 포지션 학습)"]


def test_structure_gate_rejects_fixed_sixty_percent_and_aggregate_runs():
    idx, o, macro = synth(n=5300, codes=("SPY", "QQQ", "SHY", "SSO"))
    d = W.Data.build(o, macro, idx)
    px = pd.DataFrame({k: v["c"] for k, v in o.items()})
    fx = pd.Series(1200.0, index=idx)
    B = R8.Bench(px, fx, "dev", None)
    dates = d.index[d.wpos]
    mk = lambda tax: B.measure(lambda: Exposure("f", pd.Series(0.6, index=dates)), 1.0, tax)  # noqa: E731
    s = R.gate_struct(B, {"c1t0": mk(False), "c1t1": mk(True)}, "dev", E_HI, True)
    assert not s["pass"] and abs(s["alpha"]) < 0.01 and s["expo_mean"] == pytest.approx(0.6, abs=0.2)      # ⑦ 주식 60% 고정은 알파 0 → 통과 못 함
    old = R.ROUND9
    tiny = [R8.Spec("R9_P1", "P", "boostp", "합성", ({"name": "b", "h": 21, "groups": ("g1", "g2"), "depth": 2, "lr": 0.1, "trees": 5},)),
            R8.Spec("R9_P2", "P", "pos_mlp", "합성", ({"name": "m", "groups": ("g1", "g2"), "net": "mlp", "kw": {"widths": (4,), "dropout": 0.0}, "loss": "sharpe", "tax": False,
                                                      "excess": True, "mean_pen": 5.0, "ann": True, "delay": 1},))]
    st = W.MemStore()
    R.ROUND9, R.BY_ID = tiny, {x.id: x for x in tiny}
    try:
        for sp in tiny[:1]:
            W.train_exp(sp, d, st, W.DEV_YEARS, "2017-12-31", version=W.pred_version(), log=lambda s: None)
        res = R.aggregate9(d, st, px, fx, period="dev", div=None, sso_ok=True, log=lambda s: None)
    finally:
        R.ROUND9, R.BY_ID = old, {x.id: x for x in old}
    by = {r["id"]: r for r in res["rows"]}
    assert {"BV0", "BP0", "R9_S1", "R9_S1a", "R9_S1b", "R9_N1", "R9_N2", "R9_P1", "R9_P2"} <= set(by)
    assert "예측 없음" in by["R9_P2"]["error"] and "pred" in by["R9_P1"] and "closed_at" in by["R9_P1"] and "cap1" in by["R9_S1"]["bt"]
    assert 0.8 < by["R9_N1"]["struct"]["expo_mean"] < 1.2 and by["R9_N1"]["struct"]["expo_mean"] > by["BV0"]["struct"]["expo_mean"] - 0.3
    assert set(res["promote"]) == {"P", "규칙"} and "가설 3(구조)" in res["conclusions"] and res["n_trials"] == 237
    md = R.table9(R8.strip(res), "dev", 116, {"pass": True, "spy_first": "1998", "vix_first": "1998"}, {})
    assert "2단계 구조" in md and "R9_N2" in md
