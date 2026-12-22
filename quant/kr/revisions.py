"""재무 정정공시 대조: python -m quant.kr.revisions --from 2021 --to 2024

왜: 지금 저장한 재무는 OpenDART '다중회사 주요계정'이 주는 **마지막 판 하나**다. 어떤 회사가 나중에 숫자를 고쳤어도(정정공시)
우리 줄에는 고친 값이 들어 있을 수 있고, `filed_date`가 **원본 접수일**이면 그날 알 수 없던 값을 쓴 셈이 된다(미래 데이터).
한국 1~4차의 실적·가치 결과가 '조건부'였던 이유가 이것이다(판정 #136·#140).

무엇을 하나: 정기공시 목록(list.json)을 받아 기간마다 원본·정정 접수번호를 모으고,
우리 `fundamentals.filed_date`가 '나중에 고쳐진 보고서의 원본 접수일'과 같은 줄이 몇 %인지 센다. 고치지는 않는다(진단).
- 비율이 작으면(기준 5%) 기존 결과를 그대로 읽어도 된다.
- 크면 실적·가치 계열은 정정 전 값을 따로 받기 전까지 쓰지 않는다.

필요한 Secrets: OPENDART_KEY(이미 있음), DATABASE_URL. 결과물에는 건수·비율만 남긴다(회사 이름·종목코드 없음).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import time
from datetime import date, timedelta

import pandas as pd

from typing import Callable

from quant import dbconn
from quant.ingest import dart as D
from quant.ingest.http import Fetch, HttpError, get_json, requests_fetch

BASE = "https://opendart.fss.or.kr/api"
CORP_CLS = (None,)                          # 법인 구분을 걸지 않는다. 구분은 '지금' 기준이라 상장폐지된 회사는 '기타(E)'로 바뀐다 —
                                            # 유가(Y)·코스닥(K)만 물으면 **사라진 회사의 공시가 통째로 빠진다**(2026-11-30 자료 관문에서 확인)
CACHE = "kr/revisions/filings-all"          # 법인 구분 없이 받은 목록(옛 Y·K 목록 `filings-<연도>.json`과 섞지 않는다)
PERIODIC = "A"                             # 정기공시(사업·반기·분기보고서)
REVISED = re.compile(r"^\[[^\]]*정정[^\]]*\]")     # [기재정정]·[첨부정정] …
PERIOD = re.compile(r"\((\d{4})\.(\d{2})\)")       # 사업보고서 (2023.12)
KINDS = {"사업보고서": "FY", "반기보고서": "Q2", "분기보고서": "Q"}
THRESHOLD = 0.05                           # 이 비율을 넘으면 실적·가치 계열은 조건부로 둔다


def list_page(fetch: Fetch, key: str, bgn: str, end: str, corp_cls: str | None, page: int, size: int = 100, retries: int = 5,
              sleep: Callable[[float], None] = time.sleep, kind: str = PERIODIC, corp_code: str | None = None) -> dict:
    """공시 목록 한 장(기본은 정기공시 A). 상태 013(자료 없음)은 빈 장으로 돌려준다.
    kind: 공시 유형(A 정기공시 · I 거래소공시 …). corp_code를 주면 그 회사만(이때는 검색기간 3개월 제한이 없다).
    한 번에 1,000번 넘게 부르는 작업이라 연결 실패·시간 초과는 넉넉히 다시 시도한다(한 번 끊기면 처음부터 받아야 해서)."""
    data = get_json(fetch, f"{BASE}/list.json",
                    {"crtfc_key": key, "bgn_de": bgn, "end_de": end, **({"corp_cls": corp_cls} if corp_cls else {}),
                     **({"corp_code": corp_code} if corp_code else {}), "pblntf_ty": kind,
                     "last_reprt_at": "N", "page_no": page, "page_count": size, "sort": "date", "sort_mth": "asc"},
                    source="opendart/list", retries=retries, sleep=sleep)
    st = D.api_status(data)
    if st == "013":
        if page >= 2:   # 1쪽만 '자료 없음'이다. 2쪽부터 013이면 목록이 잘린 것
            raise HttpError("opendart/list: 목록이 잘림")
        return {"list": [], "total_page": 0}
    if st != "000":
        raise HttpError(f"opendart/list: status {st}")   # events.fetch_prelim이 'status 020'을 찾는다 — 형식 유지, message 글은 남기지 않는다
    D.list_rows(data)   # 모양이 어긋나면 HttpError
    return data


def windows(y: int, today: date | None = None) -> list[tuple[str, str]]:
    """목록을 corp_code 없이 부르면 검색기간이 3개월까지만 된다(상태 100) → 해를 분기로 자른다.
    아직 오지 않은 날짜는 묻지 않는다(오늘까지)."""
    t = today or date.today()
    out = []
    for m0 in (1, 4, 7, 10):
        b = date(y, m0, 1)
        if b > t:
            break
        e = date(y + 1, 1, 1) if m0 == 10 else date(y, m0 + 3, 1)
        out.append((b.strftime("%Y%m%d"), min(e - timedelta(days=1), t).strftime("%Y%m%d")))
    return out


def filings(fetch: Fetch, key: str, year_from: int, year_to: int, log=print, sleep=time.sleep, cache=None, keep: set | None = None) -> list[dict]:
    """해 단위로 정기공시 전부(원본 + 정정). 돌려주는 줄: corp_code·접수번호·접수일·보고서 이름·정정인가.
    cache(R2 store)를 주면 해마다 받아 둔 목록을 저장하고, 다시 실행하면 그 해는 건너뛴다(12년치는 한 시간 넘게 걸린다).
    keep: 이 고유번호들의 줄만 남긴다(종목코드가 있었던 회사 — 상장폐지된 회사 포함). 법인 구분 없이 받으면 비상장 회사가 많이 섞여 온다.
    쪽 넘기기 검사(잘림·모양 이상은 HttpError)를 통과한 해만 저장한다. 이미 저장된 옛 캐시는 다시 검사하지 않는다."""
    out, calls = [], 0
    for y in range(year_from, year_to + 1):
        keep_year = cache is not None and y < (date.today().year)         # 올해는 공시가 계속 붙으니 저장하지 않는다
        got = cache.get_json(f"{CACHE}-{y}.json", None) if keep_year else None
        if got:
            out += got
            log(f"{y}년 정기공시: 받아 둔 {len(got)}줄 씀 (누적 {len(out)})")
            continue
        year_rows = []
        for bgn, end in windows(y):
            for cls in CORP_CLS:
                walk = D.ListWalk()
                while walk.more():
                    d = list_page(fetch, key, bgn, end, cls, walk.page)
                    calls += 1
                    if not d["list"]:   # 1쪽 013(자료 없음)
                        break
                    for it in walk.take(d):
                        nm = str(it.get("report_nm") or "").strip()
                        if keep is not None and it.get("corp_code") not in keep:
                            continue
                        year_rows.append({"corp": it.get("corp_code"), "rcept": str(it.get("rcept_no") or ""),
                                          "rcept_dt": str(it.get("rcept_dt") or ""), "name": nm,
                                          "revised": bool(REVISED.match(nm)), "cls": cls or it.get("corp_cls")})
                    sleep(0.1)
                walk.finish()   # 받은 항목 수가 total_count보다 적으면 목록이 잘린 것 → 이 해는 저장하지 않는다
        out += year_rows
        if keep_year:
            cache.put_json(f"{CACHE}-{y}.json", year_rows)
        log(f"{y}년 정기공시: 누적 {len(out)}줄 (호출 {calls})")
    return out


def period_of(name: str) -> str | None:
    """보고서 이름 → 기간 열쇠('2023.12 사업보고서'). 이름에 기간이 없으면 None."""
    m = PERIOD.search(name)
    if not m:
        return None
    kind = next((v for k, v in KINDS.items() if k in name), None)
    return f"{m.group(1)}.{m.group(2)} {kind}" if kind else None


def revised_originals(rows: list[dict]) -> dict:
    """(회사, 기간)마다 정정이 있으면 '그보다 앞선 접수일'을 모은다 → {(corp, period): {원본 접수일…}}.
    정정 보고서 자체의 접수일은 넣지 않는다(그건 고친 값을 쓸 수 있는 날이다)."""
    by: dict[tuple, list[dict]] = {}
    for r in rows:
        p = period_of(r["name"])
        if p and r["corp"]:
            by.setdefault((r["corp"], p), []).append(r)
    out = {}
    for k, rs in by.items():
        rev = [r for r in rs if r["revised"]]
        if not rev:
            continue
        last = max(r["rcept_dt"] for r in rev)
        olds = {r["rcept_dt"] for r in rs if r["rcept_dt"] < last}
        if olds:
            out[k] = olds
    return out


def summarize(rows: list[dict], fund: list[dict]) -> dict:
    """건수·비율만. fund: DB의 재무 줄 [{corp, period, filed_date}] — corp는 고유번호(8자리)."""
    rev = revised_originals(rows)
    n_rev = sum(1 for r in rows if r["revised"])
    gaps = []
    for r in rows:
        p = period_of(r["name"])
        if r["revised"] and p:
            olds = rev.get((r["corp"], p)) or set()
            if olds:
                try:
                    gaps.append((date.fromisoformat(_iso(r["rcept_dt"])) - date.fromisoformat(_iso(min(olds)))).days)
                except ValueError:
                    pass
    risky = [f for f in fund if (f["corp"], f["period"]) in rev and _iso(f["filed_date"]) in {_iso(x) for x in rev[(f["corp"], f["period"])]}]
    share = len(risky) / len(fund) if fund else None
    return {"정기공시 줄": len(rows), "그중 정정": n_rev, "정정 비율": n_rev / len(rows) if rows else None,
            "정정된 (회사·기간) 묶음": len(rev), "원본 → 정정 간격(일) 중앙값": _median(gaps), "최대": max(gaps) if gaps else None,
            "재무 줄": len(fund), "원본 접수일로 들어온 줄(누수 가능)": len(risky), "누수 가능 비율": share,
            "판정": None if share is None else ("기존 결과 그대로 읽어도 된다" if share <= THRESHOLD else f"실적·가치 계열은 조건부 — 누수 가능 {share:.1%} > {THRESHOLD:.0%}")}


def _iso(s: str) -> str:
    s = str(s or "").replace(".", "-").replace("/", "-").strip()
    return f"{s[:4]}-{s[4:6]}-{s[6:8]}" if len(s) == 8 and s.isdigit() else s


def _median(xs: list[int]):
    if not xs:
        return None
    xs = sorted(xs)
    n = len(xs)
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2


def db_fundamentals(conn, year_from: int, year_to: int, codes: dict[str, str]) -> list[dict]:
    """DB 재무 줄 → {corp(고유번호), period(보고서 기간 열쇠), filed_date}. 종목코드 → 고유번호는 codes로 옮긴다."""
    want = {"Q1": "Q", "Q2": "Q2", "Q3": "Q", "FY": "FY"}
    ends = {"Q1": "03", "Q2": "06", "Q3": "09", "FY": "12"}
    out = []
    with conn.cursor() as cur:
        cur.execute("""select distinct code, fiscal_period, filed_date from fundamentals
                       where market = 'KR' and fiscal_period ~ '^[0-9]{4}(Q[1-3]|FY)$'
                         and substring(fiscal_period, 1, 4)::int between %s and %s""", (year_from, year_to))
        for code, fp, filed in cur.fetchall():
            corp = codes.get(str(code))
            y, tag = fp[:4], fp[4:]
            if corp and tag in want:
                out.append({"corp": corp, "period": f"{y}.{ends[tag]} {want[tag]}", "filed_date": str(filed)})
    return out


def r2_fundamentals(store, year_from: int, year_to: int, codes: dict[str, str], log=print) -> list[dict]:
    """실험실이 읽는 재무 파일(R2 kr/fund)에서 (corp, period, filed_date, code).
    db_fundamentals와 같은 모양이고 종목코드를 같이 돌려준다(크기별 집계용). 4분기 합성 줄(add_q4)은 원본이 아니므로 읽지 않는다."""
    from quant.ingest import dart as D
    want = {"Q1": "Q", "Q2": "Q2", "Q3": "Q", "FY": "FY"}
    ends = {"Q1": "03", "Q2": "06", "Q3": "09", "FY": "12"}
    seen, out = set(), []
    for y in range(year_from, year_to + 1):
        for fp, _form in D.REPORTS.values():
            df = store.get_frame(f"kr/fund/{y}{fp}.parquet")
            if df is None or not len(df):
                continue
            for code, filed in zip(df["code"].astype(str), df["filed_date"].astype(str)):
                corp = codes.get(code)
                if not corp or fp not in want:
                    continue
                k = (corp, f"{y}.{ends[fp]} {want[fp]}", filed[:10])
                if k in seen:
                    continue
                seen.add(k)
                out.append({"corp": corp, "period": k[1], "filed_date": k[2], "code": code})
        log(f"{y}년 재무 파일: 누적 {len(out)}줄")
    return out


def mcap_ranks(store, years: list[int], log=print) -> dict[int, dict[str, int]]:
    """연도마다 종목의 시가총액 순위(1이 가장 큼). 그 해 월별 시세 파일의 중앙값으로 잰다(진단용이라 미래 데이터 걱정 없음)."""
    out = {}
    for y in years:
        parts = [store.get_frame(f"kr/px/{y}-{m:02d}.parquet") for m in range(1, 13)]
        parts = [d[["code", "mcap"]] for d in parts if d is not None and len(d)]
        if not parts:
            continue
        df = pd.concat(parts, ignore_index=True)
        med = df.groupby(df["code"].astype(str))["mcap"].median().sort_values(ascending=False)
        out[y] = {c: i + 1 for i, c in enumerate(med.index)}
        log(f"{y}년 시총 순위: 종목 {len(out[y])}")
    return out


def split_summary(rows: list[dict], fund: list[dict], ranks: dict[int, dict[str, int]] | None = None, cut: int = 500) -> dict:
    """전체와 '시총 cut위 아래'를 따로. 작은 회사가 정정을 더 자주 하므로 둘 다 기준을 넘어야 한다(설계 #159 G4)."""
    out = {"전체": summarize(rows, fund)}
    if not ranks:
        return out
    def rank_of(f):
        return ranks.get(int(str(f["period"])[:4]), {}).get(str(f.get("code") or ""))
    small = [f for f in fund if (rank_of(f) or 0) > cut]
    out[f"시총 {cut + 1}위 아래"] = summarize(rows, small)
    out["크기 못 가린 줄"] = sum(1 for f in fund if rank_of(f) is None)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="y0", type=int, default=2021)
    ap.add_argument("--to", dest="y1", type=int, default=date.today().year)
    ap.add_argument("--out", default="")
    ap.add_argument("--source", choices=["db", "r2"], default="db", help="db=화면용 표, r2=실험실이 읽는 재무 파일(전 종목)")
    a = ap.parse_args()
    key = os.environ.get("OPENDART_KEY")
    if not key:
        print("OPENDART_KEY 없음 → 건너뜀")
        return 0
    fetch = requests_fetch()
    from quant.ingest.dart import corp_codes
    codes = corp_codes(fetch, key)
    store = None
    if a.source == "r2":
        from quant.dl.store import R2, configured
        if not configured():
            print("R2 키 없음 → 실험실 재무 파일을 읽을 수 없다")
            return 0
        store = R2()
    rows = filings(fetch, key, a.y0, a.y1, cache=store, keep=set(codes.values()))
    by_cls = {}
    for r in rows:
        by_cls[str(r.get("cls"))] = by_cls.get(str(r.get("cls")), 0) + 1
    print(f"공시 목록의 법인 구분(지금 기준): {by_cls} — E(기타)는 상장폐지된 회사가 대부분이다")
    fund, ranks = [], None
    if a.source == "r2":
        fund = r2_fundamentals(store, a.y0, a.y1, codes)
        ranks = mcap_ranks(store, sorted({int(str(f["period"])[:4]) for f in fund}))
    elif os.environ.get("DATABASE_URL"):
        with dbconn.connect(os.environ["DATABASE_URL"]) as conn:
            fund = db_fundamentals(conn, a.y0, a.y1, codes)
    else:
        print("DATABASE_URL 없음 → 공시 쪽 건수만 센다")
    s = {"범위": a.source, **split_summary(rows, fund, ranks)} if a.source == "r2" else summarize(rows, fund)
    print(json.dumps(s, ensure_ascii=False, indent=1, default=str))
    if a.out:
        from pathlib import Path
        Path(a.out).write_text(json.dumps(s, ensure_ascii=False, indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
