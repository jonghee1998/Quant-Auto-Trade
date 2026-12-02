"""1년 구간 평가 도구(quant/lab/windows.py): 합성 값만."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from quant.lab import windows as W


def nav_from_monthly(mret: list[float], start="2011-02-01") -> tuple[pd.Series, pd.DatetimeIndex]:
    starts = pd.date_range(start, periods=len(mret) + 1, freq="MS")
    vals = np.concatenate([[1.0], np.cumprod(1 + np.array(mret))])
    return pd.Series(vals, index=starts), starts


def test_month_starts_first_trading_day():
    days = pd.DatetimeIndex(["2011-01-31", "2011-02-02", "2011-02-03", "2011-03-01", "2011-03-02"])
    assert list(W.month_starts(days, "2011-02")) == [pd.Timestamp("2011-02-02"), pd.Timestamp("2011-03-01")]


def test_window_is_product_of_12_months():
    m = [0.01] * 6 + [-0.02] * 6 + [0.03] * 6
    nav, starts = nav_from_monthly(m)
    w = W.window_returns(nav, starts)
    assert len(w) == len(starts) - 12 == 7
    assert w.iloc[0] == pytest.approx(np.prod(1 + np.array(m[:12])) - 1)
    wc = W.window_returns(nav, starts, pd.Series(0.001, index=starts))
    assert wc.iloc[0] == pytest.approx((1 + w.iloc[0]) * 0.999 - 1)
    assert W.monthly_returns(nav, starts).iloc[0] == pytest.approx(0.01)


def test_win_rate_ties_lose():
    a = pd.Series([0.1, 0.0, -0.1], index=pd.date_range("2011-02-01", periods=3, freq="MS"))
    b = pd.Series([0.0, 0.0, 0.0], index=a.index)
    assert W.win_rate(a, b) == pytest.approx(1 / 3)


def test_chain_by_start_month():
    idx = pd.DatetimeIndex(["2011-02-01", "2012-02-01", "2011-03-01"])
    w = pd.Series([0.10, -0.10, 0.20], index=idx)
    c = W.chain_cagr(w)
    assert c[2] == pytest.approx(np.sqrt(1.1 * 0.9) - 1) and c[3] == pytest.approx(0.20)
    assert W.chain_mean(w) == pytest.approx((c[2] + c[3]) / 2)


def test_best_block_and_removal():
    idx = pd.date_range("2011-02-01", periods=30, freq="MS")
    b = pd.Series(0.0, index=idx)
    r = pd.Series(0.0, index=idx)
    r.iloc[10:22] = 0.5                                     # 한 번의 큰 덕
    blk = W.best_block(r, b)
    assert blk == (idx[10], idx[21])
    rest = W.without_block(r, blk)
    assert len(rest) == 18 and rest.max() == 0.0


def test_bootstrap_deterministic_and_same_series_zero():
    rng = np.random.default_rng(0)
    m = pd.Series(rng.normal(0.01, 0.04, 120), index=pd.date_range("2011-02-01", periods=120, freq="MS"))
    a = W.bootstrap(m, m, reps=200)
    assert a["chain_diff_90"] == [0.0, 0.0] and a["p_chain_diff_pos"] == 0.0 and a["independent_years"] == 10
    x1 = W.bootstrap(m + 0.002, m, reps=200)
    x2 = W.bootstrap(m + 0.002, m, reps=200)
    assert x1 == x2 and x1["p_chain_diff_pos"] == 1.0
    assert W.bootstrap(m.iloc[:10], m.iloc[:10])["note"]


def test_stationary_index_mean_block():
    rng = np.random.default_rng(1)
    ix = W.stationary_index(10000, 12.0, rng)
    jumps = np.mean(np.diff(ix) % 10000 != 1)
    assert 0.06 < jumps < 0.11                             # 블록 평균 12 → 새 블록 확률 약 1/12


def test_max_drawdown_and_cagr():
    nav = pd.Series([1.0, 1.2, 0.9, 1.5], index=pd.date_range("2011-01-01", periods=4, freq="365D"))
    assert W.max_drawdown(nav) == pytest.approx(-0.25)
    assert W.continuous_cagr(nav, nav.index[0]) == pytest.approx(1.5 ** (1 / ((nav.index[-1] - nav.index[0]).days / 365.25)) - 1)
