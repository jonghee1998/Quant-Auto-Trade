"""corp_codes 재시도: 주간 백필·정정공시 대조는 긴 규칙(5·15·30·60초), 매일 수집(dart.jobs)은 (2, 4)."""
import io
import json
import zipfile
from datetime import date

import pytest

from quant.ingest import dart as D
from quant.ingest import http as H
from quant.ingest.http import HttpError, Response

KEY12 = "FAKEKEYabcdef123456"


def _zip(xml: str) -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("CORPCODE.xml", xml)
    return b.getvalue()


CORP = _zip("<result><list><corp_code>00000003</corp_code><corp_name>가짜종목B</corp_name>"
            "<stock_code>000003</stock_code></list></result>")
NET = Response(0, "ConnectTimeout")
OK = Response(200, "", CORP)


class Seq:
    """정해 둔 응답을 차례로 준다(마지막은 반복). 요청 수를 센다."""
    def __init__(self, *resps):
        self.resps, self.n = list(resps), 0

    def __call__(self, url, params=None, headers=None):
        self.n += 1
        return self.resps.pop(0) if len(self.resps) > 1 else self.resps[0]


def test_corp_codes_retry_connection_then_ok():
    f, sl = Seq(NET, NET, NET, NET, OK), []
    m = D.corp_codes(f, KEY12, sleep=sl.append)
    assert m == {"000003": "00000003"} and sl == [5, 15, 30, 60] and f.n == 5


def test_corp_codes_retry_mixed_429_503():
    f, sl = Seq(Response(429, ""), Response(503, ""), Response(429, ""), Response(503, ""), OK), []
    m = D.corp_codes(f, KEY12, sleep=sl.append)
    assert m == {"000003": "00000003"} and sl == [5, 15, 30, 60] and f.n == 5


def test_corp_codes_gives_up_without_key_or_url():
    for resp, text in ((NET, "opendart: 연결 실패"), (Response(503, ""), "opendart: HTTP 503")):
        f, sl = Seq(resp), []
        with pytest.raises(HttpError) as e:
            D.corp_codes(f, KEY12, sleep=sl.append)
        assert f.n == 5 and sl == [5, 15, 30, 60]
        assert text in str(e.value) and KEY12 not in str(e.value) and "https" not in str(e.value)


def test_corp_codes_first_ok_no_sleep():
    f, sl = Seq(OK), []
    D.corp_codes(f, KEY12, sleep=sl.append)
    assert f.n == 1 and sl == []


def test_corp_codes_non_retry_status():
    f, sl = Seq(Response(403, "")), []
    with pytest.raises(HttpError):
        D.corp_codes(f, KEY12, sleep=sl.append)
    assert f.n == 1 and sl == []
    f, sl = Seq(NET, Response(403, "")), []
    with pytest.raises(HttpError):
        D.corp_codes(f, KEY12, sleep=sl.append)
    assert f.n == 2 and sl == [5]


@pytest.mark.parametrize("raw", [
    b"not a zip",
    _zip("<result></result>"),
    _zip("<result><list>"),
    _zip("<result><list><corp_code>1</corp_code><stock_code> </stock_code></list></result>"),
])
def test_corp_codes_bad_200_no_retry(raw):
    f, sl = Seq(Response(200, "", raw)), []
    with pytest.raises(HttpError):
        D.corp_codes(f, KEY12, sleep=sl.append)
    assert f.n == 1 and sl == []


def test_empty_zip_no_retry():
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w"):
        pass
    f, sl = Seq(Response(200, "", b.getvalue())), []
    with pytest.raises(HttpError):
        D.corp_codes(f, KEY12, sleep=sl.append)
    assert f.n == 1 and sl == []


def test_default_getters_unchanged_without_waits():
    for call in (H.get_json, H.get_text, H.get_bytes):
        f, sl = Seq(NET), []
        with pytest.raises(HttpError):
            call(f, "https://fake.invalid", source="t", sleep=sl.append)
        assert f.n == 3 and sl == [2, 4]


def test_get_bytes_waits_empty_means_no_retry():
    f, sl = Seq(NET), []
    with pytest.raises(HttpError):
        H.get_bytes(f, "https://fake.invalid", source="t", sleep=sl.append, waits=())
    assert f.n == 1 and sl == []


def test_jobs_corp_codes_daily_cap_and_recovery(monkeypatch):
    slept = []
    real = D.corp_codes  # sleep 기본값은 정의 때 묶이므로 감싸서 가짜 sleep을 넣는다(waits는 jobs가 준 그대로)
    monkeypatch.setattr(D, "corp_codes", lambda f, k, **kw: real(f, k, sleep=slept.append, **kw))
    phase = {"down": True}
    urls = []

    def fetch(url, params=None, headers=None):
        urls.append(url)
        if url.endswith("corpCode.xml"):
            return Response(503, "") if phase["down"] else OK
        return Response(200, json.dumps({"status": "013", "list": []}))

    js = D.jobs(KEY12, ["000003"], date(2026, 12, 1), years=2)
    assert len(js) >= 8
    for _, fn in js[:6]:
        with pytest.raises(HttpError):
            fn(fetch)
    assert len([u for u in urls if u.endswith("corpCode.xml")]) == 18 and slept == [2, 4] * 6
    phase["down"] = False
    js[6][1](fetch)
    js[7][1](fetch)
    assert len([u for u in urls if u.endswith("corpCode.xml")]) == 19
