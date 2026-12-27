"""화면 하루 요약 표(daily_brief) 점검 규칙 — 읽기 전용.

화면(lib/source.ts)은 'select payload from daily_brief order by date desc limit 1'로 가장 큰 날짜 행(미래 날짜 포함)을
읽고 lib/payload.ts fromPayload로 바꾼다. 이 점검은 그 표가 화면이 읽을 수 있는 모양인지와 요약이 멈췄는지를
요약 문구·payload 값·종목 코드·가격 없이 건수·날짜로만 판정한다.

- 기준 날짜: 미국 시간대(America/New_York) 오늘. quant/snapshot.py가 date = 마지막 미국 시세 날짜로 저장하기 때문.
  최근 구간은 since = today - (days - 1)일부터 today까지(양끝 포함).
- future: date > today인 행. 화면은 미래 행도 보여 준다(shown_* 판정은 미래 포함 max(date) 행 기준).
- unreadable: payload가 객체가 아니거나 payload.quotes가 배열이 아니거나 payload.summary가 문자열이 아닌 행 —
  fromPayload 24행 첫 형식 검사와 같은 규칙(화면은 '요약 없음').
- universe_null: unreadable이 아니면서 payload.universe 배열 원소 중 JSON null이 있는 행 — fromPayload 37행이
  원소마다 u.r을 읽어 예외를 내고 lib/source.ts catch가 'DB 연결 실패'로 보여 주는 경우 하나만 본다.
  배열이 아닌 universe(객체·JSON null·문자열·키 없음)는 화면 37행처럼 빈 목록으로 본다(jsonb_array_elements
  인자를 case 식으로 넘겨 AND 평가 순서와 무관하게 쿼리가 실패하지 않는다).
- 두 형식 검사(unreadable·universe_null)는 화면 변환 규칙의 전부가 아니다. fromPayload 35행
  Number(br.above)·Number(br.total)가 {"toString":null} 같은 객체에서 던지는 예외나 그리기 단계 예외는 잡지 못한다.
- summary_mismatch: payload.summary와 summary 열이 다른 행(unreadable 행 제외).
- bad_asof: payload 객체에 asOf 키가 있으면서 asOf가 문자열이 아니거나(숫자·JSON null·객체 — 화면 31행은 '—')
  ISO 'YYYY-MM-DD' 날짜(to_char(date, 'YYYY-MM-DD'))와 다른 행. date::text는 세션 DateStyle을 따르므로 쓰지 않는다.
- early: generated_at이 그 날짜의 미국 현지 0시보다 앞선 행(그날 시세가 나오기 전에 만든 요약).
- 멈춤: 오늘 이하 마지막 요약일 뒤 평일이 3일을 넘으면 문제. 미국 시세(prices_daily·instruments US, 오늘 이하)
  최신일이 마지막 요약일보다 뒤면 '요약이 시세보다 늦음'. daily_brief 기록은 ingest_runs에 남지 않아 수집 기록은
  보지 않는다.
- 한 스냅샷: rollback → SNAPSHOT_SQL('repeatable read, read only') → BRIEF_SQL·PRICES_SQL → rollback.
  연결은 autocommit이 꺼져 있어야 한다. insert·update·delete·commit을 하지 않는다.
- 출력 제한: SQL은 count·date·불리언만 고른다(summary 열·payload 값을 고르지 않는다).
"""
from __future__ import annotations

import argparse
import functools
import os
import sys
from datetime import date, datetime, timedelta, timezone

from .filings_check import RULES as _FC_RULES
from .filings_check import local_today, weekdays_after

NAME = "daily_brief"
MARKET = "US"  # snapshot이 마지막 미국 시세 날짜로 저장한다
TZ = "America/New_York"
MAX_DAYS = 89
STALE_WEEKDAYS = 3

assert _FC_RULES[MARKET]["tz"] == TZ

# 읽기 트랜잭션의 첫 문장. 두 select가 같은 시점을 보고, 쓰기는 거부된다.
SNAPSHOT_SQL = "set transaction isolation level repeatable read, read only"

# 파라미터: today, since(date), tz(text). count·date·불리언만 고른다.
BRIEF_SQL = """
with b as (
  select date,
         generated_at,
         (jsonb_typeof(payload) <> 'object'
          or jsonb_typeof(payload->'quotes') is distinct from 'array'
          or jsonb_typeof(payload->'summary') is distinct from 'string') as unreadable,
         exists (select 1
                   from jsonb_array_elements(case when jsonb_typeof(payload->'universe') = 'array'
                                                  then payload->'universe' else '[]'::jsonb end) as e(v)
                  where jsonb_typeof(e.v) = 'null') as has_null_universe,
         (payload->>'summary' is distinct from summary) as summary_differs,
         (jsonb_typeof(payload) = 'object' and payload ? 'asOf'
          and (jsonb_typeof(payload->'asOf') is distinct from 'string'
               or payload->>'asOf' is distinct from to_char(date, 'YYYY-MM-DD'))) as asof_bad
    from daily_brief
), s as (
  select max(date) as shown_date from b
)
select count(*) as total,
       count(*) filter (where b.date between %(since)s::date and %(today)s::date) as recent,
       max(b.date) filter (where b.date <= %(today)s::date) as latest_day,
       count(*) filter (where b.date > %(today)s::date) as future,
       count(*) filter (where b.unreadable) as unreadable,
       count(*) filter (where not b.unreadable and b.has_null_universe) as universe_null,
       count(*) filter (where not b.unreadable and b.summary_differs) as summary_mismatch,
       count(*) filter (where b.asof_bad) as bad_asof,
       count(*) filter (where b.generated_at < (b.date::timestamp at time zone %(tz)s::text)) as early,
       max(s.shown_date) as shown_date,
       coalesce(bool_or(b.unreadable) filter (where b.date = s.shown_date), false) as shown_unreadable,
       coalesce(bool_or(not b.unreadable and b.has_null_universe) filter (where b.date = s.shown_date), false)
         as shown_universe_null
  from b cross join s
"""

BRIEF_COLUMNS = ("total", "recent", "latest_day", "future", "unreadable", "universe_null", "summary_mismatch",
                 "bad_asof", "early", "shown_date", "shown_unreadable", "shown_universe_null")
_COUNT_ITEMS = ("future", "unreadable", "universe_null", "summary_mismatch", "bad_asof", "early")

# 미국 시세 최신일(오늘 이하). 파라미터: today
PRICES_SQL = """
select max(p.date) as us_price_day
  from prices_daily p
  join instruments i on i.id = p.instrument_id
 where i.market = 'US' and p.date <= %(today)s::date
"""


def brief_params(today: date, days: int) -> dict:
    """BRIEF_SQL 파라미터. 최근 구간은 today - (days - 1)부터 today까지."""
    return {"today": today, "since": today - timedelta(days=days - 1), "tz": TZ}


def prices_params(today: date) -> dict:
    return {"today": today}


def judge(stats: dict, us_price_day: date | None, today: date) -> list[str]:
    """BRIEF_SQL 한 줄과 미국 시세 최신일로 문제 목록(항목 이름·건수·날짜만)."""
    if not stats.get("total"):
        return ["행 없음"]
    problems: list[str] = []
    for key in _COUNT_ITEMS:
        n = int(stats.get(key) or 0)
        if n > 0:
            problems.append(f"{key} {n}")
    if stats.get("shown_unreadable"):
        problems.append("화면 행 형식 탈락")
    if stats.get("shown_universe_null"):
        problems.append("화면 행 universe null 원소")
    latest = stats.get("latest_day")
    if latest is None:
        problems.append("멈춤(마지막 요약일 없음)")
        return problems
    gap = weekdays_after(latest, today)
    if gap > STALE_WEEKDAYS:
        problems.append(f"멈춤(마지막 요약일 {latest.isoformat()}, 평일 {gap}일)")
    if us_price_day is not None and us_price_day > latest:
        problems.append(f"요약이 시세보다 늦음(시세 {us_price_day.isoformat()}, 요약 {latest.isoformat()})")
    return problems


# ---- 독립 명령 ------------------------------------------------------------------

ARG_ERROR = f"인자 오류 → --days는 1~{MAX_DAYS} 정수"


def _fmt_line(days: int, stats: dict, us_price_day: date | None, today: date, problems: list[str]) -> str:
    latest = stats.get("latest_day")
    latest_txt = "없음" if latest is None else f"{latest.isoformat()}(평일 {weekdays_after(latest, today)}일 전)"
    price_txt = "없음" if us_price_day is None else us_price_day.isoformat()
    head = (f"{NAME}: 전체 {int(stats.get('total') or 0)}건, 최근 {days}일 {int(stats.get('recent') or 0)}건, "
            f"마지막 요약일 {latest_txt}, 미국 시세 최신일 {price_txt}")
    return f"{head} → 정상" if not problems else f"{head} → 점검: {' · '.join(problems)}"


def _check(conn, days: int, now: datetime):
    today = local_today(MARKET, now)
    bp = brief_params(today, days)
    pp = prices_params(today)
    conn.rollback()  # 앞 트랜잭션을 닫는다(쓰기 없음)
    with conn.cursor() as cur:
        cur.execute(SNAPSHOT_SQL)
        cur.execute(BRIEF_SQL, bp)
        row = cur.fetchone()
        stats = dict(zip(BRIEF_COLUMNS, row)) if row is not None else {}
        cur.execute(PRICES_SQL, pp)
        r = cur.fetchone()
    conn.rollback()  # 스냅샷을 닫는다
    us_price_day = r[0] if r is not None else None
    problems = judge(stats, us_price_day, today)
    return _fmt_line(days, stats, us_price_day, today, problems), problems


def run(conn, days: int = 7, now: datetime | None = None, out=print) -> dict:
    """한 읽기 전용 스냅샷에서 daily_brief를 집계하고 한 줄과 합계를 쓴다.

    DB 예외는 밖으로 내보내지 않는다(종류 이름만). 연결은 autocommit이 꺼져 있어야 한다(psycopg.connect 기본).
    now가 naive면 SQL 실행 전에 ValueError를 그대로 던진다. commit은 부르지 않는다.
    """
    if now is not None and now.tzinfo is None:
        raise ValueError("now는 시간대가 있어야 한다")
    now = now or datetime.now(timezone.utc)
    ok, bad = 0, 0
    try:
        line, problems = _check(conn, days, now)
    except Exception as e:  # noqa: BLE001 — 메시지에 접속 문자열·값이 들 수 있어 종류만
        msg = f"점검 실패({type(e).__name__})"
        out(f"{NAME}: {msg}")
        problems = [msg]
        try:
            conn.rollback()
        except Exception as e2:  # noqa: BLE001
            out(f"연결 복구 실패({type(e2).__name__})")
    else:
        out(line)
    if problems:
        bad += 1
    else:
        ok += 1
    out(f"합계: 정상 {ok}, 점검 {bad}")
    return {"ok": ok, "problem": bad, "problems": {NAME: problems}}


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


def main(argv: list[str] | None = None) -> int:
    ap = _Parser(prog="python -m quant.ingest.daily_brief_check",
                 description="daily_brief 표가 화면이 읽을 수 있는 모양인지와 요약 멈춤을 읽기만 해서 "
                             "점검한다(건수·날짜만 출력).")
    ap.add_argument("--days", type=_days_arg, default=7, help=f"최근 요약 행 수 구간(일, 1~{MAX_DAYS}). 기본 7")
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
        s = run(conn, days=a.days, out=out)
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
