"""지표 화면 '주요 사건' 후보 날짜 — 숫자로만 고른다(AI 없음).

매일 상세 계산(quant/detail.py)이 지표마다 최근 1년에서 크게 움직인 날을 골라 item_detail에 넣고,
아침 브리프의 `events` 부분(docs/BRIEF.md)이 아직 설명이 없는 날짜만 찾아 market_events에 저장한다.
설계: 지표 탭 주요 사건 보기 설계안(2026-12-13, 사용자 확정 — 평소의 2.5배, 1년 지난 사건은 화면에서만 숨김).

후보 세 가지('평소' = 그날을 뺀 직전 60거래일 하루 변동률의 표준편차, 화면의 '평소 대비'와 같은 기준):
- day  하루 급변: |그날 변동률| ÷ 평소 ≥ 2.5
- 5d   며칠 급변: |5거래일 누적 변동률| ÷ (창 시작 전 평소 × √5) ≥ 2.5
- high·low  1년 최고·최저일(그 뒤 5거래일 동안 새 최고·최저가 없을 때만 — 날마다 날짜가 바뀌어 다시 찾지 않게)
5거래일 안에 후보가 여럿이면 배수가 가장 큰 하루만 남기고, 최고·최저일이 그 안에 있으면 그 후보에 합친다.
저장은 지표당 최대 8개, 화면 표시는 최대 5개(최고·최저일 먼저, 나머지는 배수 큰 순).
"""
from __future__ import annotations

import math

import pandas as pd

K = 2.5          # 평소의 몇 배부터 '크게'인가(사용자 확정)
LOOKBACK = 60    # 평소 = 직전 60거래일(quant/market.move_z와 같음)
GAP = 5          # 이 거래일 수 안의 후보는 사건 하나로 묶는다
KEEP = 8         # 지표당 저장 개수
SHOW = 5         # 화면에 보이는 개수
DAYS = 365       # 차트와 같은 1년

# 같은 날 같은 묶음은 사건 하나로 찾는다(미국 증시·한국 증시·환율·구리)
GROUP = {"spx": "us", "ndx": "us", "vix": "us", "korea": "kr", "kosdaq": "kr", "vkospi": "kr", "usdkrw": "fx", "copper": "copper"}
GROUP_NAME = {"us": "미국 증시", "kr": "한국 증시", "fx": "원/달러 환율", "copper": "구리"}


def _r(x, nd: int = 2) -> float | None:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return round(v, nd) if math.isfinite(v) else None


def candidates(s: pd.Series, days: int = DAYS, k: float = K, lookback: int = LOOKBACK, gap: int = GAP,
               keep: int = KEEP, show: int = SHOW) -> list[dict]:
    """최근 days일의 큰 변동일 후보(날짜 내림차순). 그날까지 있는 값만 쓴다 — 마지막 날짜 뒤의 날짜는 나오지 않는다.
    각 후보: date, kind(day·5d·high·low), change(그날 또는 5일 누적 %), ratio(평소 대비 배수, 최고·최저는 None),
    value(그날 값), start(5d만 — 누적 시작 거래일), extreme(합쳐진 최고·최저 표시), after1w·after4w(5·20거래일 뒤 %), show."""
    s = pd.to_numeric(s, errors="coerce").dropna().sort_index()
    s = s[~s.index.duplicated(keep="last")]
    if len(s) < lookback + gap + 1:
        return []
    idx = s.index
    r = s.pct_change(fill_method=None) * 100
    std = r.rolling(lookback).std().shift(1)            # 그날을 뺀 직전 60거래일
    c5 = (s / s.shift(5) - 1) * 100
    std5 = std.shift(4)                                  # 5일 창(t-4..t)이 시작되기 전의 평소
    first = int(idx.searchsorted(idx[-1] - pd.Timedelta(days=days)))
    last = len(s) - 1

    raw: list[dict] = []
    for i in range(first, last + 1):
        sd = std.iloc[i]
        if sd == sd and sd > 0 and r.iloc[i] == r.iloc[i] and abs(r.iloc[i]) / sd >= k:
            raw.append({"i": i, "kind": "day", "change": float(r.iloc[i]), "ratio": float(abs(r.iloc[i]) / sd)})
        sd5 = std5.iloc[i]
        if i - 4 >= first and sd5 == sd5 and sd5 > 0 and c5.iloc[i] == c5.iloc[i]:
            z5 = abs(c5.iloc[i]) / (sd5 * math.sqrt(5))
            if z5 >= k:
                raw.append({"i": i, "kind": "5d", "change": float(c5.iloc[i]), "ratio": float(z5), "start_i": i - 4})

    picked: list[dict] = []                              # 배수 큰 것부터, 5거래일 안에 이미 고른 게 있으면 버림
    for c in sorted(raw, key=lambda c: (-c["ratio"], c["i"])):
        if all(abs(c["i"] - p["i"]) > gap for p in picked):
            picked.append({**c, "extreme": []})

    win = s.iloc[first:]
    extremes = []
    for kind, i in (("high", first + int(win.values.argmax())), ("low", first + int(win.values.argmin()))):
        # 창 첫머리(1년 전 날짜가 밀려나며 날마다 바뀜)와 아직 굳지 않은 최근 최고·최저는 뺀다
        if i - first < gap or last - i < gap:
            continue
        near = [p for p in picked if abs(p["i"] - i) <= gap]
        if near:
            max(near, key=lambda p: p["ratio"])["extreme"].append(kind)
        else:
            extremes.append({"i": i, "kind": kind, "change": float(r.iloc[i]) if r.iloc[i] == r.iloc[i] else None,
                             "ratio": None, "extreme": [kind]})

    # 최고·최저일(따로 남은 것이든 급변일에 합쳐진 것이든)은 늘 남기고 먼저 보인다
    marked = extremes + sorted((p for p in picked if p["extreme"]), key=lambda c: -c["ratio"])
    moves = sorted((p for p in picked if not p["extreme"]), key=lambda c: -c["ratio"])[:max(keep - len(marked), 0)]
    shown = {id(c) for c in (marked + moves)[:show]}
    out = []
    for c in sorted(marked + moves, key=lambda c: -c["i"]):
        i = c["i"]
        v = float(s.iloc[i])
        d = {"date": idx[i].strftime("%Y-%m-%d"), "kind": c["kind"], "change": _r(c["change"]), "ratio": _r(c["ratio"], 1),
             "value": _r(v, 4), "extreme": c["extreme"],
             "after1w": _r((s.iloc[i + 5] / v - 1) * 100) if i + 5 <= last and v else None,
             "after4w": _r((s.iloc[i + 20] / v - 1) * 100) if i + 20 <= last and v else None,
             "show": id(c) in shown}
        if c["kind"] == "5d":
            d["start"] = idx[c["start_i"]].strftime("%Y-%m-%d")
        out.append(d)
    return out


def counts(series: dict[str, pd.Series], ks: tuple[float, ...] = (2.0, 2.5, 3.0)) -> dict[str, dict[float, int]]:
    """지표별 1년 후보 개수(배수 기준별, 저장 상한 없이). 매일 상세 계산 로그에 남겨 2.5배가 지표당 5~8개를 내는지 본다.
    공개 지수의 개수만 — 날짜·값은 쓰지 않는다."""
    return {qid: {k: len(candidates(s, k=k, keep=999, show=999)) for k in ks} for qid, s in series.items()}


def count_line(c: dict[str, dict[float, int]]) -> str:
    ks = sorted({k for v in c.values() for k in v})
    head = "/".join(f"{k:g}배" for k in ks)
    return f"큰 변동일 후보(1년, {head}): " + ", ".join(f"{q} " + "/".join(str(v[k]) for k in ks) for q, v in c.items())
