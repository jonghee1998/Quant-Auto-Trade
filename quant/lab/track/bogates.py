"""추세선 돌파(Fable 설계 #808, TK_RULE_10·11) 관문: 자료 읽기 · 하루 평균 후보 수 · SPY 빈 날 · 잘린 구간 · 코스피200 빈 날·거래일 간격 · 봉인 뒤 0줄 · 흔들기 · 시간.

- 시도 0: 장부 줄·잠금이 없고 수익률은 로그·json에 쓰지 않는다. 공개 산출물에는 건수·날짜·분·이유만(종목 코드·이름 없음).
- data_items는 확인(borun.run_oos)의 잠그기 전 점검도 함께 쓴다.
- 흔들기: 확인 구간 안에서 신호가 난 처음·가운데·끝 날 t마다 원자료의 t 뒤 줄을 바꿔 묶음을 다시 만들고, t까지의 고점·선·신호와 P·S 장부의 t까지 주문·체결이 같은지 본다.
  하루 당긴 자료로 만든 묶음은 달라야 한다. 묶음을 다시 만드는 것은 id마다 최대 4번이고 바꾼 묶음은 한 번에 하나만 든다.
  한국은 같은 날짜의 미국 종가가 한국 종가보다 나중이라 미국 줄은 날짜 t부터 바꾼다(신호일 밤 값을 미리 쓰는 코드도 잡는다).
- 시간: 첫·끝 구간의 판 하나씩을 재어 id 하나의 전체 분을 어림하고, 맞수 200개로 150분을 넘으면 100개로, 그래도 넘으면 실행 불가.
"""
from __future__ import annotations

import copy
import dataclasses as _dc
import time

import numpy as np
import pandas as pd

from quant.dl import members as M
from quant.lab.track import bodata as BD
from quant.lab.track import book as B
from quant.lab.track import borun as BX
from quant.lab.track import breakout as BK
from quant.lab.track import daybook as DB
from quant.lab.track import rules as R
from quant.lab.track import run as TR
from quant.lab.track import tests_bo as TB

LIMIT_MIN = 150.0
TOL = 1e-9
MAX_DATES = 3
SHAKE_PLATES = ("P", "S")
_PANEL = ("open", "high", "low", "close", "adj", "ret", "value", "mcap", "traded", "listed")      # 흔들기가 바꾸는 한국 원자료 표
_COMMON = ("spx", "fx", "shiller", "spx_open")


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
    out["wait"], out["ok"] = wait, not wait
    return out


# ---------------------------------------------------------------- 흔들기: 원자료 바꾸기

def _rng(t, tag: int):
    return np.random.default_rng([DB.SEED, tag, pd.Timestamp(t).toordinal()])


def _set(x, m, v):
    """표·시리즈의 m줄만 v로 바꾼 사본."""
    if not m.any():
        return x
    y = x.copy()
    y.loc[m] = v
    return y


def _common_after(com, m, up: bool, t) -> dict:
    """미국 공통 자료의 m줄을 바꾼다: SPY 수익(첫 줄은 시장 필터가 뒤집힐 만큼)·SPY 시가 비율·환율. 실러 월 값은 t의 두 달 전 달부터(t의 달까지는 세 달 전 달 값을 쓴다). 모두 쓸 수 있는 값으로 남긴다."""
    r, y = com["spx"].copy(), com["shiller"]
    late = np.asarray(y.index.to_period("M") >= t.to_period("M") - (BD.SHILLER_LAG - 1))
    i = np.flatnonzero(m)
    if len(i):
        r.iloc[i] = 0.003 - r.iloc[i].fillna(0.0) * 0.5
        r.iloc[i[0]] = -0.6 if up else 1.5
    return {**com, "spx": r, "spx_open": _set(com["spx_open"], m, com["spx_open"][m] * 1.07), "fx": _set(com["fx"], m, com["fx"][m] * 1.37),
            "shiller": _set(y, late, y[late] * 2.0 + 1e-5)}


def _bars(rng, c):
    """바꾼 네 가격(값이 깨지지 않게): 종가에 무작위 배수, 시가·고가·저가는 그 둘레."""
    c = c * rng.uniform(0.6, 1.5, c.shape)
    o = c * rng.uniform(0.95, 1.05, c.shape)
    return o, np.fmax(o, c) * rng.uniform(1.0, 1.05, c.shape), np.fmin(o, c) * rng.uniform(0.95, 1.0, c.shape), c


def _px_after(f, t, j):
    """미국 종목 하나의 t 뒤 줄: 시가·고가·저가·종가·거래량·배율을 바꾼다(거래대금은 묶음이 종가 × 거래량으로 다시 셈)."""
    m = np.asarray(f.index > t)
    if not m.any():
        return f
    rng, y = _rng(t, j), f.copy()
    o, h, lo, c = _bars(rng, y.loc[m, "close"].to_numpy(dtype=float))
    for k, v in (("open", o), ("high", h), ("low", lo), ("close", c), ("volume", y.loc[m, "volume"].to_numpy(dtype=float) * rng.uniform(0.2, 6.0, len(c)) + 1.0),
                 ("adj_factor", y.loc[m, "adj_factor"].to_numpy(dtype=float) * rng.uniform(0.5, 2.0, len(c)))):
        y.loc[m, k] = v
    return y


def _spells_after(spells, t) -> list:
    """t 뒤 구성종목을 바꾼다: 지금 안에 있던 종목은 다음 날 나가고, 나중에 들어올 종목은 다음 날 들어온다.
    '기호 다시 씀'으로 빠지는 종목 목록(전체 구간으로 정하는 자료 거르기)은 그대로 두도록 그 목록이 달라지는 기호는 바꾸지 않는다."""
    nxt, day = str((t + pd.Timedelta(days=1)).date()), str(t.date())
    by: dict = {}
    for s in spells:
        by.setdefault(s.ticker, []).append(s)
    out = []
    for ss in by.values():
        new = []
        for s in sorted(ss, key=lambda s: s.start):
            if s.start > day:
                if not any(x.start > day for x in new):                        # 나중 편입은 첫 것만 다음 날로 당긴다
                    new.append(M.Spell(s.ticker, nxt, None))
            else:
                new.append(M.Spell(s.ticker, s.start, s.end if s.end is not None and s.end <= day else nxt))
        out += new if BD.reused(new) == BD.reused(ss) else ss
    return out


def _panel_after(stock, m, t) -> dict:
    """한국 주식 원자료의 m줄: 네 가격·지수(배율)·등락률·거래대금·시총(순위 뒤집기)·거래·상장·이름."""
    if not m.any():
        return stock
    q, rng = copy.copy(stock["panel"]), _rng(t, 1)
    shape = q.close.loc[m].shape
    listed = q.listed.loc[m].to_numpy(bool) & (rng.random(shape) > 0.02)
    traded = q.traded.loc[m].to_numpy(bool) & listed & (rng.random(shape) > 0.02)
    o, h, lo, c = _bars(rng, np.where(listed, q.close.loc[m].to_numpy(dtype=float), np.nan))
    mc = q.mcap.loc[m].to_numpy(dtype=float)
    ret = 0.01 - q.ret.loc[m].to_numpy(dtype=float) * 0.5
    flip = np.fmax.reduce(mc, axis=1, keepdims=True) + np.fmin.reduce(mc, axis=1, keepdims=True) - mc
    new = {"open": o, "high": h, "low": lo, "close": c, "adj": q.adj.loc[m].to_numpy(dtype=float) * rng.uniform(0.5, 2.0, shape), "ret": ret,
           "value": q.value.loc[m].to_numpy(dtype=float) * rng.uniform(0.2, 6.0, shape) + 1.0, "mcap": flip, "traded": traded, "listed": listed}
    for a, v in new.items():
        x = getattr(q, a)
        setattr(q, a, _set(x if a in ("traded", "listed") else x.astype(float), m, v))
    q.common = q.common.copy()
    own = np.asarray(stock["ret"].index > t)
    return {**stock, "panel": q, "ret": _set(stock["ret"], own, 0.01 - stock["ret"].loc[own] * 0.5), "name": _set(stock["name"], np.asarray(stock["name"].index > t), "변경")}


def perturb_after(raw, t, up: bool) -> dict:
    """원자료의 t 뒤 줄만 바꾼 사본(t까지는 그대로). up = t의 시장 필터가 열려 있었나(지수를 반대로 크게 움직인다)."""
    t, com = pd.Timestamp(t), raw["common"]
    idx = com["spx"].index
    if raw["market"] == "us":
        return {**raw, "common": _common_after(com, np.asarray(idx > t), up, t), "px": {k: _px_after(f, t, 10 + j) for j, (k, f) in enumerate(sorted(raw["px"].items()))},
                "spells": _spells_after(raw["spells"], t)}
    k, stock = raw["k"].astype(float), BD.stock_of(raw)
    return {**raw, "common": _common_after(com, np.asarray(idx >= t), up, t), "stock": _panel_after(stock, np.asarray(stock["panel"].dates > t), t),
            "k": _set(k, np.asarray(k.index > t), k[k.index > t] * (0.3 if up else 3.0))}


def _back(x):
    """하루 당긴 표: t 줄이 다음 줄 값을 갖는다(마지막 줄은 그대로)."""
    y = x.copy()
    if len(x) > 1:
        y.iloc[:-1] = x.iloc[1:].to_numpy()
    return y


def pull_one_day(raw) -> dict:
    """모든 원자료를 하루 당긴 사본."""
    out = {**raw, "common": {**raw["common"], **{k: _back(raw["common"][k]) for k in _COMMON}}}
    if raw["market"] == "us":
        day = lambda x: None if x is None else str((pd.Timestamp(x) - pd.Timedelta(days=1)).date())  # noqa: E731
        return {**out, "px": {k: _back(f) for k, f in raw["px"].items()}, "spells": [M.Spell(s.ticker, day(s.start), day(s.end)) for s in raw["spells"]]}
    stock = BD.stock_of(raw)
    q = copy.copy(stock["panel"])
    for a in _PANEL:
        setattr(q, a, _back(getattr(q, a)))
    return {**out, "stock": {**stock, "panel": q, "ret": _back(stock["ret"]), "name": _back(stock["name"])}, "k": _back(raw["k"])}


# ---------------------------------------------------------------- 흔들기: 비교

class _Done(Exception):
    """볼 날까지 다 돌았음(내부용)."""


class _Trace(DB._Run):
    """장부를 t까지만 돌리며 그날그날 정한 매수 주문(asked)과 종가에 걸려 있는 매도 주문(open: 전량 매도 예약 이유·내일의 손절선·목표)을 적는다.
    매도는 t 뒤에야 체결되므로 체결만 비교하면 t의 매도 판단이 다음 날 값을 봐도 드러나지 않는다."""

    def __init__(self, *a, stop, **k):
        super().__init__(*a, **k)
        self.stop, self.asked, self.open = stop, [], []

    def _judge(self, t):
        d = self.p.cal[t]
        if d > self.stop:
            raise _Done
        out = super()._judge(t)
        self.asked += [(d, self.p.cols[o["j"]], float(o["amt"]), float(o["ref"]), float(o["stop"])) for o in out]
        return out

    def _trend(self, t):
        super()._trend(t)
        self.open += [(self.p.cal[t], x.col, x.exit or "", float(x.entry if x.armed >= 0 else x.stop), float("nan") if x.armed >= 0 else float(x.target)) for x in self.pos]


def book_until(pack, table, name, a, z, t) -> dict:
    """판 하나의 장부를 구간 (a, z)에서 t까지: 매수 주문·걸려 있는 매도 주문·체결 목록과 주식 체결 수. 한국은 t의 미국 체결(그날 밤)을 뺀다."""
    run = _Trace(pack, table, a, z, BK.PLATES[name], DB.Variant(), None, None, None, stop=t)
    try:
        run.run_us() if run.us else run.run_kr()
    except _Done:
        pass
    tonight = lambda f: not run.us and f["date"] == t and (f["asset"] == R.SPX or f["why"] == "연말 세금")  # noqa: E731
    fills = [(f["date"], f["asset"], f["side"], f["why"], f["price"], f["qty"], f["krw"]) for f in run.fills if f["date"] <= t and not tonight(f)]
    return {"asked": run.asked, "open": run.open, "fills": fills, "stock": sum(1 for f in fills if f[1] != R.SPX)}


def _near(a, b) -> bool:
    return a.shape == b.shape and bool(np.allclose(a, b, rtol=TOL, atol=0.0, equal_nan=True))


def _same_rows(x, y) -> bool:
    """주문·체결 목록이 같은가(글자·날짜는 그대로, 숫자는 상대 오차 TOL)."""
    if len(x) != len(y):
        return False
    for a, b in zip(x, y):
        for u, v in zip(a, b):
            if isinstance(u, float) or isinstance(v, float):
                if not _near(np.asarray(u, dtype=float), np.asarray(v, dtype=float)):
                    return False
            elif u != v:
                return False
    return True


def same_signals(p0, t0, p1, t1, t) -> bool:
    """t까지의 고점·저점·선·신호·후보·시장 필터가 같은가. 종목은 코드로 맞추고, 한쪽 묶음에만 있는 종목은 t까지 후보였던 날이 없어야 한다."""
    n = p0.pos(t) + 1
    if p1.pos(t) + 1 != n or not p0.cal[:n].equals(p1.cal[:n]) or not np.array_equal(p0.gate[:n], p1.gate[:n]):
        return False
    a0, a1 = ({c: j for j, c in enumerate(p.codes)} for p in (p0, p1))
    for p, own, other in ((p0, a0, a1), (p1, a1, a0)):
        alone = [j for c, j in own.items() if c not in other]
        if alone and bool(p.cand[:n][:, alone].any()):
            return False
    both = sorted(set(a0) & set(a1))
    j0, j1 = [a0[c] for c in both], [a1[c] for c in both]
    for k in ("peak", "trough", "hit"):
        if not np.array_equal(getattr(t0, k)[:n][:, j0], getattr(t1, k)[:n][:, j1]):
            return False
    if not np.array_equal(p0.cand[:n][:, j0], p1.cand[:n][:, j1]):
        return False
    if any(not _near(getattr(t0, k)[:n][:, j0], getattr(t1, k)[:n][:, j1]) for k in ("down", "up", "ratio", "high252")):
        return False
    return {p0.codes[j] for j in p0.w_candidates(t)} == {p1.codes[j] for j in p1.w_candidates(t)}


def check_days(pack, table, bounds) -> list:
    """확인 구간(첫 구간의 첫날 ~ 마지막 구간 끝 앞) 안에서 신호가 난 날 중 처음·가운데·끝."""
    if not bounds:
        return []
    hit = (table.hit & pack.cand).any(axis=1)
    days = [d for d, h in zip(pack.cal, hit) if h and bounds[0][0] <= d < bounds[-1][1] and any(a <= d < z for a, z in bounds)]
    if len(days) > MAX_DATES:
        days = [days[int(round(i * (len(days) - 1) / (MAX_DATES - 1)))] for i in range(MAX_DATES)]
    return days


def shake(pack, ctx) -> dict:
    """{'ok','dates','leaks'(어긋난 날 수),'sensitive'(하루 당기자 달라졌나),'stock_fills'{판: 주식 체결 수}}. 검사할 날이 없거나 P나 S에 주식 체결이 한 건도 없으면 실패."""
    table, bounds = ctx.base(), ctx.bounds()
    days = check_days(pack, table, bounds)
    out = {"ok": False, "dates": len(days), "leaks": 0, "sensitive": False, "stock_fills": {n: 0 for n in SHAKE_PLATES}, "rebuilds": 0}
    if not days:
        return {**out, "why": "검사할 날 없음"}
    span = {t: next((a, z) for a, z in bounds if a <= t < z) for t in days}       # t를 품는 가장 이른 구간(장부가 가장 길게 쌓인 것)

    def books(p, tab, t):
        return {n: book_until(p, tab, n, *span[t], t) for n in SHAKE_PLATES}

    def same_books(x, y):
        return all(_same_rows(x[n][k], y[n][k]) for n in SHAKE_PLATES for k in ("asked", "open", "fills"))
    base = {t: books(pack, table, t) for t in days}
    for n in SHAKE_PLATES:
        out["stock_fills"][n] = sum(b[n]["stock"] for b in base.values())
    for t in days:
        alt = _dc.replace(BD.build(perturb_after(pack.raw, t, bool(pack.gate[pack.pos(t)]))), raw=None)
        out["rebuilds"] += 1
        tab = BK.table(alt.arrays())
        if not same_signals(pack, table, alt, tab, t) or not same_books(base[t], books(alt, tab, t)):
            out["leaks"] += 1
        del alt, tab                                                              # 바꾼 묶음은 한 번에 하나만
    alt = _dc.replace(BD.build(pull_one_day(pack.raw)), raw=None)
    out["rebuilds"] += 1
    tab = BK.table(alt.arrays())
    out["sensitive"] = any(not same_signals(pack, table, alt, tab, t) for t in days) and any(not same_books(base[t], books(alt, tab, t)) for t in days)
    out["ok"] = out["leaks"] == 0 and out["sensitive"] and all(out["stock_fills"].values())
    if not all(out["stock_fills"].values()):
        out["why"] = "검사한 날까지 주식 체결이 없는 판 있음"
    return out


# ---------------------------------------------------------------- 시간

N_DAY = len(BX.DAY_PLATES)                                                        # P·PA·PB·H·S
N_LEADER = len(TB.PLATES) - N_DAY                                                 # W_M·W_Q
N_NEIGHBOR = 2 * len(TB.KNOBS)
N_BEST = 1                                                                        # 가장 좋은 거래 뺀 판
N_TABLES = 1 + 4                                                                  # 기본 신호 표 + 배수·앞뒤 일수 이웃


def estimate_min(sec: dict, n_windows: int, n_random: int, n_report: int) -> float:
    """id 하나의 전체 분 = 자료 읽기 + 신호 표들 + 구간 수 × (매일 장부 판 전부 + W 판 + 고루 들기 + 무작위 맞수). sec = 구간 하나의 초."""
    per = sec["s"] * (N_DAY + N_NEIGHBOR + n_report + N_BEST) + sec["w"] * N_LEADER + sec["equal"] + sec["random"] * n_random
    return (sec["load"] + sec["table"] * N_TABLES + n_windows * per) / 60.0


def pick_random(estimate, limit: float = LIMIT_MIN):
    """→ (맞수 수 | None, 분). 200개로 한도를 넘으면 100개, 그래도 넘으면 None(실행 불가). 정확히 한도는 넘은 것이 아니다."""
    for n in BX.N_RANDOM_OK:
        m = estimate(n)
        if m <= limit:
            return n, m
    return None, m


def time_items(pack, years, clock, load_sec: float) -> dict:
    """첫·끝 구간에서 S(기준 포함)·무작위 맞수·W·고루 들기를 하나씩 재어 큰 값으로 어림한다. 수익률은 적지 않는다."""
    def took(fn):
        t0 = clock()
        got = fn()
        return got, max(0.0, clock() - t0)
    years = [int(y) for y in years]
    sec = {"load": float(load_sec), "table": 0.0, "s": 0.0, "w": 0.0, "equal": 0.0, "random": 0.0}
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


# ---------------------------------------------------------------- 관문 하나

def gate(pack, years, *, clock=time.monotonic, load_sec: float = 0.0) -> dict:
    """묶음 하나의 관문. 하나라도 실패하면 pass False."""
    t = {"pass": False, "reasons": [], "data": data_items(pack, years)}
    if not t["data"]["ok"]:                                                       # 자료가 모자라면 장부가 오류로 멈추므로 흔들기·시간은 재지 않는다
        t["reasons"] = [f"{TR.WAIT}: {x}" for x in t["data"]["wait"]]
        return t
    t["shake"] = shake(pack, BX.Ctx(pack, years))
    if not t["shake"]["ok"]:
        t["reasons"].append("흔들기 검사 실패(미래 값을 쓰거나, 하루 당겨도 같거나, 검사할 날·체결이 없음)")
    t["time"] = time_items(pack, years, clock, load_sec)
    if not t["time"]["ok"]:
        t["reasons"].append(f"실행 불가: 맞수 {BX.N_RANDOM_OK[-1]}개로도 {LIMIT_MIN:.0f}분 초과")
    t["pass"] = not t["reasons"]
    return t


def one(conn, store, spec, clock) -> dict:
    """등록된 id 하나의 관문(gates.run이 부름). gate_min = 관문 자신이 걸린 분."""
    info, start = TB.BO[spec.id], clock()
    pack, bad = BD.load(conn, store, info.market)
    load_sec = max(0.0, clock() - start)
    if bad:
        t = {"pass": False, "reasons": [f"{TR.WAIT}: {x}" for x in bad]}
    else:
        t = gate(pack, info.years, clock=clock, load_sec=load_sec)
    t["gate_min"] = round(max(0.0, clock() - start) / 60.0, 2)
    return t


def note(t) -> str:
    """관문 log·md 줄 끝: 어림 분·맞수 수·관문이 걸린 분(수익률 없음)."""
    x = t.get("time")
    est = f" · 확인 어림 {x['total_min']}분 · 무작위 맞수 {'모름' if x['n_random'] is None else x['n_random']}개" if x else ""
    return est + (f" · 관문 {t['gate_min']}분" if "gate_min" in t else "")
