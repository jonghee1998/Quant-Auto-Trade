"""21차 V1_VMT 실시간 장부(주문 없음) — 합성 시세·가짜 보관소만(인터넷·DB 없음)."""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from quant.forecast import ledger21 as L
from quant.forecast import round11 as R11
from quant.forecast import round21 as R21

ETFS = {b: R21.ETF[b] for b in L.BOWLS}
DRIFT = {"HITEC": 0.0006, "ENRGY": 0.0001, "MONEY": 0.0003, "MANUF": 0.0004, "BIGVAL": 0.0005, "U": 0.0004}


class MemStore:
    def __init__(self):
        self.j = {}

    def get_json(self, name, default=None):
        return json.loads(json.dumps(self.j[name])) if name in self.j else default

    def put_json(self, name, obj):
        self.j[name] = json.loads(json.dumps(obj, default=str))


def synth(end="2027-03-05", seed=5):
    """가짜 ETF 수정 종가(코드별)와 6개월 늦춘 가치 표."""
    from quant.market_calendar import us_sessions
    e = pd.Timestamp(end)
    days = pd.DatetimeIndex([pd.Timestamp(d) for d in us_sessions(L.READ_FROM.date(), e.date())])
    rng = np.random.default_rng(seed)
    etf = {ETFS[b]: pd.Series(100 * np.cumprod(1 + DRIFT[b] + 0.01 * rng.standard_normal(len(days))), index=days) for b in L.BOWLS}
    xi = pd.date_range("2008-01-01", "2026-01-01", freq="YS")
    x = pd.DataFrame(rng.standard_normal((len(xi), 5)), index=xi, columns=[b for b in L.BOWLS if b != "U"])
    return etf, x


def inp_of(etf, x, today):
    return L.build_inp(etf, x, pd.Timestamp(today) - pd.Timedelta(days=1))


@pytest.fixture(scope="module")
def data():
    return synth()


def run(inp, st, today, **k):
    logs = []
    s = L.record(inp, st, today=pd.Timestamp(today), log=logs.append, **k)
    return s, logs


def test_first_day_2027_01_04(data):
    etf, x = data
    spy_calls = []
    orig = L.advance
    L.advance = lambda H, P, d, prev: (spy_calls.append(d), orig(H, P, d, prev))[1]
    try:
        st = MemStore()
        s, _ = run(inp_of(etf, x, "2027-01-05"), st, "2027-01-05")
    finally:
        L.advance = orig
    rec = st.get_json(f"{L.ROOT}/2027-01-04.json")
    assert rec and s["적음"] == 1 and rec["기록"][L.LINE]["nav"] == 1.0
    for r in rec["기록"][L.LINE]["묶음"]:
        assert len(r["보유"]) == 2 and r["결정"] is None and r["체결"] is None
    inp = inp_of(etf, x, "2027-01-05")
    want = [sorted(R21.sleeve_decisions(R21.scores({T: L.frame_at(inp, T)}, ["v", "m", "r"], L.BOWLS))[k][T])
            for k, T in enumerate(L.last_before((mo,), pd.Timestamp("2027-01-04")) for mo in L.SLEEVES)]
    assert [r["보유"] for r in rec["기록"][L.LINE]["묶음"]] == want          # 2026-01·04·07·10 결정 그대로
    assert [L.last_before((mo,), pd.Timestamp("2027-01-04")).date().isoformat() for mo in L.SLEEVES] == ["2026-01-30", "2026-04-30", "2026-07-31", "2026-10-30"]
    assert spy_calls == []                                                   # 봉인 구간(2025-07~2026-12) 수익은 한 번도 계산하지 않음
    idx = st.get_json(f"{L.ROOT}/index.json")
    assert idx["cell_hash"] == L.cell_hash() and idx["start"] == "2027-01-04" and rec["기록"]["V0_MT"] and rec["기록"][L.EW]   # 그림자 줄도 같은 파일


def test_january_sleeve_only_trades_next_day_with_cost(data):
    etf, x = data
    inp = inp_of(etf, x, "2027-02-04")
    st = MemStore()
    run(inp, st, "2027-02-04")
    jan29, feb1 = (st.get_json(f"{L.ROOT}/{d}.json") for d in ("2027-01-29", "2027-02-01"))
    dec = [r["결정"] for r in jan29["기록"][L.LINE]["묶음"]]
    assert dec[0] and dec[0]["신호 날"] == "2027-01-29" and all(d is None for d in dec[1:])     # 1월 묶음만 다시 고름
    assert all(r["체결"] is None for r in jan29["기록"][L.LINE]["묶음"])
    tr = [r["체결"] for r in feb1["기록"][L.LINE]["묶음"]]
    assert tr[0] and tr[0]["신호 날"] == "2027-01-29" and all(t is None for t in tr[1:])       # 2027-02-01 종가에 그 묶음만
    # round11.book과 같은 평가액: 2026-10-30 결정 보유 그대로 + 1월 묶음만 1/29 결정
    P, R = inp.P, inp.P.pct_change(fill_method=None)
    for k, r in enumerate(feb1["기록"][L.LINE]["묶음"]):
        assert r["보유"] == sorted(st.get_json(f"{L.ROOT}/2027-02-01.json")["state_after"][L.LINE][k]["held"])
    sl0_after = jan29["state_after"][L.LINE][0]["pend"]["tgt"]
    first = jan29["기록"][L.LINE]["묶음"][0]["보유"]
    days = P.index
    cs = pd.Series(R21.COST, index=days)
    cs.loc["2027-01-04"] = 0.0
    dd = {days[days.get_loc(pd.Timestamp("2027-01-04")) - 1]: {b: 0.5 for b in st.get_json(f"{L.ROOT}/2027-01-04.json")["기록"][L.LINE]["묶음"][0]["보유"]},
          pd.Timestamp("2027-01-29"): sl0_after}
    nav, _ = R11.book(R[R21.ALL], pd.Series(0.0, index=days), dd, pd.Timestamp("2027-01-04"), cs, 0.0, extra_fee={b: R21.FEE for b in R21.BOWLS})
    assert feb1["기록"][L.LINE]["묶음"][0]["평가액"] == pytest.approx(nav.loc["2027-02-01"], rel=1e-12)
    assert first != [] and feb1["기록"][L.LINE]["묶음"][0]["체결"]["거래 비중"] == pytest.approx(tr[0]["거래 비중"])


def test_missing_close_waits_then_writes_after_arrival(data):
    etf, x = data
    etf = {k: v.copy() for k, v in etf.items()}
    xle = etf["XLE"]
    keep = xle.loc[pd.Timestamp("2027-01-15")]
    etf["XLE"] = xle.drop(pd.Timestamp("2027-01-15"))                          # SPY 종가는 있고 XLE 종가만 아직 없음
    st = MemStore()
    s, logs = run(inp_of(etf, x, "2027-01-20"), st, "2027-01-20")
    assert st.get_json(f"{L.ROOT}/2027-01-15.json") is None and st.get_json(f"{L.ROOT}/2027-01-14.json")
    assert s["기다림"] == ["2027-01-15", "2027-01-19"] and st.get_json(f"{L.ROOT}/2027-01-19.json") is None   # 그날과 뒤 날
    assert s["마지막 날"] == "2027-01-14"
    etf["XLE"] = xle                                                           # 종가가 온 뒤 다음 실행
    snap = {k: v for k, v in st.j.items() if k.endswith(".json") and "index" not in k}
    s2, _ = run(inp_of(etf, x, "2027-01-20"), st, "2027-01-20")
    assert "기다림" not in s2 and s2["마지막 날"] == "2027-01-19" and keep == xle.loc["2027-01-15"]
    assert all(st.j[k] == v for k, v in snap.items())                          # 이미 적은 날은 그대로
    assert st.get_json(f"{L.ROOT}/2027-01-15.json")["기록"][L.LINE]["nav"] != st.get_json(f"{L.ROOT}/2027-01-14.json")["기록"][L.LINE]["nav"]
    # 오늘 체결할 새 매수 대상(pend.tgt)의 종가도 있어야 적는다
    state = st.get_json(f"{L.ROOT}/index.json")["state"]
    for name in L.PARTS:
        for sl in state[name]:
            sl["H"] = {k: v for k, v in sl["H"].items() if k != "BIGVAL"}
    state[L.EW]["H"] = {k: v for k, v in state[L.EW]["H"].items() if k != "BIGVAL"}
    state[next(iter(L.PARTS))][0]["pend"] = {"tgt": {"BIGVAL": 1.0}, "from": "2027-01-29"}
    inp = inp_of(etf, x, "2027-02-03")
    d = pd.Timestamp("2027-02-01")
    assert "BIGVAL" in L.needed(state) and L.ready(inp, d, state)
    P = inp.P.copy()
    P.loc[d, "BIGVAL"] = np.nan
    assert not L.ready(L.Inp(P, inp.x), d, state)


def test_cut_compare_and_cell_hash_stop_without_writing(data, monkeypatch):
    etf, x = data
    inp = inp_of(etf, x, "2027-01-08")
    real = L.frame_at

    def leaky(i, T):                                                           # T 뒤 줄을 몰래 읽는 고장난 계산
        f = real(i, T).copy()
        if i.P.index[-1] > pd.Timestamp("2027-01-05"):                         # 잘린 자료(끝 01-04)와 읽은 자료(끝 01-07)가 다르게 보임
            f["m"] = -f["m"]
        return f
    monkeypatch.setattr(L, "frame_at", leaky)
    st = MemStore()
    s, logs = run(inp, st, "2027-01-08")
    assert s["이유"] == "잘라 비교 다름" and s["적음"] == 0
    assert not [k for k in st.j if k.endswith("2027-01-04.json")] and any("잘라 비교 다름" in m and "2027-01-04" in m for m in logs)
    assert L.exit_code(s, L.START, pd.Timestamp("2027-01-08"), log=lambda *_: None) == 1
    monkeypatch.setattr(L, "frame_at", real)
    st2 = MemStore()
    run(inp, st2, "2027-01-08")
    idx = st2.get_json(f"{L.ROOT}/index.json")
    idx["cell_hash"] = "다른규칙"
    st2.put_json(f"{L.ROOT}/index.json", idx)
    n = len(st2.j)
    s2, logs2 = run(inp_of(etf, x, "2027-01-12"), st2, "2027-01-12")
    assert s2["이유"] == "칸 해시 다름" and len(st2.j) == n and any("칸 해시 다름" in m for m in logs2)
    assert L.exit_code(s2, L.START, pd.Timestamp("2027-01-12"), log=lambda *_: None) == 1


def test_values_after_d_do_not_change_record_d(data):
    etf, x = data
    a, b = MemStore(), MemStore()
    run(inp_of(etf, x, "2027-02-04"), a, "2027-02-04")
    etf2 = {k: v.copy() for k, v in etf.items()}
    x2 = x.copy()
    for v in etf2.values():
        v.loc[v.index > "2027-01-29"] *= 3.7                                   # 1/29 뒤 값만 바꾼다
    inp2 = inp_of(etf2, x2, "2027-02-04")
    run(inp2, b, "2027-02-04")
    for d in ("2027-01-04", "2027-01-15", "2027-01-29"):
        ra, rb = a.get_json(f"{L.ROOT}/{d}.json"), b.get_json(f"{L.ROOT}/{d}.json")
        assert ra["기록"] == rb["기록"] and ra["state_after"] == rb["state_after"]           # 1/29의 결정·보유도 같음
    d = pd.Timestamp("2027-01-29")                                             # 자르기 관문과 맞는 직접 확인
    assert L.step(inp2, b.get_json(f"{L.ROOT}/2027-01-28.json")["state_after"], d)[0] == L.step(L.cut(inp2, d), b.get_json(f"{L.ROOT}/2027-01-28.json")["state_after"], d)[0]


def test_schd_window_rule_drops_bigval_without_filling(data):
    etf, x = data
    inp = inp_of(etf, x, "2027-01-08")
    T = pd.Timestamp("2026-10-30")
    assert bool(L.frame_at(inp, T).at["BIGVAL", "elig"])                          # 창 안 줄이 빠짐없으면 자격 있음
    hole = inp.P.copy()
    hole.loc["2025-11-12", "BIGVAL"] = np.nan                                   # 창(2025-11-01~) 안 빈 날 하나
    out_of_window = inp.P.copy()
    out_of_window.loc["2025-10-15", "BIGVAL"] = np.nan                          # 창 밖 빈 날은 자격을 바꾸지 않음
    cut_off = inp.P.copy()
    cut_off.loc[:"2026-09-30", "BIGVAL"] = np.nan                               # 상장 전(창 앞쪽이 비어 있음)
    empty = inp.P.copy()
    empty.loc["2026-10-30", "BIGVAL"] = np.nan                                  # 결정 날 종가 없음
    assert bool(L.frame_at(L.Inp(out_of_window, inp.x), T).at["BIGVAL", "elig"])
    for P in (hole, cut_off, empty):
        i2 = L.Inp(P, inp.x)
        assert not bool(L.frame_at(i2, T).at["BIGVAL", "elig"])                 # 그 결정에서 BIGVAL 제외
        pick = L.decide_sleeve(i2, T, ["v", "m", "r"], None)
        assert pick is not None and "BIGVAL" not in pick
    assert np.isnan(empty.at[T, "BIGVAL"]) and hole.isna().sum().sum() - inp.P.isna().sum().sum() == 1   # 채우지 않음
    # DB에 SCHD가 없으면(지금 상태) BIGVAL은 자격이 없고 기록은 계속한다
    e2 = {k: v for k, v in etf.items() if k != "SCHD"}
    st = MemStore()
    s, _ = run(inp_of(e2, x, "2027-02-04"), st, "2027-02-04")
    assert s["적음"] == 22 and "기다림" not in s and not L.frame_at(inp_of(e2, x, "2027-02-04"), T).at["BIGVAL", "elig"]
    for d in ("2027-01-04", "2027-01-29", "2027-02-01"):
        rec = st.get_json(f"{L.ROOT}/{d}.json")
        assert all("BIGVAL" not in r["보유"] for r in rec["기록"][L.LINE]["묶음"]) and "BIGVAL" not in rec["기록"][L.EW]["보유"]
    # 읽는 창 시작은 고정: SCHD 2025-08-04 한 줄이 빠져도, 02-01 실행과 02-09 따라잡기가 같은 1월 결정·목표를 낸다
    e3, x3 = synth("2027-02-10", 8)
    e3["SCHD"] = e3["SCHD"].drop(pd.Timestamp("2025-08-04"))
    i1, i2 = inp_of(e3, x3, "2027-02-01"), inp_of(e3, x3, "2027-02-09")
    assert i1.P.index[0] == i2.P.index[0] and i1.P.index[0] >= L.READ_FROM
    assert bool(L.frame_at(i1, pd.Timestamp("2027-01-29")).at["BIGVAL", "elig"])          # 2025-08-04는 이 결정의 창(2026-02~) 밖
    assert not bool(L.frame_at(i1, pd.Timestamp("2026-01-30")).at["BIGVAL", "elig"])      # 그 결정의 창(2025-02~)에는 들어 있어 줄 끊김 → 자격 없음
    assert L.frame_at(i1, pd.Timestamp("2026-01-30")).equals(L.frame_at(i2, pd.Timestamp("2026-01-30")))
    w1, w2 = MemStore(), MemStore()
    run(i1, w1, "2027-02-01")
    run(i2, w1, "2027-02-09")
    run(i2, w2, "2027-02-09")
    j1, j2 = (w.get_json(f"{L.ROOT}/2027-01-29.json") for w in (w1, w2))
    assert j1["기록"] == j2["기록"] and j1["state_after"] == j2["state_after"]


def test_public_log_has_only_dates_and_counts_and_no_overwrite(data):
    etf, x = data
    st = MemStore()
    s, logs = run(inp_of(etf, x, "2027-02-04"), st, "2027-02-04")
    text = "\n".join(logs)
    names = set(R21.ETF.values()) | set(L.BOWLS) | {"V0_MT", "EW"}
    assert s["적음"] == 22 and not any(n in text for n in names) and "nav" not in text and "평가액" not in text
    rec = st.get_json(f"{L.ROOT}/2027-01-04.json")
    assert "수량" not in json.dumps(rec, ensure_ascii=False) and "금액" not in json.dumps(rec, ensure_ascii=False)
    snap = json.dumps({k: v for k, v in st.j.items() if "index" not in k}, sort_keys=True)
    run(inp_of(etf, x, "2027-02-04"), st, "2027-02-04")
    assert json.dumps({k: v for k, v in st.j.items() if "index" not in k}, sort_keys=True) == snap
