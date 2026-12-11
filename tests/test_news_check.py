"""quant/ingest/news_check.py 규칙·SQL 상수·순수 함수·명령 테스트(인터넷·DB 없음, 합성 값만)."""
import ast
import io
import json
import os
import re
import subprocess
import sys
import tokenize
import types
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from quant.ingest import filings_check as fc
from quant.ingest import news_check as nc
from quant.ingest import sources as S
from quant.ingest.http import Response

ROOT = Path(__file__).resolve().parents[1]
UTC = timezone.utc
NOW = datetime(2024, 1, 18, 3, 0, tzinfo=UTC)  # KST 1/18 12:00, NY 1/17 22:00

FAKE_TITLE = "가짜 제목A"
FAKE_URL = "https://example.com/fake-a"
FAKE_PUBLISHER = "가짜언론사"
FAKE_SOURCE = "가짜출처"
FAKE_DB = "postgresql://fake:fake@fake/fake"
FORBIDDEN = (FAKE_TITLE, FAKE_URL, "example.com", FAKE_PUBLISHER, FAKE_SOURCE, FAKE_DB, "fake:fake", "TEST",
             "en:")


def assert_clean(text: str):
    for bad in FORBIDDEN:
        assert bad not in text


# ---- 수집 함수와 규칙 표 ------------------------------------------------------------

class FakeFetch:
    def __init__(self, body):
        self.body = body

    def __call__(self, url, params=None, headers=None):
        return Response(200, self.body if isinstance(self.body, str) else json.dumps(self.body))


RSS = f"""<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>x</title>
<item><title>{FAKE_TITLE} - {FAKE_PUBLISHER}</title><link>{FAKE_URL}</link>
<pubDate>Tue, 02 Jan 2024 06:30:00 GMT</pubDate><source url="https://example.com">{FAKE_PUBLISHER}</source></item>
</channel></rss>"""
NAVER = {"items": [{"title": FAKE_TITLE, "originallink": FAKE_URL, "pubDate": "Tue, 02 Jan 2024 09:00:00 +0900"}]}
FINNHUB = [{"url": FAKE_URL, "headline": FAKE_TITLE, "source": FAKE_PUBLISHER, "datetime": 1704153600}]


def collector_rows():
    return {
        "google_ko": S.google_news(FakeFetch(RSS), "가짜질의"),
        "google_en": S.google_news(FakeFetch(RSS), "fake query", "en"),
        "naver": S.naver_news(FakeFetch(NAVER), "가짜질의", "ID", "SECRET"),
        "finnhub_market": S.finnhub_market_news(FakeFetch(FINNHUB), "FAKE"),
        "finnhub": S.finnhub_news(FakeFetch(FINNHUB), "test", date(2024, 1, 1), date(2024, 1, 2), "FAKE"),
    }


def test_collector_sources_match_rules():
    rows = collector_rows()
    got = {r["source"] for rs in rows.values() for r in rs}
    assert got == set(nc.KNOWN_SOURCES)
    assert got == nc.RULES["KR"]["sources"] | nc.RULES["US"]["sources"]
    assert not (nc.RULES["KR"]["sources"] & nc.RULES["US"]["sources"])
    assert {r["source"] for r in rows["google_ko"]} == {"google_news"} <= nc.RULES["KR"]["required"]
    assert {r["source"] for r in rows["google_en"]} == {"google_news_en"} <= nc.RULES["US"]["required"]
    for rs in rows.values():
        assert rs
        for r in rs:
            assert re.fullmatch(r"[0-9a-f]{32}", r["url_hash"])
            assert re.fullmatch(r"https?://[^/?#:@\s]+(:[0-9]{1,5})?([/?#]\S*)?", r["url"])
    for r in rows["finnhub"]:
        assert r["tickers"] and all(re.fullmatch(r"[A-Z0-9.-]{1,10}", t) for t in r["tickers"])
    for k in ("google_ko", "google_en", "naver", "finnhub_market"):
        assert all(r["tickers"] == [] for r in rows[k])


def test_rules_table():
    assert nc.MARKETS == ("KR", "US")
    assert nc.RULES["KR"]["sources"] == {"google_news", "naver"}
    assert nc.RULES["US"]["sources"] == {"google_news_en", "finnhub_market", "finnhub"}
    assert nc.RULES["KR"]["required"] == {"google_news"}
    assert nc.RULES["US"]["required"] == {"google_news_en"}
    for m in nc.MARKETS:
        assert nc.RULES[m]["stale_hours"] == 72
        assert nc.RULES[m]["tz"] == fc.RULES[m]["tz"]
    assert nc.local_today is fc.local_today


# ---- judge -----------------------------------------------------------------------

def ok_stats(**over):
    s = {k: 0 for k in nc.MARKET_COLUMNS}
    s.update(total=10, recent=4)
    s.update(over)
    return s


def ok_sources(market, last=None):
    last = last or NOW - timedelta(hours=3)
    return {name: {"n_all": 5, "n_valid": 5, "last": last} for name in nc.RULES[market]["required"]}


@pytest.mark.parametrize("market", nc.MARKETS)
def test_judge_ok(market):
    assert nc.judge(market, ok_stats(), ok_sources(market), {"failed": 0, "total": 3}, NOW) == []


@pytest.mark.parametrize("item", ["future", "bad_hash", "bad_url", "empty_title", "bad_tickers"])
def test_judge_each_violation(item):
    assert nc.judge("KR", ok_stats(**{item: 2}), ok_sources("KR"), None, NOW) == [f"{item} 2"]


def test_judge_no_rows():
    assert nc.judge("US", ok_stats(total=0, recent=0), {}, {"failed": 2, "total": 2}, NOW) == \
        ["행 없음", "최근 수집 실패 2건"]


def test_judge_required_missing():
    rows = {"naver": {"n_all": 3, "n_valid": 3, "last": NOW}}
    assert nc.judge("KR", ok_stats(), rows, None, NOW) == ["출처 없음(google_news)"]


def test_judge_required_only_within_future_slack():
    rows = {"google_news_en": {"n_all": 1, "n_valid": 0, "last": None}}
    assert nc.judge("US", ok_stats(total=1, recent=0), rows, None, NOW) == ["출처 없음(google_news_en)"]
    line = nc._fmt_line("US", 7, ok_stats(total=1, recent=0), rows, None, ["출처 없음(google_news_en)"])
    assert "google_news_en 1(마지막 없음)" in line
    assert "finnhub 0(마지막 없음, 선택)" in line


def test_judge_optional_sources_never_problem():
    old = NOW - timedelta(days=60)
    rows = ok_sources("US")
    rows["finnhub"] = {"n_all": 2, "n_valid": 2, "last": old}  # 오래된 행만
    # finnhub_market은 0행(행 없음)
    assert nc.judge("US", ok_stats(), rows, None, NOW) == []
    line = nc._fmt_line("US", 7, ok_stats(), rows, None, [])
    assert "finnhub 2(마지막 2023-11-18, 선택)" in line
    assert "finnhub_market 0(마지막 없음, 선택)" in line
    assert line.endswith("→ 정상")


@pytest.mark.parametrize("market", nc.MARKETS)
def test_judge_stale_boundary(market):
    edge = NOW - timedelta(hours=72)
    assert nc.judge(market, ok_stats(), ok_sources(market, edge), None, NOW) == []
    over = edge - timedelta(seconds=1)
    name = next(iter(nc.RULES[market]["required"]))
    local = over.astimezone(ZoneInfo(nc.RULES[market]["tz"])).date().isoformat()
    assert nc.judge(market, ok_stats(), ok_sources(market, over), None, NOW) == \
        [f"새 기사 멈춤({name} 마지막 {local}, 72시간)"]


def test_judge_failures():
    assert nc.judge("KR", ok_stats(), ok_sources("KR"), {"failed": 1, "total": 3}, NOW) == ["최근 수집 실패 1건"]


def test_judge_global():
    assert nc.judge_global(0) == [] and nc.judge_global(None) == []
    assert nc.judge_global(3) == ["bad_source 3"]


# ---- SQL 상수 --------------------------------------------------------------------

ALL_SQL = (nc.MARKET_SQL, nc.SOURCE_SQL, nc.UNKNOWN_SQL, *nc.RUNS_SQL.values())


def norm(sql: str) -> str:
    return " ".join(sql.split()).lower()


def test_sql_read_only():
    for sql in ALL_SQL + (nc.SNAPSHOT_SQL,):
        low = norm(sql)
        for word in ("insert", "update", "delete", "commit", "truncate", "alter", "drop"):
            assert not re.search(rf"\b{word}\b", low), word
    for sql in ALL_SQL:
        assert norm(sql).startswith("select ")
    assert nc.SNAPSHOT_SQL == "set transaction isolation level repeatable read, read only"


def test_sql_select_list_hides_text_columns():
    for sql in ALL_SQL:
        low = norm(sql)
        m = re.match(r"select (.*?) from (news|ingest_runs) ", low)
        assert m, sql
        items = re.split(r",(?![^()]*\))", m.group(1))
        for it in items:
            it = it.strip()
            assert not re.fullmatch(r"(title|url|publisher|dataset|error|tickers|url_hash)(\s+as\s+\w+)?", it), it
        # 텍스트 열은 비교식 안에서만 나온다
        for col in ("title", "publisher", "dataset", "error"):
            for it in items:
                if re.search(rf"\b{col}\b", it):
                    assert "filter" in it or "where" in it
    assert "publisher" not in norm(nc.MARKET_SQL) and "error" not in " ".join(norm(s) for s in ALL_SQL)
    for sql in ALL_SQL:
        assert "array_position" not in norm(sql)


def test_market_sql_expressions():
    low = norm(nc.MARKET_SQL)
    m = re.search(r"url !~ '([^']*)'", nc.MARKET_SQL)
    assert m and m.group(1).startswith("^https?://") and m.group(1).endswith("$")
    assert "url_hash !~ '^[0-9a-f]{32}$'" in low
    assert "title !~ '[^[:space:]]'" in low and "btrim" not in low
    assert "unnest(tickers)" in low and "v is null" in low and "cardinality(tickers) = 0" in low
    assert "source = any(%(sources)s::text[])" in low
    assert "source <> all(%(known)s::text[])" in norm(nc.UNKNOWN_SQL)
    assert "max(published_at) filter (where published_at <= %(now_ts)s)" in norm(nc.SOURCE_SQL)


def test_sql_no_bare_percent():
    for sql in ALL_SQL + (nc.SNAPSHOT_SQL,):
        stripped = re.sub(r"%\([a-z_]+\)s", "", sql)
        assert "%" not in stripped
    since = datetime(2024, 1, 12, tzinfo=ZoneInfo("Asia/Seoul"))
    for m in nc.MARKETS:
        p = nc.runs_params(m, since, NOW)
        assert p == {"since_ts": since, "now_ts": NOW, "en_like": "en:%"}
        assert "%(en_like)s" in nc.RUNS_SQL[m]
    assert "dataset not like %(en_like)s::text" in norm(nc.RUNS_SQL["KR"])
    assert "source = 'naver'" in norm(nc.RUNS_SQL["KR"])
    assert re.search(r"dataset like %\(en_like\)s::text", norm(nc.RUNS_SQL["US"]))
    assert "not like" not in norm(nc.RUNS_SQL["US"])
    assert "source = 'finnhub'" in norm(nc.RUNS_SQL["US"])
    for sql in nc.RUNS_SQL.values():
        assert "count(*) filter (where status = 'failed') as failed" in norm(sql)


def test_market_params():
    since = datetime(2024, 1, 11, tzinfo=ZoneInfo("America/New_York"))
    p = nc.market_params("US", NOW, since)
    assert p == {"sources": ["finnhub", "finnhub_market", "google_news_en"], "now_ts": NOW, "since_ts": since,
                 "future_ts": NOW + timedelta(minutes=10)}
    assert nc.unknown_params() == {"known": sorted(nc.KNOWN_SOURCES)}
    with pytest.raises(ValueError):
        nc.market_params("US", datetime(2024, 1, 18), since)


def _code_without_docs(path: Path) -> str:
    src = path.read_text(encoding="utf-8")
    tree = ast.parse(src)
    doc_lines = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef)):
            body = getattr(node, "body", [])
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
                    and isinstance(body[0].value.value, str):
                doc_lines.update(range(body[0].lineno, body[0].end_lineno + 1))
    out = []
    for tok in tokenize.generate_tokens(io.StringIO(src).readline):
        if tok.type == tokenize.COMMENT or tok.start[0] in doc_lines:
            continue
        out.append(tok.string)
    return " ".join(out)


def test_no_commit_call_in_source():
    code = _code_without_docs(ROOT / "quant" / "ingest" / "news_check.py")
    assert "rollback" in code  # 걸러내기가 코드까지 지우지 않았는지
    assert not re.search(r"commit\s*\(", code)


# ---- run · main (가짜 conn) ------------------------------------------------------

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
        if sql == nc.SNAPSHOT_SQL:
            assert params is None
            return
        if sql == nc.MARKET_SQL:
            m = "KR" if "naver" in params["sources"] else "US"
            c.current = m
            if c.query_error or m in c.fail_markets:
                raise Boom(f"query failed {FAKE_DB} {FAKE_TITLE} {FAKE_URL}")
            s = ok_stats()
            s.update(c.stats.get(m, {}))
            self._row = tuple(s[k] for k in nc.MARKET_COLUMNS)
        elif sql == nc.SOURCE_SQL:
            m = "KR" if "naver" in params["sources"] else "US"
            rows = c.sources.get(m)
            if rows is None:
                rows = [(name, 5, 5, params["now_ts"] - timedelta(hours=3)) for name in sorted(nc.RULES[m]["sources"])]
            self._rows = list(rows) + [(FAKE_SOURCE, 1, 1, NOW)]  # 시장 밖 이름은 무시되어야 함
        elif sql in nc.RUNS_SQL.values():
            m = "KR" if sql == nc.RUNS_SQL["KR"] else "US"
            self._row = c.runs.get(m, (0, 2, NOW))
        elif sql == nc.UNKNOWN_SQL:
            c.current = "ALL"
            if c.global_error:
                raise Boom(f"global failed {FAKE_DB} {FAKE_SOURCE}")
            self._row = (c.unknown,)
        else:
            raise AssertionError("모르는 SQL")

    def fetchone(self):
        return self._row

    def fetchall(self):
        return list(self._rows)


class FakeConn:
    def __init__(self, stats=None, sources=None, runs=None, unknown=0, fail_markets=(), query_error=False,
                 global_error=False, rollback_error=False, close_error=False):
        self.stats = stats or {}
        self.sources = sources or {}
        self.runs = runs or {}
        self.unknown = unknown
        self.fail_markets = set(fail_markets)
        self.query_error = query_error
        self.global_error = global_error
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


def collect():
    lines: list[str] = []
    return lines, lines.append


def one_market(m):
    return ["rollback", nc.SNAPSHOT_SQL, nc.MARKET_SQL, nc.SOURCE_SQL, nc.RUNS_SQL[m], "rollback"]


GLOBAL = ["rollback", nc.SNAPSHOT_SQL, nc.UNKNOWN_SQL, "rollback"]


def use_fake_psycopg(monkeypatch, conn):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setitem(sys.modules, "psycopg", types.SimpleNamespace(connect=lambda url: conn))
    monkeypatch.setenv("DATABASE_URL", FAKE_DB)


def test_run_two_markets_ok_sequence_and_params():
    conn = FakeConn()
    lines, out = collect()
    res = nc.run(conn, now=NOW, out=out)
    assert res == {"ok": 3, "problem": 0, "problems": {"KR": [], "US": [], "ALL": []}}
    assert lines == [
        "KR news: 전체 10행, 최근 7일 4행, 출처 google_news 5(마지막 2024-01-18), "
        "naver 5(마지막 2024-01-18, 선택), 최근 수집 2회 중 실패 0 → 정상",
        "US news: 전체 10행, 최근 7일 4행, 출처 google_news_en 5(마지막 2024-01-17), "
        "finnhub 5(마지막 2024-01-17, 선택), finnhub_market 5(마지막 2024-01-17, 선택), "
        "최근 수집 2회 중 실패 0 → 정상",
        "ALL news: 시장 출처 밖 0행 → 정상",
        "합계: 정상 3, 점검 0",
    ]
    assert_clean("\n".join(lines))
    assert conn.sequence() == one_market("KR") + one_market("US") + GLOBAL
    assert conn.commits == 0
    by: dict = {}
    for k, sql, p in conn.calls:
        if k == "execute" and sql != nc.SNAPSHOT_SQL:
            by.setdefault(sql, []).append(p)
    kr_since = datetime(2024, 1, 12, tzinfo=ZoneInfo("Asia/Seoul"))
    us_since = datetime(2024, 1, 11, tzinfo=ZoneInfo("America/New_York"))
    for sql in (nc.MARKET_SQL, nc.SOURCE_SQL):
        kr, us = by[sql]
        assert kr == nc.market_params("KR", NOW, kr_since)
        assert us == nc.market_params("US", NOW, us_since)
    assert by[nc.RUNS_SQL["KR"]] == [{"since_ts": kr_since, "now_ts": NOW, "en_like": "en:%"}]
    assert by[nc.RUNS_SQL["US"]] == [{"since_ts": us_since, "now_ts": NOW, "en_like": "en:%"}]
    assert by[nc.UNKNOWN_SQL] == [{"known": sorted(nc.KNOWN_SOURCES)}]


def test_run_bad_source_only_is_problem():
    conn = FakeConn(unknown=1)
    lines, out = collect()
    res = nc.run(conn, now=NOW, out=out)
    assert res["problem"] == 1 and res["ok"] == 2
    assert res["problems"] == {"KR": [], "US": [], "ALL": ["bad_source 1"]}
    assert lines[2] == "ALL news: 시장 출처 밖 1행 → 점검: bad_source 1"
    assert lines[-1] == "합계: 정상 2, 점검 1"
    assert_clean("\n".join(lines))


def test_run_market_subset_still_runs_global_once():
    conn = FakeConn()
    lines, out = collect()
    res = nc.run(conn, markets=("KR",), days=3, now=NOW, out=out)
    assert conn.sequence() == one_market("KR") + GLOBAL
    assert [x.split(":")[0] for x in lines] == ["KR news", "ALL news", "합계"]
    assert "최근 3일" in lines[0]
    assert res["ok"] == 2 and lines[-1] == "합계: 정상 2, 점검 0"


def test_run_global_query_error():
    conn = FakeConn(global_error=True)
    lines, out = collect()
    res = nc.run(conn, now=NOW, out=out)
    assert res["problems"]["ALL"] == ["점검 실패(Boom)"] and res["problem"] == 1
    assert lines[2] == "ALL news: 점검 실패(Boom)"
    assert conn.sequence() == one_market("KR") + one_market("US") + GLOBAL[:3] + ["rollback"]
    assert_clean("\n".join(lines))


def test_run_problems_line():
    conn = FakeConn(stats={"KR": {"bad_url": 1, "bad_tickers": 2}},
                    sources={"KR": [("naver", 3, 3, NOW)],
                             "US": [("google_news_en", 4, 4, NOW - timedelta(hours=100))]},
                    runs={"KR": (1, 4, NOW)})
    lines, out = collect()
    res = nc.run(conn, now=NOW, out=out)
    assert res["problems"]["KR"] == ["bad_url 1", "bad_tickers 2", "출처 없음(google_news)", "최근 수집 실패 1건"]
    assert res["problems"]["US"] == ["새 기사 멈춤(google_news_en 마지막 2024-01-13, 100시간)"]
    assert "google_news 0(마지막 없음)" in lines[0]
    assert lines[0].endswith("최근 수집 4회 중 실패 1 → 점검: bad_url 1 · bad_tickers 2 · 출처 없음(google_news) "
                             "· 최근 수집 실패 1건")
    assert lines[-1] == "합계: 정상 1, 점검 2"
    assert_clean("\n".join(lines))


def test_run_naive_now_raises_before_sql():
    conn = FakeConn()
    calls = []
    with pytest.raises(ValueError):
        nc.run(conn, now=datetime(2024, 1, 18, 3, 0), out=calls.append)
    assert conn.calls == [] and calls == []


def test_run_query_error_rolls_back_and_continues():
    conn = FakeConn(fail_markets={"KR"})
    lines, out = collect()
    res = nc.run(conn, now=NOW, out=out)
    assert res == {"ok": 2, "problem": 1, "problems": {"KR": ["점검 실패(Boom)"], "US": [], "ALL": []}}
    assert conn.sequence() == ["rollback", nc.SNAPSHOT_SQL, nc.MARKET_SQL, "rollback"] + one_market("US") + GLOBAL
    assert lines[0] == "KR news: 점검 실패(Boom)"
    assert lines[-1] == "합계: 정상 2, 점검 1"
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
    res = nc.run(conn, now=NOW, out=out)
    assert res == {"ok": 0, "problem": 3, "problems": {
        "KR": ["점검 실패(Boom)"], "US": ["점검 실패(연결 복구 실패)"], "ALL": ["점검 실패(연결 복구 실패)"]}}
    assert conn.sequence() == ["rollback", nc.SNAPSHOT_SQL, nc.MARKET_SQL, "rollback"]
    assert lines == ["KR news: 점검 실패(Boom)", "연결 복구 실패(RollbackBoom)",
                     "US news: 점검 실패(연결 복구 실패)", "ALL news: 점검 실패(연결 복구 실패)",
                     "합계: 정상 0, 점검 3"]
    assert_clean("\n".join(lines))


def test_run_start_rollback_fail():
    conn = FakeConn(rollback_error=True)
    lines, out = collect()
    res = nc.run(conn, now=NOW, out=out)
    assert res["problems"] == {"KR": ["점검 실패(RollbackBoom)"], "US": ["점검 실패(연결 복구 실패)"],
                               "ALL": ["점검 실패(연결 복구 실패)"]}
    assert conn.sequence() == ["rollback", "rollback"]
    assert_clean("\n".join(lines))


def test_main_ok_returns_0(monkeypatch, capsys):
    conn = FakeConn()
    use_fake_psycopg(monkeypatch, conn)
    assert nc.main([]) == 0
    out = capsys.readouterr()
    assert "합계: 정상 3, 점검 0" in out.out
    assert conn.closed == 1 and conn.commits == 0
    assert_clean(out.out + out.err)


def test_main_bad_source_only_returns_1(monkeypatch, capsys):
    conn = FakeConn(unknown=1)
    use_fake_psycopg(monkeypatch, conn)
    assert nc.main([]) == 1
    out = capsys.readouterr().out
    assert "bad_source 1" in out and "합계: 정상 2, 점검 1" in out
    assert_clean(out)


def test_main_problem_returns_1_market_subset(monkeypatch, capsys):
    conn = FakeConn(stats={"KR": {"empty_title": 1}})
    use_fake_psycopg(monkeypatch, conn)
    assert nc.main(["--markets", "kr,KR", "--days", "3"]) == 1
    out = capsys.readouterr().out
    assert "empty_title 1" in out and "US news" not in out and "ALL news" in out and "최근 3일" in out
    assert_clean(out)


def test_main_without_database_url(monkeypatch, capsys):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert nc.main([]) == 0
    assert capsys.readouterr().out.strip() == "DATABASE_URL 없음 → 점검 건너뜀"


def test_main_db_connect_failure_returns_1(monkeypatch, capsys):
    def boom(url):
        raise RuntimeError(f"could not connect {url} {FAKE_TITLE}")

    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setitem(sys.modules, "psycopg", types.SimpleNamespace(connect=boom))
    monkeypatch.setenv("DATABASE_URL", FAKE_DB)
    assert nc.main([]) == 1
    out = capsys.readouterr()
    assert out.out.strip() == "DB 연결 실패(RuntimeError)"
    assert_clean(out.out + out.err)


def test_main_all_fail_no_traceback(monkeypatch, capsys):
    conn = FakeConn(query_error=True, rollback_error=True, close_error=True)
    use_fake_psycopg(monkeypatch, conn)
    assert nc.main([]) == 1
    out = capsys.readouterr()
    assert "Traceback" not in out.out + out.err
    assert "합계: 정상 0, 점검 3" in out.out and "연결 닫기 실패(OSError)" in out.out
    assert_clean(out.out + out.err)


@pytest.mark.parametrize("argv", [
    ["--days", "0"], ["--days", "90"], ["--days", "abc"], ["--markets", "XX"], ["--markets", "KR,JP"],
    ["--days", FAKE_DB],
])
def test_main_arg_errors(monkeypatch, capsys, argv):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", FAKE_DB)
    with pytest.raises(SystemExit) as ei:
        nc.main(argv)
    assert ei.value.code == 2
    out = capsys.readouterr()
    assert out.err.strip() == nc.ARG_ERROR
    assert out.out == ""
    assert argv[1] not in out.out + out.err
    assert_clean(out.out + out.err)


def _subprocess(args):
    env = {k: v for k, v in os.environ.items() if k != "DATABASE_URL"}
    return subprocess.run([sys.executable, "-m", "quant.ingest.news_check", *args], cwd=ROOT, env=env,
                          capture_output=True, text=True, timeout=60)


def test_subprocess_without_database_url():
    p = _subprocess(["--days", "7"])
    assert p.returncode == 0
    assert p.stdout.strip() == "DATABASE_URL 없음 → 점검 건너뜀"
    assert p.stderr == ""


def test_subprocess_arg_error():
    p = _subprocess(["--days", "0"])
    assert p.returncode == 2
    assert p.stdout == ""
    assert p.stderr.strip() == nc.ARG_ERROR


# ---- 문서 ------------------------------------------------------------------------

def test_data_sources_doc_mentions_news_check():
    doc = (ROOT / "docs" / "DATA_SOURCES.md").read_text(encoding="utf-8")
    cmd = "python -m quant.ingest.news_check --days 7"
    assert cmd in doc
    head = doc.index("**뉴스 표 점검**")
    run_at = doc.index(cmd)
    deploy = doc.index("## 화면 배포")
    assert head < run_at < deploy
    para = doc[head:deploy]
    assert "스냅샷" in para and "72" in para
    for col in ("future", "bad_hash", "bad_url", "empty_title", "bad_tickers", "bad_source"):
        assert col in para
