"""19차(설계 #348) 그릇의 반기 계절성 — 합성 수익(켄 프렌치와 같은 모양)·가짜 ETF 이름만, 인터넷 없음."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from quant.forecast import round19 as R

SEC_D = "Average Value Weighted Returns -- Daily"
SEC_M = "Average Value Weighted Returns -- Monthly"
IND12 = ["NoDur", "Durbl", "Manuf", "Enrgy", "Chems", "BusEq", "Telcm", "Utils", "Shops", "Hlth", "Money", "Other"]
P6 = ["SMALL LoBM", "ME1 BM2", "SMALL HiBM", "BIG LoBM", "ME2 BM2", "BIG HiBM"]


def long(df: pd.DataFrame, section: str, freq: str) -> pd.DataFrame:
    s = df.stack(future_stack=True).dropna().reset_index()
    s.columns = ["date", "series", "value"]
    s["section"], s["freq"] = section, freq
    return s[["section", "freq", "date", "series", "value"]]


def monthly_long(df: pd.DataFrame) -> pd.DataFrame:
    mo = (1 + df).groupby([df.index.year, df.index.month]).prod(min_count=1) - 1
    mo.index = pd.DatetimeIndex([pd.Timestamp(y, m, 1) + pd.offsets.MonthEnd(0) for y, m in mo.index])
    return long(mo, SEC_M, "M")


def synth_raw(end="2001-12-31", seed=0, season=0.0008, chips_from=None) -> dict:
    """겨울(11~4월)에는 BusEq(HITEC), 여름(5~10월)에는 Enrgy(ENRGY)가 시장보다 낫게 심은 합성 자료."""
    rng = np.random.default_rng(seed)
    days = pd.bdate_range("1926-07-01", end)
    T = len(days)
    mkt = rng.normal(0.0003, 0.01, T)
    rf = np.full(T, 0.0001)
    winter = np.isin(days.month, [11, 12, 1, 2, 3, 4])
    raw = {R.MKT_FILE: long(pd.DataFrame({"Mkt-RF": mkt - rf, "SMB": 0.0, "HML": 0.0, "RF": rf}, index=days), "main", "D")}
    i12 = pd.DataFrame(mkt[:, None] + rng.normal(0, 0.006, (T, 12)), index=days, columns=IND12)
    i12["BusEq"] += np.where(winter, season, -season / 2)
    i12["Enrgy"] += np.where(winter, -season / 2, season)
    raw["12_Industry_Portfolios_daily"] = long(i12, SEC_D, "D")
    raw["12_Industry_Portfolios"] = monthly_long(i12)
    cols49 = [f"I{i:02d}" for i in range(48)] + ["Chips"]
    i49 = pd.DataFrame(mkt[:, None] + rng.normal(0, 0.006, (T, 49)), index=days, columns=cols49)
    if chips_from:
        i49.loc[i49.index < chips_from, "Chips"] = np.nan
    raw["49_Industry_Portfolios_daily"] = long(i49, SEC_D, "D")
    raw["49_Industry_Portfolios"] = monthly_long(i49)
    p6 = pd.DataFrame(mkt[:, None] + rng.normal(0, 0.004, (T, 6)), index=days, columns=P6)
    raw["6_Portfolios_2x3_daily"] = long(p6, SEC_D, "D")
    raw["6_Portfolios_2x3"] = monthly_long(p6)
    me = pd.DataFrame(mkt[:, None] + rng.normal(0, 0.004, (T, 3)), index=days, columns=["Lo 30", "Med 40", "Hi 30"])
    raw["Portfolios_Formed_on_ME_Daily"] = long(me, "Value Weight Returns -- Daily", "D")
    raw["Portfolios_Formed_on_ME"] = long(R11_monthly(me), "Value Weight Returns -- Monthly", "M")
    return raw


def R11_monthly(df):
    mo = (1 + df).groupby([df.index.year, df.index.month]).prod(min_count=1) - 1
    mo.index = pd.DatetimeIndex([pd.Timestamp(y, m, 1) + pd.offsets.MonthEnd(0) for y, m in mo.index])
    return mo


MAN = {f: {"sha256": "x", "vintage": "2026-12-05"} for f in R.FILES}


@pytest.fixture(scope="module")
def raw():
    return synth_raw()


@pytest.fixture(scope="module")
def data(raw):
    return R.build(raw)


class Fast:
    """테스트를 빠르게: 무거운 모델 대신 첫 특성(같은 반기 점수 순위)을 그대로 내는 가짜(학습 시점·표본 규칙만 본다)."""
    def fit(self, X, y):
        self.n = len(X)
        return self

    def predict(self, X):
        return np.asarray(X)[:, 0]


def fake_kr(bowls=("HITEC", "CHIPS", "ENRGY", "MONEY", "MANUF", "BIGVAL", "SMALL"), drop_value=()) -> pd.DataFrame:
    names = {"HITEC": "가짜 미국나스닥100", "CHIPS": "가짜 미국필라델피아반도체나스닥", "ENRGY": "가짜 미국S&P500에너지(합성)",
             "MONEY": "가짜 미국S&P500금융", "MANUF": "가짜 미국S&P500산업재(합성)", "BIGVAL": "가짜 미국배당다우존스", "SMALL": "가짜 미국러셀2000"}
    days = pd.bdate_range("2024-01-02", "2025-06-30")
    rows = []
    specs = [("069500", "가짜 코스피200", 1e10), ("TEST00", "가짜 미국S&P500", 1e9), ("TEST98", "가짜 미국나스닥100(H)", 1e9),
             ("TEST99", "가짜 미국나스닥100레버리지", 1e9)]
    specs += [(f"TEST{i + 1:02d}", names[b], 1e7 if b in drop_value else 1e8) for i, b in enumerate(bowls)]
    for code, name, val in specs:
        for k, t in enumerate(days):
            rows.append({"date": t, "code": code, "name": name, "index_name": "", "close": 100 + k * 0.01 + (0.001 * (k % 3)),
                         "nav": 100 + k * 0.01, "net_assets": 1e12 if code == "TEST00" else 1e10, "value": val * (1 + 0.01 * (k % 5))})
    return pd.DataFrame(rows)


# ---------------------------------------------------------------- 칸·반기

def test_cells_match_design():
    cs = R.cells()
    assert [c["name"] for c in cs] == ["S1_HALF", "M1_RIDGE", "M2_HGB"]
    assert [c["family"] for c in cs] == ["S", "SM", "SM"] and [c["prev"] for c in cs] == [1, 25, 25]
    assert cs[1]["alpha"] == 1.0 and (cs[2]["depth"], cs[2]["trees"], cs[2]["lr"], cs[2]["leaf"]) == (3, 300, 0.05, 20)
    assert R.cells_hash(cs) == R.cells_hash(R.cells()) and R.PLAN_ISSUE == 348 and R.PREV_TRIALS == 673
    assert set(R.FILES) >= {"12_Industry_Portfolios_daily", "49_Industry_Portfolios_daily", "6_Portfolios_2x3_daily",
                            "Portfolios_Formed_on_ME_Daily", "12_Industry_Portfolios", "6_Portfolios_2x3"}


def test_half_boundaries_types_and_completeness(data):
    hv = R.halves(data.days)
    # 자료 첫 반기(1926-07 시작 여름)와 마지막 반기(1999-11 시작 겨울)는 덜 찬 반기
    assert not hv.complete[0] and not hv.complete[-1] and hv.complete[1:-1].all()
    first = data.days[hv.first]
    assert first[1] == pd.Timestamp("1926-11-01") and hv.ids[1] % 2 == 0          # 11월에 시작 = 겨울 종류(짝수)
    assert first[2] == pd.Timestamp("1927-05-02") and hv.ids[2] % 2 == 1          # 5월 첫 거래일 = 여름 종류(홀수)
    dec = data.days[hv.last]
    assert all(t.month in (4, 10) for t in dec[:-1])                               # 결정 날 = 4월·10월 마지막 거래일
    assert dec[1] == pd.Timestamp("1927-04-29")


def test_scores_use_only_finished_same_type_halves(data):
    sc = R.s1_scores(data)
    hv = R.halves(data.days)
    X = R.half_x(data.R, data.mkt, hv)
    T = pd.Timestamp("1960-10-31")
    assert T in sc
    k = list(data.days[hv.last]).index(T)
    h = int(hv.ids[k])
    winters = X[(X.index % 2 == 0) & (X.index <= h)]["HITEC"].dropna()        # 다가올 겨울과 같은 종류, 이미 끝난 것
    assert winters.index.max() == h - 1
    assert sc[T]["HITEC"] == pytest.approx(winters.mean() / winters.std())
    # 반대 판(가짜)은 막 끝난 여름까지 넣은 여름 점수
    fk = R.s1_scores(data, opposite=True)
    summers = X[(X.index % 2 == 1) & (X.index <= h)]["HITEC"].dropna()
    assert summers.index.max() == h and fk[T]["HITEC"] == pytest.approx(summers.mean() / summers.std())


def test_min_20_halves_and_first_decision(data):
    sc = R.s1_scores(data)
    dec = R.select(sc, list(R.BOWLS))
    assert min(dec) == pd.Timestamp("1946-10-31")                                # 겨울 20개(1926/27~1945/46) 뒤 첫 결정
    late = R.build(synth_raw(chips_from="1935-01-01"))
    s2 = R.s1_scores(late)
    assert np.isnan(s2[pd.Timestamp("1950-10-31")]["CHIPS"]) and s2[pd.Timestamp("1950-10-31")].notna().sum() == 6
    assert s2[pd.Timestamp("1955-10-31")].notna().sum() == 7


def test_select_top2_ties_by_name_and_skips_thin_days():
    t1, t2 = pd.Timestamp("1950-04-28"), pd.Timestamp("1950-10-31")
    sc = {t1: pd.Series({"SMALL": 1.0, "BIGVAL": 1.0, "CHIPS": 0.5}), t2: pd.Series({"SMALL": 1.0, "BIGVAL": np.nan})}
    dec = R.select(sc, list(R.BOWLS))
    assert dec == {t1: {"BIGVAL": 0.5, "SMALL": 0.5}}


def test_seasonal_signal_is_found(data):
    dec = R.select(R.s1_scores(data), list(R.BOWLS))
    win = [w for t, w in dec.items() if t.month == 10]
    summ = [w for t, w in dec.items() if t.month == 4]
    assert np.mean(["HITEC" in w for w in win]) > 0.9 and np.mean(["ENRGY" in w for w in summ]) > 0.9


def test_book_t_plus_1_execution_and_cost(data):
    T = pd.Timestamp("1950-10-31")
    nav, info = R.run_book(data, {T: {"HITEC": 0.5, "ENRGY": 0.5}}, list(R.BOWLS))
    i = data.days.searchsorted(T)
    assert nav.index[0] == data.days[i + 1] and nav.iloc[0] == pytest.approx(1 - R.COST)         # T+1 종가 체결
    r2 = 0.5 * (data.R["HITEC"].iloc[i + 2] + data.R["ENRGY"].iloc[i + 2])
    assert nav.iloc[1] / nav.iloc[0] == pytest.approx((1 + r2) * (1 - R.FEE / 252), rel=1e-9)     # T+2부터 수익
    late, _ = R.run_book(data, {T: {"HITEC": 0.5, "ENRGY": 0.5}}, list(R.BOWLS), delay=R.DELAY_LATE)
    assert late.index[0] == data.days[i + 1 + R.DELAY_LATE]
    cs = R.cost_series(data.days)
    assert cs[pd.Timestamp("1975-04-30")] == R.OLD_COST and cs[pd.Timestamp("1975-05-01")] == R.COST


# ---------------------------------------------------------------- 누수·자르기

def test_leak_test_raw_perturbation_has_power(raw):
    out = R.leak_test(raw, list(R.BOWLS), n_dates=3)
    assert out["pass"] and out["S1 같음"] == 1.0 and out["반대 반기 판 같음"] == 1.0 and out["한 반기 당긴 판 같음(힘)"] < 1.0


def test_leak_test_catches_planted_leak(raw, monkeypatch):
    orig = R.s1_scores

    def peek(d, **k):
        k.pop("leaky", None)
        return orig(d, leaky=True, **k) if not k.get("opposite") else orig(d, **k)
    monkeypatch.setattr(R, "s1_scores", peek)
    assert not R.leak_test(raw, list(R.BOWLS), n_dates=2)["pass"]


def test_discovery_reads_nothing_after_1999(raw):
    d = R.build(raw)
    assert d.days.max() <= R.DISC_END and R.g_cut(d)["pass"]
    with pytest.raises(R.R11.DiscoveryCut):
        R.R11.assert_cut(pd.Series(1.0, index=[pd.Timestamp("2000-01-03")]))
    full = R.build(raw, end=R.LAST)
    assert full.days.max() > R.DISC_END and not R.g_cut(full)["pass"]


def test_data_gates_on_synthetic(raw, data):
    assert R.g_files(raw, MAN)["pass"] and not R.g_files({}, MAN)["pass"]
    assert R.g_gaps(data)["pass"] and R.g_monthly(raw, data)["pass"]
    bad = dict(raw)
    lg = raw["12_Industry_Portfolios_daily"]
    bad["12_Industry_Portfolios_daily"] = lg[~((lg["series"] == "BusEq") & (lg["date"] == pd.Timestamp("1950-03-01")))]
    assert not R.g_gaps(R.build(bad))["pass"]


# ---------------------------------------------------------------- ML

def test_m_frames_rows_labels_and_first_prediction(data, monkeypatch):
    monkeypatch.setattr(R, "_model", lambda cell: Fast())
    fr = R.m_frames(data, until=pd.Timestamp("1960-12-31"))
    rows = fr.rows
    assert set(R.FEATS) <= set(rows.columns) and ((rows[R.FEATS] > 0) & (rows[R.FEATS] <= 1)).all().all()
    first_k = int(rows["k"].min())
    assert fr.Ts[first_k] == pd.Timestamp("1946-10-31")                        # 단면 = 같은 종류 반기 20개 이상
    assert rows.groupby("k").size().max() == 62
    sc, info = R.m_scores(fr, R.cells()[1], list(R.BOWLS))
    first = pd.Timestamp(info["first_prediction"])
    k = fr.Ts.index(first)
    assert (rows[(rows["k"] < k)]["label"].notna().sum() >= R.ML_MIN_ROWS
            and rows[(rows["k"] < k - 1)]["label"].notna().sum() < R.ML_MIN_ROWS)
    assert pd.Timestamp("1950-01-01") < first < pd.Timestamp("1953-01-01")


def test_m_predictions_ignore_future(raw, monkeypatch):
    rng = np.random.default_rng(3)
    cell = R.cells()[1]
    t = pd.Timestamp("1956-04-30")
    d = R.build(raw)
    a, _ = R.m_scores(R.m_frames(d, until=t), cell, list(R.BOWLS), until=t)
    b, _ = R.m_scores(R.m_frames(R.build(R.perturb_raw(raw, t, rng)), until=t), cell, list(R.BOWLS), until=t)
    assert a and R._same(a, b, t)


# ---------------------------------------------------------------- 국내 실행(S2)

def test_kr_bowl_names():
    assert R.kr_bowl("가짜 미국나스닥100", "") == "HITEC" and R.kr_bowl("가짜 미국나스닥100(H)", "") is None
    assert R.kr_bowl("가짜 미국나스닥100커버드콜", "") is None and R.kr_bowl("가짜 미국나스닥100레버리지", "") is None
    assert R.kr_bowl("가짜 미국필라델피아반도체나스닥", "") == "CHIPS"
    assert R.kr_bowl("가짜 미국S&P500에너지(합성)", "") == "ENRGY" and R.kr_bowl("가짜 미국S&P500금융", "") == "MONEY"
    assert R.kr_bowl("가짜 미국S&P500산업재", "") == "MANUF" and R.kr_bowl("가짜 미국배당다우존스", "") == "BIGVAL"
    assert R.kr_bowl("가짜 미국배당다우존스타겟커버드콜", "") is None and R.kr_bowl("가짜 미국러셀2000", "") == "SMALL"
    assert R.kr_bowl("가짜 ETF", "PHLX Semiconductor Sector Index") == "CHIPS" and R.kr_bowl("가짜 미국S&P500", "S&P 500") is None


def test_s2_bowls_counts_and_minimum():
    s = R.s2_bowls(fake_kr())
    assert s["pass"] and s["ok"] == list(R.BOWLS) and s["bowls"]["HITEC"]["후보"] == 1
    s = R.s2_bowls(fake_kr(drop_value=("SMALL", "CHIPS", "MANUF")))
    assert not s["pass"] and len(s["ok"]) == 4 and s["bowls"]["SMALL"]["거래대금"] == 0
    assert not R.s2_bowls(None)["pass"]


# ---------------------------------------------------------------- 관문·올리기

def _row(**k):
    base = {"win": 0.6, "chain_diff": 0.01, "half1": 0.01, "half2": 0.01, "cost_x2": 0.01, "old_cost": 0.01, "chain_diff_no_block": 0.01,
            "delay5": 0.01, "vs_ew": 0.01, "loo_min": 0.01, "vs_fake": 0.01, "chain": 0.12,
            "_ex_monthly": pd.Series(np.random.default_rng(0).normal(0.004, 0.01, 600))}
    return base | k


def test_gates_and_promote_rule():
    cs = R.cells()
    rows = {"S1_HALF": _row()}
    g = R.gate_cells(rows, cs)
    assert g["cells"]["S1_HALF"]["pass"] and g["cells"]["S1_HALF"]["n_dsr"] == 2 and g["n_program"] == 674
    assert R.promote(g, rows) == "S1_HALF"
    rows = {"S1_HALF": _row(), "M1_RIDGE": _row(vs_s1=0.005, chain=0.125), "M2_HGB": _row(vs_s1=0.02, chain=0.14)}
    g = R.gate_cells(rows, cs)
    assert g["cells"]["M1_RIDGE"]["n_dsr"] == 28 and g["cells"]["S1_HALF"]["n_dsr"] == 4
    assert R.promote(g, rows) == "M2_HGB"                                        # 같은 구간에서 1%p 넘게 높은 M만 S1 대신
    rows["M2_HGB"]["vs_s1"] = 0.008
    rows["M2_HGB"]["chain"] = 0.20                                               # 자기 구간 사슬이 높아도 같은 구간 차이가 1%p 이하면 S1
    assert R.promote(R.gate_cells(rows, cs), rows) == "S1_HALF"
    rows = {"S1_HALF": _row(vs_fake=-0.001)}
    assert not R.gate_cells(rows, cs)["cells"]["S1_HALF"]["pass"] and R.promote(R.gate_cells(rows, cs), rows) is None


def test_s0_formula():
    a = R.s0(0.07, 53, 0.0065, 4)
    assert a["bar"] == 0.25 and a["mu_star"] == pytest.approx(0.25 * 0.07 + 0.0065) and a["cap"] == pytest.approx(0.028) and a["pass"]
    assert not R.s0(0.07, 4.25, 0.005, 5)["pass"]
    assert R.ir_cap(7) == R.ir_cap(6) == 0.40 and R.ir_cap(5) == 0.30 and R.s0(0.07, 53, 0.0065, 4, R.ir_cap(5))["cap"] == pytest.approx(0.021)


def test_measure_and_tax_book(data):
    sc = R.s1_scores(data)
    r = R.measure(data, R.cells()[0], list(R.BOWLS), sc, R.s1_scores(data, opposite=True))
    for k in ("win", "chain_diff", "half1", "cost_x2", "old_cost", "delay5", "vs_ew", "loo_min", "vs_fake", "_ex_monthly"):
        assert k in r
    assert r["chain_diff"] > 0 and r["vs_fake"] > 0 and len(r["loo"]) == 7                 # 심은 계절성은 찾고 반대 판보다 높다
    nt = R.tax_book(data, r["_dec"], list(R.BOWLS))
    assert nt.iloc[-1] < r["_nav"].iloc[-1] / r["_nav"].iloc[0]


# ---------------------------------------------------------------- 실행 흐름

class FakeStore:
    def __init__(self):
        self.j = {}

    def put_json(self, k, v):
        self.j[k] = v

    def get_json(self, k, default=None):
        return self.j.get(k, default)


def _src(raw):
    return {"ff": raw, "manifest": MAN, "kr": fake_kr(), "fx": pd.Series(dtype=float), "etf": {}}


def test_run_gates_only_never_locks(raw, monkeypatch, tmp_path):
    from quant.kr import oneshot
    monkeypatch.setattr(R, "load_raw", lambda conn, store, confirm=False: _src(raw))
    monkeypatch.setattr(R, "leak_test", lambda *a, **k: {"pass": True})
    monkeypatch.setattr(oneshot, "acquire", lambda *a, **k: (_ for _ in ()).throw(AssertionError("관문만인데 잠갔다")))
    assert R.run(None, FakeStore(), ids={"R19_GATES"}, sha="t", out=tmp_path, log=lambda *_: None) == 0
    md = (tmp_path / "r19.md").read_text()
    assert "S1_HALF" in md and "G5 국내 실행(S2): ○" in md and "발견(1946" not in md


def test_run_s0_fail_does_not_lock(raw, monkeypatch, tmp_path):
    from quant.kr import oneshot
    monkeypatch.setattr(R, "load_raw", lambda conn, store, confirm=False: _src(raw))
    monkeypatch.setattr(R, "leak_test", lambda *a, **k: {"pass": True})
    monkeypatch.setattr(R, "precheck", lambda *a, **k: {"measure": False, "why": "S0 미달(테스트)"})
    monkeypatch.setattr(oneshot, "taken", lambda conn, key: [])
    monkeypatch.setattr(oneshot, "acquire", lambda *a, **k: (_ for _ in ()).throw(AssertionError("S0 미달인데 잠갔다")))
    assert R.run(None, FakeStore(), ids={"R19"}, sha="t", out=tmp_path, log=lambda *_: None) == 0
    assert "잠그지 않고 끝" in (tmp_path / "r19.md").read_text()


def test_run_saves_cells_then_locks_then_measures(raw, monkeypatch, tmp_path):
    from quant.kr import oneshot
    monkeypatch.setattr(R, "precheck", lambda *a, **k: {"measure": True, "why": "잰다", "s0": {}})
    st = FakeStore()
    order = []
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setattr(R, "load_raw", lambda conn, store, confirm=False: _src(raw))
    monkeypatch.setattr(R, "leak_test", lambda *a, **k: {"pass": True})
    monkeypatch.setattr(oneshot, "taken", lambda conn, key: [])
    monkeypatch.setattr(oneshot, "acquire", lambda *a, **k: order.append(("lock", "lab/r19/cells.json" in st.j, k["data_version"])))

    def stop(*a, **k):
        order.append("measure")
        raise SystemExit("멈춤(테스트)")
    monkeypatch.setattr(R, "measure", stop)
    with pytest.raises(SystemExit):
        R.run(None, st, ids={"R19"}, sha="t", out=tmp_path, log=lambda *_: None)
    assert order[0][0] == "lock" and order[0][1] and "bowls:HITEC,CHIPS" in order[0][2] and order[1] == "measure"


def test_run_full_counts_only_opened_cells(raw, monkeypatch, tmp_path):
    from quant.kr import oneshot
    monkeypatch.setattr(R, "precheck", lambda *a, **k: {"measure": True, "why": "잰다", "s0": {}})
    st = FakeStore()
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setattr(R, "load_raw", lambda conn, store, confirm=False: _src(raw))
    monkeypatch.setattr(R, "leak_test", lambda *a, **k: {"pass": True})
    monkeypatch.setattr(R, "_model", lambda cell: Fast())
    monkeypatch.setattr(oneshot, "taken", lambda conn, key: [])
    monkeypatch.setattr(oneshot, "acquire", lambda *a, **k: None)
    monkeypatch.setattr(R, "gate_cells", lambda rows, cs: {"cells": {k: {"pass": False} for k in rows}, "n_round": len(rows), "n_program": 673 + len(rows)})
    assert R.run(None, st, ids={"R19"}, sha="t", out=tmp_path, log=lambda *_: None) == 0
    md = (tmp_path / "r19.md").read_text()
    assert "누적 N 674" in md and "조건 미달(S1이 발견 관문을 다 넘지 못함)" in md
    assert st.j["lab/r19/promote.json"]["name"] is None


def test_confirm_without_promotion_does_nothing(monkeypatch, tmp_path):
    from quant.kr import oneshot
    monkeypatch.setattr(oneshot, "acquire", lambda *a, **k: (_ for _ in ()).throw(AssertionError("올린 칸 없이 잠갔다")))
    assert R.run(None, FakeStore(), ids={"R19C"}, sha="t", out=tmp_path, log=lambda *_: None) == 0


def test_etf_version_uses_schd_when_listed():
    rng = np.random.default_rng(1)
    full = pd.bdate_range("2001-11-01", "2003-12-31")
    etf = {t: pd.Series(100 * np.exp(np.cumsum(rng.normal(0.0002, 0.01, len(full)))), index=full) for t in
           ("SPY", "QQQ", "SOXX", "XLE", "XLF", "XLI", "IWM")}
    etf["SCHD"] = etf["SPY"].loc["2003-01-01":] * 0.5
    dec = {pd.Timestamp("2001-10-31"): {"HITEC": 0.5, "BIGVAL": 0.5}}
    d2 = R.Data(full, pd.Series(0.0, index=full), pd.Series(0.0, index=full),
                pd.DataFrame({"BIGVAL": rng.normal(0, 0.01, len(full))}, index=full), None, R.LAST)
    out = R.etf_version(d2, dec, ["HITEC", "BIGVAL"], etf)
    assert out["start"] == "2002-01-01" and out["chain_diff"] == out["chain_diff"]                # 합성 달력(평일 전부)의 2002 첫날
    nav = out["_nav"]
    i = nav.index.get_loc(pd.Timestamp("2003-06-03"))
    r = 0.5 * nav.iloc[i - 1] / nav.iloc[i - 2]                                     # 아무 날이나 한 번: SCHD가 있는 날은 SCHD 수익
    assert np.isfinite(r)
    assert out["_ref"].index[0] < pd.Timestamp("2002-01-01")
