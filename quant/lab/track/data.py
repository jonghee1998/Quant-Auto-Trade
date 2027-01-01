"""새 기준 자료 읽기(규칙 8 (17)): 켄 프렌치 일 수익·실러 배당수익률·원/달러·미국 ETF 수정 종가 → 날짜×자산 표.

- fail-closed: 어떤 읽기든 None·예외·(DB에) 줄 없음·봉인 뒤만 있어 빈 표면, 그 이름을 meta['missing']에 적고 그 열은 표에 넣지 않는다.
  줄은 있어도 최종(SPX 달력 정렬 뒤) 열에 유한한 수익이 하나도 없으면 그 이름도 missing이다(수정 종가 모두 null·0 이하·inf,
  줄 하나뿐, 날짜가 모두 달력 밖). 시장 파일은 달력에 SPX 모름이 하루라도 있으면 missing(장부가 거부하는 자료).
  NaN을 0 수익으로 채우거나 열을 조용히 지우지 않는다. 부르는 쪽은 meta['missing']이 비어 있지 않으면 '자료 대기'로 처리한다.
- ETF 가격은 DB prices_daily를 먼저 읽고, 없거나 쓸 수 있는 수익이 없으면 R2 us/etf_shares/px/<티커>.parquet(adj_close)를 읽는다(같은 fail-closed).
- 2025-07-01 뒤 줄은 읽자마자 버린다(rules.LAST, round21.load_raw와 같은 방식).
- 인터넷·DB 없는 테스트를 위해 store(get_frame·get_json)·conn(cursor)을 주입받는다.
- 열 이름: 시장 파일(rules.MKT_FILE)은 'SPX'(= Mkt-RF + RF, 총수익), 그 밖의 켄 프렌치 파일은 '<파일>/<계열>', ETF는 티커.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from quant.ingest.universe import LEDGER_ONLY
from quant.lab.track import rules as R

_PX_SQL = """select i.code, p.date, p.close * p.adj_factor from prices_daily p join instruments i on i.id = p.instrument_id
             where i.market = 'US' and i.code = any(%s) and p.date <= %s"""
_FX_SQL = """select distinct on (ref_date) ref_date, value from macro_series where series = %s and ref_date <= %s
             order by ref_date, release_date desc"""


def _cut(df: pd.DataFrame) -> pd.DataFrame:
    return df[pd.to_datetime(df["date"]) <= R.LAST]


def _finite(s: pd.Series) -> pd.Series:
    """숫자로 바꾸고 ±inf는 NaN(모름)으로 — 0으로 채우지 않는다."""
    return pd.to_numeric(s, errors="coerce").astype(float).replace([np.inf, -np.inf], np.nan)


def _usable(s: pd.Series) -> bool:
    """최종(달력 정렬 뒤) 열에 유한한 수익이 하나라도 있으면 True. 없으면 그 열은 '모름'(missing)."""
    return bool(np.isfinite(s.to_numpy(dtype=float)).any())


def _etf_returns(g: pd.DataFrame) -> pd.Series:
    """티커 하나의 수정 종가 줄 → 일 수익. 숫자 아님·null·비유한·0 이하 가격은 빼고, 날짜 정렬·중복 제거 뒤 계산.
    계산 뒤 inf 수익은 NaN(모름). 첫 날은 NaN(0으로 채우지 않음)."""
    s = pd.Series(pd.to_numeric(g["adj"], errors="coerce").astype(float).to_numpy(),
                  index=pd.DatetimeIndex(pd.to_datetime(g["date"])))
    s = s[np.isfinite(s.to_numpy()) & (s.to_numpy() > 0)]
    s = s[~s.index.duplicated(keep="last")].sort_index()
    return s.pct_change(fill_method=None).replace([np.inf, -np.inf], np.nan)


def _ff_daily(store, name: str) -> pd.DataFrame | None:
    """켄 프렌치 파일 하나의 일 표(날짜×계열, 소수). 못 읽거나 비면 None.
    피벗이 전부 NaN인 계열을 조용히 지우므로, 표에서 사라진 계열도 전부 NaN 열로 되살려 부르는 쪽이 missing으로 적게 한다."""
    try:
        from quant.ingest import french as F
        long = F.load(store, name)
        if long is None or long.empty:
            return None
        long = _cut(long.assign(date=pd.to_datetime(long["date"])))
        long = long[long["freq"] == "D"]
        if long.empty:
            return None
        sec = None
        if name != R.MKT_FILE:
            from quant.forecast.round13 import vw_section
            sec = vw_section(long, "D")
        if sec is None:
            sec = long["section"].iloc[0]
        expected = list(dict.fromkeys(str(c).strip() for c in long.loc[long["section"] == sec, "series"]))
        w = F.wide(long, sec, "D")
        w.columns = [str(c).strip() for c in w.columns]
        w = w.reindex(columns=expected)                   # 피벗이 지운 전부-NaN 계열도 열로 남겨 missing 판정을 받게 함
        return w if len(w) and w.shape[1] else None
    except Exception:  # noqa: BLE001 — 읽기 실패는 '모름'(missing)
        return None


ETF_PX_ROOT = "us/etf_shares/px"


def _r2_etf_group(store, t: str) -> pd.DataFrame | None:
    """R2 us/etf_shares/px/<티커>.parquet(date·adj_close) → _etf_returns가 읽는 (date, adj) 표. 못 읽거나 비면 None."""
    try:
        df = store.get_frame(f"{ETF_PX_ROOT}/{t}.parquet")
        if df is None or df.empty or "date" not in df.columns or "adj_close" not in df.columns:
            return None
        return pd.DataFrame({"date": pd.to_datetime(df["date"]), "adj": df["adj_close"]})
    except Exception:  # noqa: BLE001 — 읽기 실패는 '모름'
        return None


def _rows(conn, sql: str, params) -> list | None:
    """DB 질의. 연결이 없거나 예외면 None(모름)."""
    if conn is None or not hasattr(conn, "cursor"):
        return None
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return list(cur.fetchall())
    except Exception:  # noqa: BLE001
        return None


FX_CARRY_DAYS = 10     # 환율 관측이 없는 날(양국 휴일 차이)은 직전 관측을 이 달력일 수까지만 이월


def _fx_on_calendar(obs: pd.Series, days: pd.DatetimeIndex) -> pd.Series:
    """환율을 수익 달력(days)에 맞춘다: 직전 관측을 FX_CARRY_DAYS일까지 이월(과거 값만 — 미래 값은 쓰지 않음).
    첫 관측 앞이거나 이월 한도를 넘은 날은 NaN으로 남긴다(채우지 않음)."""
    if not len(days):
        return obs
    pos = obs.index.searchsorted(days, side="right") - 1
    ok = pos >= 0
    last = obs.index[np.where(ok, pos, 0)]
    val = obs.to_numpy()[np.where(ok, pos, 0)]
    fresh = ok & ((days - last) <= pd.Timedelta(days=FX_CARRY_DAYS))
    val = np.where(fresh & (val > 0) & np.isfinite(val), val, np.nan)
    return pd.Series(val, index=days)


def _fx_gap(fx: pd.Series) -> bool:
    """환율이 필요한 날(2000년 이후, 확인 구간)에 값이 없으면 True(모름 → 자료 대기)."""
    need = fx[fx.index.year >= R.US_CONFIRM_FIRST_YEAR]
    return len(need) == 0 or bool(need.isna().any())


def _shiller_monthly(store) -> pd.Series | None:
    """실러 월 배당수익률 = D / P / 12(D는 연 배당, P는 지수). 봉인 뒤 달은 버린다. 못 읽으면 None."""
    try:
        from quant.ingest import longrun as L
        long = L.load(store, R.SHILLER_NAME)
        if long is None or long.empty:
            return None
        long = _cut(long.assign(date=pd.to_datetime(long["date"])))
        w = long.pivot_table(index="date", columns="series", values="value", aggfunc="last").sort_index()
        if "P" not in w.columns or "D" not in w.columns:
            return None
        y = (w["D"] / w["P"] / 12.0).dropna()
        return y if len(y) else None
    except Exception:  # noqa: BLE001
        return None


def load(conn, store, ff_names, etf_tickers):
    """→ (rets, fx, div_yield, meta). rets: 날짜×자산 일 수익, fx: 원/달러 시리즈(없으면 빈 시리즈), div_yield: rets와 같은 모양의 일 배당률,
    meta: {'missing': [...], 'sha': {파일: sha256|None}, 'last': 봉인 날}. 시장 파일(SPX)은 ff_names에 없어도 늘 읽는다."""
    missing: list[str] = []
    names = list(dict.fromkeys([R.MKT_FILE, *ff_names]))
    spx: pd.Series | None = None
    bowls: dict[str, pd.Series] = {}
    for name in names:
        w = _ff_daily(store, name)
        if w is None:
            missing.append(name)
        elif name == R.MKT_FILE:
            s = (_finite(w["Mkt-RF"]) + _finite(w["RF"])) if "Mkt-RF" in w.columns and "RF" in w.columns else None
            # 장부는 구간 안에 SPX가 없는 날을 거부한다 — 시장 파일 달력에 SPX 모름이 하루라도 있으면 성공으로 넘기지 않는다
            if s is None or not len(s) or s.isna().any():
                missing.append(name)
            else:
                spx = s.sort_index()
        else:
            for c in w.columns:
                bowls[f"{name}/{c}"] = _finite(w[c])
    days = spx.index if spx is not None else None             # 시장 파일(SPX)이 있으면 그 달력이 기준

    def _align(s: pd.Series) -> pd.Series:
        return s.reindex(days) if days is not None else s

    cols: dict[str, pd.Series] = {} if spx is None else {"SPX": spx}
    for c, s in bowls.items():                                # 최종(달력 정렬 뒤) 열에 유한한 수익이 없으면 모름
        s = _align(s)
        if _usable(s):
            cols[c] = s
        else:
            missing.append(c)

    px = _rows(conn, _PX_SQL, (sorted(set(etf_tickers)), R.LAST.date())) if etf_tickers else []
    df = pd.DataFrame(px or [], columns=["code", "date", "adj"])
    for t in sorted(set(etf_tickers)):
        s = None
        g = df[df["code"] == t]
        g = _cut(g.assign(date=pd.to_datetime(g["date"])))
        if len(g) and t not in LEDGER_ONLY:                   # 장부 전용(SCHD)은 DB가 2024-07부터뿐이라 긴 R2 이력을 먼저 쓴다
            s = _align(_etf_returns(g))
        if s is None or not _usable(s):                       # DB에 없거나 쓸 수 있는 수익이 없으면 R2 가격 파일(같은 fail-closed)
            g2 = _r2_etf_group(store, t)
            s = _align(_etf_returns(_cut(g2))) if g2 is not None and len(_cut(g2)) else None
        if (s is None or not _usable(s)) and len(g) and t in LEDGER_ONLY:  # 장부 전용인데 R2가 없으면 DB 값
            s = _align(_etf_returns(g))
        if s is None or not _usable(s):
            missing.append(t)
        else:
            cols[t] = s
    rets = pd.DataFrame(cols).sort_index() if cols else pd.DataFrame()
    if days is not None:
        rets = rets.reindex(days)

    fxr = _rows(conn, _FX_SQL, (R.FX_SERIES, R.LAST.date()))
    fx = pd.Series(dtype=float)
    if fxr:
        f = pd.DataFrame(fxr, columns=["date", "value"])
        f = _cut(f.assign(date=pd.to_datetime(f["date"])))
        f = f.dropna(subset=["value"])
        if len(f):
            obs = pd.Series(f["value"].astype(float).to_numpy(), index=pd.DatetimeIndex(pd.to_datetime(f["date"])))
            obs = obs[~obs.index.duplicated(keep="last")].sort_index()
            fx = _fx_on_calendar(obs, rets.index)
    if fx.empty or _fx_gap(fx):
        fx = pd.Series(dtype=float)
        missing.append(R.FX_SERIES)

    div = pd.DataFrame()                                      # 실러를 못 읽으면 빈 표(0으로 채우지 않음)
    my = _shiller_monthly(store)
    if my is None:
        missing.append(R.SHILLER_NAME)
    elif len(rets):
        per = rets.index.to_period("M")
        n_days = pd.Series(1, index=rets.index).groupby(per).transform("sum")
        month_y = pd.Series(my.to_numpy(), index=my.index.to_period("M"))
        daily = pd.Series(month_y.reindex(per).to_numpy(), index=rets.index) / n_days   # 월 값 ÷ 그달 거래일 수
        if not np.isfinite(daily.to_numpy(dtype=float)).all():    # 값 없음·inf(P=0 등)는 모름
            missing.append(f"{R.SHILLER_NAME}(기간 부족)")       # 값 없는 날을 0으로 채우지 않는다 — 표도 주지 않는다
        else:
            div = pd.DataFrame({c: daily for c in rets.columns}, index=rets.index)

    man = {}
    try:
        man = store.get_json("ff/manifest.json", {}) or {}
    except Exception:  # noqa: BLE001
        pass
    sha = {n: (man.get(n) or {}).get("sha256") if isinstance(man.get(n), dict) else None for n in names}
    meta = {"missing": sorted(dict.fromkeys(missing)), "sha": sha, "last": str(R.LAST.date())}
    return rets, fx, div, meta
