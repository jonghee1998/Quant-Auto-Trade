"""8차(계획 #109) 걸어가기 학습: 2년 블록, purge 21일 + embargo 5일, 시드 5개, 예측 저장·이어 하기, 블록별 조합 자동 선택.

학습 표본은 '라벨 끝 + 5거래일 ≤ 다시 학습하는 날'만 쓴다. 조합은 블록마다 '그 블록 시작 전까지의 블록 성적'으로만 고른다.
"""
from __future__ import annotations

import hashlib
import multiprocessing as mp
import os
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from . import features8 as F
from . import models8 as M

SEEDS = (0, 1, 2, 3, 4)
DEV_YEARS = (2000, 2002, 2004, 2006, 2008, 2010, 2012, 2014, 2016)
VALID_YEARS = (2018, 2020, 2022)
FIRST_SCORED = 2004                 # 개발 성적표는 2004년 블록부터(2000~2003은 조합 고르기용)
DATA_END = "2022-12-31"             # 홀드아웃(2023~)은 읽지도 않는다
EMBARGO, TAIL = 5, 26
MIN_TRAIN = 200
INNER_LIMIT_S = 150 * 60
ROUND = 8
DDL = """create table if not exists lab_preds (
  round int not null, exp text not null, combo text not null, date date not null, vals double precision[] not null,
  code_version text not null, data_date text not null, note text, at timestamptz not null default now(),
  primary key (round, exp, combo, date))"""


def pred_version() -> str:
    """예측을 만드는 코드(특성·모델·걸어가기)의 내용 해시. 이 값이 다른 예측이 섞이면 집계를 멈춘다."""
    h = hashlib.sha256()
    for name in ("features8.py", "models8.py", "walk8.py"):
        h.update(Path(__file__).with_name(name).read_bytes())
    return h.hexdigest()[:12]


# ------------------------------------------------------------------ 자료 묶음
@dataclass
class Data:
    index: pd.DatetimeIndex
    ohlcv: dict[str, pd.DataFrame]
    macro: dict[str, pd.Series]
    cols: list[str] = field(default_factory=list)
    tab: dict[str, np.ndarray] = field(default_factory=dict)       # 종목 → (날, 특성)
    seq: dict[str, np.ndarray] = field(default_factory=dict)       # 종목 → (날, 채널)
    close: dict[str, np.ndarray] = field(default_factory=dict)
    vf: dict[str, int] = field(default_factory=dict)               # 종목 → 시세 273거래일이 넘은 첫 위치
    wpos: np.ndarray = None                                        # 주 마지막 거래일의 위치
    _img: dict = field(default_factory=dict)

    @classmethod
    def build(cls, ohlcv: dict[str, pd.DataFrame], macro: dict[str, pd.Series], index: pd.DatetimeIndex) -> "Data":
        index = index[index <= pd.Timestamp(DATA_END)]
        d = cls(index=index, ohlcv={t: v.reindex(index) for t, v in ohlcv.items()}, macro={k: v.reindex(index) for k, v in macro.items()})
        mkt = F.market_features(d.macro) if all(k in d.macro for k in F.G4_SERIES) else pd.DataFrame(index=index)
        vix = d.macro.get("VIXCLS")
        for t, o in d.ohlcv.items():
            tab = pd.concat([F.tab_features(o), mkt], axis=1)
            d.cols = list(tab.columns)
            d.tab[t] = tab.to_numpy(dtype=float)
            d.seq[t] = F.seq_frame(o, vix).to_numpy(dtype=float)
            d.close[t] = o["c"].to_numpy(dtype=float)
            have = np.flatnonzero(np.isfinite(d.close[t]))
            d.vf[t] = int(have[F.MIN_DAYS]) if len(have) > F.MIN_DAYS else len(index)
        d.wpos = index.get_indexer(F.weekly_dates(index))
        return d

    def pos(self, date) -> int:
        return int(self.index.searchsorted(pd.Timestamp(date)))

    def year_start(self, year: int) -> int:
        return self.pos(f"{year}-01-01")

    def col_idx(self, groups: tuple[str, ...]) -> list[int]:
        return [i for i, c in enumerate(self.cols) if c.split("_")[0] in groups]

    def label(self, t: str, kind: str, h: int = F.H) -> np.ndarray:
        c = pd.Series(self.close[t])
        if kind == "vol":
            return F.fwd_logvol(c, h).to_numpy()
        if kind == "ret":
            return F.fwd_ret(c, h).to_numpy()
        if kind == "excess":   # 다음 h일 (종목 − SHY) 초과수익 ÷ 변동성. SHY가 없던 때(2002-07 전)는 3개월 국채 금리로 대신한다
            v = F.rv(c, 21).to_numpy() * np.sqrt(h / F.ANN)
            shy = F.fwd_ret(pd.Series(self.close["SHY"]), h).to_numpy()
            shy = np.where(np.isfinite(shy), shy, self.rf() * h / F.ANN)
            return (F.fwd_ret(c, h).to_numpy() - shy) / np.where(v > 0, v, np.nan)
        raise ValueError(kind)

    def rf(self) -> np.ndarray:
        """3개월 국채 금리(연율, 소수). 없으면 0."""
        if "DTB3" not in self.macro:
            return np.zeros(len(self.index))
        return np.nan_to_num(self.macro["DTB3"].ffill().to_numpy(dtype=float), nan=0.0) / 100

    def image(self, t: str, p: int, window: int) -> np.ndarray:
        k = (t, p, window)
        if k not in self._img:
            self._img[k] = F.candle_image(*F.bars(self.ohlcv[t], p, window))
        return self._img[k]


def blocks(data: Data, years: tuple[int, ...], end: str) -> list[tuple[int, int, int]]:
    """(연도, 다시 학습하는 날의 위치, 블록 끝 다음 위치)."""
    starts = [data.year_start(y) for y in years]
    ends = starts[1:] + [int(data.index.searchsorted(pd.Timestamp(end), side="right"))]
    return [(y, s, e) for y, s, e in zip(years, starts, ends)]


def train_positions(data: Data, t: str, rpos: int, h: int, step: int, need: int = 0) -> np.ndarray:
    """종목 t의 학습 표본 위치: 시세가 충분한 날부터, step거래일 간격, 라벨 끝 + embargo ≤ 다시 학습하는 날."""
    lo = max(data.vf[t], need)
    p = np.arange(0, rpos - h - EMBARGO + 1, step)
    return p[p >= lo]


def weekly_in(data: Data, lo: int, hi: int) -> np.ndarray:
    return data.wpos[(data.wpos >= lo) & (data.wpos < hi)]


# ------------------------------------------------------------------ 한 번의 학습(조합 × 블록 × 시드)
def fit_predict(spec, combo: dict, data: Data, rpos: int, pred_pos: np.ndarray, seed: int, st: dict, assets: tuple[str, ...] = ("SPY",)) -> np.ndarray:
    """돌려주는 것: (예측 날, 자산) 값. V=로그 변동성, Q=분위수 수익, P1=백분위(z), P2~=z."""
    kind, step, epochs = spec.kind, st["step"] * combo.get("step_mult", 1), st["epochs"]
    pool = [t for t in (F.POOL if combo.get("pool", True) else ["SPY"]) if t in data.tab]
    if kind in ("ridge", "boost", "mlp", "boostq", "boostp"):
        ci = data.col_idx(combo["groups"])
        h = combo.get("h", F.H)
        lab = "vol" if spec.family == "V" else "ret" if spec.family == "Q" else "excess"
        Xs, ys, ts = [], [], []
        for t in pool:
            p = train_positions(data, t, rpos, h, step)
            Xs.append(data.tab[t][p][:, ci]); ys.append(data.label(t, lab, h)[p]); ts.append(p)
        X, y, tt = np.vstack(Xs), np.concatenate(ys), np.concatenate(ts)
        keep = np.isfinite(X).mean(axis=0) >= 0.5          # 학습 창에 절반도 없는 특성은 뺀다
        X = X[:, keep]
        ok = np.isfinite(y) & np.isfinite(X).any(axis=1)
        X, y, tt = X[ok], y[ok], tt[ok]
        if len(y) < MIN_TRAIN:      # 학습 표본이 모자란 블록은 예측을 비운다(그 블록은 성적·선택에서 빠진다)
            return np.full((len(pred_pos), len(assets)), np.nan)
        P = np.stack([data.tab[a][pred_pos][:, ci][:, keep] for a in assets], axis=1)     # (날, 자산, 특성)
        flat = P.reshape(-1, P.shape[2])
        if kind == "ridge":
            out = M.ridge(combo.get("alpha", 10.0)).fit(X, y).predict(flat)
        elif kind == "mlp":
            out = M.train_reg("mlp", {"widths": combo["widths"], "dropout": combo["dropout"]}, X, y, tt, seed, epochs)(flat)
        else:
            m = M.boost(combo["depth"], combo["lr"], combo["trees"], seed, quantile=combo.get("q") if kind == "boostq" else None).fit(X, y)
            out = m.predict(flat)
            if kind == "boostp":    # 예측값의 학습 창 안 백분위 → z
                ref = np.sort(m.predict(X))
                out = np.searchsorted(ref, out, side="right") / len(ref)
        return out.reshape(len(pred_pos), len(assets))
    if kind in ("seq", "img"):
        L = combo["window"]
        Xs, ys, ts = [], [], []
        for t in pool:
            p = train_positions(data, t, rpos, F.H, step, need=L)
            if not len(p):
                continue
            Xs.append(np.stack([data.image(t, int(i), L) for i in p]) if kind == "img" else F.windows(data.seq[t], p, L))
            ys.append(data.label(t, "vol")[p]); ts.append(p)
        X, y, tt = np.concatenate(Xs), np.concatenate(ys), np.concatenate(ts)
        if np.isfinite(y).sum() < MIN_TRAIN:
            return np.full((len(pred_pos), 1), np.nan)
        P = (np.stack([data.image("SPY", int(i), L) for i in pred_pos]) if kind == "img" else F.windows(data.seq["SPY"], pred_pos, L))
        f = M.train_reg(combo["net"], combo.get("kw", {}), X, y, tt, seed, epochs, standardize=kind != "img")
        return f(P).reshape(len(pred_pos), 1)
    if kind in ("pos_mlp", "pos_seq"):
        X, aux, t_end = position_segments(data, pool, rpos, combo, kind)
        f = M.train_pos(combo["net"], combo.get("kw", {}), X, aux, t_end, seed, loss=combo["loss"], tax=combo["tax"], lo=combo.get("lo", 0.3), epochs=epochs,
                        excess=combo.get("excess", False), mean_pen=combo.get("mean_pen", 0.0), ann=combo.get("ann", False))
        P = np.stack([position_inputs(data, a, pred_pos, combo, kind) for a in assets], axis=1)
        return f(P.reshape((-1,) + P.shape[2:])).reshape(len(pred_pos), len(assets))
    raise ValueError(kind)


def position_inputs(data: Data, t: str, pos: np.ndarray, combo: dict, kind: str) -> np.ndarray:
    if kind == "pos_mlp":
        x = data.tab[t][pos][:, data.col_idx(combo["groups"])]
        return x[:, combo["_keep"]] if "_keep" in combo else x
    return F.windows(data.seq[t], pos, combo.get("window", 63))


def weekly_aux(data: Data, t: str, w: np.ndarray, delay: int = 0) -> dict[str, np.ndarray]:
    """주간 손실 재료(위치 w[1:]에 대해): 자산 수익, SHY 수익, 빌린 몫 비용(금리 + 연 1.39%), 미실현 이익 대용.
    delay=1(9차): 주 마지막 거래일 w에 정한 노출이 w+1 종가 → 다음 주 w+1 종가 수익을 받는다(엔진의 다음 거래일 체결과 같음). 미실현 이익 대용도 w+1 기준."""
    c, s = data.close[t], data.close["SHY"]
    rf = data.rf()[w[1:]] / 52
    a, b = np.minimum(w[:-1] + delay, len(c) - 1), np.minimum(w[1:] + delay, len(c) - 1)
    back = np.maximum(b - 252, 0)
    r252 = c[b] / c[back] - 1
    shy = s[b] / s[a] - 1
    return {"r": c[b] / c[a] - 1, "shy": np.where(np.isfinite(shy), shy, rf), "lev": rf + M.LEV_FEE / 52,     # SHY가 없던 때는 국채 금리
            "gain": np.clip(np.nan_to_num(r252 / (1 + r252), nan=0.0), 0, 1)}


def position_segments(data: Data, pool: list[str], rpos: int, combo: dict, kind: str):
    """풀 자산마다 52주 이어진 구간(가장 최근부터 거꾸로, 겹치지 않게). 주 위치는 다시 학습하는 날 − 5거래일까지만."""
    Xs, auxs, ends = [], {k: [] for k in ("r", "shy", "lev", "gain")}, []
    need = combo.get("window", 63) if kind == "pos_seq" else 0
    delay = combo.get("delay", 0)
    for t in pool:
        w = data.wpos[(data.wpos >= max(data.vf[t], need)) & (data.wpos <= rpos - EMBARGO - delay)]      # 마지막 w + delay ≤ 다시 학습하는 날 − 5거래일
        if len(w) < M.SEG + 1:
            continue
        a = weekly_aux(data, t, w, delay)
        x = position_inputs(data, t, w[1:], combo, kind)
        n = (len(w) - 1) // M.SEG
        off = (len(w) - 1) - n * M.SEG
        Xs.append(x[off:].reshape((n, M.SEG) + x.shape[1:]))
        for k in auxs:
            auxs[k].append(a[k][off:].reshape(n, M.SEG))
        ends.append(w[1:][off:].reshape(n, M.SEG)[:, -1])
    X = np.concatenate(Xs)
    keep = None
    if kind == "pos_mlp":
        keep = np.isfinite(X).mean(axis=(0, 1)) >= 0.5
        X = X[:, :, keep]
        combo["_keep"] = keep
    aux = {k: np.nan_to_num(np.concatenate(v), nan=0.0) for k, v in auxs.items()}
    return X, aux, np.concatenate(ends)


# ------------------------------------------------------------------ 저장소
class MemStore:
    """테스트용 저장소(같은 인터페이스)."""

    def __init__(self):
        self.rows: dict[tuple, tuple] = {}

    def put(self, exp, combo, dates, vals, version, data_date, note=None):
        for d, v in zip(dates, vals):
            self.rows[(exp, combo, pd.Timestamp(d))] = (list(map(float, v)), version, data_date, note)

    def get(self, exp: str) -> pd.DataFrame:
        r = [(k[1], k[2], *v) for k, v in self.rows.items() if k[0] == exp]
        return pd.DataFrame(r, columns=["combo", "date", "vals", "code_version", "data_date", "note"])

    def exps(self) -> list[str]:
        return sorted({k[0] for k in self.rows})


class DbStore(MemStore):
    def __init__(self, conn, round_no: int = ROUND):
        self.conn, self.round = conn, round_no
        with conn.cursor() as cur:
            cur.execute(DDL)
        conn.commit()

    def put(self, exp, combo, dates, vals, version, data_date, note=None):
        rows = [(self.round, exp, combo, pd.Timestamp(d).date(), [float(x) for x in v], version, data_date, note) for d, v in zip(dates, vals)]
        with self.conn.cursor() as cur:
            cur.executemany("""insert into lab_preds (round, exp, combo, date, vals, code_version, data_date, note) values (%s,%s,%s,%s,%s,%s,%s,%s)
                               on conflict (round, exp, combo, date) do update set vals = excluded.vals, code_version = excluded.code_version,
                               data_date = excluded.data_date, note = excluded.note, at = now()""", rows)
        self.conn.commit()

    def get(self, exp: str) -> pd.DataFrame:
        with self.conn.cursor() as cur:
            cur.execute("select combo, date, vals, code_version, data_date, note from lab_preds where round = %s and exp = %s", (self.round, exp))
            df = pd.DataFrame(cur.fetchall(), columns=["combo", "date", "vals", "code_version", "data_date", "note"])
        df["date"] = pd.to_datetime(df["date"])
        return df

    def exps(self) -> list[str]:
        with self.conn.cursor() as cur:
            cur.execute("select distinct exp from lab_preds where round = %s", (self.round,))
            return sorted(r[0] for r in cur.fetchall())


def frames(df: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """저장된 줄 → 조합별 (날짜 × 시드) 표."""
    out = {}
    for combo, g in df.groupby("combo"):
        g = g.sort_values("date")
        out[combo] = pd.DataFrame(np.array(g["vals"].tolist(), dtype=float), index=pd.DatetimeIndex(g["date"]))
    return out


# ------------------------------------------------------------------ 시드를 나란히(프로세스마다 스레드 1개)
_CTX: dict = {}


def _init(spec, data):
    _CTX["spec"], _CTX["data"] = spec, data


def _one(args):
    combo, rpos, pred_pos, seed, st, assets = args
    return fit_predict(_CTX["spec"], dict(combo), _CTX["data"], rpos, pred_pos, seed, st, assets)


def workers_for(spec, seeds) -> int:
    """신경망만 나란히 돌린다(표 모델은 금방 끝난다)."""
    if spec.kind in ("ridge", "boost", "boostq", "boostp"):
        return 1
    return max(1, min(len(seeds), os.cpu_count() or 1))


# ------------------------------------------------------------------ 실험 학습(이어 하기·시간 지킴이)
def train_exp(spec, data: Data, store, years: tuple[int, ...], end: str, *, version: str, clock_start: float | None = None,
              limit_s: float = INNER_LIMIT_S, seeds: tuple[int, ...] = SEEDS, assets: tuple[str, ...] = ("SPY",), log=print) -> dict:
    """spec의 모든 조합을 블록마다 시드 5개로 학습해 예측을 저장한다. 이미 저장된 (조합·블록)은 건너뛴다.
    시간이 모자라면 정해진 순서(표본 간격 5 → 10거래일, 에폭 12 → 8)로만 줄이고, 그래도 넘으면 저장하고 멈춘다(다시 실행하면 이어서)."""
    t0 = clock_start or time.time()
    data_date = str(data.index[-1].date())
    have = store.get(spec.id)
    have = have[(have["code_version"] == version) & (have["data_date"] == data_date)] if len(have) else have
    done = {(c, d) for c, d in zip(have["combo"], have["date"])} if len(have) else set()
    notes = [n for n in (have["note"].dropna().unique() if len(have) else []) if n]
    st = {"step": 5, "epochs": M.EPOCHS}
    nw = workers_for(spec, seeds)
    bl = blocks(data, years, end)
    todo = []
    for combo in spec.combos:
        for y, s, e in bl:
            pp = weekly_in(data, s, e)
            keys = [f"{combo['name']}|{a}" if len(assets) > 1 else combo["name"] for a in assets]
            if len(pp) and not all((k, data.index[p]) in done for k in keys for p in pp):
                todo.append((combo, y, s, pp, keys))
    if notes:      # 이전 실행에서 줄인 설정을 그대로 잇는다
        st = _parse_note(notes[0])
    elif todo and spec.kind not in ("ridge", "boost", "boostq", "boostp"):
        est = 0.0
        y, s, e = bl[-1]
        for combo in spec.combos:
            a = time.time()
            fit_predict(spec, dict(combo), data, s, weekly_in(data, s, e)[:2], 0, st, assets)
            one = time.time() - a
            est += one * sum((sk - data.vf.get("SPY", 0)) / max(s - data.vf.get("SPY", 0), 1) for _, sk, _ in bl) * len(seeds) / nw
        log(f"{spec.id}: 시간 어림 {est / 60:.0f}분(한도 {limit_s / 60:.0f}분)")
        if est > limit_s - (time.time() - t0):
            st["step"] = 10
            if est / 2 > limit_s - (time.time() - t0):
                st["epochs"] = 8
            log(f"{spec.id}: 시간 지킴이 — 표본 간격 {st['step']}거래일, 최대 에폭 {st['epochs']}")
    note = None if st == {"step": 5, "epochs": M.EPOCHS} else f"step={st['step']},epochs={st['epochs']}"
    n_done, stopped = 0, False
    pool = ProcessPoolExecutor(nw, mp_context=mp.get_context("spawn"), initializer=_init, initargs=(spec, data)) if nw > 1 and todo else None
    for combo, y, s, pp, keys in todo:
        if time.time() - t0 > limit_s:
            stopped = True
            break
        a = time.time()
        if pool is not None:
            outs = list(pool.map(_one, [(combo, s, pp, seed, st, assets) for seed in seeds]))
        else:
            outs = [fit_predict(spec, dict(combo), data, s, pp, seed, st, assets) for seed in seeds]
        vals = np.stack(outs, axis=2)   # (날, 자산, 시드)
        for j, k in enumerate(keys):
            store.put(spec.id, k, data.index[pp], vals[:, j, :], version, data_date, note)
        n_done += 1
        log(f"{spec.id} {combo['name']} {y}: {len(pp)}주 × 시드 {len(seeds)} ({time.time() - a:.0f}초)")
    if pool is not None:
        pool.shutdown()
    return {"id": spec.id, "blocks_done": n_done, "blocks_left": len(todo) - n_done, "stopped": stopped, "settings": st, "note": note}


def _parse_note(note: str) -> dict:
    kv = dict(x.split("=") for x in note.split(","))
    return {"step": int(kv["step"]), "epochs": int(kv["epochs"])}


# ------------------------------------------------------------------ 조합 고르기(안쪽 검증)와 이어 붙이기
def scoring_mask(data: Data, dates: pd.DatetimeIndex, bl: list[tuple[int, int, int]]) -> pd.Series:
    """성적을 잴 날: 각 블록의 마지막 26거래일은 뺀다(라벨이 그 블록 안에서 끝나지 않는다)."""
    pos = data.index.get_indexer(dates)
    ok = np.zeros(len(dates), dtype=bool)
    for _, s, e in bl:
        ok |= (pos >= s) & (pos < e - TAIL)
    return pd.Series(ok, index=dates)


def stitch(preds: dict[str, pd.DataFrame], metric, data: Data, years: tuple[int, ...], end: str, *, first: int = FIRST_SCORED,
           fixed_at: int | None = None) -> dict:
    """블록마다 '그 블록 시작 전 블록들'의 성적이 가장 좋은 조합을 골라 이어 붙인다. metric(조합 이름, 5시드 평균 예측) → 낮을수록 좋음.
    fixed_at이 있으면(검증) 그 연도 시점에 고른 조합 하나로 그 뒤 전부를 채운다. 돌려주는 preds에는 고른 조합 이름 열(_combo)이 붙는다."""
    bl = blocks(data, years, end)
    names = sorted(preds)
    chosen, parts, table, pick_fixed = {}, [], {}, None
    for y, s, e in bl:
        prior = [b for b in bl if b[0] < y]
        if y < first or not prior:
            continue
        scores = {}
        for c in names:
            m = preds[c].mean(axis=1)
            d = m.index[(m.index >= data.index[prior[0][1]]) & (m.index < data.index[s])]
            d = d[scoring_mask(data, d, prior).to_numpy()]
            scores[c] = metric(c, m.reindex(d)) if len(d) >= 20 else np.nan
        table[y] = scores
        good = {c: v for c, v in scores.items() if v == v}
        if not good:
            continue
        best = min(good, key=lambda c: (good[c], c))
        if fixed_at is not None:
            if y < fixed_at:
                continue
            pick_fixed = pick_fixed or best
            best = pick_fixed
        chosen[y] = best
        hi = data.index[min(e, len(data.index)) - 1]
        parts.append(preds[best].loc[data.index[s]:hi].assign(_combo=best))
    out = pd.concat(parts) if parts else pd.DataFrame()
    return {"preds": out[~out.index.duplicated()] if len(out) else out, "chosen": chosen, "scores": table}
