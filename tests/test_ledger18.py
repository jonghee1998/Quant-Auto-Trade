"""18차 K1 실시간 장부(주문 없음) — 합성 국내 ETF 자료·가짜 이름만(인터넷 없음)."""
from __future__ import annotations

import pandas as pd
import pytest

from quant.forecast import ledger18 as L
from quant.forecast import round10 as R10
from quant.forecast import round18 as R


class MemStore:
    def __init__(self):
        self.j = {}

    def get_json(self, name, default=None):
        return self.j.get(name, default)

    def put_json(self, name, obj):
        self.j[name] = __import__("json").loads(__import__("json").dumps(obj))


@pytest.fixture(scope="module")
def k():
    import sys
    sys.path.insert(0, "tests")
    import test_round18 as T
    kr = T.synth_kr(start="2018-01-02", end="2025-03-31", seed=2)
    return R.build_k(kr, R10.etf_trading_days(kr), {}, end=pd.Timestamp("2025-03-31"))


def test_records_from_start_with_last_month_decision(k, monkeypatch):
    monkeypatch.setattr(L, "START", pd.Timestamp("2024-11-11"))
    st = MemStore()
    s = L.record(k, st, log=lambda *_: None)
    assert s["적음"] == 30                                           # 최대 30일 따라잡기
    first = st.get_json(f"{L.ROOT}/2024-11-11.json")
    assert first["nav"] == pytest.approx(1.0) and first["체결"]["신호 날"] == "2024-10-31"   # 시작 전 마지막으로 끝난 달의 결정
    cell = L.k1_cell()
    t_pos = k.days.get_loc(pd.Timestamp("2024-10-31"))
    want = L.decide(k, cell, t_pos, R.k_flows(k))
    assert first["보유"] == want and len(want) == R.rule_n(len(R.k_eligible(k, t_pos - 1, R.k_reps(k, t_pos - 1))))
    dec_day = [x for x in st.j if x.endswith("2024-12-02.json")]
    assert dec_day and st.get_json(dec_day[0])["체결"]["신호 날"] == "2024-11-29"     # 다음 달 첫 기록 날(T+1)에 정하고 체결


def test_append_only_and_rule_hash_stop(k, monkeypatch):
    monkeypatch.setattr(L, "START", pd.Timestamp("2024-11-11"))
    st = MemStore()
    L.record(k, st, log=lambda *_: None)
    snap = dict(st.j)
    s2 = L.record(k, st, log=lambda *_: None)                        # 다음 실행: 새 날만
    assert s2["적음"] > 0 and all(st.j[x] == snap[x] for x in snap if x != f"{L.ROOT}/index.json")
    idx = st.get_json(f"{L.ROOT}/index.json")
    idx["cell_hash"] = "다른규칙"
    st.put_json(f"{L.ROOT}/index.json", idx)
    assert L.record(k, st, log=lambda *_: None)["이유"] == "규칙 다름"


def test_restore_from_record_when_index_missing(k, monkeypatch):
    monkeypatch.setattr(L, "START", pd.Timestamp("2024-11-11"))
    monkeypatch.setattr(L, "MAX_CATCHUP", 5)
    st = MemStore()
    L.record(k, st, log=lambda *_: None)
    idx = st.get_json(f"{L.ROOT}/index.json")
    st.put_json(f"{L.ROOT}/index.json", {})                          # index가 비어도 적힌 날은 되살리고 이어서 적는다
    s = L.record(k, st, log=lambda *_: None)
    assert s["적은 날 수(전체)"] == len(idx["days"]) + 5
