"""후보 장부(주문 없음): 가짜 ETF 목록·합성 K·U만, 인터넷 없음."""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from quant.forecast import ledger_cand as L
from quant.forecast import round10 as R10


class St:
    def __init__(self):
        self.j = {}

    def get_json(self, k, d=None):
        return json.loads(json.dumps(self.j[k])) if k in self.j else d

    def put_json(self, k, v):
        self.j[k] = json.loads(json.dumps(v))


NAMES = pd.DataFrame([
    {"code": "TEST01", "name": "가짜 미국S&P500", "index_name": None, "hedged": False},
    {"code": "TEST02", "name": "다른 미국S&P500", "index_name": None, "hedged": False},
    {"code": "TEST03", "name": "가짜 미국S&P500(H)", "index_name": None, "hedged": True},
    {"code": "TEST04", "name": "가짜 미국S&P500퀄리티", "index_name": None, "hedged": False},
    {"code": "TEST05", "name": "가짜 미국러셀2000", "index_name": None, "hedged": False},
    {"code": "TEST06", "name": "가짜 미국배당다우존스", "index_name": None, "hedged": False},
    {"code": "TEST07", "name": "가짜 미국배당다우존스타겟커버드콜", "index_name": None, "hedged": False},
    {"code": "TEST08", "name": "가짜 미국나스닥100", "index_name": None, "hedged": False},
    {"code": "TEST09", "name": "가짜 미국나스닥100레버리지", "index_name": None, "hedged": False},
])


def etf_frame(days):
    rows = []
    for d in days:
        for code, na in (("TEST01", 100), ("TEST02", 300), ("TEST03", 900), ("TEST04", 50), ("TEST05", 20), ("TEST06", 70), ("TEST07", 999),
                         ("TEST08", 80), ("TEST09", 5000)):
            rows.append({"date": d, "code": code, "name": code, "close": 100.0, "nav": 100.0, "net_assets": na})
    return pd.DataFrame(rows)


def test_pick_largest_plain_unhedged():
    p = L.pick([NAMES, NAMES], etf_frame([pd.Timestamp("2026-12-04")]))
    assert p == {"B_SPX": "TEST02", "E2_QUAL": "TEST04", "C1_JAN": "TEST05", "D1_HDIV": "TEST06", "D2_NDX": "TEST08"}   # 헤지·커버드콜·레버리지 빼고 순자산 큰 것
    ago = NAMES[NAMES["code"] != "TEST02"]
    assert L.pick([ago, NAMES], etf_frame([pd.Timestamp("2026-12-04")]))["B_SPX"] == "TEST01"                       # 1년 전 목록에도 있어야


def test_krx_next_and_january_rule():
    assert L.krx_next(pd.Timestamp("2026-12-30")) == pd.Timestamp("2027-01-04")          # 12-31·1-1 휴장, 주말 건넘
    assert L.jan_state(pd.Timestamp("2026-12-30"), "S", "R") == "R"                        # 12월 마지막 거래일 → 1월 첫 거래일에 들어감
    assert L.jan_state(pd.Timestamp("2027-01-15"), "S", "R") == "R"
    assert L.jan_state(pd.Timestamp("2027-01-29"), "S", "R") == "S"                        # 1월 마지막 거래일 → 2월 첫 거래일에 나옴
    assert L.jan_state(pd.Timestamp("2027-03-02"), "S", "R") == "S"


def test_tilt_target_12_1():
    m = pd.period_range("2025-01", "2026-12", freq="M")
    k = pd.Series(np.linspace(100, 130, len(m)), index=m)
    u = pd.Series(np.linspace(100, 110, len(m)), index=m)
    tgt, diff = L.tilt_target(k, u, pd.Period("2026-12", "M"))
    a, b = pd.Period("2026-11", "M"), pd.Period("2025-12", "M")
    assert diff == pytest.approx((k[a] / k[b] - 1) - (u[a] / u[b] - 1)) and tgt == 0.8
    assert L.tilt_target(k, u, pd.Period("2025-06", "M")) == (None, None)


def _inputs(days):
    kd = pd.bdate_range("2024-01-01", days[-1])
    idx = pd.DataFrame({"date": kd, "name": "코스피 200", "close": np.linspace(300, 420, len(kd))})
    etf = etf_frame(days)
    spy = pd.Series(np.linspace(400, 450, len(kd)), index=kd)
    fx = pd.Series(1300.0, index=kd)
    return R10.Inputs(idx, etf, spy, fx, pd.Series(dtype=float))


def test_record_once_and_fixed_picks(monkeypatch):
    days = list(pd.bdate_range("2026-12-03", "2027-02-05"))
    days = [d for d in days if not (d.month == 12 and d.day == 31) and not (d.month == 1 and d.day == 1)]
    inp = _inputs(days)
    kd = pd.bdate_range("2024-01-01", days[-1])
    monkeypatch.setattr(R10, "kodex_k", lambda idx, etf: (pd.Series(np.linspace(300, 420, len(kd)), index=kd), {}))
    st = St()
    s1 = L.record(inp, [NAMES, NAMES], st, log=lambda *_: None)
    assert s1["적음"] == 30 and st.j[f"{L.ROOT}/index.json"]["days"][0] == "2026-12-04"       # START부터, 한 번에 최대 30일
    first = st.j[f"{L.ROOT}/2026-12-04.json"]
    assert first["rules"]["C1_JAN"] == {"오늘": "TEST02", "내일": "TEST02"} and first["picks"]["E2_QUAL"] == "TEST04"
    dec30 = st.j[f"{L.ROOT}/2026-12-30.json"]
    assert dec30["rules"]["C1_JAN"]["내일"] == "TEST05" and dec30["rules"]["B1_TILT"]["12-1 차이"] is not None   # 달말 결정
    st.j[f"{L.ROOT}/2026-12-04.json"]["rules"]["B_SPX"]["오늘"] = "바꿈"
    s2 = L.record(inp, [NAMES, NAMES], st, log=lambda *_: None)
    assert st.j[f"{L.ROOT}/2026-12-04.json"]["rules"]["B_SPX"]["오늘"] == "바꿈" and s2["적은 날 수(전체)"] == len(days) - 1   # 덮어쓰지 않음
    feb2 = st.j[f"{L.ROOT}/2027-01-29.json"]
    assert feb2["rules"]["C1_JAN"] == {"오늘": "TEST05", "내일": "TEST02"}
    assert st.j[f"{L.ROOT}/index.json"]["picks"] == first["picks"]


def test_record_waits_when_etf_missing():
    st = St()
    inp = _inputs([pd.Timestamp("2026-12-04")])
    inp.etf = inp.etf[inp.etf["code"] != "TEST08"]
    s = L.record(inp, [NAMES, NAMES], st, log=lambda *_: None)
    assert s["적음"] == 0 and not st.j[f"{L.ROOT}/index.json"]["days"]
