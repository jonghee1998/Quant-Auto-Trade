"""지표 화면 '주요 사건' 후보 날짜 — 숫자로만 고른다(AI 없음).

매일 상세 계산(quant/detail.py)이 지표마다 최근 1년에서 크게 움직인 날을 골라 item_detail에 넣고,
아침 브리프의 `events` 부분(docs/brief/events.md)이 아직 설명이 없는 날짜만 찾아 market_events에 저장한다.
설계: 지표 탭 주요 사건 보기 설계안(2026-12-13, 사용자 확정 — 평소의 2.5배, 1년 지난 사건은 화면에서만 숨김).

후보 세 가지('평소' = 그날을 뺀 직전 60거래일 하루 변동률의 표준편차, 화면의 '평소 대비'와 같은 기준):
- day  하루 급변: |그날 변동률| ÷ 평소 ≥ 2.5
- 5d   며칠 급변: |5거래일 누적 변동률| ÷ (창 시작 전 평소 × √5) ≥ 2.5
- slide 몇 주 급변: 20거래일 창의 누적 변동률 ÷ (창 시작 전 평소 × √20) ≥ 2.5일 때, 창 안의 꼭대기(하락)·바닥(상승)부터
        끝까지를 한 사건으로 본다(10거래일 이상만 — 더 짧으면 5d가 잡는다). 날짜는 시작일, end는 끝난 날
        (끝난 뒤 5거래일 동안 더 이어지지 않을 때만 — 끝이 날마다 바뀌지 않게. 이어지면 끝을 늦추고, 늘린 흐름 전체가
        평소의 2.5배 아래로 묽어지는 데서 멈춘다).
        하루하루는 평소의 1~2배라 day·5d로는 시작이 안 잡히는 '몇 주에 걸친 급락'용(2026-12-13 구리 10월 말~11월 사례).
        day·5d와는 서로 지우지 않는다(급락 시작과 가장 크게 빠진 날을 둘 다 보인다).
- high·low  1년 최고·최저일(그 뒤 5거래일 동안 새 최고·최저가 없을 때만 — 날마다 날짜가 바뀌어 다시 찾지 않게)
5거래일 안에 후보가 여럿이면 배수가 가장 큰 하루만 남기고, 최고·최저일이 그 안에 있으면 그 후보에 합친다.
저장은 지표당 최대 8개, 화면 표시는 최대 5개(최고·최저일 먼저, 나머지는 배수 큰 순).
"""
from __future__ import annotations

import math
import re

import pandas as pd

K = 2.5          # 평소의 몇 배부터 '크게'인가(사용자 확정)
LOOKBACK = 60    # 평소 = 직전 60거래일(quant/market.move_z와 같음)
GAP = 5          # 이 거래일 수 안의 후보는 사건 하나로 묶는다
KEEP = 8         # 지표당 저장 개수
SHOW = 5         # 화면에 보이는 개수
SLIDE = 20       # 몇 주 급변을 보는 창(거래일)
SLIDE_MIN = 10   # 시작~끝이 이보다 짧으면 몇 주 급변으로 보지 않는다
DAYS = 365       # 차트와 같은 1년

# 같은 날 같은 묶음은 사건 하나로 찾는다(미국 증시·한국 증시·환율·구리·미국 금리와 달러·유가).
# 같이 움직이는 지표를 한 묶음에 넣으면 같은 날 사건을 한 번만 찾아 하루 찾기 한도(brief/events.CAP)를 덜 쓴다.
GROUP = {"spx": "us", "ndx": "us", "vix": "us", "korea": "kr", "kosdaq": "kr", "vkospi": "kr", "usdkrw": "fx", "copper": "copper",
         "dollar": "usrate", "us10y": "usrate", "wti": "oil"}
GROUP_NAME = {"us": "미국 증시", "kr": "한국 증시", "fx": "원/달러 환율", "copper": "구리", "usrate": "미국 금리·달러", "oil": "국제 유가"}
# 즐겨찾기한 종목(누구든 ★한 화면 목록 종목)은 종목마다 한 묶음 — 묶음 이름이 곧 즐겨찾기 항목('US:AAPL'·'KR:005930'·'W:EWJ').
# 상세 계산이 다음 날 후보를 고르고, 아침 브리프가 시장 지표 묶음을 먼저 찾은 뒤 남는 한도로 찾는다(brief/events.pending).
STOCK_GROUP = re.compile(r"^(US|KR|W):[A-Za-z0-9._^-]{1,24}$")


def is_stock(grp: str | None) -> bool:
    return bool(grp) and bool(STOCK_GROUP.match(grp))


def load_favorites(conn) -> set[str] | None:
    """누구든 즐겨찾기한 종목(지표 Q: 제외). 표가 없으면(로그인 전 DB) 빈 집합, 그 밖에 못 읽으면 None(모름 — 없음으로 치지 않는다)."""
    try:
        with conn.cursor() as cur:
            cur.execute("select distinct item from favorites where item !~ '^Q:'")
            return {r[0] for r in cur.fetchall() if is_stock(r[0])}
    except Exception as e:  # noqa: BLE001
        no_table = type(e).__name__ == "UndefinedTable"
    try:
        conn.rollback()
    except Exception:  # noqa: BLE001 — 끊긴 연결에서는 되돌리기도 예외. 끊겼는지는 부른 쪽이 본다
        pass
    return set() if no_table else None


# 금리처럼 '몇 % 올랐다'가 어색한 지표는 변동률 대신 차이(%p)로 본다 — change·after1w·after4w가 %p
DIFF = {"us10y"}


def _r(x, nd: int = 2) -> float | None:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return round(v, nd) if math.isfinite(v) else None


def candidates(s: pd.Series, days: int = DAYS, k: float = K, lookback: int = LOOKBACK, gap: int = GAP,
               keep: int = KEEP, show: int = SHOW, diff: bool = False) -> list[dict]:
    """최근 days일의 큰 변동일 후보(날짜 내림차순). 그날까지 있는 값만 쓴다 — 마지막 날짜 뒤의 날짜는 나오지 않는다.
    각 후보: date, kind(day·5d·high·low), change(그날 또는 5일 누적 %), ratio(평소 대비 배수, 최고·최저는 None),
    value(그날 값), start(5d만 — 누적 시작 거래일), extreme(합쳐진 최고·최저 표시), after1w·after4w(5·20거래일 뒤 %), show.
    diff=True(금리 등): 변동률 대신 값의 차이로 계산한다 — change·after1w·after4w가 %p, 결과마다 diff: True."""
    s = pd.to_numeric(s, errors="coerce").dropna().sort_index()
    s = s[~s.index.duplicated(keep="last")]
    if len(s) < lookback + gap + 1:
        return []
    idx = s.index
    ch = _chg(diff)
    r = s.diff() if diff else s.pct_change(fill_method=None) * 100
    std = r.rolling(lookback).std().shift(1)            # 그날을 뺀 직전 60거래일
    c5 = (s - s.shift(5)) if diff else (s / s.shift(5) - 1) * 100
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
    picked += _slides(s, std, first, k, diff=diff)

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
             "after1w": _r(ch(s.iloc[i + 5], v)) if i + 5 <= last else None,
             "after4w": _r(ch(s.iloc[i + 20], v)) if i + 20 <= last else None,
             "show": id(c) in shown}
        if diff:
            d["diff"] = True
        if c["kind"] == "5d":
            d["start"] = idx[c["start_i"]].strftime("%Y-%m-%d")
        if c["kind"] == "slide":                         # 그 뒤 흐름은 끝난 날부터
            e = c["end_i"]
            ve = float(s.iloc[e])
            d.update({"end": idx[e].strftime("%Y-%m-%d"), "value": _r(ve, 4),
                      "after1w": _r(ch(s.iloc[e + 5], ve)) if e + 5 <= last else None,
                      "after4w": _r(ch(s.iloc[e + 20], ve)) if e + 20 <= last else None})
        out.append(d)
    return out


def _chg(diff: bool):
    """b에서 a까지의 움직임: 변동률(%) 또는 차이(%p). 변동률인데 기준이 0이면 None."""
    if diff:
        return lambda a, b: float(a) - float(b)
    return lambda a, b: (float(a) / float(b) - 1) * 100 if float(b) else None


def _slides(s: pd.Series, std: pd.Series, first: int, k: float, n: int = SLIDE, min_len: int = SLIDE_MIN,
            diff: bool = False) -> list[dict]:
    """몇 주 급변: 20거래일 누적이 평소×√20의 k배 이상인 창을 같은 방향끼리 이어 붙여 한 흐름으로 보고,
    그 안의 꼭대기(하락)·바닥(상승)부터 끝까지를 한 사건으로 잡는다. 가장 가파른 짧은 구간만 고르면
    급락이 시작된 날이 빠지므로(구리 10.28→11.25 사례) 이어진 흐름 전체를 본다."""
    last = len(s) - 1
    ch = _chg(diff)
    spans: list[list] = []                               # [시작, 끝, 하락 여부]
    for i in range(max(first, n), last + 1):
        sd, v0 = std.iloc[i - n], float(s.iloc[i - n])
        m = ch(s.iloc[i], v0)
        if not (sd == sd and sd > 0 and m is not None):
            continue
        if abs(m) / (sd * math.sqrt(n)) < k:
            continue
        down = bool(s.iloc[i] < v0)
        if spans and spans[-1][2] == down and i - n <= spans[-1][1]:
            spans[-1][1] = i
        else:
            spans.append([max(i - n, first), i, down])
    out: list[dict] = []
    for lo, hi, down in spans:
        seg = s.iloc[lo:hi + 1].values
        a = lo + int(seg.argmax() if down else seg.argmin())               # 하락이면 흐름 안 꼭대기부터
        tail = s.iloc[a:hi + 1].values
        b = a + int(tail.argmin() if down else tail.argmax())             # 그 뒤 바닥(상승이면 꼭대기)까지
        sa = std.iloc[a]
        if b - a < min_len or not (sa == sa and sa > 0):
            continue
        z = _zr(s, a, b, sa, diff)
        if z < k:
            continue
        while True:                                       # 창 기준이 끊긴 뒤에도 5거래일 안에 더 내려가면(오르면) 끝을 늦춘다.
            nxt = s.iloc[b + 1:b + GAP + 1].values        # 늘린 흐름 전체가 평소의 k배 아래로 묽어지면 거기서 멈춘다
            if not len(nxt):                              # (아주 느린 꼬리가 끝없이 붙지 않게 — 그 뒤는 다른 흐름)
                break
            j = b + 1 + int(nxt.argmin() if down else nxt.argmax())
            further = (s.iloc[j] < s.iloc[b]) if down else (s.iloc[j] > s.iloc[b])
            if not further or _zr(s, a, j, sa, diff) < k:
                break
            b, z = j, _zr(s, a, j, sa, diff)
        if last - b < GAP:                                # 아직 끝나지 않은 흐름은 끝난 뒤에(끝이 날마다 바뀌지 않게)
            continue
        mv = ch(s.iloc[b], s.iloc[a])
        if mv is not None and all(_apart(a, b, down, p) for p in out):
            out.append({"i": a, "end_i": b, "kind": "slide", "change": mv, "ratio": z, "extreme": [], "down": down})
    for p in out:
        del p["down"]
    return out


def _apart(a: int, b: int, down: bool, p: dict) -> bool:
    """겹치지 않는가. 급락 바닥에서 바로 급반등하면 두 흐름이 바닥 하루를 함께 쓴다 — 방향이 다르면 그 하루는 겹친 것으로 안 본다."""
    if down != p["down"]:
        return b <= p["i"] or a >= p["end_i"]
    return b < p["i"] or a > p["end_i"]


def _zr(s: pd.Series, a: int, b: int, sa: float, diff: bool = False) -> float:
    """a→b 누적 변동(률 또는 차이)이 평소(a 시점) × √기간의 몇 배인가."""
    m = _chg(diff)(s.iloc[b], s.iloc[a])
    return 0.0 if m is None else abs(m) / (sa * math.sqrt(max(b - a, 1)))


def counts(series: dict[str, pd.Series], ks: tuple[float, ...] = (2.0, 2.5, 3.0)) -> dict[str, dict[float, int]]:
    """지표별 1년 후보 개수(배수 기준별, 저장 상한 없이). 매일 상세 계산 로그에 남겨 2.5배가 지표당 5~8개를 내는지 본다.
    공개 지수의 개수만 — 날짜·값은 쓰지 않는다."""
    return {qid: {k: len(candidates(s, k=k, keep=999, show=999, diff=qid in DIFF)) for k in ks} for qid, s in series.items()}


def count_line(c: dict[str, dict[float, int]]) -> str:
    ks = sorted({k for v in c.values() for k in v})
    head = "/".join(f"{k:g}배" for k in ks)
    return f"큰 변동일 후보(1년, {head}): " + ", ".join(f"{q} " + "/".join(str(v[k]) for k in ks) for q, v in c.items())
