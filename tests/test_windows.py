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


# ── 판정 기준(2026-12-05 세 조건 + 2026-12-11 결정 4가지): 기준이 조용히 바뀌지 않게 값을 고정한다 ──

def test_criteria_pinned():
    # 바꾸려면 사람 결정 + docs/LAB.md 규칙 7 + docs/PROJECT_PLAN.md '최종 목표'를 함께 고친다.
    assert W.WIN_RATE_MIN == 0.55 and W.DSR_MIN == 0.5
    assert W.ONE_YEAR == 12 and W.LONG_HOLD == 36 and W.REPORT_HOLDS == (12, 36, 60)
    assert W.ERAS == (("2011-01", "2019-12"), ("2020-01", "2025-06"), ("2025-07", None))


def test_docs_state_criteria():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    lab = (root / "docs/LAB.md").read_text(encoding="utf-8")
    plan = (root / "docs/PROJECT_PLAN.md").read_text(encoding="utf-8")
    for text in (lab, plan):
        assert "2026-12-11" in text and "3년 구간" in text and "짝 비교" in text
    assert "windows.verdict" in lab


def _w(vals, start="1990-01-01"):
    return pd.Series(vals, index=pd.date_range(start, periods=len(vals), freq="MS"), dtype=float)


def test_chain_n_matches_one_year_chain():
    rng = np.random.default_rng(3)
    w = _w(rng.normal(0.08, 0.15, 60), "2011-02-01")
    assert W.chain_cagr_n(w, 12) == pytest.approx({m - 1: v for m, v in W.chain_cagr(w).items()})
    w3 = _w([0.331] * 3, "2011-01-01")                     # 3년 33.1% = 연 10%
    assert W.chain_mean_n(w3, 36) == pytest.approx(0.10, abs=1e-4)
    with pytest.raises(ValueError):
        W.chain_cagr_n(w, 6)
    with pytest.raises(ValueError):
        W.annualized(w, 6)


def test_verdict_three_conditions():
    b = _w([0.10] * 40)
    good = _w([0.12] * 40)
    v = W.verdict(good, b, dsr=0.6, judge_long=False)
    assert v["passed"] and v["checks"] == {"a_win_1y": True, "b_chain_1y": True, "c_dsr": True}
    assert not W.verdict(good, b, dsr=0.49, judge_long=False)["passed"]                     # ⓒ
    assert not W.verdict(good, b, dsr=float("nan"), judge_long=False)["passed"]
    tie = _w([0.10] * 40)
    assert not W.verdict(tie, b, dsr=0.9, judge_long=False)["checks"]["a_win_1y"]           # 같으면 짐
    r = _w([0.12] * 22 + [0.08] * 18)                                     # 22/40 = 55% → 통과선
    assert W.verdict(r, b, dsr=0.9, judge_long=False)["checks"]["a_win_1y"]
    r = _w([0.12] * 21 + [0.08] * 19)                                     # 52.5%
    assert not W.verdict(r, b, dsr=0.9, judge_long=False)["checks"]["a_win_1y"]
    big_loss = _w([0.12] * 30 + [-0.60] * 10)                             # 이긴 비율 75%지만 사슬은 짐
    v = W.verdict(big_loss, b, dsr=0.9, judge_long=False)
    assert v["checks"]["a_win_1y"] and not v["checks"]["b_chain_1y"] and not v["passed"]


def test_verdict_three_year_judged_only_on_discovery():
    b, r = _w([0.10] * 40), _w([0.12] * 40)
    b3, r3_bad = _w([0.33] * 30), _w([0.30] * 30)
    v = W.verdict(r, b, 0.9, rule_w3=r3_bad, bench_w3=b3, judge_long=True)
    assert v["checks"]["d_win_3y"] is False and not v["passed"]           # 발견 자료: 3년도 판정
    v = W.verdict(r, b, 0.9, rule_w3=r3_bad, bench_w3=b3, judge_long=False)
    assert "d_win_3y" not in v["checks"] and v["passed"] and v["report"]["win_3y"] == 0.0   # 국내: 보고만
    with pytest.raises(ValueError):
        W.verdict(r, b, 0.9, judge_long=True)
    with pytest.raises(TypeError):
        W.verdict(r, b, 0.9)                                              # 자료 종류를 꼭 적는다(기본값 없음)
    b5, r5 = _w([0.60] * 10), _w([0.70] * 10)
    v = W.verdict(r, b, 0.9, judge_long=False, rule_w5=r5, bench_w5=b5)
    assert v["report"]["win_5y"] == 1.0 and v["report"]["tail_5y"]["months"] == 60 and v["passed"]


def test_bottom_tail_reported_but_no_threshold():
    b = _w([0.10] * 40)
    r = _w([0.13] * 30 + [-0.20] * 4 + [0.40] * 6)                       # 나쁜 시작 시점이 있어도
    v = W.verdict(r, b, 0.9, judge_long=False)
    assert v["passed"]                                                    # 하위 분위에 문턱 없음(결정 2)
    t = v["report"]["tail_1y"]
    assert t["worst"] == pytest.approx(-0.30) and t["worst_start"] == "1992-07-01" and t["q10"] < 0 < t["median"]


def test_era_win_rates_flag_one_era():
    idx = pd.date_range("2018-01-01", "2026-06-01", freq="MS")
    b = pd.Series(0.10, index=idx)
    r = pd.Series(np.where(idx >= "2025-07-01", 0.20, 0.05), index=idx)  # 마지막 시대에서만 이김
    e = W.era_win_rates(r, b)
    assert e["eras"]["2025-07~"]["win_rate"] == 1.0 and e["eras"]["2020-01~2025-06"]["win_rate"] == 0.0
    assert e["eras"]["2011-01~2019-12"]["n"] == 24 and e["one_era_only"]
    assert not W.era_win_rates(b + 0.01, b)["one_era_only"]


def test_stop_pair_keeps_stop_only_when_it_adds():
    b = _w([0.10] * 40)
    nostop = _w([0.14] * 40)
    worse_stop = _w([0.12] * 40)                                          # 기준은 넘지만 손절 뺀 판보다 못함
    p = W.stop_pair(worse_stop, nostop)
    assert p["chain_diff"] < 0 and p["n"] == 40
    v = W.verdict(worse_stop, b, 0.9, stop=p, judge_long=False)
    assert v["passed"] and not v["keep_stop"]
    better = W.stop_pair(_w([0.15] * 40), nostop)
    assert W.verdict(_w([0.15] * 40), b, 0.9, stop=better, judge_long=False)["keep_stop"]
    assert not W.verdict(_w([0.15] * 40), b, 0.1, stop=better, judge_long=False)["keep_stop"]   # ⓐⓑⓒ를 못 넘으면 손절도 안 남김


def test_chain_36_links_windows_36_months_apart():
    rng = np.random.default_rng(7)
    w = _w(rng.normal(0.3, 0.2, 80), "1990-01-01")
    c = W.chain_cagr_n(w, 36)
    assert len(c) == 36
    k0 = (1990 * 12 + 0) % 36
    expect = np.prod(1 + w.iloc[[0, 36, 72]].to_numpy()) ** (12 / (36 * 3)) - 1
    assert c[k0] == pytest.approx(expect)
