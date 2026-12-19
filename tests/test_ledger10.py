"""주문 없는 실시간 장부(10차 규칙): 합성 시세와 가짜 이름만, 인터넷·DB 없음."""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from quant.forecast import ledger10 as L
from quant.forecast import round10 as R10
from test_round10 import synth, synth_etf


class Store:
    def __init__(self):
        self.j = {}

    def get_json(self, k, default=None):
        return self.j.get(k, default)

    def put_json(self, k, v):
        self.j[k] = json.loads(json.dumps(v, default=str))


def inputs(end="2027-01-29"):
    idx, spy, fx, rate, ktr, _ = synth(end=end)
    etf = synth_etf(idx, spy, fx, ktr)
    return R10.Inputs(idx, etf, spy, fx, rate)


def test_extend_one_day_releases_todays_decision():
    a = R10.build_assets(*(lambda i: (R10.kodex_k(i.idx, i.etf)[0], i.spy, i.fx, i.rate))(inputs("2014-12-31")), k_kind=R10.K_NAV)
    e = L.extend_one_day(a)
    assert len(e.days) == len(a.days) + 1 and e.days[-1] > a.days[-1]
    assert all(e.level[k].iloc[-1] == a.level[k].iloc[-1] for k in a.level)
    kn = R10.Knobs()
    h0 = R10.run_rules(a, kn, ["C1_RM12"])["C1_RM12"]["held"]
    h1 = R10.run_rules(e, kn, ["C1_RM12"])["C1_RM12"]["held"]
    assert h1[:-1] == h0                                                   # 가짜 하루는 지난 결정을 바꾸지 않는다


def test_signals_use_only_data_until_end():
    inp = inputs()
    k = R10.kodex_k(inp.idx, inp.etf)[0].dropna()
    d = k.index[k.index >= "2026-12-02"][0]
    s1 = L.signals_on(inp, k, d)
    later = R10.Inputs(inp.idx, inp.etf, inp.spy * pd.Series(np.where(inp.spy.index > d, 3.0, 1.0), index=inp.spy.index), inp.fx, inp.rate)
    k2 = k * pd.Series(np.where(k.index > d, 0.2, 1.0), index=k.index)
    s2 = L.signals_on(later, k2, d)
    assert s1["rules"] == s2["rules"] and s1["date"] == str(d.date())     # 그날 뒤 값을 바꿔도 같다
    assert set(s1["rules"]) == set(L.RULES) and s1["rules"]["C1_RM12"]["오늘"] in ("K", "U", "C")
    assert 0 < s1["rules"]["B_8020"]["한국 몫"] < 1


def test_record_catches_up_write_once_and_no_values_in_log():
    inp = inputs()
    st, logs = Store(), []
    s = L.record(inp, st, sha="t", log=logs.append)
    days = st.j[f"{L.ROOT}/index.json"]["days"]
    assert s["적음"] == len(days) == min(L.MAX_CATCHUP, len(days)) and days[0] >= "2026-12-02"
    first = st.j[f"{L.ROOT}/{days[0]}.json"]
    st.j[f"{L.ROOT}/{days[0]}.json"] = first | {"rules": {"표시": "그대로"}}
    assert L.record(inp, st, sha="t", log=logs.append)["적음"] == 0      # 다시 돌려도 새로 적을 날이 없다
    assert st.j[f"{L.ROOT}/{days[0]}.json"]["rules"] == {"표시": "그대로"}  # 덮어쓰지 않는다
    assert all("C1_RM12" not in x and "한국 몫" not in x for x in logs)   # 공개 로그에 신호 값 없음


def test_record_skips_days_before_start():
    inp = inputs(end="2026-11-30")
    st = Store()
    assert L.record(inp, st, log=lambda *_: None)["적음"] == 0


def test_8020_state_due_on_band():
    days = pd.bdate_range("2026-03-02", periods=40)
    u = pd.Series(1.0, index=days)
    k = pd.Series(np.r_[np.ones(20), np.full(20, 2.0)], index=days)       # 한국이 두 배 → 몫이 띠(15~25%) 밖
    a = R10.Assets(days, {"K": k, "U": u, "C": pd.Series(1.0, index=days)}, {"K": k, "U": u}, pd.Series(1.0, index=days))
    share, due = L.state_8020(a, 0)
    assert abs(share - 0.2) < 1e-12 and not due                             # 다음 날(lag 1)에 이미 맞췄다
    share, due = L.state_8020(R10.Assets(days[:21], {kk: v.iloc[:21] for kk, v in a.level.items()}, a.sig, a.sig_cash), 0)
    assert share > 0.25 and due                                            # 띠를 벗어난 날 종가 뒤 → 내일 다시 맞춘다


def test_krx_recheck_refetches_recent_zero_days():
    from quant.kr import krx_index as KI
    st = Store()
    st.frames = {}
    st.get_frame = lambda k: st.frames.get(k)
    st.put_frame = lambda k, v: st.frames.__setitem__(k, v)
    import datetime as dt
    man = {d.isoformat(): 5 for d in KI.weekdays(KI.FIRST, dt.date(2026, 12, 2))}
    man |= {"2026-12-02": 0, "2026-11-20": 0}                              # 12-02는 아직 안 올라왔던 날, 11-20은 진짜 휴장일(7일 밖)
    st.j["kr/idx/manifest.json"] = man
    calls = []
    real = KI.raw
    KI.raw = lambda fetch, what, d, key: calls.append(d) or []
    try:
        KI.run(None, st, "k", "idx", 10, last=dt.date(2026, 12, 2), recheck=7, log=lambda *_: None, sleep=lambda s: None)
    finally:
        KI.raw = real
    assert dt.date(2026, 12, 2) in calls and dt.date(2026, 11, 20) not in calls and dt.date(2026, 12, 1) not in calls
