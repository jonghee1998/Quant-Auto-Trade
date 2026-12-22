"""11차 판정 #287 진단(시도 0): 합성 자료만, 인터넷 없음."""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from quant.forecast import round11 as R
from quant.forecast import round11_diag as D
from test_round11 import synth_raw


@pytest.fixture(scope="module")
def data():
    return R.build(synth_raw(end="2000-06-30", seed=3))


def test_hold_baseline_rebalances_each_june(data):
    start = pd.Timestamp("1964-07-01")
    dec = D.hold_decisions(data, start)
    ks = sorted(dec)
    assert ks[0] < start and all(k.month == 6 for k in ks[1:]) and len(ks) >= 30
    assert all(w == {a: 0.2 for a in D.LEGS} for w in dec.values())


def test_delay_moves_execution_k_days(data):
    days = data.days
    t = days[1000]
    out = D.delayed({t: {"MOM": 1.0}}, days, 5)
    (t2,) = out
    assert days.searchsorted(t2) == 1004                                   # 신호 날 +4 → book이 +5에 체결


def test_breakeven_brackets_zero(data):
    c = D.CELLS[1]
    dec = R.decisions(data, c, {})
    start = data.days[data.days.searchsorted(min(dec)) + 1]
    U = R.universe_frame(data, c)
    mkt = (1 + data.mkt.loc[start:]).cumprod()
    be = D.breakeven(U, data, dec, start, R.fee_of(c), mkt)
    if be not in (None, 0.0):
        lo = D.chain_vs(R.book(U, data.rf, dec, start, be * 0.8, R.fee_of(c))[0], mkt, start)
        hi = D.chain_vs(R.book(U, data.rf, dec, start, be * 1.2, R.fee_of(c))[0], mkt, start)
        assert lo > 0 > hi


def test_diagnose_rules_and_report(data, monkeypatch, tmp_path):
    rows = D.diagnose(data)
    assert list(rows) == [D.name(c) for c in D.CELLS]
    for n, r in rows.items():
        a = r["회귀"]
        assert set(a["기울기"]) == {"MKT", "SMB", "HML", "MOM", "RMW", "CMA"} and a["달"] > 300
        assert r["12차로"] == (not r["이유"])
        if a["남는 이득(연)"] < D.ALPHA_BAR:
            assert any("기울이기" in w for w in r["이유"])
    monkeypatch.setattr(D, "ALPHA_BAR", 1.0)                               # 문턱을 터무니없이 올리면 모두 닫힌다
    assert not any(r["12차로"] for r in D.diagnose(data).values())
    leak = {"pass": True, "A1·B2(30날)": {"same": 1.0}, "모든 줄": {"줄별": {"B3_FCS": {"same": 1.0}}, "힘(빠른 규칙 모아서)": 0.2}}
    md = D.table({"code_version": "t", "vintage": ["2026-12-02"], "elapsed_s": 1}, rows, leak)
    assert "판정 #287" in md and "## 12차 확인으로 올리는 칸" in md


def test_stronger_perturbation_moves_ranks(data):
    """열마다 다른 수를 곱하므로 순위가 바뀐다(예전 한 수 곱하기는 양수면 순위 그대로)."""
    rng = np.random.default_rng(0)
    t = pd.Timestamp("1980-01-31")
    d2 = R.perturb_after(data, t, rng)
    a = data.style.loc["1985-01-02":"1985-03-29"].sum().rank()
    b = d2.style.loc["1985-01-02":"1985-03-29"].sum().rank()
    assert not a.equals(b)
    assert d2.style.loc[:t].equals(data.style.loc[:t])                     # t까지는 그대로


def test_run_writes_report_without_db(data, monkeypatch, tmp_path):
    raw = synth_raw(end="2000-06-30", seed=3)
    man = {f: {"sha256": "x", "vintage": "2026-12-02"} for f in R.FILES}
    monkeypatch.setattr(R, "load_raw", lambda store: (raw, man))
    monkeypatch.setattr(D, "leak_again", lambda d: {"pass": True, "A1·B2(30날)": {"same": 1.0}, "모든 줄": {"줄별": {}, "힘(빠른 규칙 모아서)": 0.2}})

    class St:
        j = {}

        def put_json(self, k, v):
            self.j[k] = json.loads(json.dumps(v))
    st = St()
    assert D.run(st, sha="t", out=tmp_path, log=lambda *_: None) == 0
    assert "lab/r11/diag287.json" in st.j and (tmp_path / "r11_diag.md").exists()


def test_round11_run_routes_diag_without_lock(monkeypatch, tmp_path):
    from quant.kr import oneshot
    called = []
    monkeypatch.setattr(D, "run", lambda store, **k: called.append(k["sha"]) or 0)
    monkeypatch.setattr(oneshot, "acquire", lambda *a, **k: (_ for _ in ()).throw(AssertionError("진단인데 잠갔다")))
    assert R.run(None, object(), ids={"R11_DIAG"}, sha="t", out=tmp_path, log=lambda *_: None) == 0 and called == ["t"]
