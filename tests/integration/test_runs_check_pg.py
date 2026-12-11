"""실제 Postgres(CI 일회용 DB)에서 quant.ingest.runs_check를 합성 ingest_runs 행으로 확인.

- 접속 가드는 test_checks_pg.py의 safe_connect_kwargs를 그대로 쓴다(로컬 _test DB만, PG 접속 환경변수가 있으면 거부).
- DB 테스트는 TEST_DATABASE_URL이 없을 때만 건너뛴다.
- 실제 public 표는 읽지도 쓰지도 않는다: 'create temp table ingest_runs (like public.ingest_runs including all)'로
  만든 임시 표(이름만 쓴 표가 pg_temp를 먼저 가리킨다)에 합성 행만 넣는다. 임시 표의 id 기본값은 public.ingest_runs의
  시퀀스를 그대로 가리키므로(db/migrations/0001_init.sql id bigserial) 모든 합성 행은 id를 직접 넣는다(9001부터) —
  id를 빼고 넣는 insert는 없다. 그래서 public 시퀀스도 건드리지 않는다.
- 준비 단계를 commit한 뒤 ProxyConn으로 감싸 run을 부른다(run의 첫 rollback이 준비 데이터를 지우지 않게).
- 소스 이름은 fake_src_*, 시각은 고정 합성 시각(2030-01-20T03:00Z = KST 2030-01-20 12:00)만 쓴다.
"""
import os
from datetime import datetime, timedelta, timezone

import pytest

from tests.integration.test_checks_pg import ProxyConn, safe_connect_kwargs

UTC = timezone.utc
NOW = datetime(2030, 1, 20, 3, 0, tzinfo=UTC)
DAYS = 7
SINCE_TS = NOW - timedelta(days=DAYS)
KNOWN = frozenset({"fake_src_a", "fake_src_b", "fake_src_c", "fake_src_old"})
FAKE_ERR = "가짜오류문구_TEST01"
FAKE_DS = "fake_ds_TEST01"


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
        with c.cursor() as cur:
            cur.execute("create temp table ingest_runs (like public.ingest_runs including all)")
        c.commit()
        with c.cursor() as cur:
            cur.execute("select n.nspname from pg_class k join pg_namespace n on n.oid = k.relnamespace "
                        "where k.oid = to_regclass('ingest_runs')")
            assert cur.fetchone()[0].startswith("pg_temp_")
            cur.execute("select count(*) from ingest_runs")
            assert cur.fetchone()[0] == 0
        c.commit()
        yield c
        c.rollback()
    finally:
        c.close()


class Rows:
    def __init__(self, conn):
        self.conn = conn
        self.next_id = 9001

    def add(self, source, started, status, finished="auto", rows=1, dataset=FAKE_DS, error=None):
        if finished == "auto":
            finished = None if status == "running" else started + timedelta(minutes=1)
        with self.conn.cursor() as cur:
            cur.execute("insert into ingest_runs (id, source, dataset, started_at, finished_at, rows, status, error) "
                        "values (%s, %s, %s, %s, %s, %s, %s, %s)",
                        (self.next_id, source, dataset, started, finished, rows, status, error))
        self.next_id += 1


def kst_day(n_back: int) -> datetime:
    """KST 2030-01-20에서 n일 전 09:00(= UTC 00:00)."""
    return datetime(2030, 1, 20, 0, 0, tzinfo=UTC) - timedelta(days=n_back)


def base_rows(conn):
    r = Rows(conn)
    for i in range(15):  # fake_src_a: 오늘 포함 15일 연속 success
        r.add("fake_src_a", kst_day(i), "success")
    r.add("fake_src_b", kst_day(1), "failed", error=FAKE_ERR)  # 어제 실패, 최근 활동 → 연속 끊김
    r.add("fake_src_old", kst_day(40), "success")  # 오래 멈춘 필수 소스(참고)
    r.add("fake_src_c", NOW - timedelta(hours=1), "running")  # running만 → 필수 아님
    r.add("fake_src_hidden", kst_day(0), "success")  # 허용 목록 밖
    r.add("fake_src_a", NOW - timedelta(hours=2), "success", finished=None, dataset="fake_ds_2")  # no_finish
    r.add("fake_src_c", NOW - timedelta(hours=6), "running")  # 정확히 6시간 → 멈춤 아님
    r.add("fake_src_c", NOW - timedelta(hours=6, seconds=1), "running")  # stale_recent
    r.add("fake_src_c", NOW - timedelta(days=8), "running")  # 구간 밖 → stale_all만
    r.add("fake_src_a", SINCE_TS, "success", dataset="fake_ds_edge")  # recent_done 포함
    r.add("fake_src_a", SINCE_TS - timedelta(seconds=1), "success", dataset="fake_ds_edge2")  # 미포함
    r.add("fake_src_a", NOW + timedelta(minutes=11), "success", dataset="fake_ds_future")  # future, 미포함
    conn.commit()
    return r.next_id - 9001


def snapshot(conn):
    # 텍스트 timestamptz 결과는 드라이버가 DateStyle에 따라 해석하므로 이진 형식으로 받는다(SQL, DMY 세션 대비)
    with conn.cursor(binary=True) as cur:
        cur.execute("select id, source, dataset, started_at, finished_at, rows, status, error "
                    "from ingest_runs order by id")
        rows = cur.fetchall()
    conn.rollback()
    return rows


def run_proxy(conn, **kw):
    from quant.ingest import runs_check as rc
    proxy = ProxyConn(conn)
    lines: list[str] = []
    res = rc.run(proxy, days=DAYS, now=NOW, out=lines.append, known_sources=KNOWN, **kw)
    return res, lines, proxy


EXPECTED_LINES = [
    "fake_src_a: 연속 15일(2주 달성)",
    "fake_src_b: 연속 0일",
    "(등록 밖 소스): 연속 1일",
    "fake_src_old: 연속 0일",
    "1단계 2주 연속: 미달(필수 4개 중 3개 부족)",
    "오래 멈춘 필수 소스 1개(참고)",
    "runs: 기록 이상 no_finish 1, future 1·최근 7일 완료 11건(실패 1건)·멈춘 running 전체 2건 → 점검: "
    "연속 끊김(소스 1개) · no_finish 1 · future 1 · 멈춘 running(최근 7일 1건)",
    "합계: 정상 0, 점검 1",
]
EXPECTED_PROBLEMS = ["연속 끊김(소스 1개)", "no_finish 1", "future 1", "멈춘 running(최근 7일 1건)"]


def assert_read_only(proxy):
    assert proxy.commits == 0
    for s in proxy.sqls:
        low = s.lower()
        for word in ("insert ", "update ", "delete ", "commit"):
            assert word not in low


def assert_clean(text):
    for bad in ("fake_src_hidden", FAKE_ERR, FAKE_DS, "fake_ds_", "postgresql://"):
        assert bad not in text
    url = os.environ.get("TEST_DATABASE_URL")
    if url:
        assert url not in text


def test_runs_check_counts(conn):
    from quant.ingest import runs_check as rc
    n = base_rows(conn)
    before = snapshot(conn)
    assert len(before) == n and [r[0] for r in before] == list(range(9001, 9001 + n))
    res, lines, proxy = run_proxy(conn)
    text = "\n".join(lines)
    assert "점검 실패" not in text, text
    assert lines == EXPECTED_LINES, text
    assert res == {"ok": 0, "problem": 1, "problems": {"runs": EXPECTED_PROBLEMS}}
    assert proxy.sqls[:2] == [rc.SNAPSHOT_SQL, rc.DATESTYLE_SQL]
    assert_read_only(proxy)
    assert_clean(text)
    assert snapshot(conn) == before


def test_health_sql_direct(conn):
    from quant.ingest import runs_check as rc
    base_rows(conn)
    with conn.cursor() as cur:
        cur.execute(rc.HEALTH_SQL, rc.time_params(NOW, DAYS))
        h = dict(zip(rc.HEALTH_COLUMNS, cur.fetchone()))
        cur.execute(rc.ACTIVE_SOURCES_SQL, {"since_ts": SINCE_TS, "now": NOW})
        active = sorted(r[0] for r in cur.fetchall())
    conn.rollback()
    assert h == {"no_finish": 1, "running_finished": 0, "bad_order": 0, "future": 1, "neg_rows": 0,
                 "stale_all": 2, "stale_recent": 1, "recent_done": 11, "recent_failed": 1}
    assert active == ["fake_src_a", "fake_src_b", "fake_src_hidden"]


def test_other_anomalies(conn):
    r = Rows(conn)
    for i in range(3):
        r.add("fake_src_a", kst_day(i), "success")
    r.add("fake_src_a", kst_day(0) + timedelta(hours=1), "success", rows=-1, dataset="fake_ds_neg")
    r.add("fake_src_a", kst_day(0) + timedelta(hours=1), "partial", dataset="fake_ds_order",
          finished=kst_day(0))
    r.add("fake_src_c", NOW - timedelta(minutes=5), "running", finished=NOW)
    conn.commit()
    res, lines, proxy = run_proxy(conn)
    assert res["problems"]["runs"] == ["running_finished 1", "bad_order 1", "neg_rows 1"]
    assert lines[0] == "fake_src_a: 연속 3일"
    assert_read_only(proxy)


def test_datestyle_sql_dmy_same_result(conn):
    base_rows(conn)
    res_iso, lines_iso, _ = run_proxy(conn)
    with conn.cursor() as cur:
        cur.execute("set datestyle to SQL, DMY")
    conn.commit()  # commit하지 않으면 run의 첫 rollback이 설정을 되돌린다
    with conn.cursor() as cur:
        cur.execute("show datestyle")
        assert cur.fetchone()[0] == "SQL, DMY"
        cur.execute("select '2030-01-02'::date::text")
        assert cur.fetchone()[0] != "2030-01-02"  # 이 세션의 date::text는 ISO가 아니다
    conn.rollback()
    before = snapshot(conn)
    res, lines, proxy = run_proxy(conn)
    assert lines == lines_iso and res == res_iso
    assert "판정 보류" not in "\n".join(lines)
    assert_read_only(proxy)
    with conn.cursor() as cur:
        cur.execute("show datestyle")
        assert cur.fetchone()[0] == "SQL, DMY"  # set local은 트랜잭션과 함께 사라졌다
    conn.rollback()
    assert snapshot(conn) == before


def test_phase1_done_and_empty(conn):
    res, lines, _ = run_proxy(conn)
    assert lines[0] == "1단계 2주 연속: 미달(완료 기록 없음)" and res["problem"] == 0
    r = Rows(conn)
    for i in range(14):
        r.add("fake_src_a", kst_day(i), "success")
    conn.commit()
    res, lines, _ = run_proxy(conn)
    assert lines[:2] == ["fake_src_a: 연속 14일(2주 달성)", "1단계 2주 연속: 달성(필수 1개)"]
    assert res["problem"] == 0
