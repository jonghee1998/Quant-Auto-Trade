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


def etf_frame(days, holidays=()):
    """가짜 ETF 일별 + 지수 ETF(069500) 줄. holidays: 앞 날 값을 되풀이하는 휴장일 줄(KRX 응답 특성)."""
    rows = []
    for i, d in enumerate(days):
        rows.append({"date": d, "code": "069500", "name": "가짜 200", "close": 300.0 + i, "nav": 300.0 + i, "net_assets": 1, "value": 1e9 + i})
        for code, na in (("TEST01", 100), ("TEST02", 300), ("TEST03", 900), ("TEST04", 50), ("TEST05", 20), ("TEST06", 70), ("TEST07", 999),
                         ("TEST08", 80), ("TEST09", 5000)):
            rows.append({"date": d, "code": code, "name": code, "close": 100.0, "nav": 100.0, "net_assets": na, "value": 1e6})
    df = pd.DataFrame(rows)
    for h in holidays:
        prev = df[df["date"] == max(d for d in days if d < h)].copy()
        df = pd.concat([df, prev.assign(date=h)], ignore_index=True)
    return df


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


def _inputs(days, holidays=()):
    kd = pd.bdate_range("2024-01-01", days[-1])
    trade = kd[~((kd.month == 12) & (kd.day == 31)) & ~((kd.month == 1) & (kd.day == 1))]    # 지수 서비스는 거래일에만 줄을 준다
    idx = pd.DataFrame({"date": trade, "name": "코스피 200", "close": np.linspace(300, 420, len(trade))})
    etf = etf_frame(days, holidays)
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


def _days(a, b):
    return [d for d in pd.bdate_range(a, b) if (d.month, d.day) not in ((12, 31), (1, 1))]


def _k_full(monkeypatch, last):
    kd = pd.bdate_range("2024-01-01", last)
    monkeypatch.setattr(R10, "kodex_k", lambda idx, etf: (pd.Series(np.linspace(300, 420, len(kd)), index=kd), {}))


def test_record_restores_after_interrupt(monkeypatch):
    """기록은 적고 index 전에 멈춘 실행 → 다음 실행은 그 기록에서 고른 ETF·상태를 되살려 끊김 없이 이어 적는다."""
    days = _days("2026-12-03", "2027-01-15")
    _k_full(monkeypatch, days[-1])
    clean = St()
    L.record(_inputs(days), [NAMES, NAMES], clean, log=lambda *_: None)

    class Crash(St):
        def put_json(self, k, v):
            if k.endswith("index.json"):
                raise RuntimeError("index 전에 멈춤")
            super().put_json(k, v)

    st = Crash()
    early = _inputs(days)                                                       # 같은 시세, ETF 날만 2027-01-05까지
    early.etf = early.etf[pd.to_datetime(early.etf["date"]) <= pd.Timestamp("2027-01-05")]   # 12월 말 → 1월 바뀜(C1·B1)까지 적고 멈춤
    with pytest.raises(RuntimeError):
        L.record(early, [NAMES, NAMES], st, log=lambda *_: None)
    assert f"{L.ROOT}/index.json" not in st.j and f"{L.ROOT}/2027-01-05.json" in st.j
    inp = _inputs(days)
    inp.etf.loc[inp.etf["code"] == "TEST01", "net_assets"] = 10_000             # 다시 고르면 B_SPX가 바뀔 자료 — 되살리면 안 바뀐다
    again = St()
    again.j = dict(st.j)
    L.record(inp, [NAMES, NAMES], again, log=lambda *_: None)
    for d in days[days.index(pd.Timestamp("2027-01-06")):]:
        a, b = again.j[f"{L.ROOT}/{d.date()}.json"], clean.j[f"{L.ROOT}/{d.date()}.json"]
        assert a["picks"] == b["picks"] and a["rules"] == b["rules"] and a["state_after"] == b["state_after"]
    assert again.j[f"{L.ROOT}/index.json"]["state"] == clean.j[f"{L.ROOT}/index.json"]["state"]
    assert again.j[f"{L.ROOT}/2027-01-06.json"]["rules"]["C1_JAN"]["오늘"] == "TEST05"


def test_tilt_decision_waits_for_missing_levels(monkeypatch):
    """B1 달말 결정에 쓸 K·U 달말 값이 없으면 결정을 미루고, 자료가 생기면 다음 기록 날에 늦게 정한다."""
    days = _days("2026-12-03", "2027-01-08")
    late_k = pd.bdate_range("2026-06-01", days[-1])                             # 12달 전 달말이 없음
    monkeypatch.setattr(R10, "kodex_k", lambda idx, etf: (pd.Series(np.linspace(380, 420, len(late_k)), index=late_k), {}))
    st = St()
    dec = [d for d in days if d <= pd.Timestamp("2026-12-30")]
    L.record(_inputs(dec), [NAMES, NAMES], st, log=lambda *_: None)
    d30 = st.j[f"{L.ROOT}/2026-12-30.json"]["rules"]["B1_TILT"]
    assert d30["결정 미룸"] and d30["12-1 차이"] is None and not d30["내일 맞춤"] and d30["내일 K 몫"] == 0.5
    assert st.j[f"{L.ROOT}/index.json"]["state"]["B1_TILT"]["정한 달"] < "2026-12"   # 정한 달이 나아가지 않음
    _k_full(monkeypatch, days[-1])                                              # 자료가 들어옴
    L.record(_inputs(days), [NAMES, NAMES], st, log=lambda *_: None)
    j4 = st.j[f"{L.ROOT}/2027-01-04.json"]["rules"]["B1_TILT"]
    assert j4["늦게 정함"] and not j4["결정 미룸"] and j4["내일 K 몫"] == 0.8 and j4["내일 맞춤"]
    assert st.j[f"{L.ROOT}/2027-01-05.json"]["rules"]["B1_TILT"]["오늘 K 몫"] == 0.8
    assert st.j[f"{L.ROOT}/index.json"]["state"]["B1_TILT"]["정한 달"] == "2026-12"


def test_holiday_repeat_rows_are_not_trading_days(monkeypatch):
    """휴장일(12-31)에 앞 날을 되풀이한 ETF 줄이 와도 그날을 기록하지 않는다 — 러셀 ETF는 1월 첫 거래일에 '오늘'이 된다(Codex)."""
    days = _days("2026-12-03", "2027-01-08")
    _k_full(monkeypatch, days[-1])
    st = St()
    L.record(_inputs(days, holidays=[pd.Timestamp("2026-12-31")]), [NAMES, NAMES], st, log=lambda *_: None)
    assert f"{L.ROOT}/2026-12-31.json" not in st.j and "2026-12-31" not in st.j[f"{L.ROOT}/index.json"]["days"]
    assert st.j[f"{L.ROOT}/2026-12-30.json"]["rules"]["C1_JAN"] == {"오늘": "TEST02", "내일": "TEST05"}
    assert st.j[f"{L.ROOT}/2027-01-04.json"]["rules"]["C1_JAN"]["오늘"] == "TEST05"
