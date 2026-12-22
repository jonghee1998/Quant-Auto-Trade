"""공개 로그 규칙: HTTP 실패 메시지에는 소스·상태·대문자 오류 코드만 남고 응답 본문·키는 남지 않는다."""
from urllib.parse import quote, quote_plus

import pytest

from quant.ingest.http import HttpError, Response, get_json, get_text

FAKE_KEY = "FAKEkeyABCDEFGH12+/=="
CODE = "SERVICE_KEY_IS_NOT_REGISTERED_ERROR"


class FakeFetch:
    """정해 둔 (상태, 본문)을 차례로 돌려준다. 인터넷에 접속하지 않는다."""
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = 0

    def __call__(self, url, params=None, headers=None):
        self.calls += 1
        status, body = self.responses.pop(0)
        return Response(status, body)


def _err(fetch, params=None, headers=None, source="t", call=get_json) -> str:
    with pytest.raises(HttpError) as e:
        call(fetch, "https://fake.invalid", params, headers, source=source, sleep=lambda s: None)
    return str(e.value)


def test_403_html_keeps_status_and_code_only():
    body = ("<html><body><p>This secret-looking sentence explains the problem in detail.</p>"
            f"<div>{CODE}</div></body></html>")
    msg = _err(FakeFetch((403, body)), source="data.go.kr")
    assert "HTTP 403" in msg and CODE in msg
    assert "<html" not in msg and "secret-looking" not in msg and "sentence" not in msg
    assert msg == f"data.go.kr: HTTP 403 · {CODE}"


@pytest.mark.parametrize("form", [FAKE_KEY, quote(FAKE_KEY, safe=""), quote_plus(FAKE_KEY)])
def test_key_in_body_is_hidden_with_fragments(form):
    body = f"<error><key>{form}</key><code>{CODE}</code></error>"
    msg = _err(FakeFetch((401, body)), params={"serviceKey": FAKE_KEY})
    for f in (FAKE_KEY, quote(FAKE_KEY, safe=""), quote_plus(FAKE_KEY)):
        assert f not in msg
    assert "ABCDEFGH12" not in msg
    assert CODE in msg and "HTTP 401" in msg


def test_key_fragment_alone_in_body_is_dropped():
    # 본문에 키의 대문자 덩어리만 잘려 나와도(원문이 통째로 없어 redact가 못 가려도) 오류 코드로 뽑지 않는다
    msg = _err(FakeFetch((400, "bad key ABCDEFGH12 given")), params={"serviceKey": FAKE_KEY})
    assert msg == "t: HTTP 400"


def test_header_token_value_is_hidden():
    body = "invalid token FAKETOKEN12345678 for request"
    msg = _err(FakeFetch((401, body)), headers={"Authorization": "Token FAKETOKEN12345678"}, call=get_text)
    assert "FAKETOKEN12345678" not in msg and "FAKETOKEN" not in msg
    assert msg == "t: HTTP 401"


def test_200_non_json_keeps_phrase_without_html():
    page = "<html><head><title>점검 중</title></head><body><h1>서비스 점검 안내</h1></body></html>"
    f = FakeFetch((200, page), (200, page), (200, page))
    msg = _err(f, source="krx")
    assert "JSON이 아니다" in msg
    assert "<" not in msg and "점검" not in msg
    assert f.calls == 3  # 재시도 동작 유지


@pytest.mark.parametrize("body", ["", "   ", "not found here, sorry 404", "<p>Error Occurred</p>"])
def test_no_code_word_leaves_status_only(body):
    assert _err(FakeFetch((404, body)), source="src") == "src: HTTP 404"


def test_500_to_the_end_keeps_http5_marker():
    f = FakeFetch((500, "Internal Server Error"), (500, ""), (502, "<html>Bad gateway</html>"))
    msg = _err(f)
    assert "HTTP 5" in msg and msg == "t: HTTP 502"
    assert f.calls == 3


def test_at_most_three_codes_in_order():
    body = "FIRST_CODE SECOND_CODE FIRST_CODE THIRD_CODE FOURTH_CODE"
    assert _err(FakeFetch((400, body))) == "t: HTTP 400 · FIRST_CODE · SECOND_CODE · THIRD_CODE"
