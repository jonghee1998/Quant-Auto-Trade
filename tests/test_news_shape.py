"""뉴스 수집: 모르는 응답 모양은 실패, 깨진 기사 한 줄은 그 줄만 버림."""
import json
from datetime import date
from pathlib import Path

import pytest

from quant.ingest import sources as S
from quant.ingest import universe as U
from quant.ingest.http import HttpError, Response
from quant.ingest.run import run

MARK = "BODYMARK_ZZ"
KEY = "FAKEKEY123"


class Fake:
    def __init__(self, body):
        self.body = body

    def __call__(self, url, params=None, headers=None):
        return Response(200, self.body if isinstance(self.body, str) else json.dumps(self.body))


def _naver(f):
    return S.naver_news(f, "코스피", KEY, KEY)


def _google(f):
    return S.google_news(f, "코스피")


def _fh_market(f):
    return S.finnhub_market_news(f, KEY)


def _fh(f):
    return S.finnhub_news(f, "TEST01", date(2024, 1, 1), date(2024, 1, 2), KEY)


def _msg(call, body):
    with pytest.raises(HttpError) as e:
        call(Fake(body))
    return str(e.value)


def test_naver_unknown_shape_raises():
    for body in (None, [], {MARK: 1}, {"items": None, "x": MARK}, {"items": {"a": MARK}}):
        m = _msg(_naver, body)
        assert m == "naver: 응답 모양 이상" and MARK not in m and KEY not in m


def test_finnhub_unknown_shape_raises():
    for call in (_fh_market, _fh):
        for body in (None, {"error": MARK}, json.dumps(MARK)):  # 글자(JSON 문자열)
            m = _msg(call, body)
            assert m == "finnhub: 응답 모양 이상" and MARK not in m and KEY not in m


def test_google_unknown_shape_raises():
    bodies = ["", "   ", f"<html><body>{MARK}</body></html>",  # XML로 읽히는 동의 화면
              f"<html><body>{MARK}<br></body>",  # XML로 안 읽히는 HTML
              f"<html><channel>{MARK}</channel></html>",  # channel은 있지만 맨 위가 rss가 아님
              f"<rss version='2.0'>{MARK}</rss>", f"<rss><item><title>{MARK}</title></item></rss>"]
    for body in bodies:
        m = _msg(_google, body)
        assert m == "google_news: 응답 모양 이상" and MARK not in m


def test_empty_lists_are_empty_results():
    assert _naver(Fake({"items": []})) == []
    assert _google(Fake("<rss><channel></channel></rss>")) == []
    assert _fh_market(Fake([])) == [] and _fh(Fake([])) == []


def _n(i, pub="Tue, 02 Jan 2024 09:00:00 +0900", title=None, url=True):
    d = {"title": title or f"합성 제목{i}", "link": f"https://example.com/n{i}"}
    if url is False:
        del d["link"]
    if pub is not ...:
        d["pubDate"] = pub
    return d


def _g(i, pub="Tue, 02 Jan 2024 06:30:00 GMT", title=None):
    t = f"<title>{title or f'합성 제목{i}'}</title>"
    p = "" if pub is None else f"<pubDate>{pub}</pubDate>"
    return f"<item>{t}<link>https://example.com/g{i}</link>{p}</item>"


def _rss(*items):
    return "<rss><channel>" + "".join(items) + "</channel></rss>"


def _f(i, dt=1704153600, drop=False, **kw):
    d = {"url": f"https://example.com/f{i}", "headline": f"합성 헤드라인{i}", "source": "가짜통신"}
    if not drop:
        d["datetime"] = dt
    d.update(kw)
    return d


def _fh_calls():
    return (_fh_market, _fh)


def test_one_bad_time_keeps_other_rows():
    for pub in (..., None, "날짜아님", 12345, ""):
        rows = _naver(Fake({"items": [_n(1), _n(2, pub), _n(3)]}))
        assert [r["title"] for r in rows] == ["합성 제목1", "합성 제목3"]
    for pub in ("Tue, 99 Foo 2024 09:00:00 +0900", None, "x"):
        rows = _google(Fake(_rss(_g(1), _g(2, pub), _g(3))))
        assert [r["title"] for r in rows] == ["합성 제목1", "합성 제목3"]
    rows = _naver(Fake({"items": [_n(1), _n(2, url=False), "문자열", _n(3)]}))
    assert len(rows) == 2
    for call in _fh_calls():
        for bad in (dict(drop=True), dict(dt=None), dict(dt=0), dict(dt="abc"), dict(dt=-5), dict(dt=10 ** 30), dict(dt=True)):
            rows = call(Fake([_f(1), _f(2, **bad), _f(3)]))
            assert [r["title"] for r in rows] == ["합성 헤드라인1", "합성 헤드라인3"], bad
        rows = call(Fake([_f(1, dt="1704153600"), 5, None, _f(3)]))  # 숫자 문자열은 받는다
        assert len(rows) == 2 and rows[0]["published_at"].startswith("2024-01-02T00:00:00")


def test_bad_title_or_url_drops_only_that_row():
    for title in (5, None, ""):  # 글자 아님·null·빈 글
        bad = _n(2)
        bad["title"] = title
        rows = _naver(Fake({"items": [_n(1), bad, _n(3)]}))
        assert [r["title"] for r in rows] == ["합성 제목1", "합성 제목3"], title
    no_title = _n(2)
    del no_title["title"]
    assert len(_naver(Fake({"items": [_n(1), no_title, _n(3)]}))) == 2
    for call in _fh_calls():
        for url in (..., None, 7, "  ", ""):
            bad = _f(2)
            if url is ...:
                del bad["url"]
            else:
                bad["url"] = url
            rows = call(Fake([_f(1), bad, _f(3)]))
            assert [r["title"] for r in rows] == ["합성 헤드라인1", "합성 헤드라인3"], url


def test_run_naver_all_empty_is_issue_per_query():
    env = {"NAVER_CLIENT_ID": "FAKEID", "NAVER_CLIENT_SECRET": "FAKESECRET"}
    s = run(env, Fake({"items": []}), None, today=date(2024, 1, 5), out=lambda m: None, sources={"naver"})
    assert s["issues"] == len(U.KR_NEWS_QUERIES) and s["failed"] == 0 and s["ok"] == len(U.KR_NEWS_QUERIES)


def test_more_dropped_than_kept_raises():
    bad_n = {"items": [_n(1), _n(2, None), _n(3, None)]}
    assert _msg(_naver, bad_n) == "naver: 읽지 못한 기사가 더 많음"
    assert len(_naver(Fake({"items": [_n(1), _n(2, None)]}))) == 1
    assert _msg(_google, _rss(_g(1), _g(2, None), _g(3, None))) == "google_news: 읽지 못한 기사가 더 많음"
    assert len(_google(Fake(_rss(_g(1), _g(2, None))))) == 1
    for call in _fh_calls():
        assert _msg(call, [_f(1), _f(2, dt=0), _f(3, drop=True)]) == "finnhub: 읽지 못한 기사가 더 많음"
        assert len(call(Fake([_f(1), _f(2, dt=0)]))) == 1


def test_empty_final_title_row_is_dropped():
    rows = _naver(Fake({"items": [_n(1), _n(2, title="<b></b>"), _n(3)]}))
    assert [r["title"] for r in rows] == ["합성 제목1", "합성 제목3"]
    bad = "<item><title> - 가짜언론사</title><link>https://example.com/gx</link><source>가짜언론사</source>" \
          "<pubDate>Tue, 02 Jan 2024 06:30:00 GMT</pubDate></item>"
    rows = _google(Fake(_rss(_g(1), bad, _g(3))))
    assert [r["title"] for r in rows] == ["합성 제목1", "합성 제목3"]
    rows = _fh(Fake([_f(1), _f(2), _f(3, headline="   "), _f(4, headline=7)]))
    assert len(rows) == 2


def test_naive_time_is_utc():
    [r] = _naver(Fake({"items": [_n(1, "Tue, 02 Jan 2024 09:00:00 -0000")]}))
    assert r["published_at"] == "2024-01-02T09:00:00+00:00"
    [r] = _google(Fake(_rss(_g(1, "Tue, 02 Jan 2024 06:30:00 -0000"))))
    assert r["published_at"].endswith("+00:00")
    [r] = _naver(Fake({"items": [_n(1, "Tue, 02 Jan 2024 09:00:00 +0900")]}))
    assert r["published_at"].endswith("+09:00")


def test_run_google_all_empty_is_issue_per_query():
    out = []
    s = run({}, Fake("<rss><channel></channel></rss>"), None, today=date(2024, 1, 5), out=out.append, sources={"google_news"})
    n = len(U.KR_NEWS_QUERIES) + len(U.US_NEWS_QUERIES)
    assert s["issues"] == n and s["failed"] == 0 and s["ok"] == n


def test_run_finnhub_all_empty_only_market_issue():
    s = run({"FINNHUB_TOKEN": KEY}, Fake([]), None, today=date(2024, 1, 5), out=lambda m: None, sources={"finnhub"})
    assert s["issues"] == 1 and s["failed"] == 0 and s["ok"] == len(U.US_NEWS_TICKERS) + 1


def test_run_finnhub_all_null_fails_every_job():
    out = []
    s = run({"FINNHUB_TOKEN": KEY}, Fake("null"), None, today=date(2024, 1, 5), out=out.append, sources={"finnhub"})
    assert s["ok"] == 0 and s["failed"] == len(U.US_NEWS_TICKERS) + 1
    assert KEY not in "\n".join(out)


def test_docs_have_news_paragraph():
    text = (Path(__file__).resolve().parents[1] / "docs" / "DATA_SOURCES.md").read_text(encoding="utf-8")
    paras = [p for p in text.split("\n\n") if p.startswith("뉴스 응답 읽기")]
    assert len(paras) == 1
    assert all(w in paras[0] for w in ("partial", "시간대", "종목 뉴스"))
