"""재무 표(fundamentals) 점검 규칙 — 읽기 전용.

시장별로 fundamentals 행이 수집 규칙(미래 접수일 없음, 기간 끝 <= 접수일, 기간 시작 < 끝, period_days 일치,
유한한 값, 출처 US=sec·KR=opendart(상장주식수만 data.go.kr), 출처별 개념·단위, KR 코드 형식)을 지키는지,
주 출처에 개념별 행이 있는지, 접수가 멈췄는지, 최근 수집이 실패했는지를 건수·날짜로만 판정한다.

- 재무 행을 만드는 곳(읽기만): sec.company_facts(US, source 'sec', 개념 = sec.CONCEPTS 키, 단위는 SEC 그대로),
  dart.to_rows(KR, source 'opendart', 단위 'KRW', 개념 = dart.ACCOUNTS 값, 코드 6자리),
  store.upsert_kr_shares(KR, source·form 'data.go.kr', 개념·단위 'shares', 시점 값).
- 상장주식수(data.go.kr)는 기간이 아니라 시점 값이다: store.upsert_kr_shares가 period_start null,
  period_end = filed_date(그날 시세 발표일), period_days 0으로 저장한다. 일반 기간 검사(after_filed·bad_period·
  bad_days)는 시작일이 있고 period_days가 맞는 행이나 끝 날짜가 접수일보다 이른 행을 통과시키므로
  이 시점 규칙은 bad_shares로 따로 센다.
- 멈춤 기준(달력일): 한국 130일 — 3분기 보고서(11월 중순)와 사업보고서(3월) 사이가 약 110일이라 여유를 둔다.
  미국 100일 — 대형주 분기 공시(10-Q·10-K) 사이 조용한 기간이 그보다 짧다.
- 개념 없음·멈춤은 주 출처(US sec·KR opendart) 행 중 접수일이 오늘 이하인 행만 본다(미래 행·상장주식수 행이
  누락·멈춤을 가리지 않게; 미래 행은 future가 센다).
- 수집 실패는 ingest_runs의 source(sec·opendart)로만 고른다. dataset은 티커·작업명이라 거르지 않는다.
  공시 목록(sec_filings·opendart_filings)과 상장주식수(data.go.kr, 시세 수집 기록)는 source가 달라 세지 않는다.
- SQL은 count·max·concept·시각만 고른다(code·value·form·fiscal_period·error·dataset을 그대로 고르지 않는다).
- 시장별 한 스냅샷: 매일 수집(quant/ingest/run.py)은 작업마다 commit한다. Postgres 기본 READ COMMITTED는
  select 문장마다 새 스냅샷을 보므로 네 SQL을 따로 실행하면 한 줄 안에 '전체 0행·행 없음'과 중간에 커밋된
  새 개념 건수·마지막 접수일·실패 건수가 섞일 수 있다. 그래서 시장마다 rollback → SNAPSHOT_SQL
  ('repeatable read, read only' 트랜잭션의 첫 문장) → 네 select → rollback 순서로 같은 시점을 읽는다.
- insert·update·delete·commit을 하지 않는다.
"""
from __future__ import annotations

import argparse
import functools
import os
import sys
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from . import dart, sec
from .filings_check import RULES as _FC_RULES
from .filings_check import local_today, weekdays_after  # noqa: F401 — weekdays_after는 다시 내보내기용

MARKETS = ("KR", "US")
MAX_DAYS = 89

SEC_CONCEPTS = frozenset(sec.CONCEPTS)
DART_CONCEPTS = frozenset(dart.ACCOUNTS.values())

RULES: dict[str, dict] = {
    "US": {
        "tz": "America/New_York",
        "main_source": "sec",
        # 출처 → (허용 개념, 단위(None이면 검사 안 함))
        "allowed": {"sec": (SEC_CONCEPTS, None)},
        "required_concepts": SEC_CONCEPTS,
        "stale_days": 100,
        "code_re": None,
    },
    "KR": {
        "tz": "Asia/Seoul",
        "main_source": "opendart",
        "allowed": {"opendart": (DART_CONCEPTS, "KRW"), "data.go.kr": (frozenset({"shares"}), "shares")},
        "required_concepts": DART_CONCEPTS,
        "stale_days": 130,
        "code_re": "^[0-9A-Z]{6}$",
    },
}

# filings_check.local_today는 filings_check.RULES의 시간대를 쓴다. 두 규칙 표의 시간대가 같아야 그대로 쓸 수 있다.
assert set(RULES) == set(MARKETS)
assert all(_FC_RULES[m]["tz"] == RULES[m]["tz"] for m in MARKETS)

# 출처별 개념·단위 파라미터 이름. 그 시장에 없는 출처는 null을 넘겨 개념·단위 검사를 건너뛴다(bad_source가 센다).
_SOURCE_KEYS = {"sec": "sec", "opendart": "opendart", "data.go.kr": "datagokr"}

# 시장마다 읽기 트랜잭션의 첫 문장. 네 select가 같은 시점(첫 select의 스냅샷)을 보고, 쓰기는 거부된다.
SNAPSHOT_SQL = "set transaction isolation level repeatable read, read only"

# 파라미터: market_params가 만든다.
# PostgreSQL에서 NaN은 모든 수보다 크게 비교된다(NaN < 'Infinity'는 거짓). 그래서
# 'not (value > -Infinity and value < Infinity)'는 NaN·+무한대·-무한대를 모두 센다.
# `<> all(null::text[])`·`<> null`·`!~ null`은 null이라 filter에서 세지 않는다(그 시장에 없는 검사를 끄는 데 쓴다).
MARKET_SQL = """
select count(*) as total,
       count(*) filter (where filed_date between %(since)s and %(today)s) as recent,
       count(distinct code) as codes,
       count(*) filter (where filed_date > %(today)s) as future,
       count(*) filter (where period_end > filed_date) as after_filed,
       count(*) filter (where period_start is not null and period_start >= period_end) as bad_period,
       count(*) filter (where period_days <> coalesce(period_end - period_start, 0)) as bad_days,
       count(*) filter (where not (value > '-Infinity'::float8 and value < 'Infinity'::float8)) as bad_value,
       count(*) filter (where source <> all(%(sources)s::text[])) as bad_source,
       count(*) filter (where (source = 'sec' and concept <> all(%(sec_concepts)s::text[]))
                           or (source = 'opendart' and concept <> all(%(opendart_concepts)s::text[]))
                           or (source = 'data.go.kr' and concept <> all(%(datagokr_concepts)s::text[]))) as bad_concept,
       count(*) filter (where (source = 'opendart' and unit <> %(opendart_unit)s::text)
                           or (source = 'data.go.kr' and unit <> %(datagokr_unit)s::text)) as bad_unit,
       count(*) filter (where code !~ %(code_re)s::text) as bad_code,
       count(*) filter (where source = 'data.go.kr'
                          and (period_start is not null or period_end <> filed_date or period_days <> 0)) as bad_shares
  from fundamentals
 where market = %(market)s
"""

MARKET_COLUMNS = ("total", "recent", "codes", "future", "after_filed", "bad_period", "bad_days", "bad_value",
                  "bad_source", "bad_concept", "bad_unit", "bad_code", "bad_shares")

# 주 출처에서 접수일이 오늘 이하인 행의 개념별 건수. 파라미터: market, source, today
CONCEPT_SQL = """
select concept, count(*) as n
  from fundamentals
 where market = %(market)s
   and source = %(source)s
   and filed_date <= %(today)s
 group by concept
"""

# 주 출처에서 접수일이 오늘 이하인 마지막 접수일. 파라미터: market, source, today
LATEST_SQL = """
select max(filed_date) as latest
  from fundamentals
 where market = %(market)s
   and source = %(source)s
   and filed_date <= %(today)s
"""

# 최근 구간(그 시장 현지 since 00:00 ~ now)에 시작한 재무 수집 기록. 파라미터: source, since_ts, now_ts
RUNS_SQL = """
select count(*) filter (where status = 'failed') as failed,
       count(*) as total,
       max(coalesce(finished_at, started_at)) as last_at
  from ingest_runs
 where source = %(source)s
   and started_at between %(since_ts)s and %(now_ts)s
"""

_COUNT_ITEMS = MARKET_COLUMNS[3:]


def market_params(market: str, today: date, since: date) -> dict:
    """MARKET_SQL·CONCEPT_SQL·LATEST_SQL 파라미터(허용 출처·개념 배열 포함)."""
    rule = RULES[market]
    p: dict = {"market": market, "today": today, "since": since, "source": rule["main_source"],
               "sources": sorted(rule["allowed"]), "code_re": rule["code_re"]}
    for src, key in _SOURCE_KEYS.items():
        concepts, unit = rule["allowed"].get(src, (None, None))
        p[f"{key}_concepts"] = sorted(concepts) if concepts is not None else None
        if key != "sec":
            p[f"{key}_unit"] = unit
    return p


def runs_params(market: str, since_ts: datetime, now_ts: datetime) -> dict:
    """RUNS_SQL 파라미터(주 출처만; dataset 조건 없음)."""
    return {"source": RULES[market]["main_source"], "since_ts": since_ts, "now_ts": now_ts}


def missing_concepts(market: str, concept_counts: dict | None) -> list[str]:
    counts = concept_counts or {}
    return sorted(c for c in RULES[market]["required_concepts"] if not int(counts.get(c) or 0))


def judge(market: str, stats: dict, concept_counts: dict | None, latest_filed: date | None,
          runs: dict | None, today: date) -> list[str]:
    """한 시장의 집계·개념별 건수·마지막 접수일·최근 수집 기록으로 문제 목록(항목 이름·건수·날짜만)을 만든다."""
    rule = RULES[market]
    problems: list[str] = []
    if not stats.get("total"):
        problems.append("행 없음")
    else:
        for key in _COUNT_ITEMS:
            n = int(stats.get(key) or 0)
            if n > 0:
                problems.append(f"{key} {n}")
        missing = missing_concepts(market, concept_counts)
        if missing:
            problems.append(f"개념 없음({','.join(missing)})")
        if latest_filed is None:
            problems.append("멈춤(마지막 접수일 없음)")
        else:
            gap = (today - latest_filed).days
            if gap > rule["stale_days"]:
                problems.append(f"멈춤(마지막 접수일 {latest_filed.isoformat()}, {gap}일)")
    failed = int((runs or {}).get("failed") or 0)
    if failed > 0:
        problems.append(f"최근 수집 실패 {failed}건")
    return problems


def concept_summary(market: str, concept_counts: dict | None) -> str:
    """필수 개념만 이름순으로 '<이름> n'. DB에서 온 그 밖의 개념 이름은 출력하지 않는다(bad_concept가 센다)."""
    counts = concept_counts or {}
    return ", ".join(f"{c} {int(counts.get(c) or 0)}" for c in sorted(RULES[market]["required_concepts"]))


# ---- 독립 명령 ------------------------------------------------------------------

ARG_ERROR = "인자 오류 → --markets는 KR,US 중에서, --days는 1~89 정수"


def _fmt_line(market: str, days: int, stats: dict, concept_counts, latest_filed, runs, today: date,
              problems: list[str]) -> str:
    if latest_filed is None:
        latest_txt = "없음"
    else:
        latest_txt = f"{latest_filed.isoformat()}({(today - latest_filed).days}일 전)"
    runs = runs or {}
    head = (f"{market} fundamentals: 종목 {int(stats.get('codes') or 0)}개, "
            f"전체 {int(stats.get('total') or 0)}행, 최근 {days}일 접수 {int(stats.get('recent') or 0)}행, "
            f"마지막 접수일 {latest_txt}, 개념 {concept_summary(market, concept_counts)}, "
            f"최근 수집 {int(runs.get('total') or 0)}회 중 실패 {int(runs.get('failed') or 0)}")
    return f"{head} → 정상" if not problems else f"{head} → 점검: {' · '.join(problems)}"


def _check_market(conn, market: str, days: int, now: datetime):
    rule = RULES[market]
    today = local_today(market, now)
    since = today - timedelta(days=days - 1)
    since_ts = datetime.combine(since, time(0, 0), tzinfo=ZoneInfo(rule["tz"]))
    mp = market_params(market, today, since)
    rp = runs_params(market, since_ts, now)
    conn.rollback()  # 앞 시장의 읽기 트랜잭션을 닫는다(쓰기 없음)
    with conn.cursor() as cur:
        cur.execute(SNAPSHOT_SQL)
        cur.execute(MARKET_SQL, mp)
        row = cur.fetchone()
        stats = dict(zip(MARKET_COLUMNS, row)) if row is not None else {}
        cur.execute(CONCEPT_SQL, mp)
        counts = {c: n for c, n in (cur.fetchall() or [])}
        cur.execute(LATEST_SQL, mp)
        r = cur.fetchone()
        latest = r[0] if r is not None else None
        cur.execute(RUNS_SQL, rp)
        r = cur.fetchone()
    conn.rollback()  # 스냅샷을 닫는다
    runs = {"failed": r[0], "total": r[1], "last_at": r[2]} if r is not None else None
    problems = judge(market, stats, counts, latest, runs, today)
    return _fmt_line(market, days, stats, counts, latest, runs, today, problems), problems


def run(conn, markets=MARKETS, days: int = 7, now: datetime | None = None, out=print) -> dict:
    """시장별로 읽기 전용 한 스냅샷에서 집계하고 한 줄씩 쓴다. DB 예외는 밖으로 내보내지 않는다(종류 이름만).

    연결은 autocommit이 꺼져 있어야 한다(psycopg.connect 기본) — SNAPSHOT_SQL이 트랜잭션의 첫 문장이어야 한다.
    now가 naive면 인자 오류라 SQL을 실행하기 전에 ValueError를 그대로 던진다. commit은 부르지 않는다.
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
            out(f"{market} fundamentals: {msg}")
            problems_by[market] = [msg]
            bad += 1
            continue
        try:
            line, problems = _check_market(conn, market, days, now)
        except Exception as e:  # noqa: BLE001 — 메시지에 접속 문자열·값이 들 수 있어 종류만
            msg = f"점검 실패({type(e).__name__})"
            out(f"{market} fundamentals: {msg}")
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
    ap = _Parser(prog="python -m quant.ingest.fundamentals_check",
                 description="fundamentals 표의 재무 행 규칙과 개념 없음·접수 멈춤·수집 실패를 읽기만 해서 "
                             "점검한다(건수·날짜만 출력).")
    ap.add_argument("--markets", type=_markets_arg, default=MARKETS, help="쉼표 구분 시장 KR,US(기본 둘 다)")
    ap.add_argument("--days", type=_days_arg, default=7,
                    help=f"최근 접수 행 수·수집 기록 구간(일, 1~{MAX_DAYS}). 기본 7")
    a = ap.parse_args(argv)
    out = functools.partial(print, flush=True)
    url = os.environ.get("DATABASE_URL")
    if not url:
        out("DATABASE_URL 없음 → 점검 건너뜀")
        return 0
    try:
        import psycopg
        conn = psycopg.connect(url)  # 기본 autocommit 꺼짐 — run의 시장별 스냅샷에 필요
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
