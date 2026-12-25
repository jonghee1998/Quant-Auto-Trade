"""실제 Postgres(CI db 작업의 빈 테스트 DB)에서 상세 저장(detail.save)의 keep_events. TEST_DATABASE_URL 없으면 건너뜀. 가짜 값만."""
import json
import os
from datetime import date

import pytest

from quant import detail as DT

URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL 없음")

OLD_DAY, DAY, NEXT = date(2020, 2, 3), date(2020, 2, 4), date(2020, 2, 5)
FAV, NO_GROUP, PLAIN, INDICATOR, NEW, BAD = KEYS = [
    "US:FAKEFAV", "US:FAKENOGROUP", "KR:FAKEPLAIN", "Q:fakeq", "W:FAKENEW", "US:FAKEBAD"]
EVENTS = [{"date": "2020-01-15", "kind": "day", "change": -8.0}]


def delete(c):
    with c.cursor() as cur:
        cur.execute("delete from item_detail where key = any(%s)", (KEYS,))
    c.commit()


@pytest.fixture
def conn():
    import psycopg
    c = psycopg.connect(URL)
    try:
        delete(c)
        old = {FAV: {"chart": [["2020-02-03", 1]], "fund": {"per": 1}, "events": EVENTS, "group": FAV},
               NO_GROUP: {"chart": [], "events": EVENTS},
               PLAIN: {"chart": [["2020-02-03", 1]], "group": "남은값"},
               INDICATOR: {"chart": [], "events": EVENTS, "group": "us"},
               BAD: ["events"]}                                   # 객체가 아닌 옛 줄
        assert DT.save(c, old, OLD_DAY) == len(old)
        yield c
    finally:
        c.rollback()
        delete(c)
        c.close()


def new_values() -> dict:
    out = {k: {"chart": [["2020-02-04", 2]], "asOf": "2020-02-04"} for k in KEYS}
    out[INDICATOR].update(events=[], group="kr")
    return out


def rows(c) -> dict:
    with c.cursor() as cur:
        cur.execute("select key, to_char(date, 'YYYY-MM-DD'), data::text from item_detail where key = any(%s)", (KEYS,))
        got = {k: (d, json.loads(v)) for k, d, v in cur.fetchall()}
    c.rollback()
    return got


def test_keep_events_true_merges_only_old_stock_events(conn):
    new = new_values()
    want = {**new, FAV: {**new[FAV], "events": EVENTS, "group": FAV}, NO_GROUP: {**new[NO_GROUP], "events": EVENTS}}
    for day in (DAY, NEXT):                                       # 이틀 연속 못 읽어도 남는다
        assert DT.save(conn, new, day, keep_events=True) == len(KEYS)
        assert rows(conn) == {k: (day.isoformat(), v) for k, v in want.items()}


def test_keep_events_false_leaves_only_new_values(conn):
    new = new_values()
    assert DT.save(conn, new, DAY) == len(KEYS)
    assert rows(conn) == {k: (DAY.isoformat(), v) for k, v in new.items()}
