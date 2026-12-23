"""통합 판 장부(Step 2): 미국→한국 매수 하루 늦춤·못 사고파는 날 미루기·주식 손절 끄기·종류별 세금·비용·통합 구간표.
합성 값만 — 가짜 종목·고정 수익, 인터넷 없음."""
import pandas as pd
import pytest

from quant.lab.household import TAX, Costs5
from quant.lab.track import rules as R
from quant.lab.track import windows3 as W3
from quant.lab.track.book import run_window, window_bounds

ZERO = Costs5(0.0, 0.0, 0.0)
IDX = pd.bdate_range("2009-12-01", "2013-02-28").drop(pd.Timestamp("2010-01-01"))
FX = pd.Series(1.0, index=IDX)
D = pd.Timestamp
S10, E10 = D("2010-01-04"), D("2012-12-31")
KIND = {"E1": "us_etf", "KE": "kr_etf", "KS": "kr_stock", "KF": "kr_foreign_etf", "U1": "us_stock", "KS2": "kr_stock", "E2": "us_etf", "KE2": "kr_etf"}


def frame(cols, jumps=None):
    df = pd.DataFrame(0.0, index=IDX, columns=["SPX", *cols])
    for (d, c), v in (jumps or {}).items():
        df.at[D(d), c] = v
    return df


def run(rets, decide, n_e, n_s, **kw):
    kw.setdefault("costs", ZERO)
    kw.setdefault("fee_gap", 0.0)
    return run_window(rets, FX, kw.pop("dy", None), S10, E10, decide, n_e, n_s, kw.pop("rebal", "M"), KIND.get, **kw)


def flip(a, b, day):
    """day(결정일) 전에는 a가 높고, 그날부터는 b가 높다."""
    def decide(d, held=()):
        hi = (d >= D(day))
        return {"SPX": 0.0, a: -1.0 if hi else 1.0, b: 1.0 if hi else -1.0}
    return decide


def dates(res, side, t):
    return [x["date"] for x in res["trades"] if x["side"] == side and x["ticker"] == t]


# ① 미국 매도 → 한국 매수는 한국 d+2 종가
def test_us_to_kr_buy_waits_one_more_day():
    rets = frame(["E1", "KE"])
    dec = flip("E1", "KE", "2010-03-31")                     # 결정일 2010-03-31(수)
    base = run(rets, dec, 1, 0)
    assert dates(base, "sell", "E1") == [D("2010-04-01")] and dates(base, "buy", "KE") == [D("2010-04-01")]   # 기본: 같은 날
    lag = run(rets, dec, 1, 0, kr_buy_lag=1)
    assert dates(lag, "sell", "E1") == [D("2010-04-01")]     # 팔기는 d+1
    assert dates(lag, "buy", "KE") == [D("2010-04-02")]      # 한국 사기는 d+2


def test_kr_to_us_not_delayed_and_closed_sell_deferred():
    rets = frame(["E1", "KE"])
    dec = flip("KE", "E1", "2010-03-31")
    lag = run(rets, dec, 1, 0, kr_buy_lag=1)
    assert dates(lag, "sell", "KE") == [D("2010-04-01")] and dates(lag, "buy", "E1") == [D("2010-04-01")]
    ok = pd.DataFrame(True, index=IDX, columns=rets.columns)
    ok.loc[D("2010-04-01"), "KE"] = False                    # 한국 휴장: 팔 수 없다
    cl = run(rets, dec, 1, 0, kr_buy_lag=1, tradable=ok)
    assert dates(cl, "sell", "KE") == [D("2010-04-02")]      # 다음 가능한 날
    assert dates(cl, "buy", "E1") == [D("2010-04-02")]       # 판 돈으로 사는 것도 같은 날


# ② 휴장·거래정지 날은 다음 가능한 날로
def test_closed_day_defers_kr_buy_to_next_open_day():
    rets = frame(["E1", "KE"])
    dec = flip("E1", "KE", "2010-03-31")
    ok = pd.DataFrame(True, index=IDX, columns=rets.columns)
    ok.loc[D("2010-04-02"):D("2010-04-05"), "KE"] = False    # d+2와 그 다음 날도 정지
    res = run(rets, dec, 1, 0, kr_buy_lag=1, tradable=ok)
    assert dates(res, "buy", "KE") == [D("2010-04-06")]
    res0 = run(rets, dec, 1, 0, tradable=ok)                 # 늦춤 없이 d+1이 열린 날이면 그날
    assert dates(res0, "buy", "KE") == [D("2010-04-01")]


# ③ 한국 주식 매도: 거래세 0.20%, 차익 세금 0
def test_kr_stock_sell_tax_only_transaction_tax():
    rets = frame(["KS"], {("2010-02-10", "KS"): 1.0})        # +100%
    def dec(d, held=()):
        return {"SPX": 0.0, "KS": 1.0 if d < D("2010-06-30") else -1.0}
    res = run(rets, dec, 0, 1)
    assert res["taxes_by_class"]["kr_free"] == pytest.approx(2e7 * R.KR_SELL_TAX)
    assert res["taxes_by_class"].get("foreign", 0.0) == pytest.approx(0.0)
    assert res["taxes_by_kind"]["kr_stock"] == pytest.approx(40_000)
    assert res["liq"] == pytest.approx(2e7 - 40_000)         # 차익 22%는 없다


# ④ 한국 ETF 분배금 15.4%
def test_kr_etf_distribution_tax_154():
    rets = frame(["KE"])
    dy = pd.DataFrame(0.0, index=IDX, columns=["KE"])
    dy.at[D("2010-06-15"), "KE"] = 0.02
    res = run(rets, lambda d, held=(): {"SPX": 0.0, "KE": 1.0}, 1, 0, dy=dy)
    assert res["taxes_by_kind"]["kr_etf"] == pytest.approx(1e7 * 0.02 * 0.154)
    assert res["taxes_by_class"]["kr_free"] == pytest.approx(30_800)


# ⑤ 주식 손절 끔은 ETF 손절에 영향 없음
def test_stock_stop_off_keeps_etf_stop():
    rets = frame(["E1", "KS"], {("2010-02-10", "E1"): -0.2, ("2010-02-10", "KS"): -0.2})
    dec = lambda d, held=(): {"SPX": 0.0, "E1": 1.0, "KS": 1.0}
    on = run(rets, dec, 1, 1)
    off = run(rets, dec, 1, 1, stock_stop=False)
    assert {s["sleeve"] for s in on["stops"]} == {"etf", "stock"}
    assert {s["sleeve"] for s in off["stops"]} == {"etf"}
    assert dates(off, "sell", "E1") == dates(on, "sell", "E1") != []      # ETF는 똑같이 손절
    assert dates(off, "sell", "KS") == [] and dates(on, "sell", "KS") != []   # 주식은 안 팜


# ⑥ 통합 구간: 시작 해 2003~2022, 끝 ≤ 2025-06-30
def test_mix_windows_start_2003_to_2022_end_before_last():
    assert W3.start_years("oos_mix", 1990) == list(range(2003, 2023))
    assert W3.start_years("oos_mix", 2005) == list(range(2005, 2023))
    assert R.MIX_FIRST_YEAR == 2003
    idx = pd.bdate_range("2002-12-01", "2026-03-31")
    idx = idx[~((idx.month == 1) & (idx.day == 1))]
    bounds = window_bounds(idx, range(2003, 2026))               # 2023~2025 시작은 끝이 봉인 뒤라 빠진다
    assert [a.year for a, _ in bounds] == list(range(2003, 2023))
    assert all(z <= R.LAST for _, z in bounds)


# ⑦ 기본 인자에서 기존 장부 결과 불변
def test_default_args_keep_old_book_results():
    rets = frame(["E1", "KF", "KS", "U1"], {("2010-02-10", "KS"): -0.15, ("2010-05-03", "KF"): 0.05})
    def dec(d, held=()):
        hi = d >= D("2010-03-31")
        return {"SPX": 0.0, "E1": -1.0 if hi else 1.0, "KF": 1.0 if hi else -1.0, "KS": 1.0, "U1": 0.5}
    old = run(rets, dec, 1, 1)
    ok = pd.DataFrame(True, index=IDX, columns=rets.columns)
    new = run(rets, dec, 1, 1, kr_buy_lag=0, tradable=ok, stock_stop=True)
    assert new["liq"] == old["liq"] and new["trades"] == old["trades"] and new["stops"] == old["stops"]
    assert new["taxes_by_class"] == old["taxes_by_class"] and new["swaps"] == old["swaps"]
    lag = run(rets, dec, 1, 1, kr_buy_lag=1)                   # 국내 상장 해외 ETF는 한국 주식형이 아니라 늦춤 대상이 아니다
    assert dates(lag, "buy", "KF") == dates(old, "buy", "KF")


def mask(buy=(), sell=()):
    """사기·팔기 거래 가능 표. buy·sell = [(자산, 첫 날, 끝 날)] — 그 날들은 못 한다."""
    cols = ["SPX", *KIND]
    m = {k: pd.DataFrame(True, index=IDX, columns=cols) for k in ("buy", "sell")}
    for side, items in (("buy", buy), ("sell", sell)):
        for c, a, b in items:
            m[side].loc[D(a):D(b), c] = False
    return m


def spent(res, side, t):
    return [x["krw"] for x in res["trades"] if x["side"] == side and x["ticker"] == t]


def crash_scenario(ke_after, buy=()):
    """E1 보유 → 3/30 손절 표시(−20%) → 3/31(교체일)에 팔고 KE(대체)를 사려고 대기. 3/31 새 점수의 KE는 ke_after(d)."""
    rets = frame(["E1", "KE"], {("2010-03-30", "E1"): -0.2})
    def dec(d, held=()):
        early = d < D("2010-03-31")
        return {"SPX": 0.0, "E1": 1.0 if early else -1.0, "KE": 0.5 if early else ke_after(d)}
    return run(rets, dec, 1, 0, kr_buy_lag=1, tradable=mask(buy=buy))


# 검수 1: 교체일에 매수 대기 중 — 새 결정이 대기 목표를 대신한다
def test_rebalance_day_replaces_dropped_wait_target():
    res = crash_scenario(lambda d: -1.0)                      # 새 점수에서 KE < SPX
    assert dates(res, "buy", "KE") == []
    assert dates(res, "buy", "SPX") == [D("2010-04-01")]


def test_rebalance_day_keeps_wait_target_when_still_chosen():
    res = crash_scenario(lambda d: 0.5)                       # 유지
    assert dates(res, "buy", "KE") == [D("2010-04-01")]
    assert dates(res, "buy", "SPX") == []


# 검수 2: 대기 목표가 계속 거래 불가여도 다음 교체일에 풀린다
def test_long_halt_wait_released_at_next_rebalance():
    res = crash_scenario(lambda d: 0.5 if d < D("2010-04-30") else -1.0, buy=[("KE", "2010-04-01", "2013-02-28")])
    assert dates(res, "buy", "KE") == []
    assert dates(res, "buy", "SPX") == [D("2010-05-03")]      # 4/30 교체일 결정 → 다음 거래일 방어 SPX


# 검수 3: 구간 첫날 못 사는 자산
def test_first_day_halt_defers_initial_buy():
    rets = frame(["KE"])
    res = run(rets, lambda d, held=(): {"SPX": 0.0, "KE": 1.0}, 1, 0, tradable=mask(buy=[("KE", "2010-01-04", "2010-01-06")]))
    assert dates(res, "buy", "KE") == [D("2010-01-07")]
    assert spent(res, "buy", "KE")[0] == pytest.approx(1e7)


# 검수 4: 매수 대기 현금이 연말 세금과 겹침 — 대기 돈도 비례로만 줄인다
def test_year_end_tax_shares_wait_cash_proportionally():
    rets = frame(["E1", "E2", "U1", "KS"], {("2010-02-10", "E1"): 1.0, ("2010-12-30", "U1"): -0.2})
    def dec(d, held=()):
        flipped = d >= D("2010-03-31")
        return {"SPX": 0.0, "E1": -1.0 if flipped else 1.0, "E2": 1.0 if flipped else -1.0, "U1": 1.0, "KS": 0.9}
    res = run(rets, dec, 1, 1, rebal="Q", kr_buy_lag=1)
    buys = [x for x in res["trades"] if x["side"] == "buy" and x["ticker"] == "KS"]
    assert [x["date"] for x in buys] == [D("2011-01-03")]
    w0 = 5e6 * 0.8                                            # U1 5백만 원 −20% 뒤 판 돈
    tax = ((5e6 - 1e6) - TAX["deduction"]) * TAX["foreign"]       # E1 이익 5백만 − U1 손실 1백만, 공제 뒤 22%
    assert buys[0]["krw"] == pytest.approx(w0 * (1 - tax / (w0 + 1e7)), rel=1e-6)   # 대기 돈이 보유분(E2 1천만)과 비례로 줄었다


# 검수 5: 상한가·하한가 — 사기와 팔기를 따로
def test_limit_up_day_sells_but_buys_next_day():
    up = mask(buy=[("KE", "2010-04-01", "2010-04-01")])      # 상한가: 못 사고 팔 수 있다
    out = run(frame(["E1", "KE"]), flip("KE", "E1", "2010-03-31"), 1, 0, tradable=up)
    assert dates(out, "sell", "KE") == [D("2010-04-01")]      # 팔기는 그날
    into = run(frame(["E1", "KE"]), flip("E1", "KE", "2010-03-31"), 1, 0, tradable=up)
    assert dates(into, "buy", "KE") == [D("2010-04-02")]      # 사기는 다음 날


def test_limit_down_day_buys_but_sells_next_day():
    down = mask(sell=[("KE", "2010-04-01", "2010-04-01")])   # 하한가: 못 팔고 살 수 있다
    out = run(frame(["E1", "KE"]), flip("KE", "E1", "2010-03-31"), 1, 0, tradable=down)
    assert dates(out, "sell", "KE") == [D("2010-04-02")]
    into = run(frame(["E1", "KE"]), flip("E1", "KE", "2010-03-31"), 1, 0, tradable=down)
    assert dates(into, "buy", "KE") == [D("2010-04-01")]


# 검수 6: 장치 줄여 보기 — 하나씩 빼면 실패해야 하는 테스트
def test_buy_halt_on_day_after_decision_defers_even_without_lag():
    res = run(frame(["E1", "KE"]), flip("E1", "KE", "2010-03-31"), 1, 0, tradable=mask(buy=[("KE", "2010-04-01", "2010-04-02")]))
    assert dates(res, "buy", "KE") == [D("2010-04-05")]


def test_kr_to_kr_switch_not_delayed_with_lag():
    res = run(frame(["KF", "KE"]), flip("KF", "KE", "2010-03-31"), 1, 0, kr_buy_lag=1)
    assert dates(res, "sell", "KF") == [D("2010-04-01")] and dates(res, "buy", "KE") == [D("2010-04-01")]


def test_two_waiting_slots_buy_own_share_only():
    rets = frame(["E1", "E2", "KE", "KE2"])
    def dec(d, held=()):
        f = d >= D("2010-03-31")
        return {"SPX": 0.0, "E1": -1.0 if f else 1.0, "E2": -1.0 if f else 0.9, "KE": 1.0 if f else -1.0, "KE2": 0.9 if f else -1.0}
    res = run(rets, dec, 2, 0, kr_buy_lag=1)
    assert spent(res, "buy", "KE") == [pytest.approx(5e6)] and spent(res, "buy", "KE2") == [pytest.approx(5e6)]


def test_pending_sell_cancelled_at_rebalance_when_decision_keeps():
    def dec(d, held=()):
        flip_out = D("2010-03-31") <= d < D("2010-04-30")
        return {"SPX": 0.0, "KE": -1.0 if flip_out else 1.0, "E1": 1.0 if flip_out else -1.0}
    res = run(frame(["E1", "KE"]), dec, 1, 0, tradable=mask(sell=[("KE", "2010-04-01", "2010-04-30")]))
    assert dates(res, "sell", "KE") == []                     # 4/30 새 결정이 '유지'이면 정지가 풀려도 팔지 않는다


def test_halted_stop_target_recorded_once():
    rets = frame(["E1", "KS"], {("2010-02-10", "KS"): -0.2})
    res = run(rets, lambda d, held=(): {"SPX": 0.0, "E1": 1.0, "KS": 1.0}, 1, 1,
              tradable=mask(sell=[("KS", "2010-02-11", "2010-02-16")]))
    assert len(res["stops"]) == 1
    assert dates(res, "sell", "KS") == [D("2010-02-17")]


def test_waiting_target_not_picked_again_as_stop_replacement():
    rets = frame(["E1", "E2", "KE"], {("2010-04-06", "E2"): -0.2})
    def dec(d, held=()):
        f = d >= D("2010-03-31")
        return {"SPX": 0.0, "E1": -1.0 if f else 1.0, "E2": 0.5, "KE": 1.0 if f else -1.0}
    res = run(rets, dec, 2, 0, kr_buy_lag=1, tradable=mask(buy=[("KE", "2010-04-01", "2010-04-20")]))
    assert D("2010-04-07") in dates(res, "buy", "SPX")        # 다른 칸이 KE를 기다리는 중이라 E2 손절 대체는 SPX


def test_costs_exact_for_kr_and_foreign_assets():
    c = Costs5(0.0005, 0.0003, 0.001)
    rets = frame(["E1", "KE"])
    fkr = 0.0008
    kr = run(rets, lambda d, held=(): {"SPX": 0.0, "KE": 1.0}, 1, 0, costs=c)
    q = 1e7 / (1 + fkr)
    assert kr["costs_by_kind"]["kr_etf"] == pytest.approx(1e7 - q + q * fkr)          # 매수 + 청산(환전 없음)
    ff = fkr + 0.001
    us = run(rets, lambda d, held=(): {"SPX": 0.0, "E1": 1.0}, 1, 0, costs=c)
    q = 1e7 / (1 + ff)
    sell_fac = (1 - fkr) * (1 - 0.001)
    assert us["costs_by_kind"]["us_etf"] == pytest.approx(1e7 - q + q * (1 - sell_fac))
    # 중간 매도: E1(해외)을 팔아 KE를 산다 — 매도 비용(환전 포함)이 us_etf에, 산 비용·청산 비용이 kr_etf에
    mid = run(rets, flip("E1", "KE", "2010-03-31"), 1, 0, costs=c)
    q1 = 1e7 / (1 + ff)
    got = q1 * sell_fac
    q2 = got / (1 + fkr)
    assert mid["costs_by_kind"]["us_etf"] == pytest.approx(1e7 - q1 + q1 * (1 - sell_fac))
    assert mid["costs_by_kind"]["kr_etf"] == pytest.approx(got - q2 + q2 * fkr)
    # 세금: 해외 직접 이익은 청산 때 22%(250만 원 공제)
    gain_run = run(frame(["E1"], {("2010-02-10", "E1"): 1.0}), lambda d, held=(): {"SPX": 0.0, "E1": 1.0}, 1, 0, costs=c)
    q = 1e7 / (1 + ff)
    net = q * 2 * sell_fac
    exp = (net - 1e7 - TAX["deduction"]) * TAX["foreign"]
    assert gain_run["taxes_by_kind"]["foreign"] == pytest.approx(exp)
    assert gain_run["taxes_by_class"]["foreign"] == pytest.approx(exp)
    quiet = run(rets, lambda d, held=(): {"SPX": 0.0, "KE": -1.0}, 1, 0)       # 한국 ETF를 한 번도 안 든 구간
    assert quiet["taxes_by_kind"].get("kr_etf", 0.0) == 0.0


# ---- 수정 1/2회차: delay>0과 매수 대기 겹침 · 정지 중 손절 1건 ----
def bday(day, k):
    """IDX에서 day보다 k거래일 뒤 날짜."""
    return IDX[IDX.get_loc(D(day)) + k]


def test_delay_wait_target_change_first_day_halt():
    res = run(frame(["KE", "E1"]), flip("KE", "E1", "2010-01-29"), 1, 0, delay=5, tradable=mask(buy=[("KE", "2010-01-04", "2010-02-15")]))
    assert dates(res, "buy", "E1") == [bday("2010-01-29", 6)] == [D("2010-02-08")]


def test_delay_wait_target_change_lag_wait():
    rets = frame(["E1", "KE", "KE2"], {("2010-03-23", "E1"): -0.2})
    def dec(d, held=()):
        late = d >= D("2010-03-31")
        return {"SPX": 0.0, "E1": -1.0 if late else 1.0, "KE": -1.0 if late else 0.5, "KE2": 1.0 if late else 0.1}
    res = run(rets, dec, 1, 0, delay=5, kr_buy_lag=1, tradable=mask())
    assert dates(res, "sell", "E1") == [D("2010-03-31")]
    assert dates(res, "buy", "KE") == [] and dates(res, "buy", "KE2") == [bday("2010-03-31", 6)] == [D("2010-04-08")]


def test_delay_wait_target_change_buy_halt():
    res = run(frame(["KE", "E2"]), flip("KE", "E2", "2010-04-30"), 1, 0, delay=5, tradable=mask(buy=[("KE", "2010-01-04", "2010-05-20")]))
    assert dates(res, "buy", "KE") == [] and dates(res, "buy", "E2") == [bday("2010-04-30", 6)] == [D("2010-05-10")]


def test_delay_wait_target_change_stock_sleeve():
    res = run(frame(["KS", "KS2"]), flip("KS", "KS2", "2010-04-30"), 0, 1, delay=5, tradable=mask(buy=[("KS", "2010-01-04", "2010-05-20")]))
    assert dates(res, "buy", "KS") == [] and dates(res, "buy", "KS2") == [D("2010-05-10")]


def test_long_sell_halt_stop_recorded_once_monthly():
    rets = frame(["E1", "KS"], {("2010-02-10", "KS"): -0.2})
    res = run(rets, lambda d, held=(): {"SPX": 0.0, "E1": 1.0, "KS": 1.0}, 1, 1, tradable=mask(sell=[("KS", "2010-02-11", "2010-08-16")]))
    assert len(res["stops"]) == 1
    assert dates(res, "sell", "KS") == [D("2010-08-17")] and res["stops"][0]["sold"] == D("2010-08-17")
    again = frame(["E1", "KS"], {("2010-02-10", "KS"): -0.2, ("2010-11-01", "KS"): -0.2})        # 팔린 뒤 다시 든 같은 자산의 새 손절은 새 기록
    def dec(d, held=()):
        return {"SPX": 0.0, "E1": 1.0, "KS": 1.0 if d >= D("2010-09-30") else -1.0}
    assert len(run(again, dec, 1, 1, tradable=mask(sell=[("KS", "2010-02-11", "2010-02-16")]))["stops"]) >= 1


def test_long_sell_halt_stop_recorded_once_etf_monthly_quarterly():
    rets = frame(["E1", "KE"], {("2010-02-10", "KE"): -0.2})
    tr = mask(sell=[("KE", "2010-02-11", "2011-02-16")])
    for rebal in ("M", "Q"):
        res = run(rets, lambda d, held=(): {"SPX": 0.0, "E1": 0.5, "KE": 1.0}, 1, 0, rebal=rebal, tradable=tr)
        assert len(res["stops"]) == 1, rebal
        assert res["stops"][0]["sold"] == D("2011-02-17") == dates(res, "sell", "KE")[0]


def test_stop_first_flagged_on_rebalance_day_halted_over_next_rebalance():
    rets = frame(["E1", "KE"], {("2010-02-26", "KE"): -0.2})
    res = run(rets, lambda d, held=(): {"SPX": 0.0, "E1": 0.5, "KE": 1.0}, 1, 0, tradable=mask(sell=[("KE", "2010-03-01", "2010-04-05")]))
    assert len(res["stops"]) == 1 and res["stops"][0]["sold"] == D("2010-04-06")


def test_delay_only_stops_unchanged_without_tradable():
    rets = frame(["E1", "KE"], {("2010-03-25", "E1"): -0.2})        # tradable 없음: 옛 동작(교체일이 옛 대기를 취소하고 다시 기록) 그대로
    res = run(rets, lambda d, held=(): {"SPX": 0.0, "E1": 1.0, "KE": 0.5}, 1, 0, delay=5)
    assert len(res["stops"]) == 2
