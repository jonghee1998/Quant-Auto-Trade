"""quant/ingest/coverage_check.py 순수 함수·SQL 상수·명령 테스트(인터넷·DB 없음, 가짜 코드·합성 날짜만)."""
import sys
import types
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from quant.ingest import coverage_check as cc
from quant.ingest import filings_check as fc
from quant.ingest import prices_check as pc
from quant.ingest import sources as S
from quant.ingest import universe as U
from quant.kr_calendar import KR_MAX_YEAR, KR_MIN_YEAR, is_kr_session
from quant.market_calendar import MAX_YEAR, MIN_YEAR, is_us_session

TODAY = date(2030, 1, 16)  # 수요일(합성 날짜, 미국 달력 범위 안)
NOW = datetime(2030, 1, 16, 17, 0, tzinfo=timezone.utc)  # NY 1/16 12:00, KST 1/17 02:00
FAKE_DB = "postgresql://FAKEUSER:FAKEPW@fake.invalid/db"
SECRET_TEXTS = (FAKE_DB, "FAKEPW", "123.45", "67890")
T2 = ("TEST01", "TEST02")


def norm(sql: str) -> str:
    return " ".join(sql.split()).lower()


def rows_of(**codes):
    return [(c, d) for c, d in codes.items()]


def us_holiday_in(year: int, month: int) -> date:
    """그 달의 마지막 확인된 미국 평일 휴장일(달력 함수로 계산, 하드코딩 없음)."""
    end = date(year, month, 28)
    hs = [d for d in cc.confirmed_holidays("US", end) if d.year == year and d.month == month]
    assert hs
    return hs[-1]


def session_before(d: date, market="US") -> date:
    d -= timedelta(days=1)
    while d.weekday() >= 5 or not pc.RULES[market]["is_session"](d):
        d -= timedelta(days=1)
    return d


def session_after(d: date, market="US") -> date:
    d += timedelta(days=1)
    while d.weekday() >= 5 or not pc.RULES[market]["is_session"](d):
        d += timedelta(days=1)
    return d


# 대상·재사용

def test_default_targets_match_constants():
    assert cc.TARGETS["US"] == tuple(dict.fromkeys(U.US_ETFS + U.US_STOCKS + U.LEDGER_ONLY))
    assert set(cc.TARGETS["US"]) == set(U.US_ETFS + U.US_STOCKS + U.LEDGER_ONLY)
    assert len(cc.TARGETS["US"]) == len(set(cc.TARGETS["US"]))
    assert not set(U.US_HISTORY) & set(cc.TARGETS["US"])
    assert cc.TARGETS["KR"] == tuple(S.KR_INDEXES)
    assert cc.MARKETS == ("KR", "US") and cc.MAX_DAYS == 89


def test_reuse_rules():
    assert cc.STALE_WEEKDAYS == pc.STALE_WEEKDAYS == 3
    assert cc.last_trading_day is pc.last_trading_day
    assert cc.local_today is fc.local_today and cc.weekdays_after is fc.weekdays_after
    assert cc.RULES is pc.RULES
    assert not hasattr(cc, "DATE_DEPTH")


# confirmed_holidays

@pytest.mark.parametrize("market,is_session,lo,hi,today", [
    ("US", is_us_session, MIN_YEAR, MAX_YEAR, date(2003, 3, 1)),
    ("US", is_us_session, MIN_YEAR, MAX_YEAR, TODAY),
    ("KR", is_kr_session, KR_MIN_YEAR, KR_MAX_YEAR, date(2025, 6, 30)),
    ("KR", is_kr_session, KR_MIN_YEAR, KR_MAX_YEAR, date(KR_MAX_YEAR + 3, 1, 5)),
])
def test_confirmed_holidays_matches_calendar(market, is_session, lo, hi, today):
    got = cc.confirmed_holidays(market, today)
    assert got == sorted(got) and len(got) == len(set(got))
    for d in got:
        assert d <= today and d.weekday() < 5 and lo <= d.year <= hi and not is_session(d)
    expected = []
    d = date(lo, 1, 1)
    while d <= min(today, date(hi, 12, 31)):
        if d.weekday() < 5:
            try:
                if not is_session(d):
                    expected.append(d)
            except ValueError:
                pass
        d += timedelta(days=1)
    assert got == expected and got


def test_confirmed_holidays_before_calendar_is_empty():
    assert cc.confirmed_holidays("US", date(MIN_YEAR - 1, 12, 31)) == []
    assert cc.confirmed_holidays("KR", date(KR_MIN_YEAR - 1, 6, 1)) == []


def test_confirmed_holidays_skips_session_error(monkeypatch):
    def boom(d):
        if d.day == 2:
            raise ValueError("지원하지 않음")
        return d.day != 3

    monkeypatch.setitem(pc.RULES["US"], "is_session", boom)
    got = cc.confirmed_holidays("US", date(MIN_YEAR, 1, 31))
    assert got and all(d.day == 3 for d in got)
    assert all(d.day != 2 for d in got)


# judge

def test_judge_all_fresh_ok():
    p, ref, last = cc.judge("US", T2, rows_of(TEST01="2030-01-15", TEST02="2030-01-16"), TODAY)
    assert p == [] and ref == TODAY and last == {"TEST01": date(2030, 1, 15), "TEST02": TODAY}


def test_judge_one_missing():
    p, ref, _ = cc.judge("US", T2, rows_of(TEST01="2030-01-16"), TODAY)
    assert p == ["없음 1개(TEST02)"] and ref == TODAY


def test_judge_stale_boundary_and_weekend():
    p, _, _ = cc.judge("US", T2, rows_of(TEST01="2030-01-16", TEST02="2030-01-10"), TODAY)
    assert p == ["뒤처짐 1개(TEST02 마지막 2030-01-10 평일 4일)"]
    # 금 → 수: 주말을 끼고 평일 3일 = 정상
    p, _, _ = cc.judge("US", T2, rows_of(TEST01="2030-01-16", TEST02="2030-01-11"), TODAY)
    assert p == []
    assert fc.weekdays_after(date(2030, 1, 11), TODAY) == 3


def test_judge_all_missing():
    p, ref, last = cc.judge("US", T2, [], TODAY)
    assert p == ["없음 2개(TEST01,TEST02)"] and ref is None and last == {"TEST01": None, "TEST02": None}


def test_judge_only_out_of_target_rows_means_all_missing():
    p, ref, last = cc.judge("US", T2, rows_of(ZZOTHER="2030-01-16"), TODAY)
    assert p == ["없음 2개(TEST01,TEST02)"] and ref is None
    assert "ZZOTHER" not in " ".join(p) and "ZZOTHER" not in last


def test_judge_out_of_target_rows_ignored_for_ref():
    p, ref, _ = cc.judge("US", T2, rows_of(TEST01="2030-01-09", TEST02="2030-01-10", ZZOTHER="2030-01-16"),
                         TODAY)
    assert ref == date(2030, 1, 10) and p == []


def test_judge_empty_targets():
    assert cc.judge("US", (), rows_of(ZZOTHER="2030-01-16"), TODAY) == ([], None, {})


def test_judge_more_than_ten():
    codes = tuple(f"TEST{i:02d}" for i in range(1, 14))
    rows = [("TEST01", "2030-01-16")] + [(c, "2030-01-02") for c in codes[1:]]
    p, _, _ = cc.judge("US", codes, rows, TODAY)
    assert len(p) == 1 and p[0].startswith("뒤처짐 12개(TEST02 마지막 2030-01-02 평일 10일, ")
    assert p[0].endswith("TEST11 마지막 2030-01-02 평일 10일 외 2개)") and "TEST12" not in p[0]
    p, _, _ = cc.judge("US", codes, [], TODAY)
    assert p == ["없음 13개(TEST01,TEST02,TEST03,TEST04,TEST05,TEST06,TEST07,TEST08,TEST09,TEST10 외 3개)"]


def test_judge_future_only_is_missing():
    p, ref, _ = cc.judge("US", T2, rows_of(TEST01="2030-01-16", TEST02="2030-01-17"), TODAY)
    assert p == ["없음 1개(TEST02)"] and ref == TODAY


def test_judge_accepts_date_objects():
    p, ref, _ = cc.judge("US", T2, [("TEST01", TODAY), ("TEST02", TODAY)], TODAY)
    assert p == [] and ref == TODAY


def test_judge_later_holiday_row_does_not_move_ref():
    h = us_holiday_in(2030, 1)
    base = session_before(h - timedelta(days=5))
    today = session_after(h)
    assert fc.weekdays_after(base, h) > cc.STALE_WEEKDAYS
    rows = [("TEST01", base.isoformat()), ("TEST02", base.isoformat()), ("TEST02", h.isoformat())]
    p, ref, last = cc.judge("US", T2, rows, today)
    assert ref == base and p == [] and last["TEST02"] == base


def test_judge_holiday_last_row_reveals_stale():
    h = us_holiday_in(2030, 1)
    early = session_before(h - timedelta(days=5))
    late = session_after(h)
    today = late
    assert fc.weekdays_after(early, late) > cc.STALE_WEEKDAYS
    assert fc.weekdays_after(h, late) <= cc.STALE_WEEKDAYS
    rows = [("TEST01", late.isoformat()), ("TEST02", early.isoformat()), ("TEST02", h.isoformat())]
    p, ref, last = cc.judge("US", T2, rows, today)
    gap = fc.weekdays_after(early, late)
    assert ref == late and last["TEST02"] == early
    assert p == [f"뒤처짐 1개(TEST02 마지막 {early.isoformat()} 평일 {gap}일)"]


# SQL 상수

def test_coverage_sql_shape():
    s = norm(cc.COVERAGE_SQL)
    assert "p.date <> all(%(holidays)s)" in s
    assert "i.code = any(%(codes)s)" in s and "i.market = %(market)s" in s
    assert "p.date <= %(today)s" in s and "extract(isodow from p.date) not in (6, 7)" in s
    assert "join prices_daily p on p.instrument_id = i.id" in s
    assert "to_char(max(p.date), 'yyyy-mm-dd') as day" in s
    assert "group by i.code" in s and "order by i.code" in s
    for bad in ("limit", "row_number", "depth", "offset", "insert", "update", "delete", "commit", " set ",
                "close", "volume", "name", "source", "open", "high", "low", "adj_factor"):
        assert bad not in s
    select_part = s.split(" from ")[0]
    assert select_part == "select i.code, to_char(max(p.date), 'yyyy-mm-dd') as day"


# run · main (가짜 conn)

class Boom(RuntimeError):
    pass


class RollbackBoom(ConnectionError):
    pass


class FakeCursor:
    def __init__(self, conn):
        self.conn = conn
        self._rows: list = []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        c = self.conn
        assert sql == cc.COVERAGE_SQL
        c.executed.append((sql, dict(params or {})))
        m = params["market"]
        if c.query_error or m in c.fail_markets:
            raise Boom(f"query failed {FAKE_DB} 123.45")
        if m in c.rows:
            self._rows = list(c.rows[m])
        else:  # 기본: 대상마다 오늘 이하 마지막 유효 평일
            d = params["today"]
            hol = set(params["holidays"])
            while d.weekday() >= 5 or d in hol:
                d -= timedelta(days=1)
            self._rows = [(code, d.isoformat()) for code in params["codes"]]

    def fetchall(self):
        return list(self._rows)


class FakeConn:
    def __init__(self, rows=None, fail_markets=(), query_error=False, rollback_error=False, close_error=False):
        self.rows = rows or {}
        self.fail_markets = set(fail_markets)
        self.query_error = query_error
        self.rollback_error = rollback_error
        self.close_error = close_error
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


FAKE_TARGETS = {"US": T2, "KR": ("TESTIDX",)}


def collect():
    lines: list[str] = []
    return lines, lines.append


def assert_clean(text: str):
    for bad in SECRET_TEXTS:
        assert bad not in text


def test_run_ok_and_params():
    conn = FakeConn()
    lines, out = collect()
    r = cc.run(conn, now=NOW, out=out, targets=FAKE_TARGETS)
    assert r == {"ok": 2, "problem": 0, "problems": {"KR": [], "US": []}}
    assert [p["market"] for _, p in conn.executed] == ["KR", "US"]
    for _, p in conn.executed:
        m = p["market"]
        today = fc.local_today(m, NOW)
        assert p["today"] == today and p["codes"] == list(FAKE_TARGETS[m])
        assert p["holidays"] == cc.confirmed_holidays(m, today)
    assert lines[1].startswith("US coverage: 대상 2개, 기준일 2030-01-16, 최근 7일 안에 마지막 날짜가 있는 대상 2개")
    assert lines[1].endswith("→ 정상")
    assert lines[-1] == "합계: 정상 2, 점검 0"


def test_run_problems_and_out_of_target_code_hidden():
    conn = FakeConn(rows={"US": [("ZZOTHER", "2030-01-16")], "KR": []})
    lines, out = collect()
    r = cc.run(conn, now=NOW, out=out, targets=FAKE_TARGETS)
    assert r["problems"] == {"KR": ["없음 1개(TESTIDX)"], "US": ["없음 2개(TEST01,TEST02)"]}
    text = "\n".join(lines)
    assert "ZZOTHER" not in text
    assert "US coverage: 대상 2개, 기준일 없음, 최근 7일 안에 마지막 날짜가 있는 대상 0개 → 점검: 없음 2개(TEST01,TEST02)" in text
    assert lines[-1] == "합계: 정상 0, 점검 2"


def test_run_recent_count_uses_days():
    conn = FakeConn(rows={"US": [("TEST01", "2030-01-16"), ("TEST02", "2030-01-14")]})
    lines, out = collect()
    cc.run(conn, markets=("US",), days=2, now=NOW, out=out, targets=FAKE_TARGETS)
    assert "최근 2일 안에 마지막 날짜가 있는 대상 1개 → 정상" in lines[0]


def test_run_empty_targets_no_sql():
    conn = FakeConn()
    lines, out = collect()
    r = cc.run(conn, now=NOW, out=out, targets={"US": ()})
    assert r["problem"] == 0 and r["ok"] == 2 and conn.executed == []
    assert lines[0] == "KR coverage: 대상 0개, 기준일 없음, 최근 7일 안에 마지막 날짜가 있는 대상 0개 → 정상 (참고: 대상 없음)"


def test_run_targets_none_reads_module_global(monkeypatch):
    monkeypatch.setattr(cc, "TARGETS", {"US": ("TEST09",), "KR": ()})
    conn = FakeConn()
    lines, out = collect()
    cc.run(conn, now=NOW, out=out)
    assert [p["codes"] for _, p in conn.executed] == [["TEST09"]]


def test_run_query_error():
    conn = FakeConn(fail_markets={"KR"})
    lines, out = collect()
    r = cc.run(conn, now=NOW, out=out, targets=FAKE_TARGETS)
    assert lines[0] == "KR coverage: 점검 실패(Boom)"
    assert r["problems"]["KR"] == ["점검 실패(Boom)"] and r["problems"]["US"] == []
    assert conn.rollbacks == 1 and r == {"ok": 1, "problem": 1, "problems": r["problems"]}
    assert_clean("\n".join(lines))
    assert "query failed" not in "\n".join(lines)


def test_run_rollback_failure():
    conn = FakeConn(query_error=True, rollback_error=True)
    lines, out = collect()
    r = cc.run(conn, now=NOW, out=out, targets=FAKE_TARGETS)
    assert lines == ["KR coverage: 점검 실패(Boom)", "연결 복구 실패(RollbackBoom)",
                     "US coverage: 점검 실패(연결 복구 실패)", "합계: 정상 0, 점검 2"]
    assert r["problems"]["US"] == ["점검 실패(연결 복구 실패)"]
    assert len(conn.executed) == 1


def test_run_naive_now_raises_before_sql():
    conn = FakeConn()
    with pytest.raises(ValueError):
        cc.run(conn, now=datetime(2030, 1, 16, 12, 0), out=lambda s: None, targets=FAKE_TARGETS)
    assert conn.executed == []


def use_fake_psycopg(monkeypatch, conn):
    monkeypatch.setitem(sys.modules, "psycopg", types.SimpleNamespace(connect=lambda url: conn))
    monkeypatch.setenv("DATABASE_URL", FAKE_DB)
    monkeypatch.setattr(cc, "TARGETS", FAKE_TARGETS)


def test_main_ok_returns_0(monkeypatch, capsys):
    conn = FakeConn()
    use_fake_psycopg(monkeypatch, conn)
    assert cc.main([]) == 0
    out = capsys.readouterr()
    assert "합계: 정상 2, 점검 0" in out.out and conn.closed == 1
    assert_clean(out.out + out.err)


def test_main_problem_returns_1(monkeypatch, capsys):
    conn = FakeConn(rows={"KR": []})
    use_fake_psycopg(monkeypatch, conn)
    assert cc.main(["--markets", "KR", "--days", "3"]) == 1
    out = capsys.readouterr().out
    assert "없음 1개(TESTIDX)" in out and "US coverage" not in out and "최근 3일" in out


def test_main_without_database_url(monkeypatch, capsys):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert cc.main([]) == 0
    assert capsys.readouterr().out.strip() == "DATABASE_URL 없음 → 점검 건너뜀"


def test_main_db_connect_failure_returns_1(monkeypatch, capsys):
    def boom(url):
        raise RuntimeError(f"could not connect {url}")

    monkeypatch.setitem(sys.modules, "psycopg", types.SimpleNamespace(connect=boom))
    monkeypatch.setenv("DATABASE_URL", FAKE_DB)
    assert cc.main([]) == 1
    out = capsys.readouterr()
    assert "DB 연결 실패(RuntimeError)" in out.out
    assert_clean(out.out + out.err)


def test_main_all_fail_close_error(monkeypatch, capsys):
    conn = FakeConn(query_error=True, rollback_error=True, close_error=True)
    use_fake_psycopg(monkeypatch, conn)
    assert cc.main([]) == 1
    out = capsys.readouterr()
    assert "Traceback" not in out.out + out.err
    assert "합계: 정상 0, 점검 2" in out.out and "연결 닫기 실패(OSError)" in out.out
    assert_clean(out.out + out.err)


@pytest.mark.parametrize("argv", [
    ["--days", "0"], ["--days", "90"], ["--days", "abc"], ["--markets", "JP"], ["--markets", "TEST01"],
    ["--days", FAKE_DB],
])
def test_main_arg_errors(monkeypatch, capsys, argv):
    monkeypatch.setenv("DATABASE_URL", FAKE_DB)
    with pytest.raises(SystemExit) as ei:
        cc.main(argv)
    assert ei.value.code == 2
    out = capsys.readouterr()
    assert out.err.strip() == cc.ARG_ERROR and out.out == ""
    assert argv[1] not in out.out + out.err


# 문서

def test_data_sources_doc_mentions_coverage_check():
    doc = (Path(__file__).resolve().parents[1] / "docs" / "DATA_SOURCES.md").read_text(encoding="utf-8")
    i = doc.index("python -m quant.ingest.coverage_check")
    assert doc.index("python -m quant.ingest.detail_check") < i < doc.index("**점검 한 번에**")
    assert "**종목별 시세 점검**" in doc
    assert "python -m quant.ingest.coverage_check --days 7" in doc
