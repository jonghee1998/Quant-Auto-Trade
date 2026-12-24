"""8차(계획 #109) 특성·라벨. 전부 '그날까지' 값만 쓴다(라벨만 미래 — 학습 표본을 고를 때 purge로 막는다).

ohlcv: 종목 → DataFrame(o, h, l, c, v). 가격은 수정계수를 곱한 값, 날짜는 전체 거래일에 맞춘다(없는 날 NaN).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

POOL = ["SPY", "QQQ", "IWM", "DIA", "EFA", "EEM", "VGK", "EWJ", "EWY", "EWZ", "XLK", "XLF", "XLE", "XLV", "XLY", "XLP", "XLI", "XLU", "XLB",
        "VNQ", "TLT", "IEF", "GLD", "DBC", "SOXX"]          # 학습 풀(고정 25개)
MIN_DAYS = 273
ANN = 252
H = 21                                                       # 변동성·분위수 라벨 기간
G4_SERIES = ["VIXCLS", "VXVCLS", "BAA10Y", "DGS10", "T10Y2Y", "T10Y3M", "DEXKOUS"]   # 사후 수정 없는 시장 지표만
SEQ_COLS = ["ret", "absret", "range", "loc", "dvol", "vix", "dvix"]


def load_ohlcv(conn, codes: list[str]) -> dict[str, pd.DataFrame]:
    with conn.cursor() as cur:
        cur.execute("""select i.code, p.date, p.open, p.high, p.low, p.close, p.adj_factor, p.volume
                       from prices_daily p join instruments i on i.id = p.instrument_id where i.market = 'US' and i.code = any(%s)""", (codes,))
        df = pd.DataFrame(cur.fetchall(), columns=["code", "date", "o", "h", "l", "c", "f", "v"])
    out = {}
    for code, g in df.groupby("code"):
        g = g.set_index(pd.to_datetime(g["date"])).sort_index()
        f = g["f"].astype(float)
        out[code] = pd.DataFrame({"o": g["o"].astype(float) * f, "h": g["h"].astype(float) * f, "l": g["l"].astype(float) * f,
                                  "c": g["c"].astype(float) * f, "v": g["v"].astype(float)})
    return out


def logret(c: pd.Series) -> pd.Series:
    return np.log(c / c.shift(1))


def rv(c: pd.Series, n: int) -> pd.Series:
    """지난 n일 실현 변동성(연율). n=1이면 |일수익|."""
    r = logret(c)
    if n == 1:
        return r.abs() * np.sqrt(ANN)
    return np.sqrt((r ** 2).rolling(n, min_periods=n).mean() * ANN)


def fwd_logvol(c: pd.Series, h: int = H) -> pd.Series:
    """라벨: d+1 … d+h 일수익의 실현 변동성(연율)의 로그. 마지막 h일은 NaN."""
    r2 = logret(c) ** 2
    return np.log(np.sqrt(r2.rolling(h, min_periods=h).mean().shift(-h) * ANN).clip(lower=1e-4))


def fwd_ret(c: pd.Series, h: int = H) -> pd.Series:
    return c.shift(-h) / c - 1


def ref_vol(spy_close: pd.Series) -> pd.Series:
    """기준 변동성: 그날까지의 SPY 21일 실현 변동성의 중앙값(늘려 가며, 과거만)."""
    return rv(spy_close, 21).expanding(min_periods=252).median()


def _ema(s: pd.Series, span: int) -> pd.Series:
    return s.ewm(span=span, adjust=False, min_periods=span).mean()


def tab_features(d: pd.DataFrame) -> pd.DataFrame:
    """한 종목의 표 특성 G1(추세)·G2(변동성)·G3(고저·거래량). 열 이름 앞머리가 묶음."""
    c, r = d["c"], logret(d["c"])
    v21 = rv(c, 21)
    f = {}
    for n, k in ((5, "1w"), (21, "1m"), (63, "3m"), (126, "6m"), (252, "12m")):
        f[f"g1_r{k}"] = (c / c.shift(n) - 1) / (v21 * np.sqrt(n / ANN)).replace(0, np.nan)
    f["g1_ma50"] = c / c.rolling(50, min_periods=50).mean() - 1
    f["g1_ma200"] = c / c.rolling(200, min_periods=200).mean() - 1
    f["g1_high"] = c / c.rolling(252, min_periods=252).max() - 1
    sd63 = c.rolling(63, min_periods=63).std()
    for a, b in ((8, 24), (16, 48), (32, 96)):
        f[f"g1_macd{a}"] = (_ema(c, a) - _ema(c, b)) / sd63.replace(0, np.nan)
    for n in (1, 5, 21, 63):
        f[f"g2_lv{n}"] = np.log(rv(c, n).clip(lower=1e-4))
    f["g2_down21"] = np.log(np.sqrt((r.clip(upper=0) ** 2).rolling(21, min_periods=21).mean() * ANN).clip(lower=1e-4))
    f["g2_skew63"] = r.rolling(63, min_periods=63).skew()
    hl = np.log(d["h"] / d["l"]) ** 2 / (4 * np.log(2))           # 파킨슨 고저 범위 분산(하루)
    for n in (5, 21):
        f[f"g3_pk{n}"] = np.log(np.sqrt(hl.rolling(n, min_periods=n).mean() * ANN).clip(lower=1e-4))
    f["g3_loc"] = ((d["c"] - d["l"]) / (d["h"] - d["l"]).replace(0, np.nan)).clip(0, 1)
    lv = np.log(d["v"].where(d["v"] > 0))
    f["g3_volz"] = (lv - lv.rolling(60, min_periods=40).mean()) / lv.rolling(60, min_periods=40).std().replace(0, np.nan)
    return pd.DataFrame(f)


def market_features(macro: dict[str, pd.Series]) -> pd.DataFrame:
    """G4 시장 지표(이미 발표일 기준으로 날짜에 맞춘 값)."""
    m = macro
    f = {"g4_vix": m["VIXCLS"], "g4_vixterm": m["VIXCLS"] / m["VXVCLS"], "g4_baa": m["BAA10Y"], "g4_dbaa": m["BAA10Y"] - m["BAA10Y"].shift(21),
         "g4_t10y2y": m["T10Y2Y"], "g4_t10y3m": m["T10Y3M"], "g4_ddgs10": m["DGS10"] - m["DGS10"].shift(21),
         "g4_dfx": m["DEXKOUS"] / m["DEXKOUS"].shift(21) - 1}
    return pd.DataFrame(f)


def seq_frame(d: pd.DataFrame, vix: pd.Series | None) -> pd.DataFrame:
    """순서 모델의 하루 입력: 일수익, |일수익|, 고저 범위, 종가 위치, 거래량 변화(+VIX 수준·변화)."""
    r = logret(d["c"])
    f = {"ret": r, "absret": r.abs(), "range": np.log(d["h"] / d["l"]),
         "loc": ((d["c"] - d["l"]) / (d["h"] - d["l"]).replace(0, np.nan)).clip(0, 1),
         "dvol": np.log(d["v"].where(d["v"] > 0)).diff()}
    if vix is not None:
        f["vix"], f["dvix"] = np.log(vix.reindex(d.index)), np.log(vix.reindex(d.index)).diff()
    return pd.DataFrame(f)


def windows(arr: np.ndarray, ends: np.ndarray, length: int) -> np.ndarray:
    """arr(날짜×채널)에서 끝 위치 ends 각각에 대해 지난 length일 창(끝 포함)을 뽑는다 → (표본, length, 채널)."""
    idx = ends[:, None] - np.arange(length - 1, -1, -1)[None, :]
    return arr[idx]


IMG_H, IMG_W, VOL_H = 64, 60, 12


def candle_image(o: np.ndarray, h: np.ndarray, lo: np.ndarray, c: np.ndarray, v: np.ndarray) -> np.ndarray:
    """봉 20개(창 안 값만) → 64×60 흑백 이미지. 봉 하나가 3칸(시가 눈금·고저 막대·종가 눈금), 아래 12줄은 거래량 막대,
    가격 칸에는 창 안에서 늘려 가는 평균선. 눈금은 창 안 최저~최고로만 잡는다(창 밖 정보 없음)."""
    n = len(c)
    if n * 3 != IMG_W:
        raise ValueError("봉은 20개여야 한다")
    img = np.zeros((IMG_H, IMG_W), dtype=np.float32)
    top = IMG_H - VOL_H - 1                                    # 가격 칸 높이(0 … top-1)
    pmin, pmax = np.nanmin(lo), np.nanmax(h)
    span = pmax - pmin if pmax > pmin else 1.0
    row = lambda p: int(round((top - 1) * (1 - (p - pmin) / span)))  # noqa: E731
    ma = np.cumsum(c) / np.arange(1, n + 1)
    vmax = np.nanmax(v) if np.nanmax(v) > 0 else 1.0
    for i in range(n):
        if not np.isfinite([o[i], h[i], lo[i], c[i]]).all():
            continue
        x = 3 * i
        img[row(h[i]):row(lo[i]) + 1, x + 1] = 1.0
        img[row(o[i]), x] = 1.0
        img[row(c[i]), x + 2] = 1.0
        img[min(max(row(ma[i]), 0), top - 1), x:x + 3] = np.maximum(img[min(max(row(ma[i]), 0), top - 1), x:x + 3], 0.5)
        if np.isfinite(v[i]) and v[i] > 0:
            hgt = max(1, int(round(VOL_H * v[i] / vmax)))
            img[IMG_H - hgt:, x + 1] = 1.0
    return img


def bars(d: pd.DataFrame, end: int, window: int) -> tuple[np.ndarray, ...]:
    """끝 위치 end까지 window일을 봉 20개로(60일이면 3일 봉)."""
    w = d.iloc[end - window + 1:end + 1]
    k = window // 20
    o, h, lo, c, v = (w[x].to_numpy(dtype=float) for x in ("o", "h", "l", "c", "v"))
    if k == 1:
        return o, h, lo, c, v
    g = lambda a, fn: fn(a.reshape(20, k), axis=1)  # noqa: E731
    return o.reshape(20, k)[:, 0], g(h, np.nanmax), g(lo, np.nanmin), c.reshape(20, k)[:, -1], g(v, np.nansum)


def weekly_dates(index: pd.DatetimeIndex) -> pd.DatetimeIndex:
    """주마다 마지막 거래일(엔진의 'W'와 같은 규칙)."""
    s = pd.Series(index, index=index)
    iso = index.isocalendar()
    return pd.DatetimeIndex(sorted(s.groupby([iso.year.to_numpy(), iso.week.to_numpy()]).max()))
