import json

import numpy as np
import pandas as pd

from quant import snapshot as SN


def _px():
    idx = pd.bdate_range("2023-01-02", periods=300)
    cols = {"SPY": 1.0005, "QQQ": 1.0007, "EWY": 0.9998, "XLK": 1.001, "XLE": 0.999, "EWJ": 1.0003, "AAPL": 1.0004}
    return pd.DataFrame({c: 100 * g ** np.arange(300) for c, g in cols.items()}, index=idx)


def test_build_payload_shape_and_nulls():
    idx = pd.bdate_range("2023-01-02", periods=300)
    macro = {"VIXCLS": pd.Series(np.r_[np.full(299, 15.0), 22.0], index=idx), "DEXKOUS": pd.Series(np.linspace(1300, 1390, 300), index=idx),
             "VXVCLS": pd.Series(18.0, index=idx), "BAMLH0A0HYM2": pd.Series(np.linspace(3, 4, 300), index=idx)}  # 신호등 위험까지 계산(JSON 확인)
    news = [{"title": "합성 헤드라인", "source": "finnhub"}, {"title": "합성 기사", "source": "naver"}]
    p = SN.build_payload(_px(), macro, news, as_of="2024-02-23", kr_totals={"stock": np.int64(5)})
    json.dumps(p)  # JSON 직렬화 가능(NaN·numpy 값 없음)
    assert p["signals"]["items"][2]["good"] is not None
    assert "NaN" not in json.dumps(p)
    q = {x["id"]: x for x in p["quotes"]}
    assert q["vix"]["value"] == 22.0 and q["vix"]["changeText"] == "+7.0"
    assert q["spx"]["m1"] > 0 and q["korea"]["m1"] < 0
    assert p["trendLight"]["state"] == "green"
    assert p["breadth"] == {"above": 1, "total": 2}
    kinds = {(u["market"], u["kind"]) for u in p["universe"]}
    assert ("US", "업종") in kinds and ("W", "나라") in kinds and ("US", "주식") in kinds
    assert "미국 " in p["summary"] and "VIX" in p["summary"]
    assert [n["where"] for n in p["news"]] == ["미국", "한국"]


def test_missing_data_becomes_null():
    p = SN.build_payload(pd.DataFrame(), {}, [], as_of=None)
    assert all(q["value"] is None for q in p["quotes"])
    assert p["trendLight"]["state"] is None and p["universe"] == []
    assert "아직" in p["summary"]


def test_pick_kr_by_traded_value_and_excludes_leveraged():
    idx = pd.bdate_range("2024-01-02", periods=30)
    rows = []
    spec = [("TEST01", "가짜종목A", "stock", 1000, 10), ("TEST02", "가짜종목B", "stock", 10, 10),
            ("TEST03", "가짜ETF 레버리지", "etf", 1000, 100), ("TEST04", "가짜ETF", "etf", 500, 10), ("069500", "기준ETF", "etf", 100, 1), ("KOSPI", "코스피", "index", 2500, 0)]
    for code, name, kind, close, vol in spec:
        rows += [{"code": code, "name": name, "kind": kind, "date": d, "close": close * (1 + i / 100), "volume": vol} for i, d in enumerate(idx)]
    px, stocks, etfs = SN.pick_kr(pd.DataFrame(rows), n_stock=1, n_etf=5)
    assert stocks == {"TEST01": "가짜종목A"} and "TEST03" not in etfs and "TEST04" in etfs
    assert "069500" in px.columns and "TEST02" not in px.columns
    p = SN.build_payload(_px(), {}, [], px, stocks, as_of="2024-02-12", kr_etf_names=etfs)
    kinds = {(u["market"], u["kind"]) for u in p["universe"]}
    assert ("KR", "주식") in kinds and ("KR", "업종") in kinds
    assert p["bench"]["KR"][0] is not None
    q = {x["id"]: x for x in p["quotes"]}
    assert q["korea"]["name"] == "한국 코스피" and q["korea"]["m1"] > 0  # EWY(달러)가 아니라 실제 지수


def test_pick_news_balances_and_dedupes():
    news = [{"title": f"합성 미국 {i}", "source": "finnhub"} for i in range(5)]
    news += [{"title": "합성 증시 마감", "source": "google_news"}, {"title": "합성 증시 마감!", "source": "google_news"},
             {"title": "합성 환율", "source": "google_news"}]
    p = SN.pick_news(news)
    assert [x["where"] for x in p] == ["미국"] * 3 + ["한국"] * 2
    assert [x["title"] for x in p if x["where"] == "한국"] == ["합성 증시 마감", "합성 환율"]


def test_pick_news_prefers_market_news_and_drops_pr_and_clickbait():
    news = [
        {"title": "합성기업 Launches Center of Excellence", "source": "finnhub", "publisher": "GlobeNewswire"},
        {"title": "2 Ways 합성기업 Pays Off for Investors", "source": "finnhub", "publisher": "Motley Fool"},
        {"title": "Should You Buy 합성기업 Stock?", "source": "finnhub", "publisher": "Zacks"},
        {"title": "합성 종목 실적 발표", "source": "finnhub", "publisher": "합성통신"},
        {"title": "합성국 elections near as leader seeks reelection - Reuters", "source": "finnhub_market", "publisher": "합성통신"},
        {"title": "Stocks fall as yields climb (합성) - Reuters", "source": "finnhub_market", "publisher": "합성통신"},
        {"title": "Fed holds rates (합성)", "source": "finnhub_market", "publisher": "합성통신"},
    ]
    p = SN.pick_news(news)
    assert [x["title"] for x in p] == ["Stocks fall as yields climb (합성)", "Fed holds rates (합성)", "합성 종목 실적 발표"]


def test_signals_three_lights():
    idx = pd.bdate_range("2023-01-02", periods=300)
    up = pd.Series(100 * 1.001 ** np.arange(300), index=idx)
    px = pd.DataFrame({"SPY": up, **{c: up for c in ["XLK", "XLF", "XLE", "XLV"]}})
    calm = {"VIXCLS": pd.Series(15.0, index=idx), "VXVCLS": pd.Series(18.0, index=idx),
            "BAMLH0A0HYM2": pd.Series(3.0, index=idx)}
    s = SN.signals(px, calm)
    assert s["state"] == "green" and [i["good"] for i in s["items"]] == [True, True, True]
    scared = dict(calm, VIXCLS=pd.Series(25.0, index=idx))
    assert SN.signals(px, scared)["state"] == "yellow"
    down = px.iloc[::-1].set_axis(idx)  # 하락 추세
    assert SN.signals(down, scared)["state"] == "red"
    assert SN.signals(px, {})["state"] is None  # 위험 데이터 없으면 판단 안 함


def _uni():
    return ([{"market": "KR", "kind": "주식"}] * 3 + [{"market": "KR", "kind": "업종"}] * 2 + [{"market": "US", "kind": "주식"}]
            + [{"market": "US", "kind": "업종"}] * 2 + [{"market": "W", "kind": "나라"}])


def test_coverage_counts():
    c = SN.coverage(_uni(), {"stock": 2879, "etf": 1206})
    days = SN.KR_VALUE_DAYS
    assert c["KR/주식"] == {"shown": 3, "total": 2879, "note": f"거래대금(최근 {days}거래일 평균) 상위"}
    assert c["KR/업종"] == {"shown": 2, "total": 1206, "note": f"거래대금(최근 {days}거래일 평균, 레버리지·인버스 제외) 상위"}
    assert c["US/주식"] == {"shown": 1, "note": "미국 대형주"}
    assert c["US/업종"] == {"shown": 2, "note": "업종 대표·반도체·금·장기 국채 ETF"}
    assert c["W/나라"] == {"shown": 1, "note": "나라·지역 대표 ETF"}


def test_coverage_kr_without_totals_keeps_same_note():
    c = SN.coverage(_uni(), {})
    assert "total" not in c["KR/주식"] and c["KR/주식"]["note"] == f"거래대금(최근 {SN.KR_VALUE_DAYS}거래일 평균) 상위"
    assert not any("직접 고른" in v["note"] for v in c.values())


def test_pick_kr_window_uses_same_constant():
    assert SN.KR_VALUE_DAYS == 20


def test_copper_quote_has_unit_and_note():
    idx = pd.bdate_range("2023-01-02", periods=300)
    macro = {"LME_CU": pd.Series(np.linspace(1000, 1100, 300), index=idx)}  # 합성 값
    p = SN.build_payload(_px(), macro, [], as_of="2024-02-23")
    q = {x["id"]: x for x in p["quotes"]}["copper"]
    assert q["searchOnly"] is True and q["unit"] == "달러/톤" and q["value"] == 1100.0 and "Westmetall" in q["note"]
    assert q["m1"] > 0 and q["y1"] > 0


def test_quote_date_is_last_value_day():
    s = pd.Series([1.0, 2.0, 3.0], index=pd.to_datetime(["2026-12-16", "2026-12-17", "2026-12-18"]))
    assert SN.quote("korea", "가짜 코스피", s)["date"] == "2026-12-18"
    q = SN.quote("korea", "가짜 코스피", s, stale=True)
    assert q["date"] == "2026-12-18" and q["change"] is None and "2026-12-18" in q["note"]       # 새 값 대기여도 날짜는 남는다
    assert SN.quote("vix", "가짜 VIX", s.iloc[:1])["date"] == "2026-12-16"                      # 모든 지표에 들어간다
    for empty in (pd.Series(dtype=float), pd.Series([float("nan")], index=pd.to_datetime(["2026-12-18"]))):
        q = SN.quote("korea", "가짜 코스피", empty)
        assert "date" not in q and q["value"] is None


def test_quote_dates_differ_per_kr_index():
    kospi = pd.Series([1.0, 2.0], index=pd.to_datetime(["2026-12-17", "2026-12-18"]))
    vkospi = pd.Series([1.0, 2.0], index=pd.to_datetime(["2026-12-16", "2026-12-17"]))
    assert SN.quote("korea", "가짜", kospi)["date"] == "2026-12-18" and SN.quote("vkospi", "가짜", vkospi)["date"] == "2026-12-17"


def test_gap_day_달력으로_아는_것():
    from datetime import date as D
    # 성탄절 주: 미국 12-25 휴장·주말, 12-28 거래일(값은 다음 날 들어옴)
    assert SN.gap_day(D(2026, 12, 25), "US") == {"date": "2026-12-25", "closed": "성탄절"}
    assert SN.gap_day(D(2026, 12, 26), "US") == {"date": "2026-12-26", "closed": "주말"}
    assert SN.gap_day(D(2026, 12, 28), "US") == {"date": "2026-12-28", "due": "2026-12-29"}
    assert SN.gap_day(D(2027, 7, 5), "US")["closed"] == "독립기념일 대체휴일"
    # 한국: 12-24 값은 다음 한국 거래일(12-28)에 들어오고, 12-31은 '연말'(휴장을 또 붙이지 않는다)
    assert SN.gap_day(D(2026, 12, 24), "KR") == {"date": "2026-12-24", "due": "2026-12-28"}
    assert SN.gap_day(D(2026, 12, 31), "KR") == {"date": "2026-12-31", "closed": "연말"}
    # 달력 범위 밖(한국 2028년)은 지어내지 않고 모른다. 12-30은 거래일이지만 들어올 날이 2028년
    assert SN.gap_day(D(2027, 12, 30), "KR") == {"date": "2027-12-30"}
    assert SN.gap_day(D(2028, 1, 3), "KR") == {"date": "2028-01-03"}
    assert SN.gap_day(D(2028, 1, 1), "KR") == {"date": "2028-01-01", "closed": "주말"}


def test_build_payload_gap_칸():
    p = SN.build_payload(_px(), {}, [], as_of="2024-02-23")  # 미국 마지막 시세 금요일 2024-02-23, 한국 시세 없음
    json.dumps(p)
    us = p["gap"]["US"]
    assert len(us) == SN.GAP_DAYS and us[0] == {"date": "2024-02-24", "closed": "주말"}
    assert us[2] == {"date": "2024-02-26", "due": "2024-02-27"}
    assert p["gap"]["KR"] is None  # 마지막 시세 날이 없으면 null


def test_sync_since_fills_missing_clears_dropped_and_payload_has_note_round():
    import datetime as dt

    class Conn:
        def __init__(self):
            self.ran = []

        def cursor(self):
            return self

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def executemany(self, q, rows):
            self.ran.append((" ".join(q.split()), rows))

        def execute(self, q, args=None):
            self.ran.append((" ".join(q.split()), args))

        def commit(self):
            pass
    uni = [{"market": "KR", "code": "TEST01"}, {"market": "W", "code": "EWJ"}, {"market": "KR", "code": "TEST01"}]
    c = Conn()
    SN.sync_since(c, {"universe": uni})
    (ins, rows), (clr, args) = c.ran
    assert rows == [("KR:TEST01",), ("W:EWJ",)] and "coalesce(stock_notes.since, now())" in ins          # 없거나 비면 지금, 이미 있으면 그대로
    assert clr.startswith("update stock_notes set since = null") and args == (["KR:TEST01", "W:EWJ"],)    # 목록에서 빠진 종목은 비움
    c = Conn()
    SN.sync_since(c, {"universe": []})
    assert c.ran == []                                                                                   # 목록을 모르면 건드리지 않음
    now = dt.datetime(2027, 1, 2, 22, tzinfo=SN.KST9)
    assert SN.note_round(now) == (dt.datetime(2027, 1, 2, 12, tzinfo=SN.KST9), dt.datetime(2027, 1, 9, 12, tzinfo=SN.KST9))
    notes = SN.build_payload(_px(), {}, [], as_of="2024-02-23", now=now)["notes"]
    assert notes == {"round": "2027-01-02T12:00+09:00", "next": "2027-01-09T12:00+09:00"}
