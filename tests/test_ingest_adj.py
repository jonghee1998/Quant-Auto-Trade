"""미국 배당·분할 뒤 옛 줄의 수정계수 이어 고치기(순수 함수·run 순서). 가짜 연결·가짜 fetch만 쓴다."""
import json
import math
from datetime import date
from pathlib import Path

import pytest

from quant.ingest import run as R
from quant.ingest import sources as S
from quant.ingest import store
from quant.ingest import universe as U
from quant.ingest.http import HttpError, Response

ENV = {"TIINGO_TOKEN": "FAKE"}
TODAY = date(2030, 6, 20)


def _resp(body):
    return Response(200, json.dumps(body))


# ---------------------------------------------------------------- adj_ratio
@pytest.mark.parametrize("stored,fetched,want", [
    ({"2030-06-18": 0.5}, {"2030-06-18": 0.5}, ("2030-06-18", 1.0)),
    ({"2030-06-18": 1.0}, {"2030-06-18": 0.99}, ("2030-06-18", 0.99)),
    ({"2030-06-18": 1.0}, {"2030-06-18": 0.25}, ("2030-06-18", 0.25)),
    ({"2030-06-18": 1.0}, {"2030-06-18": 10.0}, ("2030-06-18", 10.0)),
    ({"2030-06-19": 1.0, "2030-06-17": 0.8, "2030-06-14": 0.7},
     {"2030-06-20": 1.0, "2030-06-19": 1.0, "2030-06-17": 0.4}, ("2030-06-17", 0.5)),
], ids=["same", "dividend_1pct", "split_4_1", "reverse_1_10", "earliest_overlap"])
def test_adj_ratio_table(stored, fetched, want):
    b, ratio = store.adj_ratio(stored, fetched)
    assert b == want[0] and ratio == pytest.approx(want[1], rel=1e-15)


def test_adj_ratio_empty_stored_is_none():
    assert store.adj_ratio({}, {"2030-06-18": 1.0}) is None


def test_adj_ratio_no_overlap_raises():
    with pytest.raises(ValueError, match="겹치는 날"):
        store.adj_ratio({"2030-06-17": 1.0}, {"2030-06-18": 1.0})


@pytest.mark.parametrize("side", ["stored", "fetched"])
@pytest.mark.parametrize("bad", [0.0, -0.7391, math.nan, math.inf, -math.inf, None])
def test_adj_ratio_bad_factor_raises_without_value(side, bad):
    d = "2030-06-18"
    pair = ({d: bad}, {d: 0.6173}) if side == "stored" else ({d: 0.6173}, {d: bad})
    with pytest.raises(ValueError) as e:
        store.adj_ratio(*pair)
    assert not any(w in str(e.value) for w in ("0.6173", "0.7391", "nan", "inf", "None"))


@pytest.mark.parametrize("old,new", [(1e-200, 1e200), (1e200, 1e-200)])
def test_adj_ratio_overflow_raises(old, new):
    with pytest.raises(ValueError):
        store.adj_ratio({"2030-06-18": old}, {"2030-06-18": new})


# ---------------------------------------------------------------- rescale_us_adj (가짜 연결)
class AdjConn:
    """한 종목의 저장된 {날짜: 계수}만 흉내 낸다. update는 기록하고 b보다 이른 줄 수를 rowcount로 준다."""
    def __init__(self, stored):
        self.stored, self.updates, self.sqls, self.commits = stored, [], [], 0

    def commit(self):
        self.commits += 1

    def cursor(self):
        conn = self

        class Cur:
            rowcount = -1
            out: list = []

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def execute(self, sql, params=()):
                conn.sqls.append(" ".join(sql.lower().split()))
                if conn.sqls[-1].startswith("update"):
                    ratio, code, b = params
                    conn.updates.append((ratio, code, b))
                    self.rowcount = sum(d < str(b) for d in conn.stored)
                elif len(params) == 2:  # (코드, 가장 이른 응답 날)
                    self.out = [(date.fromisoformat(d), f) for d, f in sorted(conn.stored.items()) if d >= str(params[1])]
                else:
                    self.out = [(1,)] if conn.stored else []

            def fetchall(self):
                return self.out

            def fetchone(self):
                return self.out[0] if self.out else None
        return Cur()


def _rows(factors, code="TEST01", market="US"):
    return [{"market": market, "code": code, "date": d, "close": 123.4567, "adj_factor": f, "source": "tiingo"}
            for d, f in factors.items()]


OLD = {"2030-06-12": 1.0, "2030-06-13": 1.0, "2030-06-14": 1.0, "2030-06-17": 1.0, "2030-06-18": 1.0}
DIV = {"2030-06-14": 0.99, "2030-06-17": 0.99, "2030-06-18": 0.99, "2030-06-19": 1.0}  # 6/19 배당락


def test_rescale_empty_rows_or_new_instrument_is_zero():
    c = AdjConn(OLD)
    assert store.rescale_us_adj(c, []) == 0 and c.sqls == []
    c = AdjConn({})
    assert store.rescale_us_adj(c, _rows(DIV)) == 0 and c.updates == []


@pytest.mark.parametrize("rows", [
    _rows(DIV) + _rows(DIV, code="TEST02"), _rows(DIV, market="KR"), _rows(DIV) + _rows(DIV, market="KR")])
def test_rescale_rejects_rows_of_more_than_one_us_ticker(rows):
    c = AdjConn(OLD)
    with pytest.raises(ValueError):
        store.rescale_us_adj(c, rows)
    assert c.sqls == []


def test_rescale_updates_only_rows_before_overlap():
    c = AdjConn(OLD)
    assert store.rescale_us_adj(c, _rows(DIV)) == 2  # 6/12·6/13
    [(ratio, code, b)] = c.updates
    assert ratio == pytest.approx(0.99) and code == "TEST01" and str(b) == "2030-06-14"
    [sql] = [s for s in c.sqls if s.startswith("update")]
    sets = sql.split(" set ")[1].split(" where ")[0]
    assert sets == "adj_factor = adj_factor * %s"  # close·open·high·low·volume은 건드리지 않는다
    assert sql.endswith("and date < %s::date")  # 겹치는 날 자신은 곱하지 않는다(새 줄 저장이 맞춘다)
    assert c.commits == 0


@pytest.mark.parametrize("gone", [["2030-06-17"], ["2030-06-18"], ["2030-06-17", "2030-06-18"]],
                         ids=["middle", "last_stored", "two"])
def test_rescale_missing_stored_day_raises_and_never_updates(gone):
    c = AdjConn(OLD)
    with pytest.raises(ValueError) as e:
        store.rescale_us_adj(c, _rows({d: f for d, f in DIV.items() if d not in gone}))
    assert str(e.value) == f"수정계수를 이어 붙일 응답이 잘렸거나 날이 빠짐: {len(gone)}일"
    assert c.updates == []


def test_rescale_zero_close_day_raises():
    body = [{"date": f"{d}T00:00:00.000Z", "close": 0 if d == "2030-06-17" else 100, "adjClose": 100 * f} for d, f in DIV.items()]
    rows = S.tiingo_daily(lambda *a, **k: _resp(body), "TEST01", TODAY, TODAY, "FAKE", strict_adj=True)
    assert len(rows) == 3
    c = AdjConn(OLD)
    with pytest.raises(ValueError, match="빠짐: 1일"):
        store.rescale_us_adj(c, rows)
    assert c.updates == []


def test_rescale_ratio_one_ignores_missing_days():
    c = AdjConn(OLD)
    assert store.rescale_us_adj(c, _rows({"2030-06-13": 1.0, "2030-06-19": 1.0})) == 0
    assert c.updates == []


@pytest.mark.parametrize("ratio,n", [(1 + 9e-7, 0), (1 - 9e-7, 0), (1 + 2e-6, 2), (1 - 2e-6, 2)])
def test_rescale_tolerance_boundary(ratio, n):
    c = AdjConn(OLD)
    assert store.rescale_us_adj(c, _rows({d: ratio for d in DIV})) == n
    assert len(c.updates) == (1 if n else 0)


def test_rescale_no_overlap_but_older_rows_raises():
    c = AdjConn(OLD)
    with pytest.raises(ValueError, match="겹치는 날이 없음"):  # 구간에 저장된 줄이 없고 더 이른 줄만 있음
        store.rescale_us_adj(c, _rows({"2030-06-19": 1.0, "2030-06-20": 1.0}))
    with pytest.raises(ValueError, match="겹치는 날이 없음"):  # 구간에 저장된 줄은 있지만 같은 날이 없음
        store.rescale_us_adj(c, _rows({"2030-06-15": 1.0, "2030-06-20": 1.0}))
    assert c.updates == []


def test_us_last_dates_reads_us_max_date_in_one_query():
    seen = []

    class Conn:
        def cursor(self):
            class Cur:
                def __enter__(self): return self
                def __exit__(self, *a): return False
                def execute(self, sql, params=None): seen.append(" ".join(sql.lower().split()))
                def fetchall(self): return [("TEST01", date(2030, 6, 19)), ("TEST02", date(2030, 6, 18))]
            return Cur()
    assert store.us_last_dates(Conn()) == {"TEST01": date(2030, 6, 19), "TEST02": date(2030, 6, 18)}
    [sql] = seen
    assert "max(p.date)" in sql and "market = 'us'" in sql and "group by i.code" in sql


# ---------------------------------------------------------------- plan
@pytest.fixture
def two_tickers(monkeypatch):
    monkeypatch.setattr(U, "US_HISTORY", [])
    monkeypatch.setattr(U, "LEDGER_ONLY", [])
    monkeypatch.setattr(U, "US_ETFS", ["TEST01"])
    monkeypatch.setattr(U, "US_STOCKS", ["TEST02"])


def _starts(us_last, days=5, today=TODAY):
    got = []

    def fetch(url, params=None, headers=None):
        got.append((url.split("/")[-2].upper(), params["startDate"], params["endDate"]))
        return _resp([])
    for src, _, fn, _ in R.plan(ENV, today, days, us_last=us_last):
        if src == "tiingo":
            fn(fetch)
    return got


def test_plan_start_overlaps_sixty_days_before_last_stored(two_tickers):
    assert R.ADJ_OVERLAP_DAYS == 60
    assert _starts({"TEST01": date(2030, 6, 19)}) == [
        ("TEST01", "2030-04-20", "2030-06-20"), ("TEST02", "2030-06-15", "2030-06-20")]
    assert [s for _, s, _ in _starts(None)] == ["2030-06-15"] * 2


def test_plan_start_after_long_gap_and_long_backfill(two_tickers):
    assert _starts({"TEST01": date(2030, 3, 20)})[0][1] == "2030-01-19"  # 석 달 멈춤: 마지막 저장일보다 60일 앞
    assert [s for _, s, _ in _starts({"TEST01": date(2030, 6, 19)}, days=400)] == ["2029-05-16"] * 2


def test_plan_one_strict_request_per_ticker(monkeypatch):
    calls = []
    monkeypatch.setattr(S, "tiingo_daily", lambda f, t, *a, **k: calls.append((t, k)) or [])
    last = {t: date(2030, 6, 19) for t in U.US_ETFS + U.US_STOCKS + U.LEDGER_ONLY}
    jobs = [j for j in R.plan(ENV, TODAY, 5, us_last=last) if j[0] == "tiingo"]
    for j in jobs:
        j[2](None)
    assert [t for t, _ in calls] == U.US_ETFS + U.US_STOCKS + U.LEDGER_ONLY and len(calls) <= 50
    assert all(k == {"strict_adj": True} for _, k in calls)


# ---------------------------------------------------------------- run() 순서
class RunConn:
    closed = False

    def __init__(self, log, name="c1"):
        self.log, self.name = log, name

    def commit(self):
        self.log.append(("commit", self.name))

    def rollback(self):
        self.log.append(("rollback", self.name))

    def close(self):
        self.closed = True


@pytest.fixture
def wired(monkeypatch, two_tickers):
    """store 함수를 기록만 하는 것으로 바꿔 끼운다. fixed[코드] = 이어 고친 줄 수."""
    log, fixed = [], {}
    monkeypatch.setattr(store, "us_last_dates", lambda c: log.append(("us_last", c.name)) or {})
    monkeypatch.setattr(store, "kr_done", lambda c, since: set())
    monkeypatch.setattr(store, "kr_suspect_days", lambda c, *a: [])
    monkeypatch.setattr(store, "refresh_kr_adj", lambda c: dict.fromkeys(
        ("events", "events_stock", "events_etf", "rows", "unlinked", "odd", "broken", "no_base"), 0))
    monkeypatch.setattr(store, "start_run", lambda c, s, d: log.append(("start", d)) or 1)
    monkeypatch.setattr(store, "finish_run", lambda c, i, status, n, err=None: log.append(("finish", status, n, err)))
    monkeypatch.setattr(store, "rescale_us_adj", lambda c, rows: log.append(("rescale", c.name)) or fixed.get(rows[0]["code"], 0))
    monkeypatch.setitem(R.SAVE, "prices", lambda c, rows: log.append(("upsert", c.name)) or len(rows))
    monkeypatch.setitem(R.SAVE, "macro", lambda c, rows: log.append(("macro", c.name)) or len(rows))
    return log, fixed


def _tiingo_ok(url, params=None, headers=None):
    return _resp([{"date": "2030-06-18T00:00:00.000Z", "close": 100, "adjClose": 99}])


def _run(fetch, conn, env=ENV, sources={"tiingo"}, **kw):
    out = []
    return R.run(env, fetch, conn, today=TODAY, out=out.append, sources=sources, **kw), out


def test_run_rescales_before_upsert_and_commits_once(wired):
    log, _ = wired
    s, _ = _run(_tiingo_ok, RunConn(log))
    one = [("rescale", "c1"), ("upsert", "c1"), ("finish", "success", 1, None), ("commit", "c1")]
    assert log == [("us_last", "c1"), ("start", "TEST01"), *one, ("start", "TEST02"), *one]
    assert s["ok"] == 2 and s["failed"] == 0


def test_run_never_rescales_other_sources_or_without_conn(wired):
    log, _ = wired

    def fetch(url, params=None, headers=None):
        if "stlouisfed" in url:
            return _resp({"observations": [{"date": "2030-06-01", "realtime_start": "2030-06-02", "value": "1"}]})
        if "IndexInfo" in url:
            return _resp({"response": {"body": {"totalCount": 0, "items": ""}}})
        return _resp({"response": {"body": {"totalCount": 1, "items": {"item": [
            {"basDt": params["basDt"], "srtnCd": "TEST01", "itmsNm": "가짜종목A", "clpr": "100"}]}}}})
    s, _ = _run(fetch, RunConn(log), env={**ENV, "FRED_API_KEY": "FAKE", "DATA_GO_KR_KEY": "FAKE"}, sources={"fred", "data.go.kr"})
    names = {x[0] for x in log}
    assert s["failed"] == 0 and {"upsert", "macro"} <= names and "rescale" not in names and "us_last" not in names
    log.clear()
    s, _ = _run(_tiingo_ok, None)
    assert s["ok"] == 2 and log == []


def test_run_reads_us_last_only_when_tiingo_runs(wired, monkeypatch):
    log, _ = wired
    seen = []
    monkeypatch.setattr(R, "plan", lambda *a, **k: seen.append((a, k)) or [])
    monkeypatch.setattr(store, "us_last_dates", lambda c: log.append("us_last") or {"TEST01": date(2030, 6, 19)})
    for env, conn, sources, reads in [(ENV, 1, None, 1), (ENV, 1, {"tiingo", "fred"}, 1), (ENV, 1, {"fred"}, 0),
                                      ({}, 1, None, 0), (ENV, None, None, 0)]:
        log.clear(), seen.clear()
        _run(None, RunConn([]) if conn else None, env=env, sources=sources)
        [(a, k)] = seen
        passed = [x for x in (*a, *k.values()) if x == {"TEST01": date(2030, 6, 19)}]
        assert len(log) == reads and len(passed) == reads


def test_run_save_error_rolls_back_and_next_ticker_continues(wired, monkeypatch):
    log, _ = wired

    def upsert(c, rows):
        log.append(("upsert", rows[0]["code"]))
        if rows[0]["code"] == "TEST01":
            raise RuntimeError("가짜 저장 오류")
        return len(rows)
    monkeypatch.setitem(R.SAVE, "prices", upsert)
    s, _ = _run(_tiingo_ok, RunConn(log))
    first = log[log.index(("upsert", "TEST01")) + 1:log.index(("start", "TEST02"))]
    assert first[0] == ("rollback", "c1")  # commit보다 먼저
    assert first[-2][:3] == ("finish", "failed", 0) and first[-1] == ("commit", "c1")
    assert s["failed"] == 1 and s["ok"] == 1 and ("upsert", "TEST02") in log


def test_run_rescale_error_skips_upsert(wired, monkeypatch):
    log, _ = wired

    def boom(c, rows):
        raise ValueError("수정계수를 이어 붙일 겹치는 날이 없음")
    monkeypatch.setattr(store, "rescale_us_adj", boom)
    s, _ = _run(_tiingo_ok, RunConn(log))
    assert s["failed"] == 2 and not any(x[0] == "upsert" for x in log)
    assert [x[1] for x in log if x[0] == "finish"] == ["failed", "failed"]
    assert sum(x[0] == "rollback" for x in log) == 2


def test_run_logs_rescaled_rows_without_issue(wired):
    log, fixed = wired
    fixed["TEST01"] = 3
    s, out = _run(_tiingo_ok, RunConn(log))
    [a] = [o for o in out if o.startswith("tiingo TEST01")]
    [b] = [o for o in out if o.startswith("tiingo TEST02")]
    assert a.endswith(", 수정계수 이어 고침 3줄") and "이어 고침" not in b  # 앞 종목 값이 다음 종목에 남지 않는다
    assert s["issues"] == 0 and s["rows"] == 2
    assert [x[1:] for x in log if x[0] == "finish"] == [("success", 1, None)] * 2


@pytest.mark.parametrize("body", [[], [{"date": "2030-06-18", "close": 0, "adjClose": 0},
                                       {"date": "2030-06-19", "close": 0, "adjClose": 5.4321}]], ids=["empty", "zero_close"])
def test_run_empty_or_all_zero_close_is_failed(wired, body):
    log, _ = wired
    s, out = _run(lambda *a, **k: _resp(body), RunConn(log))
    assert s["failed"] == 2 and s["ok"] == 0
    fin = [x for x in log if x[0] == "finish"]
    assert [x[1] for x in fin] == ["failed", "failed"] and all("tiingo: 0건" in x[3] and "5.4321" not in x[3] for x in fin)
    assert not any(x[0] in ("rescale", "upsert") for x in log)
    s, _ = _run(lambda *a, **k: _resp(body), None)  # 건수만 확인할 때도 성공으로 세지 않는다
    assert s["failed"] == 2 and s["ok"] == 0


def test_run_reconnect_redoes_rescale_on_new_connection(wired, monkeypatch):
    log, _ = wired
    c1 = RunConn(log)

    def upsert(c, rows):
        log.append(("upsert", c.name))
        if c is c1:
            c.closed = True
            raise RuntimeError("가짜 끊김")
        return len(rows)
    monkeypatch.setitem(R.SAVE, "prices", upsert)
    monkeypatch.setattr(U, "US_STOCKS", [])
    s, _ = _run(_tiingo_ok, c1, reconnect=lambda: RunConn(log, "c2"))
    assert [x for x in log if x[0] in ("rescale", "upsert", "commit", "rollback")] == [
        ("rescale", "c1"), ("upsert", "c1"), ("rescale", "c2"), ("upsert", "c2"), ("commit", "c2")]
    assert s["ok"] == 1 and s["failed"] == 0


# ---------------------------------------------------------------- tiingo_daily strict_adj
_MISSING = object()


def _daily(body, **kw):
    text = body if isinstance(body, str) else json.dumps(body)
    return S.tiingo_daily(lambda *a, **k: Response(200, text), "TEST01", TODAY, TODAY, "FAKE", **kw)


@pytest.mark.parametrize("adj", [_MISSING, None, 0, -7.25, "가짜글자", "", "  ", math.nan, math.inf],
                         ids=["missing", "null", "zero", "negative", "text", "blank", "spaces", "nan", "inf"])
def test_tiingo_strict_adj_rejects_unreadable_adj_close(adj):
    bad = {"date": "2030-06-18", "close": 81.25, **({} if adj is _MISSING else {"adjClose": adj})}
    body = [{"date": "2030-06-17", "close": 81.25, "adjClose": 80}, bad, {**bad, "date": "2030-06-19"}]
    with pytest.raises(HttpError) as e:
        _daily(body, strict_adj=True)
    assert str(e.value) == "tiingo: 수정 종가를 못 읽은 줄 2개"  # 건수만, 값 없음


@pytest.mark.parametrize("body", [{"detail": "BODYTEXTXYZ"}, "null", ["BODYTEXTXYZ"], [None]], ids=["dict", "null", "text_row", "null_row"])
def test_tiingo_strict_adj_rejects_bad_shape(body):
    with pytest.raises(HttpError) as e:
        _daily(body, strict_adj=True)
    assert "BODYTEXTXYZ" not in str(e.value)


def test_tiingo_strict_adj_skips_zero_close():
    body = [{"date": "2030-06-17", "close": 0}, {"date": "2030-06-18", "close": 80, "adjClose": 40}]
    [r] = _daily(body, strict_adj=True)
    assert r["date"] == "2030-06-18" and r["adj_factor"] == 0.5


def test_tiingo_default_keeps_factor_one():
    body = [{"date": "2030-06-17", "close": 80}, {"date": "2030-06-18", "close": 80, "adjClose": None}]
    assert [r["adj_factor"] for r in _daily(body)] == [1.0, 1.0]
    assert _daily([]) == [] and _daily([], strict_adj=True) == []  # 0건 실패는 run()에만 있다


# ---------------------------------------------------------------- 문서
def test_docs_describe_rescale():
    docs = Path(__file__).resolve().parent.parent / "docs"
    text = (docs / "DATA_SOURCES.md").read_text(encoding="utf-8")
    assert any(all(w in p for w in ("rescale_us_adj", "60일", "sources=tiingo", "days=400")) for p in text.split("\n"))
    lab = (docs / "LAB.md").read_text(encoding="utf-8")
    section = lab.split("### 주문 없는 실시간 장부", 1)[1].split("\n### ", 1)[0]
    assert any("수정 종가" in line and "VERSION" in line for line in section.split("\n"))


# ---------------------------------------------------------------- 미국 휴장일 줄은 저장하지 않는다
def _body(*days, factor=1.0):
    return _resp([{"date": f"{d}T00:00:00.000Z", "close": 100, "adjClose": 100 * factor} for d in days])


def test_run_drops_us_holiday_row_and_logs_it(wired):
    log, _ = wired
    s, out = _run(lambda *a, **k: _body("2026-12-23", "2026-12-24", "2026-12-25"), RunConn(log))
    [a, _b] = [o for o in out if o.startswith("tiingo TEST0")]
    assert a.startswith("tiingo TEST01: 2건, 점검 1, 휴장일 버림 1줄 (")
    assert s["rows"] == 4 and s["issues"] == 2
    assert out[-1].endswith(", 휴장일 버림 2줄(2026-12-25)")
    assert ("finish", "partial", 2, "휴장일 행 TEST01 2026-12-25") in log


def test_run_without_holiday_rows_adds_no_text(wired):
    log, _ = wired
    s, out = _run(lambda *a, **k: _body("2026-12-22", "2026-12-23", "2026-12-24"), RunConn(log))
    assert s["rows"] == 6 and not any("휴장일" in o for o in out)


def test_run_keeps_dates_calendar_does_not_know(wired):
    log, _ = wired
    s, out = _run(lambda *a, **k: _body("1999-12-31"), RunConn(log))
    assert s["rows"] == 2 and not any("휴장일 버림" in o for o in out)


def test_run_only_holiday_row_ends_with_zero_rows_partial_not_failed(wired):
    log, _ = wired
    s, out = _run(lambda *a, **k: _body("2026-12-25"), RunConn(log))
    assert s["failed"] == 0 and s["rows"] == 0 and s["ok"] == 2
    assert ("upsert", "c1") not in log and ("rescale", "c1") not in log
    assert [x[1:3] for x in log if x[0] == "finish"] == [("partial", 0)] * 2
    assert out[-1].endswith(", 휴장일 버림 2줄(2026-12-25)")


def test_run_duplicate_holiday_rows_count_both(wired):
    log, _ = wired
    s, out = _run(lambda *a, **k: _body("2026-12-24", "2026-12-25", "2026-12-25"), RunConn(log))
    [a] = [o for o in out if o.startswith("tiingo TEST01")]
    assert a.startswith("tiingo TEST01: 1건, 점검 2, 휴장일 버림 2줄 (")
    assert any(x[:3] == ("finish", "partial", 1) and "중복" in x[3] and "휴장일 행" in x[3] for x in log if x[0] == "finish")


def test_run_reconnect_retry_counts_dropped_rows_once(wired, monkeypatch):
    log, _ = wired
    from quant import dbconn
    monkeypatch.setattr(dbconn, "is_lost", lambda c: True)
    calls = {"n": 0}

    def upsert(c, rows):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("가짜 연결 끊김")
        return len(rows)
    monkeypatch.setitem(R.SAVE, "prices", upsert)
    s, out = _run(lambda *a, **k: _body("2026-12-23", "2026-12-24", "2026-12-25"), RunConn(log),
                  reconnect=lambda: RunConn(log, "c2"))
    assert s["failed"] == 0 and out[-1].endswith(", 휴장일 버림 2줄(2026-12-25)")  # 두 종목 × 1줄, 재시도로 늘지 않음
    assert [x[1:3] for x in log if x[0] == "finish"] == [("partial", 2)] * 2


# ---------------------------------------------------------------- 장부 전용(SCHD)
def test_ledger_only_schd_not_in_screen_lists():
    from quant import snapshot
    assert U.LEDGER_ONLY == ["SCHD"]
    for grp in snapshot.US_GROUPS:
        assert "SCHD" not in grp
    assert "SCHD" not in U.US_ETFS + U.US_STOCKS


def test_ledger_only_schd_first_fetch_starts_at_ledger_read_from(monkeypatch):
    from quant.forecast import ledger21
    assert U.LEDGER_FROM == str(ledger21.READ_FROM.date())
    monkeypatch.setattr(U, "US_HISTORY", [])
    monkeypatch.setattr(U, "US_ETFS", ["TEST01"])
    monkeypatch.setattr(U, "US_STOCKS", [])
    assert _starts(None) == [("TEST01", "2030-06-15", "2030-06-20"), ("SCHD", "2024-07-01", "2030-06-20")]


def test_ledger_only_schd_after_first_fetch_follows_same_path_as_others(monkeypatch):
    monkeypatch.setattr(U, "US_HISTORY", [])
    monkeypatch.setattr(U, "US_ETFS", ["TEST01"])
    monkeypatch.setattr(U, "US_STOCKS", [])
    got = _starts({"TEST01": date(2030, 6, 19), "SCHD": date(2030, 6, 19)})
    assert got == [("TEST01", "2030-04-20", "2030-06-20"), ("SCHD", "2030-04-20", "2030-06-20")]
