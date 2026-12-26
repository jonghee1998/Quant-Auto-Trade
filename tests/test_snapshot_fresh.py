"""화면 요약의 기준일과 멈춘 값 — 가짜 연결·합성 값만(인터넷·DB 없음). '지금'은 항상 고정해서 넣는다."""
import json
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from quant import detail as DT
from quant import market as MK
from quant import snapshot as SN
from quant.kr_calendar import kr_sessions
from quant.market_calendar import us_sessions

ROOT = Path(__file__).resolve().parent.parent
US_FUNDS = ["SPY", "QQQ", "EWY", "EWJ", "XLK", "XLE", "XLF"]
US_STOCKS = ["AAPL", "MSFT", "NVDA"]
KR_STOCKS = {"TEST01": "가짜종목A", "TEST02": "가짜종목B"}
KR_ETFS = {"TEST04": "가짜ETF", "069500": "기준ETF"}
KR_INDEX = ["KOSPI", "KOSDAQ", "VKOSPI"]
DAYS = (21, 63, 126)
US_S = us_sessions(date(2025, 1, 2), date(2026, 7, 15))   # 마지막 원소가 '오늘'
KR_S = kr_sessions(date(2025, 1, 2), date(2026, 7, 15))


def us_now(d: date) -> datetime:
    return datetime(d.year, d.month, d.day, 16, tzinfo=timezone.utc)   # 뉴욕 낮, 한국은 다음 날 새벽


def kr_now(d: date) -> datetime:
    return datetime(d.year, d.month, d.day, 3, tzinfo=timezone.utc)    # 한국 낮 12시


def table(days, codes) -> pd.DataFrame:
    """날마다 값이 다른 합성 종가."""
    i = np.arange(len(days))
    return pd.DataFrame({c: 100 * (1.0004 + k * 1e-4) ** i * (1 + 0.004 * np.sin(i * (k + 2) / 3)) for k, c in enumerate(codes)},
                        index=pd.DatetimeIndex(pd.to_datetime(days)))


def us_table(days=None) -> pd.DataFrame:
    return table(days or US_S[:-1], US_FUNDS + US_STOCKS)


def kr_table(days=None) -> pd.DataFrame:
    return table(days or KR_S[:-1], [*KR_STOCKS, *KR_ETFS, *KR_INDEX])


def stop(px: pd.DataFrame, codes, last) -> pd.DataFrame:
    """codes의 값을 last 뒤로 비운다."""
    px = px.copy()
    px.loc[px.index > pd.Timestamp(last), list(codes)] = np.nan
    return px


def hand(px: pd.DataFrame, code: str, ref) -> list:
    """ref까지 자른 그 종목 종가만으로 손으로 계산한 1·3·6개월 수익률."""
    s = px[code].loc[:pd.Timestamp(ref)].dropna()
    return [pytest.approx((s.iloc[-1] / s.iloc[-1 - d] - 1) * 100) for d in DAYS]


def build(us=None, macro=None, kr=None, now=None, **kw) -> dict:
    p = SN.build_payload(us if us is not None else us_table(), macro or {}, [], kr, KR_STOCKS if kr is not None else None,
                         kr_etf_names=KR_ETFS if kr is not None else None, now=now, **kw)
    assert "NaN" not in json.dumps(p, ensure_ascii=False)
    return p


def rets(p, market) -> dict:
    return {u["code"]: u["r"] for u in p["universe"] if u["market"] == market}


def quotes(p) -> dict:
    return {q["id"]: q for q in p["quotes"]}


NONE3 = [None, None, None]


# ---------------------------------------------------------------- market.ref_day · returns_at

def small(n=12, codes=("A1", "A2", "B1", "B2")) -> pd.DataFrame:
    return table([d.date() for d in pd.bdate_range("2026-03-02", periods=n)], codes)


GROUPS = [["A1", "A2"], ["B1", "B2"]]


def test_ref_day_empty_or_dead_is_none():
    assert MK.ref_day(pd.DataFrame(), GROUPS) is None
    px = small()
    assert MK.ref_day(px, [["없는코드"], []]) is None
    assert MK.ref_day(px * np.nan, GROUPS) is None
    assert MK.returns_at(px, None, (3,)).isna().all().all()
    assert MK.returns_at(pd.DataFrame(), pd.Timestamp("2026-03-02"), (3,)).empty


def test_ref_day_needs_half_of_every_group():
    px = small()
    assert MK.ref_day(px, GROUPS) == px.index[-1]
    one = stop(px, ["A1"], px.index[-2])
    assert MK.ref_day(one, GROUPS) == px.index[-1]                      # 둘 중 하나(정확히 절반)면 그날
    both = stop(px, ["A1", "A2"], px.index[-2])
    assert MK.ref_day(both, GROUPS) == px.index[-2]                     # 한 묶음이 통째로 없으면 전날
    dead = px.assign(A1=np.nan, A2=np.nan)
    assert MK.ref_day(dead, GROUPS) == px.index[-1]                     # 살아 있는 열이 없는 묶음은 보지 않는다


def test_ref_day_group_stopped_longer_than_back():
    px = small()
    edge = stop(px, ["A1", "A2"], px.index[-5])
    assert MK.ref_day(edge, GROUPS) == px.index[-5]                     # 마지막 5줄 안
    old = stop(px, ["A1", "A2"], px.index[-6])
    ref = MK.ref_day(old, GROUPS)
    assert ref == px.index[-1]
    assert MK.returns_at(old[["A1", "A2"]], ref, (3, 5)).isna().all().all()
    assert MK.returns_at(old[["B1", "B2"]], ref, (3, 5)).notna().all().all()


def test_ref_day_second_rule_needs_half_of_one_group():
    """한 묶음이 오래 멈추고 마지막 날에 한 종목만 들어옴 → 표의 마지막 날이 아니라 다른 묶음이 들어온 전날."""
    us = us_table()
    prev = us.index[-2]
    us = stop(us, US_STOCKS, us.index[-8])                               # 개별 주식은 7일 멈춤
    us = stop(us, [c for c in US_FUNDS if c != "XLK"], prev)             # 마지막 날에는 XLK만
    assert MK.ref_day(us, SN.US_GROUPS) == MK.latest_group_day(us, SN.US_GROUPS) == prev
    p = build(us)
    s = us["SPY"].loc[:prev]
    assert quotes(p)["spx"]["change"] == pytest.approx((s.iloc[-1] / s.iloc[-2] - 1) * 100)
    assert p["bench"]["US"] == hand(us, "SPY", prev) and rets(p, "US")["XLK"] == hand(us, "XLK", prev)
    assert all(rets(p, "US")[c] == NONE3 for c in US_STOCKS)


def test_ref_day_without_any_half_day_is_last_row():
    codes = ["A1", "A2", "A3"]
    px = small(3, codes)
    for i, c in enumerate(codes):                                        # 날마다 셋 중 하나만 있음
        px.loc[px.index != px.index[i], c] = np.nan
    assert MK.ref_day(px, [codes]) == px.index[-1]


def test_returns_at_skips_missing_day_and_keeps_others():
    px = small()
    ref = px.index[-1]
    hole = px.copy()
    hole.iloc[-3] = np.nan                                               # 묶음 전체가 빠진 날
    got = MK.returns_at(hole, ref, (3,))[3]
    left = hole.dropna()
    for c in px:
        assert got[c] == pytest.approx((left[c].iloc[-1] / left[c].iloc[-4] - 1) * 100)
    one = px.copy()
    one.loc[px.index[-4], "A1"] = np.nan                                 # 한 종목만 비교할 날이 빠짐
    got = MK.returns_at(one, ref, (3,))[3]
    assert np.isnan(got["A1"]) and got[["A2", "B1", "B2"]].notna().all()
    assert MK.returns_at(px, px.index[-2], (3,))[3]["A1"] == pytest.approx((px["A1"].iloc[-2] / px["A1"].iloc[-5] - 1) * 100)


# ---------------------------------------------------------------- 기준일

def test_kr_index_one_day_ahead():
    kr = kr_table()
    prev, last = kr.index[-2], kr.index[-1]
    kr = stop(kr, [*KR_STOCKS, *KR_ETFS], prev)
    p = build(kr=kr, now=kr_now(KR_S[-1]))
    r = rets(p, "KR")
    assert set(r) == {*KR_STOCKS, *KR_ETFS}
    for c in r:
        assert r[c] == hand(kr, c, prev)
    assert p["bench"]["KR"] == hand(kr, "KOSPI", prev)
    q = quotes(p)["korea"]
    assert q["change"] == pytest.approx((kr["KOSPI"].iloc[-1] / kr["KOSPI"].iloc[-2] - 1) * 100)
    assert q["value"] == pytest.approx(kr.at[last, "KOSPI"])


def test_kr_index_behind_ref_day_waits():
    kr = kr_table()
    kr = stop(kr, ["KOSPI"], kr.index[-2])
    q = quotes(build(kr=kr))                                             # now 없이도 기준일 비교는 한다
    assert q["korea"]["change"] is None and str(kr.index[-2].date()) in q["korea"]["note"]
    assert q["kosdaq"]["change"] is not None


@pytest.mark.parametrize("late", [["XLK", "XLE", "XLF"], ["SPY", "EWY", "EWJ"], US_STOCKS], ids=["업종", "나라", "개별 주식"])
def test_each_us_group_one_day_late_keeps_previous_day(late):
    us = us_table()
    prev = us.index[-2]
    us = stop(us, late, prev)
    assert MK.ref_day(us, SN.US_GROUPS) == prev
    p = build(us)
    r = {**rets(p, "US"), **rets(p, "W")}
    assert r == {c: hand(us, c, prev) for c in r} and set(late) <= set(r)
    assert p["breadth"] == {"above": 3, "total": 3} and quotes(p)["spx"]["change"] is not None


@pytest.mark.parametrize("back", [10, 22])
@pytest.mark.parametrize("hole", [list(KR_ETFS), list(KR_STOCKS)], ids=["ETF", "주식"])
def test_day_missing_from_one_group_is_not_counted_for_it(hole, back):
    """한 묶음만 중간 하루가 통째로 빔(다른 묶음·지수는 있음) → 그 묶음은 그 날을 세지 않는다."""
    full = kr_table()
    kr = full.copy()
    kr.loc[kr.index[-back], hole] = np.nan
    r = rets(build(kr=kr), "KR")
    assert r == {c: hand(kr, c, kr.index[-1]) for c in [*KR_ETFS, *KR_STOCKS]}   # hand는 빈 날을 빼고 센다
    assert all(r[c][0] != hand(full, c, kr.index[-1])[0] for c in hole)          # 그 날을 셌을 때와 값이 다르다


def test_kr_bench_choice():
    kr = kr_table()
    ref = kr.index[-1]
    assert build(kr=kr)["bench"]["KR"] == hand(kr, "KOSPI", ref)
    late = stop(kr, ["KOSPI"], kr.index[-2])                             # 기준일에 KOSPI가 없음
    assert build(kr=late)["bench"]["KR"] == hand(kr, "069500", ref)
    short = kr.copy()
    short.loc[short.index[:-126], "KOSPI"] = np.nan                      # 126개뿐
    assert build(kr=short)["bench"]["KR"] == hand(kr, "069500", ref)
    enough = kr.copy()
    enough.loc[enough.index[:-127], "KOSPI"] = np.nan                    # 127개
    assert build(kr=enough)["bench"]["KR"] == hand(kr, "KOSPI", ref)
    none = stop(late, ["069500"], kr.index[-2])
    p = build(kr=none)
    assert p["bench"]["KR"] == NONE3 and rets(p, "KR")["TEST04"] == hand(kr, "TEST04", ref)


def test_spy_missing_on_ref_day():
    us = us_table()
    us = stop(us, ["SPY"], us.index[-2])
    p = build(us)
    q = quotes(p)
    assert q["spx"]["change"] is None and q["ndx"]["change"] is not None
    assert p["signals"]["items"][0]["good"] is None and p["trendLight"] == {"state": None, "gapPct": None}
    assert p["bench"]["US"] == NONE3 and p["bench"]["W"] == NONE3
    assert rets(p, "US")["AAPL"] == hand(us, "AAPL", us.index[-1])


# ---------------------------------------------------------------- 한 묶음만 멈춤(3일 / 4·5일)

def test_one_group_stopped_three_sessions():
    us, kr = us_table(), kr_table()
    du, dk = US_S[-5], KR_S[-5]                                          # 오늘과 사이에 거래일 3일
    us, kr = stop(us, US_STOCKS, du), stop(kr, KR_STOCKS, dk)
    p = build(us, kr=kr, now=us_now(US_S[-1]))
    r = {**rets(p, "US"), **rets(p, "W")}
    for c in [*US_STOCKS, "XLK", "SPY", "EWJ"]:
        assert r[c] == hand(us, c, du)
    assert p["bench"]["US"] == hand(us, "SPY", du)
    s = us["SPY"].loc[:pd.Timestamp(du)]
    assert quotes(p)["spx"]["change"] == pytest.approx((s.iloc[-1] / s.iloc[-2] - 1) * 100)
    assert quotes(p)["spx"]["value"] == pytest.approx(s.iloc[-1])
    assert p["signals"]["items"][0]["good"] is True
    assert p["trendLight"]["gapPct"] == pytest.approx((s.iloc[-1] / s.iloc[-200:].mean() - 1) * 100)
    p = build(us, kr=kr, now=kr_now(KR_S[-1]))
    k = rets(p, "KR")
    for c in [*KR_STOCKS, *KR_ETFS]:
        assert k[c] == hand(kr, c, dk)
    assert p["bench"]["KR"] == hand(kr, "KOSPI", dk)


def test_signals_do_not_see_values_after_ref_day():
    """개별 주식만 3일 멈춰 기준일이 D인 표에서, D 뒤 SPY·업종이 급락해도 추세·폭·신호는 D까지의 값이다."""
    d = pd.Timestamp(US_S[-5])
    us = stop(us_table(), US_STOCKS, d)
    us.loc[us.index > d, US_FUNDS] *= 0.5
    p = build(us, now=us_now(US_S[-1]))
    spy = us["SPY"].loc[:d]
    gap = (spy.iloc[-1] / spy.iloc[-200:].mean() - 1) * 100
    cut = us.loc[:d, ["XLK", "XLE", "XLF"]]
    above = int((cut.iloc[-1] >= cut.iloc[-200:].mean()).sum())
    after = us["SPY"]
    assert gap > 0 and above == 3 and after.iloc[-1] < after.iloc[-200:].mean()   # D까지와 D 뒤의 답이 다른 자료
    trend, wide, _ = p["signals"]["items"]
    assert trend["good"] is True and f"{gap:.1f}% 위" in trend["text"]
    assert p["trendLight"] == {"state": "green", "gapPct": pytest.approx(gap)}
    assert wide["good"] is True and wide["text"].startswith(f"업종 3개 중 {above}개가")
    assert p["breadth"] == {"above": above, "total": 3}


@pytest.mark.parametrize("n", [4, 5])
def test_one_group_stopped_four_or_five_sessions(n):
    us, kr = us_table(), kr_table()
    us, kr = stop(us, US_STOCKS, US_S[-2 - n]), stop(kr, KR_STOCKS, KR_S[-2 - n])
    p = build(us, kr=kr, now=us_now(US_S[-1]))
    last = us.index[-1]
    r = {**rets(p, "US"), **rets(p, "W")}
    for c in ["XLK", "XLF", "SPY", "EWJ"]:
        assert r[c] == hand(us, c, last)
    for c in US_STOCKS:
        assert r[c] == NONE3
    assert p["bench"]["US"] == hand(us, "SPY", last)
    assert quotes(p)["spx"]["change"] is not None and p["signals"]["items"][0]["good"] is True
    p = build(us, kr=kr, now=kr_now(KR_S[-1]))
    k = rets(p, "KR")
    for c in KR_ETFS:
        assert k[c] == hand(kr, c, kr.index[-1])
    for c in KR_STOCKS:
        assert k[c] == NONE3
    assert p["bench"]["KR"] == hand(kr, "KOSPI", kr.index[-1])


def test_kr_items_stopped_but_index_fresh():
    kr = kr_table()
    both = [*KR_STOCKS, *KR_ETFS]
    p = build(kr=stop(kr, both, KR_S[-6]), now=kr_now(KR_S[-1]))         # 4일
    assert set(rets(p, "KR")) == set(both) and all(v == NONE3 for v in rets(p, "KR").values())
    assert p["bench"]["KR"] == NONE3
    assert quotes(p)["korea"]["change"] is not None
    p = build(kr=stop(kr, both, KR_S[-5]), now=kr_now(KR_S[-1]))         # 3일
    assert rets(p, "KR") == {c: hand(kr, c, KR_S[-5]) for c in both}
    assert p["bench"]["KR"] == hand(kr, "KOSPI", KR_S[-5])


# ---------------------------------------------------------------- 시장 전체 멈춤

RISK_NOW = us_now(US_S[-1])


def risk_macro(end=None, vix=15.0, vxv=18.0, hy=3.0) -> dict:
    idx = pd.date_range(end=pd.Timestamp(end or US_S[-1]), periods=60, freq="D")
    return {"VIXCLS": pd.Series(vix, index=idx), "VXVCLS": pd.Series(vxv, index=idx), "BAMLH0A0HYM2": pd.Series(hy, index=idx)}


def test_us_market_stopped():
    kr = kr_table()
    p = build(us_table(US_S[:-5]), risk_macro(), kr, now=RISK_NOW)       # 4일
    trend, wide, _ = p["signals"]["items"]
    q = quotes(p)
    assert q["spx"]["change"] is None and q["spx"]["value"] is not None and q["ndx"]["change"] is None
    assert trend["good"] is None and trend["text"] == "데이터 부족"
    assert "상승 중" not in trend["text"] and "하락 쪽" not in trend["text"]
    assert p["trendLight"] == {"state": None, "gapPct": None}
    assert p["breadth"] == {"above": 0, "total": 0}
    assert wide["good"] is None and "업종 0개 중" not in wide["text"] and wide["text"] == "데이터 부족"
    r = {**rets(p, "US"), **rets(p, "W")}
    assert len(r) == 9 and all(v == NONE3 for v in r.values())
    assert p["bench"]["US"] == NONE3 and p["bench"]["W"] == NONE3
    assert "미국은" not in p["summary"] and "한국은" in p["summary"]
    ok = build(us_table(US_S[:-4]), risk_macro(), kr, now=RISK_NOW)      # 3일
    assert quotes(ok)["spx"]["change"] is not None and "미국은" in ok["summary"]
    assert ok["trendLight"]["state"] == "green" and ok["breadth"]["total"] == 3
    assert ok["bench"]["US"] == hand(us_table(), "SPY", US_S[-5])
    # now가 없으면 나이를 보지 않는다
    assert quotes(build(us_table(US_S[:-5])))["spx"]["change"] is not None


def test_us_market_stopped_ewy_substitute_waits():
    p = build(us_table(US_S[:-5]), now=RISK_NOW)                         # 한국 지수가 없어 EWY로 대신
    q = quotes(p)["korea"]
    assert "EWY" in q["name"] and q["value"] is not None and q["change"] is None
    assert "한국은" not in p["summary"]


@pytest.mark.parametrize("vix,good", [(15.0, True), (25.0, False)])
def test_us_stopped_keeps_risk_signal(vix, good):
    p = build(us_table(US_S[:-5]), risk_macro(vix=vix), now=RISK_NOW)
    assert [i["good"] for i in p["signals"]["items"]] == [None, None, good]
    assert p["signals"]["state"] is None


def test_kr_stop_across_chuseok():
    days = kr_sessions(date(2025, 6, 2), date(2026, 9, 21))              # 뒤 거래일: 9/22 9/23 (9/24·25 추석) 9/28 9/29
    kr = kr_table(days)
    ok = build(kr=kr, now=kr_now(date(2026, 9, 29)))
    assert rets(ok, "KR")["TEST01"] == hand(kr, "TEST01", days[-1]) and ok["bench"]["KR"] != NONE3
    assert quotes(ok)["korea"]["change"] is not None
    p = build(kr=kr, now=kr_now(date(2026, 9, 30)))
    assert all(v == NONE3 for v in rets(p, "KR").values()) and p["bench"]["KR"] == NONE3
    assert all(quotes(p)[i]["change"] is None and quotes(p)[i]["value"] is not None for i in ("korea", "kosdaq", "vkospi"))


def test_kr_stop_outside_calendar_uses_weekdays():
    days = [d.date() for d in pd.bdate_range(end="2028-03-06", periods=300)]   # 월요일. 한국 달력(2027까지) 밖
    kr = kr_table(days)
    ok = build(kr=kr, now=kr_now(date(2028, 3, 10)))                     # 사이 평일: 화·수·목 3일
    assert rets(ok, "KR")["TEST01"] == hand(kr, "TEST01", days[-1]) and quotes(ok)["korea"]["change"] is not None
    p = build(kr=kr, now=kr_now(date(2028, 3, 11)))                      # 토요일: 화·수·목·금 4일
    assert all(v == NONE3 for v in rets(p, "KR").values()) and p["bench"]["KR"] == NONE3
    assert quotes(p)["korea"]["change"] is None


def test_sessions_between_uses_local_today():
    now = datetime(2026, 7, 14, 20, tzinfo=timezone.utc)                 # 뉴욕 7/14, 서울 7/15
    assert SN.sessions_between(date(2026, 7, 13), "US", now) == 0
    assert SN.sessions_between(date(2026, 7, 13), "KR", now) == 1
    assert SN.sessions_between(date(2026, 7, 15), "US", now) == 0        # 오늘보다 뒤여도 음수가 되지 않는다


# ---------------------------------------------------------------- 지표(macro) 새 값 대기

def spaced(last: date, step: int, n: int, base=100.0) -> pd.Series:
    idx = [last - timedelta(days=step * i) for i in range(n)][::-1]
    return pd.Series(base + np.arange(n) * 0.5, index=pd.to_datetime(idx))


TODAY = date(2026, 7, 15)


@pytest.mark.parametrize("step,age,n,stale", [(1, 14, 390, False), (1, 15, 390, True), (7, 21, 60, False), (7, 22, 60, True), (1, 0, 1, True)])
def test_stale_macro_limits(step, age, n, stale):
    s = spaced(TODAY - timedelta(days=age), step, n)
    macro = {"DCOILWTICO": s, "VIXCLS": s, "DEXKOUS": s}
    fresh = quotes(build(macro=macro))                                   # now 없음 → 나이를 보지 않는다
    assert "새 값" not in fresh["wti"]["note"]
    q = quotes(build(macro=macro, now=kr_now(TODAY)))
    for i in ("wti", "vix", "usdkrw"):
        assert q[i]["value"] == s.iloc[-1]
        if stale:
            assert [q[i][k] for k in ("change", "dailyStd", "m1", "y1")] == [None] * 4 and "changeText" not in q[i]
            assert q[i]["note"] == f"새 값을 기다리는 중 · 마지막 {s.index[-1].date()}"
        else:
            assert q[i] == fresh[i]
    assert q["wti"]["unit"] == "달러" and q["wti"]["searchOnly"] is True and q["usdkrw"]["unit"] == "원"


def test_macro_stale_rounding_window_future():
    def ref(*ages):
        return pd.Series(1.0, index=pd.to_datetime([TODAY - timedelta(days=a) for a in sorted(ages, reverse=True)]))
    # 간격 6·7 → 중앙값 6.5 → 7(반올림) → 한도 21. 짝수 반올림(6)이면 18
    assert SN.macro_stale(ref(21, 27, 34), TODAY) is False
    assert SN.macro_stale(ref(22, 28, 35), TODAY) is True
    # 400일 창: 400일 전 점까지만 간격에 쓴다
    assert SN.macro_stale(ref(200, 400), TODAY) is False                 # 간격 200 → 한도 600
    assert SN.macro_stale(ref(200, 401), TODAY) is True                  # 창 안 점 1개 → 간격 모름
    # 오늘 뒤 기준일은 보지 않는다
    s = spaced(TODAY - timedelta(days=20), 1, 100)
    s[pd.Timestamp(TODAY + timedelta(days=1))] = 999.0
    assert SN.macro_stale(s, TODAY) is True
    q = quotes(build(macro={"DCOILWTICO": s}, now=kr_now(TODAY)))["wti"]
    assert q["value"] != 999.0 and str(TODAY - timedelta(days=20)) in q["note"]
    assert SN.macro_stale(pd.Series(dtype=float), TODAY) is True


def test_fresh_numbers_match_ts():
    ts = (ROOT / "lib" / "macroFresh.ts").read_text(encoding="utf-8")
    for name in ("FRESH_MIN_LIMIT_DAYS", "FRESH_GAP_MULT", "FRESH_WINDOW_DAYS"):
        m = re.search(rf"export const {name} = (\d+);", ts)
        assert m and int(m.group(1)) == getattr(SN, name)


# ---------------------------------------------------------------- 신호·문장

def test_risk_six_cases():
    m = risk_macro()
    bad_vix = risk_macro(vix=25.0)
    rising = pd.Series(np.linspace(3, 5, 60), index=m["VIXCLS"].index)
    hy, vix = "BAMLH0A0HYM2", ("VIXCLS", "VXVCLS")

    def risk(macro):
        return SN.signals(pd.DataFrame(), macro)["items"][2]
    r = risk(m)
    assert r["good"] is True and "자료 없음" not in r["text"]
    r = risk({k: bad_vix[k] for k in vix})
    assert r["good"] is False and r["text"].endswith("회사채 자료 없음")
    r = risk({hy: rising})
    assert r["good"] is False and "VIX 자료 없음" in r["text"]
    r = risk({k: m[k] for k in vix})
    assert r["good"] is None and "회사채 자료 없음" in r["text"] and "낮음" in r["text"]
    r = risk({hy: m[hy]})
    assert r["good"] is None and "VIX 자료 없음" in r["text"]
    r = risk({})
    assert r["good"] is None and r["text"] == "데이터 부족"
    assert risk({**m, hy: rising})["good"] is False and risk(bad_vix)["good"] is False
    # 멈춘 계열은 모름으로 센다(오래된 '좋음'으로 True가 되지 않는다)
    old = {**m, hy: risk_macro(US_S[-1] - timedelta(days=30))[hy]}
    assert build(macro=old, now=RISK_NOW)["signals"]["items"][2]["good"] is None
    assert build(macro=old)["signals"]["items"][2]["good"] is True


def test_risk_same_day_compare():
    m = risk_macro()
    vix, vxv = m["VIXCLS"].copy(), m["VXVCLS"].copy()
    vix.iloc[-1] = 30.0                                                  # 마지막 날 VIX만 튐, VXV는 아직 안 들어옴
    r = SN.signals(pd.DataFrame(), {**m, "VIXCLS": vix, "VXVCLS": vxv.iloc[:-1]})["items"][2]
    assert r["good"] is True
    vxv.iloc[-1] = 10.0                                                  # 반대로 VIX가 하루 늦음
    assert SN.signals(pd.DataFrame(), {**m, "VIXCLS": m["VIXCLS"].iloc[:-1], "VXVCLS": vxv})["items"][2]["good"] is True
    assert SN.signals(pd.DataFrame(), {**m, "VIXCLS": vix, "VXVCLS": m["VXVCLS"]})["items"][2]["good"] is False
    r = SN.signals(pd.DataFrame(), {**m, "VIXCLS": vix.iloc[:20], "VXVCLS": vxv.iloc[30:]})["items"][2]   # 같은 날이 없음
    assert r["good"] is None and "VIX 자료 없음" in r["text"]


def test_summary_words_and_stale_vix():
    def line(c, **kw):
        return SN.summary_line([{"id": "spx", "change": c, "dailyStd": 1.0}, {"id": "korea", "change": c, "dailyStd": 1.0}], **kw)
    assert line(0.0) == line(-0.04) == "미국은 거의 그대로였고, 한국은 거의 그대로였어요."
    assert line(0.3) == "미국은 조금 올랐고, 한국은 조금 올랐어요." and "조금 내렸" in line(-0.06) and "크게 내렸" in line(-2.0)
    old = spaced(TODAY - timedelta(days=30), 1, 100) * 0 + 35.0
    p = build(macro={"VIXCLS": old}, now=kr_now(TODAY))
    assert quotes(p)["vix"]["value"] == 35.0 and "공포" not in p["summary"] and "VIX" not in p["summary"]
    assert "공포" in build(macro={"VIXCLS": old})["summary"]


# ---------------------------------------------------------------- run: 저장 날짜·경고

class InFailedSqlTransaction(Exception):
    pass


class Cur:
    def __init__(self, conn):
        self.conn, self.out = conn, []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=()):
        c = self.conn
        if c.broken:
            raise InFailedSqlTransaction("FAKE-SECRET 앞 문장이 실패함")
        self.out = []
        if "max(date) from daily_brief" in sql:
            if c.read_error:
                c.broken = not c.rollback_error
                raise c.read_error("FAKE-SECRET 원문")
            self.out = [(c.latest,)]
        elif "insert into daily_brief" in sql:
            if c.save_error:
                raise c.save_error("FAKE-SECRET 저장 실패")
            c.saved.append((params[0], json.loads(params[2])))

    def executemany(self, sql, rows):
        self.conn.details += len(rows)

    def fetchall(self):
        return self.out

    def fetchone(self):
        return self.out[0] if self.out else None


class Conn:
    """읽기 실패 뒤 rollback 전까지 다음 문장을 거부하는 psycopg 흉내."""

    def __init__(self, latest=None, read_error=None, rollback_error=None, save_error=None):
        self.latest, self.read_error, self.rollback_error, self.save_error = latest, read_error, rollback_error, save_error
        self.broken, self.saved, self.details, self.rollbacks = False, [], 0, 0

    def cursor(self):
        return Cur(self)

    def commit(self):
        pass

    def rollback(self):
        self.rollbacks += 1
        if self.rollback_error:
            raise self.rollback_error("FAKE-SECRET 되돌리기 실패")
        self.broken = False


FULL_MACRO = {src: spaced(US_S[-2], 1, 390) for _q, _n, kind, src in SN.QUOTE_DEFS if kind == "macro"} | risk_macro(US_S[-2])


@pytest.fixture
def go(monkeypatch):
    def _go(conn, us=None, macro=FULL_MACRO, kr=None, now=RISK_NOW):
        kr = kr if kr is not None else kr_table()
        monkeypatch.setattr(SN, "load_from_db", lambda c: (us if us is not None else us_table(), macro, []))
        monkeypatch.setattr(SN, "load_kr_picked", lambda c: (kr, KR_STOCKS, KR_ETFS, {"stock": 2, "etf": 2}))
        lines: list[str] = []
        code = SN.run(conn, now=now, out=lines.append)
        assert "FAKE-SECRET" not in "\n".join(lines)
        return code, lines
    return _go


def warns(lines, title) -> list[str]:
    return [x for x in lines if x.startswith(f"::warning title={title}::")]


def test_one_new_us_ticker_keeps_previous_day(go):
    us = us_table()
    prev = us.index[-2]
    us = stop(us, [c for c in us if c != "AAPL"], prev)
    conn = Conn()
    code, lines = go(conn, us)
    [(day, payload)] = conn.saved
    assert code == 0 and day == prev.date() and payload["asOf"] == str(prev.date())
    assert rets(payload, "US")["AAPL"] == hand(us, "AAPL", prev)     # 새 날짜 값은 쓰지 않는다
    assert f"화면 기준일: 미국 {prev.date()}, 한국 {KR_S[-2]}" in lines


def test_half_new_us_tickers_moves_ref_day(go):
    us = us_table()
    last = us.index[-1]
    us = stop(us, ["MSFT"], us.index[-2])                                # 묶음마다 절반 이상은 새 날짜
    conn = Conn()
    go(conn, us)
    [(day, payload)] = conn.saved
    r = {**rets(payload, "US"), **rets(payload, "W")}
    assert day == last.date() and payload["asOf"] == str(last.date())
    assert r.pop("MSFT") == NONE3
    assert r == {c: hand(us, c, last) for c in r}


def test_run_skips_when_no_us_prices(go):
    for us in (pd.DataFrame(), us_table() * np.nan):
        conn = Conn()
        assert go(conn, us) == (0, ["시세가 아직 없음 → 건너뜀"])
        assert conn.saved == []


def test_run_uses_current_time_when_now_is_none(go):
    conn = Conn()
    go(conn, now=None)                                                   # 2026-07 자료는 실제 '지금' 기준으로 이미 멈춰 있다
    [(_day, payload)] = conn.saved
    assert quotes(payload)["spx"]["change"] is None and quotes(payload)["wti"]["change"] is None


def test_run_waiting_warning_one_line(go):
    conn = Conn()
    _, lines = go(conn)
    assert warns(lines, "새 값 대기") == []
    old = {k: v for k, v in FULL_MACRO.items() if k != "LME_CU"}
    last = US_S[-1] - timedelta(days=40)
    old |= {"DCOILWTICO": spaced(last, 1, 300), "VXVCLS": risk_macro(last)["VXVCLS"]}
    conn = Conn()
    _, lines = go(conn, macro=old)
    [w] = warns(lines, "새 값 대기")
    items = w.split("::")[2].split(", ")
    assert items == ["copper(값 없음)", f"wti {last}", f"VXVCLS {last}"]
    copper = quotes(conn.saved[0][1])["copper"]
    assert [copper[k] for k in ("value", "change", "dailyStd", "m1", "y1")] == [None] * 5 and "새 값" not in copper["note"]
    gone = {k: v for k, v in FULL_MACRO.items() if k not in ("BAMLH0A0HYM2", "VIXCLS")}
    [w] = warns(go(Conn(), macro=gone)[1], "새 값 대기")
    assert w.split("::")[2] == "vix(값 없음), VIXCLS(값 없음), BAMLH0A0HYM2(값 없음)"


def test_run_waiting_warning_ewy_substitute(go):
    kr = kr_table().drop(columns=["KOSPI"])
    _, lines = go(Conn(), kr=kr)
    assert warns(lines, "새 값 대기") == []
    us = us_table()
    us = stop(us, ["EWY"], us.index[-2])
    [w] = warns(go(Conn(), us, kr=kr)[1], "새 값 대기")
    assert "korea(값 없음)" not in w and w.split("::")[2] == f"korea(EWY) {us.index[-2].date()}"
    [w] = warns(go(Conn(), us.drop(columns=["EWY"]), kr=kr)[1], "새 값 대기")
    assert w.split("::")[2] == "korea(값 없음)"                          # 대신 보일 값도 없으면 값 없음


@pytest.mark.parametrize("delta,n", [(1, 1), (0, 0), (-1, 0), (None, 0)])
def test_run_ref_day_going_back_warns_but_saves(go, delta, n):
    day = US_S[-2]
    latest = None if delta is None else day + timedelta(days=delta)
    conn = Conn(latest=latest)
    code, lines = go(conn)
    got = warns(lines, "기준일 뒤로 감")
    assert len(got) == n and warns(lines, "기준일 비교 못함") == []
    if n:
        assert got == [f"::warning title=기준일 뒤로 감::저장된 최신 {latest}, 새 기준일 {day}"]
    assert code == 0 and [d for d, _ in conn.saved] == [day]


def test_run_latest_read_failure_rolls_back_and_saves(go):
    conn = Conn(read_error=TimeoutError)
    code, lines = go(conn)
    assert warns(lines, "기준일 비교 못함") == ["::warning title=기준일 비교 못함::TimeoutError"]
    assert code == 0 and conn.rollbacks == 1 and len(conn.saved) == 1


def test_run_rollback_failure_is_swallowed(go, monkeypatch):
    conn = Conn(read_error=TimeoutError, rollback_error=OSError)
    code, lines = go(conn)
    assert code == 0 and len(conn.saved) == 1 and len(warns(lines, "기준일 비교 못함")) == 1

    def boom(*a):
        raise RuntimeError("FAKE-SECRET 합성 실패")
    monkeypatch.setattr(DT, "load_inputs", boom)                          # 상세까지 실패해도 홈 요약 저장 뒤라 0
    conn = Conn(rollback_error=OSError)
    code, lines = go(conn)
    assert code == 0 and len(conn.saved) == 1 and lines[-1] == "상세 실패: RuntimeError"


def test_run_save_failure_is_not_swallowed(go):
    with pytest.raises(OSError):
        go(Conn(save_error=OSError))
