"""10차(설계 #259): 시점 규칙·상태 기계·비용·관문·잠금 순서. 합성 시세와 가짜 이름(TEST01·가짜 200)만 쓴다."""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from quant.forecast import round10 as R
from quant.lab import windows as W


def synth(end="2014-12-31", seed=1):
    rng = np.random.default_rng(seed)
    us = pd.bdate_range("2008-06-02", end)
    kr = pd.bdate_range("2010-01-04", end)
    kr = kr[~kr.isin(pd.DatetimeIndex(["2010-02-15", "2011-02-03", "2012-01-23"]))]
    spy = pd.Series(100 * np.exp(np.cumsum(rng.normal(0.0004, 0.011, len(us)))), index=us)
    fx = pd.Series(1100 * np.exp(np.cumsum(rng.normal(0, 0.004, len(us)))), index=us)
    ktr = pd.Series(200 * np.exp(np.cumsum(rng.normal(0.0003, 0.013, len(kr)))), index=kr)
    kpx = ktr * np.exp(-0.015 / 252 * np.arange(len(kr)))
    rate = pd.Series(2.5, index=pd.date_range("2007-01-01", end, freq="MS"))
    idx = pd.concat([pd.DataFrame({"date": kr, "cls": "KOSPI", "name": "코스피 200", "close": kpx.to_numpy()}),
                     pd.DataFrame({"date": kr, "cls": "KOSPI", "name": "코스피 200 TR", "close": ktr.to_numpy()})], ignore_index=True)
    return idx, spy, fx, rate, ktr, kpx


def synth_etf(idx, spy, fx, ktr):
    kr = pd.DatetimeIndex(sorted(idx["date"].unique()))
    nav = ktr * np.exp(-0.0015 / 252 * np.arange(len(ktr)))
    for d in ("2012-04-30", "2016-04-29", "2020-04-29"):
        nav[nav.index >= d] *= 0.99                      # 분배락
    u = R.us_on_kr(spy, fx, kr).ffill()
    sp = (u * np.exp(-0.0025 / 252 * np.arange(len(u)))).loc["2020-08-10":]
    return pd.concat([pd.DataFrame({"date": kr, "code": "069500", "name": "가짜 200", "close": nav.to_numpy(), "nav": nav.to_numpy(), "net_assets": 1e3, "value": 1e6}),
                      pd.DataFrame({"date": sp.index, "code": "TEST01", "name": "가짜 미국S&P500TR", "close": sp.to_numpy(), "nav": sp.to_numpy(), "net_assets": 5e2}),
                      pd.DataFrame({"date": sp.index, "code": "TEST02", "name": "가짜 미국S&P500(H)", "close": sp.to_numpy(), "nav": sp.to_numpy(), "net_assets": 9e2})],
                     ignore_index=True)


def flat_assets(n=60, k=None, u=None):
    days = pd.bdate_range("2015-01-05", periods=n)
    lev = {"K": pd.Series(k if k is not None else 1.0, index=days, dtype=float), "U": pd.Series(u if u is not None else 1.0, index=days, dtype=float),
           "C": pd.Series(1.0, index=days)}
    return R.Assets(days, lev, {"K": lev["K"], "U": lev["U"]}, pd.Series(1.0, index=days))


def test_plan_and_trials():
    assert R.PLAN_ISSUE == 259 and R.PREV_TRIALS == 363 and R.N_TRIALS == 375
    assert len(R.TRIAL_IDS) == R.ROUND_TRIALS == 12 and len(R.ALL_IDS) == 15 and R.KEY == "R10"
    assert (R.COST, R.FEES["U"], R.FEES["K"], R.K_DIV_PROXY) == (0.001, 0.0025, 0.0015, 0.012)


def test_us_value_uses_only_earlier_us_close():
    us = pd.bdate_range("2020-01-06", "2020-01-17")
    spy = pd.Series(np.arange(len(us), dtype=float) + 100, index=us)
    fx = pd.Series(1.0, index=us)
    kr = pd.DatetimeIndex(["2020-01-07", "2020-01-13"])
    u = R.us_on_kr(spy, fx, kr)
    assert u.iloc[0] == spy["2020-01-06"] and u.iloc[1] == spy["2020-01-10"]          # 화요일 → 미국 월요일, 월요일 → 미국 금요일
    leak = R.us_on_kr(spy, fx, kr, strict=False)
    assert leak.iloc[0] == spy["2020-01-07"]                                          # 당긴 판은 같은 날 미국 값을 쓴다(쓰면 안 되는 것)
    fx2 = pd.Series(np.arange(len(us), dtype=float) + 1, index=us)
    assert R.us_on_kr(spy, fx2, kr, fx_lag=1).iloc[1] == spy["2020-01-10"] * fx2["2020-01-09"]     # ④: 환율만 하루 더 늦춘다


def test_rate_lags():
    rate = pd.Series([1.0, 2.0, 3.0], index=pd.DatetimeIndex(["2015-01-01", "2015-02-01", "2015-03-01"]))
    d = pd.DatetimeIndex(["2015-03-16"])
    assert R.monthly_rate(rate, d, 1).iloc[0] == 2.0 and R.monthly_rate(rate, d, 2).iloc[0] == 1.0


def test_relative_confirm_and_cooldown():
    n = 40
    a = flat_assets(n)
    sU, sK = np.full(n, 0.10), np.full(n, 0.10)
    sK[10:14] = 0.14                                  # 4일만 → 안 바꿈
    sK[15:] = 0.14                                    # 15~19 5일 연속 → 19에 정함, 20에 체결
    sU[20:] = 0.20                                    # 20~24 5일 연속 → 24에 정하지만 쉬는 기간(19+10) → 29에 정함, 30에 체결
    kn = R.Knobs()
    held = R.simulate(R.Relative({"U": sU, "K": sK}, kn), a, kn, 0)
    assert held[0] == "C" and held[1] == "U"
    assert held[19] == "U" and held[20] == "K"
    assert held[29] == "K" and held[30] == "U"


def test_stop_then_reentry():
    n = 330
    k = np.ones(n)
    k[:300] = np.exp(np.linspace(0, 0.3, 300))
    k[300:] = k[299] * 0.88 * np.exp(np.linspace(0, 0.6, n - 300))     # 하루에 −12% → 손절, 그 뒤 오름
    a = flat_assets(n, k=k)
    kn = R.Knobs()
    ma = {m: a.sig[m].rolling(200).mean().to_numpy() for m in R.RISKY}
    held = R.simulate(R.Stop("K", 0.10, a.sig, ma, kn), a, kn, 210)
    assert held[211] == "K" and held[300] == "K" and held[301] == "C"       # 정한 다음 날 현금(확인 일수 없음)
    back = next(i for i in range(302, n) if held[i] == "K")
    assert back - 1 - 300 >= 10                                                     # 손절 뒤 10거래일 + 5일 연속 위
    above = a.sig["K"].to_numpy() > ma["K"] * 1.02
    assert above[back - 5:back].all()


def test_book_costs_by_leg():
    a = flat_assets(7)
    nav = R.book(["U", "U", "K", "K", "C", "C", "U"], a, 0, 0.001)
    assert nav.iloc[-1] == pytest.approx(0.998 * 0.999 * 0.999)


def test_8020_rebalance_on_band_and_new_year():
    days = pd.bdate_range("2015-12-24", periods=12)
    k = pd.Series(1.0, index=days)
    k.iloc[2:] = 2.0                                                               # 한국 몫이 33%로 → 다음 날 되맞춤
    a = R.Assets(days, {"K": k, "U": pd.Series(1.0, index=days), "C": pd.Series(1.0, index=days)}, {"K": k, "U": pd.Series(1.0, index=days)}, pd.Series(1.0, index=days))
    nav = R.book_8020(a, 0, 0.001)
    v2 = 0.8 + 0.4
    assert nav.iloc[2] == pytest.approx(v2) and nav.iloc[3] == pytest.approx(v2 * (1 - 0.001 * 2 * abs(0.4 / v2 - 0.2)))


def test_timing_rule_and_leak_check():
    idx, spy, fx, rate, ktr, _ = synth(end="2013-12-31")
    ok = R.timing_test(ktr, spy, fx, rate, n=15)
    bad = R.timing_test(ktr, spy, fx, rate, n=10, strict=False)
    assert ok["비율"] == 1.0 and bad["비율"] < 1.0


def test_gates_pass_and_ignore_sealed_data():
    idx, spy, fx, rate, ktr, _ = synth(end="2026-03-31", seed=3)
    etf = synth_etf(idx, spy, fx, ktr)
    g = R.gates(idx, etf, spy, fx, rate)
    assert g["pass"] and g["G1"]["K 종류"] == "TR" and g["G3"]["분배락으로 본 날"] == 3 and g["G2"]["총수익형"]
    idx2 = idx.copy()
    idx2.loc[idx2["date"] >= R.SEAL, "close"] = 1e12
    spy2 = spy.copy()
    spy2[spy2.index >= R.SEAL] = np.nan
    g2 = R.gates(idx2, etf, spy2, fx, rate)
    dump = lambda x: json.dumps(R.plain({k: v for k, v in x.items() if k != "_k"}), sort_keys=True, default=str)  # noqa: E731
    assert dump(g) == dump(g2)                                                     # 봉인 뒤 값은 관문에 닿지 않는다


def test_gates_fall_back_to_price_index():
    idx, spy, fx, rate, ktr, _ = synth(end="2016-12-31")
    g = R.gates(idx[idx["name"] == "코스피 200"], None, spy, fx, rate)
    assert g["G1"]["K 종류"] == "가격+1.2%" and not g["pass"] and "이유" in g["G3"]


def test_pick_sp_etf_prefers_total_return_and_skips_hedged():
    idx, spy, fx, rate, ktr, _ = synth(end="2022-12-31")
    etf = synth_etf(idx, spy, fx, ktr)
    kr = pd.DatetimeIndex(sorted(idx["date"].unique()))
    tr = pd.DataFrame({"date": kr[kr >= "2017-11-21"], "code": "TEST05", "name": "가짜 200TR", "close": 1.0, "nav": 1.0, "net_assets": 9e9, "index_name": "코스피 200 TR"})
    s, info = R.pick_sp_etf(pd.concat([etf, tr], ignore_index=True))       # 코스피 200 TR 추종(이름에 TR, 순자산 큼)은 S&P 후보가 아니다
    assert info["총수익형"] and info["후보 수"] == 1 and s.index[0] == pd.Timestamp("2020-08-10")


def test_nav_tr_adds_back_distribution():
    ref = pd.Series(np.linspace(100, 110, 50), index=pd.bdate_range("2015-01-05", periods=50))
    nav = ref.copy()
    nav.iloc[20:] *= 0.98
    adj, n = R.nav_tr(nav, ref)
    assert n == 1 and adj.iloc[-1] == pytest.approx(ref.iloc[-1] / ref.iloc[0])


def test_measure_end_to_end(monkeypatch):
    monkeypatch.setattr(W, "bootstrap", lambda a, b, **k: {"win_rate_90": [0.4, 0.6], "chain_diff_90": [-0.01, 0.01], "p_chain_diff_pos": 0.5})
    idx, spy, fx, rate, ktr, _ = synth(end="2014-12-31")
    inp = R.Inputs(idx, pd.DataFrame(columns=["date", "code", "name", "close", "nav", "net_assets"]), spy, fx, rate)
    r = R.measure(inp, ktr, "TR", log=lambda *_: None)
    assert set(r["ver"]) == set(R.TRIAL_IDS) and set(r["rob"]) == {"① 주 1회", "② 체결 d+2", "③ 비용 0.30%", "④ 신호 환율 하루 늦춤", "⑤ K = 가격 + 1.2%"}
    assert len(r["ev"]["B_SPX"]["w"]) == 35 and r["ev"]["B_SPX"]["chain_diff"] == 0
    assert all(set(v) >= {"a", "b", "c", "d", "e", "f", "pass", "promote"} for v in r["ver"].values())
    con = R.conclude(r["ev"], r["ver"])
    md = R.table({"code_version": "t", "data_date": "2014-12-31", "n_trials": 375}, {"G1": {"pass": True}}, r["ev"], r["dsr"], r["blk"], r["rob"], r["ver"], r["subs"], r["boot"], {}, con)
    assert "| C2_DM12 |" in md and "미리 적은 결론" in md and "069500" not in md


class FakeConn:
    pass


def test_run_gates_only_never_locks(monkeypatch, tmp_path):
    idx, spy, fx, rate, ktr, _ = synth(end="2016-12-31")
    from quant.kr import oneshot
    monkeypatch.setattr(R, "load_inputs", lambda conn, store: R.Inputs(idx, None, spy, fx, rate))
    monkeypatch.setattr(oneshot, "taken", lambda conn, key: [])
    monkeypatch.setattr(oneshot, "acquire", lambda *a, **k: (_ for _ in ()).throw(AssertionError("관문만인데 잠갔다")))
    rc = R.run(FakeConn(), None, ids={"R10_GATES"}, sha="t", out=tmp_path, log=lambda *_: None)
    assert rc == 0 and (tmp_path / "r10.md").exists() and "숫자 계산 없음" in (tmp_path / "r10.md").read_text()


def test_run_locks_before_measuring(monkeypatch, tmp_path):
    idx, spy, fx, rate, ktr, _ = synth(end="2026-03-31", seed=3)
    etf = synth_etf(idx, spy, fx, ktr)
    from quant.kr import oneshot
    order = []
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setattr(R, "load_inputs", lambda conn, store: R.Inputs(idx, etf, spy, fx, rate))
    monkeypatch.setattr(oneshot, "taken", lambda conn, key: [])
    monkeypatch.setattr(oneshot, "acquire", lambda *a, **k: order.append("lock"))

    def fake_measure(*a, **k):
        order.append("measure")
        raise SystemExit("멈춤(테스트)")
    monkeypatch.setattr(R, "measure", fake_measure)
    with pytest.raises(SystemExit):
        R.run(FakeConn(), None, ids={"R10"}, sha="t", out=tmp_path, log=lambda *_: None)
    assert order == ["lock", "measure"]


def test_run_refuses_second_time(monkeypatch, tmp_path):
    from quant.kr import oneshot
    monkeypatch.delenv("R10_RERUN", raising=False)
    idx, spy, fx, rate, ktr, _ = synth(end="2012-12-31")
    monkeypatch.setattr(R, "load_inputs", lambda conn, store: R.Inputs(idx, None, spy, fx, rate))
    monkeypatch.setattr(oneshot, "taken", lambda conn, key: ["R10_LOCK"])
    with pytest.raises(SystemExit):
        R.run(FakeConn(), None, ids={"R10"}, sha="t", out=tmp_path, log=lambda *_: None)


def test_calendar_ignores_etf_holiday_rows():
    days = pd.DatetimeIndex(["2015-01-05", "2015-01-06", "2015-01-07", "2015-01-08"])
    idx = pd.DataFrame({"date": days[[0, 1, 3]], "name": "코스피 200", "close": [1.0, 1.1, 1.2]})
    etf = pd.DataFrame({"date": days, "code": "069500", "close": [10.0, 11.0, 11.0, 12.0], "value": [5.0, 6.0, 6.0, 7.0]})   # 7일은 6일을 되풀이(휴장일 줄)
    assert list(R.kr_calendar(idx, etf)) == [days[0], days[1], days[3]]
    etf2 = etf.assign(close=[10.0, 11.0, 11.5, 12.0], value=[5.0, 6.0, 4.0, 7.0])                                  # 7일에 진짜 거래 → K가 빠진 날로 잡힌다
    assert list(R.kr_calendar(idx, etf2)) == list(days)


def test_tr_name_is_krw_total_return_only():
    days = pd.bdate_range("2020-01-02", periods=5)
    idx = pd.concat([pd.DataFrame({"date": days, "name": "코스피 200", "close": 1.0}),
                     pd.DataFrame({"date": days, "name": "코스피 200 25/50 NTR USD 지수", "close": 2.0})], ignore_index=True)
    tr, px, name = R.k_series(idx)
    assert tr is None and name is None and len(px) == 5                     # USD·NTR 지수는 원화 총수익이 아니다
    tr2, _, name2 = R.k_series(pd.concat([idx, pd.DataFrame({"date": days, "name": "코스피 200 TR", "close": 3.0})], ignore_index=True))
    assert name2 == "코스피 200 TR" and float(tr2.iloc[0]) == 3.0
