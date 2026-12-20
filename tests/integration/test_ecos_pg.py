"""실제 Postgres(CI 일회용 DB)에서 ECOS 행의 macro_series upsert 확인. TEST_DATABASE_URL 없으면 건너뜀. 값은 합성."""
import os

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


def _rows(conn):
    with conn.cursor() as cur:
        cur.execute("select ref_date::text, release_date::text, value from macro_series "
                    "where series = 'KR_TEST_ECOS' order by release_date")
        return cur.fetchall()


def test_ecos_macro_upsert_idempotent_and_release_kept(conn):
    from quant.ingest import store
    from quant.ingest.ecos import SOURCE
    r = {"series": "KR_TEST_ECOS", "ref_date": "2024-01-02", "release_date": "2024-01-03", "value": 1.5,
         "source": SOURCE}
    store.upsert_macro(conn, [r])
    store.upsert_macro(conn, [r])
    assert _rows(conn) == [("2024-01-02", "2024-01-03", 1.5)]
    store.upsert_macro(conn, [dict(r, value=2.5)])
    assert _rows(conn) == [("2024-01-02", "2024-01-03", 2.5)]
    store.upsert_macro(conn, [dict(r, release_date="2024-01-04", value=3.5)])
    assert _rows(conn) == [("2024-01-02", "2024-01-03", 2.5), ("2024-01-02", "2024-01-04", 3.5)]
