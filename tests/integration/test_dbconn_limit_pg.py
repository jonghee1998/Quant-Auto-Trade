"""실제 Postgres(CI 일회용 DB)에서 dbconn.limited의 문장 제한(set local)이 지금 트랜잭션에만 걸리는지 확인. 표를 읽거나 쓰지 않는다.

TEST_DATABASE_URL이 없으면 건너뛰고, 로컬 _test DB가 아니면 실패로 끝난다(접속 가드는 test_checks_pg.py의 것을 쓴다).
"""
import os

import pytest

from quant import dbconn
from tests.integration.test_checks_pg import safe_connect_kwargs


@pytest.fixture
def url():
    raw = os.environ.get("TEST_DATABASE_URL")
    if not raw:
        pytest.skip("TEST_DATABASE_URL 없음")
    kwargs = safe_connect_kwargs(raw, os.environ)
    if kwargs is None:
        pytest.fail("TEST_DATABASE_URL이 로컬 _test DB가 아님", pytrace=False)
    from psycopg.conninfo import make_conninfo
    return make_conninfo(**kwargs)


def _limit_ms(conn) -> int:
    with conn.cursor() as cur:
        cur.execute("select setting from pg_settings where name = 'statement_timeout'")
        return int(cur.fetchone()[0])


def test_limit_lasts_until_commit(url):
    plain = dbconn.connect(url)
    try:
        default = _limit_ms(plain)
    finally:
        plain.close()
    assert default != 60000                                       # 기본값과 같으면 아래가 아무것도 확인하지 못한다
    conn = dbconn.connect(url, connector=dbconn.limited)
    try:
        assert conn.autocommit is False and _limit_ms(conn) == 60000
        conn.commit()
        assert _limit_ms(conn) == default                         # set local은 커밋과 함께 풀린다
        dbconn.limit_statement(conn)
        assert _limit_ms(conn) == 60000
        conn.rollback()
        assert _limit_ms(conn) == default
    finally:
        conn.close()
