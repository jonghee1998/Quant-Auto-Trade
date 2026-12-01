"""2015 전 한국 재무를 XBRL 원본에서 만든다(판정 #170 ②). 자료 관문과 파서 검증(`docs/LAB_RESULTS.md` '2015 전 한국 재무 자료 관문')을
통과한 뒤에만 실험에 쓴다.

- 대상: 그해 접수된 정기보고서(원본과 정정) 가운데 **접수한 달에 상장 중이던** 회사의 것. 실험은 상장 중인 회사의 재무만 쓴다.
- 정정 보고서도 제 접수일로 따로 넣는다. API(`kr/fund`)는 고친 값을 원본 접수일에 붙여 줄 때가 있지만(0.43%), 여기서는 그날 알 수 있던 값만 그날에 있다.
- 값: `xbrl.candidates` → `xbrl.choose`(변형 하나). 손익 3개월(사업보고서 12개월)·9개월 누적, 재무상태 그 시점 — `dart.to_rows`와 같은 열이라
  `panel.add_q4`(4분기 = 1년 − 3분기 누적)와 `panel.fund_asof`를 그대로 쓴다.
- 파일: R2 `kr/fund_xbrl/filed-<접수 연도>.parquet`(줄 + source='xbrl'·variant·revised), 진행 `kr/fund_xbrl/progress-<접수 연도>.json`.
  **실험실이 저절로 읽지 않는다**(`kr/fund/`와 다른 곳) — 쓰는 실험은 설계에서 밝히고 `load`로 불러온다.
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


def big_corps(*listed: dict | None) -> set | None:
    """한 달이라도 후보 크기(시총 1000억·거래대금 5억)였던 회사. 접수 연도와 그다음 해를 함께 본다 —
    다음 해에 후보가 되는 회사도 그 전 4분기 재무(최근 4분기 합)가 필요하다. 시세가 없으면 None(가리지 않음)."""
    got = [m for m in listed if m]
    if not got:
        return None
    return {corp for m in got for month in m.values() for corp, big in month.items() if big}


def targets(rows: list[dict], listed: dict | None, big: set | None = None) -> list[dict]:
    """만들 보고서: 보고서 종류를 아는 정기보고서 중 접수한 달에 상장 중이던 회사의 것(원본과 정정 모두). 접수번호 순서.
    big을 주면 그 회사들만(실험 후보 크기 — 받을 보고서가 3분의 1쯤으로 준다)."""
    out = []
    for r in rows:
        if not r["rcept"] or not FO.reprt_code(r["name"]):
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
    old = store.get_frame(f"{ROOT}/filed-{year}.parquet")
    out = [] if old is None or not len(old) else old.to_dict("records")
    status, var_n = Counter(prog.get("status", {})), Counter(prog.get("variant", {}))
    calls, n_new, stop = 0, 0, None

    def flush():
        df = pd.DataFrame(out)
        if len(df):
            store.put_frame(f"{ROOT}/filed-{year}.parquet", df)
        store.put_json(f"{ROOT}/progress-{year}.json", {"done": sorted(done), "status": dict(status), "variant": dict(var_n),
                                                         "targets": len(todo_all), "rows": len(df), "updated": date.today().isoformat()})

    def ask(r):
        reprt = FO.reprt_code(r["name"], fy.get(r["corp"], "12"))
        try:
            b, st, tries, _alt = FO.xbrl_any(fetch, key, r["rcept"], reprt, sleep=sleep)
        except HttpError:
            b, st, tries = None, "연결 실패", 0
        sleep(0.15)
        return r, reprt, b, st, tries

    pending = [r for r in todo_all if r["rcept"] not in done]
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
                done.add(r["rcept"])
                n_new += 1
                if b is not None:
                    _, cands = X.candidates(b, r["name"])
                    var, vals = X.choose(cands)
                    var_n[var or "없음"] += 1
                    code = stock_of.get(r["corp"])
                    if code:
                        out.extend(rows_of(r, code, reprt, var, vals))
                if n_new % FLUSH == 0:
                    flush()
    flush()
    left = sum(1 for r in todo_all if r["rcept"] not in done)
    res = {"연도": year, "만들 보고서": len(todo_all), "이번에 끝낸 보고서": n_new, "남은 보고서": left, "줄": len(out), "호출": calls,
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
