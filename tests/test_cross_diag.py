"""골든크로스 진단(설계 #247) — 손으로 만든 가격만."""
from __future__ import annotations

import numpy as np
import pandas as pd


def _px(values):
    return pd.Series(values, index=pd.bdate_range("2000-01-03", periods=len(values)), dtype=float)


def test_cross_state_flips_on_the_right_day():
    from quant.forecast import cross_diag as G
    up = np.linspace(100, 200, 300)
    down = np.linspace(200, 120, 200)
    s = _px(np.r_[up, down])
    st = G.cross_state(s)
    f, sl = s.rolling(50).mean(), s.rolling(200).mean()
    first = int(np.argmax((f < sl).to_numpy() & sl.notna().to_numpy()))
    assert st.iloc[first] == 1 and st.iloc[first - 1] == 0 and st.iloc[:199].isna().all()


def test_state_on_day_d_ignores_later_prices():
    from quant.forecast import cross_diag as G
    rng = np.random.default_rng(0)
    s = _px(100 * np.exp(np.cumsum(0.01 * rng.standard_normal(600))))
    d = 400
    s2 = s.copy()
    s2.iloc[d + 1:] = 1.0
    assert G.cross_state(s).iloc[d] == G.cross_state(s2).iloc[d]
    assert G.trend_state_series(s).iloc[d] == G.trend_state_series(s2).iloc[d]


def test_agreement_numbers():
    from quant.forecast import cross_diag as G
    i = pd.bdate_range("2000-01-03", periods=10)
    g = pd.Series([0, 0, 1, 1, 1, 0, 0, 0, 1, 1], index=i, dtype=float)
    t = pd.Series([0, 1, 1, 1, 0, 0, 0, 0, 0, 1], index=i, dtype=float)
    a = G.agreement(g, t)
    assert np.isclose(a["일치율"], 7 / 10) and np.isclose(a["피함 겹침"], 3 / 5)
    assert a["피함 시작 차이 중앙값"] == 0.0 and a["피함 끝 차이 중앙값"] == 0.5     # 시작 +1·−1, 끝 4−3=+1·9−9=0


def test_crash_lags_flags_signal_after_bottom():
    from quant.forecast import cross_diag as G
    i = pd.bdate_range("2000-01-03", periods=30)
    st = pd.Series([0] * 15 + [1] * 10 + [0] * 5, index=i, dtype=float)
    r = G.crash_lags(st, {"x": (str(i[5].date()), str(i[10].date()))})["x"]
    assert r["고점→피함(거래일)"] == 10 and r["피함이 바닥 뒤"] and r["바닥→보유(거래일)"] == 15
