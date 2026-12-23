"""공시 목록(filings 표): 한국 OpenDART 공시 목록 + 미국 SEC EDGAR 제출 목록.

출처
- 한국: OpenDART `list.json`(corp_code 없이, 기간 최대 3개월) — 종류 A 정기 · B 주요사항 · I 거래소. 키는 `OPENDART_KEY`.
- 미국: SEC `data.sec.gov/submissions/CIK##########.json`의 `filings.recent`. 키 없음, `SEC_USER_AGENT`(연락처)를 헤더로.
  SEC 공정 접근 한도(초당 10건) 아래로 티커 사이에 잠깐 쉰다.

미래 데이터 금지: 접수 시각을 시·분까지 믿을 수 없어 `filed_at`은 **접수일의 끝**으로 적는다 —
한국은 rcept_dt의 Asia/Seoul 23:59:59, 미국은 filingDate의 America/New_York 23:59:59. 그날 장중에 알았다고 치지 않는다.

공개 로그 규칙: 로그·ingest_runs.error에는 건수·날짜·상태 코드·예외 종류 이름만 쓴다.
공시 제목·종목 코드·회사 이름·응답 본문·HttpError 메시지·키는 쓰지 않는다(FilingsError에도 상태 코드만 담는다).
"""
from __future__ import annotations

import argparse
import functools
import os
import time
from datetime import date, datetime, time as dtime, timedelta
from typing import Callable, Iterable
from zoneinfo import ZoneInfo

from .http import Fetch, HttpError, get_json, redact, requests_fetch
from . import dart as D, sec, store, universe

DART_LIST_URL = "https://opendart.fss.or.kr/api/list.json"
SEC_SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"

KR_KINDS: dict[str, str] = {"A": "정기", "B": "주요사항", "I": "거래소"}  # 순서 고정(중복 접수번호는 앞의 종류가 남는다)
US_FORMS = frozenset({"8-K", "8-K/A", "10-Q", "10-Q/A", "10-K", "10-K/A", "6-K", "20-F"})

MAX_SPAN_DAYS = 89          # 목록 API(corp_code 없음)의 3개월 제한
PAGE_COUNT = 100
TITLE_MAX = 300
STOP_STATUSES = frozenset({"010", "011", "012", "020", "901"})  # 키·권한·한도 — 남은 호출을 모두 멈춘다

KST = ZoneInfo("Asia/Seoul")
NY = ZoneInfo("America/New_York")
_END_OF_DAY = dtime(23, 59, 59)


_LIST_SHAPE = "opendart 목록 모양 이상"
_LIST_CUT = "opendart 목록이 잘림"
_SEC_SHAPE = "sec 응답 모양 이상"


class FilingsError(RuntimeError):
    """메시지에는 상태 코드 또는 고정 문구만 담는다(응답 message·키·URL 없음)."""


def _clean_title(text) -> str:
    return " ".join(str(text or "").split())[:TITLE_MAX]


def _parse_day(text, fmt: str) -> date | None:
    s = str(text or "").strip()
    if len(s) != (8 if fmt == "%Y%m%d" else 10):
        return None
    try:
        return datetime.strptime(s, fmt).date()
    except ValueError:
        return None


def _end_of_day(d: date, tz: ZoneInfo) -> datetime:
    return datetime.combine(d, _END_OF_DAY, tzinfo=tz)


def _kr_code(text) -> str | None:
    s = str(text or "").strip().upper()
    return s if len(s) == 6 and s.isascii() and s.isalnum() else None


def kr_filings(fetch: Fetch, key: str, start: date, end: date, *, kinds: dict[str, str] = KR_KINDS,
               max_calls: int = 200, retries: int = 2,
               sleep: Callable[[float], None] = time.sleep) -> tuple[list[dict], dict]:
    """OpenDART 공시 목록(start~end, 최대 90일)을 종류별로 모두 받아 filings 행으로 바꾼다."""
    if start > end or (end - start).days > MAX_SPAN_DAYS:
        raise ValueError(f"기간은 시작 ≤ 끝, 최대 {MAX_SPAN_DAYS + 1}일이어야 한다")
    meta: dict = {"calls": 0, "rows": 0, "truncated": False, "dropped_unlisted": 0, "dropped_bad_date": 0,
                  "dropped_no_title": 0, "dropped_no_receipt": 0, "duplicates": 0, "by_kind": {name: 0 for name in kinds.values()}}
    rows: list[dict] = []
    seen: set[str] = set()
    bgn, fin = start.strftime("%Y%m%d"), end.strftime("%Y%m%d")
    for ty, name in kinds.items():
        walk = D.ListWalk()
        while walk.more():
            if meta["calls"] >= max_calls:
                meta["truncated"] = True
                break
            meta["calls"] += 1
            data = get_json(fetch, DART_LIST_URL,
                            {"crtfc_key": key, "bgn_de": bgn, "end_de": fin, "pblntf_ty": ty, "page_no": walk.page,
                             "page_count": PAGE_COUNT, "sort": "date", "sort_mth": "asc"},
                            source="opendart/filings", retries=retries, sleep=sleep)
            st = D.api_status(data)
            try:
                if st == "013":
                    walk.empty()   # 1쪽만 '자료 없음'
                    break
                if st != "000":
                    # STOP_STATUSES(키·권한·한도)를 포함한 모든 비정상 상태: 남은 호출을 멈추고 상태 코드만 올린다
                    raise FilingsError(f"opendart status {st}")
                items = walk.take(data)
            except HttpError as e:
                raise FilingsError(_LIST_CUT if str(e) == D.LIST_CUT else _LIST_SHAPE) from None
            for it in items:
                code = _kr_code(it.get("stock_code"))
                if code is None:
                    meta["dropped_unlisted"] += 1
                    continue
                day = _parse_day(it.get("rcept_dt"), "%Y%m%d")
                if day is None:
                    meta["dropped_bad_date"] += 1
                    continue
                title = _clean_title(it.get("report_nm"))
                if not title:
                    meta["dropped_no_title"] += 1
                    continue
                rno = str(it.get("rcept_no") or "").strip()
                if not rno:  # 접수번호 없는 줄은 기본 키가 없어 넣을 수 없다
                    meta["dropped_no_receipt"] += 1
                    continue
                if rno in seen:
                    meta["duplicates"] += 1
                    continue
                seen.add(rno)
                rows.append({"receipt_no": rno, "market": "KR", "code": code, "kind": name, "title": title,
                             "filed_at": _end_of_day(day, KST), "source": "opendart"})
                meta["by_kind"][name] += 1
        if meta["truncated"]:
            break   # 호출 상한으로 멈춘 것은 partial — 개수 검사를 하지 않는다
        try:
            walk.finish()
        except HttpError:
            raise FilingsError(_LIST_CUT) from None
    meta["rows"] = len(rows)
    return rows, meta


def us_filings(fetch: Fetch, user_agent: str, tickers: Iterable[str], start: date, end: date, *,
               cik_map: dict[str, int] | None = None, retries: int = 2,
               sleep: Callable[[float], None] = time.sleep, pause: float = 0.15) -> tuple[list[dict], dict]:
    """SEC 제출 목록(filings.recent)에서 US_FORMS 서식·기간 안의 줄만 filings 행으로 바꾼다."""
    if start > end:
        raise ValueError("기간은 시작 ≤ 끝이어야 한다")
    headers = {"User-Agent": user_agent}
    if cik_map is None:
        cik_map = sec.ticker_map(fetch, user_agent)
    meta: dict = {"calls": 0, "rows": 0, "no_cik": 0, "dropped_bad_date": 0, "dropped_no_receipt": 0,
                  "mismatched": 0, "duplicates": 0, "by_form": {}}
    rows: list[dict] = []
    seen: set[str] = set()
    names = [str(raw).strip().upper() for raw in tickers]
    if names and not any(cik_map.get(t) is not None for t in names):
        raise FilingsError("sec CIK 0개")
    for ticker in names:
        cik = cik_map.get(ticker)
        if cik is None:
            meta["no_cik"] += 1
            continue
        if meta["calls"] > 0:
            sleep(pause)
        meta["calls"] += 1
        data = get_json(fetch, SEC_SUBMISSIONS_URL.format(cik=int(cik)), None, headers,
                        source="sec/filings", retries=retries, sleep=sleep)
        filings = data.get("filings") if isinstance(data, dict) else None
        recent = filings.get("recent") if isinstance(filings, dict) else None
        if not isinstance(recent, dict):
            raise FilingsError(_SEC_SHAPE)
        acc, days, forms = recent.get("accessionNumber"), recent.get("filingDate"), recent.get("form")
        descs = recent.get("primaryDocDescription")
        if not all(isinstance(a, list) for a in (acc, days, forms)) or not (descs is None or isinstance(descs, list)):
            raise FilingsError(_SEC_SHAPE)
        lens = [len(a) for a in (acc, days, forms)] + ([len(descs)] if descs is not None else [])
        if len(set(lens)) > 1:
            meta["mismatched"] += 1
        n = min(lens)
        for i in range(n):
            form = str(forms[i] or "").strip()
            if form not in US_FORMS:
                continue
            day = _parse_day(days[i], "%Y-%m-%d")
            if day is None:
                meta["dropped_bad_date"] += 1
                continue
            if not (start <= day <= end):
                continue
            rno = str(acc[i] or "").strip()
            if not rno:
                meta["dropped_no_receipt"] += 1
                continue
            if rno in seen:  # 한 회사에 티커가 여럿이면(같은 CIK) 같은 접수번호가 다시 나온다
                meta["duplicates"] += 1
                continue
            seen.add(rno)
            desc = str(descs[i] or "") if descs is not None else ""
            rows.append({"receipt_no": rno, "market": "US", "code": ticker, "kind": form,
                         "title": _clean_title(f"{form} {desc}"), "filed_at": _end_of_day(day, NY), "source": "sec"})
            meta["by_form"][form] = meta["by_form"].get(form, 0) + 1
    meta["rows"] = len(rows)
    return rows, meta


def upsert_filings(conn, rows: list[dict]) -> int:
    """접수번호 기준 upsert. 입력 안의 중복 접수번호는 뒤의 것을 남긴다. 커밋은 부른 쪽이 한다."""
    if not rows:
        return 0
    uniq = {r["receipt_no"]: r for r in rows}
    with conn.cursor() as cur:
        cur.executemany(
            """insert into filings (receipt_no, market, code, kind, title, filed_at, source)
               values (%s, %s, %s, %s, %s, %s, %s)
               on conflict (receipt_no) do update set code = excluded.code, kind = excluded.kind,
                 title = excluded.title, filed_at = excluded.filed_at, source = excluded.source""",
            [(r["receipt_no"], r["market"], r.get("code"), r.get("kind"), r["title"], r["filed_at"], r["source"])
             for r in uniq.values()])
    return len(uniq)


# ── 독립 명령: python -m quant.ingest.filings ──────────────────────────────────
# ingest_runs source는 공시 전용 이름. 매일 재무 수집의 'opendart'·'sec'와 섞이면
# 상황판(lib/status.ts·lib/streak.ts)의 소스별 성공 판정이 끊기므로 절대 같은 이름을 쓰지 않는다.
SOURCE_KR = "opendart_filings"
SOURCE_US = "sec_filings"
DATASET = "filings"
MARKETS = ("KR", "US")
MAX_DAYS = MAX_SPAN_DAYS  # 기간 = today-(days-1) ~ today 이므로 days ≤ 89면 목록 API 한도 안
_SECRET_MARKS = ("KEY", "TOKEN", "SECRET", "DATABASE_URL", "AGENT")


def _secrets(env: dict) -> list[str]:
    return [v for k, v in env.items() if v and any(m in str(k).upper() for m in _SECRET_MARKS)]


def _error_text(e: BaseException, secrets) -> str:
    """FilingsError는 상태 코드만 든 메시지, 그 밖(HttpError 포함)은 예외 종류 이름만."""
    return redact(str(e) if isinstance(e, FilingsError) else type(e).__name__, secrets)


def _issues(meta: dict, market: str) -> list[str]:
    """partial 사유: 항목 이름과 건수만. 비상장 버림·중복은 정상 필터링이라 넣지 않는다."""
    out: list[str] = []
    if meta.get("truncated"):
        out.append(f"truncated(호출 상한 {meta.get('calls', 0)})")
    for k in ("dropped_bad_date", "dropped_no_title") + (("no_cik",) if market == "US" else ()):
        if meta.get(k, 0) > 0:
            out.append(f"{k} {meta[k]}")
    for k in ("dropped_no_receipt", "mismatched"):
        if meta.get(k, 0) > 0:
            out.append(f"{k} {meta[k]}")
    return out


def _cik_map(fetch: Fetch, user_agent: str, sleep) -> dict[str, int]:
    # sec.ticker_map과 같은 표지만 재시도 sleep을 주입받기 위해 여기서 직접 부른다(빈 표·모르는 모양은 HttpError)
    return sec.parse_tickers(get_json(fetch, sec.TICKERS_URL, None, {"User-Agent": user_agent},
                                      source="sec/filings", sleep=sleep))


def run(env: dict, fetch: Fetch, conn=None, today: date | None = None, days: int = 3,
        markets: Iterable[str] = MARKETS, out: Callable[[str], None] = print,
        sleep: Callable[[float], None] | None = None) -> dict:
    """시장마다 공시 목록을 받아(conn이 있으면) filings에 넣고 ingest_runs에 남긴다. 한 시장 실패가 다른 시장을 막지 않는다."""
    if not 1 <= days <= MAX_DAYS:
        raise ValueError(f"days는 1~{MAX_DAYS}")
    sleep = sleep or time.sleep  # 기본값을 부를 때 정해 테스트가 time.sleep을 바꿔 끼울 수 있게
    today = today or datetime.now(KST).date()
    start = today - timedelta(days=days - 1)
    secrets = _secrets(env)
    wanted = {str(m).upper() for m in markets}

    def say(text: str) -> None:
        out(redact(text, secrets))

    summary = {"ok": 0, "failed": 0, "skipped": 0, "rows": 0, "partial": 0}
    jobs = {"KR": (SOURCE_KR, "OPENDART_KEY"), "US": (SOURCE_US, "SEC_USER_AGENT")}
    for market in MARKETS:
        if market not in wanted:
            continue
        source, key_name = jobs[market]
        key = env.get(key_name)
        if not key:
            say(f"키 없음 → 건너뜀: {source}")
            summary["skipped"] += 1
            continue
        try:
            run_id = store.start_run(conn, source, DATASET) if conn else None
            if market == "KR":
                rows, meta = kr_filings(fetch, key, start, today, sleep=sleep)
                kinds = " · ".join(f"{name} {meta['by_kind'].get(name, 0)}" for name in KR_KINDS.values())
                detail = f"({kinds}), 비상장 버림 {meta['dropped_unlisted']}"
            else:
                tickers = list(universe.US_STOCKS)
                rows, meta = us_filings(fetch, key, tickers, start, today,
                                        cik_map=_cik_map(fetch, key, sleep), sleep=sleep)
                forms = " · ".join(f"{f} {n}" for f, n in sorted(meta["by_form"].items()))
                detail = f"({forms or '없음'}), 대상 {len(tickers)}"
            issues = _issues(meta, market)
            note = redact("; ".join(issues), secrets) or None
            n = upsert_filings(conn, rows) if conn else len(rows)
            if conn:
                store.finish_run(conn, run_id, "partial" if issues else "success", n, note)
                conn.commit()
            summary["ok"] += 1
            summary["rows"] += n
            summary["partial"] += bool(issues)
            say(f"{source} filings: {n}건{detail}, 호출 {meta['calls']}, 기간 {start}~{today}"
                + (f", 점검: {note}" if note else "") + ("" if conn else " (저장 안 함)"))
        except Exception as e:  # noqa: BLE001 — 한 시장 실패가 다른 시장을 막지 않는다
            msg = _error_text(e, secrets)
            summary["failed"] += 1
            if conn:
                try:
                    conn.rollback()  # 시작 기록도 사라지므로 새 run으로 실패를 남긴다
                    store.finish_run(conn, store.start_run(conn, source, DATASET), "failed", 0, msg)
                    conn.commit()
                except Exception as e2:  # noqa: BLE001
                    say(f"{source} filings: ingest_runs 기록 실패({type(e2).__name__})")
            say(f"{source} filings: 실패 {msg}, 기간 {start}~{today}")
    say(f"합계: 성공 {summary['ok']}(점검 {summary['partial']}), 실패 {summary['failed']}, "
        f"건너뜀 {summary['skipped']}, {summary['rows']}건")
    return summary


def _days_arg(text: str) -> int:
    try:
        v = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError("정수여야 한다") from None
    if not 1 <= v <= MAX_DAYS:
        raise argparse.ArgumentTypeError(f"1~{MAX_DAYS} 사이여야 한다")
    return v


def _markets_arg(text: str) -> tuple[str, ...]:
    picked = tuple(dict.fromkeys(x.strip().upper() for x in text.split(",") if x.strip()))
    if not picked or any(m not in MARKETS for m in picked):
        raise argparse.ArgumentTypeError("KR,US 중에서 쉼표로 고른다")
    return picked


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m quant.ingest.filings",
                                 description="OpenDART 공시 목록·SEC 제출 목록을 filings 표에 넣는다(매일 수집과 별개).")
    ap.add_argument("--days", type=_days_arg, default=3,
                    help=f"받을 기간(일, 1~{MAX_DAYS}): KST 오늘-(days-1) ~ 오늘. 기본 3")
    ap.add_argument("--markets", type=_markets_arg, default=MARKETS,
                    help="쉼표 구분 시장 KR,US(기본 둘 다). KR은 OPENDART_KEY, US는 SEC_USER_AGENT가 있어야 돈다")
    a = ap.parse_args(argv)
    env = dict(os.environ)
    out = functools.partial(print, flush=True)
    conn = None
    if env.get("DATABASE_URL"):
        try:
            import psycopg
            conn = psycopg.connect(env["DATABASE_URL"])
        except Exception as e:  # noqa: BLE001 — 메시지에 접속 문자열이 들 수 있어 종류만
            out(f"DB 연결 실패({type(e).__name__})")
            return 1
    else:
        out("DATABASE_URL 없음 → 저장 없이 건수만 확인")
    try:
        s = run(env, requests_fetch(), conn, days=a.days, markets=a.markets, out=out)
    finally:
        if conn:
            conn.close()
    return 1 if s["failed"] > 0 and s["ok"] == 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
