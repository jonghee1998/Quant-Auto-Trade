"""quant/ingest/daily_brief_check.py 규칙·SQL 상수·순수 함수·명령 테스트(인터넷·DB 없음, 합성 값만)."""
import os
import re
import subprocess
import sys
import types
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from quant.ingest import daily_brief_check as bc

ROOT = Path(__file__).resolve().parents[1]
UTC = timezone.utc
NOW = datetime(2024, 1, 18, 3, 0, tzinfo=UTC)  # NY 2024-01-17(수) 22:00
TODAY = date(2024, 1, 17)

FAKE_SUMMARY = "가짜요약문구"
FAKE_DB = "postgresql://fake:fake@fake/fake"
FORBIDDEN = (FAKE_SUMMARY, FAKE_DB, "fake:fake", "TEST", "가짜종목")


def assert_clean(text: str):
    for bad in FORBIDDEN:
        assert bad not in text


def ok_stats(**kw):
    s = {"total": 10, "recent": 5, "latest_day": TODAY, "future": 0, "unreadable": 0, "universe_null": 0,
         "summary_mismatch": 0, "bad_asof": 0, "early": 0, "shown_date": TODAY, "shown_unreadable": False,
         "shown_universe_null": False}
    s.update(kw)
    return s


# ---- judge --------------------------------------------------------------------------

def test_judge_ok():
    assert bc.judge(ok_stats(), TODAY, TODAY) == []


def test_judge_no_rows():
    assert bc.judge(ok_stats(total=0, latest_day=None), TODAY, TODAY) == ["행 없음"]
    assert bc.judge({}, None, TODAY) == ["행 없음"]


@pytest.mark.parametrize("key", ["future", "unreadable", "universe_null", "summary_mismatch", "bad_asof", "early"])
def test_judge_count_items(key):
    assert bc.judge(ok_stats(**{key: 2}), TODAY, TODAY) == [f"{key} 2"]


def test_judge_all_counts_in_order():
    s = ok_stats(future=1, unreadable=2, universe_null=3, summary_mismatch=4, bad_asof=5, early=6)
    assert bc.judge(s, TODAY, TODAY) == ["future 1", "unreadable 2", "universe_null 3", "summary_mismatch 4",
                                         "bad_asof 5", "early 6"]


def test_judge_shown_row_flags():
    assert bc.judge(ok_stats(unreadable=1, shown_unreadable=True), TODAY, TODAY) == [
        "unreadable 1", "화면 행 형식 탈락"]
    assert bc.judge(ok_stats(universe_null=1, shown_universe_null=True), TODAY, TODAY) == [
        "universe_null 1", "화면 행 universe null 원소"]


def test_judge_stale_boundary():
    # 1/12(금) → 1/17(수): 평일 3일(15·16·17)은 정상
    assert bc.judge(ok_stats(latest_day=date(2024, 1, 12)), date(2024, 1, 12), TODAY) == []
    # 1/11(목) → 1/17: 평일 4일은 멈춤
    assert bc.judge(ok_stats(latest_day=date(2024, 1, 11)), date(2024, 1, 11), TODAY) == [
        "멈춤(마지막 요약일 2024-01-11, 평일 4일)"]


def test_judge_friday_brief_monday_today():
    fri, mon = date(2024, 1, 12), date(2024, 1, 15)
    assert bc.judge(ok_stats(latest_day=fri), fri, mon) == []
    line = bc._fmt_line(7, ok_stats(latest_day=fri), fri, mon, [])
    assert "마지막 요약일 2024-01-12(평일 1일 전)" in line


def test_judge_price_vs_brief():
    d = date(2024, 1, 16)
    assert bc.judge(ok_stats(latest_day=d), d, TODAY) == []  # 시세일 = 요약일은 정상
    assert bc.judge(ok_stats(latest_day=d), None, TODAY) == []  # 시세 없음은 늦음 판정 없음
    assert bc.judge(ok_stats(latest_day=d), TODAY, TODAY) == ["요약이 시세보다 늦음(시세 2024-01-17, 요약 2024-01-16)"]
    assert bc.judge(ok_stats(latest_day=TODAY), d, TODAY) == []  # 시세가 더 앞서면 문제 아님


def test_judge_all_future_rows():
    s = ok_stats(total=3, recent=0, future=3, latest_day=None, shown_date=date(2024, 1, 20))
    got = bc.judge(s, date(2024, 1, 16), TODAY)
    assert "future 3" in got
    assert "멈춤(마지막 요약일 없음)" in got
    assert not [x for x in got if x.startswith("요약이 시세보다 늦음")]
    assert got == ["future 3", "멈춤(마지막 요약일 없음)"]


def test_brief_params_since():
    assert bc.brief_params(TODAY, 7) == {"today": TODAY, "since": date(2024, 1, 11), "tz": "America/New_York"}
    assert bc.brief_params(TODAY, 1)["since"] == TODAY
    assert bc.prices_params(TODAY) == {"today": TODAY}


# ---- SQL 상수 -------------------------------------------------------------------------

def _norm(sql: str) -> str:
    return re.sub(r"\s+", " ", sql).strip()


def _outer_select(sql: str) -> str:
    """CTE 뒤 마지막 select … from 목록."""
    s = _norm(sql)
    i = s.rindex(") select ") + 2 if ") select " in s else 0
    return s[i:s.rindex(" from ")]


def test_sql_no_value_columns():
    outer = _outer_select(bc.BRIEF_SQL)
    assert "->>" not in outer and "payload" not in outer
    assert not re.search(r"(^|[ ,(.])summary([ ,)]|$)", outer.replace("summary_mismatch", ""))
    # CTE 안에서도 summary 열·payload ->> 값은 비교식(불리언) 안에서만 쓴다
    cte = _norm(bc.BRIEF_SQL)
    for m in re.finditer(r"payload->>'(\w+)' is distinct from", cte):
        assert m.group(1) in ("summary", "asOf")
    assert cte.count("->>") == 2
    assert re.search(r"select date, generated_at, \(", cte)  # CTE 목록은 date·generated_at·불리언뿐
    p = _norm(bc.PRICES_SQL)
    assert p.startswith("select max(p.date) as us_price_day from")
    for sql in (bc.BRIEF_SQL, bc.PRICES_SQL, bc.SNAPSHOT_SQL):
        low = sql.lower()
        for word in ("insert", "update", "delete", "commit"):
            assert not re.search(rf"\b{word}\b", low)
        assert "%" not in re.sub(r"%\(\w+\)s", "", sql)  # 글자 '%'는 플레이스홀더에만


def test_sql_columns_and_rules():
    s = _norm(bc.BRIEF_SQL)
    outer = _outer_select(bc.BRIEF_SQL)
    for col in bc.BRIEF_COLUMNS:
        assert f" as {col}" in outer or outer.endswith(f"as {col}")
    assert [m for m in re.findall(r" as (\w+)", outer)] == list(bc.BRIEF_COLUMNS)
    # asOf: 문자열이어야 하고 DateStyle과 무관한 ISO 날짜와 같아야 함
    assert "to_char(date, 'YYYY-MM-DD')" in s
    assert "jsonb_typeof(payload->'asOf') is distinct from 'string'" in s
    assert "date::text" not in s
    # 화면 첫 형식 검사
    assert "jsonb_typeof(payload) <> 'object'" in s
    assert "jsonb_typeof(payload->'quotes') is distinct from 'array'" in s
    assert "jsonb_typeof(payload->'summary') is distinct from 'string'" in s
    # universe 펼치기: 배열이 아니면 빈 배열로
    assert ("jsonb_array_elements(case when jsonb_typeof(payload->'universe') = 'array' "
            "then payload->'universe' else '[]'::jsonb end)") in s
    assert "'[]'::jsonb" in s
    assert "jsonb_typeof(e.v) = 'null'" in s
    assert "universe_null" in s and "shown_universe_null" in s
    assert "at time zone %(tz)s::text" in s
    assert "i.market = 'US' and p.date <= %(today)s::date" in _norm(bc.PRICES_SQL)
    assert bc.SNAPSHOT_SQL == "set transaction isolation level repeatable read, read only"


# ---- run (가짜 연결) -------------------------------------------------------------------

class Boom(Exception):
    pass


class RollbackBoom(Exception):
    pass


class FakeCursor:
    def __init__(self, conn):
        self.conn = conn
        self._row = None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        c = self.conn
        c.calls.append(("execute", sql, params))
        if sql == bc.SNAPSHOT_SQL:
            assert params is None
            return
        if sql == bc.BRIEF_SQL:
            if c.query_error:
                raise Boom(f"query failed {FAKE_DB} {FAKE_SUMMARY}")
            s = ok_stats()
            s.update(c.stats)
            self._row = tuple(s[k] for k in bc.BRIEF_COLUMNS)
        elif sql == bc.PRICES_SQL:
            self._row = (c.price_day,)
        else:
            raise AssertionError("모르는 SQL")

    def fetchone(self):
        return self._row


class FakeConn:
    def __init__(self, stats=None, price_day=TODAY, query_error=False, rollback_error=False, close_error=False,
                 fail_recovery=False):
        self.stats = stats or {}
        self.price_day = price_day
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
        if self.fail_recovery and len(self.calls) > 1:  # 시작 rollback은 성공, 쿼리 오류 뒤 복구는 실패
            raise RollbackBoom(f"rollback failed {FAKE_DB}")

    def close(self):
        self.closed += 1
        if self.close_error:
            raise OSError(f"close failed {FAKE_DB}")

    def sequence(self):
        return ["rollback" if k == "rollback" else sql for k, sql, _ in self.calls]


SEQ = ["rollback", bc.SNAPSHOT_SQL, bc.BRIEF_SQL, bc.PRICES_SQL, "rollback"]


def collect():
    lines: list[str] = []
    return lines, lines.append


def test_run_ok_sequence_and_params():
    conn = FakeConn()
    lines, out = collect()
    res = bc.run(conn, now=NOW, out=out)
    assert res == {"ok": 1, "problem": 0, "problems": {"daily_brief": []}}
    assert lines == [
        "daily_brief: 전체 10건, 최근 7일 5건, 마지막 요약일 2024-01-17(평일 0일 전), "
        "미국 시세 최신일 2024-01-17 → 정상",
        "합계: 정상 1, 점검 0",
    ]
    assert conn.sequence() == SEQ
    assert conn.commits == 0
    params = {sql: p for k, sql, p in conn.calls if k == "execute"}
    assert params[bc.BRIEF_SQL] == {"today": TODAY, "since": date(2024, 1, 11), "tz": "America/New_York"}
    assert params[bc.PRICES_SQL] == {"today": TODAY}


def test_run_days_since():
    conn = FakeConn()
    lines, out = collect()
    bc.run(conn, days=3, now=NOW, out=out)
    p = [p for k, sql, p in conn.calls if sql == bc.BRIEF_SQL][0]
    assert p["since"] == date(2024, 1, 15) and p["today"] == TODAY
    assert "최근 3일" in lines[0]


def test_run_problems_line():
    conn = FakeConn(stats={"future": 1, "unreadable": 1, "shown_unreadable": True, "latest_day": date(2024, 1, 16)},
                    price_day=TODAY)
    lines, out = collect()
    res = bc.run(conn, now=NOW, out=out)
    assert res["problems"]["daily_brief"] == ["future 1", "unreadable 1", "화면 행 형식 탈락",
                                              "요약이 시세보다 늦음(시세 2024-01-17, 요약 2024-01-16)"]
    assert res["problem"] == 1 and res["ok"] == 0
    assert lines[0].endswith("→ 점검: future 1 · unreadable 1 · 화면 행 형식 탈락 · "
                             "요약이 시세보다 늦음(시세 2024-01-17, 요약 2024-01-16)")
    assert lines[-1] == "합계: 정상 0, 점검 1"


def test_run_no_latest_no_price_line():
    conn = FakeConn(stats={"total": 0, "recent": 0, "latest_day": None, "shown_date": None}, price_day=None)
    lines, out = collect()
    res = bc.run(conn, now=NOW, out=out)
    assert res["problems"]["daily_brief"] == ["행 없음"]
    assert "마지막 요약일 없음, 미국 시세 최신일 없음 → 점검: 행 없음" in lines[0]


def test_run_naive_now_raises_before_sql():
    conn = FakeConn()
    calls = []
    with pytest.raises(ValueError):
        bc.run(conn, now=datetime(2024, 1, 18, 3, 0), out=calls.append)
    assert conn.calls == [] and calls == []


def test_run_query_error_rolls_back():
    conn = FakeConn(query_error=True)
    lines, out = collect()
    res = bc.run(conn, now=NOW, out=out)
    assert res == {"ok": 0, "problem": 1, "problems": {"daily_brief": ["점검 실패(Boom)"]}}
    assert conn.sequence() == ["rollback", bc.SNAPSHOT_SQL, bc.BRIEF_SQL, "rollback"]
    assert lines == ["daily_brief: 점검 실패(Boom)", "합계: 정상 0, 점검 1"]
    assert conn.commits == 0
    assert_clean("\n".join(lines) + repr(res))


def test_run_query_and_rollback_fail():
    conn = FakeConn(query_error=True, fail_recovery=True)
    lines, out = collect()
    res = bc.run(conn, now=NOW, out=out)
    assert res == {"ok": 0, "problem": 1, "problems": {"daily_brief": ["점검 실패(Boom)"]}}
    assert lines == ["daily_brief: 점검 실패(Boom)", "연결 복구 실패(RollbackBoom)", "합계: 정상 0, 점검 1"]
    assert_clean("\n".join(lines) + repr(res))


def test_run_start_rollback_fail():
    conn = FakeConn(rollback_error=True)
    lines, out = collect()
    res = bc.run(conn, now=NOW, out=out)
    assert res["problems"] == {"daily_brief": ["점검 실패(RollbackBoom)"]}
    assert conn.sequence() == ["rollback", "rollback"]
    assert lines == ["daily_brief: 점검 실패(RollbackBoom)", "연결 복구 실패(RollbackBoom)",
                     "합계: 정상 0, 점검 1"]
    assert_clean("\n".join(lines))


# ---- main ---------------------------------------------------------------------------

def use_fake_psycopg(monkeypatch, conn):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setitem(sys.modules, "psycopg", types.SimpleNamespace(connect=lambda url: conn))
    monkeypatch.setenv("DATABASE_URL", FAKE_DB)


def test_main_ok_returns_0(monkeypatch, capsys):
    # 실제 오늘 기준이므로 요약일을 멈춤이 아닌 값으로 맞춘다
    today = bc.local_today("US", datetime.now(UTC))
    conn = FakeConn(stats={"latest_day": today, "shown_date": today}, price_day=today)
    use_fake_psycopg(monkeypatch, conn)
    assert bc.main([]) == 0
    out = capsys.readouterr()
    assert "합계: 정상 1, 점검 0" in out.out
    assert conn.closed == 1 and conn.commits == 0
    assert_clean(out.out + out.err)


def test_main_problem_returns_1(monkeypatch, capsys):
    conn = FakeConn(stats={"bad_asof": 1})
    use_fake_psycopg(monkeypatch, conn)
    assert bc.main(["--days", "3"]) == 1
    out = capsys.readouterr().out
    assert "bad_asof 1" in out and "최근 3일" in out and "합계: 정상 0, 점검 1" in out
    assert_clean(out)


def test_main_without_database_url(monkeypatch, capsys):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert bc.main([]) == 0
    assert capsys.readouterr().out.strip() == "DATABASE_URL 없음 → 점검 건너뜀"


def test_main_db_connect_failure_returns_1(monkeypatch, capsys):
    def boom(url):
        raise RuntimeError(f"could not connect {url} {FAKE_SUMMARY}")

    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setitem(sys.modules, "psycopg", types.SimpleNamespace(connect=boom))
    monkeypatch.setenv("DATABASE_URL", FAKE_DB)
    assert bc.main([]) == 1
    out = capsys.readouterr()
    assert out.out.strip() == "DB 연결 실패(RuntimeError)"
    assert_clean(out.out + out.err)


def test_main_all_fail_no_traceback(monkeypatch, capsys):
    conn = FakeConn(query_error=True, rollback_error=True, close_error=True)
    use_fake_psycopg(monkeypatch, conn)
    assert bc.main([]) == 1
    out = capsys.readouterr()
    assert "Traceback" not in out.out + out.err
    assert "합계: 정상 0, 점검 1" in out.out and "연결 닫기 실패(OSError)" in out.out
    assert_clean(out.out + out.err)


def test_main_close_fail_exit_from_result(monkeypatch, capsys):
    today = bc.local_today("US", datetime.now(UTC))
    conn = FakeConn(stats={"latest_day": today, "shown_date": today}, price_day=today, close_error=True)
    use_fake_psycopg(monkeypatch, conn)
    assert bc.main([]) == 0
    out = capsys.readouterr().out
    assert "연결 닫기 실패(OSError)" in out
    assert_clean(out)


@pytest.mark.parametrize("argv", [["--days", "0"], ["--days", "90"], ["--days", "abc"], ["--days", FAKE_DB],
                                  ["--markets", "US"]])
def test_main_arg_errors(monkeypatch, capsys, argv):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", FAKE_DB)
    with pytest.raises(SystemExit) as ei:
        bc.main(argv)
    assert ei.value.code == 2
    out = capsys.readouterr()
    assert out.err.strip() == bc.ARG_ERROR
    assert out.out == ""
    assert_clean(out.out + out.err)


def _subprocess(args):
    env = {k: v for k, v in os.environ.items() if k != "DATABASE_URL"}
    return subprocess.run([sys.executable, "-m", "quant.ingest.daily_brief_check", *args], cwd=ROOT, env=env,
                          capture_output=True, text=True, timeout=60)


def test_subprocess_without_database_url():
    p = _subprocess([])
    assert p.returncode == 0
    assert p.stdout.strip() == "DATABASE_URL 없음 → 점검 건너뜀"
    assert p.stderr == ""


def test_subprocess_arg_error():
    p = _subprocess(["--days", "0"])
    assert p.returncode == 2
    assert p.stdout == ""
    assert p.stderr.strip() == bc.ARG_ERROR


# ---- 문서 ------------------------------------------------------------------------

def test_data_sources_doc_mentions_daily_brief_check():
    doc = (ROOT / "docs" / "DATA_SOURCES.md").read_text(encoding="utf-8")
    assert "quant.ingest.daily_brief_check" in doc
    cmd = "python -m quant.ingest.daily_brief_check --days 7"
    assert cmd in doc
    news_run = doc.index("뉴스 점검 실행:")
    head = doc.index("**화면 요약 점검**")
    deploy = doc.index("## 화면 배포")
    assert news_run < head < doc.index(cmd) < deploy
    para = doc[head:deploy]
    for word in ("future", "unreadable", "universe_null", "summary_mismatch", "bad_asof", "early",
                 "America/New_York", "스냅샷", "평일 3일", "아직 연결하지 않았다", "breadth", "빈 목록",
                 "YYYY-MM-DD"):
        assert word in para, word
