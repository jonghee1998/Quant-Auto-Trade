"""수익 나누기(OLS + HAC): 합성 자료만."""
from __future__ import annotations

import numpy as np
import pytest

from quant.lab.attribution import ols_hac


def test_recovers_alpha_and_beta():
    rng = np.random.default_rng(0)
    x = rng.normal(0, 0.04, (600, 2))
    y = 0.002 + x @ np.array([0.8, -0.3]) + rng.normal(0, 0.01, 600)
    r = ols_hac(y, x, lags=6)
    assert r["coef"][0] == pytest.approx(0.002, abs=0.0015) and r["coef"][1] == pytest.approx(0.8, abs=0.05)
    assert r["coef"][2] == pytest.approx(-0.3, abs=0.05) and r["n"] == 600 and 0.9 < r["r2"] < 1


def test_hac_widens_se_when_errors_autocorrelated():
    rng = np.random.default_rng(1)
    x = rng.normal(0, 0.04, 800)
    u = np.zeros(800)
    for i in range(1, 800):
        u[i] = 0.7 * u[i - 1] + rng.normal(0, 0.01)
    y = 0.5 * x + u
    se0 = ols_hac(y, x, lags=0)["se"][0]
    se6 = ols_hac(y, x, lags=6)["se"][0]
    assert se6 > se0 * 1.5


def test_drops_missing_and_needs_sample():
    y = np.array([0.1, np.nan, 0.2, 0.3, 0.1, 0.2, 0.0])
    x = np.array([0.0, 1.0, 1.0, 2.0, 0.5, 1.5, np.nan])
    assert ols_hac(y, x, lags=1)["n"] == 5
    with pytest.raises(ValueError):
        ols_hac([0.1, 0.2], [0.0, 1.0])
