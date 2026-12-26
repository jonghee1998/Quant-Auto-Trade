"""화면용 원/달러(유럽중앙은행 기준환율) — 가짜 XML·합성 값만, 인터넷 없음. 날짜는 2030년대."""
import math
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from quant import detail as DT
from quant import snapshot as SN
from quant.ingest import run as R
from quant.ingest import sources as S
from quant.ingest import universe as U
from quant.ingest.http import HttpError, Response
from quant.ingest.runs_check import KNOWN_SOURCES

ROOT = Path(__file__).resolve().parent.parent
TODAY = date(2030, 3, 15)
NS = ('xmlns:gesmes="http://www.gesmes.org/xml/2002-08-01" '
      'xmlns="http://www.ecb.int/vocabulary/2002-08-01/eurofxref"')


def day_xml(d, usd="1.1", krw="1500.5") -> str:
    cubes = (f'<Cube currency="USD" rate="{usd}"/>' if usd is not None else "") + \
            (f'<Cube currency="KRW" rate="{krw}"/>' if krw is not None else "")
    return f'<Cube time="{d}">{cubes}</Cube>'


def xml(*days: str) -> str:
    return (f'<?xml version="1.0" encoding="UTF-8"?><gesmes:Envelope {NS}><gesmes:subject>t</gesmes:subject>'
            f'<gesmes:Sender><gesmes:name>t</gesmes:name></gesmes:Sender><Cube>{"".join(days)}</Cube></gesmes:Envelope>')


class Fx:
    def __init__(self, body):
        self.body, self.calls = body, []

    def __call__(self, url, params=None, headers=None):
        self.calls.append(url)
        return Response(200, self.body)


def ecb(body, start=TODAY - timedelta(days=10), today=TODAY):
    return S.ecb_usdkrw(Fx(body), start, today)


# --- 1. 변환·창·주소 -------------------------------------------------------------------
def test_ecb_rows_convert_sorted_and_deduped():
    body = xml(day_xml("2030-03-14", "1.1", "1500.5"), day_xml("2030-03-12", "1.3", "1700"),
               day_xml("2030-03-13", "1.1", "1500"), day_xml("2030-03-13", "1.2", "1800"),   # 같은 날짜는 뒤의 것
               day_xml("2030-03-04", "1.1", "1500"), day_xml("2030-03-05", "1.1", "1500"),  # start(03-05) 하루 앞은 제외
               day_xml("2030-03-15", "2", "3001"), day_xml("2030-03-16", "1.1", "1500"))      # today 당일 포함, 다음 날 제외
    rows = ecb(body, start=date(2030, 3, 5))
    assert [r["ref_date"] for r in rows] == ["2030-03-05", "2030-03-12", "2030-03-13", "2030-03-14", "2030-03-15"]
    by = {r["ref_date"]: r for r in rows}
    assert by["2030-03-14"] == {"series": "ECB_USDKRW", "ref_date": "2030-03-14", "release_date": "2030-03-15",
                                "value": round(1500.5 / 1.1, 2), "source": "ecb"}
    assert by["2030-03-13"]["value"] == 1500.0 and by["2030-03-15"]["value"] == 1500.5  # 1800/1.2, 3001/2
    assert by["2030-03-12"]["value"] == round(1700 / 1.3, 2)
    assert by["2030-03-15"]["release_date"] == "2030-03-16"


@pytest.mark.parametrize("back,url", [(80, S.ECB_90D_URL), (81, S.ECB_ALL_URL), (0, S.ECB_90D_URL), (4000, S.ECB_ALL_URL)])
def test_ecb_url_by_window(back, url):
    f = Fx(xml(day_xml("2030-03-14")))
    S.ecb_usdkrw(f, TODAY - timedelta(days=back), TODAY)
    assert f.calls == [url]
    assert S.ECB_90D_URL.endswith("eurofxref-hist-90d.xml") and S.ECB_ALL_URL.endswith("eurofxref-hist.xml")


# --- 2. 이상한 응답·버린 수 -------------------------------------------------------------
@pytest.mark.parametrize("bad", ["<gesmes:Envelope><Cube>", "<html><body>SECRET-BODY-TEXT</body></html>", "", "   ",
                                 xml(), xml("<Cube><Cube currency=\"USD\" rate=\"1\"/></Cube>")])
def test_ecb_bad_bodies_raise_without_body(bad):
    with pytest.raises(HttpError) as e:
        ecb(bad)
    assert "ecb: 응답 모양 이상" in str(e.value) and "SECRET" not in str(e.value) and "<" not in str(e.value)


def test_ecb_all_outside_window_is_empty():
    assert ecb(xml(day_xml("2030-01-01"), day_xml("2030-04-01"))) == []


@pytest.mark.parametrize("bad", [day_xml("2030-03-12", None, "1500"), day_xml("2030-03-12", "1.1", None),
                                 day_xml("2030-03-12", "abc", "1500"), day_xml("2030-03-12", "1.1", "0"),
                                 day_xml("2030-03-12", "-1", "1500"), day_xml("2030-03-12", "1.1", "nan"),
                                 day_xml("2030-03-12", "inf", "1500"), day_xml("2030-03-12", "1.1", "-5"),
                                 day_xml("not-a-date")])
def test_ecb_dropped_rules(bad):
    good = day_xml("2030-03-13")
    assert [r["ref_date"] for r in ecb(xml(good, bad))] == ["2030-03-13"]           # 버린 1 = 남긴 1 → 통과
    assert [r["ref_date"] for r in ecb(xml(good, good.replace("03-13", "03-14"), bad))] == ["2030-03-13", "2030-03-14"]
    with pytest.raises(HttpError) as e:                                              # 버린 2 > 남긴 1
        ecb(xml(good, bad, bad.replace("03-12", "03-11") if "03-12" in bad else bad))
    assert "읽지 못한 날짜가 더 많음" in str(e.value)


def test_ecb_bad_day_outside_window_is_not_counted_but_bad_date_always_is():
    out = day_xml("2030-01-01", "abc", "1")               # 창 밖이면 값이 이상해도 세지 않는다
    assert len(ecb(xml(day_xml("2030-03-13"), out, out))) == 1
    with pytest.raises(HttpError):                         # 날짜를 못 읽는 묶음은 창과 상관없이 센다
        ecb(xml(day_xml("2030-03-13"), day_xml("zz"), day_xml("yy")))


# --- 3. plan·run ------------------------------------------------------------------------
@pytest.mark.parametrize("env", [{}, {"FRED_API_KEY": "FAKE", "TIINGO_TOKEN": "FAKE"}])
def test_plan_has_one_ecb_job(env):
    jobs = [j for j in R.plan(env, TODAY, 5) if j[0] == "ecb"]
    assert len(jobs) == 1 and jobs[0][1] == "USDKRW" and jobs[0][3] == "macro"
    f = Fx(xml(day_xml("2030-03-14")))
    jobs[0][2](f)
    assert f.calls == [S.ECB_90D_URL]
    names = [j[0] for j in R.plan({"FRED_API_KEY": "FAKE"}, TODAY, 5)]
    assert names.index("ecb") == max(i for i, n in enumerate(names) if n == "fred") + 1  # FRED 묶음 바로 뒤


def _starts(days):
    seen = []
    orig = S.ecb_usdkrw
    S.ecb_usdkrw = lambda f, start, today: seen.append(start) or []
    try:
        [j for j in R.plan({}, TODAY, days) if j[0] == "ecb"][0][2](None)
    finally:
        S.ecb_usdkrw = orig
    return seen[0]


def test_plan_ecb_start_is_min_of_window_and_45_days():
    assert _starts(5) == TODAY - timedelta(days=45)
    assert _starts(4000) == TODAY - timedelta(days=4000)


@pytest.mark.parametrize("last,issues", [(TODAY - timedelta(days=7), 0), (TODAY - timedelta(days=8), 1)])
def test_run_flags_stale_or_empty_ecb(last, issues):
    f = Fx(xml(day_xml((TODAY - timedelta(days=30)).isoformat()), day_xml(last.isoformat())))
    out = []
    s = R.run({}, f, None, today=TODAY, days=5, out=out.append, sources={"ecb"})
    assert s["issues"] == issues and s["ok"] == 1 and s["rows"] == 2
    assert any("ecb" in o for o in out)


def test_run_flags_zero_rows_ecb():
    f = Fx(xml(day_xml("2030-01-01")))  # 모두 창 밖 → 0건
    s = R.run({}, f, None, today=TODAY, days=5, out=lambda m: None, sources={"ecb"})
    assert s["issues"] == 1 and s["rows"] == 0


# --- 4. with_fx -------------------------------------------------------------------------
def series(n, last, base=1000.0, step=1.0) -> pd.Series:
    idx = pd.date_range(end=pd.Timestamp(last), periods=n, freq="D")
    return pd.Series(base + step * np.arange(n), index=idx)


LAST = date(2030, 3, 15)


@pytest.mark.parametrize("name,ecb_n,ecb_lag,fred_n,source,want", [
    ("ECB 없음", 0, 0, 300, None, "fred"),
    ("DEXKOUS 없음", 300, 0, 0, None, "ecb"),
    ("둘 다 없음", 0, 0, 0, None, None),
    ("ECB 249개", 249, 0, 300, None, "fred"),
    ("250개·정확히 4일 앞", 250, 4, 300, None, "ecb"),
    ("250개·5일 앞", 250, 5, 300, None, "fred"),
    ("250개·같은 날", 250, 0, 300, None, "ecb"),
    ("source=fred 강제", 300, 0, 300, "fred", "fred"),
    ("source=ecb 강제(249개·5일 앞)", 249, 5, 300, "ecb", "ecb"),
    ("source=ecb인데 ECB 비어 있음", 0, 0, 300, "ecb", "fred"),
    ("source=fred인데 DEXKOUS 비어 있음", 300, 0, 0, "fred", "ecb"),
])
def test_with_fx_table(name, ecb_n, ecb_lag, fred_n, source, want):
    macro = {"VIXCLS": series(10, LAST)}
    e = series(ecb_n, LAST - timedelta(days=ecb_lag), base=1400.0) if ecb_n else None
    f = series(fred_n, LAST, base=1300.0) if fred_n else None
    if e is not None:
        macro["ECB_USDKRW"] = e
    if f is not None:
        macro["DEXKOUS"] = f
    before = {k: v.copy() for k, v in macro.items()}
    new, got = SN.with_fx(macro, source)
    assert got == want, name
    assert set(macro) == set(before) and all(macro[k].equals(before[k]) for k in macro)  # 넣은 dict는 그대로
    assert new is not macro and "USDKRW" not in macro
    if want is None:
        assert SN.FX_KEY not in new
    else:
        assert new[SN.FX_KEY].equals(e if want == "ecb" else f)  # 고른 계열 전체와 같다(섞이지 않음)
        assert len(new[SN.FX_KEY]) == (len(e) if want == "ecb" else len(f))


def test_with_fx_keeps_existing_fx_key():
    own = series(5, LAST)
    macro = {"USDKRW": own, "ECB_USDKRW": series(300, LAST), "DEXKOUS": series(300, LAST, base=9)}
    new, got = SN.with_fx(macro)
    assert got is None and new["USDKRW"].equals(own) and new is not macro
    assert SN.with_fx(macro, "ecb")[1] == "ecb"


def test_with_fx_ignores_nan_when_counting():
    e = series(300, LAST, base=1400.0)
    e.iloc[:60] = np.nan  # 값이 있는 것은 240개
    assert SN.with_fx({"ECB_USDKRW": e, "DEXKOUS": series(300, LAST)})[1] == "fred"


# --- 5. payload · detail ---------------------------------------------------------------
FUNDS = ["SPY", "QQQ", "EWY", "EWJ", "XLK", "XLE", "XLF"]


def us_px() -> pd.DataFrame:
    idx = pd.bdate_range(end=pd.Timestamp(LAST), periods=300)
    i = np.arange(len(idx))
    return pd.DataFrame({c: 100 * (1.0004 + k * 1e-4) ** i * (1 + 0.004 * np.sin(i * (k + 2) / 3)) for k, c in enumerate(FUNDS)}, index=idx)


def fx_macro(ecb_n=300):
    idx_e = pd.bdate_range(end=pd.Timestamp(LAST), periods=ecb_n)
    idx_f = pd.bdate_range(end=pd.Timestamp(LAST) - pd.Timedelta(days=3), periods=300)
    return {"ECB_USDKRW": pd.Series(1400 + np.arange(ecb_n) * 0.5, index=idx_e),
            "DEXKOUS": pd.Series(1300 + np.arange(300) * 0.25, index=idx_f)}


def quote_of(p, qid="usdkrw"):
    return next(q for q in p["quotes"] if q["id"] == qid)


def test_payload_and_detail_use_ecb():
    macro = fx_macro()
    ecb_last = macro["ECB_USDKRW"].iloc[-1]
    p = SN.build_payload(us_px(), macro, [], None)
    q = quote_of(p)
    assert q["source"] == "ecb" and q["value"] == pytest.approx(ecb_last)
    assert q["date"] == str(macro["ECB_USDKRW"].index[-1].date())
    assert all("source" not in x for x in p["quotes"] if x["id"] != "usdkrw")
    d = DT.build(p, us_px(), pd.DataFrame(), macro, {})
    assert d["Q:usdkrw"]["chart"][-1][1] == pytest.approx(ecb_last, abs=1e-3)
    assert d["Q:usdkrw"]["asOf"] == q["date"]


def test_payload_falls_back_to_fred_with_source():
    macro = fx_macro(ecb_n=100)
    p = SN.build_payload(us_px(), macro, [], None)
    assert quote_of(p)["source"] == "fred" and quote_of(p)["value"] == pytest.approx(macro["DEXKOUS"].iloc[-1])
    assert "source" not in quote_of(SN.build_payload(us_px(), {}, [], None), "usdkrw")  # 값이 없으면 칸 없음


def test_detail_follows_payload_source():
    macro = fx_macro(ecb_n=100)  # detail 쪽 입력만 보면 250개 미만이라 fred로 골라진다
    p = SN.build_payload(us_px(), macro, [], None)
    p["quotes"] = [{**q, "source": "ecb"} if q["id"] == "usdkrw" else q for q in p["quotes"]]
    d = DT.build(p, us_px(), pd.DataFrame(), macro, {})
    assert d["Q:usdkrw"]["chart"][-1][1] == pytest.approx(macro["ECB_USDKRW"].iloc[-1], abs=1e-3)
    p["quotes"] = [{**q, "source": "fred"} if q["id"] == "usdkrw" else q for q in p["quotes"]]
    d = DT.build(p, us_px(), pd.DataFrame(), macro, {})
    assert d["Q:usdkrw"]["chart"][-1][1] == pytest.approx(macro["DEXKOUS"].iloc[-1], abs=1e-3)


def test_detail_links_and_price_like():
    assert {DT.link_for("macro", s) for s in ("DEXKOUS", "ECB_USDKRW", SN.FX_KEY)} == {"/indicator/usdkrw"}
    assert SN.FX_KEY in DT.PRICE_LIKE and "DEXKOUS" in DT.PRICE_LIKE
    assert all(SN.FX_KEY not in [x[1] for x in v] for v in DT.SPECIFIC.values())
    assert all(x[1] != SN.FX_KEY for x in DT.POOL) and all(x[0] != SN.FX_KEY for x in DT.RELATED)


def test_summary_line_empty_wording():
    assert SN.summary_line([]) == "아직 들어온 값이 없어요."


# --- 6. 실험·예측·한국 코드는 그대로 ---------------------------------------------------------
def test_lab_forecast_kr_untouched():
    for sub in ("lab", "forecast", "kr"):
        files = list((ROOT / "quant" / sub).rglob("*.py"))
        assert files or sub != "lab"
        for f in files:
            assert "ECB_USDKRW" not in f.read_text(encoding="utf-8"), f
    from quant.lab.track import rules
    assert rules.FX_SERIES == "DEXKOUS"
    assert "DEXKOUS" in U.FRED_SERIES


# --- 미리 검수 지적 보강 ------------------------------------------------------------------
def test_save_details_once_uses_payload_fx_source(monkeypatch):
    from quant import events as EV
    macro = fx_macro(ecb_n=100)  # 250개 미만 → 규칙만 보면 fred
    monkeypatch.setattr(DT, "load_inputs", lambda conn, codes: (us_px(), pd.DataFrame(), macro, {}))
    monkeypatch.setattr(EV, "load_favorites", lambda conn: set())
    monkeypatch.setattr(DT, "save", lambda conn, details, day, keep_events=False: len(details))
    for src, name in (("ecb", "ECB_USDKRW"), ("fred", "DEXKOUS")):
        payload = {"universe": [], "quotes": [{"id": "usdkrw", "source": src}]}
        _lines, qs = SN._save_details_once(None, payload, LAST)
        assert qs["usdkrw"].equals(macro[name]) and len(qs["usdkrw"]) == len(macro[name])


@pytest.mark.parametrize("ecb_n,want", [(300, "ecb"), (100, "fred")])
def test_stale_usdkrw_keeps_source(ecb_n, want):
    from datetime import datetime, timezone
    macro = fx_macro(ecb_n=ecb_n)
    p = SN.build_payload(us_px(), macro, [], None, now=datetime(2030, 5, 20, 3, tzinfo=timezone.utc))
    q = quote_of(p)
    assert q["change"] is None and "새 값을 기다리는 중" in q["note"] and q["source"] == want


class _Conn:
    def commit(self):
        pass


def _run_with_store(monkeypatch, body):
    saved = []
    monkeypatch.setattr(R.store, "start_run", lambda c, s, d: 1)
    monkeypatch.setattr(R.store, "finish_run", lambda c, rid, status, rows, error=None: saved.append((status, rows, error)))
    monkeypatch.setitem(R.SAVE, "macro", lambda c, rows: len(rows))
    R.run({}, Fx(body), _Conn(), today=TODAY, days=5, out=lambda m: None, sources={"ecb"})
    return saved


def test_run_saves_exact_ecb_issue_text(monkeypatch):
    def old(n):
        return day_xml((TODAY - timedelta(days=n)).isoformat())
    assert _run_with_store(monkeypatch, xml(day_xml("2030-01-01"))) == [("partial", 0, "0건(응답이 바뀌었을 수 있음)")]
    assert _run_with_store(monkeypatch, xml(old(8))) == [("partial", 1, "새 값이 7일 넘게 없음")]
    assert _run_with_store(monkeypatch, xml(old(7))) == [("success", 1, None)]


# --- 7. 이름·문서 ---------------------------------------------------------------------
def test_ecb_registered_in_known_sources_and_docs():
    assert "ecb" in KNOWN_SOURCES
    assert "ecb: '원/달러 (유럽중앙은행)'" in (ROOT / "lib" / "status.ts").read_text(encoding="utf-8")
    doc = (ROOT / "docs" / "DATA_SOURCES.md").read_text(encoding="utf-8")
    assert "ECB_USDKRW" in doc and "days=4000" in doc
