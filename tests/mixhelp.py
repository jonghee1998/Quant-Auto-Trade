"""통합 바구니(#701) 시험 도우미: 합성 시세·가짜 종목·가짜 저장소/연결. 인터넷·DB 없음(종목 이름·코드는 모두 가짜)."""
import dataclasses as dc
import json
from datetime import date

import numpy as np
import pandas as pd

from quant import market_calendar as mc
from quant.lab.track import feats as FE
from quant.lab.track import mixdata as MD
from quant.lab.track import rules as R

IDX = pd.DatetimeIndex(mc.us_sessions(date(2001, 1, 1), date(2006, 12, 31)))     # 실제 미국 거래일 달력(구간 끝 점검이 달력과 비교한다)
YEARS = [2003, 2004]                                                             # 시험은 구간 2개만(2003~2005, 2004~2006)
US = ["UA", "UB", "UC"]


def ts(s):
    return pd.Timestamp(s)


def make_bundle(*, seed=1, n_ke=0, n_ks=0, ke_from="2004-01-02", ks_from="2004-01-02", k=True, us_drift=(0.0002, 0.0003, 0.0004), k_drift=0.0004,
                ke_drift=0.0005, ks_drift=0.0006, vol=0.01, tradable=None, closes=False, delist=None, ks_elig_from=None, end=None, x=None, flat=False,
                ks_drifts=None):
    IDX = globals()["IDX"] if end is None else globals()["IDX"][globals()["IDX"] <= ts(end)]
    rng = np.random.default_rng(seed)
    n = len(IDX)

    def col(drift, v=vol):
        s = pd.Series(rng.normal(drift, v, n), index=IDX)
        return s * 0.0 if flat else s                                     # flat=True: 모든 수익 0(손 계산용)
    cols = {"SPX": col(0.0003, 0.008)}
    for c, dr in zip(US, us_drift):
        cols[c] = col(dr)
    kr = {}
    if k:
        kr["K"] = col(k_drift)
    for i in range(n_ke):
        s = col(ke_drift)
        s[IDX < ts(ke_from)] = np.nan
        kr[f"KE_{i}"] = s
    for i in range(n_ks):
        s = col(ks_drift if ks_drifts is None else ks_drifts[i % len(ks_drifts)])
        s[IDX < ts(ks_from)] = np.nan
        kr[f"KS_{i}"] = s
    book = pd.DataFrame({**cols, **kr})
    fx = pd.Series(1300.0, index=IDX)
    def make_tab(t=None, fx_=None):
        f, u, k = (fx if fx_ is None else fx_), book[["SPX", *US]], (book[list(kr)] if kr else None)
        if t is not None:
            f, u, k = f.loc[:ts(t)], u.loc[:ts(t)], (k.loc[:ts(t)] if k is not None else None)
        return FE.krw_table(u, f, k, lag=1)[list(book.columns)]
    tab = make_tab()
    ke = [c for c in book.columns if c.startswith("KE_")]
    ks = [c for c in book.columns if c.startswith("KS_")]
    fin = lambda d, c: bool(np.isfinite(book.at[d, c])) if d in book.index else False  # noqa: E731
    el_e = MD.Elig(lambda d: [c for c in ke if fin(d, c)])
    el_s = MD.Elig(lambda d: [c for c in ks if fin(d, c) and (ks_elig_from is None or d >= ts(ks_elig_from))])
    raw = {"etf": {"ret": book[ke].copy(), "dates": IDX} if ke else {}, "stock": {"ret": book[ks].copy(), "dates": IDX} if ks else {}}

    def elig_from(r):
        """원자료(수익표)에서 자격을 기억 없이 다시 계산 — el_e·el_s와 같은 규칙."""
        def pick(grp, cols, floor):
            fr = (r.get(grp) or {}).get("ret")
            return lambda d: [c for c in cols if fr is not None and d in fr.index and bool(np.isfinite(fr.at[d, c])) and (floor is None or d >= floor)]
        return pick("etf", ke, None), pick("stock", ks, None if ks_elig_from is None else ts(ks_elig_from))
    kinds = {"SPX": "spx", **{c: "us_etf" for c in US}, **{c: "kr_etf" for c in ["K", *ke] if c in book.columns}, **{c: "kr_stock" for c in ks}}
    cl = pd.DataFrame(50_000.0, index=IDX, columns=ks) if closes and ks else None
    if cl is not None:
        cl.iloc[:, 0] = 900_000.0                                         # 첫 주식만 칸 크기(50만 원)보다 비쌈
    b = MD.Bundle(book=book, fx=fx, div=pd.DataFrame(0.0, index=IDX, columns=book.columns), tab=tab, make_tab=make_tab, kinds=kinds, us_cols=list(US),
                  k_col="K" if k else None, elig_etf=el_e, elig_stock=el_s, tradable=tradable, delist=delist or {}, closes=cl, x=x,
                  labels={"SPX": "SPX", **{c: c for c in US}}, dv="가짜자료", raw=raw, elig_from=elig_from)

    def cut_build(t):
        """t까지의 자료만 남겨 처음부터 다시 만든 묶음(가짜 자료는 표를 자르고 자격·점수 표를 다시 만든다)."""
        t = ts(t)
        raw_t = MD.cut_tables(raw, t)
        fe, fs = elig_from(raw_t)
        return dc.replace(b, book=book.loc[:t], fx=fx.loc[:t], div=b.div.loc[:t], tab=make_tab(t), x=MD.cut_tables(x, t), closes=MD.cut_tables(cl, t),
                          tradable=MD.cut_tables(tradable, t), delist={c: v for c, v in (delist or {}).items() if v < t}, raw=raw_t,
                          elig_etf=MD.Elig(fe), elig_stock=MD.Elig(fs))
    return dc.replace(b, cut_build=cut_build)


class FakeStore:
    def __init__(self, gate_ids=(), code="CODE"):
        self.puts, self.gate_ids, self.code = {}, tuple(gate_ids), code

    def get_json(self, key, default=None):
        if key == "lab/track/gates.json":
            from quant.lab.track import cutcheck as CC
            return {"sha": self.code, "tests": {i: {"pass": True, "cut": {"ok": True, "ver": CC.VERSION}} for i in self.gate_ids}}
        return self.puts.get(key, default)

    def put_json(self, key, obj):
        self.puts[key] = obj


class FakeCur:
    def __init__(self, db):
        self.db, self.rows = db, []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        s = " ".join(sql.split())
        if s.startswith("insert into experiments"):
            self.db.rows.append({"strategy": params[0], "params": json.loads(params[2]), "period": params[3], "metrics": json.loads(params[6]), "final": params[7]})
        elif s.startswith("select distinct strategy"):
            pre = params[0][:-1].replace("!_", "_")
            self.rows = [(x,) for x in sorted({r["strategy"] for r in self.db.rows if r["strategy"].startswith(pre)})]
        elif "count(*)" in s:
            self.rows = [(sum(1 for r in self.db.rows if not r["final"] and not r["strategy"].endswith("_LOCK")),)]
        else:
            raise AssertionError(f"모르는 SQL: {s[:40]}")

    def fetchall(self):
        return list(self.rows)

    def fetchone(self):
        return self.rows[0]


class FakeConn:
    def __init__(self):
        self.rows = []

    def cursor(self):
        return FakeCur(self)

    def commit(self):
        pass

    def locks(self):
        return [r["strategy"] for r in self.rows if r["strategy"].endswith("_LOCK")]

    def lines(self):
        return [r for r in self.rows if not r["strategy"].endswith("_LOCK")]
