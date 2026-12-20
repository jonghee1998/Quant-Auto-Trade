"""새 기준 공통 틀 구간 장부(quant/lab/track/book.py). 합성 값만 — 가짜 종목·고정 수익, 인터넷 없음."""
import math
import re
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from quant.lab.household import TAX, Costs5
from quant.lab.track import rules as R
from quant.lab.track.book import (annualized, bench_window, fill_slots, run_window, sleeve_weights, window_bounds)

ROOT = Path(__file__).resolve().parents[1]
ZERO = Costs5(0.0, 0.0, 0.0)
IDX = pd.bdate_range("2009-12-01", "2013-02-28").drop(pd.Timestamp("2010-01-01"))  # 구간 2010-01-04 ~ 2012-12-31
IDX90 = pd.bdate_range("1994-12-01", "2000-01-31")
IDX90 = IDX90[~((IDX90.month == 1) & (IDX90.day == 1))]        # 2000년 전(환율 없음)
KIND = {"A": "us_stock", "B": "us_stock", "C": "us_stock", "D": "us_stock", "US1": "us_stock", "US2": "us_stock", "S1": "us_stock",
        "KR1": "kr_stock", "KF": "kr_foreign_etf", "E1": "us_etf"}
kind_of = KIND.get
D = pd.Timestamp
S10, E10 = D("2010-01-04"), D("2012-12-31")


def frame(idx, cols, jumps=None):
    df = pd.DataFrame(0.0, index=idx, columns=["SPX", *cols])
    for (d, c), v in (jumps or {}).items():
        df.at[D(d), c] = v
    return df


FLAT_FX = pd.Series(1.0, index=IDX)   # 2000년 이후 구간은 환율이 필수 — 합성 고정 환율


def run(rets, decide, n_e, n_s, rebal="M", fx="flat", dy=None, costs=ZERO, fee_gap=0.0, start=S10, end=E10):
    fx = FLAT_FX if isinstance(fx, str) else fx
    return run_window(rets, fx, dy, start, end, decide, n_e, n_s, rebal, kind_of, costs=costs, fee_gap=fee_gap)


def tr(res, side, ticker=None):
    return [t for t in res["trades"] if t["side"] == side and (ticker is None or t["ticker"] == ticker)]


# ---------------------------------------------------------------- ⑥ 묶음 비중
def test_sleeve_weights_values():
    assert sleeve_weights(3, 10) == pytest.approx((0.5, 0.5))
    assert sleeve_weights(2, 0) == (1.0, 0.0)
    assert sleeve_weights(0, 10) == (0.0, 1.0)
    assert sleeve_weights(3, 2) == pytest.approx((0.6, 0.4))


def test_sleeve_weights_empty_raises():
    with pytest.raises(ValueError):
        sleeve_weights(0, 0)


# ---------------------------------------------------------------- ④⑤⑪ 칸 채우기
def test_fill_slots_buffer_keeps_third_changes_fourth():
    # 칸 2개 → 완충 ceil(3)=3위
    assert fill_slots({"X1": 9, "X2": 8, "B": 7, "Y": 6}, ["X1", "B"], set(), 2, 0) == ["X1", "B"]
    assert fill_slots({"X1": 9, "X2": 8, "X3": 7.5, "B": 7}, ["X1", "B"], set(), 2, 0) == ["X1", "X2"]


def test_fill_slots_spx_when_no_candidate_above():
    assert fill_slots({"A": -1, "B": 0.0}, ["A", "B"], set(), 2, 0.0) == ["SPX", "SPX"]   # 같은 점수는 SPX
    assert fill_slots({}, [None, None], set(), 2, 0.0) == ["SPX", "SPX"]


def test_fill_slots_stopped_excluded_and_nan_ignored():
    assert fill_slots({"A": 5, "B": 4, "C": float("nan")}, [None], {"A"}, 1, 0) == ["B"]
    assert fill_slots({"A": 5, "B": None}, ["B"], set(), 1, 0) == ["A"]
    with pytest.raises(ValueError):
        fill_slots({"A": 5}, [None], set(), 1, float("nan"))


def test_fill_slots_spx_slot_stays_when_other_slot_drops():
    assert fill_slots({"B": 3}, ["SPX", "C"], set(), 2, 0) == ["SPX", "B"]
    assert fill_slots({"B": 3}, ["C", "SPX"], set(), 2, 0) == ["B", "SPX"]


def test_fill_slots_min_changes_spx_c_e():
    new = fill_slots({"B": 3, "D": 2}, ["SPX", "C", "E"], set(), 3, 0)
    assert new == ["SPX", "B", "D"]                      # SPX 칸은 그대로, 바뀌는 칸 2개뿐
    assert sum(a != b for a, b in zip(new, ["SPX", "C", "E"])) == 2


# ---------------------------------------------------------------- ① 늘 SPX = 기준
@pytest.mark.parametrize("with_fx", [False, True])
def test_always_spx_matches_bench_all_windows(with_fx):
    rng = np.random.default_rng(7)
    idx = IDX if with_fx else IDX90
    rets = pd.DataFrame(rng.normal(0.0004, 0.01, (len(idx), 4)), index=idx, columns=["SPX", "A", "B", "KR1"])
    dy = pd.DataFrame({"SPX": 0.02 / 252}, index=idx) if with_fx else None
    fx = pd.Series(1000 + np.cumsum(rng.normal(0, 3, len(idx))), index=idx) if with_fx else None
    wins = window_bounds(idx, [2010] if with_fx else [1995, 1996, 1997])
    assert wins
    for rebal in R.REBAL:
        for n_e, n_s in [(3, 10), (2, 0), (0, 10)]:
            for s, e in wins:
                res = run_window(rets, fx, dy, s, e, lambda d: {"SPX": 1.0}, n_e, n_s, rebal, kind_of)
                base = bench_window(rets, fx, dy, s, e)
                assert abs(annualized(res["liq"]) - annualized(base)) < 1e-9
                assert res["swaps"] == 0


# ---------------------------------------------------------------- ② 세금 손계산
def test_taxes_mixed_account_liquidation():
    rets = frame(IDX, ["US1", "US2", "KF", "KR1"], {("2011-06-15", "US1"): 2.0, ("2011-06-15", "KF"): 1.0, ("2011-06-15", "KR1"): 1.0})
    sc = {"SPX": 0, "KF": 1, "US1": 2, "KR1": 1.5}
    res = run(rets, lambda d: sc, 1, 2)
    # ETF 칸 500만(KF ×2), 주식 칸 250만씩(US1 ×3, KR1 ×2)
    # 해외 상장: 이익 500만 − 공제 250만 = 250만 × 22% = 55만 / 국내 상장 해외 ETF: 500만 × 15.4% = 77만 / 국내 주식: 비과세 + 거래세 500만 × 0.2% = 1만
    assert res["liq"] == pytest.approx(22_500_000 - 550_000 - 770_000 - 10_000)
    assert res["taxes_by_class"]["foreign"] == pytest.approx(550_000)
    assert res["taxes_by_class"]["domestic_etf"] == pytest.approx(770_000)
    assert res["taxes_by_class"]["kr_free"] == pytest.approx(10_000)
    assert res["swaps"] == 0


def _netting(b_ret, spx_ret):
    cut = D("2012-10-31")
    rets = frame(IDX, ["A", "B", "C"], {("2011-03-01", "A"): 0.6, ("2011-03-01", "B"): b_ret, ("2011-03-01", "SPX"): spx_ret})
    sc = lambda d: ({"SPX": 0, "C": 3, "B": 2, "A": -1} if d >= cut else {"SPX": 0, "A": 3, "B": 2, "C": 1})
    return run(rets, sc, 0, 2)


def test_foreign_netting_and_deduction_once_at_end():
    # 2012-11-01 A를 팔아 이익 300만(A 500만→800만) → C. 끝 날 청산: B 500만→700만 이익 200만. 같은 해 통산 500만 − 공제 250만 = 250만 × 22% = 55만
    res = _netting(0.4, 0.0)
    assert res["liq"] == pytest.approx(15_000_000 - 550_000)
    assert res["swaps"] == 1
    # 끝 날에 year_end를 또 부르면 11만만 내므로 틀림. B가 100만 손실이면 통산 200만 < 공제 → 세금 0
    res2 = _netting(-0.2, -0.2)
    assert res2["liq"] == pytest.approx(12_000_000)
    assert res2["taxes_by_class"].get("foreign", 0.0) == pytest.approx(0.0)


# ---------------------------------------------------------------- ③ 손절
def _stop_scores(cut=None, late=None):
    base = {"SPX": 0, "A": 3, "B": 2, "C": 1}
    return lambda d: (late if cut and d >= cut else base)


def test_stop_sells_next_day_and_next_rank():
    rets = frame(IDX, ["A", "B", "C"], {("2010-02-10", "A"): -0.15})
    late = {"SPX": 0, "A": 3, "B": 2, "C": -1}
    res = run(rets, _stop_scores(D("2010-03-31"), late), 0, 2)
    assert [(t["date"], t["ticker"]) for t in tr(res, "sell", "A")] == [(D("2010-02-11"), "A")]
    assert D("2010-02-11") in [t["date"] for t in tr(res, "buy", "C")]
    assert res["stops"][0]["asset"] == "A" and res["stops"][0]["date"] == D("2010-02-10") and res["stops"][0]["sold"] == D("2010-02-11")
    # 다음 교체일(02-26) 전엔 A를 다시 사지 않고, 교체일 뒤 C가 빠지면 A가 다시 들어온다(제외 목록은 교체일에 풀림)
    assert [t["date"] for t in tr(res, "buy", "A")] == [S10, D("2010-04-01")]


def test_stop_falls_to_spx_when_no_candidate():
    rets = frame(IDX, ["A"], {("2010-02-10", "A"): -0.15})
    res = run(rets, lambda d: {"SPX": 0, "A": 3}, 0, 1)
    assert [(t["date"], t["ticker"]) for t in tr(res, "buy")][:2] == [(S10, "A"), (D("2010-02-11"), "SPX")]
    assert D("2010-02-26") > D("2010-02-11") and [t["date"] for t in tr(res, "buy", "A")] == [S10, D("2010-03-01")]


def test_spx_slot_has_no_stop():
    rets = frame(IDX, ["A"], {("2010-02-10", "SPX"): -0.3})
    res = run(rets, lambda d: {"SPX": 0, "A": -1}, 1, 0)
    assert res["stops"] == [] and len(res["trades"]) == 1


def test_stop_flagged_on_rebalance_day_excluded_from_stop_replacement():
    rets = frame(IDX, ["A", "B", "C"], {("2010-02-26", "A"): -0.15, ("2010-03-03", "B"): -0.15})
    res = run(rets, lambda d: {"SPX": 0, "A": 3, "B": 2, "C": 1}, 0, 2)
    assert [(s["asset"], s["date"], s["sold"]) for s in res["stops"]] == [("A", D("2010-02-26"), D("2010-03-01")), ("B", D("2010-03-03"), D("2010-03-04"))]
    assert [t["ticker"] for t in tr(res, "buy") if t["date"] == D("2010-03-04")] == ["SPX"]   # A를 다시 고르면 안 됨
    assert [t["ticker"] for t in tr(res, "buy") if t["date"] == D("2010-03-01")] == ["C"]


def test_stop_replacement_kr_stock_to_us_same_cash():
    rets = frame(IDX, ["KR1", "US1", "US2"], {("2010-02-10", "KR1"): -0.2, ("2011-06-15", "US2"): 1.0})
    res = run(rets, lambda d: {"SPX": 0, "KR1": 3, "US1": 2, "US2": 1}, 0, 2)
    # KR1 500만 → 400만, 거래세 0.2% 뺀 399.2만으로 US2 → ×2 = 798.4만(이익 399.2만 − 공제 250만 = 149.2만 × 22% = 328,240)
    assert tr(res, "buy", "US2")[0]["krw"] == pytest.approx(3_992_000)
    assert res["liq"] == pytest.approx(5_000_000 + 7_984_000 - 328_240)
    assert res["taxes_by_class"]["kr_free"] == pytest.approx(8_000)
    assert res["taxes_by_class"]["foreign"] == pytest.approx(328_240)


# ---------------------------------------------------------------- ⑦ 체결 시점·끝 날
def test_decision_fills_next_day_close():
    rets = frame(IDX, ["A", "B"], {("2010-02-01", "A"): 0.10})
    sc = lambda d: {"SPX": 0, "B": 3, "A": -1} if d >= D("2010-01-29") else {"SPX": 0, "A": 3, "B": 1}
    res = run(rets, sc, 0, 1)
    sell = tr(res, "sell", "A")[0]
    assert sell["date"] == D("2010-02-01") and sell["krw"] == pytest.approx(11_000_000)     # 1/29 종가가 아니라 2/1 종가
    assert tr(res, "buy", "B")[0]["date"] == D("2010-02-01") and tr(res, "buy", "B")[0]["krw"] == pytest.approx(11_000_000)


def test_end_day_never_decided_and_only_liquidation():
    rets = frame(IDX, ["A"], {("2012-12-31", "A"): 0.5})
    calls = []

    def decide(d):
        calls.append(d)
        return {"SPX": 0, "A": 3}
    res = run(rets, decide, 0, 1)
    assert E10 not in calls and calls[0] == D("2009-12-31") and D("2012-11-30") in calls
    assert all(t["date"] == S10 for t in res["trades"])                   # 매매는 첫날 매수뿐, 끝 날 매매 없음
    assert res["liq"] == pytest.approx(15_000_000 - (15_000_000 - 10_000_000 - 2_500_000) * 0.22)


def test_stop_before_end_day_left_to_liquidation():
    rets = frame(IDX, ["A", "B"], {("2012-12-28", "A"): -0.2})
    res = run(rets, lambda d: {"SPX": 0, "A": 3, "B": 2}, 0, 1)
    assert len(res["stops"]) == 1 and res["stops"][0]["date"] == D("2012-12-28") and res["stops"][0]["sold"] is None
    assert tr(res, "sell") == [] and res["swaps"] == 0
    assert res["liq"] == pytest.approx(8_000_000)


def test_spx_front_slot_swap_single_trade():
    rets = frame(IDX, ["B", "C"])
    sc = lambda d: {"SPX": 0, "B": 3, "C": -1} if d >= D("2010-01-29") else {"SPX": 0, "C": 1}
    res = run(rets, sc, 0, 2)
    after = [t for t in res["trades"] if t["date"] > S10]
    assert [(t["side"], t["ticker"]) for t in after] == [("sell", "C"), ("buy", "B")] and res["swaps"] == 1


# ---------------------------------------------------------------- ⑧ 통화
def test_pre_2000_no_fx_no_fx_cost():
    rets = frame(IDX90, [])
    res = run_window(rets, None, None, D("1995-01-02"), D("1997-12-31"), lambda d: {"SPX": 0}, 1, 0, "M", kind_of, costs=Costs5())
    assert res["liq"] == pytest.approx(1e7 * (1 - 0.0008) / (1 + 0.0008), rel=1e-12)


def test_post_2000_fx_converts_and_costs():
    rets = frame(IDX, [])
    fx = pd.Series(1000.0, index=IDX)
    fx[D("2012-12-31")] = 2000.0
    res = run_window(rets, fx, None, S10, E10, lambda d: {"SPX": 0}, 1, 0, "M", kind_of, costs=Costs5())
    assert res["nav"].iloc[-1] / res["nav"].iloc[0] == pytest.approx(2.0)
    flat = run_window(rets, pd.Series(1000.0, index=IDX), None, S10, E10, lambda d: {"SPX": 0}, 1, 0, "M", kind_of, costs=Costs5())
    assert flat["liq"] == pytest.approx(1e7 / 1.0018 * 0.9992 * 0.999, rel=1e-12)


def test_fee_gap_applied_only_to_etf_kinds():
    rets = frame(IDX, ["E1", "S1"])
    sc = {"SPX": 0, "E1": 1, "S1": 1}
    g = R.FEE_GAP / R.TRADING_DAYS
    n = len(IDX[(IDX >= S10) & (IDX <= E10)]) - 1
    res = run_window(rets, FLAT_FX, None, S10, E10, lambda d: sc, 1, 1, "M", kind_of, costs=ZERO)
    assert res["liq"] == pytest.approx(5_000_000 * (1 - g) ** n + 5_000_000)
    assert bench_window(rets, FLAT_FX, None, S10, E10, costs=ZERO) == pytest.approx(1e7)   # SPX는 보수 차이 없음


# ---------------------------------------------------------------- ⑨ 배당
def test_dividend_tax_only_and_basis_added():
    rets = frame(IDX, [], {("2012-12-31", "SPX"): 1.0})
    dy = pd.DataFrame({"SPX": np.where(IDX.year == 2012, 0.0001, 0.0)}, index=IDX)
    n3 = len(IDX[(IDX.year == 2012) & (IDX <= E10)])
    gross = 1e7 * 0.0001 * n3
    want = 2e7 - 0.15 * gross - 0.22 * ((2e7 - (1e7 + gross)) - 2_500_000)
    res = run(rets, lambda d: {"SPX": 0}, 1, 0, dy=dy)
    assert res["liq"] == pytest.approx(want)
    assert bench_window(rets, FLAT_FX, dy, S10, E10, costs=ZERO) == pytest.approx(want)
    assert res["nav"].iloc[-2] == pytest.approx(1e7 - 0.15 * 1e7 * 0.0001 * (n3 - 1))      # 배당액을 평가액에 더하지 않음
    assert want > 2e7 - 0.15 * gross - 0.22 * (1e7 - 2_500_000)                            # basis 안 더한 값보다 세금이 작다


# ---------------------------------------------------------------- 그 밖
def test_bad_inputs_fail_closed():
    rets = frame(IDX, ["A"])
    ok = lambda d: {"SPX": 0, "A": 1}
    with pytest.raises(ValueError):
        run(rets, lambda d: {"A": 1}, 0, 1)
    with pytest.raises(ValueError):
        run(rets, lambda d: {"SPX": float("nan")}, 0, 1)
    with pytest.raises(ValueError):
        run(rets, ok, 0, 1, start=IDX[0])
    with pytest.raises(ValueError):
        run(rets, ok, 0, 1, rebal="X")
    with pytest.raises(ValueError):
        run(rets.drop(columns="SPX"), ok, 0, 1)
    fx = pd.Series(1000.0, index=IDX)
    fx[D("2011-03-01")] = float("nan")
    with pytest.raises(ValueError):
        run(rets, ok, 0, 1, fx=fx)


def test_window_bounds():
    assert window_bounds(IDX, [2009, 2010, 2011]) == [(S10, E10)]
    long = pd.bdate_range("2020-01-01", "2026-12-31")
    assert [s.year for s, _ in window_bounds(long, [2022, 2023])] == [2022]          # 2023 구간은 2025-12-31 > LAST
    assert window_bounds(IDX[IDX.year != 2011], [2010]) == []                         # 중간 해 통째 없음
    assert window_bounds(IDX[~((IDX.year == 2011) & (IDX.month == 6))], [2010]) == []  # 중간 달 없음
    assert window_bounds(IDX[IDX <= D("2012-12-04")], [2010]) == []                    # 마지막 달 중도 절단
    assert window_bounds(IDX[IDX >= D("2010-01-12")], [2010]) == []                    # 첫 달 중도 시작
    assert window_bounds(IDX.drop(D("2010-01-04")), [2010], us_calendar=True) == []    # 첫 거래일 하루 잘림(미국 달력)
    assert window_bounds(IDX.drop(D("2012-12-31")), [2010], us_calendar=True) == []    # 끝 거래일 하루 잘림(미국 달력)
    assert window_bounds(IDX.drop(D("2012-12-31")), [2010]) == [(S10, D("2012-12-28"))]   # 달력 없으면 12월 마지막 주 안이면 인정
    assert window_bounds(IDX.drop(D("2012-12-31")), [2010], closes_year_end=True, us_calendar=True) == [(S10, D("2012-12-28"))]   # 연말 휴장 시장
    assert window_bounds(IDX[IDX >= S10], [2010]) == []                                # 첫날 앞 거래일 없음
    gap = IDX[~((IDX >= D("2011-06-03")) & (IDX <= D("2011-06-24")))]                  # 36개월 다 있지만 2주 넘게 빠짐
    assert len({(d.year, d.month) for d in gap[(gap >= S10) & (gap <= E10)]}) == 36 and window_bounds(gap, [2010]) == []


def test_window_bounds_real_calendars():
    # 2007-01-02는 포드 애도일 휴장(SPECIAL_CLOSURES) → 첫 거래일 1월 3일
    cal = pd.bdate_range("2005-12-01", "2011-02-28").drop([D("2007-01-01"), D("2007-01-02"), D("2008-01-01"), D("2009-01-01")])
    for us in (False, True):
        got = window_bounds(cal, [2007, 2008], us_calendar=us)
        assert [s for s, _ in got] == [D("2007-01-03"), D("2008-01-02")]
    assert window_bounds(cal.drop(D("2007-01-03")), [2007], us_calendar=True) == []   # 1/3도 빠지면 하루 잘림
    # 1952년 전 토요일 거래: 1931-12-31은 목요일, 1933-01-02는 월요일; 1932년은 1월 2일(토)이 첫 거래일
    sat = pd.bdate_range("1931-11-01", "1936-03-31", freq="C", weekmask="Mon Tue Wed Thu Fri Sat")
    sat = sat[~((sat.month == 1) & (sat.day == 1))]
    got = window_bounds(sat, [1932])
    assert [s for s, _ in got] == [D("1932-01-02")]
    # 12월 31일이 토요일인 해(1932-12-31=토)가 구간 끝: 1930 시작 구간
    sat2 = pd.bdate_range("1929-11-01", "1934-03-31", freq="C", weekmask="Mon Tue Wed Thu Fri Sat")
    sat2 = sat2[~((sat2.month == 1) & (sat2.day == 1))]
    assert [e for _, e in window_bounds(sat2, [1930])] == [D("1932-12-31")]
    # 달력 범위 밖(1932)은 us_calendar=True여도 느슨한 규칙으로 대체
    assert len(window_bounds(sat, [1932], us_calendar=True)) == 1


def test_rules_constants():
    assert (R.CAPITAL, R.WINDOW_YEARS, R.STOCK_CAP, R.STOP_REL, R.KR_SELL_TAX, R.FEE_GAP) == (1e7, 3, 0.5, -0.10, 0.0020, 0.0020)
    assert R.LAST == D("2025-06-30") and R.TAX is TAX
    assert (TAX["foreign"], TAX["deduction"], TAX["div_foreign"], TAX["domestic"]) == (0.22, 2_500_000.0, 0.15, 0.154)
    assert math.isclose(annualized(R.CAPITAL * 1.331), 0.10)


def test_rules_numbers_in_docs():
    doc = (ROOT / "docs/LAB.md").read_text(encoding="utf-8")
    sec = doc[doc.index("8. **새 기준 4개 트랙 공통 틀"):]
    for needle in (f"{R.CAPITAL / 10000:,.0f}만", f"{R.WINDOW_YEARS}년", f"{R.STOP_REL * 100:.0f}%p", str(R.STOCK_CAP),
                   f"{R.FEE_GAP * 100:.2f}%p", R.LAST.date().isoformat(), f"{R.KR_SELL_TAX:.4f}"):
        assert needle in sec, needle
    for k in range(1, 18):
        assert f"({k})" in sec or f"{k}." in sec
    res = (ROOT / "docs/LAB_RESULTS.md").read_text(encoding="utf-8")
    assert max(int(x) for x in re.findall(r"누적 시도 (\d{3,})", res)) == 678


# ---------------------------------------------------------------- 대기 매매 줄(pending): 연속 손절·교체가 겹치는 순서
@pytest.mark.parametrize("first,second", [("A", "B"), ("B", "A")])
def test_pending_queue_all_orders_consecutive_stops_then_rebalance(first, second):
    rets = frame(IDX, ["A", "B", "C", "D"], {("2010-02-10", first): -0.15, ("2010-02-11", second): -0.15})
    res = run(rets, lambda d: {"SPX": 0, "A": 4, "B": 3, "C": 2, "D": 1}, 0, 2)
    assert [len(tr(res, "sell", x)) for x in ("A", "B")] == [1, 1]            # 같은 자산 매도는 한 번
    assert [(s["asset"], s["sold"]) for s in res["stops"]] == [(first, D("2010-02-11")), (second, D("2010-02-12"))]
    assert [t["ticker"] for t in tr(res, "buy") if t["date"] == D("2010-02-12")] == ["D"]   # 손절한 둘·든 C는 다시 고르지 않음
    assert [t["date"] for t in tr(res, "buy", "A")] == [S10, D("2010-03-01")]  # 교체일에 제외 목록이 풀려 마지막 결정이 남음
    assert res["swaps"] == 3


# ---------------------------------------------------------------- 미리 검수 지적 1~10
def test_spx_shared_slots_sell_only_their_share():                  # 지적 1
    rets = frame(IDX, ["A", "E1"])
    sc = lambda d: {"SPX": 0, "A": 3} if d >= D("2010-01-29") else {"SPX": 0, "A": -1}
    res = run(rets, sc, 0, 2, rebal="M")                              # SPX 두 칸(500만씩) 중 한 칸만 A로
    assert tr(res, "sell", "SPX")[0]["krw"] == pytest.approx(5_000_000) and tr(res, "buy", "A")[0]["krw"] == pytest.approx(5_000_000)
    sc2 = lambda d: {"SPX": 0, "E1": 3} if d >= D("2010-01-29") else {"SPX": 0, "E1": -1}
    res2 = run(rets, sc2, 1, 1)                                       # ETF 묶음·주식 묶음에 SPX가 한 칸씩
    assert tr(res2, "sell", "SPX")[0]["krw"] == pytest.approx(5_000_000) and tr(res2, "buy", "E1")[0]["krw"] == pytest.approx(5_000_000)
    assert res2["nav"].iloc[-1] == pytest.approx(1e7)


def test_stop_pick_ignores_missing_scores():                        # 지적 2
    rets = frame(IDX, ["A", "B", "C", "D"], {("2010-02-10", "A"): -0.15})
    for bad in (float("nan"), None):
        res = run(rets, lambda d: {"SPX": 0, "A": 4, "B": 1, "C": bad, "D": 3}, 0, 1)
        assert [t["ticker"] for t in tr(res, "buy") if t["date"] == D("2010-02-11")] == ["D"]


def test_stop_boundary_is_strict_both_sides():                      # 지적 3
    for a, spx in [(0.0, 0.10), (-0.05, 0.05)]:                       # 정확히 -10%p: 손절 아님
        res = run(frame(IDX, ["A"], {("2010-02-10", "A"): a, ("2010-02-10", "SPX"): spx}), lambda d: {"SPX": 0, "A": 3}, 0, 1)
        assert res["stops"] == [], (a, spx)
    res = run(frame(IDX, ["A"], {("2010-02-10", "A"): 0.0, ("2010-02-10", "SPX"): 0.1001}), lambda d: {"SPX": 0, "A": 3}, 0, 1)
    assert len(res["stops"]) == 1                                     # -10.01%p: 손절


def _acct(kinds):
    from quant.lab.track.book import _Acct
    return _Acct(kinds, ZERO)


def test_year_end_cash_shortfall_sales_count_in_same_year():       # 지적 4
    a = _acct({"A": "us_stock", "SPX": "spx"})
    b = a.b
    b.cash, b.q, b.basis, b.realized_year = 0.0, {"A": 5e6}, {"A": 5e6}, 5e6          # A 두 배(가격 2) → 평가 1천만
    a.year_end(pd.Series({"A": 2.0, "SPX": 1.0}), 1.0, D("2010-12-31"))
    p = 0.22 * 2.5e6 / (1 - 0.22 / 2)                                 # 팔아 번 돈 P = 0.22 × (250만 + P/2)
    assert b.taxes == pytest.approx(0.22 * (2.5e6 + p / 2), abs=0.01)
    assert b.realized_year == 0.0 and abs(b.cash) < 0.01


def test_year_end_covers_immediate_tax_of_domestic_etf():          # 지적 5
    a = _acct({"KF": "kr_foreign_etf", "SPX": "spx"})
    b = a.b
    b.cash, b.q, b.basis, b.realized_year = 0.0, {"KF": 5e6}, {"KF": 5e6}, 5e6
    a.year_end(pd.Series({"KF": 2.0, "SPX": 1.0}), 1.0, D("2010-12-31"))
    assert b.cash >= -0.01 and b.cash < 1.0 and b.realized_year == 0.0


def test_missing_prices_fail_closed():                              # 지적 6
    sc = lambda d: {"SPX": 0, "A": 3}
    with pytest.raises(ValueError):
        run(frame(IDX, ["A"], {("2011-05-02", "SPX"): float("nan")}), sc, 0, 1)
    with pytest.raises(ValueError):
        bench_window(frame(IDX, ["A"], {("2011-05-02", "SPX"): float("nan")}), FLAT_FX, None, S10, E10)
    with pytest.raises(ValueError):                                   # 보유 중 가격 없음
        run(frame(IDX, ["A"], {("2011-05-02", "A"): float("nan")}), sc, 0, 1)
    with pytest.raises(ValueError):                                   # 끝 날 보유 가격 없음
        run(frame(IDX, ["A"], {("2012-12-31", "A"): float("nan")}), sc, 0, 1)
    with pytest.raises(ValueError):                                   # 체결일 가격 없음
        run(frame(IDX, ["A", "B"], {("2010-02-01", "B"): float("nan")}),
            lambda d: {"SPX": 0, "B": 3} if d >= D("2010-01-29") else {"SPX": 0, "A": 3}, 0, 1)
    assert math.isnan(annualized(float("nan")))


def test_fx_depends_on_window_year():                               # 지적 7
    r90 = frame(IDX90, [])
    fx90 = pd.Series(np.linspace(700, 1400, len(IDX90)), index=IDX90)
    dec = lambda d: {"SPX": 0}
    a = run_window(r90, None, None, D("1995-01-02"), D("1997-12-31"), dec, 1, 0, "M", kind_of, costs=Costs5())
    b = run_window(r90, fx90, None, D("1995-01-02"), D("1997-12-31"), dec, 1, 0, "M", kind_of, costs=Costs5())
    assert a["liq"] == pytest.approx(b["liq"])                        # 탐색 구간은 환율을 무시
    with pytest.raises(ValueError):                                   # 확인 구간은 환율 필수
        run_window(frame(IDX, []), None, None, S10, E10, dec, 1, 0, "M", kind_of, costs=ZERO)


def test_same_day_stops_and_simultaneous_rebalance_no_duplicates():  # 지적 9
    rets = frame(IDX, ["A", "B", "C", "D"], {("2010-02-10", "A"): -0.15, ("2010-02-10", "B"): -0.15})
    res = run(rets, lambda d: {"SPX": 0, "A": 4, "B": 3, "C": 2, "D": 1}, 0, 2)
    assert sorted(t["ticker"] for t in tr(res, "sell") if t["date"] == D("2010-02-11")) == ["A", "B"]
    assert sorted(t["ticker"] for t in tr(res, "buy") if t["date"] == D("2010-02-11")) == ["C", "D"]
    assert len(res["stops"]) == 2 and res["swaps"] >= 2
    r2 = frame(IDX, ["A", "B", "C", "D"], {("2010-02-10", "A"): 0.10, ("2010-02-10", "B"): -0.05})
    sc = lambda d: {"SPX": 0, "A": -1, "B": -1, "C": 2, "D": 1} if d >= D("2010-02-26") else {"SPX": 0, "A": 4, "B": 3, "C": 0.5, "D": 0.4}
    res2 = run(r2, sc, 0, 2)
    on = {t["ticker"]: t["krw"] for t in tr(res2, "buy") if t["date"] == D("2010-03-01")}
    assert on == pytest.approx({"C": 5_500_000, "D": 4_750_000}) and res2["swaps"] == 2


def test_multi_year_settlement_proportional_sales_and_final_deduction():  # 지적 10
    t1 = 0.22 * (3e6 - 2.5e6)
    c1, b1 = 8e6 - t1 * 8 / 13, 5e6 - t1 * 5 / 13
    g2 = 0.5 * c1
    t2 = 0.22 * (g2 - 2.5e6)
    d2 = 1.5 * c1
    d3, b2 = d2 - t2 * d2 / (d2 + b1), b1 - t2 * b1 / (d2 + b1)
    want = d3 + 2 * b2 - 0.22 * (b2 - 2.5e6)
    rets = frame(IDX, ["A", "B", "C", "D"], {("2010-03-01", "A"): 0.6, ("2011-03-01", "C"): 0.5, ("2012-03-01", "B"): 1.0})

    def sc(d):
        if d >= D("2011-09-30"):
            return {"SPX": 0, "C": -1, "B": 3, "D": 2, "A": -1}
        if d >= D("2010-09-30"):
            return {"SPX": 0, "A": -1, "B": 3, "C": 2, "D": 1}
        return {"SPX": 0, "A": 4, "B": 3, "C": 2, "D": 1}
    res = run(rets, sc, 0, 2)
    assert res["liq"] == pytest.approx(want, rel=1e-9)


# ---------------------------------------------------------------- 미리 검수 지적(2차) 1~10
def test_spx_slot_quantities_follow_year_end_sales():              # 지적 1
    rets = frame(IDX, ["A", "B", "C"], {("2010-03-01", "A"): 1.0})

    def sc(d):
        if d >= D("2012-03-30"):
            return {"SPX": 0, "C": 3, "A": -1, "B": -1}
        if d >= D("2011-06-30"):
            return {"SPX": 0, "B": -1, "A": -1, "C": -1}
        if d >= D("2011-01-31"):
            return {"SPX": 0, "B": 3, "A": -1, "C": -1}
        if d >= D("2010-09-30"):
            return {"SPX": 0, "A": -1, "B": -1, "C": -1}
        return {"SPX": 0, "A": 3, "B": -1, "C": -1}
    res = run(rets, sc, 0, 3)
    sells = tr(res, "sell", "SPX")
    assert any(t["date"] == D("2010-12-31") for t in sells)          # 연말 부족 현금 비례 매도가 실제로 SPX를 팔았다
    swaps = [t for t in sells if t["date"] in (D("2011-02-01"), D("2012-04-02"))]
    assert len(swaps) == 2 and swaps[1]["krw"] == pytest.approx(swaps[0]["krw"], rel=1e-9)   # 칸 몫만큼 팔림(B는 가격 변동 없음)


def test_first_day_missing_prices_fail_closed():                   # 지적 2
    dec = lambda d: {"SPX": 0, "A": 3}
    with pytest.raises(ValueError):
        run(frame(IDX, ["A"], {("2010-01-04", "A"): float("nan")}), dec, 0, 1)
    with pytest.raises(ValueError):
        run(frame(IDX, ["A"], {("2010-01-04", "SPX"): float("nan")}), dec, 0, 1)
    with pytest.raises(ValueError):
        bench_window(frame(IDX, ["A"], {("2010-01-04", "SPX"): float("nan")}), FLAT_FX, None, S10, E10)


@pytest.mark.parametrize("bad", [0.0, -5.0, float("inf"), float("-inf")])
def test_fx_must_be_finite_positive_everywhere(bad):               # 지적 4
    for day in ("2012-12-31", "2011-03-01"):
        fx = FLAT_FX.copy()
        fx[D(day)] = bad
        with pytest.raises(ValueError):
            run(frame(IDX, []), lambda d: {"SPX": 0}, 1, 0, fx=fx)
        with pytest.raises(ValueError):
            bench_window(frame(IDX, []), fx, None, S10, E10)


def test_domestic_dividends_taxes_and_basis_in_mixed_account():    # 지적 5
    day = D("2012-06-15")
    jump = {("2012-12-31", c): v for c, v in (("US1", 2.0), ("KF", 1.0), ("KR1", 1.0))}
    rets = frame(IDX, ["US1", "KF", "KR1"], jump)
    dy = pd.DataFrame({c: np.where(IDX == day, 0.01, 0.0) for c in ("US1", "KF", "KR1")}, index=IDX)
    res = run(rets, lambda d: {"SPX": 0, "KF": 1, "US1": 2, "KR1": 1.5}, 1, 2, dy=dy)
    # 배당: KF 5만(15.4% 7,700) · KR1 2.5만(3,850) · US1 2.5만(15% 3,750) → 현금 -15,300, 취득가에 재투자 배당액이 더해짐
    # 청산: US1 750만(이익 497.5만 − 공제 250만 = 247.5만 × 22% = 544,500) · KF 1천만(이익 495만 × 15.4% = 762,300) · KR1 500만(거래세 1만)
    assert res["liq"] == pytest.approx(22_500_000 - 15_300 - 544_500 - 762_300 - 10_000)
    t = res["taxes_by_class"]
    assert t["foreign"] == pytest.approx(3_750 + 544_500) and t["domestic_etf"] == pytest.approx(7_700 + 762_300)
    assert t["kr_free"] == pytest.approx(3_850 + 10_000)


def test_sell_buy_and_liquidation_price_checks_each_fail():       # 지적 6
    sw = lambda d: {"SPX": 0, "B": 3, "A": -1} if d >= D("2010-01-29") else {"SPX": 0, "A": 3, "B": 1}
    with pytest.raises(ValueError, match="매도일"):                  # 팔 자산의 체결일 가격 없음
        run(frame(IDX, ["A", "B"], {("2010-02-01", "A"): float("nan")}), sw, 0, 1)
    with pytest.raises(ValueError, match="체결일"):                  # 살 자산의 체결일 가격 없음
        run(frame(IDX, ["A", "B"], {("2010-02-01", "B"): float("nan")}), sw, 0, 1)
    with pytest.raises(ValueError, match="청산일"):                  # 두 번째 보유 자산의 청산일 가격 없음
        run(frame(IDX, ["A", "B"], {("2012-12-31", "B"): float("nan")}), lambda d: {"SPX": 0, "A": 3, "B": 2}, 0, 2)


def test_quarterly_decides_only_on_quarter_ends():                 # 지적 7
    rets = frame(IDX, ["A", "B"])
    calls = []

    def sc(d):
        calls.append(d)
        return {"SPX": 0, "B": 3, "A": -1} if d >= D("2010-01-29") else {"SPX": 0, "A": 3, "B": 1}
    res = run(rets, sc, 0, 1, rebal="Q")
    want = [D("2009-12-31")] + [d for d in pd.Series(IDX, index=IDX).groupby([IDX.year, IDX.month]).max()
                                if S10 <= d < E10 and d.month in (3, 6, 9, 12)]
    assert calls == want
    after = [(t["date"], t["side"], t["ticker"]) for t in res["trades"] if t["date"] > S10]
    assert after == [(D("2010-04-01"), "sell", "A"), (D("2010-04-01"), "buy", "B")]       # 1·2월 순위 변화는 무시, 3월 말 결정 → 다음 거래일 체결


def test_rebalance_day_two_stops_both_excluded():                   # 지적 8
    rets = frame(IDX, ["A", "B", "C", "D"], {("2010-02-26", "A"): -0.15, ("2010-02-26", "B"): -0.15})
    res = run(rets, lambda d: {"SPX": 0, "A": 4, "B": 3, "C": 2, "D": 1}, 0, 2)
    assert [(s["asset"], s["date"], s["sold"]) for s in res["stops"]] == [("A", D("2010-02-26"), D("2010-03-01")), ("B", D("2010-02-26"), D("2010-03-01"))]
    assert sorted(t["ticker"] for t in tr(res, "buy") if t["date"] == D("2010-03-01")) == ["C", "D"]
    assert [t["date"] for t in tr(res, "buy", "A")] == [S10, D("2010-04-01")] and [t["date"] for t in tr(res, "buy", "B")] == [S10]


def test_stop_replacement_needs_score_above_spx():                 # 지적 9
    rets = frame(IDX, ["A", "B", "C"], {("2010-02-10", "A"): -0.15})
    res = run(rets, lambda d: {"SPX": 0.5, "A": 3, "B": 0.5, "C": 0.2}, 0, 1)    # B는 SPX와 같고 C는 낮음
    assert [t["ticker"] for t in tr(res, "buy") if t["date"] == D("2010-02-11")] == ["SPX"]
