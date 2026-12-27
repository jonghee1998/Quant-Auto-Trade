"""통합 판(Fable 설계 #701) 1단계: 한국 ETF·주식 읽기(kr.py)·원화 기준 특성·결정일 자격표(feats.py).
합성 시세·가짜 종목·가짜 저장소만 — 인터넷·DB 없음. 종목 코드·이름은 모두 가짜 값."""
import json

import numpy as np
import pandas as pd
import pytest

from quant.lab.track import feats as FE
from quant.lab.track import kr as KR
from quant.lab.track import rules as R

SPX = FE.SPX


class FS:
    """가짜 저장소: 파일 이름 → 표·json."""

    def __init__(self, frames=None, jsons=None, raise_get=False, raise_json=False):
        self.frames, self.jsons, self.raise_get, self.raise_json = frames or {}, jsons or {}, raise_get, raise_json

    def get_frame(self, key):
        if self.raise_get:
            raise RuntimeError("읽기 실패(가짜)")
        return self.frames.get(key)

    def get_json(self, key, default=None):
        if self.raise_json:
            raise ValueError("읽기 실패(가짜)")
        return self.jsons.get(key, default)


# ---------------------------------------------------------------- 합성 한국 ETF

ETF_DAYS = pd.bdate_range("2012-01-02", "2014-12-31")
ETF_COLS = ["date", "code", "name", "close", "nav", "ret", "net_assets", "index_name", "index_close", "value", "shares", "volume"]
# 코드: (이름, 기초지수, 거래대금 규칙, 상장일)
ETF_SPEC = {
    "069500": ("가짜대표200", "코스피 200", lambda d: 1e9, None),
    "900001": ("가짜ETF1", "가짜지수1", lambda d: 3e8, None),                      # 같은 지수 1위
    "900002": ("가짜ETF2", "가짜지수1", lambda d: 1e8, None),                      # 같은 지수 2위 → 탈락
    "900003": ("가짜ETF3", "가짜지수3", lambda d: 1e7, None),                      # 거래대금 모자람
    "900004": ("가짜ETF4", "가짜지수4", lambda d: 2e8, "2013-06-03"),              # 2013-12 에는 상장 1년 미만
    "900005": ("가짜ETF 레버리지", "가짜지수5", lambda d: 2e8, None),
    "900006": ("가짜ETF 인버스", "가짜지수6", lambda d: 2e8, None),
    "900007": ("가짜ETF7", "S&P500 가짜", lambda d: 2e8, None),                    # 해외지수
    "900008": ("가짜ETF8", "가짜지수8", lambda d: 1e7 if d < pd.Timestamp("2013-07-01") else 2e8, None),   # 값이 늘어난 뒤에야 통과
    "900009": ("가짜ETF9", "", lambda d: 1e8, None),                              # 기초지수 빈 글자 → 혼자 한 묶음
    "900010": ("가짜ETF10", "  ", lambda d: 1e8, None),                           # 공백만 → 혼자 한 묶음
    "900011": ("가짜ETF11", "가짜지수11", lambda d: 5e7, "2013-01-02"),            # 거래대금 정확히 5천만, 상장 정확히 1년이 되는 날 2014-01-02
}


def etf_long(tweak=None, days=ETF_DAYS):
    rows = []
    for i, d in enumerate(days):
        for code, (name, ix, val, listed) in ETF_SPEC.items():
            if listed and d < pd.Timestamp(listed):
                continue
            c = 100.0 + 0.1 * i + (int(code) % 7)
            rows.append((d, code, name, c, c, np.nan, 1e10, ix, 1000.0 + i, val(d), 1e6, 1e4))
    df = pd.DataFrame(rows, columns=ETF_COLS)
    return tweak(df) if tweak else df


def etf_store(df, extra_year_keys=()):
    frames, man = {}, {}
    for y, g in df.groupby(df["date"].dt.year):
        frames[f"kr/etf_all/{y}.parquet"] = g.reset_index(drop=True)
        man[f"{y}-01-02"] = 1
    for k in extra_year_keys:
        man[k] = 1
    return FS(frames, {"kr/etf_all/manifest.json": man})


# ---------------------------------------------------------------- 합성 한국 주식

PX_DAYS = pd.bdate_range("2012-01-02", "2013-12-31")
PX_COLS = ["date", "code", "name", "market", "ret", "close", "value", "mcap", "volume", "high", "low"]
STOCKS = {  # 코드: (이름, 시총, 마지막 줄 날짜, 거래정지 시작일)
    "900100": ("가짜종목A", 500.0, None, None),
    "900110": ("가짜종목B", 400.0, None, None),
    "900120": ("가짜종목C", 300.0, None, None),
    "900130": ("가짜종목D", 200.0, "2012-12-31", None),                           # 상장폐지: 2012-12-31 뒤로 줄 없음
    "900140": ("가짜종목E", 100.0, None, None),
    "900150": ("가짜종목F", 450.0, None, "2013-06-03"),                           # 거래정지(거래량 0)
    "900155": ("가짜우선주", 1000.0, None, None),                                 # 코드 끝자리 5 = 우선주 → 보통주만
}


def px_long(tweak=None):
    rng = np.random.default_rng(5)
    rows = []
    for i, d in enumerate(PX_DAYS):
        for code, (name, mc, last, halt) in STOCKS.items():
            if last and d > pd.Timestamp(last):
                continue
            c = 1000.0 + 3 * i + int(code) % 11
            vol = 0.0 if halt and d >= pd.Timestamp(halt) else 1e5
            rows.append((d, code, name, "KOSPI", float(rng.normal(0, 0.01)), c, 1e9, mc, vol, c * 1.01, c * 0.99))
    df = pd.DataFrame(rows, columns=PX_COLS)
    return tweak(df) if tweak else df


def px_store(df):
    frames, man = {}, {}
    for ym, g in df.groupby(df["date"].dt.strftime("%Y-%m")):
        frames[f"kr/px/{ym}.parquet"] = g.reset_index(drop=True)
        man[ym] = 1
    return FS(frames, {"kr/px/manifest.json": man})


D0, D1, D2 = pd.Timestamp("2013-06-28"), pd.Timestamp("2013-12-31"), pd.Timestamp("2014-12-31")


def load_etf(tweak=None):
    e, bad = KR.kr_etf_load(None, etf_store(etf_long(tweak)))
    assert bad == []
    return e


def load_stock(tweak=None):
    s, bad = KR.kr_stock_load(None, px_store(px_long(tweak)))
    assert bad == []
    return s


# ---------------------------------------------------------------- ① ETF 자격 규칙: 결정일까지 값만

def test_etf_eligibility_rules_from_values_up_to_d():
    e = load_etf()
    assert FE.etf_eligible(e, "2012-06-29") == []                                      # 상장 1년 전 → 아무도 없음
    assert FE.etf_eligible(e, D0) == ["900001", "900009", "900010"]                    # 900008은 거래대금 모자람, 900004·11은 아직 없음
    assert FE.etf_eligible(e, D1) == ["900001", "900008", "900009", "900010"]          # 900008은 값이 늘어난 뒤 통과, 900004는 상장 7달, 900011은 1년 하루 모자람
    assert FE.etf_eligible(e, "2014-01-02") == ["900001", "900008", "900009", "900010", "900011"]   # 정확히 1년 · 거래대금 정확히 5천만 → 통과
    assert FE.etf_eligible(e, D2) == ["900001", "900004", "900008", "900009", "900010", "900011"]
    got = set(FE.etf_eligible(e, D2))
    for bad in ("900002", "900003", "900005", "900006", "900007", "069500"):          # 같은 지수 2위·거래대금·레버리지·인버스·해외지수·K 지수
        assert bad not in got


# ---------------------------------------------------------------- ② 결정일 뒤 값을 바꿔도 불변, 하루 당기면 달라짐

def _noise_after(after, seed):
    def tw(df):
        df = df.copy()
        m = df["date"] > after
        rng = np.random.default_rng(seed)
        for c in ("close", "nav", "value", "mcap", "volume", "index_close", "ret"):
            if c in df.columns:
                df.loc[m, c] = rng.uniform(1, 1000, int(m.sum())) * (1e6 if c in ("value",) else 1.0)
        return df
    return tw


def _pull(df):
    df = df.copy().sort_values(["code", "date"])
    for c in ("close", "nav", "value", "mcap", "volume", "ret", "index_close"):
        if c in df.columns:
            df[c] = df.groupby("code")[c].shift(-1)
    return df.dropna(subset=["close"]) if "nav" in df.columns else df.dropna(subset=["close"])


def _score_inputs(etf, stock, d):
    ec, sc = FE.etf_eligible(etf, d), FE.stock_candidates(stock, d, 3)
    us = pd.DataFrame({SPX: 0.001, "XLK": 0.002}, index=pd.bdate_range("2012-01-02", "2014-12-31"))
    us.iloc[::7, 1] = 0.01
    fx = pd.Series(1000.0, index=us.index)
    kr = pd.concat([etf["ret"][ec], stock["ret"][sc]], axis=1)
    table = FE.krw_table(us, fx, kr)
    return ec, sc, FE.krw_mr(table, ["XLK", *ec, *sc], d)


def test_shake_after_d_keeps_candidates_and_scores():
    etf0, st0 = load_etf(), load_stock()
    ec0, sc0, mr0 = _score_inputs(etf0, st0, D0)
    # 결정일 D0 뒤의 시세·시총·거래대금·NAV를 모두 바꿔도 D0의 후보·점수는 같다
    etf1 = load_etf(_noise_after(D0, 1))
    st1 = load_stock(_noise_after(D0, 2))
    ec1, sc1, mr1 = _score_inputs(etf1, st1, D0)
    assert ec1 == ec0 and sc1 == sc0
    pd.testing.assert_frame_equal(mr1, mr0)
    # 하루 당긴 판(그날 값에 다음 날 값이 들어옴) → 점수가 달라야 한다
    etf2, st2 = load_etf(_pull), load_stock(_pull)
    ec2, sc2, mr2 = _score_inputs(etf2, st2, D0)
    assert not mr2.equals(mr0)


def test_pulled_stock_candidates_change_when_next_day_mcap_leaks():
    def jump(df):                                                                      # 결정일 다음 날 종목C 시총이 1위로 → 하루 당기면 결정일 후보가 달라진다
        df = df.copy()
        df.loc[(df["code"] == "900120") & (df["date"] > D0), "mcap"] = 5000.0
        return df
    st = load_stock(jump)
    assert FE.stock_candidates(st, D0, 3) == FE.stock_candidates(load_stock(), D0, 3)
    pulled = load_stock(lambda df: _pull(jump(df)))
    assert FE.stock_candidates(pulled, D0, 3)[0] == "900120"
    assert FE.stock_candidates(st, D0, 3)[0] != "900120"


# ---------------------------------------------------------------- ③ 상장폐지 종목은 그 전 결정일엔 후보

def test_stock_candidates_include_delisted_and_skip_halts():
    st = load_stock()
    d1 = pd.Timestamp("2012-12-31")
    assert FE.stock_candidates(st, d1, 10) == ["900100", "900150", "900110", "900120", "900130", "900140"]   # 폐지 예정 D 포함 · 우선주 제외
    assert FE.stock_candidates(st, d1, 3) == ["900100", "900150", "900110"]                                    # 상위 n개만
    assert FE.stock_candidates(st, D1, 10) == ["900100", "900110", "900120", "900140"]                        # 폐지된 D·거래정지 F 제외
    assert FE.stock_candidates(st, D1, 0) == []
    ret = st["ret"]["900130"]                                                                                 # 폐지 뒤는 마지막 값 그대로(수익 0)
    assert (ret[ret.index > d1] == 0).all() and ret[ret.index > d1].notna().all()
    assert ret.loc[:d1].notna().all()
    assert FE.stock_candidates(st, "2011-12-30", 10) == []                                                    # 자료가 생기기 전
    tab = FE.elig_table(load_etf(), st, [D0, D1])
    assert tab[D1]["stock"] == FE.stock_candidates(st, D1) and tab[D1]["etf"] == FE.etf_eligible(load_etf(), D1)


# ---------------------------------------------------------------- ④ 원화 m·r 손 계산

def _fx_case():
    days = pd.bdate_range("2010-01-01", "2013-12-31")
    mon = days.to_period("M")
    first = pd.Series(~mon.duplicated(), index=days)
    k = pd.Series(mon.astype(int) - mon.astype(int)[0], index=days)
    g = pd.Series(0.002 * ((k * 7) % 11 - 5), index=days).where(first & (k > 0), 0.0)
    fx = 1000.0 * (1 + g).cumprod()
    us = pd.DataFrame({SPX: 0.0, "AAA": 0.0}, index=days)
    kr = pd.DataFrame({"K": 0.0}, index=days)
    return days, g, fx, us, kr


def test_krw_m_r_hand_calc():
    days, g, fx, us, kr = _fx_case()
    table = FE.krw_table(us, fx, kr)
    d = pd.Timestamp("2012-06-29")                                                                              # 6월 마지막 거래일
    mr = FE.krw_mr(table, ["K", "AAA"], d)
    months = pd.period_range("2011-07", "2012-05", freq="M")                                                    # 결정 달(2012-06)을 뺀 앞 11달
    mg = g.groupby(days.to_period("M")).apply(lambda s: np.log1p(s).sum())
    m_spx = float(mg[months].sum())                                                                              # 원화 S&P: 달마다 환율만큼 움직임
    assert mr.loc["K", "m"] == pytest.approx(0.0 - m_spx, abs=1e-12)                                             # 한국 K는 원화 0% → 원화 S&P보다 그만큼 낮다
    assert mr.loc["AAA", "m"] == pytest.approx(0.0, abs=1e-12)                                                   # 달러 0%인 미국 자산은 원화 S&P와 같다
    L = np.log(fx / fx.iloc[0])
    me = L.groupby(days.to_period("M")).last()
    mean10 = float(me[pd.period_range("2011-09", "2012-06", freq="M")].mean())
    assert mr.loc["K", "r"] == pytest.approx(-(float(L[d]) - mean10), abs=1e-12)
    assert abs(mr.loc["K", "m"]) > 1e-4 and abs(mr.loc["K", "r"]) > 1e-4                                         # 손 계산이 0=0으로 맞은 것이 아님
    assert np.isnan(FE.krw_mr(table, ["K"], "2010-03-01").loc["K", "m"])                                         # 앞 11달이 안 차면 NaN
    assert np.isnan(FE.krw_mr(table, ["NOPE"], d).loc["NOPE", "m"])                                              # 표에 없는 열은 NaN


def test_krw_table_needs_fx():
    days, g, fx, us, kr = _fx_case()
    for bad in (pd.Series(dtype=float), fx.where(fx.index != days[5]), fx * 0.0, None):
        with pytest.raises(ValueError):
            FE.krw_table(us, bad, kr)
    krw = FE.krw_table(us, fx, kr)
    first_change = g[g != 0].index[0]
    assert krw.loc[first_change, "AAA"] == pytest.approx(g[first_change])                                          # (1+0)(1+환율 변화)−1
    assert krw["K"].dropna().eq(0.0).all()                                                                          # 한국 자산은 원화 그대로


# ---------------------------------------------------------------- ⑤ 2025-07 뒤 0줄

def test_nothing_after_2025_06_30():
    days = pd.bdate_range("2025-06-23", "2025-07-10")
    etf = etf_long(days=days)
    etf = etf[etf["code"].isin(["069500", "900001"])]
    st = KR.kr_etf_load(None, etf_store(etf))[0]
    assert st["ret"].index.max() == R.LAST and (st["value"].index <= R.LAST).all()
    assert (st["tradable"].index <= R.LAST).all() and (st["name"].index <= R.LAST).all()
    px = px_long().iloc[0:0]
    rows = []
    for d in pd.bdate_range("2025-06-24", "2025-07-08"):
        rows.append((d, "900100", "가짜종목A", "KOSPI", 0.01, 1000.0, 1e9, 500.0, 1e5, 1010.0, 990.0))
    px = pd.DataFrame(rows, columns=PX_COLS)
    store = px_store(px)
    store.frames["kr/px/2025-06.parquet"] = px                                                                      # 6월 파일에 7월 줄이 섞여도 버림
    sk, bad = KR.kr_stock_load(None, store)
    assert bad == [] and sk["panel"].dates.max() == R.LAST and sk["ret"].index.max() == R.LAST
    assert FE.stock_candidates(sk, "2025-07-08") == FE.stock_candidates(sk, R.LAST)                                  # 7월 값은 후보에 영향 없음
    only_july = px[px["date"] > R.LAST]
    s2, bad2 = KR.kr_stock_load(None, px_store(only_july))
    assert s2 == {} and bad2                                                                                          # 7월만 있으면 못 읽음(자료 대기)


# ---------------------------------------------------------------- ⑥ 로그·json에 코드·이름 없음, 못 읽으면 이름 목록

def _no_ids(text):
    for token in list(ETF_SPEC) + list(STOCKS) + ["가짜ETF", "가짜종목", "가짜우선주", "가짜대표"]:
        assert token not in text


def test_public_summary_has_no_codes_or_names():
    etf, st = load_etf(), load_stock()
    tab = FE.elig_table(etf, st, [D0, D1, D2])
    summ = FE.elig_summary(tab)
    assert summ == [{"date": "2013-06-28", "etf": 3, "stock": 4}, {"date": "2013-12-31", "etf": 4, "stock": 4},
                    {"date": "2014-12-31", "etf": 6, "stock": 4}]
    text = json.dumps(summ, ensure_ascii=False)
    _no_ids(text)


def test_loaders_fail_closed_without_codes():
    for store in (FS(), FS(raise_get=True), FS(raise_json=True), FS(jsons={"kr/px/manifest.json": {"2012-01": 1}}),
                  FS(jsons={"kr/etf_all/manifest.json": {"2012-01-02": 1}, "kr/px/manifest.json": {"2012-01": 1, "2012-02": 1}})):
        e, eb = KR.kr_etf_load(None, store)
        s, sb = KR.kr_stock_load(None, store)
        assert e == {} and s == {} and eb and sb
        _no_ids(json.dumps(eb + sb, ensure_ascii=False))
    ok = px_store(px_long())
    del ok.frames["kr/px/2012-05.parquet"]                                                                            # 달 파일 하나 없음 → 통째로 못 읽음
    s, sb = KR.kr_stock_load(None, ok)
    assert s == {} and sb == ["kr/px/2012-05.parquet 없음"]
    cut = px_store(px_long(lambda df: df.drop(columns=["mcap"])))                                                      # 열 부족
    assert KR.kr_stock_load(None, cut) == ({}, ["한국 주식 열 부족"])
    assert KR.kr_etf_load(None, etf_store(etf_long(lambda df: df.drop(columns=["value"]))))[1] == ["한국 ETF 열 부족"]
