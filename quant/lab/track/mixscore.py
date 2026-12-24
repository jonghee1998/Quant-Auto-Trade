"""통합 바구니(#701) 점수: 원화 기준 m·r(원화 수익 − 원화 S&P), 시장 관문, 코스피200 가치 순위 0.5, 무작위 점수 맞수.

점수는 결정일 d까지의 값만 쓴다(feats.Panel). 후보 목록(자격)은 전략·고루 들기·무작위 맞수가 같은 함수(cands)로 정한다.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from quant.lab.track import feats as FE
from quant.lab.track import rules as R

SPX = R.SPX
SEED = 701              # 무작위 점수 맞수 씨앗(고정)
N_RANDOM = 200          # 무작위 점수 맞수 개수
K_V_RANK = 0.5        # 코스피200은 가치(v)가 없음 → 가운데 순위


def _fin(x) -> bool:
    return x is not None and isinstance(x, (int, float, np.floating)) and math.isfinite(float(x))


class Scorer:
    def __init__(self, bundle, var, knobs: dict):
        self.b, self.v = bundle, var
        self.mom, self.trend = int(knobs.get("mom_m", 11)), int(knobs.get("trend_m", 10))
        self.w_val = float(knobs.get("w_val", 1 / 3))
        cols = [c for c in bundle.tab.columns if c != SPX]
        self.p = FE.panel_for({"rets": bundle.tab, "x": bundle.x}, cols, self.mom, self.trend)
        self._cands: dict = {}

    # ---- 후보(자격) 목록: SPX 제외, 점수 문턱 없음, 결정일까지의 값만
    def _names(self, d):
        v, b = self.v, self.b
        etf = list(b.us_cols)
        if v.kr_etf in ("k", "all") and b.k_col:
            etf.append(b.k_col)
        if v.kr_etf == "all":
            etf += b.elig_etf(d)
        stock = list(b.elig_stock(d)) if v.stock else []
        return etf, stock

    def _row(self, name, i):
        return self.p.f[name].iloc[i]

    def cands(self, d) -> dict:
        """{'etf': [...], 'stock': [...]} — 그날 점수를 낼 수 있고(m·r 유한, 점수에 v를 쓰면 v도 유한; 코스피200은 v 없음 허용) 장부에 그날 수익이 있는 후보."""
        k = pd.Timestamp(d)
        if k in self._cands:
            return self._cands[k]
        i = self.p.pos(k)
        etf, stock = self._names(k)
        out = {"etf": [], "stock": []}
        if i >= 0:
            m, r, v = self._row("m", i), self._row("r", i), self._row("v", i)
            book_row = self.b.book.loc[k] if k in self.b.book.index else None
            for sleeve, names in (("etf", etf), ("stock", stock)):
                for c in names:
                    if not (_fin(m.get(c)) and _fin(r.get(c))):
                        continue
                    if self.v.score == "r1" and c != self.b.k_col and not _fin(v.get(c)):
                        continue
                    if book_row is None or not _fin(book_row.get(c)):
                        continue
                    out[sleeve].append(c)
        self._cands[k] = out
        return out

    def _scores(self, names, d) -> pd.Series:
        """names + SPX의 점수(순위는 이 후보들끼리 + SPX). SPX는 m=r=0(원화 S&P 대비), 가치도 0."""
        i = self.p.pos(d)
        idx = [*names, SPX]
        rm = self._row("m", i).reindex(idx).rank(pct=True)
        rr = self._row("r", i).reindex(idx).rank(pct=True)
        if self.v.score == "r1":
            rv = self._row("v", i).reindex(idx).rank(pct=True)
            if self.b.k_col in idx:
                rv[self.b.k_col] = K_V_RANK             # 코스피200은 가치 없음 → 가운데 순위
            return self.w_val * rv + (1.0 - self.w_val) / 2.0 * (rm + rr)
        return (rm + rr) / 2.0

    def parts(self, d) -> dict:
        """원점수: {'etf': {열: 점수}, 'spx': SPX 점수, 'stock': {열: 점수}, 'spx_stock': 주식끼리 순위의 SPX 점수}."""
        c = self.cands(d)
        e = self._scores(c["etf"], d)
        out = {"etf": {a: float(e[a]) for a in c["etf"] if _fin(e[a])}, "spx": float(e[SPX]), "stock": {}, "spx_stock": None}
        if self.v.stock:
            s = self._scores(c["stock"], d)
            out["stock"] = {a: float(s[a]) for a in c["stock"] if _fin(s[a])}
            out["spx_stock"] = float(s[SPX])
        return out

    def gate_open(self, parts) -> bool:
        """시장 관문: 그 결정일 코스피200 점수가 SPX보다 높을 때만 한국 주식을 후보로. 코스피200 점수를 모르면 닫힘."""
        if not self.v.gate:
            return True
        k = parts["etf"].get(self.b.k_col)
        return _fin(k) and k > parts["spx"]

    def decide(self, d) -> dict:
        """run_window용 점수 {자산: 점수}. 주식은 주식끼리 순위가 SPX 순위보다 높은 것만 SPX 점수보다 높게(2.0 + 점수) 내보낸다."""
        p = self.parts(d)
        out = {SPX: p["spx"], **p["etf"]}
        if self.v.stock and self.gate_open(p):
            for a, s in p["stock"].items():
                if s > p["spx_stock"]:
                    out[a] = 2.0 + s
        return out

    def random_decide(self, k: int):
        """무작위 점수 맞수 k번: 결정일 자격 후보 전체(점수 문턱 전)와 SPX에 고른 무작위 점수를 주고, 주식은 전략과 같은 규칙(주식 SPX 점수보다 높은 것만)."""
        def decide(d):
            c = self.cands(d)
            ts = pd.Timestamp(d)
            rng = np.random.default_rng([SEED, int(k), ts.year * 10000 + ts.month * 100 + ts.day])
            out = {SPX: float(rng.random())}
            for a in sorted(c["etf"]):
                out[a] = float(rng.random())
            if self.v.stock:
                spx_s = float(rng.random())
                for a in sorted(c["stock"]):
                    u = float(rng.random())
                    if u > spx_s:
                        out[a] = 2.0 + u
            return out
        return decide
