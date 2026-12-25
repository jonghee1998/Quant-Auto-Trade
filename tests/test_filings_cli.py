"""공시 목록 독립 명령(quant.ingest.filings.run/main) — 가짜 Fetch·가짜 conn만, 인터넷 없음. 값은 모두 합성."""
import json
import sys
import types
from datetime import date

import pytest

from quant.ingest import filings as F
from quant.ingest import sec
from quant.ingest.http import Response

FAKE_KEY = "FAKEKEY123456789"
FAKE_DB = "postgresql://u:p@h/db"
FAKE_UA = "가짜수집기 fake-agent@example.invalid"
TITLE_KR = "합성 공시 A"
TITLE_US = "합성 제출 B"
FORBIDDEN = (FAKE_KEY, FAKE_DB, FAKE_UA, TITLE_KR, TITLE_US, "TEST01", "TEST02", "가짜회사")
NO_SLEEP = lambda s: None  # noqa: E731
TODAY = date(2024, 1, 3)
ENV = {"OPENDART_KEY": FAKE_KEY, "SEC_USER_AGENT": FAKE_UA, "DATABASE_URL": FAKE_DB}


def _item(rno, code="TEST01", dt="20240102", title=TITLE_KR):
    return {"rcept_no": rno, "stock_code": code, "rcept_dt": dt, "report_nm": title, "corp_name": "가짜회사"}


def _ok(items, total=1):
    return {"status": "000", "message": "정상", "total_page": total, "total_count": len(items) * total, "list": items}


def _sub(form="8-K", day="2024-01-02"):
    return {"filings": {"recent": {"accessionNumber": ["0000000001-24-000001"], "filingDate": [day],
                                   "form": [form], "primaryDocDescription": [TITLE_US]}}}


class Fake:
    """URL로 나눠 가짜 응답. dart[(종류, 쪽)] → dict 또는 Response, 없으면 013."""

    def __init__(self, dart=None, dart_error=None, tickers=None, sub=None, sub_error=None):
        self.dart = dart or {}
        self.dart_error = dart_error
        self.tickers = {"0": {"ticker": "TEST", "cik_str": 1, "title": "가짜회사"}} if tickers is None else tickers
        self.sub = sub if sub is not None else _sub()
        self.sub_error = sub_error
        self.calls = []

    def __call__(self, url, params=None, headers=None):
        self.calls.append(url)
        if url == F.DART_LIST_URL:
            if self.dart_error is not None:
                return self.dart_error
            body = self.dart.get((params["pblntf_ty"], params["page_no"]), {"status": "013", "message": "없음"})
            return Response(200, json.dumps(body))
        if url == sec.TICKERS_URL:
            return Response(200, json.dumps(self.tickers))
        if self.sub_error is not None:
            return self.sub_error
        return Response(200, json.dumps(self.sub))


class Cursor:
    def __init__(self, conn):
        self.conn = conn
        self._one = None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=()):
        if "insert into ingest_runs" in sql:
            self.conn.next_id += 1
            self.conn.log.append(("start", params[0], params[1], self.conn.next_id))
            self._one = (self.conn.next_id,)
        elif "update ingest_runs" in sql:
            _, status, rows, error, run_id = params
            self.conn.log.append(("finish", run_id, status, rows, error))

    def executemany(self, sql, seq):
        seq = list(seq)
        if "insert into filings" in sql:
            self.conn.saved.extend(seq)
            self.conn.log.append(("upsert", len(seq)))

    def fetchone(self):
        return self._one


class Conn:
    def __init__(self):
        self.log, self.saved, self.next_id = [], [], 0

    def cursor(self):
        return Cursor(self)

    def commit(self):
        self.log.append(("commit",))

    def rollback(self):
        self.log.append(("rollback",))

    def finishes(self):
        """(source, status, rows, error) — start의 source를 run_id로 이어 붙인다."""
        src = {e[3]: e[1] for e in self.log if e[0] == "start"}
        return [(src[e[1]], e[2], e[3], e[4]) for e in self.log if e[0] == "finish"]


@pytest.fixture(autouse=True)
def _one_us_stock(monkeypatch):
    monkeypatch.setattr(F.universe, "US_STOCKS", ["TEST"])


def _run(fake, conn=None, env=ENV, **kw):
    lines = []
    s = F.run(env, fake, conn, today=TODAY, out=lines.append, sleep=NO_SLEEP, **kw)
    return s, "\n".join(lines), lines


def _assert_clean(text):
    for bad in FORBIDDEN:
        assert bad not in text


def test_constants_are_separate_from_financial_sources():
    assert F.SOURCE_KR == "opendart_filings" and F.SOURCE_US == "sec_filings"
    assert F.SOURCE_KR not in ("opendart", "sec") and F.SOURCE_US not in ("opendart", "sec")


def test_success_both_markets_order_and_sources():
    # 비상장(종목코드 없음) 1건만 버려진 실행 → success
    fake = Fake(dart={("A", 1): _ok([_item("R1"), _item("R2", code="")]), ("B", 1): _ok([_item("R3", code="TEST02")])})
    conn = Conn()
    s, text, _ = _run(fake, conn)
    assert s["ok"] == 2 and s["failed"] == 0 and s["rows"] == 3
    kinds = [e[0] for e in conn.log]
    assert kinds == ["start", "upsert", "finish", "commit", "start", "upsert", "finish", "commit"]
    starts = [(e[1], e[2]) for e in conn.log if e[0] == "start"]
    assert starts == [("opendart_filings", "filings"), ("sec_filings", "filings")]
    assert all(src not in ("opendart", "sec") for src, _ in starts)
    assert conn.finishes() == [("opendart_filings", "success", 2, None), ("sec_filings", "success", 1, None)]
    assert "비상장 버림 1" in text and "opendart_filings filings: 2건(정기 1 · 주요사항 1 · 거래소 0)" in text
    # filed_at은 접수일 끝(현지 23:59:59)
    assert {r[5].strftime("%H:%M:%S") for r in conn.saved} == {"23:59:59"}
    _assert_clean(text)


def test_unlisted_only_dropped_is_success():
    fake = Fake(dart={("A", 1): _ok([_item("R1", code=""), _item("R2", code=None)])})
    conn = Conn()
    s, text, _ = _run(fake, conn, markets=("KR",))
    assert conn.finishes() == [("opendart_filings", "success", 0, None)]
    assert "비상장 버림 2" in text
    _assert_clean(text)


def test_bad_date_is_partial_with_counts_only():
    fake = Fake(dart={("A", 1): _ok([_item("R1"), _item("R2", dt="2024-01-02"), _item("R3", title="  ")])})
    conn = Conn()
    _, text, _ = _run(fake, conn, markets=("KR",))
    [(src, status, rows, err)] = conn.finishes()
    assert (src, status, rows) == ("opendart_filings", "partial", 1)
    assert err == "dropped_bad_date 1; dropped_no_title 1"
    assert "점검: dropped_bad_date 1" in text
    _assert_clean(text + err)


def test_truncated_is_partial(monkeypatch):
    real = F.kr_filings
    monkeypatch.setattr(F, "kr_filings", lambda *a, **k: real(*a, max_calls=1, **k))
    fake = Fake(dart={("A", 1): _ok([_item("R1")], total=2), ("A", 2): _ok([_item("R2")], total=2)})
    conn = Conn()
    _run(fake, conn, markets=("KR",))
    [(src, status, rows, err)] = conn.finishes()
    assert (src, status, rows) == ("opendart_filings", "partial", 1)
    assert err.startswith("truncated")


def test_us_no_cik_is_partial(monkeypatch):
    monkeypatch.setattr(F.universe, "US_STOCKS", ["TEST", "NOPE"])
    conn = Conn()
    _, text, _ = _run(Fake(), conn, markets=("US",))
    assert conn.finishes() == [("sec_filings", "partial", 1, "no_cik 1")]
    _assert_clean(text)


def test_us_empty_company_list_is_failed():
    conn = Conn()
    s, text, _ = _run(Fake(tickers={}), conn, markets=("US",))
    assert s["failed"] == 1 and s["ok"] == 0
    [(src, status, rows, err)] = conn.finishes()
    assert (src, status, rows) == ("sec_filings", "failed", 0)
    assert conn.saved == []
    _assert_clean(text + str(err))


def test_us_mismatched_is_partial():
    sub = _sub()
    sub["filings"]["recent"]["accessionNumber"] = ["0000000001-24-000001", "0000000001-24-000002"]
    conn = Conn()
    _, text, _ = _run(Fake(sub=sub), conn, markets=("US",))
    assert conn.finishes() == [("sec_filings", "partial", 1, "mismatched 1")]
    _assert_clean(text)


def test_kr_failure_does_not_block_us_and_hides_secrets():
    # HttpError 메시지(응답 앞부분)에 키·제목·종목 코드가 섞인 가짜 응답
    leaky = Response(401, f"bad key {FAKE_KEY} {TITLE_KR} TEST01 {FAKE_DB}")
    conn = Conn()
    s, text, _ = _run(Fake(dart_error=leaky), conn)
    assert s["ok"] == 1 and s["failed"] == 1
    assert [e[0] for e in conn.log][:5] == ["start", "rollback", "start", "finish", "commit"]
    fin = conn.finishes()
    assert fin[0] == ("opendart_filings", "failed", 0, "HttpError")
    assert fin[1] == ("sec_filings", "success", 1, None)
    assert "실패 HttpError" in text
    _assert_clean(text + "".join(str(f) for f in fin))


def test_filings_error_keeps_status_code_only():
    fake = Fake(dart={("A", 1): {"status": "020", "message": f"한도 초과 {FAKE_KEY}"}})
    conn = Conn()
    s, text, _ = _run(fake, conn, markets=("KR",))
    assert conn.finishes() == [("opendart_filings", "failed", 0, "opendart status 020")]
    _assert_clean(text)


def test_us_failure_with_5xx_retries_and_kr_continues():
    fake = Fake(dart={("A", 1): _ok([_item("R1")])}, sub_error=Response(503, f"down {FAKE_UA}"))
    conn = Conn()
    s, text, _ = _run(fake, conn)
    assert s["ok"] == 1 and s["failed"] == 1
    assert [f[:2] for f in conn.finishes()] == [("opendart_filings", "success"), ("sec_filings", "failed")]
    _assert_clean(text)


def test_missing_key_skips_market_without_ingest_runs():
    conn = Conn()
    env = {"OPENDART_KEY": FAKE_KEY, "DATABASE_URL": FAKE_DB}
    s, text, lines = _run(Fake(dart={("A", 1): _ok([_item("R1")])}), conn, env=env)
    assert "키 없음 → 건너뜀: sec_filings" in lines
    assert s["skipped"] == 1
    assert [e[1] for e in conn.log if e[0] == "start"] == ["opendart_filings"]
    conn2 = Conn()
    s2, _, lines2 = _run(Fake(), conn2, env={})
    assert conn2.log == [] and s2["skipped"] == 2 and s2["ok"] == 0
    assert "키 없음 → 건너뜀: opendart_filings" in lines2


def test_without_conn_counts_only():
    fake = Fake(dart={("A", 1): _ok([_item("R1"), _item("R2")])})
    s, text, _ = _run(fake, None)
    assert s["ok"] == 2 and s["rows"] == 3
    assert "(저장 안 함)" in text
    _assert_clean(text)


def test_period_uses_days(monkeypatch):
    fake = Fake()
    seen = {}

    def spy(fetch, key, start, end, **kw):
        seen["span"] = (start, end)
        return [], {"calls": 0, "by_kind": {}, "dropped_unlisted": 0}

    monkeypatch.setattr(F, "kr_filings", spy)
    _run(fake, None, markets=("KR",), days=5)
    assert seen["span"] == (date(2023, 12, 30), TODAY)


def test_main_db_connect_failure_returns_1(monkeypatch, capsys):
    def boom(url):
        raise RuntimeError(f"could not connect {url}")

    monkeypatch.setitem(sys.modules, "psycopg", types.SimpleNamespace(connect=boom))
    monkeypatch.setenv("DATABASE_URL", FAKE_DB)
    assert F.main([]) == 1
    out = capsys.readouterr()
    assert "DB 연결 실패(RuntimeError)" in out.out
    assert FAKE_DB not in out.out + out.err


def test_main_without_db_and_keys_returns_0(monkeypatch, capsys):
    for k in ("DATABASE_URL", "OPENDART_KEY", "SEC_USER_AGENT"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(F, "requests_fetch", lambda: Fake())
    assert F.main(["--days", "1", "--markets", "KR"]) == 0
    out = capsys.readouterr().out
    assert "DATABASE_URL 없음 → 저장 없이 건수만 확인" in out
    assert "키 없음 → 건너뜀: opendart_filings" in out and "sec_filings" not in out


def test_main_all_attempted_failed_returns_1(monkeypatch, capsys):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("OPENDART_KEY", FAKE_KEY)
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    monkeypatch.setattr(F, "requests_fetch", lambda: Fake(dart_error=Response(500, FAKE_KEY)))
    monkeypatch.setattr(F.time, "sleep", NO_SLEEP)  # main은 기본 sleep을 쓰므로 재시도가 실제로 기다리지 않게
    assert F.main(["--markets", "KR"]) == 1
    assert FAKE_KEY not in capsys.readouterr().out


@pytest.mark.parametrize("bad", ["0", "90", "x"])
def test_main_rejects_days_out_of_range(bad, capsys):
    with pytest.raises(SystemExit) as e:
        F.main(["--days", bad])
    assert e.value.code == 2


def test_main_rejects_unknown_market(capsys):
    with pytest.raises(SystemExit) as e:
        F.main(["--markets", "KR,JP"])
    assert e.value.code == 2


def test_run_rejects_days_out_of_range():
    with pytest.raises(ValueError):
        F.run({}, Fake(), days=0, out=lambda s: None)
    with pytest.raises(ValueError):
        F.run({}, Fake(), days=90, out=lambda s: None)


def test_kr_truncated_list_recorded_failed_no_rows():
    # 1쪽이 total_page 2·total_count 200인데 2쪽이 013: 잘린 목록은 failed로 남고 filings 표에는 한 줄도 넣지 않는다
    page1 = dict(_ok([_item("R1")], 2), total_count=200)
    conn = Conn()
    s, text, _ = _run(Fake(dart={("A", 1): page1}), conn, markets=("KR",))
    assert s["failed"] == 1 and s["ok"] == 0
    assert conn.finishes() == [("opendart_filings", "failed", 0, "opendart 목록이 잘림")]
    assert conn.saved == [] and not any(e[0] == "upsert" for e in conn.log)
    _assert_clean(text)
