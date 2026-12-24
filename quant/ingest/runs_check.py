"""수집 기록 표(ingest_runs) 점검 — 읽기 전용.

데이터 상태 화면(lib/streak.ts·lib/status.ts)과 같은 SQL·규칙으로 소스별 연속 일수와 1단계 '2주 연속' 판정을 내고,
기록 이상(멈춘 running 등)을 센다. 값·error 문구·dataset(티커·작업명)·rows 값은 고르지도 출력하지도 않는다.

- 같은 SQL: STREAK_DAYS_SQL은 lib/streak.ts 문장과 글자 그대로 같고 자리표시자만 $1→%(since)s, $2→%(today)s.
  REQUIRED_SOURCES_SQL도 같은 문장. 순수 함수(add_days·streak_window·day_ok·collect_streak·judge_phase1·
  streak_label)는 lib/streak.ts의 같은 이름 함수와 같은 규칙(같은 날 두 번이면 실패 우선, 그다음 성공).
- 화면과 같은 판정의 전제: (가) 같은 KST 기준일(today)과 같은 ingest_runs 기록, (나) 기록 날짜를 ISO
  (YYYY-MM-DD)로 읽었을 때, (다) 같은 (source, dataset, started_at) 완료 행이 상태가 다르게 둘 이상 없을 때.
  (나) 화면(lib/status.ts)은 세션 DateStyle을 고정하지 않고 day 문자열을 그대로 판정에 넘기므로 화면 세션이
  ISO가 아니면(예: 'SQL, DMY') 화면은 ISO 날짜 키를 찾지 못해 다르게 보일 수 있다. 이 명령은 스냅샷 안에서
  'set local datestyle to ISO, YMD'로 ISO를 받아 판정한다(트랜잭션 끝 rollback으로 사라져 호출자 세션 설정은
  그대로). (다) distinct on은 started_at이 같은 행끼리 순서를 정하지 않는다 — 화면 SQL을 바꾸지 않는 범위라
  타이브레이커를 더하지 않는다.
- 날짜 형식 계약: 그래도 STREAK_DAYS 결과의 day가 ^\\d{4}-\\d{2}-\\d{2}$가 아니면 그 행을 버리고 판정을 계속하지
  않는다(오늘 실패 행을 버리면 어제부터 세어 잘못된 '달성'이 나올 수 있다). 그런 소스는 '연속 확인 못 함',
  1단계는 '판정 보류(날짜 형식 밖)'이고 어느 소스에도 '(2주 달성)'을 붙이지 않으며, problems에 '날짜 형식 밖(k건)'.
- 시각: now(시간대 필수)를 먼저 UTC로 바꾼 뒤 since_ts(-days일)·stale_ts(-6시간)·future_ts(+10분)를 계산한다
  (지역 시간대 값에서 바로 빼면 DST 전환 때 실제 경과 시간과 어긋난다). KST 오늘 = 같은 UTC 순간 + 9시간.
- 기록 이상(전체 이력): no_finish(완료인데 finished_at 없음), running_finished(running인데 finished_at 있음),
  bad_order(finished_at < started_at), future(started_at > now+10분), neg_rows(rows < 0), 멈춘 running
  (started_at < now-6시간; GitHub Actions 작업은 최대 6시간이라 죽은 실행이 남긴 행). 최근 구간은 started_at 기준
  [now-days일, now] 양끝 포함.
- 점검(problems): 활동 중(최근 구간 완료 기록 있음)인데 연속 0일인 필수 소스 수, 기록 이상 각 항목, 최근 구간의
  멈춘 running, 날짜 형식 밖. 1단계 미달·판정 보류 문구, 오래 멈춘 필수 소스, 최근 실패 수, 전체 멈춘 running은 참고.
- 소스 이름: KNOWN_SOURCES(수집 코드가 쓰는 공개 고정 이름)에 있는 이름만 출력하고, 밖이면 '(등록 밖 소스)'.
- 한 스냅샷: rollback → SNAPSHOT_SQL → DATESTYLE_SQL → REQUIRED_SOURCES_SQL → STREAK_DAYS_SQL →
  ACTIVE_SOURCES_SQL → HEALTH_SQL → rollback. 연결은 autocommit이 꺼져 있어야 한다(psycopg.connect 기본).
  insert·update·delete·commit을 하지 않는다.
"""
from __future__ import annotations

import argparse
import functools
import os
import re
import sys
from datetime import date, datetime, timedelta, timezone

from .ecos import SOURCE as _ECOS_SOURCE
from .filings import SOURCE_KR as _FILINGS_KR
from .filings import SOURCE_US as _FILINGS_US

NAME = "runs"
STREAK_GOAL = 14
STREAK_WINDOW = 30
STALE_HOURS = 6
FUTURE_MINUTES = 10
MAX_DAYS = 89
HIDDEN = "(등록 밖 소스)"

# 수집 코드가 ingest_runs에 쓰는 공개 고정 이름(quant/ingest/run.py plan()·ecos·filings)
KNOWN_SOURCES = frozenset({
    "tiingo", "fred", "ecb", "westmetall", "data.go.kr", "google_news", "naver", "finnhub", "opendart", "sec",
    _ECOS_SOURCE, _FILINGS_KR, _FILINGS_US,
})

SNAPSHOT_SQL = "set transaction isolation level repeatable read, read only"
# 트랜잭션 안에서만 적용(rollback으로 사라짐) — day::text를 ISO로 받는다
DATESTYLE_SQL = "set local datestyle to ISO, YMD"

# lib/streak.ts와 글자 그대로 같다(자리표시자만 다름). since·today = 'YYYY-MM-DD'
STREAK_DAYS_SQL = (
    "with r as (select source, dataset, (started_at at time zone 'Asia/Seoul')::date as day, status, started_at from ingest_runs "
    "where status <> 'running' and (started_at at time zone 'Asia/Seoul')::date between %(since)s::date and %(today)s::date), "
    'l as (select distinct on (source, day, dataset) * from r order by source, day, dataset, started_at desc) '
    'select source, day::text as day, array_agg(status) as statuses from l group by source, day'
)

REQUIRED_SOURCES_SQL = "select distinct source from ingest_runs where status <> 'running'"

# 최근 구간(started_at 기준 [since_ts, now] 양끝 포함)에 완료 기록이 있는 소스
ACTIVE_SOURCES_SQL = """
select distinct source
  from ingest_runs
 where status <> 'running'
   and started_at >= %(since_ts)s
   and started_at <= %(now)s
"""

# count만 고른다. 파라미터: now, since_ts, stale_ts, future_ts(모두 UTC)
HEALTH_SQL = """
select count(*) filter (where status <> 'running' and finished_at is null) as no_finish,
       count(*) filter (where status = 'running' and finished_at is not null) as running_finished,
       count(*) filter (where finished_at < started_at) as bad_order,
       count(*) filter (where started_at > %(future_ts)s) as future,
       count(*) filter (where rows < 0) as neg_rows,
       count(*) filter (where status = 'running' and started_at < %(stale_ts)s) as stale_all,
       count(*) filter (where status = 'running' and started_at < %(stale_ts)s
                          and started_at >= %(since_ts)s) as stale_recent,
       count(*) filter (where status <> 'running' and started_at >= %(since_ts)s
                          and started_at <= %(now)s) as recent_done,
       count(*) filter (where status = 'failed' and started_at >= %(since_ts)s
                          and started_at <= %(now)s) as recent_failed
  from ingest_runs
"""

HEALTH_COLUMNS = ("no_finish", "running_finished", "bad_order", "future", "neg_rows", "stale_all", "stale_recent",
                  "recent_done", "recent_failed")
ANOMALY_ITEMS = ("no_finish", "running_finished", "bad_order", "future", "neg_rows")

_ISO_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


# ---- 순수 함수(lib/streak.ts와 같은 규칙) -----------------------------------------------

def kst_today(now_utc: datetime) -> str:
    """그 순간의 KST 날짜 'YYYY-MM-DD'(lib/streak.ts kstToday와 같다: UTC + 9시간)."""
    return (now_utc.astimezone(timezone.utc) + timedelta(hours=9)).date().isoformat()


def add_days(day: str, n: int) -> str:
    return (date.fromisoformat(day) + timedelta(days=n)).isoformat()


def streak_window(today: str) -> dict:
    return {"since": add_days(today, -(STREAK_WINDOW - 1)), "today": today}


def day_ok(statuses) -> bool | None:
    """dataset별 마지막 완료 상태 → 모두 성공 True, 하나라도 실패 False, 완료 없음 None."""
    done = [s for s in (statuses or []) if s != "running"]
    if not done:
        return None
    if any(s == "failed" for s in done):
        return False
    return all(s in ("success", "partial") for s in done)


def collect_streak(days, today: str, since: str) -> tuple[int, bool]:
    """오늘부터 거꾸로 True가 이어지는 날 수. 오늘이 None/없음이면 어제부터, 오늘이 False면 0."""
    m: dict[str, bool | None] = {}
    for d, ok in days:
        if d > today or d < since:
            continue
        prev = m.get(d, "missing")
        if prev is False:
            continue
        if prev is True and ok is None:
            continue
        m[d] = ok
    t = m.get(today)
    if t is False:
        return 0, False
    cur = today if t is True else add_days(today, -1)
    n = 0
    last = None
    while cur >= since and m.get(cur) is True:
        n += 1
        last = cur
        cur = add_days(cur, -1)
    return n, (n > 0 and last == since)


def streak_label(n: int | None, capped: bool) -> str:
    if n is None:
        return "연속 확인 못 함"
    return f"연속 {n}일" + (" 이상" if capped else "") + ("(2주 달성)" if n >= STREAK_GOAL else "")


def judge_phase1(required, streak_days: dict, today: str) -> dict:
    """필수 소스가 모두 STREAK_GOAL일 이상이면 달성(소스 0개면 미달)."""
    since = streak_window(today)["since"]
    names = sorted(set(required))
    behind = [s for s in names if collect_streak(streak_days.get(s, []), today, since)[0] < STREAK_GOAL]
    return {"done": bool(names) and not behind, "required": len(names), "behind": behind}


def time_params(now: datetime, days: int) -> dict:
    """UTC로 바꾼 뒤 시각 경계를 timedelta로 계산한다."""
    u = now.astimezone(timezone.utc)
    return {"now": u, "since_ts": u - timedelta(days=days), "stale_ts": u - timedelta(hours=STALE_HOURS),
            "future_ts": u + timedelta(minutes=FUTURE_MINUTES)}


def _num(v) -> int:
    return int(v or 0)


# ---- 판정·출력 --------------------------------------------------------------------------

def judge(required, streak_rows, active, health: dict, today: str, days: int, known=KNOWN_SOURCES):
    """조회 결과로 (출력 줄 목록, problems)를 만든다. 소스 이름은 허용 목록 밖이면 가린다."""
    since = streak_window(today)["since"]
    by: dict[str, list] = {}
    bad_sources: set[str] = set()
    bad_rows = 0
    for source, day, statuses in streak_rows:
        if not isinstance(day, str) or not _ISO_DAY.fullmatch(day):
            bad_rows += 1
            bad_sources.add(source)
            continue
        by.setdefault(source, []).append((day, day_ok(statuses)))
    hold = bad_rows > 0
    names = sorted(set(required))
    active = set(active)

    def disp(s):
        return s if s in known else HIDDEN

    lines: list[str] = []
    broken = old = 0
    for s in names:
        if s in bad_sources:
            lines.append(f"{disp(s)}: {streak_label(None, False)}")
            continue
        n, capped = collect_streak(by.get(s, []), today, since)
        label = streak_label(n, capped)
        if hold:
            label = label.replace("(2주 달성)", "")
        lines.append(f"{disp(s)}: {label}")
        if n == 0:
            if s in active:
                broken += 1
            else:
                old += 1
    if hold:
        lines.append("1단계 2주 연속: 판정 보류(날짜 형식 밖)")
    else:
        p = judge_phase1(names, by, today)
        if p["required"] == 0:
            lines.append("1단계 2주 연속: 미달(완료 기록 없음)")
        elif p["done"]:
            lines.append(f"1단계 2주 연속: 달성(필수 {p['required']}개)")
        else:
            lines.append(f"1단계 2주 연속: 미달(필수 {p['required']}개 중 {len(p['behind'])}개 부족)")
    if old:
        lines.append(f"오래 멈춘 필수 소스 {old}개(참고)")

    problems: list[str] = []
    if broken:
        problems.append(f"연속 끊김(소스 {broken}개)")
    anomalies = [f"{k} {_num(health.get(k))}" for k in ANOMALY_ITEMS if _num(health.get(k)) > 0]
    problems.extend(anomalies)
    if _num(health.get("stale_recent")) > 0:
        problems.append(f"멈춘 running(최근 {days}일 {_num(health.get('stale_recent'))}건)")
    if bad_rows:
        problems.append(f"날짜 형식 밖({bad_rows}건)")

    head = (f"{NAME}: 기록 이상 {', '.join(anomalies) if anomalies else '없음'}"
            f"·최근 {days}일 완료 {_num(health.get('recent_done'))}건(실패 {_num(health.get('recent_failed'))}건)"
            f"·멈춘 running 전체 {_num(health.get('stale_all'))}건")
    lines.append(f"{head} → 정상" if not problems else f"{head} → 점검: {' · '.join(problems)}")
    return lines, problems


def _check(conn, days: int, now_utc: datetime, known):
    today = kst_today(now_utc)
    win = streak_window(today)
    tp = time_params(now_utc, days)
    conn.rollback()  # 앞 트랜잭션을 닫는다(쓰기 없음)
    with conn.cursor() as cur:
        cur.execute(SNAPSHOT_SQL)
        cur.execute(DATESTYLE_SQL)
        cur.execute(REQUIRED_SOURCES_SQL)
        required = [r[0] for r in cur.fetchall()]
        cur.execute(STREAK_DAYS_SQL, {"since": win["since"], "today": win["today"]})
        streak_rows = [(r[0], r[1], list(r[2] or [])) for r in cur.fetchall()]
        cur.execute(ACTIVE_SOURCES_SQL, {"since_ts": tp["since_ts"], "now": tp["now"]})
        active = [r[0] for r in cur.fetchall()]
        cur.execute(HEALTH_SQL, tp)
        row = cur.fetchone()
    conn.rollback()  # 스냅샷을 닫는다(set local도 함께 사라짐)
    health = dict(zip(HEALTH_COLUMNS, row)) if row is not None else {}
    return judge(required, streak_rows, active, health, today, days, known)


def run(conn, days: int = 7, now: datetime | None = None, out=print, known_sources=KNOWN_SOURCES) -> dict:
    """한 읽기 전용 스냅샷에서 ingest_runs를 집계해 소스별 연속 줄·1단계 줄·기록 줄과 합계를 쓴다.

    DB 예외는 밖으로 내보내지 않는다(종류 이름만). 연결은 autocommit이 꺼져 있어야 한다(psycopg.connect 기본).
    now가 naive면 SQL 실행 전에 ValueError를 그대로 던진다. now는 UTC로 바꾼 뒤 계산한다. commit은 부르지 않는다.
    """
    if now is not None and now.tzinfo is None:
        raise ValueError("now는 시간대가 있어야 한다")
    now_utc = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    ok, bad = 0, 0
    try:
        lines, problems = _check(conn, days, now_utc, known_sources)
    except Exception as e:  # noqa: BLE001 — 메시지에 접속 문자열·값이 들 수 있어 종류만
        msg = f"점검 실패({type(e).__name__})"
        out(f"{NAME}: {msg}")
        problems = [msg]
        try:
            conn.rollback()
        except Exception as e2:  # noqa: BLE001
            out(f"연결 복구 실패({type(e2).__name__})")
    else:
        for line in lines:
            out(line)
    if problems:
        bad += 1
    else:
        ok += 1
    out(f"합계: 정상 {ok}, 점검 {bad}")
    return {"ok": ok, "problem": bad, "problems": {NAME: problems}}


# ---- 독립 명령 ------------------------------------------------------------------

ARG_ERROR = f"인자 오류 → --days는 1~{MAX_DAYS} 정수"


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
    ap = _Parser(prog="python -m quant.ingest.runs_check",
                 description="수집 기록(ingest_runs)을 읽기만 해서 소스별 연속 일수·1단계 판정·기록 이상을 "
                             "점검한다(고정 소스 이름·건수·날짜만 출력).")
    ap.add_argument("--days", type=_days_arg, default=7, help=f"최근 구간(일, 1~{MAX_DAYS}). 기본 7")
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
    except Exception as e:  # noqa: BLE001
        out(f"점검 실패({type(e).__name__})")
    finally:
        try:
            conn.close()
        except Exception as e:  # noqa: BLE001
            out(f"연결 닫기 실패({type(e).__name__})")
    return 1 if s is None or s["problem"] > 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
