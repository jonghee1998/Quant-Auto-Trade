"""12차(설계 #290) 발견 라운드: 합성 자료(실러·FRED·켄 프렌치와 같은 모양)만, 인터넷 없음."""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from quant.forecast import round12 as R


def _long(df: pd.DataFrame) -> pd.DataFrame:
    s = df.stack(future_stack=True).dropna().reset_index()
    s.columns = ["date", "series", "value"]
    return s


def synth_raw(end_year: int = 2001, seed: int = 0) -> dict:
    """실러 달 표(이익·배당·CPI는 기준 달 사이를 직선으로 이어 그음 = 미래가 섞인 보간), FRED 월 금리, 켄 프렌치 일 팩터."""
    rng = np.random.default_rng(seed)
    months = pd.date_range("1871-01-01", f"{end_year}-12-01", freq="MS")
    n = len(months)
    P = 4 * np.exp(np.cumsum(rng.normal(0.004, 0.04, n)))
    base = 0.4 * np.exp(np.cumsum(rng.normal(0.003, 0.03, n)))
    anc = [i for i, m in enumerate(months) if (m.month == 12 if m.year < 1926 else m.month in (3, 6, 9, 12))]
    E = np.interp(np.arange(n), anc, base[anc])
    D = 0.6 * np.interp(np.arange(n), anc, base[anc] * np.exp(rng.normal(0, 0.05, len(anc))))
    canc = [i for i, m in enumerate(months) if (m.month == 12 if m.year < 1913 else True)]
    cbase = 10 * np.exp(np.cumsum(rng.normal(0.002, 0.01, n)))
    CPI = np.interp(np.arange(n), canc, cbase[canc])
    sh = pd.DataFrame({"P": P, "D": D, "E": E, "CPI": CPI}, index=months)
    sh["CAPE"] = R.shiller_cape(sh)
    fm = months[months >= "1919-01-01"]
    aaa = np.clip(5 + np.cumsum(rng.normal(0, 0.12, len(fm))), 1.0, 15.0)
    baa = aaa + np.clip(1.2 + np.cumsum(rng.normal(0, 0.05, len(fm))), 0.3, 5.0)
    fred = {"AAA": pd.Series(aaa, index=fm), "BAA": pd.Series(baa, index=fm)}
    tm = months[months >= "1934-01-01"]
    fred["TB3MS"] = pd.Series(np.clip(2 + np.cumsum(rng.normal(0, 0.15, len(tm))), 0.05, 15.0), index=tm)
    gm = months[months >= "1953-04-01"]
    fred["GS10"] = pd.Series(np.clip(3 + np.cumsum(rng.normal(0, 0.12, len(gm))), 1.0, 15.0), index=gm)
    bt = R.par_return(fred["GS10"], 10) + 1
    sh["BOND_TR"] = bt.shift(-1).reindex(months)                           # 실러처럼 t → t+1 구간을 t에 적는다
    raw = {"shiller": _long(sh)}
    for s_, v in fred.items():
        df = v.rename("value").reset_index().rename(columns={"index": "date"})
        df["series"], df["release_date"] = s_, df["date"] + pd.Timedelta(days=45)
        raw[f"fred_{s_}"] = df[["date", "series", "value", "release_date"]]
    days = pd.bdate_range("1926-07-01", f"{end_year}-12-31")
    T = len(days)
    kf = pd.DataFrame({"Mkt-RF": rng.normal(0.0003, 0.01, T), "SMB": rng.normal(0, 0.004, T), "HML": rng.normal(0, 0.004, T), "RF": np.full(T, 0.00012)}, index=days)
    k = kf.stack().reset_index()
    k.columns = ["date", "series", "value"]
    k["section"], k["freq"] = "main", "D"
    raw[R.KF] = k[["section", "freq", "date", "series", "value"]]
    return raw


@pytest.fixture(scope="module")
def raw():
    return synth_raw()


@pytest.fixture(scope="module")
def data(raw):
    return R.build(raw)


class _Fast:
    def __init__(self, *a, **k):
        pass

    def fit(self, X, y):
        self.m = float(np.mean(y))
        return self

    def predict(self, X):
        return np.full(len(X), self.m)


@pytest.fixture
def fast_ml(monkeypatch):
    """무거운 모델(부스팅·신경망·CNN)은 가짜로, 첫 예측은 1994로(규칙·학습 창은 같고 기간만 짧다)."""
    from sklearn import ensemble, neural_network
    monkeypatch.setattr(ensemble, "HistGradientBoostingRegressor", _Fast)
    monkeypatch.setattr(neural_network, "MLPRegressor", _Fast)
    monkeypatch.setattr(R, "_cnn_fit_predict", lambda Xtr, ytr, Xte, seed: np.full(len(Xte), float(np.mean(ytr)) + 0.001 * Xte[:, 0, -1]))
    monkeypatch.setattr(R, "G3_FIRST", pd.Timestamp("1994-01-01"))


def test_cells_match_design():
    cs = R.cells()
    assert len(cs) == R.ROUND_TRIALS == 84 and R.PREV_TRIALS == 641 and R.PLAN_ISSUE == 290
    assert sum(c["family"] == "C" for c in cs) == 74 and sum(c["id"] == "G3_MLTIME" for c in cs) == 10
    count = {}
    for c in cs:
        count[c["id"]] = count.get(c["id"], 0) + 1
    assert count == {"C1_CAPE": 12, "C2_DY": 8, "C3_ECY": 8, "C4_FED": 6, "C5_VT": 12, "C6_TREND": 4, "C7_CRED": 8, "C8_TERM": 8,
                     "C9_INFL": 4, "C10_VOTE": 4, "G3_MLTIME": 10}
    assert len({c["hash"] for c in cs}) == 84 and R.cells_hash(cs) == R.cells_hash(R.cells())


def test_build_cuts_at_1999(data):
    assert data.days.max() <= R.DISC_END and data.sh.index.max() <= R.DISC_END and data.fred.index.max() <= R.DISC_END
    with pytest.raises(R.DiscoveryCut):
        R.assert_cut(pd.Series(1.0, index=pd.DatetimeIndex(["2000-01-03"])))


def _p(o: int) -> pd.Period:
    return pd.Period(ordinal=o, freq="M")


def test_known_dates_hide_interpolated_future(data):
    """6월 결정은 그해 12월 이익(1926년 전)을 못 보고, 보간된 달 값도 안 쓴다. 1926년부터는 3월 이익을 7월 말부터."""
    K = {k: R.Known(v) for k, v in R.known_table(data).items()}
    jun = pd.Period("1900-06", "M").ordinal
    v, o = K["E"].latest(jun)
    assert _p(o) == pd.Period("1899-12", "M")      # 1899-12 값은 1900-06 말부터
    assert _p(K["E"].latest(jun - 1)[1]) == pd.Period("1898-12", "M")
    assert _p(K["E"].latest(pd.Period("1950-07", "M").ordinal)[1]) == pd.Period("1950-03", "M")
    assert _p(K["E"].latest(pd.Period("1950-06", "M").ordinal)[1]) == pd.Period("1949-12", "M")
    assert _p(K["CPI"].latest(pd.Period("1905-01", "M").ordinal)[1]) == pd.Period("1903-12", "M")   # 1904-12는 1905-02 말부터
    assert _p(K["CPI"].latest(pd.Period("1950-05", "M").ordinal)[1]) == pd.Period("1950-04", "M")
    assert _p(K["LONG"].latest(pd.Period("1953-05", "M").ordinal)[1]) == pd.Period("1953-04", "M")


def test_signals_ignore_unknown_values(data):
    """그해 12월(미래) 이익과 보간 달을 바꿔도 6월 말 CAPE·배당수익률은 같다."""
    S = R.signals(data)
    d2 = R._perturb(data, np.random.default_rng(1), unknown_at=pd.Period("1910-06", "M"))
    S2 = R.signals(d2)
    t = pd.Period("1910-06", "M")
    for c in ("CAPE", "DY", "EP", "INFL12", "CAPE_pct"):
        assert S.loc[t, c] == pytest.approx(S2.loc[t, c], nan_ok=True), c


def test_par_bond_constant_yield_returns_coupon():
    y = pd.Series([5.0, 5.0, 5.0, 6.0], index=pd.date_range("1960-01-01", periods=4, freq="MS"))
    r = R.par_return(y, 10)
    assert r.iloc[1] == pytest.approx(0.05 / 12) and r.iloc[2] == pytest.approx(0.05 / 12)
    assert r.iloc[3] < 0                                                    # 금리가 오르면 값이 떨어진다


def test_bond_leg_uses_next_average_interval(data):
    A = R.assets(data)
    Rm = R.bond_monthly(data.fred)
    k = pd.Period("1960-05", "M")
    got = float(np.prod(1 + A["BOND"][A.index.to_period("M") == k]) - 1)
    assert got == pytest.approx(Rm.loc[k + 1])                             # 5월에 든 국채는 R(6월) = 5월 평균 → 6월 평균
    assert A.index.max() <= R.EVAL_END


def test_structure_check(data):
    S = R.signals(data)
    allin = {t: {"EQ": 1.0} for t in R.decisions(data, S, {"id": "C1_CAPE", "q": 0.8, "dest": "cash", "amt": 1.0})}
    first, last = pd.Period("1927-01", "M"), R.per(R.EVAL_END)
    assert R.structure(allin, first, last) == 0.0
    out = {t: {} for t in allin}
    assert R.structure(out, first, last) == 1.0
    one = dict(allin)
    one[sorted(one)[600]] = {"BOND": 1.0}                                   # 한 달만 빠지면 그 달을 품은 12구간만
    assert 0 < R.structure(one, first, last) < 0.02


def test_decisions_weights(data):
    S = R.signals(data)
    for cell, want in (({"id": "C1_CAPE", "q": 0.0, "dest": "bond", "amt": 0.5}, {"EQ": 0.5, "BOND": 0.5}),
                       ({"id": "C1_CAPE", "q": 0.0, "dest": "cash", "amt": 1.0}, {}),
                       ({"id": "C9_INFL", "q": 0.0, "dest": "cash", "amt": 0.5}, {"EQ": 0.5})):
        dec = R.decisions(data, S, cell)
        late = [w for t, w in dec.items() if t.year == 1960]
        assert late and all(w == want for w in late)
    dec = R.decisions(data, S, {"id": "C8_TERM", "rule": "p10", "dest": "cash", "amt": 1.0})
    assert min(dec) == pd.Timestamp("1926-12-31") and max(dec) <= pd.Timestamp("1999-10-31")
    assert all(w == {"EQ": 1.0} for t, w in dec.items() if t.year < 1930)   # 백분위 역사(120달)가 모자라면 시장 100%


def test_g3_purge_and_embargo(data, fast_ml, monkeypatch):
    seen = []
    orig = R._prep

    def spy(Xtr, Xte):
        if len(Xte) <= 12:
            seen.append((Xtr.index.max(), Xte.index.min()))
        return orig(Xtr, Xte)
    monkeypatch.setattr(R, "_prep", spy)
    P = R.g3_predict(R.signals(data), data)
    assert set(P) == set(R.MODELS) and P["avg"].index.min() == pd.Period("1993-12", "M") and P["avg"].index.max() == pd.Period("1999-10", "M")
    eq = seen[0::2]
    bd = seen[1::2]
    assert all(tr <= te - 2 for tr, te in eq)                              # 주식 라벨(T+1)은 전년 11월까지 → T ≤ 전년 10월
    assert all(tr <= te - 4 for tr, te in bd)                              # 국채 라벨 R(T+2)는 T+3 달 말에 앎 → T ≤ 전년 8월


def test_leak_test_passes_with_power(data, fast_ml):
    lt = R.leak_test(data, fast=2, slow=1, ids=("C1_CAPE", "C3_ECY", "C5_VT", "C8_TERM", "C10_VOTE", "G3_MLTIME"))
    for cid, v in lt["줄별"].items():
        assert v["t 뒤"] == 1.0 and v["모르던 값"] == 1.0 and v["빈 결정"] == 0, (cid, v)
    assert lt["pass"] and lt["힘(빠른 규칙 모아서)"] < 1.0


def test_leak_test_catches_known_date_violation(data, monkeypatch):
    """이익을 '관측 달에 바로 안다'로 잘못 바꾸면(보간 미래 값 누수) '모르던 값' 검사가 잡는다."""
    orig = R.known_table

    def leaky(d):
        t = orig(d)
        e = d.sh["E"].dropna()
        o = pd.PeriodIndex(e.index, freq="M")
        t["E"] = pd.DataFrame({"o": o, "v": e.to_numpy(float), "k": o})
        return t
    monkeypatch.setattr(R, "known_table", leaky)
    lt = R.leak_test(data, fast=3, slow=1, ids=("C1_CAPE",))
    assert lt["줄별"]["C1_CAPE"]["모르던 값"] < 1.0 and not lt["pass"]


def test_evaluate_score_selection_robustness(data):
    S = R.signals(data)
    A = R.assets(data)
    cell = {"id": "C7_CRED", "q": 0.8, "dest": "bond", "amt": 0.5}
    dec = R.decisions(data, S, cell)
    nav, info, start = R.book(data, A, dec, R.cost_series(data))
    bench = R.bench_of(data, A, start)
    mw = R.month_weights(dec, pd.period_range(R.per(start), R.per(R.EVAL_END), freq="M"))
    s = R.score(nav, bench, start, info, mw)
    assert s["n_windows"] > 800 and 0 <= s["off_share"] <= 1 and np.isfinite(s["chain_diff_no_gd"])
    sel = R.selection(data, A, dec, nav, start)
    assert {"alpha", "alpha_t", "vs_mix", "mix_eq"} <= set(sel) and 0.5 <= sel["mix_eq"] <= 1
    rob = R.robustness(data, A, dec, start, bench, cell, s["switches_per_year"])
    assert set(rob) == {"breakeven", "late_1m", "old_cost_x2", "moved", "ok"}


def _cheap_leak(monkeypatch):
    orig = R.leak_test
    monkeypatch.setattr(R, "leak_test", lambda d: orig(d, fast=2, slow=1, ids=("C1_CAPE", "C8_TERM")))


def test_data_gates_pass(raw, monkeypatch):
    _cheap_leak(monkeypatch)
    g = R.data_gates(raw, {})
    assert g["pass"], {k: v for k, v in g.items() if isinstance(v, dict) and not v.get("pass")}
    z4 = next(v for k, v in g.items() if k.startswith("Z4"))
    assert z4["GS10판 vs 실러 BOND_TR 상관(같은 구간)"] > 0.99 and z4["참고: 이름표 그대로 맞춘 상관"] < 0.9


def test_data_gates_fail_on_bad_release_lag(raw, monkeypatch):
    _cheap_leak(monkeypatch)
    bad = dict(raw)
    f = raw["fred_BAA"].copy()
    f["release_date"] = f["date"] + pd.Timedelta(days=5)
    bad["fred_BAA"] = f
    g = R.data_gates(bad, {})
    assert not g["pass"] and not next(v for k, v in g.items() if k.startswith("Z3"))["pass"]


class FakeStore:
    def __init__(self):
        self.j = {}

    def put_json(self, k, v):
        self.j[k] = json.loads(json.dumps(v, default=str))

    def get_json(self, k, default=None):
        return self.j.get(k, default)


def test_run_gates_only_never_locks(raw, monkeypatch, tmp_path):
    from quant.kr import oneshot
    _cheap_leak(monkeypatch)
    monkeypatch.setattr(R, "load_raw", lambda store: (raw, {"longrun": {}, "ff": {}}))
    monkeypatch.setattr(oneshot, "acquire", lambda *a, **k: (_ for _ in ()).throw(AssertionError("관문만인데 잠갔다")))
    assert R.run(object(), FakeStore(), ids={"R12_GATES"}, sha="t", out=tmp_path, log=lambda *_: None) == 0
    assert "규칙 수익 계산 없음" in (tmp_path / "r12.md").read_text()


def test_run_structure_then_lock_then_measure(raw, fast_ml, monkeypatch, tmp_path):
    from quant.kr import oneshot
    _cheap_leak(monkeypatch)
    st = FakeStore()
    order = []
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setattr(R, "load_raw", lambda store: (raw, {"longrun": {}, "ff": {}}))
    monkeypatch.setattr(oneshot, "taken", lambda conn, key: [])
    monkeypatch.setattr(oneshot, "acquire", lambda *a, **k: order.append(("lock", "lab/r12/cells.json" in st.j, k["data_version"])))

    def stop(*a, **k):
        order.append("measure")
        raise SystemExit("멈춤(테스트)")
    monkeypatch.setattr(R, "score", stop)
    with pytest.raises(SystemExit):
        R.run(object(), st, ids={"R12"}, sha="t", out=tmp_path, log=lambda *_: None)
    assert order[0][0] == "lock" and order[0][1] and order[0][2].startswith("cells:") and order[1] == "measure"
    saved = st.j["lab/r12/cells.json"]
    assert len(saved["cells"]) == 84 and len(saved["structure"]) == 84
    assert set(saved["excluded"]) == {n for n, v in saved["structure"].items() if v < R.STRUCT_BAR}


def test_diag_reports_cost_free_and_bond_brackets(raw, fast_ml, monkeypatch, tmp_path):
    from quant.kr import oneshot
    monkeypatch.setattr(R, "load_raw", lambda store: (raw, {"longrun": {}, "ff": {}}))
    monkeypatch.setattr(oneshot, "acquire", lambda *a, **k: (_ for _ in ()).throw(AssertionError("진단인데 잠갔다")))
    assert R.run(None, FakeStore(), ids={"R12_DIAG"}, sha="t", out=tmp_path, log=lambda *_: None) == 0
    rows = json.loads((tmp_path / "r12_diag.json").read_text())
    assert len(rows) == 16
    g = [v for k, v in rows.items() if k.startswith("G3")]
    c = [v for k, v in rows.items() if k.startswith("C")]
    assert all({"보통", "비용·보수 0", "1975-05 이후만"} <= set(v) for v in g)
    assert all(v["비용·보수 0"] >= v["보통"] - 1e-12 for v in g)              # 비용을 빼면 나빠질 수 없다
    assert all({"보통", "국채 반 달 이른 판"} == set(v) for v in c)
