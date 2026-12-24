"""KRX 시세 수집·DART 정정공시 대조 테스트: 가짜 응답만(인터넷·DB 접속 없음)."""
import json
from datetime import date

import pytest

from quant.ingest.http import HttpError, Response
from quant.ingest.krx import FIELDS, MARKETS, day_rows, num, probe, raw_day
from quant.kr import krx_backfill as KB
from quant.kr import krx_index as KI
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
        return Response(200, json.dumps({"OutBlock_1": [krx_row("TEST01", BAS_DD="20150616")]}).encode(), {})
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
    pages = {1: {"status": "000", "total_page": 2, "total_count": 2, "list": [{"corp_code": "00001", "rcept_no": "20240318000001", "rcept_dt": "20240318",
                                                            "report_nm": "사업보고서 (2023.12)"}]},
             2: {"status": "000", "total_page": 2, "total_count": 2, "list": [{"corp_code": "00001", "rcept_no": "20240520000001", "rcept_dt": "20240520",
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

    page = {"status": "000", "total_page": 1, "total_count": 1, "list": [{"corp_code": "00001", "rcept_no": "20160318000001",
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


def _xbrl_zip(*instances):
    """인스턴스 문서 여러 개가 든 가짜 XBRL ZIP. instances: 문서마다의 요소 이름 목록."""
    import io
    import zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for i, tags in enumerate(instances):
            body = ('<xbrl xmlns:ifrs="http://x/ifrs" xmlns:dart="http://x/dart" xmlns:kgaap="http://x/kgaap" xmlns:ext="http://x/ext"><context id="c1"/>'
                    + "".join(f"<{t}>1</{t}>" for t in tags) + "</xbrl>")
            z.writestr(f"entity00000001_2012-12-31_{i}.xbrl", body)
        z.writestr("entity00000001_2012-12-31.xsd", "<schema/>")
    return buf.getvalue()


FULL = ["ifrs:Revenue", "dart:OperatingIncomeLoss", "ifrs:ProfitLoss", "ifrs:Equity", "ifrs:Assets"]
NO_FILE = b"<result><status>014</status><message>no file</message></result>"


def _dart(listing, xbrl):
    """가짜 OpenDART: 공시 목록은 접수일이 물은 구간에 드는 줄만, XBRL은 xbrl(params) → 바이트. 물은 XBRL 요청을 seen에 모은다."""
    seen = []

    def fetch(url, params=None, headers=None, timeout=None):
        p = dict(params or {})
        if url.endswith("list.json"):
            rows = [r for r in listing if p["bgn_de"] <= r["rcept_dt"] <= p["end_de"]]
            return Response(200, json.dumps({"status": "000" if rows else "013", "total_page": 1, "total_count": len(rows), "list": rows}), b"")
        seen.append(p)
        return Response(200, "", xbrl(p))
    return fetch, seen


def _no_ids(text):
    """결과물에 고유번호(8자리)·접수번호(14자리)가 따로 떨어진 숫자로 없나. 소수의 긴 자릿수(0.30000000000000004)는 세지 않는다."""
    import re
    return not re.findall(r"(?<![\d.])(?:\d{8}|\d{14})(?!\d)", text)


def _filing(corp, name, day="20120401"):
    return {"corp_code": f"{corp:08d}", "rcept_no": f"{day}00{corp:04d}", "rcept_dt": day, "report_nm": name}


def test_old_fund_gate_counts_only_listed_candidate_size_filings():
    """2015 전 재무 자료 관문: 실험이 쓰는 것은 상장 중이고 후보 크기인 회사의 재무뿐이다 — 상장폐지 뒤에 낸 보고서나 문턱 아래 회사의 보고서에
    XBRL이 없는 것을 관문에 넣지 않는다. 다른 보기(상장 중 전체·1차처럼 전부·금융업 제외)도 함께 낸다. 결과물에는 건수·비율만."""
    from quant.kr import fund_old as FO
    listing = [_filing(i, "사업보고서 (2011.12)") for i in (1, 2, 3, 4, 5, 6, 7, 8, 11)]
    listing.append({**_filing(1, "[기재정정]사업보고서 (2011.12)", "20120601"), "rcept_no": "20120601000099"})
    full = _xbrl_zip(FULL)
    fetch, seen = _dart(listing, lambda p: NO_FILE if int(p["rcept_no"][-4:]) in (6, 7, 8, 11) else full)
    corp = lambda i: f"{i:08d}"  # noqa: E731
    listed = {"2012-04": {**{corp(i): True for i in (1, 2, 3, 4, 11)}, corp(5): False, corp(6): False}}   # 7·8은 이미 상장폐지, 5·6은 문턱 아래
    alive = {corp(i) for i in (1, 2, 3, 5, 11)}
    logs = []
    out = FO.probe(fetch, "KEY", 2012, 20, alive, log=logs.append, sleep=NOSLEEP, listed=listed,
                   sectors={**{corp(i): "26410" for i in range(1, 9)}, corp(11): "64110"}, cover={"사라진 종목 중 아는 비율": 1.0})
    assert out["정기보고서(접수 기준)"] == 10 and out["그중 원본"] == 9                              # 정정 보고서는 표본에서 뺀다
    assert out["모집단"] == {"상장 아님·사라짐": 2, "상장 중·작음·사라짐": 1, "상장 중·작음·살아남음": 1, "상장 중·후보 크기·사라짐": 1, "상장 중·후보 크기·살아남음": 4}
    assert out["표본"]["상장 아님·사라짐"] == {"건수": 2, "받은 비율": 0.0, "주요 계정 5개": 0.0}      # 따로 세되 관문에는 넣지 않는다
    gate = out["관문"]
    assert out["관문 정의"].startswith("상장 중·후보 크기") and gate["살아남음"]["받은 비율"] == 0.75 and gate["사라짐"]["받은 비율"] == 1.0
    assert gate["차이"] == pytest.approx(-0.25) and gate["차이 표준오차"] == pytest.approx((0.75 * 0.25 / 4) ** 0.5)
    assert gate["받은 비율(모집단 가중)"] == pytest.approx(0.8) and gate["주요 계정 5개(모집단 가중)"] == pytest.approx(0.8)
    assert not out["pass"]                                                # 금융업까지 넣은 관문은 차이가 10%p 밖
    ex = out["관문·금융업 제외(참고)"]
    assert ex["살아남음"] == {"모집단": 3, "표본": 3, "받은 비율": 1.0, "주요 계정 5개": 1.0} and ex["차이"] == 0.0 and ex["pass"]   # 참고일 뿐 관문은 아니다
    allon = out["상장 중 전체(참고)"]
    assert allon["살아남음"]["받은 비율"] == pytest.approx(0.8) and allon["사라짐"]["받은 비율"] == pytest.approx(0.5)   # 층을 모집단 크기로 가중
    assert allon["차이 표준오차"] == pytest.approx(((4 / 5) ** 2 * 0.75 * 0.25 / 4) ** 0.5)
    assert out["1차처럼 전부(참고)"]["사라짐"]["받은 비율"] == pytest.approx(0.25) and out["1차처럼 전부(참고)"]["차이"] == pytest.approx(0.55)
    assert out["관문 표본 나눠 보기"]["금융업"] == {"표본": 1, "받은 비율": 0.0} and out["관문 표본 나눠 보기"]["업종 모름"]["표본"] == 0
    assert out["관문 표본 나눠 보기"]["보고서 종류"] == {"사업보고서": {"표본": 5, "받은 비율": 0.8}}
    assert out["응답 상태"] == {"000": 5, "014": 4} and out["다른 보고서 코드로 다시 물은 건수"] == 4 and out["그렇게 받은 건수"] == 0
    assert out["멈춤"] is None and out["시세 종목 → 고유번호 연결"] == {"사라진 종목 중 아는 비율": 1.0}
    text = json.dumps(out, ensure_ascii=False) + "".join(logs)
    assert _no_ids(text) and not _no_ids('"00000001"') and not _no_ids("20120401000001")   # 고유번호·접수번호는 결과물에 없다(검사 자체도 확인)
    summary = next(line for line in logs if "요약 — 관문" in line)
    assert "요약 — 관문[상장 중·후보 크기" in summary and "차이 -25.0%p" in summary and "미달" in summary

    # 상장 여부를 모르면(시세 파일 없음) 전부를 한 층으로 보고, 그렇게 봤다고 적는다
    out2 = FO.probe(fetch, "KEY", 2012, 20, alive, log=QUIET, sleep=NOSLEEP)
    assert out2["관문 정의"].startswith("상장 여부 모름 전부") and out2["관문"]["사라짐"]["받은 비율"] == 0.25 and not out2["pass"]
    assert [r["rcept"] for r in FO.sample([{"rcept": "b", "name": "사업보고서 (2011.12)", "revised": False},
                                           {"rcept": "a", "name": "사업보고서 (2011.12)", "revised": True}], 5)] == ["b"]


def test_old_fund_probe_does_not_count_errors_as_missing_files():
    """키·호출 한도 같은 오류는 '파일 없음'이 아니다 — 한도(020)가 오면 멈추고 판정하지 않는다. 연결 실패는 표본에서 빼고 센다."""
    from quant.kr import fund_old as FO
    full = _xbrl_zip(FULL)
    limit = b"<result><status>020</status><message>limit</message></result>"
    listing = [_filing(i, "사업보고서 (2011.12)") for i in (1, 2, 3)]
    fetch, _ = _dart(listing, lambda p: limit)
    out = FO.probe(fetch, "KEY", 2012, 20, {"00000001"}, log=QUIET, sleep=NOSLEEP)
    assert out["멈춤"] == "020" and out["응답 상태"] == {"020": 1} and not out["pass"] and sum(v["건수"] for v in out["표본"].values()) == 0

    def flaky(url, params=None, headers=None, timeout=None):
        if url.endswith("list.json"):
            return fetch(url, params, headers, timeout)
        return Response(404, "", b"") if params["rcept_no"].endswith("0002") else Response(200, "", full)
    out = FO.probe(flaky, "KEY", 2012, 20, {"00000001", "00000002", "00000003"}, log=QUIET, sleep=NOSLEEP)
    assert out["응답 상태"] == {"000": 2, "연결 실패": 1} and out["관문"]["살아남음"] == {"모집단": 3, "표본": 2, "받은 비율": 1.0, "주요 계정 5개": 1.0}

    calls = iter([NO_FILE, limit])                                       # 다시 묻다가 한도가 오면 그 상태를 돌려준다
    assert FO.xbrl_any(lambda u, p=None, h=None, t=None: Response(200, "", next(calls)), "KEY", "x", "11011", sleep=NOSLEEP) == (None, "020", 1, False)


def test_old_fund_probe_asks_with_the_right_report_code_and_retries_others():
    """보고서 코드는 기간의 '달'이 아니라 보고서 종류와 결산월로 정한다(3월 결산 회사의 12월 분기보고서는 3분기). 그래도 '파일 없음'이면 다른 코드로 물어 본다."""
    from quant.kr import fund_old as FO
    assert FO.reprt_code("사업보고서 (2012.12)") == "11011" and FO.reprt_code("분기보고서 (2012.09)") == "11014" and FO.reprt_code("기타") is None
    assert FO.reprt_code("사업보고서 (2012.03)", "03") == "11011" and FO.reprt_code("반기보고서 (2012.09)", "03") == "11012"
    assert FO.reprt_code("분기보고서 (2012.06)", "03") == "11013" and FO.reprt_code("분기보고서 (2011.12)", "03") == "11014"
    assert FO.reprt_code("분기보고서 (2012.06)") == "11012"               # 결산월을 모르면 달로 짐작한다(틀리면 다른 코드로 다시 묻는다)
    listing = [_filing(9, "분기보고서 (2011.12)", "20120214"), _filing(9, "사업보고서 (2012.03)", "20120629"), _filing(10, "분기보고서 (2012.06)", "20120814")]
    assert FO.fy_ends([{"corp": "00000009", "name": "사업보고서 (2012.03)"}, {"corp": "00000010", "name": "분기보고서 (2012.06)"}]) == {"00000009": "03"}
    want = {"201202140000" + "09": "11014", "201206290000" + "09": "11011", "201208140000" + "10": "11013"}
    full = _xbrl_zip(FULL)
    fetch, seen = _dart(listing, lambda p: full if want[p["rcept_no"]] == p["reprt_code"] else NO_FILE)
    out = FO.probe(fetch, "KEY", 2012, 20, {"00000009", "00000010"}, log=QUIET, sleep=NOSLEEP)
    asked = {}
    for p in seen:
        asked.setdefault(p["rcept_no"], []).append(p["reprt_code"])
    assert asked["20120214000009"] == ["11014"] and asked["20120629000009"] == ["11011"]            # 결산월로 맞는 코드를 한 번에 묻는다
    assert asked["20120814000010"] == ["11012", "11011", "11013"]                                   # 결산월을 모르는 회사는 다른 코드로 받았다
    assert out["다른 보고서 코드로 다시 물은 건수"] == 1 and out["그렇게 받은 건수"] == 1 and out["응답 상태"] == {"000": 2, "014": 1}
    assert out["관문"]["살아남음"]["받은 비율"] == 1.0
    assert out["관문 표본 나눠 보기"]["12월 결산 아님"] == {"표본": 2, "받은 비율": 1.0}
    assert out["관문 표본 나눠 보기"]["보고서 종류"] == {"사업보고서": {"표본": 1, "받은 비율": 1.0}, "분기보고서": {"표본": 2, "받은 비율": 1.0}}


def test_old_fund_probe_reads_every_instance_and_names_candidates_by_company():
    """ZIP 안 인스턴스 문서를 전부 합쳐 본다(재무상태표와 손익계산서가 다른 문서에 있을 수 있다). 못 찾은 계정은 후보 요소 이름을 **회사 수**로 세어 적되,
    한 회사만 쓰는 이름은 적지 않고 긴 숫자(회사 고유번호)는 가린다."""
    from quant.kr import fund_old as FO
    split = _xbrl_zip(["ifrs:Equity", "ifrs:Assets"], ["ifrs:Revenue", "dart:OperatingIncomeLoss", "ifrs:ProfitLoss"])
    assert FO.concepts_in(split) == {"instance": True, "files": 2, "contexts": 2, "revenue": 1, "op_income": 1, "net_income": 1, "equity": 1, "assets": 1}
    assert FO.concepts_in(_xbrl_zip(["ifrs:Assets"]))["revenue"] == 0 and FO.concepts_in(b"PK-broken") == {"instance": False}
    assert FO.candidates(["Sales", "entity00000002_Sales", "Assets"], ["revenue"]) == {"revenue": {"Sales", "entity#_Sales"}}

    rest = ["dart:OperatingIncomeLoss", "ifrs:ProfitLoss", "ifrs:Equity", "ifrs:Assets"]
    files = {1: _xbrl_zip(["kgaap:Sales", "ext:entity00000001_WidgetSalesOnlyHere"] + rest), 2: _xbrl_zip(["kgaap:Sales", "ext:entity00000002_udf_Sales"] + rest),
             3: _xbrl_zip(["kgaap:Sales", "ext:entity00000003_udf_Sales"] + rest), 4: split}
    listing = [_filing(i, "사업보고서 (2011.12)") for i in range(1, 5)] + [_filing(1, "반기보고서 (2012.06)", "20120814")]
    fetch, _ = _dart(listing, lambda p: files[int(p["rcept_no"][-4:])])
    logs = []
    out = FO.probe(fetch, "KEY", 2012, 20, {f"{i:08d}" for i in range(1, 5)}, log=logs.append, sleep=NOSLEEP)
    assert out["인스턴스 문서 수(3은 3개 이상)"] == {1: 4, 2: 1}
    shares = out["계정별 있는 비율(관문 표본 중 받은 것)"]
    assert shares["revenue"] == pytest.approx(0.2) and shares["assets"] == 1.0
    names = out["못 찾은 계정의 후보 이름(회사 수)"]
    assert names["revenue"] == {"Sales": 3} and names["assets"] == {}       # 회사 1의 보고서 2건은 한 번만 센다. 한두 회사만 쓰는 이름은 적지 않는다
    text = json.dumps(out, ensure_ascii=False) + "".join(logs)
    assert "WidgetSalesOnlyHere" not in text and _no_ids(text)


class _PxStore:
    """R2 대신: 달별 시세(날짜·종목코드·시가총액·거래대금)와 목록 파일. 인터넷·R2 접속 없음."""
    def __init__(self, months, corp=None):
        import pandas as pd
        self.frames = {f"kr/px/{ym}.parquet": pd.DataFrame(rows, columns=["date", "code", "mcap", "value"]) for ym, rows in months.items()}
        if corp is not None:
            self.frames["kr/corp/0.parquet"] = pd.DataFrame(corp)
        self.json = {"kr/px/manifest.json": {ym: {} for ym in months}}

    def get_frame(self, name):
        return self.frames.get(name)

    def get_json(self, name, default=None):
        return self.json.get(name, default)


def test_listed_by_month_marks_candidate_size_and_reports_codes_with_no_company_id():
    """상장 여부는 '접수한 달에 시세 줄이 있었나'로, 크기는 그달 마지막 시가총액과 하루 평균 거래대금(실험의 후보 문턱)으로 가린다.
    고유번호를 모르는 종목의 회사는 표본에 들어오지 못하므로 그 비율을 함께 낸다(특히 사라진 종목 쪽)."""
    import pandas as pd

    from quant.kr import fund_old as FO
    codes = {"TEST10": "00000001", "TEST20": "00000002", "TEST30": "00000003"}
    store = _PxStore({"2012-03": [("2012-03-02", "TEST10", 9e10, 4e8), ("2012-03-30", "TEST10", 2e11, 8e8), ("2012-03-30", "TEST20", 5e10, 9e9),
                                  ("2012-03-30", "TEST40", 3e11, 9e9), ("2012-03-30", "TEST15", 3e11, 9e9)],
                      "2012-04": [("2012-04-30", "TEST10", 2e11, 9e8), ("2012-04-30", "TEST30", 3e11, 1e8)],
                      "2026-11": [("2026-11-27", "TEST10", 2e11, 9e8), ("2026-11-27", "TEST30", 3e11, 9e8)]},
                     corp={"code": ["TEST10", "TEST20"], "corp_code": ["00000001", "00000002"], "induty_code": ["26410", None]})
    alive = FO.alive_codes(store)
    assert alive == {"TEST10", "TEST30"} and FO.alive_corps(store, codes) == {"00000001", "00000003"}
    listed, cover = FO.listed_by_month(store, 2012, codes, alive)
    assert listed == {"2012-03": {"00000001": True, "00000002": False}, "2012-04": {"00000001": True, "00000003": False}}   # 마지막 시가총액·평균 거래대금으로 가린다
    assert cover == {"시세가 있던 종목(끝자리 0)": 4, "그중 고유번호를 아는 비율": 0.75, "지금도 있는 종목": 2, "지금도 있는 종목 중 아는 비율": 1.0,
                     "사라진 종목": 2, "사라진 종목 중 아는 비율": 0.5}          # 우선주(끝자리 5)는 세지 않는다. 사라진 TEST40은 고유번호를 모른다
    assert FO.listed_by_month(store, 2011, codes, alive)[0] is None       # 시세 파일이 없으면 상장 여부를 가리지 못한다
    assert FO.big_codes(pd.DataFrame({"code": ["TEST10"]})) == {}         # 시가총액·거래대금 열이 없으면 크기를 모른다
    r = {"corp": "00000002", "rcept_dt": "20120330", "rcept": "x"}
    assert FO.stratum(r, listed, {"00000001"}) == ("상장 중", "작음", "사라짐")
    assert FO.stratum({**r, "corp": "00000001"}, listed, {"00000001"}) == ("상장 중", "후보 크기", "살아남음")
    assert FO.stratum({**r, "rcept_dt": "20120402"}, listed, {"00000001"}) == ("상장 아님", "-", "사라짐")
    assert FO.stratum({**r, "rcept_dt": "20120702"}, listed, None) == ("상장 여부 모름", "-", "생존 모름")
    assert FO.stratum(r, {"2012-03": {"00000002": None}}, None)[1] == "크기 모름" and FO.label(("상장 아님", "-", "사라짐")) == "상장 아님·사라짐"
    assert FO.sectors(store) == {"00000001": "26410"}                     # 업종 코드가 없는 회사는 '모름'으로 남는다


def test_fund_xbrl_universe_keeps_non_financial_companies_that_were_ever_candidates():
    """받을 회사: 2011~2019 어느 달이든 후보 크기였던 회사 가운데 금융·보험업(KSIC 64~66)이 아닌 회사. 지금 살아 있는지와 무관. 한 번 만들면 다시 쓴다."""
    from quant.kr import fund_xbrl as FX
    codes = {"TEST10": "00000001", "TEST20": "00000002", "TEST30": "00000003", "TEST40": "00000004"}
    store = _PxStore({"2011-03": [("2011-03-31", "TEST10", 2e11, 9e8), ("2011-03-31", "TEST20", 2e11, 9e8), ("2011-03-31", "TEST40", 5e10, 9e8)],
                      "2018-06": [("2018-06-29", "TEST30", 3e11, 9e8)]})
    store.json["kr/px/manifest.json"] = {}
    saved = {}
    store.put_json = lambda name, obj: saved.__setitem__(name, obj)
    logs = []
    got = FX.universe(store, codes, {"00000001": "26410", "00000002": "64110"}, years=range(2011, 2020), log=logs.append)
    assert got == {"00000001", "00000003"}                                # 은행(64)은 빼고, 업종을 모르는 회사(3)는 넣는다. 4는 문턱 아래
    rec = saved["kr/fund_xbrl/corps.json"]
    assert rec["후보 크기였던 회사"] == 3 and rec["금융업 제외"] == 1 and rec["업종 모름(넣음)"] == 1 and _no_ids(logs[0])
    store.json["kr/fund_xbrl/corps.json"] = rec
    store.frames.clear()
    assert FX.universe(store, codes, {}, years=range(2011, 2020)) == got    # 다시 쓸 때는 시세를 읽지 않는다


def test_fund_backfill_mode_rules():
    """2015 전: reports 0이면 점검, 1 이상이면 XBRL로 만들기. 2015년부터: 받을 것이 없게 연도를 줄 때만 점검 — 매주 도는 작업에서는 하지 않는다."""
    from quant.kr.fund_backfill import mode_of
    assert mode_of(2012, 0, 0, "kr-data") == "probe" and mode_of(2012, 8, 0, "kr-data") == "xbrl" and mode_of(2012, 8, 0, "kr-fund-backfill") == "api"
    assert mode_of(2015, 8, 0, "kr-data") == "xbrl" and mode_of(2015, 0, 0, "kr-data") == "probe" and mode_of(2016, 8, 0, "kr-data") == "xbrl" and mode_of(2017, 8, 0, "kr-data") == "api"
    assert mode_of(2017, 0, 0, "kr-data") == "prelim" and mode_of(2017, 0, 0, None) == "prelim" and mode_of(2016, 0, 0, "kr-data") == "probe"
    assert mode_of(2017, 8, 0, "kr-data") == "api" and mode_of(2017, 0, 500, "kr-data") == "api"
    assert mode_of(2019, 0, 0, "kr-fund-backfill") == "api" and mode_of(0, 0, 0, "kr-data") == "api"


class _MemStore:
    """R2 대신: 이름 → JSON·데이터프레임(메모리). 인터넷·R2 접속 없음."""
    def __init__(self):
        self.json, self.frames = {}, {}

    def get_json(self, name, default=None):
        return self.json.get(name, default)

    def put_json(self, name, obj):
        self.json[name] = json.loads(json.dumps(obj, ensure_ascii=False))

    def get_frame(self, name):
        return self.frames.get(name)

    def put_frame(self, name, df):
        self.frames[name] = df.copy()


def test_fund_xbrl_rows_match_the_api_row_shape():
    """보고서 하나의 고른 값 → `dart.to_rows`와 같은 열. 3분기는 3개월과 9개월 누적, 사업보고서는 12개월, 재무상태는 그 시점."""
    from quant.kr import fund_xbrl as FX
    r = {"corp": "00000001", "rcept": "20121114000001", "rcept_dt": "20121114", "name": "분기보고서 (2012.09)", "revised": False}
    vals = {("revenue", "3m"): 1e9, ("revenue", "9m"): 2.9e9, ("equity", "at"): 5e9, ("op_income", "12m"): 7.0}
    rows = FX.rows_of(r, "TEST10", "11014", "CFS", vals)
    got = {(x["concept"], x["fiscal_period"], x["period_start"], x["period_end"]): x["value"] for x in rows}
    assert got == {("revenue", "2012Q3", "2012-07-01", "2012-09-30"): 1e9, ("revenue", "2012Q3누적", "2012-01-01", "2012-09-30"): 2.9e9,
                   ("equity", "2012Q3", None, "2012-09-30"): 5e9}                 # 분기보고서의 12개월 값은 쓰지 않는다
    assert {x["filed_date"] for x in rows} == {"2012-11-14"} and {x["source"] for x in rows} == {"xbrl"} and rows[0]["form"] == "3분기보고서"
    fy = FX.rows_of({**r, "name": "[기재정정]사업보고서 (2012.12)", "revised": True}, "TEST10", "11011", "none",
                    {("revenue", "12m"): 4e9, ("revenue", "3m"): 1.1e9, ("assets", "at"): 9e9})
    assert [(x["concept"], x["period_start"], x["value"], x["revised"]) for x in fy] == [("assets", None, 9e9, True), ("revenue", "2012-01-01", 4e9, True)]
    assert FX.rows_of(r, "TEST10", "11014", None, {}) == []


def test_fund_xbrl_build_resumes_stops_at_the_call_budget_and_loads_like_api_rows():
    """접수된 원본 보고서를 차례로 받아 쌓는다(정정은 받지 않음 — 설계 #188): 상장 중이던 회사만, 호출 상한에서 멈추고 다시 돌리면 이어서, 한도 오류면 저장하고 멈춘다."""
    from quant.kr import fund_xbrl as FX
    listing = [_filing(i, "분기보고서 (2012.09)", "20121114") for i in (1, 2, 3, 4)] + [_filing(1, "사업보고서 (2012.12)", "20130329")]
    listing += [{**_filing(1, "[기재정정]분기보고서 (2012.09)", "20121220"), "rcept_no": "20121220000091"}]
    q3, fy = _q3_instance(), _instance({"FY": ("2012-01-01", "2012-12-31", []), "E": (None, "2012-12-31", [])},
                                       [("ifrs:Revenue", "FY", "4000000000"), ("ifrs:Assets", "E", "9500000000")])
    state = {"limit": False}

    def xbrl(p):
        if state["limit"]:
            return b"<result><status>020</status><message>limit</message></result>"
        if p["rcept_no"].startswith("2013"):
            return fy
        return NO_FILE if p["rcept_no"].endswith("0003") else q3
    fetch, seen = _dart(listing, xbrl)
    store = _MemStore()
    codes = {"TEST10": "00000001", "TEST20": "00000002", "TEST30": "00000003", "TEST40": "00000004"}
    listed = {"2012-11": {"00000001": True, "00000002": True, "00000003": False}, "2012-12": {"00000001": True}}   # 4는 이미 상장폐지
    logs = []
    res = FX.build_year(fetch, store, "KEY", 2012, codes, max_calls=2, log=logs.append, sleep=NOSLEEP, listed=listed)
    assert res["만들 보고서"] == 3 and res["이번에 끝낸 보고서"] == 2 and res["남은 보고서(사실 포함)"] == 1 and res["멈춤"] == "호출 한도(이번 실행)"
    assert store.json["kr/revisions/filings-all-2012.json"]                  # 공시 목록은 해마다 받아 둔다
    res = FX.build_year(fetch, store, "KEY", 2012, codes, max_calls=100, log=logs.append, sleep=NOSLEEP, listed=listed)
    assert res["남은 보고서(사실 포함)"] == 0 and res["응답 상태(누적)"] == {"000": 2, "014": 1} and res["고른 변형(누적)"] == {"CFS": 2}
    import pandas as pd
    facts = pd.concat([store.frames[k] for k in sorted(store.frames) if k.startswith("kr/fund_xbrl/facts/2012/")])
    assert len(facts) == 12 * 2 and set(facts["element"]) >= {"Revenue", "Equity"} and set(facts["cons"]) == {"CFS", "OFS"}   # 부문별 값만 빠진다
    old_prog = dict(store.json["kr/fund_xbrl/progress-2012.json"])
    store.json["kr/fund_xbrl/progress-2012.json"] = dict(old_prog, facts_done=[])     # 사실 없이 받았던 예전 진행 → 사실만 채우러 한 번 더
    rows_before = len(store.frames["kr/fund_xbrl/filed-2012.parquet"])
    again = FX.build_year(fetch, store, "KEY", 2012, codes, max_calls=100, log=QUIET, sleep=NOSLEEP, listed=listed)
    assert again["이번에 끝낸 보고서"] == 3 and len(store.frames["kr/fund_xbrl/filed-2012.parquet"]) == rows_before   # 값 줄은 두 번 넣지 않는다
    assert again["응답 상태(누적)"] == {"000": 2, "014": 1} and again["사실 조각 파일"] == 2
    asked = [p["rcept_no"] for p in seen]
    assert len(asked) == 2 * (len(set(asked)) + 3)                            # 처음 + 사실 채우러 한 번 더(파일 없는 것만 다른 코드로 세 번씩 더)
    df = store.frames["kr/fund_xbrl/filed-2012.parquet"]
    assert set(df["code"]) == {"TEST10", "TEST20"} and df["revised"].sum() == 0 and len(df) == 6 * 2   # 정정 보고서는 받지 않는다(보고서마다 6줄)
    assert "20121220000091" not in asked
    res = FX.build_year(fetch, store, "KEY", 2012, codes, max_calls=100, log=logs.append, sleep=NOSLEEP, listed=listed)
    assert res["이번에 끝낸 보고서"] == 0 and res["호출"] == 0                # 다 끝낸 해는 묻지 않는다

    assert FX.big_corps(listed, None) == {"00000001", "00000002"} and FX.big_corps(None, None) is None
    small = FX.targets(store.json["kr/revisions/filings-all-2012.json"], listed, big={"00000001"})
    assert {x["corp"] for x in small} == {"00000001"} and len(small) == 1          # 후보 크기였던 회사만, 원본만
    fund = FX.load(store, [2012, 2013])
    assert len(fund) == 12 and str(fund["filed_date"].dtype).startswith("datetime64")
    state["limit"] = False
    res13 = FX.build_year(fetch, store, "KEY", 2013, codes, max_calls=100, log=logs.append, sleep=NOSLEEP, listed={"2013-03": {"00000001": True}})
    assert res13["만들 보고서"] == 1 and res13["줄"] == 2
    fund = FX.load(store, [2012, 2013])
    q4 = fund[(fund["code"] == "TEST10") & (fund["fiscal_period"] == "2012Q4")]
    assert list(q4["value"]) == [4e9 - 2.9e9]                                 # 4분기 = 1년 − 3분기 누적(같은 계산을 쓴다)
    assert str(q4["filed_date"].iloc[0].date()) == "2013-03-29"

    state["limit"] = True
    store2 = _MemStore()
    res = FX.build_year(fetch, store2, "KEY", 2012, codes, max_calls=100, log=QUIET, sleep=NOSLEEP, listed=listed)
    assert res["멈춤"] == "020" and res["이번에 끝낸 보고서"] == 0 and store2.json["kr/fund_xbrl/progress-2012.json"]["done"] == []
    text = "".join(logs)
    assert _no_ids(text) and "TEST10" not in text


def _instance(contexts, facts):
    """그럴듯한 XBRL 인스턴스 ZIP: contexts {id: (시작, 끝) 또는 (None, 시점), 차원 목록}, facts [(요소, 맥락 id, 값)]."""
    import io
    import zipfile
    ctx = []
    for cid, (start, end, dims) in contexts.items():
        period = f"<xbrli:startDate>{start}</xbrli:startDate><xbrli:endDate>{end}</xbrli:endDate>" if start else f"<xbrli:instant>{end}</xbrli:instant>"
        seg = "".join(f'<xbrldi:explicitMember dimension="{d}">{m}</xbrldi:explicitMember>' for d, m in dims)
        ctx.append(f'<xbrli:context id="{cid}"><xbrli:entity><xbrli:identifier scheme="http://x">TEST</xbrli:identifier>'
                   + (f"<xbrli:segment>{seg}</xbrli:segment>" if seg else "") + f"</xbrli:entity><xbrli:period>{period}</xbrli:period></xbrli:context>")
    body = ('<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance" xmlns:xbrldi="http://xbrl.org/2006/xbrldi" '
            'xmlns:ifrs="http://x/ifrs" xmlns:dart="http://x/dart" xmlns:ext="http://x/ext" xmlns:kgaap="http://x/kgaap" '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
            + "".join(ctx) + '<xbrli:unit id="KRW"><xbrli:measure>iso4217:KRW</xbrli:measure></xbrli:unit>'
            + "".join(f'<{t} contextRef="{c}" unitRef="KRW" decimals="-6">{v}</{t}>' for t, c, v in facts) + "</xbrli:xbrl>")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("entity00000001_2012-09-30.xbrl", body)
    return buf.getvalue()


AX = "ifrs:ConsolidatedAndSeparateFinancialStatementsAxis"


def _q3_instance(cons_explicit=True):
    """3분기 보고서 모양: 연결(축 없음 또는 명시적 연결)과 별도(명시적), 3개월·9개월 누적·1년 전 같은 분기·부문별 값이 섞여 있다."""
    c = [(AX, "ifrs:ConsolidatedMember")] if cons_explicit else []
    o = [(AX, "ifrs:SeparateMember")]
    contexts = {"Q3": ("2012-07-01", "2012-09-30", c), "Q3_9m": ("2012-01-01", "2012-09-30", c), "PQ3": ("2011-07-01", "2011-09-30", c),
                "END": (None, "2012-09-30", c), "Q3_O": ("2012-07-01", "2012-09-30", o), "END_O": (None, "2012-09-30", o),
                "Q3_SEG": ("2012-07-01", "2012-09-30", c + [("ifrs:SegmentsAxis", "ext:WidgetMember")])}
    facts = [("ifrs:Revenue", "Q3", "1000000000"), ("ifrs:Revenue", "Q3_9m", "2900000000"), ("ifrs:Revenue", "PQ3", "800000000"),
             ("ifrs:Revenue", "Q3_SEG", "400000000"), ("dart:OperatingIncomeLoss", "Q3", "-50000000"), ("ifrs:ProfitLoss", "Q3", "30000000"),
             ("ifrs:Equity", "END", "5000000000"), ("ifrs:Assets", "END", "9000000000"),
             ("ifrs:Revenue", "Q3_O", "700000000"), ("dart:OperatingIncomeLoss", "Q3_O", "20000000"), ("ifrs:ProfitLoss", "Q3_O", "10000000"),
             ("ifrs:Equity", "END_O", "4000000000"), ("ifrs:Assets", "END_O", "6000000000")]
    return _instance(contexts, facts)


def test_xbrl_values_pick_period_and_consolidation_like_the_api():
    """XBRL에서 다섯 계정 값을 꺼낸다: 보고서 기간 끝에 끝나는 3개월(9개월 누적도 따로)·그 시점, 부문별 값은 빼고, 연결 → 축 없음 → 별도 순서로 고른다."""
    from datetime import date

    from quant.kr import xbrl as X
    assert X.period_end("분기보고서 (2012.09)") == date(2012, 9, 30) and X.period_end("사업보고서 (2012.02)") == date(2012, 2, 29)
    assert X.span_of(date(2012, 7, 1), date(2012, 9, 30)) == "3m" and X.span_of(None, date(2012, 9, 30)) == "at"
    assert X.span_of(date(2012, 1, 1), date(2012, 6, 30)) is None       # 반기 누적(6개월)은 쓰지 않는다
    files, cands = X.candidates(_q3_instance(), "분기보고서 (2012.09)")
    assert files == 1
    assert cands[("revenue", "3m", "CFS")] == {"value": 1e9, "how": "exact", "n": 1, "rank": 0}   # 1년 전·부문별 값은 섞이지 않는다
    assert cands[("revenue", "9m", "CFS")]["value"] == 2.9e9 and cands[("op_income", "3m", "CFS")]["value"] == -5e7
    var, vals = X.choose(cands)
    assert var == "CFS" and vals[("equity", "at")] == 5e9 and vals[("revenue", "3m")] == 1e9
    var, vals = X.choose(X.candidates(_q3_instance(cons_explicit=False), "분기보고서 (2012.09)")[1])
    assert var == "none" and vals[("assets", "at")] == 9e9                # 축이 없는 값(이 축의 기본값은 연결)
    only_sep = {k: v for k, v in cands.items() if k[2] == "OFS"}
    assert X.choose(only_sep) == ("OFS", {("revenue", "3m"): 7e8, ("op_income", "3m"): 2e7, ("net_income", "3m"): 1e7,
                                          ("equity", "at"): 4e9, ("assets", "at"): 6e9})
    clash = _instance({"A": ("2012-07-01", "2012-09-30", []), "B": ("2012-07-01", "2012-09-30", [])},
                      [("ifrs:Revenue", "A", "100"), ("ifrs:Revenue", "B", "200"), ("ext:entity00000001_Revenue", "A", "300")])
    got = X.candidates(clash, "분기보고서 (2012.09)")[1][("revenue", "3m", "none")]
    assert got == {"value": None, "how": "exact", "n": 2, "rank": 0}      # 같은 자리에 다른 값 → 고르지 않는다(확장 요소는 표준 이름이 없을 때만)
    ext = _instance({"A": ("2012-07-01", "2012-09-30", [])}, [("ext:entity00000001_Revenue", "A", "300")])
    assert X.candidates(ext, "분기보고서 (2012.09)")[1][("revenue", "3m", "none")] == {"value": 300.0, "how": "suffix", "n": 1, "rank": 3}
    assert X.target_span("사업보고서 (2012.12)", "revenue") == "12m" and X.target_span("분기보고서 (2012.09)", "assets") == "at"
    assert X.close(1_000_000_000, 1_004_000_000) and not X.close(1_000_000_000, 1_010_000_000) and X.close(0.0, 0.4)


def test_xbrl_old_names_are_used_only_when_the_ifrs_name_is_missing():
    """옛 회계기준 이름(TotalAssets 등)은 IFRS 이름이 없을 때만 쓴다 — 둘 다 있으면 IFRS 이름이 이기고 모호해지지 않는다. API 값을 가진 이름도 찾아 준다."""
    from quant.kr import xbrl as X
    kgaap = _instance({"FY": ("2010-01-01", "2010-12-31", []), "E": (None, "2010-12-31", [])},
                      [("kgaap:SalesRevenue", "FY", "500"), ("kgaap:NetIncomeLossIncomeStatement", "FY", "40"), ("kgaap:TotalAssets", "E", "900"),
                       ("kgaap:TotalStockholdersEquity", "E", "300"), ("kgaap:OperatingIncomeLoss", "FY", "60")])
    var, vals = X.choose(X.candidates(kgaap, "사업보고서 (2010.12)")[1])
    assert vals == {("revenue", "12m"): 500.0, ("net_income", "12m"): 40.0, ("assets", "at"): 900.0, ("equity", "at"): 300.0, ("op_income", "12m"): 60.0}
    both = _instance({"E": (None, "2012-12-31", [])}, [("ifrs:Assets", "E", "900"), ("ext:TotalAssets", "E", "905")])
    got = X.candidates(both, "사업보고서 (2012.12)")[1][("assets", "at", "none")]
    assert got == {"value": 900.0, "how": "exact", "n": 1, "rank": 0}     # 앞선 이름만 — 값이 달라도 모호해지지 않는다
    assert X.names_with(kgaap, "사업보고서 (2010.12)", "12m", 501.0) == {"SalesRevenue"}       # 0.5% 안의 값을 가진 이름
    assert X.names_with(_instance({"E": (None, "2010-12-31", [])}, [("ext:entity00000001_Foo", "E", "7")]), "사업보고서 (2010.12)", "at", 7.0) == {"entity#_Foo"}


def test_old_fund_probe_checks_xbrl_values_against_the_api():
    """API가 있는 해에는 XBRL에서 꺼낸 값을 API 값과 맞춰 본다 — 같은 접수인지, 틀리면 다른 변형이 맞았는지까지. 값 자체는 결과물에 남기지 않는다."""
    import pandas as pd

    from quant.kr import fund_old as FO
    from quant.kr import xbrl as X
    listing = [_filing(i, "분기보고서 (2012.09)", "20121114") for i in (1, 2, 3)]
    files = {1: _q3_instance(), 2: _q3_instance(cons_explicit=False), 3: _q3_instance()}
    fetch, _ = _dart(listing, lambda p: files[int(p["rcept_no"][-4:])])
    rows = []
    for code, filed, rev in (("TEST10", "2012-11-14", 1e9), ("TEST20", "2012-11-14", 7e8), ("TEST30", "2013-01-10", 1e9)):
        rows += [{"code": code, "concept": "revenue", "period_start": "2012-07-01", "period_end": "2012-09-30", "filed_date": filed, "value": rev},
                 {"code": code, "concept": "assets", "period_start": None, "period_end": "2012-09-30", "filed_date": filed, "value": 9e9}]
    api = X.api_index([pd.DataFrame(rows), None])
    assert api[("TEST10", "revenue", date(2012, 9, 30), "3m")] == {"2012-11-14": 1e9} and ("TEST10", "assets", date(2012, 9, 30), "at") in api
    logs = []
    out = FO.probe(fetch, "KEY", 2012, 20, {f"{i:08d}" for i in (1, 2, 3)}, log=logs.append, sleep=NOSLEEP, api=api,
                   stock_of={"00000001": "TEST10", "00000002": "TEST20", "00000003": "TEST30"})
    v = out["값 꺼내기(관문 표본 중 받은 것)"]
    assert v["보고서"] == 3 and v["고른 변형"] == {"CFS": 2, "none": 1} and v["다섯 다 꺼낸 비율"] == 1.0
    m = v["API와 맞춰 보기"]["revenue"]
    assert m["API 있음"] == 3 and m["같은 접수"] == 2 and m["같음(같은 접수)"] == 1 and m["다름(같은 접수)"] == 1
    assert m["다른 변형이면 같음"] == {"OFS": 1}                           # TEST20: API는 별도 값 — 축 없는 값을 연결로 본 규칙이 틀린 경우를 잡는다
    assert m["API가 다른 접수(정정본)"] == 1 and m["그중 같음"] == 1 and m["같음 비율(같은 접수)"] == 0.5
    assert v["API와 맞춰 보기"]["assets"]["같음(같은 접수)"] == 2 and v["API와 맞춰 보기"]["equity"]["API 있음"] == 0   # 자산은 두 변형 값이 같게 넣었다
    assert m["API 값을 가진 이름(회사 수)"] == {} and v["옛 이름(뒤 순위)으로 꺼낸 것"]["assets"] == 0   # 다른 변형이 맞은 경우는 이름을 찾지 않는다(한 회사뿐이기도 하다)
    line = next(x for x in logs if "값 꺼내기 —" in x)
    assert "다섯 다 100.0%" in line and "revenue 50.0%(2건)" in line
    text = json.dumps(out, ensure_ascii=False) + "".join(logs)
    assert _no_ids(text) and "1000000000" not in text and "TEST10" not in text   # 값·종목코드는 남기지 않는다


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
        return Response(200, json.dumps({"status": "000" if first else "013", "total_page": 1, "total_count": len(listing), "list": listing if first else []}), b"")
    rows = R.filings(fetch, "KEY", 2016, 2016, log=QUIET, sleep=NOSLEEP, keep={"00000001", "00000002"})
    assert all("corp_cls" not in p for p in seen)                        # 법인 구분을 걸지 않는다
    assert [r["corp"] for r in rows] == ["00000001", "00000002"]         # 사라진 회사는 남고, 종목코드가 없던 회사는 빠진다
    assert [r["cls"] for r in rows] == ["Y", "E"]
    assert len(R.filings(fetch, "KEY", 2016, 2016, log=QUIET, sleep=NOSLEEP)) == 3    # keep을 안 주면 전부


# ------------------------------------------------------------------ KRX 백필 종료 코드·한 시장만 빈 날 (run #666 Step 4)
def _mkt_fetch(empty_market_on=None, status=200, all_empty=False, holiday=None):
    """두 시장 모두 한 줄씩 주는 가짜 KRX. empty_market_on: (시장, 날짜 8자리) 한쪽만 비움."""
    def fetch(url, params=None, headers=None, timeout=None):
        if status != 200:
            return Response(status, b"no", {})
        market = next(m for m, p in MARKETS.items() if p in url)
        if all_empty or holiday == params["basDd"] or empty_market_on == (market, params["basDd"]):
            return Response(200, json.dumps({"OutBlock_1": []}).encode(), {})
        return Response(200, json.dumps({"OutBlock_1": [krx_row("TEST01", BAS_DD=params["basDd"])]}).encode(), {})
    return fetch


def test_krx_fetch_month_one_market_empty_is_error():
    with pytest.raises(HttpError, match="한 시장만 비어 있음 2010-02-03"):
        KB.fetch_month(_mkt_fetch(("KOSDAQ", "20100203")), "2010-02", "K", NOSLEEP)
    store = _Store({"2010-01": {"rows": 1, "source": "data.go.kr"}})
    res = KB.run(_mkt_fetch(("KOSPI", "20100203")), store, "K", limit=1, log=QUIET, sleep=NOSLEEP)
    assert res["stopped"] is True and not store.frames and "2010-02" not in store.jsons["kr/px/manifest.json"]
    assert KB.fetch_month(_mkt_fetch(), "2010-02", "K", NOSLEEP)["market"].nunique() == 2


def test_krx_holiday_both_markets_empty_is_not_error():
    f = _mkt_fetch(holiday="20100203")
    df = KB.fetch_month(f, "2010-02", "K", NOSLEEP)
    assert "2010-02-03" not in set(df["date"].astype(str)) and df["market"].nunique() == 2 and len(df)
    store = _Store({"2010-01": {"rows": 1, "source": "data.go.kr"}})
    res = KB.run(f, store, "K", limit=1, log=QUIET, sleep=NOSLEEP)
    assert res["stopped"] is False and res["done"] == 1 and "2010-02" in store.jsons["kr/px/manifest.json"]


def test_krx_run_stopped_flags_and_main(monkeypatch):
    assert KB.run(_mkt_fetch(status=401), _Store(), "K", limit=2, log=QUIET, sleep=NOSLEEP)["stopped"] is True
    assert KB.run(_mkt_fetch(all_empty=True), _Store(), "K", limit=1, log=QUIET, sleep=NOSLEEP)["stopped"] is True   # 한 달 통째로 빔
    none = KB.run(_mkt_fetch(), _Store({m: {} for m in KB.todo_months({})}), "K", limit=2, log=QUIET, sleep=NOSLEEP)
    assert none["stopped"] is False and none["done"] == 0
    ok = KB.run(_mkt_fetch(), _Store(), "K", limit=1, log=QUIET, sleep=NOSLEEP)
    assert ok["stopped"] is False and ok["left"] == 119                    # limit으로 남은 것은 실패가 아니다

    def main_with(res):
        monkeypatch.setattr("sys.argv", ["krx_backfill"])
        monkeypatch.setenv("KRX_API_KEY", "가짜키")
        monkeypatch.setattr(KB, "requests_fetch", lambda: None)
        monkeypatch.setattr(KB, "R2", lambda: None)
        monkeypatch.setattr(KB, "configured", lambda: True)
        monkeypatch.setattr(KB, "run", lambda *a, **k: res)
        return KB.main()
    assert main_with({"stopped": True}) == 1 and main_with({"stopped": False}) == 0
    monkeypatch.delenv("KRX_API_KEY", raising=False)
    assert KB.main() == 0                                                  # 키 없음 건너뜀


# ------------------------------------------------------------------ out_block: 모르는 응답을 휴장일로 치지 않기 (Step 3)
def _both(body, d):
    """같은 가짜 본문을 raw(지수·ETF)와 raw_day(주식)로 읽는다."""
    def fetch(url, params=None, headers=None, timeout=None):
        return Response(200, json.dumps(body).encode(), {})
    return [lambda: KI.raw(fetch, "idx", d, "K"), lambda: raw_day(fetch, "KOSPI", d, "K")]


ROW = {"BAS_DD": "20261222", "ISU_CD": "TEST01"}


@pytest.mark.parametrize("body,expect", [
    ({"OutBlock_1": [ROW]}, [ROW]), ({"outBlock_1": ROW}, [ROW]), ({"output": [ROW]}, [ROW]),
    ({"OutBlock_1": []}, []), ({"OutBlock_1": None}, []), ({"OutBlock_1": ""}, []),
    ({"OutBlock_1": None, "output": [ROW]}, []),                    # 있는 첫 키의 값을 쓴다
])
def test_out_block_table_raw_and_raw_day(body, expect):
    for call in _both(body, date(2026, 12, 22)):
        assert call() == expect


@pytest.mark.parametrize("body", [
    [ROW], "text", {"respCode": "가짜코드", "msg": "가짜본문"}, {"OutBlock_1": 5}, {"OutBlock_1": ["글자"]}, {"OutBlock_1": "  "},
    {"OutBlock_1": [ROW, 3]}, {"OutBlock_1": True},
])
def test_out_block_table_unknown_shapes_are_errors(body):
    for call in _both(body, date(2026, 12, 22)):
        with pytest.raises(HttpError, match="응답 모양 이상"):
            call()


def test_out_block_empty_dict_depends_on_calendar():
    for d in (date(2026, 12, 25), date(2026, 12, 26)):               # 성탄절 휴장·토요일
        for call in _both({}, d):
            assert call() == []
    for call in _both({"respCode": "가짜"}, date(2026, 12, 25)):      # 휴장일이어도 다른 키가 있으면 모르는 응답
        with pytest.raises(HttpError):
            call()
    for d in (date(2026, 12, 22), date(2015, 6, 15)):                # 거래일·달력 밖 연도
        for call in _both({}, d):
            with pytest.raises(HttpError):
                call()


def test_out_block_message_hides_body_and_keys():
    body = {"respCode": "가짜코드ABCDEFG", "msg": "가짜본문글자", "OutBlock_1": 7}
    for b in (body, {k: v for k, v in body.items() if k != "OutBlock_1"}):
        for call in _both(b, date(2026, 12, 22)):
            with pytest.raises(HttpError) as e:
                call()
            m = str(e.value)
            assert "가짜" not in m and "respCode" not in m and "OutBlock_1" not in m and "2026-12-22" in m
    for call in _both({"OutBlock_1": [{"BAS_DD": "2026/12/23"}]}, date(2026, 12, 22)):   # 구분 글자는 지우고 다른 날이면 오류
        with pytest.raises(HttpError, match="다른 날"):
            call()
    for call in _both({"OutBlock_1": [{"BAS_DD": "2026/12/22"}]}, date(2026, 12, 22)):    # 같은 날이면 '/'를 지우고 정상
        assert call() == [{"BAS_DD": "2026/12/22"}]
    for call in _both({"OutBlock_1": [{"basDd": "2026-12-22"}]}, date(2026, 12, 22)):
        assert call() == [{"basDd": "2026-12-22"}]
