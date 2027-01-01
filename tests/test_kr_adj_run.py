"""매일 수집의 한국 수정계수 다시 계산·기준가 점검·급변 날 다시 받기(run()). 가짜 연결·가짜 fetch만 쓴다(인터넷·DB 없음).

ingest_runs 기록은 실제 store.start_run·finish_run을 쓰고, 가짜 연결이 commit한 것만 table에 남긴다(rollback하면 사라짐)."""
import json
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from quant.ingest import run as R
from quant.ingest import sources as S
from quant.ingest import store
from quant.ingest.http import Response
from quant.kr_calendar import is_kr_session

TODAY = date(2026, 6, 17)  # 수요일
NOW = datetime(2026, 6, 17, 5, 37, tzinfo=timezone.utc)
ENV = {"DATA_GO_KR_KEY": "FAKE"}
SRC = {"data.go.kr"}
ADJ = "한국 수정계수"
BROKEN = "날짜 이음이 끊긴 날이 있음(달력·수집 확인 필요)"
NO_BASE = "기준가를 못 읽은 종목이 절반을 넘음(응답 칸이 바뀌었을 수 있음)"
SECRET = "SECRETTEXTXYZ"
OLD1, OLD2 = ("stock", date(2026, 3, 11)), ("etf", date(2026, 3, 10))  # 빈 날 채우기(30일)보다 오래된 급변 날
YESTERDAY = TODAY - timedelta(days=1)
ZERO = dict.fromkeys(("events", "events_stock", "events_etf", "rows", "unlinked", "odd", "broken", "no_base"), 0)


class QueryCanceled(Exception):
    """psycopg의 시간 초과 예외와 이름만 같은 가짜."""


class Conn:
    def __init__(self, table, name="c1"):
        self.table, self.name, self.closed = table, name, False
        self.pending, self.rollbacks = [], 0

    def _alive(self):
        if self.closed:
            raise RuntimeError("the connection is closed")

    def commit(self):
        self._alive()
        self.table += self.pending
        self.pending = []

    def rollback(self):
        self._alive()
        self.rollbacks += 1
        self.pending = []

    def close(self):
        self.closed = True

    def cursor(self):
        self._alive()
        conn = self

        class Cur:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def execute(self, sql, params=()):
                if sql.startswith("insert into ingest_runs"):
                    conn.pending.append({"source": params[0], "dataset": params[1], "status": "running"})
                elif sql.startswith("update ingest_runs"):
                    conn.pending[params[4] - 1].update(status=params[1], rows=params[2], error=params[3])
                else:
                    raise AssertionError("모르는 SQL")

            def fetchone(self):
                return (len(conn.pending),)
        return Cur()


@pytest.fixture
def h(monkeypatch):
    s = SimpleNamespace(table=[], log=[], asked=[], items={}, default=1, adj=dict(ZERO), adj_error=None, suspects=[],
                        suspect_args=[], have=set(), saved=[], notes=[])

    def refresh(c):
        s.log.append(("refresh", c.name))
        if s.adj_error:
            s.adj_error(c)
        return dict(s.adj)

    def suspect(c, *a):
        s.suspect_args.append(a)
        return list(s.suspects)

    def save(c, rows):
        s.log.append(("save", c.name))
        s.saved.extend(rows)
        return len(rows)
    monkeypatch.setattr(store, "kr_done", lambda c, since: set(s.have))
    monkeypatch.setattr(store, "runs_today", lambda c, at: {})
    monkeypatch.setattr(store, "note_skipped", lambda c, source, at, left: s.log.append(("note", c.name)) or s.notes.append((source, left)))
    monkeypatch.setattr(store, "refresh_kr_adj", refresh)
    monkeypatch.setattr(store, "kr_suspect_days", suspect)
    monkeypatch.setitem(R.SAVE, "prices", save)
    monkeypatch.setattr(S, "kr_index", lambda f, code, *a: s.asked.append(("index", code)) or [
        {"market": "KR", "code": code, "kind": "index", "date": "2026-06-16", "close": 100.0, "source": "data.go.kr"}])
    s.conn = Conn(s.table)
    s.fill = lambda: s.have.update((k, str(d)) for k, d in R.kr_gaps(TODAY, 5, set()))  # 빈 날이 없는 상태로
    return s


def items(n, no_base=0):
    """종목 n개. 앞의 no_base개는 전일 대비·등락률이 없어 기준가를 모른다."""
    return [{"srtnCd": f"TEST{i:03d}", "itmsNm": "가짜종목A", "clpr": "1010", "lstgStCnt": "5",
             **({} if i < no_base else {"vs": "10", "fltRt": "1.00"})} for i in range(n)]


def fetch_for(h):
    """h.items[(kind, 날짜)]가 있으면 그 응답(None이면 404), 없으면 거래일은 h.default개·휴장일은 0건 응답."""
    def fetch(url, params=None, headers=None):
        kind = next(k for k, u in S.KR_ENDPOINTS.items() if u == url)
        d = datetime.strptime(params["basDt"], "%Y%m%d").date()
        h.asked.append((kind, d))
        got = h.items.get((kind, d), items(h.default if is_kr_session(d) else 0))
        if got is None:
            return Response(404, "")
        got = [{"basDt": params["basDt"], **it} for it in got]
        return Response(200, json.dumps({"response": {"body": {"totalCount": len(got), "items": {"item": got}}}}))
    return fetch


def go(h, env=ENV, sources=SRC, conn="h", days=5, budget=None, **kw):
    out = []
    s = R.run(env, fetch_for(h), h.conn if conn == "h" else conn, today=TODAY, now=NOW, out=out.append, sources=sources,
              days=days, budget_s=budget, clock=lambda: float(len(h.asked)), **kw)
    return s, out


def recorded(h, dataset=ADJ):
    return [(r["status"], r["rows"], r["error"]) for r in h.table if r["source"] == "data.go.kr" and r["dataset"] == dataset]


def refreshes(h):
    return [x for x in h.log if x[0] == "refresh"]


def daily(days=5):
    return [(k, TODAY - timedelta(days=n)) for n in range(1, days + 1) if (TODAY - timedelta(days=n)).weekday() < 5
            for k in ("stock", "etf")]


def price_asks(h):
    return [x for x in h.asked if x[0] != "index"]


# ---------------------------------------------------------------- ① 수정계수 다시 계산
def test_refresh_runs_once_after_all_saves(h):
    h.adj.update(events=3, events_stock=2, events_etf=1, rows=7, unlinked=4, odd=5, no_base=6)
    s, out = go(h)
    saves = [x for x in h.log if x[0] == "save"]
    assert len(saves) > len(daily()) and h.log == saves + [("refresh", "c1")]
    assert recorded(h) == [("success", 7, None)]
    assert s["ok"] == len(h.asked) and s["rows"] == len(h.saved) and s["failed"] == s["issues"] == 0  # 계산은 건수를 바꾸지 않는다
    [line] = [o for o in out if ADJ in o]
    assert line == "data.go.kr 한국 수정계수: 사건 3건(주식 2·ETF 1) · 고친 줄 7 · 이음 모름 4 · 범위 밖 5 · 이음 끊김 0 · 기준가 없음 6"
    assert out[-1].startswith("합계:")


def test_no_refresh_without_saved_stock_or_etf_rows(h):
    h.default = 0
    go(h)
    assert [x[0] for x in h.log] == ["save"] * len(S.KR_INDEXES)  # 지수만 저장됨
    assert recorded(h) == []


def test_no_refresh_when_every_price_job_fails(h):
    h.fill()
    h.items = {x: None for x in daily()}
    s, _ = go(h)
    assert s["failed"] == len(daily()) and refreshes(h) == [] and recorded(h) == []


@pytest.mark.parametrize("kind", ["stock", "etf"])
def test_one_saved_kind_is_enough_to_refresh(h, kind):
    h.default = 0
    h.items = {(kind, YESTERDAY): items(1)}
    go(h)
    assert len(refreshes(h)) == 1


@pytest.mark.parametrize("env,sources,has_conn", [
    (ENV, SRC, False), ({**ENV, "FRED_API_KEY": "FAKE"}, {"fred"}, True), ({}, SRC, True)], ids=["no_conn", "fred_only", "no_key"])
def test_not_called_without_conn_key_or_source(h, monkeypatch, env, sources, has_conn):
    monkeypatch.setattr(S, "fred_series", lambda *a, **k: [])
    go(h, env=env, sources=sources, conn="h" if has_conn else None)
    assert refreshes(h) == [] and h.suspect_args == [] and recorded(h) == []


def test_refresh_runs_even_when_budget_cut(h):
    s, _ = go(h, budget=len(S.KR_INDEXES) + 0.5)
    assert s["skipped"] > 0 and any(x[0] != "index" for x in h.asked)
    assert [x[0] for x in h.log[-2:]] == ["refresh", "note"] and len(refreshes(h)) == 1
    assert recorded(h) == [("success", 0, None)]


@pytest.mark.parametrize("error", [RuntimeError, QueryCanceled])
def test_refresh_error_is_recorded_by_type_name_only(h, error):
    def boom(c):
        raise error(f"가짜 오류 {SECRET} TEST000")
    h.adj_error = boom
    s, out = go(h, budget=len(S.KR_INDEXES) + 0.5)
    assert recorded(h) == [("failed", 0, error.__name__)]  # 시작 줄은 rollback으로 사라지고 실패 한 줄만
    assert h.conn.rollbacks == 1 and len(refreshes(h)) == 1
    assert s["failed"] == 1 and h.notes and out[-1].startswith("합계:") and "실패 1," in out[-1]
    assert [o for o in out if ADJ in o] == [f"data.go.kr 한국 수정계수: 실패 {error.__name__}"]
    assert SECRET not in "".join(out) and "TEST000" not in "".join(out)
    assert any(r["dataset"].startswith("stock:") and r["status"] == "success" for r in h.table)  # 저장된 시세는 그대로


def test_refresh_reconnects_and_leaves_one_success(h):
    def drop(c):
        if c.name == "c1":
            c.closed = True
            raise RuntimeError("가짜 끊김")
    h.adj_error = drop
    s, out = go(h, reconnect=lambda: Conn(h.table, "c2"))
    assert refreshes(h) == [("refresh", "c1"), ("refresh", "c2")]
    assert recorded(h) == [("success", 0, None)] and s["failed"] == 0
    assert sum(ADJ in o for o in out) == 1


def test_refresh_failure_is_committed_without_skip_note(h):
    def boom(c):
        raise QueryCanceled(SECRET)
    h.adj_error = boom
    s, _ = go(h)  # 예산이 없어 뒤따르는 commit(시간 부족 표시)이 없다
    assert h.notes == [] and h.log[-1] == ("refresh", "c1")
    assert recorded(h) == [("failed", 0, "QueryCanceled")] and s["failed"] == 1


def test_refresh_lost_twice_is_recorded_on_third_connection(h):
    def drop(c):
        c.closed = True
        raise RuntimeError("가짜 끊김")
    h.adj_error = drop
    fresh = [Conn(h.table, "c2"), Conn(h.table, "c3")]
    s, out = go(h, reconnect=lambda: fresh.pop(0))
    assert refreshes(h) == [("refresh", "c1"), ("refresh", "c2")] and fresh == []
    assert recorded(h) == [("failed", 0, "RuntimeError")]
    assert s["failed"] == 1 and out[-1].startswith("합계:")


@pytest.mark.parametrize("broken,want", [(1, ("partial", 2, BROKEN)), (0, ("success", 2, None))])
def test_broken_links_make_partial(h, broken, want):
    h.adj.update(broken=broken, rows=2, no_base=9)
    s, out = go(h)
    assert recorded(h) == [want] and s["failed"] == s["issues"] == 0
    [line] = [o for o in out if ADJ in o]
    assert line.endswith(f"이음 끊김 {broken} · 기준가 없음 9")


# ---------------------------------------------------------------- ② 기준가를 못 읽는 응답
@pytest.mark.parametrize("kind", ["stock", "etf"])
@pytest.mark.parametrize("n,no_base,want", [(100, 51, "partial"), (100, 50, "success"), (99, 99, "success"), (101, 51, "partial")])
def test_unreadable_base_price_threshold(h, kind, n, no_base, want):
    h.items = {(kind, YESTERDAY): items(n, no_base)}
    s, _ = go(h)
    assert recorded(h, f"{kind}:{YESTERDAY}") == [(want, n, NO_BASE if want == "partial" else None)]
    assert s["issues"] == (want == "partial")


def test_base_price_issue_survives_issue_cut(h):
    rows = items(100, 60)
    h.items = {("stock", YESTERDAY): rows + rows[:25]}  # 중복 점검 25개
    go(h)
    [(status, _, error)] = recorded(h, f"stock:{YESTERDAY}")
    assert status == "partial" and error.startswith(NO_BASE + "; 중복") and len(error) == 500


def test_base_price_check_is_only_for_stock_and_etf(h, monkeypatch):
    row = {"market": "KR", "kind": "index", "date": "2026-06-16", "close": 100.0, "source": "data.go.kr"}
    monkeypatch.setattr(S, "kr_index", lambda f, code, *a: [{**row, "code": f"TEST{i:03d}"} for i in range(120)])
    go(h)
    assert recorded(h, "index:KOSPI") == [("success", 120, None)]


# ---------------------------------------------------------------- ④ 급변 날 다시 받기
@pytest.mark.parametrize("budget", [None, 10_000])
def test_suspects_run_after_daily_and_gaps_without_shares(h, budget):
    h.suspects = [OLD1, OLD2]
    _, out = go(h, budget=budget)
    want = daily() + R.kr_gaps(TODAY, 5, set()) + [OLD1, OLD2]
    got = price_asks(h)
    # 4개씩 동시에 받으므로 한 묶음 안의 순서는 정해지지 않는다 → 기록(저장 순서)으로 확인
    assert [r["dataset"] for r in h.table if r["dataset"].startswith(("stock:", "etf:"))] == [f"{k}:{d}" for k, d in want]
    assert sorted(got) == sorted(want)
    fixed = [r for r in h.saved if (r["kind"], r["date"]) in {(k, str(d)) for k, d in (OLD1, OLD2)}]
    assert len(fixed) == 2 and all("shares" not in r for r in fixed)
    assert any("shares" in r for r in h.saved if r["date"] == str(YESTERDAY))
    assert "data.go.kr: 기준가 없이 급변한 날 2개(종류·날짜)를 다시 받음" in out
    assert h.log[-1] == ("refresh", "c1")


def test_no_suspects_means_no_log(h):
    _, out = go(h)
    assert len(h.suspect_args) == 1 and not any("급변" in o for o in out)


def test_suspect_already_in_gaps_is_asked_once(h):
    dup = R.kr_gaps(TODAY, 5, set())[0]
    h.suspects = [dup, OLD1]
    _, out = go(h)
    assert price_asks(h).count(dup) == 1 and price_asks(h).count(OLD1) == 1
    assert "data.go.kr: 기준가 없이 급변한 날 1개(종류·날짜)를 다시 받음" in out


def test_cut_suspect_jobs_are_not_noted(h):
    h.fill()
    h.suspects = [("stock", date(2026, 3, d)) for d in (13, 12, 11, 10)]
    planned = len(S.KR_INDEXES) + len(daily())
    s, out = go(h, budget=planned - 0.5)
    assert s["skipped"] == planned + 4 - len(h.asked) > 0 and set(daily()) <= set(price_asks(h))
    assert h.notes == [] and not any("::warning" in o for o in out)


@pytest.mark.parametrize("rollback_fails", [False, True])
def test_suspect_query_error_warns_and_daily_share_continues(h, monkeypatch, rollback_fails):
    def boom(c, *a):
        c.pending.append("끝나지 않은 일")
        raise QueryCanceled(f"가짜 {SECRET}")
    monkeypatch.setattr(store, "kr_suspect_days", boom)
    if rollback_fails:
        plain = h.conn.rollback

        def bad_rollback():
            plain()
            raise RuntimeError(SECRET)
        h.conn.rollback = bad_rollback
    s, out = go(h)
    assert [o for o in out if "::warning" in o] == ["::warning title=급변 날 조회 실패::QueryCanceled"]
    assert not any("급변한 날" in o or SECRET in o for o in out)
    assert h.conn.rollbacks == 1 and "끝나지 않은 일" not in h.table
    assert sorted(price_asks(h)) == sorted(daily() + R.kr_gaps(TODAY, 5, set()))
    assert s["failed"] == 0 and recorded(h) == [("success", 0, None)]


def test_suspect_query_losing_connection_reconnects_before_next_queries(h, monkeypatch):
    def drop(c, *a):
        c.closed = True
        raise RuntimeError("가짜 끊김")
    read = []

    def query(name, value):
        def fn(c, *a):
            c.cursor()  # 닫힌 연결이면 예외
            read.append((name, c.name))
            return value
        return fn
    monkeypatch.setattr(store, "kr_suspect_days", drop)
    monkeypatch.setattr(store, "kr_top_stocks", query("kr_top", []))
    monkeypatch.setattr(store, "us_last_dates", query("us_last", {}))
    monkeypatch.setattr(R.U, "US_ETFS", [])
    monkeypatch.setattr(R.U, "LEDGER_ONLY", [])
    monkeypatch.setattr(R.U, "US_STOCKS", [])
    s, out = go(h, env={**ENV, "OPENDART_KEY": "FAKE", "TIINGO_TOKEN": "FAKE"}, sources={"data.go.kr", "opendart", "tiingo"},
                reconnect=lambda: Conn(h.table, "c2"))
    assert read == [("kr_top", "c2"), ("us_last", "c2")]
    assert [o for o in out if "::warning" in o] == ["::warning title=급변 날 조회 실패::RuntimeError"]
    assert sum("다시 연결함(1번째)" in o for o in out) == 1 and any(o.startswith("DB 다시 연결: 1번") for o in out)
    assert sorted(price_asks(h)) == sorted(daily() + R.kr_gaps(TODAY, 5, set()))
    assert s["failed"] == 0 and {x[1] for x in h.log} == {"c2"} and recorded(h) == [("success", 0, None)]


def test_suspect_query_window_and_long_days(h):
    h.fill()
    go(h)
    assert R.KR_FIX_PER_RUN == 4
    assert h.suspect_args == [(TODAY - timedelta(days=400), TODAY - timedelta(days=5), 4)]
    h.suspect_args.clear()
    h.default = 0
    go(h, days=399)
    assert h.suspect_args == [(TODAY - timedelta(days=400), TODAY - timedelta(days=399), 4)]
    h.suspect_args.clear()
    go(h, days=400)
    assert h.suspect_args == []


# ---------------------------------------------------------------- ③ store.kr_suspect_days (조건은 tests/integration/test_kr_suspect_pg.py)
class SqlConn:
    """execute한 SQL을 적고, fetchall마다 results를 차례로 돌려준다. commit이 없어 부르면 실패한다."""
    def __init__(self, *results):
        self.results, self.calls = list(results), []

    def cursor(self):
        conn = self

        class Cur:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def execute(self, sql, params=()):
                conn.calls.append((" ".join(sql.split()), params))

            def fetchall(self):
                return conn.results.pop(0)
        return Cur()


SINCE, BEFORE = date(2026, 3, 10), date(2026, 3, 13)


def test_kr_suspect_days_empty_db_restores_timeout():
    c = SqlConn([], [])
    assert store.kr_suspect_days(c, SINCE, BEFORE, 4) == []
    assert c.calls[0][0] == "set local statement_timeout = '60s'"
    assert c.calls[-1][0] == "set local statement_timeout to default"


def test_kr_suspect_days_asks_only_linked_days_without_base():
    days = [date(2026, 3, d) for d in (9, 10, 11, 12)]
    c = SqlConn([("etf", days[0], 0), ("etf", days[2], 0),                    # 3/10이 빠져 이어지지 않음
                 ("stock", date(2026, 3, 6), 0),                              # 3/9는 since 전이라 앞 날로만 쓴다
                 ("stock", days[0], 0), ("stock", days[1], 0), ("stock", days[2], 1), ("stock", days[3], 0)],
                [("stock", days[3])])
    assert store.kr_suspect_days(c, SINCE, BEFORE, 4) == [("stock", days[3])]
    assert c.calls[1][1] == (date(2026, 2, 8), BEFORE, 100)  # 앞 거래일을 찾으려고 since보다 30일 앞부터 읽는다
    params = c.calls[2][1]
    assert (params["kinds"], params["prevs"], params["days"]) == (["stock"] * 2, [days[0], days[2]], [days[1], days[3]])
    assert params["limit"] == 4
    assert all(sql.startswith(("select", "set local")) for sql, _ in c.calls)  # 읽기만
