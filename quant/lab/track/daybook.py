"""매일 신호용 구간 장부(Fable 설계 #808, 확정판 #816): 3년 구간 하나를 일반 계좌 하나로 굴린다. 체결 순서·읽기 (가)~(하)는 docs/LAB.md '규칙 8 보강: 추세선 돌파 장부'와
docs/LAB_FORECAST.md에 고정했다('2026-12-25 확정판(#816)'이 이긴다). 세금·비용·연말 정산·청산은 book._Acct 그대로(여기서 새로 정하지 않는다).

- run_days: 판 P·PA·PB·H·S와 변형(Variant), 무작위 맞수(plan). equal_hold_window: 후보 고루 들기. leader_decide: W 판의 decide(book.run_window에 넣음).
- 그 시각에 아는 값만: 시가 단계는 시가 묶음(AtOpen)만 받고 그날 고가·저가·종가를 보지 않는다(예외는 _low_first 하나). 장중 단계는 그날 종가를 보지 않는다(깨진 날인지도 _bar_ok가 시가·고가·저가로만 정한다). 미국의 그날 종가 전 일은 전 거래일 환율로 센다.
- 거래 없는 날(줄이 없거나 거래량 0)에는 사지도 팔지도 못하고 칸은 그대로 차지한다. 평가는 묶음의 mark_cut, 새 매수 한도에서 든 주식 값은 깎기 전(mark_full)으로 센다.
- 하루에 든 종목(최대 10개)과 그날 신호만 본다(날마다 전체 종목 표를 만들지 않는다).
- 결과의 trades·fills와 기록(trace)에는 자산 이름(asset)이 있다 — 메모리 안에서만 쓰고 공개 산출물에 옮기지 않는다.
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
STOP_SLIP = 0.002               # 보고만 '손절이 더 나쁘게 체결된 판'의 비율
KR_TAX_BY_YEAR = {**{y: 0.0030 for y in range(2011, 2020)}, 2020: 0.0025, 2021: 0.0023, 2022: 0.0023, 2023: 0.0020, 2024: 0.0018, 2025: 0.0015}      # 보고만: 해마다의 한국 거래세

FULL, HELD, LIMIT, LAST_DAY = "빈 칸 없음", "이미 보유", "한도", "구간 끝"
CLOSED, ASKED, UNDER_CLOSE, NO_CASH, FEW = "미국 휴장", "정한 건너뜀", "종가가 손절선 이하", "돈 없음", "후보 모자람"
GONE, LINE, ENOUGH = "사라짐 처리", "추세선", "진짜 판만큼 삼"
OPEN, INTRA, CLOSE, NIGHT = BO.AT_OPEN, BO.INTRADAY, B.CLOSE, B.NIGHT      # 기록의 단계
END_REST, LOCKED, UP_BUY, KR_TAXED, KR_TAXED_REST = "구간 끝에 거래 없던 보유", "시가 하한가로 미룸", "맞수의 상한가 시가 매수", "연말 세금으로 판 한국 주식", "연말 세금으로 판 정지·시가 하한가 종목"


@dataclass(frozen=True)
class Variant:
    """보고만 변형(기본값은 모두 꺼짐). skip = {(매수일, 자산 이름)}: 그 매수만 하지 않는다(다음 순위로 채우지 않음)."""
    cash: bool = False              # 안 산 돈을 SPX 대신 원화 현금으로(미국 주식은 원화↔달러 환전 비용을 낸다)
    cost_mult: float = 1.0
    at_close: bool = False          # 시가 대신 그날 종가에 산다(건너뜀은 시가로 판단, 장중 주문은 다음 날부터)
    fx_swap: bool = False           # (미국) 갈아탈 때 환전 비용을 넣음
    stop_slip: float = 0.0          # 손절 체결 값을 이 비율만큼 더 불리하게(시가·장중·미룬 손절 모두)
    tax_by_year: bool = False       # (한국) 거래세를 해마다의 세율(KR_TAX_BY_YEAR)로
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


@dataclass(frozen=True)
class AtOpen:
    """시가 묶음: 그날 시가에 아는 것만. 그날 고가·저가·종가는 넣지 않는다(시가 단계의 모든 체결이 이것만 받는다)."""
    t: int                      # 그 시장 달력의 날 번호
    d: pd.Timestamp
    rate: float                 # 전 거래일 환율(한국은 어젯밤 미국 종가의 환율)
    o: np.ndarray               # 수정 시가
    ok: np.ndarray              # 시가에 체결할 수 있나
    low: np.ndarray             # 시가 하한가
    high: np.ndarray            # 시가 상한가(건수용)
    dead: np.ndarray            # 죽음(전날까지의 줄로 정해짐)
    mark: np.ndarray            # 전날의 평가값(깎은 뒤)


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
    lock: float | None = None   # 시가 하한가로 처음 미룬 날의 시가

    def line(self, t) -> float:
        """t일의 손절선. 매수가 손절선은 목표에 닿은 다음 날부터."""
        return self.entry if 0 <= self.armed < t else self.stop


class _Run:
    def __init__(self, pack, table, start, end, knobs, variant, costs, plan, rng, trace=None):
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
        self.trace, self.now = trace, (W[0], CLOSE)              # now = 지금 날짜·단계(기록용)
        self.a = B._Acct(pack.kinds, (costs or Costs5()).scaled(variant.cost_mult), kr_tax=KR_TAX_BY_YEAR if variant.tax_by_year else None,
                         on=None if trace is None else lambda d, kind, asset, value: None if kind == "체결" else self._jot(kind, asset, *value))      # 체결은 _log가 까닭과 함께 적는다
        self.b = self.a.b
        self.swap = self.us and not variant.fx_swap and not variant.cash       # 달러 자산끼리 갈아타기: 환전 비용 없음
        cols = [SPX, *pack.cols] if self.us else [SPX]
        self.y = _Yield(cols, pack.div[cols].loc[W].to_numpy(dtype=float))
        self.yl = {i for i in range(len(W) - 1) if W[i].year != W[i + 1].year}
        self.gate = pack.gate
        self.sig = table.hit & pack.cand                      # 신호일에 후보였던 종목만(읽기 (마)) — Table.hit는 후보를 거르지 않는다
        self.row = {SPX: float(self.spx[0])}                   # 평가값(깎은 뒤)
        self.whole = {}                                         # 든 종목의 깎기 전 평가값(한도용)
        self.rt = float(self.rate[0])                           # 마지막으로 지난 미국 종가의 환율
        self.pos: list[_Pos] = []
        self.orders: list[dict] = []
        self.pool = 0.0                                         # 주식을 판 돈·되돌릴 돈(다음 미국 종가에 SPX로)
        self.trades, self.fills, self.nav, self.weight = [], [], [], []
        self.skips, self.signals = Counter(), 0
        self.ordered: dict = {}                                 # 신호일 → 낸 주문 수(무작위 맞수용)
        self.n = {k: 0 for k in (END_REST, GONE, LOCKED, UP_BUY, KR_TAXED, KR_TAXED_REST)}

    # ---- 기록(숫자에 영향 없음)
    def _jot(self, kind, asset, *value) -> None:
        if self.trace is not None:
            self.trace.append(B.Note(*self.now, kind, asset, value))

    def _skip(self, why, asset="", n=1) -> None:
        if n:
            self.skips[why] += n
            self._jot("건너뜀", asset, why, n)

    def _log(self, d, asset, side, price, qty, krw, why):
        self.fills.append({"date": d, "asset": asset, "side": side, "price": float(price), "qty": float(qty), "krw": float(krw), "why": why})
        self._jot("체결", asset, side, float(price), float(qty), float(krw), why)

    # ---- 매매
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
            self._skip(NO_CASH, col)
            return
        self.pos.append(_Pos(o["j"], col, o["sig"], t, price, stop, price + self.k.target * (price - stop), (price - stop) / price, c0 - self.b.cash))
        self.row[col] = self.whole[col] = price
        self._log(d, col, "buy", price, q, c0 - self.b.cash, "매수")

    def _sell(self, x: _Pos, price, t, d, rt, why, part=1.0) -> None:
        if why == BO.STOP:
            price = price * (1.0 - self.v.stop_slip)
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
        self.whole.pop(x.col, None)

    # ---- 하루의 조각
    def _mark(self, t) -> None:
        for x in self.pos:
            self.row[x.col], self.whole[x.col] = float(self.p.mark_cut[t, x.j]), float(self.p.mark_full[t, x.j])

    def _mark_end(self, t) -> None:
        """구간 끝 청산 값: 끝 날까지의 마지막 이 시장 거래일에 거래가 없으면 깎기 전 값 × (1 − 깎기) 한 번. 바로 그날 죽었는데 줄이 돌아왔으면 시가와 견줘 낮은 값."""
        p = self.p
        for x in self.pos:
            v, rest = float(p.mark_full[t, x.j]), not p.traded[t, x.j]
            if rest or p.dead[t, x.j]:
                v *= 1.0 - p.cut
                self.n[END_REST] += int(rest)
            if p.dead[t, x.j] and p.open_ok[t, x.j]:
                v = min(v, float(p.o[t, x.j]))
            self.row[x.col] = v

    def _seen(self, t, d) -> AtOpen:
        p = self.p
        return AtOpen(t, d, self.rt, p.o[t], p.open_ok[t], p.limit_open[t], p.limit_up_open[t], p.dead[t], p.mark_cut[max(t - 1, 0)])      # 첫날에는 든 종목이 없다

    def _bar_ok(self, t, j) -> bool:
        """장중 손절·목표를 판단하는 날인가: 거래됐고 시가·고가·저가가 유한한 양수이며 고가 >= 시가, 저가 <= 시가. 장중에는 그날 종가를 모르므로 종가까지 보는 Pack.live를 쓰지 않는다."""
        p = self.p
        return bool(p.traded[t, j] and BO.valid_bars(p.o[t, j], p.h[t, j], p.l[t, j], p.o[t, j]))      # 종가 자리에 시가를 넣어 시가·고가·저가만 본다

    def _low_first(self, x: _Pos, t) -> bool:
        """시가 단계에서 그날 저가를 보는 단 하나의 확인(#808 읽기: 시가가 목표 이상이어도 같은 날 저가가 손절선 이하면 손절). 목표에서 파는 판(P·PB)에만 쓴다.
        실제로는 시가에 목표에서 먼저 팔리므로 전략에 불리한 쪽이다. 시가·고가·저가가 깨진 날은 장중을 판단하지 않으므로 False."""
        return self._bar_ok(t, x.j) and not BO._gt(float(self.p.l[t, x.j]), x.line(t))

    def _hit(self, x: _Pos, price, t, d, rt) -> None:
        """목표에 닿음: 그 몫을 팔고 다음 날부터 매수가 손절선."""
        x.armed = t
        if self.k.sell > 0:
            self._sell(x, price, t, d, rt, BO.TARGET, self.k.sell)

    def _open(self, s: AtOpen) -> None:
        """시가: 사라짐 처리 → 걸어 둔 전량 매도·갭 손절(시가 하한가면 미룸) → 갭 목표. 시가에 거래할 수 없는 종목은 그대로 둔다."""
        for x in list(self.pos):
            j, o = x.j, float(s.o[x.j])
            if s.dead[j]:
                self.n[GONE] += 1
                self._jot(GONE, x.col, float(s.mark[j]))
                self._sell(x, min(float(s.mark[j]), o) if s.ok[j] else float(s.mark[j]), s.t, s.d, s.rate, GONE)
                continue
            if not s.ok[j]:
                continue
            under = not BO._gt(o, x.line(s.t))
            if under or x.exit is not None:
                if s.low[j]:                                                      # 하한가에 묶여 못 판다: 다음 가능한 날로
                    if x.lock is None:
                        x.lock = o
                        self.n[LOCKED] += 1
                    x.exit = x.exit or BO.STOP
                    self._jot("미룸", x.col, x.exit, x.lock)
                else:
                    self._sell(x, o if x.lock is None else min(o, x.lock), s.t, s.d, s.rate, BO.STOP if under else x.exit)
            elif x.armed < 0 and not BO._gt(x.target, o) and not (self.k.sell > 0 and self._low_first(x, s.t)):
                self._hit(x, o, s.t, s.d, s.rate)

    def _intraday(self, t, d, rt) -> None:
        """장중 손절·목표(오늘 시가에 산 것도). 시가·고가·저가가 깨진 날(_bar_ok)과 전량 매도가 걸린 종목은 보지 않는다."""
        p = self.p
        for x in list(self.pos):
            if x.exit is not None or not self._bar_ok(t, x.j):
                continue
            got = BO.day_fill(p.o[t, x.j], p.h[t, x.j], p.l[t, x.j], x.line(t), None if x.armed >= 0 else x.target)
            if got and got[0] == BO.STOP:
                self._sell(x, got[1], t, d, rt, BO.STOP)
            elif got:
                self._hit(x, got[1], t, d, rt)

    def _entries(self, orders, s: AtOpen) -> list:
        """시가에 정하는 새 매수: 주문마다 (주문, 산 값, 손절선) 또는 (주문, None, 건너뛴 이유).
        무작위 맞수는 갭·손절폭을 다시 보지 않고, 고른 순서대로 살 수 있는 것을 사되 진짜 판이 그 시가에 산 수에서 멈춘다."""
        out, widths = [], None
        for o in orders:
            op, ok = float(s.o[o["j"]]), bool(s.ok[o["j"]])
            if self.plan is None:
                why = BO.skip_reason(op, o["ref"], o["stop"], ok)
                out.append((o, None, why) if why else (o, op, o["stop"]))
                continue
            if widths is None:                                                    # 진짜 판의 그날 손절폭을 섞는다(체결일에야 아는 값이라 신호일의 뽑기 뒤에 섞는다)
                w = self.plan[o["sig"]][1]
                widths = [w[i] for i in self.rng.permutation(len(w))]
            if not ok or not widths:
                out.append((o, None, ENOUGH if ok else BO.NO_TRADE))
                continue
            self.n[UP_BUY] += int(s.high[o["j"]])
            out.append((o, op, op * (1.0 - widths.pop(0))))
        return out

    def _late(self, o, price, stop, t):
        """그날 종가에 사는 판(at_close): 시가로 정한 매수를 종가로 바꾼다. 종가가 손절선 이하면 사지 않는다."""
        if price is None or not self.v.at_close:
            return price, stop
        c = float(self.p.c[t, o["j"]])
        return (c, stop) if BO._gt(c, stop) else (None, UNDER_CLOSE)

    def _trend(self, t) -> None:
        for x in self.pos:
            if x.armed >= 0 and x.exit is None and self.p.traded[t, x.j] and BO.line_broken(self.p.c[t, x.j], self.t.up[t, x.j]):
                x.exit = LINE

    def _hang(self, t) -> None:
        """기록: 종가에 걸려 있는 매도(전량 매도 이유·내일의 손절선·목표)."""
        if self.trace is not None:
            for x in self.pos:
                self._jot("걸린 매도", x.col, x.exit or "", float(x.line(t + 1)), float("nan") if x.armed >= 0 else float(x.target))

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
            self._skip(HELD, n=len(js) - len(fresh))
            if nxt is None:
                self._skip(LAST_DAY, n=len(fresh))
                return []
            fresh.sort(key=lambda j: (-float(self.t.ratio[t, j]), M.key(p.codes[j]), p.codes[j]))
            free = max(0, SLOTS - len(held))
            self._skip(FULL, n=max(0, len(fresh) - free))
            picks = fresh[:free]
        if not picks:
            return []
        if not self.us and not v.cash:                                            # 한국: 두 거래일 사이에 미국 종가가 있어야 SPX를 미리 팔 수 있다
            u = int(self.W.searchsorted(p.cal[t], side="left"))
            if u >= len(self.W) or self.W[u] >= p.cal[nxt]:
                self._skip(CLOSED, n=len(picks))
                return []
        nav = self.a.nav(self.row, self.rt)
        room = CAP * nav - sum(self.a.val(x.col, self.whole, self.rt) * self.b.q[x.col] for x in self.pos)      # 든 주식은 깎기 전 값으로(깎여서 여유가 늘지 않게)
        out = []
        for j in picks:
            if (p.cal[nxt], p.cols[j]) in v.skip:
                self._skip(ASKED, p.cols[j])
                continue
            ref, stop = float(p.c[t, j]), float(p.l[t, j])
            amt = min(nav * STAKE, room)
            if v.post_size:
                amt = min(nav * POST_RISK / ((ref - stop) / ref), nav * POST_MAX, room)
            if amt <= DUST:
                self._skip(LIMIT, p.cols[j])
                continue
            room -= amt
            out.append({"j": j, "sig": t, "due": nxt, "amt": amt, "ref": ref, "stop": stop, "funded": v.cash})
            self._jot("주문", p.cols[j], amt, ref, stop)
        if out:
            self.ordered[p.cal[t]] = len(out)
        return out

    def _rival(self, t, nxt, held) -> list:
        """무작위 맞수의 신호일: 진짜 판이 그날 주문한 수만큼 그날 후보 가운데 안 들고 있는 종목에서 고른다. 다음 날 거래되는지는 보지 않는다(그날 모르는 값)."""
        n = self.plan.get(t, (0, ()))[0]
        if not n or nxt is None:
            return []
        self.signals += n
        free = max(0, SLOTS - len(held))
        self._skip(FULL, n=max(0, n - free))
        n = min(n, free)
        pool = [int(j) for j in np.flatnonzero(self.p.cand[t]) if int(j) not in held]
        self._skip(FEW, n=max(0, n - len(pool)))
        n = min(n, len(pool))
        picks = [int(j) for j in self.rng.choice(pool, size=n, replace=False)] if n else []
        for j in picks:
            self._jot("맞수 선택", self.p.cols[j])
        return picks

    # ---- 끝맺음
    def _year_end(self, rt, d, waits=()) -> None:
        """연말 정산. 세금을 내려고 보유분을 비례로 판 것도 그 거래의 매도로 센다. 그날 줄이 없는 종목은 빼고, 정지·시가 하한가인 한국 종목은 평가값으로 팔고 건수만 적는다."""
        before, n, p = dict(self.b.q), len(self.a.hh.trades), self.p
        self.a.year_end(self.row, rt, d, waits, [x.col for x in self.pos if p.tax_skip.at[d, x.col]])
        paid, t = Counter(), p.pos(d)
        for s in self.a.hh.trades[n:]:
            paid[s["ticker"]] += s["krw"]
        for x in self.pos:
            q = before[x.col] - self.b.q[x.col]
            if q > 0:
                got = paid[x.col] * (1.0 if self.us else 1.0 - self.a.kr_tax(d))
                self._sold(x, q, self.row[x.col], got)
                self._log(d, x.col, "sell", self.row[x.col], q, got, "연말 세금")
                if not self.us:
                    self.n[KR_TAXED] += 1
                    self.n[KR_TAXED_REST] += int(not p.traded[t, x.j] or bool(p.limit_open[t, x.j]))
        if paid[SPX]:
            self._log(d, SPX, "sell", self.row[SPX], before[SPX] - self.b.q.get(SPX, 0.0), paid[SPX], "연말 세금")

    def _note(self, rt) -> None:
        nav = self.a.nav(self.row, rt)
        self.nav.append(nav)
        self.weight.append(sum(self.a.val(x.col, self.row, rt) * self.b.q[x.col] for x in self.pos) / nav if nav > 0 else 0.0)
        self._jot("순자산", "", float(nav))

    def _finish(self, t, rt) -> dict:
        d = self.W[-1]
        liq = self.a.liquidation(self.row, rt, d)
        for x in list(self.pos):
            q, price = self.b.q[x.col], self.row[x.col]
            got = self.a._net(x.col, q, self.row, rt) * (1.0 if self.us else 1.0 - self.a.kr_tax(d))
            self._sold(x, q, price, got)
            self._log(d, x.col, "sell", price, q, got, LAST_DAY)
            self._close(x, t, d, LAST_DAY)
        return {"liq": liq, "nav": pd.Series(self.nav, index=self.W), "trades": self.trades, "fills": self.fills, "signals": self.signals, "orders": self.ordered,
                "skips": {k: n for k, n in self.skips.items() if n}, "counts": self.n, "stock_weight": float(np.mean(self.weight)), "taxes_by_class": dict(self.a.tax),
                "taxes_by_kind": dict(self.a.tax_kind), "costs_by_kind": dict(self.a.cost_kind)}

    # ---- 미국: 배당세 → 시가 → 장중(여기까지 전 거래일 환율) → 종가(SPX 매수) → 판단 → 연말 정산 → 순자산(그날 환율)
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
            t, d, rt, level = t0 + i, W[i], float(self.rate[i]), float(self.spx[i])
            self.y.i, self.now = i, (d, OPEN)
            self.a.dividends(self.row, d, self.rt, self.y)
            if i == len(W) - 1:
                self.now = d, CLOSE
                self.row[SPX] = level
                self._mark_end(t)
                self._note(rt)
                return self._finish(t, rt)
            s = self._seen(t, d)
            self._open(s)
            if not v.at_close:
                self._enter_us(orders, s, s.rate, level * float(p.spx_open.iloc[t]))
            self.now = d, INTRA
            self._intraday(t, d, s.rate)
            self.now = d, CLOSE
            if v.at_close:
                self._enter_us(orders, s, rt, level)
            if self.pool > 0 and not v.cash:
                self._spx_buy(self.pool, level, rt, d, "주식 판 돈", self.swap)
            self.pool = 0.0
            self.row[SPX], self.rt = level, rt
            self._mark(t)
            orders = self._judge(t)
            self._trend(t)
            self._hang(t)
            if i in self.yl:
                self._year_end(rt, d)
            self._note(rt)
        raise AssertionError("닿지 않음")

    def _enter_us(self, orders, s: AtOpen, rt, spx_price) -> None:
        """새 매수: 고른 순서대로 한 종목씩, SPX를 매수 금액(평가액)만큼 팔고 받은 돈으로 산다. 건너뛰면 SPX도 팔지 않는다. rt = 체결하는 때의 환율(시가면 전 거래일, 종가면 그날)."""
        for o, price, stop in self._entries(orders, s):
            price, stop = self._late(o, price, stop, s.t)
            if price is None:
                self._skip(stop, self.p.cols[o["j"]])
                continue
            if not (np.isfinite(spx_price) and spx_price > 0):
                raise ValueError("SPX 시가를 모르는 날에 매수가 있다 — 모름은 실패")
            got = o["amt"] if self.v.cash else self._spx_sell(o["amt"], spx_price, rt, s.d, "주식 살 돈")
            self._buy(o, s.t, s.d, rt, price, stop, got)

    # ---- 한국: 같은 날짜면 한국 시가·장중·종가가 먼저, 그날 밤 미국 종가가 나중
    def run_kr(self) -> dict:
        p, W = self.p, self.W
        t = int(p.cal.searchsorted(W[0], side="left"))
        for i, d in enumerate(W):
            while t < len(p.cal) and p.cal[t] <= d:
                if p.cal[t] < W[-1]:                                              # 구간 끝 날에는 체결도 판단도 하지 않는다(아래 청산 값만)
                    self._korea(t, p.cal[t])
                t += 1
            if i == len(W) - 1:
                self._mark_end(max(t - 1, 0))
            self._america(i, d)
        return self._finish(max(t - 1, 0), self.rt)

    def _waits(self) -> float:
        return sum(o["amt"] for o in self.orders if o["funded"])

    def _korea(self, t, d) -> None:
        self.now, s = (d, OPEN), self._seen(t, d)
        self._open(s)
        due, self.orders = self.orders, []
        if not self.v.at_close:
            self._enter_kr(due, s)
        self.now = d, INTRA
        self._intraday(t, d, self.rt)
        self.now = d, CLOSE
        if self.v.at_close:
            self._enter_kr(due, s)
        self._mark(t)
        self.orders = self._judge(t)                                              # 순자산의 SPX·환율은 어젯밤(날짜 < d) 미국 종가 값
        self._trend(t)
        self._hang(t)

    def _enter_kr(self, due, s: AtOpen) -> None:
        for m, (o, price, stop) in enumerate(self._entries(due, s)):
            price, stop = self._late(o, price, stop, s.t)
            if price is None:
                self._skip(stop, self.p.cols[o["j"]])
                self.pool += o["amt"]                                             # 미리 판 돈은 다음 미국 종가에 SPX로 되돌린다
                continue
            rest = sum(x["amt"] for x in due[m + 1:]) if not self.v.cash else 0.0      # 다른 신호의 대기 돈은 쓰지 않는다
            self._buy(o, s.t, s.d, s.rate, price, stop, min(o["amt"], self.b.cash - rest))

    def _america(self, i, d) -> None:
        rt, level = float(self.rate[i]), float(self.spx[i])
        self.now = d, NIGHT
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
                        self._jot("미리 판 금액", self.p.cols[o["j"]], float(o["amt"]))
                if self.pool > 0:
                    self._spx_buy(min(self.pool, self.b.cash - self._waits()), level, rt, d, "주식 판 돈", False)
        self.pool = 0.0
        if i in self.yl:
            self._year_end(rt, d, [] if self.v.cash else self.orders)
        self._note(rt)


def run_days(pack, table, start, end, knobs=BO.PLATES["S"], *, variant: Variant = Variant(), costs: Costs5 | None = None, plan: dict | None = None, rng=None, trace: list | None = None) -> dict:
    """구간 하나. table = breakout.table(pack.arrays(), n=knobs.n, mult=knobs.mult). plan·rng는 무작위 맞수용(run_random을 쓴다).
    → liq(끝 날 청산 세후 원화)·nav·trades(거래 하나 = 매수부터 전량이 없어질 때까지)·fills·signals·orders(신호일 → 낸 주문 수)·skips(이유별 건수)·counts(특별 처리 건수)·
    stock_weight(평균 주식 비중)·종류별 세금·비용. trace: 날마다의 판단·체결 기록(book.Note)을 받을 목록(숫자에 영향 없음)."""
    run = _Run(pack, table, start, end, knobs, variant, costs, plan, rng, trace)
    return run.run_us() if run.us else run.run_kr()


# ---------------------------------------------------------------- 비교 장치(장부 줄·시도 수에 넣지 않음)

def random_plan(pack, real: dict) -> dict:
    """진짜 판의 신호일(시장 달력 번호) → (그날 낸 주문 수, 그 주문으로 실제로 산 것들의 손절폭(시가 대비) 목록)."""
    out = {pack.pos(d): (int(n), []) for d, n in real["orders"].items()}
    for x in sorted(real["trades"], key=lambda x: (x["buy"], x["asset"])):
        out[pack.pos(x["signal"])][1].append(x["width"])
    return out


def run_random(pack, table, start, end, real: dict, k: int, knobs=BO.PLATES["S"], *, costs: Costs5 | None = None, trace: list | None = None) -> dict:
    """무작위 맞수 k번째(씨앗 고정). real = 같은 구간의 진짜 판 결과(orders·trades). 매도 규칙·칸·금액은 진짜 판과 같다."""
    rng = np.random.default_rng([SEED, pd.Timestamp(start).year, int(k)])
    return run_days(pack, table, start, end, knobs, costs=costs, plan=random_plan(pack, real), rng=rng, trace=trace)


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
    구간 첫날은 전 거래일 후보로 첫날 종가에 산다. 미국은 갈아탈 때 환전 비용을 넣지 않는다(첫날 매수·끝 청산·연말 세금 매도는 냄). 청산 세후 원화를 준다.
    아는 값만: 미국 배당세는 전 거래일 환율. 한국은 같은 날짜의 한국 주식을 먼저 전 미국 거래일의 SPX·환율로 사고판 뒤, 그날 배당세를 현금에서 빼고, 그날 밤 값으로 SPX를 사고판다."""
    W, px, rate, kinds, costs, prior = B._setup(pack.rets_until(end), pack.fx, start, end, pack.kind_of, costs, 0.0)
    us, n = pack.market == "us", len(W)
    stage = lambda a: NIGHT if not us and a in (SPX, "foreign") else CLOSE  # noqa: E731 — 세금 기록의 자산 칸은 종류 이름이다
    acct = B._Acct(kinds, costs, on=B.tape(trace, stage))
    b = acct.b
    cols, val, rates = list(px.columns), px.to_numpy(dtype=float), rate.to_numpy(dtype=float)
    can = {s: pack.tradable[s].reindex(W).to_numpy(bool) for s in ("buy", "sell")}
    blank = pack.tax_skip.loc[W].to_numpy(bool)
    at = {c: j for j, c in enumerate(pack.cols)}
    y = _Yield(list(pack.div.columns), pack.div.loc[W].to_numpy(dtype=float))
    rebal, yl = B._rebal_days(W, "M"), B._year_last(W)
    ok = lambda a, i, side: a == SPX or bool(can[side][i, at[a]])  # noqa: E731

    def jot(d, stg, kind, a, *value):
        if trace is not None:
            trace.append(B.Note(d, stg, kind, a, value))

    def target(d, day):
        js = pack.candidates(d)
        tw = {SPX: 1.0 - CAP, **{pack.cols[j]: CAP / len(js) for j in js}} if js else {SPX: 1.0}
        for a, w in tw.items():
            jot(day, CLOSE, "목표", a, w)
        return tw

    def trade(i, mine, row, rt, stg):
        """mine(자산)인 것만 이 값으로 사고판다. 팔 것·살 것과 살 몫은 처음 실행하는 때 정한다. 대기 돈(amt)은 실제로 든 현금만이고, 판 돈이 들어오는 때 살 몫대로 나눈다(#701 고루 들기와 같음)."""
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
            if not mine(a) or not ok(a, i, "sell"):
                continue
            plan["sells"].discard(a)
            over = acct.val(a, row, rt) * b.q.get(a, 0.0) - tw.get(a, 0.0) * acct.nav(row, rt)
            if a in b.q:                                                           # 막힌 동안 값이 내려 넘치지 않으면(over <= 0) sell이 아무것도 팔지 않는다
                acct.sell(a, row, rt, d, amt=over if tw.get(a, 0.0) > 0 else None, no_fx=swap)
        wait, have = plan["buys"], max(0.0, b.cash)
        tot = sum(w["amt"] for w in wait.values())
        for w in wait.values():
            w["amt"] = w["amt"] + w["share"] * (have - tot) if have >= tot else w["amt"] * have / tot
        for a, w in wait.items():
            if mine(a) and w["amt"] > DUST and (a == SPX or SPX not in plan["sells"]) and np.isfinite(row[a]) and ok(a, i, "buy"):      # SPX를 팔기 전에는(파는 날에도) 한국 주식을 사지 않는다
                acct.buy(a, w["amt"], row, rt, d, no_fx=swap)
                w["amt"] = 0.0
        for a in sorted(plan["sells"]):
            jot(d, stg, "대기 매도", a)
        for a, w in wait.items():
            if w["amt"] > DUST:
                jot(d, stg, "대기 매수", a, float(w["amt"]))
        if not plan["sells"] and all(w["amt"] <= DUST for w in wait.values()):
            plan = None

    def execute(i, row, prev, tax):
        """그날 종가의 체결. prev = 전 미국 거래일의 값 줄, tax = 한국 판에서 아직 현금에서 빼지 않은 그날 배당세."""
        if us:
            trade(i, lambda a: True, row, float(rates[i]), CLOSE)
            return
        trade(i, lambda a: a != SPX, {**row, SPX: prev[SPX]}, float(rates[max(i - 1, 0)]), CLOSE)
        b.cash -= tax
        trade(i, lambda a: a == SPX, row, float(rates[i]), NIGHT)

    plan = {"tw": target(prior, W[0]), "due": 0, "sells": None, "buys": None}
    row = dict(zip(cols, val[0]))
    execute(0, row, row, 0.0)
    for i in range(1, n):
        d, rt, prev, row = W[i], float(rates[i]), row, dict(zip(cols, val[i]))
        y.i = i
        tax = acct.dividends(prev, d, float(rates[i - 1]) if us else rt, y, late=not us)
        if i == n - 1:
            b.cash -= tax
            break
        execute(i, row, prev, tax)
        if d in rebal:
            tw = target(d, d)
            if plan is not None or len(tw) > 1 or set(b.q) != {SPX}:                 # 후보가 없고 이미 전부 SPX면 매매하지 않는다(그냥 보유와 같게)
                plan = {"tw": tw, "due": i + 1, "sells": None, "buys": None}
        if d in yl:
            skip = [a for a in b.q if a != SPX and blank[i, at[a]]]                # 그날 줄이 없는 종목은 팔 수 없다
            acct.year_end(row, rt, d, [{"amt": max(0.0, b.cash)}], skip)           # 연말 거래일은 늘 결정일(새 계획은 실행 전)이라 남은 현금은 모두 대기 돈
    return acct.liquidation(row, float(rates[-1]), W[-1])
