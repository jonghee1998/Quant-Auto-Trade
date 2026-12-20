"""17차(설계 #335) ETF 좌수 — 합성 좌수·시세만(인터넷 없음, 가짜 값)."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from quant.forecast import round17 as R

SECS9 = list(R.CORE9)


def synth_raw(start="2005-01-03", end="2012-12-31", seed=0, tickers=None, after_seal=False) -> dict:
    """업종 9개·SPY·ProShares 6개의 합성 가격·좌수(랜덤 워크)."""
    rng = np.random.default_rng(seed)
    days = pd.bdate_range(start, end)
    if after_seal:
        days = days.append(pd.bdate_range("2025-06-25", "2025-07-08"))
    tickers = tickers or list(R.SECTORS) + ["SPY"] + list(R.LONG2 + R.INV2)
    rows, shares = [], {}
    for k, t in enumerate(tickers):
        r = rng.normal(0.0003, 0.012, len(days))
        p = 50 * np.exp(np.cumsum(r))
        for d_, c in zip(days, p):
            rows.append({"code": t, "date": d_, "close": c, "adj": c, "volume": 1e6 * (1 + 0.1 * k)})
        f = rng.normal(0, 0.01, len(days))
        sh = 1e7 * np.exp(np.cumsum(f))
        nav = p * 1.0001
        shares[t] = pd.DataFrame({"date": days, "nav": nav, "shares": sh, "net_assets": sh * nav})
    fx = pd.Series(1100 + rng.normal(0, 5, len(days)), index=days)
    rate = pd.Series(3.0, index=pd.date_range(days[0] - pd.DateOffset(months=3), days[-1], freq="MS"))
    tb = pd.Series(2.0, index=days)
    return {"prices": pd.DataFrame(rows), "shares": shares, "fx": fx, "rate_kr": rate, "tbill": tb, "manifest": {t: {"rows": 1} for t in tickers}}


@pytest.fixture(scope="module")
def data():
    return R.build(synth_raw())


def test_cells_fixed_and_hash():
    cs = R.cells()
    assert [c["name"] for c in cs] == ["F1_LOW1M", "F2_LOW3M", "F3_AVOID", "F4_ABN", "M1_RIDGE", "M2_HGB", "M3_MLP", "T1_SSI"]
    assert len(cs) <= R.MAX_CELLS and R.cells_hash(cs) == R.cells_hash(R.cells())
    assert {c["name"]: c["cap"] for c in cs}["F3_AVOID"] == 0.02 and all(c["cost"] == 0.0015 for c in cs if c["family"] == "FM")


def test_seal_rows_dropped():
    raw = synth_raw(after_seal=True)
    d = R.build(raw)
    assert d.days.max() <= R.LAST and R.fg4(d)["pass"]
    assert (d.sh.index <= R.LAST).all() and (d.fx.index <= R.LAST).all()


def test_signal_uses_t_minus_two_shares(data):
    c = R.cells()[0]
    base = R.signals(data, c, SECS9)
    i = sorted(base)[20]
    d2 = R.Data(**{**data.__dict__})
    sh = data.sh.copy()
    sh.iloc[i - 1:i + 1, :] *= 5.0                               # T−1·T 좌수를 바꿔도
    d2.sh = sh
    assert R.signals(d2, c, SECS9)[i].equals(base[i])
    sh2 = data.sh.copy()
    sh2.iloc[i - 2, :] *= 5.0                                    # T−2를 바꾸면 달라진다
    d2.sh = sh2
    assert not R.signals(d2, c, SECS9)[i].equals(base[i])


def test_split_fix_and_unfixable_blank():
    days = pd.bdate_range("2010-01-04", periods=60)
    nav = np.full(60, 20.0)
    sh = np.full(60, 1e6)
    nav[30:] *= 4.0                                              # 1:4 병합(NAV ×4, 좌수 ÷4)
    sh[30:] /= 4.0
    sh[30:] *= 1.05                                              # 그날 5% 설정
    nav[45:] *= 2.6                                              # 흔한 비율이 아닌 2.6배 → 못 고침
    sh[45:] /= 2.6
    df = pd.DataFrame({"date": days, "nav": nav, "shares": sh, "net_assets": nav * sh})
    fx, inf = R.fix_splits(df)
    assert inf["fixed"] == [(str(days[30].date()), 4)] and inf["bad"] == [str(days[45].date())]
    s = fx.set_index("date")["shares"]
    assert math.log(s.iloc[30] / s.iloc[29]) == pytest.approx(math.log(1.05))   # 병합을 지나도 설정만 남음
    bad = pd.DataFrame({"X": pd.Series(False, index=days)})
    bad.iloc[45, 0] = True
    f = R.flow_frame(pd.DataFrame({"X": s.to_numpy()}, index=days), bad, 5)
    assert f["X"].iloc[45:50].isna().all() and f["X"].iloc[50:].notna().all()   # 못 고친 날을 지나는 설정은 비움


def test_future_split_does_not_change_past_flows():
    days = pd.bdate_range("2010-01-04", periods=80)
    rng = np.random.default_rng(1)
    sh = 1e6 * np.exp(np.cumsum(rng.normal(0, 0.01, 80)))
    nav = 10 * np.exp(np.cumsum(rng.normal(0, 0.01, 80)))
    a = pd.DataFrame({"date": days, "nav": nav, "shares": sh, "net_assets": nav * sh})
    b = a.copy()
    b.loc[60:, "nav"] *= 5
    b.loc[60:, "shares"] /= 5
    fa, _ = R.fix_splits(a)
    fb, _ = R.fix_splits(b)
    la = np.log(fa["shares"] / fa["shares"].shift(21)).iloc[21:60]
    lb = np.log(fb["shares"] / fb["shares"].shift(21)).iloc[21:60]
    assert np.allclose(la, lb)


def test_keep_band_low_and_avoid():
    sig = pd.Series({"A": 1.0, "B": 2.0, "C": 3.0, "D": 4.0, "E": 5.0, "F": 6.0, "G": 7.0})
    el = list(sig.index)
    assert R.select_low([], sig, el, 3, 5) == ["A", "B", "C"]
    assert R.select_low(["A", "E", "F"], sig, el, 3, 5) == ["A", "B", "E"]       # E(5위)는 그대로, F(6위)는 B로
    sig2 = sig.copy()
    sig2["E"] = np.nan
    assert R.select_low(["A", "B", "E"], sig2, el, 3, 5) == ["A", "B", "E"]      # 신호가 빈 이름은 그대로
    held, excl = R.select_avoid(set(), sig, el, 3, 5)
    assert excl == {"G", "F", "E"} and held == ["A", "B", "C", "D"]
    sig3 = pd.Series({"A": 9.0, "B": 8.0, "C": 7.0, "D": 4.0, "E": 5.5, "F": 6.5, "G": 1.0})
    held, excl = R.select_avoid(excl, sig3, el, 3, 5)
    assert excl == {"A", "B", "C", "E", "F"} and held == ["D", "G"]               # E·F는 5위 안 → 계속 뺌, G는 5위 밖 → 다시 넣음


def test_book_reweights_on_change_and_january_only():
    days = pd.bdate_range("2010-11-01", "2011-03-31")
    px = pd.DataFrame({"A": np.linspace(10, 20, len(days)), "B": np.full(len(days), 10.0), "C": np.linspace(10, 5, len(days))}, index=days)
    ends = R.month_end_pos(days)
    sel = {ends[0]: ["A", "B"], ends[1]: ["A", "B"], ends[2]: ["A", "B"], ends[3]: ["B", "C"]}
    nav, st = R.book(px, sel, cost=0.01, fee=0.0)
    h = st["_hold"]
    assert nav.first_valid_index() == days[ends[0] + 1] and st["trades"] == 2     # 1월 맞춤 1번 + 교체 1번
    assert h.loc[days[ends[3] + 1], ["B", "C"]].all() and not h.loc[days[ends[3] + 1], "A"]


def test_percentile_uses_past_only_and_starts_after_12():
    s = pd.Series(np.arange(30, dtype=float), index=range(30))
    p = R.ssi_pct(s, 12)
    assert p.index.min() == 12 and p.iloc[0] == pytest.approx(1.0)
    s2 = s.copy()
    s2.iloc[20:] = -100.0                                         # 미래 값을 바꿔도 과거 백분위는 그대로
    assert R.ssi_pct(s2, 12).loc[12:19].equals(p.loc[12:19])
    st = R.t1_states(pd.Series({1: 0.6, 2: 0.7, 3: 0.6, 4: 0.5, 5: 0.6}))
    assert st == {1: "U", 2: "C", 3: "C", 4: "U", 5: "U"}         # 사이는 그대로(처음엔 U)


def test_t1_book_switch_cost_and_delay(data):
    c = [x for x in R.cells() if x["name"] == "T1_SSI"][0]
    nav, U, st = R.run_T1(data, c)
    states = st["_states"]
    assert len(states) > 0 and nav.first_valid_index() == data.days[min(states) + 1]
    ix = pd.bdate_range("2011-01-03", periods=10)
    U2 = pd.Series(np.linspace(1, 2, 10), index=ix)
    C2 = pd.Series(np.ones(10), index=ix)
    n2, s2 = R.t1_book(U2, C2, {0: "U", 3: "C"}, cost=0.01)
    assert s2["switches"] == 1 and n2.iloc[4] == pytest.approx((U2.iloc[4] / U2.iloc[1]) * 0.98)


def test_gate_counts_only_measured_and_ml_conditions():
    cs = R.cells()
    rng = np.random.default_rng(3)
    ex = pd.Series(rng.normal(0.002, 0.02, 120), index=pd.period_range("2008-01", periods=120, freq="M"))
    base = {"win": 0.6, "chain_diff": 0.01, "half1": 0.01, "half2": 0.01, "cost_x2": 0.01, "chain_diff_no_block": 0.01, "delay5": 0.01,
            "vs_ew": 0.01, "loo_min": 0.01, "_ex_monthly": ex}
    rows = {"F1_LOW1M": dict(base), "F2_LOW3M": dict(base, chain_diff=-0.01, win=0.4)}
    g = R.gate_cells(rows, cs)
    assert g["n_round"] == 2 and set(g["cells"]) == {"F1_LOW1M", "F2_LOW3M"}      # 조건부 M은 안 잼 → N에 없음
    assert R.ml_go("M1_RIDGE", rows, cs) and not R.ml_go("M2_HGB", rows, cs)
    assert not R.ml_go("M1_RIDGE", {"F2_LOW3M": rows["F2_LOW3M"]}, cs)
    rows["M1_RIDGE"] = dict(base, chain_diff=0.02)
    assert R.ml_go("M2_HGB", rows, cs) and not R.ml_go("M3_MLP", rows, cs)
    assert not g["cells"]["F2_LOW3M"]["pass"]


def test_leak_test_passes_and_shift_differs(data):
    cs = [c for c in R.cells() if c["kind"] in ("low", "avoid", "ssi")]
    out = R.leak_test(data, cs, SECS9, n_dates=2)
    assert out["pass"] and out["same"] == out["checks"] and out["shift_differs"]


def test_s2_sectors_counts_only_liquid_unhedged():
    days = pd.bdate_range("2025-03-01", "2025-06-30")
    rows = []
    specs = [("TEST01", "가짜 미국S&P500에너지", 1e8, 100.0, "2020-01-02"), ("TEST02", "가짜 미국S&P500금융(H)", 1e8, 100.0, "2020-01-02"),
             ("TEST03", "가짜 미국S&P500헬스케어", 1e6, 100.0, "2020-01-02"), ("TEST04", "가짜 미국S&P500", 1e9, 100.0, "2020-01-02"),
             ("TEST05", "가짜 CD금리액티브(합성)", 1e9, 100.0, "2020-01-02"), ("TEST06", "가짜 미국S&P500유틸리티", 1e8, 101.0, "2020-01-02")]
    for code, name, val, close, first in specs:
        rows.append({"date": pd.Timestamp(first), "code": code, "name": name, "close": close, "nav": 100.0, "value": val, "index_name": None})
        for d_ in days:
            rows.append({"date": d_, "code": code, "name": name, "close": close, "nav": 100.0, "value": val, "index_name": None})
    out = R.s2_sectors(pd.DataFrame(rows))
    assert out["sectors"] == ["XLE"] and not out["pass"]                       # (H)·거래 적음·괴리 1%는 빠짐
    assert out["t1"]["pass"] and out["counts"]["XLF"]["후보"] == 0


def test_measure_f_and_t1_run_on_synthetic(data):
    cs = {c["name"]: c for c in R.cells()}
    r = R.measure_F(data, cs["F1_LOW1M"], SECS9, extra=False)
    for k in ("win", "chain_diff", "half1", "half2", "cost_x2", "delay5", "vs_ew", "loo_min"):
        assert k in r
    assert set(r["loo"]) == set(SECS9) and r["n_windows"] > 30
    t = R.measure_T1(data, cs["T1_SSI"])
    assert {"no_crisis", "post2020", "usd_report"} <= set(t)
    pre = R.precheck_F(data, cs["F3_AVOID"], SECS9)
    assert pre["s1"] == 1.0 and pre["s0"]["bar"] >= R.S0_FLOOR


def test_ml_predict_walk_forward_uses_past_labels(data):
    panel = SECS9
    preds, info = R.ml_predict(data, panel, panel, "ridge")
    fitted = {y: v for y, v in info["years"].items() if v["fit"]}
    assert fitted and all(pd.Timestamp(v["cutoff"]) < pd.Timestamp(y - 1, 12, 1) for y, v in fitted.items())
    assert all(len(p) == 9 for p in preds.values())


def synth_kr() -> pd.DataFrame:
    days = pd.bdate_range("2025-03-01", "2025-06-30")
    words = {"XLB": "소재", "XLE": "에너지", "XLF": "금융", "XLI": "산업재", "XLK": "테크놀로지", "XLP": "필수소비재", "XLU": "유틸리티",
             "XLV": "헬스케어", "XLY": "경기소비재"}
    specs = [(f"TEST{i:02d}", f"가짜 미국S&P500{w}") for i, w in enumerate(words.values())]
    specs += [("TEST90", "가짜 미국S&P500"), ("TEST91", "가짜 KOFR금리액티브(합성)")]
    rows = []
    for code, name in specs:
        for d_ in [pd.Timestamp("2019-01-02")] + list(days):
            rows.append({"date": d_, "code": code, "name": name, "close": 100.0, "nav": 100.0, "value": 2e8, "index_name": None})
    return pd.DataFrame(rows)


class MemStore:
    def __init__(self):
        self.j = {}

    def get_json(self, name, default=None):
        return self.j.get(name, default)

    def put_json(self, name, obj):
        self.j[name] = obj


def test_run_gates_end_to_end_without_lock(tmp_path, monkeypatch):
    raw = synth_raw(start="2005-01-03", end="2019-12-31", seed=5)
    raw["kr"] = synth_kr()
    monkeypatch.setattr(R, "load_raw", lambda conn, store: raw)
    rc = R.run(None, MemStore(), ids={"R17_GATES"}, sha="test", out=tmp_path, log=lambda *_: None)
    assert rc == 0
    js = __import__("json").loads((tmp_path / "r17.json").read_text())
    g = js["gates"]
    assert g["FG4 봉인 뒤 0줄"]["pass"] and g["FG5 누수 흔들기"]["pass"] and g["FG6 국내 실행(S2)"]["n"] == 9
    assert js["families"]["families"] == {"FM": True, "T": True}
    assert set(js["pre"]) == {c["name"] for c in R.cells()} and js["pre"]["M1_RIDGE"]["conditional"]
    assert "## 발견" not in (tmp_path / "r17.md").read_text()                      # 관문만: 발견 표 없음


def test_run_measure_refuses_without_lock(tmp_path, monkeypatch):
    raw = synth_raw(start="2005-01-03", end="2019-12-31", seed=6)
    raw["kr"] = synth_kr()
    monkeypatch.setattr(R, "load_raw", lambda conn, store: raw)
    monkeypatch.setattr(R, "precheck_T1", lambda d, c: {"measure": True, "why": "잰다(가짜)"})
    with pytest.raises(SystemExit):                                   # DB 없으면 잠글 수 없다 → 재지 않는다
        R.run(None, MemStore(), ids={"R17"}, sha="test", out=tmp_path, log=lambda *_: None)


def test_run_without_measurable_cells_does_not_lock(tmp_path, monkeypatch):
    raw = synth_raw(start="2005-01-03", end="2019-12-31", seed=6)
    raw["kr"] = synth_kr()
    monkeypatch.setattr(R, "load_raw", lambda conn, store: raw)
    monkeypatch.setattr(R, "precheck_T1", lambda d, c: {"measure": False, "why": "S0(가짜)"})
    monkeypatch.setattr(R, "precheck_F", lambda d, c, names, preds=None: {"measure": False, "why": "S0(가짜)"})
    assert R.run(None, MemStore(), ids={"R17"}, sha="test", out=tmp_path, log=lambda *_: None) == 0   # 잠금을 시도하지 않음(conn 없어도 멈추지 않음)
    js = __import__("json").loads((tmp_path / "r17.json").read_text())
    assert "잠그지 않고" in js["meta"]["note"] and js["meta"]["n_trials"] == R.PREV_TRIALS


def test_split_ratio_uses_expected_return_for_leveraged():
    days = pd.bdate_range("2010-01-04", periods=40)
    nav = np.full(40, 20.0)
    sh = np.full(40, 1e6)
    nav[20:] *= 5 * 0.85                                         # 1:5 병합 + 그날 −15%(2배 ETF)
    sh[20:] /= 5
    df = pd.DataFrame({"date": days, "nav": nav, "shares": sh, "net_assets": nav * sh})
    exp = pd.Series(0.0, index=days)
    exp.iloc[20] = -0.15
    _, inf = R.fix_splits(df, exp)
    assert inf["fixed"] == [(str(days[20].date()), 5)]
    _, inf2 = R.fix_splits(df)                                    # 기대 수익이 없으면 √(NAV 비율 ÷ 좌수 비율)
    assert inf2["fixed"] == [(str(days[20].date()), 5)]


def test_confirm_passes_rerun_reason_and_runs_once(tmp_path, monkeypatch):
    from quant.kr import oneshot
    raw = synth_raw(start="2005-01-03", end="2021-12-31", seed=7)
    monkeypatch.setattr(R, "load_raw", lambda conn, store: raw)
    got = {}
    monkeypatch.setattr(oneshot, "taken", lambda conn, key: [key + "_LOCK"])
    monkeypatch.setattr(oneshot, "acquire", lambda conn, key, **kw: got.update({"key": key, **kw}))
    st = MemStore()
    c = R.cells()[0]
    st.put_json("lab/r17/promote.json", {"fm": {"name": c["name"], "cell": c}, "names": SECS9, "t1": False})
    monkeypatch.delenv("R17_RERUN", raising=False)
    with pytest.raises(SystemExit):                                   # 이미 잠김 + 이유 없음 → 멈춤
        R.run(None, st, ids={"R17C"}, sha="test", out=tmp_path, log=lambda *_: None)
    monkeypatch.setenv("R17_RERUN", "측정 코드 오류 고침(가짜 이유)")
    assert R.run(None, st, ids={"R17C"}, sha="test", out=tmp_path, log=lambda *_: None) == 0
    assert got["key"] == "R17C" and got["reason"] == "측정 코드 오류 고침(가짜 이유)"
    assert st.get_json("lab/r17/confirm.json")["name"] == c["name"]


def test_confirm_skips_without_promoted_cell(tmp_path):
    assert R.run(None, MemStore(), ids={"R17C"}, sha="test", out=tmp_path, log=lambda *_: None) == 0


def test_stale_share_file_counts_trailing_missing_days():
    raw = synth_raw(start="2005-01-03", end="2010-12-31", seed=8)
    g = raw["shares"]["XLK"]
    raw["shares"]["XLK"] = g[g["date"] <= pd.Timestamp("2009-12-31")]          # 좌수 파일이 1년 일찍 끝남
    d = R.build(raw)
    assert d.info["shares"]["XLK"]["missing"] > 0.15 and R.fg1(d)["fm"] == "×"


def _split_df(nav, sh, na=None):
    days = pd.bdate_range("2010-01-04", periods=len(nav))
    na = np.asarray(nav) * np.asarray(sh) if na is None else na
    return days, pd.DataFrame({"date": days, "nav": nav, "shares": sh, "net_assets": na})


def test_split_offset_by_one_row_is_paired():
    nav = np.full(50, 20.0)
    sh = np.full(50, 1e6)
    nav[20:] *= 4.0                                               # NAV는 20번째 줄, 좌수는 21번째 줄에 1:4
    sh[21:] /= 4.0
    days, df = _split_df(nav, sh, na=np.full(50, 2e7))
    fx, inf = R.fix_splits(df)
    assert inf["fixed"] == [(str(days[21].date()), 4)] and not inf["bad"] and not inf["share_jumps"]
    s = fx["shares"].to_numpy()
    assert np.allclose(s, s[-1])                                  # 설정 0이 그대로


def test_unit_change_vs_real_flow_and_nan_nav():
    nav = np.full(50, 20.0)
    sh = np.full(50, 1e6)
    sh[25:] *= 3.0                                                # 좌수만 3배
    _, df = _split_df(nav, sh, na=np.full(50, 2e7))               # 순자산은 그대로 → 단위만 바뀜
    fx, inf = R.fix_splits(df)
    assert [k for _, k in inf["units"]] == [pytest.approx(1 / 3)] and np.allclose(fx["shares"], fx["shares"].iloc[-1])
    _, df2 = _split_df(nav, sh)                                   # 순자산도 3배 → 진짜 설정
    fx2, inf2 = R.fix_splits(df2)
    assert inf2["share_jumps"] and not inf2["units"] and fx2["shares"].iloc[24] == 1e6
    nav3 = np.full(50, 20.0)
    sh3 = np.full(50, 1e6)
    nav3[30:] *= 5.0
    sh3[30:] /= 5.0
    nav3[29] = np.nan                                             # 앞 줄 NAV가 비어도 마지막 값과 비교
    _, df3 = _split_df(nav3, sh3, na=np.full(50, 2e7))
    _, inf3 = R.fix_splits(df3)
    assert [k for _, k in inf3["fixed"]] == [5]


def test_hgb_fixed_trees_no_early_stopping():
    m = R._model("hgb", 1)
    assert m.max_iter == 300 and m.early_stopping is False and m.max_depth == 3 and m.min_samples_leaf == 50


def test_fg3_self_check_ignores_real_flow_and_zero_rows():
    nav = np.full(60, 20.0)
    sh = np.full(60, 1e6)
    sh[30:] *= 2.4                                                # 진짜 설정 ×2.4(흔한 비율 아님), 그 줄 순자산은 빈 칸
    na = nav * sh
    na[30] = np.nan
    sh[45] = 0.0                                                  # 좌수 0 줄(오류)
    _, df = _split_df(nav, sh, na=na)
    _, inf = R.fix_splits(df)
    assert inf["left"] == 0 and inf["zero_rows"] == 1 and inf["share_jumps"]


def test_paired_split_ratio_from_nav_row_and_lagged_aum_flow():
    nav = np.full(50, 20.0)
    sh = np.full(50, 1e6)
    nav[20:] *= 4.0
    sh[21:] = sh[21:] / 4.0 * 1.4                                 # 다음 줄 좌수 1:4 + 그날 40% 설정
    days, df = _split_df(nav, sh, na=np.full(50, 2e7))
    fx, inf = R.fix_splits(df)
    assert inf["fixed"] == [(str(days[21].date()), 4)]
    s = fx["shares"].to_numpy()
    assert math.log(s[21] / s[20]) == pytest.approx(math.log(1.4))   # 설정만 남음
    nav2 = np.full(50, 20.0)
    sh2 = np.full(50, 1e6)
    sh2[30:] *= 2.0                                               # 진짜 2배 설정인데 운용사가 순자산을 하루 늦게 적음
    na2 = nav2 * sh2
    na2[30] = na2[29]
    _, df2 = _split_df(nav2, sh2, na=na2)
    fx2, inf2 = R.fix_splits(df2)
    assert inf2["share_jumps"] and not inf2["units"] and fx2["shares"].iloc[29] == 1e6 and inf2["left"] == 0


def test_split_classification_never_uses_rows_after_feature_date():
    """T−2 날 좌수가 뛰고 NAV는 다음 줄에 뜀(짝 분할): 그날 판정은 뒤 줄을 봐야 하므로 그 설정은 비운다 → 자료를 T−2에서 자른 판과 결정이 같다."""
    raw = synth_raw(start="2005-01-03", end="2010-12-31", seed=9)
    d0 = R.build(raw)
    ends = R.month_end_pos(d0.days)
    T = ends[40]
    f = T - R.SH_LAG
    fday, nday = d0.days[f], d0.days[f + 1]
    g = raw["shares"]["SDS"].copy()
    g.loc[g["date"] >= fday, "shares"] /= 4                        # 좌수는 f에 1:4
    g.loc[g["date"] >= nday, "nav"] *= 4                           # NAV는 다음 줄에
    g["net_assets"] = g["shares"] * g["nav"]                       # 운용사 순자산도 같은 날 어긋남
    full = dict(raw, shares={**raw["shares"], "SDS": g})
    cut = dict(raw, shares={k: (v[v["date"] <= fday] if k in R.LONG2 + R.INV2 else v) for k, v in full["shares"].items()})
    a, b = R.build(full), R.build(cut)
    sa, sb = R.ssi(a), R.ssi(b)
    assert np.isnan(sa[T]) and np.isnan(sb[T])                     # 판정이 안 끝난 날 → 그 달 신호 없음(두 판 같음)
    assert sa.loc[:ends[39]].equals(sb.loc[:ends[39]])
    fl = R.flow_frame(a.sh[["SDS"]], a.bad[["SDS"]], 21, a.unsure[["SDS"]])["SDS"]
    assert abs(fl.iloc[f + 25]) < 0.2                              # 판정이 끝난 뒤에는 고친 값(가짜 설정 없음)


def test_build_skips_all_zero_share_ticker():
    raw = synth_raw(start="2005-01-03", end="2007-12-31", seed=10)
    g = raw["shares"]["XLB"].copy()
    g["shares"] = 0.0
    raw["shares"]["XLB"] = g
    d = R.build(raw)
    assert "XLB" not in d.sh


def test_leak_test_with_late_share_start_and_empty_ml_rows():
    raw = synth_raw(start="1999-01-04", end="2012-12-31", seed=11)
    for t, g in raw["shares"].items():
        raw["shares"][t] = g[g["date"] >= pd.Timestamp("2006-06-01")]      # 가격은 1999부터, 좌수는 2006 중반부터(실제 SSGA처럼)
    d = R.build(raw).cut(R.DISC_END)
    cs = [c for c in R.cells() if c["kind"] in ("low", "avoid", "abn", "ssi")]
    out = R.leak_test(d, cs, [], panel=list(R.SECTORS)[:12], n_dates=3)
    assert out["pass"] and all(x >= "2007-07" for x in out["dates"])                  # 결정이 있는 달에서 고름
    raw["shares"]["XBI"] = raw["shares"]["XLK"].assign(date=pd.bdate_range("2000-01-03", periods=len(raw["shares"]["XLK"])))
    d2 = R.build(raw).cut(R.DISC_END)                                                  # 패널 ETF 하나가 2000년부터여도
    out2 = R.leak_test(d2, cs, [], panel=["XBI"] + list(R.SECTORS)[:11], n_dates=3)
    assert out2["pass"] and all(x >= "2007-07" for x in out2["dates"])                # F·T1 첫 결정 뒤에서만 고름


def test_s2_t1_needs_no_nav_gap_and_reports_tallies():
    days = pd.bdate_range("2025-03-01", "2025-06-30")
    rows = []
    for code, name, close in (("TEST04", "가짜 미국S&P500", 101.0), ("TEST05", "가짜 CD금리액티브(합성)", 100.0)):
        for d_ in [pd.Timestamp("2020-01-02")] + list(days):
            rows.append({"date": d_, "code": code, "name": name, "close": close, "nav": 100.0, "value": 1e9, "index_name": None})
    out = R.s2_sectors(pd.DataFrame(rows))
    assert out["t1"]["pass"] and out["t1"]["sp500_tally"]["괴리0.3%"] == 0             # 괴리 1%여도 T1 실행 점검은 넘음(설계: 괴리 조건은 F·M 그릇에만)
