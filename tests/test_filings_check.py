"""quant/ingest/filings_check.py 순수 함수·SQL 상수 테스트(인터넷·DB 없음, 합성 값만)."""
import re
import sys
import types
from datetime import date, datetime, timezone

import pytest

from quant.ingest import filings, filings_check as fc

TODAY = date(2030, 1, 16)  # 수요일(합성 날짜)


def ok_stats(**over):
    s = {"total": 10, "recent": 5, "latest_day": TODAY, "future": 0, "not_eod": 0,
         "bad_source": 0, "bad_kind": 0, "bad_code": 0, "bad_receipt": 0}
    s.update(over)
    return s


def norm(sql: str) -> str:
    return " ".join(sql.split()).lower()


# weekdays_after

def test_weekdays_after_boundaries():
    fri = date(2030, 1, 11)
    assert fri.weekday() == 4
    assert fc.weekdays_after(fri, fri) == 0
    assert fc.weekdays_after(fri, date(2030, 1, 14)) == 1          # 금 → 월
    assert fc.weekdays_after(fri, date(2030, 1, 18)) == 5          # 금 → 다음 금
    assert fc.weekdays_after(date(2030, 1, 18), fri) == 0          # a > b
    assert fc.weekdays_after(fri, date(2030, 1, 13)) == 0          # 금 → 일
    assert fc.weekdays_after(date(2030, 1, 7), date(2030, 1, 28)) == 15


# judge

def test_judge_ok_is_empty():
    assert fc.judge("KR", ok_stats(), None, TODAY) == []
    assert fc.judge("US", ok_stats(), ("success", datetime(2030, 1, 16, tzinfo=timezone.utc)), TODAY) == []


def test_judge_no_rows_only():
    assert fc.judge("KR", ok_stats(total=0, latest_day=None, future=3), ("failed", None), TODAY) == ["행 없음"]


def test_judge_count_items():
    assert fc.judge("KR", ok_stats(future=1), None, TODAY) == ["future 1"]
    assert fc.judge("KR", ok_stats(not_eod=2), None, TODAY) == ["not_eod 2"]
    assert fc.judge("US", ok_stats(bad_source=1, bad_kind=2, bad_code=3, bad_receipt=4), None, TODAY) == [
        "bad_source 1", "bad_kind 2", "bad_code 3", "bad_receipt 4"]


def test_judge_stale_boundary():
    # 수(TODAY) 기준: 지난 금 → 평일 3일(월·화·수) 정상, 지난 목 → 4일 멈춤(주말을 낌)
    assert fc.judge("KR", ok_stats(latest_day=date(2030, 1, 11)), None, TODAY) == []
    assert fc.judge("KR", ok_stats(latest_day=date(2030, 1, 10)), None, TODAY) == [
        "멈춤(마지막 접수일 2030-01-10, 평일 4일)"]
    # 주말 날짜에 마지막 접수: 토 → 수는 평일 3일 정상
    assert fc.judge("KR", ok_stats(latest_day=date(2030, 1, 12)), None, TODAY) == []
    # 평일만: 월 → 금은 4일 멈춤
    assert fc.judge("US", ok_stats(latest_day=date(2030, 1, 14)), None, date(2030, 1, 18)) == [
        "멈춤(마지막 접수일 2030-01-14, 평일 4일)"]


def test_judge_latest_none_is_stale():
    assert fc.judge("KR", ok_stats(latest_day=None, future=10), None, TODAY) == [
        "future 10", "멈춤(마지막 접수일 없음)"]


def test_judge_last_run_status():
    # KST로 바꾼 날짜: UTC 2030-01-15 15:00 = KST 2030-01-16
    at = datetime(2030, 1, 15, 15, 0, tzinfo=timezone.utc)
    assert fc.judge("KR", ok_stats(), ("failed", at), TODAY) == ["최근 수집 실패(2030-01-16)"]
    # NY로 바꾼 날짜: UTC 2030-01-16 04:59:59 = EST 2030-01-15
    at_us = datetime(2030, 1, 16, 4, 59, 59, tzinfo=timezone.utc)
    assert fc.judge("US", ok_stats(), ("failed", at_us), TODAY) == ["최근 수집 실패(2030-01-15)"]
    for status in ("running", "success", "partial"):
        assert fc.judge("KR", ok_stats(), (status, at), TODAY) == []
    assert fc.judge("KR", ok_stats(), None, TODAY) == []


# local_today

def test_local_today_kr():
    assert fc.local_today("KR", datetime(2030, 1, 16, 14, 59, 59, tzinfo=timezone.utc)) == date(2030, 1, 16)
    assert fc.local_today("KR", datetime(2030, 1, 16, 15, 0, 0, tzinfo=timezone.utc)) == date(2030, 1, 17)


def test_local_today_us_winter_and_summer():
    # 겨울(EST): UTC 이튿날 04:59:59 = NY 전날 23:59:59
    assert fc.local_today("US", datetime(2030, 1, 17, 4, 59, 59, tzinfo=timezone.utc)) == date(2030, 1, 16)
    assert fc.local_today("US", datetime(2030, 1, 17, 5, 0, 0, tzinfo=timezone.utc)) == date(2030, 1, 17)
    # 여름(EDT): UTC 이튿날 03:59:59 = NY 전날 23:59:59
    assert fc.local_today("US", datetime(2030, 7, 17, 3, 59, 59, tzinfo=timezone.utc)) == date(2030, 7, 16)
    assert fc.local_today("US", datetime(2030, 7, 17, 4, 0, 0, tzinfo=timezone.utc)) == date(2030, 7, 17)


def test_local_today_needs_aware():
    with pytest.raises(ValueError):
        fc.local_today("KR", datetime(2030, 1, 16, 12, 0))


# SQL 상수

def test_sql_read_only_and_columns():
    m, r = norm(fc.MARKET_SQL), norm(fc.RUNS_SQL)
    for sql in (m, r):
        for word in ("insert", "update", "delete"):
            assert word not in sql
    assert "error" not in r
    assert "order by started_at desc, id desc" in r
    assert "limit 1" in r
    assert "dataset = 'filings'" in r
    assert "title" not in m
    assert "%(now)s" not in m
    for col in fc.MARKET_COLUMNS:
        assert f" as {col}" in m
    for p in ("%(market)s", "%(tz)s", "%(today)s", "%(since)s", "%(source)s", "%(kinds)s",
              "%(code_re)s", "%(receipt_re)s"):
        assert p in m
    assert "d > %(today)s" in m
    assert "max(d) filter (where d <= %(today)s)" in m


# 규칙 표

def test_rules_match_filings_constants():
    assert fc.RULES["KR"]["kinds"] == list(filings.KR_KINDS.values())
    assert fc.RULES["US"]["kinds"] == sorted(filings.US_FORMS)
    assert fc.RULES["KR"]["run_source"] == filings.SOURCE_KR
    assert fc.RULES["US"]["run_source"] == filings.SOURCE_US
    assert (fc.RULES["KR"]["source"], fc.RULES["US"]["source"]) == ("opendart", "sec")
    assert set(fc.RULES) == set(filings.MARKETS)
    assert fc.STALE_WEEKDAYS == 3


def test_rules_regex():
    kr, us = fc.RULES["KR"], fc.RULES["US"]
    assert re.search(kr["code_re"], "TEST01")
    assert not re.search(kr["code_re"], "BAD")
    assert re.search(kr["receipt_re"], "20300116000001")
    assert not re.search(kr["receipt_re"], "TESTRCPT0001")
    assert re.search(us["receipt_re"], "0000000000-24-000001")
    assert not re.search(us["receipt_re"], "TESTRCPT0001")
    assert re.search(us["code_re"], "TEST")
    assert not re.search(us["code_re"], "")


# run · main (가짜 conn — 커서가 합성 집계 행을 돌려줌)

FAKE_DB = "postgresql://u:p@h/db"
FORBIDDEN = (FAKE_DB, "TEST01", "합성 공시", "20300116000001", "0000000000-30-000001", "TESTRCPT0001")
NOW = datetime(2030, 1, 16, 12, 0, tzinfo=timezone.utc)  # KST 1/16 21:00, NY 1/16 07:00


class Boom(RuntimeError):
    pass


class RollbackBoom(ConnectionError):
    pass


class FakeCursor:
    def __init__(self, conn):
        self.conn = conn
        self._row = None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        c = self.conn
        c.executed.append((sql, dict(params or {})))
        if sql == fc.MARKET_SQL:
            m = params["market"]
            if c.query_error or m in c.fail_markets:
                raise Boom(f"query failed {FAKE_DB} TEST01")
            s = {"total": 10, "recent": 5, "latest_day": params["today"], "future": 0, "not_eod": 0,
                 "bad_source": 0, "bad_kind": 0, "bad_code": 0, "bad_receipt": 0}
            s.update(c.stats.get(m, {}))
            self._row = tuple(s[k] for k in fc.MARKET_COLUMNS)
        elif sql == fc.RUNS_SQL:
            self._row = c.runs.get(params["source"])
        else:
            raise AssertionError("모르는 SQL")

    def fetchone(self):
        return self._row


class FakeConn:
    def __init__(self, stats=None, runs=None, fail_markets=(), query_error=False, rollback_error=False,
                 close_error=False):
        self.stats = stats or {}
        self.runs = runs or {}
        self.fail_markets = set(fail_markets)
        self.query_error = query_error
        self.rollback_error = rollback_error
        self.close_error = close_error
        self.executed: list = []
        self.commits = 0
        self.rollbacks = 0
        self.closed = 0

    def cursor(self):
        return FakeCursor(self)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1
        if self.rollback_error:
            raise RollbackBoom(f"rollback failed {FAKE_DB} TEST01")

    def close(self):
        self.closed += 1
        if self.close_error:
            raise OSError(f"close failed {FAKE_DB} TEST01")

    def markets_queried(self):
        return [p["market"] for sql, p in self.executed if sql == fc.MARKET_SQL]


def collect():
    lines: list[str] = []
    return lines, lines.append


def assert_clean(text: str):
    for bad in FORBIDDEN:
        assert bad not in text


def use_fake_psycopg(monkeypatch, conn):
    monkeypatch.setitem(sys.modules, "psycopg", types.SimpleNamespace(connect=lambda url: conn))
    monkeypatch.setenv("DATABASE_URL", FAKE_DB)


def assert_read_only(conn):
    for sql, _ in conn.executed:
        low = sql.lower()
        for word in ("insert", "update", "delete"):
            assert word not in low
    assert conn.commits == 0


def test_run_two_markets_ok():
    conn = FakeConn(runs={"opendart_filings": ("success", datetime(2030, 1, 16, 1, 0, tzinfo=timezone.utc))})
    lines, out = collect()
    res = fc.run(conn, now=NOW, out=out)
    assert res == {"ok": 2, "problem": 0, "problems": {"KR": [], "US": []}}
    assert sum(1 for x in lines if x.endswith("→ 정상")) == 2
    assert lines[0] == ("KR filings: 전체 10건, 최근 7일 5건, 마지막 접수일 2030-01-16(평일 0일 전), "
                        "최근 수집 success 2030-01-16 → 정상")
    assert lines[1].startswith("US filings: ") and "최근 수집 기록 없음" in lines[1]
    assert lines[-1] == "합계: 정상 2, 점검 0"
    assert_read_only(conn)
    assert conn.rollbacks == 0
    assert_clean("\n".join(lines))


def test_run_problem_line_and_latest_none():
    conn = FakeConn(stats={"US": {"latest_day": None, "future": 2}},
                    runs={"sec_filings": ("failed", None)})
    lines, out = collect()
    res = fc.run(conn, now=NOW, out=out)
    assert res["ok"] == 1 and res["problem"] == 1
    assert res["problems"]["US"] == ["future 2", "멈춤(마지막 접수일 없음)", "최근 수집 실패"]
    assert lines[1] == ("US filings: 전체 10건, 최근 7일 5건, 마지막 접수일 없음, 최근 수집 failed "
                        "→ 점검: future 2 · 멈춤(마지막 접수일 없음) · 최근 수집 실패")
    assert lines[-1] == "합계: 정상 1, 점검 1"


def test_run_params_use_local_today():
    # UTC 1/17 03:00 = KST 1/17 12:00, NY(EST) 1/16 22:00
    now = datetime(2030, 1, 17, 3, 0, tzinfo=timezone.utc)
    conn = FakeConn()
    fc.run(conn, days=3, now=now, out=lambda *_: None)
    p = {p["market"]: p for sql, p in conn.executed if sql == fc.MARKET_SQL}
    assert p["KR"]["today"] == date(2030, 1, 17) and p["KR"]["since"] == date(2030, 1, 15)
    assert p["US"]["today"] == date(2030, 1, 16) and p["US"]["since"] == date(2030, 1, 14)
    assert p["KR"]["tz"] == "Asia/Seoul" and p["US"]["tz"] == "America/New_York"
    assert p["KR"]["source"] == "opendart" and p["US"]["source"] == "sec"
    assert p["KR"]["kinds"] == fc.RULES["KR"]["kinds"]
    runs = [p["source"] for sql, p in conn.executed if sql == fc.RUNS_SQL]
    assert runs == ["opendart_filings", "sec_filings"]


def test_run_query_error_rolls_back_and_continues():
    conn = FakeConn(fail_markets={"KR"})
    lines, out = collect()
    res = fc.run(conn, now=NOW, out=out)
    assert res == {"ok": 1, "problem": 1, "problems": {"KR": ["점검 실패(Boom)"], "US": []}}
    assert conn.rollbacks == 1
    assert conn.markets_queried() == ["KR", "US"]
    assert lines[0] == "KR filings: 점검 실패(Boom)"
    assert lines[-1] == "합계: 정상 1, 점검 1"
    assert_clean("\n".join(lines))
    assert_read_only(conn)


def test_run_query_and_rollback_fail():
    conn = FakeConn(query_error=True, rollback_error=True)
    lines, out = collect()
    res = fc.run(conn, now=NOW, out=out)
    assert res == {"ok": 0, "problem": 2, "problems": {
        "KR": ["점검 실패(Boom)"], "US": ["점검 실패(연결 복구 실패)"]}}
    assert conn.markets_queried() == ["KR"]
    assert all(p.get("market") != "US" for _, p in conn.executed)
    assert conn.rollbacks == 1
    assert "연결 복구 실패(RollbackBoom)" in lines
    assert "US filings: 점검 실패(연결 복구 실패)" in lines
    assert lines[-1] == "합계: 정상 0, 점검 2"
    assert_clean("\n".join(lines))
    assert_read_only(conn)


def test_main_ok_returns_0(monkeypatch, capsys):
    conn = FakeConn()
    use_fake_psycopg(monkeypatch, conn)
    assert fc.main([]) == 0
    out = capsys.readouterr()
    assert "합계: 정상 2, 점검 0" in out.out
    assert conn.closed == 1
    assert_read_only(conn)
    assert_clean(out.out + out.err)


def test_main_problem_returns_1(monkeypatch, capsys):
    conn = FakeConn(stats={"KR": {"bad_code": 1}})
    use_fake_psycopg(monkeypatch, conn)
    assert fc.main([]) == 1
    assert "합계: 정상 1, 점검 1" in capsys.readouterr().out


def test_main_all_fail_no_traceback(monkeypatch, capsys):
    conn = FakeConn(query_error=True, rollback_error=True, close_error=True)
    use_fake_psycopg(monkeypatch, conn)
    assert fc.main([]) == 1  # SystemExit·예외 없이 반환
    out = capsys.readouterr()
    assert "Traceback" not in out.out + out.err
    assert "합계: 정상 0, 점검 2" in out.out
    assert conn.closed == 1
    for text in (out.out, out.err):
        assert FAKE_DB not in text and "TEST01" not in text
    assert_clean(out.out + out.err)


def test_main_markets_kr_only(monkeypatch, capsys):
    conn = FakeConn()
    use_fake_psycopg(monkeypatch, conn)
    assert fc.main(["--markets", "KR", "--days", "3"]) == 0
    assert conn.markets_queried() == ["KR"]
    assert all(p.get("source") != "sec_filings" for _, p in conn.executed)
    out = capsys.readouterr().out
    assert "US filings" not in out and "최근 3일" in out


def test_main_without_database_url(monkeypatch, capsys):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert fc.main([]) == 0
    assert capsys.readouterr().out.strip() == "DATABASE_URL 없음 → 점검 건너뜀"


def test_main_db_connect_failure_returns_1(monkeypatch, capsys):
    def boom(url):
        raise RuntimeError(f"could not connect {url}")

    monkeypatch.setitem(sys.modules, "psycopg", types.SimpleNamespace(connect=boom))
    monkeypatch.setenv("DATABASE_URL", FAKE_DB)
    assert fc.main([]) == 1
    out = capsys.readouterr()
    assert "DB 연결 실패(RuntimeError)" in out.out
    assert_clean(out.out + out.err)


@pytest.mark.parametrize("argv,secret", [
    (["--days", "0"], None),
    (["--days", "90"], None),
    (["--days", "x"], None),
    (["--markets", "KR,JP"], "JP"),
    (["--markets", "TEST01"], "TEST01"),
    (["--days", FAKE_DB], FAKE_DB),
    (["--db=" + FAKE_DB], FAKE_DB),
    (["TEST01"], "TEST01"),
])
def test_main_arg_errors(monkeypatch, capsys, argv, secret):
    monkeypatch.setenv("DATABASE_URL", FAKE_DB)
    with pytest.raises(SystemExit) as ei:
        fc.main(argv)
    assert ei.value.code == 2
    out = capsys.readouterr()
    assert out.err.strip() == fc.ARG_ERROR
    assert out.out == ""
    for value in argv:
        if value.startswith("--") and "=" not in value:
            continue
        assert value not in out.out and value not in out.err
    if secret:
        assert secret not in out.out + out.err
    assert_clean(out.out + out.err)
