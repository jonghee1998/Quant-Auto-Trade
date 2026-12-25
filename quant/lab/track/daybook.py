"""매일 신호용 구간 장부(Fable 설계 #808): 3년 구간 하나를 일반 계좌 하나로 굴린다. 체결 순서·읽기 (가)~(하)는 docs/LAB.md '규칙 8 보강: 추세선 돌파 장부'와
docs/LAB_FORECAST.md에 고정했다. 세금·비용·연말 정산·청산은 book._Acct 그대로(여기서 새로 정하지 않는다).

- run_days: 판 P·PA·PB·H·S와 변형(Variant), 무작위 맞수(plan). equal_hold_window: 후보 고루 들기. leader_decide: W 판의 decide(book.run_window에 넣음).
- 하루에 든 종목(최대 10개)과 그날 신호만 본다(날마다 전체 종목 표를 만들지 않는다).
- 결과의 trades·fills에는 자산 이름(asset)이 있다 — 메모리 안에서만 쓰고 공개 산출물에 옮기지 않는다.
- 주문 코드가 아니다: 과거 자료 계산만 한다.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

import numpy as np
import pandas as pd

from quant.dl import members as M
from quant.lab.household import Costs5
from quant.lab.track import book as B
from quant.lab.track import breakout as BO
from quant.lab.track import rules as R

SPX = R.SPX
SLOTS = 10                      # 칸 수
STAKE = 0.05                    # 종목 하나 = 신호일 종가 기준 순자산의 5%
CAP = 0.5                       # 주식 합계 상한
POST_RISK, POST_MAX = 0.01, 0.10     # 게시물 크기 판: 거래당 위험 1%, 종목당 10%
SEED, N_RANDOM = 808, 200       # 무작위 맞수의 씨앗·개수
DUST = 1e-6                     # 원 단위 끝자리

FULL, HELD, LIMIT, LAST_DAY = "빈 칸 없음", "이미 보유", "한도", "구간 끝"
CLOSED, ASKED, UNDER_CLOSE, NO_CASH, FEW = "미국 휴장", "정한 건너뜀", "종가가 손절선 이하", "돈 없음", "후보 모자람"


@dataclass(frozen=True)
class Variant:
    """보고만 변형(기본값은 모두 꺼짐). skip = {(매수일, 자산 이름)}: 그 매수만 하지 않는다(다음 순위로 채우지 않음)."""
    cash: bool = False              # 안 산 돈을 SPX 대신 원화 현금으로(미국 주식은 원화↔달러 환전 비용을 낸다)
    cost_mult: float = 1.0
    at_close: bool = False          # 시가 대신 그날 종가에 산다(건너뜀은 시가로 판단, 장중 주문은 다음 날부터)
    fx_swap: bool = False           # (미국) 갈아탈 때 환전 비용을 넣음
    delist_zero: bool = False       # 끊긴 종목을 마지막 종가 대신 0으로
    post_size: bool = False         # 게시물 크기: min(순자산 1% ÷ 손절폭, 순자산 10%, 한도까지 남은 몫)
    skip: frozenset = frozenset()


class _Yield:
    """_Acct.dividends가 읽는 모양(index·columns·at)의 일 배당률. i는 오늘의 구간 날 번호."""

    class _All:
        def __contains__(self, d):
            return True

    def __init__(self, cols, arr):
        self.index, self.columns, self.arr, self.i, self.at = self._All(), {c: j for j, c in enumerate(cols)}, arr, 0, self

    def __getitem__(self, key):
        return float(self.arr[self.i, self.columns[key[1]]])


@dataclass
class _Pos:
    j: int
    col: str
    sig: int                    # 신호일·매수일(그 시장 달력 번호)
    buy: int
    entry: float
    stop: float
    target: float | None
    width: float
    paid: float
    got: float = 0.0
    sold: float = 0.0           # 판 수량
    value: float = 0.0          # Σ 판 수량 × 판 값(수정 가격)
    armed: int = -1             # 목표에 닿은 날(-1 = 아직)
    exit: str | None = None     # 다음 가능한 날 시가에 전량 팔 이유


class _Run:
    def __init__(self, pack, table, start, end, knobs, variant, costs, plan, rng):
        start, end = pd.Timestamp(start), pd.Timestamp(end)
        idx = pack.rets.index
        if start not in idx or end not in idx or start >= end:
            raise ValueError("구간 시작·끝이 미국 거래일이 아니다")
        self.p, self.t, self.k, self.v, self.plan, self.rng = pack, table, knobs, variant, plan, rng
        self.us = pack.market == "us"
        self.W = W = idx[(idx >= start) & (idx <= end)]
        r = pack.rets[SPX].loc[W].to_numpy(dtype=float).copy()
        if not np.isfinite(r).all():
            raise ValueError("SPX 수익률이 없는 날이 있다 — 모름은 실패")
        r[0] = 0.0
        self.spx = np.cumprod(1.0 + r)                          # 구간 첫날 1
        self.rate = pack.fx.reindex(W).to_numpy(dtype=float)
        if not (np.isfinite(self.rate) & (self.rate > 0)).all():
            raise ValueError("구간 안에 환율이 없거나 0 이하인 날이 있다")
        self.a = B._Acct(pack.kinds, (costs or Costs5()).scaled(variant.cost_mult))
        self.b = self.a.b
        self.swap = self.us and not variant.fx_swap and not variant.cash       # 달러 자산끼리 갈아타기: 환전 비용 없음
        cols = [SPX, *pack.cols] if self.us else [SPX]
        self.y = _Yield(cols, pack.div[cols].loc[W].to_numpy(dtype=float))
        self.yl = {i for i in range(len(W) - 1) if W[i].year != W[i + 1].year}
        self.gate = pack.gate
        self.sig = table.hit & pack.cand                      # 신호일에 후보였던 종목만(읽기 (마)) — Table.hit는 후보를 거르지 않는다
        self.row = {SPX: float(self.spx[0])}
        self.rt = float(self.rate[0])
        self.pos: list[_Pos] = []
        self.orders: list[dict] = []
        self.pool = 0.0                                         # 주식을 판 돈·되돌릴 돈(다음 미국 종가에 SPX로)
        self.trades, self.fills, self.nav, self.weight = [], [], [], []
        self.skips, self.signals = Counter(), 0

    # ---- 매매
    def _log(self, d, asset, side, price, qty, krw, why):
        self.fills.append({"date": d, "asset": asset, "side": side, "price": float(price), "qty": float(qty), "krw": float(krw), "why": why})

    def _spx_sell(self, amt, price, rt, d, why) -> float:
        q0 = self.b.q.get(SPX, 0.0)
        got = self.a.sell(SPX, {SPX: price}, rt, d, amt=amt, no_fx=self.swap)
        if got:
            self._log(d, SPX, "sell", price, q0 - self.b.q.get(SPX, 0.0), got, why)
        return got

    def _spx_buy(self, amt, price, rt, d, why, no_fx) -> None:
        q0, c0 = self.b.q.get(SPX, 0.0), self.b.cash
        self.a.buy(SPX, amt, {SPX: price}, rt, d, no_fx=no_fx)
        if self.b.cash != c0:
            self._log(d, SPX, "buy", price, self.b.q.get(SPX, 0.0) - q0, c0 - self.b.cash, why)

    def _buy(self, o, t, d, rt, price, stop, amt) -> None:
        """받은 돈 amt로 산다(지금 현금 안에서)."""
        col, c0 = self.p.cols[o["j"]], self.b.cash
        self.a.buy(col, amt, {col: price}, rt, d, no_fx=self.swap)
        q = self.b.q.get(col, 0.0)
        if q <= 0:
            self.skips[NO_CASH] += 1
            return
        self.pos.append(_Pos(o["j"], col, o["sig"], t, price, stop, price + self.k.target * (price - stop), (price - stop) / price, c0 - self.b.cash))
        self.row[col] = price
        self._log(d, col, "buy", price, q, c0 - self.b.cash, "매수")

    def _sell(self, x: _Pos, price, t, d, rt, why, part=1.0) -> None:
        q0 = self.b.q[x.col]
        got = self.a.sell(x.col, {x.col: price}, rt, d, qty=None if part >= 1.0 else q0 * part, no_fx=self.swap)
        q = q0 - self.b.q.get(x.col, 0.0)
        self._sold(x, q, price, got)
        self.pool += got
        self._log(d, x.col, "sell", price, q, got, why)
        if x.col not in self.b.q:
            self._close(x, t, d, why)

    @staticmethod
    def _sold(x, q, price, got):
        x.sold, x.value, x.got = x.sold + q, x.value + q * price, x.got + got

    def _close(self, x, t, d, why) -> None:
        risk = x.entry - x.stop
        cal = self.p.cal
        self.trades.append({"asset": x.col, "signal": cal[x.sig], "buy": cal[x.buy], "target": cal[x.armed] if x.armed >= 0 else None, "sell": d, "R": risk,
                            "width": x.width, "pnl_r": (x.value / x.sold - x.entry) / risk, "paid": x.paid, "got": x.got, "pnl": x.got - x.paid,
                            "win": x.got > x.paid, "days": t - x.buy, "why": why})
        self.pos.remove(x)
        self.row.pop(x.col, None)

    # ---- 하루의 조각
    def _price(self, t, j) -> float:
        """평가값: 마지막 종가(−100% 판에서 끊긴 뒤는 0)."""
        e = self.p.end[j]
        return 0.0 if self.v.delist_zero and 0 <= e < t else float(self.p.last[t, j])

    def _mark(self, t) -> None:
        for x in self.pos:
            self.row[x.col] = self._price(t, x.j)

    def _fill(self, x: _Pos, t):
        """오늘의 장중 주문. 못 파는 날이면 None(종일 하한가에 손절선을 지났으면 다음 가능한 날 시가 매도로 남긴다)."""
        p, j = self.p, x.j
        if not p.live[t, j]:
            return None
        stop = x.entry if 0 <= x.armed < t else x.stop                              # 매수가 손절선은 목표에 닿은 다음 날부터
        got = BO.day_fill(p.o[t, j], p.h[t, j], p.l[t, j], stop, None if x.armed >= 0 else x.target)
        if p.lock[t, j]:
            if got and got[0] == BO.STOP and x.exit is None:
                x.exit = BO.STOP
            return None
        return got

    def _apply(self, x: _Pos, got, t, d, rt) -> None:
        kind, price, _ = got
        if kind == BO.STOP:
            self._sell(x, price, t, d, rt, BO.STOP)
            return
        x.armed = t
        if self.k.sell > 0:
            self._sell(x, price, t, d, rt, BO.TARGET, self.k.sell)

    def _open(self, t, d, rt) -> list:
        """시가: 끊긴 종목 청산 → 남겨 둔 전량 매도 → 갭 손절·갭 목표. 장중에 낼 것은 (종목, 체결) 목록으로 돌려준다."""
        p, later = self.p, []
        for x in list(self.pos):
            if 0 <= p.end[x.j] < t:
                self._sell(x, self._price(t, x.j), t, d, rt, "끊긴 종목")
            elif x.exit is not None:
                if p.live[t, x.j] and not p.lock[t, x.j]:
                    self._sell(x, float(p.o[t, x.j]), t, d, rt, x.exit)
            else:
                got = self._fill(x, t)
                if got and got[2] == BO.AT_OPEN:
                    self._apply(x, got, t, d, rt)
                elif got:
                    later.append((x, got))
        return later

    def _intraday(self, later, t, d, rt) -> None:
        for x, got in later:
            self._apply(x, got, t, d, rt)
        if not self.v.at_close:
            for x in [x for x in self.pos if x.buy == t]:                         # 오늘 시가에 산 것도 오늘 장중 주문을 낸다
                got = self._fill(x, t)
                if got:
                    self._apply(x, got, t, d, rt)

    def _terms(self, o, t):
        """체결일 t의 (산 값, 손절선) 또는 (None, 건너뛴 이유)."""
        p, j = self.p, o["j"]
        op = float(p.o[t, j])
        if o["width"] is not None:                                                # 무작위 맞수: 갭·손절폭을 다시 보지 않는다
            return (op, op * (1.0 - o["width"])) if p.live[t, j] else (None, BO.NO_TRADE)
        why = BO.skip_reason(op, o["ref"], o["stop"], bool(p.live[t, j]))
        if why:
            return None, why
        if not self.v.at_close:
            return op, o["stop"]
        c = float(p.c[t, j])
        return (c, o["stop"]) if BO._gt(c, o["stop"]) else (None, UNDER_CLOSE)

    def _trend(self, t) -> None:
        for x in self.pos:
            if x.armed >= 0 and x.exit is None and self.p.traded[t, x.j] and BO.line_broken(self.p.c[t, x.j], self.t.up[t, x.j]):
                x.exit = "추세선"

    def _judge(self, t) -> list:
        """신호일 종가의 판단 → 새 주문 목록(순서대로). 빈 칸은 지금 든 종목 수로 세고, 금액은 지금 순자산으로 정한다."""
        p, v = self.p, self.v
        held = {x.j for x in self.pos}
        nxt = t + 1 if t + 1 < len(p.cal) and p.cal[t + 1] < self.W[-1] else None        # 체결일(구간 끝 날 이후면 없음)
        if self.plan is not None:
            picks = self._rival(t, nxt, held)
        else:
            js = [int(j) for j in np.flatnonzero(self.sig[t])]
            if self.k.near is not None:
                js = [j for j in js if BO.near_high(self.t, p.c, t, j, self.k.near)]
            if self.k.gate and not self.gate[t]:
                js = []
            self.signals += len(js)
            fresh = [j for j in js if j not in held]
            self.skips[HELD] += len(js) - len(fresh)
            if nxt is None:
                self.skips[LAST_DAY] += len(fresh)
                return []
            fresh.sort(key=lambda j: (-float(self.t.ratio[t, j]), M.key(p.codes[j]), p.codes[j]))
            free = max(0, SLOTS - len(held))
            self.skips[FULL] += max(0, len(fresh) - free)
            picks = [(j, None) for j in fresh[:free]]
        if not picks:
            return []
        if not self.us and not v.cash:                                            # 한국: 두 거래일 사이에 미국 종가가 있어야 SPX를 미리 팔 수 있다
            u = int(self.W.searchsorted(p.cal[t], side="left"))
            if u >= len(self.W) or self.W[u] >= p.cal[nxt]:
                self.skips[CLOSED] += len(picks)
                return []
        nav = self.a.nav(self.row, self.rt)
        room = CAP * nav - sum(self.a.val(x.col, self.row, self.rt) * self.b.q[x.col] for x in self.pos)
        out = []
        for j, width in picks:
            if (p.cal[nxt], p.cols[j]) in v.skip:
                self.skips[ASKED] += 1
                continue
            ref, stop = float(p.c[t, j]), float(p.l[t, j])
            amt = min(nav * STAKE, room)
            if v.post_size:
                amt = min(nav * POST_RISK / ((ref - stop) / ref), nav * POST_MAX, room)
            if amt <= DUST:
                self.skips[LIMIT] += 1
                continue
            room -= amt
            out.append({"j": j, "sig": t, "due": nxt, "amt": amt, "ref": ref, "stop": stop, "width": width, "funded": v.cash})
        return out

    def _rival(self, t, nxt, held) -> list:
        """무작위 맞수: 진짜 판이 산 신호일마다 같은 수를, 그날 후보 가운데 안 들고 있고 체결일 시가에 거래되는 종목에서 고른다. 손절폭은 그날 것을 섞어 쓴다."""
        widths = self.plan.get(t)
        if not widths or nxt is None:
            return []
        widths = [widths[i] for i in self.rng.permutation(len(widths))]
        free = max(0, SLOTS - len(held))
        self.skips[FULL] += max(0, len(widths) - free)
        pool = [int(j) for j in np.flatnonzero(self.p.cand[t] & self.p.live[nxt]) if int(j) not in held]
        n = min(free, len(widths))
        self.skips[FEW] += max(0, n - len(pool))
        n = min(n, len(pool))
        self.signals += len(widths)
        return list(zip([int(j) for j in self.rng.choice(pool, size=n, replace=False)], widths)) if n else []

    # ---- 끝맺음
    def _year_end(self, rt, d, waits=()) -> None:
        """연말 정산. 세금을 내려고 보유분을 비례로 판 것도 그 거래의 매도로 센다."""
        before, n = dict(self.b.q), len(self.a.hh.trades)
        self.a.year_end(self.row, rt, d, waits)
        paid = Counter()
        for s in self.a.hh.trades[n:]:
            paid[s["ticker"]] += s["krw"]
        for x in self.pos:
            q = before[x.col] - self.b.q[x.col]
            if q > 0:
                got = paid[x.col] * (1.0 if self.us else 1.0 - R.KR_SELL_TAX)
                self._sold(x, q, self.row[x.col], got)
                self._log(d, x.col, "sell", self.row[x.col], q, got, "연말 세금")
        if paid[SPX]:
            self._log(d, SPX, "sell", self.row[SPX], before[SPX] - self.b.q.get(SPX, 0.0), paid[SPX], "연말 세금")

    def _note(self, rt) -> None:
        nav = self.a.nav(self.row, rt)
        self.nav.append(nav)
        self.weight.append(sum(self.a.val(x.col, self.row, rt) * self.b.q[x.col] for x in self.pos) / nav if nav > 0 else 0.0)

    def _finish(self, t, rt) -> dict:
        d = self.W[-1]
        liq = self.a.liquidation(self.row, rt, d)
        for x in list(self.pos):
            q, price = self.b.q[x.col], self.row[x.col]
            got = self.a._net(x.col, q, self.row, rt) * (1.0 if self.us else 1.0 - R.KR_SELL_TAX)
            self._sold(x, q, price, got)
            self._log(d, x.col, "sell", price, q, got, LAST_DAY)
            self._close(x, t, d, LAST_DAY)
        return {"liq": liq, "nav": pd.Series(self.nav, index=self.W), "trades": self.trades, "fills": self.fills, "signals": self.signals,
                "skips": {k: n for k, n in self.skips.items() if n}, "stock_weight": float(np.mean(self.weight)), "taxes_by_class": dict(self.a.tax),
                "taxes_by_kind": dict(self.a.tax_kind), "costs_by_kind": dict(self.a.cost_kind)}

    # ---- 미국: 배당세 → 시가 → 장중 → 종가(SPX 매수) → 판단 → 연말 정산 → 순자산
    def run_us(self) -> dict:
        p, W, v = self.p, self.W, self.v
        t0 = p.pos(W[0])
        if t0 + len(W) > len(p.cal) or not p.cal[t0:t0 + len(W)].equals(W):
            raise ValueError("구간이 종목 자료의 달력과 맞지 않는다")
        if not v.cash:
            self._spx_buy(R.CAPITAL, self.row[SPX], self.rt, W[0], "첫날", False)
        orders = self._judge(t0)
        self._note(self.rt)
        for i in range(1, len(W)):
            t, d, rt = t0 + i, W[i], float(self.rate[i])
            self.y.i = i
            self.a.dividends(self.row, d, rt, self.y)
            if i == len(W) - 1:
                self.row[SPX] = float(self.spx[i])
                self._mark(t)
                self._note(rt)
                return self._finish(t, rt)
            level = float(self.spx[i])
            later = self._open(t, d, rt)
            if not v.at_close:
                self._enter_us(orders, t, d, rt, level * float(p.spx_open.iloc[t]))
            self._intraday(later, t, d, rt)
            if v.at_close:
                self._enter_us(orders, t, d, rt, level)
            if self.pool > 0 and not v.cash:
                self._spx_buy(self.pool, level, rt, d, "주식 판 돈", self.swap)
            self.pool = 0.0
            self.row[SPX], self.rt = level, rt
            self._mark(t)
            orders = self._judge(t)
            self._trend(t)
            if i in self.yl:
                self._year_end(rt, d)
            self._note(rt)
        raise AssertionError("닿지 않음")

    def _enter_us(self, orders, t, d, rt, spx_price) -> None:
        """새 매수: 고른 순서대로 한 종목씩, SPX를 매수 금액(평가액)만큼 팔고 받은 돈으로 산다. 건너뛰면 SPX도 팔지 않는다."""
        for o in orders:
            price, stop = self._terms(o, t)
            if price is None:
                self.skips[stop] += 1
                continue
            if not (np.isfinite(spx_price) and spx_price > 0):
                raise ValueError("SPX 시가를 모르는 날에 매수가 있다 — 모름은 실패")
            got = o["amt"] if self.v.cash else self._spx_sell(o["amt"], spx_price, rt, d, "주식 살 돈")
            self._buy(o, t, d, rt, price, stop, got)

    # ---- 한국: 같은 날짜면 한국 시가·장중·종가가 먼저, 그날 밤 미국 종가가 나중
    def run_kr(self) -> dict:
        p, W = self.p, self.W
        t = int(p.cal.searchsorted(W[0], side="left"))
        for i, d in enumerate(W):
            while t < len(p.cal) and p.cal[t] <= d:
                if p.cal[t] < W[-1]:
                    self._korea(t, p.cal[t])
                else:
                    self._mark(t)                                                 # 구간 끝 날: 값만 새로 하고 청산은 아래에서
                t += 1
            self._america(i, d)
        return self._finish(max(t - 1, 0), self.rt)

    def _waits(self) -> float:
        return sum(o["amt"] for o in self.orders if o["funded"])

    def _korea(self, t, d) -> None:
        later = self._open(t, d, self.rt)
        due, self.orders = self.orders, []
        if not self.v.at_close:
            self._enter_kr(due, t, d)
        self._intraday(later, t, d, self.rt)
        if self.v.at_close:
            self._enter_kr(due, t, d)
        self._mark(t)
        self.orders = self._judge(t)                                              # 순자산의 SPX·환율은 어젯밤(날짜 < d) 미국 종가 값
        self._trend(t)

    def _enter_kr(self, due, t, d) -> None:
        for m, o in enumerate(due):
            price, stop = self._terms(o, t)
            if price is None:
                self.skips[stop] += 1
                self.pool += o["amt"]                                             # 미리 판 돈은 다음 미국 종가에 SPX로 되돌린다
                continue
            rest = sum(x["amt"] for x in due[m + 1:]) if not self.v.cash else 0.0      # 다른 신호의 대기 돈은 쓰지 않는다
            self._buy(o, t, d, self.rt, price, stop, min(o["amt"], self.b.cash - rest))

    def _america(self, i, d) -> None:
        rt, level = float(self.rate[i]), float(self.spx[i])
        if i:
            self.y.i = i
            self.a.dividends(self.row, d, rt, self.y)
        self.row[SPX], self.rt = level, rt
        if i == len(self.W) - 1:
            self._note(rt)
            return
        if not self.v.cash:
            if i == 0:                                                            # 첫날 신호 몫은 SPX를 사지 않고 남긴다
                for o in self.orders:
                    o["funded"] = True
                self._spx_buy(R.CAPITAL - self._waits(), level, rt, d, "첫날", False)
            else:
                for o in self.orders:
                    if not o["funded"]:
                        o["amt"], o["funded"] = self._spx_sell(o["amt"], level, rt, d, "주식 살 돈"), True
                if self.pool > 0:
                    self._spx_buy(min(self.pool, self.b.cash - self._waits()), level, rt, d, "주식 판 돈", False)
        self.pool = 0.0
        if i in self.yl:
            self._year_end(rt, d, [] if self.v.cash else self.orders)
        self._note(rt)


def run_days(pack, table, start, end, knobs=BO.PLATES["S"], *, variant: Variant = Variant(), costs: Costs5 | None = None, plan: dict | None = None, rng=None) -> dict:
    """구간 하나. table = breakout.table(pack.arrays(), n=knobs.n, mult=knobs.mult). plan·rng는 무작위 맞수용(run_random을 쓴다).
    → liq(끝 날 청산 세후 원화)·nav·trades(거래 하나 = 매수부터 전량이 없어질 때까지)·fills·signals·skips(이유별 건수)·stock_weight(평균 주식 비중)·종류별 세금·비용."""
    run = _Run(pack, table, start, end, knobs, variant, costs, plan, rng)
    return run.run_us() if run.us else run.run_kr()


# ---------------------------------------------------------------- 비교 장치(장부 줄·시도 수에 넣지 않음)

def random_plan(pack, real: dict) -> dict:
    """진짜 판이 산 신호일(시장 달력 번호) → 그날 매수들의 손절폭(시가 대비) 목록."""
    out: dict[int, list] = {}
    for x in sorted(real["trades"], key=lambda x: (x["buy"], x["asset"])):
        out.setdefault(pack.pos(x["signal"]), []).append(x["width"])
    return out


def run_random(pack, table, start, end, real: dict, k: int, knobs=BO.PLATES["S"], *, costs: Costs5 | None = None) -> dict:
    """무작위 맞수 k번째(씨앗 고정). real = 같은 구간의 진짜 판 결과. 매도 규칙·칸·금액은 진짜 판과 같다."""
    rng = np.random.default_rng([SEED, pd.Timestamp(start).year, int(k)])
    return run_days(pack, table, start, end, knobs, costs=costs, plan=random_plan(pack, real), rng=rng)


def leader_decide(pack, table):
    """W_M·W_Q의 decide(d): 후보 가운데 63거래일 안에 P 신호가 있었고 그 신호일 종가 이상인 종목의 점수(종가 ÷ 252거래일 최고 고가), SPX 0."""
    sig = table.hit & pack.cand

    def decide(d):
        i = pack.pos(d)
        got = BO.leader_scores(table, pack.c, sig, i, pack.w_candidates(d)) if i >= 0 else {}
        return {SPX: 0.0, **{pack.cols[j]: s for j, s in got.items()}}
    return decide


def equal_hold_window(pack, start, end, *, costs: Costs5 | None = None, trace: list | None = None) -> float:
    """후보 고루 들기: 달 마지막 미국 거래일의 후보 N개를 50%/N씩, 나머지는 SPX(후보 0개면 전부 SPX). 달마다 다시 맞추고 손절은 없다.
    체결 시각은 W 판과 같다: 팔기·SPX 사기는 다음 거래일 종가, SPX를 팔아 한국 주식을 살 때는 그 다음 거래일. 못 사고파는 날은 미룬다.
    구간 첫날은 전 거래일 후보로 첫날 종가에 산다. 미국은 갈아탈 때 환전 비용을 넣지 않는다(첫날 매수·끝 청산·연말 세금 매도는 냄). 청산 세후 원화를 준다."""
    W, px, rate, kinds, costs, prior = B._setup(pack.rets, pack.fx, start, end, pack.kind_of, costs, 0.0)
    acct = B._Acct(kinds, costs)
    b, us, n = acct.b, pack.market == "us", len(W)
    cols, val, rates = list(px.columns), px.to_numpy(dtype=float), rate.to_numpy(dtype=float)
    can = {s: pack.tradable[s].reindex(W).to_numpy(bool) for s in ("buy", "sell")}
    at = {c: j for j, c in enumerate(pack.cols)}
    y = _Yield(list(pack.div.columns), pack.div.loc[W].to_numpy(dtype=float))
    rebal, yl = B._rebal_days(W, "M"), B._year_last(W)
    ok = lambda a, i, side: a == SPX or bool(can[side][i, at[a]])  # noqa: E731

    def target(d):
        js = pack.candidates(d)
        return {SPX: 1.0 - CAP, **{pack.cols[j]: CAP / len(js) for j in js}} if js else {SPX: 1.0}

    def execute(i, row, rt):
        """팔 것·살 것과 살 몫은 처음 실행하는 날 정한다. 대기 돈(amt)은 실제로 든 현금만이고, 판 돈이 들어오는 날 살 몫대로 나눈다(#701 고루 들기와 같음)."""
        nonlocal plan
        if plan is None or i < plan["due"]:
            return
        d, tw, swap = W[i], plan["tw"], us and i > 0
        if plan["sells"] is None:
            nav = acct.nav(row, rt)
            gap = {a: tw.get(a, 0.0) * nav - (acct.val(a, row, rt) * b.q[a] if a in b.q else 0.0) for a in {*tw, *b.q}}
            plan["sells"] = {a for a, g in gap.items() if g < -DUST}
            gap = {a: g for a, g in gap.items() if g > DUST}
            tot = sum(gap.values())
            plan["buys"] = {a: {"share": gap[a] / tot, "amt": 0.0} for a in sorted(gap)}
        for a in sorted(plan["sells"]):
            if not ok(a, i, "sell"):
                continue
            plan["sells"].discard(a)
            over = acct.val(a, row, rt) * b.q.get(a, 0.0) - tw.get(a, 0.0) * acct.nav(row, rt)
            if a in b.q:                                                           # 막힌 동안 값이 내려 넘치지 않으면(over <= 0) sell이 아무것도 팔지 않는다
                acct.sell(a, row, rt, d, amt=over if tw.get(a, 0.0) > 0 else None, no_fx=swap)
                if a == SPX and not us:
                    plan["lag"] = i + 1                                            # SPX를 판 날에는 한국 주식을 사지 않는다
        wait, have = plan["buys"], max(0.0, b.cash)
        tot = sum(w["amt"] for w in wait.values())
        for w in wait.values():
            w["amt"] = w["amt"] + w["share"] * (have - tot) if have >= tot else w["amt"] * have / tot
        for a, w in wait.items():
            if w["amt"] > DUST and (a == SPX or i >= plan["lag"]) and np.isfinite(row[a]) and ok(a, i, "buy"):
                acct.buy(a, w["amt"], row, rt, d, no_fx=swap)
                w["amt"] = 0.0
        if not plan["sells"] and all(w["amt"] <= DUST for w in wait.values()):
            plan = None

    plan = {"tw": target(prior), "due": 0, "lag": 0, "sells": None, "buys": None}
    row = dict(zip(cols, val[0]))
    execute(0, row, float(rates[0]))
    for i in range(1, n):
        d, rt, prev, row = W[i], float(rates[i]), row, dict(zip(cols, val[i]))
        y.i = i
        acct.dividends(prev, d, rt, y)
        if i == n - 1:
            break
        execute(i, row, rt)
        if d in rebal:
            tw = target(d)
            if plan is not None or len(tw) > 1 or set(b.q) != {SPX}:                 # 후보가 없고 이미 전부 SPX면 매매하지 않는다(그냥 보유와 같게)
                plan = {"tw": tw, "due": i + 1, "lag": i + 1, "sells": None, "buys": None}
        if d in yl:
            acct.year_end(row, rt, d, [{"amt": max(0.0, b.cash)}])                 # 연말 거래일은 늘 결정일(새 계획은 실행 전)이라 남은 현금은 모두 대기 돈
    liq = acct.liquidation(row, float(rates[-1]), W[-1])
    if trace is not None:
        trace.extend(acct.hh.trades)
    return liq
