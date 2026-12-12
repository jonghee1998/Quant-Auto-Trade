"""공시 목록(filings 표) 점검 규칙 — 읽기 전용.

시장별로 filings 줄이 수집 규칙(접수일 현지 23:59:59·출처·종류·코드·접수번호 형식)을 지키는지,
현지 접수일이 그 시장 오늘보다 뒤인 미래 행이 있는지, 수집이 멈췄는지를 건수·날짜로만 판정한다.

- 미래 여부는 시각이 아니라 '현지 접수일 > 그 시장 현지 오늘'로 본다. filed_at은 접수일 현지
  23:59:59 표시라 오늘 접수된 정상 공시는 현지 자정 직전까지 지금 시각보다 뒤다.
- 멈춤은 휴장일 달력 없이 평일(월~금) 수로만 판정한다.
- SQL은 count·max·status·시각만 고른다(title·code·receipt_no·error를 그대로 고르지 않는다).
- insert·update·delete·commit을 하지 않는다.
"""
from __future__ import annotations

import argparse
import functools
import os
import sys
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from .filings import KR_KINDS, KST, MARKETS, NY, SOURCE_KR, SOURCE_US, US_FORMS

STALE_WEEKDAYS = 3

RULES: dict[str, dict] = {
    "KR": {
        "tz": "Asia/Seoul",
        "source": "opendart",
        "kinds": list(KR_KINDS.values()),
        "code_re": "^[0-9A-Z]{6}$",
        "receipt_re": "^[0-9]{14}$",
        "run_source": SOURCE_KR,
    },
    "US": {
        "tz": "America/New_York",
        "source": "sec",
        "kinds": sorted(US_FORMS),
        "code_re": "^.+$",
        "receipt_re": "^[0-9]{10}-[0-9]{2}-[0-9]{6}$",
        "run_source": SOURCE_US,
    },
}

# filings.py의 시간대 상수와 규칙 표가 어긋나지 않게 한다.
assert set(RULES) == set(MARKETS)
assert ZoneInfo(RULES["KR"]["tz"]) == KST and ZoneInfo(RULES["US"]["tz"]) == NY

# 파라미터: market, tz, today(그 시장 현지 오늘), since(최근 구간 첫날), source, kinds, code_re, receipt_re
MARKET_SQL = """
with f as (
  select (filed_at at time zone %(tz)s)::date as d,
         (filed_at at time zone %(tz)s)::time as t,
         source, kind, code, receipt_no
    from filings
   where market = %(market)s
)
select count(*) as total,
       count(*) filter (where d between %(since)s and %(today)s) as recent,
       max(d) filter (where d <= %(today)s) as latest_day,
       count(*) filter (where d > %(today)s) as future,
       count(*) filter (where t <> time '23:59:59') as not_eod,
       count(*) filter (where source <> %(source)s) as bad_source,
       count(*) filter (where kind is null or not (kind = any(%(kinds)s))) as bad_kind,
       count(*) filter (where code is null or code !~ %(code_re)s) as bad_code,
       count(*) filter (where receipt_no !~ %(receipt_re)s) as bad_receipt
  from f
"""

MARKET_COLUMNS = ("total", "recent", "latest_day", "future", "not_eod",
                  "bad_source", "bad_kind", "bad_code", "bad_receipt")

# 가장 최근에 시작한 시도 하나(시작 시각이 같으면 id가 큰 쪽). 파라미터: source
RUNS_SQL = """
select status, coalesce(finished_at, started_at) as at
  from ingest_runs
 where source = %(source)s and dataset = 'filings'
 order by started_at desc, id desc
 limit 1
"""

_COUNT_ITEMS = ("future", "not_eod", "bad_source", "bad_kind", "bad_code", "bad_receipt")


def weekdays_after(a: date, b: date) -> int:
    """a < d <= b인 월~금 날짜 수(a >= b면 0)."""
    if a >= b:
        return 0
    days = (b - a).days
    full, rest = divmod(days, 7)
    n = full * 5
    d = a + timedelta(days=full * 7)
    for _ in range(rest):
        d += timedelta(days=1)
        if d.weekday() < 5:
            n += 1
    return n


def local_today(market: str, now: datetime) -> date:
    """now(aware)를 그 시장 시간대로 바꾼 날짜."""
    if now.tzinfo is None:
        raise ValueError("now는 시간대가 있어야 한다")
    return now.astimezone(ZoneInfo(RULES[market]["tz"])).date()


def judge(market: str, stats: dict, last_run: tuple[str, datetime] | None, today: date) -> list[str]:
    """한 시장의 집계(MARKET_SQL 한 줄)와 최근 수집 기록으로 문제 목록(항목 이름·건수·날짜만)을 만든다."""
    if not stats.get("total"):
        return ["행 없음"]
    problems: list[str] = []
    for key in _COUNT_ITEMS:
        n = int(stats.get(key) or 0)
        if n > 0:
            problems.append(f"{key} {n}")
    latest = stats.get("latest_day")
    if latest is None:
        problems.append("멈춤(마지막 접수일 없음)")
    else:
        gap = weekdays_after(latest, today)
        if gap > STALE_WEEKDAYS:
            problems.append(f"멈춤(마지막 접수일 {latest.isoformat()}, 평일 {gap}일)")
    if last_run is not None:
        status, at = last_run
        if status == "failed":
            day = at.astimezone(ZoneInfo(RULES[market]["tz"])).date() if at is not None else None
            problems.append(f"최근 수집 실패({day.isoformat()})" if day else "최근 수집 실패")
    return problems


# ---- 독립 명령 ------------------------------------------------------------------

ARG_ERROR = "인자 오류 → --markets는 KR,US 중에서, --days는 1~89 정수"
MAX_DAYS = 89


def _fmt_line(market: str, days: int, stats: dict, last_run, today: date, problems: list[str]) -> str:
    latest = stats.get("latest_day")
    if latest is None:
        latest_txt = "없음"
    else:
        latest_txt = f"{latest.isoformat()}(평일 {weekdays_after(latest, today)}일 전)"
    if last_run is None:
        run_txt = "기록 없음"
    else:
        status, at = last_run
        day = at.astimezone(ZoneInfo(RULES[market]["tz"])).date().isoformat() if at is not None else None
        run_txt = f"{status} {day}" if day else f"{status}"
    total = int(stats.get("total") or 0)
    recent = int(stats.get("recent") or 0)
    head = (f"{market} filings: 전체 {total}건, 최근 {days}일 {recent}건, "
            f"마지막 접수일 {latest_txt}, 최근 수집 {run_txt}")
    return f"{head} → 정상" if not problems else f"{head} → 점검: {' · '.join(problems)}"


def _check_market(conn, market: str, days: int, now: datetime):
    rule = RULES[market]
    today = local_today(market, now)
    since = today - timedelta(days=days - 1)
    params = {"market": market, "tz": rule["tz"], "today": today, "since": since, "source": rule["source"],
              "kinds": list(rule["kinds"]), "code_re": rule["code_re"], "receipt_re": rule["receipt_re"]}
    with conn.cursor() as cur:
        cur.execute(MARKET_SQL, params)
        row = cur.fetchone()
        stats = dict(zip(MARKET_COLUMNS, row)) if row is not None else {}
        cur.execute(RUNS_SQL, {"source": rule["run_source"]})
        r = cur.fetchone()
    last_run = (r[0], r[1]) if r is not None else None
    return stats, last_run, today, judge(market, stats, last_run, today)


def run(conn, markets=MARKETS, days: int = 7, now: datetime | None = None, out=print) -> dict:
    """시장별로 읽기 전용 집계를 하고 한 줄씩 쓴다. DB 예외는 밖으로 내보내지 않는다(종류 이름만)."""
    now = now or datetime.now(timezone.utc)
    ok, bad = 0, 0
    problems_by: dict[str, list[str]] = {}
    broken = False
    for market in markets:
        if broken:
            msg = "점검 실패(연결 복구 실패)"
            out(f"{market} filings: {msg}")
            problems_by[market] = [msg]
            bad += 1
            continue
        try:
            stats, last_run, today, problems = _check_market(conn, market, days, now)
        except Exception as e:  # noqa: BLE001 — 메시지에 접속 문자열·값이 들 수 있어 종류만
            msg = f"점검 실패({type(e).__name__})"
            out(f"{market} filings: {msg}")
            problems_by[market] = [msg]
            bad += 1
            try:
                conn.rollback()
            except Exception as e2:  # noqa: BLE001
                out(f"연결 복구 실패({type(e2).__name__})")
                broken = True
            continue
        out(_fmt_line(market, days, stats, last_run, today, problems))
        problems_by[market] = problems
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
    ap = _Parser(prog="python -m quant.ingest.filings_check",
                 description="filings 표의 공시 줄 규칙과 수집 멈춤을 읽기만 해서 점검한다(건수·날짜만 출력).")
    ap.add_argument("--markets", type=_markets_arg, default=MARKETS, help="쉼표 구분 시장 KR,US(기본 둘 다)")
    ap.add_argument("--days", type=_days_arg, default=7, help=f"최근 구간(일, 1~{MAX_DAYS}). 기본 7")
    a = ap.parse_args(argv)
    out = functools.partial(print, flush=True)
    url = os.environ.get("DATABASE_URL")
    if not url:
        out("DATABASE_URL 없음 → 점검 건너뜀")
        return 0
    try:
        import psycopg
        conn = psycopg.connect(url)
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
