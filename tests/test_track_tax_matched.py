"""세금 맞춘 기준(보고만, bench_window_harvest)과 vs_tax_matched. 합성 값만 — 가짜 SPX 수익, 고정 환율, 인터넷 없음."""
import math

import pandas as pd
import pytest

import test_track_run as TRT           # 같은 폴더의 가짜 저장소·연결·합성 시세 재사용
from quant.lab import household as HH
from quant.lab.household import Costs5
from quant.lab.track import book as B
from quant.lab.track import report as RP
from quant.lab.track import rules as R
from quant.lab.track import run as TR
from quant.lab.track import spec as SP
from quant.lab.track import windows3 as W3

D = pd.Timestamp
ZERO = Costs5(0.0, 0.0, 0.0)
IDX = pd.bdate_range("2009-12-01", "2013-02-28").drop(pd.Timestamp("2010-01-01"))   # 구간 2010-01-04 ~ 2012-12-31
FX = pd.Series(1.0, index=IDX)
S, E = D("2010-01-04"), D("2012-12-31")
RISE = 0.0006                                                                          # 합성: 매일 +0.06%(연 16% 안팎)


def rising(r=RISE):
    return pd.DataFrame({"SPX": r}, index=IDX)


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.delenv("TK_RERUN", raising=False)
    monkeypatch.setattr(SP, "REGISTRY", {})


# ---------------------------------------------------------------- 기준 계산
def test_harvest_beats_hold_on_rising_spx():                  # (완료 1)
    hold = B.bench_window(rising(), FX, None, S, E, costs=ZERO)
    harv = B.bench_window_harvest(rising(), FX, None, S, E, costs=ZERO)
    assert harv > hold + 1.0                                  # 해마다 공제를 써서 끝 날 세금이 줄어든다


def test_harvest_equals_hold_without_tax_and_cost(monkeypatch):       # (완료 1)
    monkeypatch.setitem(HH.TAX, "foreign", 0.0)
    hold = B.bench_window(rising(), FX, None, S, E, costs=ZERO)
    harv = B.bench_window_harvest(rising(), FX, None, S, E, costs=ZERO)
    assert harv == pytest.approx(hold, rel=1e-12)


def test_harvest_costs_are_charged_on_each_resale():
    c = Costs5()
    hold = B.bench_window(rising(0.0), FX, None, S, E, costs=c)
    harv = B.bench_window_harvest(rising(0.0), FX, None, S, E, costs=c)
    assert harv < hold                                        # 오르지 않으면 공제 이득 없이 매매·환전 비용만 두 번 더 낸다


def test_harvest_skips_end_day(monkeypatch):
    sold = []
    inner = B._Acct.sell

    def spy(self, t, row, rate, d, amt=None, qty=None):
        sold.append(d)
        return inner(self, t, row, rate, d, amt=amt, qty=qty)
    monkeypatch.setattr(B._Acct, "sell", spy)
    B.bench_window_harvest(rising(), FX, None, S, E, costs=ZERO)
    assert sold == [D("2010-12-31"), D("2011-12-30")]         # 해마다 마지막 거래일, 끝 날(2012-12-31)은 없음


def test_bench_window_unchanged_values():                     # (완료 2)
    rets = rising()
    p = (1 + RISE) ** (len(IDX[(IDX >= S) & (IDX <= E)]) - 1)  # 첫날 수익 0으로 덮음
    want = R.CAPITAL * p - 0.22 * max(0.0, R.CAPITAL * (p - 1) - 2_500_000.0)
    assert B.bench_window(rets, FX, None, S, E, costs=ZERO) == pytest.approx(want, rel=1e-9)
    c = Costs5()
    flat = B.bench_window(rising(0.0), FX, None, S, E, costs=c)
    assert flat == pytest.approx(R.CAPITAL / (1 + c.fee + c.slippage + c.fx_spread) * (1 - c.fee - c.slippage) * (1 - c.fx_spread), rel=1e-12)


# ---------------------------------------------------------------- vs_tax_matched
def _tbl(*rows):
    return [{"year": y, "strat": s, "bench": 0.0, "diff": s} for y, s in rows]


def test_vs_tax_matched_shape_and_wins():
    t = _tbl((2001, 0.10), (2002, 0.04), (2003, 0.08), (2004, 0.02))
    h = {2001: 0.05, 2002: 0.05, 2003: 0.05, 2004: 0.05}
    out = RP.vs_tax_matched(t, h)
    assert out["n"] == 4 and out["wins"] == 2 and out["mean"] == pytest.approx(0.01)
    assert set(out) == {"n", "mean", "t", "nw_t", "wins"} and out["nw_t"] == out["t"] and out["nw_t"] is not None
    assert RP.vs_tax_matched(list(reversed(t)), h) == out      # 순서가 뒤섞여도 같은 결과
    assert RP.vs_tax_matched(list(t)[:2], h)["nw_t"] is None   # 표본이 모자라면 t는 None


def test_vs_tax_matched_none_when_no_table():
    assert RP.vs_tax_matched([], {2001: 0.1}) is None
    assert RP.vs_tax_matched(None, {2001: 0.1}) is None
    assert RP.vs_tax_matched(_tbl((2001, 0.1)), {}) is None
    assert RP.vs_tax_matched(_tbl((2001, 0.1)), None) is None


def test_vs_tax_matched_none_when_no_overlap():
    assert RP.vs_tax_matched(_tbl((2001, 0.1)), {2005: 0.1}) is None


def test_vs_tax_matched_uses_only_table_years():
    out = RP.vs_tax_matched(_tbl((2001, 0.10)), {2001: 0.04, 2002: 9.0, 2003: -9.0})
    assert out["n"] == 1 and out["mean"] == pytest.approx(0.06)


def test_vs_tax_matched_ignores_nonfinite():
    t = _tbl((2001, float("nan")), (2002, 0.1), (2003, 1e300), (2004, 0.1))
    out = RP.vs_tax_matched(t, {2001: 0.0, 2002: 0.0, 2003: float("inf"), 2004: float("nan")})
    assert out["n"] == 1 and math.isfinite(out["mean"])


def test_badge_tax_luck():
    assert "세금 덕" in RP.badges((), {"vs_tax_matched": {"mean": -0.01}})
    assert "세금 덕" in RP.badges((), {"vs_tax_matched": {"mean": 0.0}})                  # 정확히 0도 딱지
    assert "세금 덕" not in RP.badges((), {"vs_tax_matched": {"mean": 0.01}})
    assert "세금 덕" not in RP.badges((), {"vs_tax_matched": None})
    assert "세금 덕" not in RP.badges((), {})


def test_extras_keeps_key_none_only_when_asked():
    assert "vs_tax_matched" not in RP.extras(_tbl((2001, 0.1)))
    assert RP.extras(_tbl((2001, 0.1)), tax_matched=None)["vs_tax_matched"] is None


# ---------------------------------------------------------------- 실행 경로(탐색·확인)
def _disc(monkeypatch, tmp_path, spec_kw=None):
    TRT.register(monkeypatch, TRT.mk(**(spec_kw or {})))
    TRT.patch_load(monkeypatch, TRT.disc_frame())
    conn, store = TRT.FakeConn(), TRT.FakeStore()
    code = TRT.run(conn, store, ["TK_RULE_1"], "disc", tmp_path)
    return code, store.puts["lab/track/TK_RULE_1/disc.json"]


def test_report_only_adds_vs_tax_matched_without_changing_verdict(monkeypatch, tmp_path):     # (완료 1)
    code, js = _disc(monkeypatch, tmp_path)
    ro = js["cells"]["TK_RULE_1_M_rule"]["report_only"]
    assert code == 0 and ro["vs_tax_matched"] is not None and ro["vs_tax_matched"]["n"] == 1
    assert (tmp_path / "track-TK_RULE_1-disc.md").read_text(encoding="utf-8").count("세금 맞춘 기준 대비(보고만)") == 2   # 판마다 한 열
    monkeypatch.setattr(TR, "_tax_matched", lambda *a, **k: (None, None))
    code2, js2 = _disc(monkeypatch, tmp_path)
    assert js2["cells"]["TK_RULE_1_M_rule"]["report_only"]["vs_tax_matched"] is None
    keys = ("promising", "mean", "neighbors", "windows", "report", "error")
    assert code2 == code and js2["promising_cells"] == js["promising_cells"] and js2["promising"] == js["promising"]
    for n, c in js["cells"].items():
        assert {k: c[k] for k in keys} == {k: js2["cells"][n][k] for k in keys}


def test_report_only_tax_matched_failure_is_none(monkeypatch, tmp_path):
    def boom(*a, **k):
        raise RuntimeError("가짜 실패")
    monkeypatch.setattr(W3, "harvest_bench", boom)
    code, js = _disc(monkeypatch, tmp_path)
    ro = js["cells"]["TK_RULE_1_M_rule"]["report_only"]
    assert code == 0 and ro["vs_tax_matched"] is None and ro["errors"]["tax_matched"] == "RuntimeError"
    assert js["cells"]["TK_RULE_1_M_rule"]["error"] is None and js["complete"] is True      # 판정·완료에 안 씀


def test_report_only_tax_luck_badge_when_strategy_loses_to_harvest(monkeypatch, tmp_path):
    monkeypatch.setattr(W3, "harvest_bench", lambda rets, fx, div, years, **k: {int(y): 9.0 for y in years})
    _, js = _disc(monkeypatch, tmp_path)
    ro = js["cells"]["TK_RULE_1_M_rule"]["report_only"]
    assert ro["vs_tax_matched"]["mean"] < 0 and "세금 덕" in ro["badges"]


def _oos(monkeypatch, tmp_path, **kw):
    TRT.register(monkeypatch, TRT.oos_spec(**kw))
    TRT.patch_load(monkeypatch, TRT.oos_frame())
    conn, store = TRT.FakeConn(), TRT.FakeStore(disc=TRT.prom_json())
    code = TRT.run(conn, store, ["TK_RULE_1"], "oos", tmp_path)
    return code, store.puts["lab/track/TK_RULE_1/oos.json"]


def test_oos_report_only_has_tax_matched_and_equal_hold(monkeypatch, tmp_path):
    code, js = _oos(monkeypatch, tmp_path, equal_hold=(TRT.BOWL,))
    c = js["cells"]["TK_RULE_1_M_rule"]
    bowl, etf = c["report_only"]["bowl"], c["report_only"]["etf"]
    assert bowl["vs_tax_matched"]["n"] >= 1 and etf["vs_tax_matched"]["n"] >= 1
    assert bowl["vs_equal_hold"] is not None and "vs_equal_hold" not in etf
    code2, js2 = None, None
    monkeypatch.setattr(TR, "_tax_matched", lambda *a, **k: (None, None))
    TRT.SP.REGISTRY.clear()
    code2, js2 = _oos(monkeypatch, tmp_path, equal_hold=(TRT.BOWL,))
    monkeypatch.setenv("TK_RERUN", "x")                       # 위 첫 실행 잠금이 같은 저장소가 아니므로 필요 없지만 안전하게
    c2 = js2["cells"]["TK_RULE_1_M_rule"]
    assert c2["report_only"]["bowl"]["vs_tax_matched"] is None
    assert (js2["pass"], c2["pass"], c2["us_bowl"], c2["us_etf"], c2["status"]) == (js["pass"], c["pass"], c["us_bowl"], c["us_etf"], c["status"])
    assert code2 == code


def test_oos_tax_matched_failure_does_not_fail_run(monkeypatch, tmp_path):
    def boom(*a, **k):
        raise RuntimeError("가짜 실패")
    monkeypatch.setattr(W3, "harvest_bench", boom)
    code, js = _oos(monkeypatch, tmp_path)
    c = js["cells"]["TK_RULE_1_M_rule"]
    assert code == 0 and c["pass"] is True and c["errors"] == {"": None, "etf": None}
    assert c["report_only"]["bowl"]["vs_tax_matched"] is None and c["report_only"]["bowl"]["errors"]["tax_matched"] == "RuntimeError"
