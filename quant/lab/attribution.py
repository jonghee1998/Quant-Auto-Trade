"""수익 나누기(판정 #287 1번): 규칙 수익 = 정해 둔 기준 노출(시장·팩터) + 남는 이득(절편).

`residual-edge-analyzer` 스킬의 방법(절편 있는 OLS + HAC/Newey-West 표준오차)을 실험실 코드 안에서 짧게 쓴다.
남는 이득의 평균을 잔차 평균으로 재지 않는다(절편이 있으면 0) — 절편(연율)과 그 HAC t값, 잔차 변동성으로 본다.
"""
from __future__ import annotations

import numpy as np


def ols_hac(y, X, lags: int = 6) -> dict:
    """절편 있는 OLS. 반환: coef(절편 먼저)·se·t(Newey-West, Bartlett 가중)·r2·resid_sd·n."""
    y = np.asarray(y, dtype=float)
    X = np.asarray(X, dtype=float)
    if X.ndim == 1:
        X = X[:, None]
    ok = np.isfinite(y) & np.isfinite(X).all(axis=1)
    y, X = y[ok], X[ok]
    n, k = X.shape
    if n <= k + 2:
        raise ValueError(f"표본이 너무 적다({n}개)")
    Z = np.column_stack([np.ones(n), X])
    inv = np.linalg.inv(Z.T @ Z)
    b = inv @ Z.T @ y
    e = y - Z @ b
    U = Z * e[:, None]
    S = U.T @ U
    for L in range(1, min(lags, n - 1) + 1):
        G = U[L:].T @ U[:-L]
        S += (1 - L / (lags + 1)) * (G + G.T)
    se = np.sqrt(np.diag(inv @ S @ inv))
    ss = float((y - y.mean()) @ (y - y.mean()))
    return {"coef": b, "se": se, "t": b / se, "r2": 1 - float(e @ e) / ss if ss > 0 else float("nan"),
            "resid_sd": float(e.std(ddof=k + 1)), "n": int(n)}
