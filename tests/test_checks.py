"""quant.ingest.checks — 점검 한 번에 돌리기(인터넷·DB 없음, 가짜 연결·가짜 점검 모듈만)."""
import os
import subprocess
import sys
import types
from datetime import datetime, timezone
from pathlib import Path

import pytest

from quant.ingest import checks as ck

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2024, 1, 18, 3, 0, tzinfo=timezone.utc)
FAKE_URL = "postgres://가짜사용자:가짜비번@가짜호스트/db"
FAKE_SECRET = f"{FAKE_URL} 가짜요약문구"

OK = {"ok": 2, "problem": 0, "problems": {"KR": [], "US": []}}
PROBLEM = {"ok": 1, "problem": 1, "problems": {"KR": [], "US": ["멈춤(마지막 거래일 2024-01-10, 평일 5일)"]}}
FAILED = {"ok": 1, "problem": 1, "problems": {"KR": [], "US": ["점검 실패(OperationalError)"]}}
BROKEN = {"ok": 0, "problem": 2, "problems": {"KR": ["점검 실패(OperationalError)"], "US": ["점검 실패(연결 복구 실패)"]}}


class FakeConn:
    def __init__(self, log, fail_rollback_at=None):
        self.log = log
        self.rollbacks = 0
        self.fail_rollback_at = fail_rollback_at  # n번째 rollback(1부터)에서 실패

    def rollback(self):
        self.rollbacks += 1
        self.log.append("rollback")
        if self.fail_rollback_at is not None and self.rollbacks >= self.fail_rollback_at:
            raise RuntimeError(FAKE_SECRET)

    def commit(self):
        raise AssertionError("commit 호출")


def fake_mod(name, log, result=None, exc=None):
    def run(conn, days=7, now=None, out=print):
        log.append(("run", name, days, now))
        if exc is not None:
            raise exc
        out(f"{name}: 가짜 점검 줄")
        return result if result is not None else OK
    return types.SimpleNamespace(run=run)


def fake_checks(log, spec):
    """spec: [(이름, 반환값 또는 예외)]."""
    out = []
    for name, r in spec:
        if isinstance(r, BaseException):
            out.append((name, fake_mod(name, log, exc=r)))
        else:
            out.append((name, fake_mod(name, log, result=r)))
    return tuple(out)


def assert_clean(text):
    for bad in (FAKE_URL, "가짜사용자", "가짜비번", "가짜호스트", "가짜요약문구", "postgres://"):
        assert bad not in text


# ---- run_all -----------------------------------------------------------------------

def test_order_and_rollback_before_each_run():
    log = []
    spec = [(n, OK) for n in ck.NAMES]
    conn = FakeConn(log)
    lines = []
    res = ck.run_all(conn, days=5, now=NOW, out=lines.append, checks=fake_checks(log, spec))
    want = []
    for n in ck.NAMES:
        want += ["rollback", ("run", n, 5, NOW)]
    assert log == want
    assert res == {"ok": 9, "problem": 0, "failed": 0, "by": {n: "ok" for n in ck.NAMES}}
    heads = [x for x in lines if x.startswith("[")]
    assert heads == [f"[{n}]" for n in ck.NAMES]
    assert lines[-1] == "전체: 정상 9, 점검 0, 실패 0"


def test_exception_does_not_stop_next_and_only_type_printed():
    log = []
    spec = [("prices", OK), ("news", Exception(FAKE_SECRET)), ("fundamentals", OK)]
    lines = []
    res = ck.run_all(FakeConn(log), now=NOW, out=lines.append, checks=fake_checks(log, spec))
    assert [x[1] for x in log if isinstance(x, tuple)] == ["prices", "news", "fundamentals"]
    assert res["by"] == {"prices": "ok", "news": "failed", "fundamentals": "ok"}
    assert "[news] 점검 실패(Exception)" in lines
    assert lines[-1] == "전체: 정상 2, 점검 0, 실패 1 → news"
    assert_clean("\n".join(lines))


def test_classification_of_existing_return_shapes():
    log = []
    spec = [("prices", OK), ("news", PROBLEM), ("fundamentals", FAILED), ("filings", BROKEN), ("daily_brief", OK), ("runs", OK),
            ("detail", PROBLEM), ("coverage", FAILED), ("storage", PROBLEM)]
    lines = []
    res = ck.run_all(FakeConn(log), now=NOW, out=lines.append, checks=fake_checks(log, spec))
    assert res == {"ok": 3, "problem": 3, "failed": 3,
                   "by": {"prices": "ok", "news": "problem", "fundamentals": "failed", "filings": "failed",
                          "daily_brief": "ok", "runs": "ok", "detail": "problem", "coverage": "failed",
                          "storage": "problem"}}
    assert lines[-1] == "전체: 정상 3, 점검 3, 실패 3 → news, fundamentals, filings, detail, coverage, storage"


@pytest.mark.parametrize("res,want", [
    (OK, "ok"), (PROBLEM, "problem"), (FAILED, "failed"),
    ({"ok": 0, "problem": 1, "problems": {"KR": ["점검 실패(연결 복구 실패)"]}}, "failed"),
    ({"ok": 0, "problem": 1, "problems": {"daily_brief": ["행 없음"]}}, "problem"),
])
def test_classify(res, want):
    assert ck.classify(res) == want


def test_own_rollback_failure_skips_rest():
    log = []
    spec = [(n, OK) for n in ck.NAMES]
    conn = FakeConn(log, fail_rollback_at=3)  # fundamentals 앞 rollback 실패
    lines = []
    res = ck.run_all(conn, now=NOW, out=lines.append, checks=fake_checks(log, spec))
    assert [x[1] for x in log if isinstance(x, tuple)] == ["prices", "news"]
    assert conn.rollbacks == 3
    assert res == {"ok": 2, "problem": 0, "failed": 7,
                   "by": {"prices": "ok", "news": "ok", "fundamentals": "failed", "filings": "failed",
                          "daily_brief": "failed", "runs": "failed", "detail": "failed", "coverage": "failed",
                          "storage": "failed"}}
    assert "연결 복구 실패(RuntimeError)" in lines
    for n in ("fundamentals", "filings", "daily_brief", "runs", "detail", "coverage", "storage"):
        assert f"[{n}] 점검 실패(연결 복구 실패)" in lines
    assert lines[-1] == ("전체: 정상 2, 점검 0, 실패 7 → fundamentals, filings, daily_brief, runs, detail, coverage, "
                         "storage")
    assert_clean("\n".join(lines))


def test_names_subset_keeps_checks_order():
    log = []
    spec = [(n, OK) for n in ck.NAMES]
    lines = []
    res = ck.run_all(FakeConn(log), names=["daily_brief", "news"], now=NOW, out=lines.append,
                     checks=fake_checks(log, spec))
    assert [x[1] for x in log if isinstance(x, tuple)] == ["news", "daily_brief"]
    assert res["by"] == {"news": "ok", "daily_brief": "ok"}
    assert lines[-1] == "전체: 정상 2, 점검 0, 실패 0"


def test_runs_only_and_order():
    log = []
    spec = [(n, OK) for n in ck.NAMES]
    res = ck.run_all(FakeConn(log), names=["runs"], now=NOW, out=lambda *_: None, checks=fake_checks(log, spec))
    assert [x[1] for x in log if isinstance(x, tuple)] == ["runs"]
    assert res["by"] == {"runs": "ok"}
    assert ck._checks_arg("runs,prices") == ("prices", "runs")


def test_detail_only_and_order():
    log = []
    spec = [(n, OK) for n in ck.NAMES]
    lines = []
    res = ck.run_all(FakeConn(log), names=["detail"], now=NOW, out=lines.append, checks=fake_checks(log, spec))
    assert log == ["rollback", ("run", "detail", 7, NOW)]
    assert res == {"ok": 1, "problem": 0, "failed": 0, "by": {"detail": "ok"}}
    assert lines[0] == "[detail]" and lines[-1] == "전체: 정상 1, 점검 0, 실패 0"
    assert ck._checks_arg("detail") == ("detail",)
    assert ck._checks_arg("detail,runs,prices") == ("prices", "runs", "detail")


def test_detail_failed_phrase_is_failed():
    """detail_check.run이 SQL 예외를 안에서 잡아 넣는 '점검 실패(…)' 문구는 failed로 분류된다."""
    detail_failed = {"ok": 0, "problem": 1, "problems": {"detail": ["점검 실패(OperationalError)"]}}
    detail_problem = {"ok": 0, "problem": 1, "problems": {"detail": ["상세가 요약보다 오래됨 1개"]}}
    assert ck.classify(detail_failed) == "failed"
    assert ck.classify(detail_problem) == "problem"
    log = []
    spec = [(n, detail_failed if n == "detail" else OK) for n in ck.NAMES]
    lines = []
    res = ck.run_all(FakeConn(log), now=NOW, out=lines.append, checks=fake_checks(log, spec))
    assert res["by"]["detail"] == "failed"
    assert res["ok"] == 8 and res["problem"] == 0 and res["failed"] == 1
    assert lines[-1] == "전체: 정상 8, 점검 0, 실패 1 → detail"


def test_coverage_only_and_order():
    log = []
    spec = [(n, OK) for n in ck.NAMES]
    lines = []
    res = ck.run_all(FakeConn(log), names=["coverage"], now=NOW, out=lines.append, checks=fake_checks(log, spec))
    assert log == ["rollback", ("run", "coverage", 7, NOW)]
    assert res == {"ok": 1, "problem": 0, "failed": 0, "by": {"coverage": "ok"}}
    assert lines[0] == "[coverage]" and lines[-1] == "전체: 정상 1, 점검 0, 실패 0"
    assert ck._checks_arg("coverage") == ("coverage",)
    assert ck._checks_arg("coverage,prices") == ("prices", "coverage")
    assert ck._checks_arg("coverage,detail,runs") == ("runs", "detail", "coverage")


def test_coverage_failed_phrase_is_failed():
    """coverage_check.run이 SQL 예외를 안에서 잡아 넣는 '점검 실패(…)' 문구는 failed, 없음·뒤처짐은 problem."""
    cov_failed = {"ok": 1, "problem": 1, "problems": {"KR": [], "US": ["점검 실패(OperationalError)"]}}
    cov_broken = {"ok": 0, "problem": 2, "problems": {"KR": ["점검 실패(OperationalError)"],
                                                      "US": ["점검 실패(연결 복구 실패)"]}}
    cov_problem = {"ok": 1, "problem": 1, "problems": {"KR": ["없음 1개(TEST02)"], "US": []}}
    assert ck.classify(cov_failed) == "failed"
    assert ck.classify(cov_broken) == "failed"
    assert ck.classify(cov_problem) == "problem"
    log = []
    spec = [(n, cov_failed if n == "coverage" else OK) for n in ck.NAMES]
    lines = []
    res = ck.run_all(FakeConn(log), now=NOW, out=lines.append, checks=fake_checks(log, spec))
    assert res["by"]["coverage"] == "failed"
    assert res["ok"] == 8 and res["problem"] == 0 and res["failed"] == 1
    assert lines[-1] == "전체: 정상 8, 점검 0, 실패 1 → coverage"
    spec = [(n, cov_problem if n == "coverage" else OK) for n in ck.NAMES]
    res = ck.run_all(FakeConn([]), now=NOW, out=lambda *_: None, checks=fake_checks([], spec))
    assert res["by"]["coverage"] == "problem" and res["ok"] == 8 and res["problem"] == 1


def test_coverage_failure_from_real_run_is_failed():
    """실제 coverage_check.run이 SQL 예외를 잡아 넣은 결과도 failed로 분류된다(메시지는 출력에 없음)."""
    from quant.ingest import coverage_check

    class BadCursor:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def execute(self, *a, **k):
            raise RuntimeError(FAKE_SECRET)

    class BadConn(FakeConn):
        def cursor(self):
            return BadCursor()

    lines = []
    res = ck.run_all(BadConn([]), names=["coverage"], now=NOW, out=lines.append,
                     checks=(("coverage", coverage_check),))
    assert res == {"ok": 0, "problem": 0, "failed": 1, "by": {"coverage": "failed"}}
    assert lines[-1] == "전체: 정상 0, 점검 0, 실패 1 → coverage"
    assert_clean("\n".join(lines))


def test_names_include_storage_last():
    assert ck.NAMES == ("prices", "news", "fundamentals", "filings", "daily_brief", "runs", "detail", "coverage",
                        "storage")


def test_storage_only_and_order():
    log = []
    spec = [(n, OK) for n in ck.NAMES]
    lines = []
    res = ck.run_all(FakeConn(log), names=["storage"], now=NOW, out=lines.append, checks=fake_checks(log, spec))
    assert log == ["rollback", ("run", "storage", 7, NOW)]
    assert res == {"ok": 1, "problem": 0, "failed": 0, "by": {"storage": "ok"}}
    assert ck._checks_arg("storage,prices") == ("prices", "storage")


def test_storage_failure_from_real_run_is_failed():
    """실제 storage_check.run이 SQL 예외를 잡아 넣은 결과도 failed로 분류된다(메시지는 출력에 없음)."""
    from quant.ingest import storage_check

    class BadCursor:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def execute(self, *a, **k):
            raise RuntimeError(FAKE_SECRET)

    class BadConn(FakeConn):
        def cursor(self):
            return BadCursor()

    lines = []
    res = ck.run_all(BadConn([]), names=["storage"], now=NOW, out=lines.append,
                     checks=(("storage", storage_check),))
    assert res == {"ok": 0, "problem": 0, "failed": 1, "by": {"storage": "failed"}}
    assert_clean("\n".join(lines))


def test_naive_now_raises():
    log = []
    with pytest.raises(ValueError):
        ck.run_all(FakeConn(log), now=datetime(2024, 1, 18, 3, 0), out=lambda *_: None,
                   checks=fake_checks(log, [("prices", OK)]))
    assert log == []


def test_real_checks_order_and_run():
    assert [n for n, _ in ck.CHECKS] == ["prices", "news", "fundamentals", "filings", "daily_brief", "runs", "detail",
                                         "coverage", "storage"]
    from quant.ingest import coverage_check, detail_check, storage_check
    assert dict(ck.CHECKS)["storage"] is storage_check
    assert dict(ck.CHECKS)["detail"] is detail_check
    assert dict(ck.CHECKS)["coverage"] is coverage_check
    for _, mod in ck.CHECKS:
        assert callable(getattr(mod, "run", None))


# ---- main --------------------------------------------------------------------------

def test_main_unknown_check_name(capsys):
    with pytest.raises(SystemExit) as ei:
        ck.main(["--checks", "없는이름"])
    assert ei.value.code == 2
    o = capsys.readouterr()
    assert o.out == "" and o.err.strip() == ck.ARG_ERROR
    assert "없는이름" not in o.out + o.err


@pytest.mark.parametrize("argv", [["--days", "0"], ["--days", "90"], ["--days", "x"], ["--checks", ""]])
def test_main_arg_errors(capsys, argv):
    with pytest.raises(SystemExit) as ei:
        ck.main(argv)
    assert ei.value.code == 2
    assert capsys.readouterr().err.strip() == ck.ARG_ERROR


def test_checks_arg_dedup_and_order():
    assert ck._checks_arg("daily_brief,prices,daily_brief") == ("prices", "daily_brief")


def test_main_without_database_url(monkeypatch, capsys):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert ck.main([]) == 0
    assert capsys.readouterr().out.strip() == "DATABASE_URL 없음 → 점검 건너뜀"


def _subprocess(args):
    env = {k: v for k, v in os.environ.items() if k != "DATABASE_URL"}
    return subprocess.run([sys.executable, "-m", "quant.ingest.checks", *args], cwd=ROOT, env=env,
                          capture_output=True, text=True, timeout=60)


def test_subprocess_without_database_url():
    p = _subprocess([])
    assert p.returncode == 0
    assert p.stdout.strip() == "DATABASE_URL 없음 → 점검 건너뜀"
    assert p.stderr == ""


def test_subprocess_unknown_check_name():
    p = _subprocess(["--checks", "없는이름"])
    assert p.returncode == 2
    assert p.stdout == ""
    assert p.stderr.strip() == ck.ARG_ERROR
    assert "없는이름" not in p.stdout + p.stderr


def test_subprocess_detail_only_without_database_url():
    p = _subprocess(["--checks", "detail"])
    assert p.returncode == 0
    assert p.stdout.strip() == "DATABASE_URL 없음 → 점검 건너뜀"
    assert p.stderr == ""


def test_subprocess_checks_nope_exit_2():
    p = _subprocess(["--checks", "nope"])
    assert p.returncode == 2
    assert p.stdout == ""
    assert p.stderr.strip() == ck.ARG_ERROR
    assert "nope" not in p.stdout + p.stderr


class FakePsycopg(types.ModuleType):
    def __init__(self, connect_exc=None, close_exc=None):
        super().__init__("psycopg")
        self.connects = 0
        self.closes = 0
        self.connect_exc = connect_exc
        self.close_exc = close_exc

    def connect(self, url):
        self.connects += 1
        if self.connect_exc is not None:
            raise self.connect_exc
        owner = self

        class Conn:
            def rollback(self):
                pass

            def commit(self):
                raise AssertionError("commit 호출")

            def close(self):
                owner.closes += 1
                if owner.close_exc is not None:
                    raise owner.close_exc
        return Conn()


def setup_main(monkeypatch, spec=None, **kw):
    monkeypatch.setenv("DATABASE_URL", "postgresql://가짜/가짜_db")
    fake = FakePsycopg(**kw)
    monkeypatch.setitem(sys.modules, "psycopg", fake)
    log = []
    monkeypatch.setattr(ck, "CHECKS", fake_checks(log, spec or [(n, OK) for n in ck.NAMES]))
    return fake, log


def test_main_connect_failure(monkeypatch, capsys):
    fake, _ = setup_main(monkeypatch, connect_exc=RuntimeError(FAKE_URL))
    assert ck.main([]) == 1
    out = capsys.readouterr().out
    assert out.strip() == "DB 연결 실패(RuntimeError)"
    assert_clean(out)
    assert fake.connects == 1 and fake.closes == 0


def test_main_all_ok(monkeypatch, capsys):
    fake, log = setup_main(monkeypatch)
    assert ck.main([]) == 0
    assert fake.connects == 1 and fake.closes == 1
    assert len([x for x in log if isinstance(x, tuple)]) == 9
    assert capsys.readouterr().out.strip().splitlines()[-1] == "전체: 정상 9, 점검 0, 실패 0"


def test_main_checks_subset(monkeypatch):
    fake, log = setup_main(monkeypatch)
    assert ck.main(["--checks", "news,prices", "--days", "3"]) == 0
    assert [(x[1], x[2]) for x in log if isinstance(x, tuple)] == [("prices", 3), ("news", 3)]


@pytest.mark.parametrize("result", [PROBLEM, FAILED, Exception(FAKE_SECRET)])
def test_main_problem_or_failed_exit_1(monkeypatch, capsys, result):
    spec = [(n, OK) for n in ck.NAMES]
    spec[2] = ("fundamentals", result)
    fake, _ = setup_main(monkeypatch, spec)
    assert ck.main([]) == 1
    assert fake.connects == 1 and fake.closes == 1
    assert_clean(capsys.readouterr().out)


@pytest.mark.parametrize("bad,code", [(False, 0), (True, 1)])
def test_main_close_failure_does_not_change_exit(monkeypatch, capsys, bad, code):
    spec = [(n, OK) for n in ck.NAMES]
    if bad:
        spec[0] = ("prices", PROBLEM)
    fake, _ = setup_main(monkeypatch, spec, close_exc=Exception(FAKE_URL))
    assert ck.main([]) == code
    assert fake.closes == 1
    out = capsys.readouterr().out
    assert "연결 닫기 실패(Exception)" in out
    assert_clean(out)


def test_main_run_all_raises(monkeypatch, capsys):
    fake, _ = setup_main(monkeypatch)

    def boom(*a, **k):
        raise RuntimeError(FAKE_SECRET)
    monkeypatch.setattr(ck, "run_all", boom)
    assert ck.main([]) == 1
    assert fake.connects == 1 and fake.closes == 1
    out = capsys.readouterr().out
    assert out.strip() == "점검 실패(RuntimeError)"
    assert_clean(out)


# ---- 문서 ------------------------------------------------------------------------

def test_docs_mention_checks_command():
    ds = (ROOT / "docs" / "DATA_SOURCES.md").read_text(encoding="utf-8")
    assert "python -m quant.ingest.checks" in ds
    assert ds.index("python -m quant.ingest.daily_brief_check") < ds.index("python -m quant.ingest.checks")
    handoff = (ROOT / "docs" / "PM_HANDOFF.md").read_text(encoding="utf-8")
    assert "quant.ingest.checks" in handoff
    p = next(l for l in ds.splitlines() if l.startswith("**점검 한 번에**"))
    assert "아홉 점검" in p and "여덟 점검" not in p and "일곱 점검" not in p and "여섯 점검" not in p
    assert "prices → news → fundamentals → filings → daily_brief → runs → detail → coverage → storage" in p
    assert "prices,news,fundamentals,filings,daily_brief,runs,detail,coverage,storage" in p
    assert "storage는 public 표 크기 합이 무료 512MB의 80% 이상이면 점검(표 이름·크기·추정 행 수만 출력)" in p
    assert "python -m quant.ingest.storage_check" in ds
    assert ds.index("python -m quant.ingest.storage_check") < ds.index("**점검 한 번에**")
    assert "coverage의 개별 줄에는 저장소 상수의 공개 수집 대상 코드가 나올 수 있다" in p
    assert "coverage는 위 종목별 시세 점검과 같은 규칙" in p
    assert "일곱 번째 점검 detail" in handoff
    assert "여덟 번째 점검 coverage" in handoff
    assert handoff.count("아홉 번째 점검 storage") == 1
