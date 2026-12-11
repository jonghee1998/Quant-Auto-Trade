"""quant/ingest/prices_check.py 순수 함수·SQL 상수·명령 테스트(인터넷·DB 없음, 합성 값만)."""
import sys
import types
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from quant.ingest import filings_check as fc
from quant.ingest import prices_check as pc
from quant.kr_calendar import KR_MAX_YEAR
from quant.market_calendar import MIN_YEAR

TODAY = date(2030, 1, 16)        # 수요일(합성 날짜, 미국 달력 범위 안)
US_HOLIDAY = date(2030, 1, 1)    # 화요일, 미국 신정 휴장(합성 시험용 날짜)


def ok_stats(**over):
    s = {"total": 10, "recent": 5, "future": 0, "weekend": 0, "bad_hl": 0, "bad_price": 0, "bad_adj": 0,
         "bad_volume": 0, "bad_source": 0, "instruments": 2}
    s.update(over)
    return s


def norm(sql: str) -> str:
    return " ".join(sql.split()).lower()


def first_weekday(year: int) -> date:
    d = date(year, 1, 2)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


# 규칙 표·재사용

def test_rules_and_reuse():
    assert pc.MARKETS == ("KR", "US") and pc.STALE_WEEKDAYS == 3 and pc.MAX_DAYS == 89
    assert pc.RULES["US"]["source"] == "tiingo" and pc.RULES["KR"]["source"] == "data.go.kr"
    assert pc.RULES["US"]["cal_min"] == MIN_YEAR and pc.RULES["KR"]["cal_max"] == KR_MAX_YEAR
    assert pc.weekdays_after is fc.weekdays_after and pc.local_today is fc.local_today


# calendar_issues

def test_calendar_issues_us_holiday_and_session():
    assert US_HOLIDAY.weekday() == 1
    hol, oor = pc.calendar_issues("US", [US_HOLIDAY, date(2030, 1, 2), date(2030, 1, 5)])
    assert hol == [US_HOLIDAY] and oor == 0   # 거래일·주말은 휴장일로 세지 않음


def test_calendar_issues_out_of_range():
    kr_far = first_weekday(KR_MAX_YEAR + 1)
    us_old = first_weekday(MIN_YEAR - 1)
    assert pc.calendar_issues("KR", [kr_far]) == ([], 1)
    assert pc.calendar_issues("US", [us_old]) == ([], 1)


def test_calendar_issues_old_holiday_still_counted():
    today = date(2030, 6, 12)
    assert (today - US_HOLIDAY).days >= 60
    hol, _ = pc.calendar_issues("US", [US_HOLIDAY, date(2030, 6, 11)])
    assert hol == [US_HOLIDAY]


def test_calendar_issues_session_error_is_out_of_range(monkeypatch):
    def boom(d):
        raise ValueError("지원하지 않음")

    monkeypatch.setitem(pc.RULES["US"], "is_session", boom)
    assert pc.calendar_issues("US", [date(2030, 1, 2)]) == ([], 1)


# last_trading_day

def test_last_trading_day_skips_future_weekend_holiday():
    t = date(2030, 1, 9)
    assert pc.last_trading_day("US", [date(2030, 1, 3), date(2030, 1, 5), US_HOLIDAY], t) == date(2030, 1, 3)
    assert pc.last_trading_day("US", [date(2030, 1, 5), date(2030, 1, 10)], t) is None
    assert pc.last_trading_day("US", [], t) is None


def test_last_trading_day_keeps_out_of_range_weekday():
    kr_far = first_weekday(KR_MAX_YEAR + 1)
    assert pc.last_trading_day("KR", [kr_far], kr_far + timedelta(days=1)) == kr_far
    sat = kr_far + timedelta(days=(5 - kr_far.weekday()))
    assert sat.weekday() == 5
    assert pc.last_trading_day("KR", [kr_far, sat], sat) == kr_far


# judge

def test_judge_ok_is_empty():
    assert pc.judge("US", ok_stats(), [], TODAY, None, TODAY) == []
    assert pc.judge("KR", ok_stats(), [], TODAY, {"failed": 0, "total": 3, "last_at": None}, TODAY) == []


def test_judge_no_rows_keeps_run_failures():
    assert pc.judge("KR", ok_stats(total=0, future=3), [US_HOLIDAY], None, None, TODAY) == ["행 없음"]
    assert pc.judge("KR", ok_stats(total=None), [], None, {"failed": 2, "total": 2}, TODAY) == [
        "행 없음", "최근 수집 실패 2건"]


@pytest.mark.parametrize("key", ["future", "weekend", "bad_hl", "bad_price", "bad_adj", "bad_volume",
                                 "bad_source"])
def test_judge_each_count_item(key):
    assert pc.judge("US", ok_stats(**{key: 3}), [], TODAY, None, TODAY) == [f"{key} 3"]


def test_judge_holidays():
    assert pc.judge("US", ok_stats(), [date(2030, 1, 15), US_HOLIDAY], TODAY, None, TODAY) == [
        "휴장일 2일(첫날 2030-01-01)"]


def test_judge_stale_boundary():
    assert pc.judge("US", ok_stats(), [], date(2030, 1, 11), None, TODAY) == []   # 금 → 수: 3일
    assert pc.judge("US", ok_stats(), [], date(2030, 1, 10), None, TODAY) == [
        "멈춤(마지막 날짜 2030-01-10, 평일 4일)"]
    assert pc.judge("US", ok_stats(), [], date(2030, 1, 11), None, date(2030, 1, 14)) == []  # 금 → 월: 1일
    assert fc.weekdays_after(date(2030, 1, 11), date(2030, 1, 14)) == 1


def test_judge_latest_none_and_failures():
    assert pc.judge("US", ok_stats(), [], None, None, TODAY) == ["멈춤(마지막 날짜 없음)"]
    assert pc.judge("US", ok_stats(), [], TODAY, {"failed": 4, "total": 7}, TODAY) == ["최근 수집 실패 4건"]


def test_out_of_range_is_not_problem():
    kr_far = first_weekday(KR_MAX_YEAR + 1)
    hol, oor = pc.calendar_issues("KR", [kr_far])
    assert oor == 1
    assert pc.judge("KR", ok_stats(), hol, kr_far, None, kr_far) == []


def test_non_trading_rows_do_not_hide_stale():
    thu = date(2030, 1, 10)
    sat = date(2030, 1, 12)
    assert fc.weekdays_after(thu, TODAY) == 4 and sat.weekday() == 5
    dates = [thu, sat]
    latest = pc.last_trading_day("US", dates, TODAY)
    assert latest == thu
    hol, _ = pc.calendar_issues("US", dates)
    assert pc.judge("US", ok_stats(weekend=1), hol, latest, None, TODAY) == [
        "weekend 1", "멈춤(마지막 날짜 2030-01-10, 평일 4일)"]


# run · main (가짜 conn)

FAKE_DB = "postgresql://FAKEUSER:FAKEPW@fake.invalid/db"
FORBIDDEN = (FAKE_DB, "FAKEPW", "TEST01", "FAKE1", "가짜종목A", "123.45", "67890")
NOW = datetime(2030, 1, 16, 17, 0, tzinfo=timezone.utc)  # NY 1/16 12:00, KST 1/17 02:00


class Boom(RuntimeError):
    pass


class RollbackBoom(ConnectionError):
    pass


class FakeCursor:
    def __init__(self, conn):
        self.conn = conn
        self._row = None
        self._rows: list = []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        c = self.conn
        c.executed.append((sql, dict(params or {})))
        if sql == pc.MARKET_SQL:
            m = params["market"]
            if c.query_error or m in c.fail_markets:
                raise Boom(f"query failed {FAKE_DB} TEST01 123.45")
            s = ok_stats()
            s.update(c.stats.get(m, {}))
            self._row = tuple(s[k] for k in pc.MARKET_COLUMNS)
        elif sql == pc.DATES_SQL:
            m = params["market"]
            d = pc.local_today(m, c.now) - timedelta(days=1)
            while d.weekday() >= 5:
                d -= timedelta(days=1)
            default = [d]
            self._rows = [(d,) for d in c.dates.get(m, default)]
        elif sql == pc.RUNS_SQL:
            self._row = c.runs.get(params["source"], (0, 0, None))
        else:
            raise AssertionError("모르는 SQL")

    def fetchone(self):
        return self._row

    def fetchall(self):
        return list(self._rows)


class FakeConn:
    def __init__(self, stats=None, dates=None, runs=None, fail_markets=(), query_error=False,
                 rollback_error=False, close_error=False, now=NOW):
        self.stats = stats or {}
        self.dates = dates or {}
        self.runs = runs or {}
        self.fail_markets = set(fail_markets)
        self.query_error = query_error
        self.rollback_error = rollback_error
        self.close_error = close_error
        self.now = now
        self.executed: list = []
        self.rollbacks = 0
        self.closed = 0

    def cursor(self):
        return FakeCursor(self)

    def commit(self):
        raise AssertionError("commit 호출")

    def rollback(self):
        self.rollbacks += 1
        if self.rollback_error:
            raise RollbackBoom(f"rollback failed {FAKE_DB}")

    def close(self):
        self.closed += 1
        if self.close_error:
            raise OSError(f"close failed {FAKE_DB}")

    def markets_queried(self):
        return [p["market"] for sql, p in self.executed if sql == pc.MARKET_SQL]


def collect():
    lines: list[str] = []
    return lines, lines.append


def assert_clean(text: str):
    for bad in FORBIDDEN:
        assert bad not in text


def use_fake_psycopg(monkeypatch, conn):
    monkeypatch.setitem(sys.modules, "psycopg", types.SimpleNamespace(connect=lambda url: conn))
    monkeypatch.setenv("DATABASE_URL", FAKE_DB)
    # main은 실제 지금 시각을 쓴다 → 실행 날짜의 실제 휴장일에 따라 결과가 바뀌지 않게 평일=거래일로 둔다.
    for m in pc.MARKETS:
        monkeypatch.setitem(pc.RULES[m], "is_session", lambda d: d.weekday() < 5)


def test_run_two_markets_ok_and_sql_sequence():
    conn = FakeConn(runs={"tiingo": (0, 3, NOW)})
    lines, out = collect()
    res = pc.run(conn, now=NOW, out=out)
    assert res == {"ok": 2, "problem": 0, "problems": {"KR": [], "US": []}}
    assert len(lines) == 3
    assert lines[0] == ("KR prices: 종목 2개, 전체 10행, 최근 7일 5행, 마지막 거래일 2030-01-16(평일 1일 전), "
                        "최근 수집 0회 중 실패 0 → 정상 (참고: 달력 밖 1일)")
    assert lines[1] == ("US prices: 종목 2개, 전체 10행, 최근 7일 5행, 마지막 거래일 2030-01-15(평일 1일 전), "
                        "최근 수집 3회 중 실패 0 → 정상")
    assert lines[-1] == "합계: 정상 2, 점검 0"
    assert_clean("\n".join(lines))
    sqls = [sql for sql, _ in conn.executed]
    assert sqls == [pc.MARKET_SQL, pc.DATES_SQL, pc.RUNS_SQL] * 2
    assert conn.rollbacks == 0


def test_run_params():
    conn = FakeConn()
    pc.run(conn, days=3, now=NOW, out=lambda *_: None)
    by = {}
    for sql, p in conn.executed:
        by.setdefault(sql, []).append(p)
    kr, us = by[pc.MARKET_SQL]
    assert kr["today"] == date(2030, 1, 17) and kr["since"] == date(2030, 1, 15) and kr["source"] == "data.go.kr"
    assert us["today"] == date(2030, 1, 16) and us["since"] == date(2030, 1, 14) and us["source"] == "tiingo"
    for p in by[pc.DATES_SQL]:
        assert set(p) == {"market"}   # 전체 이력: since·today 없음
    rkr, rus = by[pc.RUNS_SQL]
    assert rkr["source"] == "data.go.kr" and rus["source"] == "tiingo"
    assert rkr["since_ts"] == datetime(2030, 1, 15, 0, 0, tzinfo=ZoneInfo("Asia/Seoul"))
    assert rus["since_ts"] == datetime(2030, 1, 14, 0, 0, tzinfo=ZoneInfo("America/New_York"))
    for p in (rkr, rus):
        assert p["since_ts"].tzinfo is not None and p["since_ts"].hour == 0 and p["since_ts"].minute == 0
        assert p["now_ts"] is NOW


def test_run_holiday_after_last_day_reports_both():
    now = datetime(2030, 1, 3, 17, 0, tzinfo=timezone.utc)   # NY 1/3 목요일
    conn = FakeConn(dates={"US": [date(2029, 12, 27), US_HOLIDAY]}, runs={"tiingo": (1, 2, now)}, now=now)
    lines, out = collect()
    res = pc.run(conn, markets=("US",), now=now, out=out)
    assert res["problems"]["US"] == ["휴장일 1일(첫날 2030-01-01)", "멈춤(마지막 날짜 2029-12-27, 평일 5일)",
                                     "최근 수집 실패 1건"]
    assert lines[0].endswith("→ 점검: 휴장일 1일(첫날 2030-01-01) · 멈춤(마지막 날짜 2029-12-27, 평일 5일) "
                             "· 최근 수집 실패 1건")
    assert lines[-1] == "합계: 정상 0, 점검 1"


def test_run_naive_now_raises_before_sql():
    conn = FakeConn()
    calls = []
    with pytest.raises(ValueError):
        pc.run(conn, now=datetime(2030, 1, 2, 12, 0), out=calls.append)
    assert conn.executed == [] and calls == []


def test_run_query_error_rolls_back_and_continues():
    conn = FakeConn(fail_markets={"KR"})
    lines, out = collect()
    res = pc.run(conn, now=NOW, out=out)
    assert res == {"ok": 1, "problem": 1, "problems": {"KR": ["점검 실패(Boom)"], "US": []}}
    assert conn.rollbacks == 1
    assert conn.markets_queried() == ["KR", "US"]
    assert lines[0] == "KR prices: 점검 실패(Boom)"
    assert_clean("\n".join(lines))


def test_run_query_and_rollback_fail():
    conn = FakeConn(query_error=True, rollback_error=True)
    lines, out = collect()
    res = pc.run(conn, now=NOW, out=out)
    assert res == {"ok": 0, "problem": 2, "problems": {
        "KR": ["점검 실패(Boom)"], "US": ["점검 실패(연결 복구 실패)"]}}
    assert conn.markets_queried() == ["KR"]
    assert "연결 복구 실패(RollbackBoom)" in lines
    assert "US prices: 점검 실패(연결 복구 실패)" in lines
    assert lines[-1] == "합계: 정상 0, 점검 2"
    assert_clean("\n".join(lines))


# SQL 상수

def _select_items(sql: str) -> list[str]:
    body = norm(sql).split("select", 1)[1]
    depth, cur, items = 0, "", []
    i = 0
    while i < len(body):
        ch = body[i]
        if depth == 0 and body.startswith(" from ", i):
            break
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            items.append(cur.strip())
            cur = ""
        else:
            cur += ch
        i += 1
    items.append(cur.strip())
    return items


def test_sql_read_only_and_columns():
    m, d, r = norm(pc.MARKET_SQL), norm(pc.DATES_SQL), norm(pc.RUNS_SQL)
    for sql in (m, d, r):
        for word in ("insert", "update", "delete", "commit"):
            assert word not in sql
    for item in _select_items(pc.MARKET_SQL):
        assert item.startswith("count(")
    assert [x.split(" as ")[-1] for x in _select_items(pc.MARKET_SQL)] == list(pc.MARKET_COLUMNS)
    assert _select_items(pc.DATES_SQL) == ["distinct p.date"]
    assert "%(since)s" not in d and "%(today)s" not in d
    r_items = _select_items(pc.RUNS_SQL)
    assert [x.split(" as ")[-1] for x in r_items] == ["failed", "total", "last_at"]
    for sql in (m, d, r):
        for col in ("i.code", "i.name"):
            assert col not in sql
    for item in r_items:
        assert "error" not in item and "dataset" not in item
    assert "error" not in r and "dataset" not in r
    assert "started_at <= %(now_ts)s" in r and "started_at >= %(since_ts)s" in r
    assert "infinity" in m
    for col in ("open", "high", "low", "close", "adj_factor"):
        assert f"p.{col} > 0 and p.{col} < 'infinity'::float8" in m
    assert "p.volume >= 0 and p.volume < 'infinity'::float8" in m
    assert "extract(isodow from p.date) in (6, 7)" in m
    assert "p.date > %(today)s" in m
    assert "max(" not in m


def test_main_ok_returns_0(monkeypatch, capsys):
    conn = FakeConn(now=datetime.now(timezone.utc))
    use_fake_psycopg(monkeypatch, conn)
    assert pc.main([]) == 0
    out = capsys.readouterr()
    assert "합계: 정상 2, 점검 0" in out.out
    assert conn.closed == 1
    assert_clean(out.out + out.err)


def test_main_problem_returns_1(monkeypatch, capsys):
    conn = FakeConn(stats={"KR": {"bad_price": 1}}, now=datetime.now(timezone.utc))
    use_fake_psycopg(monkeypatch, conn)
    assert pc.main(["--markets", "KR", "--days", "3"]) == 1
    out = capsys.readouterr().out
    assert "bad_price 1" in out and "US prices" not in out and "최근 3일" in out
    assert conn.markets_queried() == ["KR"]


def test_main_without_database_url(monkeypatch, capsys):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert pc.main([]) == 0
    assert capsys.readouterr().out.strip() == "DATABASE_URL 없음 → 점검 건너뜀"


def test_main_db_connect_failure_returns_1(monkeypatch, capsys):
    def boom(url):
        raise RuntimeError(f"could not connect {url}")

    monkeypatch.setitem(sys.modules, "psycopg", types.SimpleNamespace(connect=boom))
    monkeypatch.setenv("DATABASE_URL", FAKE_DB)
    assert pc.main([]) == 1
    out = capsys.readouterr()
    assert "DB 연결 실패(RuntimeError)" in out.out
    assert_clean(out.out + out.err)


def test_main_all_fail_no_traceback(monkeypatch, capsys):
    conn = FakeConn(query_error=True, rollback_error=True, close_error=True)
    use_fake_psycopg(monkeypatch, conn)
    assert pc.main([]) == 1
    out = capsys.readouterr()
    assert "Traceback" not in out.out + out.err
    assert "합계: 정상 0, 점검 2" in out.out
    assert_clean(out.out + out.err)


@pytest.mark.parametrize("argv", [
    ["--days", "0"], ["--days", "90"], ["--days", "abc"], ["--markets", "JP"], ["--markets", "TEST01"],
    ["--days", FAKE_DB],
])
def test_main_arg_errors(monkeypatch, capsys, argv):
    monkeypatch.setenv("DATABASE_URL", FAKE_DB)
    with pytest.raises(SystemExit) as ei:
        pc.main(argv)
    assert ei.value.code == 2
    out = capsys.readouterr()
    assert out.err.strip() == pc.ARG_ERROR
    assert out.out == ""
    assert argv[1] not in out.out + out.err
    assert_clean(out.out + out.err)


# 문서

def test_data_sources_doc_mentions_prices_check():
    doc = (Path(__file__).resolve().parents[1] / "docs" / "DATA_SOURCES.md").read_text(encoding="utf-8")
    assert doc.count("prices_check") >= 2
    assert "python -m quant.ingest.prices_check --days 7" in doc
