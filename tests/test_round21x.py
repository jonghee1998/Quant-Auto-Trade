"""21차 실행 판 검산 R21X(판정 #561 ②) — 합성 켄 프렌치 자료·합성 ETF 가격만, 인터넷·DB 없음."""
from __future__ import annotations

import json
import math

import numpy as np
import pandas as pd
import pytest

from quant.forecast import round21 as R
from quant.forecast import round21x as X
from tests.test_round21 import MAN, FakeStore, synth_raw

LAST = pd.Timestamp("2005-12-30")
BOWLS = ["HITEC", "ENRGY", "MONEY", "MANUF", "BIGVAL", "U"]
TICKERS = ("QQQ", "XLE", "XLF", "XLI", "SPY")
SCHD_FIRST = pd.Timestamp("2003-03-03")


def synth_etf(first="2000-06-01", schd_first=SCHD_FIRST, seed=3) -> dict:
    days = pd.bdate_range(first, LAST)
    rng = np.random.default_rng(seed)
    out = {t: pd.Series(100 * np.exp(np.cumsum(rng.normal(0.0002 * (i + 1), 0.01, len(days)))), index=days)
           for i, t in enumerate(TICKERS)}
    sd = pd.bdate_range(max(pd.Timestamp(schd_first), days[0]), LAST)
    out["SCHD"] = pd.Series(50 * np.exp(np.cumsum(rng.normal(0.0003, 0.008, len(sd)))), index=sd)
    return out


@pytest.fixture(scope="module")
def raw():
    return synth_raw(end="2005-12-31", seed=1)


@pytest.fixture(scope="module")
def data(raw):
    return R.build(raw, end=LAST)


@pytest.fixture(scope="module")
def etf():
    return synth_etf()


@pytest.fixture(scope="module")
def ef(etf):
    return X.etf_frame(etf, BOWLS, last=LAST)


def _store(promote=True, confirm=True):
    st = FakeStore()
    if promote:
        st.puts["lab/r21/promote.json"] = {"name": "V1_VMT", "cell": R.cells()[0], "bowls": BOWLS}
    if confirm is not None:
        st.puts["lab/r21/confirm.json"] = {"name": "V1_VMT", "pass": confirm}
    return st


class FakeConn:
    def commit(self):
        pass


def _patch(monkeypatch, raw, etf, order, *, taken=()):
    from quant.kr import oneshot
    import quant.kr.run as KR
    import quant.lab.registry as REG
    monkeypatch.delenv("R21_RERUN", raising=False)
    monkeypatch.setattr(R, "LAST", LAST)
    monkeypatch.setattr(R, "load_raw", lambda conn, store: {"ff": raw, "manifest": MAN, "kr": None, "fx": pd.Series(dtype=float)})
    monkeypatch.setattr(R, "load_etf", lambda conn, store: etf)
    monkeypatch.setattr(oneshot, "taken", lambda conn, key: list(taken))
    monkeypatch.setattr(oneshot, "acquire", lambda conn, key, **k: order.append(("acquire", key)))
    monkeypatch.setattr(KR, "fresh_conn", lambda old=None: (order.append(("fresh",)), old)[1])

    class Reg:
        def __init__(self, conn):
            pass

        def add(self, e):
            order.append(("reg", e.strategy, e.period, e.data_version))
    monkeypatch.setattr(REG, "DbRegistry", Reg)


def _go(st, tmp_path, conn=None):
    meta = {"plan_issue": 556, "round": 21, "code_version": "t", "n_trials": R.PREV_TRIALS}
    return X.run_exec(conn, st, sha="t", out=tmp_path, log=print, meta=meta)


def _acq(order):
    return [o[1] for o in order if o[0] == "acquire"]


# ---------------------------------------------------------------- 1~3 돌리지 않음·잠김

def test_module_exports():
    assert callable(X.run_exec) and callable(X.exec_rows) and callable(X.late_x)


def test_no_promotion_returns_0_without_lock(raw, etf, monkeypatch, tmp_path):
    order = []
    _patch(monkeypatch, raw, etf, order)
    assert _go(_store(promote=False), tmp_path) == 0
    assert _acq(order) == [] and not (tmp_path / "r21x.md").exists()
    st = _store(promote=False)
    st.puts["lab/r21/promote.json"] = {"name": "V0_MT", "bowls": BOWLS}          # V1_VMT 가 아닌 이름도 돌리지 않음
    assert _go(st, tmp_path) == 0 and _acq(order) == []


def test_confirm_missing_or_failed_returns_0_without_lock(raw, etf, monkeypatch, tmp_path):
    order = []
    _patch(monkeypatch, raw, etf, order)
    assert _go(_store(confirm=None), tmp_path) == 0
    assert _go(_store(confirm=False), tmp_path) == 0
    assert _acq(order) == [] and not (tmp_path / "r21x.md").exists()


def test_already_locked_without_reason_exits(raw, etf, monkeypatch, tmp_path):
    order = []
    _patch(monkeypatch, raw, etf, order, taken=["R21X_LOCK"])
    with pytest.raises(SystemExit):
        _go(_store(), tmp_path)
    assert _acq(order) == []


# ---------------------------------------------------------------- 4~6 잠그기 전 자료 검사

def _pre_lock_unknown(monkeypatch, raw, etf, tmp_path, want):
    order = []
    _patch(monkeypatch, raw, etf, order)
    st = _store()
    assert _go(st, tmp_path) == 1
    assert _acq(order) == []
    ex = st.puts["lab/r21/exec.json"]
    assert ex["open_ok"] is False and want in ex["why"]
    md = (tmp_path / "r21x.md").read_text()
    assert "모름 → 장부를 열지 않음" in md.splitlines()[0] and want in md
    assert (tmp_path / "r21x.json").exists()
    return ex


def test_missing_xle_is_unknown_before_lock(raw, etf, monkeypatch, tmp_path):
    _pre_lock_unknown(monkeypatch, raw, {k: v for k, v in etf.items() if k != "XLE"}, tmp_path, "가격 없음")
    ex = _pre_lock_unknown(monkeypatch, raw, etf | {"XLE": pd.Series(dtype=float)}, tmp_path, "가격 없음")   # 길이 0
    assert "XLE" in ex["why"]


def test_missing_schd_is_unknown_before_lock(raw, etf, monkeypatch, tmp_path):
    ex = _pre_lock_unknown(monkeypatch, raw, {k: v for k, v in etf.items() if k != "SCHD"}, tmp_path, "가격 없음")
    assert "SCHD" in ex["why"]


def test_one_gap_day_is_unknown_before_lock(raw, etf, monkeypatch, tmp_path):
    q = etf["QQQ"].drop(pd.Timestamp("2003-06-11"))
    ex = _pre_lock_unknown(monkeypatch, raw, etf | {"QQQ": q}, tmp_path, "ETF 수익 빈 날")
    assert ex["holes"] == {"HITEC": 1, "ENRGY": 0, "MONEY": 0, "MANUF": 0, "BIGVAL": 0, "U": 0}
    # 2002-01-01 앞 빈 날은 검사하지 않는다(규칙 7 (가): 2002-01~LAST 안만)
    early = etf["QQQ"].drop(pd.Timestamp("2001-06-11"))
    assert X.etf_frame(etf | {"QQQ": early}, BOWLS, last=LAST)["why"] is None


# ---------------------------------------------------------------- 7 정상 · 13 다시 잼 · 14 round21.run 경로

def test_normal_run_locks_once_then_writes(raw, etf, monkeypatch, tmp_path):
    order = []
    _patch(monkeypatch, raw, etf, order)
    st = _store()
    assert R.run(FakeConn(), st, ids={"R21X"}, sha="t", out=tmp_path) == 0
    assert _acq(order) == ["R21X"]
    kinds = [o[0] for o in order]
    assert kinds.index("fresh") < kinds.index("acquire")                       # fresh_conn → acquire
    assert kinds[kinds.index("acquire") + 1:].index("fresh") < kinds[kinds.index("acquire") + 1:].index("reg")   # fresh_conn → DbRegistry
    reg = [o for o in order if o[0] == "reg"]
    assert reg == [("reg", "R21X_V1_VMT", "valid", "2002-01~2025-06(실행 가능한 신호)")]
    ex = st.puts["lab/r21/exec.json"]
    assert isinstance(ex["chain_diff"], float) and math.isfinite(ex["chain_diff"])
    assert ex["open_ok"] == (ex["chain_diff"] > 0) and ex["plan"] == 556 and ex["name"] == "V1_VMT"
    assert ex["verdict"] == ("장부를 열 수 있음(사람 결정)" if ex["open_ok"] else "장부를 열지 않음")
    js = json.loads((tmp_path / "r21x.json").read_text())
    assert js["meta"]["n_trials"] == 678                                        # round21.run 이 넘긴 676 을 덮어씀
    md = (tmp_path / "r21x.md").read_text()
    assert md.splitlines()[0].startswith("# 21차 실행 판 검산(R21X)") and ex["verdict"] in md.splitlines()[0]
    r = js["result"]
    assert r["first_decision"] and r["vs_r21c_etf_report"] == pytest.approx(ex["chain_diff"] - 0.0158)


def test_rerun_same_result_and_reason_first_line(raw, etf, monkeypatch, tmp_path):
    order = []
    _patch(monkeypatch, raw, etf, order, taken=["R21X_LOCK"])
    monkeypatch.setenv("R21_RERUN", "테스트 다시 잼")
    st = _store()
    assert _go(st, tmp_path) == 0
    a = st.puts["lab/r21/exec.json"]["chain_diff"]
    assert _go(st, tmp_path) == 0
    assert st.puts["lab/r21/exec.json"]["chain_diff"] == a and _acq(order) == ["R21X", "R21X"]
    assert (tmp_path / "r21x.md").read_text().splitlines()[0] == "다시 잼: 테스트 다시 잼"


def test_round21_run_r21x_goes_only_to_run_exec(raw, etf, monkeypatch, tmp_path):
    order = []
    _patch(monkeypatch, raw, etf, order)

    def boom(*a, **k):
        raise AssertionError("원래 21차 경로를 불렀다")
    for f in ("gates_all", "precheck", "score_frames", "run_confirm"):
        monkeypatch.setattr(R, f, boom)
    assert R.run(None, _store(), ids={"R21X"}, sha="t", out=tmp_path) == 0
    assert _acq(order) == ["R21X"] and (tmp_path / "r21x.md").exists() and not (tmp_path / "r21.md").exists()


def test_round21_run_r21c_still_goes_to_confirm(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(X, "run_exec", lambda *a, **k: (_ for _ in ()).throw(AssertionError("R21C 가 R21X 로 감")))
    monkeypatch.setattr(R, "run_confirm", lambda conn, store, **k: (seen.append(k["meta"]["n_trials"]), 0)[1])
    assert R.run(None, FakeStore(), ids={"R21C"}, sha="t", out=tmp_path) == 0
    assert seen == [676]


# ---------------------------------------------------------------- 12 잠근 뒤 모름

def test_after_lock_nan_inf_is_unknown_and_keeps_lock(raw, etf, monkeypatch, tmp_path):
    for bad in (float("nan"), float("inf")):
        order = []
        _patch(monkeypatch, raw, etf, order)
        monkeypatch.setattr(R, "chain_diff", lambda *a, _b=bad, **k: _b)
        st = _store()
        assert _go(st, tmp_path, conn=FakeConn()) == 1
        assert _acq(order) == ["R21X"]
        ex = st.puts["lab/r21/exec.json"]
        assert ex["open_ok"] is False and "모름" in ex["verdict"] and ex["chain_diff"] is None
        assert "모름" in (tmp_path / "r21x.md").read_text().splitlines()[0]
        assert [o[1] for o in order if o[0] == "reg"] == ["R21X_V1_VMT"]          # 모름도 기록


def test_after_lock_exception_is_unknown_without_message(raw, etf, monkeypatch, tmp_path, capsys):
    order = []
    _patch(monkeypatch, raw, etf, order)
    st = _store()
    st.puts["lab/r21/exec.json"] = {"open_ok": True, "chain_diff": 0.01}       # 앞 회차 값이 남아 있어도 덮어씀
    real = X.exec_rows

    def boom(*a, **k):
        raise RuntimeError("비밀값-XYZ-123")
    monkeypatch.setattr(X, "exec_rows", boom)
    assert _go(st, tmp_path) == 1
    assert _acq(order) == ["R21X"]
    ex = st.puts["lab/r21/exec.json"]
    assert ex == {"plan": 556, "name": "V1_VMT", "chain_diff": None, "open_ok": False, "verdict": "모름 → 장부를 열지 않음",
                  "why": "RuntimeError"}
    out = capsys.readouterr().out
    for txt in (out, (tmp_path / "r21x.md").read_text(), (tmp_path / "r21x.json").read_text()):
        assert "비밀값-XYZ-123" not in txt
    assert "모름" in (tmp_path / "r21x.md").read_text().splitlines()[0]
    # 잠금은 남아 있으므로 이유 없이 다시 부르면 멈춘다
    from quant.kr import oneshot
    monkeypatch.setattr(oneshot, "taken", lambda conn, key: ["R21X_LOCK"])
    with pytest.raises(SystemExit):
        _go(st, tmp_path)
    monkeypatch.setattr(X, "exec_rows", real)
    monkeypatch.setenv("R21_RERUN", "예외 고침")
    assert _go(st, tmp_path) == 0
    assert _acq(order) == ["R21X", "R21X"] and isinstance(st.puts["lab/r21/exec.json"]["chain_diff"], float)


def test_verdict_fail_closed():
    for v in (None, float("nan"), float("inf"), float("-inf")):
        assert X._verdict(v) == (False, "모름 → 장부를 열지 않음")
    assert X._verdict(0.0) == (False, "장부를 열지 않음")
    assert X._verdict(-0.001) == (False, "장부를 열지 않음")
    assert X._verdict(0.001) == (True, "장부를 열 수 있음(사람 결정)")


def test_exec_rows_no_decision_is_unknown(data, etf):
    e = X.etf_frame(etf, ["HITEC", "U"], last=LAST)
    r = X.exec_rows(data, e, ["HITEC", "U"], last=LAST)                         # 자격 그릇이 3개가 될 수 없음
    assert r["first_decision"] is None and r["open_ok"] is False and r["verdict"] == "모름 → 장부를 열지 않음"


# ---------------------------------------------------------------- 8 미래 자료 · 9 늦춤

def _frames(e, x):
    return X.exec_frames(e["R"], x, e["P"], last=LAST)


def _same_frames(a, b, t):
    ka, kb = [k for k in a if k <= t], [k for k in b if k <= t]
    return ka == kb and all(np.allclose(a[k][["v", "m", "r"]].to_numpy(float), b[k][["v", "m", "r"]].to_numpy(float), equal_nan=True)
                            and a[k]["elig"].equals(b[k]["elig"]) for k in ka)


def test_future_data_does_not_change_decisions_and_lag_has_power(data, etf, ef):
    rng = np.random.default_rng(7)
    xl = X.late_x(data.x)
    base = _frames(ef, xl)
    T = pd.Timestamp("2004-04-30")
    assert T in base
    pert = {}
    for k, p in etf.items():
        q = p.copy()
        m = q.index > T
        q[m] = q[m] * np.exp(np.cumsum(rng.normal(0, 0.05, int(m.sum()))))
        pert[k] = q
    e2 = X.etf_frame(pert, BOWLS, last=LAST)
    x2 = data.x.copy()
    late_after = (pd.DatetimeIndex(x2.index) + pd.DateOffset(months=6)) > T
    x2.loc[late_after] = x2.loc[late_after] + rng.normal(0, 3, x2.loc[late_after].shape)
    fr2 = _frames(e2, X.late_x(x2))
    assert _same_frames(base, fr2, T)
    d1 = R.sleeve_decisions(R.scores(base, ["v", "m", "r"], BOWLS))
    d2 = R.sleeve_decisions(R.scores(fr2, ["v", "m", "r"], BOWLS))
    assert R._same_dec(d1, d2, T)
    assert not _same_frames(base, fr2, LAST)                                    # 바꾼 값이 T 뒤에는 실제로 쓰였다(헛검사 아님)
    kf = _frames(ef, X.late_x(data.x, months=0))                                # 늦추지 않은 판 → 어떤 결정 날 v 가 다름(힘)
    assert any(not np.allclose(base[t]["v"].to_numpy(float), kf[t]["v"].to_numpy(float), equal_nan=True) for t in base)


def _v_used(e, x, row_col, row_date, T):
    """x 의 (row_date, row_col) 값이 결정 T 의 v 에 쓰였나 = 그 줄을 뺀 판과 v 가 다른가."""
    a = _frames(e, X.late_x(x))[T].at[row_col, "v"]
    b = _frames(e, X.late_x(x.drop(index=row_date)))[T].at[row_col, "v"]
    assert not (math.isnan(a) or math.isnan(b))
    return not math.isclose(a, b)


def _xtab(col, dates):
    rng = np.random.default_rng(11)
    return pd.DataFrame({col: rng.normal(0, 0.3, len(dates))}, index=pd.DatetimeIndex(dates))


def _dec(ef, y, m):
    ds = [t for t in ef["R"].index if t.year == y and t.month == m]
    return ds[-1]


def test_annual_bm_used_from_next_january(ef):
    x = _xtab("HITEC", [pd.Timestamp(y, 7, 1) for y in range(1985, 2005)])
    row = pd.Timestamp(2003, 7, 1)
    assert not _v_used(ef, x, "HITEC", row, _dec(ef, 2003, 7))
    assert not _v_used(ef, x, "HITEC", row, _dec(ef, 2003, 10))
    assert _v_used(ef, x, "HITEC", row, _dec(ef, 2004, 1))
    assert X.late_x(x).index[-2] == pd.Timestamp(2004, 1, 1)


def test_bigval_monthly_bm_weekday_vs_weekend(ef):
    x = _xtab("BIGVAL", [pd.Timestamp(y, 7, 31) for y in range(1985, 2005)])
    wk, we = pd.Timestamp(2004, 7, 31), pd.Timestamp(2003, 7, 31)
    assert (wk + pd.DateOffset(months=6)).weekday() < 5                          # 2005-01-31 월요일
    assert (we + pd.DateOffset(months=6)).weekday() >= 5                         # 2004-01-31 토요일
    # 평일: 그 1월 마지막 거래일 결정에서 쓰임, 7·10월에는 안 쓰임
    assert _dec(ef, 2005, 1) == wk + pd.DateOffset(months=6)
    assert not _v_used(ef, x, "BIGVAL", wk, _dec(ef, 2004, 7))
    assert not _v_used(ef, x, "BIGVAL", wk, _dec(ef, 2004, 10))
    assert _v_used(ef, x, "BIGVAL", wk, _dec(ef, 2005, 1))
    # 주말: 1월 결정(1월 30일 금)에는 안 쓰이고 4월 결정부터
    assert _dec(ef, 2004, 1) < we + pd.DateOffset(months=6)
    assert not _v_used(ef, x, "BIGVAL", we, _dec(ef, 2003, 7))
    assert not _v_used(ef, x, "BIGVAL", we, _dec(ef, 2003, 10))
    assert not _v_used(ef, x, "BIGVAL", we, _dec(ef, 2004, 1))
    assert _v_used(ef, x, "BIGVAL", we, _dec(ef, 2004, 4))


# ---------------------------------------------------------------- 10 첫 결정 전 · 11 SCHD 상장 전

def test_before_first_decision_book_is_spy(data):
    etf = synth_etf(first="2002-01-02", schd_first="2002-01-02", seed=5)
    e = X.etf_frame(etf, BOWLS, last=LAST)
    r = X.exec_rows(data, e, BOWLS, last=LAST)
    fd = pd.Timestamp(r["first_decision"])
    assert fd >= pd.Timestamp("2003-01-01")                                     # 12-1 모멘텀이 쌓인 뒤에야 자격
    nav = r["_nav"]
    spy = etf["SPY"]
    seg = nav.loc[:fd]
    assert seg.index[0] == spy.index[1]                                         # 2002 첫 거래일 앞 날이 없으면 첫날 열고 다음 날부터
    np.testing.assert_allclose(seg.to_numpy(), (spy.loc[seg.index] / spy.loc[seg.index[0]]).to_numpy(), rtol=1e-12)
    after = nav.loc[fd:].iloc[2:30]
    assert not np.allclose(after.to_numpy(), (spy.loc[after.index] / spy.loc[seg.index[0]]).to_numpy())   # 첫 결정 뒤에는 그릇으로


def test_bigval_not_eligible_before_schd(data, ef):
    r = X.exec_rows(data, ef, BOWLS, last=LAST)
    fr = r["_frames"]
    before = [t for t in fr if t < SCHD_FIRST]
    assert before and all(not fr[t].at["BIGVAL", "elig"] for t in before)
    for w in r["_weights"]:
        assert float(w.loc[:SCHD_FIRST, "BIGVAL"].abs().max()) == 0.0
    assert any(fr[t].at["BIGVAL", "elig"] for t in fr if t > pd.Timestamp("2004-06-01"))   # 상장 뒤 모멘텀이 쌓이면 자격


def test_no_return_on_decision_day_is_not_eligible(data, ef):
    T = pd.Timestamp("2004-10-29")
    base = _frames(ef, X.late_x(data.x))
    assert base[T].at["HITEC", "elig"]
    R2 = ef["R"].copy()
    R2.loc[T, "HITEC"] = np.nan                                                 # 규칙 5: 결정 날 ETF 수익이 있어야 자격
    f = X.exec_frames(R2, X.late_x(data.x), ef["P"], last=LAST)[T]
    assert math.isnan(f.at["HITEC", "r"]) and not f.at["HITEC", "elig"]
