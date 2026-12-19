"""21차(설계 #556) 가치·모멘텀·추세 점수 합치기 — 합성 수익·BE/ME(켄 프렌치와 같은 모양)·가짜 ETF 이름만, 인터넷 없음."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from quant.forecast import round21 as R

SEC_D = "Average Value Weighted Returns -- Daily"
SEC_M = "Average Value Weighted Returns -- Monthly"
SEC_BM = "Value-Weighted Average of BE/ME"
SEC_N = "Number of Firms in Portfolios"
SEC_Z = "Average Firm Size"
SEC_BM_M = "Value Weight Average of BE/ME Calculated for June of t to June of t+1 as:"
IND12 = ["NoDur", "Durbl", "Manuf", "Enrgy", "Chems", "BusEq", "Telcm", "Utils", "Shops", "Hlth", "Money", "Other"]
P6 = ["SMALL LoBM", "ME1 BM2", "SMALL HiBM", "BIG LoBM", "ME2 BM2", "BIG HiBM"]
OP = ["Lo 30", "Med 40", "Hi 30"]


def long(df: pd.DataFrame, section: str, freq: str) -> pd.DataFrame:
    s = df.stack(future_stack=True).dropna().reset_index()
    s.columns = ["date", "series", "value"]
    s["section"], s["freq"] = section, freq
    return s[["section", "freq", "date", "series", "value"]]


def monthly(df: pd.DataFrame) -> pd.DataFrame:
    mo = (1 + df).groupby([df.index.year, df.index.month]).prod(min_count=1) - 1
    mo.index = pd.DatetimeIndex([pd.Timestamp(y, m, 1) + pd.offsets.MonthEnd(0) for y, m in mo.index])
    return mo


def synth_raw(end="2001-12-31", seed=0, value_edge=0.0006) -> dict:
    """BE/ME가 자기 과거보다 높은(싼) 해에 BusEq(HITEC)가 시장보다 낫게 심은 합성 자료. 연 BE/ME는 산업 파일은 연 표, 6·OP 파일은 달 표."""
    rng = np.random.default_rng(seed)
    days = pd.bdate_range("1926-07-01", end)
    T = len(days)
    mkt = rng.normal(0.0003, 0.01, T)
    rf = np.full(T, 0.0001)
    raw = {R.MKT_FILE: long(pd.DataFrame({"Mkt-RF": mkt - rf, "SMB": 0.0, "HML": 0.0, "RF": rf}, index=days), "main", "D")}
    years = np.arange(1926, int(end[:4]) + 1)
    bm12 = pd.DataFrame(np.exp(rng.normal(0, 0.3, (len(years), 12))), index=[pd.Timestamp(y, 12, 31) for y in years], columns=IND12)
    cheap = bm12["BusEq"] > bm12["BusEq"].expanding().median()
    i12 = pd.DataFrame(mkt[:, None] + rng.normal(0, 0.006, (T, 12)), index=days, columns=IND12)
    yr_of = pd.Series(days.year - (days.month < 7), index=days)            # t년 7월 ~ t+1년 6월은 t년 BE/ME로
    edge = yr_of.map(lambda y: value_edge if cheap.get(pd.Timestamp(y, 12, 31), False) else -value_edge / 2).to_numpy(float)
    i12["BusEq"] += edge
    raw[R.IND_D] = long(i12, SEC_D, "D")
    mo = monthly(i12)
    nf = pd.DataFrame(100.0, index=mo.index, columns=IND12)
    sz = pd.DataFrame(np.exp(rng.normal(5, 0.2, mo.shape)), index=mo.index, columns=IND12)
    raw[R.IND_M] = pd.concat([long(mo, SEC_M, "M"), long(bm12, SEC_BM, "A"), long(nf, SEC_N, "M"), long(sz, SEC_Z, "M")], ignore_index=True)
    p6 = pd.DataFrame(mkt[:, None] + rng.normal(0, 0.004, (T, 6)), index=days, columns=P6)
    raw[R.P6_D] = long(p6, SEC_D, "D")
    bmm = pd.DataFrame(np.exp(rng.normal(0, 0.3, (len(mo), 6))), index=mo.index, columns=P6)
    raw[R.P6_M] = pd.concat([long(monthly(p6), SEC_M, "M"), long(bmm, SEC_BM_M, "M")], ignore_index=True)
    op = pd.DataFrame(mkt[:, None] + rng.normal(0, 0.004, (T, 3)), index=days, columns=OP)
    op.loc[op.index < "1963-07-01"] = np.nan
    raw[R.OP_D] = long(op, "Value Weight Returns -- Daily", "D")
    mop = monthly(op)
    bmo = pd.DataFrame(np.exp(rng.normal(0, 0.3, mop.shape)), index=mop.index, columns=OP).where(mop.notna())
    raw[R.OP_M] = pd.concat([long(mop, "Value Weight Returns -- Monthly", "M"), long(bmo, SEC_BM_M, "M")], ignore_index=True)
    return raw


MAN = {f: {"sha256": "x", "vintage": "2026-12-19"} for f in R.FILES}


@pytest.fixture(scope="module")
def raw():
    return synth_raw()


@pytest.fixture(scope="module")
def data(raw):
    return R.build(raw)


@pytest.fixture(scope="module")
def frames(data):
    return R.score_frames(data)


def test_cells_match_design():
    cs = R.cells()
    assert [c["name"] for c in cs] == ["V1_VMT", "V0_MT"]
    assert cs[0]["parts"] == ["v", "m", "r"] and cs[1]["parts"] == ["m", "r"] and cs[1]["arm"]
    assert all(c["top"] == 2 and c["band"] == 3 and c["sleeves"] == [1, 4, 7, 10] and c["min_bm_years"] == 10 and c["trend_m"] == 10
               and c["cost"] == 0.0015 and c["fee"] == 0.0020 and c["prev"] == 10 for c in cs)
    assert R.PLAN_ISSUE == 556 and R.PREV_TRIALS == 676 and R.cells_hash(cs) == R.cells_hash(R.cells())


def test_sections_found_annual_and_monthly(raw):
    assert R.find_section(raw[R.IND_M], "beme") == (SEC_BM, "A")
    assert R.find_section(raw[R.P6_M], "beme") == (SEC_BM_M, "M")
    assert R.find_section(raw[R.IND_M], "firms")[0] == SEC_N and R.find_section(raw[R.IND_M], "size")[0] == SEC_Z


def test_bm_used_from_july_only(raw):
    t, info = R.bm_table(raw[R.IND_M])
    assert info["freq"] == "A" and all(i.month == 7 and i.day == 1 for i in t.index)
    tm, im = R.bm_table(raw[R.P6_M])
    assert im["freq"] == "M" and all(i.month == 7 for i in tm.index)       # 달 표는 7월 값만, 7월 말부터
    lead, _ = R.bm_table(raw[R.IND_M], lead_months=6)
    assert all(i.month == 1 for i in lead.index)                          # 힘 확인용 판만 1월부터


def test_market_bm_is_cap_weighted(raw):
    m, info = R.market_bm(raw[R.IND_M])
    t, _ = R.bm_table(raw[R.IND_M])
    y = 1950
    long_ = raw[R.IND_M]
    sz = long_[(long_["section"] == SEC_Z) & (long_["date"] == pd.Timestamp(y, 6, 30))].set_index("series")["value"]
    v = t.loc[pd.Timestamp(y, 7, 1)]
    assert m[y] == pytest.approx(float((sz.reindex(v.index) * 100 * v).sum() / (sz.reindex(v.index) * 100).sum()))


def test_scores_eligibility_and_u_zero(data, frames):
    first = min(frames)
    assert first == min(t for t in frames) and first >= pd.Timestamp("1936-07-01") and first.month in (1, 4, 7, 10)
    f = frames[first]
    assert f.at["U", "v"] == 0.0 and f.at["U", "m"] == 0.0
    early = [t for t in frames if t < pd.Timestamp("1970-01-01")]
    assert all(not frames[t].at["QUAL", "elig"] for t in early)            # QUAL은 BE/ME 10년이 쌓이기 전 자격 없음
    late = max(frames)
    assert frames[late]["elig"].all()


def test_value_z_uses_history_up_to_t(data, frames):
    T = max(t for t in frames if t.year == 1960 and t.month == 10)
    s = data.x["HITEC"].dropna()
    s = s[s.index <= T]
    assert frames[T].at["HITEC", "v"] == pytest.approx(float((s.iloc[-1] - s.mean()) / s.std(ddof=1)))


def test_pick_band_and_ties():
    s = pd.Series({"A": 0.9, "B": 0.8, "C": 0.7, "D": 0.1})
    assert R.pick(s, None) == ["A", "B"]
    assert R.pick(s, ["C", "D"]) == ["A", "C"]                             # C는 3위 안이라 남고, D 자리만 A로
    assert R.pick(pd.Series({"B": 0.5, "A": 0.5, "C": 0.1}), None) == ["A", "B"]


def test_sleeves_open_together_then_own_month(frames, data):
    sc = R.scores(frames, ["v", "m", "r"], R.ALL)
    decs = R.sleeve_decisions(sc)
    first = min(sc)
    assert all(first in d for d in decs)
    for d, mo in zip(decs, R.SLEEVE_MONTHS):
        assert all(t == first or t.month == mo for t in d)
        assert all(abs(sum(w.values()) - 1) < 1e-12 and len(w) == 2 for w in d.values())


def test_value_signal_is_found(data, frames):
    sc1 = R.scores(frames, ["v", "m", "r"], R.ALL)
    sc0 = R.scores(frames, ["m", "r"], R.ALL)
    n1, _ = R.run_book(data, R.sleeve_decisions(sc1))
    n0, _ = R.run_book(data, R.sleeve_decisions(sc0))
    assert R.chain_vs(n1, n0) > 0                                          # 심은 가치 효과를 V1이 잡는다


def test_book_next_day_execution_and_fee_only_on_bowls(data):
    t = data.days[data.days.searchsorted(pd.Timestamp("1950-01-31"))]
    decs = [{t: {"U": 1.0}} for _ in R.SLEEVE_MONTHS]
    nav, info = R.run_book(data, decs)
    assert nav.index[0] == data.days[data.days.searchsorted(t) + 1]
    r = nav.pct_change().dropna()
    m = data.mkt.reindex(r.index)
    assert np.allclose(r.to_numpy(), m.to_numpy(), atol=1e-12)            # U만 들면 보수 없음 = 시장 그대로
    assert info["nonu_share"] == pytest.approx(0.0)


def test_discovery_reads_nothing_after_1999(raw):
    d = R.build(raw)
    assert d.days.max() <= pd.Timestamp("1999-12-31") and d.x.index.max() <= pd.Timestamp("1999-12-31")


def test_leak_test_passes_and_has_power(raw):
    g = R.leak_test(raw, R.ALL, n_dates=2)
    assert g["V1 같음"] == 1.0 and g["V0 같음"] == 1.0
    assert g["BE/ME 6개월 당긴 판 같음(힘)"] is False and g["하루 당긴 판 같음(힘)"] is False and g["pass"]


def test_leak_test_catches_planted_leak(raw, monkeypatch):
    real = R.score_frames

    def leaky(d):
        out = real(d)
        for T, f in out.items():                                           # 일부러 미래(1년 뒤 시장)를 점수에 섞는다
            fut = d.mkt.loc[T:].iloc[:252].sum() if len(d.mkt.loc[T:]) else 0.0
            f.loc["HITEC", "r"] = f.loc["HITEC", "r"] + 100 * fut
        return out
    monkeypatch.setattr(R, "score_frames", leaky)
    assert not R.leak_test(raw, R.ALL, n_dates=2)["pass"]


def test_kr_vessel_names():
    assert R.kr_vessel("가짜 미국S&P500", "") == "U"
    assert R.kr_vessel("가짜 미국MSCI퀄리티", "") == "QUAL"
    assert R.kr_vessel("가짜ETF", "MSCI USA Quality") == "QUAL"
    assert R.kr_vessel("가짜 미국나스닥100", "") == "HITEC"
    assert R.kr_vessel("가짜 미국배당다우존스", "") == "BIGVAL"
    assert R.kr_vessel("가짜 미국퀄리티(H)", "") is None
    assert R.kr_vessel("가짜 미국필라델피아반도체", "") is None              # 19차 CHIPS는 이번 그릇이 아님


def test_gates_on_synthetic(raw, data, monkeypatch):
    monkeypatch.setattr(R, "g_s2", lambda kr: {"pass": True, "ok": list(R.ALL), "vessels": {}, "why": None, "days": None})
    g, d, bowls = R.gates_all(raw, MAN, kr=None)
    assert g["G0 파일·SHA"]["pass"] and g["G1 BE/ME 표·빈 날"]["pass"] and g["G2 2000년 뒤 0줄"]["pass"]
    assert bowls == R.ALL and g["실행 그릇"]["pass"] and g["pass"]
    g2, _, _ = R.gates_all({k: v for k, v in raw.items() if k != R.OP_M}, MAN, kr=None)
    assert not g2["G0 파일·SHA"]["pass"]


def test_too_few_bowls_closes(raw, monkeypatch):
    monkeypatch.setattr(R, "g_s2", lambda kr: {"pass": False, "ok": ["U", "HITEC", "ENRGY", "MONEY", "MANUF"], "vessels": {}, "why": None,
                                               "days": None})
    g, _, bowls = R.gates_all(raw, MAN, kr=None)
    assert len(bowls) == 5 and not g["실행 그릇"]["pass"] and not g["pass"]


def test_precheck_s0_uses_vessel_count(data, frames):
    c = R.cells()[0]
    decs = R.sleeve_decisions(R.scores(frames, c["parts"], R.ALL))
    p7 = R.precheck(data, c, decs, 7)
    p5 = R.precheck(data, c, decs, 5)
    assert p7["s0"]["n"] == 12 and p7["s0"]["ir_cap"] == 0.40 and p5["s0"]["ir_cap"] == 0.30
    assert p7["s0"]["cost"] == pytest.approx(p7["turnover_per_year"] * 0.0015 + 0.0020 * p7["nonu_share"])
    assert "mu_over_c" in p7["s0"] and "pass_07c_report" in p7["s0"]


def test_measure_and_gates(data, frames):
    cs = R.cells()
    rows = {c["name"]: R.measure(data, c, frames, R.ALL) for c in cs}
    rows["V1_VMT"]["vs_v0"] = R.chain_vs(rows["V1_VMT"]["_nav"], rows["V0_MT"]["_nav"])
    for k in ("half1", "half2", "cost_x2", "old_cost", "delay5", "vs_ew", "loo_min", "chain_diff_no_block"):
        assert np.isfinite(rows["V1_VMT"][k]), k
    assert set(rows["V1_VMT"]["loo"]) == set(R.BOWLS)
    gate = R.gate_cells(rows)
    assert gate["cells"]["V1_VMT"]["n_dsr"] == 12 and gate["cells"]["V0_MT"]["arm"] and not gate["cells"]["V0_MT"]["pass"]
    assert "가치의 몫: V1 사슬 > V0" in gate["cells"]["V1_VMT"]["gates"]
    gate["cells"]["V1_VMT"]["pass"] = True
    assert R.promote(gate) == "V1_VMT"
    gate["cells"]["V1_VMT"]["pass"] = False
    assert R.promote(gate) is None
    assert R.n_program(2) == 678 and R.n_program(2, 1) == 680


class FakeStore:
    def __init__(self):
        self.puts = {}

    def get_json(self, k, d=None):
        return self.puts.get(k, d)

    def put_json(self, k, v):
        self.puts[k] = v


def _patch_run(monkeypatch, raw, order, s0_pass=True):
    from quant.kr import oneshot
    monkeypatch.setattr(R, "load_raw", lambda conn, store: {"ff": raw, "manifest": MAN, "kr": None, "fx": pd.Series(dtype=float)})
    monkeypatch.setattr(R, "g_s2", lambda kr: {"pass": True, "ok": list(R.ALL), "vessels": {}, "why": None, "days": None})
    monkeypatch.setattr(R, "leak_test", lambda raw, allowed, **k: {"pass": True})
    monkeypatch.setattr(oneshot, "taken", lambda conn, key: [])
    monkeypatch.setattr(oneshot, "acquire", lambda *a, **k: order.append("lock"))
    real = R.precheck
    monkeypatch.setattr(R, "precheck", lambda d, c, decs, n: real(d, c, decs, n) | ({"measure": s0_pass, "why": "test"}))
    real_m = R.measure
    monkeypatch.setattr(R, "measure", lambda *a, **k: (order.append("measure"), real_m(*a, **k))[1])
    monkeypatch.setattr(R19_lock(), "_lock_count", lambda conn, key="R21": 0)


def R19_lock():
    from quant.forecast import round19
    return round19


def test_run_gates_only_never_locks(raw, monkeypatch, tmp_path):
    order = []
    _patch_run(monkeypatch, raw, order)
    assert R.run(None, FakeStore(), ids={"R21_GATES"}, sha="t", out=tmp_path) == 0
    assert order == [] and (tmp_path / "r21.md").exists()
    assert "## 발견" not in (tmp_path / "r21.md").read_text()                # 관문 실행은 수익 표를 내지 않는다


def test_run_s0_fail_does_not_lock(raw, monkeypatch, tmp_path):
    order = []
    _patch_run(monkeypatch, raw, order, s0_pass=False)
    assert R.run(None, FakeStore(), ids={"R21"}, sha="t", out=tmp_path) == 0
    assert order == []


def test_run_saves_cells_then_locks_then_measures(raw, monkeypatch, tmp_path):
    order = []
    _patch_run(monkeypatch, raw, order)
    st = FakeStore()
    assert R.run(None, st, ids={"R21"}, sha="t", out=tmp_path) == 0
    assert order == ["lock", "measure", "measure"]
    assert st.puts["lab/r21/cells.json"]["measure"] == ["V1_VMT", "V0_MT"] and "lab/r21/promote.json" in st.puts


def test_confirm_without_promotion_does_nothing(tmp_path):
    assert R.run(None, FakeStore(), ids={"R21C"}, sha="t", out=tmp_path) == 0


def test_seed_moves_last_decision_to_new_calendar():
    days = pd.bdate_range("2001-12-20", "2002-03-29")
    decs = [{pd.Timestamp("2001-10-31"): {"U": 0.5, "HITEC": 0.5}, pd.Timestamp("2002-01-31"): {"U": 0.5, "MONEY": 0.5}}]
    out = R._seed(decs, days, pd.Timestamp("2002-01-01"))[0]
    assert out[pd.Timestamp("2001-12-31")] == {"U": 0.5, "HITEC": 0.5} and out[pd.Timestamp("2002-01-31")] == {"U": 0.5, "MONEY": 0.5}


def test_confirm_runs_once_after_promotion(monkeypatch, tmp_path):
    from quant.kr import oneshot
    raw = synth_raw(end="2005-12-31", seed=1)
    order = []
    monkeypatch.setattr(R, "load_raw", lambda conn, store: {"ff": raw, "manifest": MAN, "kr": None, "fx": pd.Series(dtype=float)})
    days = pd.bdate_range("2001-06-01", "2005-12-30")
    rng = np.random.default_rng(3)
    etf = {t: pd.Series(100 * np.exp(np.cumsum(rng.normal(0.0002, 0.01, len(days)))), index=days) for t in ("QQQ", "XLE", "XLF", "XLI", "SPY")}
    monkeypatch.setattr(R, "load_etf", lambda conn, store: etf)
    monkeypatch.setattr(oneshot, "taken", lambda conn, key: [])
    monkeypatch.setattr(oneshot, "acquire", lambda conn, key, **k: order.append(key))
    st = FakeStore()
    bowls = ["HITEC", "ENRGY", "MONEY", "MANUF", "BIGVAL", "U"]
    st.puts["lab/r21/promote.json"] = {"name": "V1_VMT", "cell": R.cells()[0], "bowls": bowls}
    monkeypatch.setattr(R, "LAST", pd.Timestamp("2005-12-30"))
    assert R.run(None, st, ids={"R21C"}, sha="t", out=tmp_path) == 0
    assert order == ["R21C"]
    c = st.puts["lab/r21/confirm.json"]
    assert set(c["gates"]) == {"사슬 > 시장", "이긴 비율 ≥ 50%", "사슬 > V0", "사슬 > 고루 들기", "2007-01~2025-06 사슬 차이 > 0", "미국 ETF 판 사슬 > SPY"}
    assert (tmp_path / "r21c.md").exists()
    js = (tmp_path / "r21c.json").read_text()
    assert "tax_general_report" in js and "mdd_ref" in js and "hac_report" in js            # 판정 #559 ②·④ 보고
    import json as _j
    assert _j.loads(js)["meta"]["n_trials"] == 678                                       # 판정 #561: 확인 결과에 누적 시도 676이 찍히던 것
    assert "최고 12개월 뺌" in (tmp_path / "r21c.md").read_text()
