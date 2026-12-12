"""뉴스를 숫자 특성으로. 규칙: 미국 동부 16:00 이후 기사는 다음 거래일 것. 유료 AI 없음.

한국(market='KR'): published_at을 Asia/Seoul로 바꿔 15:30 KST 이후(15:30 포함) 기사는 다음 날로 보고,
그 뒤 주말·KRX 휴장일을 건너뛴 첫 거래일(quant/kr_calendar.next_kr_session)에 배정한다.
한국 달력 지원 연도(2024~2027) 밖이면 ValueError.

감성 점수는 주입식(score_fn). 기본은 없음(NaN) — 사전 점수는 quant/news_sentiment.py(LM 형식 읽기 + 한국어 자체 사전)의 make_score_fn을 넘긴다.
미국 정규장 휴장일 반영(quant/market_calendar.py), 조기 폐장은 미반영.
"""
from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta
from typing import Callable, Iterable
from zoneinfo import ZoneInfo

import pandas as pd

from quant.kr_calendar import kr_sessions, next_kr_session
from quant.market_calendar import next_us_session, us_sessions

ET = ZoneInfo("America/New_York")
CLOSE = time(16, 0)
KST = ZoneInfo("Asia/Seoul")
KR_CLOSE = time(15, 30)


def session_date(published_at: str | datetime) -> date:
    """기사가 특성에 반영되는 거래일. 16:00 ET 이후·주말·휴장일 기사는 다음 거래일.

    지원 연도(market_calendar) 검사는 배정 후보 날짜에 적용되며, 범위 밖이면 ValueError.
    """
    t = datetime.fromisoformat(published_at) if isinstance(published_at, str) else published_at
    if t.tzinfo is None:
        raise ValueError("published_at에 시간대가 없다")
    et = t.astimezone(ET)
    d = et.date() + (timedelta(days=1) if et.time() >= CLOSE else timedelta(0))
    return next_us_session(d)


def kr_session_date(published_at: str | datetime) -> date:
    """한국 기사가 특성에 반영되는 KRX 거래일. 15:30 KST 이후·주말·휴장일 기사는 다음 거래일.

    시간대가 없으면 ValueError. 배정 후보 날짜가 한국 달력 지원 범위 밖이면 ValueError.
    """
    t = datetime.fromisoformat(published_at) if isinstance(published_at, str) else published_at
    if t.tzinfo is None:
        raise ValueError("published_at에 시간대가 없다")
    kst = t.astimezone(KST)
    d = kst.date() + (timedelta(days=1) if kst.time() >= KR_CLOSE else timedelta(0))
    return next_kr_session(d)


_MARKETS = {"US": (session_date, us_sessions), "KR": (kr_session_date, kr_sessions)}


def _market_fns(market: str):
    if market not in _MARKETS:
        raise ValueError(f"지원하지 않는 market {market!r}: 'US' 또는 'KR'")
    return _MARKETS[market]


_NORM = re.compile(r"[\W_]+", re.UNICODE)


def norm_title(title: str) -> str:
    return _NORM.sub("", title.lower())


def dedupe(rows: Iterable[dict], market: str = "US") -> list[dict]:
    """같은 URL 또는 같은 거래일·종목의 같은 제목(기호·대소문자 무시)은 하나로.

    market='US'는 16:00 ET, 'KR'은 15:30 KST 경계로 거래일을 정한다.
    """
    to_session, _ = _market_fns(market)
    seen_url: set[str] = set()
    seen_title: set[tuple] = set()
    out = []
    for r in rows:
        d = to_session(r["published_at"])
        tickers = tuple(sorted(r.get("tickers") or [""]))
        key = (d, tickers, norm_title(r["title"]))
        if r["url_hash"] in seen_url or key in seen_title:
            continue
        seen_url.add(r["url_hash"])
        seen_title.add(key)
        out.append({**r, "session_date": d})
    return out


def daily_features(rows: Iterable[dict], score_fn: Callable[[str], float] | None = None,
                   lookback: int = 60, half_life: float = 5.0, market: str = "US") -> pd.DataFrame:
    """종목×거래일 특성: news_count, news_abn(오늘 건수 / 이전 lookback일 평균), news_sent, news_sent_decay.

    결과 인덱스는 (ticker, session_date). 이전 기록이 없으면 news_abn은 NaN.
    market='KR'이면 KRX 거래일(kr_sessions)로 날짜를 채운다.
    """
    _, sessions = _market_fns(market)
    recs = []
    for r in dedupe(rows, market):
        s = score_fn(r["title"]) if score_fn else float("nan")
        for t in r.get("tickers") or []:
            recs.append({"ticker": t, "session_date": pd.Timestamp(r["session_date"]), "sent": s})
    cols = ["news_count", "news_abn", "news_sent", "news_sent_decay"]
    if not recs:
        return pd.DataFrame(columns=cols)
    df = pd.DataFrame(recs)
    g = df.groupby(["ticker", "session_date"]).agg(news_count=("sent", "size"), news_sent=("sent", "mean"))
    out = []
    for t, sub in g.groupby(level=0):
        sub = sub.droplevel(0)
        days = pd.DatetimeIndex(sessions(sub.index.min().date(), sub.index.max().date()))
        sub = sub.reindex(days)
        sub["news_count"] = sub["news_count"].fillna(0)
        prev = sub["news_count"].shift(1).rolling(lookback, min_periods=5).mean()
        sub["news_abn"] = sub["news_count"] / prev.where(prev > 0)
        sub["news_sent_decay"] = sub["news_sent"].fillna(0).ewm(halflife=half_life).mean() if score_fn else float("nan")
        sub = sub[sub["news_count"] > 0]
        sub.index = pd.MultiIndex.from_product([[t], sub.index], names=["ticker", "session_date"])
        out.append(sub[cols])
    return pd.concat(out)
