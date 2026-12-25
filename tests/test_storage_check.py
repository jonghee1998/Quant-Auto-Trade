"""quant.ingest.storage_check — 표별 저장 공간 점검(인터넷·DB 없음, 가짜 연결·가짜 커서만)."""
import math
import re
from datetime import datetime, timezone

import pytest

from quant.ingest import storage_check as sc

MB = 1024 * 1024
NOW = datetime(2024, 1, 18, 3, 0, tzinfo=timezone.utc)
FAKE_SECRET = "postgres://가짜사용자:가짜비번@가짜호스트/db 가짜값문구"


class FakeCursor:
    def __init__(self, owner):
        self.owner = owner

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        self.owner.sqls.append(sql)
        if self.owner.exc is not None:
            raise self.owner.exc

    def fetchall(self):
        return list(self.owner.rows)


class FakeConn:
    def __init__(self, rows=(), exc=None, rollback_exc=None):
        self.rows = rows
        self.exc = exc
        self.rollback_exc = rollback_exc
        self.sqls = []
        self.rollbacks = 0

    def cursor(self):
        return FakeCursor(self)

    def rollback(self):
        self.rollbacks += 1
        if self.rollback_exc is not None:
            raise self.rollback_exc

    def commit(self):
        raise AssertionError("commit 호출")


def go(rows=(), **kw):
    conn = FakeConn(rows, exc=kw.pop("exc", None), rollback_exc=kw.pop("rollback_exc", None))
    lines = []
    res = sc.run(conn, now=NOW, out=lines.append, **kw)
    return res, lines, conn


def test_constants():
    assert sc.NAME == "storage"
    assert sc.LIMIT_BYTES == 512 * 1024 * 1024
    assert sc.WARN_RATIO == 0.8
    assert sc.LIST_LIMIT == 5


def test_79_percent_ok():
    total = int(sc.LIMIT_BYTES * 0.79)
    res, lines, conn = go([("prices_daily", total, 1000.0)])
    assert res == {"ok": 1, "problem": 0, "problems": {"storage": []}}
    assert lines[0].startswith("storage: 합계 ") and "/ 무료 512MB 중 79.0%" in lines[0]
    assert lines[1] == f"  prices_daily {total / MB:.1f}MB (행 약 1,000)"
    assert lines[-1] == "합계: 정상 1, 점검 0"
    assert conn.sqls == [sc.STORAGE_SQL]


def test_exactly_80_percent_problem():
    res, lines, _ = go([("prices_daily", 800, 10.0)], limit_bytes=1000)  # 정확히 80%
    assert res["problem"] == 1 and res["ok"] == 0
    assert res["problems"]["storage"] == ["무료 한도의 80% 이상(80.0%)"]
    assert lines[-1] == "합계: 정상 0, 점검 1"
    # 기본 한도: 80%는 정수 바이트가 아니라(429496729.6) 그 위 첫 바이트부터 점검, 바로 아래는 정상
    edge = math.ceil(sc.LIMIT_BYTES * sc.WARN_RATIO)
    assert go([("prices_daily", edge, 10.0)])[0]["problem"] == 1
    assert go([("prices_daily", edge - 1, 10.0)])[0]["problem"] == 0


def test_over_limit_two_messages():
    res, lines, _ = go([("prices_daily", sc.LIMIT_BYTES + MB, 10.0)])
    probs = res["problems"]["storage"]
    assert len(probs) == 2
    assert probs[0].startswith("무료 한도의 80% 이상(")
    assert probs[1].startswith("무료 한도 넘음(")
    assert res["problem"] == 1


def test_custom_limit_bytes():
    res, _, _ = go([("news", 100, 1.0)], limit_bytes=100)
    assert res["problem"] == 1


def test_no_tables_ok():
    res, lines, _ = go([])
    assert res == {"ok": 1, "problem": 0, "problems": {"storage": []}}
    assert "표 없음" in lines
    assert lines[0].startswith("storage: 합계 0.0MB")


def test_unknown_reltuples():
    _, lines, _ = go([("news", 8192, -1.0)])
    assert lines[1] == "  news 0.0MB (행 수 모름)"


def test_list_limit_lines():
    rows = [(f"tbl_{i}", 1000 - i, 1.0) for i in range(8)]
    res, lines, _ = go(rows)
    table_lines = [x for x in lines if x.startswith("  ")]
    assert len(table_lines) == sc.LIST_LIMIT
    assert table_lines[0].startswith("  tbl_0 ")
    assert res["problem"] == 0


def test_total_sums_all_tables_not_only_listed():
    rows = [(f"tbl_{i}", 100 * MB, 1.0) for i in range(5)]  # 500MB 중 5개만 나열해도 합계는 전체
    rows.append(("tbl_x", 10 * MB, 1.0))
    res, lines, _ = go(rows)
    assert "합계 510.0MB" in lines[0]
    assert res["problem"] == 1


def test_sql_exception_type_only_and_rollback():
    res, lines, conn = go(exc=RuntimeError(FAKE_SECRET))
    assert res == {"ok": 0, "problem": 1, "problems": {"storage": ["점검 실패(RuntimeError)"]}}
    assert lines[0] == "storage: 점검 실패(RuntimeError)"
    assert conn.rollbacks >= 1
    text = "\n".join(lines)
    for bad in ("가짜사용자", "가짜비번", "가짜호스트", "가짜값문구", "postgres://"):
        assert bad not in text


def test_rollback_failure_message():
    res, lines, _ = go(exc=RuntimeError(FAKE_SECRET), rollback_exc=ValueError(FAKE_SECRET))
    assert "연결 복구 실패(ValueError)" in lines
    assert res["problems"]["storage"] == ["점검 실패(RuntimeError)"]
    assert "가짜" not in "\n".join(lines)


def test_naive_now_raises_before_sql():
    conn = FakeConn([])
    with pytest.raises(ValueError):
        sc.run(conn, now=datetime(2024, 1, 18, 3, 0), out=lambda *_: None)
    assert conn.sqls == [] and conn.rollbacks == 0


def test_sql_is_catalog_read_only():
    low = sc.STORAGE_SQL.lower()
    for word in ("insert", "update", "delete", "commit", "vacuum", "analyze"):
        assert word not in low
    assert "'public'" in low
    assert "pg_total_relation_size" in low
    assert re.search(r"relkind\s+in\s+\('r',\s*'m'\)", low)
    assert "'p'" not in low


def test_main_without_database_url(monkeypatch, capsys):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert sc.main([]) == 0
    assert capsys.readouterr().out.strip() == "DATABASE_URL 없음 → 점검 건너뜀"


@pytest.mark.parametrize("argv", [["--days", "0"], ["--days", "x"], ["--nope"]])
def test_main_arg_error(monkeypatch, capsys, argv):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(SystemExit) as ei:
        sc.main(argv)
    assert ei.value.code == 2
    o = capsys.readouterr()
    assert o.out == "" and o.err.strip() == sc.ARG_ERROR


def test_main_connect_failure(monkeypatch, capsys):
    import sys
    import types

    fake = types.ModuleType("psycopg")

    def connect(url):
        raise RuntimeError(FAKE_SECRET)
    fake.connect = connect
    monkeypatch.setenv("DATABASE_URL", "postgresql://가짜/가짜_db")
    monkeypatch.setitem(sys.modules, "psycopg", fake)
    assert sc.main([]) == 1
    out = capsys.readouterr().out
    assert out.strip() == "DB 연결 실패(RuntimeError)"


@pytest.mark.parametrize("total,code", [(MB, 0), (sc.LIMIT_BYTES, 1)])
def test_main_exit_code(monkeypatch, capsys, total, code):
    import sys
    import types

    fake = types.ModuleType("psycopg")
    conns = []

    class Conn(FakeConn):
        def close(self):
            self.closed = True

    def connect(url):
        c = Conn([("prices_daily", total, 1.0)])
        conns.append(c)
        return c
    fake.connect = connect
    monkeypatch.setenv("DATABASE_URL", "postgresql://가짜/가짜_db")
    monkeypatch.setitem(sys.modules, "psycopg", fake)
    assert sc.main([]) == code
    assert conns[0].closed
