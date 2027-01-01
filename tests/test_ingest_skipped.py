"""시간 부족으로 시작 못 한 작업의 기록과 다음 실행의 순서. 가짜 시계·가짜 작업·가짜 store만 쓴다(인터넷·DB 없음).

작업 목록(키)은 실제 plan()을 쓰고, 수집함수만 '시작했다'고 적는 가짜로 바꾼다. 시계 = 시작한 작업 수라서
budget_s=2.5면 작업 3개를 시작한 뒤 멈춘다(data.go.kr은 4개씩 묶여 시작한다).
"""
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from quant.ingest import run as R
from quant.ingest import store
from quant.ingest import universe as U

TODAY = date(2020, 6, 17)  # 수요일
NOW = datetime(2020, 6, 17, 5, 37, tzinfo=timezone.utc)
FRED = {"FRED_API_KEY": "FAKE"}
FINN = {"FINNHUB_TOKEN": "FAKE"}
MARK = "시작 못 한 작업"
REAL_PLAN = R.plan


class LostError(Exception):
    pass


class Conn:
    def __init__(self, log, name="c1"):
        self.log, self.name, self.closed = log, name, False

    def commit(self):
        self.log.append(("commit", self.name))

    def rollback(self):
        self.log.append(("rollback", self.name))

    def close(self):
        self.closed = True


@pytest.fixture
def h(monkeypatch):
    """started: 시작한 작업 키, notes: note_skipped 호출 (source, left), log: store 호출 순서, done: runs_today 결과."""
    s = SimpleNamespace(started=[], notes=[], ats=[], log=[], done={}, kr_top=[], fail=set(), plans=0)

    def fake_plan(*a, **k):
        s.plans += 1

        def job(key, kind):
            def fn(_fetch):
                s.started.append(key)
                if key in s.fail:
                    raise RuntimeError("가짜 수집 실패")
                return []
            return (*key, fn, kind)
        return [job((src, ds), kind) for src, ds, _, kind in REAL_PLAN(*a, **k)]

    def runs_today(c, at):
        s.log.append(("runs_today", c.name))
        s.ats.append(at)
        return dict(s.done)

    def note_skipped(c, source, at, left):
        s.log.append(("note", c.name, source))
        s.ats.append(at)
        s.notes.append((source, left))
    monkeypatch.setattr(R, "plan", fake_plan)
    monkeypatch.setattr(store, "runs_today", runs_today)
    monkeypatch.setattr(store, "note_skipped", note_skipped)
    monkeypatch.setattr(store, "kr_done", lambda c, since: s.log.append(("kr_done", c.name)) or set())
    monkeypatch.setattr(store, "kr_suspect_days", lambda c, *a: [])
    monkeypatch.setattr(store, "refresh_kr_adj", lambda c: dict.fromkeys(
        ("events", "events_stock", "events_etf", "rows", "unlinked", "odd", "broken", "no_base"), 0))
    monkeypatch.setattr(store, "kr_top_stocks", lambda c, n: s.log.append(("kr_top", c.name)) or s.kr_top)
    monkeypatch.setattr(store, "us_last_dates", lambda c: s.log.append(("us_last", c.name)) or {})
    monkeypatch.setattr(store, "start_run", lambda c, source, ds: s.log.append(("start", c.name)) or 1)
    monkeypatch.setattr(store, "finish_run", lambda *a, **k: None)
    s.conn = Conn(s.log)
    return s


def go(h, env, sources=None, budget=None, conn="h", **kw):
    h.started.clear(), h.notes.clear(), h.ats.clear(), h.log.clear()
    out = []
    kw.setdefault("now", NOW)
    summary = R.run(env, None, h.conn if conn == "h" else conn, today=TODAY, out=out.append, sources=sources,
                    budget_s=budget, clock=lambda: len(h.started), **kw)
    return summary, out


def keys(env, sources, days=5, kr_top=None):
    return [j[:2] for j in REAL_PLAN(env, TODAY, days, None, kr_top) if j[0] in sources]


OD = {"OPENDART_KEY": "FAKE"}  # 재무(opendart): 오늘 받았으면 뒤로 미루는 소스
OD_TOP = [f"TEST{i:03d}" for i in range(250)]  # 100곳 묶음 3개 → opendart 작업이 여러 개


# ---------------------------------------------------------------- 기록
def test_cut_run_notes_each_source_once_with_left(h):
    env, src = {**FRED, **FINN}, {"fred", "finnhub"}
    summary, _ = go(h, env, src, budget=2.5)
    n = Counter(s for s, _ in keys(env, src))
    assert h.started == keys(env, src)[:3] and {s for s, _ in h.started} == {"fred"}
    assert sorted(h.notes) == [("finnhub", n["finnhub"]), ("fred", n["fred"] - 3)]
    assert n["finnhub"] == 1 + len(U.US_NEWS_TICKERS) and n["fred"] == len(U.FRED_SERIES)
    assert summary["skipped"] == sum(n.values()) - 3
    tail = h.log[-4:]  # 소스마다 적은 뒤 commit
    assert [x[0] for x in tail] == ["note", "commit", "note", "commit"]


def test_started_but_failed_jobs_are_not_counted_as_left(h):
    all_keys = keys(FRED, {"fred"})
    h.fail = set(all_keys[:3])
    summary, _ = go(h, FRED, {"fred"}, budget=2.5)
    assert summary["failed"] == 3 and h.notes == [("fred", len(all_keys) - 3)]


def test_no_note_when_everything_started(h):
    summary, out = go(h, {**FRED, **FINN}, {"fred", "finnhub"}, budget=10_000)
    assert summary["skipped"] == 0 and h.notes == []
    assert not any("::warning" in o for o in out)
    assert h.plans == 1  # 잘린 것도 앞 표시도 없으면 매일 몫을 다시 계산하지 않는다


@pytest.mark.parametrize("status", ["success", "partial", "failed"])
def test_cut_jobs_already_recorded_today_are_not_noted(h, status):
    h.kr_top = OD_TOP
    ks = keys(OD, {"opendart"}, kr_top=OD_TOP)
    assert len(ks) > 7
    # failed는 앞으로 오므로 plan 앞쪽(먼저 도는 자리)을 기록 없는 작업으로 두고 뒤쪽을 기록 있는 작업으로 둔다
    h.done = {k: status for k in ks[3:]}
    summary, out = go(h, OD, {"opendart"}, budget=2.5)
    assert h.started == ks[:3] and summary["skipped"] == len(ks) - 3
    assert h.notes == [] and not any("::warning" in o for o in out)


def test_previous_marker_cleared_only_when_daily_share_is_complete(h):
    env, src = {**FRED, "DATA_GO_KR_KEY": "FAKE"}, {"data.go.kr"}
    h.done = {("data.go.kr", MARK): "failed"}
    _, out = go(h, env, src, budget=10_000)
    assert h.notes == [("data.go.kr", 0)] and not any("::warning" in o for o in out)
    assert h.log[-1][0] == "commit"
    go(h, env, src, budget=10_000, days=1)  # 매일 몫보다 좁은 실행 → 남은 날짜가 있다
    assert len(keys(env, src, 1)) < len(keys(env, src)) and h.notes == []


def test_previous_marker_cleared_when_rest_was_done_earlier_today(h):
    h.kr_top = OD_TOP
    ks = keys(OD, {"opendart"}, kr_top=OD_TOP)
    h.done = {**{k: "success" for k in ks[:5]}, ("opendart", MARK): "failed"}
    go(h, OD, {"opendart"}, budget=len(ks) - 5 - 0.5)  # 못 받은 것만 시작하고, 이미 받은 5개는 잘림
    assert h.started == ks[5:] and h.notes == [("opendart", 0)]


def test_cut_again_writes_new_left(h):
    h.kr_top = OD_TOP
    ks = keys(OD, {"opendart"}, kr_top=OD_TOP)
    h.done = {**{k: "success" for k in ks[:5]}, ("opendart", MARK): "failed"}
    go(h, OD, {"opendart"}, budget=1.5)
    assert h.started == ks[5:7] and h.notes == [("opendart", len(ks) - 7)]


def test_long_backfill_cut_in_old_days_is_not_noted(h):
    env, src = {"DATA_GO_KR_KEY": "FAKE"}, {"data.go.kr"}
    long, daily = keys(env, src, 400), set(keys(env, src))
    need = max(i for i, k in enumerate(long) if k in daily) + 1  # 매일 몫이 모두 들어가는 앞부분
    summary, _ = go(h, env, src, budget=need - 0.5, days=400)
    assert daily <= set(h.started) and summary["skipped"] > 100
    assert h.notes == []
    go(h, env, src, budget=0.5, days=400)  # 매일 몫까지 잘리면 그 몫만 센다
    left = daily - set(h.started)
    assert left and h.notes == [("data.go.kr", len(left))]


def test_unselected_or_keyless_source_is_never_touched(h):
    env = {**FRED, "TIINGO_TOKEN": "FAKE"}  # OPENDART_KEY 없음
    n = len(keys(env, {"fred"}))
    h.done = {("tiingo", MARK): "failed", ("opendart", MARK): "failed"}
    go(h, env, {"fred"}, budget=2.5)
    assert h.notes == [("fred", n - 3)]
    go(h, env, {"fred"}, budget=10_000)
    assert h.notes == []
    h.done.update({k: "success" for k in keys(env, {"tiingo"})})  # 남은 몫이 없어도 고르지 않았으면 풀지 않는다
    go(h, env, {"fred"}, budget=10_000)
    assert h.notes == []
    go(h, env, {"fred", "opendart"}, budget=10_000)  # 골랐어도 키가 없으면 daily에 없다
    assert h.notes == []


def test_opendart_marker_stays_when_kr_top_is_empty(h):
    env = {**FRED, "OPENDART_KEY": "FAKE"}
    h.done = {("opendart", MARK): "failed"}
    go(h, env, {"fred", "opendart"}, budget=10_000)
    assert h.notes == []
    h.kr_top = ["TEST01"]  # 대상이 있으면 매일 몫이 생기고, 다 시작했으니 푼다
    go(h, env, {"fred", "opendart"}, budget=10_000)
    assert h.notes == [("opendart", 0)]


@pytest.mark.parametrize("daily,tried,skipped,done,want", [
    (set(), set(), set(), {}, {}),
    ({("a", "1"), ("a", "2"), ("b", "1")}, {("a", "1")}, {("a", "2"), ("b", "1")}, {}, {"a": 1, "b": 1}),
    ({("a", "1"), ("a", "2")}, {("a", "1")}, {("a", "2")}, {("a", "2"): "failed"}, {}),  # 완료 기록(실패)이 따로 있음
    ({("a", "1")}, {("a", "1")}, set(), {("a", MARK): "failed"}, {"a": 0}),
    ({("a", "1")}, {("a", "1")}, set(), {("a", MARK): "success"}, {}),  # 이미 풀림
    ({("a", "1"), ("a", "2")}, {("a", "1")}, set(), {("a", MARK): "failed"}, {}),  # 좁은 실행
    ({("a", "1"), ("a", "2")}, {("a", "1")}, {("a", "옛 날짜")}, {("a", MARK): "failed"}, {}),  # 잘린 것이 매일 몫 밖
    ({("a", "1")}, {("a", "1")}, {("b", "1")}, {("b", MARK): "failed"}, {}),  # daily에 없는 소스
])
def test_skip_notes_rules(daily, tried, skipped, done, want):
    assert R.skip_notes(daily, tried, skipped, done) == want


# ---------------------------------------------------------------- 순서
def test_finance_done_today_runs_last_in_plan_order(h):
    h.kr_top = OD_TOP
    env, src = {**FRED, **FINN, **OD}, {"fred", "finnhub", "opendart"}
    ks = keys(env, src, kr_top=OD_TOP)
    od = [k for k in ks if k[0] == "opendart"]
    h.done = {od[0]: "success", od[1]: "partial", od[2]: "failed", od[4]: "success", od[-1]: "partial",
              ks[0]: "success", ks[1]: "partial"}  # 오늘 받은 지표는 순서에 영향이 없다
    back = [od[0], od[1], od[4], od[-1]]
    go(h, env, src, budget=10_000)
    assert h.started == [k for k in ks if k not in back] + back
    assert h.started[:2] == ks[:2]  # 오늘 받은 지표도 plan 맨 앞 그대로
    assert od[2] in h.started[:-len(back)]  # failed는 앞 묶음


def test_evening_run_after_early_morning_run_gets_us_prices_first(h):
    """12월 31일 저녁: 새벽 기록이 오늘 success(시세·지표·opendart 앞 13개), opendart는 작업마다 85초(첫 작업 300초), 예산 1200초."""
    h.kr_top = OD_TOP
    env = {**FRED, **OD, "TIINGO_TOKEN": "FAKE"}
    ks = keys(env, {"tiingo", "fred", "ecb", "westmetall", "google_news", "opendart"}, kr_top=OD_TOP)
    od = [k for k in ks if k[0] == "opendart"]
    us = [k for k in ks if k[0] == "tiingo"]
    assert len(us) == len(U.US_ETFS) + len(U.US_STOCKS) + len(U.LEDGER_ONLY) and len(od) > 14
    h.done = {k: "success" for k in ks if k[0] != "opendart"} | {k: "success" for k in od[:13]}

    def cost(k):
        return 300 if k == od[0] else 85 if k[0] == "opendart" else 1
    out = []
    R.run(env, None, h.conn, today=TODAY, out=out.append, now=NOW, budget_s=1200,
          clock=lambda: sum(cost(k) for k in h.started))
    assert h.started[0] == us[0] and set(us) <= set(h.started)
    assert [k for k in h.started if k[0] != "opendart"] == [k for k in ks if k[0] != "opendart"]
    got_od = [k for k in h.started if k[0] == "opendart"]
    assert got_od and got_od == od[13:13 + len(got_od)]  # 남은 시간에 14번째부터 이어 받음


def test_order_same_as_plan_when_no_record_today(h):
    env, src = {**FRED, **FINN}, {"fred", "finnhub"}
    go(h, env, src, budget=10_000)
    assert h.started == keys(env, src)


# ---------------------------------------------------------------- 읽기·쓰기 조건과 연결
def test_no_read_or_note_without_conn_or_budget(h):
    h.done = {("fred", MARK): "failed"}
    summary, _ = go(h, FRED, {"fred"}, budget=2.5, conn=None)
    assert summary["skipped"] > 0 and h.log == [] and h.notes == []
    summary, _ = go(h, FRED, {"fred"}, budget=None)
    assert summary["skipped"] == 0 and h.notes == [] and h.ats == []
    assert not any(x[0] in ("runs_today", "note") for x in h.log)


def test_runs_today_reconnects_and_reads_after_other_queries(h, monkeypatch):
    read = store.runs_today

    def drops_once(c, at):
        got = read(c, at)
        if c.name == "c1":
            c.closed = True
            raise LostError("가짜 끊김")
        return got
    monkeypatch.setattr(store, "runs_today", drops_once)
    env = {**FRED, "TIINGO_TOKEN": "FAKE", "DATA_GO_KR_KEY": "FAKE", "OPENDART_KEY": "FAKE"}
    src = {"fred", "tiingo", "data.go.kr", "opendart"}
    h.kr_top = OD_TOP
    ks = keys(env, {"opendart"}, kr_top=OD_TOP)
    h.done = {ks[0]: "success"}
    summary, _ = go(h, env, src, budget=10_000, reconnect=lambda: Conn(h.log, "c2"))
    assert h.log[:5] == [("kr_done", "c1"), ("kr_top", "c1"), ("us_last", "c1"), ("runs_today", "c1"), ("runs_today", "c2")]
    assert {x[1] for x in h.log[5:]} == {"c2"}  # 이어지는 저장은 새 연결에서
    assert h.started[-1] == ks[0] and summary["skipped"] == 0  # 새 연결에서 읽은 결과로 순서를 정함


def test_runs_today_error_on_live_connection_fails_the_run(h, monkeypatch):
    def boom(c, at):
        raise ValueError("가짜 조회 오류")
    monkeypatch.setattr(store, "runs_today", boom)
    with pytest.raises(ValueError, match="가짜 조회 오류"):
        go(h, FRED, {"fred"}, budget=2.5, reconnect=lambda: Conn(h.log, "c2"))
    assert h.started == []


def test_note_error_fails_the_run(h, monkeypatch):
    def boom(c, source, at, left):
        raise ValueError("가짜 기록 오류")
    monkeypatch.setattr(store, "note_skipped", boom)
    with pytest.raises(ValueError, match="가짜 기록 오류"):
        go(h, FRED, {"fred"}, budget=2.5, reconnect=lambda: Conn(h.log, "c2"))
    assert len(h.started) == 3


def test_note_reconnects_and_commits_on_new_connection(h, monkeypatch):
    note = store.note_skipped

    def drops_once(c, source, at, left):
        if c.name == "c1":
            c.closed = True
            raise LostError("가짜 끊김")
        note(c, source, at, left)
    monkeypatch.setattr(store, "note_skipped", drops_once)
    go(h, FRED, {"fred"}, budget=2.5, reconnect=lambda: Conn(h.log, "c2"))
    assert h.notes == [("fred", len(U.FRED_SERIES) - 3)]
    assert h.log[-2:] == [("note", "c2", "fred"), ("commit", "c2")]


def test_run_start_time_is_used_for_read_and_note(h):
    late = datetime(2020, 6, 17, 14, 59, tzinfo=timezone.utc)  # KST 23:59 — 도는 동안 자정을 넘겨도 시작한 날
    go(h, FRED, {"fred"}, budget=2.5, now=late)
    assert h.ats == [late, late]
    before = datetime.now(timezone.utc)
    go(h, FRED, {"fred"}, budget=2.5, now=None)
    assert h.ats[0] == h.ats[1] and before <= h.ats[0] <= datetime.now(timezone.utc)
    assert h.ats[0].utcoffset() == timedelta(0)
    with pytest.raises(ValueError, match="시간대"):
        go(h, FRED, {"fred"}, budget=2.5, now=datetime(2020, 6, 17, 5, 37))


# ---------------------------------------------------------------- 로그·기본값
def test_warning_line_has_source_and_count_only(h):
    env, src = {**FRED, **FINN}, {"fred", "finnhub"}
    _, out = go(h, env, src, budget=2.5)
    [w] = [o for o in out if o.startswith("::warning title=수집 시간 부족::")]
    n = Counter(s for s, _ in keys(env, src))
    assert w == f"::warning title=수집 시간 부족::finnhub {n['finnhub']}개, fred {n['fred'] - 3}개"
    assert not any(d in w for _, d in keys(env, src)) and MARK not in w
    assert sum(o.startswith("시간 부족(") for o in out) == 1 and out[-1].startswith("합계:")


def test_default_days_is_daily_days(h, monkeypatch):
    seen = {}
    monkeypatch.setattr(R, "run", lambda *a, **k: seen.update(k) or {"ok": 1, "failed": 0})
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr("sys.argv", ["run"])
    monkeypatch.setattr(R, "DAILY_DAYS", 7)
    assert R.main() == 0 and seen["days"] == 7
    monkeypatch.undo()
    assert R.DAILY_DAYS == 5


# ---------------------------------------------------------------- store 함수(가짜 연결)
class SqlConn:
    def __init__(self, rows=()):
        self.rows, self.calls, self.commits = rows, [], 0

    def commit(self):
        self.commits += 1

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
                return list(conn.rows)
        return Cur()


@pytest.mark.parametrize("left,status,error", [
    (1, "failed", "시간 부족으로 1개 작업을 시작하지 못함"), (12, "failed", "시간 부족으로 12개 작업을 시작하지 못함"),
    (0, "success", None)])
def test_note_skipped_writes_one_row_without_commit(left, status, error):
    c = SqlConn()
    store.note_skipped(c, "fake_src", NOW, left)
    [(sql, params)] = c.calls
    assert sql.startswith("insert into ingest_runs (source, dataset, started_at, finished_at, rows, status, error)")
    assert params[:3] == ("fake_src", MARK, NOW) and params[3] >= NOW and params[4:] == (0, status, error)
    assert store.SKIP_DATASET == MARK and c.commits == 0


def test_runs_today_maps_source_and_dataset_to_status():
    c = SqlConn([("fake_src", "TEST01", "partial"), ("fake_src", MARK, "failed")])
    assert store.runs_today(c, NOW) == {("fake_src", "TEST01"): "partial", ("fake_src", MARK): "failed"}
    [(sql, params)] = c.calls
    assert params == (NOW,) and c.commits == 0
    assert "(started_at at time zone 'Asia/Seoul')::date" in sql and "status <> 'running'" in sql
    assert store.runs_today(SqlConn(), NOW) == {}


# ---------------------------------------------------------------- 문서
def test_docs_describe_skipped_marker():
    doc = (Path(__file__).resolve().parent.parent / "docs" / "DATA_SOURCES.md").read_text(encoding="utf-8")
    lines = doc.split("## 수집 연속 판정(1단계 완료 조건)", 1)[1].split("\n## ", 1)[0].split("\n")
    i = next(i for i, line in enumerate(lines) if line.startswith("- 그날 판정:"))
    for word in (MARK, "failed", "success", "백필", "종료 코드", "news_check"):
        assert word in lines[i + 1], word
