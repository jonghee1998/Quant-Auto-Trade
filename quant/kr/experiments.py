"""한국 종목 순위 실험 목록. Fable 설계 Issue가 나오면 그 번호와 실험을 여기에 적는다(설계 없이는 lab-kr run이 돌지 않는다)."""
from __future__ import annotations

PLAN_ISSUE: int | None = None


def run_round(p, fund, corp, conn, *, period: str, ids: set[str], sha: str, log=print) -> dict:
    raise SystemExit("한국 종목 실험은 아직 설계 전이다 — lab-fable(design)로 계획부터")
