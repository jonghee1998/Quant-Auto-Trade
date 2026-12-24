"""통합 바구니(#701) RULE_5~9: 등록·대표 판·통과 기준·무작위 맞수·시장 관문·가치 순위·후보 고루 들기·한국 뺀 판 차이·잠그기 전 점검.
합성 시세·가짜 종목·가짜 연결만 — 인터넷·DB 없음. 종목 이름·코드는 모두 가짜 값."""
import dataclasses
import json
import math
import os
import re
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from mixhelp import IDX, US, YEARS, FakeConn, FakeStore, make_bundle, ts
from quant.lab.household import Costs5
from quant.lab.track import book as B
from quant.lab.track import feats as FE
from quant.lab.track import mixdata as MD
from quant.lab.track import mixrun as MX
from quant.lab.track import mixscore as MS
from quant.lab.track import rules as R
from quant.lab.track import run as TR
from quant.lab.track import spec as SP
from quant.lab.track import tests_mix as TM
from quant.lab.track import verdict as V

ROOT = Path(__file__).resolve().parents[1]
IDS = ["TK_RULE_5", "TK_RULE_6", "TK_RULE_7", "TK_RULE_8", "TK_RULE_9"]
OLD14 = ["TK_RULE_1", "TK_RULE_2", "TK_RULE_3", "TK_RULE_4", "TK_ML_1", "TK_ML_2", "TK_ML_3", "TK_ML_5", "TK_DL_1", "TK_DL_2", "TK_DL_3", "TK_DL_4", "TK_DL_5", "TK_ETC_5"]
ZERO = Costs5(0.0, 0.0, 0.0)


def info(sid):
    return TM.MIX[sid]


def run_one(sid, tmp_path, bundle, *, store=None, conn=None, n_random=2, years=YEARS, log=None):
    spec = SP.REGISTRY[sid]
    store = store or FakeStore([sid])
    conn = conn if conn is not None else FakeConn()
    rc = MX.run_oos(conn, store, spec, "sha", "CODE", tmp_path, log or (lambda s: None), bundle=bundle, years=years, n_random=n_random)
    return rc, conn, store


# ---------------------------------------------------------------- ① 등록·줄 수
def test_five_tests_registered_and_ledger_lines_14():
    for sid in IDS:
        s = SP.REGISTRY[sid]
        assert s.gated and s.universe == "mixed" and s.rebal == ("M", "Q") and s.first_year == 2003 and len(s.knobs) <= 3
        assert all(v[0] == v[1] == v[2] for v in s.knobs.values())            # 이웃 없음(조절값 고정)
    assert not any(k in SP.REGISTRY for k in ("TK_ML_6", "TK_ML_7", "TK_ML_8"))     # 바탕 탈락, 시도 0
    assert TM.expected_ledger_lines() == 14
    assert sum(len(R.REBAL) for _ in IDS) == 10 and sum(len(R.REBAL) for i in IDS if info(i).partner_kind == "kr_less") == 4


def test_all_five_write_14_ledger_lines_and_no_trial_for_random(tmp_path):
    total = 0
    for sid in IDS:
        b = make_bundle(n_ke=2, n_ks=4 if info(sid).main.stock else 0, x=_x() if info(sid).main.score == "r1" else None)
        rc, conn, _ = run_one(sid, tmp_path, b)
        assert len(conn.locks()) == 1 and len(conn.lines()) == TM.expected_ledger_lines([sid])
        assert all(r["period"] == "oos_mix" for r in conn.rows)
        total += len(conn.lines())
    assert total == 14


def _x():
    return pd.DataFrame(np.random.default_rng(5).normal(size=(20, len(US))), index=pd.date_range("1983-07-01", periods=20, freq="YS-JUL"), columns=US)


# ---------------------------------------------------------------- ② 대표 판
def test_representative_cells_m_for_5_9_q_for_6_7_8():
    assert {i: info(i).rep for i in IDS} == {"TK_RULE_5": "M", "TK_RULE_6": "Q", "TK_RULE_7": "Q", "TK_RULE_8": "Q", "TK_RULE_9": "M"}


# ---------------------------------------------------------------- ③ 통과 기준
GOOD = dict(mean_diff=0.01, pair_mean=0.01, eq_mean=0.01, rand_p90=0.005, tax_mean=0.01, n_windows=20, expected=20)


def test_pass_requires_all_four_criteria_positive():
    assert V.judge_mix(**GOOD)["pass"] is True
    for k in ("mean_diff", "pair_mean", "eq_mean", "tax_mean"):
        for bad in (0.0, -0.01, float("nan"), None, float("inf") * -1):
            assert V.judge_mix(**{**GOOD, k: bad})["pass"] is False, (k, bad)
    assert V.judge_mix(**{**GOOD, "rand_p90": 0.01})["pass"] is False               # 정확히 같으면 '높음'이 아니다
    assert V.judge_mix(**{**GOOD, "rand_p90": 0.02})["pass"] is False
    assert V.judge_mix(**{**GOOD, "rand_p90": None})["pass"] is False
    assert V.judge_mix(**{**GOOD, "n_windows": 0, "expected": 0})["pass"] is False           # 구간 0개
    assert V.judge_mix(**{**GOOD, "n_windows": 19})["pass"] is False                         # 구간 모자람
    assert V.judge_mix(**{**GOOD, "eq_mean": 1e308 * 10})["pass"] is False                    # 아주 큰 값(inf)은 모름
    assert V.judge_mix(**{**GOOD, "mean_diff": 1e-300, "rand_p90": 0.0})["pass"] is True      # 아주 작은 양수는 양수


def test_rule8_pair_hypothesis_negative_difference():
    assert V.judge_mix(**{**GOOD, "pair_mean": -0.01}, negative=True)["pass"] is True
    assert V.judge_mix(**{**GOOD, "pair_mean": 0.01}, negative=True)["pass"] is False
    assert V.judge_mix(**{**GOOD, "pair_mean": 0.0}, negative=True)["pass"] is False
    assert V.judge_mix(**{**GOOD, "pair_mean": None}, negative=True)["pass"] is False
    assert info("TK_RULE_8").negative and not any(info(i).negative for i in IDS if i != "TK_RULE_8")
    ev = {"rep": "Q", "rand_n": 2, "mean_diff": 0.01, "n_windows": 2, "expected": 2, "pair": {"mean": 0.002}, "eq_mean": 0.01, "rand_p90": 0.0, "tax_mean": 0.01,
          "verdict": V.judge_mix(**{**GOOD, "pair_mean": 0.002, "n_windows": 2, "expected": 2}, negative=True)}
    md = MX.cell_md("TK_RULE_8", info("TK_RULE_8"), ev, {}, None, TR.LOST)
    assert "주식 손절은 손해" in md                                                  # 차이 ≥ 0
    ev["pair"]["mean"] = -0.002
    assert "주식 손절은 손해" not in MX.cell_md("TK_RULE_8", info("TK_RULE_8"), ev, {}, None, TR.PASSED)


# ---------------------------------------------------------------- ④ 무작위 맞수
def test_random_counterparts_not_in_trials_or_ledger(tmp_path):
    assert MS.N_RANDOM == 200 and MS.SEED == 701
    counts = []
    for n in (1, 6):
        b = make_bundle(n_ke=2)
        rc, conn, _ = run_one("TK_RULE_5", tmp_path, b, n_random=n)
        counts.append(len(conn.lines()))
        with conn.cursor() as cur:
            cur.execute("select count(*) from experiments where not final and strategy not like '%!_LOCK' escape '!'")
            assert cur.fetchone()[0] == len(conn.lines()) == 4
    assert counts == [4, 4]
    ctx = MX.Ctx(make_bundle(n_ke=2), {"mom_m": 11, "trend_m": 10}, YEARS)
    assert MX.random_means(ctx, info("TK_RULE_5").main, "M", 3) == MX.random_means(ctx, info("TK_RULE_5").main, "M", 3)     # 씨앗 고정


def test_random_counterpart_uses_all_eligible_candidates():
    b = make_bundle(n_ke=2, n_ks=12, ks_drifts=[-0.003, 0.001])             # 짝수 번째 주식은 전략 점수가 SPX보다 한참 낮다
    sc = MS.Scorer(b, info("TK_RULE_6").main, {"mom_m": 11, "trend_m": 10})
    d = ts("2005-06-30")
    cand = sc.cands(d)
    assert len(cand["stock"]) == 12 and len(cand["etf"]) >= 4
    seen_s, seen_e = set(), set()
    for k in range(40):
        got = sc.random_decide(k)(d)
        seen_e |= {a for a in got if a in cand["etf"]}
        seen_s |= {a for a in got if a in cand["stock"]}
        assert set(cand["etf"]) <= set(got)                                   # ETF 후보는 모두 점수를 받는다(SPX 문턱은 점수로)
    assert seen_s == set(cand["stock"])                                        # 전략이 걸러 낼 낮은 점수 종목도 맞수는 뽑는다
    strat = sc.decide(d)
    assert len([a for a in strat if a.startswith("KS_")]) < 12


# ---------------------------------------------------------------- ⑤ 시장 관문
def test_market_gate_blocks_kr_stocks_when_k_not_above_spx():
    low = make_bundle(n_ks=8, k_drift=-0.004, ks_drift=0.002)
    high = make_bundle(n_ks=8, k_drift=0.004, ks_drift=0.002)
    g, f = info("TK_RULE_7").main, info("TK_RULE_6").main
    kn = {"mom_m": 11, "trend_m": 10}
    for d in ("2005-06-30", "2005-12-30"):
        p = MS.Scorer(low, g, kn).parts(ts(d))
        assert p["etf"]["K"] <= p["spx"]
        assert not [a for a in MS.Scorer(low, g, kn).decide(ts(d)) if a.startswith("KS_")]
        assert [a for a in MS.Scorer(low, f, kn).decide(ts(d)) if a.startswith("KS_")]                  # 관문 없는 RULE_6은 같은 날 주식 후보가 있다
    ph = MS.Scorer(high, g, kn).parts(ts("2005-06-30"))
    assert ph["etf"]["K"] > ph["spx"] and [a for a in MS.Scorer(high, g, kn).decide(ts("2005-06-30")) if a.startswith("KS_")]


def test_market_gate_closed_when_k_score_unknown():
    b = make_bundle(n_ks=4, k=False)
    sc = MS.Scorer(b, info("TK_RULE_7").main, {"mom_m": 11, "trend_m": 10})
    assert not sc.gate_open(sc.parts(ts("2005-06-30")))


# ---------------------------------------------------------------- ⑥ 코스피200 v 없음 → 0.5
def test_k_value_rank_is_half():
    b = make_bundle(x=_x())
    sc = MS.Scorer(b, info("TK_RULE_9").main, {"mom_m": 11, "trend_m": 10, "w_val": 1 / 3})
    d = ts("2005-06-30")
    i = sc.p.pos(d)
    names = [*US, "K"]
    m, r, v = (sc.p.f[k].iloc[i] for k in ("m", "r", "v"))
    assert np.isnan(v["K"]) and np.isfinite(v[US]).all()
    idx = [*names, "SPX"]
    rm, rr = m.reindex(idx).rank(pct=True), r.reindex(idx).rank(pct=True)
    want = (1 / 3) * 0.5 + (1 - 1 / 3) / 2 * (rm["K"] + rr["K"])
    got = sc.parts(d)["etf"]["K"]
    assert got == pytest.approx(want)
    assert sc.parts(d)["spx"] == pytest.approx((1 / 3) * m.reindex(idx).rank(pct=True)["SPX"] * 0 + (1 / 3) * sc._row("v", i).reindex(idx).rank(pct=True)["SPX"]
                                                  + (1 - 1 / 3) / 2 * (rm["SPX"] + rr["SPX"]))


# ---------------------------------------------------------------- ⑦ 기존 14개 불변
def test_existing_14_unchanged():
    assert all(i in SP.REGISTRY for i in OLD14)
    snap = {i: (SP.REGISTRY[i].n_e, SP.REGISTRY[i].n_s, SP.REGISTRY[i].rebal, SP.REGISTRY[i].gated, SP.REGISTRY[i].universe) for i in OLD14}
    assert snap["TK_RULE_4"] == (3, 0, ("M", "Q"), True, "bowl") and snap["TK_RULE_1"][:2] == (2, 0)
    assert V.judge_pass({"knobs": 3, "etf": True, "korea": True}, True, 0.01, 0.01, 0.01) is True        # 기존 판정은 그대로
    assert V.judge_pass({"knobs": 3, "etf": True, "korea": True}, True, 0.01, 0.01, 0.0) is False
    b = make_bundle(n_ke=0)
    dec = lambda d: {"SPX": 0.0, "UA": 1.0}  # noqa: E731
    a, z = B.window_bounds(b.book.index, [2003], us_calendar=True)[0]
    kw = dict(costs=ZERO, fee_gap=0.0)
    old = B.run_window(b.book, b.fx, b.div, a, z, dec, 2, 0, "M", b.kind_of, **kw)
    hooked = B.run_window(b.book, b.fx, b.div, a, z, dec, 2, 0, "M", b.kind_of, on_day=lambda *x: None, **kw)
    assert old["liq"] == hooked["liq"] and old["trades"] == hooked["trades"] and old["swaps"] == hooked["swaps"]


# ---------------------------------------------------------------- 후보 고루 들기
def _eq(b, sid="TK_RULE_5", year=2003, rebal="M", trace=None, var=None, costs=ZERO, fee_gap=0.0):
    ctx = MX.Ctx(b, {"mom_m": 11, "trend_m": 10}, [year])
    v = var or info(sid).main
    a, z = ctx.bounds()[0]
    return MX.equal_hold_window(ctx, v, ctx.scorer(v), a, z, rebal, costs=costs, fee_gap=fee_gap, trace=trace)


def _block(b, col, side, start, end):
    """col의 side(buy/sell)를 start~end(포함) 동안 거래 불가로 만든다(나머지는 가능)."""
    tab = {s: pd.DataFrame(True, index=b.book.index, columns=b.book.columns) for s in ("buy", "sell")}
    for sd in ([side] if side != "both" else ["buy", "sell"]):
        tab[sd].loc[ts(start):ts(end), col] = False
    b.tradable = tab
    return b


def _first_dec(b, sid="TK_RULE_5", col="KE_0"):
    sc = MS.Scorer(b, info(sid).main, {"mom_m": 11, "trend_m": 10})
    return next(x for x in MD.decision_days(IDX) if x >= ts("2003-01-02") and col in sc.cands(x)["etf"])


def test_equal_hold_spx_weight_zero_without_kr_etf():
    tr = []
    _eq(make_bundle(n_ke=0, flat=True), trace=tr)                          # 한국 ETF가 없는 구간: 후보 = 미국 3 + 코스피200
    assert tr and {t["ticker"] for t in tr if t["side"] == "buy"} == {"UA", "UB", "UC", "K"}
    assert "SPX" not in {t["ticker"] for t in tr}                          # SPX 비중 0
    first = [t for t in tr if t["side"] == "buy"][:4]
    assert [t["krw"] for t in first] == pytest.approx([R.CAPITAL / 4] * 4)


def test_equal_hold_early_window_unchanged_by_later_candidates():
    base = _eq(make_bundle(n_ke=0), year=2003)
    more = _eq(make_bundle(n_ke=6, ke_from="2006-01-03"), year=2003)       # 2003~2005 구간이 끝난 뒤에 후보가 6개 생김
    assert more == base
    changed = _eq(make_bundle(n_ke=6, ke_from="2004-06-01"), year=2003)    # 구간 안에서 생기면 달라진다(점검이 둔하지 않음)
    assert changed != base


def test_equal_hold_new_candidate_rebalanced_next_decision():
    b = make_bundle(n_ke=1, ke_from="2004-01-02", flat=True)
    tr = []
    _eq(b, trace=tr)
    sc = MS.Scorer(b, info("TK_RULE_5").main, {"mom_m": 11, "trend_m": 10})
    month_ends = [d for d in MD.decision_days(IDX) if ts("2003-01-02") <= d < ts("2005-12-30")]
    dec = next(d for d in month_ends if "KE_0" in sc.cands(d)["etf"])      # 후보가 처음 생긴 결정일(m이 생기는 날부터 — 그 앞 결정일에는 없음)
    assert "KE_0" not in sc.cands(month_ends[month_ends.index(dec) - 1])["etf"] and len(sc.cands(dec)["etf"]) == 5
    nxt = lambda d, k: IDX[IDX.get_loc(d) + k]  # noqa: E731
    sells = [t for t in tr if t["side"] == "sell" and t["date"] == nxt(dec, 1)]
    buys = [t for t in tr if t["side"] == "buy" and t["ticker"] == "KE_0"]
    assert {t["ticker"] for t in sells} == {"UA", "UB", "UC", "K"}
    assert [t["krw"] for t in sells] == pytest.approx([R.CAPITAL * (0.25 - 0.20)] * 4)         # 1/4 → 1/5: 넘치는 만큼만
    assert len(buys) == 1 and buys[0]["krw"] == pytest.approx(R.CAPITAL * 0.20)                # 모자라는 만큼만(손 계산 20%)
    assert buys[0]["date"] == nxt(dec, 2)                                                       # 미국을 팔아 한국을 살 때는 하루 더 늦게(d+2)
    assert not [t for t in tr if t["date"] < nxt(dec, 1) and t["side"] == "sell"]                 # 그 전에는 파는 매매 없음(목록이 그대로)


def test_equal_hold_no_trade_when_list_unchanged():
    tr = []
    _eq(make_bundle(n_ke=0), trace=tr)                                           # 수익이 있어 비중이 흩어져도(목록이 그대로) 다시 맞추지 않는다
    assert tr and {t["date"] for t in tr} == {ts("2003-01-02")}                  # 첫날 한 번 산 뒤 목록이 그대로면 매달 결정일에도 매매가 없다


def test_equal_hold_stock_share_goes_to_etf_when_no_stock():
    b = make_bundle(n_ks=4, ks_from="2006-01-03", flat=True)             # 주식은 구간 뒤에야 생김
    tr = []
    _eq(b, sid="TK_RULE_6", trace=tr)
    buys = [t for t in tr if t["side"] == "buy"]
    assert {t["ticker"] for t in buys} == {"UA", "UB", "UC", "K"} and sum(t["krw"] for t in buys) == pytest.approx(R.CAPITAL)
    tr2 = []
    _eq(make_bundle(n_ks=4, ks_from="2003-01-02", n_ke=0, flat=True), sid="TK_RULE_6", trace=tr2)       # 주식이 있으면 주식 50% 상한
    s_amt = sum(t["krw"] for t in tr2 if t["side"] == "buy" and t["ticker"].startswith("KS_"))
    assert s_amt == pytest.approx(R.CAPITAL * 0.5) and "SPX" not in {t["ticker"] for t in tr2}


def test_equal_hold_us_to_kr_buy_lags_one_day_and_kr_to_us_not():
    b = make_bundle(n_ke=1, ke_from="2004-01-02", flat=True)
    tr = []
    _eq(b, trace=tr)
    sc = MS.Scorer(b, info("TK_RULE_5").main, {"mom_m": 11, "trend_m": 10})
    d = next(x for x in MD.decision_days(IDX) if x >= ts("2003-01-02") and "KE_0" in sc.cands(x)["etf"])
    sell_day = IDX[IDX.get_loc(d) + 1]
    kb = [t["date"] for t in tr if t["side"] == "buy" and t["ticker"] == "KE_0"]
    assert kb == [IDX[IDX.get_loc(d) + 2]] and sell_day not in kb                 # 미국을 팔아 한국을 사면 d+2
    # 한국 → 미국: 한국 후보가 사라지면(자격 잃음) 미국 매수는 늦추지 않는다(d+1에 판 돈으로 같은 날)
    b2 = make_bundle(n_ke=1, ke_from="2002-01-02", flat=True)
    b2.elig_etf.memo.clear()
    cut = ts("2004-06-30")
    b2.elig_etf.fn = lambda x: ["KE_0"] if x < cut else []
    tr2 = []
    _eq(b2, trace=tr2)
    dn = next(x for x in MD.decision_days(IDX) if x >= cut)
    sold = [t["date"] for t in tr2 if t["side"] == "sell" and t["ticker"] == "KE_0"]
    assert sold and sold[0] == IDX[IDX.get_loc(dn) + 1]


def test_equal_hold_blocked_asset_defers_only_itself_first_day():
    b = _block(make_bundle(n_ke=0), "K", "buy", "2003-01-02", "2003-03-31")      # 코스피200만 첫날부터 3월 말까지 못 산다
    tr = []
    _eq(b, trace=tr)
    first, free = IDX[IDX >= ts("2003-01-02")][0], IDX[IDX >= ts("2003-04-01")][0]
    assert {t["date"] for t in tr} == {first, free}                                # 막힌 동안 다른 종목은 다시 맞추지 않는다(매일 매매 없음)
    assert [(t["ticker"], t["side"]) for t in tr if t["date"] == free] == [("K", "buy")]      # 풀린 날 그 종목만 체결
    assert {t["ticker"] for t in tr if t["date"] == first} == {"UA", "UB", "UC"}


def test_equal_hold_rebalance_day_buy_blocked_defers_to_next_possible_day():
    b = make_bundle(n_ke=1, ke_from="2004-01-02", flat=True)
    dec = _first_dec(b)
    d2 = IDX[IDX.get_loc(dec) + 2]
    _block(b, "KE_0", "buy", d2, IDX[IDX.get_loc(dec) + 3])                        # d+2, d+3에 못 산다 → d+4
    tr = []
    _eq(b, trace=tr)
    kb = [t["date"] for t in tr if t["side"] == "buy" and t["ticker"] == "KE_0"]
    assert kb == [IDX[IDX.get_loc(dec) + 4]]
    assert not [t for t in tr if t["date"] > IDX[IDX.get_loc(dec) + 1] and t["ticker"] != "KE_0" and t["date"] <= IDX[IDX.get_loc(dec) + 5]]   # 다른 종목은 한 번만


def test_equal_hold_rebalance_day_sell_blocked_defers_to_next_possible_day():
    b = make_bundle(n_ke=1, ke_from="2004-01-02", flat=True)
    dec = _first_dec(b)
    _block(b, "UA", "sell", IDX[IDX.get_loc(dec) + 1], IDX[IDX.get_loc(dec) + 2])  # d+1, d+2에 못 판다 → d+3
    tr = []
    _eq(b, trace=tr)
    sold = lambda t_: [x["date"] for x in tr if x["side"] == "sell" and x["ticker"] == t_ and x["date"] > dec]  # noqa: E731
    assert sold("UA") == [IDX[IDX.get_loc(dec) + 3]]
    assert sold("UB") == [IDX[IDX.get_loc(dec) + 1]] and sold("UC") == [IDX[IDX.get_loc(dec) + 1]]      # 안 막힌 종목은 d+1 한 번뿐


def test_equal_hold_each_asset_traded_once_per_decision_with_returns_and_costs():
    b = make_bundle(n_ke=1, ke_from="2004-01-02")                                  # 수익이 있고 비용이 든다(손 계산 불가 — 날짜·종목만 단언)
    dec = _first_dec(b)
    tr = []
    _eq(b, trace=tr, costs=None, fee_gap=R.FEE_GAP)
    at = lambda k: sorted((t["side"], t["ticker"]) for t in tr if t["date"] == IDX[IDX.get_loc(dec) + k])  # noqa: E731
    assert at(2) == [("buy", "KE_0")]                                              # d+2에는 한국 매수만(어제 판 종목을 다시 사고팔지 않는다)
    assert at(1) and all(s == "sell" or t_ != "KE_0" for s, t_ in at(1))
    nxt = next(x for x in MD.decision_days(IDX) if x > dec)
    assert not [t for t in tr if IDX[IDX.get_loc(dec) + 2] < t["date"] <= nxt]    # 다음 결정일까지 매매 없음
    sells = [t["ticker"] for t in tr if t["side"] == "sell" and t["date"] == IDX[IDX.get_loc(dec) + 1]]
    assert len(sells) == len(set(sells))


def test_equal_hold_rule7_uses_list_before_market_gate():
    b = make_bundle(n_ks=4, ks_from="2003-01-02", n_ke=0, flat=True, k_drift=-0.01)   # 코스피200이 SPX보다 약해 시장 관문이 닫힘
    sc = MS.Scorer(b, info("TK_RULE_7").main, {"mom_m": 11, "trend_m": 10})
    assert not sc.gate_open(sc.parts(ts("2005-06-30")))
    t7, t6 = [], []
    _eq(b, sid="TK_RULE_7", trace=t7)
    _eq(b, sid="TK_RULE_6", trace=t6)
    s7 = sum(t["krw"] for t in t7 if t["side"] == "buy" and t["ticker"].startswith("KS_"))
    assert s7 == pytest.approx(R.CAPITAL * 0.5)                                    # 관문 전 목록: 주식 50%를 든다
    assert [(t["date"], t["ticker"], t["side"]) for t in t7] == [(t["date"], t["ticker"], t["side"]) for t in t6]
    assert _eq(b, sid="TK_RULE_7") == _eq(b, sid="TK_RULE_6")


def test_equal_hold_year_end_tax_applied():
    b = make_bundle(n_ke=1, ke_from="2002-06-03", us_drift=(0.002, 0.002, 0.002), k_drift=0.0)    # 교체 때 판 해외 직접 이익이 250만 원 공제를 넘는다
    full = _eq(b, costs=None, fee_gap=R.FEE_GAP, year=2003)
    ctx = MX.Ctx(b, {"mom_m": 11, "trend_m": 10}, [2003])
    a, z = ctx.bounds()[0]
    orig = B._Acct.year_end
    try:
        B._Acct.year_end = lambda self, *x, **k: None
        no_tax = MX.equal_hold_window(ctx, info("TK_RULE_5").main, ctx.scorer(info("TK_RULE_5").main), a, z, "M", costs=None, fee_gap=R.FEE_GAP)
    finally:
        B._Acct.year_end = orig
    assert full != no_tax                                                          # 연말 정산(공제·세금)이 청산액에 반영된다(year_end를 빼면 같아짐)


# ---------------------------------------------------------------- 전략 장부로 넘기는 연결(window_rows)
def _spy_run_window(monkeypatch):
    calls = []
    real = B.run_window

    def spy(*a, **k):
        res = real(*a, **k)
        calls.append((k, res))
        return res
    monkeypatch.setattr(MX.B, "run_window", spy)
    return calls


def test_window_rows_rule8_stock_stop_off_etf_stop_stays():
    mk = lambda: make_bundle(n_ks=4, ks_from="2003-01-02", us_drift=(-0.01, 0.0003, 0.0004), ks_drifts=[-0.01])     # 주식·UA가 S&P보다 크게 빠짐
    sc = {"SPX": 0.0, "UA": 0.9, "UB": 0.1, "KS_0": 0.8, "KS_1": 0.7, "KS_2": 0.6, "KS_3": 0.5}
    dec = lambda d: dict(sc)  # noqa: E731
    out = {}
    for sid in ("TK_RULE_6", "TK_RULE_8"):
        b = mk()
        ctx = MX.Ctx(b, {"mom_m": 11, "trend_m": 10}, [2003])
        out[sid] = MX.window_rows(ctx, info(sid).main, "M", dec)[0]["stops"]
    assert out["TK_RULE_8"] > 0 and out["TK_RULE_6"] > out["TK_RULE_8"]            # 주식 손절만 꺼지고 ETF 손절은 남는다


def test_window_rows_kr_closed_days_delay_fills():
    dec = lambda d: {"SPX": 0.0, "K": 1.0, "UA": 0.5}  # noqa: E731
    res = []
    for blocked in (False, True):
        b = make_bundle(n_ke=0)
        if blocked:
            _block(b, "K", "both", "2003-01-02", "2003-02-14")
        ctx = MX.Ctx(b, {"mom_m": 11, "trend_m": 10}, [2003])
        res.append(MX.window_rows(ctx, info("TK_RULE_5").main, "M", dec)[0]["strat"])
    assert res[0] != res[1]                                                        # 장부로 tradable 표가 넘어간다


def test_window_rows_us_to_kr_switch_buys_on_d_plus_2(monkeypatch):
    calls = _spy_run_window(monkeypatch)
    b = make_bundle(n_ke=0, flat=True)

    def dec(d):                                                                    # 2003-06 말까지 미국, 그 뒤 코스피200
        return ({"SPX": 0.0, "UA": 1.0, "UB": 0.9, "UC": 0.8, "K": 0.1} if d < ts("2003-06-30")
                else {"SPX": 0.0, "K": 1.0, "UB": 0.9, "UC": 0.8, "UA": 0.1})
    ctx = MX.Ctx(b, {"mom_m": 11, "trend_m": 10}, [2003])
    MX.window_rows(ctx, dataclasses.replace(info("TK_RULE_5").main, n_e=1), "M", dec)
    tr = calls[0][1]["trades"]
    sell_d = next(t["date"] for t in tr if t["side"] == "sell" and t["ticker"] == "UA")
    kbuy = next(t["date"] for t in tr if t["side"] == "buy" and t["ticker"] == "K" and t["date"] >= sell_d)
    assert IDX.get_loc(kbuy) == IDX.get_loc(sell_d) + 1                            # 미국을 판 날(d+1) 다음 날(d+2)에 한국을 산다
    assert calls[0][0]["kr_buy_lag"] == 1


# ---------------------------------------------------------------- 한국 뺀 판 차이(보고만)
def test_rule4_kr_effect_matches_separate_runs_and_14_lines(tmp_path):
    b = make_bundle(n_ke=2)
    ctx = MX.Ctx(b, {"mom_m": 11, "trend_m": 10}, YEARS)
    with_k = MX.strategy_rows(ctx, TM.R4_KR_EFFECT[0], "M")
    less = MX.strategy_rows(ctx, TM.R4_KR_EFFECT[1], "M")
    want = float(np.mean([w["strat"] - l["strat"] for w, l in zip(with_k, less)]))
    got = MX.rule4_kr_effect(ctx, less, "M")
    assert got["mean"] == pytest.approx(want) and got["n"] == 2 and got["error"] is None
    assert TM.R4_KR_EFFECT[0].kr_etf == "k" and not TM.R4_KR_EFFECT[0].stock and TM.R4_KR_EFFECT[0].n_e == 3 and TM.R4_KR_EFFECT[1] == info("TK_RULE_5").partner
    rc, conn, store = run_one("TK_RULE_5", tmp_path, make_bundle(n_ke=2))
    js = store.puts["lab/track/TK_RULE_5/oos.json"]
    assert js["rule4_kr_effect"]["n"] == 2 and js["rule4_kr_effect"]["error"] is None
    assert len(conn.lines()) == 4 and not [r for r in conn.rows if "RULE_4" in r["strategy"]]     # 장부 14줄 그대로, 기존 TK_RULE_4 줄·잠금 없음
    assert "TK_RULE_4 한국 판의 넣은 − 뺀 차이" in (tmp_path / "track-TK_RULE_5-oos.md").read_text(encoding="utf-8")


def test_rule4_kr_effect_unknown_does_not_affect_verdict(tmp_path, monkeypatch):
    rc0, _, st0 = run_one("TK_RULE_5", tmp_path, make_bundle(n_ke=2))
    real = MX.strategy_rows

    def boom(ctx, var, rebal, **kw):
        if var == TM.R4_KR_EFFECT[0]:
            raise RuntimeError("가짜 오류")
        return real(ctx, var, rebal, **kw)
    monkeypatch.setattr(MX, "strategy_rows", boom)
    rc1, conn, st1 = run_one("TK_RULE_5", tmp_path, make_bundle(n_ke=2))
    a, b = st0.puts["lab/track/TK_RULE_5/oos.json"], st1.puts["lab/track/TK_RULE_5/oos.json"]
    assert b["rule4_kr_effect"]["mean"] is None and b["rule4_kr_effect"]["error"] == "RuntimeError"
    assert (a["status"], a["criteria"], rc0) == (b["status"], b["criteria"], rc1) and len(conn.lines()) == 4


# ---------------------------------------------------------------- DB 제약·분기
def test_mix_period_in_latest_migration():
    import test_track_periods as TP
    allowed = list(TP.period_migrations().values())[-1]
    assert MX.PERIOD == "oos_mix" and MX.PERIOD in allowed and {"disc", "oos_us", "oos_kr"} <= allowed
    src = (ROOT / "quant/lab/track/mixrun.py").read_text(encoding="utf-8")
    assert "period=PERIOD" in src and src.count("PERIOD,") >= 1                    # 잠금 줄·장부 줄이 같은 값을 쓴다


def test_disc_stage_noop_for_mix(tmp_path):
    conn, store = FakeConn(), FakeStore(IDS)
    assert TR.run(conn, store, ["TK_RULE_5", "TK_RULE_9"], "disc", "sha", tmp_path, lambda s: None, "CODE") == 0
    assert conn.rows == [] and store.puts == {}


# ---------------------------------------------------------------- 잠그기 전 점검·잠금
def test_gap_in_spx_waits_before_lock(tmp_path):
    b = make_bundle(n_ke=1)
    b.book.loc[ts("2004-03-10"), "SPX"] = np.nan
    rc, conn, _ = run_one("TK_RULE_5", tmp_path, b)
    assert rc == 0 and conn.rows == []                                        # 잠금도 줄도 없다
    assert "자료 대기" in (tmp_path / "track-TK_RULE_5-oos.md").read_text(encoding="utf-8")


def test_us_etf_gap_waits_before_lock(tmp_path):
    b = make_bundle()
    b.book.loc[ts("2004-03-10"), "UB"] = np.nan
    rc, conn, _ = run_one("TK_RULE_5", tmp_path, b)
    assert rc == 0 and conn.rows == []


def test_short_windows_wait_before_lock(tmp_path):
    b = make_bundle(end="2005-06-30")                                        # 2003~2005 구간은 잘리고 2004 구간도 없다
    rc, conn, _ = run_one("TK_RULE_5", tmp_path, b)
    assert rc == 0 and conn.rows == []
    assert "잘림" in (tmp_path / "track-TK_RULE_5-oos.md").read_text(encoding="utf-8")


def test_unreadable_korea_waits_before_lock(tmp_path, monkeypatch):
    monkeypatch.setattr(MD, "build_bundle", lambda *a, **k: (None, [], ["한국 K 자료 없음", "한국 주식 읽기 실패(KeyError)"]))
    logs = []
    spec = SP.REGISTRY["TK_RULE_6"]
    conn = FakeConn()
    assert MX.run_oos(conn, FakeStore(["TK_RULE_6"]), spec, "sha", "CODE", tmp_path, logs.append) == 0
    assert conn.rows == []
    assert "한국 자료 2개" in " ".join(logs)                                  # 공개 로그에는 건수만


def test_no_conn_stops_before_compute(tmp_path):
    with pytest.raises(SystemExit):
        MX.run_oos(None, FakeStore(["TK_RULE_5"]), SP.REGISTRY["TK_RULE_5"], "sha", "CODE", tmp_path, lambda s: None, bundle=make_bundle(), years=YEARS, n_random=1)


def test_second_run_is_locked(tmp_path):
    conn = FakeConn()
    run_one("TK_RULE_5", tmp_path, make_bundle(), conn=conn)
    n = len(conn.rows)
    with pytest.raises(SystemExit):
        run_one("TK_RULE_5", tmp_path, make_bundle(), conn=conn)
    assert len(conn.rows) == n
    os.environ["TK_RERUN"] = "측정 코드 오류 고침(가짜 이유)"
    try:
        run_one("TK_RULE_5", tmp_path, make_bundle(), conn=conn)
    finally:
        del os.environ["TK_RERUN"]
    assert len(conn.locks()) == 2


def test_gate_not_passed_does_not_run(tmp_path):
    conn = FakeConn()
    rc = MX.run_oos(conn, FakeStore([]), SP.REGISTRY["TK_RULE_5"], "sha", "CODE", tmp_path, lambda s: None, bundle=make_bundle(), years=YEARS, n_random=1)
    assert rc == 0 and conn.rows == []


def test_calc_error_exit_code_3(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("가짜 오류")
    monkeypatch.setattr(MX, "equal_rows", boom)
    rc, conn, store = run_one("TK_RULE_5", tmp_path, make_bundle(n_ke=1))
    js = store.puts["lab/track/TK_RULE_5/oos.json"]
    assert rc == TR.CALC_ERROR and js["pass"] is False and js["errors"]["equal_hold"] == "RuntimeError" and js["status"] in (TR.UNMEASURED, TR.LOST)
    assert len(conn.locks()) == 1                                             # 잠금은 그대로


def test_pair_window_shortage_is_unmeasured():
    ctx = MX.Ctx(make_bundle(n_ke=1), {"mom_m": 11, "trend_m": 10}, YEARS)
    rows = MX.strategy_rows(ctx, info("TK_RULE_5").main, "M")
    part = MX.strategy_rows(ctx, info("TK_RULE_5").partner, "M")[:1]          # 짝 상대가 구간 하나뿐
    assert MX.pair_stats(rows, part) is None
    errors = {}
    ev = MX.evaluate(ctx, "TK_RULE_5", info("TK_RULE_5"), {("main", "M"): rows, ("partner", "M"): part}, 2, errors)
    assert errors["pair"] == "Short" and ev["verdict"]["c2"] is False and ev["verdict"]["pass"] is False
    assert MX.mix_status(ev, errors) != TR.PASSED


def test_rule8_hypothesis_text_direction():
    h = SP.REGISTRY["TK_RULE_8"].hypothesis
    assert "이 판 − RULE_6" in h and "RULE_6 − 이 판" not in h and "0보다 작다" in h


def _ev(**kw):
    ev = {"mean_diff": 0.02, "n_windows": 2, "expected": 2, "pair": {"mean": 0.01}, "eq_mean": 0.02, "rand_p90": 0.0, "tax_mean": 0.02}
    ev.update(kw)
    ev["verdict"] = V.judge_mix(mean_diff=ev["mean_diff"], pair_mean=ev["pair"]["mean"], eq_mean=ev["eq_mean"], rand_p90=ev["rand_p90"],
                                tax_mean=ev["tax_mean"], n_windows=ev["n_windows"], expected=ev["expected"])
    return ev


def test_mix_status_each_criterion_loss_counts_alone_when_other_part_errors():
    lost = _ev(eq_mean=-0.05, rand_p90=None)                                      # 고루 들기에 확실히 짐, 맞수 계산은 오류
    assert MX.mix_status(lost, {"random": "RuntimeError"}) == TR.LOST
    lost2 = _ev(eq_mean=None, rand_p90=0.05)                                      # 맞수 90분위 선보다 낮음, 고루 들기 계산은 오류
    assert MX.mix_status(lost2, {"equal_hold": "RuntimeError"}) == TR.LOST
    unk = _ev(eq_mean=0.02, rand_p90=None)                                        # 이기는 쪽만 알고 다른 쪽이 오류 → 측정 실패
    assert MX.mix_status(unk, {"random": "RuntimeError"}) == TR.UNMEASURED


def test_pair_is_computed_in_same_run(tmp_path):
    reads = []

    class Spy(FakeStore):
        def get_json(self, key, default=None):
            reads.append(key)
            return super().get_json(key, default)
    rc, conn, store = run_one("TK_RULE_6", tmp_path, make_bundle(n_ke=2, n_ks=4), store=Spy(["TK_RULE_6"]))
    assert not [k for k in reads if k.endswith("oos.json") or "TK_RULE_5" in k]      # 저장된 상대 결과를 읽지 않는다
    assert store.puts["lab/track/TK_RULE_6/oos.json"]["values"]["pair"]["n"] == 2
    assert len(conn.lines()) == 2                                                    # 앞 판(RULE_5) 다시 계산은 장부 줄이 없다


# ---------------------------------------------------------------- 환율 시작 전 달력·상장폐지·거래 가능
def test_bundle_survives_calendar_before_fx_start(monkeypatch):
    days = pd.bdate_range("1970-01-01", "2006-12-29")
    rng = np.random.default_rng(3)
    spec = SP.REGISTRY["TK_RULE_5"]
    names = [*FE.RULE4_ETF, *FE.RULE4_ETF.values(), "SPY", "SPX"]
    rets = pd.DataFrame({c: rng.normal(0.0003, 0.01, len(days)) for c in names}, index=days)
    fx = pd.Series(np.nan, index=days)
    fx[days >= ts("1981-04-13")] = 1100.0                                    # 환율은 1981-04-13부터(그 전 NaN)
    div = pd.DataFrame(0.0, index=days, columns=rets.columns)
    monkeypatch.setattr(TR, "_load", lambda c, s, sp: (rets, fx, div, {"sha": {}}, [], {}))
    monkeypatch.setattr(TR, "_join_korea", lambda sp, c, s, r, d: (r, d, []))
    b, us, kr = MD.build_bundle(None, None, spec, need_etf=False, need_stock=False)
    assert b is not None and not us and not kr
    assert b.book.index.min() >= MD.CAL_START and b.book.index.min() < ts("2000-02-01")      # 환율 시작(1981) 뒤 2000-01-01부터로 잘림
    assert np.isfinite(b.tab.iloc[2:].to_numpy(dtype=float)).all()
    assert b.fx.notna().all() and (b.book.index == b.tab.index).all()


def test_bundle_waits_when_fx_has_hole_after_cut(monkeypatch):
    days = pd.bdate_range("1998-01-01", "2006-12-29")
    rets = pd.DataFrame({c: 0.001 for c in [*FE.RULE4_ETF, *FE.RULE4_ETF.values(), "SPY", "SPX"]}, index=days)
    fx = pd.Series(1100.0, index=days)
    fx.loc["2004-02-02"] = np.nan                                             # 2000년 뒤 환율 구멍
    monkeypatch.setattr(TR, "_load", lambda c, s, sp: (rets, fx, pd.DataFrame(0.0, index=days, columns=rets.columns), {"sha": {}}, [], {}))
    b, us, kr = MD.build_bundle(None, None, SP.REGISTRY["TK_RULE_5"], need_etf=False)
    assert b is None and us


def test_delist_minus100_changes_returns():
    import quant.kr.panel as P
    days = pd.bdate_range("2012-01-02", "2013-12-31")
    rows = []
    for code, last in (("900130", pd.Timestamp("2012-12-31")), ("900140", days[-1])):
        for d in days[days <= last]:
            rows.append((d, code, "가짜종목" + code, "KOSPI", 0.001, 1000.0, 1e9, 1e11, 1e5, 1010.0, 990.0))
    px = pd.DataFrame(rows, columns=["date", "code", "name", "market", "ret", "close", "value", "mcap", "volume", "high", "low"])
    p = P.Panel.build(px, traded_by="volume")
    dm = MD.delist_map(p, ["900130", "900140"])
    assert dm["900130"] == pd.Timestamp("2012-12-31") and dm["900140"] is None        # 폐지는 마지막 줄 날로 알아낸다(ret은 폐지 뒤에도 0이 채워짐)
    b = make_bundle(n_ks=1, delist={"KS_0": ts("2005-03-31")})
    v = MX.variant_bundle(b, "delist")
    nxt = IDX[IDX > ts("2005-03-31")][0]
    assert v.book.at[nxt, "KS_0"] == -1.0 and v.tab.at[nxt, "KS_0"] == -1.0 and b.book.at[nxt, "KS_0"] != -1.0
    ctx = MX.Ctx(b, {"mom_m": 11, "trend_m": 10}, YEARS)
    assert not v.book.equals(b.book)
    assert MX.variant_bundle(b, "div15").div["KS_0"].iloc[0] > 0


def test_k_closed_day_not_tradable():
    idx = pd.DatetimeIndex(["2010-02-12", "2010-02-15", "2010-02-16", "2009-02-16"]).sort_values()
    kdates = pd.DatetimeIndex(["2010-02-12", "2010-02-16"])                    # 설 연휴(2010-02-15) 한국 휴장
    ok = MD.k_open(idx, kdates)
    assert not ok[ts("2010-02-15")] and ok[ts("2010-02-12")] and ok[ts("2010-02-16")]
    assert ok[ts("2009-02-16")]                                               # 2010년 전은 한국 휴장을 모른다
    assert MD.k_open(idx, None).all()


# ---------------------------------------------------------------- 보고만 항목
def test_kr_hold_time_counts_after_partial_sell():
    hs = MX.HoldStats({"K": "kr_etf", "SPX": "spx"})
    row = pd.Series({"K": 100.0, "SPX": 100.0})
    q = {"K": 10.0}
    for i in range(6):
        if i == 2:
            q["K"] = 9.9                                                      # 연말 비례 매도: 1%만 팔고 계속 든다
        hs(pd.Timestamp("2005-01-03") + pd.Timedelta(days=i), q, row, 1.0, 1000.0)
    assert hs.result()["kr_time"] == pytest.approx(1.0)
    hs2 = MX.HoldStats({"K": "kr_etf", "SPX": "spx"})
    for i in range(4):
        hs2(pd.Timestamp("2005-01-03") + pd.Timedelta(days=i), {"K": 1.0} if i < 2 else {}, row, 1.0, 1000.0)
    assert hs2.result()["kr_time"] == pytest.approx(0.5)                      # 전량 매도하면 닫힌다


def test_kr_hold_time_in_window_run_is_one_when_always_k():
    b = make_bundle(n_ke=0, flat=True)                                            # 수익이 모두 0이라 손절·연말 매도 없이 들고 있다
    ctx = MX.Ctx(b, {"mom_m": 11, "trend_m": 10}, [2003])
    rows = MX.window_rows(ctx, info("TK_RULE_5").main, "M", lambda d: {"SPX": 0.0, "K": 1.0})
    assert rows[0]["kr_time"] == pytest.approx(1.0)


def test_pair_reading_only_for_5_and_9():
    for sid in ("TK_RULE_5", "TK_RULE_9"):
        assert "한국 뺀 판을 쓴다" in MX.pair_reading(info(sid), 0.002)
        assert MX.pair_reading(info(sid), 0.01) == "한국 넣은 쪽이 낫다" and MX.pair_reading(info(sid), -0.01) == "한국 뺀 쪽이 낫다"
    for sid in ("TK_RULE_6", "TK_RULE_7", "TK_RULE_8"):
        assert MX.pair_reading(info(sid), 0.002) is None and MX.pair_reading(info(sid), 0.01) is None


def test_md_has_report_only_items(tmp_path):
    b = make_bundle(n_ke=2, n_ks=4, closes=True)
    rc, conn, store = run_one("TK_RULE_6", tmp_path, b)
    md = (tmp_path / "track-TK_RULE_6-oos.md").read_text(encoding="utf-8")
    for s in ("안 겹치는 구간 t", "이긴 구간", "시작 해 2003~2011 평균", "2012~2022 평균", "최악 구간", "최악 낙폭 전략", "S&P", "연 교체", "연 손절", "한국을 든 시간 비율",
              "같은 때 S&P 대비", "종류별 세금", "종류별 비용", "비용 2배 판", "5거래일 늦춘 판", "코스피200 그냥 보유", "배당 1.5% 판", "상장폐지 −100% 판",
              "주가가 칸 크기보다 큰 날 비율", "기준 1", "기준 2", "기준 3", "기준 4", "상위 10% 선"):
        assert s in md, s
    assert "한국 뺀 판을 쓴다" not in md and "한국 넣은 쪽이 낫다" not in md                 # RULE_6은 한국 뺀 판과 비교하지 않는다
    ro = store.puts["lab/track/TK_RULE_6/oos.json"]["report_only"]
    assert 0 < ro["big_price_share"] < 1 and ro["kr_time"] is not None
    md5 = (run_one("TK_RULE_5", tmp_path, make_bundle(n_ke=2)) and (tmp_path / "track-TK_RULE_5-oos.md").read_text(encoding="utf-8"))
    assert "읽는 법: " in md5 and "TK_RULE_4 한국 판의 넣은 − 뺀 차이" in md5
    assert not re.search(r"KS_\d|KE_\d", md + md5)                                       # 종목 열 이름이 공개 md에 없다


def test_no_real_data_names_in_public_outputs(tmp_path):
    b = make_bundle(n_ke=1, n_ks=2)
    logs = []
    rc, conn, store = run_one("TK_RULE_6", tmp_path, b, log=logs.append)
    assert not re.search(r"KS_\d|KE_\d", json.dumps(store.puts, ensure_ascii=False, default=str) + " ".join(logs))


# ---------------------------------------------------------------- 막힌 매도 뒤 매수 대기(고루 들기, 2회차)
def _leaving(b, n, cut="2004-06-30"):
    """한국 ETF n개가 cut 뒤 첫 결정일부터 후보에서 빠진다(자격 잃음)."""
    names = [f"KE_{i}" for i in range(n)]
    b.elig_etf.memo.clear()
    c = ts(cut)
    b.elig_etf.fn = lambda x: names if x < c else []
    return next(x for x in MD.decision_days(IDX) if x >= c)


def _block_cols(b, cols, side, start, end):
    tab = {s: pd.DataFrame(True, index=b.book.index, columns=b.book.columns) for s in ("buy", "sell")}
    for sd in ([side] if side != "both" else ["buy", "sell"]):
        tab[sd].loc[ts(start):ts(end), cols] = False
    b.tradable = tab
    return b


def _amt(tr, tk, side, after=None):
    return sum(t["krw"] for t in tr if t["ticker"] == tk and t["side"] == side and (after is None or t["date"] > after))


def test_equal_hold_blocked_sell_then_unblocked_funds_new_entrant():
    b = make_bundle(n_ke=1, ke_from="2004-01-02", flat=True)
    dec = _first_dec(b)
    _block(b, "UA", "sell", IDX[IDX.get_loc(dec) + 1], IDX[IDX.get_loc(dec) + 2])
    tr = []
    _eq(b, trace=tr)
    assert _amt(tr, "KE_0", "buy") == pytest.approx(R.CAPITAL * 0.20)              # 막힌 매도 몫만큼 늦게라도 채워 1/5
    assert _amt(tr, "UA", "sell", dec) == pytest.approx(R.CAPITAL * 0.05)
    assert sum(t["krw"] for t in tr if t["side"] == "buy") == pytest.approx(sum(t["krw"] for t in tr if t["side"] == "sell") + R.CAPITAL)   # 현금이 남지 않음(첫날 1억... 자본 전액 매수 + 판 돈 전부 재투자)


def test_equal_hold_kr_closed_day_after_decision_all_reach_equal_weight():
    b = make_bundle(n_ke=4, ke_from="2002-01-02", flat=True)
    dec = _leaving(b, 4)
    d1 = IDX[IDX.get_loc(dec) + 1]
    _block_cols(b, ["K", "KE_0", "KE_1", "KE_2", "KE_3"], "both", d1, d1)           # 한국 휴장
    tr = []
    _eq(b, trace=tr)
    for tk in ("UA", "UB", "UC", "K"):
        assert _amt(tr, tk, "buy", dec) == pytest.approx(R.CAPITAL * 0.125), tk       # 1/8 → 1/4
    assert sum(_amt(tr, f"KE_{i}", "sell", dec) for i in range(4)) == pytest.approx(R.CAPITAL * 0.5)


def test_equal_hold_partial_sell_block_fills_only_shortfall():
    b = make_bundle(n_ke=4, ke_from="2002-01-02", flat=True)
    dec = _leaving(b, 4)
    _block(b, "KE_0", "sell", IDX[IDX.get_loc(dec) + 1], IDX[IDX.get_loc(dec) + 3])   # 하나만 사흘 하한가
    tr = []
    _eq(b, trace=tr)
    for tk in ("UA", "UB", "UC", "K"):
        assert _amt(tr, tk, "buy", dec) == pytest.approx(R.CAPITAL * 0.125), tk
        assert len([t for t in tr if t["ticker"] == tk and t["side"] == "buy" and t["date"] > dec]) <= 2     # 먼저 부분, 나중에 모자란 몫
    assert not [t for t in tr if t["ticker"] in ("UA", "UB", "UC") and t["side"] == "sell" and t["date"] > dec]


# ---------------------------------------------------------------- 연말을 넘기는 대기 매매(고루 들기, 3회차)
YE = max(x for x in IDX if x.year == 2003)


def _mask(b, *blocks):
    """blocks = (열 목록, 'buy'/'sell'/'both', 첫날, 끝날) 여러 개를 한 표에 막는다."""
    tab = {s: pd.DataFrame(True, index=b.book.index, columns=b.book.columns) for s in ("buy", "sell")}
    for cols, side, start, end in blocks:
        for sd in (("buy", "sell") if side == "both" else (side,)):
            tab[sd].loc[ts(start):ts(end), cols] = False
    b.tradable = tab
    return b


def _members(b, which, cut, before, after):
    """후보 목록을 cut 뒤 첫 결정일부터 before → after로 바꾼다(which = 'etf'/'stock')."""
    el, c = (b.elig_etf if which == "etf" else b.elig_stock), ts(cut)
    el.memo.clear()
    el.fn = lambda x: before if x < c else after
    return next(x for x in MD.decision_days(IDX) if x >= c)


def _held(tr, until=None):
    """매매 줄로 센 보유액과 남은 현금(수익 0·비용 0일 때만 맞다)."""
    q, cash = {}, R.CAPITAL
    for t in tr:
        if until is not None and t["date"] > until:
            continue
        s = 1.0 if t["side"] == "buy" else -1.0
        q[t["ticker"]] = q.get(t["ticker"], 0.0) + s * t["krw"]
        cash -= s * t["krw"]
    return {a: v for a, v in q.items() if abs(v) > 1.0}, cash


@pytest.fixture
def cash_log(monkeypatch):
    """날마다 시작 때 현금과, 연말마다 (정산 앞 보유 수량·현금, 넘긴 대기 돈 합, 낸 세금, 정산 뒤 보유 수량·현금)을 적는다."""
    log = {"cash": {}, "ye": {}}
    div, ye = B._Acct.dividends, B._Acct.year_end

    def dividends(self, prev_row, d, rate, y):
        log["cash"][d] = self.b.cash
        return div(self, prev_row, d, rate, y)

    def year_end(self, row, rate, d, waits=()):
        q0, c0, w0, t0 = dict(self.b.q), self.b.cash, sum(w["amt"] for w in waits), self.tax["foreign"]
        ye(self, row, rate, d, waits)
        log["ye"][d] = {"q0": q0, "cash0": c0, "waits": w0, "tax": self.tax["foreign"] - t0, "q1": dict(self.b.q), "cash1": self.b.cash,
                        "sold": sum((q0[a] - self.b.q.get(a, 0.0)) * self.val(a, row, rate) for a in q0)}
    monkeypatch.setattr(B._Acct, "dividends", dividends)
    monkeypatch.setattr(B._Acct, "year_end", year_end)
    return log


@pytest.mark.parametrize("case", ["RULE_5 모두 막힘 월", "RULE_5 모두 막힘 분기", "RULE_5 하나만 막힘", "RULE_6 거래정지 주식 교체"])
def test_equal_hold_blocked_sell_across_year_end_no_tax_no_sale(case, monkeypatch):
    monkeypatch.setattr(R, "KR_SELL_TAX", 0.0)                                        # 비용 0 손 계산(한국 주식 거래세도 0)
    until, tr = "2004-01-14", []
    if case.startswith("RULE_5"):
        n = 4 if "하나만" in case else 2
        b = make_bundle(n_ke=n, ke_from="2002-01-02", flat=True)
        q = "분기" in case
        dec = _members(b, "etf", "2003-09-02" if q else "2003-11-03", [f"KE_{i}" for i in range(n)], [])
        _mask(b, ([f"KE_{i}" for i in range(1 if n == 4 else n)], "sell", dec, until))
        _eq(b, trace=tr, rebal="Q" if q else "M")
        want = {a: R.CAPITAL / 4 for a in (*US, "K")}
        stuck = {"KE_0"} if n == 4 else {"KE_0", "KE_1"}
    else:
        b = make_bundle(n_ks=5, ks_from="2002-01-02", flat=True)
        dec = _members(b, "stock", "2003-09-02", ["KS_0", "KS_1", "KS_2", "KS_3"], ["KS_1", "KS_2", "KS_3", "KS_4"])
        _mask(b, (["KS_0"], "both", dec, until))
        _eq(b, sid="TK_RULE_6", trace=tr, rebal="Q")
        want = {**{a: R.CAPITAL / 8 for a in (*US, "K")}, **{f"KS_{i}": R.CAPITAL / 8 for i in (1, 2, 3, 4)}}
        stuck = {"KS_0"}
    before, _ = _held(tr, YE)
    assert stuck <= set(before)                                                       # 막힌 종목을 든 채 연말을 넘긴다
    assert not [t for t in tr if t["date"] == YE]                                     # 낼 세금이 0이면 연말에 아무것도 팔지 않는다
    assert min(t["date"] for t in tr if t["ticker"] in stuck and t["side"] == "sell") > ts(until)
    got, cash = _held(tr)
    assert got == pytest.approx(want) and cash == pytest.approx(0.0, abs=1.0)          # 풀린 뒤 모든 후보 1/N, 남는 현금 약 0


def test_equal_hold_buy_blocked_with_costs_no_tax_no_year_end_sale(cash_log):
    b = make_bundle(n_ke=4, ke_from="2002-01-02", flat=True)
    dec = _members(b, "etf", "2003-11-03", [f"KE_{i}" for i in range(4)], [])
    _mask(b, (["UA"], "buy", dec, "2004-01-14"))
    tr = []
    _eq(b, trace=tr, costs=None)
    y = cash_log["ye"][YE]
    assert y["tax"] == 0.0 and y["cash0"] > R.CAPITAL * 0.1                           # 세금 0, 살 돈을 현금으로 들고 연말을 넘긴다
    assert y["waits"] == pytest.approx(y["cash0"], abs=0.01)                          # 대기 돈 = 실제로 든 현금(비용만큼 줄어든 돈)
    assert not [t for t in tr if t["date"] == YE]
    assert [t["krw"] for t in tr if t["ticker"] == "UA" and t["date"] > YE] == pytest.approx([y["cash0"]])


def test_equal_hold_dividend_tax_while_buy_waits_shrinks_waiting_cash(cash_log):
    b = make_bundle(n_ke=4, ke_from="2002-01-02", flat=True)
    dec = _members(b, "etf", "2003-11-03", [f"KE_{i}" for i in range(4)], [])
    b.div.loc[ts("2003-12-15"), "UB"] = 0.02                                          # 대기 중에 배당세가 현금에서 빠진다
    _mask(b, (["UA", "UC"], "buy", dec, "2004-01-14"))
    tr = []
    _eq(b, trace=tr)
    y = cash_log["ye"][YE]
    assert 1000.0 < R.CAPITAL * 0.25 - y["cash0"] < R.CAPITAL * 0.01                   # 배당세만큼 줄어든 현금
    assert y["waits"] == pytest.approx(y["cash0"], abs=0.01) and not [t for t in tr if t["date"] == YE]
    late = {t["ticker"]: t["krw"] for t in tr if t["date"] > YE}
    assert late == pytest.approx({"UA": y["cash0"] / 2, "UC": y["cash0"] / 2})         # 줄어든 돈을 고르게 나눠 산다


def _assert_proportional_tax(y):
    """연말에 마련한 돈(보유분 매도 + 현금 감소) = 낸 세금, 보유 종목과 현금이 모두 같은 비율로 준다."""
    assert y["tax"] > 1000.0 and y["cash0"] > 1000.0
    assert y["sold"] + y["cash0"] - y["cash1"] == pytest.approx(y["tax"], abs=1.0)
    f = y["cash1"] / y["cash0"]
    assert 0.0 < f < 1.0
    assert {a: y["q1"][a] / v for a, v in y["q0"].items()} == pytest.approx({a: f for a in y["q0"]}, abs=1e-6)


@pytest.mark.parametrize("sell_blocked", [False, True])
def test_equal_hold_pending_buy_across_year_end_pays_tax_proportionally(cash_log, sell_blocked):
    b = make_bundle(n_ke=6, ke_from="2002-01-02", us_drift=(0.005, 0.005, 0.005))       # 새 후보가 들어와 많이 오른 미국 ETF를 덜어 내 세금이 생긴다
    dec = _members(b, "etf", "2003-11-03", ["KE_0", "KE_1"], [f"KE_{i}" for i in range(1, 6)])
    assert (dec.year, dec.month) == (2003, 11)
    until = ts("2004-01-14")
    blocks = [(["KE_2", "KE_3"], "buy", dec, until)] + ([(["KE_0"], "sell", dec, until)] if sell_blocked else [])
    _mask(b, *blocks)
    tr = []
    _eq(b, trace=tr)
    y = cash_log["ye"][YE]
    assert ("KE_0" in y["q0"]) == sell_blocked
    assert y["waits"] == pytest.approx(y["cash0"], abs=0.01)                          # 아직 안 들어온 돈은 대기 돈으로 넘기지 않는다
    _assert_proportional_tax(y)
    assert {t["ticker"] for t in tr if t["side"] == "buy" and t["date"] > until} >= {"KE_2", "KE_3"}
    free = IDX[IDX > until][2]
    assert "KE_0" not in cash_log["ye"][max(x for x in IDX if x.year == 2004)]["q0"]
    assert max(abs(c) for d, c in cash_log["cash"].items() if d >= free) < 1.0         # 풀린 뒤 남는 현금 약 0


def test_equal_hold_new_plan_on_year_end_keeps_waiting_cash_proportional(cash_log):
    b = make_bundle(n_ke=6, ke_from="2002-01-02", us_drift=(0.005, 0.005, 0.005))
    b.elig_etf.memo.clear()
    b.elig_etf.fn = lambda x: (["KE_0", "KE_1"] if x < ts("2003-11-03") else [f"KE_{i}" for i in range(1, 6)] if x < YE else [f"KE_{i}" for i in range(1, 5)])
    _mask(b, (["KE_2", "KE_3"], "buy", "2003-11-03", "2004-01-14"))                   # 대기 중에 12월 말 결정에서 KE_5가 빠져 새 계획
    tr = []
    _eq(b, trace=tr)
    _assert_proportional_tax(cash_log["ye"][YE])
    assert [t for t in tr if t["ticker"] == "KE_5" and t["side"] == "sell" and t["date"] == IDX[IDX.get_loc(YE) + 1]]
    assert max(abs(c) for d, c in cash_log["cash"].items() if d >= ts("2004-01-20")) < 1.0


def test_equal_hold_unblock_order_does_not_change_result():
    res = []
    for sell_until, buy_until in (("2004-01-14", "2004-01-28"), ("2004-01-28", "2004-01-14")):
        b = make_bundle(n_ke=2, ke_from="2002-01-02", flat=True)
        dec = _members(b, "etf", "2003-11-03", ["KE_0", "KE_1"], [])
        _mask(b, (["KE_0"], "sell", dec, sell_until), (["K"], "buy", dec, buy_until))
        tr = []
        _eq(b, trace=tr)
        assert not [t for t in tr if t["date"] == YE]
        res.append(_held(tr))
    for got, cash in res:
        assert got == pytest.approx({a: R.CAPITAL / 4 for a in (*US, "K")}) and cash == pytest.approx(0.0, abs=1.0)


@pytest.mark.parametrize("stuck", [{"KE_0": ("2004-01-14", 0.30)}, {"KE_0": ("2004-01-14", -0.30)}, {"KE_0": ("2004-01-14", 1.50), "KE_1": ("2004-01-28", 0.0)}])
def test_equal_hold_blocked_sell_price_change_leaves_no_cash(stuck, cash_log):
    b = make_bundle(n_ke=4, ke_from="2002-01-02", flat=True)
    dec = _members(b, "etf", "2003-11-03", [f"KE_{i}" for i in range(4)], [])
    for a, (_, r) in stuck.items():
        b.book.loc[ts("2003-12-15"), a] = r                                           # 막힌 동안 값이 크게 변한다
    _mask(b, *[([a], "sell", dec, u) for a, (u, _) in stuck.items()])
    tr = []
    _eq(b, trace=tr)
    assert not [t for t in tr if t["date"] == YE]
    end = ts(max(u for u, _ in stuck.values()))
    assert max(abs(c) for d, c in cash_log["cash"].items() if d > IDX[IDX > end][0]) < 1.0      # 판 돈을 모두 배분
    got, _ = _held(tr)
    assert max(got[a] for a in (*US, "K")) == pytest.approx(min(got[a] for a in (*US, "K")))     # 후보끼리 같은 몫


def test_equal_hold_delayed_us_sale_funds_kr_next_day():
    b = make_bundle(n_ke=1, ke_from="2004-01-02", flat=True)
    dec = _first_dec(b)
    until = IDX[IDX.get_loc(dec) + 4]
    _mask(b, (US, "sell", dec, until))
    tr = []
    _eq(b, trace=tr)
    us_sold = {t["date"] for t in tr if t["side"] == "sell" and t["ticker"] in US}
    assert us_sold == {IDX[IDX.get_loc(dec) + 5]}
    big = [t["date"] for t in tr if t["ticker"] == "KE_0" and t["side"] == "buy" and t["krw"] > R.CAPITAL * 0.1]
    assert big == [IDX[IDX.get_loc(dec) + 6]]                                          # 전략 장부처럼 미국을 판 다음 거래일에 한국을 산다


def test_docs_state_kr_candidate_eligibility():
    for f in ("docs/LAB_FORECAST.md", "docs/DATA_SOURCES.md"):
        t = (ROOT / f).read_text(encoding="utf-8")
        for s in ("상장 1년 이상", "5천만 원", "같은 기초지수", "환헤지", "시가총액 상위 200", "보통주", "상장폐지", "거래정지"):
            assert s in t, (f, s)
    for f in ("docs/LAB_FORECAST.md", "docs/LAB.md"):
        t = (ROOT / f).read_text(encoding="utf-8")
        assert "매수 대기" in t and "실제로 든 현금" in t, f                          # 연말 세금에서 대기 돈으로 치는 것


# ---------------------------------------------------------------- TK_RULE_4 차이: 한 쪽이 실패해도 항목은 남는다
def _fail_for(monkeypatch, pred):
    real = MX.strategy_rows

    def boom(ctx, var, rebal, **kw):
        if pred(var, kw):
            raise RuntimeError("가짜 오류")
        return real(ctx, var, rebal, **kw)
    monkeypatch.setattr(MX, "strategy_rows", boom)


def test_rule4_kr_effect_kept_when_partner_fails(tmp_path, monkeypatch):
    _fail_for(monkeypatch, lambda v, kw: v == info("TK_RULE_5").partner)
    rc, conn, store = run_one("TK_RULE_5", tmp_path, make_bundle(n_ke=2))
    js = store.puts["lab/track/TK_RULE_5/oos.json"]
    assert js["rule4_kr_effect"] == {"mean": None, "n": 0, "error": "RuntimeError"}
    assert "TK_RULE_4 한국 판의 넣은 − 뺀 차이 모름(RuntimeError)" in (tmp_path / "track-TK_RULE_5-oos.md").read_text(encoding="utf-8")
    assert len(conn.lines()) == 4 and rc == TR.CALC_ERROR                            # 종료 코드는 한국 뺀 판 오류(기존 규칙)로만 3


def test_rule4_kr_effect_computed_when_main_fails(tmp_path, monkeypatch):
    _fail_for(monkeypatch, lambda v, kw: v == info("TK_RULE_5").main)
    rc, conn, store = run_one("TK_RULE_5", tmp_path, make_bundle(n_ke=2))
    js = store.puts["lab/track/TK_RULE_5/oos.json"]
    assert js["rule4_kr_effect"]["mean"] is not None and js["rule4_kr_effect"]["n"] == 2 and js["rule4_kr_effect"]["error"] is None
    assert "TK_RULE_4 한국 판의 넣은 − 뺀 차이" in (tmp_path / "track-TK_RULE_5-oos.md").read_text(encoding="utf-8")
