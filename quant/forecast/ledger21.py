"""주문 없는 실시간 장부 — 21차(설계 #556·판정 #561 ①) V1_VMT 줄(R21X 결과 '장부를 열 수 있음', 사람 결정 2027-01-01). 규칙을 그대로 얼려 새 날로 잰다.

**주문 코드 없음 — 기록만 한다.** 규칙은 `round21`·`round21x`의 V1_VMT 그대로(칸 해시가 처음 적은 값과 다르면 멈춘다, 새로 고른 조절값 없음):
- 그릇 HITEC QQQ·ENRGY XLE·MONEY XLF·MANUF XLI·BIGVAL SCHD·U SPY. 묶음 4개(1·4·7·10월 마지막 미국 거래일에 각자 한 번), 상위 2, 3위 안이면 그대로.
- 점수 = 가치 v·모멘텀 m·추세 r의 그릇 사이 순위 평균(`round21.scores`·`pick`). v는 켄 프렌치 BE/ME를 달력 6개월 늦춰(`round21x.late_x`) 쓴다.
- 체결·평가액은 `round11.book`과 같은 식: 결정 날 T 종가 뒤 정함 → T+1 종가 체결, 편도 0.15%(바뀐 비중만큼), U 아닌 그릇 연 0.20%p(매일 ÷252).
- 첫 상태: 시작 전 마지막 결정 날들(1·4·7·10월)의 묶음 보유를 각 결정 날까지의 자료만으로 정하고(앞선 보유 없음 = 띠 없음) 시작 날 종가에 산다고 본다(비용 없음).
  **2025-07~2026-12는 봉인 구간**이라 이 계산은 보유를 정하는 데만 쓰고, 그 구간의 수익·평가액은 계산하지 않는다(평가액은 시작 날 1에서 출발, 18차 K1과 같음).
- 그림자 줄(보고만): V0_MT(같은 규칙에서 가치 뺌), 고루 들기(`round21.ew_book` 방식: 첫 상태와 해마다 12월 마지막 거래일에 그때까지 가장 나중의 1·4·7·10월 결정 날 자격 그릇을 같은 비중).
- 기록 날 = 시작 뒤 미국 거래일. 그날 필요한 ETF 종가(SCHD는 들고 있을 때만)가 다 왔을 때만 적고, 안 왔으면 그날과 뒤 날을 다음 실행으로 넘긴다(옛 값으로 적지 않음).
  ETF 6개(SCHD 포함)는 모두 DB 수정 종가에서만 고정 날짜 READ_FROM(2024-07-01)부터 읽는다(R2의 SCHD 파일은 읽지 않음). 모든 그릇에 같은 자격 규칙 하나: 결정 날 T의 m·r 계산 창 안 일별 줄이
  빠짐없이 있어야 한다(없음·상장 전·빈 날이면 자격 없음, 채우지 않음, R21X 규칙 5). DB에 SCHD가 없으면 BIGVAL은 자격이 없고 기록은 계속한다(SCHD 채우기는 다음 카드).
- 저장: R2 `ledger/r21/v1/<미국 거래일>.json`(한 번 적은 날은 덮어쓰지 않음, 날마다 `state_after`) + `index.json`. 최대 30일 따라잡기. 금액·수량 없음(장부 1 단위).
  공개 로그에는 날짜·건수만(ETF 이름·비중·평가액 없음). 종료 코드는 `live_guard.exit_code`.

누수 막기 — '그날 알 수 있었나' 표(같은 표가 `docs/LAB.md`에 있다)

| 값 | 어디서 | 결정 날 T에 쓰는 것 | 그날 알 수 있었나 |
|---|---|---|---|
| ETF 수정 종가 | DB prices_daily(READ_FROM부터) | T 종가까지 | 예, 기록은 T+1 한국 오전(미국 마감 뒤) |
| 모멘텀 m | 위 종가의 달 로그수익 | T 달 빼고 앞 11개 달 | 예 |
| 추세 r | 위 종가 | T 종가 − T 달 포함 최근 10개 달말 평균 | 예 |
| 가치 v | 켄 프렌치 BE/ME | '쓸 수 있는 날 + 6개월 ≤ T'인 줄만 | 예(올라온 날보다 늦은 쪽으로 고정) |
| 체결가 | T+1 종가 | 기록은 T+1 마감 뒤 | 예 |
| 수정 종가 바뀜 | 나중 배당으로 과거 값이 같은 비율로 바뀜 | 수익·순위에 영향 없음 | 적은 날은 고치지 않음 |

날짜 잘라 비교 관문: 기록 날 d를 적기 전에, d 뒤 줄을 모두 지운 자료로 d의 결정·보유를 다시 계산해 읽은 자료 그대로의 결과와 하나라도 다르면 적지 않고 종료 코드 1.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np
import pandas as pd

from quant.market_calendar import next_us_session, us_sessions

from . import round11 as R11
from . import round21 as R21
from . import round21x as X
from .live_guard import exit_code, kst_today

VERSION = "v1"
ROOT = f"ledger/r21/{VERSION}"
START = pd.Timestamp("2027-01-04")
MAX_CATCHUP = 30
LINE = "V1_VMT"
READ_FROM = pd.Timestamp("2024-07-01")   # ETF를 읽는 창의 시작(고정 — 실행 날에서 세지 않아 언제 따라잡아도 같은 결정 날이 같은 자료를 본다)
BOWLS = list(X.EXEC_BOWLS)               # HITEC ENRGY MONEY MANUF BIGVAL U
U = R21.U
SLEEVES = R21.SLEEVE_MONTHS              # 1·4·7·10월
TOP = R21.TOP
SHADOWS = {"V0_MT": ["m", "r"]}          # 보고만: 가치 뺀 같은 규칙
PARTS = {LINE: ["v", "m", "r"], **SHADOWS}
EW = "EW"                                # 보고만: 고루 들기
FF_FILES = (R21.IND_M, R21.P6_M)         # 가치 계산에 쓰는 켄 프렌치 달 표(시장·산업·BIGVAL)
NO_STATE = "첫 상태 못 정함"


def cell_hash() -> str:
    """V1_VMT 칸 해시 + 그릇 + 늦춤 6개월(실행 판 R21X가 잠근 것과 같은 조합)."""
    c = [c for c in R21.cells() if c["name"] == LINE][0]
    return hashlib.sha256(json.dumps({"cell": c["hash"], "bowls": BOWLS, "lag_months": X.BM_LAG_MONTHS}, sort_keys=True).encode()).hexdigest()[:12]


@dataclass
class Inp:
    P: pd.DataFrame          # 미국 거래일 × 그릇(ALL) 수정 종가. 아직 안 온 날·빈 날·DB에 없는 ETF는 NaN(채우지 않음)
    x: pd.DataFrame          # 가치 표(이미 6개월 늦춘 날짜 × 그릇)


def cut(inp: Inp, d: pd.Timestamp) -> Inp:
    """d 뒤 줄을 모두 지운 자료."""
    return Inp(inp.P.loc[:d].copy(), inp.x[inp.x.index <= d].copy())


# ---------------------------------------------------------------- 달력

def month_last(y: int, m: int) -> pd.Timestamp:
    s = us_sessions(date(y, m, 1), date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1))
    return pd.Timestamp(s[-1])


def is_month_last(d: pd.Timestamp) -> bool:
    try:
        return next_us_session(d.date() + timedelta(days=1)).month != d.month
    except ValueError:
        return False


def last_before(months: tuple | set, before: pd.Timestamp) -> pd.Timestamp | None:
    """before 앞(같은 날 제외) 마지막 '그 달들의 마지막 미국 거래일'."""
    y, m = before.year, before.month
    for _ in range(26):
        if m in months:
            t = month_last(y, m)
            if t < before:
                return t
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    return None


# ---------------------------------------------------------------- 결정 날 점수(T 이하 줄만)

def window_full(s: pd.Series, T: pd.Timestamp) -> bool:
    """결정 날 T의 m·r 계산 창(T 달 1일의 11개월 전부터 T까지 = T 달 빼고 앞 11개 달 + T 달)의 일별 줄이 빠짐없이 있다. 채우지 않는다."""
    w0 = pd.Timestamp(year=T.year, month=T.month, day=1) - pd.DateOffset(months=R21.MOM_M)
    s = s.loc[:T]
    if T not in s.index or len(s) == 0 or s.index[0] > w0:      # 읽은 자료가 창을 다 덮지 못하면 자격 없음
        return False
    return bool(s.loc[w0:].notna().all())


def frame_at(inp: Inp, T: pd.Timestamp) -> pd.DataFrame | None:
    """결정 날 T의 그릇 × (v, m, r, elig). 계산에는 T 이하 줄만 넘긴다."""
    if T not in inp.P.index:
        return None
    P = inp.P.loc[:T]
    R = P.pct_change(fill_method=None)
    fr = X.exec_frames(R, inp.x[inp.x.index <= T], P, last=T).get(T)
    if fr is None:
        return None
    f = fr.copy()
    for b in BOWLS:                           # 모든 그릇에 같은 규칙 하나: 계산 창 안 일별 줄이 빠짐없어야 자격(SCHD가 DB에 없으면 BIGVAL은 자격 없음)
        if not window_full(P[b], T):
            f.at[b, "elig"] = False
    return f


def decide_sleeve(inp: Inp, T: pd.Timestamp, parts: list[str], held: list[str] | None) -> list[str] | None:
    f = frame_at(inp, T)
    if f is None:
        return None
    sc = R21.scores({T: f}, parts, BOWLS)
    return R21.pick(sc[T], held) if T in sc else None


def ew_target(inp: Inp, T: pd.Timestamp) -> dict[str, float] | None:
    f = frame_at(inp, T)
    if f is None:
        return None
    g = f.loc[[c for c in BOWLS if c in f.index]]
    el = list(g.index[g["elig"].to_numpy(bool)])
    return {b: 1.0 / len(el) for b in el} if el else None


# ---------------------------------------------------------------- 장부(round11.book과 같은 식)

def advance(H: dict, P: pd.DataFrame, d: pd.Timestamp, prev: pd.Timestamp) -> dict:
    """어제 종가 보유 → 오늘 종가: 그릇 수익, U 아닌 그릇 연 보수 차이 ÷252."""
    out = {}
    for b, v in H.items():
        r = float(P.at[d, b]) / float(P.at[prev, b]) - 1.0
        out[b] = v * (1.0 + r) * (1.0 if b == U else 1.0 - R21.FEE / 252)
    return out


def execute(H: dict, tgt: dict[str, float]) -> tuple[dict, float]:
    """오늘 종가에 목표 비중으로. 거래 비중 × 편도 비용을 평가액에서 뺀다. (새 보유, 거래 비중)"""
    V = sum(H.values())
    new = {b: w * V for b, w in tgt.items()}
    tr = sum(abs(new.get(b, 0.0) - H.get(b, 0.0)) for b in set(H) | set(new))
    V2 = V - R21.COST * tr
    return {b: w * V2 for b, w in tgt.items()}, (tr / V if V > 0 else 0.0)


def _equal(picks: list[str]) -> dict[str, float]:
    return {b: 1.0 / TOP for b in picks}


def first_state(inp: Inp, d0: pd.Timestamp) -> dict | None:
    """d0(첫 기록 날) 앞 마지막 결정 날들의 보유. 각 결정 날까지의 자료만 쓰고 수익은 재지 않는다(봉인 구간)."""
    out: dict = {}
    for name, parts in PARTS.items():
        sls = []
        for mo in SLEEVES:
            T = last_before((mo,), d0)
            f = frame_at(inp, T) if T is not None else None
            sc = R21.scores({T: f}, parts, BOWLS) if f is not None else {}
            if T not in sc:
                sls = None
                break
            picks = R21.sleeve_decisions(sc)[SLEEVES.index(mo)][T]
            sls.append({"H": dict(picks), "held": sorted(picks), "pend": None, "신호 날": str(T.date())})
        out[name] = sls
    T12 = last_before((12,), d0)
    T10 = last_before((10,), T12) if T12 is not None else None
    tgt = ew_target(inp, T10) if T10 is not None else None
    out[EW] = {"H": dict(tgt), "pend": None, "신호 날": str(T10.date())} if tgt else None
    return out if out[LINE] is not None else None


def _step_book(H, pend, P, d, prev):
    H = advance(H, P, d, prev)
    trade = None
    if pend:
        H, tr = execute(H, pend["tgt"])
        trade = {"거래 비중": tr, "신호 날": pend["from"]}
    return H, trade


def step(inp: Inp, state: dict | None, d: pd.Timestamp) -> tuple[dict, dict]:
    """기록 날 d의 (기록 몸통, 그날 끝 상태). state=None이면 첫 날(d 종가에 산다, 수익 없음).
    d 뒤 줄은 읽지 않는다(`P`는 d와 그 앞 거래일만 본다)."""
    P = inp.P
    i = P.index.get_loc(d)
    if state is None:
        state = first_state(inp, d)
        if state is None:
            raise LookupError(NO_STATE)
        first = True
    else:
        first, prev = False, P.index[i - 1]
    core, after = {"date": str(d.date())}, {}
    for name, parts in PARTS.items():
        sls = state.get(name)
        if sls is None:
            core[name], after[name] = None, None
            continue
        rows, new = [], []
        for mo, sl in zip(SLEEVES, sls):
            H, held, pend, trade, dec = sl["H"], sl["held"], sl.get("pend"), None, None
            if not first:
                H, trade = _step_book(H, pend, P, d, prev)
                pend = None
                if d.month == mo and is_month_last(d):
                    pick = decide_sleeve(inp, d, parts, held)
                    dec = {"신호 날": str(d.date()), "정함": pick is not None}
                    if pick is not None:
                        held, pend = pick, {"tgt": _equal(pick), "from": str(d.date())}
            new.append({"H": H, "held": held, "pend": pend, **({"신호 날": sl["신호 날"]} if first else {})})
            rows.append({"월": mo, "보유": sorted(H), "평가액": sum(H.values()), "결정": dec, "체결": trade})
        core[name] = {"nav": float(np.mean([r["평가액"] for r in rows])), "묶음": rows}
        after[name] = [{k: v for k, v in s.items() if k != "신호 날"} for s in new]
    ew = state.get(EW)
    if ew is None:
        core[EW], after[EW] = None, None
    else:
        H, pend, trade, dec = ew["H"], ew.get("pend"), None, None
        if not first:
            H, trade = _step_book(H, pend, P, d, prev)
            pend = None
            if d.month == 12 and is_month_last(d):
                T10 = last_before((10,), d)
                tgt = ew_target(inp, T10) if T10 is not None else None
                dec = {"신호 날": str(d.date()), "정함": tgt is not None}
                if tgt:
                    pend = {"tgt": tgt, "from": str(d.date())}
        core[EW] = {"nav": float(sum(H.values())), "보유": sorted(H), "결정": dec, "체결": trade}
        after[EW] = {"H": H, "pend": pend}
    core["첫 상태"] = first
    return core, after


def _canon(x) -> str:
    return json.dumps(x, sort_keys=True, default=str, ensure_ascii=False)


def needed(state: dict) -> list[str]:
    """그날 종가가 있어야 하는 그릇: SCHD 아닌 다섯 + 들고 있는 그릇 + 오늘 체결할 새 매수 대상."""
    held = set()
    for name in PARTS:
        for sl in state.get(name) or []:
            held |= set(sl["H"]) | set((sl.get("pend") or {}).get("tgt") or {})
    if state.get(EW):
        held |= set(state[EW]["H"]) | set((state[EW].get("pend") or {}).get("tgt") or {})
    return sorted({b for b in BOWLS if b != "BIGVAL"} | held)


def ready(inp: Inp, d: pd.Timestamp, state: dict, first: bool = False) -> bool:
    """오늘 종가와(첫 날이 아니면) 들고 있는 그릇의 직전 거래일 종가까지 다 있어야 한다."""
    if d not in inp.P.index:
        return False
    if not np.isfinite(inp.P.loc[d, needed(state)].to_numpy(float)).all():
        return False
    if first:
        return True
    i = inp.P.index.get_loc(d)
    if i == 0:
        return False
    held = set()
    for name in PARTS:
        for sl in state.get(name) or []:
            held |= set(sl["H"])
    if state.get(EW):
        held |= set(state[EW]["H"])
    prev = inp.P.iloc[i - 1]
    return bool(np.isfinite(prev[sorted(held)].to_numpy(float)).all())


# ---------------------------------------------------------------- 기록

def record(inp: Inp, store, *, today: pd.Timestamp | None = None, sha: str = "", ff: dict | None = None, log=print) -> dict:
    today = kst_today() if today is None else pd.Timestamp(today)
    end = today - pd.Timedelta(days=1)                                      # 미국 d 마감은 한국 d+1 오전 — 오늘 한국 날짜의 미국 거래일은 아직 없다
    ch = cell_hash()
    idx_path = f"{ROOT}/index.json"
    index = store.get_json(idx_path, {}) or {}
    done = sorted(index.get("days", []))
    last = max((pd.Timestamp(x) for x in done), default=START - pd.Timedelta(days=1))
    todo = [d for d in inp.P.index if last < d <= end and d >= START]
    if index.get("cell_hash") and index["cell_hash"] != ch:
        log(f"21차 V1 장부: {(todo[0] if todo else end).date()} 칸 해시 다름 → 멈춤")
        return {"적음": 0, "이유": "칸 해시 다름"}
    state = index.get("state") or None
    wrote, waiting = 0, []

    def save() -> dict:
        idx = {"version": VERSION, "start": str(START.date()), "line": LINE, "cell_hash": ch, "days": sorted(set(done)), "state": state}
        store.put_json(idx_path, idx)
        s = {"적음": wrote, "적은 날 수(전체)": len(idx["days"]), "마지막 날": idx["days"][-1] if idx["days"] else None}
        if waiting:
            s["기다림"] = waiting
        return s

    for n, d in enumerate(todo):
        if wrote >= MAX_CATCHUP:
            break
        path = f"{ROOT}/{d.date()}.json"
        old = store.get_json(path, None)
        if old is not None:                                                  # 지난 실행이 적고 index 전에 멈춤 → 상태를 되살린다
            if not old.get("state_after") or old.get("cell_hash") != ch:
                log(f"21차 V1 장부: {d.date()} 기록의 상태·규칙이 맞지 않음 → 멈춤")
                s = save()
                s["이유"] = "되살린 기록 다름"
                return s
            state = old["state_after"]
            done.append(str(d.date()))
            continue
        try:
            st0 = state if state else first_state(inp, d)
            if st0 is None:
                raise LookupError(NO_STATE)
            if not ready(inp, d, st0, first=not state):                                       # 종가가 다 오지 않음 — 빈 값·전날 값으로 적지 않고 다음 실행으로
                waiting = [str(x.date()) for x in todo[n:]]
                log(f"21차 V1 장부: {d.date()} ETF 종가 아직 다 안 옴 → 다음에 다시")
                break
            core, after = step(inp, state if state else None, d)
            core2, after2 = step(cut(inp, d), state if state else None, d)   # 날짜 잘라 비교: d 뒤 줄을 지운 자료로 다시
        except LookupError:
            log(f"21차 V1 장부: {d.date()} 첫 상태를 정하지 못함 → 멈춤")
            s = save()
            s["이유"] = NO_STATE
            return s
        except Exception as e:  # noqa: BLE001 — 종류 이름만
            log(f"21차 V1 장부: {d.date()} 계산 실패({type(e).__name__}) → 멈춤")
            s = save()
            s["이유"] = "계산 실패"
            return s
        if _canon(core) != _canon(core2) or _canon(after) != _canon(after2):
            log(f"21차 V1 장부: {d.date()} 잘라 비교 다름 → 적지 않음")
            s = save()
            s["이유"] = "잘라 비교 다름"
            return s
        rec = {"date": str(d.date()), "version": VERSION, "code": sha, "cell_hash": ch, "line": LINE, "ff_vintage": ff or {},
               "written_at": pd.Timestamp.now(tz="UTC").isoformat(timespec="seconds"), "기록": core, "state_after": after}
        store.put_json(path, rec)
        state = after
        done.append(str(d.date()))
        wrote += 1
    s = save()
    log(f"21차 V1 장부(주문 없음) 요약: {s}")
    return s


# ---------------------------------------------------------------- 자료 읽기(장부용 — round21.load_raw·load_etf는 2025-06에서 자른다)

def value_x(raw: dict) -> pd.DataFrame:
    """켄 프렌치 달 표 → 쓸 수 있는 날 × 그릇 ln(그릇 BE/ME ÷ 시장 BE/ME)(`round21.build`와 같은 식), 6개월 늦춤 적용."""
    far = pd.Timestamp("2100-01-01")
    mbm, _ = R21.market_bm(raw.get(R21.IND_M), end=far)
    xs = {}
    for b, (_, fm, c) in R21.BOWLS.items():
        if b not in BOWLS:
            continue
        tab, _ = R21.bm_table(raw.get(fm), end=far)
        if tab.empty or c not in tab.columns or mbm.empty:
            continue
        s = tab[c].dropna()
        m = pd.Series(mbm.reindex(pd.DatetimeIndex(s.index).year).to_numpy(float), index=s.index)
        with np.errstate(divide="ignore", invalid="ignore"):
            xs[b] = np.log(s / m)
        xs[b] = xs[b].replace([np.inf, -np.inf], np.nan).dropna()
    return X.late_x(pd.DataFrame(xs).sort_index(), X.BM_LAG_MONTHS)


def build_inp(etf: dict[str, pd.Series], x_late: pd.DataFrame, end: pd.Timestamp) -> Inp:
    days = pd.DatetimeIndex([pd.Timestamp(x) for x in us_sessions(READ_FROM.date(), end.date())])
    P = pd.DataFrame(np.nan, index=days, columns=R21.ALL)

    def clean(s):
        if s is None or not len(s):
            return None
        s = pd.Series(s, dtype=float)
        s.index = pd.DatetimeIndex(s.index)
        return s[~s.index.duplicated(keep="last")].where(lambda v: v > 0).reindex(days)
    for b in BOWLS:
        c = clean(etf.get(R21.ETF[b]))
        if c is not None:
            P[b] = c
    return Inp(P, x_late)


def load_etf(conn, end: pd.Timestamp) -> dict[str, pd.Series]:
    """DB 수정 종가에서 6개 ETF(SCHD 포함)를 고정 날짜 READ_FROM(2024-07-01)부터만. R2의 SCHD 파일은 읽지 않는다."""
    codes = sorted({R21.ETF[b] for b in BOWLS})
    with conn.cursor() as cur:
        cur.execute("""select i.code, p.date, p.close * p.adj_factor from prices_daily p join instruments i on i.id = p.instrument_id
                       where i.market = 'US' and i.code = any(%s) and p.date >= %s and p.date <= %s""", (codes, READ_FROM.date(), end.date()))
        pr = pd.DataFrame(cur.fetchall(), columns=["code", "date", "adj"])
    return {t: g.assign(date=pd.to_datetime(g["date"])).set_index("date")["adj"].astype(float).sort_index() for t, g in pr.groupby("code")}


def load_inputs(conn, store, today: pd.Timestamp) -> tuple[Inp, dict]:
    from quant.ingest import french as F
    end = today - pd.Timedelta(days=1)
    raw = {f: F.load(store, f) for f in FF_FILES}
    if any(v is None or v.empty for v in raw.values()):
        raise FileNotFoundError("ff")
    man = store.get_json("ff/manifest.json", {}) or {}
    ff = {f: (man.get(f) or {}).get("vintage") for f in FF_FILES}
    return build_inp(load_etf(conn, end), value_x(raw), end), ff


def main() -> int:
    from quant import dbconn
    from quant.dl.store import R2, configured
    if not configured():
        print("21차 V1 장부: R2 키 없음 → 장부를 적지 못함")
        return 1
    if not os.environ.get("DATABASE_URL"):
        print("21차 V1 장부: DATABASE_URL 키 없음 → 장부를 적지 못함")
        return 1
    try:
        store, today = R2(), kst_today()
        if today <= START:
            print("21차 V1 장부: 시작 전 → 적을 날 없음")
            return 0
        with dbconn.connect(os.environ["DATABASE_URL"]) as conn:
            inp, ff = load_inputs(conn, store, today)
        sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip() or "unknown"
        return exit_code(record(inp, store, today=today, sha=sha, ff=ff), START, today)
    except Exception as e:  # noqa: BLE001 — 메시지에 종목 코드·자료 이름이 들어갈 수 있어 종류 이름만 찍는다
        print(f"21차 V1 장부: 실패({type(e).__name__})")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
