"""14차(설계 #314): 합성 자료(켄 프렌치 나라 묶음·미국 일·달·정렬, FRED 금리·CPI·DEX, KRX 이름)만, 인터넷 없음."""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from quant.forecast import round14 as R

DOLLAR = "Value-Weight Dollar Returns All 4 Data Items Not Reqd"
LOCAL = "Value-Weight Local Returns All 4 Data Items Not Reqd"
LATE = {"AUT": "1987-01", "DNK": "1989-01"}


def _long(df: pd.DataFrame, section: str, freq: str) -> pd.DataFrame:
    s = df.stack(future_stack=True).dropna().reset_index()
    s.columns = ["date", "series", "value"]
    s["section"], s["freq"] = section, freq
    return s[["section", "freq", "date", "series", "value"]]


def _fred(name, idx, vals):
    return pd.DataFrame({"date": pd.DatetimeIndex(idx), "series": name, "value": np.asarray(vals, float)})


def synth_raw(end_year: int = 2003, seed: int = 1) -> dict:
    rng = np.random.default_rng(seed)
    months = pd.period_range("1975-01", f"{end_year}-12", freq="M")
    me = months.to_timestamp(how="end").normalize()
    n = len(months)
    rows, fxs = [], {}
    for iso in list(R.CCY) + ["HKG"]:
        fx = rng.normal(0.0, 0.03, n)
        loc = rng.normal(0.008, 0.05, n)
        usd = (1 + loc) * (1 + fx) - 1
        keep = months >= pd.Period(LATE.get(iso, "1975-01"), "M")
        fxs[iso] = pd.Series(fx, index=months).where(keep)
        rows.append(pd.DataFrame({"iso": iso, "country": iso, "section": DOLLAR, "freq": "M", "date": me, "series": "Mkt", "value": usd})[keep])
        rows.append(pd.DataFrame({"iso": iso, "country": iso, "section": LOCAL, "freq": "M", "date": me, "series": "Mkt", "value": loc})[keep])
    raw = {"ctry": pd.concat(rows, ignore_index=True)}
    km = pd.period_range("1926-07", f"{end_year}-12", freq="M")
    kme = km.to_timestamp(how="end").normalize()
    mk = rng.normal(0.008, 0.045, len(km))
    raw[R.KF_M] = _long(pd.DataFrame({"Mkt-RF": mk - 0.003, "RF": 0.003, "SMB": rng.normal(0, 0.02, len(km)), "HML": rng.normal(0, 0.02, len(km))},
                                     index=kme), "main", "M")
    raw["F-F_Momentum_Factor"] = _long(pd.DataFrame({"Mom": rng.normal(0.006, 0.03, len(km))}, index=kme), "main", "M")
    raw["F-F_Research_Data_5_Factors_2x3"] = _long(pd.DataFrame({"Mkt-RF": mk - 0.003, "SMB": rng.normal(0, 0.02, len(km)), "HML": rng.normal(0, 0.02, len(km)),
                                                               "RMW": rng.normal(0.002, 0.015, len(km)), "CMA": rng.normal(0.002, 0.015, len(km)), "RF": 0.003},
                                                              index=kme), "main", "M")
    days = pd.bdate_range("1926-07-01", f"{end_year}-12-31")
    T = len(days)
    md = rng.normal(0.0004, 0.01, T)
    raw[R.KF_D] = _long(pd.DataFrame({"Mkt-RF": md - 0.0001, "RF": 0.0001}, index=days), "main", "D")
    sm = rng.normal(0.0005, 0.013, T)
    raw["Portfolios_Formed_on_ME_Daily"] = pd.concat([
        _long(pd.DataFrame({"Lo 30": md + sm * 0.5, "Hi 30": md * 0.98}, index=days), "Average Value Weighted Returns -- Daily", "D"),
        _long(pd.DataFrame({"Lo 30": md + sm, "Hi 30": md + rng.normal(0.00005, 0.003, T)}, index=days), "Average Equal Weighted Returns -- Daily", "D")])
    d63 = days[days >= "1963-07-01"]
    raw["Portfolios_Formed_on_OP_Daily"] = _long(pd.DataFrame({"Hi 30": md[-len(d63):] + rng.normal(0.00003, 0.003, len(d63))}, index=d63),
                                                 "Average Value Weighted Returns -- Daily", "D")
    d27 = days[days >= "1926-11-01"]
    raw["6_Portfolios_ME_Prior_12_2_Daily"] = _long(pd.DataFrame({"BIG HiPRIOR": md[-len(d27):] + rng.normal(0.0001, 0.006, len(d27))}, index=d27),
                                                    "Average Value Weighted Returns -- Daily", "D")
    vm = km[km >= pd.Period("1963-07", "M")]
    raw["Portfolios_Formed_on_VAR"] = _long(pd.DataFrame({"Lo 20": rng.normal(0.008, 0.03, len(vm)), "Hi 20": rng.normal(0.009, 0.08, len(vm))},
                                                         index=vm.to_timestamp(how="end").normalize()), "Value Weight Returns -- Monthly", "M")
    fm = pd.date_range("1960-01-01", f"{end_year}-12-01", freq="MS")
    for iso, cc in list(R.CCY.items()) + [("USA", "US")]:
        r = np.clip(6 + np.cumsum(rng.normal(0, 0.3, len(fm))), 0.5, 20)
        if iso == "JPN":
            raw[f"IR3TIB01{cc}M156N"] = _fred(f"IR3TIB01{cc}M156N", fm[fm >= "1990-01-01"], r[fm >= "1990-01-01"])   # 늦게 시작 → 뺀다
        else:
            raw[f"IR3TIB01{cc}M156N"] = _fred(f"IR3TIB01{cc}M156N", fm, r)
        if iso != "AUS":                                                                                       # 월 CPI 없음 → 뺀다
            raw[f"CPI_{cc}"] = _fred(f"CPI_{cc}", fm, 50 * np.exp(np.cumsum(rng.normal(0.004, 0.003, len(fm)))))
    dd = pd.bdate_range("1971-01-01", f"{end_year}-12-31")
    for iso, (s, inv) in R.DEX.items():
        f = fxs[iso].dropna()
        lvl = pd.Series(np.r_[1.0, np.exp(-np.cumsum(np.log1p(f.to_numpy())))], index=pd.period_range(f.index[0] - 1, f.index[-1], freq="M"))   # 자국 통화당 달러(달말)
        mlv = lvl.reindex(pd.period_range("1971-01", f"{end_year}-12", freq="M")).bfill()
        dv = mlv.reindex(dd.to_period("M")).to_numpy()
        raw[s] = _fred(s, dd, (1 / dv) if inv else dv)
    names = pd.DataFrame([{"code": "TEST01", "name": "가짜 미국S&P500", "index_name": None, "hedged": False},
                          {"code": "TEST02", "name": "가짜 미국S&P500(H)", "index_name": None, "hedged": True},
                          {"code": "TEST03", "name": "가짜 미국S&P500퀄리티", "index_name": None, "hedged": False},
                          {"code": "TEST04", "name": "가짜 미국S&P500동일가중", "index_name": None, "hedged": False},
                          {"code": "TEST05", "name": "가짜 미국모멘텀", "index_name": None, "hedged": False},
                          {"code": "TEST06", "name": "가짜 미국러셀2000", "index_name": None, "hedged": False}])
    raw["names_now"], raw["names_ago"] = names, names
    return raw


@pytest.fixture(scope="module")
def raw():
    return synth_raw()


@pytest.fixture(scope="module")
def keep(raw):
    return R.q2(raw, R.q1(raw)["keep"])["keep"]


@pytest.fixture(scope="module")
def data(raw, keep):
    return R.build_f(raw, keep)


@pytest.fixture(scope="module")
def us(raw):
    return R.us_frames(raw)


class _Fast:
    def __init__(self, *a, **k):
        pass

    def fit(self, X, y):
        self.m = float(np.mean(y))
        return self

    def predict(self, X):
        return np.full(len(X), self.m) + 0.002 * np.tanh(X[:, 0])


@pytest.fixture
def fast_ml(monkeypatch):
    from sklearn import ensemble, neural_network
    monkeypatch.setattr(ensemble, "HistGradientBoostingRegressor", _Fast)
    monkeypatch.setattr(neural_network, "MLPRegressor", _Fast)
    monkeypatch.setattr(R, "ML_FIRST", pd.Period("1994-01", "M"))


class FakeStore:
    def __init__(self):
        self.j = {}

    def put_json(self, k, v):
        self.j[k] = json.loads(json.dumps(v, default=str))

    def get_json(self, k, default=None):
        return self.j.get(k, default)


def test_cells_match_design():
    cs = R.cells()
    assert [c["id"] for c in cs] == ["F0_H50", "F1_CARRY", "F2_PPP", "F3_CV", "F7_TRH", "F4_RIDGE", "F5_HGB", "F6_MLP",
                                     "E1_LVOL", "E2_QUAL", "E3_EQW", "E4_MOMB", "C1_JAN"]
    assert R.cells_hash(cs) == R.cells_hash(R.cells()) and R.PLAN_ISSUE == 314 and R.PREV_TRIALS == 665
    assert len(R.CCY) == 15 and "HKG" not in R.CCY and "SGP" not in R.CCY


def test_q1_q2_drop_countries(raw, keep):
    q1 = R.q1(raw)
    assert set(q1["뺀 나라"]) == {"AUT", "DNK", "AUS", "JPN"}                      # 환율 늦음·월 CPI 없음·금리 늦음
    q2 = R.q2(raw, q1["keep"])
    assert all(v > 0.999 for v in q2["상관"].values()) and set(keep) == set(q1["keep"])
    bad = dict(raw)
    s, inv = R.DEX["GBR"]
    bad[s] = raw[s].assign(value=raw[s]["value"].to_numpy()[::-1])                 # 엉터리 환율
    assert "GBR" in R.q2(bad, q1["keep"])["뺀 통화"]


def test_hedged_and_unhedged_legs(data):
    hed, unh = R.legs(data)
    t = pd.Period("1980-06", "M")
    c = "FRA"
    assert unh.loc[t, c] == pytest.approx((1 + data.us[t]) / (1 + data.fx.loc[t, c]) - 1)                 # 자국 통화가 오르면 미국 주식이 덜 번다
    assert hed.loc[t, c] == pytest.approx(data.us[t] + (data.rate.loc[t - 1, c] - data.rate.loc[t - 1, "USA"]) / 12)   # 전달 금리차
    assert data.rate.loc[t, c] < 1                                                                         # % → 소수


def test_release_lags(data):
    t = pd.Period("1990-06", "M")
    base_c, base_z = R.carry(data).loc[t], R.ppp_z(data).loc[t]
    e = data.copy()
    e.rate.loc[t] *= 3                                                     # 그 달 금리는 아직 안 쓴다
    e.cpi.loc[t - 1:t] *= 1.3                                              # CPI 2달 늦춤
    assert np.allclose(R.carry(e).loc[t], base_c) and np.allclose(R.ppp_z(e).loc[t], base_z, equal_nan=True)
    e.rate.loc[t - 1] *= 3
    assert not np.allclose(R.carry(e).loc[t], base_c)


def test_build_cuts_at_1999(data):
    assert data.fx.index.max() == pd.Period("1999-12", "M")
    bad = data.copy()
    bad.us = pd.concat([bad.us, pd.Series([0.01], index=pd.PeriodIndex([pd.Period("2000-01", "M")]))])
    with pytest.raises(R13DiscoveryCut()):
        bad.check()


def R13DiscoveryCut():
    from quant.forecast import round13
    return round13.DiscoveryCut


def test_rules_and_fixed_plan(data):
    cs = {c["id"]: c for c in R.cells()}
    plan, t0s = R.f_plan(data, cs["F0_H50"])
    c = plan.columns[0]
    p = plan[c].dropna()
    assert p.iloc[0] == 0.5 and all(m.month == 12 for m in p.index[1:])        # 첫 달과 해마다 12월 말
    plan, t0s = R.f_plan(data, cs["F1_CARRY"])
    cr = R.carry(data)
    ch = plan.stack().dropna()
    for (m, iso), h in list(ch.items())[:30]:
        x = cr.loc[m, iso]
        assert h == (0.8 if x > 0.01 else 0.2 if x < -0.01 else 0.5)
    tgt, _ = R.f_target(data, cs["F7_TRH"])
    assert set(np.unique(tgt.stack().dropna())) <= {0.2, 0.8}
    p2, t2 = R.f_plan(data, cs["F2_PPP"])
    assert min(t2) >= pd.Period("1979-12", "M")                               # z는 기록 60달 뒤부터
    late = data.copy()
    late.fx.loc[late.fx.index < pd.Period("1977-01", "M"), "CAN"] = np.nan     # 늦게 시작하는 통화도 z가 나온다
    z = R.ppp_z(late)
    assert z["CAN"].first_valid_index() == pd.Period("1977-01", "M") + 59


def test_book_costs_and_drop_before():
    idx = pd.period_range("1989-11", periods=4, freq="M")
    hed = pd.DataFrame({"FRA": [0.0, 0.0, 0.10, 0.0]}, index=idx)
    unh = pd.DataFrame({"FRA": [0.0, 0.0, 0.0, 0.05]}, index=idx)
    plan = pd.DataFrame({"FRA": [0.8, np.nan, np.nan, np.nan]}, index=idx)
    nav, ref, ntr = R.book_f(hed, unh, plan, pd.Series({"FRA": idx[0]}), fees=False)
    v1 = 1 - 2 * 0.8 * R.COST_OLD
    assert nav["FRA"].tolist() == pytest.approx([1.0, v1, v1 * (0.8 * 1.10 + 0.2), v1 * (0.8 * 1.10 + 0.2 * 1.05)])
    assert ref["FRA"].tolist() == pytest.approx([1.0, 1.0, 1.0, 1.05]) and ntr[0] == 1
    cut, _, _ = R.book_f(hed, unh, plan, pd.Series({"FRA": idx[0]}), fees=False, drop_before=pd.Period("1990-01", "M"))
    assert cut["FRA"].dropna().tolist() == pytest.approx([1.0, (1 - 2 * 0.8 * R.COST_NEW) * (0.8 * 1.0 + 0.2 * 1.05)])   # 그때 목표(0.8)로 연다


def test_s0_uses_only_te():
    ix = pd.date_range("1970-01-31", periods=360, freq="ME")
    rng = np.random.default_rng(3)
    ref = pd.Series(np.cumprod(1 + rng.normal(0.008, 0.04, 360)), index=ix)
    ex = rng.normal(0.0, 0.015, 360)
    nav = pd.Series(np.cumprod((1 + ref.pct_change().fillna(0).to_numpy()) + ex), index=ix)
    nav2 = pd.Series(np.cumprod((1 + ref.pct_change().fillna(0).to_numpy()) + ex + 0.004), index=ix)     # 평균만 다름
    assert R.te_of(nav, ref) == pytest.approx(R.te_of(nav2, ref), rel=0.02)
    g = R.s0(0.05, 26, 0.002, 0.04)
    assert g["mu_star"] == pytest.approx(max(0.25, g["bar"]) * 0.05 + 0.002) and g["bar"] == pytest.approx(0.62, abs=0.01) and g["ok"]
    assert not R.s0(0.08, 36, 0.0, 0.02)["ok"]


def test_c1_and_e_books(raw, us):
    cs = {c["id"]: c for c in R.cells()}
    small, f = R.leg_series(raw, cs["C1_JAN"])
    assert f == "D" and small.index[0] >= pd.Timestamp("1927-07-01")
    nav, ref, info = R.c1_book(us, small)
    assert info["switches_per_year"] == pytest.approx(2.0, abs=0.1) and nav.index[0] <= pd.Timestamp("1927-07-05")
    assert R.c1_turnover(pd.Timestamp("1927-07-01"), pd.Timestamp("1975-05-01")) == pytest.approx(0.03)
    leg, f = R.leg_series(raw, cs["E1_LVOL"])
    assert f == "M" and leg.index[0] == pd.Period("1963-07", "M")             # 일 판이 없으면 달 판
    nav, ref = R.e_book(us, leg, f, cs["E1_LVOL"])
    assert nav.index[0] == pd.Timestamp("1963-06-30")
    leg3, f3 = R.leg_series(raw, cs["E3_EQW"])
    ew = raw["Portfolios_Formed_on_ME_Daily"].query("section.str.contains('Equal') and series == 'Hi 30'", engine="python")
    assert leg3.iloc[0] == pytest.approx(ew.set_index("date")["value"].loc[leg3.index[0]])     # 동일가중 표


def test_feasible(raw):
    fe = R.feasible(raw)
    assert fe["F1_CARRY"]["ok"] and fe["E2_QUAL"]["ok"] and fe["C1_JAN"]["ok"] and not fe["E1_LVOL"]["ok"]    # 저변동 ETF 없음
    no_h = dict(raw, names_now=raw["names_now"][raw["names_now"]["code"] != "TEST02"])
    assert not R.feasible(no_h)["F0_H50"]["ok"]


def test_leak_test_passes_and_catches_peek(data, fast_ml, monkeypatch):
    res = R.leak_test(data, fast=3, slow=1, ids=("F0_H50", "F1_CARRY", "F2_PPP", "F7_TRH", "F5_HGB"))
    assert res["pass"], res
    real = R.carry
    monkeypatch.setattr(R, "carry", lambda d: real(d).shift(-1))              # 일부러 다음 달 금리를 씀
    bad = R.leak_test(data, fast=3, ids=("F1_CARRY",))
    assert not bad["pass"]


def test_ml_embargo(data, fast_ml, monkeypatch):
    from sklearn import linear_model
    fits = []

    class Rec(linear_model.Ridge):
        def fit(self, X, y):
            fits.append((len(y), float(np.sum(y))))
            return super().fit(X, y)
    monkeypatch.setattr(linear_model, "Ridge", Rec)
    R.ml_predict(data, "ridge")
    base = list(fits)
    fits.clear()
    e = data.copy()
    e.us.loc[pd.Period("1995-11", "M")] = 0.5                                  # 1995-10 라벨(다음 달 = 11월)부터 바뀜
    R.ml_predict(e, "ridge")
    years = list(range(1994, 2000))
    same = {y: base[i] == pytest.approx(fits[i]) for i, y in enumerate(years)}
    assert same[1994] and same[1995] and same[1996] and not same[1997]


def test_gates_only_run(raw, fast_ml, monkeypatch, tmp_path):
    from quant.kr import oneshot
    monkeypatch.setattr(R, "load_raw", lambda store: (raw, {"ff": {}, "macro": {}}))
    monkeypatch.setattr(R, "leak_test", lambda d, **k: {"pass": True, "줄별": {}, "힘": 0.1})
    monkeypatch.setattr(oneshot, "acquire", lambda *a, **k: (_ for _ in ()).throw(AssertionError("관문만인데 잠갔다")))
    assert R.run(object(), FakeStore(), ids={"R14_GATES"}, sha="t", out=tmp_path, log=lambda *_: None) == 0
    md = (tmp_path / "r14.md").read_text()
    assert "규칙 수익 계산 없음" in md and "μ*" in md and "E1_LVOL" in md


def test_full_run_conditional_ml_not_counted(raw, fast_ml, monkeypatch, tmp_path):
    from quant.kr import oneshot
    st = FakeStore()
    order = []
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setattr(R, "load_raw", lambda store: (raw, {"ff": {}, "macro": {}}))
    monkeypatch.setattr(R, "leak_test", lambda d, **k: {"pass": True, "줄별": {}, "힘": 0.1})
    monkeypatch.setattr(oneshot, "taken", lambda conn, key: [])
    monkeypatch.setattr(oneshot, "acquire", lambda *a, **k: order.append(("lock", "lab/r14/cells.json" in st.j)))
    called = []
    real = R.ml_predict
    monkeypatch.setattr(R, "ml_predict", lambda *a, **k: called.append(a[1]) or real(*a, **k))
    assert R.run(None, st, ids={"R14"}, sha="t", out=tmp_path, log=lambda *_: None) == 0
    js = json.loads((tmp_path / "r14.json").read_text())
    assert order == [("lock", True)]
    rows = js["rows"]
    rule_pass = any(js["gate"]["cells"].get(n, {}).get("pass") for n in ("F1_CARRY", "F2_PPP", "F3_CV", "F7_TRH"))
    if not rule_pass:
        assert not called and not any(n in rows for n in ("F4_RIDGE", "F5_HGB", "F6_MLP"))      # 앞 단계 미통과 → 안 잼, N에도 없음
    assert js["meta"]["n_trials"] == 665 + len(rows)
    assert "E1_LVOL" not in rows                                                                  # S2(저변동 ETF 없음)로 안 잼
    assert len(st.j["lab/r14/promote.json"]["promote"]) <= 4


def test_late_rates_open_later_and_no_silent_drop(raw):
    late = dict(raw)
    s = "IR3TIB01NLM156N"
    late[s] = raw[s][raw[s]["date"] >= "1982-01-01"].reset_index(drop=True)        # 금리가 환율보다 늦게 시작(실제 네덜란드처럼)
    keep = R.q2(late, R.q1(late)["keep"])["keep"]
    d = R.build_f(late, keep)
    cs = {c["id"]: c for c in R.cells()}
    for cid in ("F0_H50", "F7_TRH"):
        plan, t0s = R.f_plan(d, cs[cid])
        assert t0s["NLD"] == pd.Period("1982-01", "M")                              # 헤지 판 금리가 생긴 달부터 연다(판정 #318 ①)
        r, ev = R.score_f(d, plan, t0s)
        assert r["ccy_scored"] == r["ccy_open"] == len(keep)                         # 장부와 기준이 같은 통화 바구니
        assert ev["navs"].notna().sum().equals(ev["refs"].notna().sum())
        assert r["switches_per_ccy_year"] < 1.5 if cid == "F0_H50" else True        # 해마다 한 번 맞춤


def test_book_stops_on_missing_return():
    idx = pd.period_range("1990-01", periods=3, freq="M")
    hed = pd.DataFrame({"FRA": [0.0, np.nan, 0.0]}, index=idx)
    unh = pd.DataFrame({"FRA": [0.0, 0.01, 0.0]}, index=idx)
    with pytest.raises(ValueError):
        R.book_f(hed, unh, pd.DataFrame({"FRA": [0.5, np.nan, np.nan]}, index=idx), pd.Series({"FRA": idx[0]}))


def test_dsr_cells_uses_own_length_and_family():
    from quant.lab import metrics as Mx
    from quant.lab import multitest as MT
    rng = np.random.default_rng(5)
    ex = {"A": pd.Series(rng.normal(0.002, 0.02, 300)), "B": pd.Series(rng.normal(0.0, 0.02, 300)), "C": pd.Series(rng.normal(0.003, 0.02, 860))}
    fam = {"A": "F", "B": "F", "C": "E"}
    out = MT.dsr_cells(ex, fam, 672)
    sr = {k: v.mean() / v.std() for k, v in ex.items()}
    var_f = max(float(np.var([sr["A"], sr["B"]], ddof=1)), 1 / 300)
    exp_a = Mx.deflated_sharpe(pd.Series(np.r_[1.0, np.cumprod(1 + ex["A"].to_numpy())]), 672, var_f)
    assert out["A"] == pytest.approx(exp_a)
    exp_c = Mx.deflated_sharpe(pd.Series(np.r_[1.0, np.cumprod(1 + ex["C"].to_numpy())]), 672, 1 / 860)    # 가족에 혼자면 1/T
    assert out["C"] == pytest.approx(exp_c)


def test_diag_runs_report_only(raw, monkeypatch, tmp_path):
    from quant.kr import oneshot
    monkeypatch.setattr(R, "load_raw", lambda store: (dict(raw), {"ff": {}, "macro": {}}))
    monkeypatch.setattr(oneshot, "acquire", lambda *a, **k: (_ for _ in ()).throw(AssertionError("진단인데 잠갔다")))
    st = FakeStore()
    assert R.run(None, st, ids={"R14_DIAG"}, sha="t", out=tmp_path, log=lambda *_: None) == 0
    js = st.j["lab/r14/diag318.json"]
    assert set(js["dsr_new"]) == {"F0_H50", "F1_CARRY", "F2_PPP", "F3_CV", "F7_TRH", "E2_QUAL", "C1_JAN"}
    assert "MOM" in js["rows"]["E2_QUAL"]["ff5_mom"]["betas"] and "RMW" in js["rows"]["E2_QUAL"]["ff5_mom"]["betas"]
    assert "보고만" in (tmp_path / "r14_diag.md").read_text()



def test_ff5_mom_requires_momentum(raw):
    """모멘텀이 없으면 줄인 모형을 'FF5 + 모멘텀'으로 내지 않는다(Codex #319)."""
    from quant.forecast import round14_diag as D
    days = pd.bdate_range("1963-07-01", "1999-12-31")
    nav = pd.Series(np.cumprod(1 + np.random.default_rng(3).normal(0.0004, 0.01, len(days))), index=days)
    ref = pd.Series(np.cumprod(1 + np.random.default_rng(4).normal(0.0004, 0.01, len(days))), index=days)
    ok = D.ff5_alpha(raw, nav, ref)
    assert ok["factors"] == list(D.FACTORS) and ok["months"] > 400
    no_mom = {k: v for k, v in raw.items() if k != "F-F_Momentum_Factor"}
    assert "unavailable" in D.ff5_alpha(no_mom, nav, ref)
