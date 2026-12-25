"""추세선 돌파 매일 장부(Fable 설계 #808 Step 1): 체결 순서·칸·변형·한국 처리·무작위 맞수·고루 들기. 합성 시세·가짜 종목만, 인터넷·DB 없음."""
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


def of(res, asset, side=None, why=None):
    return [f for f in res["fills"] if f["asset"] == asset and side in (None, f["side"]) and why in (None, f["why"])]


# ---------------------------------------------------------------- 기준과의 관계

def test_no_signal_equals_bench():
    rng = np.random.default_rng(3)
    for idx, raw, start, end in ((US_IDX, us_raw, US_START, US_END), (KR_US_IDX, kr_raw, KR_START, KR_END)):
        kw = dict(spy_ret=pd.Series(rng.normal(0.0004, 0.01, len(idx)), index=idx), fx=pd.Series(1000 * np.cumprod(1 + rng.normal(0, 0.004, len(idx))), index=idx),
                  div=pd.Series(0.00007, index=idx))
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


def test_us_cut_symbol_is_liquidated():
    bars = {"TEST01": planted().cut(S + 5), "TEST02": planted(S + 1).drop(S + 6)}          # TEST02는 하루만 빠짐
    pack = us_pack(bars)
    res = go(pack)
    f, = of(res, "US_TEST01", "sell")
    assert (f["date"], f["price"], f["why"]) == (US_IDX[S + 5], pytest.approx(100.0), "끊긴 종목")
    assert pack.delist == {"US_TEST01": US_IDX[S + 4]} and pack.counts["끊긴 종목"] == 1
    assert [t["why"] for t in res["trades"]] == ["끊긴 종목", "구간 끝"]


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
    lock = kb().flat(K + 3, 98.0).bar(K + 2, o=85.0, h=85.0, l=85.0, c=85.0)                # 종일 하한가(−15%): 손절선을 지났지만 못 판다
    res = kgo(kr_pack({"900100": lock, **OTHER}))
    f, = of(res, "KS_900100", "sell")
    assert (f["date"], f["price"] * 96, f["why"]) == (KR_IDX[K + 3], pytest.approx(98.0), "손절")    # 다음 날 시가가 손절선 위여도 판다
    fall = kb().flat(K + 3, 98.0).bar(K + 2, o=85.0, h=86.0, l=85.0, c=85.0)                # 하한가로 끝났지만 값이 움직인 날은 팔 수 있다
    f, = of(kgo(kr_pack({"900100": fall, **OTHER})), "KS_900100", "sell")
    assert (f["date"], f["price"] * 96) == (KR_IDX[K + 2], pytest.approx(85.0))
    stopped = kb().halt(K + 2).flat(K + 3, 94.0)
    f, = of(kgo(kr_pack({"900100": stopped, **OTHER})), "KS_900100", "sell")
    assert (f["date"], f["price"] * 96, f["why"]) == (KR_IDX[K + 3], pytest.approx(94.0), "손절")


def test_kr_delist_last_close_and_zero_variant():
    pack = kr_pack({"900100": kb().bar(K + 4, h=101.0, c=101.0).cut(K + 5), **OTHER})
    res, zero = kgo(pack), kgo(pack, variant=DB.Variant(delist_zero=True))
    f, = of(res, "KS_900100", "sell")
    assert (f["date"], f["price"] * 96, f["why"]) == (KR_IDX[K + 5], pytest.approx(101.0), "끊긴 종목")
    z, = of(zero, "KS_900100", "sell")
    t, = zero["trades"]
    assert (z["date"], z["price"], z["krw"]) == (KR_IDX[K + 5], 0.0, 0.0) and t["pnl"] == pytest.approx(-t["paid"])
    assert res["liq"] - zero["liq"] == pytest.approx(f["krw"])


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
    plan = lambda p, n: go(p, "S", plan={S: [0.05] * n}, rng=np.random.default_rng(1))  # noqa: E731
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
    assert liq == pytest.approx(B.bench_window(pack.rets[["SPX"]], pack.fx, pack.div, US_START, US_END), rel=1e-12) and {t["ticker"] for t in tr} == {"SPX"}
    left = us_pack({"TEST01": Bars(US_IDX)}, spells=[M.Spell("TEST01", "1996-01-02", "2003-02-05")])      # 있던 후보가 없어지면 다 팔고 전부 SPX
    tr = []
    DB.equal_hold_window(left, US_START, US_END, costs=ZERO, trace=tr)
    assert [(t["date"], t["ticker"], t["side"], round(t["krw"])) for t in tr if t["date"] > US_START] == [
        (D("2003-03-03"), "US_TEST01", "sell", 5_000_000), (D("2003-03-03"), "SPX", "buy", 5_000_000)]


def test_equal_hold_kr_buys_two_days_later():
    r = pd.Series(0.0, index=KR_US_IDX)
    r.loc["2011-02-10"] = 0.2
    bars = {"900100": Bars(KR_IDX), "900110": Bars(KR_IDX).halt(KR_IDX.get_loc(D("2011-03-02")))}
    tr = []
    DB.equal_hold_window(kr_pack(bars, spy_ret=r), KR_START, KR_END, costs=ZERO, trace=tr)
    got = [(t["date"], t["ticker"], t["side"], round(t["krw"])) for t in tr if D("2011-02-01") < t["date"] < D("2011-03-31")]
    assert got == [(D("2011-03-01"), "SPX", "sell", 500_000), (D("2011-03-02"), "KS_900100", "buy", 250_000), (D("2011-03-03"), "KS_900110", "buy", 250_000)]
    assert {(t["date"], t["ticker"]) for t in tr if t["date"] < D("2011-02-01")} == {(KR_START, x) for x in ("SPX", "KS_900100", "KS_900110")}


def test_equal_hold_kr_waiting_money_shared_by_ratio():
    r = pd.Series(0.0, index=KR_US_IDX)
    r.loc["2011-02-10"] = 0.2
    tr = []
    DB.equal_hold_window(kr_pack({"900100": Bars(KR_IDX), "900110": Bars(KR_IDX)}, spy_ret=r, div=0.0004), KR_START, KR_END, costs=ZERO, trace=tr)
    one, two = [t["krw"] for t in tr if t["date"] == D("2011-03-02") and t["side"] == "buy"]
    assert one == pytest.approx(two, rel=1e-4)                                                        # 기다리는 동안 빠진 배당세를 살 몫대로 나눠 진다
    r.loc["2011-11-10"] = 49.0                                                              # 연말 세금이 크고, 거래정지로 못 산 대기 돈이 있음
    stuck = Bars(KR_IDX)
    for i in range(KR_IDX.get_loc(D("2011-12-02")), KR_IDX.get_loc(D("2012-01-06"))):
        stuck.halt(i)
    tr = []
    DB.equal_hold_window(kr_pack({"900100": Bars(KR_IDX), "900110": stuck}, spy_ret=r), KR_START, KR_END, costs=ZERO, trace=tr)
    assert {t["ticker"] for t in tr if t["date"] == D("2011-12-30")} == {"SPX", "KS_900100", "KS_900110"}      # 대기 돈으로 먼저 다 내지 않고 보유분도 비례로 판다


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
    assert (f["date"], f["price"] * 96, f["why"]) == (KR_IDX[K + 28], pytest.approx(97.0), "추세선")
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
        res = rival(pack, {S: [0.05] * 2, S + 1: [0.05] * 2}, k)
        assert len(res["trades"]) == len({t["asset"] for t in res["trades"]}) == 4 and res["skips"] == {}      # 이틀 연속 2개씩, 겹치지 않음
    bars["TEST10"].drop(S + 1)                                                              # 신호일에는 후보지만 다음 날 줄이 없음
    gone = us_pack(bars)
    assert 0 in gone.candidates(US_IDX[S])
    for k in range(6):
        res = rival(gone, {S: [0.05] * 4}, k)
        assert {t["asset"] for t in res["trades"]} == {"US_TEST11", "US_TEST12", "US_TEST13"} and res["skips"] == {"후보 모자람": 1}
        assert len(rival(gone, {S: [0.05] * 3}, k)["trades"]) == 3                          # 거래되는 3개로 매수 수를 지킨다


def test_equal_hold_kr_blocked_sale_waits():
    a, b = KR_IDX.get_loc(D("2011-03-01")), KR_IDX.get_loc(D("2011-03-02"))
    up2 = Bars(KR_IDX).flat(KR_IDX.get_loc(D("2011-02-15")), 192.0).halt(a).halt(b)         # 값이 두 배 → 3월 첫 체결일에 줄여야 하는데 이틀 거래정지
    tr = []
    DB.equal_hold_window(kr_pack({"900100": up2, "900110": Bars(KR_IDX)}), KR_START, KR_END, costs=ZERO, trace=tr)
    got = {(t["date"], t["ticker"], t["side"]) for t in tr if D("2011-02-20") < t["date"] < D("2011-03-20")}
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
