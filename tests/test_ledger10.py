"""주문 없는 실시간 장부(10차 규칙): 합성 시세와 가짜 이름만, 인터넷·DB 없음."""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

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
    want = due_days(inp)
    days = st.j[f"{L.ROOT}/index.json"]["days"]
    assert len(want) > L.MAX_CATCHUP == 30 == s["적음"] and days == want[:30]   # 앞쪽부터 30일
    first = st.j[f"{L.ROOT}/{days[0]}.json"]
    st.j[f"{L.ROOT}/{days[0]}.json"] = first | {"rules": {"표시": "그대로"}}
    assert L.record(inp, st, sha="t", log=logs.append)["적음"] == len(want) - 30   # 둘째 실행은 나머지
    assert st.j[f"{L.ROOT}/index.json"]["days"] == want
    assert L.record(inp, st, sha="t", log=logs.append)["적음"] == 0      # 다시 돌려도 새로 적을 날이 없다
    assert st.j[f"{L.ROOT}/{days[0]}.json"]["rules"] == {"표시": "그대로"}  # 덮어쓰지 않는다
    assert all("C1_RM12" not in x and "한국 몫" not in x for x in logs)   # 공개 로그에 신호 값 없음


def due_days(inp):
    """START 이후 K가 있는 한국 거래일(장부가 적어야 할 날 전부)."""
    k = R10.kodex_k(inp.idx, inp.etf)[0].dropna()
    return [str(d.date()) for d in k.index if d >= L.START]


def day_files(st):
    return sorted(p.split("/")[-1][:-5] for p in st.j if not p.endswith("index.json"))


def test_backlog_over_forty_days_has_no_gap():
    inp = inputs(end="2027-02-05")
    want, st = due_days(inp), Store()
    assert 40 < len(want) <= 60 and want[0] == "2026-12-02"
    for _ in range(2):
        L.record(inp, st, log=lambda *_: None)
    assert st.j[f"{L.ROOT}/index.json"]["days"] == want == day_files(st)


@pytest.mark.parametrize("hole", [False, True])
def test_record_waits_for_us_close_then_matches_clean_run(hole):
    """2026-12-09에 필요한 미국 2026-12-08 종가가 없으면(뒤 날 값이 있어도) 그날부터 안 적고, 자료가 오면 처음부터 있던 경우와 같게 적는다."""
    inp = inputs(end="2026-12-11")
    t = pd.Timestamp("2026-12-08")
    spy = inp.spy.drop(t) if hole else inp.spy[inp.spy.index < t]
    late = R10.Inputs(inp.idx, inp.etf, spy, inp.fx, inp.rate)
    st, clean, logs = Store(), Store(), []
    s = L.record(late, st, sha="t", log=logs.append)
    before = ["2026-12-02", "2026-12-03", "2026-12-04", "2026-12-07", "2026-12-08"]
    assert s["기다림"] == "2026-12-09" and s["적음"] == 5
    assert day_files(st) == before == st.j[f"{L.ROOT}/index.json"]["days"]
    assert any("2026-12-09" in x and "미국 시세 늦음" in x for x in logs)
    assert all("C1_RM12" not in x and "한국 몫" not in x for x in logs)
    kept = {d: st.j[f"{L.ROOT}/{d}.json"] for d in before}

    again = L.record(late, st, sha="t", log=logs.append)                    # 아직 안 왔으면 계속 기다린다
    assert again["적음"] == 0 and again["기다림"] == "2026-12-09" and day_files(st) == before

    s2 = L.record(inp, st, sha="t", log=logs.append)
    L.record(inp, clean, sha="t", log=logs.append)
    assert s2["적음"] == 3 and "기다림" not in s2 and day_files(st) == day_files(clean) == due_days(inp)
    for d in ("2026-12-09", "2026-12-10", "2026-12-11"):
        a, b = (x.j[f"{L.ROOT}/{d}.json"] for x in (st, clean))
        assert {k: v for k, v in a.items() if k != "written_at"} == {k: v for k, v in b.items() if k != "written_at"}
    assert all(st.j[f"{L.ROOT}/{d}.json"] == v for d, v in kept.items())    # 앞서 적은 날은 그대로


def test_existing_day_files_kept_without_us_check():
    """날 파일은 있는데 index가 없으면(지난 실행이 중간에 멈춤) 미국 시세가 늦어도 그대로 두고 index만 채운다."""
    inp = inputs(end="2026-12-08")
    st = Store()
    L.record(inp, st, log=lambda *_: None)
    files = {k: v for k, v in st.j.items() if not k.endswith("index.json")}
    st.j = dict(files)
    late = R10.Inputs(inp.idx, inp.etf, inp.spy[inp.spy.index < "2026-11-30"], inp.fx, inp.rate)
    s = L.record(late, st, log=lambda *_: None)
    assert s["적음"] == 0 and "기다림" not in s and st.j[f"{L.ROOT}/index.json"]["days"] == due_days(inp)
    assert {k: v for k, v in st.j.items() if not k.endswith("index.json")} == files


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
