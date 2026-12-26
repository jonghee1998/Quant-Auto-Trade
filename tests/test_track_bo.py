"""추세선 돌파(Fable 설계 #808) TK_RULE_10·11: 등록·확인 한 번(잠금·장부 7줄)·통과 기준(대표 판과 깎기 없는 판)·상태 문장·딱지·잠그기 전 멈춤·시간 마감·보고만 항목.
한 번만 다시 재는 절차·무효 표시·차이 표는 test_track_rerun.py. 합성 시세·가짜 종목·가짜 저장소/연결만 — 인터넷·DB 없음."""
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
from bohelp import BO_WORDS, BO_YEARS, BoConn, BoSql, BoStore, Conn, D, bo_pack, first_run, gates_ok, ramp_after_signal, us_store

from quant import dbconn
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
from tests import test_track_conn as TC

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
    conn = conn if conn is not None else BoConn()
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
    conn = BoConn()
    for market in ("us", "kr"):
        before, store = len(conn.rows), BoStore(gates_ok(IDS[market]))
        rc, conn, store = run(packs[market, "losing"], tmp_path, market, conn=conn, store=store)
        rows, sid = conn.rows[before:], IDS[market]
        assert rc == 0 and [r["strategy"] for r in rows] == [f"{sid}_OOS2_LOCK", *(f"{sid}_OOS2_{p}" for p in SEVEN)]
        assert all(r["period"] == "oos_mix" and r["final"] is False for r in rows)
        js = saved(store, market)
        for r in rows[1:]:
            got = r["metrics"]
            assert got == {"mean": js["plates"][r["params"]["plate"]]["mean"], "n_windows": 2, "error": None} and math.isfinite(got["mean"])
        assert [k for k, _ in store.log] == [f"lab/track/{sid}/oos.json"] * 2                 # 판정을 먼저, 보고만까지 잰 뒤 다시
        first, last = (x for _, x in store.log)
        assert first["report_only"] is None and last["report_only"] and first["status"] == last["status"]
        assert len(last["report_only"]["neighbors"]) == last["report_only"]["neighbors_measured"] == 6
        assert last["errors"] == last["report_errors"] == {} and last["trials"] == {"prior": 678, "this": 28}
        assert json.loads((tmp_path / f"track-{sid}-oos.json").read_text(encoding="utf-8")) == last
    assert len(conn.locks()) == 2 and len(conn.lines()) == 14                                 # 깎기 없는 판·맞수·고루 들기·이웃·보고만 판은 줄이 없다


def test_rule1_lock_does_not_block_rule10(packs, tmp_path):
    lock = lambda s: {"strategy": s, "params": {}, "period": "oos_us", "metrics": {}, "final": False}  # noqa: E731
    others = [lock("TK_RULE_1_OOS2_LOCK"), lock("TK_RULE_1_OOS_US_BOWL_M_rule"), lock("TK_RULE_11_OOS2_LOCK")]
    rc, conn, _ = run(packs["us", "losing"], tmp_path, conn=BoConn(first_run("TK_RULE_10") + others))
    assert rc == 0 and conn.locks() == ["TK_RULE_10_OOS2_LOCK"]
    from quant.kr import oneshot
    assert oneshot.taken(conn, "TK_RULE_1_OOS2") == ["TK_RULE_1_OOS2_LOCK"]                      # 반대쪽도 막지 않는다
    assert len(oneshot.taken(conn, "TK_RULE_10_OOS")) == len(oneshot.taken(conn, "TK_RULE_10_OOS2")) == 8      # 옛 줄과 새 줄도 서로 섞이지 않는다


def test_reopens_connection_after_every_long_step(packs, tmp_path, monkeypatch):
    """자료 읽기·누적 시도 읽기·판 계산이 끝날 때마다 옛 연결이 끊겨도 잠금 1줄 + 장부 7줄이 새 연결로 남는다."""
    net = TC.Net(monkeypatch)
    net.rows += first_run("TK_RULE_10")

    class Cur(BoSql, TC.Cur):
        pass
    monkeypatch.setattr(TC, "Cur", Cur)
    for k, v in vars(BoConn()).items():
        if k in ("said", "fail", "defs", "grants"):
            monkeypatch.setattr(TC.Conn, k, v, raising=False)
    net.live.dead = True                                                                      # 관문을 확인하는 동안 이미 끊김
    plate, prior = BX.plate, BX.prior_trials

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
        got = plate(ctx, name)
        if ctx.p.cut == 0.0:                                                                  # 깎기 없는 판은 장부에 쓰지 않는다
            return got
        net.event("plate")
        net.live.dead = True
        return got
    monkeypatch.setattr(BD, "load", load)
    monkeypatch.setattr(BX, "prior_trials", count)
    monkeypatch.setattr(BX, "plate", measure)
    rc = BX.run_oos(net.first, BoStore(gates_ok("TK_RULE_10")), SP.REGISTRY["TK_RULE_10"], "sha", "CODE", tmp_path, lambda s: None, years=BO_YEARS["us"], n_random=1)
    assert rc == 0 and net.locks() == ["TK_RULE_10_OOS_LOCK", "TK_RULE_10_OOS2_LOCK"] and [r["strategy"] for r in net.results()[7:]] == [f"TK_RULE_10_OOS2_{p}" for p in SEVEN]
    assert net.events == ["fresh", "load", "fresh", "prior", "fresh", "lock"] + ["plate", "fresh", "row"] * 7 and net.connectors == [dbconn.limited] * 10


def test_no_database_stops_before_measuring(packs, tmp_path, monkeypatch):
    monkeypatch.setattr(BX, "plate", boom(AssertionError))
    with pytest.raises(SystemExit):
        BX.run_oos(None, BoStore(gates_ok("TK_RULE_10")), SP.REGISTRY["TK_RULE_10"], "sha", "CODE", tmp_path, lambda s: None, pack=packs["us", "losing"], years=BO_YEARS["us"])


# ---------------------------------------------------------------- ③ 통과 기준

GOOD = dict(mean_diff=0.01, eq_mean=0.01, rand_p90=0.005, tax_mean=0.01, n_windows=18, expected=18)
M0 = 1 / 64                                                         # 2의 거듭제곱: 구간 평균에 반올림이 없어 '정확히 0'을 시험할 수 있다
FINE = {"mean": M0, "eq": M0, "margin": M0 / 2, "tax": M0}


def _ev(rep=None, uncut=None, n=18, n0=18):
    """두 판의 값을 정한 판정 재료. evaluate가 실제로 만드는 모양 그대로(계산만 가짜)."""
    a, b = {**FINE, **(rep or {})}, {**FINE, **(uncut or {})}
    return _evaluate({"rep": a, "uncut": b}, 18, {"rep": n, "uncut": n0})[0]


def _evaluate(want, years, n=None):
    """evaluate를 진짜로 부른다: 판 S·고루 들기·세금 중립·맞수의 구간 값을 want대로 되게 만든 가짜만 끼운다. None = 그 계산이 오류."""
    n = n or {"rep": years, "uncut": years}
    who = lambda c: "uncut" if c.p.cut == 0.0 else "rep"  # noqa: E731
    ys = list(range(2003, 2003 + years))

    def rows(k):
        m = want[k]["mean"]
        if m is None:
            raise ZeroDivisionError("가짜 오류")
        return [{"year": y, "strat": 0.125 + m, "bench": 0.125, "diff": m} for y in ys[:n[k]]]

    def other(k, field):
        if want[k][field] is None:
            raise ZeroDivisionError("가짜 오류")
        return [{"year": y, "strat": 0.125 + want[k]["mean"] - want[k][field]} for y in ys]
    ctx, plain = (type("C", (), {"p": type("P", (), {"cut": c})(), "years": ys})() for c in (0.3, 0.0))
    errors = {}
    with pytest.MonkeyPatch.context() as m:
        m.setattr(BX, "plate", lambda c, name: (rows(who(c)), {"who": who(c)}))
        m.setattr(BX, "equal_rows", lambda c: other(who(c), "eq"))
        m.setattr(BX, "harvest", lambda c, round_trip_fx=False: {r["year"]: r["strat"] for r in other("rep", "tax")})
        m.setattr(BX, "random_means", lambda c, run, k: [boom()() if want[run["who"]]["margin"] is None else want[run["who"]]["mean"] - want[run["who"]]["margin"]] * k)
        try:
            tabs = {"S": rows("rep")}
        except ZeroDivisionError:
            tabs, errors["plate_S"] = {}, "ZeroDivisionError"
        got = BX.evaluate(ctx, plain, tabs, {"S": {"who": "rep"}}, 3, errors)
    return got, errors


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
        assert ("39%뿐" in md) is ((market, kind) == ("us", "winning")) and ("배당만큼 다르다" in md) is (market == "us")
        weak = [w for w in ("W_M", "W_Q") if js["plates"][w]["mean"] <= 0]
        assert ("기준을 매일 신호로 넓힐지" in md) is (kind == "winning" and bool(weak))
        assert "덜 들어서 이긴 것" in md and "덜 들어서 이긴 것" not in js["report_only"]["badges"]      # 문장으로만, 자동 딱지가 아니다


def test_weak_leader_plate_asks_human(packs, tmp_path):
    _, _, store = run(packs["kr", "winning"], tmp_path, "kr")
    js = saved(store, "kr")
    line = lambda m, q: [x for x in BX.to_md({**js, "plates": {**js["plates"], "W_M": {**js["plates"]["W_M"], "mean": m}, "W_Q": {**js["plates"]["W_Q"], "mean": q}}}).splitlines()  # noqa: E731
                         if "기준을 매일 신호로 넓힐지" in x]
    assert line(0.01, 0.01) == [] and "W_M는 미달" in line(0.0, 0.01)[0] and "W_M·W_Q는 미달" in line(-0.01, None)[0]


def test_sure_loss_wins_over_other_errors(packs, tmp_path, monkeypatch):
    for m, lost in (("us", BX.US_LOST), ("kr", "탈락")):
        assert BX.status_of(m, _ev(dict(mean=-0.01, eq=None, margin=None, tax=None)), {"random": "X"}) == (lost, "탈락")
        assert BX.status_of(m, _ev(dict(eq=0.0, margin=None)), {"random": "X"})[0] == lost
        assert BX.status_of(m, _ev(dict(margin=0.0, tax=None)), {"tax_matched": "X"})[0] == lost
        assert BX.status_of(m, _ev(dict(tax=-1e-9, eq=float("nan"))), {"equal_hold": "X"})[0] == lost
        assert BX.status_of(m, _ev(dict(mean=-0.01), n=17), {"plate_S": "Short"}) == ("측정 실패", "판정 불가")      # 구간이 모자라면 졌다고도 할 수 없다
    monkeypatch.setattr(BX, "random_means", boom())
    rc, conn, store = run(packs["us", "losing"], tmp_path)
    js = saved(store)
    assert rc == 3 and js["status"] == BX.US_LOST and js["pass"] is False and js["errors"] == {"random": "ZeroDivisionError", "uncut_random": "ZeroDivisionError"} and len(conn.lines()) == 7


def test_criteria_use_the_worse_side():
    """②③은 두 판 가운데 나쁜 쪽: 한 판에서만 넘으면 미달. 대표에서만 넘었으면 '깎기 가정 덕' 딱지."""
    ok, err = _evaluate({"rep": FINE, "uncut": FINE}, 18)
    assert ok["verdict"]["pass"] is True and err == {} and BX.status_of("us", ok, err)[0] == "보류" and ok["rand_p90"] == M0 / 2
    for field, c, badge in (("eq", "c2", BX.B_EQ), ("margin", "c3", BX.B_RAND)):
        for bad in (0.0, -0.02):
            for side in ("rep", "uncut"):
                ev = _ev(**{side: {field: bad}})
                assert [k for k, v in ev["verdict"].items() if not v] == [c, "pass"], (field, bad, side)
                assert BX.status_of("kr", ev, {})[0] == "탈락"
                on, unknown = BX.new_badges("kr", ev, {"stop_slip": 0.01, "tax_year": 0.01}, {})
                assert (badge in on) is (side == "uncut") and unknown == []
    assert BX.B_EQ == "② 깎기 가정 덕" and BX.B_RAND == "③ 깎기 가정 덕"
    # ③은 90분위끼리가 아니라 판마다의 폭을 견준다: 깎기 없는 판이 더 높아도 그 맞수가 더 높으면 미달
    ev = _ev(uncut={"mean": 0.05, "margin": -0.001})
    assert ev["margin"] == pytest.approx(-0.001) and ev["rand_p90"] == pytest.approx(M0 + 0.001) and ev["verdict"]["c3"] is False
    ev = _ev(uncut={"mean": 0.002, "margin": 0.001, "eq": 0.004})
    assert ev["margin"] == pytest.approx(0.001) and ev["rand_p90"] == pytest.approx(M0 - 0.001) and ev["eq_mean"] == pytest.approx(0.004) and ev["verdict"]["pass"] is True
    assert _ev(dict(margin=0.0), dict(margin=0.0))["verdict"]["c3"] is False                      # 두 판 폭이 모두 정확히 0


def test_one_side_error_is_unmeasured_unless_other_lost():
    for field, c, key in (("eq", "c2", {"rep": "equal_hold", "uncut": "uncut_equal_hold"}), ("margin", "c3", {"rep": "random", "uncut": "uncut_random"})):
        for broken, other in (("rep", "uncut"), ("uncut", "rep")):
            ev, err = _evaluate({broken: {**FINE, field: None}, other: FINE}, 18)
            assert err == {key[broken]: "ZeroDivisionError"} and ev["eq_mean" if field == "eq" else "rand_p90"] is None and ev["verdict"][c] is False
            assert BX.status_of("us", ev, err) == ("측정 실패", "판정 불가")                      # 다른 판이 양수
            ev, err = _evaluate({broken: {**FINE, field: None}, other: {**FINE, field: -0.001}}, 18)
            assert ev["eq_mean" if field == "eq" else "rand_p90"] is None and BX.status_of("us", ev, err) == (BX.US_LOST, "탈락")      # 다른 판이 이미 졌음
    ev, err = _evaluate({"rep": FINE, "uncut": {**FINE, "mean": None}}, 18)                       # 깎기 없는 판 S 자체가 오류
    assert err == {"uncut_S": "ZeroDivisionError"} and (ev["eq_mean"], ev["rand_p90"]) == (None, None) and BX.status_of("us", ev, err)[0] == "측정 실패"
    ev, err = _evaluate({"rep": {**FINE, "mean": None}, "uncut": {**FINE, "eq": -0.001}}, 18)      # 대표 판이 오류여도 깎기 없는 판이 ②에서 졌음
    assert BX.status_of("us", ev, err)[0] == BX.US_LOST


def test_short_uncut_plate_is_unknown():
    """깎기 없는 판의 구간이 모자라면 겹치는 해만의 평균으로 이기거나 지지 않는다."""
    for bad in ({}, {"eq": -0.01}):
        ev, err = _evaluate({"rep": FINE, "uncut": {**FINE, **bad}}, 18, {"rep": 18, "uncut": 17})
        assert err["uncut_S"] == err["uncut_equal_hold"] == "Short" and ev["eq_mean"] is None and BX.status_of("us", ev, err)[0] == "측정 실패"
        assert set(BX.new_badges("us", ev, {"stop_slip": 0.01}, IDENT)[1]) == {BX.B_EQ, BX.B_RAND}      # ①④는 대표가 넘어 '깎기 가정에 달림'은 확실히 아니다


def test_margin_rounding_never_passes_a_loss():
    """대표 평균 − 폭이 반올림돼도 폭이 0 이하면 늘 미달, 아주 큰 값도 오류가 아니다."""
    for mean in (0.01, 1e-300, 1e300):
        for margin in (0.0, -1e-320, -1e-30, -mean):
            side = {"mean": mean, "margin": margin}
            assert V.judge_bo(mean, 1.0, BX._minus(mean, BX._worse(side["margin"], 1.0)), 1.0, 18, 18)["c3"] is False
    assert V.judge_bo(1e300, 1.0, BX._minus(1e300, 1e299), 1.0, 18, 18)["c3"] is True
    assert BX._minus(1e308, -1e308) == float("inf") and V.judge_bo(1e308, 1.0, float("inf"), 1.0, 18, 18)["c3"] is False


IDENT = {"지수 구간 둘 이상인 기호": 7, "정체 제외 구간": 3}


def test_lost_only_because_of_cut_badge(packs, tmp_path, monkeypatch):
    """①·④ 미달인데 깎기 없는 판이 넷 충족이면 딱지만 붙고 상태는 탈락 그대로다."""
    on = lambda ev: BX.new_badges("us", ev, {"stop_slip": 0.01}, IDENT)[0]  # noqa: E731
    for rep in ({"mean": -0.01}, {"tax": 0.0}, {"mean": 0.0, "tax": -0.01}):
        high = {"mean": 4 * M0}                                                                  # 세금 중립 기준은 두 판이 같으므로 깎기 없는 판은 더 높아야 ④를 넘는다
        ev = _ev(rep, high)
        assert on(ev) == [BX.B_CUT] == ["탈락(깎기 가정에 달림)"] and BX.status_of("us", ev, {}) == (BX.US_LOST, "탈락")
        for bad in ("eq", "margin"):
            assert BX.B_CUT not in on(_ev(rep, {**high, bad: -0.01}))                                     # 깎기 없는 판도 하나라도 못 넘으면 아님
        assert BX.B_CUT not in on(_ev({**rep, "tax": -0.5}, {"mean": -0.01}))
    assert on(_ev()) == [] and on(_ev({"eq": -0.01})) == []                                       # 대표가 ①④를 넘었거나 ②만 미달
    real = BX.plate                                                                               # 실행기 끝까지: 대표 판만 지게 만든다
    monkeypatch.setattr(BX, "plate", lambda ctx, name: real(ctx, name) if name != "S" or ctx.p.cut == 0.0 else (
        [{**r, "strat": r["strat"] - 1.0, "diff": r["diff"] - 1.0} for r in real(ctx, name)[0]], real(ctx, name)[1]))
    _, _, store = run(packs["us", "winning"], tmp_path)
    js = saved(store)
    assert js["status"] == BX.US_LOST and js["verdict_hint"] == "탈락" and BX.B_CUT in js["report_only"]["badges"]
    assert BX.B_CUT in (tmp_path / "track-TK_RULE_10-oos.md").read_text(encoding="utf-8")


def test_new_badges_on_off_unknown():
    us, kr = (lambda ev, slip=0.01, **c: BX.new_badges("us", ev, {"stop_slip": slip}, {**IDENT, **c})), (lambda ev, slip=0.01, tax=0.01: BX.new_badges("kr", ev, {"stop_slip": slip, "tax_year": tax}, {}))
    assert us(_ev()) == ([], []) and kr(_ev()) == ([], [])
    for f in (us, kr):
        assert f(_ev(), 0.0) == (["손절 체결에 약함"], []) and f(_ev(), None) == f(_ev(), float("nan")) == ([], [BX.B_SLIP])
    assert kr(_ev(), tax=0.0) == (["거래세 가정 덕"], []) and kr(_ev(), tax=None) == ([], [BX.B_KRTAX])
    assert BX.B_KRTAX not in kr(_ev({"mean": -0.01}), tax=-0.02)[0] and kr(_ev({"mean": -0.01}, {"mean": -0.01}), tax=None) == ([], [])      # 대표가 이미 졌으면 거래세 덕이 아니다
    # 기호 정체: 합 10은 꺼짐, 11은 켜짐, 모르면 모름. 한국에는 없다
    assert us(_ev(), **{"정체 제외 구간": 4}) == (["기호 정체 미확인 큼"], []) and BX.ID_MAX == 10
    assert us(_ev(), **{"정체 제외 구간": None}) == ([], [BX.B_ID]) and BX.new_badges("us", _ev(), {"stop_slip": 1}, {}) == ([], [BX.B_ID])
    # 못 잰 판
    assert kr(_ev({"mean": -0.01}, {"margin": None})) == ([], [BX.B_CUT, BX.B_RAND])
    assert kr(_ev({"mean": -0.01}, {"margin": None, "eq": -0.01})) == ([BX.B_EQ], [BX.B_RAND])     # 다른 기준이 이미 졌으면 '깎기 가정에 달림'은 확실히 아니다
    assert kr(_ev({"tax": None})) == ([], [BX.B_CUT]) and kr(_ev({"eq": None}, {"eq": None})) == ([], [BX.B_EQ])
    assert kr(_ev({"eq": -0.01}, {"eq": None})) == ([], []) and kr(_ev({"eq": None})) == ([], [])     # 한쪽만으로 확실히 아닌 경우


def test_tax_criterion_uses_benchmark_without_fx(packs, tmp_path):
    from quant.lab.track import windows3 as W3
    pack = packs["us", "winning"]
    _, _, store = run(pack, tmp_path)
    js, ctx = saved(store), BX.Ctx(pack, BO_YEARS["us"])
    rows = BX.plate(ctx, "S")[0]
    want = {fx: np.mean([r["strat"] - W3.harvest_bench(pack.rets[["SPX"]], pack.fx, pack.div, [r["year"]], us_calendar=True, round_trip_fx=fx)[r["year"]] for r in rows]) for fx in (False, True)}
    assert js["values"]["tax_mean"] == js["values"]["sides"]["rep"]["tax"] == pytest.approx(want[False]) and js["report_only"]["tax_fx_mean"] == pytest.approx(want[True])
    assert want[False] < want[True]                                                               # 환전비를 뺀 기준이 더 높아 통과가 더 어렵다
    md = (tmp_path / "track-TK_RULE_10-oos.md").read_text(encoding="utf-8")
    assert f"옛 방식(환전비를 낸 기준)의 기준 4 값: {want[True] * 100:+.2f}%p" in md and f"기준 4 세금 중립 기준(환전비 뺌) 대비 평균 {want[False] * 100:+.2f}%p" in md


def test_uncut_side_is_measured_on_uncut_pack(packs, tmp_path):
    """깎기 없는 판은 cut=0으로 만든 묶음에서 S·고루 들기·맞수(그 판의 기록을 따라 함)를 다시 잰 값이다."""
    def make(idx, seed, drift):
        return ramp_after_signal(idx, seed).cut(780 + 25 * seed + 6) if seed in (1, 3, 5) else ramp_after_signal(idx, seed)
    from bohelp import bo_raw
    raw = bo_raw("us", make=make, n=24, spy_ret=0.0004)
    _, _, store = run(BD.build(raw), tmp_path, n_random=2)
    side = saved(store)["values"]["sides"]
    for who, cut in (("rep", None), ("uncut", 0)):
        pack = BD.build(raw, cut)
        ctx = BX.Ctx(pack, BO_YEARS["us"])
        rows, runs = BX.plate(ctx, "S")
        m, p90 = np.mean([r["diff"] for r in rows]), np.percentile(BX.random_means(ctx, runs, 2), 90)
        eq = np.mean([r["strat"] - e["strat"] for r, e in zip(rows, BX.equal_rows(ctx))])
        assert (side[who]["mean"], side[who]["eq"], side[who]["margin"]) == (pytest.approx(m), pytest.approx(eq), pytest.approx(m - p90))
    assert side["uncut"]["mean"] > side["rep"]["mean"]


@pytest.mark.parametrize("name", ["random_means", "equal_rows", "harvest"])
def test_calc_error_without_loss_is_unmeasured(packs, tmp_path, monkeypatch, name):
    monkeypatch.setattr(BX, name, boom())
    rc, conn, store = run(packs["us", "winning"], tmp_path)
    js = saved(store)
    keys = {"random_means": {"random", "uncut_random"}, "equal_rows": {"equal_hold", "uncut_equal_hold"}, "harvest": {"tax_matched"}}[name]
    assert rc == 3 and (js["status"], js["verdict_hint"], js["pass"]) == ("측정 실패", "판정 불가", False) and js["errors"] == dict.fromkeys(keys, "ZeroDivisionError")
    assert sum(js["criteria"].values()) == 3 and conn.locks() == ["TK_RULE_10_OOS2_LOCK"]     # 잠금은 그대로
    md = (tmp_path / "track-TK_RULE_10-oos.md").read_text(encoding="utf-8")
    assert "같은 구간으로 다시 재지 않는다(실시간 기록으로만)" in md and "TK_RERUN" not in md


def test_plate_error_is_recorded(packs, tmp_path, monkeypatch):
    orig = BX.plate
    monkeypatch.setattr(BX, "plate", lambda ctx, name: boom()() if name == "S" else orig(ctx, name))
    rc, conn, store = run(packs["us", "winning"], tmp_path)
    js = saved(store)
    assert rc == 3 and js["status"] == "측정 실패" and js["errors"] == {"plate_S": "ZeroDivisionError", "uncut_S": "ZeroDivisionError"}
    assert [r["metrics"]["error"] for r in conn.lines()] == [None] * 4 + ["ZeroDivisionError"] + [None] * 2 and conn.lines()[4]["metrics"]["mean"] is None
    assert js["pairs"]["S − H"]["mean"] is None and js["pairs"]["S − H"]["holds"] is None and js["pairs"]["PA − P"]["n"] == 2


def test_short_equal_hold_is_unknown(packs, tmp_path, monkeypatch):
    """비교 상대의 시작 해가 하나라도 다르면 겹치는 해만의 평균으로 통과시키지 않는다."""
    orig = BX.equal_rows
    monkeypatch.setattr(BX, "equal_rows", lambda ctx: orig(ctx)[:1])
    rc, _, store = run(packs["us", "winning"], tmp_path)
    js = saved(store)
    assert rc == 3 and js["status"] == "측정 실패" and js["errors"] == {"equal_hold": "Short", "uncut_equal_hold": "Short"} and js["values"]["eq_mean"] is None and js["criteria"]["c2"] is False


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
    assert rc == 0 and conn.added == [] and store.puts == {} and conn.said == [] and store.did("copy") == []      # 잠금 0줄·결과 0줄, 옛 기록도 건드리지 않음
    js = json.loads((tmp_path / "track-TK_RULE_10-oos.json").read_text(encoding="utf-8"))
    assert js["status"] == status and js["pass"] is False and said
    want = {"SPY 시가 빈 날": "SPY 시가(빈 날 1일)", "잘린 구간": "구간 1개 잘림(날짜 모자람)", "후보 수 모자람": "후보 5개 미만인 해 1개(2005)"}.get(case)
    assert want is None or any(want in m for m in js["missing"])


# ---------------------------------------------------------------- ⑥ 실행기 연결(run.run)

def test_confirm_one_id_at_a_time(packs, tmp_path, monkeypatch):
    monkeypatch.setattr(BD, "load", boom(AssertionError))
    for ids in (["TK_RULE_10", "TK_RULE_11"], ["TK_RULE_10", "TK_RULE_1"], ["TK_RULE_5", "TK_RULE_11"]):
        conn, store, said = BoConn(), BoStore(gates_ok(*ids)), []
        assert TR.run(conn, store, ids, "oos", "sha", tmp_path, said.append, code="CODE") == 2
        assert conn.added == [] and store.puts == {} and any("하나씩 돌린다" in s for s in said)
    asked = []
    monkeypatch.setattr(BD, "load", lambda conn, store, market: asked.append(market) or (packs[market, "losing"], []))
    monkeypatch.setattr(TB, "BO", {k: dataclasses.replace(v, years=tuple(BO_YEARS[v.market])) for k, v in TB.BO.items()})
    monkeypatch.setattr(BX, "N_RANDOM_OK", (2, 1))
    conn, store = BoConn(), BoStore(gates_ok("TK_RULE_10", "TK_RULE_11", n_random=2))
    assert TR.run(conn, store, ["TK_RULE_11"], "oos", "sha", tmp_path, lambda s: None, code="CODE") == 0
    assert asked == ["kr"] and [r["strategy"] for r in conn.added] == ["TK_RULE_11_OOS2_LOCK", *(f"TK_RULE_11_OOS2_{p}" for p in SEVEN)]
    assert saved(store, "kr")["values"]["rand_n"] == 2                                       # 관문이 정한 맞수 수를 쓴다


def test_other_requests_unchanged(tmp_path, monkeypatch):
    """돌파 id가 없는 요청은 여럿이어도 예전처럼 차례로 돈다."""
    seen = []
    monkeypatch.setattr(TR, "_oos", lambda conn, store, spec, *a: seen.append(spec.id) or 0)
    assert TR.run(None, BoStore(), ["TK_RULE_1", "TK_RULE_2"], "oos", "sha", tmp_path, lambda s: None) == 0 and seen == ["TK_RULE_1", "TK_RULE_2"]


def test_disc_does_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(TR, "_disc", boom(AssertionError))
    conn, store, said = BoConn(), BoStore(G10), []
    assert TR.run(conn, store, ["TK_RULE_10"], "disc", "sha", tmp_path, said.append) == 0
    assert conn.added == [] and store.puts == {} and any("탐색 없음" in s for s in said)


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
    c, conn, late, table = Clock(), BoConn(), [], BK.table
    monkeypatch.setattr(BK, "table", lambda *a, **k: late.append(c.t) or table(*a, **k))

    class Late(BoStore):
        def put_json(self, key, obj):
            super().put_json(key, obj)
            c.t = OVER                                                                        # 판정을 저장한 직후 160분이 지남
    rc, conn, store = run(packs["us", kind], tmp_path, store=Late(G10), conn=conn, clock=c)
    first, last = (x for _, x in store.log)
    assert rc == rc0 and last["status"] == first["status"] == (BX.US_LOST if kind == "losing" else "보류") and last["criteria"] == first["criteria"] and last["errors"] == {}
    assert set(last["report_errors"].values()) == {"TimeBudget"} and len(last["report_errors"]) == 6 + 1 + 6 + 1
    assert last["report_only"]["badges"] == [] and set(last["report_only"]["badges_unknown"]) == {BX.B_COST, BX.B_KNOB, BX.B_FEW, BX.B_LUCK, BX.B_SLIP}
    assert len(conn.lines()) == 7 and late == [0.0, 0.0]                                      # 두 묶음의 기본 신호 표만. 마감 뒤에는 이웃의 신호 표도 새로 만들지 않는다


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

    def slow_harvest(ctx, round_trip_fx=False):
        got = harvest(ctx, round_trip_fx)
        c.t = OVER if before else c.t
        return got
    monkeypatch.setattr(DB, "run_random", rival)
    monkeypatch.setattr(BX, "harvest", slow_harvest)
    rc, conn, store = run(packs["us", kind], tmp_path, clock=c, n_random=5)
    js = saved(store)
    assert rc == 3 and js["status"] == status and js["errors"] == {"random": "TimeBudget", "uncut_S" if before else "uncut_random": "TimeBudget"} and js["values"]["rand_p90"] is None and js["pass"] is False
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
    assert [r["strategy"][16:] for r in rows] == SEVEN and [r["metrics"]["error"] for r in rows] == [None, None] + ["TimeBudget"] * 5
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
    assert len(seen) == calls and [r["strategy"][16:] for r in rows] == SEVEN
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
        assert rc == 3 and js["status"] == status and set(js["errors"]) == {"plate_W_M", "plate_W_Q", "equal_hold", "tax_matched", "random", "uncut_S"}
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
    assert set(BX._NAMES) == {k for _, k in var} | {"best5_out"} and DB.Variant() == DB.Variant(stop_slip=0.0, tax_by_year=False)      # 기본은 꺼짐


def test_neighbors_change_the_signal_table(packs):
    """이웃이 실제로 다른 신호 표·목표로 돈다(기본 판을 여섯 번 다시 재는 것이 아님)."""
    ctx, err = BX.Ctx(packs["us", "losing"], BO_YEARS["us"]), {}
    rows, runs = BX.plate(ctx, "S")
    ro = BX.report_only(ctx, rows, {"S": runs}, _ev(), err, 2.0)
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


@MARKETS
def test_window_values_match_the_old_ones(packs, tmp_path, market):
    """다시 잴 수 없어 남기는 구간별 값: 구간표·장부 결과와 같고, 기존 값(windows·trades·win_rate)과 맞는다."""
    _, conn, store = run(packs[market, "losing"], tmp_path, market, n_random=1)
    ctx = BX.Ctx(packs[market, "losing"], BO_YEARS[market])
    for name, c in saved(store, market)["plates"].items():
        rows, runs = BX.plate(ctx, name)
        by, avg = c["by_window"], c["avg"]
        assert list(by) == [str(y) for y in BO_YEARS[market]] == list(c["windows"]) and set(avg) == {"strat", "bench", "mdd_worst", "trades", "win_rate"}
        for r in rows:
            w = by[str(r["year"])]
            assert set(w) == {"strat", "bench", "mdd", "trades", "win_rate"} and (w["strat"], w["bench"], w["mdd"]) == (r["strat"], r["bench"], r["mdd"])
            assert w["strat"] - w["bench"] == pytest.approx(c["windows"][str(r["year"])])
            if name in BX.DAY_PLATES:
                ts = runs[r["year"]]["trades"]
                assert w["trades"] == len(ts) and w["win_rate"] == (pytest.approx(np.mean([t["win"] for t in ts])) if ts else None)
            else:
                assert w["trades"] == r["swaps"] > 0 and w["win_rate"] is None
        assert avg["mdd_worst"] == min(w["mdd"] for w in by.values()) == c["mdd_worst"] and avg["trades"] == sum(w["trades"] for w in by.values()) / 2
        assert avg["strat"] == pytest.approx(np.mean([r["strat"] for r in rows])) and avg["strat"] - avg["bench"] == pytest.approx(c["mean"])
        if name in BX.DAY_PLATES:
            assert sum(w["trades"] for w in by.values()) == c["trades"] > 0
        else:
            assert avg["win_rate"] is None
    assert all(set(r["metrics"]) == {"mean", "n_windows", "error"} for r in conn.lines())       # 장부 DB 줄에는 더 넣지 않는다


def test_window_values_edges(recwarn):
    row = lambda y, **k: {"year": y, "strat": 0.5, "bench": 0.25, "diff": 0.25, "mdd": -0.1, "mdd_spx": -0.2, "swaps": 3, "stops": 0, "tax": {}, "cost": {}, **k}  # noqa: E731
    game = lambda *wins: {"trades": [{"win": w} for w in wins]}  # noqa: E731
    by, avg = BX.window_values([row(2003), row(2004, strat=0.25, mdd=-0.3), row(2005)], {2003: game(True, False), 2004: game(), 2005: game(True)})
    assert by["2004"] == {"strat": 0.25, "bench": 0.25, "mdd": -0.3, "trades": 0, "win_rate": None}      # 거래 0건
    assert avg == {"strat": pytest.approx(1.25 / 3), "bench": 0.25, "mdd_worst": -0.3, "trades": 1.0, "win_rate": 0.75}      # 승률은 아는 두 구간의 평균
    by, avg = BX.window_values([row(2003), row(2004)], {2003: game(True)})                        # 장부 결과에 그 해가 없음
    assert (by["2004"]["trades"], by["2004"]["win_rate"]) == (None, None) and avg["trades"] is None and avg["win_rate"] == 1.0
    assert BX.window_values([row(2003)], {2003: game()})[1]["win_rate"] is None                    # 모두 모름
    by, avg = BX.window_values([row(2003), row(2004, swaps=6)], None)                             # W 판: 교체 횟수
    assert [w["trades"] for w in by.values()] == [3, 6] and avg["trades"] == 4.5 and avg["win_rate"] is None
    for k, a in (("strat", "strat"), ("bench", "bench"), ("mdd", "mdd_worst")):
        for bad in (float("nan"), float("inf"), float("-inf"), None):
            by, avg = BX.window_values([row(2003, **{k: bad}), row(2004)], None)
            assert by["2003"][k] is None and avg[a] is None and sum(v is None for v in avg.values()) == 2, (k, bad)
    assert BX.window_values([row(2003, strat=1e308), row(2004, strat=1e308)], None)[1]["strat"] is None      # 합이 넘치면 모름
    none = dict.fromkeys(("strat", "bench", "mdd_worst", "trades", "win_rate"))
    for runs in ({}, None):
        assert BX.window_values([], runs) == ({}, none)
        s = BX.plate_summary([], runs, 692)
        assert (s["by_window"], s["avg"], s["mean"], s["n_windows"]) == ({}, none, None, 0)
    assert not recwarn.list


@MARKETS
def test_md_has_data_version_averages_and_plate_notes(packs, tmp_path, market):
    _, _, store = run(packs[market, "losing"], tmp_path, market, n_random=1)
    js, md = saved(store, market), (tmp_path / f"track-{IDS[market]}-oos.md").read_text(encoding="utf-8")
    assert js["data_version"] == packs[market, "losing"].dv and f"- 자료 버전: {js['data_version']}\n" in md
    lines = [x for x in md.splitlines() if "세후 연율 구간 평균: " in x]
    assert len(lines) == 7
    for name, x in zip(SEVEN, lines):
        a = js["plates"][name]["avg"]
        unit = f"구간당 교체 {a['trades']:.1f}회" if name.startswith("W_") else f"구간당 거래 {a['trades']:.1f}건"
        assert f"전략 {a['strat'] * 100:+.2f}% · S&P 보유 {a['bench'] * 100:+.2f}% · 가장 나쁜 낙폭 {a['mdd_worst'] * 100:.1f}%" in x and unit in x
        assert x.endswith("구간 평균 승률 " + ("모름" if a["win_rate"] is None else f"{a['win_rate'] * 100:.1f}%"))
    notes = md[md.index("## 판 설명"):md.index("## 판 7개")]
    assert [x.split(":")[0][2:] for x in notes.splitlines() if x.startswith("- ")] == SEVEN == list(TB.PLATES) == list(BX.PLATE_NOTES) and all(v in notes for v in BX.PLATE_NOTES.values())
    broken = BX.to_md({**js, "plates": {**js["plates"], "S": {"mean": None, "n_windows": 0, "error": "TimeBudget"}}})      # 요약을 못 만든 판(by_window 없음)
    assert "- 판 S: 모름(TimeBudget)" in broken and broken.count("세후 연율 구간 평균: ") == 6


def test_plate_notes_match_the_rules():
    """판 설명의 뜻이 장부가 쓰는 조절값과 같다."""
    k, n = BK.PLATES, BX.PLATE_NOTES
    assert [k[p].sell for p in SEVEN[:5]] == [0.5, 0.0, 1.0, 0.0, 0.0] and [k[p].near for p in SEVEN[:5]] == [None, None, None, 0.85, 0.85] and [k[p].gate for p in SEVEN[:5]] == [False] * 4 + [True]
    assert "절반 매도)" in n["P"] and "절반 매도 없음" in n["PA"] and "전량 매도" in n["PB"] and "85%" in n["H"] and f"{BK.HIGH_DAYS}거래일" in n["H"] and f"{BK.INDEX_DAYS}일 평균" in n["S"] and "대표" in n["S"]
    assert "월 교체" in n["W_M"] and "분기 교체" in n["W_Q"] and all(x.target == 2.0 for x in k.values()) and "2R" in n["P"] and "2R" in n["PB"]


def test_gone_trades_are_counted(tmp_path):
    """산 뒤 줄이 끊긴 종목: '사라짐 처리' 건수와 '줄이 끝난 종목' 수가 결과 글에 나온다."""
    def make(idx, seed, drift):
        return ramp_after_signal(idx, seed).cut(780 + 25 * seed + 6) if seed == 1 else ramp_after_signal(idx, seed)
    pack = bo_pack("us", make=make, n=24, spy_ret=0.0004)
    _, _, store = run(pack, tmp_path, n_random=1)
    md = (tmp_path / "track-TK_RULE_10-oos.md").read_text(encoding="utf-8")
    assert pack.counts["줄이 끝난 종목"] == 1 and saved(store)["plates"]["S"]["사라짐 처리"] == saved(store)["report_only"]["gone"]["S"] == 2 and "delisted_exits" not in saved(store)["plates"]["S"]      # 두 구간에 모두 있는 거래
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


def test_report_section(packs, tmp_path):
    """보고만: 뒤돌아보기 표시, 가지별 건수(한국), 사라짐 처리 건수, 미국 시세 확보율."""
    for market in ("us", "kr"):
        pack = packs[market, "losing"]
        _, _, store = run(pack, tmp_path, market, n_random=1)
        ro, md = saved(store, market)["report_only"], (tmp_path / f"track-{IDS[market]}-oos.md").read_text(encoding="utf-8")
        hind = [x for x in md.splitlines() if x.startswith("|") and "뒤돌아보기" in x]
        assert [x.split(" | ")[0] for x in hind] == ["| 매수를 그날 종가로 한 판", "| 가장 좋은 거래 5% 뺀 판"] and "| 비고 |" in md
        assert set(ro["gone"]) == {"P", "PA", "PB", "H", "S"} and "- 사라짐 처리 건수: P " in md
        assert ro["branches"] == (None if market == "us" else {k: pack.counts[k] for k in BX.BRANCHES}) and ("거래 재개 가지별 건수: 재개 ① " in md) is (market == "kr")
        from quant.lab.track import bogates as BG
        assert ro["secured"] == (BG.secured(pack, range(2003, 2007)) if market == "us" else None) and ("미국 시세 확보율" in md) is (market == "us")
        assert (f"지수 구간이 둘 이상인 기호 {pack.counts.get('지수 구간 둘 이상인 기호')}개 · 정체 제외 구간 3개" in md) is (market == "us")
        assert ("tax_year" in ro) is (market == "kr") and ro["stop_slip"] is not None and ro["tax_fx_mean"] is not None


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


def test_docs_step6_wording():
    """6단계(#816) 문서: 설계 표·새 딱지 여섯(코드 상수와 같은 글자)·누수 관문 G6·다시 재는 순서·무효 문구. 결과 숫자는 없다."""
    d = {n: (ROOT / "docs" / n).read_text(encoding="utf-8") for n in ("LAB.md", "LAB_FORECAST.md", "LAB_RUN.md", "LAB_RESULTS.md", "DATA_SOURCES.md", "ORCH_MANUAL.md", "PM_HANDOFF.md", "architecture.json")}
    fc = d["LAB_FORECAST.md"]
    fc = fc[fc.index("### 2026-12-25 확정판(#816)"):]
    fc = fc[:fc.index("\n## ", 5)]
    for i in range(1, 33):
        assert re.search(rf"^\| V{i} \|", fc, re.M), f"V{i}"
    for i in ("1", "2", "3", "4", "5", "6", "7", "8", "9", "10a", "10b", "11", "12"):
        assert re.search(rf"^\| {i} \|", fc, re.M), f"계산 예 {i}"
    for g in range(1, 7):
        assert re.search(rf"^\| G{g} \|", fc, re.M), f"G{g}"
    assert "통과 기준에 넣는 값" in fc and "새 딱지" in fc and "남는 한계" in fc and "한국 0.5·미국 0.3" in fc
    for s in ("값이 올라 재개한 정상 감자도 깎인다", "기준가 67", "감자와 남의 몫 신주가 겹친다", "늦게 반영된 분할은 가짜 손실", "인적분할로 받은 새 회사 주식은 손실로 잡힌다", "시간 손절이 없어", "표본 200은 전체 기간"):
        assert s in fc, s
    lab = d["LAB.md"]
    for s in ("G6", "cut.ok", "연결 함수가 없는 줄기", *(BX.B_CUT, BX.B_EQ, BX.B_RAND, BX.B_SLIP, BX.B_KRTAX, BX.B_ID)):
        assert s in lab, s
    assert "기호 다시 씀" not in lab
    runs = d["LAB_RUN.md"]
    assert "TK_GATES → TK_RULE_11 → TK_RULE_10" in runs and "partial" in runs and "150분" in runs and "종료 코드 3" in runs and "세 번째는 없다" in runs and "`TK_RERUN`을 쓰지 않는다" in runs
    assert "무효" in d["LAB_RESULTS.md"] and "다시 잰 숫자는 아직 없다" in d["LAB_RESULTS.md"]
    assert "승인 목록" in d["ORCH_MANUAL.md"] and "cutcheck" in d["architecture.json"]
    top = d["PM_HANDOFF.md"].split("## ", 2)[1]
    nxt = top[top.index("**다음 순서**"):]
    assert "관문" in top and nxt.index("TK_GATES") < nxt.index("TK_RULE_11") < nxt.index("TK_RULE_10") < nxt.index("judge")
    for s in ("chg", "shares", "mcap", "volume", "WEN", "LSI", "AGN", "세 달"):
        assert s in d["DATA_SOURCES.md"], s
    # 수정 1회차: 시도 수·깎기 조건·자리 표시 문장·관문 항목·종료 코드·TK_RERUN·PM 현재 상태가 코드와 맞는다
    assert "두 테스트의 옛·새 판 28개 이름을 뺀 누적(최소 678) + 28" in lab and "누적 + 14" not in lab and "누적 + 14" not in fc
    assert "뒤 단계가 잇는다" not in fc and "그 코드를 만드는 단계가" not in fc
    for s in ("daybook.py", "book.py", "cutcheck.py", "bogates.py", "borun.py"):
        assert s in fc[fc.index("**C1~C12 요지**"):], s
    for c in ("C2", "C6", "C8", "C9", "C11", "C12"):
        assert re.search(rf"^- \*\*{c}\b", fc, re.M), c
    full = d["LAB_FORECAST.md"]
    assert full.count("오늘이 빈 날이거나 쉰 날 수가 21 이상") >= 3
    rule9 = full[full.index("9. **한국 처리**"):].split("\n", 1)[0]
    reading = full[full.index("- (타) 미국도"):].split("\n", 1)[0]
    assert "오늘이 빈 날이거나 쉰 날 수가 21 이상" in rule9 and "오늘이 빈 날이면 바로 깎" in reading and "쉰 날 수가 21 이상" in reading
    assert "흔들기" not in runs[runs.index("추세선 돌파(`TK_RULE_10·11`)는 자기 관문"):][:200]
    assert "건수 문턱" in runs and "누수 검사(cutcheck)" in runs and "연결 함수가 없" in runs
    assert "SystemExit(종료 코드 1)" in runs and "탈락이어도" in runs and "다른 id와 달리 `TK_RERUN`에 이유를 적어도 잠금이 풀리지 않는다" in runs
    assert "효과가 없다" not in runs
    cur = d["PM_HANDOFF.md"]
    cur = cur[cur.index("2026-12-25 추세선 돌파(#808 Step 2)"):].split("\n", 1)[0]
    assert "+14" not in cur and "실제 자료로 돌리지 않음" not in cur and "무효" in cur
    # 앞 실행의 수익률·연율 숫자가 문서에 없다: 추세선 돌파 절의 '무효' 글 근처에 %가 붙은 수가 없어야 한다
    res = d["LAB_RESULTS.md"]
    part = res[res.index("### 추세선 돌파 TK_RULE_10·11"):]
    part = part[:part.index("\n## ", 5)]
    assert not re.search(r"[-+−]?\d+(?:\.\d+)?\s*%", part.replace("−100%", "")), part
