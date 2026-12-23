"""한국 9차(설계 #235) — 잠정실적 사건표·반응·빼기 장부·슬롯 찬 비율. 합성 자료만(가짜 종목), 인터넷 없음."""
from __future__ import annotations

import numpy as np
import pandas as pd

from test_kr_round7 import _ctx, _synth

QUIET = lambda s: None  # noqa: E731


def _base(n=20, end="2013-12-31"):
    px, fx, corp, fil = _synth(n=n, end=end, vol=0.01)
    p, uni, ctx = _ctx(px, corp)
    cm = dict(zip(corp["code"], corp["corp_code"]))
    return px, fx, corp, p, uni, ctx, cm


def test_prelim_events_dedup_40_days_and_drop_periodic_overlap():
    from quant.kr import events as V
    px, fx, corp, p, uni, ctx, cm = _base()
    d = lambda s: np.datetime64(pd.Timestamp(s))  # noqa: E731
    dates = {"00000001": np.array([d("2012-02-01"), d("2012-02-20"), d("2012-06-01")], dtype="datetime64[ns]"),
             "00000002": np.array([d("2012-05-10")], dtype="datetime64[ns]")}
    per = pd.DataFrame({"code": ["T00010"], "sig_i": [int(np.searchsorted(p.dates.values, d("2012-05-11")))]})
    ev, cnt = V.prelim_events((set(dates), dates), cm, p, uni, per)
    got = {(c, str(p.dates[f].date())) for c, f in zip(ev["code"], ev["f"])}
    assert got == {("T00000", "2012-02-01"), ("T00000", "2012-06-01")}              # 2-20은 40거래일 안 중복
    assert cnt["중복"] == 1 and cnt["정기보고서 겹침"] == 1                             # T00010은 [f−20, f+1]에 정기보고서
    assert (ev["sig_i"] == ev["f"] + 1).all()                                       # entry_lag 1 → f+2 체결


def test_reaction_ignores_prices_after_f_plus_1():
    from quant.kr import events as V
    from quant.kr import lab as L
    px, fx, corp, p, uni, ctx, cm = _base()
    ev = pd.DataFrame({"ci": [3, 5], "f": [400, 450]})
    peers = lambda ci, d: np.array([1, 2, 4])  # noqa: E731
    r1 = V.reaction(ev, ctx.A, ctx.gone_day, peers)
    px2 = px.copy()
    later = px2["date"] > p.dates[401]
    px2.loc[later, "ret"] = 0.07
    p2, uni2, ctx2 = _ctx(px2, corp)
    r2 = V.reaction(ev.iloc[:1], ctx2.A, ctx2.gone_day, peers)
    assert np.isclose(r1[0], r2[0])
    want = (ctx.A[401, 3] / ctx.A[399, 3] - 1) - np.mean(ctx.A[401, [1, 2, 4]] / ctx.A[399, [1, 2, 4]] - 1)
    assert np.isclose(r1[0], want)
    b = L.slot_book(pd.DataFrame({"ci": [3], "sig_i": [401], "react": [0.05]}), ctx, hold=5, start_i=400, end_i=420, order_col="react")
    assert b["n"]["샀음"] == 1 and (b["nav"].iloc[:2] == b["nav_base"].iloc[:2]).all()   # f+2(402) 전에는 같다


def test_exclusion_hold_equals_hold_bench_without_events_and_pays_costs():
    from quant.kr import lab as L
    px, fx, corp, p, uni, ctx, cm = _base()
    hb = L.hold_bench(ctx, 300, 500)
    for base in ("cap", "eq"):
        x = L.exclusion_hold(ctx, pd.DataFrame({"ci": [], "sig_i": []}), base=base, days=20, start_i=300, end_i=500)
        assert np.allclose(x["nav"].to_numpy(), hb[base].to_numpy(), atol=1e-9)
    px0, _, corp0, _ = _synth(n=10, end="2012-12-31", vol=0.0)
    p0, uni0, ctx0 = _ctx(px0, corp0)
    x = L.exclusion_hold(ctx0, pd.DataFrame({"ci": [2], "sig_i": [300]}), base="eq", days=20, start_i=300, end_i=340)
    w = 1 / 10
    cost = L.FEE + L.SLIP
    want = (1 - w * (cost + L.SELL_TAX)) * (1 - w * cost)                           # 가격이 안 움직이면 판 날·산 날 비용만 남는다
    assert np.isclose(x["nav"].iloc[-1], want) and x["뺀 비중 최대"] > 0


def test_occupancy_does_not_read_returns_and_g_star_number():
    from quant.kr import lab as L
    px, fx, corp, p, uni, ctx, cm = _base()
    ev = pd.DataFrame({"ci": [1, 2, 3, 4], "sig_i": [300, 300, 310, 320], "react": [0.05, 0.04, 0.06, 0.03]})
    a = L.occupancy(ev, ctx, hold=20, slots=2, start_i=290, end_i=360, order_col="react")
    ctx.R[:] = np.nan
    ctx.A[:] = np.nan
    b = L.occupancy(ev, ctx, hold=20, slots=2, start_i=290, end_i=360, order_col="react")
    assert a == b and a["missed"] == 1 and 0 < a["u"] < 1
    assert np.isclose(L.g_star(1.0, 20), 0.0063 + 0.093 / 12.6) and abs(L.g_star(1.0, 20) - 0.0137) < 1e-4


def test_round9_stops_before_lock_when_power_is_short(monkeypatch):
    from quant.kr import experiments9 as E9
    from quant.kr import oneshot
    px, fx, corp, fil = _synth(n=60, seed=3, end="2017-04-28", vol=0.02)
    rng = np.random.default_rng(1)
    dates = {f"{j + 1:08d}": np.array(sorted(pd.to_datetime([f"{y}-{m:02d}-01" for y in range(2011, 2017) for m in (1, 4, 7, 10)])
                                             + pd.to_timedelta(int(rng.integers(0, 3)) * 30 + 1, "D")), dtype="datetime64[ns]")
             for j in range(60) if j % 3 == 0}
    called = []
    monkeypatch.setattr(oneshot, "acquire", lambda *a, **k: called.append("lock"))
    monkeypatch.setattr(oneshot, "taken", lambda conn, key: [])
    for k, v in {"N_RND": 3, "G3_N": 2, "G0_TOL": 1.0, "G4_MED": 0, "G4_FALL": 1.0, "G5_UP": 1, "G5_SEASONS": 0, "PEER_RULE": "①제외3일", "G6_REF": "비용"}.items():
        monkeypatch.setattr(E9, k, v)
    r = E9.run_round(px, fx.iloc[0:0], fx, corp, fil, (set(dates), dates), set(px["code"]), None, None, period="dev", ids={"K9"}, sha="t", log=QUIET)
    assert called == [] and "잴 힘 없음" in r["json"]["conclusion"]


def test_g4_probe_counts_peers_only_without_reaction_or_lock(monkeypatch):
    from quant.kr import events as V
    from quant.kr import experiments9 as E9
    from quant.kr import oneshot
    px, fx, corp, fil = _synth(n=60, seed=3, end="2017-04-28", vol=0.02)
    dates = {f"{j + 1:08d}": np.array(pd.to_datetime(["2013-04-25", "2014-04-25"]), dtype="datetime64[ns]") for j in range(60)}
    called = []
    monkeypatch.setattr(oneshot, "acquire", lambda *a, **k: called.append("lock"))
    monkeypatch.setattr(oneshot, "taken", lambda conn, key: [])
    monkeypatch.setattr(V, "reaction", lambda *a, **k: called.append("reaction"))
    r = E9.run_round(px, fx.iloc[0:0], fx, corp, fil, (set(dates), dates), set(px["code"]), None, None, period="dev", ids={"K9", "K9_G4PROBE"},
                     sha="t", log=QUIET)
    probe = r["json"]["extra"]["G4 탐침"]
    assert called == [] and set(probe) == set(E9.PEER_RULES) and all("크기 칸으로 내려간 비율" in v for v in probe.values())
    assert probe["①제외3일"]["중앙값"] >= probe["③원래(크기 칸 대체 허용)"]["중앙값"]       # 제외 창을 좁히면 맞수가 늘거나 같다


def test_run_refuses_without_a_chosen_peer_rule(monkeypatch):
    from quant.kr import experiments9 as E9
    from quant.kr import oneshot
    px, fx, corp, fil = _synth(n=20, seed=3, end="2017-04-28", vol=0.02)
    monkeypatch.setattr(oneshot, "taken", lambda conn, key: [])
    monkeypatch.setattr(E9, "PEER_RULE", None)
    try:
        E9.run_round(px, fx.iloc[0:0], fx, corp, fil, (set(), {}), set(), None, None, period="dev", ids={"K9"}, sha="t", log=QUIET)
        assert False
    except SystemExit as e:
        assert "PEER_RULE" in str(e)


def test_event_car_cap_baseline_is_cap_weighted():
    from quant.kr import lab as L
    px, fx, corp, p, uni, ctx, cm = _base()
    c = L.event_car(pd.DataFrame({"ci": [3], "sig_i": [400]}), ctx, h=20, bench="cap")
    u = np.flatnonzero(ctx.mask(400))
    w = ctx.mcap[400, u]
    want = (ctx.A[421, 3] / ctx.A[401, 3] - 1) - float((ctx.A[421, u] / ctx.A[401, u] - 1) @ w / w.sum())
    assert np.isclose(c["car"].iloc[0], want)


def test_g3_uses_the_same_peer_rule_as_the_main_calculation():
    """G3 자르기 검사는 본 계산과 같은 맞수 규칙으로 다시 계산해야 한다(규칙이 다르면 누수가 없어도 다르게 나온다)."""
    from quant.kr import chars as C
    from quant.kr import events as V
    from quant.kr import experiments6 as E6
    from quant.kr import experiments9 as E9
    px, fx, corp, p, uni, ctx, cm = _base(n=30, end="2014-12-31")
    q = C.quarter_table(fx, fx.iloc[0:0])
    cells = C.Cells(ctx.mask, ctx.mcap, ctx.A, C.ttm_matrix(q, p))
    excl = pd.DataFrame({"code": [f"T{j:04d}0" for j in range(0, 30, 2)], "f": [500 - (j % 7) for j in range(0, 30, 2)]})
    ci = {c: k for k, c in enumerate(p.codes.astype(str))}
    ex = excl.assign(ci=excl["code"].map(ci), sig_i=excl["f"])
    ev = pd.DataFrame({"ci": [3, 5], "code": ["T00030", "T00050"], "f": [500, 500]})
    for rule in ({"scheme": "cell", "excl_days": 3}, {"scheme": "cell", "excl_days": 20}):
        pe = C.Peers(cells, ex[["ci", "sig_i"]], rule["scheme"], excl_days=rule["excl_days"])
        react = V.reaction(ev, ctx.A, ctx.gone_day, pe)
        g = E9.g3_leak(px, q, p, ev, react, [0, 1], lambda codes: E6.is_fin(corp, codes).to_numpy(), {"min_mcap": 1e11, "min_value": 5e8}, excl, rule)
        assert g["같은 비율"] == 1.0


def test_missing_code_reasons_split_listing_after_panel_end():
    from quant.kr import events as V
    px, fx, corp, p, uni, ctx, cm = _base()
    cm2 = {**cm, "T99990": "00009999"}
    dates = {"00009999": np.array([np.datetime64("2013-05-01")], dtype="datetime64[ns]"),
             "00008888": np.array([np.datetime64("2013-05-01")], dtype="datetime64[ns]")}
    _, cnt = V.prelim_events((set(dates), dates), cm2, p, uni, None, first_seen={"T99990": pd.Timestamp("2018-01-02")})
    why = cnt["시세 없음(이유·해)"]
    assert why["패널 끝 뒤 상장(전체 시세에서 첫 거래일이 끊은 날 뒤)"] == {2013: 1}
    assert why["고유번호에 맞는 종목코드가 회사표에 없음"] == {2013: 1}


def test_g6_compares_with_g_star_before_lock(monkeypatch):
    """승인된 다시 돌기(판정 #243 2번): 최소 검출 효과를 g*(20일, 수익 없이 굴린 u)와 비교하고, 그 값은 잠그기 전에 적힌다."""
    from quant.kr import experiments9 as E9
    from quant.kr import oneshot
    px, fx, corp, fil = _synth(n=60, seed=3, end="2017-04-28", vol=0.02)
    rng = np.random.default_rng(1)
    dates = {f"{j + 1:08d}": np.array(sorted(pd.to_datetime([f"{y}-{m:02d}-01" for y in range(2011, 2017) for m in (1, 4, 7, 10)])
                                             + pd.to_timedelta(int(rng.integers(0, 3)) * 30 + 1, "D")), dtype="datetime64[ns]")
             for j in range(60) if j % 3 == 0}
    seen = {}

    def lock(*a, **k):
        seen["lock"] = True
        raise SystemExit("잠금 확인")
    monkeypatch.setattr(oneshot, "acquire", lock)
    monkeypatch.setattr(oneshot, "taken", lambda conn, key: [])
    for k, v in {"N_RND": 3, "G3_N": 2, "G0_TOL": 1.0, "G4_MED": 0, "G4_FALL": 1.0, "G5_UP": 1, "G5_SEASONS": 0}.items():
        monkeypatch.setattr(E9, k, v)
    logs = []
    try:
        E9.run_round(px, fx.iloc[0:0], fx, corp, fil, (set(dates), dates), set(px["code"]), None, None, period="dev", ids={"K9"}, sha="t", log=logs.append)
    except SystemExit:
        pass
    g6 = [x for x in logs if x.startswith("G6:")]
    assert E9.N_TRIALS == 363 and E9.HOLDS == (20,) and g6 and "g*" in g6[0]
    assert any(x.startswith("20일:") for x in logs[:logs.index(g6[0])])          # g*가 G6보다 먼저 적힌다


def test_impact_cost_only_when_order_is_large_vs_volume():
    from quant.kr import lab as L
    px, fx, corp, p, uni, ctx, cm = _base()
    ev = pd.DataFrame({"ci": [3], "sig_i": [400], "sue_mc": [0.05]})
    a = L.slot_book(ev, ctx, hold=5, start_i=400, end_i=420)
    small = L.slot_book(ev, ctx, hold=5, start_i=400, end_i=420, impact=(1e8, 0.05, 0.005))     # 1억/40 ≪ 거래대금 5%
    big = L.slot_book(ev, ctx, hold=5, start_i=400, end_i=420, impact=(1e13, 0.05, 0.005))
    assert np.allclose(a["nav"], small["nav"]) and big["n"].get("충격 비용") == 1 and big["nav"].iloc[-1] < a["nav"].iloc[-1]


def test_monthly_hold_bench_pays_rebalancing_costs():
    from quant.kr import lab as L
    px0, _, corp0, _ = _synth(n=10, end="2012-12-31", vol=0.0)
    p0, uni0, ctx0 = _ctx(px0, corp0)
    m = L.hold_bench_monthly(ctx0, 300, 340)
    cost = L.FEE + L.SLIP
    assert np.isclose(m.iloc[0], 1 - cost) and np.isclose(m.iloc[-1], 1 - cost)   # 가격이 안 움직이면 처음 사는 비용만(비중이 그대로라 되돌림 0)


def test_overlap_note_counts_days_after_window():
    from quant.kr import lab as L
    d = pd.bdate_range("2016-12-01", "2017-02-28")
    o = L.overlap_note(d, "2016-12-31", L.book_end(d, "2016-12-31", 20, lag=2))
    assert o["겹친 거래일"] == 22 and o["구간 마지막 거래일"] == "2016-12-30"
