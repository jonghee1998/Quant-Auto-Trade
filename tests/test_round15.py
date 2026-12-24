"""15차(설계 #323) 같은 지수 ETF 상대 괴리: 합성 시세·가짜 ETF만(TEST01 등), 인터넷 없음."""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from quant.forecast import round15 as R

HOLIDAY = pd.Timestamp("2015-05-05")


def synth_etf(seed: int = 1, first: str = "2010-01-04", last: str = "2024-03-29") -> tuple[pd.DataFrame, pd.DatetimeIndex]:
    """가짜 ETF 일별(KRX 'ETF 일별매매정보' 모양). 코스피200 묶음(PR 분배 2개 + TR 1개), 코스닥150 묶음 2개, S&P500 환노출 2개(버려야 함),
    S&P500(H) 2개, 레버리지·커버드콜(빼야 함). 휴장일 하루는 앞 날 줄을 되풀이한다(KRX 응답 특성)."""
    rng = np.random.default_rng(seed)
    days = pd.bdate_range(first, last)
    trade = days[days != HOLIDAY]
    T = len(trade)
    k200 = 200 * np.exp(np.cumsum(rng.normal(0.0002, 0.01, T)))
    k200tr = k200 * np.cumprod(np.full(T, 1 + 0.015 / 252))
    kq = 1000 * np.exp(np.cumsum(rng.normal(0.0001, 0.013, T)))
    sp = 300 * np.exp(np.cumsum(rng.normal(0.0004, 0.011, T)))
    sph = 300 * np.exp(np.cumsum(rng.normal(0.0003, 0.011, T)))
    ex_days = set()
    for y in range(trade[0].year, trade[-1].year + 1):
        apr = trade[(trade.year == y) & (trade.month == 4)]
        if len(apr) >= 2:
            ex_days.add(apr[-2])
    rows = []

    def add(code, name, idx_name, idx, *, dist=False, start=0, prem_sd=0.002, value=2e9, na=1e11, phi=0.5):
        a, prem = 1.0, 0.0
        for t in range(start, T):
            d = trade[t]
            if dist:
                if d in ex_days:
                    a = 1.0                                                # 분배락: 쌓인 배당만큼 NAV가 지수보다 떨어짐
                else:
                    a *= 1 + 0.015 / 252
            nav = idx[t] * (a if dist else 1.0) * 10
            prem = phi * prem + rng.normal(0, prem_sd)
            close = nav * np.exp(prem)
            rows.append({"date": d.date().isoformat(), "code": code, "name": name, "close": round(close, 2), "nav": round(nav, 2),
                         "ret": None, "net_assets": na * (1 + 0.0001 * t), "index_name": idx_name, "index_close": round(idx[t], 4),
                         "value": value * (1 + 0.1 * rng.random()), "shares": 1e6 + t, "volume": 1000 + t})

    add("069500", "가짜 200", "코스피 200", k200, dist=True, na=5e12)
    add("TEST01", "가짜 200TR", "코스피 200 TR", k200tr, start=200, na=1e12)
    add("TEST02", "다른 200", "코스피 200", k200, dist=True, start=10, na=8e11)
    add("TEST03", "가짜 코스닥150", "코스닥 150", kq, na=3e11)
    add("TEST04", "다른 코스닥150", "코스닥 150", kq, start=300, na=1e11)
    add("TEST05", "가짜 미국S&P500", "S&P 500", sp, start=2000, na=4e11)
    add("TEST06", "다른 미국S&P500TR", "S&P 500 TR", sp, start=2100, na=2e11)
    add("TEST07", "가짜 미국S&P500(H)", "S&P 500 (KRW Hedged)", sph, start=100, na=2e11)
    add("TEST08", "다른 미국S&P500(H)", "S&P 500 Hedged", sph, start=150, na=1e11)
    add("TEST09", "가짜 200 레버리지", "코스피 200 레버리지", k200, na=9e12)
    add("TEST10", "가짜 200 커버드콜", "코스피 200 커버드콜", k200, na=9e12)
    df = pd.DataFrame(rows)
    prev = df[df["date"] == (HOLIDAY - pd.offsets.BDay(1)).date().isoformat()].copy()
    df = pd.concat([df, prev.assign(date=HOLIDAY.date().isoformat())], ignore_index=True)   # 휴장일 되풀이 줄
    return df, trade


@pytest.fixture(scope="module")
def etf():
    return synth_etf()


@pytest.fixture(scope="module")
def prepared(etf):
    return R.prepare(etf[0])


def test_cells_match_design():
    cs = R.cells()
    assert [c["id"] for c in cs] == ["X1_RP10", "X2_RP25", "X3_DV10", "X4_DV25", "X5_RIDGE", "X6_HGB", "X7_MLP"]
    assert [c["theta"] for c in cs[:4]] == [0.001, 0.0025, 0.001, 0.0025] and all(c["family"] == "X" for c in cs)
    assert R.N_EFF_TABLE + R.N_EFF_ADD == 63 and R.PREV_TRIALS == 672 and R.PLAN_ISSUE == 323   # 15차 자체 번호(지금 라운드 번호와 별개)


def test_group_keys():
    assert R.group_key("가짜 200", "코스피 200") == R.group_key("가짜 200TR", "코스피 200 TR") == "코스피200"
    assert R.group_key("x", "S&P 500 TR") == R.group_key("x", "S&P 500 Total Return Index") == R.group_key("x", "S&P 500 (KRW)") == "S&P500"
    assert R.group_key("가짜 미국S&P500(H)", "S&P 500 (KRW Hedged)") == "S&P500|H"
    assert R.excluded_name("가짜 200 레버리지") and R.excluded_name("가짜 커버드콜") and R.excluded_name("가짜 액티브") and not R.excluded_name("가짜 200")
    assert R.confirm_like_name("다른 미국S&P500TR") and not R.confirm_like_name("가짜 미국S&P500(H)") and not R.confirm_like_name("가짜 미국S&P500TOP10")


def test_prepare_drops_confirm_and_holiday(prepared):
    panels, info = prepared
    assert info["confirm_rows_dropped"] > 0 and info["confirm_rows_left"] == 0 and R.xg4(info)["pass"]
    assert set(panels) == {"코스피200", "코스닥150", "S&P500|H"}                     # 레버리지·커버드콜 빠짐, S&P 환노출 버림
    k = panels["코스피200"]
    assert HOLIDAY not in k.dates and k.dates[-1] <= R.DISC_END
    assert all(c.split("@")[0] in {"069500", "TEST01", "TEST02"} for c in k.codes)


def test_distribution_reconstruction(etf, prepared):
    panels, _ = prepared
    k = panels["코스피200"]
    j = [c.split("@")[0] for c in k.codes].index("069500")
    assert k.exdiv[:, j].sum() >= 10                                                  # 해마다 4월 분배락을 찾음
    x = R.xg3(etf[0])
    assert x["pass"] and abs(x["ann_diff"]) < 0.002 and x["ann_diff_without_dist"] < -0.01   # 분배금을 안 넣으면 1.5%쯤 처짐
    assert set(x["진단"]) == {"설계 문턱0.30", "문턱0.10", "문턱0.05", "TR지수·0.30", "TR지수·0.10", "TR지수·0.05"} and all(np.isfinite(v["nav_ann_diff"]) for v in x["진단"].values())
    assert R.EX_GAP == -0.001 and R.EX_GAP_DESIGN == -0.003                          # 관문 2회차: 미리 정한 대응 ②(자기 지수 0.10%p)


def _toy(prem_b: dict[int, float], T: int = 120, block: dict | None = None, inelig: dict | None = None) -> R.Panel:
    dates = pd.bdate_range("2012-01-02", periods=T)
    nav = np.full((T, 2), 100.0)
    close = nav.copy()
    for t, p in prem_b.items():
        close[t, 1] = 100.0 * np.exp(p)
    tr = np.zeros((T, 2))
    tr[:, 0], tr[:, 1] = 0.001, 0.002                                               # B가 하루 0.1%p 더 번다
    elig = np.ones((T, 2), dtype=bool)
    for (t, j) in (inelig or {}):
        elig[t, j] = False
    blk = np.zeros((T, 2), dtype=bool)
    for (t, j) in (block or {}):
        blk[t, j] = True
    return R.Panel("T", dates, ["A@T", "B@T"], close, nav, tr, elig, blk, np.array([[2.0, 1.0]] * T), np.ones((T, 2)), np.ones((T, 2)),
                   np.zeros((T, 2), dtype=bool))


def test_book_next_day_execution_and_costs():
    p = _toy({5: -0.005})                                                             # 5일에 B가 0.5% 쌈 → 6일 종가에 옮김
    s = R.signal(p, "rp")
    bk = R.book_group(p, s, 0.001)
    assert bk.start == 1 and bk.cell[1] == pytest.approx(-R.COST) and bk.base[1] == pytest.approx(-R.COST)   # 0일 결정 → 1일 들어감
    assert bk.hold_c[5] == 0 and bk.hold_c[6] == 1 and bk.switches == 1
    assert bk.cell[6] == pytest.approx((1 + 0.001) * (1 - 2 * R.COST) - 1)          # 6일 수익은 옛 보유(A) 몫, 그 종가에 파는·사는 비용
    assert bk.cell[7] == pytest.approx(0.002) and bk.base[7] == pytest.approx(0.001)
    late = R.book_group(p, s, 0.001, delay=2)
    assert late.hold_c[6] == 0 and late.hold_c[7] == 1
    same = R.book_group(p, s, 0.001, delay=0)
    assert same.hold_c[5] == 1                                                        # 보고 전용: 신호 종가에 바로
    assert R.book_group(p, s, 0.01).switches == 0                                     # 문턱보다 작으면 안 옮김


def test_book_block_and_ineligible():
    p = _toy({5: -0.005}, block={(5, 1): True})
    assert R.book_group(p, R.signal(p, "rp"), 0.001).hold_c[6] == 0                   # 분배락 막힌 B는 안 삼
    q = _toy({}, inelig={(10, 0): True})
    bk = R.book_group(q, R.signal(q, "rp"), 0.001)
    assert bk.hold_b[11] == 1 and bk.base_moves == 1 and bk.hold_c[11] == 1          # 든 A가 자격을 잃으면 둘 다 옮김


def test_blocked_on_fill_day_cancels_order():
    """신호 다음 날(체결 날) 사는 쪽이나 파는 쪽이 분배락으로 막히면 그 주문은 지우고 지금 보유를 이어 간다(Codex #325)."""
    p = _toy({5: -0.005}, block={(6, 1): True})                                       # B가 체결 날 막힘
    bk = R.book_group(p, R.signal(p, "rp"), 0.001)
    assert bk.hold_c[6] == 0 and bk.hold_c[7] == 0 and bk.cancels == 1 and bk.cell[6] == pytest.approx(0.001) and bk.switches == 0   # 지운 주문은 안 셈
    q = _toy({5: -0.005}, block={(6, 0): True})                                       # 파는 A가 체결 날 막힘
    assert R.book_group(q, R.signal(q, "rp"), 0.001).hold_c[6] == 0
    r = _toy({}, block={(1, 0): True})                                                # 처음 들어가는 날 A가 막힘 → 그날 다시 정해 다음 날 B로
    bk = R.book_group(r, R.signal(r, "rp"), 0.001)
    assert bk.start == 2 and bk.hold_c[1] == -1 and bk.hold_c[2] == bk.hold_b[2] == 1 and bk.cell[2] == pytest.approx(-R.COST)


def test_sell_side_missing_price_sells_at_last_value():
    """든 ETF 값이 없는 날(상장폐지·빈 줄)에는 마지막 값으로 팔고 옮긴다 — 지우면 사라진 ETF에 묶인다."""
    p = _toy({}, inelig={(t, 0): True for t in range(10, 120)})
    p.close[11:, 0] = np.nan
    p.tr[11:, 0] = np.nan
    bk = R.book_group(p, R.signal(p, "rp"), 0.001)
    assert bk.hold_c[11] == 1 and bk.hold_b[11] == 1 and bk.switches == 1 and bk.base_moves == 1 and bk.cancels == 0


def test_gap_return_counts_from_last_price():
    """빈 줄 다음 날 수익은 마지막 값부터(100 → 빈 날 → 110이면 다음 날 +10%)."""
    d = pd.bdate_range("2012-01-02", periods=5)
    g = pd.DataFrame({"date": d, "code": "TEST01", "close": [100.0, 100.0, np.nan, 110.0, 110.0], "nav": [100.0, 100.0, np.nan, 110.0, 110.0],
                      "index_close": [10.0, 10.0, np.nan, 11.0, 11.0], "value": 1e9, "volume": 1.0, "net_assets": 1.0, "shares": 1.0})
    out = R._per_code(g, d)
    assert np.isnan(out["tr"].iloc[2]) and out["tr"].iloc[3] == pytest.approx(0.10) and not out["exdiv"].any()
    h = pd.DataFrame({"date": d[:3], "code": "TEST01", "close": [100.0, 95.0, 95.0], "nav": [100.0, np.nan, 95.0],     # NAV 칸만 빈 날
                      "index_close": [100.0, 95.0, 95.0], "value": 1e9, "volume": 1.0, "net_assets": 1.0, "shares": 1.0})
    o = R._per_code(h, d[:3])
    assert not o["exdiv"].any() and o["tr"].iloc[2] == pytest.approx(0.0)              # 없는 분배금을 만들지 않음
    c = pd.DataFrame({"date": d[:3], "code": "TEST01", "close": [100.0, np.nan, 95.0], "nav": [100.0, 95.0, 95.0],     # 분배락 날 종가만 빈 날
                      "index_close": [100.0, 100.0, 100.0], "value": 1e9, "volume": 1.0, "net_assets": 1.0, "shares": 1.0})
    o = R._per_code(c, d[:3])
    assert o["exdiv"].iloc[1] and o["tr"].iloc[2] == pytest.approx(0.0)                # 분배금은 다음 종가 날로 넘겨 잃지 않음


def test_dv_uses_only_past():
    p = _toy({t: -0.004 for t in range(0, 120)})                                      # B가 늘 싸면 dv는 0 근처 → 안 옮김
    s = R.signal(p, "dv", 60)
    assert np.isnan(s[59, 1]) and abs(s[70, 1]) < 1e-9
    assert R.book_group(p, s, 0.001).switches == 0


def test_pooled_and_score(prepared):
    panels, _ = prepared
    cal = pd.DatetimeIndex(sorted(set().union(*[set(p.dates) for p in panels.values()])))
    c = R.cells()[0]
    r = R.score_cell(panels, cal, c, largest=R.largest_group(panels))
    assert 0 <= r["win"] <= 1 and np.isfinite(r["cost_x2"]) and np.isfinite(r["delay2"]) and np.isfinite(r["no_largest"])
    assert r["switches_per_group_year"] > 0 and r["end"] <= str(R.DISC_END.date())
    r1 = R.run_cell(panels, cal, c, sigs=R.cell_sigs(panels, c))
    r2 = R.run_cell(panels, cal, c, cost=2 * R.COST, sigs=R.cell_sigs(panels, c))
    assert r2["nav"].iloc[-1] < r1["nav"].iloc[-1]                                     # 비용이 실제로 걸린다


def test_leak_test_passes_and_has_power(etf, prepared):
    _, info = prepared
    lt = R.leak_test(etf[0], info["_fixed"], R.cells(), n_dates=2)
    assert lt["pass"] and lt["same_share"] == 1.0 and lt["shift_changed"] > 0


def test_leak_compare_ignores_groups_not_yet_open(etf, prepared):
    """T 뒤에 처음 열리는 묶음(합성 코스닥150 두 번째 ETF는 300일째 상장)이 있어도 T까지 보유는 같다고 본다(15차 관문 1회차 XG5 오판 고침)."""
    _, info = prepared
    T = pd.Timestamp("2011-01-10")
    base_p, _ = R.prepare(etf[0], fixed=info["_fixed"])
    pp, _ = R.prepare(R._perturb(etf[0], T, np.random.default_rng(1)), fixed=info["_fixed"])
    cal = pd.DatetimeIndex(sorted(set().union(*[set(p.dates) for p in base_p.values()])))
    c = R.cells()[0]
    a = R._holds_until(base_p, cal, c, T)
    assert any(not any(x) for _, (d, x, y) in a.items())                             # 아직 안 들어간 묶음이 있다
    assert R._sparse(a) == R._sparse(R._holds_until(pp, cal, c, T))


def test_s0_and_s2(etf):
    a = R.s0(te=0.01, years=14, switches_per_year=20, n_eff=63)
    assert a["bar"] == pytest.approx(R.MT.expected_max_sr(63, 14)) and a["turnover_cost"] == pytest.approx(0.02) and not a["pass"]
    assert R.s0(te=0.05, years=14, switches_per_year=1, n_eff=63)["pass"]
    s2 = R.xg6_s2(etf[0])
    assert s2["first_two"] is not None and s2["longest_gap_days"] == 0                 # 합성: 2018 상장 두 개 → 2021부터 늘 2개


def test_clusters_of():
    rows = [("R14_F0_H50", {"plan": 314, "round": 14, "cell": {"family": "F"}}), ("R14_F1_CARRY", {"plan": 314, "round": 14, "cell": {"family": "F"}}),
            ("R14_E2_QUAL", {"plan": 314, "round": 14, "cell": {"family": "E"}}), ("R14_LOCK", {"plan": 314}),
            ("R7_G0", {"group": "보고", "plan": 79}), ("C1_X", {"group": "C", "plan": 59}), ("K4_H0", {"plan": 140, "track": "kr"})]
    cl = R.clusters_of(rows, lock="_LOCK")
    assert len(cl) == 4                                                               # (14,F) (14,E) (59,C) (kr,140,H) — 잠금·보고는 안 셈
    assert R.n_eff_used(None)["n_eff"] == 63


class FakeStore:
    def __init__(self, etf, days):
        self.etf, self.days, self.j = etf, days, {}

    def put_json(self, k, v):
        self.j[k] = json.loads(json.dumps(v, default=str))

    def get_json(self, k, default=None):
        return self.j.get(k, default)


def test_gates_only_run_and_full_run(etf, monkeypatch, tmp_path):
    from quant.kr import oneshot
    df, days = etf
    st = FakeStore(df, days)
    monkeypatch.setattr(R, "load_raw", lambda store: (df, {}, days))
    monkeypatch.setattr(oneshot, "acquire", lambda *a, **k: (_ for _ in ()).throw(AssertionError("관문만인데 잠갔다")))
    assert R.run(None, st, ids={"R15_GATES"}, sha="t", out=tmp_path, log=lambda *_: None) == 0
    js = json.loads((tmp_path / "r15.json").read_text())
    assert js["gates"]["pass"] and js["meta"]["n_eff"] == 63 and "X1_RP10" in js["pre"] and "rows" not in js
    order = []
    real_s0 = R.s0
    monkeypatch.setattr(R, "s0", lambda *a, **k: real_s0(*a, **k) | {"pass": True})                   # 합성 괴리는 잦아 S0에 걸림 → 재는 길을 시험
    monkeypatch.setattr(oneshot, "taken", lambda conn, key: [])
    monkeypatch.setattr(oneshot, "acquire", lambda *a, **k: order.append(("lock", "lab/r15/cells.json" in st.j)))
    called = []
    monkeypatch.setattr(R, "ml_predict", lambda *a, **k: called.append(a[1]) or {})
    assert R.run(None, st, ids={"R15"}, sha="t", out=tmp_path, log=lambda *_: None) == 0
    js = json.loads((tmp_path / "r15.json").read_text())
    assert order == [("lock", True)]
    rows = js["rows"]
    measured = [n for n, p in js["pre"].items() if p["measure"]]
    assert measured == ["X1_RP10", "X2_RP25", "X3_DV10", "X4_DV25"] and set(rows) >= set(measured) and js["meta"]["n_trials"] == 672 + len(rows)
    assert all(k in rows["X1_RP10"] for k in ("win", "chain_diff", "cost_x2", "delay2", "no_largest", "same_close_report"))
    rule_pass = any(js["gate"]["cells"].get(n, {}).get("pass") for n in ("X1_RP10", "X2_RP25", "X3_DV10", "X4_DV25"))
    if not rule_pass:
        assert not called and not any(n in rows for n in ("X5_RIDGE", "X6_HGB", "X7_MLP"))
    assert len(st.j["lab/r15/promote.json"]["promote"]) <= 2
