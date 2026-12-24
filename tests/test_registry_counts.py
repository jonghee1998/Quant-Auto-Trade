"""DbRegistry: 시도 수·최종 평가 여부는 표 전체 대신 개수·존재 쿼리로(합성 장부, 가짜 연결, DB 접속 없음)."""
import json
import math

import pytest

from quant.lab.registry import DbRegistry, Experiment, Registry


class FakeDb:
    """experiments 표 흉내. 실행한 SQL을 모두 기록한다."""

    def __init__(self, rows=(), fail=None):
        self.rows = [dict(r) for r in rows]
        self.sql, self.fail, self._out = [], fail, []

    def cursor(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def commit(self):
        pass

    def execute(self, sql, args=()):
        q = " ".join(sql.split())
        self.sql.append(q)
        if self.fail:
            raise self.fail
        R = self.rows
        if q.startswith("insert into experiments"):
            self.rows.append({"strategy": args[0], "metrics": json.loads(args[6]), "final": args[7]})
            self._out = []
        elif q.startswith("select count(distinct strategy)"):
            assert "not final" in q
            self._out = [(len({r["strategy"] for r in R if not r["final"]}),)]
        elif q.startswith("select count(*)") and "strategy = %s" in q:
            assert "not final" in q
            self._out = [(sum(1 for r in R if r["strategy"] == args[0] and not r["final"]),)]
        elif q.startswith("select count(*)"):
            assert "not final" in q
            self._out = [(sum(1 for r in R if not r["final"]),)]
        elif q.startswith("select exists"):
            assert "final" in q and "strategy = %s" in q
            self._out = [(any(r["strategy"] == args[0] and r["final"] for r in R),)]
        elif q.startswith("select metrics->'sharpe'"):
            assert "not final" in q
            self._out = [(r["metrics"]["sharpe"],) for r in R
                         if not r["final"] and isinstance(r["metrics"].get("sharpe"), (int, float)) and not isinstance(r["metrics"].get("sharpe"), bool)]
        elif q.startswith("select strategy, hypothesis"):
            self._out = [(r["strategy"], "", {}, "dev", "", "", r["metrics"], r["final"], 1, None) for r in R]
        else:
            raise AssertionError(q)

    def fetchone(self):
        return self._out[0]

    def fetchall(self):
        return self._out


SYN = [
    {"strategy": "FAKE_A", "metrics": {"sharpe": 0.5}, "final": False},
    {"strategy": "FAKE_A", "metrics": {"sharpe": 0}, "final": False},
    {"strategy": "FAKE_A", "metrics": {"sharpe": 9.9}, "final": True},
    {"strategy": "FAKE_B", "metrics": {"sharpe": None}, "final": False},
    {"strategy": "FAKE_B", "metrics": {}, "final": False},
    {"strategy": "FAKE_C", "metrics": {"sharpe": -1.2}, "final": True},
    {"strategy": "FAKE_D", "metrics": {"sharpe": "x"}, "final": False},
]


def _old_style(rows):
    """옛 정의(all()을 읽어 파이썬으로 센다) — 파일 Registry 쪽 코드를 그대로 쓴다."""
    class Old(Registry):
        def all(self):
            return [dict(r) for r in rows]
    return Old("unused.jsonl")


def _same(rows):
    new, old = DbRegistry(FakeDb(rows)), _old_style(rows)
    for s in ("FAKE_A", "FAKE_B", "FAKE_C", "FAKE_D", "FAKE_NONE"):
        assert new.trials(s) == old.trials(s), s
        assert new.has_final(s) == old.has_final(s), s
    assert new.total_trials() == old.total_trials()
    assert new.distinct_trials() == old.distinct_trials()
    assert new.trial_sharpes() == old.trial_sharpes()
    return new


def test_counts_match_old_all_based_definition():
    new = _same(SYN)
    assert (new.trials("FAKE_A"), new.has_final("FAKE_A"), new.has_final("FAKE_B")) == (2, True, False)
    assert (new.total_trials(), new.distinct_trials()) == (5, 3)       # FAKE_C는 final만 있어 시도 전략에서 빠진다
    assert new.trial_sharpes() == [0.5, 0.0]


def test_empty_ledger_matches_file_registry():
    new = _same([])
    assert (new.trials("FAKE_A"), new.has_final("FAKE_A"), new.total_trials(), new.distinct_trials(), new.trial_sharpes()) == (0, False, 0, 0, [])


def test_final_order_does_not_change_counts():
    a = [SYN[2], SYN[0], SYN[1]]
    b = [SYN[0], SYN[1], SYN[2]]
    for rows in (a, b):
        r = _same(rows)
        assert (r.trials("FAKE_A"), r.has_final("FAKE_A")) == (2, True)


def test_add_numbers_trials_and_blocks_second_final():
    reg = DbRegistry(FakeDb())
    base = dict(strategy="FAKE_A", hypothesis="합성", params={}, period="dev", data_version="v", code_version="c")
    nos = [reg.add(Experiment(metrics={"sharpe": float(i), "dsr": math.nan}, **base))["trial_no"] for i in range(3)]
    assert nos == [1, 2, 3]
    assert reg.add(Experiment(metrics={}, final=True, **dict(base, period="holdout")))["trial_no"] == 3   # final은 시도 수를 올리지 않는다
    with pytest.raises(PermissionError):
        reg.add(Experiment(metrics={}, final=True, **dict(base, period="holdout")))
    assert reg.trials("FAKE_A") == 3 and reg.trial_sharpes() == [0.0, 1.0, 2.0]


def test_add_does_not_read_whole_table_or_metrics():
    db = FakeDb(SYN)
    DbRegistry(db).add(Experiment("FAKE_A", "합성", {}, "dev", "v", "c", {"sharpe": 1.0}))
    reads = [q for q in db.sql if not q.startswith("insert")]
    assert reads and all(q.startswith("select count(*)") for q in reads)
    assert not any("metrics" in q and not q.startswith("insert") for q in db.sql)
    assert not any(q.startswith("select strategy, hypothesis") for q in db.sql)
    db = FakeDb(SYN)
    with pytest.raises(PermissionError):
        DbRegistry(db).add(Experiment("FAKE_A", "합성", {}, "holdout", "v", "c", {}, final=True))
    assert db.sql and all(q.startswith("select exists") for q in db.sql)


def test_db_error_is_not_swallowed():
    reg = DbRegistry(FakeDb(SYN, fail=RuntimeError("읽기 실패(가짜)")))
    for call in (lambda: reg.trials("FAKE_A"), lambda: reg.has_final("FAKE_A"), reg.total_trials, reg.distinct_trials, reg.trial_sharpes,
                 lambda: reg.add(Experiment("FAKE_A", "합성", {}, "dev", "v", "c", {}))):
        with pytest.raises(RuntimeError):
            call()
