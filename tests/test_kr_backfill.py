"""한국 시세 백필 테스트: 가짜 응답만(인터넷·R2 접속 없음)."""
import json
from datetime import date

from quant.ingest.http import Response

from quant.kr import backfill as B


class FakeStore:
    def __init__(self):
        self.files, self.json = {}, {}

    def get_json(self, name, default=None):
        return self.json.get(name, default)

    def put_json(self, name, obj):
        self.json[name] = obj

    def put_frame(self, name, df):
        self.files[name] = df


def fake_fetch(holidays=("20200101",)):
    calls = []

    def fetch(url, params=None, headers=None):
        calls.append(params["basDt"])
        items = [] if params["basDt"] in holidays else [
            {"basDt": params["basDt"], "srtnCd": "TEST01", "isinCd": "KRTEST000001", "itmsNm": "가짜종목A", "mrktCtg": "KOSPI", "clpr": "1000", "vs": "-1000",
             "fltRt": "-2.5", "mkp": "1010", "hipr": "1020", "lopr": "990", "trqu": "10", "trPrc": "10000", "lstgStCnt": "200", "mrktTotAmt": "200000"},
            {"basDt": params["basDt"], "srtnCd": "TEST02", "itmsNm": "가짜종목B", "mrktCtg": "KOSDAQ", "clpr": "0"}]     # 종가 0은 버린다
        body = {"response": {"body": {"items": {"item": items}, "totalCount": len(items)}}}
        return Response(200, json.dumps(body))
    fetch.calls = calls
    return fetch


def test_day_rows_uses_reported_change_rate_not_raw_price_gap():
    rows = B.day_rows(fake_fetch(), date(2020, 1, 2), "가짜키")
    assert len(rows) == 1 and rows[0]["code"] == "TEST01"
    assert rows[0]["ret"] == -0.025 and rows[0]["chg"] == -1000      # 액면분할로 가격이 반 토막 나도 수익률은 포털 등락률(−2.5%)을 쓴다
    assert rows[0]["mcap"] == 200000 and rows[0]["market"] == "KOSPI"


def test_months_and_weekdays():
    assert B.months(date(2020, 11, 5), date(2021, 2, 1)) == ["2020-11", "2020-12", "2021-01", "2021-02"]
    days = B.month_days("2020-02", date(2020, 2, 12))
    assert days[0] == date(2020, 2, 3) and days[-1] == date(2020, 2, 12) and all(d.weekday() < 5 for d in days)


def test_run_skips_done_months_and_refreshes_current_month():
    st, f = FakeStore(), fake_fetch()
    out = B.run(f, st, "가짜키", date(2020, 3, 4), limit=2, log=lambda s: None, sleep=lambda s: None)
    assert out["done"] == 2 and out["left"] == 1 and sorted(k for k in st.json["kr/px/manifest.json"]) == ["2020-01", "2020-02"]
    assert st.json["kr/px/manifest.json"]["2020-01"]["days"] == 22              # 1월 평일 23일 중 휴일 하루는 빈 응답
    f2 = fake_fetch()
    out2 = B.run(f2, st, "가짜키", date(2020, 3, 4), limit=5, log=lambda s: None, sleep=lambda s: None)
    assert out2["done"] == 1 and out2["left"] == 0 and all(c.startswith("202003") for c in f2.calls)   # 받은 달은 다시 안 받는다
    f3 = fake_fetch()
    B.run(f3, st, "가짜키", date(2020, 3, 5), limit=5, log=lambda s: None, sleep=lambda s: None)
    assert f3.calls and all(c.startswith("202003") for c in f3.calls)           # 이번 달만 다시 받는다
    assert list(st.files["kr/px/2020-03.parquet"].columns) == B.COLS
