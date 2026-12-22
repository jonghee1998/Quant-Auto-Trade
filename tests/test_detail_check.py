"""quant/ingest/detail_check.py 규칙·SQL 상수·순수 함수·명령 테스트(인터넷·DB 없음, 합성 값만)."""
import os
import re
import subprocess
import sys
import types
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from quant.ingest import detail_check as dc

ROOT = Path(__file__).resolve().parents[1]
UTC = timezone.utc
NOW = datetime(2024, 1, 18, 3, 0, tzinfo=UTC)  # NY 2024-01-17(수) 22:00
TODAY = date(2024, 1, 17)

FAKE_DB = "postgresql://fake:fake@fake/fake"
FAKE_NUM = "987.65"
FORBIDDEN = (FAKE_DB, "fake:fake", "TEST01", "testq", "가짜종목A", FAKE_NUM)


def assert_clean(text: str):
    for bad in FORBIDDEN:
        assert bad not in text


def ok_row(**kw):
    """DETAIL_SQL 한 줄(사전). 화면 요약일은 'YYYY-MM-DD' 텍스트."""
    r = {"total": 10, "recent": 8, "bad_key": 0, "unreadable": 0, "future": 0, "has_brief": True,
         "shown_date_iso": "2024-01-17", "list_unreadable": False, "list_universe_null": False,
         "list_quotes_null": False, "screen_stock": 6, "screen_q": 3, "stale": 0, "ahead": 0, "missing": 1,
         "orphan": 2}
    r.update(kw)
    return r


def stats(**kw):
    row = ok_row(**kw)
    return dc.to_stats(tuple(row[k] for k in dc.DETAIL_COLUMNS))


# ---- to_stats·judge -----------------------------------------------------------------

def test_judge_ok_with_partial_missing_and_orphan():
    s = stats()
    assert s["shown_date"] == TODAY and s["list_status"] == dc.LIST_OK and s["quotes_null"] is False
    assert s["missing"] == 1 and s["orphan"] == 2  # 참고
    assert dc.judge(s) == []


@pytest.mark.parametrize("key", ["bad_key", "unreadable", "future"])
def test_judge_count_items(key):
    assert dc.judge(stats(**{key: 2})) == [f"{key} 2"]


def test_judge_stale_ahead_boundary():
    assert dc.judge(stats(stale=0, ahead=0)) == []
    assert dc.judge(stats(stale=1)) == ["상세가 요약보다 오래됨 1개"]
    assert dc.judge(stats(ahead=1)) == ["상세가 요약보다 앞섬 1개"]
    assert dc.judge(stats(bad_key=1, unreadable=2, future=3, stale=4, ahead=5)) == [
        "bad_key 1", "unreadable 2", "future 3", "상세가 요약보다 오래됨 4개", "상세가 요약보다 앞섬 5개"]


def test_judge_all_missing_boundary():
    assert dc.judge(stats(screen_stock=6, screen_q=3, missing=8)) == []  # 일부 없음은 참고
    assert dc.judge(stats(screen_stock=6, screen_q=3, missing=9)) == ["상세 전부 없음"]
    assert dc.judge(stats(screen_stock=0, screen_q=0, missing=0)) == []  # 비교할 키 없음


def test_judge_no_rows():
    assert dc.judge(stats(total=0, recent=0, missing=9)) == ["행 없음"]
    # 비교한 화면 키가 없으면 빈 표도 정상
    assert dc.judge(stats(total=0, recent=0, screen_stock=0, screen_q=0, missing=0)) == []
    assert dc.judge(stats(total=0, has_brief=False, shown_date_iso=None)) == []
    assert dc.judge(dc.to_stats(None)) == []


def test_no_brief_is_note():
    s = stats(has_brief=False, shown_date_iso=None, stale=3, missing=9)
    assert s["list_status"] == dc.LIST_NONE and s["shown_date"] is None
    assert all(s[k] is None for k in ("screen_stock", "screen_q", "stale", "ahead", "missing", "orphan"))
    assert dc.judge(s) == []
    line = dc._fmt_line(7, s, [])
    assert "화면 요약일 없음, 화면 요약 없음(참고) → 정상" in line


def test_list_unreadable_is_note_and_skips_compare():
    s = stats(list_unreadable=True, list_universe_null=True, stale=3, ahead=1, missing=9)
    assert s["list_status"] == dc.LIST_UNREADABLE
    assert all(s[k] is None for k in ("screen_stock", "screen_q", "stale", "ahead", "missing", "orphan"))
    assert dc.judge(s) == []
    assert dc.judge(stats(list_unreadable=True, bad_key=1)) == ["bad_key 1"]  # 전체 집계는 그대로
    assert "화면 요약일 2024-01-17, 화면 목록 못 읽음(참고) → 정상" in dc._fmt_line(7, s, [])


def test_list_universe_null_is_note_and_skips_compare():
    s = stats(list_universe_null=True, stale=3, missing=9)
    assert s["list_status"] == dc.LIST_UNIVERSE_NULL
    assert s["stale"] is None and s["missing"] is None and s["screen_stock"] is None
    assert dc.judge(s) == []
    # 표가 비어도 비교하지 않았으므로 '행 없음'이 아니다
    assert dc.judge(stats(list_universe_null=True, total=0)) == []
    assert "화면 목록 null 원소(참고)" in dc._fmt_line(7, s, [])


def test_quotes_null_skips_only_indicator_side():
    s = stats(list_quotes_null=True, screen_stock=2, screen_q=0, stale=1, missing=0)
    assert s["list_status"] == dc.LIST_OK and s["quotes_null"] is True
    assert s["screen_q"] is None and s["screen_stock"] == 2 and s["stale"] == 1
    assert dc.judge(s) == ["상세가 요약보다 오래됨 1개"]
    # 종목 키만으로 전부 없음 판정
    s2 = stats(list_quotes_null=True, screen_stock=2, screen_q=0, missing=2)
    assert dc.judge(s2) == ["상세 전부 없음"]
    line = dc._fmt_line(7, s, dc.judge(s))
    assert "화면 키 종목 2·지표 목록 null 원소(참고), 오래됨 1" in line


def test_quotes_null_ignored_when_list_unreadable():
    s = stats(list_unreadable=True, list_quotes_null=True)
    assert s["quotes_null"] is False


def test_detail_params_since():
    assert dc.detail_params(TODAY, 7) == {"today": TODAY, "since": date(2024, 1, 11)}
    assert dc.detail_params(TODAY, 1)["since"] == TODAY


# ---- SQL 상수 -------------------------------------------------------------------------

def _norm(sql: str) -> str:
    return re.sub(r"\s+", " ", sql).strip()


def _outer_select(sql: str) -> str:
    s = _norm(sql)
    i = s.rindex(") select ") + 2
    return s[i:s.rindex(" from ")]


def test_sql_outer_columns_no_values():
    outer = _outer_select(dc.DETAIL_SQL)
    assert re.findall(r" as (\w+)", outer) == list(dc.DETAIL_COLUMNS)
    for word in ("key", "data", "payload", "summary"):
        assert not re.search(rf"\b{word}\b", outer), word
    assert "->" not in outer
    # 날짜 결과 열은 to_char 텍스트로만
    assert "to_char(m.shown_date, 'YYYY-MM-DD') as shown_date_iso" in outer
    for m in re.finditer(r"date as (\w+)", outer):
        assert m.group(1) in ("shown_date_iso",)
    assert "::text" not in _norm(dc.DETAIL_SQL)
    assert _norm(dc.DETAIL_SQL).endswith("from agg cross join cmp cross join scr left join m on true")


def test_sql_rules():
    s = _norm(dc.DETAIL_SQL)
    assert "from daily_brief order by date desc limit 1" in s
    assert "jsonb_typeof(payload) <> 'object'" in s
    assert "jsonb_typeof(payload->'quotes') is distinct from 'array'" in s
    assert "jsonb_typeof(payload->'summary') is distinct from 'string'" in s
    assert ("jsonb_array_elements(case when jsonb_typeof(payload->'universe') = 'array' "
            "then payload->'universe' else '[]'::jsonb end)") in s
    assert "jsonb_typeof(e.v) = 'null'" in s
    assert "(e.v->>'market') || ':' || (e.v->>'code')" in s
    assert "'Q:' || (e.v->>'id')" in s
    assert "key !~ '^(US|KR|W):[A-Za-z0-9._^-]{1,20}$' and key !~ '^Q:[A-Za-z0-9_-]{1,30}$'" in s
    assert "jsonb_typeof(data) <> 'object' or jsonb_typeof(data->'chart') is distinct from 'array'" in s
    assert "d.date between %(since)s::date and %(today)s::date" in s
    assert "d.date > %(today)s::date" in s
    assert "not (m.list_quotes_null and left(d.key, 2) = 'Q:')" in s
    assert dc.SNAPSHOT_SQL == "set transaction isolation level repeatable read, read only"
    for sql in (dc.DETAIL_SQL, dc.SNAPSHOT_SQL):
        low = sql.lower()
        for word in ("insert", "update", "delete", "commit"):
            assert not re.search(rf"\b{word}\b", low)
        assert "%" not in re.sub(r"%\(\w+\)s", "", sql)  # 글자 '%'는 플레이스홀더에만
    assert not re.search(r"\bset\b", dc.DETAIL_SQL.lower())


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
        if sql == dc.SNAPSHOT_SQL:
            assert params is None
            return
        if sql == dc.DETAIL_SQL:
            if c.query_error:
                raise Boom(f"query failed {FAKE_DB} TEST01 {FAKE_NUM}")
            r = ok_row(**c.row)
            self._row = tuple(r[k] for k in dc.DETAIL_COLUMNS)
        else:
            raise AssertionError("모르는 SQL")

    def fetchone(self):
        return self._row


class FakeConn:
    def __init__(self, row=None, query_error=False, rollback_error=False, close_error=False, fail_recovery=False):
        self.row = row or {}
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

    def executed(self):
        return [sql for k, sql, _ in self.calls if k == "execute"]


SEQ = ["rollback", dc.SNAPSHOT_SQL, dc.DETAIL_SQL, "rollback"]


def collect():
    lines: list[str] = []
    return lines, lines.append


def test_run_ok_sequence_and_params():
    conn = FakeConn()
    lines, out = collect()
    res = dc.run(conn, now=NOW, out=out)
    assert res == {"ok": 1, "problem": 0, "problems": {"detail": []}}
    assert lines == [
        "detail: 전체 10건, 최근 7일 8건, 화면 요약일 2024-01-17, 화면 키 종목 6·지표 3, 오래됨 0, 앞섬 0, "
        "없음 1(참고), 목록 밖 2(참고) → 정상",
        "합계: 정상 1, 점검 0",
    ]
    assert conn.sequence() == SEQ
    # 쓰기 방지: 실행된 문장은 SNAPSHOT_SQL과 집계 SQL뿐, commit 0회
    assert set(conn.executed()) <= {dc.SNAPSHOT_SQL, dc.DETAIL_SQL}
    assert conn.executed() == [dc.SNAPSHOT_SQL, dc.DETAIL_SQL]
    assert conn.commits == 0
    params = {sql: p for k, sql, p in conn.calls if k == "execute"}
    assert params[dc.DETAIL_SQL] == {"today": TODAY, "since": date(2024, 1, 11)}
    assert_clean("\n".join(lines))


def test_run_days_since():
    conn = FakeConn()
    lines, out = collect()
    dc.run(conn, days=3, now=NOW, out=out)
    p = [p for k, sql, p in conn.calls if sql == dc.DETAIL_SQL][0]
    assert p["since"] == date(2024, 1, 15) and p["today"] == TODAY
    assert "최근 3일" in lines[0]


def test_run_shown_date_text_passthrough():
    conn = FakeConn(row={"shown_date_iso": "2024-01-19", "future": 1, "ahead": 2})
    lines, out = collect()
    res = dc.run(conn, now=NOW, out=out)
    assert "화면 요약일 2024-01-19" in lines[0]
    assert res["problems"]["detail"] == ["future 1", "상세가 요약보다 앞섬 2개"]
    assert lines[0].endswith("→ 점검: future 1 · 상세가 요약보다 앞섬 2개")
    assert lines[-1] == "합계: 정상 0, 점검 1"


def test_run_list_null_line():
    conn = FakeConn(row={"list_universe_null": True, "bad_key": 1})
    lines, out = collect()
    res = dc.run(conn, now=NOW, out=out)
    assert res["problems"]["detail"] == ["bad_key 1"]
    assert lines[0] == ("detail: 전체 10건, 최근 7일 8건, 화면 요약일 2024-01-17, 화면 목록 null 원소(참고) "
                        "→ 점검: bad_key 1")


def test_run_naive_now_raises_before_sql():
    conn = FakeConn()
    calls = []
    with pytest.raises(ValueError):
        dc.run(conn, now=datetime(2024, 1, 18, 3, 0), out=calls.append)
    assert conn.calls == [] and calls == []


def test_run_query_error_rolls_back():
    conn = FakeConn(query_error=True)
    lines, out = collect()
    res = dc.run(conn, now=NOW, out=out)
    assert res == {"ok": 0, "problem": 1, "problems": {"detail": ["점검 실패(Boom)"]}}
    assert conn.sequence() == ["rollback", dc.SNAPSHOT_SQL, dc.DETAIL_SQL, "rollback"]
    assert lines == ["detail: 점검 실패(Boom)", "합계: 정상 0, 점검 1"]
    assert conn.commits == 0
    assert_clean("\n".join(lines) + repr(res))


def test_run_query_and_rollback_fail():
    conn = FakeConn(query_error=True, fail_recovery=True)
    lines, out = collect()
    res = dc.run(conn, now=NOW, out=out)
    assert res["problems"] == {"detail": ["점검 실패(Boom)"]}
    assert lines == ["detail: 점검 실패(Boom)", "연결 복구 실패(RollbackBoom)", "합계: 정상 0, 점검 1"]
    assert_clean("\n".join(lines) + repr(res))


def test_run_start_rollback_fail():
    conn = FakeConn(rollback_error=True)
    lines, out = collect()
    res = dc.run(conn, now=NOW, out=out)
    assert res["problems"] == {"detail": ["점검 실패(RollbackBoom)"]}
    assert conn.sequence() == ["rollback", "rollback"]
    assert lines == ["detail: 점검 실패(RollbackBoom)", "연결 복구 실패(RollbackBoom)", "합계: 정상 0, 점검 1"]


# ---- main ---------------------------------------------------------------------------

def use_fake_psycopg(monkeypatch, conn):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setitem(sys.modules, "psycopg", types.SimpleNamespace(connect=lambda url: conn))
    monkeypatch.setenv("DATABASE_URL", FAKE_DB)


def test_main_ok_returns_0(monkeypatch, capsys):
    conn = FakeConn()
    use_fake_psycopg(monkeypatch, conn)
    assert dc.main([]) == 0
    out = capsys.readouterr()
    assert "합계: 정상 1, 점검 0" in out.out
    assert conn.closed == 1 and conn.commits == 0
    assert_clean(out.out + out.err)


def test_main_problem_returns_1(monkeypatch, capsys):
    conn = FakeConn(row={"stale": 2})
    use_fake_psycopg(monkeypatch, conn)
    assert dc.main(["--days", "3"]) == 1
    out = capsys.readouterr().out
    assert "상세가 요약보다 오래됨 2개" in out and "최근 3일" in out and "합계: 정상 0, 점검 1" in out
    assert_clean(out)


def test_main_without_database_url(monkeypatch, capsys):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert dc.main([]) == 0
    assert capsys.readouterr().out.strip() == "DATABASE_URL 없음 → 점검 건너뜀"


def test_main_db_connect_failure_returns_1(monkeypatch, capsys):
    def boom(url):
        raise RuntimeError(f"could not connect {url}")

    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setitem(sys.modules, "psycopg", types.SimpleNamespace(connect=boom))
    monkeypatch.setenv("DATABASE_URL", FAKE_DB)
    assert dc.main([]) == 1
    out = capsys.readouterr()
    assert out.out.strip() == "DB 연결 실패(RuntimeError)"
    assert_clean(out.out + out.err)


def test_main_all_fail_no_traceback(monkeypatch, capsys):
    conn = FakeConn(query_error=True, rollback_error=True, close_error=True)
    use_fake_psycopg(monkeypatch, conn)
    assert dc.main([]) == 1
    out = capsys.readouterr()
    assert "Traceback" not in out.out + out.err
    assert "합계: 정상 0, 점검 1" in out.out and "연결 닫기 실패(OSError)" in out.out
    assert_clean(out.out + out.err)


@pytest.mark.parametrize("argv", [["--days", "0"], ["--days", "90"], ["--days", "abc"], ["--days", FAKE_DB],
                                  ["--markets", "US"]])
def test_main_arg_errors(monkeypatch, capsys, argv):
    monkeypatch.setenv("DATABASE_URL", FAKE_DB)
    with pytest.raises(SystemExit) as ei:
        dc.main(argv)
    assert ei.value.code == 2
    out = capsys.readouterr()
    assert out.err.strip() == dc.ARG_ERROR
    assert out.out == ""
    assert_clean(out.out + out.err)


def _subprocess(args):
    env = {k: v for k, v in os.environ.items() if k != "DATABASE_URL"}
    return subprocess.run([sys.executable, "-m", "quant.ingest.detail_check", *args], cwd=ROOT, env=env,
                          capture_output=True, text=True, timeout=60)


def test_subprocess_without_database_url():
    p = _subprocess(["--days", "7"])
    assert p.returncode == 0
    assert p.stdout.strip() == "DATABASE_URL 없음 → 점검 건너뜀"
    assert p.stderr == ""


def test_subprocess_arg_error():
    p = _subprocess(["--days", "0"])
    assert p.returncode == 2
    assert p.stdout == ""
    assert p.stderr.splitlines() == [dc.ARG_ERROR]


# ---- 문서 ------------------------------------------------------------------------

def test_data_sources_doc_mentions_detail_check():
    doc = (ROOT / "docs" / "DATA_SOURCES.md").read_text(encoding="utf-8")
    cmd = "python -m quant.ingest.detail_check --days 7"
    assert cmd in doc
    brief_run = doc.index("화면 요약 점검 실행:")
    head = doc.index("**상세 표 점검**")
    assert brief_run < head < doc.index(cmd) < doc.index("**점검 한 번에**")
    para = doc[head:doc.index("**점검 한 번에**")]
    for word in ("item_detail", "America/New_York", "화면 목록 못 읽음", "화면 목록 null 원소", "지표 목록 null 원소",
                 "상세 전부 없음", "참고", "DateStyle", "Number(br.above)", "스냅샷", "아직 연결하지 않았다"):
        assert word in para, word
