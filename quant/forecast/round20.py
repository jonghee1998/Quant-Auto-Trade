"""20차(Fable 설계 #380) — 거시 모멘텀 쌍(새 가족 X). lab-kr `ids=R20_GATES`·`R20`(·`R20C`는 올린 칸이 생길 때 만든다).

질문: 한 번도 수익을 보지 않은 실물·통화 정보(수출 증가의 가속, 단기금리의 방향)로 국장 ↔ 미장 비중을 0.2/0.5/0.8 가운데 하나로
기울이면, 비용을 빼고 미장(S&P500) 보유를 이기나. 발견 = 켄 프렌치 선진국 쌍(나라 ↔ 미국 시장, 달러, 1975-01~1999-12, 쌍 평균 장부).
확인(R20C) = 한국 대 미국(원화, 2001-06~2025-06), 올린 1칸만 따로 잠금.

- X1_EXP: 수출 금액 3개월 합의 전년 대비 로그 증가율 g, 가속 m = g(t) − g(t−6), 쌍 신호 = m(나라) − m(미국). 발표 늦춤 2개월.
- X2_RATE: 3개월 금리 월평균 r, Δr = r(t) − r(t−6), 쌍 신호 = −(Δr(나라) − Δr(미국)). 발표 늦춤 1개월. 금리가 1985-01 전부터 있는 나라만.
- X3_MIX: X1 백분위와 X2 백분위의 평균(둘 다 있는 쌍만, 학습 없음).
- 규칙(셋 같음): 결정 달 T에 그 쌍의 지난 신호 전부(늘어나는 창, 최소 36개월) 가운데 백분위 ≥ 2/3이면 나라 0.8, ≤ 1/3이면 0.2,
  그 사이 0.5. 새 칸이 2달 연속 나와야 바꾼다(완충). 신호 달 T → 그다음 달(T+1) 말 체결(달 자료 한 달 늦춤 규칙).
- 비용 편도 0.10%(사고파는 쪽 모두), 보수 차이 연 0.10%p × 나라 비중. 1년 구간 시작 비용 칸 0.10%·기준 0.05%(규칙 5).
- 시도 수: DSR N = 이번 라운드에서 잰 칸 수(새 가족이라 가족 누적 0). 프로그램 전체 N(673 + 잰 칸)과 13차 나라 쌍 가족(잰 5칸)을 더한 N은 보고만.
- 주문 코드 없음. 공개 결과에는 비율·건수·날짜·나라 이름만(국내 ETF 이름·코드 없음).
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import time
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from quant.lab import windows as W

from . import round11 as R11
from . import round13 as R13
from . import round17 as R17
from . import round19 as R19
from .round12 import expanding_pct

PLAN_ISSUE = 380
PREV_TRIALS = 673
KEY = "R20"
PERIOD = "dev"
DISC_FIRST = R13.DISC_FIRST                     # 1975-01
DISC_LAST = R13.DISC_LAST                       # 1999-12
HIST_FIRST = pd.Period("1955-01", "M")          # 신호 이력(수익 없음)은 수출 자료 첫 달부터
HALF = R13.HALF                                 # 앞 절반 1975~87 · 뒤 절반 1988~99
LAST = R17.LAST                                 # 2025-06-30(봉인 2025-07~은 읽지 않음)
ISO_CC = {"AUS": "AU", "AUT": "AT", "BEL": "BE", "CAN": "CA", "DNK": "DK", "FRA": "FR", "DEU": "DE", "ITA": "IT", "JPN": "JP",
          "NLD": "NL", "NOR": "NO", "ESP": "ES", "SWE": "SE", "CHE": "CH", "GBR": "GB"}
PAIRS = tuple(c for c in R13.PAIRS if c in ISO_CC)   # 켄 프렌치 17개국 가운데 OECD 수출·금리가 있는 15개(홍콩·싱가포르 없음)
US = "US"
NO_JPN = "JPN"
LAG = {"exp": 2, "rate": 1}                     # 발표 늦춤(달)
EXTRA_LAG = 1                                   # 관문: 1달 더 늦춘 판
WIN3, ACC, DR = 3, 6, 6                         # 수출 합 창 · 가속 · 금리 변화(달)
MIN_HIST = 36                                   # 백분위 최소 기록(달)
HI, LO = 2 / 3, 1 / 3
WEIGHTS = (0.2, 0.5, 0.8)
BUF = 2                                         # 새 칸이 2달 연속 나와야 바꾼다
COST = 0.0010                                   # 편도(사고파는 쪽 모두)
FEE = 0.0010                                    # 보수 차이 연 0.10%p × 나라 비중
OLD_COST, OLD_END = 0.005, pd.Period("1990-01", "M")   # 관문: 1990년 전 편도 0.50% 판
REF_START = R17.REF_START                       # 기준 구간 시작 비용 0.05%
RATE_BEFORE = pd.Period("1985-01", "M")         # X2: 금리가 이 달 전부터 있는 나라만(14차 Q1)
EXP_BEFORE = pd.Period("1973-01", "M")          # G1: 수출이 이 달 전부터(아니면 그 쌍은 늦게 연다)
OPEN_BY, OPEN_MIN = pd.Period("1980-01", "M"), 8   # G1: 1980-01까지 열린 X1 쌍이 8개 미만이면 멈춤
WIN_BAR, DSR_BAR, PAIR_SHARE_BAR = 0.55, 0.50, 2 / 3
ROUND_CELLS = 3
IR_CAP = 0.30                                   # 그릇 2개(국내 코스피200·S&P500 ETF) → 5개 이하 상한
R13_PAIR_CELLS = 5                              # 보고: 13차에 잰 나라 쌍 칸(A3·A4·B1·B2·C2)
FAKE_REPS = 200
REV_REPS, REV_PCT, REV_MONTHS, REV_BAR = 200, 0.03, 6, 0.90
SEED = 20261219
VESSELS = ("K200", "SPX")
FAMILY = {"X": "거시 모멘텀 쌍(새 가족)"}
BUNDLE, KF_M = R13.BUNDLE, R13.KF_M
EXP_NAMES = [f"EXP_{c}" for c in list(ISO_CC.values()) + [US]]
RATE_NAMES = [f"IR3TIB01{c}M156N" for c in list(ISO_CC.values()) + [US]]


class DiscoveryCut(RuntimeError):
    pass


# ---------------------------------------------------------------- 칸

def cells() -> list[dict]:
    """설계 #380 표 그대로(수익을 보기 전에 고정)."""
    base = {"w": list(WEIGHTS), "hi": HI, "lo": LO, "buf": BUF, "min_hist": MIN_HIST, "cost": COST, "fee": FEE, "family": "X", "prev": 0}
    cs = [
        {"name": "X1_EXP", "signal": "exp", "lag": LAG["exp"], "win": WIN3, "acc": ACC, **base,
         "hyp": "수출 증가가 미국보다 빨라지는 나라의 주식을 더 들면, 다음 달부터 그 나라와 미국을 섞은 장부가 미국만 든 것보다 낫다"},
        {"name": "X2_RATE", "signal": "rate", "lag": LAG["rate"], "dr": DR, "rate_before": str(RATE_BEFORE), **base,
         "hyp": "단기금리가 미국보다 더 내려간(덜 오른) 나라의 주식을 더 들면, 미국만 든 것보다 낫다"},
        {"name": "X3_MIX", "signal": "mix", "mix": [0.5, 0.5], **base,
         "hyp": "수출 가속과 금리 방향을 함께 보면 하나만 볼 때보다 덜 틀리고, 미국만 든 것보다 낫다"},
    ]
    for c in cs:
        c["id"] = c["hyp"]
        c["hash"] = hashlib.sha256(json.dumps({x: y for x, y in c.items() if x not in ("name", "id")}, sort_keys=True,
                                              ensure_ascii=False).encode()).hexdigest()[:12]
    return cs


def cells_hash(cs: list[dict]) -> str:
    return hashlib.sha256(json.dumps([[c["name"], c["hash"]] for c in cs]).encode()).hexdigest()[:12]


# ---------------------------------------------------------------- 자료(여기서 자른다)

@dataclass
class Data:
    rH: pd.DataFrame          # 달 × 나라(iso): 배당 포함 달러 수익, 발견 달만, 자료 전은 빈 값
    rU: pd.Series             # 미국 시장 총수익(Mkt−RF + RF)
    exp: pd.DataFrame         # 달 × 나라(iso, 미국은 US): 수출 금액(1955-01~)
    rate: pd.DataFrame        # 달 × 나라: 3개월 금리(%, 월평균)
    vintage: dict = field(default_factory=dict)

    def check(self, last: pd.Period = DISC_LAST) -> None:
        for f in (self.rH, self.rU, self.exp, self.rate):
            if f is not None and len(f) and f.index.max() > last:
                raise DiscoveryCut(f"{last} 뒤 자료가 들어왔다({f.index.max()})")

    def copy(self) -> "Data":
        return Data(self.rH.copy(), self.rU.copy(), self.exp.copy(), self.rate.copy(), dict(self.vintage))


def macro_wide(frames: dict[str, pd.DataFrame | None], names: dict[str, str], last: pd.Period = DISC_LAST) -> pd.DataFrame:
    """R2 `macro/` 긴 표들(date, series, value) → 달 × 열 이름. last 뒤 줄은 읽자마자 버린다."""
    cols = {}
    for col, key in names.items():
        df = frames.get(key)
        if df is None or not len(df):
            continue
        s = pd.Series(pd.to_numeric(df["value"], errors="coerce").to_numpy(float), index=pd.DatetimeIndex(pd.to_datetime(df["date"])).to_period("M"))
        s = s[~s.index.duplicated(keep="last")].sort_index()
        cols[col] = s.loc[:last]
    months = pd.period_range(HIST_FIRST, last, freq="M")
    return pd.DataFrame(cols).reindex(months)


def build(raw: dict, last: pd.Period = DISC_LAST) -> Data:
    months = pd.period_range(DISC_FIRST, last, freq="M")
    rH = R13.country_monthly(raw["ctry"], end=last).reindex(index=months, columns=list(PAIRS))
    rU = R13.us_monthly(raw[KF_M], end=last).reindex(months)
    exp = macro_wide(raw["macro"], {**{iso: f"EXP_{cc}" for iso, cc in ISO_CC.items()}, US: f"EXP_{US}"}, last)
    rate = macro_wide(raw["macro"], {**{iso: f"IR3TIB01{cc}M156N" for iso, cc in ISO_CC.items()}, US: f"IR3TIB01{US}M156N"}, last)
    d = Data(rH, rU, exp, rate)
    d.check(last)
    return d


# ---------------------------------------------------------------- 신호(그 달 말까지 알려진 값만)

def exp_accel(x: pd.DataFrame, win: int = WIN3, acc: int = ACC) -> pd.DataFrame:
    """자료 달 t의 가속 m = g(t) − g(t−acc), g = ln(3개월 합) − ln(12개월 전 3개월 합). 0 이하 값은 빈 값."""
    s = x.where(x > 0).rolling(win, min_periods=win).sum()
    g = np.log(s) - np.log(s.shift(12))
    return g - g.shift(acc)


def rate_change(r: pd.DataFrame, k: int = DR) -> pd.DataFrame:
    return r - r.shift(k)


def pair_signal(raw_sig: pd.DataFrame, lag: int, pairs, sign: float = 1.0) -> pd.DataFrame:
    """결정 달 T에 아는 쌍 신호 = sign × (나라 − 미국), 자료 달 = T − lag."""
    known = raw_sig.shift(lag)
    return pd.DataFrame({c: sign * (known[c] - known[US]) for c in pairs if c in known.columns}, index=raw_sig.index)


def pct_table(sig: pd.DataFrame, min_hist: int = MIN_HIST) -> pd.DataFrame:
    return sig.apply(lambda c: expanding_pct(c, min_hist))


def rate_pairs(rate: pd.DataFrame, pairs=PAIRS, before: pd.Period = RATE_BEFORE) -> list[str]:
    out = []
    for c in pairs:
        if c not in rate.columns:
            continue
        f = rate[c].first_valid_index()
        if f is not None and f < before:
            out.append(c)
    return out


def lags_plus(k: int) -> dict:
    return {a: b + k for a, b in LAG.items()}


LEAKY = {"exp": -1, "rate": -1}                 # 관문 G3 '검사의 힘': 결정 달 T에 T+1 자료를 쓰는(미래를 보는) 판


def percentiles(d: Data, *, lags: dict | None = None, pairs=PAIRS) -> dict[str, pd.DataFrame]:
    """칸 신호 → 결정 달 × 쌍 백분위. X3 = 두 백분위 평균(둘 다 있는 달·쌍만). lags: 발표 늦춤(기본 LAG)."""
    lg = LAG if lags is None else lags
    p1 = pct_table(pair_signal(exp_accel(d.exp), lg["exp"], pairs))
    p2 = pct_table(pair_signal(rate_change(d.rate), lg["rate"], rate_pairs(d.rate, pairs), sign=-1.0))
    both = [c for c in p1.columns if c in p2.columns]
    p3 = (p1[both] + p2[both]) / 2
    return {"exp": p1, "rate": p2, "mix": p3}


def to_cell(p: pd.DataFrame, hi: float = HI, lo: float = LO, w=WEIGHTS) -> pd.DataFrame:
    a, b, c = w
    return pd.DataFrame(np.where(p >= hi - 1e-12, c, np.where(p <= lo + 1e-12, a, b)), index=p.index, columns=p.columns).where(p.notna())


def buffered(cell: pd.Series, buf: int = BUF) -> pd.Series:
    """새 칸이 buf달 연속 나와야 바꾼다. 첫 칸은 곧바로. 반환 = 결정 달 T 뒤 들 목표(그 전은 빈 값)."""
    out = np.full(len(cell), np.nan)
    h, run_v, run_n = None, None, 0
    for i, v in enumerate(cell.to_numpy(float)):
        if v != v:
            run_v, run_n = None, 0
            if h is not None:
                out[i] = h
            continue
        if run_v is not None and abs(v - run_v) < 1e-12:
            run_n += 1
        else:
            run_v, run_n = v, 1
        if h is None:
            h = v
        elif abs(v - h) > 1e-12 and run_n >= buf:
            h = v
        out[i] = h
    return pd.Series(out, index=cell.index)


def held_targets(p: pd.DataFrame, buf: int = BUF) -> pd.DataFrame:
    """결정 달 T × 쌍의 목표 → 체결 달(T+1) × 쌍. 이름표가 체결 달이다."""
    cell = to_cell(p)
    H = pd.DataFrame({c: buffered(cell[c], buf) for c in cell.columns}, index=cell.index)
    H.index = H.index + 1
    return H


def make_plan(H: pd.DataFrame, rH: pd.DataFrame, last: pd.Period = DISC_LAST) -> tuple[pd.DataFrame, pd.Series]:
    """체결 달 목표 → (맞춤 표: 값 = 그 달 말에 맞출 나라 비중, 빈 값 = 그대로; 쌍마다 첫 체결 달 t0).
    t0 = max(목표가 처음 있는 체결 달, 나라 수익 첫 달, 발견 첫 달). 장부는 t0 말에 미국으로 열고 곧바로 첫 목표로 맞춘다."""
    months = pd.period_range(DISC_FIRST, last, freq="M")
    cols = [c for c in H.columns if c in rH.columns]
    Hm = H.reindex(index=months, columns=cols)
    plan = pd.DataFrame(np.nan, index=months, columns=cols)
    t0s = {}
    for c in cols:
        h = Hm[c]
        fr = rH[c].first_valid_index()
        fh = h.first_valid_index()
        if fr is None or fh is None:
            continue
        t0 = max(fr, fh, DISC_FIRST)
        if t0 >= last:
            continue
        pos = h.loc[t0:].ffill()
        ch = pos.where(pos.ne(pos.shift(1)))
        ch.iloc[0] = pos.iloc[0]
        plan.loc[t0:, c] = ch
        t0s[c] = t0
    return plan, pd.Series(t0s, dtype=object)


def cell_plan(d: Data, cell: dict, P: dict | None = None, *, lags: dict | None = None, last: pd.Period = DISC_LAST) -> tuple[pd.DataFrame, pd.Series]:
    P = P if P is not None else percentiles(d, lags=lags)
    return make_plan(held_targets(P[cell["signal"]], cell["buf"]), d.rH, last)


# ---------------------------------------------------------------- 쌍 장부(달)

def cost_path(months: pd.PeriodIndex, cost: float = COST, old: bool = False) -> np.ndarray:
    return np.where(months < OLD_END, OLD_COST, cost) if old else np.full(len(months), float(cost))


def book(rH: pd.DataFrame, rU: pd.Series, plan: pd.DataFrame, t0s: pd.Series, *, cost: float = COST, old: bool = False,
         fee: float = FEE) -> tuple[pd.DataFrame, np.ndarray, np.ndarray, np.ndarray]:
    """`round13.book_pairs`와 같은 체결(쌍마다 t0 말 평가액 1로 미국에서 열고 그 달 말 맞춤, 맞춤 비용은 다음 달 수익에)에
    20차 비용(편도 cost, 1990 전 0.50% 판)·보수(나라 비중에만 연 fee)를 쓴다. 반환: 평가액(달 × iso), 거래 비율 합(iso), 쌍 열린 년수, 맞춘 횟수."""
    cols = [c for c in rH.columns if c in t0s.index]
    g0 = min(t0s[c] for c in cols)
    months = rH.loc[g0:].index
    R = rH.loc[g0:, cols].to_numpy(float)
    U = rU.reindex(months).to_numpy(float)
    Pn = plan.reindex(index=months, columns=cols).to_numpy(float)
    c = cost_path(months, cost, old)
    first = np.array([months.get_loc(t0s[x]) for x in cols])
    M, K = R.shape
    vH, vU = np.zeros(K), np.ones(K)
    nav = np.full((M, K), np.nan)
    turn = np.zeros(K)
    ntr = np.zeros(K)
    fh = 1 - fee / 12
    for i in range(M):
        nav[i, first == i] = 1.0
        if i == M - 1:
            break
        alive = first <= i
        tg = np.where(alive, Pn[i], np.nan)
        m = ~np.isnan(tg)
        if m.any():
            tg0 = np.nan_to_num(tg)
            V = vH + vU
            tr = np.where(m, 2 * np.abs(tg0 * V - vH), 0.0)
            did = tr > 1e-12
            turn += np.where(did, tr / np.where(V > 0, V, 1.0), 0.0)
            ntr += did
            V2 = V - c[i] * tr
            vH = np.where(did, tg0 * V2, vH)
            vU = np.where(did, (1 - tg0) * V2, vU)
        with np.errstate(invalid="ignore"):
            vH = np.where(alive, vH * (1 + R[i + 1]) * fh, vH)
            vU = np.where(alive, vU * (1 + U[i + 1]), vU)
        nav[i + 1, alive] = (vH + vU)[alive]
    navs = pd.DataFrame(nav, index=months, columns=cols)
    years = np.maximum(navs.notna().sum().to_numpy() - 1, 1) / 12
    return navs, turn, years, ntr


def held_weights(plan: pd.DataFrame, t0s: pd.Series, last: pd.Period = DISC_LAST) -> pd.DataFrame:
    """달마다 들던 목표 나라 비중(맞춘 달 다음 달부터), 열리기 전은 빈 값 — 수익을 보지 않는 구조 점검용."""
    return R13.held_weights(plan, t0s, last)


def mix_plan(weights: pd.Series, t0s: pd.Series, last: pd.Period = DISC_LAST) -> pd.DataFrame:
    """관문 '고정 섞기': 쌍마다 그 칸의 평균 나라 비중을 첫 달과 그 뒤 해마다 12월 말에 맞춘다."""
    months = pd.period_range(min(t0s), last, freq="M")
    p = pd.DataFrame(np.nan, index=months, columns=list(t0s.index))
    for c, t in t0s.items():
        p.loc[[m for m in months if m == t or (m.month == 12 and t < m < last)], c] = float(weights[c])
    return p


def pair_country_ex(rH: pd.DataFrame, rU: pd.Series, navs: pd.DataFrame) -> pd.Series:
    """그 달 열린 쌍의 (나라 − 미국) 달 수익 평균(이름표 = 달말 날짜) — HAC 관문의 설명 변수."""
    open_ = navs.notna() & navs.shift(1).notna()
    x = rH.reindex(index=navs.index, columns=navs.columns).sub(rU.reindex(navs.index), axis=0).where(open_)
    s = x.mean(axis=1, skipna=True).iloc[1:]
    return pd.Series(s.to_numpy(), index=R13.ts(s.index))


# ---------------------------------------------------------------- 평가

def windows(nav: pd.Series, ref: pd.Series, c_cell, c_ref: float = REF_START) -> tuple[pd.Series, pd.Series]:
    """같은 시작일 1년 구간(칸, 기준), 장부가 열린 날부터, 두 쪽 모두 구간 시작 편도 비용(규칙 5). c_cell은 날짜별 값도 된다."""
    return R19.pair(nav, ref, c_cell, c_ref)


def chain_diff(nav: pd.Series, ref: pd.Series, c_cell, c_ref: float = REF_START) -> float:
    wr, wb = windows(nav, ref, c_cell, c_ref)
    return W.chain_mean(wr) - W.chain_mean(wb) if len(wr) else float("nan")


def chain_vs(nav: pd.Series, other: pd.Series, c: float = COST) -> float:
    """두 칸 장부끼리(같은 시작일 구간, 양쪽 모두 칸의 시작 비용)."""
    if not len(nav.dropna()) or not len(other.dropna()):
        return float("nan")
    return chain_diff(nav, other, c, c)


def start_cost_series(nav: pd.Series) -> pd.Series:
    """관문 '1990년 전 편도 0.50%' 판의 구간 시작 비용(날짜별)."""
    return pd.Series(np.where(nav.index < OLD_END.start_time, OLD_COST, COST), index=nav.index)


def evaluate(d: Data, plan: pd.DataFrame, t0s: pd.Series, **kw) -> dict:
    navs, turn, years, ntr = book(d.rH, d.rU, plan, t0s, **kw)
    return {"navs": navs, "turn": turn, "years": years, "trades": ntr, "pooled": R13.pooled(navs), "u": R13.u_nav(d.rU, navs.index[0])}


def precheck(d: Data, cell: dict, plan: pd.DataFrame, t0s: pd.Series) -> dict:
    """S0(실제 TE·회전 — 장부는 돌리되 평균 수익은 출력하지 않는다)·S1 구조(미국과 같은 달 비율)."""
    if not len(t0s):
        return {"measure": False, "why": "연 쌍 없음"}
    ev = evaluate(d, plan, t0s)
    pooled = ev["pooled"]
    ex = R13.monthly_ex(pooled, ev["u"])
    yrs = W.years_between(pooled.index[0], pooled.index[-1])
    hw = held_weights(plan, t0s)
    avg_w = float(np.nanmean(hw.to_numpy(float))) if hw.size else float("nan")
    turn_y = float(np.mean(ev["turn"] / ev["years"]))
    cost_ann = turn_y * COST + FEE * avg_w
    a = R19.s0(R17.ann_te(ex), yrs, cost_ann, ROUND_CELLS + cell["prev"], IR_CAP)
    same_us = float(np.nanmean((hw.to_numpy(float) == 0.0))) if hw.size else float("nan")
    why = "잰다" if a["pass"] else f"S0 μ* {a['mu_star']:.2%} > c {a['cap']:.2%}"
    return {"measure": bool(a["pass"]), "s0": a, "why": why, "t0": str(min(t0s)), "pairs": len(t0s),
            "t0_pairs": {k: str(v) for k, v in t0s.items()}, "turnover_per_pair_year": turn_y, "avg_country_weight": avg_w,
            "min_country_weight": float(np.nanmin(hw.to_numpy(float))) if hw.size else float("nan"), "share_same_as_us": same_us}


def measure(d: Data, cell: dict, plan: pd.DataFrame, t0s: pd.Series, *, raw: dict | None = None) -> dict:
    """발견 관문 재료(평균 수익은 여기서 처음 계산한다 — 잠근 뒤에만 부른다)."""
    ev = evaluate(d, plan, t0s)
    pooled, u, navs = ev["pooled"], ev["u"], ev["navs"]
    wr, wb = windows(pooled, u, COST)
    blk = W.best_block(wr, wb)
    h1, h2 = R13.halves(pooled, u, HALF)
    ex = R13.monthly_ex(pooled, u)
    out = {"win": W.win_rate(wr, wb), "ties": int((wr.reindex(wb.index) == wb).sum()), "chain": W.chain_mean(wr), "chain_ref": W.chain_mean(wb),
           "chain_diff": W.chain_mean(wr) - W.chain_mean(wb),
           "chain_diff_no_block": W.chain_mean(W.without_block(wr, blk)) - W.chain_mean(W.without_block(wb, blk)),
           "half1": h1, "half2": h2, "n_windows": int(len(wr)), "start": str(pooled.index[0].date()), "pairs_open": int(len(navs.columns)),
           "ex_sharpe_ann": float(ex.mean() / ex.std() * math.sqrt(12)) if len(ex) > 2 and ex.std() > 0 else float("nan"),
           "te": R17.ann_te(ex), "mdd": W.max_drawdown(pooled), "mdd_ref": W.max_drawdown(u.reindex(pooled.index)),
           "worst_1y_excess": float((wr - wb.reindex(wr.index)).min()) if len(wr) else float("nan"),
           "switches_per_pair_year": float(np.mean(ev["trades"] / ev["years"])),
           "turnover_per_pair_year": float(np.mean(ev["turn"] / ev["years"])), "_ex_monthly": ex, "_wr": wr, "_wb": wb}
    # 관문 재료
    hw = held_weights(plan, t0s)
    wmean = hw.mean(axis=0, skipna=True)
    mix = evaluate(d, mix_plan(wmean, t0s), t0s)
    out["vs_mix"] = chain_vs(pooled, mix["pooled"])
    from quant.lab.attribution import ols_hac
    y = (pooled.pct_change() - u.reindex(pooled.index).pct_change()).iloc[1:]
    x = pair_country_ex(d.rH, d.rU, navs).reindex(y.index)
    try:
        r = ols_hac(y.to_numpy(float), x.to_numpy(float), lags=12)
        out["hac"] = {"alpha_ann": float(r["coef"][0] * 12), "t": float(r["t"][0]), "beta": float(r["coef"][1]), "r2": float(r["r2"])}
    except Exception as e:  # noqa: BLE001
        out["hac"] = {"alpha_ann": float("nan"), "error": type(e).__name__}
    e2 = evaluate(d, plan, t0s, cost=2 * COST)
    out["cost_x2"] = chain_diff(e2["pooled"], u, 2 * COST)
    eo = evaluate(d, plan, t0s, old=True)
    out["old_cost"] = chain_diff(eo["pooled"], u, start_cost_series(eo["pooled"]))
    pl, tl = cell_plan(d, cell, lags=lags_plus(EXTRA_LAG))
    if len(tl):
        el = evaluate(d, pl, tl)
        out["extra_lag"] = chain_diff(el["pooled"], R13.u_nav(d.rU, el["navs"].index[0]), COST)
    else:
        out["extra_lag"] = float("nan")
    out["no_jpn"] = chain_diff(R13.pooled(navs, [c for c in navs.columns if c != NO_JPN]), u, COST)
    pairs = {}
    for iso in navs.columns:
        pw, pb = windows(R13.pair_nav(navs, iso), u, COST)
        if len(pw):
            pairs[iso] = {"win": W.win_rate(pw, pb), "chain_diff": W.chain_mean(pw) - W.chain_mean(pb), "t0": str(t0s[iso]), "windows": int(len(pw))}
    out["pairs_scored"] = len(pairs)
    out["pair_chain_pos_share"] = float(np.mean([p["chain_diff"] > 0 for p in pairs.values()])) if pairs else float("nan")
    out["_pairs"] = pairs
    # 보고만
    try:
        out["fake_rank"] = fake_rank(d, cell, out["chain_diff"])
    except Exception as e:  # noqa: BLE001
        out["fake_rank"] = {"error": type(e).__name__}
    if raw is not None:
        try:
            from . import round13_diag as D13
            fx = D13.fx_index({"ctry": raw["ctry"]}, d.rH.index)
            yy = pd.Series(y.to_numpy(), index=y.index.to_period("M"))
            j = pd.concat([yy, fx.reindex(yy.index)], axis=1, keys=["y", "x"]).dropna()
            r = ols_hac(j["y"].to_numpy(), j[["x"]].to_numpy(), lags=12)
            out["dollar_report"] = {"r2": float(r["r2"]), "beta": float(r["coef"][1]), "alpha_ann": float(r["coef"][0] * 12), "alpha_t": float(r["t"][0])}
        except Exception as e:  # noqa: BLE001
            out["dollar_report"] = {"error": type(e).__name__}
    out["_nav"], out["_u"], out["_navs"] = pooled, u, navs
    return out


def fake_rank(d: Data, cell: dict, real: float, reps: int = FAKE_REPS, seed: int = SEED) -> dict:
    """보고만: 쌍 백분위를 다른 나라 것으로 섞은 가짜 판 reps개 가운데 본 판 사슬 차이의 순위(가짜 ≥ 본 판 비율)."""
    P = percentiles(d)[cell["signal"]]
    rng = np.random.default_rng(seed)
    vals = []
    cols = list(P.columns)
    for _ in range(reps):
        perm = rng.permutation(cols)
        Pf = P[perm].copy()
        Pf.columns = cols
        plan, t0s = make_plan(held_targets(Pf, cell["buf"]), d.rH)
        if not len(t0s):
            continue
        ev = evaluate(d, plan, t0s)
        vals.append(chain_diff(ev["pooled"], ev["u"], COST))
    v = np.array([x for x in vals if x == x])
    return {"reps": int(len(v)), "share_fake_ge_real": float(np.mean(v >= real)) if len(v) else float("nan"),
            "fake_median": float(np.median(v)) if len(v) else float("nan")}


def dsr_for(rows: dict, n: int) -> dict:
    """칸마다 DSR(`multitest.dsr_cells` — 17~19차와 같음): T = 그 칸의 달 수, 시도 분산의 이웃 = 같은 가족(X) 칸.
    늦게 연 X2·X3도 자기 표본 길이로 1/T 바닥을 잡는다(Codex #553)."""
    from quant.lab import multitest as MT
    good = {k: v["_ex_monthly"] for k, v in rows.items() if "error" not in v}
    return MT.dsr_cells(good, {k: "X" for k in good}, n) if good else {}


def n_program(k: int, runs_before: int = 0) -> int:
    """프로그램 전체 누적 시도 수: 예전 673 + 이번에 잰 칸 수 × (앞선 잠금 실행 수 + 1) — 다시 재면(R20_RERUN) 그만큼 는다(19차와 같음)."""
    return PREV_TRIALS + k * (runs_before + 1)


def gate_cells(rows: dict, cs: list[dict], runs_before: int = 0) -> dict:
    """발견 관문(설계 #380 '통과 기준' — 모두)."""
    k = len(rows)
    dsr = dsr_for(rows, k)
    dsr_all = dsr_for(rows, n_program(k, runs_before))
    dsr_cons = dsr_for(rows, k + R13_PAIR_CELLS)
    out = {}
    for n, r in rows.items():
        if "error" in r:
            out[n] = {"pass": False, "why": r["error"]}
            continue
        v = W.verdict(r["_wr"], r["_wb"], dsr.get(n, float("nan")))
        g = {"ⓐ 1년 이긴 비율 ≥ 55%": v["checks"]["a_win_1y"], "ⓑ 사슬 > 미국": v["checks"]["b_chain_1y"], "ⓒ DSR ≥ 0.5": v["checks"]["c_dsr"],
             "고정 섞기보다 높음": r["vs_mix"] > 0, "HAC 남는 이득 > 0": (r["hac"].get("alpha_ann") or float("nan")) > 0,
             "앞 절반 > 미국": r["half1"] > 0, "뒤 절반 > 미국": r["half2"] > 0, "비용 2배 > 미국": r["cost_x2"] > 0,
             "1990 전 0.50% > 미국": r["old_cost"] > 0, "발표 1달 더 늦춤 > 미국": r["extra_lag"] > 0,
             "최고 12개월 뺌 > 미국": r["chain_diff_no_block"] > 0, "일본 뺌 > 미국": r["no_jpn"] > 0,
             "사슬 > 미국인 쌍 ≥ 2/3": r["pair_chain_pos_share"] >= PAIR_SHARE_BAR - 1e-12}
        g = {a: bool(b) for a, b in g.items()}
        out[n] = {"gates": g, "pass": all(g.values()), "dsr": dsr.get(n), "dsr_program_report": dsr_all.get(n), "dsr_with_r13_report": dsr_cons.get(n),
                  "verdict_report": v["report"]}
    return {"cells": out, "n_round": k}


def promote(gate: dict, rows: dict) -> str | None:
    """발견 관문을 다 넘은 칸 가운데 DSR이 가장 높은 1칸(동점이면 X1 → X2 → X3). X3은 X1·X2 가운데 나은 쪽보다 사슬이 높을 때만."""
    order = ["X1_EXP", "X2_RATE", "X3_MIX"]
    ok = [n for n in order if gate["cells"].get(n, {}).get("pass")]
    if "X3_MIX" in ok:
        vs = [rows.get("X3_MIX", {}).get(f"vs_{o}") for o in ("X1_EXP", "X2_RATE")]
        if not all(isinstance(x, (int, float)) and math.isfinite(x) and x > 0 for x in vs):   # 두 비교가 모두 있고 유한하고 > 0일 때만(Codex #553)
            ok.remove("X3_MIX")
    if not ok:
        return None
    best = max(ok, key=lambda n: (gate["cells"][n]["dsr"] or -1, -order.index(n)))
    return best


# ---------------------------------------------------------------- 관문(수익 안 봄)

def g_files(raw: dict, man: dict) -> dict:
    ff = man.get("ff", {}) or {}
    mc = man.get("macro", {}) or {}
    miss = [f for f in (BUNDLE, KF_M) if raw.get("ctry" if f == BUNDLE else f) is None or not (ff.get(f) or {}).get("sha256")]
    miss += [s for s in EXP_NAMES + RATE_NAMES if raw["macro"].get(s) is None or not (mc.get(s) or {}).get("sha256")]
    return {"pass": not miss, "missing": miss, "exp_series": {s: (mc.get(s) or {}).get("series_id") for s in EXP_NAMES}}


def g_history(d: Data) -> dict:
    """G1: 나라별 수출이 1973-01 전부터 있는지(아니면 그 쌍은 늦게 연다), 1980-01까지 연 X1 쌍 수, X2 쌍(금리 1985-01 전부터)."""
    first = {c: (str(d.exp[c].first_valid_index()) if c in d.exp and d.exp[c].first_valid_index() is not None else None) for c in list(PAIRS) + [US]}
    late = [c for c in PAIRS if first.get(c) is None or pd.Period(first[c], "M") >= EXP_BEFORE]
    _, t1 = cell_plan(d, {"signal": "exp", "buf": BUF})
    open_by = int(sum(1 for t in t1.values if t <= OPEN_BY))
    rp = rate_pairs(d.rate)
    rfirst = {c: (str(d.rate[c].first_valid_index()) if c in d.rate and d.rate[c].first_valid_index() is not None else None) for c in list(PAIRS) + [US]}
    return {"pass": open_by >= OPEN_MIN and first.get(US) is not None, "exp_first": first, "late_exp": late, "x1_open_by_1980": open_by,
            "x2_pairs": rp, "rate_first": rfirst}


def g_cut(d: Data) -> dict:
    try:
        d.check()
        return {"pass": True, "rows_after_1999": 0}
    except DiscoveryCut as e:
        return {"pass": False, "why": str(e)}


def perturb(d: Data, t: pd.Period, rng) -> Data:
    """t 뒤 원자료를 나라마다 다른 수로 바꾼다(수출은 0.33~3배, 금리·수익은 −3~3배)."""
    x = d.copy()
    for c in x.exp.columns:
        x.exp.loc[x.exp.index > t, c] *= float(np.exp(rng.uniform(-1.1, 1.1)))
    for c in x.rate.columns:
        x.rate.loc[x.rate.index > t, c] *= float(rng.uniform(-3, 3))
    for c in x.rH.columns:
        x.rH.loc[x.rH.index > t, c] *= float(rng.uniform(-3, 3))
    x.rU.loc[x.rU.index > t] *= float(rng.uniform(-3, 3))
    return x


def _held_until(d: Data, sig: str, t: pd.Period, lags: dict | None = None) -> pd.DataFrame:
    """체결 달 ≤ t+1의 목표(결정 달 ≤ t)."""
    H = held_targets(percentiles(d, lags=lags)[sig])
    return H.loc[:t + 1]


def leak_test(d: Data, n_dates: int = 4, seed: int = 380) -> dict:
    """G3-1 원자료 흔들기: t 뒤 값을 바꿔도 t까지의 결정(체결 ≤ t+1)이 같아야 하고, 미래 한 달을 보는 판(LEAKY)은 달라야 한다(검사의 힘)."""
    rng = np.random.default_rng(seed)
    months = pd.period_range(pd.Period("1978-01", "M"), pd.Period("1998-12", "M"), freq="M")
    dates = sorted(rng.choice(len(months), n_dates, replace=False))
    same, power = {}, {}
    for i in dates:
        t = months[i]
        x = perturb(d, t, rng)
        for sig in ("exp", "rate", "mix"):
            a, b = _held_until(d, sig, t), _held_until(x, sig, t)
            same.setdefault(sig, []).append(bool(a.fillna(-1).equals(b.fillna(-1))))
            a1, b1 = _held_until(d, sig, t, LEAKY), _held_until(x, sig, t, LEAKY)
            power.setdefault(sig, []).append(not bool(a1.fillna(-1).equals(b1.fillna(-1))))
    ok = all(all(v) for v in same.values()) and all(any(v) for v in power.values())
    return {"pass": ok, "dates": [str(months[i]) for i in dates], "same": {k: float(np.mean(v)) for k, v in same.items()},
            "shifted_differs": {k: float(np.mean(v)) for k, v in power.items()}}


def revision_test(d: Data, reps: int = REV_REPS, pct: float = REV_PCT, months: int = REV_MONTHS, seed: int = 381) -> dict:
    """G3-2 수정 흔들기(X1·X3): 결정 달마다 그때 알려진 최근 months개월 수출 값을 ±pct 무작위로 바꿔(결정마다 따로) 그 결정의 칸을 다시 셈.
    지난 신호(백분위의 기록)는 그대로 둔다. 발견 결정 달·신호가 있는 쌍에서 칸이 같은 비율의 평균 ≥ 90%."""
    rng = np.random.default_rng(seed)
    base = percentiles(d)
    x = d.exp.where(d.exp > 0)
    idx = x.index
    cols = list(x.columns)
    jus = cols.index(US)
    pcols = [c for c in base["exp"].columns]
    jp = [cols.index(c) for c in pcols]
    X = x.to_numpy(float)
    s3 = x.rolling(WIN3, min_periods=WIN3).sum().to_numpy(float)
    g = np.full_like(s3, np.nan)
    g[12:] = np.log(s3[12:]) - np.log(s3[:-12])
    raw1 = pair_signal(exp_accel(d.exp), LAG["exp"], pcols)
    R1 = raw1.to_numpy(float)
    c0e = to_cell(base["exp"]).reindex(columns=pcols).to_numpy(float)
    p2 = base["rate"].reindex(columns=pcols).to_numpy(float)
    c0m = to_cell(base["mix"]).reindex(columns=pcols).to_numpy(float)
    dec = [idx.get_loc(T) for T in pd.period_range(DISC_FIRST - 1, DISC_LAST - 1, freq="M") if T in idx]
    hist = {}
    for r in dec:
        for k in range(len(pcols)):
            h = R1[:r, k]
            hist[(r, k)] = np.sort(h[np.isfinite(h)])
    share_e, share_m = [], []
    for _ in range(reps):
        se, sm = [], []
        for r in dec:
            t = r - LAG["exp"]
            if t - months + 1 < 0 or t - 12 < 0:
                continue
            seg = X[t - months + 1:t + 1] * (1 + rng.uniform(-pct, pct, size=(months, len(cols))))
            gt = np.log(seg[-WIN3:].sum(axis=0)) - np.log(s3[t - 12])
            m = gt - g[t - ACC]
            for k, j in enumerate(jp):
                v = m[j] - m[jus]
                h = hist[(r, k)]
                if not np.isfinite(v) or len(h) + 1 < MIN_HIST:
                    continue
                pc = (np.searchsorted(h, v, side="right") + 1) / (len(h) + 1)
                ce = WEIGHTS[2] if pc >= HI - 1e-12 else WEIGHTS[0] if pc <= LO + 1e-12 else WEIGHTS[1]
                if np.isfinite(c0e[r, k]):
                    se.append(ce == c0e[r, k])
                if np.isfinite(p2[r, k]) and np.isfinite(c0m[r, k]):
                    pm = (pc + p2[r, k]) / 2
                    cm = WEIGHTS[2] if pm >= HI - 1e-12 else WEIGHTS[0] if pm <= LO + 1e-12 else WEIGHTS[1]
                    sm.append(cm == c0m[r, k])
        share_e.append(float(np.mean(se)) if se else float("nan"))
        share_m.append(float(np.mean(sm)) if sm else float("nan"))
    res = {k: {"mean": float(np.nanmean(v)) if np.isfinite(v).any() else float("nan"),
               "min": float(np.nanmin(v)) if np.isfinite(v).any() else float("nan")}
           for k, v in (("exp", np.array(share_e)), ("mix", np.array(share_m)))}
    return {"pass": all(v["mean"] >= REV_BAR for v in res.values()), "reps": reps, "share_same": res}


def _nz(s) -> str:
    return re.sub(r"[\s\-\.·]", "", str(s or "")).upper()


def kr_vessel(name, index_name) -> str | None:
    """국내 상장 ETF 이름 → 그릇(K200 = 브랜드 + '200'(TR), SPX = 미국S&P500 대표형). 제외 낱말(레버리지·인버스·선물·커버드·(H) 등)은 None."""
    n = _nz(name)
    if any(_nz(w) in n for w in R19.KR_EXCLUDE):
        return None
    from quant.lab import s2 as S2
    if re.search(S2.REF_NAME_RE, R17._norm(name)) and not any(x in R17._norm(name) for x in S2.REF_EXCLUDE):
        return "SPX"
    if "미국" not in n and re.fullmatch(r"[A-Z가-힣]*200(TR)?", n):           # 브랜드 + 200(TR): 코스피200 대표형
        return "K200"
    return None


def g_s2(kr: pd.DataFrame | None) -> dict:
    from quant.lab import s2 as S2
    r = S2.count(kr, kr_vessel, list(VESSELS), LAST, min_vessels=len(VESSELS))
    return {"pass": bool(r.get("pass")), "ok": r.get("ok"), "vessels": r.get("vessels"), "why": r.get("why"), "days": r.get("days")}


def gates_all(raw: dict, man: dict, *, kr: pd.DataFrame | None) -> tuple[dict, Data | None]:
    g = {"G0 파일·SHA": g_files(raw, man)}
    if not g["G0 파일·SHA"]["pass"]:
        g["pass"] = False
        return g, None
    d = build(raw)
    g["G1 기록 길이"] = g_history(d)
    g["G2 2000년 뒤 0줄"] = g_cut(d)
    g["G3 원자료 흔들기"] = leak_test(d)
    g["G3 수정 흔들기"] = revision_test(d)
    g["G4 국내 그릇(S2)"] = g_s2(kr)
    g["pass"] = all(v["pass"] for k, v in g.items() if isinstance(v, dict))
    return g, d


# ---------------------------------------------------------------- 실행

def load_raw(store) -> tuple[dict, dict, pd.DataFrame | None]:
    """켄 프렌치(R2 `ff/`) 나라 묶음·미국 시장 + OECD 수출·금리(R2 `macro/`) + KRX ETF 전체(S2, 2024-01~2025-06)."""
    from quant.ingest import french as F
    from quant.ingest import oecd as O
    raw = {"ctry": F.load(store, BUNDLE), KF_M: F.load(store, KF_M), "macro": {s: O.load(store, s) for s in EXP_NAMES + RATE_NAMES}}
    man = {"ff": store.get_json("ff/manifest.json", {}) or {}, "macro": store.get_json("macro/manifest.json", {}) or {}}
    kr = None
    try:
        from quant.kr import krx_index as KI
        kr = KI.load(store, "etf_all")
        if len(kr):
            kr = kr[(pd.to_datetime(kr["date"]) >= pd.Timestamp("2024-01-01")) & (pd.to_datetime(kr["date"]) <= LAST)]
    except Exception:  # noqa: BLE001 — S2가 '자료 없음'으로 미달
        kr = None
    return raw, man, kr


def plain(v):
    return R11.plain(v)


def _strip(r: dict) -> dict:
    return {k: v for k, v in r.items() if not k.startswith("_")}


def _f(v, kind="pp"):
    return R11.pp(v) if kind == "pp" else R11.pct(v, 0) if kind == "pct" else ("—" if v is None or v != v else f"{v:.2f}")


def table(meta: dict, g: dict, pre: dict | None = None, rows: dict | None = None, gate: dict | None = None, extra: dict | None = None) -> str:
    L = [f"# 20차 거시 모멘텀 쌍 (Fable 설계 #{PLAN_ISSUE}) — 발견 1975-01~1999-12(달러, 선진국 쌍 평균 장부)", "",
         f"- 판 {meta['code_version']} · 칸 {meta['cells']}개 · 칸 해시 `{meta['cells_hash']}` · 누적 시도 {meta['n_trials']}", ""]
    L.append("## 자료 관문(수익 안 봄)")
    for k, v in g.items():
        if not isinstance(v, dict):
            continue
        brief = {kk: vv for kk, vv in v.items() if kk not in ("exp_series", "exp_first", "rate_first", "vessels")}
        L.append(f"- {k}: {'○' if v.get('pass') else '×'} {json.dumps(plain(brief), ensure_ascii=False)[:600]}")
    if pre:
        L += ["", "## S0·S1(수익을 보기 전 — 장부는 돌리지만 평균 수익은 출력하지 않는다)", "",
              "| 칸 | 첫 체결 | 쌍 | TE | 연 비용 | 년수 | N | 문턱 | μ* | c | 미국과 같은 달 | 결과 |", "|---|---|---|---|---|---|---|---|---|---|---|---|"]
        for n, p in pre.items():
            s = p.get("s0") or {}
            L.append(f"| {n} | {p.get('t0', '—')} | {p.get('pairs', '—')} | {R11.pct(s.get('te'))} | {R11.pct(s.get('cost'), 2)} | "
                     f"{_f(s.get('years'), 'n')} | {s.get('n', '—')} | {_f(s.get('bar'), 'n')} | {R11.pct(s.get('mu_star'), 2)} | {R11.pct(s.get('cap'), 2)} | "
                     f"{R11.pct(p.get('share_same_as_us'))} | {p.get('why')} |")
    if rows:
        L += ["", "## 발견 결과(1회, 잠근 뒤)", "",
              "| 칸 | 이긴 비율 | 사슬 차이 | DSR | 고정 섞기 대비 | HAC 남는 이득 | 앞 절반 | 뒤 절반 | 비용 2배 | 1990 전 0.50% | 1달 더 늦춤 | 최고 12개월 뺌 | 일본 뺌 | 사슬>미국 쌍 | 결과 |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
        for n, r in rows.items():
            if "error" in r:
                L.append(f"| {n} | 오류 {r['error']} |" + " |" * 14)
                continue
            gc = (gate or {}).get("cells", {}).get(n, {})
            L.append(f"| {n} | {_f(r['win'], 'pct')} | {_f(r['chain_diff'])} | {_f(gc.get('dsr'), 'n')} | {_f(r['vs_mix'])} | {_f(r['hac'].get('alpha_ann'))} | "
                     f"{_f(r['half1'])} | {_f(r['half2'])} | {_f(r['cost_x2'])} | {_f(r['old_cost'])} | {_f(r['extra_lag'])} | {_f(r['chain_diff_no_block'])} | "
                     f"{_f(r['no_jpn'])} | {_f(r['pair_chain_pos_share'], 'pct')} | {'통과' if gc.get('pass') else '탈락'} |")
        if gate:
            L += ["", f"- 올림: {gate.get('promote') or '없음'} · 라운드 N {gate.get('n_round')}"]
    if extra:
        L += ["", "## 보고만"]
        for k, v in extra.items():
            L.append(f"- {k}: {json.dumps(plain(v), ensure_ascii=False)[:800]}")
    if meta.get("note"):
        L += ["", f"> {meta['note']}"]
    return "\n".join(L) + "\n"


def _write(out, name: str, md: str, js: dict) -> None:
    (out / f"{name}.md").write_text(md)
    (out / f"{name}.json").write_text(json.dumps(plain(js), ensure_ascii=False, indent=1, default=str))
    print(md)


def run(conn, store, *, ids: set[str], sha: str, out, log=print) -> int:
    """R20_GATES: 자료 관문·S0·S1·S2(잠금 없음, 평균 수익 출력 없음). R20: 관문 → S0 → 칸 목록 저장 → 잠금 → 1회 → 판정 → 기록.
    R20C: 올린 칸이 있을 때만 — 확인 코드는 그때 설계 #380 절차대로 만든다."""
    from quant.kr import oneshot
    from quant.kr.run import fresh_conn
    t_0 = time.time()
    cs = cells()
    by = {c["name"]: c for c in cs}
    meta = {"plan_issue": PLAN_ISSUE, "round": 20, "code_version": sha, "n_trials": PREV_TRIALS, "cells": len(cs), "cells_hash": cells_hash(cs)}
    if "R20C" in ids:
        prom = (store.get_json("lab/r20/promote.json", {}) or {}) if store is not None else {}
        if not prom.get("name"):
            print("20차 확인: 올린 칸 없음 → 돌리지 않는다(한국 대 미국 2001-06~2025-06은 깨끗한 채로 둠)")
            return 0
        raise SystemExit("20차 확인: 올린 칸이 있다 — 설계 #380 절차대로 확인 코드(R20C)를 만든 뒤 돌린다")
    reason = os.environ.get("R20_RERUN") or None
    if "R20" in ids and oneshot.taken(conn, KEY) and not reason:
        raise SystemExit(f"{KEY}: 이미 잠겨 있다 — 한 번만 잰다")
    raw, man, kr = load_raw(store)
    g, d = gates_all(raw, man, kr=kr)
    log("자료 관문: " + ("통과" if g["pass"] else "미달") + " " + " ".join(f"{k.split()[0]}={'○' if v['pass'] else '×'}"
                                                                     for k, v in g.items() if isinstance(v, dict)))
    pre: dict = {}
    plans: dict = {}
    if d is not None:
        P = percentiles(d)
        for c in cs:
            plan, t0s = cell_plan(d, c, P)
            plans[c["name"]] = (plan, t0s)
            pre[c["name"]] = precheck(d, c, plan, t0s)
    if not g["pass"] or "R20" not in ids:
        if not g["pass"]:
            meta["note"] = "자료 관문 미달 → 잠그지 않음(시도 0)"
        _write(out, "r20", table(meta, g, pre), {"meta": meta, "gates": g, "pre": pre})
        return 0 if (g["pass"] or "R20" not in ids) else 1
    measure_ids = [n for n in by if pre[n]["measure"]]
    if not measure_ids:
        meta["note"] = "넘는 칸 0개(실제 S0) → 잠그지 않고 끝(시도 0)"
        _write(out, "r20", table(meta, g, pre), {"meta": meta, "gates": g, "pre": pre})
        return 0
    if store is not None:
        store.put_json("lab/r20/cells.json", {"hash": meta["cells_hash"], "plan": PLAN_ISSUE, "cells": cs, "measure": measure_ids, "pre": plain(pre)})
    conn = fresh_conn(conn)
    before = R19._lock_count(conn, KEY)          # 앞선 잠금 실행 수(잠금 줄만 센다 — 결과 줄은 세지 않음)
    oneshot.acquire(conn, KEY, plan=PLAN_ISSUE, period=PERIOD, sha=sha, data_version=f"cells:{meta['cells_hash']}|measure:{','.join(measure_ids)}",
                    reason=reason)
    rows: dict = {}
    for n in measure_ids:
        try:
            plan, t0s = plans[n]
            rows[n] = measure(d, by[n], plan, t0s, raw=raw)
        except Exception as e:  # noqa: BLE001 — 오류 난 칸도 센다
            rows[n] = {"error": f"{type(e).__name__}: {str(e)[:120]}"}
    if "X3_MIX" in rows and "error" not in rows["X3_MIX"]:
        for o in ("X1_EXP", "X2_RATE"):
            if o in rows and "error" not in rows[o]:
                rows["X3_MIX"][f"vs_{o}"] = chain_vs(rows["X3_MIX"]["_nav"], rows[o]["_nav"])
    gate = gate_cells(rows, cs, before)
    gate["promote"] = promote(gate, rows)
    n_trials = n_program(len(rows), before)
    meta.update({"n_trials": n_trials, "measured": len(rows)})
    if reason:
        meta["rerun"] = {"reason": reason, "run_no": before + 1}
    extra = {}
    for n, r in rows.items():
        if "error" in r:
            continue
        extra[f"{n} 보고"] = {k: r.get(k) for k in ("te", "mdd", "mdd_ref", "worst_1y_excess", "turnover_per_pair_year", "switches_per_pair_year",
                                                   "ex_sharpe_ann", "fake_rank", "dollar_report", "hac", "pairs_scored", "n_windows", "start")} | \
            {"dsr_program": gate["cells"][n].get("dsr_program_report"), "dsr_with_r13": gate["cells"][n].get("dsr_with_r13_report"),
             "tail_eras": gate["cells"][n].get("verdict_report"), "vs_x1": r.get("vs_X1_EXP"), "vs_x2": r.get("vs_X2_RATE"),
             "pairs": {k: {"win": v["win"], "chain_diff": v["chain_diff"]} for k, v in r.get("_pairs", {}).items()}}
    log(f"잰 칸 {len(rows)} · 통과 {sum(1 for v in gate['cells'].values() if v.get('pass'))} · 올림 {gate['promote']} ({time.time() - t_0:.0f}초)")
    if store is not None:
        pm = gate["promote"]
        store.put_json("lab/r20/promote.json", {"plan": PLAN_ISSUE, "cells_hash": meta["cells_hash"], "name": pm, "cell": by[pm] if pm else None})
    conn = fresh_conn(conn)
    if conn is not None:
        from quant.lab.registry import DbRegistry, Experiment
        reg = DbRegistry(conn)
        mc = man.get("macro", {}) or {}
        dv = "ff:" + ",".join(sorted({(man.get("ff", {}).get(f) or {}).get("vintage") or "" for f in (BUNDLE, KF_M)})) + \
             "|macro:" + ",".join(sorted({(mc.get(s) or {}).get("vintage") or "" for s in EXP_NAMES + RATE_NAMES}))
        for n, r in rows.items():
            m = _strip(r) | {"gate": plain(gate["cells"].get(n)), "n_trials": n_trials, "n_round": len(rows), "domain": "discovery",
                             "family": by[n]["family"], "hash": by[n]["hash"], "pre": plain(pre.get(n))}
            reg.add(Experiment(f"R20_{n}", by[n]["id"], {"plan": PLAN_ISSUE, "round": 20, "cell": {x: y for x, y in by[n].items() if x != "name"}},
                               PERIOD, dv, sha, plain(m), False))
        conn.commit()
    meta["elapsed_s"] = round(time.time() - t_0)
    _write(out, "r20", table(meta, g, pre, rows, gate, extra), {"meta": meta, "gates": g, "pre": pre, "gate": gate, "extra": extra,
                                                               "rows": {n: _strip(r) for n, r in rows.items()}})
    return 0
