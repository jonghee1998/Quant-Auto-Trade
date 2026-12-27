"""비용 검사(보고만): 비용 2배 · 1975-05 앞 체결 편도 0.50% · 체결 5거래일 늦춤. 합성 값만 — 가짜 수익·고정 환율·인터넷 없음."""
import types

import numpy as np
import pandas as pd
import pytest

import test_track_book as TB               # 같은 폴더의 합성 시세·종류표 재사용
import test_track_run as TRT
from quant.lab import household as HH
from quant.lab.household import Costs5
from quant.lab.track import book as B
from quant.lab.track import run as TR
from quant.lab.track import spec as SP
from quant.lab.track import windows3 as W3

D = pd.Timestamp
ZERO = Costs5(0.0, 0.0, 0.0)
CUT = (B.PRE1975_CUTOFF, B.PRE1975_FEE)
R_CAPITAL = B.R.CAPITAL
IDX70 = pd.bdate_range("1972-12-01", "1976-02-28")
IDX70 = IDX70[~((IDX70.month == 1) & (IDX70.day == 1))]            # 구간 1973-01-02 ~ 1975-12-31, 환율 없음(2000년 전)
S70, E70 = D("1973-01-02"), D("1975-12-31")


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.delenv("TK_RERUN", raising=False)
    monkeypatch.delenv("LAB_COST_CHECKS", raising=False)
    monkeypatch.setattr(SP, "REGISTRY", {})


def _flip(d):                                                       # 매달 A와 B를 번갈아 고르는 합성 결정
    return {"SPX": 0, "A": 3, "B": -1} if d.month % 2 else {"SPX": 0, "A": -1, "B": 3}


def _res(**kw):
    rets = TB.frame(TB.IDX, ["A", "B"], {("2010-02-10", "A"): 0.05, ("2010-06-10", "B"): -0.04})
    return TB.run(rets, _flip, 0, 1, costs=kw.pop("costs", Costs5()), fee_gap=0.0, **kw)


# ---------------------------------------------------------------- book.py
def test_defaults_unchanged_run_window():                           # (완료 1)
    a = _res()
    b = _res()
    assert a["liq"] == b["liq"] and a["trades"] == b["trades"] and a["swaps"] == b["swaps"] > 0
    rets = TB.frame(TB.IDX, ["A", "B"], {("2010-02-10", "A"): 0.05, ("2010-06-10", "B"): -0.04})
    c = B.run_window(rets, TB.FLAT_FX, None, TB.S10, TB.E10, _flip, 0, 1, "M", TB.kind_of, costs=Costs5(), fee_gap=0.0, fee_before=None, delay=0)
    assert c["liq"] == a["liq"] and c["trades"] == a["trades"]          # 새 인자를 기본값으로 명시해도 같다


def test_zero_cost_x2_and_delay0_equal_default():                   # (완료 1)
    base = _res(costs=ZERO)
    x2 = _res(costs=ZERO.scaled(2))
    assert x2["liq"] == base["liq"] and x2["trades"] == base["trades"]
    rets = TB.frame(TB.IDX, ["A", "B"], {("2010-02-10", "A"): 0.05})
    d0 = B.run_window(rets, TB.FLAT_FX, None, TB.S10, TB.E10, _flip, 0, 1, "M", TB.kind_of, costs=ZERO, fee_gap=0.0, delay=0)
    assert d0["liq"] == B.run_window(rets, TB.FLAT_FX, None, TB.S10, TB.E10, _flip, 0, 1, "M", TB.kind_of, costs=ZERO, fee_gap=0.0)["liq"]
    assert _res(costs=Costs5().scaled(2))["liq"] < _res(costs=Costs5())["liq"]       # 비용이 있으면 2배가 더 깎는다


def test_pre1975_fee_only_on_trades_before_cutoff(monkeypatch):     # (완료 1)
    seen = []
    for name in ("buy", "sell"):
        inner = getattr(HH.Household, name)

        def spy(self, b, t, amt, px, rate, d, *a, _inner=inner, **k):
            seen.append((pd.Timestamp(d), self.c.fee))
            return _inner(self, b, t, amt, px, rate, d, *a, **k)
        monkeypatch.setattr(HH.Household, name, spy)
    rets = pd.DataFrame(0.0, index=IDX70, columns=["SPX", "A", "B"])
    B.run_window(rets, None, None, S70, E70, _flip, 0, 1, "M", TB.kind_of, costs=Costs5(), fee_gap=0.0, fee_before=CUT)
    before = [f for d, f in seen if d < CUT[0]]
    after = [f for d, f in seen if d >= CUT[0]]
    assert before and after
    assert set(before) == {0.005} and set(after) == {Costs5().fee}       # 앞 거래에만 0.50%, 그 날짜(5-01) 이후는 기본
    assert D("1975-04-30") < CUT[0] <= D("1975-05-01")


def test_pre1975_charges_more_and_slippage_stays():
    rets = pd.DataFrame(0.0, index=IDX70, columns=["SPX", "A", "B"])
    kw = dict(costs=Costs5(), fee_gap=0.0)
    plain = B.run_window(rets, None, None, S70, E70, _flip, 0, 1, "M", TB.kind_of, **kw)
    pre = B.run_window(rets, None, None, S70, E70, _flip, 0, 1, "M", TB.kind_of, fee_before=CUT, **kw)
    assert pre["liq"] < plain["liq"]
    late = pd.DataFrame(0.0, index=pd.bdate_range("1975-12-01", "1979-02-28"), columns=["SPX", "A", "B"])   # 1976~1978: 1975-05 뒤만
    s, e = D("1976-01-02"), D("1978-12-29")
    a = B.run_window(late, None, None, s, e, _flip, 0, 1, "M", TB.kind_of, **kw)
    b = B.run_window(late, None, None, s, e, _flip, 0, 1, "M", TB.kind_of, fee_before=CUT, **kw)
    assert a["liq"] == b["liq"]                                          # 1975-05 뒤 구간은 그대로
    assert B.bench_window(rets, None, None, S70, E70, costs=Costs5(), fee_before=CUT) < B.bench_window(rets, None, None, S70, E70, costs=Costs5())


def test_delay5_fills_five_sessions_later_and_clamps_to_last_day():  # (완료 1)
    idx = list(TB.IDX)
    rets = TB.frame(TB.IDX, ["A", "B"], {("2010-02-01", "A"): 0.10})
    sc = lambda d: {"SPX": 0, "B": 3, "A": -1} if d >= D("2010-01-29") else {"SPX": 0, "A": 3, "B": 1}
    now = TB.run(rets, sc, 0, 1, costs=ZERO)
    late = B.run_window(rets, TB.FLAT_FX, None, TB.S10, TB.E10, sc, 0, 1, "M", TB.kind_of, costs=ZERO, fee_gap=0.0, delay=5)
    assert TB.tr(now, "sell", "A")[0]["date"] == D("2010-02-01")
    want = idx[idx.index(D("2010-02-01")) + 5]
    assert TB.tr(late, "sell", "A")[0]["date"] == want and TB.tr(late, "buy", "B")[0]["date"] == want and want == D("2010-02-08")
    # 구간 끝을 넘는 체결은 마지막 날에: 12-26 손절 표시 → 늦춤 없으면 12-27, 5거래일 늦추면 끝 날(12-31)로 당겨짐, 손절 기록은 한 번
    r2 = TB.frame(TB.IDX, ["A"], {("2012-12-26", "A"): -0.15})
    dec = lambda d: {"SPX": 0, "A": 3}
    a = B.run_window(r2, TB.FLAT_FX, None, TB.S10, TB.E10, dec, 0, 1, "M", TB.kind_of, costs=ZERO, fee_gap=0.0)
    b = B.run_window(r2, TB.FLAT_FX, None, TB.S10, TB.E10, dec, 0, 1, "M", TB.kind_of, costs=ZERO, fee_gap=0.0, delay=5)
    assert TB.tr(a, "sell", "A")[0]["date"] == D("2012-12-27")
    assert TB.tr(b, "sell", "A")[0]["date"] == D("2012-12-31") and len(b["stops"]) == 1 and b["stops"][0]["sold"] == D("2012-12-31")


def test_delay_pending_same_slot_superseded_and_not_restopped():
    rets = TB.frame(TB.IDX, ["A", "B"], {("2010-02-24", "A"): -0.15})
    dec = lambda d: {"SPX": 0, "A": 3, "B": 2}
    res = B.run_window(rets, TB.FLAT_FX, None, TB.S10, TB.E10, dec, 0, 1, "M", TB.kind_of, costs=ZERO, fee_gap=0.0, delay=5)
    idx = list(TB.IDX)
    due = idx[idx.index(D("2010-02-26")) + 1 + 5]                       # 02-26 교체 결정이 02-24 손절 대기를 덮는다
    assert [s["date"] for s in res["stops"]] == [D("2010-02-24"), D("2010-02-26")]       # 02-25에는 다시 손절 표시하지 않는다(02-26은 교체일 기록)
    assert [t["date"] for t in res["trades"] if t["side"] == "sell"] == [due]       # 칸 하나에 체결은 한 번
    assert [t["date"] for t in TB.tr(res, "buy", "B")] == [due]


def test_delay_recovered_stop_is_cancelled_by_keep_decision():
    rets = TB.frame(TB.IDX, ["A", "B"], {("2010-02-24", "A"): -0.15, ("2010-02-25", "A"): 0.16})
    dec = lambda d: {"SPX": 0, "A": 3, "B": 2}
    kw = dict(costs=ZERO, fee_gap=0.0)
    now = B.run_window(rets, TB.FLAT_FX, None, TB.S10, TB.E10, dec, 0, 1, "M", TB.kind_of, **kw)
    late = B.run_window(rets, TB.FLAT_FX, None, TB.S10, TB.E10, dec, 0, 1, "M", TB.kind_of, delay=5, **kw)
    assert [t["date"] for t in TB.tr(now, "sell", "A")] == [D("2010-02-25")]          # 늦춤 없음: 손절은 다음 날 체결(기존 동작)
    assert TB.tr(late, "sell", "A") == [] and len(TB.tr(late, "buy", "A")) == 1       # 교체일에 A를 '유지'로 정하면 옛 손절 대기는 취소 — 왕복 매매 없음


def test_delay_two_slots_never_hold_same_asset():
    rets = TB.frame(TB.IDX, ["A", "B", "C", "D"], {("2010-02-24", "A"): -0.15, ("2010-02-25", "A"): 0.16})
    dec = lambda d: ({"SPX": 0, "B": 5, "A": 4, "D": 3, "C": -1} if d >= D("2010-02-26") else {"SPX": 0, "A": 5, "C": 4, "B": -1, "D": -1})
    res = B.run_window(rets, TB.FLAT_FX, None, TB.S10, TB.E10, dec, 0, 2, "M", TB.kind_of, costs=ZERO, fee_gap=0.0, delay=5)
    held = {}
    for t in res["trades"]:                                                           # 날짜 순으로 칸별 보유를 따라가 한 자산이 두 번 겹쳐 들어가는지 본다
        held[t["ticker"]] = held.get(t["ticker"], 0) + (1 if t["side"] == "buy" else -1)
        assert held[t["ticker"]] <= 1
    assert len(TB.tr(res, "buy", "B")) == 1


def test_bad_delay_fails_closed():
    rets = TB.frame(TB.IDX, ["A"])
    for bad in (-1, 1.5):
        with pytest.raises(ValueError):
            B.run_window(rets, TB.FLAT_FX, None, TB.S10, TB.E10, lambda d: {"SPX": 0}, 0, 1, "M", TB.kind_of, costs=ZERO, delay=bad)


# ---------------------------------------------------------------- 통계 도우미
def _tbl(n=6, y0=1970):
    return [{"year": y0 + i, "strat": 0.1, "bench": 0.0, "diff": 0.1 + 0.01 * i} for i in range(n)]


def test_cost_stat_none_when_table_empty_or_nonfinite():
    base = [r["year"] for r in _tbl()]
    ok = TR._cost_stat(_tbl(), None, base)
    assert ok["mean"] == pytest.approx(0.125) and ok["nw_t"] is not None
    assert TR._cost_stat([], None, base) is None
    assert TR._cost_stat(_tbl(), "ValueError", base) is None
    bad = _tbl()
    bad[2]["diff"] = float("nan")
    assert TR._cost_stat(bad, None, base) is None
    assert TR._cost_stat(_tbl(4), None, base) is None                  # 기본보다 구간이 모자라면 모름


def test_cost_checks_env_switch(monkeypatch):
    assert TR._cost_checks_on()
    for v, want in (("", True), ("  ", True), ("1", True), ("0", False), (" 0 ", False)):
        monkeypatch.setenv("LAB_COST_CHECKS", v)
        assert TR._cost_checks_on() is want


def test_cost_checks_time_budget_skips_rest(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(TR, "time", types.SimpleNamespace(monotonic=lambda: clock[0]))

    def fake(*a, **k):
        clock[0] += 2.0
        return _tbl(), None
    monkeypatch.setattr(TR, "_safe_table", fake)
    spec = TRT.mk()
    out, errs = TR._cost_checks(spec, None, None, None, {}, "disc", ("M", None), {}, _tbl(), base_sec=1.0)
    assert out["x2"] is not None and out["pre1975"] is not None and out["delay5"] is None    # 한도 3초: 앞 둘만
    assert errs == {"cost_delay5": "TimeBudget"}
    clock[0] = 0.0
    out2, errs2 = TR._cost_checks(spec, None, None, None, {}, "disc", ("M", None), {}, _tbl(), base_sec=None)
    assert all(v is not None for v in out2.values()) and errs2 == {}


# ---------------------------------------------------------------- 실행 경로(탐색·확인)
def _disc(monkeypatch, tmp_path, env=None):
    if env is not None:
        monkeypatch.setenv("LAB_COST_CHECKS", env)
    SP.REGISTRY.clear()
    TRT.register(monkeypatch, TRT.mk())
    TRT.patch_load(monkeypatch, TRT.disc_frame())
    conn, store = TRT.FakeConn(), TRT.FakeStore()
    code = TRT.run(conn, store, ["TK_RULE_1"], "disc", tmp_path)
    return code, store.puts["lab/track/TK_RULE_1/disc.json"], conn


def test_pre1975_none_when_no_window_starts_before_cutoff(monkeypatch, tmp_path):     # (완료 1)
    code, js, _ = _disc(monkeypatch, tmp_path)
    cc = js["cells"]["TK_RULE_1_M_rule"]["report_only"]["cost_checks"]
    assert code == 0 and cc["pre1975"] is None                        # 합성 탐색은 1997년 시작
    assert cc["x2"]["mean"] is not None and cc["delay5"]["mean"] is not None and set(cc["x2"]) == {"mean", "nw_t"}
    assert "cost_pre1975" not in js["cells"]["TK_RULE_1_M_rule"]["report_only"]["errors"]
    md = (tmp_path / "track-TK_RULE_1-disc.md").read_text(encoding="utf-8")
    assert "비용 검사 평균 차이(보고만)" in md


def test_cost_checks_off_leaves_default_run_unchanged(monkeypatch, tmp_path):     # (완료 2)
    code1, on, conn1 = _disc(monkeypatch, tmp_path)
    code0, off, conn0 = _disc(monkeypatch, tmp_path, env="0")
    c_on, c_off = on["cells"]["TK_RULE_1_M_rule"], off["cells"]["TK_RULE_1_M_rule"]
    assert "cost_checks" in c_on["report_only"] and "cost_checks" not in c_off["report_only"]
    drop = lambda c: {k: v for k, v in c.items() if k not in ("report_only", "elapsed_sec")}
    assert code0 == code1 == 0 and all(drop(on["cells"][n]) == drop(off["cells"][n]) for n in on["cells"])
    ro_on = {k: v for k, v in c_on["report_only"].items() if k != "cost_checks"}
    assert ro_on == c_off["report_only"]
    assert (on["promising_cells"], on["complete"], on["n_trials"]) == (off["promising_cells"], off["complete"], off["n_trials"])
    assert len(conn1.results()) == len(conn0.results()) > 0                # 장부 줄 수 불변


def test_cost_checks_failure_is_none_and_not_fatal(monkeypatch, tmp_path):     # (완료 2)
    inner = W3.table

    def table(*a, **k):
        if k.get("costs") is not None or k.get("fee_before") or k.get("delay"):
            raise RuntimeError("가짜 실패")
        return inner(*a, **k)
    monkeypatch.setattr(W3, "table", table)
    code, js, _ = _disc(monkeypatch, tmp_path)
    c = js["cells"]["TK_RULE_1_M_rule"]
    cc = c["report_only"]["cost_checks"]
    assert code == 0 and cc == {"x2": None, "pre1975": None, "delay5": None}
    assert c["report_only"]["errors"]["cost_x2"] == "RuntimeError" and c["report_only"]["errors"]["cost_delay5"] == "RuntimeError"
    assert c["error"] is None and js["complete"] is True and c["mean"] is not None   # 판정·완료에 안 씀


def _oos(monkeypatch, tmp_path):
    SP.REGISTRY.clear()
    TRT.register(monkeypatch, TRT.oos_spec())
    TRT.patch_load(monkeypatch, TRT.oos_frame())
    conn, store = TRT.FakeConn(), TRT.FakeStore(disc=TRT.prom_json())
    code = TRT.run(conn, store, ["TK_RULE_1"], "oos", tmp_path)
    return code, store.puts["lab/track/TK_RULE_1/oos.json"]


def test_oos_cost_checks_failure_does_not_fail_run(monkeypatch, tmp_path):     # (완료 2)
    code, js = _oos(monkeypatch, tmp_path)
    c = js["cells"]["TK_RULE_1_M_rule"]
    cc = c["report_only"]["bowl"]["cost_checks"]
    assert cc["x2"]["mean"] is not None and cc["delay5"]["mean"] is not None and cc["pre1975"] is None      # 확인(2000년~)엔 1975 앞 체결이 없다
    inner = W3.table

    def table(*a, **k):
        if k.get("costs") is not None or k.get("fee_before") or k.get("delay"):
            raise RuntimeError("가짜 실패")
        return inner(*a, **k)
    monkeypatch.setattr(W3, "table", table)
    code2, js2 = _oos(monkeypatch, tmp_path)
    c2 = js2["cells"]["TK_RULE_1_M_rule"]
    assert c2["report_only"]["bowl"]["cost_checks"] == {"x2": None, "pre1975": None, "delay5": None}
    assert (code2, js2["pass"], c2["pass"], c2["status"], c2["us_bowl"], c2["errors"]) == (code, js["pass"], c["pass"], c["status"], c["us_bowl"], c["errors"])


# ---------------------------------------------------------------- 실행 경로가 실제로 조건을 적용하는지
def _spec70():
    def sc(d, data, knobs, model):
        return {"SPX": 0.5, TRT.BOWL: 0.9 if d.month % 2 else 0.1}            # 매달 그릇과 SPX를 번갈아 → 교체가 생긴다
    return TRT.mk(n_e=1, score=sc, first_year=1973)


def _frame70():
    rng = np.random.default_rng(7)
    return pd.DataFrame({"SPX": rng.normal(0.0004, 0.008, len(IDX70)), TRT.BOWL: rng.normal(0.0002, 0.009, len(IDX70))}, index=IDX70)


def _direct(spec, rets, **kw):
    """book 함수를 직접 불러 구한 (전략 − 기준) 구간 차이 — run.py 경로와 따로 계산한다."""
    a, z = B.window_bounds(rets.index, [1973])[0]
    sc = lambda d: spec.score(d, None, None, None)
    strat = B.annualized(B.run_window(rets, None, None, a, z, sc, spec.n_e, spec.n_s, "M", TR._kind_fn(spec), costs=kw.get("costs"), fee_before=kw.get("fee_before"), delay=kw.get("delay", 0))["liq"])
    bench = B.annualized(B.bench_window(rets, None, None, a, z, costs=kw.get("costs"), fee_before=kw.get("fee_before")))
    return strat - bench


def test_cost_checks_apply_the_conditions_on_real_path():                   # (완료 1)
    spec, rets = _spec70(), _frame70()
    base_tbl, err = TR._safe_table(spec, rets, None, None, {}, "disc", ("M", None), {})
    assert err is None and [r["year"] for r in base_tbl] == [1973]
    cc, errs = TR._cost_checks(spec, rets, None, None, {}, "disc", ("M", None), {}, base_tbl)
    assert errs == {}
    base = base_tbl[0]["diff"]
    want = {"x2": _direct(spec, rets, costs=Costs5().scaled(2)), "pre1975": _direct(spec, rets, fee_before=CUT), "delay5": _direct(spec, rets, delay=5)}
    for k, v in want.items():
        assert cc[k]["mean"] == pytest.approx(v, rel=1e-12) and abs(v - base) > 1e-6, k          # 직접 계산과 같고 기본과는 다르다
    assert B.annualized(1.0) is not None


def test_pre1975_boundary_first_start_year(monkeypatch):
    cur = [None]
    monkeypatch.setattr(TR, "_safe_table", lambda *a, **k: (cur[0], None))
    spec = TRT.mk()
    cur[0] = _tbl(4, 1974)
    out74, _ = TR._cost_checks(spec, None, None, None, {}, "disc", ("M", None), {}, cur[0])
    cur[0] = _tbl(4, 1975)
    out75, errs75 = TR._cost_checks(spec, None, None, None, {}, "disc", ("M", None), {}, cur[0])
    assert out74["pre1975"] is not None and out75["pre1975"] is None and "cost_pre1975" not in errs75
    assert out75["x2"] is not None and out75["delay5"] is not None


def test_bench_liquidation_uses_default_fee_after_cutoff():
    rets = pd.DataFrame(0.0, index=IDX70, columns=["SPX", "A", "B"])
    c = Costs5()
    got = B.bench_window(rets, None, None, S70, E70, costs=c, fee_before=CUT)
    want = R_CAPITAL / (1 + 0.005 + c.slippage) * (1 - c.fee - c.slippage)       # 매수만 0.50%, 1975-12 청산은 기본 수수료
    assert got == pytest.approx(want, rel=1e-12)


# ---------------------------------------------------------------- 시간 한도가 실행 경로에 이어졌는지
def _slow(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(TR, "time", types.SimpleNamespace(monotonic=lambda: clock[0], sleep=lambda s: None))
    inner = TR._safe_table

    def slow(*a, **k):
        if k.get("cost_kw"):
            clock[0] += 100.0                                                  # 비용 검사만 느리게(기본 실행은 0초)
        return inner(*a, **k)
    monkeypatch.setattr(TR, "_safe_table", slow)


def test_disc_time_budget_reaches_cost_checks(monkeypatch, tmp_path):
    _slow(monkeypatch)
    code, js, _ = _disc(monkeypatch, tmp_path)
    ro = js["cells"]["TK_RULE_1_M_rule"]["report_only"]
    assert code == 0 and ro["cost_checks"]["x2"] is not None and ro["cost_checks"]["delay5"] is None
    assert ro["errors"]["cost_delay5"] == "TimeBudget" and js["complete"] is True


def test_oos_time_budget_reaches_cost_checks(monkeypatch, tmp_path):
    _slow(monkeypatch)
    code, js = _oos(monkeypatch, tmp_path)
    ro = js["cells"]["TK_RULE_1_M_rule"]["report_only"]["bowl"]
    assert code == 0 and ro["cost_checks"]["x2"] is not None and ro["cost_checks"]["delay5"] is None
    assert ro["errors"]["cost_delay5"] == "TimeBudget"
