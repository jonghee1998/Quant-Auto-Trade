"""추세선 돌파(Fable 설계 #808·#816, TK_RULE_10·11) 관문: 자료 읽기 · 하루 평균 후보 수 · SPY 빈 날 · 잘린 구간 · 코스피200 빈 날·거래일 간격 · 봉인 뒤 0줄 · 건수 문턱(G4) · 시간 · 누수 검사.

- 시도 0: 장부 줄·잠금이 없고 수익률은 로그·json에 쓰지 않는다. 공개 산출물에는 건수·비율·날짜·분·이유만(종목 코드·이름 없음).
- data_items는 확인(borun.run_oos)의 잠그기 전 점검도 함께 쓴다 — 그 안에서 장부(run_days·run_random)를 부르지 않는다. 장부를 돌려야 나오는 건수는 book_items가 관문에서만 센다.
- 시간: 첫·끝 구간의 판 하나씩을 재어 id 하나의 전체 분을 어림하고(대표 판과 깎기 없는 판), 맞수 200개로 150분을 넘으면 판마다 100개로, 그래도 넘으면 실행 불가.
- 누수 검사: cutcheck.Check의 묶음을 하나씩 돌리고 앞뒤로 저장한다. 작업 제한(180분)에 걸리기 전에 멈추고, 같은 ids=TK_GATES로 다시 부르면 남은 묶음만 돈다(Turn). 순서·이어 쓰기는 gates.run.
"""
from __future__ import annotations

import copy
import math
import time
from collections import Counter

import numpy as np
import pandas as pd

from quant.lab.track import bodata as BD
from quant.lab.track import book as B
from quant.lab.track import borun as BX
from quant.lab.track import breakout as BK
from quant.lab.track import cutcheck as CC
from quant.lab.track import daybook as DB
from quant.lab.track import rules as R
from quant.lab.track import run as TR
from quant.lab.track import tests_bo as TB

LIMIT_MIN = 150.0
STOP_MIN, JOB_MIN = 150.0, 170.0                                                  # 실행 시작부터 STOP_MIN분이 되면 새 묶음·새 테스트를 시작하지 않는다. 묶음에 쓸 수 있는 시간은 JOB_MIN분까지(작업 제한 180분)
MAX_BREAKS = 2                                                                    # 같은 묶음이 이만큼 끊기면 실행 불가
RETURN_PCT = 2                                                                    # 20거래일 넘게 비었다 돌아온 종목이 종목 수의 이 %를 넘으면 자료 대기
_COMMON = ("spx", "fx", "shiller", "spx_open")
AGAIN = "같은 ids=TK_GATES로 다시 돌리면 이어서 잰다"
LEFT = "누수 검사 덜 끝남"


# ---------------------------------------------------------------- 자료 항목(관문과 잠그기 전 점검이 함께 씀)

def _late(x, last) -> int:
    return int((x.index > last).sum()) if isinstance(x, (pd.DataFrame, pd.Series)) else 0


def rows_after_seal(pack) -> int:
    """봉인(2025-06-30) 뒤 줄 수. 미국 주식은 2022-12-31 뒤도 센다. 원자료를 모르면 예외(모름은 실패)."""
    raw = pack.raw
    if raw is None:
        raise ValueError("원자료 없음")
    n = sum(_late(raw["common"][k], R.LAST) for k in _COMMON) + _late(pack.rets, R.LAST) + _late(pack.fx, R.LAST) + _late(pack.div, R.LAST)
    if pack.market == "us":
        return n + sum(_late(f, BD.US_LAST) for f in raw["px"].values()) + int((pack.cal > BD.US_LAST).sum())
    return n + int((raw["kr_px"]["date"] > R.LAST).sum()) + int((raw["kr_cal"] > R.LAST).sum()) + _late(raw["k"], R.LAST) + int((pack.cal > R.LAST).sum())


def _blank(s, inside) -> int:
    v = pd.to_numeric(s, errors="coerce").to_numpy(dtype=float)
    return int((inside & ~np.isfinite(v)).sum())


def data_items(pack, years) -> dict:
    """→ {'ok', 'wait': [모자란 것(이유·건수만)], 'cands': {해: 하루 평균 후보 수}, …}. 하나라도 모자라면 자료 대기(잠그지 않음)."""
    years = [int(y) for y in years]
    lo, hi = pd.Timestamp(years[0], 1, 1), pd.Timestamp(years[-1] + R.WINDOW_YEARS - 1, 12, 31)
    idx, wait, out = pack.rets.index, [], {}
    late = rows_after_seal(pack)
    out["rows_after_seal"] = late
    if late:
        wait.append(f"봉인 뒤 자료 {late}줄")
    inside = np.asarray((idx >= lo) & (idx <= hi))
    if not inside.any():
        wait.append("구간 날짜 없음")
    op = pack.spx_open.reindex(idx)
    blank = {"SPY 종가": _blank(pack.rets[R.SPX], inside), "SPY 시가": _blank(op.where(op > 0), inside), "원/달러 환율": _blank(pack.fx.reindex(idx), inside)}
    out["blank_days"] = blank
    wait += [f"{k}(빈 날 {n}일)" for k, n in blank.items() if n]
    cut = sum(1 for y in years if not B.window_bounds(idx, [y], us_calendar=True))
    out["cut_windows"] = cut
    if cut:
        wait.append(f"구간 {cut}개 잘림(날짜 모자람)")
    per_day, cy = pack.cand.sum(axis=1), np.asarray(pack.cal.year)
    avg = {str(y): float(per_day[cy == y].mean()) if (cy == y).any() else 0.0 for y in range(years[0], years[-1] + R.WINDOW_YEARS)}
    out["cands"] = {y: round(v, 1) for y, v in avg.items()}
    floor = TB.MIN_CANDS[pack.market]
    few = [y for y, v in avg.items() if not v >= floor]                       # 반올림 전 값으로 본다
    if few:
        wait.append(f"하루 평균 후보 {floor}개 미만인 해 {len(few)}개({', '.join(few)})")
    if pack.market == "kr":
        first = pd.Timestamp(years[0] - 1, 1, 1)                              # 시장 필터의 200거래일 평균이 쓰는 앞 해부터
        cal = pack.cal[(pack.cal >= first) & (pack.cal <= hi)]
        k = pd.to_numeric(pack.raw["k"], errors="coerce").reindex(cal)
        out["k_blank_days"] = int((~(k > 0)).sum()) if len(cal) else None
        if out["k_blank_days"] != 0:
            wait.append(f"코스피200(빈 날 {out['k_blank_days']}일)" if len(cal) else "코스피200(값 없음)")
        edge = pd.DatetimeIndex([first, *cal, hi])                            # 앞·뒤가 모자란 것도 간격으로 센다
        out["calendar_gaps"] = int((edge[1:] - edge[:-1] > TR.KR_MAX_GAP).sum())
        if out["calendar_gaps"]:
            wait.append(f"한국 거래일 간격 14일 초과 {out['calendar_gaps']}건")
        ends = B.window_bounds(idx, years[-1:], us_calendar=True)
        if ends and not (len(pack.cal) and pack.cal[-1] >= ends[0][1]):       # 시세가 마지막 구간 끝 날보다 먼저 끝나면 청산 값을 모른다
            wait.append("한국 주식 시세가 마지막 구간 끝보다 먼저 끝남")
    wait += _count_waits(pack)
    out["counts"] = {k: int(v) for k, v in pack.counts.items()}
    if pack.market == "us":
        out["secured"] = secured(pack, range(years[0], years[-1] + R.WINDOW_YEARS))
    out["wait"], out["ok"] = wait, not wait
    return out


def _count_waits(pack) -> list[str]:
    """건수 문턱(G4): 넘은 것의 이유 목록. 정확히 같으면 넘은 것이 아니다. 건수를 모르면 예외(모름은 통과가 아니다)."""
    back, n, drop, out = int(pack.counts["20거래일 넘게 비었다 돌아온 종목"]), int(pack.counts["종목"]), int(pack.counts["종목 수 급감 달"]) if pack.market == "kr" else 0, []
    if back * 100 > RETURN_PCT * n:
        out.append(f"20거래일 넘게 비었다 돌아온 종목 {back}개(종목 {n}개의 {RETURN_PCT}% 초과)")
    if drop:
        out.append(f"종목 수가 앞 달보다 {BD.MONTH_DROP * 100:.0f}% 넘게 준 달 {drop}개")
    return out


def secured(pack, years) -> dict:
    """미국 시세 확보율(적기만): 해마다 그해 하루라도 지수 안이던 표본 종목 가운데 하루라도 후보가 된 비율. 그해 지수 안 종목이 없으면 None."""
    out, at = {}, {c: j for j, c in enumerate(pack.codes)}
    for y in years:
        m = np.asarray(pack.cal.year == y)
        days = pack.cal[m]
        inside = {s.ticker for s in pack.raw["spells"] if bool(((days >= pd.Timestamp(s.start)) & ((days < pd.Timestamp(s.end)) if s.end is not None else True)).any())}
        got = sum(1 for t in inside if t in at and bool(pack.cand[m, at[t]].any()))
        out[str(y)] = round(got / len(inside), 4) if inside else None
    return out


def book_items(pack, years) -> dict:
    """장부를 돌려야 나오는 건수(적기만): 대표 판 S를 모든 구간에서 한 번, 맞수는 씨앗 0·1 → {'S': {특별 처리: 건수}, '맞수': …}. 수익률은 적지 않는다."""
    ctx, n = BX.Ctx(pack, years), {"S": Counter(), "맞수": Counter()}
    for a, z in ctx.bounds():
        real = DB.run_days(pack, ctx.base(), a, z, BK.PLATES[TB.REP])
        n["S"].update(real["counts"])
        for k in CC.RIVALS:
            n["맞수"].update(DB.run_random(pack, ctx.base(), a, z, real, k)["counts"])
    return {who: {k: int(v) for k, v in c.items()} for who, c in n.items()}


# ---------------------------------------------------------------- 시간

N_DAY = len(BX.DAY_PLATES)                                                        # P·PA·PB·H·S
N_LEADER = len(TB.PLATES) - N_DAY                                                 # W_M·W_Q
N_NEIGHBOR = 2 * len(TB.KNOBS)
N_BEST = 1                                                                        # 가장 좋은 거래 뺀 판
N_UNCUT = 1                                                                       # 깎기 없는 판의 S
N_PLANS = 2                                                                       # 무작위 맞수·고루 들기를 재는 판: 대표 판과 깎기 없는 판
N_TABLES = 1 + 4 + N_UNCUT                                                        # 기본 신호 표 + 배수·앞뒤 일수 이웃 + 깎기 없는 묶음의 신호 표


def estimate_min(sec: dict, n_windows: int, n_random: int, n_report: int) -> float:
    """id 하나의 전체 분 = 자료 읽기 + 깎기 없는 묶음 만들기 + 신호 표들 + 구간 수 × (매일 장부 판 전부 + W 판 + 고루 들기 두 번 + 무작위 맞수 두 판). sec = 구간 하나의 초, n_random = 판마다의 맞수 수."""
    per = sec["s"] * (N_DAY + N_NEIGHBOR + n_report + N_BEST + N_UNCUT) + sec["w"] * N_LEADER + (sec["equal"] + sec["random"] * n_random) * N_PLANS
    return (sec["load"] + sec["build"] + sec["table"] * N_TABLES + n_windows * per) / 60.0


def pick_random(estimate, limit: float = LIMIT_MIN):
    """→ (판마다의 맞수 수 | None, 분). 200개로 한도를 넘으면 100개, 그래도 넘으면 None(실행 불가). 정확히 한도는 넘은 것이 아니다."""
    for n in BX.N_RANDOM_OK:
        m = estimate(n)
        if m <= limit:
            return n, m
    return None, m


def time_items(pack, years, clock, load_sec: float) -> dict:
    """깎기 없는 묶음 만들기 한 번과, 첫·끝 구간에서 S(기준 포함)·무작위 맞수·W·고루 들기를 하나씩 재어 큰 값으로 어림한다. 수익률은 적지 않는다."""
    def took(fn):
        t0 = clock()
        got = fn()
        return got, max(0.0, clock() - t0)
    years = [int(y) for y in years]
    sec = {"load": float(load_sec), "build": took(lambda: BD.build(pack.raw, 0.0))[1], "table": 0.0, "s": 0.0, "w": 0.0, "equal": 0.0, "random": 0.0}
    for y in dict.fromkeys((years[0], years[-1])):
        ctx = BX.Ctx(pack, [y])
        a, z = ctx.bounds()[0]
        _, x = took(ctx.base)
        sec["table"] = max(sec["table"], x)
        (_, runs), x = took(lambda: BX.plate(ctx, TB.REP))
        sec["s"] = max(sec["s"], x)
        for key, fn in (("w", lambda: BX.leader_rows(ctx, "M")), ("equal", lambda: DB.equal_hold_window(pack, a, z)),
                        ("random", lambda: DB.run_random(pack, ctx.base(), a, z, runs[y], 0))):
            sec[key] = max(sec[key], took(fn)[1])
    n, m = pick_random(lambda k: estimate_min(sec, len(years), k, len(BX.report_plates(pack.market))))
    return {"ok": n is not None, "n_random": n, "total_min": round(m, 2), "limit_min": LIMIT_MIN, "sec": {k: round(v, 3) for k, v in sec.items()}}


# ---------------------------------------------------------------- 누수 검사: 묶음을 나눠 돌리고 이어 쓰기

def fresh_cut(code: str, dv: str = "") -> dict:
    """누수 검사의 저장 상태. parts = 끝난 묶음, started = 시작했지만 아직 안 끝난 묶음, breaks = {묶음 이름: 끊긴 횟수}, names = 모든 묶음 이름(목록을 만든 뒤)."""
    return {"ok": False, "ver": CC.VERSION, "code": code, "dv": dv, "names": None, "parts": [], "started": None, "breaks": {}}


def _minutes(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) and x >= 0


def same_cut(cut, code, dv=None) -> bool:
    """저장된 상태를 이어 쓸 수 있나: 모양이 맞고, 상태와 끝난 묶음이 모두 이 코드 지문·지금 VERSION·한 자료 버전(dv를 주면 그 값)이다. 모르면 False."""
    def mine(x):
        return type(x["ver"]) is int and x["ver"] == CC.VERSION and x["code"] == code and x["dv"] == cut["dv"]
    try:
        names, done, started, breaks = cut["names"], [p["name"] for p in cut["parts"]], cut["started"], cut["breaks"]
        return bool(isinstance(code, str) and code and isinstance(cut["parts"], list) and isinstance(breaks, dict) and isinstance(cut["dv"], str) and cut["dv"] and dv in (None, cut["dv"]) and mine(cut) and all(mine(p) for p in cut["parts"])
                    and all(isinstance(p["name"], str) and isinstance(p["ok"], bool) and _minutes(p["min"]) and isinstance(p["items"], list) for p in cut["parts"])
                    and len(set(done)) == len(done) and (started is None or isinstance(started, str))
                    and all(isinstance(k, str) and type(n) is int and n > 0 for k, n in breaks.items())
                    and (names is None or (isinstance(names, list) and all(isinstance(n, str) for n in names) and len(set(names)) == len(names) and set(done) <= set(names))))
    except (TypeError, KeyError, AttributeError):
        return False


def whole(cut) -> bool:
    """모든 묶음 이름이 다 모였고, 모두 통과했고, 지문·자료 버전·VERSION이 하나인가."""
    return same_cut(cut, cut.get("code")) and bool(cut["names"]) and {p["name"] for p in cut["parts"]} == set(cut["names"]) and all(p["ok"] is True for p in cut["parts"])


def _undone(cut) -> list[str]:
    """끊겼고 아직 결과가 없는 묶음 이름."""
    done = {p["name"] for p in cut["parts"]}
    return [n for n in dict.fromkeys([*([cut["started"]] if cut["started"] else []), *cut["breaks"]]) if n not in done]


def interrupted(t, code) -> bool:
    """앞 실행이 묶음 도중에 끊긴 테스트인가(결과가 아직 없는 끊긴 묶음이 있나)."""
    return isinstance(t, dict) and same_cut(t.get("cut"), code) and bool(_undone(t["cut"]))


def left_note(cut) -> str:
    n = "모름" if cut["names"] is None else len(cut["names"])
    return f"{LEFT}({len(cut['parts'])}/{n} 묶음) — {AGAIN}"


class Turn:
    """관문 실행 하나에서 추세선 돌파 테스트 하나의 차례: 실행 시작 시각·코드 지문·앞 실행의 결과(prev)를 들고, 묶음 앞뒤로 save(지금까지의 결과)를 부른다.
    cut은 늘 저장할 수 있는 상태다 — 자료를 못 읽거나 예외로 끝나도 앞 실행의 끝난 묶음이 남는다(그때 ok는 False)."""

    def __init__(self, clock, start, code="직접 부름", prev=None, save=None, log=None):
        self.clock, self.start, self.code, self.save, self.log = clock, start, code, save or (lambda t: None), log or (lambda s: None)
        self.old = prev if isinstance(prev, dict) and same_cut(prev.get("cut"), code) else {}
        self.cut = {**copy.deepcopy(self.old["cut"]), "ok": False} if self.old else fresh_cut(code)

    def bind(self, dv) -> None:
        """자료를 읽은 뒤: 자료 버전이 다르면 이 테스트의 묶음만 처음부터(끊긴 횟수도 0). 같으면 시작만 하고 끝나지 않은 묶음을 끊긴 것으로 센다."""
        if not same_cut(self.cut, self.code, dv):
            self.old, self.cut = {}, fresh_cut(self.code, dv)
        elif self.cut["started"]:
            name, self.cut["started"] = self.cut["started"], None
            if name not in {p["name"] for p in self.cut["parts"]}:
                self.cut["breaks"][name] = self.cut["breaks"].get(name, 0) + 1

    def spent(self) -> float:
        return (self.clock() - self.start) / 60.0

    def late(self) -> bool:
        return self.spent() >= STOP_MIN

    def full(self) -> bool:
        """새 묶음을 시작하지 않을 때: STOP_MIN분이 지났거나 남은 시간이 가장 긴 앞 묶음보다 짧다."""
        x = self.spent()
        return x >= STOP_MIN or JOB_MIN - x < max((p["min"] for p in self.cut["parts"]), default=0.0)


def _verdict(cut) -> list[str]:
    """누수 검사의 이유 목록(다 끝나고 모두 통과면 빈 목록). 실패한 묶음이 있으면 덜 끝났어도 실패로 확정한다."""
    bad, out = [p for p in cut["parts"] if not p["ok"]], []
    broken = [n for n in _undone(cut) if cut["breaks"].get(n, 0) >= MAX_BREAKS]
    if bad:
        out.append(f"누수 검사 실패(묶음 {len(bad)}개: {', '.join(p['name'] for p in bad[:5])}{' …' if len(bad) > 5 else ''})")
    if any(p["min"] > LIMIT_MIN for p in cut["parts"]):
        out.append(f"실행 불가: 누수 검사 묶음 하나가 {LIMIT_MIN:.0f}분 초과")
    if broken:
        out.append(f"실행 불가: 누수 검사의 같은 묶음이 {MAX_BREAKS}번 끊김({', '.join(broken)})")
    return out or ([] if whole(cut) else [left_note(cut)])


def leak_items(raw, bounds, t, turn) -> None:
    """남은 묶음을 시간이 되는 만큼 목록 순서로 돌린다(그래서 끊긴 묶음이 맨 앞). 시작하기 전에 이름을, 끝나면 결과를 저장한다. 앞 실행에서 이미 실패로 정해졌으면 돌리지 않는다."""
    cut = turn.cut

    def save():
        turn.save({**t, "pass": False, "reasons": [left_note(cut)], "cut": cut})
    if whole(cut) or any(not r.startswith(LEFT) for r in _verdict(cut)):
        return
    chk = CC.Check(raw, bounds, clock=turn.clock)
    names = chk.names()
    if cut["names"] not in (None, names):                                         # 같은 자료·코드면 늘 같은 목록이다 — 다르면 앞 묶음을 믿지 않는다
        turn.cut = cut = fresh_cut(cut["code"], cut["dv"])
    cut["names"] = list(names)
    done = {p["name"] for p in cut["parts"]}
    for name in [n for n in names if n not in done]:                              # 늘 목록 순서로 돌므로 끊긴 묶음은 남은 것 가운데 맨 앞이다
        if turn.full():
            break
        cut["started"] = name
        save()
        got = chk.run(name)
        cut["parts"].append({"name": name, "ok": got["ok"] is True, "code": cut["code"], "dv": cut["dv"], "ver": CC.VERSION, "min": float(got["min"]), "items": [str(x) for x in got["items"]]})
        cut["started"] = None
        save()
        turn.log(f"누수 검사 {len(cut['parts'])}/{len(names)} {name}: {'같음' if got['ok'] is True else '다름 ' + str(len(got['items'])) + '개 — ' + ', '.join(got['items'][:5])} · {got['min']}분")
        if got["min"] > LIMIT_MIN:
            break


# ---------------------------------------------------------------- 관문 하나

def _kept(old, key, ok) -> dict | None:
    """앞 실행이 같은 자료·코드로 잰 값(시간·장부 건수). 모양이 틀리면 None(다시 잰다)."""
    x = old.get(key)
    return x if isinstance(x, dict) and ok(x) else None


def gate(pack, years, *, clock=time.monotonic, load_sec: float = 0.0, turn: Turn | None = None) -> dict:
    """묶음 하나의 관문. 하나라도 실패하면 pass False. 자료 점검은 이어 돌릴 때도 늘 다시 한다."""
    turn = turn or Turn(clock, clock())
    t = {"pass": False, "reasons": [], "data": data_items(pack, years)}
    if not t["data"]["ok"]:                                                       # 자료가 모자라면 장부가 오류로 멈추므로 시간·누수 검사는 하지 않는다
        t["reasons"], t["cut"] = [f"{TR.WAIT}: {x}" for x in t["data"]["wait"]], turn.cut
        return t
    turn.bind(pack.dv)

    def end(reasons):
        turn.cut["ok"] = whole(turn.cut)
        t["reasons"], t["cut"], t["pass"] = reasons, turn.cut, not reasons and turn.cut["ok"] is True
        return t
    for key, ok, make in (("time", lambda x: x.get("ok") is True and x.get("n_random") in BX.N_RANDOM_OK, lambda: time_items(pack, years, clock, load_sec)),
                          ("books", lambda x: set(x) == {"S", "맞수"}, lambda: book_items(pack, years))):
        if turn.late() and not _kept(turn.old, key, ok):
            return end([left_note(turn.cut)])
        t[key] = _kept(turn.old, key, ok) or make()
        if key == "time" and not t["time"]["ok"]:
            return end([f"실행 불가: 맞수 {BX.N_RANDOM_OK[-1]}개로도 {LIMIT_MIN:.0f}분 초과"])
    leak_items(pack.raw, BX.Ctx(pack, years).bounds(), t, turn)
    return end(_verdict(turn.cut))


def one(conn, store, spec, clock, turn: Turn | None = None) -> dict:
    """등록된 id 하나의 관문(gates.run이 부름). gate_min = 이번 실행에서 이 관문이 걸린 분."""
    info, start = TB.BO[spec.id], clock()
    turn = turn or Turn(clock, start)
    pack, bad = BD.load(conn, store, info.market)
    load_sec = max(0.0, clock() - start)
    if bad:
        t = {"pass": False, "reasons": [f"{TR.WAIT}: {x}" for x in bad], "cut": turn.cut}
    else:
        t = gate(pack, info.years, clock=clock, load_sec=load_sec, turn=turn)
    t["gate_min"] = round(max(0.0, clock() - start) / 60.0, 2)
    return t


def note(t) -> str:
    """관문 log·md 줄 끝: 어림 분·맞수 수·누수 검사 묶음 수·관문이 걸린 분(수익률 없음)."""
    x, cut = t.get("time"), t.get("cut") or {}
    est = f" · 확인 어림 {x['total_min']}분 · 무작위 맞수 {'모름' if x['n_random'] is None else str(x['n_random']) + '개씩 두 판'}" if x else ""
    return (est + (f" · 누수 검사 {sum(p['ok'] for p in cut['parts'])}/{len(cut['names'])} 묶음 통과" if cut.get("names") else "") + (f" · 관문 {t['gate_min']}분" if "gate_min" in t else ""))


def count_lines(t) -> list[str]:
    """건수 줄(적기만): 자료 단계의 건수 전부, 미국 시세 확보율, 장부 건수."""
    d, b, out = t.get("data") or {}, t.get("books") or {}, []
    join = lambda x: " · ".join(f"{k} {v}" for k, v in x.items())  # noqa: E731
    if d.get("counts"):
        out.append(f"자료 건수: {join(d['counts'])}")
    if d.get("secured"):
        out.append("시세 확보율(그해 지수 안 표본 종목 중 후보가 된 비율): " + " · ".join(f"{y} {'모름' if v is None else f'{v * 100:.0f}%'}" for y, v in d["secured"].items()))
    return out + [f"장부 건수({who}): {join(x)}" for who, x in b.items()]
