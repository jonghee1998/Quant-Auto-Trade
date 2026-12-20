"""KRX 지수·ETF 받기(설계 #259): 가짜 응답만, 인터넷 없음."""
from __future__ import annotations

import json
from datetime import date

import pandas as pd
import pytest

from quant.ingest.http import HttpError, Response
from quant.kr import krx_index as KI


class MemStore:
    def __init__(self):
        self.j, self.f = {}, {}

    def get_json(self, name, default=None):
        return json.loads(json.dumps(self.j[name])) if name in self.j else default

    def put_json(self, name, obj):
        self.j[name] = json.loads(json.dumps(obj))

    def get_frame(self, name):
        return self.f.get(name)

    def put_frame(self, name, df):
        self.f[name] = df.copy()


def fake_fetch(holidays=(), fail_on=None, calls=None):
    def fetch(url, params=None, headers=None):
        d = params["basDd"]
        if calls is not None:
            calls.append((url.rsplit("/", 1)[-1], d))
        assert headers == {"AUTH_KEY": "가짜키"}
        if fail_on and d == fail_on:
            return Response(401, "unauthorized")
        if d in holidays:
            return Response(200, json.dumps({"OutBlock_1": []}))
        if "kospi_dd_trd" in url:
            rows = [{"BAS_DD": d, "IDX_CLSS": "KOSPI", "IDX_NM": n, "CLSPRC_IDX": "1,234.5", "FLUC_RT": "0.5", "MKTCAP": "100"}
                    for n in ("코스피 200", "코스피 200 TR", "코스피")]
        else:
            rows = [{"BAS_DD": d, "ISU_CD": "069500", "ISU_NM": "가짜 200", "TDD_CLSPRC": "30,000", "NAV": "30,010", "FLUC_RT": "-0.1"},
                    {"BAS_DD": d, "ISU_CD": "TEST01", "ISU_NM": "가짜 미국S&P500TR", "TDD_CLSPRC": "12,000", "NAV": "12,001", "INVSTASST_NETASST_TOTAMT": "5"},
                    {"BAS_DD": d, "ISU_CD": "TEST02", "ISU_NM": "가짜 반도체", "TDD_CLSPRC": "9,000"},
                    {"BAS_DD": d, "ISU_CD": "TEST03", "ISU_NM": "가짜 200TR", "TDD_CLSPRC": "15,000", "IDX_IND_NM": "코스피 200 TR", "OBJ_STKPRC_IDX": "2,500.5"},
                    {"BAS_DD": d, "ISU_CD": "TEST04", "ISU_NM": "가짜 200TR 레버리지", "TDD_CLSPRC": "9,000", "IDX_IND_NM": "코스피 200 TR 레버리지"}]
        return Response(200, json.dumps({"OutBlock_1": rows}))
    return fetch


def test_weekdays_skip_weekends():
    ds = KI.weekdays(date(2010, 1, 4), date(2010, 1, 12))
    assert [d.day for d in ds] == [4, 5, 6, 7, 8, 11, 12]


def test_etf_keeps_only_k200_and_sp500():
    rows = KI.etf_rows(KI.raw(fake_fetch(), "etf", date(2010, 1, 4), "가짜키"), date(2010, 1, 4))
    assert {r["code"] for r in rows} == {"069500", "TEST01", "TEST03"}                 # 레버리지·다른 ETF는 버린다
    assert next(r for r in rows if r["code"] == "TEST03")["index_close"] == 2500.5     # 코스피 200 총수익 지수 값
    r = next(r for r in rows if r["code"] == "069500")
    assert r["close"] == 30000.0 and r["nav"] == 30010.0 and r["ret"] == pytest.approx(-0.001)


def test_idx_rows_parse_names_and_numbers():
    rows = KI.idx_rows(KI.raw(fake_fetch(), "idx", date(2010, 1, 4), "가짜키"), date(2010, 1, 4))
    assert {r["name"] for r in rows} == {"코스피 200", "코스피 200 TR", "코스피"} and rows[0]["close"] == 1234.5 and rows[0]["ret"] == pytest.approx(0.005)


def test_wrong_date_stops():
    def fetch(url, params=None, headers=None):
        return Response(200, json.dumps({"OutBlock_1": [{"BAS_DD": "20100105", "IDX_NM": "코스피 200", "CLSPRC_IDX": "1"}]}))
    with pytest.raises(HttpError):
        KI.raw(fetch, "idx", date(2010, 1, 4), "가짜키")


def test_run_holidays_resume_and_limit():
    st, calls = MemStore(), []
    s = KI.run(fake_fetch(holidays={"20100106"}, calls=calls), st, "가짜키", "idx", calls=3, last=date(2010, 1, 8), log=lambda *_: None, sleep=lambda *_: None)
    assert s["calls"] == 3 and s["left"] == 2 and s["holidays"] == 1 and s["stopped"] == "calls"
    man = st.get_json("kr/idx/manifest.json")
    assert man["2010-01-06"] == 0 and man["2010-01-04"] == 3
    s2 = KI.run(fake_fetch(calls=calls), st, "가짜키", "idx", calls=10, last=date(2010, 1, 8), log=lambda *_: None, sleep=lambda *_: None)
    assert s2["calls"] == 2 and s2["left"] == 0 and len(calls) == 5           # 받은 날은 다시 부르지 않는다
    df = KI.load(st, "idx")
    assert len(df) == 4 * 3 and df["date"].dt.year.unique().tolist() == [2010]


def test_run_stops_on_error_and_keeps_progress():
    st = MemStore()
    s = KI.run(fake_fetch(fail_on="20100106"), st, "가짜키", "etf", calls=10, last=date(2010, 1, 8), log=lambda *_: None, sleep=lambda *_: None)
    assert s["calls"] == 2 and s["stopped"].startswith("HttpError")
    assert sorted(st.get_json("kr/etf/manifest.json")) == ["2010-01-04", "2010-01-05"]
    assert set(st.f["kr/etf/2010.parquet"]["code"]) == {"069500", "TEST01", "TEST03"}


def test_year_files_split():
    st = MemStore()
    KI.run(fake_fetch(), st, "가짜키", "idx", calls=100, last=date(2010, 1, 8), log=lambda *_: None, sleep=lambda *_: None)
    st.j["kr/idx/manifest.json"]["2011-01-03"] = 0   # 다른 해 파일이 없어도 읽기는 된다
    assert len(KI.load(st, "idx")) == 15


def test_probe_reports_counts_only():
    logs = []
    out = KI.probe(fake_fetch(), date(2015, 6, 15), "가짜키", log=logs.append)
    assert out["idx"]["코스피 200 있음"] and out["idx"]["TR 이름 있음"] and out["etf"]["069500 있음"] and out["etf"]["S&P500 이름 ETF 수"] == 1 and out["etf"]["코스피 200 TR 추종 ETF 수"] == 1
    assert "TEST01" not in " ".join(logs) and "가짜 반도체" not in " ".join(logs)
    bad = KI.probe(fake_fetch(fail_on="20150615"), date(2015, 6, 15), "가짜키", log=lambda *_: None)
    assert "오류" in bad["idx"] and "오류" in bad["etf"]


def test_etf_names_us_list_hedge_and_holiday_step_back():
    calls = []
    base = fake_fetch(holidays={"20261127"}, calls=calls)

    def fetch(url, params=None, headers=None):
        r = base(url, params, headers)
        js = json.loads(r.text)
        if js["OutBlock_1"]:
            d = params["basDd"]
            js["OutBlock_1"] += [{"BAS_DD": d, "ISU_CD": "TEST05", "ISU_NM": "가짜 미국배당다우존스(H)"},
                                 {"BAS_DD": d, "ISU_CD": "TEST06", "ISU_NM": "가짜 테크", "IDX_IND_NM": "NASDAQ 100"}]
        return Response(200, json.dumps(js))
    st = MemStore()
    out = KI.etf_names(fetch, st, "가짜키", [date(2026, 11, 30), date(2026, 11, 28)], log=lambda *_: None, sleep=lambda s: None)
    assert out["2026-11-30"]["date"] == "2026-11-30"
    assert out["2026-11-28"]["date"] == "2026-11-26"                      # 토요일 → 금요일(휴장, 빈 응답) → 목요일
    assert [c[1] for c in calls] == ["20261130", "20261127", "20261126"]
    df = KI.load_names(st, "2026-11-30")
    assert set(df["code"]) == {"TEST01", "TEST05", "TEST06"}               # 이름의 '미국'·기초지수의 NASDAQ
    assert df.set_index("code")["hedged"].to_dict() == {"TEST01": False, "TEST05": True, "TEST06": False}
    assert KI.load_names(st, "2020-01-01") is None


def test_etf_all_keeps_everything_but_leverage_inverse():
    """15차(설계 #323): 전체 ETF 판은 레버리지·인버스만 빼고 남기며 kr/etf_all/에 따로 둔다(기존 kr/etf/는 그대로)."""
    st = MemStore()
    s = KI.run(fake_fetch(), st, "가짜키", "etf_all", calls=10, last=date(2010, 1, 5), log=lambda *_: None, sleep=lambda *_: None)
    assert s["calls"] == 2 and "kr/etf/manifest.json" not in st.j
    df = KI.load(st, "etf_all")
    assert set(df["code"]) == {"069500", "TEST01", "TEST02", "TEST03"}                 # 반도체(다른 묶음)도 남고 레버리지만 빠짐
    assert "volume" in df.columns and len(df) == 2 * 4
    assert KI.etf_all_rows([{"BAS_DD": "20100104", "ISU_CD": "TEST09", "ISU_NM": "가짜 200선물인버스2X"}], date(2010, 1, 4)) == []
