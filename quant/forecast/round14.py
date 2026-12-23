"""실험실 14차(설계 #314): 늘 미국 주식 — 환 노출만 켜고 끄기(F), 미국 스타일 고정 보유(E), 1월 중소형(C). 발견만.

실행: lab-kr `mode=run ids=R14_GATES`(자료 관문 + 수익 보기 전 점검 S0·S1·S2, 잠금 없음, 시도 0) → `ids=R14`(관문 → 점검 → 칸 목록·해시
→ 잠금 → 1회 → 발견 관문 자동 판정 → 조건부 ML). 다시 재기는 사람이 `R14_RERUN`에 이유를 적을 때만이고, 그때 N이 는다.
확인(R14C)은 올린 칸이 생기면 설계 #314 절차 그대로 만든다.

F(환 노출 켜고 끄기): 선진국 통화(설계 15개, 관문 Q1·Q2를 넘은 나라만)의 투자자가 미국 시장을 든다고 보고 1975-01~1999-12 달 단위로 잰다.
- 미국 시장 달러 수익 = 켄 프렌치 `F-F_Research_Data_Factors`(달) Mkt−RF + RF.
- 자국 통화의 달러 대비 변화 = 켄 프렌치 나라 묶음의 달러 ÷ 현지 통화 수익((1 + 달러) ÷ (1 + 현지) − 1, + = 자국 통화 강세).
- U(기준, 환노출) = (1 + 미국 달러 수익) ÷ (1 + 자국 통화 변화) − 1. 비용·보수 0.
- 헤지 판 = 미국 달러 수익 + (자국 − 미국 3개월 금리, 전달 월평균) ÷ 12. 칸 = h × 헤지 판 + (1 − h) × 환노출 판.
- 장부는 13차 쌍 장부 그대로(통화마다 신호가 준비된 달에 U로 연다, 바뀐 비중 1당 편도 1990 전 0.50%·뒤 0.25%,
  보수 헤지 판 0.40%·환노출 판 0.10%). 모은 장부 = 그 달 열린 통화의 평균, 기준도 같은 통화의 U 평균.
- 신호(t 달 말, t+1 달 보유): 금리차 = t−1 달 월평균, CPI 2달 늦춤, 실질환율 z는 그 달까지의 확장 평균·표준편차(최소 60달),
  미국 추세 = t 달 말 총수익 지수 > 최근 10달 평균.
E(미국 스타일 고정)·C(1월 중소형): 켄 프렌치 미국 일 자료, 11차 장부(`round11.book`). 기준 = 미국 시장(비용·보수 0) — 'S&P'가 아니라 '미국 시장'.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import time
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from quant.lab import multitest as MT
from quant.lab import windows as W
from quant.lab.attribution import ols_hac

from . import round11 as R11
from . import round13 as R13
from .round12 import expanding_pct

PLAN_ISSUE = 314
PREV_TRIALS = 665
KEY = "R14"
PERIOD = "dev"
S0_N = 680                                              # 설계가 S0 계산에 쓴 누적 N(665 + 이번 최대 15)
DISC_FIRST, DISC_LAST = pd.Period("1975-01", "M"), pd.Period("1999-12", "M")
DISC_END = pd.Timestamp("1999-12-31")
CCY = {"AUS": "AU", "AUT": "AT", "BEL": "BE", "CAN": "CA", "DNK": "DK", "FRA": "FR", "DEU": "DE", "ITA": "IT", "JPN": "JP", "NLD": "NL",
       "NOR": "NO", "ESP": "ES", "SWE": "SE", "CHE": "CH", "GBR": "GB"}
DEX = {"JPN": ("DEXJPUS", False), "GBR": ("DEXUSUK", True), "CHE": ("DEXSZUS", False), "CAN": ("DEXCAUS", False), "AUS": ("DEXUSAL", True),
       "SWE": ("DEXSDUS", False), "NOR": ("DEXNOUS", False), "DNK": ("DEXDNUS", False), "DEU": ("DEXGEUS", False), "FRA": ("DEXFRUS", False),
       "ITA": ("DEXITUS", False), "ESP": ("DEXSPUS", False), "BEL": ("DEXBEUS", False), "NLD": ("DEXNEUS", False)}   # (시리즈, 값이 '자국 통화당 달러'가 아니라 '달러당 자국 통화의 역'인가)
US_RATE = "IR3TIB01USM156N"
KF_M, KF_D = "F-F_Research_Data_Factors", "F-F_Research_Data_Factors_daily"
COST_OLD, COST_NEW, COST_SWITCH = 0.005, 0.0025, pd.Period("1990-01", "M")
FEE_H, FEE_U = 0.004, 0.001
E_COST_OLD, E_COST_NEW, E_FIXED_END = 0.005, 0.001, pd.Timestamp("1975-05-01")
E_FEE = 0.005
C1_SMALL_EXTRA = 0.005                                 # 1975-05 전 작은 종목 쪽 편도 더함
Q1_LATEST = pd.Period("1985-01", "M")
Q2_BAR = 0.99
PPP_MIN, CARRY_BAND, Z_BAND, TREND_N = 60, 0.01, 0.5, 10
ML_FIRST = pd.Period("1985-01", "M")
ML_BAND = 0.001
F_IR_CAP = 0.8                                          # F의 '문헌 상한': 설계 ② 문단의 환율 전략 IR 0.8 → c = 0.8 × TE(PM, 설계 표에 F의 c가 없음)
WIN_BAR, DSR_BAR, FWER = 0.55, 0.50, 0.10
MAX_PROMOTE, MAX_PER_FAMILY = 4, 2
SEED = 20261203
FAMILY = {"F": "환 노출 켜고 끄기", "E": "미국 스타일 고정", "C": "달력(1월 중소형)"}
NAMES_NOW, NAMES_YEAR_AGO = R13.NAMES_NOW, R13.NAMES_YEAR_AGO
KNOWN = {"F1_CARRY": "캐리(Fama 1984, Lustig 외 2011)", "F2_PPP": "PPP 되돌림(Rogoff 1996)", "F3_CV": "캐리 + 가치", "F7_TRH": "위기 때 달러 강세",
         "E1_LVOL": "저변동(Baker 외 2011)", "E2_QUAL": "퀄리티(Novy-Marx 2013)", "E3_EQW": "동일가중", "E4_MOMB": "모멘텀(Jegadeesh-Titman 1993)",
         "C1_JAN": "1월 효과(Keim 1983, 발표 뒤 약해짐)"}


class DiscoveryCut(R13.DiscoveryCut):
    """발견 코드가 2000-01-01 이후 자료를 받았다."""


# ---------------------------------------------------------------- 칸 목록(설계 #314 그대로, 13 = 무조건 10 + 조건부 ML 3)

def cells() -> list[dict]:
    cs = [
        {"id": "F0_H50", "family": "F", "rule": "fixed", "h": 0.5},
        {"id": "F1_CARRY", "family": "F", "rule": "carry", "band": CARRY_BAND, "h": [0.2, 0.5, 0.8]},
        {"id": "F2_PPP", "family": "F", "rule": "ppp", "band": Z_BAND, "min": PPP_MIN, "h": [0.2, 0.5, 0.8]},
        {"id": "F3_CV", "family": "F", "rule": "cv", "h": [0.2, 0.5, 0.8]},
        {"id": "F7_TRH", "family": "F", "rule": "trend", "n": TREND_N, "h": [0.2, 0.8]},
        {"id": "F4_RIDGE", "family": "F", "rule": "ml", "model": "ridge", "alpha": 10.0, "band": ML_BAND, "after": ["F1_CARRY", "F2_PPP", "F3_CV", "F7_TRH"]},
        {"id": "F5_HGB", "family": "F", "rule": "ml", "model": "hgb", "depth": 2, "lr": 0.05, "iters": 200, "leaf": 50, "seeds": 5, "band": ML_BAND,
         "after": ["F4_RIDGE"]},
        {"id": "F6_MLP", "family": "F", "rule": "ml", "model": "mlp", "hidden": 16, "alpha": 1e-3, "iters": 200, "seeds": 5, "band": ML_BAND,
         "after": ["F5_HGB"]},
        {"id": "E1_LVOL", "start": "1963-07", "family": "E", "rule": "hold", "files": ["Portfolios_Formed_on_VAR_Daily", "Portfolios_Formed_on_VAR"], "col": "Lo 20",
         "weight": "value", "inner": 0.0, "cap": 0.010, "etf": ["저변동"]},
        {"id": "E2_QUAL", "start": "1963-07", "family": "E", "rule": "hold", "files": ["Portfolios_Formed_on_OP_Daily", "Portfolios_Formed_on_OP"], "col": "Hi 30",
         "weight": "value", "inner": 0.0, "cap": 0.020, "etf": ["퀄리티"]},
        {"id": "E3_EQW", "start": "1927-07", "family": "E", "rule": "hold", "files": ["Portfolios_Formed_on_ME_Daily", "Portfolios_Formed_on_ME"], "col": "Hi 30",
         "weight": "equal", "inner": 0.003, "cap": 0.015, "etf": ["동일가중"]},
        {"id": "E4_MOMB", "start": "1927-07", "family": "E", "rule": "hold", "files": ["6_Portfolios_ME_Prior_12_2_Daily", "6_Portfolios_ME_Prior_12_2"], "col": "BIG HiPRIOR",
         "weight": "value", "inner": 0.010, "cap": 0.040, "etf": ["모멘텀"]},
        {"id": "C1_JAN", "start": "1927-07", "family": "C", "rule": "jan", "files": ["Portfolios_Formed_on_ME_Daily", "Portfolios_Formed_on_ME"], "col": "Lo 30",
         "weight": "value", "cap": 0.040, "etf": ["러셀2000", "중소형"]},
    ]
    for c in cs:
        c["name"] = c["id"]
        c["hash"] = hashlib.sha256(json.dumps({k: v for k, v in c.items() if k not in ("name", "hash")}, sort_keys=True).encode()).hexdigest()[:12]
    return cs


def cells_hash(cs: list[dict]) -> str:
    return hashlib.sha256(json.dumps([{k: v for k, v in c.items() if k != "hash"} for c in cs], sort_keys=True).encode()).hexdigest()[:16]


# ---------------------------------------------------------------- 자료

def _series(df: pd.DataFrame | None) -> pd.Series | None:
    if df is None or not len(df):
        return None
    s = df.set_index("date")["value"].astype(float).sort_index()
    return s


def monthly(s: pd.Series | None, how: str = "mean") -> pd.Series | None:
    """일·달 시리즈 → 달(Period). 달 시리즈는 그대로, 일 시리즈는 달마다 how(mean·last)."""
    if s is None:
        return None
    g = s.groupby(pd.DatetimeIndex(s.index).to_period("M"))
    return g.mean() if how == "mean" else g.last()


def fx_from_bundle(raw: dict, end: pd.Period | None = DISC_LAST) -> pd.DataFrame:
    """자국 통화의 달러 대비 상승률(달 × iso) = (1 + 달러 수익) ÷ (1 + 현지 통화 수익) − 1."""
    from .round13_diag import local_monthly
    usd = R13.country_monthly(raw["ctry"], end=end)
    loc = local_monthly(raw["ctry"], end=end)
    cols = [c for c in CCY if c in usd.columns and c in loc.columns]
    return ((1 + usd[cols]) / (1 + loc[cols]) - 1).reindex(columns=list(CCY))


@dataclass
class FData:
    us: pd.Series                 # 미국 시장 달러 총수익(달)
    fx: pd.DataFrame              # 자국 통화 변화(달 × iso, + = 강세)
    eq: pd.DataFrame              # 자국 주식 달러 수익(ML 특성)
    rate: pd.DataFrame            # 3개월 금리(소수, 연) — 달 × (iso + USA), 기준 달 그대로(늦춤은 신호에서)
    cpi: pd.DataFrame             # CPI — 달 × (iso + USA), 기준 달 그대로
    vintage: dict = field(default_factory=dict)

    def check(self) -> None:
        R13._check_cut(self.us, self.fx, self.eq, self.rate, self.cpi)

    def copy(self) -> "FData":
        return FData(self.us.copy(), self.fx.copy(), self.eq.copy(), self.rate.copy(), self.cpi.copy(), dict(self.vintage))


def build_f(raw: dict, isos: list[str] | None = None) -> FData:
    months = pd.period_range(DISC_FIRST, DISC_LAST, freq="M")
    isos = isos or list(CCY)
    us = R13.us_monthly(raw[KF_M]).reindex(months)
    fx = fx_from_bundle(raw).reindex(index=months, columns=isos)
    eq = R13.country_monthly(raw["ctry"]).reindex(index=months, columns=isos)
    rate, cpi = {}, {}
    for iso in isos + ["USA"]:
        cc = "US" if iso == "USA" else CCY[iso]
        r = monthly(_series(raw.get(f"IR3TIB01{cc}M156N")))
        if iso == "USA" and r is None:
            r = monthly(_series(raw.get("fred_TB3MS")))
        p = monthly(_series(raw.get(f"CPI_{cc}")))
        rate[iso] = (r / 100.0).reindex(months) if r is not None else pd.Series(np.nan, index=months)
        cpi[iso] = p.reindex(months) if p is not None else pd.Series(np.nan, index=months)
    d = FData(us, fx, eq, pd.DataFrame(rate), pd.DataFrame(cpi))
    d.check()
    return d


def legs(d: FData) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(헤지 판, 환노출 판) 자국 통화 달 수익. 헤지 판의 금리차는 전달 월평균(그 달 초에 맺는 선도 = 전달 말에 아는 금리)."""
    isos = list(d.fx.columns)
    unh = pd.DataFrame({c: (1 + d.us) / (1 + d.fx[c]) - 1 for c in isos})
    diff = d.rate[isos].sub(d.rate["USA"], axis=0).shift(1)
    hed = diff.div(12).add(d.us, axis=0)
    return hed, unh


# ---------------------------------------------------------------- 신호(t 달 말까지 아는 값만)

def carry(d: FData) -> pd.DataFrame:
    """t 달 말 판단에 쓰는 금리차 = t−1 달 월평균(자국 − 미국)."""
    isos = list(d.fx.columns)
    return d.rate[isos].sub(d.rate["USA"], axis=0).shift(1)


def ppp_z(d: FData, min_obs: int = PPP_MIN) -> pd.DataFrame:
    """실질환율 q = log(자국 통화당 달러 × 미국 CPI(t−2) ÷ 자국 CPI(t−2)) → 그 달까지의 확장 z(최소 min_obs). 기준은 임의(z는 상관없음)."""
    isos = list(d.fx.columns)
    logS = (-np.log1p(d.fx)).cumsum()                                 # 늦게 시작하는 통화는 그 전이 빈 값(누적은 시작부터)
    logS = logS.where(d.fx.notna())
    q = logS.add(np.log(d.cpi["USA"]).shift(2), axis=0) - np.log(d.cpi[isos]).shift(2)
    out = {}
    for c in isos:
        x = q[c]
        m = x.expanding(min_periods=min_obs).mean()
        s = x.expanding(min_periods=min_obs).std()
        out[c] = (x - m) / s
    return pd.DataFrame(out)


def us_trend(d: FData, n: int = TREND_N) -> pd.Series:
    lvl = (1 + d.us).cumprod()
    ma = lvl.rolling(n, min_periods=n).mean()
    return (lvl > ma).astype(float).where(ma.notna())


def f_target(d: FData, cell: dict, preds: dict | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """칸 → (목표 h 표, 준비 여부 표). 빈 값 = 아직 모름."""
    isos = list(d.fx.columns)
    rates = d.rate[isos].notna() & d.rate["USA"].notna().to_numpy()[:, None]      # t 달 말에 맺는 헤지(t+1 달)는 t 달 금리가 있어야 한다(판정 #318 ①)
    base = d.fx.notna() & d.us.notna().to_numpy()[:, None] & rates
    r = cell["rule"]
    if r == "fixed":
        return pd.DataFrame(cell["h"], index=d.fx.index, columns=isos).where(base), base
    if r == "carry":
        c = carry(d)
        lo, mid, hi = cell["h"]
        t = pd.DataFrame(np.where(c > cell["band"], hi, np.where(c < -cell["band"], lo, mid)), index=c.index, columns=isos)
        ok = base & c.notna()
        return t.where(ok), ok
    if r == "ppp":
        z = ppp_z(d, cell["min"])
        lo, mid, hi = cell["h"]
        t = pd.DataFrame(np.where(z > cell["band"], hi, np.where(z < -cell["band"], lo, mid)), index=z.index, columns=isos)
        ok = base & z.notna()
        return t.where(ok), ok
    if r == "cv":
        c, z = carry(d), ppp_z(d, PPP_MIN)
        s = np.where(c > CARRY_BAND, 1, np.where(c < -CARRY_BAND, -1, 0)) + np.where(z > Z_BAND, 1, np.where(z < -Z_BAND, -1, 0))
        lo, mid, hi = cell["h"]
        t = pd.DataFrame(np.where(s >= 1, hi, np.where(s <= -1, lo, mid)), index=c.index, columns=isos)
        ok = base & c.notna() & z.notna()
        return t.where(ok), ok
    if r == "trend":
        tr = us_trend(d, cell["n"])
        lo, hi = cell["h"]
        t = pd.DataFrame({c: np.where(tr == 1.0, hi, lo) for c in isos}, index=tr.index)
        ok = base & tr.notna().to_numpy()[:, None]
        return t.where(ok), ok
    if r == "ml":
        p = preds[cell["model"]]
        t = pd.DataFrame(np.where(p > cell["band"], 0.8, np.where(p < -cell["band"], 0.2, 0.5)), index=p.index, columns=p.columns)
        ok = base & p.notna()
        return t.where(ok), ok
    raise ValueError(r)


def f_plan(d: FData, cell: dict, preds: dict | None = None) -> tuple[pd.DataFrame, pd.Series]:
    """(맞춤 표, 통화마다 첫 결정 달). 고정 칸은 첫 달과 해마다 12월 말, 나머지는 '상태가 바뀔 때만'."""
    tgt, ok = f_target(d, cell, preds)
    t0s = R13._first(ok)
    if cell["rule"] == "fixed":
        if not len(t0s):
            return tgt.iloc[:0], t0s
        return R13.mix_plan(t0s).reindex(index=tgt.index).reindex(columns=tgt.columns).mul(cell["h"] / 0.5), t0s
    return R13._apply_band(tgt, None), t0s


# ---------------------------------------------------------------- F 장부(달)

def cost_path(months: pd.PeriodIndex, mult: float = 1.0) -> np.ndarray:
    return np.where(months < COST_SWITCH, COST_OLD, COST_NEW) * mult


def book_f(hed: pd.DataFrame, unh: pd.DataFrame, plan: pd.DataFrame, t0s: pd.Series, *, mult: float = 1.0, fees: bool = True,
           drop_before: pd.Period | None = None) -> tuple[pd.DataFrame, pd.DataFrame, np.ndarray]:
    """통화마다 자기 t0 달 말에 U(환노출 100%)로 연다. 반환: (칸 평가액, 같은 통화 U 평가액(비용·보수 0), 맞춘 횟수).
    drop_before: 그 달 전은 열지 않는다(자본 통제·1990 전 뺀 판)."""
    cols = [c for c in hed.columns if c in t0s.index]
    if drop_before is not None:                                        # 그 달에 그때까지의 목표 비중으로 연다(상태가 그 전에 정해졌어도)
        pos = plan.reindex(columns=cols).ffill()
        plan = plan.copy()
        if drop_before in pos.index:
            plan.loc[drop_before, cols] = plan.loc[drop_before, cols].fillna(pos.loc[drop_before])
        t0s = t0s.map(lambda t: max(t, drop_before))
    g0 = min(t0s[c] for c in cols)
    months = hed.loc[g0:].index
    H = hed.loc[g0:, cols].to_numpy(float)
    U = unh.loc[g0:, cols].to_numpy(float)
    Pn = plan.reindex(index=months, columns=cols).to_numpy(float)
    c = cost_path(months, mult)
    first = np.array([months.get_loc(t0s[x]) for x in cols])
    M, K = H.shape
    vH, vU = np.zeros(K), np.ones(K)
    nav = np.full((M, K), np.nan)
    ref = np.full((M, K), np.nan)
    ntr = np.zeros(K)
    fh, fu = (1 - FEE_H / 12, 1 - FEE_U / 12) if fees else (1.0, 1.0)
    for i in range(M):
        nav[i, first == i] = 1.0
        ref[i, first == i] = 1.0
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
            V2 = V - c[i] * tr
            vH = np.where(did, tg0 * V2, vH)
            vU = np.where(did, (1 - tg0) * V2, vU)
            ntr += did
        if np.isnan(H[i + 1][alive]).any() or np.isnan(U[i + 1][alive]).any():   # 열린 통화의 수익이 비면 조용히 빠지지 않게 멈춘다(판정 #318 ①)
            bad = [cols[k] for k in np.flatnonzero(alive & (np.isnan(H[i + 1]) | np.isnan(U[i + 1])))]
            raise ValueError(f"{months[i + 1]} 열린 통화의 수익이 비었다: {bad}")
        with np.errstate(invalid="ignore"):
            vH = np.where(alive, vH * (1 + H[i + 1]) * fh, vH)
            vU = np.where(alive, vU * (1 + U[i + 1]) * fu, vU)
            ref[i + 1, alive] = ref[i, alive] * (1 + U[i + 1, alive])
        nav[i + 1, alive] = (vH + vU)[alive]
    return pd.DataFrame(nav, index=months, columns=cols), pd.DataFrame(ref, index=months, columns=cols), ntr


def pooled(navs: pd.DataFrame) -> pd.Series:
    return R13.pooled(navs)


def eval_f(d: FData, plan: pd.DataFrame, t0s: pd.Series, **kw) -> dict:
    hed, unh = legs(d)
    navs, refs, ntr = book_f(hed, unh, plan, t0s, **kw)
    years = np.maximum(navs.notna().sum().to_numpy() - 1, 1) / 12
    return {"navs": navs, "refs": refs, "trades": ntr, "years": years, "pooled": pooled(navs), "u": pooled(refs)}


def own_half(nav: pd.Series) -> pd.Timestamp:
    """판정 #311 ④: 칸마다 자기 첫 달부터 반으로 나눈 날."""
    a, b = nav.index[0], nav.index[-1]
    return a + (b - a) / 2


def score_f(d: FData, plan: pd.DataFrame, t0s: pd.Series) -> tuple[dict, dict]:
    ev = eval_f(d, plan, t0s)
    r = R13.score(ev["pooled"], ev["u"], own_half(ev["pooled"]))
    per = {}
    for c in ev["navs"].columns:
        nav = pd.Series(ev["navs"][c].to_numpy(), index=R13.ts(ev["navs"].index))
        ref = pd.Series(ev["refs"][c].to_numpy(), index=R13.ts(ev["refs"].index))
        wr, wb = R13.windows_pair(nav, ref.ffill().bfill())
        if len(wr):
            per[c] = {"win": W.win_rate(wr, wb), "chain_diff": W.chain_mean(wr) - W.chain_mean(wb), "start": str(t0s[c])}
    r.update({"ccy_open": int(len(ev["navs"].columns)), "ccy_scored": len(per),
              "ccy_win_median": float(np.median([p["win"] for p in per.values()])) if per else float("nan"),
              "switches_per_ccy_year": float(np.mean(ev["trades"] / ev["years"])), "_ccy": per})
    return r, ev


# ---------------------------------------------------------------- E·C(미국 일 자료, 11차 장부)

def leg_series(raw: dict, cell: dict, end: pd.Timestamp = DISC_END) -> tuple[pd.Series, str]:
    """칸의 다리(일이 있으면 일, 없으면 달). 반환: (수익, 'D'|'M')."""
    from quant.ingest.french import wide
    for f in cell["files"]:
        long = raw.get(f)
        if long is None or not len(long):
            continue
        freq = "D" if f.endswith(("_Daily", "_daily")) else "M"
        secs = list(dict.fromkeys(long.loc[long["freq"] == freq, "section"]))
        want = [s for s in secs if ("equal" in s.lower()) == (cell["weight"] == "equal") and "return" in s.lower()]
        if cell["weight"] == "value":
            want = [s for s in want if "value" in s.lower()] or want
        if not want:
            continue
        w = wide(long, want[0], freq)
        w.columns = [str(c).strip() for c in w.columns]
        if cell["col"] not in w.columns:
            continue
        s = w[cell["col"]].dropna()
        if freq == "M":
            s.index = pd.DatetimeIndex(s.index).to_period("M")
            return s.loc[pd.Period(cell["start"], "M"):end.to_period("M")], "M"
        return s.loc[pd.Timestamp(cell["start"] + "-01"):end], "D"
    raise KeyError(f"{cell['id']}: 다리 자료 없음({cell['files']})")


def us_frames(raw: dict, end: pd.Timestamp = DISC_END) -> dict:
    from quant.ingest.french import wide
    f = wide(raw[KF_D], None, "D")
    f.columns = [str(c).strip() for c in f.columns]
    f = f.loc[:end]
    fm = wide(raw[KF_M], None, "M")
    fm.columns = [str(c).strip() for c in fm.columns]
    mk = fm["Mkt-RF"] + fm["RF"]
    mk.index = pd.DatetimeIndex(mk.index).to_period("M")
    out = {"mkt_d": f["Mkt-RF"] + f["RF"], "rf_d": f["RF"], "mkt_m": mk.loc[:end.to_period("M")], "last": end.to_period("M")}
    R13._check_cut(out["mkt_d"], out["mkt_m"], last=out["last"])
    return out


def e_cost(days: pd.DatetimeIndex, mult: float = 1.0) -> pd.Series:
    return pd.Series(np.where(days < E_FIXED_END, E_COST_OLD, E_COST_NEW) * mult, index=days)


def e_book(us: dict, leg: pd.Series, freq: str, cell: dict, *, mult: float = 1.0, end: pd.Timestamp | None = None) -> tuple[pd.Series, pd.Series]:
    """고정 보유: 다리 자료 첫 달 전 달 말에 결정 → 사서 끝까지. 보수 연 0.50% + 안쪽 교체 비용(연). 기준 = 미국 시장(비용·보수 0)."""
    fee = E_FEE + cell.get("inner", 0.0) * mult
    if freq == "D":
        mk = us["mkt_d"] if end is None else us["mkt_d"].loc[:end]
        days = mk.index
        first = leg.index[0]
        dec_day = days[days < first][-1]
        A = pd.DataFrame({"LEG": leg.reindex(days)}).loc[dec_day:]
        rf = us["rf_d"].reindex(A.index)
        start = A.index[1]
        nav, _ = R11.book(A, rf, {dec_day: {"LEG": 1.0}}, start, e_cost(A.index, mult), 0.0, extra_fee={"LEG": fee})
        b = (1 + mk.loc[start:]).cumprod()
        b = b / (1 + mk.loc[start])
        return nav, b
    last = us["last"] if end is None else end.to_period("M")
    t0 = leg.index[0] - 1
    months = pd.period_range(t0, last, freq="M")
    c = (E_COST_OLD if t0.to_timestamp() < E_FIXED_END else E_COST_NEW) * mult
    g = (1 + leg.reindex(months).to_numpy(float)) * (1 - fee / 12)
    g[0] = 1.0
    g[1] *= 1 - c
    nav = pd.Series(np.cumprod(g), index=R13.ts(months))
    b = 1 + us["mkt_m"].reindex(months).to_numpy(float)
    b[0] = 1.0
    return nav, pd.Series(np.cumprod(b), index=R13.ts(months))


def c1_book(us: dict, small: pd.Series, *, mult: float = 1.0, end: pd.Timestamp | None = None) -> tuple[pd.Series, pd.Series, dict]:
    """1월만 작은 종목: 12월 마지막 거래일 신호 → 다음 거래일 작은 종목, 1월 마지막 거래일 신호 → 다음 거래일 시장.
    비용: 갈아타기 편도 1975-05 전 0.50%·뒤 0.10%(양쪽), 1975-05 전엔 작은 종목 쪽 편도 0.50% 더함 → 한 번 갈아탈 때 1.5%·0.2%.
    작은 종목 보수 연 0.50%(든 날만). 시장 다리 보수 0. 기준 = 미국 시장."""
    mk = us["mkt_d"] if end is None else us["mkt_d"].loc[:end]
    first = small.index[0]
    days = mk.index[mk.index >= first - pd.Timedelta(days=40)]
    R = pd.DataFrame({"MKT": mk.reindex(days), "SMALL": small.reindex(days)})
    last_day = pd.Series(days, index=days).groupby(days.to_period("M")).max()
    dec = {days[days < first][-1]: {"MKT": 1.0}}                     # 첫 달 전 마지막 거래일: 시장으로 시작
    for p, dday in last_day.items():
        if dday < first:
            continue
        if p.month == 12:
            dec[dday] = {"SMALL": 1.0}
        elif p.month == 1:
            dec[dday] = {"MKT": 1.0}
    start = days[days.searchsorted(min(dec)) + 1]
    cost = pd.Series(np.where(days < E_FIXED_END, (2 * E_COST_OLD + C1_SMALL_EXTRA) / 2, E_COST_NEW) * mult, index=days)
    nav, info = R11.book(R, us["rf_d"].reindex(days), dec, start, cost, 0.0, extra_fee={"SMALL": E_FEE})
    b = (1 + mk.loc[start:]).cumprod()
    b = b / (1 + mk.loc[start])
    return nav, b, info


def score_e(us: dict, raw: dict, cell: dict) -> tuple[dict, pd.Series, pd.Series]:
    if cell["rule"] == "jan":
        small, _ = leg_series(raw, cell)
        nav, ref, info = c1_book(us, small)
        r = R13.score(nav, ref, own_half(nav))
        r["switches_per_ccy_year"] = float(info["switches_per_year"])
        return r, nav, ref
    leg, freq = leg_series(raw, cell)
    nav, ref = e_book(us, leg, freq, cell)
    r = R13.score(nav, ref, own_half(nav))
    r["switches_per_ccy_year"] = 0.0
    r["freq"] = freq
    return r, nav, ref


# ---------------------------------------------------------------- 패널 ML(F4~F6, 조건부)

ML_FEATS = ["carry", "z", "fx1", "fx3", "fx12", "fxvol", "trend", "eq121"]


def ml_panel(d: FData) -> tuple[np.ndarray, np.ndarray, pd.PeriodIndex, list[str]]:
    """특성: 금리차, 실질환율 z, 환율 1·3·12달 변화, 환율 12달 변동성, 미국 10달 추세, 자국 − 미국 주식 12-1달. 라벨 = 다음 달 (헤지 − 환노출)."""
    isos = list(d.fx.columns)
    lg = np.log1p(d.fx)
    F = {"carry": carry(d), "z": ppp_z(d, PPP_MIN), "fx1": d.fx, "fx3": np.expm1(lg.rolling(3, min_periods=3).sum()),
         "fx12": np.expm1(lg.rolling(12, min_periods=12).sum()), "fxvol": d.fx.rolling(12, min_periods=12).std(),
         "trend": pd.DataFrame({c: us_trend(d) for c in isos}),
         "eq121": R13.cum(d.eq, "12-1").sub(R13.cum(d.us, "12-1"), axis=0)}
    X = np.stack([F[k].reindex(columns=isos).to_numpy(float).ravel() for k in ML_FEATS], axis=1)
    hed, unh = legs(d)
    y = (hed - unh).shift(-1).to_numpy(float).ravel()
    return X, y, d.fx.index, isos


def ml_predict(d: FData, model: str, until: pd.Period | None = None) -> pd.DataFrame:
    """Y년 모델: 라벨 끝 ≤ (Y−1)년 10월(t ≤ (Y−1)년 9월), 해마다 다시 맞춤. 학습 창 안에서 중앙값 채우기·표준화."""
    from sklearn.ensemble import HistGradientBoostingRegressor
    from sklearn.linear_model import Ridge
    from sklearn.neural_network import MLPRegressor
    by = {c["id"]: c for c in cells()}
    X, y, months, isos = ml_panel(d)
    K = len(isos)
    t_row = np.repeat(np.arange(len(months)), K)
    ok_row = ~np.isnan(X[:, ML_FEATS.index("fx1")]) & ~np.isnan(X[:, ML_FEATS.index("carry")])
    out = np.full(len(months) * K, np.nan)
    for Y in range(ML_FIRST.year, DISC_LAST.year + 1):
        if until is not None and Y > until.year:
            break
        cut_p = pd.Period(f"{Y - 1}-10", "M") - 1
        cut = months.get_loc(cut_p) if cut_p in months else -1
        tr = ok_row & (t_row <= cut) & ~np.isnan(y)
        te = ok_row & (np.asarray(months.year)[t_row] == Y)
        if tr.sum() < 50 or te.sum() == 0:
            continue
        Xtr, Xte = R13._impute(X[tr], X[te])
        mu, sd = Xtr.mean(axis=0), Xtr.std(axis=0)
        sd = np.where(sd > 0, sd, 1.0)
        Ztr, Zte = (Xtr - mu) / sd, (Xte - mu) / sd
        if model == "ridge":
            out[te] = Ridge(alpha=by["F4_RIDGE"]["alpha"]).fit(Ztr, y[tr]).predict(Zte)
        elif model == "hgb":
            c = by["F5_HGB"]
            out[te] = np.mean([HistGradientBoostingRegressor(max_depth=c["depth"], learning_rate=c["lr"], max_iter=c["iters"], min_samples_leaf=c["leaf"],
                                                             early_stopping=False, random_state=SEED + s).fit(Xtr, y[tr]).predict(Xte)
                               for s in range(c["seeds"])], axis=0)
        else:
            c = by["F6_MLP"]
            out[te] = np.mean([MLPRegressor(hidden_layer_sizes=(c["hidden"],), alpha=c["alpha"], max_iter=c["iters"], early_stopping=False,
                                            random_state=SEED + s).fit(Ztr, y[tr]).predict(Zte) for s in range(c["seeds"])], axis=0)
    p = pd.DataFrame(out.reshape(len(months), K), index=months, columns=isos)
    p.loc[p.index < ML_FIRST] = np.nan
    return p


# ---------------------------------------------------------------- 수익 보기 전 점검(S0·S1·S2, 시도 0)

def s0(te: float, years: float, turnover: float, cap: float) -> dict:
    """설계 S0: μ* = max(0.25, 우연 최고 샤프(N=680, 칸의 년수)) × TE + 회전 비용. μ* > c면 수익 안 보고 뺀다."""
    bar = MT.expected_max_sr(S0_N, years)
    mu = max(0.25, bar) * te + turnover
    return {"te": te, "years": years, "bar": bar, "mu_star": mu, "cap": cap, "ok": bool(mu <= cap)}


def te_of(nav: pd.Series, ref: pd.Series) -> float:
    """초과수익의 표준편차만(연, 달 × √12) — 평균은 보지 않는다."""
    ex = R13.monthly_ex(nav, ref)
    return float(ex.std() * math.sqrt(12)) if len(ex) > 2 else float("nan")


def f_turnover(plan: pd.DataFrame, t0s: pd.Series) -> float:
    """통화마다 연 회전 비용(바뀐 비중 2|Δh| × 그 달 편도 비용)의 평균. U(h 0)에서 시작."""
    out = []
    for c in t0s.index:
        p = plan[c].loc[t0s[c]:].dropna()
        if not len(p):
            continue
        h = np.r_[0.0, p.to_numpy(float)]
        cost = np.where(p.index < COST_SWITCH, COST_OLD, COST_NEW)
        yrs = max((DISC_LAST.ordinal - t0s[c].ordinal) / 12, 1 / 12)
        out.append(float(np.sum(2 * np.abs(np.diff(h)) * cost)) / yrs)
    return float(np.mean(out)) if out else 0.0


def c1_turnover(a: pd.Timestamp, b: pd.Timestamp) -> float:
    """C1 연 회전 비용: 해마다 두 번 갈아탐 × (1975-05 전 1.5%·뒤 0.2%), 기간 평균."""
    pre = max(min(b, E_FIXED_END) - a, pd.Timedelta(0)).days / 365.25
    post = max(b - max(a, E_FIXED_END), pd.Timedelta(0)).days / 365.25
    tot = pre + post
    return (pre * 2 * (2 * E_COST_OLD + C1_SMALL_EXTRA) + post * 2 * 2 * E_COST_NEW) / tot if tot > 0 else 0.0


def feasible(raw: dict) -> dict:
    """S2: 두 날짜 목록에 모두 있는 환노출(이름에 (H) 없음) 대응 ETF. F는 S&P500(H)와 환노출 S&P500이 둘 다 있어야 한다."""
    now, ago = raw.get("names_now"), raw.get("names_ago")
    if now is None or ago is None:
        return {c["id"]: {"ok": False, "why": "KRX 이름 목록 없음"} for c in cells()}

    def codes(df, words, hedged: bool | None):
        m = df["name"].fillna("").str.replace(" ", "").str.upper()
        sel = np.logical_or.reduce([m.str.contains(w.replace(" ", "").upper(), regex=False) for w in words])
        if hedged is not None:
            sel &= df["hedged"].astype(bool) == hedged
        return set(df.loc[sel, "code"])
    out = {}
    h = codes(now, ["S&P500"], True) & codes(ago, ["S&P500"], True)
    u = codes(now, ["S&P500"], False) & codes(ago, ["S&P500"], False)
    for c in cells():
        if c["family"] == "F":
            out[c["id"]] = {"ok": bool(h and u), "hedged": len(h), "unhedged": len(u)}
        else:
            both = codes(now, c["etf"], False) & codes(ago, c["etf"], False)
            out[c["id"]] = {"ok": bool(both), "n": len(both)}
    return out


def prechecks(d: FData, raw: dict, us: dict, cs: list[dict]) -> tuple[dict, dict]:
    """칸마다 S0(TE만)·S1(구조)·S2(실행 가능). 조건부 ML은 여기서 재지 않는다(앞 단계가 관문을 넘을 때만)."""
    fe = feasible(raw)
    pre, plans = {}, {}
    for c in cs:
        n = c["name"]
        if c["rule"] == "ml":
            pre[n] = {"conditional": True, "measure": False, "s2": "○" if fe[n]["ok"] else "×", "why": "조건부(앞 단계가 관문을 넘을 때만)"}
            continue
        try:
            if c["family"] == "F":
                plan, t0s = f_plan(d, c)
                plans[n] = (plan, t0s)
                ev = eval_f(d, plan, t0s)
                te = te_of(ev["pooled"], ev["u"])
                yrs = (ev["pooled"].index[-1] - ev["pooled"].index[0]).days / 365.25
                g = s0(te, yrs, f_turnover(plan, t0s), F_IR_CAP * te)
                st = R13.structure(plan, t0s)
                s1 = bool(st["pooled"] >= R13.STRUCT_BAR and st["median"] >= R13.STRUCT_BAR)
                first = f"{min(t0s)}~{max(t0s)}({len(t0s)}통화)"
            else:
                if c["rule"] == "jan":
                    small, _ = leg_series(raw, c)
                    nav, ref, _ = c1_book(us, small)
                else:
                    leg, freq = leg_series(raw, c)
                    nav, ref = e_book(us, leg, freq, c)
                te = te_of(nav, ref)
                yrs = (nav.index[-1] - nav.index[0]).days / 365.25
                turn = c.get("inner", 0.0) if c["rule"] == "hold" else c1_turnover(nav.index[0], nav.index[-1])
                g = s0(te, yrs, turn, c["cap"])
                st, s1 = {"pooled": 1.0, "median": 1.0}, True                   # E: 늘 다르게, C1: 1년 구간마다 1월이 하나(설계)
                first = str(nav.index[0].date())
        except Exception as e:  # noqa: BLE001
            pre[n] = {"measure": False, "why": f"{type(e).__name__}: {str(e)[:100]}", "s2": "—"}
            continue
        ok2 = fe[n]["ok"]
        pre[n] = {"first": first, "s0": g, "structure": st, "s1": s1, "s2": "○" if ok2 else "×", "measure": bool(g["ok"] and s1 and ok2)}
    return pre, plans


# ---------------------------------------------------------------- 관문

def econ_ok(r: dict, fam: str) -> bool:
    ok = r["win"] >= WIN_BAR and r["chain_diff"] > 0 and r["chain_diff_no_block"] > 0 and r["half1"] > 0 and r["half2"] > 0 and r["cost_x2"] > 0
    if fam == "F":
        ok = ok and r["ccy_win_median"] >= WIN_BAR
    return bool(ok)


def gate_cells(rows: dict, cs: list[dict], n_trials: int) -> dict:
    by = {c["name"]: c for c in cs}
    good = [n for n in rows if "error" not in rows[n]]
    ex = {n: rows[n]["_ex_monthly"] for n in good}
    dsr = R13.dsr_monthly(ex, n_trials) if ex else {}
    rw = {}
    for fam in FAMILY:
        names = [n for n in good if by[n]["family"] == fam]
        if names:
            rw.update(MT.romano_wolf(pd.DataFrame({n: ex[n] for n in names}), reps=2000, block=12.0, seed=SEED, alpha=FWER).to_dict("index"))
    out = {}
    for n, r in rows.items():
        if "error" in r:
            out[n] = {"pass": False, "why": r["error"]}
            continue
        g5 = bool(rw.get(n, {}).get("reject", False)) and bool((dsr.get(n) or 0) >= DSR_BAR)
        out[n] = {"rw": bool(rw.get(n, {}).get("reject", False)), "rw_p": rw.get(n, {}).get("p_adj"), "dsr": dsr.get(n), "econ": econ_ok(r, by[n]["family"]),
                  "g5": g5}
    for n, g in out.items():
        if "econ" not in g:
            continue
        c = by[n]
        if c["family"] == "F" and c["id"] != "F0_H50":
            vs = rows[n].get("vs_f0")
            prev = [rows[n].get("vs_prev", {}).get(p) for p in c.get("after", [])] if c["rule"] == "ml" else []
            prev = [x for x in prev if x is not None]
            g["g6"] = bool(vs is not None and vs > 0 and (c["rule"] != "ml" or (prev and min(prev) > 0)))
        else:
            g["g6"] = True
        g["capital"] = rows[n].get("pre1990_cut_chain_diff")
        g["pass"] = bool(g["econ"] and g["g5"] and g["g6"] and (c["family"] != "F" or (g["capital"] is not None and g["capital"] > 0)))
    return {"cells": out, "n_trials": n_trials,
            "bars": {f"{y}년": round(MT.expected_max_sr(n_trials, y), 2) for y in (25, 36, 73)}}


def promote_list(gate: dict, rows: dict, cs: list[dict]) -> list[str]:
    by = {c["name"]: c for c in cs}
    ok = [n for n, g in gate["cells"].items() if g.get("pass")]
    ok.sort(key=lambda n: -(gate["cells"][n].get("dsr") or 0))
    out, per = [], {}
    for n in ok:
        f = by[n]["family"]
        if len(out) < MAX_PROMOTE and per.get(f, 0) < MAX_PER_FAMILY:
            out.append(n)
            per[f] = per.get(f, 0) + 1
    return out


# ---------------------------------------------------------------- 자료 관문(잠그기 전, 규칙 수익 없음)

def q1(raw: dict) -> dict:
    """나라마다 금리·CPI·환율(켄 프렌치)이 ≤ 1985-01부터 1999-12까지 빈 달 없이. 아니면 그 나라를 뺀다(설계)."""
    months = pd.period_range(DISC_FIRST, DISC_LAST, freq="M")
    try:
        fx = fx_from_bundle(raw).reindex(months)
    except ValueError as e:
        return {"pass": False, "why": str(e), "keep": []}
    keep, why = [], {}
    us_r = monthly(_series(raw.get(US_RATE))) if raw.get(US_RATE) is not None else monthly(_series(raw.get("fred_TB3MS")))
    us_p = monthly(_series(raw.get("CPI_US")))
    for iso, cc in CCY.items():
        parts = {"금리": monthly(_series(raw.get(f"IR3TIB01{cc}M156N"))), "CPI": monthly(_series(raw.get(f"CPI_{cc}"))), "환율": fx.get(iso)}
        bad = []
        for k, s in parts.items():
            if s is None:
                bad.append(f"{k} 없음")
                continue
            s = s.reindex(months)
            f = s.first_valid_index()
            if f is None or f > Q1_LATEST:
                bad.append(f"{k} {f}부터")
            elif s.loc[f:].isna().any():
                bad.append(f"{k} 빈 달 {int(s.loc[f:].isna().sum())}")
        if bad:
            why[iso] = bad
        else:
            keep.append(iso)
    us_ok = us_r is not None and us_p is not None and us_r.reindex(months).loc[:DISC_LAST].first_valid_index() is not None
    return {"pass": bool(len(keep) >= 5 and us_ok), "keep": keep, "뺀 나라": why, "미국 금리·CPI": bool(us_ok)}


def q2(raw: dict, keep: list[str]) -> dict:
    """켄 프렌치로 만든 환율 달 변화 vs FRED DEX 달말 값의 달 변화: 상관 ≥ 0.99(1975~1999). 미달 통화는 F에서 뺀다. DEX가 없는 통화는 맞춰 볼 수 없음."""
    months = pd.period_range(DISC_FIRST, DISC_LAST, freq="M")
    fx = fx_from_bundle(raw).reindex(months)
    corr, drop, none = {}, [], []
    for iso in keep:
        s, inv = DEX.get(iso, (None, False))
        dx = monthly(_series(raw.get(s)), "last") if s else None
        if dx is None:
            none.append(iso)
            continue
        dx = dx.reindex(pd.period_range(DISC_FIRST - 1, DISC_LAST, freq="M"))
        ch = (dx / dx.shift(1) - 1) if inv else (dx.shift(1) / dx - 1)
        j = pd.concat([fx[iso], ch.reindex(months)], axis=1, keys=["k", "f"]).dropna()
        if len(j) < 24:
            none.append(iso)
            continue
        corr[iso] = float(j["k"].corr(j["f"]))
        if corr[iso] < Q2_BAR:
            drop.append(iso)
    return {"pass": bool(len([k for k in keep if k not in drop]) >= 5), "상관": corr, "뺀 통화": drop, "맞춰 볼 DEX 없음": none,
            "keep": [k for k in keep if k not in drop]}


def data_gates(raw: dict, man: dict) -> dict:
    g = {}
    need = ["ctry", KF_M, KF_D] + sorted({f for c in cells() if "files" in c for f in c["files"][:1]})
    miss = [k for k in need if raw.get(k) is None or not len(raw[k])]
    g["Q0 자료 있음"] = {"pass": not [m for m in miss if m in ("ctry", KF_M, KF_D)], "없음": miss}
    if not g["Q0 자료 있음"]["pass"]:
        g["pass"] = False
        return g
    g["Q1 나라 금리·CPI·환율"] = q1(raw)
    g["Q2 환율 맞춤"] = q2(raw, g["Q1 나라 금리·CPI·환율"].get("keep", []))
    keep = g["Q2 환율 맞춤"]["keep"]
    d = None
    try:
        d = build_f(raw, keep or list(CCY))
        us = us_frames(raw)
        g["Q4 2000년 뒤 0줄"] = {"pass": True, "F 끝": str(d.fx.index.max()), "미국 끝": str(us["mkt_d"].index.max().date())}
    except DiscoveryCut as e:
        g["Q4 2000년 뒤 0줄"] = {"pass": False, "why": str(e)}
    g["Q5 누수 검사"] = leak_test(d) if d is not None and keep else {"pass": False, "why": "못 잼"}
    fe = feasible(raw)
    g["Q6 실행 가능 목록"] = {"pass": raw.get("names_now") is not None and raw.get("names_ago") is not None, "칸": fe}
    g["pass"] = all(v["pass"] for v in g.values() if isinstance(v, dict))
    return g


# ---------------------------------------------------------------- 누수 검사(Q5, 시도 0)

def _perturb(d: FData, rng, after: pd.Period | None = None, unknown_at: pd.Period | None = None) -> FData:
    """after: 그 달 뒤 값을 열마다 다른 수(−3~3, 음수 포함)로. unknown_at: 그 달 말에 아직 안 쓰는 값(그 달 금리, 그 달·전달 CPI)."""
    e = d.copy()
    if after is not None:
        for f in (e.fx, e.eq, e.rate, e.cpi):
            for c in f.columns:
                f.loc[f.index > after, c] *= rng.uniform(-3, 3)
        e.us.loc[e.us.index > after] *= rng.uniform(-3, 3)
    if unknown_at is not None:
        for c in e.rate.columns:
            e.rate.loc[e.rate.index == unknown_at, c] *= rng.uniform(-3, 3)
        for c in e.cpi.columns:
            e.cpi.loc[(e.cpi.index >= unknown_at - 1) & (e.cpi.index <= unknown_at), c] *= rng.uniform(0.5, 1.5)
    return e


def _shift_month(d: FData) -> FData:
    e = d.copy()
    e.us, e.fx, e.eq, e.rate, e.cpi = e.us.shift(-1), e.fx.shift(-1), e.eq.shift(-1), e.rate.shift(-1), e.cpi.shift(-1)
    return e


def _snap(d: FData, cell: dict, T: pd.Period) -> dict:
    preds = {cell["model"]: ml_predict(d, cell["model"], until=T)} if cell["rule"] == "ml" else None
    plan, _ = f_plan(d, cell, preds)
    out = {"plan": plan.loc[:T]}
    if preds:
        out["pred"] = preds[cell["model"]].loc[:T]
    return out


def leak_test(d: FData, fast: int = 6, slow: int = 2, seed: int = 314, ids: tuple | None = None) -> dict:
    """F칸 모두(ML 셋 포함): ① T 뒤를 흔들어도 ② T에 아직 안 쓰는 값(그 달 금리, 최근 2달 CPI)을 흔들어도 T까지 결정·예측이 같아야 한다.
    ③ 자료를 한 달 당기면 달라져야 한다(신호 칸을 모아 힘 < 1). F0(고정)·E·C는 자료와 상관없는 결정이라 힘에서 뺀다."""
    rng = np.random.default_rng(seed)
    out, pn, ps = {}, 0, 0
    for cell in cells():
        cid = cell["id"]
        if (ids is not None and cid not in ids) or cell["family"] != "F":
            continue
        if cell["rule"] == "ml":
            p = ml_predict(d, cell["model"])
            t0 = p.dropna(how="all").index.min()
        else:
            _, t0s = f_plan(d, cell)
            t0 = min(t0s)
        cand = list(pd.period_range(t0 + 36, DISC_LAST - 2, freq="M"))
        Ts = ([cand[int(q * (len(cand) - 1))] for q in np.linspace(0.2, 0.6, slow)] if cell["rule"] == "ml"
              else sorted(rng.choice(np.array(cand, dtype=object), size=min(fast, len(cand)), replace=False)))
        sa = sb = sh = empty = 0
        for T in Ts:
            b = _snap(d, cell, T)
            empty += int(sum(np.isfinite(x.to_numpy(float)).sum() for x in b.values()) == 0)
            sa += R13._same(b, _snap(_perturb(d, rng, after=T), cell, T))
            sb += R13._same(b, _snap(_perturb(d, rng, unknown_at=T), cell, T))
            if cell["rule"] != "fixed":
                hit = R13._same(b, _snap(_shift_month(d), cell, T))
                sh += hit
                pn += 1
                ps += hit
        out[cid] = {"표본": len(Ts), "t 뒤": sa / len(Ts), "모르던 값": sb / len(Ts), "빈 결정": int(empty),
                    **({} if cell["rule"] == "fixed" else {"당긴 판 같음": sh / len(Ts)})}
    power = ps / pn if pn else None
    ok = bool(out) and all(v["t 뒤"] == 1.0 and v["모르던 값"] == 1.0 and v["빈 결정"] == 0 for v in out.values()) and power is not None and power < 1.0
    return {"pass": ok, "줄별": out, "힘(신호 칸 모아서, 당긴 판이 같은 비율)": power}


# ---------------------------------------------------------------- 보고·실행

def plain(v):
    return R11.plain(v)


def table(meta: dict, gates: dict, pre: dict | None = None, rows: dict | None = None, gate: dict | None = None, cs: list[dict] | None = None) -> str:
    md = []
    if meta.get("rerun"):
        md += [f"다시 잼({meta['rerun']['run_no']}번째): {meta['rerun']['reason']} · 누적 시도 {meta.get('n_trials')}", ""]
    md += [f"# 실험실 14차(설계 #{PLAN_ISSUE}) — 늘 미국 주식: 환 노출 켜고 끄기·스타일 고정·1월 중소형 · 발견(통화 1975~1999, 미국 1927~1999)", "",
           f"코드 {meta.get('code_version')} · 누적 시도 {meta.get('n_trials')} · 칸 {meta.get('cells')} · 칸 목록 해시 {meta.get('cells_hash')}", "",
           "## 자료 관문(잠그기 전, 규칙 수익 없음)", ""]
    for k, v in gates.items():
        if isinstance(v, dict):
            md.append(f"- {k} {'통과' if v.get('pass') else '미달'}: {json.dumps({x: y for x, y in plain(v).items() if x != 'pass'}, ensure_ascii=False, default=str)[:1500]}")
    if pre is not None:
        md += ["", "## 수익 보기 전 점검(시도 0) — S0: μ* = max(0.25, 우연 최고 샤프(N 680, 년수)) × TE + 회전 비용 ≤ 문헌 상한 c · S1 구조 · S2 실행 가능", "",
               "| 칸 | 첫 달 | TE(연) | 년수 | 문턱 | μ* | c | S0 | S1 | S2 | 잰다 |", "|---|---|---|---|---|---|---|---|---|---|---|"]
        for n, p in pre.items():
            g = p.get("s0") or {}
            if p.get("conditional"):
                md.append(f"| {n} | — | — | — | — | — | — | — | — | {p.get('s2')} | 조건부 |")
                continue
            if not g:
                md.append(f"| {n} | — | — | — | — | — | — | — | — | {p.get('s2')} | × ({p.get('why', '')}) |")
                continue
            md.append(f"| {n} | {p.get('first')} | {g['te']:.1%} | {g['years']:.0f} | {g['bar']:.2f} | {g['mu_star']:.2%} | {g['cap']:.2%} | "
                      f"{'○' if g['ok'] else '×'} | {'○' if p.get('s1') else '×'} | {p.get('s2')} | {'○' if p['measure'] else '× 뺌'} |")
        md += ["", "F의 c = 0.8 × TE(설계 ② 문단의 환율 전략 IR 상한 — 설계 표에 F의 c가 없어 PM이 정함). 이미 알려진 효과: " + "; ".join(f"{k} {v}" for k, v in KNOWN.items())]
    if rows is None:
        md += ["", "규칙 수익 계산 없음(관문만 또는 관문 미달 — 잠그지 않음)."]
        return "\n".join(md) + "\n"
    gc = gate["cells"]
    md += ["", "## 칸별(DSR 높은 순) — F는 모은 장부 vs 같은 통화 환노출(U), E·C는 다리 vs 미국 시장", "",
           "| 칸 | 이긴 비율(같음) | 사슬 차이 | 블록 뺀 | 앞 절반 | 뒤 절반 | 비용 2배 | 통화 승률 중앙값 | F0 대비 | 1990 전 뺀 | 초과 샤프 | DSR | RW p | 통과 |",
           "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    f0 = rows.get("F0_H50", {}).get("chain")
    order = sorted([n for n in rows if "error" not in rows[n]], key=lambda n: -(gc[n].get("dsr") or 0))
    for n in order:
        r, g = rows[n], gc[n]
        rwp = "—" if g.get("rw_p") is None or g["rw_p"] != g["rw_p"] else format(g["rw_p"], ".2f")
        vs0 = "—" if not n.startswith("F") or n == "F0_H50" or f0 is None else R11.pp(r["chain"] - f0)
        md.append(f"| {n} | {R11.pct(r['win'], 0)}({r['ties']}) | {R11.pp(r['chain_diff'])} | {R11.pp(r['chain_diff_no_block'])} | {R11.pp(r['half1'])} | "
                  f"{R11.pp(r['half2'])} | {R11.pp(r.get('cost_x2'))} | {R11.pct(r.get('ccy_win_median'), 0) if n.startswith('F') else '—'} | {vs0} | "
                  f"{R11.pp(r.get('pre1990_cut_chain_diff')) if n.startswith('F') else '—'} | {r['ex_sharpe_ann']:.2f} | "
                  f"{(float('nan') if g.get('dsr') is None else g['dsr']):.2f} | {rwp} | {'○' if g.get('pass') else '×'} |")
    err = [n for n in rows if "error" in rows[n]]
    if err:
        md += ["", "오류 칸: " + "; ".join(f"{n}: {rows[n]['error']}" for n in err)]
    extra = {n: rows[n].get("_report") for n in rows if rows[n].get("_report")}
    if extra:
        md += ["", "## 보고만", ""] + [f"- {n}: {json.dumps(plain(v), ensure_ascii=False)}" for n, v in extra.items()]
    md += ["", f"누적 시도 {gate['n_trials']}의 우연 최고 샤프(보고만): {json.dumps(gate['bars'], ensure_ascii=False)}", "", "## 확인으로 올리는 칸", ""]
    md += [f"- {n}" for n in gate.get("promote", [])] or ["- 없음 — 14차는 '후보 0'으로 닫고 확인은 돌리지 않는다"]
    return "\n".join(md) + "\n"


def _lock_count(conn) -> int:
    if conn is None or not hasattr(conn, "cursor"):
        return 0
    from quant.kr.oneshot import LOCK
    with conn.cursor() as cur:
        cur.execute("select count(*) from experiments where strategy = %s", (KEY + LOCK,))
        return int(cur.fetchone()[0])


def load_raw(store) -> tuple[dict, dict]:
    from quant.ingest import french as F
    from quant.ingest import longrun as L
    from quant.ingest import oecd as O
    from quant.kr import krx_index as KI
    files = sorted({f for c in cells() if "files" in c for f in c["files"]})
    raw = {"ctry": F.load(store, R13.BUNDLE), KF_M: F.load(store, KF_M), KF_D: F.load(store, KF_D), "fred_TB3MS": L.load(store, "fred_TB3MS"),
           **{f: F.load(store, f) for f in files}, **{s: O.load(store, s) for s in O.RATES + O.CPIS + O.FX},
           "names_now": KI.load_names(store, NAMES_NOW), "names_ago": KI.load_names(store, NAMES_YEAR_AGO)}
    man = {"ff": store.get_json("ff/manifest.json", {}) or {}, "macro": store.get_json("macro/manifest.json", {}) or {}}
    return raw, man


def f0_nav(d: FData, plans: dict) -> pd.Series:
    """F0(반만 헤지) 모은 장부 — 고르기 몫(⑥)의 기준. F0를 재지 않았어도 기준으로는 계산한다(시도 아님)."""
    if "F0_H50" not in plans:
        plans["F0_H50"] = f_plan(d, next(c for c in cells() if c["id"] == "F0_H50"))
    return eval_f(d, *plans["F0_H50"])["pooled"]


def measure(d: FData, us: dict, raw: dict, c: dict, plans: dict, preds: dict | None = None, cache: dict | None = None) -> dict:
    """한 칸 성적 + 비용 2배 + (F) F0 대비·1990 전 뺀 판·발견 끝 1998-12 + (E) 팩터 위 남는 이득(보고)."""
    cache = {} if cache is None else cache
    if c["family"] == "F":
        if c["rule"] == "ml":
            plan, t0s = f_plan(d, c, preds)
            plans[c["name"]] = (plan, t0s)
        else:
            plan, t0s = plans[c["name"]]
        r, ev = score_f(d, plan, t0s)
        cache[c["name"]] = ev["pooled"]
        if c["id"] != "F0_H50":
            r["vs_f0"] = R13.chain_vs(ev["pooled"], cache.get("F0_H50") if "F0_H50" in cache else f0_nav(d, plans))
        if c["rule"] == "ml":
            r["vs_prev"] = {p: R13.chain_vs(ev["pooled"], cache[p]) for p in c["after"] if p in cache}
        r["cost_x2"] = R13.chain_vs(eval_f(d, plan, t0s, mult=2.0)["pooled"], ev["u"])
        cut = eval_f(d, plan, t0s, drop_before=COST_SWITCH)
        r["pre1990_cut_chain_diff"] = R13.chain_vs(cut["pooled"], cut["u"])
        p98, u98 = ev["pooled"].loc[:"1998-12-31"], ev["u"].loc[:"1998-12-31"]
        r["_report"] = {"발견 끝 1998-12 사슬 차이": R13.chain_vs(p98, u98), "1990 전 뺀 판(올리기 조건)": r["pre1990_cut_chain_diff"]}
        return r
    r, nav, ref = score_e(us, raw, c)
    if c["rule"] == "jan":
        small, _ = leg_series(raw, c)
        r["cost_x2"] = R13.chain_vs(c1_book(us, small, mult=2.0)[0], ref)
    else:
        leg, freq = leg_series(raw, c)
        r["cost_x2"] = R13.chain_vs(e_book(us, leg, freq, c, mult=2.0)[0], ref)
        r["_report"] = {"팩터 위 남는 이득": factor_alpha(raw, nav, ref)}
    return r


def factor_alpha(raw: dict, nav: pd.Series, ref: pd.Series) -> dict:
    """(다리 − 시장) 달 수익 ~ MKT·SMB·HML·MOM(HAC 12) — 보고만."""
    from quant.ingest.french import wide
    try:
        f3 = wide(raw[KF_M], None, "M")
        f3.columns = [str(c).strip() for c in f3.columns]
        f3.index = pd.DatetimeIndex(f3.index).to_period("M")
        mom = raw.get("F-F_Momentum_Factor")
        y = R13.monthly_ex(nav, ref)
        X = pd.DataFrame({"MKT": f3["Mkt-RF"], "SMB": f3["SMB"], "HML": f3["HML"]})
        if mom is not None:
            m = wide(mom, None, "M")
            m.index = pd.DatetimeIndex(m.index).to_period("M")
            X["MOM"] = m.iloc[:, 0]
        j = pd.concat([y.rename("y"), X], axis=1).dropna()
        r = ols_hac(j["y"].to_numpy(), j.drop(columns="y").to_numpy(), lags=12)
        return {"alpha_ann": float(r["coef"][0] * 12), "t": float(r["t"][0]), "r2": float(r["r2"]), "months": int(len(j))}
    except Exception as e:  # noqa: BLE001 — 보고만
        return {"why": f"{type(e).__name__}: {str(e)[:80]}"}


def run(conn, store, *, ids: set[str], sha: str, out, log=print) -> int:
    """lab-kr에서 부른다. R14_GATES: 자료 관문 + S0·S1·S2(잠금 없음). R14: 관문 → 점검 → 칸 목록 → 잠금 → 1회 → 판정 → 조건부 ML → 기록."""
    from quant.kr import oneshot
    from quant.kr.run import fresh_conn
    if "R14_DIAG" in ids:
        from . import round14_diag
        return round14_diag.run(store, sha=sha, out=out, log=log)
    if "R14C" in ids:
        prom = (store.get_json("lab/r14/promote.json", {}) or {}) if store is not None else {}
        if not prom.get("promote"):
            print("14차 확인: 올린 칸 없음 → 돌리지 않는다")
            return 0
        raise SystemExit("14차 확인: 올린 칸이 있다 — 설계 #314 절차대로 확인 코드를 만든 뒤 돌린다")
    t_0 = time.time()
    raw, man = load_raw(store)
    cs = cells()
    meta = {"plan_issue": PLAN_ISSUE, "round": 14, "code_version": sha, "n_trials": PREV_TRIALS, "cells": len(cs), "cells_hash": cells_hash(cs)}
    reason = os.environ.get("R14_RERUN") or None
    if "R14" in ids and oneshot.taken(conn, KEY) and not reason:
        raise SystemExit(f"{KEY}: 이미 잠겨 있다 — 한 번만 잰다")
    g = data_gates(raw, man)
    log("자료 관문: " + ("통과" if g["pass"] else "미달") + " " + " ".join(f"{k.split()[0]}={'○' if v['pass'] else '×'}" for k, v in g.items() if isinstance(v, dict)))
    pre = plans = None
    d = us = None
    if g["pass"]:
        d = build_f(raw, g["Q2 환율 맞춤"]["keep"])
        us = us_frames(raw)
        pre, plans = prechecks(d, raw, us, cs)
    if not g["pass"] or "R14" not in ids:
        md = table(meta, g, pre)
        (out / "r14.md").write_text(md)
        (out / "r14.json").write_text(json.dumps(plain({"meta": meta, "gates": g, "pre": pre}), ensure_ascii=False, indent=1, default=str))
        print(md)
        return 0 if (g["pass"] or "R14" not in ids) else 1
    measured = [n for n, p in pre.items() if p["measure"]]
    excluded = [n for n, p in pre.items() if not p["measure"] and not p.get("conditional")]
    ex_hash = hashlib.sha256(",".join(excluded).encode()).hexdigest()[:8]
    if store is not None:
        store.put_json("lab/r14/cells.json", {"hash": meta["cells_hash"], "plan": PLAN_ISSUE, "cells": cs, "pre": plain(pre), "excluded": excluded,
                                              "ccy": g["Q2 환율 맞춤"]["keep"]})
    conn = fresh_conn(conn)
    before = _lock_count(conn)
    oneshot.acquire(conn, KEY, plan=PLAN_ISSUE, period=PERIOD, sha=sha, data_version=f"cells:{meta['cells_hash']}|excl:{len(excluded)}:{ex_hash}", reason=reason)
    by = {c["name"]: c for c in cs}
    rows, cache = {}, {}
    if "F0_H50" not in measured:
        cache["F0_H50"] = f0_nav(d, plans)
    for n in measured:
        try:
            rows[n] = measure(d, us, raw, by[n], plans, cache=cache)
        except Exception as e:  # noqa: BLE001 — 오류 난 칸도 센다
            rows[n] = {"error": f"{type(e).__name__}: {str(e)[:120]}"}
    n_trials = PREV_TRIALS + len(rows) * (before + 1)
    gate = gate_cells(rows, cs, n_trials)
    for ml in ("F4_RIDGE", "F5_HGB", "F6_MLP"):                       # 조건부 ML: 앞 단계 칸 하나라도 관문을 다 넘을 때만
        c = by[ml]
        if not pre[ml]["s2"] == "○" or not any(gate["cells"].get(p, {}).get("pass") for p in c["after"]):
            pre[ml]["why"] = "앞 단계 미통과 → 재지 않음(N에 안 넣음)"
            continue
        try:
            rows[ml] = measure(d, us, raw, c, plans, {c["model"]: ml_predict(d, c["model"])}, cache=cache)
        except Exception as e:  # noqa: BLE001
            rows[ml] = {"error": f"{type(e).__name__}: {str(e)[:120]}"}
        n_trials = PREV_TRIALS + len(rows) * (before + 1)
        gate = gate_cells(rows, cs, n_trials)
    gate["promote"] = promote_list(gate, rows, cs)
    meta.update({"n_trials": n_trials, "measured": len(rows), "excluded": len(excluded)})
    if reason:
        meta["rerun"] = {"reason": reason, "run_no": before + 1}
    log(f"잰 칸 {len(rows)} · 통과 {sum(1 for v in gate['cells'].values() if v.get('pass'))} · 올림 {len(gate['promote'])} ({time.time() - t_0:.0f}초)")
    if store is not None:
        store.put_json("lab/r14/promote.json", {"plan": PLAN_ISSUE, "cells_hash": meta["cells_hash"], "promote": [{"name": n, "cell": by[n]} for n in gate["promote"]]})
    conn = fresh_conn(conn)
    if conn is not None:
        from quant.lab.registry import DbRegistry, Experiment
        reg = DbRegistry(conn)
        dv = "ff+macro:" + ",".join(sorted({(man["ff"].get(k, {}) or {}).get("vintage") or "" for k in (R13.BUNDLE, KF_M, KF_D)}))
        for n, r in rows.items():
            m = {k: v for k, v in r.items() if not k.startswith("_")} | {"gate": plain(gate["cells"].get(n)), "n_trials": n_trials, "domain": "discovery",
                                                                        "family": by[n]["family"], "hash": by[n]["hash"], "pre": plain(pre.get(n))}
            reg.add(Experiment(f"R14_{n}", by[n]["id"], {"plan": PLAN_ISSUE, "round": 14, "cell": {k: v for k, v in by[n].items() if k != "name"}},
                               PERIOD, dv, sha, plain(m), False))
        conn.commit()
    meta["elapsed_s"] = round(time.time() - t_0)
    md = table(meta, g, pre, rows, gate, cs)
    (out / "r14.md").write_text(md)
    (out / "r14.json").write_text(json.dumps(plain({"meta": meta, "gates": g, "pre": pre, "gate": gate, "rows": rows}), ensure_ascii=False, indent=1, default=str))
    print(md)
    return 0
