"""가우시안 HMM(설계 #274 J1): 합성 2상태 자료."""
from __future__ import annotations

import numpy as np

from quant.forecast.hmm import GaussHMM


def two_state(T=600, seed=0):
    rng = np.random.default_rng(seed)
    s = np.zeros(T, dtype=int)
    for t in range(1, T):
        s[t] = s[t - 1] if rng.random() < 0.95 else 1 - s[t - 1]
    x = np.where(s == 0, rng.normal(0.01, 0.03, T), rng.normal(-0.02, 0.08, T))
    return x, s


def test_recovers_states_and_bad_state():
    x, s = two_state()
    m = GaussHMM(k=2, seed=3).fit(x)
    p = m.filter(x)[:, m.bad_]
    acc = np.mean((p > 0.5) == (s == 1))
    assert acc > 0.8 and m.mu_[m.bad_, 0] < 0 and m.A_[0, 0] > 0.8


def test_filter_uses_only_past():
    x, _ = two_state(seed=1)
    m = GaussHMM(k=2, seed=0).fit(x[:400])
    a = m.filter(x[:300])
    x2 = x.copy()
    x2[300:] = 9.9                                                           # 뒤 관측을 아무렇게나 바꿔도
    b = m.filter(x2)[:300]
    assert np.allclose(a, b)                                                 # 앞 확률은 같다
    assert np.isclose(m.predict_next(x[:300]).sum(), 1.0)


def test_two_features_and_seed_fixed():
    x, _ = two_state(seed=2)
    X = np.column_stack([x, np.abs(x)])
    m1, m2 = GaussHMM(k=3, seed=5).fit(X), GaussHMM(k=3, seed=5).fit(X)
    assert np.allclose(m1.mu_, m2.mu_) and m1.mu_.shape == (3, 2)
