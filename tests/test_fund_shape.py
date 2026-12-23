"""재무 응답 읽기(SEC·OpenDART): 빈 회사 목록·모르는 응답은 실패로. 가짜 fetch와 가짜 값만(인터넷 없음)."""
import io
import json
import re
import zipfile
from datetime import date
from pathlib import Path

import pytest

from quant.ingest import dart as D
from quant.ingest import sec
from quant.ingest.http import HttpError, Response
from quant.ingest.run import run
from quant.ingest.universe import US_STOCKS

UA = "가짜앱 secret-ua-value-123"
FAKE_MSG = "가짜 message 문구"


# ------------------------------------------------------------------ SEC 회사 목록
def _entry(ticker="TEST01", cik=1234):
    return {"cik_str": cik, "ticker": ticker, "title": "가짜종목A"}


@pytest.mark.parametrize("data", [{}, None, [], [_entry()], "글자", 3, {"0": None, "1": "글자", "2": {"ticker": "TEST01"}, "3": {"cik_str": 1}}])
def test_parse_tickers_bad_shapes(data):
    with pytest.raises(HttpError) as e:
        sec.parse_tickers(data)
    assert str(e.value) == "sec: 회사 목록 모양 이상"


def test_parse_tickers_skips_broken_entries():
    good = _entry("test01", 1234)
    broken = [None, "글자", [], {}, _entry("", 5), _entry("   ", 5), _entry(None, 5), _entry(7, 5), _entry("BAD01", 0), _entry("BAD02", -3),
              _entry("BAD03", "글자"), _entry("BAD04", None), _entry("BAD05", True), _entry("BAD06", 1.5), _entry("BAD07", [1])]
    data = {str(i): b for i, b in enumerate(broken)}
    assert sec.parse_tickers({**data, "good": good}) == {"TEST01": 1234}                  # 깨진 항목은 건너뛰고 정상 항목만
    assert sec.parse_tickers({"a": _entry("TEST02", "77"), "b": _entry("TEST03", 8.0)}) == {"TEST02": 77, "TEST03": 8}
    with pytest.raises(HttpError):                                                         # 담은 항목이 0개
        sec.parse_tickers(data)


# ------------------------------------------------------------------ SEC company_facts
def _item(val, end="2024-03-31", filed="2024-05-01", form="10-Q"):
    return {"val": val, "end": end, "start": "2024-01-01", "filed": filed, "form": form, "fy": 2024, "fp": "Q1"}


def _facts_body(concepts=("Revenues",)):
    return {"facts": {"us-gaap": {c: {"units": {"USD": [_item(100)]}} for c in concepts}}}


def _one(body):
    return lambda url, params=None, headers=None: Response(200, json.dumps(body))


@pytest.mark.parametrize("body", [{}, None, [], {"facts": None}, {"facts": []}, {"facts": "글자"}, {"cik": 1}])
def test_company_facts_bad_shapes(body):
    with pytest.raises(HttpError) as e:
        sec.company_facts(_one(body), 1234, "TEST01", UA)
    assert str(e.value) == "sec: 응답 모양 이상"


def test_company_facts_partial_concepts_ok():
    rows = sec.company_facts(_one(_facts_body()), 1234, "test01", UA)                       # 매출 태그만 있어도 정상
    assert [(r["concept"], r["value"], r["code"]) for r in rows] == [("revenue", 100.0, "TEST01")]
    assert sec.company_facts(_one({"facts": {}}), 1234, "TEST01", UA) == []                  # 정상 모양, 줄 0(run이 0건으로 실패시킨다)


# ------------------------------------------------------------------ run(): SEC 매일 수집
def _sec_fetch(tickers, facts_of=None):
    """tickers: 회사 목록 본문, facts_of: cik -> companyfacts 본문(기본은 매출 태그만 있는 정상 본문)."""
    def fetch(url, params=None, headers=None):
        if url == sec.TICKERS_URL:
            return Response(200, json.dumps(tickers))
        cik = int(re.search(r"CIK(\d+)\.json", url).group(1))
        body = (facts_of or {}).get(cik, _facts_body())
        return Response(200, json.dumps(body))
    return fetch


def _list_of(tickers):
    return {str(i): _entry(t, 1000 + i) for i, t in enumerate(tickers)}


def _run_sec(fetch):
    logs = []
    s = run({"SEC_USER_AGENT": UA}, fetch, None, date(2024, 1, 5), 5, out=logs.append, sources={"sec"})
    assert UA not in "\n".join(logs)                                                          # 출력에 가짜 SEC_USER_AGENT 값이 없다
    return s, logs


def test_run_sec_empty_list_fails_all():
    s, logs = _run_sec(_sec_fetch({}))
    assert (s["ok"], s["failed"]) == (0, 10)
    assert sum("sec: 회사 목록 모양 이상" in x for x in logs) == 10


def test_run_sec_one_ticker_missing_from_list():
    s, logs = _run_sec(_sec_fetch(_list_of(US_STOCKS[1:])))
    assert (s["ok"], s["failed"]) == (9, 1)
    assert sum("sec: CIK를 못 찾음" in x for x in logs) == 1


def test_run_sec_empty_facts_fails_only_that_ticker():
    tickers = _list_of(US_STOCKS)
    s, logs = _run_sec(_sec_fetch(tickers, {1003: {"facts": {}}}))
    assert (s["ok"], s["failed"]) == (9, 1) and s["rows"] == 9
    assert [x for x in logs if "실패" in x] and sum("sec: 0건" in x for x in logs) == 1
    assert any(x.startswith(f"sec {US_STOCKS[3]}: 실패") for x in logs)                       # 3번째 종목(CIK 1003)만


def test_run_sec_all_good():
    s, _ = _run_sec(_sec_fetch(_list_of(US_STOCKS)))
    assert (s["ok"], s["failed"]) == (10, 0)


# ------------------------------------------------------------------ OpenDART 회사 코드
def _zip(*files):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for name, text in files:
            z.writestr(name, text)
    return b.getvalue()


def _corrupt_deflate():
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("CORPCODE.xml", "<result>" + "<list><corp_code>00000001</corp_code><stock_code>000001</stock_code></list>" * 50 + "</result>")
    raw = bytearray(b.getvalue())
    for i in range(46, 56):                                # 로컬 헤더 뒤 압축 바이트를 바꾼다
        raw[i] ^= 0xFF
    return bytes(raw)


def _corp(raw):
    return D.corp_codes(lambda url, params=None, headers=None: Response(200, "", raw), "가짜키")


@pytest.mark.parametrize("raw", [
    _zip(("CORPCODE.xml", "<result><list><corp_code>00000002</corp_code><stock_code> </stock_code></list></result>")),   # 상장 회사 0곳
    _zip(("CORPCODE.xml", "<result></result>")),
    _zip(("CORPCODE.xml", "<result><list><corp_code>00000001")),                                                          # 깨진 XML
    _zip(("CORPCODE.xml", "")),
    _zip(),                                                                                                                # 파일 0개
    _zip(("CORPCODE.xml", '<?xml version="1.0" encoding="foo-bar"?><result></result>')),                                  # 모르는 인코딩
    _corrupt_deflate(),                                                                                                    # 압축 데이터가 깨짐
], ids=["no_listed", "empty_result", "broken_xml", "empty_file", "no_files", "unknown_encoding", "corrupt_deflate"])  # 고정 id: 압축 바이트에 시각이 들어 xdist 수집이 갈리지 않게
def test_corp_codes_bad_files(raw):
    with pytest.raises(HttpError) as e:
        _corp(raw)
    assert str(e.value).startswith("opendart: ") and "가짜키" not in str(e.value)
    assert str(e.value) in ("opendart: 상장 회사 0곳", "opendart: 회사 코드 파일 모양 이상", "opendart: 회사 코드 파일이 ZIP이 아님(키 확인)")


def test_corp_codes_skips_empty_corp_code():
    xml = ("<result><list><corp_code> </corp_code><stock_code>000001</stock_code></list><list><stock_code>000002</stock_code></list>"
           "<list><corp_code>00000003</corp_code><stock_code>000003</stock_code></list></result>")
    assert _corp(_zip(("CORPCODE.xml", xml))) == {"000003": "00000003"}


def test_corp_codes_not_zip_message_unchanged():
    with pytest.raises(HttpError, match="ZIP이 아님"):
        _corp(b'{"status":"010"}')


# ------------------------------------------------------------------ OpenDART 상태·목록 모양
def test_api_status():
    assert D.api_status({"status": "000"}) == "000" and D.api_status({"status": "013"}) == "013"
    for bad in (None, [], "000", {}, {"status": None}, {"status": 13}, {"status": "13"}, {"status": "0000"}, {"status": "١٢٣"},
                {"status": "가짜 message 문구"}, {"status": ["000"]}):
        assert D.api_status(bad) == "형식 밖"


def _api(body):
    return lambda url, params=None, headers=None: Response(200, json.dumps(body))


def _acct(body):
    return D.multi_accounts(_api(body), "가짜키", ["00000001"], 2024, "11011")


def test_multi_accounts_shapes():
    assert _acct({"status": "013", "message": FAKE_MSG}) == []
    item = {"stock_code": "TEST01"}
    assert _acct({"status": "000", "list": [item]}) == [item]
    for body in ({"status": "000"}, {"status": "000", "list": None}, {"status": "000", "list": []}, {"status": "000", "list": {"a": 1}},
                 {"status": "000", "list": ["글자"]}, {"status": "000", "list": [item, "글자"]}, {"status": "000", "list": [None]}):
        with pytest.raises(HttpError) as e:
            _acct(body)
        assert str(e.value) == "opendart: 응답 모양 이상"
    with pytest.raises(HttpError) as e:
        _acct({"status": "020", "message": FAKE_MSG})
    assert str(e.value) == "opendart: status 020" and FAKE_MSG not in str(e.value)
    for body in ({"message": FAKE_MSG}, {"status": None, "message": FAKE_MSG}, {"status": FAKE_MSG * 5}, ["000"], {"status": 13}):
        with pytest.raises(HttpError) as e:
            _acct(body)
        assert str(e.value) == "opendart: status 형식 밖" and FAKE_MSG not in str(e.value)


# ------------------------------------------------------------------ dart.jobs
CORP_ZIP = _zip(("CORPCODE.xml", "<result><list><corp_code>00000001</corp_code><stock_code>000001</stock_code></list>"
                 "<list><corp_code>00000002</corp_code><stock_code>000002</stock_code></list></result>"))


def _item_of(code="000001", name="매출액"):
    return {"stock_code": code, "account_nm": name, "fs_div": "CFS", "thstrm_dt": "2024.01.01 ~ 2024.03.31", "thstrm_amount": "10",
            "rcept_no": "20240515000001"}


def _dart_fetch(body):
    calls = []

    def fetch(url, params=None, headers=None):
        calls.append(url)
        return Response(200, "", CORP_ZIP) if "corpCode" in url else Response(200, json.dumps(body))
    fetch.calls = calls
    return fetch


def _jobs(codes, body):
    f = _dart_fetch(body)
    (_, fn), = D.jobs("가짜키", codes, date(2024, 6, 1), years=1)[:1]                          # 2024Q1 한 묶음
    return fn, f


def test_jobs_cases():
    fn, f = _jobs(["999998", "999999"], {"status": "000", "list": [_item_of()]})
    with pytest.raises(HttpError) as e:                                                       # 고유번호를 찾은 회사 0곳
        fn(f)
    assert str(e.value) == "opendart: 화면 종목의 고유번호 0곳" and not any("fnltt" in u for u in f.calls)
    fn, f = _jobs(["000001", "999999"], {"status": "000", "list": [_item_of()]})              # 한 종목만 없음 → 정상
    assert [r["value"] for r in fn(f)] == [10.0]
    fn, f = _jobs(["000001", "000002"], {"status": "000", "list": [_item_of(name="모르는 계정 이름")]})
    with pytest.raises(HttpError) as e:                                                       # 항목은 있는데 읽은 줄 0
        fn(f)
    assert str(e.value) == "opendart: 읽은 줄 0"
    fn, f = _jobs(["000001", "000002"], {"status": "013"})
    assert fn(f) == []                                                                        # 자료 없음
    fn, f = _jobs(["000001"], {"status": "000"})
    with pytest.raises(HttpError):                                                            # 000 + list 없음
        fn(f)


def test_jobs_later_empty_batch_stays_empty():
    codes = [f"{i:06d}" for i in range(1, 102)]                                               # 101곳 → 2묶음, 고유번호는 둘만
    f = _dart_fetch({"status": "000", "list": [_item_of()]})
    js = D.jobs("가짜키", codes, date(2024, 6, 1), years=1)
    assert [n for n, _ in js][:2] == ["2024Q1 1/2", "2024Q1 2/2"]
    assert js[1][1](f) == []                                                                  # 뒤쪽 묶음이 비는 것은 정상(우선주 등)


# ------------------------------------------------------------------ 문서
def test_data_sources_doc_paragraph():
    text = (Path(__file__).resolve().parent.parent / "docs" / "DATA_SOURCES.md").read_text(encoding="utf-8")
    paras = [p for p in text.split("\n\n") if p.startswith("재무 응답 읽기")]
    assert len(paras) == 1 and "013" in paras[0] and "갱신 표시" in paras[0]
