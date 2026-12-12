"""뉴스·공시 특성표(종목×거래일) — DB news·filings를 기준일 장 마감까지만 읽는다. 읽기 전용.

- 읽는 표: news(시장 열이 없어 출처로 나눔 — quant/ingest/news_check.RULES[market]['sources']),
  filings(market 열). 티커 없는 뉴스·code 없는 공시는 SQL에서 거른다.
- 경계(미래 데이터 금지): published_at·filed_at < min(cutoff_ts(end), now). cutoff_ts는 그 시장 장 마감 시각
  (US 16:00 America/New_York, KR 15:30 Asia/Seoul) — 정각 줄은 다음 거래일 것이라 읽지 않는다.
- 워밍업: start보다 WARMUP_DAYS(120) 달력일 앞부터 읽어 news_abn(이전 60거래일 평균)·filing_recent를 채운다.
  단 달력 지원 시작일(CAL_START)보다 앞으로는 내려가지 않는다(그 직후 구간은 news_abn이 NaN일 수 있음).
- 특성 계산은 기존 함수(news_features.daily_features, filing_features.filing_features)를 그대로 쓴다.
- 출력(main)은 건수·날짜·고정 이름·예외 종류 이름만. 제목·URL·티커·종목 코드·접속 문자열은 쓰지 않는다.
- insert·update·delete·commit을 하지 않는다.
"""
from __future__ import annotations

import argparse
import functools
import os
import re
import sys
from datetime import date, datetime, time, timedelta, timezone
from typing import Callable, Iterable, Mapping
from zoneinfo import ZoneInfo

import pandas as pd

from quant import dbconn
from quant.filing_features import filing_features
from quant.ingest.news_check import RULES as NEWS_RULES
from quant.ingest.news_check import SNAPSHOT_SQL
from quant.news_features import daily_features
from quant.news_sentiment import make_score_fn

COLS = ("news_count", "news_abn", "news_sent", "news_sent_decay", "filing_count", "filing_recent")
MARKETS = ("US", "KR")
WARMUP_DAYS = 120
MAX_SPAN_DAYS = 400
# market_calendar(US 2000~)·kr_calendar(KR 2024~) 지원 첫 해의 1월 1일. 이보다 앞 줄은 읽지 않는다.
CAL_START = {"US": date(2000, 1, 1), "KR": date(2024, 1, 1)}

_TZ = {"US": ZoneInfo("America/New_York"), "KR": ZoneInfo("Asia/Seoul")}
_CLOSE = {"US": time(16, 0), "KR": time(15, 30)}
_COUNT_COLS = ("news_count", "filing_count", "filing_recent")
_NEWS_FIELDS = ("url_hash", "title", "published_at", "tickers")
_FILING_FIELDS = ("receipt_no", "market", "code", "kind", "filed_at")

# 파라미터: sources, since_ts, cutoff_ts
NEWS_SQL = """
select url_hash, title, published_at, tickers
  from news
 where source = any(%(sources)s::text[])
   and cardinality(tickers) > 0
   and published_at >= %(since_ts)s
   and published_at < %(cutoff_ts)s
 order by published_at, url_hash
"""

# 파라미터: market, since_ts, cutoff_ts
FILINGS_SQL = """
select receipt_no, market, code, kind, filed_at
  from filings
 where market = %(market)s
   and code is not null
   and filed_at >= %(since_ts)s
   and filed_at < %(cutoff_ts)s
 order by filed_at, receipt_no
"""


def _check_market(market: str) -> None:
    if market not in MARKETS:
        raise ValueError(f"지원하지 않는 market {market!r}: 'US' 또는 'KR'")


def cutoff_ts(d: date, market: str) -> datetime:
    """그 시장 d일 장 마감 시각(시간대 있음)."""
    _check_market(market)
    return datetime.combine(d, _CLOSE[market], tzinfo=_TZ[market])


def check_range(market: str, start: date, end: date) -> None:
    """start ≤ end, 범위 MAX_SPAN_DAYS일 이하, start ≥ CAL_START[market]가 아니면 ValueError."""
    _check_market(market)
    if start > end:
        raise ValueError("start가 end보다 늦다")
    if (end - start).days > MAX_SPAN_DAYS:
        raise ValueError(f"범위가 {MAX_SPAN_DAYS}일을 넘는다")
    if start < CAL_START[market]:
        raise ValueError("start가 달력 지원 시작일보다 앞이다")


def since_ts(market: str, start: date) -> datetime:
    """읽기 시작 시각: max(start − WARMUP_DAYS, CAL_START)의 00:00(그 시장 시간대)."""
    _check_market(market)
    d = max(start - timedelta(days=WARMUP_DAYS), CAL_START[market])
    return datetime.combine(d, time(0, 0), tzinfo=_TZ[market])


def load(conn, market: str, start: date, end: date, now: datetime | None = None) -> tuple[list[dict], list[dict]]:
    """한 읽기 전용 스냅샷에서 news·filings 줄을 읽어 dict 목록으로. 쓰기·commit 없음."""
    check_range(market, start, end)
    if now is not None and now.tzinfo is None:
        raise ValueError("now는 시간대가 있어야 한다")
    now = now or datetime.now(timezone.utc)
    upper = min(cutoff_ts(end, market), now)
    since = since_ts(market, start)
    news_params = {"sources": sorted(NEWS_RULES[market]["sources"]), "since_ts": since, "cutoff_ts": upper}
    filing_params = {"market": market, "since_ts": since, "cutoff_ts": upper}
    conn.rollback()  # 앞 트랜잭션을 닫는다(쓰기 없음)
    with conn.cursor() as cur:
        cur.execute(SNAPSHOT_SQL)
        cur.execute(NEWS_SQL, news_params)
        news_raw = cur.fetchall() or []
        cur.execute(FILINGS_SQL, filing_params)
        filing_raw = cur.fetchall() or []
    conn.rollback()  # 스냅샷을 닫는다
    news_rows = []
    for r in news_raw:
        d = dict(zip(_NEWS_FIELDS, r))
        d["tickers"] = list(d["tickers"] or [])
        news_rows.append(d)
    filing_rows = [dict(zip(_FILING_FIELDS, r)) for r in filing_raw]
    return news_rows, filing_rows


def _empty() -> pd.DataFrame:
    idx = pd.MultiIndex.from_arrays([pd.Index([], dtype=object), pd.DatetimeIndex([])],
                                    names=["code", "session_date"])
    return pd.DataFrame({c: pd.Series(dtype="float64") for c in COLS}, index=idx)


def _norm_index(df: pd.DataFrame) -> pd.DataFrame:
    """인덱스를 (code[str], session_date[자정 Timestamp, 시간대 없음])로."""
    codes = df.index.get_level_values(0).astype(str)
    days = pd.DatetimeIndex(df.index.get_level_values(1))
    if days.tz is not None:
        days = days.tz_localize(None)
    out = df.copy()
    out.index = pd.MultiIndex.from_arrays([codes, days.normalize()], names=["code", "session_date"])
    return out


def build(news_rows: Iterable[dict], filing_rows: Iterable[dict], market: str, start: date, end: date,
          score_fn: Callable[[str], float] | None = None) -> pd.DataFrame:
    """종목×거래일 특성표. 인덱스 (code, session_date), 열 COLS, start ≤ session_date ≤ end 행만.

    count류(news_count·filing_count·filing_recent) 빈 칸은 0, news_abn·news_sent·news_sent_decay 빈 칸은 NaN.
    news_sent가 NaN인 행은 news_sent_decay도 NaN. 달력 밖 배정 ValueError는 그대로 올린다.
    행은 뉴스가 있는 날, 공시가 있는 날, 공시 뒤 window 거래일 안(filing_recent 1)인 날만 — 행 유무와 값이
    모두 그날 장 마감까지의 줄로만 정해진다(뒤 공시·뒤 뉴스가 과거 행을 만들거나 바꾸지 않음).
    """
    _check_market(market)
    if score_fn is None:
        score_fn = make_score_fn()
    news = daily_features(list(news_rows), score_fn, market=market)
    fil = filing_features(list(filing_rows), market)
    # filing_features는 코드별 첫 공시~마지막 공시 사이 거래일을 모두 채운다. 그 사이의 '건수 0·최근 0' 행은
    # 뒤 공시가 있어야만 생기므로(미래 공시가 과거 행을 만든다) 지운다. 남는 행(공시일, 공시 뒤 window 안)은
    # 그날까지의 공시만으로 정해진다. 지운 칸은 결합 뒤 0으로 채워지니 값은 같고 행 유무만 시점 기준이 된다.
    if len(fil):
        fil = fil[(fil["filing_count"] > 0) | (fil["filing_recent"] > 0)]
    parts = [_norm_index(x) for x in (news, fil) if len(x)]
    if not parts:
        return _empty()
    df = parts[0] if len(parts) == 1 else parts[0].join(parts[1], how="outer")
    df = df.reindex(columns=list(COLS)).astype("float64")
    for c in _COUNT_COLS:
        df[c] = df[c].fillna(0.0)
    df.loc[df["news_sent"].isna(), "news_sent_decay"] = float("nan")
    days = df.index.get_level_values("session_date")
    df = df[(days >= pd.Timestamp(start)) & (days <= pd.Timestamp(end))].sort_index()
    if df.empty:
        return _empty()
    return df


def as_of(panel: pd.DataFrame, d: date) -> pd.DataFrame:
    """session_date ≤ d인 행만(새 DataFrame)."""
    days = panel.index.get_level_values("session_date")
    out = panel[days <= pd.Timestamp(d)].copy()
    if out.empty and tuple(panel.columns) == COLS:
        return _empty()  # build의 빈 표와 같은 모양(남은 인덱스 수준 정보 없이)
    return out


# ---- 독립 명령 ------------------------------------------------------------------

ARG_ERROR = "인자 오류 → --market US|KR, --start·--end YYYY-MM-DD(start ≤ end, 400일 이내, 달력 지원 시작일 이후)"


class _ArgError(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    """오류 메시지(사용자가 넘긴 값이 들 수 있음)를 쓰지 않고, 종료 대신 _ArgError를 던진다."""

    def error(self, message):  # noqa: ARG002
        raise _ArgError()


# 정확히 YYYY-MM-DD(ASCII 숫자). date.fromisoformat은 20260202·2026-W06-1·전각 숫자 등도 받아 먼저 거른다.
_YMD = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", re.ASCII)


def _date_arg(s: str) -> date:
    if not isinstance(s, str) or not _YMD.fullmatch(s):
        raise argparse.ArgumentTypeError("날짜 아님")
    try:
        return date.fromisoformat(s)
    except (TypeError, ValueError):
        raise argparse.ArgumentTypeError("날짜 아님") from None


def summary_line(market: str, start: date, end: date, panel: pd.DataFrame) -> str:
    """건수·날짜만 든 한 줄(코드·티커·제목 없음)."""
    n = len(panel)
    if n:
        days = panel.index.get_level_values("session_date")
        first, last = days.min().date().isoformat(), days.max().date().isoformat()
        k = panel.index.get_level_values("code").nunique()
    else:
        first = last = "-"
        k = 0
    counts = []
    for c in COLS:
        s = panel[c]
        v = int((s > 0).sum()) if c in _COUNT_COLS else int(s.notna().sum())
        counts.append(f"{c} {v}")
    return (f"TEXT {market} {start.isoformat()}~{end.isoformat()}: 행 {n} · 종목 {k} · 첫 날 {first} · "
            f"마지막 날 {last} · 값 있음 {', '.join(counts)}")


def main(argv: list[str] | None = None, environ: Mapping[str, str] | None = None,
         connector: Callable[[str], object] | None = None, now: datetime | None = None) -> int:
    out = functools.partial(print, flush=True)
    ap = _Parser(prog="python -m quant.text_panel",
                 description="DB news·filings를 기준일 장 마감까지만 읽어 종목×거래일 뉴스·공시 특성표를 만들고 "
                             "건수·날짜만 한 줄로 쓴다(읽기 전용).")
    ap.add_argument("--market", required=True, choices=MARKETS)
    ap.add_argument("--start", required=True, type=_date_arg, help="YYYY-MM-DD")
    ap.add_argument("--end", required=True, type=_date_arg, help="YYYY-MM-DD")
    try:
        a = ap.parse_args(argv)
        check_range(a.market, a.start, a.end)
    except (_ArgError, ValueError):
        sys.stderr.write(ARG_ERROR + "\n")
        return 2
    env = os.environ if environ is None else environ
    url = env.get("DATABASE_URL")
    if not url:
        out("건너뜀: DATABASE_URL 없음")
        return 0
    try:
        conn = dbconn.connect(url, connector)
    except dbconn.DbConnectError as e:
        out(str(e))  # 'DB 연결 실패(<종류>)'만 든 고정 형식
        return 1
    except Exception as e:  # noqa: BLE001 — 메시지에 접속 문자열이 들 수 있어 종류만
        out(f"DB 연결 실패({type(e).__name__})")
        return 1
    rc = 1
    try:
        news_rows, filing_rows = load(conn, a.market, a.start, a.end, now=now)
        panel = build(news_rows, filing_rows, a.market, a.start, a.end)
        out(summary_line(a.market, a.start, a.end, panel))
        rc = 0
    except Exception as e:  # noqa: BLE001 — 메시지 원문은 쓰지 않는다
        out(f"특성 계산 실패({type(e).__name__})")
    finally:
        try:
            conn.close()
        except Exception as e:  # noqa: BLE001
            out(f"연결 닫기 실패({type(e).__name__})")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
