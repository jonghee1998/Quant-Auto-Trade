"""한국 코스피200(K) 읽기(Fable 설계 #626, RULE_4 한국 확인용). spec.kr_load = kr_load.

- 2010-01~: R2 kr/etf·kr/idx의 KODEX 200 NAV + 분배금 다시 넣기(10차 방식 `round10.kodex_k`).
- 2001-06~2009: 미국 상장 EWY 수정 종가 × 원/달러(DB). 2010~ 겹치는 달 수익 상관 ≥ 0.95일 때만 이음, 미달이면 못 읽음.
- 배당률(일): 2010~ 분배락 날의 (기준 지수 수익 − NAV 수익), 2010 전 EWY 수정계수 변화로 어림. 못 만들면 못 읽음.
- 2025-06-30 뒤 줄은 읽자마자 버린다. 못 읽으면 (빈 표, 빈 표, [이름 목록]) — 이름에 종목 코드·키를 쓰지 않는다.
- DB·R2는 주입받는다(conn·store). 테스트는 가짜로 돌린다.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from quant.lab.track import data as TD
from quant.lab.track import rules as R

K_COL = "K"
EWY = "EWY"
EWY_START = pd.Timestamp("2001-06-01")
K_START = pd.Timestamp("2010-01-01")
MIN_CORR = 0.95
MIN_OVERLAP_MONTHS = 24
_EWY_SQL = """select p.date, p.close, p.adj_factor from prices_daily p join instruments i on i.id = p.instrument_id
              where i.market = 'US' and i.code = %s and p.date <= %s order by p.date"""


def _empty(why: list[str]):
    return pd.DataFrame(), pd.DataFrame(), why


def _k_levels(store):
    """→ (K 총수익 수준, 분배락 날 배당률 시리즈) 또는 (None, None, 이유)."""
    from quant.forecast import round10 as R10
    from quant.kr import krx_index as KI
    idx, etf = KI.load(store, "idx"), KI.load(store, "etf")
    k, _info = R10.kodex_k(idx, etf)
    if k is None or len(k) < 250:
        return None, None, "한국 K 자료 없음"
    k_tr, k_px, _ = R10.k_series(idx)
    ref = k_tr if k_tr is not None else R10.proxy_k(k_px)
    gap = -0.003 if k_tr is not None else -0.001
    kx = etf[etf["code"] == "069500"]
    nav = kx.assign(date=pd.to_datetime(kx["date"])).groupby("date")["nav"].last().astype(float).sort_index()
    j = pd.concat([nav, ref], axis=1, keys=["n", "r"]).dropna()
    rn, rr = j["n"].pct_change(), j["r"].pct_change()
    dist = (rn - rr) < gap
    div = (rr - rn).where(dist, 0.0).fillna(0.0).clip(lower=0.0)
    return k[k.index <= R.LAST], div[div.index <= R.LAST], None


def _ewy(conn):
    """EWY 수정 종가 × 원/달러 수준, 일 배당률 어림. → (수준, 배당률, 이유)."""
    rows = TD._rows(conn, _EWY_SQL, (EWY, R.LAST.date()))
    if not rows:
        return None, None, "한국 이음 자료 없음"
    df = pd.DataFrame(rows, columns=["date", "close", "adj_factor"])
    df["date"] = pd.to_datetime(df["date"])
    df = df[(df["date"] <= R.LAST) & (df["date"] >= EWY_START)]
    df = df.drop_duplicates("date", keep="last").set_index("date").sort_index()
    close = pd.to_numeric(df["close"], errors="coerce").astype(float)
    adjf = pd.to_numeric(df["adj_factor"], errors="coerce").astype(float)
    adj = close * adjf
    ok = np.isfinite(adj) & (adj > 0) & np.isfinite(close) & (close > 0)
    if ok.sum() < 250 or ok.mean() < 0.99:
        return None, None, "한국 이음 자료 부족"
    adj, close = adj[ok], close[ok]
    f = TD._rows(conn, TD._FX_SQL, (R.FX_SERIES, R.LAST.date()))
    if not f:
        return None, None, "한국 이음 환율 없음"
    fx = pd.DataFrame(f, columns=["date", "value"]).dropna()
    obs = pd.Series(fx["value"].astype(float).to_numpy(), index=pd.DatetimeIndex(pd.to_datetime(fx["date"])))
    obs = obs[~obs.index.duplicated(keep="last")].sort_index()
    fxd = TD._fx_on_calendar(obs, adj.index)
    if fxd.isna().any():
        return None, None, "한국 이음 환율 빈 날"
    lvl = adj * fxd
    pr_ret = (close * fxd).pct_change()
    tot_ret = lvl.pct_change()
    div = (((1 + tot_ret) / (1 + pr_ret)) - 1.0).where(lambda s: s > 1e-6, 0.0).fillna(0.0).clip(lower=0.0)
    if not np.isfinite(div.to_numpy()).all():
        return None, None, "한국 이음 배당 못 만듦"
    return lvl, div, None


def _month_corr(a: pd.Series, b: pd.Series) -> tuple[float, int]:
    ma = a.groupby(a.index.to_period("M")).last().pct_change()
    mb = b.groupby(b.index.to_period("M")).last().pct_change()
    j = pd.concat([ma, mb], axis=1, keys=["a", "b"]).dropna()
    j = j[j.index >= K_START.to_period("M") + 1]
    if len(j) < 2:
        return float("nan"), len(j)
    return float(j["a"].corr(j["b"])), len(j)


def kr_load(conn, store):
    """→ (일 수익표 {K}, 같은 열 일 배당률표, 못 읽은 이름 목록)."""
    try:
        k, kdiv, why = _k_levels(store)
    except Exception as e:  # noqa: BLE001
        return _empty([f"한국 K 읽기 실패({type(e).__name__})"])
    if why:
        return _empty([why])
    try:
        ew, ediv, why = _ewy(conn)
    except Exception as e:  # noqa: BLE001
        return _empty([f"한국 이음 읽기 실패({type(e).__name__})"])
    if why:
        return _empty([why])
    corr, n = _month_corr(ew, k)
    if n < MIN_OVERLAP_MONTHS or not np.isfinite(corr) or corr < MIN_CORR:
        return _empty(["한국 이음새 상관 미달"])
    kr_ret = k.pct_change().dropna()
    k_ret = kr_ret[kr_ret.index >= K_START]
    if not len(k_ret):
        return _empty(["한국 K 2010 뒤 자료 없음"])
    first = k_ret.index[0]
    e_ret = ew.pct_change().dropna()
    e_ret = e_ret[e_ret.index < first]               # K가 시작하기 전 날만 EWY로(겹치는 날은 K)
    if not len(e_ret):
        return _empty(["한국 이음 앞 구간 없음"])
    rets = pd.concat([e_ret, k_ret]).sort_index()
    rets = rets[~rets.index.duplicated(keep="last")]
    rets = rets[(rets.index <= R.LAST) & np.isfinite(rets)]
    d_pre = ediv.reindex(e_ret.index).fillna(0.0)
    d_post = kdiv.reindex(k_ret.index).fillna(0.0)
    div = pd.concat([d_pre, d_post]).sort_index()
    div = div[~div.index.duplicated(keep="last")].reindex(rets.index).fillna(0.0)
    return pd.DataFrame({K_COL: rets}), pd.DataFrame({K_COL: div}), []
