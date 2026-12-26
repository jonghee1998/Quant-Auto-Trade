"""추세선 돌파(Fable 설계 #808, 고친 설계 #816) 확인 실행(TK_RULE_10·11): 탐색 없이 '확인'뿐. 첫 확인은 계산 오류(미래 정보)로 무효라, 승인 목록(tests_bo.RERUN)의 id만 한 번씩 다시 잰다
(잠금 '<id>_OOS2_LOCK' 1줄, 장부 period 'oos_mix' '<id>_OOS2_<판>' 7줄). 새 줄이 하나라도 있으면 TK_RERUN이 있어도 멈춘다 — 세 번째는 재지 않는다.

흐름: 관문·누수 관문(run._cut_ok)·맞수 수 확인 → 자료 읽기와 점검(bogates.data_items), 깎기 없는 묶음 만들기 → 관문을 잰 자료 버전과 대조 → DB 준비 점검 → 옛 파일 복사 → 앞 7줄 무효 표시 → 누적 시도 읽기 → 잠금 →
판 7개(잰 때마다 장부 한 줄) → 판 7개 글(출력 폴더만) → 통과 기준(대표 판 S와 깎기 없는 판 S에서 고루 들기·무작위 맞수, 대표에서 세금 중립) → 판정(verdict.judge_bo) → 결과 저장(출력 폴더 → R2) → 이웃·보고만 판·딱지 →
무효가 된 첫 실행과의 차이 표 → 못 쓴 장부 줄 다시 쓰기 → 결과를 다시 저장(출력 폴더 → R2). 잠그기 전에 실패하면 잠그지 않고 이유(예외는 종류만)를 md·json에 적고 종료 코드 3(관문 미통과·관문과 자료가 다름·자료 대기는 0).
잠근 뒤의 DB·R2·파일 호출은 모두 _guard를 거친다: 실패해도 멈추지 않고 종류만 남기며, 판정은 계산한 값으로만 한다(다시 잴 수 없으므로 결과 글이 기록이다).
종료 코드 3(잠근 뒤): 계산 오류·'측정 실패'·장부에 끝내 못 쓴 판이 있음·마지막 저장(출력 폴더나 R2) 실패. 뒤의 둘은 판정이 유효하다.
옛 결과(oos.void1.json)는 새 판정을 출력 폴더나 R2에 쓴 뒤에만 읽고, 저장소의 oos.json은 읽지 않는다. 옛 장부 줄의 값은 어느 때도 읽지 않는다(이름·건수만).
모름(읽기 실패·구간 모자람·계산 오류·시간 마감)은 통과가 아니다. json의 pass는 늘 False — 넷 다 충족해도 자동 통과가 없고 읽기 문장(status)만 남긴다.
시작부터 160분이 넘으면 남은 계산은 'TimeBudget' 오류로 두고 저장한다(작업 제한 180분에 강제로 끊겨 결과가 사라지지 않게).
공개 산출물에는 비율·건수·날짜·예외 종류만 쓴다. 장부 결과의 trades·fills에 든 종목 이름은 메모리 안에서만 쓰고 옮기지 않는다. 주문 코드가 아니다.
"""
from __future__ import annotations

import dataclasses as _dc
import math
import os
import time
from pathlib import Path

import numpy as np

from quant import dbconn
from quant.kr import oneshot
from quant.lab.household import Costs5
from quant.lab.registry import DbRegistry, Experiment
from quant.lab.track import bodata as BD
from quant.lab.track import book as B
from quant.lab.track import breakout as BK
from quant.lab.track import daybook as DB
from quant.lab.track import mixrun as MX
from quant.lab.track import report as RP
from quant.lab.track import rules as R
from quant.lab.track import run as TR
from quant.lab.track import tests_bo as TB
from quant.lab.track import verdict as V
from quant.lab.track import windows3 as W3
from quant.lab.windows import max_drawdown

PERIOD = "oos_mix"
BUDGET_SEC = 160 * 60.0                  # 시작부터 이 초를 넘으면 남은 계산을 하지 않고 저장한다
N_RANDOM_OK = (DB.N_RANDOM, 100)         # 관문이 적을 수 있는 맞수 수
P90 = 90
BEST_PCT = 5                             # '가장 좋은 거래 5%'
NARROW = 0.01                            # 손절폭 1% 미만 거래 비율(보고만)
MIN_POSITIVE, MIN_T = 4, 1.5             # 딱지 문턱: 이웃 양수 4개, 안 겹치는 구간 t 1.5
DAY_PLATES = ("P", "PA", "PB", "H", "S")

US_LOST = "탈락 — 유리하게 치우친 자료에서도 못 이김"
KR_MET = "규칙상 충족 · 기준 밖(매일 신호·장중 손절)"
HOLD = "보류"
B_COST, B_KNOB, B_FEW, B_LUCK = "비용에 약함", "조절값에 민감", "몇 거래 덕", "우연과 구별 안 됨"
B_CUT, B_EQ, B_RAND = "탈락(깎기 가정에 달림)", "② 깎기 가정 덕", "③ 깎기 가정 덕"
B_SLIP, B_KRTAX, B_ID = "손절 체결에 약함", "거래세 가정 덕", "기호 정체 미확인 큼"
ID_MAX = 10                              # 지수 구간이 둘 이상인 기호 수 + 정체 제외 구간 수가 이보다 많으면 B_ID
BRANCHES = ("재개 ①", "재개 ②", "재개 ③", "재개 ④", "남의 몫 신주로 봄", "분할로 봄")      # 한국 보유 지수의 가지(건수만)
HALT = "잠그기 전 멈춤"
NO_MORE = "같은 구간으로 다시 재지 않는다(실시간 기록으로만)"
EARLY = "판정 전(판 7개만 잼)"            # 판을 다 재고 판정하기 전의 글. 이 상태로 남아 있으면 판정 전에 끊긴 것이다
OTHER_DATA = "관문을 잰 자료와 다름 — TK_GATES 다시"
PLATE_NOTES = {                          # 결과 글의 판 설명(키 순서 = TB.PLATES, 값은 breakout.PLATES·leader_scores와 같다)
    "P": "게시물 규칙(목표 2R에서 절반 매도)",
    "PA": "절반 매도 없음(목표에 닿으면 손절선만 매수가로)",
    "PB": "목표 2R에서 전량 매도",
    "H": "PA에 52주(252거래일) 최고 고가의 85% 이상인 종목만",
    "S": "H에 시장 지수가 200일 평균 위일 때만 새로 삼(대표, 다듬은 판)",
    "W_M": "같은 신호를 월 교체 틀에 넣은 판",
    "W_Q": "같은 신호를 분기 교체 틀에 넣은 판",
}

# 잠그기 전에 쓰는 장부 문장. tests/db/57_void_mark.test.sql이 같은 문장을 실제 PostgreSQL에서 돌린다(%s → $1, %% → %). 옛 줄의 metrics 값은 고르지 않는다.
SQL_PERIOD = "select pg_get_constraintdef(oid) as def from pg_constraint where conrelid = 'experiments'::regclass and conname = 'experiments_period_check'"
SQL_GRANT = "select has_table_privilege('experiments', 'insert') as can_insert, has_table_privilege('experiments', 'update') as can_update"
SQL_OLD = """select strategy, count(*) as n, count(*) filter (where period = 'oos_mix' and not final) as good
  from experiments where strategy = any(%s) group by strategy"""
SQL_VOID = """update experiments set metrics = metrics || '{"void": "계산 오류로 무효(미래 정보)"}'::jsonb
  where strategy = any(%s) and period = 'oos_mix' and not final and not (metrics ? 'void')"""
SQL_PRIOR = "select count(*) as n from experiments where not final and " + oneshot.NOT_LOCK.replace("%", "%%") + " and strategy <> all(%s)"


class TimeBudget(RuntimeError):
    """시작부터 BUDGET_SEC를 넘김. 오류 종류 이름이 그대로 결과에 적힌다."""


class NoTrades(ValueError):
    """거래가 0건이라 계산할 수 없음."""


class NotReady(RuntimeError):
    """잠그기 전 점검에서 모자란 것. 글자는 공개해도 되는 이유만(이름·건수)."""


# ---------------------------------------------------------------- 구간 장부

class Ctx:
    """한 번의 실행이 공유하는 것: 묶음·구간·기준 캐시·시간 마감. clock이 None이면 마감을 보지 않는다(관문)."""

    def __init__(self, pack, years, *, clock=None, start=0.0, budget=BUDGET_SEC):
        self.p, self.years = pack, [int(y) for y in years]
        self.clock, self.start, self.budget = clock, start, budget
        self._table, self._bounds, self._bench, self._mdd = None, None, {}, {}

    def tick(self) -> None:
        if self.clock is not None and self.clock() - self.start > self.budget:
            raise TimeBudget("시간 마감")

    def base(self):
        """기본 조절값(앞뒤 5일·배수 1.5)의 신호 표."""
        if self._table is None:
            self._table = BK.table(self.p.arrays())
        return self._table

    def bounds(self):
        if self._bounds is None:
            self._bounds = B.window_bounds(self.p.rets.index, self.years, us_calendar=True)
        return self._bounds

    def bench(self, a, z, costs=None) -> float:
        k = (a, None if costs is None else _dc.astuple(costs))
        if k not in self._bench:
            self._bench[k] = B.annualized(B.bench_window(self.p.rets[[R.SPX]], self.p.fx, self.p.div, a, z, costs=costs))
        return self._bench[k]

    def spx_mdd(self, a, z) -> float:
        if a not in self._mdd:
            self._mdd[a] = MX._spx_mdd(self.p.rets, self.p.fx, a, z)
        return self._mdd[a]

    def row(self, a, z, res, swaps, costs=None) -> dict:
        strat, bench = B.annualized(res["liq"]), self.bench(a, z, costs)
        return {"year": int(a.year), "strat": strat, "bench": bench, "diff": strat - bench, "mdd": max_drawdown(res["nav"]), "mdd_spx": self.spx_mdd(a, z),
                "swaps": int(swaps), "tax": dict(res["taxes_by_kind"]), "cost": dict(res["costs_by_kind"])}


def day_rows(ctx, knobs, table, variant=DB.Variant()):
    """매일 장부 판 하나 → (구간표, {시작 해: 장부 결과}). 비용 배수 판은 기준(S&P 보유)도 같은 배수의 비용을 낸다. 오류는 삼키지 않는다."""
    costs = Costs5().scaled(variant.cost_mult) if variant.cost_mult != 1.0 else None
    rows, runs = [], {}
    for a, z in ctx.bounds():
        ctx.tick()
        res = DB.run_days(ctx.p, table, a, z, knobs, variant=variant)
        rows.append(ctx.row(a, z, res, len(res["trades"]), costs))
        runs[int(a.year)] = {k: res[k] for k in ("trades", "signals", "orders", "skips", "stock_weight")}      # orders = 신호일별 주문 수(무작위 맞수가 쓴다)
    return rows, runs


def leader_rows(ctx, rebal) -> list[dict]:
    """W_M·W_Q: 같은 신호를 월·분기 교체 틀(book.run_window: ETF 1칸은 늘 SPX, 주식 10칸)에 넣은 판."""
    p, decide, out = ctx.p, DB.leader_decide(ctx.p, ctx.base()), []
    for a, z in ctx.bounds():
        ctx.tick()
        res = B.run_window(p.rets_until(z), p.fx, p.div, a, z, decide, 1, 10, rebal, p.kind_of, kr_buy_lag=int(p.market == "kr"), tradable=p.tradable,
                           no_stop=p.no_stop, tax_skip=p.tax_skip, late_div=p.market == "kr")
        out.append({**ctx.row(a, z, res, res["swaps"]), "stops": len(res["stops"])})
    return out


def plate(ctx, name):
    """판 하나 → (구간표, 장부 결과 사전 | None)."""
    if name.startswith("W_"):
        return leader_rows(ctx, name[2:]), None
    return day_rows(ctx, BK.PLATES[name], ctx.base())


# ---------------------------------------------------------------- 비교 장치(장부 줄·시도 수에 넣지 않음)

def equal_rows(ctx) -> list[dict]:
    out = []
    for a, z in ctx.bounds():
        ctx.tick()
        out.append({"year": int(a.year), "strat": B.annualized(DB.equal_hold_window(ctx.p, a, z))})
    return out


def harvest(ctx, round_trip_fx: bool = False) -> dict:
    """세금 중립 기준(해마다 팔았다 다시 사는 SPX) 연율. 판정은 해마다의 왕복에 환전비를 물리지 않은 값, True는 보고만인 옛 방식."""
    out = {}
    for a, _ in ctx.bounds():
        ctx.tick()
        out.update(W3.harvest_bench(ctx.p.rets[[R.SPX]], ctx.p.fx, ctx.p.div, [int(a.year)], us_calendar=True, round_trip_fx=round_trip_fx))
    return out


def tax_rows(ctx, round_trip_fx: bool = False) -> list[dict]:
    return [{"year": y, "strat": v} for y, v in harvest(ctx, round_trip_fx).items()]


def random_means(ctx, runs, n: int) -> list[float]:
    """무작위 맞수 n개의 (연율 − S&P 보유 연율) 구간 평균. 씨앗 [808, 맞수 번호, 시작 해]. runs = 진짜 판(S)의 장부 결과."""
    if len(ctx.bounds()) != len(ctx.years) or set(runs) != set(ctx.years):
        raise ValueError("맞수 구간 모자람")
    out = []
    for k in range(int(n)):
        d = []
        for a, z in ctx.bounds():
            ctx.tick()
            res = DB.run_random(ctx.p, ctx.base(), a, z, runs[int(a.year)], k)
            d.append(B.annualized(res["liq"]) - ctx.bench(a, z))
        out.append(float(np.mean(d)))
    return out


def best_skips(runs) -> frozenset:
    """모든 구간의 거래를 원화 순손익 순으로 세워 위에서 5%(올림)의 (매수일, 자산) 묶음. 매수일은 신호일의 다음 거래일이라 같은 신호는 겹치는 모든 구간에서 빠진다."""
    ts = [(x["pnl"], y, x["buy"], x["asset"]) for y, r in runs.items() for x in r["trades"]]
    if not ts:
        raise NoTrades("거래 없음")
    ts.sort(key=lambda t: (-t[0], *t[1:]))
    return frozenset((buy, asset) for _, _, buy, asset in ts[:(len(ts) * BEST_PCT + 99) // 100])


def neighbor_knobs() -> list[tuple]:
    """대표 S의 이웃 6개: (이름, 조절값)."""
    field = {"vol_mult": "mult", "pivot": "n", "target_r": "target"}
    return [(f"{k}_{side}", _dc.replace(BK.PLATES[TB.REP], **{field[k]: v[i]})) for k, v in TB.KNOBS.items() for i, side in ((1, "lo"), (2, "hi"))]


def report_plates(market) -> list[tuple]:
    """보고만 판: (이름, 판, 변형). 두 시장 모두 6개."""
    own = ("fx_swap", "S", DB.Variant(fx_swap=True)) if market == "us" else ("tax_year", "S", DB.Variant(tax_by_year=True))
    return [("cash", "S", DB.Variant(cash=True)), ("cost2", "S", DB.Variant(cost_mult=2.0)), ("at_close", "S", DB.Variant(at_close=True)), own,
            ("stop_slip", "S", DB.Variant(stop_slip=DB.STOP_SLIP)), ("post_size", "P", DB.Variant(post_size=True))]


# ---------------------------------------------------------------- 통계

def gone_count(runs) -> int:
    return sum(x["why"] == DB.GONE for r in runs.values() for x in r["trades"])


def trade_stats(rows, runs) -> dict:
    """거래 통계(건수·비율·R·날 수만)."""
    ts = [x for r in runs.values() for x in r["trades"]]
    n, skips = len(ts), {}
    for r in runs.values():
        for k, v in r["skips"].items():
            skips[k] = skips.get(k, 0) + int(v)
    avg = lambda f: float(np.mean([f(x) for x in ts])) if ts else None  # noqa: E731
    return {"trades": n, "win_rate": avg(lambda x: bool(x["win"])), "avg_r": avg(lambda x: x["pnl_r"]), "avg_days": avg(lambda x: x["days"]),
            "narrow_share": avg(lambda x: x["width"] < NARROW), "signals": sum(int(r["signals"]) for r in runs.values()), "skips": skips,
            "stock_weight": MX._mean([r["stock_weight"] for r in runs.values()]), DB.GONE: gone_count(runs)}


def window_values(rows, runs) -> tuple[dict, dict]:
    """다시 잴 수 없어 남기는 구간별 값 → ({시작 해: 전략·S&P 보유의 세후 연율, 최대 낙폭, 거래 수, 승률}, 구간 평균). 판정에 쓰지 않는다.
    W 판(runs None)의 거래 수는 교체 횟수이고 승률은 없다. 모르는 값은 None, 평균은 하나라도 모르면 None(승률만 아는 구간의 평균)."""
    out = {}
    for r in rows:
        n, win = (int(r["swaps"]) if runs is None else None), None
        if runs is not None and r["year"] in runs:
            ts = runs[r["year"]]["trades"]
            n, win = len(ts), sum(bool(x["win"]) for x in ts) / len(ts) if ts else None
        out[str(r["year"])] = {**{k: TR._n(r[k]) for k in ("strat", "bench", "mdd")}, "trades": n, "win_rate": win}
    col = {k: [w[k] for w in out.values()] for k in ("strat", "bench", "mdd", "trades", "win_rate")}
    mean = lambda xs: TR._n(sum(xs) / len(xs)) if xs and None not in xs else None  # noqa: E731
    return out, {"strat": mean(col["strat"]), "bench": mean(col["bench"]), "mdd_worst": min(col["mdd"]) if col["mdd"] and None not in col["mdd"] else None,
                 "trades": mean(col["trades"]), "win_rate": mean([x for x in col["win_rate"] if x is not None])}


def plate_summary(rows, runs, n_trials) -> dict:
    rep = V.report(rows, n_trials=n_trials)
    by, avg = window_values(rows, runs)
    ys = [r["year"] for r in rows]
    half = {"early": rows[:len(rows) // 2], "late": rows[len(rows) // 2:]}
    out = {"mean": TR._n(MX.mean_diff(rows)), "n_windows": len(rows), "windows": {str(r["year"]): TR._n(r["diff"]) for r in rows}, "wins": rep["wins"],
           "early_mean": MX._mean([r["diff"] for r in half["early"]]), "late_mean": MX._mean([r["diff"] for r in half["late"]]),
           "late_from": ys[len(ys) // 2] if ys else None, "nonoverlap_t": V.nonoverlap_t(RP.diffs_by_year(rows)),
           "mdd_worst": rep["mdd_worst"], "mdd_spx_worst": min((r["mdd_spx"] for r in rows), default=None), "buys_per_year": rep["swaps_per_year"],
           "dsr_overlap": rep["dsr_overlap"], "dsr_bar_overlap": rep["dsr_bar_overlap"], "tax_by_kind": MX._avg_dict(rows, "tax"), "cost_by_kind": MX._avg_dict(rows, "cost"),
           "by_window": by, "avg": avg}
    if runs is not None:
        out.update(trade_stats(rows, runs))
    elif rows:
        out["stops_per_year"] = sum(r["stops"] for r in rows) / (len(rows) * R.WINDOW_YEARS)
    return out


# ---------------------------------------------------------------- 판정

def _fin(x) -> bool:
    return isinstance(x, (int, float, np.floating)) and not isinstance(x, bool) and math.isfinite(x)


def _minus(a, b):
    return float(a - b) if _fin(a) and _fin(b) else None


def _worse(a, b):
    """두 판 값 가운데 낮은 쪽. 하나라도 모르면 None(모름)."""
    return float(min(a, b)) if _fin(a) and _fin(b) else None


def evaluate(ctx, plain, tabs, runs, n_random, errors) -> dict:
    """통과 기준 넷에 넣을 값. ctx = 대표 묶음, plain = 깎기 없는 묶음(S·고루 들기·무작위 맞수를 한 번 더 잰다 — 장부 줄·시도 수 없음).
    ① 대표 ② 두 판 중 낮은 쪽 ③ 두 판의 넘는 폭(S 평균 − 맞수 90분위) 중 작은 쪽 → rand_p90 = 대표 평균 − 그 폭 ④ 대표 − 환전비를 뺀 세금 중립 기준.
    어느 한 판이라도 못 재면 그 기준은 None이고 errors에 종류만 적는다. sides에 판마다의 값을 남긴다(status_of·new_badges가 씀)."""
    want, rows, got = len(ctx.years), tabs.get(TB.REP), {}
    rep, un = ({"mean": None, "eq": None, "p90": None, "rand_mean": None, "margin": None, "tax": None, "n": 0} for _ in range(2))
    if rows:
        rep["mean"], rep["n"] = MX.mean_diff(rows), len(rows)

    def sub(key, fn):
        try:
            fn()
        except Exception as e:  # noqa: BLE001 — 종류만 남긴다
            errors[key] = type(e).__name__

    def pair(key, side, field, mine, other):
        p = MX.pair_stats(mine, other)                       # 두 쪽의 시작 해가 같을 때만(다르면 모름)
        side[field] = p["mean"] if p else None
        if p is None:
            errors[key] = "Short"

    def tax():
        got["tax"] = tax_rows(ctx)
        pair("tax_matched", rep, "tax", rows, got["tax"])

    def bare():
        mine, run = plate(plain, TB.REP)
        un["mean"], un["n"] = MX.mean_diff(mine), len(mine)
        if len(mine) != want or un["mean"] is None:
            errors["uncut_S"] = "Short" if len(mine) != want else "NotFinite"
        got["rows"], got["run"] = mine, run

    def rivals(side, c, run):
        m = random_means(c, run, n_random)
        if len(m) != n_random or not all(math.isfinite(x) for x in m):
            raise ValueError("맞수 수 모자람")
        side["p90"], side["rand_mean"] = float(np.percentile(m, P90)), float(np.mean(m))
        side["margin"] = _minus(side["mean"], side["p90"])
    if rows:
        sub("equal_hold", lambda: pair("equal_hold", rep, "eq", rows, equal_rows(ctx)))
        sub("tax_matched", tax)
    sub("uncut_S", bare)
    if got.get("rows"):
        sub("uncut_equal_hold", lambda: pair("uncut_equal_hold", un, "eq", got["rows"], equal_rows(plain)))
        if got.get("tax"):
            p = MX.pair_stats(got["rows"], got["tax"])       # 딱지에만 쓴다(기준 ④는 대표 판 하나)
            un["tax"] = p["mean"] if p else None
    if rows and TB.REP in runs:
        sub("random", lambda: rivals(rep, ctx, runs[TB.REP]))
    if got.get("rows"):
        sub("uncut_random", lambda: rivals(un, plain, got["run"]))
    margin = _worse(rep["margin"], un["margin"])
    out = {"mean_diff": rep["mean"], "eq_mean": _worse(rep["eq"], un["eq"]), "margin": margin, "rand_p90": _minus(rep["mean"], margin), "tax_mean": rep["tax"],
           "n_windows": rep["n"], "expected": want, "rand_n": int(n_random), "sides": {"rep": rep, "uncut": un}}
    out["verdict"] = V.judge_bo(out["mean_diff"], out["eq_mean"], out["rand_p90"], out["tax_mean"], out["n_windows"], out["expected"])
    return out


def _side(ev, who, field):
    """그 판의 값. 구간이 모자라거나 못 잰 값은 None(졌다고도 이겼다고도 하지 않는다)."""
    s = ev["sides"][who]
    return s[field] if s["n"] == ev["expected"] > 0 and _fin(s[field]) else None


def status_of(market, ev, errors) -> tuple[str, str]:
    """→ (상태 문장, verdict_hint). 오류 없이 잰 기준 중 확실히 진 것이 있으면 탈락(다른 계산·다른 판의 오류가 핑계가 되지 않음), 아니면 오류·모자람은 측정 실패."""
    used = [_side(ev, "rep", f) for f in ("mean", "eq", "margin", "tax")] + [_side(ev, "uncut", f) for f in ("eq", "margin")]
    if any(x is not None and x <= 0 for x in used):
        return (US_LOST if market == "us" else TR.LOST), TR.LOST
    if errors or not ev["verdict"]["pass"]:
        return TR.UNMEASURED, "판정 불가"
    return (HOLD if market == "us" else KR_MET), HOLD


def _pos(x):
    """> 0인가. 모르면 None."""
    return x > 0 if _fin(x) else None


def _not(x):
    return None if x is None else not x


def _all(*xs):
    """모두 참인가: 하나라도 거짓이면 False, 아니면 모르는 것이 있을 때 None."""
    return False if False in xs else None if None in xs else True


def new_badges(market, ev, ro, counts) -> tuple[list, list]:
    """고친 설계 #816의 딱지 여섯 → (켜진 것, 못 재서 모르는 것). 판정을 바꾸지 않는다. 거래세 딱지는 한국만, 기호 정체 딱지는 미국만 본다."""
    up = lambda who, f: _pos(_side(ev, who, f))  # noqa: E731
    short = _not(_all(up("rep", "mean"), up("rep", "tax")))                   # 대표에서 ①이나 ④ 미달
    hits = [(B_CUT, _all(short, *(up("uncut", f) for f in ("mean", "eq", "margin", "tax")))), (B_EQ, _all(up("rep", "eq"), _not(up("uncut", "eq")))),
            (B_RAND, _all(up("rep", "margin"), _not(up("uncut", "margin")))), (B_SLIP, _not(_pos(ro.get("stop_slip"))))]
    if market == "kr":
        hits.append((B_KRTAX, _all(up("rep", "mean"), _not(_pos(ro.get("tax_year"))))))
    else:
        two = [counts.get(k) for k in ("지수 구간 둘 이상인 기호", "정체 제외 구간")]
        hits.append((B_ID, sum(two) > ID_MAX if all(_fin(x) for x in two) else None))
    return [k for k, h in hits if h], [k for k, h in hits if h is None]


def badges(cost2, neighbors: dict, best5, t) -> tuple[list, list]:
    """→ (딱지, 못 재서 모르는 딱지). 모름은 '문제 없음'으로 치지 않고 따로 적는다."""
    on, unknown = [], []

    def put(name, known, hit):
        if not known:
            unknown.append(name)
        elif hit:
            on.append(name)
    put(B_COST, _fin(cost2), _fin(cost2) and cost2 <= 0)
    pos = sum(1 for v in neighbors.values() if _fin(v) and v > 0)
    miss = len(neighbor_knobs()) - sum(1 for v in neighbors.values() if _fin(v))
    put(B_KNOB, pos >= MIN_POSITIVE or pos + miss < MIN_POSITIVE, pos + miss < MIN_POSITIVE)
    put(B_FEW, _fin(best5), _fin(best5) and best5 <= 0)
    put(B_LUCK, _fin(t), _fin(t) and t < MIN_T)
    return on, unknown


def report_only(ctx, rows, runs, ev, errors, t, secured=None) -> dict:
    """보고만: 이웃 6개·변형 판·가장 좋은 거래 5% 뺀 판·옛 방식의 기준 4·처리 건수·미국 시세 확보율·딱지. 판정·종료 코드에 안 쓴다. 못 만든 항목은 None, 오류는 errors에 종류만."""
    def sub(key, fn):
        try:
            ctx.tick()
            return TR._n(fn())
        except Exception as e:  # noqa: BLE001 — 종류만 남긴다
            errors[key] = type(e).__name__
            return None

    def near(k):
        base = k.n == BK.PLATES[TB.REP].n and k.mult == BK.PLATES[TB.REP].mult
        return MX.mean_diff(day_rows(ctx, k, ctx.base() if base else BK.table(ctx.p.arrays(), n=k.n, mult=k.mult))[0])

    def best():
        if TB.REP not in runs:
            raise ValueError("대표 판 없음")
        return MX.mean_diff(day_rows(ctx, BK.PLATES[TB.REP], ctx.base(), DB.Variant(skip=best_skips(runs[TB.REP])))[0])

    def tax_fx():
        p = MX.pair_stats(rows or [], tax_rows(ctx, True))
        if p is None:
            raise ValueError("구간 모자람")
        return p["mean"]
    out = {name: sub(name, lambda pl=pl, v=v: MX.mean_diff(day_rows(ctx, BK.PLATES[pl], ctx.base(), v)[0])) for name, pl, v in report_plates(ctx.p.market)}
    out["best5_out"] = sub("best5_out", best)
    nei = {name: sub(f"neighbor_{name}", lambda k=k: near(k)) for name, k in neighbor_knobs()}
    out["neighbors"] = nei
    out["neighbors_positive"] = sum(1 for v in nei.values() if _fin(v) and v > 0)
    out["neighbors_measured"] = sum(1 for v in nei.values() if _fin(v))
    out["tax_fx_mean"] = sub("tax_fx_mean", tax_fx)
    out["gone"] = {name: gone_count(r) for name, r in runs.items()}
    out["branches"] = {k: int(ctx.p.counts[k]) for k in BRANCHES if k in ctx.p.counts} or None      # 미국에는 가지가 없다
    out["secured"] = secured
    out["badges"], out["badges_unknown"] = (a + b for a, b in zip(badges(out["cost2"], nei, out["best5_out"], t), new_badges(ctx.p.market, ev, out, ctx.p.counts)))
    return out


# ---------------------------------------------------------------- 결과 문장

HINDSIGHT = ("at_close", "best5_out")      # 그 시각에 모르는 값을 쓰는 보고만 판
_NAMES = {"cash": "안 산 돈 현금 판", "cost2": "비용 2배 판(기준도 같은 비용)", "at_close": "매수를 그날 종가로 한 판", "fx_swap": "환전 넣은 판",
          "stop_slip": "손절 체결 값을 0.2% 불리하게 한 판", "tax_year": "거래세를 해마다의 세율로 한 판", "post_size": "게시물 크기 판(P)", "best5_out": "가장 좋은 거래 5% 뺀 판"}


def _rate(x):
    return "모름" if not _fin(x) else f"{x * 100:.1f}%"


def _cells(name, c) -> list[str]:
    if c.get("mean") is None:
        return [f"- 판 {name}: 모름({c.get('error') or 'Short'})"]
    out = [f"- 판 {name}: 평균 {MX._pct(c['mean'])} · 구간 {c['n_windows']}개 중 {c['wins']}개 이김 · 앞 절반 {MX._pct(c['early_mean'])} / 뒤 절반({c['late_from']}년 시작부터) {MX._pct(c['late_mean'])}"
           f" · 최악 낙폭 {_rate(c['mdd_worst'])}(S&P {_rate(c['mdd_spx_worst'])}) · 안 겹치는 구간 t {MX._f(c['nonoverlap_t'])} · 겹침 감안 DSR {MX._f(c['dsr_overlap'])}",
           f"  - 세금(자본 대비 구간 평균) {MX._kinds(c['tax_by_kind'])} · 비용 {MX._kinds(c['cost_by_kind'])} · 연 {'교체' if 'stops_per_year' in c else '매수'} {MX._f(c['buys_per_year'], 1)}회"
           + (f" · 연 손절 {MX._f(c['stops_per_year'], 1)}회" if "stops_per_year" in c else "")]
    a = c["avg"]
    yr = lambda x: f"{x * 100:+.2f}%" if _fin(x) else "모름"  # noqa: E731
    out.append(f"  - 세후 연율 구간 평균: 전략 {yr(a['strat'])} · S&P 보유 {yr(a['bench'])} · 가장 나쁜 낙폭 {_rate(a['mdd_worst'])} · 구간당 "
               + (f"교체 {MX._f(a['trades'], 1)}회" if name.startswith("W_") else f"거래 {MX._f(a['trades'], 1)}건") + f" · 구간 평균 승률 {_rate(a['win_rate'])}")
    if "trades" in c:
        post = f"(게시물 {TB.POST_WIN[name] * 100:.1f}%)" if name in TB.POST_WIN else ""
        out.append(f"  - 거래 {c['trades']}건 · 승률 {_rate(c['win_rate'])}{post} · 평균 손익 {MX._f(c['avg_r'])}R · 평균 보유 {MX._f(c['avg_days'], 1)}일 · 손절폭 1% 미만 {_rate(c['narrow_share'])}"
                   f" · 평균 주식 비중 {_rate(c['stock_weight'])} · {DB.GONE} {c[DB.GONE]}건")
        out.append(f"  - 신호 {c['signals']}건 · 건너뜀 " + (", ".join(f"{k} {v}건" for k, v in sorted(c["skips"].items())) or "없음"))
    return out


def _pub(x, kind) -> str:
    """차이 표의 칸 하나."""
    if x is None:
        return "모름"
    return ("충족" if x else "미달") if kind == "flag" else f"{x:.0f}건" if kind == "n" else MX._pct(x)


def _void_md(js) -> list[str]:
    """맨 끝의 차이 표. 아직 만들지 않았으면 빈 목록."""
    rows, err = js.get("void_diff"), js["report_errors"].get("void_diff")
    if rows is None and not err:
        return []
    head = ["", "## 참고: 무효가 된 첫 실행과의 차이", ""]
    if rows is None:
        return [*head, f"- 만들지 못함({err})"]
    out = [*head, f"첫 실행은 계산 오류(미래 정보)로 무효다. 판정·딱지에 쓰지 않는다(차이 = 새 값 − 옛 값). 옛 결과 파일: {js['void_file']}", "", "| 항목 | 옛(무효) | 새 | 차이 |", "|---|---|---|---|"]
    for r in rows:
        d = r["diff"]
        gap = "모름" if d is None else ("바뀜" if d else "같음") if r["kind"] == "flag" else f"{d:+.0f}건" if r["kind"] == "n" else MX._pct(d)
        out.append(f"| {r['row']} | {_pub(r['old'], r['kind'])} | {_pub(r['new'], r['kind'])} | {gap} |")
    return out


def _state_md(js) -> list[str]:
    """상태 줄과, 장부·R2에 못 쓴 것이 있으면 그 줄."""
    out, lost = [f"상태: {js['status']}", ""], js["ledger_missing"]
    if lost:
        out += [f"장부에 못 쓴 판 {len(lost)}개: " + ", ".join(f"{m['plate']} 평균 {MX._pct(m['mean'])}(구간 {m['n_windows']}개)" for m in lost)
                + ("" if js["ledger_retried"] else " (끝에서 다시 쓰기 전 — 이 글이 마지막이면 장부에서 확인)"), ""]
    if js["save_errors"].get("r2"):
        out += [f"저장소(R2)에 못 씀({js['save_errors']['r2']}) — 이 글이 기록이다", ""]
    return out


def _plates_md(js) -> list[str]:
    """판 설명과 판 7개 절."""
    out = ["", "## 판 설명", "", *(f"- {k}: {v}" for k, v in PLATE_NOTES.items()), "", "## 판 7개(S&P 보유 대비 세후 연율 차이)", ""]
    for name in TB.PLATES:
        out += _cells(name, js["plates"].get(name) or {})
    return out


def early_md(js) -> str:
    """판 7개를 잰 직후의 짧은 글(판정 없음)."""
    return "\n".join([f"# {js['id']} 확인 — {TB.BO[js['id']].label} 추세선 돌파", "", *_state_md(js), f"- 자료 버전: {js['data_version']}", *_plates_md(js)]) + "\n"


def to_md(js) -> str:
    sid, info, v, cr = js["id"], TB.BO[js["id"]], js["values"], js["criteria"]
    mark = lambda k: "충족" if cr[k] else "미달"  # noqa: E731
    s, again = js["plates"].get(TB.REP) or {}, js["rerun"]
    two = lambda f: f"(대표 {MX._pct(v['sides']['rep'][f])} · 깎기 없는 판 {MX._pct(v['sides']['uncut'][f])})"  # noqa: E731
    lines = [f"# {sid} 확인({again['nth']}번째이자 마지막) — {info.label} 추세선 돌파", "", *_state_md(js),
             f"- 다시 잰 이유: {again['reason']}(승인 {again['approved']}, 설계 #{js['plan_issue']}, 고친 설계 #{again['fix_plan']})",
             f"- 대표 판 {TB.REP} · 구간 {v['n_windows']}/{v['expected']}개 · 판정 힌트 {js['verdict_hint']}(자동 통과 없음)",
             f"  - 기준 1 S&P 보유 대비 평균 {MX._pct(v['mean_diff'])} → {mark('c1')}",
             f"  - 기준 2 후보 고루 들기 대비 평균, 두 판 중 낮은 쪽 {MX._pct(v['eq_mean'])} → {mark('c2')} {two('eq')} (평균 주식 비중 {_rate(s.get('stock_weight'))})",
             f"  - 기준 3 무작위 맞수 {v['rand_n']}개의 상위 10% 선을 넘는 폭, 두 판 중 작은 쪽 {MX._pct(v['margin'])} → {mark('c3')} {two('margin')}",
             f"  - 기준 4 세금 중립 기준(환전비 뺌) 대비 평균 {MX._pct(v['tax_mean'])} → {mark('c4')}",
             f"  - 깎기 없는 판의 기준 1 {MX._pct(v['sides']['uncut']['mean'])} · 기준 4 {MX._pct(v['sides']['uncut']['tax'])}(딱지에만 씀)",
             "  - 읽는 법: 기준 2가 양수여도 평균 주식 비중이 낮으면 '덜 들어서 이긴 것'일 수 있다 — 같은 날 같은 수를 사는 기준 3으로 읽는다."]
    met = all(cr.values()) and js["verdict_hint"] == HOLD
    if met:
        lines.append("  - 읽는 법: 주문 없는 실시간 기록 후보로 올리는 조건은 한국 넷 충족 + 미국 넷 충족이다. 한국만 충족이면 보류. 결정은 사람이 한다."
                     + (" 미국은 사라진 종목 시세가 39%뿐이라 확정할 수 없다 — 자료 보충 뒤 다시." if info.market == "us" else ""))
        weak = [w for w in ("W_M", "W_Q") if not (_fin((js["plates"].get(w) or {}).get("mean")) and js["plates"][w]["mean"] > 0)]
        if weak:
            lines.append(f"  - 사람에게 묻는다: S는 충족했고 {'·'.join(weak)}는 미달 — 기준을 매일 신호로 넓힐지.")
    lines += _plates_md(js)
    lines += ["", "## 짝 차이", ""] + [
        f"- {k}: {MX._pct(p['mean'])}" + (f"(구간 {p['n']}개, 가설 {p['want']} 0 → {'맞음' if p['holds'] else '틀림'})" if p["mean"] is not None else "") for k, p in js["pairs"].items()]
    ro = js["report_only"]
    lines += ["", "## 보고만(판정·종료 코드에 안 씀)", ""]
    if ro is None and js["report_errors"].get("report_only"):
        lines.append(f"- 만들지 못함({js['report_errors']['report_only']})")
    elif ro is None:
        lines.append("- 아직 재지 않음(이 줄이 남아 있으면 보고만 단계 전에 끊긴 것)")
    else:
        lines.append("- 딱지: " + (" · ".join(ro["badges"]) or "없음") + (f" · 못 재서 모름: {', '.join(ro['badges_unknown'])}" if ro["badges_unknown"] else ""))
        lines.append(f"- 이웃 6개 중 양수 {ro['neighbors_positive']}개(잰 것 {ro['neighbors_measured']}개): " + ", ".join(f"{k} {MX._pct(x)}" for k, x in ro["neighbors"].items()))
        lines.append(f"- 옛 방식(환전비를 낸 기준)의 기준 4 값: {MX._pct(ro['tax_fx_mean'])}")
        lines.append(f"- {DB.GONE} 건수: " + (" · ".join(f"{k} {n}건" for k, n in ro["gone"].items()) or "모름"))
        if ro["branches"]:
            lines.append("- 거래 재개 가지별 건수: " + " · ".join(f"{k} {n}건" for k, n in ro["branches"].items()))
        if info.market == "us":
            lines.append("- 미국 시세 확보율(그해 지수 안 표본 종목 중 후보가 된 비율): " + (" · ".join(f"{y} {_rate(x)}" for y, x in (ro["secured"] or {}).items()) or "모름"))
        lines += ["", "| 보고만 판(S&P 보유 대비) | 평균 차이 | 비고 |", "|---|---|---|"]
        lines += [f"| {_NAMES[k]} | {MX._pct(ro[k])} | {'뒤돌아보기' if k in HINDSIGHT else ''} |" for k in [*(k for k, _, _ in report_plates(info.market)), "best5_out"]] + [""]
    n = js["counts"]
    lines.append(f"- 자료: 종목 {n.get('종목', 0)}개 · 시세 없는 종목 {n.get('시세 없음', 0)}개 · 줄이 끝난 종목 {n.get('줄이 끝난 종목', 0)}개"
                 + (f" · 지수 구간이 둘 이상인 기호 {n.get('지수 구간 둘 이상인 기호', '모름')}개 · 정체 제외 구간 {n.get('정체 제외 구간', '모름')}개" if info.market == "us" else ""))
    lines.append(f"- 자료 버전: {js['data_version']}")
    lines.append(f"- DSR의 시도 수: 앞 누적 {js['trials']['prior']} + 두 테스트의 옛·새 판 {js['trials']['this']}")
    if info.market == "us":
        lines.append("- 미국 배율에는 배당이 들어 있어 실제 차트와 배당만큼 다르다.")
    if js["errors"]:
        lines += ["", f"오류 종류: {js['errors']}"]
    if js["report_errors"]:
        lines += ["", f"보고만 오류 종류: {js['report_errors']}"]
    if js["status"] == TR.UNMEASURED:
        lines += ["", f"잠금은 그대로 — {NO_MORE}"]
    return "\n".join(lines + _void_md(js)) + "\n"


# ---------------------------------------------------------------- 실행

def gate_random(store, sid):
    """관문이 정한 무작위 맞수 수(200 또는 100). 없음·이상한 값·읽기 실패는 None(모름)."""
    try:
        n = store.get_json("lab/track/gates.json", None)["tests"][sid]["time"]["n_random"]
    except Exception:  # noqa: BLE001
        return None
    return n if isinstance(n, int) and not isinstance(n, bool) and n in N_RANDOM_OK else None


def same_data(store, sid, dv) -> bool:
    """관문이 잰 자료 버전(gates.json의 cut.dv)이 지금 읽은 묶음의 버전과 정확히 같은가. 없음·빈 글자·글자가 아님·읽기 예외는 모름 → False."""
    try:
        got = store.get_json("lab/track/gates.json", None)["tests"][sid]["cut"]["dv"]
        return isinstance(got, str) and got != "" and got == dv
    except Exception:  # noqa: BLE001
        return False


def _stop(out, sid, why, status="관문 미통과", rc=0) -> int:
    TR._write(out, f"track-{sid}-oos", f"# {sid} 확인\n\n{status} — {why}, 잠그지 않음, 돌리지 않음\n", {"id": sid, "status": status, "why": why, "pass": False})
    return rc


def _halt(out, sid, why, log) -> int:
    """잠그기 전에 실패: 이유를 log·md·json에 적고 종료 코드 3."""
    log(f"{sid}: {HALT} — {why} → 잠그지 않음, 돌리지 않음")
    return _stop(out, sid, why, HALT, TR.CALC_ERROR)


def _checked(conn, store, market, pack, years):
    """자료 읽기 + 잠그기 전 점검(관문과 같은 함수) + 깎기 없는 묶음 → (대표 묶음, 깎기 없는 묶음, 미국 시세 확보율, 모자란 것 목록). 읽거나 만들지 못하면 모름 → 자료 대기.
    원자료는 여기서만 쓰고 두 묶음에 남기지 않는다(메모리)."""
    from quant.lab.track import bogates as BG
    if pack is None:
        pack, bad = BD.load(conn, store, market)
        if bad:
            return None, None, None, list(bad)
    try:
        items = BG.data_items(pack, years)
    except Exception as e:  # noqa: BLE001
        return None, None, None, [f"자료 점검 실패({type(e).__name__})"]
    if items["wait"]:
        return None, None, None, items["wait"]
    try:
        plain = BD.build(pack.raw, 0.0)
    except Exception as e:  # noqa: BLE001
        return None, None, None, [f"깎기 없는 묶음 만들기 실패({type(e).__name__})"]
    return _dc.replace(pack, raw=None), _dc.replace(plain, raw=None), items.get("secured"), []


# ---------------------------------------------------------------- DB 연결(시간 제한)

def _open(conn, log):
    """이 실행기의 다시 열기는 모두 이것으로: 접속·문장 시간 제한이 있는 연결."""
    return TR._reopen(conn, log, connector=dbconn.limited)


def _limit(conn) -> None:
    """커밋하면 풀린 문장 제한을 다시 건다. 가짜 연결(pgconn 없음, fresh_conn과 같은 구분)에는 보내지 않는다."""
    if hasattr(conn, "pgconn"):
        dbconn.limit_statement(conn)


# ---------------------------------------------------------------- 잠그기 전: DB 준비 점검 → 옛 파일 복사 → 무효 표시 → 누적 시도

def check_db(conn, sid) -> None:
    """잠그고 쓸 수 있는 DB인지. 연결 없음·새 줄이 이미 있음은 맨 먼저 보아 SystemExit(옛 기록을 건드리지 않는다), 나머지 모자람은 NotReady. 옛 줄은 이름·건수만 본다."""
    key = sid + TB.NEW_KEY
    if conn is None:
        raise SystemExit(f"{key}: 실험 장부(DB)에 연결할 수 없어 잠글 수 없다 — 돌리지 않는다")
    had = oneshot.taken(conn, key)
    if had:
        raise SystemExit(f"{key}: 이미 줄이 있다({len(had)}줄) — {NO_MORE}")
    names = TB.ledger_names(sid, TB.OLD_KEY)
    with conn.cursor() as cur:
        cur.execute(SQL_PERIOD)
        defs = [r[0] for r in cur.fetchall()]
        if len(defs) != 1 or not isinstance(defs[0], str):
            raise NotReady("장부의 구간 제약(experiments_period_check)을 찾지 못함 — 모름")
        if f"'{PERIOD}'" not in defs[0]:
            raise NotReady(f"장부의 구간 제약에 {PERIOD}가 없음")
        cur.execute(SQL_GRANT)
        if list(cur.fetchone() or ()) != [True, True]:
            raise NotReady("장부에 쓰거나 고칠 권한이 없음")
        cur.execute(SQL_OLD, (names,))
        got = {r[0]: (int(r[1]), int(r[2])) for r in cur.fetchall()}
    if got != {n: (1, 1) for n in names}:
        raise NotReady(f"첫 실행의 장부 줄이 판마다 한 줄씩 {len(names)}개가 아님({sum(n for n, _ in got.values())}줄, 이름 {len(got)}개)")


def keep_old(store, sid) -> str:
    """첫 실행의 결과 파일을 다른 이름으로 남긴다(내용은 읽지 않음). 이미 남겼으면 덮지 않는다."""
    if store.exists(f"lab/track/{sid}/oos.void1.json"):
        return "앞서 복사해 둠(덮지 않음)"
    return "복사함" if store.copy(f"lab/track/{sid}/oos.json", f"lab/track/{sid}/oos.void1.json") else "없음"


def mark_void(conn, sid) -> int:
    """첫 실행의 7줄 metrics에 void 키만 더한다. 이미 표시된 줄은 건너뛴다(다시 불러도 같음). → 이번에 표시한 줄 수."""
    names = TB.ledger_names(sid, TB.OLD_KEY)
    with conn.cursor() as cur:
        cur.execute(SQL_VOID, (names,))
        n = cur.rowcount
    if not 0 <= n <= len(names):
        raise NotReady("무효 표시를 한 줄 수를 모름")
    conn.commit()
    return n


def prior_trials(conn) -> int:
    """앞 누적 시도: 최종·잠금과 두 테스트의 옛·새 판 28개 이름을 뺀 장부 줄 수(문서 기준보다 적으면 문서 기준). 못 읽으면 예외."""
    with conn.cursor() as cur:
        cur.execute(SQL_PRIOR, (TB.trial_names(),))
        return max(TR.DOC_TRIALS, int(cur.fetchone()[0]))


# ---------------------------------------------------------------- 첫 실행과의 차이(새 판정을 저장한 뒤에만)

def void_rows(old, new) -> list[dict]:
    """옛(무효) 결과와 새 결과의 차이 줄: 수와 충족 여부만 꺼낸다. 없거나 모양이 다른 칸은 None(모름)."""
    def at(js, *path):
        for k in path:
            js = js.get(k) if isinstance(js, dict) else None
        return js
    out = []

    def add(row, kind, get):
        a, b = (x if isinstance(x, bool) else None for x in (get(old), get(new))) if kind == "flag" else (TR._n(get(js)) for js in (old, new))
        out.append({"row": row, "kind": kind, "old": a, "new": b, "diff": None if a is None or b is None else a != b if kind == "flag" else b - a})
    for p in TB.PLATES:
        add(f"판 {p} 평균 차이", "pct", lambda js, p=p: at(js, "plates", p, "mean"))
    over = lambda js: _minus(at(js, "values", "mean_diff"), at(js, "values", "rand_p90"))  # noqa: E731
    for c, name, get in (("c1", "기준 1 S&P 보유 대비", lambda js: at(js, "values", "mean_diff")), ("c2", "기준 2 고루 들기 대비", lambda js: at(js, "values", "eq_mean")),
                         ("c3", "기준 3 맞수 상위 10% 선을 넘는 폭", over), ("c4", "기준 4 세금 중립 기준 대비", lambda js: at(js, "values", "tax_mean"))):
        add(name, "pct", get)
        add(f"{name} 충족 여부", "flag", lambda js, c=c: at(js, "criteria", c))
    for p in DAY_PLATES:
        add(f"판 {p} 거래 수", "n", lambda js, p=p: at(js, "plates", p, "trades"))
    for p in DAY_PLATES:
        add(f"판 {p} {DB.GONE}", "n", lambda js, p=p: at(js, "plates", p, "delisted_exits" if js is old else DB.GONE))
    return out


def void_diff(store, sid, new) -> list[dict]:
    """저장소의 옛 결과(oos.void1)와 메모리의 새 결과로 차이 줄을 만든다. 새 판정을 어딘가에 쓴 뒤에만 부른다.
    저장소의 oos.json은 읽지 않는다 — R2 저장이 실패했으면 아직 옛 결과라 옛 값끼리 비교하게 된다."""
    return void_rows(store.get_json(f"lab/track/{sid}/oos.void1.json", None), new)


# ---------------------------------------------------------------- 잠근 뒤의 바깥 호출

def _guard(what, fn, log):
    """잠근 뒤의 저장소·DB·파일 호출은 모두 여기로 → (값, 예외 종류 | None). 실패는 종류만 log에 적고 이어 간다. KeyboardInterrupt·SystemExit는 잡지 않는다."""
    try:
        return fn(), None
    except Exception as e:  # noqa: BLE001 — 종류만 남긴다
        kind = type(e).__name__
    log(f"{what} 실패({kind})")
    return None, kind


def _add(conn, exp) -> None:
    _limit(conn)
    DbRegistry(conn).add(exp)


def _missing(lost) -> list[dict]:
    """못 쓴 줄 [(판, Experiment, 못 쓴 종류)] → json 칸."""
    return [{"plate": p, **{k: e.metrics[k] for k in ("mean", "n_windows", "error")}, "why": why} for p, e, why in lost]


def rewrite(conn, sid, lost, log) -> list[tuple]:
    """못 쓴 줄을 끝에서 한 번씩만 다시 쓴다 → 그래도 못 쓴 줄. 쓰기 전에 장부의 이름을 읽어 이미 있으면 쓴 것으로 치고(커밋은 됐는데 응답만 끊김),
    한 줄 쓰기가 실패하면 연결부터 다시 확인한다. 장부를 모르면(연결·확인 실패) 남은 줄은 쓰지 않는다 — 두 번 쓰지 않는 쪽.
    한 번이라도 있다고 읽은 이름은 뒤의 확인이 실패해도 쓴 것이다."""
    seen, left = set(), []

    def look() -> bool:
        """장부의 이름을 seen에 더한다. 읽지 못하면 False."""
        nonlocal conn
        new, bad = _guard("장부 연결", lambda: _open(conn, log), log)
        if bad:
            return False
        conn = new
        had, bad = _guard("장부 확인", lambda: oneshot.taken(conn, sid + TB.NEW_KEY), log)
        if bad:
            return False
        seen.update(had)
        return True
    known = look()
    for plate_, exp, why in lost:
        if known and exp.strategy not in seen:
            _, bad = _guard("장부 쓰기", lambda: _add(conn, exp), log)
            if bad is None:
                continue
            why, known = bad, look()
        if exp.strategy not in seen:
            left.append((plate_, exp, why))
    return left


def write_files(out, sid, md, js, log) -> None:
    """결과 글 두 파일(3번까지). 임시 이름에 다 쓴 뒤 바꿔 넣으므로 도중에 끊겨도 앞 글이 잘리거나 비지 않는다."""
    out, name, tmp = Path(out), f"track-{sid}-oos", f".track-{sid}-oos.new"

    def once():
        try:
            TR._write(out, tmp, md, js)
            for ext in ("json", "md"):
                os.replace(out / f"{tmp}.{ext}", out / f"{name}.{ext}")
        except BaseException:
            for ext in ("json", "md"):
                try:
                    (out / f"{tmp}.{ext}").unlink(missing_ok=True)
                except Exception:  # noqa: BLE001 — 지우기 실패가 처음 예외를 가리지 않게
                    pass
            raise
    TR._retry("결과 글 쓰기", once, log)


def _md(make, js, log) -> str:
    """결과 글. 글을 만들다 예외가 나면 상태만 있는 짧은 글(값은 json에 있다)."""
    try:
        return make(js)
    except Exception as e:  # noqa: BLE001 — 종류만 남긴다
        kind = type(e).__name__
    log(f"{js['id']}: 글 만들기 실패({kind})")
    return f"# {js['id']} 확인\n\n상태: {js['status']}\n\n글 만들기 실패({kind}) — 값은 같은 이름의 json에 있다\n"


# ---------------------------------------------------------------- 확인 한 번

def run_oos(conn, store, spec, sha, code, out, log, *, pack=None, years=None, n_random=None, clock=time.monotonic) -> int:
    """고친 뒤 한 번만 다시 재는 확인. pack·years·n_random·clock은 시험용 주입. 종료 코드: 0 정상(자료 대기·관문 미통과·관문과 자료가 다름 포함),
    3 잠그기 전 멈춤·판정에 쓰는 계산의 오류·'측정 실패'·장부에 끝내 못 쓴 판이 있음·마지막 저장 실패.
    DB 없음·새 줄이 이미 있음은 SystemExit. 환경변수 TK_RERUN은 보지 않는다(이유와 승인은 tests_bo.RERUN에 고정)."""
    start, sid, info = clock(), spec.id, TB.BO[spec.id]
    again = TB.RERUN.get(sid)
    if again is None:
        return _halt(out, sid, "다시 재기 승인 목록에 없음", log)
    if not TR._gate_ok(store, spec, log, code):
        return _stop(out, sid, "관문 결과 없음·실패·코드 지문 다름")
    if not TR._cut_ok(store, spec, log, code):
        return _stop(out, sid, "누수 검사를 통과한 기록이 없음", TR.NO_CUT)
    n_gate = gate_random(store, sid)
    if n_gate is None:
        log(f"{sid}: 관문이 정한 무작위 맞수 수를 모름 → 잠그지 않음, 기록 없음")
        return _stop(out, sid, "무작위 맞수 수를 모름")
    n_random = n_gate if n_random is None else int(n_random)
    years = list(info.years if years is None else years)
    why = {"nth": again["nth"], "approved": again["approved"], "fix_plan": again["fix_plan"]}
    step = "DB 연결"
    try:
        conn = _open(conn, log)
        step = "자료 점검"
        pack, plain, secured, wait = _checked(conn, store, info.market, pack, years)
        if wait:
            return TR._oos_wait(store, spec, out, log, wait, [])              # 목록에는 이유·건수만 있다(bodata·data_items). 잠그기 전
        if not same_data(store, sid, pack.dv):                                # 관문이 본 자료가 아니면 누수 검사·맞수 수가 이 자료의 것이 아니다. 옛 기록을 건드리기 전에 멈춘다
            log(f"{sid}: {OTHER_DATA} → 잠그지 않음, 돌리지 않음")
            return _stop(out, sid, OTHER_DATA)
        step = "DB 연결"
        conn = _open(conn, log)                                               # 자료 읽기가 길었을 수 있다
        step = "DB 준비 점검"
        check_db(conn, sid)
        step = "옛 결과 파일 복사"
        void_file = keep_old(store, sid)
        step = "첫 실행 줄 무효 표시"
        marked = mark_void(conn, sid)
        step = "누적 시도 읽기"
        _limit(conn)                                                          # 무효 표시를 커밋해 풀린 제한
        prior = prior_trials(conn)
        step = "DB 연결"
        conn = _open(conn, log)
        step = "잠금 쓰기"
        oneshot.acquire(conn, sid + TB.NEW_KEY, plan=TB.PLAN_ISSUE, period=PERIOD, sha=sha, data_version=pack.dv, reason=again["reason"], extra=why, once=True)      # 계산 전에 잠근다
    except NotReady as e:
        return _halt(out, sid, f"{step}: {e}", log)
    except Exception as e:  # noqa: BLE001 — 종류만 남긴다
        return _halt(out, sid, f"{step} 실패({type(e).__name__})" + (", 잠금 줄이 남았는지 장부에서 확인" if step == "잠금 쓰기" else ""), log)
    log(f"{sid}: 첫 실행의 결과 파일 {void_file} · 무효 표시 {marked}줄(전부 {len(TB.PLATES)}줄) · 잠금")
    ctx = Ctx(pack, years, clock=clock, start=start)
    plain = Ctx(plain, years, clock=clock, start=start)
    this = len(TB.trial_names())
    n_trials = prior + this
    errors, tabs, runs, cells, lost = {}, {}, {}, {}, []                    # lost = 장부에 못 쓴 줄(판, Experiment, 종류)
    for name, hypothesis in TB.PLATES.items():
        err = None
        try:
            rows, run = plate(ctx, name)                                      # 시간 마감은 구간마다 본다(day_rows·leader_rows)
            if len(rows) != len(years):
                err = "Short"
            cells[name] = plate_summary(rows, run, n_trials)
            if err is None and cells[name]["mean"] is None:
                err = "NotFinite"
            tabs[name] = rows
            if run is not None:
                runs[name] = run
        except Exception as e:  # noqa: BLE001 — 종류만 남긴다
            err = type(e).__name__
            tabs.pop(name, None)
        if err:
            errors[f"plate_{name}"] = err
            cells[name] = {**cells.get(name, {}), "mean": None, "n_windows": len(tabs.get(name) or []), "error": err}
        exp = Experiment(f"{sid}{TB.NEW_KEY}_{name}", hypothesis, {"id": sid, "plate": name, "plan": TB.PLAN_ISSUE, "rerun_reason": again["reason"], **why}, PERIOD, pack.dv, sha,
                         {"mean": cells[name]["mean"], "n_windows": cells[name]["n_windows"], "error": err}, False)
        new, bad = _guard("장부 연결", lambda: _open(conn, log), log)
        if bad is None:
            conn = new
            _, bad = _guard("장부 쓰기", lambda exp=exp: _add(conn, exp), log)
        if bad:                                                               # 장부 실패는 계산 오류가 아니다 — 판정은 계산 값으로만 하고 줄은 끝에서 다시 쓴다
            lost.append((name, exp, bad))

    def ledger(retried) -> dict:
        return {"ledger_missing": _missing(lost), "ledger_lines": len(cells) - len(lost), "ledger_retried": retried}

    def to_files(js, make):
        got = TR._clean(js)
        return _guard("글 쓰기", lambda: write_files(out, sid, _md(make, got, log), got, log), log)[1]

    def to_r2(js):
        got = TR._clean(js)
        return _guard("R2 저장", lambda: TR._save(store, f"lab/track/{sid}/oos.json", got, log, f"{sid}: 저장소(R2)에 oos.json 저장 실패, 출력 폴더의 글이 기록, {NO_MORE}"), log)[1]
    base = {"id": sid, "sha": sha, "code": code, "plan_issue": TB.PLAN_ISSUE, "rep": TB.REP, "pass": False, "data_version": pack.dv, "plates": cells, "errors": errors, "save_errors": {},
            **ledger(False)}
    to_files({**base, "status": EARLY, "verdict_hint": "판정 불가"}, early_md)     # 판정 계산이 길어 그사이 끊겨도 판 7개는 남게
    pairs = {}
    for mine, other, want in TB.PAIRS:
        p = MX.pair_stats(tabs[mine], tabs[other]) if mine in tabs and other in tabs else None
        pairs[f"{mine} − {other}"] = {"mean": p["mean"] if p else None, "n": p["n"] if p else 0, "want": want,
                                      "holds": (p["mean"] > 0 if want == ">" else p["mean"] < 0) if p else None}
    ev = evaluate(ctx, plain, tabs, runs, n_random, errors)
    status, hint = status_of(info.market, ev, errors)
    ro_err = {}
    js = {**base, "status": status, "verdict_hint": hint, "criteria": {k: ev["verdict"][k] for k in ("c1", "c2", "c3", "c4")}, "values": {k: v for k, v in ev.items() if k != "verdict"},
          "pairs": pairs, "report_only": None, "report_errors": ro_err, "counts": {k: int(v) for k, v in pack.counts.items()}, "trials": {"prior": prior, "this": this},
          "rerun": dict(again), "void_file": void_file, "void_diff": None}
    unsaved = [to_files(js, to_md), to_r2(js)]                                # 판정을 먼저 남긴다 — 뒤 단계에서 끊겨도 사라지지 않게
    try:
        js["report_only"] = report_only(ctx, tabs.get(TB.REP), runs, ev, ro_err, (cells.get(TB.REP) or {}).get("nonoverlap_t"), secured)
    except Exception as e:  # noqa: BLE001 — 보고만: 종류만 남긴다
        ro_err["report_only"] = type(e).__name__
    if all(unsaved):                                                          # 새 판정이 아직 어디에도 없으면 옛 결과를 읽지 않는다
        ro_err["void_diff"] = "NotSaved"
    else:
        js["void_diff"], bad = _guard("옛 결과 읽기", lambda: void_diff(store, sid, TR._clean(js)), log)
        if bad:
            ro_err["void_diff"] = bad
    if lost:
        lost = rewrite(conn, sid, lost, log)
    js.update(ledger(True))
    fails = js["save_errors"]                                                 # 마지막 저장의 실패만 남는다
    bad = to_files(js, to_md)
    if bad:
        fails["files"] = bad                                                  # R2 json에 남는다
    bad = to_r2(js)
    if bad:
        fails.pop("files", None)
        fails["r2"] = bad
        bad = to_files(js, to_md)                                             # 이 글이 기록이라는 줄을 넣어 다시
        if bad:
            fails["files"] = bad
    log(f"{sid} 확인: {status} · 구간 {ev['n_windows']}/{ev['expected']} · 장부 {js['ledger_lines']}줄 · 못 쓴 판 {len(lost)}개 · 맞수 {n_random}개씩 두 판"
        + (f" · 오류 종류 {sorted(set(errors.values()))}" if errors else "") + (f" · 보고만 오류 종류 {sorted(set(ro_err.values()))}" if ro_err else "")
        + (" · 저장 실패 종류 " + ", ".join(f"{k} {v}" for k, v in fails.items()) if fails else ""))
    return TR.CALC_ERROR if errors or status == TR.UNMEASURED or lost or fails else 0
