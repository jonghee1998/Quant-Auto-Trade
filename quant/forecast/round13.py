"""실험실 13차(설계 #300): 늘 주식 100%로 S&P와 **다른 것**을 드는 규칙 — 발견만.

질문: 다른 나라 17쌍(자국 H ↔ 미국 U, 1975~1999 달, 달러)에서 찾은 갈아타기(A)·기울이기(B)·패널 ML(C) 규칙과
미국 스타일 고정 보유(D, 1927~1999)가 U(미국 시장) 보유를 이기나. 통과한 칸만 확인(R13C: 국장↔미장 원화 2001~2026)으로 올린다.

실행: lab-kr `mode=run ids=R13_GATES`(자료 관문만, 잠금 없음, 시도 0) → `ids=R13`(관문 → 구조·실행 가능 점검(수익 안 봄)
→ 칸 목록·해시 저장 → 잠금 → 1회 → 발견 관문 자동 판정). 다시 재기는 사람이 `R13_RERUN`에 이유를 적을 때만이고, 그때 N이 는다.
`R13C`(확인)는 올린 칸이 생기면 설계 #300의 절차 그대로 만든다(조절값·문턱이 설계에 다 적혀 있다). 올린 칸이 없으면 돌리지 않는다.

자료(R2. 받는 코드는 quant/ingest/french.py·longrun.py, quant/kr/krx_index.py):
- 켄 프렌치 나라별 수익 묶음 `ff/F-F_International_Countries`(배당 포함)·`_Wout_Div`(미포함): 'Not Reqd' 표의 Mkt 열(달, 달러).
- U = 켄 프렌치 `F-F_Research_Data_Factors`(달) Mkt−RF + RF. **나라 묶음에 미국이 없어서** U 배당수익률은 실러 D/P로 잰다
  (12차 '알려진 날' 규칙: 1926년부터 분기 끝 달(3·6·9·12월) D만, 분기 끝에서 4개월 뒤 달말부터. P는 그 달 평균이라 그 달 말에 안다).
- H 배당수익률 = 배당 포함 − 미포함 달 수익의 지난 12개월 합(그 달 말에 안다).
- JST `longrun/jst`(연): 관문 Q2(1975~2019 나라별 맞춤)와 ⑥(1880~1969 부호 점검, 1969까지만 읽는다).
- D: 켄 프렌치 `Portfolios_Formed_on_D-P`(달 판만 → D1은 달 장부, Hi 30)·`10_Industry_Portfolios_daily`(HiTec = 사업 장비 BusEq)·
  `6_Portfolios_2x3_daily`(BIG LoBM)·`F-F_Research_Data_Factors_daily`(시장). 11차 장부(`round11.book`).
- KRX `kr/etf_names/`(2026-11-30·2025-11-28): S2 실행 가능(D칸).
- 발견 자료는 1999-12에서 자르고, 남아 있으면 `DiscoveryCut`.

쌍 장부(달): 달 t 말 신호 → t 말에 맞춤(바뀐 비중 1당 편도 1990 전 0.50%, 뒤 0.25% — H↔U 통째 갈아타기는 2배) → t+1 달 수익.
보수 H 연 0.40%·U 연 0.10%(달마다 1/12). 처음엔 U에서 시작한다(B는 첫 달 목표로 맞추며 비용을 낸다). 'keep'(그대로)는 직전 보유 유지.
모은 장부 = 17쌍 달 수익의 단순 평균(달마다 똑같이 나눈 것). 기준선 U 보유는 비용·보수 0. 50:50은 첫 달과 해마다 12월 말에 맞춘다(비용·보수 냄).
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
from .round12 import expanding_pct

PLAN_ISSUE = 300
PREV_TRIALS = 657
ROUND_TRIALS = 14
KEY = "R13"
PERIOD = "dev"
DISC_FIRST = pd.Period("1975-01", "M")
DISC_LAST = pd.Period("1999-12", "M")
DISC_END = pd.Timestamp("1999-12-31")
PAIRS = ("AUS", "AUT", "BEL", "CAN", "DNK", "FRA", "DEU", "HKG", "ITA", "JPN", "NLD", "NOR", "SGP", "ESP", "SWE", "CHE", "GBR")
NO_JPN = "JPN"
BUNDLE, BUNDLE_X = "F-F_International_Countries", "F-F_International_Countries_Wout_Div"
KF_M, KF_D = "F-F_Research_Data_Factors", "F-F_Research_Data_Factors_daily"
COST_OLD, COST_NEW = 0.005, 0.0025
COST_SWITCH = pd.Period("1990-01", "M")
FEE_H, FEE_U = 0.004, 0.001
BUF = 0.05
MIN_HIST = 120
HALF = pd.Timestamp("1987-12-31")                      # 앞 절반 1975~87 · 뒤 절반 1988~99
D_DEC = pd.Timestamp("1927-06-30")                     # D 첫 결정(1927-06 마지막 거래일) → 7월 체결
D_HALF = pd.Timestamp("1962-12-31")
D_COST_OLD, D_COST_NEW, D_FIXED_END = 0.005, 0.001, pd.Timestamp("1975-05-01")
D_FEE = 0.005
GD_STARTS = (pd.Timestamp("1928-10-01"), pd.Timestamp("1932-06-30"))
JST_FIRST, JST_LAST, JST_MIN_YEARS = 1880, 1969, 10
JST_ODD = (-0.95, 5.0)                                 # 달러 연 수익이 이 밖이면 자료 오류(통화 단위 바뀜 등)로 보고 빈 해로 친다
JST_COST = COST_OLD
ML_FIRST = pd.Period("1985-01", "M")
FEATS = ["d1", "d3", "d6", "d12_1", "d60", "dy_pct", "dy_diff", "vol_diff", "dd_h"]
WIN_BAR, DSR_BAR, FWER = 0.55, 0.50, 0.10
PAIR_SHARE_BAR = 2 / 3
ALPHA_BAR, BREAKEVEN_BAR, ML_SWITCH_BAR = 0.01, 0.005, 0.5
STRUCT_BAR, STRUCT_W = 0.75, 0.2
Q1_DY_MAX, Q2_BAR = 0.15, 0.90
Q1_LATEST = pd.Period("1995-01", "M")                  # 이보다 늦게 시작하는 나라는 관문 미달(쓸 해가 너무 적다)
MAX_PROMOTE, MAX_PER_FAMILY, MAX_D = 4, 2, 1
SEED = 20261203
FAMILY = {"A": "쌍 갈아타기(규칙)", "B": "쌍 기울이기(규칙)", "C": "쌍 패널 ML", "D": "미국 스타일 고정 보유"}
JST_CELLS = ("A1_RM121", "A3_RVAL", "A4_VM", "B1_TILT_M", "B2_TILT_VM")
KNOWN = {"A1_RM6": "나라 모멘텀(Richards 1997, Asness 외 1997·2013)", "A1_RM121": "나라 모멘텀(Asness 외 1997·2013)",
         "A2_RMV": "나라 모멘텀", "A3_RVAL": "나라 가치(배당수익률, Asness 외 1997)", "A4_VM": "가치 + 모멘텀(Asness 외 2013)",
         "A5_LREV": "나라 장기 되돌림(Richards 1997, Balvers 외 2000)", "D1_HDIV": "고배당 효과", "D2_TECH": "산업 고정(알려진 효과 아님, 설계자가 2000년 뒤 결과를 앎)",
         "D3_LGRW": "성장주(가치 효과의 반대쪽, 설계자가 2000년 뒤 결과를 앎)"}
ETF_WORDS = {"D1_HDIV": ("배당다우존스",), "D2_TECH": ("나스닥100", "테크"), "D3_LGRW": ("나스닥100",)}
NAMES_NOW, NAMES_YEAR_AGO = "2026-11-30", "2025-11-28"


class DiscoveryCut(RuntimeError):
    """발견 코드가 2000-01-01 이후 자료를 받았다."""


# ---------------------------------------------------------------- 칸 목록(설계 #300 그대로, 14)

def cells() -> list[dict]:
    cs = [
        {"id": "A1_RM6", "family": "A", "rule": "mom", "L": 6, "buf": BUF},
        {"id": "A1_RM121", "family": "A", "rule": "mom", "L": "12-1", "buf": BUF},
        {"id": "A2_RMV", "family": "A", "rule": "unan", "Ls": [3, 6, "12-1"]},
        {"id": "A3_RVAL", "family": "A", "rule": "val", "hi": 0.7, "lo": 0.3, "min_hist": MIN_HIST},
        {"id": "A4_VM", "family": "A", "rule": "mv", "buf": BUF, "mid": 0.5, "min_hist": MIN_HIST},
        {"id": "A5_LREV", "family": "A", "rule": "lrev", "L": 60, "lo": 0.2, "hi": 0.8, "min_hist": MIN_HIST},
        {"id": "B1_TILT_M", "family": "B", "rule": "tilt_m", "w": [0.2, 0.5, 0.8], "buf": BUF},
        {"id": "B2_TILT_VM", "family": "B", "rule": "tilt_vm", "step": [0.15, 0.15], "band": 0.15, "min_hist": MIN_HIST},
        {"id": "C1_RIDGE", "family": "C", "rule": "ml", "model": "ridge", "alpha": 10.0, "band": 0.01, "first": str(ML_FIRST)},
        {"id": "C2_HGB", "family": "C", "rule": "ml", "model": "hgb", "depth": 2, "lr": 0.05, "iters": 200, "leaf": 50, "seeds": 5,
         "band": 0.01, "first": str(ML_FIRST)},
        {"id": "C3_AVG", "family": "C", "rule": "ml", "model": "avg", "band": 0.01, "first": str(ML_FIRST)},
        {"id": "D1_HDIV", "family": "D", "rule": "hold", "file": "Portfolios_Formed_on_D-P", "col": "Hi 30", "freq": "M"},
        {"id": "D2_TECH", "family": "D", "rule": "hold", "file": "10_Industry_Portfolios_daily", "col": "HiTec", "freq": "D"},
        {"id": "D3_LGRW", "family": "D", "rule": "hold", "file": "6_Portfolios_2x3_daily", "col": "BIG LoBM", "freq": "D"},
    ]
    for c in cs:
        c["name"] = c["id"]
        c["hash"] = hashlib.sha256(json.dumps({k: v for k, v in c.items() if k not in ("name", "hash")}, sort_keys=True).encode()).hexdigest()[:12]
    return cs


def cells_hash(cs: list[dict]) -> str:
    return hashlib.sha256(json.dumps([{k: v for k, v in c.items() if k != "hash"} for c in cs], sort_keys=True).encode()).hexdigest()[:16]


# ---------------------------------------------------------------- 자료

def _per(ix) -> pd.PeriodIndex:
    return pd.DatetimeIndex(ix).to_period("M")


def country_monthly(long: pd.DataFrame, end: pd.Period | None = DISC_LAST) -> pd.DataFrame:
    """나라 묶음 긴 표 → 달 × iso(Mkt, 소수). 'Dollar … Not Reqd' 표(달러, 조건 없는 넓은 시장)를 쓰고, 없으면 첫 달 표."""
    d = long[(long["freq"] == "M") & (long["series"] == "Mkt")]
    secs = list(dict.fromkeys(d["section"]))
    pick = [s for s in secs if "not reqd" in s.lower() and "dollar" in s.lower()] or [s for s in secs if "not reqd" in s.lower()] or secs[:1]
    d = d[d["section"] == pick[0]] if pick else d.iloc[:0]
    w = d.pivot_table(index="date", columns="iso", values="value", aggfunc="last").sort_index()
    w.index = _per(w.index)
    return w.loc[:end] if end is not None else w


def country_start(h: pd.Series, x: pd.Series) -> pd.Period | None:
    a, b = h.first_valid_index(), x.first_valid_index()
    return None if a is None or b is None else max(a, b)


def us_monthly(long: pd.DataFrame, end: pd.Period | None = DISC_LAST) -> pd.Series:
    from quant.ingest.french import wide
    f = wide(long, None, "M")
    f.columns = [str(c).strip() for c in f.columns]
    r = f["Mkt-RF"] + f["RF"]
    r.index = _per(r.index)
    return r.loc[:end] if end is not None else r


def shiller_pd(sh: pd.DataFrame, end: pd.Period | None = DISC_LAST) -> tuple[pd.Series, pd.Series]:
    w = sh.pivot_table(index="date", columns="series", values="value", aggfunc="last").sort_index()
    w.index = _per(w.index)
    if end is not None:
        w = w.loc[:end]
    return w["P"].astype(float), w["D"].astype(float)


def _check_cut(*frames, last: pd.Period = DISC_LAST) -> None:
    for f in frames:
        if f is None or not len(f):
            continue
        mx = f.index.max()
        bad = (mx > last) if isinstance(mx, pd.Period) else (pd.Timestamp(mx) > last.end_time)
        if bad:
            raise DiscoveryCut(f"{last} 뒤 자료가 들어왔다({mx})")


@dataclass
class Data:
    rH: pd.DataFrame          # 달 × iso: 나라 배당 포함 수익(달러)
    rX: pd.DataFrame          # 배당 미포함
    rU: pd.Series             # 미국 시장 총수익
    P: pd.Series              # 실러 P(그 달 평균)
    D: pd.Series              # 실러 D(연 배당, 분기 끝 달만 쓴다)
    vintage: dict = field(default_factory=dict)

    def check(self) -> None:
        _check_cut(self.rH, self.rX, self.rU, self.P, self.D)

    def copy(self) -> "Data":
        return Data(self.rH.copy(), self.rX.copy(), self.rU.copy(), self.P.copy(), self.D.copy(), dict(self.vintage))


def build(raw: dict) -> Data:
    months = pd.period_range(DISC_FIRST, DISC_LAST, freq="M")
    rH = country_monthly(raw["ctry"]).reindex(index=months, columns=list(PAIRS))
    rX = country_monthly(raw["ctry_x"]).reindex(index=months, columns=list(PAIRS))
    for c in PAIRS:                                                    # 나라마다 두 판이 다 있는 첫 달부터(그 전은 빈 값 — 그 쌍은 늦게 연다)
        f = country_start(rH[c], rX[c])
        if f is not None:
            rH.loc[rH.index < f, c] = np.nan
            rX.loc[rX.index < f, c] = np.nan
    rU = us_monthly(raw[KF_M]).reindex(months)
    P, D = shiller_pd(raw["shiller"])
    d = Data(rH, rX, rU, P, D)
    d.check()
    return d


def load_raw(store) -> tuple[dict, dict]:
    from quant.ingest import french as F
    from quant.ingest import longrun as L
    from quant.kr import krx_index as KI
    raw = {"ctry": F.load(store, BUNDLE), "ctry_x": F.load(store, BUNDLE_X), KF_M: F.load(store, KF_M), KF_D: F.load(store, KF_D),
           "shiller": L.load(store, "ie_data"), "jst": L.load(store, "jst"),
           **{c["file"]: F.load(store, c["file"]) for c in cells() if c["family"] == "D"},
           "names_now": KI.load_names(store, NAMES_NOW), "names_ago": KI.load_names(store, NAMES_YEAR_AGO)}
    man = {"ff": store.get_json("ff/manifest.json", {}) or {}, "longrun": store.get_json("longrun/manifest.json", {}) or {},
           "names": store.get_json("kr/etf_names/manifest.json", {}) or {}}
    return raw, man


# ---------------------------------------------------------------- 신호(그 달 말까지의 자료만)

def cum(r, L):
    """L개월 누적 수익. '12-1'은 t−11~t−1."""
    lg = np.log1p(r)
    if L == "12-1":
        return np.expm1(lg.shift(1).rolling(11, min_periods=11).sum())
    return np.expm1(lg.rolling(int(L), min_periods=int(L)).sum())


def us_dy(d: Data) -> pd.Series:
    """t 달 말에 아는 미국 배당수익률 = D(t−4 이전 마지막 분기 끝 달) ÷ P(t)."""
    idx = d.rH.index
    qe = [(t - 4) - ((t - 4).month % 3) for t in idx]
    return pd.Series(d.D.reindex(qe).to_numpy(float) / d.P.reindex(idx).to_numpy(float), index=idx)


def h_dy(d: Data) -> pd.DataFrame:
    """나라 배당수익률 = (배당 포함 − 미포함) 달 수익의 지난 12개월 합."""
    return (d.rH - d.rX).rolling(12, min_periods=12).sum()


def signals(d: Data) -> dict:
    S = {L: cum(d.rH, L).sub(cum(d.rU, L), axis=0) for L in (1, 3, 6, "12-1", 60)}
    S["rdy"] = h_dy(d).sub(us_dy(d), axis=0)
    S["vpct"] = S["rdy"].apply(lambda c: expanding_pct(c, MIN_HIST))
    S["lpct"] = S[60].apply(lambda c: expanding_pct(c, MIN_HIST))
    return S


def _side(x: pd.DataFrame, up, dn) -> pd.DataFrame:
    """조건 up → 1(H), dn → 0(U), 아니면 빈 값(그대로)."""
    return pd.DataFrame(np.where(up, 1.0, np.where(dn, 0.0, np.nan)), index=x.index, columns=x.columns)


def _apply_band(target: pd.DataFrame, band: float | None) -> pd.DataFrame:
    """목표 비중 → 맞추는 달만 남긴 표. band None: 목표가 바뀔 때만. band: 직전에 맞춘 목표와 band 넘게 다를 때만."""
    out = pd.DataFrame(np.nan, index=target.index, columns=target.columns)
    for c in target.columns:
        last = None
        for t, v in target[c].items():
            if v != v:
                continue
            if last is None or (abs(v - last) > band + 1e-9 if band is not None else abs(v - last) > 1e-12):
                out.at[t, c] = v
                last = v
    return out


def rule_plan(S: dict, cell: dict, preds: dict | None = None) -> tuple[pd.DataFrame, pd.Series]:
    """칸 → (달 × iso 맞춤 표: 값 = 그 달 말에 맞출 H 비중, 빈 값 = 그대로; 쌍마다 첫 결정 달 t0s — 신호가 준비된 달, 못 여는 쌍은 빠짐).
    장부는 쌍마다 자기 t0에 U로 연다(설계 '신호에 필요한 기록이 쌓인 뒤부터'). D칸은 쓰지 않는다."""
    r = cell["rule"]
    if r == "mom":
        x = S[cell["L"]]
        want, ready = _side(x, x > cell["buf"], x < -cell["buf"]), x.notna()
    elif r == "unan":
        xs = [S[L] for L in cell["Ls"]]
        up = np.logical_and.reduce([x > 0 for x in xs])
        dn = np.logical_and.reduce([x < 0 for x in xs])
        want, ready = _side(xs[0], up, dn), np.logical_and.reduce([x.notna() for x in xs])
    elif r == "val":
        v = S["vpct"]
        want, ready = _side(v, v >= cell["hi"], v <= cell["lo"]), v.notna()
    elif r == "mv":
        m, v = S["12-1"], S["vpct"]
        md = _side(m, m > cell["buf"], m < -cell["buf"])
        vd = _side(v, v > cell["mid"], v < cell["mid"])
        want = md.where(md == vd)
        ready = m.notna() & v.notna()
    elif r == "lrev":
        p = S["lpct"]
        want, ready = _side(p, p <= cell["lo"], p >= cell["hi"]), p.notna()
    elif r == "tilt_m":
        m = S["12-1"]
        lo, mid, hi = cell["w"]
        tgt = pd.DataFrame(np.where(m >= cell["buf"], hi, np.where(m <= -cell["buf"], lo, mid)), index=m.index, columns=m.columns).where(m.notna())
        ready = m.notna()
        return _apply_band(tgt, None), _first(ready)
    elif r == "tilt_vm":
        m, v = S["12-1"], S["vpct"]
        sm, sv = cell["step"]
        tgt = 0.5 + sm * np.sign(m) + sv * np.sign(v - 0.5)
        ready = m.notna() & v.notna()
        tgt = tgt.where(ready).clip(0.2, 0.8)
        return _apply_band(tgt, cell["band"]), _first(ready)
    elif r == "ml":
        p = preds[cell["model"]]
        want = _side(p, p >= cell["band"], p <= -cell["band"])
        ready = p.notna()
    else:
        raise ValueError(r)
    if not isinstance(ready, pd.DataFrame):
        ready = pd.DataFrame(ready, index=want.index, columns=want.columns)
    return _positions_to_trades(want.where(ready)), _first(ready)


def _first(ready: pd.DataFrame) -> pd.Series:
    """쌍마다 신호가 처음 준비된 달(끝까지 안 되는 쌍은 빠짐)."""
    out = {}
    for c in ready.columns:
        ok = ready[c].to_numpy(bool)
        if ok.any():
            out[c] = ready.index[int(np.argmax(ok))]
    return pd.Series(out, dtype=object)


def _positions_to_trades(want: pd.DataFrame) -> pd.DataFrame:
    """1/0/빈 값(그대로) → 보유가 바뀌는 달만 남긴 맞춤 표. 시작 보유는 U(0)."""
    pos = want.ffill().fillna(0.0)
    prev = pos.shift(1).fillna(0.0)
    return pos.where(pos != prev)


# ---------------------------------------------------------------- 패널 ML(C)

def panel(d: Data, S: dict) -> tuple[np.ndarray, np.ndarray, pd.PeriodIndex, list[str]]:
    """X: (달 × 나라, 특성 9), y: 다음 3개월 H−U 누적 수익 차이. 줄 순서 = 달 먼저, 나라 다음."""
    lvl = (1 + d.rH).cumprod()
    F = {"d1": S[1], "d3": S[3], "d6": S[6], "d12_1": S["12-1"], "d60": S[60], "dy_pct": S["vpct"], "dy_diff": S["rdy"],
         "vol_diff": d.rH.rolling(12, min_periods=12).std().sub(d.rU.rolling(12, min_periods=12).std(), axis=0),
         "dd_h": lvl / lvl.rolling(12, min_periods=12).max() - 1}
    X = np.stack([F[k].to_numpy(float).ravel() for k in FEATS], axis=1)
    y = (cum(d.rH, 3).shift(-3).sub(cum(d.rU, 3).shift(-3), axis=0)).to_numpy(float).ravel()
    return X, y, d.rH.index, list(d.rH.columns)


def _impute(Xtr: np.ndarray, Xte: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    med = np.nanmedian(np.where(np.isnan(Xtr).all(axis=0), 0.0, Xtr), axis=0) if len(Xtr) else np.zeros(Xtr.shape[1])
    med = np.where(np.isnan(med), 0.0, med)
    return np.where(np.isnan(Xtr), med, Xtr), np.where(np.isnan(Xte), med, Xte)


def train_cut(Y: int) -> pd.Period:
    """Y년 모델이 쓰는 마지막 표본 달: 라벨(다음 3개월) 끝 ≤ (Y−1)년 10월 → t ≤ (Y−1)년 7월."""
    return pd.Period(f"{Y - 1}-10", "M") - 3


def ml_predict(d: Data, S: dict, until: pd.Period | None = None) -> dict[str, pd.DataFrame]:
    """해마다 1월에 다시 학습: Y년 예측(Y년 달말 결정)에는 라벨 끝 ≤ (Y−1)년 10월인 표본만(→ t ≤ (Y−1)년 7월).
    표본은 12-1 모멘텀이 있는 달부터. 결측 채우기(중앙값)·표준화는 학습 창에서만. 릿지 alpha 10, 부스팅 5시드 평균."""
    from sklearn.ensemble import HistGradientBoostingRegressor
    from sklearn.linear_model import Ridge
    X, y, months, isos = panel(d, S)
    K = len(isos)
    t_row = np.repeat(np.arange(len(months)), K)
    ok_row = ~np.isnan(X[:, FEATS.index("d12_1")])
    out = {m: np.full(len(months) * K, np.nan) for m in ("ridge", "hgb")}
    by = {c["id"]: c for c in cells()}
    cr, cc = by["C1_RIDGE"], by["C2_HGB"]
    for Y in range(ML_FIRST.year, DISC_LAST.year + 1):
        if until is not None and Y > until.year:
            break
        cut = months.get_loc(train_cut(Y)) if train_cut(Y) in months else -1
        tr = ok_row & (t_row <= cut) & ~np.isnan(y)
        te = ok_row & (np.asarray(months.year)[t_row] == Y)
        if tr.sum() < 50 or te.sum() == 0:
            continue
        Xtr, Xte = _impute(X[tr], X[te])
        mu, sd = Xtr.mean(axis=0), Xtr.std(axis=0)
        sd = np.where(sd > 0, sd, 1.0)
        out["ridge"][te] = Ridge(alpha=cr["alpha"]).fit((Xtr - mu) / sd, y[tr]).predict((Xte - mu) / sd)
        ph = np.zeros(te.sum())
        for s in range(cc["seeds"]):
            m = HistGradientBoostingRegressor(max_depth=cc["depth"], learning_rate=cc["lr"], max_iter=cc["iters"], min_samples_leaf=cc["leaf"],
                                              early_stopping=False, random_state=SEED + s)
            ph += m.fit(Xtr, y[tr]).predict(Xte)
        out["hgb"][te] = ph / cc["seeds"]
    res = {m: pd.DataFrame(v.reshape(len(months), K), index=months, columns=isos) for m, v in out.items()}
    res["avg"] = (res["ridge"] + res["hgb"]) / 2
    for v in res.values():
        v.loc[v.index < ML_FIRST] = np.nan
    return res


# ---------------------------------------------------------------- 쌍 장부(달)

def cost_path(months: pd.PeriodIndex, old_mult: float = 1.0, flat: float | None = None) -> np.ndarray:
    if flat is not None:
        return np.full(len(months), float(flat))
    return np.where(months < COST_SWITCH, COST_OLD * old_mult, COST_NEW)


def book_pairs(rH: pd.DataFrame, rU: pd.Series, plan: pd.DataFrame, t0s: pd.Series, *, old_mult: float = 1.0, flat: float | None = None,
               fees: bool = True) -> tuple[pd.DataFrame, np.ndarray]:
    """쌍마다 자기 첫 결정 달(t0s) 말에 평가액 1(맞추기 전, U)로 연다 — 그 전은 빈 값. t 달 말 맞춤 비용은 t+1 달 수익에 들어간다.
    반환: 평가액(달 × iso, 첫 달 = 가장 이른 t0), 맞춘 횟수(iso)."""
    cols = [c for c in rH.columns if c in t0s.index]
    g0 = min(t0s[c] for c in cols)
    months = rH.loc[g0:].index
    R = rH.loc[g0:, cols].to_numpy(float)
    U = rU.reindex(months).to_numpy(float)
    Pn = plan.reindex(index=months, columns=cols).to_numpy(float)
    c = cost_path(months, old_mult, flat)
    first = np.array([months.get_loc(t0s[x]) for x in cols])
    M, K = R.shape
    vH, vU = np.zeros(K), np.ones(K)
    nav = np.full((M, K), np.nan)
    ntr = np.zeros(K)
    fh, fu = (1 - FEE_H / 12, 1 - FEE_U / 12) if fees else (1.0, 1.0)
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
            V2 = V - c[i] * tr
            vH = np.where(did, tg0 * V2, vH)
            vU = np.where(did, (1 - tg0) * V2, vU)
            ntr += did
        with np.errstate(invalid="ignore"):
            vH = np.where(alive, vH * (1 + R[i + 1]) * fh, vH)
            vU = np.where(alive, vU * (1 + U[i + 1]) * fu, vU)
        nav[i + 1, alive] = (vH + vU)[alive]
    return pd.DataFrame(nav, index=months, columns=cols), ntr


def held_weights(plan: pd.DataFrame, t0s: pd.Series, last: pd.Period = DISC_LAST) -> pd.DataFrame:
    """달마다 들고 있던 목표 H 비중(t 달 말 맞춤 → t+1 달), 쌍이 열리기 전은 빈 값. 흘러간 비중은 넣지 않는다 — 구조 점검은 수익을 안 본다."""
    cols = list(t0s.index)
    months = pd.period_range(min(t0s), last, freq="M")
    pos = plan.reindex(index=months, columns=cols).ffill().fillna(0.0)
    for c in cols:
        pos.loc[pos.index < t0s[c], c] = np.nan
    return pos.shift(1).iloc[1:]


def ts(ix: pd.PeriodIndex) -> pd.DatetimeIndex:
    return ix.to_timestamp(how="end").normalize()


def pooled(navs: pd.DataFrame, cols=None) -> pd.Series:
    """모은 장부: 그 달 열려 있던 쌍의 달 수익 단순 평균 → 평가액(첫 달 1)."""
    x = navs if cols is None else navs[[c for c in cols if c in navs.columns]]
    r = x.pct_change(fill_method=None).iloc[1:].mean(axis=1)
    out = pd.concat([pd.Series([1.0], index=x.index[:1]), (1 + r).cumprod()])
    return pd.Series(out.to_numpy(), index=ts(x.index))


def u_nav(rU: pd.Series, t0: pd.Period) -> pd.Series:
    r = rU.loc[t0:].copy()
    r.iloc[0] = 0.0
    v = (1 + r).cumprod()
    return pd.Series(v.to_numpy(), index=ts(v.index))


def pair_nav(navs: pd.DataFrame, iso: str) -> pd.Series:
    return pd.Series(navs[iso].to_numpy(), index=ts(navs.index))


def mix_plan(t0s: pd.Series, last: pd.Period = DISC_LAST) -> pd.DataFrame:
    """50:50 그냥 들고 있기: 쌍마다 자기 첫 달과 그 뒤 해마다 12월 말에 맞춘다."""
    months = pd.period_range(min(t0s), last, freq="M")
    p = pd.DataFrame(np.nan, index=months, columns=list(t0s.index))
    for c, t in t0s.items():
        p.loc[[m for m in months if m == t or (m.month == 12 and t < m < last)], c] = 0.5
    return p


# ---------------------------------------------------------------- 평가(구간·사슬)

def windows_pair(nav: pd.Series, ref: pd.Series, start_cost: pd.Series | None = None) -> tuple[pd.Series, pd.Series]:
    """같은 시작일의 1년 구간(칸, 기준). 늦게 연 장부(앞쪽 빈 값)는 두 쪽 모두 그 장부의 첫 날부터 같은 구간만 잰다(Codex #309 — 13차 실행 뒤 고침).
    start_cost: 시작일마다 칸 쪽 편도 비용(구간마다 새로 사는 투자자, 10차 방식). 없으면 0(11~14차 방식)."""
    first = nav.first_valid_index()
    if first is not None:
        nav = nav.loc[first:]
    ref = ref.reindex(nav.index)
    starts = W.month_starts(nav.index)
    wr, wb = W.window_returns(nav, starts, start_cost=start_cost), W.window_returns(ref, starts)
    both = wr.index.intersection(wb.index)
    return wr.loc[both], wb.loc[both]


def chain_vs(nav: pd.Series, ref: pd.Series, start_cost: pd.Series | None = None) -> float:
    wr, wb = windows_pair(nav, ref, start_cost)
    return W.chain_mean(wr) - W.chain_mean(wb)


def halves(nav: pd.Series, ref: pd.Series, split: pd.Timestamp) -> tuple[float, float]:
    """나눔 날(그 날 이전 마지막 점)을 두 쪽이 같이 쓴다. 한쪽이 1년 미만이면 빈 값(= 미달)."""
    ref = ref.reindex(nav.index)
    k = nav.index[nav.index <= split]
    if not len(k):
        return float("nan"), _cagr_diff(nav, ref)
    s = k[-1]
    return _cagr_diff(nav.loc[:s], ref.loc[:s]), _cagr_diff(nav.loc[s:], ref.loc[s:])


def _cagr_diff(a: pd.Series, b: pd.Series) -> float:
    a = a.dropna()
    if len(a) < 2 or (a.index[-1] - a.index[0]).days < 365:
        return float("nan")
    b = b.loc[a.index[0]:a.index[-1]].dropna()                             # 기준도 칸 장부가 있는 기간만
    if len(b) < 2:
        return float("nan")
    return W.continuous_cagr(a, a.index[0]) - W.continuous_cagr(b, b.index[0])


def monthly_ex(nav: pd.Series, ref: pd.Series) -> pd.Series:
    """달 초과수익(달 마지막 값끼리). 이름표 = 달."""
    a = nav.groupby(nav.index.to_period("M")).last()
    b = ref.reindex(nav.index).groupby(nav.index.to_period("M")).last()
    return (a.pct_change() - b.pct_change()).iloc[1:]


def score(nav: pd.Series, ref: pd.Series, split: pd.Timestamp, gd: bool = False, start_cost: pd.Series | None = None) -> dict:
    wr, wb = windows_pair(nav, ref, start_cost)
    j = pd.concat([wr, wb], axis=1, keys=["r", "b"]).dropna()
    blk = W.best_block(wr, wb)
    h1, h2 = halves(nav, ref, split)
    ex = monthly_ex(nav, ref)
    s = nav / nav.cummax() - 1
    out = {"win": W.win_rate(wr, wb), "ties": int((j["r"] == j["b"]).sum()), "chain": W.chain_mean(wr), "chain_ref": W.chain_mean(wb),
           "chain_diff": W.chain_mean(wr) - W.chain_mean(wb),
           "chain_diff_no_block": W.chain_mean(W.without_block(wr, blk)) - W.chain_mean(W.without_block(wb, blk)),
           "half1": h1, "half2": h2, "ex_sharpe_ann": float(ex.mean() / ex.std() * math.sqrt(12)) if len(ex) > 2 and ex.std() > 0 else float("nan"),
           "ex_t": float(ex.mean() / (ex.std() / math.sqrt(len(ex)))) if len(ex) > 2 and ex.std() > 0 else float("nan"),
           "cagr": W.continuous_cagr(nav, nav.index[0]), "cagr_ref": W.continuous_cagr(ref.reindex(nav.index), nav.index[0]),
           "mdd": float(s.min()), "start": str(nav.index[0].date()), "n_windows": int(len(wr)), "_ex_monthly": ex}
    if gd:
        out["chain_diff_no_gd"] = W.chain_mean(W.without_block(wr, GD_STARTS)) - W.chain_mean(W.without_block(wb, GD_STARTS))
    return out


def eval_pairs(d: Data, plan: pd.DataFrame, t0s: pd.Series, **kw) -> dict:
    navs, ntr = book_pairs(d.rH, d.rU, plan, t0s, **kw)
    years = np.maximum(navs.notna().sum().to_numpy() - 1, 1) / 12
    return {"navs": navs, "trades": ntr, "years": years, "pooled": pooled(navs), "u": u_nav(d.rU, navs.index[0])}


def score_cell_pairs(d: Data, plan: pd.DataFrame, t0s: pd.Series) -> tuple[dict, dict]:
    """모은 장부 성적 + 쌍별(1년 구간이 하나라도 있는 쌍만 센다)."""
    ev = eval_pairs(d, plan, t0s)
    r = score(ev["pooled"], ev["u"], HALF)
    pair = {}
    for iso in ev["navs"].columns:
        wr, wb = windows_pair(pair_nav(ev["navs"], iso), ev["u"])
        if len(wr):
            pair[iso] = {"win": W.win_rate(wr, wb), "chain_diff": W.chain_mean(wr) - W.chain_mean(wb), "start": str(t0s[iso]), "windows": int(len(wr))}
    r.update({"pairs_open": int(len(ev["navs"].columns)), "pairs_scored": len(pair),
              "pair_win_median": float(np.median([p["win"] for p in pair.values()])) if pair else float("nan"),
              "pair_chain_pos_share": float(np.mean([p["chain_diff"] > 0 for p in pair.values()])) if pair else float("nan"),
              "no_jpn_chain_diff": chain_vs(pooled(ev["navs"], [c for c in PAIRS if c != NO_JPN]), ev["u"]),
              "switches_per_pair_year": float(np.mean(ev["trades"] / ev["years"])), "_pairs": pair})
    return r, ev


# ---------------------------------------------------------------- D(미국 스타일 고정, 1927-07~1999-12)

def vw_section(long: pd.DataFrame, freq: str) -> str | None:
    secs = list(dict.fromkeys(long.loc[long["freq"] == freq, "section"]))
    norm = [s.lower().replace("-", " ").replace(" ", "") for s in secs]
    for s, n in zip(secs, norm):
        if ("valueweight" in n or "valueweighted" in n) and "return" in n and "equal" not in n:
            return s
    return secs[0] if secs else None


def d_frames(raw: dict, end: pd.Timestamp = DISC_END) -> dict:
    """D 다리·시장. 일: 날짜 × (LEG별), 달: 달 × (D1). 모두 end까지(발견은 1999-12-31 — 진단의 끝 민감도만 다른 끝을 넘긴다)."""
    from quant.ingest.french import wide
    last = end.to_period("M")
    f = wide(raw[KF_D], None, "D")
    f.columns = [str(c).strip() for c in f.columns]
    f = f.loc[:end]
    out = {"mkt_d": f["Mkt-RF"] + f["RF"], "rf_d": f["RF"]}
    fm = wide(raw[KF_M], None, "M")
    fm.columns = [str(c).strip() for c in fm.columns]
    mk = fm["Mkt-RF"] + fm["RF"]
    mk.index = _per(mk.index)
    out["mkt_m"] = mk.loc[:last]
    out["last"] = last
    for c in cells():
        if c["family"] != "D":
            continue
        long = raw[c["file"]]
        w = wide(long, vw_section(long, c["freq"]), c["freq"])
        w.columns = [str(x).strip() for x in w.columns]
        s = w[c["col"]]
        if c["freq"] == "M":
            s.index = _per(s.index)
            s = s.loc[:last]
        else:
            s = s.loc[:end].reindex(out["mkt_d"].index)
        out[c["id"]] = s
    _check_cut(out["mkt_d"], out["mkt_m"], *[out[c["id"]] for c in cells() if c["family"] == "D"], last=last)
    return out


def d_cost(days: pd.DatetimeIndex, mult: float = 1.0, flat: float | None = None) -> pd.Series:
    if flat is not None:
        return pd.Series(flat, index=days)
    return pd.Series(np.where(days < D_FIXED_END, D_COST_OLD * mult, D_COST_NEW), index=days)


def d_book(fr: dict, cid: str, *, mult: float = 1.0, flat: float | None = None, delay: int = 0) -> tuple[pd.Series, pd.Series]:
    """D칸 장부: 첫 결정(1927-06 말, delay달 늦출 수 있음)에 100% 사서 끝까지. 보수 연 0.50%, 비용은 사는 날 한 번. 기준 = 시장(비용·보수 0)."""
    if isinstance(fr[cid].index, pd.DatetimeIndex):
        days = fr["mkt_d"].loc[D_DEC - pd.Timedelta(days=40):].index
        dec_day = days[days <= D_DEC][-1]
        if delay:
            me = pd.Series(days, index=days).groupby(days.to_period("M")).max()
            dec_day = me.loc[dec_day.to_period("M") + delay]
        A = pd.DataFrame({"LEG": fr[cid].loc[days[0]:]})
        rf = fr["rf_d"].loc[days[0]:]
        start = A.index[A.index.searchsorted(dec_day) + 1]
        nav, _ = R11.book(A, rf, {dec_day: {"LEG": 1.0}}, start, d_cost(A.index, mult, flat), 0.0, extra_fee={"LEG": D_FEE})
        b = (1 + fr["mkt_d"].loc[start:]).cumprod()
        b.iloc[:] = b.to_numpy() / (1 + fr["mkt_d"].loc[start])
        return nav, b
    leg, mk = fr[cid], fr["mkt_m"]
    t0 = D_DEC.to_period("M") + delay
    months = pd.period_range(t0, fr.get("last", DISC_LAST), freq="M")
    c = (flat if flat is not None else (D_COST_OLD * mult if t0.to_timestamp() < D_FIXED_END else D_COST_NEW))
    g = (1 + leg.reindex(months).to_numpy(float)) * (1 - D_FEE / 12)
    g[0] = 1.0
    g[1] *= 1 - c
    nav = pd.Series(np.cumprod(g), index=ts(months))
    b = 1 + mk.reindex(months).to_numpy(float)
    b[0] = 1.0
    return nav, pd.Series(np.cumprod(b), index=ts(months))


def score_cell_d(fr: dict, cid: str) -> tuple[dict, pd.Series, pd.Series]:
    nav, ref = d_book(fr, cid)
    r = score(nav, ref, D_HALF, gd=True)
    r["switches_per_pair_year"] = 0.0
    return r, nav, ref


# ---------------------------------------------------------------- 구조·실행 가능 점검(수익 안 봄, 시도로 세지 않음)

def structure(plan: pd.DataFrame, t0s: pd.Series, last: pd.Period = DISC_LAST) -> dict:
    """1년 구간(매달 시작) 가운데 H 평균 비중 ≥ 0.2인 구간의 비율 s: 모은 장부(그 달 열린 쌍의 평균 비중)와 쌍별 중앙값(구간이 있는 쌍만)."""
    empty = {"pooled": 0.0, "median": 0.0, "pairs": {}, "need_win": None}
    if not len(t0s):
        return empty
    w = held_weights(plan, t0s, last)
    if len(w) < 12:
        return empty
    roll = w.rolling(12).mean().shift(-11)
    per_pair = {}
    for c in w.columns:
        rr = roll[c].dropna()
        if len(rr):
            per_pair[c] = float((rr >= STRUCT_W - 1e-12).mean())
    pr = w.mean(axis=1).rolling(12).mean().shift(-11).dropna()
    pool = float((pr >= STRUCT_W - 1e-12).mean()) if len(pr) else 0.0
    return {"pooled": pool, "median": float(np.median(list(per_pair.values()))) if per_pair else 0.0, "pairs": per_pair,
            "need_win": (WIN_BAR / pool) if pool > 0 else None}


def feasible(raw: dict) -> dict:
    """S2: D칸마다 국내 상장 환노출(이름에 (H) 없음) 대응 ETF가 2025-11-28과 2026-11-30 목록에 모두 있나(= 상장 1년 이상)."""
    now, ago = raw.get("names_now"), raw.get("names_ago")
    out = {}
    for cid, words in ETF_WORDS.items():
        if now is None or ago is None:
            out[cid] = {"ok": False, "why": "KRX 이름 목록 없음"}
            continue
        def hits(df):
            m = df["name"].fillna("").str.replace(" ", "").str.upper()
            sel = np.logical_or.reduce([m.str.contains(w.replace(" ", "").upper(), regex=False) for w in words]) & ~df["hedged"].astype(bool)
            return set(df.loc[sel, "code"])
        both = hits(now) & hits(ago)
        out[cid] = {"ok": bool(both), "n": len(both)}
    return out


# ---------------------------------------------------------------- JST 긴 역사 부호 점검(⑥, 연 1880~1969)

def jst_frames(jst: pd.DataFrame, last: int | None = JST_LAST) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(달러 총수익, 배당수익률): 해 × iso. 달러 수익 = (1 + eq_tr) × xrusd(전년) ÷ xrusd(그해) − 1 (xrusd = 달러당 자국 통화)."""
    j = jst.copy()
    j["year"] = pd.DatetimeIndex(j["date"]).year
    if last is not None:
        j = j[j["year"] <= last]
    w = j.pivot_table(index="year", columns=["series", "iso"], values="value", aggfunc="last").sort_index()
    tr, xr = w["eq_tr"], w["xrusd"].reindex(columns=w["eq_tr"].columns)
    if "USA" in xr.columns:
        xr["USA"] = 1.0
    usd = (1 + tr) * xr.shift(1) / xr - 1
    if "USA" in tr.columns:
        usd["USA"] = tr["USA"]
    return usd, w["eq_dp"]


def jst_clean(usd: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """⑥용: 달러 연 수익이 JST_ODD 밖인 해는 빈 해로(돌리기 전에 정한 규칙). 반환: (고친 표, 나라별 뺀 해)."""
    odd = (usd < JST_ODD[0]) | (usd > JST_ODD[1])
    return usd.mask(odd), {c: [int(y) for y in usd.index[odd[c]]] for c in usd.columns if odd[c].any()}


def jst_plan_annual(mom: pd.Series, vp: pd.Series, cid: str) -> pd.Series:
    """연 단위로 바꾼 같은 규칙(12-1 → 지난 한 해 상대 수익, 가치 백분위 최소 기록 10년). 값 = 그해 말 맞출 H 비중, 빈 값 = 그대로."""
    if cid == "A1_RM121":
        want = pd.Series(np.where(mom > BUF, 1.0, np.where(mom < -BUF, 0.0, np.nan)), index=mom.index)
    elif cid == "A3_RVAL":
        want = pd.Series(np.where(vp >= 0.7, 1.0, np.where(vp <= 0.3, 0.0, np.nan)), index=mom.index)
    elif cid == "A4_VM":
        md = np.where(mom > BUF, 1.0, np.where(mom < -BUF, 0.0, np.nan))
        vd = np.where(vp > 0.5, 1.0, np.where(vp < 0.5, 0.0, np.nan))
        want = pd.Series(np.where(md == vd, md, np.nan), index=mom.index)
    elif cid == "B1_TILT_M":
        t = pd.Series(np.where(mom >= BUF, 0.8, np.where(mom <= -BUF, 0.2, 0.5)), index=mom.index).where(mom.notna())
        return _apply_band(t.to_frame("x"), None)["x"]
    elif cid == "B2_TILT_VM":
        t = (0.5 + 0.15 * np.sign(mom) + 0.15 * np.sign(vp - 0.5)).where(mom.notna() & vp.notna())
        return _apply_band(t.to_frame("x"), 0.15)["x"]
    else:
        raise ValueError(cid)
    pos = want.ffill().fillna(0.0)
    return pos.where(pos != pos.shift(1).fillna(0.0))


def jst_pair_returns(rH: pd.Series, rU: pd.Series, plan: pd.Series, ready: pd.Series) -> pd.Series:
    """연 장부 한 쌍: U에서 시작, 준비된 해부터. 맞춤(편도 0.50%)은 다음 해 수익이 있을 때 한다(빈 해는 미룸). 보수 H 0.40%·U 0.10%.
    값 = 그해 장부 수익(빈 해는 빈 값)."""
    years = list(rH.index)
    vH, vU, active, pending = 0.0, 1.0, False, None
    out = pd.Series(np.nan, index=years)
    for i in range(len(years) - 1):
        active = active or bool(ready.iloc[i])
        if not active:
            continue
        tg = plan.iloc[i]
        if tg == tg:
            pending = float(tg)
        a, b = rH.iloc[i + 1], rU.iloc[i + 1]
        if a != a or b != b:
            continue
        V0 = vH + vU
        if pending is not None:
            tr = 2 * abs(pending * V0 - vH)
            V = V0 - JST_COST * tr
            vH, vU, pending = pending * V, (1 - pending) * V, None
        vH *= (1 + a) * (1 - FEE_H)
        vU *= (1 + b) * (1 - FEE_U)
        out.iloc[i + 1] = (vH + vU) / V0 - 1
    return out


def jst_check(jst: pd.DataFrame, isos: list[str], cid: str) -> dict:
    """⑥: 나라마다 연 장부 → 해마다 쌍 평균(있는 쌍만) vs 미국, 1880~1969 연복리 비교."""
    usd, dp = jst_frames(jst)
    usd, odd = jst_clean(usd)
    years = [y for y in usd.index if JST_FIRST - 1 <= y <= JST_LAST]
    usd, dp = usd.reindex(years), dp.reindex(years)
    rU = usd["USA"]
    need_val = cid in ("A3_RVAL", "A4_VM", "B2_TILT_VM")
    need_mom = cid != "A3_RVAL"
    rets = {}
    for iso in isos:
        if iso not in usd.columns or iso not in dp.columns:
            continue
        mom = usd[iso] - rU
        vp = expanding_pct(dp[iso] - dp["USA"], JST_MIN_YEARS)
        ready = (mom.notna() if need_mom else True) & (vp.notna() if need_val else True)
        ready = ready if isinstance(ready, pd.Series) else pd.Series(bool(ready), index=mom.index)
        rets[iso] = jst_pair_returns(usd[iso], rU, jst_plan_annual(mom, vp, cid), ready)
    R = pd.DataFrame(rets)
    if R.empty:
        return {"pass": False, "why": "나라 없음"}
    pool = R.mean(axis=1, skipna=True)
    ok = pool.notna() & rU.notna() & (pool.index >= JST_FIRST)
    if ok.sum() < 10:
        return {"pass": False, "years": int(ok.sum()), "why": "해가 모자람"}
    g = float(np.prod(1 + pool[ok]) ** (1 / ok.sum()) - 1)
    gu = float(np.prod(1 + rU[ok]) ** (1 / ok.sum()) - 1)
    return {"pass": bool(g > gu), "years": int(ok.sum()), "countries": len(R.columns), "cagr": g, "cagr_us": gu, "diff": g - gu,
            "odd_years": {k: v for k, v in odd.items() if k in isos or k == "USA"}}


# ---------------------------------------------------------------- 다중검정·관문

def dsr_monthly(ex: dict[str, pd.Series], n_trials: int) -> dict[str, float]:
    """칸마다 DSR(누적 시도 n_trials): 달 초과수익. 분산 = max(1/T, 칸들의 달 초과 샤프 분산)."""
    from quant.lab.metrics import deflated_sharpe
    srs = {k: float(v.mean() / v.std()) for k, v in ex.items() if len(v.dropna()) > 2 and v.std() > 0}
    T = max((len(v.dropna()) for v in ex.values()), default=1)
    var = max(float(np.var(list(srs.values()), ddof=1)) if len(srs) > 1 else 0.0, 1.0 / max(T, 1))
    return {k: deflated_sharpe(pd.Series(np.r_[1.0, np.cumprod(1 + v.dropna().to_numpy(float))]), n_trials, var) for k, v in ex.items()}


def econ_ok(r: dict, fam: str) -> bool:
    if fam == "D":
        return bool(r["win"] >= WIN_BAR and r["chain_diff"] > 0 and r["chain_diff_no_block"] > 0 and r["half1"] > 0 and r["half2"] > 0
                    and r["chain_diff_no_gd"] > 0)
    return bool(r["win"] >= WIN_BAR and r["chain_diff"] > 0 and r["chain_diff_no_block"] > 0 and r["half1"] > 0 and r["half2"] > 0
                and r["no_jpn_chain_diff"] > 0 and r["pair_win_median"] >= WIN_BAR and r["pair_chain_pos_share"] >= PAIR_SHARE_BAR - 1e-12)


def gate_cells(rows: dict, cs: list[dict], n_trials: int) -> dict:
    by = {c["name"]: c for c in cs}
    good = [n for n in rows if "error" not in rows[n]]
    ex = {n: rows[n]["_ex_monthly"] for n in good}
    dsr = dsr_monthly(ex, n_trials)
    rw = {}
    for fam in FAMILY:
        names = [n for n in good if by[n]["family"] == fam]
        if names:
            rw.update(MT.romano_wolf(pd.DataFrame({n: ex[n] for n in names}), reps=2000, block=12.0, seed=SEED, alpha=FWER).to_dict("index"))
    rw_all = MT.romano_wolf(pd.DataFrame(ex), reps=2000, block=12.0, seed=SEED, alpha=FWER) if good else None
    out = {}
    for n, r in rows.items():
        if "error" in r:
            out[n] = {"pass123": False, "pass": False, "why": r["error"]}
            continue
        g1 = bool(rw.get(n, {}).get("reject", False))
        g2 = bool((dsr.get(n) or 0) >= DSR_BAR)
        g3 = econ_ok(r, by[n]["family"])
        out[n] = {"rw": g1, "rw_p": rw.get(n, {}).get("p_adj"), "dsr": dsr.get(n), "dsr_ok": g2, "econ": g3, "pass123": g1 and g2 and g3,
                  "rw_all_p": float(rw_all.loc[n, "p_adj"]) if rw_all is not None and n in rw_all.index else None}
    return {"cells": out, "n_trials": n_trials, "rw_all": sorted(n for n in good if rw_all is not None and bool(rw_all.loc[n, "reject"])),
            "bars": {f"{y}년": {"우연 최고(연 샤프)": round(MT.expected_max_sr(n_trials, y), 2), "DSR 0.95 문턱": round(MT.dsr_bar(n_trials, y), 2)}
                     for y in (25, 73)}}


def breakeven(f) -> float | None:
    """f(c) = 편도 c일 때 사슬 차이. 0이 되는 c(0~5% 반으로 나눠 찾기). 5%에도 > 0이면 None(5% 넘음)."""
    lo, hi = 0.0, 0.05
    if f(hi) > 0:
        return None
    if f(lo) <= 0:
        return 0.0
    for _ in range(16):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if f(mid) > 0 else (lo, mid)
    return (lo + hi) / 2


def shift_plan(plan: pd.DataFrame) -> pd.DataFrame:
    """한 달 늦게 체결: t 달 말 결정을 t+1 달 말에."""
    return plan.shift(1)


def checks_pairs(d: Data, plan: pd.DataFrame, t0s: pd.Series, r: dict, ml: bool) -> dict:
    """④ 고르기 대 기울이기 + ⑤ 비용·체결(시도 0)."""
    ev = eval_pairs(d, plan, t0s)
    mix = eval_pairs(d, mix_plan(t0s), t0s)
    a, m, u = ev["pooled"].pct_change().iloc[1:], mix["pooled"].pct_change().iloc[1:], ev["u"].pct_change().iloc[1:]
    reg = ols_hac((a - u).to_numpy(), (m - u).to_numpy()[:, None], lags=12)
    vs_mix = chain_vs(ev["pooled"], mix["pooled"])
    sel = {"alpha": float(reg["coef"][0] * 12), "alpha_t": float(reg["t"][0]), "beta_mix": float(reg["coef"][1]), "vs_mix": vs_mix,
           "ok": bool(reg["coef"][0] * 12 >= ALPHA_BAR and vs_mix > 0)}
    be = breakeven(lambda c: chain_vs(eval_pairs(d, plan, t0s, flat=c)["pooled"], ev["u"]))
    late = chain_vs(eval_pairs(d, shift_plan(plan), t0s)["pooled"], ev["u"])
    old2 = chain_vs(eval_pairs(d, plan, t0s, old_mult=2.0)["pooled"], ev["u"])
    moved = (r["switches_per_pair_year"] >= ML_SWITCH_BAR) if ml else True
    rob = {"breakeven": be, "late_1m": late, "old_cost_x2": old2, "moved": bool(moved),
           "ok": bool((be is None or be >= BREAKEVEN_BAR) and late > 0 and old2 > 0 and moved)}
    return {"sel": sel, "rob": rob}


def checks_d(fr: dict, cid: str) -> dict:
    nav, ref = d_book(fr, cid)
    be = breakeven(lambda c: chain_vs(d_book(fr, cid, flat=c)[0], ref))
    late = chain_vs(d_book(fr, cid, delay=1)[0], ref)
    old2 = chain_vs(d_book(fr, cid, mult=2.0)[0], ref)
    return {"rob": {"breakeven": be, "late_1m": late, "old_cost_x2": old2, "moved": True,
                    "ok": bool((be is None or be >= BREAKEVEN_BAR) and late > 0 and old2 > 0)}}


def promote_list(gate: dict, rows: dict, cs: list[dict]) -> list[str]:
    """다 넘은 칸 가운데 DSR 높은 순으로 많아야 4칸(가족마다 2, D 1). C는 같은 관문을 넘은 A·B 최고 사슬 차이보다 클 때만."""
    by = {c["name"]: c for c in cs}
    ok = [n for n, g in gate["cells"].items() if g.get("pass")]
    ab = [rows[n]["chain_diff"] for n in ok if by[n]["family"] in ("A", "B")]
    bar_c = max(ab) if ab else 0.0
    ok = [n for n in ok if by[n]["family"] != "C" or rows[n]["chain_diff"] > bar_c]
    ok.sort(key=lambda n: -(gate["cells"][n]["dsr"] or 0))
    out, per_fam = [], {}
    for n in ok:
        f = by[n]["family"]
        cap = MAX_D if f == "D" else MAX_PER_FAMILY
        if len(out) < MAX_PROMOTE and per_fam.get(f, 0) < cap:
            out.append(n)
            per_fam[f] = per_fam.get(f, 0) + 1
    return out


# ---------------------------------------------------------------- 자료 관문(잠그기 전, 규칙 수익 없음)

def q1(raw: dict) -> dict:
    """나라마다 두 판(배당 포함·미포함)이 다 있는 첫 달부터 1999-12까지 빈 달 0, 첫 달 ≤ 1995-01, 배당수익률 0~15%.
    1975-01보다 늦게 시작하는 나라는 그 달부터 연다(설계 '신호에 필요한 기록이 쌓인 뒤부터 장부를 연다')."""
    months = pd.period_range(DISC_FIRST, DISC_LAST, freq="M")
    h = country_monthly(raw["ctry"]).reindex(index=months, columns=list(PAIRS))
    x = country_monthly(raw["ctry_x"]).reindex(index=months, columns=list(PAIRS))
    starts, gaps, late = {}, {}, []
    for c in PAIRS:
        f = country_start(h[c], x[c])
        if f is None or f > Q1_LATEST:
            late.append(c)
            continue
        if f > DISC_FIRST:
            starts[c] = str(f)
        g = int(h[c].loc[f:].isna().sum() + x[c].loc[f:].isna().sum())
        if g:
            gaps[c] = g
        h.loc[h.index < f, c] = np.nan
        x.loc[x.index < f, c] = np.nan
    dy = (h - x).rolling(12, min_periods=12).sum()
    lo, hi = float(np.nanmin(dy.to_numpy())), float(np.nanmax(dy.to_numpy()))
    bad_dy = [c for c in PAIRS if (dy[c].min() < 0) or (dy[c].max() > Q1_DY_MAX)]
    pair_years = round(sum((DISC_LAST.ordinal - pd.Period(starts.get(c, str(DISC_FIRST)), "M").ordinal + 1) / 12 for c in PAIRS if c not in late), 1)
    return {"pass": bool(not gaps and not late and not bad_dy), "늦게 시작(그 달부터 연다)": starts, "시작 뒤 빈 달": gaps, "1995 뒤 시작·없음": late,
            "배당수익률 범위": [lo, hi], "범위 밖 나라": bad_dy, "쌍 × 연(S3)": pair_years,
            "표": list(dict.fromkeys(raw["ctry"].loc[raw["ctry"]["freq"] == "M", "section"]))[:4]}


def q2(raw: dict) -> dict:
    """JST 달러 총수익 vs 켄 프렌치 연(1975~2019) 나라별 상관 ≥ 0.90. 미달 나라는 ⑥에서 뺀다(관문 자체는 막지 않음)."""
    if raw.get("jst") is None:
        return {"pass": False, "why": "JST 없음"}
    kf = country_monthly(raw["ctry"], end=None)
    ky = (1 + kf).groupby(kf.index.year).prod() - 1
    cnt = kf.notna().groupby(kf.index.year).sum()
    ky = ky.where(cnt == 12)
    usd, _ = jst_frames(raw["jst"], last=None)
    tr = raw["jst"][raw["jst"]["series"] == "eq_tr"]["value"]
    corr, keep = {}, []
    for iso in PAIRS:
        if iso not in usd.columns or iso not in ky.columns:
            continue
        j = pd.concat([usd[iso], ky[iso]], axis=1, keys=["j", "k"]).loc[1975:2019].dropna()
        if len(j) >= 20:
            corr[iso] = float(j["j"].corr(j["k"]))
            if corr[iso] >= Q2_BAR:
                keep.append(iso)
    _, odd = jst_clean(usd.loc[:JST_LAST])
    scale_ok = bool(tr.abs().median() < 1.0)                           # 소수(0.08)여야 한다 — %로 왔으면 미달
    return {"pass": bool(keep) and scale_ok, "상관": corr, "⑥에 쓰는 나라": keep, "뺀 나라": [k for k in corr if k not in keep],
            "eq_tr 중앙값": float(tr.median()), "1969까지 이상한 해(빈 해로)": {k: v for k, v in odd.items() if k in keep or k == "USA"}}


def data_gates(raw: dict, man: dict, leak: dict | None = None) -> dict:
    g = {}
    need = ["ctry", "ctry_x", KF_M, KF_D, "shiller"] + [c["file"] for c in cells() if c["family"] == "D"]
    miss = [k for k in need if raw.get(k) is None or not len(raw[k])]
    g["Q0 자료 있음"] = {"pass": not miss, "없음": miss}
    if miss:
        g["pass"] = False
        return g
    g["Q1 나라 자료"] = q1(raw)
    g["Q2 JST 맞춤"] = q2(raw)
    try:
        d = build(raw)
        fr = d_frames(raw)
        g["Q4 2000년 뒤 0줄"] = {"pass": True, "쌍 끝": str(d.rH.index.max()), "D 끝": str(fr["mkt_d"].index.max().date()),
                              "D 다리 시작": {c: str(fr[c].dropna().index.min()) for c in ("D1_HDIV", "D2_TECH", "D3_LGRW")}}
    except DiscoveryCut as e:
        g["Q4 2000년 뒤 0줄"] = {"pass": False, "why": str(e)}
        d = None
    if leak is None and d is not None and g["Q1 나라 자료"]["pass"]:
        leak = leak_test(d)
    g["Q5 누수 검사"] = leak or {"pass": False, "why": "못 잼"}
    fe = feasible(raw)
    g["Q6 실행 가능 목록"] = {"pass": raw.get("names_now") is not None and raw.get("names_ago") is not None, "D칸": fe,
                         "목록": {k: v for k, v in (man.get("names") or {}).items()}}
    g["Q3 EWY·KODEX 이음새"] = {"pass": True, "note": "확인(R13C) 때 잰다 — 발견에는 안 쓰는 자료"}
    g["pass"] = all(v["pass"] for v in g.values() if isinstance(v, dict))
    return g


# ---------------------------------------------------------------- 누수 검사(Q5, 시도 0)

def _perturb(d: Data, rng, after: pd.Period | None = None, unknown_at: pd.Period | None = None) -> Data:
    """after: 그 달 뒤 값을 열마다 다른 수(−3~3, 음수 포함)로 곱한다. unknown_at: 그 달 말에 아직 모르던 실러 D(분기 끝이 아니거나 4개월 안 된 달)를 흔든다."""
    e = d.copy()
    if after is not None:
        for f in (e.rH, e.rX):
            for c in f.columns:
                f.loc[f.index > after, c] *= rng.uniform(-3, 3)
        for s in (e.rU, e.P, e.D):
            s.loc[s.index > after] *= rng.uniform(-3, 3)
    if unknown_at is not None:
        idx = e.D.index
        known = (idx.month % 3 == 0) & (idx <= unknown_at - 4)
        e.D.loc[~known] *= rng.uniform(-3, 3)
    return e


def _shift_month(d: Data) -> Data:
    """자료를 한 달 당긴 판(t 자리에 t+1 값) — 검사의 힘."""
    e = d.copy()
    e.rH, e.rX, e.rU = e.rH.shift(-1), e.rX.shift(-1), e.rU.shift(-1)
    return e


def _snap(d: Data, cell: dict, T: pd.Period):
    if cell["family"] == "D":
        return {"hold": pd.DataFrame({"x": [1.0]})}
    S = signals(d)
    preds = ml_predict(d, S, until=T) if cell["rule"] == "ml" else None
    plan, _ = rule_plan(S, cell, preds)
    out = {"plan": plan.loc[:T]}
    if preds is not None:
        out["pred"] = preds[cell["model"]].loc[:T]
    return out


def _same(a: dict, b: dict) -> bool:
    if set(a) != set(b):
        return False
    for k in a:
        x, y = a[k], b[k]
        if not x.index.equals(y.index) or not np.allclose(x.to_numpy(float), y.to_numpy(float), rtol=1e-7, atol=1e-10, equal_nan=True):
            return False
    return True


def leak_test(d: Data, fast: int = 6, slow: int = 2, seed: int = 300, ids: tuple | None = None) -> dict:
    """14칸 모두: ① T 뒤를 흔들어도 ② T에 아직 모르던 실러 D를 흔들어도 T까지 결정(ML은 예측값 전부)이 같아야 한다.
    ③ 자료를 한 달 당기면 달라져야 한다(규칙 칸을 모아 힘 < 1). D칸은 자료와 상관없이 늘 100%라 힘에서 뺀다."""
    rng = np.random.default_rng(seed)
    S = signals(d)
    full = None
    out, pn, ps = {}, 0, 0
    for cell in cells():
        cid = cell["id"]
        if ids is not None and cid not in ids:
            continue
        if cell["family"] == "D":
            out[cid] = {"표본": 0, "t 뒤": 1.0, "모르던 값": 1.0, "빈 결정": 0, "note": "늘 100% — 자료를 안 씀"}
            continue
        if cell["rule"] == "ml" and full is None:
            full = ml_predict(d, S)
        _, t0s = rule_plan(S, cell, full if cell["rule"] == "ml" else None)
        cand = list(pd.period_range(min(t0s) + 36, DISC_LAST - 2, freq="M"))
        if cell["rule"] == "ml":
            Ts = [cand[int(q * (len(cand) - 1))] for q in np.linspace(0.2, 0.6, slow)]
        else:
            Ts = sorted(rng.choice(np.array(cand, dtype=object), size=min(fast, len(cand)), replace=False))
        same_a = same_b = shifted = empty = 0
        for T in Ts:
            b = _snap(d, cell, T)
            empty += int(sum(np.isfinite(x.to_numpy(float)).sum() for x in b.values()) == 0)      # ML은 예측값까지 센다
            same_a += _same(b, _snap(_perturb(d, rng, after=T), cell, T))
            same_b += _same(b, _snap(_perturb(d, rng, unknown_at=T), cell, T))
            hit = _same(b, _snap(_shift_month(d), cell, T))
            shifted += hit
            pn += 1
            ps += hit
        out[cid] = {"표본": len(Ts), "t 뒤": same_a / len(Ts), "모르던 값": same_b / len(Ts), "빈 결정": int(empty), "당긴 판 같음": shifted / len(Ts)}
    power = ps / pn if pn else None
    ok = bool(out) and all(v["t 뒤"] == 1.0 and v["모르던 값"] == 1.0 and v["빈 결정"] == 0 for v in out.values()) and power is not None and power < 1.0
    return {"pass": ok, "줄별": out, "힘(규칙 칸 모아서, 당긴 판이 같은 비율)": power}


# ---------------------------------------------------------------- 보고

def plain(v):
    return R11.plain(v)


def table(meta: dict, gates: dict, pre: dict | None = None, rows: dict | None = None, gate: dict | None = None, cs: list[dict] | None = None) -> str:
    md = []
    if meta.get("rerun"):
        md += [f"다시 잼({meta['rerun']['run_no']}번째): {meta['rerun']['reason']} · 누적 시도 {meta.get('n_trials')}", ""]
    md += [f"# 실험실 13차(설계 #{PLAN_ISSUE}) — 늘 주식, S&P와 다른 것 들기 · 발견(17쌍 1975~1999, 미국 스타일 1927~1999)", "",
           f"코드 {meta.get('code_version')} · 누적 시도 {meta.get('n_trials')} · 칸 {meta.get('cells')} · 칸 목록 해시 {meta.get('cells_hash')} · "
           f"쌍 비용 편도 1990 전 {COST_OLD:.2%}·뒤 {COST_NEW:.2%} · 보수 H {FEE_H:.2%}·U {FEE_U:.2%} · D 비용 1975-05 전 {D_COST_OLD:.2%}·뒤 {D_COST_NEW:.2%}, 보수 {D_FEE:.2%}", ""]
    md += ["## 자료 관문(잠그기 전, 규칙 수익 없음)", ""]
    for k, v in gates.items():
        if isinstance(v, dict):
            md.append(f"- {k} {'통과' if v.get('pass') else '미달'}: {json.dumps({x: y for x, y in plain(v).items() if x != 'pass'}, ensure_ascii=False, default=str)[:1500]}")
    if pre is not None:
        md += ["", f"## 수익 보기 전 점검(시도로 세지 않음) — S1 구조 s ≥ {STRUCT_BAR:.0%}(모은 장부·쌍 중앙값), S2 실행 가능(D), S3 검정력", "",
               "| 칸 | 첫 결정 | s(모은) | s(쌍 중앙값) | 넘어야 할 조건부 승률 0.55/s | S2 | 잰다 |", "|---|---|---|---|---|---|---|"]
        for n, p in pre.items():
            st = p["structure"]
            need = "—" if st.get("need_win") is None else f"{st['need_win']:.0%}"
            tp = sorted((p.get("t0_pairs") or {}).values())
            first = p.get("t0") or "—"
            if tp and tp[-1] != tp[0]:
                first = f"{tp[0]}~{tp[-1]}({len(tp)}쌍)"
            md.append(f"| {n} | {first} | {st['pooled']:.0%} | {st['median']:.0%} | {need} | {p.get('s2', '—')} | {'○' if p['measure'] else '× 뺌'} |")
        md += ["", f"S3 검정력(독립 연수 × 쌍): 쌍 가족 {gates.get('Q1 나라 자료', {}).get('쌍 × 연(S3)', '—')}(설계 17 × 25 = 425, 늦게 시작한 나라만큼 적음) · D 73년. "
               "이미 알려진 효과: " + "; ".join(f"{k} {v}" for k, v in KNOWN.items())]
    if rows is None:
        md += ["", "규칙 수익 계산 없음(관문만 또는 관문 미달 — 잠그지 않음)."]
        return "\n".join(md) + "\n"
    by = {c["name"]: c for c in cs}
    gc = gate["cells"]
    md += ["", "## 가족별 요약", "", "| 가족 | 잰 칸 | 오류 | RW | DSR≥0.5 | ③ 승패 | ①~③ | ④~⑥까지 | 사슬 차이 중앙값 | 최고 |", "|---|---|---|---|---|---|---|---|---|---|"]
    for fam, nm in FAMILY.items():
        ns = [n for n in rows if by[n]["family"] == fam]
        ok = [n for n in ns if "error" not in rows[n]]
        diffs = [rows[n]["chain_diff"] for n in ok]
        md.append(f"| {fam} {nm} | {len(ns)} | {len(ns) - len(ok)} | {sum(gc[n].get('rw', False) for n in ns)} | {sum(gc[n].get('dsr_ok', False) for n in ns)} | "
                  f"{sum(gc[n].get('econ', False) for n in ns)} | {sum(gc[n].get('pass123', False) for n in ns)} | {sum(gc[n].get('pass', False) for n in ns)} | "
                  f"{R11.pp(float(np.median(diffs)) if diffs else None)} | {R11.pp(max(diffs) if diffs else None)} |")
    md += ["", "## 칸별(DSR 높은 순) — A·B·C는 모은 장부 vs U, D는 다리 vs 미국 시장", "",
           "| 칸 | 이긴 비율(같음) | 사슬 차이 | 블록 뺀 | 앞 절반 | 뒤 절반 | 일본 뺀 / 대공황 뺀 | 쌍 승률 중앙값 | 사슬>U 쌍 | 초과 샤프 | t | DSR | RW p | 갈아타기/쌍·년 | 낙폭 |",
           "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    order = sorted([n for n in rows if "error" not in rows[n]], key=lambda n: -(gc[n].get("dsr") or 0))
    for n in order:
        r, g = rows[n], gc[n]
        rwp = "—" if g.get("rw_p") is None or g["rw_p"] != g["rw_p"] else format(g["rw_p"], ".2f")
        extra = R11.pp(r.get("chain_diff_no_gd")) if by[n]["family"] == "D" else R11.pp(r.get("no_jpn_chain_diff"))
        pw = "—" if by[n]["family"] == "D" else R11.pct(r["pair_win_median"], 0)
        ps = "—" if by[n]["family"] == "D" else R11.pct(r["pair_chain_pos_share"], 0)
        md.append(f"| {n} | {R11.pct(r['win'], 0)}({r['ties']}) | {R11.pp(r['chain_diff'])} | {R11.pp(r['chain_diff_no_block'])} | {R11.pp(r['half1'])} | "
                  f"{R11.pp(r['half2'])} | {extra} | {pw} | {ps} | {r['ex_sharpe_ann']:.2f} | {r['ex_t']:.1f} | {(float('nan') if g.get('dsr') is None else g['dsr']):.2f} | {rwp} | "
                  f"{r['switches_per_pair_year']:.2f} | {R11.pct(r['mdd'], 0)} |")
    err = [n for n in rows if "error" in rows[n]]
    if err:
        md += ["", "오류 칸: " + "; ".join(f"{n}: {rows[n]['error']}" for n in err)]
    md += ["", f"## 14칸 합친 Romano-Wolf(보고만): {len(gate['rw_all'])}칸 통과" + (" — " + ", ".join(gate["rw_all"]) if gate["rw_all"] else ""),
           f"누적 시도 {gate['n_trials']}의 문턱(보고만): {json.dumps(gate['bars'], ensure_ascii=False)}"]
    chk = {n: g for n, g in gc.items() if g.get("pass123")}
    if chk:
        md += ["", "## ①~③을 넘은 칸의 ④(고르기)·⑤(비용·체결)·⑥(JST 1880~1969)", "",
               "| 칸 | 남는 이득(연) | t | 50:50 대비 | 손익분기 | 한 달 늦게 | 옛 비용 2배 | 움직임 | ⑥ JST | 통과 |", "|---|---|---|---|---|---|---|---|---|---|"]
        for n, g in chk.items():
            s_, b_, j_ = g.get("sel", {}), g.get("rob", {}), g.get("jst")
            be = "—" if not b_ else ("5% 넘음" if b_.get("breakeven") is None else f"{b_['breakeven']:.2%}")
            jt = "해당 없음" if j_ is None else (f"{'○' if j_.get('pass') else '×'} {R11.pp(j_.get('diff'))}({j_.get('years')}해)")
            md.append(f"| {n} | {('—' if not s_ else format(s_['alpha'], '+.2%'))} | {('—' if not s_ else format(s_['alpha_t'], '.1f'))} | "
                      f"{R11.pp(s_.get('vs_mix')) if s_ else '—'} | {be} | {R11.pp(b_.get('late_1m'))} | {R11.pp(b_.get('old_cost_x2'))} | "
                      f"{'○' if b_.get('moved') else '×'} | {jt} | {'○' if g.get('pass') else '×'} |")
    md += ["", "## 확인으로 올리는 칸", ""] + ([f"- {n}" for n in gate.get("promote", [])] or ["- 없음 — 13차는 '후보 0'으로 닫고 확인은 돌리지 않는다"])
    return "\n".join(md) + "\n"


# ---------------------------------------------------------------- 실행

def lock_count(conn) -> int:
    if conn is None or not hasattr(conn, "cursor"):
        return 0
    from quant.kr.oneshot import LOCK
    with conn.cursor() as cur:
        cur.execute("select count(*) from experiments where strategy = %s", (KEY + LOCK,))
        return int(cur.fetchone()[0])


def prechecks(d: Data, raw: dict, cs: list[dict]) -> tuple[dict, dict, dict]:
    """칸마다 결정(수익 안 봄)·S1·S2. 반환: (pre 표, plans {이름: (plan, t0)}, ML 예측)."""
    S = signals(d)
    preds = ml_predict(d, S)
    fe = feasible(raw)
    pre, plans = {}, {}
    for c in cs:
        n = c["name"]
        if c["family"] == "D":
            st = {"pooled": 1.0, "median": 1.0, "pairs": {}, "need_win": WIN_BAR}
            ok2 = fe[c["id"]]["ok"]
            pre[n] = {"t0": str(D_DEC.date()), "structure": st, "s2": "○" if ok2 else "×", "measure": bool(ok2)}
            continue
        plan, t0s = rule_plan(S, c, preds)
        st = structure(plan, t0s)
        plans[n] = (plan, t0s)
        pre[n] = {"t0": str(min(t0s)) if len(t0s) else None, "t0_pairs": {k: str(v) for k, v in t0s.items()}, "structure": st, "s2": "—",
                  "measure": bool(len(t0s) and st["pooled"] >= STRUCT_BAR and st["median"] >= STRUCT_BAR)}
    return pre, plans, preds


def run(conn, store, *, ids: set[str], sha: str, out, log=print) -> int:
    """lab-kr에서 부른다. R13_GATES: 자료 관문만. R13: 관문 → 점검 → 칸 목록 → 잠금 → 1회 → 판정 → 기록. R13C: 확인(올린 칸이 있을 때만)."""
    from quant.kr import oneshot
    from quant.kr.run import fresh_conn
    if "R13_DIAG" in ids:
        from . import round13_diag
        return round13_diag.run(store, sha=sha, out=out, log=log)
    if "R13C" in ids:
        prom = (store.get_json("lab/r13/promote.json", {}) or {}) if store is not None else {}
        if not prom.get("promote"):
            print("13차 확인: 올린 칸 없음 → 돌리지 않는다")
            return 0
        raise SystemExit("13차 확인: 올린 칸이 있다 — 설계 #300 절차대로 확인 코드를 만든 뒤 돌린다")
    t0_ = time.time()
    raw, man = load_raw(store)
    cs = cells()
    meta = {"plan_issue": PLAN_ISSUE, "round": 13, "code_version": sha, "n_trials": PREV_TRIALS, "cells": len(cs), "cells_hash": cells_hash(cs)}
    reason = os.environ.get("R13_RERUN") or None
    if "R13" in ids and oneshot.taken(conn, KEY) and not reason:
        raise SystemExit(f"{KEY}: 이미 잠겨 있다 — 한 번만 잰다")
    g = data_gates(raw, man)
    log("자료 관문: " + ("통과" if g["pass"] else "미달") + " " + " ".join(f"{k.split()[0]}={'○' if v['pass'] else '×'}" for k, v in g.items() if isinstance(v, dict)))
    d = build(raw) if g.get("Q4 2000년 뒤 0줄", {}).get("pass") else None
    pre = plans = preds = None
    if d is not None and g["pass"]:
        pre, plans, preds = prechecks(d, raw, cs)
    if not g["pass"] or "R13" not in ids:
        md = table(meta, g, pre)
        (out / "r13.md").write_text(md)
        (out / "r13.json").write_text(json.dumps(plain({"meta": meta, "gates": g, "pre": pre}), ensure_ascii=False, indent=1, default=str))
        print(md)
        return 0 if (g["pass"] or "R13" not in ids) else 1
    d.vintage = {k: man["ff"].get(k, {}).get("sha256") for k in (BUNDLE, BUNDLE_X, KF_M, KF_D)} | {"shiller": man["longrun"].get("ie_data", {}).get("sha256"),
                                                                                                   "jst": man["longrun"].get("jst", {}).get("sha256")}
    excluded = [n for n, p in pre.items() if not p["measure"]]
    n_eff = ROUND_TRIALS - len(excluded)
    ex_hash = hashlib.sha256(",".join(excluded).encode()).hexdigest()[:8]
    if store is not None:
        store.put_json("lab/r13/cells.json", {"hash": meta["cells_hash"], "plan": PLAN_ISSUE, "cells": cs, "pre": plain(pre), "excluded": excluded})
    conn = fresh_conn(conn)
    before = lock_count(conn)
    oneshot.acquire(conn, KEY, plan=PLAN_ISSUE, period=PERIOD, sha=sha, data_version=f"cells:{meta['cells_hash']}|excl:{len(excluded)}:{ex_hash}", reason=reason)
    n_trials = PREV_TRIALS + n_eff * (before + 1)
    meta.update({"n_trials": n_trials, "excluded": len(excluded), "measured": n_eff})
    if reason:
        meta["rerun"] = {"reason": reason, "run_no": before + 1}
    fr = d_frames(raw)
    by = {c["name"]: c for c in cs}
    rows = {}
    for c in cs:
        n = c["name"]
        if n in excluded:
            continue
        try:
            if c["family"] == "D":
                rows[n] = score_cell_d(fr, c["id"])[0]
            else:
                plan, t0s = plans[n]
                rows[n] = score_cell_pairs(d, plan, t0s)[0]
        except Exception as e:  # noqa: BLE001 — 오류 난 칸도 센다
            rows[n] = {"error": f"{type(e).__name__}: {str(e)[:120]}"}
    log(f"칸 {len(rows)}개 잼 ({time.time() - t0_:.0f}초)")
    gate = gate_cells(rows, cs, n_trials)
    q2keep = g.get("Q2 JST 맞춤", {}).get("⑥에 쓰는 나라", [])
    for n, gc in gate["cells"].items():
        if not gc.get("pass123"):
            gc["pass"] = False
            continue
        try:
            fam = by[n]["family"]
            if fam == "D":
                gc.update(checks_d(fr, by[n]["id"]))
                gc["jst"] = None
                gc["pass"] = bool(gc["rob"]["ok"])
            else:
                plan, t0s = plans[n]
                gc.update(checks_pairs(d, plan, t0s, rows[n], ml=fam == "C"))
                gc["jst"] = jst_check(raw["jst"], q2keep, by[n]["id"]) if by[n]["id"] in JST_CELLS and raw.get("jst") is not None else None
                gc["pass"] = bool(gc["sel"]["ok"] and gc["rob"]["ok"] and (gc["jst"] is None or gc["jst"]["pass"]))
        except Exception as e:  # noqa: BLE001 — 못 재면 올리지 않는다
            gc["pass"], gc["why"] = False, f"{type(e).__name__}: {str(e)[:120]}"
    gate["promote"] = promote_list(gate, rows, cs)
    log(f"①~③ 통과 {sum(1 for v in gate['cells'].values() if v.get('pass123'))}칸 · ④~⑥까지 {sum(1 for v in gate['cells'].values() if v.get('pass'))}칸 · "
        f"올림 {len(gate['promote'])}칸")
    if store is not None:
        store.put_json("lab/r13/promote.json", {"plan": PLAN_ISSUE, "cells_hash": meta["cells_hash"], "promote": [{"name": n, "cell": by[n]} for n in gate["promote"]]})
    conn = fresh_conn(conn)
    if conn is not None:
        from quant.lab.registry import DbRegistry, Experiment
        reg = DbRegistry(conn)
        dv = "ff+longrun:" + ",".join(sorted({(man["ff"].get(k, {}) or {}).get("vintage") or "" for k in (BUNDLE, BUNDLE_X, KF_M, KF_D)}))
        for n, r in rows.items():
            m = {k: v for k, v in r.items() if not k.startswith("_")} | {"gate": plain(gate["cells"].get(n)), "n_trials": n_trials, "domain": "discovery",
                                                                        "family": by[n]["family"], "hash": by[n]["hash"], "pre": plain(pre[n])}
            reg.add(Experiment(f"R13_{n}", by[n]["id"], {"plan": PLAN_ISSUE, "round": 13, "cell": {k: v for k, v in by[n].items() if k != "name"}},
                               PERIOD, dv, sha, plain(m), False))
        conn.commit()
    meta["elapsed_s"] = round(time.time() - t0_)
    md = table(meta, g, pre, rows, gate, cs)
    (out / "r13.md").write_text(md)
    (out / "r13.json").write_text(json.dumps(plain({"meta": meta, "gates": g, "pre": pre, "gate": gate, "rows": rows}), ensure_ascii=False, indent=1, default=str))
    print(md)
    return 0
