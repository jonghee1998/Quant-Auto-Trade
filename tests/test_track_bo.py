"""추세선 돌파(Fable 설계 #808) TK_RULE_10·11: 등록·확인 한 번(잠금·장부 7줄)·통과 기준·상태 문장·잠그기 전 멈춤·시간 마감·보고만 항목.
합성 시세·가짜 종목·가짜 저장소/연결만 — 인터넷·DB 없음."""
import ast
import dataclasses
import importlib.util
import inspect
import json
import math
import re
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from bohelp import BO_WORDS, BO_YEARS, BoStore, Conn, D, bo_pack, gates_ok, ramp_after_signal, us_store
from mixhelp import FakeConn

from quant.forecast import experiments as FEX
from quant.lab.household import Costs5
from quant.lab.track import bodata as BD
from quant.lab.track import book as B
from quant.lab.track import borun as BX
from quant.lab.track import breakout as BK
from quant.lab.track import daybook as DB
from quant.lab.track import run as TR
from quant.lab.track import spec as SP
from quant.lab.track import tests_bo as TB
from quant.lab.track import verdict as V
from tests.test_track_conn import Net

ROOT = Path(__file__).resolve().parents[1]
IDS = {"us": "TK_RULE_10", "kr": "TK_RULE_11"}
SEVEN = ["P", "PA", "PB", "H", "S", "W_M", "W_Q"]
MQ, TRAINS = ("M", "Q"), ("all", "y10", "y5")
MARKETS = pytest.mark.parametrize("market", ["us", "kr"])


@pytest.fixture(autouse=True)
def _small(monkeypatch):
    """합성 종목은 12개라 후보 하한만 낮춘다(운영 값은 test_production_defaults가 본다)."""
    monkeypatch.delenv("TK_RERUN", raising=False)
    monkeypatch.setattr(TB, "MIN_CANDS", {"us": 5, "kr": 5})


@pytest.fixture(scope="module")
def packs():
    """losing: 고루 들기 등에 이미 지는 자료, winning: 네 기준을 모두 이기는 자료."""
    return {(m, k): bo_pack(m, **kw) for m in ("us", "kr") for k, kw in (("losing", {}), ("winning", dict(make=ramp_after_signal, n=24, spy_ret=0.0004)))}


class Clock:
    """가짜 시계(초). t를 밀면 그 뒤 읽기가 그 시각이다."""

    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


OVER = BX.BUDGET_SEC + 1.0


def run(pack, out, market="us", *, store=None, conn=None, n_random=2, log=None, **kw):
    sid = IDS[market]
    store = store if store is not None else BoStore(gates_ok(sid))
    conn = conn if conn is not None else FakeConn()
    rc = BX.run_oos(conn, store, SP.REGISTRY[sid], "sha", "CODE", out, log or (lambda s: None), pack=pack, years=BO_YEARS[market], n_random=n_random, **kw)
    return rc, conn, store


def saved(store, market="us"):
    return store.puts[f"lab/track/{IDS[market]}/oos.json"]


def boom(kind=ZeroDivisionError):
    def f(*a, **k):
        raise kind("가짜 오류")
    return f


# ---------------------------------------------------------------- ① 등록

def test_registry_and_knobs():
    assert len(SP.REGISTRY) == 21
    for sid, first in (("TK_RULE_10", 2003), ("TK_RULE_11", 2011)):
        s = SP.REGISTRY[sid]
        assert (s.track, s.universe, s.n_e, s.n_s, s.rebal, s.train, s.gated, s.first_year, s.etf_tickers) == ("rule", "stock", 1, 10, MQ, None, True, first, ["SPY"])
        assert len(SP.variants(s)) == 2
        assert s.knobs == {"vol_mult": (1.5, 1.0, 3.0), "pivot": (5, 3, 10), "target_r": (2.0, 1.0, 3.0)}
        with pytest.raises(NotImplementedError):
            s.score(None, {}, {}, None)
        assert TB.is_bo(sid)
    k = BK.PLATES["S"]
    assert (k.mult, k.n, k.target) == tuple(v[0] for v in TB.KNOBS.values())                  # 등록한 기본값 = 장부가 쓰는 값
    assert list(TB.PLATES) == SEVEN and TB.REP == "S" and TB.expected_ledger_lines() == 14 and TB.expected_ledger_lines(["TK_RULE_10"]) == 7
    assert not any(TB.is_bo(i) for i in SP.REGISTRY if i not in IDS.values())


OLD = {
    **{f"TK_DL_{i}": (2, 0, MQ, TRAINS, "bowl", True, k) for i, k in (
        (1, {"hidden": (32, 16, 64), "weight_decay": (0.001, 0.0001, 0.01)}), (2, {"channels": (16, 8, 32), "kernel": (5, 3, 9)}), (3, {"hidden": (16, 8, 32)}),
        (4, {"d_model": (16, 8, 32)}), (5, {"hidden": (32, 16, 64)}))},
    "TK_ETC_5": (2, 0, MQ, TRAINS, "bowl", False, {"w_rule": (1, 0.5, 2), "w_dl": (1, 0.5, 2)}),
    "TK_ML_1": (2, 0, MQ, TRAINS, "bowl", True, {"alpha": (10, 1, 100)}),
    "TK_ML_2": (2, 0, MQ, TRAINS, "bowl", True, {"max_depth": (2, 1, 3), "n_estimators": (100, 50, 200)}),
    "TK_ML_3": (2, 0, MQ, TRAINS, "bowl", True, {"max_depth": (2, 1, 3), "n_estimators": (100, 50, 200)}),
    "TK_ML_5": (2, 0, MQ, TRAINS, "bowl", True, {"bonus_k": (2, 1, 4)}),
    "TK_RULE_1": (2, 0, MQ, None, "bowl", True, {"mom_m": (11, 9, 13), "trend_m": (10, 8, 12), "w_val": (1 / 3, 1 / 6, 1 / 2)}),
    "TK_RULE_2": (2, 0, MQ, None, "bowl", True, {"mom_m": (11, 9, 13), "trend_m": (10, 8, 12)}),
    "TK_RULE_3": (2, 0, MQ, None, "bowl", True, {"filter_m": (10, 8, 12), "mom_m": (11, 9, 13), "trend_m": (10, 8, 12)}),
    "TK_RULE_4": (3, 0, MQ, None, "bowl", True, {"mom_m": (11, 9, 13), "trend_m": (10, 8, 12)}),
    "TK_RULE_5": (3, 0, MQ, None, "mixed", True, {"mom_m": (11, 11, 11), "trend_m": (10, 10, 10)}),
    **{f"TK_RULE_{i}": (3, 10, MQ, None, "mixed", True, {"mom_m": (11, 11, 11), "trend_m": (10, 10, 10)}) for i in (6, 7, 8)},
    "TK_RULE_9": (2, 0, MQ, None, "mixed", True, {"mom_m": (11, 11, 11), "trend_m": (10, 10, 10), "w_val": (1 / 3, 1 / 3, 1 / 3)}),
}


def test_other_registrations_unchanged():
    got = {k: (s.n_e, s.n_s, s.rebal, s.train, s.universe, s.gated, dict(s.knobs)) for k, s in SP.REGISTRY.items() if not TB.is_bo(k)}
    assert got == OLD and len(OLD) == 19


def test_plan_issue_numbers():
    assert TB.PLAN_ISSUE == FEX.PLAN_ISSUE == 808
    assert FEX.TRACK_PLAN_ISSUES == {"tests14": 626, "tests_mix": 701, "tests_bo": 808}
    src = (ROOT / "quant/forecast/experiments.py").read_text(encoding="utf-8")                # 워크플로(lab-forecast.yml)가 읽는 방법 그대로
    assert [ast.literal_eval(s.value) for s in ast.parse(src).body if isinstance(s, ast.AnnAssign) and getattr(s.target, "id", "") == "PLAN_ISSUE"] == [808]
    assert re.search(r"^PLAN_ISSUE: int \| None = 556$", (ROOT / "quant/kr/experiments.py").read_text(encoding="utf-8"), re.M)


def test_production_defaults():
    src = importlib.util.find_spec("quant.lab.track.tests_bo").origin
    assert "MIN_CANDS = {\"us\": 50, \"kr\": 150}" in Path(src).read_text(encoding="utf-8")
    assert TB.BO["TK_RULE_10"].years == tuple(range(2003, 2021)) and len(TB.BO["TK_RULE_10"].years) == 18
    assert TB.BO["TK_RULE_11"].years == tuple(range(2011, 2023)) and len(TB.BO["TK_RULE_11"].years) == 12
    assert DB.N_RANDOM == 200 and DB.SEED == 808 and BX.N_RANDOM_OK == (200, 100) and BX.BUDGET_SEC == 160 * 60
    p = inspect.signature(BX.run_oos).parameters
    assert p["pack"].default is p["years"].default is p["n_random"].default is None           # 주입하지 않으면 등록한 구간·관문이 정한 맞수 수


# ---------------------------------------------------------------- ② 확인 한 번: 잠금 1줄 + 7줄

def test_run_writes_one_lock_and_seven_lines(packs, tmp_path):
    conn = FakeConn()
    for market in ("us", "kr"):
        before, store = len(conn.rows), BoStore(gates_ok(IDS[market]))
        rc, conn, store = run(packs[market, "losing"], tmp_path, market, conn=conn, store=store)
        rows, sid = conn.rows[before:], IDS[market]
        assert rc == 0 and [r["strategy"] for r in rows] == [f"{sid}_OOS_LOCK", *(f"{sid}_OOS_{p}" for p in SEVEN)]
        assert all(r["period"] == "oos_mix" and r["final"] is False for r in rows)
        js = saved(store, market)
        for r in rows[1:]:
            got = r["metrics"]
            assert got == {"mean": js["plates"][r["params"]["plate"]]["mean"], "n_windows": 2, "error": None} and math.isfinite(got["mean"])
        assert [k for k, _ in store.log] == [f"lab/track/{sid}/oos.json"] * 2                 # 판정을 먼저, 보고만까지 잰 뒤 다시
        first, last = (x for _, x in store.log)
        assert first["report_only"] is None and last["report_only"] and first["status"] == last["status"]
        assert len(last["report_only"]["neighbors"]) == last["report_only"]["neighbors_measured"] == 6
        assert last["errors"] == last["report_errors"] == {} and last["trials"] == {"prior": 678, "this": 14}
        assert json.loads((tmp_path / f"track-{sid}-oos.json").read_text(encoding="utf-8")) == last
    assert len(conn.locks()) == 2 and len(conn.lines()) == 14                                 # 맞수·고루 들기·이웃·보고만 판은 줄이 없다


def test_second_run_blocked_until_reason(packs, tmp_path, monkeypatch):
    pack = packs["us", "losing"]
    _, conn, store = run(pack, tmp_path)
    n = len(conn.rows)
    with pytest.raises(SystemExit):
        run(pack, tmp_path, conn=conn, store=store)
    assert len(conn.rows) == n
    monkeypatch.setenv("TK_RERUN", "가짜 이유")
    run(pack, tmp_path, conn=conn, store=store)
    assert len(conn.rows) == n + 8 and conn.rows[n]["params"]["rerun_reason"] == "가짜 이유" and saved(store)["rerun"] is True


def test_rule1_lock_does_not_block_rule10(packs, tmp_path):
    lock = lambda s: {"strategy": s, "params": {}, "period": "oos_us", "metrics": {}, "final": False}  # noqa: E731
    conn = FakeConn()
    conn.rows += [lock("TK_RULE_1_OOS_LOCK"), lock("TK_RULE_1_OOS_US_BOWL_M_rule"), lock("TK_RULE_11_OOS_LOCK")]
    rc, conn, _ = run(packs["us", "losing"], tmp_path, conn=conn)
    assert rc == 0 and conn.locks()[-1] == "TK_RULE_10_OOS_LOCK"
    from quant.kr import oneshot
    assert oneshot.taken(conn, "TK_RULE_1_OOS") == ["TK_RULE_1_OOS_LOCK", "TK_RULE_1_OOS_US_BOWL_M_rule"]      # 반대쪽도 막지 않는다


def test_reopens_connection_after_every_long_step(packs, tmp_path, monkeypatch):
    """자료 읽기·누적 시도 읽기·판 계산이 끝날 때마다 옛 연결이 끊겨도 잠금 1줄 + 장부 7줄이 새 연결로 남는다."""
    net = Net(monkeypatch)
    net.live.dead = True                                                                      # 관문을 확인하는 동안 이미 끊김
    plate, prior = BX.plate, TR._prior_trials

    def load(conn, store, market):
        net.event("load")
        assert conn is net.live and not conn.dead
        net.live.dead = True
        return packs[market, "losing"], []

    def count(conn):
        net.event("prior")
        got = prior(conn)
        net.live.dead = True
        return got

    def measure(ctx, name):
        net.event("plate")
        got = plate(ctx, name)
        net.live.dead = True
        return got
    monkeypatch.setattr(BD, "load", load)
    monkeypatch.setattr(TR, "_prior_trials", count)
    monkeypatch.setattr(BX, "plate", measure)
    rc = BX.run_oos(net.first, BoStore(gates_ok("TK_RULE_10")), SP.REGISTRY["TK_RULE_10"], "sha", "CODE", tmp_path, lambda s: None, years=BO_YEARS["us"], n_random=1)
    assert rc == 0 and net.locks() == ["TK_RULE_10_OOS_LOCK"] and [r["strategy"] for r in net.results()] == [f"TK_RULE_10_OOS_{p}" for p in SEVEN]
    assert net.events == ["fresh", "load", "fresh", "prior", "fresh", "lock"] + ["plate", "fresh", "row"] * 7


def test_no_database_stops_before_measuring(packs, tmp_path, monkeypatch):
    monkeypatch.setattr(BX, "plate", boom(AssertionError))
    with pytest.raises(SystemExit):
        BX.run_oos(None, BoStore(gates_ok("TK_RULE_10")), SP.REGISTRY["TK_RULE_10"], "sha", "CODE", tmp_path, lambda s: None, pack=packs["us", "losing"], years=BO_YEARS["us"])


def test_prior_trials_failure_does_not_lock(packs, tmp_path, monkeypatch):
    monkeypatch.setattr(TR, "_prior_trials", boom(RuntimeError))
    conn = FakeConn()
    with pytest.raises(RuntimeError):
        run(packs["us", "losing"], tmp_path, conn=conn)
    assert conn.rows == []


def test_save_failure_is_not_success(packs, tmp_path):
    store, conn = BoStore(gates_ok("TK_RULE_10"), fail_put=["lab/track/TK_RULE_10/oos.json"]), FakeConn()
    with pytest.raises(TR.SaveError):
        run(packs["us", "losing"], tmp_path, store=store, conn=conn)
    assert len(conn.lines()) == 7 and store.puts == {}


# ---------------------------------------------------------------- ③ 통과 기준

GOOD = dict(mean_diff=0.01, eq_mean=0.01, rand_p90=0.005, tax_mean=0.01, n_windows=18, expected=18)


def test_judge_bo_table():
    assert V.judge_bo(**GOOD) == {"c1": True, "c2": True, "c3": True, "c4": True, "pass": True}
    for key, c in (("mean_diff", "c1"), ("eq_mean", "c2"), ("tax_mean", "c4")):
        for bad in (0.0, -0.01, None, float("nan"), float("inf"), True, "0.01"):
            got = V.judge_bo(**{**GOOD, key: bad})
            assert got[c] is False and got["pass"] is False, (key, bad)
            assert all(got[o] for o in ("c1", "c2", "c3", "c4") if o != c and not (key == "mean_diff" and o == "c3"))      # 다른 기준은 그대로
    for bad in (0.01, 0.02, None, float("nan"), float("-inf")):                                # 같으면 '높음'이 아니다
        got = V.judge_bo(**{**GOOD, "rand_p90": bad})
        assert got == {"c1": True, "c2": True, "c3": False, "c4": True, "pass": False}, bad
    for n, exp in ((0, 0), (0, 18), (17, 18), (19, 18), (None, 18), (18, None), (True, 1), (18.0, 18)):
        assert not any(V.judge_bo(**{**GOOD, "n_windows": n, "expected": exp}).values()), (n, exp)
    assert V.judge_bo(1e-300, 1e-300, 0.0, 1e-300, 12, 12)["pass"] is True
    assert V.judge_bo(0.01, 0.01, -0.0, 0.01, 12, 12)["c3"] is True


# ---------------------------------------------------------------- ④ 상태 문장

def test_status_sentences(packs, tmp_path):
    want = {("us", "losing"): ("탈락 — 유리하게 치우친 자료에서도 못 이김", "탈락"), ("us", "winning"): ("보류", "보류"),
            ("kr", "losing"): ("탈락", "탈락"), ("kr", "winning"): ("규칙상 충족 · 기준 밖(매일 신호·장중 손절)", "보류")}
    for (market, kind), (status, hint) in want.items():
        rc, _, store = run(packs[market, kind], tmp_path, market)
        js, md = saved(store, market), (tmp_path / f"track-{IDS[market]}-oos.md").read_text(encoding="utf-8")
        assert rc == 0 and (js["status"], js["verdict_hint"], js["pass"]) == (status, hint, False) and f"상태: {status}\n" in md
        assert set(js["criteria"]) == {"c1", "c2", "c3", "c4"} and all(js["criteria"].values()) is (kind == "winning")
        assert ("한국 넷 충족 + 미국 넷 충족" in md) is (kind == "winning")
        assert ("39%" in md) is ((market, kind) == ("us", "winning")) and ("배당만큼 다르다" in md) is (market == "us")
        weak = [w for w in ("W_M", "W_Q") if js["plates"][w]["mean"] <= 0]
        assert ("기준을 매일 신호로 넓힐지" in md) is (kind == "winning" and bool(weak))
        assert "덜 들어서 이긴 것" in md and "덜 들어서 이긴 것" not in js["report_only"]["badges"]      # 문장으로만, 자동 딱지가 아니다


def _ev(**kw):
    v = {**GOOD, **kw}
    return {**v, "verdict": V.judge_bo(**v)}


def test_weak_leader_plate_asks_human(packs, tmp_path):
    _, _, store = run(packs["kr", "winning"], tmp_path, "kr")
    js = saved(store, "kr")
    line = lambda m, q: [x for x in BX.to_md({**js, "plates": {**js["plates"], "W_M": {**js["plates"]["W_M"], "mean": m}, "W_Q": {**js["plates"]["W_Q"], "mean": q}}}).splitlines()  # noqa: E731
                         if "기준을 매일 신호로 넓힐지" in x]
    assert line(0.01, 0.01) == [] and "W_M는 미달" in line(0.0, 0.01)[0] and "W_M·W_Q는 미달" in line(-0.01, None)[0]


def test_sure_loss_wins_over_other_errors(packs, tmp_path, monkeypatch):
    for m, lost in (("us", BX.US_LOST), ("kr", "탈락")):
        assert BX.status_of(m, _ev(mean_diff=-0.01, eq_mean=None, rand_p90=None, tax_mean=None), {"random": "X"}) == (lost, "탈락")
        assert BX.status_of(m, _ev(eq_mean=0.0, rand_p90=None), {"random": "X"})[0] == lost
        assert BX.status_of(m, _ev(rand_p90=0.01, tax_mean=None), {"tax_matched": "X"})[0] == lost
        assert BX.status_of(m, _ev(tax_mean=-1e-9, eq_mean=float("nan")), {"equal_hold": "X"})[0] == lost
        assert BX.status_of(m, _ev(mean_diff=-0.01, n_windows=17), {"plate_S": "Short"}) == ("측정 실패", "판정 불가")      # 구간이 모자라면 졌다고도 할 수 없다
    monkeypatch.setattr(BX, "random_means", boom())
    rc, conn, store = run(packs["us", "losing"], tmp_path)
    js = saved(store)
    assert rc == 3 and js["status"] == BX.US_LOST and js["pass"] is False and js["errors"] == {"random": "ZeroDivisionError"} and len(conn.lines()) == 7


@pytest.mark.parametrize("name", ["random_means", "equal_rows", "harvest"])
def test_calc_error_without_loss_is_unmeasured(packs, tmp_path, monkeypatch, name):
    monkeypatch.setattr(BX, name, boom())
    rc, conn, store = run(packs["us", "winning"], tmp_path)
    js = saved(store)
    assert rc == 3 and (js["status"], js["verdict_hint"], js["pass"]) == ("측정 실패", "판정 불가", False) and list(js["errors"].values()) == ["ZeroDivisionError"]
    assert sum(js["criteria"].values()) == 3 and conn.locks() == ["TK_RULE_10_OOS_LOCK"]      # 잠금은 그대로
    assert "TK_RERUN" in (tmp_path / "track-TK_RULE_10-oos.md").read_text(encoding="utf-8")


def test_plate_error_is_recorded(packs, tmp_path, monkeypatch):
    orig = BX.plate
    monkeypatch.setattr(BX, "plate", lambda ctx, name: boom()() if name == "S" else orig(ctx, name))
    rc, conn, store = run(packs["us", "winning"], tmp_path)
    js = saved(store)
    assert rc == 3 and js["status"] == "측정 실패" and js["errors"] == {"plate_S": "ZeroDivisionError"}
    assert [r["metrics"]["error"] for r in conn.lines()] == [None] * 4 + ["ZeroDivisionError"] + [None] * 2 and conn.lines()[4]["metrics"]["mean"] is None
    assert js["pairs"]["S − H"]["mean"] is None and js["pairs"]["S − H"]["holds"] is None and js["pairs"]["PA − P"]["n"] == 2


def test_short_equal_hold_is_unknown(packs, tmp_path, monkeypatch):
    """비교 상대의 시작 해가 하나라도 다르면 겹치는 해만의 평균으로 통과시키지 않는다."""
    orig = BX.equal_rows
    monkeypatch.setattr(BX, "equal_rows", lambda ctx: orig(ctx)[:1])
    rc, _, store = run(packs["us", "winning"], tmp_path)
    js = saved(store)
    assert rc == 3 and js["status"] == "측정 실패" and js["errors"] == {"equal_hold": "Short"} and js["values"]["eq_mean"] is None and js["criteria"]["c2"] is False


# ---------------------------------------------------------------- ⑤ 잠그기 전에 멈춤

def _no_open(p):
    s = p.spx_open.copy()
    s.loc[D("2004-05-03")] = np.nan
    return dataclasses.replace(p, spx_open=s)


def _cut_tail(p):
    keep = p.rets.index <= D("2006-06-30")
    return dataclasses.replace(p, rets=p.rets[keep], fx=p.fx[keep], div=p.div[keep])


def _few(p):
    c = p.cand.copy()
    c[p.cal.year == 2005, 4:] = False
    return dataclasses.replace(p, cand=c)


G10 = gates_ok("TK_RULE_10")
STOPS = {
    "관문 미통과": (dict(gates={**G10, "tests": {"TK_RULE_10": {**G10["tests"]["TK_RULE_10"], "pass": False}}}), None, "관문 미통과"),
    "gates.json 없음": (dict(gates=None), None, "관문 미통과"),
    "다른 id만 통과": (dict(gates=gates_ok("TK_RULE_11")), None, "관문 미통과"),
    "코드 지문 다름": (dict(gates=gates_ok("TK_RULE_10", code="OLD")), None, "관문 미통과"),
    "gates.json 읽기 예외": (dict(gates=G10, boom=["lab/track/gates.json"]), None, "관문 미통과"),
    "n_random 없음": (dict(gates={"sha": "CODE", "tests": {"TK_RULE_10": {**G10["tests"]["TK_RULE_10"], "time": {}}}}), None, "관문 미통과"),
    "time 없음": (dict(gates={"sha": "CODE", "tests": {"TK_RULE_10": {k: v for k, v in G10["tests"]["TK_RULE_10"].items() if k != "time"}}}), None, "관문 미통과"),
    **{f"n_random {x!r}": (dict(gates=gates_ok("TK_RULE_10", n_random=x)), None, "관문 미통과") for x in (None, 150, 0, True, "200", 200.0)},
    "자료 못 읽음": (dict(gates=G10), "없음", "자료 대기"),
    "SPY 시가 빈 날": (dict(gates=G10), _no_open, "자료 대기"),
    "잘린 구간": (dict(gates=G10), _cut_tail, "자료 대기"),
    "후보 수 모자람": (dict(gates=G10), _few, "자료 대기"),
    "점검 예외": (dict(gates=G10), lambda p: dataclasses.replace(p, raw=None), "자료 대기"),
}


@pytest.mark.parametrize("case", list(STOPS))
def test_stops_before_lock(packs, tmp_path, monkeypatch, case):
    kw, change, status = STOPS[case]
    monkeypatch.setattr(BX, "plate", boom(AssertionError))
    pack = None if change == "없음" else packs["us", "losing"] if change is None else change(packs["us", "losing"])
    said = []
    rc, conn, store = run(pack, tmp_path, store=BoStore(**kw), log=said.append)
    assert rc == 0 and conn.rows == [] and store.puts == {}                                   # 잠금 0줄·결과 0줄
    js = json.loads((tmp_path / "track-TK_RULE_10-oos.json").read_text(encoding="utf-8"))
    assert js["status"] == status and js["pass"] is False and said
    want = {"SPY 시가 빈 날": "SPY 시가(빈 날 1일)", "잘린 구간": "구간 1개 잘림(날짜 모자람)", "후보 수 모자람": "후보 5개 미만인 해 1개(2005)"}.get(case)
    assert want is None or any(want in m for m in js["missing"])


# ---------------------------------------------------------------- ⑥ 실행기 연결(run.run)

def test_confirm_one_id_at_a_time(packs, tmp_path, monkeypatch):
    monkeypatch.setattr(BD, "load", boom(AssertionError))
    for ids in (["TK_RULE_10", "TK_RULE_11"], ["TK_RULE_10", "TK_RULE_1"], ["TK_RULE_5", "TK_RULE_11"]):
        conn, store, said = FakeConn(), BoStore(gates_ok(*ids)), []
        assert TR.run(conn, store, ids, "oos", "sha", tmp_path, said.append, code="CODE") == 2
        assert conn.rows == [] and store.puts == {} and any("하나씩 돌린다" in s for s in said)
    asked = []
    monkeypatch.setattr(BD, "load", lambda conn, store, market: asked.append(market) or (packs[market, "losing"], []))
    monkeypatch.setattr(TB, "BO", {k: dataclasses.replace(v, years=tuple(BO_YEARS[v.market])) for k, v in TB.BO.items()})
    monkeypatch.setattr(BX, "N_RANDOM_OK", (2, 1))
    conn, store = FakeConn(), BoStore(gates_ok("TK_RULE_10", "TK_RULE_11", n_random=2))
    assert TR.run(conn, store, ["TK_RULE_11"], "oos", "sha", tmp_path, lambda s: None, code="CODE") == 0
    assert asked == ["kr"] and [r["strategy"] for r in conn.rows] == ["TK_RULE_11_OOS_LOCK", *(f"TK_RULE_11_OOS_{p}" for p in SEVEN)]
    assert saved(store, "kr")["values"]["rand_n"] == 2                                       # 관문이 정한 맞수 수를 쓴다


def test_other_requests_unchanged(tmp_path, monkeypatch):
    """돌파 id가 없는 요청은 여럿이어도 예전처럼 차례로 돈다."""
    seen = []
    monkeypatch.setattr(TR, "_oos", lambda conn, store, spec, *a: seen.append(spec.id) or 0)
    assert TR.run(None, BoStore(), ["TK_RULE_1", "TK_RULE_2"], "oos", "sha", tmp_path, lambda s: None) == 0 and seen == ["TK_RULE_1", "TK_RULE_2"]


def test_disc_does_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(TR, "_disc", boom(AssertionError))
    conn, store, said = FakeConn(), BoStore(G10), []
    assert TR.run(conn, store, ["TK_RULE_10"], "disc", "sha", tmp_path, said.append) == 0
    assert conn.rows == [] and store.puts == {} and any("탐색 없음" in s for s in said)


# ---------------------------------------------------------------- ⑦ 시간 마감(160분)

def test_budget_boundary(packs):
    c = Clock()
    ctx = BX.Ctx(packs["us", "losing"], BO_YEARS["us"], clock=c, start=5.0)
    c.t = 5.0 + 160 * 60
    ctx.tick()                                                                                # 정확히 160분은 아직 넘지 않음
    c.t += 0.001
    with pytest.raises(BX.TimeBudget):
        ctx.tick()


@pytest.mark.parametrize("kind,rc0", [("losing", 0), ("winning", 0)])
def test_budget_in_report_stage(packs, tmp_path, monkeypatch, kind, rc0):
    c, conn, late, table = Clock(), FakeConn(), [], BK.table
    monkeypatch.setattr(BK, "table", lambda *a, **k: late.append(c.t) or table(*a, **k))

    class Late(BoStore):
        def put_json(self, key, obj):
            super().put_json(key, obj)
            c.t = OVER                                                                        # 판정을 저장한 직후 160분이 지남
    rc, conn, store = run(packs["us", kind], tmp_path, store=Late(G10), conn=conn, clock=c)
    first, last = (x for _, x in store.log)
    assert rc == rc0 and last["status"] == first["status"] == (BX.US_LOST if kind == "losing" else "보류") and last["criteria"] == first["criteria"] and last["errors"] == {}
    assert set(last["report_errors"].values()) == {"TimeBudget"} and len(last["report_errors"]) == 6 + 1 + 6
    assert last["report_only"]["badges"] == [] and set(last["report_only"]["badges_unknown"]) == {BX.B_COST, BX.B_KNOB, BX.B_FEW, BX.B_LUCK}
    assert len(conn.lines()) == 7 and late == [0.0]                                           # 마감 뒤에는 이웃의 신호 표도 새로 만들지 않는다


@pytest.mark.parametrize("before", [False, True])
@pytest.mark.parametrize("kind,status", [("winning", "측정 실패"), ("losing", BX.US_LOST)])
def test_budget_in_rivals(packs, tmp_path, monkeypatch, kind, status, before):
    """맞수 도중(before=False)·시작하기 전(before=True)에 160분이 지남."""
    c, calls = Clock(), []
    real, harvest = DB.run_random, BX.harvest

    def rival(*a, **k):
        calls.append(1)
        if len(calls) == 3:
            c.t = OVER
        return real(*a, **k)

    def slow_harvest(ctx):
        got = harvest(ctx)
        c.t = OVER if before else c.t
        return got
    monkeypatch.setattr(DB, "run_random", rival)
    monkeypatch.setattr(BX, "harvest", slow_harvest)
    rc, conn, store = run(packs["us", kind], tmp_path, clock=c, n_random=5)
    js = saved(store)
    assert rc == 3 and js["status"] == status and js["errors"] == {"random": "TimeBudget"} and js["values"]["rand_p90"] is None and js["pass"] is False
    assert len(calls) == (0 if before else 3) and len(conn.lines()) == 7


def test_budget_while_measuring_plates(packs, tmp_path, monkeypatch):
    c, orig = Clock(), BX.plate

    def slow(ctx, name):
        got = orig(ctx, name)
        c.t = OVER if name == "PA" else c.t
        return got
    monkeypatch.setattr(BX, "plate", slow)
    rc, conn, store = run(packs["us", "winning"], tmp_path, clock=c)
    rows, js = conn.lines(), saved(store)
    assert [r["strategy"][15:] for r in rows] == SEVEN and [r["metrics"]["error"] for r in rows] == [None, None] + ["TimeBudget"] * 5
    assert all(r["metrics"]["mean"] is None for r in rows[2:]) and all(r["metrics"]["mean"] is not None for r in rows[:2])
    assert rc == 3 and js["status"] == "측정 실패" and js["plates"]["S"]["error"] == "TimeBudget" and len(store.log) == 2


@pytest.mark.parametrize("book,nth,done,calls", [("run_days", 1, 0, 1), ("run_days", 9, 4, 9), ("run_window", 1, 5, 1), ("run_window", 3, 6, 3)])
def test_budget_inside_one_plate(packs, tmp_path, monkeypatch, book, nth, done, calls):
    """판 하나의 첫 구간을 돈 뒤 160분이 지나면 그 판의 다음 구간을 돌지 않는다. done = 다 잰 판 수, calls = 장부를 부른 수."""
    c, seen, mod = Clock(), [], {"run_days": DB, "run_window": B}[book]
    real = getattr(mod, book)

    def slow(*a, **k):
        seen.append(1)
        got = real(*a, **k)
        c.t = OVER if len(seen) == nth else c.t
        return got
    monkeypatch.setattr(mod, book, slow)
    rc, conn, store = run(packs["us", "winning"], tmp_path, clock=c)
    rows, js = conn.lines(), saved(store)
    assert len(seen) == calls and [r["strategy"][15:] for r in rows] == SEVEN
    assert [r["metrics"]["error"] for r in rows] == [None] * done + ["TimeBudget"] * (7 - done)
    assert all(r["metrics"]["mean"] is None and r["metrics"]["n_windows"] == 0 for r in rows[done:])
    assert rc == 3 and js["status"] == "측정 실패" and set(js["errors"].values()) == {"TimeBudget"}


def test_budget_after_representative_plate(packs, tmp_path, monkeypatch):
    """S까지 재고 W에서 끊기면 뒤 판정 계산도 같은 오류이고, S가 이미 S&P에 졌으면 탈락이다."""
    c, orig = Clock(), BX.plate

    def slow(ctx, name):
        got = orig(ctx, name)
        c.t = OVER if name == "S" else c.t
        return got
    monkeypatch.setattr(BX, "plate", slow)
    for kind, status in (("losing", BX.US_LOST), ("winning", "측정 실패")):
        c.t = 0.0
        rc, conn, store = run(packs["us", kind], tmp_path, clock=c)
        js = saved(store)
        assert rc == 3 and js["status"] == status and set(js["errors"]) == {"plate_W_M", "plate_W_Q", "equal_hold", "tax_matched", "random"}
        assert set(js["errors"].values()) == {"TimeBudget"} and js["values"]["mean_diff"] is not None


def test_report_error_keeps_verdict(packs, tmp_path, monkeypatch):
    for kind in ("losing", "winning"):
        rc0, _, clean = run(packs["us", kind], tmp_path)
        real = DB.run_days
        with monkeypatch.context() as m:
            m.setattr(DB, "run_days", lambda *a, variant=DB.Variant(), **k: real(*a, variant=variant, **k) if variant == DB.Variant() else boom()())
            rc, conn, store = run(packs["us", kind], tmp_path)
        a, b = saved(clean), saved(store)
        assert rc == rc0 == 0 and a["status"] == b["status"] and a["criteria"] == b["criteria"] and b["errors"] == {} and len(conn.lines()) == 7
        assert b["report_errors"] == {k: "ZeroDivisionError" for k in ("cash", "cost2", "at_close", "fx_swap", "stop_slip", "post_size", "best5_out")}
        assert b["report_only"]["neighbors"] == a["report_only"]["neighbors"] and BX.B_COST in b["report_only"]["badges_unknown"]


# ---------------------------------------------------------------- ⑧ 비교 장치·보고만 항목

def test_random_means_seed_and_percentile(packs, tmp_path):
    pack = packs["us", "losing"]
    ctx = BX.Ctx(pack, BO_YEARS["us"])
    _, runs = BX.plate(ctx, "S")
    m = BX.random_means(ctx, runs, 4)
    assert m == BX.random_means(BX.Ctx(pack, BO_YEARS["us"]), runs, 4) and len(set(m)) == 4
    a, z = ctx.bounds()[1]
    hand = [B.annualized(DB.run_random(pack, ctx.base(), a, z, runs[y], 2)["liq"]) - ctx.bench(a, z) for y, (a, z) in zip(BO_YEARS["us"], ctx.bounds())]
    assert m[2] == pytest.approx(np.mean(hand))
    _, _, store = run(pack, tmp_path, n_random=4)
    assert saved(store)["values"]["rand_p90"] == pytest.approx(np.percentile(m, 90)) and saved(store)["values"]["rand_n"] == 4
    with pytest.raises(ValueError):
        BX.random_means(ctx, {2003: runs[2003]}, 1)                                           # 구간이 모자라면 오류


def _t(pnl, buy, asset="A"):
    return {"pnl": pnl, "buy": D(buy), "asset": asset}


def test_best_trades_rule(packs):
    many = {2003: {"trades": [_t(float(i), f"2004-01-{i + 1:02d}") for i in range(20)]}, 2004: {"trades": [_t(19.5, "2004-01-20", "B")]}}
    assert BX.best_skips(many) == {(D("2004-01-20"), "B"), (D("2004-01-20"), "A")}              # 21건의 5% = 1.05 → 올림 2건(순손익 순)
    del many[2004]
    assert BX.best_skips(many) == {(D("2004-01-20"), "A")}                                      # 20건의 5% = 딱 1건
    with pytest.raises(BX.NoTrades):
        BX.best_skips({2003: {"trades": []}})
    ctx = BX.Ctx(packs["us", "winning"], BO_YEARS["us"])
    _, runs = BX.plate(ctx, "S")
    skip = BX.best_skips(runs)
    (buy, asset), = skip
    assert sum(any(t["asset"] == asset and t["buy"] == buy for t in r["trades"]) for r in runs.values()) == 2      # 두 구간에 모두 있던 거래
    rows, after = BX.day_rows(ctx, BK.PLATES["S"], ctx.base(), DB.Variant(skip=skip))
    for y in BO_YEARS["us"]:
        left, had = ({(t["asset"], t["buy"]) for t in r[y]["trades"]} for r in (after, runs))
        assert (asset, buy) in had and (asset, buy) not in left and had - left == {(asset, buy)}
        assert buy not in {b for _, b in left}                                                # 그 자리를 그날 다음 순위로 채우지 않는다
        assert after[y]["skips"]["정한 건너뜀"] == 1


def test_cost2_uses_same_costs_for_benchmark(packs):
    pack = packs["us", "losing"]
    ctx = BX.Ctx(pack, BO_YEARS["us"])
    rows, _ = BX.day_rows(ctx, BK.PLATES["S"], ctx.base(), DB.Variant(cost_mult=2.0))
    for r, (a, z) in zip(rows, ctx.bounds()):
        assert r["bench"] == pytest.approx(B.annualized(B.bench_window(pack.rets[["SPX"]], pack.fx, pack.div, a, z, costs=Costs5().scaled(2)))) and r["bench"] < ctx.bench(a, z)


def test_neighbors_and_report_plates():
    got = {k: (v.mult, v.n, v.target) for k, v in BX.neighbor_knobs()}
    assert got == {"vol_mult_lo": (1.0, 5, 2.0), "vol_mult_hi": (3.0, 5, 2.0), "pivot_lo": (1.5, 3, 2.0), "pivot_hi": (1.5, 10, 2.0), "target_r_lo": (1.5, 5, 1.0), "target_r_hi": (1.5, 5, 3.0)}
    assert all((v.sell, v.near, v.gate) == (0.0, 0.85, True) for _, v in BX.neighbor_knobs())
    names = lambda m: [(k, p) for k, p, _ in BX.report_plates(m)]  # noqa: E731
    assert names("us") == [("cash", "S"), ("cost2", "S"), ("at_close", "S"), ("fx_swap", "S"), ("stop_slip", "S"), ("post_size", "P")]
    assert names("kr") == [("cash", "S"), ("cost2", "S"), ("at_close", "S"), ("tax_year", "S"), ("stop_slip", "S"), ("post_size", "P")]
    var = {(m, k): v for m in ("us", "kr") for k, _, v in BX.report_plates(m)}
    assert var["us", "stop_slip"] == var["kr", "stop_slip"] == DB.Variant(stop_slip=0.002) and var["kr", "tax_year"] == DB.Variant(tax_by_year=True)
    assert set(BX._NAMES) == {k for _, k in var} and DB.Variant() == DB.Variant(stop_slip=0.0, tax_by_year=False)      # 기본은 꺼짐


def test_neighbors_change_the_signal_table(packs):
    """이웃이 실제로 다른 신호 표·목표로 돈다(기본 판을 여섯 번 다시 재는 것이 아님)."""
    ctx, err = BX.Ctx(packs["us", "losing"], BO_YEARS["us"]), {}
    _, runs = BX.plate(ctx, "S")
    ro = BX.report_only(ctx, {"S": runs}, err, 2.0)
    assert err == {} and len(set(ro["neighbors"].values())) >= 5
    lo = BX.day_rows(ctx, dict(BX.neighbor_knobs())["pivot_lo"], BK.table(ctx.p.arrays(), n=3))[0]
    assert ro["neighbors"]["pivot_lo"] == pytest.approx(np.mean([r["diff"] for r in lo]))


def test_badges_and_unknown():
    six = lambda *v: dict(zip([k for k, _ in BX.neighbor_knobs()], v))  # noqa: E731
    good = six(1, 1, 1, 1, -1, -1)
    assert BX.badges(0.01, good, 0.01, 1.5) == ([], [])
    assert BX.badges(0.0, six(1, 1, 1, 0.0, -1, -1), 0.0, 1.4999) == (["비용에 약함", "조절값에 민감", "몇 거래 덕", "우연과 구별 안 됨"], [])
    assert BX.badges(None, good, float("nan"), None) == ([], ["비용에 약함", "몇 거래 덕", "우연과 구별 안 됨"])
    assert BX.badges(1, six(1, 1, 1, None, -1, -1), 1, 2) == ([], ["조절값에 민감"])              # 하나를 못 재서 3개인지 4개인지 모름
    assert BX.badges(1, six(1, 1, None, -1, -1, -1), 1, 2) == (["조절값에 민감"], [])             # 못 잰 것이 양수여도 4개가 안 됨
    assert BX.badges(1, six(1, 1, 1, 1, None, None), 1, 2) == ([], [])


def test_trade_statistics(packs):
    ctx = BX.Ctx(packs["kr", "losing"], BO_YEARS["kr"])
    rows, runs = BX.plate(ctx, "P")
    s = BX.plate_summary(rows, runs, 692)
    ts = [t for r in runs.values() for t in r["trades"]]
    assert s["trades"] == len(ts) == sum(r["swaps"] for r in rows) and s["buys_per_year"] == pytest.approx(len(ts) / 6)
    assert s["win_rate"] == pytest.approx(np.mean([t["pnl"] > 0 for t in ts])) and s["narrow_share"] == pytest.approx(np.mean([t["width"] < 0.01 for t in ts]))
    assert s["signals"] == sum(r["signals"] for r in runs.values()) and s["skips"]["미국 휴장"] == sum(r["skips"].get("미국 휴장", 0) for r in runs.values()) > 0
    assert s["early_mean"] == pytest.approx(rows[0]["diff"]) and s["late_mean"] == pytest.approx(rows[1]["diff"])
    nine = [{**rows[0], "year": 2003 + i, "diff": 0.01 + 0.002 * (i % 3)} for i in range(9)]
    got = BX.plate_summary(nine, {}, 692)
    assert got["dsr_overlap"] == V.report(nine, n_trials=692)["dsr_overlap"] is not None and got["nonoverlap_t"] == V.nonoverlap_t({r["year"]: r["diff"] for r in nine})


def test_gone_trades_are_counted(tmp_path):
    """산 뒤 줄이 끊긴 종목: '사라짐 처리' 건수와 '줄이 끝난 종목' 수가 결과 글에 나온다."""
    def make(idx, seed, drift):
        return ramp_after_signal(idx, seed).cut(780 + 25 * seed + 6) if seed == 1 else ramp_after_signal(idx, seed)
    pack = bo_pack("us", make=make, n=24, spy_ret=0.0004)
    _, _, store = run(pack, tmp_path, n_random=1)
    md = (tmp_path / "track-TK_RULE_10-oos.md").read_text(encoding="utf-8")
    assert pack.counts["줄이 끝난 종목"] == 1 and saved(store)["plates"]["S"]["delisted_exits"] == 2      # 두 구간에 모두 있는 거래
    assert "· 사라짐 처리 2건" in md and "· 줄이 끝난 종목 1개" in md and "끊긴 종목" not in md


def test_leader_plates_run_in_window_book(packs):
    for market in ("us", "kr"):
        pack = packs[market, "losing"]
        ctx = BX.Ctx(pack, BO_YEARS[market])
        a, z = ctx.bounds()[0]
        for rebal in "MQ":
            want = B.run_window(pack.rets_until(z), pack.fx, pack.div, a, z, DB.leader_decide(pack, ctx.base()), 1, 10, rebal, pack.kind_of,
                                kr_buy_lag=1 if market == "kr" else 0, tradable=pack.tradable, no_stop=pack.no_stop, tax_skip=pack.tax_skip, late_div=market == "kr")
            assert BX.plate(ctx, f"W_{rebal}")[0][0]["strat"] == pytest.approx(B.annualized(want["liq"]), rel=1e-12)


def test_leader_rows_use_window_end_cut(packs, monkeypatch):
    """W 판은 구간 끝 날 거래가 없는 종목을 한 번 깎은 수익표와 손절 멈춤·연말 제외 표를 쓴다."""
    pack = packs["us", "losing"]
    ctx = BX.Ctx(pack, [2003])
    z, seen = ctx.bounds()[0][1], []
    traded = pack.traded.copy()
    traded[pack.pos(z), 0] = False
    ctx.p = dataclasses.replace(pack, traded=traded)
    real = B.run_window
    monkeypatch.setattr(B, "run_window", lambda rets, *a, **k: seen.append((rets, k)) or real(rets, *a, **k))
    BX.leader_rows(ctx, "Q")
    (rets, kw), = seen
    assert rets.loc[z, pack.cols[0]] == pytest.approx((1 + pack.rets.loc[z, pack.cols[0]]) * 0.7 - 1) and rets.loc[z, pack.cols[1]] == pack.rets.loc[z, pack.cols[1]]
    assert kw["no_stop"] is pack.no_stop and kw["tax_skip"] is pack.tax_skip and kw["late_div"] is False


# ---------------------------------------------------------------- ⑨ 산출물

def _verdicts():
    sp = importlib.util.spec_from_file_location("lab_verdicts_bo", ROOT / "scripts" / "lab_verdicts.py")
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    return m


def test_lab_verdicts_check_accepts_output(packs, tmp_path):
    out, chk = tmp_path / "out", _verdicts()
    for market in ("us", "kr"):
        run(packs[market, "losing"], out, market, n_random=1)
    assert sorted(p.name for p in out.glob("*.json")) == ["track-TK_RULE_10-oos.json", "track-TK_RULE_11-oos.json"]
    text = lambda ids: f"# 가짜 판정\n\n{chk.HEADING}\n\n| 테스트 | 판정 | 이유 |\n|---|---|---|\n" + "\n".join(f"| {i} | 탈락 | 가짜 이유 |" for i in ids) + "\n"  # noqa: E731
    report = tmp_path / "judge.md"
    report.write_text(text(IDS.values()), encoding="utf-8")
    assert chk.check(report, out, lambda s: None) == 0
    report.write_text(text(["TK_RULE_10"]), encoding="utf-8")
    assert chk.check(report, out, lambda s: None) == 1


def _public(out, said):
    return "\n".join([*said, *(p.read_text(encoding="utf-8") for p in sorted(Path(out).iterdir()))])


@MARKETS
def test_no_names_in_outputs(packs, tmp_path, monkeypatch, market):
    said = []
    run(packs[market, "losing"], tmp_path / "ok", market, log=said.append)
    text = _public(tmp_path / "ok", said)
    assert "확인" in text and "거래 " in text and not [w for w in BO_WORDS if w in text]
    said = []
    monkeypatch.setattr(BX, "random_means", lambda *a: (_ for _ in ()).throw(ValueError("KS_900010: 가격 없음 TEST01")))      # 예외 글자에 이름이 있어도 종류만 적는다
    rc, conn, store = run(packs[market, "winning"], tmp_path / "bad", market, log=said.append)
    text = _public(tmp_path / "bad", said) + json.dumps([store.puts, conn.rows], ensure_ascii=False)
    assert rc == 3 and "측정 실패" in text and not [w for w in BO_WORDS if w in text]


def test_no_names_when_stock_file_is_missing(tmp_path):
    """종목 파일을 못 읽어 자료 대기로 끝난 실행(실제 읽기 경로)."""
    def tweak(st):
        st.jsons["lab/track/gates.json"] = G10
        st.boom.add("prices/TEST02.parquet")
        del st.frames["prices/TEST03.parquet"]
    said, conn = [], Conn()
    rc = BX.run_oos(conn, us_store(3, tweak=tweak), SP.REGISTRY["TK_RULE_10"], "sha", "CODE", tmp_path, said.append)
    text = _public(tmp_path, said)
    assert rc == 0 and "자료 대기" in text and "읽기 실패 RuntimeError" in text and "파일 없음" in text and not [w for w in BO_WORDS if w in text]
    assert not any("experiments" in s for s, _ in conn.sqls)                                  # 잠그지도 시도 수를 읽지도 않았다


def test_docs_mention_both_ids():
    for name in ("LAB.md", "LAB_FORECAST.md", "LAB_RESULTS.md", "LAB_RUN.md", "DATA_SOURCES.md", "PM_HANDOFF.md", "architecture.json"):
        text = (ROOT / "docs" / name).read_text(encoding="utf-8")
        assert re.search(r"TK_RULE_10·11|TK_RULE_5~11", text), name
    json.loads((ROOT / "docs" / "architecture.json").read_text(encoding="utf-8"))
    lab, runs = ((ROOT / "docs" / n).read_text(encoding="utf-8") for n in ("LAB.md", "LAB_RUN.md"))
    assert "### 규칙 8 보강: 추세선 돌파 TK_RULE_10·11 등록·확인(#808 Step 2)" in lab
    for s in ("borun.py", "bogates.py", "160분", "150분", *(BX.US_LOST, BX.KR_MET, BX.B_COST, BX.B_KNOB, BX.B_FEW, BX.B_LUCK)):
        assert s in lab, s
    for s in ("ids=TK_RULE_11 period=valid", "ids=TK_RULE_10 period=valid", "하나씩", "종료 코드 2", "oos_mix"):
        assert s in runs, s
    assert runs.index("ids=TK_RULE_11 period=valid") < runs.index("ids=TK_RULE_10 period=valid")
    assert TR.DOC_TRIALS == 678 and pd.Timestamp("2025-06-30") == TR.R.LAST
