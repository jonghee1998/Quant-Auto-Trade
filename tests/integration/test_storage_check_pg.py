"""실제 Postgres(CI 일회용 DB)에서 quant.ingest.storage_check를 마이그레이션된 public 표로 확인.

- 접속 가드는 test_checks_pg.py의 safe_connect_kwargs를 그대로 쓴다(로컬 _test DB만).
- DB 테스트는 TEST_DATABASE_URL이 없을 때만 건너뛴다.
- 아무것도 만들거나 쓰지 않는다: public 카탈로그(pg_class)의 표 이름·크기·추정 행 수만 읽는다(값 열 아님).
"""
import os
import re
from pathlib import Path

import pytest

from tests.integration.test_checks_pg import ProxyConn, safe_connect_kwargs

ROOT = Path(__file__).resolve().parents[2]
WRITE_WORDS = ("insert", "update", "delete", "commit", "vacuum", "analyze", "truncate", "create", "drop", "alter")


def migration_tables():
    names = set()
    for f in sorted((ROOT / "db" / "migrations").glob("*.sql")):
        names |= set(re.findall(r"create table if not exists (\w+)", f.read_text(encoding="utf-8"), re.I))
    return names


@pytest.fixture
def conn():
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL 없음")
    kwargs = safe_connect_kwargs(url, os.environ)
    if kwargs is None:
        pytest.fail("TEST_DATABASE_URL이 로컬 _test DB가 아님", pytrace=False)
    import psycopg
    c = psycopg.connect(**kwargs)
    try:
        assert c.autocommit is False
        yield c
        c.rollback()
    finally:
        c.close()


def assert_read_only(proxy):
    assert proxy.commits == 0
    for s in proxy.sqls:
        low = s.lower()
        for w in WRITE_WORDS:
            assert not re.search(rf"\b{w}\b", low), w


def test_default_limit_ok_and_migration_tables_present(conn):
    from quant.ingest import storage_check as sc

    proxy = ProxyConn(conn)
    rows = sc.fetch(proxy)
    names = [r[0] for r in rows]
    tables = migration_tables()
    assert "prices_daily" in tables and "prices_daily" in names
    assert tables <= set(names), tables - set(names)
    assert all(b >= 0 for _, b, _ in rows)
    lines: list[str] = []
    res = sc.run(proxy, out=lines.append)
    text = "\n".join(lines)
    assert res == {"ok": 1, "problem": 0, "problems": {"storage": []}}, text
    assert lines[0].startswith("storage: 합계 ") and "/ 무료 512MB 중 " in lines[0], text
    listed = [x.split()[0] for x in lines if x.startswith("  ")]
    assert 1 <= len(listed) <= sc.LIST_LIMIT and set(listed) <= set(names), text
    assert lines[-1] == "합계: 정상 1, 점검 0"
    assert_read_only(proxy)
    url = os.environ.get("TEST_DATABASE_URL")
    if url:
        assert url not in text


def test_limit_one_byte_is_problem(conn):
    from quant.ingest import storage_check as sc

    proxy = ProxyConn(conn)
    lines: list[str] = []
    res = sc.run(proxy, out=lines.append, limit_bytes=1)
    text = "\n".join(lines)
    assert res["problem"] == 1 and res["ok"] == 0, text
    probs = res["problems"]["storage"]
    assert len(probs) == 2 and probs[0].startswith("무료 한도의 80% 이상(") and probs[1].startswith("무료 한도 넘음("), text
    assert "점검 실패" not in text
    assert_read_only(proxy)
