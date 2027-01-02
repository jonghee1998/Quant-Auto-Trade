"""통합 바구니(#701) 확인 실행(TK_RULE_5~9): '확인' 한 번뿐(탐색 없음, 잠금 '<id>_OOS' 1회). 시도 0 — 장부 줄은 넣은 판 + 한국 뺀 판 4줄 합쳐 14줄.

흐름: 자료 읽기(mixdata) → 잠그기 전 점검(빈 날·잘린 구간·한국 원본 구멍 → 자료 대기, 잠그지 않음) → 잠금 → 판(M·Q)마다 구간 20개 장부 → 장부 줄 →
대표 판 하나로 통과 기준 넷(verdict.judge_mix) + 보고만 항목 → R2 lab/track/<id>/oos.json + md.
모름(읽기 실패·구간 모자람·계산 오류)은 통과가 아니다(상태 '측정 실패', 종료 코드 3, 잠금은 그대로). 공개 산출물에는 수익률·비율·건수·날짜만(한국 종목 이름·코드 없음).
무작위 점수 맞수·후보 고루 들기·보고만 판은 장부 줄·시도 수에 넣지 않는다. 짝 상대는 같은 실행에서 다시 계산한다(저장된 상대 결과를 읽지 않음 — 일부 구간만 겹치는 거짓 통과가 없다).
"""
from __future__ import annotations

import dataclasses as _dc
import math
import os

import numpy as np
import pandas as pd

from quant.lab.household import Costs5
from quant.lab.registry import DbRegistry, Experiment
from quant.lab.track import book as B
from quant.lab.track import mixdata as MD
from quant.lab.track import mixscore as MS
from quant.lab.track import report as RP
from quant.lab.track import rules as R
from quant.lab.track import run as TR
from quant.lab.track import spec as SP
from quant.lab.track import tests_mix as TM
from quant.lab.track import verdict as V
from quant.lab.track import windows3 as W3
from quant.lab.windows import max_drawdown

PERIOD = "oos_mix"
PAIR_BAND = 0.003               # 짝 차이가 ±0.3%p 안이면 '한국 넣어도 손해도 이득도 없음'
EARLY_END = 2011                # 시기별: 시작 해 2003~2011 / 2012~2022
TRADING_DAYS = R.TRADING_DAYS
DIV_KR_STOCK = 0.015            # 보고만: 한국 주식 연 배당 1.5%
SLOT_STOCK = 0.5                # 칸 크기 점검에서 주식 묶음이 차지하는 몫(상한)


# ---------------------------------------------------------------- 구간 장부

class Ctx:
    """한 번의 실행이 공유하는 것: 자료 묶음·시작 해 목록·기준 캐시."""

    def __init__(self, bundle, knobs, years=None):
        self.b, self.knobs = bundle, knobs
        self.years = list(W3.start_years(PERIOD, R.MIX_FIRST_YEAR) if years is None else years)
        self._bench, self._harv, self._scorers = {}, {}, {}

    def scorer(self, var, bundle=None):
        b = bundle or self.b
        k = (var, id(b))
        if k not in self._scorers:
            self._scorers[k] = MS.Scorer(b, var, self.knobs)
        return self._scorers[k]

    def bench(self, a, z, costs=None):
        k = (a, z, costs)
        if k not in self._bench:
            self._bench[k] = B.annualized(B.bench_window(self.b.book[[R.SPX]], self.b.fx, self.b.div, a, z, costs=costs))
        return self._bench[k]

    def bounds(self, book=None):
        return B.window_bounds((self.b.book if book is None else book).index, self.years, us_calendar=True)


class HoldStats:
    """보고만: 한국 자산을 든 날 비율과 그 보유분이 같은 때 S&P보다 얼마나 나았나. 매일 보유 수량으로 센다 — 일부 매도 뒤 남은 수량은 계속 든 것으로 본다."""

    def __init__(self, kinds):
        self.kinds, self.days, self.kr_days, self.prev, self.contrib, self.wsum = kinds, 0, 0, None, 0.0, 0.0

    def __call__(self, d, q, row, rt, navv):
        held = {a: v for a, v in q.items() if v > 1e-12}
        self.days += 1
        self.kr_days += int(any(self.kinds.get(a) in R.KRW_KINDS for a in held))
        if self.prev is not None and self.prev[2] > 0:
            pq, prow, pnav, prt = self.prev
            spx = (float(row[R.SPX]) * rt) / (float(prow[R.SPX]) * prt) - 1.0
            for a, qty in pq.items():
                if self.kinds.get(a) in R.KRW_KINDS and np.isfinite(row[a]) and np.isfinite(prow[a]) and prow[a] > 0:
                    w = qty * float(prow[a]) / pnav
                    self.contrib += w * (float(row[a]) / float(prow[a]) - 1.0 - spx)
                    self.wsum += w
        self.prev = (held, row.copy(), navv, rt)

    def result(self):
        return {"kr_time": self.kr_days / self.days if self.days else None,
                "kr_excess": self.contrib / self.wsum * TRADING_DAYS if self.wsum > 0 else None}


def _spx_mdd(book, fx, a, z) -> float:
    r = book[R.SPX].loc[a:z].astype(float).copy()
    r.iloc[0] = 0.0
    return float(max_drawdown((1.0 + r).cumprod() * fx.loc[a:z].astype(float)))


def window_rows(ctx, var, rebal, decide, *, costs=None, delay=0, bundle=None, stats=True, years=None) -> list[dict]:
    """구간마다 {year, strat, bench, diff, mdd, mdd_spx, swaps, stops, tax, cost, kr_time, kr_excess}. 오류는 삼키지 않는다."""
    b = bundle or ctx.b
    out = []
    for a, z in B.window_bounds(b.book.index, ctx.years if years is None else years, us_calendar=True):
        hs = HoldStats(b.kinds) if stats else None
        res = B.run_window(b.book, b.fx, b.div, a, z, decide, var.n_e, var.n_s, rebal, b.kind_of, costs=costs, fee_gap=R.FEE_GAP, delay=delay,
                           kr_buy_lag=1, tradable=b.tradable, stock_stop=var.stock_stop, on_day=hs, usd_swap=True, late_div=True)
        strat, bench = B.annualized(res["liq"]), ctx.bench(a, z, costs)
        row = {"year": int(a.year), "strat": strat, "bench": bench, "diff": strat - bench, "mdd": max_drawdown(res["nav"]),
               "mdd_spx": _spx_mdd(b.book, b.fx, a, z), "swaps": int(res["swaps"]), "stops": len(res["stops"]),
               "tax": dict(res["taxes_by_kind"]), "cost": dict(res["costs_by_kind"])}
        row.update(hs.result() if hs else {})
        out.append(row)
    return out


def strategy_rows(ctx, var, rebal, **kw) -> list[dict]:
    return window_rows(ctx, var, rebal, ctx.scorer(var, kw.get("bundle")).decide, **kw)


# ---------------------------------------------------------------- 후보 고루 들기(이 5개 테스트 전용 — book.py의 고정 칸 방식을 쓰지 않는다)

def equal_hold_window(ctx, var, scorer, start, end, rebal, *, costs=None, fee_gap=R.FEE_GAP, trace=None) -> float:
    """그날 자격이 있는 후보(SPX 제외, 점수 문턱 없음) N개를 1/N씩 든다. 후보 목록이 바뀐 결정일에만 다시 1/N로 맞추고(모자라거나 넘치는 만큼만 매매),
    그대로면 매매하지 않는다. 손절 없음. 주식 묶음이 있는 판은 묶음 비중을 전략과 같게(주식 50% 상한) 두고 묶음 안에서 1/N,
    한 묶음에 후보가 없으면 그 몫은 다른 묶음에 준다. SPX는 두 묶음 모두 후보가 0개인 때만. 체결 시각(팔기 d+1, 미국→한국 매수 d+2)·
    못 사고파는 날 미루기·비용·세금은 전략 장부(book._Acct)와 같다. 칸 수를 구간·전 기간 최대 후보 수로 고정하지 않는다. 구간 청산 세후 원화를 돌려준다."""
    b = ctx.b
    W, px, rate, kinds, costs, prior = B._setup(b.book, b.fx, start, end, b.kind_of, costs, fee_gap)
    acct = B._Acct(kinds, costs)
    bk = acct.b
    rebal_days, yl = B._rebal_days(W, rebal), B._year_last(W)
    w_e, w_s = B.sleeve_weights(var.n_e, var.n_s) if var.n_s > 0 else (1.0, 0.0)
    tr = b.tradable

    def can(t, d, side):
        tab = tr.get(side) if isinstance(tr, dict) else tr
        if tab is None or t not in tab.columns or d not in tab.index:
            return True
        v = tab.at[d, t]
        return bool(v) if v == v else True

    def targets(d):
        c = scorer.cands(d)
        e, s = c["etf"], c["stock"]
        if e and s:
            tw = {**{a: w_e / len(e) for a in e}, **{a: w_s / len(s) for a in s}}
        elif e or s:
            names = e or s
            tw = {a: 1.0 / len(names) for a in names}
        else:
            tw = {R.SPX: 1.0}
        return tw, (tuple(sorted(e)), tuple(sorted(s)))

    plan = None

    def decide_plan(d, i):
        nonlocal plan
        tw, key = targets(d)
        if key == decide_plan.last:
            return
        decide_plan.last = key
        plan = {"tw": tw, "due": i + 1, "lag_due": i + 1, "sells": None, "buys": None}
    decide_plan.last = None

    def execute(i, d, row, rt):
        """계획의 매매를 낸다. 팔 종목·살 종목과 살 몫(share, 합 1)은 계획이 처음 실행되는 날 정하고(그날 값 기준), 못 사고파는 종목만 다음 가능한 날로 미룬다.
        buys[a]['amt']는 '실제로 든 현금 중 a를 살 돈'이다 — 매도가 막혀 아직 안 들어온 돈은 넣지 않고, 판 돈이 들어오는 날 share대로 나눠 담는다.
        그래서 amt의 합은 늘 현금과 같고(음수 현금이면 0), 매도가 모두 끝나면 판 돈이 남김없이 배분된다."""
        nonlocal plan
        if plan is None or i < plan["due"]:
            return
        tw = plan["tw"]
        if plan["sells"] is None:
            navv = acct.nav(row, rt)
            plan["sells"] = {a for a, q in bk.q.items() if acct.val(a, row, rt) * q > tw.get(a, 0.0) * navv * (1 + 1e-9) + 1e-6}
            gaps = {a: w * navv - (acct.val(a, row, rt) * bk.q.get(a, 0.0)) for a, w in tw.items()}
            gaps = {a: g for a, g in gaps.items() if g > 1e-6 * max(navv, 1.0)}
            plan["buys"] = {a: {"share": g / sum(gaps.values()), "amt": 0.0} for a, g in gaps.items()}
        for a in sorted(plan["sells"]):
            if a in bk.q and not can(a, d, "sell"):
                continue
            over = acct.val(a, row, rt) * bk.q.get(a, 0.0) - tw.get(a, 0.0) * acct.nav(row, rt)
            if a in bk.q and not over <= 0:                    # 막힌 동안 값이 내려 넘치지 않게 됐으면 팔 것이 없다(값 모름은 sell이 오류로 막는다)
                acct.sell(a, row, rt, d, amt=over if tw.get(a, 0.0) > 0 else None)
                if kinds.get(a) not in R.KR_MARKET_KINDS:
                    plan["lag_due"] = i + 1                    # 미국을 판 날에는 한국을 사지 않는다(한국 매수는 다음 거래일)
            plan["sells"].discard(a)
        wait, have = plan["buys"], max(0.0, bk.cash)
        tot = sum(w["amt"] for w in wait.values())
        for w in wait.values():
            if have >= tot:
                w["amt"] += w["share"] * (have - tot)          # 새로 들어온 돈을 살 몫대로
            else:
                w["amt"] *= have / tot                         # 배당세로 현금이 줄면 비례로
        small = 1e-6 * max(acct.nav(row, rt), 1.0)
        for a in sorted(wait):
            w = wait[a]
            if w["amt"] > small and i >= (plan["lag_due"] if kinds.get(a) in R.KR_LAG_KINDS else plan["due"]) and np.isfinite(row[a]) and can(a, d, "buy"):
                acct.buy(a, w["amt"], row, rt, d)
                w["amt"] = 0.0
        if not plan["sells"] and all(w["amt"] <= small for w in wait.values()):
            plan = None

    def waiting():
        """연말 정산에 넘길 대기 돈. 새 계획이 아직 실행 전(연말 결정일)이면 옛 대기에서 남은 현금 전부를 대기 돈으로 본다."""
        if plan is None:
            return []
        return [{"amt": max(0.0, bk.cash)}] if plan["buys"] is None else list(plan["buys"].values())

    n = len(W)
    row0, rt0 = px.iloc[0], float(rate.iloc[0])
    tw0, key0 = targets(prior)
    decide_plan.last = key0
    plan = {"tw": tw0, "due": 0, "lag_due": 0, "sells": None, "buys": None}
    execute(0, W[0], row0, rt0)
    for i in range(1, n):
        d, row, rt = W[i], px.iloc[i], float(rate.iloc[i])
        acct.dividends(px.iloc[i - 1], d, rt, b.div)
        if i == n - 1:
            break
        execute(i, d, row, rt)
        if d in rebal_days:
            decide_plan(d, i)
        if d in yl:
            acct.year_end(row, rt, d, waiting())           # 대기 돈(실제로 든 현금만)은 보유분처럼 비례로만 줄인다(전략 장부와 같음)
    liq = acct.liquidation(px.iloc[-1], float(rate.iloc[-1]), W[-1])
    if trace is not None:
        trace.extend(acct.hh.trades)
    return liq


def equal_rows(ctx, var, rebal, *, costs=None) -> list[dict]:
    sc = ctx.scorer(var)
    return [{"year": int(a.year), "strat": B.annualized(equal_hold_window(ctx, var, sc, a, z, rebal, costs=costs))} for a, z in ctx.bounds()]


# ---------------------------------------------------------------- 무작위 점수 맞수·보유 기준

def random_means(ctx, var, rebal, n=MS.N_RANDOM) -> list[float]:
    """무작위 점수 맞수 n개(씨앗 고정)의 (연율 − S&P 연율) 구간 평균. 장부 줄·시도 수에 넣지 않는다. 구간이 모자라면 오류."""
    sc = ctx.scorer(var)
    out = []
    for k in range(n):
        rows = window_rows(ctx, var, rebal, sc.random_decide(k), stats=False)
        if len(rows) != len(ctx.bounds()):
            raise ValueError("맞수 구간 모자람")
        out.append(float(np.mean([r["diff"] for r in rows])))
    return out


def hold_rows(ctx, col, kind, *, costs=None) -> list[dict]:
    """보고만: 한 자산(코스피200 등)을 첫날 사서 끝까지 보유한 세후 연율과 S&P 보유 세후 연율의 차이(bench_window와 같은 계좌·비용·세금)."""
    b = ctx.b
    out = []
    for a, z in ctx.bounds():
        W, px, rate, kinds, c, _ = B._setup(b.book[[R.SPX, col]], b.fx, a, z, lambda c_: kind, costs, R.FEE_GAP)
        acct = B._Acct(kinds, c)
        acct.buy(col, R.CAPITAL, px.iloc[0], float(rate.iloc[0]), W[0])
        yl, n = B._year_last(W), len(W)
        for i in range(1, n):
            d, row, rt = W[i], px.iloc[i], float(rate.iloc[i])
            acct.dividends(px.iloc[i - 1], d, rt, b.div)
            if i < n - 1 and d in yl:
                acct.year_end(row, rt, d)
        strat = B.annualized(acct.liquidation(px.iloc[-1], float(rate.iloc[-1]), W[-1]))
        out.append({"year": int(a.year), "strat": strat, "diff": strat - ctx.bench(a, z, costs)})
    return out


def harvest(ctx) -> dict:
    """세금 중립 기준(#738 bench_window_harvest): 시작 해 → 연율."""
    return W3.harvest_bench(ctx.b.book[[R.SPX]], ctx.b.fx, ctx.b.div, [a.year for a, _ in ctx.bounds()], us_calendar=True, round_trip_fx=False)


def variant_bundle(b, kind):
    """보고만 변형 자료: 'div15' 한국 주식에 연 1.5% 배당(수익에 더하고 배당세 15.4%도 낸다) · 'delist' 상장폐지 날 −100%."""
    s_cols = [c for c, k in b.kinds.items() if k == "kr_stock"]
    book, tab, div = b.book.copy(), b.tab.copy(), b.div.copy()
    if kind == "div15":
        for c in s_cols:
            for t in (book, tab):
                t[c] = t[c] + DIV_KR_STOCK / TRADING_DAYS * t[c].notna()
            div[c] = DIV_KR_STOCK / TRADING_DAYS
    elif kind == "delist":
        for c, last in b.delist.items():
            nxt = book.index[book.index > last]
            if len(nxt):
                book.loc[nxt[0], c] = -1.0
                tab.loc[nxt[0], c] = -1.0
    else:
        raise ValueError(f"모르는 변형: {kind}")
    return _dc.replace(b, book=book, tab=tab, div=div)


def big_price_share(b, rebal, years) -> float | None:
    """보고만(소수점 매수 가정 점검): 결정일마다 한국 주식 후보의 종가가 주식 한 칸 크기(자본 × 주식 몫 ÷ 칸 수)보다 큰 날의 비율. 종가 자료가 없으면 None."""
    if b.closes is None:
        return None
    slot = R.CAPITAL * SLOT_STOCK / TM.STOCK_N
    big = tot = 0
    for d in MD.decision_days(b.book.index):
        if d.year < years[0] - 1 or d.year > years[-1] + R.WINDOW_YEARS - 1:
            continue
        names = [c for c in b.elig_stock(d) if c in b.closes.columns]
        if not names:
            continue
        i = int(b.closes.index.searchsorted(d, side="right") - 1)
        if i < 0:
            continue
        px = pd.to_numeric(b.closes.iloc[i][names], errors="coerce").dropna()
        big += int((px > slot).sum())
        tot += len(px)
    return big / tot if tot else None


# ---------------------------------------------------------------- 평균·정리

def _mean(xs):
    xs = [x for x in xs if isinstance(x, (int, float, np.floating)) and math.isfinite(x)]
    return float(np.mean(xs)) if xs else None


def diffs(rows) -> dict:
    return RP.diffs_by_year(rows)


def mean_diff(rows):
    d = diffs(rows)
    return float(np.mean(list(d.values()))) if d and len(d) == len(rows) else None


def pair_stats(mine: list[dict], other: list[dict], key="strat"):
    """같은 시작 해끼리 (내 − 상대) 연율: {'n','mean'}. 두 쪽 해가 같지 않으면(일부 구간만 겹침) None — 겹치는 해만의 평균으로 통과시키지 않는다."""
    a = {r["year"]: r[key] for r in mine if isinstance(r.get(key), (int, float)) and math.isfinite(r[key])}
    o = {r["year"]: r[key] for r in other if isinstance(r.get(key), (int, float)) and math.isfinite(r[key])}
    if not a or set(a) != set(o) or len(a) != len(mine) or len(o) != len(other):
        return None
    d = [a[y] - o[y] for y in sorted(a)]
    return {"n": len(d), "mean": float(np.mean(d))}


def _avg_dict(rows, key) -> dict:
    ks = sorted({k for r in rows for k in (r.get(key) or {})})
    return {k: float(np.mean([(r.get(key) or {}).get(k, 0.0) for r in rows])) / R.CAPITAL for k in ks} if rows else {}


def pair_reading(info, mean) -> str | None:
    """짝 차이 해석 문장. 한국 뺀 판과 비교하는 RULE_5·9에만 쓴다 — 6·7·8은 다른 것(한국 주식·시장 관문·주식 손절)을 비교하므로 이 문장을 쓰지 않는다."""
    if not info.kr_less_reading or mean is None:
        return None
    if abs(mean) <= PAIR_BAND:
        return "한국 넣어도 손해도 이득도 없음(짝 차이 ±0.3%p 안) → 한국 뺀 판을 쓴다"
    return "한국 넣은 쪽이 낫다" if mean > 0 else "한국 뺀 쪽이 낫다"


def _pct(x):
    return "모름" if x is None or not math.isfinite(x) else f"{x * 100:+.2f}%p"


# ---------------------------------------------------------------- 대표 판 평가

def report_only(ctx, sid, info, var, rebal, rows, errors) -> dict:
    """보고만(문턱 없음, 판정·종료 코드에 안 씀). 못 만든 항목은 None, 오류는 errors에 종류만."""
    out = {}

    def sub(key, fn):
        try:
            out[key] = fn()
        except Exception as e:  # noqa: BLE001 — 종류만 남긴다
            errors[key] = type(e).__name__
            out[key] = None
    d = diffs(rows)
    early = [v for y, v in d.items() if y <= EARLY_END]
    late = [v for y, v in d.items() if y > EARLY_END]
    out.update({"nonoverlap_t": V.nonoverlap_t(d), "wins": sum(1 for v in d.values() if v > 0), "n": len(d),
                "early_mean": _mean(early), "late_mean": _mean(late),
                "worst": (min(rows, key=lambda r: r["diff"])["year"], min(r["diff"] for r in rows)) if rows else None,
                "mdd_worst": min((r["mdd"] for r in rows), default=None), "mdd_spx_worst": min((r["mdd_spx"] for r in rows), default=None),
                "swaps_per_year": sum(r["swaps"] for r in rows) / (len(rows) * R.WINDOW_YEARS) if rows else None,
                "stops_per_year": sum(r["stops"] for r in rows) / (len(rows) * R.WINDOW_YEARS) if rows else None,
                "kr_time": _mean([r.get("kr_time") for r in rows]), "kr_excess": _mean([r.get("kr_excess") for r in rows]),
                "tax_by_kind": _avg_dict(rows, "tax"), "cost_by_kind": _avg_dict(rows, "cost")})
    sub("cost2", lambda: mean_diff(strategy_rows(ctx, var, rebal, costs=Costs5().scaled(2), stats=False)))
    sub("delay5", lambda: mean_diff(strategy_rows(ctx, var, rebal, delay=5, stats=False)))
    if var.stock:
        sub("div15", lambda: mean_diff(strategy_rows(ctx, var, rebal, bundle=variant_bundle(ctx.b, "div15"), stats=False)))
        sub("delist", lambda: mean_diff(strategy_rows(ctx, var, rebal, bundle=variant_bundle(ctx.b, "delist"), stats=False)))
        sub("big_price_share", lambda: big_price_share(ctx.b, rebal, ctx.years))
    if ctx.b.k_col:
        sub("k_hold", lambda: mean_diff(hold_rows(ctx, ctx.b.k_col, "kr_etf")))
    return out


def rule4_kr_effect(ctx, less_rows, rebal) -> dict:
    """보고만(PM 지시 (나)): '업종 ETF 10개 + 코스피200 + SPX'(한국 ETF·주식 없음) 판 − 한국 뺀 판(RULE_4형), 점수 RULE_4·ETF 3칸·월(M)·통합 구간·같은 장부.
    기존 TK_RULE_4의 확인·잠금·장부·저장 결과는 부르지 않는다. 못 만들면 {'mean': None, 'error': 종류}."""
    try:
        with_k = strategy_rows(ctx, TM.R4_KR_EFFECT[0], rebal, stats=False)
        p = pair_stats(with_k, less_rows)
        return {"mean": p["mean"], "n": p["n"], "error": None} if p else {"mean": None, "n": 0, "error": "Short"}
    except Exception as e:  # noqa: BLE001
        return {"mean": None, "n": 0, "error": type(e).__name__}


def evaluate(ctx, sid, info, tabs, n_random, errors) -> dict:
    """대표 판 하나의 통과 기준 넷. tabs = {(역할, 판): 구간표}. 필요한 표·계산이 오류나 모자란 구간이면 해당 기준은 모름(통과 아님)."""
    rep = info.rep
    rows, other = tabs.get(("main", rep)), tabs.get(("partner", rep))
    exp = len(ctx.years)
    out = {"rep": rep, "expected": exp, "n_windows": len(rows or []), "pair": None, "eq_mean": None, "rand_p90": None, "tax_mean": None, "rand_n": n_random}
    md = mean_diff(rows) if rows else None
    if rows and other is not None:
        p = pair_stats(rows, other)
        out["pair"] = p
        if p is None:
            errors["pair"] = "Short"
    if rows:
        try:
            eq = equal_rows(ctx, info.main, rep)
            p = pair_stats(rows, eq)
            out["eq_mean"] = p["mean"] if p else None
            if p is None:
                errors["equal_hold"] = "Short"
        except Exception as e:  # noqa: BLE001
            errors["equal_hold"] = type(e).__name__
        try:
            rm = random_means(ctx, info.main, rep, n_random)
            out["rand_p90"] = float(np.percentile(rm, 90))
            out["rand_mean"], out["rand_n"] = float(np.mean(rm)), len(rm)
        except Exception as e:  # noqa: BLE001
            errors["random"] = type(e).__name__
        try:
            h = harvest(ctx)
            tm = RP.vs_tax_matched(rows, h)
            out["tax_mean"] = tm["mean"] if tm and tm["n"] == len(rows) else None
            if out["tax_mean"] is None:
                errors["tax_matched"] = "Short"
        except Exception as e:  # noqa: BLE001
            errors["tax_matched"] = type(e).__name__
    pm = out["pair"]["mean"] if out["pair"] else None
    out["mean_diff"] = md
    out["verdict"] = V.judge_mix(mean_diff=md, pair_mean=pm, eq_mean=out["eq_mean"], rand_p90=out["rand_p90"], tax_mean=out["tax_mean"],
                                 n_windows=out["n_windows"], expected=exp, negative=info.negative)
    return out


def mix_status(ev, errors) -> str:
    """통과 / 탈락 / 측정 실패. 오류 없이 잰 기준 중 확실히 진 것이 있으면 '탈락'(다른 쪽 오류가 다시 잴 핑계가 되지 않음), 아니면 오류·모자람이 있으면 '측정 실패'."""
    v = ev["verdict"]
    if v["pass"] and not errors:
        return TR.PASSED
    sure = []
    if ev["mean_diff"] is not None and ev["n_windows"] == ev["expected"]:
        sure.append(not v["c1"])
        if ev["pair"]:
            sure.append(not v["c2"])
        # 기준 3은 두 조건(고루 들기 대비, 무작위 맞수 90분위 선)이라 한쪽이 확실히 졌으면 다른 쪽 계산 오류와 상관없이 진 것으로 센다
        eq, p90 = ev["eq_mean"], ev["rand_p90"]
        if eq is not None and np.isfinite(eq) and eq <= 0:
            sure.append(True)
        if p90 is not None and np.isfinite(p90) and ev["mean_diff"] <= p90:
            sure.append(True)
        if ev["tax_mean"] is not None:
            sure.append(not v["c4"])
    if any(sure):
        return TR.LOST
    return TR.UNMEASURED if errors or not v["pass"] else TR.PASSED


# ---------------------------------------------------------------- 결과 문장

def cell_md(sid, info, ev, ro, kr_effect, status) -> str:
    v = ev["verdict"]
    pr = pair_reading(info, ev["pair"]["mean"] if ev["pair"] else None)
    lines = [f"- 대표 판 {ev['rep']} · 구간 {ev['n_windows']}/{ev['expected']}개 · 상태 {status} · 통과 {'예' if v['pass'] else '아니오'}",
             f"  - 기준 1 S&P 보유 대비 평균 {_pct(ev['mean_diff'])} → {'충족' if v['c1'] else '미달'}",
             f"  - 기준 2 짝 차이(vs {info.pair_label}) 평균 {_pct(ev['pair']['mean'] if ev['pair'] else None)} → {'충족' if v['c2'] else '미달'}"
             + (" (RULE_8은 차이 < 0이 가설 맞음)" if info.negative else ""),
             f"  - 기준 3 고루 들기 대비 평균 {_pct(ev['eq_mean'])}, 무작위 맞수 {ev['rand_n']}개 상위 10% 선 {_pct(ev['rand_p90'])} → {'충족' if v['c3'] else '미달'}",
             f"  - 기준 4 세금 중립 기준 대비 평균 {_pct(ev['tax_mean'])} → {'충족' if v['c4'] else '미달'}"]
    if pr:
        lines.append(f"  - 읽는 법: {pr}")
    if info.negative and ev["pair"] and ev["pair"]["mean"] >= 0:
        lines.append("  - 주식 손절은 손해")
    t = ro.get("nonoverlap_t")
    lines.append(f"  - 보고만: 안 겹치는 구간 t {'모름' if t is None else f'{t:.2f}'} · 이긴 구간 {ro.get('wins')}/{ro.get('n')} · 시작 해 2003~{EARLY_END} 평균 {_pct(ro.get('early_mean'))} / "
                 f"{EARLY_END + 1}~2022 평균 {_pct(ro.get('late_mean'))}")
    w = ro.get("worst")
    lines.append(f"  - 보고만: 최악 구간 {'모름' if not w else f'{w[0]}년 시작 {_pct(w[1])}'} · 최악 낙폭 전략 {_pct(ro.get('mdd_worst'))} / S&P {_pct(ro.get('mdd_spx_worst'))} · "
                 f"연 교체 {_f(ro.get('swaps_per_year'))}회 · 연 손절 {_f(ro.get('stops_per_year'))}회")
    lines.append(f"  - 보고만: 한국을 든 시간 비율 {_f(ro.get('kr_time'), 3)} · 한국 든 칸의 같은 때 S&P 대비(연 환산) {_pct(ro.get('kr_excess'))}")
    lines.append(f"  - 보고만: 종류별 세금(자본 대비 구간 평균) {_kinds(ro.get('tax_by_kind'))} · 종류별 비용 {_kinds(ro.get('cost_by_kind'))}")
    lines.append(f"  - 보고만: 비용 2배 판 {_pct(ro.get('cost2'))} · 5거래일 늦춘 판 {_pct(ro.get('delay5'))} · 코스피200 그냥 보유 {_pct(ro.get('k_hold'))}"
                 + (f" · 한국 주식 배당 1.5% 판 {_pct(ro.get('div15'))} · 상장폐지 −100% 판 {_pct(ro.get('delist'))}" if "div15" in ro else "")
                 + (f" · 주가가 칸 크기보다 큰 날 비율 {_f(ro.get('big_price_share'), 3)}" if "big_price_share" in ro else ""))
    if kr_effect is not None:
        lines.append(f"  - 보고만: TK_RULE_4 한국 판의 넣은 − 뺀 차이 " + (f"{_pct(kr_effect['mean'])}({kr_effect['n']}구간)" if kr_effect["mean"] is not None else f"모름({kr_effect['error']})"))
    return "\n".join(lines)


def _f(x, nd=2):
    return "모름" if x is None or not math.isfinite(x) else f"{x:.{nd}f}"


def _kinds(d):
    return "모름" if not d else ", ".join(f"{k} {v * 100:.2f}%" for k, v in d.items())


# ---------------------------------------------------------------- 실행

def _lines(ctx, sid, info, tabs, ledger_lines):
    names = []
    for role, tag in (("main", "MIX"), ("partner", "KRLESS")):
        if role == "partner" and info.partner_kind != "kr_less":
            continue
        for rebal in R.REBAL:
            rows = tabs.get((role, rebal))
            names.append((f"{sid}_OOS_{tag}_{rebal}", rows, role, rebal))
    return names


def run_oos(conn, store, spec, sha, code, out, log, *, bundle=None, years=None, n_random=MS.N_RANDOM) -> int:
    """TK_RULE_5~9 확인 한 번. 종료 코드: 0 정상(자료 대기·관문 미통과 포함), 3 계산 오류·'측정 실패'. DB 없음·잠김은 SystemExit(oneshot.acquire)."""
    from quant.kr import oneshot
    sid, info = spec.id, TM.MIX[spec.id]
    if not TR._gate_ok(store, spec, log, code):
        TR._write(out, f"track-{sid}-oos", f"# {sid} 확인\n\n관문 미통과 — 잠그지 않음, 돌리지 않음\n", {"id": sid, "status": "관문 미통과", "pass": False})
        return 0
    if not TR._cut_ok(store, spec, log, code):
        TR._write(out, f"track-{sid}-oos", f"# {sid} 확인\n\n{TR.NO_CUT} — 잠그지 않음, 돌리지 않음\n", {"id": sid, "status": TR.NO_CUT, "pass": False})
        return 0
    conn = TR._reopen(conn, log)
    if bundle is None:
        bundle, us_wait, kr_wait = MD.build_bundle(conn, store, spec, need_etf=info.main.kr_etf == "all", need_stock=info.main.stock)
    else:
        us_wait, kr_wait = [], []
    if bundle is not None:
        g_us, g_kr = MD.pre_lock_gaps(bundle) if years is None else _gaps_for(bundle, years)
        us_wait, kr_wait = us_wait + g_us, kr_wait + g_kr
    if us_wait or kr_wait:
        return TR._oos_wait(store, spec, out, log, us_wait, kr_wait)           # 잠그기 전 — 한 번뿐인 잠금을 쓰지 않는다
    knobs = {k: v[0] for k, v in spec.knobs.items()}
    reason = os.environ.get("TK_RERUN") or None
    dv = bundle.dv or "mix"
    conn = TR._reopen(conn, log)
    oneshot.acquire(conn, f"{sid}_OOS", plan=None, period=PERIOD, sha=sha, data_version=dv, reason=reason)       # 계산 전에 잠근다
    ctx = Ctx(bundle, knobs, years)
    errors, tabs = {}, {}
    for rebal in R.REBAL:
        for role, var in (("main", info.main), ("partner", info.partner)):
            if role == "partner" and rebal != info.rep and info.partner_kind != "kr_less":
                continue
            try:
                tabs[(role, rebal)] = strategy_rows(ctx, var, rebal)
            except Exception as e:  # noqa: BLE001 — 종류만 남긴다
                errors[f"{role}_{rebal}"] = type(e).__name__
    for name, rows, role, rebal in _lines(ctx, sid, info, tabs, None):         # 장부 줄: 넣은 판 + 한국 뺀 판(판마다 한 줄). 맞수·고루 들기·보고만 판은 줄 없음
        err = errors.get(f"{role}_{rebal}")
        conn = TR._reopen(conn, log)
        DbRegistry(conn).add(Experiment(name, spec.hypothesis, {"id": sid, "knobs": knobs, "cell": rebal, "role": role, "rerun_reason": reason}, PERIOD, dv, sha,
                                        {"mean": TR._n(mean_diff(rows) if rows else None), "n_windows": len(rows or []), "error": err}, False))
    ev = evaluate(ctx, sid, info, tabs, n_random, errors)
    ro, kr_eff, ro_err = {}, None, {}                  # 보고만 오류는 따로 — 판정·종료 코드에 안 쓴다
    if tabs.get(("main", info.rep)):
        ro = report_only(ctx, sid, info, info.main, info.rep, tabs[("main", info.rep)], ro_err)
    if sid == "TK_RULE_5":                      # 본판 성패와 상관없이 항상 남긴다. 한국 뺀 판이 없으면 '모름(오류 종류)'
        less = tabs.get(("partner", info.rep))
        kr_eff = rule4_kr_effect(ctx, less, info.rep) if less else {"mean": None, "n": 0, "error": errors.get(f"partner_{info.rep}", "Missing")}
    status = mix_status(ev, errors)
    cells = {}
    for (role, rebal), rows in tabs.items():
        cells[f"{role}_{rebal}"] = {"mean": TR._n(mean_diff(rows)), "n_windows": len(rows), "windows": {str(r["year"]): TR._n(r["diff"]) for r in rows}}
    js = TR._clean({"id": sid, "sha": sha, "code": code, "rep": info.rep, "status": status, "pass": status == TR.PASSED, "criteria": ev["verdict"], "values": {k: ev[k] for k in
                    ("mean_diff", "pair", "eq_mean", "rand_p90", "tax_mean", "n_windows", "expected", "rand_n")}, "cells": cells, "report_only": ro,
                    "rule4_kr_effect": kr_eff, "errors": errors, "report_errors": ro_err, "ledger_lines": TM.expected_ledger_lines([sid]), "rerun": bool(reason)})
    TR._save(store, f"lab/track/{sid}/oos.json", js, log, f"{sid}: 확인 줄은 썼으나 oos.json 저장 실패, 잠금이 있어 TK_RERUN 없이는 다시 못 돌림")
    hint = "잠금은 그대로 — 원인을 고친 뒤 사람이 TK_RERUN에 이유를 적어야 다시 잴 수 있음" if status == TR.UNMEASURED else ""
    body = cell_md(sid, info, ev, ro, kr_eff, status)
    other = "\n".join(f"- 판 {r}: 평균 {_pct(cells.get(f'main_{r}', {}).get('mean'))}(보고만 — 대표 판이 아님)" for r in R.REBAL if r != info.rep)
    TR._write(out, f"track-{sid}-oos", f"# {sid} 확인(한 번만 잼, 시도 0)\n\n{body}\n{other}\n" + (f"\n오류 종류: {errors}\n" if errors else "") + (f"\n보고만 오류 종류: {ro_err}\n" if ro_err else "") + (f"\n{hint}\n" if hint else ""), js)
    log(f"{sid} 확인: {status} · 구간 {ev['n_windows']}/{ev['expected']} · 장부 {TM.expected_ledger_lines([sid])}줄" + (f" · 오류 종류 {sorted(set(errors.values()))}" if errors else ""))
    return TR.CALC_ERROR if (errors or status == TR.UNMEASURED) else 0


def _gaps_for(bundle, years):
    """시험용: 구간 수를 줄여 돌릴 때의 잠그기 전 점검(같은 규칙, 시작 해만 다르다)."""
    from quant.lab.track import run as _TR
    us = []
    book = bundle.book
    lo, hi = pd.Timestamp(years[0], 1, 1), pd.Timestamp(years[-1] + R.WINDOW_YEARS - 1, 12, 31)
    inside = (book.index >= lo) & (book.index <= hi)
    for c in (R.SPX, *bundle.us_cols):
        s = pd.to_numeric(book[c], errors="coerce")
        ok = np.isfinite(s.to_numpy(dtype=float))
        if not ok.any():
            us.append(f"{bundle.labels.get(c, c)}(값 없음)")
            continue
        look = inside if c == R.SPX else inside & (np.arange(len(ok)) >= int(ok.argmax()))
        n = int((look & ~ok).sum())
        if n:
            us.append(f"{bundle.labels.get(c, c)}(빈 날 {n}일)")
    k = sum(1 for y in years if not B.window_bounds(book.index, [y], us_calendar=True))
    if k:
        us.append(f"구간 {k}개 잘림(날짜 모자람)")
    return us, []
