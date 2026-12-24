"""20차(설계 #380) 거시 모멘텀 쌍: 합성 자료(켄 프렌치 나라 묶음·미국·OECD 수출·금리와 같은 모양)와 가짜 나라(TESTA·TESTB)만, 인터넷 없음."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from quant.forecast import round20 as R

SEC = "Value-Weight Dollar Returns All 4 Data Items Not Reqd"
SEC_L = "Value-Weight Local Returns All 4 Data Items Not Reqd"


def _long(df: pd.DataFrame, section: str, freq: str) -> pd.DataFrame:
    s = df.stack(future_stack=True).dropna().reset_index()
    s.columns = ["date", "series", "value"]
    s["section"], s["freq"] = section, freq
    return s[["section", "freq", "date", "series", "value"]]


def _macro(series: str, months: pd.PeriodIndex, v: np.ndarray) -> pd.DataFrame:
    return pd.DataFrame({"date": months.to_timestamp(how="start"), "series": series, "value": v})


def synth_raw(seed: int = 0, end: str = "2003-12", late_rate=("AUT", "DNK", "JPN", "CHE")) -> dict:
    rng = np.random.default_rng(seed)
    months = pd.period_range("1975-01", end, freq="M")
    me = months.to_timestamp(how="end").normalize()
    n = len(months)
    common = rng.normal(0.008, 0.04, n)
    parts = []
    for iso in R.PAIRS + ("HKG",):
        v = 0.6 * common + rng.normal(0.002, 0.04, n)
        parts.append(pd.DataFrame({"iso": iso, "country": iso, "section": SEC, "freq": "M", "date": me, "series": "Mkt", "value": v}))
        parts.append(pd.DataFrame({"iso": iso, "country": iso, "section": SEC_L, "freq": "M", "date": me, "series": "Mkt", "value": v * 0.9}))
    raw = {"ctry": pd.concat(parts, ignore_index=True)}
    km = pd.period_range("1926-07", end, freq="M")
    rU = rng.normal(0.008, 0.045, len(km))
    rU[-n:] = 0.7 * common + rng.normal(0.001, 0.02, n)
    raw[R.KF_M] = _long(pd.DataFrame({"Mkt-RF": rU - 0.004, "RF": 0.004}, index=km.to_timestamp(how="end").normalize()), "main", "M")
    mm = pd.period_range("1955-01", end, freq="M")
    macro = {}
    for iso, cc in list(R.ISO_CC.items()) + [("US", "US")]:
        lvl = 100 * np.exp(np.cumsum(rng.normal(0.006, 0.03, len(mm))))
        macro[f"EXP_{cc}"] = _macro(f"EXP_{cc}", mm, lvl)
        r = np.clip(5 + np.cumsum(rng.normal(0, 0.25, len(mm))), 0.1, 20)
        first = pd.Period("1990-01", "M") if iso in late_rate else pd.Period("1960-01", "M")
        keep = mm >= first
        macro[f"IR3TIB01{cc}M156N"] = _macro(f"IR3TIB01{cc}M156N", mm[keep], r[keep])
    raw["macro"] = macro
    return raw


def man_for(raw: dict) -> dict:
    return {"ff": {R.BUNDLE: {"sha256": "x", "vintage": "2026-12-03"}, R.KF_M: {"sha256": "x", "vintage": "2026-12-03"}},
            "macro": {s: {"sha256": "x", "vintage": "2026-12-07", "series_id": s} for s in R.EXP_NAMES + R.RATE_NAMES}}


@pytest.fixture(scope="module")
def data():
    raw = synth_raw()
    return raw, R.build(raw)


# ---------------------------------------------------------------- 칸·자르기

def test_cells_fixed():
    cs = R.cells()
    assert [c["name"] for c in cs] == ["X1_EXP", "X2_RATE", "X3_MIX"]
    assert all(c["w"] == [0.2, 0.5, 0.8] and c["buf"] == 2 and c["min_hist"] == 36 and c["cost"] == 0.001 and c["fee"] == 0.001 for c in cs)
    assert cs[0]["lag"] == 2 and cs[1]["lag"] == 1 and cs[1]["dr"] == 6
    assert R.cells_hash(cs) == R.cells_hash(R.cells())
    assert R.PLAN_ISSUE == 380 and R.PREV_TRIALS == 673
    assert "HKG" not in R.PAIRS and "SGP" not in R.PAIRS and len(R.PAIRS) == 15


def test_build_cuts_after_1999(data):
    raw, d = data                                           # 합성 자료는 2003년까지 있다
    assert d.rH.index.max() == pd.Period("1999-12", "M")
    assert d.exp.index.max() == pd.Period("1999-12", "M") and d.rate.index.max() == pd.Period("1999-12", "M")
    assert d.exp.index.min() == pd.Period("1955-01", "M")
    assert R.g_cut(d)["pass"]
    bad = d.copy()
    bad.exp.loc[pd.Period("2000-01", "M")] = 1.0
    with pytest.raises(R.DiscoveryCut):
        bad.check()


# ---------------------------------------------------------------- 신호는 그때까지 알려진 값만

def test_exp_accel_definition():
    m = pd.period_range("2000-01", periods=40, freq="M")
    x = pd.DataFrame({"TESTA": np.arange(1, 41, dtype=float) * 10, "US": np.full(40, 50.0)}, index=m)
    a = R.exp_accel(x)
    s = x["TESTA"].rolling(3).sum()
    g = np.log(s) - np.log(s.shift(12))
    t = 30
    assert a["TESTA"].iloc[t] == pytest.approx(g.iloc[t] - g.iloc[t - 6])
    assert a["US"].dropna().abs().max() == pytest.approx(0.0)
    assert a["TESTA"].iloc[:20].isna().all()               # 3달 합(2) + 12달 전(12) + 6달 가속(6) 전은 빈 값


def test_pair_signal_uses_lagged_data():
    m = pd.period_range("2000-01", periods=10, freq="M")
    raw = pd.DataFrame({"TESTA": np.arange(10.0), "TESTB": np.arange(10.0) * 2, "US": np.ones(10)}, index=m)
    s = R.pair_signal(raw, 2, ["TESTA", "TESTB"])
    assert s.loc[pd.Period("2000-05", "M"), "TESTA"] == pytest.approx(raw.loc[pd.Period("2000-03", "M"), "TESTA"] - 1)
    neg = R.pair_signal(raw, 1, ["TESTB"], sign=-1.0)
    assert neg.loc[pd.Period("2000-05", "M"), "TESTB"] == pytest.approx(-(6.0 - 1))   # 4월 값(3 × 2) − 미국


def test_percentile_expanding_min36():
    m = pd.period_range("1960-01", periods=60, freq="M")
    s = pd.DataFrame({"TESTA": np.arange(60.0)}, index=m)
    p = R.pct_table(s, 36)
    assert p["TESTA"].iloc[:35].isna().all() and p["TESTA"].iloc[35] == pytest.approx(1.0)
    s2 = pd.DataFrame({"TESTA": np.arange(60.0)[::-1]}, index=m)
    assert R.pct_table(s2, 36)["TESTA"].iloc[40] == pytest.approx(1 / 41)


def test_to_cell_edges():
    p = pd.DataFrame({"TESTA": [2 / 3, 0.66, 1 / 3, 0.34, np.nan]})
    assert R.to_cell(p)["TESTA"].tolist()[:4] == [0.8, 0.5, 0.2, 0.5]
    assert np.isnan(R.to_cell(p)["TESTA"].iloc[4])


def test_buffer_two_months():
    c = pd.Series([np.nan, 0.5, 0.8, 0.5, 0.8, 0.8, 0.2, 0.5, 0.2, 0.2, np.nan, 0.8, 0.8])
    h = R.buffered(c, 2)
    assert np.isnan(h.iloc[0])
    assert h.tolist()[1:] == [0.5, 0.5, 0.5, 0.5, 0.8, 0.8, 0.8, 0.8, 0.2, 0.2, 0.2, 0.8]


def test_execution_is_next_month():
    m = pd.period_range("1976-01", periods=6, freq="M")
    p = pd.DataFrame({"TESTA": [0.9, 0.9, 0.1, 0.1, 0.1, 0.5]}, index=m)
    H = R.held_targets(p, 2)
    assert H.index[0] == pd.Period("1976-02", "M")             # 결정 1월 → 2월 말 체결
    assert H.loc[pd.Period("1976-02", "M"), "TESTA"] == 0.8
    assert H.loc[pd.Period("1976-04", "M"), "TESTA"] == 0.8    # 3월 첫 0.2는 완충으로 아직
    assert H.loc[pd.Period("1976-05", "M"), "TESTA"] == 0.2


def test_rate_pairs_need_history_before_1985(data):
    _, d = data
    rp = R.rate_pairs(d.rate)
    assert set(rp) == set(R.PAIRS) - {"AUT", "DNK", "JPN", "CHE"}


def test_plan_opens_after_signal_and_returns(data):
    _, d = data
    plan, t0s = R.cell_plan(d, R.cells()[0])
    assert len(t0s) == 15
    for c, t in t0s.items():
        assert t >= R.DISC_FIRST and plan.at[t, c] in (0.2, 0.5, 0.8)
        assert plan[c].loc[:t - 1].isna().all()
    _, t2 = R.cell_plan(d, R.cells()[1])
    assert set(t2.index) == set(R.rate_pairs(d.rate))
    _, t3 = R.cell_plan(d, R.cells()[2])
    assert set(t3.index) <= set(t2.index)


# ---------------------------------------------------------------- 장부

def test_book_costs_and_fee():
    m = pd.period_range("1980-01", periods=4, freq="M")
    rH = pd.DataFrame({"TESTA": [0.0, 0.0, 0.0, 0.0]}, index=m)
    rU = pd.Series(0.0, index=m)
    plan = pd.DataFrame({"TESTA": [0.8, np.nan, 0.2, np.nan]}, index=m)
    navs, turn, years, ntr = R.book(rH, rU, plan, pd.Series({"TESTA": m[0]}), cost=0.001, fee=0.0)
    assert navs["TESTA"].iloc[1] == pytest.approx(1 - 0.001 * 2 * 0.8)
    v1 = 1 - 0.0016
    assert navs["TESTA"].iloc[3] == pytest.approx(v1 - 0.001 * 2 * 0.6 * v1)
    assert ntr[0] == 2 and turn[0] == pytest.approx(1.6 + 1.2)
    navs2, *_ = R.book(rH, rU, plan, pd.Series({"TESTA": m[0]}), cost=0.0, fee=0.012)
    assert navs2["TESTA"].iloc[1] == pytest.approx(0.2 + 0.8 * (1 - 0.001))   # 보수는 나라 몫에만 연 1.2% → 달 0.1%
    navs3, *_ = R.book(rH, rU, plan, pd.Series({"TESTA": m[0]}), old=True, fee=0.0)
    assert navs3["TESTA"].iloc[1] == pytest.approx(1 - 0.005 * 1.6)           # 1990 전 편도 0.50%


def test_mix_plan_annual():
    t0s = pd.Series({"TESTA": pd.Period("1980-03", "M")})
    p = R.mix_plan(pd.Series({"TESTA": 0.47}), t0s, last=pd.Period("1982-06", "M"))
    got = p["TESTA"].dropna()
    assert list(got.index.astype(str)) == ["1980-03", "1980-12", "1981-12"] and (got == 0.47).all()


# ---------------------------------------------------------------- 관문

def test_leak_and_revision_gates(data):
    _, d = data
    lt = R.leak_test(d, n_dates=2)
    assert lt["pass"], lt
    assert all(v == 1.0 for v in lt["same"].values()) and all(v > 0 for v in lt["shifted_differs"].values())
    rv = R.revision_test(d, reps=3)
    assert 0.0 <= rv["share_same"]["exp"]["mean"] <= 1.0 and rv["reps"] == 3


def test_revision_zero_noise_is_identical(data):
    _, d = data
    rv = R.revision_test(d, reps=1, pct=0.0)
    assert rv["share_same"]["exp"]["mean"] == pytest.approx(1.0) and rv["share_same"]["mix"]["mean"] == pytest.approx(1.0)


def test_history_gate(data):
    _, d = data
    h = R.g_history(d)
    assert h["pass"] and h["x1_open_by_1980"] == 15 and h["late_exp"] == []


def test_files_gate(data):
    raw, _ = data
    assert R.g_files(raw, man_for(raw))["pass"]
    m = man_for(raw)
    m["macro"]["EXP_KR"] = {}
    del m["macro"]["EXP_AU"]
    assert not R.g_files(raw, m)["pass"]


def test_kr_vessel_names():
    assert R.kr_vessel("가짜 200", "코스피 200") == "K200"
    assert R.kr_vessel("가짜 200TR", "") == "K200"
    assert R.kr_vessel("가짜 200선물인버스2X", "") is None
    assert R.kr_vessel("가짜 200 IT", "") is None
    assert R.kr_vessel("가짜 미국S&P500", "") == "SPX"
    assert R.kr_vessel("가짜 미국S&P500(H)", "") is None
    assert R.kr_vessel("가짜 코스닥150", "") is None


def test_s2_counts_two_vessels():
    days = pd.bdate_range("2024-01-02", "2025-06-30")
    rows = []
    for code, name in (("TEST01", "가짜 200"), ("TEST02", "가짜 미국S&P500"), ("TEST03", "가짜 200선물레버리지")):
        for t in days:
            rows.append({"date": t, "code": code, "name": name, "index_name": "", "close": 100.0, "nav": 100.05, "value": 1e9, "net_assets": 1e11})
    r = R.g_s2(pd.DataFrame(rows))
    assert r["pass"] and set(r["ok"]) == {"K200", "SPX"}
    r2 = R.g_s2(pd.DataFrame([x for x in rows if x["code"] != "TEST01"]))
    assert not r2["pass"]


# ---------------------------------------------------------------- 점검·측정(합성)

def test_precheck_reports_no_returns(data):
    _, d = data
    c = R.cells()[0]
    plan, t0s = R.cell_plan(d, c)
    p = R.precheck(d, c, plan, t0s)
    assert set(p["s0"]) >= {"te", "years", "cost", "n", "bar", "mu_star", "cap", "pass"}
    assert p["s0"]["n"] == 3 and p["s0"]["ir_cap"] == 0.30
    assert p["share_same_as_us"] == 0.0 and p["min_country_weight"] >= 0.2
    assert not any(k in p for k in ("chain_diff", "win", "cagr"))


def test_measure_and_gate(data):
    raw, d = data
    rows = {}
    for c in R.cells():
        plan, t0s = R.cell_plan(d, c)
        rows[c["name"]] = R.measure(d, c, plan, t0s, raw=raw)
    rows["X3_MIX"]["vs_X1_EXP"] = R.chain_vs(rows["X3_MIX"]["_nav"], rows["X1_EXP"]["_nav"])
    g = R.gate_cells(rows, R.cells())
    assert g["n_round"] == 3
    for n, v in g["cells"].items():
        assert len(v["gates"]) == 13 and isinstance(v["pass"], bool)
        assert rows[n]["fake_rank"]["reps"] > 0
    pm = R.promote(g, rows)
    assert pm is None or pm in rows


def test_promote_rules():
    gate = {"cells": {"X1_EXP": {"pass": True, "dsr": 0.6}, "X2_RATE": {"pass": True, "dsr": 0.6}, "X3_MIX": {"pass": True, "dsr": 0.9}}}
    rows = {"X3_MIX": {"vs_X1_EXP": -0.01, "vs_X2_RATE": 0.02}}
    assert R.promote(gate, rows) == "X1_EXP"                   # X3은 X1보다 못해 자격 없음, X1·X2 동점은 X1
    rows = {"X3_MIX": {"vs_X1_EXP": 0.01, "vs_X2_RATE": 0.02}}
    assert R.promote(gate, rows) == "X3_MIX"
    assert R.promote({"cells": {"X1_EXP": {"pass": False}}}, {}) is None
    # X3은 X1·X2 두 비교가 모두 있고 유한하고 > 0일 때만(하나라도 빠지거나 nan이면 자격 없음 — Codex #553)
    only3 = {"cells": {"X1_EXP": {"pass": False}, "X2_RATE": {"pass": False}, "X3_MIX": {"pass": True, "dsr": 0.9}}}
    assert R.promote(only3, {"X3_MIX": {"vs_X2_RATE": 0.02}}) is None
    assert R.promote(only3, {"X3_MIX": {"vs_X1_EXP": float("nan"), "vs_X2_RATE": 0.02}}) is None
    assert R.promote(only3, {"X3_MIX": {"vs_X1_EXP": 0.01, "vs_X2_RATE": 0.02}}) == "X3_MIX"


def test_dsr_uses_each_cells_own_length():
    """늦게 연(짧은) 칸은 자기 표본 길이로 1/T 바닥을 잡는다 — 가장 긴 칸의 길이를 빌리지 않는다(Codex #553)."""
    from quant.lab import multitest as MT
    rng = np.random.default_rng(3)
    idx = pd.period_range("1975-01", "1999-12", freq="M")
    long_ = pd.Series(rng.normal(0.002, 0.01, len(idx)), index=idx)
    short = pd.Series(rng.normal(0.002, 0.01, 120), index=idx[-120:])
    rows = {"X1_EXP": {"_ex_monthly": long_}, "X2_RATE": {"_ex_monthly": short}}
    got = R.dsr_for(rows, 2)
    want = MT.dsr_cells({"X1_EXP": long_, "X2_RATE": short}, {"X1_EXP": "X", "X2_RATE": "X"}, 2)
    assert got == pytest.approx(want)


def test_run_gates_only_without_db(tmp_path, data, monkeypatch):
    raw, _ = data

    class Store:
        def get_json(self, k, default=None):
            return default
        def put_json(self, k, v):
            raise AssertionError("관문만 돌 때는 R2에 쓰지 않는다")

    monkeypatch.setattr(R, "load_raw", lambda store: (raw, man_for(raw), None))
    monkeypatch.setattr(R, "revision_test", lambda d, **k: {"pass": True, "share_same": {}})
    rc = R.run(None, Store(), ids={"R20_GATES"}, sha="test", out=tmp_path)
    assert rc == 0
    md = (tmp_path / "r20.md").read_text()
    assert "S0" in md and "발견 결과" not in md                  # S2 자료 없음 → 관문 미달, 수익 표 없음


def test_rerun_trial_accounting():
    """다시 재면(R20_RERUN) 누적 시도가 앞선 잠금 실행만큼 는다 — 3칸 두 번이면 679(Codex #553)."""
    assert R.n_program(3) == 676 and R.n_program(3, 1) == 679 and R.n_program(2, 2) == 679

    class Cur:
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False
        def execute(self, q, args):
            assert args == ("R20_LOCK",)
        def fetchone(self):
            return (1,)

    class Conn:
        def cursor(self):
            return Cur()

    from quant.forecast import round19 as R19
    assert R19._lock_count(Conn(), R.KEY) == 1                 # 잠금 줄만 센다(결과 줄 R20_X1_EXP 등은 세지 않음)
