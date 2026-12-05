"""19차(Fable 설계 #348) — 그릇의 반기 계절성(새 가족 S). lab-kr `ids=R19_GATES`·`R19`·`R19C`.

질문: 늘 미국 주식 100%로 있으면서 반기(11~4월 / 5~10월)마다 '그 반기에 과거에 상대적으로 좋았던 그릇 2개'로 갈아타면
비용을 빼고 시장 보유를 이기나. 발견 1926-07~1999-12(켄 프렌치 일 자료, 2000-01-01 뒤 줄은 읽지 않음 — `round11.DiscoveryCut`),
확인 R19C 2000-01~2025-06(올린 1칸만, 따로 잠금).

- 그릇 7개(긴 대리 → 국내 실행 ETF): HITEC(12산업 BusEq → 나스닥100) · CHIPS(49산업 Chips → 필라델피아반도체) ·
  ENRGY·MONEY·MANUF(12산업 → S&P500 에너지·금융·산업재) · BIGVAL(6 Portfolios 2x3 'BIG HiBM' → 미국배당다우존스) ·
  SMALL(ME 'Lo 30' → 러셀2000). 기준 = 미국 시장(Mkt−RF + RF). 국내 실행(S2)을 못 넘는 그릇은 잠그기 전에 뺀다(5개 미만이면 재지 않음).
- S1_HALF(규칙): 4월·10월 마지막 거래일 T에, 다가올 반기와 같은 종류의 끝난 반기들의 x(그릇 − 시장 로그수익) 평균 ÷ 표준편차가
  가장 높은 2개를 50:50(결정마다 50:50으로 다시 맞춤). T+1 종가 체결, 수익은 T+2부터(`round11.book`). 같은 종류 반기 20개 이상 쌓인
  그릇만, 동점은 이름순. 편도 0.15% · 보수 차이 연 0.20%p.
- M1_RIDGE·M2_HGB(조건부): S1이 발견 관문을 모두 넘을 때만 M1, M1 사슬 > S1일 때만 M2. 패널 62개(49산업 + 6 Portfolios + 그릇 7),
  특성 10개(날짜 안 순위, 빈 값 0.5), 라벨 = 다음 반기 x의 패널 안 순위, 결정마다 '라벨이 T까지 끝난 표본'으로 다시 학습.
- 시도 수: DSR N = 이번 라운드에서 실제로 잰 칸 수 + 가족 누적(S1 +1 = 14차 C1_JAN, M +25 = C1_JAN + 11차 G 24칸).
  프로그램 전체 N(673 + 잰 칸) DSR은 나란히 보고. 안 연 칸은 수익을 보지 않고 시도 수에도 넣지 않는다.
- 주문 코드 없음. 공개 결과에는 수익률·비율·건수·날짜·미국 지수·티커 이름만(국내 ETF 이름·코드 없음).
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
from quant.lab import windows as W

from . import round10 as R10
from . import round11 as R11
from . import round13 as R13
from . import round17 as R17
from . import round18 as R18

PLAN_ISSUE = 348
PREV_TRIALS = 673
KEY = "R19"
PERIOD = "dev"
DISC_START = pd.Timestamp("1926-07-01")
DISC_END = R11.DISC_END                      # 1999-12-31
CONF_FIRST = pd.Timestamp("2000-01-01")
ETF_FIRST = pd.Timestamp("2002-01-01")
OUT_PAPER = pd.Timestamp("2007-01-01")       # 확인 관문: 논문 표본(1926~2006) 밖
END_EARLY = pd.Timestamp("1998-12-31")       # 보고: 끝을 1998-12로 당긴 판
LAST = R17.LAST                              # 2025-06-30(봉인 2025-07~은 읽지 않음)
COST = 0.0015                                # 편도
FEE = 0.0020                                 # 보수 차이 연 0.20%p
OLD_COST, OLD_COST_END = 0.005, pd.Timestamp("1975-05-01")   # 관문 4: 1975-05 전 편도 0.50% 판
REF_START = R17.REF_START                    # 기준 구간 시작 비용 0.05%
TOP = 2
MIN_HALVES = 20                              # 같은 종류 반기 20개 이상 쌓인 그릇만
DELAY_LATE = 5                               # 관문 4: 5거래일 늦게(T+6 체결)
DELAY_MONTH = 21                             # 보고: 한 달 늦춤(T+22 체결)
SHIFTS = (1, 2, 3, 4, 5)                     # 보고: 반기 경계를 1~5달 민 판
WIN_BAR, CONF_WIN_BAR, DSR_BAR = 0.55, 0.50, 0.50
ROUND_CELLS = 3                              # S0의 '이번 라운드 칸 수'(S1·M1·M2)
S0_FLOOR, S0_CAP, IR_CAP = 0.25, 0.04, 0.40  # 우연 문턱 바닥 · c 상한 4% · 정보비율 상한(그릇 6개 이상에서 고르기)
IR_CAP_FEW = 0.30                            # S2 뒤 그릇이 5개면(설계 표에 없는 경우) 한 단계 낮은 상한(PM 읽기, 보수적)
S2_MIN_BOWLS = 5
ML_MIN_ROWS = 550
PROMOTE_MARGIN = 0.01                        # M은 S1보다 사슬이 1%p 넘게 높을 때만 S1 대신 올린다
SEED = 20261205
FAMILY = {"S": "반기 계절성(달력 가족, 14차 C1_JAN 1칸)", "SM": "반기 계절성 ML(달력 1 + 가격 특성 ML 11차 G 24칸)"}

MKT_FILE = "F-F_Research_Data_Factors_daily"
BOWLS = {"HITEC": ("12_Industry_Portfolios_daily", "BusEq"), "CHIPS": ("49_Industry_Portfolios_daily", "Chips"),
         "ENRGY": ("12_Industry_Portfolios_daily", "Enrgy"), "MONEY": ("12_Industry_Portfolios_daily", "Money"),
         "MANUF": ("12_Industry_Portfolios_daily", "Manuf"), "BIGVAL": ("6_Portfolios_2x3_daily", "BIG HiBM"),
         "SMALL": ("Portfolios_Formed_on_ME_Daily", "Lo 30")}
MONTHLY = {"12_Industry_Portfolios_daily": "12_Industry_Portfolios", "49_Industry_Portfolios_daily": "49_Industry_Portfolios",
           "6_Portfolios_2x3_daily": "6_Portfolios_2x3", "Portfolios_Formed_on_ME_Daily": "Portfolios_Formed_on_ME"}
FILES = [MKT_FILE] + list(dict.fromkeys(f for f, _ in BOWLS.values())) + list(MONTHLY.values())
PANEL_FILES = {"49_Industry_Portfolios_daily": "I49:", "6_Portfolios_2x3_daily": "P6:"}
ETF = {"HITEC": "QQQ", "CHIPS": "SOXX", "ENRGY": "XLE", "MONEY": "XLF", "MANUF": "XLI", "BIGVAL": "SCHD", "SMALL": "IWM"}
REF_ETF = "SPY"
FEATS = ["same", "same10", "same5", "opp", "prev", "rel12_1", "rel6", "rel60_12", "vol", "beta"]

# 국내 실행(S2): 그릇마다 이름·기초지수 낱말(공백·하이픈·점을 뺀 대문자로 비교). 제외 낱말은 17·18차와 같다.
KR_EXCLUDE = tuple(dict.fromkeys(R18.K_EXCLUDE + R17.S2_EXCLUDE + R18.K_OTHER_REGION))
KR_SECTOR = {"ENRGY": R17.SECTOR_WORDS["XLE"], "MONEY": R17.SECTOR_WORDS["XLF"], "MANUF": R17.SECTOR_WORDS["XLI"]}


# ---------------------------------------------------------------- 칸

def cells() -> list[dict]:
    """설계 #348 표 그대로(수익을 보기 전에 고정)."""
    base = {"top": TOP, "min_halves": MIN_HALVES, "cost": COST, "fee": FEE}
    cs = [
        {"name": "S1_HALF", "kind": "rule", "family": "S", "prev": 1, **base,
         "hyp": "같은 종류의 지난 반기들에서 시장 대비 성적이 꾸준히 좋았던 그릇 2개를 그 반기에 들면, 비용 뒤 1년 구간의 55% 이상에서 시장 보유를 이기고 사슬 연복리도 높다"},
        {"name": "M1_RIDGE", "kind": "ml", "model": "ridge", "alpha": 1.0, "family": "SM", "prev": 25, "min_rows": ML_MIN_ROWS, **base,
         "cond": "S1이 발견 관문을 모두 넘을 때만",
         "hyp": "같은 반기 결정에 계절 점수 + 흔한 가격 특성을 함께 넣은 선형 모델이 고른 2개가 S1보다 높다"},
        {"name": "M2_HGB", "kind": "ml", "model": "hgb", "depth": 3, "trees": 300, "lr": 0.05, "leaf": 20, "family": "SM", "prev": 25,
         "min_rows": ML_MIN_ROWS, **base, "cond": "M1 사슬 > S1일 때만", "hyp": "같은 재료의 얕은 부스팅이 고른 2개가 S1과 M1보다 높다"},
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
    days: pd.DatetimeIndex
    mkt: pd.Series               # 일 시장 수익(Mkt−RF + RF)
    rf: pd.Series
    R: pd.DataFrame              # 그릇 7개 일 수익
    P: pd.DataFrame | None       # ML 패널 62개 일 수익(49산업 'I49:' + 6 Portfolios 'P6:' + 그릇 7)
    end: pd.Timestamp


def _daily(raw: dict, f: str, end: pd.Timestamp) -> pd.DataFrame:
    long = raw[f]
    return R11.load_daily(long, R13.vw_section(long, "D"), end)


def build(raw: dict, *, end: pd.Timestamp = DISC_END, panel: bool = True) -> Data:
    """raw: 파일 이름 → 긴 표. 모든 표를 end에서 자른다(발견 1999-12-31, 확인 2025-06-30)."""
    f3 = R11.load_daily(raw[MKT_FILE], end=end)
    days = pd.DatetimeIndex(f3.index)
    rf = f3["RF"]
    mkt = f3["Mkt-RF"] + rf
    tabs = {f: _daily(raw, f, end).reindex(days) for f in dict.fromkeys(f for f, _ in BOWLS.values())}
    R = pd.DataFrame({b: tabs[f][c] for b, (f, c) in BOWLS.items()}, index=days)
    P = None
    if panel:
        P = pd.concat([tabs[f].add_prefix(p) for f, p in PANEL_FILES.items()] + [R], axis=1)
    R11.assert_cut(mkt, rf, R, P, end=end)
    return Data(days, mkt, rf, R, P, end)


def level(r: pd.Series) -> pd.Series:
    return (1 + r.fillna(0.0)).cumprod()


# ---------------------------------------------------------------- 반기

@dataclass
class Halves:
    ids: np.ndarray              # 자료 안의 반기 번호(오름차순). 짝수 = 11월(+shift)에 시작하는 '겨울' 종류, 홀수 = '여름' 종류
    first: np.ndarray            # 반기의 첫 거래일 자리
    last: np.ndarray             # 반기의 마지막 거래일 자리(= 다음 반기를 정하는 결정 날)
    complete: np.ndarray         # 앞뒤 반기가 자료 안에 있음(자료의 첫·마지막 반기는 덜 찬 반기)
    shift: int


def half_ids(days: pd.DatetimeIndex, shift: int = 0) -> np.ndarray:
    m = days.year.to_numpy() * 12 + days.month.to_numpy() - 1
    return np.floor_divide(m - (10 + shift), 6)


def halves(days: pd.DatetimeIndex, shift: int = 0) -> Halves:
    h = half_ids(days, shift)
    first = np.flatnonzero(np.r_[True, h[1:] != h[:-1]])
    last = np.r_[first[1:] - 1, len(h) - 1]
    ids = h[first]
    complete = (ids > ids.min()) & (ids < ids.max()) if len(ids) else np.zeros(0, bool)
    return Halves(ids, first, last, complete, shift)


def _log_rel(S: pd.DataFrame, mkt: pd.Series) -> np.ndarray:
    with np.errstate(invalid="ignore", divide="ignore"):
        lr = np.log1p(S.to_numpy(float)) - np.log1p(mkt.to_numpy(float))[:, None]
    lr[~np.isfinite(lr)] = np.nan
    return lr


def half_x(S: pd.DataFrame, mkt: pd.Series, hv: Halves) -> pd.DataFrame:
    """반기 × 이름: 그 반기 (이름 − 시장) 로그수익 합. 덜 찬 반기·빈 날이 낀 반기는 빈 값."""
    lr = _log_rel(S, mkt)
    z = np.zeros((1, lr.shape[1]))
    cs = np.vstack([z, np.nancumsum(lr, axis=0)])
    cn = np.vstack([z, np.cumsum(np.isnan(lr), axis=0)])
    val = cs[hv.last + 1] - cs[hv.first]
    val[(cn[hv.last + 1] - cn[hv.first]) > 0] = np.nan
    val[~hv.complete] = np.nan
    return pd.DataFrame(val, index=hv.ids, columns=S.columns)


@dataclass
class TypeStats:
    idx: np.ndarray              # 그 종류 반기 번호
    cnt: pd.DataFrame            # 지금까지 값이 있는 반기 수
    mu: pd.DataFrame
    sd: pd.DataFrame
    raw: pd.DataFrame            # 반기 x 그대로
    last10: pd.DataFrame         # 값이 있는 최근 10개 평균
    last5: pd.DataFrame


def type_stats(X: pd.DataFrame, tau: int) -> TypeStats:
    Xt = X[(X.index % 2) == tau]
    cnt = Xt.notna().cumsum()
    mu = Xt.expanding(min_periods=1).mean()
    sd = Xt.expanding(min_periods=2).std()
    l10, l5 = {}, {}
    for c in Xt.columns:
        s = Xt[c].dropna()
        l10[c] = s.rolling(10, min_periods=10).mean().reindex(Xt.index).ffill()
        l5[c] = s.rolling(5, min_periods=5).mean().reindex(Xt.index).ffill()
    return TypeStats(Xt.index.to_numpy(), cnt, mu, sd, Xt, pd.DataFrame(l10, index=Xt.index), pd.DataFrame(l5, index=Xt.index))


def _row(ts: TypeStats, h: int) -> int:
    """그 종류 반기 가운데 번호 ≤ h인 마지막 줄의 자리(없으면 −1)."""
    return int(np.searchsorted(ts.idx, h, side="right")) - 1


def score_at(ts: TypeStats, h: int) -> pd.Series:
    """반기 h까지 끝난 같은 종류 반기들의 x 평균 ÷ 표준편차. 20개 미만이거나 표준편차 0이면 빈 값."""
    k = _row(ts, h)
    if k < 0:
        return pd.Series(np.nan, index=ts.mu.columns)
    cnt, mu, sd = ts.cnt.iloc[k], ts.mu.iloc[k], ts.sd.iloc[k]
    with np.errstate(invalid="ignore", divide="ignore"):
        s = mu / sd
    return s.where((cnt >= MIN_HALVES) & (sd > 0))


def decision_halves(hv: Halves) -> list[int]:
    """결정할 반기 자리 k: 다음 반기가 자료 안에서 시작해야 T+1에 체결할 수 있다."""
    return list(range(len(hv.ids) - 1))


def s1_scores(d: Data, *, cols: list[str] | None = None, shift: int = 0, opposite: bool = False, leaky: bool = False,
              until: pd.Timestamp | None = None) -> dict[pd.Timestamp, pd.Series]:
    """결정 날(반기 h의 마지막 거래일 T) → 그릇 점수. 다가올 반기 h+1과 같은 종류의 끝난 반기만 쓴다.
    opposite: 가짜 판 — 반대 종류 반기 점수(겨울에 여름 순위, 여름에 겨울 순위). leaky: 검사의 힘 확인용 — 다가올 반기(미래)까지 넣는다."""
    S = d.R if cols is None else d.R[cols]
    hv = halves(d.days, shift)
    X = half_x(S, d.mkt, hv)
    st = {tau: type_stats(X, tau) for tau in (0, 1)}
    out = {}
    for k in decision_halves(hv):
        h = int(hv.ids[k])
        T = d.days[hv.last[k]]
        if until is not None and T > until:
            break
        tau = h % 2 if opposite else (h + 1) % 2
        out[T] = score_at(st[tau], h + 1 if leaky else h)
    return out


def select(scores: dict[pd.Timestamp, pd.Series], allowed: list[str], top: int = TOP) -> dict[pd.Timestamp, dict[str, float]]:
    """점수 상위 top개를 같은 비중으로(동점은 이름순). 고를 수 있는 그릇이 top개 미만인 날은 결정하지 않는다(보유 그대로)."""
    dec = {}
    for t, s in scores.items():
        s = s.reindex(allowed).dropna()
        if len(s) < top:
            continue
        order = sorted(s.index, key=lambda b: (-float(s[b]), b))
        dec[t] = {b: 1.0 / top for b in order[:top]}
    return dec


# ---------------------------------------------------------------- 장부

def shift_dec(days: pd.DatetimeIndex, dec: dict, k: int) -> dict:
    """결정 내용은 그대로, 날만 k거래일 뒤로(체결 T+1+k)."""
    out = {}
    for t, w in dec.items():
        i = days.searchsorted(t)
        if i + k < len(days):
            out[days[i + k]] = w
    return out


def asof_dec(days: pd.DatetimeIndex, dec: dict) -> dict:
    """다른 달력(미국 ETF)으로 옮김: 결정 날 t → 그 달력에서 t 이하 마지막 날."""
    out = {}
    for t in sorted(dec):
        i = days.searchsorted(t, side="right") - 1
        if i >= 0:
            out[days[i]] = dec[t]
    return out


def run_book(d: Data, dec: dict, cols: list[str], *, cost=COST, fee: float = FEE, delay: int = 0,
             R: pd.DataFrame | None = None) -> tuple[pd.Series, dict]:
    """`round11.book`: d 결정 → d+1 종가 체결 → d+2부터 수익. 첫 체결일에 평가액 1(첫 매수 비용은 구간 시작 비용이 따로 맡는다)."""
    ret = d.R if R is None else R
    days = ret.index
    dd = shift_dec(days, dec, delay) if delay else dec
    dd = {t: w for t, w in dd.items() if t in days}
    if not dd:
        return pd.Series(dtype=float), {"turnover_per_year": float("nan"), "switches_per_year": float("nan"), "avg_holdings": 0.0}
    i = days.searchsorted(min(dd))
    if i + 1 >= len(days):
        return pd.Series(dtype=float), {"turnover_per_year": float("nan"), "switches_per_year": float("nan"), "avg_holdings": 0.0}
    rf = d.rf if R is None else pd.Series(0.0, index=days)
    return R11.book(ret[cols], rf, dd, days[i + 1], cost, fee)


def cost_series(days: pd.DatetimeIndex) -> pd.Series:
    return pd.Series(np.where(days < OLD_COST_END, OLD_COST, COST), index=days)


def pair(nav: pd.Series, ref: pd.Series, c_cell, c_ref: float = REF_START) -> tuple[pd.Series, pd.Series]:
    """`round17.pair`와 같되 칸의 구간 시작 비용이 날짜별 값일 수 있다(1975-05 전 0.50% 판)."""
    if not isinstance(c_cell, pd.Series):
        return R17.pair(nav, ref, c_cell, c_ref)
    first = nav.first_valid_index()
    if first is None:
        return pd.Series(dtype=float), pd.Series(dtype=float)
    nav = nav.loc[first:].dropna()
    ref = ref.reindex(nav.index).ffill()
    starts = W.month_starts(nav.index)
    wr = W.window_returns(nav, starts, c_cell.reindex(nav.index).ffill().fillna(COST))
    wb = W.window_returns(ref, starts, pd.Series(c_ref, index=nav.index))
    both = wr.index.intersection(wb.index)
    return wr.loc[both], wb.loc[both]


def chain_diff(nav: pd.Series, ref: pd.Series, c_cell, c_ref: float = REF_START) -> float:
    if nav is None or not len(nav.dropna()):
        return float("nan")
    wr, wb = pair(nav, ref, c_cell, c_ref)
    return W.chain_mean(wr) - W.chain_mean(wb) if len(wr) else float("nan")


def chain_vs(nav: pd.Series, other: pd.Series, c: float = COST) -> float:
    """두 칸 장부끼리(같은 시작일 구간, 양쪽 모두 칸의 시작 비용): 사슬(nav) − 사슬(other)."""
    if not len(nav.dropna()) or not len(other.dropna()):
        return float("nan")
    return chain_diff(nav, other, c, c)


def ew_dec(d: Data, cols: list[str], first: pd.Timestamp) -> dict:
    """관문 5 '고루 들기': 칸의 첫 결정 날과 그 뒤 해마다 12월 마지막 거래일에 같은 비중(1월 체결에만 맞춤)."""
    me = d.days[R11.month_ends(d.days)]
    ts = [first] + [t for t in me if t > first and t.month == 12]
    return {t: {c: 1.0 / len(cols) for c in cols} for t in ts}


def mom2_dec(d: Data, cols: list[str], first: pd.Timestamp) -> dict:
    """보고(HAC 요인): 달마다 12-1개월 수익 상위 2개(비용 없음)."""
    M = R11.monthly(d.R[cols])
    lb = R11.lookback(M, "12-1")
    out = {}
    for t, row in lb.iterrows():
        if t < first:
            continue
        s = row.dropna()
        if len(s) >= TOP:
            order = sorted(s.index, key=lambda b: (-float(s[b]), b))
            out[t] = {b: 1.0 / TOP for b in order[:TOP]}
    return out


# ---------------------------------------------------------------- ML(조건부 M1·M2)

@dataclass
class MFrames:
    rows: pd.DataFrame           # 결정 k × 이름: 특성 순위 10개 + 라벨(순위) + T
    Ts: list                     # 결정 자리 k → T
    flip: bool


def _monthly_rel(P: pd.DataFrame, mkt: pd.Series) -> pd.DataFrame:
    lr = pd.DataFrame(_log_rel(P, mkt), index=P.index, columns=P.columns)
    per = P.index.to_period("M")
    s = lr.groupby(per).sum()
    bad = lr.isna().groupby(per).sum() > 0
    return s.mask(bad)


def _rank(s: pd.Series) -> pd.Series:
    return s.rank(pct=True).fillna(0.5)


def m_frames(d: Data, *, flip: bool = False, until: pd.Timestamp | None = None) -> MFrames:
    """반기 결정마다 패널 특성(그날 단면 안 순위, 빈 값 0.5)과 라벨(다음 반기 x의 단면 안 순위).
    단면 = 그 결정에서 같은 종류 반기가 20개 이상 쌓인 이름(그날까지 알 수 있는 것만). flip: 가짜 판(같은 반기 ↔ 반대 반기 특성 바꿈)."""
    P = d.P
    hv = halves(d.days)
    X = half_x(P, d.mkt, hv)
    st = {tau: type_stats(X, tau) for tau in (0, 1)}
    mrel = _monthly_rel(P, d.mkt)
    rel12_1 = mrel.shift(1).rolling(11, min_periods=11).sum()
    rel6 = mrel.rolling(6, min_periods=6).sum()
    rel60_12 = mrel.shift(12).rolling(48, min_periods=48).sum()
    Pv, mv = P.to_numpy(float), d.mkt.to_numpy(float)
    recs, Ts = [], []
    for k in decision_halves(hv):
        h = int(hv.ids[k])
        p = int(hv.last[k])
        T = d.days[p]
        if until is not None and T > until:
            break
        Ts.append(T)
        tau, opp = (h + 1) % 2, h % 2
        if flip:
            tau, opp = opp, tau
        ts = st[tau]
        j = _row(ts, h)
        if j < 0:
            continue
        mem = ts.cnt.iloc[j] >= MIN_HALVES
        names = list(mem.index[mem.to_numpy()])
        if not names:
            continue
        f = pd.DataFrame(index=names)
        f["same"] = score_at(ts, h).reindex(names)
        f["same10"] = ts.last10.iloc[j].reindex(names)
        f["same5"] = ts.last5.iloc[j].reindex(names)
        f["opp"] = score_at(st[opp], h).reindex(names)
        f["prev"] = ts.raw.iloc[j].reindex(names)
        per = T.to_period("M")
        for nm, tab in (("rel12_1", rel12_1), ("rel6", rel6), ("rel60_12", rel60_12)):
            f[nm] = tab.loc[per].reindex(names) if per in tab.index else np.nan
        cols = [P.columns.get_loc(c) for c in names]
        if p >= 125:
            w = Pv[p - 125:p + 1][:, cols]
            sm = np.std(mv[p - 125:p + 1], ddof=1)
            with np.errstate(invalid="ignore", divide="ignore"):
                f["vol"] = np.std(w, axis=0, ddof=1) / sm
        else:
            f["vol"] = np.nan
        if p >= 251:
            w = Pv[p - 251:p + 1][:, cols]
            m = mv[p - 251:p + 1]
            mc = m - m.mean()
            with np.errstate(invalid="ignore", divide="ignore"):
                f["beta"] = ((w - w.mean(axis=0)) * mc[:, None]).sum(axis=0) / (mc ** 2).sum()
        else:
            f["beta"] = np.nan
        for c in FEATS:
            f[c] = _rank(f[c].astype(float))
        nxt = X.iloc[k + 1].reindex(names) if k + 1 < len(X) else pd.Series(np.nan, index=names)
        f["label"] = nxt.rank(pct=True)
        f["k"], f["name"] = k, names
        recs.append(f)
    rows = pd.concat(recs, ignore_index=True) if recs else pd.DataFrame(columns=FEATS + ["label", "k", "name"])
    return MFrames(rows, Ts, flip)


def _model(cell: dict):
    if cell["model"] == "ridge":
        from sklearn.linear_model import Ridge
        from sklearn.pipeline import make_pipeline
        from sklearn.preprocessing import StandardScaler
        return make_pipeline(StandardScaler(), Ridge(alpha=float(cell.get("alpha", 1.0))))
    from sklearn.ensemble import HistGradientBoostingRegressor
    return HistGradientBoostingRegressor(max_depth=int(cell.get("depth", 3)), max_iter=int(cell.get("trees", 300)),
                                         learning_rate=float(cell.get("lr", 0.05)), min_samples_leaf=int(cell.get("leaf", 20)),
                                         early_stopping=False, random_state=SEED)


def m_scores(fr: MFrames, cell: dict, tradable: list[str], *, until: pd.Timestamp | None = None) -> tuple[dict, dict]:
    """결정 k마다 '라벨이 T까지 끝난 표본'(결정 k' < k의 줄 — 라벨 반기 k'+1 ≤ k)으로 다시 학습 → 그릇 예측 점수.
    학습 표본이 550줄 이상일 때부터 예측한다."""
    rows = fr.rows
    out, first, fits = {}, None, 0
    for k, T in enumerate(fr.Ts):
        if until is not None and T > until:
            break
        tr = rows[(rows["k"] < k) & rows["label"].notna()]
        if len(tr) < int(cell.get("min_rows", ML_MIN_ROWS)):
            continue
        cur = rows[(rows["k"] == k) & rows["name"].isin(tradable)]
        if cur.empty:
            continue
        mdl = _model(cell)
        mdl.fit(tr[FEATS].to_numpy(float), tr["label"].to_numpy(float))
        fits += 1
        out[T] = pd.Series(mdl.predict(cur[FEATS].to_numpy(float)), index=cur["name"].to_numpy())
        first = first or T
    return out, {"first_prediction": str(first.date()) if first is not None else None, "fits": fits,
                 "rows_total": int(rows["label"].notna().sum())}


# ---------------------------------------------------------------- 재기

def cell_scores(d: Data, cell: dict, cols: list[str], *, opposite: bool = False, frames: dict | None = None,
                until: pd.Timestamp | None = None) -> tuple[dict, dict]:
    """칸의 결정 점수. frames: {'base': MFrames, 'flip': MFrames} 캐시."""
    if cell["kind"] == "rule":
        return s1_scores(d, opposite=opposite, until=until), {}
    key = "flip" if opposite else "base"
    if frames is None or key not in frames:
        fr = m_frames(d, flip=opposite, until=until)
        if frames is not None:
            frames[key] = fr
    else:
        fr = frames[key]
    return m_scores(fr, cell, cols, until=until)


def ann_cost(info: dict, fee: float = FEE) -> float:
    t = info.get("turnover_per_year")
    return float(t) * COST + fee if t is not None and t == t else float("nan")


def ir_cap(n_bowls: int) -> float:
    return IR_CAP if n_bowls >= 6 else IR_CAP_FEW


def s0(te: float, years: float, cost_ann: float, n: int, ir: float = IR_CAP) -> dict:
    bar = max(S0_FLOOR, MT.expected_max_sr(n, years))
    mu = bar * te + cost_ann
    cap = min(S0_CAP, ir * te)
    return {"n": n, "te": te, "years": years, "bar": bar, "bar_raw": MT.expected_max_sr(n, years), "cost": cost_ann, "mu_star": mu,
            "cap": cap, "ir_cap": ir, "pass": bool(mu <= cap)}


def precheck(d: Data, cell: dict, cols: list[str], dec: dict) -> dict:
    """S0(실제 TE·회전으로 다시 계산 — 장부는 돌리되 평균 수익은 출력하지 않는다)."""
    nav, info = run_book(d, dec, cols)
    live = nav.dropna()
    if len(live) < 260:
        return {"measure": False, "why": "장부가 1년 미만"}
    ex = R13.monthly_ex(live, level(d.mkt).reindex(live.index))
    yrs = W.years_between(live.index[0], live.index[-1])
    a = s0(R17.ann_te(ex), yrs, ann_cost(info), ROUND_CELLS + cell["prev"], ir_cap(len(cols)))
    why = "잰다" if a["pass"] else f"S0 μ* {a['mu_star']:.2%} > c {a['cap']:.2%}"
    return {"measure": a["pass"], "s0": a, "why": why, "start": str(live.index[0].date()), "turnover_per_year": info.get("turnover_per_year")}


def measure(d: Data, cell: dict, cols: list[str], scores: dict, fake: dict, *, s1_nav: pd.Series | None = None,
            fx: pd.Series | None = None) -> dict:
    """발견 관문 재료. scores·fake: 결정 날 → 그릇 점수(본 판·반대 반기 판)."""
    dec = select(scores, cols)
    nav, info = run_book(d, dec, cols)
    ref = level(d.mkt)
    out = R17.score(nav, ref, COST) | {k: v for k, v in info.items() if k != "weights"}
    out["decisions"] = len(dec)
    out["cost_x2"] = chain_diff(run_book(d, dec, cols, cost=2 * COST)[0], ref, 2 * COST)
    cs_ = cost_series(d.days)
    out["old_cost"] = chain_diff(run_book(d, dec, cols, cost=cs_)[0], ref, cs_)
    out["delay5"] = chain_diff(run_book(d, dec, cols, delay=DELAY_LATE)[0], ref, COST)
    first = min(dec) if dec else None
    ew = run_book(d, ew_dec(d, cols, first), cols)[0] if first is not None else pd.Series(dtype=float)
    out["vs_ew"] = chain_vs(nav, ew)
    loo = {}
    for b in cols:
        rest = [x for x in cols if x != b]
        loo[b] = chain_diff(run_book(d, select(scores, rest), rest)[0], ref, COST)
    out["loo"], out["loo_min"] = loo, (min(loo.values()) if loo else float("nan"))
    out["vs_fake"] = chain_vs(nav, run_book(d, select(fake, cols), cols)[0])
    if s1_nav is not None:
        out["vs_s1"] = chain_vs(nav, s1_nav)
    # 보고만(판정·조절값 고르기에 쓰지 않음)
    out["end_1998_report"] = R17.slice_chain(nav, ref, None, END_EARLY, COST)
    out["delay_month_report"] = chain_diff(run_book(d, dec, cols, delay=DELAY_MONTH)[0], ref, COST)
    out["mdd_ref"] = W.max_drawdown(ref.loc[nav.dropna().index[0]:]) if len(nav.dropna()) else float("nan")
    if fx is not None and len(fx):
        f = fx.reindex(d.days).ffill()
        out["krw_report"] = chain_diff((nav * f).dropna(), (ref * f).dropna(), COST)
    else:
        out["krw_report"] = None
    try:
        mom = run_book(d, mom2_dec(d, cols, first), cols, cost=0.0, fee=0.0)[0]
        y = R17.monthly(nav) - R17.monthly(ref.loc[nav.dropna().index[0]:])
        X = pd.DataFrame({"ew_mkt": R17.monthly(ew) - R17.monthly(ref.loc[ew.dropna().index[0]:]), "mom_ew": R17.monthly(mom) - R17.monthly(ew)})
        out["hac_report"] = R17.hac_alpha(y, X) if X.notna().sum().min() >= 36 else {"unavailable": "요인 달 부족"}
    except Exception as e:  # noqa: BLE001 — 보고만
        out["hac_report"] = {"unavailable": type(e).__name__}
    out["_nav"], out["_dec"] = nav, dec
    return out


def shift_report(d: Data, cols: list[str], base_chain: float) -> dict:
    """보고(S1만): 반기 경계를 1~5달 민 다섯 판의 사슬 차이와 본 판(0달)의 순위(1 = 가장 높음)."""
    ref = level(d.mkt)
    vals = {0: base_chain}
    for k in SHIFTS:
        vals[k] = chain_diff(run_book(d, select(s1_scores(d, shift=k), cols), cols)[0], ref, COST)
    good = {k: v for k, v in vals.items() if v == v}
    rank = 1 + sum(1 for k, v in good.items() if k != 0 and v > base_chain) if base_chain == base_chain else None
    return {"chain_diff": vals, "rank_of_base": rank, "of": len(good)}


def dsr_for(rows: dict, cs: list[dict]) -> tuple[dict, dict]:
    """칸마다 DSR: N = 이번 라운드에서 실제로 잰 칸 수 + 그 칸 가족의 예전 칸 수. 프로그램 전체 N(673 + 잰 칸)은 보고."""
    by = {c["name"]: c for c in cs}
    ok = {k: v for k, v in rows.items() if "error" not in v}
    n = len(rows)
    ex = {k: v["_ex_monthly"] for k, v in ok.items()}
    fam = {k: by[k]["family"] for k in ex}
    dsr, prog = {}, {}
    for k in ex:
        dsr[k] = MT.dsr_cells(ex, fam, n + by[k]["prev"]).get(k)
        prog[k] = MT.dsr_cells(ex, fam, PREV_TRIALS + n).get(k)
    return dsr, prog


def gate_cells(rows: dict, cs: list[dict]) -> dict:
    by = {c["name"]: c for c in cs}
    dsr, prog = dsr_for(rows, cs)
    n = len(rows)
    rw = {}
    ok = [k for k, v in rows.items() if "error" not in v]
    if len(ok) >= 2:
        t = MT.romano_wolf(pd.DataFrame({k: rows[k]["_ex_monthly"] for k in ok}))
        rw = {k: float(t.loc[k, "p_adj"]) for k in ok}
    out = {}
    for k, r in rows.items():
        if "error" in r:
            out[k] = {"pass": False, "why": r["error"]}
            continue
        g = {"1 이긴 비율 ≥ 55%": r["win"] >= WIN_BAR, "2 사슬 > 시장": r["chain_diff"] > 0, "3 DSR ≥ 0.5": (dsr.get(k) or 0) >= DSR_BAR,
             "4 앞·뒤 절반·비용 2배·1975 전 0.50%·12개월 뺌·5거래일 늦춤": all(r[x] > 0 for x in ("half1", "half2", "cost_x2", "old_cost",
                                                                                              "chain_diff_no_block", "delay5")),
             "5 고루 들기보다 높음·하나씩 뺀 판 모두 > 0": r["vs_ew"] > 0 and r["loo_min"] > 0,
             "6 반대 반기 판보다 높음": r["vs_fake"] > 0}
        if by[k]["kind"] == "ml":
            g["7 S1보다 높음"] = r.get("vs_s1", float("nan")) > 0
        g = {a: bool(b) for a, b in g.items()}
        out[k] = {"pass": all(g.values()), "gates": g, "dsr": dsr.get(k), "n_dsr": n + by[k]["prev"], "dsr_program_report": prog.get(k),
                  "rw_p_report": rw.get(k)}
    return {"cells": out, "n_round": n, "n_program": PREV_TRIALS + n}


def promote(gate: dict, rows: dict) -> str | None:
    """1칸만 R19C로. 우선 S1. M은 관문을 모두 넘고 사슬이 S1보다 1%p 넘게 높을 때만 S1 대신(둘 다면 S1 대비가 큰 쪽).
    'S1보다'는 같은 시작일 구간끼리(`vs_s1` — M 장부가 열린 뒤 구간만, 관문 7·M2 여는 조건과 같은 잣대)."""
    ok = [k for k, v in gate["cells"].items() if v.get("pass")]
    ms = [k for k in ok if k != "S1_HALF" and rows[k].get("vs_s1", float("nan")) > PROMOTE_MARGIN]
    if ms:
        return max(ms, key=lambda k: rows[k]["vs_s1"])
    return "S1_HALF" if "S1_HALF" in ok else None


# ---------------------------------------------------------------- 자료 관문

def g_files(raw: dict, man: dict) -> dict:
    miss = [f for f in FILES if f not in raw or raw[f] is None or not len(raw[f])]
    sha = [f for f in FILES if not (man.get(f) or {}).get("sha256")]
    return {"pass": not miss and not sha, "없는 파일": miss, "SHA 없는 파일": sha,
            "받은 날": sorted({(man.get(f) or {}).get("vintage") for f in FILES} - {None})}


def g_gaps(d: Data) -> dict:
    """그릇·시장의 빈 날(1926-07~1999-12 거래일, 하나라도 비면 미달)."""
    span = (d.days >= DISC_START) & (d.days <= DISC_END)
    gaps = {b: int(d.R.loc[span, b].isna().sum()) for b in d.R.columns}
    gaps["시장"] = int(d.mkt[span].isna().sum())
    first = {b: str(d.R[b].first_valid_index().date()) if d.R[b].first_valid_index() is not None else None for b in d.R.columns}
    return {"pass": all(v == 0 for v in gaps.values()), "빈 날": gaps, "첫 날": first, "거래일": int(span.sum())}


def g_monthly(raw: dict, d: Data) -> dict:
    """11차 D3: 달 파일 수익 = 일 수익 곱(그릇마다 중앙값 ≤ 0.05%p, ±0.5%p 안 ≥ 99.5%)."""
    from quant.ingest.french import wide
    st, ok = {}, []
    for b, (f, c) in BOWLS.items():
        long = raw.get(MONTHLY[f])
        if long is None or not len(long):
            st[b] = {"없음": MONTHLY[f]}
            ok.append(False)
            continue
        mw = wide(long, R13.vw_section(long, "M"), freq="M")
        mw.columns = [str(x).strip() for x in mw.columns]
        if c not in mw.columns:
            st[b] = {"열 없음": c}
            ok.append(False)
            continue
        mw = mw[c].loc[:DISC_END]
        dm = R11.monthly(d.R[b])
        dm.index = dm.index + pd.offsets.MonthEnd(0)
        gap = (mw - dm.reindex(mw.index)).abs().dropna()
        gap = gap[gap.index >= DISC_START]
        if not len(gap):
            st[b] = {"비교한 달": 0}
            ok.append(False)
            continue
        st[b] = {"중앙값": float(gap.median()), "±0.5%p 안": float((gap <= R11.D3_WITHIN).mean()), "최대": float(gap.max()), "비교한 달": int(len(gap))}
        ok.append(st[b]["중앙값"] <= R11.D3_MEDIAN and st[b]["±0.5%p 안"] >= R11.D3_SHARE)
    return {"pass": all(ok) and len(ok) == len(BOWLS), **st}


def g_cut(d: Data) -> dict:
    after = int((d.days > DISC_END).sum()) + int((d.R.index > DISC_END).sum())
    try:
        R11.assert_cut(d.mkt, d.R, d.P)
        ok = True
    except R11.DiscoveryCut:
        ok = False
    return {"pass": ok and after == 0, "2000년 뒤 줄": after, "마지막 날": str(d.days.max().date())}


def perturb_raw(raw: dict, t: pd.Timestamp, rng) -> dict:
    """원자료(긴 표) 단계에서 t 뒤 값을 열마다 다른 수(−3~3배, 음수 포함)로 바꾼다 → build부터 다시."""
    out = {}
    for f, long in raw.items():
        if not isinstance(long, pd.DataFrame) or "series" not in long.columns or "date" not in long.columns:
            out[f] = long
            continue
        y = long.copy()
        m = (pd.to_datetime(y["date"]) > t).to_numpy()
        names = y["series"].unique()
        fac = dict(zip(names, rng.uniform(-3, 3, size=len(names))))
        y.loc[m, "value"] = y.loc[m, "value"].to_numpy() * y.loc[m, "series"].map(fac).to_numpy()
        out[f] = y
    return out


def _same(a: dict, b: dict, t: pd.Timestamp) -> bool:
    ka, kb = [k for k in a if k <= t], [k for k in b if k <= t]
    if ka != kb:
        return False
    for k in ka:
        x, y = a[k], b[k]
        if not x.index.equals(y.index) or not np.allclose(x.to_numpy(float), y.to_numpy(float), rtol=1e-9, atol=1e-12, equal_nan=True):
            return False
    return True


def leak_test(raw: dict, cols: list[str], *, n_dates: int = 4, ml_dates: int = 1, seed: int = 348, ml_cells: list[dict] | None = None) -> dict:
    """'t 뒤 원자료를 흔들어도 t까지의 점수·결정이 같다'(S1 본 판·반대 반기 판, M 예측) + '다가올 반기를 넣은 판(한 반기 당긴 판)은
    달라진다'(검사의 힘). 날은 S1 첫 결정 3년 뒤 ~ 1998 사이에서 고른다."""
    rng = np.random.default_rng(seed)
    d = build(raw)
    base = s1_scores(d, cols=cols)
    fake = s1_scores(d, cols=cols, opposite=True)
    leak = s1_scores(d, cols=cols, leaky=True)
    first = min((t for t, s in base.items() if s.notna().sum() >= TOP), default=None)
    if first is None:
        return {"pass": False, "why": "S1 결정 없음"}
    cand = [t for t in base if first + pd.DateOffset(years=3) <= t <= pd.Timestamp("1998-12-31")]
    if not cand:
        return {"pass": False, "why": "고를 날 없음"}
    pick = sorted(cand[i] for i in rng.choice(len(cand), size=min(n_dates, len(cand)), replace=False))
    same = same_fake = leak_same = 0
    for t in pick:
        dp = build(perturb_raw(raw, t, rng))
        same += _same(base, s1_scores(dp, cols=cols, until=t), t)
        same_fake += _same(fake, s1_scores(dp, cols=cols, opposite=True, until=t), t)
        lp = s1_scores(dp, cols=cols, leaky=True, until=t)
        leak_same += _same({t: leak[t]}, {t: lp[t]}, t)
    out = {"날": [str(t.date()) for t in pick], "S1 같음": same / len(pick), "반대 반기 판 같음": same_fake / len(pick),
           "한 반기 당긴 판 같음(힘)": leak_same / len(pick)}
    ok = same == len(pick) and same_fake == len(pick) and leak_same < len(pick)
    ml = {}
    for c in ml_cells or []:
        ts = [t for t in pick][-ml_dates:]
        hits = 0
        for t in ts:
            b, _ = m_scores(m_frames(d, until=t), c, cols, until=t)
            p, _ = m_scores(m_frames(build(perturb_raw(raw, t, rng)), until=t), c, cols, until=t)
            hits += _same(b, p, t)
        ml[c["name"]] = hits / len(ts) if ts else None
        ok = ok and bool(ts) and hits == len(ts)
    if ml:
        out["M 같음"] = ml
    out["pass"] = bool(ok)
    return out


def _nz(s) -> str:
    return re.sub(r"[\s\-\.·]", "", str(s or "")).upper()


def kr_bowl(name, index_name) -> str | None:
    """국내 상장 ETF 이름·기초지수 → 그릇(없으면 None). 환헤지·레버리지·커버드 등 제외 낱말이 있으면 None."""
    n, i = _nz(name), _nz(index_name)
    if any(_nz(w) in n for w in KR_EXCLUDE):
        return None
    if ("필라델피아" in n and "반도체" in n) or "PHLXSEMICONDUCTOR" in i:
        return "CHIPS"
    if "나스닥100" in n or "NASDAQ100" in n or "NASDAQ100" in i:
        return "HITEC"
    if "배당다우존스" in n or "DOWJONESUSDIVIDEND100" in i:
        return "BIGVAL"
    if "러셀2000" in n or "RUSSELL2000" in n or "RUSSELL2000" in i:
        return "SMALL"
    if "미국" in n and "S&P" in n + i:
        for b, words in KR_SECTOR.items():
            if any(w in n for w in words):
                return b
    return None


def s2_bowls(kr: pd.DataFrame | None) -> dict:
    """S2(수익 보기 전): 2025-06-30까지 마지막 60거래일, 그릇마다 환노출 국내 ETF가 상장 1년 · 거래대금 중앙값 5천만 원 ·
    18차 S2′(|종가÷NAV−1의 부호 있는 평균| ≤ 0.3%, 중앙값 ≤ 순자산 최대 국내 S&P500 ETF + 0.25%p)를 넘는지. 로그에는 그릇별 수만."""
    if kr is None or not len(kr):
        return {"pass": False, "why": "kr/etf_all 없음", "ok": [], "bowls": {}}
    df = kr.assign(date=pd.to_datetime(kr["date"]))
    df = df[df["date"] <= LAST]
    first_seen = df.groupby("code")["date"].min()
    cal = R10.etf_trading_days(df) if (df["code"] == "069500").any() else pd.DatetimeIndex(sorted(df["date"].unique()))
    days = pd.DatetimeIndex(sorted(set(cal)))[-R17.S2_WIN:]
    rec = df[df["date"].isin(days)].copy()
    rec["gap"] = pd.to_numeric(rec["close"], errors="coerce") / pd.to_numeric(rec["nav"], errors="coerce") - 1
    stat = rec.groupby("code").agg(mean=("gap", "mean"), med=("gap", lambda s: s.abs().median()),
                                   value=("value", lambda s: pd.to_numeric(s, errors="coerce").median()))
    last = rec.drop_duplicates("code", keep="last").set_index("code")
    nm = last["name"].map(R17._norm)
    sp = [c for c, n in nm.items() if re.search(r"미국S&P500(TR)?(\(합성\))?$", n) and not any(x in n for x in R17.S2_EXCLUDE)]
    na = pd.to_numeric(last.loc[sp, "net_assets"], errors="coerce").dropna() if sp else pd.Series(dtype=float)
    if na.empty:
        return {"pass": False, "why": "국내 S&P500 ETF 없음", "ok": [], "bowls": {}}
    base = float(stat.loc[na.idxmax(), "med"])
    idx_name = last["index_name"] if "index_name" in last.columns else pd.Series("", index=last.index)
    per = {b: {"후보": 0, "상장1년": 0, "거래대금": 0, "S2′": 0, "자격": 0} for b in BOWLS}
    for c in last.index:
        b = kr_bowl(last.at[c, "name"], idx_name.get(c, ""))
        if b is None:
            continue
        s = stat.loc[c]
        old = bool(first_seen.get(c, LAST) <= LAST - pd.DateOffset(years=1))
        val = bool(s["value"] == s["value"] and s["value"] >= R17.S2_VALUE)
        gap = bool(s["mean"] == s["mean"] and abs(s["mean"]) <= R18.S2P_MEAN and s["med"] <= base + R18.S2P_ADD)
        p = per[b]
        p["후보"] += 1
        p["상장1년"] += old
        p["거래대금"] += val
        p["S2′"] += gap
        p["자격"] += old and val and gap
    ok = [b for b in BOWLS if per[b]["자격"] > 0]
    return {"pass": len(ok) >= S2_MIN_BOWLS, "ok": ok, "bowls": per, "sp500_median_base": round(base, 5),
            "days": [str(days[0].date()), str(days[-1].date())] if len(days) else None}


def gates_all(raw: dict, man: dict, *, kr: pd.DataFrame | None, ml_leak: bool = True) -> tuple[dict, dict]:
    g = {"G0 파일·SHA": g_files(raw, man)}
    if not g["G0 파일·SHA"]["pass"]:
        g["pass"] = False
        return g, {"d": None, "bowls": []}
    d = build(raw)
    g["G1 그릇 빈 날"] = g_gaps(d)
    g["G2 일 수익 곱 = 달 수익"] = g_monthly(raw, d)
    g["G4 2000년 뒤 0줄"] = g_cut(d)
    s2 = s2_bowls(kr)
    g["G5 국내 실행(S2)"] = s2
    bowls = s2["ok"] if s2["pass"] else []
    cs = cells()
    g["G3 누수 흔들기(원자료부터)"] = leak_test(raw, bowls or list(BOWLS), ml_cells=[c for c in cs if c["kind"] == "ml"] if ml_leak else None)
    g["pass"] = all(v["pass"] for k, v in g.items() if isinstance(v, dict))
    return g, {"d": d, "bowls": bowls}


# ---------------------------------------------------------------- 읽기·표·실행

def plain(v):
    return R11.plain(v)


def load_raw(conn, store, *, confirm: bool = False) -> dict:
    """켄 프렌치 파일(R2 `ff/`) + 판(manifest) + KRX ETF 전체(S2용, 2024-01~2025-06) + 원/달러(DB, 보고).
    확인(R19C)이면 미국 ETF 수정 종가(DB)와 SCHD(R2)도. 2025-07 뒤 줄은 읽자마자 버린다."""
    from quant.ingest import french as F
    raw = {f: x for f in FILES if (x := F.load(store, f)) is not None}
    for f, x in raw.items():
        raw[f] = x[pd.to_datetime(x["date"]) <= LAST]
    man = store.get_json("ff/manifest.json", {}) or {}
    out = {"ff": raw, "manifest": man, "kr": None, "fx": pd.Series(dtype=float), "etf": {}}
    try:
        from quant.kr import krx_index as KI
        kr = KI.load(store, "etf_all")
        if len(kr):
            kr = kr[(pd.to_datetime(kr["date"]) >= pd.Timestamp("2024-01-01")) & (pd.to_datetime(kr["date"]) <= LAST)]
        out["kr"] = kr
    except Exception:  # noqa: BLE001 — S2가 '없음'으로 미달 처리
        out["kr"] = None
    if conn is not None and hasattr(conn, "cursor"):
        with conn.cursor() as cur:
            cur.execute("""select distinct on (ref_date) ref_date, value from macro_series where series = 'DEXKOUS' and ref_date <= %s
                           order by ref_date, release_date desc""", (LAST.date(),))
            fx = pd.DataFrame(cur.fetchall(), columns=["date", "value"])
            out["fx"] = fx.set_index(pd.to_datetime(fx["date"]))["value"].astype(float).sort_index() if len(fx) else pd.Series(dtype=float)
            if confirm:
                codes = sorted({REF_ETF} | {v for v in ETF.values() if v != "SCHD"})
                cur.execute("""select i.code, p.date, p.close * p.adj_factor from prices_daily p join instruments i on i.id = p.instrument_id
                               where i.market = 'US' and i.code = any(%s) and p.date <= %s""", (codes, LAST.date()))
                pr = pd.DataFrame(cur.fetchall(), columns=["code", "date", "adj"])
                for t, g in pr.groupby("code"):
                    out["etf"][t] = g.assign(date=pd.to_datetime(g["date"])).set_index("date")["adj"].astype(float).sort_index()
    if confirm:
        from quant.ingest import etf_shares as E
        f = store.get_frame(f"{E.PX_ROOT}/SCHD.parquet")
        if f is not None and len(f):
            f = f.assign(date=pd.to_datetime(f["date"])).set_index("date").sort_index()
            out["etf"]["SCHD"] = f.loc[f.index <= LAST, "adj_close"].astype(float)
    return out


def table(meta: dict, gates: dict, pre: dict | None = None, rows: dict | None = None, gate: dict | None = None,
          extra: dict | None = None) -> str:
    L = []
    if meta.get("rerun"):
        L += [f"다시 잼({meta['rerun']['run_no']}번째): {meta['rerun']['reason']} — 누적 N {meta.get('n_trials')}", ""]
    L += [f"# 19차(설계 #{PLAN_ISSUE}) 그릇의 반기 계절성 · 코드 {meta.get('code_version')} · 칸 해시 {meta.get('cells_hash')}", "",
          f"잰 칸 {meta.get('measured', 0)} · 누적 N {meta.get('n_trials')} · DSR 시도 수 = 이번 라운드에서 잰 칸 수 + 가족 누적(S1 +1, M +25), "
          f"프로그램 전체 N DSR은 나란히 보고 · 그릇 {meta.get('bowls')}", ""]
    if meta.get("note"):
        L += [f"**{meta['note']}**", ""]
    L += ["## 자료 관문(평균 수익은 출력하지 않음)", ""]
    for k, v in gates.items():
        if isinstance(v, dict):
            vv = {a: b for a, b in v.items() if a != "pass"}
            L.append(f"- {k}: {'○' if v.get('pass') else '×'} {json.dumps(plain(vv), ensure_ascii=False, default=str)[:2500]}")
    if pre:
        L += ["", "## 수익 보기 전 S0(실제 TE·회전 — 장부는 돌리되 평균 수익은 보지 않음)", "",
              "| 칸 | 잼 | 시작 | N | 년수 | TE | 연 비용 | 문턱 | μ* | c | 이유 |", "|---|---|---|---|---|---|---|---|---|---|---|"]
        for n, p in pre.items():
            a = p.get("s0") or {}
            f2 = lambda x: "—" if x is None or x != x else f"{x:.2f}"  # noqa: E731
            L.append(f"| {n} | {'○' if p.get('measure') else '×'} | {p.get('start', '—')} | {a.get('n', '—')} | {f2(a.get('years'))} | "
                     f"{R11.pct(a.get('te'))} | {R11.pct(a.get('cost'), 2)} | {f2(a.get('bar'))} | {R11.pct(a.get('mu_star'))} | "
                     f"{R11.pct(a.get('cap'))} | {p.get('why')} |")
    if rows:
        L += ["", "## 발견(1946~1999-12, 달러, 기준 미국 시장)", "",
              "| 칸 | 이긴 비율 | 사슬 차이 | DSR(N) | DSR(전체 N) | 앞 절반 | 뒤 절반 | 비용 2배 | 1975 전 0.50% | 12개월 뺌 | 5일 늦춤 | "
              "고루 들기 대비 | 하나씩 뺀 최소 | 반대 반기 대비 | S1 대비 | TE | 연 갈아타기 | 통과 |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
        for n, r in rows.items():
            if "error" in r:
                L.append(f"| {n} | 오류: {r['error']} |")
                continue
            g = (gate or {}).get("cells", {}).get(n, {})
            f2 = lambda x: "—" if x is None or x != x else f"{x:.2f}"  # noqa: E731
            L.append(f"| {n} | {R11.pct(r['win'], 0)} | {R11.pp(r['chain_diff'])} | {f2(g.get('dsr'))}({g.get('n_dsr', '—')}) | "
                     f"{f2(g.get('dsr_program_report'))} | {R11.pp(r['half1'])} | {R11.pp(r['half2'])} | {R11.pp(r['cost_x2'])} | "
                     f"{R11.pp(r['old_cost'])} | {R11.pp(r['chain_diff_no_block'])} | {R11.pp(r['delay5'])} | {R11.pp(r.get('vs_ew'))} | "
                     f"{R11.pp(r.get('loo_min'))} | {R11.pp(r.get('vs_fake'))} | {R11.pp(r.get('vs_s1'))} | {R11.pct(r['te'])} | "
                     f"{f2(r.get('switches_per_year'))} | {'○' if g.get('pass') else '×'} |")
        if gate:
            L += ["", f"올림(R19C): {gate.get('promote') or '없음'}"]
    if extra:
        L += ["", "## 보고(판정에 쓰지 않음)", ""] + [f"- {k}: {json.dumps(plain(v), ensure_ascii=False, default=str)[:1500]}" for k, v in extra.items()]
    return "\n".join(L) + "\n"


def _write(out, name: str, md: str, js: dict) -> None:
    (out / f"{name}.md").write_text(md)
    (out / f"{name}.json").write_text(json.dumps(plain(js), ensure_ascii=False, indent=1, default=str))
    print(md)


def _strip(r: dict) -> dict:
    return {k: v for k, v in r.items() if not k.startswith("_")}


def _lock_count(conn, key: str = KEY) -> int:
    if conn is None or not hasattr(conn, "cursor"):
        return 0
    from quant.kr.oneshot import LOCK
    with conn.cursor() as cur:
        cur.execute("select count(*) from experiments where strategy = %s", (key + LOCK,))
        return int(cur.fetchone()[0])


def run(conn, store, *, ids: set[str], sha: str, out, log=print) -> int:
    """R19_GATES: 관문·S2·S0(잠금 없음). R19: 관문 → S0 → 칸 목록 저장 → 잠금 → S1 1회 → 조건부 M1 → M2 → 판정 → 기록. R19C: 올린 1칸 확인."""
    from quant.kr import oneshot
    from quant.kr.run import fresh_conn
    t_0 = time.time()
    cs = cells()
    by = {c["name"]: c for c in cs}
    meta = {"plan_issue": PLAN_ISSUE, "round": 19, "code_version": sha, "n_trials": PREV_TRIALS, "cells": len(cs), "cells_hash": cells_hash(cs)}
    if "R19C" in ids:
        return run_confirm(conn, store, sha=sha, out=out, log=log, meta=meta)
    reason = os.environ.get("R19_RERUN") or None
    if "R19" in ids and oneshot.taken(conn, KEY) and not reason:
        raise SystemExit(f"{KEY}: 이미 잠겨 있다 — 한 번만 잰다")
    src = load_raw(conn, store)
    raw, man = src["ff"], src["manifest"]
    g, ctx = gates_all(raw, man, kr=src["kr"])
    d, bowls = ctx["d"], ctx["bowls"]
    meta["bowls"] = ",".join(bowls) if bowls else "—"
    log("자료 관문: " + ("통과" if g["pass"] else "미달") + " " + " ".join(f"{k.split()[0]}={'○' if v['pass'] else '×'}"
                                                                     for k, v in g.items() if isinstance(v, dict)))
    pre: dict = {}
    if g["pass"]:
        sc1 = s1_scores(d)
        pre["S1_HALF"] = precheck(d, by["S1_HALF"], bowls, select(sc1, bowls))
        for m in ("M1_RIDGE", "M2_HGB"):
            pre[m] = {"measure": False, "conditional": True, "why": f"조건부 — {by[m]['cond']}"}
    if not g["pass"] or "R19" not in ids:
        _write(out, "r19", table(meta, g, pre), {"meta": meta, "gates": g, "pre": pre})
        return 0 if (g["pass"] or "R19" not in ids) else 1
    if not pre["S1_HALF"]["measure"]:
        meta["note"] = "S1이 실제 S0를 못 넘음 → 잠그지 않고 끝(시도 0, M은 S1이 있어야 열림)"
        _write(out, "r19", table(meta, g, pre), {"meta": meta, "gates": g, "pre": pre})
        return 0
    if store is not None:
        store.put_json("lab/r19/cells.json", {"hash": meta["cells_hash"], "plan": PLAN_ISSUE, "cells": cs, "bowls": bowls, "pre": plain(pre)})
    conn = fresh_conn(conn)
    before = _lock_count(conn)
    oneshot.acquire(conn, KEY, plan=PLAN_ISSUE, period=PERIOD, sha=sha, data_version=f"cells:{meta['cells_hash']}|bowls:{','.join(bowls)}",
                    reason=reason)
    fx = src.get("fx")
    rows: dict = {}
    navs: dict = {}
    info_ml: dict = {}
    try:
        sc = s1_scores(d)
        rows["S1_HALF"] = measure(d, by["S1_HALF"], bowls, sc, s1_scores(d, opposite=True), fx=fx)
        navs["S1_HALF"] = rows["S1_HALF"]["_nav"]
    except Exception as e:  # noqa: BLE001 — 오류 난 칸도 센다
        rows["S1_HALF"] = {"error": f"{type(e).__name__}: {str(e)[:120]}"}
    gate = gate_cells(rows, cs)
    extra: dict = {}
    if "error" not in rows["S1_HALF"]:
        try:
            extra["S1 반기 경계 민 판(순위)"] = shift_report(d, bowls, rows["S1_HALF"]["chain_diff"])
        except Exception as e:  # noqa: BLE001
            extra["S1 반기 경계 민 판(순위)"] = {"error": type(e).__name__}
    frames: dict = {}
    if gate["cells"].get("S1_HALF", {}).get("pass"):
        for mname in ("M1_RIDGE", "M2_HGB"):
            c = by[mname]
            if mname == "M2_HGB" and not (rows.get("M1_RIDGE", {}).get("vs_s1", float("nan")) > 0):
                pre[mname]["why"] = "조건 미달(M1 사슬 > S1 아님) → 재지 않음(N에 안 넣음)"
                break
            try:
                ms, info = cell_scores(d, c, bowls, frames=frames)
                info_ml[mname] = info
                dec = select(ms, bowls)
                pc = precheck(d, c, bowls, dec) if dec else {"measure": False, "why": "예측 없음(학습 표본 부족)"}
                pre[mname] = pc | {"conditional": True}
                if not pc["measure"]:
                    if mname == "M1_RIDGE":
                        pre["M2_HGB"]["why"] = "M1을 재지 않음(S0 미달) → 열지 않음(N에 안 넣음)"
                    break
                fake, _ = cell_scores(d, c, bowls, opposite=True, frames=frames)
                rows[mname] = measure(d, c, bowls, ms, fake, s1_nav=navs.get("S1_HALF"), fx=fx)
            except Exception as e:  # noqa: BLE001
                rows[mname] = {"error": f"{type(e).__name__}: {str(e)[:120]}"}
            gate = gate_cells(rows, cs)
    else:
        for m in ("M1_RIDGE", "M2_HGB"):
            pre[m]["why"] = "조건 미달(S1이 발견 관문을 다 넘지 못함) → 재지 않음(N에 안 넣음)"
    gate["promote"] = promote(gate, rows)
    n_trials = PREV_TRIALS + len(rows) * (before + 1)
    meta.update({"n_trials": n_trials, "measured": len(rows)})
    if reason:
        meta["rerun"] = {"reason": reason, "run_no": before + 1}
    for n, r in rows.items():
        if "error" in r:
            continue
        if gate["cells"].get(n, {}).get("pass"):
            try:
                nt = tax_book(d, r["_dec"], bowls)
                extra[f"{n} 일반 계좌 15.4% 판"] = {"chain_diff": chain_diff(nt, level(d.mkt), COST)}
            except Exception as e:  # noqa: BLE001
                extra[f"{n} 일반 계좌 15.4% 판"] = {"error": type(e).__name__}
        extra[f"{n} 보고"] = {k: r.get(k) for k in ("end_1998_report", "delay_month_report", "krw_report", "hac_report", "mdd", "mdd_ref",
                                                   "switches_per_year", "loo", "decisions")} | {"rw_p": gate["cells"].get(n, {}).get("rw_p_report")}
    if info_ml:
        extra["M 학습"] = info_ml
    log(f"잰 칸 {len(rows)} · 통과 {sum(1 for v in gate['cells'].values() if v.get('pass'))} · 올림 {gate['promote']} ({time.time() - t_0:.0f}초)")
    if store is not None:
        pm = gate["promote"]
        store.put_json("lab/r19/promote.json", {"plan": PLAN_ISSUE, "cells_hash": meta["cells_hash"], "bowls": bowls,
                                                "name": pm, "cell": by[pm] if pm else None})
    conn = fresh_conn(conn)
    if conn is not None:
        from quant.lab.registry import DbRegistry, Experiment
        reg = DbRegistry(conn)
        dv = "ff:" + ",".join(sorted({(man.get(f) or {}).get("vintage") or "" for f in FILES})) + f"|bowls:{','.join(bowls)}"
        for n, r in rows.items():
            m = _strip(r) | {"gate": plain(gate["cells"].get(n)), "n_trials": n_trials, "n_round": len(rows), "domain": "discovery",
                             "family": by[n]["family"], "hash": by[n]["hash"], "pre": plain(pre.get(n))}
            reg.add(Experiment(f"R19_{n}", by[n]["id"], {"plan": PLAN_ISSUE, "round": 19, "cell": {x: y for x, y in by[n].items() if x != "name"}},
                               PERIOD, dv, sha, plain(m), False))
        conn.commit()
    meta["elapsed_s"] = round(time.time() - t_0)
    _write(out, "r19", table(meta, g, pre, rows, gate, extra), {"meta": meta, "gates": g, "pre": pre, "gate": gate, "extra": extra,
                                                               "rows": {n: _strip(r) for n, r in rows.items()}})
    return 0


def tax_book(d: Data, dec: dict, cols: list[str]) -> pd.Series:
    """보고(통과 칸만): 일반 계좌 — 팔 때마다 이익의 15.4%(평균 단가, 손실 상계 없음). 체결 규칙은 `run_book`과 같다."""
    days = d.days
    plan = {}
    for t, w in dec.items():
        i = days.searchsorted(t)
        if i + 1 < len(days) and days[i] == t:
            plan[i + 1] = w
    if not plan:
        return pd.Series(dtype=float)
    Rv = np.nan_to_num(d.R[cols].to_numpy(float))
    pos = {c: j for j, c in enumerate(cols)}
    h = np.zeros(len(cols))
    basis = np.zeros(len(cols))
    nav = np.full(len(days), np.nan)
    s0_ = min(plan)
    drag = 1 - FEE / 252
    for t in range(s0_, len(days)):
        if t > s0_:
            h *= (1 + Rv[t]) * drag
        if t in plan:
            V = h.sum() if t > s0_ else 1.0
            tgt = np.zeros(len(cols))
            for a, x in plan[t].items():
                tgt[pos[a]] = x
            new = tgt * V
            tax = 0.0
            for j in range(len(cols)):
                sold = max(h[j] - new[j], 0.0)
                if sold > 1e-12 and h[j] > 0:
                    tax += R18.TAX * max(sold * (1 - basis[j] / h[j]), 0.0)
                    basis[j] *= 1 - sold / h[j]
            tr = np.abs(new - h).sum() if t > s0_ else 0.0
            V2 = V - COST * tr - tax
            new = tgt * V2
            for j in range(len(cols)):
                bought = max(new[j] - (h[j] if t > s0_ else 0.0), 0.0)
                basis[j] += bought
            h = new
        nav[t] = h.sum()
    return pd.Series(nav, index=days).iloc[s0_:]


def etf_version(d: Data, dec: dict, cols: list[str], etf: dict[str, pd.Series]) -> dict:
    """확인 ETF 판(같은 결정, 2002-01~): 수익을 실제 미국 상장 ETF로(BIGVAL은 SCHD가 있는 날부터, 그 전은 켄 프렌치 값). 기준 SPY."""
    spy = etf.get(REF_ETF)
    need = [ETF[b] for b in cols if b != "BIGVAL"]
    miss = [t for t in need + [REF_ETF] if t not in etf or not len(etf[t])]
    if spy is None or miss:
        return {"pass": False, "why": f"가격 없음: {miss}"}
    days = spy.loc[ETF_FIRST - pd.Timedelta(days=10):LAST].index
    R = pd.DataFrame(index=days)
    late = {}
    for b in cols:
        if b == "BIGVAL":
            r = etf["SCHD"].pct_change(fill_method=None).reindex(days) if "SCHD" in etf else pd.Series(np.nan, index=days)
            kf = d.R["BIGVAL"].reindex(days)
            R[b] = r.where(r.notna(), kf)
        else:
            R[b] = etf[ETF[b]].pct_change(fill_method=None).reindex(days)
        first = R[b].first_valid_index()
        late[b] = str(first.date()) if first is not None else None
    span = R.loc[ETF_FIRST:]
    holes = {b: int(span[b].isna().sum()) for b in cols}
    if any(v > 0 for v in holes.values()):
        return {"pass": False, "why": "ETF 수익 빈 날", "holes": holes}
    pre_ = [t for t in sorted(dec) if t < ETF_FIRST]
    seed = {days[days < ETF_FIRST][-1]: dec[pre_[-1]]} if pre_ and (days < ETF_FIRST).any() else {}   # 2002-01 첫 거래일에 그때 보유로 시작
    dd = seed | asof_dec(days, {t: w for t, w in dec.items() if t >= ETF_FIRST})
    nav, _ = run_book(Data(days, pd.Series(0.0, index=days), pd.Series(0.0, index=days), R, None, LAST), dd, cols, R=R)
    ref = spy.reindex(days)
    return {"chain_diff": chain_diff(nav, ref, COST), "start": str(nav.dropna().index[0].date()) if len(nav.dropna()) else None,
            "first_return_day": late, "_nav": nav, "_ref": ref}


def run_confirm(conn, store, *, sha: str, out, log=print, meta: dict) -> int:
    """R19C: 올린 1칸만, 2000-01~2025-06 한 번(결정은 1926년부터 이어서, 평가만 이 구간, 조절값·그릇·비용 그대로). 올린 칸이 없으면 돌리지 않는다."""
    from quant.kr import oneshot
    from quant.kr.run import fresh_conn
    prom = (store.get_json("lab/r19/promote.json", {}) or {}) if store is not None else {}
    if not prom.get("name"):
        print("19차 확인: 올린 칸 없음 → 돌리지 않는다(2000~2025-06은 달력 가족에 깨끗한 채로 둠)")
        return 0
    key = KEY + "C"
    reason = os.environ.get("R19_RERUN") or None
    if oneshot.taken(conn, key) and not reason:
        raise SystemExit(f"{key}: 이미 잠겨 있다 — 확인은 한 번만")
    cell = prom["cell"] | {"name": prom["name"]}
    bowls = prom["bowls"]
    src = load_raw(conn, store, confirm=True)
    d = build(src["ff"], end=LAST, panel=cell["kind"] == "ml")
    conn = fresh_conn(conn)
    oneshot.acquire(conn, key, plan=PLAN_ISSUE, period="valid", sha=sha, data_version=f"cell:{cell['name']}:{cell['hash']}|bowls:{','.join(bowls)}",
                    reason=reason)
    scores, _ = cell_scores(d, cell, bowls)
    dec = select(scores, bowls)
    nav, _ = run_book(d, dec, bowls)
    ref = level(d.mkt)
    part = nav.loc[CONF_FIRST:].dropna()
    part = part / part.iloc[0]
    r = R17.score(part, ref, COST)
    ew = run_book(d, ew_dec(d, bowls, min(dec)), bowls)[0].loc[CONF_FIRST:].dropna()
    r["vs_ew"] = chain_vs(part, ew / ew.iloc[0])
    r["out_paper"] = R17.slice_chain(part, ref, OUT_PAPER, None, COST)
    e = etf_version(d, dec, bowls, src.get("etf") or {})
    r["etf"] = _strip(e)
    fx = src.get("fx")
    if "_nav" in e and fx is not None and len(fx):
        f = fx.reindex(e["_nav"].index).ffill()
        r["krw_report"] = chain_diff((e["_nav"] * f).dropna(), (e["_ref"] * f).dropna(), COST)
    g = {"사슬 > 시장": r["chain_diff"] > 0, "이긴 비율 ≥ 50%": r["win"] >= CONF_WIN_BAR, "사슬 > 그릇 고루 들기": r["vs_ew"] > 0,
         "2007-01~2025-06 사슬 차이 > 0": r["out_paper"] > 0, "ETF 판 사슬 > SPY": (e.get("chain_diff") or float("nan")) > 0}
    r["gates"] = {a: bool(b) for a, b in g.items()}
    r["pass"] = all(r["gates"].values())
    log(f"19차 확인 {cell['name']}: {'통과' if r['pass'] else '미달'}")
    if store is not None:
        store.put_json("lab/r19/confirm.json", {"plan": PLAN_ISSUE, "name": cell["name"], "pass": r["pass"], "gates": r["gates"]})
    conn = fresh_conn(conn)
    if conn is not None:
        from quant.lab.registry import DbRegistry, Experiment
        DbRegistry(conn).add(Experiment(f"R19C_{cell['name']}", cell["id"], {"plan": PLAN_ISSUE, "round": 19, "confirm": True}, "valid",
                                        "2000-01~2025-06", sha, plain(_strip(r)), False))
        conn.commit()
    md = "\n".join([f"# 19차 확인(R19C) {cell['name']} — 2000-01~2025-06 · 그릇 {','.join(bowls)}", "",
                    f"- 이긴 비율 {R11.pct(r['win'], 0)} · 사슬 차이 {R11.pp(r['chain_diff'])} · 고루 들기 대비 {R11.pp(r['vs_ew'])} · "
                    f"2007~ 사슬 차이 {R11.pp(r['out_paper'])} · ETF 판(vs SPY) {R11.pp(e.get('chain_diff'))} · 원화 판(보고) {R11.pp(r.get('krw_report'))}",
                    f"- 관문: {json.dumps(r['gates'], ensure_ascii=False)} → {'통과' if r['pass'] else '미달'}"]) + "\n"
    _write(out, "r19c", md, {"meta": meta, "cell": cell, "bowls": bowls, "result": _strip(r)})
    return 0
