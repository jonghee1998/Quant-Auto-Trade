"""다중검정(설계 #274): 합성 수익만."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from quant.lab import multitest as MT


def test_threshold_table_matches_design():
    t = MT.threshold_table()
    assert t["N=100"]["74년"] == [0.29, 0.49] and t["N=1000"]["26년"][1] == pytest.approx(0.96, abs=0.01) and t["N=10000"]["100년"] == [0.39, 0.55]
    assert MT.expected_max_sr(1, 30) == 0.0 and MT.dsr_bar(10, 26.9) == pytest.approx(0.62, abs=0.02)


def test_romano_wolf_null_false_positive_rate():
    rng = np.random.default_rng(0)
    hits = 0
    for k in range(20):
        base = rng.normal(0, 0.03, (300, 1))
        X = pd.DataFrame(base + rng.normal(0, 0.01, (300, 8)))                  # 닮은 칸 8개, 참 평균 0
        hits += bool(MT.romano_wolf(X, reps=300, seed=k)["reject"].any())
    assert hits <= 5                                                          # 명목 10% 근처(20번 중 2번 안팎)


def test_romano_wolf_finds_real_effect_and_monotone_p():
    rng = np.random.default_rng(1)
    X = pd.DataFrame(rng.normal(0, 0.02, (400, 5)), columns=list("abcde"))
    X["a"] += 0.006                                                           # 진짜 효과(t ≈ 6)
    X.loc[:199, "e"] = np.nan                                                 # 늦게 시작하는 칸
    r = MT.romano_wolf(X, reps=500)
    assert bool(r.loc["a", "reject"]) and not r.loc[["b", "c", "d"], "reject"].any()
    srt = r.sort_values("t", ascending=False)["p_adj"].dropna().to_numpy()
    assert np.all(np.diff(srt) >= -1e-12)                                     # t가 클수록 조정 p가 작다(단조)


def test_program_dsr_uses_trial_count():
    idx = pd.bdate_range("1950-01-02", periods=2520)
    rng = np.random.default_rng(2)
    b = pd.Series(np.cumprod(1 + rng.normal(0.0003, 0.01, len(idx))), index=idx)
    good = b * np.cumprod(1 + rng.normal(0.0004, 0.002, len(idx)))
    noise = b * np.cumprod(1 + rng.normal(0.0, 0.002, len(idx)))
    d10 = MT.program_dsr({"good": good, "noise": noise}, b, 10)
    d1000 = MT.program_dsr({"good": good, "noise": noise}, b, 1000)
    assert d10.loc["good", "dsr"] > d1000.loc["good", "dsr"] and d10.loc["good", "dsr"] > d10.loc["noise", "dsr"]
