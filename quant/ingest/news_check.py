"""뉴스 표(news) 점검 규칙 — 읽기 전용.

시장별로 news 행이 수집 규칙(미래 시각 없음, url_hash 32자리 소문자 16진수, http(s) 주소, 빈 제목 없음,
시장별 허용 출처, finnhub 행은 티커 1개 이상, 티커 형식)을 지키는지, 필수 출처에 행이 있는지, 필수 출처의
새 기사가 멈췄는지, 최근 수집이 실패했는지를 건수·날짜로만 판정한다.

- 뉴스 행을 만드는 곳(읽기만): sources.google_news(lang 'ko' → source 'google_news', 'en' → 'google_news_en',
  tickers []), sources.naver_news('naver', tickers []), sources.finnhub_market_news('finnhub_market', tickers []),
  sources.finnhub_news('finnhub', tickers [symbol.upper()]). url_hash는 sources.url_hash = sha256(url.strip())
  16진수 앞 32자리다.
- 시장 구분: news 표에 시장 열이 없어 source로 나눈다. KR = google_news·naver, US = google_news_en·
  finnhub_market·finnhub. 두 시장 출처 밖의 source는 시장과 따로 'ALL' 전역 점검이 bad_source로 한 번 센다
  (--markets 선택과 무관하게; 이름은 출력하지 않는다).
- 필수 출처(키 없이 늘 도는 것): KR google_news, US google_news_en. 선택 출처(키가 있을 때만 돎): naver·
  finnhub·finnhub_market — 행이 0개이거나 오래된 행만 있어도 키를 뺀 정상 상태와 구분할 수 없어 문제로
  세지 않고 줄에 표시만 한다.
- 저장(store.upsert_news)은 같은 url_hash가 다시 오면 tickers만 합치고 source는 처음 값이 남는다. 그래서
  finnhub_market·google_news_en 행에도 티커가 붙을 수 있어 'finnhub이 아닌 행에 티커 있음'은 위반이 아니다.
- 멈춤 기준(필수 출처만, 72시간): 매일 두 번 도는 수집과 주말 뉴스 감소를 감안한다. 정확히 72시간은 정상.
  '마지막 게시 시각이 오래됨'은 '그 출처 이름으로 새로 저장된 기사가 없음'을 뜻하며 수집 실패와 같지 않다
  (같은 url이 다른 출처로 먼저 들어왔을 수 있음). 출처 없음·멈춤은 published_at <= 지금인 행만 본다(미래 허용
  10분 안의 행이 누락·멈춤을 가리지 않게; 10분을 넘는 미래 행은 future가 센다).
- 주소 검사(bad_url): 주소 전체를 앵커로 묶는다 — 스킴은 http/https만, 호스트는 '/ ? # : @'와 공백 글자가
  아닌 글자 1자 이상, 포트는 선택 ':숫자 1~5자리', 그 뒤는 비거나 '/ ? #'로 시작하고 공백 글자가 없어야 한다.
  사용자 정보('user@host')·IPv6 대괄호 호스트는 뉴스 수집 주소에 없으므로 위반으로 센다.
- 빈 제목(empty_title): [:space:] 글자(공백·탭·개행 등)만 있거나 빈 문자열. btrim은 일반 공백만 지워 쓰지 않는다.
- 티커(bad_tickers): finnhub 행의 빈 배열, 또는 원소 중 NULL이나 '^[A-Z0-9.-]{1,10}$'가 아닌 값. unnest는
  다차원 배열도 원소로 펼치므로 그런 행 하나가 시장 집계를 실패시키지 않는다(array_position은 다차원 배열에서
  예외를 내므로 쓰지 않는다).
- 수집 실패는 ingest_runs로 센다(quant/ingest/run.py): KR = source 'naver' 또는 source 'google_news'이고
  dataset이 'en:'으로 시작하지 않음, US = source 'finnhub'(dataset 'market'·티커) 또는 source 'google_news'이고
  dataset이 'en:'으로 시작. LIKE 패턴 'en:%'는 SQL에 글자로 쓰지 않고 파라미터(en_like)로 넘긴다 — 파라미터와
  함께 실행하면 SQL 안의 글자 '%'는 플레이스홀더로 해석되기 때문이다.
- 출력 제한: SQL은 count·max·source만 고른다(title·url·publisher·tickers 원소·dataset·error를 고르지 않는다).
  출처 이름은 RULES에 있는 고정 문자열만 출력한다.
- 시장별 한 스냅샷: 매일 수집은 작업마다 commit한다. Postgres 기본 READ COMMITTED는 select 문장마다 새
  스냅샷을 보므로, 시장마다 rollback → SNAPSHOT_SQL('repeatable read, read only' 트랜잭션의 첫 문장) →
  select들 → rollback 순서로 같은 시점을 읽는다. 전역 점검도 자기 스냅샷에서 따로 돈다.
- insert·update·delete·commit을 하지 않는다.
"""
from __future__ import annotations

import argparse
import functools
import os
import sys
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from .filings_check import RULES as _FC_RULES
from .filings_check import local_today

MARKETS = ("KR", "US")
MAX_DAYS = 89
FUTURE_SLACK = timedelta(minutes=10)  # 게시 시각이 지금보다 이만큼까지 앞서는 것은 시계 차이로 허용
EN_LIKE = "en:%"  # 미국 구글 뉴스 수집 기록의 dataset 접두어 패턴(파라미터로만 넘긴다)

RULES: dict[str, dict] = {
    "KR": {
        "tz": "Asia/Seoul",
        "sources": frozenset({"google_news", "naver"}),
        "required": frozenset({"google_news"}),
        "stale_hours": 72,
        "runs_where": "(source = 'naver' or (source = 'google_news' and dataset not like %(en_like)s::text))",
    },
    "US": {
        "tz": "America/New_York",
        "sources": frozenset({"google_news_en", "finnhub_market", "finnhub"}),
        "required": frozenset({"google_news_en"}),
        "stale_hours": 72,
        "runs_where": "(source = 'finnhub' or (source = 'google_news' and dataset like %(en_like)s::text))",
    },
}

# filings_check.local_today는 filings_check.RULES의 시간대를 쓴다. 두 규칙 표의 시간대가 같아야 그대로 쓸 수 있다.
assert tuple(RULES) == MARKETS
assert all(_FC_RULES[m]["tz"] == RULES[m]["tz"] for m in MARKETS)
assert all(RULES[m]["required"] <= RULES[m]["sources"] for m in MARKETS)

KNOWN_SOURCES = frozenset().union(*(RULES[m]["sources"] for m in MARKETS))

# 시장·전역 읽기 트랜잭션의 첫 문장. select들이 같은 시점을 보고, 쓰기는 거부된다.
SNAPSHOT_SQL = "set transaction isolation level repeatable read, read only"

# 파라미터: market_params(sources, now_ts, since_ts, future_ts). 글자 '%'는 플레이스홀더에만 쓴다.
MARKET_SQL = """
select count(*) as total,
       count(*) filter (where published_at between %(since_ts)s and %(now_ts)s) as recent,
       count(*) filter (where published_at > %(future_ts)s) as future,
       count(*) filter (where url_hash !~ '^[0-9a-f]{32}$') as bad_hash,
       count(*) filter (where url !~ '^https?://[^/?#:@[:space:]]+(:[0-9]{1,5})?([/?#][^[:space:]]*)?$') as bad_url,
       count(*) filter (where title !~ '[^[:space:]]') as empty_title,
       count(*) filter (where (source = 'finnhub' and cardinality(tickers) = 0)
                           or exists (select 1 from unnest(tickers) as t(v)
                                       where v is null or v !~ '^[A-Z0-9.-]{1,10}$')) as bad_tickers
  from news
 where source = any(%(sources)s::text[])
"""

MARKET_COLUMNS = ("total", "recent", "future", "bad_hash", "bad_url", "empty_title", "bad_tickers")
_COUNT_ITEMS = MARKET_COLUMNS[2:]

# 시장 출처별 건수와 지금 이하 마지막 게시 시각. 파라미터: sources, now_ts
SOURCE_SQL = """
select source,
       count(*) as n_all,
       count(*) filter (where published_at <= %(now_ts)s) as n_valid,
       max(published_at) filter (where published_at <= %(now_ts)s) as last
  from news
 where source = any(%(sources)s::text[])
 group by source
"""

# 두 시장 출처 밖 행 수(이름은 고르지 않음). 파라미터: known
UNKNOWN_SQL = """
select count(*) as unknown
  from news
 where source <> all(%(known)s::text[])
"""

_RUNS_TEMPLATE = """
select count(*) filter (where status = 'failed') as failed,
       count(*) as total,
       max(coalesce(finished_at, started_at)) as last_at
  from ingest_runs
 where {where}
   and started_at between %(since_ts)s and %(now_ts)s
"""

# 최근 구간(그 시장 현지 since 00:00 ~ now)에 시작한 뉴스 수집 기록. 파라미터: runs_params(since_ts, now_ts, en_like)
RUNS_SQL: dict[str, str] = {m: _RUNS_TEMPLATE.format(where=RULES[m]["runs_where"]) for m in MARKETS}


def market_params(market: str, now: datetime, since_ts: datetime) -> dict:
    """MARKET_SQL·SOURCE_SQL 파라미터."""
    if now.tzinfo is None:
        raise ValueError("now는 시간대가 있어야 한다")
    return {"sources": sorted(RULES[market]["sources"]), "now_ts": now, "since_ts": since_ts,
            "future_ts": now + FUTURE_SLACK}


def runs_params(market: str, since_ts: datetime, now_ts: datetime) -> dict:
    """RUNS_SQL[market] 파라미터. LIKE 패턴은 SQL 글자가 아니라 여기서 넘긴다."""
    assert market in RULES
    return {"since_ts": since_ts, "now_ts": now_ts, "en_like": EN_LIKE}


def unknown_params() -> dict:
    return {"known": sorted(KNOWN_SOURCES)}


def _ordered_sources(market: str) -> list[str]:
    rule = RULES[market]
    return sorted(rule["required"]) + sorted(rule["sources"] - rule["required"])


def _local_date(market: str, ts: datetime) -> str:
    return ts.astimezone(ZoneInfo(RULES[market]["tz"])).date().isoformat()


def judge(market: str, stats: dict, source_rows: dict | None, runs: dict | None, now: datetime) -> list[str]:
    """한 시장의 집계·출처별 건수·최근 수집 기록으로 문제 목록(항목 이름·건수·날짜·고정 출처 이름만)."""
    rule = RULES[market]
    rows = source_rows or {}
    problems: list[str] = []
    if not stats.get("total"):
        problems.append("행 없음")
    else:
        for key in _COUNT_ITEMS:
            n = int(stats.get(key) or 0)
            if n > 0:
                problems.append(f"{key} {n}")
        for name in sorted(rule["required"]):
            r = rows.get(name) or {}
            last = r.get("last")
            if not int(r.get("n_valid") or 0) or last is None:
                problems.append(f"출처 없음({name})")
                continue
            gap = now - last
            if gap > timedelta(hours=rule["stale_hours"]):
                hours = int(gap.total_seconds() // 3600)
                problems.append(f"새 기사 멈춤({name} 마지막 {_local_date(market, last)}, {hours}시간)")
    failed = int((runs or {}).get("failed") or 0)
    if failed > 0:
        problems.append(f"최근 수집 실패 {failed}건")
    return problems


def judge_global(unknown) -> list[str]:
    n = int(unknown or 0)
    return [f"bad_source {n}"] if n > 0 else []


def source_summary(market: str, source_rows: dict | None) -> str:
    """RULES의 출처만 '<이름> n_all(마지막 YYYY-MM-DD)'. DB에서 온 다른 이름은 출력하지 않는다."""
    rows = source_rows or {}
    rule = RULES[market]
    parts = []
    for name in _ordered_sources(market):
        r = rows.get(name) or {}
        last = r.get("last")
        last_txt = "마지막 없음" if last is None else f"마지막 {_local_date(market, last)}"
        opt = "" if name in rule["required"] else ", 선택"
        parts.append(f"{name} {int(r.get('n_all') or 0)}({last_txt}{opt})")
    return ", ".join(parts)


# ---- 독립 명령 ------------------------------------------------------------------

ARG_ERROR = "인자 오류 → --markets는 KR,US 중에서, --days는 1~89 정수"


def _fmt_line(market: str, days: int, stats: dict, source_rows, runs, problems: list[str]) -> str:
    runs = runs or {}
    head = (f"{market} news: 전체 {int(stats.get('total') or 0)}행, 최근 {days}일 {int(stats.get('recent') or 0)}행, "
            f"출처 {source_summary(market, source_rows)}, "
            f"최근 수집 {int(runs.get('total') or 0)}회 중 실패 {int(runs.get('failed') or 0)}")
    return f"{head} → 정상" if not problems else f"{head} → 점검: {' · '.join(problems)}"


def _check_market(conn, market: str, days: int, now: datetime):
    rule = RULES[market]
    today = local_today(market, now)
    since = today - timedelta(days=days - 1)
    since_ts = datetime.combine(since, time(0, 0), tzinfo=ZoneInfo(rule["tz"]))
    mp = market_params(market, now, since_ts)
    rp = runs_params(market, since_ts, now)
    conn.rollback()  # 앞 점검의 읽기 트랜잭션을 닫는다(쓰기 없음)
    with conn.cursor() as cur:
        cur.execute(SNAPSHOT_SQL)
        cur.execute(MARKET_SQL, mp)
        row = cur.fetchone()
        stats = dict(zip(MARKET_COLUMNS, row)) if row is not None else {}
        cur.execute(SOURCE_SQL, mp)
        source_rows = {s: {"n_all": a, "n_valid": v, "last": last}
                       for s, a, v, last in (cur.fetchall() or []) if s in rule["sources"]}
        cur.execute(RUNS_SQL[market], rp)
        r = cur.fetchone()
    conn.rollback()  # 스냅샷을 닫는다
    runs = {"failed": r[0], "total": r[1], "last_at": r[2]} if r is not None else None
    problems = judge(market, stats, source_rows, runs, now)
    return _fmt_line(market, days, stats, source_rows, runs, problems), problems


def _check_global(conn):
    conn.rollback()
    with conn.cursor() as cur:
        cur.execute(SNAPSHOT_SQL)
        cur.execute(UNKNOWN_SQL, unknown_params())
        r = cur.fetchone()
    conn.rollback()
    unknown = int(r[0] or 0) if r is not None else 0
    problems = judge_global(unknown)
    head = f"ALL news: 시장 출처 밖 {unknown}행"
    line = f"{head} → 정상" if not problems else f"{head} → 점검: {' · '.join(problems)}"
    return line, problems


def run(conn, markets=MARKETS, days: int = 7, now: datetime | None = None, out=print) -> dict:
    """시장별로, 그 뒤 전역('ALL')으로 한 번, 각자 읽기 전용 스냅샷에서 집계하고 한 줄씩 쓴다.

    DB 예외는 밖으로 내보내지 않는다(종류 이름만). 연결은 autocommit이 꺼져 있어야 한다(psycopg.connect 기본).
    now가 naive면 SQL 실행 전에 ValueError를 그대로 던진다. commit은 부르지 않는다.
    """
    if now is not None and now.tzinfo is None:
        raise ValueError("now는 시간대가 있어야 한다")
    now = now or datetime.now(timezone.utc)
    ok, bad = 0, 0
    problems_by: dict[str, list[str]] = {}
    broken = False
    checks = [(m, functools.partial(_check_market, conn, m, days, now)) for m in markets]
    checks.append(("ALL", functools.partial(_check_global, conn)))
    for name, check in checks:
        if broken:
            msg = "점검 실패(연결 복구 실패)"
            out(f"{name} news: {msg}")
            problems_by[name] = [msg]
            bad += 1
            continue
        try:
            line, problems = check()
        except Exception as e:  # noqa: BLE001 — 메시지에 접속 문자열·값이 들 수 있어 종류만
            msg = f"점검 실패({type(e).__name__})"
            out(f"{name} news: {msg}")
            problems_by[name] = [msg]
            bad += 1
            try:
                conn.rollback()
            except Exception as e2:  # noqa: BLE001
                out(f"연결 복구 실패({type(e2).__name__})")
                broken = True
            continue
        out(line)
        problems_by[name] = problems
        if problems:
            bad += 1
        else:
            ok += 1
    out(f"합계: 정상 {ok}, 점검 {bad}")
    return {"ok": ok, "problem": bad, "problems": problems_by}


class _Parser(argparse.ArgumentParser):
    """오류 메시지(사용자가 넘긴 값이 들 수 있음)를 쓰지 않고 고정 문구만 쓴다."""

    def error(self, message):  # noqa: ARG002
        sys.stderr.write(ARG_ERROR + "\n")
        raise SystemExit(2)


def _days_arg(s: str) -> int:
    try:
        n = int(s)
    except (TypeError, ValueError):
        raise argparse.ArgumentTypeError("정수가 아님") from None
    if not 1 <= n <= MAX_DAYS:
        raise argparse.ArgumentTypeError("범위 밖")
    return n


def _markets_arg(s: str) -> tuple[str, ...]:
    items = [x.strip().upper() for x in s.split(",") if x.strip()]
    if not items or any(x not in RULES for x in items):
        raise argparse.ArgumentTypeError("모르는 시장")
    return tuple(dict.fromkeys(items))


def main(argv: list[str] | None = None) -> int:
    ap = _Parser(prog="python -m quant.ingest.news_check",
                 description="news 표의 뉴스 행 규칙과 필수 출처 없음·새 기사 멈춤·수집 실패를 읽기만 해서 "
                             "점검한다(건수·날짜만 출력).")
    ap.add_argument("--markets", type=_markets_arg, default=MARKETS, help="쉼표 구분 시장 KR,US(기본 둘 다)")
    ap.add_argument("--days", type=_days_arg, default=7,
                    help=f"최근 게시 행 수·수집 기록 구간(일, 1~{MAX_DAYS}). 기본 7")
    a = ap.parse_args(argv)
    out = functools.partial(print, flush=True)
    url = os.environ.get("DATABASE_URL")
    if not url:
        out("DATABASE_URL 없음 → 점검 건너뜀")
        return 0
    try:
        import psycopg
        conn = psycopg.connect(url)  # 기본 autocommit 꺼짐 — run의 스냅샷에 필요
    except Exception as e:  # noqa: BLE001 — 메시지에 접속 문자열이 들 수 있어 종류만
        out(f"DB 연결 실패({type(e).__name__})")
        return 1
    s = None
    try:
        s = run(conn, markets=a.markets, days=a.days, out=out)
    except Exception as e:  # noqa: BLE001 — run은 DB 예외를 잡지만, 남은 예외도 종류만
        out(f"점검 실패({type(e).__name__})")
    finally:
        try:
            conn.close()
        except Exception as e:  # noqa: BLE001
            out(f"연결 닫기 실패({type(e).__name__})")
    return 1 if s is None or s["problem"] > 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
