"""미국 주식·ETF 시세 모으기(quant/dl/us_prices.py): 가짜 R2·가짜 응답·가짜 시계. 인터넷 없음, 기호는 TEST류만."""
import io
import json
import zipfile
from datetime import datetime, timezone

import pytest

from quant.dl import members as M
from quant.dl import us_prices as U
from quant.ingest.http import Response


class FakeR2:
    def __init__(self):
        self.d = {}

    def put(self, n, b):
        self.d[n] = b

    def get_json(self, n, default=None):
        return json.loads(self.d[n]) if n in self.d else default

    def put_json(self, n, o):
        self.d[n] = json.dumps(o).encode()

    def put_frame(self, n, df):
        self.d[n] = df

    def get_frame(self, n):
        return self.d.get(n)


NOW = datetime(2026, 12, 31, 21, 0, tzinfo=timezone.utc)
HEAD = "ticker,exchange,assetType,priceCurrency,startDate,endDate\n"
COLS = U.COLS


def runs(day="2026-12-31", n=2, status="completed", done="2026-12-31T09:20:00Z"):
    base = [{"status": "completed", "event": "schedule", "created_at": f"{day}T05:40:00Z", "updated_at": f"{day}T06:00:00Z"},
            {"status": "completed", "event": "schedule", "created_at": f"{day}T09:10:00Z", "updated_at": done}][:n]
    return base + ([{"status": status, "event": "schedule", "created_at": f"{day}T12:00:00Z", "updated_at": f"{day}T12:00:00Z"}] if status != "completed" else [])


def zipped(text):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("supported_tickers.csv", text)
    return buf.getvalue()


def price_rows(days=("2020-01-02", "2020-01-03"), div=None):
    return [{"date": f"{d}T00:00:00.000Z", "open": 10.0, "high": 11.0, "low": 9.0, "close": 10.5, "volume": 100, "adjOpen": 9.0, "adjHigh": 10.0,
             "adjLow": 8.0, "adjClose": 9.5, "adjVolume": 100, "divCash": div if i == 1 else 0.0, "splitFactor": 1.0} for i, d in enumerate(days)]


class World:
    def __init__(self, csv="", listed="", rows=None, ingest=None, special=None):
        self.csv, self.listed, self.special = csv or "ticker,start_date,end_date\n", HEAD + listed, special or {}
        self.rows, self.ingest, self.urls = rows or {}, ingest if ingest is not None else runs(), []
        self.list_first = False

    def fetch(self, url, params=None, headers=None):
        if "raw.githubusercontent" in url:
            return Response(200, self.csv)
        if "actions/workflows" in url:
            return Response(200, json.dumps({"workflow_runs": self.ingest}))
        if "supported_tickers" in url:
            self.list_calls = getattr(self, "list_calls", 0) + 1
            if self.list_first and self.list_calls == 1:
                return Response(429, "x")
            return Response(200, "", zipped(self.listed))
        self.urls.append(url)
        sym = url.split("/daily/")[1].split("/")[0].upper()
        if sym in self.special:
            return self.special[sym](url)
        if url.endswith("/prices"):
            return Response(200, json.dumps(self.rows.get(sym, price_rows())))
        return Response(200, json.dumps({"ticker": sym, "name": "가짜회사", "exchangeCode": "NYSE", "startDate": "1996-01-02", "endDate": "2026-12-30", "description": "가짜"}))


@pytest.fixture(autouse=True)
def tiny_universe(monkeypatch):
    from quant.ingest import universe
    monkeypatch.setattr(universe, "US_ETFS", [])
    monkeypatch.setattr(universe, "US_STOCKS", [])
    monkeypatch.setattr(U, "ETF_KINDS", {"채권": [f"TESTE{i:02d}" for i in range(10)]})


def go(w, r2, now=NOW, **kw):
    logs = []
    code = U.run(r2, w.fetch, "FAKE", now=lambda: now, repo="o/r", log=logs.append, **kw)
    return code, logs


MEM = "ticker,start_date,end_date\n" + "".join(f"TESTM{i:02d},1996-01-02,2020-06-01\n" for i in range(12))
MEM_LIST = "".join(f"TESTM{i:02d},NYSE,Stock,USD,1990-01-02,2026-12-30\n" for i in range(12))


def test_forty_requests_twenty_symbols_in_order_then_month_full_and_new_month():
    w, r2 = World(MEM, MEM_LIST), FakeR2()
    code, logs = go(w, r2)
    asked = [u.split("/daily/")[1].split("/")[0].upper() for u in w.urls if not u.endswith("/prices")]
    kinds = [f"TESTE{i:02d}" for i in range(10)]
    members = sorted((f"TESTM{i:02d}" for i in range(12)), key=M.key)[:10]
    assert code == 0 and len(w.urls) == 40 and asked == kinds + members     # 요청 40번·기호 20개, ETF 종류 → 해시 순
    px = r2.d["us/px/TESTE00.parquet"]
    import pandas as pd
    df = pd.read_parquet(io.BytesIO(px))
    assert list(df.columns) == COLS and df["splitFactor"].tolist() == [1.0, 1.0] and len(df) == 2 and len(r2.get_json("us/usage.json")["symbols"]) == 20
    assert r2.get_json("us/manifest.json")["TESTE00"]["identity"] == "unchecked" and any("남음 2" in s for s in logs)
    # 같은 달에 300개를 채우면 0번
    u = r2.get_json("us/usage.json")
    u.update(symbols=[f"X{i}" for i in range(300)], requests=[])
    r2.put_json("us/usage.json", u)
    w.urls.clear()
    go(w, r2)
    assert w.urls == []
    # 미국 동부 1월 1일이면 다시 물음
    w2 = World(MEM, MEM_LIST, ingest=runs("2027-01-01", done="2027-01-01T09:20:00Z"))
    w2.urls.clear()
    go(w2, r2, datetime(2027, 1, 1, 21, 0, tzinfo=timezone.utc))
    assert len(w2.urls) == 4 and len(r2.get_json("us/usage.json")["symbols"]) == 2


@pytest.mark.parametrize("ingest,now", [
    (runs(status="in_progress"), NOW),                                          # 수집이 도는 중
    (runs(done="2026-12-31T20:30:00Z"), NOW),                                   # 끝난 지 60분이 안 됨
    (runs(done="2026-12-31T20:00:00Z"), NOW),                                   # 정확히 60분(넘지 않음)
    (runs(n=1), NOW),                                                           # 오늘 몫이 아직
    (runs(), datetime(2026, 12, 31, 5, 0, tzinfo=timezone.utc)),                # 04:30~05:37 UTC
    (None, NOW),                                                                # 기록을 못 읽음
])
def test_ingest_goes_first_so_no_requests(ingest, now):
    w, r2 = World(MEM, MEM_LIST, ingest=ingest if ingest is not None else "broken"), FakeR2()
    if ingest is None:
        w.ingest = {"x": 1}  # workflow_runs 없음
    code, logs = go(w, r2, now)
    assert code == 0 and w.urls == [] and logs[0].startswith("쉼")


def test_list_screen_no_request_alt_candidates_and_coverage_unchecked():
    csv = ("ticker,start_date,end_date\nTESTG,1996-01-02,2005-10-03\nTESTH,1996-01-02,2005-10-03\nTESTHQ,1996-01-02,2005-10-03\n"
           "TESTK,1996-01-02,2005-10-03\nTESTS,1996-01-02,2005-10-03\nTEST.B,1996-01-02,2020-06-01\n")
    lst = ("TESTG,NYSE,Stock,USD,2007-08-01,2026-12-30\n"            # 기호를 다른 회사가 다시 씀 → 기간 안 맞음
           "TESTHQ,NYSE,Stock,USD,1999-01-04,2003-05-01\n"          # 파산 뒤 기호(Q)가 겹침
           "TESTK,NYSE,Stock,USD,1990-01-04,2006-05-01\n"           # 구간을 다 덮음(회사 확인은 안 함)
           "TESTS,NYSE,Stock,USD,1990-01-04,2006-05-01\n"
           "TEST-B,NYSE,Stock,USD,1990-01-02,2026-12-30\n")    # 점 있는 기호는 목록에 -로 적힘
    w = World(csv, lst, rows={"TESTK": price_rows(("1996-01-03", "2005-09-20")), "TESTS": price_rows(("2001-01-03", "2005-09-20"))})
    r2 = FakeR2()
    go(w, r2)
    man = r2.get_json("us/manifest.json")
    asked = {u.split("/daily/")[1].split("/")[0].upper() for u in w.urls}
    assert "TESTG" not in asked and "TESTH" not in asked and man["TESTG"]["status"] == "기간 안 맞음" and man["TESTH"]["status"] == "목록에 없음"
    assert man["TESTH"]["alt_candidates"] == ["TESTHQ"] and man["TESTK"]["status"] == "받음" and man["TESTK"]["identity"] == "unchecked"
    st = r2.get_json("us/status.json")
    assert st["alt_candidates"] == 1 and st["spells"]["기간 다 맞음(회사 미확인)"] == 1 and st["spells"]["일부"] == 2
    assert man["TEST.B"]["status"] == "받음" and "us/px/TEST.B.parquet" in r2.d and any(u.endswith("/daily/test-b") for u in w.urls)
    assert man["TEST.B"]["list_rows"][0]["ticker"] == "TEST-B"
    assert st["spells_ended"]["하나도 없음"] == 3   # G·H(묻지 않음)와 기호만 같은 다른 회사 시세(HQ)


def _gap_and_delisting_saved_as_received_without_fill():
    days = ("2019-03-01", "2019-03-04", "2019-03-15", "2019-03-18", "2020-02-14")   # 중간 10일 비고 편출일 뒤 끊김
    rows = price_rows(days)
    w = World("ticker,start_date,end_date\nTESTD,1996-01-02,2020-03-02\n", "TESTD,NYSE,Stock,USD,1990-01-02,2020-03-05\n", rows={"TESTD": rows})
    r2 = FakeR2()
    go(w, r2)
    import pandas as pd
    df = pd.read_parquet(io.BytesIO(r2.d["us/px/TESTD.parquet"]))
    e = r2.get_json("us/manifest.json")["TESTD"]
    assert df["date"].str[:10].tolist() == list(days) and len(df) == 5 and e["rows"] == 5 and e["first"] == "2019-03-01" and e["last"] == "2020-02-14"
    assert e["asked_from"] == "1995-01-01" and e["asked_to"] == "2026-12-30" and len(e["sha256"]) == 64


def test_unknown_response_stops_with_code_1_and_404_is_none_and_429_just_stops():
    def detail(url):
        return Response(200, json.dumps({"detail": "한도 안내"})) if url.endswith("/prices") else None
    ok = lambda sym: Response(200, json.dumps({"ticker": sym}))  # noqa: E731
    # 200인데 목록이 아님 → 아무 상태도 안 적고 멈춤, 앞에 받은 것은 남음
    w = World(special={"TESTE02": lambda u: detail(u) or ok("TESTE02")})
    r2 = FakeR2()
    code, _ = go(w, r2)
    man = r2.get_json("us/manifest.json")
    assert code == 1 and "TESTE02" not in man and set(man) == {"TESTE00", "TESTE01"} and "us/px/TESTE00.parquet" in r2.d
    # 열 하나가 빠진 응답도 같다
    short = [{k: v for k, v in r.items() if k != "divCash"} for r in price_rows()]
    w = World(rows={"TESTE00": short})
    r2 = FakeR2()
    assert go(w, r2)[0] == 1 and r2.get_json("us/manifest.json", {}) == {}
    # 404는 없음, 429는 기록 없이 멈추고 종료 코드 0
    w = World(special={"TESTE00": lambda u: Response(404, "x"), "TESTE02": lambda u: Response(429, "x")})
    r2 = FakeR2()
    code, _ = go(w, r2)
    man = r2.get_json("us/manifest.json")
    assert code == 0 and man["TESTE00"]["status"] == "없음" and "TESTE02" not in man and "TESTE03" not in man
    # 같은 기호가 5xx 세 번 이어지면 종료 코드 1, 그 기호는 맨 뒤로
    w = World(special={"TESTE00": lambda u: Response(503, "x")})
    r2 = FakeR2()
    codes = [go(w, r2, datetime(2026, 12, 31, 21 + 0, 0, tzinfo=timezone.utc))[0]]
    for _ in range(2):
        u = r2.get_json("us/usage.json")
        u["requests"] = []
        r2.put_json("us/usage.json", u)
        codes.append(go(w, r2)[0])
    assert codes == [0, 0, 1] and r2.get_json("us/usage.json")["back"] == ["TESTE00"]


def test_split_of_free_plan_leaves_room():
    from quant.ingest import etf_shares
    from quant.ingest import universe as UN
    import importlib
    importlib.reload(UN)
    daily = set(UN.US_ETFS) | set(UN.US_HISTORY) | set(UN.US_STOCKS) | set(etf_shares.px_extra())
    assert len(daily) + U.MONTH_SYMBOLS + 20 <= 500


def _returned_cases_etf_list_usage_rebuild_bytes_streak_meta_and_list_429(monkeypatch):
    monkeypatch.setattr(U, "ETF_KINDS", {})
    asked = lambda w: [u.split("/daily/")[1].split("/")[0].upper() for u in w.urls if not u.endswith("/prices")]  # noqa: E731
    # 끝난 ETF도 시작일·기호 순으로 들어가 40번 요청
    lst = "".join(f"TESTF{i:02d},NYSE,ETF,USD,2006-04-05,2016-12-30\n" for i in range(25)) + "TESTA,NYSE,ETF,USD,2001-01-02,2026-12-30\n"
    w, r2 = World(listed=lst), FakeR2()
    assert go(w, r2)[0] == 0 and len(w.urls) == 40 and asked(w) == ["TESTA"] + [f"TESTF{i:02d}" for i in range(19)]
    # usage.json만 없는 상태로 5분 뒤 다시: 최근 60분에 이미 40번이므로 0번
    del r2.d["us/usage.json"]
    w.urls.clear()
    go(w, r2, datetime(2026, 12, 31, 21, 5, tzinfo=timezone.utc))
    assert w.urls == []
    # 회사 정보 200 뒤 시세 503: 용량에 둘 다 더함. 시세가 404여도 회사 정보는 남음
    meta = lambda sym: Response(200, json.dumps({"ticker": sym}) + " " * 3)  # noqa: E731
    one = "TESTA,NYSE,ETF,USD,2001-01-02,2026-12-30\n"
    w, r2 = World(listed=one, special={"TESTA": lambda u: Response(503, "xxxxx") if u.endswith("/prices") else meta("TESTA")}), FakeR2()
    go(w, r2)
    assert r2.get_json("us/usage.json")["bytes"] == len(json.dumps({"ticker": "TESTA"})) + 3 + 5
    w = World(listed=one, special={"TESTA": lambda u: Response(404, "x") if u.endswith("/prices") else meta("TESTA")})
    r2 = FakeR2()
    go(w, r2)
    e = r2.get_json("us/manifest.json")["TESTA"]
    assert e["status"] == "없음" and e["meta"] == {"ticker": "TESTA"}
    # 699,999,999에서 시작하면 회사 정보로 한도를 넘긴 뒤 시세는 묻지 않음
    w, r2 = World(listed=one, special={"TESTA": lambda u: meta("TESTA")}), FakeR2()
    r2.put_json("us/usage.json", {**U._new_usage("2026-12"), "bytes": 699_999_999})
    go(w, r2)
    assert len(w.urls) == 1 and not w.urls[0].endswith("/prices")
    # 503 → 429 → 503 → 503: 429가 이음을 끊으므로 종료 코드 0, 순서 그대로
    seq = iter([503, 429, 503, 503])
    w, r2 = World(listed=lst), FakeR2()
    w.special = {"TESTA": lambda u: Response(next(seq), "x") if u.endswith("/prices") else meta("TESTA")}
    codes = []
    for _ in range(4):
        codes.append(go(w, r2)[0])
        u = r2.get_json("us/usage.json")
        u["requests"] = []
        r2.put_json("us/usage.json", u)
    assert codes == [0, 0, 0, 0] and r2.get_json("us/usage.json")["back"] == []
    # 목록 첫 응답이 429면 다시 묻지 않고 쉼
    w, r2 = World(listed=lst), FakeR2()
    w.list_first = True
    code, _ = go(w, r2)
    assert code == 0 and w.list_calls == 1 and w.urls == []


def _etf_ended_counts_latest_list_whole_not_fetched():
    lst = "TESTA,NYSE,ETF,USD,2001-01-02,2026-12-30\n"
    w, r2 = World(listed=lst), FakeR2()
    go(w, r2)
    assert r2.get_json("us/status.json")["etf_ended"] == 0
    w2 = World(listed="TESTA,NYSE,ETF,USD,2001-01-02,2027-01-14\n", ingest=runs("2027-01-15", done="2027-01-15T09:20:00Z"))
    go(w2, r2, datetime(2027, 1, 15, 21, 0, tzinfo=timezone.utc))
    assert r2.get_json("us/status.json")["etf_ended"] == 0
    big = "".join(f"TESTF{i:02d},NYSE,ETF,USD,2006-04-05,2016-12-30\n" for i in range(25)) + lst
    w3, r3 = World(listed=big), FakeR2()
    go(w3, r3)
    assert len(w3.urls) == 40 and r3.get_json("us/status.json")["etf_ended"] == 25


def _member_removed_on_first_listed_day_is_period_mismatch_without_request():
    w = World("ticker,start_date,end_date\nTESTY,1996-01-02,2005-10-03\n", "TESTY,NYSE,Stock,USD,2005-10-03,2026-12-30\n")
    r2 = FakeR2()
    go(w, r2)
    assert r2.get_json("us/manifest.json")["TESTY"]["status"] == "기간 안 맞음" and not any("testy" in u for u in w.urls)


def _batch_counts_only_this_run_not_previous_runs():
    lst = "".join(f"TESTA{i},NYSE,ETF,USD,2001-01-02,2026-12-30\n" for i in range(3))
    w, r2 = World(listed=lst), FakeR2()
    go(w, r2, batch=2)
    assert len(w.urls) == 2
    go(w, r2, datetime(2026, 12, 31, 21, 5, tzinfo=timezone.utc), batch=2)
    assert len(w.urls) == 4


def _back_order_after_third_5xx_and_resume_after_new_list_cut_and_two_spells(monkeypatch):
    # 뒤로 보낸 순서: 01·02가 차례로 세 번 503 → 02 복구 전 01이 또 세 번이면 01이 02 뒤로
    monkeypatch.setattr(U, "ETF_KINDS", {"채권": ["TEST01", "TEST02", "TEST03"]})
    bad = {"TEST01": True, "TEST02": True}
    sp = {s: (lambda u, s=s: Response(503, "x") if bad.get(s) else Response(200, json.dumps({"ticker": s}) if not u.endswith("/prices") else json.dumps(price_rows()))) for s in ("TEST01", "TEST02")}
    w, r2 = World(special=sp), FakeR2()

    def again(n=1):
        for _ in range(n):
            u = r2.get_json("us/usage.json")
            if u:
                u["requests"] = []
                r2.put_json("us/usage.json", u)
            code = go(w, r2)[0]
        return code
    assert again(3) == 1 and r2.get_json("us/usage.json")["back"] == ["TEST01"]
    w.urls.clear()
    assert again(3) == 1 and r2.get_json("us/usage.json")["back"] == ["TEST01", "TEST02"]
    bad["TEST01"] = False                      # 01 복구: 03 다음에 01
    again()
    bad["TEST01"] = True
    r2.d["us/manifest.json"] = json.dumps({k: v for k, v in r2.get_json("us/manifest.json").items() if k not in ("TEST01",)}).encode()
    assert again(3) == 1 and r2.get_json("us/usage.json")["back"] == ["TEST02", "TEST01"]
    w.urls.clear()
    bad["TEST02"] = False
    again()
    assert [u.split("/daily/")[1].split("/")[0].upper() for u in w.urls][:2] == ["TEST02", "TEST02"]
    # 새 목록을 쓴 기록만 남고 끊겨도, 다시 하면 새 목록으로 다시 판정
    monkeypatch.setattr(U, "ETF_KINDS", {})
    mem = "ticker,start_date,end_date\nTEST01,1996-01-02,2020-06-01\n"
    r2 = FakeR2()
    w = World(mem, "")
    go(w, r2)
    assert r2.get_json("us/manifest.json")["TEST01"]["status"] == "목록에 없음"
    w = World(mem, "TEST01,NYSE,Stock,USD,1990-01-02,2026-12-30\n", ingest=runs("2027-01-01", done="2027-01-01T09:20:00Z"))
    first = {"n": 0}

    def cut(url):
        first["n"] += 1
        raise RuntimeError("끊김")
    w.special = {"TEST01": cut}
    with pytest.raises(RuntimeError):
        go(w, r2, datetime(2027, 1, 1, 21, 0, tzinfo=timezone.utc))
    w.special = {}
    go(w, r2, datetime(2027, 1, 1, 21, 5, tzinfo=timezone.utc))
    assert r2.get_json("us/manifest.json")["TEST01"]["status"] == "받음"
    # 같은 기호의 두 구간: 시세 2005-10-03~2020-05-29 → 첫 구간(편출일 2005-10-03) 하나도 없음, 둘째만 다 맞음
    csv = "ticker,start_date,end_date\nTEST.B,1996-01-02,2005-10-03\nTEST.B,2010-01-01,2020-06-01\n"
    w = World(csv, "TEST-B,NYSE,Stock,USD,1990-01-02,2026-12-30\n", rows={"TEST-B": price_rows(("2005-10-03", "2020-05-29"))})
    r2 = FakeR2()
    go(w, r2)
    assert r2.get_json("us/status.json")["spells"] == {"하나도 없음": 1, "기간 다 맞음(회사 미확인)": 1}


def test_etf_ended_period_mismatch_and_batch_per_run(monkeypatch):
    _back_order_after_third_5xx_and_resume_after_new_list_cut_and_two_spells(monkeypatch)
    _gap_and_delisting_saved_as_received_without_fill()
    _returned_cases_etf_list_usage_rebuild_bytes_streak_meta_and_list_429(monkeypatch)
    _etf_ended_counts_latest_list_whole_not_fetched()
    _member_removed_on_first_listed_day_is_period_mismatch_without_request()
    _batch_counts_only_this_run_not_previous_runs()
