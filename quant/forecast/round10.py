"""10차(설계 #259) — 최종 목표(2026-12-02)의 첫 공식 답.

국내 상장 ETF로 코스피200(K)·S&P500 원화(U)·원화 현금(C) 가운데 하나를 매일 고르고, 신호가 확실히 바뀔 때만 다음 거래일에
갈아타는 규칙이 비용을 빼고 S&P500 원화 보유(B_SPX)를 이기나. 판정은 사고팔 때 세금 0(연금저축류), 매달 시작하는 1년 구간.

순서(설계 그대로): 자료 → 관문 G1~G5(봉인 2025-07~ 을 읽지 않고 수익 판정 없이) → `oneshot.acquire("R10")` → 15줄 + 견고성 → 기록·보고.
- 실행: lab-kr `mode=run ids=R10_GATES`(관문만, 잠금 없음, 시도 0) → `ids=R10`(잠금 → 1회). R2(K·ETF)와 DB(SPY·환율·금리)를 같이 읽는다.
- 주문 코드 없음. 공개 결과에는 수익률·비율·건수만(KRX 원자료는 R2에만).

판정 #265(관문 2회차 미달 뒤, 수익은 아무도 안 봄)로 고친 것:
① K = KODEX 200 NAV + 분배금 다시 넣기(보수는 NAV에 이미 빠짐) — KOSPI 시리즈에 원화 TR 지수가 없고, '가격 + 1.2%'는 실제 TR보다 연 1.24%p 낮았다.
② G2 = 총수익형 국내 S&P ETF와 월 수익 상관 ≥ 0.95, 연 차이 ≤ 0.5%p(일 상관은 보고만 — 서울·뉴욕 종가 시계가 다르다).
③ U 보수 0.25% → 0.45%(미국 배당 원천징수 약 0.2%p).  ④ 금리는 처음 발표값, G5에서 금리도 흔든다.

시점 규칙(같은 날 정보 누수 막기):
- 한국 날짜 x의 U = (x보다 이른 마지막 미국 거래일 t의 SPY 수정종가) × (t의 DEXKOUS). 한국 장이 끝난 x 오후에 미국장(미국 날짜 x)은 아직 안 끝났다.
- 신호는 한국 d 종가 뒤(K는 d 종가, U는 위 값) → 체결은 d+1 한국 종가(U는 d+1의 위 값, 즉 미국 날짜 d 종가).
- 신호용 현금 수익은 금리를 두 달 늦춰 쓰고, 현금으로 실제 받는 이자에는 전월 금리를 쓴다.
"""
from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass, field, replace

import numpy as np
import pandas as pd

from quant.lab import windows as W

PLAN_ISSUE = 259
PREV_TRIALS = 363
ROUND_TRIALS = 12
N_TRIALS = PREV_TRIALS + ROUND_TRIALS       # 375
KEY = "R10"
PERIOD = "oos"                              # 실험 장부의 구간 이름(허용: dev·valid·holdout·oos) — 전 구간을 한 번만 재는 측정이라 5차처럼 oos
SEAL = pd.Timestamp("2025-07-01")           # 봉인: 잠그기 전에는 이 날부터의 자료를 읽지 않는다
DATA_START = pd.Timestamp("2010-01-04")
FIRST_WINDOW = "2011-02"
FEES = {"K": 0.0015, "U": 0.0045, "C": 0.0005}   # U: 처음 0.25% + 미국 배당 원천징수 약 0.2%p(판정 #265 ③) · K 0.15%는 지수로 K를 만들 때만
K_NAV = "KODEX200 총수익"                    # 판정 #265 ①: K = KODEX 200 NAV + 분배금 다시 넣기(보수는 NAV에 이미 빠짐 → 더 안 뺌)
COST = 0.001                                # 편도(호가 + 수수료)
K_DIV_PROXY = 0.012                         # 총수익 지수를 못 구하면 가격지수 + 연 1.2%
RISKY = ("U", "K")
TRIAL_IDS = ["S_SPX10", "S_SPX15", "S_SPX20", "S_K20010", "S_K20015", "S_K20020", "C1_RM12", "C2_DM12", "C3_DMB", "C4_TRM", "C5_DMS", "W1_WF"]
BASE_IDS = ["B_SPX", "B_K200", "B_8020"]
ALL_IDS = BASE_IDS + TRIAL_IDS
HYP = {
    "B_SPX": "(기준선) S&P500 원화 보유", "B_K200": "(기준선) 코스피200 보유", "B_8020": "(기준선) S&P 80 : 코스피200 20 고정",
    "S_SPX10": "S&P + 고점 대비 −10% 손절(200일선 회복 시 재진입)", "S_SPX15": "S&P + −15% 손절", "S_SPX20": "S&P + −20% 손절",
    "S_K20010": "코스피200 + −10% 손절", "S_K20015": "코스피200 + −15% 손절", "S_K20020": "코스피200 + −20% 손절",
    "C1_RM12": "12개월 상대 모멘텀(늘 주식)", "C2_DM12": "듀얼 모멘텀(12개월, 현금 포함)", "C3_DMB": "듀얼 모멘텀(1·3·6·12개월 평균)",
    "C4_TRM": "200일선 거르개 + 상대 모멘텀", "C5_DMS": "듀얼 모멘텀 + −15% 손절", "W1_WF": "C1~C5 중 지난 36개월 1등 따라가기(워크포워드)",
}
TH_WIN, TH_DSR = 0.60, 0.95


@dataclass(frozen=True)
class Knobs:
    rel: float = 0.03        # 상대 비교 폭
    cash_in: float = 0.01    # 현금 → 시장: 현금 + 1%p
    cash_out: float = 0.0    # 시장 → 현금: 현금 + 0
    band: float = 0.02       # 200일선 띠 ±2%
    confirm: int = 5         # 조건이 5거래일 연속
    cool: int = 10           # 갈아타기로 정한 날부터 10거래일 동안 다시 안 갈아탐(손절만 예외)
    lag: int = 1             # 체결: 다음 거래일 종가
    weekly: bool = False     # 견고성 ①: 주 마지막 거래일에만 확인, 그날 조건 성립(확인 1일)
    cost: float = COST
    win: int = 252
    ma: int = 200


# ---------------------------------------------------------------- 자산

def with_fee(level: pd.Series, fee: float) -> pd.Series:
    """연 fee를 거래일마다(÷252) 뺀 수준."""
    r = level.pct_change(fill_method=None).fillna(0.0)
    return (1 + r).mul(1 - fee / 252).cumprod() * float(level.dropna().iloc[0])


def us_on_kr(spy: pd.Series, fx: pd.Series, kr_days: pd.DatetimeIndex, fx_lag: int = 0, strict: bool = True) -> pd.Series:
    """한국 날짜 x → (x보다 이른 마지막 미국 거래일 t의 SPY) × (t의 원/달러). 환율이 빈 날은 그 앞 값(미래 값 없음).
    fx_lag=1: t 하루 전 미국 거래일의 환율(견고성 ④). strict=False는 누수 확인용(t ≤ x를 허용 — 테스트가 실패해야 한다)."""
    us = spy.dropna().sort_index()
    fxa = fx.dropna().sort_index()
    fx_on_us = fxa.reindex(us.index.union(fxa.index)).ffill().reindex(us.index)
    if fx_lag:
        fx_on_us = fx_on_us.shift(fx_lag)
    u = (us * fx_on_us).dropna()
    pos = u.index.searchsorted(kr_days, side="left" if strict else "right") - 1
    vals = np.where(pos >= 0, u.to_numpy()[np.clip(pos, 0, None)], np.nan)
    return pd.Series(vals, index=kr_days, dtype=float)


def monthly_rate(rate: pd.Series, days: pd.DatetimeIndex, lag_months: int) -> pd.Series:
    """월 금리(%) → 날마다 쓰는 값: 그 날 달에서 lag_months 전 달의 값(없으면 그 앞 달 값)."""
    r = rate.dropna().copy()
    r.index = pd.DatetimeIndex(r.index).to_period("M")
    r = r[~r.index.duplicated(keep="last")].sort_index()
    want = pd.PeriodIndex(days.to_period("M")) - lag_months
    full = pd.period_range(min(r.index.min(), want.min()), max(r.index.max(), want.max()), freq="M")
    rr = r.reindex(full).ffill()
    return pd.Series(rr.reindex(want).to_numpy(dtype=float), index=days)


def cash_level(rate: pd.Series, days: pd.DatetimeIndex, lag_months: int, fee: float) -> pd.Series:
    rr = monthly_rate(rate, days, lag_months)
    daily = (rr / 100.0 - fee) / 252.0
    daily.iloc[0] = 0.0
    return (1 + daily.fillna(0.0)).cumprod()


@dataclass
class Assets:
    days: pd.DatetimeIndex
    level: dict[str, pd.Series]        # 평가용(보수 뺀 수준) K·U·C
    sig: dict[str, pd.Series]          # 신호용 K·U(④에서만 U가 다름)
    sig_cash: pd.Series                # 신호용 현금(금리 두 달 늦춤)
    k_kind: str = "TR"


def build_assets(k: pd.Series, spy: pd.Series, fx: pd.Series, rate: pd.Series, *, end: pd.Timestamp | None = None,
                 k_div: float = 0.0, fx_lag_sig: int = 0, k_kind: str = "TR", k_fee: float | None = None, u_fee: float | None = None) -> Assets:
    """k: 한국 날짜 → 코스피200 수준(총수익·가격·KODEX 200 총수익). 한국 거래일은 k가 있는 날.
    k_fee: K에서 뺄 연 보수(기본: KODEX 200 총수익이면 0, 지수면 0.15%). u_fee: U 연 보수(기본 FEES['U'])."""
    k_fee = (0.0 if k_kind == K_NAV else FEES["K"]) if k_fee is None else k_fee
    u_fee = FEES["U"] if u_fee is None else u_fee
    kk = k.dropna().sort_index()
    kk = kk[kk.index >= DATA_START]
    if end is not None:
        kk = kk[kk.index <= end]
    days = pd.DatetimeIndex(kk.index)
    if k_div:
        kk = kk * pd.Series((1 + k_div / 252) ** np.arange(len(kk)), index=days)
    u_raw = us_on_kr(spy, fx, days).ffill()
    lev = {"K": with_fee(kk, k_fee), "U": with_fee(u_raw, u_fee).where(u_raw.notna()), "C": cash_level(rate, days, 1, FEES["C"])}
    sig = {"K": lev["K"], "U": lev["U"]}
    if fx_lag_sig:
        us = us_on_kr(spy, fx, days, fx_lag=fx_lag_sig).ffill()
        sig["U"] = with_fee(us, u_fee).where(us.notna())
    return Assets(days, lev, sig, cash_level(rate, days, 2, FEES["C"]), k_kind)


def ret_n(level: pd.Series, n: int) -> pd.Series:
    return level / level.shift(n) - 1


def scores(a: Assets, blend: bool = False) -> tuple[dict[str, np.ndarray], np.ndarray]:
    wins = (21, 63, 126, 252) if blend else (252,)
    f = lambda s: pd.concat([ret_n(s, n) for n in wins], axis=1).mean(axis=1, skipna=False).to_numpy()  # noqa: E731
    return {m: f(a.sig[m]) for m in RISKY}, f(a.sig_cash)


# ---------------------------------------------------------------- 규칙(하루하루: 종가 뒤 결정 → lag일 뒤 종가 체결)

class Rule:
    """decide(i, ctx) → (목표 'U'·'K'·'C' 또는 None(아직 못 정함), 손절이면 True)."""
    def decide(self, i: int, ctx: dict) -> tuple[str | None, bool]:  # pragma: no cover - 추상
        raise NotImplementedError


class Hold(Rule):
    def __init__(self, asset: str):
        self.asset = asset

    def decide(self, i, ctx):
        return self.asset, False


class Stop(Rule):
    """산 뒤 최고 종가 대비 −L 이하면 다음 날 현금(확인 일수 없음). 다시 사기: 종가가 200일선 × (1 + 띠) 위인 날이 confirm일 연속이고 손절 뒤 cool일."""
    def __init__(self, asset: str, L: float, sig: dict, ma: dict, kn: Knobs):
        self.asset, self.L, self.lev, self.ma, self.kn = asset, L, sig[asset].to_numpy(), ma[asset], kn
        self.stopped, self.stop_i, self.streak = False, None, 0

    def decide(self, i, ctx):
        if not self.stopped:
            pk = ctx.get("peak")
            if ctx["held"] == self.asset and pk and self.lev[i] / pk - 1 <= -self.L:
                self.stopped, self.stop_i, self.streak = True, i, 0
                return "C", True
            return self.asset, False
        m = self.ma[i]
        cond = bool(m == m and self.lev[i] > m * (1 + self.kn.band))
        self.streak = self.streak + 1 if cond else 0
        if self.streak >= self.kn.confirm and i - self.stop_i >= self.kn.cool:
            self.stopped = False
            return self.asset, False
        return "C", False


class Relative(Rule):
    """C1: 다른 시장의 점수가 든 시장보다 rel 넘게 높은 날이 confirm일 연속이면 갈아탄다(늘 주식)."""
    def __init__(self, sc: dict, kn: Knobs):
        self.sc, self.kn, self.pick, self.rs = sc, kn, None, 0

    def update(self, i) -> bool:
        s = {m: self.sc[m][i] for m in RISKY}
        if any(v != v for v in s.values()):
            return False
        if self.pick is None:
            self.pick = "U" if s["U"] >= s["K"] else "K"
            return True
        other = "K" if self.pick == "U" else "U"
        self.rs = self.rs + 1 if s[other] - s[self.pick] > self.kn.rel else 0
        if self.rs >= self.kn.confirm:
            self.pick, self.rs = other, 0
        return True

    def decide(self, i, ctx):
        return (self.pick, False) if self.update(i) else (None, False)


class Dual(Rule):
    """C2·C3: 상대 비교로 시장을 고르고(C1과 같음), 고른 시장 점수 < 현금 + cash_out 인 날이 confirm일 연속이면 현금,
    현금일 때 고른 시장 점수 > 현금 + cash_in 인 날이 confirm일 연속이면 그 시장으로."""
    def __init__(self, sc: dict, cash: np.ndarray, kn: Knobs):
        self.rel, self.cash, self.kn = Relative(sc, kn), cash, kn
        self.inv, self.out, self.inn = None, 0, 0

    @property
    def pick(self):
        return self.rel.pick

    def decide(self, i, ctx):
        before = self.rel.pick
        if not self.rel.update(i) or self.cash[i] != self.cash[i]:
            return None, False
        s, c = self.rel.sc[self.pick][i], self.cash[i]
        if self.inv is None:
            self.inv = bool(s > c)
            return (self.pick if self.inv else "C"), False
        if before is not None and self.pick != before:
            self.out = self.inn = 0
        if self.inv:
            self.out = self.out + 1 if s < c + self.kn.cash_out else 0
            if self.out >= self.kn.confirm:
                self.inv, self.out = False, 0
        else:
            self.inn = self.inn + 1 if s > c + self.kn.cash_in else 0
            if self.inn >= self.kn.confirm:
                self.inv, self.inn = True, 0
        return (self.pick if self.inv else "C"), False


class TrendRel(Rule):
    """C4: 시장마다 200일선 위·아래(띠를 넘은 날이 confirm일 연속일 때만 바꿈). 위인 시장이 하나면 그 시장, 둘이면 C1 규칙, 없으면 현금."""
    def __init__(self, sig: dict, ma: dict, sc: dict, kn: Knobs):
        self.lev = {m: sig[m].to_numpy() for m in RISKY}
        self.ma, self.kn, self.rel = ma, kn, Relative(sc, kn)
        self.up = {m: None for m in RISKY}
        self.us = {m: 0 for m in RISKY}
        self.ds = {m: 0 for m in RISKY}

    def decide(self, i, ctx):
        for m in RISKY:
            mv, x = self.ma[m][i], self.lev[m][i]
            if mv != mv or x != x:
                return None, False
            if self.up[m] is None:
                self.up[m] = bool(x > mv)
                continue
            if self.up[m]:
                self.ds[m] = self.ds[m] + 1 if x < mv * (1 - self.kn.band) else 0
                if self.ds[m] >= self.kn.confirm:
                    self.up[m], self.ds[m] = False, 0
            else:
                self.us[m] = self.us[m] + 1 if x > mv * (1 + self.kn.band) else 0
                if self.us[m] >= self.kn.confirm:
                    self.up[m], self.us[m] = True, 0
        if not self.rel.update(i):
            return None, False
        ups = [m for m in RISKY if self.up[m]]
        return ("C" if not ups else ups[0] if len(ups) == 1 else self.rel.pick), False


class DualStop(Rule):
    """C5: C2 + 든 시장이 산 뒤 고점 대비 −L 이하면 다음 날 현금. 돌아가기: C2가 고른 시장이 200일선 × (1 + 띠) 위인 날이
    confirm일 연속이고 손절 뒤 cool일 → 그때 C2의 목표(현금일 수도 있다)로. 손절 중에도 C2의 상태는 계속 갱신한다."""
    def __init__(self, sc: dict, cash: np.ndarray, sig: dict, ma: dict, kn: Knobs, L: float = 0.15):
        self.base, self.L, self.kn = Dual(sc, cash, kn), L, kn
        self.lev = {m: sig[m].to_numpy() for m in RISKY}
        self.ma, self.stopped, self.stop_i, self.streak = ma, False, None, 0

    def decide(self, i, ctx):
        tgt, _ = self.base.decide(i, ctx)
        if tgt is None:
            return None, False
        if not self.stopped:
            h, pk = ctx["held"], ctx.get("peak")
            if h in RISKY and pk and self.lev[h][i] / pk - 1 <= -self.L:
                self.stopped, self.stop_i, self.streak = True, i, 0
                return "C", True
            return tgt, False
        p = self.base.pick
        mv = self.ma[p][i]
        self.streak = self.streak + 1 if (mv == mv and self.lev[p][i] > mv * (1 + self.kn.band)) else 0
        if self.streak >= self.kn.confirm and i - self.stop_i >= self.kn.cool:
            self.stopped = False
            return tgt, False
        return "C", False


def decision_days(days: pd.DatetimeIndex, weekly: bool) -> np.ndarray:
    if not weekly:
        return np.ones(len(days), dtype=bool)
    wk = pd.Series(days.to_period("W-SUN").astype(str), index=days)
    return (wk != wk.shift(-1)).to_numpy()


def simulate(rule: Rule, a: Assets, kn: Knobs, first_i: int) -> list[str]:
    """held[i] = i일 종가 뒤 들고 있는 것. first_i 전에는 현금. 쉬는 기간은 손절이 아니면 지킨다."""
    T = len(a.days)
    dec = decision_days(a.days, kn.weekly)
    sig = {m: a.sig[m].to_numpy() for m in RISKY}
    held, cur, queue, last_dec = ["C"] * T, "C", {}, -10 ** 9
    ctx = {"held": "C", "peak": None}
    for i in range(T):
        if i in queue:
            new = queue.pop(i)
            if new != cur:
                cur = new
                ctx["peak"] = float(sig[cur][i]) if cur in RISKY else None
        elif cur in RISKY and ctx["peak"] is not None and sig[cur][i] == sig[cur][i]:
            ctx["peak"] = max(ctx["peak"], float(sig[cur][i]))
        ctx["held"] = cur
        if i >= first_i and dec[i]:
            tgt, forced = rule.decide(i, ctx)
            after = queue[max(queue)] if queue else cur
            if tgt is not None and tgt != after and (forced or i - last_dec >= kn.cool) and i + kn.lag < T:
                queue[i + kn.lag] = tgt
                last_dec = i
        held[i] = cur
    return held


def legs(h0: str, h1: str) -> int:
    return int(h0 != "C") + int(h1 != "C")


def book(held: list[str], a: Assets, start_i: int, cost: float) -> pd.Series:
    """들고 있는 것으로 날마다 평가액(start_i에 1). 갈아탄 날 종가에 편도 비용 × 다리 수."""
    rets = {m: a.level[m].pct_change(fill_method=None).fillna(0.0).to_numpy() for m in ("U", "K", "C")}
    T = len(held)
    nav = np.full(T, np.nan)
    nav[start_i] = 1.0
    for i in range(start_i + 1, T):
        h0, h1 = held[i - 1], held[i]
        v = nav[i - 1] * (1 + rets[h0][i])
        if h1 != h0:
            v *= 1 - cost * legs(h0, h1)
        nav[i] = v
    return pd.Series(nav, index=a.days)


def book_8020(a: Assets, start_i: int, cost: float, lag: int = 1, w: float = 0.8, lo: float = 0.15, hi: float = 0.25) -> pd.Series:
    """S&P 80 : 코스피200 20. 매년 첫 거래일 종가에 다시 맞추고, 한국 몫이 lo~hi를 벗어난 날의 lag일 뒤 종가에도 다시 맞춘다."""
    ru = a.level["U"].pct_change(fill_method=None).fillna(0.0).to_numpy()
    rk = a.level["K"].pct_change(fill_method=None).fillna(0.0).to_numpy()
    yr = a.days.year.to_numpy()
    T = len(a.days)
    nav = np.full(T, np.nan)
    nav[start_i], su, sk, due = 1.0, w, 1 - w, None
    for i in range(start_i + 1, T):
        su, sk = su * (1 + ru[i]), sk * (1 + rk[i])
        v = su + sk
        if yr[i] != yr[i - 1] or due == i:
            traded = 2 * abs(sk / v - (1 - w))
            v *= 1 - cost * traded
            su, sk, due = v * w, v * (1 - w), None
        elif due is None and not (lo <= sk / v <= hi):
            due = i + lag
        nav[i] = v
    return pd.Series(nav, index=a.days)


def trailing_cagr(nav: pd.Series, i: int, months: int) -> float:
    """i일까지의 평가액으로 지난 months개월 연복리(i일 이후 값은 보지 않는다)."""
    d = nav.index[i]
    past = nav.iloc[: i + 1].loc[: d - pd.DateOffset(months=months)].dropna()
    if past.empty:
        return float("nan")
    v0, v1 = float(past.iloc[-1]), float(nav.iloc[i])
    if not (v0 > 0 and v1 > 0):
        return float("nan")
    return (v1 / v0) ** (12 / months) - 1


def walk_forward(navs: dict[str, pd.Series], helds: dict[str, list[str]], days: pd.DatetimeIndex, kn: Knobs, first_i: int,
                 months: int = 36, margin: float = 0.02, default: str = "C2_DM12") -> tuple[list[str], list[dict]]:
    """W1: 매달 마지막 한국 거래일에 그때까지의 자료로 C1~C5 지난 36개월 연복리 1등을 본다. 새 1등이 지금 따르는 규칙보다 margin 넘게 높으면
    lag일 뒤 종가에 그 규칙의 보유로 맞춘다. 36개월이 쌓이기 전에는 default(C2)를 따른다."""
    T = len(days)
    ym = pd.Series(days.to_period("M").astype(str), index=days)
    m_end = (ym != ym.shift(-1)).to_numpy()
    m_end[-1] = False                              # 마지막 날은 달이 끝났는지 모른다
    start_day = days[first_i]
    follow, sw, held, log = default, {}, [], []
    for i in range(T):
        if i in sw:
            follow = sw.pop(i)
        held.append(helds[follow][i])
        if i >= first_i and m_end[i] and days[i] >= start_day + pd.DateOffset(months=months) and i + kn.lag < T:
            c = {r: trailing_cagr(navs[r], i, months) for r in navs}
            c = {r: v for r, v in c.items() if v == v}
            if not c:
                continue
            best = max(c, key=c.get)
            if best != follow and c[best] > c.get(follow, -1e9) + margin:
                sw[i + kn.lag] = best
                log.append({"date": str(days[i].date()), "from": follow, "to": best})
    return held, log


def first_index(a: Assets, kn: Knobs) -> int:
    """모든 규칙의 신호를 처음 계산할 수 있는 날(12개월 수익·200일선·현금 12개월)."""
    sc, cash = scores(a)
    ok = np.isfinite(sc["U"]) & np.isfinite(sc["K"]) & np.isfinite(cash)
    for m in RISKY:
        ok &= np.isfinite(a.sig[m].rolling(kn.ma).mean().to_numpy())
    idx = np.flatnonzero(ok)
    if not len(idx):
        raise ValueError("신호를 계산할 수 있는 날이 없다(자료가 12개월보다 짧다)")
    return int(idx[0])


def run_rules(a: Assets, kn: Knobs, ids: list[str] | None = None) -> dict:
    """15줄 전부(또는 ids)를 같은 틀로. 반환: {id: {"nav", "held"(없으면 None), "wf"}}."""
    ids = ids or ALL_IDS
    fi = first_index(a, kn)
    ma = {m: a.sig[m].rolling(kn.ma).mean().to_numpy() for m in RISKY}
    sc12, cash12 = scores(a)
    scb, cashb = scores(a, blend=True)
    mk = {
        "B_SPX": lambda: Hold("U"), "B_K200": lambda: Hold("K"),
        "S_SPX10": lambda: Stop("U", 0.10, a.sig, ma, kn), "S_SPX15": lambda: Stop("U", 0.15, a.sig, ma, kn),
        "S_SPX20": lambda: Stop("U", 0.20, a.sig, ma, kn), "S_K20010": lambda: Stop("K", 0.10, a.sig, ma, kn),
        "S_K20015": lambda: Stop("K", 0.15, a.sig, ma, kn), "S_K20020": lambda: Stop("K", 0.20, a.sig, ma, kn),
        "C1_RM12": lambda: Relative(sc12, kn), "C2_DM12": lambda: Dual(sc12, cash12, kn), "C3_DMB": lambda: Dual(scb, cashb, kn),
        "C4_TRM": lambda: TrendRel(a.sig, ma, sc12, kn), "C5_DMS": lambda: DualStop(sc12, cash12, a.sig, ma, kn),
    }
    out = {}
    need = set(ids) | ({"C1_RM12", "C2_DM12", "C3_DMB", "C4_TRM", "C5_DMS"} if "W1_WF" in ids else set())
    for rid in [r for r in ALL_IDS if r in need]:
        if rid == "B_8020":
            out[rid] = {"nav": book_8020(a, fi, kn.cost, kn.lag), "held": None}
        elif rid == "W1_WF":
            continue
        else:
            h = simulate(mk[rid](), a, kn, fi)
            out[rid] = {"nav": book(h, a, fi, kn.cost), "held": h}
    if "W1_WF" in ids:
        cs = ["C1_RM12", "C2_DM12", "C3_DMB", "C4_TRM", "C5_DMS"]
        h, log = walk_forward({r: out[r]["nav"] for r in cs}, {r: out[r]["held"] for r in cs}, a.days, kn, fi)
        out["W1_WF"] = {"nav": book(h, a, fi, kn.cost), "held": h, "wf": log}
    return {k: v for k, v in out.items() if k in ids} | {"_first_i": fi}


# ---------------------------------------------------------------- 평가

def start_costs(r: dict, starts: pd.DatetimeIndex, a: Assets, cost: float) -> pd.Series:
    if r["held"] is None:
        return pd.Series(cost, index=starts)
    hs = pd.Series(r["held"], index=a.days).reindex(starts)
    return pd.Series(np.where(hs.to_numpy() != "C", cost, 0.0), index=starts)


def evaluate(res: dict, a: Assets, kn: Knobs) -> dict:
    """줄마다 1년 구간·사슬·연복리·낙폭·갈아탄 횟수·보유 비율. 기준은 B_SPX."""
    starts = W.month_starts(a.days, FIRST_WINDOW)
    out = {}
    for rid, r in res.items():
        if rid.startswith("_"):
            continue
        sc = start_costs(r, starts, a, kn.cost)
        w = W.window_returns(r["nav"], starts, sc)
        m = W.monthly_returns(r["nav"], starts)
        nav = r["nav"].loc[starts[0]:]
        held = pd.Series(r["held"], index=a.days).loc[starts[0]:] if r["held"] is not None else None
        yrs = W.years_between(nav.index[0], nav.index[-1])
        out[rid] = {"w": w, "m": m, "nav": nav, "chain": W.chain_mean(w),
                    "cagr": W.continuous_cagr(r["nav"], starts[0], None, float(sc.iloc[0])), "mdd": W.max_drawdown(nav),
                    "worst_1y": float(w.min()) if len(w) else float("nan"),
                    "switches_per_year": (float((held != held.shift()).iloc[1:].sum()) / yrs) if held is not None else None,
                    "share": ({k: float(v) for k, v in held.value_counts(normalize=True).items()} if held is not None else {"U": 0.8, "K": 0.2})}
    b = out["B_SPX"]
    for rid, e in out.items():
        e["win"] = W.win_rate(e["w"], b["w"])
        e["chain_diff"] = e["chain"] - b["chain"]
    return out


def sub_tables(ev: dict) -> dict:
    """구간별 보고(판정 근거 아님): ① 2011-02~2019-12 시작 ② 2020-01~2025-06 ③ 봉인 2025-07~ ④ 1월 시작만."""
    groups = {"① 2011-02~2019-12": lambda ix: ix < "2020-01-01", "② 2020-01~2025-06": lambda ix: (ix >= "2020-01-01") & (ix < "2025-07-01"),
              "③ 봉인 2025-07~": lambda ix: ix >= "2025-07-01", "④ 1월 시작만": lambda ix: ix.month == 1}
    bw = ev["B_SPX"]["w"]
    out = {}
    for rid, e in ev.items():
        row = {}
        for g, f in groups.items():
            w = e["w"][f(e["w"].index)]
            b = bw[f(bw.index)]
            row[g] = {"n": int(len(w)), "win": W.safe(W.win_rate(w, b)), "chain_diff": W.safe(W.chain_mean(w) - W.chain_mean(b)) if len(w) else None}
        out[rid] = row
    return out


def dsr_table(ev: dict, n_trials: int) -> dict:
    """DSR: 날마다 (규칙 − B_SPX) 수익. 시도 간 분산은 이번 12줄의 일 초과 샤프 분산(1/T보다 작으면 1/T)."""
    from quant.lab.metrics import deflated_sharpe_excess, excess_sharpe
    b = ev["B_SPX"]["nav"]
    srs = [excess_sharpe(ev[r]["nav"], b) for r in TRIAL_IDS if r in ev]
    srs = [s for s in srs if s == s]
    T = max(len(b) - 1, 1)
    var = max(float(np.var(srs, ddof=1)) if len(srs) > 1 else 0.0, 1.0 / T)
    out = {}
    for r in TRIAL_IDS:
        if r in ev:
            out[r] = {"dsr": deflated_sharpe_excess(ev[r]["nav"], b, n_trials, var), "dsr_n12": deflated_sharpe_excess(ev[r]["nav"], b, ROUND_TRIALS, var),
                      "ex_sharpe_ann": excess_sharpe(ev[r]["nav"], b) * math.sqrt(252)}
    return {"rows": out, "trial_var": var, "T": T, "n_trials": n_trials}


def block_check(ev: dict) -> dict:
    """(d) 한 번 덕: 초과가 가장 컸던 연속 12개 시작 구간을 빼도 사슬 연복리가 B_SPX보다 높나."""
    out = {}
    bw = ev["B_SPX"]["w"]
    for r in TRIAL_IDS:
        if r not in ev:
            continue
        blk = W.best_block(ev[r]["w"], bw)
        d = W.chain_mean(W.without_block(ev[r]["w"], blk)) - W.chain_mean(W.without_block(bw, blk))
        out[r] = {"block": [str(blk[0].date()), str(blk[1].date())] if blk else None, "chain_diff_without": W.safe(d), "pass": bool(d == d and d > 0)}
    return out


def verdicts(ev: dict, dsr: dict, blk: dict, rob: dict) -> dict:
    out = {}
    for r in TRIAL_IDS:
        if r not in ev:
            continue
        e = ev[r]
        a_ok = bool(e["win"] == e["win"] and e["win"] >= TH_WIN)
        b_ok = bool(e["chain_diff"] == e["chain_diff"] and e["chain_diff"] > 0)
        c_ok = bool((dsr["rows"].get(r, {}).get("dsr") or 0) >= TH_DSR)
        sign = np.sign(e["chain_diff"])
        e_ok = all(np.sign((rob.get(k, {}).get(r) or {}).get("chain_diff", float("nan"))) == sign for k in ("① 주 1회", "② 체결 d+2"))
        f_ok = bool(((rob.get("③ 비용 0.30%", {}).get(r) or {}).get("chain_diff") or -1) > 0)
        out[r] = {"a": a_ok, "b": b_ok, "c": c_ok, "d": blk.get(r, {}).get("pass", False), "e": bool(e_ok), "f": f_ok}
        out[r]["pass"] = a_ok and b_ok and c_ok
        out[r]["promote"] = out[r]["pass"] and out[r]["d"] and out[r]["e"] and out[r]["f"]
    return out


def conclude(ev: dict, ver: dict) -> list[str]:
    """미리 적은 결론 틀(설계 #259)."""
    lines = []
    passed = [r for r, v in ver.items() if v["pass"]]
    if not passed:
        lines.append("국장·미장·현금 갈아타기는 S&P 원화 보유를 이기지 못했다. 기본값은 S&P 보유 + 자동 적립.")
    sp = [r for r in ("S_SPX10", "S_SPX15", "S_SPX20") if r in ev]
    if sp and all(ev[r]["chain_diff"] < 0 for r in sp):
        lines.append("S&P 손절은 연복리를 깎는다(" + " · ".join(f"−{r[-2:]}% {ev[r]['chain_diff'] * 100:+.2f}%p" for r in sp) + ").")
    for r in passed:
        v = ver[r]
        if not v["promote"]:
            why = [k for k, lab in (("d", "한 번의 급등"), ("e", "확인 주기·체결 시점"), ("f", "비용")) if not v[k]]
            lines.append(f"보류 — {r}: " + ", ".join({'d': '한 번 덕', 'e': '주기·시점에 민감', 'f': '비용에 약함'}[k] for k in why) + "에 기댄다.")
    best = max((r for r in ver if ver[r]["promote"]), key=lambda r: ev[r]["chain_diff"], default=None)
    if best:
        lines.append(f"모의투자 후보 1개: {best}(사슬 연복리 차이 {ev[best]['chain_diff'] * 100:+.2f}%p). 신호 기록(주문 없음)부터 — 모의계좌는 사람이 정한다.")
    return lines


# ---------------------------------------------------------------- 관문(잠그기 전, 봉인 안 읽음, 수익 판정 없음)

def k_series(idx: pd.DataFrame) -> tuple[pd.Series | None, pd.Series | None, str | None]:
    """KRX 지수 표 → (코스피 200 총수익, 코스피 200 가격, 총수익 지수 이름)."""
    if idx is None or idx.empty:
        return None, None, None
    nm = idx["name"].astype(str).str.strip()
    norm = nm.str.replace(" ", "").str.upper()

    def ser(mask):
        g = idx[mask & idx["close"].notna()]
        return g.groupby("date")["close"].last().astype(float).sort_index() if len(g) else None

    price = ser(nm == "코스피 200")
    trn = sorted({n for n, z in zip(nm, norm) if z == "코스피200TR"})        # 원화 총수익 지수만(USD·NTR·25/50 등 다른 지수는 아니다 — 관문 1회차에서 잘못 집음)
    tr_name = trn[0] if trn else None
    return (ser(nm == tr_name) if tr_name else None), price, tr_name


def etf_trading_days(etf: pd.DataFrame) -> pd.DatetimeIndex:
    """ETF 자료로 본 한국 거래일: 069500이 거래대금 > 0이고, 바로 앞 날과 (종가·거래대금)이 같지 않은 날.
    ETF 서비스는 휴장일에도 줄을 준다(받기 요약: 휴장일 0일) — 휴장일 줄은 값이 비었거나 앞 날을 되풀이하므로 뺀다."""
    if etf is None or not len(etf):
        return pd.DatetimeIndex([])
    k = etf[etf["code"] == "069500"].assign(date=lambda x: pd.to_datetime(x["date"])).sort_values("date")
    k = k[k["close"].notna() & (k["value"].fillna(0) > 0)]
    same = (k["close"] == k["close"].shift()) & (k["value"] == k["value"].shift())
    return pd.DatetimeIndex(k.loc[~same, "date"])


def kr_calendar(idx: pd.DataFrame, etf: pd.DataFrame) -> pd.DatetimeIndex:
    """한국 거래일 = 지수 서비스가 줄을 준 날 ∪ ETF로 본 거래일(서로 독립인 두 출처 — G1이 K 빠진 날을 잡게)."""
    ds = set(pd.to_datetime(idx["date"])) if idx is not None and len(idx) else set()
    ds |= set(etf_trading_days(etf))
    return pd.DatetimeIndex(sorted(ds))


def pick_sp_etf(etf: pd.DataFrame) -> tuple[pd.Series | None, dict]:
    """G2용 국내 상장 S&P500 ETF: 환노출(이름에 (H)·선물 없음)·레버리지·인버스·커버드 아님, 2021 전 상장.
    설계는 '순자산 1위'지만 분배형 가격은 총수익 U보다 분배금만큼 처진다 → 이름에 TR이 든 것을 먼저 고르고(분배 없음), 그 안에서 순자산 1위."""
    if etf is None or etf.empty:
        return None, {"이유": "ETF 자료 없음"}
    e = etf[etf["code"] != "069500"].copy()
    e["date"] = pd.to_datetime(e["date"])
    nm = e["name"].astype(str).str.replace(" ", "").str.upper()
    sp = nm.str.contains("S&P500", regex=False) | e.get("index_name", pd.Series("", index=e.index)).astype(str).str.replace(" ", "").str.upper().str.contains("S&P500", regex=False)
    e, nm = e[sp], nm[sp]                                                   # 코스피 200 TR 추종 등 다른 ETF는 빼고 S&P500만
    bad = nm.str.contains("(H)", regex=False) | nm.str.contains("선물") | nm.str.contains("레버리지") | nm.str.contains("인버스") | nm.str.contains("커버드") | nm.str.contains("2X")
    e = e[~bad & e["close"].notna()]
    first = e.groupby("code")["date"].min()
    cands = first[first < pd.Timestamp("2021-01-01")].index
    if not len(cands):
        return None, {"이유": "2021 전 상장 환노출 S&P500 ETF 없음"}
    e = e[e["code"].isin(cands)]
    d0 = e[e["date"] >= "2021-01-01"]["date"].min()
    na = e[e["date"] == d0].set_index("code")["net_assets"].astype(float)
    is_tr = e.groupby("code")["name"].last().astype(str).str.replace(" ", "").str.upper().str.contains("TR")
    pool = [c for c in na.index if is_tr.get(c, False)] or list(na.index)
    code = max(pool, key=lambda c: na.get(c, 0.0) if na.get(c, 0.0) == na.get(c, 0.0) else 0.0)
    s = e[e["code"] == code].groupby("date")["close"].last().astype(float).sort_index()
    return s, {"고른 기준": "TR(분배 없음) 우선 → 순자산 1위" if is_tr.get(code, False) else "순자산 1위(분배형 — 연 차이에 분배금이 섞임)",
               "후보 수": int(len(cands)), "총수익형": bool(is_tr.get(code, False))}


def nav_tr(nav: pd.Series, ref: pd.Series, gap: float = -0.003) -> tuple[pd.Series, int]:
    """분배금 다시 넣기: NAV 하루 수익이 기준 총수익보다 gap(−0.3%) 넘게 낮은 날을 분배락으로 보고 그날은 기준 수익으로 바꾼다."""
    j = pd.concat([nav, ref], axis=1, keys=["n", "r"]).dropna()
    rn, rr = j["n"].pct_change(), j["r"].pct_change()
    dist = (rn - rr) < gap
    adj = rn.where(~dist, rr).fillna(0.0)
    return (1 + adj).cumprod(), int(dist.sum())


def ann_diff(a: pd.Series, b: pd.Series) -> float:
    j = pd.concat([a, b], axis=1, keys=["a", "b"]).dropna()
    if len(j) < 20:
        return float("nan")
    yrs = W.years_between(j.index[0], j.index[-1])
    return float((j["a"].iloc[-1] / j["a"].iloc[0]) ** (1 / yrs) - (j["b"].iloc[-1] / j["b"].iloc[0]) ** (1 / yrs))


def max_gap_weekdays(s: pd.Series, start: pd.Timestamp, end: pd.Timestamp) -> int:
    """관측이 없는 평일이 가장 길게 이어진 수."""
    obs = set(pd.to_datetime(s.dropna().index))
    run, best = 0, 0
    for d in pd.bdate_range(start, end):
        run = 0 if d in obs else run + 1
        best = max(best, run)
    return best


def signal_snapshot(a: Assets, i: int) -> tuple:
    sc, cash = scores(a)
    scb, cashb = scores(a, blend=True)
    ma = {m: a.sig[m].rolling(200).mean().iloc[i] for m in RISKY}
    vals = (a.sig["U"].iloc[i], a.sig["K"].iloc[i], sc["U"][i], sc["K"][i], cash[i], scb["U"][i], scb["K"][i], cashb[i], ma["U"], ma["K"])
    return tuple(round(float(v), 12) if v == v else None for v in vals)


def timing_test(k: pd.Series, spy: pd.Series, fx: pd.Series, rate: pd.Series, n: int = 50, seed: int = 259, strict: bool = True,
                k_kind: str = K_NAV) -> dict:
    """G5: 미국 날짜 d 이후의 SPY·환율, 한국 d+1 이후의 K, d에 아직 못 쓰는 달(두 달 늦춤 → d의 달 − 1부터)의 금리를 아무 값으로 바꿔도
    d의 신호가 같아야 한다(판정 #265 ④: 금리도 흔든다). strict=False 판(같은 날 미국 값)은 실패해야 한다."""
    def build(k_, spy_, fx_, rate_):
        a_ = build_assets(k_, spy_, fx_, rate_, k_kind=k_kind)
        if not strict:
            a_.sig["U"] = with_fee(us_on_kr(spy_, fx_, a_.days, strict=False).ffill(), FEES["U"])
        return a_
    base = build(k, spy, fx, rate)
    days = base.days
    rng = np.random.default_rng(seed)
    pool = np.arange(260, len(days) - 2)
    pick = np.sort(rng.choice(pool, size=min(n, len(pool)), replace=False)) if len(pool) else []
    same = 0
    for i in pick:
        d = days[i]
        k2 = k.copy()
        k2[k2.index > d] = k2[k2.index > d] * rng.uniform(0.5, 1.5)
        spy2, fx2, rate2 = spy.copy(), fx.copy(), rate.copy()
        spy2[spy2.index >= d] = spy2[spy2.index >= d] * rng.uniform(0.5, 1.5)
        fx2[fx2.index >= d] = fx2[fx2.index >= d] * rng.uniform(0.8, 1.2)
        unknown = pd.DatetimeIndex(rate2.index).to_period("M") >= d.to_period("M") - 1
        rate2[unknown] = rate2[unknown] * rng.uniform(0.2, 3.0)
        same += signal_snapshot(base, i) == signal_snapshot(build(k2, spy2, fx2, rate2), i)
    return {"표본": int(len(pick)), "같음": int(same), "비율": (same / len(pick)) if len(pick) else float("nan")}


def proxy_k(k_px: pd.Series, div: float = K_DIV_PROXY) -> pd.Series:
    return k_px * pd.Series((1 + div / 252) ** np.arange(len(k_px)), index=k_px.index)


def kodex_k(idx: pd.DataFrame, etf: pd.DataFrame) -> tuple[pd.Series | None, dict]:
    """판정 #265 ①: K = KODEX 200(069500) NAV + 분배금 다시 넣기. 분배락은 NAV 하루 수익이 기준(총수익 지수, 없으면 가격 + 1.2%)보다
    폭(총수익 기준 −0.3%, 가격 기준 −0.1%) 넘게 낮은 날로 보고 그날만 기준 수익으로 바꾼다. 날짜는 지수가 있는 한국 거래일만(ETF 휴장일 줄 빠짐)."""
    k_tr, k_px, _ = k_series(idx)
    if etf is None or not len(etf) or k_px is None:
        return None, {"이유": "KODEX 200 또는 코스피 200 자료 없음"}
    kx = etf[etf["code"] == "069500"]
    if kx["nav"].notna().sum() <= 250:
        return None, {"이유": "KODEX 200(069500) NAV 없음"}
    nav = kx.assign(date=pd.to_datetime(kx["date"])).groupby("date")["nav"].last().astype(float).sort_index()
    ref = k_tr if k_tr is not None else proxy_k(k_px)
    ntr, ndist = nav_tr(nav, ref, gap=-0.003 if k_tr is not None else -0.001)
    return ntr, {"분배락으로 본 날": ndist, "기준": "코스피 200 TR" if k_tr is not None else "코스피 200 가격 + 1.2%"}


def real_tr(etf: pd.DataFrame) -> pd.Series | None:
    """코스피 200 TR 추종 ETF 줄의 기초지수 값(= 실제 총수익 지수, 2017-11~). 여러 ETF면 날마다 중앙값."""
    if etf is None or not len(etf) or "index_name" not in etf:
        return None
    from quant.kr.krx_index import tr200
    t = etf[[tr200(n, i) for n, i in zip(etf["name"], etf["index_name"])]]
    if not len(t) or t["index_close"].notna().sum() <= 250:
        return None
    return t.assign(date=pd.to_datetime(t["date"])).groupby("date")["index_close"].median().astype(float).sort_index()


def tr_sp_etf(etf: pd.DataFrame) -> tuple[pd.Series | None, dict]:
    """판정 #265 ②의 총수익형 국내 S&P500 ETF(상장일 무관): 이름이 TR로 끝나고 환노출·레버리지·인버스 아님, 자료가 가장 긴 것."""
    if etf is None or not len(etf):
        return None, {"이유": "ETF 자료 없음"}
    e = etf[etf["code"] != "069500"].assign(date=lambda x: pd.to_datetime(x["date"]))
    n = e["name"].astype(str).str.replace(" ", "").str.upper()
    ok = n.str.contains("S&P500", regex=False) & n.str.endswith("TR") & ~n.str.contains("(H)", regex=False) & ~n.str.contains("레버리지") & ~n.str.contains("인버스")
    e = e[ok & e["close"].notna()]
    if not len(e):
        return None, {"이유": "총수익형 S&P500 ETF 없음"}
    c = e.groupby("code")["date"].count().idxmax()
    s = e[e["code"] == c].groupby("date")["close"].last().astype(float).sort_index()
    return s, {"기간": [str(s.index[0].date()), str(s.index[-1].date())]}


def gates(idx: pd.DataFrame, etf: pd.DataFrame, spy: pd.Series, fx: pd.Series, rate: pd.Series, *, until: pd.Timestamp = SEAL - pd.Timedelta(days=1),
          rate_info: dict | None = None) -> dict:
    """G1~G5(판정 #265로 고친 잣대). 모든 입력을 until까지 자른 뒤에만 본다(봉인 안 읽음). 수익 판정이 아니라 자료가 맞는지만.
    - G1: K(KODEX 200 총수익)가 한국 거래일의 99% 이상
    - G2: 총수익형 국내 S&P ETF와 U의 월 수익 상관 ≥ 0.95, 연 차이 ≤ 0.5%p(일 상관은 보고만 — 서울·뉴욕 종가 시계가 다르다)
    - G3: K와 실제 코스피 200 TR(TR 추종 ETF의 기초지수 값, 2017-11~)의 연 차이 ≤ 0.5%p
    - G4: 환율 빈 평일 ≤ 5, 금리 빈 달 없음
    - G5: 시점 규칙(금리 포함) 100% 같음, 일부러 당긴 판은 실패"""
    idx = idx[pd.to_datetime(idx["date"]) <= until] if idx is not None and len(idx) else idx
    etf = etf[pd.to_datetime(etf["date"]) <= until] if etf is not None and len(etf) else etf
    spy, fx = spy.loc[:until], fx.loc[:until]
    rate = rate.loc[:until]
    k_tr, k_px, tr_name = k_series(idx)
    cal = kr_calendar(idx, etf)
    cal = cal[cal >= DATA_START]
    idx_days = set(pd.to_datetime(idx["date"])) if idx is not None and len(idx) else set()
    g = {}
    k_use, kinfo = kodex_k(idx, etf)
    cov = float(k_use.reindex(cal).notna().mean()) if k_use is not None and len(cal) else 0.0
    g["G1"] = {"pass": cov >= 0.99, "덮은 비율": cov, "한국 거래일": int(len(cal)), "K 종류": K_NAV, **kinfo,
               "시작": str(cal[0].date()) if len(cal) else None, "ETF로만 거래일인 날": int(sum(1 for d in cal if d not in idx_days)),
               "지수 서비스의 원화 TR 이름": tr_name}
    if k_use is None or not g["G1"]["pass"]:
        for x in ("G2", "G3", "G4", "G5"):
            g[x] = {"pass": False, "이유": "G1 미달 — K 없음"}
        g["pass"] = False
        return g
    a = build_assets(k_use, spy, fx, rate, k_kind=K_NAV)
    # G2
    s2, i2 = tr_sp_etf(etf)
    if s2 is not None:
        u = a.level["U"]
        mon = lambda x: x.resample("ME").last().pct_change()  # noqa: E731
        jm = pd.concat([mon(s2), mon(u.loc[s2.index[0]:s2.index[-1]])], axis=1).dropna()
        jd = pd.concat([s2.pct_change(), u.reindex(s2.index).pct_change()], axis=1).dropna()
        corr_m = float(jm.corr().iloc[0, 1]) if len(jm) > 12 else float("nan")
        dd = ann_diff(s2, u.loc[s2.index[0]:])
        g["G2"] = {"pass": bool(corr_m == corr_m and corr_m >= 0.95 and abs(dd) <= 0.005), "월 수익 상관": corr_m, "연 차이(ETF−U)": dd, **i2,
                   "참고: 일 상관": float(jd.corr().iloc[0, 1]) if len(jd) > 20 else None, "월 수": int(len(jm))}
        try:                                                                  # 판정 #265 ⑥(보고만, 시도 0): 체결하는 날의 잡음 — 국내 ETF 실제 하루 수익과 U의 차이
            dif = (jd.iloc[:, 0] - jd.iloc[:, 1]).abs()
            big = jd.iloc[:, 1].abs() >= 0.02
            g["G2"]["참고: 체결 괴리(하루 |ETF−U|)"] = {"전체 평균": float(dif.mean()), "전체 95분위": float(dif.quantile(0.95)),
                                                      "U가 ±2% 넘게 움직인 날 수": int(big.sum()), "그날 평균": float(dif[big].mean()) if big.any() else None,
                                                      "그날 95분위": float(dif[big].quantile(0.95)) if big.sum() >= 5 else None}
        except Exception as e:  # noqa: BLE001 — 보고 전용
            g["G2"]["참고: 체결 괴리(하루 |ETF−U|)"] = {"오류": type(e).__name__}
    else:
        g["G2"] = {"pass": False, **i2}
    sp, info = pick_sp_etf(etf)                                               # 보고만: 설계 처음 고른 분배형(2021 전 상장)
    if sp is not None:
        g["G2"]["참고: 분배형 순자산 1위 연 차이"] = ann_diff(sp.loc["2021-01-01":], a.level["U"].loc["2021-01-01":])
    # G3
    tri = real_tr(etf)
    if tri is not None:
        dd3 = ann_diff(a.level["K"], tri)
        g["G3"] = {"pass": bool(dd3 == dd3 and abs(dd3) <= 0.005), "연 차이(K−실제 TR)": dd3, "기간": [str(tri.index[0].date()), str(tri.index[-1].date())],
                   "참고: 가격+1.2% − 실제 TR(연)": ann_diff(proxy_k(k_px), tri) if k_px is not None else None}
    else:
        g["G3"] = {"pass": False, "이유": "코스피 200 TR 추종 ETF의 기초지수 값 없음"}
    # G4
    fx_gap = max_gap_weekdays(fx, DATA_START - pd.Timedelta(days=400), until)
    rm = rate.copy()
    rm.index = pd.DatetimeIndex(rm.index).to_period("M")
    need = pd.period_range(DATA_START.to_period("M") - 14, until.to_period("M") - 1, freq="M")
    miss = [str(p) for p in need if p not in set(rm.dropna().index)]
    g["G4"] = {"pass": bool(fx_gap <= 5 and len(miss) == 0), "환율 최장 빈 평일": fx_gap, "금리 빈 달": miss[:12], **({"금리 발표(첫 값)": rate_info} if rate_info else {})}
    # G5
    t1, t0 = timing_test(k_use, spy, fx, rate), timing_test(k_use, spy, fx, rate, n=20, strict=False)
    g["G5"] = {"pass": bool(t1["비율"] == 1.0 and t0["비율"] < 1.0), "시점 규칙(금리 포함)": t1, "일부러 당긴 판(실패해야 함)": t0}
    g["pass"] = all(g[x]["pass"] for x in ("G1", "G2", "G3", "G4", "G5"))
    g["_k"] = (k_use, K_NAV)
    return g


# ---------------------------------------------------------------- 보고

def pct(v, d=1):
    return "—" if v is None or v != v else f"{v * 100:.{d}f}%"


def pp(v, d=2):
    return "—" if v is None or v != v else f"{v * 100:+.{d}f}%p"


def table(meta: dict, g: dict, ev: dict | None = None, dsr: dict | None = None, blk: dict | None = None, rob: dict | None = None,
          ver: dict | None = None, subs: dict | None = None, boot: dict | None = None, extra: dict | None = None, con: list[str] | None = None) -> str:
    md = [f"# 실험실 10차(설계 #{PLAN_ISSUE}) — 국장·미장·현금 매일 판단 vs S&P500 원화 보유", "",
          f"코드 {meta.get('code_version')} · 자료 끝 {meta.get('data_date')} · 누적 시도 {meta.get('n_trials')} · 세금 0(연금저축류) 기준 · 비용 편도 {COST:.2%}", "",
          "## 자료 관문(잠그기 전, 봉인 2025-07~ 안 읽음)", ""]
    for x in ("G1", "G2", "G3", "G4", "G5"):
        v = {k: vv for k, vv in (g.get(x) or {}).items() if k != "pass"}
        md.append(f"- {x} {'통과' if (g.get(x) or {}).get('pass') else '미달'}: {json.dumps(v, ensure_ascii=False, default=str)}")
    if ev is None:
        md += ["", "숫자 계산 없음(관문만 또는 관문 미달 — 잠그지 않음)."]
        return "\n".join(md) + "\n"
    n_ind = len(ev["B_SPX"]["w"]) // 12
    md += ["", f"## 15줄 (1년 구간 {len(ev['B_SPX']['w'])}개, 독립 1년은 약 {n_ind}개 — 이긴 비율 60%는 '{n_ind}번 중 {round(n_ind * 0.6)}번' 정도의 힘)", "",
           "| id | 무엇 | (a) 이긴 비율 | (b) 사슬 연복리 | B_SPX 대비 | 끊김 없는 연복리 | (c) DSR(375) | DSR(12 참고) | 최대 낙폭 | 최악 1년 | 갈아탄 횟수/년 | 보유 U·K·C | 합격 |",
           "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    num = lambda v, f: "—" if v is None or v != v else format(v, f)  # noqa: E731
    for r in ALL_IDS:
        if r not in ev:
            continue
        e, d = ev[r], (dsr or {}).get("rows", {}).get(r, {})
        sh = e["share"]
        v = (ver or {}).get(r)
        ok = "기준선" if v is None else ("**합격**" if v["pass"] else "탈락") + ("·후보" if v.get("promote") else "")
        win = pct(e["win"], 0) if r != "B_SPX" else "—"
        diff = pp(e["chain_diff"]) if r != "B_SPX" else "—"
        share = f"{sh.get('U', 0):.0%}·{sh.get('K', 0):.0%}·{sh.get('C', 0):.0%}"
        md.append(f"| {r} | {HYP[r]} | {win} | {pct(e['chain'])} | {diff} | {pct(e['cagr'])} | {num(d.get('dsr'), '.2f')} | {num(d.get('dsr_n12'), '.2f')} | "
                  f"{pct(e['mdd'], 0)} | {pct(e['worst_1y'], 0)} | {num(e['switches_per_year'], '.1f')} | {share} | {ok} |")
    if ver:
        md += ["", "## 추가 확인(모의투자에 올리기 전)", "", "| id | (a) | (b) | (c) | (d) 한 번 덕 아님 | (e) 주 1회·d+2 부호 같음 | (f) 비용 0.30% | 블록 뺀 사슬 차이 |", "|---|---|---|---|---|---|---|---|"]
        for r, v in ver.items():
            mk = lambda b: "○" if b else "×"  # noqa: E731
            md.append(f"| {r} | {mk(v['a'])} | {mk(v['b'])} | {mk(v['c'])} | {mk(v['d'])} | {mk(v['e'])} | {mk(v['f'])} | {pp((blk or {}).get(r, {}).get('chain_diff_without'))} |")
    if rob:
        md += ["", "## 견고성(보고만, 고르기·판정에 안 씀) — 사슬 연복리 B_SPX 대비", "", "| id | " + " | ".join(rob) + " |", "|---|" + "---|" * len(rob)]
        for r in TRIAL_IDS:
            md.append(f"| {r} | " + " | ".join(pp((rob[k].get(r) or {}).get("chain_diff")) for k in rob) + " |")
    if subs:
        gs = list(next(iter(subs.values())).keys())
        md += ["", "## 구간별(판정 근거 아님) — 이긴 비율 / 사슬 차이 (구간 수)", "", "| id | " + " | ".join(gs) + " |", "|---|" + "---|" * len(gs)]
        for r in ALL_IDS:
            if r in subs and r != "B_SPX":
                md.append(f"| {r} | " + " | ".join(f"{pct(subs[r][x]['win'], 0)} / {pp(subs[r][x]['chain_diff'])} ({subs[r][x]['n']})" for x in gs) + " |")
    if boot:
        md += ["", "## 불확실성(정상 블록 부트스트랩: 월, 평균 블록 12개월, 5,000번, 시드 20261202)", "",
               "| id | 이긴 비율 90% 구간 | 사슬 차이 90% 구간 | P(사슬 차이 > 0) |", "|---|---|---|---|"]
        for r, b in boot.items():
            if "win_rate_90" in b:
                md.append(f"| {r} | {pct(b['win_rate_90'][0], 0)} ~ {pct(b['win_rate_90'][1], 0)} | {pp(b['chain_diff_90'][0])} ~ {pp(b['chain_diff_90'][1])} | {b['p_chain_diff_pos']:.0%} |")
    if extra:
        md += ["", "## 참고", ""] + [f"- {k}: {json.dumps(v, ensure_ascii=False, default=str)}" for k, v in extra.items()]
    if con:
        md += ["", "## 미리 적은 결론", ""] + [f"- {x}" for x in con]
    return "\n".join(md) + "\n"


def plain(v):
    if isinstance(v, dict):
        return {str(k): plain(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [plain(x) for x in v]
    if isinstance(v, (np.floating, float)):
        f = float(v)
        return None if f != f or math.isinf(f) else f
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.bool_,)):
        return bool(v)
    if isinstance(v, (pd.Timestamp,)):
        return str(v.date())
    return v


# ---------------------------------------------------------------- 실행

@dataclass
class Inputs:
    idx: pd.DataFrame
    etf: pd.DataFrame
    spy: pd.Series
    fx: pd.Series
    rate: pd.Series
    meta: dict = field(default_factory=dict)


def measure(inp: Inputs, k: pd.Series, kind: str = K_NAV, log=print) -> dict:
    """잠근 뒤에만 부른다: 15줄 + 견고성 ①~⑥ + 평가. 봉인 구간까지 다 쓴다(사람 결정 2026-12-02)."""
    base_kn = Knobs()
    a = build_assets(k, inp.spy, inp.fx, inp.rate, k_kind=kind)
    res = run_rules(a, base_kn)
    ev = evaluate(res, a, base_kn)
    log(f"15줄 계산 끝(첫 신호일 {a.days[res['_first_i']].date()})")
    rob = {}
    variants = {"① 주 1회": (a, replace(base_kn, weekly=True, confirm=1)), "② 체결 d+2": (a, replace(base_kn, lag=2)),
                "③ 비용 0.30%": (a, replace(base_kn, cost=0.003)),
                "④ 신호 환율 하루 늦춤": (build_assets(k, inp.spy, inp.fx, inp.rate, fx_lag_sig=1, k_kind=kind), base_kn)}
    _, k_px, _ = k_series(inp.idx)
    if k_px is not None:
        variants["⑤ K = 가격 + 1.2%(처음 대체값)"] = (build_assets(k_px, inp.spy, inp.fx, inp.rate, k_div=K_DIV_PROXY, k_kind="가격+1.2%"), base_kn)
    variants["⑥ U 보수 0.25%(원천징수 빼기 전)"] = (build_assets(k, inp.spy, inp.fx, inp.rate, k_kind=kind, u_fee=0.0025), base_kn)
    for name, (av, kn) in variants.items():
        rv = run_rules(av, kn, ["B_SPX"] + TRIAL_IDS)
        evv = evaluate(rv, av, kn)
        rob[name] = {r: {"chain_diff": W.safe(evv[r]["chain_diff"]), "win": W.safe(evv[r]["win"])} for r in TRIAL_IDS if r in evv}
        log(f"견고성 {name} 끝")
    dsr = dsr_table(ev, N_TRIALS)
    blk = block_check(ev)
    ver = verdicts(ev, dsr, blk, rob)
    subs = sub_tables(ev)
    boot = {r: W.bootstrap(ev[r]["m"], ev["B_SPX"]["m"]) for r in ALL_IDS if r != "B_SPX"}
    log("부트스트랩 끝")
    wf = res.get("W1_WF", {}).get("wf", [])
    return {"a": a, "ev": ev, "rob": rob, "dsr": dsr, "blk": blk, "ver": ver, "subs": subs, "boot": boot, "wf": wf, "first_i": res["_first_i"]}


def first_release(raw: pd.DataFrame) -> tuple[pd.Series, dict]:
    """판정 #265 ④: 월마다 **처음 발표된 값**(마지막 수정값이 아니라). 발표가 두 달 늦춤보다 늦은 달이 있으면 그 수를 적는다(보고)."""
    if raw is None or raw.empty:
        return pd.Series(dtype=float), {}
    r = raw.dropna(subset=["value"]).copy()
    r["ref_date"], r["release_date"] = pd.to_datetime(r["ref_date"]), pd.to_datetime(r["release_date"])
    r = r.sort_values(["ref_date", "release_date"]).drop_duplicates("ref_date", keep="first")
    lag = (r["release_date"] - r["ref_date"]).dt.days
    first_use = r["ref_date"] + pd.DateOffset(months=2)                    # 두 달 늦춤: m월 값은 m+2월 첫날부터 신호에 쓴다
    late = int((r["release_date"] > first_use).sum())
    info = {"달 수": int(len(r)), "발표까지 일수 중앙값": float(lag.median()), "최대": float(lag.max()), "두 달 늦춤보다 늦게 나온 달": late,
            "주의": "발표일이 받은 날로만 적혀 있으면(과거 일괄 수집) 늦게 나온 달이 많게 보인다" if late > len(r) * 0.5 else None}
    return pd.Series(r["value"].astype(float).to_numpy(), index=r["ref_date"]), info


def load_inputs(conn, store) -> Inputs:
    from quant.kr import krx_index as KI
    from quant.lab.cli import load_prices
    from .run import load_macro
    idx, etf = KI.load(store, "idx", strict=True), KI.load(store, "etf", strict=True)
    prices, fx = load_prices(conn)
    spy = prices["SPY"].dropna() if "SPY" in prices else pd.Series(dtype=float)
    rate, rinfo = first_release(load_macro(conn, ["IR3TIB01KRM156N"]).get("IR3TIB01KRM156N"))
    return Inputs(idx, etf, spy, fx, rate, {"rate": rinfo})


def drawdowns(level: pd.Series, top: int = 3) -> list[dict]:
    """깊은 낙폭 top개: 고점·바닥·회복 날짜와 깊이(겹치지 않게)."""
    s = level.dropna()
    if s.empty:
        return []
    dd = s / s.cummax() - 1
    out, used = [], pd.Series(False, index=s.index)
    for _ in range(top):
        d = dd[~used]
        if d.empty or d.min() >= 0:
            break
        trough = d.idxmin()
        peak = s.loc[:trough].idxmax()
        after = s.loc[trough:]
        rec = after[after >= s.loc[peak]]
        end = rec.index[0] if len(rec) else s.index[-1]
        out.append({"고점": str(peak.date()), "바닥": str(trough.date()), "회복": str(rec.index[0].date()) if len(rec) else None, "깊이": float(d.min())})
        used.loc[peak:end] = True
    return out


def k_check(inp: Inputs) -> dict:
    """판정 #270 1순위(시도 0, 규칙 수익 아님): K 자료 검산 — 최대 낙폭 날짜, 봉인 구간 K와 실제 코스피 200 TR, 가장 큰 하루 움직임과 가격지수 비교."""
    k, kinfo = kodex_k(inp.idx, inp.etf)
    tri = real_tr(inp.etf)
    _, k_px, _ = k_series(inp.idx)
    out = {"K 만들기": kinfo}
    if k is None:
        return out | {"이유": "K 없음"}
    out["K 낙폭(깊은 3개)"] = drawdowns(k)
    if k_px is not None:
        out["코스피 200 가격지수 낙폭(깊은 3개)"] = drawdowns(k_px)
    if tri is not None:
        out["실제 TR 낙폭(깊은 3개, 2017-11~)"] = drawdowns(tri)
        out["K − 실제 TR 연 차이(2017-11~2025-06)"] = ann_diff(k.loc[:SEAL - pd.Timedelta(days=1)], tri.loc[:SEAL - pd.Timedelta(days=1)])
        out["K − 실제 TR 연 차이(봉인 2025-07~)"] = ann_diff(k.loc[SEAL:], tri.loc[SEAL:])
        out["실제 TR 마지막 날"] = str(tri.index[-1].date())
    if k_px is not None:
        j = pd.concat([k.pct_change(), k_px.pct_change()], axis=1, keys=["K", "가격"]).dropna()
        gap = (j["K"] - j["가격"]).abs().sort_values(ascending=False).head(8)
        out["K와 가격지수의 하루 차이가 가장 큰 날"] = [{"날": str(d.date()), "K": float(j.loc[d, "K"]), "가격지수": float(j.loc[d, "가격"])} for d in gap.index]
    u = with_fee(us_on_kr(inp.spy, inp.fx, pd.DatetimeIndex(k.index)).ffill(), FEES["U"])
    out["U 낙폭(깊은 3개)"] = drawdowns(u)
    return out


def run(conn, store, *, ids: set[str], sha: str, out, log=print) -> int:
    """lab-kr에서 부른다. ids에 R10_GATES만 있으면 관문까지(잠금 없음), R10이면 관문 → 잠금 → 1회 측정."""
    from quant.kr import oneshot
    from quant.kr.run import fresh_conn
    inp = load_inputs(conn, store)
    data_date = str(max(inp.spy.index.max(), inp.idx["date"].max() if len(inp.idx) else inp.spy.index.max()).date()) if len(inp.spy) else None
    if ids == {"R10_KCHECK"}:                                                # 판정 #270 1순위: 자료 검산(시도 0, 잠금과 무관)
        kc = k_check(inp)
        md = "\n".join(["# 10차 K 자료 검산(판정 #270 1순위, 시도 0)", "", f"자료 끝 {data_date}", ""] +
                        [f"- {k}: {json.dumps(plain(v), ensure_ascii=False, default=str)}" for k, v in kc.items()]) + "\n"
        (out / "r10-kcheck.md").write_text(md)
        print(md)
        return 0
    meta = {"plan_issue": PLAN_ISSUE, "round": 10, "code_version": sha, "data_date": data_date, "n_trials": PREV_TRIALS}
    reason = os.environ.get("R10_RERUN") or None
    if oneshot.taken(conn, KEY) and not reason and "R10_GATES" not in ids:
        raise SystemExit(f"{KEY}: 이미 잠겨 있다 — 한 번만 잰다")
    g = gates(inp.idx, inp.etf, inp.spy, inp.fx, inp.rate, rate_info=inp.meta.get("rate"))
    k_kind = g.pop("_k", (None, None))
    log(f"관문: {'통과' if g['pass'] else '미달'} " + " ".join(f"{x}={'○' if g[x]['pass'] else '×'}" for x in ("G1", "G2", "G3", "G4", "G5")))
    if not g["pass"] or ids == {"R10_GATES"} or "R10" not in ids:
        md = table(meta, g)
        (out / "r10.md").write_text(md)
        (out / "r10.json").write_text(json.dumps(plain({"meta": meta, "gates": g}), ensure_ascii=False, indent=1, default=str))
        print(md)
        return 0 if (g["pass"] or "R10" not in ids) else 1
    conn = fresh_conn(conn)
    oneshot.acquire(conn, KEY, plan=PLAN_ISSUE, period=PERIOD, sha=sha, data_version=data_date or "", reason=reason)   # 숫자를 계산하기 **전에** 잠근다
    meta["n_trials"] = N_TRIALS
    k_use, kinfo = kodex_k(inp.idx, inp.etf)                               # 잠근 뒤: 봉인 구간까지 같은 방법으로 다시 만든다
    r = measure(inp, k_use, K_NAV, log=log)
    con = conclude(r["ev"], r["ver"])
    cal = kr_calendar(inp.idx, inp.etf)
    after = {"봉인 구간 K 덮은 비율": float(k_use.reindex(cal[cal >= SEAL]).notna().mean()) if len(k_use) and (cal >= SEAL).any() else None,
             "W1 규칙 바꾼 기록": r["wf"][:40], "DSR 시도 간 분산": r["dsr"]["trial_var"], "DSR 일수": r["dsr"]["T"],
             "K 종류": K_NAV, "K 만들기(전 구간)": kinfo, "봉인 구간 완결 1년 구간 수": int((r["ev"]["B_SPX"]["w"].index >= SEAL).sum())}
    conn = fresh_conn(conn)
    if conn is not None:
        from quant.lab.registry import DbRegistry, Experiment
        reg = DbRegistry(conn)
        for rid in TRIAL_IDS:
            e, d, v = r["ev"][rid], r["dsr"]["rows"].get(rid, {}), r["ver"][rid]
            m = {"win": e["win"], "chain": e["chain"], "chain_diff": e["chain_diff"], "cagr": e["cagr"], "mdd": e["mdd"], "worst_1y": e["worst_1y"],
                 "switches_per_year": e["switches_per_year"], "dsr": d.get("dsr"), "dsr_n12": d.get("dsr_n12"), "sharpe": d.get("ex_sharpe_ann"),
                 "verdict": v, "n_trials": N_TRIALS}
            reg.add(Experiment(f"R10_{rid}", HYP[rid], {"plan": PLAN_ISSUE, "knobs": Knobs().__dict__}, PERIOD, data_date or "", sha, plain(m), False))
        conn.commit()
    md = table(meta, g, r["ev"], r["dsr"], r["blk"], r["rob"], r["ver"], r["subs"], r["boot"], after, con)
    js = {"meta": meta, "gates": g, "rows": {rid: {k: v for k, v in e.items() if k not in ("w", "m", "nav")} for rid, e in r["ev"].items()},
          "dsr": r["dsr"], "block": r["blk"], "robust": r["rob"], "verdict": r["ver"], "sub": r["subs"], "boot": r["boot"], "extra": after, "conclusion": con}
    (out / "r10.md").write_text(md)
    (out / "r10.json").write_text(json.dumps(plain(js), ensure_ascii=False, indent=1, default=str))
    print(md)
    return 0
