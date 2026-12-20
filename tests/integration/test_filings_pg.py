"""실제 Postgres(CI 일회용 DB)에서 filings upsert 확인. TEST_DATABASE_URL 없으면 건너뜀."""
import os
from datetime import datetime, timezone

import pytest

URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL 없음")


@pytest.fixture
def conn():
    import psycopg
    c = psycopg.connect(URL)
    yield c
    c.rollback()
    c.close()


def test_filings_upsert_idempotent_and_timezone(conn):
    from quant.ingest.filings import KST, upsert_filings
    filed = datetime(2024, 1, 5, 23, 59, 59, tzinfo=KST)
    r = {"receipt_no": "TESTRCPT0001", "market": "KR", "code": "TEST01", "kind": "정기", "title": "합성 공시 A",
         "filed_at": filed, "source": "opendart"}
    assert upsert_filings(conn, [r]) == 1
    assert upsert_filings(conn, [dict(r, title="합성 공시 B")]) == 1
    with conn.cursor() as cur:
        cur.execute("select count(*), max(title), max(filed_at) from filings where receipt_no = 'TESTRCPT0001'")
        count, title, filed_at = cur.fetchone()
    assert (count, title) == (1, "합성 공시 B")
    assert filed_at.tzinfo is not None
    assert filed_at.astimezone(timezone.utc) == datetime(2024, 1, 5, 14, 59, 59, tzinfo=timezone.utc)
