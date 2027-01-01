"""실제 Postgres(CI db 작업의 빈 테스트 DB)에서 미국 수정계수 이어 고치기 확인. TEST_DATABASE_URL 없으면 건너뜀.

- run()이 commit하므로 다른 통합 테스트와 겹치지 않는 코드 TESTADJ만 쓰고, 끝날 때(실패해도) 그 줄을 지운다.
- 종가·사건은 모두 합성이고 인터넷에 접속하지 않는다(가짜 Tiingo).
"""
import json
import math
import os
import threading
from datetime import date, timedelta

import pytest

from quant.market_calendar import us_sessions
from tests.integration.test_checks_pg import safe_connect_kwargs

URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL 없음")

CODE = "TESTADJ"
ENV = {"TIINGO_TOKEN": "FAKE"}
FIRST = date(2030, 5, 6)   # 긴 백필을 돌린 날
LAST = date(2030, 6, 20)
DIV1, SPLIT, DIV2 = date(2030, 5, 14), date(2030, 5, 28), date(2030, 6, 17)  # 배당락·분할일
EVENTS = {DIV1: 0.99, SPLIT: 0.25, DIV2: 0.985}  # 그 전 날들의 수정 종가에 곱하는 배수
PAUSE = (date(2030, 5, 21), date(2030, 6, 1))  # 12일 쉼(분할이 이 안에 있음)


class FakeTiingo:
    """그날(endDate)까지 일어난 사건만 adjClose에 반영하는 가짜 서버. drop: 응답에서 뺄 날짜, only_after: 그 뒤 날만 준다."""
    def __init__(self, events=EVENTS):
        self.events, self.tickers, self.drop, self.only_after = events, [], set(), None

    @staticmethod
    def close(d):
        raw = 200 + 10 * math.sin(d.toordinal() / 7)
        return raw / 4 if d >= SPLIT else raw

    def adj_close(self, d, asof):
        return self.close(d) * math.prod(m for e, m in self.events.items() if d < e <= asof)

    def __call__(self, url, params=None, headers=None):
        from quant.ingest.http import Response
        self.tickers.append(url.split("/")[-2])
        asof = date.fromisoformat(params["endDate"])
        days = [d for d in us_sessions(date.fromisoformat(params["startDate"]), asof)
                if d not in self.drop and (self.only_after is None or d > self.only_after)]
        return Response(200, json.dumps([{"date": f"{d}T00:00:00.000Z", "close": self.close(d),
                                          "adjClose": self.adj_close(d, asof)} for d in days]))


def _connect(**kw):
    """commit하고 지우는 테스트라 로컬 _test DB가 아니면 접속하지 않는다."""
    import psycopg
    kwargs = safe_connect_kwargs(URL, os.environ)
    if kwargs is None:
        pytest.fail("TEST_DATABASE_URL이 로컬 _test DB가 아님", pytrace=False)
    return psycopg.connect(**kwargs, **kw)


def _wipe(c):
    c.rollback()
    with c.cursor() as cur:
        cur.execute("delete from prices_daily where instrument_id in (select id from instruments where code = %s)", (CODE,))
        cur.execute("delete from instruments where code = %s", (CODE,))
        cur.execute("delete from ingest_runs where dataset = %s", (CODE,))
    c.commit()


@pytest.fixture
def conn():
    c = _connect()
    try:
        _wipe(c)
        yield c
    finally:
        _wipe(c)
        c.close()


@pytest.fixture(autouse=True)
def only_testadj(monkeypatch):
    from quant.ingest import universe as U
    monkeypatch.setattr(U, "US_HISTORY", [])  # days >= 365이면 plan()이 넣는 실제 펀드 코드
    monkeypatch.setattr(U, "US_ETFS", [CODE])
    monkeypatch.setattr(U, "US_STOCKS", [])
    monkeypatch.setattr(U, "LEDGER_ONLY", [])


def _collect(conn, fetch, day, days=5):
    from quant.ingest.run import run
    out = []
    s = run(ENV, fetch, conn, today=day, days=days, out=out.append, sources={"tiingo"})
    return s, out


def _ok(conn, fetch, day, days=5):
    s, out = _collect(conn, fetch, day, days)
    assert (s["ok"], s["failed"]) == (1, 0), out
    return out


def _stored(conn):
    with conn.cursor() as cur:
        cur.execute("""select p.date, p.close, p.adj_factor from prices_daily p join instruments i on i.id = p.instrument_id
                       where i.market = 'US' and i.code = %s order by p.date""", (CODE,))
        return cur.fetchall()


def _other_codes(conn):
    with conn.cursor() as cur:
        cur.execute("""select i.market, i.code, count(p.date) from instruments i left join prices_daily p on p.instrument_id = i.id
                       where i.code <> %s group by 1, 2 order by 1, 2""", (CODE,))
        return cur.fetchall()


def _last_status(conn):
    with conn.cursor() as cur:
        cur.execute("select status, error from ingest_runs where dataset = %s order by id desc limit 1", (CODE,))
        return cur.fetchone()


def _assert_truth(conn, fake, asof, start=FIRST - timedelta(days=400)):
    rows = _stored(conn)
    assert [d for d, _, _ in rows] == us_sessions(start, asof)  # 빠진 날 없음
    for d, close, f in rows:
        assert close * f == pytest.approx(fake.adj_close(d, asof), rel=1e-9), d


def test_daily_runs_match_truth_through_events_and_gap(conn):
    fake, others = FakeTiingo(), _other_codes(conn)
    _ok(conn, fake, FIRST, days=400)
    _assert_truth(conn, fake, FIRST)
    fixed_on = []
    day = FIRST + timedelta(days=1)
    while day <= LAST:
        if not PAUSE[0] <= day <= PAUSE[1]:
            out = _ok(conn, fake, day)
            if any("수정계수 이어 고침" in o for o in out):
                fixed_on.append(day)
            _assert_truth(conn, fake, day)
        day += timedelta(days=1)
    assert (PAUSE[1] - PAUSE[0]).days + 1 == 12
    assert fixed_on == [DIV1, PAUSE[1] + timedelta(days=1), DIV2]  # 사건마다 한 번만
    before = _stored(conn)
    _ok(conn, fake, LAST)  # 같은 날 한 번 더: 두 번 곱하지 않는다
    assert _stored(conn) == before
    assert set(fake.tickers) == {CODE.lower()} and _other_codes(conn) == others


def test_already_misaligned_db_is_fixed_by_one_run(conn):
    from quant.ingest import sources as S, store
    fake = FakeTiingo()
    _ok(conn, fake, FIRST, days=400)
    day = FIRST + timedelta(days=1)
    stop = SPLIT + timedelta(days=10)
    while day <= stop:  # 옛 방식: 최근 5일 줄만 새 계수로 덮는다
        store.upsert_prices(conn, S.tiingo_daily(fake, CODE, day - timedelta(days=5), day, "FAKE"))
        conn.commit()
        day += timedelta(days=1)
    wrong = [d for d, close, f in _stored(conn) if abs(close * f / fake.adj_close(d, stop) - 1) > 1e-3]
    assert wrong and wrong[0] < SPLIT - timedelta(days=300)  # 정말 어긋난 상태에서 시작한다
    _ok(conn, fake, stop)
    _assert_truth(conn, fake, stop)


def test_save_error_changes_no_adj_factor(conn, monkeypatch):
    from quant.ingest import run as R, store
    fake = FakeTiingo()
    _ok(conn, fake, DIV1 - timedelta(days=1), days=400)
    before = _stored(conn)
    fixed = []

    def upsert_then_fail(c, rows):
        store.upsert_prices(c, rows)
        with c.cursor() as cur:  # 이 시점에는 옛 줄도 고쳐져 있다(같은 트랜잭션)
            cur.execute("""select count(*) from prices_daily p join instruments i on i.id = p.instrument_id
                           where i.code = %s and p.adj_factor < 1""", (CODE,))
            fixed.append(cur.fetchone()[0])
        raise RuntimeError("가짜 저장 오류")
    with monkeypatch.context() as m:
        m.setitem(R.SAVE, "prices", upsert_then_fail)
        s, _ = _collect(conn, fake, DIV1)
    assert s["failed"] == 1 and fixed == [len(before)]
    assert _stored(conn) == before and _last_status(conn)[0] == "failed"
    _ok(conn, fake, DIV1)  # 다음 실행은 처음부터 다시 맞춘다
    _assert_truth(conn, fake, DIV1, start=DIV1 - timedelta(days=401))


@pytest.mark.parametrize("case", ["no_overlap", "middle_day_missing", "last_stored_missing"])
def test_bad_responses_fail_and_store_nothing(conn, case):
    fake = FakeTiingo()
    last = DIV1 - timedelta(days=1)
    _ok(conn, fake, last, days=400)
    before = _stored(conn)
    if case == "no_overlap":
        fake.only_after = last
    else:
        fake.drop = {last if case == "last_stored_missing" else date(2030, 4, 17)}
    s, _ = _collect(conn, fake, DIV1)
    assert s["failed"] == 1 and s["ok"] == 0
    status, error = _last_status(conn)
    assert status == "failed" and ("겹치는 날이 없음" if case == "no_overlap" else "빠짐: 1일") in error
    assert _stored(conn) == before


def test_us_last_dates_ignores_kr_same_code(conn):
    from quant.ingest import store
    base = {"code": CODE, "close": 10.0, "source": "fake", "kind": "etf"}
    store.upsert_prices(conn, [{**base, "market": "US", "date": "2030-05-06"}, {**base, "market": "US", "date": "2030-05-07"},
                               {**base, "market": "KR", "date": "2030-05-09"}])
    assert store.us_last_dates(conn)[CODE] == date(2030, 5, 7)
    conn.rollback()


def test_concurrent_rescale_multiplies_once(conn):
    """뒤 실행이 앞 실행의 commit 전에 시작해도, 기다린 뒤 고쳐진 계수를 읽어 두 번 곱하지 않는다."""
    from quant.ingest import sources as S, store
    fake = FakeTiingo()
    _ok(conn, fake, DIV1 - timedelta(days=1), days=400)
    rows = S.tiingo_daily(fake, CODE, DIV1 - timedelta(days=60), DIV1, "FAKE", strict_adj=True)
    got = []
    with _connect() as second, _connect(autocommit=True) as watch:
        pid = second.info.backend_pid

        def work():
            got.append(store.rescale_us_adj(second, rows))
            store.upsert_prices(second, rows)
            second.commit()
        assert store.rescale_us_adj(conn, rows) > 0
        store.upsert_prices(conn, rows)
        t = threading.Thread(target=work)
        t.start()
        pause = threading.Event()
        try:
            for _ in range(500):  # 뒤 실행이 정말로 잠금에서 기다릴 때까지
                if watch.execute("select wait_event_type from pg_stat_activity where pid = %s", (pid,)).fetchone()[0] == "Lock":
                    break
                pause.wait(0.02)
            else:
                pytest.fail("뒤 실행이 잠금에서 기다리지 않음")
        finally:
            conn.commit()
            t.join(30)
    assert got == [0]
    _assert_truth(conn, fake, DIV1, start=DIV1 - timedelta(days=401))
