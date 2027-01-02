"""새 기준 트랙 테스트 1차(Fable 설계 #626)의 그릇·특성 읽기. 점수·모델 코드가 같이 쓰는 도구 모음(시도 0, 주문 없음).

- 그릇 열 이름은 data.load 규칙 '<켄 프렌치 일 파일>/<계열>', SPX는 'SPX'. B6 = HITEC·ENRGY·MONEY·MANUF·BIGVAL(+ SPX).
- extra_load: 달 파일 BE/ME(x = ln(그릇 BE/ME ÷ 시장 BE/ME), t년 값은 t년 7월 1일부터)와 거시 달 표(금리는 전달 값·물가는 전전달 값).
  못 읽은 이름은 목록으로 돌려주고 표는 주지 않는다(부르는 쪽이 '자료 대기').
- 특성(결정 날 d까지 알 수 있던 값만): v = x의 자기 과거 z(관측 10개 이상) · m = (그릇 − SPX) 달 로그수익을 결정 달은 빼고 앞 mom_m개 달 합 ·
  r = 결정 날 ln 총수익 지수 − 최근 trend_m개 달말 평균(SPX와의 차이) · vol = 60거래일 일 수익 표준편차 ÷ SPX · rev = 21거래일 (그릇 − SPX) 수익.
  SPX의 v·m·r·rev는 0, vol은 1. 특성이 없는 그릇은 NaN.
- 학습 표본: 매달 말(또는 매주 마지막 거래일) × 그릇, 정답 = 체결일(다음 거래일) 종가부터 h달 뒤 체결일 종가까지 (그릇 − SPX) 수익.
  라벨이 학습 끝 날 뒤로 넘어가는 표본은 버린다. 표준화·위아래 1% 자르기는 학습 창 안에서만(Scaler).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from quant.forecast import round21 as R21
from quant.lab.track import rules as R

IND_D, IND_M = R21.IND_D, R21.IND_M
P6_D, P6_M = R21.P6_D, R21.P6_M
OP_D, OP_M = R21.OP_D, R21.OP_M
VAR_D = "Portfolios_Formed_on_VAR_Daily"
SPX = R.SPX
MIN_BM_YEARS = R21.MIN_BM_YEARS            # 10
MOM_M, TREND_M = 11, 10                    # ML·DL 기본 특성 길이
FEATS = ("v", "m", "r", "vol", "rev")
MACRO = ("term", "d6", "infl", "credit")
WEEKS = 52
MACRO_FILES = ("fred_TB3MS", "fred_BAA", "fred_AAA", R.SHILLER_NAME)


def col(file: str, series: str) -> str:
    return f"{file}/{series}"


IND12 = ["NoDur", "Durbl", "Manuf", "Enrgy", "Chems", "BusEq", "Telcm", "Utils", "Shops", "Hlth", "Money", "Other"]
BIGVAL_SERIES = "BIG HiBM"
BOWL13 = [col(IND_D, s) for s in IND12] + [col(P6_D, BIGVAL_SERIES)]          # 학습 표본 그릇(12산업 전체 + BIGVAL)
B6 = {"HITEC": col(IND_D, "BusEq"), "ENRGY": col(IND_D, "Enrgy"), "MONEY": col(IND_D, "Money"),
      "MANUF": col(IND_D, "Manuf"), "BIGVAL": col(P6_D, BIGVAL_SERIES)}          # 매매 후보(+ SPX)
B6_COLS = list(B6.values())
B6_ETF = {B6["HITEC"]: "QQQ", B6["ENRGY"]: "XLE", B6["MONEY"]: "XLF", B6["MANUF"]: "XLI", B6["BIGVAL"]: "SCHD"}
IND10 = {"NoDur": "XLP", "Manuf": "XLI", "Enrgy": "XLE", "Chems": "XLB", "BusEq": "XLK",
         "Telcm": "XLC", "Utils": "XLU", "Shops": "XLY", "Hlth": "XLV", "Money": "XLF"}
RULE4_ETF = {col(IND_D, s): t for s, t in IND10.items()}
QUAL_COL, LVOL_COL = col(OP_D, "Hi 30"), col(VAR_D, "Lo 20")
RULE2_ETF = {QUAL_COL: "QUAL", LVOL_COL: "USMV"}


def ff_names(cols) -> list[str]:
    """그릇 열들이 쓰는 켄 프렌치 일 파일 목록(시장 파일은 data.load가 늘 읽는다)."""
    return sorted({c.split("/")[0] for c in cols})


def etf_tickers(etf_map: dict) -> list[str]:
    return sorted(set(etf_map.values()) | {"SPY"})


# ---------------------------------------------------------------- 달 파일(BE/ME)·거시

def _long(store, name):
    try:
        from quant.ingest import french as F
        df = F.load(store, name)
        return df if df is not None and len(df) else None
    except Exception:  # noqa: BLE001 — 읽기 실패는 '모름'
        return None


def bm_x(store, cols) -> tuple[pd.DataFrame, list[str]]:
    """x = ln(그릇 BE/ME ÷ 시장 BE/ME). 인덱스 = 쓸 수 있는 날(t년 7월 1일부터 — 달 표만 있으면 그 달 말부터). → (표, 못 읽은 이름)."""
    bad: list[str] = []
    ind = _long(store, IND_M)
    p6 = _long(store, P6_M)
    longs = {IND_M: ind, P6_M: p6}
    mbm = pd.Series(dtype=float)
    if ind is None:
        bad.append(IND_M)
    else:
        mbm, _ = R21.market_bm(ind, end=R.LAST)
        if mbm.empty:
            bad.append(f"{IND_M}(시장 BE/ME)")
    tabs: dict[str, pd.DataFrame] = {}
    xs: dict[str, pd.Series] = {}
    for c in cols:
        f, s = c.split("/", 1)
        mf = {IND_D: IND_M, P6_D: P6_M}.get(f)
        if mf is None or longs.get(mf) is None or mbm.empty:
            if mf is not None and longs.get(mf) is None and mf not in bad:
                bad.append(mf)
            elif mf is None:
                bad.append(c)
            continue
        if mf not in tabs:
            tabs[mf] = R21.bm_table(longs[mf], end=R.LAST)[0]
        tab = tabs[mf]
        if tab.empty or s not in tab.columns:
            bad.append(c)
            continue
        t = tab[s].dropna()
        yrs = pd.DatetimeIndex(t.index).year
        m = pd.Series(mbm.reindex(yrs).to_numpy(float), index=t.index)
        with np.errstate(divide="ignore", invalid="ignore"):
            x = np.log(t / m).replace([np.inf, -np.inf], np.nan).dropna()
        if x.empty:
            bad.append(c)
        else:
            xs[c] = x
    if bad:
        return pd.DataFrame(), sorted(dict.fromkeys(bad))
    return pd.DataFrame(xs).sort_index(), []


FRED_LAG_DAYS = 45                                 # quant.ingest.longrun과 같은 규칙(관측 달 1일 + 45일에 알았다고 본다)


def _monthly_series(df: pd.DataFrame, series: str) -> pd.Series:
    d = df[df["series"] == series]
    s = pd.Series(pd.to_numeric(d["value"], errors="coerce").to_numpy(float), index=pd.PeriodIndex(pd.to_datetime(d["date"]), freq="M"))
    s = s[~s.index.duplicated(keep="last")].sort_index()
    return s.replace([np.inf, -np.inf], np.nan)


def _release_series(df: pd.DataFrame, series: str) -> pd.Series:
    """관측 달 → 공개일. release_date 열이 없거나 빈 줄은 관측 달 1일 + 45일."""
    d = df[df["series"] == series]
    idx = pd.PeriodIndex(pd.to_datetime(d["date"]), freq="M")
    if "release_date" in d.columns:
        rel = pd.Series(pd.to_datetime(d["release_date"]).to_numpy(), index=idx)
    else:
        rel = pd.Series(pd.NaT, index=idx, dtype="datetime64[ns]")
    return rel[~rel.index.duplicated(keep="last")].sort_index()


def macro_table(store) -> tuple[pd.DataFrame, list[str]]:
    """거시 4개(term·d6·infl·credit). 인덱스 = 값을 알게 되는 날(공개일): FRED 금리는 release_date(없으면 관측 달 1일 + 45일),
    Shiller 금리는 다음 달 1일, 물가는 전전달 1일. 결정 날 d의 값은 인덱스 ≤ d인 마지막 줄(Panel이 앞으로 채움)."""
    try:
        from quant.ingest import longrun as L
    except Exception:  # noqa: BLE001
        return pd.DataFrame(), list(MACRO_FILES)
    got, bad = {}, []
    for n in MACRO_FILES:
        try:
            df = L.load(store, n)
        except Exception:  # noqa: BLE001
            df = None
        if df is None or not len(df):
            bad.append(n)
        else:
            got[n] = df
    if bad:
        return pd.DataFrame(), bad
    tb3, baa, aaa = (_monthly_series(got[f"fred_{s}"], s) for s in ("TB3MS", "BAA", "AAA"))
    gs10, cpi = _monthly_series(got[R.SHILLER_NAME], "GS10"), _monthly_series(got[R.SHILLER_NAME], "CPI")
    parts = [tb3, baa, aaa, gs10, cpi]
    if any(not len(p) for p in parts):
        return pd.DataFrame(), ["거시 계열 비었음"]
    lo = min(p.index.min() for p in parts)
    hi = max(p.index.max() for p in parts)
    pr = pd.period_range(lo, hi, freq="M")
    tb3, baa, aaa, gs10, cpi = (p.reindex(pr) for p in parts)
    start = pr.start_time
    fred_av = {}
    for key, nm in (("tb3", "TB3MS"), ("baa", "BAA"), ("aaa", "AAA")):
        rel = _release_series(got[f"fred_{nm}"], nm).reindex(pr)
        fred_av[key] = pd.Series(rel.to_numpy(dtype="datetime64[ns]"), index=pr).fillna(pd.Series(start + pd.Timedelta(days=FRED_LAG_DAYS), index=pr))
    nxt = pd.Series((pr + 1).start_time, index=pr)      # Shiller 금리: 다음 달 1일부터
    nxt2 = pd.Series((pr + 2).start_time, index=pr)     # 물가: 전전달 값 → 2달 뒤 1일부터
    feats = {
        "term": (gs10 - tb3, pd.concat([nxt, fred_av["tb3"]], axis=1).max(axis=1)),
        "d6": (tb3 - tb3.shift(6), fred_av["tb3"]),
        "credit": (baa - aaa, pd.concat([fred_av["baa"], fred_av["aaa"]], axis=1).max(axis=1)),
        "infl": (cpi / cpi.shift(12) - 1.0, nxt2),
    }
    cols = {}
    for k, (val, av) in feats.items():
        s = pd.Series(val.to_numpy(float), index=pd.DatetimeIndex(av.to_numpy()))
        cols[k] = s[~s.index.duplicated(keep="last")].sort_index()
    ev = sorted(set().union(*(c.index for c in cols.values())))
    out = pd.DataFrame({k: c.reindex(ev, method="ffill") for k, c in cols.items()}, index=pd.DatetimeIndex(ev))
    out = out.replace([np.inf, -np.inf], np.nan)
    out = out[out.index <= R.LAST]
    return (out, []) if np.isfinite(out.to_numpy(float)).any() else (pd.DataFrame(), ["거시 값 없음"])


def make_extra_load(cols, macro: bool = False):
    """spec.extra_load용: ({'x': BE/ME 비율 표, ['macro': 거시 표]}, 못 읽은 이름)."""
    cols = list(cols)

    def extra_load(conn, store):
        tabs, bad = {}, []
        x, xb = bm_x(store, cols)
        if xb:
            bad += xb
        else:
            tabs["x"] = x
        if macro:
            m, mb = macro_table(store)
            if mb:
                bad += mb
            else:
                tabs["macro"] = m
        return (tabs if not bad else {}), bad
    return extra_load


# ---------------------------------------------------------------- 달·주 달력

def month_end_mask(days: pd.DatetimeIndex) -> np.ndarray:
    """달 마지막 거래일 표시. 자료 마지막 날은 다음 평일이 다른 달일 때만 달말로 친다(자르기 전후로 같게)."""
    if not len(days):
        return np.zeros(0, bool)
    ym = days.year * 12 + days.month
    m = np.r_[ym[1:] != ym[:-1], False]
    m[-1] = (days[-1] + pd.offsets.BDay(1)).month != days[-1].month
    return m


def week_end_mask(days: pd.DatetimeIndex) -> np.ndarray:
    if not len(days):
        return np.zeros(0, bool)
    wk = days.to_period("W-FRI")
    m = np.r_[wk[1:] != wk[:-1], False]
    m[-1] = (days[-1] + pd.offsets.BDay(1)).to_period("W-FRI") != wk[-1]
    return m


# ---------------------------------------------------------------- 특성 표

class Panel:
    """수익표(데이터 자신의 달력)에서 날짜 × 그릇 특성 표를 한 번에 만든다. 모든 값은 그 날까지의 자료만 쓴다."""

    def __init__(self, data: dict, cols, mom_m: int = MOM_M, trend_m: int = TREND_M):
        rets = data["rets"]
        self.cols = [c for c in dict.fromkeys(cols) if c != SPX]
        allc = self.cols + [SPX]
        self.days = days = pd.DatetimeIndex(rets.index)
        r = rets.reindex(columns=allc).astype(float)
        r = r.where(r > -1.0)
        logr = np.log1p(r)
        self.logr = logr
        per = days.to_period("M")
        ok = logr.notna().groupby(per).sum()
        tot = logr.groupby(per).size()
        msum = logr.groupby(per).sum(min_count=1).where(ok.eq(tot, axis=0))
        rel_m = msum[self.cols].sub(msum[SPX], axis=0)
        m = rel_m.shift(1).rolling(mom_m, min_periods=mom_m).sum()            # 결정 달은 빼고 앞 mom_m개 달
        m_d = pd.DataFrame(m.reindex(per).to_numpy(float), index=days, columns=self.cols)
        started = logr.notna().cummax()
        lv = logr.fillna(0.0).cumsum().where(started)
        self.lv = lv
        me = month_end_mask(days)
        mean_prev = lv[me].rolling(trend_m, min_periods=trend_m).mean().reindex(days, method="ffill")
        r_abs = lv - mean_prev
        r_d = r_abs[self.cols].sub(r_abs[SPX], axis=0)
        sd = r.rolling(60, min_periods=60).std()
        vol = sd[self.cols].div(sd[SPX].where(sd[SPX] > 0), axis=0)
        cum21 = np.expm1(logr.rolling(21, min_periods=21).sum())
        rev = cum21[self.cols].sub(cum21[SPX], axis=0)
        v = pd.DataFrame(np.nan, index=days, columns=self.cols)
        x = data.get("x")
        if isinstance(x, pd.DataFrame):
            for c in self.cols:
                if c in x.columns:
                    s = x[c].dropna()
                    mu = s.expanding(MIN_BM_YEARS).mean()
                    sdv = s.expanding(MIN_BM_YEARS).std(ddof=1)
                    z = ((s - mu) / sdv.where(sdv > 0)).dropna()
                    if len(z):
                        v[c] = z.reindex(days, method="ffill") if z.index.is_monotonic_increasing else np.nan
        f = {"v": v, "m": m_d, "r": r_d, "vol": vol, "rev": rev}
        for k, fill in (("v", 0.0), ("m", 0.0), ("r", 0.0), ("vol", 1.0), ("rev", 0.0)):
            f[k] = f[k].copy()
            f[k][SPX] = fill
        self.f = f
        mac = data.get("macro")
        self.macro = (mac.reindex(days, method="ffill").reindex(columns=list(MACRO))
                      if isinstance(mac, pd.DataFrame) and len(mac) and mac.index.is_monotonic_increasing else None)
        self._weekly = None

    # ---- 위치·값
    def pos(self, d) -> int:
        return int(self.days.searchsorted(pd.Timestamp(d), side="right") - 1)

    def at(self, d, macro: bool = False) -> pd.DataFrame:
        """결정 날 d의 그릇(+SPX) × 특성(macro=True면 거시 4개를 모든 줄에 붙임)."""
        i = self.pos(d)
        names = list(FEATS)
        out = pd.DataFrame({k: self.f[k].iloc[i] if i >= 0 else np.nan for k in names})
        if macro:
            row = self.macro.iloc[i] if self.macro is not None and i >= 0 else pd.Series(np.nan, index=list(MACRO))
            for k in MACRO:
                out[k] = float(row[k])
        return out

    def _wk(self):
        if self._weekly is None:
            wper = self.days.to_period("W-FRI")
            ok = self.logr.notna().groupby(wper).sum()
            tot = self.logr.groupby(wper).size()
            self._weekly = (wper, self.logr.groupby(wper).sum(min_count=1).where(ok.eq(tot, axis=0)))
        return self._weekly

    def weekly(self, d) -> np.ndarray | None:
        """결정 날 d까지 최근 52주 (그릇 − SPX)·SPX 주간 로그수익 → (52, 그릇 수, 2). d가 든 주는 d까지만. 모자라거나 빈 값이 있으면 None이 아니라 NaN을 채워 돌려준다."""
        wper, wsum = self._wk()
        i = self.pos(d)
        if i < 0:
            return None
        p = wper[i]
        wi = wsum.index.get_loc(p)
        if wi < WEEKS - 1:
            return None
        first = int(self.days.searchsorted(p.start_time))
        seg = self.logr.iloc[first:i + 1]
        cur = seg.sum(min_count=1)
        cur[seg.isna().any()] = np.nan
        block = np.vstack([wsum.iloc[wi - (WEEKS - 1):wi].to_numpy(float), cur.to_numpy(float)[None, :]])
        spx = block[:, -1]
        rel = block[:, :-1] - spx[:, None]
        return np.stack([rel, np.repeat(spx[:, None], rel.shape[1], axis=1)], axis=-1)


_CACHE: list = []


def panel_for(data: dict, cols, mom_m: int = MOM_M, trend_m: int = TREND_M) -> Panel:
    """같은 자료 객체(rets·x·macro가 같은 것)와 같은 조절값이면 만든 표를 다시 쓴다(점수 함수가 결정일마다 부르므로)."""
    key = (tuple(dict.fromkeys(cols)), mom_m, trend_m)
    for k, refs, p in _CACHE:
        if k == key and all(refs[n] is data.get(n) for n in ("rets", "x", "macro")):
            return p
    p = Panel(data, cols, mom_m, trend_m)
    _CACHE.append((key, {n: data.get(n) for n in ("rets", "x", "macro")}, p))
    del _CACHE[:-6]
    return p


def feature_start(data: dict, cols, macro: bool = False, weekly: bool = False, mom_m: int = MOM_M, trend_m: int = TREND_M,
                  feats=FEATS):
    """테스트가 쓰는 특성(feats, 기본 5개 모두)이 그릇 모두에 다 있는 첫 날(없으면 None). 학습 길이(all·y10·y5)를 이 날부터 센다.
    규칙 테스트는 쓰는 특성만 준다: RULE_1·3 ('v','m','r') · RULE_2·4 ('m','r')."""
    p = Panel(data, cols, mom_m, trend_m)
    ok = np.ones(len(p.days), bool)
    for k in feats:
        ok &= p.f[k][p.cols].notna().all(axis=1).to_numpy()
    if macro:
        ok &= (p.macro.notna().all(axis=1).to_numpy() if p.macro is not None else False)
    if weekly:
        wper, wsum = p._wk()
        full = wsum.notna().all(axis=1).astype(int).rolling(WEEKS).sum().eq(WEEKS)
        if not full.any():
            return None
        wk = wper[:]
        ok &= (wk >= full.index[full.to_numpy()][0])
    idx = np.flatnonzero(ok)
    return p.days[idx[0]] if len(idx) else None


def first_year_after(fs) -> int | None:
    """'특성이 다 있는 첫 해의 다음 해'(spec.first_year에 넣는 값)."""
    return None if fs is None else int(pd.Timestamp(fs).year) + 1


# ---------------------------------------------------------------- 통합 판(Fable 설계 #701): 원화 기준 특성·결정일 자격표
# 공개 산출물(요약)에는 건수·날짜만 — 종목 코드·이름은 메모리 안에서만 쓴다.

def krw_table(rets: pd.DataFrame, fx: pd.Series, kr_ret: pd.DataFrame | None = None, lag: int = 0) -> pd.DataFrame:
    """미국 달력(rets: 날짜×자산 달러 일 수익, SPX 포함)에 맞춘 원화 일 수익표.
    미국 자산 = (1+달러 수익)×(1+환율 변화)−1. 한국 자산(kr_ret: 자기 달력의 원화 일 수익, 상장 전 NaN)은 수준을 만들어 미국 달력으로 앞으로 채워
    옮긴다 — 날 d의 값은 d까지의 한국 종가만 쓰고, 미국 날에 한국이 쉬면 수익 0. 환율이 비었거나 0 이하면 ValueError(만들지 않음).
    lag=1이면 미국 자산의 환율 변화를 하루 늦춘다(날 d의 점수는 d−1 환율까지만 — 공식 환율은 다음 날 나오므로 통합 바구니 점수용). 첫 날은 환율 변화 0."""
    idx = pd.DatetimeIndex(rets.index)
    f = pd.Series(fx).reindex(idx).astype(float) if fx is not None and len(fx) else pd.Series(np.nan, index=idx)
    if not len(f) or f.isna().any() or not (f > 0).all():
        raise ValueError("원/달러 환율 없음")
    if lag:
        f = f.shift(int(lag)).fillna(f.iloc[0])
    fr = f.pct_change().fillna(0.0)
    us = (1.0 + rets.astype(float)).mul(1.0 + fr, axis=0) - 1.0
    if kr_ret is None or not kr_ret.shape[1]:
        return us
    kr_ret = kr_ret[kr_ret.index <= idx[-1]]
    lvl = (1.0 + kr_ret.fillna(0.0)).cumprod().where(kr_ret.notna())
    lvl = lvl.reindex(lvl.index.union(idx)).ffill().reindex(idx)
    kr = lvl.pct_change(fill_method=None)
    return pd.concat([us, kr.drop(columns=[c for c in kr.columns if c in us.columns])], axis=1)


def krw_mr(table: pd.DataFrame, cols, d, mom_m: int = MOM_M, trend_m: int = TREND_M) -> pd.DataFrame:
    """결정 날 d의 원화 기준 점수 재료: 날짜×자산 원화 수익표에서 m(앞 mom_m달, 결정 달 제외, 원화 수익 − 원화 SPX)와
    r(trend_m달 평균 대비 위치, 원화 − 원화 SPX). 표에 없거나 자료가 모자라면 NaN. SPX 열 이름은 table에 있어야 한다."""
    cols = [c for c in dict.fromkeys(cols) if c != SPX]
    have = [c for c in cols if c in table.columns]
    out = pd.DataFrame(np.nan, index=cols, columns=["m", "r"])
    if have:
        p = panel_for({"rets": table}, have, mom_m, trend_m)
        out.loc[have, ["m", "r"]] = p.at(d).loc[have, ["m", "r"]].to_numpy(float)
    return out


def _pos_le(days: pd.DatetimeIndex, d) -> int:
    return int(days.searchsorted(pd.Timestamp(d), side="right") - 1)


def etf_eligible(etf: dict, d) -> list[str]:
    """결정일 d의 한국 주식형 ETF 후보(d까지의 값만): 상장 1년 이상(처음 본 날 기준) · d에 거래 · 60거래일 거래대금 중앙값 5천만 원 이상 ·
    레버리지·인버스·환헤지·채권·원자재·해외지수 이름 제외 · 코스피200 지수(K 후보와 같음) 제외 ·
    같은 기초지수는 위 조건을 통과한 것 중 거래대금 중앙값 1위 하나(같으면 코드순). 기초지수가 비면 혼자 한 묶음."""
    from quant.forecast import round15 as R15
    from quant.lab.track import kr as KR
    K_KEYS = {R15.index_key(k) for k in KR.K_INDEX_NAMES}
    days = pd.DatetimeIndex(etf["dates"])
    i = _pos_le(days, d)
    if i < 0:
        return []
    day = days[i]
    med = etf["value"].iloc[max(i - KR.ETF_WIN + 1, 0):i + 1].median()
    first = etf["first"]
    cutoff = pd.Timestamp(day) - pd.DateOffset(years=KR.ETF_MIN_YEARS)
    ok = etf["tradable"].iloc[i] & (med >= KR.ETF_MIN_VALUE) & (first <= cutoff)
    names, idxn = etf["name"].iloc[i], etf["index_name"].iloc[i]
    groups: dict[str, list] = {}
    for c in ok.index[ok.to_numpy(bool)]:
        n, ix = names.get(c), idxn.get(c)
        key = R15.index_key(ix)                                  # TR·PR·총수익·'지수' 꼬리만 다른 같은 지수는 한 묶음
        if KR.excluded_etf(n, ix) or key in K_KEYS:
            continue
        key = key or f"#{c}"
        groups.setdefault(key, []).append(c)
    return sorted(min(g, key=lambda c: (-float(med[c]), str(c))) for g in groups.values())


def stock_candidates(stock: dict, d, n: int = 200) -> list[str]:
    """결정일 d의 한국 주식 후보: d까지 마지막 한국 거래일의 종가 시가총액 상위 n(보통주, 그날 종가 줄이 있는 상장폐지 예정 종목 포함, 거래정지 제외).
    같은 시총이면 코드순. 시총 없음·0 이하는 뺀다."""
    from quant.lab.track import kr as KR
    p = stock["panel"]
    i = _pos_le(p.dates, d)
    if i < 0:
        return []
    nm = stock["name"].iloc[i]
    common = pd.Series([KR.is_common_name(c, nm.get(c)) for c in p.codes], index=p.codes)
    ok = p.traded.iloc[i] & p.listed.iloc[i] & common
    mc = p.mcap.iloc[i].where(ok)
    mc = mc[mc > 0].dropna()
    order = sorted(mc.index, key=lambda c: (-float(mc[c]), str(c)))
    return order[:n]


def elig_table(etf: dict, stock: dict, days, n: int = 200) -> dict:
    """결정일 → {'etf': [...], 'stock': [...]} 자격표. 후보가 생긴 날부터(그 전 날은 빈 목록)."""
    return {pd.Timestamp(d): {"etf": etf_eligible(etf, d) if etf else [], "stock": stock_candidates(stock, d, n) if stock else []}
            for d in days}


def elig_summary(table: dict) -> list[dict]:
    """공개해도 되는 요약: 결정일별 후보 수만(코드·이름 없음)."""
    return [{"date": str(pd.Timestamp(d).date()), "etf": len(v["etf"]), "stock": len(v["stock"])} for d, v in sorted(table.items())]


# ---------------------------------------------------------------- 학습 표본

class Scaler:
    """학습 창 안에서만 맞춘다: 위아래 1% 자르기 → 평균·표준편차. 마지막 축이 특성."""

    def __init__(self, a: np.ndarray, q: float = 0.01):
        a2 = np.asarray(a, float).reshape(-1, a.shape[-1])
        a2 = a2[np.isfinite(a2).all(axis=1)]
        if not len(a2):
            raise ValueError("학습 표본 없음")
        self.lo, self.hi = np.quantile(a2, q, axis=0), np.quantile(a2, 1 - q, axis=0)
        c = np.clip(a2, self.lo, self.hi)
        self.mu, sd = c.mean(axis=0), c.std(axis=0)
        self.sd = np.where(sd > 0, sd, 1.0)

    def transform(self, a: np.ndarray) -> np.ndarray:
        return (np.clip(np.asarray(a, float), self.lo, self.hi) - self.mu) / self.sd


class Samples:
    def __init__(self, X, W, y, dates, cols, names):
        self.X, self.W, self.y, self.dates, self.cols, self.names = X, W, y, dates, cols, names

    def __len__(self):
        return len(self.y)


def _fill_pos(days, i, n_days):
    j = i + 1                                    # 체결일 = 결정 다음 거래일
    return j if j < n_days else None


def train_samples(train_data: dict, ctx: dict, *, cols=BOWL13, weekly_samples: bool = False, macro: bool = False,
                  seq: bool = False, mom_m: int = MOM_M, trend_m: int = TREND_M) -> Samples:
    """학습 창 [tr_s, tr_e] 안의 표본. train_data는 학습 끝 날에서 이미 잘린 사전(fit 계약). 정답 라벨이 자료 끝(= 학습 끝)을 넘는 표본은 버린다.
    seq=True면 52주 × 2줄 입력(W)도 붙인다(52주가 다 있어야 표본)."""
    p = panel_for(train_data, cols, mom_m, trend_m)
    days, h = p.days, int(ctx["h"])
    names = list(FEATS) + (list(MACRO) if macro else [])
    if not len(days):
        return Samples(np.zeros((0, len(names))), None, np.zeros(0), [], [], names)
    mask = week_end_mask(days) if weekly_samples else month_end_mask(days)
    lo = pd.Timestamp(ctx["tr_s"])
    fs = ctx.get("feature_start")
    if fs is not None:
        lo = max(lo, pd.Timestamp(fs))
    hi = pd.Timestamp(ctx["tr_e"])
    sel = np.flatnonzero(mask & (days >= lo) & (days <= hi))
    mpos = np.flatnonzero(month_end_mask(days))
    n = len(days)
    Xs, Ws, ys, ds, cs = [], [], [], [], []
    lv = p.lv
    nn = p.logr.isna().cumsum()
    nn = {c: nn[c].to_numpy() for c in nn.columns}                           # 열별 빈 수익 누적 개수(구간 완전성 검사)
    for i in sel:
        if weekly_samples:
            j = int(days.searchsorted(days[i] + pd.DateOffset(months=h), side="right") - 1)
        else:
            k = int(np.searchsorted(mpos, i))
            if k + h >= len(mpos):
                continue
            j = int(mpos[k + h])
        fi, fe = _fill_pos(days, i, n), _fill_pos(days, j, n)
        if fi is None or fe is None or j <= i or days[fe] > hi:
            continue
        feat = p.at(days[i], macro=macro)
        win = p.weekly(days[i]) if seq else None
        if seq and win is None:
            continue
        if nn[SPX][fe] - nn[SPX][fi] > 0:                                    # 보유 구간 안에 SPX 수익이 빈 날이 있으면 정답을 모름
            continue
        spx_ret = float(np.expm1(lv[SPX].iloc[fe] - lv[SPX].iloc[fi]))
        for ci, c in enumerate(p.cols):
            row = feat.loc[c, names].to_numpy(float)
            lab = float(np.expm1(lv[c].iloc[fe] - lv[c].iloc[fi])) - spx_ret
            if not (np.isfinite(row).all() and np.isfinite(lab)):
                continue
            if nn[c][fe] - nn[c][fi] > 0:                                    # 그릇도 마찬가지(빈 날을 0으로 치지 않음)
                continue
            if seq and not np.isfinite(win[:, ci, :]).all():
                continue
            Xs.append(row)
            ys.append(lab)
            ds.append(days[i])
            cs.append(c)
            if seq:
                Ws.append(win[:, ci, :])
    X = np.array(Xs, float).reshape(-1, len(names))
    W = np.array(Ws, float).reshape(-1, WEEKS, 2) if seq else None
    return Samples(X, W, np.array(ys, float), ds, cs, names)


def score_inputs(data: dict, d, cols, *, macro: bool = False, seq: bool = False, mom_m: int = MOM_M, trend_m: int = TREND_M):
    """결정 날 d의 점수 입력: ({그릇: 특성 벡터(순서 = Samples.names)}, {그릇: 52×2 배열}|None). 특성이 없는 그릇은 빠진다."""
    p = panel_for(data, cols, mom_m, trend_m)
    names = list(FEATS) + (list(MACRO) if macro else [])
    feat = p.at(d, macro=macro)
    win = p.weekly(d) if seq else None
    xs, ws = {}, {}
    for ci, c in enumerate(p.cols):
        row = feat.loc[c, names].to_numpy(float)
        if not np.isfinite(row).all():
            continue
        if seq:
            if win is None or not np.isfinite(win[:, ci, :]).all():
                continue
            ws[c] = win[:, ci, :]
        xs[c] = row
    return xs, (ws if seq else None)
