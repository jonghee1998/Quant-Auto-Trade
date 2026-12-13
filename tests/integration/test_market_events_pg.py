"""실제 Postgres(CI db 작업의 빈 테스트 DB)에서 주요 사건 저장(run.save_events). TEST_DATABASE_URL 없으면 건너뜀. 가짜 값만."""
import json
import os

import pytest

URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL 없음")


@pytest.fixture
def conn():
    import psycopg
    c = psycopg.connect(URL)
    yield c
    with c.cursor() as cur:
        cur.execute("delete from market_events where date = '2020-02-03'")
    c.commit()
    c.close()


def _row(status, qids, title=None):
    src = [{"outlet": "가짜통신", "date": "2020-02-03", "title": "가짜 기사", "url": "https://example.com/a"}] if status == "found" else []
    return {"date": "2020-02-03", "grp": "us", "qids": qids, "status": status, "title": title, "what": title, "why": title,
            "sources": src, "win_from": "2020-01-31", "win_to": "2020-02-05"}


def test_save_events_upsert_retry_and_found_not_overwritten(conn):
    from quant.brief.run import save_events
    assert save_events(conn, [_row("none", ["spx"])], "2020-02-04") == 1
    save_events(conn, [_row("found", ["vix"], "가짜 사건")], "2020-02-11")      # 7일 뒤 다시 찾아 찾음
    wide = dict(_row("none", ["spx"]), win_from="2020-01-30", win_to="2020-02-20")   # 몇 주 급변으로 끝까지 다시 찾았지만 못 찾음
    save_events(conn, [wide], "2020-02-12")
    with conn.cursor() as cur:
        cur.execute("""select status, title, qids, tries, last_try::text, sources, win_from::text, win_to::text
                       from market_events where date = '2020-02-03' and grp = 'us'""")
        status, title, qids, tries, last, src, wf, wt = cur.fetchone()
    # 찾은 설명은 '못 찾음'으로 덮지 않는다. 찾아본 기간·횟수·날짜는 고쳐 다음 날 또 묻지 않게(2026-12-13 #531)
    assert (status, title, qids, tries, last) == ("found", "가짜 사건", ["spx", "vix"], 3, "2020-02-12")
    assert (wf, wt) == ("2020-01-30", "2020-02-20")
    assert src[0]["outlet"] == "가짜통신" and json.dumps(src)
