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
    return {"rets": r, "fx": fx, "div": pd.DataFrame(index=IDX), "kinds": kinds, "krw": krw, "score_data": sd, "delist": {}, "tradable": None, "data_version": "t",
            "kr_raw": r[[K]], "etf_dates": IDX, "stock_dates": IDX, "px_kr": None}      # 한국 원본·달력(잠그기 전 점검이 본다)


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
    kn = {k: v[0] for k, v in spec.knobs.items()}
    base = MX._memo_score(b, spec.score, kn)
    pool = MX._memo_score(b, spec.mix["pool"], kn, pool=True)
    d = D("2004-12-31")
    a1, a2, other = MX.random_decide(pool, 701, 0)(d), MX.random_decide(pool, 701, 0)(d), MX.random_decide(pool, 701, 1)(d)
    assert a1 == a2 and a1 != other                                     # 같은 씨앗·번호는 같은 선, 번호가 다르면 다름
    assert set(a1) == {k for k, v in base(d).items() if k == SPX or np.isfinite(v)}      # 주식이 없는 RULE_5는 전략과 같은 후보
    assert MX.random_decide(pool, 702, 0)(d) != a1                      # 씨앗이 다르면 다름
    assert "random" not in "".join(FakeReg.lines)


YEARS = [2003, 2004]


def partner_json(pid, diffs, status=None, errors=None):
    """짝 상대의 확인 결과 oos.json(가짜): 두 판(M·Q) 같은 diffs."""
    cells = {f"{pid}_{c}_rule": {"diffs": dict(diffs), "errors": dict(errors or {})} for c in "MQ"}
    return {f"lab/track/{pid}/oos.json": {"id": pid, "status": status or MX.LOST, "cells": cells}}


def run_one(sid, jsons=None, n_random=3, variants=False, tweak=None):
    spec = specs()[sid]
    b = make_bundle(spec)
    spec.mix["us"] = [c for c in spec.mix["us"] if c in b["rets"].columns]       # 합성 자료에는 미국 ETF가 5개뿐 — 점검이 없는 열을 '값 없음'으로 막지 않게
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
    ok = {"lab/track/TK_RULE_5/oos.json": {"id": "TK_RULE_5", "status": V_LOST, "cells": {"TK_RULE_5_Q_rule": {"diffs": {"2003": 0.01, "2004": 0.02}, "errors": {}}}}}
    assert MX.stored_diffs(Store(ok), "TK_RULE_5", ("Q", None)) == {2003: 0.01, 2004: 0.02}
    assert MX.stored_diffs(Store(ok), "TK_RULE_5", ("Q", None), years=YEARS) == {2003: 0.01, 2004: 0.02}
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
    partner = partner_json("TK_RULE_6", {"2003": 0.0, "2004": 0.0})
    rc, store, out, spec = run_one("TK_RULE_8", jsons=partner, n_random=2, variants=True, tweak=lambda b: b["delist"].update({"900100": D("2003-06-30")}))
    assert seen and all(k["kr_buy_lag"] == 1 for k in seen)
    assert sum(1 for k in seen if k["stock_stop"] is True) == 2                  # 주식 칸이 없는 표(코스피200 보유 × 2판)만 True
    assert sum(1 for k in seen if k["stock_stop"] is False) == len(seen) - 2     # RULE_8: 주식 칸이 있는 모든 표(본 판·고루 들기·무작위·변형)는 주식 손절만 끔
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


# ================================================================ 수정 1회차: Codex 지적 11개 (경우 표 .orch/CASES.md)

def _spec_bundle(sid):
    spec = specs()[sid]
    b = make_bundle(spec)
    spec.mix["us"] = [c for c in spec.mix["us"] if c in b["rets"].columns]
    return spec, b


# ---- 지적 3: 짝 상대가 일부 구간만 있음 → 모름
@pytest.mark.parametrize("sid", ["TK_RULE_6", "TK_RULE_8"])
def test_pair_partner_partial_or_failed_is_unknown(sid):
    good = {"2003": 0.01, "2004": 0.02}
    key = "lab/track/TK_RULE_5/oos.json"
    cell = ("Q", None)

    def sd(js, **kw):
        return MX.stored_diffs(Store({key: js}), "TK_RULE_5", cell, years=YEARS, **kw)
    ok = partner_json("TK_RULE_5", good)[key]
    assert sd(ok) == {2003: 0.01, 2004: 0.02}
    # 일부 해만·null·남는 해·유한하지 않은 값·빈 diffs
    for bad in ({"2003": 0.01}, {"2003": 0.01, "2004": None}, {**good, "2005": 0.0}, {"2003": 0.01, "2004": float("nan")}, {"2003": 0.01, "2004": float("inf")}, {}):
        assert sd(partner_json("TK_RULE_5", bad)[key]) is None, bad
    # 상대가 측정 실패·오류·상태 없음 / 읽기 예외 / 모양 오류 — 앞 회차 값(diffs)이 남아 있어도 모름
    assert sd(partner_json("TK_RULE_5", good, status=MX.UNMEASURED)[key]) is None
    assert sd(partner_json("TK_RULE_5", good, errors={"main": "Short"})[key]) is None
    assert sd({**ok, "status": None}) is None and sd({**ok, "id": "X"}) is None and sd([]) is None

    class Boom(Store):
        def get_json(self, key, default=None):
            raise RuntimeError("읽기 실패(가짜)")
    assert MX.stored_diffs(Boom(), "TK_RULE_5", cell, years=YEARS) is None
    # 실행: 일부 해만 있는 상대 → 잠그기 전 자료 대기(예전에는 겹치는 해 1개로 '통과')
    pid = specs()[sid].mix["pair"]                                                          # RULE_6의 상대 = RULE_5, RULE_8의 상대 = RULE_6
    for diffs, status in (({"2003": 0.01, "2004": None}, MX.LOST), (good, MX.UNMEASURED)):
        rc, store, out, _ = run_one(sid, jsons=partner_json(pid, diffs, status=status))
        assert "LOCK" not in out and rc == 0 and FakeReg.lines == [] and f"lab/track/{sid}/oos.json" not in store.jsons, (sid, diffs, status)
    rc, store, out, _ = run_one(sid, jsons=partner_json(pid, good))
    assert out[0] == "LOCK" and store.jsons[f"lab/track/{sid}/oos.json"]["status"] in (MX.PASSED, MX.LOST)       # 기준선: 다 갖춰지면 돈다


def test_equal_and_tax_matched_short_make_criteria_unknown(monkeypatch):
    spec, b = _spec_bundle("TK_RULE_5")
    ok = MX.evaluate_cell(b, spec, ("M", None), Store(), n_random=2, variants=False, years=YEARS)
    assert ok["errors"]["equal"] is None and ok["errors"]["tax_matched"] is None and ok["errors"].get("pair") is None and ok["errors"]["no_kr"] is None
    monkeypatch.setattr(MX.RP, "paired", lambda mine, other: {"n": 1, "mean": 0.5, "t": None})                       # 구간 1개만 겹친 큰 값
    monkeypatch.setattr(MX.RP, "vs_tax_matched", lambda t, h: {"n": 1, "mean": 0.5, "t": None, "nw_t": None, "wins": 1})
    r = MX.evaluate_cell(b, spec, ("M", None), Store(), n_random=2, variants=False, years=YEARS)
    assert r["errors"]["pair"] == "Short" and r["errors"]["equal"] == "Short" and r["errors"]["tax_matched"] == "Short"
    assert not r["criteria"]["c2"] and not r["criteria"]["c3"] and not r["criteria"]["c4"] and not r["criteria"]["pass"]


# ---- 지적 4: 잠그기 전 자료 점검
def _hole_kr(b):
    b["kr_raw"] = b["kr_raw"].drop(index=IDX[(IDX >= "2004-03-01") & (IDX <= "2004-04-30")])


def _nan_day(col):
    def tweak(b):
        b["rets"].loc[D("2004-03-10"), col] = np.nan
    return tweak


@pytest.mark.parametrize("name,tweak", [
    ("spx_one_day", _nan_day("SPX")),
    ("us_etf_hole", _nan_day("XLE")),
    ("windows_cut", lambda b: b.__setitem__("rets", b["rets"].iloc[:-30])),
    ("kospi_raw_hole", _hole_kr),
    ("kospi_raw_missing", lambda b: b.__setitem__("kr_raw", None)),
    ("etf_calendar_hole", lambda b: b.__setitem__("etf_dates", IDX[(IDX < "2004-03-01") | (IDX > "2004-04-30")])),
    ("stock_calendar_missing", lambda b: b.__setitem__("stock_dates", None)),
])
def test_data_gaps_wait_before_lock(name, tweak):
    rc, store, out, _ = run_one("TK_RULE_6", jsons=partner_json("TK_RULE_5", {"2003": 0.0, "2004": 0.0}), tweak=tweak)
    assert "LOCK" not in out and rc == 0 and FakeReg.lines == [], name              # 한 번뿐인 잠금을 쓰지 않는다
    assert "lab/track/TK_RULE_6/oos.json" not in store.jsons and out[-1] == "WRITE"
    rc, store, out, _ = run_one("TK_RULE_6", jsons=partner_json("TK_RULE_5", {"2003": 0.0, "2004": 0.0}))
    assert out[0] == "LOCK"                                                           # 기준선: 구멍이 없으면 잠그고 돈다


def test_kr_gap_names_stay_out_of_public_log():
    rc, store, out, _ = run_one("TK_RULE_5", tweak=_hole_kr)
    assert not any("K" == x or "(한국 자료" in str(x) for x in out)
    wait = store.jsons["lab/track/TK_RULE_5/oos_wait.json"]                            # 이름은 R2 oos_wait.json에만
    assert wait["kr_missing"] and all(isinstance(x, str) for x in wait["kr_missing"])


# ---- 지적 5·9: 무작위 맞수·후보 고루 들기의 후보
def test_random_pool_is_all_eligible_candidates_not_score_filtered():
    sd = _score_data({"9001%02d" % i: 0.002 * (i % 3 - 1) for i in range(12)})
    kn = KN
    for d in (D("2003-12-31"), D("2004-06-30"), DEC):
        scored = set(stock_keys(SR.rule6(d, sd, kn, None)))
        pool = SR.pool_rule6(d, sd, kn)
        assert len(set(stock_keys(pool))) == 12 > len(scored), d                    # 점수가 SPX보다 낮은 주식도 후보 — 맞수가 전략 점수로 걸러지지 않는다
        assert scored <= set(stock_keys(pool)) and SPX in pool and K in pool
        e = SR.etf_part(d, sd, kn)
        assert {k for k in e.index if np.isfinite(e[k])} <= set(pool)                # ETF 묶음도 SPX보다 낮은 후보를 포함
    spec, b = _spec_bundle("TK_RULE_6")
    pm = MX._memo_score(b, spec.mix["pool"], KN, pool=True)
    got = MX.random_decide(pm, 701, 3)(DEC)
    assert len(stock_keys(got)) == 12 and all(0.0 <= v <= 1.0 for v in got.values())
    # 시장 관문(RULE_7): 닫힌 날은 주식 후보 0, 열린 날은 RULE_6과 같은 후보
    down = _score_data({K: -0.003, "XLE": 0.001, "XLF": 0.001, "XLI": 0.001, "XLK": 0.001, "XLP": 0.001, "900001": 0.001})
    up = _score_data({K: 0.003, "XLE": -0.001, "XLF": -0.001, "XLI": -0.001, "XLK": -0.001, "XLP": -0.001, "900001": -0.001})
    assert stock_keys(SR.pool_rule7(DEC, down, kn)) == [] and len(stock_keys(SR.pool_rule7(DEC, up, kn))) == 12
    # m·r이 없는 주식(자료 모자람)은 후보가 아니다
    sd2 = _score_data(None)
    sd2["krw"] = sd2["krw"].copy()
    sd2["krw"].loc[:, "900100"] = np.nan
    assert "900100" not in SR.pool_rule6(DEC, sd2, kn) and "900101" in SR.pool_rule6(DEC, sd2, kn)


def test_equal_hold_pool_has_kr_etf_and_stocks():
    spec, b = _spec_bundle("TK_RULE_6")
    pe = MX._memo_score(b, spec.mix["pool_eq"], KN, pool=True)
    dec = MX.equal_decide(pe)(DEC)
    assert "900001" in dec and len(stock_keys(dec)) == 12 and K in dec and "XLE" in dec and dec[SPX] == 0.0       # 한국 ETF·주식까지 고루
    vals = [v for k, v in dec.items() if k != SPX]
    assert vals == sorted(vals, reverse=True) and len(set(vals)) == len(vals) and min(vals) > 0
    assert MX.equal_slots(b, spec) == (5 + 1 + 1, 12)                                # 미국 5 + K + 한국 ETF 1 / 주식 12
    s5, b5 = _spec_bundle("TK_RULE_5")
    assert MX.equal_slots(b5, s5) == (7, 0) and "900001" in MX.equal_decide(MX._memo_score(b5, s5.mix["pool_eq"], KN, pool=True))(DEC)
    s9, b9 = _spec_bundle("TK_RULE_9")
    assert MX.equal_slots(b9, s9) == (len(s9.mix["us"]) + 1, 0)                      # RULE_9는 한국 ETF·주식 후보 없음
    s7, _ = _spec_bundle("TK_RULE_7")
    assert s7.mix["pool_eq"] is SR.pool_rule6 and s7.mix["pool"] is SR.pool_rule7    # 고루 들기는 관문 없이, 무작위 맞수는 관문 따라


# ---- 지적 1·2: 묶음 만들기(환율 앞부분 NaN)·읽기 실패
def _inputs(fx_value=1300.0):
    days = pd.bdate_range("1998-01-02", "2013-12-31")
    rng = np.random.default_rng(3)
    rets = pd.DataFrame(rng.normal(0.0003, 0.01, (len(days), 3)), index=days, columns=["SPY", "XLE", "XLF"])
    fx = pd.Series(np.where(days < pd.Timestamp("2000-01-01"), np.nan, fx_value), index=days)            # 환율은 2000년 이후만 있다
    kd = days[days >= "2002-06-03"]
    k_ret = pd.DataFrame({K: rng.normal(0.0003, 0.01, len(kd))}, index=kd)
    return rets, fx, pd.DataFrame(index=days), k_ret, pd.DataFrame({K: 0.0}, index=kd)


def _loaders(fx_value=1300.0):
    import test_track_mix_data as TDATA
    rets, fx, div, k_ret, k_div = _inputs(fx_value)
    etf, stock = TDATA.load_etf(), TDATA.load_stock()
    return {"us": lambda *a: (rets, fx, div, {"missing": []}), "k": lambda *a: (k_ret, k_div, []),
            "etf": lambda *a: (etf, []), "stock": lambda *a: (stock, [])}


def test_load_bundle_trims_dates_before_fx_and_runs():
    spec = specs()["TK_RULE_6"]
    b, missing = MX.load_bundle(None, Store(), spec, _loaders())
    assert missing == [] and b is not None
    assert b["rets"].index[0] >= MX.MIX_PREP_START and b["fx"].notna().all() and b["krw"].index[0] >= MX.MIX_PREP_START      # 환율 없는 옛 날짜가 묶음에 없다
    assert set(b["kinds"].values()) >= {"us_etf", "kr_etf", "kr_stock"} and K in b["tradable"]["buy"].columns
    s2, _ = _spec_bundle("TK_RULE_6")                                                     # 같은 입력으로 build_bundle도 직접 성공
    r, f, dv, k, kd = _inputs()
    assert MX.build_bundle(specs()["TK_RULE_5"], r, f, dv, k, kd, None, None, {})["rets"].index[0] >= MX.MIX_PREP_START


def test_load_bundle_build_failure_is_wait_not_crash():
    spec = specs()["TK_RULE_6"]
    b, missing = MX.load_bundle(None, Store(), spec, _loaders(fx_value=0.0))                # 환율 0 → 묶음 만들기 예외
    assert b is None and missing == ["묶음 만들기 실패(ValueError)"]
    out = []
    store = Store({"lab/track/gates.json": {"sha": "c", "tests": {"TK_RULE_6": {"pass": True}}}, **partner_json("TK_RULE_5", {"2003": 0.0})})
    rc = MX.run_oos(None, store, spec, "s", "c", "o", out.append, loaders=_loaders(fx_value=0.0), acquire=lambda *a, **k: out.append("LOCK"), writer=lambda *a, **k: out.append("WRITE"))
    assert rc == 0 and "LOCK" not in out and out[-1] == "WRITE" and "lab/track/TK_RULE_6/oos.json" not in store.jsons


# ---- 지적 6: 상장폐지 −100% 판
def test_delist_found_from_listed_through_build_bundle():
    spec = specs()["TK_RULE_6"]
    b, missing = MX.load_bundle(None, Store(), spec, _loaders())
    assert missing == [] and b["kinds"].get("900130") == "kr_stock"
    assert b["delist"] == {"900130": D("2012-12-31")}                                      # 채우기(fill_life) 전 상장 표로 마지막 상장일을 센다
    plain = b["rets"]["900130"]
    assert (plain.loc["2013-01-01":] == 0.0).all()                                          # 채운 수익표는 폐지 뒤에도 0이라 마지막 유효일로는 못 찾는다
    rets, div = MX.variant_rets(b, "delist")
    assert rets.loc["2013-01-01", "900130"] == MX.DELIST_RET and (plain.loc["2013-01-01"] == 0.0)
    assert rets.drop(columns=["900130"]).equals(b["rets"].drop(columns=["900130"]))        # 다른 열은 그대로
    assert rets["900130"].loc[:"2012-12-31"].equals(plain.loc[:"2012-12-31"])             # 폐지 앞은 그대로
    # 폐지 종목이 없는 자료는 {} (오류 아님)
    assert MX.delisted(None, []) == {}
    # 한국 휴장일: k_ret에 없는 날은 코스피200도 못 사고판다(지적 8, 묶음 경로)
    gap_day = D("2013-05-06")
    assert gap_day in b["rets"].index
    r0, f0, dv0, k0, kd0 = _inputs()
    ld = _loaders()
    ld["k"] = lambda *a: (k0.drop(index=[gap_day]), kd0.drop(index=[gap_day]), [])
    b2, _ = MX.load_bundle(None, Store(), spec, ld)
    tb = b2["tradable"]
    assert not tb["buy"].at[gap_day, K] and not tb["sell"].at[gap_day, K] and tb["buy"].at[D("2013-05-07"), K] and tb["sell"].at[D("2013-05-03"), K]
    assert b2["px_kr"] is not None and "900130" in b2["px_kr"].columns


# ---- 지적 8: 코스피200(K) 한국 휴장
def test_k_column_tradable_only_on_kr_days():
    idx = IDX[:30]
    kd = idx.delete([5, 6])                                                                 # 한국 휴장 2일(미국은 열림)
    kinds = {K: "kr_etf", "XLE": "us_etf"}
    tb = MX.build_tradable(None, None, idx, kinds, k_dates=kd)
    assert list(tb["buy"].columns) == [K] and "XLE" not in tb["buy"].columns             # 미국 열은 늘 가능(표에 없음)
    for side in ("buy", "sell"):
        assert [bool(x) for x in tb[side][K]] == [i not in (5, 6) for i in range(30)]
    legacy = MX.build_tradable(None, None, idx, kinds)                                      # k_dates를 모르면 K 열 없음(예전 동작)
    assert K not in legacy["buy"].columns
    # 장부: 휴장일에 정해진 K 매수는 다음 가능한 날로 미뤄진다
    from quant.lab.track import book as B
    rets = pd.DataFrame({"SPX": 0.0004, K: 0.0005}, index=IDX)
    fx = pd.Series(1300.0, index=IDX)
    dates = IDX[IDX >= "2003-01-02"]
    hol = [dates[3]]
    kd2 = IDX.delete([IDX.get_loc(h) for h in hol])
    tab = MX.build_tradable(None, None, IDX, kinds, k_dates=kd2)
    res = B.run_window(rets, fx, pd.DataFrame(index=IDX), dates[0], dates[40], lambda d: {SPX: 0.0, K: 1.0}, 1, 0, "M", lambda c: "spx" if c == SPX else "kr_etf", tradable=tab)
    assert all(t["date"] not in hol for t in res["trades"])


# ---- 지적 7: 한국을 든 시간 비율·칸 성적
def _coll(trades, days=None):
    days = IDX[(IDX >= "2003-01-02") & (IDX <= "2005-12-30")] if days is None else days
    return [(2003, days[0], days[-1], {"trades": trades})], days


def test_kr_hold_partial_sell_keeps_position_open():
    krw = pd.DataFrame({SPX: 0.0, "900100": 0.001}, index=IDX)
    kinds = {"900100": "kr_stock"}
    coll, days = _coll([])
    t = lambda side, d, left=None: {"date": d, "ticker": "900100", "side": side, "krw": 1e6, **({} if left is None else {"left": left})}  # noqa: E731
    year_end = days[days <= "2003-12-31"][-1]
    # 3년 내내 들고 첫해 말에 1%만 판 경우(연말 비례 매도) — 보유는 끝나지 않는다
    c1, _ = _coll([t("buy", days[0]), t("sell", year_end, left=0.99)])
    assert MX.kr_hold_stats(c1, krw, kinds)["share"] > 0.99
    # 일부 매도 → 나중에 전량 매도: 전량 매도일에 닫는다 / 전량 매도 → 다시 사기: 새 보유
    mid = days[len(days) // 2]
    c2, _ = _coll([t("buy", days[0]), t("sell", year_end, left=0.5), t("sell", mid, left=0.0)])
    s2 = MX.kr_hold_stats(c2, krw, kinds)
    assert s2["share"] == pytest.approx((np.asarray((days > days[0]) & (days <= mid))).mean()) and s2["n_holds"] == 1
    c3, _ = _coll([t("buy", days[0]), t("sell", year_end, left=0.0), t("buy", mid), t("sell", days[-5], left=0.0)])
    s3 = MX.kr_hold_stats(c3, krw, kinds)
    assert s3["n_holds"] == 2 and 0.3 < s3["share"] < 0.9
    # 순서 반대: 같은 날 전량 매도 뒤 매수 / 매수 뒤 일부 매도 — 장부 순서 그대로
    c4, _ = _coll([t("sell", year_end, left=0.0), t("buy", year_end)])
    assert MX.kr_hold_stats(c4, krw, kinds)["n_holds"] == 1                                # 안 열린 보유의 매도는 무시, 뒤 매수는 끝까지
    # left 키가 없는 옛 줄은 전량 매도로 본다(기존 동작)
    c5, _ = _coll([t("buy", days[0]), t("sell", year_end)])
    assert MX.kr_hold_stats(c5, krw, kinds)["share"] < 0.4
    # 한국 매수가 없는 구간
    c6, _ = _coll([])
    assert MX.kr_hold_stats(c6, krw, kinds) == {"share": 0.0, "n_holds": 0, "excess": None, "excess_etf": None, "excess_stock": None}


def test_trade_rows_carry_left_quantity():
    from quant.lab.household import Costs5
    from quant.lab.track.book import _Acct
    a = _Acct({"SPX": "spx", "KS": "kr_stock", "UE": "us_etf"}, Costs5(0.0, 0.0, 0.0))
    row = pd.Series({"SPX": 1.0, "KS": 100.0, "UE": 100.0})
    d0 = D("2004-01-02")
    a.buy("KS", 4e6, row, 1300.0, d0)                                                       # 투자금 1천만 원 안에서 둘 다
    a.buy("UE", 4e6, row, 1300.0, d0)
    q_ks, q_ue = a.b.q["KS"], a.b.q["UE"]
    a.sell("KS", row, 1300.0, d0, qty=q_ks / 4)
    a.sell("UE", row, 1300.0, d0, qty=q_ue / 4)
    sells = [t for t in a.hh.trades if t["side"] == "sell"]
    assert sells[0]["left"] == pytest.approx(q_ks * 0.75) and sells[1]["left"] == pytest.approx(q_ue * 0.75)      # 일부 매도: 남은 수량 > 0
    a.sell("KS", row, 1300.0, d0)
    a.sell("UE", row, 1300.0, d0)
    sells = [t for t in a.hh.trades if t["side"] == "sell"]
    assert sells[2]["left"] == 0.0 and sells[3]["left"] == 0.0 and all("left" not in t for t in a.hh.trades if t["side"] == "buy")


# ---- 지적 10: 빠진 보고만 항목·결과 md
def test_rule4_kr_effect_and_fractional_share_rate():
    ok = {"id": "TK_RULE_4", "cells": {"a": {"kr": 0.03, "us_bowl": 0.01}, "b": {"kr": 0.02, "us_bowl": 0.02}, "c": {"kr": None, "us_bowl": 0.1}}}
    got = MX.rule4_kr_effect(Store({"lab/track/TK_RULE_4/oos.json": ok}))
    assert got["n"] == 2 and got["mean"] == pytest.approx(0.01)
    assert MX.rule4_kr_effect(Store()) is None and MX.rule4_kr_effect(Store({"lab/track/TK_RULE_4/oos.json": {"id": "TK_RULE_4", "cells": {}}})) is None
    assert MX.rule4_kr_effect(Store({"lab/track/TK_RULE_4/oos.json": {"id": "X"}})) is None
    days = IDX[:10]
    trade = lambda t, krw=1e6, side="buy": {"date": days[3], "ticker": t, "side": side, "krw": krw}  # noqa: E731
    kinds = {"900100": "kr_stock", "900001": "kr_etf", K: "kr_etf", "XLE": "us_etf"}
    px = pd.DataFrame({"900100": 5e6, "900001": 5e5, K: 5e9, "XLE": 5e9}, index=days)
    coll = [(2003, days[0], days[-1], {"trades": [trade("900100"), trade("900001"), trade(K), trade("XLE"), trade("900100", side="sell"), trade("없는코드")]})]
    fs = MX.frac_share_rate(coll, px, kinds)
    assert fs == {"n": 2, "share": 0.5}                                                      # 주식 500만원짜리 한 주 > 매수 100만원, ETF 50만원 한 주 < 100만원
    assert MX.frac_share_rate(coll, None, kinds) == {"n": 0, "share": None}
    assert MX.frac_share_rate(coll, px.iloc[:0], kinds) == {"n": 0, "share": None}
    assert MX.frac_share_rate([(2003, days[0], days[-1], {"trades": [trade("900100", krw=1e12)]})], px, kinds) == {"n": 1, "share": 0.0}   # 아주 큰 금액


def test_report_lines_have_period_table_and_report_only_items():
    spec, b = _spec_bundle("TK_RULE_8")
    px = pd.DataFrame(5e6, index=IDX, columns=[c for c, k in b["kinds"].items() if k in ("kr_stock", "kr_etf") and c != K])
    b["px_kr"] = px
    store = Store({**partner_json("TK_RULE_6", {"2003": 0.0, "2004": 0.0}),
                   "lab/track/TK_RULE_4/oos.json": {"id": "TK_RULE_4", "cells": {"a": {"kr": 0.03, "us_bowl": 0.01}}}})
    b["delist"] = {"900100": D("2003-06-30")}
    r = MX.evaluate_cell(b, spec, ("Q", None), store, n_random=2, variants=True, years=YEARS)
    text = MX.cell_line("TK_RULE_8_Q_rule", True, r)
    for must in ("2003~2011", "2012~2022", "이긴 구간", "안 겹치는 구간 t", "최악 구간", "S&P", "연 교체", "연 손절", "한국을 든 시간 비율", "자산 종류별 세금·비용",
                 "비용 2배", "5거래일 늦춘 체결", "코스피200 그냥 보유", "배당 연 1.5%", "상장폐지 −100%", "소수점 매수 가정 점검", "TK_RULE_4 한국 판의 넣은 − 뺀 차이 +2.00%p"):
        assert must in text, must
    assert "9001" not in text and "모름" not in text.split("소수점")[1].split("\n")[0]               # 한국 종목 코드는 없다 / 소수점 비율은 구했다
    ro = r["ro"]
    assert ro["frac_share"]["n"] > 0 and ro["frac_share"]["share"] == 1.0 and ro["rule4_kr_diff"]["n"] == 1
    # 변형 판이 없는 실행·자료 없는 항목은 '모름'으로 적는다(오류 아님)
    r2 = MX.evaluate_cell(_spec_bundle("TK_RULE_5")[1], _spec_bundle("TK_RULE_5")[0], ("M", None), Store(), n_random=2, variants=False, years=YEARS)
    t2 = MX.cell_line("TK_RULE_5_M_rule", True, r2)
    assert "TK_RULE_4 한국 판의 넣은 − 뺀 차이 모름" in t2 and "한국 주식 배당" not in t2 and "소수점 매수 가정 점검: 한 주 값이 매수 금액보다 큰 한국 매수 모름(매수 0건)" in t2


# ---- 지적 11: 짝 문장
def test_pair_reading_matches_what_each_test_compares():
    from quant.lab.track import report as RP
    kinds = {i: s.mix["pair_kind"] for i, s in specs().items()}
    assert kinds == {"TK_RULE_5": "kr", "TK_RULE_6": "stock", "TK_RULE_7": "gate", "TK_RULE_8": "stop", "TK_RULE_9": "kr"}
    for sid in ("TK_RULE_5", "TK_RULE_9"):                                                  # 한국 뺀 판과 비교하는 판만 '한국 뺀 판을 쓴다'
        assert RP.pair_reading_kind(kinds[sid], 0.001) == "한국 넣어도 손해도 이득도 없음 → 한국 뺀 판을 쓴다"
        assert RP.pair_reading_kind(kinds[sid], 0.01) == "한국 넣은 쪽이 낫다" and RP.pair_reading_kind(kinds[sid], -0.01) == "한국 뺀 쪽이 낫다"
    for sid, word in (("TK_RULE_6", "한국 주식"), ("TK_RULE_7", "관문"), ("TK_RULE_8", "손절")):
        for m in (0.01, -0.01, 0.0, 0.003, -0.003):
            s = RP.pair_reading_kind(kinds[sid], m)
            assert word in s and "한국 뺀 판을 쓴다" not in s and "한국 넣은 쪽이 낫다" not in s and "한국 뺀 쪽이 낫다" not in s, (sid, m, s)
        assert RP.pair_reading_kind(kinds[sid], None) == "모름" and RP.pair_reading_kind(kinds[sid], float("nan")) == "모름"
    assert RP.pair_reading_kind("stock", 0.01) != RP.pair_reading_kind("stock", -0.01) and RP.pair_reading_kind("nope", 0.01) == "모름"
    # 실행 결과의 문장도 판마다 다르다
    spec, b = _spec_bundle("TK_RULE_8")
    r = MX.evaluate_cell(b, spec, ("Q", None), Store(partner_json("TK_RULE_6", {"2003": 0.0, "2004": 0.0})), n_random=2, variants=False, years=YEARS)
    assert "손절" in r["ro"]["pair_reading"] and "한국 뺀" not in r["ro"]["pair_reading"]
