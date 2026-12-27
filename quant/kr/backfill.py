"""한국 전 종목 일별 시세 백필: python -m quant.kr.backfill --months 12

공공데이터포털(금융위원회 주식시세)은 날짜를 주면 그날 거래된 모든 종목을 준다 — 지금은 사라진 종목도 그날 줄에 있다(생존 편향 없음, #92).
2020-01부터 한 달에 파일 하나(R2 `kr/px/YYYY-MM.parquet`). 이번 달은 늘 다시 받고, 끝난 달은 월말 + 10일까지 물어본 기록(manifest의 asked_through)이
생길 때까지 다시 받아 확정한다 — 확정된 달만 건너뛴다. 저장된 날이 새 응답에 없으면 덮어쓰지 않는다. 실패가 하나라도 있으면 종료 코드 1이다.
가격은 수정 전 값이다. 액면분할·증자는 포털이 주는 등락률(fltRt, 기준가 대비)로 바로잡는다 → `ret`.
필요한 Secrets: DATA_GO_KR_KEY(없으면 시세만 건너뛰고 장부는 확인), R2_*(없으면 종료 코드 1). 로그에는 건수만 남긴다(종목 이름·코드 없음).
"""
from __future__ import annotations

import argparse
import math
import os
import time
from datetime import date, timedelta

import pandas as pd

from quant.dl.store import R2, configured
from quant.ingest.http import Fetch, HttpError, get_json, requests_fetch
from quant.ingest.sources import KR_ENDPOINTS, _num, kr_page, kr_service_key
from quant.kr_calendar import kr_sessions

START = date(2020, 1, 1)
SETTLE_DAYS = 10            # 끝난 달은 월말 + 10일까지 물어봐야 확정(포털 반영 지연·예약 실행이 없는 주말)
FIELD_FROM = "2026-11"      # 이 달부터는 asked_through가 없는 기록도 다시 받는다(그 앞의 예전 기록·KRX 기록은 확정으로 본다)
MANIFEST = "kr/px/manifest.json"
COLS = ["date", "code", "isin", "name", "market", "open", "high", "low", "close", "chg", "ret", "volume", "value", "shares", "mcap"]


def day_rows(fetch: Fetch, d: date, key: str, page_size: int = 3000) -> list[dict]:
    """하루치 전 종목. 휴장일이면 빈 목록. 오류 응답·잘린 목록·요청한 날과 다른 기준일은 HttpError."""
    rows, page, total = [], 1, None
    asked = d.strftime("%Y%m%d")
    while True:
        data = get_json(fetch, KR_ENDPOINTS["stock"], {"serviceKey": kr_service_key(key), "resultType": "json", "numOfRows": page_size,
                                                        "pageNo": page, "basDt": asked}, source="data.go.kr/stock")
        items, page_total = kr_page(data, "data.go.kr/stock", page, page_size, total)
        total = page_total if page == 1 else total
        for it in items:
            if "basDt" in it and str(it["basDt"]) != asked:
                raise HttpError(f"data.go.kr/stock: {d.isoformat()} 응답에 다른 날의 줄이 있음")
            close = _num(it.get("clpr"))
            if close is None or close <= 0:
                continue
            flt = _num(it.get("fltRt"))
            rows.append({"date": d.isoformat(), "code": it.get("srtnCd"), "isin": it.get("isinCd"), "name": it.get("itmsNm"), "market": it.get("mrktCtg"),
                         "open": _num(it.get("mkp")), "high": _num(it.get("hipr")), "low": _num(it.get("lopr")), "close": close,
                         "chg": _num(it.get("vs")), "ret": None if flt is None else flt / 100.0, "volume": _num(it.get("trqu")),
                         "value": _num(it.get("trPrc")), "shares": _num(it.get("lstgStCnt")), "mcap": _num(it.get("mrktTotAmt"))})
        if page * page_size >= total:
            return rows
        page += 1


def months(start: date, end: date) -> list[str]:
    out, y, m = [], start.year, start.month
    while (y, m) <= (end.year, end.month):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def month_days(ym: str, last: date) -> list[date]:
    y, m = int(ym[:4]), int(ym[5:])
    d, out = date(y, m, 1), []
    while d.month == m and d <= last:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def month_end(ym: str) -> date:
    """그 달의 마지막 달력 날짜."""
    y, m = int(ym[:4]), int(ym[5:])
    return date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)


def asked_through(entry) -> date | None:
    """그 달을 받은 실행이 물어볼 수 있던 마지막 날. 기록이 dict가 아니거나 값이 없거나 날짜로 못 읽으면 None."""
    v = entry.get("asked_through") if isinstance(entry, dict) else None
    try:
        return date.fromisoformat(v) if isinstance(v, str) else None
    except ValueError:
        return None


def is_settled(ym: str, asked: date) -> bool:
    return asked >= month_end(ym) + timedelta(days=SETTLE_DAYS)


def needs_fetch(ym: str, manifest: dict, this_month: str) -> bool:
    """이번 달과 아직 확정되지 않은 달은 True. 읽을 수 없는 기록은 확정으로 치지 않는다."""
    if ym not in manifest or ym == this_month:
        return True
    entry = manifest[ym]
    if not isinstance(entry, dict):
        return True
    if "asked_through" not in entry:
        return ym >= FIELD_FROM
    asked = asked_through(entry)
    return asked is None or not is_settled(ym, asked)


def fetch_month(fetch: Fetch, ym: str, key: str, last: date, sleep=time.sleep) -> pd.DataFrame:
    rows = []
    for d in month_days(ym, last):
        rows += day_rows(fetch, d, key)
        sleep(0.15)
    return pd.DataFrame(rows, columns=COLS)


def _counts(entry) -> dict | None:
    """manifest 달 기록의 건수. dict가 아니거나 rows·days·codes 가운데 하나라도 셀 수 있는 수가 아니면 None."""
    if not isinstance(entry, dict):
        return None
    out = {}
    for k in ("rows", "days", "codes"):
        v = entry.get(k)
        if not isinstance(v, int) and not (isinstance(v, float) and math.isfinite(v)):
            return None
        out[k] = int(v)
    return out


def summarize(manifest: dict) -> dict:
    """달별 요약(건수만): 거래일·종목 수·줄 수. 읽을 수 없는 달 기록은 합계에 넣지 않는다."""
    c = {m: n for m, n in ((m, _counts(manifest[m])) for m in sorted(manifest) if len(m) == 7) if n is not None}
    ms = list(c)
    return {"months": len(ms), "first": ms[0] if ms else None, "last": ms[-1] if ms else None,
            "rows": sum(n["rows"] for n in c.values()), "days": sum(n["days"] for n in c.values()),
            "codes_first_month": c[ms[0]]["codes"] if ms else 0, "codes_last_month": c[ms[-1]]["codes"] if ms else 0}


def _warn_missing_sessions(ym: str, have: set[str], log) -> None:
    """확정된 달에 거래일인데 자료가 없는 날의 건수만 경고한다(달력이 틀릴 수 있어 실패로 치지 않는다)."""
    try:
        sessions = kr_sessions(date(int(ym[:4]), int(ym[5:]), 1), month_end(ym))
    except ValueError:                                     # 달력 지원 범위 밖
        return
    n = sum(d.isoformat() not in have for d in sessions)
    if n:
        log(f"{ym}: 경고 — 거래일인데 자료 없는 날 {n}일(휴장일 달력 기준)")


def _take_month(fetch: Fetch, store, key: str, ym: str, last: date, is_current: bool, manifest: dict, log, sleep) -> str:
    """한 달을 받아 저장한다 → 'saved' · 'empty'(이번 달 자료 없음, 정상) · 'failed'(저장하지 않음). 오류는 예외 그대로."""
    df = fetch_month(fetch, ym, key, last, sleep)
    path = f"kr/px/{ym}.parquet"
    have, stored = set(df["date"]), store.get_frame(path)
    if stored is not None:
        lost = {str(d)[:10] for d in stored["date"]} - have
        if lost:
            log(f"{ym}: 이전에 있던 날 {len(lost)}일이 새 응답에 없음 - 덮어쓰지 않음")
            return "failed"
    if df.empty:
        if is_current and stored is None:                  # 월초 휴일·반영 지연
            log(f"{ym}: 자료 없음")
            return "empty"
        log(f"{ym}: 실패(달 전체가 빈 응답) — 저장하지 않음")
        return "failed"
    entry = {"rows": int(len(df)), "days": len(have), "codes": int(df["code"].nunique()),
             "ret_missing": float(df["ret"].isna().mean()), "asked_through": last.isoformat()}
    store.put_frame(path, df)
    store.put_json(MANIFEST, {**manifest, ym: entry})
    manifest[ym] = entry                                   # 저장이 끝난 뒤에만 받은 달로 친다
    log(f"{ym}: 거래일 {entry['days']} · 종목 {entry['codes']} · 줄 {entry['rows']}")
    if is_settled(ym, last):
        _warn_missing_sessions(ym, have, log)
    return "saved"


def run(fetch: Fetch, store, key: str, today: date, limit: int, log=print, sleep=time.sleep) -> dict:
    """확정되지 않은 달을 오래된 순으로 받는다. 이번 달은 limit과 상관없이 맨 마지막에 늘 받고(한 칸을 먼저 뗀다), 막힌 달은 limit을 쓰지 않는다.
    failed: 오류로 멈춤·덮어쓰기 보호·지난 달 빈 응답이 하나라도 있으면 True. 예외는 밖으로 내보내지 않는다."""
    why = "dict 아님"
    try:
        manifest = store.get_json(MANIFEST, {})
    except Exception as e:  # noqa: BLE001
        manifest, why = None, type(e).__name__
    if not isinstance(manifest, dict):                     # 모르는 목록을 빈 목록으로 보고 덮어쓰지 않는다
        log(f"시세 목록 읽기 실패({why})")
        return {**summarize({}), "failed": True, "done": 0, "left": 0}
    manifest = dict(manifest)
    last = today - timedelta(days=1)                       # 포털은 다음 날 오후에 반영 — 어제까지만
    this_month = f"{last.year:04d}-{last.month:02d}"
    todo = [m for m in months(START, last) if needs_fetch(m, manifest, this_month)]
    done, failed, halted = 0, False, False

    def attempt(ym: str) -> str:
        try:
            return _take_month(fetch, store, key, ym, last, ym == this_month, manifest, log, sleep)
        except HttpError as e:
            log(f"{ym}: 실패({type(e).__name__}) — 멈춤, 다시 실행하면 이어서 한다")
            return "http"
        except Exception as e:  # noqa: BLE001 — 응답 모양·R2 오류. 메시지에 본문이 섞일 수 있어 종류만 남긴다
            log(f"{ym}: 실패({type(e).__name__}) — 멈춤")
            return "error"

    for ym in [m for m in todo if m != this_month]:
        if done >= max(limit - 1, 0):
            break
        got = attempt(ym)
        done += got == "saved"
        failed = failed or got != "saved"
        if got in ("http", "error"):                       # 같은 오류를 달마다 되풀이하지 않는다. 포털 오류면 이번 달은 한 번 시도한다
            halted = got == "error"
            break
    if this_month in todo and not halted:
        got = attempt(this_month)
        done += got == "saved"
        failed = failed or got not in ("saved", "empty")
    s, left = summarize(manifest), max(len(todo) - done, 0)
    log(f"요약: {s} · 이번에 받은 달 {done} · 남은 달 {left}")
    return {**s, "done": done, "left": left, "failed": failed}


def ledger_hook(store, log=print) -> bool:
    """주문 없는 장부(설계 #172)를 이 작업에 얹는다 — `.github/`를 고치지 않고 평일마다 한 번 확인된다.
    적을 차례가 아니면 아무것도 읽지 않고 돌아온다. 장부가 실패해도 시세 백필 결과는 그대로다(로그에는 오류 종류만 남긴다).
    예외를 잡았거나 월말에서 20일이 넘도록 못 적은 달이 있으면 False(종료 코드 1로 이어진다). 그 안의 기다림은 정상이다."""
    try:
        from . import ledger
        ledger.record_due(store, log=log, commit=os.environ.get("GITHUB_SHA", "")[:7])
        late = ledger.overdue(store)
        if late:
            log(f"장부: {late} — 월말에서 {ledger.OVERDUE_DAYS}일이 넘도록 못 적음")
        return not late
    except Exception as e:  # noqa: BLE001
        log(f"장부: 실패({type(e).__name__}) — 다음 실행에서 다시 시도")
        return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--months", type=int, default=12, help="이번에 받을 달 수")
    a = ap.parse_args()
    if not configured():                                   # 설정 없음을 성공으로 치지 않는다
        print("R2 키 없음 → 장부를 적지 못함")
        return 1
    key, store, failed = os.environ.get("DATA_GO_KR_KEY"), R2(), False
    if key:
        failed = run(requests_fetch(), store, key, date.today(), a.months)["failed"]
    else:
        print("DATA_GO_KR_KEY 없음 → 시세 받기 건너뜀")
    ledger_ok = ledger_hook(store)                         # 시세를 못 받았어도 장부는 확인한다
    return 1 if failed or not ledger_ok else 0


if __name__ == "__main__":
    raise SystemExit(main())
