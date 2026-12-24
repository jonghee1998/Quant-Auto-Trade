"""18차(설계 #341) — 합성 좌수·시세·가짜 ETF 이름만(인터넷 없음)."""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from quant.forecast import round17 as R17
from quant.forecast import round18 as R

GROUPS = [("S&P500", "S&P 500"), ("나스닥100", "NASDAQ-100 Index"), ("다우존스", "Dow Jones Industrial Average"),
          ("필라델피아반도체", "PHLX Semiconductor Sector Index"), ("러셀2000", "Russell 2000"), ("배당다우존스", "Dow Jones U.S. Dividend 100 Index"),
          ("S&P500에너지", "S&P 500 Energy"), ("S&P500헬스케어", "S&P 500 Health Care")]


def synth_kr(start="2015-01-02", end="2025-06-30", seed=0, late=None) -> pd.DataFrame:
    """가짜 국내 ETF 일별: 묶음 8개 × ETF 2개 + 069500(달력) + 다른 지역·환헤지(빠져야 함)."""
    rng = np.random.default_rng(seed)
    days = pd.bdate_range(start, end)
    rows = []
    k = 0
    specs = []
    for gname, idx in GROUPS:
        for j in range(2):
            specs.append((f"TEST{k:02d}", f"가짜{j} 미국{gname}", idx, 1e8 if j == 0 else 3e7))
            k += 1
    specs += [("TEST90", "가짜 중국CSI300", "CSI 300", 1e8), ("TEST91", "가짜 미국S&P500(H)", "S&P 500", 1e8), ("069500", "가짜 코스피200", "KOSPI 200", 1e10)]
    if late:
        specs.append(("TEST95", f"가짜 미국{GROUPS[0][0]} 새상장", GROUPS[0][1], 1e8))
    paths = {}
    for code, name, idx, val in specs:
        scale = 1.0 if val >= 1e8 else 0.3                            # 작은 ETF(거래 적음)는 순자산도 작아 대표가 되지 않음
        sh = scale * 1e6 * np.exp(np.cumsum(rng.normal(0, 0.004, len(days))))
        if idx not in paths:                                          # 같은 지수 ETF는 같은 NAV 길
            paths[idx] = 1e4 * np.exp(np.cumsum(rng.normal(0.0003, 0.01, len(days))))
        nav = paths[idx] * (1 + rng.normal(0, 0.0005, len(days)))
        first = 0 if code != "TEST95" else days.searchsorted(pd.Timestamp(late))
        for t in range(first, len(days)):
            rows.append({"date": days[t], "code": code, "name": name, "index_name": idx, "close": nav[t] * (1 + rng.normal(0, 0.001)),
                         "nav": nav[t], "net_assets": sh[t] * nav[t], "shares": sh[t], "value": val * (1 + 0.1 * rng.random()), "volume": 1e4})
    return pd.DataFrame(rows)


def synth_us_px(days: pd.DatetimeIndex) -> dict:
    out = {}
    for t in ("SPY", "QQQ", "DIA", "SOXX", "IWM", "SCHD", "XLE", "XLV"):
        close = pd.Series(100.0 * np.exp(np.linspace(0, 0.5, len(days))), index=days)
        adj = close.copy()
        f = np.ones(len(days))
        for q in range(60, len(days), 63):                            # 분기 배당 0.4%
            f[q:] *= 1.004
        adj = adj * f
        out[t] = (adj, close)
    return out


@pytest.fixture(scope="module")
def kdata():
    kr = synth_kr()
    days = R10_days(kr)
    us = synth_us_px(pd.bdate_range("2014-12-01", "2025-06-30"))
    return kr, days, us, R.build_k(kr, days, us)


def R10_days(kr):
    from quant.forecast import round10 as R10
    return R10.etf_trading_days(kr)


def test_cells_and_rule():
    cs = R.cells()
    assert [c["name"] for c in cs] == ["F1_LOW1M", "F2_LOW3M", "F3_AVOID", "F4_ABN", "M1_RIDGE", "M2_HGB", "M3_MLP", "K1_ABN", "K2_AVOID"]
    assert len(cs) == R.MAX_CELLS and [c for c in cs if c["name"] == "M1_RIDGE"][0]["alpha"] == 1.0
    assert [(R.rule_n(g), R.rule_keep(g)) for g in (6, 9, 15)] == [(2, 3), (3, 4), (5, 7)]


def test_gbook_matches_round17_book():
    rng = np.random.default_rng(1)
    days = pd.bdate_range("2010-01-04", "2012-12-31")
    px = pd.DataFrame(100 * np.exp(np.cumsum(rng.normal(0, 0.01, (len(days), 4)), axis=0)), index=days, columns=list("ABCD"))
    ends = R17.month_end_pos(days)
    sel = {}
    for j, i in enumerate(ends[:-1]):
        sel[i] = sorted(rng.choice(list("ABCD"), size=2, replace=False).tolist())
    n1, s1 = R17.book(px, sel, cost=0.0015, fee=0.002)
    plan = {i + 1: {k: k for k in s} for i, s in sel.items()}
    n2, s2 = R.gbook(px.pct_change(fill_method=None), plan, cost=0.0015, fee=0.002)
    assert np.allclose(n1.dropna(), n2.dropna()) and s2["traded_per_year"] == pytest.approx(s1["traded_per_year"])


def test_gbook_rep_switch_cost_delist_reroute_and_tax():
    days = pd.bdate_range("2021-01-04", periods=40)
    ret = pd.DataFrame({"A": 0.01, "B": 0.0, "C": 0.01}, index=days)
    ret.loc[days[20]:, "A"] = np.nan                                  # A 상장폐지(마지막 값 19번째 날)
    plan = {1: {"g1": "A", "g2": "B"}}
    nav, st = R.gbook(ret, plan, cost=0.01, reroute=lambda g, t: "C" if g == "g1" else None)
    assert st["trades"] == 1                                          # 폐지된 A → C로 옮기며 한 번 거래(비용 2다리)
    assert nav.iloc[25] > nav.iloc[21]                                # C가 오르며 장부도 오름
    nt, stt = R.gbook(ret.fillna(0.0), {1: {"g1": "A"}, 10: {"g1": "B"}}, cost=0.0, tax=True)
    gain = (1.01 ** 9) - 1
    assert stt["taxes"] == pytest.approx(R.TAX * gain, rel=1e-6)    # 판 쪽 이익의 15.4%


def test_us_dividend_cap_and_kr_mapping():
    days = pd.bdate_range("2021-01-04", periods=10)
    close = pd.Series([100, 100, 100, 50, 50, 50, 50, 50, 50, 50], index=days, dtype=float)      # 2:1 분할(종가 반토막)
    adj = pd.Series([100, 100.5, 100.5, 50.25, 50.25, 50.25, 50.25, 50.25, 50.25, 50.25], index=days, dtype=float)
    adj.iloc[3] = close.iloc[3] * 1.005 * 0 + 100.5 * 1.0             # 수정 종가는 이어짐 → 분할 날 차이 큼(버려야 함)
    y = R.us_dividend(adj, close)
    assert y.iloc[1] == pytest.approx(0.005) and y.iloc[3] == 0.0
    kr = pd.DatetimeIndex([days[0], days[2], days[5]])
    m = R.dist_on_kr(y, kr)
    assert m.iloc[1] == pytest.approx(0.005) and m.sum() == pytest.approx(0.005)   # 미국 1일 배당 → 그 뒤 첫 한국 거래일


def test_names_tr_and_proxy():
    assert R.us_equity("가짜 미국S&P500", "S&P 500") and not R.us_equity("가짜 미국S&P500(H)", "S&P 500")
    assert not R.us_equity("가짜 중국CSI300", "CSI 300") and not R.us_equity("가짜 미국나스닥100커버드콜", "NASDAQ-100")
    assert R.is_tr("가짜 미국S&P500TR", "S&P 500 TR") and not R.is_tr("가짜 미국S&P500", "S&P 500")
    assert R.proxy_of("S&P500") == "SPY" and R.proxy_of("NASDAQ100") == "QQQ" and R.proxy_of("DOWJONESUSDIVIDEND100") == "SCHD"
    assert R.proxy_of("S&P500ENERGY") == "XLE" and R.proxy_of("알수없는지수") is None


def test_build_k_groups_flows_and_new_listing(kdata):
    kr, days, us, k = kdata
    assert "TEST90" not in k.close and "TEST91" not in k.close and "069500" not in k.close
    assert set(k.key.iloc[-1].dropna()) == {"S&P500", "NASDAQ100", "DOWJONESINDUSTRIALAVERAGE", "PHLXSEMICONDUCTORSECTOR", "RUSSELL2000",
                                           "DOWJONESUSDIVIDEND100", "S&P500ENERGY", "S&P500HEALTHCARE"}
    fl = R.k_flows(k)
    p = len(k.days) - 1
    g = k.key.iloc[p]
    codes = [c for c in g.index if g[c] == "S&P500"]
    q = p - R.K_FLOW_DAYS
    num = sum((k.sh[c].iloc[p] - k.sh[c].iloc[q]) * k.nav[c].iloc[q] for c in codes)
    den = sum(k.na[c].iloc[q] for c in codes)
    assert fl.loc[p, "S&P500"] == pytest.approx(num / den)
    kr2 = synth_kr(late="2024-01-02")
    k2 = R.build_k(kr2, R10_days(kr2), us)
    p2 = k2.days.searchsorted(pd.Timestamp("2024-01-02")) + 30
    fl2 = R.k_flows(k2)
    g2 = k2.key.iloc[p2]
    c2 = [c for c in g2.index if g2[c] == "S&P500" and c != "TEST95"]
    q2 = p2 - R.K_FLOW_DAYS
    num2 = sum((k2.sh[c].iloc[p2] - k2.sh[c].iloc[q2]) * k2.nav[c].iloc[q2] for c in c2)
    den2 = sum(k2.na[c].iloc[q2] for c in c2)
    assert fl2.loc[p2, "S&P500"] == pytest.approx(num2 / den2)      # 새 상장 60거래일은 뺀다


def test_k_decisions_use_t_minus_1_and_rules(kdata):
    kr, days, us, k = kdata
    c = [x for x in R.cells() if x["name"] == "K1_ABN"][0]
    dec, meta = R.k_decisions(k, c)
    assert dec and all(len(s) == R.rule_n(meta["G"][i]) for i, s in dec.items())
    i = sorted(dec)[10]
    sh = k.sh.copy()
    sh.iloc[i:] *= 3.0                                                # T 날과 그 뒤 좌수를 바꿔도
    k2 = R.replace(k, sh=sh)
    d2, _ = R.k_decisions(k2, c)
    assert {p: s for p, s in d2.items() if p <= i} == {p: s for p, s in dec.items() if p <= i}
    c2 = [x for x in R.cells() if x["name"] == "K2_AVOID"][0]
    d3, m3 = R.k_decisions(k, c2)
    assert d3 and all(m3["G"][i] - R.rule_keep(m3["G"][i]) <= len(s) <= m3["G"][i] - R.rule_n(m3["G"][i]) for i, s in d3.items())   # 빼기 2~4개(띠)


def test_kg5_raw_shake_and_measure_k(kdata):
    kr, days, us, k = kdata
    out = R.kg5(kr, days, us, R.cells(), n_dates=1)
    assert out["pass"] and out["checks"] == 2 and out["shift_differs"]
    c = [x for x in R.cells() if x["name"] == "K1_ABN"][0]
    r = R.measure_k(k, c)
    for key in ("win", "chain_diff", "half1", "half2", "cost_x2", "delay5", "vs_ew", "loo_min", "no_2022"):
        assert key in r
    assert "S&P500" in r["loo"]                                        # 기준 묶음도 고를 그릇에서는 뺄 수 있다
    pre = R.precheck_k(k, c)
    assert "s0" in pre and pre["s0"]["bar"] >= R.S0_FLOOR


def test_kg_gates_on_synthetic(kdata):
    kr, days, us, k = kdata
    k1 = R.kg1(k, None)
    assert k1["pass"] and k1["months"] >= R.K_MIN_MONTHS
    assert R.kg2(k)["pass"] and R.kg4(k)["pass"]
    spy = us["SPY"][0]
    fx = pd.Series(1100.0, index=spy.index)
    g3 = R.kg3(k, spy, fx, pd.Timestamp(k1["start"]))
    assert "ann_diff" in g3


def test_s2_prime_counts():
    days = pd.bdate_range("2025-03-01", "2025-06-30")
    rows = []
    for code, name, gap in (("TEST04", "가짜 미국S&P500", 0.004), ("TEST05", "가짜 미국S&P500에너지", 0.005), ("TEST06", "가짜 미국S&P500금융", 0.02),
                            ("069500", "가짜 코스피200", 0.0)):
        for t, d_ in enumerate(days):
            sgn = 1 if t % 2 else -1
            rows.append({"date": d_, "code": code, "name": name, "close": 100 * (1 + sgn * gap), "nav": 100.0, "net_assets": 1e10, "value": 1e9 + t,
                         "index_name": None})
    out = R.s2_prime(pd.DataFrame(rows), None)
    assert out["sectors"]["XLE"] == {"후보": 1, "S2′ 넘음": 1} and out["sectors"]["XLF"] == {"후보": 1, "S2′ 넘음": 0}


def test_t1_diagnostics_run_on_synthetic():
    import sys
    sys.path.insert(0, "tests")
    import test_round17 as T17
    raw = T17.synth_raw(start="2005-01-03", end="2012-12-31", seed=3)
    d = R17.build(raw)
    t1 = [c for c in R17.cells() if c["name"] == "T1_SSI"][0]
    out = R.t1_mix(d, t1)
    assert 0 <= out["D1_cash_weight"] <= 1 and out["D2_rotations"] > 10 and 0 <= out["D2_share_ge_t1"] <= 1
    tx = R.t1_tax(d, t1)
    assert "D4_t1_chain_diff_tax" in tx


def test_f_rule_six_sectors():
    import sys
    sys.path.insert(0, "tests")
    import test_round17 as T17
    raw = T17.synth_raw(start="2005-01-03", end="2012-12-31", seed=4)
    d = R17.build(raw)
    c = R.cells()[0]
    sig = R.f_signals(d, c, list(R.SECTORS6))
    sel = R.f_selections(d, c, list(R.SECTORS6), sig)
    assert sel and all(len(s) == 2 for s in sel.values())             # G 6 → 2개 들기
    r = R.measure_f(d, c, list(R.SECTORS6), extra=False)
    assert set(r["loo"]) == set(R.SECTORS6) and r["n_windows"] > 30


class MemStore:
    def __init__(self):
        self.j = {}

    def get_json(self, name, default=None):
        return self.j.get(name, default)

    def put_json(self, name, obj):
        self.j[name] = obj


def synth_raw18():
    import sys
    sys.path.insert(0, "tests")
    import test_round17 as T17
    raw = T17.synth_raw(start="2005-01-03", end="2025-06-30", seed=5)
    kr = synth_kr(seed=6)
    raw.update({"kr_all": kr, "idx_days": R10_days(kr), "us_px": synth_us_px(pd.bdate_range("2014-12-01", "2025-06-30")), "kr": kr})
    return raw


def test_run_gates_end_to_end_and_lock_refusal(tmp_path, monkeypatch):
    raw = synth_raw18()
    monkeypatch.setattr(R, "load_raw", lambda conn, store: raw)
    monkeypatch.setattr(R, "kg3", lambda *a, **k: {"pass": True, "ann_diff": 0.0, "note": "합성 자료(가짜 SPY와 국내 S&P500 길이 달라 검산 생략)"})
    assert R.run(None, MemStore(), ids={"R18_GATES"}, sha="test", out=tmp_path, log=lambda *_: None) == 0
    js = json.loads((tmp_path / "r18.json").read_text())
    g = js["gates"]
    assert g["FG5′ 원자료 흔들기"]["pass"] and g["KG5 원자료 흔들기"]["pass"] and js["families"]["K"]
    assert set(js["pre"]) == {c["name"] for c in R.cells()} and js["pre"]["M1_RIDGE"]["conditional"]
    monkeypatch.setattr(R, "precheck_k", lambda k, c: {"measure": True, "why": "잰다(가짜)"})
    with pytest.raises(SystemExit):                                   # DB 없으면 잠글 수 없다 → 재지 않는다
        R.run(None, MemStore(), ids={"R18"}, sha="test", out=tmp_path, log=lambda *_: None)


def test_k_flows_split_safe(kdata):
    kr, days, us, k = kdata
    kr2 = kr.copy()
    sp = pd.Timestamp("2020-06-15")
    m = (kr2["code"] == "TEST00") & (pd.to_datetime(kr2["date"]) >= sp)
    kr2.loc[m, "shares"] *= 2                                          # 국내 ETF 2:1 분할(좌수 ×2, NAV ÷2, 순자산 그대로)
    kr2.loc[m, "nav"] /= 2
    kr2.loc[m, "close"] /= 2
    k2 = R.build_k(kr2, days, us)
    f1, f2 = R.k_flows(k), R.k_flows(k2)
    p = k.days.searchsorted(sp)
    assert np.allclose(f1.loc[:p - 1, "S&P500"].dropna(), f2.loc[:p - 1, "S&P500"].dropna())       # 앞쪽 그대로
    later = f2.loc[p + 30:p + 200, "S&P500"].dropna()
    assert len(later) and np.allclose(later, f1.loc[later.index, "S&P500"])                         # 분할을 지나도 가짜 설정 없음
    assert k2.ret["TEST00"].iloc[p] == pytest.approx(k.ret["TEST00"].iloc[p], abs=1e-6)            # 분할 날 종가 수익도 같은 단위로 고침


def test_split_with_trading_halt_and_stale_close(kdata):
    kr, days, us, k = kdata
    kr2 = kr.copy()
    d0 = pd.Timestamp("2020-06-15")
    m = (kr2["code"] == "TEST00") & (pd.to_datetime(kr2["date"]) >= d0)
    kr2.loc[m, "shares"] *= 10                                        # 10:1 분할
    kr2.loc[m, "nav"] /= 10
    kr2.loc[m, "close"] /= 10
    halt = (kr2["code"] == "TEST00") & (pd.to_datetime(kr2["date"]).isin(pd.bdate_range(d0, periods=3)))
    prev_close = kr2.loc[(kr2["code"] == "TEST00") & (pd.to_datetime(kr2["date"]) < d0), "close"].iloc[-1]
    kr2.loc[halt, "close"] = prev_close                               # 거래정지: 앞 종가 되풀이, 거래대금 0
    kr2.loc[halt, "value"] = 0.0
    k2 = R.build_k(kr2, days, us)
    p = k.days.searchsorted(d0)
    a = (1 + k.ret["TEST00"].iloc[p:p + 4].fillna(0)).prod()
    b = (1 + k2.ret["TEST00"].iloc[p:p + 4].fillna(0)).prod()
    assert b == pytest.approx(a, rel=0.01) and k2.ret["TEST00"].iloc[p:p + 3].isna().all()        # 정지 날은 수익 없음, 다시 거래한 날에 이어서


def test_t1_views_reports_three_views():
    import sys
    sys.path.insert(0, "tests")
    import test_round17 as T17
    raw = T17.synth_raw(start="2005-01-03", end="2022-12-30", seed=12)
    d = R17.build(raw)
    t1 = [c for c in R17.cells() if c["name"] == "T1_SSI"][0]
    out = R.t1_views(d, t1)
    assert set(out) == {"전체", "위기 뺌", "2020 뒤", "읽기"}
    for v in ("전체", "위기 뺌", "2020 뒤"):
        assert 0 <= out[v]["cash_weight"] <= 1 and 0 <= out[v]["D2_share_ge_t1"] <= 1
    full = R.t1_mix(d, t1)
    assert out["전체"]["D1_t1_minus_mix"] == pytest.approx(full["D1_t1_minus_mix"]) and out["전체"]["D2_share_ge_t1"] == pytest.approx(full["D2_share_ge_t1"])
