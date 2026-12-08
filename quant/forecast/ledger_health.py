"""실시간 장부 빠진 날 점검 — index.json의 날짜 '있음'만 본다.

장부 네 개(ledger10·ledger_cand·ledger16·ledger18)의 index.json을 KRX 거래일 달력과
맞춰 빠진 날·영구히 빠진 날·자료 늦음을 날짜와 건수로만 알린다.
날 파일 안의 신호·보유·수익 값은 읽지도 출력하지도 않는다. 주문 코드 없음.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from quant.forecast import ledger10, ledger16, ledger18, ledger_cand

# 장부 이름 → (ROOT, START, MAX_CATCHUP, mode). 값은 장부 모듈 상수를 그대로 쓴다.
# mode 근거:
#  r10  'tail': ledger10.py todo_days 가 days[-MAX_CATCHUP:] (뒤쪽 30일)만 적어 오래된 빈 날은 건너뜀
#  cand 'head': ledger_cand.py todo_days 가 days[:MAX_CATCHUP] (앞쪽 30일)
#  r16·r18 'head': 앞에서부터 새로 30건을 적고 멈춘 뒤 다음 실행에서 이어 감
LEDGERS = {
    "r10": (ledger10.ROOT, ledger10.START, ledger10.MAX_CATCHUP, "tail"),
    "cand": (ledger_cand.ROOT, ledger_cand.START, ledger_cand.MAX_CATCHUP, "head"),
    "r16": (ledger16.ROOT, ledger16.START, ledger16.MAX_CATCHUP, "head"),
    "r18": (ledger18.ROOT, ledger18.START, ledger18.MAX_CATCHUP, "head"),
}

_SEVERITY = ["lost", "missing", "no_index", "stale"]


def _d(x) -> str:
    return pd.Timestamp(x).strftime("%Y-%m-%d")


def check_one(name, index, cal, today, *, catchup, start, mode, stale_weekdays=5) -> dict:
    cal = pd.DatetimeIndex(cal).normalize().sort_values().unique()
    start = pd.Timestamp(start).normalize()
    today = pd.Timestamp(today).normalize()
    data_last = cal.max() if len(cal) else None
    expected = cal[cal >= start] if len(cal) else cal
    exp_s = [_d(x) for x in expected]
    exp_set = set(exp_s)

    has_index = isinstance(index, dict) and isinstance(index.get("days"), list)
    days = sorted(str(x) for x in index["days"]) if has_index else []
    day_set = set(days)

    res = {
        "ledger": name,
        "start": _d(start),
        "mode": mode,
        "recorded": len(day_set & exp_set),
        "expected": len(exp_s),
        "last_recorded": days[-1] if days else None,
        "data_last": _d(data_last) if data_last is not None else None,
        "missing": [],
        "lost": [],
        "extra": sorted(day_set - {_d(x) for x in cal}),
        "stale": False,
        "status": "ok",
    }
    if isinstance(index, dict) and index.get("start") is not None:
        if str(index["start"])[:10] != _d(start):
            res["start_mismatch"] = True

    if data_last is not None:
        nwd = int(np.busday_count((data_last + pd.Timedelta(days=1)).date(),
                                  (today + pd.Timedelta(days=1)).date()))
        res["stale"] = nwd > stale_weekdays

    problems = []
    if exp_s and not has_index:
        problems.append("no_index")
    elif exp_s:
        last = res["last_recorded"]
        recent = {_d(x) for x in cal[-catchup:]} if catchup > 0 else set()
        lost, missing = [], []
        for d in exp_s:
            if d in day_set:
                continue
            if last is not None and d < last:
                lost.append(d)
            elif mode == "tail" and d not in recent:
                lost.append(d)
            else:
                missing.append(d)
        res["lost"], res["missing"] = lost, missing
        if lost:
            problems.append("lost")
        if missing:
            problems.append("missing")
    if res["stale"]:
        problems.append("stale")
    for s in _SEVERITY:
        if s in problems:
            res["status"] = s
            break
    return res


def _fmt(days: list[str], limit: int = 10) -> str:
    if not days:
        return "-"
    s = ",".join(days[:limit])
    return s + (f" 외 {len(days) - limit}일" if len(days) > limit else "")


def summarize(results) -> list[str]:
    out = []
    for r in results:
        line = (
            f"{r['ledger']} {r['status']} 기록 {r['recorded']}/{r['expected']}건"
            f" 마지막 기록 {r['last_recorded'] or '-'} 자료 끝 {r['data_last'] or '-'}"
            f" 빠진 날 {_fmt(r['missing'])} 영구 결손 {_fmt(r['lost'])}"
        )
        if r.get("start_mismatch"):
            line += " 시작일 불일치"
        if r.get("extra"):
            line += f" 달력 밖 {len(r['extra'])}일"
        out.append(line)
    return out
