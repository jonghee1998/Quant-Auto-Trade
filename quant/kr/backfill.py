"""한국 전 종목 일별 시세 백필: python -m quant.kr.backfill --months 12

공공데이터포털(금융위원회 주식시세)은 날짜를 주면 그날 거래된 모든 종목을 준다 — 지금은 사라진 종목도 그날 줄에 있다(생존 편향 없음, #92).
2020-01부터 한 달에 파일 하나(R2 `kr/px/YYYY-MM.parquet`). 이미 받은 달은 건너뛴다(이번 달은 다시 받는다).
가격은 수정 전 값이다. 액면분할·증자는 포털이 주는 등락률(fltRt, 기준가 대비)로 바로잡는다 → `ret`.
필요한 Secrets: DATA_GO_KR_KEY, R2_*. 로그에는 건수만 남긴다(종목 이름·코드 없음).
"""
from __future__ import annotations

import argparse
import os
import time
from datetime import date, timedelta

import pandas as pd

from quant.dl.store import R2, configured
from quant.ingest.http import Fetch, HttpError, get_json, requests_fetch
from quant.ingest.sources import KR_ENDPOINTS, _num, kr_service_key

START = date(2020, 1, 1)
COLS = ["date", "code", "isin", "name", "market", "open", "high", "low", "close", "chg", "ret", "volume", "value", "shares", "mcap"]


def day_rows(fetch: Fetch, d: date, key: str, page_size: int = 3000) -> list[dict]:
    """하루치 전 종목. 휴장일이면 빈 목록."""
    rows, page = [], 1
    while True:
        data = get_json(fetch, KR_ENDPOINTS["stock"], {"serviceKey": kr_service_key(key), "resultType": "json", "numOfRows": page_size,
                                                        "pageNo": page, "basDt": d.strftime("%Y%m%d")}, source="data.go.kr/stock")
        body = (data.get("response") or {}).get("body") or {}
        items = (body.get("items") or {}).get("item") or []
        if isinstance(items, dict):
            items = [items]
        for it in items:
            close = _num(it.get("clpr"))
            if close is None or close <= 0:
                continue
            flt = _num(it.get("fltRt"))
            rows.append({"date": d.isoformat(), "code": it.get("srtnCd"), "isin": it.get("isinCd"), "name": it.get("itmsNm"), "market": it.get("mrktCtg"),
                         "open": _num(it.get("mkp")), "high": _num(it.get("hipr")), "low": _num(it.get("lopr")), "close": close,
                         "chg": _num(it.get("vs")), "ret": None if flt is None else flt / 100.0, "volume": _num(it.get("trqu")),
                         "value": _num(it.get("trPrc")), "shares": _num(it.get("lstgStCnt")), "mcap": _num(it.get("mrktTotAmt"))})
        total = int(body.get("totalCount") or 0)
        if page * page_size >= total or not items:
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


def fetch_month(fetch: Fetch, ym: str, key: str, last: date, sleep=time.sleep) -> pd.DataFrame:
    rows = []
    for d in month_days(ym, last):
        rows += day_rows(fetch, d, key)
        sleep(0.15)
    return pd.DataFrame(rows, columns=COLS)


def summarize(manifest: dict) -> dict:
    """달별 요약(건수만): 거래일·종목 수·줄 수."""
    ms = sorted(k for k in manifest if len(k) == 7)
    return {"months": len(ms), "first": ms[0] if ms else None, "last": ms[-1] if ms else None,
            "rows": int(sum(manifest[m]["rows"] for m in ms)), "days": int(sum(manifest[m]["days"] for m in ms)),
            "codes_first_month": manifest[ms[0]]["codes"] if ms else 0, "codes_last_month": manifest[ms[-1]]["codes"] if ms else 0}


def run(fetch: Fetch, store, key: str, today: date, limit: int, log=print, sleep=time.sleep) -> dict:
    manifest = store.get_json("kr/px/manifest.json", {}) or {}
    last = today - timedelta(days=1)                       # 포털은 다음 날 오후에 반영 — 어제까지만
    this_month = f"{last.year:04d}-{last.month:02d}"
    todo = [m for m in months(START, last) if m not in manifest or m == this_month]
    done = 0
    for ym in todo[:limit]:
        try:
            df = fetch_month(fetch, ym, key, last, sleep)
        except HttpError as e:
            log(f"{ym}: 실패({type(e).__name__}) — 멈춤, 다시 실행하면 이어서 한다")
            break
        if df.empty:
            log(f"{ym}: 자료 없음")
            continue
        store.put_frame(f"kr/px/{ym}.parquet", df)
        manifest[ym] = {"rows": int(len(df)), "days": int(df["date"].nunique()), "codes": int(df["code"].nunique()),
                        "ret_missing": float(df["ret"].isna().mean())}
        store.put_json("kr/px/manifest.json", manifest)
        done += 1
        log(f"{ym}: 거래일 {manifest[ym]['days']} · 종목 {manifest[ym]['codes']} · 줄 {manifest[ym]['rows']}")
    s = summarize(manifest)
    log(f"요약: {s} · 이번에 받은 달 {done} · 남은 달 {max(len(todo) - done, 0)}")
    return {**s, "done": done, "left": max(len(todo) - done, 0)}


def ledger_hook(store, log=print) -> None:
    """주문 없는 장부(설계 #172)를 이 작업에 얹는다 — `.github/`를 고치지 않고 평일마다 한 번 확인된다.
    적을 차례가 아니면 아무것도 읽지 않고 돌아온다. 장부가 실패해도 시세 백필 결과는 그대로다(로그에는 오류 종류만 남긴다)."""
    try:
        from . import ledger
        ledger.record_due(store, log=log, commit=os.environ.get("GITHUB_SHA", "")[:7])
    except Exception as e:  # noqa: BLE001
        log(f"장부: 실패({type(e).__name__}) — 다음 실행에서 다시 시도")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--months", type=int, default=12, help="이번에 받을 달 수")
    a = ap.parse_args()
    key = os.environ.get("DATA_GO_KR_KEY")
    if not key or not configured():
        print("DATA_GO_KR_KEY 또는 R2 키 없음 → 건너뜀")
        return 0
    store = R2()
    run(requests_fetch(), store, key, date.today(), a.months)
    ledger_hook(store)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
