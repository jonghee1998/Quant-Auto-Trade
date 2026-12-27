import json
from datetime import date, timedelta

import pytest

from quant.ingest.http import HttpError, Response, get_json
from quant.ingest import sources as S
from quant.ingest.quality import check_prices


class FakeFetch:
    """URL별 가짜 응답을 차례로 돌려주고 호출을 기록한다."""
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, url, params=None, headers=None):
        self.calls.append((url, dict(params or {}), dict(headers or {})))
        status, body = self.responses.pop(0)
        return Response(status, body if isinstance(body, str) else json.dumps(body))


def test_get_json_retries_429_then_succeeds_and_hides_key():
    f = FakeFetch((429, ""), (200, {"ok": 1}))
    assert get_json(f, "https://x", {"api_key": "FAKEKEY"}, source="t", sleep=lambda s: None) == {"ok": 1}
    with pytest.raises(HttpError) as e:
        get_json(FakeFetch((403, "")), "https://x", {"api_key": "FAKEKEY"}, source="t", sleep=lambda s: None)
    assert "FAKEKEY" not in str(e.value)


def test_tiingo_rows_and_adj_factor_token_in_header():
    f = FakeFetch((200, [{"date": "2024-01-02T00:00:00.000Z", "open": 10, "high": 11, "low": 9, "close": 10,
                          "adjClose": 5, "volume": 100}, {"date": "2024-01-03T00:00:00.000Z", "close": 0}]))
    rows = S.tiingo_daily(f, "test01", date(2024, 1, 1), date(2024, 1, 3), "FAKE")
    assert rows == [{"market": "US", "code": "TEST01", "date": "2024-01-02", "open": 10.0, "high": 11.0,
                     "low": 9.0, "close": 10.0, "adj_factor": 0.5, "volume": 100.0, "source": "tiingo"}]
    assert f.calls[0][2]["Authorization"] == "Token FAKE"
    assert "token" not in f.calls[0][1]


def test_fred_skips_missing_and_keeps_release_date():
    f = FakeFetch((200, {"observations": [
        {"date": "2024-01-01", "realtime_start": "2024-01-05", "value": "13.2"},
        {"date": "2024-01-02", "realtime_start": "2024-01-05", "value": "."}]}))
    assert S.fred_series(f, "CPIAUCSL", date(2024, 1, 1), "FAKE") == [
        {"series": "CPIAUCSL", "ref_date": "2024-01-01", "release_date": "2024-01-05", "value": 13.2, "source": "fred"}]
    assert f.calls[0][1]["output_type"] == 4 and f.calls[0][1]["realtime_start"] == "1776-07-04"
    g = FakeFetch((200, {"observations": [{"date": "2024-01-01", "realtime_start": "2026-11-26", "value": "13.2"}]}))
    assert S.fred_series(g, "VIXCLS", date(2024, 1, 1), "FAKE")[0]["release_date"] == "2024-01-02"  # 일간: 다음 날
    assert "output_type" not in g.calls[0][1]  # 빈티지 수천 개 → FRED 400 방지


def test_fred_before_vintage_history_is_unknown_until_recorded():
    # 발표 기록 시작 전 값(realtime_start가 수년 뒤)은 그날 전엔 몰랐던 값 — 기준일+35일로 바꿔 넣으면
    # 나중에 다시 계산된 값이 당시 값처럼 들어간다(Fable 판정 #57의 누수)
    f = FakeFetch((200, {"observations": [{"date": "2010-03-01", "realtime_start": "2019-06-01", "value": "1"},
                                          {"date": "2010-04-01", "realtime_start": "2010-05-07", "value": "2"}]}))
    rows = S.fred_series(f, "NFCI", date(2010, 1, 1), "FAKE")
    assert [r["release_date"] for r in rows] == ["2019-06-01", "2010-05-07"]
    bad = FakeFetch((200, {"observations": [{"date": "2010-03-01", "realtime_start": "2010-02-01", "value": "1"}]}))
    assert S.fred_series(bad, "CPIAUCSL", date(2010, 1, 1), "FAKE")[0]["release_date"] == "2010-04-05"  # 기록 이상 → 보수적


def test_fred_weekly_published_daily_series_lag_seven_days():
    f = FakeFetch((200, {"observations": [{"date": "2024-01-02", "realtime_start": "2026-11-26", "value": "120"}]}))
    assert S.fred_series(f, "DTWEXBGS", date(2024, 1, 1), "FAKE")[0]["release_date"] == "2024-01-09"


def _kr_page(items, total):
    return {"response": {"body": {"totalCount": total, "items": {"item": items}}}}


def test_kr_daily_pages_and_parses_strings():
    it = lambda code: {"basDt": "20240102", "srtnCd": code, "itmsNm": "가짜종목A", "clpr": "1,000",
                       "mkp": "990", "hipr": "1010", "lopr": "980", "trqu": "5"}
    f = FakeFetch((200, _kr_page([it("000001"), it("000002")], 3)), (200, _kr_page(it("000003"), 3)))
    rows = S.kr_daily(f, "stock", date(2024, 1, 2), "FAKE", page_size=2)
    assert [r["code"] for r in rows] == ["000001", "000002", "000003"]
    assert rows[0]["close"] == 1000.0 and rows[0]["date"] == "2024-01-02" and rows[0]["market"] == "KR"
    assert [c[1]["pageNo"] for c in f.calls] == [1, 2]


def test_naver_news_cleans_title_and_parses_date():
    f = FakeFetch((200, {"items": [{"title": "<b>합성</b> 뉴스 &amp; 시장", "originallink": "https://example.com/a",
                                    "link": "https://n.example/a", "pubDate": "Tue, 02 Jan 2024 09:00:00 +0900"}]}))
    [r] = S.naver_news(f, "코스피", "ID", "SECRET")
    assert r["title"] == "합성 뉴스 & 시장" and r["url"] == "https://example.com/a"
    assert r["published_at"] == "2024-01-02T09:00:00+09:00" and len(r["url_hash"]) == 32
    url, _, headers = f.calls[0]
    assert url == "https://naverapihub.apigw.ntruss.com/search/v1/news"  # 예전 openapi.naver.com은 HUB 키를 401로 거부
    assert headers == {"X-NCP-APIGW-API-KEY-ID": "ID", "X-NCP-APIGW-API-KEY": "SECRET"}


def test_finnhub_news_tags_ticker():
    f = FakeFetch((200, [{"url": "https://example.com/b", "headline": " 합성 헤드라인 ", "source": "합성통신",
                          "datetime": 1704153600}, {"url": "", "headline": "x", "datetime": 0}]))
    [r] = S.finnhub_news(f, "test01", date(2024, 1, 1), date(2024, 1, 2), "FAKE")
    assert r["tickers"] == ["TEST01"] and r["title"] == "합성 헤드라인"
    assert r["published_at"].startswith("2024-01-02T00:00:00")


def test_quality_flags_duplicates_inverted_and_jumps():
    base = {"market": "US", "code": "TEST01", "adj_factor": 1.0}
    rows = [dict(base, date="2024-01-02", close=10, high=11, low=9),
            dict(base, date="2024-01-02", close=10),
            dict(base, date="2024-01-03", close=20, high=8, low=9)]
    issues = check_prices(rows)
    assert any("중복" in i for i in issues) and any("고가<저가" in i for i in issues)
    assert any("급변" in i for i in issues)
    assert check_prices([dict(base, date="2024-01-02", close=10), dict(base, date="2024-01-03", close=10.5)]) == []


def _us(*dates, market="US"):
    return [{"market": market, "code": "TEST01", "date": d, "close": 10.0} for d in dates]


def test_calendar_gaps_respect_holidays():
    assert check_prices(_us("2024-07-03", "2024-07-05")) == []
    assert check_prices(_us("2024-01-12", "2024-01-16")) == []
    assert check_prices(_us("2024-01-02", "2024-01-05")) == ["결측 TEST01 2일(첫 2024-01-03)"]


def test_calendar_flags_closed_day_rows():
    assert "휴장일 행 TEST01 2024-07-04" in check_prices(_us("2024-07-03", "2024-07-04"))
    assert "휴장일 행 TEST01 2024-01-06" in check_prices(_us("2024-01-05", "2024-01-06"))


def test_calendar_out_of_range_and_unparseable_dates_do_not_raise():
    check_prices(_us("1999-12-30", "1999-12-31", "2000-01-04"))
    o = check_prices(_us("2024-01-02", "2024-01-32", "2024-02-05", "2024-02-08"))
    assert "결측 TEST01 2일(첫 2024-02-06)" in o
    assert not any("2024-01-03" in x for x in o)
    assert check_prices(_us("2024-13-01")) == []


def test_calendar_ignores_nonstandard_iso_strings():
    o = check_prices(_us("2024-01-02", "2024-W01-3", "2024-01-05", "2024-W01-6"))
    assert o == ["결측 TEST01 2일(첫 2024-01-03)"]


def test_calendar_kr_holiday_row_and_gap_and_us_duplicates():
    assert check_prices(_us("2024-01-02", "2024-01-05", "2024-01-06", market="KR")) == [
        "휴장일 행 KR 2024-01-06 1종목", "결측 TEST01 2일(첫 2024-01-03)"]
    o = check_prices(_us("2024-01-02", "2024-01-02", "2024-01-03"))
    assert o == ["중복 US:TEST01 2024-01-02"]


def test_run_skips_missing_keys_and_continues_after_failure():
    from quant.ingest.run import run
    calls = []

    def fetch(url, params=None, headers=None):
        calls.append(url)
        if "VIXCLS" in str(params):
            return Response(500, "")
        return Response(200, json.dumps({"observations": [{"date": "2024-01-01", "realtime_start": "2024-01-02", "value": "1"}]}))

    out = []
    s = run({"FRED_API_KEY": "FAKE"}, fetch, None, today=date(2024, 1, 5), out=out.append, sources={"fred"})
    from quant.ingest.universe import FRED_SERIES
    assert s["failed"] == 1 and s["ok"] == len(FRED_SERIES) - 1
    assert any("tiingo" in o and "건너뜀" in o for o in out)
    assert not any("FAKE" in o for o in out)
    assert all("stlouisfed" in u for u in calls)


def test_network_error_and_output_never_leak_keys():
    from urllib.parse import quote
    from quant.ingest.http import NETWORK_ERROR, redact, requests_fetch
    from quant.ingest.run import run
    key = "FAKE+KEY/abc=123456"
    assert redact(f"a {key} b {quote(key, safe='')}", [key]) == "a *** b ***"

    def boom(url, params=None, headers=None):  # 예외 메시지에 키가 든 URL
        raise RuntimeError(f"https://example.com/x?api_key={quote(key, safe='')}")
    out = []
    s = run({"FRED_API_KEY": key}, boom, None, today=date(2024, 1, 5), out=out.append)
    assert s["failed"] > 0
    joined = "\n".join(out)
    assert key not in joined and quote(key, safe="") not in joined and "***" in joined

    f = FakeFetch((NETWORK_ERROR, "ConnectTimeout"), (NETWORK_ERROR, "ConnectTimeout"), (NETWORK_ERROR, "ConnectTimeout"))
    with pytest.raises(HttpError) as e:
        get_json(f, "https://x", {"serviceKey": key}, source="t", sleep=lambda s: None)
    assert "연결 실패" in str(e.value) and key not in str(e.value)
    assert len(f.calls) == 3  # 연결 실패도 재시도


def test_http_error_includes_redactable_snippet():
    f = FakeFetch((403, "<OpenAPI_ServiceResponse><returnAuthMsg>SERVICE_KEY_IS_NOT_REGISTERED_ERROR</returnAuthMsg>"))
    with pytest.raises(HttpError) as e:
        get_json(f, "https://x", None, source="data.go.kr", sleep=lambda s: None)
    assert "SERVICE_KEY_IS_NOT_REGISTERED" in str(e.value)


def test_run_sources_filter():
    from quant.ingest.run import run
    calls = []

    def fetch(url, params=None, headers=None):
        calls.append(url)
        return Response(200, json.dumps({"observations": []}))
    out = []
    run({"FRED_API_KEY": "FAKEKEY1", "FINNHUB_TOKEN": "FAKEKEY2"}, fetch, None, today=date(2024, 1, 5), out=out.append, sources={"fred"})
    assert calls and all("stlouisfed" in u for u in calls)


def test_kr_service_key_undoes_portal_encoding():
    # 가짜 키: 인코딩 형태와 디코딩 형태가 같은 값으로 보내져야 한다
    assert S.kr_service_key("FAKE%2Babc%3D%3D") == "FAKE+abc=="
    assert S.kr_service_key(" FAKE+abc== ") == "FAKE+abc=="


def test_kr_endpoints_use_v2():
    # 예전 /service/ 주소는 V2로 승인된 키를 거부한다
    assert S.KR_ENDPOINTS["stock"].endswith("/1160100/GetStockSecuritiesInfoService_V2/getStockPriceInfo_V2")
    assert S.KR_ENDPOINTS["etf"].endswith("/1160100/GetSecuritiesProductInfoService_V2/getETFPriceInfo_V2")
    assert all("/service/" not in u for u in S.KR_ENDPOINTS.values())


def test_run_stops_starting_jobs_after_time_budget():
    # 느린 소스 때문에 Actions 제한 시간에 걸려 통째로 취소되지 않게: 예산을 넘기면 남은 작업은 건너뛰고 요약을 남긴다
    from quant.ingest.run import run
    now = [0.0]

    def fetch(url, params=None, headers=None):
        now[0] += 100  # 요청 하나에 100초 걸리는 느린 소스
        return Response(200, json.dumps({"observations": []}))
    out = []
    s = run({"FRED_API_KEY": "FAKE"}, fetch, None, today=date(2024, 1, 5), out=out.append,
            budget_s=250, clock=lambda: now[0], sources={"fred"})
    from quant.ingest.universe import FRED_SERIES
    assert s["ok"] == 3 and s["skipped"] == len(FRED_SERIES) - 3
    assert any("시간 부족" in o for o in out) and "건너뜀" in out[-1]


def test_plan_collects_us_stock_prices():
    from quant.ingest.run import plan
    from quant.ingest.universe import US_STOCKS
    codes = {d for s, d, _, k in plan({"TIINGO_TOKEN": "FAKE"}, date(2024, 1, 5), 5) if s == "tiingo"}
    assert set(US_STOCKS) <= codes


def test_plan_skips_kr_dates_already_stored():
    # 시간 예산으로 끊겨도 다음 실행이 이어서 받도록: 이미 받은 날짜는 뺀다. 단 최근 5일은 늘 다시(정정·상장주식수)
    from quant.ingest.run import plan
    env = {"DATA_GO_KR_KEY": "FAKE"}
    def daily(have):
        return [d for s, d, _, _ in plan(env, date(2024, 1, 10), 7, have) if s == "data.go.kr" and not d.startswith("index:")]
    assert daily(set())[-2:] == ["stock:2024-01-03", "etf:2024-01-03"] and len(daily(set())) == 10
    have = {("stock", "2024-01-03"), ("etf", "2024-01-04"), ("stock", "2024-01-08")}  # 1/8은 최근 5일 → 그래도 받음
    got = daily(have)
    assert "stock:2024-01-03" not in got and "etf:2024-01-04" not in got and "stock:2024-01-08" in got

def test_kr_jobs_fetch_in_parallel_and_report_in_order():
    # 하루치가 몇 분 걸리는 data.go.kr: 여러 날짜를 동시에 받되 결과 줄은 계획 순서대로
    import threading
    from quant.ingest.run import run
    live, peak, lock = [0], [0], threading.Lock()
    gate = threading.Barrier(4, timeout=5)

    def fetch(url, params=None, headers=None):
        with lock:
            live[0] += 1
            peak[0] = max(peak[0], live[0])
        try:
            gate.wait()  # 4개가 동시에 들어와야 통과
        except threading.BrokenBarrierError:
            pass
        with lock:
            live[0] -= 1
        if "GetMarketIndexInfoService" in url:
            return Response(200, json.dumps({"response": {"body": {"totalCount": 0, "items": ""}}}))
        d = params["basDt"]
        body = {"response": {"body": {"totalCount": 1, "items": {"item": [
            {"basDt": d, "srtnCd": "TEST01", "itmsNm": "가짜종목A", "clpr": "100"}]}}}}
        return Response(200, json.dumps(body))
    out = []
    s = run({"DATA_GO_KR_KEY": "FAKE"}, fetch, None, today=date(2024, 1, 5), days=2, out=out.append, sources={"data.go.kr"})  # 병렬은 data.go.kr만 본다
    assert s["ok"] == 8 and peak[0] == 4
    lines = [o.split(":")[0] + ":" + o.split(":")[1] for o in out if o.startswith("data.go.kr") and "index:" not in o]
    assert [x.split()[1] for x in lines] == ["stock:2024-01-04", "etf:2024-01-04", "stock:2024-01-03", "etf:2024-01-03"]


def test_upsert_prices_uses_few_round_trips():
    # 종목마다 왕복하면 한국 전 종목 저장에 2분+ 걸렸다: 종목 수와 상관없이 왕복 횟수가 고정이어야 한다
    from quant.ingest import store
    calls = []

    class Cur:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def executemany(self, sql, params): calls.append(("many", len(list(params))))
        def execute(self, sql, params=None): calls.append(("one", sql.split()[0]))
        def fetchall(self): return [("KR", f"TEST{i:04d}", i) for i in range(3000)]

    class Conn:
        def cursor(self): return Cur()
    rows = [{"market": "KR", "code": f"TEST{i:04d}", "name": "가짜종목", "kind": "stock", "date": "2024-01-02",
             "close": 1.0, "source": "test"} for i in range(3000)]
    assert store.upsert_prices(Conn(), rows + rows[:5]) == 3005
    assert [c[0] for c in calls] == ["many", "one", "many"] and calls[0][1] == 3000


GOOGLE_RSS = """<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>x</title>
<item><title>합성 증시 마감 - 합성일보</title><link>https://news.example/a</link>
<pubDate>Tue, 02 Jan 2024 06:30:00 GMT</pubDate><source url="https://s.example">합성일보</source></item>
<item><title>링크 없는 기사</title><pubDate>Tue, 02 Jan 2024 06:30:00 GMT</pubDate></item>
</channel></rss>"""


def test_google_news_parses_rss_without_key():
    f = FakeFetch((200, GOOGLE_RSS))
    [r] = S.google_news(f, "코스피")
    assert r["title"] == "합성 증시 마감" and r["publisher"] == "합성일보" and r["source"] == "google_news"
    assert r["published_at"].startswith("2024-01-02T06:30:00")
    url, params, _ = f.calls[0]
    assert url == "https://news.google.com/rss/search" and params["q"] == "코스피 when:1d" and params["ceid"] == "KR:ko"


def test_plan_has_kr_news_without_naver_key():
    from quant.ingest.run import plan
    jobs = [d for s, d, *_ in plan({}, date(2024, 1, 5), 1)]
    assert "코스피" in jobs and "en:stock market" in jobs


def test_finnhub_market_news_is_marked_market():
    f = FakeFetch((200, [{"url": "https://example.com/m", "headline": " 합성 시장 뉴스 ", "source": "합성통신", "datetime": 1704153600}]))
    [r] = S.finnhub_market_news(f, "FAKE")
    assert r["source"] == "finnhub_market" and r["tickers"] == [] and r["title"] == "합성 시장 뉴스"
    assert f.calls[0][0].endswith("/api/v1/news") and f.calls[0][1] == {"category": "general"}


def test_kr_index_matches_exact_names_and_reports_unknown():
    body = {"response": {"body": {"totalCount": 3, "items": {"item": [
        {"basDt": "20240102", "idxNm": "코스피", "clpr": "2600.5"},
        {"basDt": "20240102", "idxNm": "코스피 200", "clpr": "350.1"},
        {"basDt": "20240102", "idxNm": "코스피 대형주", "clpr": "1.0"}]}}}}
    f = FakeFetch((200, body), (200, body))
    [k] = S.kr_index(f, "KOSPI", date(2024, 1, 2), date(2024, 1, 2), "FAKE")
    assert (k["code"], k["close"], k["kind"], k["date"]) == ("KOSPI", 2600.5, "index", "2024-01-02")
    assert f.calls[0][0].endswith("/GetMarketIndexInfoService_V2/getStockMarketIndex_V2")
    assert f.calls[0][1]["endBasDt"] == "20240103"  # 끝 날짜 미포함이라 하루 더
    [k2] = S.kr_index(f, "KOSPI200", date(2024, 1, 2), date(2024, 1, 2), "FAKE")
    assert k2["close"] == 350.1
    import pytest
    g = FakeFetch((200, {"response": {"body": {"totalCount": 1, "items": {"item": [{"basDt": "20240102", "idxNm": "합성지수", "clpr": "1"}]}}}}))
    with pytest.raises(ValueError, match="합성지수"):
        S.kr_index(g, "VKOSPI", date(2024, 1, 2), date(2024, 1, 2), "FAKE")


def test_kr_daily_jobs_capped_even_with_huge_days():
    from quant.ingest.run import KR_DAILY_MAX_DAYS, plan
    jobs = [d for s, d, _, _ in plan({"DATA_GO_KR_KEY": "FAKE"}, date(2024, 1, 5), 7700) if s == "data.go.kr"]
    daily = [d for d in jobs if not d.startswith(("index:", "etf_hist:"))]
    weekdays = sum(1 for k in range(1, KR_DAILY_MAX_DAYS + 1) if (date(2024, 1, 5) - timedelta(days=k)).weekday() < 5)
    assert len(daily) == 2 * weekdays and any(d.startswith("index:") for d in jobs)
    assert [d for d in jobs if d.startswith("etf_hist:")] == [f"etf_hist:{y}" for y in range(2019, 2025)]


def test_google_news_english_is_us_source():
    f = FakeFetch((200, GOOGLE_RSS))
    [r] = S.google_news(f, "stock market", "en")
    assert r["source"] == "google_news_en" and f.calls[0][1]["ceid"] == "US:en"



def test_sec_uses_all_revenue_tags_with_priority():
    from quant.ingest import sec
    def item(end, start, val, filed):
        return {"start": start, "end": end, "val": val, "filed": filed, "form": "10-Q", "fy": 2024, "fp": "Q2"}
    facts = {"facts": {"us-gaap": {
        "Revenues": {"units": {"USD": [item("2022-06-30", "2022-04-01", 50, "2022-08-01")]}},
        "RevenueFromContractWithCustomerExcludingAssessedTax": {"units": {"USD": [
            item("2024-06-30", "2024-04-01", 100, "2024-08-01"), item("2022-06-30", "2022-04-01", 49, "2022-08-01")]}}}}}
    rows = sec.company_facts(FakeFetch((200, facts)), 1, "TEST", "합성 test@example.com")
    rev = sorted((r["period_end"], r["value"]) for r in rows if r["concept"] == "revenue")
    assert rev == [("2022-06-30", 50.0), ("2024-06-30", 100.0)]  # 새 태그 기간도 받고, 겹치면 앞 태그



def test_kr_daily_shares_only_when_asked():
    body = {"response": {"body": {"totalCount": 1, "items": {"item": [
        {"basDt": "20240102", "srtnCd": "TEST01", "itmsNm": "가짜종목A", "clpr": "100", "lstgStCnt": "1,000"}]}}}}
    assert "shares" not in S.kr_daily(FakeFetch((200, body)), "stock", date(2024, 1, 2), "FAKE")[0]
    assert S.kr_daily(FakeFetch((200, body)), "stock", date(2024, 1, 2), "FAKE", with_shares=True)[0]["shares"] == 1000.0


def test_market_monthly_rate_uses_month_plus_lag_not_alfred():
    """한국 3개월 금리(시장 금리 월평균)는 ALFRED 빈티지 대신 기준일 + 45일에 알 수 있던 값으로(계획 #73)."""
    from quant.ingest import sources as S
    seen = {}

    def fetch(url, params=None, headers=None, *a, **kw):
        seen.update(params or {})
        from quant.ingest.http import Response
        import json
        return Response(200, json.dumps({"observations": [{"date": "2005-01-01", "value": "3.5", "realtime_start": "2015-06-01"}]}))
    rows = S.fred_series(fetch, "IR3TIB01KRM156N", __import__("datetime").date(2005, 1, 1), "TESTKEY")
    assert "output_type" not in seen and rows[0]["release_date"] == "2005-02-15"


def test_kr_etf_history_keeps_only_plain_sp500_names():
    from datetime import date
    import json
    from quant.ingest import sources as S
    from quant.ingest.http import Response
    items = [{"basDt": "20210104", "srtnCd": "TEST01", "itmsNm": "TIGER 미국S&P500", "clpr": "10000"},
             {"basDt": "20210104", "srtnCd": "TEST02", "itmsNm": "KODEX 미국S&P500TR", "clpr": "11000"},
             {"basDt": "20210104", "srtnCd": "TEST03", "itmsNm": "KODEX 미국S&P500(H)", "clpr": "9000"},
             {"basDt": "20210104", "srtnCd": "TEST04", "itmsNm": "TIGER 미국S&P500레버리지(합성 H)", "clpr": "9000"},
             {"basDt": "20210104", "srtnCd": "TEST05", "itmsNm": "KODEX 미국S&P500버퍼3월액티브", "clpr": "9000"}]

    def fetch(url, params=None, headers=None, *a, **kw):
        assert params["beginBasDt"] == "20210101" and params["likeItmsNm"] == "S&P500"
        return Response(200, json.dumps({"response": {"body": {"totalCount": 5, "items": {"item": items}}}}))
    rows = S.kr_etf_history(fetch, date(2021, 1, 1), date(2021, 12, 31), "TESTKEY")
    assert sorted(r["code"] for r in rows) == ["TEST01", "TEST02", "TEST03"]


def test_plan_fetches_history_funds_only_on_long_backfill_and_first():
    from quant.ingest import universe as U
    from quant.ingest.run import plan
    daily = [d for s, d, _, _ in plan({"TIINGO_TOKEN": "FAKE"}, date(2024, 1, 5), 5) if s == "tiingo"]
    assert not set(U.US_HISTORY) & set(daily) and len(daily) <= 50          # 매일 수집은 시간당 한도(50건) 안
    long = [d for s, d, _, _ in plan({"TIINGO_TOKEN": "FAKE"}, date(2024, 1, 5), 400) if s == "tiingo"]
    assert long[:len(U.US_HISTORY)] == U.US_HISTORY


def _kr(code, *dates):
    return [{"market": "KR", "code": code, "date": d, "close": 10.0} for d in dates]


def test_kr_holiday_rows_grouped_by_date():
    rows = [r for c in ("TEST01", "TEST02", "가짜종목A") for r in _kr(c, "2024-09-17")]
    assert check_prices(rows) == ["휴장일 행 KR 2024-09-17 3종목"]


def test_kr_holiday_and_gap_order():
    rows = _kr("TEST01", "2024-01-02", "2024-01-05", "2024-01-06") + _kr("TEST02", "2024-01-06")
    assert check_prices(rows) == ["휴장일 행 KR 2024-01-06 2종목", "결측 TEST01 2일(첫 2024-01-03)"]


def test_kr_calendar_out_of_range_and_bad_dates_no_error():
    assert check_prices(_kr("TEST01", "2023-12-29", "2028-01-04", "2024-13-45", "2024-1-2")) == []


def test_kr_index_range_skips_chuseok():
    assert check_prices(_kr("TEST01", "2024-09-13", "2024-09-19")) == []


def test_plan_skips_weekends_but_requests_weekday_holiday():
    from quant.ingest.run import plan
    env = {"DATA_GO_KR_KEY": "FAKE"}
    d = [x for s, x, _, _ in plan(env, date(2024, 1, 10), 7) if s == "data.go.kr" and x.startswith(("stock:", "etf:"))]
    assert not any("2024-01-06" in x or "2024-01-07" in x for x in d)
    h = [x for s, x, _, _ in plan(env, date(2024, 9, 20), 3) if s == "data.go.kr" and x.startswith(("stock:", "etf:"))]
    assert "stock:2024-09-17" in h and "etf:2024-09-17" in h


def _cu_page(rows):
    head = "<tr><th>date</th><th>LME Copper Cash-Settlement</th><th>LME Copper 3-month</th><th>LME Copper stock</th></tr>"
    body = "".join(f"<tr><td>{d}</td><td>{c}</td><td>{m}</td><td>{k}</td></tr>" for d, c, m, k in rows)
    return f"<html><table>{head}{body}{head}</table></html>"


def test_westmetall_cu_parses_table_with_synthetic_values():
    page = _cu_page([("04. December 2026", "1,000.50", "1,010.00", "100"), ("03.&nbsp;December 2026", "2,000.00", "2,010.00", "200"),
                     ("02. December 2026", "-", "3,010.00", "300"), ("bad date", "5.00", "5.00", "5")])
    f = FakeFetch((200, page))
    rows = S.westmetall_cu(f, 2026)
    assert rows == [
        {"series": "LME_CU", "ref_date": "2026-12-03", "release_date": "2026-12-04", "value": 2000.0, "source": "westmetall"},
        {"series": "LME_CU", "ref_date": "2026-12-04", "release_date": "2026-12-05", "value": 1000.5, "source": "westmetall"}]
    assert f.calls[0][1] == {"action": "table", "field": "LME_Cu_cash", "year": 2026}  # 키·로그인 없음


def test_westmetall_cu_empty_or_changed_page_gives_no_rows():
    assert S.westmetall_cu(FakeFetch((200, "<html>구조 바뀜</html>")), 2026) == []


def test_plan_has_copper_job_per_year_without_any_key():
    from quant.ingest import run as R
    jobs = R.plan({}, date(2026, 1, 15), 400)
    cu = [j for j in jobs if j[0] == "westmetall"]
    assert [j[1] for j in cu] == ["LME_CU:2024", "LME_CU:2025", "LME_CU:2026"] and all(j[3] == "macro" for j in cu)


def test_run_flags_empty_copper_table_as_issue():
    from quant.ingest.run import run
    page = _cu_page([("04. March 2026", "1,000.50", "1,010.00", "100")])
    ok = run({}, lambda url, params=None, headers=None: Response(200, page), None, today=date(2026, 3, 5), days=1,
             out=lambda m: None, sources={"westmetall"})
    assert ok["issues"] == 0 and ok["rows"] == 1
    bad = run({}, lambda url, params=None, headers=None: Response(200, "<html>구조 바뀜</html>"), None, today=date(2026, 3, 5),
              days=1, out=lambda m: None, sources={"westmetall"})
    assert bad["issues"] == 1 and bad["rows"] == 0


# --- DB 연결 끊김(12/13 수집 실패) 재발 방지 ---------------------------------------------
# Neon 무료 DB는 5분쯤 요청이 없으면 잠들며 열어 둔 연결을 끊는다. 공시 수집이 5분 넘게 걸린 뒤
# 다음 저장에서 'SSL connection has been closed unexpectedly'로 실행 전체가 실패했다.

class FakeLostError(Exception):
    """psycopg.OperationalError 대신(가짜)."""


class FakeConn:
    """execute/executemany 횟수가 break_at에 닿으면 끊긴다(psycopg 3처럼 closed=True)."""
    def __init__(self, name, break_at=None, log=None):
        self.name, self.break_at, self.calls, self.closed = name, break_at, 0, False
        self.log = log if log is not None else []
        self.commits = 0

    def _use(self, sql):
        if self.closed:
            raise FakeLostError("the connection is closed")
        self.calls += 1
        if self.break_at is not None and self.calls >= self.break_at:
            self.closed = True
            raise FakeLostError("consuming input failed: SSL connection has been closed unexpectedly")
        self.log.append((self.name, sql.split()[0].lower()))

    def cursor(self):
        conn = self

        class Cur:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def execute(self, sql, params=None):
                conn._use(sql)

            def executemany(self, sql, rows):
                conn._use(sql)

            def fetchone(self):
                return (1,)

            def fetchall(self):
                return []
        return Cur()

    def commit(self):
        if self.closed:
            raise FakeLostError("the connection is closed")
        self.commits += 1

    def rollback(self):
        if self.closed:
            raise FakeLostError("the connection is closed")

    def close(self):
        self.closed = True


def _fred_fetch(url, params=None, headers=None):
    return Response(200, json.dumps({"observations": [{"date": "2024-01-01", "realtime_start": "2024-01-02", "value": "1"}]}))


def test_run_reconnects_when_db_connection_drops_and_keeps_going():
    from quant.ingest.run import run
    from quant.ingest.universe import FRED_SERIES
    log = []
    first = FakeConn("old", break_at=4, log=log)  # 작업 하나 = start_run·저장·finish_run 3번 → 두 번째 작업 시작에서 끊김
    made = []

    def reconnect():
        made.append(FakeConn("new", log=log))
        return made[-1]
    out = []
    s = run({"FRED_API_KEY": "FAKE"}, _fred_fetch, first, today=date(2024, 1, 5), out=out.append,
            sources={"fred"}, reconnect=reconnect)
    assert s["failed"] == 0 and s["ok"] == len(FRED_SERIES)  # 끊긴 작업도 다시 연결해 저장
    assert len(made) == 1 and first.closed
    assert first.commits == 1 and made[0].commits == len(FRED_SERIES) - 1
    assert sum(1 for o in out if "다시 연결함" in o) == 1
    assert "DB 다시 연결: 1번" in out[-2]


def test_run_reconnects_even_if_drop_happens_while_recording_a_failure():
    # 수집이 실패한 작업의 '실패 기록'을 남기다 끊겨도(rollback이 끊긴 연결에서 터짐) 다시 연결해 기록한다
    from quant.ingest.run import run
    calls = []

    def fetch(url, params=None, headers=None):
        calls.append(1)
        return Response(500, "") if len(calls) <= 3 else _fred_fetch(url)  # 첫 작업은 재시도 3번 모두 실패
    first = FakeConn("old")
    first.closed = True  # 첫 DB 작업 전에 이미 끊김(DB가 잠듦)
    made = []
    out = []
    s = run({"FRED_API_KEY": "FAKE"}, fetch, first, today=date(2024, 1, 5), out=out.append, sources={"fred"},
            reconnect=lambda: made.append(FakeConn("new")) or made[-1])
    assert s["failed"] == 1 and len(made) == 1
    assert made[0].commits >= 1


def test_run_without_reconnect_still_raises_on_lost_connection():
    # 다시 연결 함수가 없으면 예전처럼 드러나게 실패한다(조용히 넘어가지 않음)
    from quant.ingest.run import run
    with pytest.raises(FakeLostError):
        run({"FRED_API_KEY": "FAKE"}, _fred_fetch, FakeConn("old", break_at=4), today=date(2024, 1, 5),
            out=lambda m: None, sources={"fred"})


def test_run_gives_up_after_max_reconnects():
    # DB가 정말 죽었으면 끝없이 다시 붙지 않는다
    from quant.ingest import run as R

    def reconnect():
        return FakeConn("dead", break_at=1)
    with pytest.raises(FakeLostError):
        R.run({"FRED_API_KEY": "FAKE"}, _fred_fetch, FakeConn("old", break_at=1), today=date(2024, 1, 5),
              out=lambda m: None, sources={"fred"}, reconnect=reconnect)


def test_run_does_not_reconnect_for_ordinary_save_errors():
    # 연결은 멀쩡한데 저장이 실패한 경우(자료 문제)는 다시 연결하지 않고 그 작업만 실패로 남긴다
    from quant.ingest import run as R
    from quant.ingest.universe import FRED_SERIES
    made = []
    conn = FakeConn("ok")
    orig = R.SAVE["macro"]
    seen = []

    def bad_once(c, rows):
        seen.append(1)
        if len(seen) == 1:
            raise ValueError("가짜 자료 오류")
        return orig(c, rows)
    R.SAVE["macro"] = bad_once
    try:
        s = R.run({"FRED_API_KEY": "FAKE"}, _fred_fetch, conn, today=date(2024, 1, 5), out=lambda m: None,
                  sources={"fred"}, reconnect=lambda: made.append(1))
    finally:
        R.SAVE["macro"] = orig
    assert s["failed"] == 1 and s["ok"] == len(FRED_SERIES) - 1 and made == []


def test_main_passes_reconnect_to_run(monkeypatch):
    # 실제 수집(main)이 다시 연결 함수를 넘기는지: 빠지면 12/13 실패가 그대로 돌아온다
    from quant import dbconn
    from quant.ingest import run as R
    opened = []
    monkeypatch.setattr(dbconn, "connect", lambda url: opened.append(url) or FakeConn("c"))
    seen = {}

    def fake_run(env, fetch, conn, **kw):
        seen.update(kw)
        kw["reconnect"]()
        return {"ok": 1, "failed": 0}
    monkeypatch.setattr(R, "run", fake_run)
    monkeypatch.setenv("DATABASE_URL", "postgres://FAKE.invalid/db")
    monkeypatch.setattr("sys.argv", ["run"])
    assert R.main() == 0
    assert callable(seen.get("reconnect")) and len(opened) == 2


def test_dbconn_is_lost_reads_closed_and_broken():
    from quant import dbconn

    class C:
        closed = False
        broken = False
    c = C()
    assert not dbconn.is_lost(c)
    c.broken = True
    assert dbconn.is_lost(c)
    c.broken, c.closed = False, True
    assert dbconn.is_lost(c)
    assert not dbconn.is_lost(object())


# ---------------------------------------------------------------- kr_page: 포털 응답 해석(Step 1)
def _env(body=None, header="__absent__", total=1, items=None):
    b = {"totalCount": total, "items": {"item": items if items is not None else []}} if body is None else body
    resp = {"body": b}
    if header != "__absent__":
        resp["header"] = header
    return {"response": resp}


_ROW = {"basDt": "20240102", "srtnCd": "TEST01", "itmsNm": "가짜종목A", "clpr": "100"}
_IDX = {"basDt": "20240102", "idxNm": "코스피", "clpr": "2600"}


def test_kr_page_header_and_result_code_rules():
    ok = lambda h: S.kr_page(_env(header=h, items=[_ROW]), "s", 1, 10)
    assert ok("__absent__")[1] == 1
    assert ok({"resultMsg": "합성"})[1] == 1  # resultCode 키 없음 = 정상
    assert ok({"resultCode": "00"})[1] == 1
    assert S.kr_page(_env(header={"resultCode": "03"}, body={}), "s", 1, 10) == ([], 0)
    for bad in ("22", "abc", None, "", "1234", 0, ["00"]):
        with pytest.raises(HttpError):
            ok({"resultCode": bad})
    for bad in ("x", None, [], "00"):  # header가 객체가 아니면 실패(null 포함)
        with pytest.raises(HttpError):
            ok(bad)
    with pytest.raises(HttpError):  # 2쪽의 03은 실패
        S.kr_page(_env(header={"resultCode": "03"}, body={}), "s", 2, 10, 1)
    with pytest.raises(HttpError, match="형식 밖"):
        ok({"resultCode": "abc"})


def test_kr_page_rejects_bad_shapes_and_total_count():
    for data in ({}, {"response": {}}, {"response": []}, [], None, "x", {"response": {"body": "x"}},
                 {"response": {"body": []}}):
        with pytest.raises(HttpError):
            S.kr_page(data, "s", 1, 10)
    for tc in (None, "abc", -1, "-1", True, 1.5, "", [1]):
        with pytest.raises(HttpError):
            S.kr_page(_env(body={"totalCount": tc, "items": ""}), "s", 1, 10)
    with pytest.raises(HttpError):
        S.kr_page(_env(body={"items": ""}), "s", 1, 10)  # totalCount 키 없음
    items, tc = S.kr_page(_env(total="1", items=[_ROW]), "s", 1, 10)
    assert tc == 1 and len(items) == 1  # 숫자 문자열 정상
    with pytest.raises(HttpError):  # 아주 큰 totalCount는 줄이 모자라 실패
        S.kr_page(_env(total="1" + "0" * 18, items=[_ROW]), "s", 1, 10)


def test_kr_page_empty_items_and_total_zero_is_empty_list():
    for raw in ("", None, {"item": []}):
        assert S.kr_page(_env(body={"totalCount": 0, "items": raw}), "s", 1, 10) == ([], 0)
    assert S.kr_page(_env(body={"totalCount": 0}), "s", 1, 10) == ([], 0)
    with pytest.raises(HttpError):  # totalCount 0은 1쪽일 때만 휴장일
        S.kr_page(_env(body={"totalCount": 0, "items": ""}), "s", 2, 10)


def test_kr_page_items_object_without_item_list_fails():
    # 모르는 모양을 자료 없음(휴장일)으로 치지 않는다: totalCount 0이어도, 쪽 번호와 상관없이
    for raw in ({}, {"item": None}, {"item": ""}, {"error": "x"}, {"item": "x"}, {"item": [1]}, {"item": [None]}, []):
        for tc in (0, 1):
            for pg in (1, 2):
                with pytest.raises(HttpError):
                    S.kr_page(_env(body={"totalCount": tc, "items": raw}), "s", pg, 10, None if pg == 1 else tc)


def test_kr_page_result_code_whitespace_is_not_normalized():
    for bad in (" 00 ", " 03", "00 ", "03\n", "  ", "\t00"):
        with pytest.raises(HttpError, match="형식 밖"):
            S.kr_page(_env(header={"resultCode": bad}, items=[_ROW]), "s", 1, 10)
    with pytest.raises(HttpError, match="결과 코드 22"):
        S.kr_page(_env(header={"resultCode": "22"}, items=[_ROW]), "s", 1, 10)


def test_kr_page_items_shapes():
    assert S.kr_page(_env(total=1, items=_ROW), "s", 1, 10)[0] == [_ROW]  # 객체 하나
    assert S.kr_page(_env(total=2, items=[_ROW, _ROW]), "s", 1, 10)[0] == [_ROW, _ROW]
    for bad in ("text", [_ROW, "x"], [1], [None]):
        with pytest.raises(HttpError):
            S.kr_page(_env(total=1, items=bad), "s", 1, 10)
    for bad in ([_ROW], "text", 5):  # items 자체가 객체가 아님
        with pytest.raises(HttpError):
            S.kr_page(_env(body={"totalCount": 1, "items": bad}), "s", 1, 10)


def test_kr_page_truncated_list_fails():
    with pytest.raises(HttpError, match="목록이 잘림"):
        S.kr_page(_env(total=5, items=[_ROW] * 4), "s", 1, 10)
    assert len(S.kr_page(_env(total=5, items=[_ROW] * 5), "s", 1, 10)[0]) == 5
    assert len(S.kr_page(_env(total=12, items=[_ROW] * 2), "s", 2, 10, 12)[0]) == 2  # 마지막 쪽은 나머지만
    with pytest.raises(HttpError):
        S.kr_page(_env(total=12, items=[_ROW]), "s", 2, 10, 12)


def test_kr_page_total_changed_between_pages_fails():
    with pytest.raises(HttpError, match="쪽 사이"):
        S.kr_page(_env(total=1500, items=[_ROW] * 10), "s", 2, 10, 2500)
    assert S.kr_page(_env(total=15, items=[_ROW] * 5), "s", 2, 10, 15)[1] == 15


def test_kr_page_error_messages_hide_result_msg_and_key():
    key = "FAKEKEY-SECRET-123"
    secret_msg = "합성 비밀 메시지"
    data = _env(header={"resultCode": "22", "resultMsg": secret_msg + key}, body={"leak": key})
    with pytest.raises(HttpError) as e:
        S.kr_page(data, "data.go.kr/x", 1, 10)
    assert "22" in str(e.value) and secret_msg not in str(e.value) and key not in str(e.value)
    data = _env(header={"resultCode": secret_msg + key})
    with pytest.raises(HttpError) as e:
        S.kr_page(data, "data.go.kr/x", 1, 10)
    assert secret_msg not in str(e.value) and key not in str(e.value) and "형식 밖" in str(e.value)


def _kr_calls():
    d = date(2024, 1, 2)
    return {
        "index": (lambda f: S.kr_index(f, "KOSPI", d, d, "FAKE", page_size=2), _IDX),
        "daily": (lambda f: S.kr_daily(f, "stock", d, "FAKE", page_size=2), _ROW),
        "etf_hist": (lambda f: S.kr_etf_history(f, d, d, "FAKE", page_size=2),
                     {**_ROW, "itmsNm": "TIGER 미국S&P500"}),
    }


@pytest.mark.parametrize("name", ["index", "daily", "etf_hist"])
def test_kr_jobs_fail_on_result_code_22(name):
    call, _ = _kr_calls()[name]
    err = {"response": {"header": {"resultCode": "22", "resultMsg": "합성 오류 문구"}, "body": {}}}
    with pytest.raises(HttpError) as e:
        call(FakeFetch((200, err)))
    assert "합성 오류 문구" not in str(e.value)


@pytest.mark.parametrize("name", ["index", "daily", "etf_hist"])
@pytest.mark.parametrize("second", [
    _env(total=3, items=[]),  # totalCount는 같고 items만 비어 있음
    _env(header={"resultCode": "03"}, body={}),  # 2쪽 03
    _env(total=0, items=[]),  # 2쪽 totalCount 0
    _env(total=1, items=[]),  # 줄어든 totalCount
], ids=["empty_items", "code03", "total0", "total_changed"])
def test_kr_jobs_fail_on_second_page(name, second):
    call, row = _kr_calls()[name]
    with pytest.raises(HttpError):
        call(FakeFetch((200, _env(total=3, items=[row, row])), (200, second)))


@pytest.mark.parametrize("name", ["index", "daily", "etf_hist"])
def test_kr_jobs_fail_when_total_changes_between_pages(name):
    call, row = _kr_calls()[name]
    f = FakeFetch((200, _env(total=2500, items=[row, row])), (200, _env(total=1500, items=[row, row])))
    with pytest.raises(HttpError, match="쪽 사이"):
        call(f)


@pytest.mark.parametrize("name", ["index", "daily", "etf_hist"])
def test_kr_jobs_read_all_pages_when_consistent(name):
    call, row = _kr_calls()[name]
    f = FakeFetch((200, _env(total=3, items=[row, row])), (200, _env(total=3, items=[row])))
    assert len(call(f)) == 3 and [c[1]["pageNo"] for c in f.calls] == [1, 2]


def test_run_counts_result_code_22_as_failed():
    from quant.ingest.run import run

    def fetch(url, params=None, headers=None):
        return Response(200, json.dumps({"response": {"header": {"resultCode": "22", "resultMsg": "합성"}, "body": {}}}))
    out = []
    s = run({"DATA_GO_KR_KEY": "FAKEKEY1"}, fetch, None, today=date(2024, 1, 5), days=2, out=out.append,
            sources={"data.go.kr"})
    assert s["failed"] >= 1 and s["ok"] == 0


def test_split_us_holiday_rows_uses_calendar_only():
    from quant.ingest.quality import split_us_holiday_rows
    rows = _us("2026-12-24", "2026-12-25", "2026-11-27", "2027-01-01", "2025-01-09", "2026-12-28", "1999-12-31", "아님")
    kept, dropped = split_us_holiday_rows(rows)
    assert [r["date"] for r in dropped] == ["2026-12-25", "2027-01-01", "2025-01-09"]
    assert [r["date"] for r in kept] == ["2026-12-24", "2026-11-27", "2026-12-28", "1999-12-31", "아님"]
    kept, dropped = split_us_holiday_rows(_us("2026-12-25", market="KR"))
    assert dropped == [] and len(kept) == 1
