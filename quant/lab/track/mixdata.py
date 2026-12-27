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
    elig_from: Callable | None = None            # 원자료 → (한국 ETF 자격 함수, 한국 주식 후보 함수), 기억 없이 다시 계산(관문의 흔들기용)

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


def build_bundle(conn, store, spec, *, need_etf: bool = True, need_stock: bool = False):
    """→ (Bundle|None, 미국 쪽 못 읽은 목록, 한국 쪽 못 읽은 목록). 목록이 하나라도 있으면 자료 대기(잠그지 않음)."""
    from quant.lab.track import run as TR
    rets, fx, div, meta, missing, extra = TR._load(conn, store, spec)
    if missing:
        return None, list(missing), []
    cut = _cut_calendar(rets, fx, div)
    if cut is None:
        return None, ["원/달러 환율(시작 뒤 빈 날)"], []
    rets, fx, div = cut
    raw = {}

    def capture(c, s):
        got = spec.kr_load(c, s)
        raw["k"] = got[0]
        return got
    rets_kr, div_kr, kr_missing = TR._join_korea(_dc.replace(spec, kr_load=capture), conn, store, rets, div)
    if kr_missing:
        return None, [], list(kr_missing)
    etf_book, etf_cols = TR._etf_rets(spec, rets_kr)
    sd = {"rets": rets_kr, "fx": fx, "div": div_kr, **extra}
    score_sd = TR._etf_score_data(spec, rets_kr, sd)
    if etf_book is None or score_sd is None:
        return None, ["미국 ETF 표(값 없음)"], []
    etf, stock, kbad = {}, {}, []
    if need_etf:
        etf, b = KR.kr_etf_load(conn, store)
        kbad += b
    if need_stock:
        stock, b = KR.kr_stock_load(conn, store)
        kbad += b
    if kbad:
        return None, [], kbad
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
    kr_parts = [score_sd["rets"][kcols]]
    div_out = div_kr.reindex(columns=book_cols) if len(div_kr.columns) else pd.DataFrame(0.0, index=idx, columns=book_cols)
    div_out = div_out.fillna(0.0)
    tradable, closes, delist = None, None, {}
    kdates = raw.get("k").index if raw.get("k") is not None and len(raw.get("k")) else None
    buy = pd.DataFrame(True, index=idx, columns=[*kcols])
    sell = buy.copy()
    for k in kcols:
        buy[k] = sell[k] = k_open(idx, kdates)
    if e_cols:
        codes = [c[3:] for c in e_cols]
        al = TR.align_kr_returns(etf["ret"][codes], idx)
        al.columns = e_cols
        kr_parts.append(al)
        kd = TR.align_kr_dividends(etf["div"][codes].fillna(0.0), idx)
        kd.columns = e_cols
        div_out = div_out.join(kd)
        book = book.join(al)
        eb = pd.DataFrame(etf["buy_ok"][codes].to_numpy(), index=etf["buy_ok"].index, columns=e_cols).reindex(idx).fillna(False).astype(bool)
        es = pd.DataFrame(etf["sell_ok"][codes].to_numpy(), index=etf["sell_ok"].index, columns=e_cols).reindex(idx).fillna(False).astype(bool)
        buy, sell = buy.join(eb), sell.join(es)
    if s_cols:
        p = stock["panel"]
        codes = [c[3:] for c in s_cols]
        al = TR.align_kr_returns(stock["ret"][codes], idx)
        al.columns = s_cols
        kr_parts.append(al)
        book = book.join(al)
        sb, ss = _stock_flags(p, codes)
        sb, ss = (pd.DataFrame(t.to_numpy(), index=t.index, columns=s_cols).reindex(idx).fillna(False).astype(bool) for t in (sb, ss))
        buy, sell = buy.join(sb), sell.join(ss)
        closes = pd.DataFrame(p.close[codes].to_numpy(), index=p.dates, columns=s_cols)
        dm = delist_map(p, codes)
        delist = {c: dm[code] for c, code in zip(s_cols, codes) if dm[code] is not None}
    if e_cols or s_cols or kcols:
        tab = FE.krw_table(sc_us, fx, pd.concat(kr_parts, axis=1))
    else:
        tab = FE.krw_table(sc_us, fx)
    kinds = {SPX: "spx", **{c: "us_etf" for c in us_cols}, **{c: "kr_etf" for c in [*kcols, *e_cols]}, **{c: "kr_stock" for c in s_cols}}
    labels = {SPX: "SPX", **{c: t for c, t in spec.etf_map.items()}}
    return Bundle(book=book, fx=fx, div=div_out.reindex(columns=book.columns).fillna(0.0), tab=tab[list(book.columns)], kinds=kinds, us_cols=us_cols,
                  k_col=(kcols[0] if kcols else None), elig_etf=el_e, elig_stock=el_s, tradable={"buy": buy, "sell": sell} if len(buy.columns) else None,
                  x=score_sd.get("x"), delist=delist, closes=closes, labels=labels, dv=TR._data_version(meta), raw={"etf": etf, "stock": stock}, elig_from=elig_from_raw), [], []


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
