"""13차(설계 #300) 발견 라운드: 합성 자료(켄 프렌치 나라 묶음·미국·실러·JST·KRX 이름과 같은 모양)만, 인터넷 없음."""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from quant.forecast import round13 as R

SEC = "Value-Weight Dollar Returns All 4 Data Items Not Reqd"
LATE = {"AUT": "1987-01", "DNK": "1989-01"}                                   # 실제 자료처럼 늦게 시작하는 나라
JST_ISOS = ("AUS", "BEL", "CAN", "DNK", "FRA", "DEU", "ITA", "JPN", "NLD", "NOR", "ESP", "SWE", "CHE", "GBR", "FIN", "USA")


def _long(df: pd.DataFrame, section: str, freq: str) -> pd.DataFrame:
    s = df.stack(future_stack=True).dropna().reset_index()
    s.columns = ["date", "series", "value"]
    s["section"], s["freq"] = section, freq
    return s[["section", "freq", "date", "series", "value"]]


def synth_raw(end_year: int = 2003, seed: int = 0) -> dict:
    rng = np.random.default_rng(seed)
    months = pd.period_range("1975-01", f"{end_year}-12", freq="M")
    me = months.to_timestamp(how="end").normalize()
    n = len(months)
    common = rng.normal(0.008, 0.04, n)
    H, X = {}, {}
    for iso in R.PAIRS + ("FIN",):
        r = 0.6 * common + rng.normal(0.002, 0.04, n)
        div = np.clip(rng.normal(0.003, 0.0005, n), 0.0005, 0.008)
        H[iso], X[iso] = r, r - div
    def bundle(vals):
        parts = []
        for iso, v in vals.items():
            keep = months >= pd.Period(LATE.get(iso, "1975-01"), "M")
            parts.append(pd.DataFrame({"iso": iso, "country": iso, "section": "Value-Weight Local Returns All 4 Data Items Not Reqd", "freq": "M",
                                       "date": me, "series": "Mkt", "value": v * 2})[keep])
            parts.append(pd.DataFrame({"iso": iso, "country": iso, "section": SEC, "freq": "M", "date": me, "series": "Mkt", "value": v})[keep])
            parts.append(pd.DataFrame({"iso": iso, "country": iso, "section": "Value-Weight Dollar Returns All 4 Data Items Required", "freq": "M",
                                       "date": me, "series": "Mkt", "value": v * 0.5}))
        return pd.concat(parts, ignore_index=True)
    raw = {"ctry": bundle(H), "ctry_x": bundle(X)}
    km = pd.period_range("1926-07", f"{end_year}-12", freq="M")
    kme = km.to_timestamp(how="end").normalize()
    rU = rng.normal(0.008, 0.045, len(km))
    rU[-n:] = 0.7 * common + rng.normal(0.001, 0.02, n)
    raw[R.KF_M] = _long(pd.DataFrame({"Mkt-RF": rU - 0.004, "RF": 0.004, "SMB": 0.0}, index=kme), "main", "M")
    days = pd.bdate_range("1926-07-01", f"{end_year}-12-31")
    T = len(days)
    mkt = rng.normal(0.0004, 0.01, T)
    raw[R.KF_D] = _long(pd.DataFrame({"Mkt-RF": mkt - 0.0001, "RF": 0.0001}, index=days), "main", "D")
    raw["10_Industry_Portfolios_daily"] = _long(pd.DataFrame({"HiTec": mkt * 1.2 + rng.normal(0, 0.005, T), "NoDur": mkt * 0.8}, index=days),
                                                "Average Value Weighted Returns -- Daily", "D")
    raw["6_Portfolios_2x3_daily"] = _long(pd.DataFrame({"BIG LoBM": mkt + rng.normal(0.0001, 0.004, T), "SMALL LoBM": mkt}, index=days),
                                          "Average Value Weighted Returns -- Daily", "D")
    dm = km[km >= pd.Period("1927-07", "M")]
    raw["Portfolios_Formed_on_D-P"] = pd.concat([
        _long(pd.DataFrame({"Hi 30": rng.normal(0.009, 0.05, len(dm)), "Lo 30": rng.normal(0.008, 0.05, len(dm))},
                           index=dm.to_timestamp(how="end").normalize()), "Value Weight Returns -- Monthly", "M"),
        _long(pd.DataFrame({"Hi 30": rng.normal(0.01, 0.05, len(dm))}, index=dm.to_timestamp(how="end").normalize()), "Equal Weight Returns -- Monthly", "M")])
    sm = pd.date_range("1960-01-01", f"{end_year}-12-01", freq="MS")
    P = 50 * np.exp(np.cumsum(rng.normal(0.005, 0.035, len(sm))))
    D = P * np.clip(rng.normal(0.035, 0.005, len(sm)), 0.01, 0.07)
    raw["shiller"] = _long(pd.DataFrame({"P": P, "D": D}, index=sm), "x", "M")[["date", "series", "value"]]
    years = np.arange(1870, 2021)
    ky = {iso: pd.Series((1 + pd.Series(v, index=months)).groupby(months.year).prod() - 1) for iso, v in H.items()}
    jr = []
    for iso in JST_ISOS:
        tr = rng.normal(0.08, 0.2, len(years))
        if iso in ky:
            k = ky[iso].reindex(years)
            tr = np.where(k.notna(), k.to_numpy(), tr)
        dp = np.clip(rng.normal(0.045, 0.01, len(years)), 0.005, 0.12)
        for y, a, b in zip(years, tr, dp):
            if iso == "BEL" and 1914 <= y <= 1918:
                continue                                                      # 전쟁 빈 해
            jr += [(pd.Timestamp(f"{y}-12-31"), iso, "eq_tr", a), (pd.Timestamp(f"{y}-12-31"), iso, "eq_dp", b), (pd.Timestamp(f"{y}-12-31"), iso, "xrusd", 1.0)]
    raw["jst"] = pd.DataFrame(jr, columns=["date", "iso", "series", "value"])
    names = pd.DataFrame([{"code": "TEST01", "name": "가짜 미국배당다우존스", "index_name": None, "hedged": False},
                          {"code": "TEST02", "name": "가짜 미국나스닥100", "index_name": None, "hedged": False},
                          {"code": "TEST03", "name": "가짜 미국테크(H)", "index_name": None, "hedged": True}])
    raw["names_now"], raw["names_ago"] = names, names[names["code"] != "TEST03"].reset_index(drop=True)
    return raw


@pytest.fixture(scope="module")
def raw():
    return synth_raw()


@pytest.fixture(scope="module")
def data(raw):
    return R.build(raw)


class _Fast:
    def __init__(self, *a, **k):
        pass

    def fit(self, X, y):
        self.m = float(np.mean(y))
        return self

    def predict(self, X):
        return np.full(len(X), self.m) + 0.02 * np.tanh(X[:, 0])


@pytest.fixture
def fast_ml(monkeypatch):
    from sklearn import ensemble
    monkeypatch.setattr(ensemble, "HistGradientBoostingRegressor", _Fast)
    monkeypatch.setattr(R, "ML_FIRST", pd.Period("1994-01", "M"))


def _cheap_leak(monkeypatch):
    monkeypatch.setattr(R, "leak_test", lambda d, **k: {"pass": True, "줄별": {}, "힘(규칙 칸 모아서, 당긴 판이 같은 비율)": 0.1})


class FakeStore:
    def __init__(self):
        self.j = {}

    def put_json(self, k, v):
        self.j[k] = json.loads(json.dumps(v, default=str))

    def get_json(self, k, default=None):
        return self.j.get(k, default)


def test_cells_match_design():
    cs = R.cells()
    assert [c["id"] for c in cs] == ["A1_RM6", "A1_RM121", "A2_RMV", "A3_RVAL", "A4_VM", "A5_LREV", "B1_TILT_M", "B2_TILT_VM",
                                     "C1_RIDGE", "C2_HGB", "C3_AVG", "D1_HDIV", "D2_TECH", "D3_LGRW"]
    assert R.ROUND_TRIALS == len(cs) == 14 and R.PREV_TRIALS == 657 and R.PLAN_ISSUE == 300
    assert R.cells_hash(cs) == R.cells_hash(R.cells()) and len({c["hash"] for c in cs}) == 14
    assert len(R.PAIRS) == 17 and "USA" not in R.PAIRS


def test_build_cuts_at_1999(raw, data):
    assert data.rH.index.max() == pd.Period("1999-12", "M") and data.rH.index.min() == pd.Period("1975-01", "M")
    assert list(data.rH.columns) == list(R.PAIRS) and data.rH.drop(columns=list(LATE)).notna().all().all()
    assert data.rH.iloc[0, 0] == pytest.approx(raw["ctry"].query("iso == 'AUS' and section == @SEC")["value"].iloc[0])   # 달러 'Not Reqd' 표(현지 통화 표가 앞에 있어도)
    assert data.rH["AUT"].first_valid_index() == pd.Period("1987-01", "M") and data.rX["DNK"].first_valid_index() == pd.Period("1989-01", "M")
    bad = data.copy()
    bad.rU = pd.concat([bad.rU, pd.Series([0.01], index=pd.PeriodIndex([pd.Period("2000-01", "M")]))])
    with pytest.raises(R.DiscoveryCut):
        bad.check()
    fr = R.d_frames(raw)
    assert fr["mkt_d"].index.max() <= pd.Timestamp("1999-12-31") and fr["D1_HDIV"].index.max() == pd.Period("1999-12", "M")


def test_dividend_yields(data):
    dy = R.h_dy(data)
    t = pd.Period("1980-06", "M")
    assert dy.loc[t, "JPN"] == pytest.approx((data.rH - data.rX).loc[t - 11:t, "JPN"].sum())
    assert dy.loc[pd.Period("1975-11", "M")].isna().all() and dy.loc[pd.Period("1975-12", "M")].drop(list(LATE)).notna().all()
    assert dy["AUT"].first_valid_index() == pd.Period("1987-12", "M")
    u = R.us_dy(data)
    for t, q in (("1975-01", "1974-09"), ("1975-03", "1974-09"), ("1975-04", "1974-12"), ("1975-06", "1974-12"), ("1975-07", "1975-03")):
        assert u.loc[pd.Period(t, "M")] == pytest.approx(data.D.loc[pd.Period(q, "M")] / data.P.loc[pd.Period(t, "M")])


def _S(cols=("AUS", "JPN"), n=8, **series):
    idx = pd.period_range("1990-01", periods=n, freq="M")
    S = {}
    for k, v in series.items():
        key = {"m6": 6, "m3": 3, "m121": "12-1", "m60": 60}.get(k, k)
        S[key] = pd.DataFrame({c: v for c in cols}, index=idx, dtype=float)
    return S


def test_buffer_unanimity_and_keep():
    nan = np.nan
    S = _S(m6=[nan, 0.06, 0.03, -0.02, -0.06, 0.0, 0.051, 0.05])
    plan, t0s = R.rule_plan(S, {"rule": "mom", "L": 6, "buf": 0.05})
    assert set(t0s) == {pd.Period("1990-02", "M")}
    assert plan["AUS"].tolist()[:8] == pytest.approx([nan, 1.0, nan, nan, 0.0, nan, 1.0, nan], nan_ok=True)   # 완충 넘을 때만, 그 사이는 그대로
    S = _S(m3=[0.1, 0.1, -0.1, -0.1, 0.1, 0.1, 0.1, 0.1], m6=[0.1, 0.1, -0.1, 0.1, 0.1, 0.1, 0.1, 0.1], m121=[0.1, -0.1, -0.1, -0.1, 0.1, 0.1, 0.1, 0.1])
    plan, _ = R.rule_plan(S, {"rule": "unan", "Ls": [3, 6, "12-1"]})
    assert plan["JPN"].tolist() == pytest.approx([1.0, nan, 0.0, nan, 1.0, nan, nan, nan], nan_ok=True)      # 셋 다 같은 쪽일 때만


def test_value_reversal_and_vm_rules():
    nan = np.nan
    S = _S(vpct=[nan, 0.75, 0.5, 0.29, 0.31, 0.7, 0.69, 0.1], m121=[0.0] * 8)
    plan, t0s = R.rule_plan(S, {"rule": "val", "hi": 0.7, "lo": 0.3})
    assert t0s["AUS"] == pd.Period("1990-02", "M") and plan["AUS"].tolist()[1:7] == pytest.approx([1.0, nan, 0.0, nan, 1.0, nan], nan_ok=True)
    S = _S(lpct=[0.1, 0.5, 0.85, 0.3, 0.15, 0.5, 0.5, 0.5])
    plan, _ = R.rule_plan(S, {"rule": "lrev", "lo": 0.2, "hi": 0.8})
    assert plan["AUS"].tolist()[:5] == pytest.approx([1.0, nan, 0.0, nan, 1.0], nan_ok=True)              # 바닥 → H, 꼭대기 → U
    S = _S(m121=[0.06, 0.06, 0.02, -0.06, -0.06, 0.06, 0.06, 0.06], vpct=[0.6, 0.4, 0.6, 0.4, 0.6, 0.6, 0.6, 0.6])
    plan, _ = R.rule_plan(S, {"rule": "mv", "buf": 0.05, "mid": 0.5})
    assert plan["AUS"].tolist()[:6] == pytest.approx([1.0, nan, nan, 0.0, nan, 1.0], nan_ok=True)         # 둘이 같은 쪽일 때만


def test_tilt_rules_rebalance_only_on_change():
    nan = np.nan
    S = _S(m121=[0.06, 0.07, 0.0, 0.0, -0.05, -0.2, 0.05, 0.05])
    plan, t0s = R.rule_plan(S, {"rule": "tilt_m", "w": [0.2, 0.5, 0.8], "buf": 0.05})
    assert plan["AUS"].tolist() == pytest.approx([0.8, nan, 0.5, nan, 0.2, nan, 0.8, nan], nan_ok=True)
    S = _S(m121=[0.1, 0.1, 0.1, -0.1, -0.1, 0.1, 0.1, 0.1], vpct=[0.5, 0.6, 0.4, 0.4, 0.6, 0.6, 0.6, 0.6])
    plan, _ = R.rule_plan(S, {"rule": "tilt_vm", "step": [0.15, 0.15], "band": 0.15})
    # 목표 0.65 → 0.8 → 0.5 → 0.2 → 0.5 → 0.8: 처음은 맞춤, 직전에 맞춘 목표와 0.15 차이는 안 맞추고 0.15 넘게(0.3 이상) 바뀔 때만
    assert plan["AUS"].tolist()[:6] == pytest.approx([0.65, nan, nan, 0.2, 0.5, 0.8], nan_ok=True)


def test_book_costs_fees_and_start_in_u():
    idx = pd.period_range("1989-11", periods=4, freq="M")
    rH = pd.DataFrame({"AUS": [0.0, 0.0, 0.10, 0.0]}, index=idx)
    rU = pd.Series([0.0, 0.0, 0.0, 0.05], index=idx)
    plan = pd.DataFrame({"AUS": [1.0, 0.0, np.nan, np.nan]}, index=idx)
    nav, ntr = R.book_pairs(rH, rU, plan, pd.Series({"AUS": idx[0]}), fees=False)
    v1 = 1 - 2 * R.COST_OLD                                  # 1989-11 말 U → H 통째(2배 × 편도 0.50%)
    v2 = v1 * (1 - 2 * R.COST_OLD)                           # 1989-12 말 H → U(아직 1990 전)
    assert nav["AUS"].tolist() == pytest.approx([1.0, v1, v2, v2 * 1.05])
    assert ntr[0] == 2
    nav_f, _ = R.book_pairs(rH, rU, pd.DataFrame({"AUS": [np.nan] * 4}, index=idx), pd.Series({"AUS": idx[0]}))
    assert nav_f["AUS"].iloc[-1] == pytest.approx(1.05 * (1 - R.FEE_U / 12) ** 3)   # 보수는 달마다 1/12, 시작은 U
    late = pd.period_range("1990-01", periods=2, freq="M")
    nav2, _ = R.book_pairs(pd.DataFrame({"AUS": [0.0, 0.0]}, index=late), pd.Series([0.0, 0.0], index=late),
                           pd.DataFrame({"AUS": [0.5, np.nan]}, index=late), pd.Series({"AUS": late[0]}), fees=False)
    assert nav2["AUS"].iloc[-1] == pytest.approx(1 - 2 * 0.5 * R.COST_NEW)   # 1990부터 0.25%, 절반만 옮김


def test_late_pair_opens_later(data):
    S = R.signals(data)
    plan, t0s = R.rule_plan(S, R.cells()[6])                # B1: 12-1이 준비된 달
    assert t0s["AUT"] == pd.Period("1987-12", "M") and t0s["JPN"] == pd.Period("1975-12", "M")
    navs, ntr = R.book_pairs(data.rH, data.rU, plan, t0s)
    assert navs["AUT"].loc[:pd.Period("1987-11", "M")].isna().all() and navs.loc[pd.Period("1987-12", "M"), "AUT"] == 1.0
    p = R.pooled(navs)
    t = pd.Period("1980-06", "M")
    exp = navs.drop(columns=["AUT", "DNK"]).pct_change(fill_method=None).loc[t].mean()
    assert p.pct_change().loc[t.to_timestamp(how="end").normalize()] == pytest.approx(exp)   # 그 달 열린 쌍만 평균
    st = R.structure(plan, t0s)
    assert st["pairs"]["AUT"] == 1.0 and st["pooled"] == 1.0                # 기울이기는 늘 ≥ 0.2
    v, t3 = R.rule_plan(S, R.cells()[3])                    # A3: 배당수익률 12개월 + 기록 120개월이 쌓인 뒤
    assert t3["AUT"] == pd.Period("1997-11", "M") and t3["DNK"] == pd.Period("1999-11", "M") and t3["JPN"] == pd.Period("1985-11", "M")
    r3, _ = R.score_cell_pairs(data, v, t3)
    assert "DNK" not in r3["_pairs"] and r3["pairs_open"] == 17 and r3["pairs_scored"] == 16   # 1년 구간이 없는 쌍은 쌍별 통계에서 뺀다
    mix = R.mix_plan(t0s)
    assert mix.loc[pd.Period("1987-12", "M"), "AUT"] == 0.5 and np.isnan(mix.loc[pd.Period("1986-12", "M"), "AUT"])


def test_structure_share():
    idx = pd.period_range("1990-01", periods=37, freq="M")
    plan = pd.DataFrame({"AUS": np.nan, "JPN": np.nan}, index=idx)
    plan.loc[idx[0], "AUS"] = 1.0                            # AUS는 늘 H
    plan.loc[idx[24], "JPN"] = 1.0                           # JPN은 마지막 1년만 H
    st = R.structure(plan, pd.Series({"AUS": idx[0], "JPN": idx[0]}), idx[-1])
    assert st["pairs"]["AUS"] == 1.0
    assert st["pairs"]["JPN"] == pytest.approx(10 / 25)      # 25개 구간 중 H가 3달 이상 든 것(평균 ≥ 0.2) 10개
    assert st["pooled"] == 1.0 and st["need_win"] == pytest.approx(0.55)


def test_halves_need_a_year_each():
    ix = pd.date_range("1986-01-31", periods=48, freq="ME")
    nav = pd.Series(np.linspace(1, 2, 48), index=ix)
    ref = pd.Series(np.linspace(1, 1.5, 48), index=ix)
    h1, h2 = R.halves(nav, ref, R.HALF)
    assert h1 > 0 and h2 > 0
    h1, h2 = R.halves(nav.loc["1988-06":], ref.loc["1988-06":], R.HALF)
    assert np.isnan(h1) and h2 > 0                            # 앞 절반이 없으면 빈 값 = 미달


def test_ml_embargo_and_power(data, fast_ml, monkeypatch):
    from sklearn import linear_model
    fits = []

    class Rec(linear_model.Ridge):
        def fit(self, X, y):
            out = super().fit(X, y)
            fits.append((len(y), float(np.sum(y)), out.coef_.copy()))
            return out
    monkeypatch.setattr(linear_model, "Ridge", Rec)
    assert R.train_cut(1996) == pd.Period("1995-07", "M")
    S = R.signals(data)
    R.ml_predict(data, S)
    base = list(fits)
    fits.clear()
    bad = data.copy()
    hit = (bad.rH.index >= pd.Period("1995-11", "M")) & (bad.rH.index <= pd.Period("1995-12", "M"))
    bad.rH.loc[hit] = 0.5
    R.ml_predict(bad, R.signals(bad))
    years = list(range(1994, 2000))
    same = {y: base[i][0] == fits[i][0] and base[i][1] == pytest.approx(fits[i][1]) and np.allclose(base[i][2], fits[i][2]) for i, y in enumerate(years)}
    assert same[1994] and same[1995] and same[1996]           # 1996년 모델은 1995-10까지 끝나는 라벨만
    assert not same[1997]                                     # 1997년 모델은 그 달을 본다(검사의 힘)


def test_leak_test_passes_with_power(data, fast_ml):
    res = R.leak_test(data, fast=3, slow=1, ids=("A1_RM6", "A3_RVAL", "A5_LREV", "B2_TILT_VM", "C3_AVG", "D2_TECH"))
    assert res["pass"], res
    assert res["힘(규칙 칸 모아서, 당긴 판이 같은 비율)"] < 1.0


def test_leak_test_catches_future_peek(data, monkeypatch):
    real = R.cum

    def peek(r, L):
        out = real(r, L)
        return out.shift(-2) if L == "12-1" else out           # 일부러 다음 달 수익이 든 값을 씀
    monkeypatch.setattr(R, "cum", peek)
    res = R.leak_test(data, fast=3, ids=("A1_RM121",))
    assert not res["pass"] and res["줄별"]["A1_RM121"]["t 뒤"] < 1.0


def test_jst_usd_and_annual_book():
    jst = pd.DataFrame([(pd.Timestamp("1900-12-31"), "FRA", "eq_tr", 0.10), (pd.Timestamp("1901-12-31"), "FRA", "eq_tr", 0.10),
                        (pd.Timestamp("1900-12-31"), "FRA", "xrusd", 5.0), (pd.Timestamp("1901-12-31"), "FRA", "xrusd", 5.5),
                        (pd.Timestamp("1900-12-31"), "USA", "eq_tr", 0.05), (pd.Timestamp("1901-12-31"), "USA", "eq_tr", 0.07),
                        (pd.Timestamp("1900-12-31"), "USA", "xrusd", 1.0), (pd.Timestamp("1901-12-31"), "USA", "xrusd", 1.0),
                        (pd.Timestamp("1900-12-31"), "FRA", "eq_dp", 0.04), (pd.Timestamp("1900-12-31"), "USA", "eq_dp", 0.03)],
                       columns=["date", "iso", "series", "value"])
    usd, dp = R.jst_frames(jst)
    assert usd.loc[1901, "FRA"] == pytest.approx(1.1 * 5.0 / 5.5 - 1)        # 프랑 약세만큼 달러 수익이 준다
    assert usd.loc[1901, "USA"] == pytest.approx(0.07) and dp.loc[1900, "FRA"] == 0.04
    yrs = list(range(1900, 1905))
    rH = pd.Series([np.nan, 0.10, np.nan, 0.10, 0.0], index=yrs)
    rU = pd.Series([np.nan, 0.0, 0.0, 0.0, 0.0], index=yrs)
    plan = pd.Series([1.0, np.nan, np.nan, np.nan, np.nan], index=yrs)
    out = R.jst_pair_returns(rH, rU, plan, pd.Series(True, index=yrs))
    assert out.loc[1901] == pytest.approx((1 - 2 * R.JST_COST) * 1.10 * (1 - R.FEE_H) - 1)
    assert np.isnan(out.loc[1902]) and out.loc[1903] == pytest.approx(1.10 * (1 - R.FEE_H) - 1)   # 빈 해는 건너뜀


def test_jst_odd_years_become_missing():
    usd = pd.DataFrame({"DEU": [0.1, 1e9, 0.05], "USA": [0.02, 0.03, -0.97]}, index=[1922, 1923, 1924])
    clean, odd = R.jst_clean(usd)
    assert np.isnan(clean.loc[1923, "DEU"]) and np.isnan(clean.loc[1924, "USA"]) and clean.loc[1922, "DEU"] == 0.1
    assert odd == {"DEU": [1923], "USA": [1924]}


def test_jst_check_runs(raw):
    r = R.jst_check(raw["jst"], ["AUS", "BEL", "JPN"], "B1_TILT_M")
    assert r["countries"] == 3 and r["years"] >= 80 and "diff" in r
    assert R.jst_check(raw["jst"], ["AUS"], "A3_RVAL")["years"] >= 70        # 가치 백분위는 10년이 쌓인 뒤부터


def test_feasible_needs_unhedged_one_year(raw):
    fe = R.feasible(raw)
    assert fe["D1_HDIV"]["ok"] and fe["D3_LGRW"]["ok"] and fe["D2_TECH"]["ok"]   # D2: 나스닥100(환노출)이 둘 다에
    only_h = dict(raw, names_now=raw["names_now"][raw["names_now"]["code"] == "TEST03"])
    assert not R.feasible(only_h)["D2_TECH"]["ok"]                               # 환헤지만 있으면 안 됨
    assert not R.feasible(dict(raw, names_ago=None))["D1_HDIV"]["ok"]


def test_score_pairs_and_d(data, raw):
    S = R.signals(data)
    plan, t0s = R.rule_plan(S, R.cells()[6])                # B1
    r, ev = R.score_cell_pairs(data, plan, t0s)
    assert set(r["_pairs"]) == set(R.PAIRS) and 0 <= r["pair_chain_pos_share"] <= 1 and r["n_windows"] > 100
    assert r["switches_per_pair_year"] > 0 and ev["pooled"].index[0] == min(t0s).to_timestamp(how="end").normalize()
    chk = R.checks_pairs(data, plan, t0s, r, ml=False)
    assert {"alpha", "vs_mix", "ok"} <= set(chk["sel"]) and {"breakeven", "late_1m", "old_cost_x2"} <= set(chk["rob"])
    fr = R.d_frames(raw)
    for cid in ("D1_HDIV", "D2_TECH"):
        rd, nav, ref = R.score_cell_d(fr, cid)
        assert "chain_diff_no_gd" in rd and nav.index[0] <= pd.Timestamp("1927-07-31") and rd["n_windows"] > 800
    late, _ = R.d_book(fr, "D2_TECH", delay=1)
    assert late.index[0] > pd.Timestamp("1927-07-15")


def test_econ_gate():
    base = {"win": 0.6, "chain_diff": 0.01, "chain_diff_no_block": 0.005, "half1": 0.01, "half2": 0.01, "no_jpn_chain_diff": 0.01,
            "pair_win_median": 0.56, "pair_chain_pos_share": 12 / 17, "chain_diff_no_gd": 0.01}
    assert R.econ_ok(base, "A") and R.econ_ok(base, "D")
    assert not R.econ_ok(dict(base, no_jpn_chain_diff=-0.001), "A")
    assert not R.econ_ok(dict(base, pair_chain_pos_share=11 / 17), "B")         # 2/3 미만
    assert not R.econ_ok(dict(base, half1=float("nan")), "C")                  # 앞 절반을 못 재면 미달
    assert not R.econ_ok(dict(base, chain_diff_no_gd=-0.001), "D")


def test_promote_caps_and_ml_order():
    cs = R.cells()
    rows = {c["name"]: {"chain_diff": 0.01} for c in cs}
    rows["C1_RIDGE"]["chain_diff"] = 0.005
    rows["C2_HGB"]["chain_diff"] = 0.02
    gate = {"cells": {c["name"]: {"pass": True, "dsr": 0.9 - i * 0.01} for i, c in enumerate(cs)}}
    out = R.promote_list(gate, rows, cs)
    assert out == ["A1_RM6", "A1_RM121", "B1_TILT_M", "B2_TILT_VM"]           # 4칸, 가족마다 2
    gate = {"cells": {n: {"pass": n in ("C1_RIDGE", "C2_HGB", "B1_TILT_M", "D1_HDIV", "D2_TECH"), "dsr": 0.8} for n in rows}}
    out = R.promote_list(gate, rows, cs)
    assert "C1_RIDGE" not in out and "C2_HGB" in out and sum(x.startswith("D") for x in out) == 1


def test_data_gates_pass(raw, fast_ml, monkeypatch):
    _cheap_leak(monkeypatch)
    g = R.data_gates(raw, {"names": {"2026-11-30": {"kept": 3}}})
    assert g["pass"], {k: v for k, v in g.items() if isinstance(v, dict) and not v.get("pass")}
    assert g["Q1 나라 자료"]["늦게 시작(그 달부터 연다)"] == {"AUT": "1987-01", "DNK": "1989-01"} and g["Q1 나라 자료"]["쌍 × 연(S3)"] < 425
    assert g["Q2 JST 맞춤"]["⑥에 쓰는 나라"] and all(v > 0.99 for v in g["Q2 JST 맞춤"]["상관"].values())
    bad = dict(raw, ctry=raw["ctry"][~((raw["ctry"]["iso"] == "ITA") & (raw["ctry"]["date"] == pd.Timestamp("1980-03-31")))])
    g = R.data_gates(bad, {})
    assert not g["Q1 나라 자료"]["pass"] and g["Q1 나라 자료"]["시작 뒤 빈 달"] == {"ITA": 1} and not g["pass"]


def test_run_gates_only_never_locks(raw, fast_ml, monkeypatch, tmp_path):
    from quant.kr import oneshot
    _cheap_leak(monkeypatch)
    monkeypatch.setattr(R, "load_raw", lambda store: (raw, {"ff": {}, "longrun": {}, "names": {}}))
    monkeypatch.setattr(oneshot, "acquire", lambda *a, **k: (_ for _ in ()).throw(AssertionError("관문만인데 잠갔다")))
    assert R.run(object(), FakeStore(), ids={"R13_GATES"}, sha="t", out=tmp_path, log=lambda *_: None) == 0
    md = (tmp_path / "r13.md").read_text()
    assert "규칙 수익 계산 없음" in md and "0.55/s" in md


def test_run_prechecks_then_lock_then_measure(raw, fast_ml, monkeypatch, tmp_path):
    from quant.kr import oneshot
    _cheap_leak(monkeypatch)
    st = FakeStore()
    order = []
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setattr(R, "load_raw", lambda store: (raw, {"ff": {}, "longrun": {}, "names": {}}))
    monkeypatch.setattr(oneshot, "taken", lambda conn, key: [])
    monkeypatch.setattr(oneshot, "acquire", lambda *a, **k: order.append(("lock", "lab/r13/cells.json" in st.j, k["data_version"])))

    def stop(*a, **k):
        order.append("measure")
        raise SystemExit("멈춤(테스트)")
    monkeypatch.setattr(R, "score", stop)
    with pytest.raises(SystemExit):
        R.run(object(), st, ids={"R13"}, sha="t", out=tmp_path, log=lambda *_: None)
    assert order[0][0] == "lock" and order[0][1] and order[0][2].startswith("cells:") and order[1] == "measure"
    saved = st.j["lab/r13/cells.json"]
    assert len(saved["cells"]) == 14 and set(saved["excluded"]) == {n for n, p in saved["pre"].items() if not p["measure"]}


def test_full_run_writes_report(raw, fast_ml, monkeypatch, tmp_path):
    from quant.kr import oneshot
    _cheap_leak(monkeypatch)
    st = FakeStore()
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setattr(R, "load_raw", lambda store: (raw, {"ff": {}, "longrun": {}, "names": {}}))
    monkeypatch.setattr(oneshot, "taken", lambda conn, key: [])
    monkeypatch.setattr(oneshot, "acquire", lambda *a, **k: None)
    monkeypatch.setattr(R, "lock_count", lambda conn: 0)
    assert R.run(None, st, ids={"R13"}, sha="t", out=tmp_path, log=lambda *_: None) == 0
    md = (tmp_path / "r13.md").read_text()
    js = json.loads((tmp_path / "r13.json").read_text())
    assert "확인으로 올리는 칸" in md and js["meta"]["n_trials"] == 657 + js["meta"]["measured"]
    assert len(st.j["lab/r13/promote.json"]["promote"]) <= 4
    if st.j["lab/r13/promote.json"]["promote"]:
        with pytest.raises(SystemExit):
            R.run(None, st, ids={"R13C"}, sha="t", out=tmp_path, log=lambda *_: None)
    else:
        assert R.run(None, st, ids={"R13C"}, sha="t", out=tmp_path, log=lambda *_: None) == 0


def test_diag_dollar_regression_and_end_sensitivity(raw, data, fast_ml, monkeypatch, tmp_path):
    from quant.forecast import round13_diag as D
    from quant.kr import oneshot
    monkeypatch.setattr(oneshot, "acquire", lambda *a, **k: (_ for _ in ()).throw(AssertionError("진단인데 잠갔다")))
    fx = D.fx_index(raw, data.rH.index)
    usd = R.country_monthly(raw["ctry"]).reindex(index=data.rH.index, columns=list(R.PAIRS))
    t = pd.Period("1980-03", "M")
    assert fx.loc[t] == pytest.approx(((1 + usd.loc[t]) / (1 + 2 * usd.loc[t]) - 1).dropna().mean())   # 합성: 현지 = 달러 × 2
    monkeypatch.setattr(R, "load_raw", lambda store: (raw, {"ff": {}, "longrun": {}, "names": {}}))
    st = FakeStore()
    assert R.run(None, st, ids={"R13_DIAG"}, sha="t", out=tmp_path, log=lambda *_: None) == 0
    js = st.j["lab/r13/diag311.json"]
    assert set(js["dollar"]["cells"]) == set(D.CELLS) and isinstance(js["dollar"]["close_family"], bool)
    assert set(js["end_sensitivity"]["D2_TECH"]) == {"1998-12", "1999-12", "2000-12"}
    assert "달러 방향 베팅" in (tmp_path / "r13_diag.md").read_text()


def test_windows_pair_aligns_late_book_and_charges_start_cost():
    """늦게 연 장부는 기준도 같은 구간만(Codex #309), start_cost를 주면 구간마다 사는 비용이 들어간다(Codex #308 ②)."""
    days = pd.bdate_range("1980-01-01", "1999-12-31")
    rng = np.random.default_rng(7)
    ref = pd.Series(np.cumprod(1 + rng.normal(0.0004, 0.01, len(days))), index=days)
    nav = pd.Series(np.cumprod(1 + rng.normal(0.0004, 0.01, len(days))), index=days)
    late = nav.where(days >= pd.Timestamp("1985-01-01"))
    wr, wb = R.windows_pair(late, ref)
    assert wr.index.equals(wb.index) and wr.index[0] >= pd.Timestamp("1985-01-01")
    trimmed = R.chain_vs(late.loc["1985-01-01":], ref.loc["1985-01-01":])
    assert R.chain_vs(late, ref) == pytest.approx(trimmed)
    cost = pd.Series(0.01, index=days)
    assert R.chain_vs(nav, ref, cost) == pytest.approx(R.chain_vs(nav, ref) - 0.01, abs=2e-3)
