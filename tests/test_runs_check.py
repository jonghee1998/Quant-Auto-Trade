"""quant/ingest/runs_check.py 규칙·SQL 상수·순수 함수·명령 테스트(인터넷·DB 없음, 합성 값만)."""
import json
import os
import re
import socket
import subprocess
import sys
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from quant.ingest import runs_check as rc

ROOT = Path(__file__).resolve().parents[1]
UTC = timezone.utc
NOW = datetime(2030, 1, 20, 3, 0, tzinfo=UTC)  # KST 2030-01-20 12:00
TODAY = "2030-01-20"
FAKE_DB = "postgresql://fake_user:fake_pw_TEST01@fake-host.invalid/fake_db"
FAKE_ERR = "가짜오류문구_TEST01"
KNOWN = frozenset({"fake_src_a", "fake_src_b", "fake_src_c", "fake_src_old"})
FORBIDDEN = (FAKE_DB, "fake_pw_TEST01", FAKE_ERR, "fake-host", "fake_src_hidden", "Fake-Src!")


def assert_clean(text: str):
    for bad in FORBIDDEN:
        assert bad not in text, bad


def days_back(n: int, today: str = TODAY) -> str:
    return rc.add_days(today, -n)


# ---- 순수 함수 ------------------------------------------------------------------

def test_window_and_kst_today():
    assert rc.streak_window(TODAY) == {"since": "2029-12-22", "today": TODAY}
    assert rc.kst_today(NOW) == TODAY
    assert rc.kst_today(datetime(2030, 1, 19, 14, 59, 59, tzinfo=UTC)) == "2030-01-19"
    assert rc.kst_today(datetime(2030, 1, 19, 15, 0, 0, tzinfo=UTC)) == "2030-01-20"
    assert rc.add_days("2030-03-01", -1) == "2030-02-28"
    assert rc.add_days("2028-03-01", -1) == "2028-02-29"


def test_day_ok():
    assert rc.day_ok([]) is None
    assert rc.day_ok(["running"]) is None
    assert rc.day_ok(["success", "partial"]) is True
    assert rc.day_ok(["success", "failed"]) is False
    assert rc.day_ok(["success", "weird"]) is False


def test_collect_streak_today_success():
    days = [(days_back(i), True) for i in range(3)]
    assert rc.collect_streak(days, TODAY, rc.streak_window(TODAY)["since"]) == (3, False)


def test_collect_streak_today_empty_starts_yesterday():
    since = rc.streak_window(TODAY)["since"]
    days = [(days_back(i), True) for i in range(1, 4)]
    assert rc.collect_streak(days, TODAY, since) == (3, False)
    assert rc.collect_streak(days + [(TODAY, None)], TODAY, since) == (3, False)


def test_collect_streak_today_failed_is_zero():
    since = rc.streak_window(TODAY)["since"]
    days = [(days_back(i), True) for i in range(1, 20)] + [(TODAY, False)]
    assert rc.collect_streak(days, TODAY, since) == (0, False)


def test_collect_streak_same_day_twice_false_wins():
    since = rc.streak_window(TODAY)["since"]
    assert rc.collect_streak([(TODAY, True), (TODAY, False)], TODAY, since) == (0, False)
    assert rc.collect_streak([(TODAY, False), (TODAY, True)], TODAY, since) == (0, False)
    assert rc.collect_streak([(TODAY, True), (TODAY, None)], TODAY, since) == (1, False)
    assert rc.collect_streak([(TODAY, None), (TODAY, True)], TODAY, since) == (1, False)


def test_collect_streak_capped_and_ignores_future():
    since = rc.streak_window(TODAY)["since"]
    days = [(days_back(i), True) for i in range(40)] + [(rc.add_days(TODAY, 1), False)]
    assert rc.collect_streak(days, TODAY, since) == (30, True)
    assert rc.collect_streak([], TODAY, since) == (0, False)


def test_streak_label():
    assert rc.streak_label(None, False) == "연속 확인 못 함"
    assert rc.streak_label(0, False) == "연속 0일"
    assert rc.streak_label(13, False) == "연속 13일"
    assert rc.streak_label(14, False) == "연속 14일(2주 달성)"
    assert rc.streak_label(30, True) == "연속 30일 이상(2주 달성)"


def test_judge_phase1():
    good = [(days_back(i), True) for i in range(14)]
    assert rc.judge_phase1([], {}, TODAY) == {"done": False, "required": 0, "behind": []}
    p = rc.judge_phase1(["fake_src_b", "fake_src_a", "fake_src_a"], {"fake_src_a": good}, TODAY)
    assert p == {"done": False, "required": 2, "behind": ["fake_src_b"]}
    p = rc.judge_phase1(["fake_src_a"], {"fake_src_a": good}, TODAY)
    assert p == {"done": True, "required": 1, "behind": []}


# ---- SQL 상수 ---------------------------------------------------------------------

def _ts_const(name: str) -> str:
    src = (ROOT / "lib" / "streak.ts").read_text(encoding="utf-8")
    start = src.index(f"export const {name} =")
    body = src[start:src.index(";", start)]
    parts = re.findall(r'"((?:[^"\\]|\\.)*)"|\'((?:[^\'\\]|\\.)*)\'', body)
    return "".join(a or b for a, b in parts)


def test_sql_same_as_lib_streak():
    ts = _ts_const("STREAK_DAYS_SQL")
    assert "$1" in ts and "$2" in ts
    assert rc.STREAK_DAYS_SQL == ts.replace("$1", "%(since)s").replace("$2", "%(today)s")
    assert rc.REQUIRED_SOURCES_SQL == _ts_const("REQUIRED_SOURCES_SQL")


def test_constants_same_as_lib_streak():
    src = (ROOT / "lib" / "streak.ts").read_text(encoding="utf-8")
    assert f"STREAK_GOAL = {rc.STREAK_GOAL};" in src
    assert f"STREAK_WINDOW = {rc.STREAK_WINDOW};" in src
    assert (rc.STALE_HOURS, rc.FUTURE_MINUTES, rc.MAX_DAYS, rc.NAME) == (6, 10, 89, "runs")


def test_sql_no_value_columns():
    for sql in (rc.STREAK_DAYS_SQL, rc.REQUIRED_SOURCES_SQL, rc.ACTIVE_SOURCES_SQL, rc.HEALTH_SQL):
        low = sql.lower()
        assert "error" not in low
        for word in ("insert ", "update ", "delete ", "commit"):
            assert word not in low
    # HEALTH_SQL은 count만
    outer = rc.HEALTH_SQL.lower().split(" from ingest_runs")[0]
    assert outer.count("count(*)") == len(rc.HEALTH_COLUMNS)
    assert "dataset" not in rc.HEALTH_SQL and "dataset" not in rc.ACTIVE_SOURCES_SQL


def test_known_sources_match_ingest_code():
    from quant.ingest import ecos, filings
    text = (ROOT / "quant" / "ingest" / "run.py").read_text(encoding="utf-8")
    names = set(re.findall(r'jobs\.append\(\("([^"]+)"', text))
    assert names
    assert rc.KNOWN_SOURCES == frozenset(names | {ecos.SOURCE, filings.SOURCE_KR, filings.SOURCE_US})
    assert isinstance(rc.KNOWN_SOURCES, frozenset)


def test_time_params_utc():
    tp = rc.time_params(NOW, 7)
    assert tp["now"] == NOW and tp["since_ts"] == NOW - timedelta(days=7)
    assert tp["stale_ts"] == NOW - timedelta(hours=6) and tp["future_ts"] == NOW + timedelta(minutes=10)


# ---- run (가짜 연결) ---------------------------------------------------------------

class Boom(Exception):
    pass


class RollbackBoom(Exception):
    pass


def health(**kw):
    h = {k: 0 for k in rc.HEALTH_COLUMNS}
    h.update(recent_done=20, recent_failed=0)
    h.update(kw)
    return h


def good_days(source, n, today=TODAY, start=0):
    return [(source, days_back(i, today), ["success"]) for i in range(start, start + n)]


class FakeCursor:
    def __init__(self, conn):
        self.conn = conn
        self._rows = None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        c = self.conn
        c.calls.append(("execute", sql, params))
        if sql in (rc.SNAPSHOT_SQL, rc.DATESTYLE_SQL):
            assert params is None
            return
        if c.query_error:
            raise Boom(f"query failed {FAKE_DB} {FAKE_ERR}")
        if sql == rc.REQUIRED_SOURCES_SQL:
            self._rows = [(s,) for s in c.required]
        elif sql == rc.STREAK_DAYS_SQL:
            self._rows = list(c.streak)
        elif sql == rc.ACTIVE_SOURCES_SQL:
            self._rows = [(s,) for s in c.active]
        elif sql == rc.HEALTH_SQL:
            self._rows = [tuple(c.health[k] for k in rc.HEALTH_COLUMNS)]
        else:
            raise AssertionError("모르는 SQL")

    def fetchall(self):
        return self._rows

    def fetchone(self):
        return self._rows[0] if self._rows else None


class FakeConn:
    def __init__(self, required=(), streak=(), active=(), health_row=None, query_error=False, rollback_error=False,
                 fail_recovery=False, close_error=False):
        self.required = list(required)
        self.streak = list(streak)
        self.active = list(active)
        self.health = health_row or health()
        self.query_error = query_error
        self.rollback_error = rollback_error
        self.fail_recovery = fail_recovery
        self.close_error = close_error
        self.calls: list = []
        self.commits = 0
        self.closed = 0

    def cursor(self):
        return FakeCursor(self)

    def commit(self):
        self.commits += 1
        raise AssertionError("commit 호출")

    def rollback(self):
        self.calls.append(("rollback", None, None))
        if self.rollback_error:
            raise RollbackBoom(f"rollback failed {FAKE_DB}")
        if self.fail_recovery and len(self.calls) > 1:
            raise RollbackBoom(f"rollback failed {FAKE_DB}")

    def close(self):
        self.closed += 1
        if self.close_error:
            raise OSError(f"close failed {FAKE_DB}")

    def sequence(self):
        return ["rollback" if k == "rollback" else sql for k, sql, _ in self.calls]

    def params(self, sql):
        return [p for k, s, p in self.calls if s == sql][0]


SEQ = ["rollback", rc.SNAPSHOT_SQL, rc.DATESTYLE_SQL, rc.REQUIRED_SOURCES_SQL, rc.STREAK_DAYS_SQL,
       rc.ACTIVE_SOURCES_SQL, rc.HEALTH_SQL, "rollback"]


def run(conn, **kw):
    lines: list[str] = []
    kw.setdefault("now", NOW)
    kw.setdefault("known_sources", KNOWN)
    res = rc.run(conn, out=lines.append, **kw)
    return res, lines


def test_run_sequence_and_params():
    conn = FakeConn(required=["fake_src_a"], streak=good_days("fake_src_a", 15), active=["fake_src_a"])
    res, lines = run(conn)
    assert conn.sequence() == SEQ
    assert conn.commits == 0
    assert conn.params(rc.STREAK_DAYS_SQL) == {"since": "2029-12-22", "today": TODAY}
    assert conn.params(rc.ACTIVE_SOURCES_SQL) == {"since_ts": NOW - timedelta(days=7), "now": NOW}
    assert conn.params(rc.HEALTH_SQL) == {"now": NOW, "since_ts": NOW - timedelta(days=7),
                                         "stale_ts": NOW - timedelta(hours=6),
                                         "future_ts": NOW + timedelta(minutes=10)}
    assert res == {"ok": 1, "problem": 0, "problems": {"runs": []}}
    assert lines == ["fake_src_a: 연속 15일(2주 달성)",
                     "1단계 2주 연속: 달성(필수 1개)",
                     "runs: 기록 이상 없음·최근 7일 완료 20건(실패 0건)·멈춘 running 전체 0건 → 정상",
                     "합계: 정상 1, 점검 0"]


@pytest.mark.parametrize("now,today", [
    (datetime(2030, 1, 19, 14, 59, 59, tzinfo=UTC), "2030-01-19"),
    (datetime(2030, 1, 19, 15, 0, 0, tzinfo=UTC), "2030-01-20"),
])
def test_run_kst_boundary(now, today):
    conn = FakeConn()
    run(conn, now=now)
    assert conn.params(rc.STREAK_DAYS_SQL) == {"since": rc.add_days(today, -29), "today": today}


def test_run_days_param():
    conn = FakeConn()
    res, lines = run(conn, days=3)
    assert conn.params(rc.HEALTH_SQL)["since_ts"] == NOW - timedelta(days=3)
    assert "최근 3일 완료" in lines[-2]


def test_run_no_records():
    conn = FakeConn(health_row=health(recent_done=0))
    res, lines = run(conn)
    assert lines[0] == "1단계 2주 연속: 미달(완료 기록 없음)"
    assert res["problems"]["runs"] == []  # 1단계 미달은 참고


def test_run_phase1_behind_only_is_ok():
    streak = good_days("fake_src_a", 15) + good_days("fake_src_b", 3)
    conn = FakeConn(required=["fake_src_b", "fake_src_a"], streak=streak, active=["fake_src_a", "fake_src_b"])
    res, lines = run(conn)
    assert lines[:3] == ["fake_src_a: 연속 15일(2주 달성)", "fake_src_b: 연속 3일",
                         "1단계 2주 연속: 미달(필수 2개 중 1개 부족)"]
    assert res["problem"] == 0 and res["problems"]["runs"] == []


def test_run_broken_active_vs_old_reference():
    streak = good_days("fake_src_a", 15) + [("fake_src_b", TODAY, ["failed"])]
    conn = FakeConn(required=["fake_src_a", "fake_src_b", "fake_src_old"], streak=streak,
                    active=["fake_src_a", "fake_src_b"])
    res, lines = run(conn)
    assert "fake_src_b: 연속 0일" in lines and "fake_src_old: 연속 0일" in lines
    assert "1단계 2주 연속: 미달(필수 3개 중 2개 부족)" in lines
    assert "오래 멈춘 필수 소스 1개(참고)" in lines
    assert res["problems"]["runs"] == ["연속 끊김(소스 1개)"]
    assert lines[-2].endswith("→ 점검: 연속 끊김(소스 1개)")


def test_run_old_only_is_ok():
    conn = FakeConn(required=["fake_src_old"], streak=[], active=[])
    res, lines = run(conn)
    assert "오래 멈춘 필수 소스 1개(참고)" in lines
    assert res["problem"] == 0


@pytest.mark.parametrize("key", rc.ANOMALY_ITEMS)
def test_run_each_anomaly(key):
    conn = FakeConn(health_row=health(**{key: 2}))
    res, lines = run(conn)
    assert res["problems"]["runs"] == [f"{key} 2"]
    assert f"기록 이상 {key} 2" in lines[-2]


def test_run_stale_recent_vs_all():
    res, lines = run(FakeConn(health_row=health(stale_all=3)))
    assert res["problem"] == 0 and "멈춘 running 전체 3건" in lines[-2]
    res, lines = run(FakeConn(health_row=health(stale_all=3, stale_recent=1)))
    assert res["problems"]["runs"] == ["멈춘 running(최근 7일 1건)"]


def test_run_recent_failed_is_reference():
    res, lines = run(FakeConn(health_row=health(recent_failed=4)))
    assert res["problem"] == 0 and "(실패 4건)" in lines[-2]


def test_run_hidden_sources():
    streak = good_days("fake_src_a", 15) + good_days("fake_src_hidden", 2) + good_days("Fake-Src!", 1)
    conn = FakeConn(required=["fake_src_hidden", "fake_src_a", "Fake-Src!"], streak=streak,
                    active=["fake_src_a", "fake_src_hidden", "Fake-Src!"])
    res, lines = run(conn)
    text = "\n".join(lines)
    assert_clean(text)
    # 원래 이름 정렬: 'Fake-Src!' < 'fake_src_a' < 'fake_src_hidden'
    assert lines[:4] == ["(등록 밖 소스): 연속 1일", "fake_src_a: 연속 15일(2주 달성)", "(등록 밖 소스): 연속 2일",
                         "1단계 2주 연속: 미달(필수 3개 중 2개 부족)"]


def test_run_default_known_sources_hides_fake():
    conn = FakeConn(required=["fake_src_a"], streak=good_days("fake_src_a", 1), active=["fake_src_a"])
    lines: list[str] = []
    rc.run(conn, now=NOW, out=lines.append)
    assert lines[0] == "(등록 밖 소스): 연속 1일"


def test_run_non_iso_day_row():
    streak = good_days("fake_src_a", 15) + [("fake_src_b", "01/20/2030", ["success"])] + good_days("fake_src_b", 3, start=1)
    conn = FakeConn(required=["fake_src_a", "fake_src_b"], streak=streak, active=["fake_src_a", "fake_src_b"])
    res, lines = run(conn)
    assert res["problems"]["runs"] == ["날짜 형식 밖(1건)"]
    assert "fake_src_b: 연속 확인 못 함" in lines
    assert "01/20/2030" not in "\n".join(lines)


def test_bad_date_today_failed_row_holds_phase1():
    # 어제까지 14일 연속 성공, 오늘 실패 행의 day가 ISO 밖 — 버리고 세면 '달성'이 잘못 나온다
    streak = good_days("fake_src_a", 14, start=1) + [("fake_src_a", "20/01/2030", ["failed"])]
    streak += good_days("fake_src_b", 15)
    conn = FakeConn(required=["fake_src_a", "fake_src_b"], streak=streak, active=["fake_src_a", "fake_src_b"])
    res, lines = run(conn)
    text = "\n".join(lines)
    assert "달성" not in text and "(2주 달성)" not in text
    assert "fake_src_a: 연속 확인 못 함" in lines
    assert "fake_src_b: 연속 15일" in lines
    assert "1단계 2주 연속: 판정 보류(날짜 형식 밖)" in lines
    assert "날짜 형식 밖(1건)" in res["problems"]["runs"]
    assert not [p for p in res["problems"]["runs"] if p.startswith("연속 끊김")]
    assert "20/01/2030" not in text


def test_run_naive_now_raises_before_sql():
    conn = FakeConn()
    with pytest.raises(ValueError):
        rc.run(conn, now=datetime(2030, 1, 20, 3, 0), out=lambda s: None)
    assert conn.calls == []


def test_run_query_error_rolls_back():
    conn = FakeConn(query_error=True)
    res, lines = run(conn)
    assert res["problems"]["runs"] == ["점검 실패(Boom)"]
    assert lines == ["runs: 점검 실패(Boom)", "합계: 정상 0, 점검 1"]
    assert conn.sequence()[-1] == "rollback"
    assert_clean("\n".join(lines))


def test_run_query_and_rollback_fail():
    conn = FakeConn(query_error=True, fail_recovery=True)
    res, lines = run(conn)
    assert "연결 복구 실패(RollbackBoom)" in lines
    assert_clean("\n".join(lines))


def test_run_start_rollback_fail():
    conn = FakeConn(rollback_error=True)
    res, lines = run(conn)
    assert res["problems"]["runs"] == ["점검 실패(RollbackBoom)"]
    assert rc.SNAPSHOT_SQL not in conn.sequence()
    assert_clean("\n".join(lines))


# ---- DST: 지역 시간대 now와 같은 순간의 UTC now는 같은 파라미터 --------------------------

NY = ZoneInfo("America/New_York")


@pytest.mark.parametrize("local", [
    datetime(2030, 3, 10, 1, 30, tzinfo=NY),   # 봄 전환 전(EST)
    datetime(2030, 3, 10, 3, 30, tzinfo=NY),   # 봄 전환 뒤(EDT)
    datetime(2030, 3, 10, 7, 0, tzinfo=NY),    # 6시간 전이 전환 전
    datetime(2030, 11, 3, 1, 30, tzinfo=NY),   # 가을 전환 첫 1:30(EDT)
    datetime(2030, 11, 3, 1, 30, fold=1, tzinfo=NY),  # 둘째 1:30(EST)
    datetime(2030, 11, 3, 6, 0, tzinfo=NY),    # 6시간 전이 전환 전
])
def test_dst_params_same_as_utc(local):
    utc = local.astimezone(UTC)
    a, b = FakeConn(), FakeConn()
    run(a, now=local)
    run(b, now=utc)
    for sql in (rc.STREAK_DAYS_SQL, rc.ACTIVE_SOURCES_SQL, rc.HEALTH_SQL):
        assert a.params(sql) == b.params(sql)
    hp = a.params(rc.HEALTH_SQL)
    for k in ("now", "since_ts", "stale_ts", "future_ts"):
        assert hp[k].tzinfo is UTC, k
    assert hp["now"] == utc
    # 실제 경과 6시간(UTC 기준 뺄셈) — 지역 시각에서 빼면 전환 구간에서 어긋난다
    assert hp["now"].timestamp() - hp["stale_ts"].timestamp() == 6 * 3600
    assert hp["now"].timestamp() - hp["future_ts"].timestamp() == -600
    assert hp["now"].timestamp() - hp["since_ts"].timestamp() == 7 * 86400
    assert a.params(rc.STREAK_DAYS_SQL)["today"] == rc.kst_today(utc)


def test_dst_naive_subtraction_would_differ():
    # 이 테스트가 의미 있는 경우인지 확인: 지역 벽시계에서 6시간을 빼면 실제 경과는 6시간이 아니다
    local = datetime(2030, 3, 10, 7, 0, tzinfo=NY)
    wall = local - timedelta(hours=6)
    assert local.timestamp() - wall.timestamp() != 6 * 3600


# ---- main --------------------------------------------------------------------------

def use_fake_psycopg(monkeypatch, conn):
    monkeypatch.setitem(sys.modules, "psycopg", types.SimpleNamespace(connect=lambda url: conn))
    monkeypatch.setenv("DATABASE_URL", FAKE_DB)


def test_main_ok_returns_0(monkeypatch, capsys):
    conn = FakeConn()
    use_fake_psycopg(monkeypatch, conn)
    assert rc.main([]) == 0
    assert conn.closed == 1
    assert_clean(capsys.readouterr().out)


def test_main_problem_returns_1(monkeypatch, capsys):
    conn = FakeConn(health_row=health(no_finish=1))
    use_fake_psycopg(monkeypatch, conn)
    assert rc.main(["--days", "3"]) == 1
    out = capsys.readouterr().out
    assert "no_finish 1" in out
    assert_clean(out)


def test_main_without_database_url(monkeypatch, capsys):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert rc.main([]) == 0
    assert capsys.readouterr().out.strip() == "DATABASE_URL 없음 → 점검 건너뜀"


def test_main_db_connect_failure_returns_1(monkeypatch, capsys):
    def boom(url):
        raise Boom(f"cannot connect {url}")
    monkeypatch.setitem(sys.modules, "psycopg", types.SimpleNamespace(connect=boom))
    monkeypatch.setenv("DATABASE_URL", FAKE_DB)
    assert rc.main([]) == 1
    out = capsys.readouterr().out
    assert out.strip() == "DB 연결 실패(Boom)"
    assert_clean(out)


def test_main_close_fail_kind_only(monkeypatch, capsys):
    conn = FakeConn(close_error=True)
    use_fake_psycopg(monkeypatch, conn)
    assert rc.main([]) == 0
    out = capsys.readouterr().out
    assert "연결 닫기 실패(OSError)" in out
    assert_clean(out)


@pytest.mark.parametrize("argv", [["--days", "0"], ["--days", "90"], ["--days", "abc"], ["--days", FAKE_DB],
                                  ["--markets", "US"]])
def test_main_arg_errors(monkeypatch, capsys, argv):
    monkeypatch.setenv("DATABASE_URL", FAKE_DB)
    with pytest.raises(SystemExit) as ei:
        rc.main(argv)
    assert ei.value.code == 2
    out = capsys.readouterr()
    assert out.err.strip() == rc.ARG_ERROR and out.out == ""
    assert_clean(out.out + out.err)


# ---- 하위 프로세스 CLI(격리 환경) -----------------------------------------------------

def _clean_env(**extra):
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith("PG") and k not in ("DATABASE_URL", "TEST_DATABASE_URL")}
    env.update(extra)
    return env


def _cli(args, env):
    return subprocess.run([sys.executable, "-m", "quant.ingest.runs_check", *args], cwd=ROOT, env=env,
                          capture_output=True, text=True, timeout=60)


def test_cli_env_excludes_pg_vars(monkeypatch):
    monkeypatch.setenv("PGHOSTADDR", "192.0.2.1")
    monkeypatch.setenv("PGSERVICE", "fake")
    monkeypatch.setenv("TEST_DATABASE_URL", FAKE_DB)
    env = _clean_env(DATABASE_URL="x")
    assert not [k for k in env if k.upper().startswith("PG")]
    assert "TEST_DATABASE_URL" not in env and env["DATABASE_URL"] == "x"


def test_cli_without_database_url():
    p = _cli([], _clean_env())
    assert p.returncode == 0
    assert p.stdout.strip() == "DATABASE_URL 없음 → 점검 건너뜀" and p.stderr == ""


def test_cli_arg_error():
    p = _cli(["--days", "fake_arg_TEST01"], _clean_env())
    assert p.returncode == 2
    assert p.stdout == "" and p.stderr.strip() == rc.ARG_ERROR
    assert "fake_arg_TEST01" not in p.stdout + p.stderr


def test_cli_connect_failure():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()  # 듣는 곳 없음
    url = f"postgresql://fake_user:fake_pw_TEST01@127.0.0.1:{port}/fake_db_test?connect_timeout=3"
    p = _cli([], _clean_env(DATABASE_URL=url))
    assert p.returncode == 1
    assert p.stdout.startswith("DB 연결 실패(") and "Traceback" not in p.stderr
    text = p.stdout + p.stderr
    for bad in (url, "fake_pw_TEST01", "fake_user", str(port)):
        assert bad not in text


# ---- 문서 ------------------------------------------------------------------------

def test_data_sources_doc_mentions_runs_check():
    doc = (ROOT / "docs" / "DATA_SOURCES.md").read_text(encoding="utf-8")
    assert "python -m quant.ingest.runs_check --days 7" in doc
    head = doc.index("## 수집 연속 판정(1단계 완료 조건)")
    para = doc[head:doc.index("**순이익 계정 이름", head)]
    for word in ("python -m quant.ingest.runs_check", "6시간", "10분", "ISO", "(등록 밖 소스)", "판정 보류",
                 "연속 확인 못 함", "UTC", "DateStyle", "started_at", "오래 멈춘", "아직 연결하지 않았다",
                 "tests/fixtures/streak_cases.json"):
        assert word in para, word


# ---- 공용 예시(tests/fixtures/streak_cases.json) — lib/streak.ts와 같은 기대값 ---------------

CASES_PATH = ROOT / "tests" / "fixtures" / "streak_cases.json"
CASES = json.loads(CASES_PATH.read_text(encoding="utf-8"))


def _expand(c: dict) -> list:
    """days 뒤에 ranges(from~to 양끝 포함)를 펼쳐 붙인다(tests/streak-parity.test.mjs와 같은 순서)."""
    out = [(d["day"], d["ok"]) for d in c.get("days", [])]
    for r in c.get("ranges", []):
        d = r["from"]
        while d <= r["to"]:
            out.append((d, r["ok"]))
            d = rc.add_days(d, 1)
    return out


def test_cases_constants():
    assert (CASES["goal"], CASES["window"]) == (rc.STREAK_GOAL, rc.STREAK_WINDOW)


@pytest.mark.parametrize("c", CASES["collectStreak"], ids=lambda c: c["name"])
def test_cases_collect_streak(c):
    n, capped = rc.collect_streak(_expand(c), c["today"], c["since"])
    assert {"n": n, "capped": capped} == c["expect"]


@pytest.mark.parametrize("c", CASES["dayOk"], ids=lambda c: c["name"])
def test_cases_day_ok(c):
    assert rc.day_ok(c["statuses"]) is c["expect"]


@pytest.mark.parametrize("c", CASES["judgePhase1"], ids=lambda c: c["name"])
def test_cases_judge_phase1(c):
    days = {s: _expand(v) for s, v in c["sources"].items()}
    assert rc.judge_phase1(c["required"], days, c["today"]) == c["expect"]


def test_cases_streak_label():
    for c in CASES["streakLabel"]:
        assert rc.streak_label(c["n"], c["capped"]) == c["expect"]


def test_cases_streak_window_and_add_days():
    for c in CASES["streakWindow"]:
        assert rc.streak_window(c["today"]) == c["expect"], c["today"]
    for c in CASES["addDays"]:
        assert rc.add_days(c["day"], c["n"]) == c["expect"], (c["day"], c["n"])


def test_cases_kst_today():
    for c in CASES["kstToday"]:
        assert rc.kst_today(datetime.fromisoformat(c["utc"])) == c["expect"], c["utc"]


def test_cases_cover_required_kinds():
    names = {c["name"] for c in CASES["collectStreak"]}
    for want in ("오늘 성공", "오늘 빈 날이면 어제부터", "오늘 실패면 0", "창 첫날까지 끊김 없음(capped)",
                 "창 밖 날짜는 세지 않음", "오늘 뒤 날짜는 무시", "중간 null에서 끊김"):
        assert want in names, want
    assert any(c["expect"]["capped"] for c in CASES["collectStreak"])
    assert any(c["n"] is None for c in CASES["streakLabel"])
    assert {c["utc"][11:16] for c in CASES["kstToday"]} >= {"14:59", "15:00"}


def test_cases_fake_values_only():
    """소스 이름은 소문자 가짜 이름, 날짜는 2029~2030 합성 날짜만."""
    text = CASES_PATH.read_text(encoding="utf-8")
    for s in re.findall(r'"(fake_[^"]*)"', text):
        assert re.fullmatch(r"fake_[a-z_]+", s), s
    sources = {s for c in CASES["judgePhase1"] for s in [*c["required"], *c["sources"]]}
    assert sources and all(s.startswith("fake_src_") for s in sources)
    assert not sources & rc.KNOWN_SOURCES
    for y in re.findall(r"\b(\d{4})-\d{2}-\d{2}", text):
        assert y in ("2029", "2030"), y


def test_both_parity_tests_read_shared_cases():
    for p in ("tests/streak-parity.test.mjs", "tests/test_runs_check.py"):
        assert "streak_cases.json" in (ROOT / p).read_text(encoding="utf-8"), p


# ---- SQL 글자 일치(lib/streak.ts 따옴표 조각 ↔ Python 상수) -------------------------------

def _ts_fragments(name: str) -> str:
    """lib/streak.ts의 `export const NAME = '…' + "…";`에서 따옴표 조각만 이어 붙인다.
    조각 사이가 + 와 공백뿐이 아니면(템플릿 리터럴·변수 연결 등) 실패한다."""
    src = (ROOT / "lib" / "streak.ts").read_text(encoding="utf-8")
    start = src.index(f"export const {name} =") + len(f"export const {name} =")
    body = src[start:src.index(";", start)]
    pat = r'"((?:[^"\\]|\\.)*)"|\'((?:[^\'\\]|\\.)*)\''
    assert "`" not in body, f"{name}: 템플릿 리터럴"
    rest = re.sub(pat, "", body)
    assert re.fullmatch(r"[\s+]*", rest), f"{name}: 문자열 조각이 아닌 부분 {rest.strip()!r}"
    return "".join(a or b for a, b in re.findall(pat, body))


def _squash(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def test_sql_text_matches_lib_streak_fragments():
    ts_days = _ts_fragments("STREAK_DAYS_SQL")
    py_days = rc.STREAK_DAYS_SQL.replace("%(since)s", "$1").replace("%(today)s", "$2")
    assert "%(" not in py_days
    assert _squash(py_days) == _squash(ts_days)
    assert _squash(rc.REQUIRED_SOURCES_SQL) == _squash(_ts_fragments("REQUIRED_SOURCES_SQL"))
