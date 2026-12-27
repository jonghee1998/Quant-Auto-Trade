import datetime as dt
import json
import pytest

from quant.brief import core as B
from quant.brief import run as R


def _n(title, pub, src="finnhub_market", at="2024-01-02T10:00:00+00:00", url=None):
    return {"title": title, "publisher": pub, "source": src, "published_at": at, "url": url or f"https://e.example/{pub}/{title[:5]}"}


def test_cluster_counts_outlets_and_ranks_hot_first():
    rows = [_n("합성 연준 금리 동결 결정 발표", "통신A"), _n("합성 연준 금리 동결 결정", "통신B"),
            _n("합성 연준, 금리 동결 결정 발표", "통신C"), _n("합성 유가 소폭 하락", "통신A", at="2024-01-02T11:00:00+00:00"),
            _n("합성 코스피 하락 마감 외국인 매도", "합성일보", "google_news"), _n("Should You Buy 합성 Stock?", "Zacks")]
    c = B.cluster_news(rows)
    assert c[0]["outlets"] == 3 and len(c[0]["articles"]) == 3  # 3곳이 다룬 사건이 맨 위
    assert {x["where"] for x in c} == {"미국", "한국"}
    assert not any("Should You Buy" in t for x in c for t in x["titles"])  # 낚시형 제외


def test_trend_targets_top_n_and_parts():
    uni = [{"code": f"TEST{i:02d}", "name": f"가짜종목{i}", "market": "KR", "kind": "주식", "r": [i, -i, None]} for i in range(40)]
    uni += [{"code": "FAKE1", "name": "가짜ETF", "market": "US", "kind": "업종", "r": [1, 2, 3]}]
    p = B.trend_targets(uni, {"KR": [0, 0, 0], "US": [1, 1, 1]}, n=15)
    kr = {e["code"] for e in p["why-kr-stock"]}
    assert len(kr) == 30  # 1개월 강/약 15씩 = 3개월에서 뒤집혀 같은 종목
    assert "TEST39" in kr and "TEST20" not in kr
    assert p["why-us"][0]["key"] == "US:FAKE1"


MAIN_IN = {"news": [{"id": "n1"}]}
GOOD_MAIN = {
    "today": {"what": "미국은 내렸어요.", "why": "물가가 높았어요.", "why_news": ["n1", "없는것"],
              "next": [{"what": "고용 지표", "why": "강하면 금리 인하가 늦어져요."}]},
    "market": {"us": "금리 걱정 장.", "kr": "환율 부담."},
    "news": [{"id": "n1", "cat": "금리·연준", "title": "합성 제목", "summary": ["a", "b", "c"], "meaning": "의미",
              "where": "미국", "outlets": 3, "links": [{"name": "통신A", "url": "https://e.example/a"}]}] * 3,
}


def test_check_main_ok_and_filters_unknown_ids():
    m = B.check_main(GOOD_MAIN, MAIN_IN)
    assert m["today"]["why_news"] == ["n1"] and len(m["news"]) == 3


@pytest.mark.parametrize("bad", [
    {**GOOD_MAIN, "today": {**GOOD_MAIN["today"], "next": []}},
    {**GOOD_MAIN, "news": [{**GOOD_MAIN["news"][0], "cat": "엉뚱"}] * 3},
    {**GOOD_MAIN, "news": [{**GOOD_MAIN["news"][0], "links": [{"name": "x", "url": "javascript:alert(1)"}]}] * 3},
    {**GOOD_MAIN, "market": {"us": "", "kr": "x"}},
])
def test_check_main_rejects(bad):
    with pytest.raises(B.BriefError):
        B.check_main(bad, MAIN_IN)


def test_check_why_keeps_good_items_only_and_merge():
    inp = {"items": [{"key": "KR:TEST01"}, {"key": "KR:TEST02"}]}
    out = {"items": {"KR:TEST01": {"line": "수주 공시", "text": "설명", "tags": ["공시"], "confidence": "높음",
                                   "evidence": [{"type": "공시", "label": "합성 공시", "url": "https://e.example/d"}]},
                     "KR:TEST02": {"line": "", "text": "x"}, "KR:NOPE": {"line": "x", "text": "y"}}}
    w = B.check_why(out, inp)
    assert list(w["items"]) == ["KR:TEST01"]
    p = B.merge({"quotes": [], "ai": {"why": {"KR:OLD": {}}}}, {"why-kr-stock": w}, generated_at="t")
    assert set(p["ai"]["why"]) == {"KR:OLD", "KR:TEST01"} and p["ai"]["generatedAt"] == "t" and p["quotes"] == []


def test_cluster_korean_titles_despite_particles():
    rows = [_n("코스피가 6% 급락하며 4700선 마감", "합성일보", "google_news"),
            _n("코스피는 6% 급락, 4700선으로 마감", "합성경제", "google_news"),
            _n("[속보] 코스피 6% 급락 4700선 마감", "합성뉴스", "google_news"),
            _n("원달러 환율 10원 올라 1342원", "합성일보", "google_news")]
    c = B.cluster_news(rows)
    assert c[0]["outlets"] == 3 and c[0]["where"] == "한국"
    assert len(c) == 2


def test_merge_records_data_date():
    p = B.merge({}, {"main": {"today": {}, "market": {}, "news": []}}, generated_at="t", data_date="2024-01-02")
    assert p["ai"]["date"] == "2024-01-02"


def test_split_parts_by_rank_into_chunks_of_22_or_less():
    items = [{"key": f"KR:TEST{i:02d}", "lists": [f"1개월 강한 {i % 15 + 1}위", "3개월 약한 9위"]} for i in range(66)]
    p = B.split_parts({"why-kr-stock": items, "why-us": items[:10]})
    assert sorted(p) == ["why-kr-stock-1", "why-kr-stock-2", "why-kr-stock-3", "why-us"]
    assert [len(p[f"why-kr-stock-{i}"]) for i in (1, 2, 3)] == [22, 22, 22]
    assert {e["key"] for k in p if k.startswith("why-kr") for e in p[k]} == {e["key"] for e in items}   # 빠진 종목 없음
    assert B.best_rank(p["why-kr-stock-1"][0]) == 1 and B.best_rank(p["why-kr-stock-3"][0]) == 1     # 조각마다 높은 순위부터
    assert B.best_rank({"lists": []}) == 99


def test_check_why_drops_copied_sentences_and_unsupported_low_confidence():
    inp = {"items": [{"key": f"KR:TEST{i:02d}"} for i in range(6)]}
    same = {"line": "뚜렷한 이유를 못 찾았어요", "text": "뚜렷한 이유를 못 찾았어요.", "confidence": "낮음", "evidence": []}
    good = {"line": "수주 공시", "text": "합성 공시로 올랐어요.", "confidence": "보통", "evidence": [{"type": "공시", "label": "합성 공시", "url": "https://e.example/d"}]}
    copy = dict(good, text="업종 전체가 올랐어요.")
    out = {"items": {"KR:TEST00": same, "KR:TEST01": dict(same), "KR:TEST02": dict(same), "KR:TEST03": good,
                     "KR:TEST04": {"line": "x", "text": "혼자만 근거 없이 낮음", "confidence": "낮음", "evidence": []}}}
    w = B.check_why(out, inp)
    assert list(w["items"]) == ["KR:TEST03"] and set(w["dropped"]) == {"KR:TEST00", "KR:TEST01", "KR:TEST02", "KR:TEST04"}
    three = B.check_why({"items": {f"KR:TEST{i:02d}": dict(copy) for i in range(3)}}, inp)      # 근거가 있어도 같은 문장 3개면 복사로 본다
    assert three["items"] == {} and len(three["dropped"]) == 3
    p = B.merge({"ai": {"why": {"KR:TEST00": {"line": "어제 값"}, "KR:OLD": {}}}}, {"why-kr-stock-1": w}, generated_at="t")
    assert set(p["ai"]["why"]) == {"KR:OLD", "KR:TEST03"}                                       # 버린 종목은 이전 값도 지운다


def test_match_news_needs_name_in_title_and_recent_date():
    rows = [{"title": "가짜종목A 대규모 수주", "url": "https://e.example/1", "publisher": None, "published_at": "2026-11-20T09:00:00+09:00"},
            {"title": "가짜종목A 대규모 수주", "url": "https://e.example/2", "publisher": None, "published_at": "2026-11-19T09:00:00+09:00"},
            {"title": "다른 회사 소식", "url": "https://e.example/3", "publisher": None, "published_at": "2026-11-21T09:00:00+09:00"},
            {"title": "가짜종목A 옛날 기사", "url": "https://e.example/4", "publisher": None, "published_at": "2026-09-01T09:00:00+09:00"},
            {"title": "가짜종목A 내일 기사", "url": "https://e.example/5", "publisher": None, "published_at": "2026-11-28T09:00:00+09:00"}]
    got = B.match_news("가짜종목A", rows, "2026-11-27")
    assert [g["url"] for g in got] == ["https://e.example/1"] and got[0]["at"] == "2026-11-20"   # 같은 제목은 한 번, 미래·옛 기사 제외


def test_item_news_search_uses_naver_with_keys_else_google_news():
    from quant.brief import run as R
    from quant.ingest.http import Response
    calls = []

    def fetch(url, params=None, headers=None):
        if "news.google.com" in url:
            calls.append(("google", params["q"]))
            name = params["q"].split('"')[1]
            return Response(200, f"""<rss><channel><item><title>{name} 공장 증설 - 합성일보</title><link>https://e.example/g</link>
                <pubDate>Thu, 26 Nov 2026 10:00:00 +0900</pubDate><source>합성일보</source></item></channel></rss>""")
        calls.append(("naver", params["query"]))
        return Response(200, json.dumps({"items": [{"title": f"{params['query']} 신제품 발표", "originallink": "https://e.example/n",
                                                    "pubDate": "Thu, 26 Nov 2026 10:00:00 +0900"}]}))
    items = [{"key": "KR:TEST01", "name": "가짜종목A", "market": "KR", "kind": "주식", "news": []},
             {"key": "KR:TEST02", "name": "가짜종목B", "market": "KR", "kind": "주식", "news": [{"title": "t"}] * 3},
             {"key": "US:FAKE1", "name": "Fake", "market": "US", "kind": "주식", "news": []}]
    quiet = dict(log=lambda s: None, sleep=lambda s: None)
    got = R._search_item_news(items, "2026-11-27", {"NAVER_CLIENT_ID": "FAKE-ID", "NAVER_CLIENT_SECRET": "FAKE-SECRET"}, fetch, **quiet)
    assert calls == [("naver", "가짜종목A")] and got["KR:TEST01"][0]["title"] == "가짜종목A 신제품 발표"   # 뉴스 모자란 한국 주식만
    calls.clear()
    got = R._search_item_news(items, "2026-11-27", {}, fetch, **quiet)                                 # 키 없으면 구글 뉴스(최근 30일)
    assert calls == [("google", '"가짜종목A" when:30d')] and got["KR:TEST01"][0] == {
        "title": "가짜종목A 공장 증설", "url": "https://e.example/g", "publisher": "합성일보", "at": "2026-11-26"}

    def broken(url, params=None, headers=None):
        return Response(500, "x")
    assert R._search_item_news(items * 4, "2026-11-27", {}, broken, **quiet) == {}                     # 실패해도 멈추지 않고 빈 값


def test_next_new_shape_and_old_shape():
    new = {"when": "12월 9일(수)", "what": "합성 금리 결정", "expect": "동결 예상", "good": "인하 신호면 좋아요", "bad": "인상 얘기면 나빠요"}
    m = B.check_main({**GOOD_MAIN, "today": {**GOOD_MAIN["today"], "next": [new, GOOD_MAIN["today"]["next"][0]]}}, MAIN_IN)
    assert m["today"]["next"][0] == new                       # 좋은/나쁜 경우가 있으면 why 없이도 통과
    assert m["today"]["next"][1] == {"what": "고용 지표", "why": "강하면 금리 인하가 늦어져요."}
    with pytest.raises(B.BriefError):                         # 좋은 경우만 있고 why도 없으면 거절
        B.check_main({**GOOD_MAIN, "today": {**GOOD_MAIN["today"], "next": [{"what": "합성 일정", "good": "좋아요"}]}}, MAIN_IN)


QDAY = "2026-12-10"
QUOTES_IN = [{"id": k, "date": QDAY, "change": 1.2} for k in ("korea", "vix", "usdkrw")]       # 값 날짜 = 기준일, 올랐음


def test_quote_why_keeps_known_ids_with_evidence_only():
    inp = {**MAIN_IN, "date": QDAY, "writtenOn": "2026-12-11", "quotes": QUOTES_IN}
    ok = {"line": "합성 이유", "text": "합성 설명이에요.", "date": QDAY, "move": "up",
          "evidence": [{"type": "뉴스", "label": "합성 기사", "url": "https://e.example/q", "date": QDAY}]}
    out = {**GOOD_MAIN, "quotes": {"korea": ok, "없는지표": ok, "vix": {**ok, "evidence": []}, "usdkrw": {**ok, "line": ""}}}
    m = B.check_main(out, inp)
    assert list(m["quoteWhy"]) == ["korea"] and m["quoteWhy"]["korea"]["evidence"][0]["url"] == "https://e.example/q"
    assert m["quoteWhy"]["korea"]["evidence"][0]["date"] == QDAY                       # 판단에 쓴 날짜가 근거에 남는다
    assert B.check_main(GOOD_MAIN, inp)["quoteWhy"] == {}      # 안 쓰면 빈 값(어제 이유가 남지 않게 덮어쓴다)
    merged = B.merge({"ai": {"quoteWhy": {"vix": ok}}}, {"main": B.check_main(GOOD_MAIN, inp)})
    assert merged["ai"]["quoteWhy"] == {}


def test_score_kept_only_when_minus1_0_plus1():
    news = [{**GOOD_MAIN["news"][0], "score": v} for v in (1, 2, True)]
    m = B.check_main({**GOOD_MAIN, "news": news}, MAIN_IN)
    assert m["news"][0]["score"] == 1 and "score" not in m["news"][1] and "score" not in m["news"][2]
    inp = {"items": [{"key": "KR:TEST01"}]}
    ok = {"line": "합성 이유", "text": "합성 설명", "tags": [], "confidence": "보통", "score": -1,
          "evidence": [{"type": "뉴스", "label": "합성 기사", "url": "https://e.example/w"}]}
    assert B.check_why({"items": {"KR:TEST01": ok}}, inp)["items"]["KR:TEST01"]["score"] == -1


def test_quote_skipped_reasons_not_saved():
    inp = {**MAIN_IN, "quotes": [{"id": "korea"}]}
    m = B.check_main({**GOOD_MAIN, "quotes": {"korea": {"line": "합성", "text": "가" * 401, "evidence": [{"type": "뉴스", "label": "합성"}]}}}, inp)
    assert m["quoteWhy"] == {} and "400자" in m["quoteSkipped"][0]
    assert "quoteSkipped" not in B.merge({}, {"main": m})["ai"]


# ------------------------------------------------------------------ 뉴스 점수 장부(계획 #151)
def test_score_rows_fresh_null_and_item_info():
    from quant.brief.core import SCORE_COLS, rules_version, score_counts, score_rows
    ai = {"generatedAt": "2026-12-01T16:10+09:00", "date": "2026-12-01",
          "news": [{"id": "n1", "where": "미국", "cat": "거시", "outlets": 4, "score": 1}, {"id": "n2", "where": "한국", "cat": "기업", "outlets": 2}],
          "why": {"KR:TEST01": {"score": -1, "confidence": "보통"}, "US:TEST02": {"score": 0, "confidence": "낮음"}, "KR:TEST03": {"confidence": "낮음"}}}
    parts = {"main": {}, "why-kr-stock-1": {"items": {"KR:TEST01": {}, "KR:TEST03": {}}}}
    inputs = {"why-kr-stock-1": {"items": [{"key": "KR:TEST01", "kind": "주식", "news": [{}, {}], "lists": ["1개월 강한 2위", "6개월 약한 1위"]},
                                           {"key": "KR:TEST03", "kind": "주식", "news": [], "lists": ["3개월 약한 4위"]}]}}
    rows = score_rows(ai, "2026-12-01", parts=parts, inputs=inputs, run_id="123", rules="abc", model="m")
    by = {r["key"]: r for r in rows}
    assert set(rows[0]) == set(SCORE_COLS) and len(rows) == 5
    assert by["n1"]["score"] == 1 and by["n1"]["fresh"] is True and by["n1"]["market"] == "미국" and by["n1"]["outlets"] == 4
    assert by["n2"]["score"] is None                                 # 점수 칸이 없으면 0이 아니라 빈칸
    a = by["KR:TEST01"]
    assert (a["fresh"], a["part"], a["item_kind"], a["n_news"], a["side"], a["market"]) == (True, "why-kr-stock-1", "주식", 2, "둘 다", "한국")
    assert by["US:TEST02"]["fresh"] is False and by["US:TEST02"]["score"] == 0 and by["US:TEST02"]["part"] is None    # 이번에 안 쓴 종목 = 넘어온 값
    assert by["KR:TEST03"]["score"] is None and by["KR:TEST03"]["side"] == "약한" and by["KR:TEST03"]["n_news"] == 0
    old = score_rows(ai, "2026-12-01")                               # 옛 기록 옮기기: 새로 썼는지 모른다
    assert all(r["fresh"] is None and r["rules_version"] is None for r in old)
    c = score_counts(rows)
    assert c["날짜 수"] == 1 and c["뉴스"] == {"+1": 1, "0": 0, "−1": 0, "빈칸": 1, "새로 쓴 것": 2, "넘어온 것": 0}
    assert c["종목"]["−1"] == 1 and c["종목"]["0"] == 1 and c["종목"]["빈칸"] == 1 and c["종목"]["넘어온 것"] == 1
    md = "## 앞\n글\n\n## 뉴스 점수(`score`) — 기록용\n규칙 1\n\n## 뒤\n다른 글\n"
    assert rules_version(md) == rules_version(md.replace("다른 글", "바뀐 글")) != rules_version(md.replace("규칙 1", "규칙 2"))   # 그 절이 바뀔 때만 달라진다
    assert len(rules_version(md)) == 12


class _ScoreConn:
    """가짜 DB: brief_scores에 들어간 줄과 daily_brief 조회만 흉내 낸다."""

    def __init__(self, days, have=(), fail=False):
        self.days, self.have, self.fail, self.rows, self.rolled = days, set(have), fail, [], False
        self._last = None

    def cursor(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, q, args=None):
        self._last = [(d,) for d in self.have] if "distinct brief_date" in q else list(self.days) if "from daily_brief" in q else []

    def executemany(self, q, rows):
        if self.fail:
            raise RuntimeError("표 없음")
        assert q.startswith("insert into brief_scores")              # 추가만 한다(update·delete 없음)
        self.rows += rows

    def fetchall(self):
        return self._last

    def commit(self):
        pass

    def rollback(self):
        self.rolled = True


def test_score_ledger_backfill_is_append_only_and_failure_is_harmless():
    import datetime as dt
    from quant.brief.run import _insert_scores, backfill_scores
    ai = {"generatedAt": "2026-11-29T16:00+09:00", "news": [{"id": "n1", "where": "미국", "score": 1}], "why": {"KR:TEST01": {"score": 0}}}
    d1, d2 = dt.date(2026, 11, 29), dt.date(2026, 11, 30)
    conn = _ScoreConn([(d1, ai), (d2, ai)], have=[d1])
    assert backfill_scores(conn, out=lambda s: None) == 2 and len(conn.rows) == 2          # 이미 옮긴 날은 건너뛴다
    bad = _ScoreConn([], fail=True)
    assert _insert_scores(bad, [{"kind": "뉴스", "key": "n", "brief_date": "2026-12-01"}]) == 0 and bad.rolled   # 장부 저장이 실패해도 예외를 내지 않는다


# ------------------------------------------------------------------ 형식이 틀린 AI 출력
_NEWS1 = GOOD_MAIN["news"][0]
_EV = [{"type": "뉴스", "label": "합성 기사", "url": "https://e.example/w"}]
_WHY = {"line": "합성 이유", "text": "합성 설명", "tags": ["뉴스"], "confidence": "보통", "score": 1, "evidence": _EV}


def _main(**kw):
    return {**GOOD_MAIN, **kw}


def _news(**kw):
    return _main(news=[{**_NEWS1, **kw}] * 3)


def _today(**kw):
    return _main(today={**GOOD_MAIN["today"], **kw})


@pytest.mark.parametrize("bad, where", [
    (_main(today="글자"), "today"), (_main(today=[]), "today"),
    (_main(market=[]), "market"), (_main(market=["글자"]), "market"),
    (_main(news=["글자"] * 3), "news[0]"), (_main(news={"0": _NEWS1}), "news"), (_main(news=""), "news"),
    (_news(summary="금리가"), "news[0].summary"), (_news(summary={"0": "a"}), "news[0].summary"),
    (_today(next=["글자"]), "today.next[0]"), (_today(next="글자"), "today.next"), (_today(next={"what": "합성"}), "today.next"),
    (_news(links=["글자"]), "news[0].links[0]"), (_news(links="글자"), "news[0].links"),
    ([GOOD_MAIN], "출력"), ([], "출력"), ("글자", "출력"), (None, "출력"),
])
def test_check_main_wrong_shape_is_brief_error(bad, where):
    with pytest.raises(B.BriefError) as e:
        B.check_main(bad, MAIN_IN)
    assert str(e.value).startswith(where + ":")                       # 어느 칸인지 적고, AI가 쓴 글은 옮기지 않는다
    assert "글자:" not in str(e.value) and "금리가" not in str(e.value)


@pytest.mark.parametrize("key, text", [("today", "today.what"), ("market", "market.us"), ("news", "news: 최소 3개")])
def test_check_main_missing_or_null_keys_behave_as_before(key, text):
    for out in ({k: v for k, v in GOOD_MAIN.items() if k != key}, _main(**{key: None})):
        with pytest.raises(B.BriefError, match=text):
            B.check_main(out, MAIN_IN)
    for out, msg in ((_today(next=None), "최소 1개"), (_news(links=None), "원문 링크가 없음"), (_news(summary=None), "비었음")):
        with pytest.raises(B.BriefError, match=msg):
            B.check_main(out, MAIN_IN)


def test_check_main_why_news_keeps_only_known_strings():
    for v, want in ((["n1", ["n1"], {"id": "n1"}, 3, None], ["n1"]), ("n1", []), ({"n1": 1}, []), (5, []), (None, [])):
        assert B.check_main(_today(why_news=v), MAIN_IN)["today"]["why_news"] == want


@pytest.mark.parametrize("evidence", [["글자"], {"type": "뉴스"}, "글자", 5, [_EV[0], None]])
def test_quote_why_wrong_evidence_drops_only_that_quote(evidence):
    inp = {**MAIN_IN, "date": QDAY, "writtenOn": "2026-12-11", "quotes": QUOTES_IN[:2]}
    ok = {"line": "합성 이유", "text": "합성 설명", "date": QDAY, "move": "up", "evidence": [{**_EV[0], "date": QDAY}]}
    m = B.check_main(_main(quotes={"korea": {**ok, "evidence": evidence}, "vix": ok}), inp)
    assert list(m["quoteWhy"]) == ["vix"] and len(m["news"]) == 3
    assert len(m["quoteSkipped"]) == 1 and m["quoteSkipped"][0].startswith("korea.evidence")


WHY_IN = {"items": [{"key": "KR:TEST01"}, {"key": "KR:TEST02"}]}


@pytest.mark.parametrize("evidence", [["글자"], [_EV[0], ["목록"]], {"type": "뉴스"}, {}, "글자", "", " ", 0, False])
def test_check_why_wrong_evidence_drops_only_that_item(evidence):
    out = {"items": {"KR:TEST01": {**_WHY, "evidence": evidence}, "KR:TEST02": {**_WHY, "text": "다른 합성 설명"}}}
    assert list(B.check_why(out, WHY_IN)["items"]) == ["KR:TEST02"]


@pytest.mark.parametrize("out", [[], "x", None, 5, {}, {"items": ["x"]}, {"items": []}, {"items": "x"}, {"items": None}])
def test_check_why_rejects_wrong_top_level_shape(out):
    with pytest.raises(B.BriefError):
        B.check_why(out, WHY_IN)


def test_check_why_empty_items_is_ok():
    assert B.check_why({"items": {}}, WHY_IN) == {"items": {}, "dropped": []}


def test_check_why_missing_evidence_and_wrong_tags_are_empty_lists():
    none = {k: v for k, v in _WHY.items() if k != "evidence"}
    w = B.check_why({"items": {"KR:TEST01": {**none, "tags": "공시"}, "KR:TEST02": {**none, "text": "다른 합성 설명", "evidence": None, "tags": None}}}, WHY_IN)
    assert [(x["evidence"], x["tags"]) for x in w["items"].values()] == [([], []), ([], [])] and len(w["items"]) == 2


def test_shape_check_ignores_elements_past_the_cap():
    m = B.check_main(_main(news=[{**_NEWS1, "links": _NEWS1["links"] * 6 + ["글자"]}] * 20 + ["글자"],
                           today={**GOOD_MAIN["today"], "next": GOOD_MAIN["today"]["next"] * 3 + ["글자"]}), MAIN_IN)
    assert len(m["news"]) == 20 and len(m["news"][0]["links"]) == 6 and len(m["today"]["next"]) == 3
    w = B.check_why({"items": {"KR:TEST01": {**_WHY, "evidence": _EV * 6 + ["글자"]}}}, WHY_IN)
    assert len(w["items"]["KR:TEST01"]["evidence"]) == 6


# ------------------------------------------------------------------ 저장 전체(save) · 같은 날 다시 저장한 장부
BRIEF_DAY = dt.date(2026, 12, 10)


class _LedgerConn:
    """가짜 DB: daily_brief 한 줄과 brief_scores(추가만)를 기억한다. 장부 줄에는 DB처럼 id·saved_at을 붙인다."""

    def __init__(self, payload=None, fail_read=False, fail_insert=False):
        self.payload, self.fail_read, self.fail_insert = payload or {}, fail_read, fail_insert
        self.ledger, self.log, self._last = [], [], []

    def cursor(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, q, args=None):
        q = " ".join(q.split())
        if q.startswith("update daily_brief"):
            self.log.append("update")
            self.payload = json.loads(args[0])
        elif q == "select kind, key from brief_scores where brief_date = %s":
            self.log.append("read")
            if self.fail_read:
                raise RuntimeError("비밀 오류 원문")
            self._last = [(r["kind"], r["key"]) for r in self.ledger if str(r["brief_date"]) == str(args[0])]
        elif "distinct brief_date" in q:
            self.log.append("backfill")
            self._last = [(d,) for d in {dt.date.fromisoformat(str(r["brief_date"])) for r in self.ledger}]
        elif "payload -> 'ai' from daily_brief" in q:
            self._last = []
        else:
            assert q == "select date, payload from daily_brief order by date desc limit 1"
            self._last = [(BRIEF_DAY, self.payload)]

    def executemany(self, q, rows):
        assert q.startswith("insert into brief_scores")               # 추가만 한다(update·delete 없음)
        self.log.append("insert")
        if self.fail_insert:
            raise RuntimeError("비밀 오류 원문")
        for r in rows:
            n = len(self.ledger) + 1
            self.ledger.append({**dict(zip(B.SCORE_COLS, r)), "id": n, "saved_at": f"2026-12-10T09:00:{n:02d}+00:00"})

    def fetchone(self):
        return self._last[0]

    def fetchall(self):
        return self._last

    def commit(self):
        self.log.append("commit")

    def rollback(self):
        self.log.append("rollback")

    def of(self, kind, key=None):
        return [r for r in self.ledger if r["kind"] == kind and key in (None, r["key"])]


LEDGER_MAIN = _main(news=[{**_NEWS1, "id": f"n{i}", "score": s} for i, s in ((1, 1), (2, 0), (3, -1))])


def _why_out(score, key="KR:TEST01"):
    return {"items": {key: {**_WHY, "score": score}}}


def _save(conn, d, at, problems=None, **outs):
    """실제 실행처럼 입력은 부분마다 다 있고, 이번에 AI가 쓴 부분(outs)만 출력 파일이 있다. at = 쓴 시각."""
    d.mkdir()
    inputs = {"main": {"news": [], "quotes": []},
              "why-us": {"items": [{"key": "US:FAKEA", "kind": "주식", "news": [], "lists": []}]},
              "why-kr-stock": {"items": [{"key": "KR:TEST01", "kind": "주식", "news": [], "lists": ["1개월 강한 1위"]}]}}
    for part, inp in inputs.items():
        (d / f"in-{part}.json").write_text(json.dumps({"date": str(BRIEF_DAY), **inp}))
        if (o := outs.get(part.replace("-", "_"))) is not None:
            (d / f"out-{part}.json").write_text(json.dumps(o))
    lines = []
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(R, "merge", lambda payload, parts, data_date=None, **kw: B.merge(payload, parts, generated_at=at, data_date=data_date, **kw))
        st = R.save(conn, d, out=lines.append, env={}, **({} if problems is None else {"problems": problems}))
    return st, "\n".join(lines)


T1, T2 = "2026-12-10T07:10+09:00", "2026-12-10T12:30+09:00"


def test_save_keeps_good_part_when_another_part_is_malformed(tmp_path):
    for i, bad in enumerate((["글자"], "글자", {"items": ["글자"]}, {})):
        conn = _LedgerConn()
        st, _ = _save(conn, tmp_path / str(i), T1, main=LEDGER_MAIN, why_us=bad)
        assert st["main"].startswith("ok") and st["why-us"].startswith("실패") and st["why-kr-stock"] == "출력 없음"
        assert [n["id"] for n in conn.payload["ai"]["news"]] == ["n1", "n2", "n3"] and conn.payload["ai"]["why"] == {}


def test_save_unexpected_error_hides_message_and_keeps_other_parts(tmp_path, monkeypatch):
    conn = _LedgerConn()
    bad_number = _main(news=[{**_NEWS1, "outlets": "비밀 글자"}] * 3)      # int()의 ValueError 본문에는 AI가 쓴 글이 들어간다
    st, text = _save(conn, tmp_path / "a", T1, main=bad_number, why_kr_stock=_why_out(1))
    assert st["main"] == "실패: 형식 오류(ValueError)" and "비밀" not in text and list(conn.payload["ai"]["why"]) == ["KR:TEST01"]

    def boom(res, inp):
        raise RuntimeError("비밀 오류 원문")
    monkeypatch.setattr(R, "check_why", boom)
    conn = _LedgerConn()
    st, text = _save(conn, tmp_path / "b", T1, main=LEDGER_MAIN, why_kr_stock=_why_out(1), why_us={"items": {}})
    assert st["why-kr-stock"] == st["why-us"] == "실패: 형식 오류(RuntimeError)" and "비밀" not in text
    assert st["main"].startswith("ok") and len(conn.payload["ai"]["news"]) == 3


def test_ledger_item_then_main_same_day_keeps_item_score(tmp_path):
    from quant.brief.score_eval import select_records
    conn = _LedgerConn()
    _save(conn, tmp_path / "a", T1, why_kr_stock=_why_out(1))
    _save(conn, tmp_path / "b", T2, main=LEDGER_MAIN)
    kept, counts = select_records(conn.ledger)
    assert [(r["key"], r["score"]) for r in kept if r["kind"] == "종목"] == [("KR:TEST01", 1)]
    assert counts.get("새로 쓰지 않음", 0) == 0
    assert [r["key"] for r in kept if r["kind"] == "뉴스"] == ["n1", "n2", "n3"]
    assert conn.of("종목", "KR:TEST01")[0]["generated_at"] == T1


def test_ledger_main_then_item_same_day_keeps_news_once(tmp_path):
    from quant.brief.score_eval import select_records
    conn = _LedgerConn()
    _save(conn, tmp_path / "a", T1, main=LEDGER_MAIN)
    _save(conn, tmp_path / "b", T2, why_kr_stock=_why_out(-1))
    assert [(r["key"], r["generated_at"], r["fresh"]) for r in conn.of("뉴스")] == [(k, T1, True) for k in ("n1", "n2", "n3")]
    kept, _ = select_records(conn.ledger)
    assert [(r["key"], r["score"]) for r in kept if r["kind"] == "종목"] == [("KR:TEST01", -1)] and len(kept) == 4


def test_ledger_same_item_written_twice_keeps_both_and_last_wins(tmp_path):
    from quant.brief.score_eval import select_records
    conn = _LedgerConn()
    _save(conn, tmp_path / "a", T1, why_kr_stock=_why_out(1))
    _save(conn, tmp_path / "b", T2, why_kr_stock=_why_out(-1))
    assert [(r["score"], r["fresh"], r["generated_at"]) for r in conn.of("종목")] == [(1, True, T1), (-1, True, T2)]
    kept, counts = select_records(conn.ledger)
    assert [r["score"] for r in kept] == [-1] and counts["같은 날 이전 저장"] == 1


def test_ledger_carried_row_missing_from_ledger_is_added_once(tmp_path):
    conn = _LedgerConn({"ai": {"why": {"US:FAKEA": {"score": 1, "confidence": "보통"}}}})
    problems = []
    _save(conn, tmp_path / "a", T1, problems, main=LEDGER_MAIN)
    _save(conn, tmp_path / "b", T2, problems, main=LEDGER_MAIN)
    assert [(r["fresh"], r["score"], r["generated_at"]) for r in conn.of("종목", "US:FAKEA")] == [(False, 1, T1)] and problems == []


def test_ledger_all_carried_rows_already_there_is_not_a_problem(tmp_path):
    conn = _LedgerConn()
    _save(conn, tmp_path / "a", T1, main=LEDGER_MAIN)
    n, problems = len(conn.ledger), []
    st, text = _save(conn, tmp_path / "b", T2, problems, why_us={"items": {}})    # 새로 쓴 종목 0개, 뉴스는 모두 이미 있음
    assert st["why-us"].startswith("ok") and len(conn.ledger) == n and problems == []
    assert "뉴스 점수 장부: 0줄 추가" in text and "저장 실패" not in text
    assert conn.log.count("backfill") == 2                              # 0줄이어도 옛 기록 옮기기는 전처럼 확인한다


def test_ledger_filter_matches_date_kind_and_key(tmp_path):
    conn = _LedgerConn({"ai": {"why": {"US:FAKEA": {"score": 1}}}})
    base = dict.fromkeys(B.SCORE_COLS)
    conn.ledger = [{**base, "id": 1, "brief_date": "2026-12-09", "kind": "종목", "key": "US:FAKEA"},      # 전날 줄
                   {**base, "id": 2, "brief_date": str(BRIEF_DAY), "kind": "뉴스", "key": "US:FAKEA"}]    # 종류가 다른 줄
    _save(conn, tmp_path / "a", T1, main=LEDGER_MAIN)
    assert [r["brief_date"] for r in conn.of("종목", "US:FAKEA")] == ["2026-12-09", str(BRIEF_DAY)]


def test_ledger_read_failure_inserts_nothing_and_reports_problem(tmp_path):
    conn, problems = _LedgerConn(fail_read=True), []
    st, text = _save(conn, tmp_path / "a", T1, problems, main=LEDGER_MAIN, why_kr_stock=_why_out(1))
    assert conn.log[:4] == ["update", "commit", "read", "rollback"] and not {"insert", "backfill"} & set(conn.log) and conn.ledger == []
    assert problems == ["ledger"] and st["main"].startswith("ok") and len(conn.payload["ai"]["news"]) == 3
    assert "뉴스 점수 장부: 저장 실패(RuntimeError)" in text and "비밀" not in text
    assert _save(_LedgerConn(fail_read=True), tmp_path / "b", T1, main=LEDGER_MAIN)[0]["main"].startswith("ok")   # problems를 안 넘겨도 된다


def test_ledger_insert_failure_reports_problem(tmp_path, capsys):
    conn, problems = _LedgerConn(fail_insert=True), []
    _save(conn, tmp_path / "a", T1, problems, main=LEDGER_MAIN)
    assert problems == ["ledger"] and "rollback" in conn.log and conn.ledger == [] and len(conn.payload["ai"]["news"]) == 3
    assert "비밀" not in capsys.readouterr().out


def test_payload_price_days_follow_the_return_reference_days():
    import numpy as np
    import pandas as pd

    from quant import snapshot as SN
    idx = pd.bdate_range("2023-01-02", periods=300)
    us = pd.DataFrame({c: 100 * 1.0004 ** np.arange(300) for c in ("SPY", "QQQ", "XLK", "AAPL")}, index=idx)
    p = SN.build_payload(us, {}, [], as_of="2024-02-23")
    assert p["priceDays"] == {"US": str(idx[-1].date()), "KR": None}              # 한국 시세가 없으면 null
    assert SN.build_payload(pd.DataFrame(), {}, [], as_of=None)["priceDays"] == {"US": None, "KR": None}
