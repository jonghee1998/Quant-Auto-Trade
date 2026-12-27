"""2011~2015 한국 재무를 XBRL 원본에서 만든다 — 6차 설계 #188(판정 #170 ②의 조건부 통과: 금융업 제외 실험으로만).

- 대상: 그해 접수된 **원본** 정기보고서(정정은 받지 않는다 — 나중에 고친 값이 앞 날짜로 들어오는 일이 구조적으로 없다)
  가운데 **접수한 달에 상장 중**이고, 2011~2019 어느 달이든 한 번이라도 **후보 크기**(시총 1000억·거래대금 5억)였던 회사,
  **금융·보험업(KSIC 64~66) 제외**(관문을 잰 정의 그대로). 회사 목록은 지금 살아 있는지와 무관하다.
- 값: `xbrl.candidates` → `xbrl.choose`(변형 하나, 줄에 `variant`로 남긴다). 손익 3개월(사업보고서 12개월)·3분기 9개월 누적,
  재무상태 그 시점 — `dart.to_rows`와 같은 열이라 `panel.add_q4`·`panel.fund_asof`를 그대로 쓴다. 순이익도 꺼내 두지만 6차는 쓰지 않는다.
- 파일: R2 `kr/fund_xbrl/filed-<접수 연도>.parquet`(줄 + source='xbrl'·variant), 진행 `progress-<접수 연도>.json`, 회사 목록 `corps.json`,
  **원본의 모든 숫자 사실** `facts/<접수 연도>/<조각>.parquet`(다른 차원 붙은 것만 빼고) — 다른 계정이 필요해도 다시 받지 않는다.
  **실험실이 저절로 읽지 않는다**(`kr/fund/`와 다른 곳) — 6차가 `load`로 명시해 불러온다.
- OpenDART 호출 한도(하루 2만 건)를 넘지 않게 한 번에 max_calls까지만 묻고, 다시 돌리면 이어서 한다. 한도·키 오류가 오면 저장하고 멈춘다.
로그에는 건수만 남긴다(회사 이름·종목코드·고유번호 없음).
"""
from __future__ import annotations

import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import pandas as pd

from quant.ingest import dart as D
from quant.ingest.http import Fetch, HttpError

from . import fund_old as FO
from . import revisions as R
from . import xbrl as X

ROOT = "kr/fund_xbrl"
FLUSH = 200                                     # 이만큼 받을 때마다 저장한다(중간에 끊겨도 이어서)
WORKERS = 3                                     # 동시에 묻는 수: 보고서 하나에 3~4초 걸려(2차 점검) 한 줄로는 하루치 한도도 다 못 쓴다. 무리 주지 않을 만큼만
FP = {"11013": "Q1", "11012": "Q2", "11014": "Q3", "11011": "FY"}
MONTHS = {"3m": 3, "9m": 9, "12m": 12}


def rows_of(r: dict, code: str, reprt: str, var: str | None, vals: dict) -> list[dict]:
    """보고서 하나에서 고른 값 → `dart.to_rows`와 같은 열의 줄. 손익은 3개월(사업보고서 12개월)과 9개월 누적, 재무상태는 그 시점."""
    end = X.period_end(r["name"])
    d8 = str(r.get("rcept_dt") or "")
    if end is None or not var or len(d8) < 8:
        return []
    fp = FP.get(reprt, "Q")
    base = {"market": "KR", "code": code, "unit": "KRW", "filed_date": f"{d8[:4]}-{d8[4:6]}-{d8[6:8]}", "form": D.REPORTS.get(reprt, ("", r["name"]))[1],
            "source": "xbrl", "variant": var, "revised": bool(r.get("revised"))}
    out = []
    for (k, span), v in sorted(vals.items()):
        if span == "at":
            out.append(dict(base, concept=k, fiscal_period=f"{end.year}{fp}", period_start=None, period_end=end.isoformat(), value=v))
            continue
        want = "12m" if fp == "FY" else "3m"
        if span == want:
            out.append(dict(base, concept=k, fiscal_period=f"{end.year}{fp}", period_start=D._months_before(end, MONTHS[span]).isoformat(),
                            period_end=end.isoformat(), value=v))
        elif span == "9m" and fp != "FY":                                 # 3분기 누적: 4분기 계산용(panel.add_q4)
            out.append(dict(base, concept=k, fiscal_period=f"{end.year}Q3누적", period_start=D._months_before(end, 9).isoformat(),
                            period_end=end.isoformat(), value=v))
    return out


UNIVERSE_YEARS = range(2011, 2020)            # 6차 구간(신호 2012~2019)과 그 전 해의 재무가 필요한 2011


def big_corps(*listed: dict | None) -> set | None:
    """한 달이라도 후보 크기(시총 1000억·거래대금 5억)였던 회사(`fund_old.listed_by_month`의 첫 값들). 시세가 없으면 None(가리지 않음)."""
    got = [m for m in listed if m]
    if not got:
        return None
    return {corp for m in got for month in m.values() for corp, big in month.items() if big}


def universe(store, codes: dict[str, str], sectors: dict[str, str], years=UNIVERSE_YEARS, log=print) -> set:
    """받을 회사: years 어느 달이든 후보 크기였던 회사 가운데 금융·보험업이 아닌 회사(업종을 모르면 넣는다 — 빼지 않은 건수를 적는다).
    한 번 만들면 R2 `corps.json`에 두고 다시 쓴다(시세 파일 100여 개를 매번 읽지 않게)."""
    got = store.get_json(f"{ROOT}/corps.json", None)
    if got and got.get("years") == [years[0], years[-1]]:
        return set(got["corps"])
    big = big_corps(*[FO.listed_by_month(store, y, codes)[0] for y in years]) or set()
    fin = {c for c in big if str(sectors.get(c, ""))[:2] in FO.FIN}
    keep = big - fin
    store.put_json(f"{ROOT}/corps.json", {"years": [years[0], years[-1]], "corps": sorted(keep), "후보 크기였던 회사": len(big),
                                          "금융업 제외": len(fin), "업종 모름(넣음)": sum(1 for c in keep if c not in sectors)})
    log(f"XBRL 재무 대상 회사: 후보 크기였던 {len(big)}곳 − 금융업 {len(fin)}곳 = {len(keep)}곳(업종 모름 {sum(1 for c in keep if c not in sectors)}곳 포함)")
    return keep


def targets(rows: list[dict], listed: dict | None, big: set | None = None) -> list[dict]:
    """만들 보고서: 보고서 종류를 아는 **원본** 정기보고서 중 접수한 달에 상장 중이던 회사의 것. 접수번호 순서.
    big을 주면 그 회사들만(`universe` — 후보 크기였던 비금융 회사)."""
    out = []
    for r in rows:
        if not r["rcept"] or r.get("revised") or not FO.reprt_code(r["name"]):
            continue
        if big is not None and r["corp"] not in big:
            continue
        if listed is not None:
            d = str(r.get("rcept_dt") or "")
            month = listed.get(f"{d[:4]}-{d[4:6]}")
            if month is None or r["corp"] not in month:
                continue
        out.append(r)
    return sorted(out, key=lambda r: r["rcept"])


def fact_rows(b: bytes, r: dict, code: str | None) -> list[dict]:
    """XBRL 원본의 **모든 숫자 사실**(부문별 같은 다른 차원이 붙은 것만 빼고) — 원본 파일을 다시 받지 않아도 나중에 다른 계정(현금흐름·부채 등)을
    꺼낼 수 있게 R2에 남긴다. 열: 종목·접수일·접수번호·요소 이름·연결/별도·기간 시작·끝·값."""
    d8 = str(r.get("rcept_dt") or "")
    filed = f"{d8[:4]}-{d8[4:6]}-{d8[6:8]}"
    _, fs = X.facts(b)
    return [{"code": code, "corp": r["corp"], "filed_date": filed, "rcept": r["rcept"], "report": r["name"], "element": name, "cons": c["cons"],
             "period_start": c["start"].isoformat() if c["start"] else None, "period_end": c["end"].isoformat() if c["end"] else None, "value": v}
            for name, c, v in fs if not c["other"] and c["end"] is not None]


def build_year(fetch: Fetch, store, key: str, year: int, codes: dict[str, str], *, max_calls: int, log=print, sleep=time.sleep,
               listed: dict | None = None, workers: int = WORKERS, big: set | None = None) -> dict:
    """year년에 접수된 보고서의 XBRL을 받아 값을 꺼내 R2에 쌓는다. 받은 보고서는 건너뛰고, max_calls를 쓰면 저장하고 멈춘다.
    codes: 종목코드 → 고유번호. listed: `fund_old.listed_by_month`의 첫 값(None이면 상장 여부를 가리지 않는다)."""
    stock_of = {corp: code for code, corp in codes.items()}
    rows = R.filings(fetch, key, year, year, log=lambda s: None, sleep=sleep, cache=store, keep=set(codes.values()))
    fy = FO.fy_ends(rows)
    todo_all = targets(rows, listed, big)
    prog = store.get_json(f"{ROOT}/progress-{year}.json", None) or {}
    done = set(prog.get("done", []))
    fdone = set(prog.get("facts_done", []))                              # 원본 사실까지 남긴 보고서(처음 받은 것은 사실이 없어 한 번 더 받는다)
    parts = int(prog.get("facts_parts", 0))
    facts: list[dict] = []
    old = store.get_frame(f"{ROOT}/filed-{year}.parquet")
    out = [] if old is None or not len(old) else old.to_dict("records")
    status, var_n = Counter(prog.get("status", {})), Counter(prog.get("variant", {}))
    calls, n_new, stop = 0, 0, None

    def flush():
        nonlocal parts
        df = pd.DataFrame(out)
        if len(df):
            store.put_frame(f"{ROOT}/filed-{year}.parquet", df)
        if facts:                                                        # 사실은 덧붙이기만(조각 파일) — 큰 파일을 매번 다시 쓰지 않는다
            store.put_frame(f"{ROOT}/facts/{year}/{parts:04d}.parquet", pd.DataFrame(facts))
            parts += 1
            facts.clear()
        store.put_json(f"{ROOT}/progress-{year}.json", {"done": sorted(done), "facts_done": sorted(fdone), "facts_parts": parts, "status": dict(status),
                                                         "variant": dict(var_n), "targets": len(todo_all), "rows": len(df), "updated": date.today().isoformat()})

    def ask(r):
        reprt = FO.reprt_code(r["name"], fy.get(r["corp"], "12"))
        try:
            b, st, tries, _alt = FO.xbrl_any(fetch, key, r["rcept"], reprt, sleep=sleep)
        except HttpError:
            b, st, tries = None, "연결 실패", 0
        sleep(0.15)
        return r, reprt, b, st, tries

    pending = [r for r in todo_all if r["rcept"] not in done or r["rcept"] not in fdone]
    i = 0
    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        while i < len(pending) and not stop:
            room = max_calls - calls
            if room <= 0:
                stop = "호출 한도(이번 실행)"
                break
            batch = pending[i:i + min(max(1, workers) * 2, room)]          # 한 묶음이 남은 호출 수를 넘지 않게
            i += len(batch)
            for r, reprt, b, st, tries in ex.map(ask, batch):             # 받은 순서가 아니라 접수번호 순서로 적는다
                calls += 1 + tries
                if st in FO.FATAL:                                       # 키·한도·점검: 이 보고서와 뒤의 것은 다음 실행에서 다시
                    stop = st
                    continue
                if stop in FO.FATAL:
                    continue
                status[st] += 1
                if b is None and st not in FO.MISSING:                   # 연결 실패 같은 오류: 다음 실행에서 다시 묻는다(끝낸 것으로 치지 않는다)
                    continue
                first = r["rcept"] not in done
                done.add(r["rcept"])
                fdone.add(r["rcept"])
                n_new += 1
                code = stock_of.get(r["corp"])
                if b is not None:
                    facts.extend(fact_rows(b, r, code))
                    if first:                                            # 값 줄은 처음 받을 때만(사실만 채우러 다시 받은 것은 줄을 또 넣지 않는다)
                        _, cands = X.candidates(b, r["name"])
                        var, vals = X.choose(cands)
                        var_n[var or "없음"] += 1
                        if code:
                            out.extend(rows_of(r, code, reprt, var, vals))
                if not first:
                    status[st] -= 1                                      # 다시 받은 것은 응답 상태를 두 번 세지 않는다
                if n_new % FLUSH == 0:
                    flush()
    flush()
    left = sum(1 for r in todo_all if r["rcept"] not in done or r["rcept"] not in fdone)
    res = {"연도": year, "만들 보고서": len(todo_all), "이번에 끝낸 보고서": n_new, "남은 보고서(사실 포함)": left, "줄": len(out), "호출": calls,
           "사실 조각 파일": parts,
           "응답 상태(누적)": dict(status), "고른 변형(누적)": dict(var_n), "멈춤": stop}
    log(f"{year}년 XBRL 재무 만들기: {res}")
    return res


def load(store, years: list[int]) -> pd.DataFrame:
    """만든 줄을 접수 연도들에서 읽는다 — `panel.load_fund`와 같은 모양(날짜 열 변환·4분기 더하기)."""
    from . import panel as P
    parts = [store.get_frame(f"{ROOT}/filed-{y}.parquet") for y in years]
    parts = [p for p in parts if p is not None and len(p)]
    df = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=["code", "concept", "filed_date", "period_start", "period_end", "value"])
    for c in ("filed_date", "period_start", "period_end"):
        df[c] = pd.to_datetime(df[c])
    return P.add_q4(df)
