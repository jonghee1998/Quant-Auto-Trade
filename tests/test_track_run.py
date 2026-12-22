"""새 기준 트랙 테스트 틀(spec·run). 합성 값·가짜 저장소·가짜 연결만 — 인터넷·DB 없음."""
import json
import re
import sys

import numpy as np
import pandas as pd
import pytest

from quant.lab.track import data as TD
from quant.lab.track import rules as R
from quant.lab.track import run as TR
from quant.lab.track import spec as SP

BOWL = "FF/A"                      # 가짜 그릇 열
ETF = "TESTETF"


class FakeStore:
    def __init__(self, disc=None, raise_get=False):
        self.puts, self.disc, self.raise_get = {}, disc, raise_get

    def get_json(self, key, default=None):
        if self.raise_get:
            raise RuntimeError("읽기 실패(가짜)")
        if key.endswith("disc.json"):
            return self.disc if self.disc is not None else default
        return self.puts.get(key, default)

    def put_json(self, key, obj):
        self.puts[key] = obj


class FakeCur:
    def __init__(self, db):
        self.db, self.rows = db, []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        s = " ".join(sql.split())
        if s.startswith("insert into experiments"):
            self.db.rows.append({"strategy": params[0], "params": json.loads(params[2]), "period": params[3], "code_version": params[5], "metrics": json.loads(params[6]), "final": params[7]})
        elif s.startswith("select distinct strategy"):
            pre = params[0][:-1].replace("!_", "_")
            self.rows = [(x,) for x in sorted({r["strategy"] for r in self.db.rows if r["strategy"].startswith(pre)})]
        elif "count(*)" in s:
            self.rows = [(sum(1 for r in self.db.rows if not r["final"] and not r["strategy"].endswith("_LOCK")),)]
        elif s.startswith("select strategy, hypothesis"):
            self.rows = [(r["strategy"], "", r["params"], r["period"], "", "", r["metrics"], r["final"], 1, None) for r in self.db.rows]
        else:
            raise AssertionError(f"모르는 SQL: {s[:40]}")

    def fetchall(self):
        return list(self.rows)

    def fetchone(self):
        return self.rows[0]


class FakeConn:
    def __init__(self):
        self.rows = []

    def cursor(self):
        return FakeCur(self)

    def commit(self):
        pass

    def locks(self):
        return [r["strategy"] for r in self.rows if r["strategy"].endswith("_LOCK")]

    def results(self, period=None):
        return [r for r in self.rows if not r["strategy"].endswith("_LOCK") and (period is None or r["period"] == period)]


def score_spx(d, data, knobs, model):
    """늘 SPX를 고르는 무작위 점수(그릇은 SPX보다 낮게)."""
    rng = np.random.default_rng(d.toordinal())
    return {"SPX": 0.5, BOWL: float(rng.uniform(0.0, 0.4))}


def score_bowl(d, data, knobs, model):
    return {"SPX": 0.1, BOWL: 0.9}


def mk(id_="TK_RULE_1", track="rule", train=None, score=score_spx, **kw):
    k = dict(id=id_, track=track, name="가짜", hypothesis="가짜 가설", universe="bowl", n_e=2, n_s=0,
             knobs={"a": (2, 1, 3), "b": (5, 4, 6), "c": (0.5, 0.4, 0.6)}, score=score, train=train,
             ff_names=["FF"], needs_data=["FF"], first_year=1997)
    k.update(kw)
    return SP.TestSpec(**k)


def synth(start, end, bowl_drift=0.0002, with_etf=False, seed=1):
    idx = pd.bdate_range(start, end)
    rng = np.random.default_rng(seed)
    cols = {"SPX": rng.normal(0.0003, 0.008, len(idx)), BOWL: rng.normal(bowl_drift, 0.009, len(idx))}
    if with_etf:
        cols[ETF] = rng.normal(bowl_drift, 0.009, len(idx))
        cols["SPY"] = cols["SPX"] + rng.normal(0, 0.0005, len(idx))
    rets = pd.DataFrame(cols, index=idx)
    div = pd.DataFrame(0.0, index=idx, columns=rets.columns)
    return rets, pd.Series(1300.0, index=idx), div


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.delenv("TK_RERUN", raising=False)
    monkeypatch.setattr(SP, "REGISTRY", {})


def register(monkeypatch, spec):
    SP.REGISTRY[spec.id] = spec
    return spec


def patch_load(monkeypatch, frame, missing=(), calls=None):
    rets, fx, div = frame

    def load(conn, store, ff, etf):
        if calls is not None:
            calls.append((list(ff), list(etf)))
        return rets, fx, div, {"missing": list(missing), "sha": {"FF": "abcdef0123"}, "last": "2025-06-30"}
    monkeypatch.setattr(TD, "load", load)


DISC_FRAME = None


def disc_frame():
    global DISC_FRAME
    if DISC_FRAME is None:
        DISC_FRAME = synth("1996-12-01", "1999-12-31")
    return DISC_FRAME


def run(conn, store, ids, stage, tmp_path, logs=None):
    return TR.run(conn, store, ids, stage, "t", tmp_path, (logs.append if logs is not None else (lambda s: None)))


# ---------------------------------------------------------------- 틀

def test_registry_modules_import_cleanly():
    import importlib
    real = importlib.reload(SP)               # 다시 불러와도 순환 import 없이 끝난다(등록은 tests14가 처음 불러올 때 한 번)
    assert isinstance(real.REGISTRY, dict)
    assert callable(TR.run)


def test_knobs_over_three_rejected():
    with pytest.raises(ValueError):
        mk(knobs={k: (1, 0, 2) for k in "abcd"})


def test_variants_and_neighbors_counts():
    s = mk("TK_ETC_1", "etc", train=("all", "y10", "y5"))
    cells = SP.variants(s)
    assert len(cells) == 6 and len({c for c in cells}) == 6
    assert all(len(SP.neighbors(s, c)) == 6 for c in cells)
    r = mk()
    assert SP.variants(r) == [("M", None), ("Q", None)]
    assert len(SP.neighbors(r, ("M", None))) == 6
    assert SP.neighbors(mk(knobs={}), ("M", None)) == []
    nb = SP.neighbors(r, ("M", None))[0]
    assert nb["knob"] == "a" and nb["side"] == "lo" and nb["values"] == {"a": 1, "b": 5, "c": 0.5}


# ---------------------------------------------------------------- ① disc 줄 수·이름

def test_disc_records_cells_plus_neighbors(monkeypatch, tmp_path):
    s = register(monkeypatch, mk("TK_ETC_1", "etc", train=("all", "y10", "y5")))
    patch_load(monkeypatch, disc_frame())
    conn, store = FakeConn(), FakeStore()
    assert run(conn, store, ["TK_ETC_1"], "disc", tmp_path) == 0
    rows = conn.results()
    assert len(rows) == 42 and conn.locks() == []
    assert {r["period"] for r in rows} == {"disc"}
    pat = re.compile(r"^TK_ETC_1_(M|Q)_(all|y10|y5)(_(a|b|c)_(lo|hi))?$")
    assert all(pat.match(r["strategy"]) for r in rows) and not any("TK_TK_" in r["strategy"] for r in rows)
    assert len({r["strategy"] for r in rows}) == 42
    js = store.puts["lab/track/TK_ETC_1/disc.json"]
    assert len(js["cells"]) == 6 and all(len(c["neighbors"]) == 6 for c in js["cells"].values())
    assert js["n_trials"] == 42 + js["prior_trials"] and js["prior_trials"] == TR.DOC_TRIALS   # 기록 뒤 다시 세지 않음
    assert (tmp_path / "track-TK_ETC_1-disc.md").exists()


def test_disc_rule_spec_records_14_lines(monkeypatch, tmp_path):
    register(monkeypatch, mk())
    patch_load(monkeypatch, disc_frame())
    conn, store = FakeConn(), FakeStore()
    assert run(conn, store, ["TK_RULE_1"], "disc", tmp_path) == 0
    names = [r["strategy"] for r in conn.results()]
    assert len(names) == 14 and "TK_RULE_1_M_rule" in names and "TK_RULE_1_Q_rule_c_hi" in names
    assert store.puts["lab/track/TK_RULE_1/disc.json"]["n_trials"] == 14 + TR.DOC_TRIALS


def test_disc_data_wait_writes_nothing(monkeypatch, tmp_path):
    register(monkeypatch, mk())
    patch_load(monkeypatch, disc_frame(), missing=["FF"])
    conn, store = FakeConn(), FakeStore()
    assert run(conn, store, ["TK_RULE_1"], "disc", tmp_path) == 0
    assert conn.rows == [] and store.puts == {}


def test_disc_run_error_is_recorded_and_not_promising(monkeypatch, tmp_path):
    def boom(d, data, knobs, model):
        raise RuntimeError("점수 실패(가짜)")
    register(monkeypatch, mk(score=boom))
    patch_load(monkeypatch, disc_frame())
    conn, store = FakeConn(), FakeStore()
    assert run(conn, store, ["TK_RULE_1"], "disc", tmp_path) == 3
    assert len(conn.results()) == 14 and all(r["metrics"]["error"] == "RuntimeError" for r in conn.results())
    assert store.puts["lab/track/TK_RULE_1/disc.json"]["promising"] is False
    assert store.puts["lab/track/TK_RULE_1/disc.json"]["complete"] is False


# ---------------------------------------------------------------- ②~⑥ oos

def prom_json(sid="TK_RULE_1", cells=("M",)):
    names = [f"{sid}_{c}_rule" for c in cells]
    return {"id": sid, "promising": True, "promising_cells": names, "cells": {n: {"promising": True} for n in names}}


OOS_FRAME = None


def oos_frame():
    global OOS_FRAME
    if OOS_FRAME is None:
        OOS_FRAME = synth("2021-11-01", "2024-12-31", bowl_drift=0.0010, with_etf=True)
    return OOS_FRAME


def oos_spec(**kw):
    k = dict(first_year=2022, etf_map={BOWL: ETF}, etf_tickers=[ETF], score=score_bowl)
    k.update(kw)
    return mk(**k)


def calls_counter(monkeypatch, spec):
    n = {"n": 0}
    inner = spec.score

    def counted(*a):
        n["n"] += 1
        return inner(*a)
    spec.score = counted
    return n


@pytest.mark.parametrize("kind", ["missing", "malformed", "raises"])
def test_oos_disc_json_missing_malformed_or_raising_does_not_lock_or_run(monkeypatch, tmp_path, kind):
    s = register(monkeypatch, oos_spec())
    n = calls_counter(monkeypatch, s)
    patch_load(monkeypatch, oos_frame())
    store = {"missing": FakeStore(), "malformed": FakeStore(disc={"promising": "yes", "promising_cells": "M"}),
             "raises": FakeStore(raise_get=True)}[kind]
    conn = FakeConn()
    assert run(conn, store, ["TK_RULE_1"], "oos", tmp_path) == 0
    assert conn.rows == [] and n["n"] == 0 and "lab/track/TK_RULE_1/oos.json" not in store.puts


def test_oos_not_promising_does_not_lock(monkeypatch, tmp_path):
    s = register(monkeypatch, oos_spec())
    n = calls_counter(monkeypatch, s)
    patch_load(monkeypatch, oos_frame())
    conn = FakeConn()
    store = FakeStore(disc={"id": "TK_RULE_1", "promising": False, "promising_cells": [], "cells": {}})
    assert run(conn, store, ["TK_RULE_1"], "oos", tmp_path) == 0
    assert conn.rows == [] and n["n"] == 0


def test_oos_runs_once_then_stops_rerun_allows(monkeypatch, tmp_path):
    s = register(monkeypatch, oos_spec())
    n = calls_counter(monkeypatch, s)
    patch_load(monkeypatch, oos_frame())
    conn, store = FakeConn(), FakeStore(disc=prom_json())
    assert run(conn, store, ["TK_RULE_1"], "oos", tmp_path) == 0
    assert conn.locks() == ["TK_RULE_1_OOS_LOCK"] and conn.rows[0]["strategy"].endswith("_LOCK")   # 잠금이 먼저
    first = n["n"]
    assert first > 0
    names = {r["strategy"] for r in conn.results()}
    assert names == {"TK_RULE_1_OOS_US_BOWL_M_rule", "TK_RULE_1_OOS_US_ETF_M_rule"}
    assert {r["period"] for r in conn.results()} == {"oos_us"}
    oos = store.puts["lab/track/TK_RULE_1/oos.json"]
    assert oos["pass"] is True and oos["cells"]["TK_RULE_1_M_rule"]["us_etf"] > 0
    with pytest.raises(SystemExit):                       # 두 번째는 멈춤
        run(conn, store, ["TK_RULE_1"], "oos", tmp_path)
    assert n["n"] == first and len(conn.locks()) == 1
    monkeypatch.setenv("TK_RERUN", "측정 코드 오류 수정(가짜 이유)")
    assert run(conn, store, ["TK_RULE_1"], "oos", tmp_path) == 0
    assert n["n"] == 2 * first and len(conn.locks()) == 2
    assert conn.rows[[r["strategy"] for r in conn.rows].index("TK_RULE_1_OOS_LOCK", 1)]["params"]["rerun_reason"].startswith("측정")


def test_oos_lock_prefix_not_mixed(monkeypatch, tmp_path):
    s = register(monkeypatch, oos_spec())
    n = calls_counter(monkeypatch, s)
    patch_load(monkeypatch, oos_frame())
    conn, store = FakeConn(), FakeStore(disc=prom_json())
    conn.rows.append({"strategy": "TK_RULE_10_OOS_LOCK", "params": {}, "period": "oos_us", "metrics": {}, "final": False})
    assert run(conn, store, ["TK_RULE_1"], "oos", tmp_path) == 0
    assert n["n"] > 0 and "TK_RULE_1_OOS_LOCK" in conn.locks()


def test_oos_korea_data_missing_waits_before_lock(monkeypatch, tmp_path):
    s = register(monkeypatch, oos_spec(korea=True))
    n = calls_counter(monkeypatch, s)
    patch_load(monkeypatch, oos_frame(), missing=["가짜한국자료"])
    conn, store = FakeConn(), FakeStore(disc=prom_json())
    assert run(conn, store, ["TK_RULE_1"], "oos", tmp_path) == 0
    assert conn.rows == [] and n["n"] == 0 and "lab/track/TK_RULE_1/oos.json" not in store.puts
    # 한국 읽기 함수가 없거나 못 읽어도 같다
    assert run(conn, store, ["TK_RULE_1"], "oos", tmp_path) == 0 and conn.rows == []


def kr_frames(cols=("KRX",), nan=False):
    rets, _, _ = oos_frame()
    vals = {c: (np.full(len(rets), np.nan) if nan else np.random.default_rng(5).normal(0.0012, 0.009, len(rets))) for c in cols}
    return pd.DataFrame(vals, index=rets.index), pd.DataFrame(0.0, index=rets.index, columns=list(cols))


def _waits(monkeypatch, tmp_path, kr_load):
    s = register(monkeypatch, oos_spec(korea=True, kr_load=kr_load))
    n = calls_counter(monkeypatch, s)
    patch_load(monkeypatch, oos_frame())
    conn, store = FakeConn(), FakeStore(disc=prom_json())
    assert run(conn, store, ["TK_RULE_1"], "oos", tmp_path) == 0
    assert conn.rows == [] and n["n"] == 0 and "lab/track/TK_RULE_1/oos.json" not in store.puts


def test_oos_korea_absent_frame_waits_before_lock(monkeypatch, tmp_path):
    kr, kd = kr_frames()
    bad = {
        "none": (None, None, []), "empty": (pd.DataFrame(), pd.DataFrame(), []),
        "allnan": (*kr_frames(nan=True), []),
        "noindex": (pd.DataFrame({"KRX": [0.1]}, index=pd.to_datetime(["1990-01-01"])), kd, []),
        "clash": (kr.rename(columns={"KRX": "SPX"}), kd.rename(columns={"KRX": "SPX"}), []),
    }
    for name, tup in bad.items():
        _waits(monkeypatch, tmp_path, lambda c, st, t=tup: t)


def test_oos_korea_dividend_missing_waits_before_lock(monkeypatch, tmp_path):
    kr, kd = kr_frames()
    for tup in ((kr, []), (kr, None, []), (kr, pd.DataFrame(), []), (kr, kd.rename(columns={"KRX": "OTHER"}), [])):
        _waits(monkeypatch, tmp_path, lambda c, st, t=tup: t)


def test_oos_korea_dividends_merged_into_div(monkeypatch, tmp_path):
    kr, kd = kr_frames()
    seen = []
    inner = score_bowl

    def score(d, data, knobs, model):
        if "KRX" in data["rets"].columns:                 # 한국 열은 한국 확인 표에만 있다(미국 판에는 없음)
            seen.append("KRX" in data["div"].columns)
        return inner(d, data, knobs, model)
    register(monkeypatch, oos_spec(korea=True, kr_load=lambda c, st: (kr, kd, []), score=score))
    patch_load(monkeypatch, oos_frame())
    assert run(FakeConn(), FakeStore(disc=prom_json()), ["TK_RULE_1"], "oos", tmp_path) == 0
    assert seen and all(seen)


def test_oos_korea_confirm_runs_when_data_present(monkeypatch, tmp_path):
    kr, kd = kr_frames()
    s = register(monkeypatch, oos_spec(korea=True, kr_load=lambda c, st: (kr, kd, [])))
    patch_load(monkeypatch, oos_frame())
    conn, store = FakeConn(), FakeStore(disc=prom_json())
    assert run(conn, store, ["TK_RULE_1"], "oos", tmp_path) == 0
    assert {r["period"] for r in conn.results()} == {"oos_us", "oos_kr"}
    assert store.puts["lab/track/TK_RULE_1/oos.json"]["cells"]["TK_RULE_1_M_rule"]["kr"] is not None


def test_oos_no_windows_not_pass(monkeypatch, tmp_path):
    register(monkeypatch, oos_spec(first_year=2023))        # 2023 시작 구간은 2025-06-30 안에 안 끝남 → 구간 없음
    patch_load(monkeypatch, oos_frame())
    conn, store = FakeConn(), FakeStore(disc=prom_json())
    assert run(conn, store, ["TK_RULE_1"], "oos", tmp_path) == 0
    assert store.puts["lab/track/TK_RULE_1/oos.json"]["pass"] is False


def test_conn_none_disc_returns_1_and_oos_stops(monkeypatch, tmp_path):
    s = register(monkeypatch, oos_spec())
    n = calls_counter(monkeypatch, s)
    patch_load(monkeypatch, oos_frame())
    store = FakeStore(disc=prom_json())
    assert run(None, store, ["TK_RULE_1"], "disc", tmp_path) == 1
    assert store.puts == {}
    with pytest.raises(SystemExit):
        run(None, store, ["TK_RULE_1"], "oos", tmp_path)
    assert n["n"] == 0 and store.puts == {}


def test_unknown_id_returns_2(tmp_path):
    for ids in (["TK_RULE_99"], [], ["  "], ["TK_NOPE"]):
        assert run(FakeConn(), FakeStore(), ids, "disc", tmp_path) == 2


def test_md_has_no_six_digit_code(monkeypatch, tmp_path):
    register(monkeypatch, oos_spec())
    patch_load(monkeypatch, oos_frame())
    conn, store = FakeConn(), FakeStore(disc=prom_json())
    logs = []
    run(conn, store, ["TK_RULE_1"], "oos", tmp_path, logs)
    register(monkeypatch, mk("TK_RULE_2"))
    patch_load(monkeypatch, disc_frame())
    run(conn, FakeStore(), ["TK_RULE_2"], "disc", tmp_path, logs)
    texts = [p.read_text(encoding="utf-8") for p in tmp_path.glob("*.md")] + logs
    assert texts and not any(re.search(r"(?<!\d)\d{6}(?!\d)", t) for t in texts)


def test_md_hides_korea_missing_names(monkeypatch, tmp_path):   # 한국 못 읽은 이름이 6자리 코드여도 공개 산출물엔 건수만
    register(monkeypatch, oos_spec(korea=True, kr_load=lambda c, st: (None, None, ["123456", "654321"])))
    patch_load(monkeypatch, oos_frame())
    conn, store, logs = FakeConn(), FakeStore(disc=prom_json()), []
    assert run(conn, store, ["TK_RULE_1"], "oos", tmp_path, logs) == 0
    texts = [p.read_text(encoding="utf-8") for p in tmp_path.glob("track-*")] + logs
    assert texts and not any(re.search(r"(?<!\d)\d{6}(?!\d)", t) for t in texts)
    assert any("한국 자료 2개" in t for t in texts) and conn.rows == []
    assert store.puts["lab/track/TK_RULE_1/oos_wait.json"]["kr_missing"] == ["123456", "654321"]   # 이름은 R2에만


# ---------------------------------------------------------------- 한국·미국 달력 맞춤(합성 값)

def _us_idx():   # 한국 휴장일(2021-02-12) 포함, 미국 휴장일(2021-02-15) 제외
    return pd.to_datetime(["2021-02-10", "2021-02-11", "2021-02-12", "2021-02-16", "2021-02-17"])


def test_align_kr_compounds_us_holiday_returns():
    kr = pd.DataFrame({"KRX": [0.01, 0.02, 0.03, 0.04, 0.05]},
                      index=pd.to_datetime(["2021-02-10", "2021-02-11", "2021-02-15", "2021-02-16", "2021-02-17"]))
    out = TR.align_kr_returns(kr, _us_idx())
    assert out["KRX"].loc["2021-02-16"] == pytest.approx(1.03 * 1.04 - 1)   # 15일(미국 휴장) 수익이 16일에 합쳐짐


def test_align_kr_korean_holiday_is_flat_not_nan():
    kr = pd.DataFrame({"KRX": [0.01, 0.02, 0.04, 0.05]},
                      index=pd.to_datetime(["2021-02-10", "2021-02-11", "2021-02-16", "2021-02-17"]))
    out = TR.align_kr_returns(kr, _us_idx())
    assert out["KRX"].loc["2021-02-12"] == pytest.approx(0.0) and out["KRX"].notna().all()


def test_align_kr_native_nan_carries_price():
    kr = pd.DataFrame({"KRX": [0.01, np.nan, 0.03, 0.04, 0.05]},
                      index=pd.to_datetime(["2021-02-10", "2021-02-11", "2021-02-12", "2021-02-16", "2021-02-17"]))
    out = TR.align_kr_returns(kr, _us_idx())
    assert out["KRX"].loc["2021-02-11"] == pytest.approx(0.0) and out["KRX"].loc["2021-02-12"] == pytest.approx(0.03)


def test_align_kr_no_fill_after_last_valid():
    kr = pd.DataFrame({"KRX": [0.01, 0.02, 0.03]}, index=pd.to_datetime(["2021-02-10", "2021-02-11", "2021-02-12"]))
    out = TR.align_kr_returns(kr, _us_idx())
    assert out["KRX"].loc["2021-02-16":].isna().all() and out["KRX"].loc[:"2021-02-12"].notna().all()


def test_align_kr_dividends_summed_over_us_holiday():
    kd = pd.DataFrame({"KRX": [0.0, 0.0, 0.01, 0.0, 0.0]},
                      index=pd.to_datetime(["2021-02-10", "2021-02-11", "2021-02-15", "2021-02-16", "2021-02-17"]))
    out = TR.align_kr_dividends(kd, _us_idx())
    assert out["KRX"].loc["2021-02-16"] == pytest.approx(0.01) and out["KRX"].sum() == pytest.approx(0.01)


def test_oos_korea_confirm_runs_with_korean_holidays(monkeypatch, tmp_path):
    kr, kd = kr_frames()
    kr, kd = (pd.concat([x.iloc[5::7], x.iloc[[-1]]]) for x in (kr, kd))      # 한국은 7일마다만 열림(미국 날짜 대부분이 한국 휴장), 끝은 미국 표와 같은 날
    register(monkeypatch, oos_spec(korea=True, kr_load=lambda c, st: (kr, kd, [])))
    patch_load(monkeypatch, oos_frame())
    conn, store = FakeConn(), FakeStore(disc=prom_json())
    assert run(conn, store, ["TK_RULE_1"], "oos", tmp_path) == 0
    assert {r["period"] for r in conn.results()} == {"oos_us", "oos_kr"}


# ---------------------------------------------------------------- 연결(진입점·문서)

def test_kr_run_dispatches_tk_ids(monkeypatch, tmp_path):
    import quant.kr.run as KR
    import psycopg
    got = {}
    monkeypatch.setattr(KR, "configured", lambda: True)
    monkeypatch.setattr(KR, "R2", lambda: "store")
    monkeypatch.setattr(psycopg, "connect", lambda url: "conn")
    monkeypatch.setattr(TR, "run", lambda conn, store, ids, stage, sha, out, log, code: got.update(a=(conn, store, ids, stage), code=code) or 7)
    monkeypatch.setenv("DATABASE_URL", "postgres://fake")
    monkeypatch.setattr(sys, "argv", ["x", "--mode", "run", "--period", "valid", "--ids", "TK_RULE_1,TK_RULE_2", "--out", str(tmp_path)])
    assert KR.main() == 7 and got["a"] == ("conn", "store", ["TK_RULE_1", "TK_RULE_2"], "oos")
    assert got["code"].startswith("src-")
    monkeypatch.setattr(sys, "argv", ["x", "--mode", "run", "--period", "dev", "--ids", "TK_RULE_1", "--out", str(tmp_path)])
    KR.main()
    assert got["a"][3] == "disc"
    monkeypatch.delenv("DATABASE_URL")
    assert KR.main() == 1


def test_tk_rerun_in_manual():
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    assert "TK_RERUN" in (root / "docs" / "ORCH_MANUAL.md").read_text(encoding="utf-8")
    assert "TK_" in (root / "docs" / "LAB_RUN.md").read_text(encoding="utf-8")
