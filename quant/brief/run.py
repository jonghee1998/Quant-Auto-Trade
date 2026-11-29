"""CLI. prepare: DB → brief-io/in-<part>.json / save: brief-io/out-<part>.json 검사 → daily_brief.payload["ai"].

python -m quant.brief.run prepare --dir brief-io
python -m quant.brief.run save --dir brief-io
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from .core import BriefError, check_main, check_why, cluster_news, match_news, merge, split_parts, trend_targets


def _latest(conn) -> tuple:
    with conn.cursor() as cur:
        cur.execute("select date, payload from daily_brief order by date desc limit 1")
        return cur.fetchone() or (None, None)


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


def prepare(conn, d: Path, force: bool = True, env=os.environ, fetch=None) -> dict[str, int]:
    """force=False(예약 실행): 이 날짜 데이터로 이미 썼으면 아무것도 안 만든다(빈 dict)."""
    day, payload = _latest(conn)
    if not payload:
        raise SystemExit("daily_brief 없음")
    d.mkdir(parents=True, exist_ok=True)
    if not force and (payload.get("ai") or {}).get("date") == str(day):
        return {}
    clusters = cluster_news(_news(conn, 36))
    us = [c for c in clusters if c["where"] == "미국"][:40]
    kr = [c for c in clusters if c["where"] == "한국"][:40]
    main = {"date": str(day), "quotes": payload.get("quotes"), "signals": payload.get("signals"),
            "bench": payload.get("bench"), "news": us + kr,
            "movers": {k: v[:5] for k, v in trend_targets(payload.get("universe", []), payload.get("bench", {}), 5).items()}}
    sizes = {"main": len(main["news"])}
    (d / "in-main.json").write_text(json.dumps(main, ensure_ascii=False, default=str))
    for old in d.glob("in-why-*.json"):
        old.unlink()
    whole = trend_targets(payload.get("universe", []), payload.get("bench", {}))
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
        (d / f"in-{part}.json").write_text(json.dumps({"date": str(day), "items": items}, ensure_ascii=False, default=str))
        sizes[part] = len(items)
        sizes[part + " 뉴스 있는 종목"] = sum(1 for e in items if e["news"])
    return sizes


def save(conn, d: Path, out=print) -> dict[str, str]:
    day, payload = _latest(conn)
    parts, status = {}, {}
    for part in sorted(f.name[3:-5] for f in d.glob("in-*.json")):   # 나뉜 부분(why-kr-stock-1 …)까지 있는 대로
        fin, fout = d / f"in-{part}.json", d / f"out-{part}.json"
        if not fin.exists() or not fout.exists():
            status[part] = "출력 없음"
            continue
        try:
            inp, res = json.loads(fin.read_text()), json.loads(fout.read_text())
            if inp.get("date") != str(day):
                raise BriefError(f"날짜 다름({inp.get('date')} ≠ {day})")
            parts[part] = check_main(res, inp) if part == "main" else check_why(res, inp)
            status[part] = (f"ok (지표 이유 {len(parts[part]['quoteWhy'])}개" + (f", 버림: {'; '.join(parts[part]['quoteSkipped'])}" if parts[part]["quoteSkipped"] else "") + ")") if part == "main" else (
                f"ok {len(parts[part]['items'])}/{len(inp['items'])}개" + (f" (같은 문장·근거 없음으로 버림 {len(parts[part]['dropped'])})" if parts[part]["dropped"] else ""))
        except (BriefError, json.JSONDecodeError, KeyError, TypeError, ValueError) as e:
            status[part] = f"실패: {e}"
    for k, v in status.items():
        out(f"{k}: {v}")
    if parts:
        new = merge(payload, parts, data_date=str(day))
        with conn.cursor() as cur:
            cur.execute("update daily_brief set payload = %s where date = %s", (json.dumps(new, ensure_ascii=False), day))
        conn.commit()
    return status


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["prepare", "save"])
    ap.add_argument("--dir", default="brief-io")
    ap.add_argument("--skip-if-done", action="store_true", help="이 날짜 데이터로 이미 썼으면 건너뜀(예약 실행)")
    a = ap.parse_args()
    import psycopg
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        if a.cmd == "prepare":
            sizes = prepare(conn, Path(a.dir), force=not a.skip_if_done)
            print("입력:", sizes or "이미 이 날짜 데이터로 씀 — 건너뜀")
            return 0
        st = save(conn, Path(a.dir))
        return 0 if any(v.startswith("ok") for v in st.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
