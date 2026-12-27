"""한 번만 재는 실행의 잠금(판정 #170): **숫자를 계산하기 전에** 실험 장부에 잠금 줄을 먼저 쓴다.

5차(설계 #159)는 '장부에 결과가 있나'로만 잠가서, 숫자가 화면에 찍힌 뒤 기록에 실패한 실행을 막지 못했다(엄밀히는 네 번 실행됐다).
이제는 순서를 바꾼다: 잠금 줄을 쓰고 커밋한 다음에야 수익을 계산한다. 잠금이 있는데 다시 돌리려면 사람이 이유를 적어 넘겨야 하고, 그 이유가 장부에 남는다.
"""
from __future__ import annotations

LOCK = "_LOCK"
NOT_LOCK = "strategy not like '%!_LOCK' escape '!'"   # 잠금 줄은 시도가 아니다 — 시도 수를 셀 때는 이 조건으로 뺀다(`experiments2._db_trials`)


def taken(conn, key: str) -> list[str]:
    """key로 시작하는 줄(잠금이든 결과든)이 장부에 있나."""
    if conn is None:
        return []
    with conn.cursor() as cur:
        cur.execute("select distinct strategy from experiments where strategy like %s escape '!'", (key.replace("_", "!_") + "!_%",))
        return sorted(r[0] for r in cur.fetchall())


def acquire(conn, key: str, *, plan: int | None, period: str, sha: str, data_version: str = "", reason: str | None = None,
            extra: dict | None = None, once: bool = False) -> dict:
    """잠금을 건다. 이미 걸려 있으면 멈춘다 — reason(사람이 적은 이유)이 있을 때만 다시 돌고, 그 이유를 새 잠금 줄에 남긴다.
    DB가 없으면(conn None) 잠글 수 없으므로 멈춘다: 잠금 없이 한 번뿐인 측정을 돌리지 않는다.
    extra = 잠금 줄 params에 더 적을 값(plan·rerun_reason은 덮지 못함). once=True면 이유가 있어도 key로 시작하는 줄이 하나라도 있으면 멈춘다."""
    if conn is None:
        raise SystemExit(f"{key}: 실험 장부(DB)에 연결할 수 없어 잠글 수 없다 — 한 번만 재는 실행은 잠금 없이 돌리지 않는다")
    had = taken(conn, key)
    if had and once:
        raise SystemExit(f"{key}: 이미 줄이 있다({len(had)}줄) — 이유가 있어도 다시 재지 않는 실행이다")
    if had and not reason:
        raise SystemExit(f"{key}: 이미 잠겨 있다({len(had)}줄) — 한 번만 재는 실행이다. 측정 코드 오류로 다시 돌려야 하면 사람이 이유를 적어 넘긴다")
    from quant.lab.registry import DbRegistry, Experiment
    row = DbRegistry(conn).add(Experiment(key + LOCK, "한 번만 재는 실행의 잠금(숫자를 계산하기 전에 쓴다)", {**(extra or {}), "plan": plan, "rerun_reason": reason},
                                          period, data_version, sha, {"locked": True, "before": len(had)}, False))
    conn.commit()
    return row
