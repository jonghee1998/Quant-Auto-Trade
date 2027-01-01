"""종목별 시세 멈춤 점검 — 읽기 전용.

매일 수집 대상 종목(미국 US_ETFS·US_STOCKS, 한국 KR_INDEXES)마다 prices_daily의 마지막 날짜를 건수·날짜로만
읽어, 행이 없거나 같은 시장 대상 중 가장 최근 날짜보다 평일 STALE_WEEKDAYS(3)일 넘게 뒤처진 종목을 센다.

(1) 대상: TARGETS(US는 US_ETFS + US_STOCKS + LEDGER_ONLY 중복 제거·순서 유지, KR은 KR_INDEXES 키). US_HISTORY는 긴 백필
    (days >= 365) 때만 받으므로(quant/ingest/run.py plan) 대상에서 뺀다.
(2) 유효일: today(그 시장 현지 오늘) 이하·주말 아님·확인된 휴장일 아님. 날짜 개수 제한 없이 본다 — 확인된
    휴장일(confirmed_holidays)은 SQL 안에서 먼저 빼므로 휴장일 행이 몇 개 쌓여도 그 앞 유효일이 잘리지 않는다.
    SQL이 고른 코드별 max(date)에 prices_check.last_trading_day를 다시 적용한다(같은 규칙 함수를 쓰는 안전장치).
    달력 밖 평일과 is_session이 ValueError를 내는 날은 휴장 여부를 확인할 수 없어 유효일 후보로 남는다.
(3) 기준일 ref = 대상들의 유효 마지막 날짜 중 최댓값. 대상 밖 코드 행은 기준일에도 출력에도 쓰지 않는다.
(4) 판정: 대상이 비면 문제 0(참고 '대상 없음'). ref가 없으면 대상 전부 '없음'. ref가 있으면 유효 마지막
    날짜가 없는 대상은 '없음', weekdays_after(마지막, ref) > STALE_WEEKDAYS인 대상은 '뒤처짐'.
    휴장일·미래·주말 행 자체의 개수와 값 규칙은 prices 점검(prices_check) 몫이라 여기서 세지 않는다.
(5) 출력 제한: SQL은 code와 to_char(max(date), 'YYYY-MM-DD') 텍스트만 고른다(가격·거래량·이름·source를
    고르지 않음, psycopg 텍스트 date 로더가 DateStyle을 따르므로 날짜는 텍스트로). 출력 코드는 대상 상수(저장소에
    공개된 시장 코드)의 부분집합뿐이다. 예외는 종류 이름만 쓴다. insert·update·delete·commit·set을 하지 않는다.
"""
from __future__ import annotations

import argparse
import functools
import os
import sys
from datetime import date, datetime, timedelta, timezone

from . import sources as S
from . import universe as U
from .filings_check import local_today, weekdays_after
from .prices_check import RULES, STALE_WEEKDAYS, last_trading_day

NAME = "coverage"
MARKETS = ("KR", "US")
MAX_DAYS = 89
LIST_LIMIT = 10

TARGETS: dict[str, tuple[str, ...]] = {
    "US": tuple(dict.fromkeys(U.US_ETFS + U.US_STOCKS + U.LEDGER_ONLY)),
    "KR": tuple(S.KR_INDEXES),
}

# 파라미터: market, codes(대상 코드 배열), today(그 시장 현지 오늘), holidays(확인된 휴장일 date 배열)
COVERAGE_SQL = """
select i.code,
       to_char(max(p.date), 'YYYY-MM-DD') as day
  from instruments i
  join prices_daily p on p.instrument_id = i.id
 where i.market = %(market)s
   and i.code = any(%(codes)s)
   and p.date <= %(today)s
   and extract(isodow from p.date) not in (6, 7)
   and p.date <> all(%(holidays)s)
 group by i.code
 order by i.code
"""


def confirmed_holidays(market: str, today: date) -> list[date]:
    """달력 지원 연도 안에서 today 이하 평일 중 is_session이 False인 날(정렬). 예외를 내는 날은 담지 않는다."""
    rule = RULES[market]
    is_session = rule["is_session"]
    d = date(rule["cal_min"], 1, 1)
    end = min(today, date(rule["cal_max"], 12, 31))
    out: list[date] = []
    while d <= end:
        if d.weekday() < 5:
            try:
                if not is_session(d):
                    out.append(d)
            except ValueError:
                pass
        d += timedelta(days=1)
    return out


def _as_date(v) -> date:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    return date.fromisoformat(str(v))


def _limited(items: list[str], sep: str) -> str:
    head = sep.join(items[:LIST_LIMIT])
    rest = len(items) - LIST_LIMIT
    return f"{head} 외 {rest}개" if rest > 0 else head


def judge(market: str, codes, rows, today: date) -> tuple[list[str], date | None, dict[str, date | None]]:
    """(문제 목록, 기준일, 대상 코드별 유효 마지막 날짜). rows는 (code, day) — 대상 밖 code는 무시한다."""
    codes = tuple(dict.fromkeys(codes))
    wanted = set(codes)
    seen: dict[str, list[date]] = {c: [] for c in codes}
    for code, day in rows or []:
        if code in wanted and day is not None:
            seen[code].append(_as_date(day))
    last = {c: last_trading_day(market, seen[c], today) for c in codes}
    if not codes:
        return [], None, last
    valid = [d for d in last.values() if d is not None]
    ref = max(valid) if valid else None
    missing = [c for c in codes if last[c] is None]
    stale: list[str] = []
    if ref is not None:
        for c in codes:
            d = last[c]
            if d is None:
                continue
            gap = weekdays_after(d, ref)
            if gap > STALE_WEEKDAYS:
                stale.append(f"{c} 마지막 {d.isoformat()} 평일 {gap}일")
    problems: list[str] = []
    if missing:
        problems.append(f"없음 {len(missing)}개({_limited(missing, ',')})")
    if stale:
        problems.append(f"뒤처짐 {len(stale)}개({_limited(stale, ', ')})")
    return problems, ref, last


ARG_ERROR = "인자 오류 → --markets는 KR,US 중에서, --days는 1~89 정수"


def _fmt_line(market: str, days: int, codes, ref, last, today: date, problems: list[str]) -> str:
    since = today - timedelta(days=days - 1)
    recent = sum(1 for d in last.values() if d is not None and d >= since)
    head = (f"{market} coverage: 대상 {len(codes)}개, 기준일 {ref.isoformat() if ref else '없음'}, "
            f"최근 {days}일 안에 마지막 날짜가 있는 대상 {recent}개")
    line = f"{head} → 정상" if not problems else f"{head} → 점검: {' · '.join(problems)}"
    if not codes:
        line += " (참고: 대상 없음)"
    return line


def _check_market(conn, market: str, days: int, now: datetime, codes):
    codes = tuple(dict.fromkeys(codes))
    today = local_today(market, now)
    rows: list = []
    if codes:
        params = {"market": market, "codes": list(codes), "today": today,
                  "holidays": confirmed_holidays(market, today)}
        with conn.cursor() as cur:
            cur.execute(COVERAGE_SQL, params)
            rows = list(cur.fetchall() or [])
    problems, ref, last = judge(market, codes, rows, today)
    return _fmt_line(market, days, codes, ref, last, today, problems), problems


def run(conn, markets=MARKETS, days: int = 7, now: datetime | None = None, out=print, targets=None) -> dict:
    """시장별로 대상 종목의 마지막 시세 날짜를 읽기만 해서 한 줄씩 쓴다. DB 예외는 종류 이름만.

    targets가 None이면 호출할 때 모듈 전역 TARGETS를 읽는다. now가 naive면 SQL 전에 ValueError.
    """
    if now is not None and now.tzinfo is None:
        raise ValueError("now는 시간대가 있어야 한다")
    now = now or datetime.now(timezone.utc)
    if targets is None:
        targets = TARGETS
    ok, bad = 0, 0
    problems_by: dict[str, list[str]] = {}
    broken = False
    for market in markets:
        if broken:
            msg = "점검 실패(연결 복구 실패)"
            out(f"{market} coverage: {msg}")
            problems_by[market] = [msg]
            bad += 1
            continue
        try:
            line, problems = _check_market(conn, market, days, now, targets.get(market, ()))
        except Exception as e:  # noqa: BLE001 — 메시지에 접속 문자열·값이 들 수 있어 종류만
            msg = f"점검 실패({type(e).__name__})"
            out(f"{market} coverage: {msg}")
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
    ap = _Parser(prog="python -m quant.ingest.coverage_check",
                 description="수집 대상 종목별 prices_daily 마지막 날짜를 읽기만 해서 없음·뒤처짐을 점검한다(코드·날짜·건수만 출력).")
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
