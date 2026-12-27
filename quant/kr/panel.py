"""한국 종목 트랙의 자료 층: R2의 달별 시세·재무·개황 → 날짜×종목 행렬과 월말 특성 표.

미래 데이터 금지: 특성은 그날(월말)까지의 시세와 '접수일 ≤ 그날'인 재무만 쓴다. 라벨만 미래(다음 달 수익)다.
가격은 수정 전 값이라 수익률은 포털 등락률(ret)을 쓰고, 그것을 이어 붙인 지수(adj)로 기간 수익을 잰다.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

FLOW = ("revenue", "op_income", "net_income")
MARKETS = ("KOSPI", "KOSDAQ")


LIMIT_CHANGE = pd.Timestamp("2015-06-15")   # 이날부터 가격제한폭 ±15% → ±30%
LIMIT_OLD, LIMIT_NEW = 0.145, 0.295


def load_prices(store, months: list[str], *, strict: bool = False) -> pd.DataFrame:
    """strict=True면 months가 비었거나 한 달이라도 표가 없거나 비면 RuntimeError(메시지에는 달 이름만)."""
    if strict and not months:
        raise RuntimeError("kr/px: 달 목록 없음")
    parts = [store.get_frame(f"kr/px/{m}.parquet") for m in months]
    if strict:
        for m, p in zip(months, parts):
            if p is None or not len(p):
                raise RuntimeError(f"kr/px/{m}.parquet 없음")
    df = pd.concat([p for p in parts if p is not None and len(p)], ignore_index=True)
    df["date"] = pd.to_datetime(df["date"])
    return df


def load_fund(store, names: list[str]) -> pd.DataFrame:
    parts = [store.get_frame(f"kr/fund/{n}.parquet") for n in names]
    parts = [p for p in parts if p is not None and len(p)]
    df = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=["code", "concept", "filed_date", "period_start", "period_end", "value"])
    for c in ("filed_date", "period_start", "period_end"):
        df[c] = pd.to_datetime(df[c])
    return add_q4(df)


def add_q4(f: pd.DataFrame) -> pd.DataFrame:
    """4분기 흐름값 = 1년 − 3분기 누적(같은 회사·같은 해 끝). 접수일은 사업보고서 날짜(그 전에는 알 수 없었다)."""
    if not len(f):
        return f
    flow = f[f["concept"].isin(FLOW) & f["period_start"].notna()]
    days = (flow["period_end"] - flow["period_start"]).dt.days
    last = lambda d: d.sort_values("filed_date").drop_duplicates(["code", "concept", "period_end"], keep="last")  # noqa: E731
    fy, nine = last(flow[days.between(350, 380)]), last(flow[days.between(260, 290)])
    m = fy.merge(nine[["code", "concept", "period_end", "value"]].rename(columns={"period_end": "pe_9m", "value": "value_9m"}), on=["code", "concept"])
    m = m[(m["period_end"] - m["pe_9m"]).dt.days.between(80, 100)]          # 3분기 누적이 끝나고 석 달 뒤가 사업연도 끝
    if not len(m):
        return f
    q4 = m.drop(columns=["value_9m", "pe_9m"]).assign(value=m["value"] - m["value_9m"],
                                                      period_start=m["period_end"] - pd.DateOffset(months=3) + pd.DateOffset(days=1),
                                                      fiscal_period=m["period_end"].dt.year.astype(str) + "Q4")
    return pd.concat([f, q4], ignore_index=True)


def is_common(code: pd.Series, name: pd.Series) -> pd.Series:
    """보통주만: 코드 끝자리 0(우선주 제외), 스팩·리츠 이름 제외."""
    code, name = code.astype(str), name.astype(str)
    return code.str.endswith("0") & ~name.str.contains("스팩|기업인수목적|리츠", regex=True)


@dataclass
class Panel:
    dates: pd.DatetimeIndex
    codes: pd.Index
    ret: pd.DataFrame       # 일수익(등락률). 거래가 없던 날은 NaN
    adj: pd.DataFrame       # 등락률을 이어 붙인 지수(첫 거래일 1). 거래 없던 날은 앞 값
    close: pd.DataFrame
    value: pd.DataFrame     # 거래대금(원)
    mcap: pd.DataFrame      # 시가총액(원)
    traded: pd.DataFrame    # 그날 거래 줄이 있었나
    market: pd.Series       # 종목 → 마지막으로 본 시장
    common: pd.Series       # 종목 → 보통주인가
    high: pd.DataFrame = None
    low: pd.DataFrame = None
    shares: pd.DataFrame = None    # 상장주식수(없으면 None)
    volume: pd.DataFrame = None    # 거래량(없으면 None)
    listed: pd.DataFrame = None    # 그날 종가 줄이 있었나(거래정지여도 True). 사라짐·죽음 판단은 이것으로 한다
    open: pd.DataFrame = None      # 시가(원래 값, 없으면 None)

    @classmethod
    def build(cls, px: pd.DataFrame, traded_by: str = "rows") -> "Panel":
        """traded_by="rows": 거래됨 = 종가 줄이 있다(1~3차 그대로). "volume": 줄이 있고 거래량 > 0(거래량이 비면 거래대금 > 0) — 거래정지일은 거래 없음."""
        px = px[px["market"].isin(MARKETS)].drop_duplicates(["date", "code"])
        piv = lambda c: px.pivot(index="date", columns="code", values=c).sort_index()  # noqa: E731
        ret, close, value, mcap = piv("ret"), piv("close"), piv("value"), piv("mcap")
        listed = close.notna()
        volume = piv("volume") if "volume" in px.columns else None
        traded = listed
        if traded_by == "volume":
            v = volume if volume is not None else value
            traded = listed & (v.where(v.notna(), value) > 0)
        adj = (1 + ret.fillna(0)).cumprod().where(listed.cummax())      # 상장 전은 NaN, 그 뒤는 이어 감
        last = px.sort_values("date").groupby("code").last()
        has_hl = "high" in px.columns and "low" in px.columns
        return cls(ret.index, ret.columns, ret, adj, close, value, mcap.ffill(), traded, last["market"], is_common(last.index.to_series(), last["name"]),
                   piv("high") if has_hl else None, piv("low") if has_hl else None, piv("shares") if "shares" in px.columns else None, volume, listed,
                   piv("open") if "open" in px.columns else None)

    def limit_flags(self, i: int, lim: float | None = None) -> tuple[pd.Series, pd.Series]:
        """i번째 날: (살 수 있나, 팔 수 있나). 상한가로 끝났으면 못 사고, 하한가로 끝났거나 거래가 없으면 못 판다.
        lim=None이면 그날의 제도에 맞는 폭을 쓴다: 2015-06-15 전 ±15%, 그 뒤 ±30%(끝자리 잘림을 감안해 0.145·0.295)."""
        if lim is None:
            lim = LIMIT_OLD if self.dates[i] < LIMIT_CHANGE else LIMIT_NEW
        tr, r, c = self.traded.iloc[i], self.ret.iloc[i], self.close.iloc[i]
        up = (r >= lim) & (self.high.iloc[i] == c) if self.high is not None else (r >= lim)
        dn = (r <= -lim) & (self.low.iloc[i] == c) if self.low is not None else (r <= -lim)
        return tr & ~up.fillna(False), tr & ~dn.fillna(False)

    def month_ends(self) -> pd.DatetimeIndex:
        s = pd.Series(self.dates, index=self.dates)
        return pd.DatetimeIndex(s.groupby([self.dates.year, self.dates.month]).max())


def universe(p: Panel, t: pd.Timestamp, *, min_mcap: float, min_value: float, min_price: float = 1000.0, min_days: int = 252) -> pd.Index:
    """t일의 후보: 보통주, 그날 거래됨, 상장 1년 이상, 시가총액·20일 평균 거래대금·가격 하한. 전부 t일까지의 값."""
    i = p.dates.get_loc(t)
    w = slice(max(i - 19, 0), i + 1)
    ok = (p.traded.iloc[i] & p.common.reindex(p.codes).fillna(False).to_numpy() & (p.traded.iloc[:i + 1].sum() >= min_days)
          & (p.mcap.iloc[i] >= min_mcap) & (p.value.iloc[w].mean() >= min_value) & (p.close.iloc[i] >= min_price)
          & (p.traded.iloc[w].sum() >= 15))            # 최근 20일 중 15일 이상 거래(거래정지 종목 제외)
    return p.codes[ok.to_numpy()]


def price_features(p: Panel, t: pd.Timestamp, codes: pd.Index) -> pd.DataFrame:
    i = p.dates.get_loc(t)
    a, r = p.adj[codes], p.ret[codes]
    back = lambda n: a.iloc[i] / a.iloc[max(i - n, 0)] - 1 if i - n >= 0 else pd.Series(np.nan, index=codes)  # noqa: E731
    win = lambda n: r.iloc[max(i - n + 1, 0):i + 1]  # noqa: E731
    mkt = p.ret.iloc[max(i - 119, 0):i + 1].mean(axis=1)                 # 같은 가중 시장 수익(베타용)
    r120 = win(120)
    beta = r120.apply(lambda s: s.cov(mkt) / mkt.var() if s.notna().sum() >= 60 else np.nan)
    resid = r120.sub(mkt, axis=0)
    f = pd.DataFrame({
        "p_r1w": back(5), "p_r1m": back(21), "p_r3m": back(63), "p_r6m": back(126), "p_r12m": back(252),
        "p_r12_1": (a.iloc[max(i - 21, 0)] / a.iloc[max(i - 252, 0)] - 1) if i >= 252 else np.nan,
        "p_vol1m": win(21).std() * np.sqrt(252), "p_vol3m": win(63).std() * np.sqrt(252),
        "p_high52": a.iloc[i] / a.iloc[max(i - 251, 0):i + 1].max() - 1,
        "p_maxret1m": win(21).max(), "p_skew3m": win(63).skew(),
        "p_beta": beta, "p_ivol": resid.std() * np.sqrt(252),
        "p_turn1m": (p.value[codes].iloc[max(i - 20, 0):i + 1].mean() / p.mcap[codes].iloc[i]).replace([np.inf, -np.inf], np.nan),
        "p_illiq": (win(21).abs() / p.value[codes].iloc[max(i - 20, 0):i + 1].replace(0, np.nan)).mean() * 1e9,
        "p_size": np.log(p.mcap[codes].iloc[i].where(p.mcap[codes].iloc[i] > 0)),
        "p_kosdaq": (p.market.reindex(codes) == "KOSDAQ").astype(float),
    })
    return f


def fund_asof(fund: pd.DataFrame, t: pd.Timestamp) -> pd.DataFrame:
    """t일 전에 접수된 재무만으로(당일 접수는 다음 날부터 — 장 마감 뒤 공시일 수 있다): 최근 4분기 합(TTM), 1년 전 같은 분기 대비 증가율, 최근 자본·자산."""
    f = fund[(fund["filed_date"] < t) & ~fund["fiscal_period"].astype(str).str.contains("누적")] if len(fund) else fund
    if not len(f):
        return pd.DataFrame()
    flow = f[f["concept"].isin(FLOW)].copy()
    flow["days"] = (flow["period_end"] - flow["period_start"]).dt.days
    q = flow[flow["days"].between(80, 100)].sort_values("filed_date").drop_duplicates(["code", "concept", "period_end"], keep="last")
    fy = flow[flow["days"].between(350, 380)].sort_values("filed_date").drop_duplicates(["code", "concept", "period_end"], keep="last")
    out = {}
    for c in FLOW:
        qc = q[q["concept"] == c].sort_values("period_end")
        g = qc.groupby("code")
        last4 = g.tail(4)
        n4 = last4.groupby("code")["value"].count()
        ttm = last4.groupby("code")["value"].sum().where(n4 == 4)
        pe = last4.groupby("code")["period_end"]
        span = (pe.max() - pe.min()).dt.days
        ttm = ttm.where(span.reindex(ttm.index) <= 300)                  # 이어진 4분기일 때만
        fyc = fy[fy["concept"] == c].sort_values("period_end").groupby("code").tail(1).set_index("code")["value"]
        out[f"{c}_ttm"] = ttm.combine_first(fyc)                          # 분기가 모자라면 최근 사업연도 값
        lastq = g.tail(1).set_index("code")
        prev = qc.merge(lastq[["period_end"]].rename(columns={"period_end": "pe"}), left_on="code", right_index=True)
        prev = prev[(prev["pe"] - prev["period_end"]).dt.days.between(350, 380)].set_index("code")["value"]
        out[f"{c}_q"], out[f"{c}_q_prev"] = lastq["value"], prev
        out["last_filed"] = lastq["filed_date"] if "last_filed" not in out else out["last_filed"]
    stock = f[f["concept"].isin(("equity", "assets"))].sort_values(["period_end", "filed_date"]).drop_duplicates(["code", "concept"], keep="last")
    for c in ("equity", "assets"):
        out[c] = stock[stock["concept"] == c].set_index("code")["value"]
        old = f[(f["concept"] == c)].merge(stock[stock["concept"] == c][["code", "period_end"]].rename(columns={"period_end": "pe"}), on="code")
        old = old[(old["pe"] - old["period_end"]).dt.days.between(350, 380)].sort_values("filed_date").drop_duplicates("code", keep="last")
        out[f"{c}_prev"] = old.set_index("code")["value"]
    return pd.DataFrame(out)


def fund_features(p: Panel, fund: pd.DataFrame, t: pd.Timestamp, codes: pd.Index) -> pd.DataFrame:
    a = fund_asof(fund, t).reindex(codes)
    if a.empty:
        return pd.DataFrame(index=codes)
    mc = p.mcap[codes].iloc[p.dates.get_loc(t)].replace(0, np.nan)
    pos = lambda s: s.where(s > 0)  # noqa: E731
    g = lambda now, prev: (now - prev) / prev.abs().replace(0, np.nan)  # noqa: E731
    f = pd.DataFrame({
        "f_ep": a["net_income_ttm"] / mc, "f_op_p": a["op_income_ttm"] / mc, "f_bp": a["equity"] / mc, "f_sp": a["revenue_ttm"] / mc,
        "f_roe": a["net_income_ttm"] / pos(a["equity"]), "f_roa": a["op_income_ttm"] / pos(a["assets"]),
        "f_margin": a["op_income_ttm"] / pos(a["revenue_ttm"]), "f_lev": (a["assets"] - a["equity"]) / pos(a["assets"]),
        "f_g_rev": g(a["revenue_q"], a["revenue_q_prev"]), "f_g_op": g(a["op_income_q"], a["op_income_q_prev"]),
        "f_g_asset": g(a["assets"], a["assets_prev"]),
        "f_sue": (a["op_income_q"] - a["op_income_q_prev"]) / mc,          # 영업이익이 1년 전 같은 분기보다 얼마나 늘었나 ÷ 시가총액
        "f_filed_days": (t - a["last_filed"]).dt.days.astype(float),
    })
    return f.replace([np.inf, -np.inf], np.nan)


def sector_of(corp: pd.DataFrame, codes: pd.Index, digits: int = 2) -> pd.Series:
    """표준산업분류 앞 digits자리(중분류). 없으면 'NA'."""
    s = corp.drop_duplicates("code").set_index("code")["induty_code"].astype("string").str[:digits] if len(corp) else pd.Series(dtype="string")
    return s.reindex(codes).fillna("NA").astype(str)


def add_sector(f: pd.DataFrame, sector: pd.Series, min_n: int = 5) -> pd.DataFrame:
    """업종 안 상대값(업종 중앙값을 뺀 값)과 업종 평균 모멘텀. 종목 수가 min_n 미만인 업종은 '기타'로 묶는다."""
    sec = sector.reindex(f.index)
    small = sec.map(sec.value_counts()) < min_n
    sec = sec.where(~small, "기타")
    out = f.copy()
    for c in [c for c in f.columns if c.startswith(("p_r", "p_vol", "f_"))]:
        out[f"s_{c}"] = f[c] - f[c].groupby(sec).transform("median")
    for c in ("p_r1m", "p_r6m"):
        if c in f:
            out[f"sec_{c}"] = f[c].groupby(sec).transform("mean")
    out["sector"] = sec
    return out


def rank01(f: pd.DataFrame) -> pd.DataFrame:
    """날짜 안 순위(0~1). 결측은 0.5(가운데). 글자 열(sector)은 그대로 둔다."""
    num = f.select_dtypes("number")
    r = num.rank(pct=True)
    return pd.concat([r.fillna(0.5), f.drop(columns=num.columns)], axis=1)[f.columns]


def forward_return(p: Panel, t: pd.Timestamp, t_next: pd.Timestamp, codes: pd.Index, gone_loss: float = 0.0) -> pd.Series:
    """t 다음 거래일 종가에 사서 t_next 다음 거래일 종가에 판 수익(신호 다음 날 체결). 중간에 사라진 종목은 마지막 값에서 gone_loss만큼 더 잃은 것으로."""
    i, j = p.dates.get_loc(t) + 1, min(p.dates.get_loc(t_next) + 1, len(p.dates) - 1)
    if i >= len(p.dates) or j <= i:
        return pd.Series(np.nan, index=codes)
    a = p.adj[codes]
    r = a.iloc[j] / a.iloc[i] - 1
    gone = gone_mask(p, i, j).reindex(codes).fillna(False)
    return r.where(~gone, (1 + r) * (1 - gone_loss) - 1)


def gone_mask(p: Panel, i: int, j: int, wait: int = 20) -> pd.Series:
    """i~j 사이에 사라졌나: 그 구간에 거래가 있었는데 j일부터 wait거래일 동안 거래가 한 번도 없다. j 뒤 wait일까지만 본다(그 뒤 일은 쓰지 않는다).
    자료가 j + wait일까지 없으면 아직 모른다(False)."""
    if j + wait >= len(p.dates):
        return pd.Series(False, index=p.codes)
    tr = (p.listed if p.listed is not None else p.traded).to_numpy()      # 거래정지는 사라짐이 아니다(줄이 있으면 살아 있다)
    return pd.Series(tr[i:j].any(axis=0) & ~tr[j:j + wait + 1].any(axis=0), index=p.codes)


def macro_sensitivity(p: Panel, levels: pd.DataFrame, t: pd.Timestamp, codes: pd.Index, window: int = 250) -> pd.DataFrame:
    """종목별 거시 민감도 × 최근 거시 변화(x_*): 신호일까지 window거래일의 주간 수익을 유가·원달러·미 10년 금리의 주간 변화에 회귀한 기울기에
    그 지표의 최근 21일 변화를 곱한다. levels: 날짜×(oil, fx, us10y) 수준(이미 발표일 기준으로 맞춘 값). 전부 t일까지의 값만 쓴다."""
    i = p.dates.get_loc(t)
    cols = [c for c in ("oil", "fx", "us10y") if c in levels.columns]
    if i < window or not cols:
        return pd.DataFrame(index=codes)
    idx = np.arange(i - window, i + 1, 5)
    a = p.adj[codes].iloc[idx]
    Y = (a / a.shift(1) - 1).iloc[1:]
    L = levels[cols].reindex(p.dates).ffill().iloc[idx]
    chg = pd.DataFrame({c: (L[c].diff() if c == "us10y" else L[c].pct_change()) for c in cols}).iloc[1:]
    ok = chg.notna().all(axis=1).to_numpy()
    if ok.sum() < 30:
        return pd.DataFrame(index=codes)
    X = np.column_stack([np.ones(ok.sum()), chg.to_numpy()[ok]])
    Yv = Y.to_numpy()[ok]
    good = np.isfinite(Yv).all(axis=0)
    beta = np.full((len(cols), len(codes)), np.nan)
    beta[:, good] = np.linalg.lstsq(X, Yv[:, good], rcond=None)[0][1:]
    full = levels[cols].reindex(p.dates).ffill()
    j = max(i - 21, 0)
    recent = np.array([(full[c].iloc[i] - full[c].iloc[j]) if c == "us10y" else (full[c].iloc[i] / full[c].iloc[j] - 1) for c in cols])
    out = pd.DataFrame({f"x_{c}": beta[k] * recent[k] for k, c in enumerate(cols)}, index=codes)
    out["x_sum"] = out.sum(axis=1, min_count=1)
    return out
