"""2010~2019 한국 전 종목 일별 시세 백필(KRX OPEN API): python -m quant.kr.krx_backfill --months 24

지금 쓰는 공공데이터포털 자료는 2020-01부터다. 한국 종목 실험(1~4차)의 가장 큰 약점이 '3.5년·내린 장 하나'였으므로,
2010~2019(오른 장·2011·2018 하락 포함)를 같은 형식으로 채워 같은 규칙을 다른 장세에서 한 번에 잰다(판정 #140·#149의 다음 할 일).

- 출력은 공공데이터포털 백필과 같은 열·같은 자리(R2 `kr/px/YYYY-MM.parquet`) → `quant.kr.run.load_all`이 그대로 읽는다.
- 겹치는 달(2020-01~)은 건드리지 않는다(출처가 섞이지 않게). manifest에 출처를 적는다.
- 사라진 종목 포함(KRX는 그날 상장돼 있던 종목 전부를 준다) → 생존 편향 없음.
- 필요한 Secrets: KRX_API_KEY, R2_*. 로그·manifest에는 건수만 남긴다(종목 이름·코드 없음).
- 약관: 비상업적 이용만, 자료 재배포 금지 → 원자료는 R2에만.
"""
from __future__ import annotations

import argparse
import os
import time
from datetime import date, timedelta

import pandas as pd

from quant.dl.store import R2, configured
from quant.ingest.http import Fetch, HttpError, requests_fetch
from quant.ingest.krx import FIRST, MARKETS, day_rows, probe

from .backfill import COLS, month_days, months

END = date(2019, 12, 31)      # 2020-01부터는 공공데이터포털 백필이 맡는다
SOURCE = "krx"


def fetch_month(fetch: Fetch, ym: str, key: str, sleep=time.sleep) -> pd.DataFrame:
    """한 달치 두 시장. 휴장일은 빈 응답으로 와서 저절로 빠진다."""
    rows = []
    for d in month_days(ym, END):
        if d < FIRST:
            continue
        per = {}
        for market in MARKETS:
            per[market] = day_rows(fetch, market, d, key)
            sleep(0.12)
        if any(per.values()) and not all(per.values()):      # 두 시장은 같은 날 열린다: 한쪽만 비면 키 없는 응답일 수 있어 휴장일로 치지 않는다
            raise HttpError(f"krx: 한 시장만 비어 있음 {d.isoformat()}")
        for market in MARKETS:
            rows += per[market]
    return pd.DataFrame(rows, columns=COLS)


def todo_months(manifest: dict) -> list[str]:
    """아직 안 받은 2010-01~2019-12. 이미 있는 달은(출처가 무엇이든) 건드리지 않는다."""
    return [m for m in months(FIRST.replace(day=1), END) if m not in manifest]


def run(fetch: Fetch, store, key: str, limit: int, log=print, sleep=time.sleep) -> dict:
    manifest = store.get_json("kr/px/manifest.json", {}) or {}
    todo = todo_months(manifest)
    if not todo:
        log("2010~2019: 받을 달 없음(이미 다 있음)")
        return {"done": 0, "left": 0, "months": 0, "stopped": False}
    done, calls, stopped = 0, 0, False
    for ym in todo[:limit]:
        try:
            df = fetch_month(fetch, ym, key, sleep)
        except HttpError as e:
            log(f"{ym}: 실패({type(e).__name__}: {str(e)[:100]}) — 멈춤, 다시 실행하면 이어서 한다")
            stopped = True
            break
        if df.empty:                                          # 2010~2019는 모든 달에 거래일이 있다 — 통째로 빈 달은 자료 없음이 아니라 모름
            log(f"{ym}: 통째로 빈 응답 — 실패로 친다")
            stopped = True
            continue
        store.put_frame(f"kr/px/{ym}.parquet", df)
        manifest[ym] = {"rows": int(len(df)), "days": int(df["date"].nunique()), "codes": int(df["code"].nunique()),
                        "ret_missing": float(df["ret"].isna().mean()), "close_missing": float(df["close"].isna().mean()), "source": SOURCE}
        store.put_json("kr/px/manifest.json", manifest)
        done, calls = done + 1, calls + 2 * df["date"].nunique()
        log(f"{ym}: 거래일 {manifest[ym]['days']} · 종목 {manifest[ym]['codes']} · 줄 {manifest[ym]['rows']} "
            f"· 등락률 빈 줄 {manifest[ym]['ret_missing']:.1%} · 종가 빈 줄 {manifest[ym]['close_missing']:.1%}")
    got = sorted(m for m in manifest if manifest[m].get("source") == SOURCE)
    s = {"done": done, "left": max(len(todo) - done, 0), "months": len(got), "first": got[0] if got else None, "last": got[-1] if got else None,
         "rows": int(sum(manifest[m]["rows"] for m in got)), "days": int(sum(manifest[m]["days"] for m in got)), "calls": calls,
         "stopped": stopped}
    log(f"요약(KRX 몫): {s}")
    return s


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--months", type=int, default=24, help="이번에 받을 달 수")
    ap.add_argument("--probe", action="store_true", help="하루만 불러 응답 형식만 확인(저장하지 않음)")
    ap.add_argument("--probe-date", default="2015-06-15")
    a = ap.parse_args()
    key = os.environ.get("KRX_API_KEY")
    if not key:
        print("KRX_API_KEY 없음 → 건너뜀")
        return 0
    if a.probe:
        d = date.fromisoformat(a.probe_date)
        res = probe(requests_fetch(), d, key)
        return 0 if all("오류" not in v for v in res.values()) else 1
    if not configured():
        print("R2 키 없음 → 건너뜀")
        return 0
    res = run(requests_fetch(), R2(), key, a.months)
    return 1 if res.get("stopped") else 0


if __name__ == "__main__":
    raise SystemExit(main())
