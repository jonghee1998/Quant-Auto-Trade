"""실제 Postgres(CI 일회용 DB)에서 ecos_check.load 확인. TEST_DATABASE_URL 없으면 건너뜀. 값은 합성."""
import os
from datetime import date, timedelta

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


def test_load_latest_release_and_days_window(conn):
    from quant.ingest import ecos_check, store
    today = date.today()
    recent, old = today - timedelta(days=5), today - timedelta(days=50)
    base = {"series": "KR_TEST_CHK", "source": "test"}
    store.upsert_macro(conn, [
        dict(base, ref_date=recent.isoformat(), release_date=(recent + timedelta(days=1)).isoformat(), value=1.5),
        dict(base, ref_date=recent.isoformat(), release_date=(recent + timedelta(days=3)).isoformat(), value=2.5),
        dict(base, ref_date=old.isoformat(), release_date=(old + timedelta(days=1)).isoformat(), value=9.5),
    ])
    got = ecos_check.load(conn, ["KR_TEST_CHK", "KR_TEST_CHK_NONE"], 30)
    assert got == {"KR_TEST_CHK": [(recent, 2.5)], "KR_TEST_CHK_NONE": []}
    got = ecos_check.load(conn, ["KR_TEST_CHK"], 60)
    assert got == {"KR_TEST_CHK": [(old, 9.5), (recent, 2.5)]}
