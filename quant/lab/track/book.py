"""구간 장부(새 기준 규칙 8): 3년 구간 하나를 일반 계좌 하나로 굴린다.

- 묶음(ETF·주식)별로 칸을 나누고, 교체일(매달/분기 마지막 거래일)에 decide(d)의 점수로 빠진 칸만 바꾼다.
- 결정은 그날 종가 자료, 체결은 다음 거래일 종가. 구간 끝 날에는 결정도 체결도 없이 liquidation만.
- 체결·비용·해외 상장 세금은 household.Household. 국내 주식(비과세+거래세)·국내 상장 해외 ETF(15.4%)·FEE_GAP은
  household.py를 바꾸지 않고 여기서 처리한다(국내 주식은 세금 없는 임시 장부로 팔아 같은 현금에 합친다).
"""
from __future__ import annotations

import dataclasses as _dc
import inspect
import math
from collections import defaultdict
from typing import NamedTuple

import pandas as pd

from quant.lab.household import Book, Costs5, Household, TAX
from quant.lab.track import rules as R

SPX = R.SPX


# ------------------------------------------------------------------ 순수 규칙

def sleeve_weights(n_e: int, n_s: int) -> tuple[float, float]:
    """(ETF 묶음, 주식 묶음) 비중. 둘 다 있으면 주식 = min(STOCK_CAP, n_s/(n_e+n_s))."""
    if n_e < 0 or n_s < 0 or n_e + n_s == 0:
        raise ValueError("칸 수는 0 이상이고 하나는 있어야 한다")
    if n_s == 0:
        return 1.0, 0.0
    if n_e == 0:
        return 0.0, 1.0
    w_s = min(R.STOCK_CAP, n_s / (n_e + n_s))
    return 1.0 - w_s, w_s


def _num(x) -> bool:
    try:
        return x is not None and math.isfinite(float(x))
    except (TypeError, ValueError):
        return False


def fill_slots(scores: dict, held: list, stopped, n: int, spx_score: float) -> list:
    """한 묶음의 칸 n개를 채운다. scores: 이 묶음 후보 {자산: 점수}(SPX 제외), held: 지금 칸별 자산('SPX'·None 가능).

    SPX보다 점수가 높은 후보만 들어간다. 든 것은 순위가 ceil(BUFFER×n) 안이면 유지. 빠진 칸(과 빈 칸)을 먼저
    새 후보로 채우고, 후보가 남으면 SPX 칸에, 모자라면 빠진 칸은 SPX로. 이미 SPX인 칸은 가능한 한 그대로(SPX를 팔았다 다시 사지 않음)."""
    if n <= 0:
        return []
    if not _num(spx_score):
        raise ValueError("SPX 점수를 모름 — 실패로 처리")
    held = list(held)[:n] + [None] * max(0, n - len(held))
    elig = {a: float(s) for a, s in scores.items() if a != SPX and a not in stopped and _num(s) and float(s) > spx_score}
    order = sorted(elig, key=lambda a: (-elig[a], a))
    rank = {a: i + 1 for i, a in enumerate(order)}
    limit = math.ceil(R.BUFFER * n)
    new, dropped, spx_slots = list(held), [], []
    for i, h in enumerate(held):
        if h == SPX:
            spx_slots.append(i)
        elif h is None or rank.get(h, limit + 1) > limit:
            dropped.append(i)
    kept = {h for i, h in enumerate(held) if h not in (None, SPX) and i not in dropped}
    fresh = [a for a in order if a not in kept]
    for i in dropped + spx_slots:
        new[i] = fresh.pop(0) if fresh else SPX
    return new


def annualized(liq: float) -> float:
    """구간 연율 = (청산 세후 ÷ 투자금)^(1/구간 년수) − 1."""
    if not _num(liq):
        return float("nan")                           # 모름은 -100%가 아니라 NaN
    return (liq / R.CAPITAL) ** (1.0 / R.WINDOW_YEARS) - 1.0 if liq > 0 else -1.0


def accepts_held(fn, n: int = 2, varargs: bool = True) -> bool:
    """fn이 위치 인자를 n개 이상 받을 수 있나(decide는 2 = (d, held), spec.score는 5 = (d, data, knobs, model, held)).
    varargs=True면 *args도 받는 것으로 본다. 못 알아보면 False(예전 호출)."""
    try:
        ps = list(inspect.signature(fn).parameters.values())
    except (TypeError, ValueError):
        return False
    if varargs and any(p.kind is p.VAR_POSITIONAL for p in ps):
        return True
    return sum(1 for p in ps if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)) >= n


def _us_ends(y_first: int, y_last: int, closes_year_end: bool):
    """미국 거래일 달력(market_calendar, 특별 휴장 포함)의 허용 첫날·끝 날. 달력 밖 연도면 None."""
    from datetime import date
    from quant import market_calendar as mc
    if not (mc.MIN_YEAR <= y_first and y_last <= mc.MAX_YEAR):
        return None
    f = mc.us_sessions(date(y_first, 1, 1), date(y_first, 1, 14))[0]
    ls = mc.us_sessions(date(y_last, 12, 15), date(y_last, 12, 31))
    ok_l = {ls[-1]} | ({ls[-2]} if closes_year_end and len(ls) > 1 else set())
    return {pd.Timestamp(f)}, {pd.Timestamp(d) for d in ok_l}


def window_bounds(index: pd.DatetimeIndex, years, *, closes_year_end: bool = False,
                  us_calendar: bool = False) -> list[tuple[pd.Timestamp, pd.Timestamp]]:
    """시작 해마다 (그해 첫 줄, WINDOW_YEARS년째 마지막 줄)을 실제 자료의 거래일로 쓴다. 자료가 모자라거나 봉인(LAST) 넘는 구간은 뺀다.

    평일 가정은 쓰지 않는다(2007-01-02 휴장, 1952년 전 토요일 거래). 잘림 판정: 기본은 첫 줄이 1월 첫 주(1~7일) 안,
    끝 줄이 12월 마지막 주(24일~) 안. us_calendar=True면 2000~2035 구간은 미국 거래일 달력(특별 휴장 포함)과 정확히 비교하고
    (연말 휴장 시장은 closes_year_end=True로 그 앞 거래일도 허용) 달력 밖 연도는 기본 규칙으로 돌아간다.
    첫날 앞 거래일이 있어야 하고 중간에 달이 비었거나 2주 넘게 빈 구간은 뺀다."""
    out = []
    for y in years:
        a = index[index.year == y]
        z = index[index.year == y + R.WINDOW_YEARS - 1]
        if len(a) == 0 or len(z) == 0 or z[-1] > R.LAST or index.get_loc(a[0]) == 0:
            continue
        ends = _us_ends(y, y + R.WINDOW_YEARS - 1, closes_year_end) if us_calendar else None
        if ends is not None:
            okf, okl = ends
            if a[0] not in okf or z[-1] not in okl:
                continue                              # 달력상 첫·끝 거래일이 하루라도 잘렸음
        elif a[0].month != 1 or a[0].day > 7 or z[-1].month != 12 or z[-1].day < 24:
            continue                                  # 첫 줄이 1월 첫 주 밖 / 끝 줄이 12월 마지막 주 밖(잘림)
        span = index[(index >= a[0]) & (index <= z[-1])]
        months = {(d.year, d.month) for d in span}
        if len(months) != 12 * R.WINDOW_YEARS or span.to_series().diff().max() > pd.Timedelta(days=14):
            continue                                  # 중간 달·해가 비었음
        out.append((a[0], z[-1]))
    return out


# ------------------------------------------------------------------ 계좌(일반 계좌 하나)

PRE1975_CUTOFF = pd.Timestamp("1975-05-01")      # 보고만 비용 검사: 이 날짜 앞 체결은 편도 수수료 0.50%
PRE1975_FEE = 0.005

CLOSE, NIGHT = "종가", "미국 밤"                  # 기록의 단계. 미국 밤 = 한국 종가 뒤 같은 날짜의 미국 종가


class Note(NamedTuple):
    """기록(trace) 한 줄: 관문이 두 장부를 견줄 때 쓴다. value는 글자·숫자 묶음. 자산 이름이 있어 메모리 안에서만 쓰고 공개 산출물에 옮기지 않는다."""
    date: pd.Timestamp
    stage: str
    kind: str
    asset: str
    value: tuple


def tape(trace, stage):
    """_Acct의 on에 넣을 기록 함수(trace가 None이면 None = 기록 없음). stage(자산) → 단계."""
    if trace is None:
        return None
    return lambda d, kind, asset, value: trace.append(Note(d, stage(asset), kind, asset, value))


class _Acct:
    def __init__(self, kinds: dict, costs: Costs5, fee_before=None, *, kr_tax: dict | None = None, on=None):
        """fee_before = (날짜, 수수료)면 그 날짜보다 앞선 체결에만 그 편도 수수료를 쓴다(슬리피지·환전은 그대로). None이면 costs 그대로.
        kr_tax = {해: 한국 주식 거래세}(None이면 R.KR_SELL_TAX 하나). on(날짜, 종류, 자산, 값): 체결·비용·세금 기록(숫자에 영향 없음)."""
        self.kr_rates, self._on, self._d = kr_tax, on, None
        krw = frozenset(a for a, k in kinds.items() if k in R.KRW_KINDS)
        self.kinds, self.hh = kinds, Household({"main": Book("foreign", cash=R.CAPITAL)}, krw, costs)
        self.b = self.hh.books["main"]
        self.tax = defaultdict(float)
        self.tax_kind = defaultdict(float)      # 보고만: 종류별 세금(해외 직접은 'foreign' 하나로, 한국 쪽은 자산 종류별)
        self.cost_kind = defaultdict(float)     # 보고만: 종류별 매매 비용(수수료·호가·환전)
        self.fee_before = fee_before
        self._costs = costs

    def _tk(self, t) -> str:
        return self.kinds[t] if t in self.hh.krw else "foreign"

    def _say(self, kind, asset, *value) -> None:
        if self._on is not None:
            self._on(self._d, kind, asset, value)

    def _tx(self, cls, key, amt) -> None:
        self.tax[cls] += amt
        self.tax_kind[key] += amt
        if amt:
            self._say("세금", key, float(amt))

    def _cost(self, t, amt) -> None:
        self.cost_kind[self.kinds[t]] += amt
        if amt:
            self._say("비용", t, float(amt))

    def kr_tax(self, d=None) -> float:
        """그날의 한국 주식 거래세. 해마다 다른 표를 쓰는데 날짜나 그해 세율을 모르면 ValueError(기본 세율로 넘어가지 않는다)."""
        if self.kr_rates is None:
            return R.KR_SELL_TAX
        y = None if d is None else pd.Timestamp(d).year
        if y not in self.kr_rates:
            raise ValueError(f"한국 거래세를 모르는 해: {y}")
        return self.kr_rates[y]

    def at(self, d) -> None:
        """이 날짜 체결에 쓸 수수료를 맞춘다(fee_before가 없으면 수수료는 그대로)."""
        self._d = d
        if self.fee_before is None:
            return
        cut, fee = self.fee_before
        self.hh.c = _dc.replace(self._costs, fee=fee if pd.Timestamp(d) < cut else self._costs.fee)

    def _mark(self):
        self.hh.trades[-1]["book"] = "main"

    def _cls(self, t):
        return R.TAX_CLASS[self.kinds[t]]

    def val(self, t, row, rate) -> float:
        return float(row[t]) * (1.0 if t in self.hh.krw else rate)

    def sell(self, t, row, rate, d, amt=None, qty=None, no_fx=False) -> float:
        """t를 qty주(또는 amt 원화 평가액)어치, 둘 다 None이면 전부 판다. 받은 돈(비용·즉시 세금 뺀 뒤).
        no_fx=True: 달러 자산끼리 바로 갈아탈 때 환전 비용을 빼고 계산한다(기본값은 예전과 같음)."""
        b, hh = self.b, self.hh
        if b.q.get(t, 0) <= 0:
            return 0.0
        if not _num(row[t]):
            raise ValueError(f"{t}: 매도일 가격 없음")
        self.at(d)
        if qty is None and amt is None:
            qty = b.q[t]
        before, ntr, q0 = b.cash, len(hh.trades), b.q[t]
        if self._cls(t) == "kr_free":          # 매매차익 비과세: 세금 없는 임시 장부로 팔고 같은 현금에 합친다
            sc = Book("isa", q={t: b.q[t]}, basis={t: b.basis[t]})
            net = hh.sell(sc, t, amt or 0.0, row, rate, d, qty=qty)
            if t in sc.q:
                b.q[t], b.basis[t] = sc.q[t], sc.basis[t]
            else:
                b.q.pop(t), b.basis.pop(t)
            b.cash += net
            self._sell_cost(t, q0 - b.q.get(t, 0.0), row, rate)
            if self.kinds[t] in R.KR_SELL_KINDS:
                tx = net * self.kr_tax(d)
                b.cash -= tx
                b.taxes += tx
                self._tx("kr_free", self._tk(t), tx)
                net -= tx
            if len(hh.trades) > ntr:
                self._mark()
                self._say("체결", t, "sell", float(row[t]), float(q0 - b.q.get(t, 0.0)), float(net))
            return net
        t0 = b.taxes
        hh.sell(b, t, amt or 0.0, row, rate, d, qty=qty, no_fx=no_fx)
        self._sell_cost(t, q0 - b.q.get(t, 0.0), row, rate, no_fx)
        self._tx(self._cls(t), self._tk(t), b.taxes - t0)       # ②는 팔 때 15.4%, ①은 0(연말·청산에서)
        if len(hh.trades) > ntr:
            self._mark()
            self._say("체결", t, "sell", float(row[t]), float(q0 - b.q.get(t, 0.0)), float(b.cash - before))
        return b.cash - before

    def buy(self, t, amt, row, rate, d, no_fx=False) -> None:
        if not _num(row[t]):
            raise ValueError(f"{t}: 체결일 가격 없음")
        self.at(d)
        ntr, cash0, q0 = len(self.hh.trades), self.b.cash, self.b.q.get(t, 0.0)
        self.hh.buy(self.b, t, amt, row, rate, d, no_fx=no_fx)
        if len(self.hh.trades) > ntr:
            self._mark()
            spend, c = cash0 - self.b.cash, self.hh.c
            fx = 0.0 if t in self.hh.krw or no_fx else c.fx_spread
            self._cost(t, spend - spend / (1 + c.fee + c.slippage + fx))
            self._say("체결", t, "buy", float(row[t]), float(self.b.q[t] - q0), float(spend))

    def _sell_cost(self, t, qty_sold, row, rate, no_fx=False) -> None:
        """보고만: 판 수량의 비용(수수료·호가·환전) = 평가액 − 받은 돈(세금 전)."""
        if qty_sold <= 0:
            return
        c, k = self.hh.c, t in self.hh.krw or no_fx
        gross = qty_sold * self.val(t, row, rate)
        self._cost(t, gross - gross * (1 - c.fee - c.slippage) * (1.0 if k else 1 - c.fx_spread))

    def dividends(self, prev_row, d, rate, div_yield, late=False) -> float:
        """배당세만 현금에서 빼고 basis에 재투자 배당액을 더한다(수익은 이미 총수익 — 평가액에 다시 더하지 않음).
        late=True: 세금 크기·취득가는 지금 보유로 정하되 현금은 그대로 두고 뺄 돈을 돌려준다(부르는 쪽이 그날 체결 뒤에 한 번 뺀다). 기본은 0.0을 돌려준다."""
        if div_yield is None or d not in div_yield.index:
            return 0.0
        b = self.b
        self._d = d
        t0, cash0 = b.taxes, b.cash
        self.hh.dividends(b, prev_row, d, rate, div_yield)      # 해외 상장(15%). 원화 자산은 household가 건너뛴다
        self._tx("foreign", "foreign", b.taxes - t0)
        for t, q in list(b.q.items()):
            if t not in self.hh.krw or t not in div_yield.columns:
                continue
            y = div_yield.at[d, t]
            if not (y and y > 0):
                continue
            gross = q * float(prev_row[t]) * y
            tx = gross * TAX["domestic"]                      # 국내 상장 분배금 15.4%
            b.cash -= tx
            b.taxes += tx
            self._tx(self._cls(t), self._tk(t), tx)
            b.basis[t] += gross
        if not late:
            return 0.0
        due, b.cash = b.taxes - t0, cash0
        return due

    def pay_fx(self, t, amt) -> None:
        """환전 전 돈을 원화 자산 t로 바꾸는 환전비 amt를 현금에서 빼고 비용에 적는다."""
        if amt > 0:
            self.b.cash -= amt
            self._cost(t, amt)

    def year_end(self, row, rate, d, waits=(), skip=()) -> None:
        """해외 상장 그해 손익 통산·공제·22%(household.year_end). 모자란 현금은 보유분 비례 매도로 마련하되,
        그 매도의 실현손익·즉시 세금도 같은 해에 넣어 다시 계산한다(필요한 현금이 채워질 때까지 되풀이).
        waits = 매수 대기 중인 칸의 {'amt'} 목록(살 돈을 현금으로 들고 있음). 그 돈은 보유분처럼 비례로만 줄이고(amt도 함께),
        세금을 대기 돈 전부로 먼저 내지 않는다. skip = 비례 매도에서 뺄 자산(그날 줄이 없어 팔 수 없는 종목)."""
        b = self.b
        self.at(d)
        for _ in range(60):
            due = max(0.0, b.realized_year - TAX["deduction"]) * TAX["foreign"]
            reserved = sum(w["amt"] for w in waits)
            need = due - (b.cash - reserved)
            hold = {t: self.val(t, row, rate) * q for t, q in b.q.items() if t not in skip}
            tot = sum(hold.values()) + reserved
            if need <= 0.005 or tot <= 0:
                break
            for t, v in hold.items():
                self.sell(t, row, rate, d, amt=min(v, need * v / tot))
            if reserved > 0:
                f = max(0.0, 1.0 - need / tot)
                for w in waits:
                    w["amt"] *= f
        held, b.q = b.q, {}                  # household의 비례 매도는 종류별 세금을 모르므로 쓰지 않는다
        t0 = b.taxes
        try:
            self.hh.year_end(b, row, rate, d)
        finally:
            b.q = held
        self._tx("foreign", "foreign", b.taxes - t0)

    def nav(self, row, rate) -> float:
        return self.b.value(row, self.hh.R(rate))

    def _net(self, t, q, row, rate) -> float:
        c = self.hh.c
        k = t in self.hh.krw
        return q * float(row[t]) * (1.0 if k else rate) * (1 - c.fee - c.slippage) * (1.0 if k else 1 - c.fx_spread)

    def liquidation(self, row, rate, d=None) -> float:
        """그날 다 팔고 세금까지 낸 뒤 원화. ①·②는 household.liquidation, ③은 비과세(+한국 주식 거래세).
        d = 청산 날짜(날짜별 수수료·해마다 다른 거래세를 쓸 때와 기록에만 필요)."""
        if d is not None:
            self.at(d)
        b, hh = self.b, self.hh
        for t in b.q:
            if not _num(row[t]):
                raise ValueError(f"{t}: 청산일 가격 없음")
        parts = {c: {t: q for t, q in b.q.items() if self._cls(t) == c} for c in ("foreign", "domestic_etf", "kr_free")}
        mk = lambda c, cash=0.0, real=0.0: Book("foreign", cash=cash, realized_year=real, q=dict(parts[c]),
                                                 basis={t: b.basis[t] for t in parts[c]})
        total = 0.0
        for c, book in (("foreign", mk("foreign", b.cash, b.realized_year)), ("domestic_etf", mk("domestic_etf"))):
            pre = book.cash + sum(self._net(t, q, row, rate) for t, q in book.q.items())
            after = hh.liquidation(book, row, rate)
            key = "foreign" if c == "foreign" else "kr_foreign_etf"
            self._tx(c, key, pre - after)
            total += after
        for t, q in b.q.items():                      # 보고만: 청산 때 비용(세금 전)
            self._sell_cost(t, q, row, rate)
        for t, q in parts["kr_free"].items():
            net = self._net(t, q, row, rate)
            tx = net * self.kr_tax(d) if self.kinds[t] in R.KR_SELL_KINDS else 0.0
            self._tx("kr_free", self._tk(t), tx)
            total += net - tx
        return total


# ------------------------------------------------------------------ 구간 준비

def _setup(rets, fx, start, end, kind_of, costs, fee_gap):
    start, end = pd.Timestamp(start), pd.Timestamp(end)
    idx = rets.index
    if not idx.is_monotonic_increasing or idx.has_duplicates:
        raise ValueError("날짜 순서가 틀리거나 겹침")
    if SPX not in rets.columns:
        raise ValueError("rets에 SPX 열이 없다")
    if start not in idx or end not in idx or start >= end:
        raise ValueError("구간 시작·끝이 거래일이 아니다")
    pos = idx.get_loc(start)
    if pos == 0:
        raise ValueError("구간 첫날 앞 거래일이 없다 — 첫날 매수는 전 거래일 점수로 정한다")
    prior = idx[pos - 1]
    W = idx[(idx >= start) & (idx <= end)]
    kinds = {c: ("spx" if c == SPX else kind_of(c)) for c in rets.columns}
    kinds = {c: k for c, k in kinds.items() if k in R.KINDS}
    r = rets.loc[W].astype(float).copy()
    if r[SPX].isna().any():
        raise ValueError("SPX 수익률이 없는 날이 있다 — 기준·방어 자산 자료 모름은 실패")
    for c, k in kinds.items():
        if k in R.FEE_GAP_KINDS:
            r[c] = r[c] - fee_gap / R.TRADING_DAYS     # 보수 차이는 일 수익에서 매일 뺀다
    r.iloc[0] = 0.0
    px = (1.0 + r).cumprod()
    if start.year < R.US_CONFIRM_FIRST_YEAR:                  # 탐색(2000년 전): 환율을 쓰지 않는다 — 환율 1, 환전 비용 0
        rate = pd.Series(1.0, index=W)
        base = costs or Costs5()
        costs = Costs5(base.fee, base.slippage, 0.0)
    else:
        if fx is None:
            raise ValueError("2000년 이후 구간은 원/달러 환율이 필수다")
        rate = fx.reindex(W).astype(float)
        if rate.isna().any() or not ((rate > 0) & (rate < float("inf"))).all():
            raise ValueError("구간 안에 환율이 없거나 0 이하·무한대인 날이 있다")
        costs = costs or Costs5()
    return W, px, rate, kinds, costs, prior


def _year_last(W):
    s = pd.Series(W, index=W)
    return set(s.groupby(W.year).max())


def _rebal_days(W, rebal):
    if rebal not in R.REBAL_MONTHS:
        raise ValueError(f"교체 주기는 {R.REBAL}")
    s = pd.Series(W, index=W)
    last = s.groupby([W.year, W.month]).max()
    return {d for d in last if d.month in R.REBAL_MONTHS[rebal]}


# ------------------------------------------------------------------ 기준

def bench_window(rets, fx, div_yield, start, end, *, costs: Costs5 | None = None, fee_before=None, trace: list | None = None) -> float:
    """기준: SPX를 구간 첫날 종가에 사서 끝까지 보유, 끝 날 청산 세후(같은 일반 계좌·같은 ① 세금).
    fee_before는 보고만 비용 검사용(기본 None = 지금과 같음). trace: 체결·비용·세금 기록을 받을 목록(숫자에 영향 없음)."""
    W, px, rate, kinds, costs, _ = _setup(rets, fx, start, end, lambda c: None, costs, R.FEE_GAP)
    a = _Acct({SPX: "spx"}, costs, fee_before, on=tape(trace, lambda t: CLOSE))
    row0 = px.iloc[0]
    a.buy(SPX, R.CAPITAL, row0, float(rate.iloc[0]), W[0])
    yl, n = _year_last(W), len(W)
    for i in range(1, n):
        d, row, rt = W[i], px.iloc[i], float(rate.iloc[i])
        a.dividends(px.iloc[i - 1], d, rt, div_yield)
        if i < n - 1 and d in yl:
            a.year_end(row, rt, d)
    return a.liquidation(px.iloc[-1], float(rate.iloc[-1]), W[-1])


def bench_window_harvest(rets, fx, div_yield, start, end, *, costs: Costs5 | None = None, round_trip_fx: bool = True, trace: list | None = None) -> float:
    """세금 맞춘 기준: bench_window와 같은 SPX·계좌·비용인데, 구간 안 매년 마지막 거래일(끝 날 제외)에
    SPX 전량을 팔아 그해 이익을 실현하고(공제·세금은 year_end 규칙 그대로) 같은 날 같은 종가로 다시 산다(매매·환전 비용 그대로).
    끝 날 청산 세후를 돌려준다. round_trip_fx=False면 해마다의 왕복에만 환전비를 물리지 않는다(첫 매수·끝 청산은 그대로 냄). trace는 bench_window와 같다."""
    W, px, rate, kinds, costs, _ = _setup(rets, fx, start, end, lambda c: None, costs, R.FEE_GAP)
    a, swap = _Acct({SPX: "spx"}, costs, on=tape(trace, lambda t: CLOSE)), {} if round_trip_fx else {"no_fx": True}
    a.buy(SPX, R.CAPITAL, px.iloc[0], float(rate.iloc[0]), W[0])
    yl, n = _year_last(W), len(W)
    for i in range(1, n):
        d, row, rt = W[i], px.iloc[i], float(rate.iloc[i])
        a.dividends(px.iloc[i - 1], d, rt, div_yield)
        if i < n - 1 and d in yl:
            a.sell(SPX, row, rt, d, **swap)        # 전량 매도 → 그해 이익 실현
            a.year_end(row, rt, d)                     # 공제 뒤 22%를 현금에서 낸다
            a.buy(SPX, a.b.cash, row, rt, d, **swap)   # 같은 날 같은 종가로 다시 산다
    return a.liquidation(px.iloc[-1], float(rate.iloc[-1]), W[-1])


# ------------------------------------------------------------------ 전략 구간

def run_window(rets, fx, div_yield, start, end, decide, n_e, n_s, rebal, kind_of, *,
               costs: Costs5 | None = None, fee_gap: float = R.FEE_GAP, fee_before=None, delay: int = 0,
               kr_buy_lag: int = 0, tradable: pd.DataFrame | None = None, stock_stop: bool = True, on_day=None,
               no_stop: pd.DataFrame | None = None, tax_skip: pd.DataFrame | None = None, late_div: bool = False, trace: list | None = None, usd_swap: bool = False) -> dict:
    """구간 하나. (보고만 비용 검사용 기본값 꺼짐: fee_before=None = 날짜별 수수료 없음, delay=0 = 결정 다음 거래일 체결. delay=k>0이면
    결정은 그대로 두고 체결만 k거래일 뒤 종가로, 구간 끝을 넘으면 마지막 날에.) decide(d) 또는 decide(d, held) → {자산: 점수}(SPX 포함). held = 결정 날 지금 들고 있는 자산 목록
    (칸 순서, 중복 없음, 빈 칸 제외; 구간 첫날 결정은 []). 둘째 인자를 받지 않는 decide는 예전처럼 부른다. 돌려주는 값: liq·nav·trades·stops·taxes_by_class·swaps
    (+ 보고만 taxes_by_kind·costs_by_kind).

    통합 판(#701) 선택 인자(기본값은 예전과 똑같이 동작):
    - kr_buy_lag=1: 미국 자산(한국 시장이 아닌 것)을 팔아 한국 주식·한국 주식형 ETF를 살 때 매수를 한국 d+2 종가로 하루 늦춘다(팔기는 d+1).
    - tradable: 날짜×자산 불리언 표(사기·팔기 같이) 또는 {'buy': 표, 'sell': 표}(상한가 날은 buy False·sell True, 하한가 날은 반대).
      False인 날은 그 쪽 거래를 하지 않고 다음 가능한 날로 미룬다(구간 첫날 매수도). 표에 없는 날짜·열은 거래 가능.
      구간 끝 청산과 연말 세금용 비례 매도는 미루지 않는다. 매수 대기 칸은 교체일 결정이 목표를 바꾸면 그 돈으로 새 목표를 다음 거래일에 사고,
      연말 세금은 대기 돈도 보유분처럼 비례로 낸다.
    - stock_stop=False: 주식 묶음만 손절을 끈다(ETF 묶음 손절 그대로).
    - on_day(d, 보유 수량 사전, 그날 가격 줄, 환율, 순자산): 보고만 — 매일 마지막에 부른다(기본 None = 아무것도 안 함, 장부 결과에 영향 없음).

    추세선 돌파 W 판(#816) 선택 인자(기본값은 예전과 똑같이 동작):
    - no_stop: 날짜×자산 불리언 표. True인 날은 그 자산의 손절을 판단하지 않는다(줄이 비었거나 오래 쉰 종목 — 다시 거래된 날 실제 값으로 본다).
    - tax_skip: 같은 모양. True인 날의 연말 세금용 비례 매도에서 그 자산을 뺀다. 두 표 모두 없는 날짜·열은 False.
    - late_div=True: 배당세의 크기·취득가는 그날 체결 전 보유로 정하고, 현금에서는 그날 체결이 모두 끝난 뒤(손절 판단·연말 정산·순자산·청산 앞)에 뺀다
      — 한국 종가에 정하는 수량이 그날 밤 환율로 정한 세금에 따라 달라지지 않게.
    - trace: 체결·비용·세금과 결정한 날의 목표 비중·대기 매수·대기 매도 기록을 받을 목록(숫자에 영향 없음).
    - usd_swap=True(기본 꺼짐 = 예전과 같음, 통합 바구니만 켠다): 달러 자산을 팔 때 환전비를 떼지 않고(no_fx) 판 돈(대기 칸 포함)에 '환전 전' 표시(pre = 판 금액)를 단다.
      그 돈으로 달러 자산을 사면 환전비 없음, 원화 자산을 살 때만 판 금액 전체의 환전비를 한 번 낸다(대기 돈이 연말 세금으로 줄어도 같은 금액).
      구간 끝까지 못 산 환전 전 돈은 청산 때 한 번 낸다. 대기 중 목표가 바뀌어도 표시는 남는다."""
    if int(kr_buy_lag) != kr_buy_lag or kr_buy_lag not in (0, 1):
        raise ValueError("kr_buy_lag는 0 또는 1")
    w_e, w_s = sleeve_weights(n_e, n_s)
    W, px, rate, kinds, costs, prior = _setup(rets, fx, start, end, kind_of, costs, fee_gap)
    if int(delay) != delay or delay < 0:
        raise ValueError("delay는 0 이상의 정수")
    korea = any(k in R.KR_MARKET_KINDS for k in kinds.values())
    night = NIGHT if korea else CLOSE                                 # 한국 자산이 있는 판의 미국 종가는 같은 날짜의 한국 종가보다 나중
    acct = _Acct(kinds, costs, fee_before, on=tape(trace, lambda t: CLOSE if kinds.get(t, t) in R.KR_MARKET_KINDS else night))      # 세금 기록의 자산 칸은 종류 이름이다
    b = acct.b
    n_days = len(W)
    rebal_days, yl = _rebal_days(W, rebal), _year_last(W)
    sleeves = {"etf": (n_e, w_e), "stock": (n_s, w_s)}
    slots = {s: [{"asset": None, "buy": 0.0, "spx": 0.0, "q": 0.0, "wait": None} for _ in range(n)] for s, (n, _) in sleeves.items()}

    masked = tradable is not None

    def can(t, d, side) -> bool:
        """side = 'buy'(살 수 있나) 또는 'sell'(팔 수 있나). tradable이 표 하나면 둘 다 같다."""
        tab = tradable.get(side) if isinstance(tradable, dict) else tradable
        if tab is None or t not in tab.columns or d not in tab.index:
            return True
        v = tab.at[d, t]
        return bool(v) if v == v else True              # NaN(모름)은 예전처럼 거래 가능

    def marked(tab, d, t) -> bool:
        return tab is not None and t in tab.columns and d in tab.index and bool(tab.at[d, t])

    def jot(d):
        """결정한 날의 칸별 목표 비중과 걸려 있는 매수·매도."""
        if trace is None:
            return
        for s, (n, w) in sleeves.items():
            for j, sl in enumerate(slots[s]):
                op = next((p for p in pending if (p["sleeve"], p["slot"]) == (s, j)), None)
                to = (op["to"] or "") if op else (cur(sl) or "")
                trace.append(Note(d, night, "목표", to, (s, j, w / n)))
                if op:
                    trace.append(Note(d, night, "대기 매도", sl["asset"] or "", (s, j, int(op["due"]))))
                if sl["wait"]:
                    trace.append(Note(d, night, "대기 매수", sl["wait"]["to"], (s, j, float(sl["wait"]["amt"]), int(sl["wait"]["due"]))))
    last = {"scores": {"etf": {}, "stock": {}}, "spx": float("nan")}
    stopped: set = set()
    stops, nav, pending, swaps = [], [], [], 0

    def candidates(scores, sleeve, d):
        out = {}
        for a, s in scores.items():
            if a == SPX or a not in rets.columns or R.SLEEVE_OF_KIND.get(kinds.get(a)) != sleeve:
                continue
            if _num(rets.at[d, a]):
                out[a] = s
        return out

    with_held = accepts_held(decide)

    def read(d):
        scores = decide(d, held_list()) if with_held else decide(d)
        if SPX not in scores or not _num(scores[SPX]):
            raise ValueError("decide가 SPX 점수를 주지 않았다 — 모름은 실패")
        last["spx"] = float(scores[SPX])
        for s in sleeves:
            last["scores"][s] = candidates(scores, s, d)

    def place(sl, t, row, rt, amt, d, pre=0.0):
        """pre>0: 환전 전 돈(판 금액 pre). 달러 자산이면 환전비 없이, 원화 자산이면 pre 전체의 환전비를 한 번 내고 산다."""
        q0 = b.q.get(t, 0.0)
        kr = t in acct.hh.krw
        if pre and kr:
            fee = min(pre * acct.hh.c.fx_spread, amt)
            acct.pay_fx(t, fee)
            amt -= fee
        acct.buy(t, amt, row, rt, d, no_fx=bool(pre and not kr))
        sl["asset"] = t if t in b.q else None
        sl["q"] = b.q.get(t, 0.0) - q0 if sl["asset"] else 0.0
        if sl["asset"]:
            sl["buy"], sl["spx"] = acct.val(t, row, rt), acct.val(SPX, row, rt)

    def cur(sl):
        """칸의 지금 자산. 사려고 기다리는 중이면 그 목표(돈은 현금으로 들고 있다)."""
        return sl["asset"] if sl["asset"] is not None else (sl["wait"]["to"] if sl["wait"] else None)

    def held_list():
        return list(dict.fromkeys(cur(sl) for ss in slots.values() for sl in ss if cur(sl) is not None))

    def held_all():
        return {cur(sl) for ss in slots.values() for sl in ss if cur(sl) not in (None, SPX)}

    def flagged_slots(d, row, rt):
        out = []
        for s, ss in slots.items():
            if s == "stock" and not stock_stop:
                continue                                       # 주식 묶음 손절 끔(ETF는 그대로)
            for j, sl in enumerate(ss):
                a = sl["asset"]
                if a in (None, SPX) or marked(no_stop, d, a):
                    continue
                if not _num(row[a]):
                    raise ValueError(f"{a}: 보유 중 가격 없음")
                rel = (acct.val(a, row, rt) / sl["buy"] - 1.0) - (acct.val(SPX, row, rt) / sl["spx"] - 1.0)
                if rel < R.STOP_REL - 1e-9:                    # 정확히 -10%p는 손절 아님(부동소수점 오차 흡수)
                    out.append((s, j, a))
        return out

    def pick_stop(s):
        cand, spx = last["scores"][s], last["spx"]
        taken = held_all() | {p["to"] for p in pending if p["to"] not in (None, SPX)}      # 다른 칸이 사려고 기다리는 자산도 뺀다
        for a in sorted((x for x in cand if _num(cand[x])), key=lambda x: (-float(cand[x]), x)):
            if float(cand[a]) > spx and a not in stopped and a not in taken:
                return a
        return SPX

    def sell_slot(sl, row, rt, d):
        """칸의 몫만 판다. SPX는 여러 칸이 같이 들 수 있어 칸별 보유 수량 비율로 판다."""
        a = sl["asset"]
        if not a:
            return 0.0
        qty = None
        if a == SPX:
            tot = sum(x["q"] for ss in slots.values() for x in ss if x["asset"] == SPX)
            if tot > sl["q"]:
                qty = b.q.get(SPX, 0.0) * sl["q"] / tot
        got = acct.sell(a, row, rt, d, qty=qty, no_fx=usd_swap and a not in acct.hh.krw)
        sl["asset"], sl["q"] = None, 0.0
        return got

    def renorm_spx():
        """연말 비례 매도로 계좌의 SPX 수량이 줄었으니 칸별 수량도 같은 비율로 맞춘다."""
        sp = [x for ss in slots.values() for x in ss if x["asset"] == SPX]
        tot = sum(x["q"] for x in sp)
        if sp and tot > 0:
            f = b.q.get(SPX, 0.0) / tot
            for x in sp:
                x["q"] *= f

    def open_rec(s, j, a):
        """tradable을 쓸 때만: 같은 칸·같은 자산의 아직 안 팔린 손절 기록을 이어 쓴다(정지로 밀린 손절 1번 = 기록 1건)."""
        if not masked:
            return None
        for r in reversed(stops):
            if r["sold"] is None and (r["sleeve"], r["slot"], r["asset"]) == (s, j, a) and slots[s][j]["asset"] == a:
                return r
        return None

    def queue(op, i):
        """체결 대기열에 넣는다(체결일 = 결정 다음 날 + delay). delay>0이면 같은 칸의 옛 대기를 새 결정이 덮는다."""
        nonlocal pending
        op["due"] = i + 1 + delay
        if delay > 0:
            pending = [p for p in pending if (p["sleeve"], p["slot"]) != (op["sleeve"], op["slot"])]
        pending.append(op)

    def execute(i, d, row, rt, ops, force=False):
        """force=True(구간 끝에 늦춘 체결을 마치는 때)는 휴장·늦춤 없이 그날 체결한다."""
        nonlocal swaps
        done = []
        for op in ops:
            sl = slots[op["sleeve"]][op["slot"]]
            if op.get("stop") and sl["asset"] != op["from"]:
                continue
            a = sl["asset"]
            if not force and a is not None and not can(a, d, "sell"):
                op["due"] = i + 1                              # 못 파는 날: 다음 날 다시
                pending.append(op)
                continue
            done.append((op, sl, sell_slot(sl, row, rt, d), kinds.get(a), usd_swap and a is not None and a not in acct.hh.krw))
        for op, sl, got, sold_kind, us in done:
            t = op["to"] or pick_stop(op["sleeve"])
            pre = got if us else 0.0
            lagged = kr_buy_lag and kinds.get(t) in R.KR_LAG_KINDS and sold_kind not in R.KR_MARKET_KINDS
            if not force and got > 0 and (lagged or not can(t, d, "buy")):
                sl["wait"] = {"to": t, "amt": got, "due": i + 1, "pre": pre}   # 판 돈은 현금으로 두고 다음 거래일(한국 d+2)에 산다
                if trace is not None:
                    trace.append(Note(d, night, "대기 매수", t, (op["sleeve"], op["slot"], float(got), i + 1)))
            else:
                place(sl, t, row, rt, got, d, pre)
            swaps += 1
            if op.get("rec") is not None:
                op["rec"]["sold"] = d

    # 구간 첫날: 전 거래일 점수로 정하고 첫날 종가에 산다
    row0, rt0 = px.iloc[0], float(rate.iloc[0])
    read(prior)
    for s, (n, w) in sleeves.items():
        for sl, t in zip(slots[s], fill_slots(last["scores"][s], [None] * n, set(), n, last["spx"])):
            if not _num(rets.at[W[0], t]):
                raise ValueError(f"{t}: 첫날 가격 없음")
            if can(t, W[0], "buy"):
                place(sl, t, row0, rt0, w / n * R.CAPITAL, W[0])
            else:                                                   # 첫날 못 사는 자산: 돈은 현금으로 두고 첫 가능한 날 산다
                sl["wait"] = {"to": t, "amt": w / n * R.CAPITAL, "due": 1}
    jot(W[0])
    nav.append(acct.nav(row0, rt0))
    if on_day is not None:
        on_day(W[0], b.q, row0, rt0, nav[-1])

    for i in range(1, n_days):
        d, row, rt = W[i], px.iloc[i], float(rate.iloc[i])
        end_day = i == n_days - 1
        owed = acct.dividends(px.iloc[i - 1], d, rt, div_yield, late=late_div)
        if end_day:
            if delay > 0 and pending:                # 늦춘 체결이 구간 끝을 넘으면 마지막 날에 체결(보고만 검사)
                execute(i, d, row, rt, pending, force=True)
                pending = []
            if late_div:
                b.cash -= owed
            for ss in slots.values():                # 끝까지 못 산 환전 전 대기 돈: 청산 때 한 번 환전
                for sl in ss:
                    if sl["wait"] and sl["wait"].get("pre"):
                        acct.pay_fx(sl["wait"]["to"], min(sl["wait"]["pre"] * acct.hh.c.fx_spread, max(0.0, b.cash)))
            nav.append(acct.nav(row, rt))
            if on_day is not None:
                on_day(d, b.q, row, rt, nav[-1])
            break                                    # 끝 날: 새 결정 없이 liquidation만
        for ss in slots.values():                    # 사려고 기다리던 칸: 다음 거래일(한국 d+2)이거나 휴장이 풀린 날 산다
            for sl in ss:
                w = sl["wait"]
                if w and w["due"] <= i and can(w["to"], d, "buy"):
                    sl["wait"] = None
                    place(sl, w["to"], row, rt, min(w["amt"], b.cash), d, w.get("pre", 0.0))
        if pending:
            ready = [op for op in pending if op["due"] <= i]
            pending = [op for op in pending if op["due"] > i]
            execute(i, d, row, rt, ready)
        if late_div:                                 # 그날 체결이 모두 끝난 뒤에 한 번 뺀다
            b.cash -= owed
        flagged = flagged_slots(d, row, rt)
        if d in rebal_days:
            stopped = {a for _, _, a in flagged}
            read(d)
            for s, ss in slots.items():
                n = sleeves[s][0]
                held = [cur(sl) for sl in ss]
                if delay > 0 or masked:                         # 새 교체 결정이 이 묶음의 옛 체결 대기를 모두 대신한다('유지'로 정해도 옛 손절·교체 대기는 취소)
                    pending = [p for p in pending if p["sleeve"] != s]
                for j, t in enumerate(fill_slots(last["scores"][s], held, stopped, n, last["spx"])):
                    sl = ss[j]
                    if sl["wait"]:                                  # 사려고 기다리는 칸: 새 결정이 대기 목표를 대신한다
                        if t != sl["wait"]["to"]:                   # 목표가 바뀌면 그 돈으로 새 목표를 다음 거래일에 산다
                            sl["wait"] = {**sl["wait"], "to": t, "due": i + 1 + delay}
                        continue
                    if t != held[j]:
                        rec = None
                        if held[j] in stopped:
                            rec = open_rec(s, j, held[j])
                            if rec is None:
                                rec = {"date": d, "asset": held[j], "sleeve": s, "slot": j, "sold": None}
                                stops.append(rec)
                        queue({"sleeve": s, "slot": j, "to": t, "rec": rec}, i)
        else:
            for s, j, a in flagged:
                if (delay > 0 or masked) and any((p["sleeve"], p["slot"]) == (s, j) for p in pending):
                    continue                          # 늦춘 체결 대기 중인 칸은 다시 손절 표시하지 않는다
                stopped.add(a)
                rec = open_rec(s, j, a)
                if rec is None:
                    rec = {"date": d, "asset": a, "sleeve": s, "slot": j, "sold": None}
                    stops.append(rec)
                queue({"sleeve": s, "slot": j, "to": None, "stop": True, "from": a, "rec": rec}, i)
        if flagged or d in rebal_days:
            jot(d)
        if d in yl:
            acct.year_end(row, rt, d, [sl["wait"] for ss in slots.values() for sl in ss if sl["wait"]], [a for a in b.q if marked(tax_skip, d, a)])
            renorm_spx()
        nav.append(acct.nav(row, rt))
        if on_day is not None:
            on_day(d, b.q, row, rt, nav[-1])

    liq = acct.liquidation(px.iloc[-1], float(rate.iloc[-1]), W[-1])
    return {"liq": liq, "nav": pd.Series(nav, index=W), "trades": acct.hh.trades, "stops": stops,
            "taxes_by_class": dict(acct.tax), "swaps": swaps,
            "taxes_by_kind": dict(acct.tax_kind), "costs_by_kind": dict(acct.cost_kind)}
