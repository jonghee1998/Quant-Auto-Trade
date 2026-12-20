"""구간 장부(docs/LAB.md 규칙 8): 3년 구간 하나를 묶음·방어·완충·손절·두 계좌 규칙으로 돈다.

체결·비용·세금은 household.Household/Book을 쓴다. 미국 자산 → 'foreign' 계좌, 한국 자산 → 'isa' 계좌.
결정은 그날 종가 자료로, 체결은 다음 거래일 종가. 구간 끝 날(과 다음 거래일이 끝 날인 날)에는 결정하지 않고 끝 날 liquidation만 한다.
외부 호출 없음 — 수익률·환율·배당수익률은 호출자가 넘긴다.
"""
from __future__ import annotations

import math
from typing import Callable

import numpy as np
import pandas as pd

from quant.lab.household import Book, Costs5, Household

from . import rules as R

SLEEVES = ("etf", "stock")


def sleeve_weights(n_e: int, n_s: int) -> tuple[float, float]:
    """(ETF 묶음, 주식 묶음) 비중. 둘 다 있으면 주식 = min(STOCK_CAP, n_s/(n_e+n_s)), 한쪽만이면 100%."""
    if n_e < 0 or n_s < 0 or n_e + n_s == 0:
        raise ValueError("칸이 하나도 없다")
    if n_s == 0:
        return 1.0, 0.0
    if n_e == 0:
        return 0.0, 1.0
    stock = min(R.STOCK_CAP, n_s / (n_e + n_s))
    return 1.0 - stock, stock


def _rank(scores: dict, stopped) -> list[str]:
    ok = [(a, s) for a, s in scores.items() if a != R.SPX and a not in stopped and s is not None and not (isinstance(s, float) and math.isnan(s))]
    return [a for a, _ in sorted(ok, key=lambda x: (-x[1], x[0]))]


def fill_slots(scores: dict, held: list, stopped, n: int, spx_score: float) -> list[str]:
    """한 묶음의 n칸을 채운다(순위는 묶음 안, SPX 문턱, 완충). held: 칸별 보유(없으면 None). 돌려주는 값: 칸별 자산.

    - 든 것은 자기 묶음 순위가 ceil(BUFFER × n) 안이고 점수가 SPX보다 높으면 그대로.
    - 나머지 칸은 점수가 SPX보다 높은 후보를 순위대로, 없으면 SPX. 점수가 모르면(NaN) SPX 문턱을 넘지 못한다.
    """
    if len(held) != n:
        raise ValueError("held 길이가 칸 수와 다르다")
    order = _rank(scores, stopped)
    limit = math.ceil(R.BUFFER * n)
    above = lambda a: bool(scores[a] > spx_score)  # noqa: E731  (NaN이면 False)
    keep: set[str] = set()
    out: list = [None] * n
    for i, h in enumerate(held):
        if h is not None and h != R.SPX and h in order[:limit] and above(h) and h not in keep:
            out[i] = h
            keep.add(h)
    fresh = [a for a in order if a not in keep and above(a)]
    empty = [i for i in range(n) if out[i] is None]
    k = min(len(empty), len(fresh))
    need_spx = len(empty) - k
    # 이미 SPX를 든 빈 칸은 SPX로 남을 몫만큼 앞에서부터 그대로 둔다(다시 매매하지 않음). 새 후보는 나머지 빈 칸에.
    spx_held = [i for i in empty if held[i] == R.SPX]
    other = [i for i in empty if held[i] != R.SPX]
    targets = other + spx_held[need_spx:]
    for i in empty:
        out[i] = R.SPX
    for i, a in zip(targets, fresh[:k]):
        out[i] = a
    return out


def annualized(liq: float) -> float:
    """연율 = (청산 세후 ÷ 투자금)^(1/구간 년수) − 1. 청산액이 0 이하면 −1."""
    r = liq / R.CAPITAL
    return float(r ** (1.0 / R.WINDOW_YEARS) - 1.0) if r > 0 else -1.0


def _div_frame(div_yield, assets, index):
    if div_yield is None:
        return None
    return pd.DataFrame({a: div_yield.reindex(index) for a in assets}, index=index)


def _check_window(rets: pd.DataFrame, start, end):
    idx = rets.index[(rets.index >= pd.Timestamp(start)) & (rets.index <= pd.Timestamp(end))]
    if len(idx) < 2:
        raise ValueError("구간이 너무 짧다")
    pos = rets.index.get_loc(idx[0])
    if pos < 1:
        raise ValueError("구간 첫날 전 거래일이 없다(첫날 매수는 전 거래일 점수로 정한다)")
    return idx, rets.index[pos - 1]


def _costs_for(fx, costs: Costs5) -> Costs5:
    return costs if fx is not None else Costs5(costs.fee, costs.slippage, 0.0)  # (11) 환율이 없으면 환전 비용 0


def _rate(fx, d) -> float:
    return 1.0 if fx is None else float(fx.loc[d])


def _year_last(idx) -> set:
    s = pd.Series(idx, index=idx)
    return set(s.groupby(idx.year).max())


def bench_window(rets: pd.DataFrame, fx, div_yield, start, end, *, costs: Costs5 = Costs5()) -> float:
    """기준: 'SPX'를 해외 계좌에서 구간 첫날 종가에 사서 끝까지 보유, 끝 날 청산 세후(원)."""
    idx, _ = _check_window(rets, start, end)
    prices = (1.0 + rets[[R.SPX]].fillna(0.0)).cumprod()
    hh = Household({"foreign": Book("foreign", cash=R.CAPITAL)}, frozenset(), _costs_for(fx, costs))
    b = hh.books["foreign"]
    dv = _div_frame(div_yield, [R.SPX], rets.index)
    ylast = _year_last(idx)
    for i, d in enumerate(idx):
        px, rate = prices.loc[d], _rate(fx, d)
        if i == 0:
            hh.buy(b, R.SPX, R.CAPITAL, px, rate, d)
            continue
        hh.dividends(b, prices.loc[idx[i - 1]], d, rate, dv)
        if d in ylast and i < len(idx) - 1:
            hh.year_end(b, px, rate, d)
    return float(hh.liquidation(b, px, rate))


class _Sim:
    def __init__(self, rets, fx, div_yield, idx, prev, kind_of, n_e, n_s, costs, fee_gap):
        self.idx, self.prev, self.fx, self.kind_of = idx, prev, fx, kind_of
        cols = list(rets.columns)
        if R.SPX not in cols:
            raise ValueError("rets에 SPX 열이 있어야 한다")
        self.kinds = {a: ((("us", "etf") if a == R.SPX else tuple(kind_of(a)))) for a in cols}
        r = rets.copy()
        for a in cols:  # (10) SPX가 아닌 그릇·ETF 몫에 보수 차이
            if a != R.SPX and self.kinds[a][1] == "etf":
                r[a] = r[a] - fee_gap / R.TRADING_DAYS
        self.prices = (1.0 + r.fillna(0.0)).cumprod()
        self.nan_ret = rets.isna()
        krw = frozenset(a for a in cols if self.kinds[a][0] == "kr")
        self.hh = Household({"foreign": Book("foreign"), "isa": Book("isa")}, krw, _costs_for(fx, costs))
        self.dv = _div_frame(div_yield, [a for a in cols if a not in krw], rets.index)
        we, ws = sleeve_weights(n_e, n_s)
        self.slots = [{"sleeve": "etf", "w": we / n_e} for _ in range(n_e)] + [{"sleeve": "stock", "w": ws / n_s} for _ in range(n_s)]
        for s in self.slots:
            s.update(asset=None, units=0.0, e_px=0.0, e_spx=0.0)
        self.last_scores: dict = {}
        self.stopped: set = set()
        self.transfers = {"count": 0, "amount": 0.0}
        self.stops: list = []

    # ---- 보조
    def book_name(self, a) -> str:
        return "foreign" if self.kinds[a][0] == "us" else "isa"

    def _sell_slot(self, s, px, rate, d) -> tuple[float, str]:
        a = s["asset"]
        b = self.hh.books[self.book_name(a)]
        total = sum(x["units"] for x in self.slots if x["asset"] == a)
        qty = b.q.get(a, 0.0) * s["units"] / total
        net = self.hh.sell(b, a, 0.0, px, rate, d, qty=qty)
        if self.kinds[a] == ("kr", "stock"):  # (10) 한국 주식 매도 거래세
            tx = qty * float(px[a]) * R.KR_SELL_TAX
            b.cash -= tx
            b.taxes += tx
            net -= tx
        s.update(asset=None, units=0.0)
        return net, b.kind

    def _buy_slot(self, s, a, amt, px, rate, d) -> None:
        if self.nan_ret.at[d, a]:
            raise ValueError(f"{a}의 {d.date()} 수익률이 비어 있어 살 수 없다")
        b = self.hh.books[self.book_name(a)]
        before = b.q.get(a, 0.0)
        self.hh.buy(b, a, amt, px, rate, d)
        s.update(asset=a, units=b.q.get(a, 0.0) - before, e_px=float(px[a]), e_spx=float(px[R.SPX]))

    def _move(self, src: str, dst: str, amt: float) -> None:
        """(9) 계좌 사이 돈 옮기기: 금액 제한 없이 하고 횟수·금액을 센다. ISA에서 빼면 원금부터 줄이고 ISA에 넣으면 더한다."""
        s, t = self.hh.books[src], self.hh.books[dst]
        s.cash -= amt
        t.cash += amt
        if src == "isa":
            s.contrib = max(0.0, s.contrib - amt)
        if dst == "isa":
            t.contrib += amt
        self.transfers["count"] += 1
        self.transfers["amount"] += amt

    def _apply(self, changes: dict, px, rate, d, kind: str = "rebal") -> list:
        """changes: {칸 번호: 새 자산}. 팔기 먼저, 그다음 사기(다른 계좌면 그날 돈을 옮김)."""
        got = {}
        for i in changes:
            if self.slots[i]["asset"] is not None:
                got[i] = self._sell_slot(self.slots[i], px, rate, d)
        out = []
        for i, a in changes.items():
            amt, src = got.get(i, (0.0, None))
            dst = self.book_name(a)
            if src is not None and src != dst:
                self._move(src, dst, amt)
            self._buy_slot(self.slots[i], a, amt, px, rate, d)
            out.append((i, a))
        return out

    def _sleeve_scores(self, sleeve):
        return {a: s for a, s in self.last_scores.items() if a != R.SPX and self.kinds.get(a, (None, None))[1] == sleeve}

    def _spx_score(self, scores):
        v = scores.get(R.SPX, float("nan"))
        return float("nan") if v is None else v

    def _stop_pick(self, i: int) -> str:
        s = self.slots[i]
        sc = self._sleeve_scores(s["sleeve"])
        spx = self._spx_score(self.last_scores)
        held = {x["asset"] for j, x in enumerate(self.slots) if j != i and x["sleeve"] == s["sleeve"]}
        for a in _rank(sc, self.stopped):
            if a not in held and bool(sc[a] > spx):
                return a
        return R.SPX

    def _decide_targets(self, scores: dict, stopped_now: set) -> dict:
        self.last_scores = dict(scores)
        spx = self._spx_score(scores)
        changes = {}
        for sleeve in SLEEVES:
            ids = [i for i, s in enumerate(self.slots) if s["sleeve"] == sleeve]
            if not ids:
                continue
            sc = self._sleeve_scores(sleeve)
            new = fill_slots(sc, [self.slots[i]["asset"] for i in ids], stopped_now, len(ids), spx)
            for i, a in zip(ids, new):
                if self.slots[i]["asset"] != a:
                    changes[i] = a
        return changes

    def nav(self, px, rate) -> float:
        R_ = self.hh.R(rate)
        return float(sum(b.value(px, R_) for b in self.hh.books.values()))

    def stop_hits(self, px) -> list[int]:
        hits = []
        for i, s in enumerate(self.slots):
            a = s["asset"]
            if a is None or a == R.SPX:  # SPX 칸은 손절하지 않는다
                continue
            rel = (float(px[a]) / s["e_px"] - 1.0) - (float(px[R.SPX]) / s["e_spx"] - 1.0)
            if rel < R.STOP_REL:
                hits.append(i)
        return hits


def run_window(rets: pd.DataFrame, fx, div_yield, start, end, decide: Callable, n_e: int, n_s: int, rebal: str,
               kind_of: Callable, *, costs: Costs5 = Costs5(), fee_gap: float = R.FEE_GAP) -> dict:
    """구간 하나. rets: 날짜×자산 일 수익(총수익, 'SPX' 열 필수). fx: 날짜별 원/달러 Series 또는 None(2000년 전: 환율 1·환전 0).
    div_yield: 날짜별 시장 배당수익률 Series 또는 None. decide(d) → {자산: 점수}(SPX 포함). kind_of(자산) → ('us'|'kr', 'etf'|'stock').
    돌려주는 값: liq(청산 세후 원)·nav·trades·transfers·stops·isa_contrib·decide_days."""
    if rebal not in R.REBAL:
        raise ValueError("rebal은 'M' 또는 'Q'")
    idx, prev = _check_window(rets, start, end)
    sim = _Sim(rets, fx, div_yield, idx, prev, kind_of, n_e, n_s, costs, fee_gap)
    hh, n = sim.hh, len(idx)
    s = pd.Series(idx, index=idx)
    mlast = set(s.groupby([idx.year, idx.month]).max())
    rdays = {d for d in mlast if rebal == "M" or d.month in R.QUARTER_MONTHS}
    ylast = _year_last(idx)
    decide_days: list = []
    nav, pending, pending_stops, rebal_stops = [], None, [], []

    for i, d in enumerate(idx):
        px, rate = sim.prices.loc[d], _rate(fx, d)
        if i == 0:  # 첫 매수는 전 거래일 점수로 정하고 첫날 종가에 산다
            decide_days.append(prev)
            changes = sim._decide_targets(decide(prev), set())
            for j, a in changes.items():
                amt = R.CAPITAL * sim.slots[j]["w"]
                b = hh.books[sim.book_name(a)]
                b.cash += amt
                if b.kind == "isa":
                    b.contrib += amt
                sim._buy_slot(sim.slots[j], a, amt, px, rate, d)
        else:
            pv = sim.prices.loc[idx[i - 1]]
            for b in hh.books.values():
                hh.dividends(b, pv, d, rate, sim.dv)
            if pending is not None:  # 어제 정한 교체를 오늘 종가에
                sim._apply(pending, px, rate, d)
                for j, old in rebal_stops:  # 교체일에 손절 조건이 걸린 칸도 stops에 보고
                    sim.stops.append({"decided": idx[i - 1], "executed": d, "slot": j, "sold": old, "bought": pending.get(j)})
                pending, rebal_stops = None, []
            for j in pending_stops:  # 어제 정한 손절을 오늘 종가에(대체는 마지막 교체일 점수)
                a = sim._stop_pick(j)
                old = sim.slots[j]["asset"]
                sim._apply({j: a}, px, rate, d)
                sim.stops.append({"decided": idx[i - 1], "executed": d, "slot": j, "sold": old, "bought": a})
            pending_stops = []
            if i < n - 2:  # 체결일(다음 거래일)이 끝 날이면 결정하지 않는다 — 끝 날은 liquidation만
                hits = sim.stop_hits(px)
                if d in rdays:
                    decide_days.append(d)
                    now = {sim.slots[j]["asset"] for j in hits}
                    pending = sim._decide_targets(decide(d), now) or None
                    sim.stopped = set(now)  # 교체일에 손절된 것도 다음 교체일까지 다시 안 산다
                    rebal_stops = [(j, sim.slots[j]["asset"]) for j in hits]
                else:
                    for j in hits:
                        sim.stopped.add(sim.slots[j]["asset"])
                    pending_stops = hits
            if d in ylast and i < n - 1:  # 끝 날에는 year_end를 부르지 않는다(공제 두 번 방지)
                for b in hh.books.values():
                    hh.year_end(b, px, rate, d)
        nav.append(sim.nav(px, rate))

    isa = hh.books["isa"]
    contrib = isa.contrib
    for a, q in isa.q.items():  # 끝 날 한국 주식 거래세(ISA 정산 전에 현금에서 뺀다)
        if sim.kinds[a] == ("kr", "stock"):
            isa.cash -= q * float(px[a]) * R.KR_SELL_TAX
    liq = float(sum(hh.liquidation(b, px, rate) for b in hh.books.values()))
    return {"liq": liq, "nav": pd.Series(nav, index=idx), "trades": len(hh.trades), "transfers": dict(sim.transfers),
            "stops": list(sim.stops), "isa_contrib": contrib, "decide_days": decide_days, "ann": annualized(liq),
            "trade_log": list(hh.trades)}
