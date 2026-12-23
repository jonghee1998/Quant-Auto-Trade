"""새 기준 트랙 테스트 1차(Fable 설계 #626) 특성·그릇·한국 자료 읽기(feats.py·kr.py). 합성 값·가짜 저장소·가짜 연결만 — 인터넷·DB 없음."""
import re
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from quant.lab.track import feats as FE
from quant.lab.track import kr as KR
from quant.lab.track import rules as R

ROOT = Path(__file__).resolve().parent.parent
SPX = FE.SPX


# ---------------------------------------------------------------- 합성 자료

def synth(seed=3):
    days = pd.bdate_range("1930-01-01", "1950-12-31")
    rng = np.random.default_rng(seed)
    cols = FE.BOWL13
    rets = pd.DataFrame(rng.normal(0.0004, 0.01, (len(days), len(cols) + 1)), index=days, columns=[*cols, SPX])
    yrs = pd.DatetimeIndex([pd.Timestamp(y, 7, 1) for y in range(1930, 1951)])
    x = pd.DataFrame(np.cumsum(rng.normal(0, 0.2, (len(yrs), len(cols))), axis=0), index=yrs, columns=cols)
    mi = pd.date_range("1929-01-01", "1950-12-01", freq="MS")
    macro = pd.DataFrame(rng.normal(0, 1, (len(mi), 4)), index=mi, columns=list(FE.MACRO))
    return {"rets": rets, "x": x, "macro": macro, "fx": pd.Series(dtype=float), "div": pd.DataFrame()}


DATA = synth()
D = DATA["rets"].index[DATA["rets"].index <= "1947-03-31"][-1]


def perturbed(after):
    d = {k: (v.copy() if hasattr(v, "copy") else v) for k, v in DATA.items()}
    rng = np.random.default_rng(99)
    r = d["rets"]
    r.loc[r.index > after] = rng.normal(0, 0.05, (int((r.index > after).sum()), r.shape[1]))
    for k in ("x", "macro"):
        t = d[k]
        t.loc[t.index > after] = rng.normal(0, 3, (int((t.index > after).sum()), t.shape[1]))
    return d


# ---------------------------------------------------------------- ① 흔들기

def test_shake_after_d_keeps_features():
    a = FE.Panel(DATA, FE.BOWL13)
    b = FE.Panel(perturbed(D), FE.BOWL13)
    pd.testing.assert_frame_equal(a.at(D, macro=True), b.at(D, macro=True))
    np.testing.assert_array_equal(a.weekly(D), b.weekly(D))
    xa, wa = FE.score_inputs(DATA, D, FE.B6_COLS, macro=True, seq=True)
    xb, wb = FE.score_inputs(perturbed(D), D, FE.B6_COLS, macro=True, seq=True)
    assert xa.keys() == xb.keys() and all(np.array_equal(xa[k], xb[k]) for k in xa)
    assert all(np.array_equal(wa[k], wb[k]) for k in wa)


def test_one_day_pull_changes_features():
    pulled = dict(DATA, rets=DATA["rets"].shift(-1).ffill())            # 하루 당긴 판 — 다음 날 수익을 오늘 본다
    a = FE.Panel(DATA, FE.BOWL13).at(D)
    b = FE.Panel(pulled, FE.BOWL13).at(D)
    assert not np.allclose(a[["vol", "rev"]].to_numpy(float), b[["vol", "rev"]].to_numpy(float), equal_nan=True)


# ---------------------------------------------------------------- ② BE/ME 7월 1일·관측 10개

def test_bm_needs_ten_observations_and_july_first():
    c = FE.B6["HITEC"]
    yrs = [pd.Timestamp(y, 7, 1) for y in range(1930, 1941)]                  # 11개 관측
    x = pd.DataFrame({c: np.arange(11, dtype=float) ** 1.5}, index=pd.DatetimeIndex(yrs))
    days = pd.bdate_range("1930-01-01", "1942-12-31")
    rng = np.random.default_rng(1)
    rets = pd.DataFrame(rng.normal(0, 0.01, (len(days), 2)), index=days, columns=[c, SPX])
    v = FE.Panel({"rets": rets, "x": x}, [c]).f["v"][c]
    assert v[:"1939-07-02"].isna().all()                                      # 관측 9개까지는 NaN(1939-07-01은 토요일)
    assert np.isfinite(v["1939-07-03"])                                        # 열 번째 관측(1939-07-01 값)은 그 뒤 첫 거래일부터
    s = x[c]
    z10 = (s.iloc[9] - s.iloc[:10].mean()) / s.iloc[:10].std(ddof=1)
    assert v["1939-07-03"] == pytest.approx(z10)
    z11 = (s.iloc[10] - s.iloc[:11].mean()) / s.iloc[:11].std(ddof=1)
    assert v["1940-06-28"] == pytest.approx(z10)                               # 6월 말까지는 전해 값
    assert v["1940-07-01"] == pytest.approx(z11)                               # 7월 1일(월)부터 새 값


class FS:
    """가짜 저장소: 파일 이름 → 표."""

    def __init__(self, frames=None, jsons=None, raise_get=False):
        self.frames, self.jsons, self.raise_get = frames or {}, jsons or {}, raise_get

    def get_frame(self, key):
        if self.raise_get:
            raise RuntimeError("읽기 실패(가짜)")
        return self.frames.get(key)

    def get_json(self, key, default=None):
        return self.jsons.get(key, default)


def _beme_long():
    rows = []
    series = ["NoDur", "BusEq", "Money"]
    for y in range(1927, 1945):
        for s_i, s in enumerate(series):
            rows.append((pd.Timestamp(y, 12, 31), "A", "Average Value Weighted BE/ME", s, 0.5 + 0.1 * s_i + 0.02 * (y - 1927)))
        for mth in range(1, 13):
            for s in series:
                rows.append((pd.Timestamp(y, mth, 28), "M", "Number of Firms in Portfolios", s, 100.0))
                rows.append((pd.Timestamp(y, mth, 28), "M", "Average Firm Size", s, 50.0))
    return pd.DataFrame(rows, columns=["date", "freq", "section", "series", "value"])


def test_bm_x_index_is_july_first_and_missing_files_fail_closed():
    store = FS({f"ff/{FE.IND_M}.parquet": _beme_long()})
    c = FE.B6["HITEC"]
    x, bad = FE.bm_x(store, [c])
    assert bad == [] and list(x.columns) == [c]
    assert all(t.month == 7 and t.day == 1 for t in x.index)
    assert x.index[0] == pd.Timestamp(1927, 7, 1)
    tabs, bad2 = FE.make_extra_load([c])(None, FS())                           # 파일이 하나도 없음 → 표 없이 이름만
    assert tabs == {} and bad2
    tabs3, bad3 = FE.make_extra_load([FE.B6["BIGVAL"]])(None, store)           # P6 파일만 없음 → 못 읽음
    assert tabs3 == {} and bad3


def test_extra_load_missing_files_fail_closed():
    for store in (FS(), FS(raise_get=True)):
        tabs, bad = FE.make_extra_load(FE.B6_COLS, macro=True)(None, store)
        assert tabs == {} and len(bad) >= 2


# ---------------------------------------------------------------- ③ 거시: 금리 전달·물가 전전달

def _macro_store():
    mi = pd.date_range("2000-01-01", "2004-12-01", freq="MS")
    i = np.arange(len(mi), dtype=float)
    fred = lambda name, v: pd.DataFrame({"date": mi, "series": name, "value": v, "release_date": mi + pd.Timedelta(days=45)})
    sh = pd.concat([pd.DataFrame({"date": mi, "series": "GS10", "value": 2 * i + 50}),
                    pd.DataFrame({"date": mi, "series": "CPI", "value": 100 + i ** 2})])
    return FS({"longrun/fred_TB3MS.parquet": fred("TB3MS", i), "longrun/fred_BAA.parquet": fred("BAA", 10 + 0.01 * i),
               "longrun/fred_AAA.parquet": fred("AAA", 9 + 0.0 * i), f"longrun/{R.SHILLER_NAME}.parquet": sh})


def test_macro_uses_prev_month_rate_and_two_months_prices():
    m, bad = FE.macro_table(_macro_store())
    assert bad == []
    row = _macro_at(m, "2001-06-01")                                             # 달 t = 17번째(0부터): FRED 금리는 공개일(관측 + 45일) 기준 15번째, 물가는 전전달(15)
    assert row["term"] == pytest.approx((2 * 15 + 50) - 15)
    assert row["d6"] == pytest.approx(15 - 9)
    assert row["credit"] == pytest.approx(1 + 0.01 * 15)
    assert row["infl"] == pytest.approx((100 + 15 ** 2) / (100 + 3 ** 2) - 1)       # CPI[15] / CPI[3] - 1
    _, bad = FE.macro_table(FS())
    assert bad                                                                    # 파일 없음 → 못 읽음


def _macro_at(m, d):
    return m.reindex([pd.Timestamp(d)], method="ffill").iloc[0]


def test_macro_respects_release_dates_mid_month():
    m, _ = FE.macro_table(_macro_store())
    # 관측 15(2001-04-01)는 2001-05-16, 관측 16(2001-05-01)은 2001-06-15에 공개
    assert _macro_at(m, "2001-06-14")["credit"] == pytest.approx(1 + 0.01 * 15)   # 공개 하루 전: 앞 값
    assert _macro_at(m, "2001-06-15")["credit"] == pytest.approx(1 + 0.01 * 16)   # 공개 당일부터 새 값
    assert _macro_at(m, "2001-06-01")["d6"] == pytest.approx(15 - 9)              # 달 초에 전달 값을 미리 보지 않음
    assert _macro_at(m, "2001-06-15")["d6"] == pytest.approx(16 - 10)
    assert np.isnan(_macro_at(m, "1999-01-01")["credit"])                         # 공개 전에는 값 없음
    st = _macro_store()                                                           # 값이 있다가 다음 관측이 비면 NaN 유지(앞 값으로 채우지 않음)
    f = st.frames["longrun/fred_BAA.parquet"]
    f.loc[f["date"] == pd.Timestamp("2001-05-01"), "value"] = np.nan
    m2, _ = FE.macro_table(st)
    assert _macro_at(m2, "2001-06-14")["credit"] == pytest.approx(1 + 0.01 * 15)
    assert _macro_at(m2, "2001-06-20")["credit"] != _macro_at(m2, "2001-06-20")["credit"]


def test_macro_without_release_column_falls_back_to_45_days():
    st = _macro_store()
    for k in ("longrun/fred_TB3MS.parquet", "longrun/fred_BAA.parquet", "longrun/fred_AAA.parquet"):
        st.frames[k] = st.frames[k].drop(columns=["release_date"])
    m, bad = FE.macro_table(st)
    assert bad == []
    assert _macro_at(m, "2001-06-14")["credit"] == pytest.approx(1 + 0.01 * 15)
    assert _macro_at(m, "2001-06-15")["credit"] == pytest.approx(1 + 0.01 * 16)


# ---------------------------------------------------------------- ④ SPX 고정값 ⑤ m은 결정 달을 뺌

def test_spx_fixed_features():
    f = FE.Panel(DATA, FE.B6_COLS).at(D, macro=False)
    assert (f.loc[SPX, ["v", "m", "r", "rev"]] == 0).all() and f.loc[SPX, "vol"] == 1.0


def test_momentum_excludes_decision_month():
    c = FE.B6["HITEC"]
    d2 = {k: (v.copy() if hasattr(v, "copy") else v) for k, v in DATA.items()}
    mask = (d2["rets"].index.to_period("M") == D.to_period("M")) & (d2["rets"].index <= D)
    d2["rets"].loc[mask, c] = d2["rets"].loc[mask, c] * 3 + 0.01              # 결정 달 안의 수익만 바꾼다
    a, b = FE.Panel(DATA, FE.B6_COLS).at(D), FE.Panel(d2, FE.B6_COLS).at(D)
    assert a.loc[c, "m"] == pytest.approx(b.loc[c, "m"])                      # m은 결정 달을 빼므로 같다
    assert a.loc[c, "rev"] != pytest.approx(b.loc[c, "rev"])                  # 최근 21일 수익은 달라진다
    prev = D.to_period("M") - 1
    d3 = {k: (v.copy() if hasattr(v, "copy") else v) for k, v in DATA.items()}
    mask3 = d3["rets"].index.to_period("M") == prev
    d3["rets"].loc[mask3, c] = d3["rets"].loc[mask3, c] + 0.002
    assert FE.Panel(d3, FE.B6_COLS).at(D).loc[c, "m"] != pytest.approx(a.loc[c, "m"])   # 앞 달은 m에 든다


# ---------------------------------------------------------------- ⑥ 학습 표본 13그릇·후보 B6

CTX = {"rebal": "M", "h": 1, "train": "all", "feature_start": None, "tr_s": pd.Timestamp("1930-01-01"), "tr_e": pd.Timestamp("1946-12-31")}


def test_train_samples_use_13_bowls_candidates_b6():
    cut = {k: (v.loc[:CTX["tr_e"]] if isinstance(v, (pd.DataFrame, pd.Series)) and isinstance(v.index, pd.DatetimeIndex) else v) for k, v in DATA.items()}
    s = FE.train_samples(cut, CTX, macro=True)
    assert len(FE.BOWL13) == 13 and set(s.cols) == set(FE.BOWL13)
    assert s.X.shape[1] == 9 and len(s) == s.X.shape[0] == len(s.y)
    assert max(s.dates) <= pd.Timestamp("1946-10-31")                          # 라벨(체결일 종가 → 한 달 뒤)이 학습 끝 날 안에 드는 표본만
    full = FE.train_samples(DATA, CTX, macro=True)                             # 자르지 않은 자료를 줘도 라벨이 tr_e를 넘는 표본은 버린다
    assert max(full.dates) <= pd.Timestamp("1946-10-31")
    xs, _ = FE.score_inputs(DATA, D, FE.B6_COLS)
    assert set(xs) <= set(FE.B6_COLS) and len(xs) == 5                         # 매매 후보는 B6 5개(+ SPX는 점수에서 고정)
    w = FE.train_samples(cut, CTX, weekly_samples=True, seq=True)
    assert w.W.shape[1:] == (52, 2) and len(w) > len(s) * 0.9
    assert all(c in FE.BOWL13 for c in w.cols)


def _drop_hold(col, day):
    d = {k: (v.copy() if hasattr(v, "copy") else v) for k, v in DATA.items()}
    d["rets"].loc[pd.Timestamp(day), col] = np.nan
    return d


def test_train_samples_drop_labels_with_missing_returns_inside_hold():
    c = FE.B6["HITEC"]
    base = FE.train_samples(DATA, CTX)
    i = [k for k, (dd, cc) in enumerate(zip(base.dates, base.cols)) if cc == c and dd.year == 1940 and dd.month == 6][0]
    dec = base.dates[i]
    mid = DATA["rets"].index[DATA["rets"].index.searchsorted(dec) + 10]           # 보유 중간 날
    nxt = DATA["rets"].index[DATA["rets"].index.searchsorted(dec) + 1]            # 체결일(구간 첫 수익은 체결일 뒤부터)
    for col, day, gone in ((c, mid, True), (SPX, mid, True)):
        s = FE.train_samples(_drop_hold(col, day), CTX)
        assert not any(dd == dec and cc == c for dd, cc in zip(s.dates, s.cols)) or not gone
        if col == SPX:
            assert not any(dd == dec for dd in s.dates)                           # SPX가 비면 그날 표본이 모두 빠짐
    end = DATA["rets"].index[DATA["rets"].index.searchsorted(pd.Timestamp(1940, 8, 1))]
    s = FE.train_samples(_drop_hold(c, end), CTX)
    assert not any(dd == dec and cc == c for dd, cc in zip(s.dates, s.cols))
    other = [cc for dd, cc in zip(s.dates, s.cols) if dd == dec]
    assert other and c not in other                                               # 다른 그릇 표본은 남는다
    assert any(dd == dec and cc == c for dd, cc in zip(base.dates, base.cols)) and nxt > dec


def test_empty_returns_gives_no_samples():
    ctx = {**CTX}
    empty = {"rets": pd.DataFrame(columns=[*FE.BOWL13, SPX], index=pd.DatetimeIndex([])), "x": None, "macro": None}
    assert len(FE.train_samples(empty, ctx)) == 0
    bad = DATA["rets"].copy()
    bad.iloc[:, 0] = -1.5                                                      # −100% 아래 수익은 모름(NaN)
    f = FE.Panel({"rets": bad, "x": DATA["x"]}, FE.BOWL13).at(D)
    assert np.isnan(f.loc[FE.BOWL13[0], "m"])


def test_scaler_uses_only_train_window_and_clips():
    a = np.r_[np.linspace(0, 1, 200), [1000.0]].reshape(-1, 1)
    sc = FE.Scaler(a)
    assert sc.hi[0] < 1000 and np.isfinite(sc.transform(np.array([[1e9]]))).all()
    assert sc.transform(np.array([[1e9]]))[0, 0] == pytest.approx((sc.hi[0] - sc.mu[0]) / sc.sd[0])
    with pytest.raises(ValueError):
        FE.Scaler(np.full((3, 1), np.nan))


def test_feature_start_and_first_year():
    fs = FE.feature_start(DATA, FE.B6_COLS)
    assert fs is not None and fs >= pd.Timestamp("1939-07-01")                 # BE/ME 10개가 모여야
    assert FE.first_year_after(fs) == fs.year + 1 and FE.first_year_after(None) is None
    assert FE.feature_start(DATA, FE.B6_COLS, macro=True, weekly=True) >= fs
    nox = {"rets": DATA["rets"]}
    assert FE.feature_start(nox, FE.B6_COLS) is None                           # v가 없으면 특성이 다 있는 날이 없다


def test_feature_start_uses_only_requested_feats():
    p = FE.Panel(DATA, FE.B6_COLS)
    mr = FE.feature_start(nox := {"rets": DATA["rets"]}, FE.B6_COLS, feats=("m", "r"))
    assert mr is not None and mr < pd.Timestamp("1939-07-01")                  # x 없이도 m·r이 찬 날
    full = pd.DataFrame({k: p.f[k][p.cols].notna().all(axis=1) for k in ("m", "r")}).all(axis=1)
    assert mr == full[full].index[0]
    assert FE.feature_start(nox, FE.B6_COLS) is None                           # 기본값(5개 모두)은 예전과 같음
    rets = DATA["rets"]
    for cols in ([FE.QUAL_COL, FE.LVOL_COL], list(FE.RULE4_ETF)):              # RULE_2(OP·VAR)·RULE_4(업종 10개)
        r2 = pd.DataFrame(rets[FE.B6_COLS[0]].to_numpy()[:, None].repeat(len(cols) + 1, 1), index=rets.index, columns=[*cols, SPX])
        r2[SPX] = rets[SPX]
        fs = FE.feature_start({"rets": r2}, cols, feats=("m", "r"))
        assert fs is not None
        mm = FE.Panel({"rets": r2}, cols)
        ok = mm.f["m"][mm.cols].notna().all(axis=1) & mm.f["r"][mm.cols].notna().all(axis=1)
        assert fs == ok[ok].index[0] and fs == pd.Timestamp("1930-12-01")       # mom_m(11)·trend_m(10)이 찬 첫 날
    assert FE.feature_start(DATA, FE.B6_COLS, feats=("v", "m", "r")) >= pd.Timestamp("1939-07-01")


# ---------------------------------------------------------------- ⑦ etf_map 키

def test_etf_map_keys_are_bowl_columns():
    assert len(FE.RULE4_ETF) == 10 and set(FE.RULE4_ETF) <= set(FE.BOWL13)
    assert set(FE.B6_ETF) == set(FE.B6_COLS) <= set(FE.BOWL13) and len(FE.B6_COLS) == 5
    assert set(FE.RULE2_ETF) == {FE.QUAL_COL, FE.LVOL_COL}
    assert all(c.split("/")[0] in {FE.IND_D, FE.P6_D, FE.OP_D, FE.VAR_D} for c in [*FE.BOWL13, *FE.RULE2_ETF])
    assert FE.ff_names(FE.B6_COLS) == sorted({FE.IND_D, FE.P6_D})
    assert FE.etf_tickers(FE.B6_ETF) == ["QQQ", "SCHD", "SPY", "XLE", "XLF", "XLI"]
    assert [FE.col(FE.IND_D, s) for s in FE.IND12] == FE.BOWL13[:12]


# ---------------------------------------------------------------- ⑧ kr_load

class Cur:
    def __init__(self, conn):
        self.conn, self.rows = conn, []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        self.rows = self.conn.ewy if "prices_daily" in sql else self.conn.fx

    def fetchall(self):
        return self.rows


class Conn:
    def __init__(self, ewy, fx):
        self.ewy, self.fx = ewy, fx

    def cursor(self):
        return Cur(self)


def _kr_world(seed=5, ewy_noise=1e-4, adj_nan=False, k_div_days=(300, 600, 900)):
    rng = np.random.default_rng(seed)
    days = pd.bdate_range("2001-06-01", "2026-02-27")
    r = rng.normal(0.0003, 0.01, len(days))
    price = pd.Series(100 * np.cumprod(1 + r), index=days)
    kd = days[days >= "2009-06-01"]
    kp = price.loc[kd]
    nav_r = kp.pct_change().fillna(0.0).to_numpy().copy()
    for i in k_div_days:
        nav_r[i] -= 0.01                                                       # 분배락 날 NAV가 1% 더 빠짐
    nav = pd.Series(100 * np.cumprod(1 + nav_r), index=kd)
    idx = pd.DataFrame({"date": kd, "cls": "KOSPI", "name": "코스피 200", "close": kp.to_numpy(), "ret": np.nan, "open": np.nan, "high": np.nan,
                        "low": np.nan, "volume": 1.0, "value": 1.0, "mcap": 1.0})
    etf = pd.DataFrame({"date": kd, "code": "069500", "name": "KODEX 200", "close": nav.to_numpy(), "nav": nav.to_numpy(), "ret": np.nan,
                        "net_assets": 1.0, "index_name": "", "index_close": np.nan, "value": 1.0, "shares": 1.0})
    store = FS({}, {"kr/idx/manifest.json": {str(y): 1 for y in range(2009, 2027)}, "kr/etf/manifest.json": {str(y): 1 for y in range(2009, 2027)}})
    for nm, df in (("idx", idx), ("etf", etf)):
        for y, g in df.groupby(df["date"].dt.year):
            store.frames[f"kr/{nm}/{y}.parquet"] = g.reset_index(drop=True)
    er = r + rng.normal(0, ewy_noise, len(days))
    close = pd.Series(100 * np.cumprod(1 + er), index=days)
    ratio = pd.Series(np.cumprod(1 + np.where(np.isin(np.arange(len(days)), [400, 800]), 0.004, 0.0)), index=days)
    ewy = [(d.date(), float(close[d]), np.nan if adj_nan else float(ratio[d])) for d in days]
    fx = [(d.date(), 1000.0) for d in days]
    return Conn(ewy, fx), store


@pytest.fixture(scope="module")
def world():
    return _kr_world()


def test_kr_load_joins_ewy_and_kodex_with_dividends(world):
    conn, store = world
    rets, div, bad = KR.kr_load(conn, store)
    assert bad == [] and list(rets.columns) == [KR.K_COL] == list(div.columns)
    assert rets.index.min() >= KR.EWY_START and rets.index.is_monotonic_increasing and not rets.index.has_duplicates
    assert np.isfinite(rets[KR.K_COL].to_numpy()).all() and (div[KR.K_COL] >= 0).all()
    assert (div.loc[:"2009-12-31", KR.K_COL] > 0).sum() == 2                    # 2010 전: EWY 수정계수가 변한 날 둘
    assert (div.loc["2010-01-01":, KR.K_COL] > 0.005).sum() == 3                # 2010~: 분배락 날 셋
    assert rets.loc["2010-01-01":].index[0] >= KR.K_START


def test_kr_load_cuts_after_last(world):
    conn, store = world
    rets, div, bad = KR.kr_load(conn, store)
    assert bad == [] and rets.index.max() <= R.LAST and div.index.max() <= R.LAST


def test_kr_load_low_correlation_is_missing():
    conn, store = _kr_world(ewy_noise=0.05)                                    # EWY가 K와 따로 움직임
    rets, div, bad = KR.kr_load(conn, store)
    assert bad and rets.empty and div.empty
    assert not re.search(r"\d{6}", " ".join(bad))                              # 6자리 코드 없음(공개 로그)


def test_kr_load_dividend_missing_is_missing():
    conn, store = _kr_world(adj_nan=True)
    rets, div, bad = KR.kr_load(conn, store)
    assert bad and rets.empty and div.empty


def test_kr_load_no_sources_is_missing():
    assert KR.kr_load(None, FS())[2]
    conn, store = _kr_world()
    assert KR.kr_load(Conn([], []), store)[2]                                  # DB에 EWY 없음
    assert KR.kr_load(conn, FS(raise_get=True))[2]                             # 저장소 읽기 실패


# ---------------------------------------------------------------- 문서

def test_forecast_doc_has_14_tests_and_288_lines():
    doc = (ROOT / "docs" / "LAB_FORECAST.md").read_text(encoding="utf-8")
    i = doc.index("## 새 기준 트랙 테스트 1차(Fable 설계 #626")
    sec = doc[i:]
    nxt = sec.find("\n## ", 5)
    sec = sec if nxt < 0 else sec[:nxt]
    ids = ["TK_RULE_1", "TK_RULE_2", "TK_RULE_3", "TK_RULE_4", "TK_ML_1", "TK_ML_2", "TK_ML_3", "TK_ML_5",
           "TK_DL_1", "TK_DL_2", "TK_DL_3", "TK_DL_4", "TK_DL_5", "TK_ETC_5"]
    lines = {}
    for t in ids:
        m = re.search(rf"^\|\s*{t}\s*\|.*?\|\s*(\d+)줄\s*\|\s*$", sec, re.M)
        assert m, t
        lines[t] = int(m.group(1))
    assert sum(lines.values()) == 288
    assert sum(lines[t] for t in ids if "RULE" in t) == 48 and sum(lines[t] for t in ids if "_ML_" in t) == 96
    assert sum(lines[t] for t in ids if "_DL_" in t) == 114 and lines["TK_ETC_5"] == 30
    res = (ROOT / "docs" / "LAB_RESULTS.md").read_text(encoding="utf-8")
    assert max(int(x) for x in re.findall(r"누적 시도 (\d+)", res)) == 678
