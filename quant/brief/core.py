"""입력 만들기·출력 검사(순수 함수, 테스트 대상)."""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta
from typing import Any

from ..snapshot import _home_ok
from . import when as W

PARTS = ("main", "why-kr-stock", "why-kr-etf", "why-us")
CATS = ("금리·연준", "미국 증시", "한국 증시", "기업·실적", "유가·환율", "기타")
EVIDENCE = ("공시", "뉴스", "실적", "업종", "가격", "기타")
TOP_N = 15
KR_SOURCES = {"naver", "google_news"}
_TOK = re.compile(r"[\w&]+", re.UNICODE)


_HANGUL = re.compile(r"[가-힣]")


def _tokens(title: str) -> set[str]:
    """영어는 단어, 한국어는 글자 2개씩(조사 '코스피가/코스피는' 차이에 흔들리지 않게)."""
    if _HANGUL.search(title):
        s = re.sub(r"[^\w]", "", title.lower())
        return {s[i:i + 2] for i in range(len(s) - 1)}
    return {t for t in _TOK.findall(title.lower()) if len(t) >= 2}


def _id(s: str) -> str:
    return hashlib.sha1(s.encode()).hexdigest()[:10]


def cluster_news(rows: list[dict], jaccard: float = 0.35) -> list[dict]:
    """같은 사건을 다룬 기사를 묶고 '핫한 순'(보도 언론사 수 → 최신)으로 정렬.
    rows: title, url, publisher, source, published_at(ISO 또는 datetime)."""
    rows = sorted((r for r in rows if r.get("title") and _home_ok(r)),
                  key=lambda r: str(r["published_at"]), reverse=True)
    clusters: list[dict] = []
    for r in rows:
        tok = _tokens(r["title"])
        if not tok:
            continue
        where = "한국" if r.get("source") in KR_SOURCES else "미국"
        best, best_j = None, jaccard
        for c in clusters:
            if c["where"] != where:
                continue
            inter = len(tok & c["_tok"])
            j = inter / len(tok | c["_tok"]) if inter else 0.0
            if j >= best_j:
                best, best_j = c, j
        if best is None:
            best = {"id": _id(r["url"]), "where": where, "_tok": tok, "titles": [], "articles": [], "publishers": set(),
                    "latest": str(r["published_at"])}
            clusters.append(best)
        pub = (r.get("publisher") or r.get("source") or "").strip()
        if pub and pub in best["publishers"]:
            continue
        best["publishers"].add(pub)
        if len(best["titles"]) < 3:
            best["titles"].append(r["title"])
        if len(best["articles"]) < 6:
            best["articles"].append({"name": pub or "?", "url": r["url"], "at": str(r["published_at"])})
    out = []
    for c in clusters:
        out.append({"id": c["id"], "where": c["where"], "outlets": len(c["publishers"]), "latest": c["latest"],
                    "titles": c["titles"], "articles": c["articles"]})
    out.sort(key=lambda c: (c["outlets"], c["latest"]), reverse=True)
    return out


def trend_targets(universe: list[dict], bench: dict, n: int = TOP_N) -> dict[str, list[dict]]:
    """트렌드 목록(시장·종류·기간·강/약 TOP n)에 오르는 종목. 부분(PARTS)별로 나눈다."""
    groups: dict[tuple, list[dict]] = {}
    for u in universe:
        groups.setdefault((u["market"], u["kind"]), []).append(u)
    picked: dict[str, dict] = {}
    for (market, kind), items in groups.items():
        for p, label in enumerate(("1개월", "3개월", "6개월")):
            have = [u for u in items if u["r"][p] is not None]
            ranked = sorted(have, key=lambda u: u["r"][p], reverse=True)
            for side, lst in (("강한", ranked[:n]), ("약한", ranked[::-1][:n])):
                for rank, u in enumerate(lst, 1):
                    key = f"{u['market']}:{u['code']}"
                    e = picked.setdefault(key, {"key": key, "code": u["code"], "name": u["name"], "market": u["market"],
                                                "kind": u["kind"], "returns": dict(zip(("1개월", "3개월", "6개월"), u["r"])),
                                                "benchmark": dict(zip(("1개월", "3개월", "6개월"), bench.get(u["market"], [None] * 3))),
                                                "lists": []})
                    e["lists"].append(f"{label} {side} {rank}위")
    parts: dict[str, list[dict]] = {"why-kr-stock": [], "why-kr-etf": [], "why-us": []}
    for e in picked.values():
        part = "why-kr-stock" if (e["market"], e["kind"]) == ("KR", "주식") else "why-kr-etf" if e["market"] == "KR" else "why-us"
        parts[part].append(e)
    return parts


CHUNK = 22   # 한 번에 맡기는 종목 수. 2026-11-27: 한국 주식 66개를 한 번에 맡기자 AI가 조사 없이 전부 "이유를 못 찾았어요"로 채웠다


def best_rank(e: dict) -> int:
    """목록 순위 중 가장 높은 것("3개월 강한 2위" → 2). 순위 높은 종목부터 조사하게 한다."""
    ranks = [int(m.group(1)) for x in e.get("lists", []) if (m := re.search(r"(\d+)위", x))]
    return min(ranks) if ranks else 99


def split_parts(parts: dict[str, list[dict]], size: int = CHUNK) -> dict[str, list[dict]]:
    """종목이 size보다 많은 부분은 순위 높은 순으로 나눠 why-kr-stock-1, -2 … 로(부분마다 AI 작업 하나)."""
    out: dict[str, list[dict]] = {}
    for name, items in parts.items():
        items = sorted(items, key=best_rank)
        if len(items) <= size:
            out[name] = items
            continue
        n = -(-len(items) // size)
        for i in range(n):
            out[f"{name}-{i + 1}"] = items[i::n]      # 조각마다 높은 순위가 고르게 들어가게
    return out


def match_news(name: str, rows: list[dict], day: str, limit: int = 6, days: int = 30) -> list[dict]:
    """종목 이름으로 찾은 기사 중 제목에 이름이 있고 최근 days일 안인 것(같은 제목은 한 번만), 최신순 limit개."""
    lo = (datetime.fromisoformat(day) - timedelta(days=days)).date().isoformat()
    seen, out = set(), []
    for r in sorted(rows, key=lambda r: str(r.get("published_at")), reverse=True):
        at, title = str(r.get("published_at"))[:10], r.get("title") or ""
        if name not in title or not (lo <= at <= day) or title in seen:
            continue
        seen.add(title)
        out.append({"title": title, "url": r.get("url"), "publisher": r.get("publisher"), "at": at})
        if len(out) >= limit:
            break
    return out


# ---------------------------------------------------------------- 출력 검사
class BriefError(ValueError):
    pass


def _s(v: Any, name: str, cap: int) -> str:
    if not isinstance(v, str) or not v.strip():
        raise BriefError(f"{name}: 글자가 비었거나 문자열이 아님")
    v = v.strip()
    if len(v) > cap:
        raise BriefError(f"{name}: {cap}자 초과({len(v)}자)")
    return v


def _url(v: Any) -> str | None:
    return v if isinstance(v, str) and re.match(r"^https?://\S+$", v) and len(v) <= 600 else None


def _obj(v: Any, name: str) -> dict:
    """객체여야 하는 칸. 오류 글에는 칸 이름만 적는다(AI가 쓴 글을 공개 로그에 옮기지 않는다)."""
    if not isinstance(v, dict):
        raise BriefError(f"{name}: 객체가 아님")
    return v


def _list(v: Any, name: str) -> list:
    """목록이어야 하는 칸. 없거나 null이면 빈 목록, 그 밖(글자·객체·숫자)은 형식 오류."""
    if v is None:
        return []
    if not isinstance(v, list):
        raise BriefError(f"{name}: 목록이 아님")
    return v


def _objs(v: Any, name: str, cap: int) -> list[dict]:
    """객체 목록에서 앞 cap개."""
    return [_obj(x, f"{name}[{i}]") for i, x in enumerate(_list(v, name)[:cap])]


def _obj_or_empty(v: Any, name: str) -> dict:
    return {} if v is None else _obj(v, name)


KR_QUOTES = ("korea", "kosdaq", "vkospi")     # QUOTE_DEFS에서 종류가 "kr"인 지표(테스트가 snapshot·lib/payload.ts와 같은지 본다)


def quote_dates(quotes: Any, ids=None) -> dict[str, str]:
    """quotes 목록에서 {지표 id: 값 날짜}. 객체이고 id가 글자이고 date가 비지 않은 글자인 것만. ids를 주면 그 안의 것만."""
    if not isinstance(quotes, list):
        return {}
    return {q["id"]: q["date"] for q in quotes if isinstance(q, dict) and isinstance(q.get("id"), str) and isinstance(q.get("date"), str)
            and q["date"] and (ids is None or q["id"] in ids)}


def kr_moved(payload: Any) -> dict[str, str]:
    """한국 지표 가운데 값 날짜가 글 날짜(ai.quoteDates)와 다른 것 {id: 값 날짜}. 글 날짜를 모르면 다른 것으로 본다(모름을 '맞음'으로 치지 않는다).
    값 날짜를 모르는 지표(옛 요약·값 없음)는 넣지 않는다. 앞·뒤 방향은 따지지 않는다."""
    if not isinstance(payload, dict):
        return {}
    ai = payload.get("ai")
    written = ai.get("quoteDates") if isinstance(ai, dict) else None
    written = written if isinstance(written, dict) else {}
    return {k: v for k, v in quote_dates(payload.get("quotes"), KR_QUOTES).items() if written.get(k) != v}


def moved(payload: Any) -> dict[str, str]:
    """모든 지표 가운데 값 날짜가 글 날짜(ai.quoteDates)와 다른 것 {id: 값 날짜}. 글 날짜를 모르면 다른 것으로 본다.
    한국 지표가 아닌데 change가 유한한 숫자가 아닌 것(새 값 대기)은 넣지 않는다(쓸 이유가 없어 매번 다시 묻게 된다)."""
    if not isinstance(payload, dict):
        return {}
    ai = payload.get("ai")
    written = ai.get("quoteDates") if isinstance(ai, dict) else None
    written = written if isinstance(written, dict) else {}
    quotes = payload.get("quotes")
    waiting = {q.get("id") for q in quotes if isinstance(q, dict) and W.move_of(q.get("change")) is None} if isinstance(quotes, list) else set()
    return {k: v for k, v in quote_dates(payload.get("quotes")).items() if written.get(k) != v and (k in KR_QUOTES or k not in waiting)}


def _check_today(t: Any, news_ids: set) -> dict:
    t = _obj_or_empty(t, "today")
    why_news = t.get("why_news") if isinstance(t.get("why_news"), list) else []
    today = {"what": _s(t.get("what"), "today.what", 160), "why": _s(t.get("why"), "today.why", 200),
             "why_news": [i for i in why_news if isinstance(i, str) and i in news_ids][:3],
             "next": [_next(x) for x in _objs(t.get("next"), "today.next", 3)]}
    if not today["next"]:
        raise BriefError("today.next: 최소 1개")
    return today


def check_kr(out: dict, inp: dict) -> dict:
    """한국 값만 바뀐 날(only: kr)의 출력 검사. today·market.kr·한국 지표 이유만 받고 news·market.us·미국 지표는 버린다."""
    out = _obj(out, "출력")
    saved = inp.get("savedNews")
    news_ids = {n["id"] for n in saved if isinstance(n, dict) and isinstance(n.get("id"), str)} if isinstance(saved, list) else set()
    today = _check_today(out.get("today"), news_ids)
    m = _obj_or_empty(out.get("market"), "market")
    allowed = set(KR_QUOTES) | _changed_ids(inp)
    quotes = inp.get("quotes")
    ok = [q for q in quotes if isinstance(q, dict) and q.get("id") in allowed] if isinstance(quotes, list) else []
    skipped: list[str] = []
    return {"today": today, "marketKr": _s(m.get("kr"), "market.kr", 400), "quoteWhy": _quote_why(out.get("quotes"), {**inp, "quotes": ok}, skipped),
            "quoteSkipped": skipped, "quoteDates": quote_dates(ok)}


def _changed_ids(inp: dict) -> set[str]:
    changed = inp.get("changed")
    return {k for k in changed if isinstance(k, str)} if isinstance(changed, dict) else set()


def check_quotes(out: dict, inp: dict) -> dict:
    """지표 값만 바뀐 날(only: quotes)의 출력 검사. 지표 이유만 받는다(today·market·news는 써도 버린다). 입력 changed에 있는 지표만.
    out.quotes가 없거나 객체가 아니면 형식 오류, 빈 객체는 이유를 못 찾은 정상."""
    out = _obj(out, "출력")
    quotes = _obj(out.get("quotes"), "quotes")
    quote_in = inp.get("quotes")
    ok = [q for q in quote_in if isinstance(q, dict) and q.get("id") in _changed_ids(inp)] if isinstance(quote_in, list) else []
    skipped: list[str] = []
    return {"quoteWhy": _quote_why(quotes, {**inp, "quotes": ok}, skipped), "quoteSkipped": skipped, "quoteDates": quote_dates(ok)}


def check_main(out: dict, inp: dict) -> dict:
    out = _obj(out, "출력")
    news_ids = {c["id"] for c in inp.get("news", [])}
    today = _check_today(out.get("today"), news_ids)
    m = _obj_or_empty(out.get("market"), "market")
    market = {"us": _s(m.get("us"), "market.us", 400), "kr": _s(m.get("kr"), "market.kr", 400)}
    news = []
    for i, x in enumerate(_objs(out.get("news"), "news", 20)):
        if x.get("cat") not in CATS:
            raise BriefError(f"news[{i}].cat: {CATS} 중 하나")
        summary = [_s(s, f"news[{i}].summary", 120) for s in _list(x.get("summary"), f"news[{i}].summary")[:3]]
        if not summary:
            raise BriefError(f"news[{i}].summary: 비었음")
        links = [{"name": _s(l.get("name"), "link.name", 40), "url": _url(l.get("url"))} for l in _objs(x.get("links"), f"news[{i}].links", 6)]
        links = [l for l in links if l["url"]]
        if not links:
            raise BriefError(f"news[{i}].links: 원문 링크가 없음")
        news.append({"id": str(x.get("id") or _id(links[0]["url"])), "cat": x["cat"], "title": _s(x.get("title"), f"news[{i}].title", 90),
                     "summary": summary, "meaning": _s(x.get("meaning"), f"news[{i}].meaning", 200),
                     "where": "한국" if x.get("where") == "한국" else "미국",
                     "outlets": int(x.get("outlets") or len(links)), "links": links, **_score(x)})
    if len(news) < 3:
        raise BriefError("news: 최소 3개")
    skipped: list[str] = []
    return {"today": today, "market": market, "news": news, "quoteWhy": _quote_why(out.get("quotes"), inp, skipped), "quoteSkipped": skipped,
            "quoteDates": quote_dates(inp.get("quotes"))}


def _score(x: dict) -> dict:
    """뉴스가 앞으로 주가에 좋은지(+1)·나쁜지(−1)·상관없는지(0). 나중에 실제 수익과 맞춰 볼 기록이다(화면에 안 보임)."""
    v = x.get("score")
    return {"score": v} if isinstance(v, int) and not isinstance(v, bool) and v in (-1, 0, 1) else {}


def _opt(v: Any, cap: int) -> str | None:
    """있으면 쓰고, 없거나 너무 길면 버리는 칸."""
    return v.strip() if isinstance(v, str) and v.strip() and len(v.strip()) <= cap else None


def _next(x: dict) -> dict:
    """지켜볼 일: 언제·무엇·시장 예상·좋은 경우·나쁜 경우. 좋은/나쁜 경우를 둘 다 썼으면 why는 없어도 된다."""
    out = {"what": _s(x.get("what"), "today.next.what", 60)}
    for k, cap in (("when", 20), ("expect", 80), ("good", 90), ("bad", 90)):
        if (v := _opt(x.get(k), cap)):
            out[k] = v
    if "good" in out and "bad" in out:
        if (v := _opt(x.get("why"), 160)):
            out["why"] = v
    else:
        out["why"] = _s(x.get("why"), "today.next.why", 160)
    return out


def _articles(inp: dict) -> dict[str, Any]:
    """입력에 있던 기사 {주소: 나온 한국 날짜(시각을 못 읽으면 None)} — 입력 news와 quoteNews의 기사."""
    out: dict[str, Any] = {}

    def add(clusters: Any) -> None:
        for c in clusters if isinstance(clusters, list) else []:
            for a in c.get("articles") if isinstance(c, dict) and isinstance(c.get("articles"), list) else []:
                if isinstance(a, dict) and isinstance(a.get("url"), str) and out.get(a["url"]) is None:
                    out[a["url"]] = W.kst_day(a.get("at"))
    add(inp.get("news"))
    qn = inp.get("quoteNews")
    for v in qn.values() if isinstance(qn, dict) else []:
        add(v.get("news") if isinstance(v, dict) else None)
    return out


def _quote_why(quotes: Any, inp: dict, skipped: list | None = None) -> dict:
    """지표별 '그날 왜 움직였나'. 입력에 있는 지표만. 형식이 틀린 것, 값 날짜와 날짜·방향이 어긋난 것(when.reason_problem)은 그 지표만 버린다.
    저장하는 근거에는 판단에 쓴 날짜(date, YYYY-MM-DD)를 더한다."""
    quotes_in = inp.get("quotes")
    by_id = {q["id"]: q for q in quotes_in if isinstance(q, dict) and isinstance(q.get("id"), str)} if isinstance(quotes_in, list) else {}
    articles, base = _articles(inp), inp.get("date")
    today = inp.get("writtenOn")
    if W.kst_day(today) is None:
        b = W.kst_day(base)
        today = (b + timedelta(days=1)) if b else None
    out = {}
    for qid, x in (quotes if isinstance(quotes, dict) else {}).items():
        if qid not in by_id or not isinstance(x, dict):
            continue
        try:
            ev = [{"type": e.get("type") if e.get("type") in EVIDENCE else "기타", "label": _s(e.get("label"), f"{qid}.evidence", 140),
                   "url": _url(e.get("url")), "date": e.get("date")} for e in _objs(x.get("evidence"), f"{qid}.evidence", 4)]
            if not ev:
                raise BriefError(f"{qid}: 근거 없음")  # 근거 없는 설명은 싣지 않는다
            fmt = {"line": _s(x.get("line"), f"{qid}.line", 60), "text": _s(x.get("text"), f"{qid}.text", 400)}
            problem, kept = W.reason_problem({**fmt, "date": x.get("date"), "move": x.get("move"), "evidence": ev}, by_id[qid], base, articles, today)
            if problem:
                raise BriefError(f"{qid}: {problem}")
            out[qid] = {**fmt, "evidence": kept}
        except BriefError as e:
            if skipped is not None:
                skipped.append(str(e))
    return out


def check_why(out: dict, inp: dict) -> dict:
    keys = {e["key"] for e in inp.get("items", [])}
    items = {}
    for key, x in _obj(_obj(out, "출력").get("items"), "items").items():   # items가 없으면 실패, 빈 객체면 0개로 정상
        if key not in keys or not isinstance(x, dict):
            continue  # 입력에 없는 종목은 버린다
        try:
            ev = []
            tags = x.get("tags") if isinstance(x.get("tags"), list) else []
            for e in _objs(x.get("evidence"), f"{key}.evidence", 6):
                typ = e.get("type") if e.get("type") in EVIDENCE else "기타"
                ev.append({"type": typ, "label": _s(e.get("label"), f"{key}.evidence", 140), "url": _url(e.get("url"))})
            items[key] = {"line": _s(x.get("line"), f"{key}.line", 60), "text": _s(x.get("text"), f"{key}.text", 500),
                          "tags": [str(t)[:12] for t in tags[:4]],
                          "confidence": x.get("confidence") if x.get("confidence") in ("높음", "보통", "낮음") else "낮음",
                          "evidence": ev, **_score(x)}
        except BriefError:
            continue  # 한 종목이 잘못돼도 나머지는 살린다
    # 조사 없이 같은 문장을 여러 종목에 복사한 것은 버린다(화면에는 아무 말도 안 뜨는 편이 낫다). 이전 날 값도 지우게 키를 남긴다.
    seen: dict[str, int] = {}
    for x in items.values():
        seen[_norm(x["text"])] = seen.get(_norm(x["text"]), 0) + 1
    dropped = [k for k, x in items.items() if seen[_norm(x["text"])] >= 3 or (not x["evidence"] and x["confidence"] == "낮음")]
    for k in dropped:
        del items[k]
    return {"items": items, "dropped": dropped}


def _norm(text: str) -> str:
    return re.sub(r"\s+", "", text)


def _merge_quotes(ai: dict, res: dict) -> None:
    """다시 쓴 지표 이유를 ai.quoteWhy·ai.quoteDates에 넣는다(ai를 고친다). 지표마다 옛 글 날짜와 입력 파일의 값 날짜가 다르거나
    옛 글 날짜를 모르면 옛 이유를 지우고, 같으면 새 이유가 있을 때만 바꾼다. 글 날짜는 입력의 값 날짜로 바꾼다."""
    old_dates = ai.get("quoteDates") if isinstance(ai.get("quoteDates"), dict) else {}
    why = dict(ai.get("quoteWhy")) if isinstance(ai.get("quoteWhy"), dict) else {}
    new_dates = res["quoteDates"]
    for qid, d in new_dates.items():
        if old_dates.get(qid) != d:
            why.pop(qid, None)
    why.update(res["quoteWhy"])
    ai["quoteWhy"] = why
    ai["quoteDates"] = {**old_dates, **new_dates}


def _merge_kr(ai: dict, kr: dict) -> None:
    """한국 다시 쓰기 결과를 ai에 넣는다(ai를 고친다). 미국 쪽·news·why는 그대로."""
    market = dict(ai.get("market")) if isinstance(ai.get("market"), dict) else {}
    _merge_quotes(ai, kr)
    ai["today"] = kr["today"]
    ai["market"] = {**market, "kr": kr["marketKr"]}


REWRITES = {"kr", "quotes"}     # 다시 쓰기 부분: today·market·지표 이유만 바꾸고 종목 이유·작성 시각은 건드리지 않는다


def why_country(key: str) -> str | None:
    """종목 설명 키의 나라: KR: → KR, US:·W:(나라 ETF, 미국 시세) → US."""
    return "KR" if key.startswith("KR:") else "US" if key.startswith(("US:", "W:")) else None


def part_country(part: str) -> str | None:
    """종목 설명 부분(why-kr-stock-1 …)의 나라."""
    return "KR" if part.startswith("why-kr") else "US" if part.startswith("why-us") else None


def _dates(v: Any) -> dict[str, str]:
    return {k: x for k, x in v.items() if k in ("KR", "US") and isinstance(x, str) and x} if isinstance(v, dict) else {}


def unchanged_why(prev_ai: dict, price_days: Any) -> dict[str, dict]:
    """지난 줄의 글을 그대로 둘 나라 → 그 나라의 지난 글. 지난 글을 쓸 때의 시세 날짜(prev_ai.whyDates)와 지금 시세 날짜(priceDays)가
    같고 지난 줄에 그 나라 글이 있을 때만. 모르면(날짜 없음·null·글 0개) 넣지 않는다 = 새로 쓴다."""
    old, now = _dates(prev_ai.get("whyDates")), _dates(price_days)
    why = prev_ai.get("why") if isinstance(prev_ai.get("why"), dict) else {}
    out = {}
    for c in ("KR", "US"):
        texts = {k: v for k, v in why.items() if why_country(k) == c}
        if texts and old.get(c) and old.get(c) == now.get(c):
            out[c] = texts
    return out


def merge(payload: dict, parts: dict[str, dict], generated_at: str | None = None, data_date: str | None = None,
          kept: dict | None = None, why_dates: dict | None = None) -> dict:
    """검사한 부분들을 payload["ai"]에 넣는다. 이번에 없는 부분은 이전 값을 그대로 둔다(일부 실패해도 나머지는 살림).
    kept: {"why": 지난 글, "whyDates": {나라: 날짜}} — 새로 쓰지 않고 옮길 종목 설명. why_dates: 이번에 쓴 나라별 시세 날짜(None이면 지움)."""
    ai = dict(payload.get("ai") or {})
    if "main" in parts:
        ai.update({k: v for k, v in parts["main"].items() if k != "quoteSkipped"})
    if "kr" in parts:
        _merge_kr(ai, parts["kr"])
    if "quotes" in parts:
        _merge_quotes(ai, parts["quotes"])
    if set(parts) - REWRITES or kept:     # 다시 쓰기만 한 실행은 종목 이유·작성 시각(뉴스 점수 평가가 글 쓴 시각으로 씀)을 건드리지 않는다
        why = dict(ai.get("why") or {})
        if kept:
            why.update(kept.get("why") or {})
            ai["whyDates"] = {**_dates(ai.get("whyDates")), **_dates(kept.get("whyDates"))}
        for c, v in (why_dates or {}).items():
            wd = _dates(ai.get("whyDates"))
            if v:
                wd[c] = v
            else:
                wd.pop(c, None)
            ai["whyDates"] = wd
        for name, part in parts.items():
            if name.startswith("why"):
                for k in part.get("dropped", []):
                    why.pop(k, None)
                why.update(part["items"])
        ai["why"] = why
        ai["generatedAt"] = generated_at or datetime.now(W.KST).isoformat(timespec="minutes")
    if data_date:
        ai["date"] = data_date  # 어느 날 데이터로 썼나(같은 데이터면 예약 실행이 다시 쓰지 않게)
    return {**payload, "ai": ai}


# ------------------------------------------------------------------ 뉴스 점수 장부(계획 #151)
SCORE_COLS = ("generated_at", "data_date", "brief_date", "run_id", "kind", "key", "market", "item_kind", "score", "confidence", "outlets", "cat",
              "fresh", "part", "n_news", "side", "rules_version", "model")


def rules_version(text: str) -> str:
    """docs/BRIEF.md의 '뉴스 점수' 절(다음 ## 제목 전까지) 내용 해시 앞 12자. 평가 기간에 지침이 바뀌었는지 가려낸다."""
    import hashlib
    m = re.search(r"^## 뉴스 점수.*?(?=^## )", text, flags=re.S | re.M)
    return hashlib.sha256((m.group(0) if m else "").strip().encode()).hexdigest()[:12]


def _side(lists: list[str]) -> str | None:
    s = {x for x in ("강한", "약한") for l in lists or [] if x in l}
    return "둘 다" if len(s) == 2 else next(iter(s), None)


def score_rows(ai: dict, brief_date: str, *, parts: dict | None = None, inputs: dict | None = None, run_id: str | None = None,
               rules: str | None = None, model: str | None = None) -> list[dict]:
    """저장된 ai(뉴스·종목 이유) → 점수 장부 줄. parts·inputs(이번 실행에서 검사한 부분과 그 입력)가 있으면 '이번에 새로 썼나'(fresh)와
    종목 정보(종류·뉴스 수·강한/약한)를 채운다. 없으면(옛 기록 옮기기) 그 칸은 비운다. 점수 칸이 없으면 score는 None(0과 구분)."""
    base = {"generated_at": ai.get("generatedAt"), "data_date": ai.get("date"), "brief_date": brief_date, "run_id": run_id, "rules_version": rules, "model": model}
    known = parts is not None
    rows = []
    main_fresh = ("main" in parts) if known else None
    for n in ai.get("news") or []:
        rows.append({**base, "kind": "뉴스", "key": str(n.get("id")), "market": n.get("where"), "item_kind": None, "score": n.get("score"), "confidence": None,
                     "outlets": n.get("outlets"), "cat": n.get("cat"), "fresh": main_fresh, "part": "main" if main_fresh else None, "n_news": None, "side": None})
    where = {}
    if known:
        for name, part in parts.items():
            if name.startswith("why"):
                src = {e["key"]: e for e in ((inputs or {}).get(name) or {}).get("items", [])}
                for k in part.get("items", {}):
                    where[k] = (name, src.get(k) or {})
    for k, x in (ai.get("why") or {}).items():
        name, e = where.get(k, (None, {}))
        rows.append({**base, "kind": "종목", "key": k, "market": "한국" if k.startswith("KR:") else "미국" if k.startswith("US:") else None,
                     "item_kind": e.get("kind"), "score": x.get("score"), "confidence": x.get("confidence"), "outlets": None, "cat": None,
                     "fresh": (name is not None) if known else None, "part": name, "n_news": len(e["news"]) if "news" in e else None, "side": _side(e.get("lists"))})
    return rows


def score_counts(rows: list[dict]) -> dict:
    """건수만(수익·가격과 맞추지 않는다): 날짜 수, 종류별 +1/0/−1/빈칸, 이번에 새로 쓴 비율."""
    out = {"날짜 수": len({r["brief_date"] for r in rows}), "줄 수": len(rows)}
    for kind in ("뉴스", "종목"):
        rs = [r for r in rows if r["kind"] == kind]
        c = {lab: sum(1 for r in rs if r["score"] == v) for lab, v in (("+1", 1), ("0", 0), ("−1", -1), ("빈칸", None))}
        c["새로 쓴 것"] = sum(1 for r in rs if r.get("fresh") is True)
        c["넘어온 것"] = sum(1 for r in rs if r.get("fresh") is False)
        out[kind] = c
    return out

