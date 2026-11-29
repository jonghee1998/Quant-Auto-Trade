"""한국 종목 순위 엔진 테스트: 합성 시세·가짜 종목만."""
import numpy as np
import pandas as pd
import pytest

from quant.kr import lab as L
from quant.kr import panel as P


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
            rows.append((dates[i], code, f"가짜종목{j}", "KOSPI" if j % 2 else "KOSDAQ", close[i], np.exp(r[i]) - 1, 5e9, 3e11 * (1 + j / n_codes)))
    px = pd.DataFrame(rows, columns=["date", "code", "name", "market", "close", "ret", "value", "mcap"])
    fund = []
    for j in range(n_codes):
        for q, (pe, filed) in enumerate([("2019-12-31", "2020-03-20"), ("2020-03-31", "2020-05-15"), ("2020-06-30", "2020-08-14"), ("2020-09-30", "2020-11-13"),
                                         ("2020-12-31", "2021-03-19"), ("2021-03-31", "2021-05-14")]):
            end = pd.Timestamp(pe)
            for c, v in (("revenue", 1e10), ("op_income", 1e9 * (1 + 0.3 * quality[j]) * (1 + 0.05 * q)), ("net_income", 8e8 * (1 + 0.3 * quality[j]))):
                fund.append((f"T{j:04d}0", c, pd.Timestamp(filed), end - pd.DateOffset(days=90), end, v, f"{end.year}Q{end.quarter}"))
            fund.append((f"T{j:04d}0", "equity", pd.Timestamp(filed), pd.NaT, end, 2e11, f"{end.year}Q{end.quarter}"))
            fund.append((f"T{j:04d}0", "assets", pd.Timestamp(filed), pd.NaT, end, 4e11, f"{end.year}Q{end.quarter}"))
    fund = pd.DataFrame(fund, columns=["code", "concept", "filed_date", "period_start", "period_end", "value", "fiscal_period"])
    corp = pd.DataFrame({"code": [f"T{j:04d}0" for j in range(n_codes)], "induty_code": [f"{20 + j % 4}110" for j in range(n_codes)]})
    return px, fund, corp, quality


def test_common_stock_filter():
    s = P.is_common(pd.Series(["TEST010", "TEST015", "TEST020"]), pd.Series(["가짜종목A", "가짜종목A우", "가짜제1호스팩"]))
    assert list(s) == [True, False, False]


def test_fundamentals_use_filing_date_only():
    px, fund, corp, _ = synth(n_codes=6)
    a = P.fund_asof(fund, pd.Timestamp("2020-08-13"))           # 2분기 보고서(8-14 접수) 전날
    b = P.fund_asof(fund, pd.Timestamp("2020-08-14"))
    assert a["op_income_q"].iloc[0] != b["op_income_q"].iloc[0]  # 접수일이 돼야 새 분기가 보인다
    assert a["op_income_ttm"].isna().all() or (a["op_income_ttm"] != b["op_income_ttm"]).all()


def test_features_do_not_change_when_future_prices_change():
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


def test_walk_trains_only_on_finished_labels_and_finds_planted_signal():
    px, fund, corp, quality = synth()
    p = P.Panel.build(px)
    ds = L.build(p, fund, corp, None, start="2021-01-01", min_mcap=1e11, min_value=1e9, log=lambda s: None)
    seen = {}
    orig = L.fit_model

    def spy(kind, Xtr, ytr, tix, cfg, seed):
        seen["months"] = int(tix.max()) + 1
        return orig(kind, Xtr, ytr, tix, cfg, seed)
    L.fit_model = spy
    try:
        first = ds.dates[8]
        sc = L.walk(ds, {"kind": "ridge", "groups": ("P", "F", "S"), "retrain": 100, "min_months": 4}, first=str(first.date()), log=lambda s: None)
    finally:
        L.fit_model = orig
    k = ds.dates.index(sc["date"].min())
    assert seen["months"] == k - 1                               # 신호 달 k의 모델은 k−2번째 달까지만 본다(라벨이 끝난 달)
    rule = L.walk(ds, {"kind": "rule", "spec": {"f_roe": 1, "f_g_op": 1}}, first="2021-01-01", log=lambda s: None)
    ic = L.ic_summary(L.ic_table(rule))
    assert ic["ic"] > 0.02                                       # 심어 둔 '좋은 회사' 신호를 재무 규칙이 찾는다
    pf = L.portfolio(rule, top=10, keep=20)
    hi = L.portfolio(rule, top=10)
    assert pf["turn"] <= hi["turn"] and pf["months"] == hi["months"] and -1 < pf["mdd"] <= 0   # 계속 들기 규칙은 회전율을 줄인다
    cost2 = L.portfolio(rule, top=10, cost_mult=2.0)
    assert cost2["cagr"] < hi["cagr"] <= hi["gross_cagr"] + 1e-12


def test_stats_and_excess():
    r = pd.Series([0.1, -0.05, 0.02, 0.03, -0.2, 0.1])
    s = L.stats(r)
    assert s["months"] == 6 and s["mdd"] == pytest.approx(0.95 * 1.02 * 1.03 * 0.8 - 1)   # 첫 달 고점(1.1) 대비
    e = L.excess_t(r + 0.01, r)
    assert e["mean"] is None or e["mean"] == pytest.approx(0.01)
