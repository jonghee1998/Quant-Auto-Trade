"""실험 장부 period: 코드가 쓰는 값이 DB 제약(experiments_period_check) 목록 안에 있는지. 파일 글자만 읽는다 — DB·인터넷 없음.

실제 실행(2026-12-22)에서 period 'disc'가 제약에 없어 첫 줄 기록이 막혔는데, 단위 테스트는 가짜 장부라 못 잡았다.
"""
import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / "quant/lab/track/run.py"
ONESHOT = ROOT / "quant/kr/oneshot.py"
MIXRUN = ROOT / "quant/lab/track/mixrun.py"
CHECK = re.compile(r"add constraint experiments_period_check\s+check \(period in \(([^)]*)\)\)")
FUNCS = (ast.FunctionDef, ast.AsyncFunctionDef)


def period_migrations() -> dict[str, set[str]]:
    """제약을 다시 만드는 마이그레이션 파일 이름 → 허용 목록(적용 순서대로)."""
    out = {}
    for f in sorted((ROOT / "db/migrations").glob("*.sql")):
        m = CHECK.findall(f.read_text(encoding="utf-8"))
        if m:
            out[f.name] = set(re.findall(r"'([^']*)'", m[-1]))
    return out


# ---------------------------------------------------------------- 코드에서 period 값 모으기
def _calls(tree, name):
    """name(…) 또는 x.name(…) 호출과 그 호출을 감싼 함수들(안쪽부터)."""
    def walk(node, funcs):
        if isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", None)) == name:
            yield node, funcs
        inner = [node, *funcs] if isinstance(node, FUNCS) else funcs
        for child in ast.iter_child_nodes(node):
            yield from walk(child, inner)
    return list(walk(tree, []))


def _arg(call, pos, name):
    for kw in call.keywords:
        if kw.arg == name:
            return kw.value
    if pos is not None and len(call.args) > pos and not any(isinstance(a, ast.Starred) for a in call.args[:pos + 1]):
        return call.args[pos]
    raise AssertionError(f"{call.lineno}줄: period 인자를 찾을 수 없다")


def _values(tree, expr, funcs, callers) -> set[str]:
    """expr이 될 수 있는 글자 값. 함수 인자면 그 함수를 부르는 곳(같은 파일 + callers)까지 따라간다. 모르면 예외."""
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
        return {expr.value}
    if isinstance(expr, ast.Name):
        for i, fn in enumerate(funcs):
            pos = [a.arg for a in fn.args.posonlyargs + fn.args.args]
            if expr.id not in pos + [a.arg for a in fn.args.kwonlyargs]:
                continue
            at = pos.index(expr.id) if expr.id in pos else None
            outer = funcs[i + 1] if i + 1 < len(funcs) else None      # 안쪽 함수는 자기를 감싼 함수 안에서만 불린다(같은 이름 run_one이 둘)
            sites = [(t, c, fs) for t in (tree, *(() if outer else callers)) for c, fs in _calls(t, fn.name) if outer is None or outer in fs]
            assert sites, f"{fn.name}을 부르는 곳이 없다"
            return set().union(*(_values(t, _arg(c, at, expr.id), fs, ()) for t, c, fs in sites))
    raise AssertionError(f"{expr.lineno}줄: period 값을 코드에서 알아낼 수 없다 — 글자로 적거나 이 테스트를 넓힌다")


def ledger_periods(src: str, callers: tuple[str, ...] = ()) -> set[str]:
    """src가 장부 줄(Experiment의 넷째 인자 period)에 쓰는 값 전부."""
    tree, others = ast.parse(src), [ast.parse(c) for c in callers]
    return set().union(*(_values(tree, _arg(c, 3, "period"), fs, others) for c, fs in _calls(tree, "Experiment")))


# ---------------------------------------------------------------- 대조
def test_track_periods_are_allowed_by_db_check():
    run = RUN.read_text(encoding="utf-8")
    results = ledger_periods(run)
    locks = ledger_periods(ONESHOT.read_text(encoding="utf-8"), callers=(run,))      # 잠금 줄: run.py가 acquire에 넘기는 값
    assert {"disc", "oos_us", "oos_kr"} <= results and "oos_us" in locks              # 못 모았는데 통과하는 일을 막는다
    allowed = list(period_migrations().values())[-1]
    assert results | locks <= allowed, f"DB 제약에 없는 period: {sorted((results | locks) - allowed)}"


def test_mixrun_ledger_and_lock_periods_are_allowed():
    """통합 바구니 판 실행기(mixrun.py)의 장부 줄·잠금 period도 DB 제약 안에 있다(run.py만 읽어 놓쳤던 것)."""
    mix = MIXRUN.read_text(encoding="utf-8")
    run = RUN.read_text(encoding="utf-8")
    results = ledger_periods(mix)
    locks = ledger_periods(ONESHOT.read_text(encoding="utf-8"), callers=(run, mix))      # 잠금 줄: mixrun.py가 acquire에 넘기는 값도 따라간다
    assert results == {"oos_mix"} and "oos_mix" in locks and "oos_us" in locks         # 못 모았는데 통과하는 일을 막는다
    allowed = list(period_migrations().values())[-1]
    assert results | locks <= allowed, f"DB 제약에 없는 period: {sorted((results | locks) - allowed)}"


def test_0014_adds_oos_mix_keeps_old_values():
    migs = period_migrations()
    assert migs["0014_experiments_oos_mix.sql"] == migs["0013_experiments_track_periods.sql"] | {"oos_mix"}
    assert list(migs)[-1] == "0014_experiments_oos_mix.sql"


def test_0013_check_list_keeps_old_values_and_adds_track_periods():
    migs = period_migrations()
    assert migs["0013_experiments_track_periods.sql"] == {"dev", "valid", "holdout", "oos", "disc", "oos_us", "oos_kr"}
    lists = list(migs.values())
    assert all(a <= b for a, b in zip(lists, lists[1:]))                              # 뒤 마이그레이션이 앞 값을 빼지 않는다


def test_period_migrations_are_guarded_for_daily_replay():
    """수집(ingest)은 매번 모든 마이그레이션을 처음부터 다시 적용한다. 옛 좁은 목록을 그대로 다시 걸면 새 값 줄 때문에 실패해 수집이 멈춘다.
    그래서 제약을 바꾸는 파일은 자기 값이 이미 허용돼 있으면 건너뛰어야 한다(실제 재적용은 tests/db/50_experiments_track_periods가 확인)."""
    seen = {"dev", "valid", "holdout"}
    for name, allowed in period_migrations().items():
        sql = re.sub(r"--.*", "", (ROOT / "db/migrations" / name).read_text(encoding="utf-8"))
        guard = re.search(r"if not exists \(\s*select 1 from pg_constraint\b.*?pg_get_constraintdef\(oid\) like '%''(\w+)''%'\s*\) then(.*?)end if;", sql, re.S)
        assert guard, f"{name}: 이미 적용됐으면 건너뛰는 조건이 없다"
        assert guard[1] in allowed - seen, f"{name}: 건너뛰기 조건은 이 파일이 새로 더한 값을 봐야 한다"
        assert sql.count("alter table experiments") == guard[2].count("alter table experiments") == 2
        seen |= allowed


# ---------------------------------------------------------------- 모으기 자체
def test_collector_finds_value_missing_from_check():
    src = "def go(reg):\n    def one(tag, period):\n        reg.add(Experiment('가짜', '', {}, period, '', '', {}))\n    one('A', 'dev')\n    one('B', period='nope')\n"
    assert ledger_periods(src) == {"dev", "nope"}
    assert not ledger_periods(src) <= list(period_migrations().values())[-1]


@pytest.mark.parametrize("src", [
    "Experiment('가짜', '', {}, pick(), '', '', {})",                  # 실행 중에만 정해지는 값
    "Experiment('가짜', '')",                                         # 인자 없음
    "def one(period):\n    Experiment('가짜', '', {}, period)\n",      # 부르는 곳을 모름
])
def test_collector_fails_closed_when_value_unknown(src):
    with pytest.raises(AssertionError):
        ledger_periods(src)
