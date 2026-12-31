"""한국 시세 빈 날 채우기(kr_gaps·plan·run 순서)와 거래일 0건 점검(kr_empty_issue). 가짜 연결·가짜 fetch만 쓴다(인터넷·DB 없음)."""
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from quant.ingest import run as R
from quant.ingest import store
from quant.ingest.http import Response

TODAY = date(2026, 6, 17)  # 수요일
NOW = datetime(2026, 6, 17, 5, 37, tzinfo=timezone.utc)
ENV = {"DATA_GO_KR_KEY": "FAKE"}
SRC = {"data.go.kr"}
ROOT = Path(__file__).resolve().parent.parent


def _all_weekdays(today, days):
    out = []
    for k in range(30, days, -1):
        d = today - timedelta(days=k)
        if d.weekday() < 5:
            out += [("stock", d), ("etf", d)]
    return out


# ---------------------------------------------------------------- kr_gaps
def test_kr_gaps_empty_have_returns_all_weekdays():
    got = R.kr_gaps(TODAY, 5, set())
    assert got == _all_weekdays(TODAY, 5) and len(got) > 30
    assert got[0] == ("stock", TODAY - timedelta(days=30)) or (TODAY - timedelta(days=30)).weekday() >= 5
    assert [d for _, d in got] == sorted(d for _, d in got)  # 오래된 날부터
    assert got[0][0] == "stock" and got[1] == ("etf", got[0][1])  # 같은 날은 stock 다음 etf


def test_kr_gaps_skips_weekends_and_recent_days():
    got = R.kr_gaps(TODAY, 5, set())
    assert all(d.weekday() < 5 for _, d in got)
    assert max(d for _, d in got) == TODAY - timedelta(days=6)  # 최근 5일(1~5일 전)은 매일 몫
    assert min(d for _, d in got) >= TODAY - timedelta(days=30)
    far = date(2030, 6, 19)  # 달력 밖 연도도 예외 없이 같은 규칙
    assert R.kr_gaps(far, 5, set()) == _all_weekdays(far, 5)


def test_kr_gaps_includes_holiday_weekday():
    today = date(2026, 6, 10)
    holiday = date(2026, 6, 3)  # 지방선거(표에 휴장) — 요청은 뺴지 않는다
    assert ("stock", holiday) in R.kr_gaps(today, 5, set())


def test_kr_gaps_only_missing_kind():
    d = date(2026, 6, 1)
    got = R.kr_gaps(TODAY, 5, {("stock", str(d))})
    assert ("etf", d) in got and ("stock", d) not in got
    got = R.kr_gaps(TODAY, 5, {("etf", str(d))})
    assert ("stock", d) in got and ("etf", d) not in got
    full = {(k, str(x)) for k, x in _all_weekdays(TODAY, 5)}
    assert R.kr_gaps(TODAY, 5, full) == []


@pytest.mark.parametrize("days", [30, 31, 400])
def test_kr_gaps_days_30_or_more_is_empty(days):
    assert R.kr_gaps(TODAY, days, set()) == []


def test_kr_gaps_window_edges_are_inclusive():
    today = date(2026, 6, 17)
    got = {d for _, d in R.kr_gaps(today, 5, set())}
    assert today - timedelta(days=6) in got  # 수 17일 -6 = 화 11일
    assert today - timedelta(days=5) not in got
    got29 = {d for _, d in R.kr_gaps(today, 29, set())}
    assert got29 == {today - timedelta(days=30)}  # 5/18 월


# ---------------------------------------------------------------- plan
def _keys(jobs):
    return [j[:2] for j in jobs]


def _dgk(jobs):
    return [j[:2] for j in jobs if j[0] == "data.go.kr"]


def test_plan_gaps_appended_at_end():
    gaps = R.kr_gaps(TODAY, 5, set())
    base = R.plan(ENV, TODAY, 5)
    jobs = R.plan(ENV, TODAY, 5, None, None, None, gaps)
    assert _keys(jobs[:len(base)]) == _keys(base)
    assert _keys(jobs[len(base):]) == [("data.go.kr", f"{k}:{d}") for k, d in gaps] and gaps
    assert all(j[3] == "prices" for j in jobs[len(base):])
    assert _keys(R.plan({}, TODAY, 5, None, None, None, gaps)) == _keys(R.plan({}, TODAY, 5))  # 키 없으면 안 붙음
    assert not any(j[0] == "data.go.kr" for j in R.plan({}, TODAY, 5, None, None, None, gaps))


# ---------------------------------------------------------------- run(): 가짜 store와 fetch
class Conn:
    def __init__(self, log):
        self.log = log

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        pass


@pytest.fixture
def h(monkeypatch):
    s = SimpleNamespace(log=[], since=[], have=set(), done={}, notes=[], finish=[], requests=[])
    monkeypatch.setattr(store, "kr_done", lambda c, since: s.since.append(since) or set(s.have))
    monkeypatch.setattr(store, "kr_suspect_days", lambda c, *a: [])
    monkeypatch.setattr(store, "refresh_kr_adj", lambda c: dict.fromkeys(
        ("events", "events_stock", "events_etf", "rows", "unlinked", "odd", "broken", "no_base"), 0))
    monkeypatch.setattr(store, "runs_today", lambda c, at: dict(s.done))
    monkeypatch.setattr(store, "note_skipped", lambda c, source, at, left: s.notes.append((source, left)))
    monkeypatch.setattr(store, "start_run", lambda c, source, ds: s.log.append(("start", source, ds)) or 1)
    monkeypatch.setattr(store, "finish_run",
                        lambda c, i, status, n, err=None: s.finish.append((s.log[-1][2], status, n, err)))
    monkeypatch.setitem(R.SAVE, "prices", lambda c, rows: len(rows))
    s.conn = Conn(s.log)
    return s


def _resp(body):
    return Response(200, json.dumps(body))


def _fetch_factory(h, empty=(), index_rows=True):
    def fetch(url, params=None, headers=None):
        h.requests.append((url, dict(params or {})))
        if "IndexInfo" in url:
            if not index_rows:
                return _resp({"response": {"body": {"totalCount": 0, "items": ""}}})
            return _resp({"response": {"body": {"totalCount": 1, "items": {"item": [
                {"basDt": "20260616", "idxNm": "코스피", "clpr": "100"}]}}}})
        bas = params["basDt"]
        if bas in empty:
            return _resp({"response": {"body": {"totalCount": 0, "items": ""}}})
        return _resp({"response": {"body": {"totalCount": 1, "items": {"item": [
            {"basDt": bas, "srtnCd": "TEST01", "itmsNm": "가짜종목A", "clpr": "100", "lstgStCnt": "5"}]}}}})
    return fetch


def go(h, fetch=None, env=ENV, sources=SRC, conn="h", days=5, budget=None, clock=None, **kw):
    out = []
    kw.setdefault("now", NOW)
    if clock:
        kw["clock"] = clock
    c = h.conn if conn == "h" else conn
    s = R.run(env, fetch or _fetch_factory(h), c, today=TODAY, out=out.append, sources=sources, days=days,
              budget_s=budget, **kw)
    return s, out


def _bas(h):
    return [p["basDt"] for u, p in h.requests if "IndexInfo" not in u]


def test_kr_done_since_widens(h):
    go(h, days=5)
    go(h, days=400)
    assert h.since == [TODAY - timedelta(days=30), TODAY - timedelta(days=400)]


def test_sources_without_data_go_kr_skips_kr_done(h, monkeypatch):
    monkeypatch.setattr("quant.ingest.sources.fred_series", lambda *a, **k: [])
    go(h, env={**ENV, "FRED_API_KEY": "FAKE"}, sources={"fred"})
    assert h.since == []


def test_no_conn_means_no_gap_requests(h):
    go(h, conn=None)
    recent = {(TODAY - timedelta(days=k)).strftime("%Y%m%d") for k in range(1, 6)}
    assert set(_bas(h)) <= recent and _bas(h)
    assert h.since == []


def test_gap_request_uses_gap_date_without_shares(h):
    h.have = {(k, str(d)) for k, d in R.kr_gaps(TODAY, 5, set()) if d != date(2026, 6, 1)}
    stored = []
    R.SAVE["prices"] = lambda c, rows: stored.extend(rows) or len(rows)
    _, out = go(h)
    gap_rows = [r for r in stored if r["date"] == "2026-06-01"]
    assert "20260601" in _bas(h) and {r["kind"] for r in gap_rows} == {"stock", "etf"}
    assert gap_rows and all("shares" not in r for r in gap_rows)
    assert any("shares" in r for r in stored if r["date"] == str(TODAY - timedelta(days=1)))  # 매일 몫은 그대로
    assert any("빈 날 2개" in o and "매일 몫 다음에 채움" in o and "최근 30일" in o for o in out)
    assert _bas(h).count("20260601") == 2


def test_already_stored_days_are_not_asked_again(h):
    h.have = {(k, str(d)) for k, d in R.kr_gaps(TODAY, 5, set())}
    _, out = go(h)
    old = {d.strftime("%Y%m%d") for _, d in R.kr_gaps(TODAY, 5, set())}
    assert not (set(_bas(h)) & old) and not any("빈 날" in o for o in out)


def test_index_start_widened(h):
    def begins(days):
        h.requests.clear()
        go(h, days=days)
        return [p["beginBasDt"] for u, p in h.requests if "IndexInfo" in u]
    n5 = len([j for j in R.plan(ENV, TODAY, 5) if j[1].startswith("index:")])
    b5, b400 = begins(5), begins(400)
    assert b5 == [(TODAY - timedelta(days=30)).strftime("%Y%m%d")] * n5 and n5 >= 1
    assert b400 == [(TODAY - timedelta(days=400)).strftime("%Y%m%d")] * n5
    assert len([j for j in R.plan(ENV, TODAY, 5, None, None, None, R.kr_gaps(TODAY, 5, set())) if j[1].startswith("index:")]) == n5


# ---------------------------------------------------------------- 순서
def _order(h, **kw):
    started = []
    orig = R.S.kr_daily

    def spy(f, kind, d, key, **k):
        started.append(("data.go.kr", f"{kind}:{d}"))
        return []
    R.S.kr_daily = spy
    try:
        go(h, budget=10_000, **kw)
    finally:
        R.S.kr_daily = orig
    return started


def test_order_three_groups(h, monkeypatch):
    daily = _dgk(R.plan(ENV, TODAY, 5))
    stocks = [k for k in daily if k[1].startswith(("stock:", "etf:"))]
    idx = [k for k in daily if k[1].startswith("index:")]
    gap_keys = [("data.go.kr", f"{k}:{d}") for k, d in R.kr_gaps(TODAY, 5, set())]
    h.done = {idx[0]: "success", stocks[0]: "success", stocks[1]: "partial", stocks[2]: "failed"}
    got = []
    monkeypatch.setattr(R.S, "kr_daily", lambda f, kind, d, key, **k: got.append(("data.go.kr", f"{kind}:{d}")) or [])
    monkeypatch.setattr(R.S, "kr_index", lambda f, code, s, e, key: got.append(("data.go.kr", f"index:{code}")) or [])
    go(h, budget=10_000)
    # ① 매일 몫(오늘 받은 지수·시세도 plan 순서 그대로) → ② 빈 날(재무가 아니므로 오늘 받은 것도 앞)
    assert got == daily + gap_keys


def test_order_same_as_plan_without_gaps_or_records(h, monkeypatch):
    got = []
    monkeypatch.setattr(R.S, "kr_daily", lambda f, kind, d, key, **k: got.append(("data.go.kr", f"{kind}:{d}")) or [])
    monkeypatch.setattr(R.S, "kr_index", lambda f, code, s, e, key: got.append(("data.go.kr", f"index:{code}")) or [])
    h.have = {(k, str(d)) for k, d in R.kr_gaps(TODAY, 5, set())}
    go(h, budget=10_000)
    assert got == _dgk(R.plan(ENV, TODAY, 5)) and got  # runs_today가 빈 dict, 채울 날 없음
    jobs = R.plan({"FRED_API_KEY": "F"}, TODAY, 5)
    assert R.order_jobs(jobs, {}, set()) == jobs


def test_order_jobs_unit():
    jobs = [("data.go.kr", "index:X", None, "x"), ("opendart", "1", None, "x"), ("opendart", "2", None, "x"),
            ("data.go.kr", "stock:2026-06-01", None, "x"), ("data.go.kr", "stock:2026-06-02", None, "x"),
            ("sec", "TEST01", None, "x"), ("opendart", "3", None, "x"), ("fred", "F", None, "x")]
    done = {("data.go.kr", "index:X"): "success", ("opendart", "1"): "success", ("opendart", "3"): "partial",
            ("sec", "TEST01"): "failed", ("fred", "F"): "success"}
    got = R.order_jobs(jobs, done, {("data.go.kr", "stock:2026-06-01"), ("data.go.kr", "stock:2026-06-02")})
    # 오늘 받은 지수·지표도 앞 묶음, 못 받은 재무(failed 포함) 앞 묶음, 빈 날 2개, 오늘 받은 opendart
    assert [j[:2] for j in got] == [("data.go.kr", "index:X"), ("opendart", "2"), ("sec", "TEST01"), ("fred", "F"),
                                    ("data.go.kr", "stock:2026-06-01"), ("data.go.kr", "stock:2026-06-02"),
                                    ("opendart", "1"), ("opendart", "3")]


# ---------------------------------------------------------------- 잘림·실패
def test_cut_gap_jobs_are_not_noted(h, monkeypatch):
    ndaily = len(_dgk(R.plan(ENV, TODAY, 5)))
    ngap = len(R.kr_gaps(TODAY, 5, set()))
    started = []  # 시계 = 시작한 작업 수
    monkeypatch.setattr(R.S, "kr_daily", lambda f, kind, d, key, **k: started.append((kind, d)) or [])
    monkeypatch.setattr(R.S, "kr_index", lambda f, code, s, e, key: started.append(("index", code)) or [])
    s, out = go(h, budget=ndaily - 0.5, clock=lambda: float(len(started)))  # 매일 몫을 다 시작한 뒤 멈춤(4개씩 묶음)
    assert len(started) >= ndaily and s["skipped"] == ndaily + ngap - len(started) > 0
    assert h.notes == [] and not any("::warning" in o for o in out)


@pytest.mark.parametrize("days", [1, 2, 3, 4])
def test_cut_gap_jobs_with_short_days_are_not_noted(h, monkeypatch, days):
    # days<5면 채우기 창이 매일 몫(5일)과 겹친다 — 고른 days의 작업을 다 시작했으면 채우기만 잘려도 실패로 적지 않는다
    nplan = len(_dgk(R.plan(ENV, TODAY, days)))
    started = []
    monkeypatch.setattr(R.S, "kr_daily", lambda f, kind, d, key, **k: started.append((kind, d)) or [])
    monkeypatch.setattr(R.S, "kr_index", lambda f, code, s, e, key: started.append(("index", code)) or [])
    s, out = go(h, days=days, budget=nplan - 0.5, clock=lambda: float(len(started)))
    assert len(started) >= nplan and s["skipped"] > 0
    assert h.notes == [] and not any("::warning" in o for o in out)


def test_cut_daily_jobs_are_still_noted_with_gaps(h, monkeypatch):
    started = []
    monkeypatch.setattr(R.S, "kr_daily", lambda f, kind, d, key, **k: started.append((kind, d)) or [])
    monkeypatch.setattr(R.S, "kr_index", lambda f, code, s, e, key: started.append(("index", code)) or [])
    s, _ = go(h, budget=0.5, clock=lambda: float(len(started)) + 1)  # 시작도 못 하고 잘림
    assert h.notes and h.notes[0][0] == "data.go.kr"
    assert h.notes[0][1] == len(_dgk(R.plan(ENV, TODAY, 5))) - len(started)  # 매일 몫만 센다(채우기 제외)


def test_gap_job_failure_is_recorded_failed(h):
    bad = "20260601"

    def fetch(url, params=None, headers=None):
        if "IndexInfo" in url:
            return _fetch_factory(h)(url, params, headers)
        if params["basDt"] == bad:
            return Response(404, "")
        return _fetch_factory(h)(url, params, headers)
    s, _ = go(h, fetch=fetch)
    failed = [f for f in h.finish if f[1] == "failed" and not f[0].startswith("index:")]
    assert {f[0] for f in failed} == {"stock:2026-06-01", "etf:2026-06-01"} and len(failed) == 2


# ---------------------------------------------------------------- kr_empty_issue
MSG = "거래일인데 0건(임시 휴장일이거나 응답이 비었을 수 있음)"


def test_kr_empty_issue_cases():
    assert R.kr_empty_issue("stock:2026-06-10", TODAY) == MSG  # 수 → 뒤에 거래일(목·금…)
    assert R.kr_empty_issue("etf:2026-06-10", TODAY) == MSG
    assert R.kr_empty_issue("stock:2026-06-15", date(2026, 6, 17)) == MSG  # 월 자료, 화 거래일 지남
    # 금요일 자료를 토·일·월요일에 물을 때는 가장 최근 거래일 → None
    for today in (date(2026, 6, 13), date(2026, 6, 14), date(2026, 6, 15)):
        assert R.kr_empty_issue("stock:2026-06-12", today) is None
    assert R.kr_empty_issue("stock:2026-06-12", date(2026, 6, 16)) == MSG  # 화요일에는 월요일이 지남
    assert R.kr_empty_issue("stock:2026-06-12", date(2026, 6, 15)) is None
    assert R.kr_empty_issue("stock:2026-06-16", TODAY) is None  # 전날 = 가장 최근 거래일
    assert R.kr_empty_issue("stock:2026-06-17", TODAY) is None  # 오늘
    assert R.kr_empty_issue("stock:2026-06-18", TODAY) is None  # 미래


@pytest.mark.parametrize("dataset", ["stock:2026-06-03", "stock:2026-06-13", "stock:2026-06-14",  # 휴장일·토·일
                                     "stock:2030-06-19", "stock:2023-06-14", "index:KOSPI", "etf_hist:2024",
                                     "stock:날짜아님", "stock:", "stock", "", "stock:20260610", "stock:2026-13-40"])
def test_kr_empty_issue_none_cases(dataset):
    assert R.kr_empty_issue(dataset, TODAY) is None


def test_kr_empty_issue_today_beyond_calendar_is_none():
    assert R.kr_empty_issue("stock:2027-12-20", date(2028, 1, 5)) is None  # 사이에 달력 밖 연도 → 판단 못 함


# ---------------------------------------------------------------- run(): 0건 점검
def _one(h, dataset, fetch):
    h.finish.clear()
    go(h, fetch=fetch)
    return [f for f in h.finish if f[0] == dataset]


def test_trading_day_zero_rows_is_partial(h):
    d = "2026-06-10"
    f = _one(h, f"stock:{d}", _fetch_factory(h, empty={"20260610"}))
    assert f == [(f"stock:{d}", "partial", 0, MSG)]
    holiday = "2026-06-03"
    f = _one(h, f"stock:{holiday}", _fetch_factory(h, empty={"20260603"}))
    assert f == [(f"stock:{holiday}", "success", 0, None)]
    recent = f"stock:{TODAY - timedelta(days=1)}"  # 가장 최근 거래일은 0건이어도 정상
    f = _one(h, recent, _fetch_factory(h, empty={(TODAY - timedelta(days=1)).strftime("%Y%m%d")}))
    assert f == [(recent, "success", 0, None)]


def test_index_zero_rows_is_partial(h):
    f = _one(h, "index:KOSPI", _fetch_factory(h, index_rows=False))
    assert len(f) == 1 and f[0][1] == "partial" and "0건" in f[0][3] and "지수" in f[0][3]
    f = _one(h, "index:KOSPI", _fetch_factory(h))
    assert f == [("index:KOSPI", "success", 1, None)]


def test_zero_rows_check_is_only_for_data_go_kr(h, monkeypatch):
    monkeypatch.setattr("quant.ingest.sources.westmetall_cu", lambda f, y: [])
    h.finish.clear()
    go(h, env={}, sources={"westmetall"})
    assert h.finish and all(f[1] != "partial" or "구리" in (f[3] or "") for f in h.finish)


# ---------------------------------------------------------------- 문서·인수인계
def test_docs_describe_kr_gaps():
    doc = (ROOT / "docs" / "DATA_SOURCES.md").read_text(encoding="utf-8")
    para = next(p for p in doc.split("\n") if p.startswith("대상 목록:"))
    for word in ("KR_GAP_DAYS", "거래일인데 0건", "100종목 미만"):
        assert word in para, word
    assert R.KR_GAP_DAYS == 30


def test_handoff_links_resolve():
    handoff = (ROOT / "docs" / "PM_HANDOFF.md").read_text(encoding="utf-8")
    assert "시작 못 한 작업" in handoff
    archive = ROOT / "docs" / "pm" / "handoff-archive.md"
    assert handoff.count("pm/handoff-archive.md") == 1 and archive.exists()
    assert "[PM 인수인계](../PM_HANDOFF.md)" in archive.read_text(encoding="utf-8")
    assert (archive.parent / "../PM_HANDOFF.md").resolve().exists()
