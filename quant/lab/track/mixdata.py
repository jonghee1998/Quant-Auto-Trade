"""통합 바구니(#701) 확인용 자료 묶음. 읽기(미국 틀 그대로 + 한국 K·ETF·주식)·원화 점수 표·결정일 자격 목록·거래 가능 표·상장폐지 목록.

- 열 이름: 미국 ETF는 등록된 그릇 열 이름(내용은 ETF 수정 종가 수익 — 기존 ETF 판과 같음), 코스피200 'K', 한국 ETF 'KE_<코드>', 한국 주식 'KS_<코드>'.
  종목 코드는 메모리 안에서만 쓰고 공개 산출물에는 건수만 남긴다.
- 환율은 2000년 이후만 있으므로(그 전은 NaN) 달력을 환율이 시작되는 날(2000-01-01 이후)부터로 자른다 — 원화 표는 환율이 하루라도 비면 만들지 않는다.
- 한국 후보는 자료가 생긴 날부터 들어온다. 결정일 d의 자격은 d까지의 값만 쓴다(feats.etf_eligible·stock_candidates).
"""
from __future__ import annotations

import dataclasses as _dc
from dataclasses import dataclass, field
from typing import Callable

import numpy as np
import pandas as pd

from quant.lab.track import book as B
from quant.lab.track import feats as FE
from quant.lab.track import kr as KR
from quant.lab.track import rules as R
from quant.lab.track import windows3 as W3

SPX = R.SPX
CAL_START = pd.Timestamp("2000-01-01")         # 환율이 시작하는 해(원화 표를 만들 수 있는 첫 달력 날)
DECISION_FROM = pd.Timestamp("2002-12-01")      # 첫 구간(2003)의 첫 결정(앞 해 마지막 거래일)이 들어가는 달


@dataclass
class Bundle:
    book: pd.DataFrame                          # 미국 달력 일 수익: 미국 열은 달러, 한국 열은 원화(장부용)
    fx: pd.Series
    div: pd.DataFrame
    tab: pd.DataFrame                           # 원화 점수 표(점수용, 같은 열)
    kinds: dict                                 # 열 → 종류(rules.KINDS)
    us_cols: list                               # 미국 업종 ETF 열(후보)
    k_col: str | None
    elig_etf: Callable                          # d → 자격 통과 한국 ETF 열 목록
    elig_stock: Callable                        # d → 한국 주식 후보 열 목록
    tradable: dict | None = None                # {'buy': 표, 'sell': 표}(한국 열만)
    x: pd.DataFrame | None = None               # 6개월 늦춘 BE/ME(RULE_9)
    delist: dict = field(default_factory=dict)  # 열 → 마지막 상장 날(자료 끝에 없는 종목)
    closes: pd.DataFrame | None = None          # 한국 주식 종가(원), 한국 달력(칸 크기 점검용)
    labels: dict = field(default_factory=dict)  # 열 → 공개해도 되는 이름(미국 티커·SPX)
    dv: str = ""                                 # 자료 버전(장부 줄에 적음)
    raw: dict | None = None                      # 한국 원자료 {'etf': 사전, 'stock': 사전}(메모리 안에서만 — 관문이 흔들기·빈 날에 쓴다)
    make_tab: Callable | None = None             # (t=None, fx=None) → 원화 점수 표: t까지의 자료만으로 다시 만든다(관문의 날짜 잘라 비교·환율 점검용). 점수의 환율은 d−1(feats.krw_table lag=1)
    elig_from: Callable | None = None            # 원자료 → (한국 ETF 자격 함수, 한국 주식 후보 함수), 기억 없이 다시 계산(관문의 흔들기용)
    cut_build: Callable | None = None            # t → t까지의 입력만으로 처음부터 다시 만든 묶음(관문의 날짜 잘라 비교: 점수·후보·수익·분배금·코스피200 이음을 모두 t까지의 입력에서)

    def kind_of(self, c):
        return self.kinds.get(c)


class Elig:
    """결정일 → 후보 목록. 미리 계산한 날은 그대로, 없는 날은 함수로 계산해 기억한다."""

    def __init__(self, fn, days=()):
        self.fn, self.memo = fn, {}
        for d in days:
            self(d)

    def __call__(self, d):
        k = pd.Timestamp(d)
        if k not in self.memo:
            self.memo[k] = list(self.fn(k))
        return self.memo[k]


def decision_days(index: pd.DatetimeIndex) -> list:
    """미국 달력의 달 마지막 거래일(첫 구간 앞 해 12월부터 봉인 날까지)."""
    s = pd.Series(index, index=index)
    last = s.groupby([index.year, index.month]).max()
    return [d for d in last if DECISION_FROM <= d <= R.LAST]


def _cut_calendar(rets, fx, div):
    """환율이 시작되는 날(2000-01-01 이후)부터로 달력을 자른다. 자른 뒤에도 환율이 비는 날이 있으면 None(원화 표를 만들 수 없음)."""
    if fx is None or not len(fx):
        return None
    first = fx.dropna().index.min() if fx.notna().any() else None
    if first is None:
        return None
    start = max(pd.Timestamp(first), CAL_START)
    r, f = rets.loc[rets.index >= start], fx.reindex(rets.index).loc[rets.index >= start]
    if not len(r) or f.isna().any():
        return None
    return r, f.astype(float), (div.loc[div.index >= start] if len(div) else div)


def _stock_flags(p, cols):
    """한국 주식 사기·팔기 가능 표(한국 달력 × 열). Panel.limit_flags와 같은 규칙을 한 번에 계산한다."""
    lim = pd.Series(np.where(p.dates < pd.Timestamp("2015-06-15"), 0.145, 0.295), index=p.dates)
    tr, r, c = p.traded[cols], p.ret[cols], p.close[cols]
    up = r.ge(lim, axis=0)
    dn = r.le(-lim, axis=0)
    if p.high is not None:
        up = up & (p.high[cols] == c)
    if p.low is not None:
        dn = dn & (p.low[cols] == c)
    return tr & ~up.fillna(False), tr & ~dn.fillna(False)


def k_open(idx, kdates) -> pd.Series:
    """코스피200을 사고팔 수 있는 날(미국 달력 위). 2010년부터는 한국 거래일(코스피200 수익이 있는 날)만 — 설·추석 같은 한국 휴장일은 False.
    그 전(미국 상장 이음 자료)은 한국 휴장을 알 수 없어 늘 가능. kdates를 모르면(None) 늘 가능."""
    ok = pd.Series(True, index=idx)
    if kdates is not None:
        ok[(idx >= KR.K_START) & ~idx.isin(kdates)] = False
    return ok


def delist_map(p, codes) -> dict:
    """코드 → 마지막 상장(종가 줄 있음) 날. 자료 끝 날에도 줄이 있으면 None(폐지 아님). 읽은 ret은 폐지 뒤 0으로 채워지므로 수익표 끝으로는 알 수 없다."""
    out = {}
    for code in codes:
        ok = p.listed[code].to_numpy(bool)
        out[code] = p.dates[ok][-1] if ok.any() and not ok[-1] else None
    return out


def elig_from_raw(raw: dict):
    """한국 원자료 → (결정일 → 한국 ETF 열 목록, 결정일 → 한국 주식 열 목록). 기억하지 않고 부를 때마다 원자료에서 계산한다."""
    etf, stock = (raw or {}).get("etf") or {}, (raw or {}).get("stock") or {}
    return ((lambda d: [f"KE_{c}" for c in FE.etf_eligible(etf, d)] if etf else []),
            (lambda d: [f"KS_{c}" for c in FE.stock_candidates(stock, d, KR.STOCK_TOP_N)] if stock else []))


def cut_tables(x, t):
    """t 뒤 줄을 버린 사본(표·날짜 색인·사전은 안까지). 날짜 색인이 아닌 것은 그대로."""
    if isinstance(x, (pd.DataFrame, pd.Series)):
        return x.loc[x.index <= t] if isinstance(x.index, pd.DatetimeIndex) else x
    if isinstance(x, pd.DatetimeIndex):
        return x[x <= t]
    if isinstance(x, dict):
        return {k: cut_tables(v, t) for k, v in x.items()}
    return x


def _extend(df, t):
    """한국 표의 마지막 줄이 t보다 앞이면(t는 한국 휴장일) t 줄을 더한다: 값이 있던 열은 0(가격 유지), 없던 열은 NaN. 날짜를 잘라 다시 만든 표가 미국 달력 끝날의 한국 휴장을 '자료 끝'으로 보지 않게."""
    if df is None or not len(df) or df.index[-1] >= t:
        return df
    row = pd.DataFrame([np.where(df.iloc[-1].isna().to_numpy(), np.nan, 0.0)], index=pd.DatetimeIndex([t]), columns=df.columns)
    return pd.concat([df, row])


def _assemble(spec, rets, fx, div, rets_kr, div_kr, etf_book, score_sd, etf, stock, kdates, k_score, meta, *, need_etf, need_stock, extend=None):
    """읽은 자료(또는 날짜를 잘라 다시 만든 자료) → Bundle. k_score(t, fx) = 점수용 코스피200 일 수익표(전날 환율로 환산)."""
    from quant.lab.track import run as TR
    ext = (lambda x: x) if extend is None else (lambda x: _extend(x, extend))
    kcols = [c for c in rets_kr.columns if c not in rets.columns]
    us_cols = list(spec.etf_map)
    idx = rets_kr.index
    days = decision_days(idx)
    el_e = Elig(lambda d: [f"KE_{c}" for c in FE.etf_eligible(etf, d)] if etf else [], days)
    el_s = Elig(lambda d: [f"KS_{c}" for c in FE.stock_candidates(stock, d, KR.STOCK_TOP_N)] if stock else [], days)
    e_cols = sorted({c for d in days for c in el_e(d)})
    s_cols = sorted({c for d in days for c in el_s(d)})
    book_cols = [SPX, *us_cols, *kcols]
    book = etf_book[book_cols]
    sc_us = score_sd["rets"][[SPX, *us_cols]]
    div_out = div_kr.reindex(columns=book_cols) if len(div_kr.columns) else pd.DataFrame(0.0, index=idx, columns=book_cols)
    div_out = div_out.fillna(0.0)
    tradable, closes, delist = None, None, {}
    buy = pd.DataFrame(True, index=idx, columns=[*kcols])
    sell = buy.copy()
    for k in kcols:
        buy[k] = sell[k] = k_open(idx, kdates)
    e_al = s_al = None
    if e_cols:
        codes = [c[3:] for c in e_cols]
        e_al = TR.align_kr_returns(ext(etf["ret"][codes]), idx)
        e_al.columns = e_cols
        kd = TR.align_kr_dividends(ext(etf["div"][codes].fillna(0.0)), idx)
        kd.columns = e_cols
        div_out = div_out.join(kd)
        book = book.join(e_al)
        eb = pd.DataFrame(etf["buy_ok"][codes].to_numpy(), index=etf["buy_ok"].index, columns=e_cols).reindex(idx).fillna(False).astype(bool)
        es = pd.DataFrame(etf["sell_ok"][codes].to_numpy(), index=etf["sell_ok"].index, columns=e_cols).reindex(idx).fillna(False).astype(bool)
        buy, sell = buy.join(eb), sell.join(es)
    if s_cols:
        p = stock["panel"]
        codes = [c[3:] for c in s_cols]
        s_al = TR.align_kr_returns(ext(stock["ret"][codes]), idx)
        s_al.columns = s_cols
        book = book.join(s_al)
        sb, ss = _stock_flags(p, codes)
        sb, ss = (pd.DataFrame(t.to_numpy(), index=t.index, columns=s_cols).reindex(idx).fillna(False).astype(bool) for t in (sb, ss))
        buy, sell = buy.join(sb), sell.join(ss)
        closes = pd.DataFrame(p.close[codes].to_numpy(), index=p.dates, columns=s_cols)
        dm = delist_map(p, codes)
        delist = {c: dm[code] for c, code in zip(s_cols, codes) if dm[code] is not None}
    book_cols_all = list(book.columns)

    def make_tab(t=None, fx_=None):
        """원화 점수 표. 미국 자산의 환율 변화와 2010 전 코스피200 이음의 환율은 모두 전날 환율(lag=1). t를 주면 그날까지의 줄, fx_를 주면 그 환율로 다시 만든다."""
        f, u = (fx if fx_ is None else fx_), sc_us
        ks = TR.align_kr_returns(ext(k_score(None, fx_)), idx)[kcols] if kcols else None
        parts = [x for x in (ks, e_al, s_al) if x is not None]
        k = pd.concat(parts, axis=1) if parts else None
        if t is not None:
            t = pd.Timestamp(t)
            f, u, k = f.loc[:t], u.loc[:t], (k.loc[:t] if k is not None else None)
        return FE.krw_table(u, f, k, lag=1)[book_cols_all]
    tab = make_tab()
    kinds = {SPX: "spx", **{c: "us_etf" for c in us_cols}, **{c: "kr_etf" for c in [*kcols, *e_cols]}, **{c: "kr_stock" for c in s_cols}}
    labels = {SPX: "SPX", **{c: t for c, t in spec.etf_map.items()}}
    return Bundle(book=book, fx=fx, div=div_out.reindex(columns=book.columns).fillna(0.0), tab=tab, make_tab=make_tab, kinds=kinds, us_cols=us_cols,
                  k_col=(kcols[0] if kcols else None), elig_etf=el_e, elig_stock=el_s, tradable={"buy": buy, "sell": sell} if len(buy.columns) else None,
                  x=score_sd.get("x"), delist=delist, closes=closes, labels=labels, dv=TR._data_version(meta), raw={"etf": etf, "stock": stock}, elig_from=elig_from_raw)


def build_bundle(conn, store, spec, *, need_etf: bool = True, need_stock: bool = False):
    """→ (Bundle|None, 미국 쪽 못 읽은 목록, 한국 쪽 못 읽은 목록). 목록이 하나라도 있으면 자료 대기(잠그지 않음).
    Bundle.cut_build(t)는 입력(미국 수익·환율·BE/ME, 코스피200 입력, 한국 ETF·주식 원자료)을 t까지만 남겨 같은 방법으로 다시 만든 묶음이다(관문의 날짜 잘라 비교)."""
    from quant.lab.track import run as TR
    rets, fx, div, meta, missing, extra = TR._load(conn, store, spec)
    if missing:
        return None, list(missing), []
    cut = _cut_calendar(rets, fx, div)
    if cut is None:
        return None, ["원/달러 환율(시작 뒤 빈 날)"], []
    rets, fx, div = cut
    raw = {}
    real = spec.kr_load is KR.kr_load                           # 실제 읽기면 점수용 코스피200(전날 환율)을 같은 입력에서 다시 만든다
    inp = KR.KInputs(conn, store) if real else None

    def capture(c, s):
        got = KR.kr_load(c, s, inp=inp) if real else spec.kr_load(c, s)
        raw["k"], raw["kd"] = got[0], got[1]
        return got
    rets_kr, div_kr, kr_missing = TR._join_korea(_dc.replace(spec, kr_load=capture), conn, store, rets, div)
    if kr_missing:
        return None, [], list(kr_missing)
    etf_book, etf_cols = TR._etf_rets(spec, rets_kr)
    sd = {"rets": rets_kr, "fx": fx, "div": div_kr, **extra}
    score_sd = TR._etf_score_data(spec, rets_kr, sd)
    if etf_book is None or score_sd is None:
        return None, ["미국 ETF 표(값 없음)"], []
    etf, stock, kbad, etf_src, stock_src = {}, {}, [], None, None
    if need_etf:
        etf_src, b = KR.kr_etf_read(store)
        if b:
            kbad += b
        else:
            etf, b = KR.kr_etf_make(etf_src)
            kbad += b
    if need_stock:
        stock_src, b = KR.kr_stock_read(conn, store)
        if b:
            kbad += b
        else:
            stock = KR.kr_stock_make(stock_src)
    if kbad:
        return None, [], kbad

    def k_score(t=None, fx_=None):
        """점수용 코스피200 일 수익표: 실제 읽기는 2010 전 EWY 이음의 환산에 전날 환율(kr_make fx_lag=1)."""
        if not real:
            return raw["k"] if t is None else raw["k"].loc[:t]
        got = KR.kr_make(inp, fx_lag=1, t=t, fx=fx_, seam=False)
        if got[2] or not len(got[0].columns):
            raise ValueError("코스피200 점수 표를 만들 수 없음")
        return got[0]
    has_k = any(c not in rets.columns for c in rets_kr.columns)
    if has_k:
        try:
            k_score()
        except Exception as e:  # noqa: BLE001
            return None, [], [f"한국 K 점수 표 못 만듦({type(e).__name__})"]
    kdates = raw["k"].index if raw.get("k") is not None and len(raw["k"]) else None
    bundle = _assemble(spec, rets, fx, div, rets_kr, div_kr, etf_book, score_sd, etf, stock, kdates, k_score, meta, need_etf=need_etf, need_stock=need_stock)

    def cut_build(t):
        """결정 날 t까지의 입력만으로 다시 만든 묶음(누수 관문용). 한국 입력이 t 전 마지막 한국 거래일에서 끝나도 미국 날 t까지는 한국 휴장(수익 0)으로 잇는다."""
        t = pd.Timestamp(t)
        r, f, dv = rets.loc[:t], fx.loc[:t], div.loc[:t]
        if real:
            kb, kdv, bad = KR.kr_make(inp, fx_lag=0, t=t, seam=False)
            if bad:
                raise ValueError("잘린 코스피200 표를 만들 수 없음")
        else:
            kb, kdv = raw["k"].loc[:t], raw["kd"].loc[:t]
        al = TR.align_kr_returns(_extend(kb, t), r.index)
        kd = TR.align_kr_dividends(_extend(kdv[list(kb.columns)], t), r.index)
        rk = r.join(al)
        dk = dv.join(kd) if len(dv.columns) else kd
        sd2 = {"rets": rk, "fx": f, "div": dk, **cut_tables(extra, t)}
        eb, _ = TR._etf_rets(spec, rk)
        ssd = TR._etf_score_data(spec, rk, sd2)
        e2, s2 = {}, {}
        if need_etf and etf:
            e2, bad = KR.kr_etf_make(KR._upto(etf_src, t))
            if bad:
                raise ValueError("잘린 한국 ETF 표를 만들 수 없음")
        if need_stock and stock:
            s2 = KR.kr_stock_make(stock_src[stock_src["date"] <= t])
        kd2 = kb.index if len(kb) else None
        ks = KR.kr_make(inp, fx_lag=1, t=t, seam=False)[0] if real else kb

        def k_cut(tt=None, fx_=None):
            return ks if fx_ is None or not real else KR.kr_make(inp, fx_lag=1, t=t, fx=fx_, seam=False)[0]
        out = _assemble(spec, r, f, dv, rk, dk, eb, ssd, e2, s2, kd2, k_cut, meta,
                        need_etf=need_etf, need_stock=need_stock, extend=t)
        return _dc.replace(out, cut_build=cut_build)
    return _dc.replace(bundle, cut_build=cut_build), [], []


# ---------------------------------------------------------------- 잠그기 전 점검

def window_gaps(index) -> list[str]:
    """필요한 20개(시작 해) 구간 중 장부가 조용히 빼는 구간 수 → ['구간 k개 잘림(날짜 모자람)'](없으면 [])."""
    k = sum(1 for y in W3.start_years("oos_mix", R.MIX_FIRST_YEAR) if not B.window_bounds(index, [y], us_calendar=True))
    return [f"구간 {k}개 잘림(날짜 모자람)"] if k else []


def pre_lock_gaps(bundle: Bundle) -> tuple[list[str], list[str]]:
    """잠그기 전 점검 → (미국 쪽 목록, 한국 쪽 목록). SPX·미국 ETF의 빈 날(상장 뒤), 잘린 구간, 코스피200의 빈 날. 이름은 미국 티커·건수만."""
    from quant.lab.track import run as TR
    us = TR.data_gaps(bundle.book, {c: bundle.labels.get(c, c) for c in (SPX, *bundle.us_cols)}, R.MIX_FIRST_YEAR, "oos_mix") + window_gaps(bundle.book.index)
    kr = TR.data_gaps(bundle.book, {bundle.k_col: bundle.k_col}, R.MIX_FIRST_YEAR, "oos_mix") if bundle.k_col else []
    return list(dict.fromkeys(us)), [f"한국 {g}" for g in dict.fromkeys(kr)]
