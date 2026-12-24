"""ETF 좌수 받기(17차 설계 #335): 가짜 응답만(가짜 티커 값은 합성), 인터넷 없음."""
from __future__ import annotations

import io
import json
from datetime import date, timedelta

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


def test_px_extra_and_tiingo_prices_stored():
    assert "XLK" not in E.px_extra() and "XBI" in E.px_extra()                                   # DB 목록에 있는 것은 안 받음
    body = json.dumps([{"date": "2026-12-01T00:00:00.000Z", "close": 10.0, "adjClose": 9.0, "open": 10, "high": 10, "low": 10, "volume": 100},
                       {"date": "2026-12-02T00:00:00.000Z", "close": 11.0, "adjClose": 9.9, "open": 11, "high": 11, "low": 11, "volume": 200}])
    calls = []

    def fetch(url, params=None, headers=None):
        calls.append((url, headers))
        if "/test02/" in url:
            return Response(200, "[]", b"[]")
        return Response(200, body, body.encode())
    st = MemStore()
    s = E.run_px(fetch, st, ["TEST01", "TEST02"], "가짜토큰", log=lambda *_: None, sleep=lambda *_: None)
    assert s["받음"] == 1 and s["실패"] == ["TEST02"]                                            # 빈 응답은 실패, 저장 안 함
    df = st.f[f"{E.PX_ROOT}/TEST01.parquet"]
    assert list(df.columns) == ["date", "close", "adj_close", "volume"] and df["adj_close"].iloc[-1] == pytest.approx(9.9)
    assert f"{E.PX_ROOT}/TEST02.parquet" not in st.f and calls[0][1]["Authorization"].startswith("Token ")


# ---------------------------------------------------------------- 덮어쓰기 보호(가짜 합성 값만)

PS_HEAD = "Date,ProShares Name,Ticker,NAV,Prior NAV,NAV Change (%),Shares Outstanding (000),Assets Under Management\n"


def ps_csv(n: int, *, shares_every_other_blank=False, nav_blank=False, assets_blank=False) -> bytes:
    rows = []
    for i in range(n):
        d = date(2026, 1, 1) + timedelta(days=i)
        shares = "" if shares_every_other_blank and i % 2 else str(1000 + i)
        rows.append(f"{d:%m/%d/%Y},가짜 2배,TEST01,{'' if nav_blank else 50 + i / 10},49.00,1.0,{shares},{'' if assets_blank else 60000000 + i}")
    return (PS_HEAD + "\n".join(rows) + "\n").encode()


def ps_fetch(bodies: dict):
    """티커별 CSV 본문(없는 티커는 404)."""
    def fetch(url, params=None, headers=None):
        for t, b in bodies.items():
            if f"/{t}-historical_nav.csv" in url:
                return Response(200, b.decode(), b)
        return Response(404, "not found")
    return fetch


def go(bodies, st, tickers=None):
    return E.run(ps_fetch(bodies), st, tickers or list(bodies), log=lambda *_: None, sleep=lambda *_: None)


def snap(st: MemStore):
    return (dict(st.b), {k: (v.to_csv(index=False) if hasattr(v, "to_csv") else v) for k, v in st.f.items()}, json.loads(json.dumps(st.j)))


def test_run_keeps_stored_when_shrunk_etf():
    st = MemStore()
    go({"SSO": ps_csv(100)}, st)
    before = snap(st)
    logs = []
    s = E.run(ps_fetch({"SSO": ps_csv(50)}), st, ["SSO"], log=logs.append, sleep=lambda *_: None)
    assert s["받음"] == 0 and s["실패"] == ["SSO"] and s["덮지 않음"] == ["SSO"]
    assert snap(st) == before and any("SSO: 덮지 않음(" in x for x in logs)


def test_run_keeps_when_half_shares_blank():
    st = MemStore()
    go({"SSO": ps_csv(100)}, st)
    before = snap(st)
    s = go({"SSO": ps_csv(100, shares_every_other_blank=True)}, st)                   # 날짜 수는 같고 좌수 절반이 빈 칸
    assert s["받음"] == 0 and s["덮지 않음"] == ["SSO"] and snap(st) == before


def test_run_keeps_when_nav_all_blank():
    st = MemStore()
    go({"SSO": ps_csv(100)}, st)
    before = snap(st)
    s = go({"SSO": ps_csv(100, nav_blank=True)}, st)
    assert s["받음"] == 0 and s["덮지 않음"] == ["SSO"] and snap(st) == before


def test_run_keeps_when_net_assets_all_blank():
    st = MemStore()
    go({"SSO": ps_csv(100)}, st)
    before = snap(st)
    s = go({"SSO": ps_csv(100, assets_blank=True)}, st)
    assert s["받음"] == 0 and s["덮지 않음"] == ["SSO"] and snap(st) == before


def test_run_saves_when_stored_nav_and_assets_were_blank():
    st = MemStore()
    go({"SSO": ps_csv(100, nav_blank=True, assets_blank=True)}, st)
    s = go({"SSO": ps_csv(101, nav_blank=True, assets_blank=True)}, st)                # 저장본이 원래 빈 열은 검사하지 않음
    assert s["받음"] == 1 and "덮지 않음" not in s and st.get_json(f"{E.ROOT}/manifest.json")["SSO"]["rows"] == 101
    assert len(st.f[f"{E.ROOT}/proshares/SSO.parquet"]) == 101


def test_run_shrunk_one_name_others_saved_etf():
    st = MemStore()
    go({"SSO": ps_csv(100), "QLD": ps_csv(100)}, st)
    s = go({"SSO": ps_csv(50), "QLD": ps_csv(120)}, st)
    assert s["받음"] == 1 and s["덮지 않음"] == ["SSO"] and s["실패"] == ["SSO"]
    assert len(st.f[f"{E.ROOT}/proshares/SSO.parquet"]) == 100 and len(st.f[f"{E.ROOT}/proshares/QLD.parquet"]) == 120
    assert st.get_json(f"{E.ROOT}/manifest.json")["QLD"]["rows"] == 120 and st.get_json(f"{E.ROOT}/manifest.json")["SSO"]["rows"] == 100


def test_run_same_response_twice_saves_again_etf():
    st = MemStore()
    go({"SSO": ps_csv(100)}, st)
    s = go({"SSO": ps_csv(100)}, st)
    assert s["받음"] == 1 and s["실패"] == [] and "덮지 않음" not in s


def test_run_accepts_after_stored_removed_etf():
    st = MemStore()
    go({"SSO": ps_csv(100)}, st)
    del st.f[f"{E.ROOT}/proshares/SSO.parquet"]
    del st.j[f"{E.ROOT}/manifest.json"]["SSO"]
    s = go({"SSO": ps_csv(50)}, st)
    assert s["받음"] == 1 and "덮지 않음" not in s and st.get_json(f"{E.ROOT}/manifest.json")["SSO"]["rows"] == 50


class FailRead(MemStore):
    """fail_on에 든 저장 이름을 읽으면 예외(저장본 읽기 실패 흉내)."""
    def __init__(self, fail_on=()):
        super().__init__()
        self.fail_on = set(fail_on)

    def get_frame(self, name):
        if name in self.fail_on or "*" in self.fail_on:
            raise OSError("읽기 실패")
        return super().get_frame(name)


def test_etf_get_frame_error_writes_nothing():
    st = FailRead({"*"})
    with pytest.raises(OSError):
        go({"SSO": ps_csv(100)}, st)
    assert st.b == {} and st.f == {} and st.j == {}
    st2 = FailRead({"*"})
    with pytest.raises(OSError):
        E.run_px(px_fetch({"TEST01": 10}), st2, ["TEST01"], "가짜토큰", log=lambda *_: None, sleep=lambda *_: None)
    assert st2.b == {} and st2.f == {} and st2.j == {}


def test_run_second_ticker_error_keeps_first_consistent():
    st = FailRead()
    go({"SSO": ps_csv(100), "QLD": ps_csv(100)}, st)
    qld_before = (st.b[f"{E.ROOT}/raw/proshares/QLD.csv"], st.f[f"{E.ROOT}/proshares/QLD.parquet"].to_csv(index=False),
                  dict(st.get_json(f"{E.ROOT}/manifest.json")["QLD"]))
    st.fail_on = {f"{E.ROOT}/proshares/QLD.parquet"}
    with pytest.raises(OSError):
        go({"SSO": ps_csv(110), "QLD": ps_csv(120)}, st)
    m = st.get_json(f"{E.ROOT}/manifest.json")
    assert len(st.f[f"{E.ROOT}/proshares/SSO.parquet"]) == 110 and m["SSO"]["rows"] == 110                  # 첫째: parquet와 manifest가 맞음
    assert m["SSO"]["last"] == str(st.f[f"{E.ROOT}/proshares/SSO.parquet"]["date"].max().date())
    assert st.b[f"{E.ROOT}/raw/proshares/SSO.csv"] == ps_csv(110)
    assert (st.b[f"{E.ROOT}/raw/proshares/QLD.csv"], st.f[f"{E.ROOT}/proshares/QLD.parquet"].to_csv(index=False), m["QLD"]) == qld_before   # 둘째: 그대로


def px_fetch(n_by_ticker: dict):
    def fetch(url, params=None, headers=None):
        for t, n in n_by_ticker.items():
            if f"/{t.lower()}/" in url:
                body = json.dumps([{"date": f"{date(2025, 1, 1) + timedelta(days=i)}T00:00:00.000Z", "close": 10.0, "adjClose": 9.0, "open": 10,
                                    "high": 10, "low": 10, "volume": 100} for i in range(n)])
                return Response(200, body, body.encode())
        return Response(404, "not found")
    return fetch


def go_px(n_by_ticker, st, tickers=None):
    return E.run_px(px_fetch(n_by_ticker), st, tickers or list(n_by_ticker), "가짜토큰", log=lambda *_: None, sleep=lambda *_: None)


def test_run_px_keeps_stored_when_shrunk():
    st = MemStore()
    go_px({"TEST01": 100, "TEST02": 100}, st)
    before = snap(st)
    s = go_px({"TEST01": 50, "TEST02": 100}, st)
    assert s["받음"] == 1 and s["실패"] == ["TEST01"] and s["덮지 않음"] == ["TEST01"]
    s = go_px({"TEST01": 50}, st)
    assert s["받음"] == 0 and s["덮지 않음"] == ["TEST01"] and snap(st)[0] == before[0]
    assert len(st.f[f"{E.PX_ROOT}/TEST01.parquet"]) == 100 and st.get_json(f"{E.PX_ROOT}/manifest.json")["TEST01"]["rows"] == 100
    only = MemStore()
    go_px({"TEST01": 100}, only)
    saved = snap(only)
    go_px({"TEST01": 50}, only)
    assert snap(only) == saved


def test_run_px_same_response_twice_saves_again():
    st = MemStore()
    go_px({"TEST01": 100}, st)
    s = go_px({"TEST01": 100}, st)
    assert s["받음"] == 1 and s["실패"] == [] and "덮지 않음" not in s
    s = go_px({"TEST01": 130}, st)
    assert s["받음"] == 1 and st.get_json(f"{E.PX_ROOT}/manifest.json")["TEST01"]["rows"] == 130


def test_run_px_second_ticker_error_keeps_first_consistent():
    st = FailRead()
    go_px({"TEST01": 100, "TEST02": 100}, st)
    t2 = (st.f[f"{E.PX_ROOT}/TEST02.parquet"].to_csv(index=False), dict(st.get_json(f"{E.PX_ROOT}/manifest.json")["TEST02"]))
    st.fail_on = {f"{E.PX_ROOT}/TEST02.parquet"}
    with pytest.raises(OSError):
        go_px({"TEST01": 110, "TEST02": 120}, st)
    m = st.get_json(f"{E.PX_ROOT}/manifest.json")
    assert len(st.f[f"{E.PX_ROOT}/TEST01.parquet"]) == 110 and m["TEST01"]["rows"] == 110
    assert m["TEST01"]["last"] == str(st.f[f"{E.PX_ROOT}/TEST01.parquet"]["date"].max().date())
    assert (st.f[f"{E.PX_ROOT}/TEST02.parquet"].to_csv(index=False), m["TEST02"]) == t2


def test_main_exit_code_etf_shares(monkeypatch):
    import sys

    import quant.dl.store as S
    import quant.ingest.http as H
    monkeypatch.setattr(S, "configured", lambda *a, **k: True)
    monkeypatch.setattr(S, "R2", lambda: MemStore())
    monkeypatch.setattr(H, "requests_fetch", lambda: None)
    monkeypatch.setenv("TIINGO_TOKEN", "가짜토큰")
    ok, kept = {"받음": 1, "실패": []}, {"받음": 1, "실패": ["B"], "덮지 않음": ["B"]}
    for argv, fn in ((["x", "--tickers", "SSO"], "run"), (["x", "--px", "XBI"], "run_px")):
        monkeypatch.setattr(sys, "argv", argv)
        for res, code in ((ok, 0), (kept, 1)):
            monkeypatch.setattr(E, fn, lambda *a, _r=res, **k: _r)
            assert E.main() == code
