"""KRX 시세 수집·DART 정정공시 대조 테스트: 가짜 응답만(인터넷·DB 접속 없음)."""
import json
from datetime import date

import pytest

from quant.ingest.http import HttpError, Response
from quant.ingest.krx import FIELDS, MARKETS, day_rows, num, probe, raw_day
from quant.kr import krx_backfill as KB
from quant.kr import revisions as R

QUIET = lambda s: None  # noqa: E731
NOSLEEP = lambda s: None  # noqa: E731


def krx_row(code, close="10,500", flt="1.50", **kw):
    r = {"BAS_DD": "20150615", "ISU_SRT_CD": code, "ISU_CD": f"KR7{code}009", "ISU_ABBRV": "가짜종목A", "ISU_NM": "가짜종목에이", "MKT_NM": "KOSPI",
         "TDD_OPNPRC": "10,300", "TDD_HGPRC": "10,600", "TDD_LWPRC": "10,250", "TDD_CLSPRC": close, "CMPPREVDD_PRC": "155",
         "FLUC_RT": flt, "ACC_TRDVOL": "1,234,567", "ACC_TRDVAL": "12,345,678,900", "MKTCAP": "300,000,000,000", "LIST_SHRS": "28,571,428"}
    r.update(kw)
    return r


def fake_krx(rows_by_market, status=200):
    """AUTH_KEY 헤더와 basDd를 확인하는 가짜 KRX."""
    seen = []

    def fetch(url, params=None, headers=None, timeout=None):
        seen.append({"url": url, "params": dict(params or {}), "headers": dict(headers or {})})
        market = next((m for m, p in MARKETS.items() if p in url), None)
        rows = [dict(r, BAS_DD=p.get("basDd", r.get("BAS_DD"))) for r in rows_by_market.get(market, []) for p in [dict(params or {})]]
        return Response(status, json.dumps({"OutBlock_1": rows}).encode(), {})
    fetch.seen = seen
    return fetch


def test_krx_day_rows_parse_commas_dashes_and_keep_key_in_header():
    f = fake_krx({"KOSPI": [krx_row("005930"), krx_row("000660", close="-", flt="-"), krx_row("BAD", close="100")]})
    rows = day_rows(f, "KOSPI", date(2015, 6, 15), "SECRET")
    assert len(rows) == 2                                            # 6자리 코드가 아닌 줄은 버린다
    a, b = rows
    assert a["close"] == 10500.0 and a["ret"] == pytest.approx(0.015) and a["volume"] == 1234567.0 and a["mcap"] == 3e11
    assert a["date"] == "2015-06-15" and a["market"] == "KOSPI" and a["name"] == "가짜종목A"
    assert b["close"] is None and b["ret"] is None                   # 값이 '-'면 None(0이 아니다)
    call = f.seen[0]
    assert call["headers"]["AUTH_KEY"] == "SECRET" and "SECRET" not in call["url"] and "SECRET" not in json.dumps(call["params"])   # 키는 헤더에만
    assert call["params"]["basDd"] == "20150615"
    assert num("1,234") == 1234.0 and num("-") is None and num("") is None and num(None) is None


def test_krx_day_rows_handle_real_field_shapes():
    """실제 응답(2015-06-15 확인)은 ISU_SRT_CD·ISU_ABBRV 없이 ISU_CD(6자리)·ISU_NM·SECT_TP_NM으로 온다."""
    real = {k: v for k, v in krx_row("005930").items() if k not in ("ISU_SRT_CD", "ISU_ABBRV")}
    real["ISU_CD"], real["SECT_TP_NM"] = "005930", "제조업"
    isin_only = {k: v for k, v in krx_row("000660").items() if k not in ("ISU_SRT_CD", "ISU_ABBRV")}
    isin_only["ISU_CD"] = "KR7000660001"
    rows = day_rows(fake_krx({"KOSPI": [real, isin_only]}), "KOSPI", date(2015, 6, 15), "K")
    assert [r["code"] for r in rows] == ["005930", "000660"]          # ISIN만 와도 가운데 6자리로 가린다
    assert rows[0]["isin"] is None and rows[1]["isin"] == "KR7000660001"
    assert rows[0]["name"] == "가짜종목에이" and rows[0]["close"] == 10500.0
    out = probe(fake_krx({"KOSPI": [real], "KOSDAQ": [real]}), date(2015, 6, 15), "K", log=QUIET)
    assert out["KOSPI"]["모르는 필드"] == [] and out["KOSPI"]["코드 가려낸 줄"] == 1
    assert out["KOSPI"]["종목 이름 칸"] == ["ISU_CD", "ISU_NM"]


def test_krx_holiday_is_empty_and_wrong_date_stops():
    f = fake_krx({})
    assert day_rows(f, "KOSPI", date(2015, 1, 1), "K") == []         # 휴장일: 빈 응답
    def wrong_day(url, params=None, headers=None, timeout=None):
        return Response(200, json.dumps({"OutBlock_1": [krx_row("005930", BAS_DD="20150616")]}).encode(), {})
    with pytest.raises(HttpError, match="다른 날"):
        raw_day(wrong_day, "KOSPI", date(2015, 6, 15), "K")          # 요청한 날과 다른 날이 오면 쓰지 않는다
    with pytest.raises(ValueError):
        day_rows(f, "KONEX", date(2015, 6, 15), "K")


def test_krx_probe_reports_unknown_and_missing_fields_without_codes():
    f = fake_krx({"KOSPI": [krx_row("005930", NEW_FIELD="x")], "KOSDAQ": [{k: v for k, v in krx_row("035720").items() if k != "MKTCAP"}]})
    out = probe(f, date(2015, 6, 15), "K", log=QUIET)
    assert out["KOSPI"]["모르는 필드"] == ["NEW_FIELD"] and out["KOSPI"]["없는 필드"] == []
    assert out["KOSDAQ"]["없는 필드"] == ["MKTCAP"] and out["KOSDAQ"]["줄 수"] == 1
    assert out["KOSPI"]["값이 있는 줄"]["close"] == 1
    assert "005930" not in json.dumps(out, ensure_ascii=False)       # 종목코드는 남기지 않는다


class _Store:
    def __init__(self, manifest=None):
        self.frames, self.jsons = {}, {"kr/px/manifest.json": dict(manifest or {})}

    def get_json(self, name, default=None):
        return self.jsons.get(name, default)

    def put_json(self, name, obj):
        self.jsons[name] = obj

    def put_frame(self, name, df):
        self.frames[name] = df


def test_krx_backfill_range_skips_existing_months_and_writes_same_columns():
    assert KB.todo_months({})[0] == "2010-01" and KB.todo_months({})[-1] == "2019-12" and len(KB.todo_months({})) == 120
    assert "2020-01" not in KB.todo_months({})                       # 2020부터는 포털 몫 — 건드리지 않는다
    assert KB.todo_months({"2010-01": {}, "2015-07": {}})[:1] == ["2010-02"]
    f = fake_krx({"KOSPI": [krx_row("005930")], "KOSDAQ": [krx_row("035720")]})
    store = _Store({"2010-01": {"rows": 1, "source": "data.go.kr"}})
    res = KB.run(f, store, "K", limit=2, log=QUIET, sleep=NOSLEEP)
    assert res["done"] == 2 and res["left"] == 117 and res["months"] == 2      # 이미 있는 2010-01은 건너뜀
    assert sorted(store.frames) == ["kr/px/2010-02.parquet", "kr/px/2010-03.parquet"]
    df = store.frames["kr/px/2010-02.parquet"]
    assert list(df.columns) == KB.COLS and df["market"].nunique() == 2 and len(df) == 2 * df["date"].nunique()
    assert store.jsons["kr/px/manifest.json"]["2010-02"]["source"] == "krx"
    assert store.jsons["kr/px/manifest.json"]["2010-01"]["source"] == "data.go.kr"   # 남의 달은 안 고친다
    assert all((d := r["date"]) >= "2010-02-01" and d <= "2010-02-28" for _, r in df.iterrows())


def test_krx_backfill_stops_on_error_and_resumes():
    calls = {"n": 0}

    def flaky(url, params=None, headers=None, timeout=None):
        calls["n"] += 1
        if calls["n"] > 4:
            return Response(401, b"no", {})
        return Response(200, json.dumps({"OutBlock_1": [krx_row("005930")]}).encode(), {})
    store = _Store()
    res = KB.run(flaky, store, "K", limit=5, log=QUIET, sleep=NOSLEEP)
    assert res["done"] == 0 and res["left"] == 120 and not store.frames   # 첫 달에서 막히면 아무것도 저장하지 않는다


# ------------------------------------------------------------------ DART 정정공시
def test_report_period_and_revision_detection():
    assert R.period_of("사업보고서 (2023.12)") == "2023.12 FY"
    assert R.period_of("[기재정정]반기보고서 (2022.06)") == "2022.06 Q2"
    assert R.period_of("분기보고서 (2021.09)") == "2021.09 Q"
    assert R.period_of("감사보고서제출") is None and R.period_of("사업보고서") is None
    assert R.REVISED.match("[첨부정정]분기보고서 (2021.09)") and not R.REVISED.match("사업보고서 (2023.12)")
    assert R._iso("20240315") == "2024-03-15" and R._iso("2024.03.15") == "2024-03-15"


def fil(corp, name, dt, revised=False):
    return {"corp": corp, "rcept": dt + "000001", "rcept_dt": dt, "name": name, "revised": revised, "cls": "Y"}


def test_revised_originals_and_leak_share():
    rows = [fil("00001", "사업보고서 (2023.12)", "2024-03-18"),
            fil("00001", "[기재정정]사업보고서 (2023.12)", "2024-05-20", True),      # 두 달 뒤 고침
            fil("00002", "사업보고서 (2023.12)", "2024-03-19"),                      # 고친 적 없음
            fil("00003", "[기재정정]반기보고서 (2023.06)", "2023-11-01", True)]       # 정정만 있고 원본이 목록에 없다
    rev = R.revised_originals(rows)
    assert list(rev) == [("00001", "2023.12 FY")] and rev[("00001", "2023.12 FY")] == {"2024-03-18"}
    fund = [{"corp": "00001", "period": "2023.12 FY", "filed_date": "2024-03-18"},    # 원본 접수일 → 누수 가능
            {"corp": "00001", "period": "2023.12 FY", "filed_date": "2024-05-20"},    # 정정 접수일 → 괜찮다
            {"corp": "00002", "period": "2023.12 FY", "filed_date": "2024-03-19"},
            {"corp": "00003", "period": "2023.06 Q2", "filed_date": "2023-11-01"}]
    s = R.summarize(rows, fund)
    assert s["정기공시 줄"] == 4 and s["그중 정정"] == 2 and s["정정된 (회사·기간) 묶음"] == 1
    assert s["원본 접수일로 들어온 줄(누수 가능)"] == 1 and s["누수 가능 비율"] == pytest.approx(0.25)
    assert s["원본 → 정정 간격(일) 중앙값"] == 63 and "조건부" in s["판정"]
    ok = R.summarize(rows, fund[1:])
    assert ok["누수 가능 비율"] == 0.0 and "그대로" in ok["판정"]
    assert R.summarize(rows, [])["판정"] is None
    assert "00001" not in json.dumps(s, ensure_ascii=False)                           # 회사 번호는 결과물에 없다


def test_dart_list_pages_and_handles_empty():
    pages = {1: {"status": "000", "total_page": 2, "list": [{"corp_code": "00001", "rcept_no": "20240318000001", "rcept_dt": "20240318",
                                                            "report_nm": "사업보고서 (2023.12)"}]},
             2: {"status": "000", "total_page": 2, "list": [{"corp_code": "00001", "rcept_no": "20240520000001", "rcept_dt": "20240520",
                                                            "report_nm": "[기재정정]사업보고서 (2023.12)"}]}}
    seen = []

    def fetch(url, params=None, headers=None, timeout=None):
        p = dict(params or {})
        seen.append(p)
        if p.get("corp_cls") == "K":
            return Response(200, json.dumps({"status": "013", "message": "없음"}).encode(), {})
        return Response(200, json.dumps(pages[int(p["page_no"])]).encode(), {})
    rows = R.filings(fetch, "KEY", 2024, 2024, log=QUIET, sleep=NOSLEEP)
    assert len(rows) == 8 and sum(r["revised"] for r in rows) == 4                     # 분기 창 4개 × 두 장
    assert all(p["pblntf_ty"] == "A" and p["last_reprt_at"] == "N" for p in seen)      # 정기공시 전부(정정 포함)
    spans = {(p["bgn_de"], p["end_de"]) for p in seen}
    assert spans == set(R.windows(2024))
    for bgn, end in spans:                                                             # corp_code 없이 부르면 3개월 한도
        assert (date.fromisoformat(f"{end[:4]}-{end[4:6]}-{end[6:]}")
                - date.fromisoformat(f"{bgn[:4]}-{bgn[4:6]}-{bgn[6:]}")).days <= 92

    assert R.list_page(fetch, "KEY", "20240101", "20241231", "K", 1) == {"list": [], "total_page": 0}

    def bad(url, params=None, headers=None, timeout=None):
        return Response(200, json.dumps({"status": "020", "message": "키 한도"}).encode(), {})
    with pytest.raises(HttpError, match="020"):
        R.list_page(bad, "KEY", "20240101", "20241231", "Y", 1)


def test_dart_windows_stop_at_today():
    assert R.windows(2026, date(2026, 5, 20))[-1] == ("20260401", "20260520")          # 오지 않은 날짜는 묻지 않는다
    assert R.windows(2027, date(2026, 5, 20)) == []


def test_krx_non_json_200_retries_then_stops():
    """2018-09 수집이 멈춘 이유: 200인데 본문이 JSON이 아니었다(점검 안내문 등). 재시도 후 HttpError로 멈춰야 재실행이 이어받는다."""
    calls = []

    def flaky(url, params=None, headers=None, timeout=None):
        calls.append(1)
        if len(calls) < 3:
            return Response(200, "<html>잠시 후 다시</html>", b"")
        return Response(200, json.dumps({"OutBlock_1": [dict(krx_row("005930"), ISU_CD="005930")]}).encode(), {})
    rows = day_rows(flaky, "KOSPI", date(2015, 6, 15), "K")
    assert len(rows) == 1 and len(calls) == 3                         # 두 번 헛돌고 세 번째에 성공

    def broken(url, params=None, headers=None, timeout=None):
        return Response(200, "점검 중", b"")
    with pytest.raises(HttpError, match="JSON이 아니다"):
        day_rows(broken, "KOSPI", date(2015, 6, 15), "K")


class FakeStore:
    """R2 대신: 이름 → 데이터프레임. 인터넷·R2 접속 없음."""
    def __init__(self, frames):
        self.frames = frames

    def get_frame(self, name):
        return self.frames.get(name)


def test_r2_fundamentals_reads_lab_files_and_splits_by_size():
    import pandas as pd
    fund15 = pd.DataFrame({"code": ["TEST01", "TEST01", "TEST02"], "filed_date": ["2016-03-15", "2016-03-15", "2016-05-20"],
                           "concept": ["revenue", "op_income", "revenue"]})
    px = pd.DataFrame({"code": ["TEST01", "TEST02"], "mcap": [5e12, 3e10]})
    store = FakeStore({"kr/fund/2015FY.parquet": fund15, "kr/px/2015-06.parquet": px})
    codes = {"TEST01": "00000001", "TEST02": "00000002"}
    rows = R.r2_fundamentals(store, 2015, 2015, codes, log=QUIET)
    assert len(rows) == 2                                            # 같은 (회사·기간·접수일)은 한 줄로
    assert {r["code"] for r in rows} == {"TEST01", "TEST02"}
    assert rows[0]["period"] == "2015.12 FY"

    ranks = R.mcap_ranks(store, [2015], log=QUIET)
    assert ranks[2015]["TEST01"] == 1 and ranks[2015]["TEST02"] == 2

    filings = [{"corp": "00000002", "rcept": "1", "rcept_dt": "20160520", "name": "사업보고서 (2015.12)", "revised": False},
               {"corp": "00000002", "rcept": "2", "rcept_dt": "20160830", "name": "[기재정정]사업보고서 (2015.12)", "revised": True}]
    out = R.split_summary(filings, rows, {2015: {"TEST01": 1, "TEST02": 900}})
    assert out["전체"]["재무 줄"] == 2 and out["전체"]["원본 접수일로 들어온 줄(누수 가능)"] == 1
    assert out["시총 501위 아래"]["재무 줄"] == 1                      # 작은 쪽만 따로
    assert out["시총 501위 아래"]["누수 가능 비율"] == 1.0
    assert out["크기 못 가린 줄"] == 0
    assert "TEST01" not in json.dumps(out, ensure_ascii=False)       # 종목코드는 결과물에 없다


def test_fund_backfill_starts_at_2015():
    from quant.kr import fund_backfill as FB
    names = FB.fund_names(date(2026, 11, 30))
    assert "2015FY" in names and "2014FY" not in names               # 설계 #159: 2015 사업연도부터


def test_filings_cache_skips_received_years():
    """12년치는 한 시간 넘게 걸린다 → 받아 둔 해는 건너뛰고, 올해는 저장하지 않는다."""
    class Store:
        def __init__(self):
            self.json = {}

        def get_json(self, name, default=None):
            return self.json.get(name, default)

        def put_json(self, name, obj):
            self.json[name] = obj

    page = {"status": "000", "total_page": 1, "list": [{"corp_code": "00001", "rcept_no": "20160318000001",
                                                        "rcept_dt": "20160318", "report_nm": "사업보고서 (2015.12)"}]}
    calls = []

    def fetch(url, params=None, headers=None, timeout=None):
        calls.append(1)
        return Response(200, json.dumps(page).encode(), {})
    st = Store()
    a = R.filings(fetch, "KEY", 2016, 2016, log=QUIET, sleep=NOSLEEP, cache=st)
    n1 = len(calls)
    b = R.filings(fetch, "KEY", 2016, 2016, log=QUIET, sleep=NOSLEEP, cache=st)
    assert a == b and len(calls) == n1                                   # 두 번째는 호출 0
    assert "kr/revisions/filings-all-2016.json" in st.json

    this_year = date.today().year
    R.filings(fetch, "KEY", this_year, this_year, log=QUIET, sleep=NOSLEEP, cache=st)
    assert f"kr/revisions/filings-all-{this_year}.json" not in st.json   # 올해는 저장 안 함


def _xbrl_zip(tags):
    import io
    import zipfile
    body = '<xbrl xmlns:ifrs="http://x/ifrs" xmlns:dart="http://x/dart"><context id="c1"/>' + "".join(f"<{t}>1</{t}>" for t in tags) + "</xbrl>"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("entity00000001_2012-12-31.xbrl", body)
        z.writestr("entity00000001_2012-12-31.xsd", "<schema/>")
    return buf.getvalue()


def test_old_fund_probe_counts_xbrl_availability_without_codes():
    """2015 전 재무 자료 관문: XBRL 원본 경로가 열려 있나, 주요 계정이 다 있나, 사라진 회사도 받아지나 — 건수·비율만."""
    from quant.kr import fund_old as FO
    full = _xbrl_zip(["ifrs:Revenue", "dart:OperatingIncomeLoss", "ifrs:ProfitLoss", "ifrs:Equity", "ifrs:Assets"])
    assert FO.concepts_in(full) == {"instance": True, "contexts": 1, "revenue": 1, "op_income": 1, "net_income": 1, "equity": 1, "assets": 1}
    assert FO.concepts_in(_xbrl_zip(["ifrs:Assets"]))["revenue"] == 0 and FO.concepts_in(b"PK-broken") == {"instance": False}
    assert FO.reprt_code("사업보고서 (2012.12)") == "11011" and FO.reprt_code("분기보고서 (2012.09)") == "11014" and FO.reprt_code("기타") is None

    listing = [{"corp_code": f"{i:08d}", "rcept_no": f"2012040100{i:04d}", "rcept_dt": "20120401", "report_nm": "사업보고서 (2011.12)"} for i in range(1, 9)]
    listing.append({"corp_code": "00000001", "rcept_no": "20120601000099", "rcept_dt": "20120601", "report_nm": "[기재정정]사업보고서 (2011.12)"})
    seen = []

    def fetch(url, params=None, headers=None, timeout=None):
        p = dict(params or {})
        if url.endswith("list.json"):
            first = p["bgn_de"] == "20120401"
            return Response(200, json.dumps({"status": "000" if first else "013", "total_page": 1, "list": listing if first else []}), b"")
        seen.append(p)
        gone = int(p["rcept_no"][-4:]) >= 5                              # 뒤쪽 회사(사라진 쪽)는 파일이 없다
        return Response(200, "", b"<result><status>014</status><message>no file</message></result>" if gone else full)

    logs = []
    out = FO.probe(fetch, "KEY", 2012, 20, {f"{i:08d}" for i in range(1, 5)}, log=logs.append, sleep=NOSLEEP)
    assert out["표본"] == 8 and out["그중 원본"] == 8 and out["정기보고서(접수 기준)"] == 9          # 정정 보고서는 표본에서 뺀다
    assert out["XBRL 원본을 받은 비율"] == 0.5 and out["응답 상태"] == {"000": 4, "014": 4}
    assert out["살아남은 회사"]["받은 비율"] == 1.0 and out["사라진 회사"]["받은 비율"] == 0.0 and out["생존 편향 차이"] == 1.0
    assert not out["pass"]                                               # 받는 비율도, 생존 편향 차이도 관문 밖
    assert all(p["reprt_code"] == "11011" for p in seen)
    text = json.dumps(out, ensure_ascii=False) + "".join(logs)
    assert "0000000" not in text and "20120401000" not in text           # 고유번호·접수번호는 결과물에 없다
    assert [r["rcept"] for r in FO.sample([{"rcept": "b", "name": "사업보고서 (2011.12)", "revised": False},
                                           {"rcept": "a", "name": "사업보고서 (2011.12)", "revised": True}], 5)] == ["b"]



def test_filings_ask_all_corp_classes_so_delisted_companies_are_included():
    """법인 구분(Y·K)은 '지금' 기준이라 상장폐지된 회사는 E(기타)다. 구분을 걸면 사라진 회사의 공시가 통째로 빠진다 → 걸지 않고, 종목코드가 있었던 회사만 남긴다."""
    listing = [{"corp_code": "00000001", "corp_cls": "Y", "rcept_no": "20160318000001", "rcept_dt": "20160318", "report_nm": "사업보고서 (2015.12)"},
               {"corp_code": "00000002", "corp_cls": "E", "rcept_no": "20160318000002", "rcept_dt": "20160318", "report_nm": "사업보고서 (2015.12)"},   # 상장폐지된 회사
               {"corp_code": "00000009", "corp_cls": "E", "rcept_no": "20160318000009", "rcept_dt": "20160318", "report_nm": "사업보고서 (2015.12)"}]   # 종목코드가 없던 비상장 회사
    seen = []

    def fetch(url, params=None, headers=None, timeout=None):
        p = dict(params or {})
        seen.append(p)
        first = p["bgn_de"] == "20160101"
        return Response(200, json.dumps({"status": "000" if first else "013", "total_page": 1, "list": listing if first else []}), b"")
    rows = R.filings(fetch, "KEY", 2016, 2016, log=QUIET, sleep=NOSLEEP, keep={"00000001", "00000002"})
    assert all("corp_cls" not in p for p in seen)                        # 법인 구분을 걸지 않는다
    assert [r["corp"] for r in rows] == ["00000001", "00000002"]         # 사라진 회사는 남고, 종목코드가 없던 회사는 빠진다
    assert [r["cls"] for r in rows] == ["Y", "E"]
    assert len(R.filings(fetch, "KEY", 2016, 2016, log=QUIET, sleep=NOSLEEP)) == 3    # keep을 안 주면 전부
