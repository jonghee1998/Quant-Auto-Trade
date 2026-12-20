"""quant/ingest/fundamentals_check.py 규칙·SQL 상수·순수 함수·명령 테스트(인터넷·DB 없음, 합성 값만)."""
import sys
import types
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from quant.ingest import dart, sec
from quant.ingest import filings_check as fc
from quant.ingest import fundamentals_check as fu

TODAY = date(2030, 1, 16)  # 합성 날짜


def ok_stats(**over):
    s = {k: 0 for k in fu.MARKET_COLUMNS}
    s.update(total=10, recent=3, codes=2)
    s.update(over)
    return s


def all_concepts(market, n=1):
    return {c: n for c in fu.RULES[market]["required_concepts"]}


def norm(sql: str) -> str:
    return " ".join(sql.split()).lower()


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


ALL_SQL = (fu.MARKET_SQL, fu.CONCEPT_SQL, fu.LATEST_SQL, fu.RUNS_SQL)


# 규칙 표

def test_rules_from_collectors():
    assert fu.MARKETS == ("KR", "US")
    us, kr = fu.RULES["US"], fu.RULES["KR"]
    assert us["main_source"] == "sec" and kr["main_source"] == "opendart"
    assert us["allowed"] == {"sec": (set(sec.CONCEPTS), None)}
    assert kr["allowed"] == {"opendart": (set(dart.ACCOUNTS.values()), "KRW"),
                             "data.go.kr": ({"shares"}, "shares")}
    assert us["required_concepts"] == set(sec.CONCEPTS)
    assert kr["required_concepts"] == set(dart.ACCOUNTS.values())
    assert "net_income" in kr["required_concepts"]
    assert us["stale_days"] == 100 and kr["stale_days"] == 130
    assert kr["code_re"] == "^[0-9A-Z]{6}$" and us["code_re"] is None
    for m in fu.MARKETS:
        assert fu.RULES[m]["tz"] == fc.RULES[m]["tz"]
    assert fu.local_today is fc.local_today and fu.weekdays_after is fc.weekdays_after


# judge

@pytest.mark.parametrize("market", fu.MARKETS)
def test_judge_ok(market):
    assert fu.judge(market, ok_stats(), all_concepts(market), TODAY, {"failed": 0, "total": 3}, TODAY) == []


@pytest.mark.parametrize("item", list(fu.MARKET_COLUMNS[3:]))
def test_judge_each_violation(item):
    assert "bad_shares" in fu.MARKET_COLUMNS
    got = fu.judge("KR", ok_stats(**{item: 2}), all_concepts("KR"), TODAY, None, TODAY)
    assert got == [f"{item} 2"]


def test_judge_bad_shares():
    assert fu.judge("KR", ok_stats(bad_shares=1), all_concepts("KR"), TODAY, None, TODAY) == ["bad_shares 1"]


def test_judge_no_rows_with_failures():
    got = fu.judge("US", {"total": 0}, {}, None, {"failed": 3, "total": 4}, TODAY)
    assert got == ["행 없음", "최근 수집 실패 3건"]


def test_judge_failures():
    got = fu.judge("KR", ok_stats(), all_concepts("KR"), TODAY, {"failed": 1, "total": 5}, TODAY)
    assert got == ["최근 수집 실패 1건"]


def test_judge_missing_net_income():
    counts = all_concepts("KR")
    counts["net_income"] = 0
    assert fu.judge("KR", ok_stats(), counts, TODAY, None, TODAY) == ["개념 없음(net_income)"]
    del counts["net_income"]
    assert fu.judge("KR", ok_stats(), counts, TODAY, None, TODAY) == ["개념 없음(net_income)"]


def test_judge_missing_sorted_and_unknown_ignored():
    counts = {"가짜개념X": 5, "revenue": 1}
    got = fu.judge("US", ok_stats(), counts, TODAY, None, TODAY)
    missing = sorted(set(sec.CONCEPTS) - {"revenue"})
    assert got == [f"개념 없음({','.join(missing)})"]
    assert "가짜개념X" not in got[0]


@pytest.mark.parametrize("market", fu.MARKETS)
def test_judge_stale_boundary(market):
    n = fu.RULES[market]["stale_days"]
    c = all_concepts(market)
    assert fu.judge(market, ok_stats(), c, TODAY - timedelta(days=n), None, TODAY) == []
    last = TODAY - timedelta(days=n + 1)
    assert fu.judge(market, ok_stats(), c, last, None, TODAY) == [f"멈춤(마지막 접수일 {last.isoformat()}, {n + 1}일)"]
    assert fu.judge(market, ok_stats(), c, None, None, TODAY) == ["멈춤(마지막 접수일 없음)"]


# concept_summary

def test_concept_summary_only_required():
    counts = {"revenue": 3, "net_income": 2, "가짜개념X": 9}
    s = fu.concept_summary("KR", counts)
    assert "가짜개념X" not in s and "9" not in s
    assert s == ", ".join(f"{c} {counts.get(c, 0)}" for c in sorted(dart.ACCOUNTS.values()))
    assert "net_income 2" in s and "assets 0" in s
    us = fu.concept_summary("US", {})
    assert us == ", ".join(f"{c} 0" for c in sorted(sec.CONCEPTS))


# SQL

def test_sql_read_only_and_columns():
    for sql in ALL_SQL:
        low = norm(sql)
        for word in ("insert", "update", "delete", "commit", "truncate", "alter", "drop"):
            assert word not in low
    m_items = _select_items(fu.MARKET_SQL)
    for item in m_items:
        assert item.startswith("count(")
    assert [x.split(" as ")[-1] for x in m_items] == list(fu.MARKET_COLUMNS)
    assert _select_items(fu.CONCEPT_SQL) == ["concept", "count(*) as n"]
    assert _select_items(fu.LATEST_SQL) == ["max(filed_date) as latest"]
    r_items = _select_items(fu.RUNS_SQL)
    assert [x.split(" as ")[-1] for x in r_items] == ["failed", "total", "last_at"]
    r = norm(fu.RUNS_SQL)
    assert "error" not in r and "dataset" not in r
    assert "source = %(source)s" in r and "started_at between %(since_ts)s and %(now_ts)s" in r
    forbidden = {"code", "value", "form", "fiscal_period", "error", "dataset", "*", "f.*"}
    for sql in ALL_SQL:
        for item in _select_items(sql):
            expr = item.split(" as ")[0].strip()
            assert expr not in forbidden
            assert not expr.endswith(".*")
            # code·value는 count 집계 안에서만
            if "code" in expr.replace("code_re", "") or "value" in expr:
                assert expr.startswith("count(")
    for sql in (fu.CONCEPT_SQL, fu.LATEST_SQL):
        low = norm(sql)
        assert "filed_date <= %(today)s" in low and "source = %(source)s" in low


def test_market_sql_expressions():
    m = norm(fu.MARKET_SQL)
    assert "filed_date > %(today)s" in m
    assert "period_end > filed_date" in m
    assert "period_start is not null and period_start >= period_end" in m
    assert "period_days <> coalesce(period_end - period_start, 0)" in m
    assert "not (value > '-infinity'::float8 and value < 'infinity'::float8)" in m
    assert "concept <> all(%(opendart_concepts)s::text[])" in m
    assert "code !~ %(code_re)s::text" in m
    shares = m.split(") as bad_code,", 1)[1]
    for frag in ("source = 'data.go.kr'", "period_start is not null", "period_end <> filed_date",
                 "period_days <> 0"):
        assert frag in shares
    assert shares.rstrip().split(" from ")[0].endswith("as bad_shares")


def test_market_params():
    since = TODAY - timedelta(days=6)
    kr = fu.market_params("KR", TODAY, since)
    assert kr["market"] == "KR" and kr["today"] == TODAY and kr["since"] == since
    assert kr["source"] == "opendart" and kr["sources"] == ["data.go.kr", "opendart"]
    assert kr["opendart_concepts"] == sorted(dart.ACCOUNTS.values()) and kr["opendart_unit"] == "KRW"
    assert kr["datagokr_concepts"] == ["shares"] and kr["datagokr_unit"] == "shares"
    assert kr["sec_concepts"] is None and kr["code_re"] == "^[0-9A-Z]{6}$"
    us = fu.market_params("US", TODAY, since)
    assert us["source"] == "sec" and us["sources"] == ["sec"]
    assert us["sec_concepts"] == sorted(sec.CONCEPTS)
    assert us["opendart_concepts"] is None and us["opendart_unit"] is None
    assert us["datagokr_concepts"] is None and us["datagokr_unit"] is None and us["code_re"] is None
    for p in (kr, us):
        for name in ("market", "today", "since", "source", "sources", "code_re", "sec_concepts",
                     "opendart_concepts", "datagokr_concepts", "opendart_unit", "datagokr_unit"):
            assert f"%({name})s" in fu.MARKET_SQL + fu.CONCEPT_SQL + fu.LATEST_SQL
            assert name in p


def test_runs_params():
    a = datetime(2030, 1, 10, tzinfo=timezone.utc)
    b = datetime(2030, 1, 16, tzinfo=timezone.utc)
    assert fu.runs_params("US", a, b) == {"source": "sec", "since_ts": a, "now_ts": b}
    assert fu.runs_params("KR", a, b) == {"source": "opendart", "since_ts": a, "now_ts": b}


# ---- run · main (가짜 conn) ------------------------------------------------------

FAKE_DB = "postgres://user:pw@host/db"
FORBIDDEN = (FAKE_DB, "user:pw", "TEST01", "TEST", "1234567.5", "가짜개념X")
NOW = datetime(2024, 1, 18, 3, 0, tzinfo=timezone.utc)  # KST 1/18 12:00, NY 1/17 22:00
KR_TODAY, US_TODAY = date(2024, 1, 18), date(2024, 1, 17)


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
        c.calls.append(("execute", sql, dict(params or {})))
        if sql == fu.SNAPSHOT_SQL:
            assert params is None
            return
        if sql == fu.MARKET_SQL:
            m = params["market"]
            c.current = m
            if c.query_error or m in c.fail_markets:
                raise Boom(f"query failed {FAKE_DB} TEST01 1234567.5")
            s = ok_stats()
            s.update(c.stats.get(m, {}))
            self._row = tuple(s[k] for k in fu.MARKET_COLUMNS)
        elif sql == fu.CONCEPT_SQL:
            m = params["market"]
            counts = c.concepts.get(m, {**all_concepts(m, 2), "가짜개념X": 9})
            self._rows = list(counts.items())
        elif sql == fu.LATEST_SQL:
            m = params["market"]
            self._row = (c.latest.get(m, params["today"] - timedelta(days=3)),)
        elif sql == fu.RUNS_SQL:
            self._row = c.runs.get(params["source"], (0, 0, None))
        else:
            raise AssertionError("모르는 SQL")

    def fetchone(self):
        return self._row

    def fetchall(self):
        return list(self._rows)


class FakeConn:
    def __init__(self, stats=None, concepts=None, latest=None, runs=None, fail_markets=(), query_error=False,
                 rollback_error=False, close_error=False):
        self.stats = stats or {}
        self.concepts = concepts or {}
        self.latest = latest or {}
        self.runs = runs or {}
        self.fail_markets = set(fail_markets)
        self.query_error = query_error
        self.rollback_error = rollback_error
        self.close_error = close_error
        self.calls: list = []
        self.current = None
        self.commits = 0
        self.closed = 0

    def cursor(self):
        return FakeCursor(self)

    def commit(self):
        self.commits += 1
        raise AssertionError("commit 호출")

    def rollback(self):
        self.calls.append(("rollback", None, None))
        if self.rollback_error:
            raise RollbackBoom(f"rollback failed {FAKE_DB}")

    def close(self):
        self.closed += 1
        if self.close_error:
            raise OSError(f"close failed {FAKE_DB}")

    def sequence(self):
        return ["rollback" if k == "rollback" else sql for k, sql, _ in self.calls]

    def markets_queried(self):
        return [p["market"] for k, sql, p in self.calls if sql == fu.MARKET_SQL]


def collect():
    lines: list[str] = []
    return lines, lines.append


def assert_clean(text: str):
    for bad in FORBIDDEN:
        assert bad not in text


def use_fake_psycopg(monkeypatch, conn):
    monkeypatch.setitem(sys.modules, "psycopg", types.SimpleNamespace(connect=lambda url: conn))
    monkeypatch.setenv("DATABASE_URL", FAKE_DB)


ONE_MARKET = ["rollback", fu.SNAPSHOT_SQL, fu.MARKET_SQL, fu.CONCEPT_SQL, fu.LATEST_SQL, fu.RUNS_SQL, "rollback"]


def test_snapshot_sql_read_only():
    assert fu.SNAPSHOT_SQL == "set transaction isolation level repeatable read, read only"
    low = fu.SNAPSHOT_SQL.lower()
    assert low == fu.SNAPSHOT_SQL
    assert "repeatable read" in low and "read only" in low
    for word in ("insert", "update", "delete", "commit", "truncate", "alter", "drop"):
        assert word not in low


def test_run_two_markets_ok_sequence_and_params():
    conn = FakeConn(runs={"sec": (0, 3, NOW)})
    lines, out = collect()
    res = fu.run(conn, now=NOW, out=out)
    assert res == {"ok": 2, "problem": 0, "problems": {"KR": [], "US": []}}
    kr_concepts = ", ".join(f"{c} 2" for c in sorted(dart.ACCOUNTS.values()))
    us_concepts = ", ".join(f"{c} 2" for c in sorted(sec.CONCEPTS))
    assert lines == [
        f"KR fundamentals: 종목 2개, 전체 10행, 최근 7일 접수 3행, 마지막 접수일 2024-01-15(3일 전), "
        f"개념 {kr_concepts}, 최근 수집 0회 중 실패 0 → 정상",
        f"US fundamentals: 종목 2개, 전체 10행, 최근 7일 접수 3행, 마지막 접수일 2024-01-14(3일 전), "
        f"개념 {us_concepts}, 최근 수집 3회 중 실패 0 → 정상",
        "합계: 정상 2, 점검 0",
    ]
    assert_clean("\n".join(lines))
    assert conn.sequence() == ONE_MARKET * 2
    assert conn.commits == 0
    by: dict = {}
    for k, sql, p in conn.calls:
        if k == "execute" and sql != fu.SNAPSHOT_SQL:
            by.setdefault(sql, []).append(p)
    kr_since, us_since = date(2024, 1, 12), date(2024, 1, 11)
    for sql in (fu.MARKET_SQL, fu.CONCEPT_SQL, fu.LATEST_SQL):
        kr, us = by[sql]
        assert kr == fu.market_params("KR", KR_TODAY, kr_since)
        assert us == fu.market_params("US", US_TODAY, us_since)
        assert kr["market"] == "KR" and kr["today"] == KR_TODAY and kr["since"] == kr_since
        assert us["market"] == "US" and us["today"] == US_TODAY and us["since"] == us_since
        assert kr["source"] == "opendart" and us["source"] == "sec"
        assert kr["opendart_concepts"] == sorted(dart.ACCOUNTS.values())
        assert us["sec_concepts"] == sorted(sec.CONCEPTS)
    rkr, rus = by[fu.RUNS_SQL]
    assert rkr == {"source": "opendart", "since_ts": datetime(2024, 1, 12, tzinfo=ZoneInfo("Asia/Seoul")),
                   "now_ts": NOW}
    assert rus == {"source": "sec", "since_ts": datetime(2024, 1, 11, tzinfo=ZoneInfo("America/New_York")),
                   "now_ts": NOW}
    assert rkr["since_ts"].utcoffset() == timedelta(hours=9)


def test_run_days_and_market_subset():
    conn = FakeConn()
    lines, out = collect()
    fu.run(conn, markets=("US",), days=3, now=NOW, out=out)
    assert conn.sequence() == ONE_MARKET
    (p,) = [p for k, sql, p in conn.calls if sql == fu.MARKET_SQL]
    assert p["since"] == date(2024, 1, 15)
    assert "최근 3일 접수" in lines[0] and lines[0].startswith("US fundamentals:")


def test_run_problems_line():
    conn = FakeConn(stats={"KR": {"future": 1, "bad_shares": 2}},
                    concepts={"KR": {c: 1 for c in dart.ACCOUNTS.values() if c != "net_income"}},
                    latest={"US": None}, runs={"opendart": (1, 4, NOW)})
    lines, out = collect()
    res = fu.run(conn, now=NOW, out=out)
    assert res["ok"] == 0 and res["problem"] == 2
    assert res["problems"]["KR"] == ["future 1", "bad_shares 2", "개념 없음(net_income)", "최근 수집 실패 1건"]
    assert res["problems"]["US"] == ["멈춤(마지막 접수일 없음)"]
    assert lines[0].endswith("최근 수집 4회 중 실패 1 → 점검: future 1 · bad_shares 2 · 개념 없음(net_income) "
                             "· 최근 수집 실패 1건")
    assert "net_income 0" in lines[0]
    assert "마지막 접수일 없음," in lines[1] and lines[1].endswith("→ 점검: 멈춤(마지막 접수일 없음)")
    assert lines[-1] == "합계: 정상 0, 점검 2"
    assert_clean("\n".join(lines))


def test_run_no_rows_line():
    conn = FakeConn(stats={"KR": {"total": 0, "recent": 0, "codes": 0}}, concepts={"KR": {}}, latest={"KR": None})
    lines, out = collect()
    res = fu.run(conn, markets=("KR",), now=NOW, out=out)
    assert res["problems"]["KR"] == ["행 없음"]
    assert "전체 0행" in lines[0] and "마지막 접수일 없음" in lines[0] and lines[0].endswith("→ 점검: 행 없음")


def test_run_naive_now_raises_before_sql():
    conn = FakeConn()
    calls = []
    with pytest.raises(ValueError):
        fu.run(conn, now=datetime(2024, 1, 18, 3, 0), out=calls.append)
    assert conn.calls == [] and calls == []


def test_run_query_error_rolls_back_and_continues():
    conn = FakeConn(fail_markets={"KR"})
    lines, out = collect()
    res = fu.run(conn, now=NOW, out=out)
    assert res == {"ok": 1, "problem": 1, "problems": {"KR": ["점검 실패(Boom)"], "US": []}}
    assert conn.sequence() == ["rollback", fu.SNAPSHOT_SQL, fu.MARKET_SQL, "rollback"] + ONE_MARKET
    assert conn.markets_queried() == ["KR", "US"]
    assert lines[0] == "KR fundamentals: 점검 실패(Boom)"
    assert lines[-1] == "합계: 정상 1, 점검 1"
    assert conn.commits == 0
    assert_clean("\n".join(lines))


def test_run_query_and_rollback_fail():
    class Conn(FakeConn):
        def rollback(self):
            self.calls.append(("rollback", None, None))
            if self.current is not None:  # 스냅샷 시작 rollback은 성공, 쿼리 오류 뒤 복구 rollback은 실패
                raise RollbackBoom(f"rollback failed {FAKE_DB}")

    conn = Conn(query_error=True)
    lines, out = collect()
    res = fu.run(conn, now=NOW, out=out)
    assert res == {"ok": 0, "problem": 2, "problems": {
        "KR": ["점검 실패(Boom)"], "US": ["점검 실패(연결 복구 실패)"]}}
    assert conn.sequence() == ["rollback", fu.SNAPSHOT_SQL, fu.MARKET_SQL, "rollback"]
    assert conn.markets_queried() == ["KR"]
    assert lines == ["KR fundamentals: 점검 실패(Boom)", "연결 복구 실패(RollbackBoom)",
                     "US fundamentals: 점검 실패(연결 복구 실패)", "합계: 정상 0, 점검 2"]
    assert_clean("\n".join(lines))


def test_run_start_rollback_fail_goes_to_market_handling():
    conn = FakeConn(rollback_error=True)
    lines, out = collect()
    res = fu.run(conn, now=NOW, out=out)
    # 스냅샷 시작 rollback 실패 → 시장별 점검 실패, 복구 rollback도 실패 → 남은 시장은 건너뜀
    assert res["problems"] == {"KR": ["점검 실패(RollbackBoom)"], "US": ["점검 실패(연결 복구 실패)"]}
    assert conn.sequence() == ["rollback", "rollback"]
    assert lines[1] == "연결 복구 실패(RollbackBoom)"
    assert_clean("\n".join(lines))


def test_run_end_rollback_fail_is_market_failure():
    class Conn(FakeConn):
        def rollback(self):
            self.calls.append(("rollback", None, None))
            if len(self.calls) >= 2 and self.calls[-2][1] == fu.RUNS_SQL:  # 스냅샷을 닫는 rollback만 실패
                raise RollbackBoom("x")

    conn = Conn()
    lines, out = collect()
    res = fu.run(conn, now=NOW, out=out)
    assert res["problems"] == {"KR": ["점검 실패(RollbackBoom)"], "US": ["점검 실패(RollbackBoom)"]}
    assert lines[-1] == "합계: 정상 0, 점검 2"


def test_main_ok_returns_0(monkeypatch, capsys):
    conn = FakeConn()
    use_fake_psycopg(monkeypatch, conn)
    assert fu.main([]) == 0
    out = capsys.readouterr()
    assert "합계: 정상 2, 점검 0" in out.out
    assert conn.closed == 1 and conn.commits == 0
    assert_clean(out.out + out.err)


def test_main_problem_returns_1(monkeypatch, capsys):
    conn = FakeConn(stats={"KR": {"bad_value": 1}})
    use_fake_psycopg(monkeypatch, conn)
    assert fu.main(["--markets", "kr,KR", "--days", "3"]) == 1
    out = capsys.readouterr().out
    assert "bad_value 1" in out and "US fundamentals" not in out and "최근 3일 접수" in out
    assert conn.markets_queried() == ["KR"]
    assert_clean(out)


def test_main_without_database_url(monkeypatch, capsys):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert fu.main([]) == 0
    assert capsys.readouterr().out.strip() == "DATABASE_URL 없음 → 점검 건너뜀"


def test_main_db_connect_failure_returns_1(monkeypatch, capsys):
    def boom(url):
        raise RuntimeError(f"could not connect {url} TEST01 1234567.5")

    monkeypatch.setitem(sys.modules, "psycopg", types.SimpleNamespace(connect=boom))
    monkeypatch.setenv("DATABASE_URL", FAKE_DB)
    assert fu.main([]) == 1
    out = capsys.readouterr()
    assert out.out.strip() == "DB 연결 실패(RuntimeError)"
    assert_clean(out.out + out.err)


def test_main_all_fail_no_traceback(monkeypatch, capsys):
    conn = FakeConn(query_error=True, rollback_error=True, close_error=True)
    use_fake_psycopg(monkeypatch, conn)
    assert fu.main([]) == 1
    out = capsys.readouterr()
    assert "Traceback" not in out.out + out.err
    assert "합계: 정상 0, 점검 2" in out.out and "연결 닫기 실패(OSError)" in out.out
    assert_clean(out.out + out.err)


@pytest.mark.parametrize("argv", [
    ["--days", "0"], ["--days", "90"], ["--days", "abc"], ["--markets", "XX"], ["--markets", "TEST01"],
    ["--markets", "KR,JP"], ["--days", FAKE_DB],
])
def test_main_arg_errors(monkeypatch, capsys, argv):
    monkeypatch.setenv("DATABASE_URL", FAKE_DB)
    with pytest.raises(SystemExit) as ei:
        fu.main(argv)
    assert ei.value.code == 2
    out = capsys.readouterr()
    assert out.err.strip() == fu.ARG_ERROR
    assert out.out == ""
    assert argv[1] not in out.out + out.err
    assert_clean(out.out + out.err)


# 문서

def test_data_sources_doc_mentions_fundamentals_check():
    doc = (Path(__file__).resolve().parents[1] / "docs" / "DATA_SOURCES.md").read_text(encoding="utf-8")
    assert doc.count("fundamentals_check") >= 2
    cmd = "python -m quant.ingest.fundamentals_check --days 7"
    assert cmd in doc
    run_at = doc.index(cmd)
    assert run_at > doc.index("**재무 표 점검**")
    para = doc[run_at - 100:run_at + 600]
    assert "스냅샷" in para
