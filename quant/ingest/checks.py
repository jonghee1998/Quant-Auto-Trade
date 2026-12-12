"""수집 점검 한 번에 돌리기 — 읽기 전용.

시세·뉴스·재무·공시·화면 요약·수집 기록·상세 표·종목별 시세·저장 공간(runs·detail·coverage·storage) 아홉 점검(각 *_check 모듈의 run)을 연결 하나로 차례로 돌리고 종료 코드 하나로 묶는다.
기존 모듈의 본문은 바꾸지 않고 run(conn, days=, now=, out=)만 부른다(시장 인자는 넘기지 않아 각 모듈 기본값).

- 각 점검 앞에 '[이름]' 한 줄을 쓰고 conn.rollback()으로 앞 점검이 남긴 트랜잭션을 닫는다. 그래서 news·
  fundamentals·daily_brief·runs의 SNAPSHOT_SQL은 앞 점검(prices·filings는 끝에 rollback하지 않음) 뒤에도
  트랜잭션의 첫 문장이 된다.
- detail(상세 표)은 coverage 앞 점검이며 자기 run 안에서 rollback → SNAPSHOT_SQL → 집계 → rollback으로 끝나므로,
  뒤 점검의 스냅샷 규칙(트랜잭션 첫 문장)을 깨지 않는다. coverage(종목별 시세)는 마지막 점검이며 시장마다 단일
  SQL 문장(COVERAGE_SQL)을 run_all의 rollback 뒤 새 트랜잭션에서 돈다. storage(저장 공간)는 그 뒤 아홉 번째로
  public 카탈로그의 표 크기만 읽는 단일 SQL(STORAGE_SQL)이고 끝에 스스로 rollback한다.
- 분류: (a) run이 예외를 던지면 '[이름] 점검 실패(종류)'만 쓰고 failed, (b) 반환 problems 안에 '점검 실패('로
  시작하는 문구가 있으면 failed(기존 run이 SQL 예외·연결 복구 실패를 안에서 잡아 넣는 고정 문구),
  (c) 아니고 problem > 0이면 problem, (d) 아니면 ok.
- run_all 자신의 rollback이 실패하면 '연결 복구 실패(종류)'를 쓰고 그 점검과 남은 점검은 부르지 않고
  모두 '점검 실패(연결 복구 실패)'로 failed.
- 출력은 고정 이름·건수·날짜·예외 종류 이름만(예외 메시지에는 접속 문자열·값이 들 수 있다). 단 coverage 줄에는
  저장소 상수(TARGETS)의 공개 수집 대상 코드가, storage 줄에는 public 표 이름(공개 스키마)·크기·추정 행 수가 나온다.
- insert·update·delete·commit을 하지 않는다.
"""
from __future__ import annotations

import argparse
import functools
import os
import sys
from datetime import datetime

from . import (coverage_check, daily_brief_check, detail_check, filings_check, fundamentals_check, news_check,
               prices_check, runs_check, storage_check)

CHECKS = (
    ("prices", prices_check),
    ("news", news_check),
    ("fundamentals", fundamentals_check),
    ("filings", filings_check),
    ("daily_brief", daily_brief_check),
    ("runs", runs_check),
    ("detail", detail_check),
    ("coverage", coverage_check),
    ("storage", storage_check),
)
NAMES = tuple(n for n, _ in CHECKS)
MAX_DAYS = 89
FAILED_PREFIX = "점검 실패("
BROKEN_MSG = "점검 실패(연결 복구 실패)"


def classify(res) -> str:
    """기존 run 반환값({'ok','problem','problems'})을 'ok'|'problem'|'failed'로."""
    problems = res.get("problems") or {}
    for items in problems.values():
        for p in items or ():
            if isinstance(p, str) and p.startswith(FAILED_PREFIX):
                return "failed"
    return "problem" if int(res.get("problem") or 0) > 0 else "ok"


def run_all(conn, names=None, days: int = 7, now: datetime | None = None, out=print, checks=None) -> dict:
    """고른 점검을 CHECKS 순서로 한 연결에서 차례로 돌리고 분류·합계를 쓴다. commit은 부르지 않는다.

    names가 None이면 전부, checks가 None이면 호출 시점의 모듈 CHECKS를 쓴다.
    """
    if now is not None and now.tzinfo is None:
        raise ValueError("now는 시간대가 있어야 한다")
    if checks is None:
        checks = CHECKS
    wanted = {n for n, _ in checks} if names is None else set(names)
    by: dict[str, str] = {}
    broken = False
    for name, mod in checks:
        if name not in wanted:
            continue
        out(f"[{name}]")
        if broken:
            out(f"[{name}] {BROKEN_MSG}")
            by[name] = "failed"
            continue
        try:
            conn.rollback()  # 앞 점검이 남긴 읽기 트랜잭션을 닫는다(쓰기 없음)
        except Exception as e:  # noqa: BLE001 — 메시지에 접속 문자열이 들 수 있어 종류만
            out(f"연결 복구 실패({type(e).__name__})")
            out(f"[{name}] {BROKEN_MSG}")
            by[name] = "failed"
            broken = True
            continue
        try:
            res = mod.run(conn, days=days, now=now, out=out)
        except Exception as e:  # noqa: BLE001 — 메시지에 접속 문자열·값이 들 수 있어 종류만
            out(f"[{name}] 점검 실패({type(e).__name__})")
            by[name] = "failed"
            continue
        try:
            by[name] = classify(res)
        except Exception as e:  # noqa: BLE001 — 반환 모양이 다르면 실패로 센다
            out(f"[{name}] 점검 실패({type(e).__name__})")
            by[name] = "failed"
    ok = sum(1 for v in by.values() if v == "ok")
    problem = sum(1 for v in by.values() if v == "problem")
    failed = sum(1 for v in by.values() if v == "failed")
    line = f"전체: 정상 {ok}, 점검 {problem}, 실패 {failed}"
    bad = [n for n, v in by.items() if v != "ok"]
    if bad:
        line += " → " + ", ".join(bad)
    out(line)
    return {"ok": ok, "problem": problem, "failed": failed, "by": by}


# ---- 독립 명령 ------------------------------------------------------------------

ARG_ERROR = f"인자 오류 → --checks는 {','.join(NAMES)} 중에서, --days는 1~{MAX_DAYS} 정수"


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


def _checks_arg(s: str) -> tuple[str, ...]:
    items = [x.strip() for x in s.split(",") if x.strip()]
    if not items or any(x not in NAMES for x in items):
        raise argparse.ArgumentTypeError("모르는 점검")
    return tuple(n for n in NAMES if n in items)  # 중복 제거, CHECKS 순서


def main(argv: list[str] | None = None) -> int:
    ap = _Parser(prog="python -m quant.ingest.checks",
                 description="시세·뉴스·재무·공시·화면 요약·수집 기록·상세 표·종목별 시세·저장 공간 아홉 점검을 연결 하나로 차례로 읽기만 해서 "
                             "돌린다(건수·날짜만 출력, coverage는 공개 수집 대상 코드, storage는 표 이름·크기도 출력).")
    ap.add_argument("--checks", type=_checks_arg, default=NAMES, help=f"쉼표 구분 점검 이름 {','.join(NAMES)}(기본 전부)")
    ap.add_argument("--days", type=_days_arg, default=7, help=f"최근 구간(일, 1~{MAX_DAYS}). 기본 7")
    a = ap.parse_args(argv)
    out = functools.partial(print, flush=True)
    url = os.environ.get("DATABASE_URL")
    if not url:
        out("DATABASE_URL 없음 → 점검 건너뜀")
        return 0
    try:
        import psycopg
        conn = psycopg.connect(url)  # 기본 autocommit 꺼짐 — news·fundamentals·daily_brief 스냅샷에 필요
    except Exception as e:  # noqa: BLE001 — 메시지에 접속 문자열이 들 수 있어 종류만
        out(f"DB 연결 실패({type(e).__name__})")
        return 1
    s = None
    try:
        s = run_all(conn, names=a.checks, days=a.days, out=out)
    except Exception as e:  # noqa: BLE001 — run_all은 점검 예외를 잡지만, 남은 예외도 종류만
        out(f"점검 실패({type(e).__name__})")
    finally:
        try:
            conn.close()
        except Exception as e:  # noqa: BLE001
            out(f"연결 닫기 실패({type(e).__name__})")
    return 1 if s is None or s["problem"] > 0 or s["failed"] > 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
