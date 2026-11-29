"""한국 종목 순위 4차(거래정지·기준선·되돌리지 않기·비용 검산) 테스트: 합성 시세·가짜 종목만."""
import numpy as np
import pandas as pd
import pytest

from quant.kr import experiments as E
from quant.kr import experiments3 as E3
from quant.kr import experiments4 as E4
from quant.kr import lab as L
from quant.kr import panel as P
from tests.test_kr_lab import QUIET, synth
from tests.test_kr_round3 import toy_month


def halted_px():
    """TEST020은 10~39번째 날 거래정지(줄은 있고 거래량 0), 그 뒤 재개. TEST030은 50번째 날부터 줄이 사라진다(상장폐지)."""
    dates = pd.bdate_range("2021-01-04", periods=90)
    rows = []
    for code in ("TEST010", "TEST020", "TEST030"):
        close = 10000.0
        for i, d in enumerate(dates):
            if code == "TEST030" and i >= 50:
                break
            halt = code == "TEST020" and 10 <= i < 40
            ret = 0.0 if halt else 0.001
            close *= 1 + ret
            rows.append((d, code, "가짜종목" + code[-3:], "KOSPI", close, close, close, ret, 0.0 if halt else 1e9, 0.0 if halt else 1e5, 1e7, 2e11))
    return pd.DataFrame(rows, columns=["date", "code", "name", "market", "close", "high", "low", "ret", "value", "volume", "shares", "mcap"])


def test_volume_panel_halts_cannot_trade_and_are_not_gone():
    px = halted_px()
    old, v = P.Panel.build(px), P.Panel.build(px, traded_by="volume")
    d = old.dates
    assert bool(old.traded.loc[d[20], "TEST020"]) and not bool(v.traded.loc[d[20], "TEST020"]) and bool(v.listed.loc[d[20], "TEST020"])
    buy, sell = v.limit_flags(20)
    assert not buy["TEST020"] and not sell["TEST020"] and buy["TEST010"] and sell["TEST010"]      # 거래량 0인 날은 못 사고 못 판다
    assert old.limit_flags(20)[0]["TEST020"]                                                      # 옛 패널은 살 수 있다고 봤다
    pd.testing.assert_frame_equal(old.adj, v.adj)                                                 # 등락률·이어 붙인 지수는 같다
    assert not P.gone_mask(v, 5, 12)["TEST020"]                                                   # 정지 20일 넘어도 사라짐이 아니다(줄이 있다)
    assert bool(P.gone_mask(v, 45, 52)["TEST030"]) and bool(P.gone_mask(old, 45, 52)["TEST030"])  # 줄이 없어지면 사라짐
    sus_v, sus_old = E3.suspicious(v), E3.suspicious(old)
    assert bool(sus_v["resume"].loc[d[40], "TEST020"]) and sus_v["resume"].to_numpy().sum() == 1 and sus_old["resume"].to_numpy().sum() == 0
    mk = L.market(v, [d[19]], 0.5) if d[19] in v.month_ends() else None
    me = list(v.month_ends())
    mk = L.market(v, me[:-1], 0.5)
    assert not mk.dead.loc[me[1], "TEST020"] and mk.R.loc[me[0], "TEST020"] == pytest.approx(old.adj["TEST020"].iloc[old.dates.get_loc(me[1]) + 1] / old.adj["TEST020"].iloc[old.dates.get_loc(me[0]) + 1] - 1)


def test_drift_book_modes():
    n = 6
    rank1, rank2 = [0.9, 0.8, 0.7, 0.6, np.nan, 0.1], [0.9, 0.8, np.nan, 0.6, 0.5, 0.1]         # 둘째 달: 셋째가 후보에서 빠지고 다섯째가 새로 들어온다
    R1 = [0.10, -0.10, 0.0, 0.0, 0.0, 0.0]
    ms = [toy_month("2021-01-29", rank1, [1.0] * n, R1), toy_month("2021-02-26", rank2, [1.0] * n, [0.0] * n), toy_month("2021-03-31", rank2, [1.0] * n, [0.0] * n)]
    bh = L.drift_book(ms, rebalance="never")
    assert bh["held"] == pytest.approx(5.0) and bh["net"][0] == pytest.approx((1 / (1 + L.FEE + L.SLIP)) * 1.0 - 1, abs=1e-9)   # 첫 달: 5종목을 사고 비용만큼 줄어든다(수익 합 0)
    assert bh["net"][2] == 0 and bh["turn"] > 0                   # 셋째 달: 들어오고 나간 종목이 없으면 아무것도 안 한다
    mo = L.drift_book(ms, rebalance="month")
    assert mo["net"][1] < bh["net"][1] and mo["cash"] == pytest.approx(0.0)     # 매달 되돌리면 벌어진 비중을 맞추는 비용이 더 든다
    q = L.drift_book(ms, rebalance="quarter")
    assert q["net"][1] == pytest.approx(bh["net"][1]) and q["net"][2] < 0       # 3월 말에만 되돌린다
    sc = L.drift_book(ms, screen=True, rebalance="never")
    assert sc["held"] < bh["held"]                                # 거르기: 순위 20% 아래(여섯째)는 사지 않는다
    stress = L.drift_book(ms, rebalance="never", slip=0.005, tax_by_year={2021: 0.0023})
    assert stress["net"][0] < bh["net"][0] and stress["net"][1] < bh["net"][1]
    px, fund, corp, _ = synth(n_codes=80)
    p = P.Panel.build(px)
    old = dict(E.UNIV)
    E.UNIV = {"min_mcap": 1e11, "min_value": 1e9}
    try:
        s, univ, _ = E3.lowvol_frames(p, [t for t in p.month_ends() if t >= pd.Timestamp("2021-01-01")])
    finally:
        E.UNIV = old
    mk = L.market(p, list(s))
    arr = E3.month_arrays(s, mk, corp, mk.me)
    km = pd.Series(L.drift_book(arr, rebalance="month")["net"], index=[m["t"] for m in arr])
    assert abs(float(km.mean()) - float(L.bench_eq(univ, mk).reindex(km.index).mean())) < 0.0005      # 매달 방식은 bench_eq와 맞는다


def test_cost_arguments_default_to_old_numbers():
    px, fund, corp, _ = synth(n_codes=80)
    p = P.Panel.build(px)
    old = dict(E.UNIV)
    E.UNIV = {"min_mcap": 1e11, "min_value": 1e9}
    try:
        s, univ, _ = E3.lowvol_frames(p, [t for t in p.month_ends() if t >= pd.Timestamp("2021-01-01")])
    finally:
        E.UNIV = old
    mk = L.market(p, list(s))
    a, b = L.exclusion(s, mk, drop=0.2, back=0.3), L.exclusion(s, mk, drop=0.2, back=0.3, slip=None, tax_by_year=None)
    pd.testing.assert_frame_equal(a, b)
    pd.testing.assert_series_equal(L.bench_eq(univ, mk), L.bench_eq(univ, mk, slip=None, tax_by_year=None))
    c = L.exclusion(s, mk, drop=0.2, back=0.3, slip=0.005, tax_by_year={2021: 0.0023, 2022: 0.0023})
    assert (c["net"] <= a["net"] + 1e-12).all() and (c["gross"] == a["gross"]).all()
    assert (L.bench_eq(univ, mk, slip=0.005) <= L.bench_eq(univ, mk) + 1e-12).all()
    tr = []
    L.exclusion(s, mk, drop=0.2, back=0.3, trades=tr)
    assert len(tr) == len(a) and isinstance(tr[0][1], list)


def test_conclude_branches():
    ok = {"decidable": True, "a": True, "b": True, "c": True, "d": True, "e": True}
    dsr = {"BE2 − KB_EQ": 0.4, "E2_BH − KB_BH": 0.1, "P4 짝 차이": 0.2}
    assert E4.conclude(0.0030, ok, True, True, [], dsr, 295)["code"] == "오류"
    assert E4.conclude(0.0046, {**ok, "decidable": False}, True, True, [], dsr, 295)["code"] == "다"
    c = E4.conclude(0.0046, {**ok, "c": False}, True, True, [], dsr, 295)
    assert c["code"] == "다" and "ⓒ" in c["text"]
    assert E4.conclude(0.0046, ok, True, False, [], dsr, 295)["code"] == "나" and E4.conclude(0.0046, ok, False, True, [], dsr, 295)["code"] == "나"
    g = E4.conclude(0.0046, ok, True, True, ["방어형(덜 빠지는 성질)"], dsr, 295)
    assert g["code"] == "가" and "우연 보정 미달(DSR 0.10)" in g["text"] and "누적 시도 295" in g["text"] and "방어형" in g["text"]
    assert E4.conclude(0.0046, ok, True, None, [], dsr, 295)["code"] == "가" and E4.conclude(0.0046, ok, False, None, [], dsr, 295)["code"] == "나"   # R2 판정 불가면 B2만
    assert E4.N_TRIALS == 295 and E4.PLAN_ISSUE == 138


def test_round4_runs_dev_only_without_codes():
    px, fund, corp, _ = synth(n_codes=120, n_days=700)
    px["shares"], px["volume"] = px["mcap"] / px["close"], 1000.0
    d = sorted(px["date"].unique())
    halt = (px["code"] == "T00050") & (px["date"] >= d[400]) & (px["date"] < d[420])
    px.loc[halt, ["volume", "value", "ret"]] = 0.0
    old = dict(E.PERIODS), dict(E.UNIV)
    E.PERIODS["dev"], E.UNIV = ("2021-01-01", "2022-03-31", "2022-05"), {"min_mcap": 1e11, "min_value": 1e9}
    try:
        with pytest.raises(SystemExit):
            E4.run_round(px.copy(), fund, corp, None, period="valid", ids={"K4"}, sha="test", log=QUIET, seeds=3)
        res = E4.run_round(px.copy(), fund, corp, None, period="dev", ids={"K4"}, sha="test", log=QUIET, seeds=3)
    finally:
        E.PERIODS.clear(); E.PERIODS.update(old[0]); E.UNIV = old[1]
    rows = {r["id"]: r for r in res["json"]["rows"]}
    assert {"BE2_OLD", "K4_H1", "K4_H2", "K4_H3", "K4_B1", "K4_B2", "K4_R1", "K4_R2", "K4_S1", "K4_S2", "K4_S3", "K4_S4"} <= set(rows)
    h0 = res["json"]["extra"]["K4_H0 거래정지 세기"]
    assert h0["판정 가능"] and h0["거래량 0인 줄 수"] == 20 and h0["V 패널 재개일(5거래일 넘게 쉬다 재개) 건수"] == 1
    assert res["json"]["conclusion"]["code"] in {"오류", "가", "나", "다"} and res["json"]["extra"]["기준 측정"].startswith("V 패널")
    assert "가짜종목" not in res["md"] and "T0001" not in str(res["json"]) and "T0005" not in res["md"]


def test_measurement_tools_after_judgment_140():
    x = pd.Series([0.02, -0.01] * 20) + 0.004                    # 달마다 엇갈리는 차이 수익: Newey-West t가 보통 t보다 크다
    assert L.tstat(x, 3) > L.tstat(x) and L.tstat_safe(x) == pytest.approx(L.tstat(x))
    y = pd.Series(np.repeat([0.02, -0.01], 20)) + 0.004          # 뭉쳐 다니면 반대
    assert L.tstat_safe(y) == pytest.approx(min(L.tstat(y), L.tstat(y, 3)))
    n = 6
    rank = [0.9, 0.8, 0.7, 0.6, 0.5, 0.1]
    ms = [toy_month("2021-01-29", rank, [1.0] * n, [0.0] * n), toy_month("2021-02-26", [0.9, 0.8, 0.7, 0.6, 0.15, 0.1], [1.0] * n, [0.0] * n),
          toy_month("2021-03-31", [0.9, 0.8, 0.7, 0.6, 0.15, 0.1], [1.0] * n, [0.0] * n)]
    plain, swept = L.drift_book(ms, screen=True), L.drift_book(ms, screen=True, sweep_cash=True)
    assert plain["cash"] > 0.05 and swept["cash"] == pytest.approx(0.0, abs=1e-9)    # 거르기로 판 돈이 현금으로 쌓이지 않게
    from quant.kr.run import data_summary
    px = halted_px()
    px.loc[(px["code"] == "TEST020") & (px["date"] == px["date"].unique()[20]), "ret"] = 0.05   # 거래량 0인데 등락률이 있는 줄 하나
    s = data_summary(px, pd.DataFrame(), pd.DataFrame(columns=["code", "induty_code"]), P.Panel.build(px))
    assert s["zero_volume"]["rows"] == 30 and s["zero_volume"]["ret_nonzero"] == 1 and s["zero_volume"]["close_unchanged"] == 1
