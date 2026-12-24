"""지표 화면 '주요 사건' — 아침 브리프의 `events` 부분 입력 만들기·출력 검사(순수 함수).

후보 날짜는 숫자로 고른다(quant/events.py → item_detail Q:<지표>.events). 여기서는
① 아직 설명이 없는 후보만 골라 AI 입력을 만들고(build_input),
② AI가 쓴 설명을 검사해 market_events 줄로 바꾼다(check_events).
같은 묶음(미국 증시·한국 증시·환율·구리·미국 금리와 달러·유가)에서 7일 안의 후보는 사건 하나로 찾는다.
이 기록은 화면 설명용이다. 백테스트·신호 입력으로 쓰지 않는다.
"""
from __future__ import annotations

import json
import re
from datetime import date, timedelta
from typing import Any

from ..events import GROUP_NAME, is_stock
from . import when as W
from .core import KR_SOURCES, BriefError, _list, _s, _url, cluster_news

NEAR = 7          # 같은 묶음에서 이 일수 안의 후보·기록은 같은 사건
RETRY_AFTER = 7   # 이유를 못 찾은 사건은 7일 뒤 한 번 더 찾는다
MAX_TRIES = 2
CAP = 15          # 하루에 찾는 사건 수(처음 며칠은 밀린 1년치를 나눠 찾는다)
NEWS_PER = 10     # 사건 하나에 주는 기사 묶음 수
BEFORE, AFTER = 3, 2   # 찾는 기간: 첫 후보 3일 전 ~ 마지막 후보 2일 뒤(브리프 날짜를 넘지 않음)
WHERE = {"us": ("미국",), "kr": ("한국",), "fx": ("한국", "미국"), "copper": ("미국", "한국"),
         "usrate": ("미국",), "oil": ("미국", "한국")}   # 묶음마다 볼 기사(GROUP_NAME과 같은 키 — tests/test_events.py가 확인)
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def where(grp: str) -> tuple[str, ...]:
    """사건 묶음 → 기사를 볼 지역. 즐겨찾기 종목은 한국 종목이면 한국, 미국 종목은 미국, 나라별 ETF(W:)는 둘 다."""
    if is_stock(grp):
        m = grp.split(":", 1)[0]
        return ("한국",) if m == "KR" else ("미국", "한국") if m == "W" else ("미국",)
    return WHERE[grp]


def _d(v) -> date:
    return v if isinstance(v, date) else date.fromisoformat(str(v)[:10])


def _covered(rows: list[dict], d: date, day: date) -> dict | None:
    """d 근처(7일)의 기존 기록. 찾았거나, 못 찾았지만 다시 찾을 때가 아니면 '덮였다'."""
    near = [r for r in rows if abs((_d(r["date"]) - d).days) <= NEAR]
    return min(near, key=lambda r: abs((_d(r["date"]) - d).days)) if near else None


def _due(row: dict, day: date) -> bool:
    return (row["status"] == "none" and (row.get("tries") or 0) < MAX_TRIES
            and row.get("last_try") is not None and _d(row["last_try"]) <= day - timedelta(days=RETRY_AFTER))


def _short(row: dict, e: dict, day: date) -> bool:
    """몇 주 급변(end 있음)인데 근처 기존 기록이 그 끝까지 기사를 찾아보지 않았다 — 하루짜리 설명이 몇 주 흐름의
    이유로 붙지 않게 끝까지 다시 찾는다(같은 줄을 고쳐 쓴다. 찾아본 기간은 저장 때 넓어져 한 번만 다시 묻는다)."""
    if not e.get("end"):
        return False
    need = min(_d(e["end"]), day)
    return row.get("win_to") is None or _d(row["win_to"]) < need


def _group(cands: list[dict]) -> list[tuple[date, dict | None, list[dict]]]:
    """같은 묶음 후보를 사건으로 묶는다. 대표 날짜(다시 찾는 기록의 날짜, 없으면 배수 큰 날)에서 7일 안의 후보만
    한 사건이 된다 — 이어지는 사슬로 묶으면 대표에서 7일 넘게 떨어진 후보가 생겨, 화면(±7일로 맞춤)에서
    설명을 못 붙이고 다음 날 또 묻게 된다."""
    rest, out = list(cands), []
    while rest:
        retried = [c for c in rest if c["_retry"] is not None]
        if retried:
            retry = retried[0]["_retry"]
            key = _d(retry["date"])
        else:
            retry = None
            key = _d(max(rest, key=lambda c: (c.get("ratio") or 0, c["date"]))["date"])
        g = [c for c in rest if abs((_d(c["date"]) - key).days) <= NEAR and (c["_retry"] is None or c["_retry"] is retry)]
        if not g:                     # 다시 찾는 기록에서 7일 밖으로 밀린 후보(있을 수 없지만 무한 반복 방지)
            g = [retried[0]]
        rest = [c for c in rest if all(c is not m for m in g)]
        out.append((key, retry, sorted(g, key=lambda c: c["date"])))
    return out


def pending(details: dict[str, dict], existing: list[dict], day, names: dict[str, str] | None = None,
            cap: int | None = CAP) -> list[dict]:
    """설명이 필요한 사건 묶음(최근 날짜 먼저, 최대 cap개 — None이면 밀린 것 전부, 관리자 화면의 남은 수에 쓴다).
    details: {지표 id: {"events": [...], "group": "us"}}, existing: market_events 줄(date, grp, status, tries, last_try)."""
    day = _d(day)
    names = names or {}
    by_grp: dict[str, list[dict]] = {}
    for r in existing:
        by_grp.setdefault(r["grp"], []).append(r)
    todo: dict[str, list[dict]] = {}
    for qid, det in details.items():
        grp = (det or {}).get("group")
        if grp not in GROUP_NAME and not is_stock(grp):
            continue
        for e in det.get("events") or []:
            d = _d(e["date"])
            if not e.get("show") or d >= day or d < day - timedelta(days=365):
                continue          # 오늘 것은 내일(그날 '오늘 왜'가 저장된 뒤) 찾는다
            row = _covered(by_grp.get(grp, []), d, day)
            if row is not None and not _due(row, day) and not _short(row, e, day):
                continue
            todo.setdefault(grp, []).append({**e, "id": qid, "name": names.get(qid, qid), "_retry": row})
    out = []
    for grp, cands in todo.items():
        for key, retry, g in _group(cands):
            first = min(_d(c.get("start") or c["date"]) for c in g)
            last = max(_d(c.get("end") or c["date"]) for c in g)   # 몇 주 급변은 끝난 날까지
            ind = [{k: c.get(k) for k in ("id", "name", "date", "kind", "change", "ratio", "value", "start", "end", "extreme", "diff") if c.get(k) is not None}
                   for c in g]
            out.append({"date": key.isoformat(), "group": grp, "groupName": GROUP_NAME.get(grp) or names.get(grp, grp),
                        "retry": retry is not None,
                        "window": {"from": (first - timedelta(days=BEFORE)).isoformat(), "to": min(last + timedelta(days=AFTER), day).isoformat()},
                        "indicators": ind})
    out.sort(key=lambda e: e["date"], reverse=True)
    out.sort(key=lambda e: is_stock(e["group"]))   # 시장 지표 묶음 먼저(사용자 확정), 같은 쪽 안에서는 최근 날짜 먼저
    return out if cap is None else out[:cap]


def status(every: list[dict], todo: list[dict]) -> dict:
    """관리자 화면 '사건 찾기 현황': 오늘 찾으라고 넘긴 수, 한도(CAP) 때문에 내일 이후로 밀린 수, 묶음별 남은 수."""
    by: dict[str, int] = {}
    for e in every:
        by[e["group"]] = by.get(e["group"], 0) + 1
    return {"asked": len(todo), "backlog": len(every) - len(todo), "cap": CAP, "byGroup": dict(sorted(by.items()))}


HINT_AFTER = 14     # 사건 날짜 뒤 이 일수까지의 요약 줄도 읽는다(며칠 늦게 들어오는 지표의 그날 이유가 뒤 줄에 있다)
OLD_SHAPE_IDS = ("spx", "ndx")      # 글 날짜(quoteDates)가 없던 옛 줄에서 그 줄 날짜의 이유로 믿는 지표(미국 시세 기준일 그대로 쓰던 것)


def _loose(v: Any) -> Any:
    """DB에서 온 JSON 칸: 글자면 JSON으로 읽어 보고(못 읽으면 None), 그 밖은 그대로."""
    if isinstance(v, str):
        try:
            return json.loads(v)
        except ValueError:
            return None
    return v


def quote_hints(rows: list, dates: set[str]) -> dict[str, dict]:
    """요약 줄(날짜, quoteWhy, quoteDates) → {날짜: {지표 id: 이유}}(dates에 든 날짜만). 줄 날짜가 아니라 이유의 날짜로 모은다:
    이유의 날짜 = quoteDates[id] — 그 이유의 근거(evidence) 가운데 date가 있는 것이 하나라도 있을 때만 믿는다(새 검사를 통과한 새 모양.
    옛 검사는 내용과 상관없이 입력 날짜를 찍었다). 아니거나 quoteDates에 없으면 옛 줄 취급: spx·ndx만 그 줄 날짜로 치고 나머지는 버린다.
    이유의 날짜 다음 날부터 그 줄 다음 날까지의 날짜를 말하는 이유(line·text)는 버린다. 같은 (날짜, 지표)가 여럿이면 뒤 줄의 것(rows는 날짜순)."""
    out: dict[str, dict] = {}
    for row in rows if isinstance(rows, (list, tuple)) else []:
        try:
            line_day, why, written = W.kst_day(row[0]), _loose(row[1]), _loose(row[2])
        except (IndexError, TypeError):
            continue
        if line_day is None or not isinstance(why, dict):
            continue
        written = written if isinstance(written, dict) else {}
        for qid, r in why.items():
            if not isinstance(r, dict):
                continue
            ev = r.get("evidence")
            dated = isinstance(ev, list) and any(isinstance(e, dict) and e.get("date") for e in ev)
            d = W.ymd(written.get(qid)) if dated else None
            if d is None:       # 믿을 수 없거나 quoteDates에 없으면 옛 줄 취급
                d = line_day if qid in OLD_SHAPE_IDS else None
            if d is None or str(d) not in dates:
                continue
            if any(W.later_day(r.get(k), d, line_day + timedelta(days=1)) for k in ("line", "text")):
                continue
            out.setdefault(str(d), {})[qid] = r
    return out


def build_input(day, events: list[dict], hints: dict[str, dict], news_rows: list[dict]) -> dict:
    """events(pending 결과)에 그날 '오늘 왜'(hints: {날짜: quoteWhy})와 기간 안 기사 묶음을 붙인다."""
    for e in events:
        qids = {i["id"] for i in e["indicators"]}
        dates = {i["date"] for i in e["indicators"]} | {e["date"]}
        e["hints"] = {f"{d}:{q}": w for d in sorted(dates) for q, w in (hints.get(d) or {}).items() if q in qids}
        lo, hi = e["window"]["from"], e["window"]["to"]
        rows = [r for r in news_rows if lo <= str(r["published_at"])[:10] <= hi
                and ("한국" if r.get("source") in KR_SOURCES else "미국") in where(e["group"])]
        if is_stock(e["group"]):   # 종목은 제목에 이름이나 코드가 나온 기사만(없으면 AI가 직접 찾는다)
            code = e["group"].split(":", 1)[1]
            keys = [k for k in (e.get("groupName"), code) if k and len(k) >= 2]
            rows = [r for r in rows if any(k.lower() in str(r.get("title") or "").lower() for k in keys)]
        e["news"] = [{k: c[k] for k in ("outlets", "titles", "articles")} for c in cluster_news(rows)[:NEWS_PER]]
    return {"date": str(day), "events": events}


def _source(x: Any, lo: str, hi: str) -> dict:
    if not isinstance(x, dict):
        raise BriefError("근거 기사 형식 틀림")
    d = str(x.get("date") or "")[:10]
    if not _DAY.match(d) or not lo <= d <= hi:
        raise BriefError(f"근거 기사 날짜가 찾는 기간 밖({d or '없음'})")
    url = _url(x.get("url"))
    if not url:
        raise BriefError("근거 기사 주소 없음")
    return {"outlet": _s(x.get("outlet"), "outlet", 40), "date": d, "title": _s(x.get("title"), "source.title", 140), "url": url}


def _label(grp) -> str:
    """공개 로그용 묶음 이름. 즐겨찾기 종목은 누가 무엇을 담았는지 드러나지 않게 종목을 적지 않는다."""
    return "즐겨찾기 종목" if is_stock(grp) else str(grp)


def check_events(out: dict, inp: dict) -> tuple[list[dict], list[str]]:
    """AI 출력 → market_events 줄. 입력에 없는 사건은 버린다. 근거 기사(기간 안·주소 있음)가 하나도 없으면 '못 찾음'으로 저장한다
    (매일 같은 날짜를 다시 묻지 않게). 형식이 틀린 사건은 저장하지 않는다(다음 날 다시 묻는다). 반환: (줄, 버린 이유)."""
    want = {(e["date"], e["group"]): e for e in inp.get("events") or []}
    rows, notes, seen = [], [], set()
    listed = out.get("events") if isinstance(out, dict) else None
    for x in listed if isinstance(listed, list) else []:
        if not isinstance(x, dict) or not isinstance(x.get("group"), str):
            continue
        key = (str(x.get("date") or "")[:10], x.get("group"))
        e = want.get(key)
        if e is None or key in seen:
            continue
        seen.add(key)
        base = {"date": key[0], "grp": key[1], "qids": sorted({i["id"] for i in e["indicators"]}),
                "win_from": e["window"]["from"], "win_to": e["window"]["to"]}
        try:
            if x.get("status") == "none":
                rows.append({**base, "status": "none", "title": None, "what": None, "why": None, "sources": []})
                continue
            if x.get("status") != "found":
                raise BriefError("status는 found 또는 none")
            src, bad = [], []
            for s in _list(x.get("sources"), "sources")[:3]:   # 목록이 아니면 '못 찾음'이 아니라 형식 오류(다음 날 다시 묻는다)
                try:
                    src.append(_source(s, e["window"]["from"], e["window"]["to"]))
                except BriefError as err:
                    bad.append(str(err))
            if not src:
                notes.append(f"{key[0]} {_label(key[1])}: 쓸 수 있는 근거 기사가 없어 '못 찾음'으로 저장" + (f"({bad[0]})" if bad else ""))
                rows.append({**base, "status": "none", "title": None, "what": None, "why": None, "sources": []})
                continue
            rows.append({**base, "status": "found", "title": _s(x.get("title"), "title", 40), "what": _s(x.get("what"), "what", 300),
                         "why": _s(x.get("why"), "why", 300), "sources": src})
        except BriefError as err:
            notes.append(f"{key[0]} {_label(key[1])}: {err}")
    return rows, notes
