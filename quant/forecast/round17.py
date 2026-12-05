"""17차(Fable 설계 #335) — ETF 좌수(설정·환매)라는 새 정보. lab-kr `ids=R17_GATES`·`R17`·`R17C`.

질문: ① 미국 업종 ETF 가운데 돈이 빠진(좌수가 준) 업종을 들면 비용 뒤 SPY보다 나은가(F 가족, 조건부 ML M — 함께 'FM' 가족),
② 레버리지 2배 ETF에 돈이 몰리고 인버스 2배에서 빠진 달(투기 심리 상위 1/3) 다음에 원화 현금으로 비키면 S&P500 원화 보유보다 나은가(T1).

- 자료: 좌수·NAV·순자산은 R2 `us/etf_shares/`(SSGA 엑셀·ProShares CSV, `quant/ingest/etf_shares.py`), 가격(배당 포함 수정 종가)·종가·거래량은
  DB `prices_daily`(업종 SPDR·SPY 등 수집 목록)와 R2 `us/etf_shares/px/`(M 학습 패널 나머지 — Tiingo 한 번), 원/달러·한국 3개월 금리
  (처음 발표 값)·미국 3개월 국채는 DB. 국내 실행 점검(S2)은 R2 `kr/etf_all/`의 이름·상장·거래대금·NAV(가격 수익은 안 봄).
- 봉인: 모든 읽기를 2025-06-30에서 자른다(FG4가 0줄 확인). F·M 발견은 2018-12-31에서 한 번 더 자른다(확인 구간 2019-01~2025-06 보호).
  T1은 구간을 나누지 않는다(설계: 자료 18년 — 대신 '2020-01~2025-06만 따로 사슬 > 0' 관문).
- 설정 = ln(좌수 t ÷ 좌수 t−L). 좌수와 M의 가격 특성은 결정일 T의 2거래일 전(T−2) 값까지만. 달 마지막 미국 거래일 T에 정하고 T+1 종가 체결.
- 분할·병합: NAV가 하루에 1.8배 이상(1/1.8 이하) 움직이고 좌수가 반대로 움직인 날을 흔한 분할 비율로 고친다(앞쪽을 뒤 단위로).
  못 고친 날을 지나는 설정은 비운다 → 그 달 신호 없음(보유 그대로).
- 평가: 매달 시작 1년 구간. 칸은 구간마다 편도 비용(`start_cost`: F·M 0.15%, T1 0.05%), 기준(SPY·U)도 시작 비용 0.05%. 사슬·이긴 비율·
  DSR(시도 수 = 이 라운드에서 실제로 잰 칸 수, `multitest.dsr_cells`). F·M은 달러로 판정(원화 판은 보고), T1은 원화로 판정(달러 판은 보고).
- 잰 칸만 N에 넣는다(S0·S1·S2로 빠진 칸, 조건을 못 넘은 조건부 칸은 수익을 보지 않는다). 누적 시도 672 + 잰 칸.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import time
from dataclasses import dataclass, field, replace

import numpy as np
import pandas as pd

from quant.lab import multitest as MT
from quant.lab import windows as W

from . import round10 as R10
from . import round11 as R11
from . import round13 as R13

PLAN_ISSUE = 335
PREV_TRIALS = 672
KEY = "R17"
PERIOD = "dev"
SEAL = pd.Timestamp("2025-07-01")
LAST = pd.Timestamp("2025-06-30")
DISC_END = pd.Timestamp("2018-12-31")
CONF_FIRST = pd.Timestamp("2019-01-01")
POST_FIRST = pd.Timestamp("2020-01-01")
PAPER = (pd.Timestamp("2007-01-01"), pd.Timestamp("2016-12-31"))      # Brown·Davies·Ringgenberg(2021) 표본(보고만)
CRISIS = (pd.Timestamp("2008-09-01"), pd.Timestamp("2009-03-31"))     # T1 관문 9: 이 기간을 뺀 판
SECTORS = ("XLB", "XLE", "XLF", "XLI", "XLK", "XLP", "XLU", "XLV", "XLY", "XLRE", "XLC")
CORE9 = SECTORS[:9]
LISTED = {"XLRE": pd.Timestamp("2015-10-08"), "XLC": pd.Timestamp("2018-06-19")}   # 상장 12개월 뒤 들어옴
LONG2, INV2 = ("SSO", "QLD", "DDM"), ("SDS", "QID", "DXD")
LEV = {"SSO": (2, "SPY"), "QLD": (2, "QQQ"), "DDM": (2, "DIA"), "SDS": (-2, "SPY"), "QID": (-2, "QQQ"), "DXD": (-2, "DIA")}   # 분할 비율 추정용
REF = "SPY"
SH_LAG = 2                       # 좌수(와 M 특성)는 T−2 값까지만
COST_F = 0.0015                  # 국내 업종 ETF 편도(수수료 + 호가 절반)
FEE_F = 0.0020                   # 보수 차이 연 0.20%p(발견부터)
COST_T = 0.0005                  # T1 편도(S&P500 ETF·금리형 ETF 각각)
REF_START = 0.0005               # 기준(SPY·U) 구간 시작 비용
DELAY = 1                        # T+1 종가 체결
DELAY_LATE = 6                   # 관문 7: 5거래일 더 늦춤(T+6)
DELAY_MONTH = 22                 # 보고: 한 달 늦춤
WIN_BAR = 0.55                   # 단계 기준(2026-12-05): 같음은 짐
CONF_WIN_BAR = 0.50              # 확인(R17C)
DSR_BAR = 0.50
MAX_CELLS = 8                    # S0 문턱 = expected_max_sr(8, 칸의 년수)
S0_FLOOR = 0.25
SPLIT_JUMP = 1.8
SPLIT_RATIOS = (2, 3, 4, 5, 6, 8, 10, 15, 20, 25)
SPLIT_TOL = math.log(1.15)       # NAV 비율이 흔한 분할 비율에서 15% 안
FLOW_TOL = math.log(1.3)         # 분할 날 좌수가 반대로(설정·환매 30% 안) 움직였는가
FFILL_DAYS = 5                   # 좌수 빈 날은 앞 값(5거래일까지)
MISSING_MAX = 0.01
NA_GAP_MAX = 0.01
FG1_IDEAL = pd.Timestamp("2000-01-01")     # 설계: 2000-01 전부터
FG1_LATEST = pd.Timestamp("2007-01-31")    # 설계: 이보다 늦게 시작하면 F·M은 재지 않고 설계에 되묻는다
T1_FIRST_MAX = pd.Timestamp("2006-08-31")
S2_VALUE, S2_GAP, S2_MIN, S2_WIN = 5e7, 0.003, 7, 60
T1_HI, T1_LO, T1_HIST = 0.67, 0.50, 12
ML_MIN_ROWS = 1000               # 해마다 학습: 표본 1,000줄이 처음 넘는 해부터 예측(좌수가 2006 중반부터라 설계의 '첫 예측 2006-01'은 불가)
MLP_MIN_ROWS = 10000             # 설계: MLP는 학습 표본이 1만 줄 넘을 때만
LABEL_DAYS = 21
CUT_GAP = 5                      # 라벨이 전년 11월 말 − 5거래일 전에 끝난 표본만
SEED = 20261205
FAMILY = {"FM": "미국 업종 ETF 좌수(설정) 고르기", "T": "레버리지·인버스 좌수 투기 심리"}

SECTOR_WORDS = {
    "XLB": ("소재",), "XLE": ("에너지",), "XLF": ("금융",), "XLI": ("산업재",), "XLK": ("테크놀로지", "정보기술", "IT"),
    "XLP": ("필수소비재",), "XLU": ("유틸리티",), "XLV": ("헬스케어",), "XLY": ("경기소비재", "임의소비재"),
    "XLRE": ("부동산",), "XLC": ("커뮤니케이션",),
}
S2_EXCLUDE = ("(H)", "커버드", "레버리지", "인버스", "액티브", "TOP", "동일가중", "2X", "3X")
PARKING_WORDS = ("CD금리", "KOFR", "머니마켓", "단기통안채", "초단기")


# ---------------------------------------------------------------- 칸

def cells() -> list[dict]:
    """설계 #335 표 그대로(수익을 보기 전에 고정). cap = S0 상한 c."""
    f = {"family": "FM", "n": 3, "keep": 5, "cost": COST_F, "fee": FEE_F}
    cs = [
        {"name": "F1_LOW1M", "kind": "low", "L": 21, **f, "cap": 0.04, "hyp": "지난 1개월 설정이 가장 적은 업종 3개를 들면 비용 뒤 SPY보다 낫다"},
        {"name": "F2_LOW3M", "kind": "low", "L": 63, **f, "cap": 0.04, "hyp": "지난 3개월 설정이 가장 적은 업종 3개를 들면 SPY보다 낫다"},
        {"name": "F3_AVOID", "kind": "avoid", "L": 21, "drop": 3, "back": 5, "family": "FM", "cost": COST_F, "fee": FEE_F, "cap": 0.02,
         "hyp": "업종을 고루 들되 지난 1개월 돈이 가장 몰린 3개만 빼면 SPY보다 낫다"},
        {"name": "F4_ABN", "kind": "abn", "L": 21, "avg": 12, **f, "cap": 0.04,
         "hyp": "평소보다 돈이 빠진 업종 3개(1개월 설정 − 지난 12개월 평균)를 들면 SPY보다 낫다"},
        {"name": "M1_RIDGE", "kind": "ml", "model": "ridge", **f, "cap": 0.04, "cond": "F 가운데 하나라도 사슬 > 0·이긴 비율 ≥ 50%",
         "hyp": "설정·모멘텀·관심 특성의 선형 점수 상위 3개가 가장 좋은 F 규칙보다 낫다"},
        {"name": "M2_HGB", "kind": "ml", "model": "hgb", **f, "cap": 0.04, "cond": "M1 사슬 > 가장 좋은 F", "hyp": "같은 특성의 부스팅이 M1보다 낫다"},
        {"name": "M3_MLP", "kind": "ml", "model": "mlp", **f, "cap": 0.04, "cond": "M2 사슬 > M1", "hyp": "같은 특성의 작은 신경망이 M2보다 낫다"},
        {"name": "T1_SSI", "kind": "ssi", "family": "T", "hi": T1_HI, "lo": T1_LO, "hist": T1_HIST, "L": 21, "cost": COST_T, "cap": 0.04,
         "hyp": "레버리지에 돈이 몰리고 인버스에서 빠지는 달(투기 심리 상위 1/3) 다음에는 S&P500 대신 원화 현금이 낫다"},
    ]
    for c in cs:
        c["id"] = c["hyp"]
        c["hash"] = hashlib.sha256(json.dumps({k: v for k, v in c.items() if k not in ("name", "id")}, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]
    return cs


def cells_hash(cs: list[dict]) -> str:
    return hashlib.sha256(json.dumps([[c["name"], c["hash"]] for c in cs]).encode()).hexdigest()[:12]


# ---------------------------------------------------------------- 자료

@dataclass
class Data:
    days: pd.DatetimeIndex                     # 미국 거래일(SPY 가격이 있는 날)
    px: pd.DataFrame                           # 배당 포함 수정 종가(날짜 × 티커, 앞 값으로 메움)
    close: pd.DataFrame                        # 종가(M의 종가 ÷ NAV)
    vol: pd.DataFrame                          # 거래량(M)
    sh: pd.DataFrame                           # 분할 고친 좌수
    sh_raw: pd.DataFrame                       # 고치기 전 좌수(거래량 ÷ 좌수 — 같은 날 단위끼리)
    nav: pd.DataFrame                          # 분할 고친 NAV
    nav_raw: pd.DataFrame                      # 고치기 전 NAV(종가 ÷ NAV — 같은 날 단위끼리)
    na: pd.DataFrame
    bad: pd.DataFrame                          # 못 고친 분할 날(그날을 지나는 설정은 비움)
    unsure: pd.DataFrame                       # 큰 변화 판정이 아직 안 끝난 날(그날 끝나는 설정은 비움 — 미래 줄로 판정하지 않게)
    fx: pd.Series                              # 원/달러(미국 날짜, 앞 값)
    rate_kr: pd.Series                         # 한국 3개월 금리(월, 처음 발표 값)
    tbill: pd.Series                           # 미국 3개월 국채(일, %)
    info: dict = field(default_factory=dict)

    def cut(self, end: pd.Timestamp) -> "Data":
        keep = self.days <= end
        days = self.days[keep]
        f = lambda x: x.loc[x.index <= end]  # noqa: E731
        return replace(self, days=days, px=f(self.px), close=f(self.close), vol=f(self.vol), sh=f(self.sh), sh_raw=f(self.sh_raw),
                       nav=f(self.nav), nav_raw=f(self.nav_raw), na=f(self.na), bad=f(self.bad), unsure=f(self.unsure), fx=self.fx.loc[:end], tbill=self.tbill.loc[:end],
                       rate_kr=self.rate_kr.loc[:end])


def _nearest_ratio(est: float) -> float:
    cand = SPLIT_RATIOS if est > 1 else tuple(1 / x for x in SPLIT_RATIOS)
    return min(cand, key=lambda c: abs(math.log(est / c)))


def fix_splits(df: pd.DataFrame, expected: pd.Series | None = None) -> tuple[pd.DataFrame, dict]:
    """운용사 줄(날짜 순)에서 분할·병합을 찾아 앞쪽 좌수·NAV를 뒤 단위로 맞춘다. 반환: 고친 표, {fixed, units, nav_only, bad, share_jumps}.

    - 같은 날 NAV가 1.8배 이상(1/1.8 이하) 뛰고 좌수가 반대로 움직임 → 분할. 비율 추정: 기대 NAV 수익(레버리지 × 기초 ETF, `expected`)이 있으면
      NAV 비율 ÷ (1 + 기대 수익), 없으면 √(NAV 비율 ÷ 좌수 비율) — 2배 ETF는 하루 ±20%도 움직여 NAV 비율만으로는 4와 5를 헷갈린다.
    - NAV와 좌수가 2줄 안에서 따로 뜀(운용사가 한쪽을 하루 늦게 고침) → 짝을 지어 분할로 고침.
    - 좌수만 뛰고 운용사가 적은 순자산은 이어짐 → 좌수 단위만 바뀜(units)으로 고침. 순자산도 같이 움직이면 진짜 설정·환매(share_jumps, 보고).
    - 흔한 비율(2~25와 역수)에서 15% 넘게 벗어나거나 판단할 재료가 없으면 못 고침(bad) → 그 날을 지나는 설정은 비운다.
    NAV가 빈 줄은 건너뛰고 마지막 값과 비교한다. 미래 분할이 과거 '수준'을 바꾸지만 설정(두 날의 비율)은 그대로다.
    큰 변화가 있는 줄 e의 판정은 e+2 줄까지 보므로, e ≤ 설정 끝 날 < (e+2 줄 날)인 설정은 그때 알 수 없었다 → `unsure`로 돌려 비운다."""
    d = df.dropna(subset=["shares"]).sort_values("date").drop_duplicates("date", keep="last")
    zero = int((d["shares"] <= 0).sum())
    d = d[d["shares"] > 0].reset_index(drop=True).copy()               # 좌수 0 이하 줄은 오류 → 빈 날로(앞 값)
    n = len(d)
    sh = d["shares"].to_numpy(float).copy()
    nav = d["nav"].to_numpy(float).copy() if "nav" in d else np.full(n, np.nan)
    na = d["net_assets"].to_numpy(float) if "net_assets" in d else np.full(n, np.nan)
    days = d["date"]
    r, q, ra = np.full(n, np.nan), np.full(n, np.nan), np.full(n, np.nan)
    last = 0 if (n and nav[0] > 0) else None
    for i in range(1, n):
        if sh[i - 1] > 0 and sh[i] > 0:
            q[i] = sh[i] / sh[i - 1]
        if na[i - 1] > 0 and na[i] > 0:
            ra[i] = na[i] / na[i - 1]
        if nav[i] > 0:
            if last is not None:
                r[i] = nav[i] / nav[last]
            last = i
    with np.errstate(divide="ignore", invalid="ignore"):
        lr, lq = np.log(r), np.log(q)
    big = math.log(SPLIT_JUMP)
    nj = [i for i in range(1, n) if abs(lr[i]) >= big]
    sj = [i for i in range(1, n) if abs(lq[i]) >= big]
    exp = lambda i: (expected.get(days.iloc[i], float("nan")) if expected is not None else float("nan"))  # noqa: E731
    events, used = [], set()
    for i in nj:
        e = exp(i)
        if i in sj:                                                    # 같은 날 NAV·좌수
            est = r[i] / (1 + e) if (e == e and 1 + e > 0) else math.sqrt(r[i] / q[i])
            k = _nearest_ratio(est)
            used.add(i)
            ok = abs(math.log(est / k)) <= SPLIT_TOL and abs(math.log(q[i] * k)) <= FLOW_TOL
            events.append(("split", i, i, k) if ok else ("bad", i))
            continue
        near = [j for j in sj if j not in used and j not in nj and 0 < abs(j - i) <= 2 and abs(lr[i] + lq[j]) <= SPLIT_TOL + FLOW_TOL]
        if near:                                                       # 2줄 안의 짝 — 비율은 NAV 줄로만(그 줄엔 좌수 변화가 없다)
            j = min(near, key=lambda x: abs(lr[i] + lq[x]))
            used.add(j)
            est = r[i] / (1 + e) if (e == e and 1 + e > 0) else r[i]
            k = _nearest_ratio(est)
            if abs(math.log(est / k)) <= SPLIT_TOL:
                events.append(("split", i, j, k))
            else:
                events += [("bad", i), ("bad", j)]
        elif q[i] == q[i] and abs(lq[i]) <= FLOW_TOL:
            events.append(("nav_only", i))                            # 좌수는 이어짐(NAV만 뜀)
        else:
            events.append(("bad", i))
    flat = lambda x: x == x and abs(math.log(x)) < FLOW_TOL  # noqa: E731
    for j in sj:
        if j in used:
            continue
        k = _nearest_ratio(1 / q[j])
        near_ratio = abs(math.log((1 / q[j]) / k)) <= SPLIT_TOL
        follows = lambda x: x == x and abs(math.log(x / q[j])) <= FLOW_TOL  # noqa: E731
        nxt = ra[j + 1] if j + 1 < n else float("nan")
        if follows(ra[j]) or follows(nxt):
            events.append(("flow", j))                                # 순자산도 같이(그날이나 다음 날 — 하루 늦게 적는 운용사) → 진짜 설정·환매
        elif flat(ra[j]) and (nxt != nxt or flat(nxt)):
            events.append(("unit", j, k) if near_ratio else ("bad", j))   # 순자산은 이틀 내내 이어짐 → 좌수 단위만 바뀜
        elif ra[j] != ra[j]:
            events.append(("bad", j) if near_ratio else ("flow", j))  # 순자산 없음: 흔한 비율이면 못 고침, 아니면 진짜 설정으로
        else:
            events.append(("bad", j))
    fixed, units, nav_only, bad, flows = [], [], [], [], []
    for ev in events:
        if ev[0] == "split":
            _, a, b, k = ev
            nav[:a] = nav[:a] * k
            sh[:b] = sh[:b] / k
            fixed.append((str(days.iloc[max(a, b)].date()), k))
        elif ev[0] == "unit":
            _, b, k = ev
            sh[:b] = sh[:b] / k
            units.append((str(days.iloc[b].date()), k))
        elif ev[0] == "nav_only":
            nav_only.append(str(days.iloc[ev[1]].date()))
        elif ev[0] == "bad":
            bad.append(days.iloc[ev[1]])
        else:
            flows.append(str(days.iloc[ev[1]].date()))
    d["shares"], d["nav"] = sh, nav
    unsure = [(str(days.iloc[e].date()), str(days.iloc[e + 2].date()) if e + 2 < n else None) for e in sorted(set(nj) | set(sj))]
    info = {"fixed": sorted(fixed), "units": sorted(units), "nav_only": sorted(nav_only), "bad": sorted(str(x.date()) for x in set(bad)),
            "share_jumps": sorted(flows), "zero_rows": zero, "unsure": unsure}
    info["left"] = _split_left(d, info)
    return d, info


def _split_left(d: pd.DataFrame, info: dict) -> int:
    """FG3 스스로 확인: 고친 운용사 줄에서 (못 고친 날·진짜 설정 날 말고) '같은 날 NAV·좌수 반대로 1.8배' 또는
    '좌수 1.8배 + 순자산이 두 줄 모두 있고 이어짐'인 날이 남았나."""
    sh, nav = d["shares"].to_numpy(float), d["nav"].to_numpy(float)
    na = d["net_assets"].to_numpy(float) if "net_assets" in d else np.full(len(d), np.nan)
    skip = set(info["bad"]) | set(info["share_jumps"])
    big, cnt, last = math.log(SPLIT_JUMP), 0, (0 if len(d) and nav[0] > 0 else None)
    for i in range(1, len(d)):
        lq = math.log(sh[i] / sh[i - 1])
        lr = math.log(nav[i] / nav[last]) if (last is not None and nav[i] > 0) else float("nan")
        if nav[i] > 0:
            last = i
        if str(d["date"].iloc[i].date()) in skip:
            continue
        split_like = abs(lr) >= big and abs(lq) >= big and np.sign(lr) != np.sign(lq)
        unit_like = abs(lq) >= big and na[i - 1] > 0 and na[i] > 0 and abs(math.log(na[i] / na[i - 1])) < FLOW_TOL
        cnt += int(bool(split_like or unit_like))
    return cnt


def _align(s: pd.Series, days: pd.DatetimeIndex, first: pd.Timestamp | None) -> pd.Series:
    a = s[~s.index.duplicated(keep="last")].reindex(days)
    a = a.ffill(limit=FFILL_DAYS)
    if first is not None:
        a[a.index < first] = np.nan
    return a


def build(raw: dict, *, end: pd.Timestamp = LAST) -> Data:
    """raw: shares{티커: date·nav·shares·net_assets}, prices(code·date·close·adj·volume, 긴 표), fx, rate_kr, tbill. 2025-06-30 뒤는 버린다."""
    end = min(end, LAST)
    pr = raw["prices"].copy()
    pr["date"] = pd.to_datetime(pr["date"])
    pr = pr[pr["date"] <= end]
    piv = lambda c: pr.pivot_table(index="date", columns="code", values=c, aggfunc="last").sort_index()  # noqa: E731
    adj, close, vol = piv("adj"), piv("close"), piv("volume")
    if REF not in adj:
        raise ValueError("SPY 가격 없음")
    days = pd.DatetimeIndex(adj[REF].dropna().index)
    px = adj.reindex(days).ffill()
    close, vol = close.reindex(days), vol.reindex(days)
    sh, shr, nav, navr, na, bad, uns, info = {}, {}, {}, {}, {}, {}, {}, {}
    rets = adj.pct_change(fill_method=None)
    for t, df in (raw.get("shares") or {}).items():
        g = df.copy()
        g["date"] = pd.to_datetime(g["date"])
        g = g[g["date"] <= end]
        if g["shares"].notna().sum() == 0:
            continue
        lev = LEV.get(t)
        expected = lev[0] * rets[lev[1]] if (lev and lev[1] in rets) else None
        fx_, inf = fix_splits(g, expected)
        if fx_.empty:                                                # 좌수가 모두 0 이하
            continue
        first = fx_["date"].iloc[0]
        on_days = fx_.set_index("date")
        present = on_days.index.intersection(days)
        span = days[days >= first]                                   # 평가 끝(가격 마지막 날)까지 — 일찍 끝난 파일은 뒤쪽이 빈 날로 잡힌다
        raw_g = g.dropna(subset=["shares"]).drop_duplicates("date", keep="last").set_index("date")
        sh[t] = _align(on_days["shares"], days, first)
        shr[t] = _align(raw_g["shares"], days, first)
        nav[t] = _align(on_days["nav"], days, first)
        navr[t] = _align(raw_g["nav"], days, first)
        na[t] = _align(on_days["net_assets"], days, first) if "net_assets" in on_days else pd.Series(np.nan, index=days)
        b = pd.Series(False, index=days)
        for x in inf["bad"]:
            pos = days.searchsorted(pd.Timestamp(x))
            if pos < len(days):
                b.iloc[pos] = True
        bad[t] = b
        u = pd.Series(False, index=days)
        for a_, b_ in inf["unsure"]:
            m = days >= pd.Timestamp(a_)
            if b_ is not None:
                m &= days < pd.Timestamp(b_)
            u[m] = True
        uns[t] = u
        info[t] = {"first": str(first.date()), "last": str(on_days.index.max().date()), "rows": int(len(on_days)),
                   "missing": float(1 - len(present.intersection(span)) / len(span)) if len(span) else float("nan"), **inf}
    mk = lambda m: pd.DataFrame(m, index=days)  # noqa: E731
    fx = raw.get("fx", pd.Series(dtype=float))
    fx = fx[fx.index <= end] if len(fx) else fx
    fx_on = fx.reindex(fx.index.union(days)).ffill().reindex(days) if len(fx) else pd.Series(np.nan, index=days)
    tb = raw.get("tbill", pd.Series(dtype=float))
    tb = tb[tb.index <= end] if len(tb) else tb
    rate = raw.get("rate_kr", pd.Series(dtype=float))
    rate = rate[rate.index <= end] if len(rate) else rate
    return Data(days, px, close, vol, mk(sh), mk(shr), mk(nav), mk(navr), mk(na), mk(bad).fillna(False).astype(bool),
                mk(uns).fillna(False).astype(bool), fx_on, rate, tb,
                {"shares": info, "end": str(end.date())})


# ---------------------------------------------------------------- 신호·결정(F·M)

def month_end_pos(days: pd.DatetimeIndex) -> np.ndarray:
    s = pd.Series(np.arange(len(days)), index=days)
    return s.groupby(days.to_period("M")).max().to_numpy()


def flow_frame(sh: pd.DataFrame, bad: pd.DataFrame, L: int, unsure: pd.DataFrame | None = None) -> pd.DataFrame:
    """설정 = ln(좌수 t ÷ 좌수 t−L). (t−L, t]에 못 고친 분할 날이 있거나, t가 큰 변화 판정이 아직 안 끝난 날이면 비움."""
    with np.errstate(divide="ignore", invalid="ignore"):
        f = np.log(sh / sh.shift(L))
    f = f.where(np.isfinite(f))
    hit = bad.reindex_like(sh).fillna(False).astype(int).rolling(L, min_periods=1).sum() > 0
    f = f.mask(hit)
    if unsure is not None:
        f = f.mask(unsure.reindex_like(sh).fillna(False).astype(bool))
    return f


def eligible(d: Data, names: list[str], i: int) -> list[str]:
    """그날 들 수 있는 업종: 상장 12개월 뒤(XLRE·XLC), 그날 가격이 있음."""
    t = d.days[i]
    out = []
    for k in names:
        if k in LISTED and t < LISTED[k] + pd.DateOffset(months=12):
            continue
        if k not in d.px or not np.isfinite(d.px[k].iloc[i]):
            continue
        out.append(k)
    return out


def signals(d: Data, cell: dict, names: list[str], *, lag: int = SH_LAG) -> dict[int, pd.Series]:
    """결정일(달 마지막 거래일) 위치 → 업종별 신호(낮을수록 고름; avoid는 높을수록 뺌). T−lag 좌수까지만."""
    cols = [k for k in names if k in d.sh]
    fl = flow_frame(d.sh[cols], d.bad[cols], cell["L"], d.unsure[cols]).reindex(columns=names)
    ends = [i for i in month_end_pos(d.days) if i - lag >= 0]
    vals = {i: fl.iloc[i - lag] for i in ends}
    if cell["kind"] != "abn":
        return vals
    out, keys = {}, sorted(vals)
    for j, i in enumerate(keys):
        if j < cell["avg"]:
            continue
        prev = pd.concat([vals[k] for k in keys[j - cell["avg"]:j]], axis=1)
        out[i] = vals[i] - prev.mean(axis=1, skipna=False)              # 지난 12개 달 값이 다 있어야
    return out


def select_low(prev: list[str], sig: pd.Series, elig: list[str], n: int, keep: int) -> list[str] | None:
    """낮은 신호 n개. 든 것은 순위 keep 안이면 그대로(신호가 빈 이름도 그대로), 벗어나면 가장 낮은 것으로 교체. 신호가 n개 못 되면 None(그대로)."""
    s = sig.reindex(elig).dropna()
    if len(s) < n:
        return None
    order = list(s.sort_values(kind="mergesort").index)
    rank = {k: i + 1 for i, k in enumerate(order)}
    held = [k for k in prev if k in elig and (k not in rank or rank[k] <= keep)]
    for k in order:
        if len(held) >= n:
            break
        if k not in held:
            held.append(k)
    return sorted(held)


def select_avoid(prev_excl: set, sig: pd.Series, elig: list[str], drop: int, back: int) -> tuple[list[str], set] | None:
    """몰린 순위 drop 안이면 빼고, back 밖으로 나가면 다시 넣는다(신호가 빈 이름은 상태 그대로). 남은 것 동일 비중."""
    s = sig.reindex(elig).dropna()
    if len(s) <= drop:
        return None
    order = list(s.sort_values(ascending=False, kind="mergesort").index)
    rank = {k: i + 1 for i, k in enumerate(order)}
    excl = {k for k in prev_excl if k in elig and (k not in rank or rank[k] <= back)}
    excl |= set(order[:drop])
    held = sorted(k for k in elig if k not in excl)
    return (held, excl) if held else None


def selections(d: Data, cell: dict, names: list[str], sig: dict[int, pd.Series]) -> dict[int, list[str]]:
    """결정일 위치 → 들 업종(신호가 없는 달은 빠짐 = 그대로)."""
    out, prev, excl = {}, [], set()
    for i in sorted(sig):
        el = eligible(d, names, i)
        if cell["kind"] == "avoid":
            r = select_avoid(excl, sig[i], el, cell["drop"], cell["back"])
            if r is None:
                continue
            held, excl = r
        else:
            held = select_low(prev, sig[i], el, cell["n"], cell["keep"])
            if held is None:
                continue
        out[i] = held
        prev = held
    return out


def ew_selections(d: Data, names: list[str], first: int | None = None) -> dict[int, list[str]]:
    """관문 8 '자격 업종 고루 들기': 해마다 1월 체결(12월 결정)에만 그때 자격 업종으로 맞춘다(첫 결정 포함)."""
    out = {}
    for i in month_end_pos(d.days):
        if first is not None and i < first:
            continue
        if out and d.days[min(i + 1, len(d.days) - 1)].month != 1:
            continue
        el = eligible(d, names, i)
        if el:
            out[i] = sorted(el)
    return out


def book(px: pd.DataFrame, sel: dict[int, list[str]], *, delay: int = DELAY, cost: float = COST_F, fee: float = FEE_F) -> tuple[pd.Series, dict]:
    """결정 i → i+delay 종가 체결. 그날 수익은 옛 비중으로, 체결은 종가에. 바뀔 때와 1월 체결에만 동일 비중으로 맞춘다(그 밖엔 흘러가게).
    첫 매수 비용은 구간 시작 비용(start_cost)이 맡는다. 보수 차이는 날마다 fee/252."""
    names = list(px.columns)
    col = {k: j for j, k in enumerate(names)}
    R = np.nan_to_num(px.ffill().pct_change(fill_method=None).to_numpy(float), nan=0.0)
    n = len(px)
    execs = {i + delay: s for i, s in sel.items() if i + delay < n}
    w = np.zeros(len(names))
    v, started, traded, changes, trades = 1.0, False, 0.0, 0, 0
    nav = np.full(n, np.nan)
    hold = np.zeros((n, len(names)), dtype=bool)
    for t in range(n):
        if started:
            gross = 1.0 + float(w @ R[t])
            if gross > 0:
                w = w * (1 + R[t]) / gross
            v *= gross * (1 - fee / 252)
        if t in execs:
            tgt_names = execs[t]
            tgt = np.zeros(len(names))
            for k in tgt_names:
                tgt[col[k]] = 1.0 / len(tgt_names)
            if not started:
                w, started = tgt, True
            else:
                cur = {names[j] for j in np.nonzero(w > 1e-12)[0]}
                if set(tgt_names) != cur or px.index[t].month == 1:
                    tr = float(np.abs(tgt - w).sum())
                    v *= 1 - cost * tr
                    traded += tr
                    trades += 1
                    changes += int(set(tgt_names) != cur)
                    w = tgt
        if started:
            nav[t] = v
            hold[t] = w > 1e-12
    s = pd.Series(nav, index=px.index)
    live = s.dropna()
    yrs = W.years_between(live.index[0], live.index[-1]) if len(live) > 1 else float("nan")
    return s, {"traded_per_year": traded / yrs if yrs == yrs else float("nan"), "changes_per_year": changes / yrs if yrs == yrs else float("nan"),
               "trades": trades, "_hold": pd.DataFrame(hold, index=px.index, columns=names)}


# ---------------------------------------------------------------- 평가

def pair(nav: pd.Series, ref: pd.Series, c_cell: float, c_ref: float = REF_START) -> tuple[pd.Series, pd.Series]:
    """같은 시작일의 1년 구간(칸, 기준) — 칸 장부가 열린 날부터. 두 쪽 모두 구간 시작 편도 비용."""
    first = nav.first_valid_index()
    if first is None:
        return pd.Series(dtype=float), pd.Series(dtype=float)
    nav = nav.loc[first:].dropna()
    ref = ref.reindex(nav.index).ffill()
    starts = W.month_starts(nav.index)
    wr = W.window_returns(nav, starts, pd.Series(c_cell, index=nav.index))
    wb = W.window_returns(ref, starts, pd.Series(c_ref, index=nav.index))
    both = wr.index.intersection(wb.index)
    return wr.loc[both], wb.loc[both]


def chain_diff(nav: pd.Series, ref: pd.Series, c_cell: float, c_ref: float = REF_START) -> float:
    wr, wb = pair(nav, ref, c_cell, c_ref)
    return W.chain_mean(wr) - W.chain_mean(wb) if len(wr) else float("nan")


def neutralize(level: pd.Series, a: pd.Timestamp, b: pd.Timestamp) -> pd.Series:
    """a~b의 하루 수익을 0으로 바꾼 수준(그 기간을 뺀 판)."""
    s = level.dropna()
    r = s.pct_change().fillna(0.0)
    r[(r.index >= a) & (r.index <= b)] = 0.0
    return (1 + r).cumprod() * float(s.iloc[0])


def ann_te(ex: pd.Series) -> float:
    return float(ex.std() * math.sqrt(12)) if len(ex) > 2 else float("nan")


def score(nav: pd.Series, ref: pd.Series, c_cell: float, c_ref: float = REF_START) -> dict:
    nav = nav.dropna()
    wr, wb = pair(nav, ref, c_cell, c_ref)
    j = pd.concat([wr, wb], axis=1, keys=["r", "b"]).dropna()
    blk = W.best_block(wr, wb)
    mid = nav.index[0] + (nav.index[-1] - nav.index[0]) / 2
    ex = R13.monthly_ex(nav, ref.reindex(nav.index).ffill())
    return {"win": W.win_rate(wr, wb), "ties": int((j["r"] == j["b"]).sum()) if len(j) else 0,
            "chain": W.chain_mean(wr), "chain_ref": W.chain_mean(wb), "chain_diff": W.chain_mean(wr) - W.chain_mean(wb) if len(wr) else float("nan"),
            "chain_diff_no_block": W.chain_mean(W.without_block(wr, blk)) - W.chain_mean(W.without_block(wb, blk)) if len(wr) else float("nan"),
            "half1": chain_diff(nav.loc[:mid], ref, c_cell, c_ref), "half2": chain_diff(nav.loc[mid:], ref, c_cell, c_ref), "split": str(mid.date()),
            "ex_sharpe_ann": float(ex.mean() / ex.std() * math.sqrt(12)) if len(ex) > 2 and ex.std() > 0 else float("nan"), "te": ann_te(ex),
            "cagr": W.continuous_cagr(nav, nav.index[0]), "cagr_ref": W.continuous_cagr(ref.reindex(nav.index).ffill(), nav.index[0]),
            "mdd": W.max_drawdown(nav), "worst_1y": float(wr.min()) if len(wr) else float("nan"),
            "worst_1y_ref": float(wb.min()) if len(wb) else float("nan"), "n_windows": int(len(wr)),
            "start": str(nav.index[0].date()), "end": str(nav.index[-1].date()), "_ex_monthly": ex}


def slice_chain(nav: pd.Series, ref: pd.Series, a: pd.Timestamp | None, b: pd.Timestamp | None, c_cell: float, c_ref: float = REF_START) -> float:
    s = nav.dropna()
    s = s.loc[(a or s.index[0]):(b or s.index[-1])]
    return chain_diff(s, ref, c_cell, c_ref) if len(s) > 260 else float("nan")


def hac_alpha(y: pd.Series, X: pd.DataFrame, lags: int = 3) -> dict:
    """보고만: 달 초과수익을 요인에 회귀한 절편(연)과 Newey-West t."""
    j = pd.concat([y.rename("y"), X], axis=1).dropna()
    if len(j) < 36:
        return {"unavailable": "달 36개 미만"}
    Y = j["y"].to_numpy(float)
    Z = np.column_stack([np.ones(len(j)), j[X.columns].to_numpy(float)])
    beta, *_ = np.linalg.lstsq(Z, Y, rcond=None)
    e = Y - Z @ beta
    n, k = Z.shape
    S = (Z * e[:, None]).T @ (Z * e[:, None])
    for L in range(1, lags + 1):
        wgt = 1 - L / (lags + 1)
        G = (Z[L:] * e[L:, None]).T @ (Z[:-L] * e[:-L, None])
        S += wgt * (G + G.T)
    inv = np.linalg.pinv(Z.T @ Z)
    V = inv @ S @ inv
    se = math.sqrt(max(V[0, 0], 0.0))
    return {"alpha_ann": float(beta[0] * 12), "t": float(beta[0] / se) if se > 0 else float("nan"),
            "betas": {c: float(b) for c, b in zip(X.columns, beta[1:])}, "months": int(n)}


def monthly(level: pd.Series) -> pd.Series:
    s = level.dropna()
    return s.groupby(s.index.to_period("M")).last().pct_change().iloc[1:]


# ---------------------------------------------------------------- F 칸 재기

def run_F(d: Data, cell: dict, names: list[str], *, delay: int = DELAY, cost: float | None = None, sig: dict | None = None,
          sel: dict | None = None) -> tuple[pd.Series, dict, dict]:
    sig = sig if sig is not None else signals(d, cell, names)
    sel = sel if sel is not None else selections(d, cell, names, sig)
    nav, st = book(d.px[names], sel, delay=delay, cost=cell["cost"] if cost is None else cost, fee=cell["fee"])
    return nav, st, sel


def sector_mom(d: Data, names: list[str]) -> pd.Series:
    """보고용 요인: 12-1개월 모멘텀 상위 3개 업종(달 1회, T−2, 같은 비용)."""
    lp = np.log(d.px[names])
    m = lp.shift(21) - lp.shift(252)
    sig = {i: -m.iloc[i - SH_LAG] for i in month_end_pos(d.days) if i - SH_LAG >= 0}
    c = {"kind": "low", "n": 3, "keep": 3, "cost": COST_F, "fee": FEE_F}
    sel = selections(d, c, names, sig)
    nav, _ = book(d.px[names], sel, cost=COST_F, fee=FEE_F)
    return nav


def measure_F(d: Data, cell: dict, names: list[str], *, preds: dict | None = None, extra: bool = True) -> dict:
    """발견 관문 1~8 재료 + 보고. preds: M 칸이면 결정일 → 업종 점수(높을수록 고름)."""
    sig = {i: -p for i, p in preds.items()} if preds is not None else signals(d, cell, names)
    nav, st, sel = run_F(d, cell, names, sig=sig)
    ref = d.px[REF]
    out = score(nav, ref, cell["cost"]) | {k: v for k, v in st.items() if not k.startswith("_")}
    out["cost_x2"] = chain_diff(run_F(d, cell, names, cost=2 * cell["cost"], sig=sig, sel=sel)[0], ref, 2 * cell["cost"])
    out["delay5"] = chain_diff(run_F(d, cell, names, delay=DELAY_LATE, sig=sig, sel=sel)[0], ref, cell["cost"])
    out["delay_month_report"] = chain_diff(run_F(d, cell, names, delay=DELAY_MONTH, sig=sig, sel=sel)[0], ref, cell["cost"])
    first = min(sel) if sel else None
    ew_nav, _ = book(d.px[names], ew_selections(d, names, first), cost=cell["cost"], fee=cell["fee"])
    wr, _ = pair(nav, ref, cell["cost"])
    we, _ = pair(ew_nav.loc[nav.first_valid_index():], ref, cell["cost"])
    both = wr.index.intersection(we.index)
    out["vs_ew"] = W.chain_mean(wr.loc[both]) - W.chain_mean(we.loc[both]) if len(both) else float("nan")
    loo = {}
    for k in names:
        rest = [x for x in names if x != k]
        if preds is not None:
            sg = {i: -p.drop(k, errors="ignore") for i, p in preds.items()}
        else:
            sg = signals(d, cell, rest)
        loo[k] = chain_diff(run_F(d, cell, rest, sig=sg)[0], ref, cell["cost"])
    out["loo"] = loo
    out["loo_min"] = min(loo.values()) if loo else float("nan")
    if extra:
        krw = lambda s: (s * d.fx.reindex(s.index)).dropna()  # noqa: E731
        out["krw_report"] = chain_diff(krw(nav.dropna()), krw(ref), cell["cost"])
        out["paper_in_report"] = slice_chain(nav, ref, PAPER[0], PAPER[1], cell["cost"])
        out["paper_before_report"] = slice_chain(nav, ref, None, PAPER[0] - pd.Timedelta(days=1), cell["cost"])
        out["paper_after_report"] = slice_chain(nav, ref, PAPER[1] + pd.Timedelta(days=1), None, cell["cost"])
        try:
            mom = sector_mom(d, names)
            y = monthly(nav) - monthly(ref)
            X = pd.DataFrame({"ew_spy": monthly(ew_nav) - monthly(ref), "mom_ew": monthly(mom) - monthly(ew_nav)})
            out["hac_report"] = hac_alpha(y, X) if X.notna().sum().min() >= 36 else {"unavailable": "요인 달 부족"}
        except Exception as e:  # noqa: BLE001 — 보고만
            out["hac_report"] = {"unavailable": f"{type(e).__name__}"}
    out["_nav"], out["_sel"] = nav, sel
    return out


# ---------------------------------------------------------------- T1(투기 심리)

def ssi(d: Data, *, lag: int = SH_LAG, L: int = 21) -> pd.Series:
    """결정일 위치 → SSI = 2배 3개 1개월 설정 평균 − 인버스 2배 3개 평균(T−lag 좌수). 하나라도 비면 빈 값(그 달 신호 없음)."""
    cols = [k for k in LONG2 + INV2 if k in d.sh]
    fl = flow_frame(d.sh[cols], d.bad[cols], L, d.unsure[cols]).reindex(columns=list(LONG2 + INV2))
    out = {}
    for i in month_end_pos(d.days):
        if i - lag < 0:
            continue
        row = fl.iloc[i - lag]
        out[i] = float(row[list(LONG2)].mean() - row[list(INV2)].mean()) if row.notna().all() else float("nan")
    return pd.Series(out, dtype=float)


def ssi_pct(s: pd.Series, hist: int = T1_HIST) -> pd.Series:
    """그 달까지의 과거 값(이번 달 포함) 안에서 백분위. 앞선 값이 hist개 이상일 때부터."""
    out, seen = {}, []
    for i, v in s.items():
        if v != v:
            continue
        if len(seen) >= hist:
            out[i] = float(np.mean(np.array(seen + [v]) <= v))
        seen.append(v)
    return pd.Series(out, dtype=float)


def t1_states(p: pd.Series, hi: float = T1_HI, lo: float = T1_LO) -> dict[int, str]:
    """백분위 ≥ hi → 현금 C, ≤ lo → S&P500 U, 사이는 그대로(처음엔 U)."""
    out, cur = {}, None
    for i, v in p.items():
        nxt = "C" if v >= hi else "U" if v <= lo else (cur or "U")
        out[i] = nxt
        cur = nxt
    return out


def t1_book(U: pd.Series, C: pd.Series, states: dict[int, str], *, delay: int = DELAY, cost: float = COST_T) -> tuple[pd.Series, dict]:
    """결정 i → i+delay 종가에 갈아탐(파는 쪽·사는 쪽 각각 편도). 첫 매수는 구간 시작 비용이 맡는다."""
    rU = U.pct_change(fill_method=None).fillna(0.0).to_numpy(float)
    rC = C.pct_change(fill_method=None).fillna(0.0).to_numpy(float)
    n = len(U)
    execs = {i + delay: s for i, s in states.items() if i + delay < n}
    pos, v, sw = None, 1.0, 0
    nav = np.full(n, np.nan)
    hold = np.array([""] * n, dtype=object)
    for t in range(n):
        if pos is not None:
            v *= 1 + (rU[t] if pos == "U" else rC[t])
        if t in execs:
            s = execs[t]
            if pos is None:
                pos = s
            elif s != pos:
                v *= 1 - 2 * cost
                pos, sw = s, sw + 1
        if pos is not None:
            nav[t], hold[t] = v, pos
    s = pd.Series(nav, index=U.index)
    live = s.dropna()
    yrs = W.years_between(live.index[0], live.index[-1]) if len(live) > 1 else float("nan")
    return s, {"switches_per_year": sw / yrs if yrs == yrs else float("nan"), "switches": sw, "_hold": pd.Series(hold, index=U.index)}


def t1_levels(d: Data) -> tuple[pd.Series, pd.Series, pd.Series, pd.Series]:
    """원화 U(SPY 수정 종가 × 원/달러, 연 0.45% 보수 — 10차 U)·원화 현금(한국 3개월 금리 한 달 늦춤 − 0.05%p), 달러 판 SPY·미국 3개월 국채(하루 늦춤)."""
    u_raw = (d.px[REF] * d.fx).dropna()
    U = R10.with_fee(u_raw, R10.FEES["U"]).reindex(d.days)
    C = R10.cash_level(d.rate_kr, d.days, 1, R10.FEES["C"]) if len(d.rate_kr) else pd.Series(np.nan, index=d.days)
    tb = d.tbill.reindex(d.tbill.index.union(d.days)).ffill().reindex(d.days).shift(1).fillna(0.0) if len(d.tbill) else pd.Series(0.0, index=d.days)
    Cd = (1 + tb / 100 / 252).cumprod()
    return U, C, d.px[REF], Cd


def run_T1(d: Data, cell: dict, *, delay: int = DELAY, cost: float | None = None, states: dict | None = None, dollar: bool = False) -> tuple[pd.Series, pd.Series, dict]:
    states = states if states is not None else t1_states(ssi_pct(ssi(d, L=cell["L"]), cell["hist"]), cell["hi"], cell["lo"])
    U, C, Ud, Cd = t1_levels(d)
    a, b = (Ud, Cd) if dollar else (U, C)
    nav, st = t1_book(a, b, states, delay=delay, cost=cell["cost"] if cost is None else cost)
    st["_states"] = states
    return nav, a, st


def measure_T1(d: Data, cell: dict) -> dict:
    nav, U, st = run_T1(d, cell)
    states = st["_states"]
    out = score(nav, U, cell["cost"]) | {k: v for k, v in st.items() if not k.startswith("_")}
    out["cost_x2"] = chain_diff(run_T1(d, cell, cost=2 * cell["cost"], states=states)[0], U, 2 * cell["cost"])
    out["delay5"] = chain_diff(run_T1(d, cell, delay=DELAY_LATE, states=states)[0], U, cell["cost"])
    out["delay_month_report"] = chain_diff(run_T1(d, cell, delay=DELAY_MONTH, states=states)[0], U, cell["cost"])
    live = nav.dropna()
    out["no_crisis"] = chain_diff(neutralize(live, *CRISIS), neutralize(U.reindex(live.index).ffill(), *CRISIS), cell["cost"])
    out["post2020"] = slice_chain(nav, U, POST_FIRST, LAST, cell["cost"])
    nd, Ud, _ = run_T1(d, cell, states=states, dollar=True)
    out["usd_report"] = chain_diff(nd, Ud, cell["cost"])
    out["sign_differs_report"] = bool(np.sign(out["usd_report"]) != np.sign(out["chain_diff"])) if out["usd_report"] == out["usd_report"] else None
    out["paper_in_report"] = slice_chain(nav, U, pd.Timestamp("2006-01-01"), pd.Timestamp("2019-12-31"), cell["cost"])
    out["cash_share"] = float((st["_hold"].loc[live.index] == "C").mean()) if len(live) else float("nan")
    out["_nav"], out["_states"] = nav, states
    return out


# ---------------------------------------------------------------- M(조건부 ML, 걸어가는 학습)

ML_FEATS = ["fl5", "fl21", "fl63", "fl126", "abn", "naw", "rel1", "rel3", "rel6", "rel12_1", "vol60", "turn", "prem5"]


def ml_frames(d: Data, panel: list[str]) -> dict[str, pd.DataFrame]:
    """날마다(그날까지 자료) 특성 표(날짜 × 티커). 결정·표본은 T−2 줄을 쓴다."""
    P = d.px.reindex(columns=panel)
    lp = np.log(P)
    ls = np.log(d.px[REF])
    sh = d.sh.reindex(columns=panel)
    bad = d.bad.reindex(columns=panel).fillna(False)
    uns = d.unsure.reindex(columns=panel).fillna(False)
    fr = {f"fl{L}": flow_frame(sh, bad, L, uns) for L in (5, 21, 63, 126)}
    f21 = fr["fl21"]
    fr["abn"] = f21 - sum(f21.shift(21 * k) for k in range(1, 13)) / 12
    na = d.na.reindex(columns=panel)
    wgt = na.div(na.sum(axis=1, min_count=1), axis=0)
    with np.errstate(divide="ignore", invalid="ignore"):
        fr["naw"] = np.log(wgt / wgt.shift(21)).where(lambda x: np.isfinite(x))
    for L, nm in ((21, "rel1"), (63, "rel3"), (126, "rel6")):
        fr[nm] = (lp - lp.shift(L)).sub(ls - ls.shift(L), axis=0)
    fr["rel12_1"] = (lp.shift(21) - lp.shift(252)).sub(ls.shift(21) - ls.shift(252), axis=0)
    fr["vol60"] = lp.diff().rolling(60, min_periods=40).std()
    vs = d.vol.reindex(columns=panel) / d.sh_raw.reindex(columns=panel)
    vs = vs.where(np.isfinite(vs))
    fr["turn"] = vs.rolling(20, min_periods=10).mean() / vs.rolling(250, min_periods=120).mean()
    prem = d.close.reindex(columns=panel) / d.nav_raw.reindex(columns=panel) - 1
    fr["prem5"] = prem.where(np.isfinite(prem)).rolling(5, min_periods=3).mean()
    return fr


def ml_rows(fr: dict[str, pd.DataFrame], pos: list[int], lag: int = SH_LAG) -> pd.DataFrame:
    """표본 날 위치 s → 특성은 s−lag 줄, 그날 패널 안 순위(빈 값은 0.5). 반환 (s, 티커) × 특성(쓸 수 있는 줄만: fl21·rel1 있음)."""
    parts = []
    for s in pos:
        r = s - lag
        if r < 0:
            continue
        raw = pd.DataFrame({f: fr[f].iloc[r] for f in ML_FEATS})
        ok = raw["fl21"].notna() & raw["rel1"].notna()
        if ok.sum() < 3:
            continue
        rk = raw[ok].rank(pct=True).fillna(0.5)
        rk.index = pd.MultiIndex.from_product([[s], rk.index], names=["pos", "code"])
        parts.append(rk)
    return pd.concat(parts) if parts else pd.DataFrame(columns=ML_FEATS)


def ml_labels(d: Data, panel: list[str], pos: list[int]) -> pd.Series:
    """s+1 종가 → s+22 종가의 SPY 대비 로그 수익, 그날 패널 안 순위."""
    lp = np.log(d.px.reindex(columns=panel)).to_numpy(float)
    ls = np.log(d.px[REF]).to_numpy(float)
    n = len(d.days)
    out = []
    for s in pos:
        a, b = s + 1, s + 1 + LABEL_DAYS
        if b >= n:
            continue
        y = (lp[b] - lp[a]) - (ls[b] - ls[a])
        sr = pd.Series(y, index=panel).dropna()
        if len(sr) < 3:
            continue
        rk = sr.rank(pct=True)
        rk.index = pd.MultiIndex.from_product([[s], rk.index], names=["pos", "code"])
        out.append(rk)
    return pd.concat(out) if out else pd.Series(dtype=float)


def week_end_pos(days: pd.DatetimeIndex) -> list[int]:
    s = pd.Series(np.arange(len(days)), index=days)
    iso = days.isocalendar()
    return sorted(s.groupby([iso.year.to_numpy(), iso.week.to_numpy()]).max().tolist())


def _model(name: str, seed: int, alpha: float = 10.0):
    from sklearn.ensemble import HistGradientBoostingRegressor
    from sklearn.linear_model import Ridge
    from sklearn.neural_network import MLPRegressor
    if name == "ridge":
        return Ridge(alpha=alpha)                                     # 17차 α 10, 18차 α 1.0(설계 #341)
    if name == "hgb":
        return HistGradientBoostingRegressor(max_depth=3, learning_rate=0.05, max_iter=300, min_samples_leaf=50, l2_regularization=1.0,
                                             early_stopping=False, random_state=seed)   # 설계 300그루 고정(기본 'auto'는 1만 줄 넘으면 일찍 멈춤)
    if name == "mlp":
        return MLPRegressor(hidden_layer_sizes=(32, 16), alpha=0.01, early_stopping=True, max_iter=300, random_state=seed)
    raise ValueError(name)


def year_cutoff(days: pd.DatetimeIndex, year: int) -> pd.Timestamp | None:
    """Y년 모델: 라벨이 (Y−1)년 11월 말 마지막 거래일에서 5거래일 앞선 날까지 끝난 표본만."""
    k = days.searchsorted(pd.Timestamp(year - 1, 11, 30), side="right") - 1 - CUT_GAP
    return days[k] if k >= 0 else None


def ml_predict(d: Data, panel: list[str], tradable: list[str], model: str, *, seeds: int = 5, frames: dict | None = None,
               alpha: float = 10.0) -> tuple[dict[int, pd.Series], dict]:
    """결정일 → 거래 업종 점수. 해마다 1월 다시 학습(확장 창). 표본 = 주 마지막 거래일, 라벨 = 다음 21거래일 SPY 대비 수익 순위."""
    fr = frames if frames is not None else ml_frames(d, panel)
    wk = week_end_pos(d.days)
    X = ml_rows(fr, wk)
    y = ml_labels(d, panel, wk)
    tab = X.join(y.rename("y"), how="inner") if len(X) and len(y) else pd.DataFrame()
    if len(tab):
        tab["label_end"] = [d.days[p + 1 + LABEL_DAYS] for p in tab.index.get_level_values("pos")]
    ends = [i for i in month_end_pos(d.days) if i - SH_LAG >= 0]
    D = ml_rows(fr, ends)
    preds, info, fitted = {}, {"years": {}}, {}
    for i in ends:
        Y = d.days[i].year
        if Y not in fitted:
            cut = year_cutoff(d.days, Y)
            tr = tab[tab["label_end"] <= cut] if (cut is not None and len(tab)) else pd.DataFrame()
            need = MLP_MIN_ROWS if model == "mlp" else ML_MIN_ROWS
            if len(tr) <= need:
                fitted[Y] = None
                info["years"][Y] = {"rows": int(len(tr)), "fit": False}
            else:
                ms = []
                for s in range(1 if model == "ridge" else seeds):
                    m = _model(model, SEED + s, alpha)
                    m.fit(tr[ML_FEATS].to_numpy(float), tr["y"].to_numpy(float))
                    ms.append(m)
                fitted[Y] = ms
                info["years"][Y] = {"rows": int(len(tr)), "fit": True, "cutoff": str(cut.date())}
        ms = fitted[Y]
        if ms is None or i not in D.index.get_level_values("pos"):
            continue
        rows = D.xs(i, level="pos")
        rows = rows[rows.index.isin(tradable)]
        if len(rows) < 3:
            continue
        sc = np.mean([m.predict(rows[ML_FEATS].to_numpy(float)) for m in ms], axis=0)
        preds[i] = pd.Series(sc, index=rows.index)
    info["first_pred"] = str(d.days[min(preds)].date()) if preds else None
    info["panel"] = len(panel)
    return preds, info


# ---------------------------------------------------------------- 수익 보기 전 점검(시도 0)

def s0(te: float, years: float, turnover_cost: float, cap: float) -> dict:
    bar = max(S0_FLOOR, MT.expected_max_sr(MAX_CELLS, years))
    mu = bar * te + turnover_cost
    return {"te": te, "years": years, "bar": bar, "turnover_cost": turnover_cost, "mu_star": mu, "cap": cap, "pass": bool(mu <= cap)}


def s1_share(hold_differs: pd.Series) -> float:
    """1년 구간 가운데 기준과 다른 것을 하루라도 든 구간의 비율(결정표만)."""
    h = hold_differs.dropna()
    if not len(h):
        return float("nan")
    ok = []
    for s in W.month_starts(h.index):
        e = s + pd.DateOffset(months=12)
        if e > h.index[-1]:
            break
        ok.append(bool(h.loc[s:e].any()))
    return float(np.mean(ok)) if ok else float("nan")


def precheck_F(d: Data, cell: dict, names: list[str], preds: dict | None = None) -> dict:
    sig = {i: -p for i, p in preds.items()} if preds is not None else signals(d, cell, names)
    nav, st, _ = run_F(d, cell, names, sig=sig)
    live = nav.dropna()
    if len(live) < 260:
        return {"measure": False, "why": "장부가 1년 미만"}
    ex = R13.monthly_ex(live, d.px[REF].reindex(live.index))
    yrs = W.years_between(live.index[0], live.index[-1])
    a = s0(ann_te(ex), yrs, st["traded_per_year"] * cell["cost"], cell["cap"])
    s1 = s1_share(st["_hold"].loc[live.index].any(axis=1))           # 업종을 들면 SPY와 다름
    why = []
    if not a["pass"]:
        why.append(f"S0 μ* {a['mu_star']:.2%} > c {a['cap']:.2%}")
    if not (s1 >= 0.75):
        why.append(f"S1 {s1:.0%} < 75%")
    return {"measure": not why, "s0": a, "s1": s1, "why": "; ".join(why) or "잰다", "traded_per_year": st["traded_per_year"],
            "fee_diff": cell["fee"], "start": str(live.index[0].date())}


def precheck_T1(d: Data, cell: dict) -> dict:
    nav, U, st = run_T1(d, cell)
    live = nav.dropna()
    if len(live) < 260:
        return {"measure": False, "why": "장부가 1년 미만"}
    ex = R13.monthly_ex(live, U.reindex(live.index))
    yrs = W.years_between(live.index[0], live.index[-1])
    a = s0(ann_te(ex), yrs, st["switches_per_year"] * 2 * cell["cost"], cell["cap"])
    s1 = s1_share((st["_hold"].loc[live.index] == "C"))
    why = []
    if not a["pass"]:
        why.append(f"S0 μ* {a['mu_star']:.2%} > c {a['cap']:.2%}")
    if not (s1 >= 0.75):
        why.append(f"S1 {s1:.0%} < 75%")
    return {"measure": not why, "s0": a, "s1": s1, "why": "; ".join(why) or "잰다", "switches_per_year": st["switches_per_year"],
            "start": str(live.index[0].date())}


# ---------------------------------------------------------------- 자료 관문(수익 안 봄)

def _norm(s) -> str:
    return re.sub(r"\s+", "", str(s or "")).upper()


def s2_sectors(kr: pd.DataFrame) -> dict:
    """S2(국내 실행): 2025-06-30까지 마지막 60거래일 기준, 환노출 '미국 S&P500 업종' ETF가 상장 1년 넘고 거래대금 중앙값 ≥ 5천만 원·
    |종가 ÷ NAV − 1| 중앙값 ≤ 0.3%인 업종. 이름·상장·거래대금·NAV만 본다(가격 수익은 안 봄). 로그에는 업종별 수만."""
    if kr is None or kr.empty:
        return {"pass": False, "why": "kr/etf_all 없음", "sectors": [], "t1": {"pass": False}}
    df = kr.assign(date=pd.to_datetime(kr["date"]))
    df = df[df["date"] <= LAST]
    first_seen = df.groupby("code")["date"].min()
    cal = R10.etf_trading_days(df) if (df["code"] == "069500").any() else pd.DatetimeIndex(sorted(df["date"].unique()))   # 휴장일 되풀이 줄 빼기
    days = pd.DatetimeIndex(sorted(set(cal)))[-S2_WIN:]
    recent = df[df["date"].isin(days)]
    up = recent.drop_duplicates("code", keep="last").set_index("code")
    names = up["name"].map(_norm)
    idxn = up["index_name"].map(_norm) if "index_name" in up else pd.Series("", index=up.index)

    def ok_code(c) -> dict:
        g = recent[recent["code"] == c]
        val = pd.to_numeric(g["value"], errors="coerce").median()
        gap = (pd.to_numeric(g["close"], errors="coerce") / pd.to_numeric(g["nav"], errors="coerce") - 1).abs().median()
        old = first_seen.get(c, LAST) <= LAST - pd.DateOffset(years=1)
        return {"old": bool(old), "value": float(val) if val == val else 0.0, "gap": float(gap) if gap == gap else 1.0,
                "ok": bool(old and val >= S2_VALUE and gap <= S2_GAP)}

    def tally(oks: list[dict]) -> dict:
        """후보별 조건 통과 수(진단 — 수만, 이름·코드·값 없음)와 괴리 중앙값 구간별 수."""
        g = [o["gap"] for o in oks]
        return {"후보": len(oks), "자격": sum(o["ok"] for o in oks), "상장1년": sum(o["old"] for o in oks),
                "거래대금": sum(o["value"] >= S2_VALUE for o in oks), "괴리0.3%": sum(o["gap"] <= S2_GAP for o in oks),
                "괴리구간": {"≤0.3%": sum(x <= 0.003 for x in g), "≤0.5%": sum(0.003 < x <= 0.005 for x in g),
                          "≤1%": sum(0.005 < x <= 0.01 for x in g), ">1%": sum(x > 0.01 for x in g)}}

    per, cnt = {}, {}
    for t, words in SECTOR_WORDS.items():
        hits = []
        for c, nm in names.items():
            if "미국" not in nm or "S&P" not in nm + idxn.get(c, ""):
                continue
            if any(x in nm for x in S2_EXCLUDE):
                continue
            if any((re.search(r"(?<![A-Z])IT(?![A-Z])", nm) if w == "IT" else (w in nm)) for w in words):
                hits.append(c)
        oks = [ok_code(c) for c in hits]
        cnt[t] = tally(oks)
        per[t] = any(o["ok"] for o in oks)
    secs = [t for t in SECTORS if per.get(t)]
    sp = [c for c, nm in names.items() if re.search(r"미국S&P500(TR)?(\(합성\))?$", nm) and not any(x in nm for x in S2_EXCLUDE)]
    park = [c for c, nm in names.items() if any(w in nm for w in PARKING_WORDS) and "레버리지" not in nm and "인버스" not in nm]
    sp_o = [ok_code(c) for c in sp]
    sp_ok = sum(1 for o in sp_o if o["old"] and o["value"] >= S2_VALUE)    # T1(설계): S&P500 ETF와 금리형 ETF가 있나 — 괴리 조건은 F·M 업종 그릇에만
    park_ok = sum(1 for c in park if ok_code(c)["old"] and ok_code(c)["value"] >= S2_VALUE)
    return {"pass": len(secs) >= S2_MIN, "sectors": secs, "counts": cnt, "n": len(secs), "days": [str(days[0].date()), str(days[-1].date())] if len(days) else None,
            "t1": {"pass": bool(sp_ok >= 1 and park_ok >= 1), "sp500_ok": int(sp_ok), "parking_ok": int(park_ok), "sp500_tally": tally(sp_o)}}


def fg0(man: dict, d: Data, need: list[str], panel_all: list[str], px_extra: set) -> dict:
    have = {t for t, v in (man or {}).items() if (v or {}).get("rows")}
    miss = [t for t in need if t not in have or t not in d.sh]
    pmiss = [t for t in panel_all if t not in have]
    pxmiss = [t for t in panel_all if t not in d.px and t not in px_extra]
    return {"pass": not miss, "need": len(need), "missing": miss, "panel": len(panel_all), "panel_missing": pmiss, "panel_px_missing": pxmiss}


def fg1(d: Data) -> dict:
    """업종 9개 좌수 시작·빈 날(발견 구간), ProShares 6개(T1 전 구간)."""
    inf = d.info["shares"]
    sec = {t: inf.get(t) for t in CORE9}
    starts = [pd.Timestamp(v["first"]) for v in sec.values() if v]
    miss = max((v["missing"] for v in sec.values() if v), default=1.0)
    last_start = max(starts) if len(starts) == len(CORE9) else None
    if last_start is None:
        fm, why = "×", "업종 9개 좌수 없음"
    elif last_start > FG1_LATEST:
        fm, why = "×", f"시작 {last_start.date()} > 2007-01 → F·M은 재지 않고 설계에 되묻는다"
    elif miss >= MISSING_MAX:
        fm, why = "×", f"빈 날 {miss:.2%} ≥ 1%"
    elif last_start >= FG1_IDEAL:
        fm, why = "△", f"시작 {last_start.date()}(설계 기대 2000-01 전, 되묻기 기준 2007-01 전) → F·M은 그 뒤부터 잰다"
    else:
        fm, why = "○", "2000-01 전부터"
    pro = {t: inf.get(t) for t in LONG2 + INV2}
    t_ok = all(v and pd.Timestamp(v["first"]) <= T1_FIRST_MAX and v["missing"] < MISSING_MAX for v in pro.values())
    return {"pass": fm != "×" or t_ok, "fm": fm, "fm_why": why, "fm_last_start": str(last_start.date()) if last_start is not None else None,
            "fm_missing_max": miss, "t1": bool(t_ok),
            "t1_detail": {t: (v["first"], round(v["missing"], 4)) if v else None for t, v in pro.items()}}


def fg2(raw_shares: dict, tickers: list[str]) -> dict:
    """좌수 × NAV ≈ 순자산(차이 중앙값 ≤ 1%) — 운용사 줄 그대로(같은 날 단위)."""
    out, bad = {}, []
    for t in tickers:
        g = raw_shares.get(t)
        if g is None:
            continue
        g = g[pd.to_datetime(g["date"]) <= LAST]
        j = g.dropna(subset=["shares", "nav", "net_assets"])
        j = j[j["net_assets"] > 0]
        if not len(j):
            out[t] = None
            continue
        m = float((j["shares"] * j["nav"] / j["net_assets"] - 1).abs().median())
        out[t] = round(m, 5)
        if m > NA_GAP_MAX:
            bad.append(t)
    return {"pass": not bad, "bad": bad, "median_gap": out}


def fg3(d: Data, tickers: list[str]) -> dict:
    """분할 고침: 고친·단위만 바뀐·NAV만 뛴·못 고친(그 달 신호 비움)·진짜 큰 설정·좌수 0 줄 수를 적고, 고친 운용사 줄에 (못 고친 날·
    진짜 설정 날 말고) 분할 모양이 남지 않았는지 스스로 확인한다(`_split_left` — 앞 값으로 메운 줄이 아니라 운용사 줄 그대로)."""
    inf = d.info["shares"]
    rows = {t: {"고침": len(inf[t]["fixed"]), "단위만": len(inf[t]["units"]), "NAV만": len(inf[t]["nav_only"]), "못 고침": len(inf[t]["bad"]),
                "좌수만 큰 변화": len(inf[t]["share_jumps"]), "좌수 0 줄": inf[t].get("zero_rows", 0),
                "날": sorted({x[0] for x in inf[t]["fixed"] + inf[t]["units"]} | set(inf[t]["nav_only"]) | set(inf[t]["bad"]) | set(inf[t]["share_jumps"]))}
            for t in tickers if t in inf}
    rows = {t: (v if v["날"] else {k: x for k, x in v.items() if k != "날"}) for t, v in rows.items()}
    left = {t: inf[t].get("left", 0) for t in tickers if t in inf}
    return {"pass": all(v == 0 for v in left.values()), "per": rows, "split_like_left": {k: v for k, v in left.items() if v}}


def fg4(d: Data, kr: pd.DataFrame | None = None) -> dict:
    after = {"prices": int((d.px.index >= SEAL).sum()), "shares": int((d.sh.index >= SEAL).sum()), "fx": int((d.fx.index >= SEAL).sum()),
             "tbill": int((d.tbill.index >= SEAL).sum()), "rate": int((d.rate_kr.index >= SEAL).sum())}
    if kr is not None and len(kr):
        after["kr_etf"] = int((pd.to_datetime(kr["date"]) >= SEAL).sum())
    return {"pass": all(v == 0 for v in after.values()), "rows_after_seal": after}


def _perturb(d: Data, after: int, rng) -> Data:
    """after 위치 뒤 좌수·NAV·순자산·가격·종가·거래량을 열마다 다른 수(음수 포함)로 흔든다."""
    def shake(df: pd.DataFrame) -> pd.DataFrame:
        x = df.copy()
        if after + 1 < len(x):
            mult = rng.uniform(-2.0, 3.0, size=x.shape[1])
            x.iloc[after + 1:] = x.iloc[after + 1:].to_numpy(float) * mult
        return x
    return replace(d, px=shake(d.px), close=shake(d.close), vol=shake(d.vol), sh=shake(d.sh), sh_raw=shake(d.sh_raw), nav=shake(d.nav),
                   nav_raw=shake(d.nav_raw), na=shake(d.na))


def _decisions(d: Data, cs: list[dict], names: list[str], *, lag: int = SH_LAG, panel: list[str] | None = None) -> dict:
    out = {}
    for c in cs:
        if c["kind"] in ("low", "avoid", "abn") and names:
            out[c["name"]] = selections(d, c, names, signals(d, c, names, lag=lag))
        elif c["kind"] == "ssi":
            out[c["name"]] = t1_states(ssi_pct(ssi(d, lag=lag, L=c["L"]), c["hist"]), c["hi"], c["lo"])
    if panel:
        fr = ml_frames(d, panel)
        ends = [i for i in month_end_pos(d.days) if i - lag >= 0]
        out["_ml"] = ml_rows(fr, ends, lag=lag)
    return out


def leak_test(d: Data, cs: list[dict], names: list[str], *, panel: list[str] | None = None, n_dates: int = 3, seed: int = 335) -> dict:
    """FG5: T−2 뒤 자료를 흔들어도 그날까지의 결정·M 특성이 100% 같고, 이틀 당긴 판(T 좌수)은 달라야 한다."""
    rng = np.random.default_rng(seed)
    base = _decisions(d, cs, names, panel=panel)
    ends = month_end_pos(d.days)
    firsts = [min(v) for k, v in base.items() if k != "_ml" and len(v)]
    start = max(firsts) if firsts else len(d.days)                    # 모든 F·T1 칸의 첫 결정 뒤 달에서만 고른다(빈 비교로 넘지 않게)
    ends = np.array([i for i in ends if i >= start])
    pool = ends[len(ends) // 4: -2] if len(ends) > 12 else ends[1:-1]
    picks = sorted(rng.choice(pool, size=min(n_dates, len(pool)), replace=False).tolist()) if len(pool) else []
    same = []
    for i in picks:
        alt = _decisions(_perturb(d, i - SH_LAG, rng), cs, names, panel=panel)
        for k, v in base.items():
            if k == "_ml":
                a = v[v.index.get_level_values("pos") <= i] if len(v) else v
                b = alt[k][alt[k].index.get_level_values("pos") <= i] if len(alt[k]) else alt[k]
                same.append(bool((len(a) == 0 and len(b) == 0) or a.equals(b)))   # 빈 표끼리는 같음(색인 종류만 다를 수 있음)
            else:
                same.append({p: s for p, s in v.items() if p <= i} == {p: s for p, s in alt[k].items() if p <= i})
    shifted = _decisions(d, cs, names, lag=0)
    differs = any(shifted.get(k) != v for k, v in base.items() if k != "_ml")
    return {"pass": bool(all(same) and same and differs), "dates": [str(d.days[i].date()) for i in picks], "checks": len(same),
            "same": int(sum(same)), "shift_differs": bool(differs)}


def data_gates(d: Data, raw: dict, cs: list[dict], *, panel_all: list[str], px_extra: set) -> tuple[dict, dict]:
    s2 = s2_sectors(raw.get("kr"))
    need = list(SECTORS) + [REF] + list(LONG2 + INV2)
    g = {"FG0 받기": fg0(raw.get("manifest") or {}, d, need, panel_all, px_extra), "FG1 기간·빈 날": fg1(d),
         "FG2 좌수×NAV≈순자산": fg2(raw.get("shares") or {}, need), "FG3 분할 고침": fg3(d, need), "FG4 봉인 뒤 0줄": fg4(d, raw.get("kr"))}
    names = [t for t in SECTORS if t in s2["sectors"] and t in d.sh]
    dd = d.cut(DISC_END)
    g["FG5 누수 흔들기"] = leak_test(dd, cs, names, panel=[t for t in panel_all if t in dd.sh and t in dd.px][:12])
    g["FG6 국내 실행(S2)"] = {k: v for k, v in s2.items() if k != "sectors"} | {"sectors": s2["sectors"]}
    g["pass"] = all(g[k]["pass"] for k in ("FG0 받기", "FG2 좌수×NAV≈순자산", "FG3 분할 고침", "FG4 봉인 뒤 0줄", "FG5 누수 흔들기")) and g["FG1 기간·빈 날"]["pass"]
    fam = {"FM": bool(g["FG1 기간·빈 날"]["fm"] != "×" and s2["pass"]), "T": bool(g["FG1 기간·빈 날"]["t1"] and s2["t1"]["pass"])}
    return g, {"names": names, "families": fam, "s2": s2}


# ---------------------------------------------------------------- 판정

def gate_cells(rows: dict, cs: list[dict]) -> dict:
    """발견 관문 1~9. DSR 시도 수 = 이 라운드에서 실제로 잰 칸 수(오류 난 칸 포함)."""
    by = {c["name"]: c for c in cs}
    n = len(rows)
    ok_rows = {k: v for k, v in rows.items() if "error" not in v}
    ex = {k: v["_ex_monthly"] for k, v in ok_rows.items()}
    dsr = MT.dsr_cells(ex, {k: by[k]["family"] for k in ex}, max(n, 1)) if ex else {}
    rw = {}
    fm = [k for k in ex if by[k]["family"] == "FM"]
    if len(fm) >= 2:
        t = MT.romano_wolf(pd.DataFrame({k: ex[k] for k in fm}))
        rw = {k: float(t.loc[k, "p_adj"]) for k in fm}
    out = {}
    for k, r in rows.items():
        if "error" in r:
            out[k] = {"pass": False, "why": r["error"]}
            continue
        c = by[k]
        g = {"1 이긴 비율 ≥ 55%": r["win"] >= WIN_BAR, "2 사슬 > 기준": r["chain_diff"] > 0, "3 DSR ≥ 0.5": (dsr.get(k) or 0) >= DSR_BAR,
             "4 앞·뒤 절반": r["half1"] > 0 and r["half2"] > 0, "5 비용 2배": r["cost_x2"] > 0, "6 최고 12개월 뺌": r["chain_diff_no_block"] > 0,
             "7 5거래일 늦춤": r["delay5"] > 0}
        if c["family"] == "FM":
            g["8 고루 들기보다 높음·하나씩 뺌"] = r["vs_ew"] > 0 and r["loo_min"] > 0
        else:
            g["9 위기 뺌·2020 뒤"] = r["no_crisis"] > 0 and r["post2020"] > 0
        g = {a: bool(b) for a, b in g.items()}
        out[k] = {"pass": all(g.values()), "gates": g, "dsr": dsr.get(k), "rw_p_report": rw.get(k)}
    return {"cells": out, "n_round": n, "bar": {"win": WIN_BAR, "dsr": DSR_BAR}}


def ml_go(mname: str, rows: dict, cs: list[dict]) -> bool:
    """조건부 칸을 잴까(설계): M1 = F 가운데 하나라도 사슬 > 0·이긴 비율 ≥ 50%, M2 = M1 사슬 > 가장 좋은 F, M3 = M2 사슬 > M1. 못 넘으면 N에 안 넣는다."""
    by = {c["name"]: c for c in cs}
    ok = {k: v for k, v in rows.items() if "error" not in v}
    f = {k: v for k, v in ok.items() if by[k]["kind"] in ("low", "avoid", "abn")}
    if mname == "M1_RIDGE":
        return any(v["chain_diff"] > 0 and v["win"] >= 0.50 for v in f.values())
    if mname == "M2_HGB":
        best = max((v["chain_diff"] for v in f.values()), default=float("nan"))
        return "M1_RIDGE" in ok and ok["M1_RIDGE"]["chain_diff"] > best
    if mname == "M3_MLP":
        return "M2_HGB" in ok and "M1_RIDGE" in ok and ok["M2_HGB"]["chain_diff"] > ok["M1_RIDGE"]["chain_diff"]
    return False


def promote(gate: dict, cs: list[dict]) -> dict:
    """확인: FM 가족에서 통과 칸 가운데 DSR이 가장 높은 1칸만 R17C로. T1은 통과(2020 뒤 포함)가 곧 확인."""
    by = {c["name"]: c for c in cs}
    ok = [k for k, v in gate["cells"].items() if v.get("pass")]
    fm = sorted([k for k in ok if by[k]["family"] == "FM"], key=lambda k: -(gate["cells"][k].get("dsr") or 0))
    return {"fm": fm[0] if fm else None, "t1": "T1_SSI" in ok}


# ---------------------------------------------------------------- 확인(R17C)

def confirm(d: Data, cell: dict, names: list[str], *, preds: dict | None = None) -> dict:
    """2019-01~2025-06(손대지 않은 구간)에서 한 번: 사슬 > SPY · 이긴 비율 ≥ 50% · 사슬 > 업종 고루 들기. 결정은 그 앞 자료로 이어서."""
    sig = {i: -p for i, p in preds.items()} if preds is not None else signals(d, cell, names)
    nav, st, sel = run_F(d, cell, names, sig=sig)
    ref = d.px[REF]
    part = nav.loc[CONF_FIRST:].dropna()
    part = part / part.iloc[0]
    r = score(part, ref, cell["cost"])
    ew, _ = book(d.px[names], ew_selections(d, names, min(sel) if sel else None), cost=cell["cost"], fee=cell["fee"])
    ewp = ew.loc[part.index[0]:].dropna()
    wr, _ = pair(part, ref, cell["cost"])
    we, _ = pair(ewp, ref, cell["cost"])
    both = wr.index.intersection(we.index)
    r["vs_ew"] = W.chain_mean(wr.loc[both]) - W.chain_mean(we.loc[both]) if len(both) else float("nan")
    g = {"사슬 > SPY": r["chain_diff"] > 0, "이긴 비율 ≥ 50%": r["win"] >= CONF_WIN_BAR, "사슬 > 고루 들기": r["vs_ew"] > 0}
    r["gates"] = {a: bool(b) for a, b in g.items()}
    r["pass"] = all(r["gates"].values())
    return r


# ---------------------------------------------------------------- 읽기·표·실행

def plain(v):
    return R11.plain(v)


def load_raw(conn, store) -> dict:
    """R2 좌수·추가 가격·KRX ETF(S2) + DB 가격·환율·금리. 2025-07 뒤 줄은 읽자마자 버린다."""
    from quant.ingest import etf_shares as E
    from quant.kr import krx_index as KI

    from .run import load_macro
    man = store.get_json(f"{E.ROOT}/manifest.json", {}) or {}
    shares = {}
    for t in E.SSGA + E.PROSHARES:
        df = E.load(store, t)
        if df is not None and len(df):
            shares[t] = df[pd.to_datetime(df["date"]) <= LAST].copy()
    codes = sorted(set(E.SSGA) | {REF, "QQQ"})                              # QQQ: QLD·QID 분할 비율 추정용
    with conn.cursor() as cur:
        cur.execute("""select i.code, p.date, p.close, p.close * p.adj_factor, p.volume from prices_daily p join instruments i on i.id = p.instrument_id
                       where i.market = 'US' and i.code = any(%s) and p.date <= %s""", (codes, LAST.date()))
        pr = pd.DataFrame(cur.fetchall(), columns=["code", "date", "close", "adj", "volume"])
        cur.execute("""select distinct on (ref_date) ref_date, value from macro_series where series = 'DEXKOUS' and ref_date <= %s
                       order by ref_date, release_date desc""", (LAST.date(),))
        fx = pd.DataFrame(cur.fetchall(), columns=["date", "value"])
    px_extra = set()
    have = set(pr["code"].unique())
    for t in E.SSGA:
        if t in have:
            continue
        f = store.get_frame(f"{E.ROOT}/px/{t}.parquet")
        if f is not None and len(f):
            f = f[pd.to_datetime(f["date"]) <= LAST]
            pr = pd.concat([pr, pd.DataFrame({"code": t, "date": f["date"], "close": f["close"], "adj": f["adj_close"], "volume": f["volume"]})],
                           ignore_index=True)
            px_extra.add(t)
    for c in ("close", "adj", "volume"):
        pr[c] = pd.to_numeric(pr[c], errors="coerce")
    macro = load_macro(conn, ["IR3TIB01KRM156N", "DTB3"])
    rate, rinfo = R10.first_release(macro.get("IR3TIB01KRM156N"))
    rate = rate[rate.index <= LAST]
    tb = macro.get("DTB3")
    tbs = (tb.assign(ref_date=pd.to_datetime(tb["ref_date"])).sort_values(["ref_date", "release_date"]).drop_duplicates("ref_date", keep="last")
           .set_index("ref_date")["value"].astype(float)) if tb is not None and len(tb) else pd.Series(dtype=float)
    tbs = tbs[tbs.index <= LAST]
    kr = KI.load(store, "etf_all")
    if len(kr):
        kr = kr[(pd.to_datetime(kr["date"]) >= pd.Timestamp("2024-01-01")) & (pd.to_datetime(kr["date"]) <= LAST)]
    fxs = fx.set_index(pd.to_datetime(fx["date"]))["value"].astype(float).sort_index() if len(fx) else pd.Series(dtype=float)
    return {"manifest": man, "shares": shares, "prices": pr, "fx": fxs, "rate_kr": rate, "rate_info": rinfo, "tbill": tbs, "kr": kr,
            "px_extra": px_extra}


def table(meta: dict, gates: dict, pre: dict | None = None, rows: dict | None = None, gate: dict | None = None) -> str:
    L = [f"# 17차(설계 #{PLAN_ISSUE}) ETF 좌수(설정·환매) · 코드 {meta.get('code_version')} · 칸 해시 {meta.get('cells_hash')}", "",
         f"잰 칸 {meta.get('measured', 0)} · 누적 N {meta.get('n_trials')} · DSR 시도 수 = 이 라운드에서 잰 칸 수", "", "## 자료 관문(수익 안 봄)", ""]
    for k, v in gates.items():
        if isinstance(v, dict):
            vv = {a: b for a, b in v.items() if a != "pass"}
            L.append(f"- {k}: {'○' if v.get('pass') else '×'} {json.dumps(plain(vv), ensure_ascii=False, default=str)[:2500]}")
    if pre:
        L += ["", "## 수익 보기 전 점검(S0 TE·회전, S1 결정표, S2 국내 실행)", "", "| 칸 | 잼 | 시작 | TE | 회전 비용 | 문턱 | μ* | c | S1 | 이유 |",
              "|---|---|---|---|---|---|---|---|---|---|"]
        for n, p in pre.items():
            a = p.get("s0") or {}
            L.append(f"| {n} | {'○' if p.get('measure') else '×'} | {p.get('start', '—')} | {R11.pct(a.get('te'))} | {R11.pct(a.get('turnover_cost'), 2)} | "
                     f"{a.get('bar', float('nan')):.2f} | {R11.pct(a.get('mu_star'))} | {R11.pct(a.get('cap'))} | {R11.pct(p.get('s1'), 0)} | {p.get('why')} |")
    if rows:
        L += ["", "## 발견(F·M 2006~2018-12 달러, T1 2007~2025-06 원화)", "",
              "| 칸 | 이긴 비율 | 사슬 차이 | DSR | 앞 절반 | 뒤 절반 | 비용 2배 | 12개월 뺌 | 5일 늦춤 | 8 고루 들기 대비 | 8 하나씩 뺀 최소 | 9 위기 뺌 | 9 2020 뒤 | TE | 통과 |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
        for n, r in rows.items():
            if "error" in r:
                L.append(f"| {n} | 오류: {r['error']} |")
                continue
            g = (gate or {}).get("cells", {}).get(n, {})
            dsr = g.get("dsr")
            L.append(f"| {n} | {R11.pct(r['win'], 0)} | {R11.pp(r['chain_diff'])} | {'—' if dsr is None or dsr != dsr else round(dsr, 2)} | "
                     f"{R11.pp(r['half1'])} | {R11.pp(r['half2'])} | {R11.pp(r['cost_x2'])} | {R11.pp(r['chain_diff_no_block'])} | {R11.pp(r['delay5'])} | "
                     f"{R11.pp(r.get('vs_ew'))} | {R11.pp(r.get('loo_min'))} | {R11.pp(r.get('no_crisis'))} | {R11.pp(r.get('post2020'))} | "
                     f"{R11.pct(r['te'])} | {'○' if g.get('pass') else '×'} |")
        L += ["", "보고만: 원화/달러 판·한 달 늦춤·논문 표본 안팎·HAC·Romano-Wolf는 r17.json"]
        if gate:
            L += ["", f"올림: {json.dumps(plain(gate.get('promote')), ensure_ascii=False)}"]
    return "\n".join(L) + "\n"


def _lock_count(conn) -> int:
    if conn is None or not hasattr(conn, "cursor"):
        return 0
    from quant.kr.oneshot import LOCK
    with conn.cursor() as cur:
        cur.execute("select count(*) from experiments where strategy = %s", (KEY + LOCK,))
        return int(cur.fetchone()[0])


def _write(out, name: str, md: str, js: dict) -> None:
    (out / f"{name}.md").write_text(md)
    (out / f"{name}.json").write_text(json.dumps(plain(js), ensure_ascii=False, indent=1, default=str))
    print(md)


def _strip(r: dict) -> dict:
    return {k: v for k, v in r.items() if not k.startswith("_")}


def ml_panel(d: Data, panel_all: list[str]) -> list[str]:
    return [t for t in panel_all if t != REF and t in d.sh and t in d.px and d.px[t].notna().any()]


def run(conn, store, *, ids: set[str], sha: str, out, log=print) -> int:
    """R17_GATES: 자료 관문 + S0·S1·S2(잠금 없음). R17: 관문 → 점검 → 잠금 → 1회 → 판정 → 조건부 M → 기록. R17C: 올린 FM 칸만 확인 1회."""
    from quant.ingest import etf_shares as E
    from quant.kr import oneshot
    from quant.kr.run import fresh_conn
    t_0 = time.time()
    cs = cells()
    by = {c["name"]: c for c in cs}
    meta = {"plan_issue": PLAN_ISSUE, "round": 17, "code_version": sha, "n_trials": PREV_TRIALS, "cells": len(cs), "cells_hash": cells_hash(cs)}
    if "R17C" in ids:
        return run_confirm(conn, store, sha=sha, out=out, log=log, meta=meta)
    reason = os.environ.get("R17_RERUN") or None
    if "R17" in ids and oneshot.taken(conn, KEY) and not reason:
        raise SystemExit(f"{KEY}: 이미 잠겨 있다 — 한 번만 잰다")
    raw = load_raw(conn, store)
    d = build(raw)
    panel_all = [t for t in E.SSGA if t != REF]
    g, fam = data_gates(d, raw, cs, panel_all=panel_all, px_extra=raw.get("px_extra") or set())
    log("자료 관문: " + ("통과" if g["pass"] else "미달") + " " + " ".join(f"{k.split()[0]}={'○' if v.get('pass') else '×'}" for k, v in g.items() if isinstance(v, dict))
        + f" · 가족 {fam['families']}")
    names = fam["names"]
    dd = d.cut(DISC_END)
    pre = None
    if g["pass"]:
        pre = {}
        for c in cs:
            if c["family"] == "FM" and not fam["families"]["FM"]:
                pre[c["name"]] = {"measure": False, "why": "FG1·S2(국내 업종 ETF 7개 미만) → F·M 가족 재지 않음"}
            elif c["family"] == "T" and not fam["families"]["T"]:
                pre[c["name"]] = {"measure": False, "why": "FG1·S2(국내 S&P500·금리형 ETF) 미달 → 재지 않음"}
            elif c["kind"] == "ml":
                pre[c["name"]] = {"measure": False, "conditional": True, "why": f"조건부 — {c['cond']}"}
            elif c["kind"] == "ssi":
                pre[c["name"]] = precheck_T1(d, c)
            else:
                pre[c["name"]] = precheck_F(dd, c, names)
    if not g["pass"] or "R17" not in ids:
        _write(out, "r17", table(meta, g, pre), {"meta": meta, "gates": g, "pre": pre, "families": fam})
        return 0 if (g["pass"] or "R17" not in ids) else 1
    measured = [n for n, p in pre.items() if p.get("measure")]
    excluded = [n for n, p in pre.items() if not p.get("measure") and not p.get("conditional")]
    if not measured:                                                # 잴 칸이 없으면 잠그지 않는다(조건부 M은 잰 F가 있어야 열림)
        meta["note"] = "S0·S1·S2를 넘은 칸 없음 → 잠그지 않고 끝(시도 0)"
        _write(out, "r17", table(meta, g, pre), {"meta": meta, "gates": g, "pre": pre, "families": fam})
        return 0
    ex_hash = hashlib.sha256(",".join(excluded).encode()).hexdigest()[:8]
    if store is not None:
        store.put_json("lab/r17/cells.json", {"hash": meta["cells_hash"], "plan": PLAN_ISSUE, "cells": cs, "pre": plain(pre), "excluded": excluded,
                                              "names": names, "families": fam["families"]})
    conn = fresh_conn(conn)
    before = _lock_count(conn)
    oneshot.acquire(conn, KEY, plan=PLAN_ISSUE, period=PERIOD, sha=sha, data_version=f"cells:{meta['cells_hash']}|excl:{len(excluded)}:{ex_hash}|sectors:{len(names)}",
                    reason=reason)
    rows: dict = {}
    for n in measured:
        try:
            rows[n] = measure_T1(d, by[n]) if by[n]["kind"] == "ssi" else measure_F(dd, by[n], names)
        except Exception as e:  # noqa: BLE001 — 오류 난 칸도 센다
            rows[n] = {"error": f"{type(e).__name__}: {str(e)[:120]}"}
    gate = gate_cells(rows, cs)
    ml_info = {}
    if fam["families"]["FM"]:
        panel = ml_panel(dd, panel_all)
        frames = None
        for mname in ("M1_RIDGE", "M2_HGB", "M3_MLP"):
            c = by[mname]
            if not ml_go(mname, rows, cs):
                pre[mname]["why"] = f"조건 미달({c['cond']}) → 재지 않음(N에 안 넣음)"
                break
            try:
                frames = frames if frames is not None else ml_frames(dd, panel)
                preds, info = ml_predict(dd, panel, names, c["model"], frames=frames)
                ml_info[mname] = info
                pc = precheck_F(dd, c, names, preds=preds) if preds else {"measure": False, "why": "예측 없음"}
                pre[mname] = pc | {"conditional": True}
                if not pc["measure"]:
                    break
                rows[mname] = measure_F(dd, c, names, preds=preds)
            except Exception as e:  # noqa: BLE001
                rows[mname] = {"error": f"{type(e).__name__}: {str(e)[:120]}"}
            gate = gate_cells(rows, cs)
    gate["promote"] = promote(gate, cs)
    n_trials = PREV_TRIALS + len(rows) * (before + 1)
    meta.update({"n_trials": n_trials, "measured": len(rows), "excluded": len(excluded)})
    if reason:
        meta["rerun"] = {"reason": reason, "run_no": before + 1}
    log(f"잰 칸 {len(rows)} · 통과 {sum(1 for v in gate['cells'].values() if v.get('pass'))} · 올림 {gate['promote']} ({time.time() - t_0:.0f}초)")
    if store is not None:
        pm = gate["promote"]
        store.put_json("lab/r17/promote.json", {"plan": PLAN_ISSUE, "cells_hash": meta["cells_hash"], "names": names,
                                                "fm": {"name": pm["fm"], "cell": by[pm["fm"]]} if pm["fm"] else None, "t1": pm["t1"]})
    conn = fresh_conn(conn)
    if conn is not None:
        from quant.lab.registry import DbRegistry, Experiment
        reg = DbRegistry(conn)
        dv = f"etf_shares:{len(raw['shares'])}|sectors:{len(names)}"
        for n, r in rows.items():
            m = _strip(r) | {"gate": plain(gate["cells"].get(n)), "n_trials": n_trials, "n_round": len(rows), "domain": "discovery",
                             "family": by[n]["family"], "hash": by[n]["hash"], "pre": plain(pre.get(n))}
            reg.add(Experiment(f"R17_{n}", by[n]["id"], {"plan": PLAN_ISSUE, "round": 17, "cell": {k: v for k, v in by[n].items() if k != "name"}},
                               PERIOD, dv, sha, plain(m), False))
        conn.commit()
    meta["elapsed_s"] = round(time.time() - t_0)
    _write(out, "r17", table(meta, g, pre, rows, gate), {"meta": meta, "gates": g, "families": fam, "pre": pre, "gate": gate, "ml": ml_info,
                                                         "rows": {n: _strip(r) for n, r in rows.items()}})
    return 0


def run_confirm(conn, store, *, sha: str, out, log=print, meta: dict) -> int:
    """R17C: 올린 FM 칸 1개만, 2019-01~2025-06 한 번(조절값 그대로). 올린 칸이 없으면 돌리지 않는다(확인 구간은 다음 라운드에 남김)."""
    from quant.ingest import etf_shares as E
    from quant.kr import oneshot
    from quant.kr.run import fresh_conn
    prom = (store.get_json("lab/r17/promote.json", {}) or {}) if store is not None else {}
    if not (prom.get("fm") or {}).get("name"):
        print("17차 확인: 올린 F·M 칸 없음 → 돌리지 않는다(확인 구간은 열지 않음)")
        return 0
    key = KEY + "C"
    reason = os.environ.get("R17_RERUN") or None
    if oneshot.taken(conn, key) and not reason:
        raise SystemExit(f"{key}: 이미 잠겨 있다 — 확인은 한 번만")
    cell = prom["fm"]["cell"] | {"name": prom["fm"]["name"]}
    names = prom.get("names") or []
    raw = load_raw(conn, store)
    d = build(raw)
    conn = fresh_conn(conn)
    oneshot.acquire(conn, key, plan=PLAN_ISSUE, period="valid", sha=sha, data_version=f"cell:{cell['name']}:{cell['hash']}", reason=reason)
    preds = None
    if cell["kind"] == "ml":
        panel = ml_panel(d, [t for t in E.SSGA if t != REF])
        preds, _ = ml_predict(d, panel, names, cell["model"])
    r = confirm(d, cell, names, preds=preds)
    log(f"17차 확인 {cell['name']}: {'통과' if r['pass'] else '미달'}")
    if store is not None:
        store.put_json("lab/r17/confirm.json", {"plan": PLAN_ISSUE, "name": cell["name"], "pass": r["pass"], "gates": r["gates"]})
    conn = fresh_conn(conn)
    if conn is not None:
        from quant.lab.registry import DbRegistry, Experiment
        DbRegistry(conn).add(Experiment(f"R17C_{cell['name']}", cell["id"], {"plan": PLAN_ISSUE, "round": 17, "confirm": True}, "valid",
                                        "2019-01~2025-06", sha, plain(_strip(r)), False))
        conn.commit()
    md = "\n".join([f"# 17차 확인(R17C) {cell['name']} — 2019-01~2025-06", "",
                    f"- 이긴 비율 {R11.pct(r['win'], 0)} · 사슬 차이 {R11.pp(r['chain_diff'])} · 고루 들기 대비 {R11.pp(r['vs_ew'])}",
                    f"- 관문: {json.dumps(r['gates'], ensure_ascii=False)} → {'통과' if r['pass'] else '미달'}"]) + "\n"
    _write(out, "r17c", md, {"meta": meta, "cell": cell, "result": _strip(r)})
    return 0
