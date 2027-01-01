"""새 기준 공통 틀 넓히기 ①(A~F): extra_load·fit(train_data, knobs, ctx)·학습 길이 시작점·보유 목록·R2 ETF 가격·한국 열은 한국 확인에만.
합성 값·가짜 저장소·가짜 연결만 — 인터넷·DB 없음."""
import numpy as np
import pandas as pd
import pytest

from quant.lab.track import data as TD
from quant.lab.track import rules as R
from quant.lab.track import run as TR
from quant.lab.track import schedule as SC
from quant.lab.track import spec as SP
from tests import test_track_run as TRN
from tests import test_track_verdict as TV
from tests.test_track_book import D, IDX, E10, S10, frame, run as book_run

FakeConn, FakeStore = TRN.FakeConn, TRN.FakeStore


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.delenv("TK_RERUN", raising=False)
    monkeypatch.setattr(SP, "REGISTRY", {})


def run(conn, store, ids, stage, tmp_path):
    return TRN.run(conn, store, ids, stage, tmp_path)


# ---------------------------------------------------------------- A. extra_load

def extra_tab(idx, nan=False, col="m1"):
    v = np.full(len(idx), np.nan) if nan else np.linspace(0.0, 1.0, len(idx))
    return pd.DataFrame({col: v}, index=idx)


def test_disc_runs_without_extra_load_unchanged(monkeypatch, tmp_path):
    seen = []

    def score(d, data, knobs, model):
        seen.append(sorted(data))
        return TRN.score_spx(d, data, knobs, model)
    TRN.register(monkeypatch, TRN.mk(score=score))
    TRN.patch_load(monkeypatch, TRN.disc_frame())
    assert run(FakeConn(), FakeStore(), ["TK_RULE_1"], "disc", tmp_path) == 0
    assert seen and all(s == ["div", "fx", "rets"] for s in seen)


def test_extra_load_failure_waits_disc_and_oos(monkeypatch, tmp_path):
    def boom(conn, store):
        raise RuntimeError("읽기 실패(가짜)")
    for bad in (boom, lambda c, s: ({}, ["가짜표"]), lambda c, s: None):
        TRN.register(monkeypatch, TRN.oos_spec(extra_load=bad))
        TRN.patch_load(monkeypatch, TRN.oos_frame())
        n = TRN.calls_counter(monkeypatch, SP.REGISTRY["TK_RULE_1"])
        conn, store = FakeConn(), FakeStore(disc=TRN.prom_json())
        assert run(conn, store, ["TK_RULE_1"], "oos", tmp_path) == 0
        assert conn.rows == [] and n["n"] == 0 and "lab/track/TK_RULE_1/oos.json" not in store.puts
        conn2, store2 = FakeConn(), FakeStore()
        TRN.patch_load(monkeypatch, TRN.disc_frame())
        assert run(conn2, store2, ["TK_RULE_1"], "disc", tmp_path) == 0
        assert conn2.rows == [] and store2.puts == {}
        assert "자료 대기" in (tmp_path / "track-TK_RULE_1-disc.md").read_text(encoding="utf-8")


def test_extra_load_malformed_is_missing(monkeypatch, tmp_path):
    for got in (({"x": "표아님"}, []), ("틀림", []), (None, [])):
        TRN.register(monkeypatch, TRN.mk(extra_load=lambda c, s, g=got: g))
        TRN.patch_load(monkeypatch, TRN.disc_frame())
        conn = FakeConn()
        assert run(conn, FakeStore(), ["TK_RULE_1"], "disc", tmp_path) == 0
        assert conn.rows == []


def test_extra_all_nan_table_is_missing(monkeypatch, tmp_path):
    frame_ = TRN.disc_frame()
    idx = frame_[0].index
    TRN.register(monkeypatch, TRN.mk(extra_load=lambda c, s: ({"macro": extra_tab(idx, nan=True), "ok": extra_tab(idx)}, [])))
    TRN.patch_load(monkeypatch, frame_)
    conn = FakeConn()
    assert run(conn, FakeStore(), ["TK_RULE_1"], "disc", tmp_path) == 0
    assert conn.rows == []
    assert "macro" in (tmp_path / "track-TK_RULE_1-disc.md").read_text(encoding="utf-8")
    TRN.register(monkeypatch, TRN.mk(extra_load=lambda c, s: ({"macro": pd.DataFrame(), "ok": extra_tab(idx)}, [])))
    assert run(conn, FakeStore(), ["TK_RULE_1"], "disc", tmp_path) == 0 and conn.rows == []


def test_extra_numeric_or_non_date_index_is_missing(monkeypatch, tmp_path):
    idx = TRN.disc_frame()[0].index
    n = len(idx)
    good = extra_tab(idx)
    bads = {
        "range": pd.DataFrame({"date": idx, "m1": np.linspace(0, 1, n)}),                       # 날짜가 열, 색인은 기본 정수
        "float": pd.DataFrame({"m1": np.linspace(0, 1, n)}, index=np.arange(n, dtype=float)),
        "bool": pd.DataFrame({"m1": [1.0, 2.0]}, index=[True, False]),
        "text": pd.DataFrame({"m1": [1.0, 2.0]}, index=["가짜", "날짜아님"]),
        "nat": pd.DataFrame({"m1": [1.0, 2.0]}, index=pd.DatetimeIndex([pd.NaT, idx[0]])),
        "series": pd.Series(np.linspace(0, 1, n)),
    }
    for name, bad in bads.items():
        TRN.register(monkeypatch, TRN.mk(extra_load=lambda c, s, b=bad: ({"macro": b, "ok": good}, [])))
        TRN.patch_load(monkeypatch, TRN.disc_frame())
        conn = FakeConn()
        assert run(conn, FakeStore(), ["TK_RULE_1"], "disc", tmp_path) == 0, name
        assert conn.rows == [], name
        assert "macro" in (tmp_path / "track-TK_RULE_1-disc.md").read_text(encoding="utf-8"), name


def test_extra_string_date_index_is_read_and_cut(monkeypatch, tmp_path):
    idx = pd.date_range("1996-12-01", "2025-08-31", freq="D")
    t = extra_tab(idx)
    t.index = [d.strftime("%Y-%m-%d") for d in idx]
    seen = {}

    def score(d, data, knobs, model):
        seen["last"], seen["type"] = data["macro"].index.max(), type(data["macro"].index)
        return TRN.score_spx(d, data, knobs, model)
    TRN.register(monkeypatch, TRN.mk(score=score, extra_load=lambda c, s: ({"macro": t}, [])))
    TRN.patch_load(monkeypatch, TRN.disc_frame())
    assert run(FakeConn(), FakeStore(), ["TK_RULE_1"], "disc", tmp_path) == 0
    assert seen["last"] == D("2025-06-30") and seen["type"] is pd.DatetimeIndex


def test_extra_rows_after_last_are_cut(monkeypatch, tmp_path):
    idx = pd.date_range("1996-12-01", "2025-08-31", freq="D")
    seen = {}

    def score(d, data, knobs, model):
        seen["last"], seen["fx"] = data["macro"].index.max(), data["fx"].index.max()
        return TRN.score_spx(d, data, knobs, model)
    TRN.register(monkeypatch, TRN.mk(score=score, extra_load=lambda c, s: ({"macro": extra_tab(idx)}, [])))
    TRN.patch_load(monkeypatch, TRN.disc_frame())
    assert run(FakeConn(), FakeStore(), ["TK_RULE_1"], "disc", tmp_path) == 0
    assert seen["last"] == D("2025-06-30")                               # 06-30은 남고 07-01 뒤는 없음


# ---------------------------------------------------------------- B. fit 계약

def test_fit_gets_tables_cut_at_train_end_and_ctx(monkeypatch, tmp_path):
    rets, fx, div = TRN.synth("1980-01-01", "1999-12-31")
    idx = rets.index
    calls = []

    def fit(train_data, knobs, ctx):
        calls.append((train_data, ctx))
        return {"y": ctx["tr_e"]}

    def score(d, data, knobs, model):
        assert model is not None and model["y"] < d                       # 그날 앞 학습 끝 날의 모델
        return {"SPX": 0.5, TRN.BOWL: 0.9}
    spec = TRN.mk("TK_ML_1", "ml", train=("all",), fit=fit, score=score, first_year=1997,
                  extra_load=lambda c, s: ({"macro": extra_tab(idx)}, []), feature_start=lambda sd: D("1980-01-01"))
    TRN.register(monkeypatch, spec)
    TRN.patch_load(monkeypatch, (rets, fx, div))
    assert run(FakeConn(), FakeStore(), ["TK_ML_1"], "disc", tmp_path) == 0
    assert calls
    for train_data, ctx in calls:
        assert set(train_data) == {"rets", "fx", "div", "macro"}
        for name, t in train_data.items():
            assert t.index.max() <= ctx["tr_e"], name                     # 모든 표의 마지막 날 ≤ 학습 끝 날
        assert train_data["rets"].index.max() == ctx["tr_e"]              # 학습 끝 날은 포함
        assert {"rebal", "h", "train", "feature_start"} <= set(ctx)
        assert ctx["h"] == (1 if ctx["rebal"] == "M" else 3) and ctx["train"] == "all" and ctx["feature_start"] == D("1980-01-01")
    assert {c["rebal"] for _, c in calls} == {"M", "Q"}
    first = min(c["tr_e"] for _, c in calls)
    assert first >= D("1980-01-01") + pd.DateOffset(years=15)            # 학습 길이는 feature_start부터 셈


# ---------------------------------------------------------------- C. 학습 길이 시작점

def test_train_slices_feature_start_delays_all_and_default_unchanged():
    dates = pd.bdate_range("1990-01-01", "2012-12-31")
    base = SC.train_slices(dates, "all", 1)
    assert SC.train_slices(dates, "all", 1, None) == base
    late = SC.train_slices(dates, "all", 1, D("1995-01-01"))
    assert late[0][2].year == base[0][2].year + 5                       # 15년을 1995부터 세므로 5년 늦음
    assert late[0][0].year == 1995
    assert SC.train_slices(dates, "y10", 1, D("1995-01-01"))[0][2].year == SC.train_slices(dates, "y10", 1)[0][2].year + 5


def test_train_slices_feature_start_after_all_dates():
    dates = pd.bdate_range("1990-01-01", "2012-12-31")
    assert SC.train_slices(dates, "y5", 1, D("2030-01-01")) == []


# ---------------------------------------------------------------- D. 보유 목록

def test_decide_receives_held_list():
    rets = frame(IDX, ["A", "B"])
    seen = {}

    def decide(d, held):
        seen[d] = list(held)
        return {"SPX": 0, "A": 3 if d < D("2011-01-01") else -1, "B": 2}
    book_run(rets, decide, 0, 1)
    assert seen[D("2009-12-31")] == [] and seen[D("2010-12-31")] == ["A"]
    assert seen[D("2011-03-31")] == ["B"]


def test_decide_one_arg_still_works():
    rets = frame(IDX, ["A", "B"], {("2011-03-31", "A"): 0.01})
    one = book_run(rets, lambda d: {"SPX": 0, "A": 3, "B": 2}, 0, 1)
    two = book_run(rets, lambda d, held: {"SPX": 0, "A": 3, "B": 2}, 0, 1)
    star = book_run(rets, lambda *a: {"SPX": 0, "A": 3, "B": 2}, 0, 1)
    assert one["liq"] == two["liq"] == star["liq"]


def test_score_gets_held_when_it_takes_five_args(monkeypatch, tmp_path):
    seen = []

    def score(d, data, knobs, model, held):
        seen.append(list(held))
        return TRN.score_bowl(d, data, knobs, model)
    TRN.register(monkeypatch, TRN.mk(score=score))
    TRN.patch_load(monkeypatch, TRN.disc_frame())
    assert run(FakeConn(), FakeStore(), ["TK_RULE_1"], "disc", tmp_path) == 0
    assert [] in seen and any(h for h in seen)


# ---------------------------------------------------------------- E. R2 ETF 가격

R2_PX = pd.DataFrame({"date": list(TV.DAYS), "close": 1.0, "adj_close": [20.0 + i for i in range(len(TV.DAYS))]})
R2_KEY = "us/etf_shares/px/R2ETF.parquet"


def test_etf_missing_in_db_read_from_r2():
    store = TV.FakeStore({**TV.GOOD, R2_KEY: R2_PX})
    rets, _, _, meta = TV.load(store, TV.FakeDb(TV.FX, TV.PX), etf=["TEST_ETF", "R2ETF"])
    assert "R2ETF" not in meta["missing"] and "TEST_ETF" in rets.columns
    assert rets["R2ETF"].iloc[1] == pytest.approx(21.0 / 20.0 - 1)
    assert rets["TEST_ETF"].iloc[1] == pytest.approx(11.0 / 10.0 - 1)      # DB에 있는 것은 DB 그대로


def test_etf_missing_in_db_and_r2_is_missing():
    rets, _, _, meta = TV.load(TV.FakeStore(TV.GOOD), TV.FakeDb(TV.FX, TV.PX), etf=["TEST_ETF", "NOPE"])
    assert "NOPE" in meta["missing"] and "NOPE" not in rets.columns


def test_etf_r2_read_failure_is_missing():
    for store in (TV.FakeStore({**TV.GOOD, R2_KEY: R2_PX}, boom=[R2_KEY]),
                  TV.FakeStore({**TV.GOOD, R2_KEY: R2_PX.drop(columns=["adj_close"])}),
                  TV.FakeStore({**TV.GOOD, R2_KEY: R2_PX.iloc[0:0]}),
                  TV.FakeStore({**TV.GOOD, R2_KEY: R2_PX.assign(adj_close=float("nan"))})):
        rets, _, _, meta = TV.load(store, TV.FakeDb(TV.FX, TV.PX), etf=["R2ETF"])
        assert "R2ETF" in meta["missing"] and "R2ETF" not in rets.columns


def test_ledger_only_schd_r2_unreadable_is_missing_not_short_db():
    px = TV.PX + [("SCHD", d.date(), 30.0 + i) for i, d in enumerate(TV.DAYS)]          # DB에는 짧은 SCHD 값이 있다
    key = "us/etf_shares/px/SCHD.parquet"
    rets, _, _, meta = TV.load(TV.FakeStore(TV.GOOD), TV.FakeDb(TV.FX, px), etf=["SCHD"])   # R2 파일 없음
    assert "SCHD" in meta["missing"] and "SCHD" not in rets.columns
    rets, _, _, meta = TV.load(TV.FakeStore({**TV.GOOD, key: R2_PX}), TV.FakeDb(TV.FX, px), etf=["SCHD"])
    assert "SCHD" not in meta["missing"] and rets["SCHD"].iloc[1] == pytest.approx(21.0 / 20.0 - 1)   # R2 값 그대로


def test_etf_r2_rows_after_last_are_cut():
    late = pd.DataFrame({"date": [D("2025-07-01"), D("2025-07-02")], "close": 1.0, "adj_close": [10.0, 11.0]})
    rets, _, _, meta = TV.load(TV.FakeStore({**TV.GOOD, R2_KEY: late}), TV.FakeDb(TV.FX, TV.PX), etf=["R2ETF"])
    assert "R2ETF" in meta["missing"]                                      # 봉인 뒤 줄만 있으면 모름


# ---------------------------------------------------------------- F. 한국 열은 한국 확인에만

def test_korea_column_only_in_korea_check(monkeypatch, tmp_path):
    kr, kd = TRN.kr_frames()
    seen = {"us": [], "kr": []}

    def score(d, data, knobs, model):
        key = "kr" if "KRX" in data["rets"].columns else "us"
        seen[key].append(("KRX" in data["div"].columns, d.year))
        return TRN.score_bowl(d, data, knobs, model)
    TRN.register(monkeypatch, TRN.oos_spec(korea=True, kr_load=lambda c, st: (kr, kd, []), score=score))
    TRN.patch_load(monkeypatch, TRN.oos_frame())
    conn, store = FakeConn(), FakeStore(disc=TRN.prom_json())
    assert run(conn, store, ["TK_RULE_1"], "oos", tmp_path) == 0
    assert seen["us"] and seen["kr"] and all(has is False for has, _ in seen["us"])    # 미국 그릇·ETF 판: 한국 열 없음
    assert all(has is True for has, _ in seen["kr"])                                  # 한국 확인: 있음
    assert store.puts["lab/track/TK_RULE_1/oos.json"]["cells"]["TK_RULE_1_M_rule"]["kr"] is not None
