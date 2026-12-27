"""구간 장부 book.py·windows3.py의 추세선 돌파(#816) 선택 인자: 기본 인자에서는 예전 숫자 그대로, 켰을 때의 동작. 합성 값만 — 가짜 자산, 인터넷·DB 없음."""
import inspect

import numpy as np
import pandas as pd
import pytest

from quant.lab.household import Costs5
from quant.lab.track import book as B
from quant.lab.track import daybook as DB
from quant.lab.track import rules as R
from quant.lab.track import windows3 as W3

D = pd.Timestamp
ZERO, FX_ONLY = Costs5(0.0, 0.0, 0.0), Costs5(0.0, 0.0, 0.001)
IDX = pd.bdate_range("2009-12-01", "2013-02-28").drop(D("2010-01-01"))
S, E = D("2010-01-04"), D("2012-12-31")
KIND = {"U1": "us_stock", "KS": "kr_stock", "KE": "kr_etf", "E1": "us_etf"}


@pytest.fixture(scope="module")
def data():
    rng = np.random.default_rng(816)
    rets = pd.DataFrame(rng.normal(0.0009, 0.012, (len(IDX), 5)), index=IDX, columns=["SPX", *KIND])
    fx = pd.Series(1000.0 * np.cumprod(1 + rng.normal(0, 0.004, len(IDX))), index=IDX)
    return rets, fx, pd.DataFrame(0.00008, index=IDX, columns=["SPX", "U1"])


def decide(d):
    k = d.month % 3
    return {"SPX": 0.0, "U1": 1.0 - k, "KS": k - 0.5, "KE": 0.7 - k, "E1": k - 1.2}


def run(data, **kw):
    rets, fx, div = data
    return B.run_window(rets, fx, div, S, E, decide, 1, 2, "M", KIND.get, kr_buy_lag=1, **kw)


def test_default_numbers_are_pinned(data):
    """선택 인자를 넣기 전 코드가 낸 값(2026-12-25). 끝난 14개 테스트가 이 기본 인자로 돈다."""
    rets, fx, div = data
    spx, near = rets[["SPX"]], lambda x: pytest.approx(x, rel=1e-12)
    assert B.bench_window(spx, fx, div, S, E) == near(22616320.040125933) and B.bench_window_harvest(spx, fx, div, S, E) == near(22896159.09417449)
    assert W3.harvest_bench(spx, fx, div, [2010]) == {2010: near(0.3180165937739039)}
    r = run(data)
    assert (r["liq"], len(r["trades"]), len(r["stops"]), r["swaps"]) == (near(17099242.17218075), 153, 14, 71)
    assert (r["nav"].sum(), sum(r["costs_by_kind"].values()), sum(r["taxes_by_kind"].values())) == (near(9783292969.007069), near(977980.2867168698), near(159523.89847720103))
    p = inspect.signature(B.run_window).parameters
    assert [p[k].default for k in ("no_stop", "tax_skip", "late_div", "trace")] == [None, None, False, None]
    none = pd.DataFrame(False, index=IDX, columns=rets.columns)
    assert run(data, no_stop=none, tax_skip=none)["trades"] == r["trades"]                    # 모두 False인 표는 없는 것과 같다


def test_window_traces_do_not_change_numbers(data):
    rets, fx, div = data
    for fn in (B.bench_window, B.bench_window_harvest):
        tr = []
        assert fn(rets[["SPX"]], fx, div, S, E, trace=tr) == fn(rets[["SPX"]], fx, div, S, E) and {x.kind for x in tr} == {"체결", "비용", "세금"}
        assert all(x.stage == "종가" and S <= x.date <= E for x in tr)
    tr = []
    a, b = run(data, trace=tr), run(data)
    assert a["liq"] == b["liq"] and a["trades"] == b["trades"] and {x.kind for x in tr} == {"체결", "비용", "세금", "목표", "대기 매수", "대기 매도"}
    assert sum(x.kind == "체결" for x in tr) == len(b["trades"]) and sum(x.value[0] for x in tr if x.kind == "세금") == pytest.approx(sum(b["taxes_by_kind"].values()))
    assert {x.stage for x in tr if x.asset in ("KS", "KE") and x.kind == "체결"} == {"종가"} and {x.stage for x in tr if x.asset in ("SPX", "U1") and x.kind == "체결"} == {"미국 밤"}
    want = [x for x in tr if x.kind == "목표" and x.date == D("2010-01-29")]
    assert [x.value[2] for x in want] == pytest.approx([0.5, 0.25, 0.25])                      # ETF 1칸 50%, 주식 2칸 25%씩


def test_harvest_without_round_trip_fx():
    flat, fx = pd.DataFrame({"SPX": 0.0}, index=IDX), pd.Series(1000.0, index=IDX)
    run_ = lambda **kw: B.bench_window_harvest(flat, fx, None, S, E, costs=FX_ONLY, **kw)  # noqa: E731
    once = R.CAPITAL / 1.001 * 0.999
    assert run_(round_trip_fx=False) == pytest.approx(once)                                   # 첫 매수·끝 청산만 환전비를 낸다
    assert run_() == run_(round_trip_fx=True) == pytest.approx(once * (0.999 / 1.001) ** 2)    # 기본은 해마다(2번) 왕복 환전비
    c = Costs5(0.0005, 0.0003, 0.0)
    assert B.bench_window_harvest(flat, fx, None, S, E, costs=c, round_trip_fx=False) == B.bench_window_harvest(flat, fx, None, S, E, costs=c)      # 수수료·호가는 그대로 낸다
    got = W3.harvest_bench(flat, fx, None, [2010], costs=FX_ONLY, round_trip_fx=False)
    assert got == {2010: pytest.approx(B.annualized(once))} and W3.harvest_bench(flat, fx, None, [2010], costs=FX_ONLY)[2010] < got[2010]


# ---------------------------------------------------------------- 배당세 늦게 떼기

def _kr_leader(late, tonight=None, by=1.4):
    """1월 말 결정: SPX 칸을 팔아 KS를 산다(팔기 2-01, 사기 2-02). tonight = 환율만 바꿀 날."""
    rets = pd.DataFrame(0.0, index=IDX, columns=["SPX", "KS"])
    fx = pd.Series(1000.0, index=IDX)
    if tonight is not None:
        fx.loc[tonight] *= by
    div = pd.DataFrame(0.004, index=IDX, columns=["SPX"])
    tr = []
    dec = lambda d: {"SPX": 0.0, "KS": 1.0 if d >= D("2010-01-29") else -1.0}  # noqa: E731
    res = B.run_window(rets, fx, div, S, E, dec, 1, 1, "M", KIND.get, costs=ZERO, fee_gap=0.0, kr_buy_lag=1, late_div=late, trace=tr)
    return res, tr


def test_leader_kr_quantity_ignores_tonight_dividend_rate():
    day = D("2010-02-02")
    buy = lambda tr: next(x for x in tr if x.kind == "체결" and x.asset == "KS")  # noqa: E731
    a, b = (buy(_kr_leader(True, t)[1]) for t in (None, day))
    assert a.date == b.date == day and a.value[2] == b.value[2] > 0
    a, b = (buy(_kr_leader(False, t)[1]) for t in (None, day))
    assert a.value[2] > b.value[2] + 1000                                                    # 예전 순서는 그날 밤 환율이 오르면 한국 주식을 덜 샀다


def test_late_dividend_tax_is_paid_once():
    for keep in (True, False):                                                               # 체결 없는 날만 있는 구간 / 한국 주식을 사는 구간
        rets = pd.DataFrame(0.0, index=IDX, columns=["SPX", "KS"])
        fx, div = pd.Series(np.linspace(1000.0, 1300.0, len(IDX)), index=IDX), pd.DataFrame(0.0004, index=IDX, columns=["SPX"])
        dec = lambda d: {"SPX": 0.0, "KS": -1.0 if keep else 1.0}  # noqa: B023,E731
        run_ = lambda late, tr=None: B.run_window(rets, fx, div, S, E, dec, 1, 1, "M", KIND.get, costs=ZERO, fee_gap=0.0, late_div=late, trace=tr)  # noqa: B023,E731
        tr = []
        a, b, tol = run_(True, tr), run_(False), 1e-12 if keep else 1e-5                      # 사고파는 날에는 살 돈이 그날 세금만큼 달라 아주 조금 다르다
        assert a["liq"] == pytest.approx(b["liq"], rel=tol) and (a["nav"] / b["nav"] - 1).abs().max() < tol      # 그날 안에(끝 날 포함) 한 번만
        days = [x.date for x in tr if x.kind == "세금" and x.stage == "미국 밤" and x.asset == "foreign"]
        assert days[:3] == list(IDX[IDX > S][:3]) and E in days
    acct = B._Acct({"SPX": "spx"}, ZERO)
    acct.buy("SPX", R.CAPITAL, {"SPX": 1.0}, 1000.0, S)
    dy = pd.DataFrame(0.01, index=IDX, columns=["SPX"])
    due = acct.dividends({"SPX": 1.0}, S, 1000.0, dy, late=True)
    assert due == pytest.approx(R.CAPITAL * 0.01 * 0.15) and acct.b.cash == 0.0 and acct.b.basis["SPX"] == pytest.approx(R.CAPITAL * 1.01)
    assert acct.dividends({"SPX": 1.0}, S, 1000.0, dy) == 0.0 and acct.b.cash == pytest.approx(-due)      # 기본은 바로 뺀다
    assert acct.dividends({"SPX": 1.0}, S, 1000.0, None, late=True) == 0.0


# ---------------------------------------------------------------- 해마다 다른 거래세

def test_tax_by_year_table():
    assert DB.KR_TAX_BY_YEAR == {**dict.fromkeys(range(2011, 2020), 0.0030), 2020: 0.0025, 2021: 0.0023, 2022: 0.0023, 2023: 0.0020, 2024: 0.0018, 2025: 0.0015}
    row = {"KS": 1.0, "SPX": 1.0}

    def acct(**kw):
        a = B._Acct({"SPX": "spx", "KS": "kr_stock"}, ZERO, **kw)
        a.buy("KS", 1e6, row, 1.0, D("2019-12-30"))
        return a
    for d, rate in (("2019-12-31", 0.0030), ("2020-01-02", 0.0025), ("2025-06-30", 0.0015)):
        assert acct(kr_tax=DB.KR_TAX_BY_YEAR).sell("KS", row, 1.0, D(d)) == pytest.approx(1e6 * (1 - rate))
        assert acct(kr_tax=DB.KR_TAX_BY_YEAR).liquidation(row, 1.0, D(d)) == pytest.approx(R.CAPITAL - 1e6 * rate)
        assert acct().sell("KS", row, 1.0, D(d)) == pytest.approx(1e6 * 0.998)                 # 기본은 세율 하나
    for bad in (lambda a: a.sell("KS", row, 1.0, D("2010-12-30")), lambda a: a.liquidation(row, 1.0)):
        with pytest.raises(ValueError):
            bad(acct(kr_tax=DB.KR_TAX_BY_YEAR))
    assert acct().liquidation(row, 1.0) == pytest.approx(R.CAPITAL - 2000)


def test_year_end_skip_pays_from_the_rest():
    def end(skip):
        a = B._Acct({"SPX": "spx", "KS": "kr_stock"}, ZERO)
        a.b.cash, a.b.q, a.b.basis, a.b.realized_year = 0.0, {"SPX": 5e6, "KS": 5e6}, {"SPX": 5e6, "KS": 5e6}, 12.5e6
        a.year_end({"SPX": 1.0, "KS": 1.0}, 1.0, D("2010-12-31"), (), skip)
        return a.b
    both, one, none = end(()), end(["KS"]), end(["KS", "SPX"])
    assert both.q["KS"] < 5e6 and one.q["KS"] == 5e6 and one.q["SPX"] == pytest.approx(5e6 - 2.2e6, abs=1) and one.cash == pytest.approx(0.0, abs=0.01)
    assert none.q == {"SPX": 5e6, "KS": 5e6} and none.cash == pytest.approx(-2.2e6)           # 팔 것이 없으면 세금은 빚으로 남는다(없애지 않음)
