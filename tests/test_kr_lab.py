"""한국 종목 순위 엔진 테스트: 합성 시세·가짜 종목만."""
import numpy as np
import pandas as pd
import pytest

from quant.kr import experiments as E
from quant.kr import lab as L
from quant.kr import panel as P

QUIET = lambda s: None  # noqa: E731
FILINGS = [("2019-12-31", "2020-03-20"), ("2020-03-31", "2020-05-15"), ("2020-06-30", "2020-08-14"), ("2020-09-30", "2020-11-13"),
           ("2020-12-31", "2021-03-19"), ("2021-03-31", "2021-05-14"), ("2021-06-30", "2021-08-13"), ("2021-09-30", "2021-11-12"),
           ("2021-12-31", "2022-03-18"), ("2022-03-31", "2022-05-13")]


def synth(n_codes=80, n_days=560, seed=5):
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range("2020-01-02", periods=n_days)
    quality = rng.standard_normal(n_codes)                      # 숨은 '좋은 회사' 점수 → 수익과 재무에 같이 드러난다
    rows = []
    for j in range(n_codes):
        code = f"T{j:04d}0"
        r = 0.0004 * quality[j] + 0.02 * rng.standard_normal(n_days)
        close = 10000 * np.exp(np.cumsum(r))
        last = n_days if j else 300                              # 첫 종목은 중간에 사라진다
        for i in range(last):
            rows.append((dates[i], code, f"가짜종목{j}", "KOSPI" if j % 2 else "KOSDAQ", close[i], close[i] * 1.01, close[i] * 0.99, np.exp(r[i]) - 1, 5e9,
                         3e11 * (1 + j / n_codes)))
    px = pd.DataFrame(rows, columns=["date", "code", "name", "market", "close", "high", "low", "ret", "value", "mcap"])
    fund = []
    for j in range(n_codes):
        for q, (pe, filed) in enumerate(FILINGS):
            end = pd.Timestamp(pe)
            for c, v in (("revenue", 1e10), ("op_income", 1e9 * (1 + 0.3 * quality[j]) * (1 + 0.05 * q)), ("net_income", 8e8 * (1 + 0.3 * quality[j]))):
                fund.append((f"T{j:04d}0", c, pd.Timestamp(filed), end - pd.DateOffset(days=90), end, v, f"{end.year}Q{end.quarter}"))
            fund.append((f"T{j:04d}0", "equity", pd.Timestamp(filed), pd.NaT, end, 2e11, f"{end.year}Q{end.quarter}"))
            fund.append((f"T{j:04d}0", "assets", pd.Timestamp(filed), pd.NaT, end, 4e11, f"{end.year}Q{end.quarter}"))
    fund = pd.DataFrame(fund, columns=["code", "concept", "filed_date", "period_start", "period_end", "value", "fiscal_period"])
    corp = pd.DataFrame({"code": [f"T{j:04d}0" for j in range(n_codes)], "induty_code": [f"{20 + j % 4}110" for j in range(n_codes)]})
    return px, fund, corp, quality


def dataset(px, fund, corp, **kw):
    p = P.Panel.build(px)
    return p, L.build(p, fund, corp, None, None, start="2021-01-01", end="2030-12-31", min_mcap=1e11, min_value=1e9, log=QUIET, **kw)


def test_common_stock_filter():
    s = P.is_common(pd.Series(["TEST010", "TEST015", "TEST020"]), pd.Series(["가짜종목A", "가짜종목A우", "가짜제1호스팩"]))
    assert list(s) == [True, False, False]


def test_fundamentals_use_filing_date_only():
    px, fund, corp, _ = synth(n_codes=6)
    a = P.fund_asof(fund, pd.Timestamp("2020-08-14"))           # 2분기 보고서 접수 당일(8-14)에는 아직 쓰지 않는다
    b = P.fund_asof(fund, pd.Timestamp("2020-08-15"))
    assert a["op_income_q"].iloc[0] != b["op_income_q"].iloc[0]  # 접수일이 돼야 새 분기가 보인다
    assert a["op_income_ttm"].isna().all() or (a["op_income_ttm"] != b["op_income_ttm"]).all()


def test_q4_is_annual_minus_nine_months_and_known_only_at_annual_filing():
    rows = [("TEST010", "op_income", pd.Timestamp("2021-11-12"), pd.Timestamp("2021-01-01"), pd.Timestamp("2021-09-30"), 70.0, "2021Q3"),   # 3분기 누적
            ("TEST010", "op_income", pd.Timestamp("2022-03-18"), pd.Timestamp("2021-01-01"), pd.Timestamp("2021-12-31"), 100.0, "2021FY"),
            ("TEST010", "op_income", pd.Timestamp("2022-03-18"), pd.Timestamp("2021-01-01"), pd.Timestamp("2021-09-30"), 70.0, "2021Q3")]
    f = pd.DataFrame(rows, columns=["code", "concept", "filed_date", "period_start", "period_end", "value", "fiscal_period"])
    q4 = P.add_q4(f)
    q4 = q4[q4["fiscal_period"] == "2021Q4"]
    assert len(q4) == 1 and q4["value"].iloc[0] == pytest.approx(30.0)
    assert q4["filed_date"].iloc[0] == pd.Timestamp("2022-03-18") and (q4["period_end"] - q4["period_start"]).dt.days.iloc[0] < 100


def test_features_and_scores_do_not_change_when_future_prices_change():
    px, fund, corp, _ = synth(n_codes=60)
    p = P.Panel.build(px)
    t = p.month_ends()[18]
    px2 = px.copy()
    px2.loc[px2["date"] > t, ["ret", "close"]] *= 1.5
    p2 = P.Panel.build(px2)
    codes = P.universe(p, t, min_mcap=1e11, min_value=1e9)
    assert len(codes) > 40 and list(codes) == list(P.universe(p2, t, min_mcap=1e11, min_value=1e9))
    pd.testing.assert_frame_equal(P.price_features(p, t, codes), P.price_features(p2, t, codes))
    r = P.rank01(P.add_sector(pd.concat([P.price_features(p, t, codes), P.fund_features(p, fund, t, codes)], axis=1), P.sector_of(corp, codes)))
    assert r.select_dtypes("number").min().min() >= 0 and r.select_dtypes("number").max().max() <= 1 and "s_f_roe" in r and "sector" in r
    exp = {"kind": "ridge", "groups": ("P", "F", "S"), "min_months": 4}
    d1, d2 = L.build(p, fund, corp, None, None, start="2021-01-01", end="2030-12-31", min_mcap=1e11, min_value=1e9, log=QUIET), None
    cut = px[px["date"] <= p.dates[p.dates.get_loc(t) + 1]]      # t 다음 거래일 뒤 시세를 통째로 지워도
    d2 = L.build(P.Panel.build(cut), fund[fund["filed_date"] <= t], corp, None, None, start="2021-01-01", end="2030-12-31", min_mcap=1e11, min_value=1e9, log=QUIET)
    s1, s2 = L.walk(d1, exp, log=QUIET), L.walk(d2, exp, log=QUIET)
    assert t in s1 and t in s2
    pd.testing.assert_series_equal(s1[t]["score"], s2[t]["score"], rtol=1e-6)      # t의 점수는 그대로다


def test_forward_return_starts_next_day_and_marks_vanished_stock():
    px, fund, corp, _ = synth(n_codes=60)
    p = P.Panel.build(px)
    me = p.month_ends()
    t, t1 = me[5], me[6]
    codes = p.codes[:5]
    f = P.forward_return(p, t, t1, codes)
    i, j = p.dates.get_loc(t) + 1, p.dates.get_loc(t1) + 1
    assert f.iloc[1] == pytest.approx(p.adj[codes[1]].iloc[j] / p.adj[codes[1]].iloc[i] - 1)      # 신호 다음 날 종가 → 다음 신호 다음 날 종가
    k = next(x for x in range(len(me) - 1) if me[x] <= p.dates[299] < me[x + 1])                   # 첫 종목이 사라지는 달
    gone = P.forward_return(p, me[k], me[k + 1], p.codes[:1], gone_loss=0.5).iloc[0]
    keep = P.forward_return(p, me[k], me[k + 1], p.codes[:1], gone_loss=0.0).iloc[0]
    assert (1 + gone) == pytest.approx((1 + keep) * 0.5)
    mk5, mk0 = L.market(p, list(me[:-1]), 0.5), L.market(p, list(me[:-1]), 0.0)
    c = p.codes[0]
    assert (1 + mk5.R.loc[me[k], c]) == pytest.approx((1 + mk0.R.loc[me[k], c]) * 0.5)             # 달 행렬도 같은 손실을 넣는다
    assert bool(mk5.dead.loc[me[k + 2], c]) and not bool(mk5.dead.loc[me[k], c])


def test_walk_trains_only_on_finished_labels():
    px, fund, corp, _ = synth()
    p, ds = dataset(px, fund, corp)
    seen, orig = [], L.fit_model

    def spy(kind, Xtr, ytr, tix, cfg, seed):
        seen.append(int(tix.max()) + 1)
        return orig(kind, Xtr, ytr, tix, cfg, seed)
    L.fit_model = spy
    try:
        s1 = L.walk(ds, {"kind": "ridge", "groups": ("P", "F", "S"), "retrain": 100, "min_months": 4}, log=QUIET)
        k1, n1 = ds.dates.index(min(s1)), seen[0]
        seen.clear()
        s3 = L.walk(ds, {"kind": "ridge", "groups": ("P",), "retrain": 100, "min_months": 4, "horizon": 3}, log=QUIET)
        k3, n3 = ds.dates.index(min(s3)), seen[0]
    finally:
        L.fit_model = orig
    assert n1 == k1 - 1                                          # 1개월 라벨: 신호 달 k의 모델은 k−2번째 달까지
    assert n3 == k3 - 3                                          # 3개월 라벨: k−4번째 달까지
    assert list(s1[min(s1)].columns) == ["score", "s0"]


def market_toy():
    me = list(pd.to_datetime(["2021-01-29", "2021-02-26", "2021-03-31"]))
    codes = ["TEST01", "TEST02", "TEST03", "TEST04"]
    f = lambda v: pd.DataFrame(v, index=me, columns=codes)  # noqa: E731
    R = f([[0.10, 0.0, 0.0, 0.0], [0.0, -0.30, 0.0, 0.0], [0.0, 0.0, 0.0, 0.0]])
    yes = f(np.ones((3, 4), dtype=bool))
    return L.Market(me, R, yes.copy(), yes.copy(), f(np.zeros((3, 4), dtype=bool)), f(np.ones((3, 4)))), me, codes


def sc(me, codes, order):
    return {t: pd.DataFrame({"score": [o.index(c) * -1.0 for c in codes]}, index=codes) for t, o in zip(me, order)}


def test_limit_up_cannot_buy_and_limit_down_or_halt_cannot_sell():
    mk, me, codes = market_toy()
    a, b, c, d = codes
    mk.can_buy.loc[me[0], a] = False                             # 1위가 상한가로 끝남 → 못 산다(그 칸은 현금)
    mk.can_sell.loc[me[1], b] = False                            # 들고 있던 종목이 하한가·거래정지 → 못 판다(계속 든다)
    r = L.basket(sc(me, codes, [[a, b, c, d], [c, d, a, b], [c, d, a, b]]), mk, top=2, keep=2)
    assert r["fail_buy"].iloc[0] == 1 and r["held"].iloc[0] == 1 and r["gross"].iloc[0] == pytest.approx(0.0)   # a의 +10%는 못 먹는다
    assert r["stuck"].iloc[1] == 1 and r["gross"].iloc[1] == pytest.approx(-0.30 / 2)                        # b의 −30%를 그대로 맞는다
    assert r["net"].iloc[1] < r["gross"].iloc[1] and r["turn"].iloc[1] == pytest.approx(0.5)                 # 칸이 하나뿐이라 c만 산다
    mk.dead.loc[me[2], b] = True
    r2 = L.basket(sc(me, codes, [[a, b, c, d], [c, d, a, b], [c, d, a, b]]), mk, top=2, keep=2)
    assert r2["held"].iloc[2] == 2 and r2["stuck"].iloc[2] == 0  # 사라진 종목은 바구니에서 빠진다(손실은 그 전 달 수익에 들어 있다)


def test_keep_rule_cost_lag_and_third_rotation():
    px, fund, corp, _ = synth()
    p, ds = dataset(px, fund, corp)
    mk = L.market(p, ds.dates)
    rule = L.walk(ds, {"kind": "rule", "spec": {"p_r1m": -1}}, log=QUIET)
    hi, lo = L.basket(rule, mk, top=10, keep=10), L.basket(rule, mk, top=10, keep=30)
    assert lo["turn"].mean() < hi["turn"].mean() and len(lo) == len(hi) == len(mk.me)       # 계속 들기 규칙은 회전율을 줄인다
    c2 = L.basket(rule, mk, top=10, keep=10, cost_mult=2.0)
    assert (c2["net"] <= hi["net"] + 1e-12).all() and (hi["net"] <= hi["gross"] + 1e-12).all()
    assert len(L.basket(rule, mk, top=10, keep=10, lag=1)) == len(hi) - 1                   # 한 달 늦게: 첫 달은 점수가 없다
    th = L.basket(rule, mk, top=9, keep=18, third=True)
    assert th["turn"].iloc[3:].max() <= 3 / 9 + 1e-9 and th["held"].iloc[3:].max() <= 9     # 매달 1/3만 바꾼다
    univ = {t: ds.X[t].index for t in ds.dates}
    eq, cap = L.bench_eq(univ, mk), L.bench_cap(univ, mk)
    assert len(eq) == len(cap) == len(mk.me) and eq.notna().all()
    rnd = L.random_baskets({t: univ[t] for t in mk.me}, mk, n=5, top=10, keep=20)
    assert len(rnd) == 5 and np.isfinite(rnd).all()
    large = {t: univ[t][:20] for t in ds.dates}
    assert L.basket(rule, mk, top=10, keep=20, allowed=large)["held"].max() <= 10


def test_planted_signal_is_found_and_judged():
    px, fund, corp, _ = synth()
    p, ds = dataset(px, fund, corp)
    mk = L.market(p, ds.dates)
    rule = L.walk(ds, {"kind": "rule", "spec": {"f_roe": 1, "f_g_op": 1}}, log=QUIET)
    ic = L.ic_table(rule, mk)
    assert ic["ic"].mean() > 0.02 and {"top_all", "spread"} <= set(ic.columns)      # 심어 둔 '좋은 회사' 신호를 재무 규칙이 찾는다
    fam = L.walk(ds, {"kind": "family", "families": [{"f_roe": 1}, {"p_r1m": -1}]}, log=QUIET)
    t = ds.dates[0]
    assert fam[t]["score"].equals((L.rule_score(ds.X[t], {"f_roe": 1}) + L.rule_score(ds.X[t], {"p_r1m": -1})) / 2)
    assert L.rule_score(ds.X[t], {"p_r1m": -1}).equals(1 - ds.X[t]["p_r1m"])


def test_round_cuts_prices_after_period_and_reports_without_codes():
    px, fund, corp, _ = synth(n_days=700)
    old = dict(E.PERIODS), E.START, dict(E.UNIV), dict(E.LARGE)
    E.PERIODS["dev"] = ("2021-01-01", "2022-03-31", "2022-05")
    E.UNIV, E.LARGE = {"min_mcap": 1e11, "min_value": 1e9}, {"min_mcap": 4e11, "min_value": 1e9}
    try:
        res = E.run_round(px.copy(), fund, corp, None, period="dev", ids={"K1_R1", "K1_R4", "K1_L1"}, sha="test", log=QUIET)
    finally:
        E.PERIODS.clear(); E.PERIODS.update(old[0]); E.UNIV, E.LARGE = old[2], old[3]
    cut = E.cut_date(pd.DatetimeIndex(sorted(px["date"].unique())), "2022-05")
    assert res["json"]["meta"]["data_cut"] == str(cut.date()) and cut < px["date"].max()        # 구간 뒤 시세는 읽지 않는다
    rows = {r["id"]: r for r in res["json"]["rows"]}
    assert set(rows) == {"K1_R1", "K1_R4", "K1_L1"} and "m" in rows["K1_R1"] and rows["K1_R1"]["stage"]
    assert rows["K1_R1"]["m"]["months"] >= 12 and set(rows["K1_R1"]["elig"]) == set("1234567")
    assert "가짜종목" not in res["md"] and "T0001" not in res["md"] and "T0001" not in str(res["json"])   # 종목 이름·코드는 남기지 않는다
    assert all(set(df.columns) >= {"net", "eq", "cap"} for df in res["frames"].values())


def test_experiment_table_matches_plan():
    assert len(E.EXPS) == 15 and sum(len(v) for v in E.ABLATE.values()) == 12
    assert E.PLAN_ISSUE == 341            # lab-kr 워크플로가 여기서 읽는 '지금 도는 라운드'의 설계 Issue (18차: 국내 6개 업종 F·국내 ETF 좌수 K)
    assert E.N_TRIALS == 232 and (E.TOP, E.KEEP, E.GONE) == (30, 60, 0.5)
    assert E.BY_ID["K1_H3"]["horizon"] == 3 and E.BY_ID["K1_H3"]["third"] and E.BY_ID["K1_B2"]["sector"]
    assert (L.FEE, L.SLIP, L.SELL_TAX) == (0.00015, 0.0015, 0.0020)


def test_judges():
    m = {"ic": 0.03, "ic_t": 2.5, "top_all": 0.004, "spread": 0.01, "months": 40, "basket": {"cagr": 0.15, "mdd": -0.2, "turn": 0.3, "fail_buy": 0, "stuck": 0},
         "eq": {"cagr": 0.08, "mdd": -0.25}, "excess": {"mean": 0.005, "t": 2.4, "mean_2x": 0.003, "gross_mean": 0.007}, "alpha": {"alpha": 0.004, "t": 2.0},
         "above_rnd95": True, "halves": [0.004, 0.006], "drop_best3": 0.001, "lag1": 0.003, "gone100": 0.004, "neighbors": {"top20": 0.004, "top50": 0.003, "large": -0.001}}
    j = E.judge_dev({"kind": "rule", "needs": "P"}, m, True)
    assert j["eligible"] and j["stage"] == "자격 충족" and not j["fails"]
    j2 = E.judge_dev({"kind": "rule", "needs": "P"}, {**m, "ic_t": 1.2}, True)
    assert j2["stage"] == "1단계(예측력)" and not j2["eligible"] and any("①" in w for w in j2["why"])
    j3 = E.judge_dev({"kind": "rule", "needs": "P"}, {**m, "excess": {**m["excess"], "mean": -0.001}}, True)
    assert j3["stage"] == "2단계(비용)" and any("③" in w for w in j3["why"])
    j4 = E.judge_dev({"kind": "boost", "needs": "FS"}, {**m, "seeds_same": 3}, True)
    assert j4["stage"] == "1단계(예측력)"                          # 씨앗 5개 중 4개 미만이 같은 방향
    j5 = E.judge_dev({"kind": "rule", "needs": "P"}, {**m, "lag1": -0.001}, True)
    assert j5["stage"] == "3단계(자격)" and j5["fails"] == ["6"]
    rows = [{"id": "K1_R8", "g": "R", "eligible": True, "m": {"excess": {"t": 2.2}}, "common": {"t": 2.6}},
            {"id": "K1_R1", "g": "R", "eligible": True, "m": {"excess": {"t": 2.9}}, "common": {"t": 2.0}},
            {"id": "K1_L2", "g": "L", "eligible": True, "m": {"excess": {"t": 2.5}}, "common": {"t": 2.5}},
            {"id": "K1_B1", "g": "B", "eligible": True, "m": {"excess": {"t": 3.0}}, "common": {"t": 3.0}}]
    assert E.promote(rows) == {"R": "K1_R1", "L": None, "B": "K1_B1"}   # 릿지는 복합 규칙(공통 창 t 2.6)을 못 넘어 올리지 않는다


def test_stats_tstat_dsr():
    r = pd.Series([0.1, -0.05, 0.02, 0.03, -0.2, 0.1])
    s = L.stats(r)
    assert s["months"] == 6 and s["mdd"] == pytest.approx(0.95 * 1.02 * 1.03 * 0.8 - 1)   # 첫 달 고점(1.1) 대비
    e = L.excess_t(r + 0.01, r)
    assert e["mean"] is None or e["mean"] == pytest.approx(0.01)
    x = pd.Series(np.random.default_rng(0).normal(0.01, 0.02, 48))
    assert L.tstat(x) > 2 and L.tstat(x, 2) == pytest.approx(L.tstat(x), rel=0.5)
    assert L.dsr_monthly(x, 232, 0.01) < L.dsr_monthly(x, 27, 0.01) <= 1                  # 시도가 많을수록 깎인다


def test_macro_groups_sector_category_and_sp_benchmark():
    from quant.kr.run import sp_holding_returns
    px, fund, corp, _ = synth(n_codes=70)
    p = P.Panel.build(px)
    rng = np.random.default_rng(1)
    lev = pd.DataFrame({"oil": 70 * np.exp(np.cumsum(0.01 * rng.standard_normal(len(p.dates)))), "fx": 1200 * np.exp(np.cumsum(0.003 * rng.standard_normal(len(p.dates)))),
                        "us10y": 2 + np.cumsum(0.02 * rng.standard_normal(len(p.dates)))}, index=p.dates)
    chg = pd.DataFrame({"oil": lev["oil"].pct_change(21), "vix": 20.0}, index=p.dates)
    ds = L.build(p, fund, corp, chg, lev, start="2021-01-01", end="2030-12-31", min_mcap=1e11, min_value=1e9, log=QUIET)
    t = ds.dates[3]
    X = ds.X[t]
    assert {"x_oil", "x_fx", "x_us10y", "x_sum", "m_oil", "m_vix", "sector_id"} <= set(X.columns) and X["m_vix"].nunique() == 1
    lev2 = lev.copy()
    lev2.loc[lev2.index > t] *= 3                                # 신호일 뒤 거시 값이 바뀌어도 민감도는 그대로
    codes = X.index
    pd.testing.assert_frame_equal(P.macro_sensitivity(p, lev, t, codes), P.macro_sensitivity(p, lev2, t, codes))
    s = L.walk(ds, {"kind": "boost", "groups": ("P", "M"), "sector": True, "cfg": {"trees": 10}, "min_months": 4, "retrain": 100}, seeds=(0, 1), log=QUIET)
    assert list(s[max(s)].columns) == ["score", "s0", "s1"]
    spy = pd.Series(np.linspace(100, 200, len(p.dates)), index=p.dates)
    me = list(p.month_ends())
    r = sp_holding_returns(spy, p, me)
    i, j = p.dates.get_loc(me[2]) + 1, p.dates.get_loc(me[3]) + 1
    assert me[-1] not in r.index and r[me[2]] == pytest.approx(spy.iloc[j] / spy.iloc[i] - 1)


def test_decile_profile_orders_low_to_high():
    mk, me, codes = market_toy()
    codes = [f"TEST{i:02d}" for i in range(60)]
    R = pd.DataFrame([np.linspace(-0.1, 0.1, 60)] * 3, index=me, columns=codes)
    mk = L.Market(me, R, R > -9, R > -9, R > 9, R * 0 + 1)
    s = {t: pd.DataFrame({"score": np.arange(60.0)}, index=codes) for t in me}
    d = L.decile_profile(s, mk)
    assert len(d) == 10 and d[0] < 0 < d[-1] and d == sorted(d) and abs(sum(d)) < 1e-9


def test_targets_screen_and_exclusion_portfolio():
    y = pd.Series(np.arange(10.0), index=[f"TEST{i:02d}" for i in range(10)])
    assert L.target(y, "top20").sum() == 3 and L.target(y, "floor30").min() == pytest.approx(0.3) and L.target(y).max() == 1.0
    pick, screen = pd.Series(np.arange(10.0)[::-1], index=y.index), y
    sc2 = L.screened(pick, screen, 0.3)
    assert sc2.isna().sum() == 3 and sc2.idxmax() == "TEST03"            # 거르기 하위 30%(00~02)는 고르기 1위여도 빠진다
    me = list(pd.to_datetime(["2021-01-29", "2021-02-26", "2021-03-31"]))
    codes = list(y.index)
    R = pd.DataFrame([[-0.2, -0.1] + [0.01] * 8] * 3, index=me, columns=codes)
    yes = pd.DataFrame(True, index=me, columns=codes)
    mk = L.Market(me, R, yes.copy(), yes.copy(), ~yes, pd.DataFrame([np.arange(1.0, 11.0)] * 3, index=me, columns=codes))
    s = {t: pd.DataFrame({"score": y}) for t in me}
    ex = L.exclusion(s, mk, drop=0.2)
    assert (ex["held"] == 8).all() and ex["gross"].iloc[0] == pytest.approx(0.01) and ex["turn"].iloc[1] == 0 and ex["net"].iloc[1] == pytest.approx(0.01)
    cap = L.exclusion(s, mk, drop=0.2, weight="cap")
    assert cap["gross"].iloc[0] == pytest.approx(0.01)
    s[me[1]] = pd.DataFrame({"score": y.iloc[::-1].to_numpy()}, index=codes)   # 둘째 달: 순서가 뒤집힌다 → 08·09가 빠지고 00·01이 들어온다
    mk.can_sell.loc[me[1], "TEST09"] = False
    ex2 = L.exclusion(s, mk, drop=0.2)
    assert ex2["held"].iloc[1] == 9 and ex2["stuck"].iloc[1] == 1 and ex2["net"].iloc[1] < ex2["gross"].iloc[1]
    b = L.basket({t: pd.DataFrame({"score": sc2}) for t in me}, mk, top=9, keep=9)
    assert b["held"].max() == 7                                          # 점수 없는 종목은 칸이 남아도 사지 않는다
    px, fund, corp, _ = synth()
    p, ds = dataset(px, fund, corp)
    r1, r2 = L.walk(ds, {"kind": "rule", "spec": {"p_vol3m": -1}}, log=QUIET), L.walk(ds, {"kind": "rule", "spec": {"f_roe": 1}}, log=QUIET)
    two = L.walk(ds, {"kind": "two", "screen_scores": r1, "pick_scores": r2, "drop": 0.3}, log=QUIET)
    t = ds.dates[2]
    assert two[t]["score"].isna().mean() == pytest.approx(0.3, abs=0.02)
    m = L.walk(ds, {"kind": "ridge", "groups": ("P",), "min_months": 4, "target": "top20"}, log=QUIET)
    assert len(m) > 3


def test_rebalance_cost_and_no_peek_at_stocks_about_to_vanish():
    assert L.drift_cost(pd.Series([0.0, 0.0]), 0.0, 2, 2, 0.01) == 0.0
    assert L.drift_cost(pd.Series([0.2, 0.0]), 0.1, 2, 2, 0.01) == pytest.approx((abs(0.6 / 1.1 - 0.5) + abs(0.5 / 1.1 - 0.5)) * 0.01)
    mk, me, codes = market_toy()
    a, b, c, d = codes
    mk.dead.loc[me[0], a] = True                                 # a는 체결일부터 영영 거래가 없다 — 신호일에는 알 수 없다
    mk.can_buy.loc[me[0], a] = False
    order = [[a, b, c, d]] * 3
    r = L.basket(sc(me, codes, order), mk, top=2, keep=2)
    assert r["fail_buy"].iloc[0] == 1 and r["held"].iloc[0] == 1  # 미리 빼고 다음 순위를 사지 않는다: 그 칸은 현금
    mk2, _, _ = market_toy()
    with_cost, without = L.basket(sc(me, codes, order), mk2, top=2, keep=2), L.basket(sc(me, codes, order), mk2, top=2, keep=2, rebal=False)
    assert with_cost["net"].iloc[1] < without["net"].iloc[1] and with_cost["net"].iloc[0] == without["net"].iloc[0]   # a가 +10% 올라 비중이 벌어졌다


def test_round2_engine_trade_months_filing_day_and_gone_mask():
    px, fund, corp, _ = synth()
    p, ds = dataset(px, fund, corp)
    mk = L.market(p, ds.dates)
    rule = L.walk(ds, {"kind": "rule", "spec": {"p_r1m": -1}}, log=QUIET)
    q = L.basket(rule, mk, top=10, keep=10, trade_months=(3, 5, 8, 11))
    off = q[[t.month not in (3, 5, 8, 11) for t in q.index]].iloc[1:]
    assert (off["turn"] == 0).all() and (off["net"] == off["gross"]).all() and q["turn"].iloc[0] == 1.0      # 교체 달이 아니면 매매 0(첫 달만 바구니를 만든다)
    assert q[[t.month in (3, 5, 8, 11) for t in q.index]]["turn"].sum() > 0
    a = P.fund_asof(fund, pd.Timestamp("2020-08-14"))            # 접수 당일은 쓰지 않는다(M3)
    assert (a["last_filed"] < pd.Timestamp("2020-08-14")).all()
    i = 290                                                      # 첫 종목은 300번째 날부터 거래가 없다
    g = P.gone_mask(p, i, 310)
    assert bool(g[p.codes[0]]) and g.sum() == 1
    assert not P.gone_mask(p, i, len(p.dates) - 5).any()         # 자료 끝 20일 안은 아직 모른다
    d = L.down_capture(pd.Series([0.01, -0.01, 0.02]), pd.Series([0.02, -0.03, -0.01]))
    assert d["months"] == 2 and d["mean"] == pytest.approx(0.005) and d["base"] == pytest.approx(-0.02)


def test_round2_mix_judges_and_promotion():
    from quant.kr import experiments2 as E2
    idx = pd.date_range("2021-01-31", periods=24, freq="ME")
    flat = E2.mix_sp(pd.Series(0.0, index=idx), pd.Series(0.0, index=idx))
    assert flat["tax"] == 0 and flat["after_tax_cagr"] < 0 and flat["mdd"] > -0.01          # 수익 0이면 세금 0, 비용만큼만 줄어든다
    small = E2.mix_sp(pd.Series(0.0, index=idx), pd.Series(0.0005, index=idx), w=1.0)        # 1억 × 약 1.2% = 공제(250만) 아래
    assert small["tax"] == 0
    big = E2.mix_sp(pd.Series(0.0, index=idx), pd.Series(0.02, index=idx), w=1.0)
    assert big["tax"] > 0 and big["after_tax_cagr"] < 1.02 ** 12 - 1
    assert E2.judge_mix({"after_tax_cagr": 0.10, "mdd": -0.10}, {"after_tax_cagr": 0.105, "mdd": -0.14})["pass"]
    assert not E2.judge_mix({"after_tax_cagr": 0.08, "mdd": -0.10}, {"after_tax_cagr": 0.105, "mdd": -0.14})["pass"]
    m = {"months": 12, "excess": {"mean": 0.004, "mean_2x": 0.003, "win": 8, "t": 1.2}, "basket": {"mdd": -0.10}, "base": {"mdd": -0.12}, "down": {"mean": -0.02, "base": -0.03}}
    assert E2.judge_valid({"id": "K2_C2"}, m, None)["name"] == "장부 후보"              # 검증 12달의 숫자만 받는다(개발 숫자는 들어갈 자리가 없다)
    assert not E2.judge_valid({"id": "K2_C2"}, {**m, "excess": {**m["excess"], "win": 6}}, None)["pass"]
    eff = {"diff": -0.001, "mdd_diff": 0.01}
    assert E2.judge_valid({"id": "K2_S1", "pair": "BR6"}, m, eff)["pass"] and not E2.judge_valid({"id": "K2_S1", "pair": "BR6"}, m, {"diff": -0.003, "mdd_diff": 0.01})["pass"]
    row = lambda i, g, t, **kw: {"id": i, "g": g, "eligible": True, "m": {"common": {"t": t}}, **kw}  # noqa: E731
    rows = [row("K2_C2", "C", 2.0), row("K2_S2", "C", 2.2, model=True, pair="BR6", effect={"effect": True}),
            row("K2_S1", "C", 2.6, pair="BR6", effect={"effect": False}), row("K2_E1", "W", 2.5, model=True), row("BR6", "C", 9.0)]
    assert E2.promote(rows) == {"C": "K2_C2", "W": "K2_E1"}      # 모델은 규칙보다 0.3 이상 높아야, 거르기는 효과가 있어야, 기준선은 올리지 않는다
    assert len(E2.EXPS) == 15 and E2.N_TRIALS == 265 and E2.PLAN_ISSUE == 130


def test_round2_runs_and_valid_only_accepts_promoted_ids():
    from quant.kr import experiments2 as E2
    px, fund, corp, _ = synth(n_days=700)
    old = dict(E.PERIODS), dict(E.UNIV), dict(E.LARGE)
    E.PERIODS["dev"], E.PERIODS["valid"] = ("2021-01-01", "2022-01-31", "2022-03"), ("2022-02-01", "2022-07-31", "2022-09")
    E.UNIV, E.LARGE = {"min_mcap": 1e11, "min_value": 1e9}, {"min_mcap": 4e11, "min_value": 1e9}
    try:
        res = E2.run_round(px.copy(), fund, corp, None, period="dev", ids={"K2_S1", "K2_C1", "K2_E2", "K2_Q2"}, sha="test", log=QUIET)
        with pytest.raises(SystemExit):
            E2.run_round(px.copy(), fund, corp, None, period="valid", ids={"K2_S1"}, sha="test", log=QUIET, promoted=["K2_C2"])
        v = E2.run_round(px.copy(), fund, corp, None, period="valid", ids={"K2_S1"}, sha="test", log=QUIET, promoted=["K2_S1"])
    finally:
        E.PERIODS.clear(); E.PERIODS.update(old[0]); E.UNIV, E.LARGE = old[1], old[2]
    rows = {r["id"]: r for r in res["json"]["rows"]}
    assert {"K2_S1", "K2_C1", "K2_E2", "K2_Q2", "BR6", "K2_Q1"} <= set(rows) and "effect" in rows["K2_S1"] and set(rows["K2_S1"]["elig"]) == {f"D{i}" for i in range(1, 8)}
    assert "가짜종목" not in res["md"] and "T0001" not in str(res["json"])
    vr = {r["id"]: r for r in v["json"]["rows"]}
    assert "valid" in vr["K2_S1"] and "valid" not in vr["BR6"] and vr["K2_S1"]["m"]["months"] <= 6
