"""겹침 감안 DSR · 1985년 이후 부분 평균(보고만) — 합성 값만, 판정은 그대로."""
import math

import numpy as np

from quant.lab.track import report as RP
from quant.lab.track import rules as R
from quant.lab.track import run as RUN
from quant.lab.track import verdict as V


def _table(n, start=1950, seed=7, loc=0.04, scale=0.05):
    rng = np.random.default_rng(seed)
    d = rng.normal(loc, scale, n)
    return [{"year": start + i, "diff": float(d[i]), "mdd": -0.2, "swaps": 3} for i in range(n)]


def _ma_table(n, seed, loc, noise=0.08, start=1950):
    """3년 이동평균으로 겹치게 만든 diff."""
    rng = np.random.default_rng(seed)
    e = rng.normal(loc, noise, n + 2)
    d = np.convolve(e, np.ones(3) / 3, mode="valid")
    return [{"year": start + i, "diff": float(d[i]), "mdd": -0.2, "swaps": 3} for i in range(n)]


def test_overlap_not_above_dsr_property():
    cnt = 0
    for n in (9, 30, 48, 61):
        for loc in (-0.03, 0.0, 0.02, 0.04):
            for seed in range(15):
                for tbl in (_table(n, seed=seed, loc=loc), _ma_table(n, seed, loc)):
                    for nt in (50, 700):
                        rep = V.report(tbl, n_trials=nt)
                        if rep["dsr"] is None or rep["dsr_overlap"] is None:
                            continue
                        cnt += 1
                        assert rep["dsr_overlap"] <= rep["dsr"] + 1e-12, (n, loc, seed, nt)
                        assert rep["dsr_bar_overlap"] >= rep["dsr_bar"]
    assert cnt == 960                                     # 모든 조합에서 값이 있어야 한다


def test_overlap_boundary_9_to_11_finite():
    for n in (9, 10, 11):
        for seed in range(20):
            for nt in (50, 700):
                rep = V.report(_table(n, seed=seed), n_trials=nt)
                assert rep["dsr_overlap"] is not None and math.isfinite(rep["dsr_overlap"]), (n, seed, nt)
                assert rep["dsr_bar_overlap"] is not None and math.isfinite(rep["dsr_bar_overlap"])


def test_overlap_boundary_8_none():
    for n in (3, 8):
        rep = V.report(_table(n), n_trials=50)
        assert rep["dsr_overlap"] is None and rep["dsr_bar_overlap"] is None


def test_overlap_order_independent():
    t = _table(30)
    a = V.report(t, n_trials=50)
    shuffled = [t[i] for i in np.random.default_rng(1).permutation(len(t))]
    b = V.report(shuffled, n_trials=50)
    assert math.isclose(a["dsr_overlap"], b["dsr_overlap"], rel_tol=1e-9)
    assert a["dsr_overlap"] == V.report(t, n_trials=50)["dsr_overlap"]


def test_overlap_constant_diffs_none():
    t = [{"year": 1950 + i, "diff": 0.01} for i in range(30)]
    assert V.report(t, n_trials=50)["dsr_overlap"] is None


def test_overlap_dsr_basic():
    rep = V.report(_table(30), n_trials=50)
    assert rep["dsr"] is not None and rep["dsr_overlap"] is not None
    assert rep["dsr_overlap"] <= rep["dsr"] + 1e-12
    # 표본이 줄었으니 문턱은 같거나 높다
    assert rep["dsr_bar_overlap"] >= rep["dsr_bar"]


def test_overlap_none_when_few_windows():
    rep9 = V.report(_table(9), n_trials=50)
    assert rep9["dsr_overlap"] is not None
    assert rep9["dsr_bar_overlap"] is not None            # 9개 → 독립 표본 3
    # NaN·None diff 줄은 세지 않는다
    t = _table(8) + [{"year": 2100, "diff": float("nan")}, {"year": 2101, "diff": None}]
    assert V.report(t, n_trials=50)["dsr_overlap"] is None


def test_overlap_none_when_empty():
    for t in (None, []):
        rep = V.report(t, n_trials=50)
        assert rep["dsr_overlap"] is None and rep["dsr_bar_overlap"] is None


def test_overlap_none_without_trials():
    rep = V.report(_table(30))
    assert rep["dsr"] is None and rep["dsr_overlap"] is None and rep["dsr_bar_overlap"] is None


def test_overlap_does_not_change_existing_fields():
    t = _table(30)
    rep = V.report(t, n_trials=50)
    n_eff = 30 // R.WINDOW_YEARS
    assert rep["dsr_bar_overlap"] is not None and math.isclose(
        rep["dsr_bar_overlap"], V.dsr_bar(50, n_eff * R.WINDOW_YEARS))
    assert math.isclose(rep["dsr_bar"], V.dsr_bar(50, 30 * R.WINDOW_YEARS))
    import pandas as pd
    from quant.lab.multitest import dsr_cells
    direct = dsr_cells({"t": pd.Series([r["diff"] for r in t], dtype=float)}, {"t": "t"}, 50)["t"]
    assert rep["dsr"] == V.safe(direct)
    assert rep["n"] == 30 and rep["swaps_per_year"] == 1.0
    # 판정은 고정 합성 표에 대해 고정 기대값
    pos = [{"year": 2000 + i, "diff": 0.02} for i in range(5)]
    neg = [{"year": 2000 + i, "diff": -0.02} for i in range(5)]
    zero = [{"year": 2000 + i, "diff": 0.0} for i in range(5)]
    assert V.judge_train(pos) is True and V.judge_train(neg) is False and V.judge_train(zero) is False
    V.report(pos, n_trials=50)
    assert V.judge_train(pos) is True                     # report 호출 뒤에도 같다
    assert V.is_promising(0.02, [0.01, 0.02, 0.03]) is True
    assert V.is_promising(0.02, [0.01, -0.02, -0.03]) is False
    flags = {"knobs": 1, "etf": False, "korea": False}
    assert V.judge_pass(flags, True, 0.01, None, None) is True
    assert V.judge_pass(flags, True, -0.01, None, None) is False
    assert V.judge_pass(flags, False, 0.01, None, None) is False


def test_since1985_mean_only_those_windows():
    t = [{"year": y, "diff": d} for y, d in [(1990, 0.30), (1983, -0.10), (1985, 0.10), (1984, 0.50), (1987, 0.20), (1986, 0.0)]]
    s = RP.extras(t)["since1985"]
    assert s["n"] == 4                                    # 1985·1986·1987·1990 (1984 이전 제외, 순서 무관)
    assert math.isclose(s["mean"], (0.10 + 0.0 + 0.20 + 0.30) / 4)
    assert s["nw_t"] is None or math.isfinite(s["nw_t"])


def test_since1985_none_when_all_after_1985():
    assert RP.extras([{"year": y, "diff": 0.01 * (y - 2000)} for y in range(2000, 2010)])["since1985"] is None


def test_since1985_none_when_no_window_after_1985():
    assert RP.extras([{"year": y, "diff": 0.01} for y in range(1950, 1960)])["since1985"] is None
    assert RP.extras([])["since1985"] is None


def test_ro_cols_shows_overlap_and_since1985():
    ro = {"vs_tax_matched": None, "since1985": {"mean": 0.0123, "nw_t": 1.5, "n": 20}}
    s = RUN._ro_cols(ro, {"dsr_overlap": 0.4, "dsr_bar_overlap": 0.12})
    assert "1985" in s and "겹침 감안 DSR" in s
    s2 = RUN._ro_cols({"vs_tax_matched": None}, {})
    assert "모름" in s2
