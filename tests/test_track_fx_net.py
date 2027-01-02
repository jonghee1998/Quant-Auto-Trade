"""장부의 usd_swap(run_window): 미국 자산끼리 갈아탈 때 환전비를 두 번 떼지 않는다. 합성 값만 — 가짜 종목·고정 환율·평평한 시세,
환전비 0.1%만 켜서 숫자를 손으로 센다. 인터넷 없음."""
import pandas as pd
import pytest

from quant.lab.household import Costs5
from quant.lab.track.book import run_window

FX = Costs5(0.0, 0.0, 0.001)
D = pd.Timestamp
IDX = pd.bdate_range("2009-12-01", "2013-02-28").drop(D("2010-01-01"))
S, E = D("2010-01-04"), D("2012-12-31")
KIND = {"A": "us_etf", "B": "us_etf", "KE": "kr_etf"}


def frame(jumps=None):
    df = pd.DataFrame(0.0, index=IDX, columns=["SPX", "A", "B", "KE"])
    for (d, c), v in (jumps or {}).items():
        df.at[D(d), c] = v
    return df


def fx(changes=None):
    s = pd.Series(1000.0, index=IDX)
    for d, v in (changes or {}).items():
        s[s.index >= D(d)] = v
    return s


def go(decide, *, jumps=None, rate=None, n=1, div=None, **kw):
    return run_window(frame(jumps), rate if rate is not None else fx(), div, S, E, decide, n, 0, "M", KIND.get,
                      costs=FX, fee_gap=0.0, kr_buy_lag=1, **kw)


def buys(res, ticker, day):
    return [t["krw"] for t in res["trades"] if t["side"] == "buy" and t["ticker"] == ticker and t["date"] == D(day)]


def test_us_to_us_swap_pays_fx_only_at_start_and_end():        # 카드: A 전량 → B 전량, 9,960,080 → 9,980,020
    dec = lambda d: {"SPX": 0.0, "B" if d >= D("2010-04-30") else "A": 1.0}
    on, off = go(dec, usd_swap=True), go(dec)
    assert off["liq"] == pytest.approx(9_960_080, abs=1)
    assert on["liq"] == pytest.approx(9_980_020, abs=1)


def test_switch_off_is_unchanged():                            # 카드: 스위치를 끈 판은 한 원도 안 바뀐다
    dec = lambda d: {"SPX": 0.0, "B" if d >= D("2010-04-30") else "A": 1.0}
    assert go(dec, usd_swap=False)["liq"] == go(dec)["liq"]


def test_us_and_kr_swap_fx_only_on_kr_sold():                  # 카드: A·L 반씩, A→B, L→SPX: 9,970,050 → 9,980,020
    dec = lambda d: ({"SPX": 0.0, "A": 1.0, "KE": 0.9} if d < D("2010-04-30") else {"SPX": 0.5, "B": 1.0, "KE": 0.0})
    assert go(dec, n=2)["liq"] == pytest.approx(9_970_050, abs=1)
    assert go(dec, n=2, usd_swap=True)["liq"] == pytest.approx(9_980_020, abs=1)


def test_stop_to_spx_then_us_pays_fx_only_at_start_and_end():  # 카드: 손절로 SPX에 들어갔다 B를 사도 환전은 처음·끝 두 번뿐
    jumps = {("2010-02-10", "A"): -0.11}
    dec = lambda d: {"SPX": 0.0, "B" if d >= D("2010-05-31") else "A": 1.0}
    assert go(dec, jumps=jumps, usd_swap=True)["liq"] == pytest.approx(8_882_218, abs=1)
    assert go(dec, jumps=jumps)["liq"] == pytest.approx(8_829_084, abs=1)


def test_never_bought_wait_pays_fx_once_at_liquidation():      # 카드: 살 날 전에 구간이 끝나면 청산 때 한 번 환전
    mask = pd.DataFrame(True, index=IDX, columns=["KE"])
    mask.loc[D("2010-05-04"):, "KE"] = False
    dec = lambda d: {"SPX": 0.0, ("A" if d < D("2010-04-30") else "KE"): 1.0}
    res = go(dec, usd_swap=True, tradable=mask)
    wait = 10_000_000 / 1.001
    assert res["costs_by_kind"].get("kr_etf", 0.0) == pytest.approx(wait * 0.001, abs=0.01)
    assert res["liq"] == pytest.approx(wait * 0.999, abs=0.01)


def test_same_day_us_dividend_does_not_move_kr_buy():          # 카드: A→L 날 B 배당 1% — 그날 밤 환율이 L 매수액을 흔들지 않는다(4,990,010)
    div = pd.DataFrame(0.0, index=IDX, columns=["SPX", "A", "B"])
    div.at[D("2010-04-02"), "B"] = 0.01
    dec = lambda d: {"SPX": 0.0, "A": 1.0, "B": 1.0} if d < D("2010-03-31") else {"SPX": 0.0, "KE": 2.0, "B": 1.0}

    def kbuy(night, **kw):
        res = go(dec, n=2, div=div, rate=fx({"2010-04-02": night}), **kw)
        return buys(res, "KE", "2010-04-02")[0]
    assert kbuy(1000.0, usd_swap=True, late_div=True) == pytest.approx(4_990_010, abs=1)
    assert kbuy(1100.0, usd_swap=True, late_div=True) == pytest.approx(4_990_010, abs=1)
    assert kbuy(1000.0, usd_swap=True) != pytest.approx(kbuy(1100.0, usd_swap=True), abs=1)     # late_div를 안 켜면 흔들린다


def test_year_end_tax_on_wait_still_pays_fx_on_whole_proceeds():  # 카드: 판 돈 전체의 환전비를 한 번, 대기금이 세금으로 줄어도
    mask = pd.DataFrame(True, index=IDX, columns=["KE"])
    mask.loc[D("2010-12-01"):D("2011-01-03"), "KE"] = False
    dec = lambda d: {"SPX": 0.0, ("A" if d < D("2010-11-30") else "KE"): 1.0}
    res = go(dec, jumps={("2010-06-01", "A"): 0.5}, usd_swap=True, tradable=mask)
    sold = [t["krw"] for t in res["trades"] if t["side"] == "sell" and t["ticker"] == "A"][0]
    tax = res["taxes_by_class"]["foreign"]
    bought = [t["krw"] for t in res["trades"] if t["side"] == "buy" and t["ticker"] == "KE"][0]
    assert tax > 0
    assert bought == pytest.approx(sold - sold * 0.001 - tax, abs=1.0)
