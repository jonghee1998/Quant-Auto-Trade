"""한국 시세 백필 테스트: 가짜 응답만(인터넷·R2 접속 없음)."""
import json
from datetime import date, datetime

import pandas as pd
import pytest

from quant.ingest.http import HttpError, Response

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

    def get_frame(self, name):
        return self.files.get(name)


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
    assert out["done"] == 2 and out["left"] == 1 and sorted(k for k in st.json["kr/px/manifest.json"]) == ["2020-01", "2020-03"]   # 지난 달 하나 + 이번 달
    assert out["failed"] is False                                               # limit 때문에 달이 남은 것은 실패가 아니다
    assert st.json["kr/px/manifest.json"]["2020-01"]["days"] == 22              # 1월 평일 23일 중 휴일 하루는 빈 응답
    f2 = fake_fetch()
    out2 = B.run(f2, st, "가짜키", date(2020, 3, 4), limit=5, log=lambda s: None, sleep=lambda s: None)
    assert out2["done"] == 2 and out2["left"] == 0 and {c[:6] for c in f2.calls} == {"202002", "202003"}   # 확정된 1월은 다시 안 받는다
    f3 = fake_fetch()
    B.run(f3, st, "가짜키", date(2020, 3, 12), limit=5, log=lambda s: None, sleep=lambda s: None)
    assert {c[:6] for c in f3.calls} == {"202002", "202003"}                    # 2월은 월말 + 10일(3/10)까지 확정 전이라 한 번 더 받는다
    f4 = fake_fetch()
    B.run(f4, st, "가짜키", date(2020, 3, 13), limit=5, log=lambda s: None, sleep=lambda s: None)
    assert f4.calls and all(c.startswith("202003") for c in f4.calls)           # 이번 달만 다시 받는다
    assert list(st.files["kr/px/2020-03.parquet"].columns) == B.COLS


def test_fund_backfill_files_and_company_table_resume():
    from quant.kr import fund_backfill as FB

    def fetch(url, params=None, headers=None):
        if url.endswith("company.json"):
            ok = params["corp_code"] != "00000002"
            return Response(200, json.dumps({"status": "000" if ok else "013", "induty_code": "26110", "corp_cls": "Y", "acc_mt": "12"}))
        item = {"stock_code": "TEST01", "account_nm": "매출액", "fs_div": "CFS", "thstrm_dt": "2020.01.01 ~ 2020.03.31", "thstrm_amount": "1,000",
                "rcept_no": "20200515000001"}
        if params["reprt_code"] != "11013":                              # 실제 API는 자료가 없으면 013을 준다(000 + 빈 목록이 아님)
            return Response(200, json.dumps({"status": "013"}))
        return Response(200, json.dumps({"status": "000", "list": [item]}))

    class Store(FakeStore):
        def get_frame(self, name):
            return self.files.get(name)

    st = Store()
    out = FB.fund_files(fetch, st, "가짜키", ["00000001"], date(2020, 6, 1), limit=3, log=lambda s: None, sleep=lambda s: None)
    n_all = (2020 - FB.FIRST_YEAR + 1) * 4                               # FIRST_YEAR~2020년 × 보고서 4개
    assert out["done"] == 3 and out["left"] == n_all - 3
    codes = {"TEST01": "00000001", "TEST02": "00000002"}
    a = FB.corp_table(fetch, st, "가짜키", codes, limit=1, log=lambda s: None, sleep=lambda s: None)
    b = FB.corp_table(fetch, st, "가짜키", codes, limit=5, log=lambda s: None, sleep=lambda s: None)
    assert (a["done"], a["left"], b["done"], b["left"]) == (1, 1, 1, 0) and b["with_sector"] == 1   # 받은 회사는 건너뛰고, 개황이 없는 회사도 줄은 남긴다
    assert list(st.files["kr/corp.parquet"].columns) == FB.CORP_COLS
    q1 = FB.fund_files(fetch, Store(), "가짜키", ["00000001"], date(2020, 6, 1), limit=8, log=lambda s: None, sleep=lambda s: None)
    assert q1["done"] == 8
    st2 = Store()
    y = FB.fund_files(fetch, st2, "가짜키", ["00000001"], date(2020, 6, 1), limit=9, years=[2019], refresh=False, log=lambda s: None, sleep=lambda s: None)
    again = FB.fund_files(fetch, st2, "가짜키", ["00000001"], date(2020, 6, 1), limit=9, years=[2019], refresh=False, log=lambda s: None, sleep=lambda s: None)
    assert y["done"] == 4 and again["done"] == 0 and "kr/fund/manifest-2019.json" in st2.json       # 연도별 기록, 받은 것은 건너뜀
    sh = FB.corp_table(fetch, Store(), "가짜키", codes, limit=5, shard=(1, 2), log=lambda s: None, sleep=lambda s: None)
    assert sh["total"] == 1                                                                           # 조각마다 자기 몫만


# ------------------------------------------------------------------ 확정될 때까지 다시 받기·실패 표시 (run #666 Step 2)
KEY = "FAKE-KEY-0001"
MAN = "kr/px/manifest.json"
SECRETS = ("TEST01", "TEST02", "가짜종목", KEY)


def px(ym):
    return f"kr/px/{ym}.parquet"


def row(day, code="TEST01"):
    return {"basDt": day, "srtnCd": code, "itmsNm": "가짜종목A", "mrktCtg": "KOSPI", "clpr": "1000", "fltRt": "1.0"}


def envelope(items, total=None, code="00", msg="정상"):
    return {"response": {"header": {"resultCode": code, "resultMsg": msg},
                         "body": {"items": {"item": items} if items else "", "totalCount": len(items) if total is None else total}}}


def portal(empty=(), special=None):
    """날마다 한 줄을 주는 가짜 포털. empty: 0건인 날(YYYYMMDD 앞자리), special: 날 앞자리 -> 응답 본문 또는 던질 예외."""
    calls = []

    def fetch(url, params=None, headers=None):
        day = params["basDt"]
        calls.append(day)
        for prefix, body in (special or {}).items():
            if day.startswith(prefix):
                if isinstance(body, Exception):
                    raise body
                return Response(200, json.dumps(body))
        return Response(200, json.dumps(envelope([] if day.startswith(tuple(empty)) else [row(day)])))
    fetch.calls = calls
    return fetch


def go(fetch, store, today, limit=2):
    logs = []
    return B.run(fetch, store, KEY, today, limit=limit, log=logs.append, sleep=lambda s: None), logs


def settled_store(last=date(2027, 3, 1)):
    """2020-01부터 last가 든 달까지 확정된 기록만 있는 보관소."""
    st = FakeStore()
    st.json[MAN] = {m: {"rows": 1, "days": 1, "codes": 1, "ret_missing": 0.0, "asked_through": "2027-04-20"} for m in B.months(B.START, last)}
    return st


def dates(store, ym):
    return sorted(store.files[px(ym)]["date"].unique())


def test_last_trading_day_is_filled_by_first_run_of_next_month():
    st = settled_store()
    out, _ = go(portal(), st, date(2027, 4, 30))                    # 금요일: 어제(4/29)까지만 받는다
    assert dates(st, "2027-04")[-1] == "2027-04-29" and st.json[MAN]["2027-04"]["asked_through"] == "2027-04-29"
    assert out["failed"] is False
    out, _ = go(portal(), st, date(2027, 5, 3))                     # 다음 실행은 월요일, 이번 달은 5월이다
    assert dates(st, "2027-04")[-1] == "2027-04-30" and st.json[MAN]["2027-04"]["asked_through"] == "2027-05-02"
    assert out["failed"] is False and out["done"] == 1              # 5월은 아직 평일이 없어 자료 없음


def test_settled_month_is_not_fetched_again():
    st = settled_store()
    go(portal(), st, date(2027, 4, 30))
    f = portal()
    go(f, st, date(2027, 5, 13))
    assert {c[:6] for c in f.calls} == {"202704", "202705"}         # 월말 + 10일(5/10) 뒤 한 번 더 받아 확정
    f = portal()
    go(f, st, date(2027, 5, 14))
    assert {c[:6] for c in f.calls} == {"202705"}


def test_late_month_end_day_is_filled_before_settlement():
    st = settled_store()
    go(portal(empty=["20270430"]), st, date(2027, 5, 3))
    assert dates(st, "2027-04")[-1] == "2027-04-29"
    out, _ = go(portal(), st, date(2027, 5, 5))
    assert dates(st, "2027-04")[-1] == "2027-04-30" and out["failed"] is False


def test_month_end_and_asked_through():
    assert B.month_end("2027-04") == date(2027, 4, 30)
    assert B.month_end("2027-12") == date(2027, 12, 31) and B.month_end("2020-02") == date(2020, 2, 29)
    assert B.asked_through({"asked_through": "2027-05-10"}) == date(2027, 5, 10)
    for bad in (None, 3, "2027-05-10", [], {}, {"asked_through": None}, {"asked_through": 20270510}, {"asked_through": "모름"},
                {"asked_through": "2027-02-30"}, {"asked_through": ""}, {"asked_through": " "}):
        assert B.asked_through(bad) is None


@pytest.mark.parametrize("ym,entry,expected", [
    ("2027-04", "없음", True),                                 # manifest에 기록 없음
    ("2027-05", {"asked_through": "2027-06-30"}, True),        # 이번 달은 늘 다시
    ("2027-04", {"asked_through": "2027-05-09"}, True),        # 월말 + 9일
    ("2027-04", {"asked_through": "2027-05-10"}, False),       # 월말 + 10일
    ("2027-04", {"asked_through": "2027-05-11"}, False),
    ("2027-04", {"asked_through": "모름"}, True),              # 값이 있는데 읽을 수 없음
    ("2020-04", {"asked_through": None}, True),
    ("2020-04", {"asked_through": ""}, True),
    ("2020-04", {"asked_through": " "}, True),
    ("2026-10", {"rows": 1}, False),                           # 예전 기록
    ("2026-11", {"rows": 1}, True),
    ("2015-06", {"rows": 1, "source": "krx"}, False),          # KRX 기록
    ("2026-12", 1, True),                                      # dict가 아님
    ("2020-12", None, True),
])
def test_needs_fetch_cases(ym, entry, expected):
    assert B.needs_fetch(ym, {} if entry == "없음" else {ym: entry}, "2027-05") is expected


def snapshot(store, ym):
    return store.files[px(ym)].copy(), json.dumps(store.json[MAN])


def assert_unchanged(store, ym, before):
    pd.testing.assert_frame_equal(store.files[px(ym)], before[0])
    assert json.dumps(store.json[MAN]) == before[1]


@pytest.mark.parametrize("first_empty,then_empty", [
    ([], ["20270406"]),                      # 있던 날 하나가 빈다
    (["20270407"], ["20270406"]),            # 새 날이 하나 늘어 날짜 수는 같다
])
def test_saved_day_missing_from_new_response_is_not_overwritten(first_empty, then_empty):
    st = settled_store()
    go(portal(empty=[*first_empty, "20270430"]), st, date(2027, 5, 3))
    before = snapshot(st, "2027-04")
    out, logs = go(portal(empty=[*then_empty, "20270430"]), st, date(2027, 5, 3))
    assert_unchanged(st, "2027-04", before)
    assert out["failed"] is True and out["done"] == 0
    assert "2027-04: 이전에 있던 날 1일이 새 응답에 없음 - 덮어쓰지 않음" in logs


@pytest.mark.parametrize("again", [date(2027, 4, 15), date(2027, 4, 16)])      # 같은 날 다시 / 다음 날(새 날 4/15가 늘어 날짜 수는 같다)
def test_current_month_losing_one_saved_day_is_not_overwritten(again):
    st = settled_store()
    go(portal(), st, date(2027, 4, 15))
    before = snapshot(st, "2027-04")
    out, logs = go(portal(empty=["20270406"]), st, again)
    assert_unchanged(st, "2027-04", before)
    assert out["failed"] is True and out["done"] == 0
    assert "2027-04: 이전에 있던 날 1일이 새 응답에 없음 - 덮어쓰지 않음" in logs


EMPTY_DAYS = [envelope([]), envelope([], code="03", msg="NODATA")]


@pytest.mark.parametrize("body", EMPTY_DAYS)
def test_current_month_total_empty_response_keeps_saved_file(body):
    st = settled_store()
    go(portal(), st, date(2027, 4, 15))
    before = snapshot(st, "2027-04")
    out, logs = go(portal(special={"202704": body}), st, date(2027, 4, 16))
    assert_unchanged(st, "2027-04", before)
    assert out["failed"] is True and not any("자료 없음" in s for s in logs)
    assert "2027-04: 이전에 있던 날 10일이 새 응답에 없음 - 덮어쓰지 않음" in logs       # 빈 응답 규칙보다 보호가 먼저(4/1~4/14 평일 10일)


@pytest.mark.parametrize("body", EMPTY_DAYS)
def test_past_month_total_empty_response_keeps_saved_file(body):
    st = settled_store()
    go(portal(), st, date(2027, 4, 30))
    before = snapshot(st, "2027-04")
    out, logs = go(portal(special={"202704": body}), st, date(2027, 5, 3))
    assert_unchanged(st, "2027-04", before)
    assert out["failed"] is True and out["done"] == 0
    assert "2027-04: 이전에 있던 날 21일이 새 응답에 없음 - 덮어쓰지 않음" in logs


def test_empty_current_month_without_file_is_not_a_failure():
    st = settled_store()
    out, logs = go(portal(empty=["202704"]), st, date(2027, 4, 2))
    assert out["failed"] is False and out["done"] == 0 and "2027-04: 자료 없음" in logs
    assert st.files == {} and "2027-04" not in st.json[MAN]


def test_empty_current_month_with_zero_row_file_is_a_failure():
    st = settled_store()
    st.files[px("2027-04")] = pd.DataFrame(columns=B.COLS)
    out, logs = go(portal(empty=["202704"]), st, date(2027, 4, 2))
    assert out["failed"] is True and "2027-04" not in st.json[MAN] and not any("자료 없음" in s for s in logs)


def test_empty_past_month_is_a_failure():
    st = settled_store()
    out, logs = go(portal(empty=["202704"]), st, date(2027, 5, 20))
    assert "2027-04: 실패(달 전체가 빈 응답) — 저장하지 않음" in logs and not any("자료 없음" in s for s in logs)
    assert out["failed"] is True and px("2027-04") not in st.files and "2027-04" not in st.json[MAN]
    assert px("2027-05") in st.files and out["done"] == 1           # 다음 달로는 넘어간다


@pytest.mark.parametrize("body", [
    envelope([row("20270405")], code="22", msg="TEST01 한도 초과"),
    envelope([row("20270404")]),                                    # 요청한 날(4/5)과 다른 기준일
    envelope([{**row("20270404"), "clpr": "0"}]),                   # 종가 0이라 버릴 줄이어도 기준일이 다르면 실패
    envelope([{**row("20270405"), "basDt": None}]),
    envelope(["TEST01 가짜종목A"]),                                 # 줄이 객체가 아님
    ["TEST01"],
])
def test_bad_responses_mark_run_failed_and_save_nothing(body):
    st = settled_store()
    before = json.dumps(st.json[MAN])
    out, logs = go(portal(special={"20270405": body}), st, date(2027, 4, 9))
    assert out["failed"] is True and out["done"] == 0 and st.files == {} and json.dumps(st.json[MAN]) == before
    assert any(s.startswith("2027-04: 실패(HttpError)") for s in logs) and not any(x in s for s in logs for x in SECRETS)


def test_day_rows_rejects_other_date_with_requested_date_only():
    with pytest.raises(HttpError) as e:
        B.day_rows(portal(special={"20270405": envelope([row("20270404")])}), date(2027, 4, 5), KEY)
    assert "2027-04-05" in str(e.value) and not any(x in str(e.value) for x in SECRETS)
    no_date = {k: v for k, v in row("20270405").items() if k != "basDt"}
    assert len(B.day_rows(portal(special={"20270405": envelope([no_date])}), date(2027, 4, 5), KEY)) == 1    # 기준일 칸이 없으면 요청한 날로 본다


@pytest.mark.parametrize("where", ["fetch", "get_frame", "put_frame", "put_json"])
def test_unexpected_exceptions_stop_run_without_leaking_messages(where):
    boom = AttributeError(f"TEST01 가짜종목A {KEY}")
    st = settled_store(last=date(2027, 2, 1))                       # 지난 달 2027-03이 아직 없다

    def explode(*a, **k):
        raise boom

    f = portal(special={"202703": boom} if where == "fetch" else None)
    if where != "fetch":
        setattr(st, where, explode)
    out, logs = go(f, st, date(2027, 4, 9))
    assert out["failed"] is True and out["done"] == 0
    assert "2027-03: 실패(AttributeError) — 멈춤" in logs
    assert not any(c.startswith("202704") for c in f.calls)         # 원인을 모르니 이번 달도 시도하지 않는다
    assert not any(x in s for s in logs for x in SECRETS)


def test_file_write_failure_in_settling_run_leaves_month_unsettled():
    st = settled_store()
    go(portal(), st, date(2027, 4, 30))
    before, real = snapshot(st, "2027-04"), st.put_frame

    def explode(*a, **k):
        raise OSError("가짜 쓰기 오류")

    st.put_frame = explode
    out, _ = go(portal(), st, date(2027, 5, 13))                    # 확정할 차례의 실행에서 파일 쓰기가 실패한다
    assert out["failed"] is True
    assert_unchanged(st, "2027-04", before)                         # 파일을 못 썼으면 manifest도 확정으로 남지 않는다
    st.put_frame = real
    out, _ = go(portal(), st, date(2027, 5, 14))
    assert out["failed"] is False and dates(st, "2027-04")[-1] == "2027-04-30"
    assert st.json[MAN]["2027-04"]["asked_through"] == "2027-05-13"


def test_manifest_write_failure_is_not_counted_and_is_retried():
    st = settled_store()
    real = st.put_json

    def explode(*a, **k):
        raise OSError("가짜 쓰기 오류")

    st.put_json = explode
    out, _ = go(portal(), st, date(2027, 4, 9))
    assert out["failed"] is True and out["last"] == "2027-03" and "2027-04" not in st.json[MAN]
    st.put_json = real
    out, _ = go(portal(), st, date(2027, 4, 9))
    assert out["failed"] is False and out["last"] == "2027-04" and out["done"] == 1


@pytest.mark.parametrize("limit", [1, 0])
def test_limit_one_or_less_only_takes_current_month(limit):
    st = FakeStore()
    out, _ = go(fake_fetch(), st, date(2020, 3, 4), limit=limit)
    assert (out["done"], out["left"], out["failed"]) == (1, 2, False) and list(st.json[MAN]) == ["2020-03"]


def test_blocked_months_do_not_use_up_the_limit():
    st = settled_store(last=date(2026, 12, 1))
    for ym in ("2027-01", "2027-02"):                               # 저장된 날이 새 응답에서 사라진 달 둘
        st.files[px(ym)] = pd.DataFrame([{**dict.fromkeys(B.COLS), "date": f"{ym}-15", "code": "TEST01"}])
    out, _ = go(portal(empty=["20270115", "20270215"]), st, date(2027, 4, 9), limit=2)
    assert out["failed"] is True and out["done"] == 2 and out["left"] == 2
    assert dates(st, "2027-03")[-1] == "2027-03-31" and dates(st, "2027-04")[-1] == "2027-04-08"
    assert dates(st, "2027-01") == ["2027-01-15"] and dates(st, "2027-02") == ["2027-02-15"]
    assert "2027-01" not in st.json[MAN] and "2027-02" not in st.json[MAN]


def test_past_month_http_error_still_tries_current_month_once():
    bad = {"20270210": envelope([row("20270209")])}
    st, f = settled_store(last=date(2027, 1, 1)), portal(special=bad)
    out, _ = go(f, st, date(2027, 4, 9), limit=5)
    assert out["failed"] is True and out["done"] == 1 and list(st.files) == [px("2027-04")]
    assert not any(c.startswith("202703") for c in f.calls)         # 남은 지난 달은 처리하지 않는다
    assert f.calls.count("20270401") == 1
    st, f = settled_store(last=date(2027, 1, 1)), portal(special={**bad, "20270401": envelope([], code="22")})
    out, _ = go(f, st, date(2027, 4, 9), limit=5)
    assert out["failed"] is True and out["done"] == 0 and st.files == {} and "2027-04" not in st.json[MAN]


@pytest.mark.parametrize("value", [RuntimeError(f"TEST01 {KEY}"), None, [], ["TEST01"], "TEST01", 0])
def test_unreadable_manifest_fails_without_overwriting_it(value):
    class Broken(FakeStore):
        writes = 0

        def get_json(self, name, default=None):
            if isinstance(value, Exception):
                raise value
            return value

        def put_json(self, name, obj):
            self.writes += 1

    st, f = Broken(), portal()
    out, logs = go(f, st, date(2027, 4, 9))
    assert out == {**B.summarize({}), "failed": True, "done": 0, "left": 0}
    assert st.writes == 0 and st.files == {} and f.calls == []
    why = "RuntimeError" if isinstance(value, Exception) else "dict 아님"
    assert logs == [f"시세 목록 읽기 실패({why})"]


def test_summarize_skips_unreadable_entries():
    good = {"rows": 10, "days": 2, "codes": 5}
    s = B.summarize({"2027-01": 1, "2027-02": good, "2027-03": {"rows": 1}, "2027-04": {**good, "rows": None}, "2027-05": {**good, "days": float("nan")},
                     "2027-06": {**good, "codes": "5"}, "2027-07": {**good, "rows": 10 ** 400}, "2027-08": None})
    assert (s["months"], s["first"], s["last"], s["days"], s["rows"]) == (2, "2027-02", "2027-07", 4, 10 ** 400 + 10)
    assert B.summarize({"2027-01": None})["months"] == 0 and B.summarize({})["first"] is None


def paged(second):
    """하루가 두 쪽(한 쪽 2줄, 모두 3줄)인 가짜 포털. 둘째 쪽 응답만 갈아 끼운다."""
    def fetch(url, params=None, headers=None):
        d = params["basDt"]
        if params["pageNo"] == 1:
            return Response(200, json.dumps(envelope([row(d), row(d, "TEST02")], total=3)))
        return Response(200, json.dumps(second(d)))
    return fetch


def test_day_rows_collects_all_pages():
    rows = B.day_rows(paged(lambda d: envelope([row(d, "TEST03")], total=3)), date(2027, 4, 5), KEY, page_size=2)
    assert [r["code"] for r in rows] == ["TEST01", "TEST02", "TEST03"]


@pytest.mark.parametrize("second", [
    lambda d: envelope([], code="03"),
    lambda d: envelope([], total=0),
    lambda d: envelope([row(d, "TEST03"), row(d, "TEST04")], total=4),
])
def test_second_page_problem_fails_the_day_and_the_month(second, monkeypatch):
    with pytest.raises(HttpError):
        B.day_rows(paged(second), date(2027, 4, 5), KEY, page_size=2)
    real = B.day_rows
    monkeypatch.setattr(B, "day_rows", lambda fetch, d, key: real(fetch, d, key, page_size=2))
    st = settled_store()
    out, _ = go(paged(second), st, date(2027, 4, 9))
    assert out["failed"] is True and st.files == {} and "2027-04" not in st.json[MAN]


def test_settled_month_warns_about_missing_sessions_by_count_only():
    st = settled_store()
    out, logs = go(portal(empty=["20270406", "20270407"]), st, date(2027, 5, 11))      # 어제 = 월말 + 10일
    warn = [s for s in logs if "경고" in s]
    assert len(warn) == 1 and warn[0].startswith("2027-04:") and " 2일" in warn[0] and out["failed"] is False
    _, logs = go(portal(empty=["20270406"]), settled_store(), date(2027, 5, 10))        # 확정 전(어제 = 월말 + 9일)이면 경고하지 않는다
    assert not any("경고" in s for s in logs)
    st = FakeStore()
    out, logs = go(portal(empty=["20200106"]), st, date(2020, 3, 4))                    # 달력 지원 범위(2024~2027) 밖은 건너뛴다
    assert out["failed"] is False and "2020-01" in st.json[MAN] and not any("경고" in s for s in logs)


class FixedDate(date):
    @classmethod
    def today(cls):
        return cls(2027, 4, 9)


def run_main(monkeypatch, store, fetch, hook=True, key=KEY, configured=True):
    """main을 가짜 포털·보관소로 돌린다 → (종료 코드, ledger_hook 호출 수)."""
    hooks = []
    monkeypatch.setattr(B, "date", FixedDate)
    monkeypatch.setattr(B, "requests_fetch", lambda: fetch)
    monkeypatch.setattr(B, "R2", lambda: store)
    monkeypatch.setattr(B, "configured", lambda: configured)
    monkeypatch.setattr(B, "ledger_hook", lambda st: hooks.append(st) or hook)
    monkeypatch.setattr("sys.argv", ["backfill", "--months", "2"])
    if key is None:
        monkeypatch.delenv("DATA_GO_KR_KEY", raising=False)
    else:
        monkeypatch.setenv("DATA_GO_KR_KEY", key)
    return B.main(), len(hooks)


@pytest.mark.parametrize("special,hook,key,expected", [
    (None, True, KEY, (0, 1)),
    ({"202704": envelope([], code="22")}, True, KEY, (1, 1)),                 # 시세 실패: 장부는 그래도 부른다
    ({"202704": TypeError(f"TEST01 {KEY}")}, True, KEY, (1, 1)),
    (None, False, KEY, (1, 1)),                                               # 장부 실패
    (None, True, None, (0, 1)),                                               # 포털 키만 없음: 시세만 건너뛰고 장부는 부른다
], ids=["ok", "http-error", "type-error", "ledger-fail", "no-key"])
def test_main_exit_codes(monkeypatch, capsys, special, hook, key, expected):
    assert run_main(monkeypatch, settled_store(), portal(special=special), hook, key) == expected
    printed = capsys.readouterr()
    assert not any(x in printed.out + printed.err for x in SECRETS)


def spy_run(monkeypatch):
    calls = []
    monkeypatch.setattr(B, "run", lambda *a, **k: calls.append(a) or {"failed": False})
    return calls


@pytest.mark.parametrize("key", [KEY, None], ids=["portal-key", "no-key"])
def test_main_without_r2_keys_fails(monkeypatch, capsys, key):
    runs = spy_run(monkeypatch)
    monkeypatch.setenv("R2_ACCESS_KEY_ID", "FAKE-R2-0001")                    # 네 이름 중 하나만 있어도 '없음'이고 값은 찍지 않는다
    assert run_main(monkeypatch, settled_store(), portal(), key=key, configured=False) == (1, 0) and runs == []
    printed = capsys.readouterr()
    assert printed.out == "R2 키 없음 → 장부를 적지 못함\n"
    assert not any(x in printed.out + printed.err for x in (*SECRETS, "FAKE-R2-0001"))


@pytest.mark.parametrize("key", [None, ""], ids=["unset", "empty"])
@pytest.mark.parametrize("hook,code", [(True, 0), (False, 1)])
def test_main_without_portal_key_still_checks_ledger(monkeypatch, capsys, hook, code, key):
    runs, fetch = spy_run(monkeypatch), portal()
    monkeypatch.setenv("R2_ACCESS_KEY_ID", "FAKE-R2-0001")
    assert run_main(monkeypatch, settled_store(), fetch, hook, key) == (code, 1) and runs == [] and fetch.calls == []
    printed = capsys.readouterr()
    assert printed.out == "DATA_GO_KR_KEY 없음 → 시세 받기 건너뜀\n"
    assert not any(x in printed.out + printed.err for x in (*SECRETS, "FAKE-R2-0001"))


def test_main_calls_ledger_hook_even_when_manifest_has_broken_entries(monkeypatch):
    st = settled_store()
    st.json[MAN].update({"2026-12": 7, "2027-01": {"rows": 1}, "2027-02": None})
    assert run_main(monkeypatch, st, portal(special={"20": envelope([], code="22")})) == (1, 1)
    assert st.json[MAN]["2026-12"] == 7 and st.files == {}


def test_ledger_hook_reports_success_and_failure(monkeypatch):
    from quant.kr import ledger
    logs = []
    assert B.ledger_hook(FakeStore(), log=logs.append) is True                # 시작 전이면 적지 않고 성공

    def explode(*a, **k):
        raise RuntimeError("TEST01 비밀")
    monkeypatch.setattr(ledger, "record_due", explode)
    assert B.ledger_hook(FakeStore(), log=logs.append) is False
    assert logs[-1] == "장부: 실패(RuntimeError) — 다음 실행에서 다시 시도"


@pytest.mark.parametrize("today,ok", [((2027, 1, 20), True), ((2027, 1, 21), False)])          # 2026-12 월말 + 20일 / + 21일
def test_ledger_hook_fails_when_a_month_is_overdue(monkeypatch, today, ok):
    from quant.kr import ledger

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(*today, 9, tzinfo=tz)

    monkeypatch.setattr(ledger, "datetime", Clock)
    st, logs = FakeStore(), []
    st.json[f"{ledger.ROOT}/start.json"] = {"start_month": "2026-12"}
    st.json[MAN] = {"2026-12": {"rows": 1}}
    assert B.ledger_hook(st, log=logs.append) is ok
    waiting, late = "장부: 2026-12 — 다음 달 시세가 아직 없다", "장부: 2026-12 — 월말에서 20일이 넘도록 못 적음"
    assert logs == ([waiting] if ok else [waiting, late])


def test_ledger_hook_overdue_error_logs_type_only(monkeypatch):
    from quant.kr import ledger

    def explode(*a, **k):
        raise KeyError(f"TEST01 가짜종목A {KEY}")
    logs, due = [], []
    monkeypatch.setattr(ledger, "record_due", lambda *a, **k: due.append(1))
    monkeypatch.setattr(ledger, "overdue", explode)
    assert B.ledger_hook(FakeStore(), log=logs.append) is False
    assert due == [1] and logs == ["장부: 실패(KeyError) — 다음 실행에서 다시 시도"]


def test_logs_never_contain_codes_names_or_key():
    secret, logs = f"TEST01 가짜종목A {KEY}", []
    cases = [(portal(), date(2027, 4, 30)),
             (portal(empty=["20270406"]), date(2027, 5, 3)),                                                             # 덮어쓰기 보호
             (portal(empty=["202705"]), date(2027, 5, 12)),
             (portal(special={"202705": envelope([row("20270503")], code=secret, msg=secret)}), date(2027, 5, 13)),
             (portal(special={"202705": envelope([{**row("20270503"), "basDt": secret}])}), date(2027, 5, 13)),
             (portal(special={"202705": KeyError(secret)}), date(2027, 5, 13))]
    st = settled_store()
    for f, today in cases:
        logs += go(f, st, today)[1]
    assert any("KeyError" in s for s in logs) and any("HttpError" in s for s in logs) and any("덮어쓰지 않음" in s for s in logs)
    assert any("자료 없음" in s for s in logs) and any("거래일" in s for s in logs)
    assert not any(x in s for s in logs for x in SECRETS)


# ------------------------------------------------------------------ 한국 재무·개황 오류를 저장하지 않고 종료 코드로 (run #666 Step 4)
def _company_fetch(status_by_corp):
    def fetch(url, params=None, headers=None):
        st = status_by_corp.get(params["corp_code"], "000")
        body = {"status": st, "message": "가짜 message 문구"}
        if st == "000":
            body.update({"induty_code": "26110", "corp_cls": "Y", "acc_mt": "12"})
        return Response(200, json.dumps(body))
    return fetch


@pytest.mark.parametrize("status", ["020", "010", "800", None])
def test_company_status_cases(status):
    from quant.kr import fund_backfill as FB
    ok = FB.company(_company_fetch({}), "가짜키", "00000001")
    assert ok["induty_code"] == "26110" and ok["corp_cls"] == "Y"
    assert FB.company(_company_fetch({"00000001": "013"}), "가짜키", "00000001") is None
    if status is None:
        def f(url, params=None, headers=None):
            return Response(200, json.dumps({"message": "가짜 message 문구"}))
    else:
        f = _company_fetch({"00000001": status})
    with pytest.raises(HttpError) as e:
        FB.company(f, "가짜키", "00000001")
    assert "가짜 message 문구" not in str(e.value) and str(e.value).startswith("opendart: status")


def test_blank_profile_and_with_sector_ignores_nan():
    from quant.kr import fund_backfill as FB
    nan = float("nan")
    assert FB.blank_profile({"induty_code": None, "corp_cls": nan, "acc_mt": ""})
    assert FB.blank_profile({"induty_code": nan, "corp_cls": None, "acc_mt": None})
    assert not FB.blank_profile({"induty_code": None, "corp_cls": "Y", "acc_mt": None})
    assert not FB.blank_profile({"induty_code": "", "corp_cls": None, "acc_mt": "12"})
    assert not FB.blank_profile({"induty_code": "26110", "corp_cls": None, "acc_mt": None})
    st = FakeStore()
    st.files["kr/corp.parquet"] = pd.DataFrame([{"code": "TEST01", "corp_code": "00000001", "induty_code": nan, "corp_cls": "Y", "acc_mt": "12"}],
                                               columns=FB.CORP_COLS)
    r = FB.corp_table(_company_fetch({}), st, "가짜키", {"TEST01": "00000001"}, limit=0, log=lambda s: None, sleep=lambda s: None)
    assert r["with_sector"] == 0                                         # NaN은 '업종 코드 있음'이 아니다


def test_corp_table_all_fail_stops_and_nothing_saved():
    from quant.kr import fund_backfill as FB
    st = FakeStore()
    codes = {"TEST01": "00000001", "TEST02": "00000002"}
    r = FB.corp_table(_company_fetch({"00000001": "020", "00000002": "020"}), st, "가짜키", codes, limit=5, log=lambda s: None, sleep=lambda s: None)
    assert r["stopped"] is True and r["done"] == 0 and "kr/corp.parquet" not in st.files


def test_corp_table_partial_failure_not_stopped():
    from quant.kr import fund_backfill as FB
    st = FakeStore()
    codes = {"TEST01": "00000001", "TEST02": "00000002"}
    r = FB.corp_table(_company_fetch({"00000002": "020"}), st, "가짜키", codes, limit=5, log=lambda s: None, sleep=lambda s: None)
    assert r["stopped"] is False and r["done"] == 1 and r["left"] == 1
    assert list(st.files["kr/corp.parquet"]["code"]) == ["TEST01"]       # 실패한 회사는 줄이 없다
    r2 = FB.corp_table(_company_fetch({}), st, "가짜키", codes, limit=5, log=lambda s: None, sleep=lambda s: None)
    assert r2["done"] == 1 and r2["left"] == 0 and len(st.files["kr/corp.parquet"]) == 2   # 다음 실행이 다시 묻는다


def test_corp_table_ten_failures_stop():
    from quant.kr import fund_backfill as FB
    st = FakeStore()
    codes = {f"TEST{i:02d}": f"{i:08d}" for i in range(1, 14)}
    bad = {v: "020" for v in codes.values() if v != "00000001"}
    logs = []
    r = FB.corp_table(_company_fetch(bad), st, "가짜키", codes, limit=20, log=logs.append, sleep=lambda s: None)
    assert r["stopped"] is True and r["done"] == 1                        # 성공이 있어도 실패 10번이면 멈춤
    assert sum("멈춤" in s for s in logs) == 1


def test_corp_table_requeries_blank_rows_new_first():
    from quant.kr import fund_backfill as FB
    nan = float("nan")
    codes = {"TEST01": "00000001", "TEST02": "00000002", "TEST03": "00000003"}
    asked = []

    def fetch(url, params=None, headers=None):
        asked.append(params["corp_code"])
        return _company_fetch({"00000002": "013"})(url, params, headers)
    st, logs = FakeStore(), []
    st.files["kr/corp.parquet"] = pd.DataFrame([
        {"code": "TEST01", "corp_code": "00000001", "induty_code": None, "corp_cls": None, "acc_mt": None},
        {"code": "TEST02", "corp_code": "00000002", "induty_code": nan, "corp_cls": nan, "acc_mt": nan}], columns=FB.CORP_COLS)
    r = FB.corp_table(fetch, st, "가짜키", codes, limit=1, log=logs.append, sleep=lambda s: None)
    assert asked == ["00000003"] and r["requeried"] == 0                  # limit=1이면 새 회사가 빈 줄보다 먼저
    asked.clear()
    r = FB.corp_table(fetch, st, "가짜키", codes, limit=5, log=logs.append, sleep=lambda s: None)
    assert asked == ["00000001", "00000002"] and r["requeried"] == 2 and r["still_blank"] == 1 and r["stopped"] is False
    df = st.files["kr/corp.parquet"].set_index("code")
    assert df.loc["TEST01", "induty_code"] == "26110" and FB.blank_profile(df.loc["TEST02"].to_dict())
    assert any("빈 줄 다시 물음 2곳 · 채워짐 1곳 · 여전히 빔 1곳" in s for s in logs)
    assert not any(c in s for s in logs for c in ("TEST01", "TEST02", "TEST03"))      # 종목 코드는 로그에 없다


def test_corp_table_requery_http_error_keeps_old_row():
    from quant.kr import fund_backfill as FB
    st = FakeStore()
    st.files["kr/corp.parquet"] = pd.DataFrame([
        {"code": "TEST01", "corp_code": "00000001", "induty_code": None, "corp_cls": None, "acc_mt": None},
        {"code": "TEST02", "corp_code": "00000002", "induty_code": "26110", "corp_cls": "Y", "acc_mt": "12"}], columns=FB.CORP_COLS)
    r = FB.corp_table(_company_fetch({"00000001": "020"}), st, "가짜키", {"TEST01": "00000001", "TEST02": "00000002"}, limit=5,
                      log=lambda s: None, sleep=lambda s: None)
    assert r["stopped"] is True and r["total"] == 2
    assert r["requeried"] == 1 and r["still_blank"] == 1                  # 물었으나 실패한 빈 줄도 센다
    assert sorted(st.files["kr/corp.parquet"]["code"]) == ["TEST01", "TEST02"]


def test_corp_table_requery_mixed_failure_counts():
    from quant.kr import fund_backfill as FB
    st, logs = FakeStore(), []
    blank = {"induty_code": None, "corp_cls": None, "acc_mt": None}
    st.files["kr/corp.parquet"] = pd.DataFrame([{"code": f"TEST0{i}", "corp_code": f"0000000{i}", **blank} for i in (1, 2, 3)], columns=FB.CORP_COLS)
    codes = {f"TEST0{i}": f"0000000{i}" for i in (1, 2, 3)}
    r = FB.corp_table(_company_fetch({"00000001": "020", "00000002": "020"}), st, "가짜키", codes, limit=5, log=logs.append, sleep=lambda s: None)
    assert (r["requeried"], r["still_blank"], r["stopped"]) == (3, 2, False)
    assert any("빈 줄 다시 물음 3곳 · 채워짐 1곳 · 여전히 빔 2곳" in s for s in logs)


def test_corp_table_requery_000_but_blank_counts_still_blank():
    from quant.kr import fund_backfill as FB
    st, logs = FakeStore(), []
    blank = {"induty_code": None, "corp_cls": None, "acc_mt": None}
    st.files["kr/corp.parquet"] = pd.DataFrame([{"code": f"TEST0{i}", "corp_code": f"0000000{i}", **blank} for i in (1, 2, 3)], columns=FB.CORP_COLS)
    codes = {f"TEST0{i}": f"0000000{i}" for i in (1, 2, 3)}

    def fetch(url, params=None, headers=None):
        if params["corp_code"] == "00000003":
            return _company_fetch({})(url, params, headers)
        return Response(200, json.dumps({"status": "000", "induty_code": "", "corp_cls": " "}))     # 000이지만 세 칸이 빔
    r = FB.corp_table(fetch, st, "가짜키", codes, limit=5, log=logs.append, sleep=lambda s: None)
    assert (r["requeried"], r["still_blank"]) == (3, 2)
    assert any("빈 줄 다시 물음 3곳 · 채워짐 1곳 · 여전히 빔 2곳" in s for s in logs)
    assert sum(FB.blank_profile(x) for x in st.files["kr/corp.parquet"].to_dict("records")) == 2


def test_corp_table_blank_retry_rotates_past_permanent_013():
    from quant.kr import fund_backfill as FB
    st = FakeStore()
    blank = {"induty_code": None, "corp_cls": None, "acc_mt": None}
    st.files["kr/corp.parquet"] = pd.DataFrame([{"code": f"TEST0{i}", "corp_code": f"0000000{i}", **blank} for i in (1, 2, 3)], columns=FB.CORP_COLS)
    codes = {f"TEST0{i}": f"0000000{i}" for i in (1, 2, 3)}
    asked = []

    def fetch(url, params=None, headers=None):
        asked.append(params["corp_code"])
        return _company_fetch({"00000001": "013"})(url, params, headers)
    for _ in range(4):
        FB.corp_table(fetch, st, "가짜키", codes, limit=1, log=lambda s: None, sleep=lambda s: None)
    assert asked == ["00000001", "00000002", "00000003", "00000001"]      # 앞이 계속 013이어도 뒤 빈 줄이 채워진다
    df = st.files["kr/corp.parquet"].set_index("code")
    assert df.loc["TEST02", "induty_code"] == "26110" and df.loc["TEST03", "induty_code"] == "26110" and FB.blank_profile(df.loc["TEST01"].to_dict())


def _fund_fetch(fail_year=None):
    def fetch(url, params=None, headers=None):
        if fail_year and params["bsns_year"] == str(fail_year):
            return Response(200, json.dumps({"status": "020", "message": "가짜 message 문구"}))
        return Response(200, json.dumps({"status": "013", "message": "가짜 message 문구"}))     # 실제 API는 자료가 없으면 013을 준다
    return fetch


def test_fund_files_stopped_on_http_error():
    from quant.kr import fund_backfill as FB
    st = FakeStore()
    out = FB.fund_files(_fund_fetch(fail_year=2020), st, "가짜키", ["00000001"], date(2020, 6, 1), limit=100, years=[2019, 2020],
                        log=lambda s: None, sleep=lambda s: None)
    assert out["stopped"] is True and "kr/fund/manifest-2020.json" not in st.json
    assert len(st.json["kr/fund/manifest-2019.json"]) == 4
    assert FB.mark_refreshed(st, out, date(2020, 6, 1), 0, refresh=True) == [] and not any(k.startswith("kr/fund/refreshed-") for k in st.json)


def test_fund_files_limit_left_not_stopped():
    from quant.kr import fund_backfill as FB
    out = FB.fund_files(_fund_fetch(), FakeStore(), "가짜키", ["00000001"], date(2020, 6, 1), limit=2, years=[2019],
                        log=lambda s: None, sleep=lambda s: None)
    assert out["done"] == 2 and out["left"] == 2 and out["stopped"] is False


def _run_main(monkeypatch, argv, *, files=None, corp=None, xbrl=None, prelim=None, probe=None, key=True):
    from quant.kr import fund_backfill as FB, fund_old, fund_xbrl, events
    monkeypatch.setattr("sys.argv", ["fund_backfill"] + argv)
    monkeypatch.setattr(FB, "requests_fetch", lambda: None)
    monkeypatch.setattr(FB, "R2", lambda: FakeStore())
    monkeypatch.setattr(FB, "configured", lambda: True)
    monkeypatch.setattr(FB.D, "corp_codes", lambda fetch, k: {"TEST01": "00000001"})
    monkeypatch.delenv("GITHUB_WORKFLOW", raising=False)
    if key:
        monkeypatch.setenv("OPENDART_KEY", "가짜키")
    else:
        monkeypatch.delenv("OPENDART_KEY", raising=False)
    calls = []
    monkeypatch.setattr(FB, "fund_files", lambda *a, **k: calls.append("files") or files)
    monkeypatch.setattr(FB, "corp_table", lambda *a, **k: calls.append("corp") or corp)
    monkeypatch.setattr(fund_old, "listed_by_month", lambda *a, **k: ({}, {}))
    monkeypatch.setattr(fund_old, "sectors", lambda s: {})
    monkeypatch.setattr(fund_old, "alive_codes", lambda s: set())
    monkeypatch.setattr(fund_old, "alive_corps", lambda *a, **k: set())
    monkeypatch.setattr(fund_xbrl, "universe", lambda *a, **k: set())
    monkeypatch.setattr(fund_xbrl, "build_year", lambda *a, **k: xbrl)
    monkeypatch.setattr(events, "prelim_targets", lambda *a, **k: [])
    monkeypatch.setattr(events, "fetch_prelim", lambda *a, **k: prelim)
    monkeypatch.setattr(fund_old, "probe", lambda *a, **k: probe)
    return FB.main(), calls


def test_fund_main_exit_codes(monkeypatch):
    ok = {"done": 1, "left": 0, "files": 1, "stopped": False}
    cok = {"done": 1, "stopped": False}
    api = ["--reports", "3", "--companies", "5"]
    assert _run_main(monkeypatch, api, files=ok, corp=cok) == (0, ["files", "corp"])
    assert _run_main(monkeypatch, api, files=dict(ok, stopped=True), corp=cok) == (1, ["files", "corp"])   # 재무가 멈춰도 개황은 시도
    assert _run_main(monkeypatch, api, files=ok, corp=dict(cok, stopped=True))[0] == 1
    assert _run_main(monkeypatch, api, files=ok, corp=cok, key=False) == (0, [])                          # 키 없음 건너뜀
    x = ["--year", "2012", "--reports", "1"]
    base = {"멈춤": None, "이번에 끝낸 보고서": 3, "남은 보고서(사실 포함)": 5, "호출": 5}
    assert _run_main(monkeypatch, x, xbrl=dict(base, 멈춤="020"))[0] == 1
    assert _run_main(monkeypatch, x, xbrl=dict(base, **{"이번에 끝낸 보고서": 0}))[0] == 1                 # 전부 연결 실패
    assert _run_main(monkeypatch, x, xbrl=dict(base, 멈춤="호출 한도(이번 실행)"))[0] == 0
    assert _run_main(monkeypatch, x, xbrl=base)[0] == 0
    assert _run_main(monkeypatch, x, xbrl=dict(base, **{"이번에 끝낸 보고서": 0, "남은 보고서(사실 포함)": 0}))[0] == 0
    assert _run_main(monkeypatch, x, xbrl=dict(base, **{"이번에 끝낸 보고서": 0, "호출": 0}))[0] == 0
    p = ["--year", "2017", "--reports", "0", "--companies", "0"]
    pb = {"멈춤": None, "실패(다음에 다시)": 0}
    assert _run_main(monkeypatch, p, prelim=dict(pb, 멈춤="020"))[0] == 1
    assert _run_main(monkeypatch, p, prelim=dict(pb, **{"실패(다음에 다시)": 2}))[0] == 1
    assert _run_main(monkeypatch, p, prelim=pb)[0] == 0
    q = ["--year", "2012", "--reports", "0", "--companies", "0"]
    assert _run_main(monkeypatch, q, probe={"멈춤": "020", "응답 상태": {}})[0] == 1
    assert _run_main(monkeypatch, q, probe={"멈춤": None, "응답 상태": {"000": 4, "연결 실패": 1}})[0] == 1
    assert _run_main(monkeypatch, q, probe={"멈춤": None, "응답 상태": {"000": 4, "013": 2}})[0] == 0


# ------------------------------------------------------------------ 재무 응답 모양 이상은 파일을 저장하지 않고 멈춘다 (run #686 Step 2)
def _good_item(code="TEST01", name="매출액"):
    return {"stock_code": code, "account_nm": name, "fs_div": "CFS", "thstrm_dt": "2019.01.01 ~ 2019.03.31", "thstrm_amount": "1,000",
            "rcept_no": "20190515000001"}


def _batched_fetch(per_batch):
    """묶음 번호(0부터, 같은 보고서 안 호출 순서)마다 per_batch(번호, 보고서) -> 응답 본문. 보고서가 바뀌면 번호가 다시 0부터."""
    state = {"n": 0, "reprt": None}

    def fetch(url, params=None, headers=None):
        if params["reprt_code"] != state["reprt"]:
            state["reprt"], state["n"] = params["reprt_code"], 0
        body = per_batch(state["n"], params["reprt_code"])
        state["n"] += 1
        return Response(200, json.dumps(body))
    return fetch


def test_fund_files_second_batch_bad_shape_keeps_files():
    from quant.kr import fund_backfill as FB
    st = FakeStore()
    old = pd.DataFrame([{"code": "TEST01", "value": 1.0}])
    st.files["kr/fund/2019Q1.parquet"] = old.copy()
    corps = [f"{i:08d}" for i in range(1, 151)]                                   # 100곳 + 50곳 두 묶음
    f = _batched_fetch(lambda n, r: {"status": "000", "list": [_good_item()]} if n == 0 else {"status": "000"})
    out = FB.fund_files(f, st, "가짜키", corps, date(2019, 6, 1), limit=4, years=[2019], log=lambda s: None, sleep=lambda s: None)
    assert out["stopped"] is True and out["done"] == 0
    pd.testing.assert_frame_equal(st.files["kr/fund/2019Q1.parquet"], old)        # 미리 넣어 둔 파일 그대로
    assert "kr/fund/manifest-2019.json" not in st.json


def _fund_run(per_batch, ncorps, logs=None):
    from quant.kr import fund_backfill as FB
    st = FakeStore()
    out = FB.fund_files(_batched_fetch(per_batch), st, "가짜키", [f"{i:08d}" for i in range(1, ncorps + 1)], date(2019, 6, 1), limit=4, years=[2019],
                        log=(logs.append if logs is not None else (lambda s: None)), sleep=lambda s: None)
    return FB, st, out


def test_fund_files_zero_rows_rules():
    unknown = {"status": "000", "list": [_good_item(name="모르는 계정 이름")]}
    # 모든 묶음에 항목이 있는데 계정 이름이 모두 모르는 이름 → 읽은 줄 0: 멈춤, 저장 없음, 갱신 표시 없음
    logs = []
    FB, st, out = _fund_run(lambda n, r: unknown, 150, logs)
    assert out["stopped"] is True and out["done"] == 0 and out["left"] != 0
    assert "kr/fund/2019Q1.parquet" not in st.files and "kr/fund/manifest-2019.json" not in st.json
    assert FB.mark_refreshed(st, out, date(2019, 6, 1), 0, refresh=True) == [] and not any(k.startswith("kr/fund/refreshed-") for k in st.json)
    assert logs == ["2019Q1: 읽은 줄 0 — 멈춤, 다시 실행하면 이어서 한다"]                  # 이름과 '읽은 줄 0'만
    # 한 묶음만 읽은 줄 0이어도 같은 파일의 다른 묶음에서 줄이 읽히면 정상(어느 쪽 묶음이든)
    for bad in (0, 1):
        good = {"status": "000", "list": [_good_item()]}
        _, st, out = _fund_run(lambda n, r, bad=bad: unknown if n == bad else good, 101)
        assert out["stopped"] is False and out["done"] == 4 and st.json["kr/fund/manifest-2019.json"]["2019Q1"]["rows"] == 1
        assert "kr/fund/2019Q1.parquet" in st.files
    # 모든 묶음이 013이면 항목 0개 → 줄 0 정상
    _, st, out = _fund_run(lambda n, r: {"status": "013"}, 150)
    assert out["stopped"] is False and out["done"] == 4 and out["left"] == 0
    assert st.json["kr/fund/manifest-2019.json"]["2019Q1"] == {"rows": 0, "codes": 0} and "kr/fund/2019Q1.parquet" not in st.files


@pytest.mark.parametrize("zero_first", [True, False])
def test_fund_files_items_summed_across_batches(zero_first):
    unknown = {"status": "000", "list": [_good_item(name="모르는 계정 이름")]}
    none = {"status": "013"}
    FB, st, out = _fund_run(lambda n, r: (unknown if n == 0 else none) if zero_first else (none if n == 0 else unknown), 150)
    assert out["stopped"] is True and out["done"] == 0 and out["left"] != 0
    assert not st.files and "kr/fund/manifest-2019.json" not in st.json
    assert FB.mark_refreshed(st, out, date(2019, 6, 1), 0, refresh=True) == [] and not any(k.startswith("kr/fund/refreshed-") for k in st.json)


def test_fund_files_http_error_stops_before_later_reports():
    from quant.kr import fund_backfill as FB
    st, asked = FakeStore(), []

    def fetch(url, params=None, headers=None):
        asked.append(params["reprt_code"])
        if params["reprt_code"] == "11013":
            return Response(200, json.dumps({"status": "020"}))
        return Response(200, json.dumps({"status": "000", "list": [_good_item()]}))
    out = FB.fund_files(fetch, st, "가짜키", ["00000001"], date(2019, 6, 1), limit=4, years=[2019], log=lambda s: None, sleep=lambda s: None)
    assert out["stopped"] is True and out["done"] == 0 and asked == ["11013"]
    assert not st.files and "kr/fund/manifest-2019.json" not in st.json


def test_fund_backfill_main_zero_listed_writes_nothing(monkeypatch):
    import io
    import zipfile
    from quant.kr import fund_backfill as FB
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("CORPCODE.xml", "<result><list><corp_code>00000002</corp_code><stock_code> </stock_code></list></result>")
    st = FakeStore()

    def fetch(url, params=None, headers=None):
        assert url.endswith("corpCode.xml")                                         # 회사 코드 뒤로는 아무것도 묻지 않는다
        return Response(200, "", b.getvalue())
    monkeypatch.setattr("sys.argv", ["fund_backfill", "--reports", "3", "--companies", "5"])
    monkeypatch.setattr(FB, "requests_fetch", lambda: fetch)
    monkeypatch.setattr(FB, "R2", lambda: st)
    monkeypatch.setattr(FB, "configured", lambda: True)
    monkeypatch.delenv("GITHUB_WORKFLOW", raising=False)
    monkeypatch.setenv("OPENDART_KEY", "가짜키")
    with pytest.raises(HttpError):
        FB.main()
    assert not st.files and not st.json                                              # 갱신 표시·manifest 하나도 없음


@pytest.mark.parametrize("fund_stop,corp_stop,want", [(False, False, 0), (True, False, 1), (False, True, 1), (True, True, 1)])
def test_fund_backfill_main_exit_code_matches_stopped(monkeypatch, fund_stop, corp_stop, want):
    """kr-fund-backfill.yml은 `python … | tee`를 set -o pipefail로 돌린다 — 단계 색은 main의 종료 코드다.
    재무나 개황이 멈췄을(stopped) 때만 1이고, 다 끝냈거나 몫을 다 쓴 정상 실행은 0이라 주간 실행이 괜히 빨개지지 않는다."""
    from quant.kr import fund_backfill as FB
    st, corp_args = FakeStore(), []
    monkeypatch.setattr("sys.argv", ["fund_backfill", "--reports", "3", "--companies", "5", "--year", "2024", "--shard", "1/6"])
    monkeypatch.setattr(FB, "requests_fetch", lambda: None)
    monkeypatch.setattr(FB, "R2", lambda: st)
    monkeypatch.setattr(FB, "configured", lambda: True)
    monkeypatch.setattr(FB.D, "corp_codes", lambda fetch, key: {"000001": "00000001"})
    monkeypatch.setattr(FB, "fund_files", lambda *a, **k: {"done": 1, "left": 1, "stopped": fund_stop})
    monkeypatch.setattr(FB, "corp_table", lambda *a, **k: corp_args.append(k["shard"]) or {"done": 1, "stopped": corp_stop})
    monkeypatch.setenv("GITHUB_WORKFLOW", "kr-fund-backfill")
    monkeypatch.setenv("OPENDART_KEY", "가짜키")
    assert FB.main() == want
    assert corp_args == [(1, 6)]                                                     # 재무가 멈춰도 개황은 시도한다


# ------------------------------------------------------------------ 모자란 응답은 저장된 파일을 덮지 않고 갱신 표시도 남기지 않는다 (run #732 Step 1)
ACCTS5 = ("매출액", "영업이익", "당기순이익", "자본총계", "자산총계")
CORPS = [f"{i:08d}" for i in range(1, 102)]                      # 100곳 + 1곳 두 묶음
_ALL = set(range(1, 11))


def _corp(k):
    return f"{k:08d}" if k <= 9 else f"{101:08d}"                  # 가짜 TEST01~09는 첫 묶음, TEST10은 두 번째 묶음


CODES = {f"TEST{k:02d}": _corp(k) for k in _ALL}


def _items(ks, accts, reprt="11013", amount="1,000", cum=True, quarter=True):
    out = []
    for k in sorted(ks):
        for a in accts:
            it = _good_item(f"TEST{k:02d}", a)
            it["thstrm_amount"] = (amount.get(k, "1,000") if isinstance(amount, dict) else amount) if quarter else ""
            if reprt == "11014":
                it["thstrm_dt"] = "2019.07.01 ~ 2019.09.30"
                if cum:
                    it["thstrm_add_amount"] = "3,000"
            out.append(it)
    return out


def _serve(ks, accts=("매출액",), only=("11013",), drop=(), asked=None, **kw):
    def fetch(url, params=None, headers=None):
        if asked is not None:
            asked.append(params["reprt_code"])
        want = set(params["corp_code"].split(","))
        items = []
        if params["reprt_code"] in only:
            items = [it for it in _items([k for k in ks if _corp(k) in want], accts, params["reprt_code"], **kw)
                     if (int(it["stock_code"][4:]), it["account_nm"]) not in drop]
        return Response(200, json.dumps({"status": "000", "list": items} if items else {"status": "013"}))
    return fetch


def _seed(ks, accts=("매출액",), reprt="11013"):
    from quant.ingest import dart as D
    st = FakeStore()
    df = pd.DataFrame(D.to_rows(_items(ks, accts, reprt), reprt, 2019))
    name = "2019" + D.REPORTS[reprt][0]
    st.files[f"kr/fund/{name}.parquet"] = df.copy()
    st.json["kr/fund/manifest-2019.json"] = {name: {"rows": len(df), "codes": int(df["code"].nunique())}}
    return st, df, name


def _fund(st, fetch, limit=1, codes=CODES, logs=None):
    from quant.kr import fund_backfill as FB
    return FB.fund_files(fetch, st, "가짜키", CORPS, date(2019, 6, 1), limit=limit, years=[2019], refresh=True, codes=codes,
                         log=(logs.append if logs is not None else (lambda s: None)), sleep=lambda s: None)


def _assert_blocked(st, df, name, out, man=None):
    from quant.kr import fund_backfill as FB
    pd.testing.assert_frame_equal(st.files[f"kr/fund/{name}.parquet"], df)
    if man is not None:
        assert st.json["kr/fund/manifest-2019.json"][name] == man
    assert out["stopped"] is True and out["left"] >= 1
    assert FB.mark_refreshed(st, out, date(2019, 6, 1), 0, refresh=True) == []
    assert not any(k.startswith("kr/fund/refreshed-") for k in st.json)


@pytest.mark.parametrize("present", [set(range(1, 10)), {10}])
def test_block_partial_013_keeps_saved(present):
    st, df, name = _seed(_ALL)
    man = dict(st.json["kr/fund/manifest-2019.json"][name])
    asked = []
    out = _fund(st, _serve(present, asked=asked))
    _assert_blocked(st, df, name, out, man)
    assert out["done"] == 0 and len(asked) == (2 if present == set(range(1, 10)) else 1)       # 막힌 묶음 뒤는 더 묻지 않는다


@pytest.mark.parametrize("codes", [CODES, None])
def test_block_all_013_with_saved_rows(codes):
    st, df, name = _seed(_ALL)
    man = dict(st.json["kr/fund/manifest-2019.json"][name])
    out = _fund(st, _serve(set()), codes=codes)
    _assert_blocked(st, df, name, out, man)


def test_block_all_013_manifest_only():
    from quant.kr import fund_backfill as FB
    st = FakeStore()
    st.json["kr/fund/manifest-2019.json"] = {"2019Q1": {"rows": 7, "codes": 7}}
    out = _fund(st, _serve(set()))
    assert not st.files and st.json["kr/fund/manifest-2019.json"] == {"2019Q1": {"rows": 7, "codes": 7}}
    assert out["stopped"] is True and out["left"] >= 1
    assert FB.mark_refreshed(st, out, date(2019, 6, 1), 0, refresh=True) == [] and not any(k.startswith("kr/fund/refreshed-") for k in st.json)


def test_all_013_without_saved_is_normal():
    st = FakeStore()
    out = _fund(st, _serve(set()), limit=4)
    assert out["stopped"] is False and out["done"] == 4 and out["left"] == 0
    assert st.json["kr/fund/manifest-2019.json"]["2019Q1"] == {"rows": 0, "codes": 0} and not st.files


def test_one_lost_company_kept_with_old_rows():
    st, old, name = _seed(_ALL)
    out = _fund(st, _serve(_ALL - {3}, amount="2,000"))
    assert out["stopped"] is False and out["done"] == 1
    df = st.files[f"kr/fund/{name}.parquet"]
    assert sorted(df["code"]) == [f"TEST{k:02d}" for k in sorted(_ALL)]
    assert df.set_index("code")["value"].to_dict() == {f"TEST{k:02d}": (1000.0 if k == 3 else 2000.0) for k in _ALL}
    assert st.json["kr/fund/manifest-2019.json"][name] == {"rows": 10, "codes": 10, "kept": 1}


def test_two_lost_companies_blocked():
    st, df, name = _seed(_ALL)
    man = dict(st.json["kr/fund/manifest-2019.json"][name])
    out = _fund(st, _serve(_ALL - {3, 4}, amount="2,000"))
    _assert_blocked(st, df, name, out, man)


def test_changed_company_has_no_old_rows():
    st, old, name = _seed(_ALL)
    out = _fund(st, _serve(_ALL, amount={5: "9,000"}))
    df = st.files[f"kr/fund/{name}.parquet"]
    assert out["stopped"] is False and len(df) == 10 and df["code"].is_unique
    assert df.set_index("code").loc["TEST05", "value"] == 9000.0
    assert st.json["kr/fund/manifest-2019.json"][name] == {"rows": 10, "codes": 10}              # kept 키 없음


def test_block_continues_but_http_error_stops():
    st, df, name = _seed(_ALL)
    asked = []
    out = _fund(st, _serve(_ALL, only=("11012", "11014", "11011"), asked=asked), limit=4)       # 첫 보고서만 모두 013
    _assert_blocked(st, df, name, out)
    assert out["done"] == 3 and {"11012", "11014", "11011"} <= set(asked)
    assert st.json["kr/fund/manifest-2019.json"]["2019Q2"]["rows"] == 10

    st, df, name = _seed(_ALL)
    asked = []

    def fetch(url, params=None, headers=None):
        asked.append(params["reprt_code"])
        return Response(200, json.dumps({"status": "020"}))
    out = _fund(st, fetch, limit=4)
    assert out["stopped"] is True and out["done"] == 0 and set(asked) == {"11013"}
    pd.testing.assert_frame_equal(st.files[f"kr/fund/{name}.parquet"], df)


def test_get_frame_error_propagates_before_any_call():
    class Boom(FakeStore):
        def get_frame(self, name):
            raise RuntimeError("읽기 실패")
    asked = []
    with pytest.raises(RuntimeError):
        _fund(Boom(), _serve(_ALL, asked=asked))
    assert asked == []


def test_rerun_same_response_same_table():
    st, _, name = _seed(_ALL)
    fetch = _serve(_ALL - {3}, amount="2,000")
    _fund(st, fetch)
    first, man = st.files[f"kr/fund/{name}.parquet"].copy(), dict(st.json["kr/fund/manifest-2019.json"][name])
    out = _fund(st, fetch)
    assert out["stopped"] is False
    pd.testing.assert_frame_equal(st.files[f"kr/fund/{name}.parquet"], first)
    assert st.json["kr/fund/manifest-2019.json"][name] == man


def test_new_companies_only_not_blocked():
    st, _, name = _seed(set(range(1, 6)))
    out = _fund(st, _serve(_ALL))
    assert out["stopped"] is False and len(st.files[f"kr/fund/{name}.parquet"]) == 10
    assert st.json["kr/fund/manifest-2019.json"][name] == {"rows": 10, "codes": 10}


def test_key_ratio_boundary():
    two = ("매출액", "영업이익")
    ks = set(range(1, 6))                                                  # 5곳 × 2계정 = 옛 열쇠 10개
    st, df, name = _seed(ks, two)
    out = _fund(st, _serve(ks, two, drop={(1, "영업이익")}))               # 9개 = 정확히 90%
    assert out["stopped"] is False and len(st.files[f"kr/fund/{name}.parquet"]) == 9
    st, df, name = _seed(ks, two)
    out = _fund(st, _serve(ks, two, drop={(1, "영업이익"), (2, "영업이익")}))   # 8개
    _assert_blocked(st, df, name, out)


def test_missing_account_blocked():
    two = ("매출액", "영업이익")
    st, df, name = _seed(_ALL, two)
    man = dict(st.json["kr/fund/manifest-2019.json"][name])
    out = _fund(st, _serve(_ALL, ("매출액",)))                              # 회사는 같고 영업이익만 사라짐
    _assert_blocked(st, df, name, out, man)


@pytest.mark.parametrize("kw", [{"cum": False}, {"quarter": False}])
def test_q3_cumulative_or_quarter_only_missing_blocked(kw):
    two = ("매출액", "영업이익")
    st, df, name = _seed(_ALL, two, "11014")
    assert name == "2019Q3" and len(df) == 40
    man = dict(st.json["kr/fund/manifest-2019.json"][name])
    out = _fund(st, _serve(_ALL, two, only=("11014",), **kw), limit=4)
    _assert_blocked(st, df, name, out, man)


def test_group_check():
    ks = set(range(1, 10))
    st, df, name = _seed(_ALL, ACCTS5)                                     # 10곳 × 5계정 = 50 열쇠
    out = _fund(st, _serve(_ALL, ACCTS5, drop={(1, "영업이익"), (2, "영업이익")}))   # 전체 48/50 = 96%, 영업이익 묶음 8/10
    _assert_blocked(st, df, name, out)
    st, df, name = _seed(_ALL, ACCTS5)
    out = _fund(st, _serve(_ALL, ACCTS5, drop={(1, "영업이익")}))            # 영업이익 묶음 9/10 = 90%
    assert out["stopped"] is False and len(st.files[f"kr/fund/{name}.parquet"]) == 49
    st, df, name = _seed(ks, ACCTS5)                                       # 9곳: 묶음마다 옛 열쇠 9개 → 묶음별로 보지 않음
    out = _fund(st, _serve(ks, ACCTS5, drop={(1, "영업이익"), (2, "영업이익"), (3, "영업이익")}))   # 전체 42/45
    assert out["stopped"] is False and len(st.files[f"kr/fund/{name}.parquet"]) == 42


@pytest.mark.parametrize("present,blocked", [(set(range(1, 9)), True), (set(range(1, 10)), False)])
def test_manifest_basis_codes_threshold(present, blocked):
    st = FakeStore()                                                       # 회사 10곳 기준, 첫 묶음만 오고 두 번째는 013
    st.json["kr/fund/manifest-2019.json"] = {"2019Q1": {"rows": 10, "codes": 10}}
    out = _fund(st, _serve(present))
    assert out["stopped"] is blocked and (("kr/fund/2019Q1.parquet" in st.files) is not blocked)
    assert st.json["kr/fund/manifest-2019.json"]["2019Q1"] == ({"rows": 10, "codes": 10} if blocked else {"rows": len(present), "codes": len(present)})


@pytest.mark.parametrize("rows,blocked", [(51, True), (50, False)])
def test_manifest_basis_rows_threshold(rows, blocked):
    ks = set(range(1, 10))                                                 # 새 표 9곳 × 5계정 = 45줄
    st = FakeStore()
    st.json["kr/fund/manifest-2019.json"] = {"2019Q1": {"rows": rows, "codes": 9}}
    out = _fund(st, _serve(ks, ACCTS5))
    assert out["stopped"] is blocked and (("kr/fund/2019Q1.parquet" in st.files) is not blocked)
    assert st.json["kr/fund/manifest-2019.json"]["2019Q1"] == ({"rows": rows, "codes": 9} if blocked else {"rows": 45, "codes": 9})


@pytest.mark.parametrize("ent", [[1, 2], 5, {"rows": "x"}, {"rows": True}, {"rows": 5}, {"rows": 5, "codes": "10"}, {"rows": 5, "codes": 0}, {"rows": 5, "codes": True}, None])
@pytest.mark.parametrize("present", [set(), set(range(1, 10))])
def test_unknown_manifest_shape_counts_as_saved(ent, present):
    st = FakeStore()
    st.json["kr/fund/manifest-2019.json"] = {"2019Q1": ent}
    out = _fund(st, _serve(present))                                       # 예외 없이
    assert out["stopped"] is True and not st.files and st.json["kr/fund/manifest-2019.json"] == {"2019Q1": ent}


def test_priority_zero_rows_breaks_but_zero_items_continues():
    unknown = {"status": "000", "list": [_good_item(code="TEST01", name="모르는 계정 이름")]}
    st, df, name = _seed(_ALL)
    asked = []

    def fetch(url, params=None, headers=None):
        asked.append(params["reprt_code"])
        return Response(200, json.dumps(unknown))
    out = _fund(st, fetch, limit=4)
    assert out["stopped"] is True and out["done"] == 0 and set(asked) == {"11013"}               # 항목은 있는데 읽은 줄 0 → break
    st, df, name = _seed(_ALL)
    asked = []
    out = _fund(st, _serve(set(), asked=asked), limit=4)
    assert out["stopped"] is True and out["done"] == 3 and "11012" in asked                      # 항목 0개 → 막고 다음 보고서는 묻는다
    pd.testing.assert_frame_equal(st.files[f"kr/fund/{name}.parquet"], df)


def test_block_log_has_no_codes():
    st, df, name = _seed(_ALL)
    logs = []
    _fund(st, _serve(set(range(1, 10))), logs=logs)
    _fund(st, _serve(set()), logs=logs)
    text = "\n".join(logs)
    assert logs and "TEST" not in text and "00000" not in text and "가짜" not in text


def test_main_passes_codes_to_fund_files(monkeypatch):
    from quant.kr import fund_backfill as FB
    seen = {}
    monkeypatch.setattr("sys.argv", ["fund_backfill", "--reports", "3", "--companies", "0"])
    monkeypatch.setattr(FB, "requests_fetch", lambda: None)
    monkeypatch.setattr(FB, "R2", lambda: FakeStore())
    monkeypatch.setattr(FB, "configured", lambda: True)
    monkeypatch.setattr(FB.D, "corp_codes", lambda fetch, key: {"TEST01": "00000001", "TEST02": "00000002"})
    monkeypatch.setattr(FB, "fund_files", lambda *a, **k: seen.update(k) or {"done": 1, "left": 1, "stopped": False})
    monkeypatch.delenv("GITHUB_WORKFLOW", raising=False)
    monkeypatch.setenv("OPENDART_KEY", "가짜키")
    assert FB.main() == 0
    assert seen["codes"] == {"TEST01": "00000001", "TEST02": "00000002"}


# ------------------------------------------------------------------ 미리 검수 지적 보완
def _items_map(m, reprt="11013"):
    return [it for k, accts in sorted(m.items()) for it in _items([k], accts, reprt)]


def _serve_map(m):
    def fetch(url, params=None, headers=None):
        want = set(params["corp_code"].split(","))
        items = _items_map({k: a for k, a in m.items() if _corp(k) in want})
        return Response(200, json.dumps({"status": "000", "list": items} if items else {"status": "013"}))
    return fetch


def _seed_map(m):
    from quant.ingest import dart as D
    st = FakeStore()
    df = pd.DataFrame(D.to_rows(_items_map(m), "11013", 2019))
    st.files["kr/fund/2019Q1.parquet"] = df.copy()
    st.json["kr/fund/manifest-2019.json"] = {"2019Q1": {"rows": len(df), "codes": int(df["code"].nunique())}}
    return st, df


@pytest.mark.parametrize("codes", [CODES, None])
def test_unreadable_batch_then_013_batch_breaks_first(codes):
    unknown = {"status": "000", "list": [_good_item(code="TEST01", name="모르는 계정 이름")]}
    st, df, name = _seed(_ALL)
    asked = []

    def fetch(url, params=None, headers=None):
        asked.append(params["reprt_code"])
        return Response(200, json.dumps(unknown if "00000001" in params["corp_code"].split(",") else {"status": "013"}))
    out = _fund(st, fetch, limit=4, codes=codes)
    assert out["stopped"] is True and out["done"] == 0 and set(asked) == {"11013"}              # 읽지 못하는 묶음이 먼저 → break
    pd.testing.assert_frame_equal(st.files[f"kr/fund/{name}.parquet"], df)


def test_new_keys_counted_not_overlap():
    two = ("매출액", "영업이익")
    # ① 전체: 회사 5곳·옛 열쇠 10개, 새 열쇠도 10개(2곳은 영업이익 대신 당기순이익)
    old = {k: two for k in range(1, 6)}
    new = {k: (("매출액", "당기순이익") if k <= 2 else two) for k in range(1, 6)}
    st, df = _seed_map(old)
    assert _fund(st, _serve_map(new))["stopped"] is False and len(st.files["kr/fund/2019Q1.parquet"]) == 10
    # ② ③ 묶음별: 공통 회사 12곳, 영업이익 옛 TEST01~10 → 새 TEST03~12(10개) / TEST03~11(9개, 정확히 90%)
    for new_ops, rows in ((range(3, 13), 22), (range(3, 12), 21)):
        old = {k: (("매출액", "영업이익") if k <= 10 else ("매출액",)) for k in range(1, 13)}
        new = {k: (("매출액", "영업이익") if k in new_ops else ("매출액",)) for k in range(1, 13)}
        st, df = _seed_map(old)
        assert _fund(st, _serve_map(new))["stopped"] is False and len(st.files["kr/fund/2019Q1.parquet"]) == rows


def test_e_company_count_check_alone_blocks():
    st = FakeStore()
    st.json["kr/fund/manifest-2019.json"] = {"2019Q1": {"rows": 8, "codes": 10}}
    out = _fund(st, _serve(set(range(1, 9))))                              # 새 표 8곳·8줄: 줄 수는 통과, 회사 수 8 < 9
    assert out["stopped"] is True and not st.files and st.json["kr/fund/manifest-2019.json"] == {"2019Q1": {"rows": 8, "codes": 10}}


@pytest.mark.parametrize("ent", [None, {"rows": 0, "codes": 0}])
def test_saved_table_without_manifest_rows_blocks_all_013(ent):
    st, df, name = _seed(_ALL)
    st.json["kr/fund/manifest-2019.json"] = {} if ent is None else {"2019Q1": ent}
    before = dict(st.json["kr/fund/manifest-2019.json"])
    out = _fund(st, _serve(set()), codes=None)
    _assert_blocked(st, df, name, out)
    assert st.json["kr/fund/manifest-2019.json"] == before                  # rows 0 기록이 생기지 않는다


def test_d_counts_only_common_companies():
    old = {k: (("매출액", "영업이익", "당기순이익", "자본총계", "자산총계") if k == 3 else ("매출액",)) for k in _ALL}
    new = {k: ("매출액",) for k in _ALL - {3}}                              # 빠진 회사만 계정이 많다: 전체로 세면 9/14
    st, df = _seed_map(old)
    out = _fund(st, _serve_map(new))
    assert out["stopped"] is False
    assert st.json["kr/fund/manifest-2019.json"]["2019Q1"]["kept"] == 1 and len(st.files["kr/fund/2019Q1.parquet"]) == 14
