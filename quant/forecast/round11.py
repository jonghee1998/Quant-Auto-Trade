"""11차(설계 #274) — 대량 탐색 1라운드, '발견' 구간(미국 1927-07 ~ 1999-12, 켄 프렌치 일 수익).

질문: 늘 주식에 머물면서 '무엇을' 들지(미국 산업·스타일)만 바꾸는 규칙 가운데, 1999년 전 자료에서 '수백 번 시도의 우연한 최고'보다
확실히 나은 것이 있나? 있으면 그것만 12차에서 2000~2026 자료로 한 번씩 확인한다(후보당 한 번, 잠금).

- 2000-01-01 이후 자료는 읽지 않는다: 모든 자료는 `load_daily`·`load_annual`을 거치고 거기서 자른다(`DiscoveryCut`).
- 266칸(설계 그대로)을 돌리기 **전에** 칸 목록과 해시를 R2 `lab/r11/cells.json`에 쓰고 잠금 줄에 해시를 적는다(oneshot 'R11').
- 체결: d 종가까지의 값으로 정한 비중을 d+1 종가에 맞추고, 그 비중의 수익은 d+2부터 받는다. 비용 편도 0.10%(바뀐 비중 1당),
  보수 연 0.30%(30·49산업·스타일 0.50%)를 날마다 뺀다. 기준선(시장 = Mkt−RF + RF)은 0.
- 발견 관문: 가족별 Romano-Wolf(FWER 10%) · 프로그램 DSR ≥ 0.50(N = 누적 641) · 1년 구간 이긴 비율 ≥ 55%, 사슬 > 시장,
  최고 12개월 블록 빼도 > 시장, 앞·뒤 절반 초과 > 0 · ML·HMM은 연 갈아타기 ≥ 0.5회. 통과 칸 중 많아도 10개(한 id 3개)를 올린다.
- 주문 코드 없음. 공개 결과에는 수익률·비율·건수만.
"""
from __future__ import annotations

import hashlib
import itertools
import json
import math
import os
import time
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from quant.lab import multitest as MT
from quant.lab import windows as W

PLAN_ISSUE = 274
PREV_TRIALS = 375
ROUND_TRIALS = 266
N_TRIALS = PREV_TRIALS + ROUND_TRIALS        # 641
KEY = "R11"
PERIOD = "dev"
DISC_END = pd.Timestamp("1999-12-31")
DISC_START = pd.Timestamp("1927-07-01")
COST = 0.001
FEE_LO, FEE_HI = 0.003, 0.005
DSR_BAR, WIN_BAR, MOVE_BAR, FWER = 0.50, 0.55, 0.5, 0.10
MAX_PROMOTE, MAX_PER_ID = 10, 3
SEED = 20261203
ML_FIRST = {"G1_MLIND": pd.Timestamp("1947-01-01"), "G2_MLSTY": pd.Timestamp("1978-01-01")}
# 판정 #280(수익을 보기 전): D3 기준, 누수 검사 범위, 통과 칸 민감도(하나라도 시장보다 못하면 12차로 안 올림)
D3_MEDIAN, D3_WITHIN, D3_SHARE = 0.0005, 0.005, 0.995    # 어긋남 중앙값 ≤ 0.05%p, ±0.5%p 안 ≥ 99.5%
LEAK_FAST, LEAK_SLOW = 6, 3                               # id마다 흔드는 날 수(빠른 규칙 / ML·HMM)
SLOW_IDS = ("J1_HMM", "G1_MLIND", "G2_MLSTY")
SENS_MULT = (2, 3)                                         # 비용 2배·3배
OLD_COST_END = pd.Timestamp("1963-01-01")                  # 이 날 전 체결은 비용 3배
LEG_FEE = (0.01, 0.02)                                     # MOM·SMALL 다리 안쪽 교체 비용(연)
GAP_BAR = 0.005                                            # 어긋남이 이보다 큰 산업을 든 달 = '어긋남 큰 달'
KNOWN = {"A1_IMOM": "산업 모멘텀(Moskowitz-Grinblatt 1999, 이 자료에서 처음 찾은 효과)", "A4_52W": "52주 고점(George-Hwang 2004)"}
FAMILY = {"A": "산업 회전", "B": "스타일·팩터 회전", "J": "체제·조건", "G": "ML"}
FILES = ["F-F_Research_Data_Factors_daily", "F-F_Research_Data_5_Factors_2x3_daily", "F-F_Momentum_Factor_daily"] + \
        [f"{n}_Industry_Portfolios_daily" for n in (10, 17, 30, 49)] + [f"{n}_Industry_Portfolios" for n in (10, 17, 30, 49)] + \
        ["Portfolios_Formed_on_ME_Daily", "Portfolios_Formed_on_BE-ME_Daily", "Portfolios_Formed_on_OP_Daily", "Portfolios_Formed_on_INV_Daily",
         "10_Portfolios_Prior_12_2_Daily"]
VW_D, VW_M, BEME = "Average Value Weighted Returns -- Daily", "Average Value Weighted Returns -- Monthly", "Value-Weighted Average of BE/ME"


class DiscoveryCut(RuntimeError):
    """발견 코드가 2000-01-01 이후 자료를 받았다."""


# ---------------------------------------------------------------- 칸 목록(설계 #274 그대로, 266)

def cells() -> list[dict]:
    out = []

    def add(id_, **p):
        out.append({"id": id_, **p})
    for n in (10, 17, 30, 49):
        for L, k, buf in itertools.product((1, 3, 6, 12, "12-1"), (2, 3, 5) if n in (10, 17) else (3, 5, 8), (0, 1)):
            add("A1_IMOM", n=n, L=L, k=k, buf=buf)
    for n, L, band in itertools.product((10, 17), (6, "12-1"), (0.02, 0.05)):
        add("A2_IMOM_D", n=n, L=L, band=band, k=3)
    for n, k in itertools.product((30, 49), (3, 5, 8)):
        add("A3_IREV", n=n, k=k)
    for n, k in itertools.product((17, 49), (3, 5)):
        add("A4_52W", n=n, k=k)
    for n, L, rest in itertools.product((10, 17, 49), (6, 12), ("cash", "market")):
        add("A5_ITSM", n=n, L=L, rest=rest)
    for n, mix, k in itertools.product((17, 49), ("value", "vm"), (3, 5)):
        add("A6_IVM", n=n, mix=mix, k=k)
    for n, th, lam in itertools.product((30, 49), (0.0, -0.005), (1.0, 10.0, 100.0)):
        add("A7_HTV", n=n, th=th, lam=lam)
    for st, L, k, buf in itertools.product((5, 7), (1, 6, 12), (1, 2, 3), (0, 1)):
        add("B1_SROT", styles=st, L=L, k=k, buf=buf)
    for fs, L, wt in itertools.product((3, 5), (1, 6, 12), ("eq", "ivol")):
        add("B2_FTSM", factors=fs, L=L, wt=wt)
    for fs, L, k in itertools.product((3, 5), (1, 12), (1, 2)):
        add("B3_FCS", factors=fs, L=L, k=k)
    for ks, feat, exit_ in itertools.product((2, 3), ("ret", "retvol"), (1.0, 0.5)):
        add("J1_HMM", states=ks, feat=feat, exit=exit_)
    for n, w in itertools.product((10, 49), (3, 12)):
        add("J2_DISP", n=n, win=w)
    for n, L in itertools.product((10, 49), (6, "12-1")):
        add("J3_CRASH", n=n, L=L)
    for model, n, k in itertools.product(("ridge", "hgb", "mlp", "avg"), (17, 49), (3, 5)):
        add("G1_MLIND", model=model, n=n, k=k)
    for model, k in itertools.product(("ridge", "hgb", "mlp", "avg"), (1, 2)):
        add("G2_MLSTY", model=model, k=k)
    for c in out:
        c["name"] = c["id"] + "|" + "|".join(f"{k}={v}" for k, v in c.items() if k not in ("id", "name"))
        c["family"] = c["id"][0]
        c["hash"] = hashlib.sha256(json.dumps({k: v for k, v in c.items() if k != "hash"}, sort_keys=True, default=str).encode()).hexdigest()[:16]
    return out


def cells_hash(cs: list[dict]) -> str:
    return hashlib.sha256("".join(c["hash"] for c in cs).encode()).hexdigest()[:16]


# ---------------------------------------------------------------- 자료(여기서 자른다)

def _cut(df: pd.DataFrame | pd.Series, end: pd.Timestamp = DISC_END):
    return df.loc[:end]


def assert_cut(*frames, end: pd.Timestamp = DISC_END) -> None:
    for f in frames:
        if f is not None and len(f) and pd.Timestamp(f.index.max()) > end:
            raise DiscoveryCut(f"{end.date()} 뒤 자료가 들어왔다({pd.Timestamp(f.index.max()).date()})")


def load_daily(long: pd.DataFrame, section: str | None = None, end: pd.Timestamp = DISC_END) -> pd.DataFrame:
    """켄 프렌치 긴 표 → 날짜×이름(일, 값은 소수), end까지만."""
    from quant.ingest.french import wide
    d = wide(long, section, freq="D")
    d.columns = [str(c).strip() for c in d.columns]
    return _cut(d, end)


def load_annual(long: pd.DataFrame, section: str, end: pd.Timestamp = DISC_END) -> pd.DataFrame:
    """연 표(BE/ME): 행 이름 = 연도 t, t년 7월 1일부터만 쓴다 → 쓸 수 있는 날(t-07-01)을 날짜로. end까지만."""
    d = long[(long["freq"] == "A") & (long["section"] == section)]
    w = d.pivot_table(index="date", columns="series", values="value", aggfunc="last").sort_index()
    w.index = pd.DatetimeIndex([pd.Timestamp(i.year, 7, 1) for i in w.index])
    w.columns = [str(c).strip() for c in w.columns]
    return _cut(w, end)


@dataclass
class Data:
    days: pd.DatetimeIndex
    mkt: pd.Series            # 일 시장 수익(Mkt−RF + RF)
    rf: pd.Series
    ind: dict                 # n → 날짜×산업 일 수익(가치가중)
    bm: dict                  # n → 쓸 수 있는 날×산업 BE/ME
    style: pd.DataFrame       # SMALL·LARGE·VALUE·GROWTH·MOM(·PROF·CONS)
    fac: pd.DataFrame         # SMB·HML·MOM(·RMW·CMA) 롱숏 일 수익
    vintage: dict = field(default_factory=dict)

    def check(self) -> None:
        assert_cut(self.mkt, self.rf, self.style, self.fac, *self.ind.values(), *self.bm.values())


def build(raw: dict[str, pd.DataFrame], end: pd.Timestamp = DISC_END) -> Data:
    """raw: 파일 이름 → 긴 표. 모두 end에서 자른다."""
    f3 = load_daily(raw["F-F_Research_Data_Factors_daily"], end=end)
    f5 = load_daily(raw["F-F_Research_Data_5_Factors_2x3_daily"], end=end)
    mom = load_daily(raw["F-F_Momentum_Factor_daily"], end=end)
    days = pd.DatetimeIndex(f3.index)
    rf = f3["RF"]
    mkt = f3["Mkt-RF"] + rf
    ind = {n: load_daily(raw[f"{n}_Industry_Portfolios_daily"], VW_D, end).reindex(days) for n in (10, 17, 30, 49)}
    bm = {n: load_annual(raw[f"{n}_Industry_Portfolios"], BEME, end) for n in (17, 49) if f"{n}_Industry_Portfolios" in raw}
    me = load_daily(raw["Portfolios_Formed_on_ME_Daily"], VW_D, end).reindex(days)
    be = load_daily(raw["Portfolios_Formed_on_BE-ME_Daily"], VW_D, end).reindex(days)
    pr = load_daily(raw["10_Portfolios_Prior_12_2_Daily"], VW_D, end).reindex(days)
    op = load_daily(raw["Portfolios_Formed_on_OP_Daily"], VW_D, end).reindex(days)
    iv = load_daily(raw["Portfolios_Formed_on_INV_Daily"], VW_D, end).reindex(days)
    style = pd.DataFrame({"SMALL": me["Lo 30"], "LARGE": me["Hi 30"], "VALUE": be["Hi 30"], "GROWTH": be["Lo 30"],
                          "MOM": pr[["PRIOR 8", "PRIOR 9", "Hi PRIOR"]].mean(axis=1, skipna=False), "PROF": op["Hi 30"], "CONS": iv["Lo 30"]}, index=days)
    momc = [c for c in mom.columns if c.upper().startswith("MOM")][0]
    fac = pd.DataFrame({"SMB": f3["SMB"], "HML": f3["HML"], "MOM": mom[momc].reindex(days), "RMW": f5["RMW"].reindex(days), "CMA": f5["CMA"].reindex(days)}, index=days)
    d = Data(days, mkt, rf, ind, bm, style, fac)
    d.check()
    return d


LEG = {"SMB": "SMALL", "HML": "VALUE", "MOM": "MOM", "RMW": "PROF", "CMA": "CONS"}      # 팩터의 롱 다리 = 살 수 있는 쪽
STYLES = {5: ["SMALL", "LARGE", "VALUE", "GROWTH", "MOM"], 7: ["SMALL", "LARGE", "VALUE", "GROWTH", "MOM", "PROF", "CONS"]}
FACTORS = {3: ["SMB", "HML", "MOM"], 5: ["SMB", "HML", "MOM", "RMW", "CMA"]}


# ---------------------------------------------------------------- 달 단위 도구

def month_ends(days: pd.DatetimeIndex) -> np.ndarray:
    """달마다 마지막 거래일의 자리."""
    ym = days.year * 12 + days.month
    return np.flatnonzero(np.r_[ym[1:] != ym[:-1], True])


def monthly(R: pd.DataFrame | pd.Series) -> pd.DataFrame:
    """일 수익 → 달 수익(그 달 하루라도 비면 빈 값). 이름표는 그 달 마지막 거래일."""
    g = (1 + R).groupby([R.index.year, R.index.month])
    m = g.prod() - 1
    cnt = R.notna().groupby([R.index.year, R.index.month]).sum()
    tot = R.groupby([R.index.year, R.index.month]).size()
    full = cnt.eq(tot, axis=0) if isinstance(R, pd.DataFrame) else cnt.eq(tot)
    m = m.where(full)
    last = pd.Series(R.index, index=R.index).groupby([R.index.year, R.index.month]).max()
    m.index = pd.DatetimeIndex(last.values)
    return m


def lookback(M: pd.DataFrame, L) -> pd.DataFrame:
    """달 수익 M(이름표 = 달 마지막 거래일)에서 L개월 누적. '12-1'은 t−11~t−1, '36-13'은 t−35~t−12."""
    lg = np.log1p(M)
    if L == "12-1":
        return np.expm1(lg.shift(1).rolling(11, min_periods=11).sum())
    if L == "36-13":
        return np.expm1(lg.shift(12).rolling(24, min_periods=24).sum())
    return np.expm1(lg.rolling(int(L), min_periods=int(L)).sum())


def top_k(score: pd.Series, k: int, held: set | None = None, keep_within: int | None = None) -> list[str]:
    """점수 상위 k개. keep_within이 있으면 그 순위 안의 이미 든 것은 계속 들고 빈자리만 채운다."""
    s = score.dropna().sort_values(ascending=False)
    if s.empty:
        return []
    if held and keep_within:
        keep = [a for a in s.index[:keep_within] if a in held][:k]
        rest = [a for a in s.index if a not in keep][: k - len(keep)]
        return keep + rest
    return list(s.index[:k])


# ---------------------------------------------------------------- 장부(일 단위)

def book(R: pd.DataFrame, rf: pd.Series, decisions: dict[pd.Timestamp, dict[str, float]], start: pd.Timestamp, cost, fee: float,
         extra_fee: dict[str, float] | None = None, weights: bool = False) -> tuple[pd.Series, dict]:
    """decisions: d(신호 날) → 목표 비중({자산: 비중}, 합 ≤ 1, 나머지는 현금). d+1 종가에 맞추고 d+2부터 그 비중의 수익을 받는다.
    start(첫 체결일)에 평가액 1. 반환: 날마다 평가액, 회전율·갈아타기·평균 보유 수.
    cost: 편도 비용(숫자, 또는 날짜별 Series — 체결 날 값). extra_fee: 자산별 연 추가 보수(판정 #280 ③-③ 종이 포트폴리오 안쪽 교체 비용).
    weights=True면 info["weights"]에 날마다 장 마감 비중(그날 체결 뒤 = 다음 날 수익을 받는 비중)."""
    days = R.index
    cols = list(R.columns)
    pos = {c: i for i, c in enumerate(cols)}
    Rv = np.nan_to_num(R.to_numpy(dtype=float))
    rfv = np.nan_to_num(rf.reindex(days).to_numpy(dtype=float))
    cv = np.full(len(days), float(cost)) if np.isscalar(cost) else np.nan_to_num(pd.Series(cost).reindex(days).to_numpy(dtype=float))
    edrag = np.ones(len(cols))
    for a, x in (extra_fee or {}).items():
        if a in pos:
            edrag[pos[a]] = 1 - x / 252
    exec_at = {}
    for d, w in decisions.items():
        i = days.searchsorted(d)
        if i < len(days) and days[i] == d and i + 1 < len(days):
            exec_at[i + 1] = w
    s0 = days.searchsorted(start)
    T, N = len(days), len(cols)
    nav = np.full(T, np.nan)
    h, c = np.zeros(N), 1.0
    traded, switches, nhold, prev_set = 0.0, 0, [], None
    drag = 1 - fee / 252
    Wt = np.zeros((T, N)) if weights else None
    for t in range(s0, T):
        if t > s0:
            h *= 1 + Rv[t]
            c *= 1 + rfv[t]
            h *= drag
            c *= drag
            if extra_fee:
                h *= edrag
        if t in exec_at:
            V = h.sum() + c
            tgt = np.zeros(N)
            for a, x in exec_at[t].items():
                tgt[pos[a]] = x
            new_h = tgt * V
            tr = np.abs(new_h - h).sum()
            V -= cv[t] * tr
            traded += tr / max(h.sum() + c, 1e-12)
            h, c = tgt * V, (1 - tgt.sum()) * V
            cur = frozenset(a for a, x in exec_at[t].items() if x > 1e-12)
            if prev_set is not None and cur != prev_set:
                switches += 1
            prev_set = cur
        nav[t] = h.sum() + c
        if weights:
            Wt[t] = h / max(nav[t], 1e-12)
        if prev_set is not None:
            nhold.append(len(prev_set))
    out = pd.Series(nav, index=days).iloc[s0:]
    yrs = max((days[-1] - days[s0]).days / 365.25, 1e-9)
    info = {"turnover_per_year": traded / yrs, "switches_per_year": switches / yrs, "avg_holdings": float(np.mean(nhold)) if nhold else 0.0}
    if weights:
        info["weights"] = pd.DataFrame(Wt[s0:], index=days[s0:], columns=cols)
    return out, info


# ---------------------------------------------------------------- 규칙(신호 = d까지의 자료만)

def univ_returns(d: Data, cell: dict) -> pd.DataFrame:
    if cell["id"].startswith(("A", "J2", "J3", "G1")):
        return d.ind[cell["n"]]
    return d.style


def first_decision(days: pd.DatetimeIndex, start: pd.Timestamp) -> pd.Timestamp:
    """start 바로 전 달의 마지막 거래일(그날 신호 → start 근처 첫 체결)."""
    me = days[month_ends(days)]
    prev = me[me < start]
    return prev[-1] if len(prev) else me[0]


def cell_start(cell: dict) -> pd.Timestamp:
    if cell["id"] in ML_FIRST:
        return ML_FIRST[cell["id"]]
    if cell["id"] in ("A7_HTV", "J1_HMM"):
        return pd.Timestamp("1947-01-01")
    if (cell["id"] == "B1_SROT" and cell["styles"] == 7) or (cell["id"] in ("B2_FTSM", "B3_FCS") and cell["factors"] == 5):
        return pd.Timestamp("1964-07-01")
    return DISC_START


def monthly_rule(d: Data, cell: dict) -> dict:
    """달 단위 규칙의 신호: 신호 날(달 마지막 거래일) → 목표 비중."""
    cid = cell["id"]
    R = univ_returns(d, cell)
    M = monthly(R)
    mk = monthly(d.mkt)
    rfm = monthly(d.rf)
    start = cell_start(cell)
    dec_days = M.index[M.index >= first_decision(d.days, start)]
    out, held = {}, set()
    if cid == "A1_IMOM":
        S = lookback(M, cell["L"])
        for t in dec_days:
            sel = top_k(S.loc[t], cell["k"], held, 2 * cell["k"] if cell["buf"] else None)
            held = set(sel)
            out[t] = {a: 1 / len(sel) for a in sel} if sel else {}
    elif cid == "A3_IREV":
        S = -lookback(M, 1)
        for t in dec_days:
            sel = top_k(S.loc[t], cell["k"])
            out[t] = {a: 1 / len(sel) for a in sel} if sel else {}
    elif cid == "A4_52W":
        lv = (1 + R.fillna(0)).cumprod()
        ratio = lv / lv.rolling(252, min_periods=252).max()
        for t in dec_days:
            sel = top_k(ratio.loc[t].where(R.loc[:t].tail(252).notna().all()), cell["k"])
            out[t] = {a: 1 / len(sel) for a in sel} if sel else {}
    elif cid == "A5_ITSM":
        S = lookback(M, cell["L"])
        RF = lookback(rfm.to_frame("rf"), cell["L"])["rf"]
        n_all = M.shape[1]
        for t in dec_days:
            ok = [a for a in S.columns if S.loc[t, a] == S.loc[t, a] and S.loc[t, a] > RF.loc[t]]
            w = {a: 1 / n_all for a in ok}
            if cell["rest"] == "market":
                w["MKT"] = 1 - len(ok) / n_all
            out[t] = w
    elif cid == "A6_IVM":
        bm = d.bm[cell["n"]]
        S = lookback(M, "12-1")
        for t in dec_days:
            row = bm[bm.index <= t]
            if row.empty:
                continue
            v = row.iloc[-1].rank(pct=True)
            sc = v if cell["mix"] == "value" else 0.5 * v + 0.5 * S.loc[t].rank(pct=True)
            sel = top_k(sc, cell["k"])
            out[t] = {a: 1 / len(sel) for a in sel} if sel else {}
    elif cid in ("B1_SROT",):
        cols = STYLES[cell["styles"]]
        S = lookback(M[cols], cell["L"])
        for t in dec_days:
            sel = top_k(S.loc[t], cell["k"], held, cell["k"] + 1 if cell["buf"] else None)
            held = set(sel)
            out[t] = {a: 1 / len(sel) for a in sel} if sel else {}
    elif cid in ("B2_FTSM", "B3_FCS"):
        F = monthly(d.fac[FACTORS[cell["factors"]]])
        S = lookback(F, cell["L"])
        vol = d.style.rolling(63, min_periods=63).std()
        for t in dec_days:
            if cid == "B2_FTSM":
                pos_f = [f for f in S.columns if S.loc[t, f] == S.loc[t, f] and S.loc[t, f] > 0]
            else:
                pos_f = top_k(S.loc[t], cell["k"])
            if not pos_f:
                out[t] = {"MKT": 1.0}
                continue
            legs = [LEG[f] for f in pos_f]
            if cid == "B2_FTSM" and cell["wt"] == "ivol":
                iv = 1 / vol.loc[t, legs]
                iv = iv / iv.sum()
                out[t] = {a: float(iv[a]) for a in legs}
            else:
                out[t] = {a: 1 / len(legs) for a in legs}
    elif cid == "J2_DISP":
        disp = M.std(axis=1).rolling(cell["win"], min_periods=cell["win"]).mean()
        med = disp.expanding(min_periods=12).median()
        S = lookback(M, "12-1")
        k = 3 if cell["n"] == 10 else 5
        for t in dec_days:
            if disp.loc[t] == disp.loc[t] and med.loc[t] == med.loc[t] and disp.loc[t] > med.loc[t]:
                sel = top_k(S.loc[t], k)
                out[t] = {a: 1 / len(sel) for a in sel} if sel else {"MKT": 1.0}
            else:
                out[t] = {"MKT": 1.0}
    elif cid == "J3_CRASH":
        m24 = lookback(mk.to_frame("m"), 24)["m"]
        S = lookback(M, cell["L"])
        k = 3 if cell["n"] == 10 else 5
        for t in dec_days:
            if m24.loc[t] == m24.loc[t] and m24.loc[t] < 0:
                out[t] = {"MKT": 1.0}
            else:
                sel = top_k(S.loc[t], k)
                out[t] = {a: 1 / len(sel) for a in sel} if sel else {"MKT": 1.0}
    else:
        raise ValueError(cid)
    return out


def daily_swap(d: Data, cell: dict) -> dict:
    """A2: 매일 확인 — 안 든 산업 중 최고의 L 수익이 든 것 중 꼴찌보다 band 넘게 높으면 그 둘을 바꾼다(하루 한 번, d+1 체결)."""
    R = d.ind[cell["n"]]
    lv = np.log1p(R.fillna(0)).cumsum()
    if cell["L"] == "12-1":
        S = np.expm1(lv.shift(21) - lv.shift(252))
    else:
        S = np.expm1(lv - lv.shift(126))
    S = S.where(R.rolling(252, min_periods=252).count() == 252)
    start = cell_start(cell)
    out, held = {}, []
    dd = S.index[S.index >= first_decision(d.days, start)]
    if cell.get("_until") is not None:                                     # 누수 검사 전용
        dd = dd[dd <= cell["_until"]]
    for t in dd:
        row = S.loc[t].dropna()
        if len(row) < cell["k"] + 1:
            continue
        if not held:
            held = list(row.sort_values(ascending=False).index[: cell["k"]])
            out[t] = {a: 1 / len(held) for a in held}
            continue
        hs = row.reindex(held).dropna()
        if len(hs) < len(held):
            continue
        cand = row.drop(held).sort_values(ascending=False)
        worst = hs.idxmin()
        if len(cand) and cand.iloc[0] - hs[worst] > cell["band"]:
            held = [a for a in held if a != worst] + [cand.index[0]]
            out[t] = {a: 1 / len(held) for a in held}
    return out


# ---------------------------------------------------------------- 예측 모델(A7·G1·G2) — 확장 창, 매년 1월 다시 학습

def _yearly_fits(dates: pd.DatetimeIndex, first: pd.Timestamp, until: pd.Timestamp | None = None):
    """예측하는 해 Y마다: 그해 쓰는 신호 날(전년 12월 말 ~ 그해 11월 말)과 학습에 쓸 수 있는 마지막 라벨 달(전년 11월).
    until: 그 날 뒤에 시작하는 해는 돌지 않는다(누수 검사 전용 — 본 측정 칸에는 없다)."""
    years = sorted({t.year + (1 if t.month == 12 else 0) for t in dates})
    for Y in [y for y in years if y >= first.year]:                       # 첫 해 Y = first.year: 신호는 (Y−1)년 12월 말부터(= Y년 1월을 맞힌다)
        use = [t for t in dates if (t.year == Y - 1 and t.month == 12) or (t.year == Y and t.month <= 11)]
        if until is not None and use and use[0] > until:
            break
        if use:
            yield Y, use, pd.Timestamp(Y - 1, 11, 1) + pd.offsets.MonthEnd(0)


def htv_rule(d: Data, cell: dict) -> dict:
    """A7: 지난달 산업 수익(30·49)으로 다음 달 시장 초과수익을 릿지로 예측, 예측 < 문턱이면 그다음 달 현금."""
    from sklearn.linear_model import Ridge
    M = monthly(d.ind[cell["n"]])
    mk = monthly(d.mkt) - monthly(d.rf)
    X = M.T.fillna(M.mean(axis=1)).T                                       # 빈 산업은 그달 산업 평균으로
    y = mk.shift(-1).reindex(X.index)                                      # 라벨: 다음 달 시장 초과
    out = {}
    for Y, use, last_label in _yearly_fits(M.index, cell_start(cell), cell.get("_until")):
        tr = X.index[((X.index <= last_label - pd.offsets.MonthEnd(1)) & y.notna().to_numpy() & X.notna().all(axis=1).to_numpy())]   # 라벨 달 ≤ 전년 11월
        if len(tr) < 120:
            continue
        mu, sd = X.loc[tr].mean(), X.loc[tr].std().replace(0, 1)
        m = Ridge(alpha=cell["lam"]).fit(((X.loc[tr] - mu) / sd).to_numpy(), y.loc[tr].to_numpy())
        for t in use:
            p = float(m.predict(((X.loc[[t]] - mu) / sd).to_numpy())[0])
            out[t] = {} if p < cell["th"] else {"MKT": 1.0}
    return out


def ml_features(d: Data, R: pd.DataFrame, bm: pd.DataFrame | None) -> pd.DataFrame:
    """달 끝마다 자산별 특성(날짜마다 순위 0~1) + 공통 특성(원값). 행 = (날짜, 자산)."""
    M = monthly(R)
    feats = {}
    for L in (1, 3, 6, 12, "12-1", "36-13"):
        feats[f"r{L}"] = lookback(M, L)
    dv = R.rolling(21, min_periods=15).std()
    me = M.index
    feats["vol1"] = dv.reindex(me)
    feats["vol3"] = R.rolling(63, min_periods=45).std().reindex(me)
    feats["vol12"] = R.rolling(252, min_periods=200).std().reindex(me)
    mk = monthly(d.mkt).reindex(me)
    beta = pd.DataFrame({a: M[a].rolling(36, min_periods=30).cov(mk) / mk.rolling(36, min_periods=30).var() for a in M.columns}, index=me)
    feats["beta36"] = beta
    lv = (1 + R.fillna(0)).cumprod()
    feats["hi52"] = (lv / lv.rolling(252, min_periods=200).max()).reindex(me)
    if bm is not None:
        feats["bm"] = bm.reindex(me, method="ffill")
    rows = []
    for k, f in feats.items():
        st = f.rank(axis=1, pct=True).stack(future_stack=True).rename(k)
        st.index.names = ["date", "asset"]
        rows.append(st)
    X = pd.concat(rows, axis=1)
    common = pd.DataFrame({"m_r12": lookback(monthly(d.mkt).to_frame("m"), 12)["m"], "m_vol12": d.mkt.rolling(252, min_periods=200).std().reindex(me),
                           "rf": monthly(d.rf), "disp": M.std(axis=1)}, index=me)
    common["jan"] = (me.month == 12).astype(float)                          # 예측하는 다음 달이 1월
    cb = common.reindex(X.index.get_level_values(0))
    cb.index = X.index
    return pd.concat([X, cb], axis=1)


def ml_rule(d: Data, cell: dict, cache: dict) -> dict:
    """G1·G2: 다음 달 '시장 초과' 순위를 예측해 상위 k개. 모델은 확장 창, 매년 1월 재학습(라벨 달 ≤ 전년 11월 = 1개월 정리 + 엠바고).
    표준화·채우기는 학습 창 안에서만. 같은 (자료, 모델)의 예측은 cache에 두고 k만 바꿔 쓴다."""
    key = (cell["id"], cell.get("n"))
    if key not in cache:                                                   # 세 모델을 한 번에 학습해 넷(릿지·부스팅·신경망·평균)을 같이 둔다
        cache[key] = _ml_predict_all(d, cell)
    pred = cache[key][cell["model"]]
    out = {}
    for t, s in pred.groupby(level=0):
        sel = top_k(s.droplevel(0), cell["k"])
        out[t] = {a: 1 / len(sel) for a in sel} if sel else {}
    return out


def _ml_predict(d: Data, cell: dict) -> pd.Series:
    return _ml_predict_all(d, cell)[cell["model"]]


def _ml_predict_all(d: Data, cell: dict) -> dict[str, pd.Series]:
    from sklearn.ensemble import HistGradientBoostingRegressor
    from sklearn.linear_model import Ridge
    from sklearn.neural_network import MLPRegressor
    if cell["id"] == "G1_MLIND":
        R, bm = d.ind[cell["n"]], d.bm.get(cell["n"])
    else:
        R, bm = d.style[STYLES[7]], None
    X = ml_features(d, R, bm)
    M = monthly(R)
    mk = monthly(d.mkt)
    y = M.shift(-1).sub(mk.shift(-1), axis=0).stack(future_stack=True)     # 라벨: 다음 달 자산 − 시장
    y.index.names = ["date", "asset"]
    y = y.reindex(X.index)
    parts = {k: [] for k in ("ridge", "hgb", "mlp", "avg")}
    for Y, use, last_label in _yearly_fits(M.index, cell_start(cell), cell.get("_until")):
        feat_date = X.index.get_level_values(0)
        tr = (feat_date <= last_label - pd.offsets.MonthEnd(1)) & y.notna().to_numpy()   # 라벨 달(다음 달) ≤ 전년 11월 = 1개월 정리 + 엠바고
        if tr.sum() < 500:
            continue
        te = feat_date.isin(use)
        if not te.any():
            continue
        Xt, yt = X[tr], y[tr].to_numpy()
        med = Xt.median()
        mu, sd = Xt.fillna(med).mean(), Xt.fillna(med).std().replace(0, 1)
        Z = ((Xt.fillna(med) - mu) / sd).to_numpy()
        Zt = ((X[te].fillna(med) - mu) / sd).to_numpy()
        idx = X.index[te]
        p = {"ridge": Ridge(alpha=1.0).fit(Z, yt).predict(Zt),
             "hgb": HistGradientBoostingRegressor(max_depth=3, max_iter=200, learning_rate=0.05, random_state=0).fit(Xt.to_numpy(), yt).predict(X[te].to_numpy()),
             "mlp": np.mean([MLPRegressor(hidden_layer_sizes=(32, 16), random_state=s, max_iter=200, early_stopping=True, n_iter_no_change=10).fit(Z, yt).predict(Zt)
                             for s in range(5)], axis=0)}
        for k, v in p.items():
            parts[k].append(pd.Series(v, index=idx))
        parts["avg"].append(pd.DataFrame(p, index=idx).groupby(level=0).rank(pct=True).mean(axis=1))
    return {k: (pd.concat(v).sort_index() if v else pd.Series(dtype=float)) for k, v in parts.items()}


def hmm_rule(d: Data, cell: dict, cache: dict | None = None) -> dict:
    """J1: 시장 월 수익(+ 월 실현 변동성)으로 가우시안 HMM, 매년 1월 다시 추정(그때까지 자료), 달마다 '다음 달 나쁜 상태' 확률 > 0.5면
    exit만큼 현금(나머지 시장)."""
    from .hmm import GaussHMM
    cache = {} if cache is None else cache
    m = monthly(d.mkt)
    vol = d.mkt.groupby([d.mkt.index.year, d.mkt.index.month]).std()
    vol.index = m.index
    feat = m.to_frame("r") if cell["feat"] == "ret" else pd.DataFrame({"r": m, "v": vol * math.sqrt(21)})
    feat = feat.dropna()
    out = {}
    for Y, use, _ in _yearly_fits(feat.index, cell_start(cell), cell.get("_until")):
        fit_end = pd.Timestamp(Y - 1, 12, 1) + pd.offsets.MonthEnd(0)
        hist = feat[feat.index <= fit_end]
        if len(hist) < 120:
            continue
        mk_ = ("hmm", cell["states"], cell["feat"], Y)
        if mk_ not in cache:
            cache[mk_] = GaussHMM(k=cell["states"], seed=SEED % 1000, restarts=3, n_iter=150).fit(hist.to_numpy())
        model = cache[mk_]
        for t in use:
            if t < hist.index[-1] - pd.Timedelta(days=40) or t not in feat.index:
                continue
            p = model.predict_next(feat[feat.index <= t].to_numpy())[model.bad_]
            out[t] = {"MKT": 1 - cell["exit"]} if p > 0.5 else {"MKT": 1.0}
    return out


def decisions(d: Data, cell: dict, cache: dict) -> dict:
    cid = cell["id"]
    if cid == "A2_IMOM_D":
        return daily_swap(d, cell)
    if cid == "A7_HTV":
        return htv_rule(d, cell)
    if cid in ML_FIRST:
        return ml_rule(d, cell, cache)
    if cid == "J1_HMM":
        return hmm_rule(d, cell, cache)
    return monthly_rule(d, cell)


def universe_frame(d: Data, cell: dict) -> pd.DataFrame:
    R = univ_returns(d, cell)
    if cell["id"].startswith(("B2", "B3", "B1", "G2")):
        R = d.style
    return R.assign(MKT=d.mkt)


def fee_of(cell: dict) -> float:
    if cell["id"].startswith(("B", "G2")) or cell.get("n") in (30, 49):
        return FEE_HI
    return FEE_LO


# ---------------------------------------------------------------- 평가

def evaluate_cell(d: Data, cell: dict, cache: dict) -> dict:
    dec = decisions(d, cell, cache)
    if not dec:
        return {"error": "신호 없음"}
    start_dec = min(dec)
    i0 = d.days.searchsorted(start_dec) + 1
    if i0 >= len(d.days):
        return {"error": "체결일 없음"}
    start = d.days[i0]
    R = universe_frame(d, cell)
    nav, info = book(R, d.rf, dec, start, COST, fee_of(cell))
    bench = (1 + d.mkt.loc[start:]).cumprod()
    bench = bench / bench.iloc[0]
    return {"nav": nav, "bench": bench, **info, "start": start, "dec": dec}


def _vs_market(nav: pd.Series, bench: pd.Series, start: pd.Timestamp) -> tuple[float, float]:
    """(사슬 차이, 끊김 없는 연복리 차이) — score()와 같은 1년 구간."""
    starts = W.month_starts(nav.index, f"{start.year}-{start.month:02d}")
    wr, wb = W.window_returns(nav, starts), W.window_returns(bench, starts)
    return W.chain_mean(wr) - W.chain_mean(wb), W.continuous_cagr(nav, nav.index[0]) - W.continuous_cagr(bench, bench.index[0])


def sensitivity(d: Data, cell: dict, dec: dict, start: pd.Timestamp, mgap: dict[int, pd.DataFrame]) -> dict:
    """판정 #280 3번(시도 0, 발견 관문을 넘은 칸만): 하나라도 시장보다 못하면(사슬 차이 ≤ 0) 12차로 올리지 않는다.
    ① 어긋남 큰 달(든 산업의 달 파일 − 일 곱 > ±0.5%p)을 시장 수익으로 / 산업 수익을 달 파일 값으로(달 평균 비중 × 어긋남을 그달 끝에 더함)
    ② 비용 2배·3배, 1963년 전 체결만 비용 3배  ③ MOM·SMALL 다리에 연 1%·2% 안쪽 교체 비용."""
    R = universe_frame(d, cell)
    fee = fee_of(cell)
    bench = (1 + d.mkt.loc[start:]).cumprod()
    bench = bench / bench.iloc[0]
    out, big_n = {}, None

    def put(name, nav):
        cd, gd = _vs_market(nav, bench, start)
        out[name] = {"chain_diff": cd, "cagr_diff": gd, "ok": bool(cd > 0)}
    for m in SENS_MULT:
        put(f"비용 {m}배", book(R, d.rf, dec, start, COST * m, fee)[0])
    put("1963년 전 비용 3배", book(R, d.rf, dec, start, pd.Series(np.where(d.days < OLD_COST_END, COST * 3, COST), index=d.days), fee)[0])
    legs = [a for a in ("MOM", "SMALL") if a in R.columns]
    if legs:
        for x in LEG_FEE:
            put(f"MOM·SMALL 안쪽 교체 연 {x:.0%}", book(R, d.rf, dec, start, COST, fee, extra_fee={a: x for a in legs})[0])
    n = cell.get("n")
    if n in mgap:
        nav, info = book(R, d.rf, dec, start, COST, fee, weights=True)
        gp = mgap[n]
        cols = [c for c in info["weights"].columns if c in gp.columns]
        if cols:
            Wp = info["weights"][cols].shift(1).fillna(0.0)                      # 그날 수익을 받는 비중 = 전날 장 마감 비중
            key = [Wp.index.year, Wp.index.month]
            held = (Wp > 1e-9).groupby(key).any()
            avgw = Wp.groupby(key).mean()
            g2 = gp[cols].copy()
            g2.index = pd.MultiIndex.from_arrays([gp.index.year, gp.index.month])
            g2 = g2.reindex(held.index)
            big = ((g2.abs() > GAP_BAR) & held).any(axis=1)
            corr = (avgw * g2.fillna(0.0)).sum(axis=1)
            rr = nav.pct_change().fillna(0.0)
            rb = bench.reindex(nav.index).pct_change().fillna(0.0)
            ym = pd.MultiIndex.from_arrays([rr.index.year, rr.index.month])
            flag = big.reindex(ym).fillna(False).to_numpy(dtype=bool)
            put("어긋남 큰 달을 시장으로", nav.iloc[0] * (1 + rr.where(~flag, rb)).cumprod())
            mret = (1 + rr).groupby([rr.index.year, rr.index.month]).prod() - 1
            last = pd.Series(rr.index, index=rr.index).groupby([rr.index.year, rr.index.month]).max()
            fac = ((1 + mret + corr.reindex(mret.index).fillna(0.0)) / (1 + mret)).to_numpy()
            r2 = rr.copy()
            r2.loc[last.values] = (1 + rr.loc[last.values].to_numpy()) * fac - 1
            put("산업 수익을 달 파일로", nav.iloc[0] * (1 + r2).cumprod())
            big_n = int(big.sum())
    return {"변형": out, "어긋남 큰 달 수": big_n, "모두 시장보다 나음": bool(out) and all(v["ok"] for v in out.values())}


def score(cell: dict, r: dict) -> dict:
    nav, bench = r["nav"], r["bench"]
    first = f"{r['start'].year}-{r['start'].month:02d}"
    starts = W.month_starts(nav.index, first)
    wr, wb = W.window_returns(nav, starts), W.window_returns(bench, starts)
    blk = W.best_block(wr, wb)
    mid = nav.index[len(nav) // 2] if r["start"] > DISC_START else pd.Timestamp("1963-01-01")
    halves = []
    for a, b in ((nav.index[0], mid), (mid, nav.index[-1])):
        halves.append(W.continuous_cagr(nav, a, b) - W.continuous_cagr(bench, a, b))
    mr, mb = W.monthly_returns(nav, starts), W.monthly_returns(bench, starts)
    ex = (mr - mb).dropna()
    from quant.lab.metrics import excess_sharpe
    s = nav / nav.cummax() - 1
    trough = s.idxmin()
    peak = nav.loc[:trough].idxmax()
    return {"win": W.win_rate(wr, wb), "chain": W.chain_mean(wr), "chain_mkt": W.chain_mean(wb), "chain_diff": W.chain_mean(wr) - W.chain_mean(wb),
            "chain_diff_no_block": W.chain_mean(W.without_block(wr, blk)) - W.chain_mean(W.without_block(wb, blk)),
            "half1": halves[0], "half2": halves[1], "ex_sharpe_ann": excess_sharpe(nav, bench) * math.sqrt(252),
            "ex_t": float(ex.mean() / (ex.std() / math.sqrt(len(ex)))) if len(ex) > 2 and ex.std() > 0 else float("nan"),
            "cagr": W.continuous_cagr(nav, nav.index[0]), "cagr_mkt": W.continuous_cagr(bench, bench.index[0]),
            "mdd": float(s.min()), "mdd_peak": str(peak.date()), "mdd_trough": str(trough.date()),
            "turnover_per_year": r["turnover_per_year"], "switches_per_year": r["switches_per_year"], "avg_holdings": r["avg_holdings"],
            "start": str(r["start"].date()), "n_windows": int(len(wr)), "_ex_monthly": ex}


def gate_cells(rows: dict[str, dict], navs: dict[str, pd.Series], bench_all: pd.Series, cs: list[dict], n_trials: int = N_TRIALS,
               sens: dict | None = None) -> dict:
    """발견 관문 1~4 → 칸마다 통과 여부와 올릴 목록. sens(통과 칸의 민감도, 판정 #280 3번)는 나중에 promote_with()로 붙인다.
    266칸 전체 Romano-Wolf(판정 #280 4번)는 보고만 — 판정 기준은 가족별 그대로."""
    by_name = {c["name"]: c for c in cs}
    dsr = MT.program_dsr(navs, bench_all, n_trials)
    rw = {}
    for fam in FAMILY:
        names = [n for n in rows if by_name[n]["family"] == fam and "_ex_monthly" in rows[n]]
        if names:
            ex = pd.DataFrame({n: rows[n]["_ex_monthly"] for n in names})
            rw.update(MT.romano_wolf(ex, reps=2000, block=12.0, seed=SEED, alpha=FWER).to_dict("index"))
    every = [n for n in rows if "_ex_monthly" in rows[n]]
    rw_all = MT.romano_wolf(pd.DataFrame({n: rows[n]["_ex_monthly"] for n in every}), reps=2000, block=12.0, seed=SEED, alpha=FWER) if every else None
    out = {}
    for n, r in rows.items():
        if "error" in r:
            out[n] = {"pass": False, "why": r["error"]}
            continue
        c = by_name[n]
        g1 = bool(rw.get(n, {}).get("reject", False))
        g2 = bool((dsr.loc[n, "dsr"] if n in dsr.index else 0) >= DSR_BAR)
        g3 = bool(r["win"] >= WIN_BAR and r["chain_diff"] > 0 and r["chain_diff_no_block"] > 0 and r["half1"] > 0 and r["half2"] > 0)
        moved = r["switches_per_year"] >= MOVE_BAR if c["id"] in ("J1_HMM", "G1_MLIND", "G2_MLSTY") else True
        out[n] = {"rw": g1, "rw_p": rw.get(n, {}).get("p_adj"), "dsr": float(dsr.loc[n, "dsr"]) if n in dsr.index else None, "dsr_ok": g2,
                  "econ": g3, "moved": bool(moved), "pass": g1 and g2 and g3 and bool(moved),
                  "rw_all_p": (float(rw_all.loc[n, "p_adj"]) if rw_all is not None and n in rw_all.index else None)}
    rwa = {"통과 칸": sorted(n for n in every if bool(rw_all.loc[n, "reject"]))} if rw_all is not None else {"통과 칸": []}
    gate = {"cells": out, "promote": [], "dsr_var": dsr.attrs.get("trial_var"), "dsr_T": dsr.attrs.get("T"), "n_trials": n_trials,
            "rw_all": {**rwa, "수": len(rwa["통과 칸"]), "칸": len(every)}}
    return promote_with(gate, rows, cs, sens)


def promote_with(gate: dict, rows: dict, cs: list[dict], sens: dict | None) -> dict:
    """올릴 목록: 발견 관문 통과 (+ sens가 있으면 민감도 모두 시장보다 나음) → DSR 높은 순, 같으면 회전 낮은 순, 총 10·한 줄 3."""
    by_name = {c["name"]: c for c in cs}
    out = gate["cells"]

    def ok(n):
        return True if sens is None else bool(sens.get(n, {}).get("모두 시장보다 나음", False))
    for n in out:
        if sens is not None and out[n].get("pass"):
            out[n]["sens_ok"] = ok(n)
    passed = sorted([n for n in out if out[n].get("pass") and ok(n)], key=lambda n: (-(out[n]["dsr"] or 0), rows[n]["turnover_per_year"]))
    promote, per = [], {}
    for n in passed:
        cid = by_name[n]["id"]
        if len(promote) < MAX_PROMOTE and per.get(cid, 0) < MAX_PER_ID:
            promote.append(n)
            per[cid] = per.get(cid, 0) + 1
    gate["promote"] = promote
    return gate


# ---------------------------------------------------------------- 자료 관문(잠그기 전, 규칙 수익 없음)

def data_gates(raw: dict[str, pd.DataFrame], man: dict) -> dict:
    g = {}
    miss = [f for f in FILES if f not in raw]
    g["D1 파일"] = {"pass": not miss, "없는 파일": miss}
    if miss:
        g["pass"] = False
        return g
    d = build(raw)
    base = d.days[(d.days >= "1926-07-01") & (d.days <= DISC_END)]
    gaps = {}
    for name, f in {**{f"산업{n}": d.ind[n] for n in d.ind}, "스타일": d.style[STYLES[5]], "팩터": d.fac[FACTORS[3]]}.items():
        sub = f.loc[f.index >= "1927-07-01"]
        gaps[name] = int(sub.isna().all(axis=1).sum())
    g["D2 빈 날(1927-07~1999-12, 표 전체가 빈 날)"] = {"pass": all(v == 0 for v in gaps.values()), **gaps, "거래일": int(len(base))}
    st, ok = {}, []
    for n, gp in month_gap(raw, d).items():
        j = gp.abs().stack().dropna()
        st[f"산업{n}"] = {"중앙값": float(j.median()) if len(j) else None, "±0.5%p 안": float((j <= D3_WITHIN).mean()) if len(j) else 0.0,
                          "±0.1%p 안": float((j <= 0.001).mean()) if len(j) else 0.0, "99분위": float(j.quantile(0.99)) if len(j) else None,
                          "최대": float(j.max()) if len(j) else None, "비교한 칸": int(len(j))}
        ok.append(bool(len(j)) and st[f"산업{n}"]["중앙값"] <= D3_MEDIAN and st[f"산업{n}"]["±0.5%p 안"] >= D3_SHARE)
    g["D3 달 수익 = 일 수익 곱(판정 #280: 중앙값 ≤ 0.05%p, ±0.5%p 안 ≥ 99.5%)"] = {"pass": all(ok), **st}
    g["D4 판(SHA-256)"] = {"pass": all(man.get(f, {}).get("sha256") for f in FILES), "받은 날": sorted({man.get(f, {}).get("vintage") for f in FILES} - {None})}
    lt = leak_test(d)
    la = leak_test_all(d)
    every = bool(la["줄별"]) and all(v["same"] == 1.0 and v.get("빈 결정", 0) == 0 for v in la["줄별"].values())
    power = la["힘(빠른 규칙 모아서)"]
    g["D5 시점 규칙(미래 흔들기·하루 당기기)"] = {"pass": lt["same"] == 1.0 and lt["shifted_same"] < 1.0 and every and power is not None and power < 1.0,
                                           **lt, "모든 줄(판정 #280)": la}
    g["pass"] = all(v["pass"] for k, v in g.items() if isinstance(v, dict))
    return g


def month_gap(raw: dict[str, pd.DataFrame], d: Data) -> dict[int, pd.DataFrame]:
    """산업 n마다 (달 파일 수익 − 일 수익 곱), 이름표 = 달력 달 끝. D3 관문과 민감도(판정 #280 3번 ①)에 쓴다."""
    from quant.ingest.french import wide
    out = {}
    for n in (10, 17, 30, 49):
        mw = wide(raw[f"{n}_Industry_Portfolios"], VW_M, freq="M")
        mw.columns = [str(c).strip() for c in mw.columns]
        mw = mw.loc[:DISC_END]
        dm = monthly(d.ind[n])
        dm.index = dm.index + pd.offsets.MonthEnd(0)
        out[n] = mw - dm.reindex(mw.index)
    return out


def leak_test(d: Data, n: int = 30, seed: int = 274) -> dict:
    """A1(12-1)·B2 신호가 d 뒤 수익을 아무렇게나 바꿔도 같은가. 일부러 하루 당긴 판(d+1 수익까지 씀)은 달라져야 한다."""
    rng = np.random.default_rng(seed)
    me = d.days[month_ends(d.days)]
    me = me[(me > "1930-01-01") & (me < "1999-01-01")]
    pick = rng.choice(len(me), size=min(n, len(me)), replace=False)
    c1 = {"id": "A1_IMOM", "n": 17, "L": "12-1", "k": 3, "buf": 0}
    c2 = {"id": "B2_FTSM", "factors": 3, "L": 6, "wt": "eq"}
    same = shifted = 0
    for p in pick:
        t = me[p]
        base = (monthly_rule(d, c1).get(t), monthly_rule(d, c2).get(t))
        d2 = perturb_after(d, t, rng)
        new = (monthly_rule(d2, c1).get(t), monthly_rule(d2, c2).get(t))
        same += base == new
        d3 = perturb_after(d, t - pd.Timedelta(days=400), rng)              # 신호가 보는 기간(최근 13개월)을 흔들면 달라져야(검사에 힘이 있나)
        shifted += (monthly_rule(d3, c1).get(t), monthly_rule(d3, c2).get(t)) == base
    return {"표본": int(len(pick)), "same": same / len(pick), "shifted_same": shifted / len(pick)}


def perturb_after(d: Data, t: pd.Timestamp, rng) -> Data:
    """t 뒤 값을 아무렇게나 바꾼 자료. 금리·BE/ME(쓸 수 있는 날 기준)도 흔든다(판정 #280 2번 — ML·HTV가 쓴다).
    열마다 다른 수(−3~3배, 음수 포함)를 곱한다(판정 #287 4번): 표 전체에 한 수를 곱하면 순위로 고르는 규칙은 그 수가 양수일 때 순위가 안 바뀌어
    누수가 있어도 못 잡는다."""
    def f(x):
        y = x.copy()
        m = y.index > t
        if isinstance(y, pd.DataFrame):
            y.loc[m] = y.loc[m].to_numpy() * rng.uniform(-3, 3, size=y.shape[1])
        else:
            y.loc[m] = y.loc[m] * rng.uniform(-3, 3)
        return y
    mkt = f(d.mkt)
    ind = {k: f(v) for k, v in d.ind.items()}
    style, fac = f(d.style), f(d.fac)
    rf = f(d.rf)
    bm = {k: f(v) for k, v in d.bm.items()}
    return Data(d.days, mkt, rf, ind, bm, style, fac, d.vintage)


def leak_cells() -> dict[str, dict]:
    """id마다 대표 한 칸(설계 순서의 첫 칸, G1은 산업 17 — 산업 49와 같은 코드 길)."""
    rep_ = {}
    for c in cells():
        if c["id"] == "G1_MLIND" and c["n"] != 17:
            continue
        rep_.setdefault(c["id"], {k: v for k, v in c.items() if k not in ("name", "family", "hash")})
    return rep_


def _snap(d: Data, cell: dict, t: pd.Timestamp):
    """t까지의 결정. ML(G1·G2)은 네 모델(릿지·부스팅·신경망·평균)의 예측 전부. 캐시는 매번 새로(흔든 자료의 학습을 섞지 않는다)."""
    c = {**cell, "_until": t}
    if cell["id"] in ML_FIRST:
        p = _ml_predict_all(d, c)
        return {k: v[v.index.get_level_values(0) <= t] for k, v in p.items()}
    return {k: v for k, v in decisions(d, c, {}).items() if k <= t}


def _upto(snap, t: pd.Timestamp):
    if snap and isinstance(next(iter(snap.values())), pd.Series):
        return {k: v[v.index.get_level_values(0) <= t] for k, v in snap.items()}
    return {k: v for k, v in snap.items() if k <= t}


def _same(a, b) -> bool:
    if set(a) != set(b):
        return False
    for k in a:
        x, y = a[k], b[k]
        if isinstance(x, pd.Series):
            if not x.index.equals(y.index) or not np.allclose(x.to_numpy(float), y.to_numpy(float), rtol=1e-9, atol=1e-12, equal_nan=True):
                return False
        elif set(x) != set(y) or any(abs(x[z] - y[z]) > 1e-12 for z in x):
            return False
    return True


def _size(snap) -> int:
    if snap and isinstance(next(iter(snap.values())), pd.Series):
        return int(max(len(v) for v in snap.values()))
    return len(snap)


def leak_test_all(d: Data, fast: int = LEAK_FAST, slow: int = LEAK_SLOW, seed: int = 280, ids: tuple | None = None) -> dict:
    """판정 #280 2번: 모든 줄(id)의 대표 칸에서 't 뒤를 아무렇게나 바꿔도 t까지의 결정(ML은 예측 전부)이 같나'.
    빠른 규칙은 '13개월 앞부터 흔들면 달라지나'(검사에 힘이 있나)도 같이 센다. ML·HMM은 날 수를 줄이고 t 뒤 해는 돌지 않는다."""
    rng = np.random.default_rng(seed)
    me = d.days[month_ends(d.days)]
    out, power_n, power_same = {}, 0, 0
    for cid, cell in leak_cells().items():
        if ids is not None and cid not in ids:
            continue
        lo = max(cell_start(cell), DISC_START) + pd.DateOffset(years=3)
        cand = me[(me >= lo) & (me <= DISC_END - pd.DateOffset(months=1))]
        if not len(cand):
            out[cid] = {"표본": 0, "same": None, "빈 결정": 0}
            continue
        if cid in SLOW_IDS:
            ts = [cand[int(q * (len(cand) - 1))] for q in np.linspace(0.15, 0.55, slow)]
        else:
            ts = sorted(cand[rng.choice(len(cand), size=min(fast, len(cand)), replace=False)])
        base = _snap(d, cell, max(ts))
        same, shifted, empty = 0, 0, 0
        for t in ts:
            b = _upto(base, t)
            empty += _size(b) == 0
            same += _same(b, _snap(perturb_after(d, t, rng), cell, t))
            if cid not in SLOW_IDS:
                hit = _same(b, _snap(perturb_after(d, t - pd.Timedelta(days=400), rng), cell, t))
                shifted += hit
                power_n += 1
                power_same += hit
        out[cid] = {"표본": len(ts), "same": same / len(ts), "빈 결정": empty, **({} if cid in SLOW_IDS else {"shifted_same": shifted / len(ts)})}
    return {"줄별": out, "힘(빠른 규칙 모아서)": power_same / power_n if power_n else None}


# ---------------------------------------------------------------- 보고

def pct(v, n=1):
    return "—" if v is None or v != v else f"{v * 100:.{n}f}%"


def pp(v, n=2):
    return "—" if v is None or v != v else f"{v * 100:+.{n}f}%p"


def table(meta: dict, gates: dict, rows: dict | None = None, gate: dict | None = None, cs: list[dict] | None = None) -> str:
    md = []
    if meta.get("rerun"):                                                  # 판정 #280 5번: 다시 잰 이유를 첫 줄에
        md += [f"다시 잼({meta['rerun']['run_no']}번째): {meta['rerun']['reason']} · 누적 시도 {meta.get('n_trials')}", ""]
    md += [f"# 실험실 11차(설계 #{PLAN_ISSUE}) — 대량 탐색 1라운드, 발견(미국 1927-07~1999-12)", "",
          f"코드 {meta.get('code_version')} · 누적 시도 {meta.get('n_trials')} · 칸 {meta.get('cells')} · 칸 목록 해시 {meta.get('cells_hash')} · 비용 편도 {COST:.2%} · 보수 연 {FEE_LO:.1%}/{FEE_HI:.1%}", "",
          "## 자료 관문(잠그기 전, 규칙 수익 없음)", ""]
    for k, v in gates.items():
        if isinstance(v, dict):
            md.append(f"- {k} {'통과' if v.get('pass') else '미달'}: {json.dumps({x: y for x, y in v.items() if x != 'pass'}, ensure_ascii=False, default=str)}")
    if rows is None:
        md += ["", "규칙 수익 계산 없음(관문만 또는 관문 미달 — 잠그지 않음)."]
        return "\n".join(md) + "\n"
    by = {c["name"]: c for c in cs}
    md += ["", f"## 문턱(참고): {json.dumps(MT.threshold_table(), ensure_ascii=False)}", "",
           "## 가족별 요약", "", "| 가족 | 칸 | 오류 | RW 통과 | DSR≥0.5 | 경제 크기 | 모두 통과 | 사슬 차이 중앙값 | 최고 칸 사슬 차이 |", "|---|---|---|---|---|---|---|---|---|"]
    for fam, nm in FAMILY.items():
        ns = [n for n in rows if by[n]["family"] == fam]
        ok = [n for n in ns if "error" not in rows[n]]
        g = gate["cells"]
        diffs = [rows[n]["chain_diff"] for n in ok]
        md.append(f"| {fam} {nm} | {len(ns)} | {len(ns) - len(ok)} | {sum(g[n].get('rw', False) for n in ns)} | {sum(g[n].get('dsr_ok', False) for n in ns)} | "
                  f"{sum(g[n].get('econ', False) for n in ns)} | {sum(g[n]['pass'] for n in ns)} | {pp(float(np.median(diffs)) if diffs else None)} | {pp(max(diffs) if diffs else None)} |")
    top = sorted([n for n in rows if "error" not in rows[n]], key=lambda n: -(gate["cells"][n].get("dsr") or 0))[:25]
    md += ["", "## DSR 상위 25칸", "", "| 칸 | 시작 | 이긴 비율 | 사슬 차이 | 블록 뺀 | 앞 절반 | 뒤 절반 | 초과 샤프 | t | DSR | RW p | 회전/년 | 낙폭(날) | 통과 |", "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for n in top:
        r, g = rows[n], gate["cells"][n]
        rwp = "—" if g["rw_p"] is None or g["rw_p"] != g["rw_p"] else format(g["rw_p"], ".2f")
        md.append(f"| {n} | {r['start']} | {pct(r['win'], 0)} | {pp(r['chain_diff'])} | {pp(r['chain_diff_no_block'])} | {pp(r['half1'])} | {pp(r['half2'])} | "
                  f"{r['ex_sharpe_ann']:.2f} | {r['ex_t']:.1f} | {g['dsr']:.2f} | {rwp} | {r['turnover_per_year']:.1f} | "
                  f"{pct(r['mdd'], 0)}({r['mdd_trough']}) | {'○' if g['pass'] else '×'} |")
    ra = gate.get("rw_all") or {}
    md += ["", f"## 266칸 전체 Romano-Wolf(판정 #280 4번, 보고만): {ra.get('수', 0)}/{ra.get('칸', 0)}칸 통과" +
           (" — " + ", ".join(ra.get("통과 칸", [])[:20]) if ra.get("통과 칸") else "")]
    sens = gate.get("sens") or {}
    if sens:
        allk = list(dict.fromkeys(k for v in sens.values() for k in v["변형"]))
        md += ["", "## 발견 관문을 넘은 칸의 민감도(판정 #280 3번 — 하나라도 시장보다 못하면 안 올림, 사슬 차이)", "",
               "| 칸 | " + " | ".join(allk) + " | 어긋남 큰 달 | 모두 나음 |", "|---|" + "---|" * (len(allk) + 2)]
        for n, v in sens.items():
            cells_ = [pp(v["변형"][k]["chain_diff"]) if k in v["변형"] else "—" for k in allk]
            big_ = "—" if v.get("어긋남 큰 달 수") is None else v["어긋남 큰 달 수"]
            md.append(f"| {n} | " + " | ".join(cells_) + f" | {big_} | {'○' if v.get('모두 시장보다 나음') else '×'}" +
                      (f" ({v['오류']})" if v.get("오류") else "") + " |")
    by_id = {c["name"]: c["id"] for c in cs}
    md += ["", "## 12차 확인으로 올리는 칸", ""] + ([f"- {n}" + (f" — 이미 알려진 효과: {KNOWN[by_id[n]]}" if by_id[n] in KNOWN else "") for n in gate["promote"]]
                                                   or ["- 없음(발견 관문 + 민감도를 모두 넘은 칸이 없다)"])
    return "\n".join(md) + "\n"


def plain(v):
    if isinstance(v, dict):
        return {str(k): plain(x) for k, x in v.items() if not str(k).startswith("_")}
    if isinstance(v, (list, tuple)):
        return [plain(x) for x in v]
    if isinstance(v, (np.floating, float)):
        f = float(v)
        return None if f != f or math.isinf(f) else f
    if isinstance(v, np.integer):
        return int(v)
    if isinstance(v, np.bool_):
        return bool(v)
    if isinstance(v, pd.Timestamp):
        return str(v.date())
    return v


# ---------------------------------------------------------------- 실행

def lock_count(conn) -> int:
    """지금까지 R11을 잠근 횟수(다시 잴 때 N을 늘린다 — 판정 #280 5번)."""
    if conn is None or not hasattr(conn, "cursor"):
        return 0
    from quant.kr.oneshot import LOCK
    with conn.cursor() as cur:
        cur.execute("select count(*) from experiments where strategy = %s", (KEY + LOCK,))
        return int(cur.fetchone()[0])


def load_raw(store) -> tuple[dict, dict]:
    from quant.ingest import french as F
    man = store.get_json("ff/manifest.json", {}) or {}
    raw = {f: x for f in FILES if (x := F.load(store, f)) is not None}
    return raw, man


def run(conn, store, *, ids: set[str], sha: str, out, log=print) -> int:
    """lab-kr에서 부른다. R11_GATES: 자료 관문만(잠금 없음). R11: 관문 → 칸 목록 저장 → 잠금 → 266칸 → 관문 판정 → 기록."""
    from quant.kr import oneshot
    from quant.kr.run import fresh_conn
    if "R11_DIAG" in ids:                                                  # 판정 #287 1~4번(시도 0, 잠금 없음)
        from . import round11_diag
        return round11_diag.run(store, sha=sha, out=out, log=log)
    t0 = time.time()
    raw, man = load_raw(store)
    cs = cells()
    meta = {"plan_issue": PLAN_ISSUE, "round": 11, "code_version": sha, "n_trials": PREV_TRIALS, "cells": len(cs), "cells_hash": cells_hash(cs)}
    reason = os.environ.get("R11_RERUN") or None
    if "R11" in ids and oneshot.taken(conn, KEY) and not reason:
        raise SystemExit(f"{KEY}: 이미 잠겨 있다 — 한 번만 잰다")
    g = data_gates(raw, man)
    log("자료 관문: " + ("통과" if g["pass"] else "미달") + " " + " ".join(f"{k.split()[0]}={'○' if v['pass'] else '×'}" for k, v in g.items() if isinstance(v, dict)))
    if not g["pass"] or "R11" not in ids:
        md = table(meta, g)
        (out / "r11.md").write_text(md)
        (out / "r11.json").write_text(json.dumps(plain({"meta": meta, "gates": g}), ensure_ascii=False, indent=1, default=str))
        print(md)
        return 0 if (g["pass"] or "R11" not in ids) else 1
    if store is not None:
        store.put_json("lab/r11/cells.json", {"hash": meta["cells_hash"], "plan": PLAN_ISSUE, "cells": cs})
    conn = fresh_conn(conn)
    before = lock_count(conn)
    oneshot.acquire(conn, KEY, plan=PLAN_ISSUE, period=PERIOD, sha=sha, data_version=f"cells:{meta['cells_hash']}", reason=reason)   # 칸 목록을 먼저 적고 잠근다
    n_trials = PREV_TRIALS + ROUND_TRIALS * (before + 1)                  # 다시 재면 그만큼 N이 는다(판정 #280 5번)
    meta["n_trials"] = n_trials
    if reason:
        meta["rerun"] = {"reason": reason, "run_no": before + 1}
    d = build(raw)
    d.vintage = {f: man.get(f, {}).get("sha256") for f in FILES}
    mgap = month_gap(raw, d)
    rows, navs, cache, decs = {}, {}, {}, {}
    for i, c in enumerate(cs):
        try:
            r = evaluate_cell(d, c, cache)
            if "error" in r:
                rows[c["name"]] = r
            else:
                rows[c["name"]] = score(c, r)
                navs[c["name"]] = r["nav"]
                decs[c["name"]] = (r["dec"], r["start"])
        except Exception as e:  # noqa: BLE001 — 오류 난 칸도 센다
            rows[c["name"]] = {"error": f"{type(e).__name__}: {str(e)[:120]}"}
        if (i + 1) % 20 == 0:
            log(f"{i + 1}/{len(cs)}칸 ({time.time() - t0:.0f}초)")
    bench_all = (1 + d.mkt.loc[DISC_START:]).cumprod()
    gate = gate_cells(rows, navs, bench_all, cs, n_trials)
    by = {c["name"]: c for c in cs}
    sens = {}
    for n, g_ in gate["cells"].items():                                    # 발견 관문을 넘은 칸만 민감도(판정 #280 3번, 시도 0)
        if g_.get("pass"):
            try:
                sens[n] = sensitivity(d, by[n], *decs[n], mgap)
            except Exception as e:  # noqa: BLE001 — 못 재면 올리지 않는다
                sens[n] = {"변형": {}, "오류": f"{type(e).__name__}: {str(e)[:120]}", "모두 시장보다 나음": False}
    gate = promote_with(gate, rows, cs, sens)
    gate["sens"] = sens
    log(f"발견 관문 통과 {sum(1 for v in gate['cells'].values() if v.get('pass'))}칸 · 민감도까지 {len(gate['promote'])}칸 올림 · 266칸 전체 RW {gate['rw_all']['수']}칸")
    if store is not None:
        store.put_json("lab/r11/promote.json", {"plan": PLAN_ISSUE, "cells_hash": meta["cells_hash"], "promote": [
            {"name": n, "cell": next(c for c in cs if c["name"] == n), "vintage": d.vintage} for n in gate["promote"]]})
    conn = fresh_conn(conn)
    if conn is not None:
        from quant.lab.registry import DbRegistry, Experiment
        reg = DbRegistry(conn)
        for n, r in rows.items():
            m = {k: v for k, v in r.items() if not k.startswith("_")} | {"gate": gate["cells"].get(n), "n_trials": n_trials, "domain": "discovery",
                                                                        "family": by[n]["family"], "hash": by[n]["hash"],
                                                                        "sens": plain(gate["sens"].get(n)) if n in gate["sens"] else None}
            reg.add(Experiment(f"R11_{n}", by[n]["id"], {"plan": PLAN_ISSUE, "round": 11, "cell": {k: v for k, v in by[n].items() if k not in ("name",)}},
                               PERIOD, "ff:" + ",".join(sorted({man.get(f, {}).get("vintage") or "" for f in FILES})), sha, plain(m), False))
        conn.commit()
    meta["elapsed_s"] = round(time.time() - t0)
    md = table(meta, g, rows, gate, cs)
    (out / "r11.md").write_text(md)
    (out / "r11.json").write_text(json.dumps(plain({"meta": meta, "gates": g, "gate": gate, "rows": rows}), ensure_ascii=False, indent=1, default=str))
    print(md)
    return 0
