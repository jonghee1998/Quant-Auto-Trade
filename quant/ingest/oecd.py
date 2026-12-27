"""14차(설계 #314) 자료: FRED에 올라온 OECD 월 3개월 금리·CPI와 일 환율(DEX) — python -m quant.ingest.oecd [--probe]

- 금리 `IR3TIB01{CC}M156N`(월평균, %), 환율 `DEX*`(일 — 관문 Q2 맞춰 보기용).
- CPI: FRED가 OECD 시리즈 이름을 바꿨다(`CPALTT01{CC}M661N`은 없어짐, 2026-12-03 확인) → 나라마다 후보를 차례로 받아 처음 있는 것을
  `CPI_{CC}`로 저장한다: `{ISO3}CPALTT01IXNBM`(계절 조정 안 함, 원 기준) → `CPALTT01{CC}M661S`(계절 조정) → `CPALTT01{CC}M661N`. 쓴 이름은 manifest에.
- 수출(20차): `EXP_{CC}` ← `XTEXVA01{CC}M667N`(달러 원계열) → `M664N`(자국 통화) → `M667S`·`M664S`(계절 조정, 마지막 예비). 쓴 이름은 manifest에.
- 발표 시점 늦춤(금리 t−1달, CPI 2달)은 쓰는 쪽(`quant/forecast/round14.py`)이 한다. 여기서는 기준 달 그대로 둔다.
- 원자료는 R2에만: `macro/raw/<받은 날>/<시리즈>.csv` + `macro/<oecd|fx>/<시리즈>.parquet`(date, series, value)
  + `macro/manifest.json`(SHA-256·기간). 없는 시리즈(예: 월 CPI가 없는 나라)는 건너뛰고 적는다. 로그에는 건수·기간만.
- 덮어쓰기 보호: 저장본(`macro/<kind>/<s>.parquet`)이 있으면 후보를 돌지 않고 manifest의 `series_id` 하나만 묻고, 새 표가 저장본보다 모자라면
  (`keep.shrunk`) 덮지 않는다(요약 '덮지 않음', main 종료 코드 1). 받아들이려면 R2의 그 parquet와 manifest 항목을 지우고 다시 받는다.
- 키는 기존 FRED_API_KEY. HTTP는 주입받는다(테스트는 가짜 응답).
"""
from __future__ import annotations

import argparse
import hashlib
import os
import time

import pandas as pd

from .http import Fetch, HttpError, get_json, redact
from .keep import shrunk

FRED_URL = "https://api.stlouisfed.org/fred/series/observations"
CCS = ["AU", "AT", "BE", "CA", "DK", "FR", "DE", "IT", "JP", "NL", "NO", "ES", "SE", "CH", "GB", "US", "KR"]
RATES = [f"IR3TIB01{c}M156N" for c in CCS]
ISO3 = {"AU": "AUS", "AT": "AUT", "BE": "BEL", "CA": "CAN", "DK": "DNK", "FR": "FRA", "DE": "DEU", "IT": "ITA", "JP": "JPN", "NL": "NLD",
        "NO": "NOR", "ES": "ESP", "SE": "SWE", "CH": "CHE", "GB": "GBR", "US": "USA", "KR": "KOR"}
CPIS = [f"CPI_{c}" for c in CCS]                      # 저장 이름(실제 시리즈는 CPI_CANDIDATES 가운데 처음 있는 것)
CPI_CANDIDATES = {f"CPI_{c}": [f"{ISO3[c]}CPALTT01IXNBM", f"CPALTT01{c}M661S", f"CPALTT01{c}M661N"] for c in CCS}
# 20차(설계 #380): 월 상품 수출 금액. FRED가 OECD 시리즈 이름을 바꾸기도 해서 CPI처럼 후보를 차례로 시도해 처음 있는 것을 `EXP_{CC}`로 저장한다.
# 순서(PM 구현 결정, 수익을 보기 전): 달러 원계열 → 자국 통화 원계열 → 달러 계절조정 → 자국 통화 계절조정(설계 '원계열 먼저, 계절 조정판은 마지막 예비').
EXPS = [f"EXP_{c}" for c in CCS]
EXP_CANDIDATES = {f"EXP_{c}": [f"XTEXVA01{c}M667N", f"XTEXVA01{c}M664N", f"XTEXVA01{c}M667S", f"XTEXVA01{c}M664S"] for c in CCS}
CANDIDATES = {**CPI_CANDIDATES, **EXP_CANDIDATES}
FX = ["DEXJPUS", "DEXUSUK", "DEXSZUS", "DEXCAUS", "DEXUSAL", "DEXSDUS", "DEXNOUS", "DEXDNUS", "DEXGEUS", "DEXFRUS", "DEXITUS",
      "DEXSPUS", "DEXBEUS", "DEXNEUS", "DEXUSEU", "DEXKOUS"]
START = "1955-01-01"


def fred_obs(fetch: Fetch, series: str, api_key: str, sleep=time.sleep) -> pd.DataFrame:
    data = get_json(fetch, FRED_URL, {"series_id": series, "observation_start": START, "api_key": api_key, "file_type": "json"},
                    source=f"fred/{series}", sleep=sleep)
    rows = []
    for o in data.get("observations", []):
        v = pd.to_numeric(o.get("value"), errors="coerce")
        if v == v:
            rows.append((pd.Timestamp(o["date"]), series, float(v)))
    return pd.DataFrame(rows, columns=["date", "series", "value"])


def run(fetch: Fetch, store, api_key: str, *, log=print, sleep=time.sleep, today: str | None = None, probe: bool = False,
        only: list[str] | None = None) -> dict:
    today = today or pd.Timestamp.now(tz="UTC").strftime("%Y-%m-%d")
    man = (store.get_json("macro/manifest.json", {}) or {}) if store is not None else {}
    got, bad, kept = [], [], []
    for kind, names in (("oecd", RATES + CPIS + EXPS), ("fx", FX)):
        for s in names:
            if only and s not in only:
                continue
            df, used = None, None
            old = None
            if not probe:                                                  # 저장본 읽기 예외는 그대로 올린다(그 이름은 아무것도 쓰지 않음)
                old = store.get_frame(f"macro/{kind}/{s}.parquet")
                if old is not None and len(old) == 0:
                    old = None
            if old is not None:                                            # 저장된 시리즈 하나만 묻는다(정의가 다른 후보로 바뀌지 않게)
                ent = man.get(s)
                sid = ent.get("series_id") if isinstance(ent, dict) else None
                if not isinstance(sid, str) or not sid.strip():
                    if s in CANDIDATES:
                        bad.append(s)
                        kept.append(s)
                        log(f"{s}: 덮지 않음(저장된 시리즈를 알 수 없음)")
                        continue
                    sid = s                                                # 시리즈가 하나뿐인 이름(금리·환율)은 다른 정의로 바뀔 수 없다
                try:
                    df = fred_obs(fetch, sid, api_key, sleep)
                except HttpError as e:
                    log(f"{sid}: 없음({redact(str(e), [api_key])[:80]})")
                    df = None
                if df is None or df.empty:
                    bad.append(s)
                    kept.append(s)
                    log(f"{s}: 덮지 않음(저장된 시리즈 응답 없음)")
                    continue
                used = sid
                why = shrunk(old, df.assign(series=s))
                if why:
                    bad.append(s)
                    kept.append(s)
                    log(f"{s}: 덮지 않음({why})")
                    continue
            else:
                for sid in CANDIDATES.get(s, [s]):
                    try:
                        df = fred_obs(fetch, sid, api_key, sleep)
                    except HttpError as e:
                        log(f"{sid}: 없음({redact(str(e), [api_key])[:80]})")
                        df = None
                        continue
                    if df is not None and not df.empty:
                        used = sid
                        break
            if df is None or df.empty:
                bad.append(s)
                log(f"{s}: 값 없음")
                continue
            df = df.assign(series=s)
            log(f"{s}{'' if used == s else f'({used})'}: {len(df):,}줄 · {df['date'].min().date()}~{df['date'].max().date()}")
            if not probe:
                blob = df.to_csv(index=False).encode()
                store.put(f"macro/raw/{today}/{s}.csv", blob)
                store.put_frame(f"macro/{kind}/{s}.parquet", df)
                man[s] = {"kind": kind, "rows": int(len(df)), "first": str(df["date"].min().date()), "last": str(df["date"].max().date()),
                          "sha256": hashlib.sha256(blob).hexdigest(), "vintage": today, "series_id": used}
                store.put_json("macro/manifest.json", man)
            got.append(s)
            sleep(0.6)
    s_ = {"받음": len(got), "없음": bad}
    log(f"OECD·환율 요약: {s_}")
    res = {"받음": got, "없음": bad}
    if kept:
        res["덮지 않음"] = kept
    return res


def load(store, series: str) -> pd.DataFrame | None:
    m = (store.get_json("macro/manifest.json", {}) or {}).get(series)
    if not m:
        return None
    df = store.get_frame(f"macro/{m['kind']}/{series}.parquet")
    if df is not None and not df.empty:
        df["date"] = pd.to_datetime(df["date"])
    return df


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--probe", action="store_true", help="받아서 건수·기간만 출력(저장 안 함)")
    ap.add_argument("--only", default="", help="쉼표로 고른 시리즈만")
    a = ap.parse_args()
    key = os.environ.get("FRED_API_KEY")
    if not key:
        print("FRED_API_KEY 없음 → 건너뜀")
        return 0
    from .http import requests_fetch
    store = None
    if not a.probe:
        from quant.dl.store import R2, configured
        if not configured():
            print("R2 키 없음 → 건너뜀")
            return 0
        store = R2()
    res = run(requests_fetch(), store, key, probe=a.probe, only=[x.strip() for x in a.only.split(",") if x.strip()] or None)
    return 0 if res["받음"] and not res.get("덮지 않음") else 1


if __name__ == "__main__":
    raise SystemExit(main())
