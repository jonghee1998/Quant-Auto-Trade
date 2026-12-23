"""통합 바구니 판 RULE_5~9 등록·한국 뺀 판 짝 비교·무작위 맞수·통과 기준 1~4 (Fable 설계 #701, Step 3).
합성 시세·가짜 종목·가짜 저장소만 — 인터넷·DB 없음. 날짜는 2002~2006(확인 구간 2003~2022 안)."""
import importlib

import numpy as np
import pandas as pd
import pytest

from quant.lab.track import feats as FE
from quant.lab.track import mixrun as MX
from quant.lab.track import rules as R
from quant.lab.track import scores_rule as SR
from quant.lab.track import spec as SP
from quant.lab.track import tests14 as T14
from quant.lab.track import tests_mix as TM
from quant.lab.track import verdict as V

SPX, K = R.SPX, SR.K
D = pd.Timestamp
from datetime import date  # noqa: E402
from quant import market_calendar as MC  # noqa: E402

IDX = pd.DatetimeIndex(MC.us_sessions(date(2002, 1, 1), date(2006, 12, 31)))     # 실제 미국 거래일 달력(구간 첫·끝 날 검사가 달력과 비교한다)
IDS = ["TK_RULE_5", "TK_RULE_6", "TK_RULE_7", "TK_RULE_8", "TK_RULE_9"]


# ---------------------------------------------------------------- 합성 자료

def synth(seed=1, drift=None):
    """가짜 종목 합성 수익: 미국 ETF 5개 + 코스피200(K) + 가짜 한국 ETF 1개(900001) + 가짜 주식 12개(9001xx)."""
    rng = np.random.default_rng(seed)
    us = ["XLE", "XLF", "XLI", "XLK", "XLP"]
    kr_etf, stocks = ["900001"], [f"9001{i:02d}" for i in range(12)]
    cols = ["SPX", *us, K, *kr_etf, *stocks]
    mu = {c: 0.0003 for c in cols}
    mu.update(drift or {})
    r = pd.DataFrame({c: rng.normal(mu[c], 0.01, len(IDX)) for c in cols}, index=IDX)
    return r, us, kr_etf, stocks


def krw_of(r):
    return r.copy()                                   # 환율 1(변화 없음) — 달러 수익 = 원화 수익


def make_bundle(spec, rets=None, tradable_all=True):
    r, us, kr_etf, stocks = synth() if rets is None else rets
    kinds = {c: "us_etf" for c in us}
    kinds[K] = "kr_etf"
    kinds.update({c: "kr_etf" for c in kr_etf}), kinds.update({c: "kr_stock" for c in stocks})
    fx = pd.Series(1300.0, index=IDX)
    krw = krw_of(r)
    cols = [c for c in r.columns if c != SPX]
    elig = {d: {"etf": kr_etf, "stock": stocks} for d in IDX}
    sd = {"rets": r, "fx": fx, "div": pd.DataFrame(index=IDX), "krw": krw, "elig": elig, "mix_cols": cols, "x_etf": None, "etf": None, "stock": None}
    return {"rets": r, "fx": fx, "div": pd.DataFrame(index=IDX), "kinds": kinds, "krw": krw, "score_data": sd, "delist": {}, "tradable": None, "data_version": "t"}


class Store:
    def __init__(self, jsons=None):
        self.jsons = dict(jsons or {})

    def get_json(self, key, default=None):
        return self.jsons.get(key, default)

    def put_json(self, key, js):
        self.jsons[key] = js


class FakeReg:
    lines = []

    def __init__(self, conn):
        pass

    def add(self, exp):
        FakeReg.lines.append(exp.strategy)


def specs():
    return {s.id: s for s in TM.build_specs()}


# ---------------------------------------------------------------- ① 등록·줄 수

def test_registry_has_five_mix_tests_and_14_lines():
    assert set(IDS) <= set(SP.REGISTRY)
    assert [i for i in SP.REGISTRY if SP.REGISTRY[i].mix] == IDS
    assert TM.line_count() == 14                                        # 넣은 판 5×2 + 한국 뺀 판 2종×2
    s = SP.REGISTRY
    assert sum(len(SP.variants(s[i])) for i in IDS) == 10
    assert [i for i in IDS if s[i].mix.get("no_kr_score")] == ["TK_RULE_5", "TK_RULE_9"]
    assert "TK_ML_6" not in s and "TK_ML_7" not in s and "TK_ML_8" not in s       # ML 가족은 등록하지 않는다(바탕 탈락)
    for i in IDS:
        assert s[i].gated and s[i].first_year == R.MIX_FIRST_YEAR and s[i].universe == "mixed"
    assert (s["TK_RULE_5"].n_e, s["TK_RULE_5"].n_s, s["TK_RULE_6"].n_e, s["TK_RULE_6"].n_s, s["TK_RULE_9"].n_e) == (3, 0, 3, 10, 2)


def test_representative_cells():
    got = {i: SP.REGISTRY[i].mix["rep"] for i in IDS}
    assert got == {"TK_RULE_5": "M", "TK_RULE_6": "Q", "TK_RULE_7": "Q", "TK_RULE_8": "Q", "TK_RULE_9": "M"}
    assert SP.REGISTRY["TK_RULE_8"].mix["stock_stop"] is False and SP.REGISTRY["TK_RULE_6"].mix["stock_stop"] is True


# ---------------------------------------------------------------- ③ 통과 기준

def test_judge_mix_any_unknown_or_nonpositive_fails():
    ok = dict(mean=0.02, pair=0.01, equal=0.01, bar=0.01, harvest=0.01)
    assert V.judge_mix(**ok)["pass"] is True
    for k, bad in [("mean", 0.0), ("mean", -0.01), ("pair", 0.0), ("pair", -0.01), ("equal", 0.0), ("equal", -1e-9),
                   ("harvest", 0.0), ("harvest", -0.01), ("bar", 0.02), ("bar", 0.5)]:      # bar == mean(같음)·더 높음 → 통과 아님
        assert V.judge_mix(**{**ok, k: bad})["pass"] is False, (k, bad)
    for k in ok:
        for unknown in (None, float("nan"), "자료 대기", float("inf")):
            assert V.judge_mix(**{**ok, k: unknown})["pass"] is False, (k, unknown)
    assert V.judge_mix(mean=1e-300, pair=1e-300, equal=1e-300, bar=0.0, harvest=1e-300)["pass"] is True     # 아주 작은 양수
    assert V.judge_mix(mean=1e308, pair=1e308, equal=1e308, bar=1e307, harvest=1e308)["pass"] is True       # 아주 큰 값
    assert V.judge_mix(**ok)["c1"] and V.judge_mix(**{**ok, "equal": -1.0})["c1"]                          # 기준별로 따로 본다
    assert not V.judge_mix(**{**ok, "equal": -1.0})["c3"] and not V.judge_mix(**{**ok, "bar": 0.5})["c3"]
    assert V.random_bar([]) != V.random_bar([]) and V.random_bar([0.1, None]) != V.random_bar([0.1, None])   # NaN: 선을 모름
    assert V.random_bar(list(range(11))) == pytest.approx(9.0)                                           # 90분위


def test_judge_mix_rule8_negative_pair_is_hypothesis():
    ok = dict(mean=0.02, equal=0.01, bar=0.01, harvest=0.01, expect_negative_pair=True)
    assert V.judge_mix(pair=-0.01, **ok)["pass"] is True                # 차이 < 0이 가설 맞음
    assert V.judge_mix(pair=0.0, **ok)["pass"] is False and V.judge_mix(pair=0.01, **ok)["pass"] is False
    assert V.judge_mix(pair=None, **ok)["pass"] is False
    assert V.judge_mix(pair=-0.01, **{**ok, "expect_negative_pair": False})["pass"] is False      # 다른 테스트는 > 0


# ---------------------------------------------------------------- ⑤ 시장 관문, ⑥ v 가운데 순위, 후보 늘어남

def _score_data(drift):
    r, us, kr_etf, stocks = synth(2, drift)
    return make_bundle(None, (r, us, kr_etf, stocks))["score_data"]


KN = {"mom_m": 11, "trend_m": 10}
DEC = D("2004-12-31")


def stock_keys(sc):
    return [k for k in sc if k.startswith("9001")]


def test_rule7_market_gate_closes_stocks():
    up = _score_data({K: 0.003, "XLE": -0.001, "XLF": -0.001, "XLI": -0.001, "XLK": -0.001, "XLP": -0.001, "900001": -0.001})   # K가 가장 강함
    down = _score_data({K: -0.003, "XLE": 0.001, "XLF": 0.001, "XLI": 0.001, "XLK": 0.001, "XLP": 0.001, "900001": 0.001})       # K가 가장 약함
    s_up, s_dn = SR.rule7(DEC, up, KN, None), SR.rule7(DEC, down, KN, None)
    assert s_up[K] > s_up[SPX] and s_dn[K] <= s_dn[SPX]
    assert stock_keys(s_dn) == []                                       # 코스피200 점수 ≤ SPX면 한국 주식 후보 0
    assert set(stock_keys(s_up)) == set(stock_keys(SR.rule6(DEC, up, KN, None)))      # 관문이 열리면 RULE_6과 같다
    # 같은 점수(≤)도 닫힘: K 점수 = SPX 점수
    e = pd.Series({K: 0.5, SPX: 0.5, "XLE": 0.1})
    assert SR.market_open(e) is False and SR.market_open(pd.Series({K: 0.6, SPX: 0.5})) is True
    assert SR.market_open(pd.Series({K: np.nan, SPX: 0.5})) is False and SR.market_open(pd.Series({SPX: 0.5})) is False


def test_rule6_stocks_must_beat_spx_score():
    sd = _score_data({"9001%02d" % i: 0.002 for i in range(6)})
    sc = SR.rule6(DEC, sd, KN, None)
    e = SR.etf_part(DEC, sd, KN)
    assert all(sc[k] > e[SPX] for k in stock_keys(sc))
    assert all(np.isfinite(sc[k]) for k in stock_keys(sc))


def test_rule5_candidates_grow_with_eligibility():
    sd = _score_data(None)
    sd["elig"] = {DEC: {"etf": [], "stock": []}}
    assert "900001" not in SR.rule5(DEC, sd, KN, None) and K in SR.rule5(DEC, sd, KN, None)            # 자격 전엔 있는 후보만
    sd["elig"] = {DEC: {"etf": ["900001"], "stock": []}}
    assert "900001" in SR.rule5(DEC, sd, KN, None)
    assert set(SR.rule5_nokr(DEC, sd, KN, None)) == {"XLE", "XLF", "XLI", "XLK", "XLP", SPX}         # 한국 뺀 판(RULE_4형)
    sc = SR.rule5(DEC, sd, KN, None)
    assert all(0.0 <= v <= 1.0 for v in sc.values())                                                    # (m순위 + r순위)/2


def test_rule9_kospi_v_median_rank():
    r, us, kr_etf, stocks = synth(3)
    sd = make_bundle(None, (r, us, kr_etf, stocks))["score_data"]
    yrs = pd.date_range("1990-12-31", "2004-12-31", freq="YE")
    rng = np.random.default_rng(4)
    sd["x_etf"] = pd.DataFrame({"XLE": rng.normal(size=len(yrs)), "XLF": rng.normal(size=len(yrs)), "XLI": rng.normal(size=len(yrs)),
                                "XLK": rng.normal(size=len(yrs)), "XLP": rng.normal(size=len(yrs))}, index=yrs)
    kn = {**KN, "w_val": 1.0}                                           # 가치만 보면 순위가 곧 v 순위
    sc = SR.rule9(DEC, sd, kn, None)
    assert sc[K] == pytest.approx(0.5)                                  # 코스피200: v 없음 → 가운데 순위
    assert set(sc) == {"XLE", "XLF", "XLI", K, SPX}                 # B6 ETF 5개 중 합성 자료에 있는 것 + 코스피200 + SPX
    f = pd.DataFrame({"v": [1.0, 2.0, np.nan], "m": [0, 0, 0], "r": [0, 0, 0]}, index=["a", "b", K])
    assert SR.v_rank(f)[K] == 0.5
    f2 = pd.DataFrame({"v": [1.0, np.nan, 2.0], "m": [0, 0, 0], "r": [0, 0, 0]}, index=["a", "XLE", K])
    assert np.isnan(SR.v_rank(f2)["XLE"])                               # 미국 ETF의 v 없음은 0.5가 아니라 모름(고르지 않음)
    assert set(SR.rule9_nokr(DEC, sd, kn, None)) == {"XLE", "XLF", "XLI", SPX}      # 한국 뺀 판(RULE_1형): K 없음, SPX 포함


# ---------------------------------------------------------------- ④ 무작위 맞수·장부 줄·짝 비교

def test_random_decide_is_seeded_and_not_ledgered():
    spec = specs()["TK_RULE_5"]
    b = make_bundle(spec)
    base = MX._memo_score(b, spec.score, {k: v[0] for k, v in spec.knobs.items()})
    d = D("2004-12-31")
    a1, a2, other = MX.random_decide(base, 701, 0)(d), MX.random_decide(base, 701, 0)(d), MX.random_decide(base, 701, 1)(d)
    assert a1 == a2 and a1 != other                                     # 같은 씨앗·번호는 같은 선, 번호가 다르면 다름
    assert set(a1) == {k for k, v in base(d).items() if k == SPX or np.isfinite(v)}      # 전략과 같은 후보
    assert MX.random_decide(base, 702, 0)(d) != a1                      # 씨앗이 다르면 다름
    assert "random" not in "".join(FakeReg.lines)


YEARS = [2003, 2004]


def run_one(sid, jsons=None, n_random=3, variants=False, tweak=None):
    spec = specs()[sid]
    b = make_bundle(spec)
    if tweak:
        tweak(b)
    store = Store({"lab/track/gates.json": {"sha": "c", "tests": {sid: {"pass": True}}}, **(jsons or {})})
    FakeReg.lines = []
    out = []
    from quant.lab.track import run as TR
    rc = MX.run_oos(None, store, spec, "sha", "c", "out", out.append, loaders=None, n_random=n_random, variants=variants, years=YEARS,
                    acquire=lambda *a, **k: out.append("LOCK"), reg_factory=FakeReg, reopen=lambda c, log: c,
                    writer=lambda *a, **k: out.append("WRITE"), _bundle=b)
    return rc, store, out, spec


def test_run_oos_ledger_lines_and_pair():
    rc, store, out, spec = run_one("TK_RULE_5")
    assert FakeReg.lines == ["TK_RULE_5_OOS_MIX_M_rule", "TK_RULE_5_OOS_MIXNOKR_M_rule", "TK_RULE_5_OOS_MIX_Q_rule", "TK_RULE_5_OOS_MIXNOKR_Q_rule"]      # 맞수·기준은 줄 없음
    assert out[0] == "LOCK" and out.count("LOCK") == 1                  # 계산 전에 잠금 1회
    js = store.jsons["lab/track/TK_RULE_5/oos.json"]
    c = js["cells"]["TK_RULE_5_M_rule"]
    assert c["rep"] is True and js["cells"]["TK_RULE_5_Q_rule"]["rep"] is False
    assert set(c["diffs"]) == {"2003", "2004"} and c["pair"]["n"] == 2          # 같은 시작 해끼리 짝 차이
    assert c["report_only"]["random"]["n"] == 3
    assert js["status"] in (V_PASSED, V_LOST, V_UNMEASURED)
    # RULE_9는 B6 한국 뺀 판(RULE_1형)과 같은 방식 — v 자료가 없으면 점수를 모름 → 측정 실패(통과 아님)
    rc9, store9, _, _ = run_one("TK_RULE_9")
    assert FakeReg.lines.count("TK_RULE_9_OOS_MIXNOKR_M_rule") == 1 and len(FakeReg.lines) == 4
    assert store9.jsons["lab/track/TK_RULE_9/oos.json"]["pass"] is False


V_PASSED, V_LOST, V_UNMEASURED = MX.PASSED, MX.LOST, MX.UNMEASURED


def test_pair_from_store_missing_is_unknown():
    assert MX.stored_diffs(Store(), "TK_RULE_5", ("Q", None)) is None
    assert MX.stored_diffs(Store({"lab/track/TK_RULE_5/oos.json": {"id": "TK_RULE_5", "cells": {}}}), "TK_RULE_5", ("Q", None)) is None
    assert MX.stored_diffs(Store({"lab/track/TK_RULE_5/oos.json": {"id": "X"}}), "TK_RULE_5", ("Q", None)) is None
    ok = {"lab/track/TK_RULE_5/oos.json": {"id": "TK_RULE_5", "cells": {"TK_RULE_5_Q_rule": {"diffs": {"2003": 0.01, "2004": None}}}}}
    assert MX.stored_diffs(Store(ok), "TK_RULE_5", ("Q", None)) == {2003: 0.01}
    rc, store, out, _ = run_one("TK_RULE_6")                            # 짝 상대(RULE_5) 결과가 없으면 잠그지 않고 자료 대기
    assert "LOCK" not in out and "lab/track/TK_RULE_6/oos.json" not in store.jsons and FakeReg.lines == [] and rc == 0


def test_run_oos_wait_does_not_lock():
    spec = specs()["TK_RULE_5"]
    store = Store({"lab/track/gates.json": {"sha": "c", "tests": {"TK_RULE_5": {"pass": True}}}})
    out = []
    rc = MX.run_oos(None, store, spec, "s", "c", "o", out.append, loaders={"us": lambda *a: (pd.DataFrame(), pd.Series(dtype=float), pd.DataFrame(), {"missing": ["가짜자료"]}),
                                                                            "k": lambda *a: (pd.DataFrame(), pd.DataFrame(), [])},
                    acquire=lambda *a, **k: out.append("LOCK"), writer=lambda *a, **k: None)
    assert rc == 0 and "LOCK" not in out and not store.jsons.get("lab/track/TK_RULE_5/oos.json")
    # 관문 미통과도 잠그지 않는다
    out2 = []
    assert MX.run_oos(None, Store(), spec, "s", "c", "o", out2.append, acquire=lambda *a, **k: out2.append("LOCK"), writer=lambda *a, **k: None) == 0 and "LOCK" not in out2


def test_run_oos_calc_error_is_unmeasured():
    def boom(b):
        b["score_data"]["krw"] = b["score_data"]["krw"].iloc[:0]        # 점수 자료가 비어 계산 오류
    rc, store, out, _ = run_one("TK_RULE_5", tweak=boom)
    js = store.jsons["lab/track/TK_RULE_5/oos.json"]
    assert js["status"] == MX.UNMEASURED and js["pass"] is False and rc == 3


# ---------------------------------------------------------------- ⑦ 기존 14개 불변

def test_existing_verdicts_unchanged(monkeypatch):
    monkeypatch.setattr(SP, "REGISTRY", {})
    importlib.reload(T14)
    assert len(SP.REGISTRY) == 14 and not any(s.mix for s in SP.REGISTRY.values())      # 기존 14개에는 mix 설정이 없다
    # 기존 판정 함수는 그대로: 평균 > 0 · 유망 · 통과
    t = [{"diff": 0.01}, {"diff": 0.02}]
    assert V.judge_train(t) and not V.judge_train([{"diff": 0.0}]) and not V.judge_train([])
    assert V.is_promising(0.01, [0.1, 0.1, -1.0]) and not V.is_promising(0.01, [0.1, -1.0, -1.0])
    assert V.judge_pass({"knobs": 2, "etf": True, "korea": True}, True, 0.01, 0.01, 0.01) and not V.judge_pass({"knobs": 2, "etf": True, "korea": True}, True, 0.01, 0.01, 0.0)
    assert V.trial_count(2, 4, 678) == 684
    # 기존 테스트의 판·이웃·장부 줄 수 그대로(판 × (1 + 2 × 조절값))
    s = SP.REGISTRY["TK_RULE_1"]
    assert len(SP.variants(s)) * (1 + 2 * len(s.knobs)) == 14
    importlib.reload(TM)                                                 # 되돌려 다른 테스트가 등록을 보게


def test_pair_reading_and_report_helpers():
    from quant.lab.track import report as RP
    assert RP.pair_reading(0.002) == "한국 넣어도 손해도 이득도 없음 → 한국 뺀 판을 쓴다" and RP.pair_reading(-0.003).startswith("한국 넣어도")
    assert RP.pair_reading(0.01) == "한국 넣은 쪽이 낫다" and RP.pair_reading(-0.01) == "한국 뺀 쪽이 낫다" and RP.pair_reading(None) == "모름"
    d = {2003 + i: 0.01 * (i % 4 + 1) for i in range(12)}
    assert RP.nonoverlap_t(d) is not None and RP.nonoverlap_t({2003: 0.1, 2004: 0.2}) is None
    sp = RP.split_means({2003: 0.1, 2012: 0.3})
    assert sp["early"]["mean"] == pytest.approx(0.1) and sp["late"]["n"] == 1


# ---------------------------------------------------------------- 보고만 항목·주식 손절 끄기 전달

def test_rule8_report_only_items_and_stock_stop_off(monkeypatch):
    seen = []
    orig = MX.W3.table

    def spy(*a, **k):
        seen.append(k["run_kw"])
        return orig(*a, **k)
    monkeypatch.setattr(MX.W3, "table", spy)
    cells6 = {f"TK_RULE_6_{c}_rule": {"diffs": {"2003": 0.0, "2004": 0.0}} for c in "MQ"}
    partner = {"lab/track/TK_RULE_6/oos.json": {"id": "TK_RULE_6", "cells": cells6}}
    rc, store, out, spec = run_one("TK_RULE_8", jsons=partner, n_random=2, variants=True, tweak=lambda b: b["delist"].update({"900100": D("2003-06-30")}))
    assert seen and all(k["kr_buy_lag"] == 1 for k in seen)
    assert sum(1 for k in seen if k["stock_stop"] is True) == 4                  # 주식 칸이 없는 표(고루 들기·코스피200 보유 × 2판)만 True
    assert sum(1 for k in seen if k["stock_stop"] is False) == len(seen) - 4     # RULE_8: 주식 칸이 있는 모든 표(본 판·무작위·변형)는 주식 손절만 끔
    c = store.jsons["lab/track/TK_RULE_8/oos.json"]["cells"]["TK_RULE_8_Q_rule"]
    ro = c["report_only"]
    for k in ("cost_x2", "delay5", "div15", "delist", "k_hold"):
        assert k in ro and ro[k] is not None, (k, ro["errors"])
    assert ro["kr_hold"]["share"] is not None and "kinds" in ro and "split" in ro and "worst" in ro
    assert ro["worst"]["spx_mdd"] is not None                                    # S&P 낙폭과 나란히
    assert c["pair"]["n"] == 2 and c["criteria"]["c2"] == (c["pair"]["mean"] < 0)           # RULE_8: 차이 < 0이 가설 맞음
    if c["pair"]["mean"] >= 0:
        assert ro["stock_stop_loss"] == "주식 손절은 손해"
    assert FakeReg.lines == ["TK_RULE_8_OOS_MIX_M_rule", "TK_RULE_8_OOS_MIX_Q_rule"]              # 한국 뺀 판 없음


def test_random_means_all_known_or_bar_unknown():
    assert V.random_bar([0.01, float("nan")]) != V.random_bar([0.01, float("nan")])
    j = V.judge_mix(0.02, 0.01, 0.01, V.random_bar([0.01, float("nan")]), 0.01)
    assert j["pass"] is False and j["c3"] is False
