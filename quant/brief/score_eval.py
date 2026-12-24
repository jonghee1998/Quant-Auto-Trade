"""뉴스 점수 평가(사전 등록 docs/NEWS_SCORE_EVAL.md) — 수익 계층.

순수 함수만 둔다: 장부 줄·시세·거래일 목록을 인자로 받고 DB·R2·인터넷을 부르지 않는다.
공개 결과에는 건수·평균·t·p·판정만 쓴다(종목 코드·이름·뉴스 id는 이 모듈의 반환값 안에만 있고 출력하지 않는다).
"""
from __future__ import annotations

import json
import math
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import numpy as np

# ── 사전 등록 숫자(문서 그대로) ─────────────────────────────────────────
START = "2026-11-29"            # 평가 대상 첫날(KST, brief_date)
END = "2027-05-31"              # 첫 평가 자료 끝
FIRST_EVAL = "2027-06-15"       # 이 날 전에는 수익을 계산하지 않는다
DELAY_EVALS = (("2027-09-15", "2027-08-31"), ("2027-12-15", "2027-11-30"))  # 관문 미달 항목만 미룸: (평가일, 자료 끝)
FINAL_DATA_END = "2027-11-30"   # 12개월로도 모자라면 '판정 불가 — 자료 부족'
CONFIRM_FROM, CONFIRM_START, CONFIRM_END = "2027-12-15", "2027-06-01", "2027-11-30"  # 통과 항목 확인 1회
REMEASURE_FROM, REMEASURE_START, REMEASURE_END = "2027-12-15", "2026-11-29", "2027-11-30"  # 판정 불가(사이) 항목 12개월 재측정
T_PASS, T_REMEASURE, T_FAIL = 2.0, 2.2, 1.0
P_MAX = 0.05
HIT_MIN = 0.5
NS1_MEAN_MIN, NS2_MEAN_MIN = 0.0020, 0.0030       # +0.20%p, +0.30%p
NS6_T_MIN = 1.0
NS7_COST = {"한국": 0.0053, "미국": 0.0036}         # 왕복 비용
TRIALS_BEFORE, TRIALS_ADDED = 327, 8               # 문서 기준 누적 시도 327 → 335

DELAY_MIN = timedelta(minutes=30)  # C0 = T + 30분 이후 첫 종가
HORIZON = 5                        # C5 = C0에서 5거래일 뒤
GONE_WAIT = 20                     # 마지막 거래 뒤 20거래일 시세 없으면 사라짐
GONE_RETURN = -0.5                 # 사라지면 −50%
SIDE_LOOKBACK = 63                 # NS6 강/약: 직전 63거래일 시장 대비
KOSPI_GAP_MAX = 0.05               # 코스피 빈 날 > 5%면 전 기간 KODEX 200
KR_INDEX, KR_INDEX_ALT, US_INDEX = "KOSPI", "069500", "SPY"
NW_LAGS = 5
N_SHUFFLE, SEED = 2000, 20261129
SHIFT_EXCLUDE = 5                  # 시장 순환 밀기에서 |k| ≤ 5 제외
MDE_MULT = 2.8                     # 최소 효과 = 섞은 값 표준편차 × 2.8

GATE_DAYS = 100                    # 점수 있는 날
GATE_STOCK_NONZERO, GATE_STOCK_EACH, GATE_STOCK_BOTH_DAYS, GATE_STOCK_MDE = 1500, 300, 80, 0.0060
GATE_MKT_DAYS, GATE_MKT_EACH, GATE_MKT_MDE = 60, 15, 0.0100
NS2_MDE_UNDECIDABLE = 0.0100       # NS2 최소 효과가 1.0%p보다 크면 '판정 불가'
VERDICTS = ("통과", "미달", "판정 불가")

MARKETS = ("한국", "미국")
_TZ = {"한국": ZoneInfo("Asia/Seoul"), "미국": ZoneInfo("America/New_York")}
_CLOSE = {"한국": time(15, 30), "미국": time(16, 0)}
_ALIAS = {"KR": "한국", "US": "미국"}


def _d(x) -> date:
    if isinstance(x, datetime):
        return x.date()
    if isinstance(x, date):
        return x
    return date.fromisoformat(str(x)[:10])


def _mkt(m: str) -> str:
    return _ALIAS.get(m, m)


def parse_time(x) -> datetime | None:
    """generated_at → 시간대 있는 datetime. 없음·파싱 실패·시간대 없음은 None."""
    if x is None:
        return None
    if isinstance(x, datetime):
        dt = x
    else:
        try:
            dt = datetime.fromisoformat(str(x).strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    if dt.tzinfo is None or dt.tzinfo.utcoffset(dt) is None:
        return None
    return dt


def _bump(c: dict, k: str, n: int = 1) -> None:
    c[k] = c.get(k, 0) + n


# ── (1) 기록 고르기 ─────────────────────────────────────────────────────
def select_records(rows: list[dict], start: str = START, end: str = END, rules: str | None = None) -> tuple[list[dict], dict]:
    """장부 줄 → (평가에 넣을 기록, 뺀·따로 센 건수). 남긴 기록에는 파싱한 시각 'T'와 date형 'brief_date'를 붙인다.

    뺀 이유(한 줄은 처음 걸린 이유 하나로 센다): 기간 밖 · 같은 날 이전 저장 · 규칙 바뀐 뒤(탐색) · 새로 쓰지 않음 · ETF · 주식 아님 ·
    generated_at 없음 · generated_at 시간대 없음 · 빈칸. 넣고 따로 센 것: 옛 기록(fresh 빈칸) · 옛 기록(종류 빈칸).
    """
    lo, hi = _d(start), _d(end)
    c: dict = {}
    latest: dict = {}
    for r in rows:
        bd = _d(r["brief_date"])
        if not lo <= bd <= hi:
            _bump(c, "기간 밖")
            continue
        k = (bd, r["kind"], r["key"])
        order = (parse_time(r.get("saved_at")) or datetime.min.replace(tzinfo=ZoneInfo("UTC")), r.get("id") or 0)
        if k in latest:
            _bump(c, "같은 날 이전 저장")
            if order <= latest[k][0]:
                continue
        latest[k] = (order, r)
    kept = sorted((v[1] for v in latest.values()), key=lambda r: (_d(r["brief_date"]), r["kind"], str(r["key"])))

    versions: dict = {}
    for r in kept:
        _bump(versions, r.get("rules_version") or "옛 기록")
    c["rules_version"] = versions
    base = rules or next((r["rules_version"] for r in kept if r.get("rules_version")), None)
    changed = next((_d(r["brief_date"]) for r in kept if r.get("rules_version") and r["rules_version"] != base), None)
    if changed is not None:
        c["rules_changed_from"] = changed.isoformat()

    out = []
    for r in kept:
        bd = _d(r["brief_date"])
        if changed is not None and bd >= changed:
            _bump(c, "규칙 바뀐 뒤(탐색)")
            continue
        if r["kind"] == "종목":
            if r.get("fresh") is False:
                _bump(c, "새로 쓰지 않음")
                continue
            ik = r.get("item_kind")
            if ik == "ETF":
                _bump(c, "ETF")
                continue
            if ik is not None and ik != "주식":
                _bump(c, "주식 아님")
                continue
        g = r.get("generated_at")
        T = parse_time(g)
        if T is None:
            _bump(c, "generated_at 없음" if g is None or parse_time_loose(g) is None else "generated_at 시간대 없음")
            continue
        if r.get("score") is None:
            _bump(c, "빈칸")
            continue
        if r["kind"] == "종목":
            if r.get("fresh") is None:
                _bump(c, "옛 기록(fresh 빈칸)")
            if r.get("item_kind") is None:
                _bump(c, "옛 기록(종류 빈칸)")
        out.append({**r, "brief_date": bd, "T": T, "market": _mkt(r["market"]) if r.get("market") else r.get("market")})
    return out, c


def parse_time_loose(x) -> datetime | None:
    """시간대가 없어도 읽히는지만 본다(건수 이름을 가르는 데만 쓴다)."""
    if isinstance(x, datetime):
        return x
    try:
        return datetime.fromisoformat(str(x).strip().replace("Z", "+00:00"))
    except ValueError:
        return None


# ── (2) 시작 종가 C0 ────────────────────────────────────────────────────
def close_time(day, market: str) -> datetime:
    """그 시장 정규장 종가 시각(한국 15:30 KST, 미국 16:00 ET — 서머타임은 zoneinfo가 처리)."""
    m = _mkt(market)
    return datetime.combine(_d(day), _CLOSE[m], tzinfo=_TZ[m])


def start_close(T: datetime, market: str, trading_days) -> date | None:
    """T + 30분 이후(같거나 뒤) 처음 오는 거래일 종가의 날짜. 거래일은 시장 기준 시세가 있는 날 목록. 없으면 None."""
    at = T + DELAY_MIN
    for d in sorted(_d(x) for x in trading_days):
        if close_time(d, market) >= at:
            return d
    return None


# ── (3) 한국 기준 지수 ──────────────────────────────────────────────────
def pick_kr_index(kospi_days, kr_days, start: str = START, end: str = END) -> str:
    """평가 기간 한국 거래일(코스피 또는 KODEX 200 시세가 있는 날) 중 코스피가 빈 날이 5%를 넘으면 전 기간 '069500', 아니면 'KOSPI'."""
    lo, hi = _d(start), _d(end)
    days = {_d(x) for x in kr_days} | {_d(x) for x in kospi_days}
    days = {d for d in days if lo <= d <= hi}
    if not days:
        return KR_INDEX
    kospi = {_d(x) for x in kospi_days}
    gap = sum(1 for d in days if d not in kospi) / len(days)
    return KR_INDEX_ALT if gap > KOSPI_GAP_MAX else KR_INDEX


# ── (4) 5거래일 수익 ────────────────────────────────────────────────────
def _price(series: dict, d: date):
    v = series.get(d)
    if v is None:
        return None, None
    if isinstance(v, (tuple, list)):
        return v[0], (v[1] if len(v) > 1 else None)
    return v, None


def forward_return(series: dict, c0, trading_days, n: int = HORIZON, wait: int = GONE_WAIT, gone: float = GONE_RETURN) -> tuple[float | None, str | None]:
    """series: 날짜 → (조정 종가, 거래량) 또는 가격. 반환 (수익, 제외 사유).

    C0 날 값이 없거나 거래량 0 → (None, 'C0 거래 없음'). C5 날 값이 없으면 C0~C5 사이 마지막 시세 가격.
    마지막 시세 뒤 20거래일 동안 시세가 전혀 없으면 −50%. C5(또는 20거래일 기다림)가 아직 오지 않았으면 (None, '기간 미도래').
    """
    series = {_d(k): v for k, v in series.items()}
    days = sorted(_d(x) for x in trading_days)
    c0 = _d(c0)
    p0, v0 = _price(series, c0)
    if p0 is None or v0 == 0 or not p0:
        return None, "C0 거래 없음"
    if c0 not in days:
        return None, "C0 거래 없음"
    i = days.index(c0)
    if i + n >= len(days):
        return None, "기간 미도래"
    p5, _ = _price(series, days[i + n])
    if p5 is not None:
        return p5 / p0 - 1, None
    last = max(j for j in range(i, i + n + 1) if _price(series, days[j])[0] is not None)
    after = days[last + 1:last + 1 + wait]
    if any(_price(series, d)[0] is not None for d in after):
        return _price(series, days[last])[0] / p0 - 1, None
    if len(after) < wait:
        return None, "기간 미도래"
    return gone, None


def past_relative(series: dict, index_series: dict, T: datetime, market: str, trading_days, n: int = SIDE_LOOKBACK) -> float | None:
    """NS6 쪽 가르기: T 시점에 이미 닫힌 마지막 종가까지 직전 n거래일 (종목 수익 − 지수 수익). 시세가 모자라면 None."""
    days = sorted(_d(x) for x in trading_days)
    known = [i for i, d in enumerate(days) if close_time(d, market) <= T]
    if not known or known[-1] - n < 0:
        return None
    e, s = days[known[-1]], days[known[-1] - n]
    sv = {_d(k): v for k, v in series.items()}
    iv = {_d(k): v for k, v in index_series.items()}
    a, b = _price(sv, s)[0], _price(sv, e)[0]
    x, y = _price(iv, s)[0], _price(iv, e)[0]
    if not a or b is None or not x or y is None:
        return None
    return (b / a - 1) - (y / x - 1)


# ── (5) 종목 성적 ───────────────────────────────────────────────────────
def stock_y(records: list[dict], returns: dict, market_returns: dict, demean_by: str | None = None, past: dict | None = None) -> dict:
    """종목 기록(키 'key','market','score','c0') → 줄마다 y와 C0 날별 Y.

    returns: (key, c0) → 종목 r, market_returns: (market, c0) → 시장 r. 수익이 없으면 그 줄은 빼고 건수.
    y = 점수 × (초과수익 − 같은 C0 날·같은 시장(점수 0 포함) 평균 초과수익). Y = 그 C0 날 0 아닌 y 평균(두 시장 함께).
    demean_by='side'(NS6): 평균을 같은 날·같은 시장·같은 쪽(past[(key, c0)] = 직전 63거래일 시장 대비, > 0 강 · 그 밖 약)으로 뺀다.
    past 값이 None이거나 없으면 그 줄은 빼고 '63거래일 시세 없음'으로 센다.
    """
    excluded: dict = {}
    rows = []
    for rec in records:
        if rec.get("score") is None:
            continue
        c0, m = _d(rec["c0"]), _mkt(rec["market"])
        r, mr = returns.get((rec["key"], c0)), market_returns.get((m, c0))
        if r is None or mr is None:
            _bump(excluded, "수익 없음")
            continue
        g = (c0, m)
        if demean_by == "side":
            pv = (past or {}).get((rec["key"], c0))
            if pv is None:
                _bump(excluded, "63거래일 시세 없음")
                continue
            g = (c0, m, "강" if pv > 0 else "약")
        elif demean_by is not None:
            raise ValueError(f"demean_by: {demean_by}")
        rows.append({**rec, "c0": c0, "market": m, "ex": r - mr, "group": g})
    groups: dict = {}
    for x in rows:
        groups.setdefault(x["group"], []).append(x["ex"])
    daily: dict = {}
    for x in rows:
        mean = sum(groups[x["group"]]) / len(groups[x["group"]])
        x["y"] = x["score"] * (x["ex"] - mean)
        if x["score"] != 0:
            daily.setdefault(x["c0"], []).append(x["y"])
    return {"rows": rows, "daily": {d: sum(v) / len(v) for d, v in sorted(daily.items())}, "excluded": excluded}


# ── (6) 시장 성적 ───────────────────────────────────────────────────────
def _sign(x: float) -> int:
    return (x > 0) - (x < 0)


def market_signal(records: list[dict], index_returns: dict) -> dict:
    """뉴스 기록(키 'market','score','c0') + 지수 수익((market, c0) → r, 평가 기간 그 시장 모든 거래일) → 시장·C0 날별 S·y.

    S = 그 날 그 시장 점수 합의 부호(합 0이면 0). y = S × (r − 그 시장 모든 날 r 평균). 수익이 없는 신호 날은 빼고 건수.
    """
    sums: dict = {}
    for rec in records:
        if rec.get("score") is None or rec.get("market") is None:
            continue
        k = (_mkt(rec["market"]), _d(rec["c0"]))
        sums[k] = sums.get(k, 0) + rec["score"]
    means: dict = {}
    for (m, _), r in index_returns.items():
        if r is not None:
            means.setdefault(_mkt(m), []).append(r)
    means = {m: sum(v) / len(v) for m, v in means.items()}
    days, excluded = {}, {}
    for k, s in sorted(sums.items()):
        r = index_returns.get(k)
        if r is None:
            _bump(excluded, "수익 없음")
            continue
        S = _sign(s)
        days[k] = {"S": S, "r": r, "y": S * (r - means[k[0]])}
    return {"days": days, "means": means, "excluded": excluded}


# ── (7) 관문 건수(수익·가격을 받지 않는다) ─────────────────────────────
def gate_counts(records: list[dict], trading_days: dict) -> dict:
    """select_records가 남긴 기록 + 시장별 거래일 날짜 목록 → 관문 NS0 건수. C0는 start_close로 구한다.

    '+1·−1 같은 날'은 같은 C0 날·같은 시장에 +1과 −1이 둘 다 있는 C0 날짜 수(두 시장에서 같은 날짜면 하루로 센다).
    """
    out: dict = {"점수 있는 날": len({_d(r["brief_date"]) for r in records if r.get("score") is not None}), "시작 종가 없음": 0}
    nz = pos = neg = 0
    signs: dict = {}
    sums: dict = {}
    for r in records:
        if r.get("score") is None or r.get("market") is None:
            continue
        m = _mkt(r["market"])
        c0 = start_close(r["T"], m, trading_days.get(m, []))
        if c0 is None:
            out["시작 종가 없음"] += 1
            continue
        if r["kind"] == "종목":
            if r["score"] != 0:
                nz += 1
                pos += r["score"] > 0
                neg += r["score"] < 0
                signs.setdefault((c0, m), set()).add(r["score"])
        elif r["kind"] == "뉴스":
            sums[(m, c0)] = sums.get((m, c0), 0) + r["score"]
    out["종목"] = {"0 아닌 점수": nz, "+1": pos, "−1": neg, "+1·−1 같은 날": len({d for (d, _), s in signs.items() if {1, -1} <= s})}
    mk = {}
    for m in MARKETS:
        ss = [_sign(v) for (mm, _), v in sums.items() if mm == m]
        mk[m] = {"신호 날": sum(1 for s in ss if s), "+날": sum(1 for s in ss if s > 0), "−날": sum(1 for s in ss if s < 0)}
    out["시장"] = mk
    return out


# ═══════════════════════════════════════════════════════════════════════
# 통계·판정 (numpy만): t값 · 무작위 비교 · 최소 효과 · 관문 · 판정 · 전체 평가
# ═══════════════════════════════════════════════════════════════════════
NAN = float("nan")


def _f(x):
    """JSON에 쓸 수 있게: nan·inf → None, numpy 숫자 → float."""
    if x is None:
        return None
    x = float(x)
    return x if math.isfinite(x) else None


# ── (1) t값 ─────────────────────────────────────────────────────────────
def nw_t(x, lags: int = NW_LAGS) -> float:
    """평균의 Newey-West(Bartlett) t. 표본이 시차+2개 미만(또는 3개 미만)이면 nan."""
    a = np.asarray(list(x), dtype=float)
    n = len(a)
    if n < max(lags + 2, 3) or not np.all(np.isfinite(a)):
        return NAN
    if np.ptp(a) == 0:
        return NAN
    e = a - a.mean()
    s = float(e @ e) / n
    for k in range(1, lags + 1):
        s += 2 * (1 - k / (lags + 1)) * float(e[k:] @ e[:-k]) / n
    if not s > 0:
        return NAN
    return float(a.mean() / math.sqrt(s / n))


def weekly_t(dates, x) -> float:
    """ISO 주마다 첫 C0 날 값만 남긴 보통 t(표준편차 ddof=1). 3주 미만이거나 흩어짐이 0이면 nan."""
    first: dict = {}
    for d, v in sorted(zip((_d(d) for d in dates), x), key=lambda p: p[0]):
        iso = d.isocalendar()
        first.setdefault((iso[0], iso[1]), v)
    a = np.asarray(list(first.values()), dtype=float)
    if len(a) < 3 or not np.all(np.isfinite(a)):
        return NAN
    sd = float(a.std(ddof=1))
    if not sd > 0:
        return NAN
    return float(a.mean() / (sd / math.sqrt(len(a))))


def t_stat(dates, x) -> float:
    """둘 중 작은 값. 어느 한쪽이라도 계산할 수 없으면 nan."""
    x = list(x)
    a, b = nw_t(x), weekly_t(dates, x)
    if math.isnan(a) or math.isnan(b):
        return NAN
    return min(a, b)


# ── (2) 무작위 비교(섞은 분포만 돌려준다) ───────────────────────────────
def perm_stock(records_with_r: list[dict], n: int = N_SHUFFLE, seed: int = SEED) -> np.ndarray:
    """같은 C0 날·같은 시장 안에서 점수만 섞어 Y 평균(하루 값의 평균) 분포를 만든다.

    각 기록에 'c0','market','score','ex'(= 종목 r − 시장 r)가 있어야 한다(stock_y의 rows)."""
    rows = [r for r in records_with_r if r.get("score") is not None]
    if not rows or n <= 0:
        return np.array([])
    gkeys = {k: i for i, k in enumerate(sorted({(_d(r["c0"]), _mkt(r["market"])) for r in rows}))}
    dkeys = {k: i for i, k in enumerate(sorted({_d(r["c0"]) for r in rows}))}
    gid = np.array([gkeys[(_d(r["c0"]), _mkt(r["market"]))] for r in rows])
    did = np.array([dkeys[_d(r["c0"])] for r in rows])
    sc = np.array([r["score"] for r in rows], dtype=float)
    ex = np.array([r["ex"] for r in rows], dtype=float)
    o = np.argsort(gid, kind="stable")
    gid, did, sc, ex = gid[o], did[o], sc[o], ex[o]
    gmean = np.bincount(gid, weights=ex) / np.bincount(gid)
    dem = ex - gmean[gid]
    rng = np.random.default_rng(seed)
    nd = len(dkeys)
    out = np.empty(n)
    for i in range(n):
        perm = np.lexsort((rng.random(len(sc)), gid))   # 같은 묶음 안에서만 섞는다(묶음 위치는 그대로)
        sp = sc[perm]
        nz = (sp != 0).astype(float)
        cnt = np.bincount(did, weights=nz, minlength=nd)
        tot = np.bincount(did, weights=sp * dem * nz, minlength=nd)
        ok = cnt > 0
        out[i] = (tot[ok] / cnt[ok]).mean() if ok.any() else NAN
    return out


def perm_market(S, y_base) -> np.ndarray:
    """신호 줄을 날짜 방향으로 순환해 밀어(|k| ≤ 5 제외한 모든 k) 신호 날 y 평균 분포를 만든다.

    S·y_base: 시장 → 거래일 순 배열(dict) 또는 배열 하나. S는 그 날 신호(−1·0·+1, 신호 없는 날 0),
    y_base는 그 날 r − 그 시장 r 평균. 시장은 같은 k로 함께 밀고, 신호가 0이 아닌 날의 y를 두 시장 합쳐 평균한다."""
    if not isinstance(S, dict):
        S, y_base = {"_": S}, {"_": y_base}
    mk = list(S)
    s = {m: np.asarray(S[m], dtype=float) for m in mk}
    y = {m: np.asarray(y_base[m], dtype=float) for m in mk}
    L = max(len(v) for v in s.values())
    out = []
    for k in range(SHIFT_EXCLUDE + 1, L - SHIFT_EXCLUDE):
        tot, cnt = 0.0, 0
        for m in mk:
            if not len(s[m]):
                continue
            sh = np.roll(s[m], k % len(s[m]))
            nz = sh != 0
            tot += float((sh[nz] * y[m][nz]).sum())
            cnt += int(nz.sum())
        if cnt:
            out.append(tot / cnt)
    return np.array(out)


def min_effect(dist) -> float:
    """최소 효과 = 섞은 값 표준편차 × 2.8. 실제 평균은 필요 없다."""
    a = np.asarray(dist, dtype=float)
    a = a[np.isfinite(a)]
    return float(a.std(ddof=1) * MDE_MULT) if len(a) >= 2 else NAN


def p_value(dist, actual: float) -> float:
    """섞은 값 중 실제 이상인 비율."""
    a = np.asarray(dist, dtype=float)
    a = a[np.isfinite(a)]
    if not len(a) or actual is None or math.isnan(actual):
        return NAN
    return float((a >= actual).mean())


# ── (3) 관문 ────────────────────────────────────────────────────────────
def gate(gate_counts: dict, min_effect_stock=None, min_effect_market=None) -> dict:
    """NS1·NS2 각각 {'결정': '열기'|'미룸', '이유': [...]}. 최소 효과가 None이면 건수만 본다(가격 전 1차 관문)."""
    days = gate_counts.get("점수 있는 날", 0)
    s = gate_counts.get("종목", {})
    why1 = [] if days >= GATE_DAYS else [f"점수 있는 날 {days} < {GATE_DAYS}"]
    why2 = list(why1)
    if s.get("0 아닌 점수", 0) < GATE_STOCK_NONZERO:
        why1.append(f"0 아닌 점수 {s.get('0 아닌 점수', 0)} < {GATE_STOCK_NONZERO}")
    for k in ("+1", "−1"):
        if s.get(k, 0) < GATE_STOCK_EACH:
            why1.append(f"{k} {s.get(k, 0)} < {GATE_STOCK_EACH}")
    if s.get("+1·−1 같은 날", 0) < GATE_STOCK_BOTH_DAYS:
        why1.append(f"+1·−1 같은 날 {s.get('+1·−1 같은 날', 0)} < {GATE_STOCK_BOTH_DAYS}")
    if min_effect_stock is not None and not min_effect_stock <= GATE_STOCK_MDE:   # nan도 미룸
        why1.append(f"최소 효과 {min_effect_stock * 100:.2f}%p > {GATE_STOCK_MDE * 100:.2f}%p")
    for m in MARKETS:
        c = gate_counts.get("시장", {}).get(m, {})
        if c.get("신호 날", 0) < GATE_MKT_DAYS:
            why2.append(f"{m} 신호 날 {c.get('신호 날', 0)} < {GATE_MKT_DAYS}")
        for k in ("+날", "−날"):
            if c.get(k, 0) < GATE_MKT_EACH:
                why2.append(f"{m} {k} {c.get(k, 0)} < {GATE_MKT_EACH}")
    if min_effect_market is not None and not min_effect_market <= GATE_MKT_MDE:
        why2.append(f"최소 효과 {min_effect_market * 100:.2f}%p > {GATE_MKT_MDE * 100:.2f}%p")
    return {"NS1": {"결정": "미룸" if why1 else "열기", "이유": why1}, "NS2": {"결정": "미룸" if why2 else "열기", "이유": why2}}


# ── (4) 판정 ────────────────────────────────────────────────────────────
def _num(x) -> bool:
    return x is not None and not (isinstance(x, float) and math.isnan(x))


def verdict(mean, t, p, hit, halves, ns6_mean=None, ns6_t=None, *, min_mean, t_min=T_PASS, mde=None, mde_max=None) -> str:
    """'통과' / '미달' / '판정 불가'. ns6_mean이 주어지면 NS1(NS6 조건 포함). mde·mde_max를 주면 최소 효과가 크면 '판정 불가'(NS2)."""
    if mde is not None and mde_max is not None and not mde <= mde_max:
        return "판정 불가"
    if not _num(mean):
        return "판정 불가"
    if mean <= 0 or (_num(t) and t < T_FAIL):
        return "미달"
    ok = (mean >= min_mean and _num(t) and t >= t_min and _num(p) and p <= P_MAX and _num(hit) and hit > HIT_MIN
          and all(_num(h) and h > 0 for h in halves))
    if ns6_mean is not None:
        ok = ok and _num(ns6_mean) and ns6_mean > 0 and _num(ns6_t) and ns6_t >= NS6_T_MIN
    return "통과" if ok else "판정 불가"


# ── (5) 전체 평가 ───────────────────────────────────────────────────────
def _lookup(src, k):
    return src(k) if callable(src) else (src or {}).get(k, {})


def _mean(v):
    v = [x for x in v if x is not None]
    return sum(v) / len(v) if v else NAN


def _daily_of(rows: list[dict]) -> dict:
    d: dict = {}
    for r in rows:
        if r["score"] != 0:
            d.setdefault(r["c0"], []).append(r["y"])
    return {k: sum(v) / len(v) for k, v in sorted(d.items())}


def _summ(daily: dict) -> dict:
    v = list(daily.values())
    return {"일수": len(v), "평균": _f(_mean(v)), "t": _f(t_stat(list(daily), v)) if v else None}


def _halves(vals: list[float]) -> tuple[float, float]:
    h = len(vals) // 2
    return (_mean(vals[:h]) if h else NAN, _mean(vals[h:]) if len(vals) - h else NAN)


def _closed(g: dict) -> dict:
    return {"관문": g["결정"], "이유": g["이유"], "판정": "판정 불가", "비고": "관문 미달 — 수익을 계산하지 않음(건수만 보고)"}


def evaluate(records, prices, index, trading_days, *, items=("NS1", "NS2"), t_min=T_PASS, out=None,
             n_shuffle=N_SHUFFLE, seed=SEED, window=(START, END)) -> dict:
    """select_records 결과 + 시세 → 결과 dict. prices(key)·index(market)는 날짜 → (종가, 거래량)을 돌려주는 함수(또는 dict).

    순서: 건수 관문 → (미달 항목은 가격 함수를 부르지 않음) → 수익 → 섞은 분포로 최소 효과 → 관문(최소 효과 포함)
    → 관문을 넘은 항목만 실제 평균·t·p·적중률 → 판정. 결과에는 종목 키·뉴스 id를 넣지 않는다."""
    for i in items:
        if i not in ("NS1", "NS2"):
            raise ValueError(f"items: {i}")
    days = {m: sorted(_d(x) for x in trading_days.get(m, [])) for m in MARKETS}
    counts = gate_counts(records, days)
    res: dict = {"누적 시도(문서 기준)": TRIALS_BEFORE + TRIALS_ADDED, "건수": counts, "항목": {},
                 "탐색": {"표시": "탐색 — 통과·미달 판단 근거로 쓰지 않음"}}
    g1 = gate(counts)
    for i in items:
        if g1[i]["결정"] != "열기":
            res["항목"][i] = _closed(g1[i])
    opened = [i for i in items if g1[i]["결정"] == "열기"]
    if opened:
        _evaluate_open(res, opened, records, prices, index, days, counts, t_min, n_shuffle, seed, window)
    if out:
        with open(out, "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
    return res


def _evaluate_open(res, opened, records, prices, index, days, counts, t_min, n_shuffle, seed, window):
    lo, hi = _d(window[0]), _d(window[1])
    excl: dict = {}
    iser = {m: _lookup(index, m) for m in MARKETS}
    iret: dict = {}
    for m in MARKETS:
        for d in days[m]:
            r, why = forward_return(iser[m], d, days[m])
            if r is not None:
                iret[(m, d)] = r
            elif lo <= d <= hi:
                _bump(excl, f"지수 {why}")
    sers: dict = {}
    srecs, nrecs = [], []
    returns: dict = {}
    for r in records:
        if r.get("score") is None or r.get("market") is None:
            continue
        m = _mkt(r["market"])
        c0 = start_close(r["T"], m, days[m])
        if c0 is None:
            continue
        rec = {**r, "market": m, "c0": c0}
        if r["kind"] == "뉴스":
            nrecs.append(rec)
            continue
        if "NS1" not in opened:
            continue
        if r["key"] not in sers:
            sers[r["key"]] = _lookup(prices, r["key"])
        if (r["key"], c0) not in returns:
            ret, why = forward_return(sers[r["key"]], c0, days[m])
            if ret is None:
                _bump(excl, f"종목 {why}")
            returns[(r["key"], c0)] = ret
        if returns[(r["key"], c0)] is not None:
            srecs.append(rec)
    res["제외"] = excl

    # 섞은 분포 → 최소 효과(실제 평균보다 먼저)
    sy = dist_s = mde_s = None
    if "NS1" in opened:
        sy = stock_y(srecs, returns, iret)
        dist_s = perm_stock(sy["rows"], n_shuffle, seed)
        mde_s = min_effect(dist_s)
    sig = dist_m = mde_m = None
    if "NS2" in opened:
        win_ret = {k: v for k, v in iret.items() if lo <= k[1] <= hi}
        sig = market_signal(nrecs, win_ret)
        S, Y = {}, {}
        for m in MARKETS:
            ds = sorted(d for (mm, d) in win_ret if mm == m)
            S[m] = [sig["days"].get((m, d), {}).get("S", 0) for d in ds]
            Y[m] = [win_ret[(m, d)] - sig["means"][m] for d in ds] if m in sig["means"] else [0.0] * len(ds)
        dist_m = perm_market(S, Y)
        mde_m = min_effect(dist_m)
    g2 = gate(counts, mde_s, mde_m)

    if "NS1" in opened:
        res["항목"]["NS1"] = _ns1(g2["NS1"], sy, srecs, returns, iret, sers, iser, days, dist_s, mde_s, t_min, res["탐색"])
    if "NS2" in opened:
        res["항목"]["NS2"] = _ns2(g2["NS2"], sig, dist_m, mde_m, t_min, res["탐색"])


def _ns1(g, sy, srecs, returns, mret, sers, iser, days, dist, mde, t_min, aux) -> dict:
    if g["결정"] != "열기":
        return {**_closed(g), "최소 효과": _f(mde)}
    daily = sy["daily"]
    dates, vals = list(daily), list(daily.values())
    mean = _mean(vals)
    t = t_stat(dates, vals)
    p = p_value(dist, mean)
    nz = [r["y"] for r in sy["rows"] if r["score"] != 0]
    hit = sum(1 for y in nz if y > 0) / len(nz) if nz else NAN
    halves = _halves(vals)
    past = {(r["key"], r["c0"]): past_relative(sers[r["key"]], iser[r["market"]], r["T"], r["market"], days[r["market"]]) for r in srecs}
    s6 = stock_y(srecs, returns, mret, demean_by="side", past=past)
    d6 = s6["daily"]
    m6 = _mean(list(d6.values()))
    t6 = t_stat(list(d6), list(d6.values())) if d6 else NAN
    v = verdict(mean, t, p, hit, halves, m6, t6, min_mean=NS1_MEAN_MIN, t_min=t_min)
    rows = sy["rows"]
    aux["NS3"] = {m: _summ(_daily_of([r for r in rows if r["market"] == m])) for m in MARKETS}
    aux["NS5"] = {"높음·보통": _summ(_daily_of([r for r in rows if r.get("confidence") in ("높음", "보통")])),
                  "낮음": _summ(_daily_of([r for r in rows if r.get("confidence") == "낮음"]))}
    aux["NS6"] = {**_summ(d6), "제외": s6["excluded"]}
    n7 = {}
    for name, sc in (("+1", 1), ("−1", -1)):
        sel = [r for r in rows if r["score"] == sc]
        n7[name] = {"건수": len(sel), "평균 초과": _f(_mean([r["ex"] for r in sel])),
                    "비용 뺀 평균": _f(_mean([r["ex"] - NS7_COST[r["market"]] for r in sel]))}
    aux["NS7"] = n7
    return {"관문": "열기", "이유": [], "일수": len(vals), "평균": _f(mean), "t": _f(t), "p": _f(p), "적중률": _f(hit),
            "앞절반": _f(halves[0]), "뒤절반": _f(halves[1]), "NS6 평균": _f(m6), "NS6 t": _f(t6), "최소 효과": _f(mde),
            "제외": sy["excluded"], "판정": v}


def _ns2(g, sig, dist, mde, t_min, aux) -> dict:
    if g["결정"] != "열기":
        return {**_closed(g), "최소 효과": _f(mde)}
    ents = {k: v for k, v in sig["days"].items() if v["S"] != 0}
    ys = [v["y"] for v in ents.values()]
    mean = _mean(ys)
    bydate: dict = {}
    for (m, d), v in sorted(ents.items(), key=lambda kv: kv[0][1]):
        bydate.setdefault(d, []).append(v["y"])
    dv = {d: sum(v) / len(v) for d, v in bydate.items()}
    t = t_stat(list(dv), list(dv.values()))
    p = p_value(dist, mean)
    hit = sum(1 for y in ys if y > 0) / len(ys) if ys else NAN
    halves = _halves(list(dv.values()))
    v = verdict(mean, t, p, hit, halves, min_mean=NS2_MEAN_MIN, t_min=t_min, mde=mde, mde_max=NS2_MDE_UNDECIDABLE)
    aux["NS4"] = {m: {"신호 날": sum(1 for (mm, _), e in ents.items() if mm == m),
                      "평균": _f(_mean([e["y"] for (mm, _), e in ents.items() if mm == m]))} for m in MARKETS}
    return {"관문": "열기", "이유": [], "일수": len(ys), "평균": _f(mean), "t": _f(t), "p": _f(p), "적중률": _f(hit),
            "앞절반": _f(halves[0]), "뒤절반": _f(halves[1]), "최소 효과": _f(mde), "제외": sig["excluded"], "판정": v}


# ═══════════════════════════════════════════════════════════════════════
# 창 계획: 이번 실행에서 항목(NS1·NS2)마다 무엇을 재는가(문서 '관문'·'판정과 그다음')
# ═══════════════════════════════════════════════════════════════════════
WINDOWS = (("2027-06-15", "2706", "2027-05-31"), ("2027-09-15", "2709", "2027-08-31"), ("2027-12-15", "2712", "2027-11-30"))
LAST_WINDOW = "2712"
ITEMS = ("NS1", "NS2")
MODE_FIRST, MODE_DELAYED, MODE_CONFIRM, MODE_REMEASURE = "첫 평가", "미룬 평가", "확인", "재측정"
DEFER, SHORT = "미룸", "판정 불가 — 자료 부족"


def _parse_result_key(strategy: str):
    """'NSE2706_NS1_RESULT' → ('2706', 'NS1'). 다른 줄은 None."""
    p = str(strategy).split("_")
    if len(p) == 3 and p[0].startswith("NSE") and len(p[0]) == 7 and p[1] in ITEMS and p[2] == "RESULT":
        return p[0][3:], p[1]
    return None


def plan_window(today, prior: list[dict]) -> dict | None:
    """today 이하의 가장 늦은 창(없으면 None)과 항목마다 할 일.

    prior: 앞 결과 줄 [{'strategy': 'NSE2706_NS1_RESULT', 'metrics': {'mode', 'verdict', ...}}, ...].
    반환 {'window', 'date', 'data_end', 'items': {항목: {item, window, mode, start, end, t_min, on_short} 또는 {item, window, skip: 이유}}}.
    on_short = 건수·최소 효과 관문 미달일 때 남길 판정(마지막 창이면 '판정 불가 — 자료 부족', 아니면 '미룸').
    """
    t = _d(today)
    win = None
    for w in WINDOWS:
        if _d(w[0]) <= t:
            win = w
    if win is None:
        return None
    day, key, data_end = win
    order = [w[1] for w in WINDOWS]
    past: dict = {}
    for row in prior or []:
        k = _parse_result_key(row.get("strategy", ""))
        if k is None or k[0] not in order:
            continue
        m = row.get("metrics") or {}
        if isinstance(m, str):
            m = json.loads(m)
        past.setdefault(k[1], []).append((k[0], m))
    last_win = key == LAST_WINDOW
    items = {}
    for it in ITEMS:
        rows = sorted(past.get(it, []), key=lambda p: order.index(p[0]))
        base = {"item": it, "window": key}
        if any(w == key for w, _ in rows):
            items[it] = {**base, "skip": "이번 창에 이미 결과 있음"}
            continue
        rows = [p for p in rows if order.index(p[0]) < order.index(key)]
        todo = {**base, "on_short": SHORT if last_win else DEFER}
        if not rows:
            items[it] = {**todo, "mode": MODE_FIRST if key == order[0] else MODE_DELAYED, "start": START, "end": data_end, "t_min": T_PASS}
            continue
        m = rows[-1][1]
        mode, v = m.get("mode"), m.get("verdict")
        if mode in (MODE_CONFIRM, MODE_REMEASURE):
            items[it] = {**base, "skip": f"닫힘 — {mode}까지 마침({v})"}
        elif v == DEFER:
            items[it] = {**todo, "mode": MODE_DELAYED, "start": START, "end": data_end, "t_min": T_PASS}
        elif v == "통과":
            items[it] = ({**todo, "mode": MODE_CONFIRM, "start": CONFIRM_START, "end": CONFIRM_END, "t_min": T_PASS} if last_win
                         else {**base, "skip": f"통과 — 확인은 {CONFIRM_FROM} 이후 한 번"})
        elif v == "판정 불가":
            items[it] = ({**todo, "mode": MODE_REMEASURE, "start": REMEASURE_START, "end": REMEASURE_END, "t_min": T_REMEASURE} if last_win
                         else {**base, "skip": f"판정 불가 — 12개월 재측정은 {REMEASURE_FROM} 이후 한 번"})
        else:   # 미달 · 판정 불가 — 자료 부족 · 알 수 없는 값 → 닫힘
            items[it] = {**base, "skip": f"닫힘 — {v}"}
    return {"window": key, "date": day, "data_end": data_end, "items": items}


def next_window_date(key: str) -> str | None:
    keys = [w[1] for w in WINDOWS]
    i = keys.index(key)
    return WINDOWS[i + 1][0] if i + 1 < len(WINDOWS) else None
