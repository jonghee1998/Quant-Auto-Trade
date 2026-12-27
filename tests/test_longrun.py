"""오래된 공개 자료(실러·FRED 1919~) 받기: 가짜 응답만, 인터넷 없음."""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from quant.ingest import longrun as L
from quant.ingest.http import Response


def sheet() -> pd.DataFrame:
    """ie_data.xls 'Data' 시트 모양(위에 설명 줄, 머리글, 1871.01~1872.02)."""
    top = [["Stock, Bond, Price & Interest Data", None, None, None, None, None, None, None],
           ["설명", None, None, None, None, None, None, None], [None] * 8]
    hdr = [["Date", "P", "D", "E", "CPI", "Date Fraction", "Rate GS10", "CAPE"]]
    months = [1871 + m / 100 for m in range(1, 13)] + [1872.01, 1872.02]
    body = [[d, 4.0 + i * 0.1, 0.26, 0.4 if i < 13 else np.nan, 12.0, 1871.04, 5.3, "NA"] for i, d in enumerate(months)]
    return pd.DataFrame(top + hdr + body)


def test_parse_shiller_months_and_missing():
    df = L.parse_shiller(sheet())
    p = df[df["series"] == "P"].set_index("date")["value"]
    assert p.index[0] == pd.Timestamp("1871-01-01") and pd.Timestamp("1871-10-01") in p.index     # 1871.1 = 10월
    assert p.loc[pd.Timestamp("1871-10-01")] == pytest.approx(4.9) and len(p) == 14
    e = df[df["series"] == "E"]
    assert len(e) == 13                                                    # 빈 이익은 버린다
    assert "CAPE" not in set(df["series"])                                 # 'NA'만 있는 열은 줄이 없다
    assert set(df["series"]) == {"P", "D", "E", "CPI", "GS10"}


def test_parse_shiller_ignores_side_table_header():
    """실제 ie_data.xls: 위쪽 줄 오른편에 다른 작은 표('Date … CAPE')가 있다 — 맨 앞 칸이 Date인 줄만 머리글."""
    sh = sheet()
    side = pd.DataFrame([[None] * 4] * len(sh), columns=[8, 9, 10, 11])
    side.iloc[1, :] = ["Date", "CAPE", None, None]
    side.iloc[5, :] = [1881.04, 18.0, None, None]
    df = L.parse_shiller(pd.concat([sh, side], axis=1))
    assert set(df["series"]) == {"P", "D", "E", "CPI", "GS10"} and df["date"].min() == pd.Timestamp("1871-01-01")


def test_parse_shiller_multi_row_header_bond_returns():
    """채권 총수익 열은 머리글이 네 줄(Monthly / Total / Bond / Returns)이다 — 이어 붙여 BOND_TR로."""
    sh = sheet()
    col = pd.Series([None] * len(sh))
    col.iloc[0:4] = ["Monthly", "Total", "Bond", "Returns"]                 # 머리글 줄(3번)과 그 위 세 줄
    col.iloc[4:] = [1.004] * (len(sh) - 4)
    sh = pd.concat([sh, col.rename(8)], axis=1)
    sh.columns = range(sh.shape[1])
    df = L.parse_shiller(sh)
    b = df[df["series"] == "BOND_TR"]
    assert len(b) == 14 and b["value"].iloc[0] == pytest.approx(1.004)


def test_parse_shiller_needs_header():
    with pytest.raises(ValueError):
        L.parse_shiller(pd.DataFrame([[1, 2], [3, 4]]))


def fake(routes: dict):
    seen = []

    def fetch(url, params=None, headers=None):
        seen.append((url, params))
        for k, v in routes.items():
            if url.startswith(k):
                return v(url, params) if callable(v) else v
        return Response(404, "없음")
    fetch.seen = seen
    return fetch


def test_shiller_url_prefers_new_home_then_yale():
    link = "https://img1.wsimg.com/blobby/go/abc/downloads/ie_data.xls?ver=1"
    f = fake({L.SHILLER_HOME: Response(200, f'<a href="{link.replace("&", "&amp;")}">ie_data</a>')})
    assert L.shiller_url(f, sleep=lambda s: None) == (link, "shillerdata.com")
    rel = fake({L.SHILLER_HOME: Response(200, '<a href="//img1.wsimg.com/blobby/go/abc/downloads/x1/ie_data.xls?ver=2">d</a>')})
    assert L.shiller_url(rel, sleep=lambda s: None) == ("https://img1.wsimg.com/blobby/go/abc/downloads/x1/ie_data.xls?ver=2", "shillerdata.com")
    assert L.shiller_url(fake({}), sleep=lambda s: None) == (L.SHILLER_YALE, "yale")


class Store:
    def __init__(self):
        self.b, self.j, self.f = {}, {}, {}

    def put(self, k, v):
        self.b[k] = v

    def put_json(self, k, v):
        self.j[k] = json.loads(json.dumps(v))

    def get_json(self, k, default=None):
        return self.j.get(k, default)

    def put_frame(self, k, df):
        self.f[k] = df.copy()

    def get_frame(self, k):
        return self.f.get(k)


def test_run_shiller_saves_raw_and_manifest(monkeypatch):
    monkeypatch.setattr(L, "read_xls", lambda blob: sheet())
    f = fake({L.SHILLER_HOME: Response(404, ""), L.SHILLER_YALE: Response(200, "", b"XLS")})
    st = Store()
    s = L.run(f, st, "shiller", log=lambda *_: None, sleep=lambda s: None, today="2026-12-03")
    assert s["받음"] == ["shiller"] and st.b["longrun/raw/2026-12-03/ie_data.xls"] == b"XLS"
    m = st.j["longrun/manifest.json"]["ie_data"]
    assert m["first"] == "1871-01-01" and m["last"] == "1872-02-01" and m["source"] == "yale" and len(m["sha256"]) == 64
    assert L.load(st, "ie_data")["date"].dtype.kind == "M"


def test_fred_long_market_rate_release_lag_and_key_hidden():
    obs = {"observations": [{"date": "1919-01-01", "value": "5.35"}, {"date": "1919-02-01", "value": "."}, {"date": "1919-03-01", "value": "5.39"}]}
    f = fake({L.FRED_URL: Response(200, json.dumps(obs))})
    df = L.fred_long(f, "AAA", "TESTKEY0123456", sleep=lambda s: None)
    assert list(df["value"]) == [5.35, 5.39]
    assert df["release_date"].iloc[0] == pd.Timestamp("1919-01-01") + pd.Timedelta(days=45)       # 시장 금리 월평균: 그 달 1일 + 45일
    assert f.seen[0][1]["observation_start"] == "1919-01-01" and "realtime_start" not in f.seen[0][1]
    logs = []
    bad = fake({L.FRED_URL: Response(400, "api_key=TESTKEY0123456 잘못")})
    s = L.run(bad, Store(), "fred", api_key="TESTKEY0123456", log=logs.append, sleep=lambda s: None)
    assert s["받음"] == [] and set(s["실패"]) == set(L.FRED_LONG) and not any("TESTKEY0123456" in x for x in logs)


def test_fred_without_key_skips():
    s = L.run(fake({}), Store(), "fred", api_key="", log=lambda *_: None)
    assert s == {"받음": [], "실패": list(L.FRED_LONG)}


def test_jst_url_prefers_latest_xlsx():
    html = ('<a href="/app/download/1/JSTdatasetR5.xlsx?t=1">a</a><a href="https://www.macrohistory.net/app/download/2/JSTdatasetR6.dta">b</a>'
            '<a href="/app/download/3/JSTdatasetR6.xlsx?t=9">c</a>')
    f = fake({L.JST_PAGES[0]: Response(200, html)})
    assert L.jst_url(f, sleep=lambda s: None) == "https://www.macrohistory.net/app/download/3/JSTdatasetR6.xlsx?t=9"
    assert L.jst_url(fake({}), sleep=lambda s: None) is None


def test_parse_jst_long_table():
    raw = pd.DataFrame({"year": [1900, 1901, 1900], "iso": ["USA", "USA", "JPN"], "country": ["US", "US", "Japan"],
                        "eq_tr": [0.1, "NA", 0.05], "eq_dp": [0.04, 0.05, None], "xrusd": [1.0, 1.0, 2.0], "gdp": [1, 2, 3]})
    df = L.parse_jst(raw)
    assert set(df["series"]) == {"eq_tr", "eq_dp", "xrusd"} and df["date"].min() == pd.Timestamp("1900-12-31")
    assert len(df[(df["iso"] == "USA") & (df["series"] == "eq_tr")]) == 1      # 'NA'는 버린다


def test_run_jst_saves(monkeypatch):
    raw = pd.DataFrame({"year": [1900, 1901], "iso": ["USA", "USA"], "eq_tr": [0.1, 0.2]})
    monkeypatch.setattr(L, "read_jst", lambda blob, url: raw)
    f = fake({L.JST_PAGES[0]: Response(200, '<a href="/d/JSTdatasetR6.xlsx">x</a>'), "https://www.macrohistory.net/d/": Response(200, "", b"XLSX")})
    st = Store()
    s = L.run(f, st, "jst", log=lambda *_: None, sleep=lambda s: None, today="2026-12-03")
    assert s["받음"] == ["jst"] and st.b["longrun/raw/2026-12-03/jst.xlsx"] == b"XLSX" and st.j["longrun/manifest.json"]["jst"]["rows"] == 2


# ---------------------------------------------------------------- 덮어쓰기 보호(가짜 합성 값만)

def snap(st: Store):
    return (dict(st.b), {k: v.to_csv(index=False) for k, v in st.f.items()}, json.loads(json.dumps(st.j)))


def quiet(**kw):
    return dict(log=lambda *_: None, sleep=lambda s: None, **kw)


def shiller_fetch():
    return fake({L.SHILLER_HOME: Response(404, ""), L.SHILLER_YALE: Response(200, "", b"XLS")})


def test_shiller_keeps_stored_when_shrunk(monkeypatch):
    st = Store()
    monkeypatch.setattr(L, "read_xls", lambda blob: sheet())
    L.run(shiller_fetch(), st, "shiller", today="2026-12-03", **quiet())
    before = snap(st)
    monkeypatch.setattr(L, "read_xls", lambda blob: sheet().iloc[:-6])
    s = L.run(shiller_fetch(), st, "shiller", today="2026-12-10", **quiet())
    assert s["받음"] == [] and s["실패"] == ["shiller"] and s["덮지 않음"] == ["shiller"]
    assert snap(st) == before and "longrun/raw/2026-12-10/ie_data.xls" not in st.b


def jst_fetch():
    return fake({L.JST_PAGES[0]: Response(200, '<a href="/d/JSTdatasetR6.xlsx">x</a>'), "https://www.macrohistory.net/d/": Response(200, "", b"XLSX")})


def jst_raw(years: int, isos=("USA",)) -> pd.DataFrame:
    return pd.DataFrame([{"year": 1900 + i, "iso": c, "eq_tr": 0.1} for c in isos for i in range(years)])


def test_jst_keeps_stored_when_shrunk(monkeypatch):
    st = Store()
    monkeypatch.setattr(L, "read_jst", lambda blob, url: jst_raw(30, ("USA", "JPN")))
    L.run(jst_fetch(), st, "jst", today="2026-12-03", **quiet())
    before = snap(st)
    for short in (jst_raw(30, ("USA",)), jst_raw(10, ("USA", "JPN"))):               # 나라 하나 빠짐 / 두 나라가 짧아짐
        monkeypatch.setattr(L, "read_jst", lambda blob, url, _d=short: _d)
        s = L.run(jst_fetch(), st, "jst", today="2026-12-10", **quiet())
        assert s["받음"] == [] and s["실패"] == ["jst"] and s["덮지 않음"] == ["jst"]
        assert snap(st) == before


def fred_fetch(n_by_series: dict):
    def one(url, params):
        n = n_by_series[params["series_id"]]
        obs = [{"date": f"{1919 + i // 12}-{i % 12 + 1:02d}-01", "value": "5.0"} for i in range(n)]
        return Response(200, json.dumps({"observations": obs}))
    return fake({L.FRED_URL: one})


def test_fred_keeps_stored_when_shrunk():
    st = Store()
    full = dict.fromkeys(L.FRED_LONG, 60)
    L.run(fred_fetch(full), st, "fred", api_key="가짜키", today="2026-12-03", **quiet())
    before = snap(st)
    logs = []
    s = L.run(fred_fetch(dict.fromkeys(L.FRED_LONG, 20)), st, "fred", api_key="가짜키", today="2026-12-10", log=logs.append, sleep=lambda s: None)
    assert s["받음"] == [] and set(s["실패"]) == set(L.FRED_LONG) == set(s["덮지 않음"])
    assert snap(st) == before and any("AAA: 덮지 않음(" in x for x in logs)


def test_fred_one_shrunk_others_saved():
    st = Store()
    L.run(fred_fetch(dict.fromkeys(L.FRED_LONG, 60)), st, "fred", api_key="가짜키", today="2026-12-03", **quiet())
    s = L.run(fred_fetch({"AAA": 20, "BAA": 61, "TB3MS": 60, "GS10": 62}), st, "fred", api_key="가짜키", today="2026-12-10", **quiet())
    assert s["덮지 않음"] == ["AAA"] and s["실패"] == ["AAA"] and s["받음"] == ["BAA", "TB3MS", "GS10"]
    assert len(st.f["longrun/fred_AAA.parquet"]) == 60 and len(st.f["longrun/fred_BAA.parquet"]) == 61
    assert st.j["longrun/manifest.json"]["fred_AAA"]["vintage"] == "2026-12-03" and st.j["longrun/manifest.json"]["fred_GS10"]["vintage"] == "2026-12-10"


def test_fred_same_response_twice_saves_again():
    st = Store()
    f = fred_fetch(dict.fromkeys(L.FRED_LONG, 60))
    L.run(f, st, "fred", api_key="가짜키", today="2026-12-03", **quiet())
    s = L.run(f, st, "fred", api_key="가짜키", today="2026-12-10", **quiet())
    assert s["받음"] == list(L.FRED_LONG) and s["실패"] == [] and "덮지 않음" not in s and "longrun/raw/2026-12-10/fred_AAA.csv" in st.b


class BadRead(Store):
    def get_frame(self, k):
        raise OSError("읽기 실패")


def test_longrun_get_frame_error_writes_nothing(monkeypatch):
    monkeypatch.setattr(L, "read_xls", lambda blob: sheet())
    monkeypatch.setattr(L, "read_jst", lambda blob, url: jst_raw(5))
    for what, f, kw in (("shiller", shiller_fetch(), {}), ("jst", jst_fetch(), {}), ("fred", fred_fetch(dict.fromkeys(L.FRED_LONG, 5)), {"api_key": "가짜키"})):
        st = BadRead()
        with pytest.raises(OSError):
            L.run(f, st, what, today="2026-12-03", **kw, **quiet())
        assert st.b == {} and st.f == {} and st.j == {}


def test_longrun_accepts_after_stored_removed(monkeypatch):
    st = Store()
    monkeypatch.setattr(L, "read_xls", lambda blob: sheet())
    L.run(shiller_fetch(), st, "shiller", today="2026-12-03", **quiet())
    del st.f["longrun/ie_data.parquet"]
    del st.j["longrun/manifest.json"]["ie_data"]                                   # 사람이 저장본과 manifest 항목을 지움
    monkeypatch.setattr(L, "read_xls", lambda blob: sheet().iloc[:-6])
    s = L.run(shiller_fetch(), st, "shiller", today="2026-12-10", **quiet())
    assert s["받음"] == ["shiller"] and "덮지 않음" not in s and st.j["longrun/manifest.json"]["ie_data"]["vintage"] == "2026-12-10"


def test_main_exit_code_longrun(monkeypatch):
    import sys

    import quant.dl.store as S
    import quant.ingest.http as H
    monkeypatch.setattr(S, "configured", lambda *a, **k: True)
    monkeypatch.setattr(S, "R2", lambda: Store())
    monkeypatch.setattr(H, "requests_fetch", lambda: None)
    monkeypatch.setattr(sys, "argv", ["x", "--what", "fred"])
    for res, code in (({"받음": ["AAA"], "실패": []}, 0), ({"받음": ["AAA"], "실패": ["BAA"], "덮지 않음": ["BAA"]}, 1)):
        monkeypatch.setattr(L, "run", lambda *a, _r=res, **k: _r)
        assert L.main() == code


def sheet_n(n: int, e_blank_tail: int = 0) -> pd.DataFrame:
    """sheet()와 같은 모양, n달. 이익(E)은 마지막 e_blank_tail달이 빈 칸."""
    top = [["Stock, Bond, Price & Interest Data"] + [None] * 7, ["설명"] + [None] * 7, [None] * 8]
    hdr = [["Date", "P", "D", "E", "CPI", "Date Fraction", "Rate GS10", "CAPE"]]
    body = [[round(1871 + (i // 12) + (i % 12 + 1) / 100, 2), 4.0 + i * 0.1, 0.26, np.nan if i >= n - e_blank_tail else 0.4, 12.0, 1871.04, 5.3, "NA"]
            for i in range(n)]
    return pd.DataFrame(top + hdr + body)


def test_shiller_keeps_when_one_series_end_pulled_back(monkeypatch):
    st, logs = Store(), []
    monkeypatch.setattr(L, "read_xls", lambda blob: sheet_n(120))
    L.run(shiller_fetch(), st, "shiller", today="2026-12-03", **quiet())
    before = snap(st)
    old_rows = len(st.f["longrun/ie_data.parquet"])
    short = L.parse_shiller(sheet_n(120, e_blank_tail=33))
    assert len(short) >= 0.9 * old_rows and short["date"].max() == st.f["longrun/ie_data.parquet"]["date"].max()   # 줄·표 전체 기간은 그대로
    monkeypatch.setattr(L, "read_xls", lambda blob: sheet_n(120, e_blank_tail=33))                              # E 열만 33달 일찍 끝남
    s = L.run(shiller_fetch(), st, "shiller", today="2026-12-10", log=logs.append, sleep=lambda s: None)
    assert s["덮지 않음"] == ["shiller"] and snap(st) == before
    assert any("shiller: 덮지 않음(끝이 당겨진 묶음 1개)" in x for x in logs)


def jst_raw2(n_iso: int = 20, drop_iso: bool = False, no_xrusd_for_first: bool = False) -> pd.DataFrame:
    isos = [f"C{i:02d}" for i in range(n_iso)][: n_iso - 1 if drop_iso else n_iso]
    rows = [{"year": 1900 + y, "iso": c, "eq_tr": 0.1, "xrusd": None if (no_xrusd_for_first and c == "C00") else 1.0} for c in isos for y in range(30)]
    return pd.DataFrame(rows)


def test_jst_keeps_when_one_country_or_one_series_of_a_country_missing(monkeypatch):
    st = Store()
    monkeypatch.setattr(L, "read_jst", lambda blob, url: jst_raw2())
    L.run(jst_fetch(), st, "jst", today="2026-12-03", **quiet())
    before = snap(st)
    old = st.f["longrun/jst.parquet"]
    for short_raw in (jst_raw2(drop_iso=True), jst_raw2(no_xrusd_for_first=True)):         # 나라 하나 빠짐 / 한 나라에서만 열 하나 빠짐
        short = L.parse_jst(short_raw)
        assert len(short) >= 0.9 * len(old) and short["date"].min() == old["date"].min() and short["date"].max() == old["date"].max()
        monkeypatch.setattr(L, "read_jst", lambda blob, url, _d=short_raw: _d)
        logs = []
        s = L.run(jst_fetch(), st, "jst", today="2026-12-10", log=logs.append, sleep=lambda s: None)
        assert s["덮지 않음"] == ["jst"] and snap(st) == before
        assert any("jst: 덮지 않음(빠진 묶음" in x for x in logs)
