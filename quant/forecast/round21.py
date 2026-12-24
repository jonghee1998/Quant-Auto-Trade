"""21차(Fable 설계 #556) — A1 가치·모멘텀·추세 점수 합치기(새 가족 V). lab-kr `ids=R21_GATES`·`R21`(·`R21C`).

질문: 늘 미국 주식 100%로 있으면서, 국내 ETF로 살 수 있는 그릇(나스닥100·배당·퀄리티·업종 3개 + 시장 U) 가운데
가치(그릇 자신의 과거 대비 싸고 비싼 정도)·12-1 모멘텀·10개월 추세 세 순위를 같은 비중으로 더해 상위 2개를 들면
비용을 빼고 시장 보유를 이기나. 그리고 그 몫이 이미 잰 모멘텀이 아니라 가치를 더한 데서 나오나(V0과 비교).
발견 1936-07~1999-12(켄 프렌치 일 자료, 2000-01-01 뒤 줄은 읽지 않음 — `round11.DiscoveryCut`).

- 그릇(긴 대리 → 국내 실행 ETF): HITEC(12산업 BusEq → 나스닥100) · ENRGY·MONEY·MANUF(12산업 → S&P500 에너지·금융·산업재) ·
  BIGVAL(6 Portfolios 'BIG HiBM' → 미국배당다우존스) · QUAL(OP 'Hi 30' → 미국 퀄리티) · U(시장 = Mkt−RF + RF, 고를 수 있는 그릇이자 기준).
- 가치 v = ln(그릇 BE/ME ÷ 시장 BE/ME)의 늘어나는 창 z 점수(연 관측 10개 이상, t년 값은 t년 7월 1일부터). U는 0.
  시장 BE/ME = 12산업 BE/ME를 그해 6월 시가총액(기업 수 × 평균 크기)으로 가중.
- 모멘텀 m = 12-1개월 (그릇 − 시장) 로그수익(U는 0). 추세 r = ln(총수익 지수) − 결정 달을 포함한 최근 10개 달말 ln 값의 평균.
- V1_VMT = (v·m·r 순위 평균), V0_MT = (m·r 순위 평균, 비교 팔·올리지 않음). 순위는 그날 자격 그릇 사이 백분위, 동점은 이름순.
- E1: 4개 묶음(각 1/4)이 1·4·7·10월 마지막 거래일 가운데 자기 달에만 다시 고른다(첫 결정에는 넷이 함께 연다).
  E2: 이미 든 그릇은 점수 3위 안이면 그대로, 빠진 자리만 위에서 채운다. 묶음 안은 고를 때만 50:50.
  결정 → 다음 거래일 종가 체결 → 그다음 날부터 수익(`round11.book`). 편도 0.15%, 보수 차이 연 0.20%p(U 아닌 그릇 몫에만).
- 시도 수: DSR N = 이번 라운드에서 잰 칸 수 + 가족 V 예전 칸 10(11차 A6_IVM 8 + 13차 A4_VM·B2_TILT_VM 2).
  프로그램 전체 N(676 + 잰 칸)과 11차 B1_SROT 36칸을 더한 N은 보고만.
- 주문 코드 없음. 공개 결과에는 수익률·비율·건수·날짜·미국 지수 이름만(국내 ETF 이름·코드 없음).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from dataclasses import dataclass

import numpy as np
import pandas as pd

from quant.lab import multitest as MT
from quant.lab import s0 as S0
from quant.lab import windows as W

from . import round11 as R11
from . import round13 as R13
from . import round17 as R17
from . import round19 as R19

PLAN_ISSUE = 556
PREV_TRIALS = 676
KEY = "R21"
PERIOD = "dev"
DISC_END = R11.DISC_END                      # 1999-12-31
FIRST_DEC = pd.Timestamp("1936-07-01")       # 첫 결정 달(그 달 마지막 거래일 이후 첫 자격 날)
HALF_SPLIT = pd.Timestamp("1968-01-01")      # 앞 1936-07~1967-12 · 뒤 1968-01~1999-12
END_EARLY = pd.Timestamp("1998-12-31")       # 보고: 끝 민감도
FX_FIRST = pd.Timestamp("1981-04-01")        # 보고: 원화 판
CONF_FIRST = pd.Timestamp("2000-01-01")      # 확인 R21C: 2000-01~2025-06(결정은 1936년부터 이어서)
ETF_FIRST = pd.Timestamp("2002-01-01")       # 확인 ETF 판 시작
OUT_PAPER = pd.Timestamp("2007-01-01")       # 확인 관문: 2007-01~2025-06 사슬 차이 > 0
CONF_WIN_BAR = 0.50
LAST = R17.LAST
COST = 0.0015
FEE = 0.0020
OLD_COST, OLD_COST_END = R19.OLD_COST, R19.OLD_COST_END   # 1975-05 전 편도 0.50% 판
REF_START = R17.REF_START
TOP, BAND = 2, 3
SLEEVE_MONTHS = (1, 4, 7, 10)
MIN_BM_YEARS = 10
TREND_M = 10
MOM_M = 11                                   # 12-1: t−11~t−1의 11개 달
DELAY_LATE = 5                               # 5거래일 늦게(T+6 체결)
HAC_LAGS = 12
FAMILY_PREV = 10
ROUND_CELLS = 2
SROT_CELLS = 36                              # 보고: 11차 B1_SROT까지 더한 N
MIN_BOWLS = 6                                # U 포함 6개 미만이면 닫는다(설계 #556)
SEED = 20261219
FAMILY = {"V": "그릇·나라 사이를 가치와 모멘텀을 합쳐 고르기(11차 A6_IVM 8 + 13차 A4_VM·B2_TILT_VM 2)"}

MKT_FILE = "F-F_Research_Data_Factors_daily"
IND_D, IND_M = "12_Industry_Portfolios_daily", "12_Industry_Portfolios"
P6_D, P6_M = "6_Portfolios_2x3_daily", "6_Portfolios_2x3"
OP_D, OP_M = "Portfolios_Formed_on_OP_Daily", "Portfolios_Formed_on_OP"
BOWLS = {"HITEC": (IND_D, IND_M, "BusEq"), "ENRGY": (IND_D, IND_M, "Enrgy"), "MONEY": (IND_D, IND_M, "Money"),
         "MANUF": (IND_D, IND_M, "Manuf"), "BIGVAL": (P6_D, P6_M, "BIG HiBM"), "QUAL": (OP_D, OP_M, "Hi 30")}
U = "U"
ALL = list(BOWLS) + [U]
ETF = {"HITEC": "QQQ", "ENRGY": "XLE", "MONEY": "XLF", "MANUF": "XLI", "BIGVAL": "SCHD", "QUAL": "QUAL", U: "SPY"}
FILES = [MKT_FILE, IND_D, IND_M, P6_D, P6_M, OP_D, OP_M]


# ---------------------------------------------------------------- 칸

def cells() -> list[dict]:
    """설계 #556 표 그대로(수익을 보기 전에 고정)."""
    base = {"top": TOP, "band": BAND, "sleeves": list(SLEEVE_MONTHS), "min_bm_years": MIN_BM_YEARS, "trend_m": TREND_M,
            "mom": "12-1", "cost": COST, "fee": FEE, "family": "V", "prev": FAMILY_PREV}
    cs = [
        {"name": "V1_VMT", "parts": ["v", "m", "r"], **base,
         "hyp": "가치(자기 과거 대비)·12-1 모멘텀·10개월 추세의 그릇 간 순위를 1/3씩 더한 점수로 상위 2개를 들면, 비용 뒤 1936-07~1999-12 "
                "미국 시장 보유보다 1년 구간 55% 이상에서 낫고 사슬이 높으며, 가치를 뺀 같은 규칙(V0)보다도 사슬이 높다"},
        {"name": "V0_MT", "parts": ["m", "r"], **base, "arm": True,
         "hyp": "V1과 같고 가치만 뺀 판(비교 팔, 올리지 않음) — V1의 이득이 가치에서 오는지를 가른다"},
    ]
    for c in cs:
        c["id"] = c["hyp"]
        c["hash"] = hashlib.sha256(json.dumps({x: y for x, y in c.items() if x not in ("name", "id")}, sort_keys=True,
                                              ensure_ascii=False).encode()).hexdigest()[:12]
    return cs


def cells_hash(cs: list[dict]) -> str:
    return hashlib.sha256(json.dumps([[c["name"], c["hash"]] for c in cs]).encode()).hexdigest()[:12]


# ---------------------------------------------------------------- 표 찾기(켄 프렌치 파일마다 표 이름이 조금씩 다르다)

def _norm(s) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s).lower())


def find_section(long: pd.DataFrame | None, kind: str) -> tuple[str | None, str | None]:
    """kind: 'beme'(값 가중 평균 BE/ME — 연 표를 먼저, 없으면 달 표) · 'firms'(기업 수, 달) · 'size'(평균 크기, 달) → (표 이름, 빈도)."""
    if long is None or not len(long):
        return None, None
    secs = long[["section", "freq"]].drop_duplicates()
    rows = [(s, f, _norm(s)) for s, f in secs.itertuples(index=False)]
    if kind == "beme":
        for want in ("A", "M"):
            hit = [s for s, f, n in rows if f == want and "beme" in n and "sum" not in n and ("average" in n or "valueweight" in n)]
            if hit:
                return hit[0], want
        return None, None
    if kind == "firms":
        hit = [s for s, f, n in rows if f == "M" and "numberoffirms" in n]
    else:
        hit = [s for s, f, n in rows if f == "M" and ("firmsize" in n or "marketcap" in n)]
    return (hit[0], "M") if hit else (None, None)


def bm_table(long: pd.DataFrame | None, *, lead_months: int = 0, end: pd.Timestamp = DISC_END) -> tuple[pd.DataFrame, dict]:
    """BE/ME 연 값 → '쓸 수 있는 날' × 이름. 연 표는 t년 값을 t년 7월 1일부터(`round11.load_annual`), 달 표만 있으면 t년 7월 값을
    그 달 말부터 쓴다. lead_months: 검사의 힘 확인용(값을 그만큼 일찍 쓰는 판 — 진짜 판은 0)."""
    sec, freq = find_section(long, "beme")
    if sec is None:
        return pd.DataFrame(), {"section": None}
    if freq == "A":
        w = R11.load_annual(long, sec, end=pd.Timestamp("2100-01-01"))
    else:
        d = long[(long["freq"] == "M") & (long["section"] == sec)]
        w = d.pivot_table(index="date", columns="series", values="value", aggfunc="last").sort_index()
        w.columns = [str(c).strip() for c in w.columns]
        w = w[pd.DatetimeIndex(w.index).month == 7]
    w = w.where(w > 0)
    if lead_months:
        w.index = pd.DatetimeIndex(w.index) - pd.DateOffset(months=lead_months)
    return w.loc[:end], {"section": sec, "freq": freq}


def market_bm(long: pd.DataFrame | None, *, lead_months: int = 0, end: pd.Timestamp = DISC_END) -> tuple[pd.Series, dict]:
    """시장 BE/ME(연도 → 값) = 12산업 BE/ME를 그해 6월 시가총액(기업 수 × 평균 크기)으로 가중한 평균(빠진 산업은 1개까지 허용).
    쓸 수 있는 날은 산업 BE/ME와 같다(연도로 잇는다). lead_months는 검사의 힘 확인용."""
    bm, info = bm_table(long, lead_months=lead_months, end=end)
    fs, _ = find_section(long, "firms")
    zs, _ = find_section(long, "size")
    info = info | {"firms": fs, "size": zs}
    if bm.empty or fs is None or zs is None:
        return pd.Series(dtype=float), info
    from quant.ingest.french import wide
    n = wide(long, fs, "M")
    z = wide(long, zs, "M")
    n.columns = [str(c).strip() for c in n.columns]
    z.columns = [str(c).strip() for c in z.columns]
    cap = n * z
    cap = cap[pd.DatetimeIndex(cap.index).month == 6]
    cap.index = pd.DatetimeIndex(cap.index).year
    years = (pd.DatetimeIndex(bm.index) + pd.DateOffset(months=lead_months)).year
    out = {}
    for y, (_, v) in zip(years, bm.iterrows()):
        if y not in cap.index:
            continue
        w = cap.loc[y].reindex(bm.columns)
        ok = w.notna() & v.notna() & (w > 0)
        if ok.sum() >= max(1, len(bm.columns) - 1):
            out[int(y)] = float((w[ok] * v[ok]).sum() / w[ok].sum())
    return pd.Series(out, dtype=float).sort_index(), info


# ---------------------------------------------------------------- 자료(여기서 자른다)

@dataclass
class Data:
    days: pd.DatetimeIndex
    mkt: pd.Series               # 일 시장 수익
    rf: pd.Series
    R: pd.DataFrame              # 그릇 6개 + U 일 수익
    x: pd.DataFrame              # 쓸 수 있는 날 × 그릇: ln(그릇 BE/ME ÷ 시장 BE/ME)
    bm_info: dict
    end: pd.Timestamp


def _daily(raw: dict, f: str, end: pd.Timestamp) -> pd.DataFrame:
    long = raw[f]
    return R11.load_daily(long, R13.vw_section(long, "D"), end)


def build(raw: dict, *, end: pd.Timestamp = DISC_END, lead_months: int = 0) -> Data:
    """raw: 파일 이름 → 긴 표. 모든 표를 end에서 자른다. lead_months는 검사의 힘 확인용(BE/ME를 일찍 쓰는 판)."""
    f3 = R11.load_daily(raw[MKT_FILE], end=end)
    days = pd.DatetimeIndex(f3.index)
    rf = f3["RF"]
    mkt = f3["Mkt-RF"] + rf
    tabs = {f: _daily(raw, f, end).reindex(days) for f in dict.fromkeys(b[0] for b in BOWLS.values())}
    R = pd.DataFrame({b: tabs[f][c] for b, (f, _, c) in BOWLS.items()}, index=days)
    R[U] = mkt
    mbm, minfo = market_bm(raw.get(IND_M), lead_months=lead_months, end=end)
    xs, info = {}, {"market": minfo | {"years": int(len(mbm)), "first": int(mbm.index[0]) if len(mbm) else None}}
    for b, (_, fm, c) in BOWLS.items():
        tab, ti = bm_table(raw.get(fm), lead_months=lead_months, end=end)
        if tab.empty or c not in tab.columns or mbm.empty:
            info[b] = ti | {"years": 0}
            continue
        s = tab[c].dropna()
        yrs = (pd.DatetimeIndex(s.index) + pd.DateOffset(months=lead_months)).year
        m = pd.Series(mbm.reindex(yrs).to_numpy(float), index=s.index)
        with np.errstate(divide="ignore", invalid="ignore"):
            xs[b] = np.log(s / m)
        xs[b] = xs[b].replace([np.inf, -np.inf], np.nan).dropna()
        info[b] = ti | {"years": int(len(xs[b])), "first": str(xs[b].index[0].date()) if len(xs[b]) else None}
    x = pd.DataFrame(xs).sort_index()
    R11.assert_cut(mkt, rf, R, x if len(x) else None, end=end)
    return Data(days, mkt, rf, R, x, info, end)


def level(r: pd.Series) -> pd.Series:
    return (1 + r.fillna(0.0)).cumprod()


# ---------------------------------------------------------------- 점수

def decision_days(d: Data) -> list[pd.Timestamp]:
    """1·4·7·10월 마지막 거래일(첫 결정 달 1936-07부터)."""
    me = d.days[R11.month_ends(d.days)]
    return [t for t in me if t >= FIRST_DEC and t.month in SLEEVE_MONTHS and t <= d.end]


def _month_tables(d: Data) -> tuple[pd.DataFrame, pd.DataFrame]:
    """달 × 그릇: (그릇 − 시장) 로그수익(빈 날이 낀 달은 빈 값), 달말 ln 총수익 지수(그릇 첫 날 앞은 빈 값)."""
    M = R11.monthly(d.R)
    with np.errstate(invalid="ignore"):
        rel = np.log1p(M).sub(np.log1p(M[U]), axis=0)
    lv = pd.DataFrame(index=d.days, columns=d.R.columns, dtype=float)
    for c in d.R.columns:
        f = d.R[c].first_valid_index()
        if f is None:
            continue
        x = np.log(level(d.R[c]))
        lv[c] = x.where(d.days >= f)
    return rel, lv.iloc[R11.month_ends(d.days)]


def score_frames(d: Data) -> dict[pd.Timestamp, pd.DataFrame]:
    """결정 날 T → 그릇 × (v, m, r, 자격). T까지 알 수 있는 값만 쓴다."""
    rel, lvm = _month_tables(d)
    mom = rel.shift(1).rolling(MOM_M, min_periods=MOM_M).sum()
    trend = lvm - lvm.rolling(TREND_M, min_periods=TREND_M).mean()
    out = {}
    for T in decision_days(d):
        k = lvm.index.searchsorted(T, side="right") - 1
        if k < 0:
            continue
        t_m = lvm.index[k]
        f = pd.DataFrame(index=ALL, columns=["v", "m", "r"], dtype=float)
        xs = d.x[d.x.index <= T]
        for b in BOWLS:
            s = xs[b].dropna() if b in xs.columns else pd.Series(dtype=float)
            if len(s) >= MIN_BM_YEARS and s.std(ddof=1) > 0:
                f.at[b, "v"] = float((s.iloc[-1] - s.mean()) / s.std(ddof=1))
        f.at[U, "v"] = 0.0
        mi = mom.index.searchsorted(T, side="right") - 1
        for b in BOWLS:
            f.at[b, "m"] = float(mom.iloc[mi][b]) if mi >= 0 else np.nan
        f.at[U, "m"] = 0.0
        for c in ALL:
            f.at[c, "r"] = float(trend.loc[t_m, c]) if pd.notna(d.R[c].get(T, np.nan)) else np.nan
        f["elig"] = f[["v", "m", "r"]].notna().all(axis=1)
        out[T] = f
    return out


def scores(frames: dict[pd.Timestamp, pd.DataFrame], parts: list[str], allowed: list[str]) -> dict[pd.Timestamp, pd.Series]:
    """자격 그릇 사이 백분위 순위의 평균(자격 = v·m·r 셋이 다 있음 — V0도 같은 자격으로 V1과 같은 그릇 집합)."""
    out = {}
    for T, f in frames.items():
        g = f.loc[[c for c in allowed if c in f.index]]
        g = g[g["elig"]]
        if len(g) < TOP + 1:
            continue
        rk = pd.DataFrame({p: g[p].rank(pct=True) for p in parts})
        out[T] = rk.mean(axis=1)
    return out


def _order(s: pd.Series) -> list[str]:
    return sorted(s.index, key=lambda b: (-float(s[b]), b))


def pick(s: pd.Series, held: list[str] | None) -> list[str]:
    """E2: 든 그릇은 점수 3위 안이면 그대로, 빠진 자리만 위에서 채운다(동점은 이름순)."""
    order = _order(s)
    keep = [b for b in order[:BAND] if held and b in held][:TOP]
    rest = [b for b in order if b not in keep][: TOP - len(keep)]
    return sorted(keep + rest, key=order.index)


def sleeve_decisions(sc: dict[pd.Timestamp, pd.Series]) -> list[dict]:
    """E1: 묶음 4개(1·4·7·10월). 첫 결정 날에 넷을 함께 열고, 그 뒤는 자기 달에만."""
    ts = sorted(sc)
    decs = [dict() for _ in SLEEVE_MONTHS]
    if not ts:
        return decs
    held: list[list[str] | None] = [None] * len(SLEEVE_MONTHS)
    first = ts[0]
    for T in ts:
        for k, mo in enumerate(SLEEVE_MONTHS):
            if T != first and T.month != mo:
                continue
            p = pick(sc[T], held[k])
            held[k] = p
            decs[k][T] = {b: 1.0 / TOP for b in p}
    return decs


# ---------------------------------------------------------------- 장부

def run_book(d: Data, decs: list[dict], *, cost=COST, fee: float = FEE, delay: int = 0, weights: bool = False) -> tuple[pd.Series, dict]:
    """묶음마다 `round11.book`(d 결정 → d+1 체결 → d+2부터 수익)을 돌려 평가액을 같은 몫(1/4)으로 더한다. 보수 차이는 U 아닌 그릇에만."""
    days = d.days
    navs, infos = [], []
    starts = [min(x) for x in decs if x]
    if not starts:
        return pd.Series(dtype=float), {"turnover_per_year": float("nan"), "nonu_share": float("nan"), "switches_per_year": float("nan")}
    i0 = days.searchsorted(min(starts))
    if i0 + 1 + delay >= len(days):
        return pd.Series(dtype=float), {"turnover_per_year": float("nan"), "nonu_share": float("nan"), "switches_per_year": float("nan")}
    start = days[i0 + 1 + delay]
    extra = {b: fee for b in BOWLS}
    for dec in decs:
        dd = R19.shift_dec(days, dec, delay) if delay else dec
        nav, info = R11.book(d.R[ALL], d.rf, dd, start, cost, 0.0, extra_fee=extra, weights=True)
        navs.append(nav)
        infos.append(info)
    nav = pd.concat(navs, axis=1).mean(axis=1)
    share = float(np.mean([1.0 - info["weights"][U].mean() for info in infos]))
    out = {"turnover_per_year": float(np.mean([i["turnover_per_year"] for i in infos])),
           "switches_per_year": float(np.mean([i["switches_per_year"] for i in infos])), "nonu_share": share,
           "sleeves": navs}
    if weights:
        out["weights"] = [i["weights"] for i in infos]
    return nav, out


def ew_book(d: Data, frames: dict, allowed: list[str]) -> pd.Series:
    """고루 들기: 첫 결정 날과 그 뒤 해마다 12월 마지막 거래일에 그날 자격 그릇을 같은 비중(1월 첫 거래일 체결에만 맞춤)."""
    ts = sorted(frames)
    sc = scores(frames, ["m"], allowed)
    if not sc:
        return pd.Series(dtype=float)
    first = min(sc)
    me = d.days[R11.month_ends(d.days)]
    dec = {}
    for t in [first] + [t for t in me if t > first and t.month == 12]:
        k = max((x for x in ts if x <= t), default=None)
        if k is None:
            continue
        g = frames[k].loc[[c for c in allowed if c in frames[k].index]]
        el = list(g.index[g["elig"].to_numpy(bool)])
        if el:
            dec[t] = {b: 1.0 / len(el) for b in el}
    i = d.days.searchsorted(first)
    return R11.book(d.R[ALL], d.rf, dec, d.days[i + 1], COST, 0.0, extra_fee={b: FEE for b in BOWLS})[0]


def chain_diff(nav: pd.Series, ref: pd.Series, c_cell=COST, c_ref: float = REF_START) -> float:
    return R19.chain_diff(nav, ref, c_cell, c_ref)


def chain_vs(nav: pd.Series, other: pd.Series) -> float:
    return R19.chain_vs(nav, other, COST)


def ann_cost(info: dict) -> float:
    t, s = info.get("turnover_per_year"), info.get("nonu_share")
    if t is None or t != t or s is None or s != s:
        return float("nan")
    return float(t) * COST + FEE * float(s)


def precheck(d: Data, cell: dict, decs: list[dict], n_bowls: int) -> dict:
    """S0(실제 TE·회전 — 장부는 돌리되 평균 수익은 출력하지 않는다). N = 라운드 2 + 가족 10, 정보비율 상한 = 그릇 수(U 포함)."""
    nav, info = run_book(d, decs)
    live = nav.dropna()
    if len(live) < 260:
        return {"measure": False, "why": "장부가 1년 미만"}
    ex = R13.monthly_ex(live, level(d.mkt).reindex(live.index))
    yrs = W.years_between(live.index[0], live.index[-1])
    a = S0.s0(R17.ann_te(ex), yrs, ann_cost(info), ROUND_CELLS + cell["prev"], ir=S0.ir_cap(n_bowls))
    a["mu_over_c"] = a["mu_star"] / a["cap"] if a["cap"] else float("nan")
    a["pass_07c_report"] = bool(a["mu_star"] <= 0.7 * a["cap"])          # 판정 #554 ③ — 사람이 채택하지 않음(2026-12-19), 보고만
    why = "잰다" if a["pass"] else f"S0 μ* {a['mu_star']:.2%} > c {a['cap']:.2%}"
    return {"measure": a["pass"], "s0": a, "why": why, "start": str(live.index[0].date()), "turnover_per_year": info.get("turnover_per_year"),
            "nonu_share": info.get("nonu_share"), "bowls": n_bowls}


# ---------------------------------------------------------------- 재기

def measure(d: Data, cell: dict, frames: dict, allowed: list[str], *, fx: pd.Series | None = None) -> dict:
    sc = scores(frames, cell["parts"], allowed)
    decs = sleeve_decisions(sc)
    nav, info = run_book(d, decs)
    ref = level(d.mkt)
    out = R17.score(nav, ref, COST)
    out["half1"] = R17.slice_chain(nav, ref, None, HALF_SPLIT - pd.Timedelta(days=1), COST)
    out["half2"] = R17.slice_chain(nav, ref, HALF_SPLIT, None, COST)
    out["split"] = str(HALF_SPLIT.date())
    out.update({k: v for k, v in info.items() if k not in ("sleeves", "weights")})
    out["decisions"] = sum(len(x) for x in decs)
    out["cost_x2"] = chain_diff(run_book(d, decs, cost=2 * COST)[0], ref, 2 * COST)
    cs_ = R19.cost_series(d.days)
    out["old_cost"] = chain_diff(run_book(d, decs, cost=cs_)[0], ref, cs_)
    out["delay5"] = chain_diff(run_book(d, decs, delay=DELAY_LATE)[0], ref, COST)
    ew = ew_book(d, frames, allowed)
    out["vs_ew"] = chain_vs(nav, ew)
    loo = {}
    for b in [x for x in allowed if x != U]:
        rest = [x for x in allowed if x != b]
        loo[b] = chain_diff(run_book(d, sleeve_decisions(scores(frames, cell["parts"], rest)))[0], ref)
    out["loo"], out["loo_min"] = loo, (min(loo.values()) if loo else float("nan"))
    y = R17.monthly(nav) - R17.monthly(ref.loc[nav.dropna().index[0]:])
    X = pd.DataFrame({"ew_mkt": R17.monthly(ew) - R17.monthly(ref.loc[ew.dropna().index[0]:])}) if len(ew.dropna()) else pd.DataFrame()
    out["hac"] = R17.hac_alpha(y, X, lags=HAC_LAGS) if len(X) else {"unavailable": "고루 들기 없음"}
    # 보고만
    out["sleeve_chain_report"] = {str(mo): chain_diff(s, ref) for mo, s in zip(SLEEVE_MONTHS, info.get("sleeves", []))}
    out["end_1998_report"] = R17.slice_chain(nav, ref, None, END_EARLY, COST)
    out["mdd_ref"] = W.max_drawdown(ref.loc[nav.dropna().index[0]:]) if len(nav.dropna()) else float("nan")
    if fx is not None and len(fx):
        f = fx.reindex(d.days).ffill()
        n2 = nav.loc[FX_FIRST:].dropna()
        out["krw_report"] = chain_diff((n2 * f).dropna(), (ref * f).dropna()) if len(n2) else None
    else:
        out["krw_report"] = None
    live = nav.dropna()
    starts = W.month_starts(live.index)
    out["_wr"], out["_wb"] = R19.pair(nav, ref, COST)
    try:
        out["_wr3"] = W.window_returns(live, starts, pd.Series(COST, index=live.index), months=36)
        out["_wb3"] = W.window_returns(ref.reindex(live.index).ffill(), starts, pd.Series(REF_START, index=live.index), months=36)
    except Exception:  # noqa: BLE001 — 보고만
        out["_wr3"] = out["_wb3"] = None
    out["_nav"], out["_decs"], out["_ew"] = nav, decs, ew
    return out


def dsr_for(rows: dict, n: int) -> dict:
    ok = {k: v["_ex_monthly"] for k, v in rows.items() if "error" not in v}
    return MT.dsr_cells(ok, {k: "V" for k in ok}, n) if ok else {}


def gate_cells(rows: dict, runs_before: int = 0) -> dict:
    """발견 관문(설계 #556 '통과 기준'). V0은 비교 팔이라 판정·올림 대상이 아니다(표에는 같은 칸을 보고)."""
    k = len(rows)
    n_dsr = k + FAMILY_PREV
    dsr = dsr_for(rows, n_dsr)
    dsr_all = dsr_for(rows, PREV_TRIALS + k * (runs_before + 1))
    dsr_srot = dsr_for(rows, n_dsr + SROT_CELLS)
    out = {}
    for n, r in rows.items():
        if "error" in r:
            out[n] = {"pass": False, "why": r["error"]}
            continue
        v = W.verdict(r["_wr"], r["_wb"], dsr.get(n, float("nan")), rule_w3=r.get("_wr3"), bench_w3=r.get("_wb3"))
        g = {"ⓐ 1년 이긴 비율 ≥ 55%": v["checks"]["a_win_1y"], "ⓑ 사슬 > 시장": v["checks"]["b_chain_1y"], "ⓒ DSR ≥ 0.5": v["checks"]["c_dsr"],
             "앞 절반 > 시장": r["half1"] > 0, "뒤 절반 > 시장": r["half2"] > 0, "비용 2배 > 시장": r["cost_x2"] > 0,
             "1975-05 전 0.50% > 시장": r["old_cost"] > 0, "최고 12개월 뺌 > 시장": r["chain_diff_no_block"] > 0,
             "5거래일 늦춤 > 시장": r["delay5"] > 0, "고루 들기보다 높음": r["vs_ew"] > 0, "하나씩 뺀 판 모두 > 시장": r["loo_min"] > 0,
             "HAC 남는 이득 > 0": (r["hac"].get("alpha_ann") if isinstance(r.get("hac"), dict) else None) is not None
                                  and r["hac"].get("alpha_ann", float("nan")) > 0}
        if n == "V1_VMT":
            g["가치의 몫: V1 사슬 > V0"] = r.get("vs_v0", float("nan")) > 0
        g = {a: bool(b) for a, b in g.items()}
        out[n] = {"gates": g, "pass": all(g.values()) and n == "V1_VMT", "dsr": dsr.get(n), "n_dsr": n_dsr,
                  "dsr_program_report": dsr_all.get(n), "dsr_with_srot_report": dsr_srot.get(n), "verdict_report": v["report"],
                  "arm": n != "V1_VMT"}
    return {"cells": out, "n_round": k}


def promote(gate: dict) -> str | None:
    return "V1_VMT" if gate["cells"].get("V1_VMT", {}).get("pass") else None


def n_program(k: int, runs_before: int = 0) -> int:
    return PREV_TRIALS + k * (runs_before + 1)


# ---------------------------------------------------------------- 자료 관문(수익 안 봄)

def g_files(raw: dict, man: dict) -> dict:
    miss = [f for f in FILES if f not in raw or raw[f] is None or not len(raw[f])]
    sha = [f for f in FILES if not (man.get(f) or {}).get("sha256")]
    secs = {f: sorted({f"{s} [{q}]" for s, q in raw[f][["section", "freq"]].drop_duplicates().itertuples(index=False)})
            for f in (IND_M, P6_M, OP_M) if f in raw and raw[f] is not None and len(raw[f])}
    return {"pass": not miss and not sha, "없는 파일": miss, "SHA 없는 파일": sha, "표 목록(달 파일)": secs,
            "받은 날": sorted({(man.get(f) or {}).get("vintage") for f in FILES} - {None})}


def g_bm(d: Data) -> dict:
    """G1: 그릇마다 BE/ME 연 값이 있는지(10개 이상), 시장 BE/ME를 만들었는지, 그릇 일 수익의 첫 날 뒤 빈 날 0인지."""
    bm_ok = [b for b in BOWLS if d.bm_info.get(b, {}).get("years", 0) >= MIN_BM_YEARS]
    gaps, first = {}, {}
    for c in ALL:
        f = d.R[c].first_valid_index()
        first[c] = str(f.date()) if f is not None else None
        gaps[c] = int(d.R[c].loc[f:DISC_END].isna().sum()) if f is not None else -1
    gap_ok = [c for c in ALL if gaps[c] == 0]
    usable = [b for b in bm_ok if b in gap_ok]
    return {"pass": bool(d.bm_info.get("market", {}).get("years", 0) >= MIN_BM_YEARS) and gaps[U] == 0 and len(usable) + 1 >= MIN_BOWLS,
            "BE/ME 있는 그릇": bm_ok, "BE/ME": d.bm_info, "빈 날(첫 날 뒤)": gaps, "첫 날": first, "쓸 수 있는 그릇": usable}


def g_cut(d: Data) -> dict:
    after = int((d.days > DISC_END).sum()) + int((d.R.index > DISC_END).sum()) + int((d.x.index > DISC_END).sum())
    return {"pass": after == 0, "2000년 뒤 줄": after, "마지막 날": str(d.days.max().date())}


def perturb_raw(raw: dict, t: pd.Timestamp, rng) -> dict:
    """원자료(긴 표) 단계에서 t 뒤에 '알려지는' 값을 이름마다 다른 수로 바꾼다 → build부터 다시. 수익은 −3~3배,
    BE/ME·기업 수·크기는 e^U(−1.1, 1.1)배(양수 유지). 연 표 줄(날짜 = t년 12월 31일)은 쓸 수 있는 날(t년 7월 1일) 기준으로 가른다."""
    out = {}
    for f, long in raw.items():
        if not isinstance(long, pd.DataFrame) or "series" not in long.columns:
            out[f] = long
            continue
        y = long.copy()
        dt = pd.to_datetime(y["date"])
        known = dt.where(y["freq"] != "A", pd.to_datetime(dt.dt.year.astype(str) + "-07-01"))
        m = (known > t).to_numpy()
        pos = y["section"].map(lambda s: any(w in _norm(s) for w in ("beme", "numberoffirms", "firmsize", "marketcap"))).to_numpy()
        names = y["series"].unique()
        fr = dict(zip(names, rng.uniform(-3, 3, size=len(names))))
        fp = dict(zip(names, np.exp(rng.uniform(-1.1, 1.1, size=len(names)))))
        mul = np.where(pos, y["series"].map(fp).to_numpy(float), y["series"].map(fr).to_numpy(float))
        y.loc[m, "value"] = y.loc[m, "value"].to_numpy() * mul[m]
        out[f] = y
    return out


def _shift_days(raw: dict) -> dict:
    """검사의 힘 확인용 '하루 당긴 판': 일 수익 줄의 날짜를 하루(한 거래일) 앞으로 당긴다 → 결정 날에 다음 날 수익이 보인다."""
    out = {}
    for f, long in raw.items():
        if not isinstance(long, pd.DataFrame) or "freq" not in long.columns:
            out[f] = long
            continue
        y = long.copy()
        dm = y["freq"] == "D"
        if dm.any():
            ds = pd.DatetimeIndex(sorted(pd.to_datetime(y.loc[dm, "date"]).unique()))
            back = dict(zip(ds[1:], ds[:-1]))
            y.loc[dm, "date"] = pd.to_datetime(y.loc[dm, "date"]).map(back)
            y = y[~(dm & y["date"].isna())]
        out[f] = y
    return out


def _same_dec(a: list[dict], b: list[dict], t: pd.Timestamp) -> bool:
    for x, y in zip(a, b):
        kx, ky = [k for k in x if k <= t], [k for k in y if k <= t]
        if kx != ky or any(x[k] != y[k] for k in kx):
            return False
    return True


def _same_sc(a: dict, b: dict, t: pd.Timestamp) -> bool:
    ka, kb = [k for k in a if k <= t], [k for k in b if k <= t]
    if ka != kb:
        return False
    return all(a[k].index.equals(b[k].index) and np.allclose(a[k].to_numpy(float), b[k].to_numpy(float), equal_nan=True) for k in ka)


def leak_test(raw: dict, allowed: list[str], *, n_dates: int = 4, seed: int = 556) -> dict:
    """G3: 't 뒤 원자료를 흔들어도 t까지의 점수·결정(V1·V0)이 같다' + 힘 확인(BE/ME 6개월 당긴 판·하루 당긴 판은 적어도 한 번 다름)."""
    rng = np.random.default_rng(seed)
    d = build(raw)
    fr = score_frames(d)
    base = {p: scores(fr, parts, allowed) for p, parts in (("V1", ["v", "m", "r"]), ("V0", ["m", "r"]))}
    dec = {p: sleeve_decisions(s) for p, s in base.items()}
    cand = [t for t in base["V1"] if pd.Timestamp("1950-01-01") <= t <= pd.Timestamp("1998-12-31")]
    if not cand:
        return {"pass": False, "why": "고를 날 없음"}
    pick_ = sorted(cand[i] for i in rng.choice(len(cand), size=min(n_dates, len(cand)), replace=False))
    hits = {"V1": 0, "V0": 0}
    for t in pick_:
        dp = build(perturb_raw(raw, t, rng))
        frp = score_frames(dp)
        for p, parts in (("V1", ["v", "m", "r"]), ("V0", ["m", "r"])):
            sp = scores(frp, parts, allowed)
            hits[p] += _same_sc(base[p], sp, t) and _same_dec(dec[p], sleeve_decisions(sp), t)
    lead = scores(score_frames(build(raw, lead_months=6)), ["v", "m", "r"], allowed)
    peek = scores(score_frames(build(_shift_days(raw))), ["v", "m", "r"], allowed)
    lead_same = _same_sc(base["V1"], lead, pick_[-1])
    peek_same = _same_sc(base["V1"], peek, pick_[-1])
    out = {"날": [str(t.date()) for t in pick_], "V1 같음": hits["V1"] / len(pick_), "V0 같음": hits["V0"] / len(pick_),
           "BE/ME 6개월 당긴 판 같음(힘)": lead_same, "하루 당긴 판 같음(힘)": peek_same}
    out["pass"] = bool(hits["V1"] == len(pick_) and hits["V0"] == len(pick_) and not lead_same and not peek_same)
    return out


def _nz(s) -> str:
    return re.sub(r"[\s\-\.·]", "", str(s or "")).upper()


def kr_vessel(name, index_name) -> str | None:
    """국내 상장 ETF 이름·기초지수 → 그릇. U = 국내 S&P500 대표형, QUAL = 미국 퀄리티(처음 재는 그릇), 나머지는 19차 규칙."""
    n, i = _nz(name), _nz(index_name)
    if any(_nz(w) in n for w in R19.KR_EXCLUDE):
        return None
    from quant.lab import s2 as S2
    if re.search(S2.REF_NAME_RE, R17._norm(name)) and not any(x in R17._norm(name) for x in S2.REF_EXCLUDE):
        return U
    if ("미국" in n and ("퀄리티" in n or "QUALITY" in n)) or "MSCIUSAQUALITY" in i or "S&P500QUALITY" in i:
        return "QUAL"
    b = R19.kr_bowl(name, index_name)
    return b if b in BOWLS else None


def g_s2(kr: pd.DataFrame | None) -> dict:
    from quant.lab import s2 as S2
    r = S2.count(kr, kr_vessel, ALL, LAST, min_vessels=MIN_BOWLS)
    return {"pass": bool(r.get("pass")) and U in (r.get("ok") or []), "ok": r.get("ok") or [], "vessels": r.get("vessels"),
            "why": r.get("why"), "days": r.get("days")}


def gates_all(raw: dict, man: dict, *, kr: pd.DataFrame | None) -> tuple[dict, Data | None, list[str]]:
    g = {"G0 파일·SHA": g_files(raw, man)}
    if not g["G0 파일·SHA"]["pass"]:
        g["pass"] = False
        return g, None, []
    d = build(raw)
    g["G1 BE/ME 표·빈 날"] = g_bm(d)
    g["G2 2000년 뒤 0줄"] = g_cut(d)
    s2 = g_s2(kr)
    g["G4 국내 실행(S2)"] = s2
    bowls = [c for c in ALL if c in s2["ok"] and (c == U or c in g["G1 BE/ME 표·빈 날"]["쓸 수 있는 그릇"])]
    g["실행 그릇"] = {"pass": len(bowls) >= MIN_BOWLS, "그릇": bowls, "수(U 포함)": len(bowls)}
    g["G3 원자료 흔들기"] = leak_test(raw, bowls if len(bowls) >= MIN_BOWLS else ALL)
    g["pass"] = all(v["pass"] for k, v in g.items() if isinstance(v, dict))
    return g, d, bowls


# ---------------------------------------------------------------- 읽기·표·실행

def plain(v):
    return R11.plain(v)


def load_raw(conn, store) -> dict:
    """켄 프렌치 파일(R2 `ff/`) + 판(manifest) + KRX ETF 전체(S2용, 2024-01~2025-06) + 원/달러(DB, 보고). 2025-07 뒤 줄은 읽자마자 버린다."""
    from quant.ingest import french as F
    raw = {f: x for f in FILES if (x := F.load(store, f)) is not None}
    for f, x in raw.items():
        raw[f] = x[pd.to_datetime(x["date"]) <= LAST]
    man = store.get_json("ff/manifest.json", {}) or {}
    out = {"ff": raw, "manifest": man, "kr": None, "fx": pd.Series(dtype=float)}
    try:
        from quant.kr import krx_index as KI
        kr = KI.load(store, "etf_all")
        if len(kr):
            kr = kr[(pd.to_datetime(kr["date"]) >= pd.Timestamp("2024-01-01")) & (pd.to_datetime(kr["date"]) <= LAST)]
        out["kr"] = kr
    except Exception:  # noqa: BLE001 — S2가 '자료 없음'으로 미달
        out["kr"] = None
    if conn is not None and hasattr(conn, "cursor"):
        with conn.cursor() as cur:
            cur.execute("""select distinct on (ref_date) ref_date, value from macro_series where series = 'DEXKOUS' and ref_date <= %s
                           order by ref_date, release_date desc""", (LAST.date(),))
            fx = pd.DataFrame(cur.fetchall(), columns=["date", "value"])
            out["fx"] = fx.set_index(pd.to_datetime(fx["date"]))["value"].astype(float).sort_index() if len(fx) else pd.Series(dtype=float)
    return out


def table(meta: dict, gates: dict, pre: dict | None = None, rows: dict | None = None, gate: dict | None = None, extra: dict | None = None) -> str:
    L = []
    if meta.get("rerun"):
        L += [f"다시 잼({meta['rerun']['run_no']}번째): {meta['rerun']['reason']} — 누적 N {meta.get('n_trials')}", ""]
    L += [f"# 21차(설계 #{PLAN_ISSUE}) 가치·모멘텀·추세 점수 합치기 · 코드 {meta.get('code_version')} · 칸 해시 {meta.get('cells_hash')}", "",
          f"잰 칸 {meta.get('measured', 0)} · 누적 N {meta.get('n_trials')} · DSR 시도 수 = 이번 라운드에서 잰 칸 수 + 가족 V 10, "
          f"프로그램 전체 N·B1_SROT 포함 N DSR은 보고 · 그릇 {meta.get('bowls')}", ""]
    if meta.get("note"):
        L += [f"**{meta['note']}**", ""]
    L += ["## 자료 관문(평균 수익은 출력하지 않음)", ""]
    for k, v in gates.items():
        if isinstance(v, dict):
            vv = {a: b for a, b in v.items() if a != "pass"}
            L.append(f"- {k}: {'○' if v.get('pass') else '×'} {json.dumps(plain(vv), ensure_ascii=False, default=str)[:3000]}")
    if pre:
        f2 = lambda x: "—" if x is None or x != x else f"{x:.2f}"  # noqa: E731
        L += ["", "## 수익 보기 전 S0(실제 TE·회전 — 장부는 돌리되 평균 수익은 보지 않음)", "",
              "| 칸 | 잼 | 시작 | N | 년수 | TE | 연 비용 | 문턱 | μ* | c | μ*/c | 0.7c(보고) | 이유 |", "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
        for n, p in pre.items():
            a = p.get("s0") or {}
            L.append(f"| {n} | {'○' if p.get('measure') else '×'} | {p.get('start', '—')} | {a.get('n', '—')} | {f2(a.get('years'))} | "
                     f"{R11.pct(a.get('te'))} | {R11.pct(a.get('cost'), 2)} | {f2(a.get('bar'))} | {R11.pct(a.get('mu_star'))} | "
                     f"{R11.pct(a.get('cap'))} | {f2(a.get('mu_over_c'))} | {'○' if a.get('pass_07c_report') else '×'} | {p.get('why')} |")
    if rows:
        f2 = lambda x: "—" if x is None or x != x else f"{x:.2f}"  # noqa: E731
        L += ["", "## 발견(1936-07~1999-12, 달러, 기준 미국 시장)", "",
              "| 칸 | 이긴 비율 | 사슬 차이 | DSR(N) | 앞 절반 | 뒤 절반 | 비용 2배 | 1975 전 0.50% | 12개월 뺌 | 5일 늦춤 | 고루 들기 대비 | "
              "하나씩 뺀 최소 | HAC 남는 이득 | V0 대비 | TE | 연 갈아타기 | 통과 |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
        for n, r in rows.items():
            if "error" in r:
                L.append(f"| {n} | 오류: {r['error']} |")
                continue
            g = (gate or {}).get("cells", {}).get(n, {})
            h = r.get("hac") if isinstance(r.get("hac"), dict) else {}
            L.append(f"| {n} | {R11.pct(r['win'], 0)} | {R11.pp(r['chain_diff'])} | {f2(g.get('dsr'))}({g.get('n_dsr', '—')}) | "
                     f"{R11.pp(r['half1'])} | {R11.pp(r['half2'])} | {R11.pp(r['cost_x2'])} | {R11.pp(r['old_cost'])} | "
                     f"{R11.pp(r['chain_diff_no_block'])} | {R11.pp(r['delay5'])} | {R11.pp(r.get('vs_ew'))} | {R11.pp(r.get('loo_min'))} | "
                     f"{R11.pp(h.get('alpha_ann'))} | {R11.pp(r.get('vs_v0'))} | {R11.pct(r['te'])} | {f2(r.get('switches_per_year'))} | "
                     f"{'비교 팔' if g.get('arm') else ('○' if g.get('pass') else '×')} |")
        if gate:
            L += ["", f"올림(R21C): {gate.get('promote') or '없음'}"]
    if extra:
        L += ["", "## 보고(판정에 쓰지 않음)", ""] + [f"- {k}: {json.dumps(plain(v), ensure_ascii=False, default=str)[:1500]}" for k, v in extra.items()]
    return "\n".join(L) + "\n"


def _write(out, name: str, md: str, js: dict) -> None:
    (out / f"{name}.md").write_text(md)
    (out / f"{name}.json").write_text(json.dumps(plain(js), ensure_ascii=False, indent=1, default=str))
    print(md)


def _strip(r: dict) -> dict:
    return {k: v for k, v in r.items() if not k.startswith("_")}


def run(conn, store, *, ids: set[str], sha: str, out, log=print) -> int:
    """R21_GATES: 관문·S2·S0(잠금 없음, 평균 수익 출력 없음). R21: 관문 → S0 → 칸 목록 저장 → 잠금 → V1·V0 1회 → 판정 → 기록.
    R21C: 올린 칸이 있을 때만 — 설계 #556 확인 절차(`run_confirm`)."""
    from quant.kr import oneshot
    from quant.kr.run import fresh_conn
    t_0 = time.time()
    cs = cells()
    by = {c["name"]: c for c in cs}
    meta = {"plan_issue": PLAN_ISSUE, "round": 21, "code_version": sha, "n_trials": PREV_TRIALS, "cells": len(cs), "cells_hash": cells_hash(cs)}
    if "R21X" in ids:                                    # 실행 판 검산(판정 #561 ②) — 함수 안 import 로 순환을 피한다
        from . import round21x; return round21x.run_exec(conn, store, sha=sha, out=out, log=log, meta=meta)  # noqa: E702
    if "R21C" in ids:
        return run_confirm(conn, store, sha=sha, out=out, log=log, meta=meta)
    reason = os.environ.get("R21_RERUN") or None
    if "R21" in ids and oneshot.taken(conn, KEY) and not reason:
        raise SystemExit(f"{KEY}: 이미 잠겨 있다 — 한 번만 잰다")
    src = load_raw(conn, store)
    raw, man = src["ff"], src["manifest"]
    g, d, bowls = gates_all(raw, man, kr=src["kr"])
    meta["bowls"] = ",".join(bowls) if bowls else "—"
    log("자료 관문: " + ("통과" if g["pass"] else "미달") + " " + " ".join(f"{k.split()[0]}={'○' if v['pass'] else '×'}"
                                                                     for k, v in g.items() if isinstance(v, dict)))
    pre: dict = {}
    frames: dict = {}
    if d is not None and len(bowls) >= MIN_BOWLS:
        frames = score_frames(d)
        for c in cs:
            pre[c["name"]] = precheck(d, c, sleeve_decisions(scores(frames, c["parts"], bowls)), len(bowls))
    if not g["pass"] or "R21" not in ids:
        if not g["pass"]:
            meta["note"] = "자료 관문 미달 → 잠그지 않음(시도 0)"
        _write(out, "r21", table(meta, g, pre), {"meta": meta, "gates": g, "pre": pre})
        return 0 if (g["pass"] or "R21" not in ids) else 1
    if not pre.get("V1_VMT", {}).get("measure"):
        meta["note"] = "V1이 실제 S0를 못 넘음 → 잠그지 않고 끝(시도 0, V0은 V1의 비교 팔이라 함께 재지 않음)"
        _write(out, "r21", table(meta, g, pre), {"meta": meta, "gates": g, "pre": pre})
        return 0
    measure_ids = ["V1_VMT", "V0_MT"]                    # V0은 V1의 관문 3(가치의 몫)에 필요한 비교 팔 — V1을 재면 함께 잰다(N에 넣음)
    if store is not None:
        store.put_json("lab/r21/cells.json", {"hash": meta["cells_hash"], "plan": PLAN_ISSUE, "cells": cs, "bowls": bowls, "measure": measure_ids,
                                             "pre": plain(pre)})
    conn = fresh_conn(conn)
    before = R19._lock_count(conn, KEY)
    oneshot.acquire(conn, KEY, plan=PLAN_ISSUE, period=PERIOD, sha=sha, data_version=f"cells:{meta['cells_hash']}|bowls:{','.join(bowls)}",
                    reason=reason)
    fx = src.get("fx")
    rows: dict = {}
    for n in measure_ids:
        try:
            rows[n] = measure(d, by[n], frames, bowls, fx=fx)
        except Exception as e:  # noqa: BLE001 — 오류 난 칸도 센다
            rows[n] = {"error": f"{type(e).__name__}: {str(e)[:120]}"}
    if all("error" not in rows[n] for n in measure_ids):
        rows["V1_VMT"]["vs_v0"] = chain_vs(rows["V1_VMT"]["_nav"], rows["V0_MT"]["_nav"])
    gate = gate_cells(rows, before)
    gate["promote"] = promote(gate)
    n_trials = n_program(len(rows), before)
    meta.update({"n_trials": n_trials, "measured": len(rows)})
    if reason:
        meta["rerun"] = {"reason": reason, "run_no": before + 1}
    extra = {}
    for n, r in rows.items():
        if "error" in r:
            continue
        extra[f"{n} 보고"] = {k: r.get(k) for k in ("te", "mdd", "mdd_ref", "worst_1y", "turnover_per_year", "switches_per_year", "nonu_share",
                                                   "ex_sharpe_ann", "end_1998_report", "krw_report", "sleeve_chain_report", "loo", "hac",
                                                   "n_windows", "start", "decisions")} | \
            {"dsr_program": gate["cells"][n].get("dsr_program_report"), "dsr_with_srot": gate["cells"][n].get("dsr_with_srot_report"),
             "tails_eras_3y": gate["cells"][n].get("verdict_report")}
    log(f"잰 칸 {len(rows)} · 통과 {sum(1 for v in gate['cells'].values() if v.get('pass'))} · 올림 {gate['promote']} ({time.time() - t_0:.0f}초)")
    if store is not None:
        pm = gate["promote"]
        store.put_json("lab/r21/promote.json", {"plan": PLAN_ISSUE, "cells_hash": meta["cells_hash"], "bowls": bowls, "name": pm,
                                               "cell": by[pm] if pm else None})
    conn = fresh_conn(conn)
    if conn is not None:
        from quant.lab.registry import DbRegistry, Experiment
        reg = DbRegistry(conn)
        dv = "ff:" + ",".join(sorted({(man.get(f) or {}).get("vintage") or "" for f in FILES})) + f"|bowls:{','.join(bowls)}"
        for n, r in rows.items():
            m = _strip(r) | {"gate": plain(gate["cells"].get(n)), "n_trials": n_trials, "n_round": len(rows), "domain": "discovery",
                             "family": "V", "hash": by[n]["hash"], "pre": plain(pre.get(n))}
            reg.add(Experiment(f"R21_{n}", by[n]["id"], {"plan": PLAN_ISSUE, "round": 21, "cell": {x: y for x, y in by[n].items() if x != "name"}},
                               PERIOD, dv, sha, plain(m), False))
        conn.commit()
    meta["elapsed_s"] = round(time.time() - t_0)
    _write(out, "r21", table(meta, g, pre, rows, gate, extra), {"meta": meta, "gates": g, "pre": pre, "gate": gate, "extra": extra,
                                                               "rows": {n: _strip(r) for n, r in rows.items()}})
    return 0


# ---------------------------------------------------------------- 확인 R21C(설계 #556 '검증으로 올리는 규칙')

def load_etf(conn, store) -> dict[str, pd.Series]:
    """확인 ETF 판: 미국 상장 ETF 수정 종가(DB) + SCHD(R2 `us/etf_shares/px`). 2025-07 뒤 줄은 읽지 않는다."""
    out: dict[str, pd.Series] = {}
    if conn is not None and hasattr(conn, "cursor"):
        codes = sorted({v for k, v in ETF.items() if v != "SCHD"})
        with conn.cursor() as cur:
            cur.execute("""select i.code, p.date, p.close * p.adj_factor from prices_daily p join instruments i on i.id = p.instrument_id
                           where i.market = 'US' and i.code = any(%s) and p.date <= %s""", (codes, LAST.date()))
            pr = pd.DataFrame(cur.fetchall(), columns=["code", "date", "adj"])
        for t, g in pr.groupby("code"):
            out[t] = g.assign(date=pd.to_datetime(g["date"])).set_index("date")["adj"].astype(float).sort_index()
    if store is not None:
        try:
            from quant.ingest import etf_shares as E
            f = store.get_frame(f"{E.PX_ROOT}/SCHD.parquet")
            if f is not None and len(f):
                f = f.assign(date=pd.to_datetime(f["date"])).set_index("date").sort_index()
                out["SCHD"] = f.loc[f.index <= LAST, "adj_close"].astype(float)
        except Exception:  # noqa: BLE001 — SCHD가 없으면 그 전처럼 켄 프렌치 값
            pass
    return out


def _seed(decs: list[dict], days: pd.DatetimeIndex, first: pd.Timestamp) -> list[dict]:
    """다른 달력(ETF)으로 옮김: first 전 마지막 결정의 보유로 first 직전 거래일에 열고, 그 뒤 결정은 그 달력의 같은 날 이하 마지막 날로."""
    out = []
    pre = days[days < first]
    for dec in decs:
        d2 = {}
        before = [t for t in sorted(dec) if t < first]
        if before and len(pre):
            d2[pre[-1]] = dec[before[-1]]
        d2 |= R19.asof_dec(days, {t: w for t, w in dec.items() if t >= first})
        out.append(d2)
    return out


def etf_version(d: Data, decs: list[dict], cols: list[str], etf: dict[str, pd.Series]) -> dict:
    """같은 결정으로 2002-01~: 그릇 수익을 미국 상장 ETF로(BIGVAL은 SCHD가 있는 날부터, 그 전은 켄 프렌치 값), U = SPY. 기준 SPY."""
    need = [ETF[b] for b in cols if b != "BIGVAL"]
    miss = [t for t in need if t not in etf or not len(etf[t])]
    if miss:
        return {"chain_diff": float("nan"), "why": f"가격 없음: {miss}"}
    spy = etf["SPY"]
    days = spy.loc[ETF_FIRST - pd.Timedelta(days=10):LAST].index
    R = pd.DataFrame(index=days)
    for b in cols:
        if b == "BIGVAL":
            r = etf["SCHD"].pct_change(fill_method=None).reindex(days) if "SCHD" in etf else pd.Series(np.nan, index=days)
            R[b] = r.where(r.notna(), d.R["BIGVAL"].reindex(days))
        else:
            R[b] = etf[ETF[b]].pct_change(fill_method=None).reindex(days)
    for b in ALL:
        if b not in R.columns:
            R[b] = np.nan
    span = R.loc[ETF_FIRST:, cols]
    holes = {b: int(span[b].isna().sum()) for b in cols}
    if any(v > 0 for v in holes.values()):
        return {"chain_diff": float("nan"), "why": "ETF 수익 빈 날", "holes": holes}
    dd = _seed(decs, days, ETF_FIRST)
    de = Data(days, R[U].fillna(0.0), pd.Series(0.0, index=days), R[ALL], d.x, d.bm_info, LAST)
    nav, _ = run_book(de, dd)
    return {"chain_diff": chain_diff(nav, spy.reindex(days)), "start": str(nav.dropna().index[0].date()) if len(nav.dropna()) else None,
            "_nav": nav, "_ref": spy.reindex(days)}


def confirm_rows(d: Data, frames: dict, bowls: list[str], *, etf: dict | None = None, fx: pd.Series | None = None) -> dict:
    """확인 재료: V1·V0을 1936년부터 이어서 결정하고 2000-01~만 잰다(조절값·그릇·비용 그대로)."""
    by = {c["name"]: c for c in cells()}
    ref = level(d.mkt)
    decs = {n: sleeve_decisions(scores(frames, by[n]["parts"], bowls)) for n in ("V1_VMT", "V0_MT")}
    navs = {}
    for n, dd in decs.items():
        nav, _ = run_book(d, dd)
        part = nav.loc[CONF_FIRST:].dropna()
        navs[n] = part / part.iloc[0]
    r = R17.score(navs["V1_VMT"], ref, COST)
    r["vs_v0"] = chain_vs(navs["V1_VMT"], navs["V0_MT"])
    ew = ew_book(d, frames, bowls).loc[CONF_FIRST:].dropna()
    r["vs_ew"] = chain_vs(navs["V1_VMT"], ew / ew.iloc[0]) if len(ew) else float("nan")
    r["out_paper"] = R17.slice_chain(navs["V1_VMT"], ref, OUT_PAPER, None, COST)
    r["v0_chain_diff_report"] = chain_diff(navs["V0_MT"], ref)
    e = etf_version(d, decs["V1_VMT"], bowls, etf or {})
    r["etf"] = _strip(e)
    if fx is not None and len(fx) and "_nav" in e:
        f = fx.reindex(e["_nav"].index).ffill()
        r["krw_report"] = chain_diff((e["_nav"] * f).dropna(), (e["_ref"] * f).dropna())
    else:
        r["krw_report"] = None
    r["kr_etf_report"] = "만들지 않음(국내 ETF 상장 뒤 구간 수익 판 — 보고만이라 이번 확인에서 생략)"
    # 판정 #559 ②·④ — 보고만(관문 아님): 세후 판(일반 계좌, 팔 때 이익의 15.4%·평균 단가·손실 상계 없음, 시장은 끝까지 안 팜),
    # 고루 들기 대비 HAC, 낙폭·최악 1년(시장과 나란히, 10%p 넘게 깊으면 표시)
    try:
        tb = [R19.tax_book(d, dd, bowls) for dd in decs["V1_VMT"]]
        tn = pd.concat(tb, axis=1).mean(axis=1).loc[CONF_FIRST:].dropna()
        r["tax_general_report"] = chain_diff(tn / tn.iloc[0], ref)
    except Exception as e:  # noqa: BLE001 — 보고만
        r["tax_general_report"] = {"error": type(e).__name__}
    if len(ew):
        y = R17.monthly(navs["V1_VMT"]) - R17.monthly(ref.loc[navs["V1_VMT"].index[0]:])
        X = pd.DataFrame({"ew_mkt": R17.monthly(ew) - R17.monthly(ref.loc[ew.index[0]:])})
        r["hac_report"] = R17.hac_alpha(y, X, lags=HAC_LAGS)
    r["mdd_ref"] = W.max_drawdown(ref.loc[navs["V1_VMT"].index[0]:])
    r["mdd_deeper_10pp_report"] = bool(r["mdd"] < r["mdd_ref"] - 0.10)
    g = {"사슬 > 시장": r["chain_diff"] > 0, "이긴 비율 ≥ 50%": r["win"] >= CONF_WIN_BAR, "사슬 > V0": r["vs_v0"] > 0,
         "사슬 > 고루 들기": r["vs_ew"] > 0, "2007-01~2025-06 사슬 차이 > 0": r["out_paper"] > 0,
         "미국 ETF 판 사슬 > SPY": (e.get("chain_diff") if e.get("chain_diff") is not None else float("nan")) > 0}
    r["gates"] = {a: bool(b) for a, b in g.items()}
    r["pass"] = all(r["gates"].values())
    return r


def run_confirm(conn, store, *, sha: str, out, log=print, meta: dict) -> int:
    """R21C: 올린 칸(V1_VMT)만, 2000-01~2025-06 한 번. 올린 칸이 없으면 돌리지 않는다."""
    from quant.kr import oneshot
    from quant.kr.run import fresh_conn
    prom = (store.get_json("lab/r21/promote.json", {}) or {}) if store is not None else {}
    if not prom.get("name"):
        print("21차 확인: 올린 칸 없음 → 돌리지 않는다(2000~2025-06은 가족 V에 깨끗한 채로 둠)")
        return 0
    key = KEY + "C"
    reason = os.environ.get("R21_RERUN") or None
    if oneshot.taken(conn, key) and not reason:
        raise SystemExit(f"{key}: 이미 잠겨 있다 — 확인은 한 번만")
    bowls = prom["bowls"]
    meta = meta | {"n_trials": n_program(ROUND_CELLS), "n_trials_note": "확인은 올린 칸 1회라 누적 시도에 더하지 않음(확인까지 치면 +1)"}
    if reason:
        meta["rerun"] = {"reason": reason}
    src = load_raw(conn, store)
    d = build(src["ff"], end=LAST)
    frames = score_frames(d)
    etf = load_etf(conn, store)
    conn = fresh_conn(conn)
    oneshot.acquire(conn, key, plan=PLAN_ISSUE, period="valid", sha=sha, data_version=f"cell:{prom['name']}|bowls:{','.join(bowls)}", reason=reason)
    r = confirm_rows(d, frames, bowls, etf=etf, fx=src.get("fx"))
    log(f"21차 확인 {prom['name']}: {'통과' if r['pass'] else '미달'}")
    if store is not None:
        store.put_json("lab/r21/confirm.json", {"plan": PLAN_ISSUE, "name": prom["name"], "pass": r["pass"], "gates": r["gates"]})
    conn = fresh_conn(conn)
    if conn is not None:
        from quant.lab.registry import DbRegistry, Experiment
        DbRegistry(conn).add(Experiment(f"R21C_{prom['name']}", prom["cell"]["id"], {"plan": PLAN_ISSUE, "round": 21, "confirm": True}, "valid",
                                        "2000-01~2025-06", sha, plain(_strip(r)), False))
        conn.commit()
    e = r["etf"]
    head = [f"다시 잼: {reason}", ""] if reason else []
    md = "\n".join(head + [f"# 21차 확인(R21C) {prom['name']} — 2000-01~2025-06 · 그릇 {','.join(bowls)} · 누적 N {meta['n_trials']}", "",
                    f"- 이긴 비율 {R11.pct(r['win'], 0)} · 사슬 차이 {R11.pp(r['chain_diff'])} · V0 대비 {R11.pp(r['vs_v0'])} · 고루 들기 대비 {R11.pp(r['vs_ew'])} · "
                    f"2007~ 사슬 차이 {R11.pp(r['out_paper'])} · 최고 12개월 뺌 {R11.pp(r.get('chain_diff_no_block'))} · 미국 ETF 판(vs SPY) {R11.pp(e.get('chain_diff'))} · 원화 판(보고) {R11.pp(r.get('krw_report'))}",
                    f"- 관문: {json.dumps(r['gates'], ensure_ascii=False)} → {'통과' if r['pass'] else '미달'}",
                    f"- 보고: TE {R11.pct(r.get('te'))} · 낙폭 {R11.pct(r.get('mdd'), 0)}(시장 {R11.pct(r.get('mdd_ref'), 0)}) · 최악 1년 {R11.pct(r.get('worst_1y'), 0)}"
                    f"(시장 {R11.pct(r.get('worst_1y_ref'), 0)}) · 일반 계좌 세후 판 {R11.pp(r.get('tax_general_report') if isinstance(r.get('tax_general_report'), float) else None)} · "
                    f"HAC(고루 들기 대비) {json.dumps(plain(r.get('hac_report')), ensure_ascii=False)} · V0 사슬 차이 {R11.pp(r.get('v0_chain_diff_report'))} · "
                    f"ETF 판 시작 {e.get('start')} {e.get('why') or ''}"]) + "\n"
    _write(out, "r21c", md, {"meta": meta, "cell": prom["cell"], "bowls": bowls, "result": _strip(r)})
    return 0
