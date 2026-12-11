"""DB 저장 공간 점검 — 읽기 전용(Neon 무료 512MB).

public 스키마의 표(relkind 'r')·구체화 뷰('m')마다 이름·전체 크기(pg_total_relation_size, 색인·TOAST 포함)·
추정 행 수(pg_class.reltuples)를 카탈로그에서만 읽는다. 어떤 표의 값 열·행도 읽지 않는다.

- 관계 기준은 데이터 상태 화면의 합계 조회(lib/status.ts dbBytes: public·relkind in ('r','m'))와 같다.
  분할 표 부모('p')는 넣지 않는다(크기 0인 부모가 목록에 섞이지 않고 합계가 같음).
- 합계 >= LIMIT_BYTES*WARN_RATIO면 '무료 한도의 80% 이상(P%)', 합계 > LIMIT_BYTES면 '무료 한도 넘음(P%)'도 점검.
  표가 하나도 없으면 '표 없음'(점검 아님).
- 출력은 표 이름(db/migrations에 공개된 스키마 이름)·크기·추정 행 수·예외 종류 이름뿐이다.
- insert·update·delete·commit·set·vacuum·analyze를 하지 않는다. 끝에 rollback으로 읽기 트랜잭션을 닫는다.
"""
from __future__ import annotations

import argparse
import functools
import os
import sys
from datetime import datetime

NAME = "storage"
LIMIT_BYTES = 512 * 1024 * 1024
WARN_RATIO = 0.8
LIST_LIMIT = 5
MAX_DAYS = 89
_MB = 1024 * 1024

# 카탈로그만 읽는다(값 열 없음). 크기 내림차순·이름 오름차순.
STORAGE_SQL = """
select c.relname::text as name,
       pg_total_relation_size(c.oid)::bigint as bytes,
       c.reltuples::float8 as est_rows
  from pg_class c
  join pg_namespace n on n.oid = c.relnamespace
 where n.nspname = 'public'
   and c.relkind in ('r', 'm')
 order by bytes desc, name asc
"""


def fetch(conn) -> list[tuple[str, int, float]]:
    """(표 이름, 바이트, 추정 행 수) 목록. 끝에 rollback으로 읽기 트랜잭션을 닫는다."""
    with conn.cursor() as cur:
        cur.execute(STORAGE_SQL)
        rows = [(str(r[0]), int(r[1] or 0), float(r[2]) if r[2] is not None else -1.0) for r in cur.fetchall()]
    conn.rollback()
    return rows


def _mb(b: int) -> str:
    return f"{b / _MB:.1f}MB"


def judge(rows, limit_bytes: int = LIMIT_BYTES) -> tuple[list[str], list[str]]:
    """조회 결과로 (출력 줄 목록, problems)를 만든다."""
    total = sum(b for _, b, _ in rows)
    pct = f"{total / limit_bytes * 100:.1f}%"
    cap = f"{limit_bytes // _MB}MB" if limit_bytes % _MB == 0 else _mb(limit_bytes)
    lines = [f"{NAME}: 합계 {_mb(total)} / 무료 {cap} 중 {pct}"]
    if not rows:
        lines.append("표 없음")
    for name, b, est in rows[:LIST_LIMIT]:
        rows_txt = "행 수 모름" if est < 0 else f"행 약 {int(round(est)):,}"
        lines.append(f"  {name} {_mb(b)} ({rows_txt})")
    problems: list[str] = []
    if total >= limit_bytes * WARN_RATIO:
        problems.append(f"무료 한도의 80% 이상({pct})")
    if total > limit_bytes:
        problems.append(f"무료 한도 넘음({pct})")
    return lines, problems


def run(conn, days: int = 7, now: datetime | None = None, out=print, limit_bytes: int = LIMIT_BYTES) -> dict:
    """public 표 크기를 읽어 합계·큰 표 목록과 합계 줄을 쓴다. days·now는 묶음과 같은 서명을 위해 받기만 한다.

    DB 예외는 밖으로 내보내지 않는다(종류 이름만). now가 naive면 SQL 실행 전에 ValueError. commit은 부르지 않는다.
    """
    if now is not None and now.tzinfo is None:
        raise ValueError("now는 시간대가 있어야 한다")
    ok, bad = 0, 0
    try:
        lines, problems = judge(fetch(conn), limit_bytes)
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
            out(f"{NAME}: 점검: {' · '.join(problems)}")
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
    ap = _Parser(prog="python -m quant.ingest.storage_check",
                 description="public 표 크기 합을 읽기만 해서 무료 512MB의 80% 이상이면 점검한다"
                             "(표 이름·크기·추정 행 수만 출력).")
    ap.add_argument("--days", type=_days_arg, default=7, help=f"묶음과 같은 인자(1~{MAX_DAYS}, 쓰지 않음). 기본 7")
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
