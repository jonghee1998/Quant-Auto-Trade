"""ETF 좌수 받기(17차 설계 #335): 가짜 응답만(가짜 티커 값은 합성), 인터넷 없음."""
from __future__ import annotations

import io
import json

import pandas as pd
import pytest

from quant.ingest import etf_shares as E
from quant.ingest.http import Response


class MemStore:
    def __init__(self):
        self.j, self.f, self.b = {}, {}, {}

    def get_json(self, name, default=None):
        return json.loads(json.dumps(self.j[name])) if name in self.j else default

    def put_json(self, name, obj):
        self.j[name] = json.loads(json.dumps(obj))

    def put(self, name, data):
        self.b[name] = data

    def get_frame(self, name):
        return self.f.get(name)

    def put_frame(self, name, df):
        self.f[name] = df.copy()


def ssga_xlsx() -> bytes:
    """운용사 엑셀 모양: 위에 설명 줄 몇 개, 그 아래 머리줄과 값."""
    rows = [["가짜 펀드 NAV 이력", None, None, None], ["As of", "12/02/2026", None, None], [None, None, None, None],
            ["Date", "NAV", "Shares Outstanding", "Total Net Assets"],
            ["02-Dec-2026", "101.50", "1,000,000", "101,500,000"], ["01-Dec-2026", "100.00", "990,000", "99,000,000"],
            ["28-Nov-2026", "99.00", "985,000", "97,515,000"]]
    buf = io.BytesIO()
    pd.DataFrame(rows).to_excel(buf, header=False, index=False)
    return buf.getvalue()


def proshares_csv() -> bytes:
    return ("Date,ProShares Name,Ticker,NAV,Prior NAV,NAV Change (%),Shares Outstanding (000),Assets Under Management\n"
            "12/02/2026,가짜 2배,TEST01,50.10,49.00,2.24,1250,62625000\n"
            "12/01/2026,가짜 2배,TEST01,49.00,48.50,1.03,1240,60760000\n").encode()


def fake_fetch(fail_first=False, calls=None):
    def fetch(url, params=None, headers=None):
        if calls is not None:
            calls.append(url)
        assert headers and "User-Agent" in headers
        if fail_first and "intermediary" in url:
            return Response(404, "not found")
        if url.endswith(".xlsx"):
            return Response(200, "", ssga_xlsx())
        return Response(200, proshares_csv().decode(), proshares_csv())
    return fetch


def test_parse_ssga_and_proshares():
    s = E.parse(ssga_xlsx(), "xlsx")
    assert list(s.columns) == E.COLS and len(s) == 3 and s["date"].is_monotonic_increasing
    assert s.iloc[-1]["shares"] == 1_000_000 and s.iloc[-1]["nav"] == pytest.approx(101.5)
    p = E.parse(proshares_csv(), "csv")
    assert p.iloc[-1]["shares"] == 1_250_000 and p.iloc[-1]["nav"] == pytest.approx(50.10)      # (000) → 좌
    assert p.iloc[-1]["net_assets"] == pytest.approx(62_625_000)


def test_fetch_tries_candidates_and_stores_raw_with_hash():
    calls = []
    st = MemStore()
    s = E.run(fake_fetch(fail_first=True, calls=calls), st, ["XLK", "SSO"], log=lambda *_: None, sleep=lambda *_: None)
    assert s["받음"] == 2 and not s["실패"]
    assert any("intermediary" in u for u in calls) and any("individual" in u for u in calls)        # 첫 후보 실패 → 다음 후보
    man = st.get_json(f"{E.ROOT}/manifest.json")
    assert man["XLK"]["url_idx"] == 1 and man["SSO"]["src"] == "proshares" and len(man["XLK"]["sha256"]) == 64
    assert f"{E.ROOT}/raw/ssga/XLK.xlsx" in st.b and f"{E.ROOT}/proshares/SSO.parquet" in st.f


def test_missing_columns_fail_loudly():
    bad = "Date,Price\n12/02/2026,1\n".encode()
    with pytest.raises(ValueError):
        E.parse(bad, "csv")


def test_empty_history_is_failure_and_keeps_previous():
    st = MemStore()
    E.run(fake_fetch(), st, ["SSO"], log=lambda *_: None, sleep=lambda *_: None)
    before = st.f[f"{E.ROOT}/proshares/SSO.parquet"].copy()
    header_only = "Date,ProShares Name,Ticker,NAV,Prior NAV,NAV Change (%),Shares Outstanding (000),Assets Under Management\n"

    def empty_fetch(url, params=None, headers=None):
        return Response(200, header_only, header_only.encode())
    s = E.run(empty_fetch, st, ["SSO"], log=lambda *_: None, sleep=lambda *_: None)
    assert s["받음"] == 0 and s["실패"] == ["SSO"]
    pd.testing.assert_frame_equal(st.f[f"{E.ROOT}/proshares/SSO.parquet"], before)              # 이전 이력 그대로
    assert st.get_json(f"{E.ROOT}/manifest.json")["SSO"]["rows"] == 2
