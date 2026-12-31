"""화면용 하루 요약(payload) 계산 → daily_brief 저장. 화면은 이 JSON만 읽는다.

python -m quant.snapshot  (DATABASE_URL 필요)
값이 없으면 null로 두고 화면이 "—"로 보여준다. 문장은 규칙 기반(유료 AI 없음).
기준일은 종목 대부분이 들어온 날(market.ref_day)이고, 멈춘 지표는 마지막 값만 남기고 변화·신호로 쓰지 않는다(judge).
"""
from __future__ import annotations

import json
import re
import math
import os
import statistics
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

import pandas as pd

from . import dbconn
from . import market as MK
from .ingest import universe as U
from .ingest.filings_check import local_today, weekdays_after
from .kr_calendar import kr_holidays, kr_sessions, next_kr_session
from .market_calendar import us_holidays, us_sessions

FX_KEY = "USDKRW"  # 화면용 원/달러 계열 이름(with_fx가 ECB_USDKRW나 DEXKOUS 중 하나를 이 이름으로 담는다)
ECB_SERIES, FRED_FX_SERIES = "ECB_USDKRW", "DEXKOUS"
ECB_MIN_ROWS = 250
ECB_MAX_LAG_DAYS = 4

QUOTE_DEFS = [  # (id, 이름, 종류, 원천)
    ("spx", "미국 S&P 500 (SPY)", "etf", "SPY"),
    ("ndx", "미국 나스닥 100 (QQQ)", "etf", "QQQ"),
    ("korea", "한국 코스피", "kr", "KOSPI"),
    ("kosdaq", "한국 코스닥", "kr", "KOSDAQ"),
    ("usdkrw", "원/달러 환율", "macro", FX_KEY),
    ("vix", "미국 불안 지수 VIX", "macro", "VIXCLS"),
    ("vkospi", "한국 불안 지수 VKOSPI", "kr", "VKOSPI"),
    ("copper", "구리 (LME 현금가)", "macro", "LME_CU"),
    # 아래 셋은 시장 목록에 안 넣고(searchOnly) '함께 보는 지표'·트렌드 검색에서 들어간다 — 주요 사건을 붙이려고 화면을 만든 지표(2026-12-13)
    ("dollar", "달러 지수 (넓은 범위)", "macro", "DTWEXBGS"),
    ("us10y", "미국 10년 국채 금리", "macro", "DGS10"),
    ("wti", "WTI 유가", "macro", "DCOILWTICO"),
]
KST9 = timezone(timedelta(hours=9))  # 한국 시각(서머타임 없음)
HOME_NEWS_HOURS = 72  # AI 글이 없을 때 홈이 보이는 뉴스의 나이 상한
SEARCH_ONLY ={"copper", "dollar", "us10y", "wti"}  # 시장 화면 목록에는 안 넣고 트렌드 검색·상세로만 본다
KR_INDEX_CODES = ("KOSPI", "KOSDAQ", "KOSPI200", "VKOSPI")
RISK_SERIES = ("VIXCLS", "VXVCLS", "BAMLH0A0HYM2")  # 위험 신호가 쓰는 계열
US_GROUPS = (U.SECTORS, U.US_STOCK_NAMES, U.COUNTRIES)  # 미국 기준일을 정하는 묶음
GAP_DAYS = 14  # 마지막 시세 날 다음 날부터 미리 셈해 두는 날 수(화면 '값이 없는 날' 글의 재료)
STOP_SESSIONS = 3  # 마지막 날과 오늘 사이(양끝 제외) 거래일이 이보다 많으면 멈춤
# 지표(macro) 새 값 대기 규칙 — lib/macroFresh.ts judgeFresh와 같은 숫자(테스트가 비교한다)
FRESH_WINDOW_DAYS = 400
FRESH_MIN_LIMIT_DAYS = 14
FRESH_GAP_MULT = 3


def _f(x) -> float | None:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _ret(s: pd.Series, days: int) -> float | None:
    s = s.dropna()
    return _f((s.iloc[-1] / s.iloc[-1 - days] - 1) * 100) if len(s) > days else None


def quote(qid: str, name: str, s: pd.Series, stale: bool = False) -> dict:
    """stale=True(새 값 대기): 마지막 값만 남기고 변화는 모두 None, 문구는 마지막 날짜로 바꾼다."""
    s = s.dropna()
    z = MK.move_z(s) if len(s) else {"change": None, "std": None}
    q = {"id": qid, "name": name, "value": _f(s.iloc[-1]) if len(s) else None, "change": _f(z["change"]),
         "dailyStd": _f(z["std"]), "m1": _ret(s, 21), "y1": _ret(s, 252)}
    if len(s):
        q["date"] = str(s.index[-1].date())     # 이 값의 날짜(새 값 대기여도). 브리프가 글 날짜와 맞춰 본다
    if qid in ("vix", "vkospi", "usdkrw") and len(s) > 1:
        diff = s.iloc[-1] - s.iloc[-2]
        q["changeText"] = f"{'+' if diff >= 0 else '−'}{abs(diff):.1f}{'원' if qid == 'usdkrw' else ''}"
    if qid == "usdkrw":
        q["unit"] = "원"
    if qid == "vix":
        q["note"] = "보통 15~20 · 30 넘으면 공포"
    if qid == "vkospi":
        q["note"] = "VIX의 한국판(코스피200 옵션 기준)"
    if qid in SEARCH_ONLY:
        q["searchOnly"] = True
    if qid == "copper":
        q["unit"] = "달러/톤"
        q["note"] = "LME 현금가 · 출처 Westmetall · 참고용(다음 날 반영)"
    if qid == "us10y":
        q["unit"] = "%"
        q["note"] = "미국 국채 10년물 금리 · FRED(발표일 기준)"
    if qid == "wti":
        q["unit"] = "달러"
        q["note"] = "서부 텍사스산 원유 1배럴 · FRED(발표일 기준)"
    if qid == "dollar":
        q["note"] = "주요 교역국 통화 대비 달러 가치 · FRED(매주 발표)"
    if stale and len(s):
        q.update(change=None, dailyStd=None, m1=None, y1=None, note=f"새 값을 기다리는 중 · 마지막 {s.index[-1].date()}")
        q.pop("changeText", None)
    return q


def sessions_between(d: date, market: str, now: datetime) -> int:
    """d와 그 시장 현지 오늘 사이(양끝 제외)의 거래일 수. 달력 밖 연도는 평일 수."""
    today = local_today(market, now)
    try:
        return len((kr_sessions if market == "KR" else us_sessions)(d + timedelta(days=1), today - timedelta(days=1)))
    except ValueError:
        return weekdays_after(d, today - timedelta(days=1))


def macro_stale(s: pd.Series, today: date) -> bool:
    """lib/macroFresh.ts judgeFresh와 같은 규칙: 나이 > max(14, 3 × 최근 400일 간격 중앙값)이면 새 값 대기. 간격을 모르면 새 값 대기."""
    days = sorted({x.date() for x in s.dropna().index if x.date() <= today})
    recent = [d for d in days if (today - d).days <= FRESH_WINDOW_DAYS]
    if len(recent) < 2:
        return True
    gap = statistics.median((b - a).days for a, b in zip(recent, recent[1:]))
    limit = max(FRESH_MIN_LIMIT_DAYS, FRESH_GAP_MULT * math.floor(gap + 0.5))  # JS Math.round와 같게
    return (today - days[-1]).days > limit


@dataclass(frozen=True)
class QuoteInput:
    qid: str
    name: str
    label: str  # 공개 로그에 쓰는 이름(지표 id)
    series: pd.Series
    stale: bool
    source: str | None = None  # 원/달러만: 'ecb'|'fred'(화면 출처 줄과 상세가 같은 자료를 쓰게)


@dataclass(frozen=True)
class Judged:
    """기준일과 멈춤 판정. us_day·kr_day는 표를 자를 날, us_ref·kr_ref는 수익률 기준일(시장이 멈췄으면 None)."""
    us_day: pd.Timestamp | None
    kr_day: pd.Timestamp | None
    us_ref: pd.Timestamp | None
    kr_ref: pd.Timestamp | None
    quotes: list[QuoteInput]
    risk: dict[str, tuple[pd.Series, bool]]  # 위험 신호 계열 → (값, 새 값 대기)


def _pick_day(px: pd.DataFrame, groups, market: str, now: datetime | None) -> tuple[pd.Timestamp | None, bool]:
    """(기준일, 시장 멈춤). 공통 기준일이 멈춘 날짜면 한 묶음이라도 들어온 가장 늦은 날로 한 번 다시 잡고 판정한다."""
    day = MK.ref_day(px, groups)
    if day is None or now is None or sessions_between(day.date(), market, now) <= STOP_SESSIONS:
        return day, False
    day = MK.latest_group_day(px, groups)
    return day, sessions_between(day.date(), market, now) > STOP_SESSIONS


def with_fx(macro: dict[str, pd.Series], source: str | None = None) -> tuple[dict[str, pd.Series], str | None]:
    """화면용 원/달러 계열(FX_KEY)을 ECB 또는 DEXKOUS 중 한 쪽 통째로 담은 새 dict와 고른 원천('ecb'|'fred'|None).
    두 계열을 날짜로 이어 붙이지 않는다(재는 시각이 달라 이음매에 가짜 급등락이 생긴다). 받은 dict는 고치지 않는다.
    source가 'ecb'·'fred'이고 그 계열이 비어 있지 않으면 규칙과 상관없이 그것을 쓴다."""
    if FX_KEY in macro:
        return dict(macro), source
    none = pd.Series(dtype=float)
    ecb = macro.get(ECB_SERIES, none).dropna()
    fred = macro.get(FRED_FX_SERIES, none).dropna()
    pick = None
    if source == "ecb" and not ecb.empty:
        pick = "ecb"
    elif source == "fred" and not fred.empty:
        pick = "fred"
    elif ecb.empty and fred.empty:
        pick = None
    elif ecb.empty:
        pick = "fred"
    elif fred.empty:
        pick = "ecb"
    else:
        ok = len(ecb) >= ECB_MIN_ROWS and ecb.index[-1] >= fred.index[-1] - pd.Timedelta(days=ECB_MAX_LAG_DAYS)
        pick = "ecb" if ok else "fred"
    out = dict(macro)
    if pick:
        out[FX_KEY] = (ecb if pick == "ecb" else fred).copy()
    return out, pick


def judge(us_px: pd.DataFrame, macro: dict[str, pd.Series], kr_px: pd.DataFrame | None, kr_names: dict | None,
          kr_etf_names: dict | None, now: datetime | None) -> Judged:
    """기준일과 지표별 새 값 대기 여부. now가 None이면 거래일·나이는 보지 않는다."""
    macro, fx_source = with_fx(macro)
    kr =kr_px if kr_px is not None else pd.DataFrame()
    us_day, us_stop = _pick_day(us_px, US_GROUPS, "US", now)
    kr_day, kr_stop = _pick_day(kr, (kr_names or {}, kr_etf_names or {}), "KR", now)
    us = us_px if us_day is None else us_px.loc[:us_day]
    today = None if now is None else local_today("KR", now)
    none = pd.Series(dtype=float)

    def of_us(code: str) -> tuple[pd.Series, bool]:
        s = us[code].dropna() if code in us else none
        return s, us_stop or us_day is None or s.empty or s.index[-1] < us_day

    def of_kr(code: str) -> tuple[pd.Series, bool]:
        s = kr[code].dropna() if code in kr else none
        return s, (s.empty or (kr_day is not None and s.index[-1] < kr_day)
                   or (now is not None and sessions_between(s.index[-1].date(), "KR", now) > STOP_SESSIONS))

    def of_macro(src: str) -> tuple[pd.Series, bool]:
        s = macro.get(src, none).dropna()
        if today is None or s.empty:
            return s, s.empty
        s = s[s.index <= pd.Timestamp(today)]  # 오늘(KST) 뒤 기준일은 보지 않는다
        return s, macro_stale(s, today)

    items = []
    for qid, name, kind, src in QUOTE_DEFS:
        s, stale = {"etf": of_us, "kr": of_kr, "macro": of_macro}[kind](src)
        label = qid
        if qid == "korea" and s.empty and "EWY" in us:  # 지수가 아직 없으면 EWY(달러 기준)로 대신
            (s, stale), name = of_us("EWY"), "한국 (EWY · 달러 기준)"
            label = qid if s.empty else f"{qid}(EWY)"
        items.append(QuoteInput(qid, name, label, s, stale, fx_source if qid == "usdkrw" else None))
    return Judged(us_day, kr_day, None if us_stop else us_day, None if kr_stop else kr_day, items,
                  {sid: of_macro(sid) for sid in RISK_SERIES})


def waiting_names(j: Judged) -> list[str]:
    """공개 로그용: 새 값 대기이거나 값이 없는 지표 id·위험 신호 계열 이름과 마지막 날짜."""
    rows = [(q.label, q.series, q.stale) for q in j.quotes] + [(sid, s, stale) for sid, (s, stale) in j.risk.items()]
    return [f"{name}(값 없음)" if s.empty else f"{name} {s.index[-1].date()}" for name, s, stale in rows if s.empty or stale]


def _korea_day_if_different(by: dict) -> str:
    """spx·korea의 date가 둘 다 'YYYY-MM-DD'로 읽히고 서로 다르면 '12월 21일에 '(앞 0 없음), 아니면 ''."""
    def read(q):
        v = (q or {}).get("date")
        if not isinstance(v, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
            return None
        try:
            return date.fromisoformat(v)
        except ValueError:
            return None
    us_d, kr_d = read(by.get("spx")), read(by.get("korea"))
    if us_d is None or kr_d is None or us_d == kr_d:
        return ""
    return f"{kr_d.month}월 {kr_d.day}일에 "


def summary_line(quotes: list[dict], waiting: frozenset[str] = frozenset()) -> str:
    """waiting: 새 값 대기인 지표 id — 멈춘 VIX로는 불안감 문장을 만들지 않는다."""
    by = {q["id"]: q for q in quotes}

    def word(q):
        c, sd = (q or {}).get("change"), (q or {}).get("dailyStd")
        if c is None:
            return None
        if round(c, 1) == 0:
            return "거의 그대로"
        size = "크게" if sd and abs(c / sd) >= 2 else "조금"
        return f"{size} {'오름' if c > 0 else '내림'}"
    parts = []
    us, kr = word(by.get("spx")), word(by.get("korea"))
    if us:
        parts.append(f"미국 {us}")
    if kr:
        kr_day = _korea_day_if_different(by)
        parts.append(f"한국 {kr_day}{kr}" if us and kr_day else f"한국 {kr}")
    vix = None if "vix" in waiting else (by.get("vix") or {}).get("value")
    tail = "" if vix is None else (" 불안감(VIX) 공포 수준." if vix >= 30 else " 불안감(VIX) 보통보다 높음." if vix >= 20 else " 불안감(VIX) 낮은 편.")
    head = ", ".join(parts) if parts else "아직 들어온 값 없음"
    return head + "." + tail


def universe_rows(px: pd.DataFrame, names: dict, kind: str, market: str, ref: pd.Timestamp | None) -> list[dict]:
    """ref: 수익률 기준일(None이면 모두 None)."""
    cols = [c for c in names if c in px.columns]
    if not cols:
        return []
    r = MK.returns_at(px[cols], ref)
    return [{"code": c, "name": names[c], "kind": kind, "market": market, "r": [_f(r.loc[c, d]) for d in (21, 63, 126)]} for c in cols]


def _until(px: pd.DataFrame, code: str, ref: pd.Timestamp | None) -> pd.Series:
    """ref까지 자른 값. 기준일에 값이 없으면 빈 계열."""
    if ref is None or code not in px:
        return pd.Series(dtype=float)
    s = px[code].loc[:ref].dropna()
    return s if len(s) and s.index[-1] == ref else s.iloc[:0]


KR_BENCH = "069500"  # KODEX 200 — 코스피200을 따르는 ETF(지수 API 전까지 한국 기준선)
KR_VALUE_DAYS = 20  # 한국 목록을 거래대금으로 줄 세울 때 평균 내는 최근 거래일 수(화면 글도 이 값을 읽는다)
KR_EXCLUDE = ("레버리지", "인버스", "2X", "선물")  # 강한/약한 곳 목록을 배수·역방향 상품이 차지하지 않게


def pick_kr(rows: pd.DataFrame, n_stock: int = 300, n_etf: int = 100) -> tuple[pd.DataFrame, dict, dict]:
    """한국 전 종목(약 4천)에서 화면에 올릴 것만: 최근 KR_VALUE_DAYS거래일 거래대금 상위 주식·ETF.
    rows: code, name, kind(stock/etf), date, close, volume. 반환: (종가 표, 주식 이름, ETF 이름)."""
    if rows.empty:
        return pd.DataFrame(), {}, {}
    rows = rows.assign(date=pd.to_datetime(rows["date"]))
    recent = rows[rows["date"] >= rows["date"].drop_duplicates().nlargest(KR_VALUE_DAYS).min()]
    # 거래량은 분할로 고치지 않으므로 거래대금은 수정 전 종가(raw_close)로 잰다(없으면 close)
    price = recent["raw_close"] if "raw_close" in recent.columns else recent["close"]
    value = (price * recent["volume"].fillna(0)).groupby(recent["code"]).mean()
    meta = rows.drop_duplicates("code", keep="last").set_index("code")
    stocks, etfs = rank_kr(value, meta, n_stock, n_etf)
    keep = set(stocks) | set(etfs) | {KR_BENCH, *KR_INDEX_CODES}
    px = rows[rows["code"].isin(keep)].pivot(index="date", columns="code", values="close").sort_index()
    return px, stocks, etfs


def rank_kr(value: pd.Series, meta: pd.DataFrame, n_stock: int, n_etf: int) -> tuple[dict, dict]:
    """코드별 평균 거래대금(value)과 이름·종류(meta, 인덱스=코드)에서 상위 주식·ETF(레버리지·인버스 ETF 제외)."""
    def top(kind: str, n: int) -> dict:
        codes = [c for c in value.sort_values(ascending=False).index if meta.at[c, "kind"] == kind
                 and not (kind == "etf" and any(w in str(meta.at[c, "name"]) for w in KR_EXCLUDE))][:n]
        return {c: meta.at[c, "name"] or c for c in codes}
    return top("stock", n_stock), top("etf", n_etf)


KR_NEWS_SOURCES = {"naver", "google_news"}
# 시장과 상관없는 기업 홍보(보도자료 배포사)와 종목 추천 낚시형 제목은 홈에서 뺀다
PR_PUBLISHERS = ("globenewswire", "pr newswire", "prnewswire", "business wire", "businesswire", "accesswire",
                 "newsfile", "einpresswire")
CLICKBAIT = re.compile(r"^\d+\s+(ways|reasons|stocks?|things)\b|should you buy|better buy|time to buy|millionaire|"
                       r"(top|best)\s+\d*\s*stocks? to|buy (and|&) hold forever|no-brainer|could soar|i'?m buying",
                       re.IGNORECASE)


# 시장 전체 뉴스(Finnhub general)는 국제 정치 등 일반 뉴스도 섞인다 → 시장 단어가 있는 것만
MARKET_WORDS = re.compile(r"\b(stocks?|shares|equit(y|ies)|wall st(reet)?|s&p|nasdaq|dow|index(es)?|futures|fed|federal reserve|"
                          r"powell|rates?|yields?|treasur(y|ies)|bonds?|inflation|cpi|pce|jobs report|payrolls|unemployment|gdp|"
                          r"recession|earnings|profit|revenue|guidance|oil|crude|gold|dollar|currenc(y|ies)|tariffs?|"
                          r"ipo|markets?|investors?|traders?|rally|sell-?off|selloff|volatility|vix)\b", re.IGNORECASE)
SUFFIX = re.compile(r"\s+-\s+(reuters|cnbc|bloomberg|marketwatch|associated press|ap|wsj)$", re.IGNORECASE)


def _home_ok(x: dict) -> bool:
    pub = (x.get("publisher") or "").lower()
    return not any(p in pub for p in PR_PUBLISHERS) and not CLICKBAIT.search(x["title"])


def pick_news(news: list[dict], n_us: int = 3, n_kr: int = 2) -> list[dict]:
    """홈 뉴스: 최신순으로 미국 n_us·한국 n_kr. 미국은 시장 전체 뉴스를 먼저, 모자라면 종목 뉴스.
    보도자료·낚시형 제목은 빼고, 언론사만 다른 같은 제목은 하나로."""
    from .news_features import norm_title
    seen, kr = set(), []
    us_market, us_ticker = [], []
    for x in news:
        key = norm_title(x["title"])[:30]
        if not key or key in seen or not _home_ok(x):
            continue
        seen.add(key)
        if x.get("source") in KR_NEWS_SOURCES:
            if len(kr) < n_kr:
                kr.append({"title": x["title"], "where": "한국"})
        elif x.get("source") == "finnhub_market":
            if MARKET_WORDS.search(x["title"]):
                us_market.append({"title": SUFFIX.sub("", x["title"]), "where": "미국"})
        else:
            us_ticker.append({"title": x["title"], "where": "미국"})
    return (us_market + us_ticker)[:n_us] + kr


def coverage(universe: list[dict], kr_totals: dict) -> dict:
    """화면 목록이 어떤 기준으로 뽑은 몇 개인지. 한국은 전 종목 중 거래대금 상위(전체 수를 읽었을 때만 total), 미국·나라는 정해 둔 목록."""
    out: dict[str, dict] = {}
    for u in universe:
        k = f"{u['market']}/{u['kind']}"
        out.setdefault(k, {"shown": 0})["shown"] += 1
    vol = f"거래대금(최근 {KR_VALUE_DAYS}거래일 평균)"
    notes = {"KR/주식": f"{vol} 상위", "KR/업종": f"거래대금(최근 {KR_VALUE_DAYS}거래일 평균, 레버리지·인버스 제외) 상위", "US/주식": "미국 대형주",
             "US/업종": "업종 대표·반도체·금·장기 국채 ETF", "W/나라": "나라·지역 대표 ETF"}
    totals = {"KR/주식": "stock", "KR/업종": "etf"}
    for k, v in out.items():
        if k in notes:
            v["note"] = notes[k]
        else:
            v["note"] = "정해 둔 목록"
        if k in totals and kr_totals.get(totals[k]):
            v["total"] = int(kr_totals[totals[k]])  # numpy 정수 → JSON용 int
    return out


def signals(us_px: pd.DataFrame, macro: dict[str, pd.Series]) -> dict:
    """신호등 3가지(지금 상태 표시, 매매 신호 아님). 다 좋으면 green, 2개 yellow, 1개 이하 red. 계산 못 한 건 good=None."""
    spy = us_px["SPY"] if "SPY" in us_px else pd.Series(dtype=float)
    light = MK.trend_light(spy)
    gap = _f(light["gap_pct"])
    trend = {"key": "trend", "title": "추세", "good": None if gap is None else gap >= 0,
             "text": "데이터 부족" if gap is None else
             f"S&P 500이 200일 평균보다 {abs(gap):.1f}% {'위' if gap >= 0 else '아래'} ({'장기 상승 중' if gap >= 0 else '장기 하락 쪽'})"}
    sectors = [c for c in U.SECTORS if c.startswith("XL") and c in us_px]
    br = MK.breadth(us_px[sectors]) if sectors else {"above": 0, "total": 0}
    wide = {"key": "breadth", "title": "폭", "good": None if not br["total"] else br["above"] * 2 >= br["total"],
            "text": "데이터 부족" if not br["total"] else f"업종 {br['total']}개 중 {br['above']}개가 상승 추세" + (
                " (여러 업종이 함께 오르는 장)" if br["above"] * 2 >= br["total"] else " (오르는 업종이 적음)")}
    vix, vxv, hy = (macro.get(k, pd.Series(dtype=float)).dropna() for k in RISK_SERIES)
    parts, known = [], []  # 모르는 쪽은 좋음으로 치지 않는다
    both = vix.index.intersection(vxv.index)  # 발표가 하루 어긋나도 같은 날 값끼리 비교한다
    if len(both):
        calm = bool(vix[both.max()] < vxv[both.max()])
        known.append(calm)
        parts.append("단기 불안(VIX)이 중기보다 " + ("낮음" if calm else "높음 — 당장 불안이 큼"))
    else:
        parts.append("VIX 자료 없음")
    if len(hy) > 21:
        d = float(hy.iloc[-1] - hy.iloc[-22])
        ok = bool(d < 0.3)
        known.append(ok)
        parts.append(f"회사채 위험 가산금리 한 달 {'+' if d >= 0 else '−'}{abs(d):.2f}%p" + ("" if ok else " (빠르게 오름)"))
    else:
        parts.append("회사채 자료 없음")
    good = False if False in known else True if len(known) == 2 else None
    risk = {"key": "risk", "title": "위험", "good": good, "text": " · ".join(parts) if known else "데이터 부족"}
    items = [trend, wide, risk]
    known = [i["good"] for i in items if i["good"] is not None]
    state = None if len(known) < 3 else ("green" if all(known) else "yellow" if sum(known) == 2 else "red")
    return {"state": state, "good": int(sum(known)), "items": items}


def gap_day(d: date, market: str) -> dict:
    """달력으로 아는 것 하나: 토·일이면 {date, closed:"주말"}, 휴장일이면 {date, closed:이름},
    거래일이면 {date, due:그날 값이 들어올 날}, 달력 범위 밖이라 모르면 {date}.
    들어올 날: 미국은 다음 날(미국 장은 한국 시각 다음 날 새벽에 끝나 그날 수집에 들어옴), 한국은 다음 한국 거래일."""
    out = {"date": d.isoformat()}
    if d.weekday() >= 5:
        return {**out, "closed": "주말"}
    try:
        if market == "US":
            name = us_holidays(d.year).get(d)
            due = d + timedelta(days=1)
        else:
            name = kr_holidays(d.year).get(d)
            due = None if name else next_kr_session(d + timedelta(days=1))
    except ValueError:  # 달력 범위 밖은 지어내지 않는다
        return out
    if name:
        return {**out, "closed": name}
    return {**out, "due": due.isoformat()}


def gap_days(last: pd.Timestamp | None, market: str) -> list[dict] | None:
    """마지막 시세 날 다음 날부터 GAP_DAYS일. 마지막 시세 날이 없으면 None. 지금 시각은 쓰지 않는다."""
    if last is None:
        return None
    start = last.date()
    return [gap_day(start + timedelta(days=i), market) for i in range(1, GAP_DAYS + 1)]


def note_round(now: datetime) -> tuple[datetime, datetime]:
    """종목 설명 회차: (이번 회차 시작, 다음 회차 시작). 시작 = 지금보다 앞선 가장 늦은 토요일 낮 12시(한국). 예약·수동 실행 같음."""
    k = now.astimezone(KST9)
    start = (k - timedelta(days=(k.weekday() - 5) % 7)).replace(hour=12, minute=0, second=0, microsecond=0)
    if start >= k:
        start -= timedelta(days=7)
    return start, start + timedelta(days=7)


def build_payload(us_px: pd.DataFrame, macro: dict[str, pd.Series], news: list[dict], kr_px: pd.DataFrame | None = None,
                  kr_names: dict | None = None, as_of: str | None = None, kr_etf_names: dict | None = None,
                  kr_totals: dict | None = None, now: datetime | None = None) -> dict:
    """now(시간대 있음): 멈춘 시장·지표를 가려내는 현재 시각. None이면 거래일·나이 판정을 건너뛴다."""
    j = judge(us_px, macro, kr_px, kr_names, kr_etf_names, now)
    quotes = [quote(q.qid, q.name, q.series, stale=q.stale) for q in j.quotes]
    for q, qi in zip(quotes, j.quotes):
        if qi.source:
            q["source"] = qi.source
    # 추세·폭·신호에는 기준일에 값이 있는 열만(시장이 멈췄으면 빈 표)
    us_now = pd.DataFrame() if j.us_ref is None else us_px.loc[:j.us_ref, us_px.loc[j.us_ref].notna()]
    sectors = [c for c in U.SECTORS if c.startswith("XL") and c in us_now]
    spy = _until(us_px, "SPY", j.us_ref)
    light = MK.trend_light(spy)
    bench_us = [_ret(spy, d) for d in (21, 63, 126)]
    universe = (universe_rows(us_px, U.SECTORS, "업종", "US", j.us_ref) + universe_rows(us_px, U.US_STOCK_NAMES, "주식", "US", j.us_ref)
                + universe_rows(us_px, U.COUNTRIES, "나라", "W", j.us_ref))
    bench_kr = [None, None, None]
    if kr_px is not None and not kr_px.empty:
        universe += (universe_rows(kr_px, kr_etf_names or {}, "업종", "KR", j.kr_ref)
                     + universe_rows(kr_px, kr_names or {}, "주식", "KR", j.kr_ref))
        kospi = _until(kr_px, "KOSPI", j.kr_ref)
        base = kospi if len(kospi) > 126 else _until(kr_px, KR_BENCH, j.kr_ref)
        bench_kr = [_ret(base, d) for d in (21, 63, 126)]
    return {
        "asOf": as_of, "summary": summary_line(quotes, frozenset(q.qid for q in j.quotes if q.stale)), "quotes": quotes,
        "trendLight": {"state": light["state"], "gapPct": _f(light["gap_pct"])},
        "breadth": MK.breadth(us_now[sectors]) if sectors else {"above": 0, "total": 0},
        "signals": signals(us_now, {sid: s.iloc[:0] if stale else s for sid, (s, stale) in j.risk.items()}),
        "coverage": coverage(universe, kr_totals or {}),
        "universe": universe, "bench": {"US": bench_us, "W": bench_us, "KR": bench_kr},
        "priceDays": {"US": None if j.us_ref is None else j.us_ref.date().isoformat(),     # 수익률을 잰 날(멈춘 시장은 null). 종목 글이 어느 시세로 쓰였나 가리는 기준
                      "KR": None if j.kr_ref is None else j.kr_ref.date().isoformat()},
        "gap": {"US": gap_days(j.us_day, "US"), "KR": gap_days(j.kr_day, "KR")},  # 마지막 시세 뒤로 값이 없는 날의 까닭(달력 사실만)
        "news": pick_news(news),
        "notes": {"round": note_round(now or datetime.now(timezone.utc))[0].isoformat(timespec="minutes"),     # 종목 설명: 이번·다음 회차 시작(한국 시각)
                  "next": note_round(now or datetime.now(timezone.utc))[1].isoformat(timespec="minutes")},
    }


def load_kr(conn, days: int = 200) -> pd.DataFrame:
    with conn.cursor() as cur:
        cur.execute("""select i.code, i.name, i.kind, p.date, p.close * p.adj_factor, p.volume, p.close from prices_daily p
                       join instruments i on i.id = p.instrument_id
                       where i.market = 'KR' and (p.date >= current_date - %s
                         or (i.kind = 'index' and p.date >= current_date - 400))""", (days,))  # 지수는 1년 수익률용으로 더 길게
        return pd.DataFrame(cur.fetchall(), columns=["code", "name", "kind", "date", "close", "volume", "raw_close"])


_KR_WINDOW = "(p.date >= current_date - %s or (i.kind = 'index' and p.date >= current_date - 400))"


def kind_totals(rows: list[tuple]) -> dict[str, int]:
    """(종류, 날짜, 종목 수) 줄 → 종류마다 수가 최댓값의 절반 이상인 가장 늦은 날의 수."""
    by: dict[str, dict] = {}
    for kind, day, n in rows:
        by.setdefault(kind, {})[day] = int(n)
    return {k: days[max(d for d, n in days.items() if n * 2 >= max(days.values()))] for k, days in by.items()}


def load_kr_picked(conn, days: int = 200, n_stock: int = 300, n_etf: int = 100) -> tuple[pd.DataFrame, dict, dict, dict]:
    """load_kr + pick_kr와 같은 결과(종가 표, 주식 이름, ETF 이름)에 종류별 종목 수를 더해 돌려준다.
    종목 수는 종류마다 '최근 20일 중 수가 가장 많은 날의 절반 이상인 가장 늦은 날'의 수(지수만 하루 앞서거나 일부만 들어온 날에 줄지 않게).
    전 종목 200일 줄을 가져오지 않고, 거래대금 평균은 DB에서 코드당 한 줄로 계산해 고른 코드의 종가만 읽는다."""
    with conn.cursor() as cur:
        cur.execute(f"""select min(d) from (select distinct p.date as d from prices_daily p
                        join instruments i on i.id = p.instrument_id
                        where i.market = 'KR' and {_KR_WINDOW} order by d desc limit 20) t""", (days,))
        lo = (cur.fetchone() or (None,))[0]
        if lo is None:
            return pd.DataFrame(), {}, {}, {}
        cur.execute("""select i.code, i.name, i.kind, avg(p.close * coalesce(p.volume, 0)) from prices_daily p
                       join instruments i on i.id = p.instrument_id
                       where i.market = 'KR' and p.date >= %s group by i.code, i.name, i.kind""", (lo,))
        recent = cur.fetchall()
        cur.execute("""select i.kind, p.date, count(distinct i.code) from prices_daily p join instruments i on i.id = p.instrument_id
                       where i.market = 'KR' and p.date >= %s group by i.kind, p.date""", (lo,))
        totals = kind_totals(cur.fetchall())
        meta = pd.DataFrame([(c, n, k) for c, n, k, _ in recent], columns=["code", "name", "kind"]).drop_duplicates("code", keep="last").set_index("code")
        value = pd.Series({c: (float(v) if v is not None else float("nan")) for c, _, _, v in recent}, dtype=float).sort_index()
        stocks, etfs = rank_kr(value,meta, n_stock, n_etf)
        keep = sorted(set(stocks) | set(etfs) | {KR_BENCH, *KR_INDEX_CODES})
        cur.execute(f"""select i.code, p.date, p.close * p.adj_factor from prices_daily p
                        join instruments i on i.id = p.instrument_id
                        where i.market = 'KR' and i.code = any(%s) and {_KR_WINDOW}""", (keep, days))
        px = pd.DataFrame(cur.fetchall(), columns=["code", "date", "close"])
    if px.empty:
        return pd.DataFrame(), stocks, etfs, totals
    px = px.assign(date=pd.to_datetime(px["date"])).pivot(index="date", columns="code", values="close").sort_index()
    return px, stocks, etfs, totals


def load_from_db(conn, days: int = 400) -> tuple[pd.DataFrame, dict, list[dict]]:
    with conn.cursor() as cur:
        cur.execute("""select i.code, p.date, p.close * p.adj_factor from prices_daily p join instruments i on i.id = p.instrument_id
                       where i.market = 'US' and p.date >= current_date - %s""", (days,))
        px = pd.DataFrame(cur.fetchall(), columns=["code", "date", "close"])
        cur.execute("""select distinct on (series, ref_date) series, ref_date, value from macro_series
                       where ref_date >= current_date - %s order by series, ref_date, release_date desc""", (days,))
        mc = pd.DataFrame(cur.fetchall(), columns=["series", "date", "value"])
        # 미국 종목 뉴스가 하루 수백 건이라 최신 N건만 보면 다른 소스가 밀려난다 → 소스마다 최신 50건씩
        # 뉴스 수집이 멈춰도 며칠 전 기사가 '오늘 뉴스'로 뜨지 않게 최근 72시간 기사만(앞으로의 시각 제외) — 순위는 그 안에서
        cur.execute("""select title, source, publisher from (
                         select title, source, publisher, published_at,
                                row_number() over (partition by source order by published_at desc) as rn from news
                         where published_at >= now() - make_interval(hours => %s) and published_at <= now()) t
                       where rn <= 50 order by published_at desc""", (HOME_NEWS_HOURS,))
        news = [{"title": t, "source": s, "publisher": p} for t, s, p in cur.fetchall()]
    us = px.pivot(index="date", columns="code", values="close").sort_index() if len(px) else pd.DataFrame()
    us.index = pd.to_datetime(us.index)
    macro = {k: g.set_index(pd.to_datetime(g["date"]))["value"].sort_index() for k, g in mc.groupby("series")} if len(mc) else {}
    return us, macro, news


def save(conn, payload: dict, day: date) -> None:
    with conn.cursor() as cur:
        cur.execute("""insert into daily_brief (date, summary, payload) values (%s, %s, %s)
                       on conflict (date) do update set summary = excluded.summary, generated_at = now(),
                         -- 같은 날 다시 만들어도 AI가 쓴 부분(ai)은 지우지 않는다
                         payload = case when daily_brief.payload ? 'ai'
                                        then excluded.payload || jsonb_build_object('ai', daily_brief.payload -> 'ai')
                                        else excluded.payload end""",
                    (day, payload["summary"], json.dumps(payload, ensure_ascii=False)))
    conn.commit()


def sync_since(conn, payload: dict, out=print) -> None:
    """종목 설명 표(stock_notes)의 since(지금 화면 목록에 계속 있기 시작한 때)를 맞춘다: 목록에 있는데 비어 있거나 줄이 없으면 지금,
    목록에서 빠진 종목은 비움, 이미 있으면 그대로. 목록을 모르면(비어 있음) 건드리지 않는다. 실패해도 요약 저장은 그대로(종류만 적는다)."""
    keys = sorted({f"{u['market']}:{u['code']}" for u in payload.get("universe") or []})
    if not keys:
        return
    try:
        with conn.cursor() as cur:
            cur.executemany("""insert into stock_notes (key, since) values (%s, now())
                               on conflict (key) do update set since = coalesce(stock_notes.since, now())""", [(k,) for k in keys])
            cur.execute("update stock_notes set since = null where since is not null and not (key = any(%s))", (keys,))
        conn.commit()
    except Exception as e:  # noqa: BLE001
        _rollback(conn)
        out(f"::warning title=종목 설명 since 실패::{type(e).__name__}")


def _rollback(conn) -> None:
    try:
        conn.rollback()
    except Exception:  # noqa: BLE001 — 되돌리기 실패가 이미 저장한 요약의 종료 코드를 바꾸지 않게
        pass


def warn_if_older(conn, day: date, out=print) -> None:
    """화면은 daily_brief의 가장 큰 날짜 행을 읽는다 → 새 기준일이 그보다 앞서면 경고만 쓴다(저장은 그대로)."""
    try:
        with conn.cursor() as cur:
            cur.execute("select max(date) from daily_brief")
            latest = (cur.fetchone() or (None,))[0]
        older = latest is not None and latest > day
    except Exception as e:  # noqa: BLE001 — 원문에 접속 정보가 들 수 있어 종류만
        _rollback(conn)  # 실패한 트랜잭션을 닫지 않으면 이어지는 저장이 거부된다
        out(f"::warning title=기준일 비교 못함::{type(e).__name__}")
        return
    if older:
        out(f"::warning title=기준일 뒤로 감::저장된 최신 {latest}, 새 기준일 {day}")


def _save_details_once(conn, payload: dict, day: date) -> tuple[list[str], dict[str, pd.Series]]:
    """상세를 읽고 계산해 저장한다. (로그 줄, 지표별 계열)을 돌려주고, 실패는 예외로 낸다."""
    from . import detail as DT
    from . import events as EV
    kr_codes = [u["code"] for u in payload["universe"] if u["market"] == "KR"] + list(KR_INDEX_CODES) + [KR_BENCH]
    us, kr, macro, fund = DT.load_inputs(conn, kr_codes)
    fav = EV.load_favorites(conn)
    if fav is None and dbconn.is_lost(conn):
        raise ConnectionError("즐겨찾기를 읽다 연결이 끊김")
    failed: list[tuple[str, str]] = []
    details = DT.build(payload, us, kr, macro, fund, fav, failed=failed)
    n = DT.save(conn, details, day, keep_events=fav is None)
    n_fav = sum(1 for k, v in details.items() if "events" in v and not k.startswith("Q:"))
    lines = [f"상세: {n}개 (즐겨찾기 종목 사건 후보 {n_fav}종목)"]
    if failed:  # 공개 로그에는 종목 키를 쓰지 않는다
        kinds = ", ".join(f"{kind} {c}" for kind, c in Counter(kind for _key, kind in failed).most_common())
        lines.append(f"::warning title=상세 일부 실패::{len(failed)}개({kinds})")
    if fav is None:
        lines.append("::warning title=즐겨찾기 못 읽음::이전 사건 후보를 그대로 둠")
    macro, _fx = with_fx(macro, DT.fx_source_of(payload))  # 상세와 같은 원/달러 계열
    qs = {qid: (us.get(src) if kind == "etf" else kr.get(src) if kind == "kr" else macro.get(src)) for qid, _n, kind, src in QUOTE_DEFS}
    return lines, {q: s for q, s in qs.items() if s is not None}


def save_details(conn, payload: dict, day: date, reconnect=None, out=print) -> None:
    """상세 화면 값(item_detail) 저장. 예외를 밖으로 내지 않고 로그 줄로 남긴다(종류 이름만).
    연결이 끊겨 실패했으면 reconnect()로 새로 연결해 처음부터 한 번만 더 한다(Neon은 쉬는 연결을 끊는다)."""
    new = None
    try:
        try:
            lines, series = _save_details_once(conn, payload, day)
        except Exception:  # noqa: BLE001 — 끊긴 연결이 아니면 바깥에서 실패로 남긴다
            _rollback(conn)
            if reconnect is None or not dbconn.is_lost(conn):
                raise
            new = reconnect()
            lines, series = _save_details_once(new, payload, day)
    except Exception as e:  # noqa: BLE001
        if new is not None:
            _rollback(new)
        lines, series = [f"::warning title=상세 실패::{type(e).__name__}", f"상세 실패: {type(e).__name__}"], None
    finally:
        if new is not None:
            _close(new)
    for line in lines:
        out(line)
    if series is None:
        return
    try:  # 지표별 큰 변동일 후보 개수(공개 지수의 개수만, 날짜·값 없음). 이미 저장했으므로 실패해도 상세 실패가 아니다
        from . import events as EV
        line = EV.count_line(EV.counts(series))
    except Exception as e:  # noqa: BLE001
        line = f"::warning title=사건 개수 줄 실패::{type(e).__name__}"
    out(line)


def _close(conn) -> None:
    try:
        conn.close()
    except Exception:  # noqa: BLE001 — 닫기 실패가 이미 저장한 상세를 실패로 만들지 않게
        pass


def run(conn, now: datetime | None = None, out=print, reconnect=None) -> int:
    """reconnect: 상세를 저장하다 연결이 끊겼을 때 새 연결을 여는 함수(없으면 다시 하지 않는다)."""
    now = now or datetime.now(timezone.utc)
    us, macro, news = load_from_db(conn)
    if MK.ref_day(us, US_GROUPS) is None:
        out("시세가 아직 없음 → 건너뜀")
        return 0
    kr_px, kr_stocks, kr_etfs, kr_totals = load_kr_picked(conn)
    j = judge(us, macro, kr_px, kr_stocks, kr_etfs, now)
    day = j.us_day.date()
    payload = build_payload(us, macro, news, kr_px, kr_stocks, as_of=str(day), kr_etf_names=kr_etfs, kr_totals=kr_totals, now=now)
    warn_if_older(conn, day, out)
    save(conn, payload, day)
    sync_since(conn, payload, out)
    out(f"daily_brief {day}: {payload['summary']}")
    out(f"화면 기준일: 미국 {day}, 한국 {'없음' if j.kr_day is None else j.kr_day.date()}")
    waiting = waiting_names(j)
    if waiting:
        out("::warning title=새 값 대기::" + ", ".join(waiting))
    cover: dict[str, int] = {}
    for u in payload["universe"]:
        k = f"{u['market']}/{u['kind']}"
        cover[k] = cover.get(k, 0) + (u["r"][2] is not None)
    out("화면 목록(6개월 수익률 있는 개수): " + ", ".join(f"{k} {v}" for k, v in sorted(cover.items())))
    # 상세가 실패해도 종료 코드는 0: ingest 실행이 실패로 끝나면 brief.yml(아침 브리프)이 돌지 않아 그날 AI 브리프를 잃는다.
    # 홈 요약은 이미 저장됐고, 상세 실패는 save_details가 쓰는 '::warning' 줄로 드러난다.
    save_details(conn, payload, day, reconnect, out)
    return 0


def main() -> int:
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL 없음 → 건너뜀")
        return 0
    with dbconn.connect(url) as conn:
        return run(conn, reconnect=lambda: dbconn.connect(url))


if __name__ == "__main__":
    raise SystemExit(main())
