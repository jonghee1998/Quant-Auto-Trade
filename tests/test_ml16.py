"""16차 얼린 ML(설계 #331): 합성 켄 프렌치 모양 자료만, 인터넷 없음."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from quant.forecast import ml16 as ML


def _long(df: pd.DataFrame, section: str, freq: str) -> pd.DataFrame:
    s = df.stack(future_stack=True).dropna().reset_index()
    s.columns = ["date", "series", "value"]
    s["section"], s["freq"] = section, freq
    return s[["section", "freq", "date", "series", "value"]]


def synth_raw(seed: int = 3, end: str = "2026-11-30") -> dict:
    rng = np.random.default_rng(seed)
    days = pd.bdate_range("1960-01-01", end)
    md = rng.normal(0.0004, 0.01, len(days))
    raw = {ML.KF_D: _long(pd.DataFrame({"Mkt-RF": md - 0.0001, "RF": 0.0001}, index=days), "main", "D")}
    sleeves = {"HiTec": md * 1.2 + rng.normal(0.0001, 0.006, len(days)), "Hi 30 OP": md + rng.normal(0.00005, 0.003, len(days))}
    raw["10_Industry_Portfolios_daily"] = _long(pd.DataFrame({"HiTec": sleeves["HiTec"], "Other": md}, index=days), "Average Value Weighted Returns -- Daily", "D")
    raw["Portfolios_Formed_on_OP_Daily"] = _long(pd.DataFrame({"Hi 30": sleeves["Hi 30 OP"]}, index=days), "Value Weight Returns -- Daily", "D")
    me = pd.Series(days, index=days).groupby(days.to_period("M")).max()

    def to_m(r):
        s = pd.Series(r, index=days)
        return np.expm1(np.log1p(s).groupby(days.to_period("M")).sum()).to_numpy()

    mi = pd.DatetimeIndex(me.to_numpy())
    raw[ML.KF_M] = _long(pd.DataFrame({"Mkt-RF": to_m(md - 0.0001), "RF": to_m(np.full(len(days), 0.0001))}, index=mi), "main", "M")
    raw["10_Industry_Portfolios"] = _long(pd.DataFrame({"HiTec": to_m(sleeves["HiTec"])}, index=mi), "Average Value Weighted Returns -- Monthly", "M")
    raw["Portfolios_Formed_on_OP"] = _long(pd.DataFrame({"Hi 30": to_m(sleeves["Hi 30 OP"])}, index=mi), "Value Weight Returns -- Monthly", "M")
    raw["Portfolios_Formed_on_D-P"] = _long(pd.DataFrame({"Hi 30": rng.normal(0.008, 0.04, len(mi))}, index=mi), "Value Weight Returns -- Monthly", "M")
    return raw


@pytest.fixture(scope="module")
def raw():
    return synth_raw()


@pytest.fixture(scope="module")
def tab(raw):
    return ML.panel(raw)


def test_cut_and_shape(tab):
    lab = tab.dropna(subset=["y"])
    assert lab["label_month"].max() <= ML.LABEL_LAST and tab["month"].min() >= ML.FIRST      # 2026 자료가 있어도 2025-06에서 자름
    assert set(tab["sleeve"]) == set(ML.SLEEVES) and tab[tab["sleeve"] == "HDIV"]["rv3"].isna().all()
    assert tab[tab["sleeve"] == "NDX"]["rv3"].notna().sum() > 600


def test_train_reproducible_and_scaler_from_train_only(tab):
    m1, rep = ML.train(tab, seeds=2)
    m2, _ = ML.train(tab, seeds=2)
    assert ML.sha256(m1) == ML.sha256(m2) and rep["samples"] > 1500 and rep["label_last"] <= "2025-06"
    tr = tab.dropna(subset=["y"])
    tr = tr[tr[["r1", "r3", "r6", "r12_1", "rv12"]].notna().all(axis=1)]
    assert m1["mu"]["r1"] == pytest.approx(float(tr["r1"].mean())) and m1["sd"]["rv12"] == pytest.approx(float(tr["rv12"].std()))


def test_frozen_trees_match_sklearn(tab):
    from sklearn.ensemble import HistGradientBoostingRegressor
    tr = tab.dropna(subset=["y"])
    tr = tr[tr[["r1", "r3", "r6", "r12_1", "rv12"]].notna().all(axis=1)]
    mu, sd = ML._std(tr)
    X = ML.design_matrix(tr, mu, sd)
    m = HistGradientBoostingRegressor(random_state=1, **ML.HGB).fit(X, tr["y"].to_numpy())
    h = ML._trees(m)
    assert np.allclose(ML.hgb_predict(h, X[:300]), m.predict(X[:300]), atol=1e-10)


def test_cut_violation_stops(tab):
    bad = tab.copy()
    bad.loc[bad.index[-1], ["y", "label_month"]] = [0.01, pd.Period("2025-07", "M")]
    bad.loc[bad.index[-1], ["r1", "r3", "r6", "r12_1", "rv12"]] = 0.0
    with pytest.raises(RuntimeError):
        ML.train(bad, seeds=1)


def test_features_invariant_to_common_factor():
    days = pd.bdate_range("2015-01-01", "2020-12-31")
    rng = np.random.default_rng(5)
    lv = pd.DataFrame({c: 100 * np.exp(np.cumsum(rng.normal(0.0003, 0.01, len(days)))) for c in ("U", "NDX", "HDIV", "QUAL")}, index=days)
    fx = pd.Series(np.exp(np.cumsum(rng.normal(0, 0.005, len(days)))), index=days)                # 환율 같은 공통 배수
    ml = lv.groupby(days.to_period("M")).last()
    a = ML.features(ml, lv)
    lv2 = lv.mul(fx, axis=0)
    b = ML.features(lv2.groupby(days.to_period("M")).last(), lv2)
    pd.testing.assert_frame_equal(a, b, atol=1e-10)


def test_rv3_takes_month_last_day_even_if_missing():
    """달 마지막 날의 63일 변동성이 빈 값이면 같은 달 앞날 값으로 메우지 않는다(Codex #332)."""
    days = pd.bdate_range("2015-01-01", "2016-12-30")
    rng = np.random.default_rng(1)
    lv = pd.DataFrame({c: 100 * np.exp(np.cumsum(rng.normal(0.0003, 0.01, len(days)))) for c in ("U", "NDX", "HDIV", "QUAL")}, index=days)
    lv.loc[pd.Timestamp("2016-06-29"), "NDX"] = np.nan                                # 달말 하루 전 값이 빠짐 → 달말의 63일 창이 빔
    f = ML.features(lv.groupby(days.to_period("M")).last(), lv)
    row = f[(f["sleeve"] == "NDX") & (f["month"] == pd.Period("2016-06", "M"))]
    assert row["rv3"].isna().all()
    ok = f[(f["sleeve"] == "QUAL") & (f["month"] == pd.Period("2016-06", "M"))]
    assert ok["rv3"].notna().all()
