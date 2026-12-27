"""새 기준 판정·구간 목록·재학습 일정·자료 읽기(windows3·verdict·schedule·data). 합성 값만 — 인터넷·DB 없음."""
import math

import numpy as np
import pandas as pd
import pytest

from quant.lab.track import data as TD
from quant.lab.track import rules as R
from quant.lab.track import schedule as SC
from quant.lab.track import verdict as V
from quant.lab.track import windows3 as W3

D = pd.Timestamp
NAN = float("nan")
MKT = R.MKT_FILE


# ------------------------------------------------------------------ 가짜 저장소·DB

class FakeStore:
    def __init__(self, frames=None, boom=()):
        self.frames, self.boom = frames or {}, set(boom)

    def get_frame(self, key):
        if key in self.boom:
            raise RuntimeError("읽기 실패(가짜)")
        return self.frames.get(key)

    def get_json(self, key, default=None):
        return default


class FakeCur:
    def __init__(self, db):
        self.db, self.rows = db, []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        if self.db.boom:
            raise RuntimeError("DB 실패(가짜)")
        self.rows = self.db.fx if "macro_series" in sql else self.db.px

    def fetchall(self):
        return list(self.rows)


class FakeDb:
    def __init__(self, fx=(), px=(), boom=False):
        self.fx, self.px, self.boom = list(fx), list(px), boom

    def cursor(self):
        return FakeCur(self)


def ff_long(days, extra=None):
    rows = []
    for i, d in enumerate(days):
        rows += [("S", "D", d, "Mkt-RF", 0.001), ("S", "D", d, "RF", 0.0001)]
    return pd.DataFrame(rows, columns=["section", "freq", "date", "series", "value"])


def shiller_long(months):
    rows = []
    for m in months:
        rows += [(m, "P", 100.0), (m, "D", 2.4)]
    return pd.DataFrame(rows, columns=["date", "series", "value"])


DAYS = list(pd.bdate_range("2025-06-02", "2025-07-10"))
MONTHS = list(pd.date_range("2025-01-01", "2025-09-01", freq="MS"))
GOOD = {f"ff/{MKT}.parquet": ff_long(DAYS), "longrun/ie_data.parquet": shiller_long(MONTHS)}
PX = [("TEST_ETF", d.date(), 10.0 + i) for i, d in enumerate(DAYS)]
FX = [(d.date(), 1300.0) for d in DAYS]


def load(store=None, conn=None, ff=(), etf=()):
    return TD.load(conn, store if store is not None else FakeStore(GOOD), list(ff), list(etf))


# ------------------------------------------------------------------ ① 구간 시작 해

def test_modules_exist():
    assert all(hasattr(m, "__name__") for m in (W3, V, SC, TD))


def test_start_years_stages():
    assert W3.start_years("disc", 1930) == list(range(1930, 1998))
    assert W3.start_years("disc", 1997) == [1997]
    assert W3.start_years("disc", 1998) == []
    assert W3.start_years("oos_us", 1930) == list(range(2000, 2023))
    assert W3.start_years("oos_us", 2005)[0] == 2005
    assert W3.start_years("oos_kr", 1930) == list(range(2002, 2023))
    assert W3.start_years("oos_kr", 2010)[0] == 2010
    assert W3.start_years("oos_us", 2023) == []
    with pytest.raises(ValueError):
        W3.start_years("holdout", 2000)


# ------------------------------------------------------------------ ② ~ ⑨ 판정

def test_promising_two_thirds_boundary():
    pos, neg = 0.01, -0.01
    assert V.is_promising(0.02, [pos, pos, pos, pos, neg, neg]) is True      # 4/6 통과
    assert V.is_promising(0.02, [pos, pos, pos, neg, neg, neg]) is False     # 3/6 탈락
    assert V.is_promising(-0.02, [pos] * 6) is False                          # 학습 통과가 아니면 아님


def test_promising_median_must_be_positive():
    # 4/6이 > 0이어도 중앙값이 0 이하면 아님(양수 4개가 아주 작고 음수가 아주 큼 → 중앙값은 가운데 두 값의 평균)
    assert V.is_promising(0.02, [1e-6, 1e-6, 1e-6, 1e-6, -1.0, -1.0]) is True
    assert V.is_promising(0.02, [1e-6, 1e-6, 1e-6, 1e-6, -1.0, -1.0, -1.0]) is False  # 4/7 < 2/3


def test_promising_order_independent():
    a = [0.01, -0.01, 0.01, 0.01, -0.01, 0.01]
    assert V.is_promising(0.02, a) == V.is_promising(0.02, a[::-1]) is True


def test_empty_neighbors_not_promising():
    assert V.is_promising(0.05, []) is False
    assert V.is_promising(0.05, None) is False


def test_nan_none_neighbors_count_as_not_positive():
    p = 0.01
    assert V.is_promising(0.02, [p, p, p, p, NAN, None]) is True              # 4/6
    assert V.is_promising(0.02, [p, p, p, NAN, None, NAN]) is False           # 3/6
    assert V.is_promising(0.02, [p, p, NAN, None]) is False                    # 2/4
    assert V.is_promising(0.02, [p, p, p, p, float("inf"), 1e300]) is True     # inf는 유한 아님→>0 아님, 1e300은 > 0
    assert V.is_promising(0.02, [p, p, p, float("inf"), float("inf"), float("inf")]) is False


def test_nan_train_mean_not_promising():
    assert V.is_promising(NAN, [0.01] * 6) is False
    assert V.is_promising(None, [0.01] * 6) is False


def test_four_knobs_rejected():
    assert V.check_spec(["a", "b", "c"]) == 3
    assert V.check_spec([]) == 0
    with pytest.raises(ValueError):
        V.check_spec(["a", "b", "c", "d"])


def test_empty_table_fails_train():
    assert V.judge_train([]) is False
    assert V.judge_train(None) is False
    assert math.isnan(V.train_mean([]))


def test_zero_mean_fails():
    assert V.judge_train([{"diff": 0.0}, {"diff": 0.0}]) is False
    assert V.judge_train([{"diff": 0.01}, {"diff": -0.01}]) is False
    assert V.judge_train([{"diff": 0.01}, {"diff": 0.03}]) is True
    assert V.judge_train([{"diff": 0.01}, {"diff": NAN}]) is False             # 모름이 섞이면 실패


def test_train_mean_value():
    assert V.train_mean([{"diff": 0.02}, {"diff": 0.04}]) == pytest.approx(0.03)


FLAGS = {"knobs": 3, "etf": True, "korea": False}


def test_pass_all_conditions():
    assert V.judge_pass(FLAGS, True, 0.01, 0.01, None) is True
    assert V.judge_pass({"knobs": 3, "etf": False, "korea": True}, True, 0.01, None, 0.02) is True


def test_not_promising_never_passes():
    assert V.judge_pass(FLAGS, False, 0.01, 0.01, None) is False
    assert V.judge_pass(FLAGS, None, 0.01, 0.01, None) is False


def test_pass_requires_etf_when_pair():
    for etf in (None, "자료 대기", NAN, 0.0, -0.01):
        assert V.judge_pass(FLAGS, True, 0.01, etf, None) is False
    assert V.judge_pass({"knobs": 3, "etf": False, "korea": False}, True, 0.01, None, None) is True   # ETF 대응 없는 테스트
    for bowl in (None, "자료 대기", NAN, 0.0):
        assert V.judge_pass(FLAGS, True, bowl, 0.01, None) is False


def test_pass_requires_kr_when_korea():
    spec = {"knobs": 2, "etf": True, "korea": True}
    for kr in (None, "자료 대기", NAN, 0.0, -1.0):
        assert V.judge_pass(spec, True, 0.01, 0.01, kr) is False
    assert V.judge_pass(spec, True, 0.01, 0.01, 0.01) is True


def test_pass_requires_explicit_bool_flags():
    for spec in ({"knobs": 3}, {"knobs": 3, "etf": None, "korea": None}, {"knobs": 3, "etf": False},
                 {"knobs": 3, "korea": False}, {"knobs": 3, "etf": 0, "korea": False},
                 {"knobs": 3, "etf": False, "korea": "no"}, {"knobs": 3, "etf": 1, "korea": 1}):
        assert V.judge_pass(spec, True, 0.01, 0.01, 0.01) is False
    assert V.judge_pass({"knobs": 3, "etf": False, "korea": False}, True, 0.01, None, None) is True


def test_pass_rejects_bad_spec():
    assert V.judge_pass({"knobs": 4, "etf": True, "korea": False}, True, 0.01, 0.01, None) is False
    assert V.judge_pass({}, True, 0.01, 0.01, None) is False
    assert V.judge_pass(None, True, 0.01, 0.01, None) is False


# ------------------------------------------------------------------ 시도 셈·이름

def test_trial_count_hand_calc():
    cells, neigh = 2 * 3, 2 * 3 * 6                                   # rebal 2 × train 3 = 판 6, 조절값 3개 → 판당 이웃 6 = 36
    assert V.trial_count(cells, neigh, 0) == 42                       # 기록 42줄
    assert V.trial_count(cells, neigh, 678) == 720
    assert V.trial_count(2, 12, 678) == 692                           # 룰: 판 2·이웃 12 = 기록 14줄
    prior = 678                                                       # 실행 전에 읽은 값. 이번 기록 줄을 더한 값(720)을 다시 넘기면 이중 계산
    assert V.trial_count(cells, neigh, prior) != V.trial_count(cells, neigh, V.trial_count(cells, neigh, prior))
    with pytest.raises(ValueError):
        V.trial_count(-1, 0, 0)
    with pytest.raises(ValueError):
        V.trial_count(1, 1, None)


def test_names():
    assert V.cell_name("TK_RULE_1", "M", "all") == "TK_RULE_1_M_all"
    assert V.cell_name("TK_RULE_1", "Q", None) == "TK_RULE_1_Q_rule"
    base = V.cell_name("TK_RULE_1", "M", "all")
    names = V.neighbor_names(base, ["w", "k"])
    assert names == ["TK_RULE_1_M_all_w_lo", "TK_RULE_1_M_all_w_hi", "TK_RULE_1_M_all_k_lo", "TK_RULE_1_M_all_k_hi"]
    with pytest.raises(ValueError):
        V.neighbor_names(base, ["a", "b", "c", "d"])


def test_report_values():
    t = [{"year": 1990, "strat": 0.1, "bench": 0.08, "diff": 0.02, "mdd": -0.2, "swaps": 6},
         {"year": 1991, "strat": 0.0, "bench": 0.05, "diff": -0.05, "mdd": -0.3, "swaps": 12},
         {"year": 1992, "strat": 0.1, "bench": 0.05, "diff": 0.05, "mdd": -0.1, "swaps": 0}]
    r = V.report(t, n_trials=720)
    assert (r["wins"], r["n"]) == (2, 3)
    assert r["median"] == pytest.approx(0.02)
    assert r["worst_year"] == 1991 and r["worst"] == pytest.approx(-0.05)
    assert r["mdd_worst"] == pytest.approx(-0.3)
    assert r["swaps_per_year"] == pytest.approx(2.0)     # (6+12+0) ÷ (3구간 × 3년)
    assert V.report([], n_trials=1)["n"] == 0


# ------------------------------------------------------------------ ⑩ 재학습 일정

DATES = pd.bdate_range("1990-01-01", "2012-12-31")


def test_train_slices_gap_and_lengths():
    for h in (1, 3):
        sl = SC.train_slices(DATES, "y10", h)
        assert sl
        for tr_s, tr_e, pr_s, pr_e in sl:
            assert tr_e < pr_s - pd.DateOffset(months=h) + pd.Timedelta(days=1)        # 틈 = 맞히는 기간
            assert tr_e > pr_s - pd.DateOffset(months=h) - pd.Timedelta(days=7)
            assert pr_s.month == 1 and pr_s.day <= 4 and pr_s == DATES[DATES.year == pr_s.year][0]
            assert pr_e == DATES[DATES.year == pr_s.year][-1]
            assert tr_s >= tr_e - pd.DateOffset(years=10) and tr_s <= tr_e - pd.DateOffset(years=10) + pd.Timedelta(days=7)
    for tr_s, tr_e, pr_s, pr_e in SC.train_slices(DATES, "y5", 1):
        assert tr_e - tr_s > pd.Timedelta(days=365 * 5 - 10) and tr_e - tr_s < pd.Timedelta(days=365 * 5 + 10)
    assert SC.train_slices(DATES, "y10", 3)[0][3].year == SC.train_slices(DATES, "y10", 3)[0][2].year


def test_train_slices_all_needs_15y():
    sl = SC.train_slices(DATES, "all", 1)
    assert sl[0][0] == DATES[0]
    assert all(s[1] - DATES[0] >= pd.Timedelta(days=365.25 * 15 - 7) for s in sl)
    assert sl[0][2].year == 2006                                 # 2005년 예측은 학습 끝(2004-12초)이 15년에 못 미침 → 2006 첫 예측
    assert min(s[2].year for s in SC.train_slices(DATES, "y10", 1)) == 2001
    assert min(s[2].year for s in SC.train_slices(DATES, "y5", 1)) == 1996
    assert [s[2].year for s in sl] == list(range(2006, 2013))
    short = pd.bdate_range("1990-01-01", "2002-12-31")
    assert SC.train_slices(short, "all", 1) == []


def test_train_slices_bad_args():
    with pytest.raises(ValueError):
        SC.train_slices(DATES, "y7", 1)
    with pytest.raises(ValueError):
        SC.train_slices(DATES, "all", 0)
    assert SC.train_slices(pd.DatetimeIndex([]), "all", 1) == []


# ------------------------------------------------------------------ ⑪ ~ ⑯ 자료 읽기

def test_load_drops_sealed_rows():
    rets, fx, dy, meta = load(FakeStore(GOOD), FakeDb(FX, PX), etf=["TEST_ETF"])
    assert meta["missing"] == []
    assert rets.index.max() <= R.LAST and fx.index.max() <= R.LAST and dy.index.max() <= R.LAST
    assert rets.index.max() == D("2025-06-30")
    assert "SPX" in rets.columns and "TEST_ETF" in rets.columns
    assert rets["SPX"].iloc[0] == pytest.approx(0.0011)
    assert (dy.index == rets.index).all()
    june = dy.loc["2025-06"]["SPX"]
    assert june.iloc[0] == pytest.approx(2.4 / 100 / 12 / len(june))   # 월 배당수익률 ÷ 그달 거래일 수


def test_load_etf_adjusted_returns_not_zero_filled():
    rets, _, _, meta = load(FakeStore(GOOD), FakeDb(FX, PX), etf=["TEST_ETF"])
    assert rets["TEST_ETF"].iloc[0] != rets["TEST_ETF"].iloc[0]       # 첫 날은 수익률을 모름 → NaN (0 아님)
    assert rets["TEST_ETF"].iloc[1] == pytest.approx(11.0 / 10.0 - 1)


def test_load_none_name_missing():
    store = FakeStore({**GOOD})
    rets, fx, dy, meta = load(store, FakeDb(FX, PX), ff=["Other_File"], etf=["TEST_ETF"])
    assert meta["missing"] == ["Other_File"]
    assert not any(c.startswith("Other_File") for c in rets.columns)
    assert rets.notna().any().any() and "SPX" in rets.columns
    store2 = FakeStore({"longrun/ie_data.parquet": shiller_long(MONTHS)})            # 시장 파일 자체가 None
    r2, _, d2, m2 = load(store2, FakeDb(FX, PX), etf=["TEST_ETF"])
    assert MKT in m2["missing"] and "SPX" not in r2.columns
    store3 = FakeStore({f"ff/{MKT}.parquet": ff_long(DAYS)})                          # 실러 표 None
    r3, _, d3, m3 = load(store3, FakeDb(FX, PX))
    assert m3["missing"] == ["ie_data"] and d3.empty


def test_load_store_exceptions_are_missing():
    r, _, _, m = load(FakeStore(GOOD, boom=[f"ff/{MKT}.parquet"]), FakeDb(FX, PX))
    assert m["missing"] == [MKT] and "SPX" not in r.columns
    r, _, d, m = load(FakeStore(GOOD, boom=["longrun/ie_data.parquet"]), FakeDb(FX, PX))
    assert m["missing"] == ["ie_data"] and d.empty and "SPX" in r.columns
    r, _, d, m = load(FakeStore(GOOD, boom=["ff/Other.parquet"]), FakeDb(FX, PX), ff=["Other"])
    assert m["missing"] == ["Other"]


def test_load_missing_fx_and_ticker():
    rets, fx, dy, meta = load(FakeStore(GOOD), FakeDb([], PX), etf=["TEST_ETF", "NOPE"])
    assert sorted(meta["missing"]) == ["DEXKOUS", "NOPE"]
    assert fx.empty and "NOPE" not in rets.columns and "TEST_ETF" in rets.columns
    assert "NOPE" not in dy.columns or dy["NOPE"].isna().all()


def test_load_fx_aligned_to_return_calendar():
    skip = D("2025-06-10")
    fx_rows = [(d.date(), 1300.0 + i) for i, d in enumerate(DAYS) if d not in (skip, D("2025-06-11"))]
    fx_rows = fx_rows[::-1] + fx_rows[:1]                       # 역순·중복
    rets, fx, _, meta = load(FakeStore(GOOD), FakeDb(fx_rows, PX))
    assert meta["missing"] == []
    assert list(fx.index) == list(rets.index)                   # 수익 달력 전체에 값
    assert not fx.isna().any()
    assert fx[skip] == fx[D("2025-06-09")] and fx[D("2025-06-11")] == fx[D("2025-06-09")]   # 직전 관측 이월


def test_load_fx_not_covering_calendar_is_missing():
    late = [(D("2025-06-20").date(), 1300.0)]                   # 첫 관측이 달력 앞쪽 날보다 늦음
    _, _, _, m = load(FakeStore(GOOD), FakeDb(late, PX))
    assert "DEXKOUS" in m["missing"]
    stale = [(D("2025-06-02").date(), 1300.0)]                  # 한참 전 값 하나뿐 → 이월 한도 넘음
    _, _, _, m = load(FakeStore(GOOD), FakeDb(stale, PX))
    assert "DEXKOUS" in m["missing"]
    bad = [(d.date(), 0.0) for d in DAYS]
    _, _, _, m = load(FakeStore(GOOD), FakeDb(bad, PX))
    assert "DEXKOUS" in m["missing"]


def test_load_no_conn_marks_db_items_missing():
    rets, fx, dy, meta = load(FakeStore(GOOD), None, etf=["TEST_ETF"])
    assert sorted(meta["missing"]) == ["DEXKOUS", "TEST_ETF"]
    assert fx.empty and "TEST_ETF" not in rets.columns


def test_load_db_exception_is_missing():
    rets, fx, dy, meta = load(FakeStore(GOOD), FakeDb(FX, PX, boom=True), etf=["TEST_ETF"])
    assert sorted(meta["missing"]) == ["DEXKOUS", "TEST_ETF"]
    assert fx.empty and "TEST_ETF" not in rets.columns


def test_load_sealed_only_file_is_missing():
    late = [D("2025-07-01") + pd.Timedelta(days=i) for i in range(1, 5)]
    store = FakeStore({f"ff/{MKT}.parquet": ff_long(late), "longrun/ie_data.parquet": shiller_long(MONTHS),
                       "ff/Late.parquet": ff_long(late)})
    rets, fx, dy, meta = load(store, FakeDb(FX, PX), ff=["Late"])
    assert MKT in meta["missing"] and "Late" in meta["missing"]
    assert rets.empty or rets.index.max() <= R.LAST
    store2 = FakeStore({f"ff/{MKT}.parquet": ff_long(DAYS), "longrun/ie_data.parquet": shiller_long([D("2025-08-01")])})
    _, _, d2, m2 = load(store2, FakeDb(FX, PX))
    assert "ie_data" in m2["missing"] and d2.empty
    _, fx3, _, m3 = load(FakeStore(GOOD), FakeDb([(D("2025-08-01").date(), 1300.0)], PX))
    assert "DEXKOUS" in m3["missing"] and fx3.empty


def test_load_shiller_coverage_gap_is_missing():
    store = FakeStore({f"ff/{MKT}.parquet": ff_long(DAYS), "longrun/ie_data.parquet": shiller_long([D("2025-05-01")])})
    _, _, dy, meta = load(store, FakeDb(FX, PX))
    assert any(m.startswith("ie_data") for m in meta["missing"])             # 5월만 있어 6월 날들에 값 없음 → 모름은 실패
    assert dy.empty


# ------------------------------------------------------------------ 줄은 있으나 쓸 수 없는 자료 (수정 2회차)

def test_load_etf_rows_without_usable_returns_are_missing():
    d = [x.date() for x in DAYS]
    weekend = [x.date() for x in pd.date_range("2025-06-07", "2025-06-29") if x.dayofweek >= 5]
    bad = {
        "T_NULL": [(x, None) for x in d],                                        # 수정 종가 모두 null
        "T_ONE": [(d[0], 10.0)],                                                 # 줄 하나 → 수익 0개
        "T_BAD": [(d[0], 10.0), (d[1], None), (d[2], 0.0), (d[3], -1.0), (d[4], float("inf")),
                  (d[5], "abc"), (d[6], NAN)],                                    # 유효 가격 하나 + 무효 가격
        "T_SEAL": [(D("2025-06-30").date(), 10.0), (D("2025-07-01").date(), 11.0)],   # 봉인 앞·뒤 한 줄씩
        "T_OFFCAL": [(x, 10.0 + i) for i, x in enumerate(weekend)],              # 수익이 모두 SPX 달력 밖
        "T_INFRET": [(d[0], 1e-300), (d[1], 1e300)],                             # 계산 뒤 inf 수익
    }
    px = [("TEST_ETF", x, p) for _, x, p in PX] + [(t, x, p) for t, rows in bad.items() for x, p in rows]
    for order in (["TEST_ETF", *bad], [*bad, "TEST_ETF"][::-1]):
        rets, _, dy, meta = load(FakeStore(GOOD), FakeDb(FX, px), etf=order)
        assert meta["missing"] == sorted(bad)
        for t in bad:
            assert t not in rets.columns and t not in dy.columns
        assert "TEST_ETF" in rets.columns and "TEST_ETF" in dy.columns and "SPX" in rets.columns
        assert rets["TEST_ETF"].iloc[1] == pytest.approx(11.0 / 10.0 - 1)


def test_load_etf_zero_return_is_valid():
    px = [("TEST_ETF", DAYS[0].date(), 10.0), ("TEST_ETF", DAYS[1].date(), 10.0)]
    rets, _, _, meta = load(FakeStore(GOOD), FakeDb(FX, px), etf=["TEST_ETF"])
    assert meta["missing"] == []
    assert rets["TEST_ETF"].iloc[1] == 0.0 and rets["TEST_ETF"].iloc[2:].isna().all()   # 뒤는 모름(0으로 안 채움)


def test_load_etf_unordered_rows_same_returns():
    a, _, _, _ = load(FakeStore(GOOD), FakeDb(FX, PX), etf=["TEST_ETF"])
    b, _, _, m = load(FakeStore(GOOD), FakeDb(FX, PX[::-1] + PX[:3]), etf=["TEST_ETF"])
    assert m["missing"] == []
    pd.testing.assert_series_equal(a["TEST_ETF"], b["TEST_ETF"])


def _ff_rows(days, series_vals, section="S"):
    return pd.DataFrame([(section, "D", d, s, v(i) if callable(v) else v)
                         for i, d in enumerate(days) for s, v in series_vals.items()],
                        columns=["section", "freq", "date", "series", "value"])


def test_load_spx_and_bowl_without_finite_values_are_missing():
    odd = lambda i: 0.001 if i % 2 else NAN                    # noqa: E731
    even = lambda i: NAN if i % 2 else 0.0001                  # noqa: E731
    disjoint = _ff_rows(DAYS, {"Mkt-RF": odd, "RF": even})     # 두 계열 날짜가 엇갈려 합이 전부 NaN
    r, _, _, m = load(FakeStore({**GOOD, f"ff/{MKT}.parquet": disjoint}), FakeDb(FX, PX))
    assert MKT in m["missing"] and "SPX" not in r.columns
    gap = _ff_rows(DAYS, {"Mkt-RF": 0.001, "RF": lambda i: NAN if i == 5 else 0.0001})   # 달력 중간 하루 SPX 모름
    r, _, _, m = load(FakeStore({**GOOD, f"ff/{MKT}.parquet": gap}), FakeDb(FX, PX))
    assert MKT in m["missing"] and "SPX" not in r.columns
    bowl = _ff_rows(DAYS, {"Hi": 0.002, "Lo": float("inf"), "Gone": NAN}, section="Value Weight Returns")
    r, _, dy, m = load(FakeStore({**GOOD, "ff/Bowl.parquet": bowl}), FakeDb(FX, PX), ff=["Bowl"])
    assert m["missing"] == ["Bowl/Gone", "Bowl/Lo"]
    assert "Bowl/Lo" not in r.columns and "Bowl/Gone" not in r.columns and "Bowl/Lo" not in dy.columns
    assert "Bowl/Hi" in r.columns and r["Bowl/Hi"].iloc[0] == pytest.approx(0.002) and "SPX" in r.columns


def test_load_fx_carry_boundaries():
    def rows(drop=(), add=()):
        return [(d.date(), 1300.0) for d in DAYS if d not in drop] + [(x.date(), v) for x, v in add]
    hole = [d for d in DAYS if D("2025-06-09") <= d <= D("2025-06-16")]           # 직전 관측 06-06(금)
    _, fx, _, m = load(FakeStore(GOOD), FakeDb(rows(hole), PX))                    # 06-16 - 06-06 = 10일 → 이월
    assert m["missing"] == [] and fx[D("2025-06-16")] == 1300.0
    _, fx, _, m = load(FakeStore(GOOD), FakeDb(rows(hole + [D("2025-06-17")]), PX))  # 06-17 - 06-06 = 11일 → 모름
    assert "DEXKOUS" in m["missing"] and fx.empty
    _, fx, _, m = load(FakeStore(GOOD), FakeDb(rows([D("2025-06-09")], [(D("2025-06-07"), 1500.0)]), PX))
    assert m["missing"] == [] and fx[D("2025-06-09")] == 1500.0                    # 주말 관측은 다음 거래일에(과거 값)
    _, fx, _, m = load(FakeStore(GOOD), FakeDb(rows([D("2025-06-02")]), PX))       # 첫날엔 미래 관측뿐 → 역채움 안 함
    assert "DEXKOUS" in m["missing"] and fx.empty
    _, fx, _, m = load(FakeStore(GOOD), FakeDb(rows([D("2025-06-12")], [(D("2025-06-12"), float("inf"))]), PX))
    assert "DEXKOUS" in m["missing"] and fx.empty


def test_load_shiller_nonfinite_is_missing():
    months = shiller_long(MONTHS)
    months.loc[(months["date"] == D("2025-06-01")) & (months["series"] == "P"), "value"] = 0.0   # D/P = inf
    _, _, dy, m = load(FakeStore({**GOOD, "longrun/ie_data.parquet": months}), FakeDb(FX, PX))
    assert any(x.startswith("ie_data") for x in m["missing"]) and dy.empty


# ------------------------------------------------------------------ windows3.table (합성)

def test_windows_table_synthetic():
    from quant.lab.household import Costs5
    idx = pd.bdate_range("2009-12-01", "2013-02-28").drop(D("2010-01-01"))
    rets = pd.DataFrame(0.0, index=idx, columns=["SPX", "A"])
    rets["A"] = 0.0005
    fx = pd.Series(1.0, index=idx)
    kinds = {"A": "us_stock"}
    t = W3.table(rets, fx, None, [2009, 2010, 2011], lambda d: {"SPX": 0.0, "A": 1.0}, 0, 1, "M", kinds.get,
                 costs=Costs5(0.0, 0.0, 0.0), fee_gap=0.0)
    assert [r["year"] for r in t] == [2010]                       # 2009·2011 구간은 자료가 모자라 빠짐
    r = t[0]
    assert r["bench"] == pytest.approx(0.0, abs=1e-9) and r["strat"] > 0 and r["diff"] == pytest.approx(r["strat"])
    assert r["mdd"] <= 0 and r["swaps"] == 0
