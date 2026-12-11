"""시세 표(prices_daily) 점검 규칙 — 읽기 전용.

시장별로 prices_daily 행이 수집 규칙(미래 날짜·주말·휴장일 행 없음, 고가>=저가, 가격·조정계수 유한한 양수,
거래량 음수 아님, 출처 US=tiingo·KR=data.go.kr)을 지키는지, 수집이 멈췄는지, 최근 수집이 실패했는지를
건수·날짜로만 판정한다.

- 미래·주말·휴장일·값 규칙은 전체 이력에 대해 센다. --days는 최근 행 수와 수집 기록 구간에만 쓴다.
- 휴장일은 quant/market_calendar.py·quant/kr_calendar.py를 읽기만 해서 판정한다. 달력 지원 연도 밖 날짜는
  판정하지 않고 참고('달력 밖 n일')로만 센다.
- 멈춤 기준일은 max(date)가 아니라 오늘 이하 날짜 중 주말·확인된 휴장일을 뺀 마지막 날이다
  (주말·휴장일에 잘못 저장된 행이 멈춤을 가리지 않게).
- SQL은 count·date·시각만 고른다(code·name·가격·거래량·dataset·error를 고르지 않는다).
- insert·update·delete·commit을 하지 않는다.
"""
from __future__ import annotations

import argparse
import functools
import os
import sys
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from ..kr_calendar import KR_MAX_YEAR, KR_MIN_YEAR, is_kr_session
from ..market_calendar import MAX_YEAR, MIN_YEAR, is_us_session
from .filings_check import RULES as _FC_RULES
from .filings_check import local_today, weekdays_after

MARKETS = ("KR", "US")
STALE_WEEKDAYS = 3
MAX_DAYS = 89

RULES: dict[str, dict] = {
    "US": {
        "tz": "America/New_York",
        "source": "tiingo",
        "run_source": "tiingo",
        "is_session": is_us_session,
        "cal_min": MIN_YEAR,
        "cal_max": MAX_YEAR,
    },
    "KR": {
        "tz": "Asia/Seoul",
        "source": "data.go.kr",
        "run_source": "data.go.kr",
        "is_session": is_kr_session,
        "cal_min": KR_MIN_YEAR,
        "cal_max": KR_MAX_YEAR,
    },
}

# filings_check.local_today는 filings_check.RULES의 시간대를 쓴다. 두 규칙 표의 시간대가 같아야 그대로 쓸 수 있다.
assert set(RULES) == set(MARKETS)
assert all(_FC_RULES[m]["tz"] == RULES[m]["tz"] for m in MARKETS)

# 파라미터: market, today(그 시장 현지 오늘), since(최근 구간 첫날), source
# PostgreSQL에서 NaN은 모든 수보다 크게 비교된다(NaN <= 0은 거짓, NaN > 0은 참). 'Infinity' > 0도 참이다.
# 그래서 '<= 0'·'< 0'만으로는 NaN·무한대를 못 잡는다 → 'not (x > 0 and x < Infinity)' 꼴로 쓴다.
# null이면 비교 결과가 null이라 filter에서 세지 않는다(null 허용 열 유지).
MARKET_SQL = """
select count(*) as total,
       count(*) filter (where p.date between %(since)s and %(today)s) as recent,
       count(*) filter (where p.date > %(today)s) as future,
       count(*) filter (where extract(isodow from p.date) in (6, 7)) as weekend,
       count(*) filter (where p.high is not null and p.low is not null and p.high < p.low) as bad_hl,
       count(*) filter (where not (p.open > 0 and p.open < 'Infinity'::float8)
                           or not (p.high > 0 and p.high < 'Infinity'::float8)
                           or not (p.low > 0 and p.low < 'Infinity'::float8)
                           or not (p.close > 0 and p.close < 'Infinity'::float8)) as bad_price,
       count(*) filter (where not (p.adj_factor > 0 and p.adj_factor < 'Infinity'::float8)) as bad_adj,
       count(*) filter (where not (p.volume >= 0 and p.volume < 'Infinity'::float8)) as bad_volume,
       count(*) filter (where p.source <> %(source)s) as bad_source,
       count(distinct p.instrument_id) as instruments
  from prices_daily p
  join instruments i on i.id = p.instrument_id
 where i.market = %(market)s
"""

MARKET_COLUMNS = ("total", "recent", "future", "weekend", "bad_hl", "bad_price", "bad_adj",
                  "bad_volume", "bad_source", "instruments")

# 전체 이력의 날짜만(휴장일·달력 밖·멈춤 기준일 판정용). 파라미터: market
DATES_SQL = """
select distinct p.date
  from prices_daily p
  join instruments i on i.id = p.instrument_id
 where i.market = %(market)s
 order by p.date
"""

# 최근 구간(그 시장 현지 since 00:00 ~ now)에 시작한 수집 기록. 파라미터: source, since_ts, now_ts
RUNS_SQL = """
select count(*) filter (where status = 'failed') as failed,
       count(*) as total,
       max(coalesce(finished_at, started_at)) as last_at
  from ingest_runs
 where source = %(source)s
   and started_at >= %(since_ts)s
   and started_at <= %(now_ts)s
"""

_COUNT_ITEMS = ("future", "weekend", "bad_hl", "bad_price", "bad_adj", "bad_volume", "bad_source")


def _in_calendar(market: str, d: date) -> bool:
    rule = RULES[market]
    return rule["cal_min"] <= d.year <= rule["cal_max"]


def calendar_issues(market: str, dates) -> tuple[list[date], int]:
    """(평일인데 휴장일인 날짜 목록, 달력 지원 연도 밖 날짜 수). 주말은 MARKET_SQL이 센다."""
    is_session = RULES[market]["is_session"]
    holidays: list[date] = []
    out_of_range = 0
    for d in sorted(set(dates)):
        if not _in_calendar(market, d):
            out_of_range += 1
            continue
        if d.weekday() >= 5:
            continue
        try:
            if not is_session(d):
                holidays.append(d)
        except ValueError:
            out_of_range += 1
    return holidays, out_of_range


def last_trading_day(market: str, dates, today: date) -> date | None:
    """today 이하 날짜 중 주말·확인된 휴장일을 뺀 마지막 날(없으면 None).

    달력 밖 평일과 is_session 예외 날짜는 휴장 여부를 확인할 수 없으므로 거래일 후보로 남긴다.
    """
    is_session = RULES[market]["is_session"]
    best: date | None = None
    for d in dates:
        if d > today or d.weekday() >= 5:
            continue
        if _in_calendar(market, d):
            try:
                if not is_session(d):
                    continue
            except ValueError:
                pass
        if best is None or d > best:
            best = d
    return best


def judge(market: str, stats: dict, holidays, latest_day: date | None, runs: dict | None,
          today: date) -> list[str]:
    """한 시장의 집계·휴장일 행·마지막 거래일·최근 수집 기록으로 문제 목록(항목 이름·건수·날짜만)을 만든다."""
    problems: list[str] = []
    if not stats.get("total"):
        problems.append("행 없음")
    else:
        for key in _COUNT_ITEMS:
            n = int(stats.get(key) or 0)
            if n > 0:
                problems.append(f"{key} {n}")
        hol = sorted(holidays or [])
        if hol:
            problems.append(f"휴장일 {len(hol)}일(첫날 {hol[0].isoformat()})")
        if latest_day is None:
            problems.append("멈춤(마지막 날짜 없음)")
        else:
            gap = weekdays_after(latest_day, today)
            if gap > STALE_WEEKDAYS:
                problems.append(f"멈춤(마지막 날짜 {latest_day.isoformat()}, 평일 {gap}일)")
    failed = int((runs or {}).get("failed") or 0)
    if failed > 0:
        problems.append(f"최근 수집 실패 {failed}건")
    return problems


# ---- 독립 명령 ------------------------------------------------------------------

ARG_ERROR = "인자 오류 → --markets는 KR,US 중에서, --days는 1~89 정수"


def _fmt_line(market: str, days: int, stats: dict, latest_day, runs, today: date, problems: list[str],
              out_of_range: int) -> str:
    if latest_day is None:
        latest_txt = "없음"
    else:
        latest_txt = f"{latest_day.isoformat()}(평일 {weekdays_after(latest_day, today)}일 전)"
    runs = runs or {}
    head = (f"{market} prices: 종목 {int(stats.get('instruments') or 0)}개, "
            f"전체 {int(stats.get('total') or 0)}행, 최근 {days}일 {int(stats.get('recent') or 0)}행, "
            f"마지막 거래일 {latest_txt}, "
            f"최근 수집 {int(runs.get('total') or 0)}회 중 실패 {int(runs.get('failed') or 0)}")
    line = f"{head} → 정상" if not problems else f"{head} → 점검: {' · '.join(problems)}"
    if out_of_range:
        line += f" (참고: 달력 밖 {out_of_range}일)"
    return line


def _check_market(conn, market: str, days: int, now: datetime):
    rule = RULES[market]
    today = local_today(market, now)
    since = today - timedelta(days=days - 1)
    since_ts = datetime.combine(since, time(0, 0), tzinfo=ZoneInfo(rule["tz"]))
    with conn.cursor() as cur:
        cur.execute(MARKET_SQL, {"market": market, "today": today, "since": since, "source": rule["source"]})
        row = cur.fetchone()
        stats = dict(zip(MARKET_COLUMNS, row)) if row is not None else {}
        cur.execute(DATES_SQL, {"market": market})
        dates = [r[0] for r in (cur.fetchall() or [])]
        cur.execute(RUNS_SQL, {"source": rule["run_source"], "since_ts": since_ts, "now_ts": now})
        r = cur.fetchone()
    runs = {"failed": r[0], "total": r[1], "last_at": r[2]} if r is not None else None
    holidays, out_of_range = calendar_issues(market, dates)
    latest = last_trading_day(market, dates, today)
    problems = judge(market, stats, holidays, latest, runs, today)
    return _fmt_line(market, days, stats, latest, runs, today, problems, out_of_range), problems


def run(conn, markets=MARKETS, days: int = 7, now: datetime | None = None, out=print) -> dict:
    """시장별로 읽기 전용 집계를 하고 한 줄씩 쓴다. DB 예외는 밖으로 내보내지 않는다(종류 이름만).

    now가 naive면 인자 오류라 SQL을 실행하기 전에 ValueError를 그대로 던진다.
    """
    if now is not None and now.tzinfo is None:
        raise ValueError("now는 시간대가 있어야 한다")
    now = now or datetime.now(timezone.utc)
    ok, bad = 0, 0
    problems_by: dict[str, list[str]] = {}
    broken = False
    for market in markets:
        if broken:
            msg = "점검 실패(연결 복구 실패)"
            out(f"{market} prices: {msg}")
            problems_by[market] = [msg]
            bad += 1
            continue
        try:
            line, problems = _check_market(conn, market, days, now)
        except Exception as e:  # noqa: BLE001 — 메시지에 접속 문자열·값이 들 수 있어 종류만
            msg = f"점검 실패({type(e).__name__})"
            out(f"{market} prices: {msg}")
            problems_by[market] = [msg]
            bad += 1
            try:
                conn.rollback()
            except Exception as e2:  # noqa: BLE001
                out(f"연결 복구 실패({type(e2).__name__})")
                broken = True
            continue
        out(line)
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
    ap = _Parser(prog="python -m quant.ingest.prices_check",
                 description="prices_daily 표의 시세 행 규칙과 수집 멈춤·실패를 읽기만 해서 점검한다(건수·날짜만 출력).")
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
