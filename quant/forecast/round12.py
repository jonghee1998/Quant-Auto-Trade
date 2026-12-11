"""실험실 12차(설계 #290): 미국 주식 ↔ 국채 ↔ 현금 — 밸류에이션·금리·신용·물가·추세 신호(C1~C10)와 ML·DL(G3). 발견만(1927-01~1999-12).

실행: lab-kr `mode=run ids=R12_GATES`(자료 관문만, 잠금 없음, 시도 0) → `ids=R12`(관문 → 구조 점검(수익 안 봄) → 칸 목록·해시 저장 → 잠금 → 1회
→ 발견 관문 자동 판정). 다시 재기는 사람이 `R12_RERUN`에 이유를 적을 때만이고, 그때 N이 는다.

자료(모두 R2, 받는 코드는 quant/ingest/longrun.py·french.py):
- 실러 `longrun/ie_data`: P(그 달 평균 가격)·D·E·CPI. 실러가 계산한 CAPE·BOND_TR 열은 **신호에도 수익에도 쓰지 않는다**(보간된 미래 값) — 관문 맞춰 보기에만.
- FRED `longrun/fred_AAA·BAA·TB3MS·GS10`(월평균 %, 기준일 + 45일 발표로 저장).
- 켄 프렌치 `ff/F-F_Research_Data_Factors_daily`(Mkt−RF, RF): 주식·현금 수익과 추세 신호.
- 2000-01-01 이후 줄은 읽을 때 자르고, 남아 있으면 `DiscoveryCut`.

'알려진 날'(신호에만, 설계 그대로 — 실러의 달 값은 앞뒤를 이어 그은 보간이라 미래 값이 섞여 있다):
- 이익·배당: 1926년 전은 12월 값만, 다음 해 6월 말부터. 1926년부터는 분기 끝 달(3·6·9·12월) 값만, 분기 끝에서 4개월 뒤 달말부터.
- CPI: 1913년 전은 12월 값만, 다음 해 2월 말부터. 1913년부터 1개월 늦춤(o 달 값은 o+1 달 말부터).
- FRED 월 금리: 기준일 + 45일이 지난 첫 달말 = 다음 달 말부터. 장기금리 = 1953-03까지 AAA, 1953-04부터 GS10(실러 장기금리 열은 안 씀).
- 실러 P(그 달 평균)는 그 달 말에, 켄 프렌치 일 수익은 그날 안다.

장부: 달 마지막 거래일(d) 신호 → d+1 종가 체결 → d+2부터 수익(round11.book, 다리별 보수: 주식 연 0.10%, 국채 연 0.15%, 현금 0).
국채 = 월평균 금리로 만든 액면 채권(1953-04 구간까지 AAA 20년, 그 뒤 GS10 10년)의 달 수익 R(o)(달 o−1 평균 → 달 o 평균).
결정 뒤 첫 평균 구간부터 받는다: k 달에 든 국채는 R(k+1)을 그 달 거래일에 고르게 받는다. 그래서 1999-12 보유분에는 2000-01 평균이 필요하다
→ **장부는 1999-11-30에서 끝낸다(시장도 같이)**. 비용은 바뀐 비중 1당 편도 1975-05 전 0.50%, 그 뒤 0.10%. 시장 기준선에는 비용 0.
"""
from __future__ import annotations

import hashlib
import itertools
import json
import math
import os
import time
from bisect import bisect_right, insort
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from quant.lab import multitest as MT
from quant.lab import windows as W
from quant.lab.attribution import ols_hac

from . import round11 as R11

PLAN_ISSUE = 290
PREV_TRIALS = 641
ROUND_TRIALS = 84
KEY = "R12"
PERIOD = "dev"
DISC_START = pd.Timestamp("1927-01-01")
DISC_END = pd.Timestamp("1999-12-31")
EVAL_END = pd.Timestamp("1999-11-30")                 # 국채 다리가 다음 달 평균을 쓰므로(위 설명)
FIXED_END = pd.Timestamp("1975-05-01")                # 미국 위탁 수수료 고정 끝
COST_OLD, COST_NEW = 0.005, 0.001
FEE_EQ, FEE_BOND = 0.001, 0.0015
MIN_HIST = 120                                        # 확장 창 백분위의 최소 달 수
G3_FIRST = pd.Timestamp("1947-01-01")
HALF = pd.Timestamp("1963-01-01")
GD = (pd.Timestamp("1929-09-01"), pd.Timestamp("1932-06-30"))
GD_STARTS = (pd.Timestamp("1928-10-01"), pd.Timestamp("1932-06-30"))   # 1년 구간이 대공황과 겹치는 시작 달
STRUCT_BAR, WIN_BAR, DSR_BAR, FWER, ALPHA_BAR, BREAKEVEN_BAR, MOVE_BAR = 0.60, 0.55, 0.50, 0.10, 0.01, 0.005, 0.5
MAX_PROMOTE, MAX_PER_ID, NO_PROMOTE = 6, 2, ("C6_TREND",)
SEED = 20261203
FAMILY = {"C": "밸류에이션·금리·신용·물가·추세", "G": "ML·DL"}
FRED = ["AAA", "BAA", "TB3MS", "GS10"]
KF = "F-F_Research_Data_Factors_daily"
LONG_SWITCH = pd.Period("1953-04", "M")               # 이 달부터 장기금리 = GS10
FEATS = ["logCAPE", "ECY", "DY", "FED", "SPREAD", "SPREAD_CH6", "TERM", "INFL12", "SHORT",
         "EQ1", "EQ3", "EQ6", "EQ12", "EQVOL3", "BD1", "BD6", "BD12"]
MODELS = ("ridge", "hgb", "mlp", "cnn", "avg")


class DiscoveryCut(RuntimeError):
    """발견 코드가 2000-01-01 이후 자료를 읽으려 했다."""


# ---------------------------------------------------------------- 칸(84)

def cells() -> list[dict]:
    out = []
    P = itertools.product

    def add(id_, **p):
        out.append({"id": id_, **p})
    for q, dest, amt in P((0.80, 0.90, 0.95), ("cash", "bond"), (0.5, 1.0)):
        add("C1_CAPE", q=q, dest=dest, amt=amt)
    for q, dest, amt in P((0.80, 0.90), ("cash", "bond"), (0.5, 1.0)):
        add("C2_DY", q=q, dest=dest, amt=amt)
    for p, dest, amt in P((0.10, 0.20), ("cash", "bond"), (0.5, 1.0)):
        add("C3_ECY", p=p, dest=dest, amt=amt)
    for p, amt in P((0.10, 0.20, 0.30), (0.5, 1.0)):
        add("C4_FED", p=p, dest="bond", amt=amt)
    for q, trend, dest in P((0.50, 0.70, 0.90), ("ma10", "r12"), ("cash", "bond")):
        add("C5_VT", q=q, trend=trend, dest=dest, amt=1.0)
    for trend, dest in P(("ma10", "r12"), ("cash", "bond")):
        add("C6_TREND", trend=trend, dest=dest, amt=1.0)
    for q, dest, amt in P((0.80, 0.90), ("cash", "bond"), (0.5, 1.0)):
        add("C7_CRED", q=q, dest=dest, amt=amt)
    for rule, dest, amt in P(("lt0", "p10"), ("cash", "bond"), (0.5, 1.0)):
        add("C8_TERM", rule=rule, dest=dest, amt=amt)
    for q, amt in P((0.80, 0.90), (0.5, 1.0)):
        add("C9_INFL", q=q, dest="cash", amt=amt)
    for m, dest in P((2, 3), ("cash", "bond")):
        add("C10_VOTE", m=m, dest=dest, amt=1.0)
    for model, th in P(MODELS, (0.0, -0.005)):
        add("G3_MLTIME", model=model, th=th)
    for c in out:
        c["name"] = c["id"] + "|" + "|".join(f"{k}={v}" for k, v in c.items() if k not in ("id", "name"))
        c["family"] = c["id"][0]
        c["hash"] = hashlib.sha256(json.dumps({k: v for k, v in c.items() if k != "hash"}, sort_keys=True, default=str).encode()).hexdigest()[:16]
    return out


def cells_hash(cs: list[dict]) -> str:
    return hashlib.sha256("".join(c["hash"] for c in cs).encode()).hexdigest()[:16]


# ---------------------------------------------------------------- 자료(여기서 자른다)

def assert_cut(*frames) -> None:
    for f in frames:
        if f is not None and len(f) and pd.Timestamp(f.index.max()) > DISC_END:
            raise DiscoveryCut(f"{DISC_END.date()} 뒤 자료가 들어왔다({pd.Timestamp(f.index.max()).date()})")


@dataclass
class Data:
    days: pd.DatetimeIndex
    mkt: pd.Series            # 일 시장 수익(Mkt−RF + RF)
    rf: pd.Series             # 일 현금 수익
    sh: pd.DataFrame          # 달(이름표 = 그 달 1일) × P·D·E·CPI(+ 관문용 CAPE·BOND_TR)
    fred: pd.DataFrame        # 달(그 달 1일) × AAA·BAA·TB3MS·GS10(%)
    rel: pd.DataFrame         # FRED 발표일(관문 Z3)
    vintage: dict = field(default_factory=dict)

    def check(self) -> None:
        assert_cut(self.mkt, self.rf, self.sh, self.fred)


def load_raw(store) -> tuple[dict, dict]:
    from quant.ingest import french as F
    from quant.ingest import longrun as L
    raw = {"shiller": L.load(store, "ie_data"), KF: F.load(store, KF), **{f"fred_{s}": L.load(store, f"fred_{s}") for s in FRED}}
    man = {"longrun": store.get_json("longrun/manifest.json", {}) or {}, "ff": store.get_json("ff/manifest.json", {}) or {}}
    return raw, man


def build(raw: dict) -> Data:
    sh = raw["shiller"]
    sh = sh[pd.to_datetime(sh["date"]) <= DISC_END]
    sh = sh.pivot_table(index="date", columns="series", values="value", aggfunc="last").sort_index()
    sh.index = pd.DatetimeIndex(sh.index)
    vals, rels = {}, {}
    for s in FRED:
        f = raw[f"fred_{s}"]
        f = f[pd.to_datetime(f["date"]) <= DISC_END].set_index("date").sort_index()
        f.index = pd.DatetimeIndex(f.index)
        vals[s], rels[s] = f["value"], pd.to_datetime(f["release_date"])
    fred = pd.DataFrame(vals).sort_index()
    rel = pd.DataFrame(rels).sort_index()
    kf = R11.load_daily(raw[KF], None, end=DISC_END)
    days = pd.DatetimeIndex(kf.index)
    rf = kf["RF"]
    d = Data(days, kf["Mkt-RF"] + rf, rf, sh, fred, rel)
    d.check()
    return d


# ---------------------------------------------------------------- '알려진 날'

def per(ts) -> pd.Period:
    return pd.Period(ts, "M")


def known_table(d: Data) -> dict[str, pd.DataFrame]:
    """시리즈마다 (o 관측 달, v 값, k 아는 달) — k 달 말 결정부터 쓴다. o 오름차순이고 k도 줄지 않는다."""
    out = {}

    def tab(s: pd.Series, keep, know) -> pd.DataFrame:
        s = s.dropna()
        o = pd.PeriodIndex(s.index, freq="M")
        m = np.array([keep(x) for x in o], dtype=bool)
        o, v = o[m], s.to_numpy(float)[m]
        k = pd.PeriodIndex([know(x) for x in o], freq="M")
        t = pd.DataFrame({"o": o, "v": v, "k": k})
        assert t["k"].is_monotonic_increasing, "아는 달이 거꾸로 간다"
        return t.reset_index(drop=True)
    sh = d.sh
    for c in ("E", "D"):
        out[c] = tab(sh[c], lambda x: (x.month == 12) if x.year < 1926 else (x.month in (3, 6, 9, 12)),
                     lambda x: pd.Period(year=x.year + 1, month=6, freq="M") if x.year < 1926 else x + 4)
    out["CPI"] = tab(sh["CPI"], lambda x: (x.month == 12) if x.year < 1913 else True,
                     lambda x: pd.Period(year=x.year + 1, month=2, freq="M") if x.year < 1913 else x + 1)
    out["P"] = tab(sh["P"], lambda x: True, lambda x: x)
    fr = d.fred
    long_ = pd.concat([fr["AAA"][pd.PeriodIndex(fr.index, freq="M") < LONG_SWITCH], fr["GS10"][pd.PeriodIndex(fr.index, freq="M") >= LONG_SWITCH]]).sort_index()
    out["LONG"] = tab(long_, lambda x: True, lambda x: x + 1)
    out["SPREAD"] = tab(fr["BAA"] - fr["AAA"], lambda x: True, lambda x: x + 1)
    out["TB3MS"] = tab(fr["TB3MS"], lambda x: True, lambda x: x + 1)
    return out


class Known:
    """한 시리즈의 '그 달 말에 알던 값'. T(Period) 기준."""

    def __init__(self, t: pd.DataFrame):
        self.o = np.array([x.ordinal for x in t["o"]])
        self.k = np.array([x.ordinal for x in t["k"]])
        self.v = t["v"].to_numpy(float)

    def n_known(self, T: int) -> int:
        return int(np.searchsorted(self.k, T, side="right"))

    def latest(self, T: int) -> tuple[float, int] | tuple[None, None]:
        n = self.n_known(T)
        return (self.v[n - 1], int(self.o[n - 1])) if n else (None, None)

    def asof(self, o: int, T: int) -> float | None:
        """T에 알던 값 가운데 관측 달 ≤ o인 마지막 값."""
        n = self.n_known(T)
        j = int(np.searchsorted(self.o[:n], o, side="right")) - 1
        return self.v[j] if j >= 0 else None


def cape_at(E: "Known", C: "Known", T: int, P, cref) -> float:
    """T 달 말 CAPE = 실러 가격 ÷ (그때 알던 이익을 달마다 이어 채운 지난 120달, 각 이익을 그 관측 달 CPI로 실질화해 최신 알던 CPI 값으로) 평균."""
    if P is None or cref is None:
        return np.nan
    nE, nC = E.n_known(T), C.n_known(T)
    if not nE or not nC:
        return np.nan
    j = np.searchsorted(E.o[:nE], np.arange(T - 119, T + 1), side="right") - 1
    if (j < 0).any():
        return np.nan
    jc = np.searchsorted(C.o[:nC], E.o[j], side="right") - 1
    if (jc < 0).any():
        return np.nan
    c = C.v[jc]
    if (c <= 0).any():
        return np.nan
    avg = float(np.mean(E.v[j] * cref / c))
    return P / avg if avg > 0 else np.nan


def expanding_pct(x: pd.Series, min_periods: int = MIN_HIST) -> pd.Series:
    """그 달까지(그 달 포함) 값 가운데 지금 값 이하의 비율. 값이 min_periods개 모이기 전은 빈 값."""
    hist, out = [], []
    for v in x.to_numpy(float):
        if v != v:
            out.append(np.nan)
            continue
        insort(hist, v)
        out.append(bisect_right(hist, v) / len(hist) if len(hist) >= min_periods else np.nan)
    return pd.Series(out, index=x.index)


def month_level(d: Data) -> tuple[pd.Series, pd.Series, pd.Series]:
    """켄 프렌치 달말 시장 수준(누적), 달 시장 수익, 달 현금 수익 — 이름표 Period."""
    lev = (1 + d.mkt).cumprod()
    me = d.days[R11.month_ends(d.days)]
    L = pd.Series(lev.loc[me].to_numpy(), index=pd.PeriodIndex(me, freq="M"))
    eq = (1 + d.mkt).groupby(d.days.to_period("M")).prod() - 1
    cash = (1 + d.rf).groupby(d.days.to_period("M")).prod() - 1
    return L, eq, cash


def par_return(y: pd.Series, years: float) -> pd.Series:
    """월평균 금리 y(%)의 액면 채권: 달 o−1 평균 금리로 산 만기 years년 채권을 달 o 평균 금리로 다시 값매김 + 쿠폰 한 달."""
    y = y / 100.0
    y0 = y.shift(1)
    m = years - 1 / 12
    disc = (1 + y / 2) ** (-2 * m)
    price = (y0 / y) * (1 - disc) + disc
    return price - 1 + y0 / 12


def bond_monthly(fred: pd.DataFrame) -> pd.Series:
    """R(o)(Period): 1953-04 구간까지 AAA 20년, 1953-05부터 GS10 10년."""
    a = par_return(fred["AAA"], 20)
    g = par_return(fred["GS10"], 10)
    o = pd.PeriodIndex(fred.index, freq="M")
    r = pd.Series(np.where(o <= LONG_SWITCH, a.to_numpy(), g.to_numpy()), index=o)
    return r.dropna()


def assets(d: Data) -> pd.DataFrame:
    """일별 다리 수익(EQ·BOND), 1999-11-30까지. BOND: k 달 거래일마다 (1+R(k+1))^(1/그 달 거래일 수) − 1."""
    days = d.days[d.days <= EVAL_END]
    R = bond_monthly(d.fred)
    pk = days.to_period("M")
    n = pd.Series(1, index=days).groupby(pk).transform("count").to_numpy()
    nxt = R.reindex(pk + 1).to_numpy()
    bd = np.power(1 + nxt, 1 / n) - 1
    return pd.DataFrame({"EQ": d.mkt.loc[days].to_numpy(), "BOND": bd}, index=days)


# ---------------------------------------------------------------- 신호(달마다, 그 달 말에 알던 값만)

def signals(d: Data, kt: dict | None = None) -> pd.DataFrame:
    """이름표 Period(1871-01~1999-12). 백분위는 확장 창(최소 120개월)."""
    kt = kt or known_table(d)
    K = {k: Known(v) for k, v in kt.items()}
    L, eqm, cash = month_level(d)
    bond = bond_monthly(d.fred)
    first = per(d.sh.index.min())
    months = pd.period_range(first, per(DISC_END), freq="M")
    rows = []
    for Tp in months:
        T = Tp.ordinal
        P, _ = K["P"].latest(T)
        cref, oc = K["CPI"].latest(T)
        rec = {"P": P}
        e_last, _ = K["E"].latest(T)
        d_last, _ = K["D"].latest(T)
        rec["CAPE"] = cape_at(K["E"], K["CPI"], T, P, cref)
        rec["DY"] = d_last / P if (d_last is not None and P) else np.nan
        rec["EP"] = e_last / P if (e_last is not None and P) else np.nan
        lr, _ = K["LONG"].latest(T)
        rec["LONG"] = lr if lr is not None else np.nan
        if cref is not None:
            c12 = K["CPI"].asof(oc - 12, T)
            c120 = K["CPI"].asof(oc - 120, T)
            rec["INFL12"] = cref / c12 - 1 if c12 else np.nan
            rec["INFL10"] = (cref / c120) ** 0.1 - 1 if c120 else np.nan
        else:
            rec["INFL12"] = rec["INFL10"] = np.nan
        sp, osp = K["SPREAD"].latest(T)
        rec["SPREAD"] = sp if sp is not None else np.nan
        sp6 = K["SPREAD"].asof(osp - 6, T) if sp is not None else None
        rec["SPREAD_CH6"] = sp - sp6 if (sp is not None and sp6 is not None) else np.nan
        tb, _ = K["TB3MS"].latest(T)
        if tb is not None:
            rec["SHORT"] = tb
        elif Tp in cash.index and Tp >= pd.Period("1926-07", "M"):
            rec["SHORT"] = cash.loc[Tp] * 12 * 100                          # 1927~1933: 켄 프렌치 RF × 12(%)
        else:
            rec["SHORT"] = np.nan
        rows.append(rec)
    S = pd.DataFrame(rows, index=months)
    S["ECY"] = 1 / S["CAPE"] - (S["LONG"] / 100 - S["INFL10"])
    S["FED"] = S["EP"] - S["LONG"] / 100
    S["TERM"] = S["LONG"] - S["SHORT"]
    S["logCAPE"] = np.log(S["CAPE"].where(S["CAPE"] > 0))
    # 켄 프렌치 달말 추세·수익(1926-07~)
    Lr = L.reindex(months)
    S["BELOW_MA10"] = (Lr < Lr.rolling(10, min_periods=10).mean()).astype(float).where(Lr.rolling(10, min_periods=10).count() == 10)
    c12 = (1 + cash).reindex(months).rolling(12, min_periods=12).apply(np.prod, raw=True) - 1
    r12 = Lr / Lr.shift(12) - 1
    S["R12_LT_CASH"] = (r12 < c12).astype(float).where(r12.notna() & c12.notna())
    for n_ in (1, 3, 6, 12):
        S[f"EQ{n_}"] = Lr / Lr.shift(n_) - 1
    vol = d.mkt.rolling(63, min_periods=60).std()
    me = d.days[R11.month_ends(d.days)]
    S["EQVOL3"] = pd.Series(vol.loc[me].to_numpy(), index=pd.PeriodIndex(me, freq="M")).reindex(months)
    bk = bond.reindex(months)                                              # R(o)는 o+1 달 말에 안다 → T에는 R(T−1)까지
    lg = np.log1p(bk).shift(1)
    for n_ in (1, 6, 12):
        S[f"BD{n_}"] = np.expm1(lg.rolling(n_, min_periods=n_).sum())
    for c in ("CAPE", "DY", "ECY", "FED", "SPREAD_CH6", "TERM", "INFL12"):
        S[f"{c}_pct"] = expanding_pct(S[c])
    return S


# ---------------------------------------------------------------- 규칙

def _flag(x: pd.Series) -> pd.Series:
    return x.fillna(0.0) > 0.5


def c_out(S: pd.DataFrame, cell: dict) -> pd.Series:
    """그 달 말에 '뺀다'인가(빈 값이면 아니다 = 시장 100%)."""
    cid = cell["id"]
    ge = lambda c, v: S[c] >= v                                            # noqa: E731 — 빈 값 비교는 False
    le = lambda c, v: S[c] <= v                                            # noqa: E731
    trend = lambda t: _flag(S["BELOW_MA10"] if t == "ma10" else S["R12_LT_CASH"])   # noqa: E731
    if cid == "C1_CAPE":
        return ge("CAPE_pct", cell["q"])
    if cid == "C2_DY":
        return le("DY_pct", round(1 - cell["q"], 10))
    if cid == "C3_ECY":
        return le("ECY_pct", cell["p"])
    if cid == "C4_FED":
        return le("FED_pct", cell["p"])
    if cid == "C5_VT":
        return ge("CAPE_pct", cell["q"]) & trend(cell["trend"])
    if cid == "C6_TREND":
        return trend(cell["trend"])
    if cid == "C7_CRED":
        return ge("SPREAD_CH6_pct", cell["q"])
    if cid == "C8_TERM":
        return (S["TERM"] < 0) if cell["rule"] == "lt0" else le("TERM_pct", 0.10)
    if cid == "C9_INFL":
        return ge("INFL12_pct", cell["q"])
    if cid == "C10_VOTE":
        n = (ge("CAPE_pct", 0.90).astype(int) + le("ECY_pct", 0.20).astype(int) + ge("SPREAD_CH6_pct", 0.90).astype(int)
             + (S["TERM"] < 0).astype(int) + _flag(S["BELOW_MA10"]).astype(int))
        return n >= cell["m"]
    raise ValueError(cid)


def decision_months(cell: dict) -> pd.PeriodIndex:
    first = per(G3_FIRST) - 1 if cell["id"] == "G3_MLTIME" else per(DISC_START) - 1
    return pd.period_range(first, per(EVAL_END) - 1, freq="M")              # 1999-10 말 결정까지(11월에 체결)


def month_end_day(d: Data) -> dict:
    me = d.days[R11.month_ends(d.days)]
    return dict(zip(pd.PeriodIndex(me, freq="M"), me))


def decisions(d: Data, S: pd.DataFrame, cell: dict, preds: dict | None = None) -> dict:
    """{신호 날(달 마지막 거래일): {EQ, BOND 비중}} — 나머지는 현금."""
    mday = month_end_day(d)
    out = {}
    if cell["id"] == "G3_MLTIME":
        P = (preds or {}).get(cell["model"])
        if P is None:
            raise ValueError("G3 예측이 없다")
        for Tp in decision_months(cell):
            if Tp not in P.index or Tp not in mday:
                continue
            pe, pb = P.loc[Tp, "eq"], P.loc[Tp, "bd"]
            if pe != pe or pb != pb:
                w = {"EQ": 1.0}
            elif pe - max(pb, 0.0) < cell["th"]:
                w = {"BOND": 1.0} if pb > 0 else {}
            else:
                w = {"EQ": 1.0}
            out[mday[Tp]] = w
        return out
    o = c_out(S, cell)
    for Tp in decision_months(cell):
        if Tp not in mday:
            continue
        if Tp in o.index and bool(o.loc[Tp]):
            w = {"EQ": 1.0 - cell["amt"]}
            w["BOND" if cell["dest"] == "bond" else "_CASH"] = cell["amt"]
            w.pop("_CASH", None)
            if w["EQ"] <= 1e-12:
                w.pop("EQ")
        else:
            w = {"EQ": 1.0}
        out[mday[Tp]] = w
    return out


# ---------------------------------------------------------------- G3: ML·DL

def g3_frame(S: pd.DataFrame, d: Data) -> tuple[pd.DataFrame, pd.DataFrame, pd.Series, pd.Series]:
    """특성(달 T) · 라벨(eq: T+1 주식 − 현금, bd: R(T+2) − T+1 현금) · 라벨을 아는 달(eq T+1, bd T+3)."""
    _, eqm, cash = month_level(d)
    bond = bond_monthly(d.fred)
    X = S[FEATS].copy()
    idx = X.index
    eq_next = eqm.reindex(idx + 1).to_numpy() - cash.reindex(idx + 1).to_numpy()
    bd_next = bond.reindex(idx + 2).to_numpy() - cash.reindex(idx + 1).to_numpy()
    Y = pd.DataFrame({"eq": eq_next, "bd": bd_next}, index=idx)
    kn_eq = pd.Series([p + 1 for p in idx], index=idx)
    kn_bd = pd.Series([p + 3 for p in idx], index=idx)
    return X, Y, kn_eq, kn_bd


def _prep(Xtr: pd.DataFrame, Xte: pd.DataFrame) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """학습 창 중앙값으로 채우고 결측 표시를 붙인다. (채운 원값, 표준화값) × (학습, 예측)."""
    med = Xtr.median()
    def one(X):
        miss = X.isna().astype(float).to_numpy()
        return X.fillna(med).fillna(0.0).to_numpy(float), miss
    a, ma = one(Xtr)
    b, mb = one(Xte)
    mu, sd = a.mean(axis=0), a.std(axis=0)
    sd[sd == 0] = 1.0
    raw_tr, raw_te = np.hstack([a, ma]), np.hstack([b, mb])
    z_tr, z_te = np.hstack([(a - mu) / sd, ma]), np.hstack([(b - mu) / sd, mb])
    return raw_tr, raw_te, z_tr, z_te


def _windows(Z: np.ndarray, rows: np.ndarray, width: int = 12) -> np.ndarray:
    """달 순서 표 Z에서 각 줄의 지난 width달 창(앞이 모자라면 첫 줄로 채움) → (N, 특성, width)."""
    out = np.empty((len(rows), Z.shape[1], width), dtype=np.float32)
    for i, r in enumerate(rows):
        lo = r - width + 1
        idx = np.clip(np.arange(lo, r + 1), 0, None)
        out[i] = Z[idx].T
    return out


def _cnn_fit_predict(Xtr: np.ndarray, ytr: np.ndarray, Xte: np.ndarray, seed: int) -> np.ndarray:
    """1D-CNN(필터 8·커널 3, 드롭아웃 0.2, 200에폭 고정, Adam 1e-3, 전체 묶음 MSE)."""
    import torch
    torch.manual_seed(seed)
    torch.set_num_threads(1)
    C, Wd = Xtr.shape[1], Xtr.shape[2]
    net = torch.nn.Sequential(torch.nn.Conv1d(C, 8, 3), torch.nn.ReLU(), torch.nn.Dropout(0.2), torch.nn.Flatten(), torch.nn.Linear(8 * (Wd - 2), 1))
    opt = torch.optim.Adam(net.parameters(), lr=1e-3)
    xt = torch.tensor(Xtr, dtype=torch.float32)
    yt = torch.tensor(ytr, dtype=torch.float32).reshape(-1, 1)
    net.train()
    for _ in range(200):
        opt.zero_grad()
        loss = torch.nn.functional.mse_loss(net(xt), yt)
        loss.backward()
        opt.step()
    net.eval()
    with torch.no_grad():
        return net(torch.tensor(Xte, dtype=torch.float32)).numpy().ravel()


def g3_predict(S: pd.DataFrame, d: Data, until: pd.Period | None = None, first: pd.Timestamp | None = None) -> dict[str, pd.DataFrame]:
    """다섯 모델의 예측(eq·bd 두 열, 이름표 = 결정 달 T). 확장 창(1927~), 해마다 1월 다시 학습(첫 예측 1947-01을 맞히는 1946-12 말),
    라벨은 '아는 달 ≤ 전년 11월'(eq: T ≤ 전년 10월, bd: T ≤ 전년 8월). until 뒤 해는 돌지 않는다(누수 검사 전용)."""
    from sklearn.ensemble import HistGradientBoostingRegressor
    from sklearn.linear_model import Ridge
    from sklearn.neural_network import MLPRegressor
    X, Y, ke, kb = g3_frame(S, d)
    kn = {"eq": ke, "bd": kb}
    idx = X.index
    pos = {p: i for i, p in enumerate(idx)}
    first = first or G3_FIRST
    train_lo = per(DISC_START)
    parts = {m: [] for m in MODELS}
    for Yr in range(first.year, per(EVAL_END).year + 1):
        use = pd.period_range(pd.Period(year=Yr - 1, month=12, freq="M"), pd.Period(year=Yr, month=11, freq="M"), freq="M")
        use = use[(use <= per(EVAL_END) - 1) & use.isin(idx)]
        if not len(use):
            continue
        if until is not None and use[0] > until:
            break
        cut = pd.Period(year=Yr - 1, month=11, freq="M")
        preds = {}
        for tg in ("eq", "bd"):
            tr = idx[(idx >= train_lo) & (kn[tg].to_numpy() <= cut) & Y[tg].notna().to_numpy()]
            if len(tr) < 120:
                preds = None
                break
            raw_tr, raw_te, z_tr, z_te = _prep(X.loc[tr], X.loc[use])
            y = Y.loc[tr, tg].to_numpy(float)
            p = {"ridge": Ridge(alpha=10.0).fit(z_tr, y).predict(z_te),
                 "hgb": HistGradientBoostingRegressor(max_depth=3, max_iter=200, learning_rate=0.05, min_samples_leaf=20, random_state=0).fit(raw_tr, y).predict(raw_te),
                 "mlp": np.mean([MLPRegressor(hidden_layer_sizes=(32, 16), alpha=1e-3, random_state=s, max_iter=500).fit(z_tr, y).predict(z_te) for s in range(5)], axis=0)}
            # CNN: 학습 창 기준으로 채우고 표준화한 전체 표에서 줄마다 지난 12달 창
            allz = _prep(X.loc[tr], X)[3]
            wtr = _windows(allz, np.array([pos[q] for q in tr]))
            wte = _windows(allz, np.array([pos[q] for q in use]))
            p["cnn"] = np.mean([_cnn_fit_predict(wtr, y, wte, s) for s in range(5)], axis=0)
            p["avg"] = np.mean([p["ridge"], p["hgb"], p["mlp"], p["cnn"]], axis=0)
            preds[tg] = p
        if preds is None:
            continue
        for m in MODELS:
            parts[m].append(pd.DataFrame({"eq": preds["eq"][m], "bd": preds["bd"][m]}, index=use))
    return {m: (pd.concat(v).sort_index() if v else pd.DataFrame(columns=["eq", "bd"])) for m, v in parts.items()}


# ---------------------------------------------------------------- 장부·점수

def cost_series(d: Data, old_mult: float = 1.0, flat: float | None = None) -> pd.Series:
    if flat is not None:
        return pd.Series(flat, index=d.days)
    return pd.Series(np.where(d.days < FIXED_END, COST_OLD * old_mult, COST_NEW), index=d.days)


def book(d: Data, A: pd.DataFrame, dec: dict, cost: pd.Series, weights: bool = False):
    start = A.index[A.index.searchsorted(min(dec)) + 1]
    nav, info = R11.book(A, d.rf.loc[A.index], dec, start, cost.reindex(A.index), 0.0, extra_fee={"EQ": FEE_EQ, "BOND": FEE_BOND}, weights=weights)
    return nav, info, start


def bench_of(d: Data, A: pd.DataFrame, start: pd.Timestamp) -> pd.Series:
    b = (1 + A["EQ"].loc[start:]).cumprod()
    return b / b.iloc[0]


def month_weights(dec: dict, months: pd.PeriodIndex) -> pd.DataFrame:
    """달마다 들고 있던 목표 비중(결정 달 T의 목표는 T+1 달에). 첫 결정 전은 주식 100%."""
    ks = sorted(dec)
    kp = [per(k) for k in ks]
    rows = []
    for m in months:
        j = bisect_right(kp, m - 1) - 1
        w = dec[ks[j]] if j >= 0 else {"EQ": 1.0}
        rows.append({"EQ": w.get("EQ", 0.0), "BOND": w.get("BOND", 0.0)})
    return pd.DataFrame(rows, index=months)


def structure(dec: dict, first: pd.Period, last: pd.Period) -> float:
    """구조 점검(수익 안 봄): 1년 구간(매달 시작, first~last−11) 가운데 주식 100%가 아닌 달이 하나라도 있는 구간의 비율."""
    months = pd.period_range(first, last, freq="M")
    off = (month_weights(dec, months)["EQ"] < 1 - 1e-12).to_numpy()
    n = len(months) - 11
    if n <= 0:
        return 0.0
    c = np.concatenate([[0], np.cumsum(off)])
    return float(np.mean((c[12:] - c[:-12]) > 0))


def windows_pair(nav: pd.Series, ref: pd.Series, start: pd.Timestamp):
    ref = ref.reindex(nav.index)
    ref = ref / ref.iloc[0]
    starts = W.month_starts(nav.index, f"{start.year}-{start.month:02d}")
    return W.window_returns(nav, starts), W.window_returns(ref, starts), ref


def chain_vs(nav: pd.Series, ref: pd.Series, start: pd.Timestamp) -> float:
    wr, wb, _ = windows_pair(nav, ref, start)
    return W.chain_mean(wr) - W.chain_mean(wb)


def score(nav: pd.Series, bench: pd.Series, start: pd.Timestamp, info: dict, mw: pd.DataFrame) -> dict:
    wr, wb, bench = windows_pair(nav, bench, start)
    blk = W.best_block(wr, wb)
    gd = (GD_STARTS[0], GD_STARTS[1])
    halves = []
    for a, b in ((nav.index[0], HALF - pd.Timedelta(days=1)), (HALF, nav.index[-1])):
        halves.append(W.continuous_cagr(nav, a, b) - W.continuous_cagr(bench, a, b))
    starts = W.month_starts(nav.index, f"{start.year}-{start.month:02d}")
    mr, mb = W.monthly_returns(nav, starts), W.monthly_returns(bench, starts)
    ex = (mr - mb).dropna()
    from quant.lab.metrics import excess_sharpe
    s = nav / nav.cummax() - 1
    trough = s.idxmin()
    peak = nav.loc[:trough].idxmax()
    off = (mw["EQ"] < 1 - 1e-12).to_numpy()
    spells = np.diff(np.concatenate([[0], off.astype(int), [0]]))
    n_sp = int((spells == 1).sum())
    j = pd.concat([wr, wb], axis=1, keys=["r", "b"]).dropna()
    return {"win": W.win_rate(wr, wb), "ties": int((j["r"] == j["b"]).sum()), "chain": W.chain_mean(wr), "chain_mkt": W.chain_mean(wb),
            "chain_diff": W.chain_mean(wr) - W.chain_mean(wb),
            "chain_diff_no_block": W.chain_mean(W.without_block(wr, blk)) - W.chain_mean(W.without_block(wb, blk)),
            "chain_diff_no_gd": W.chain_mean(W.without_block(wr, gd)) - W.chain_mean(W.without_block(wb, gd)),
            "half1": halves[0], "half2": halves[1], "ex_sharpe_ann": excess_sharpe(nav, bench) * math.sqrt(252),
            "ex_t": float(ex.mean() / (ex.std() / math.sqrt(len(ex)))) if len(ex) > 2 and ex.std() > 0 else float("nan"),
            "cagr": W.continuous_cagr(nav, nav.index[0]), "cagr_mkt": W.continuous_cagr(bench, bench.index[0]),
            "off_share": float(off.mean()), "spells": n_sp, "spell_len": float(off.sum() / n_sp) if n_sp else 0.0,
            "switches_per_year": info["switches_per_year"], "turnover_per_year": info["turnover_per_year"],
            "mdd": float(s.min()), "mdd_peak": str(peak.date()), "mdd_trough": str(trough.date()), "start": str(start.date()),
            "n_windows": int(len(wr)), "_ex_monthly": ex}


def _monthly(x: pd.Series) -> pd.Series:
    m = x.groupby(x.index.to_period("M")).last()
    return m.pct_change().iloc[1:]


def selection(d: Data, A: pd.DataFrame, dec: dict, nav: pd.Series, start: pd.Timestamp) -> dict:
    """관문 4(시도 0): (칸 − 현금) ~ (주식 − 현금) + (국채 − 현금)의 남는 이득(연, HAC 12) + 같은 평균 비중 '고정 섞기' 대비 사슬."""
    lv = (1 + A.loc[start:]).cumprod()
    cs = (1 + d.rf.loc[A.index].loc[start:]).cumprod()
    rn, re, rb, rc = _monthly(nav), _monthly(lv["EQ"]), _monthly(lv["BOND"]), _monthly(cs)
    j = pd.concat([rn - rc, re - rc, rb - rc], axis=1, keys=["s", "e", "b"]).dropna()
    r = ols_hac(j["s"].to_numpy(), j[["e", "b"]].to_numpy(), lags=12)
    months = pd.period_range(per(start), per(EVAL_END), freq="M")
    mw = month_weights(dec, months)
    we, wb = float(mw["EQ"].mean()), float(mw["BOND"].mean())
    fixed = {k: {"EQ": we, "BOND": wb} for k in [min(dec)] + [t for t in sorted(dec) if t.month == 12]}
    fnav = book(d, A, fixed, cost_series(d))[0]
    return {"alpha": float(r["coef"][0] * 12), "alpha_t": float(r["t"][0]), "beta_eq": float(r["coef"][1]), "beta_bond": float(r["coef"][2]),
            "r2": r["r2"], "mix_eq": we, "mix_bond": wb, "vs_mix": chain_vs(nav, fnav, start)}


def shift_month(dec: dict, d: Data) -> dict:
    """체결을 한 달 늦춘 판: T 달 말 결정을 T+1 달 말 결정으로."""
    mday = month_end_day(d)
    out = {}
    for t, w in dec.items():
        nxt = per(t) + 1
        if nxt in mday and mday[nxt] <= EVAL_END:
            out[mday[nxt]] = w
    return out


def breakeven(d: Data, A: pd.DataFrame, dec: dict, start: pd.Timestamp, bench: pd.Series) -> float | None:
    def f(c):
        return chain_vs(book(d, A, dec, cost_series(d, flat=c))[0], bench, start)
    lo, hi = 0.0, 0.05
    if f(hi) > 0:
        return None
    if f(lo) <= 0:
        return 0.0
    for _ in range(16):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if f(mid) > 0 else (lo, mid)
    return (lo + hi) / 2


def robustness(d: Data, A: pd.DataFrame, dec: dict, start: pd.Timestamp, bench: pd.Series, cell: dict, sw: float) -> dict:
    be = breakeven(d, A, dec, start, bench)
    late = chain_vs(book(d, A, shift_month(dec, d), cost_series(d))[0], bench, start)
    old2 = chain_vs(book(d, A, dec, cost_series(d, old_mult=2.0))[0], bench, start)
    moved = sw >= MOVE_BAR if cell["id"] == "G3_MLTIME" else True
    ok = (be is None or be >= BREAKEVEN_BAR) and late > 0 and old2 > 0 and moved
    return {"breakeven": be, "late_1m": late, "old_cost_x2": old2, "moved": bool(moved), "ok": bool(ok)}


# ---------------------------------------------------------------- 발견 관문

def gate_cells(rows: dict, navs: dict, bench_all: pd.Series, cs: list[dict], n_trials: int) -> dict:
    by = {c["name"]: c for c in cs}
    dsr = MT.program_dsr(navs, bench_all, n_trials)
    rw = {}
    for fam in FAMILY:
        names = [n for n in rows if by[n]["family"] == fam and "_ex_monthly" in rows[n]]
        if names:
            rw.update(MT.romano_wolf(pd.DataFrame({n: rows[n]["_ex_monthly"] for n in names}), reps=2000, block=12.0, seed=SEED, alpha=FWER).to_dict("index"))
    every = [n for n in rows if "_ex_monthly" in rows[n]]
    rw_all = MT.romano_wolf(pd.DataFrame({n: rows[n]["_ex_monthly"] for n in every}), reps=2000, block=12.0, seed=SEED, alpha=FWER) if every else None
    out = {}
    for n, r in rows.items():
        if "error" in r:
            out[n] = {"pass123": False, "why": r["error"]}
            continue
        g1 = bool(rw.get(n, {}).get("reject", False))
        g2 = bool((dsr.loc[n, "dsr"] if n in dsr.index else 0) >= DSR_BAR)
        g3 = bool(r["win"] >= WIN_BAR and r["chain_diff"] > 0 and r["chain_diff_no_block"] > 0 and r["chain_diff_no_gd"] > 0 and r["half1"] > 0 and r["half2"] > 0)
        out[n] = {"rw": g1, "rw_p": rw.get(n, {}).get("p_adj"), "dsr": float(dsr.loc[n, "dsr"]) if n in dsr.index else None, "dsr_ok": g2, "econ": g3,
                  "pass123": g1 and g2 and g3, "rw_all_p": float(rw_all.loc[n, "p_adj"]) if rw_all is not None and n in rw_all.index else None}
    return {"cells": out, "n_trials": n_trials, "dsr_var": dsr.attrs.get("trial_var"),
            "rw_all": sorted(n for n in every if rw_all is not None and bool(rw_all.loc[n, "reject"]))}


def promote_list(gate: dict, rows: dict, cs: list[dict]) -> list[str]:
    by = {c["name"]: c for c in cs}
    ok = [n for n, g in gate["cells"].items() if g.get("pass") and by[n]["id"] not in NO_PROMOTE]
    ok.sort(key=lambda n: (-(gate["cells"][n]["dsr"] or 0), rows[n]["switches_per_year"]))
    out, per_id = [], {}
    for n in ok:
        cid = by[n]["id"]
        if len(out) < MAX_PROMOTE and per_id.get(cid, 0) < MAX_PER_ID:
            out.append(n)
            per_id[cid] = per_id.get(cid, 0) + 1
    return out


# ---------------------------------------------------------------- 자료 관문(잠그기 전, 규칙 수익 없음)

def shiller_cape(sh: pd.DataFrame) -> pd.Series:
    """맞춰 보기용(신호 아님): 그 달 값으로 계산한 CAPE = (P/CPI) ÷ 지난 120달 (E/CPI) 평균."""
    rp, re = sh["P"] / sh["CPI"], sh["E"] / sh["CPI"]
    return rp / re.rolling(120, min_periods=120).mean()


def data_gates(raw: dict, man: dict, leak=None) -> dict:
    g = {}
    try:
        d = build(raw)
    except (DiscoveryCut, KeyError, TypeError, ValueError) as e:
        return {"Z0 자료 읽기": {"pass": False, "오류": f"{type(e).__name__}: {str(e)[:160]}"}, "pass": False}
    sh = d.sh
    rng_ = pd.date_range("1881-01-01", "1999-12-01", freq="MS")
    miss = {c: int(sh[c].reindex(rng_).isna().sum()) if c in sh else len(rng_) for c in ("P", "D", "E", "CPI")}
    corr = None
    if "CAPE" in sh:
        j = pd.concat([shiller_cape(sh), sh["CAPE"]], axis=1).loc["1881-01-01":].dropna()
        corr = float(j.corr().iloc[0, 1]) if len(j) > 100 else None
    g["Z1 실러 1881~1999 빈 달·CAPE 맞춰 보기"] = {"pass": all(v == 0 for v in miss.values()) and corr is not None and corr >= 0.98, "빈 달": miss, "CAPE 상관": corr}
    kd = d.days[(d.days >= "1926-07-01") & (d.days <= DISC_END)]
    g["Z2 켄 프렌치 일 Mkt·RF"] = {"pass": bool(len(kd) > 18000 and d.mkt.loc[kd].notna().all() and d.rf.loc[kd].notna().all()), "거래일": int(len(kd))}
    z3, gaps, lag = {}, {}, {}
    for s, first in (("AAA", "1919-01-01"), ("BAA", "1919-01-01"), ("TB3MS", "1934-01-01"), ("GS10", "1953-04-01")):
        need = pd.date_range(first, "1999-12-01", freq="MS")
        gaps[s] = int(d.fred[s].reindex(need).isna().sum())
        rel = d.rel[s].dropna()
        lag[s] = int(((rel - rel.index) != pd.Timedelta(days=45)).sum())
    g["Z3 FRED 빈 달·발표일(+45일)"] = {"pass": all(v == 0 for v in gaps.values()) and all(v == 0 for v in lag.values()), "빈 달": gaps, "45일 아닌 줄": lag}
    a = par_return(d.fred["AAA"], 20)
    b = par_return(d.fred["GS10"], 10)
    a.index, b.index = pd.PeriodIndex(a.index, freq="M"), pd.PeriodIndex(b.index, freq="M")
    span = pd.period_range("1953-05", "1999-12", freq="M")
    c_ab = float(pd.concat([a.reindex(span), b.reindex(span)], axis=1).dropna().corr().iloc[0, 1])
    c_sh = c_raw = None
    if "BOND_TR" in sh:
        # 실러 BOND_TR은 달 t → t+1 구간을 t에 적는다(1871-01 값 1.004177 = 1월 쿠폰 + 1월→2월 금리 변화로 확인).
        # 우리 R(o)는 o−1 → o 구간이라 같은 구간끼리 맞춘다: R(o) ↔ BOND_TR(o−1).
        bt = sh["BOND_TR"] - 1
        bt.index = pd.PeriodIndex(bt.index, freq="M")
        al = pd.Series(bt.to_numpy(), index=bt.index + 1)
        jj = pd.concat([b.reindex(span), al.reindex(span)], axis=1).dropna()
        c_sh = float(jj.corr().iloc[0, 1]) if len(jj) > 100 else None
        j0 = pd.concat([b.reindex(span), bt.reindex(span)], axis=1).dropna()
        c_raw = float(j0.corr().iloc[0, 1]) if len(j0) > 100 else None
    g["Z4 채권 수익 맞춰 보기(1953-05~1999)"] = {"pass": c_sh is not None and c_sh >= 0.90, "AAA판 vs GS10판 상관(보고)": c_ab,
                                           "GS10판 vs 실러 BOND_TR 상관(같은 구간)": c_sh, "참고: 이름표 그대로 맞춘 상관": c_raw}
    lt = (leak or leak_test)(d)
    g["Z5 미래 흔들기·안 알려진 값 흔들기·당긴 판"] = {"pass": lt["pass"], **lt}
    tails = {"실러": str(sh.index.max().date()), "FRED": str(d.fred.index.max().date()), "켄 프렌치": str(d.days.max().date())}
    g["Z6 2000년 뒤 줄 0개"] = {"pass": all(pd.Timestamp(v) <= DISC_END for v in tails.values()), "마지막 날": tails}
    g["pass"] = all(v["pass"] for v in g.values() if isinstance(v, dict))
    return g


# ---------------------------------------------------------------- 누수 검사(Z5)

def _perturb(d: Data, rng, after: pd.Timestamp | None = None, unknown_at: pd.Period | None = None) -> Data:
    """after: 그 뒤 줄(실러·FRED는 관측 달 1일 > after, 켄 프렌치는 날 > after)을 열마다 다른 수(−3~3배)로.
    unknown_at: 그 달 말에 아직 모르던 값(보간 달 전부, 발표 전 관측)도 흔든다 — '알려진 날' 규칙을 지키는지."""
    sh, fr = d.sh.copy(), d.fred.copy()
    mkt, rf = d.mkt.copy(), d.rf.copy()
    if after is not None:
        for f in (sh, fr):
            m = f.index > after
            f.loc[m] = f.loc[m].to_numpy() * rng.uniform(-3, 3, size=f.shape[1])
        m = mkt.index > after
        mkt.loc[m] = mkt.loc[m] * rng.uniform(-3, 3)
        rf.loc[m] = rf.loc[m] * rng.uniform(-3, 3)
    if unknown_at is not None:
        T = unknown_at
        o = pd.PeriodIndex(sh.index, freq="M")
        for c in ("E", "D"):
            keep = np.array([(x.month == 12) if x.year < 1926 else (x.month in (3, 6, 9, 12)) for x in o])
            k = np.array([(pd.Period(year=x.year + 1, month=6, freq="M") if x.year < 1926 else x + 4) <= T for x in o])
            m = ~(keep & k)
            sh.loc[m, c] = sh.loc[m, c].to_numpy() * rng.uniform(-3, 3)
        keep = np.array([(x.month == 12) if x.year < 1913 else True for x in o])
        k = np.array([(pd.Period(year=x.year + 1, month=2, freq="M") if x.year < 1913 else x + 1) <= T for x in o])
        m = ~(keep & k)
        sh.loc[m, "CPI"] = sh.loc[m, "CPI"].to_numpy() * rng.uniform(0.5, 2.0)          # CPI는 양수로(비율 계산)
        m = o > T
        sh.loc[m, "P"] = sh.loc[m, "P"].to_numpy() * rng.uniform(0.5, 2.0)
        of = pd.PeriodIndex(fr.index, freq="M")
        m = of + 1 > T
        fr.loc[m] = fr.loc[m].to_numpy() * rng.uniform(-3, 3, size=fr.shape[1])
    return Data(d.days, mkt, rf, sh, fr, d.rel, d.vintage)


def _shift_month(d: Data) -> Data:
    """일부러 한 달 당긴 판: 달 표는 T+1 값을 T에, 일 수익은 21거래일 앞당겨 놓는다(검사에 힘이 있나 보기)."""
    return Data(d.days, d.mkt.shift(-21), d.rf.shift(-21), d.sh.shift(-1), d.fred.shift(-1), d.rel, d.vintage)


def leak_cells() -> dict[str, dict]:
    rep = {}
    for c in cells():
        if c["id"] == "G3_MLTIME" and c["model"] != "avg":
            continue
        rep.setdefault(c["id"], {k: v for k, v in c.items() if k not in ("name", "family", "hash")})
    return rep


def _snap(d: Data, cell: dict, T: pd.Period):
    S = signals(d)
    if cell["id"] == "G3_MLTIME":
        return _upto(g3_predict(S, d, until=T), T)
    return _upto(decisions(d, S, cell), T)


def _upto(snap: dict, T: pd.Period) -> dict:
    out = {}
    for k, v in snap.items():
        if isinstance(v, pd.DataFrame):
            out[k] = v[v.index <= T]
        elif per(k) <= T:
            out[k] = v
    return out


def _size(snap: dict) -> int:
    return sum(len(v) for v in snap.values()) if snap and isinstance(next(iter(snap.values())), pd.DataFrame) else len(snap)


def _same(a: dict, b: dict) -> bool:
    if set(a) != set(b):
        return False
    for k in a:
        x, y = a[k], b[k]
        if isinstance(x, pd.DataFrame):
            if not x.index.equals(y.index) or not np.allclose(x.to_numpy(float), y.to_numpy(float), rtol=1e-6, atol=1e-9, equal_nan=True):
                return False
        elif set(x) != set(y) or any(abs(x[z] - y[z]) > 1e-12 for z in x):
            return False
    return True


def leak_test(d: Data, fast: int = 6, slow: int = 2, seed: int = 290, ids: tuple | None = None) -> dict:
    """줄마다 대표 칸 하나(G3은 평균 모델 = 다섯 예측 전부 비교). t = 결정 달 말.
    ① t 뒤를 흔들어도 ② t에 아직 모르던 값(보간 달·발표 전)을 흔들어도 t까지 결정이 같아야 한다. ③ 자료를 한 달 당기면 달라져야 한다(힘)."""
    rng = np.random.default_rng(seed)
    mday = month_end_day(d)
    out, pn, ps = {}, 0, 0
    for cid, cell in leak_cells().items():
        if ids is not None and cid not in ids:
            continue
        months = decision_months(cell)
        lo = months[0] + 36
        cand = [m for m in months if m >= lo and m in mday]
        if cid == "G3_MLTIME":
            Ts = [cand[int(q * (len(cand) - 1))] for q in np.linspace(0.15, 0.45, slow)]
        else:
            Ts = sorted(rng.choice(np.array(cand, dtype=object), size=min(fast, len(cand)), replace=False))
        base = _snap(d, cell, max(Ts))
        same_a = same_b = shifted = empty = 0
        for T in Ts:
            t = mday[T]
            b = _upto(base, T)
            empty += _size(b) == 0
            same_a += _same(b, _snap(_perturb(d, rng, after=t), cell, T))
            same_b += _same(b, _snap(_perturb(d, rng, unknown_at=T), cell, T))
            if cid != "G3_MLTIME":
                hit = _same(b, _snap(_shift_month(d), cell, T))
                shifted += hit
                pn += 1
                ps += hit
        out[cid] = {"표본": len(Ts), "t 뒤": same_a / len(Ts), "모르던 값": same_b / len(Ts), "빈 결정": int(empty),
                    **({} if cid == "G3_MLTIME" else {"당긴 판 같음": shifted / len(Ts)})}
    power = ps / pn if pn else None
    ok = bool(out) and all(v["t 뒤"] == 1.0 and v["모르던 값"] == 1.0 and v["빈 결정"] == 0 for v in out.values()) and power is not None and power < 1.0
    return {"pass": ok, "줄별": out, "힘(빠른 규칙 모아서)": power}


# ---------------------------------------------------------------- 보고

def plain(v):
    return R11.plain(v)


def table(meta: dict, gates: dict, struct: dict | None = None, rows: dict | None = None, gate: dict | None = None, cs: list[dict] | None = None) -> str:
    md = []
    if meta.get("rerun"):
        md += [f"다시 잼({meta['rerun']['run_no']}번째): {meta['rerun']['reason']} · 누적 시도 {meta.get('n_trials')}", ""]
    md += [f"# 실험실 12차(설계 #{PLAN_ISSUE}) — 주식 ↔ 국채 ↔ 현금, 발견(미국 1927-01~1999-11)", "",
           f"코드 {meta.get('code_version')} · 누적 시도 {meta.get('n_trials')} · 칸 {meta.get('cells')} · 칸 목록 해시 {meta.get('cells_hash')} · "
           f"비용 편도 1975-05 전 {COST_OLD:.2%}·뒤 {COST_NEW:.2%} · 보수 주식 {FEE_EQ:.2%}·국채 {FEE_BOND:.2%}", ""]
    if struct is not None:
        md += ["## 구조 점검(잠그기 전, 수익 안 봄 — 1년 구간 가운데 주식 100%가 아닌 달이 있는 구간의 비율, 60% 미만은 재지 않음)", "",
               "| 칸 | 비율 | 잰다 |", "|---|---|---|"]
        md += [f"| {n} | {v:.0%} | {'○' if v >= STRUCT_BAR else '× 뺌'} |" for n, v in struct.items()]
        md.append("")
    md += ["## 자료 관문(잠그기 전, 규칙 수익 없음)", ""]
    for k, v in gates.items():
        if isinstance(v, dict):
            md.append(f"- {k} {'통과' if v.get('pass') else '미달'}: {json.dumps({x: y for x, y in v.items() if x != 'pass'}, ensure_ascii=False, default=str)}")
    if rows is None:
        md += ["", "규칙 수익 계산 없음(관문만 또는 관문 미달 — 잠그지 않음)."]
        return "\n".join(md) + "\n"
    by = {c["name"]: c for c in cs}
    md += ["", "## 가족별 요약", "", "| 가족 | 잰 칸 | 오류 | RW | DSR≥0.5 | 경제 크기 | 1~3 통과 | 4·5까지 | 사슬 차이 중앙값 | 최고 |", "|---|---|---|---|---|---|---|---|---|---|"]
    for fam, nm in FAMILY.items():
        ns = [n for n in rows if by[n]["family"] == fam]
        ok = [n for n in ns if "error" not in rows[n]]
        gc = gate["cells"]
        diffs = [rows[n]["chain_diff"] for n in ok]
        md.append(f"| {fam} {nm} | {len(ns)} | {len(ns) - len(ok)} | {sum(gc[n].get('rw', False) for n in ns)} | {sum(gc[n].get('dsr_ok', False) for n in ns)} | "
                  f"{sum(gc[n].get('econ', False) for n in ns)} | {sum(gc[n].get('pass123', False) for n in ns)} | {sum(gc[n].get('pass', False) for n in ns)} | "
                  f"{R11.pp(float(np.median(diffs)) if diffs else None)} | {R11.pp(max(diffs) if diffs else None)} |")
    md += ["", "## 칸별(DSR 높은 순)", "", "| 칸 | 이긴 비율(같음) | 사슬 차이 | 블록 뺀 | 대공황 뺀 | 1927~62 | 1963~99 | 초과 샤프 | t | DSR | RW p | 주식 아닌 달 | 빠진 묶음(평균 달) | 갈아타기/년 | 낙폭(날) |",
           "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    order = sorted([n for n in rows if "error" not in rows[n]], key=lambda n: -(gate["cells"][n].get("dsr") or 0))
    for n in order:
        r, g = rows[n], gate["cells"][n]
        rwp = "—" if g.get("rw_p") is None or g["rw_p"] != g["rw_p"] else format(g["rw_p"], ".2f")
        md.append(f"| {n} | {R11.pct(r['win'], 0)}({r['ties']}) | {R11.pp(r['chain_diff'])} | {R11.pp(r['chain_diff_no_block'])} | {R11.pp(r['chain_diff_no_gd'])} | "
                  f"{R11.pp(r['half1'])} | {R11.pp(r['half2'])} | {r['ex_sharpe_ann']:.2f} | {r['ex_t']:.1f} | {g['dsr']:.2f} | {rwp} | {R11.pct(r['off_share'], 0)} | "
                  f"{r['spells']}({r['spell_len']:.1f}) | {r['switches_per_year']:.2f} | {R11.pct(r['mdd'], 0)}({r['mdd_trough']}) |")
    err = [n for n in rows if "error" in rows[n]]
    if err:
        md += ["", "오류 칸: " + "; ".join(f"{n}: {rows[n]['error']}" for n in err)]
    md += ["", f"## 두 가족 합친 Romano-Wolf(보고만): {len(gate['rw_all'])}칸 통과" + (" — " + ", ".join(gate["rw_all"][:20]) if gate["rw_all"] else "")]
    chk = {n: g for n, g in gate["cells"].items() if g.get("pass123")}
    if chk:
        md += ["", "## 관문 1~3을 넘은 칸의 4(고르기)·5(견고성)", "", "| 칸 | 남는 이득(연) | t | 고정 섞기 대비 | 손익분기 | 한 달 늦게 | 1975 전 비용 2배 | 움직임 | 통과 |", "|---|---|---|---|---|---|---|---|---|"]
        for n, g in chk.items():
            s_, b_ = g.get("sel", {}), g.get("rob", {})
            be = "—" if not b_ else ("5% 넘음" if b_["breakeven"] is None else f"{b_['breakeven']:.2%}")
            md.append(f"| {n} | {s_.get('alpha', float('nan')):+.2%} | {s_.get('alpha_t', float('nan')):.1f} | {R11.pp(s_.get('vs_mix'))} | {be} | "
                      f"{R11.pp(b_.get('late_1m'))} | {R11.pp(b_.get('old_cost_x2'))} | {'○' if b_.get('moved') else '×'} | {'○' if g.get('pass') else '×'} |")
    md += ["", "## 확인(2000~2026 원화)으로 올리는 칸", ""] + ([f"- {n}" for n in gate.get("promote", [])] or ["- 없음 — 12차는 '후보 0'으로 닫고 13차 설계로 간다"])
    return "\n".join(md) + "\n"


# ---------------------------------------------------------------- 실행

def lock_count(conn) -> int:
    if conn is None or not hasattr(conn, "cursor"):
        return 0
    from quant.kr.oneshot import LOCK
    with conn.cursor() as cur:
        cur.execute("select count(*) from experiments where strategy = %s", (KEY + LOCK,))
        return int(cur.fetchone()[0])


def diag(store, *, sha: str, out, log=print) -> int:
    """판정 #296 2·4번(시도 0, 잠금·장부 줄 없음, 새 판정 없음 — 보고만).
    2. G3 10칸: 비용 0(체결 비용·보수 모두 0)과 1975-05 이후만(보통 비용)으로 시장 대비 사슬 차이.
    4. 잰 C 6칸(C4·C6): 국채 다리 구간을 반 달 늦은 판(지금: 달 k에 R(k+1))과 반 달 이른 판(달 k에 R(k) — 체결 전 구간이 섞여 국채 쪽에 유리)으로."""
    t0 = time.time()
    raw, man = load_raw(store)
    d = build(raw)
    S = signals(d)
    A = assets(d)
    preds = g3_predict(S, d)
    cs = [c for c in cells() if c["id"] in ("G3_MLTIME", "C4_FED", "C6_TREND")]
    cs = [c for c in cs if c["id"] != "C4_FED" or c["p"] == 0.3]
    zero = pd.Series(0.0, index=d.days)
    rows = {}
    for c in cs:
        dec = decisions(d, S, c, preds)
        nav, info, start = book(d, A, dec, cost_series(d))
        bench = bench_of(d, A, start)
        r = {"보통": chain_vs(nav, bench, start)}
        if c["id"] == "G3_MLTIME":
            nav0 = R11.book(A, d.rf.loc[A.index], dec, start, zero.reindex(A.index), 0.0)[0]
            r["비용·보수 0"] = chain_vs(nav0, bench, start)
            late = {t: w for t, w in dec.items() if t >= FIXED_END}
            if late:
                nav1, _, s1 = book(d, A, late, cost_series(d))
                r["1975-05 이후만"] = chain_vs(nav1, bench_of(d, A, s1), s1)
        else:
            Rm = bond_monthly(d.fred)
            pk = A.index.to_period("M")
            n = pd.Series(1, index=A.index).groupby(pk).transform("count").to_numpy()
            early = A.copy()
            early["BOND"] = np.power(1 + Rm.reindex(pk).to_numpy(), 1 / n) - 1
            r["국채 반 달 이른 판"] = chain_vs(book(d, early, dec, cost_series(d))[0], bench, start)
        rows[c["name"]] = r
    md = [f"# 12차 판정 #296 2·4번 진단(시도 0, 보고만) · 코드 {sha} · {round(time.time() - t0)}초", "",
          "| 칸 | " + " | ".join(dict.fromkeys(k for v in rows.values() for k in v)) + " |", "|---|" + "---|" * len(dict.fromkeys(k for v in rows.values() for k in v))]
    keys = list(dict.fromkeys(k for v in rows.values() for k in v))
    for n_, r in rows.items():
        md.append(f"| {n_} | " + " | ".join(R11.pp(r.get(k)) for k in keys) + " |")
    md = "\n".join(md) + "\n"
    (out / "r12_diag.md").write_text(md)
    (out / "r12_diag.json").write_text(json.dumps(plain(rows), ensure_ascii=False, indent=1))
    print(md)
    return 0


def run(conn, store, *, ids: set[str], sha: str, out, log=print) -> int:
    """lab-kr에서 부른다. R12_GATES: 자료 관문만. R12: 관문 → 구조 점검 → 칸 목록 → 잠금 → 1회 → 판정 → 기록. R12_DIAG: 판정 #296 진단(보고만)."""
    from quant.kr import oneshot
    from quant.kr.run import fresh_conn
    if "R12_DIAG" in ids:
        return diag(store, sha=sha, out=out, log=log)
    t0 = time.time()
    raw, man = load_raw(store)
    cs = cells()
    meta = {"plan_issue": PLAN_ISSUE, "round": 12, "code_version": sha, "n_trials": PREV_TRIALS, "cells": len(cs), "cells_hash": cells_hash(cs)}
    reason = os.environ.get("R12_RERUN") or None
    if "R12" in ids and oneshot.taken(conn, KEY) and not reason:
        raise SystemExit(f"{KEY}: 이미 잠겨 있다 — 한 번만 잰다")
    g = data_gates(raw, man)
    log("자료 관문: " + ("통과" if g["pass"] else "미달") + " " + " ".join(f"{k.split()[0]}={'○' if v['pass'] else '×'}" for k, v in g.items() if isinstance(v, dict)))
    if not g["pass"] or "R12" not in ids:
        md = table(meta, g)
        (out / "r12.md").write_text(md)
        (out / "r12.json").write_text(json.dumps(plain({"meta": meta, "gates": g}), ensure_ascii=False, indent=1, default=str))
        print(md)
        return 0 if (g["pass"] or "R12" not in ids) else 1
    d = build(raw)
    d.vintage = {"longrun": {k: v.get("sha256") for k, v in man["longrun"].items()}, "ff": man["ff"].get(KF, {}).get("sha256")}
    S = signals(d)
    A = assets(d)
    preds = g3_predict(S, d)
    log(f"신호·G3 예측 준비 ({time.time() - t0:.0f}초)")
    decs = {c["name"]: decisions(d, S, c, preds) for c in cs}
    struct = {c["name"]: structure(decs[c["name"]], per(min(decs[c["name"]])) + 1, per(EVAL_END)) for c in cs}
    excluded = [n for n, v in struct.items() if v < STRUCT_BAR]
    n_eff = ROUND_TRIALS - len(excluded)
    ex_hash = hashlib.sha256(",".join(excluded).encode()).hexdigest()[:8]
    if store is not None:
        store.put_json("lab/r12/cells.json", {"hash": meta["cells_hash"], "plan": PLAN_ISSUE, "cells": cs, "structure": struct, "excluded": excluded})
    conn = fresh_conn(conn)
    before = lock_count(conn)
    oneshot.acquire(conn, KEY, plan=PLAN_ISSUE, period=PERIOD, sha=sha, data_version=f"cells:{meta['cells_hash']}|excl:{len(excluded)}:{ex_hash}", reason=reason)
    n_trials = PREV_TRIALS + n_eff * (before + 1)
    meta.update({"n_trials": n_trials, "excluded": len(excluded), "measured": n_eff})
    if reason:
        meta["rerun"] = {"reason": reason, "run_no": before + 1}
    rows, navs, extra = {}, {}, {}
    for i, c in enumerate(cs):
        n = c["name"]
        if n in excluded:
            continue
        try:
            dec = decs[n]
            nav, info, start = book(d, A, dec, cost_series(d))
            bench = bench_of(d, A, start)
            mw = month_weights(dec, pd.period_range(per(start), per(EVAL_END), freq="M"))
            rows[n] = score(nav, bench, start, info, mw)
            navs[n] = nav
            extra[n] = (dec, start, nav, bench)
        except Exception as e:  # noqa: BLE001 — 오류 난 칸도 센다
            rows[n] = {"error": f"{type(e).__name__}: {str(e)[:120]}"}
        if (i + 1) % 20 == 0:
            log(f"{i + 1}/{len(cs)}칸 ({time.time() - t0:.0f}초)")
    bench_all = bench_of(d, A, A.index[A.index.searchsorted(DISC_START)])
    gate = gate_cells(rows, navs, bench_all, cs, n_trials)
    by = {c["name"]: c for c in cs}
    for n, gc in gate["cells"].items():
        if not gc.get("pass123"):
            gc["pass"] = False
            continue
        dec, start, nav, bench = extra[n]
        try:
            gc["sel"] = selection(d, A, dec, nav, start)
            gc["rob"] = robustness(d, A, dec, start, bench, by[n], rows[n]["switches_per_year"])
            gc["pass"] = bool(gc["sel"]["alpha"] >= ALPHA_BAR and gc["sel"]["vs_mix"] > 0 and gc["rob"]["ok"])
        except Exception as e:  # noqa: BLE001 — 못 재면 올리지 않는다
            gc["pass"], gc["why"] = False, f"{type(e).__name__}: {str(e)[:120]}"
    gate["promote"] = promote_list(gate, rows, cs)
    log(f"관문 1~3 통과 {sum(1 for v in gate['cells'].values() if v.get('pass123'))}칸 · 4·5까지 {sum(1 for v in gate['cells'].values() if v.get('pass'))}칸 · 올림 {len(gate['promote'])}칸")
    if store is not None:
        store.put_json("lab/r12/promote.json", {"plan": PLAN_ISSUE, "cells_hash": meta["cells_hash"], "promote": [{"name": n, "cell": by[n]} for n in gate["promote"]]})
    conn = fresh_conn(conn)
    if conn is not None:
        from quant.lab.registry import DbRegistry, Experiment
        reg = DbRegistry(conn)
        dv = "longrun+ff:" + ",".join(sorted({v.get("vintage") or "" for v in man["longrun"].values()} | {man["ff"].get(KF, {}).get("vintage") or ""}))
        for n, r in rows.items():
            m = {k: v for k, v in r.items() if not k.startswith("_")} | {"gate": plain(gate["cells"].get(n)), "n_trials": n_trials, "domain": "discovery",
                                                                        "family": by[n]["family"], "hash": by[n]["hash"], "structure": struct[n]}
            reg.add(Experiment(f"R12_{n}", by[n]["id"], {"plan": PLAN_ISSUE, "round": 12, "cell": {k: v for k, v in by[n].items() if k != "name"}},
                               PERIOD, dv, sha, plain(m), False))
        conn.commit()
    meta["elapsed_s"] = round(time.time() - t0)
    md = table(meta, g, struct, rows, gate, cs)
    (out / "r12.md").write_text(md)
    (out / "r12.json").write_text(json.dumps(plain({"meta": meta, "gates": g, "structure": struct, "gate": gate, "rows": rows}), ensure_ascii=False, indent=1, default=str))
    print(md)
    return 0
