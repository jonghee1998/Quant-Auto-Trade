"""한국 8차(설계 #229) 종목 특성과 '칸 맞춘 맞수'. 주문 코드 없음.

- 이익수익률 = 최근 4분기 영업이익 합 ÷ d−1 종가 시가총액. 4분기 값은 d(체결일)보다 **먼저 접수된 원본** 분기 줄로만(4분기 = 1년 − 3분기 누적,
  `panel.add_q4`가 두 보고서가 다 접수된 뒤에만 만든 줄). 출처 이음새는 `events.SEAM`(그 전 접수 XBRL, 그 뒤 접수 API).
- 칸 경계는 d−1 후보로만 정한다(구간 전체 분포를 쓰지 않는다). 크기 = d−1 시총, 6-1개월 수익 = d−127 → d−22 거래일 종가.
- 맞수 = 같은 칸의 다른 후보(d−1 기준) 가운데 자신과, d−20~d−1에 좋은 사건 신호가 있던 종목을 뺀 것. 10개 미만이면 크기 칸으로 내려간다.
- 슬롯 수 K는 사건표만으로 정한다(수익 열을 보지 않는다).
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from . import events as V
from . import panel as P

MIN_PEERS = 10
EXCL_DAYS = 20
SCHEMES = {"cell": (5, 5, 0), "size": (5, 0, 0), "ey": (0, 5, 0), "mom3": (3, 3, 3), "cell3": (3, 3, 0)}   # (크기 칸, 이익수익률 칸, 6-1개월 칸)


def quarter_table(fund_x: pd.DataFrame, fund_a: pd.DataFrame, seam: pd.Timestamp = V.SEAM) -> pd.DataFrame:
    """영업이익 3개월 줄(원본) — seam 전 접수는 XBRL, seam부터 접수는 API. 같은 (종목, 기간)은 먼저 접수된 줄."""
    parts = [V._quarters(fund_x[fund_x["filed_date"] < seam], "op_income"), V._quarters(fund_a[fund_a["filed_date"] >= seam], "op_income")]
    q = pd.concat([x for x in parts if len(x)], ignore_index=True) if any(len(x) for x in parts) else parts[0]
    return q.sort_values(["code", "period_end", "filed_date"]).drop_duplicates(["code", "period_end"], keep="first")


def ttm_matrix(q: pd.DataFrame, p: P.Panel) -> np.ndarray:
    """(날 × 종목) 최근 4분기 영업이익 합. i일 값은 dates[i]보다 **먼저** 접수된 줄만 쓴다(접수일 다음 거래일부터 보인다).
    최근 4분기가 3개월 간격으로 이어지지 않으면 NaN(모름)."""
    n, m = len(p.dates), len(p.codes)
    out = np.full((n, m), np.nan)
    ci = {c: k for k, c in enumerate(p.codes.astype(str))}
    dates = p.dates.values
    for code, g in q.groupby("code"):
        j = ci.get(str(code))
        if j is None:
            continue
        g = g.sort_values("filed_date")
        known: dict = {}
        for fd, pe, v in zip(g["filed_date"], g["period_end"], g["value"]):
            known.setdefault(pe, v)
            last = sorted(known)[-4:]
            ok = len(last) == 4 and all(80 <= (b - a).days <= 100 for a, b in zip(last, last[1:]))
            i = int(np.searchsorted(dates, np.datetime64(fd), side="right"))
            if i < n:
                out[i, j] = sum(known[x] for x in last) if ok else np.inf      # inf = '그때부터 모름'(아래에서 NaN으로)
    df = pd.DataFrame(out).ffill()
    a = df.to_numpy()
    a[np.isinf(a)] = np.nan
    return a


def _qcut(x: np.ndarray, ref: np.ndarray, k: int) -> np.ndarray:
    """ref(후보)의 k분위 경계로 x를 0..k-1 칸에. x가 NaN이면 −1."""
    ref = ref[np.isfinite(ref)]
    out = np.full(len(x), -1, dtype=int)
    if k <= 0 or len(ref) < k:
        return out if k > 0 else np.zeros(len(x), dtype=int)
    cuts = np.quantile(ref, np.linspace(0, 1, k + 1)[1:-1])
    f = np.isfinite(x)
    out[f] = np.searchsorted(cuts, x[f], side="right")
    return out


class Cells:
    """날마다 칸 번호를 만든다. i_prev = d−1(경계·크기·이익수익률), 6-1개월 = d−127 → d−22."""

    def __init__(self, mask_fn, mcap: np.ndarray, A: np.ndarray, ttm: np.ndarray):
        self.mask_fn, self.mcap, self.A, self.ttm = mask_fn, mcap, A, ttm
        self._c: dict = {}

    def day(self, d: int, scheme: str = "cell") -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """→ (후보 번호, 모든 종목의 칸 열쇠(정수, −1 포함 묶음), 크기 칸만의 열쇠)."""
        key = (d, scheme)
        if key in self._c:
            return self._c[key]
        i = d - 1
        u = np.flatnonzero(self.mask_fn(i))
        ks, ke, km = SCHEMES[scheme]
        mc = self.mcap[i]
        with np.errstate(invalid="ignore", divide="ignore"):
            ey = self.ttm[i] / mc
            mom = self.A[d - 22] / self.A[d - 127] - 1 if d - 127 >= 0 else np.full(len(mc), np.nan)
        s = _qcut(mc.astype(float), mc[u].astype(float), ks) if ks else np.zeros(len(mc), dtype=int)
        e = _qcut(ey, ey[u], ke) if ke else np.zeros(len(mc), dtype=int)
        m = _qcut(mom, mom[u], km) if km else np.zeros(len(mc), dtype=int)
        full = (s + 1) * 10000 + (e + 1) * 100 + (m + 1)
        size_only = (s + 1) * 10000
        self._c[key] = (u, full, size_only)
        return self._c[key]


class Peers:
    """맞수 찾기(자신·최근 좋은 사건 종목 제외, 10개 미만이면 크기 칸으로)."""

    def __init__(self, cells: Cells, good_sig: pd.DataFrame, scheme: str = "cell", excl_days: int = EXCL_DAYS, fallback: bool = True):
        self.cells, self.scheme, self.excl_days, self.allow_fallback = cells, scheme, excl_days, fallback
        sig = good_sig[["ci", "sig_i"]].astype(int).to_numpy()
        self._sig = sig[np.argsort(sig[:, 1])] if len(sig) else np.zeros((0, 2), dtype=int)
        self.fallback = 0
        self.calls = 0
        self.sizes: list[int] = []
        self._cache: dict = {}

    def recent(self, d: int) -> set:
        lo, hi = np.searchsorted(self._sig[:, 1], d - self.excl_days, "left"), np.searchsorted(self._sig[:, 1], d - 1, "right")
        return set(self._sig[lo:hi, 0].tolist())

    def __call__(self, ci: int, d: int) -> np.ndarray:
        k = (ci, d)
        if k in self._cache:
            return self._cache[k]
        u, full, size_only = self.cells.day(d, self.scheme)
        bad = self.recent(d) | {ci}
        cand = u[full[u] == full[ci]]
        cand = cand[~np.isin(cand, list(bad))]
        self.calls += 1
        if len(cand) < MIN_PEERS and self.allow_fallback:
            self.fallback += 1
            cand = u[size_only[u] == size_only[ci]]
            cand = cand[~np.isin(cand, list(bad))]
        self.sizes.append(len(cand))
        self._cache[k] = cand
        return cand


def slot_rule(good: pd.DataFrame, start_i: int, end_i: int, hold: int = 20, lag: int = 1, lo: int = 40, hi: int = 200) -> dict:
    """K = 거래일마다 '보유 창(20거래일) 안의 좋은 사건 수'의 95% 분위를 10 단위로 올림, [40, 200]. 수익 열은 보지 않는다."""
    e = (good["sig_i"].astype(int) + lag).to_numpy()
    cnt = np.zeros(end_i - start_i + 1)
    for x in e:
        a, b = max(x, start_i), min(x + hold - 1, end_i)
        if a <= b:
            cnt[a - start_i:b - start_i + 1] += 1
    q95 = float(np.quantile(cnt, 0.95)) if len(cnt) else 0.0
    k = int(min(max(math.ceil(q95 / 10) * 10, lo), hi))
    return {"K": k, "중앙값": float(np.median(cnt)) if len(cnt) else 0.0, "95% 분위": q95, "최대": float(cnt.max()) if len(cnt) else 0.0}
