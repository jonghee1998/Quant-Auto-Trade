"""공시 목록 수집(quant/ingest/filings.py) — 가짜 Fetch만, 인터넷 없음. 값은 모두 합성."""
import json
from datetime import date, datetime, timezone

import pytest

from quant.ingest import filings as F
from quant.ingest.http import Response

FAKE_KEY = "FAKEKEY-0000-TEST"
NO_SLEEP = lambda s: None  # noqa: E731


def _item(rno, code="TEST01", dt="20240102", title="합성 공시 A"):
    return {"rcept_no": rno, "stock_code": code, "rcept_dt": dt, "report_nm": title, "corp_name": "가짜회사"}


class DartFake:
    """pages[(종류, 쪽)] → 응답 dict. 없는 (종류, 쪽)은 013."""

    def __init__(self, pages):
        self.pages = pages
        self.calls = []

    def __call__(self, url, params=None, headers=None):
        self.calls.append((url, dict(params or {})))
        body = self.pages.get((params["pblntf_ty"], params["page_no"]), {"status": "013", "message": "조회된 데이타가 없습니다."})
        return Response(200, json.dumps(body))


def _ok(items, total=1):
    return {"status": "000", "message": "정상", "total_page": total, "total_count": len(items) * total, "list": items}


D0, D1 = date(2024, 1, 1), date(2024, 1, 31)


def test_kr_pagination_and_params():
    fake = DartFake({("A", 1): _ok([_item("R1")], 3), ("A", 2): _ok([_item("R2")], 3), ("A", 3): _ok([_item("R3")], 3)})
    rows, meta = F.kr_filings(fake, FAKE_KEY, D0, D1, sleep=NO_SLEEP)
    assert [r["receipt_no"] for r in rows] == ["R1", "R2", "R3"]
    assert [c[1]["page_no"] for c in fake.calls if c[1]["pblntf_ty"] == "A"] == [1, 2, 3]
    assert meta["calls"] == 5  # A 3장 + B·I 한 장씩(013)
    assert meta["by_kind"] == {"정기": 3, "주요사항": 0, "거래소": 0}
    p = fake.calls[0][1]
    assert fake.calls[0][0] == F.DART_LIST_URL
    assert (p["bgn_de"], p["end_de"], p["page_count"]) == ("20240101", "20240131", 100)
    assert "corp_code" not in p
    r = rows[0]
    assert (r["market"], r["code"], r["kind"], r["title"], r["source"]) == ("KR", "TEST01", "정기", "합성 공시 A", "opendart")


def test_kr_013_empty():
    fake = DartFake({})
    rows, meta = F.kr_filings(fake, FAKE_KEY, D0, D1, sleep=NO_SLEEP)
    assert rows == [] and meta["calls"] == 3 and meta["rows"] == 0 and not meta["truncated"]


@pytest.mark.parametrize("status", ["020", "010", "011", "012", "901", "800"])
def test_kr_stop_status_no_more_calls_and_no_secret(status):
    fake = DartFake({("A", 1): _ok([_item("R1")], 2),
                     ("A", 2): {"status": status, "message": f"가짜 안내 {FAKE_KEY}"}})
    with pytest.raises(F.FilingsError) as ei:
        F.kr_filings(fake, FAKE_KEY, D0, D1, sleep=NO_SLEEP)
    assert str(ei.value) == f"opendart status {status}"
    assert FAKE_KEY not in str(ei.value) and "가짜 안내" not in str(ei.value)
    assert len(fake.calls) == 2  # 멈춘 뒤 B·I는 부르지 않는다


def test_kr_max_calls_truncated():
    fake = DartFake({("A", p): _ok([_item(f"R{p}")], 5) for p in range(1, 6)})
    rows, meta = F.kr_filings(fake, FAKE_KEY, D0, D1, max_calls=2, sleep=NO_SLEEP)
    assert len(fake.calls) == 2 and meta["truncated"] is True
    assert [r["receipt_no"] for r in rows] == ["R1", "R2"]


def test_kr_drops_counted():
    items = [_item("R1"), _item("R2", code=""), _item("R3", code=None), _item("R4", code="12"),
             _item("R5", dt="20241340"), _item("R6", dt="2024-01-02"), _item("R7", title="   "), _item("R8", title=None),
             _item("R9", code=" test02 ", title="  합성   공시\nB  ")]
    rows, meta = F.kr_filings(DartFake({("A", 1): _ok(items)}), FAKE_KEY, D0, D1, sleep=NO_SLEEP)
    assert [r["receipt_no"] for r in rows] == ["R1", "R9"]
    assert (meta["dropped_unlisted"], meta["dropped_bad_date"], meta["dropped_no_title"]) == (3, 2, 2)
    assert rows[1]["code"] == "TEST02" and rows[1]["title"] == "합성 공시 B"


def test_kr_title_truncated():
    rows, _ = F.kr_filings(DartFake({("A", 1): _ok([_item("R1", title="가" * 400)])}), FAKE_KEY, D0, D1, sleep=NO_SLEEP)
    assert len(rows[0]["title"]) == 300


def test_kr_duplicate_across_kinds_keeps_first():
    fake = DartFake({("A", 1): _ok([_item("R1", title="합성 공시 A")]), ("I", 1): _ok([_item("R1", title="합성 공시 I"), _item("R2")])})
    rows, meta = F.kr_filings(fake, FAKE_KEY, D0, D1, sleep=NO_SLEEP)
    assert [(r["receipt_no"], r["kind"]) for r in rows] == [("R1", "정기"), ("R2", "거래소")]
    assert meta["by_kind"] == {"정기": 1, "주요사항": 0, "거래소": 1}


@pytest.mark.parametrize("start,end", [(date(2024, 1, 1), date(2024, 3, 31)), (date(2024, 2, 1), date(2024, 1, 1))])
def test_kr_bad_range_no_calls(start, end):
    fake = DartFake({})
    with pytest.raises(ValueError):
        F.kr_filings(fake, FAKE_KEY, start, end, sleep=NO_SLEEP)
    assert fake.calls == []


def test_kr_89_days_allowed():
    fake = DartFake({})
    F.kr_filings(fake, FAKE_KEY, date(2024, 1, 1), date(2024, 3, 30), sleep=NO_SLEEP)
    assert len(fake.calls) == 3


def test_kr_filed_at_end_of_day_kst():
    rows, _ = F.kr_filings(DartFake({("B", 1): _ok([_item("R1", dt="20240105")])}), FAKE_KEY, D0, D1, sleep=NO_SLEEP)
    fa = rows[0]["filed_at"]
    assert fa.tzinfo is not None
    assert fa.astimezone(timezone.utc) == datetime(2024, 1, 5, 14, 59, 59, tzinfo=timezone.utc)
    assert rows[0]["kind"] == "주요사항"


# ── 미국 ────────────────────────────────────────────────────────────────────

def _recent(acc, days, forms, descs=None):
    r = {"accessionNumber": acc, "filingDate": days, "form": forms}
    if descs is not None:
        r["primaryDocDescription"] = descs
    return {"cik": "1", "filings": {"recent": r}}


class SecFake:
    def __init__(self, by_cik, tickers=None):
        self.by_cik = by_cik
        self.tickers = tickers or {}
        self.calls = []

    def __call__(self, url, params=None, headers=None):
        self.calls.append((url, dict(headers or {})))
        if url == "https://www.sec.gov/files/company_tickers.json":
            return Response(200, json.dumps({str(i): {"ticker": t, "cik_str": c} for i, (t, c) in enumerate(self.tickers.items())}))
        for cik, body in self.by_cik.items():
            if url.endswith(f"CIK{cik:010d}.json"):
                return Response(200, json.dumps(body))
        return Response(404, "")


U0, U1 = date(2024, 1, 1), date(2024, 3, 31)
UA = "fake-agent test@example.com"


def test_us_forms_period_and_title():
    body = _recent(["A1", "A2", "A3", "A4", "A5", "A6"],
                   ["2024-01-10", "2024-02-01", "2023-12-31", "2024-03-31", "2024-13-01", "2024-02-02"],
                   ["8-K", "4", "10-Q", "10-K", "8-K", "6-K"],
                   ["합성 설명", "", "", "", "", "  "])
    rows, meta = F.us_filings(SecFake({1: body}), UA, ["test"], U0, U1, cik_map={"TEST": 1}, sleep=NO_SLEEP)
    assert [r["receipt_no"] for r in rows] == ["A1", "A4", "A6"]
    assert rows[0]["title"] == "8-K 합성 설명"
    assert rows[1]["title"] == "10-K" and rows[2]["title"] == "6-K"
    assert all(r["code"] == "TEST" and r["market"] == "US" and r["source"] == "sec" for r in rows)
    assert meta["dropped_bad_date"] == 1
    fa = rows[0]["filed_at"]
    # 1월 뉴욕은 UTC-5 → 23:59:59 EST = 다음날 04:59:59 UTC
    assert fa.astimezone(timezone.utc) == datetime(2024, 1, 11, 4, 59, 59, tzinfo=timezone.utc)


def test_us_no_cik_skipped_and_user_agent():
    fake = SecFake({1: _recent(["A1"], ["2024-01-10"], ["10-Q"])})
    rows, meta = F.us_filings(fake, UA, ["TEST", "NOPE"], U0, U1, cik_map={"TEST": 1}, sleep=NO_SLEEP)
    assert meta["no_cik"] == 1 and meta["calls"] == 1 and len(fake.calls) == 1
    assert fake.calls[0][0] == "https://data.sec.gov/submissions/CIK0000000001.json"
    assert fake.calls[0][1]["User-Agent"] == UA


def test_us_ticker_map_fetched_when_missing():
    fake = SecFake({1: _recent(["A1"], ["2024-01-10"], ["10-Q"])}, tickers={"TEST": 1})
    rows, _ = F.us_filings(fake, UA, ["TEST"], U0, U1, sleep=NO_SLEEP)
    assert len(rows) == 1 and len(fake.calls) == 2
    assert all(c[1]["User-Agent"] == UA for c in fake.calls)


def test_us_parallel_arrays_shortest():
    body = _recent(["A1", "A2", "A3"], ["2024-01-10", "2024-01-11"], ["10-Q", "10-Q", "10-Q"])  # 설명 배열 없음
    rows, _ = F.us_filings(SecFake({1: body}), UA, ["TEST"], U0, U1, cik_map={"TEST": 1}, sleep=NO_SLEEP)
    assert [r["receipt_no"] for r in rows] == ["A1", "A2"] and rows[0]["title"] == "10-Q"
    body = _recent(["A1", "A2"], ["2024-01-10", "2024-01-11"], ["10-Q", "10-Q"], ["합성 설명"])
    rows, _ = F.us_filings(SecFake({1: body}), UA, ["TEST"], U0, U1, cik_map={"TEST": 1}, sleep=NO_SLEEP)
    assert [r["receipt_no"] for r in rows] == ["A1"]


def _us(body, **kw):
    return F.us_filings(SecFake({1: body}), UA, ["TEST"], U0, U1, cik_map={"TEST": 1}, sleep=NO_SLEEP, **kw)


@pytest.mark.parametrize("body", [
    {"filings": None},
    {"cik": "1"},
    {"filings": {"recent": None}},
    {"filings": {"recent": {"accessionNumber": ["A1"], "filingDate": ["2024-01-10"]}}},
    {"filings": {"recent": {"accessionNumber": ["A1"], "filingDate": "2024-01-10", "form": ["10-Q"]}}},
    {"filings": {"recent": {"accessionNumber": ["A1"], "filingDate": ["2024-01-10"], "form": ["10-Q"],
                            "primaryDocDescription": "합성 설명"}}},
])
def test_us_unknown_shape_raises(body):
    with pytest.raises(F.FilingsError) as ei:
        _us(body)
    assert str(ei.value) == "sec 응답 모양 이상"


def test_us_empty_arrays_is_zero_rows():
    rows, meta = _us(_recent([], [], []))
    assert rows == [] and meta["mismatched"] == 0 and meta["dropped_no_receipt"] == 0


def test_us_mismatched_lengths_counted():
    rows, meta = _us(_recent(["A1", "A2"], ["2024-01-10"], ["10-Q", "10-Q"]))
    assert [r["receipt_no"] for r in rows] == ["A1"] and meta["mismatched"] == 1
    _, meta = _us(_recent(["A1"], ["2024-01-10"], ["10-Q"], ["합성 설명", "추가"]))
    assert meta["mismatched"] == 1
    _, meta = _us(_recent(["A1"], ["2024-01-10"], ["10-Q"], None))
    assert meta["mismatched"] == 0


def test_us_blank_receipt_counted():
    rows, meta = _us(_recent(["", "  ", "A3"], ["2024-01-10"] * 3, ["10-Q"] * 3))
    assert [r["receipt_no"] for r in rows] == ["A3"] and meta["dropped_no_receipt"] == 2


def test_us_all_cik_missing_raises():
    fake = SecFake({1: _recent([], [], [])})
    with pytest.raises(F.FilingsError) as ei:
        F.us_filings(fake, UA, ["NOPE", "NOPE2"], U0, U1, cik_map={"TEST": 1}, sleep=NO_SLEEP)
    assert str(ei.value) == "sec CIK 0개" and fake.calls == []
    rows, meta = F.us_filings(fake, UA, [], U0, U1, cik_map={"TEST": 1}, sleep=NO_SLEEP)
    assert rows == [] and meta["calls"] == 0


def test_docs_filings_section_mentions_mismatched():
    from pathlib import Path
    text = (Path(__file__).resolve().parent.parent / "docs" / "DATA_SOURCES.md").read_text(encoding="utf-8")
    section = text.split("## 공시 목록(filings)")[1].split("\n## ")[0]
    assert "mismatched" in section and "dropped_no_receipt" in section and "회사 목록" in section


def test_us_pause_between_tickers():
    fake = SecFake({1: _recent([], [], []), 2: _recent([], [], []), 3: _recent([], [], [])})
    slept = []
    F.us_filings(fake, UA, ["TEST", "TESTB", "TESTC"], U0, U1, cik_map={"TEST": 1, "TESTB": 2, "TESTC": 3},
                 sleep=slept.append, pause=0.25)
    assert slept == [0.25, 0.25]


# ── 저장 ────────────────────────────────────────────────────────────────────

class FakeCursor:
    def __init__(self, log):
        self.log = log

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def executemany(self, sql, params):
        self.log.append((sql, list(params)))


class FakeConn:
    def __init__(self):
        self.log = []

    def cursor(self):
        return FakeCursor(self.log)


def _row(rno, title="합성 공시 A"):
    return {"receipt_no": rno, "market": "KR", "code": "TEST01", "kind": "정기", "title": title,
            "filed_at": datetime(2024, 1, 2, 14, 59, 59, tzinfo=timezone.utc), "source": "opendart"}


def test_upsert_dedup_and_sql():
    conn = FakeConn()
    n = F.upsert_filings(conn, [_row("R1"), _row("R2"), _row("R1", "합성 공시 B")])
    assert n == 2
    sql, params = conn.log[0]
    assert "on conflict (receipt_no)" in sql
    assert len(params) == 2
    assert [p for p in params if p[0] == "R1"][0][4] == "합성 공시 B"


def test_upsert_empty_no_db():
    conn = FakeConn()
    assert F.upsert_filings(conn, []) == 0 and conn.log == []
