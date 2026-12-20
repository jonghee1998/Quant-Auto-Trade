"""새 기준 공통 틀 구간 장부(quant/lab/track): 합성 값만, 인터넷 없음. 손계산 값으로 고정한다."""
from __future__ import annotations

import pathlib

import pandas as pd
import pytest

from quant.lab import household as H
from quant.lab.track import book as B
from quant.lab.track import rules as R

ZERO = H.Costs5(0.0, 0.0, 0.0)
CAP = R.CAPITAL
ROOT = pathlib.Path(__file__).resolve().parents[1]


def kind_of(a):
    return {"KR1": ("kr", "etf"), "KR2": ("kr", "etf"), "KS1": ("kr", "stock")}.get(a, ("us", "stock" if a.startswith("ST") else "etf"))


def frame(dates, cols, moves):
    """moves: {(날짜 문자열, 자산): 그날 수익}. 나머지는 0."""
    df = pd.DataFrame(0.0, index=pd.DatetimeIndex(dates), columns=cols)
    for (d, a), v in moves.items():
        df.loc[pd.Timestamp(d), a] = v
    return df


def run(rets, decide, n_e, n_s, start, end, rebal="M", fx=None, dy=None, fee_gap=0.0, costs=ZERO):
    return B.run_window(rets, fx, dy, start, end, decide, n_e, n_s, rebal, kind_of, costs=costs, fee_gap=fee_gap)


# ⑥ 묶음 비중
def test_sleeve_weights():
    assert B.sleeve_weights(3, 10) == (0.5, 0.5)
    assert B.sleeve_weights(2, 0) == (1, 0)
    assert B.sleeve_weights(0, 10) == (0, 1)
    assert B.sleeve_weights(3, 2) == pytest.approx((0.6, 0.4))
    with pytest.raises(ValueError):
        B.sleeve_weights(0, 0)


# ⑤ SPX보다 높은 후보가 없으면 SPX
def test_no_candidate_above_spx_fills_spx():
    sc = {"SPX": 1.0, "A": 0.5, "B": float("nan")}
    assert B.fill_slots(sc, [None, None], set(), 2, 1.0) == ["SPX", "SPX"]
    assert B.fill_slots({"SPX": 1.0, "A": 2.0}, [None, None], set(), 2, 1.0) == ["A", "SPX"]  # 후보가 칸보다 적음
    assert B.fill_slots({"A": 2.0}, [None], set(), 1, float("nan")) == ["SPX"]  # SPX 점수를 모르면 문턱을 못 넘음


# ④ 완충: 칸 2개면 ceil(3)위까지 유지, 4위는 교체
def test_buffer_keeps_rank3_replaces_rank4():
    sc = {"SPX": 0.0, "C": 9, "D": 8, "A": 7, "B": 6, "E": 5}
    assert B.fill_slots(sc, ["A", "B"], set(), 2, 0.0) == ["A", "C"]  # A 3위 유지, B 4위 교체
    assert B.fill_slots(sc, ["B", "A"], set(), 2, 0.0) == ["C", "A"]
    assert B.fill_slots(sc, ["A", "B"], set(), 2, 7.5) == ["C", "D"]  # SPX보다 낮으면 3위여도 교체
    assert B.fill_slots({"SPX": 0.0, "C": 9}, ["A", None], set(), 2, 0.0) == ["C", "SPX"]  # 점수 없는 보유는 유지 안 함
    assert B.fill_slots(sc, ["A", "B"], {"A"}, 2, 0.0) == ["C", "B"]  # 손절한 것은 유지·후보 아님(A 빠지면 B가 3위로 유지)


def test_fill_slots_spx_slot_stays_when_later_slot_vacates():
    sc = {"SPX": 0.0, "B": 3, "C": -1}
    assert B.fill_slots(sc, ["SPX", "C"], set(), 2, 0.0) == ["SPX", "B"]  # 매매 1건: C→B
    assert B.fill_slots(sc, ["C", "SPX"], set(), 2, 0.0) == ["B", "SPX"]
    sc = {"SPX": 0.0, "B": 5, "D": 4, "C": -1, "E": -1}
    # 칸 3개 완충 5위 안: C·E 점수 < SPX라 빠짐, 후보 B·D → 빠진 두 칸에, SPX 칸은 그대로
    assert B.fill_slots(sc, ["SPX", "C", "E"], set(), 3, 0.0) == ["SPX", "B", "D"]
    assert B.fill_slots(sc, ["C", "SPX", "E"], set(), 3, 0.0) == ["B", "SPX", "D"]
    # 새 후보가 1개뿐이면 빠진 칸 하나만 후보, 다른 빠진 칸은 SPX, 기존 SPX 칸 그대로
    assert B.fill_slots({"SPX": 0.0, "B": 5, "C": -1, "E": -1}, ["SPX", "C", "E"], set(), 3, 0.0) == ["SPX", "B", "SPX"]


def test_fill_slots_spx_slot_stays_when_no_candidates():
    assert B.fill_slots({"SPX": 1.0, "A": 0.0}, ["SPX", "A"], set(), 2, 1.0) == ["SPX", "SPX"]
    assert B.fill_slots({"SPX": 1.0}, ["SPX", "SPX"], set(), 2, 1.0) == ["SPX", "SPX"]


def test_fill_slots_surplus_spx_slot_takes_candidate():
    # 칸 2개 모두 SPX, 후보 1개 → 필요한 SPX 칸(앞)은 그대로, 남는 뒤 SPX 칸이 후보를 받음
    assert B.fill_slots({"SPX": 0.0, "B": 3}, ["SPX", "SPX"], set(), 2, 0.0) == ["SPX", "B"]
    # 보유가 유지되고 남는 칸이 SPX 칸이면 그 칸이 후보를 받음
    assert B.fill_slots({"SPX": 0.0, "A": 9, "B": 3}, ["SPX", "A"], set(), 2, 0.0) == ["B", "A"]


# ② 세금 손계산: 해외 22%·250만 공제, ISA 200만 비과세·9.9%
def test_foreign_and_isa_tax_hand_values():
    d = pd.bdate_range("2021-03-01", periods=6)
    rets = frame(d, ["SPX", "KR1"], {(d[2], "SPX"): 1.0, (d[2], "KR1"): 1.0})
    assert B.bench_window(rets, None, None, d[1], d[5], costs=ZERO) == pytest.approx(CAP * 2 - (CAP - 2_500_000) * 0.22)  # 18,350,000
    assert B.bench_window(rets, None, None, d[1], d[5], costs=ZERO) == pytest.approx(18_350_000)
    r = run(rets, lambda x: {"SPX": 0.0, "KR1": 1.0}, 1, 0, d[1], d[5])
    assert r["liq"] == pytest.approx(20_000_000 - (10_000_000 - 2_000_000) * 0.099)  # 19,208,000
    assert r["transfers"] == {"count": 0, "amount": 0.0}


def _month_end_frame(moves, cols):
    d = pd.bdate_range("2021-01-26", periods=9)  # 1/26 .. 2/5, 1/29 금요일이 월말
    return d, frame(d, cols, {(d[k], a): v for (k, a), v in moves.items()})


# ②·⑦ ISA → 해외 옮기기 1회: contrib 원금부터 줄임, 체결은 d+1 종가
def test_transfer_isa_to_foreign_reduces_contrib():
    d, rets = _month_end_frame({(2, "KR1"): 0.5, (2, "KR2"): 0.5, (5, "SPX"): 0.08}, ["SPX", "KR1", "KR2"])
    first = d[0]

    def decide(x):
        return {"SPX": 0.0, "KR1": 1.0, "KR2": 0.9} if x <= first else {"SPX": 1.0, "KR1": 0.5, "KR2": 2.0}
    r = run(rets, decide, 2, 0, d[1], d[8])
    assert r["transfers"]["count"] == 1 and r["transfers"]["amount"] == pytest.approx(7_500_000)
    assert r["isa_contrib"] == pytest.approx(2_500_000)  # 10M − 7.5M
    # 해외: 7.5M × 1.08 = 8.1M(이익 60만 < 공제 250만 → 세금 0) / ISA 7.5M, (5M−200만)×9.9% = 297,000 → 7.203M. KR2는 SPX 대비 −8%p라 손절 없음
    assert r["liq"] == pytest.approx(8_100_000 + 7_203_000)
    assert [t["date"] for t in r["trade_log"] if t["side"] == "sell"] == [d[4]]  # 2/1 종가(월말 1/29 다음 거래일)


# ②·⑨ 해외 → ISA 옮기기: 해외 쪽 판 손익이 그해 통산에 들어가고 ISA contrib 늘어남
def test_transfer_foreign_to_isa_counts_realized_gain():
    d, rets = _month_end_frame({(2, "SPX"): 0.5, (5, "KR1"): 1.0}, ["SPX", "KR1"])
    r = run(rets, lambda x: {"SPX": 1.0, "KR1": 2.0} if x > d[0] else {"SPX": 1.0, "KR1": 0.0}, 1, 0, d[1], d[8])
    assert r["transfers"]["count"] == 1 and r["transfers"]["amount"] == pytest.approx(15_000_000)
    assert r["isa_contrib"] == pytest.approx(15_000_000)
    # ISA 30M − (30M−15M−200만)×9.9% = 28.713M, 해외 실현 500만 − 250만 공제 → 55만 세금
    assert r["liq"] == pytest.approx(28_713_000 - 550_000)


# ⑦ 체결은 d 다음 거래일 종가: d+1 종가로 파는지(d 종가면 11M)
def test_execution_next_close():
    d, rets = _month_end_frame({(3, "KR1"): 0.1, (4, "KR1"): 0.1}, ["SPX", "KR1"])  # d[3]=1/29(결정일), d[4]=2/1(체결일)
    r = run(rets, lambda x: {"SPX": 0.0, "KR1": 1.0} if x <= d[0] else {"SPX": 1.0, "KR1": 0.5}, 1, 0, d[1], d[8])
    assert r["transfers"]["amount"] == pytest.approx(CAP * 1.1 * 1.1)  # 12.1M


# ⑦ 끝 날 = 교체일 = 해 마지막 날: decide 불림 없음, 매매는 liquidation 하나, 공제 한 번
def test_end_day_deduction_once_and_no_decide():
    d = pd.bdate_range("2021-11-22", "2021-12-31")  # 11/22(전 거래일) .. 12/31
    t = {x.strftime("%m%d"): x for x in d}
    rets = frame(d, ["SPX", "KR1"], {(t["1124"], "SPX"): 1.0})
    calls = []

    def decide(x):
        calls.append(x)
        return {"SPX": 1.0, "KR1": 2.0} if x == t["1130"] else {"SPX": 1.0, "KR1": 0.5}
    r = run(rets, decide, 2, 0, t["1123"], t["1231"])
    assert calls == [t["1122"], t["1130"]] and t["1231"] not in calls and r["decide_days"] == calls
    assert [x["date"] for x in r["trade_log"] if x["side"] == "sell"] == [t["1201"]]  # 끝 날 매매 로그 없음
    # 해외: 실현 500만(12/1 한 칸) + 평가이익 500만 → (1000만−250만)×22% = 165만 → 835만, ISA 1000만(이익 0)
    assert r["liq"] == pytest.approx(8_350_000 + 10_000_000)
    assert r["transfers"]["count"] == 1


# ③ 손절: SPX보다 10%p 넘게 떨어진 날 정하고 다음 날 팔기, 다음 순위 → 또 손절 → 다음 순위 → SPX, 다시 안 삼
def test_stop_replacement_next_rank_then_spx():
    d = pd.bdate_range("2021-01-04", periods=14)
    rets = frame(d, ["SPX", "A", "B", "C"], {(d[3], "A"): -0.12, (d[5], "B"): -0.12, (d[7], "C"): -0.12, (d[9], "A"): 0.5})
    sc = {"SPX": 0.0, "A": 3.0, "B": 2.0, "C": 1.0}
    r = run(rets, lambda x: sc, 1, 0, d[1], d[12])
    s = r["stops"]
    assert [(x["sold"], x["bought"], x["decided"], x["executed"]) for x in s] == [
        ("A", "B", d[3], d[4]), ("B", "C", d[5], d[6]), ("C", "SPX", d[7], d[8])]
    # 손실이라 세금 0, 끝에 SPX 보유(A가 오르더라도 다시 사지 않음)
    assert r["liq"] == pytest.approx(CAP * 0.88 ** 3)


def test_rebal_day_stop_asset_not_rebought_by_later_stop():
    d = pd.bdate_range("2021-01-25", periods=20)  # 1/25.. ; d[4]=1/29 월말 교체일, d[5]=2/1
    rets = frame(d, ["SPX", "A", "B", "C"], {(d[4], "A"): -0.20, (d[8], "B"): -0.20})
    sc = {"SPX": 0.0, "A": 3.0, "B": 2.0, "C": 1.0}
    r = run(rets, lambda x: sc, 1, 0, d[1], d[15])
    assert [(x["sold"], x["bought"], x["decided"], x["executed"]) for x in r["stops"]] == [
        ("A", "B", d[4], d[5]), ("B", "C", d[8], d[9])]  # B 손절 뒤 A(점수 최고)를 다시 사지 않음


def test_stop_relative_to_spx_and_spx_slot_never_stopped():
    d = pd.bdate_range("2021-01-04", periods=10)
    # A가 −12%여도 SPX도 −5%면 상대 −7%p → 손절 없음
    r = run(frame(d, ["SPX", "A"], {(d[3], "A"): -0.12, (d[3], "SPX"): -0.05}), lambda x: {"SPX": 0.0, "A": 1.0}, 1, 0, d[1], d[8])
    assert r["stops"] == []
    # SPX 칸은 SPX가 −50%여도 손절 없음
    r = run(frame(d, ["SPX", "A"], {(d[3], "SPX"): -0.5}), lambda x: {"SPX": 1.0, "A": 0.5}, 1, 0, d[1], d[8])
    assert r["stops"] == [] and r["trades"] == 1


# ③ 손절 교체가 다른 계좌 자산일 때 그날 돈을 옮긴다(PM 결정 2026-12-20)
def test_stop_replacement_across_accounts():
    d = pd.bdate_range("2021-01-04", periods=10)
    rets = frame(d, ["SPX", "A", "KR1"], {(d[3], "A"): -0.20, (d[8], "KR1"): 0.0})
    sc = {"SPX": 0.0, "A": 3.0, "KR1": 2.0}
    kinds = lambda a: ("kr", "stock") if a == "KR1" else ("us", "stock")  # noqa: E731
    r = B.run_window(rets, None, None, d[1], d[8], lambda x: sc, 0, 1, "M", kinds, costs=ZERO, fee_gap=0.0)
    assert [(x["sold"], x["bought"]) for x in r["stops"]] == [("A", "KR1")]
    assert r["transfers"]["count"] == 1 and r["transfers"]["amount"] == pytest.approx(8_000_000 * (1 - 0.0))
    assert r["isa_contrib"] == pytest.approx(8_000_000)
    # ISA 8M(이익 0, 비과세 안), 한국 주식 매도 거래세 0.2% 끝 날 → 8M×0.998
    assert r["liq"] == pytest.approx(8_000_000 * (1 - R.KR_SELL_TAX))


# ⑦ 끝 날 하루 전 손절 조건 → 체결일이 끝 날이라 따로 매매 없이 liquidation
def test_stop_on_day_before_end_not_traded():
    d = pd.bdate_range("2021-01-04", periods=8)
    r = run(frame(d, ["SPX", "A"], {(d[6], "A"): -0.12}), lambda x: {"SPX": 0.0, "A": 1.0}, 1, 0, d[1], d[7])
    assert r["stops"] == [] and r["trades"] == 1 and r["liq"] == pytest.approx(CAP * 0.88)


# 한국 주식 매도 거래세는 교체 매도에도 붙는다
def test_kr_sell_tax_on_rebalance_sale():
    d, rets = _month_end_frame({}, ["SPX", "KS1"])
    r = run(rets, lambda x: {"SPX": 0.0, "KS1": 1.0} if x <= d[0] else {"SPX": 1.0, "KS1": 0.0}, 0, 1, d[1], d[8])
    assert r["transfers"]["amount"] == pytest.approx(CAP * (1 - R.KR_SELL_TAX))


# ⑧ 2000년 전: 환율 1·환전 비용 0 / 환율이 있으면 원화로
def test_pre2000_fx_one_no_fx_cost():
    d = pd.bdate_range("2021-03-01", periods=6)
    rets = frame(d, ["SPX"], {(d[2], "SPX"): 1.0})
    c = H.Costs5()
    gross = CAP / (1 + c.fee + c.slippage)
    net = 2 * gross * (1 - c.fee - c.slippage)
    want = net - max(0.0, net - CAP - 2_500_000) * 0.22
    assert B.bench_window(rets, None, None, d[1], d[5]) == pytest.approx(want)
    fx1 = pd.Series(1.0, index=d)
    assert B.bench_window(rets, fx1, None, d[1], d[5]) < want  # 환전 비용이 붙는 판


def test_fx_scales_value():
    d = pd.bdate_range("2021-03-01", periods=6)
    rets = frame(d, ["SPX"], {})
    fx = pd.Series([1000.0, 1000.0, 1000.0, 1050.0, 1100.0, 1100.0], index=d)
    assert B.bench_window(rets, fx, None, d[1], d[5], costs=ZERO) == pytest.approx(CAP * 1.1)  # 이익 100만 < 공제


# ⑨ 배당세: 15%만 현금에서 빼고 평가액에 배당액을 더하지 않으며 basis에는 더한다
def test_dividend_tax_only_and_basis():
    d = pd.bdate_range("2021-03-01", periods=6)
    rets = frame(d, ["SPX"], {(d[3], "SPX"): 1.0})
    dy = pd.Series(0.0, index=d)
    dy[d[2]] = 0.01  # 배당액 어림 = 평가액 1,000만 × 1% = 10만 → 세금 1.5만
    got = B.bench_window(rets, None, dy, d[1], d[5], costs=ZERO)
    assert got == pytest.approx(20_000_000 - 15_000 - (20_000_000 - 10_100_000 - 2_500_000) * 0.22)  # 18,357,000
    assert got == pytest.approx(18_357_000)
    no_basis = 20_000_000 - 15_000 - (20_000_000 - 10_000_000 - 2_500_000) * 0.22
    assert got > no_basis  # basis에 안 더하면 세금이 더 큼


# ① 늘 SPX만 고르면 모든 구간에서 기준과 연율 차이 0
@pytest.mark.parametrize("rebal", ["M", "Q"])
def test_always_spx_equals_bench(rebal):
    d = pd.bdate_range("2018-12-24", "2022-03-31")
    n = len(d)
    import numpy as np
    rng = np.random.default_rng(7)
    rets = pd.DataFrame({"SPX": rng.normal(0.0005, 0.01, n), "KR1": rng.normal(0.0003, 0.012, n), "E1": rng.normal(0.0004, 0.011, n)}, index=d)
    dy = pd.Series(0.015 / 12 / 21, index=d)
    fx = pd.Series(1100.0 + np.cumsum(rng.normal(0, 3, n)), index=d)
    ys = sorted({x.year for x in d})
    checked = 0
    for y in ys:
        firsts = d[d.year == y]
        if y < 2019 or y > 2019:
            continue
        s = firsts[0]
        e = d[d.year == y + 2][-1]
        r = B.run_window(rets, fx, dy, s, e, lambda x: {"SPX": 1.0, "KR1": 0.0, "E1": -1.0}, 2, 3, rebal, kind_of)
        b = B.bench_window(rets, fx, dy, s, e)
        assert B.annualized(r["liq"]) - B.annualized(b) == pytest.approx(0.0, abs=1e-9)
        assert r["stops"] == [] and r["transfers"]["count"] == 0
        checked += 1
    assert checked == 1


def test_window_needs_previous_day():
    d = pd.bdate_range("2021-03-01", periods=6)
    with pytest.raises(ValueError):
        run(frame(d, ["SPX"], {}), lambda x: {"SPX": 0.0}, 1, 0, d[0], d[5])


# ⑩ rules.py 숫자가 docs/LAB.md 규칙 8 글에 그대로 있다 + 세율은 household.TAX
def test_rules_numbers_in_lab_doc():
    text = (ROOT / "docs" / "LAB.md").read_text(encoding="utf-8")
    sec = text[text.index("8. **새 기준 4개 트랙 공통 틀"):]
    for n in range(1, 18):
        assert f"   {n}. **" in sec, n
    assert f"{R.CAPITAL / 1e4:,.0f}만 원" in sec
    assert f"{R.WINDOW_YEARS}년" in sec
    assert f"−{abs(R.STOP_REL) * 100:.0f}%p" in sec
    assert f"min({R.STOCK_CAP}" in sec
    assert f"연 {R.FEE_GAP * 100:.2f}%p" in sec
    assert R.LAST in sec and "ceil(1.5" in sec and f"{R.KR_SELL_TAX * 100:.2f}%" in sec


def test_repeated_decisions_a_a_b_b_a_last_value_remains_one_trade_per_change():
    """[겹침] 예약(결정 d)과 체결(d+1) 순서: 같은 값 A·A, 다른 값 B·B, 다시 A — 같은 값 되풀이는 매매 없음, 마지막 값이 남는다."""
    d = pd.bdate_range("2021-01-26", "2021-07-30")
    rets = frame(d, ["SPX", "E1", "E2", "E3"], {})
    plan = ["E1", "E1", "E2", "E2", "E1", "E1", "E1"]
    calls = []

    def decide(x):
        want = plan[len(calls)]
        calls.append(x)
        return {"SPX": 0.0, want: 3.0, "E3": 2.0, "E2" if want == "E1" else "E1": 1.0}  # 3위는 완충(2위) 밖
    r = run(rets, decide, 1, 0, d[1], d[-1])
    assert len(calls) == 7 and d[-1] not in calls
    buys = [(t["ticker"], t["date"]) for t in r["trade_log"] if t["side"] == "buy"]
    nxt = lambda x: d[list(d).index(x) + 1]  # noqa: E731
    assert buys == [("E1", d[1]), ("E2", nxt(calls[2])), ("E1", nxt(calls[4]))]
    assert r["stops"] == [] and r["transfers"]["count"] == 0


def test_rules_match_household_tax():
    assert R.TAX is H.TAX and R.TAX["foreign"] == 0.22 and R.TAX["isa"] == 0.099
    assert (R.CAPITAL, R.WINDOW_YEARS, R.STOP_REL, R.STOCK_CAP, R.FEE_GAP, R.LAST) == (10_000_000.0, 3, -0.10, 0.5, 0.0020, "2025-06-30")
    assert R.SPX_SOURCE["confirm_etf"] == "SPY"
