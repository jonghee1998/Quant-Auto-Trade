"""한국은행 ECOS 통계(기준금리·국고채 3년·원/달러·소비자물가)를 macro_series용 행으로 바꾼다.

출처: ECOS `StatisticSearch` — https://ecos.bok.or.kr/api/StatisticSearch/{키}/json/kr/{시작}/{끝}/{통계표}/{주기}/{시작일}/{종료일}/{항목}
키는 `ECOS_API_KEY`(독립 명령이 환경변수에서 읽어 넘긴다). 키가 URL 경로에 들어가므로 URL·HttpError 메시지·응답 본문은 로그에 쓰지 않는다.
EcosError에는 응답 코드(모양이 맞을 때만) 또는 고정 문구만 담는다(MESSAGE·키·URL 없음).
읽기 규칙: 총 건수를 못 읽거나, 둘째 묶음부터 INFO-200·총 건수 0·줄어든 총 건수·모자란 줄 수면 '목록이 잘림'·'응답 형식'으로 실패한다(호출 상한 잘림은 partial).

통계표·항목 코드는 틀릴 수 있다 — 첫 실행에서 계열별 건수로 확인한다(0건이면 코드를 의심).

계열 이름은 기존 FRED 계열(DEXKOUS 등)과 겹치지 않게 KR_ 접두어를 쓴다.

미래 데이터 금지(고정 규칙이라 같은 값을 다시 받아도 같은 키):
- 일(D): ref_date = 기준일, release_date = ref_date + 1일.
- 월(M): ref_date = 그 달 1일, release_date = 다음 달 1일 + 14일(보수적).
월 계열은 발표가 다음 달 중순쯤이라 days가 작아도 최근 MONTHLY_LOOKBACK개월을 늘 다시 받는다.

네트워크는 주입된 Fetch로만 한다.
"""
from __future__ import annotations

import argparse
import functools
import math
import os
import re
import time
from datetime import date, datetime, timedelta
from typing import Callable, Iterable
from urllib.parse import quote
from zoneinfo import ZoneInfo

from .http import Fetch, get_json, redact, requests_fetch
from . import store

BASE_URL = "https://ecos.bok.or.kr/api/StatisticSearch"
SOURCE = "ecos"
MONTHLY_LOOKBACK = 3  # 월 계열은 시작 달에서 이만큼 앞의 달부터 받는다

# 이름 → (통계표코드, 주기 D|M, 항목코드, 설명)
SERIES: dict[str, tuple[str, str, str, str]] = {
    "KR_BASE_RATE": ("722Y001", "D", "0101000", "한국은행 기준금리 %"),
    "KR_KTB3Y": ("817Y002", "D", "010200000", "국고채 3년 %"),
    "KR_USDKRW": ("731Y001", "D", "0000001", "원/미국달러 매매기준율"),
    "KR_CPI": ("901Y009", "M", "0", "소비자물가지수 총지수"),
}


class EcosError(RuntimeError):
    """메시지에는 응답 코드 또는 고정 문구만 담는다."""


_CODE_RE = re.compile(r"[A-Z]{2,10}-[0-9]{1,4}")


def _parse_total(v) -> int:
    """list_total_count: 0 이상의 정수 또는 숫자 문자열만. 그 밖은 응답 형식 오류."""
    if isinstance(v, bool):
        raise EcosError("응답 형식")
    if isinstance(v, int):
        n = v
    elif isinstance(v, str) and v.isascii() and v.isdigit():
        n = int(v)
    else:
        raise EcosError("응답 형식")
    if n < 0:
        raise EcosError("응답 형식")
    return n


def _add_months(d: date, n: int) -> date:
    idx = d.year * 12 + (d.month - 1) + n
    return date(idx // 12, idx % 12 + 1, 1)


def release_for(cycle: str, ref: date) -> tuple[date, date]:
    """(ref_date, release_date). D: ref+1일. M: ref는 그 달 1일, 발표는 다음 달 1일+14일."""
    if cycle == "D":
        return ref, ref + timedelta(days=1)
    if cycle == "M":
        first = ref.replace(day=1)
        return first, _add_months(first, 1) + timedelta(days=14)
    raise ValueError(f"주기는 D 또는 M: {cycle}")


def period_for(cycle: str, start: date, end: date) -> tuple[str, str]:
    if cycle == "D":
        return start.strftime("%Y%m%d"), end.strftime("%Y%m%d")
    if cycle == "M":
        return _add_months(start, -MONTHLY_LOOKBACK).strftime("%Y%m"), end.strftime("%Y%m")
    raise ValueError(f"주기는 D 또는 M: {cycle}")


def _parse_time(cycle: str, text) -> date | None:
    s = str(text or "").strip()
    fmt, n = ("%Y%m%d", 8) if cycle == "D" else ("%Y%m", 6)
    if len(s) != n or not s.isdigit():
        return None
    try:
        return datetime.strptime(s, fmt).date()
    except ValueError:
        return None


def _parse_value(text) -> float | None:
    try:
        v = float(str(text).strip().replace(",", ""))
    except ValueError:
        return None
    return v if math.isfinite(v) else None


def fetch_series(fetch: Fetch, key: str, name: str, start: date, end: date, *, page_size: int = 1000,
                 max_calls: int = 20, retries: int = 2,
                 sleep: Callable[[float], None] = time.sleep) -> tuple[list[dict], dict]:
    """계열 하나의 값을 받아 macro_series 행으로 바꾼다."""
    if name not in SERIES:
        raise ValueError(f"모르는 계열: {name}")
    if start > end:
        raise ValueError("기간은 시작 ≤ 끝이어야 한다")
    stat, cycle, item, _ = SERIES[name]
    p_start, p_end = period_for(cycle, start, end)
    meta: dict = {"calls": 0, "rows": 0, "truncated": False, "dropped_bad_value": 0, "dropped_bad_date": 0,
                  "dropped_future": 0, "duplicates": 0, "period": (p_start, p_end)}
    rows: list[dict] = []
    seen: set[date] = set()
    safe_key = quote(key, safe="")
    first, total = 1, 1
    prev_total, raw = 0, 0  # 앞 응답의 총 건수, 받은 원본 줄 수(버린 줄·중복 포함)
    while first <= total:
        if meta["calls"] >= max_calls:
            meta["truncated"] = True
            break
        last = first + page_size - 1
        url = f"{BASE_URL}/{safe_key}/json/kr/{first}/{last}/{stat}/{cycle}/{p_start}/{p_end}/{item}"
        meta["calls"] += 1
        data = get_json(fetch, url, None, None, source="ecos", retries=retries, sleep=sleep)
        if not isinstance(data, dict):
            raise EcosError("응답 형식")
        result = data.get("RESULT")
        body = data.get("StatisticSearch")
        is_first = first == 1
        if isinstance(result, dict) and not isinstance(body, dict):
            code = result.get("CODE")
            if code == "INFO-200":
                if is_first:
                    break
                raise EcosError("목록이 잘림")
            if isinstance(code, str) and _CODE_RE.fullmatch(code):
                raise EcosError(f"ecos {code}")
            raise EcosError("ecos 코드 형식 밖")
        if not isinstance(body, dict):
            raise EcosError("응답 형식")
        total = _parse_total(body.get("list_total_count"))
        if not is_first and total < prev_total:  # 둘째 묶음부터 총 건수가 줄거나 0이면 잘린 목록
            raise EcosError("목록이 잘림")
        prev_total = total
        items = body.get("row")
        if total >= 1:
            if not isinstance(items, list) or not items or not all(isinstance(x, dict) for x in items):
                raise EcosError("응답 형식")
        elif not is_first:
            raise EcosError("목록이 잘림")
        elif items not in (None, []):
            raise EcosError("응답 형식")
        raw += len(items or [])
        for it in items or []:
            ref = _parse_time(cycle, it.get("TIME"))
            if ref is None:
                meta["dropped_bad_date"] += 1
                continue
            value = _parse_value(it.get("DATA_VALUE"))
            if value is None:
                meta["dropped_bad_value"] += 1
                continue
            ref, rel = release_for(cycle, ref)
            if ref > end:
                meta["dropped_future"] += 1
                continue
            if ref in seen:
                meta["duplicates"] += 1
                continue
            seen.add(ref)
            rows.append({"series": name, "ref_date": ref.isoformat(), "release_date": rel.isoformat(),
                         "value": value, "source": SOURCE})
        first = last + 1
    if not meta["truncated"] and raw < prev_total:
        raise EcosError("목록이 잘림")
    meta["rows"] = len(rows)
    return rows, meta


# ── 독립 명령: python -m quant.ingest.ecos ─────────────────────────────────────
# 공개 로그 규칙: 출력·ingest_runs.error에는 계열 이름·건수·호출 수·기간·점검 항목·응답 코드·예외 종류 이름만.
# 값·키·URL(키가 경로에 든다)·HttpError 메시지·응답 본문은 쓰지 않는다. 모든 출력은 redact를 한 번 더 거친다.
KST = ZoneInfo("Asia/Seoul")
KEY_ENV = "ECOS_API_KEY"
MAX_DAYS = 4000
DEFAULT_DAYS = 10
_SECRET_MARKS = ("KEY", "TOKEN", "SECRET", "DATABASE_URL", "AGENT")


def _secrets(env: dict) -> list[str]:
    return [v for k, v in env.items() if v and any(m in str(k).upper() for m in _SECRET_MARKS)]


def _error_text(e: BaseException, secrets) -> str:
    """EcosError는 응답 코드만 든 메시지, 그 밖(HttpError 포함)은 예외 종류 이름만."""
    return redact(str(e) if isinstance(e, EcosError) else type(e).__name__, secrets)


def _issues(meta: dict) -> list[str]:
    """partial 사유: 항목 이름과 건수만. 0건은 'no_rows'. 같은 날 중복은 정상 정리라 넣지 않는다."""
    out: list[str] = []
    if meta.get("truncated"):
        out.append(f"truncated(호출 상한 {meta.get('calls', 0)})")
    for k in ("dropped_bad_value", "dropped_bad_date", "dropped_future"):
        if meta.get(k, 0) > 0:
            out.append(f"{k} {meta[k]}")
    if meta.get("rows", 0) == 0:
        out.append("no_rows")
    return out


def run(env: dict, fetch: Fetch, conn=None, today: date | None = None, days: int = DEFAULT_DAYS,
        series: Iterable[str] = tuple(SERIES), out: Callable[[str], None] = print,
        sleep: Callable[[float], None] | None = None) -> dict:
    """계열마다 값을 받아(conn이 있으면) macro_series에 넣고 ingest_runs에 남긴다. 한 계열 실패가 다른 계열을 막지 않는다."""
    if not 1 <= days <= MAX_DAYS:
        raise ValueError(f"days는 1~{MAX_DAYS}")
    names = list(dict.fromkeys(series))
    unknown = [n for n in names if n not in SERIES]
    if unknown:
        raise ValueError("모르는 계열")
    sleep = sleep or time.sleep  # 기본값을 부를 때 정해 테스트가 time.sleep을 바꿔 끼울 수 있게
    today = today or datetime.now(KST).date()
    start = today - timedelta(days=days - 1)
    secrets = _secrets(env)

    def say(text: str) -> None:
        out(redact(text, secrets))

    summary = {"ok": 0, "failed": 0, "skipped": 0, "rows": 0, "partial": 0}
    key = env.get(KEY_ENV)
    if not key:
        say(f"키 없음 → 건너뜀: {SOURCE}")
        summary["skipped"] = len(names)
        return summary
    for name in names:
        dataset = f"macro:{name}"
        p_start, p_end = period_for(SERIES[name][1], start, today)
        try:
            run_id = store.start_run(conn, SOURCE, dataset) if conn else None
            rows, meta = fetch_series(fetch, key, name, start, today, sleep=sleep)
            p_start, p_end = meta["period"]
            issues = _issues(meta)
            note = redact("; ".join(issues), secrets) or None
            n = store.upsert_macro(conn, rows) if conn else len(rows)
            if conn:
                store.finish_run(conn, run_id, "partial" if issues else "success", n, note)
                conn.commit()
            summary["ok"] += 1
            summary["rows"] += n
            summary["partial"] += bool(issues)
            say(f"{SOURCE} {name}: {n}건, 호출 {meta['calls']}, 기간 {p_start}~{p_end}"
                + (f", 점검: {note}" if note else "") + ("" if conn else " (저장 안 함)"))
        except Exception as e:  # noqa: BLE001 — 한 계열 실패가 다른 계열을 막지 않는다
            msg = _error_text(e, secrets)
            summary["failed"] += 1
            if conn:
                try:
                    conn.rollback()  # 시작 기록도 사라지므로 새 run으로 실패를 남긴다
                    store.finish_run(conn, store.start_run(conn, SOURCE, dataset), "failed", 0, msg)
                    conn.commit()
                except Exception as e2:  # noqa: BLE001
                    say(f"{SOURCE} {name}: ingest_runs 기록 실패({type(e2).__name__})")
            say(f"{SOURCE} {name}: 실패 {msg}, 기간 {p_start}~{p_end}")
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


def _series_arg(text: str) -> tuple[str, ...]:
    picked = tuple(dict.fromkeys(x.strip().upper() for x in text.split(",") if x.strip()))
    if not picked or any(s not in SERIES for s in picked):
        raise argparse.ArgumentTypeError(f"{','.join(SERIES)} 중에서 쉼표로 고른다")
    return picked


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m quant.ingest.ecos",
                                 description="한국은행 ECOS 통계를 macro_series 표에 넣는다(매일 수집과 별개).")
    ap.add_argument("--days", type=_days_arg, default=DEFAULT_DAYS,
                    help=f"받을 기간(일, 1~{MAX_DAYS}): KST 오늘-(days-1) ~ 오늘. 월 계열은 "
                         f"{MONTHLY_LOOKBACK}개월 앞까지 넓혀 받는다. 기본 {DEFAULT_DAYS}")
    ap.add_argument("--series", type=_series_arg, default=tuple(SERIES),
                    help=f"쉼표 구분 계열(기본 전체): {','.join(SERIES)}")
    a = ap.parse_args(argv)
    env = dict(os.environ)
    out = functools.partial(print, flush=True)
    if not os.environ.get("ECOS_API_KEY"):  # = KEY_ENV. 키가 없으면 DB에도 붙지 않고 한 줄만
        out(f"키 없음 → 건너뜀: {SOURCE}")
        return 0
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
        s = run(env, requests_fetch(), conn, days=a.days, series=a.series, out=out)
    finally:
        if conn:
            conn.close()
    return 1 if s["failed"] > 0 and s["ok"] == 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
