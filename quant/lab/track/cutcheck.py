"""날짜 잘라 비교 관문(Fable 설계 #816, 추세선 돌파 TK_RULE_10·11): 가공 전 자료의 '그때 모르던 값'만 바꿔 묶음과 장부를 다시 만들고, 그때까지의 결과가 같은지 본다.

- G1 날짜 자르기: 종가 t 뒤의 줄을 여러 모양(VARIANTS)으로 바꿔도 t까지의 자료 표·신호·모든 장부가 같아야 한다. 한국은 두 번 자른다 —
  ⓐ 한국 종가 t(한국 줄은 t 뒤, 미국 값은 t부터 바꿈: 그날 밤 값으로 정하는 것만 t 앞까지 비교) · ⓑ 미국 종가 t(모두 t 뒤, t까지 전부 비교).
- G2 당일 값: 시가 단계는 그날 고가·저가·종가·거래량 크기·종가 환율을, 장중 단계는 종가·종가 환율을 바꿔도 같아야 한다. G2밤(한국): 그날 밤 미국 값만 바꿔도 고루 들기의 한국 주식 체결이 같아야 한다.
- G3 하루 당기기: 하루 당긴 자료로는 달라야 한다(같으면 이 관문이 하루짜리 누수를 못 보는 것이다).
- 허용 예외: 숫자 상대 오차 TOL · ⓐ에서 t의 '미국 값을 쓰는 것' · G2 시가에서 P·PB의 갭 목표(그날 저가를 보는 daybook._low_first) · 보고만 판은 보지 않음.
- 만들어진 Panel·Pack 표는 바꾸지 않고 달력은 어느 변형에서도 그대로다. 모름(검사할 날 없음·주식 체결 0건·예외)은 실패다. 바꾼 묶음은 한 번에 하나만 든다.
- 결과에는 항목 이름·날짜·건수만 있다(종목·수익률 없음). bogates·borun은 부르지 않는다(그쪽이 여기를 부른다). 주문 코드가 아니다.
"""
from __future__ import annotations

import dataclasses as _dc
import math
import time
from collections import defaultdict

import numpy as np
import pandas as pd

from quant.dl import members as M
from quant.lab.track import bodata as BD
from quant.lab.track import book as B
from quant.lab.track import breakout as BK
from quant.lab.track import daybook as DB
from quant.lab.track import rules as R

VERSION = 1
TOL = 1e-9
SEED = 816
SPX = R.SPX
REAL = "S"                                             # 진짜 판(대표 판)
N_DATES = 3
GAPS = (1, 19, 20, 25)                                 # '돌아옴' 변형에서 비는 거래일 수
HALT_DAYS = 3                                          # '정지 뒤집기'에서 새로 멈추는 거래일 수
BACK_DAYS = 30                                         # 줄이 없던 종목이 돌아와 줄이 있는 거래일 수
EDGES = (1, 19, 20)                                    # 빈 날 경계: L+1 · L+19 · L+20
MADE_AFTER = 3                                         # 만든 자료: 매수 3거래일 뒤부터 바꾼다
MADE_AT = (2, 10, 15)                                  # 만든 빈 날·정지 자료에서 보는 날(바꾼 첫날 = 1)

US, EVE, NIGHT = "종가", "ⓐ", "ⓑ"                      # 자르는 때: 미국 종가 · 한국 종가 · (한국) 그날 밤 미국 종가
GONE, VALUE, LOST, BACK, HALT = "전부 사라짐", "값 바뀜", "영영 사라짐", "돌아옴", "정지 뒤집기"
VARIANTS = {"us": (GONE, VALUE, LOST, BACK), "kr": (GONE, VALUE, LOST, BACK, HALT)}
AT_OPEN, AT_INTRA, AT_NIGHT = "시가", "장중", "밤"

SIGNAL, BLANK, EDGE, REST, MONTH, RESUME = "신호일", "빈 날", "빈 날 경계", "정지", "달 끝", "재개일 체결"
FILL, OPEN_STOP, INTRA_STOP, NIGHT_FILL, GIVEN, GIVEN_G2 = "체결일", "시가 손절일", "장중 손절일", "고루 들기 체결일", "준 날", "준 날(당일 값)"
NO_DAY, NO_FILL, NOTHING = "검사할 날 없음", "주식 체결 0건", "비교한 것 없음"
DAY_PLATES, W_PLATES = ("P", "PA", "PB", "H", "S"), ("W_M", "W_Q")
EQUAL, HOLD, NEUTRAL, RIVALS = "고루 들기", "S&P 보유", "세금 중립", (0, 1)
RAW = "원래"                                           # 만들지 않은 자료의 이름

_COMMON = ("spx", "fx", "shiller", "spx_open")


# ================================================================ 가공 전 자료 바꾸기

def _rng(t, *tag):
    return np.random.default_rng([SEED, pd.Timestamp(t).toordinal(), *tag])


def _good(x):
    x = np.asarray(x, dtype=float)
    return np.isfinite(x) & (x > 0)


def _half(rng, names) -> set:
    """씨앗이 고정된 절반(올림)."""
    names = sorted(names)
    return {names[i] for i in rng.permutation(len(names))[:(len(names) + 1) // 2]}


def _bars(rng, c):
    """바꾼 네 가격(값이 깨지지 않게)."""
    c = np.where(_good(c), c, 100.0) * rng.uniform(0.6, 1.5, len(c))
    o = c * rng.uniform(0.95, 1.05, len(c))
    return o, np.fmax(o, c) * rng.uniform(1.001, 1.05, len(c)), np.fmin(o, c) * rng.uniform(0.95, 0.999, len(c)), c


def _put(s, m, v):
    s = s.astype(float).copy()
    s[m] = v
    return s


def _common_after(com, m, t, up: bool) -> dict:
    """미국 공통 값의 m줄을 바꾼다: SPY 수익(첫 줄은 시장 필터가 뒤집힐 만큼 크게)·SPY 시가 비율·환율. 실러 월 값은 언제나 t가 속한 달의 두 달 전 달부터. 달력은 그대로."""
    r, y = com["spx"].astype(float).copy(), com["shiller"]
    i = np.flatnonzero(m)
    if len(i):
        r.iloc[i] = 0.003 - r.iloc[i].fillna(0.0).clip(-0.5, 0.5).to_numpy() * 0.5
        r.iloc[i[0]] = -0.6 if up else 1.5
    late = np.asarray(y.index.to_period("M") >= pd.Timestamp(t).to_period("M") - (BD.SHILLER_LAG - 1))
    return {**com, "spx": r, "spx_open": _put(com["spx_open"], m, com["spx_open"][m] * 1.07), "fx": _put(com["fx"], m, com["fx"][m] * 1.37), "shiller": _put(y, late, y[late] * 2.0 + 1e-4)}


def _next_days(cal, t, n: int):
    i = int(cal.searchsorted(pd.Timestamp(t), side="right"))
    return cal[i:i + n]


def _last_day(cal, t):
    """t까지의 마지막 이 시장 거래일(없으면 None)."""
    i = int(cal.searchsorted(pd.Timestamp(t), side="right")) - 1
    return cal[i] if i >= 0 else None


# ---- 미국 종목

def _us_changed(rng, x) -> pd.DataFrame:
    n, y = len(x), x.astype(float).copy()
    o, h, lo, c = _bars(rng, y["close"].to_numpy())
    vol, fac = y["volume"].to_numpy(), y["adj_factor"].to_numpy()
    for k, v in (("open", o), ("high", h), ("low", lo), ("close", c), ("volume", np.where(np.isfinite(vol), vol, 0.0) * rng.uniform(0.2, 6.0, n) + 1.0),
                 ("adj_factor", np.where(_good(fac), fac, 1.0) * rng.uniform(0.5, 2.0, n))):
        y[k] = v
    return y


def _us_after(px, cal, t, variant) -> dict:
    today = _last_day(cal, t)
    here = {k for k, f in px.items() if today is not None and today in f.index and bool(_good(f.at[today, "close"]))}
    pick, soon, out = _half(_rng(t, 1), here), _next_days(cal, t, BACK_DAYS), {}
    for j, (k, f) in enumerate(sorted(px.items())):
        head, tail, rng = f[f.index <= t], f[f.index > t], _rng(t, 2, j)
        if variant == GONE or (variant == LOST and (k not in here or k in pick)):
            tail = tail[:0]
        else:
            tail = _us_changed(rng, tail)
            if variant == BACK and k in pick:
                tail = tail[~tail.index.isin(soon[:GAPS[j % len(GAPS)]])]
            elif variant == BACK and k not in here:                                 # 줄이 없던 종목이 바로 다음 거래일부터 돌아온다
                seed = pd.DataFrame({c: 100.0 if c in ("open", "high", "low", "close") else 1.0 if c == "adj_factor" else 1000.0 for c in f.columns}, index=soon.difference(tail.index))
                tail = pd.concat([x for x in (tail, _us_changed(rng, seed)) if len(x)] or [tail]).sort_index()
        out[k] = pd.concat([head, tail]) if len(tail) else head.copy()
    return out


def _spells_after(spells, t) -> list:
    """지금 지수 안에 있는 종목은 다음 날 나가고, 나중 편입은 (첫 것을) 다음 날로 당기고, 절반에는 1년 넘게 뒤의 새 구간을 더한다."""
    day, nxt, far = (str((t + pd.Timedelta(days=n)).date()) for n in (0, 1, 400))
    by = defaultdict(list)
    for s in spells:
        by[s.ticker].append(s)
    again, out = _half(_rng(t, 3), by), []
    for k in sorted(by):
        ss, inside = sorted(by[k], key=lambda s: s.start), False
        for s in ss:
            if s.start <= day:
                inside = s.end is None or s.end > day
                out.append(M.Spell(k, s.start, nxt if inside else s.end))
        if not inside and any(s.start > day for s in ss):
            out.append(M.Spell(k, nxt, None))
        elif k in again:
            out.append(M.Spell(k, far, None))
    return out


# ---- 한국 종목(긴 표)

def _kr_trading(x):
    v = x["volume"].where(x["volume"].notna(), x["value"]) if "volume" in x.columns else x["value"]
    return (v > 0) & _good(x["close"])


def _fit(x, cols: dict):
    """표에 있는 열만 바꾼 사본."""
    return x.assign(**{k: v for k, v in cols.items() if k in x.columns})


def _kr_changed(rng, x) -> pd.DataFrame:
    """한국 줄의 값을 모두 바꾼 사본: 가격·거래량·거래대금·등락률·전일 대비(기준가)·주식수·시총(그날 순위 뒤집기)·이름. 모두 거래된 줄이 된다."""
    n = len(x)
    o, h, lo, c = _bars(rng, x["close"].to_numpy(dtype=float))
    ret, vol = rng.uniform(-0.12, 0.12, n), np.nan_to_num(x["volume"].to_numpy(dtype=float)) * rng.uniform(0.2, 6.0, n) + 1.0
    g = x.groupby("date")["mcap"]
    return _fit(x, {"open": o, "high": h, "low": lo, "close": c, "ret": ret, "chg": c - c / (1.0 + ret), "volume": vol, "value": vol * c,
                    "shares": x["shares"].to_numpy(dtype=float) * rng.uniform(0.5, 2.0, n) if "shares" in x.columns else 0.0,
                    "mcap": (g.transform("max") + g.transform("min") - x["mcap"]).to_numpy(dtype=float) if n else [], "name": np.where(rng.random(n) < 0.1, "바뀐리츠", "바뀐이름")})


def _kr_new_lines(x, codes, days) -> pd.DataFrame:
    """줄이 없던 종목의 새 줄(값은 _kr_changed가 다시 바꾼다)."""
    n, m = len(codes) * len(days), x["mcap"].median()
    lines = {"date": np.tile(np.asarray(days), len(codes)), "code": np.repeat(np.asarray(codes, dtype=object), len(days)), "market": "KOSPI", "name": "새이름", "ret": 0.0, "chg": 0.0,
             "volume": 1000.0, "value": 1e5, "shares": 1000.0, "mcap": m if np.isfinite(m) else 1.0, **{k: 100.0 for k in ("open", "high", "low", "close")}}
    return pd.DataFrame({k: lines[k] for k in x.columns if k in lines}, index=range(n))


def _kr_after(px, cal, t, variant) -> pd.DataFrame:
    head, tail = px[px["date"] <= t], px[px["date"] > t]
    if variant == GONE:
        return head.copy()
    today, rng = _last_day(cal, t), _rng(t, 4)
    now = head[(head["date"] == today) & _good(head["close"])]
    here, moving = set(now["code"]), set(now.loc[_kr_trading(now), "code"])
    every, soon = sorted(set(px["code"])), _next_days(cal, t, BACK_DAYS)
    pick, away = _half(_rng(t, 5), here), [c for c in every if c not in here]
    tail = _kr_changed(rng, tail)
    if variant == LOST:
        tail = tail[tail["code"].isin(here - pick)]
    elif variant == BACK and len(soon):
        order = {c: soon[:GAPS[j % len(GAPS)]][-1] for j, c in enumerate(sorted(pick))}     # 이 날까지 비었다가 돌아온다
        tail = tail[~(tail["date"] <= tail["code"].map(order))]
        if away:
            new = _kr_changed(rng, _kr_new_lines(px, away, soon))
            tail = pd.concat([tail, new], ignore_index=True).drop_duplicates(["date", "code"], keep="first")
    elif variant == HALT and len(soon):
        stop, back = _half(_rng(t, 6), moving), sorted(here - moving)
        last = now.set_index("code")["close"]
        m = tail["code"].isin(stop) & tail["date"].isin(soon[:HALT_DAYS])
        zero = {k: 0.0 for k in ("open", "high", "low", "volume", "value", "chg", "ret")}
        tail = pd.concat([tail[~m], _fit(tail[m], {**zero, "close": tail.loc[m, "code"].map(last).to_numpy(dtype=float)})], ignore_index=True)
        have = set(tail.loc[tail["date"] == soon[0], "code"])
        new = _kr_changed(rng, _kr_new_lines(px, [c for c in back if c not in have], soon[:1]))
        tail = pd.concat([x for x in (tail, new) if len(x)] or [tail], ignore_index=True)
        first = (tail["date"] == soon[0]) & tail["code"].isin(back)                   # 재개일의 기준가(멈춘 때 종가의 절반)와 주식수가 멈추기 전과 크게 다르다
        close, base = tail.loc[first, "close"], 0.5 * tail.loc[first, "code"].map(last).astype(float)
        for k, x in (("chg", close - base), ("ret", close / base - 1.0), ("shares", tail.loc[first, "shares"] * 5.0 if "shares" in tail.columns else None)):
            if k in tail.columns:
                tail.loc[first, k] = x
    return pd.concat([head, tail], ignore_index=True) if len(tail) else head.copy()


def change_after(raw, t, side: str, variant: str, up: bool = True) -> dict:
    """G1: 자르는 때(side, 날짜 t) 뒤의 가공 전 줄만 바꾼 사본. up = 그때 시장 필터가 열려 있었나(지수를 반대로 크게 움직인다)."""
    t, com = pd.Timestamp(t), raw["common"]
    idx = com["spx"].index
    out = {**raw, "common": _common_after(com, np.asarray(idx >= t if side == EVE else idx > t), t, up)}
    if raw["market"] == "us":
        out["px"] = _us_after(raw["px"], idx, t, variant)
        if variant == VALUE:
            out["spells"] = _spells_after(raw["spells"], t)
        return out
    k = raw["k"].astype(float)
    late = np.asarray(k.index > t)
    return {**out, "kr_px": _kr_after(raw["kr_px"], raw["kr_cal"], t, variant), "k": _put(k, late, k[late] * (0.3 if up else 3.0))}


# ---- G2: 당일 값

def _common_day(com, t, keep_open: bool) -> dict:
    """t의 SPX 종가·환율을 바꾼다. keep_open이면 시가 ÷ 종가 비율을 맞춰 SPX 시가 값을 그대로 둔다."""
    if t not in com["spx"].index:
        return com
    m = np.asarray(com["spx"].index == t)
    old = float(com["spx"].fillna(0.0)[t])
    new = 1.09 * (1.0 + old) - 1.0
    ratio = float(com["spx_open"][t]) * ((1.0 + old) / (1.0 + new) if keep_open else 0.96)
    return {**com, "spx": _put(com["spx"], m, new), "spx_open": _put(com["spx_open"], m, ratio), "fx": _put(com["fx"], m, com["fx"][m] * 1.21)}


def _day_bar(rng, o, h, lo, c, stage):
    """그날 막대 하나의 바꾼 (고가, 저가, 종가). 시가 단계는 시가만, 장중 단계는 시가·고가·저가를 그대로 둔다. 바꿀 값이 없으면 None."""
    if stage == AT_INTRA:
        if not (np.isfinite([h, lo, c]).all() and h > lo > 0):
            return None
        new = lo + (h - lo) * float(rng.uniform(0.05, 0.95))
        return h, lo, new if abs(new - c) > 1e-6 * h else new + (h - new) / 2.0
    base = o if np.isfinite(o) and o > 0 else c
    new = base * float(rng.choice([0.93, 1.07])) * float(rng.uniform(0.98, 1.02))
    return max(base, new) * float(rng.uniform(1.001, 1.06)), min(base, new) * float(rng.uniform(0.94, 0.999)), new


def change_day(raw, t, stage: str) -> dict:
    """G2: 날짜 t의 값만 바꾼 사본. 시가 = 시가(한국은 기준가·주식수도)만 그대로, 장중 = 고가·저가까지 그대로, 밤 = 그날 밤 미국 값만 바꿈. 거래된 줄만 바꾼다(정지 줄은 그대로, 거래량은 0이 되지 않음)."""
    t, us = pd.Timestamp(t), raw["market"] == "us"
    out, rng = {**raw, "common": _common_day(raw["common"], t, keep_open=us)}, _rng(t, 7)
    if stage == AT_NIGHT:
        return out
    if us:
        out["px"] = dict(raw["px"])
        for k, f in sorted(raw["px"].items()):
            if t in f.index and f.at[t, "volume"] > 0 and _good(f.at[t, "close"]):
                got = _day_bar(rng, *(float(f.at[t, c]) for c in ("open", "high", "low", "close")), stage)
                if got:
                    f = f.astype(float).copy()
                    f.loc[t, ["high", "low", "close"]] = got
                    f.loc[t, "volume"] *= 1.0 if stage == AT_INTRA else float(rng.uniform(0.3, 5.0))
                    out["px"][k] = f
        return out
    px = raw["kr_px"].copy()
    for i in px.index[(px["date"] == t) & _kr_trading(px)]:
        c = float(px.at[i, "close"])
        got = _day_bar(rng, *(float(px.at[i, k]) if k in px.columns else np.nan for k in ("open", "high", "low")), c, stage)
        if not got:
            continue
        chg, ret = (float(px.at[i, k]) if k in px.columns else np.nan for k in ("chg", "ret"))
        base = float(BD._base_price(np.array([c]), np.array([chg]), np.array([ret]))[0][0])
        for k, v in (("high", got[0]), ("low", got[1]), ("close", got[2]), ("chg", got[2] - base), ("ret", got[2] / base - 1.0), ("mcap", float(px.at[i, "mcap"]) * got[2] / c)):
            if k in px.columns and (k not in ("chg", "ret") or np.isfinite(base)):
                px.at[i, k] = v
        if stage == AT_OPEN:
            x = float(rng.uniform(0.3, 5.0))
            for k in ("volume", "value"):
                if k in px.columns:
                    px.at[i, k] *= x
    return {**out, "kr_px": px}


# ---- G3: 하루 당기기

def _back(x):
    """하루 당긴 표: 그날 줄이 다음 줄의 값을 갖는다(마지막 줄은 그대로)."""
    y = x.copy()
    if len(x) > 1:
        y.iloc[:-1] = x.iloc[1:].to_numpy()
    return y


def _prev_day(cal, day):
    """달력에서 day보다 앞선 마지막 거래일(없으면 그대로)."""
    i = int(cal.searchsorted(pd.Timestamp(day), side="left")) - 1
    return str(cal[i].date()) if i >= 0 else day


def pull_one_day(raw) -> dict:
    """모든 가공 전 자료를 하루 당긴 사본."""
    com, idx = raw["common"], raw["common"]["spx"].index
    out = {**raw, "common": {**com, **{k: _back(com[k]) for k in _COMMON}}}
    if raw["market"] == "us":
        return {**out, "px": {k: _back(f) for k, f in raw["px"].items()},
                "spells": [M.Spell(s.ticker, _prev_day(idx, s.start), None if s.end is None else _prev_day(idx, s.end)) for s in raw["spells"]]}
    cal, px = raw["kr_cal"], raw["kr_px"]
    at = cal.searchsorted(px["date"])
    keep = at > 0
    return {**out, "kr_px": px[keep].assign(date=np.asarray(cal)[at[keep] - 1]), "k": _back(raw["k"])}


def pull_membership(raw) -> dict:
    """후보를 정하는 값만 하루 당긴 사본: 미국 = 지수 편입일, 한국 = 달 마지막 거래일의 시가총액."""
    if raw["market"] == "us":
        idx = raw["common"]["spx"].index
        return {**raw, "spells": [M.Spell(s.ticker, _prev_day(idx, s.start), s.end) for s in raw["spells"]]}
    cal, px = raw["kr_cal"], raw["kr_px"].copy()
    ends = [i for i in range(len(cal) - 1) if (cal[i].year, cal[i].month) != (cal[i + 1].year, cal[i + 1].month)]
    nxt = {cal[i]: cal[i + 1] for i in ends}
    later = px[px["date"].isin(list(nxt.values()))].set_index(["date", "code"])["mcap"]
    m = px["date"].isin(list(nxt))
    new = later.reindex(pd.MultiIndex.from_arrays([px.loc[m, "date"].map(nxt), px.loc[m, "code"]])).to_numpy(dtype=float)
    px.loc[m, "mcap"] = np.where(np.isfinite(new), new, px.loc[m, "mcap"].to_numpy(dtype=float))
    return {**raw, "kr_px": px}


# ---- 만든 자료: 진짜 판이 산 종목의 매수 3거래일 뒤부터

def _made(raw, kind, code, first, n_days=None) -> dict:
    """code의 first(그 시장 거래일)부터: 빈 날 = 줄을 지움, 정지 = 거래량 0, 재개 = 이틀 멈췄다가 0.6배 기준가로 다시 거래."""
    if raw["market"] == "us":
        f = raw["px"][code]
        late = f.index >= first
        x = f[~late] if kind == BLANK else f.assign(volume=np.where(late, 0.0, f["volume"]))
        return {**raw, "px": {**raw["px"], code: x}}
    px, cal = raw["kr_px"], raw["kr_cal"]
    mine = (px["code"] == code) & (px["date"] >= first)
    if kind == BLANK:
        return {**raw, "kr_px": px[~mine]}
    px = px.copy()
    back = _next_days(cal, first, 2)[-1]                                              # 재개 자료의 재개일(정지 이틀 뒤)
    halt = mine & ((px["date"] < back) if kind == RESUME else True)
    last = px.loc[(px["code"] == code) & (px["date"] < first)].sort_values("date")["close"].iloc[-1]
    for k in ("open", "high", "low", "volume", "value", "chg", "ret"):
        if k in px.columns:
            px.loc[halt, k] = 0.0
    if kind == RESUME:
        again = mine & ~halt
        for k in ("open", "high", "low", "close", "chg", "mcap"):
            if k in px.columns:
                px.loc[again, k] *= 0.6
    px.loc[halt, "close"] = last
    return {**raw, "kr_px": px}


# ================================================================ 비교

_ON_CAL = {"o": "수정 시가", "h": "수정 고가", "l": "수정 저가", "c": "수정 종가·보유 지수", "turn": "거래대금", "traded": "거래된 날", "live": "값이 정상인 날", "open_ok": "시가 체결 가능",
           "limit_open": "시가 하한가", "limit_up_open": "시가 상한가", "blank": "빈 날", "off": "쉰 날 수", "dead": "죽음", "mark_full": "평가값(깎기 전)", "mark_cut": "평가값(깎기 후)", "cand": "후보"}
_ON_US = {"rets": "수익표", "div": "배당률", "no_stop": "손절 멈춤 표", "tax_skip": "세금 매도 제외 표"}
_SIGNALS = {"peak": "고점", "trough": "저점", "down": "하락선", "up": "상승 추세선", "hit": "신호", "ratio": "거래대금 배수", "high252": "252일 최고가", "count": "거래된 날 수"}
_ALONE = "한쪽에만 있는 종목"
_WAITS = ("대기 매도", "대기 매수")


def _same(a, b) -> bool:
    """숫자 표가 같은가(상대 오차 TOL, 빈 값끼리는 같음)."""
    a, b = np.asarray(a), np.asarray(b)
    if a.shape != b.shape:
        return False
    if a.dtype.kind == "f" or b.dtype.kind == "f":
        return bool(np.isclose(a.astype(float), b.astype(float), rtol=TOL, atol=0.0, equal_nan=True).all())
    return bool(np.array_equal(a, b))


def _same_value(u, v) -> bool:
    if isinstance(u, float) and isinstance(v, float):
        return math.isclose(u, v, rel_tol=TOL, abs_tol=0.0) or (math.isnan(u) and math.isnan(v))
    return u == v


def _same_notes(x, y) -> bool:
    """기록 줄이 순서까지 같은가(줄의 마지막 칸이 값 묶음, 나머지는 글자·날짜)."""
    if len(x) != len(y):
        return False
    return all(a[:-1] == b[:-1] and len(a[-1]) == len(b[-1]) and all(_same_value(u, v) for u, v in zip(a[-1], b[-1])) for a, b in zip(x, y))


def diff_tables(p0, s0, p1, s1, t, side: str) -> list[str]:
    """t까지의 자료 표·신호 가운데 어긋난 항목 이름. 종목은 코드로 맞춘다. 한쪽에만 있는 종목은 t까지 후보였던 날이 없어야 한다."""
    n, t = p0.pos(t) + 1, pd.Timestamp(t)
    if not p0.cal.equals(p1.cal) or not p0.rets.index.equals(p1.rets.index):
        return ["달력"]
    a0, a1 = ({c: j for j, c in enumerate(p.codes)} for p in (p0, p1))
    both, bad = sorted(set(a0) & set(a1)), []
    j0, j1 = [a0[c] for c in both], [a1[c] for c in both]

    def lists(p):
        return None if p.w_lists is None else {i: {p.codes[j] for j in js} for i, js in p.w_lists.items() if i < n}
    w0, w1 = lists(p0), lists(p1)
    for p, own, other, w in ((p0, a0, a1, w0), (p1, a1, a0, w1)):
        alone = [c for c in own if c not in other]
        if alone and (bool(p.cand[:n][:, [own[c] for c in alone]].any()) or any(set(alone) & x for x in (w or {}).values())):
            bad.append(_ALONE)
    if w0 != w1:
        bad.append("W 후보")
    if not _same(p0.gate[:n], p1.gate[:n]):
        bad.append("시장 필터")
    bad += [name for k, name in _ON_CAL.items() if not _same(getattr(p0, k)[:n][:, j0], getattr(p1, k)[:n][:, j1])]
    bad += [name for k, name in _SIGNALS.items() if not _same(getattr(s0, k)[:n][:, j0], getattr(s1, k)[:n][:, j1])]
    idx = p0.rets.index
    m = int(idx.searchsorted(t, side="right"))                                       # 종목 열은 t까지
    u = int(idx.searchsorted(t, side="left")) if side == EVE else m                  # 미국 값(SPX 열·환율·SPX 시가)은 ⓐ에서 t 앞까지
    c0, c1 = [p0.cols[j] for j in j0], [p1.cols[j] for j in j1]
    for k, name in _ON_US.items():
        x, y = getattr(p0, k), getattr(p1, k)
        if not _same(x[c0].iloc[:m].to_numpy(), y[c1].iloc[:m].to_numpy()):
            bad.append(name)
        if SPX in x.columns and not _same(x[SPX].iloc[:u].to_numpy(), y[SPX].iloc[:u].to_numpy()):
            bad.append(f"{name}(SPX)")
    bad += [name for k, name in (("buy", "살 수 있는 날"), ("sell", "팔 수 있는 날")) if not _same(p0.tradable[k][c0].iloc[:m].to_numpy(), p1.tradable[k][c1].iloc[:m].to_numpy())]
    bad += [name for k, name in (("fx", "환율"), ("spx_open", "SPX 시가")) if not _same(getattr(p0, k).iloc[:u].to_numpy(), getattr(p1, k).iloc[:u].to_numpy())]
    return list(dict.fromkeys(bad))


# ================================================================ 장부 기록

class _Done(Exception):
    """볼 날까지 다 적었음(내부용)."""


class _Tape(list):
    """날짜 stop까지만 받는 기록. 그 뒤 날짜의 줄이 오면 장부를 멈춘다."""

    def __init__(self, stop):
        super().__init__()
        self.stop = stop

    def append(self, note):
        if note.date > self.stop:
            raise _Done
        super().append(note)


class _Blind(DB._Run):
    """G2 시가의 허용 예외: 바꾼 날(day)에는 P·PB의 갭 목표가 그날 저가를 보지 않게 한다. 나머지는 장부 그대로."""

    def __init__(self, *a, day, **k):
        super().__init__(*a, **k)
        self.day = day

    def _low_first(self, x, t):
        return False if self.p.cal[t] == self.day else super()._low_first(x, t)


def _leader(pack, table, a, z, rebal, tape) -> None:
    """W 판(borun.leader_rows와 같은 인자): 결정일 점수·체결·대기·비용·세금·순자산을 적는다."""
    kr, decide = pack.market == "kr", DB.leader_decide(pack, table)

    def scored(d):
        got = decide(d)
        for k in sorted(got):
            tape.append(B.Note(d, B.CLOSE, "점수", k, (float(got[k]),)))
        return got

    def nav(d, q, row, rt, value):
        tape.append(B.Note(d, B.NIGHT if kr else B.CLOSE, "순자산", "", (float(value),)))
    B.run_window(pack.rets_until(z), pack.fx, pack.div, a, z, scored, 1, 10, rebal, pack.kind_of, kr_buy_lag=int(kr), tradable=pack.tradable, no_stop=pack.no_stop,
                 tax_skip=pack.tax_skip, late_div=kr, trace=tape, on_day=nav)


def _tape_of(fn, t) -> list:
    tape = _Tape(t)
    try:
        fn(tape)
    except _Done:
        pass
    return tape


def books(pack, table, a, z, t, *, day_only: bool = False, blind=None) -> dict:
    """구간 (a, z)의 장부를 t까지 돌린 기록: 판 7개·무작위 맞수·고루 들기·기준 둘. day_only면 매일 장부(판 5개와 맞수)만. 맞수가 쓰는 진짜 판은 이 묶음에서 새로 돌린다."""
    out, full = {}, []
    real = DB.run_days(pack, table, a, z, BK.PLATES[REAL], trace=full)

    def day(name):
        def go(tape):
            if blind is None or BK.PLATES[name].sell <= 0:
                DB.run_days(pack, table, a, z, BK.PLATES[name], trace=tape)
            else:
                run = _Blind(pack, table, a, z, BK.PLATES[name], DB.Variant(), None, None, None, tape, day=blind)
                (run.run_us if run.us else run.run_kr)()
        return go
    for name in DAY_PLATES:
        out[f"판 {name}"] = [x for x in full if x.date <= t] if name == REAL else _tape_of(day(name), t)
    for k in RIVALS:
        out[f"맞수 {k}"] = _tape_of(lambda tape, k=k: DB.run_random(pack, table, a, z, real, k, trace=tape), t)
    if day_only:
        return out
    for name in W_PLATES:
        out[f"판 {name}"] = _tape_of(lambda tape, name=name: _leader(pack, table, a, z, name[2:], tape), t)
    out[EQUAL] = _tape_of(lambda tape: DB.equal_hold_window(pack, a, z, trace=tape), t)
    out[HOLD] = _tape_of(lambda tape: B.bench_window(pack.rets[[SPX]], pack.fx, pack.div, a, z, trace=tape), t)
    out[NEUTRAL] = _tape_of(lambda tape: B.bench_window_harvest(pack.rets[[SPX]], pack.fx, pack.div, a, z, round_trip_fx=False, trace=tape), t)
    return out


def _year_last(idx, t) -> bool:
    """t가 그해의 마지막 미국 거래일인가(연말 세금용 비례 매도가 있는 밤)."""
    i = int(idx.searchsorted(t, side="left"))
    return i < len(idx) and idx[i] == t and (i + 1 == len(idx) or idx[i + 1].year != t.year)


def view(book: str, notes, t, side: str, year_last: bool) -> dict:
    """비교할 줄: 종류 → [(날짜, 단계, 자산, 값)]. ⓐ에서 날짜 t의 줄은 한국 종가까지 정해지는 것만 남긴다.
    빼는 것: 단계가 '미국 밤'인 줄(SPX 체결·순자산·배당세·W 손절과 그 뒤의 대기 주문·연말 정산), SPX만 드는 기준, W·고루 들기의 연말 세금용 매도(목표를 적은 뒤의 체결).
    고루 들기와 W 체결 때의 대기 주문은 금액만 그날 밤 SPX로 정해지므로 종목은 남겨 비교한다."""
    out, late = defaultdict(list), False
    for d, stage, kind, asset, value in notes:
        if d > t:
            continue
        if d == t and side == EVE:
            tonight = book in (HOLD, NEUTRAL) or stage == B.NIGHT or (year_last and late and kind in ("체결", "비용", "세금"))
            aimed, late = late, late or kind == "목표"
            if tonight:
                if stage == B.NIGHT and kind in _WAITS and not aimed and (book == EQUAL or book[2:] in W_PLATES):
                    out[f"{kind} 종목"].append((d, stage, asset, () if book == EQUAL else (*value[:2], value[-1])))
                continue
        out[kind].append((d, stage, asset, value))
    return out


def diff_books(x: dict, y: dict, t, side: str, year_last: bool, stages=None) -> tuple[list[str], int]:
    """→ (어긋난 '장부 항목' 이름, 비교한 줄 수). stages를 주면(G2) 날짜 t의 줄은 그 단계만 본다."""
    bad, n = [], 0
    for book in x:
        a, b = (view(book, [r for r in w[book] if stages is None or r.date < t or r.stage in stages], t, side, year_last) for w in (x, y))
        for kind in sorted({*a, *b}):
            n += len(a.get(kind, ()))
            if not _same_notes(a.get(kind, []), b.get(kind, [])):
                bad.append(f"{book} {kind}")
    return bad, n


def night_fills(notes, idx) -> dict:
    """고루 들기 기록 → {날짜: 한국 종가에 낸 한국 주식 체결}(연말 세금용 매도는 뺌)."""
    out, aimed = defaultdict(list), None
    for d, stage, kind, asset, value in notes:
        if kind == "목표":
            aimed = d
        elif kind == "체결" and stage == B.CLOSE and asset != SPX and not (aimed == d and _year_last(idx, d)):
            out[d].append((d, stage, asset, value))
    return dict(out)


# ================================================================ 묶음 목록과 실행

def _three(days) -> list:
    """처음·가운데·끝(셋이 안 되면 있는 대로)."""
    days = sorted(set(days))
    return days if len(days) <= N_DATES else [days[round(i * (len(days) - 1) / (N_DATES - 1))] for i in range(N_DATES)]


@_dc.dataclass(frozen=True)
class _Item:
    name: str
    kind: str                       # G1 · G2 · G2밤 · G3 · 실패
    base: str = RAW
    day: pd.Timestamp | None = None
    side: str = ""                  # 자르는 때(G1) 또는 당기는 것(G3) 또는 실패 이유


class Check:
    """한 시장의 관문. raw = 가공 전 자료(bodata.load_raw), bounds = [(구간 첫날, 끝 날), …](이른 순), days를 주면 그 날짜들로 G1·G2를 만든다(기본은 설계의 날짜).
    names() → 묶음 이름 목록(같은 자료면 늘 같은 순서), run(이름) → {'name','ok','items'(어긋난 항목),'counts','min'(분)}."""

    def __init__(self, raw, bounds, days=None, *, clock=time.monotonic):
        self.raw, self.bounds, self.clock = raw, [(pd.Timestamp(a), pd.Timestamp(z)) for a, z in bounds], clock
        self.days = None if days is None else sorted({pd.Timestamp(d) for d in days})
        self.us = raw["market"] == "us"
        self.sides = (US,) if self.us else (EVE, NIGHT)
        self.natural, self.made, self.fills, self.signals = {}, {}, 0, []
        self._specs, self._held, self._plan = {}, None, None

    # ---- 바탕 묶음
    @staticmethod
    def _build(raw):
        pack = _dc.replace(BD.build(raw), raw=None)
        return pack, BK.table(pack.arrays())

    def _raw(self, base):
        return self.raw if base == RAW else _made(self.raw, *self._specs[base])

    def _base(self, base):
        """바탕 자료의 (원자료, 묶음, 신호 표). 하나만 들고 있는다."""
        if self._held is None or self._held[0] != base:
            self._held = None
            raw = self._raw(base)
            self._held = (base, raw, *self._build(raw))
        return self._held[1:]

    def span(self, t):
        """t를 품는 가장 이른 구간. 어느 구간의 안도 아니면 끝 날이 t인 구간, 그것도 없으면 None."""
        return next((w for w in self.bounds if w[0] <= t < w[1]), None) or next((w for w in self.bounds if w[1] == t), None)

    # ---- 날짜 고르기
    def names(self) -> list[str]:
        if self._plan is None:
            try:
                items = self._make_plan()
            except Exception as e:  # noqa: BLE001 — 종류만 남긴다. 만들지 못하면 모름이고 실패다
                items = [_Item("묶음 만들기", "실패", side=f"예외 {type(e).__name__}")]
            self._plan = {x.name: x for x in items}
        return list(self._plan)

    def _walk(self, pack, table):
        """진짜 판을 모든 구간에서 돌려 → (종가에 든 것 [(날짜, 열)], 주식 체결 [(날짜, 단계, 까닭, 열)], 만들 자료의 바탕이 될 거래 [(매수 날 번호, 열)]).
        날짜마다 그 날을 품는 가장 이른 구간의 것만."""
        at, held, fills, trades = {c: j for j, c in enumerate(pack.cols)}, [], [], []
        for a, z in self.bounds:
            tape = []
            res = DB.run_days(pack, table, a, z, BK.PLATES[REAL], trace=tape)
            for d, stage, kind, asset, value in tape:
                if asset in at and self.span(d) == (a, z) and d < z:
                    if kind == "걸린 매도":
                        held.append((d, at[asset]))
                    elif kind == "체결" and stage in (DB.OPEN, DB.INTRA):
                        fills.append((d, stage, value[-1], at[asset]))
            for x in res["trades"]:
                i, last = pack.pos(x["buy"]), MADE_AFTER + max(EDGES) - 1
                if self.span(x["buy"]) == (a, z) and x["days"] >= MADE_AFTER and i + last < len(pack.cal) and pack.cal[i + last] < z:
                    trades.append((i, at[x["asset"]]))
        return held, fills, sorted(set(trades))

    def _make_plan(self) -> list:
        _, pack, table = self._base(RAW)
        idx, cal = pack.rets.index, pack.cal
        inside = lambda d: any(a <= d < z for a, z in self.bounds)  # noqa: E731
        self.signals = [d for d, h in zip(cal, (table.hit & pack.cand).any(axis=1)) if h and inside(d)]
        if not self.signals:
            return [_Item(f"G1|{SIGNAL}|없음", "실패", side=NO_DAY)]
        held, fills, trades = self._walk(pack, table)
        self.fills, picks = len(fills), _three(trades)
        g1, g2, short = {}, {}, []

        def want(book, kind, natural, made, need):
            """natural = 자연히 있는 날들, made = [(바탕 이름, 날짜)] 모자란 만큼, need = 있어야 할 수."""
            self.natural[kind], self.made[kind] = len(natural), len(made)
            for base, d in [*((RAW, d) for d in natural), *made]:
                book.setdefault((base != RAW, base, d), None)
            if len(natural) + len(made) < need:
                short.append(kind)

        def make(kind, offsets):
            """산 종목 하나마다 만든 자료 하나. offsets = 바꾼 첫날을 1로 세는 날."""
            out = []
            for m, n in enumerate(offsets if picks else ()):
                i, j = picks[m % len(picks)]
                base = f"{kind}{m % len(picks) + 1}"
                self._specs[base] = (kind, pack.codes[j], cal[i + MADE_AFTER])
                out.append((base, cal[i + MADE_AFTER + n - 1]))
            return out
        if self.days is not None:
            mine = [d for d in self.days if self.span(d)]
            want(g1, GIVEN, mine, [], 1)
            inner = [d for d in mine if d in cal and self.span(d)[0] < d < self.span(d)[1]]
            want(g2, GIVEN_G2, inner, [], 0)
        else:
            run = np.zeros(pack.blank.shape, dtype=int)                              # 이어진 빈 날 수
            for i in range(1, len(run)):
                run[i] = np.where(pack.blank[i], run[i - 1] + 1, 0)
            at = {d: i for i, d in enumerate(cal)}
            signals = _three(self.signals)
            want(g1, SIGNAL, signals, [], 1)
            blank = _three(d for d, j in held if pack.blank[at[d], j])
            want(g1, BLANK, blank, make(BLANK, MADE_AT[:N_DATES - len(blank)]), N_DATES)
            edge = {n: min((d for d, j in held if run[at[d], j] == n), default=None) for n in EDGES}
            made = [x for n, d in edge.items() if d is None for x in make(BLANK, (n,))]
            want(g1, EDGE, [d for d in edge.values() if d is not None], made, len(EDGES))
            rest = _three(d for d, j in held if pack.off[at[d], j] > 0 and not pack.blank[at[d], j])
            want(g1, REST, rest, [] if self.us else make(REST, MADE_AT[:N_DATES - len(rest)]), 0 if self.us else N_DATES)
            year = signals[(len(signals) - 1) // 2].year                             # 위에서 고른 가운데 신호일의 해
            ends = [idx[(idx.year == year) & (idx.month == m)] for m in (1, 6, 12)]
            want(g1, MONTH, [e[-1] for e in ends if len(e) and self.span(e[-1])], [], len(ends))
            want(g2, FILL, _three(d for d, *_ in fills), [], 0)
            for kind, stage in ((OPEN_STOP, DB.OPEN), (INTRA_STOP, DB.INTRA)):
                want(g2, kind, [d for d, s, why, _ in fills if s == stage and why == BK.STOP][:1], [], 1)
            if not self.us:
                again = [d for d, _, _, j in fills if at[d] > 0 and pack.off[at[d] - 1, j] > 0][:1]
                want(g2, RESUME, again, [] if again else make(RESUME, (3,)), 1)
        label = lambda d: str(d.date())  # noqa: E731
        out = [_Item(f"G1|{base}|{label(d)}|{s}", "G1", base, d, s) for _, base, d in sorted(g1) for s in self.sides]
        out += [_Item(f"G2|{base}|{label(d)}", "G2", base, d) for _, base, d in sorted(g2)]
        if not self.us:
            days = [d for a, z in self.bounds for d in night_fills(_tape_of(lambda tape, a=a, z=z: DB.equal_hold_window(pack, a, z, trace=tape), z), idx) if self.span(d) == (a, z) and d < z]
            days = _three(days) if self.days is None else [d for d in self.days if d in set(days)]
            self.natural[NIGHT_FILL], self.made[NIGHT_FILL] = len(days), 0
            out += [_Item(f"G2밤|{RAW}|{label(d)}", "G2밤", RAW, d) for d in days] or [_Item(f"G2밤|{NIGHT_FILL}|없음", "실패", side=NO_DAY)]
        out += [_Item(f"G1·G2|{k}|모자람", "실패", side=NO_DAY) for k in short]
        return [*out, _Item("G3|전부", "G3", side="전부"), _Item(f"G3|{'편입일' if self.us else '달 끝 시총'}", "G3", side="후보")]

    # ---- 묶음 하나
    def run(self, name: str) -> dict:
        """묶음 하나를 돌린다. 어긋남·비교한 것 없음·예외·주식 체결 0건은 모두 ok False."""
        start = self.clock()
        if name not in self.names():
            raise ValueError("모르는 묶음 이름")
        x, n = self._plan[name], 0
        if x.kind == "실패":
            items = [x.side]
        elif not self.fills:
            items = [NO_FILL]
        else:
            try:
                items, n = {"G1": self._g1, "G2": self._g2, "G2밤": self._g2_night, "G3": self._g3}[x.kind](x)
                items = items if items or n else [NOTHING]
            except Exception as e:  # noqa: BLE001 — 종류만 남긴다
                items = [f"예외 {type(e).__name__}"]
        return {"name": name, "ok": not items, "items": items, "counts": {"어긋남": len(items), "비교한 줄": int(n), "주식 체결": self.fills, "자연": dict(self.natural), "만듦": dict(self.made)},
                "min": round(max(0.0, self.clock() - start) / 60.0, 3)}

    def _g1(self, x):
        raw, pack, table = self._base(x.base)
        t, w, last = x.day, self.span(x.day), _year_last(pack.rets.index, x.day)
        ours, items, n = books(pack, table, *w, t), [], 0
        up = bool(pack.gate[pack.pos(t)]) if pack.pos(t) >= 0 else True
        for v in VARIANTS[raw["market"]]:
            alt = self._build(change_after(raw, t, x.side, v, up))
            bad, k = diff_books(ours, books(*alt, *w, t), t, x.side, last)
            items += [f"{v}: {b}" for b in [*diff_tables(pack, table, *alt, t, x.side), *bad]]
            n += k
            del alt                                                                  # 바꾼 묶음은 한 번에 하나만
        return items, n

    def _g2(self, x):
        raw, pack, table = self._base(x.base)
        t, w, items, n = x.day, self.span(x.day), [], 0
        for stage, stages in ((AT_OPEN, (DB.OPEN,)), (AT_INTRA, (DB.OPEN, DB.INTRA))):
            blind = t if stage == AT_OPEN else None
            ours = books(pack, table, *w, t, day_only=True, blind=blind)
            alt = self._build(change_day(raw, t, stage))
            bad, k = diff_books(ours, books(*alt, *w, t, day_only=True, blind=blind), t, US, False, stages)
            items += [f"{stage}: {b}" for b in bad]
            n += k
            del alt
        return items, n

    def _g2_night(self, x):
        raw, pack, table = self._base(x.base)
        t, w, idx = x.day, self.span(x.day), pack.rets.index
        fills = lambda p: night_fills(_tape_of(lambda tape: DB.equal_hold_window(p, *w, trace=tape), t), idx).get(t, [])  # noqa: E731
        ours, alt = fills(pack), self._build(change_day(raw, t, AT_NIGHT))
        return ([] if _same_notes(ours, fills(alt[0])) else [f"{AT_NIGHT}: {EQUAL} 한국 주식 체결"]), len(ours)

    def _g3(self, x):
        """하루 당긴 자료로는 달라야 한다. 같으면 그 항목이 어긋난 것으로 남는다."""
        raw, pack, table = self._base(RAW)
        if x.side == "후보":
            z = max(b for _, b in self.bounds)
            alt = self._build(pull_membership(raw))
            lo, hi = pack.pos(min(a for a, _ in self.bounds)), pack.pos(z) + 1
            who = lambda p: [{p.codes[j] for j in np.flatnonzero(p.cand[i])} for i in range(max(lo, 0), hi)]  # noqa: E731
            return ([] if who(pack) != who(alt[0]) else ["하루 당겨도 같음: 후보"]), hi - lo
        t = self.signals[-1]
        w, alt = self.span(t), self._build(pull_one_day(raw))
        tables = set(diff_tables(pack, table, *alt, t, US)) & {*_SIGNALS.values(), "후보"}
        bad, n = diff_books(books(pack, table, *w, t), books(*alt, *w, t), t, US, False)
        plates = [b for b in bad if b.startswith("판 ")]
        return [f"하루 당겨도 같음: {k}" for k, hit in (("신호", tables), ("판", plates)) if not hit], n


# ================================================================ 통합 바구니(#701, TK_RULE_5~9) 날짜 잘라 비교·합성 자료 관문
# 결정 날 t까지만 남긴 자료(원자료·표·환율·BE/ME)로 점수·후보 목록·주문을 다시 만들어, 전체 자료로 만든 것과 같은지 본다. 하나라도 다르면 cut.ok False.
# 합성 자료(정지·상장폐지·재개·편입)는 실제 코드(후보 함수·거래 가능 표·장부)를 가짜 종목으로 돌려 기대 동작과 다르면 실패한다. 결과에는 건수만 적는다.

MIX_VERSION = 1
MIX_DAYS = 2                                           # 검사 날 t마다 t 포함 마지막 결정일 몇 개를 각각 그날까지의 입력으로 다시 만들어 비교하나
MIX_TOL = 1e-9
NO_MIX_DAY = "검사할 날 없음"
SYN_HALT = "거래정지·재개"
SYN_DELIST = "상장폐지"
SYN_JOIN = "편입"


def _num_same(a, b) -> bool:
    if a is None or b is None:
        return a is b
    a, b = float(a), float(b)
    if not (math.isfinite(a) and math.isfinite(b)):
        return (math.isnan(a) and math.isnan(b)) or a == b
    return abs(a - b) <= MIX_TOL * max(1.0, abs(a), abs(b))


def flat_same(x: dict, y: dict) -> bool:
    return set(x) == set(y) and all(_num_same(x[k], y[k]) for k in x)


def _ledger(b, decide, var, info, a, z, trace=None):
    res = B.run_window(b.book, b.fx, b.div, a, z, decide, var.n_e, var.n_s, info.rep, b.kind_of, kr_buy_lag=1, tradable=b.tradable, stock_stop=var.stock_stop, trace=trace)
    return res["nav"], [(str(x["date"]), x["ticker"], x["side"]) for x in res["trades"]]


def _same_nav(n0, n1) -> bool:
    return bool(len(n0) == len(n1) and np.allclose(n0.to_numpy(float), n1.to_numpy(float), rtol=1e-9, atol=0.0, equal_nan=True))


def _orders_at(full_b, sc, var, info, a, nxt, d) -> list:
    """결정 날 d에 정한 주문과 걸린 대기 기록: 장부를 d 다음 거래일까지 돌려(체결은 그 뒤) d의 '목표·대기 매도·대기 매수' 기록을 모은다. 장부의 가격·분배금·거래 가능 표는 전체 자료(체결 날 값), 점수만 sc의 것."""
    tr = []
    _ledger(full_b, sc.decide, var, info, a, nxt, tr)
    return [(n.kind, n.asset, tuple(round(float(v), 9) if isinstance(v, (int, float)) else v for v in n.value)) for n in tr if n.date == d]


def mix_cut(bundle, info, knobs, *, dates=None, synthetic=True) -> dict:
    """통합 바구니 날짜 잘라 비교 + 합성 자료. → {'ok','ver','mix_ver','cuts','days','diff','order_runs','order_diff','synthetic'}. 다른 날(diff)·다른 주문 실행(order_diff) 건수만 적는다.
    비교하는 결정 날 d마다 그날까지의 입력(수익·환율·분배금·코스피200 이음·한국 ETF·주식 원자료·BE/ME)만으로 묶음을 처음부터 다시 만들어(bundle.cut_build) 본다:
    ① d의 후보 목록·점수가 같나 ② d까지 장부(평가액·체결)가 같나 ③ d에 정한 주문·대기 기록이 같나.
    검사할 날이 없거나 다시 만들 수 없거나 예외가 나면 ok False(모름은 실패)."""
    from quant.lab.track import gates as G
    from quant.lab.track import mixdata as MD
    from quant.lab.track import mixscore as MS
    out = {"ok": False, "ver": VERSION, "mix_ver": MIX_VERSION, "cuts": 0, "days": 0, "diff": 0, "order_runs": 0, "order_diff": 0}
    try:
        if bundle.cut_build is None:
            return {**out, "why": "날짜를 잘라 다시 만들 수 없음"}
        var = info.main
        full = MS.Scorer(bundle, var, knobs)
        ts = [pd.Timestamp(d) for d in (dates if dates is not None else G._mix_dates(bundle, full, var))]
        if not ts:
            return {**out, "why": NO_MIX_DAY}
        alld = MD.decision_days(bundle.book.index)
        idx = bundle.book.index
        ds = sorted({d for t in ts for d in [x for x in alld if x <= t][-MIX_DAYS:]})
        for d in ds:
            cb = bundle.cut_build(d)
            cs = MS.Scorer(cb, var, knobs)
            out["cuts"] += 1
            out["days"] += 1
            s0, c0 = G._snap(full, d)
            s1, c1 = G._snap(cs, d)
            out["diff"] += int(c0 != c1 or not flat_same(s0, s1))
            i = int(idx.get_loc(d))
            a = idx[max(i - 260, 1)]
            if a < d:
                out["order_runs"] += 1
                (n0, r0), (n1, r1) = _ledger(bundle, full.decide, var, info, a, d), _ledger(cb, cs.decide, var, info, a, d)
                bad = r0 != r1 or not _same_nav(n0, n1)
                if i + 1 < len(idx):
                    bad = bad or _orders_at(bundle, full, var, info, a, idx[i + 1], d) != _orders_at(bundle, cs, var, info, a, idx[i + 1], d)
                out["order_diff"] += int(bad)
        if synthetic:
            out["synthetic"] = mix_synthetic()
        out["ok"] = (out["cuts"] > 0 and out["days"] > 0 and out["order_runs"] > 0 and out["diff"] == 0 and out["order_diff"] == 0
                     and (not synthetic or out["synthetic"]["ok"]))
    except Exception as e:  # noqa: BLE001 — 모르면 실패(종류만)
        out["ok"], out["why"] = False, type(e).__name__
    return out


# ---- 합성 자료: 가짜 종목으로 실제 후보·거래 가능·장부 코드를 돌린다

def _syn_px(days, rows):
    """rows: {코드: (처음 줄 번호, 마지막 줄 번호, 정지 줄 번호 집합, 시총 또는 (앞 시총, 바뀌는 줄 번호, 뒤 시총))} → 긴 표(가짜 종목 이름)."""
    recs = []
    for code, (a, z, halt, cap) in rows.items():
        for i in range(a, z + 1):
            stopped = i in halt
            c = cap if not isinstance(cap, tuple) else (cap[0] if i < cap[1] else cap[2])
            recs.append({"date": days[i], "code": code, "market": "KOSPI", "name": f"가짜종목{code[-2]}", "close": 1000.0, "ret": 0.0, "value": 0.0 if stopped else 1e9,
                         "mcap": float(c), "volume": 0.0 if stopped else 1e6, "high": 1000.0, "low": 1000.0})
    return pd.DataFrame(recs)


def _syn_ledger(days, flags, col, start, end, decide):
    """가짜 한국 주식 한 종목 'S'(수익 col)와 SPX만 있는 장부를 돌린다. flags = (살 수 있나, 팔 수 있나) 날짜 × 'S'."""
    book = pd.DataFrame({"SPX": 0.0, "S": col}, index=days)
    tab = {"buy": pd.DataFrame({"S": np.asarray(flags[0], bool)}, index=days), "sell": pd.DataFrame({"S": np.asarray(flags[1], bool)}, index=days)}
    kind = lambda c: "spx" if c == "SPX" else "kr_stock"  # noqa: E731
    return B.run_window(book, pd.Series(1300.0, index=days), pd.DataFrame(0.0, index=days, columns=book.columns), days[start], days[end], decide, 1, 1, "M", kind,
                        kr_buy_lag=1, tradable=tab)


def mix_synthetic() -> dict:
    """정지·재개·상장폐지·편입 네 경우를 가짜 종목으로 돌려 기대 동작과 같은지 본다. {'거래정지·재개','상장폐지','편입': True/False, 'ok'}. 예외는 그 경우 실패.
    - 거래정지·재개: 정지한 날은 후보에서 빠지고 재개 날 돌아온다. 들고 있던 종목의 매도 주문은 정지 중 체결되지 않고 첫 거래 가능일에, 멈춘 채 시작한 매수도 첫 가능일에 체결된다.
    - 상장폐지: 마지막 상장 날까지는 후보(결정 날엔 그 종목 포함), 그 뒤 후보 아님, 폐지 첫날부터 장부의 평가액은 마지막 상장 날 값 그대로.
    - 편입: 이미 거래 중인 종목의 시총이 나중에 커져(지수 편입 같은 미래 사건) 상위에 들어도 그 전 결정 날 후보는 그날까지의 자료로 자른 것과 같고 그 종목은 없다."""
    from quant.lab.track import feats as FE
    from quant.lab.track import kr as KR
    from quant.lab.track import mixdata as MD
    days = pd.bdate_range("2020-01-02", periods=160)
    res = {SYN_HALT: False, SYN_DELIST: False, SYN_JOIN: False}
    h1, h2 = set(range(22, 27)), set(range(20, 25))                    # 000020: 22~26번째 날 정지(보유 중), 000050: 20~24번째 날 정지(멈춘 채 시작)
    px = _syn_px(days, {"000010": (0, 159, set(), 500), "000020": (0, 159, h1, 900), "000030": (0, 50, set(), 800), "000040": (0, 159, set(), (100, 70, 5000)),
                        "000050": (0, 159, h2, 700)})
    st = KR.kr_stock_make(px)
    p = st["panel"]
    cand = lambda d, s=st: FE.stock_candidates(s, d, 2)  # noqa: E731
    try:
        buy, sell = MD._stock_flags(p, ["000020", "000050"])
        flags = [bool(buy["000020"].iloc[i]) for i in (21, 24, 27)] + [bool(sell["000020"].iloc[i]) for i in (21, 24, 27)]
        hold = lambda d: {"SPX": 0.0, "S": 2.5 if d < days[21] else -1.0}  # noqa: E731       # 첫 결정 날(21번째)에 팔기로 바꾼다
        r = _syn_ledger(days, (buy["000020"], sell["000020"]), 0.0, 20, 60, hold)
        sells = sorted(str(x["date"]) for x in r["trades"] if x["ticker"] == "S" and x["side"] == "sell")
        r2 = _syn_ledger(days, (buy["000050"], sell["000050"]), 0.0, 20, 60, lambda d: {"SPX": 0.0, "S": 2.5})
        buys2 = sorted(str(x["date"]) for x in r2["trades"] if x["ticker"] == "S" and x["side"] == "buy")
        res[SYN_HALT] = (flags == [True, False, True, True, False, True] and "000020" in cand(days[21]) and "000020" not in cand(days[24]) and "000020" in cand(days[27])
                         and sells == [str(days[27])] and buys2 == [str(days[25])])
    except Exception:  # noqa: BLE001
        pass
    try:
        dm = MD.delist_map(p, ["000030"])
        r = _syn_ledger(days, (np.ones(160, bool), np.ones(160, bool)), st["ret"]["000030"].to_numpy(), 20, 100, lambda d: {"SPX": 0.0, "S": 2.5})
        held = r["nav"].loc[days[50]:].to_numpy(float)                   # 마지막 상장 날부터 끝까지
        res[SYN_DELIST] = (dm["000030"] == days[50] and "000030" in cand(days[50]) and "000030" not in cand(days[51]) and bool((st["ret"]["000030"].iloc[51:] == 0.0).all())
                           and len(held) > 1 and bool(np.isfinite(held).all()) and bool(np.allclose(held, held[0], rtol=1e-12, atol=0.0)))
    except Exception:  # noqa: BLE001
        pass
    try:
        cut = KR.kr_stock_make(px[px["date"] <= days[69]])
        ref = cand(days[69])
        res[SYN_JOIN] = "000040" not in ref and ref == cand(days[69], cut) and "000040" in cand(days[70]) and "000040" in cand(days[100])
    except Exception:  # noqa: BLE001
        pass
    return {**res, "ok": all(res.values())}
