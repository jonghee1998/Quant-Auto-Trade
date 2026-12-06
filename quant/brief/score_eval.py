"""뉴스 점수 평가(사전 등록 docs/NEWS_SCORE_EVAL.md) — 수익 계층.

순수 함수만 둔다: 장부 줄·시세·거래일 목록을 인자로 받고 DB·R2·인터넷을 부르지 않는다.
공개 결과에는 건수·평균·t·p·판정만 쓴다(종목 코드·이름·뉴스 id는 이 모듈의 반환값 안에만 있고 출력하지 않는다).
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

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
