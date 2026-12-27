"""CLI. prepare: DB → brief-io/in-<part>.json / save: brief-io/out-<part>.json 검사 → daily_brief.payload["ai"].

python -m quant.brief.run prepare --dir brief-io [--skip-if-done]   # --skip-if-done(예약): main을 썼고 모든 지표의 값 날짜가 글 날짜와 같으면 건너뛰고, 값 날짜가 바뀐 지표(한국 포함)의 이유만 다시 쓰고, main이 비었으면 다시 쓴다
python -m quant.brief.run save --dir brief-io          # events 부분은 market_events로(지표 화면 주요 사건). 일부라도 실패하면 저장은 하고 종료 코드 1
python -m quant.brief.run backfill-scores      # 뉴스 점수 장부로 옛 기록 옮기기(한 번, 여러 번 돌려도 같다)
python -m quant.brief.run score-counts         # 장부 건수만(가격을 읽지 않는다)
python -m quant.brief.run score-eval [--reason 이유]   # 뉴스 점수 평가(2027-06-15부터, 창·항목마다 한 번 — docs/NEWS_SCORE_EVAL.md)
"""
from __future__ import annotations

import argparse
import json
import os
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

from quant import dbconn

from . import when as W
from .core import (KR_QUOTES, REWRITES, SCORE_COLS, BriefError, check_kr, check_main, check_quotes, check_why, cluster_news, match_news, merge, moved,
                   part_country, quote_dates, rules_version, score_counts, score_rows, split_parts, trend_targets, unchanged_why)
from .when import KR_NEWS_MAX_HOURS, KR_NEWS_MIN_HOURS, KST, _day, _utc, kr_news_hours  # noqa: F401 — 테스트·다른 모듈이 R.<이름>으로 부른다


KEEP_WHY = "keep-why.json"      # 지난 줄에서 그대로 옮길 종목 설명(이름이 in-으로 시작하지 않아 AI 부분이 아니다)
EVENTS_FAILED = "prepare-events-failed.txt"    # prepare가 주요 사건 입력을 못 만들었다는 표시(예외 종류만). save가 보고 1로 끝낸다


def _ai(payload: dict) -> dict:
    """payload.ai. 객체가 아니면 빈 객체로 보고, 그 안의 why가 객체가 아니면 뺀다(다시 쓴 글을 저장하다 멈추지 않게)."""
    ai = payload.get("ai")
    if not isinstance(ai, dict):
        return {}
    return ai if isinstance(ai.get("why", {}), dict) else {k: v for k, v in ai.items() if k != "why"}


def main_done(payload: dict, day) -> bool:
    """그 날짜의 main(홈 '오늘의 브리핑')을 썼나. 종목 이유만 저장돼도 ai.date는 찍히므로 today까지 본다."""
    ai = _ai(payload)
    return ai.get("date") == str(day) and isinstance(ai.get("today"), dict) and bool(ai["today"])


def _latest(conn) -> tuple:
    with conn.cursor() as cur:
        cur.execute("select date, payload from daily_brief order by date desc limit 1")
        return cur.fetchone() or (None, None)


def _previous(conn, day) -> dict | None:
    """그 날짜보다 앞의 가장 늦은 daily_brief 줄의 payload."""
    with conn.cursor() as cur:
        cur.execute("select date, payload from daily_brief where date < %s order by date desc limit 1", (day,))
        row = cur.fetchone()
    p = row[1] if row else None
    return p if isinstance(p, dict) else None


def _news(conn, hours: int) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute("""select title, url, publisher, source, published_at from news
                       where published_at >= now() - make_interval(hours => %s)""", (hours,))
        return [dict(zip(("title", "url", "publisher", "source", "published_at"), r)) for r in cur.fetchall()]


def _item_news(conn, items: list[dict]) -> dict[str, list[dict]]:
    """종목별 최근 30일 관련 뉴스 제목(미국은 종목 태그, 한국은 제목에 종목 이름)."""
    out: dict[str, list[dict]] = {}
    with conn.cursor() as cur:
        for e in items:
            if e["market"] == "US":
                cur.execute("""select title, url, publisher, published_at from news where %s = any(tickers)
                               and published_at >= now() - interval '30 days' order by published_at desc limit 8""", (e["code"],))
            elif len(e["name"]) >= 2:
                cur.execute("""select title, url, publisher, published_at from news where source in ('google_news', 'naver')
                               and title like %s and published_at >= now() - interval '30 days' order by published_at desc limit 8""",
                            (f"%{e['name']}%",))
            else:
                continue
            rows = [{"title": t, "url": u, "publisher": p, "at": str(a)[:10]} for t, u, p, a in cur.fetchall()]
            if rows:
                out[e["key"]] = rows
    return out


def _fundamentals(conn, codes: list[str]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    with conn.cursor() as cur:
        for c in codes:
            cur.execute("""select concept, period_end, value, filed_date, form from fundamentals
                           where market = 'US' and code = %s and concept in ('revenue', 'net_income', 'eps_diluted')
                           order by filed_date desc, period_end desc limit 12""", (c,))
            out[f"US:{c}"] = [{"concept": k, "period_end": str(p), "value": v, "filed": str(f), "form": fm}
                              for k, p, v, f, fm in cur.fetchall()]
    return out


def _search_item_news(items: list[dict], day: str, env, fetch=None, log=print, sleep=None) -> dict[str, list[dict]]:
    """한국 주식: 입력 뉴스가 3개 미만이면 종목 이름으로 최근 뉴스를 한 번 찾는다.
    네이버 키(Secrets NAVER_CLIENT_ID·NAVER_CLIENT_SECRET)가 있으면 네이버, 없으면 구글 뉴스 RSS(키 없음, 최근 30일)."""
    import time
    from quant.ingest import sources as S
    from quant.ingest.http import HttpError, requests_fetch
    cid, sec = env.get("NAVER_CLIENT_ID"), env.get("NAVER_CLIENT_SECRET")
    fetch, sleep = fetch or requests_fetch(), sleep or time.sleep
    out, fails, asked = {}, 0, 0
    for e in items:
        if e["market"] != "KR" or e["kind"] != "주식" or len(e.get("news", [])) >= 3 or len(e["name"]) < 2:
            continue
        try:
            asked += 1
            rows = S.naver_news(fetch, e["name"], cid, sec, display=30) if cid and sec else S.google_news(fetch, f'"{e["name"]}"', when="30d")
        except Exception as ex:  # noqa: BLE001 — 뉴스 보강은 실패해도 글쓰기는 계속(형식이 바뀐 RSS 포함)
            fails += 1
            if fails >= 5:      # 키·한도·차단 문제면 계속 두드리지 않는다
                log(f"종목 뉴스 찾기: 실패 {fails}번 — 멈춤({type(ex).__name__})")
                break
            continue
        got = match_news(e["name"], rows, day)
        if got:
            out[e["key"]] = got
        sleep(0.3)
    if asked:
        log(f"종목 뉴스 찾기({'네이버' if cid and sec else '구글 뉴스'}): {asked}종목 중 {len(out)}종목에서 찾음, 실패 {fails}")
    return out


QUOTE_NEWS_MAX = 8      # 지표 하나에 주는 기사 묶음 수


def _saved_news(ai: dict) -> list[dict]:
    news = ai.get("news")
    return [{"id": n["id"], "title": n.get("title") if isinstance(n.get("title"), str) else ""} for n in news
            if isinstance(n, dict) and isinstance(n.get("id"), str)] if isinstance(news, list) else []


def _with_basis(quotes):
    """입력용 지표 목록: 각 원소(객체인 것)에 basis(그 값이 어느 때 값인지)를 더한 새 목록. payload는 고치지 않는다. 모르는 id면 basis를 넣지 않는다."""
    if not isinstance(quotes, list):
        return quotes
    return [{**q, "basis": W.basis_of(q)} if isinstance(q, dict) and q.get("id") in W.QUOTE_INFO else q for q in quotes]


def _news_between(conn, first, last) -> list[dict]:
    """한국 날짜 first~last에 나온 기사. 경계는 한국 0시의 시간대 있는 datetime(값 날짜의 한국 0~9시 기사가 빠지지 않게)."""
    lo = datetime.combine(first, time(0), tzinfo=W.KST)
    hi = datetime.combine(last + timedelta(days=1), time(0), tzinfo=W.KST)
    with conn.cursor() as cur:
        cur.execute("select title, url, publisher, source, published_at from news where published_at >= %s and published_at < %s", (lo, hi))
        return [dict(zip(("title", "url", "publisher", "source", "published_at"), r)) for r in cur.fetchall()]


def _quote_news(conn, quotes, base, changed: dict) -> dict[str, dict]:
    """값 날짜가 기준일과 다른(change가 유한한 숫자인) 지표와 changed의 지표마다 {id: {from, to, news}}. 기사는 필요한 기간 전체를 한 번에 읽어 지표마다 나눈다."""
    base_day = W.ymd(base)
    want: dict[str, tuple] = {}
    for q in quotes if isinstance(quotes, list) else []:
        if not isinstance(q, dict) or q.get("id") not in W.QUOTE_INFO:
            continue
        span = W.window(q.get("date")) if W.ymd(q.get("date")) else None
        if span and (q["id"] in changed or (W.move_of(q.get("change")) is not None and W.ymd(q.get("date")) != base_day)):
            want[q["id"]] = span
    if not want:
        return {}
    rows = [(r, W.kst_day(r.get("published_at"))) for r in _news_between(conn, min(a for a, _ in want.values()), max(b for _, b in want.values()))]
    return {qid: {"from": a.isoformat(), "to": b.isoformat(),
                  "news": cluster_news([r for r, t in rows if t is not None and a <= t <= b and W.title_matches(qid, r.get("title"))])[:QUOTE_NEWS_MAX]}
            for qid, (a, b) in want.items()}


def _clear_other_inputs(d: Path) -> None:
    for old in (*d.glob("in-why-*.json"), d / "in-events.json", d / EVENTS_FAILED):
        old.unlink(missing_ok=True)


def _written_on(now: datetime) -> str:
    return W.kst_day(now).isoformat()


def _prepare_kr(conn, d: Path, day, payload: dict, moved: dict, now: datetime | None) -> dict[str, int]:
    """한국 값이 바뀐 날: in-main.json(only: kr) 하나만 만든다. 부분 이름을 main으로 두는 이유는 brief 워크플로가 in-main.json이 있을 때만 AI를 부르기 때문.
    moved는 값 날짜가 바뀐 모든 지표(한국 밖 포함). 뉴스 기간·krDate는 그 가운데 한국 지표만으로 계산한다."""
    now = now or datetime.now(timezone.utc)
    _clear_other_inputs(d)
    ai = _ai(payload)
    values = quote_dates(payload.get("quotes"), KR_QUOTES)
    last = max((x for x in map(_day, values.values()) if x), default=None)      # 한국 값 날짜 중 가장 늦은 날
    rows = _news(conn, kr_news_hours({k: v for k, v in moved.items() if k in KR_QUOTES}, now))
    if last:       # 그 다음 날 23:59(한국 시각) 뒤 기사는 뺀다 — 주말·월요일 기사가 40칸을 채워 금요일 기사를 밀어내지 않게
        cut = datetime.combine(last + timedelta(days=1), time(23, 59), tzinfo=KST)
        rows = [r for r in rows if (t := _utc(r.get("published_at"))) is None or t <= cut]
    kr = [c for c in cluster_news(rows) if c["where"] == "한국"][:40]
    inp = {"only": "kr", "date": str(day), "writtenOn": _written_on(now), "krDate": last.isoformat() if last else max(values.values()), "changed": moved,
           "quotes": _with_basis(payload.get("quotes")), "quoteNews": _quote_news(conn, payload.get("quotes"), str(day), moved),
           "bench": payload.get("bench"), "news": kr, "savedNews": _saved_news(ai),
           "savedToday": ai.get("today"), "savedMarket": ai.get("market")}
    (d / "in-main.json").write_text(json.dumps(inp, ensure_ascii=False, default=str))
    return {"main": len(kr)}


def _prepare_quotes(conn, d: Path, day, payload: dict, moved: dict, now: datetime | None) -> dict[str, int]:
    """한국 밖 지표 값만 바뀐 날: in-main.json(only: quotes) 하나만 만든다(today·market은 다시 쓰지 않는다)."""
    now = now or datetime.now(timezone.utc)
    _clear_other_inputs(d)
    news = _quote_news(conn, payload.get("quotes"), str(day), moved)
    inp = {"only": "quotes", "date": str(day), "writtenOn": _written_on(now), "changed": moved, "quotes": _with_basis(payload.get("quotes")), "quoteNews": news}
    (d / "in-main.json").write_text(json.dumps(inp, ensure_ascii=False, default=str))
    return {"main": sum(len(v["news"]) for v in news.values())}


def prepare(conn, d: Path, force: bool = True, env=os.environ, fetch=None, now: datetime | None = None) -> dict[str, int]:
    """force=False(예약 실행): 이 날짜의 main을 이미 썼으면 — 모든 지표의 값 날짜가 글 날짜와 같으면 아무것도 안 만든다(빈 dict), 다르면 그 지표의 이유만
    다시 쓰는 입력(in-main.json) 하나만 만든다: 한국 지표가 들어 있으면 only: kr(today·market.kr도 새로), 아니면 only: quotes(지표 이유만).
    이 날짜에 쓴 것이 있는데 main이 없으면 다시 쓰기 —
    main은 만들고, 종목 하나라도 이미 저장된 묶음은 통째로 건너뛴다(같은 조사를 되풀이하지 않게). 종목이 0개인 부분은 파일을 만들지 않는다."""
    day, payload = _latest(conn)
    if not payload:
        raise SystemExit("daily_brief 없음")
    d.mkdir(parents=True, exist_ok=True)
    (d / KEEP_WHY).unlink(missing_ok=True)      # 지난 실행이 남긴 '그대로 둘 글'은 이번 실행에 쓰지 않는다
    now = now or datetime.now(timezone.utc)
    if not force and main_done(payload, day):
        changed = moved(payload)
        if not changed:
            return {}
        return (_prepare_kr if any(k in KR_QUOTES for k in changed) else _prepare_quotes)(conn, d, day, payload, changed, now)
    ai = _ai(payload)
    written = ai.get("why", {}) if not force and ai.get("date") == str(day) else {}
    hours, cut = W.main_span(str(day), quote_dates(payload.get("quotes"), KR_QUOTES).values(), now)
    rows = _news(conn, hours)
    if cut:         # 한국 값 날짜가 늦은 날의 다음 날 23:59(한국 시각) 뒤 기사는 묶기 전에 뺀다(시각을 못 읽으면 남긴다)
        rows = [r for r in rows if (t := _utc(r.get("published_at"))) is None or t <= cut]
    clusters = cluster_news(rows)
    us = [c for c in clusters if c["where"] == "미국"][:40]
    kr = [c for c in clusters if c["where"] == "한국"][:40]
    main = {"date": str(day), "writtenOn": _written_on(now), "quotes": _with_basis(payload.get("quotes")),
            "quoteNews": _quote_news(conn, payload.get("quotes"), str(day), {}), "signals": payload.get("signals"),
            "bench": payload.get("bench"), "news": us + kr,
            "movers": {k: v[:5] for k, v in trend_targets(payload.get("universe", []), payload.get("bench", {}), 5).items()}}
    sizes = {"main": len(main["news"])}
    (d / "in-main.json").write_text(json.dumps(main, ensure_ascii=False, default=str))
    for old in d.glob("in-why-*.json"):
        old.unlink()
    price_days = payload.get("priceDays") if isinstance(payload.get("priceDays"), dict) else {}
    kept = {}
    if not force and not written:       # 손으로 돌린 실행과 이 날짜에 이미 쓴 글이 있는 같은 날 다시 쓰기는 지난 글로 바꾸지 않고 기존대로 쓴다
        prev = _previous(conn, day)
        if prev:
            kept = unchanged_why(_ai(prev), price_days)
    whole = {name: items for name, items in trend_targets(payload.get("universe", []), payload.get("bench", {})).items()
             if items and not any(e["key"] in written for e in items) and part_country(name) not in kept}
    if kept:
        (d / KEEP_WHY).write_text(json.dumps({"date": str(day), "why": {k: v for c in kept for k, v in kept[c].items()},
                                              "whyDates": {c: price_days[c] for c in kept}}, ensure_ascii=False))
        for c, texts in kept.items():
            print(f"{c} 종목 설명 {len(texts)}개는 지난 글 그대로(시세 {price_days[c][5:]})")
    for items in whole.values():
        news = _item_news(conn, items)
        fund = _fundamentals(conn, [e["code"] for e in items if e["market"] == "US" and e["kind"] == "주식"])
        for e in items:
            e["news"] = news.get(e["key"], [])
            if e["key"] in fund:
                e["fundamentals"] = fund[e["key"]]
        extra = _search_item_news(items, str(day), env, fetch)
        for e in items:
            if e["key"] in extra:
                have = {n["title"] for n in e["news"]}
                e["news"] = (e["news"] + [n for n in extra[e["key"]] if n["title"] not in have])[:8]
    for part, items in split_parts(whole).items():
        (d / f"in-{part}.json").write_text(json.dumps({"date": str(day), "priceDay": price_days.get(part_country(part)), "items": items},
                                                      ensure_ascii=False, default=str))
        sizes[part] = len(items)
        sizes[part + " 뉴스 있는 종목"] = sum(1 for e in items if e["news"])
    try:
        sizes["events"] = prepare_events(conn, d, day)
        (d / EVENTS_FAILED).unlink(missing_ok=True)
    except Exception as e:  # noqa: BLE001 — 주요 사건 찾기가 실패해도 아침 브리프는 그대로 쓴다
        conn.rollback()
        (d / "in-events.json").unlink(missing_ok=True)
        (d / EVENTS_FAILED).write_text(type(e).__name__)
        print(f"주요 사건 입력: 실패({type(e).__name__}) — 건너뜀")
    return sizes


def prepare_events(conn, d: Path, day) -> int:
    """지표 화면 '주요 사건'(quant/brief/events.py): 아직 설명이 없는 큰 변동일만 골라 in-events.json을 만든다. 없으면 파일도 없다."""
    from datetime import timedelta

    from quant.snapshot import QUOTE_DEFS

    from . import events as EV
    (d / "in-events.json").unlink(missing_ok=True)
    with conn.cursor() as cur:
        # 지표(Q:)와 즐겨찾기 종목(후보가 있는 종목 줄 — 묶음 이름이 곧 'US:AAPL' 같은 키)
        cur.execute("select key, data -> 'events', data ->> 'group' from item_detail where key like 'Q:%' or data ? 'events'")
        details = {(k[2:] if k.startswith("Q:") else k): {"events": ev if isinstance(ev, list) else json.loads(ev or "[]"), "group": g}
                   for k, ev, g in cur.fetchall()}
        cur.execute("select payload -> 'universe' from daily_brief order by date desc limit 1")
        uni = (cur.fetchone() or [None])[0]
        uni = uni if isinstance(uni, list) else json.loads(uni or "[]")
        cur.execute("select date, grp, status, tries, last_try, win_from, win_to, sources from market_events where date >= %s order by date desc", (day - timedelta(days=380),))
        existing = [dict(zip(("date", "grp", "status", "tries", "last_try", "win_from", "win_to", "sources"), r)) for r in cur.fetchall()]
    names = {q: n for q, n, _k, _s in QUOTE_DEFS} | {f"{u['market']}:{u['code']}": u.get("name") or u["code"]
                                                     for u in uni if isinstance(u, dict) and u.get("market") and u.get("code")}
    every = EV.pending(details, existing, day, names, cap=None)
    todo = every[:EV.CAP]
    save_job_status(conn, "events", day, EV.status(every, todo))
    if not todo:
        return 0
    dates = sorted({i["date"] for e in todo for i in e["indicators"]} | {e["date"] for e in todo})
    lo, hi = min(e["window"]["from"] for e in todo), max(e["window"]["to"] for e in todo)
    with conn.cursor() as cur:
        # 지표 이유는 그 줄 날짜가 아니라 이유의 날짜(quoteDates)로 모은다 — 며칠 늦게 들어오는 지표의 그날 이유는 뒤 줄에 있다
        first, last = min(dates), max(dates)
        cur.execute("""select date, payload -> 'ai' -> 'quoteWhy', payload -> 'ai' -> 'quoteDates' from daily_brief
                       where date >= %s::date and date <= %s::date order by date""",
                    (first, (date.fromisoformat(last) + timedelta(days=EV.HINT_AFTER)).isoformat()))
        hints = EV.quote_hints(cur.fetchall(), set(dates))
        cur.execute("""select title, url, publisher, source, published_at from news
                       where published_at >= %s::date and published_at < %s::date + 1""", (lo, hi))
        rows = [dict(zip(("title", "url", "publisher", "source", "published_at"), r)) for r in cur.fetchall()]
    inp = EV.build_input(day, todo, hints, rows)
    (d / "in-events.json").write_text(json.dumps(inp, ensure_ascii=False, default=str))
    return len(todo)


def save_job_status(conn, name: str, day, data: dict) -> None:
    """관리자 화면용 작업 현황 한 줄(job_status). 표가 없거나 실패해도 브리프는 그대로 간다."""
    try:
        with conn.cursor() as cur:
            cur.execute("""insert into job_status (name, day, data) values (%s, %s, %s)
                           on conflict (name) do update set day = excluded.day, data = excluded.data, updated_at = now()""",
                        (name, str(day), json.dumps(data, ensure_ascii=False)))
        conn.commit()
    except Exception as e:  # noqa: BLE001
        conn.rollback()
        print(f"작업 현황 저장: 실패({type(e).__name__}) — 건너뜀")


REPLACE = "%(replace)s::boolean"
KEEP_FOUND = f"(market_events.status = 'found' and excluded.status <> 'found' and not {REPLACE})"


def save_events(conn, rows: list[dict], day, out=print) -> int:
    """market_events에 넣는다(날짜·묶음마다 한 줄). 이미 찾은 설명은 '못 찾음'으로 덮지 않는다(설명은 그대로 두고
    찾아본 기간만 넓힌다 — 몇 주 급변으로 다시 찾았는데 못 찾았을 때 매일 다시 묻지 않게). 단 replace인 줄(그 날짜의 옛 설명이
    사건 날 기사로 쓴 것이 아니라 바꾸라고 한 줄)은 옛 설명을 지키지 않고 새 결과로 바꾸고 tries는 1, 찾아본 기간은 새 값이다.
    실패해도 브리핑 저장은 그대로."""
    if not rows:
        return 0
    try:
        with conn.cursor() as cur:
            cur.executemany("""insert into market_events (date, grp, qids, status, title, what, why, sources, win_from, win_to, origin, tries, last_try)
                               values (%(date)s, %(grp)s, %(qids)s, %(status)s, %(title)s, %(what)s, %(why)s, %(sources)s, %(win_from)s, %(win_to)s,
                                       'ai', 1, %(day)s)
                               on conflict (date, grp) do update set
                                 qids = (select array(select distinct unnest(market_events.qids || excluded.qids) order by 1)),
                                 status = case when {keep} then market_events.status else excluded.status end,
                                 title = case when {keep} then market_events.title else excluded.title end,
                                 what = case when {keep} then market_events.what else excluded.what end,
                                 why = case when {keep} then market_events.why else excluded.why end,
                                 sources = case when {keep} then market_events.sources else excluded.sources end,
                                 win_from = case when {rep} then excluded.win_from else least(market_events.win_from, excluded.win_from) end,
                                 win_to = case when {rep} then excluded.win_to else greatest(market_events.win_to, excluded.win_to) end,
                                 tries = case when {rep} then 1 else market_events.tries + 1 end,
                                 last_try = excluded.last_try, updated_at = now()""".format(keep=KEEP_FOUND, rep=REPLACE),
                            [{**r, "replace": bool(r.get("replace")), "sources": json.dumps(r["sources"], ensure_ascii=False), "day": str(day)} for r in rows])
        conn.commit()
        return len(rows)
    except Exception as e:  # noqa: BLE001
        conn.rollback()
        out(f"주요 사건: 저장 실패({type(e).__name__}) — 브리핑은 저장됨")
        return 0


BRIEF_MD = Path(__file__).resolve().parents[2] / "docs" / "BRIEF.md"
SCORES_FROM = "2026-11-29"      # 뉴스 점수 기록을 시작한 날


def _rules() -> str | None:
    try:
        return rules_version(BRIEF_MD.read_text())
    except OSError:
        return None


def _insert_scores(conn, rows: list[dict]) -> int:
    """점수 장부에 줄을 추가만 한다. 표가 아직 없거나 실패해도 브리핑 저장은 그대로 둔다."""
    if not rows:
        return 0
    try:
        with conn.cursor() as cur:
            cur.executemany(f"insert into brief_scores ({', '.join(SCORE_COLS)}) values ({', '.join(['%s'] * len(SCORE_COLS))})",
                            [tuple(r.get(c) for c in SCORE_COLS) for r in rows])
        conn.commit()
        return len(rows)
    except Exception as e:  # noqa: BLE001
        conn.rollback()
        print(f"뉴스 점수 장부: 저장 실패({type(e).__name__}) — 브리핑은 저장됨")
        return 0


def _add_scores(conn, rows: list[dict], day, out=print) -> int | None:
    """save용: 이번에 새로 쓴 줄은 항상, 넘어온 줄(fresh=False)은 그 날짜 장부에 아직 없을 때만 추가한다. 같은 날 다시 저장할 때
    넘어온 줄을 또 적으면 평가(날짜·대상마다 마지막 줄만 봄)에서 먼저 새로 쓴 점수가 빠지기 때문이다. 반환: 추가한 줄 수, 읽기·추가 실패면 None."""
    if not rows:
        return 0
    try:
        with conn.cursor() as cur:
            cur.execute("select kind, key from brief_scores where brief_date = %s", (day,))
            have = {(k, key) for k, key in cur.fetchall()}
    except Exception as e:  # noqa: BLE001
        conn.rollback()
        out(f"뉴스 점수 장부: 저장 실패({type(e).__name__}) — 브리핑은 저장됨")
        return None
    todo = [r for r in rows if r["fresh"] is True or (r["kind"], r["key"]) not in have]
    n = _insert_scores(conn, todo)
    return None if todo and not n else n


def backfill_scores(conn, out=print) -> int:
    """이미 쌓인 날(2026-11-29~)의 daily_brief.payload.ai를 점수 장부로 옮긴다. 장부에 그 날짜가 이미 있으면 건너뛴다(여러 번 돌려도 같다)."""
    with conn.cursor() as cur:
        cur.execute("select distinct brief_date from brief_scores")
        have = {r[0] for r in cur.fetchall()}
        cur.execute("select date, payload -> 'ai' from daily_brief where date >= %s and payload ? 'ai' order by date", (SCORES_FROM,))
        days = [(d, ai) for d, ai in cur.fetchall() if d not in have and ai]
    n = 0
    for d, ai in days:
        ai = ai if isinstance(ai, dict) else json.loads(ai)
        n += _insert_scores(conn, score_rows(ai, str(d)))
    out(f"뉴스 점수 장부: {len(days)}일 · {n}줄 옮김(이미 있던 날 {len(have)}일은 건너뜀)")
    return n


def counts(conn, out=print) -> dict:
    """건수만 본다(가격·수익을 읽지 않는다) — 평가 전에 허용된 유일한 확인."""
    with conn.cursor() as cur:
        cur.execute("select brief_date, kind, score, fresh from brief_scores")
        rows = [dict(zip(("brief_date", "kind", "score", "fresh"), r)) for r in cur.fetchall()]
    c = score_counts(rows)
    out(f"뉴스 점수 장부 건수: {json.dumps(c, ensure_ascii=False)}")
    return c


# ── score-eval: 사전 등록(docs/NEWS_SCORE_EVAL.md) 평가를 창마다 한 번 ─────────
LEDGER_COLS = ("id", "saved_at", "generated_at", "brief_date", "kind", "key", "market", "item_kind", "score", "confidence", "fresh", "side",
               "rules_version", "model")
EVAL_PERIOD = "oos"     # 실험 장부 구간(앞으로 쌓인 자료라 밖 표본) — final은 쓰지 않는다(홀드아웃 최종 평가용)


def load_index_days(conn) -> dict[str, list]:
    """기본 거래일 로더: 시장 기준 시세(SPY·KOSPI·069500)가 있는 **날짜만**(가격은 돌려주지 않는다)."""
    with conn.cursor() as cur:
        cur.execute("""select i.code, p.date from prices_daily p join instruments i on i.id = p.instrument_id
                       where (i.market = 'US' and i.code = 'SPY') or (i.market = 'KR' and i.code in ('KOSPI', '069500'))
                       order by p.date""")
        out: dict[str, list] = {"SPY": [], "KOSPI": [], "069500": []}
        for code, d in cur.fetchall():
            out.setdefault(code, []).append(d)
    return out


def load_eval_prices(conn, keys: list[str], kr_index: str):
    """기본 시세 로더 자리. 한국 종목은 '포털 등락률 이어 붙이기'(quant/kr/panel.py 방식)로 읽어야 하는데,
    이 명령에서 그 자료(R2 kr/px)를 점수 받은 종목에 맞춰 읽는 연결이 아직 확인되지 않아 만들지 않았다."""
    raise NotImplementedError("score-eval 기본 시세 로더 없음 — 한국 종목 이어 붙인 시세 연결을 사람이 확인한 뒤 만든다")


def _sha() -> str:
    import subprocess
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip() or "unknown"
    except OSError:
        return "unknown"


def _prior_results(conn) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute("select strategy, metrics from experiments where strategy like 'NSE%!_RESULT' escape '!' order by id")
        return [{"strategy": s, "metrics": m if isinstance(m, dict) else json.loads(m or "{}")} for s, m in cur.fetchall()]


def _ledger(conn) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(f"select {', '.join(LEDGER_COLS)} from brief_scores")
        return [dict(zip(LEDGER_COLS, r)) for r in cur.fetchall()]


def _record_result(conn, todo: dict, verdict: str, result: dict, reason, sha: str, out) -> dict:
    """결과 줄 하나(final=False). 시도 수는 문서 기준(335)과 장부 기준(이 줄 포함)을 따로 적는다."""
    from quant.kr.experiments2 import _db_trials
    from quant.lab.registry import DbRegistry, Experiment

    from . import score_eval as E
    ledger = _db_trials(conn) + 1
    metrics = {"mode": todo["mode"], "start": todo["start"], "end": todo["end"], "t_min": todo["t_min"], "verdict": verdict, "result": result,
               "누적 시도(문서 기준)": E.TRIALS_BEFORE + E.TRIALS_ADDED, "장부 기준 시도 수": ledger}
    DbRegistry(conn).add(Experiment(f"NSE{todo['window']}_{todo['item']}_RESULT", f"뉴스 점수 평가 {todo['item']}(docs/NEWS_SCORE_EVAL.md)",
                                    {"rerun_reason": reason}, EVAL_PERIOD, "brief_scores", sha, metrics, False))
    out(f"{todo['item']} {todo['mode']}({todo['start']}~{todo['end']}, t ≥ {todo['t_min']}): 판정 {verdict} · "
        f"누적 시도(문서 기준) {E.TRIALS_BEFORE + E.TRIALS_ADDED} · 장부 기준 시도 수 {ledger}")
    return metrics


def score_eval(conn, *, today=None, load_days=None, load_prices=None, reason=None, out=print, n_shuffle=None) -> int:
    """창마다 한 번: 날짜 확인 → 계획 → 기록 고르기 → 거래일만으로 건수 관문 → (넘은 항목만) 잠금 → 시세 → 평가 → 결과 줄.
    출력에는 건수·평균·t·p·판정만 쓴다(종목 코드·이름·뉴스 id 없음). 주문 코드 없음. 0이 아닌 반환값 = 멈춤."""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from quant.kr import oneshot

    from . import score_eval as E
    day = E._d(today) if today is not None else datetime.now(ZoneInfo("Asia/Seoul")).date()
    if day < E._d(E.FIRST_EVAL):
        out(f"평가 전({E.FIRST_EVAL}부터) — 건수 확인만 허용(score-counts)")
        return 2
    plan = E.plan_window(day, _prior_results(conn))
    todos = [t for t in plan["items"].values() if "skip" not in t]
    for t in plan["items"].values():
        if "skip" in t:
            out(f"{t['item']}: 건너뜀 — {t['skip']}")
    if not todos:
        out(f"{plan['window']} 창: 할 일 없음")
        return 0
    ledger = _ledger(conn)
    recs = {}
    for t in todos:
        span = (t["start"], t["end"])
        if span not in recs:
            recs[span] = E.select_records(ledger, *span)
        _, c = recs[span]
        if c.get("rules_changed_from"):
            n = {k: v for k, v in c.items() if k != "rules_version"}
            out(f"지침 버전이 {c['rules_changed_from']}에 바뀜 — 수익을 계산하지 않고 멈춤. 건수: {json.dumps(n, ensure_ascii=False)}")
            return 3
    days = (load_days or load_index_days)(conn)
    sha = _sha()
    for t in todos:
        records, sel = recs[(t["start"], t["end"])]
        kr = E.pick_kr_index(days.get(E.KR_INDEX, []), days.get(E.KR_INDEX_ALT, []), t["start"], t["end"])
        td = {"미국": sorted(E._d(x) for x in days.get(E.US_INDEX, [])), "한국": sorted(E._d(x) for x in days.get(kr, []))}
        counts = E.gate_counts(records, td)
        g = E.gate(counts)[t["item"]]
        base = {"건수": counts, "기록 고르기": {k: v for k, v in sel.items() if k != "rules_version"}, "한국 기준": kr}
        out(f"{t['item']} {t['mode']} 건수: {json.dumps(counts, ensure_ascii=False)}")
        if g["결정"] != "열기":
            nxt = E.next_window_date(t["window"]) if t["on_short"] == E.DEFER else None
            _record_result(conn, t, t["on_short"], {**base, "관문": g["결정"], "이유": g["이유"], "비고": "관문 미달 — 수익을 계산하지 않음"}, reason, sha, out)
            out(f"{t['item']}: 관문 미달({'; '.join(g['이유'])}) — " + (f"다음 날짜 {nxt}" if nxt else "닫음"))
            continue
        if load_prices is None:
            out(f"{t['item']}: 기본 시세 로더가 아직 없어 잠그지 않고 멈춤(load_eval_prices)")
            return 4
        oneshot.acquire(conn, f"NSE{t['window']}_{t['item']}", plan=None, period=EVAL_PERIOD, sha=sha,
                        data_version=f"brief_scores:{t['start']}~{t['end']}", reason=reason)     # 숫자를 계산하기 **전에** 잠근다
        keys = sorted({r["key"] for r in records if r["kind"] == "종목"})
        prices, index = load_prices(conn, keys, kr)
        res = E.evaluate(records, prices, index, td, items=(t["item"],), t_min=t["t_min"], window=(t["start"], t["end"]),
                         **({"n_shuffle": n_shuffle} if n_shuffle else {}))
        r = res["항목"][t["item"]]
        v = r["판정"] if r.get("관문") == "열기" else t["on_short"]
        _record_result(conn, t, v, {**base, **r, "제외": res.get("제외", {}), "탐색": res.get("탐색", {})}, reason, sha, out)
        brief = {k: r.get(k) for k in ("관문", "일수", "평균", "t", "p", "적중률", "최소 효과", "판정") if k in r}
        out(f"{t['item']} 결과: {json.dumps(brief, ensure_ascii=False)}")
    return 0


def _kept(d: Path, day) -> dict | None:
    """prepare가 남긴 '그대로 옮길 종목 설명'. 이 날짜 것이 아니거나 읽을 수 없으면 없는 것으로 본다."""
    try:
        k = json.loads((d / KEEP_WHY).read_text())
        return k if k.get("date") == str(day) and isinstance(k.get("why"), dict) and isinstance(k.get("whyDates"), dict) else None
    except (OSError, ValueError, AttributeError):
        return None


def _why_dates(d: Path, status: dict, payload: dict) -> dict[str, str | None]:
    """종목 설명을 이번에 쓴 나라마다 시세 날짜: 그 나라의 모든 조각이 ok이고, 이번 입력이 그 나라 종목 전체를 덮고, 입력의 시세 날짜가 같을 때만
    그 날짜. 아니면 None(적지 않음) — 이미 저장돼 건너뛴 묶음이 있으면 그 글의 시세 날짜를 모르므로 다음 날 전부 새로 쓴다."""
    want: dict[str, set] = {}
    for items in trend_targets(payload.get("universe", []), payload.get("bench", {})).values():
        for e in items:
            c = {"KR": "KR", "US": "US", "W": "US"}.get(e["market"])
            if c:
                want.setdefault(c, set()).add(e["key"])
    seen: dict[str, list] = {}
    keys: dict[str, set] = {}
    for part, st in status.items():
        c = part_country(part)
        if c is None:
            continue
        try:
            inp = json.loads((d / f"in-{part}.json").read_text())
            day, ks = inp.get("priceDay"), {e["key"] for e in inp.get("items", [])}
        except (OSError, ValueError, AttributeError, KeyError, TypeError):
            day, ks = None, set()
        seen.setdefault(c, []).append((st.startswith("ok"), day))
        keys.setdefault(c, set()).update(ks)
    return {c: (v[0][1] if all(ok for ok, _ in v) and len({x for _, x in v}) == 1 and isinstance(v[0][1], str) and want.get(c, set()) <= keys[c] else None)
            for c, v in seen.items()}


def save(conn, d: Path, out=print, env=os.environ, problems: list | None = None) -> dict[str, str]:
    """부분별 출력을 검사해 저장한다. problems를 주면 저장하는 동안에만 알 수 있는 문제를 넣는다: 점수 장부 읽기·추가 실패 'ledger'
    (걸러서 0줄인 정상과 구별), 물어본 사건이 있는데 저장할 줄이 0개, 사건 저장 실패, 저장이 끝났는데 그 날짜에 main이 없음."""
    problems = [] if problems is None else problems
    day, payload = _latest(conn)
    parts, status, inputs, events = {}, {}, {}, []
    for part in sorted(f.name[3:-5] for f in d.glob("in-*.json")):   # 나뉜 부분(why-kr-stock-1 …)까지 있는 대로
        fin, fout = d / f"in-{part}.json", d / f"out-{part}.json"
        if not fin.exists() or not fout.exists():
            status[part] = "출력 없음"
            continue
        try:
            inp, res = json.loads(fin.read_text()), json.loads(fout.read_text())
            if inp.get("date") != str(day):
                raise BriefError(f"날짜 다름({inp.get('date')} ≠ {day})")
            if part == "events":   # 지표 화면 주요 사건 — daily_brief(ai)가 아니라 market_events에 따로 저장한다
                from .events import check_events
                rows, notes = check_events(res, inp)
                events += rows
                status[part] = (f"ok 찾음 {sum(r['status'] == 'found' for r in rows)} · 못 찾음 {sum(r['status'] == 'none' for r in rows)} "
                                f"/ {len(inp.get('events') or [])}건") + (f" ({'; '.join(notes[:5])})" if notes else "")
                if inp.get("events") and not rows:
                    problems.append("events 저장할 줄 없음")
                continue
            only = inp.get("only") if part == "main" and inp.get("only") in REWRITES else None      # 지표 값만 바뀐 날의 다시 쓰기: 상태·실패 처리에서는 부분 이름이 그대로 main
            key = only or part
            parts[key] = (check_kr if only == "kr" else check_quotes)(res, inp) if only else check_main(res, inp) if part == "main" else check_why(res, inp)
            inputs[part] = inp
            status[part] = (f"ok (지표 이유 {len(parts[key]['quoteWhy'])}개" + (f", 버림: {'; '.join(parts[key]['quoteSkipped'])}" if parts[key]["quoteSkipped"] else "") + ")") if part == "main" else (
                f"ok {len(parts[part]['items'])}/{len(inp['items'])}개" + (f" (같은 문장·근거 없음으로 버림 {len(parts[part]['dropped'])})" if parts[part]["dropped"] else ""))
        except (BriefError, json.JSONDecodeError) as e:
            status[part] = f"실패: {e}"
        except Exception as e:  # noqa: BLE001 — 한 부분이 어떻게 틀려도 나머지는 저장한다. 본문에는 AI가 쓴 글이 섞일 수 있어 종류만 적는다
            status[part] = f"실패: 형식 오류({type(e).__name__})"
    for k, v in status.items():
        out(f"{k}: {v}")
    if events:
        saved = save_events(conn, events, day, out)
        if not saved:
            problems.append("events 저장 실패")
        out(f"주요 사건: {saved}건 저장")
    new = payload
    kept = _kept(d, day)
    if parts or kept:   # events만 있을 때는 ai(날짜 표시 포함)를 건드리지 않는다 — 아침 브리프가 '이미 씀'으로 막히지 않게. 지난 글 그대로 옮길 것이 있으면 새 글이 없어도 저장한다
        new = merge({**payload, "ai": _ai(payload)}, parts, data_date=str(day), kept=kept, why_dates=_why_dates(d, status, payload))
        with conn.cursor() as cur:
            cur.execute("update daily_brief set payload = %s where date = %s", (json.dumps(new, ensure_ascii=False), day))
        conn.commit()
        if set(parts) - REWRITES or kept:       # 다시 쓰기만 했으면 장부를 건드리지 않는다: 뉴스 점수를 새로 쓰지 않았는데 줄을 더하면 사전 등록한 평가가 흐려진다
            rows = score_rows(new["ai"], str(day), parts=parts, inputs=inputs, run_id=env.get("GITHUB_RUN_ID"), rules=_rules(),
                              model=env.get("BRIEF_MODEL"))
            n = _add_scores(conn, rows, day, out)
            if n is None:
                problems.append("ledger")
            out(f"뉴스 점수 장부: {n or 0}줄 추가")
            if rows and n is not None:      # 걸러서 0줄이어도 장부는 정상이다
                try:
                    backfill_scores(conn, out)      # 장부가 생기기 전에 쌓인 날을 한 번 옮긴다(이미 있는 날은 건너뜀)
                except Exception as e:  # noqa: BLE001
                    conn.rollback()
                    out(f"뉴스 점수 장부: 옛 기록 옮기기 실패({type(e).__name__})")
    if not main_done(new or {}, day):
        problems.append("main 없음")
    return status


def chosen_parts(names, env) -> set[str]:
    """이번 실행에서 AI에게 맡긴 부분. 예약 실행은 전부, 수동 실행은 이벤트 JSON의 inputs.parts로 brief.yml과 같은 규칙으로 고른다
    (쉼표로 나눔, 이름이 같거나 '고른 이름-'으로 시작, 빈칸이면 전부). 이벤트를 읽지 못하면 전부로 본다(빠진 출력을 놓치지 않는 쪽)."""
    want: list[str] = []
    if env.get("GITHUB_EVENT_NAME") == "workflow_dispatch":
        try:
            raw = json.loads(Path(env["GITHUB_EVENT_PATH"]).read_text())["inputs"]["parts"]
            want = [w.strip() for w in raw.split(",") if w.strip()]
        except Exception:  # noqa: BLE001 — 파일 없음·깨진 JSON·글자가 아닌 값 모두 '전부'
            want = []
    return {a for a in names if not want or any(a == w or a.startswith(w + "-") for w in want)}


def save_exit(conn, d: Path, env=os.environ, out=print) -> int:
    """저장하고 종료 코드를 정한다. 하나라도 문제면 1 — 출력에는 부분 이름과 종류만 쓴다(공개 로그). 통과한 부분은 이미 저장돼 있다."""
    late: list[str] = []
    st = save(conn, d, out, env, late)
    chosen = chosen_parts(st, env)
    bad = [f"{p} 출력 없음" if v == "출력 없음" else f"{p} 실패" for p, v in st.items()
           if not v.startswith("ok") and (v != "출력 없음" or p in chosen)]
    if (d / EVENTS_FAILED).exists():
        bad.append("events 준비 실패")
    bad += ["ledger 실패" if x == "ledger" else x for x in late]
    if not any(v.startswith("ok") for v in st.values()):
        bad.append("정상 부분 없음")
    if bad:
        out(f"브리프 일부 실패: {', '.join(bad)}")
    return 1 if bad else 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["prepare", "save", "backfill-scores", "score-counts", "score-eval"])
    ap.add_argument("--dir", default="brief-io")
    ap.add_argument("--skip-if-done", action="store_true", help="이 날짜의 main을 썼고 모든 지표의 값 날짜가 글 날짜와 같으면 건너뜀, 값 날짜가 바뀐 지표의 이유만 다시 씀(한국 지표가 있으면 한국 글도), main이 비었으면 다시 씀(예약 실행)")
    ap.add_argument("--reason", default=None, help="score-eval: 잠금이 이미 있는데 다시 돌려야 할 때 사람이 적는 이유(장부에 남는다)")
    a = ap.parse_args()
    with dbconn.connect(os.environ["DATABASE_URL"]) as conn:
        if a.cmd == "score-eval":
            return score_eval(conn, reason=a.reason)
        if a.cmd == "prepare":
            sizes = prepare(conn, Path(a.dir), force=not a.skip_if_done)
            print("입력:", sizes or "이미 이 날짜 데이터로 씀 — 건너뜀")
            return 0
        if a.cmd == "backfill-scores":
            backfill_scores(conn)
            return 0
        if a.cmd == "score-counts":
            counts(conn)
            return 0
        return save_exit(conn, Path(a.dir))


if __name__ == "__main__":
    raise SystemExit(main())
