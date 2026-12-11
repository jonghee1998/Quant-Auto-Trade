"""한국 8차(설계 #229) — 칸·맞수·슬롯 규칙·결론 틀. 합성 자료만(가짜 종목), 인터넷 없음."""
from __future__ import annotations

import numpy as np
import pandas as pd

from test_kr_round7 import _ctx, _synth

QUIET = lambda s: None  # noqa: E731


def _setup(n=40, end="2014-12-31"):
    from quant.kr import chars as C
    px, fx, corp, fil = _synth(n=n, end=end, vol=0.01)
    p, uni, ctx = _ctx(px, corp)
    q = C.quarter_table(fx, fx.iloc[0:0])
    ttm = C.ttm_matrix(q, p)
    return px, fx, corp, fil, p, uni, ctx, q, ttm


def test_ttm_uses_only_reports_filed_before_the_day_and_first_filed_version():
    from quant.kr import chars as C
    px, fx, corp, fil, p, uni, ctx, q, ttm = _setup(n=3)
    j = 0
    f = fx[(fx["code"] == "T00000") & (fx["concept"] == "op_income")]
    qs = f[((f["period_end"] - f["period_start"]).dt.days).between(80, 100)].set_index("fiscal_period")["value"]
    d_before = int(np.searchsorted(p.dates.values, np.datetime64("2013-05-15"), side="left"))          # 2013Q1 접수일 당일
    d_after = d_before + 1
    want_before = qs[["2012Q1", "2012Q2", "2012Q3", "2012Q4"]].sum()
    want_after = qs[["2012Q2", "2012Q3", "2012Q4", "2013Q1"]].sum()
    assert np.isclose(ttm[d_before, j], want_before) and np.isclose(ttm[d_after, j], want_after)
    rev = f[f["fiscal_period"] == "2012Q2"].assign(filed_date=pd.Timestamp("2013-06-03"), value=9e12)   # 나중에 접수된 고친 값
    q2 = C.quarter_table(pd.concat([fx, rev]), fx.iloc[0:0])
    t2 = C.ttm_matrix(q2, p)
    assert np.isclose(t2[d_after + 30, j], ttm[d_after + 30, j])                                          # 먼저 접수된 원본만


def test_cells_do_not_change_when_data_after_the_day_is_cut():
    from quant.kr import chars as C
    from quant.kr import experiments6 as E6
    from quant.kr import experiments8 as E8
    px, fx, corp, fil, p, uni, ctx, q, ttm = _setup(n=30)
    cells = C.Cells(ctx.mask, ctx.mcap, ctx.A, ttm)
    days = [300, 400, 520, 600]
    g = E8.g3_leak(px, q, p, cells, days, lambda codes: E6.is_fin(corp, codes).to_numpy(), {"min_mcap": 1e11, "min_value": 5e8})
    assert g["같은 비율"] == 1.0 and g["pass"]


def test_peers_exclude_self_and_recent_good_signals_and_fall_back_to_size():
    from quant.kr import chars as C
    px, fx, corp, fil, p, uni, ctx, q, ttm = _setup(n=40)
    cells = C.Cells(ctx.mask, ctx.mcap, ctx.A, ttm)
    d = 400
    good = pd.DataFrame({"ci": [5, 7], "sig_i": [d - 3, d - 40]})
    pe = C.Peers(cells, good, "cell")
    u, full, size_only = cells.day(d, "cell")
    got = pe(3, d)
    assert 3 not in got and 5 not in got                                     # 자신, 20일 안 좋은 사건 종목은 빠진다
    same = set(u[full[u] == full[3]]) - {3, 5}
    if len(same) >= C.MIN_PEERS:
        assert set(got) == same
    else:
        assert set(got) == set(u[size_only[u] == size_only[3]]) - {3, 5} and pe.fallback == 1


def test_slot_rule_reads_only_the_event_table():
    from quant.kr import chars as C
    good = pd.DataFrame({"ci": range(120), "sig_i": [100 + (k % 30) for k in range(120)]})
    a = C.slot_rule(good, 90, 400)
    b = C.slot_rule(good.assign(car=np.random.default_rng(0).standard_normal(120), sue_mc=9.9), 90, 400)
    assert a == b and a["K"] % 10 == 0 and 40 <= a["K"] <= 200


def test_event_car_against_peers_matches_hand_calculation():
    from quant.kr import lab as L
    px, fx, corp, fil, p, uni, ctx, q, ttm = _setup(n=12)
    ev = pd.DataFrame({"ci": [2], "sig_i": [400], "sue_mc": [0.05]})
    peers = np.array([4, 6, 8])
    c = L.event_car(ev, ctx, h=20, bench=lambda ci, d: peers)
    e, x = 401, 421
    want = (ctx.A[x, 2] / ctx.A[e, 2] - 1) - np.mean(ctx.A[x, peers] / ctx.A[e, peers] - 1)
    assert np.isclose(c["car"].iloc[0], want)


def test_cell_baseline_book_buys_the_given_peers():
    from quant.kr import lab as L
    px, fx, corp, fil, p, uni, ctx, q, ttm = _setup(n=12)
    ev = pd.DataFrame({"ci": [2], "sig_i": [400], "sue_mc": [0.05]})
    peers = np.array([4, 6])
    b = L.slot_book(ev, ctx, hold=5, start_i=400, end_i=420, slots=40, base="cell", peer_fn=lambda ci, d: peers)
    I = lambda a, z: float(np.prod(1 + ctx.idle_ret[a:z + 1]))  # noqa: E731
    cost = L.FEE + L.SLIP
    amt = I(400, 401) / 40
    held = np.mean([np.prod(1 + ctx.R[402:407, k]) for k in peers])
    want = ((I(400, 401) - amt * (1 + cost)) * I(402, 406) + amt * held * (1 - cost - L.SELL_TAX)) * I(407, 420)
    assert np.isclose(b["nav_base"].iloc[-1], want, rtol=1e-12)


def test_conclusion_has_no_cost_sentence_without_abs_numbers():
    from quant.kr import experiments8 as E8
    lines = E8.conclusion_lines({"A": 0.004, "C": 0.001, "tC": 0.5, "R": 0.003, "tR": 1.0})
    assert lines and not any("비용" in s for s in lines) and "같은 칸의 다른 종목에서도" in lines[0]
    assert any("비용" in s for s in E8.conclusion_lines({"abs_book": 0.01, "abs_cap": 0.02, "abs_eq": 0.03, "abs_book2": 0.0}))


def test_round8_locks_after_random_controls_and_before_strategy_numbers(monkeypatch):
    from quant.kr import experiments8 as E8
    from quant.kr import lab as L
    from quant.kr import oneshot
    px, fx, corp, fil = _synth(n=60, seed=3, end="2017-04-28", vol=0.01)
    order = []
    sb, ec = L.slot_book, L.event_car

    def spy_b(*a, **kw):
        order.append("rnd" if kw.get("pick_fn") is not None and kw.get("base") == "cell" and order.count("lock") == 0 and "g0" in order else
                     ("g0" if "g0" not in order else "book"))
        return sb(*a, **kw)

    def spy_c(*a, **kw):
        order.append("rnd_car" if kw.get("pick") is not None else "car")
        return ec(*a, **kw)

    def lock(*a, **kw):
        order.append("lock")
        raise SystemExit("잠금 확인")

    monkeypatch.setattr(L, "slot_book", spy_b)
    monkeypatch.setattr(L, "event_car", spy_c)
    monkeypatch.setattr(oneshot, "acquire", lock)
    monkeypatch.setattr(oneshot, "taken", lambda conn, key: [])
    monkeypatch.setattr(E8, "N_RND", 2)
    monkeypatch.setattr(E8, "G3_DAYS", 2)
    monkeypatch.setattr(E8, "G0_TOL", 1.0)
    monkeypatch.setattr(E8, "G2_MED", 0)
    monkeypatch.setattr(E8, "G2_FALL", 1.0)
    done = {f"{j + 1:08d}" for j in range(60)}
    try:
        E8.run_round(px, fx.iloc[0:0], fx, corp, fil, (done, {}), set(px["code"]), None, None, period="dev", ids={"K8"}, sha="t", log=QUIET)
    except SystemExit as e:
        assert "잠금 확인" in str(e)
    i = order.index("lock")
    assert "car" not in order[:i] and "book" not in order[:i] and order[:i].count("rnd_car") == 2


def test_season_stats_weights_events_within_a_season():
    from quant.kr import lab as L
    c = pd.DataFrame({"entry": pd.to_datetime(["2013-05-15", "2013-05-16", "2013-06-30", "2013-08-14", "2013-11-14", "2014-03-31"]),
                      "car": [0.01, 0.03, -0.01, 0.02, 0.00, 0.04]})
    s = L.season_stats(c, cost=0.0063)
    assert s["seasons"] == 4 and np.isclose(s["mean"], np.mean([0.01, 0.02, 0.00, 0.04]))
    assert np.isclose(s["event_weighted"], c["car"].mean()) and np.isclose(s["mean_minus_cost"], s["mean"] - 0.0063)


def test_book_end_stops_after_last_hold_in_the_window():
    from quant.kr import lab as L
    d = pd.bdate_range("2016-12-01", "2017-04-30")
    i = L.book_end(d, "2016-12-31", 20)
    assert d[i] == d[d <= "2016-12-31"][-1] + pd.offsets.BDay(21) and L.book_end(d, "2017-04-30", 20) == len(d) - 1
