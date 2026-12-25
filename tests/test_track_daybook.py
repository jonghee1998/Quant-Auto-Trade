"""추세선 돌파 매일 장부(Fable 설계 #808 Step 1, 확정판 #816): 체결 순서·칸·변형·한국 처리·무작위 맞수·고루 들기. 합성 시세·가짜 종목만, 인터넷·DB 없음."""
import ast
import dataclasses
import inspect
from collections import Counter

import numpy as np
import pandas as pd
import pytest
from bohelp import (KR_END, KR_IDX, KR_START, KR_US_IDX, US_END, US_IDX, US_START, ZERO, Bars, D, kr_raw, post_bars, up, us_raw, walk)

from quant.dl import members as M
from quant.lab.household import Costs5
from quant.lab.track import bodata as BD
from quant.lab.track import book as B
from quant.lab.track import breakout as BO
from quant.lab.track import daybook as DB
from quant.lab.track import rules as R

S = US_IDX.get_loc(US_START) + 60                      # 2003-03-31(달 마지막 거래일)
K = KR_IDX.get_loc(D("2011-03-15"))
E = US_IDX.get_loc(US_END)
FX_ONLY = Costs5(0.0, 0.0, 0.001)


def planted(s=S, idx=US_IDX, **kw):
    return Bars(idx).plant(s, **kw)


def us_pack(bars, **kw):
    return BD.build_us(us_raw(bars, **kw))


def go(pack, plate="P", costs=ZERO, start=US_START, end=US_END, **kw):
    k = BO.PLATES[plate]
    return DB.run_days(pack, BO.table(pack.arrays(), n=k.n, mult=k.mult), start, end, k, costs=costs, **kw)


def kr_pack(bars, **kw):
    return BD.build_kr(kr_raw(bars, **kw))


def kgo(pack, plate="P", costs=ZERO, **kw):
    return go(pack, plate, costs, KR_START, KR_END, **kw)


def book(tr):
    """기록(trace)의 체결만 사전으로."""
    return [{"date": x.date, "stage": x.stage, "ticker": x.asset, "side": x.value[0], "price": x.value[1], "qty": x.value[2], "krw": x.value[3]} for x in tr if x.kind == "체결"]


def of(res, asset, side=None, why=None):
    return [f for f in res["fills"] if f["asset"] == asset and side in (None, f["side"]) and why in (None, f["why"])]


# ---------------------------------------------------------------- 기준과의 관계

def test_no_signal_equals_bench():
    """신호가 없으면 S&P 보유와 같다. 미국 장부의 배당세는 전 거래일 환율로 세므로(기준은 그날 환율) 환율이 움직이면 배당이 없을 때만 똑같다."""
    rng = np.random.default_rng(3)
    for idx, raw, start, end, flat, div in ((US_IDX, us_raw, US_START, US_END, True, 0.00007), (US_IDX, us_raw, US_START, US_END, False, 0.0),
                                            (KR_US_IDX, kr_raw, KR_START, KR_END, False, 0.00007)):
        kw = dict(spy_ret=pd.Series(rng.normal(0.0004, 0.01, len(idx)), index=idx), fx=pd.Series(1000 * np.cumprod(1 + rng.normal(0, 0.0 if flat else 0.004, len(idx))), index=idx),
                  div=pd.Series(div, index=idx))
        bars = {"900100": Bars(US_IDX if raw is us_raw else KR_IDX)}
        pack = BD.build(raw(bars, **kw))
        res = go(pack, "S", None, start, end)
        assert res["trades"] == [] and res["signals"] == 0 and res["stock_weight"] == 0.0
        assert res["liq"] == pytest.approx(B.bench_window(pack.rets[["SPX"]], pack.fx, pack.div, start, end), rel=1e-12)


# ---------------------------------------------------------------- 미국: 손계산

def hand_pack(**kw):
    """S+1 시가 100 매수(SPX 시가 1.02) → S+2 목표 110 절반(SPX 종가 1.155) → S+5 매수가 100 손절(SPX 종가 1.1088)."""
    b = planted().flat(S + 3, 108.0).bar(S + 2, o=100.0, h=110.0, l=97.0, c=108.0).bar(S + 5, l=99.0)
    r, o = pd.Series(0.0, index=US_IDX), pd.Series(1.0, index=US_IDX)
    r.iloc[S + 1], r.iloc[S + 2], r.iloc[S + 5] = 0.10, 0.05, -0.04
    o.iloc[S + 1] = 1.02 / 1.10
    return us_pack({"TEST01": b}, spy_ret=r, ratio=o, **kw)


def test_us_hand_calc_without_costs():
    res = go(hand_pack())
    spx = [(f["date"], f["side"], round(f["price"], 10)) for f in of(res, "SPX")]
    assert spx == [(US_IDX[S - 60], "buy", 1.0), (US_IDX[S + 1], "sell", 1.02), (US_IDX[S + 2], "buy", 1.155), (US_IDX[S + 5], "buy", 1.1088)]
    units = 10_000 - 500_000 / 1020 + 275_000 / 1155 + 250_000 / 1108.8                  # 주식 5주: 절반 110, 절반 100(1달러 1,000원)
    assert res["liq"] == pytest.approx(units * 1108.8, rel=1e-12)
    assert res["nav"].index.equals(US_IDX[(US_IDX >= US_START) & (US_IDX <= US_END)])
    at = res["nav"].index.get_loc(US_IDX[S + 2])
    assert res["nav"].iloc[at] == pytest.approx((10_000 - 500_000 / 1020 + 275_000 / 1155) * 1155 + 2.5 * 108_000)
    held = [5 * 100_000, 2.5 * 108_000, 2.5 * 108_000, 2.5 * 108_000]
    assert res["stock_weight"] == pytest.approx(sum(h / n for h, n in zip(held, res["nav"].iloc[at - 1:at + 3])) / len(res["nav"]))


def test_us_swap_has_no_fx_cost_and_fx_variant_does():
    pack = hand_pack()
    base, fx = go(pack, costs=FX_ONLY), go(pack, costs=FX_ONLY, variant=DB.Variant(fx_swap=True))
    first, = of(base, "SPX", why="첫날")
    assert first["krw"] == pytest.approx(first["qty"] * 1000 * 1.001)                    # 구간 첫날 매수는 환전 비용을 낸다
    swaps = lambda r: [f for f in r["fills"] if f["why"] not in ("첫날", "구간 끝")]  # noqa: E731
    assert len(swaps(base)) == 6
    for f in swaps(base):
        assert f["krw"] == pytest.approx(f["qty"] * f["price"] * 1000, rel=1e-12), f["why"]
    for f in swaps(fx):
        assert f["krw"] == pytest.approx(f["qty"] * f["price"] * 1000 * (1.001 if f["side"] == "buy" else 0.999), rel=1e-12), f["why"]
    assert base["costs_by_kind"].get("us_stock", 0.0) == pytest.approx(0.0, abs=1e-6) and fx["costs_by_kind"]["us_stock"] > 900
    assert fx["liq"] < base["liq"]


def test_us_spx_sale_equals_order_and_buy_within_proceeds():
    for div, cheaper in ((0.0, False), (0.0004, True)):
        res = go(hand_pack(div=div), costs=Costs5())
        sale, = of(res, "SPX", why="주식 살 돈")
        buy, = of(res, "US_TEST01", "buy")
        assert sale["qty"] * sale["price"] * 1000 == pytest.approx(0.05 * res["nav"].loc[US_IDX[S]])      # 신호일 종가 순자산의 5%
        assert sale["krw"] == pytest.approx(sale["qty"] * sale["price"] * 1000 * (1 - 0.0008))
        assert buy["krw"] <= sale["krw"] * (1 + 1e-12)
        assert (buy["krw"] < sale["krw"] - 100) is cheaper                                                # 밀린 배당세만큼 적게 산다


def test_trade_pnl_with_half_sale_and_window_end():
    b = planted().flat(S + 3, 108.0).bar(S + 2, o=100.0, h=110.0, l=97.0, c=108.0)
    res = go(us_pack({"TEST01": b}), costs=Costs5())
    t, = res["trades"]
    assert t["pnl_r"] == pytest.approx((0.5 * 10 + 0.5 * 8) / 5) and t["why"] == "구간 끝" and t["days"] == E - (S + 1)
    got = 0.05 * res["nav"].loc[US_IDX[S]] * (1 - 0.0008)
    q = got / 1.0008 / 100_000
    sold = q / 2 * 110_000 * (1 - 0.0008) + q / 2 * 108_000 * (1 - 0.0008) * (1 - 0.001)
    assert t["paid"] == pytest.approx(got) and t["pnl"] == pytest.approx(sold - got) and t["win"] is True
    # 연말 세금용 비례 매도도 그 거래의 매도로 센다
    r = pd.Series(0.0, index=US_IDX)
    r.iloc[S - 20] = 49.0
    res = go(us_pack({"TEST01": planted()}, spy_ret=r))
    t, = res["trades"]
    sells = of(res, "US_TEST01", "sell")
    assert [f["why"] for f in sells] == ["연말 세금", "구간 끝"] and sells[0]["date"] == D("2003-12-31")
    assert t["got"] == pytest.approx(sum(f["krw"] for f in sells)) and t["pnl_r"] == pytest.approx(0.0) and t["pnl"] == pytest.approx(0.0, abs=1.0)
    assert t["win"] is bool(t["got"] > t["paid"])


def test_window_first_and_last_day():
    s0 = US_IDX.get_loc(US_START)
    bars = {"TEST01": planted(s0), "TEST02": planted(E - 1), "TEST03": planted(E - 2).bar(E, o=60.0, h=99.0, l=50.0, c=98.0), "TEST04": planted(s0 - 1),
            "TEST05": planted(E)}
    res = go(us_pack(bars))
    assert res["fills"][0]["asset"] == "SPX" and [f for f in res["fills"] if f["date"] == US_START and f["asset"] != "SPX"] == []
    assert {f["asset"]: f["date"] for f in res["fills"] if f["side"] == "buy" and f["asset"] != "SPX"} == {"US_TEST01": US_IDX[s0 + 1], "US_TEST03": US_IDX[E - 1]}
    last = [t for t in res["trades"] if t["asset"] == "US_TEST03"][0]
    assert last["why"] == "구간 끝" and of(res, "US_TEST03", "sell")[0]["price"] == pytest.approx(98.0)                # 끝 날에는 손절하지 않고 종가 청산만
    assert res["skips"] == {"구간 끝": 1} and [f for f in res["fills"] if f["date"] == US_END and f["side"] == "buy"] == []


# ---------------------------------------------------------------- 칸·한도

def test_slots_full_priority_and_no_refill():
    names = [f"TEST{i:02d}" for i in range(1, 13)]
    bars = {t: planted(vol=3.0 + 0.1 * i) for i, t in enumerate(names)}
    bars["TEST12"] = planted(vol=4.1, after=105.0)                                       # 배수 1위인데 시가가 +6% → 건너뜀
    bars["TEST13"], bars["TEST14"] = planted(S + 10), planted(S + 12)
    res = go(us_pack(bars))
    bought = [f["asset"] for f in res["fills"] if f["side"] == "buy" and f["asset"] != "SPX"]
    assert bought == [f"US_TEST{i:02d}" for i in range(11, 2, -1)] + ["US_TEST13"]         # 큰 순 10개에서 건너뛴 자리를 TEST02로 채우지 않음
    assert res["skips"] == {"빈 칸 없음": 3, "시가 갭": 1}                                # 첫날 2개 + 칸 10개가 찬 뒤 1개
    tie = go(us_pack({t: planted() for t in names}))
    assert [f["asset"][3:] for f in tie["fills"] if f["side"] == "buy" and f["asset"] != "SPX"] == sorted(names, key=M.key)[:10]


def test_stock_cap_half_of_nav():
    bars = {f"TEST{i:02d}": planted().flat(S + 2, 150.0) for i in range(1, 8)}
    for i, vol in ((21, 5.0), (22, 4.0), (23, 3.0)):
        bars[f"TEST{i}"] = planted(S + 10, vol=vol)
    res = go(us_pack(bars), "PA")
    nav = 6.5e6 + 3.5e6 * 1.5
    got = {f["asset"]: f["krw"] for f in res["fills"] if f["side"] == "buy" and f["date"] == US_IDX[S + 11]}
    assert got == {"US_TEST21": pytest.approx(0.05 * nav), "US_TEST22": pytest.approx(0.5 * nav - 3.5e6 * 1.5 - 0.05 * nav)}
    assert res["skips"] == {"한도": 1}


# ---------------------------------------------------------------- 판·변형

def test_plates_differ_by_one_rule():
    hot = pd.Series(np.where(np.arange(len(US_IDX)) <= S + 5, 0.001, -0.004), index=US_IDX)
    far = planted(S + 3)
    far.h[S - 190] = 130.0                                                               # 252일 최고 고가 130 → 99 < 110.5
    bars = {"TEST01": post_bars(US_IDX, S), "TEST02": far, "TEST03": planted(S + 100)}    # TEST03의 신호일에는 시장 필터가 닫힘
    pack = us_pack(bars, spy_ret=hot)
    assert pack.gate[S] and not pack.gate[S + 100]
    res = {p: go(pack, p) for p in BO.PLATES}
    buys = {p: [(f["asset"], f["date"], round(f["price"], 6)) for f in r["fills"] if f["side"] == "buy" and f["asset"] != "SPX"] for p, r in res.items()}
    assert buys["P"] == buys["PA"] == buys["PB"] and [b[0][-1] for b in buys["P"]] == ["1", "2", "3"]
    assert [b[0][-1] for b in buys["H"]] == ["1", "3"] and [b[0][-1] for b in buys["S"]] == ["1"]
    sells = {p: [(f["date"], round(f["price"], 6), f["why"]) for f in of(r, "US_TEST01", "sell")] for p, r in res.items()}
    half, line = (US_IDX[S + 11], 110.0, "목표"), (US_IDX[S + 27], 117.0, "추세선")
    assert sells["P"] == [half, line] and sells["PA"] == [line] and sells["PB"] == [half]
    assert sells["H"] == sells["S"] == [line]                                             # 시장 필터가 닫힌 뒤에도 든 종목은 규칙대로 들고 간다
    assert not pack.gate[S + 26]
    q = [f["qty"] for f in of(res["P"], "US_TEST01", "sell")]
    assert q[0] == pytest.approx(q[1])


def test_variants_change_one_thing():
    b = planted().bar(S + 1, o=100.0, h=103.0, l=94.0, c=101.0)
    pack = us_pack({"TEST01": b})
    run = lambda costs=ZERO, plate="P", p=pack, **kw: go(p, plate, costs, variant=DB.Variant(**kw))  # noqa: E731
    cash = run(cash=True)
    assert of(cash, "SPX") == [] and cash["liq"] == pytest.approx(R.CAPITAL * (1 - 0.05 * 0.05))      # 매수 당일 95에 손절, 나머지는 현금
    assert run(costs=FX_ONLY, cash=True)["costs_by_kind"]["us_stock"] > 900                           # 원화 현금 ↔ 미국 주식은 환전 비용
    assert run(costs=Costs5(), cost_mult=2.0)["liq"] == pytest.approx(run(costs=Costs5().scaled(2))["liq"])
    close = run(at_close=True)
    f, = of(close, "US_TEST01", "buy")
    t, = close["trades"]
    assert (f["date"], f["price"]) == (US_IDX[S + 1], pytest.approx(101.0)) and t["R"] == pytest.approx(6.0) and t["why"] == "구간 끝"   # 그날 저가 94는 무시
    under = us_pack({"TEST01": planted().bar(S + 1, o=100.0, h=103.0, l=90.0, c=95.0)})
    assert run(p=under, at_close=True)["skips"] == {"종가가 손절선 이하": 1}
    wide = us_pack({"TEST01": planted(low=88.5).bar(S + 1, o=96.0, l=96.0)})
    amt = lambda r: of(r, "US_TEST01", "buy")[0]["krw"]  # noqa: E731
    assert amt(run(post_size=True)) == pytest.approx(0.10 * R.CAPITAL)                                # 손절폭 4.0% → 24.8%지만 10% 상한
    assert amt(run(p=wide, post_size=True)) == pytest.approx(0.01 / (10.5 / 99) * R.CAPITAL)          # 신호일 종가로 어림한 손절폭 10.6%
    skipped = run(skip=frozenset({(US_IDX[S + 1], "US_TEST01")}))
    assert skipped["trades"] == [] and skipped["skips"] == {"정한 건너뜀": 1} and len(skipped["fills"]) == 1


# ---------------------------------------------------------------- 한국

def kb(s=K, **kw):
    return Bars(KR_IDX).plant(s, **kw)


OTHER = {"900200": Bars(KR_IDX)}                                                          # 달력을 지키는 평평한 종목


def test_kr_presell_then_next_open():
    r = pd.Series(0.0, index=KR_US_IDX)
    r.loc[KR_IDX[K]] = 0.10                                                                # 신호일 밤 미국 +10%
    res = kgo(kr_pack({"900100": kb(), **OTHER}, spy_ret=r), costs=FX_ONLY)
    sale, = of(res, "SPX", "sell")
    buy, = of(res, "KS_900100", "buy")
    assert (sale["date"], sale["price"]) == (KR_IDX[K], pytest.approx(1.10))               # 같은 날짜의 미국 종가
    assert (buy["date"], buy["price"] * 96) == (KR_IDX[K + 1], pytest.approx(100.0))       # 다음 한국 거래일 시가
    before = res["nav"][res["nav"].index < KR_IDX[K]].iloc[-1]
    assert sale["qty"] * sale["price"] * 1000 == pytest.approx(0.05 * before) and sale["krw"] == pytest.approx(0.05 * before * 0.999)
    assert buy["krw"] == pytest.approx(sale["krw"])                                        # 받은 돈 전부로 산다


def test_kr_first_day_signal_keeps_cash_and_last_day_not_bought():
    s0, last = KR_IDX.get_loc(KR_START), KR_IDX.get_loc(D("2013-12-30"))                   # 다음 한국 거래일은 구간 끝 날(12-31) 뒤
    res = kgo(kr_pack({"900100": kb(s0), "900110": kb(last), **OTHER}))
    assert of(res, "SPX", "buy")[0]["krw"] == pytest.approx(0.95 * R.CAPITAL) and of(res, "SPX", "sell") == []
    buy, = of(res, "KS_900100", "buy")
    assert buy["date"] == KR_IDX[s0 + 1] and buy["krw"] == pytest.approx(0.05 * R.CAPITAL)
    assert res["skips"] == {"구간 끝": 1}


def test_kr_us_closed_drops_signal():
    s = KR_IDX.get_loc(D("2011-02-21"))                                                    # 미국 휴장일, 다음 한국 거래일은 2월 22일
    assert KR_IDX[s] not in KR_US_IDX and KR_IDX[s + 1] == D("2011-02-22")
    res = kgo(kr_pack({"900100": kb(s), **OTHER}))
    assert res["trades"] == [] and res["skips"] == {"미국 휴장": 1} and len(res["fills"]) == 1
    fri = KR_IDX.get_loc(D("2011-02-18"))                                                  # 금요일 신호는 그날 밤 팔아 월요일에 산다
    ok = kgo(kr_pack({"900100": kb(fri), **OTHER}))
    assert of(ok, "SPX", "sell")[0]["date"] == KR_IDX[fri] and of(ok, "KS_900100", "buy")[0]["date"] == D("2011-02-21")
    held = kgo(kr_pack({"900100": kb(s), **OTHER}), variant=DB.Variant(cash=True))         # 현금 판은 미국 종가가 필요 없다
    assert len(held["trades"]) == 1


def test_kr_skip_returns_to_spx_with_costs():
    flat = kgo(kr_pack({"900100": Bars(KR_IDX), **OTHER}), costs=Costs5())
    res = kgo(kr_pack({"900100": kb(after=105.0), **OTHER}), costs=Costs5())
    assert res["trades"] == [] and res["skips"] == {"시가 갭": 1}
    _, sale, back = of(res, "SPX")
    assert (sale["date"], back["date"], back["side"]) == (KR_IDX[K], KR_IDX[K + 1], "buy") and back["krw"] == pytest.approx(sale["krw"])
    lost = sale["qty"] - back["qty"]
    assert lost / sale["qty"] == pytest.approx(1 - (1 - 0.0008) * 0.999 / 1.0018, rel=1e-9) and res["liq"] < flat["liq"]


def test_kr_nav_ignores_tonight_us():
    seen = []
    for jump, won in ((0.0, 1000.0), (0.2, 1000.0), (0.0, 1500.0)):
        r, fx = pd.Series(0.0, index=KR_US_IDX), pd.Series(1000.0, index=KR_US_IDX)
        r.loc[KR_IDX[K]] = jump
        fx.loc[KR_IDX[K]] = won
        res = kgo(kr_pack({"900100": kb(), **OTHER}, spy_ret=r, fx=fx))
        sale, = of(res, "SPX", "sell")
        seen.append(sale["qty"] * sale["price"] * won)
    assert seen == pytest.approx([0.05 * R.CAPITAL] * 3)


def test_kr_halt_and_limit_down_defer_sale():
    b = post_bars(KR_IDX, K)                                                               # K+26 종가 이탈 → K+27 시가 매도 예정
    b.c[K + 27] = b.c[K + 28] = b.c[K + 26]
    b.halt(K + 27).halt(K + 28)
    res = kgo(kr_pack({"900100": b, **OTHER}), "PA")
    f, = of(res, "KS_900100", "sell")
    assert (f["date"], f["price"] * 96, f["why"]) == (KR_IDX[K + 29], pytest.approx(117.0), "추세선")
    for high in (85.0, 99.0):                                                              # 시가 하한가(−15%): 손절선을 지났지만 못 판다. 그 뒤 풀리든(고가 99) 종일 잠기든 시가에는 모르는 일
        lock = kb().flat(K + 3, 98.0).bar(K + 2, o=85.0, h=high, l=85.0, c=85.0)
        res = kgo(kr_pack({"900100": lock, **OTHER}))
        f, = of(res, "KS_900100", "sell")
        assert (f["date"], f["price"] * 96, f["why"]) == (KR_IDX[K + 3], pytest.approx(85.0), "손절") and res["counts"]["시가 하한가로 미룸"] == 1      # 다음 날 시가 98이 아니라 묶인 첫날 시가
    fall = kb().flat(K + 3, 98.0).bar(K + 2, o=86.0, h=86.0, l=85.0, c=85.0)                # 하한가로 끝났지만 시가는 하한가가 아닌 날은 시가에 판다
    f, = of(kgo(kr_pack({"900100": fall, **OTHER})), "KS_900100", "sell")
    assert (f["date"], f["price"] * 96) == (KR_IDX[K + 2], pytest.approx(86.0))
    stopped = kb().halt(K + 2).flat(K + 3, 94.0)
    f, = of(kgo(kr_pack({"900100": stopped, **OTHER})), "KS_900100", "sell")
    assert (f["date"], f["price"] * 96, f["why"]) == (KR_IDX[K + 3], pytest.approx(94.0), "손절")


def test_kr_sell_tax_only():
    b = kb().flat(K + 3, 110.0).bar(K + 2, o=100.0, h=110.0, l=100.0, c=110.0)
    res = kgo(kr_pack({"900100": b, **OTHER}), "PB")
    gross = 0.05 * R.CAPITAL * 1.10
    f, = of(res, "KS_900100", "sell")
    assert f["krw"] == pytest.approx(gross * 0.998) and res["taxes_by_kind"]["kr_stock"] == pytest.approx(gross * 0.002)
    assert res["taxes_by_class"].get("foreign", 0.0) == pytest.approx(0.0, abs=1e-6)
    assert res["liq"] == pytest.approx(0.95 * R.CAPITAL + gross * 0.998)
    back = of(res, "SPX")[-1]
    assert (back["date"], back["krw"]) == (KR_IDX[K + 2], pytest.approx(gross * 0.998))    # 판 돈은 그날 밤 SPX


def test_kr_year_end_scales_waiting_money():
    s = KR_IDX.get_loc(D("2011-12-29"))                                                    # 다음 한국 거래일 2012-01-02, 그사이 미국 연말 정산(12-30)
    r = pd.Series(0.0, index=KR_US_IDX)
    r.loc["2011-06-01"] = 49.0
    res = kgo(kr_pack({"900100": kb(s), "900110": kb(s, vol=4.0), **OTHER}, spy_ret=r))
    sales, tax = of(res, "SPX", why="주식 살 돈"), of(res, "SPX", why="연말 세금")
    assert {f["date"] for f in sales} == {D("2011-12-29")} and [f["date"] for f in tax] == [D("2011-12-30")]
    buys = [f for f in res["fills"] if f["side"] == "buy" and f["asset"].startswith("KS_")]
    kept = 1 - tax[0]["qty"] / (10_000 - sum(f["qty"] for f in sales))                     # SPX가 세금으로 줄어든 비율
    assert 0.95 < kept < 0.999
    assert {f["date"] for f in buys} == {D("2012-01-02")}
    assert [b["krw"] / s_["krw"] for b, s_ in zip(buys, sales)] == pytest.approx([kept, kept])      # 대기 돈도 같은 비율로만 줄어든다


# ---------------------------------------------------------------- 비교 장치

def test_random_rival_matches_days_counts_widths_and_seed():
    bars = {f"TEST{i:02d}": planted(S if i < 4 else S + 30, low=95.0 - i * 0.5, vol=3 + i / 10) for i in range(1, 7)}
    bars.update({f"TEST{i}": Bars(US_IDX) for i in range(10, 40)})
    pack = us_pack(bars, spy_ret=up(US_IDX))
    tab = BO.table(pack.arrays())
    real = go(pack, "S")
    assert Counter(t["buy"] for t in real["trades"]) == {US_IDX[S + 1]: 3, US_IDX[S + 31]: 3}
    key = lambda r: sorted((t["buy"], round(t["width"], 12)) for t in r["trades"])  # noqa: E731
    names = lambda r: sorted((t["buy"], t["asset"]) for t in r["trades"])  # noqa: E731
    runs = [DB.run_random(pack, tab, US_START, US_END, real, k, costs=ZERO) for k in range(5)]
    for r in runs:
        assert key(r) == key(real) and names(r) != names(real)
        assert all(t["R"] == pytest.approx(t["width"] * 96.0) or t["asset"][3:] in list(bars)[:6] for t in r["trades"])      # 손절선 = 산 값 × (1 − 폭)
    again = DB.run_random(pack, tab, US_START, US_END, real, 0, costs=ZERO)
    assert names(again) == names(runs[0]) and again["liq"] == runs[0]["liq"]
    assert len({tuple(names(r)) for r in runs}) > 1
    plan = lambda p, n: go(p, "S", plan={S: (n, [0.05] * n)}, rng=np.random.default_rng(1))  # noqa: E731
    few = plan(us_pack({f"TEST{i}": Bars(US_IDX) for i in range(10, 16)}), 8)               # 후보가 모자라면 있는 만큼만, 건수로 센다
    assert len({t["asset"] for t in few["trades"]}) == len(few["trades"]) == 6 and few["skips"] == {"후보 모자람": 2}
    full = plan(pack, 12)
    assert len(full["trades"]) == 10 and full["skips"] == {"빈 칸 없음": 2}


def test_equal_hold_monthly_half_over_n():
    bars = {f"TEST0{i}": Bars(US_IDX) for i in range(1, 6)}
    bars["TEST01"].flat(US_IDX.get_loc(D("2003-01-15")), 192.0)
    spells = [M.Spell(t, "1996-01-02", None) for t in list(bars)[:4]] + [M.Spell("TEST05", "2003-02-05", None)]
    pack, tr = us_pack(bars, spells=spells), []
    liq = DB.equal_hold_window(pack, US_START, US_END, costs=FX_ONLY, trace=tr)
    tr = book(tr)
    day = lambda d: {t["ticker"]: (t["side"], round(t["krw"])) for t in tr if t["date"] == D(d)}  # noqa: E731
    assert day("2003-01-02") == {"SPX": ("buy", 5_000_000), **{f"US_TEST0{i}": ("buy", 1_250_000) for i in range(1, 5)}}       # 전 거래일 후보로 첫날 종가
    u = 1.25e6 / 1.001                                                                      # 첫날은 환전 비용을 낸다
    tot = 4 * u + u + 4 * u
    first = day("2003-02-03")                                                               # 1월 마지막 거래일(31일)의 다음 거래일 종가
    assert first == {"US_TEST01": ("sell", round(2 * u - tot / 8)), **{f"US_TEST0{i}": ("buy", round(tot / 8 - u)) for i in (2, 3, 4)}, "SPX": ("buy", round(tot / 2 - 4 * u))}
    assert day("2003-03-03") == {"US_TEST05": ("buy", round(tot / 10)), **{f"US_TEST0{i}": ("sell", round(tot / 8 - tot / 10)) for i in range(1, 5)}}   # 후보 5개가 됨
    assert {t["date"] for t in tr} == {D("2003-01-02"), D("2003-02-03"), D("2003-03-03")}
    assert liq == pytest.approx(tot * 0.999)


def test_equal_hold_no_candidates_all_spx():
    pack = us_pack({"TEST01": Bars(US_IDX)}, spells=[M.Spell("TEST01", "1996-01-02", "1999-01-04")], spy_ret=up(US_IDX), div=0.00007)
    tr = []
    liq = DB.equal_hold_window(pack, US_START, US_END, trace=tr)
    assert liq == pytest.approx(B.bench_window(pack.rets[["SPX"]], pack.fx, pack.div, US_START, US_END), rel=1e-12) and {t["ticker"] for t in book(tr)} == {"SPX"}
    left = us_pack({"TEST01": Bars(US_IDX)}, spells=[M.Spell("TEST01", "1996-01-02", "2003-02-05")])      # 있던 후보가 없어지면 다 팔고 전부 SPX
    tr = []
    DB.equal_hold_window(left, US_START, US_END, costs=ZERO, trace=tr)
    assert [(t["date"], t["ticker"], t["side"], round(t["krw"])) for t in book(tr) if t["date"] > US_START] == [
        (D("2003-03-03"), "US_TEST01", "sell", 5_000_000), (D("2003-03-03"), "SPX", "buy", 5_000_000)]


def test_equal_hold_kr_buys_two_days_later():
    r = pd.Series(0.0, index=KR_US_IDX)
    r.loc["2011-02-10"] = 0.2
    bars = {"900100": Bars(KR_IDX), "900110": Bars(KR_IDX).halt(KR_IDX.get_loc(D("2011-03-02")))}
    tr = []
    DB.equal_hold_window(kr_pack(bars, spy_ret=r), KR_START, KR_END, costs=ZERO, trace=tr)
    got = [(t["date"], t["ticker"], t["side"], round(t["krw"])) for t in book(tr) if D("2011-02-01") < t["date"] < D("2011-03-31")]
    assert got == [(D("2011-03-01"), "SPX", "sell", 500_000), (D("2011-03-02"), "KS_900100", "buy", 250_000), (D("2011-03-03"), "KS_900110", "buy", 250_000)]
    assert {(t["date"], t["ticker"]) for t in book(tr) if t["date"] < D("2011-02-01")} == {(KR_START, x) for x in ("SPX", "KS_900100", "KS_900110")}


def test_equal_hold_kr_waiting_money_shared_by_ratio():
    r = pd.Series(0.0, index=KR_US_IDX)
    r.loc["2011-02-10"] = 0.2
    tr = []
    DB.equal_hold_window(kr_pack({"900100": Bars(KR_IDX), "900110": Bars(KR_IDX)}, spy_ret=r, div=0.0004), KR_START, KR_END, costs=ZERO, trace=tr)
    one, two = [t["krw"] for t in book(tr) if t["date"] == D("2011-03-02") and t["side"] == "buy"]
    assert one == pytest.approx(two, rel=1e-4)                                                        # 기다리는 동안 빠진 배당세를 살 몫대로 나눠 진다
    r.loc["2011-11-10"] = 49.0                                                              # 연말 세금이 크고, 거래정지로 못 산 대기 돈이 있음
    stuck = Bars(KR_IDX)
    for i in range(KR_IDX.get_loc(D("2011-12-02")), KR_IDX.get_loc(D("2012-01-06"))):
        stuck.halt(i)
    tr = []
    DB.equal_hold_window(kr_pack({"900100": Bars(KR_IDX), "900110": stuck}, spy_ret=r), KR_START, KR_END, costs=ZERO, trace=tr)
    assert {t["ticker"] for t in book(tr) if t["date"] == D("2011-12-30")} == {"SPX", "KS_900100", "KS_900110"}      # 대기 돈으로 먼저 다 내지 않고 보유분도 비례로 판다


def test_leader_decide_runs_in_window_book():
    pack = us_pack({"TEST01": planted(), "TEST02": Bars(US_IDX)})
    dec = DB.leader_decide(pack, BO.table(pack.arrays()))
    assert dec(US_IDX[S]) == {"SPX": 0.0, "US_TEST01": pytest.approx(99 / 112)} and dec(US_IDX[S - 1]) == {"SPX": 0.0}
    res = B.run_window(pack.rets, pack.fx, pack.div, US_START, US_END, dec, 1, 10, "M", pack.kind_of, costs=ZERO, fee_gap=0.0, tradable=pack.tradable)
    buy = [t for t in res["trades"] if t["ticker"] == "US_TEST01" and t["side"] == "buy"]
    assert [(t["date"], round(t["krw"])) for t in buy] == [(US_IDX[S + 1], 500_000)]
    kr = kr_pack({"900100": kb(KR_IDX.get_loc(D("2011-03-31"))), **OTHER})
    d = DB.leader_decide(kr, BO.table(kr.arrays()))
    assert set(d(D("2011-03-31"))) == {"SPX", "KS_900100"} and d(D("2009-12-31")) == {"SPX": 0.0}


def test_acct_no_fx_default_unchanged():
    def play(**kw):
        a = B._Acct({"SPX": "spx", "U": "us_stock", "K": "kr_stock"}, Costs5())
        row, d = {"SPX": 1.0, "U": 2.0, "K": 3.0}, US_START
        a.buy("SPX", 6e6, row, 1000.0, d, **kw)
        a.buy("K", 1e6, row, 1000.0, d, **kw)
        got = a.sell("SPX", row, 1000.0, d, amt=1e6, **kw)
        a.buy("U", got, row, 1000.0, d, **kw)
        return a, got, a.sell("K", row, 1000.0, d, **kw)
    (a, got, k), (b, got2, k2) = play(), play(no_fx=False)
    assert got == got2 == pytest.approx(1e6 * (1 - 0.0008) * (1 - 0.001)) and k == k2
    assert a.b.cash == b.b.cash and a.b.q == b.b.q and dict(a.cost_kind) == dict(b.cost_kind)
    c, got3, k3 = play(no_fx=True)
    assert got3 == pytest.approx(1e6 * (1 - 0.0008)) and k3 == k                            # 원화 자산은 원래 환전 비용이 없다
    assert c.cost_kind["us_stock"] == pytest.approx(got3 - got3 / 1.0008) and a.cost_kind["us_stock"] == pytest.approx(got - got / 1.0018)
    assert c.cost_kind["spx"] == pytest.approx(6e6 - 6e6 / 1.0008 + 1e6 * 0.0008)


def test_money_is_conserved_and_no_future_on_random_prices():
    """무작위 시세 60종목: ① SPX가 평평하고 비용 0이면 끝 금액 = 투자금 + 거래 순손익 − 해외 세금 ② 칸 10개·금액 한도 ③ t 뒤 시세를 바꿔도 t까지의 체결이 같다."""
    for idx, build, raw, start, end in ((US_IDX, BD.build_us, us_raw, US_START, US_END), (KR_IDX, BD.build_kr, kr_raw, KR_START, KR_END)):
        make = lambda: {f"9{i:04d}0": walk(idx, i) for i in range(60)}  # noqa: B023,E731
        pack = build(raw(make()))
        res = go(pack, "P", ZERO, start, end)
        assert len(res["trades"]) > 100 and len({t["why"] for t in res["trades"]}) >= 3
        assert res["liq"] == pytest.approx(R.CAPITAL + sum(t["pnl"] for t in res["trades"]) - res["taxes_by_kind"].get("foreign", 0.0), rel=1e-9)
        used = [sum(t["buy"] <= s < t["sell"] or t["signal"] == s for t in res["trades"]) for s in {t["signal"] for t in res["trades"]}]
        assert 5 <= max(used) <= 10                                                        # 신호일 종가에 든 것 + 그날 고른 것
        assert all(t["paid"] <= 0.05 * res["nav"].max() * (1 + 1e-9) for t in res["trades"])
        cut = idx.get_loc(start) + 400
        bars = make()
        for b in bars.values():
            b.flat(cut + 1, 77.0)
        other = go(build(raw(bars)), "P", ZERO, start, end)
        early = lambda r: [(f["date"], f["asset"], f["side"], f["why"], round(f["krw"], 3)) for f in r["fills"] if f["date"] <= idx[cut]]  # noqa: B023,E731
        assert early(other) == early(res) and len(early(res)) > 100


# ---------------------------------------------------------------- 미리 검수 반례: 장치 하나를 빼면 결과가 달라지는 상황

def test_signal_only_when_candidate_on_signal_day():
    spells = [M.Spell("TEST01", str(US_IDX[S + 1].date()), None), M.Spell("TEST02", "1996-01-02", None)]      # 신호 다음 날이 편입일
    pack = us_pack({"TEST01": planted(), "TEST02": Bars(US_IDX)}, spells=spells)
    tab = BO.table(pack.arrays())
    assert tab.hit[S, 0] and pack.candidates(US_IDX[S + 5]) == [0, 1]
    res = go(pack)
    assert res["trades"] == [] and res["signals"] == 0 and res["skips"] == {}
    assert DB.leader_decide(pack, tab)(US_IDX[S + 5]) == {"SPX": 0.0}                       # W의 '그 신호'도 신호일 후보였던 것만

    def cap(df):                                                                           # 신호 달에는 시총 상위 2 밖, 신호 뒤에 1위
        df.loc[(df["code"] == "900120") & (df["date"] > KR_IDX[K]), "mcap"] = 9e9
        return df
    kr = BD.build_kr(kr_raw({"900100": Bars(KR_IDX), "900110": Bars(KR_IDX), "900120": kb()}, tweak=cap), top_n=2)
    tab, d = BO.table(kr.arrays()), D("2011-03-31")
    j = kr.codes.index("900120")
    assert tab.hit[K, j] and j in kr.w_candidates(d)
    assert DB.leader_decide(kr, tab)(d) == {"SPX": 0.0} and kgo(kr)["trades"] == []


def test_membership_edges_decide_entry_in_every_plate():
    day = lambda i: str(US_IDX[i].date())  # noqa: E731
    old = "1996-01-02"
    spells = [M.Spell("TEST01", day(S), None), M.Spell("TEST02", day(S + 1), None),                          # 편입일 = 신호일 / 다음 날
              M.Spell("TEST03", old, day(S)), M.Spell("TEST04", old, day(S + 1)),                            # 편출일 = 신호일 / 다음 날
              M.Spell("TEST05", old, day(S - 5)), M.Spell("TEST05", day(S + 5), None)]                       # 신호일이 두 구간 사이
    pack = us_pack({f"TEST0{i}": planted() for i in range(1, 6)}, spells=spells, spy_ret=up(US_IDX))
    assert pack.gate[S] and BO.table(pack.arrays()).hit[S].all()
    for plate in BO.PLATES:
        res = go(pack, plate)
        assert {t["asset"] for t in res["trades"]} == {"US_TEST01", "US_TEST04"} and res["signals"] == 2 and res["skips"] == {}, plate
        assert {t["why"] for t in res["trades"]} == {"구간 끝"}                              # 산 뒤에 지수에서 빠져도 규칙대로 들고 간다


def test_non_candidates_do_not_take_slots():
    ins, outs = [f"TEST{i}" for i in range(10, 13)], [f"TEST{i}" for i in range(20, 32)]    # 비후보 12개의 거래대금 배수가 더 크다
    spells = [M.Spell(t, "1996-01-02", None) for t in ins] + [M.Spell(t, str(US_IDX[S + 1].date()), None) for t in outs]
    bars = {t: planted(vol=3.0) for t in ins}
    pack = us_pack({**bars, **{t: planted(vol=9.0) for t in outs}}, spells=spells, spy_ret=up(US_IDX))
    quiet = us_pack({**bars, **{t: Bars(US_IDX) for t in outs}}, spells=spells, spy_ret=up(US_IDX))             # 비후보가 신호를 내지 않는 묶음
    for plate in BO.PLATES:
        res, want = go(pack, plate), go(quiet, plate)
        assert sorted(t["asset"] for t in res["trades"]) == [f"US_{t}" for t in ins], plate
        assert (res["liq"], res["signals"], res["skips"]) == (want["liq"], 3, {}), plate

    def cap(df):                                                                           # 신호 달의 시총 상위 2는 신호가 없는 두 종목
        df.loc[(df["code"] >= "900120") & (df["date"] > KR_IDX[K]), "mcap"] = 9e9
        return df
    many = {f"9001{i}0": kb(vol=9.0) for i in range(2, 9)}
    kr = BD.build_kr(kr_raw({"900100": kb(vol=3.0), "900110": Bars(KR_IDX), **many}, tweak=cap, k=up(KR_IDX).add(1).cumprod()), top_n=2)
    assert BO.table(kr.arrays()).hit[K].sum() >= 3 and kr.gate[K]
    for plate in BO.PLATES:
        res = kgo(kr, plate)
        assert [t["asset"] for t in res["trades"]] == ["KS_900100"] and res["signals"] == 1 and res["skips"] == {}, plate


def test_no_plate_or_rival_buys_non_candidates():
    """후보가 달마다·종목마다 바뀌는 무작위 시세 60종목: 다섯 판과 무작위 맞수가 산 종목은 모두 신호일 후보이고, 신호 건수는 따로 센 수와 같다."""
    codes = [f"9{i:04d}0" for i in range(60)]
    spells = [M.Spell(t, str(US_IDX[260 + 9 * i].date()), str(US_IDX[260 + 9 * i + 330].date())) for i, t in enumerate(codes)]

    def cap(df):                                                                           # 시총 순위가 달마다 뒤섞임
        i, m = df["code"].str[1:5].astype(int), df["date"].dt.year * 12 + df["date"].dt.month
        return df.assign(mcap=1.0 + (i * 7 + m * 13) % 60)
    us = us_pack({t: walk(US_IDX, i) for i, t in enumerate(codes)}, spells=spells, spy_ret=up(US_IDX))
    kr = BD.build_kr(kr_raw({t: walk(KR_IDX, i) for i, t in enumerate(codes)}, tweak=cap, k=up(KR_IDX).add(1).cumprod()), top_n=20)
    for pack, start, end in ((us, US_START, US_END), (kr, KR_START, KR_END)):
        tab = BO.table(pack.arrays())
        a, b = pack.cal.searchsorted(start), pack.cal.searchsorted(end)
        assert pack.gate[a:b].any() and (tab.hit & ~pack.cand)[a:b].sum() > 30                # 걸러야 할 신호가 실제로 있다
        for plate, k in BO.PLATES.items():
            res = go(pack, plate, None, start, end)
            bad = [t for t in res["trades"] if not pack.cand[pack.pos(t["signal"]), pack.cols.index(t["asset"])]]
            assert len(res["trades"]) > 10 and bad == [], (pack.market, plate, len(bad))
            want = [(i, j) for i, j in zip(*np.nonzero(tab.hit & pack.cand)) if a <= i < b and (not k.gate or pack.gate[i])
                    and (k.near is None or BO.near_high(tab, pack.c, i, j, k.near))]
            assert res["signals"] == len(want), (pack.market, plate)
        for n in range(3):                                                                 # res = 마지막 판(S)
            rival = DB.run_random(pack, tab, start, end, res, n)
            assert {t["signal"] for t in rival["trades"]} <= {t["signal"] for t in res["trades"]} and len(rival["trades"]) > 10
            assert all(pack.cand[pack.pos(t["signal"]), pack.cols.index(t["asset"])] for t in rival["trades"])


def test_us_stock_dividend_tax_is_paid():
    b = planted()
    b.f[S + 10:] *= 1.02                                                                    # 든 동안 배율이 하루 2% 오름 = 배당
    res = go(us_pack({"TEST01": b}))
    tax = 0.05 * R.CAPITAL * 0.02 * 0.15                                                    # 전날 평가액 × 배당률 × 15%
    assert res["taxes_by_kind"]["foreign"] == pytest.approx(tax) and res["liq"] == pytest.approx(R.CAPITAL + 0.05 * R.CAPITAL * 0.02 - tax)
    before = planted()
    before.f[S + 1:] *= 1.02                                                                # 산 날의 배당은 받지 않는다(전날 들고 있지 않았음)
    assert go(us_pack({"TEST01": before}))["taxes_by_kind"].get("foreign", 0.0) == pytest.approx(0.0, abs=1e-6)


def test_kr_waiting_money_is_not_used_by_other_signal():
    res = kgo(kr_pack({"900100": kb(vol=4.0), "900110": kb(vol=3.0), **OTHER}, div=0.0004))
    sales = of(res, "SPX", "sell", "주식 살 돈")
    one, two = of(res, "KS_900100", "buy")[0], of(res, "KS_900110", "buy")[0]
    assert one["date"] == two["date"] == KR_IDX[K + 1] and len(sales) == 2
    assert two["krw"] == pytest.approx(sales[1]["krw"])                                     # 둘째 신호의 대기 돈은 그대로
    assert one["krw"] < sales[0]["krw"] - 1000                                              # 밀린 배당세는 먼저 산 쪽이 진다


def test_kr_waiting_money_is_not_used_for_spx():
    stopped = kb().flat(K + 3, 94.0)                                                        # K+3 시가 손절, 같은 날 종가에 다른 종목의 새 신호
    res = kgo(kr_pack({"900100": stopped, "900110": kb(K + 3), **OTHER}, div=0.0004))
    out, = of(res, "KS_900100", "sell")
    back = [f for f in of(res, "SPX", "buy") if f["date"] == KR_IDX[K + 3]]
    sale = [f for f in of(res, "SPX", "sell") if f["date"] == KR_IDX[K + 3]]
    buy, = of(res, "KS_900110", "buy")
    assert out["date"] == KR_IDX[K + 3] and len(back) == len(sale) == 1 and buy["date"] == KR_IDX[K + 4]
    assert back[0]["krw"] < out["krw"] - 1000                                               # 배당세 부족분은 SPX로 돌아갈 돈에서
    assert buy["krw"] == pytest.approx(sale[0]["krw"])                                      # 미리 판 돈은 그대로 새 종목으로


def test_kr_pending_sale_waits_through_limit_down():
    b = post_bars(KR_IDX, K)                                                                # K+26 추세선 이탈 → K+27 매도 예정
    x = round(b.c[K + 26] * 0.85, 2)
    b.bar(K + 27, o=x, h=x, l=x, c=x).flat(K + 28, 97.0)
    f, = of(kgo(kr_pack({"900100": b, **OTHER}), "PA"), "KS_900100", "sell")
    assert (f["date"], f["price"] * 96, f["why"]) == (KR_IDX[K + 28], pytest.approx(x), "손절")      # 시가 97은 매수가 손절선(100) 아래 → 시가 손절, 값은 묶인 첫날 시가가 더 낮음
    two = kb().bar(K + 2, o=85.0, h=85.0, l=85.0, c=85.0).bar(K + 3, o=72.0, h=72.0, l=72.0, c=72.0).flat(K + 4, 70.0)      # 이틀 이어 종일 하한가
    f, = of(kgo(kr_pack({"900100": two, **OTHER})), "KS_900100", "sell")
    assert (f["date"], f["price"] * 96, f["why"]) == (KR_IDX[K + 4], pytest.approx(70.0), "손절")


def test_kr_halted_close_does_not_break_rising_line():
    b = post_bars(KR_IDX, K).halt(K + 24)
    b.c[K + 24] = 105.0                                                                     # 거래정지일의 종가는 선 아래여도 판단에 쓰지 않는다
    f, = of(kgo(kr_pack({"900100": b, **OTHER}), "PA"), "KS_900100", "sell")
    assert (f["date"], f["why"]) == (KR_IDX[K + 27], "추세선")


def test_kr_window_end_on_korean_day_uses_that_close():
    end = D("2012-06-29")                                                                   # 한국도 여는 날이 구간 끝
    e = KR_IDX.get_loc(end)
    b = kb(e - 5).bar(e, o=99.0, h=99.0, l=80.0, c=98.0)
    res = go(kr_pack({"900100": b, **OTHER}), "P", ZERO, KR_START, end)
    f, = of(res, "KS_900100", "sell")
    assert (f["date"], f["price"] * 96, f["why"]) == (end, pytest.approx(98.0), "구간 끝")
    assert res["liq"] == pytest.approx(0.95 * R.CAPITAL + 0.05 * R.CAPITAL * 0.98 * 0.998)


def test_kr_tax_sale_of_stock_counts_in_trade():
    r = pd.Series(0.0, index=KR_US_IDX)
    r.loc["2011-02-10"] = 49.0
    res = kgo(kr_pack({"900100": kb(), **OTHER}, spy_ret=r))
    sells = of(res, "KS_900100", "sell")
    assert [f["why"] for f in sells] == ["연말 세금", "구간 끝"]
    for f in sells:
        assert f["krw"] == pytest.approx(f["qty"] * f["price"] * 0.998)                     # 거래세를 뺀 돈
    t, = res["trades"]
    assert t["got"] == pytest.approx(sum(f["krw"] for f in sells)) and t["pnl"] == pytest.approx(-t["paid"] * 0.002)


def test_random_rival_skips_held_and_untradable():
    rival = lambda p, plan, k: go(p, "S", plan=plan, rng=np.random.default_rng(k))  # noqa: E731
    bars = {f"TEST{i}": Bars(US_IDX) for i in range(10, 14)}
    pack = us_pack(bars)
    for k in range(6):
        res = rival(pack, {S: (2, [0.05] * 2), S + 1: (2, [0.05] * 2)}, k)
        assert len(res["trades"]) == len({t["asset"] for t in res["trades"]}) == 4 and res["skips"] == {}      # 이틀 연속 2개씩, 겹치지 않음
    bars["TEST10"].drop(S + 1)                                                              # 신호일에는 후보지만 다음 날 줄이 없음
    gone = us_pack(bars)
    assert 0 in gone.candidates(US_IDX[S])
    for k in range(6):
        res = rival(gone, {S: (4, [0.05] * 4)}, k)
        assert {t["asset"] for t in res["trades"]} == {"US_TEST11", "US_TEST12", "US_TEST13"} and res["skips"] == {"거래 없음": 1}      # 고를 때는 모르고 체결일에 못 산다


def test_equal_hold_kr_blocked_sale_waits():
    a, b = KR_IDX.get_loc(D("2011-03-01")), KR_IDX.get_loc(D("2011-03-02"))
    up2 = Bars(KR_IDX).flat(KR_IDX.get_loc(D("2011-02-15")), 192.0).halt(a).halt(b)         # 값이 두 배 → 3월 첫 체결일에 줄여야 하는데 이틀 거래정지
    tr = []
    DB.equal_hold_window(kr_pack({"900100": up2, "900110": Bars(KR_IDX)}), KR_START, KR_END, costs=ZERO, trace=tr)
    got = {(t["date"], t["ticker"], t["side"]) for t in book(tr) if D("2011-02-20") < t["date"] < D("2011-03-20")}
    day = D("2011-03-03")
    assert got == {(day, "KS_900100", "sell"), (day, "KS_900110", "buy"), (day, "SPX", "buy")}


def test_run_days_rejects_unknown_inputs():
    pack = us_pack({"TEST01": planted()})
    with pytest.raises(ValueError):
        go(pack, start=D("2003-01-01"))                                                    # 휴장일
    for name in ("rets", "fx"):
        bad = us_pack({"TEST01": planted()})
        t = getattr(bad, name)
        t.iloc[S] = np.nan
        with pytest.raises(ValueError):
            go(bad)
    bad = us_pack({"TEST01": planted()})
    bad.spx_open.iloc[S + 1] = np.nan                                                      # 살 날의 SPX 시가를 모르면 오류(모름은 실패)
    with pytest.raises(ValueError):
        go(bad)


# ---------------------------------------------------------------- 확정판(#816): 거래 없는 날·사라짐·구간 끝

IDXS = {"us": US_IDX, "kr": KR_IDX}
AT = {"us": S, "kr": K}
KEEP = {"us": 0.7, "kr": 0.5}                                                              # 1 − 깎기
SPAN = {"us": (US_START, US_END), "kr": (KR_START, KR_END)}
MARKETS = pytest.mark.parametrize("market", ["us", "kr"])
UNIT = {"us": 1.0, "kr": 96.0}                                                              # 한국 수정 가격 → 원래 가격(첫 줄 종가 96이 지수 1)


def pack_of(market, *bars, **kw):
    """Bars 목록 → 묶음(0번부터 차례로 US_TEST01… / KS_900100…)."""
    return us_pack({f"TEST{i + 1:02d}": b for i, b in enumerate(bars)}, **kw) if market == "us" else kr_pack({f"9{i + 1001:04d}0": b for i, b in enumerate(bars)}, **kw)


def mgo(pack, plate="P", costs=ZERO, **kw):
    return go(pack, plate, costs, *SPAN[pack.market], **kw)


def mplant(market, i=0, **kw):
    return Bars(IDXS[market]).plant(AT[market] + i, **kw)


def sells(res, asset, unit=1.0):
    return [(f["date"], round(f["price"] * unit, 6), f["why"]) for f in of(res, asset, "sell")]


def same(a, b):
    """기록 두 개가 같은가(NaN끼리는 같음)."""
    return repr(a) == repr(b)


@MARKETS
def test_one_missing_line_next_day_sells_nothing(market):
    idx, s = IDXS[market], AT[market]
    i = next(k for k in range(s + 3, s + 10) if idx[k].dayofweek == 0)                      # 월요일까지 똑같은 두 종목, 하나만 화요일 줄이 빠짐
    pack, quiet = pack_of(market, mplant(market), mplant(market).drop(i + 1)), pack_of(market, mplant(market), mplant(market))
    res, base = mgo(pack), mgo(quiet)
    assert idx[i + 1].dayofweek == 1 and [t["why"] for t in res["trades"]] == ["구간 끝"] * 2      # 둘 다 화요일에 팔리지 않는다
    drop = (base["nav"] - res["nav"]).round(4)
    assert drop[drop != 0].to_dict() == {idx[i + 1]: pytest.approx(500_000 * (1 - KEEP[market]))}      # 그날 평가만 깎이고 다음 날 되돌아온다
    assert res["liq"] == pytest.approx(base["liq"])


@MARKETS
def test_gone_after_twenty_blank_days_at_cut_value(market):
    idx, s = IDXS[market], AT[market]
    last = s + 4                                                                            # L
    later = [mplant(market, 12) for _ in range(12)]                                         # L+8에 신호 12개: 칸은 그대로 하나 차 있다
    pack = pack_of(market, mplant(market).cut(last + 1), *later)
    res = mgo(pack)
    gone = pack.cols[0]
    assert sells(res, gone, UNIT[market]) == [(idx[last + 21], 100 * KEEP[market], "사라짐 처리")] and res["counts"]["사라짐 처리"] == 1
    assert sum(t["signal"] == idx[s + 12] for t in res["trades"]) == 9 and res["skips"]["빈 칸 없음"] == 3
    free = BD.build(pack.raw, 0.0)
    assert sells(mgo(free), gone, UNIT[market]) == [(idx[last + 21], 100.0, "사라짐 처리")]      # 깎기 없는 판


@MARKETS
def test_gone_day_takes_lower_open(market):
    idx, s = IDXS[market], AT[market]
    keep = 100 * KEEP[market]
    for back, want in ((keep - 10, keep - 10), (keep + 10, keep)):                           # L+21에 돌아옴: 시가가 평가값보다 낮음·높음
        b = mplant(market)
        b.row[s + 5:s + 25] = False
        b.flat(s + 25, back)
        pack = pack_of(market, b, Bars(idx))
        assert pack.open_ok[s + 25, 0] and pack.dead[s + 25, 0]
        assert sells(mgo(pack), pack.cols[0], UNIT[market]) == [(idx[s + 25], pytest.approx(want), "사라짐 처리")]


def _rest(b, days, kind):
    for d in days:
        b.drop(d) if kind == "빈 날" else b.halt(d)
    return b


@MARKETS
@pytest.mark.parametrize("kind", ["거래됨", "빈 날", "정지", "오래 정지"])
def test_window_end_cuts_untraded_holding_once(market, kind, monkeypatch):
    monkeypatch.setattr(R, "KR_SELL_TAX", 0.0)
    idx, (start, end) = IDXS[market], SPAN[market]
    e = int(idx.searchsorted(end, side="right")) - 1                                        # 한국은 끝 날(12-31)이 휴장 → 마지막 한국 거래일 12-30으로 판단
    days = {"거래됨": [], "빈 날": [e], "정지": [e], "오래 정지": range(e - 40, e + 1)}[kind]
    keep = 1.0 if kind == "거래됨" else KEEP[market]
    pack = pack_of(market, _rest(mplant(market), days, kind), Bars(idx))
    a = pack.cols[0]
    res = mgo(pack)
    assert (idx[e] == end) is (market == "us") and sells(res, a, UNIT[market]) == [(end, pytest.approx(100 * keep), "구간 끝")]
    assert res["liq"] == pytest.approx(9.5e6 + 5e5 * keep) == res["nav"].iloc[-1] and res["counts"]["구간 끝에 거래 없던 보유"] == int(keep < 1)
    before = keep if kind == "오래 정지" or (kind, market) == ("빈 날", "kr") else 1.0        # 21일 넘게 쉰 것(한국 12-30 빈 날도)은 이미 깎여 있고 끝에서 또 깎지 않는다
    assert res["nav"].iloc[-2] == pytest.approx(9.5e6 + 5e5 * before)
    flat = pack_of(market, _rest(Bars(idx), days, kind), Bars(idx))                          # W·고루 들기: 첫날부터 든다
    w = B.run_window(flat.rets_until(end), flat.fx, flat.div, start, end, lambda d: {"SPX": 0.0, a: 1.0}, 1, 10, "M", flat.kind_of, costs=ZERO, fee_gap=0.0,
                     tradable=flat.tradable, no_stop=flat.no_stop, tax_skip=flat.tax_skip)
    assert w["liq"] == pytest.approx(9.5e6 + 5e5 * keep)
    assert DB.equal_hold_window(flat, start, end, costs=ZERO) == pytest.approx(7.5e6 + 2.5e6 * keep)


@MARKETS
def test_window_end_on_first_dead_day_takes_lower_value(market):
    """구간 끝 날이 바로 L+21(죽은 첫날)이고 그날 줄이 돌아옴: 시가가 깎은 평가값보다 낮으면 시가, 높으면 깎은 평가값으로 청산한다."""
    idx, start = IDXS[market], SPAN[market][0]
    end = {"us": US_END, "kr": D("2012-06-29")}[market]                                     # 두 시장 모두 끝 날이 그 시장 거래일
    e, keep = idx.get_loc(end), 100 * KEEP[market]
    for back, want in ((keep - 10, keep - 10), (keep + 10, keep)):
        b = mplant(market)
        b.row[e - 20:e] = False                                                             # 빈 날 20일(L = e − 21)
        b.flat(e, back)
        pack = pack_of(market, b, Bars(idx))
        assert pack.dead[e, 0] and not pack.dead[e - 1, 0] and pack.traded[e, 0] and pack.open_ok[e, 0]
        res = go(pack, "P", ZERO, start, end)
        assert sells(res, pack.cols[0], UNIT[market]) == [(end, pytest.approx(want), "구간 끝")]
        tax = R.KR_SELL_TAX if market == "kr" else 0.0
        assert res["nav"].iloc[-1] == pytest.approx(9.5e6 + 5000 * want) and res["liq"] == pytest.approx(9.5e6 + 5000 * want * (1 - tax))
        assert (res["counts"]["구간 끝에 거래 없던 보유"], res["counts"]["사라짐 처리"]) == (0, 0)


def test_cut_slot_does_not_add_room():
    """순자산 100·주식 50·한 칸 5가 절반 깎인 날의 새 신호: 여유는 1.25가 아니라 0."""
    bars = [planted(), *(planted().flat(S + 2, 125.0) for _ in range(8)), planted(S + 10)]      # 50만 + 62.5만 × 8 = 550만, SPX 550만
    raw = us_raw({f"TEST{i:02d}": b for i, b in enumerate([bars[0].drop(S + 10), *bars[1:]], 1)})
    res = go(BD.build(raw, 0.5), "PA")
    assert res["nav"].loc[US_IDX[S + 10]] == pytest.approx(1.1e7 - 2.5e5) and US_IDX[S + 10] not in res["orders"]
    assert res["skips"] == {"한도": 1} and of(res, "US_TEST10") == []


@MARKETS
def test_resume_gap_fills_at_open(market):
    idx, s = IDXS[market], AT[market]
    b = _rest(mplant(market), range(s + 5, s + 8), "정지")
    b.bar(s + 5, c=100.0).bar(s + 6, c=100.0).bar(s + 7, c=100.0).flat(s + 9, 72.0).bar(s + 8, o=60.0, h=75.0, l=58.0, c=72.0)      # 기준가 100 그대로
    pack = pack_of(market, b, Bars(idx))
    res = mgo(pack)
    day = idx[s + 8] if market == "us" else idx[s + 9]                                      # 한국은 −40% 시가가 하한가 문턱을 넘어 하루 미루고, 값은 min(다음 시가 72, 60)
    assert sells(res, pack.cols[0], UNIT[market]) == [(day, 60.0, "손절")] and res["trades"][0]["pnl_r"] == pytest.approx(-8.0)


# ---------------------------------------------------------------- 확정판(#816): 시가 시점

def _until_open(tr, d):
    """d일 시가 단계까지의 기록."""
    return [x for x in tr if x.date < d or (x.date == d and x.stage == "시가")]


def test_open_stage_ignores_rest_of_day():
    looks = []
    for h, c in ((99.0, 98.0), (84.0, 84.0)):                                                # 장중에 풀림 / 종일 잠김
        tr = []
        kgo(kr_pack({"900100": kb().bar(K + 2, o=84.0, h=h, l=84.0, c=c), **OTHER}), trace=tr)
        looks.append(_until_open(tr, KR_IDX[K + 2]))
    assert same(*looks) and [x.kind for x in looks[0] if x.date == KR_IDX[K + 2]] == ["미룸"]
    for market in ("us", "kr"):                                                             # 무작위 시세: 그날 고가·저가·종가를 시가 하나로 눌러도 시가 단계는 같다
        pack = pack_of(market, *(walk(IDXS[market], i) for i in range(40)))
        for plate in ("PA", "S"):
            k = BO.PLATES[plate]
            table = BO.table(pack.arrays())
            table.hit[:] &= pack.cand
            full = dataclasses.replace(pack, gate=np.ones_like(pack.gate))
            run = lambda p: (lambda tr: (DB.run_days(p, table, *SPAN[market], k, trace=tr), tr)[1])([])  # noqa: B023,E731
            base = run(full)
            days = sorted({x.date for x in base if x.stage == "시가" and x.kind == "체결" and x.value[-1] in ("손절", "추세선")})
            assert len(days) > 5
            moved = 0
            for d in days[:: len(days) // 4]:
                t = pack.pos(d)
                alt = {}
                for f in ("h", "l", "c", "mark_cut", "mark_full"):
                    alt[f] = getattr(pack, f).copy()
                    alt[f][t] = np.where(pack.open_ok[t], pack.o[t], alt[f][t])
                other = run(dataclasses.replace(full, **alt))
                assert same(_until_open(base, d), _until_open(other, d)), (market, plate, d)
                moved += not same(base, other)
            assert moved, (market, plate)                                                     # 바꾼 값이 그 뒤에는 실제로 쓰인다


def test_two_day_limit_open_fills_at_lower_open():
    for back, want in ((90.0, 84.0), (62.0, 62.0)):                                          # 그 시가와 첫날 시가 중 낮은 값
        b = kb().bar(K + 2, o=84.0, h=99.0, l=84.0, c=84.0).bar(K + 3, o=71.0, h=99.0, l=71.0, c=71.0).flat(K + 4, back)
        tr, pack = [], kr_pack({"900100": b, **OTHER})
        assert list(pack.limit_open[K + 1:K + 5, 0]) == [False, True, True, False]
        res = kgo(pack, trace=tr)
        assert sells(res, "KS_900100", 96) == [(KR_IDX[K + 4], want, "손절")] and res["counts"]["시가 하한가로 미룸"] == 1
        assert [x.date for x in tr if x.kind == "미룸"] == [KR_IDX[K + 2], KR_IDX[K + 3]]


def test_locked_line_sale_keeps_its_reason():
    b = post_bars(KR_IDX, K)                                                                # K+26 추세선 이탈 → K+27 매도 예정인데 시가 하한가
    x = round(b.c[K + 26] * 0.85, 2)
    b.bar(K + 27, o=x, h=x, l=x, c=x).flat(K + 28, 105.0)
    res = kgo(kr_pack({"900100": b, **OTHER}), "PA", variant=DB.Variant(stop_slip=0.002))
    assert sells(res, "KS_900100", 96) == [(KR_IDX[K + 28], pytest.approx(x), "추세선")]        # 시가 105가 손절선(100) 위면 원래 까닭 그대로, 손절용 불리함도 붙지 않는다


def test_year_end_counts_limit_open_stock():
    y = KR_IDX.get_loc(D("2011-12-29"))
    r = pd.Series(0.0, index=KR_US_IDX)
    r.loc["2011-02-10"] = 49.0
    for o, n in ((97.0, 1), (99.0, 0)):                                                      # 114 → 97 = −14.9%(시가 하한가) / −13.2%
        b = kb(low=92.5).flat(K + 2, 114.0).bar(y, o=o, h=99.0, l=95.0, c=98.0)
        res = kgo(kr_pack({"900100": b, **OTHER}, spy_ret=r))
        assert [f["price"] * 96 for f in of(res, "KS_900100", "sell", "연말 세금")] == [pytest.approx(98.0)]
        assert (res["counts"]["연말 세금으로 판 한국 주식"], res["counts"]["연말 세금으로 판 정지·시가 하한가 종목"]) == (1, n)


def test_limit_open_above_stop_keeps_intraday():
    b = kb(low=92.5).flat(K + 2, 114.0).bar(K + 3, o=97.0, h=98.0, l=92.0, c=95.0)            # 114 → 97 = −14.9%, 손절선 92.5 위
    pack = kr_pack({"900100": b, **OTHER})
    res = kgo(pack)
    assert pack.limit_open[K + 3, 0] and sells(res, "KS_900100", 96) == [(KR_IDX[K + 3], 92.5, "손절")] and res["counts"]["시가 하한가로 미룸"] == 0


def test_broken_bar_day_fills_at_open_only():
    nan = float("nan")
    first = go(us_pack({"TEST01": planted().bar(S + 1, h=nan, l=nan)}))
    assert of(first, "US_TEST01", "buy")[0]["date"] == US_IDX[S + 1]                          # 산 날의 고가·저가가 비어도 시가에 산다
    gap = go(us_pack({"TEST01": planted().bar(S + 2, o=94.0, h=nan, l=nan)}))
    assert sells(gap, "US_TEST01") == [(US_IDX[S + 2], 94.0, "손절")]
    day = go(us_pack({"TEST01": planted().bar(S + 2, h=nan, l=50.0).bar(S + 3, l=94.5)}))
    assert sells(day, "US_TEST01") == [(US_IDX[S + 3], 95.0, "손절")]                          # 깨진 날의 저가 50은 보지 않고 다음 정상 날에 판단
    top = go(us_pack({"TEST01": planted().bar(S + 2, o=111.0, h=nan, l=50.0).flat(S + 3, 111.0)}), "PB")
    assert sells(top, "US_TEST01") == [(US_IDX[S + 2], 111.0, "목표")]


HIT = {                                                                                      # 이름 → (신호 뒤 며칠째, 그날 시가·고가·저가, 판 P의 그날 매도, 앞날 막대)
    "손절": (3, (100.0, 101.0, 94.0), [(95.0, "손절")], None),
    "산 날 손절": (1, (100.0, 101.0, 94.0), [(95.0, "손절")], None),
    "목표": (3, (100.0, 111.0, 99.0), [(110.0, "목표")], None),
    "목표와 손절선 둘 다": (3, (100.0, 111.0, 94.0), [(95.0, "손절")], None),
    "갭 목표": (3, (111.0, 112.0, 104.0), [(111.0, "목표")], None),
    "갭 목표인데 저가가 손절선 아래": (3, (111.0, 112.0, 94.0), [(95.0, "손절")], None),
    "목표 다음 날 매수가 손절선": (4, (104.0, 105.0, 99.0), [(100.0, "손절")], dict(h=111.0, l=99.5, c=104.0)),
}


@MARKETS
@pytest.mark.parametrize("kind", list(HIT))
def test_close_outside_the_bar_does_not_change_the_day(market, kind):
    """종가만 다른 날(고가와 저가 사이·고가보다 높음·저가보다 낮음): 장중에는 종가를 모르므로 그날 매도가 어느 판에서나 같다."""
    k, (o, h, low), want, before = HIT[kind]
    day, looks = IDXS[market][AT[market] + k], []
    for c in ((h + low) / 2, h * 1.002, low * 0.998, h * 1.1, low * 0.9):
        b = mplant(market).bar(AT[market] + k, o=o, h=h, l=low, c=c)
        if before:
            b.bar(AT[market] + k - 1, **before)
        pack = pack_of(market, b, Bars(IDXS[market]))
        assert pack.live[AT[market] + k, 0] == (low <= c <= h)
        looks.append([[x[1:] for x in sells(mgo(pack, plate), pack.cols[0], UNIT[market]) if x[0] == day] for plate in ("P", "PA", "PB")])
    assert looks[0][0] == want and all(x == looks[0] for x in looks[1:])


def test_intraday_bar_needs_open_high_low_only():
    """장중에 판단하는 날 = 거래됐고 시가·고가·저가가 유한한 양수이며 고가 >= 시가, 저가 <= 시가. 종가는 어떤 값이든 상관없다."""
    nan, inf, tiny = float("nan"), float("inf"), 1.0 + 1e-13
    cases = [((100, 101, 99), True), ((100, 100, 100), True), ((100, 100 / tiny, 100 * tiny), True), ((1e-300, 1.1e-300, 0.9e-300), True), ((1e300, 1.1e300, 0.9e300), True),
             ((100, 99.9, 99), False), ((100, 101, 100.1), False), ((100, 101, 0), False), ((100, 101, -1), False), ((0, 101, 0), False), ((100, nan, 99), False), ((100, 101, nan), False),
             ((nan, 101, 99), False), ((100, inf, 99), False), ((inf, inf, 99), False)]
    o, h, low = (np.array([[x[i]] for x, _ in cases], dtype=float) for i in range(3))
    pack = us_pack({"TEST01": planted()})
    run = object.__new__(DB._Run)
    for c in (100.0, 1e6, 1e-6, nan):
        for traded in (True, False):
            run.p = dataclasses.replace(pack, o=o, h=h, l=low, c=np.full(o.shape, c), traded=np.full(o.shape, traded), live=np.zeros(o.shape, dtype=bool))
            assert [run._bar_ok(t, 0) for t in range(len(cases))] == [ok and traded for _, ok in cases], (c, traded)
    quiet = planted().bar(S + 2, l=94.0, v=0.0)                                              # 가격은 있지만 거래량 0
    assert sells(go(us_pack({"TEST01": quiet})), "US_TEST01") == [(US_END, 100.0, "구간 끝")]
    under = planted().bar(S + 2, o=100.0, h=99.0, l=94.0, c=98.0)                             # 고가 < 시가: 값이 깨진 날의 저가는 보지 않는다
    assert sells(go(us_pack({"TEST01": under})), "US_TEST01") == [(US_END, 100.0, "구간 끝")]


def test_low_check_touches_only_target_sellers(monkeypatch):
    both = us_pack({"TEST01": planted().bar(S + 2, o=111.0, h=112.0, l=94.0, c=100.0)}, spy_ret=up(US_IDX))
    for plate in BO.PLATES:
        res = go(both, plate)
        assert sells(res, "US_TEST01") == [(US_IDX[S + 2], 95.0, "손절")], plate               # 목표 위 시가라도 같은 날 저가가 손절선 이하면 손절
        assert (res["trades"][0]["target"] is None) is (plate in ("P", "PB")), plate
    high = us_pack({"TEST01": planted().bar(S + 2, o=111.0, h=112.0, l=100.0, c=111.0).flat(S + 3, 111.0)})
    assert sells(go(high), "US_TEST01")[0] == (US_IDX[S + 2], 111.0, "목표")

    def no(*a):
        raise AssertionError("저가를 봄")
    monkeypatch.setattr(DB._Run, "_low_first", no)
    for plate in ("PA", "H", "S"):
        go(both, plate)
    with pytest.raises(AssertionError):
        go(both, "P")


def test_stop_slip_hits_stops_only():
    bars = {"TEST01": planted().bar(S + 2, l=94.0), "TEST02": planted().bar(S + 2, o=94.0, l=94.0, c=95.0), "TEST03": planted().bar(S + 2, h=111.0)}
    pack = us_pack(bars)
    res, slip = go(pack, "PB"), go(pack, "PB", variant=DB.Variant(stop_slip=0.002))
    assert [sells(res, f"US_TEST0{i}")[0][1:] for i in (1, 2, 3)] == [(95.0, "손절"), (94.0, "손절"), (110.0, "목표")]
    assert [sells(slip, f"US_TEST0{i}")[0][1:] for i in (1, 2, 3)] == [(95 * 0.998, "손절"), (94 * 0.998, "손절"), (110.0, "목표")]


def test_tax_by_year_variant_reaches_every_kr_sale(monkeypatch):
    """해마다의 거래세 판: 보통 매도·연말 세금 매도·구간 끝 청산이 모두 그해 세율을 낸다. 기본 판은 0.20% 하나."""
    def check(res, rates):
        out = [f for f in res["fills"] if f["asset"].startswith("KS_") and f["side"] == "sell"]
        for f in out:
            assert f["krw"] == pytest.approx(f["qty"] * f["price"] * (1 - rates(f["date"].year)), rel=1e-12), (f["date"], f["why"])
        assert res["taxes_by_kind"]["kr_stock"] == pytest.approx(sum(f["qty"] * f["price"] * rates(f["date"].year) for f in out))
        assert sum(t["got"] for t in res["trades"]) == pytest.approx(sum(f["krw"] for f in out))
        return [(f["date"].year, f["why"]) for f in out]
    year, base = DB.Variant(tax_by_year=True), lambda y: 0.0020
    sold = kr_pack({"900100": kb().flat(K + 3, 110.0).bar(K + 2, o=100.0, h=110.0, l=100.0, c=110.0), "900110": kb(), **OTHER})      # 하나는 2011년 목표 매도, 하나는 끝까지
    r = pd.Series(0.0, index=KR_US_IDX)
    r.loc["2011-02-10"] = 49.0
    taxed = kr_pack({"900100": kb(), **OTHER}, spy_ret=r)
    for table in (DB.KR_TAX_BY_YEAR, {2011: 0.0030, 2012: 0.0070, 2013: 0.0010}):             # 둘째 표: 해마다 달라 '그해' 세율인지 본다
        monkeypatch.setattr(DB, "KR_TAX_BY_YEAR", table)
        for variant, rates in ((year, table.__getitem__), (DB.Variant(), base)):
            res = kgo(sold, "PB", variant=variant)
            assert check(res, rates) == [(2011, "목표"), (2013, "구간 끝")]
            assert res["liq"] == pytest.approx(R.CAPITAL + sum(t["pnl"] for t in res["trades"]) - res["taxes_by_kind"].get("foreign", 0.0), rel=1e-12)
            assert check(kgo(taxed, variant=variant), rates) == [(2011, "연말 세금"), (2013, "구간 끝")]


# ---------------------------------------------------------------- 확정판(#816): 환율·배당세

def _wild_fx(idx, seed=5):
    return pd.Series(1000.0 * np.cumprod(1 + np.random.default_rng(seed).normal(0, 0.01, len(idx))), index=idx)


def test_us_prior_rate_before_close():
    fx, tr = _wild_fx(US_IDX), []
    res = go(hand_pack(fx=fx, div=0.0001), trace=tr)
    fills = [x for x in tr if x.kind == "체결" and x.date > US_START]
    seen = {x.stage for x in fills if x.value[-1] != "구간 끝"}
    assert seen == {"시가", "장중", "종가"} and len(fills) >= 6
    for x in fills:
        side, price, qty, krw, why = x.value
        i = US_IDX.get_loc(x.date)
        rate = fx.iloc[i if x.stage == "종가" else i - 1]
        assert krw == pytest.approx(qty * price * rate, rel=1e-12), (x.stage, why)            # 시가·장중은 전 거래일 환율, 종가는 그날 환율
    first = next(x for x in tr if x.kind == "세금")
    q = of(res, "SPX", "buy")[0]["qty"]
    assert (first.date, first.stage) == (US_IDX[US_IDX.get_loc(US_START) + 1], "시가") and first.value[0] == pytest.approx(q * fx.loc[US_START] * 0.0001 * 0.15)
    close = []
    go(hand_pack(fx=fx), variant=DB.Variant(at_close=True), trace=close)
    x = next(x for x in close if x.kind == "체결" and x.asset == "US_TEST01")
    assert x.stage == "종가" and x.value[3] == pytest.approx(x.value[2] * x.value[1] * fx.iloc[S + 1])      # 종가에 사는 판은 그날 환율
    nav = res["nav"].iloc[0]
    assert nav == pytest.approx(R.CAPITAL)


def test_equal_hold_dividend_tax_rate_by_market():
    """고루 들기의 배당세: 미국은 전 거래일 환율(시가 앞에 아는 값), 한국의 SPX는 그날 밤 환율. 끝 날도 같다."""
    for market, idx in (("us", US_IDX), ("kr", KR_US_IDX)):
        fx, tr, (start, end) = _wild_fx(idx), [], SPAN[market]
        pack = pack_of(market, Bars(IDXS[market]), fx=fx, div=0.0001)
        DB.equal_hold_window(pack, start, end, costs=ZERO, trace=tr)
        q = next(t["qty"] for t in book(tr) if t["ticker"] == "SPX")
        i, tax = idx.get_loc(start) + 1, [x for x in tr if x.kind == "세금" and x.asset == "foreign"]
        lag = 1 if market == "us" else 0
        assert tax[0].date == idx[i] and tax[0].value[0] == pytest.approx(q * 0.0001 * 0.15 * fx.iloc[i - lag])
        nights = [x for x in tax if x.date == end]
        held = q + sum(t["qty"] * (1 if t["side"] == "buy" else -1) for t in book(tr) if t["ticker"] == "SPX" and t["date"] > start)
        assert nights[0].value[0] == pytest.approx(held * 0.0001 * 0.15 * fx.iloc[idx.get_loc(end) - lag])


def _tonight(raw_kw, d):
    """d일 밤의 SPY 수익·환율만 바꾼 인자 둘."""
    r, fx = raw_kw["spy_ret"].copy(), raw_kw["fx"].copy()
    r.loc[d], fx.loc[d] = r.loc[d] + 0.2, fx.loc[d] * 1.4
    return [{**raw_kw, "spy_ret": r}, {**raw_kw, "fx": fx}]


def test_equal_hold_kr_quantity_ignores_tonight():
    bars = {f"9{i:04d}0": walk(KR_IDX, i) for i in range(6)}
    bars["900000"].halt(KR_IDX.get_loc(D("2011-04-01")))
    kw = dict(spy_ret=pd.Series(np.random.default_rng(1).normal(0.0004, 0.01, len(KR_US_IDX)), index=KR_US_IDX), fx=_wild_fx(KR_US_IDX), div=0.0004)

    def run(**k):
        tr = []
        DB.equal_hold_window(kr_pack(bars, **k), KR_START, KR_END, costs=Costs5(), trace=tr)
        return tr
    korean = lambda tr, d: [x for x in tr if x.kind == "체결" and x.asset != "SPX" and x.date <= d]  # noqa: E731
    base = run(**kw)
    days = sorted({x.date for x in base if x.kind == "체결" and x.asset != "SPX" and D("2011-02-15") < x.date < D("2011-06-15")})
    assert len(days) >= 5 and {x.value[0] for x in korean(base, days[-1])} == {"buy", "sell"}
    for d in days:
        for k in _tonight(kw, d):
            other = run(**k)
            assert same(korean(base, d), korean(other, d)) and len(korean(base, d)) > 3, d
            assert not same(base, other)
    # 한국 종가의 순자산은 전 미국 거래일 값: 그날 밤 배당세는 한국 매매 뒤에 한 번 빠진다
    for d in days:
        kinds = [x.stage for x in base if x.date == d and x.kind == "체결"]
        assert kinds == sorted(kinds, key=("종가", "미국 밤").index)


def test_equal_hold_kr_buys_only_after_spx_is_sold():
    """SPX를 파는 날에는 같은 날 판 한국 주식 돈이 있어도 한국 주식을 사지 않는다(SPX는 그날 밤에야 팔린다)."""
    r = pd.Series(0.0, index=KR_US_IDX)
    r.loc["2011-02-10"] = 0.6
    bars = {"900100": Bars(KR_IDX).flat(KR_IDX.get_loc(D("2011-02-15")), 192.0), **{f"9001{i}0": Bars(KR_IDX) for i in (1, 2, 3)}}
    tr = []
    DB.equal_hold_window(kr_pack(bars, spy_ret=r), KR_START, KR_END, costs=ZERO, trace=tr)
    got = [(t["date"], t["ticker"], t["side"]) for t in book(tr) if D("2011-02-20") < t["date"] < D("2011-03-20")]
    assert got == [(D("2011-03-01"), "KS_900100", "sell"), (D("2011-03-01"), "SPX", "sell"), *((D("2011-03-02"), f"KS_9001{i}0", "buy") for i in (1, 2, 3))]


def test_equal_hold_kr_all_spx_equals_bench():
    """후보가 한 번도 없는 한국 판은 S&P 보유와 같다: 늦게 빼는 배당세가 끝 날까지 날마다 한 번씩 빠진다."""
    halted = Bars(KR_IDX)
    halted.v[:] = 0.0
    pack = kr_pack({"900100": halted}, spy_ret=0.0004, fx=_wild_fx(KR_US_IDX), div=0.0004)
    assert not pack.cand.any()
    assert DB.equal_hold_window(pack, KR_START, KR_END) == pytest.approx(B.bench_window(pack.rets[["SPX"]], pack.fx, pack.div, KR_START, KR_END), rel=1e-12)


@MARKETS
def test_year_end_skips_blank_day_stock(market):
    """연말 세금이 큰 해: 그날 줄이 없는 종목은 팔지 않고, 정지 종목은 평가값으로 판다(매일 장부·고루 들기·W)."""
    idx, us_idx = IDXS[market], {"us": US_IDX, "kr": KR_US_IDX}[market]
    start, end = SPAN[market]
    last = us_idx[us_idx.year == start.year][-1]
    y = int(idx.searchsorted(last, side="right")) - 1                                       # 그 해 마지막 이 시장 거래일(한국 2011-12-29)
    r = pd.Series(0.0, index=us_idx)
    r.loc[us_idx[us_idx.searchsorted(start) + 20]] = 49.0
    pack = pack_of(market, mplant(market), mplant(market).drop(y), mplant(market).halt(y), spy_ret=r)
    res = mgo(pack)
    taxed = {f["asset"]: f for f in res["fills"] if f["why"] == "연말 세금"}
    assert set(taxed) == {"SPX", pack.cols[0], pack.cols[2]} and {f["date"] for f in taxed.values()} == {last}
    assert taxed[pack.cols[2]]["price"] * UNIT[market] == pytest.approx(100.0)               # 정지 하루째: 평가값 그대로
    assert (res["counts"]["연말 세금으로 판 한국 주식"], res["counts"]["연말 세금으로 판 정지·시가 하한가 종목"]) == ((2, 1) if market == "kr" else (0, 0))
    r.iloc[:] = 0.0
    r.loc[us_idx[us_idx.searchsorted(start) + 200]] = 49.0
    flat = pack_of(market, Bars(idx), Bars(idx).drop(y), Bars(idx).halt(y), spy_ret=r)
    tr = []
    DB.equal_hold_window(flat, start, end, costs=ZERO, trace=tr)
    sold = lambda tr: {x.asset for x in tr if x.kind == "체결" and x.date == last and x.value[0] == "sell"}  # noqa: E731
    assert sold(tr) == {"SPX", flat.cols[0], flat.cols[2]}
    r.iloc[:] = 0.0
    r.loc[us_idx[us_idx.searchsorted(start) + 1]] = 49.0
    flat = pack_of(market, Bars(idx), Bars(idx).drop(y), Bars(idx).halt(y), spy_ret=r)
    go_out = lambda d: {"SPX": 0.0 if d < last - pd.Timedelta(days=60) else 0.5, **{a: 1.0 for a in flat.cols}, "E": 1.0 if d < last - pd.Timedelta(days=60) else -1.0}  # noqa: E731
    rets = flat.rets_until(end).assign(E=r)                                                  # 해마다 이익을 실현시키는 가짜 미국 ETF
    kinds = lambda c: "us_etf" if c == "E" else flat.kind_of(c)  # noqa: E731
    for skip, want in ((flat.tax_skip, {flat.cols[0], flat.cols[2]}), (None, set(flat.cols))):
        tr = []
        B.run_window(rets, flat.fx, flat.div, start, end, go_out, 1, 3, "M", kinds, costs=ZERO, fee_gap=0.0, stock_stop=False, tradable=flat.tradable, tax_skip=skip, trace=tr)
        assert sold(tr) - {"SPX", "E"} == want


@MARKETS
def test_one_day_hole_does_not_stop_leader(market):
    idx, (start, end) = IDXS[market], SPAN[market]
    i = AT[market]
    for after, stops in ((96.0, 0), (80.0, 1)):                                              # 하루 구멍 뒤 제값 / 실제로 −17%
        pack = pack_of(market, Bars(idx).flat(i + 1, after).drop(i), Bars(idx))
        a = pack.cols[0]
        run = lambda **kw: B.run_window(pack.rets_until(end), pack.fx, pack.div, start, end, lambda d: {"SPX": 0.0, a: 1.0}, 1, 10, "M", pack.kind_of,  # noqa: B023,E731
                                        costs=ZERO, fee_gap=0.0, tradable=pack.tradable, **kw)
        got = run(no_stop=pack.no_stop)["stops"]
        assert len(got) == stops and all(x["date"] == idx[i + 1] for x in got)                 # 다시 거래된 날 실제 값으로 본다
        assert [x["date"] for x in run()["stops"]][:1] == [idx[i]]                             # 표가 없으면 깎인 평가로 손절이 켜졌다


# ---------------------------------------------------------------- 확정판(#816): 무작위 맞수

def _pool(market, n=8, **swap):
    """신호가 없는 평평한 후보 n개(swap = {번호: Bars})."""
    return pack_of(market, *(swap.get(str(i)) or Bars(IDXS[market]) for i in range(n)))


@MARKETS
def test_rival_choice_ignores_next_day_lines(market):
    s, plan = AT[market], {AT[market]: (3, [0.05] * 3)}

    def run(pack, k):
        tr = []
        mgo(pack, "S", plan=plan, rng=np.random.default_rng(k), trace=tr)
        return tr
    for k in range(4):
        base = run(_pool(market), k)
        chosen = [x.asset for x in base if x.kind == "맞수 선택"]
        assert len(chosen) == len(set(chosen)) == 3
        gone = {str(i): Bars(IDXS[market]).drop(s + 1) for i, c in enumerate(_pool(market).cols) if c in chosen[:2]}
        other = run(_pool(market, **gone), k)
        signal = lambda tr: [x for x in tr if x.kind in ("맞수 선택", "주문", "미리 판 금액")]  # noqa: E731
        assert same(signal(base), signal(other))                                             # 다음 날 줄이 없는 것을 골라도 신호일에는 모른다
        bought = [x.asset for x in other if x.kind == "체결" and x.value[-1] == "매수"]
        assert bought == [chosen[2]]                                                         # 다른 종목으로 채우지 않는다


@MARKETS
def test_rival_stops_at_real_count_and_returns_rest(market):
    s, idx = AT[market], IDXS[market]
    plan = {s: (4, [0.03, 0.06])}                                                            # 진짜 판: 주문 4개, 산 것 2개
    run = lambda pack, tr: mgo(pack, "S", FX_ONLY, plan=plan, rng=np.random.default_rng(3), trace=tr)  # noqa: E731
    look = []
    run(_pool(market), look)
    chosen = [x.asset for x in look if x.kind == "맞수 선택"]
    halted = str(_pool(market).cols.index(chosen[0]))
    pack, tr = _pool(market, **{halted: Bars(idx).halt(s + 1)}), []
    res = run(pack, tr)
    buys = [f for f in res["fills"] if f["why"] == "매수"]
    assert [f["asset"] for f in buys] == chosen[1:3] and {f["date"] for f in buys} == {idx[s + 1]}      # 고른 순서대로, 두 개에서 멈춤
    assert res["skips"] == {"거래 없음": 1, "진짜 판만큼 삼": 1} and sorted(t["width"] for t in res["trades"]) == pytest.approx([0.03, 0.06])
    sale = [f for f in of(res, "SPX", "sell") if f["why"] == "주식 살 돈"]
    if market == "us":
        assert len(sale) == 2                                                               # 미국은 살 때 시가에 판다 — 되돌릴 돈이 없다
        return
    back, = [f for f in of(res, "SPX", "buy") if f["date"] > KR_START]
    assert len(sale) == 4 and {f["date"] for f in sale} == {idx[s]}                          # 주문 수만큼 신호일 밤에 미리 판다
    assert back["date"] == idx[s + 1] and back["krw"] == pytest.approx(sum(f["krw"] for f in sale[:2]))      # 못 산 두 몫은 다음 미국 종가에 SPX로
    assert back["qty"] == pytest.approx(sum(f["qty"] for f in sale[:2]) * 0.999 / 1.001)     # 왕복 환전비


@MARKETS
def test_rival_on_day_real_bought_nothing(market):
    s, idx = AT[market], IDXS[market]
    pack = pack_of(market, mplant(market, after=105.0), mplant(market, after=106.0), *(Bars(idx) for _ in range(5)))      # 신호 둘, 다음 날 시가가 둘 다 +6%
    real = mgo(pack)
    assert real["trades"] == [] and real["orders"] == {idx[s]: 2} and DB.random_plan(pack, real) == {s: (2, [])}
    tr = []
    res = DB.run_random(pack, BO.table(pack.arrays()), *SPAN[market], real, 0, costs=FX_ONLY, trace=tr)
    assert res["trades"] == [] and sum(x.kind == "맞수 선택" for x in tr) == 2 and res["skips"] == {"진짜 판만큼 삼": 2}
    moved = [(f["date"], f["side"]) for f in of(res, "SPX") if f["date"] > SPAN[market][0]]
    assert moved == ([] if market == "us" else [(idx[s], "sell")] * 2 + [(idx[s + 1], "buy")])


def test_rival_buys_at_limit_up_open():
    pack = kr_pack({"900100": Bars(KR_IDX).flat(K + 1, 112.0)})                              # 96 → 112 = +16.7%
    assert pack.limit_up_open[K + 1, 0]
    res = kgo(pack, "S", plan={K: (1, [0.05])}, rng=np.random.default_rng(0))
    assert of(res, "KS_900100", "buy")[0]["price"] * 96 == pytest.approx(112.0) and res["counts"]["맞수의 상한가 시가 매수"] == 1


def test_random_plan_keeps_orders_and_bought_widths():
    bars = [planted(low=95.0), planted(low=94.0), planted(after=105.0), planted(S + 3, low=93.0)]
    pack = pack_of("us", *bars)
    real = go(pack)
    assert real["orders"] == {US_IDX[S]: 3, US_IDX[S + 3]: 1}
    assert DB.random_plan(pack, real) == {S: (3, [pytest.approx(0.05), pytest.approx(0.06)]), S + 3: (1, [pytest.approx(0.07)])}


# ---------------------------------------------------------------- 확정판(#816): 기록과 옛 이름

@MARKETS
def test_trace_does_not_change_numbers(market):
    pack = pack_of(market, *(walk(IDXS[market], i) for i in range(25)), div=0.0001, spy_ret=0.0006)
    table, span = BO.table(pack.arrays()), SPAN[market]
    real, tr = mgo(pack, "P", None), []
    with_ = mgo(pack, "P", None, trace=tr)
    assert with_["liq"] == real["liq"] and with_["fills"] == real["fills"] and len(real["trades"]) > 30
    assert {"주문", "체결", "걸린 매도", "순자산", "비용", "세금", "건너뜀" if market == "us" else "미리 판 금액"} <= {x.kind for x in tr} and {x.stage for x in tr} == {"시가", "장중", "종가", *(["미국 밤"] if market == "kr" else [])}
    assert sum(x.kind == "체결" for x in tr) == len(real["fills"]) and sum(x.kind == "순자산" for x in tr) == len(real["nav"])
    assert sum(x.value[0] for x in tr if x.kind == "비용") == pytest.approx(sum(real["costs_by_kind"].values())) and sum(x.value[0] for x in tr if x.kind == "세금") == pytest.approx(sum(real["taxes_by_kind"].values()))
    assert DB.run_random(pack, table, *span, real, 1, trace=[])["liq"] == DB.run_random(pack, table, *span, real, 1)["liq"]
    tr = []
    assert DB.equal_hold_window(pack, *span, trace=tr) == DB.equal_hold_window(pack, *span) and {"목표", "체결", "대기 매수"} - {x.kind for x in tr} <= ({"대기 매수"} if market == "us" else set())
    tr, dec = [], DB.leader_decide(pack, table)
    args = (pack.rets, pack.fx, pack.div, *span, dec, 1, 10, "M", pack.kind_of)
    kw = dict(kr_buy_lag=int(market == "kr"), tradable=pack.tradable, late_div=market == "kr")
    assert B.run_window(*args, **kw, trace=tr)["liq"] == B.run_window(*args, **kw)["liq"] and {"목표", "대기 매도", "체결"} <= {x.kind for x in tr}


def _pack_reads(name):
    """소스에서 묶음을 읽는 속성 이름: pack.x, self.p.x, p = self.p인 함수의 p.x, Pack 안의 self.x."""
    tree = ast.parse(inspect.getsource(name))
    out = set()

    def is_pack(x, names):
        return (isinstance(x, ast.Name) and x.id in names) or (isinstance(x, ast.Attribute) and x.attr == "p" and isinstance(x.value, ast.Name) and x.value.id == "self")
    for scope in [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.ClassDef))]:
        names = {"pack"}
        if isinstance(scope, ast.ClassDef):
            names = {"self"} if scope.name == "Pack" else set()
        for n in ast.walk(scope):
            if isinstance(n, ast.Assign):
                pairs = zip(n.targets[0].elts, n.value.elts) if isinstance(n.targets[0], ast.Tuple) and isinstance(n.value, ast.Tuple) else [(n.targets[0], n.value)]
                names |= {a.id for a, b in pairs if isinstance(a, ast.Name) and is_pack(b, {"pack"})}
        out |= {n.attr for n in ast.walk(scope) if isinstance(n, ast.Attribute) and is_pack(n.value, names)}
    return out


def test_pack_names_used_exist():
    fields = {f.name for f in dataclasses.fields(BD.Pack)}
    known = fields | {k for k, v in vars(BD.Pack).items() if callable(v)}
    book_, data = _pack_reads(DB), _pack_reads(BD)
    assert {"open_ok", "limit_open", "limit_up_open", "dead", "mark_cut", "mark_full", "tax_skip", "rets_until", "cut", "traded", "cand"} <= book_ <= known, book_ - known
    assert "live" not in book_                                                                 # 그날 종가까지 보는 표라 장부는 읽지 않는다
    assert {"rets", "blank", "off", "cols"} <= data <= known, data - known
    assert _pack_reads(BO) <= known

    class Seen(dict):
        def __getitem__(self, k):
            asked.add(k)
            return super().__getitem__(k)
    asked, pack = set(), us_pack({"TEST01": planted()})
    BO.table(Seen(pack.arrays()))
    assert asked == set(pack.arrays()) and asked <= fields                                     # breakout은 배열 사전으로 읽는다


def test_old_names_are_gone():
    assert not {"last", "end", "delist", "lock"} & {f.name for f in dataclasses.fields(BD.Pack)}
    for mod in (BD, DB):
        names = {x for n in ast.walk(ast.parse(inspect.getsource(mod))) for x in (getattr(n, "id", None), getattr(n, "attr", None), getattr(n, "name", None), getattr(n, "arg", None),
                                                                                  n.value if isinstance(n, ast.Constant) and isinstance(n.value, str) else None)}
        assert not {"_ends", "_after_end", "delist_zero", "delist", "FIELD_OLD"} & names, mod.__name__
    assert not hasattr(DB.Variant(), "delist_zero")
