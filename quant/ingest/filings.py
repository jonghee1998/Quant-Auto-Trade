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

import time
from datetime import date, datetime, time as dtime
from typing import Callable, Iterable
from zoneinfo import ZoneInfo

from .http import Fetch, get_json
from . import sec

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


class FilingsError(RuntimeError):
    """메시지에는 상태 코드만 담는다(응답 message·키·URL 없음)."""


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
        page, total = 1, 1
        while page <= total:
            if meta["calls"] >= max_calls:
                meta["truncated"] = True
                break
            meta["calls"] += 1
            data = get_json(fetch, DART_LIST_URL,
                            {"crtfc_key": key, "bgn_de": bgn, "end_de": fin, "pblntf_ty": ty, "page_no": page,
                             "page_count": PAGE_COUNT, "sort": "date", "sort_mth": "asc"},
                            source="opendart/filings", retries=retries, sleep=sleep)
            st = str(data.get("status")) if isinstance(data, dict) else "None"
            if st == "013":
                break
            if st != "000":
                # STOP_STATUSES(키·권한·한도)를 포함한 모든 비정상 상태: 남은 호출을 멈추고 상태 코드만 올린다
                raise FilingsError(f"opendart status {st}")
            try:
                total = int(data.get("total_page") or 0)
            except (TypeError, ValueError):
                total = 0
            for it in data.get("list") or []:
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
            page += 1
        if meta["truncated"]:
            break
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
    meta: dict = {"calls": 0, "rows": 0, "no_cik": 0, "dropped_bad_date": 0, "duplicates": 0, "by_form": {}}
    rows: list[dict] = []
    seen: set[str] = set()
    for raw in tickers:
        ticker = str(raw).strip().upper()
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
        recent = (filings.get("recent") if isinstance(filings, dict) else None) or {}
        acc = recent.get("accessionNumber") or []
        days = recent.get("filingDate") or []
        forms = recent.get("form") or []
        descs = recent.get("primaryDocDescription")
        n = min(len(acc), len(days), len(forms), *([len(descs)] if descs is not None else []))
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
