"""실제 Postgres(CI db 작업의 빈 테스트 DB)에서 store.runs_today·note_skipped 확인. TEST_DATABASE_URL 없으면 건너뜀.

commit하지 않고 끝에 rollback한다. 소스 이름은 fake_skip_*, 시각은 과거 합성 시각(2020년)만 쓴다.
"""
import os
from datetime import datetime, timedelta, timezone

import pytest

from quant.ingest import runs_check, store

URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL 없음")
UTC = timezone.utc
MIDNIGHT = datetime(2020, 1, 14, 15, 0, tzinfo=UTC)  # KST 2020-01-15 00:00
SEC = timedelta(seconds=1)


@pytest.fixture
def conn():
    import psycopg
    c = psycopg.connect(URL)
    yield c
    c.rollback()
    c.close()


def add(conn, dataset, at, status, source="fake_skip_a"):
    with conn.cursor() as cur:
        cur.execute("insert into ingest_runs (source, dataset, started_at, finished_at, rows, status) values (%s, %s, %s, %s, 0, %s)",
                    (source, dataset, at, None if status == "running" else at + SEC, status))


def today(conn, at):
    return {k: v for k, v in store.runs_today(conn, at).items() if k[0].startswith("fake_skip_")}


def test_runs_today_kst_day_running_and_latest(conn):
    add(conn, "TEST01", MIDNIGHT - SEC, "failed")  # KST 1/14 23:59:59
    add(conn, "TEST02", MIDNIGHT, "partial")  # KST 1/15 00:00
    add(conn, "TEST03", MIDNIGHT + timedelta(hours=24) - SEC, "success")  # KST 1/15 23:59:59
    add(conn, "TEST04", MIDNIGHT + timedelta(hours=24), "success")  # KST 1/16
    add(conn, "TEST05", MIDNIGHT + 5 * SEC, "running")
    add(conn, "TEST06", MIDNIGHT + 9 * SEC, "success")  # 늦게 시작한 것을 먼저 넣어 id 순서와 엇갈리게
    add(conn, "TEST06", MIDNIGHT + 3 * SEC, "failed")
    add(conn, "TEST06", MIDNIGHT + 12 * SEC, "running")  # 더 늦어도 running은 뺀다
    add(conn, "TEST07", MIDNIGHT + SEC, "failed")  # started_at이 같으면 나중에 넣은 것(id)
    add(conn, "TEST07", MIDNIGHT + SEC, "success")
    add(conn, "TEST02", MIDNIGHT, "failed", source="fake_skip_b")  # 다른 소스의 같은 dataset
    day = {("fake_skip_a", "TEST02"): "partial", ("fake_skip_a", "TEST03"): "success", ("fake_skip_a", "TEST06"): "success",
           ("fake_skip_a", "TEST07"): "success", ("fake_skip_b", "TEST02"): "failed"}
    assert today(conn, MIDNIGHT) == day
    assert today(conn, MIDNIGHT + timedelta(hours=24) - SEC) == day
    kst = timezone(timedelta(hours=9))
    assert today(conn, datetime(2020, 1, 15, 12, 0, tzinfo=kst)) == day  # 다른 시간대로 적은 같은 날
    assert today(conn, MIDNIGHT - SEC) == {("fake_skip_a", "TEST01"): "failed"}


def statuses(conn, day="2020-01-15"):
    with conn.cursor() as cur:
        cur.execute(runs_check.DATESTYLE_SQL)
        cur.execute(runs_check.STREAK_DAYS_SQL, {"since": day, "today": day})
        [got] = [list(s) for source, d, s in cur.fetchall() if source == "fake_skip_a" and d == day]
    return sorted(got)


def test_note_skipped_failed_then_success_flips_day(conn):
    at = MIDNIGHT + timedelta(hours=14)
    add(conn, "TEST01", at + SEC, "success")
    store.note_skipped(conn, "fake_skip_a", at, 2)
    assert statuses(conn) == ["failed", "success"]
    later = at + timedelta(hours=3)
    store.note_skipped(conn, "fake_skip_a", later, 0)
    assert statuses(conn) == ["success", "success"]
    assert today(conn, at)[("fake_skip_a", store.SKIP_DATASET)] == "success"
    store.note_skipped(conn, "fake_skip_a", later + SEC, 1)  # 반대 순서: 성공 뒤 더 늦은 실패
    assert statuses(conn) == ["failed", "success"]
    with conn.cursor() as cur:
        cur.execute("select started_at, finished_at is not null and finished_at >= started_at, rows, status, error from ingest_runs "
                    "where source = 'fake_skip_a' and dataset = %s order by started_at", (store.SKIP_DATASET,))
        assert cur.fetchall() == [
            (at, True, 0, "failed", "시간 부족으로 2개 작업을 시작하지 못함"), (later, True, 0, "success", None),
            (later + SEC, True, 0, "failed", "시간 부족으로 1개 작업을 시작하지 못함")]
