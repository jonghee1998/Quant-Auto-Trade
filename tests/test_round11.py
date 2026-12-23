"""11차(설계 #274) 발견 라운드: 합성 자료(켄 프렌치와 같은 모양)만, 인터넷 없음."""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from quant.forecast import round11 as R


def long(df: pd.DataFrame, section: str, freq: str) -> pd.DataFrame:
    s = df.stack(future_stack=True).dropna().reset_index()
    s.columns = ["date", "series", "value"]
    s["section"], s["freq"] = section, freq
    return s[["section", "freq", "date", "series", "value"]]


def synth_raw(end="2001-12-31", seed=0) -> dict:
    rng = np.random.default_rng(seed)
    days = pd.bdate_range("1926-07-01", end)
    T = len(days)
    mkt = rng.normal(0.0003, 0.01, T)
    rf = np.full(T, 0.0001)
    raw = {}
    f3 = pd.DataFrame({"Mkt-RF": mkt - rf, "SMB": rng.normal(0, 0.004, T), "HML": rng.normal(0, 0.004, T), "RF": rf}, index=days)
    raw["F-F_Research_Data_Factors_daily"] = long(f3, "main", "D")
    d63 = days[days >= "1963-07-01"]
    f5 = f3.loc[d63].assign(RMW=rng.normal(0, 0.003, len(d63)), CMA=rng.normal(0, 0.003, len(d63)))
    raw["F-F_Research_Data_5_Factors_2x3_daily"] = long(f5, "main", "D")
    dm = days[days >= "1926-11-03"]
    raw["F-F_Momentum_Factor_daily"] = long(pd.DataFrame({"Mom": rng.normal(0.0003, 0.006, len(dm))}, index=dm), "main", "D")
    for n in (10, 17, 30, 49):
        ind = pd.DataFrame(mkt[:, None] + rng.normal(0, 0.006, (T, n)), index=days, columns=[f"I{n}_{i:02d}" for i in range(n)])
        raw[f"{n}_Industry_Portfolios_daily"] = long(ind, R.VW_D, "D")
        mo = (1 + ind).groupby([ind.index.year, ind.index.month]).prod() - 1
        mo.index = pd.DatetimeIndex([pd.Timestamp(y, m, 1) + pd.offsets.MonthEnd(0) for y, m in mo.index])
        bm = pd.DataFrame(rng.uniform(0.3, 1.5, (len(range(1926, int(end[:4]) + 1)), n)), index=[pd.Timestamp(y, 12, 31) for y in range(1926, int(end[:4]) + 1)],
                          columns=ind.columns)
        raw[f"{n}_Industry_Portfolios"] = pd.concat([long(mo, R.VW_M, "M"), long(bm, R.BEME, "A")], ignore_index=True)
    for name, start in (("Portfolios_Formed_on_ME_Daily", "1926-07-01"), ("Portfolios_Formed_on_BE-ME_Daily", "1926-07-01"),
                        ("Portfolios_Formed_on_OP_Daily", "1963-07-01"), ("Portfolios_Formed_on_INV_Daily", "1963-07-01")):
        dd = days[days >= start]
        p = pd.DataFrame(mkt[days >= start][:, None] + rng.normal(0, 0.004, (len(dd), 3)), index=dd, columns=["Lo 30", "Med 40", "Hi 30"])
        raw[name] = long(p, R.VW_D, "D")
    cols = ["Lo PRIOR"] + [f"PRIOR {i}" for i in range(2, 10)] + ["Hi PRIOR"]
    raw["10_Portfolios_Prior_12_2_Daily"] = long(pd.DataFrame(mkt[days >= "1926-11-03"][:, None] + rng.normal(0, 0.005, (len(dm), 10)), index=dm, columns=cols), R.VW_D, "D")
    return raw


@pytest.fixture(scope="module")
def raw():
    return synth_raw(end="2000-06-30")


class _Fast:
    """테스트를 빠르게: 무거운 모델(부스팅·신경망) 대신 0을 내는 가짜(학습 시점·표본 규칙만 본다)."""
    def __init__(self, *a, **k):
        pass

    def fit(self, X, y):
        return self

    def predict(self, X):
        return np.zeros(len(X))


@pytest.fixture
def late(monkeypatch):
    """해마다 다시 학습하는 규칙(ML·HTV·HMM·매일 판)은 시작을 늦춰 몇 해만 돈다(규칙은 같고 기간만 짧다)."""
    orig = R.cell_start
    monkeypatch.setattr(R, "cell_start", lambda c: max(orig(c), pd.Timestamp("1994-01-01")) if c["id"] in ("G1_MLIND", "G2_MLSTY", "A7_HTV", "J1_HMM", "A2_IMOM_D") else orig(c))
    monkeypatch.setattr(R, "ML_FIRST", {k: max(v, pd.Timestamp("1994-01-01")) for k, v in R.ML_FIRST.items()})


@pytest.fixture(scope="module")
def data(raw):
    return R.build(raw)


def test_cells_match_design():
    cs = R.cells()
    assert len(cs) == R.ROUND_TRIALS == 266 and R.N_TRIALS == 641 and R.PREV_TRIALS == 375 and R.PLAN_ISSUE == 274
    assert len({c["hash"] for c in cs}) == 266 and R.cells_hash(cs) == R.cells_hash(R.cells())
    assert sum(c["id"] == "A1_IMOM" for c in cs) == 120 and sum(c["family"] == "G" for c in cs) == 24


def test_build_cuts_at_1999(data, raw):
    assert data.days.max() <= R.DISC_END and data.style.index.max() <= R.DISC_END
    with pytest.raises(R.DiscoveryCut):
        R.assert_cut(pd.Series(1.0, index=pd.DatetimeIndex(["2000-01-03"])))
    bm = data.bm[17]
    assert bm.index[0] == pd.Timestamp("1926-07-01") and all(i.month == 7 for i in bm.index)       # 연 BE/ME는 그해 7월부터만


CHEAP = ("A1_IMOM", "A3_IREV", "A5_ITSM", "B2_FTSM", "J3_CRASH")


def cheap_leaks(monkeypatch, n=3):
    orig, orig_all = R.leak_test, R.leak_test_all
    monkeypatch.setattr(R, "leak_test", lambda d: orig(d, n=n))
    monkeypatch.setattr(R, "leak_test_all", lambda d: orig_all(d, fast=2, slow=1, ids=CHEAP))


def test_data_gates_pass(raw, monkeypatch):
    cheap_leaks(monkeypatch)
    man = {f: {"sha256": "x", "vintage": "2026-12-03"} for f in R.FILES}
    g = R.data_gates(raw, man)
    assert g["pass"], {k: v for k, v in g.items() if isinstance(v, dict) and not v.get("pass")}
    d5 = next(v for k, v in g.items() if k.startswith("D5"))
    assert set(d5["모든 줄(판정 #280)"]["줄별"]) == set(CHEAP)


def test_d3_rule_from_judgment_280(raw, monkeypatch):
    """판정 #280: 중앙값 ≤ 0.05%p 그리고 ±0.5%p 안 ≥ 99.5%. 합성 자료는 달 = 일 곱이라 통과, 달 파일을 크게 흔들면 미달."""
    cheap_leaks(monkeypatch, n=2)
    man = {f: {"sha256": "x", "vintage": "2026-12-03"} for f in R.FILES}
    bad = dict(raw)
    x = raw["30_Industry_Portfolios"].copy()
    m = x["section"] == R.VW_M
    x.loc[m, "value"] = x.loc[m, "value"] + 0.002                         # 모든 달 0.2%p 어긋남 → 중앙값 문턱(0.05%p) 넘음
    bad["30_Industry_Portfolios"] = x
    g = R.data_gates(bad, man)
    d3 = next(v for k, v in g.items() if k.startswith("D3"))
    assert not d3["pass"] and d3["산업30"]["중앙값"] == pytest.approx(0.002, abs=1e-6) and d3["산업10"]["중앙값"] < 1e-9
    assert not g["pass"]


def test_monthly_and_lookback():
    days = pd.bdate_range("2000-01-03", "2000-04-28")
    r = pd.DataFrame({"a": 0.01}, index=days)
    m = R.monthly(r)
    assert len(m) == 4 and m.index[0] == days[days.month == 1][-1]
    assert R.lookback(m, 2).iloc[1, 0] == pytest.approx((1 + m.iloc[0, 0]) * (1 + m.iloc[1, 0]) - 1)
    assert np.isnan(R.lookback(m, "12-1").iloc[-1, 0])


def test_book_lag_and_cost():
    days = pd.bdate_range("2000-01-03", periods=6)
    Rr = pd.DataFrame({"a": [0.0, 0.0, 0.10, 0.0, 0.0, 0.0], "b": [0.0] * 6}, index=days)
    rf = pd.Series(0.0, index=days)
    nav, info = R.book(Rr, rf, {days[0]: {"a": 1.0}, days[2]: {"b": 1.0}}, days[1], 0.001, 0.0)
    assert nav.loc[days[1]] == pytest.approx(0.999)                       # d+1 종가에 사며 비용
    assert nav.loc[days[2]] == pytest.approx(0.999 * 1.10)                # 그다음 날 수익을 받는다
    assert nav.loc[days[3]] == pytest.approx(0.999 * 1.10 * (1 - 0.002))  # a→b: 판 쪽 + 산 쪽
    assert info["switches_per_year"] > 0


def test_signals_ignore_future_and_test_has_power(data):
    lt = R.leak_test(data, n=4)
    assert lt["same"] == 1.0 and lt["shifted_same"] < 1.0


def _fast_models(monkeypatch):
    from sklearn import ensemble, neural_network
    monkeypatch.setattr(ensemble, "HistGradientBoostingRegressor", _Fast)
    monkeypatch.setattr(neural_network, "MLPRegressor", _Fast)


def test_leak_test_every_rule(data, late, monkeypatch):
    """판정 #280 2번: 15줄 모두 — t 뒤를 흔들어도 t까지의 결정(ML은 네 모델 예측)이 같고, 빠른 규칙은 앞을 흔들면 달라진다."""
    _fast_models(monkeypatch)
    la = R.leak_test_all(data, fast=2, slow=1)
    ids = {c["id"] for c in R.cells()}
    assert set(la["줄별"]) == ids and len(ids) == 15
    for cid in ids:
        assert la["줄별"][cid]["same"] == 1.0 and la["줄별"][cid]["빈 결정"] == 0, (cid, la["줄별"][cid])
    assert la["힘(빠른 규칙 모아서)"] < 1.0


def test_leak_test_catches_planted_ml_leak(data, late, monkeypatch):
    """일부러 한 해 앞 라벨까지 학습하게 바꾸면(미래 누수) 검사가 잡아야 한다."""
    _fast_models(monkeypatch)
    orig = R._yearly_fits

    def leaky(dates, first, until=None):
        for Y, use, last in orig(dates, first, until):
            yield Y, use, last + pd.offsets.MonthEnd(12)                    # 라벨 끝을 1년 뒤로 = 미래를 본다
    monkeypatch.setattr(R, "_yearly_fits", leaky)
    la = R.leak_test_all(data, fast=2, slow=2, ids=("G1_MLIND",))
    assert la["줄별"]["G1_MLIND"]["same"] < 1.0


def test_book_cost_series_leg_fee_and_weights():
    days = pd.bdate_range("1962-12-26", periods=8)
    Rr = pd.DataFrame({"MOM": [0.0] * 8, "b": [0.0] * 8}, index=days)
    rf = pd.Series(0.0, index=days)
    dec = {days[0]: {"MOM": 1.0}, days[3]: {"b": 1.0}}
    cost = pd.Series(np.where(days < R.OLD_COST_END, 0.003, 0.001), index=days)
    nav, info = R.book(Rr, rf, dec, days[1], cost, 0.0, extra_fee={"MOM": 0.0252}, weights=True)
    assert nav.loc[days[1]] == pytest.approx(0.997)                       # 1962년 체결 = 비용 3배
    assert nav.loc[days[2]] == pytest.approx(0.997 * (1 - 0.0252 / 252))  # MOM 다리만 하루치 추가 보수
    v3 = 0.997 * (1 - 0.0252 / 252) ** 3                                 # 12-28·12-31·1963-01-01 사흘 들고
    assert nav.loc[days[4]] == pytest.approx(v3 * (1 - 0.002))            # 1963년 체결 = 기본 비용(판 쪽 + 산 쪽)
    w = info["weights"]
    assert w.loc[days[1], "MOM"] == pytest.approx(1.0) and w.loc[days[4], "b"] == pytest.approx(1.0) and w.loc[days[4], "MOM"] == 0


def test_sensitivity_variants_and_promotion(data, raw):
    """판정 #280 3번: 산업 칸은 ①(어긋남 달·달 파일)·② 비용, 스타일 칸은 ③ 다리 비용까지. 비용이 클수록 사슬 차이는 작아진다."""
    mgap = R.month_gap(raw, data)
    a1 = {"id": "A1_IMOM", "n": 10, "L": "12-1", "k": 3, "buf": 0}
    r = R.evaluate_cell(data, a1, {})
    out = R.sensitivity(data, a1, r["dec"], r["start"], mgap)
    s = out["변형"]
    assert {"비용 2배", "비용 3배", "1963년 전 비용 3배", "어긋남 큰 달을 시장으로", "산업 수익을 달 파일로"} == set(s)
    base = R.score(a1, r)["chain_diff"]
    assert base > s["비용 2배"]["chain_diff"] > s["비용 3배"]["chain_diff"]
    assert out["어긋남 큰 달 수"] == 0                                   # 합성 자료는 달 = 일 곱
    assert s["산업 수익을 달 파일로"]["chain_diff"] == pytest.approx(base, abs=1e-9)
    assert s["어긋남 큰 달을 시장으로"]["chain_diff"] == pytest.approx(base, abs=1e-9)
    assert out["모두 시장보다 나음"] == all(v["ok"] for v in s.values())
    b1 = {"id": "B1_SROT", "styles": 5, "L": 6, "k": 2, "buf": 0}
    rb = R.evaluate_cell(data, b1, {})
    outb = R.sensitivity(data, b1, rb["dec"], rb["start"], mgap)
    sb = outb["변형"]
    assert "MOM·SMALL 안쪽 교체 연 2%" in sb and "어긋남 큰 달을 시장으로" not in sb and outb["어긋남 큰 달 수"] is None
    assert sb["MOM·SMALL 안쪽 교체 연 2%"]["chain_diff"] <= sb["MOM·SMALL 안쪽 교체 연 1%"]["chain_diff"]


def test_gate_cells_rw_all_and_sens_filter(data):
    cs = [c for c in R.cells() if c["id"] in ("A1_IMOM", "B2_FTSM")][:6]
    rows, navs = {}, {}
    for c in cs:
        r = R.evaluate_cell(data, c, {})
        rows[c["name"]], navs[c["name"]] = R.score(c, r), r["nav"]
    bench = (1 + data.mkt.loc[R.DISC_START:]).cumprod()
    g = R.gate_cells(rows, navs, bench, cs, n_trials=641)
    assert g["rw_all"]["칸"] == 6 and g["n_trials"] == 641 and all("rw_all_p" in v for v in g["cells"].values())
    for v in g["cells"].values():                                          # 관문 통과를 꾸며 올리기 거르기만 본다
        v["pass"], v["dsr"] = True, 0.9
    g = R.promote_with(g, rows, cs, {cs[0]["name"]: {"변형": {}, "모두 시장보다 나음": True}})
    assert g["promote"] == [cs[0]["name"]]                                 # 민감도가 없거나 못한 칸은 안 올린다
    assert len(R.promote_with(g, rows, cs, None)["promote"]) == R.MAX_PER_ID   # 민감도 없이 부르면 예전처럼(한 줄 최대 3)


@pytest.mark.parametrize("cell", [
    {"id": "A1_IMOM", "n": 10, "L": "12-1", "k": 3, "buf": 1}, {"id": "A3_IREV", "n": 30, "k": 5}, {"id": "A4_52W", "n": 17, "k": 3},
    {"id": "A5_ITSM", "n": 10, "L": 6, "rest": "market"}, {"id": "A6_IVM", "n": 17, "mix": "vm", "k": 3},
    {"id": "B1_SROT", "styles": 7, "L": 6, "k": 2, "buf": 1}, {"id": "B2_FTSM", "factors": 5, "L": 12, "wt": "ivol"},
    {"id": "B3_FCS", "factors": 3, "L": 1, "k": 2}, {"id": "J2_DISP", "n": 49, "win": 3}, {"id": "J3_CRASH", "n": 10, "L": 6}])
def test_cheap_cells_evaluate(data, cell):
    r = R.evaluate_cell(data, cell, {})
    assert "error" not in r and r["start"] >= R.cell_start(cell) - pd.Timedelta(days=10)
    s = R.score(cell, r)
    assert s["n_windows"] > 100 and np.isfinite(s["chain_diff"]) and -1 < s["mdd"] <= 0
    if cell["id"] in ("B1_SROT", "B2_FTSM"):
        assert r["start"] >= pd.Timestamp("1964-06-25")                  # 수익성·투자 자료는 1963-07부터 → 1964-07 시작


def test_daily_swap_band(data, late):
    dec = R.daily_swap(data, {"id": "A2_IMOM_D", "n": 10, "L": 6, "band": 0.05, "k": 3})
    assert dec and all(len(w) == 3 for w in dec.values())
    few = R.daily_swap(data, {"id": "A2_IMOM_D", "n": 10, "L": 6, "band": 0.50, "k": 3})
    assert len(few) < len(dec)                                            # 띠가 넓으면 덜 바꾼다


def test_ml_purge_and_first_prediction(data, monkeypatch):
    seen = []
    from sklearn import ensemble, linear_model, neural_network
    monkeypatch.setattr(ensemble, "HistGradientBoostingRegressor", _Fast)
    monkeypatch.setattr(neural_network, "MLPRegressor", _Fast)
    orig = linear_model.Ridge.fit

    def spy(self, X, y):
        seen.append(len(y))
        return orig(self, X, y)
    monkeypatch.setattr(linear_model.Ridge, "fit", spy)
    pred = R._ml_predict(data, {"id": "G1_MLIND", "n": 17, "model": "ridge", "k": 3})
    first = pred.index.get_level_values(0).min()
    assert first >= pd.Timestamp("1946-12-01") and first <= pd.Timestamp("1946-12-31")     # 첫 예측은 1947-01을 맞히는 1946-12 말
    assert seen == sorted(seen)                                           # 확장 창: 해마다 학습 표본이 늘기만 한다
    dates = sorted(set(pred.index.get_level_values(0)))
    assert dates[-1] <= R.DISC_END


def test_htv_and_hmm_rules_move(data, late):
    h = R.htv_rule(data, {"id": "A7_HTV", "n": 30, "th": 0.0, "lam": 10.0})
    assert h and min(h) >= pd.Timestamp("1993-12-01")
    m = R.hmm_rule(data, {"id": "J1_HMM", "states": 2, "feat": "ret", "exit": 1.0}, {})
    assert m and set(next(iter(m.values()))) == {"MKT"}


class FakeStore:
    def __init__(self, raw, man):
        self.raw, self.j = raw, {"ff/manifest.json": man}

    def get_json(self, name, default=None):
        return self.j.get(name, default)

    def put_json(self, name, obj):
        self.j[name] = json.loads(json.dumps(obj, default=str))


def test_run_gates_only_never_locks(raw, monkeypatch, tmp_path):
    from quant.kr import oneshot
    man = {f: {"sha256": "x", "vintage": "2026-12-03"} for f in R.FILES}
    cheap_leaks(monkeypatch, n=2)
    monkeypatch.setattr(R, "load_raw", lambda store: (raw, man))
    monkeypatch.setattr(oneshot, "acquire", lambda *a, **k: (_ for _ in ()).throw(AssertionError("관문만인데 잠갔다")))
    assert R.run(object(), FakeStore(raw, man), ids={"R11_GATES"}, sha="t", out=tmp_path, log=lambda *_: None) == 0
    assert "규칙 수익 계산 없음" in (tmp_path / "r11.md").read_text()


def test_run_saves_cells_then_locks_then_measures(raw, monkeypatch, tmp_path):
    from quant.kr import oneshot
    man = {f: {"sha256": "x", "vintage": "2026-12-03"} for f in R.FILES}
    st = FakeStore(raw, man)
    order = []
    cheap_leaks(monkeypatch, n=2)
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setattr(R, "load_raw", lambda store: (raw, man))
    monkeypatch.setattr(oneshot, "taken", lambda conn, key: [])
    monkeypatch.setattr(oneshot, "acquire", lambda *a, **k: order.append(("lock", "lab/r11/cells.json" in st.j, k["data_version"])))

    def stop(*a, **k):
        order.append("measure")
        raise SystemExit("멈춤(테스트)")
    monkeypatch.setattr(R, "evaluate_cell", stop)
    with pytest.raises(SystemExit):
        R.run(object(), st, ids={"R11"}, sha="t", out=tmp_path, log=lambda *_: None)
    assert order[0][0] == "lock" and order[0][1] and order[0][2].startswith("cells:") and order[1] == "measure"
    assert len(st.j["lab/r11/cells.json"]["cells"]) == 266


def test_rerun_raises_n_and_writes_reason_first():
    class Cur:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def execute(self, q, p):
            self.p = p

        def fetchone(self):
            return (1,)

    class Conn:
        def cursor(self):
            return Cur()
    assert R.lock_count(Conn()) == 1 and R.lock_count(None) == 0
    meta = {"n_trials": R.PREV_TRIALS + R.ROUND_TRIALS * 2, "rerun": {"reason": "측정 코드 오류(테스트)", "run_no": 2}, "cells": 266}
    md = R.table(meta, {"pass": True})
    assert md.splitlines()[0].startswith("다시 잼(2번째): 측정 코드 오류(테스트)") and "907" in md.splitlines()[0]


def test_sensitivity_flags_big_gap_months(data, raw):
    """달 파일이 크게 다른 달에 든 산업이 있으면 그달은 시장 수익으로 바뀌고, '달 파일로' 판은 그만큼 수익이 달라진다."""
    a1 = {"id": "A1_IMOM", "n": 10, "L": "12-1", "k": 3, "buf": 0}
    r = R.evaluate_cell(data, a1, {})
    mgap = R.month_gap(raw, data)
    gp = mgap[10].copy()
    m = gp.index[(gp.index >= "1950-01-01") & (gp.index < "1951-01-01")]
    gp.loc[m] = 0.01                                                       # 1950년 열두 달 모든 산업 +1%p
    out = R.sensitivity(data, a1, r["dec"], r["start"], {10: gp})
    base = R.score(a1, r)["chain_diff"]
    assert out["어긋남 큰 달 수"] == 12
    assert out["변형"]["산업 수익을 달 파일로"]["chain_diff"] > base      # 든 산업이 달마다 +1%p
    assert out["변형"]["어긋남 큰 달을 시장으로"]["chain_diff"] != pytest.approx(base)
