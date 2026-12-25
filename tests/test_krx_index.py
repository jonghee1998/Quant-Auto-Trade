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


# ------------------------------------------------------------------ 모르는 응답·아직 안 올라온 거래일 (Step 3)
# 2026-12-14(월)~12-22(화)는 거래일, 12-25(금)는 성탄절 휴장. 값은 모두 합성 숫자.
from quant.forecast import round10 as R10          # noqa: E402

QUIET = dict(log=lambda *_: None, sleep=lambda *_: None)
D = date


def _idx_row(d8, name="코스피 200", close="300.5"):
    return {"BAS_DD": d8, "IDX_CLSS": "KOSPI", "IDX_NM": name, "CLSPRC_IDX": close, "FLUC_RT": "0.1", "MKTCAP": "1"}


def _etf_row(d8, close="30,000", nav="30,010", value="500", code="069500"):
    return {"BAS_DD": d8, "ISU_CD": code, "ISU_NM": "가짜 200", "TDD_CLSPRC": close, "NAV": nav, "FLUC_RT": "0.1", "ACC_TRDVAL": value}


def _normal(what, d8):
    n = int(d8[4:])                                   # 월일 숫자: 날마다 값이 다르다
    if what == "idx":
        return [_idx_row(d8, close=f"{300 + n / 100}"), _idx_row(d8, "코스피", "100")]
    return [_etf_row(d8, close=f"{30000 + n}", nav=f"{30010 + n}", value=f"{1000 + n}")]


class Fake:
    """over: {(what, 'YYYYMMDD'): 줄 목록 | Response | dict(그대로 본문)}. 없으면 정상 줄."""

    def __init__(self, over=None):
        self.over, self.calls = dict(over or {}), []

    def __call__(self, url, params=None, headers=None):
        what = "idx" if "kospi_dd_trd" in url else "etf"
        d8 = params["basDd"]
        self.calls.append((what, d8))
        v = self.over.get((what, d8), _normal(what, d8))
        if isinstance(v, Response):
            return v
        return Response(200, json.dumps(v if isinstance(v, dict) else {"OutBlock_1": v}))

    def days(self, what):
        return [d for w, d in self.calls if w == what]


def _seed(st, what, upto, extra=None):
    st.j[f"kr/{what}/manifest.json"] = {d.isoformat(): 5 for d in KI.weekdays(KI.FIRST, upto)} | (extra or {})


def _man(st, what):
    return st.get_json(f"kr/{what}/manifest.json")


def _saved_days(st, what):
    df = st.f.get(f"kr/{what}/2026.parquet")
    return set() if df is None else set(df["date"])


def _go(f, st, what, last, calls=100, **kw):
    return KI.run(f, st, "가짜키", what, calls, last=last, **QUIET, **kw)


def test_run_not_ready_stops_before_gap_and_resumes():
    st = MemStore()
    _seed(st, "idx", D(2026, 12, 11))
    f = Fake({("idx", "20261221"): []})
    s = _go(f, st, "idx", D(2026, 12, 22))
    man = _man(st, "idx")
    assert s["stopped"] == "not_ready" and s["wait"] == "2026-12-21"
    assert "2026-12-21" not in man and "2026-12-22" not in man and "20261222" not in f.days("idx")
    assert {"2026-12-14", "2026-12-18"} <= _saved_days(st, "idx") and "2026-12-21" not in _saved_days(st, "idx")
    s2 = _go(Fake(), st, "idx", D(2026, 12, 22))
    assert s2["stopped"] is None and s2["wait"] is None
    assert {"2026-12-21", "2026-12-22"} <= _saved_days(st, "idx") and _man(st, "idx")["2026-12-22"] > 0


def test_run_holiday_zero_and_continue():
    st = MemStore()
    _seed(st, "idx", D(2026, 12, 24))
    f = Fake({("idx", "20261225"): []})
    s = _go(f, st, "idx", D(2026, 12, 29))
    assert s["stopped"] is None and _man(st, "idx")["2026-12-25"] == 0 and _man(st, "idx")["2026-12-28"] > 0
    assert "20261228" in f.days("idx")


def test_run_old_gap_held_and_written_zero_when_later_day_has_rows():
    st = MemStore()
    _seed(st, "idx", D(2026, 12, 10))
    logs = []
    s = KI.run(Fake({("idx", "20261211"): []}), st, "가짜키", "idx", 100, last=D(2026, 12, 22), log=logs.append, sleep=lambda *_: None)
    assert s["stopped"] is None and _man(st, "idx")["2026-12-11"] == 0 and _man(st, "idx")["2026-12-22"] > 0
    assert any("거래일인데 줄 없는 날 1일을 휴장으로 적음" in x for x in logs)


def test_run_old_gap_all_empty_stale():
    st = MemStore()
    _seed(st, "idx", D(2026, 12, 10))
    over = {("idx", d.strftime("%Y%m%d")): [] for d in KI.weekdays(D(2026, 12, 11), D(2026, 12, 22))}
    s = _go(Fake(over), st, "idx", D(2026, 12, 22))
    man = _man(st, "idx")
    assert s["stopped"] == "stale" and s["wait"] == "2026-12-11" and all(f"2026-12-{x}" not in man for x in (11, 14, 15, 16, 17, 18, 21, 22))


def test_run_boundary_six_and_seven_days():
    st = MemStore()
    _seed(st, "idx", D(2026, 12, 14))
    f = Fake({("idx", "20261215"): []})
    s = _go(f, st, "idx", D(2026, 12, 21))                        # last - d = 6일: 아직 기다린다
    assert s["stopped"] == "not_ready" and s["wait"] == "2026-12-15" and "2026-12-16" not in _man(st, "idx") and "20261216" not in f.days("idx")
    s = _go(Fake({("idx", "20261215"): []}), st, "idx", D(2026, 12, 22))   # 7일: 보류 → 뒤 날이 받아지면 0
    assert s["stopped"] is None and _man(st, "idx")["2026-12-15"] == 0 and _man(st, "idx")["2026-12-16"] > 0


def test_run_after_max_year_empty_is_not_ready():
    st = MemStore()
    _seed(st, "idx", D(2027, 12, 31))
    s = _go(Fake({("idx", "20280103"): []}), st, "idx", D(2028, 1, 4))
    assert s["stopped"] == "not_ready" and s["wait"] == "2028-01-03" and "2028-01-03" not in _man(st, "idx")
    s = _go(Fake(), st, "idx", D(2028, 1, 4))                      # 달력 밖 연도는 줄이 있으면 받은 날
    assert s["stopped"] is None and _man(st, "idx")["2028-01-03"] > 0


def test_run_calls_limit_wait_with_and_without_held():
    st = MemStore()
    _seed(st, "idx", D(2026, 12, 10))
    over = {("idx", "20261211"): [], ("idx", "20261214"): []}
    s = _go(Fake(over), st, "idx", D(2026, 12, 22), calls=2)
    assert s["stopped"] == "calls" and s["wait"] == "2026-12-11" and "2026-12-11" not in _man(st, "idx") and "2026-12-14" not in _man(st, "idx")
    st2 = MemStore()
    _seed(st2, "idx", D(2026, 12, 11))
    s = _go(Fake(), st2, "idx", D(2026, 12, 22), calls=1)
    assert s["stopped"] == "calls" and s["wait"] == "2026-12-15" and "2026-12-14" in _man(st2, "idx")


@pytest.mark.parametrize("bad", [
    _etf_row("20261218", close="-"), _etf_row("20261218", value="0"), _etf_row("20261218", nav="-"),
    _etf_row("20261218", close="31,217", nav="31,300", value="2,217"),          # 12-17과 (종가, 거래대금) 같음 = 되풀이
], ids=["종가빈값", "거래대금0", "NAV빈값", "되풀이"])
def test_etf_value_checks_not_ready(bad):
    st = MemStore()
    _seed(st, "etf", D(2026, 12, 16))
    f = Fake({("etf", "20261218"): [bad]})
    s = _go(f, st, "etf", D(2026, 12, 22))
    assert s["stopped"] == "not_ready" and s["wait"] == "2026-12-18" and "2026-12-18" not in _man(st, "etf")
    assert "2026-12-17" in _man(st, "etf") and _saved_days(st, "etf") == {"2026-12-17"} and "20261221" not in f.days("etf")
    # 7일 이상 앞이고 뒤에 정상 날이 있으며 지수 manifest에서 0이면 보류 뒤 0으로 적힌다
    st2 = MemStore()
    _seed(st2, "etf", D(2026, 12, 9))
    st2.j["kr/idx/manifest.json"] = {"2026-12-10": 0}
    st2.f["kr/etf/2026.parquet"] = pd.DataFrame([dict(date="2026-12-09", code="069500", name="가짜 200", close=31217.0, nav=1.0, ret=0.0, net_assets=None,
                                                    index_name=None, index_close=None, value=2217.0, shares=None)])   # 되풀이 사례의 앞 날
    old = dict(bad, BAS_DD="20261210")
    _go(Fake({("etf", "20261210"): [old]}), st2, "etf", D(2026, 12, 22))
    assert _man(st2, "etf")["2026-12-10"] == 0 and _man(st2, "etf")["2026-12-11"] > 0 and "2026-12-10" not in _saved_days(st2, "etf")


def test_etf_normal_row_saved_and_holiday_junk_saved_as_is():
    st = MemStore()
    _seed(st, "etf", D(2026, 12, 23))
    f = Fake({("etf", "20261225"): [_etf_row("20261225", close="-", nav="-", value="0")]})
    s = _go(f, st, "etf", D(2026, 12, 29))
    assert s["stopped"] is None and _man(st, "etf")["2026-12-24"] == 1 and _man(st, "etf")["2026-12-25"] == 1 and _man(st, "etf")["2026-12-28"] == 1
    st = MemStore()                                                   # 휴장일에 앞 날 되풀이 줄
    _seed(st, "etf", D(2026, 12, 23))
    a = _normal("etf", "20261224")[0]
    f = Fake({("etf", "20261225"): [dict(a, BAS_DD="20261225")]})
    s = _go(f, st, "etf", D(2026, 12, 29))
    assert s["stopped"] is None and _man(st, "etf")["2026-12-25"] == 1 and _man(st, "etf")["2026-12-28"] == 1


def test_idx_blank_close_not_ready_then_stale():
    over = {("idx", "20261218"): [_idx_row("20261218", close="-")]}
    st = MemStore()
    _seed(st, "idx", D(2026, 12, 17))
    s = _go(Fake(over), st, "idx", D(2026, 12, 22))
    assert s["stopped"] == "not_ready" and s["wait"] == "2026-12-18" and "2026-12-18" not in _man(st, "idx")
    st = MemStore()
    _seed(st, "idx", D(2026, 12, 17))
    f = Fake(over)
    s = _go(f, st, "idx", D(2026, 12, 30))                           # 7일 이상 앞: 줄이 있으니 휴장이 아님 → 즉시 stale
    assert s["stopped"] == "stale" and s["wait"] == "2026-12-18" and "2026-12-18" not in _man(st, "idx") and "20261221" not in f.days("idx")


def test_pre_min_year_fake_rows_saved_without_value_check():
    st = MemStore()
    s = KI.run(fake_fetch(), st, "가짜키", "etf", 10, last=date(2010, 1, 5), **QUIET)
    assert s["stopped"] is None and _man(st, "etf") == {"2010-01-04": 3, "2010-01-05": 3}


def test_etf_prev_definition():
    A = _etf_row("20261224", close="31,000", value="2,000")
    rep = _etf_row("20261228", close="31,000", value="2,000")
    junk = _etf_row("20261225", close="-", nav="-", value="0")
    over = {("etf", "20261224"): [A], ("etf", "20261225"): [junk], ("etf", "20261228"): [rep]}
    st = MemStore()                                                   # ㉠ 같은 run
    _seed(st, "etf", D(2026, 12, 23))
    s = _go(Fake(over), st, "etf", D(2026, 12, 29))
    assert s["stopped"] == "not_ready" and s["wait"] == "2026-12-28" and _man(st, "etf")["2026-12-25"] == 1 and "2026-12-28" not in _man(st, "etf")
    st = MemStore()                                                   # ㉠ 앞 run에서 저장 → 저장된 parquet에서 prev
    _seed(st, "etf", D(2026, 12, 23))
    assert _go(Fake(over), st, "etf", D(2026, 12, 25))["stopped"] is None
    s = _go(Fake(over), st, "etf", D(2026, 12, 29))
    assert s["stopped"] == "not_ready" and s["wait"] == "2026-12-28" and "2026-12-28" not in _man(st, "etf")
    # ㉡ recheck: 12-18이 0, 12-21은 이미 저장 → 12-18의 prev는 12-17(12-21이 아님)
    for same_as_prev, stopped in ((False, None), (True, "not_ready")):
        st = MemStore()
        _seed(st, "etf", D(2026, 12, 21), {"2026-12-18": 0})
        base = dict(code="069500", name="가짜 200", nav=1.0, ret=0.0, net_assets=None, index_name=None, index_close=None, shares=None)
        st.f["kr/etf/2026.parquet"] = pd.DataFrame([dict(base, date="2026-12-17", close=100.0, value=10.0), dict(base, date="2026-12-21", close=200.0, value=20.0)])
        row = _etf_row("20261218", close="100" if same_as_prev else "200", nav="1", value="10" if same_as_prev else "20")
        s = _go(Fake({("etf", "20261218"): [row]}), st, "etf", D(2026, 12, 22), recheck=7)
        assert s["stopped"] == stopped
        assert ("2026-12-18" in _man(st, "etf")) is (not same_as_prev)


def test_held_cross_check_idx_positive_missing_zero():
    def go(idx_man, what="etf"):
        st = MemStore()
        _seed(st, what, D(2026, 12, 9))
        if idx_man is not None:
            st.j["kr/idx/manifest.json"] = idx_man
        logs = []
        s = KI.run(Fake({(what, "20261210"): []}), st, "가짜키", what, 100, last=D(2026, 12, 22), log=logs.append, sleep=lambda *_: None)
        return s, st, logs
    s, st, _ = go({"2026-12-10": 4, "2026-12-11": 4})                 # ㉠ 지수가 줄을 줌 → 거래일 증명
    assert s["stopped"] == "stale" and s["wait"] == "2026-12-10" and "2026-12-10" not in _man(st, "etf") and "2026-12-11" not in _man(st, "etf")
    s, st, logs = go({"2026-12-10": 0})                               # ㉡ 지수도 0 → 임시휴장
    assert s["stopped"] is None and _man(st, "etf")["2026-12-10"] == 0 and _man(st, "etf")["2026-12-11"] > 0
    assert any("거래일인데 줄 없는 날 1일을 휴장으로 적음" in x for x in logs)
    s, st, _ = go(None)                                               # ㉢ 지수 manifest에 없음 → 모름
    assert s["stopped"] == "stale" and s["wait"] == "2026-12-10" and "2026-12-10" not in _man(st, "etf")
    s, st, _ = go(None, what="idx")                                   # ㉣ idx는 확인 없이 0
    assert s["stopped"] is None and _man(st, "idx")["2026-12-10"] == 0


def test_held_cross_check_holiday_rows_do_not_release():
    st = MemStore()
    _seed(st, "etf", D(2026, 12, 22))
    st.j["kr/idx/manifest.json"] = {"2026-12-23": 0, "2026-12-24": 0}
    over = {("etf", d): [] for d in ("20261223", "20261224", "20261228", "20261229", "20261230")}
    over[("etf", "20261225")] = [_etf_row("20261225", close="-", nav="-", value="0")]
    s = _go(Fake(over), st, "etf", D(2026, 12, 31))
    assert s["stopped"] == "stale" and s["wait"] == "2026-12-23"
    assert "2026-12-23" not in _man(st, "etf") and "2026-12-24" not in _man(st, "etf")


def test_run_renamed_fields_stops_on_trading_day():
    renamed = lambda d8: [{"BAS_DD": d8, "NEW_NAME": "코스피 200", "NEW_CLOSE": "1"}]   # noqa: E731
    st = MemStore()
    _seed(st, "idx", D(2026, 12, 17))
    s = _go(Fake({("idx", "20261218"): renamed("20261218")}), st, "idx", D(2026, 12, 22))
    assert s["stopped"].startswith("HttpError") and s["wait"] == "2026-12-18" and "2026-12-18" not in _man(st, "idx")
    st = MemStore()                                                   # 휴장일이면 0으로 적는다
    _seed(st, "idx", D(2026, 12, 24))
    s = _go(Fake({("idx", "20261225"): renamed("20261225")}), st, "idx", D(2026, 12, 29))
    assert s["stopped"] is None and _man(st, "idx")["2026-12-25"] == 0


def test_run_httperror_keeps_progress_not_held():
    st = MemStore()
    _seed(st, "idx", D(2026, 12, 9))
    f = Fake({("idx", "20261210"): [], ("idx", "20261211"): [], ("idx", "20261214"): [], ("idx", "20261215"): Response(401, "no")})
    s = _go(f, st, "idx", D(2026, 12, 22))
    man = _man(st, "idx")
    assert s["stopped"].startswith("HttpError") and s["wait"] == "2026-12-10"      # 보류한 날이 더 이르면 그 날
    assert all(k not in man for k in ("2026-12-10", "2026-12-11", "2026-12-14", "2026-12-15")) and man["2026-12-09"] == 5   # 보류한 날은 적히지 않는다
    st = MemStore()                                                   # 앞서 받은 날은 저장된다
    _seed(st, "idx", D(2026, 12, 9))
    s = _go(Fake({("idx", "20261215"): Response(401, "no")}), st, "idx", D(2026, 12, 22))
    assert s["wait"] == "2026-12-15" and _man(st, "idx")["2026-12-14"] > 0 and "2026-12-14" in _saved_days(st, "idx")


def _two(over=None, idx=D(2026, 12, 17), etf=D(2026, 12, 17)):
    st = MemStore()
    _seed(st, "idx", idx)
    _seed(st, "etf", etf)
    return st, Fake(over)


def _runall(f, st, last=D(2026, 12, 22), calls=100, **kw):
    return KI.run_all(f, st, "가짜키", ["idx", "etf"], calls, last=last, **QUIET, **kw)


def test_run_all_wait_bounds_etf_and_exit_codes():
    st, f = _two({("idx", "20261221"): []})                           # not_ready → 0, etf는 12-18까지
    assert _runall(f, st) == 0 and max(f.days("etf")) == "20261218" and "2026-12-21" not in _saved_days(st, "etf")
    st, f = _two({("idx", "20261221"): {"respCode": "X"}})            # HttpError → 1, etf는 12-18까지
    assert _runall(f, st) == 1 and max(f.days("etf")) == "20261218"
    f2 = Fake({("idx", "20261221"): []})                              # 다음 실행: idx not_ready(0)여도 etf에 12-21 없음
    assert _runall(f2, st) == 0 and "2026-12-21" not in _saved_days(st, "etf")
    st, f = _two({("idx", "20261218"): [_idx_row("20261218", close="-")]})
    assert _runall(f, st, last=D(2026, 12, 30)) == 1                  # stale → 1
    st, f = _two()
    assert _runall(f, st) == 0 and "2026-12-22" in _saved_days(st, "etf")   # 모두 받음 → 0
    st, f = _two(idx=D(2026, 12, 10), etf=D(2026, 12, 10))             # calls 상한 → 0, etf는 idx가 받은 마지막 날을 넘지 않음
    assert _runall(f, st, calls=2) == 0 and max(f.days("idx")) == "20261214" and max(f.days("etf")) <= "20261214"


def test_run_all_index_check_stale_and_clears_zero():
    st, f = _two({("idx", "20261214"): []}, idx=D(2026, 12, 11), etf=D(2026, 12, 11))
    assert _runall(f, st) == 1                                         # idx는 12-14를 0으로 굳혔지만 ETF가 정상 줄을 줌
    assert "2026-12-14" not in _man(st, "etf") and "2026-12-14" not in _saved_days(st, "etf")
    assert "2026-12-14" not in _man(st, "idx") and "2026-12-15" in _man(st, "idx")      # 지수 0이 지워짐
    assert _runall(Fake({("idx", "20261214"): []}), st) == 1           # 같은 last로 다시: 새 뒤 날이 없어 idx가 스스로 stale
    assert "2026-12-14" not in _man(st, "etf") and "2026-12-14" not in _man(st, "idx")
    zeros = []                                                         # 뒤 날(12-23)이 정상이면 idx가 0을 다시 적고 ETF가 다시 stale
    real_put = st.put_json
    st.put_json = lambda n, o: (zeros.append(o.get("2026-12-14")) if n == "kr/idx/manifest.json" else None, real_put(n, o))[1]
    f3 = Fake({("idx", "20261214"): []})
    assert _runall(f3, st, last=D(2026, 12, 23)) == 1
    assert "20261214" in f3.days("etf") and 0 in zeros and zeros[-1] is None      # 0이 적혔다가 지워짐
    assert "2026-12-14" not in _man(st, "idx") and "2026-12-14" not in _man(st, "etf") and "2026-12-14" not in _saved_days(st, "etf")
    assert _runall(Fake(), st) == 0                                    # 채워지면 둘 다 저장, 종료 0
    assert "2026-12-14" in _saved_days(st, "idx") and "2026-12-14" in _saved_days(st, "etf") and _man(st, "etf")["2026-12-14"] == 1


@pytest.mark.parametrize("etf_row", ["junk", "repeat"])
def test_run_all_temporary_closure_both_zero(etf_row):
    st, _ = _two(idx=D(2026, 12, 11), etf=D(2026, 12, 11))
    base = dict(code="069500", name="가짜 200", nav=1.0, ret=0.0, net_assets=None, index_name=None, index_close=None, shares=None)
    st.f["kr/etf/2026.parquet"] = pd.DataFrame([dict(base, date="2026-12-11", close=31000.0, value=2000.0)])
    row = _etf_row("20261214", close="-", nav="-", value="0") if etf_row == "junk" else _etf_row("20261214", close="31,000", value="2,000")
    f = Fake({("idx", "20261214"): [], ("etf", "20261214"): [row]})
    assert _runall(f, st) == 0
    assert _man(st, "idx")["2026-12-14"] == 0 and _man(st, "etf")["2026-12-14"] == 0 and _man(st, "etf")["2026-12-15"] == 1


def test_run_all_old_saved_etf_day_not_rechecked():
    st, f = _two(idx=D(2026, 12, 18), etf=D(2026, 12, 18))
    st.j["kr/idx/manifest.json"]["2026-12-14"] = 0                    # 옛 임시휴장일: 지수 0 + ETF엔 빈 줄이 저장돼 있음
    st.f["kr/etf/2026.parquet"] = pd.DataFrame([dict(date="2026-12-14", code="069500", name="가짜 200", close=None, nav=None, ret=None,
                                                    net_assets=None, index_name=None, index_close=None, value=0.0, shares=None)])
    assert _runall(f, st, recheck=7) == 0 and set(f.days("etf")) == {"20261221", "20261222"}


def test_ledger_calendar_follows_run_all():
    def cal(st):
        return R10.kr_calendar(KI.load(st, "idx"), KI.load(st, "etf"))
    st, f = _two({("idx", "20261221"): [], ("etf", "20261221"): []})
    assert _runall(f, st) == 0
    assert cal(st).max() == pd.Timestamp("2026-12-18")                # 12-21이 비었으면 장부 달력은 12-18까지
    assert _runall(Fake(), st) == 0
    assert pd.Timestamp("2026-12-21") in cal(st)                       # 채워진 뒤에는 12-21이 들어간다
    st, f = _two({("idx", "20261214"): []}, idx=D(2026, 12, 11), etf=D(2026, 12, 11))
    assert _runall(f, st) == 1
    assert pd.Timestamp("2026-12-14") not in cal(st)                   # 지수 확인에 걸린 날은 ETF 저장에도 없어 달력에 없다


def _frame(rows):
    base = dict(code="069500", name="가짜 200", nav=1.0, ret=0.0, net_assets=None, index_name=None, index_close=None, shares=None)
    return pd.DataFrame([dict(base, date=d, close=c, value=v) for d, c, v in rows])


def test_etf_prev_is_latest_of_several_candidates():
    # 저장된 parquet에 앞선 날이 둘 이상: 가장 늦은 12-17(100, 5)이 prev
    st = MemStore()
    _seed(st, "etf", D(2026, 12, 17))
    st.f["kr/etf/2026.parquet"] = _frame([("2026-12-16", 90.0, 4.0), ("2026-12-17", 100.0, 5.0)])
    s = _go(Fake({("etf", "20261218"): [_etf_row("20261218", close="100", nav="1", value="5")]}), st, "etf", D(2026, 12, 22))
    assert s["stopped"] == "not_ready" and s["wait"] == "2026-12-18" and "2026-12-18" not in _man(st, "etf")
    st = MemStore()                                                   # 같은 run 안에서 12-16·12-17을 받는 경우
    _seed(st, "etf", D(2026, 12, 15))
    over = {("etf", "20261216"): [_etf_row("20261216", close="90", nav="1", value="4")], ("etf", "20261217"): [_etf_row("20261217", close="100", nav="1", value="5")],
            ("etf", "20261218"): [_etf_row("20261218", close="100", nav="1", value="5")]}
    s = _go(Fake(over), st, "etf", D(2026, 12, 22))
    assert s["stopped"] == "not_ready" and s["wait"] == "2026-12-18" and "2026-12-17" in _man(st, "etf")


def test_etf_prev_falls_back_to_last_year():
    over = {("etf", "20261230"): [_etf_row("20261230", close="100", nav="1", value="5")],
            ("etf", "20261231"): [_etf_row("20261231", close="-", nav="-", value="0")],
            ("etf", "20270101"): [_etf_row("20270101", close="-", nav="-", value="0")],
            ("etf", "20270104"): [_etf_row("20270104", close="100", nav="1", value="5")]}
    st = MemStore()                                                   # 같은 run에서 이어 받음
    _seed(st, "etf", D(2026, 12, 29))
    s = _go(Fake(over), st, "etf", D(2027, 1, 5))
    assert s["stopped"] == "not_ready" and s["wait"] == "2027-01-04" and "2027-01-04" not in _man(st, "etf")
    st = MemStore()                                                   # 앞 run에서 저장된 경우
    _seed(st, "etf", D(2026, 12, 29))
    assert _go(Fake(over), st, "etf", D(2027, 1, 1))["stopped"] is None
    s = _go(Fake(over), st, "etf", D(2027, 1, 5))
    assert s["stopped"] == "not_ready" and s["wait"] == "2027-01-04" and "2027-01-04" not in _man(st, "etf")


def test_etf_prev_skips_zero_value_holiday_row():
    over = {("etf", "20261224"): [_etf_row("20261224", close="100", nav="1", value="5")],
            ("etf", "20261225"): [_etf_row("20261225", close="100", nav="1", value="0")],     # 휴장일 줄: 종가는 있고 거래대금 0
            ("etf", "20261228"): [_etf_row("20261228", close="100", nav="1", value="5")]}
    st = MemStore()
    _seed(st, "etf", D(2026, 12, 23))
    s = _go(Fake(over), st, "etf", D(2026, 12, 29))
    assert s["stopped"] == "not_ready" and s["wait"] == "2026-12-28" and _man(st, "etf")["2026-12-25"] == 1 and "2026-12-28" not in _man(st, "etf")


def test_held_cross_check_checks_every_held_day():
    st = MemStore()
    _seed(st, "etf", D(2026, 12, 9))
    st.j["kr/idx/manifest.json"] = {"2026-12-10": 0, "2026-12-11": 4}
    s = _go(Fake({("etf", "20261210"): [], ("etf", "20261211"): []}), st, "etf", D(2026, 12, 22))
    assert s["stopped"] == "stale" and s["wait"] == "2026-12-11"
    assert "2026-12-10" not in _man(st, "etf") and "2026-12-11" not in _man(st, "etf")


def test_idx_stale_with_earlier_held_waits_at_earliest_held():
    over = {("idx", "20261210"): [], ("idx", "20261211"): [_idx_row("20261211", close="-")]}
    st = MemStore()
    _seed(st, "idx", D(2026, 12, 9))
    s = _go(Fake(over), st, "idx", D(2026, 12, 22))
    assert s["stopped"] == "stale" and s["wait"] == "2026-12-10" and "2026-12-10" not in _man(st, "idx") and "2026-12-11" not in _man(st, "idx")
    st, f = _two(over, idx=D(2026, 12, 9), etf=D(2026, 12, 9))
    assert _runall(f, st) == 1 and max(f.days("etf"), default="") < "20261210"      # etf는 보류 날 이후를 부르지 않음


def test_after_max_year_renamed_fields_stop():
    st = MemStore()
    _seed(st, "idx", D(2027, 12, 31))
    s = _go(Fake({("idx", "20280103"): [{"BAS_DD": "20280103", "NEW": "x"}]}), st, "idx", D(2028, 1, 4))
    assert s["stopped"].startswith("HttpError") and s["wait"] == "2028-01-03" and "2028-01-03" not in _man(st, "idx")


def test_etf_value_blank_stops_not_crash():
    st = MemStore()
    _seed(st, "etf", D(2026, 12, 16))
    s = _go(Fake({("etf", "20261218"): [_etf_row("20261218", value="-")]}), st, "etf", D(2026, 12, 22))
    assert s["stopped"] == "not_ready" and s["wait"] == "2026-12-18" and "2026-12-18" not in _man(st, "etf")
