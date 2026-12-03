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
