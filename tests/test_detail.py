import json

import numpy as np
import pandas as pd
import pytest

from quant import detail as DT
from quant.snapshot import QUOTE_DEFS


def _s(vals, start="2023-01-02"):
    return pd.Series(vals, index=pd.bdate_range(start, periods=len(vals)), dtype=float)


def test_price_stats_known_values():
    # 100 → 120 → 90 → 110: 최대 낙폭 −25%, 52주 위치 (110−90)/(120−90)=67%
    s = _s(np.r_[np.linspace(100, 120, 100), np.linspace(120, 90, 100), np.linspace(90, 110, 52)])
    st = DT.price_stats(s, bench=s * 2)
    assert st["mdd"] == -25.0 and st["pos"] == 67 and st["high"] == 120 and st["low"] == 90
    assert st["beta"] == 1.0  # 같은 움직임이면 베타 1
    assert st["ma200"] is not None and st["vol"] > 0


def test_price_stats_short_series():
    assert DT.price_stats(_s([1, 2, 3])) == {"days": 3}


def test_weekly_chart_ends_on_last_value():
    s = _s(np.arange(1, 400))
    c = DT.weekly_chart(s)
    assert 50 <= len(c) <= 54 and c[-1][1] == 399.0 and c[-1][0] <= s.index[-1].strftime("%Y-%m-%d")


def test_level_stats_and_related():
    s = _s(np.r_[np.full(2000, 20.0), np.linspace(10, 30, 500)])
    lv = DT.level_stats(s)
    assert lv["pos"] == 100 and lv["max10"] == 30 and lv["min10"] == 10
    rel = DT.related({"T10Y2Y": _s([0.5, -0.2]), "NFCI": _s([-0.4])})
    assert [r["state"] for r in rel] == ["돈 구하기 쉬움", "역전(경기 둔화 신호로 봄)"]


def test_fundamentals_quarters_yoy_per_pbr_and_restatement():
    rows = []
    for i, (end, rev) in enumerate([("2023-03-31", 100), ("2023-06-30", 110), ("2024-03-31", 120), ("2024-06-30", 132)]):
        e = pd.Timestamp(end)
        rows.append({"concept": "revenue", "period_start": e - pd.Timedelta(days=89), "period_end": e, "value": rev, "filed_date": e + pd.Timedelta(days=30)})
    rows.append({"concept": "revenue", "period_start": pd.Timestamp("2024-04-02"), "period_end": pd.Timestamp("2024-06-30"),
                 "value": 999, "filed_date": pd.Timestamp("2023-01-01")})  # 다른 기간(시작일 다름) — 별개 행
    rows.append({"concept": "revenue", "period_start": pd.Timestamp("2024-06-30") - pd.Timedelta(days=89), "period_end": pd.Timestamp("2024-06-30"),
                 "value": 143, "filed_date": pd.Timestamp("2024-12-01")})  # 정정: 늦게 접수된 값
    rows.append({"concept": "eps_diluted", "period_start": pd.Timestamp("2023-01-01"), "period_end": pd.Timestamp("2023-12-31"), "value": 5, "filed_date": pd.Timestamp("2024-02-01")})
    rows.append({"concept": "equity", "period_start": None, "period_end": pd.Timestamp("2024-06-30"), "value": 1000, "filed_date": pd.Timestamp("2024-08-01")})
    rows.append({"concept": "shares", "period_start": None, "period_end": pd.Timestamp("2024-06-30"), "value": 100, "filed_date": pd.Timestamp("2024-08-01")})
    f = DT.fundamentals_view(pd.DataFrame(rows), price=50.0)
    last = f["quarters"][-1]
    assert last["end"] == "2024-06-30" and last["revenue"] == 143 and last["revYoY"] == 30.0  # 143/110
    assert f["per"] == 10.0 and f["perBasis"] == "2023 연간 이익 기준" and f["pbr"] == 5.0


def test_build_is_json_safe():
    idx = pd.bdate_range("2023-01-02", periods=300)
    us = pd.DataFrame({"SPY": np.linspace(100, 130, 300), "XLK": np.linspace(50, 80, 300)}, index=idx)
    kr = pd.DataFrame({"KOSPI": np.linspace(2000, 2500, 300), "TEST01": np.r_[np.full(150, np.nan), np.linspace(1, 2, 150)]}, index=idx)
    payload = {"universe": [{"market": "US", "code": "XLK"}, {"market": "KR", "code": "TEST01"}, {"market": "KR", "code": "NONE"}]}
    out = DT.build(payload, us, kr, {"VIXCLS": pd.Series(np.linspace(15, 25, 300), index=idx)}, {})
    assert set(out) >= {"US:XLK", "KR:TEST01", "Q:spx", "Q:korea", "Q:vix"} and "KR:NONE" not in out
    json.dumps(out, allow_nan=False)


def test_fundamentals_q4_from_annual_minus_nine_months():
    T = pd.Timestamp
    rows = [
        {"concept": "revenue", "period_start": T("2023-01-30"), "period_end": T("2023-10-29"), "value": 300, "filed_date": T("2023-11-20")},
        {"concept": "revenue", "period_start": T("2023-01-30"), "period_end": T("2024-01-28"), "value": 420, "filed_date": T("2024-02-21")},
        {"concept": "revenue", "period_start": T("2023-07-31"), "period_end": T("2023-10-29"), "value": 110, "filed_date": T("2023-11-20")},
    ]
    q = DT.fundamentals_view(pd.DataFrame(rows), price=None)["quarters"]
    assert [(x["end"], x["revenue"]) for x in q] == [("2023-10-29", 110), ("2024-01-28", 120)]


def test_per_from_market_cap_and_last_four_quarters():
    T = pd.Timestamp
    rows = [{"concept": "net_income", "period_start": e - pd.Timedelta(days=89), "period_end": e, "value": 25, "filed_date": e + pd.Timedelta(days=40)}
            for e in [T("2024-03-31"), T("2024-06-30"), T("2024-09-30"), T("2024-12-31")]]
    rows.append({"concept": "shares", "period_start": None, "period_end": T("2025-01-10"), "value": 10, "filed_date": T("2025-01-10")})
    f = DT.fundamentals_view(pd.DataFrame(rows), price=100.0)
    assert f["per"] == 10.0 and f["perBasis"] == "최근 4분기 이익 기준"  # 1000 / 100


T = pd.Timestamp


def _ni(end, val, start_gap=89, filed=None):
    e = T(end)
    return {"concept": "net_income", "period_start": e - pd.Timedelta(days=start_gap), "period_end": e, "value": val,
            "filed_date": T(filed) if filed else e + pd.Timedelta(days=40)}


def _shares():
    return {"concept": "shares", "period_start": None, "period_end": T("2025-01-10"), "value": 10, "filed_date": T("2025-01-10")}


def test_same_quarter_end_with_different_start_counts_once():
    ends = ["2024-03-31", "2024-06-30", "2024-09-30", "2024-12-31"]
    rows = [_ni(e, 25) for e in ends]
    rows.append(_ni("2024-12-31", 999, start_gap=90, filed="2025-03-01"))  # 시작일 하루 다름, 접수일 늦음
    rows.append({"concept": "revenue", "period_start": T("2024-10-01"), "period_end": T("2024-12-31"), "value": 100, "filed_date": T("2025-02-01")})
    rows.append({"concept": "revenue", "period_start": T("2024-10-02"), "period_end": T("2024-12-31"), "value": 120, "filed_date": T("2025-03-01")})
    rows.append(_shares())
    f = DT.fundamentals_view(pd.DataFrame(rows), price=100.0)
    q = [x for x in f["quarters"] if x["end"] == "2024-12-31"]
    assert len(q) == 1 and q[0]["revenue"] == 120
    assert q[0]["netIncome"] == 999
    # 접수일 늦은 줄만 쓰므로 합 = 25*3 + 999
    assert f["per"] == round(1000 / 1074, 1)


def test_same_end_same_filed_prefers_reported_over_computed():
    rows = [
        {"concept": "revenue", "period_start": T("2023-01-30"), "period_end": T("2023-10-29"), "value": 300, "filed_date": T("2023-11-20")},
        {"concept": "revenue", "period_start": T("2023-01-30"), "period_end": T("2024-01-28"), "value": 420, "filed_date": T("2024-02-21")},
        # 회사가 직접 보고한 4분기(시작일이 계산 줄과 다름), 접수일은 연간 보고서와 같다
        {"concept": "revenue", "period_start": T("2023-10-31"), "period_end": T("2024-01-28"), "value": 125, "filed_date": T("2024-02-21")},
    ]
    q = DT.fundamentals_view(pd.DataFrame(rows), price=None)["quarters"]
    assert [(x["end"], x["revenue"]) for x in q] == [("2024-01-28", 125)]


def test_per_none_when_last_four_quarters_not_profitable():
    for vals in ([-10, 5, 5, 0], [-10, -10, -10, -10]):
        rows = [_ni(e, v) for e, v in zip(["2024-03-31", "2024-06-30", "2024-09-30", "2024-12-31"], vals)]
        rows.append({"concept": "eps_diluted", "period_start": T("2023-01-01"), "period_end": T("2023-12-31"), "value": 5, "filed_date": T("2024-02-01")})
        rows.append(_shares())
        f = DT.fundamentals_view(pd.DataFrame(rows), price=100.0)
        assert f["per"] is None and f["perBasis"] == "최근 4분기 적자"


def test_per_three_quarters_still_uses_annual_eps():
    rows = [_ni(e, -10) for e in ["2024-06-30", "2024-09-30", "2024-12-31"]]
    rows.append({"concept": "eps_diluted", "period_start": T("2023-01-01"), "period_end": T("2023-12-31"), "value": 5, "filed_date": T("2024-02-01")})
    rows.append(_shares())
    f = DT.fundamentals_view(pd.DataFrame(rows), price=100.0)
    assert f["per"] == 20.0 and f["perBasis"] == "2023 연간 이익 기준"


def _walk(seed, n=400):
    return _s(100 + np.cumsum(np.random.default_rng(seed).normal(0, 1, n)))  # 합성 값


def test_weekly_corr_same_opposite_and_short():
    a = _walk(1)
    assert DT.weekly_corr(a, True, a * 3, True) == 1.0           # 같은 움직임
    assert DT.weekly_corr(a, False, -a, False) == -1.0           # 반대 움직임(차이 기준)
    assert DT.weekly_corr(a, True, _walk(2, 30), True) is None   # 겹치는 주가 모자람


def test_specific_is_per_indicator_and_drops_missing():
    cu = _walk(3)
    macro = {"DTWEXBGS": _walk(4), "INDPRO": _walk(5, 60), "T5YIE": cu * 2}  # 유가 없음, 중국 ETF 없음
    out = DT.specific("copper", cu, False, macro, pd.DataFrame(), pd.DataFrame(), {})
    ids = [x["id"] for x in out]
    assert ids == ["DTWEXBGS", "INDPRO", "T5YIE"] and all(x["why"] for x in out)
    infl = out[2]  # 기대 물가는 금리처럼 차이로 본다
    assert infl["corr"] == 1.0 and infl["m1Kind"] == "diff" and infl["m1"] is not None
    assert DT.specific("copper", cu, False, macro, pd.DataFrame(), pd.DataFrame(), {}) != DT.specific("korea", cu, True, macro, pd.DataFrame(), pd.DataFrame(), {})


def test_specific_quote_and_etf_use_percent_and_skip_self():
    spx, ndx = _walk(6), _walk(7)
    out = DT.specific("ndx", ndx, True, {}, pd.DataFrame({"SOXX": _walk(8)}), pd.DataFrame(), {"ndx": ndx, "spx": spx})
    assert [x["id"] for x in out] == ["SOXX"] and out[0]["m1Kind"] == "pct"
    korea = DT.specific("korea", _walk(9), True, {}, pd.DataFrame(), pd.DataFrame(), {"korea": _walk(9), "ndx": ndx, "usdkrw": spx})
    assert [x["id"] for x in korea] == ["usdkrw", "ndx"]  # 자기 자신 제외, 없는 것은 뺀다


def test_every_specific_entry_is_well_formed():
    from quant.snapshot import QUOTE_DEFS
    ids = {q[0] for q in QUOTE_DEFS}
    assert set(DT.SPECIFIC) == ids  # 지표마다 특화 목록이 있다(구리 포함)
    for qid, rows in DT.SPECIFIC.items():
        assert 3 <= len(rows) <= 5 and len({r[1] for r in rows}) == len(rows)
        for kind, src, name, why in rows:
            assert kind in ("macro", "etf", "quote") and name and why
            assert kind != "quote" or src in ids and src != qid


def _collected():
    from quant.ingest import ecos, universe
    return set(universe.FRED_SERIES) | set(ecos.SERIES) | {"LME_CU"}


def test_macro_series_in_lists_are_all_collected():
    ok = _collected()
    used = {src for rows in DT.SPECIFIC.values() for kind, src, _n, _w in rows if kind == "macro"}
    used |= {src for kind, src, _n in DT.POOL if kind == "macro"}
    used |= {sid for sid, _n, _f in DT.RELATED}
    assert used <= ok, used - ok


def test_ecos_usdkrw_and_cpi_are_not_used():
    every = {src for rows in DT.SPECIFIC.values() for _k, src, _n, _w in rows}
    every |= {src for _k, src, _n in DT.POOL} | {sid for sid, _n, _f in DT.RELATED}
    assert "KR_USDKRW" not in every and "KR_CPI" not in every
    assert "KR_BASE_RATE" not in DT.PRICE_LIKE and "KR_KTB3Y" not in DT.PRICE_LIKE  # 금리는 차이로 본다


def test_korea_shows_ktb3y_as_base_line_in_diff():
    ktb = _s(3.0 + np.cumsum(np.random.default_rng(50).normal(0, 0.02, 400)))  # 합성 금리
    out = DT.specific("korea", _walk(51), True, {"KR_KTB3Y": ktb}, pd.DataFrame(), pd.DataFrame(), {})
    row = next(x for x in out if x["id"] == "KR_KTB3Y")
    assert row["tags"][0] == "정석 지표" and row["m1Kind"] == "diff" and row["m1"] is not None


def test_specific_order_for_usdkrw_and_korea():
    assert [x[1] for x in DT.SPECIFIC["usdkrw"]] == ["DTWEXBGS", "DGS2", "KR_BASE_RATE", "korea", "KR_KTB3Y"]
    assert [x[1] for x in DT.SPECIFIC["korea"]] == ["usdkrw", "SOXX", "ndx", "KR_KTB3Y", "vkospi"]
    assert [x[1] for x in DT.SPECIFIC["kosdaq"]][-1] == "KR_KTB3Y" and len(DT.SPECIFIC["kosdaq"]) == 5


def test_usdkrw_without_ecos_series_drops_those_lines():
    fx = _walk(52)
    out = DT.specific("usdkrw", fx, True, {"DTWEXBGS": _walk(53), "DGS2": _walk(54)}, pd.DataFrame(), pd.DataFrame(), {})
    assert [x["id"] for x in out if x["tags"][0] == "정석 지표"] == ["DTWEXBGS", "DGS2"]


def test_flat_base_rate_gives_no_corr_and_no_error():
    flat = _s([3.5] * 400)  # 합성: 변동 0
    fx = _walk(55)
    c = DT.weekly_corr(fx, True, flat, False)
    assert c is None or np.isfinite(c)
    out = DT.specific("usdkrw", fx, True, {"KR_BASE_RATE": flat}, pd.DataFrame(), pd.DataFrame(), {})
    row = next(x for x in out if x["id"] == "KR_BASE_RATE")
    assert row["m1Kind"] == "diff" and row["m1"] == 0
    json.dumps(out, allow_nan=False)


def test_price_like_macro_uses_percent_and_stale_corr_is_hidden():
    oil = _walk(10)
    out = DT.specific("copper", _walk(11), True, {"DCOILWTICO": oil}, pd.DataFrame(), pd.DataFrame(), {})
    assert out[0]["id"] == "DCOILWTICO" and out[0]["m1Kind"] == "pct"  # 유가는 %로
    a = _walk(12, 400)
    old = pd.Series(a.values[:300], index=a.index[:300])  # 한쪽이 100영업일 전에 끊김
    assert DT.weekly_corr(a, True, old, True, min_n=10) is None


def test_specific_tags_base_recent_and_corr_pick():
    cu = _walk(20)
    macro = {"DTWEXBGS": -cu + 500, "T5YIE": _walk(21), "STLFSI4": cu * 3}  # 달러=구리와 반대, 금융스트레스=같은 움직임(정석 밖)
    out = {x["id"]: x for x in DT.specific("copper", cu, False, macro, pd.DataFrame(), pd.DataFrame(), {})}
    assert out["DTWEXBGS"]["tags"] == ["정석 지표", "요즘 반대로 움직임"] and out["DTWEXBGS"]["corr"] == -1.0
    assert out["T5YIE"]["tags"] == ["정석 지표"]  # 요즘 흐름 문턱을 못 넘으면 정석만
    assert out["STLFSI4"]["tags"] == ["상관으로 고름", "요즘 같이 움직임"] and "상관만으로" in out["STLFSI4"]["why"]  # 정석 밖에서 상관이 가장 높은 하나
    assert [x["tags"][0] for x in out.values()].count("상관으로 고름") == 1  # 상관으로는 하나만 더 뽑는다


def test_corr_pick_skips_weak_and_common_and_used():
    cu = _walk(22)
    macro = {"STLFSI4": _walk(23), "NFCI": cu}  # NFCI는 공통이라 제외, STLFSI4는 상관 약함
    out = DT.specific("copper", cu, False, macro, pd.DataFrame(), pd.DataFrame(), {})
    assert not any(TAG_ in x["tags"] for x in out for TAG_ in ["상관으로 고름"])


def test_corr_pick_skips_same_market_twins_and_duplicate_sources():
    spx = _walk(30)
    ndx = spx * 1.5                                   # 거의 같은 시장
    macro = {"VIXCLS": -spx}                          # 공통 목록과 같은 원천
    qs = {"ndx": ndx, "vix": -spx, "spx": spx}
    out = DT.specific("spx", spx, True, macro, pd.DataFrame(), pd.DataFrame(), qs)
    assert not any("상관으로 고름" in x["tags"] for x in out)  # 나스닥(쌍둥이)·VIX(공통과 같은 데이터)는 뽑지 않는다
    kos = _walk(31)
    out = DT.specific("korea", kos, True, {}, pd.DataFrame({"EWY": kos * 2}), pd.DataFrame(), {"korea": kos})
    assert not any(x["id"] == "EWY" for x in out)       # 한국 ETF는 코스피의 쌍둥이


def test_links_go_only_where_a_screen_exists():
    assert DT.link_for("quote", "usdkrw") == "/indicator/usdkrw" and DT.link_for("quote", "없는지표") is None
    assert DT.link_for("macro", "VIXCLS") == "/indicator/vix" and DT.link_for("macro", "LME_CU") == "/indicator/copper"
    assert DT.link_for("macro", "T10Y3M") is None and DT.link_for("macro", "DFII10") is None  # 화면이 없는 FRED 지표
    assert DT.link_for("etf", "목록밖ETF") is None and DT.link_for("etf", "SOXX") == "/stock/SOXX?m=US" and DT.link_for("etf", "MCHI") == "/stock/MCHI?m=W"
    rel = DT.related({"VIXCLS": _s([20.0] * 40), "T10Y3M": _s([0.5] * 40)})
    assert {r["id"]: r["link"] for r in rel} == {"VIXCLS": "/indicator/vix", "T10Y3M": None}
    sp = DT.specific("copper", _walk(40), False, {"DTWEXBGS": _walk(41)}, pd.DataFrame({"MCHI": _walk(42)}), pd.DataFrame(), {})
    # 달러 지수는 2026-12-13부터 지표 화면이 있다(주요 사건용)
    assert {x["id"]: x["link"] for x in sp} == {"DTWEXBGS": "/indicator/dollar", "MCHI": "/stock/MCHI?m=W"}
    assert DT.link_for("macro", "DGS10") == "/indicator/us10y" and DT.link_for("macro", "DCOILWTICO") == "/indicator/wti"


def test_build_adds_event_candidates_only_for_favorited_stocks():
    # 즐겨찾기한 종목만 주요 사건 후보를 고르고, 묶음 이름은 종목 키 그대로(다음 날 아침 브리프가 찾는다)
    idx = pd.bdate_range("2025-01-02", periods=300)
    jump = np.r_[np.linspace(50, 60, 250), np.full(50, 45.0)]   # 한 번 크게 빠진 가짜 종목
    us = pd.DataFrame({"SPY": np.linspace(100, 130, 300), "XLK": jump, "FAKEB": jump}, index=idx)
    kr = pd.DataFrame({"KOSPI": np.linspace(2000, 2500, 300)}, index=idx)
    payload = {"universe": [{"market": "US", "code": "XLK"}, {"market": "US", "code": "FAKEB"}]}
    out = DT.build(payload, us, kr, {}, {}, {"US:XLK", "KR:NOTHERE"})
    assert out["US:XLK"]["group"] == "US:XLK" and isinstance(out["US:XLK"]["events"], list) and out["US:XLK"]["events"]
    assert "events" not in out["US:FAKEB"] and "group" not in out["US:FAKEB"]
    assert "KR:NOTHERE" not in out
    assert "events" not in DT.build(payload, us, kr, {}, {})["US:XLK"]   # 즐겨찾기 없으면 예전 그대로
    json.dumps(out, allow_nan=False)


# --- 키마다 나누기: 하나가 실패해도 나머지는 만든다. 자기 기준일(asOf) ---

IDX = pd.bdate_range("2025-01-02", periods=300)
STOCKS = [{"market": "US", "code": c} for c in ("TEST01", "TEST02", "TEST03", "NONE")]   # NONE은 표에 없음
ALL_Q = {f"Q:{q[0]}" for q in QUOTE_DEFS}


def _tables():
    us = pd.DataFrame({c: np.linspace(100 + i, 130 + i, 300) for i, c in enumerate(["SPY", "QQQ", "TEST01", "TEST02", "TEST03"])}, index=IDX)
    return us, pd.DataFrame({"KOSPI": np.linspace(2000, 2500, 300)}, index=IDX)


def _fail_on(monkeypatch, name, code, make):
    """DT의 name 함수를 code 종목(첫 값으로 가려냄)에서만 make()로 바꾼다."""
    real, first = getattr(DT, name), _tables()[0][code].iloc[0]
    monkeypatch.setattr(DT, name, lambda s, *a: make() if s.iloc[0] == first else real(s, *a))


def _boom(*_a):
    raise KeyError("US:TEST02 SECRET-TEXT")


def test_build_one_stock_error_keeps_the_rest(monkeypatch):
    _fail_on(monkeypatch, "price_stats", "TEST02", _boom)
    failed = []
    out = DT.build({"universe": STOCKS}, *_tables(), {}, {}, failed=failed)
    assert set(out) == {"US:TEST01", "US:TEST03", "Q:spx", "Q:ndx", "Q:korea"}
    assert failed == [("US:TEST02", "KeyError")]      # 원문 없이 종류 이름만. 표에 없는 종목·지표는 실패가 아니다


def test_build_nan_value_is_a_failed_key(monkeypatch):
    _fail_on(monkeypatch, "price_stats", "TEST02", lambda: {"vol": float("nan")})
    failed = []
    out = DT.build({"universe": STOCKS}, *_tables(), {}, {}, failed=failed)
    assert "US:TEST02" not in out and {"US:TEST01", "US:TEST03", "Q:spx"} <= set(out)
    assert failed == [("US:TEST02", "ValueError")]
    json.dumps(out, allow_nan=False)


def test_build_one_indicator_error_keeps_the_rest(monkeypatch):
    _fail_on(monkeypatch, "level_stats", "QQQ", _boom)
    failed = []
    out = DT.build({"universe": STOCKS}, *_tables(), {}, {}, failed=failed)
    assert set(out) == {"US:TEST01", "US:TEST02", "US:TEST03", "Q:spx", "Q:korea"} and failed == [("Q:ndx", "KeyError")]


def test_build_related_error_fails_every_indicator_only(monkeypatch):
    monkeypatch.setattr(DT, "related", _boom)
    failed = []
    out = DT.build({"universe": STOCKS}, *_tables(), {}, {}, failed=failed)
    assert set(out) == {"US:TEST01", "US:TEST02", "US:TEST03"}
    assert {k for k, _ in failed} == ALL_Q and len(failed) == len(ALL_Q) and {e for _, e in failed} == {"KeyError"}


def test_build_without_failed_list_does_not_raise(monkeypatch):
    _fail_on(monkeypatch, "price_stats", "TEST02", _boom)
    monkeypatch.setattr(DT, "related", _boom)
    assert set(DT.build({"universe": STOCKS}, *_tables(), {}, {})) == {"US:TEST01", "US:TEST03"}


class SaveConn:
    """executemany로 넘어온 줄을 모으는 가짜 연결."""

    def __init__(self):
        self.rows, self.commits = [], 0

    def cursor(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def executemany(self, _sql, rows):
        self.rows += rows

    def commit(self):
        self.commits += 1


@pytest.mark.parametrize("keep", [False, True])
def test_as_of_per_market_and_saved_date_is_day(keep):
    us, kr = _tables()
    kr = kr.assign(TEST01=np.linspace(10, 20, 300)).iloc[:-1]          # 한국은 하루 짧다
    payload = {"universe": [{"market": "US", "code": "TEST01"}, {"market": "KR", "code": "TEST01"}]}
    out = DT.build(payload, us, kr, {}, {})
    want = {"US:TEST01": IDX[-1], "Q:spx": IDX[-1], "KR:TEST01": IDX[-2], "Q:korea": IDX[-2]}
    assert {k: out[k]["asOf"] for k in want} == {k: d.strftime("%Y-%m-%d") for k, d in want.items()}
    conn, day = SaveConn(), IDX[-1].date()
    assert DT.save(conn, out, day, keep_events=keep) == len(out) and conn.commits == 1
    assert {k: d for k, d, _ in conn.rows} == {k: day for k in out}   # date 열은 두 시장 모두 요약 날짜
    assert {k: json.loads(v) for k, _, v in conn.rows} == out


def test_as_of_is_last_day_with_value():
    us, kr = _tables()
    us.loc[IDX[-3]:, "TEST01"] = np.nan
    out = DT.build({"universe": STOCKS}, us, kr, {}, {})
    assert out["US:TEST01"]["asOf"] == IDX[-4].strftime("%Y-%m-%d") == out["US:TEST01"]["chart"][-1][0]
