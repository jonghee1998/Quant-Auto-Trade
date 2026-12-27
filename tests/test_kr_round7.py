"""한국 7차(설계 #221) — 사건표·잠정실적 목록·슬롯 장부. 합성 자료만(가짜 종목·가짜 고유번호), 인터넷 없음."""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from quant.ingest.http import Response


class _Mem:
    def __init__(self):
        self.json, self.frames = {}, {}

    def get_json(self, name, default=None):
        return self.json.get(name, default)

    def put_json(self, name, obj):
        self.json[name] = json.loads(json.dumps(obj, ensure_ascii=False))

    def get_frame(self, name):
        return self.frames.get(name)

    def put_frame(self, name, df):
        self.frames[name] = df.copy()


def _dart_list(pages: dict, status: str = "000"):
    """corp_code → [제목, 접수일] 목록. 한 장에 2건씩 준다(쪽 넘기기 확인)."""
    calls = []

    def fetch(url, params=None, headers=None):
        calls.append(dict(params or {}))
        assert params["pblntf_ty"] == "I" and params.get("corp_code")
        if status != "000":
            return Response(200, json.dumps({"status": status, "message": "한도"}))
        items = pages.get(params["corp_code"], [])
        if not items:
            return Response(200, json.dumps({"status": "013"}))
        k = int(params["page_no"])
        chunk = items[(k - 1) * 2:k * 2]
        return Response(200, json.dumps({"status": "000", "total_page": (len(items) + 1) // 2, "total_count": len(items),
                                         "list": [{"report_nm": n, "rcept_dt": d} for n, d in chunk]}))
    return fetch, calls


def test_prelim_keeps_only_provisional_earnings_titles_and_pages():
    from quant.kr import events as V
    fetch, calls = _dart_list({"00000001": [("연결재무제표기준영업(잠정)실적(공정공시)", "20120430"), ("주요사항보고서", "20120501"),
                                            ("[기재정정]영업(잠정)실적(공정공시)", "20120502"), ("매출액또는손익구조30%이상변동", "20130201")]})
    d, n = V.prelim_dates(fetch, "가짜키", "00000001", sleep=lambda s: None)
    assert d == ["20120430", "20120502"] and n == 2 and len(calls) == 2


def test_fetch_prelim_resumes_and_marks_companies_without_any():
    from quant.kr import events as V
    st = _Mem()
    fetch, _ = _dart_list({"00000001": [("영업(잠정)실적(공정공시)", "20150430")]})
    res = V.fetch_prelim(fetch, st, "가짜키", ["00000001", "00000002"], log=lambda s: None, sleep=lambda s: None)
    assert res["받은 회사"] == 2 and res["남음"] == 0
    done, dates = V.load_prelim(st)
    assert done == {"00000001", "00000002"} and len(dates["00000001"]) == 1 and "00000002" not in dates
    fetch2, calls2 = _dart_list({})
    V.fetch_prelim(fetch2, st, "가짜키", ["00000001", "00000002"], log=lambda s: None, sleep=lambda s: None)
    assert calls2 == []                                                   # 이미 받은 회사는 다시 묻지 않는다


def test_fetch_prelim_stops_on_quota_without_marking_done():
    from quant.kr import events as V
    st = _Mem()
    fetch, _ = _dart_list({}, status="020")
    res = V.fetch_prelim(fetch, st, "가짜키", ["00000001"], log=lambda s: None, sleep=lambda s: None)
    assert res["멈춤"] == "020" and res["받은 회사"] == 0


# ------------------------------------------------------------------ 합성 시세·재무(가짜 종목)
QUIET = lambda s: None  # noqa: E731
KINDS = {3: ("분기보고서", "Q1", 5, 15), 6: ("반기보고서", "Q2", 8, 14), 9: ("분기보고서", "Q3", 11, 14), 12: ("사업보고서", "FY", 3, 30)}


def _synth(n=30, seed=7, end="2017-04-28", vol=0.005):
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range("2010-01-04", end)
    rows = []
    for j in range(n):
        r = vol * rng.standard_normal(len(dates))
        close = 10000 * np.exp(np.cumsum(r))
        for i, d in enumerate(dates):
            rows.append((d, f"T{j:04d}0", f"가짜종목{j}", "KOSPI", close[i], close[i] * 1.01, close[i] * 0.99, np.exp(r[i]) - 1, 5e9, 3e11, 1000.0))
    px = pd.DataFrame(rows, columns=["date", "code", "name", "market", "close", "high", "low", "ret", "value", "mcap", "volume"])
    fx, fil = [], []
    for j in range(n):
        code, corp = f"T{j:04d}0", f"{j + 1:08d}"
        for y in range(2010, 2017):
            q = 1e10 * (1 + 0.5 * rng.standard_normal(4))
            for k, m in enumerate((3, 6, 9, 12)):
                name, fp, fm, fd = KINDS[m]
                filed = pd.Timestamp(y + (m == 12), fm, fd)
                end_ = pd.Timestamp(y, m, 1) + pd.offsets.MonthEnd(0)
                fil.append({"corp": corp, "rcept": f"{filed:%Y%m%d}{j:06d}", "rcept_dt": f"{filed:%Y%m%d}", "name": f"{name} ({y}.{m:02d})", "revised": False})
                base = {"code": code, "filed_date": filed, "period_end": end_, "variant": "CFS"}
                if m < 12:
                    fx.append({**base, "concept": "op_income", "period_start": end_ - pd.DateOffset(months=3) + pd.DateOffset(days=1), "value": q[k], "fiscal_period": f"{y}{fp}"})
                    fx.append({**base, "concept": "revenue", "period_start": end_ - pd.DateOffset(months=3) + pd.DateOffset(days=1), "value": 5 * q[k], "fiscal_period": f"{y}{fp}"})
                if m == 9:
                    fx.append({**base, "concept": "op_income", "period_start": pd.Timestamp(y, 1, 1), "value": q[:3].sum(), "fiscal_period": f"{y}Q3누적"})
                if m == 12:
                    fx.append({**base, "concept": "op_income", "period_start": pd.Timestamp(y, 1, 1), "value": q.sum(), "fiscal_period": f"{y}FY"})
    from quant.kr import panel as P
    fx = P.add_q4(pd.DataFrame(fx))
    corp = pd.DataFrame({"code": [f"T{j:04d}0" for j in range(n)], "corp_code": [f"{j + 1:08d}" for j in range(n)], "induty_code": ["2611"] * n})
    return px, fx, corp, fil


def _ctx(px, corp):
    from quant.kr import events as V
    from quant.kr import experiments6 as E6
    from quant.kr import lab as L
    from quant.kr import panel as P
    p = P.Panel.build(px, traded_by="volume")
    uni = V.Universe(p, min_mcap=1e11, min_value=5e8, drop=E6.is_fin(corp, p.codes).to_numpy())
    return p, uni, L.book_ctx(p, uni)


def test_fast_universe_and_trade_flags_match_the_panel_rules():
    from quant.kr import events as V
    from quant.kr import lab as L
    from quant.kr import panel as P
    px, _, _, _ = _synth(n=8, end="2011-06-30")
    px.loc[(px["code"] == "T00030") & (px["date"] == pd.Timestamp("2011-03-02")), ["ret", "close", "high"]] = [0.30, 13000.0, 13000.0]
    px.loc[(px["code"] == "T00040") & (px["date"] >= pd.Timestamp("2011-02-01")), "volume"] = 0.0
    p = P.Panel.build(px, traded_by="volume")
    uni = V.Universe(p, min_mcap=1e11, min_value=5e8)
    cb, cs = L.trade_flags(p)
    for t in (p.dates[260], p.dates[300], p.dates[-1]):
        i = p.dates.get_loc(t)
        assert set(p.codes[uni.mask(i)]) == set(P.universe(p, t, min_mcap=1e11, min_value=5e8))
        b, s = p.limit_flags(i)
        assert (cb[i] == b.to_numpy()).all() and (cs[i] == s.to_numpy()).all()


def test_events_use_prior_filed_same_quarter_and_q4_subtraction():
    from quant.kr import events as V
    px, fx, corp, _ = _synth(n=3, end="2014-12-31")
    p, uni, _ = _ctx(px, corp)
    ev = V.build_events(fx, fx.iloc[0:0], p, uni=uni, corp_of={"T00000": "00000001"})
    e = ev[(ev["code"] == "T00000") & (ev["fiscal_period"] == "2013Q4")].iloc[0]
    f = fx[fx["code"] == "T00000"]
    fy = lambda y: f[(f["fiscal_period"] == f"{y}FY")]["value"].iloc[0] - f[f["fiscal_period"] == f"{y}Q3누적"]["value"].iloc[0]  # noqa: E731
    assert np.isclose(e["op_q"], fy(2013)) and np.isclose(e["op_q_prev"], fy(2012))
    assert np.isclose(e["sue_mc"], (fy(2013) - fy(2012)) / 3e11)
    assert e["filed_date"] == pd.Timestamp("2014-03-30") and p.dates[e["sig_i"]] == pd.Timestamp("2014-03-31")   # 일요일 접수 → 월요일 신호
    assert p.dates[e["prev_i"]] == pd.Timestamp("2014-03-28")
    q4_2010 = ev[(ev["code"] == "T00000") & (ev["fiscal_period"] == "2010Q4")]
    assert q4_2010.empty                                                    # 2011-12-31 전에 끝나는 1년 값에서 만든 4분기는 없다
    q4_2011 = ev[(ev["code"] == "T00000") & (ev["fiscal_period"] == "2011Q4")].iloc[0]
    assert np.isnan(q4_2011["sue_mc"])                                       # 1년 전(2010 4분기)이 없으니 계산하지 않는다


def test_variant_clash_and_same_day_duplicates():
    from quant.kr import events as V
    px, fx, corp, _ = _synth(n=2, end="2013-12-31")
    p, uni, _ = _ctx(px, corp)
    fx = fx.copy()
    fx.loc[(fx["code"] == "T00000") & (fx["fiscal_period"] == "2012Q1"), "variant"] = "OFS"
    dup = fx[(fx["code"] == "T00010") & (fx["fiscal_period"] == "2012Q2") & (fx["concept"] == "op_income")].assign(period_end=pd.Timestamp("2012-03-31"),
                                                                                                                 period_start=pd.Timestamp("2012-01-01"))
    ev = V.build_events(pd.concat([fx, dup]), fx.iloc[0:0], p, uni=uni)
    c = ev[(ev["code"] == "T00000") & (ev["fiscal_period"] == "2012Q1")].iloc[0]
    assert c["clash"] and np.isnan(c["sue_mc"])
    assert not ev.duplicated(["code", "filed_date"]).any()


def test_event_selection_ignores_prices_after_the_signal():
    from quant.kr import events as V
    px, fx, corp, _ = _synth(n=3, end="2013-12-31")
    p, uni, _ = _ctx(px, corp)
    a = V.build_events(fx, fx.iloc[0:0], p, uni=uni)
    px2 = px.copy()
    later = px2["date"] >= pd.Timestamp("2012-05-16")
    px2.loc[later, "mcap"] *= 7.0
    px2.loc[later, "ret"] = 0.05
    p2, uni2, _ = _ctx(px2, corp)
    b = V.build_events(fx, fx.iloc[0:0], p2, uni=uni2)
    k = ["code", "filed_date", "sue_mc", "sig_i"]
    early = lambda e: e[e["filed_date"] <= pd.Timestamp("2012-05-15")][k].reset_index(drop=True)  # noqa: E731
    pd.testing.assert_frame_equal(early(a), early(b))


def test_buy_happens_after_the_filing_day_close():
    from quant.kr import events as V
    px, fx, corp, _ = _synth(n=2, end="2013-12-31")
    p, uni, ctx = _ctx(px, corp)
    ev = V.build_events(fx, fx.iloc[0:0], p, uni=uni)
    entry = p.dates[(ev["sig_i"] + 1).clip(upper=len(p.dates) - 1)]
    assert (entry > ev["filed_date"].to_numpy()).all()                       # 접수일 종가에는 절대 사지 않는다(휴일·장 마감 뒤 접수여도)


def _ev(ctx, rows):
    return pd.DataFrame(rows, columns=["ci", "sig_i", "sue_mc"])


def test_slot_book_skips_upper_limit_and_delays_sale_on_lower_limit():
    from quant.kr import lab as L
    px, _, corp, _ = _synth(n=6, end="2011-12-30")
    p, uni, ctx = _ctx(px, corp)
    i = 300
    ctx.can_buy[i + 1, 0] = False                                            # 체결일 상한가 → 사지 않는다
    b = L.slot_book(_ev(ctx, [(0, i, 0.05), (1, i, 0.02)]), ctx, hold=5, start_i=i, end_i=i + 30, slots=40)
    assert b["n"]["상한가·거래 없음"] == 1 and b["n"]["샀음"] == 1
    ctx.can_buy[i + 1, 0] = True
    ctx.can_sell[i + 6:i + 9, 1] = False                                     # 파는 날부터 사흘 하한가 → 넷째 날 판다
    b2 = L.slot_book(_ev(ctx, [(1, i, 0.02)]), ctx, hold=5, start_i=i, end_i=i + 30, slots=40)
    I = lambda a, b: float(np.prod(1 + ctx.idle_ret[a:b + 1]))  # noqa: E731
    cost = L.FEE + L.SLIP
    amt = I(i, i + 1) / 40
    held = float(np.prod(1 + ctx.R[i + 2:i + 10, 1]))                       # 산 다음 날부터 i+9일 종가까지 든다(i+6~i+8은 못 판다)
    want = ((I(i, i + 1) - amt * (1 + cost)) * I(i + 2, i + 9) + amt * held * (1 - cost - L.SELL_TAX)) * I(i + 10, i + 30)
    assert np.isclose(b2["nav"].iloc[-1], want, rtol=1e-12)


def test_slot_book_fills_by_surprise_when_slots_run_out():
    from quant.kr import lab as L
    px, _, corp, _ = _synth(n=6, end="2011-12-30")
    p, uni, ctx = _ctx(px, corp)
    i = 300
    b = L.slot_book(_ev(ctx, [(0, i, 0.02), (1, i, 0.09), (2, i, 0.05)]), ctx, hold=5, start_i=i, end_i=i + 20, slots=2)
    assert b["n"]["샀음"] == 2 and b["n"]["슬롯 부족"] == 1
    b1 = L.slot_book(_ev(ctx, [(0, i, 0.02), (1, i, 0.09), (2, i, 0.05)]), ctx, hold=5, start_i=i, end_i=i + 20, slots=1)
    only = L.slot_book(_ev(ctx, [(1, i, 0.09)]), ctx, hold=5, start_i=i, end_i=i + 20, slots=1)
    assert np.allclose(b1["nav"], only["nav"])                               # 한 칸이면 서프라이즈가 가장 큰 종목


def test_random_events_have_no_expected_edge_over_the_matched_baseline():
    from quant.kr import lab as L
    px, _, corp, _ = _synth(n=30, end="2012-12-31", vol=0.02)
    p, uni, ctx = _ctx(px, corp)
    rng = np.random.default_rng(1)
    pool = _ev(ctx, [(int(c), int(s), float(rng.standard_normal())) for s in range(270, 480, 3) for c in rng.choice(30, 5, replace=False)])
    good = pool.iloc[::2]
    ex = []
    for s in range(30):
        b = L.slot_book(good, ctx, hold=20, start_i=270, end_i=len(p.dates) - 1, seed=s, pool=pool)
        d = L.monthly(b["nav"]) - L.monthly(b["nav_base"])
        ex.append(float(d.mean()))
    ex = np.array(ex)
    assert abs(ex.mean()) < 3 * ex.std(ddof=1) / np.sqrt(len(ex)) + 1e-4


def test_round7_locks_before_any_strategy_book(monkeypatch):
    """관문이 통과하면 잠금은 무작위 대조(seed 있음) 다음, 사건 바구니(seed 없음)보다 먼저다. 잠금이 실패하면 수익을 계산하지 않는다."""
    from quant.kr import experiments7 as E7
    from quant.kr import lab as L
    from quant.kr import oneshot
    px, fx, corp, fil = _synth(n=30, seed=3)
    order = []
    real = L.slot_book

    def spy(*a, **kw):
        order.append("rnd" if kw.get("seed") is not None else "book")
        return real(*a, **kw)

    def lock(*a, **kw):
        order.append("lock")
        raise SystemExit("잠금 확인")

    monkeypatch.setattr(L, "slot_book", spy)
    monkeypatch.setattr(oneshot, "acquire", lock)
    monkeypatch.setattr(oneshot, "taken", lambda conn, key: [])
    monkeypatch.setattr(E7, "N_RND", 3)
    done = {f"{j + 1:08d}" for j in range(30)}
    alive = set(px["code"])
    try:
        E7.run_round(px, fx.iloc[0:0], fx, corp, fil, (done, {}), alive, None, None, period="dev", ids={"K7"}, sha="test", log=QUIET)
    except SystemExit as e:
        assert "잠금 확인" in str(e) or "판정" in str(e)
    assert "lock" in order and "book" not in order[:order.index("lock")]
    assert order[:order.index("lock")] == ["rnd"] * 3


def test_g0_skips_a_company_whose_latest_report_is_a_variant_clash():
    """G0는 '그 달 최근 사건'을 먼저 고른다. 최근 보고서가 연결/별도 엇갈림이면 더 오래된 사건으로 내려가 6차의 최근 분기와 비교하지 않는다."""
    from quant.kr import events as V
    from quant.kr import experiments7 as E7
    px, fx, corp, _ = _synth(n=4, end="2015-12-31")
    fx = fx.copy()
    fx.loc[(fx["fiscal_period"] == "2014Q1"), "variant"] = "OFS"
    p, uni, _ = _ctx(px, corp)
    ev = V.build_events(fx, fx.iloc[0:0], p, uni=uni)
    months = [t for t in p.month_ends() if pd.Timestamp("2014-06-01") <= t <= pd.Timestamp("2014-09-30")]
    g = E7.g0_match(ev, fx, fx.iloc[0:0], p, uni, months)
    assert g["같은 비율"] == 1.0 and g["pass"]


def test_sp_calendar_maps_signal_month_to_the_next_calendar_month_without_duplicates():
    from quant.kr import experiments7 as E7
    sp = pd.Series([0.01, 0.02, 0.03], index=pd.DatetimeIndex(["2015-01-30", "2015-02-27", "2015-03-31"]))   # 1·2월은 마지막 거래일이 달 끝이 아니다
    c = E7.sp_calendar(sp)
    assert list(c.index) == list(pd.DatetimeIndex(["2015-02-28", "2015-03-31", "2015-04-30"])) and c.index.is_unique


def test_rerun_needs_a_human_token_and_adds_trials():
    from quant.kr import experiments7 as E7
    assert E7.N_TRIALS == E7.PREV_TRIALS + E7.ROUND_TRIALS * (1 + E7.RERUNS) and E7.RERUN_REASON


def test_hold_bench_shows_trading_costs_that_the_matched_baseline_cancels():
    """같은 비용을 내는 기준선과의 차이에서는 비용이 지워지지만, 그냥 들고 있기와 비교하면 비용만큼 뒤진다."""
    from quant.kr import lab as L
    px, _, corp, _ = _synth(n=20, end="2012-12-31", vol=0.0)
    p, uni, ctx = _ctx(px, corp)
    ev = pd.DataFrame([(c, s, 0.05) for s in range(270, 480, 25) for c in range(5)], columns=["ci", "sig_i", "sue_mc"])
    b = L.slot_book(ev, ctx, hold=10, start_i=270, end_i=len(p.dates) - 1)
    h = L.hold_bench(ctx, 270, len(p.dates) - 1)
    rep = L.abs_report(b, h)
    assert np.allclose(h["cap"], 1.0) and np.allclose(h["eq"], 1.0)          # 가격이 안 움직이면 그냥 들고 있기는 그대로
    assert rep["장부"]["cagr"] < 0 and rep["장부 − 들고 있기 eq"]["mean"] < 0 # 사고판 장부는 비용만큼 잃는다
    d = (L.monthly(b["nav"]) - L.monthly(b["nav_base"])).abs().max()
    assert d < 1e-9                                                           # 같은 시점 기준선과의 차이에서는 비용이 지워진다
