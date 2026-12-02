"""가우시안 HMM(설계 #274 J1): numpy만, EM(Baum-Welch, 크기 맞춤) + '앞으로만' 걸러 낸 상태 확률.

- 특성은 T×d(대각 공분산). 시작값은 시드 고정, 여러 번 시작해 로그우도가 가장 큰 것을 쓴다.
- filter(X)는 t까지의 관측만으로 P(상태_t | x_1..x_t)를 낸다(뒤 관측을 쓰는 평활은 쓰지 않는다 — 미래 데이터 금지).
- predict_next: P(상태_{t+1} | x_1..x_t) = 걸러 낸 확률 × 전이행렬.
- '나쁜 상태' = 첫 특성(수익) 평균이 가장 낮은 상태.
"""
from __future__ import annotations

import numpy as np


class GaussHMM:
    def __init__(self, k: int = 2, n_iter: int = 200, tol: float = 1e-6, seed: int = 0, restarts: int = 5, min_var: float = 1e-8):
        self.k, self.n_iter, self.tol, self.seed, self.restarts, self.min_var = k, n_iter, tol, seed, restarts, min_var

    def _logpdf(self, X: np.ndarray, mu: np.ndarray, var: np.ndarray) -> np.ndarray:
        """T×k 로그 밀도(대각 정규)."""
        d = X[:, None, :] - mu[None, :, :]
        return -0.5 * (np.log(2 * np.pi * var)[None, :, :] + d ** 2 / var[None, :, :]).sum(axis=2)

    def _forward(self, B: np.ndarray, pi: np.ndarray, A: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """크기 맞춘 앞 확률(걸러 낸 확률)과 로그 정규화 상수."""
        T = len(B)
        alpha, c = np.empty((T, self.k)), np.empty(T)
        a = pi * B[0]
        c[0] = a.sum()
        alpha[0] = a / c[0]
        for t in range(1, T):
            a = (alpha[t - 1] @ A) * B[t]
            c[t] = a.sum()
            alpha[t] = a / c[t]
        return alpha, np.log(c)

    def _em(self, X: np.ndarray, rng: np.random.Generator):
        T, d = X.shape
        k = self.k
        mu = X[rng.choice(T, size=k, replace=False)].astype(float)
        var = np.tile(X.var(axis=0) + self.min_var, (k, 1))
        A = np.full((k, k), 0.1 / max(k - 1, 1)) + np.eye(k) * (0.9 - 0.1 / max(k - 1, 1))
        pi = np.full(k, 1.0 / k)
        prev = -np.inf
        for _ in range(self.n_iter):
            logB = self._logpdf(X, mu, var)
            sh = logB.max(axis=1, keepdims=True)
            B = np.exp(logB - sh)
            alpha, logc = self._forward(B, pi, A)
            ll = float(logc.sum() + sh.sum())
            beta = np.empty((T, k))
            beta[-1] = 1.0
            for t in range(T - 2, -1, -1):
                beta[t] = (A @ (B[t + 1] * beta[t + 1])) / np.exp(logc[t + 1])
            gamma = alpha * beta
            gamma /= gamma.sum(axis=1, keepdims=True)
            xi = np.zeros((k, k))
            for t in range(T - 1):
                x = (alpha[t][:, None] * A) * (B[t + 1] * beta[t + 1])[None, :]
                xi += x / x.sum()
            pi = gamma[0] + 1e-12
            pi /= pi.sum()
            A = xi + 1e-12
            A /= A.sum(axis=1, keepdims=True)
            w = gamma.sum(axis=0) + 1e-12
            mu = (gamma.T @ X) / w[:, None]
            var = np.maximum((gamma.T @ (X ** 2)) / w[:, None] - mu ** 2, self.min_var)
            if abs(ll - prev) < self.tol * max(1.0, abs(prev)):
                break
            prev = ll
        return ll, mu, var, A, pi

    def fit(self, X: np.ndarray) -> "GaussHMM":
        X = np.asarray(X, dtype=float).reshape(len(X), -1)
        rng = np.random.default_rng(self.seed)
        best = None
        for _ in range(self.restarts):
            r = self._em(X, rng)
            if best is None or r[0] > best[0]:
                best = r
        self.ll_, self.mu_, self.var_, self.A_, self.pi_ = best
        self.bad_ = int(np.argmin(self.mu_[:, 0]))
        return self

    def filter(self, X: np.ndarray) -> np.ndarray:
        X = np.asarray(X, dtype=float).reshape(len(X), -1)
        logB = self._logpdf(X, self.mu_, self.var_)
        B = np.exp(logB - logB.max(axis=1, keepdims=True))
        return self._forward(B, self.pi_, self.A_)[0]

    def predict_next(self, X: np.ndarray) -> np.ndarray:
        return self.filter(X)[-1] @ self.A_
