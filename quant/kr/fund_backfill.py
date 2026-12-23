"""한국 상장사 재무·업종 백필: python -m quant.kr.fund_backfill

OpenDART에서 ① 주요 재무(매출·영업이익·순이익·자본·자산, 분기별)를 2019년부터, ② 회사 개황(업종 코드·시장 구분·결산월)을 받아 R2에 둔다.
종목코드가 있었던 회사 전부(지금은 상장폐지된 회사 포함)가 대상이다. 재무는 접수일(filed_date)을 같이 저장해, 실험은 접수일 이후에만 쓴다.
파일: `kr/fund/<연도><분기>.parquet`, `kr/corp.parquet`. 필요한 Secrets: OPENDART_KEY, R2_*. 로그에는 건수만 남긴다.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import time
from datetime import date

import pandas as pd

from quant.dl.store import R2, configured
from quant.ingest import dart as D
from quant.ingest.http import Fetch, HttpError, get_json, requests_fetch

FIRST_YEAR = 2015
CORP_COLS = ["code", "corp_code", "induty_code", "corp_cls", "acc_mt"]
CORP_FILES = ["kr/corp.parquet"] + [f"kr/corp/{i}.parquet" for i in range(8)]      # 회사 개황 파일 전부(뒤에 있을수록 같은 등급에서 이긴다)


def company(fetch: Fetch, key: str, corp_code: str) -> dict | None:
    """회사 개황 한 건: 업종 코드(표준산업분류), 시장 구분(Y 유가·K 코스닥·N 코넥스·E 기타), 결산월."""
    d = get_json(fetch, f"{D.BASE}/company.json", {"crtfc_key": key, "corp_code": corp_code}, source="opendart")
    status = str(d.get("status"))
    if status == "013":                                  # 자료 없음: 정말 개황이 없는 회사
        return None
    if status != "000":                                  # 한도(020)·키(010)·점검(800)·status 없음: 모름 — 응답 message는 로그에 넣지 않는다
        raise HttpError(f"opendart: status {status}")
    return {"corp_code": corp_code, "induty_code": str(d.get("induty_code") or "").strip() or None, "corp_cls": d.get("corp_cls"), "acc_mt": d.get("acc_mt")}


def _empty(v) -> bool:
    return v is None or (isinstance(v, float) and v != v) or (isinstance(v, str) and v.strip() == "")


def blank_profile(row) -> bool:
    """induty_code·corp_cls·acc_mt가 모두 None·NaN·빈 문자열이면 True(예전 오류로 굳은 빈 줄일 수 있다)."""
    return all(_empty(row.get(k)) for k in ("induty_code", "corp_cls", "acc_mt"))


def _corp_rows(store) -> pd.DataFrame:
    """회사 개황 파일 전부를 파일 순서대로 붙인 줄(파일마다 code 하나에 한 줄 — 그 파일의 마지막 줄)과 등급 `_grade`:
    2 = 업종 코드 있음, 1 = 시장 구분·결산월만 있음, 0 = 빈 줄. 없는 파일·0줄 파일·code 열이 없는 파일만 건너뛰고 읽기 예외는 그대로 올린다. 없는 값은 None으로 맞춘다."""
    parts = []
    for name in CORP_FILES:
        df = store.get_frame(name)
        if df is None or not len(df) or "code" not in df:
            continue
        df = df.reindex(columns=CORP_COLS).astype(object)
        df = df.where(df.notna(), None)
        df["code"] = df["code"].astype(str)
        df = df.drop_duplicates("code", keep="last")
        parts.append(df.assign(_grade=[2 if not _empty(r["induty_code"]) else 0 if blank_profile(r) else 1 for r in df.to_dict("records")]))
    return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=CORP_COLS + ["_grade"])


def _corp_pick(rows: pd.DataFrame) -> pd.DataFrame:
    """회사마다 등급이 가장 높은 줄(같으면 뒤 파일). 줄 순서는 고른 줄이 있던 자리(파일 순서 → 파일 안 순서)."""
    return rows.sort_values("_grade", kind="stable").drop_duplicates("code", keep="last").sort_index()


def corp_merged(store) -> pd.DataFrame:
    """회사 개황 파일들을 회사(code)마다 한 줄로 합친다 — 읽는 곳은 모두 이것을 쓴다. 업종 코드 있는 줄 > 다른 칸만 채워진 줄 > 빈 줄, 같으면 뒤 파일."""
    return _corp_pick(_corp_rows(store))[CORP_COLS].reset_index(drop=True)


def corp_overlap(store) -> dict:
    """여러 파일에 겹친 회사 점검(읽기만, 건수만). overlap: 두 파일 이상에 있는 회사, differ: 그중 세 칸 값이 파일마다 다른 회사,
    blank_wins: 옛 규칙(붙여서 마지막 줄)이 고른 줄의 등급이 새 규칙보다 낮은 회사, sector_changed: 두 규칙의 업종 코드가 다른 회사."""
    rows = _corp_rows(store)
    for k in ("induty_code", "corp_cls", "acc_mt"):
        rows[k] = ["" if _empty(v) else str(v).strip() for v in rows[k]]
    by = rows.groupby("code")
    differ = (by[["induty_code", "corp_cls", "acc_mt"]].nunique() > 1).any(axis=1)
    old = rows.drop_duplicates("code", keep="last").set_index("code")
    new = _corp_pick(rows).set_index("code").reindex(old.index)
    return {"overlap": int((by.size() > 1).sum()), "differ": int(differ.sum()),
            "blank_wins": int((old["_grade"] < new["_grade"]).sum()), "sector_changed": int((old["induty_code"] != new["induty_code"]).sum())}


def shard_of(code: str, n: int) -> int:
    """종목 코드 → 조각 번호(0~n-1). 코드만으로 정해 상장사 목록이 바뀌어도 다른 회사의 조각은 그대로다(파이썬 hash()는 실행마다 달라 쓰지 않는다)."""
    return int(hashlib.sha256(code.encode("utf-8")).hexdigest()[:8], 16) % n


def corp_table(fetch: Fetch, store, key: str, codes: dict[str, str], limit: int, log=print, sleep=time.sleep, shard: tuple[int, int] = (0, 1)) -> dict:
    """이미 받은 회사는 건너뛰고 limit곳까지 더 받는다. shard=(i, n): 종목을 n조각으로 나눠(`shard_of`) i번째만(여러 작업이 나란히 받게, 파일도 조각마다).
    이미 받았는지는 모든 파일을 합친 표로 정하고, 쓰는 표는 자기 조각 파일 하나다(그 파일의 옛 줄·남의 조각 줄은 빼지 않는다). 읽기 예외는 묻거나 쓰기 전에 그대로 올린다."""
    i, n_sh = shard
    name = "kr/corp.parquet" if n_sh == 1 else f"kr/corp/{i}.parquet"
    if name not in CORP_FILES:                          # 합쳐 읽지 않는 파일에 쓰면 받은 회사를 영영 다시 묻는다
        raise ValueError("회사 개황 조각 번호가 합쳐 읽는 파일 밖")
    have = {r["code"]: r for r in corp_merged(store).to_dict("records")}            # 모든 파일을 합친 표: 이미 받음 판단·누적 수
    old = store.get_frame(name)
    have_own = [] if old is None else [{**r, "code": str(r["code"])} for r in old.to_dict("records")]     # 이 조각 파일에 저장할 줄
    at = {r["code"]: k for k, r in enumerate(have_own)}                             # 회사 → 이 파일의 마지막 줄 자리
    codes = {c: v for c, v in codes.items() if shard_of(c, n_sh) == i}
    new = [c for c in sorted(codes) if c not in have]
    blank = [c for c in sorted(codes) if c in have and blank_profile(have[c])]     # 예전 오류로 굳은 빈 줄일 수 있어 다시 묻는다
    cur_name = name.replace(".parquet", "-retry.json")                              # 빈 줄 다시 묻기 진행 위치(코드 하나, 종목 코드는 로그에 안 남김)
    cursor = (store.get_json(cur_name, {}) or {}).get("after")
    if cursor:                                                                      # 013이 계속되는 앞쪽 빈 줄이 뒤쪽을 막지 않게 돌려 가며 묻는다
        blank = [c for c in blank if c > cursor] + [c for c in blank if c <= cursor]
    todo = new + blank
    n = n_new = fail = stopped_at = 0
    got = False                                                                     # 저장할 줄을 받았는지(013만 온 빈 줄 다시 묻기는 저장할 것이 없다)
    requeried = filled = 0
    last_blank = None
    for code in todo[:limit]:
        again = code in have
        if again:
            requeried += 1
        try:
            row = company(fetch, key, codes[code])
        except HttpError:
            fail += 1
            if fail >= 10:
                stopped_at = 1
                log("회사 개황: 실패 10번 — 멈춤(한도일 수 있음), 다시 실행하면 이어서 한다")
                break
            continue
        if again:
            last_blank = code
            if row is None:
                n += 1
                sleep(0.1)
                continue                                   # 013: 빈 줄 그대로
            if not blank_profile(row):
                filled += 1
        else:
            n_new += 1
        have[code] = {"code": code, **(row or {"corp_code": codes[code], "induty_code": None, "corp_cls": None, "acc_mt": None})}
        if code in at:                                      # 이 파일에 있던 빈 줄을 그 자리에서 채운다
            have_own[at[code]] = have[code]
        else:
            have_own.append(have[code])
        got = True
        n += 1
        sleep(0.1)
    if got:
        store.put_frame(name, pd.DataFrame(have_own, columns=CORP_COLS))
    if last_blank and last_blank != cursor:
        store.put_json(cur_name, {"after": last_blank})
    mine = [have[c] for c in codes if c in have]                                    # 배정된 회사 가운데 줄이 있는 곳(빈 줄 포함)
    with_sector = sum(1 for r in mine if not _empty(r.get("induty_code")))
    still_blank = requeried - filled
    stopped = bool(stopped_at) or (n == 0 and fail >= 1)
    log(f"회사 개황: 이번에 {n}곳(새 회사 {n_new}곳) · 누적 {len(mine)}/{len(codes)}곳 · 업종 코드 있는 곳 {with_sector} · 실패 {fail}")
    log(f"회사 개황: 빈 줄 다시 물음 {requeried}곳 · 채워짐 {filled}곳 · 여전히 빔 {still_blank}곳")
    return {"done": n, "total": len(mine), "left": max(len(todo) - n, 0), "with_sector": with_sector,
            "requeried": requeried, "still_blank": still_blank, "stopped": stopped}


def fund_names(today: date) -> list[str]:
    return [f"{y}{D.REPORTS[r][0]}" for y in range(FIRST_YEAR, today.year + 1) for r in D.REPORTS]


LOST_MAX = 0.10                                  # 저장된 회사·열쇠·줄 가운데 새 응답에서 사라져도 되는 몫(정확히 10%는 통과)
_MISSING = object()
GROUP_MIN = 10                                   # (concept, fiscal_period) 묶음을 따로 보는 최소 옛 열쇠 수


def _int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _short(new: int, old: int) -> bool:
    """새 값이 옛 값의 (1 − LOST_MAX)보다 모자라면 True(정확히 같으면 통과, 부동소수 오차는 반올림으로 막는다)."""
    return new < round((1 - LOST_MAX) * old, 9)


def _blocked(old, ent, df: pd.DataFrame, n_items: int, batch_hit: bool) -> str | None:
    """모자란 응답이면 이유(건수 없는 고정 글), 아니면 None. 종목 코드·고유번호는 돌려주지 않는다."""
    old_has = old is not None and len(old) > 0
    known = ent is _MISSING or (isinstance(ent, dict) and _int(ent.get("rows")))
    m_rows = ent["rows"] if known and ent is not _MISSING else 0
    saved = old_has or not known or m_rows > 0
    if batch_hit:
        return "묶음 013인데 저장된 회사가 그 묶음에 있음"
    if n_items == 0:
        return "모든 묶음 013인데 저장된 줄이 있음" if saved else None
    if old_has:
        if not {"code", "concept", "fiscal_period"} <= set(old.columns):
            return "저장된 표의 열을 알 수 없음"
        oc, nc = set(old["code"].astype(str)), set(df["code"].astype(str))
        if len(oc - nc) > round(LOST_MAX * len(oc), 9):
            return "새 응답에서 사라진 회사가 10%를 넘음"
        common = oc & nc
        ok = set(map(tuple, old[old["code"].astype(str).isin(common)][["code", "concept", "fiscal_period"]].astype(str).values))
        nk = set(map(tuple, df[df["code"].astype(str).isin(common)][["code", "concept", "fiscal_period"]].astype(str).values))
        if _short(len(nk), len(ok)):
            return "계정 열쇠가 10% 넘게 줄었음"
        og, ng = {}, {}
        for c, k, f in ok:
            og[(k, f)] = og.get((k, f), 0) + 1
        for c, k, f in nk:
            ng[(k, f)] = ng.get((k, f), 0) + 1
        if any(n >= GROUP_MIN and _short(ng.get(g, 0), n) for g, n in og.items()):
            return "한 계정·기간의 열쇠가 10% 넘게 줄었음"
    elif saved:
        codes = ent.get("codes") if isinstance(ent, dict) else None
        if not _int(codes) or codes <= 0:
            return "저장 표가 없고 manifest 회사 수를 믿을 수 없음"
        if _short(int(df["code"].nunique()), codes):
            return "저장 표가 없고 회사 수가 manifest보다 10% 넘게 모자람"
        if _int(ent.get("rows")) and ent["rows"] > 0 and _short(len(df), ent["rows"]):
            return "저장 표가 없고 줄 수가 manifest보다 10% 넘게 모자람"
    return None


def fund_files(fetch: Fetch, store, key: str, corps: list[str], today: date, limit: int, log=print, sleep=time.sleep, years: list[int] | None = None,
               refresh: bool = True, *, codes: dict[str, str] | None = None) -> dict:
    """연도·보고서마다 파일 하나, 기록은 연도마다(여러 작업이 연도별로 나란히 받아도 서로 덮어쓰지 않게).
    받은 파일은 건너뛰되, refresh면 최근 2개 연도는 새 공시가 붙으므로 다시 받는다.
    모자란 응답은 '막힘'이다 — 그 보고서의 parquet·manifest를 쓰지 않고 done을 늘리지 않으며 stopped로 두고 다음 보고서로 넘어간다:
    (a) 묶음 하나가 013인데 저장된 표의 회사(codes: 종목코드→고유번호)가 그 묶음에 있다(codes가 None이면 건너뜀),
    (b) 모든 묶음이 013인데 저장된 줄(표·manifest rows·모르는 모양)이 있다, (c) 저장된 회사 중 새 응답에 없는 회사가 LOST_MAX(10%) 초과,
    (d) 양쪽에 있는 회사의 (회사, concept, fiscal_period) 열쇠가 전체 또는 (concept, fiscal_period) 묶음별(옛 열쇠 GROUP_MIN개 이상)로 90% 미만,
    (e) 저장 표는 없는데 manifest rows가 0보다 크거나 항목 모양을 모르면, manifest의 회사 수를 믿을 수 없거나 새 표의 회사 수·줄 수가 manifest의 90% 미만.
    막히지 않았는데 새 응답에 없는 회사는 옛 줄을 새 표 뒤에 붙여 두고 manifest에 'kept'(회사 수)를 적는다. 새 응답에 있는 회사는 새 줄만 쓴다.
    HttpError·'항목은 있는데 읽은 줄 0'은 막힘 검사보다 먼저 멈추고 break한다. 저장된 표를 읽다 나는 예외는 그대로 올린다."""
    ys = years or list(range(FIRST_YEAR, today.year + 1))
    mans = {y: store.get_json(f"kr/fund/manifest-{y}.json", {}) or {} for y in ys}
    todo = [(y, r) for y in ys for r in D.REPORTS if f"{y}{D.REPORTS[r][0]}" not in mans[y] or (refresh and y >= today.year - 1)]
    done, stopped = 0, False
    for y, reprt in todo[:limit]:
        name = f"{y}{D.REPORTS[reprt][0]}"
        old = store.get_frame(f"kr/fund/{name}.parquet")
        old_corps = None
        if codes is not None and old is not None and len(old) and "code" in old.columns:
            old_corps = {codes[c] for c in set(old["code"].astype(str)) if c in codes}
        rows, n_items, batch_hit = [], 0, False
        try:
            for i in range(0, len(corps), 100):
                batch = corps[i:i + 100]
                items = D.multi_accounts(fetch, key, batch, y, reprt)
                if not items and old_corps and old_corps & set(batch):
                    batch_hit = True                 # 저장된 회사가 있는 묶음이 비었다 — 남은 묶음은 더 묻지 않는다
                    break
                n_items += len(items)
                rows += D.to_rows(items, reprt, y)
                sleep(0.1)
        except HttpError as e:
            log(f"{name}: 실패({type(e).__name__}) — 멈춤, 다시 실행하면 이어서 한다")
            stopped = True
            break
        if n_items and not rows:   # 파일 단위 검사: 항목은 받았는데 하나도 못 읽으면 모르는 응답 — 저장하지 않고 멈춘다
            log(f"{name}: 읽은 줄 0 — 멈춤, 다시 실행하면 이어서 한다")
            stopped = True
            break
        df = pd.DataFrame(rows)
        ent = mans[y].get(name, _MISSING)
        why = _blocked(old, ent, df, n_items, batch_hit)
        if why:
            log(f"{name}: 모자란 응답({why}) — 저장하지 않고 갱신 표시도 남기지 않음, 저장된 줄 {0 if old is None else len(old)} · 받은 줄 {len(df)}")
            stopped = True
            continue
        kept = 0
        if old is not None and len(old) and len(df):
            lost = ~old["code"].astype(str).isin(set(df["code"].astype(str)))
            kept = int(old.loc[lost, "code"].astype(str).nunique())
            if kept:
                df = pd.concat([df, old[lost]], ignore_index=True)
        if len(df):
            store.put_frame(f"kr/fund/{name}.parquet", df)
        mans[y][name] = {"rows": int(len(df)), "codes": int(df["code"].nunique()) if len(df) else 0}
        if kept:
            mans[y][name]["kept"] = kept
        store.put_json(f"kr/fund/manifest-{y}.json", mans[y])
        done += 1
        log(f"{name}: 회사 {mans[y][name]['codes']} · 줄 {mans[y][name]['rows']}")
    return {"done": done, "left": max(len(todo) - done, 0), "files": sum(len(m) for m in mans.values()),
            "stopped": stopped}


def mark_refreshed(store, res: dict, today: date, year: int, refresh: bool) -> list[int]:
    """새 공시를 다시 받는 실행(refresh)이 남김없이 끝났으면 그 연도에 '갱신한 날'을 남긴다 — `kr/fund/refreshed-<연도>.json`.
    주문 없는 장부(설계 #172)는 신호일 뒤에 이 표시가 생겨야 그 달을 적는다. 연도마다 파일을 따로 둬 나란히 도는 작업이 서로 덮어쓰지 않는다."""
    if not refresh or res.get("left", 1) != 0:
        return []
    years = [year] if year else [today.year - 1, today.year]
    for y in years:
        store.put_json(f"kr/fund/refreshed-{y}.json", {"at": today.isoformat()})
    return years


XBRL_LAST = 2016                                 # 6차(설계 #188): 2011~2015 접수분 + 2016(API와 겹쳐 이음새 G1 확인용 — 2015 사업보고서·2016 분기)


def mode_of(year: int, reports: int, companies: int, workflow: str | None) -> str:
    """이 실행이 할 일: 'probe'(받지 않고 자료 관문 점검만), 'xbrl'(XBRL 원본으로 재무 만들기), 'api'(OpenDART API로 받기 — 원래 일).
    - 2011~2015(kr-data에서): reports ≥ 1이면 XBRL로 만들기(`fund_xbrl.build_year`, 이번 실행의 호출 상한 = reports × 100 — 하루 2만 건 한도를 나눠 쓴다).
      2015년 API 파일은 이미 받아 두었으므로 kr-data에서 2015에 reports를 주면 API가 아니라 XBRL이다.
    - reports 0이고 companies 0이면 점검(`fund_old.probe`, 2015년부터는 API 값과 맞춰 보기 포함).
      단 2017년 이후(XBRL_LAST 뒤)에서는 'prelim' — 7차(설계 #221) 잠정실적 공시 목록 받기(`events.fetch_prelim`, 2011~2025 전부를 한 번에, 이어서 함).
      kr-data에서 task=fund, years=2017-2017, reports=0으로 부른다(워크플로를 고치지 않고 쓰는 길).
    - 매주 도는 kr-fund-backfill에서는 언제나 원래 일(API) — 거기서 reports 0은 '회사 개황만 받는다'는 뜻이다."""
    if not year or workflow == "kr-fund-backfill":
        return "api"
    if year < FIRST_YEAR or (year <= XBRL_LAST and reports):
        return "xbrl" if reports else "probe"
    if not reports and not companies:
        return "prelim" if year > XBRL_LAST else "probe"
    return "api"


def xbrl_exit(res: dict, fatal) -> int:
    """XBRL 만들기 종료 코드: 키·한도·점검으로 멈췄거나, 끝낸 것 없이 호출만 한 채 전부 연결 실패면 1. 이번 실행 몫을 다 쓰고 남은 것은 0."""
    if res.get("멈춤") in fatal:
        return 1
    if not res.get("이번에 끝낸 보고서") and (res.get("남은 보고서(사실 포함)") or 0) >= 1 and (res.get("호출") or 0) >= 1:
        return 1
    return 0


def prelim_exit(res: dict) -> int:
    """잠정실적 목록: 멈춤이 있거나 일부라도 실패하면 1(다음 실행이 이어서 한다)."""
    return 1 if res.get("멈춤") is not None or (res.get("실패(다음에 다시)") or 0) >= 1 else 0


def probe_exit(res: dict) -> int:
    """점검: 멈춤이 있거나 응답 상태에 연결 실패가 있으면 1."""
    return 1 if res.get("멈춤") is not None or (res.get("응답 상태") or {}).get("연결 실패", 0) >= 1 else 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reports", type=int, default=40, help="이번에 받을 (연도·보고서) 수")
    ap.add_argument("--companies", type=int, default=5000, help="이번에 받을 회사 개황 수")
    ap.add_argument("--year", type=int, default=0, help="이 연도 재무만(0=전부)")
    ap.add_argument("--shard", default="0/1", help="회사 개황 조각 i/n")
    ap.add_argument("--no-refresh", action="store_true", help="이미 받은 파일은 최근 연도라도 다시 받지 않는다")
    a = ap.parse_args()
    key = os.environ.get("OPENDART_KEY")
    if not key or not configured():
        print("OPENDART_KEY 또는 R2 키 없음 → 건너뜀")
        return 0
    fetch, store = requests_fetch(), R2()
    codes = D.corp_codes(fetch, key)
    print(f"종목코드가 있는 회사 {len(codes)}곳")
    mode = mode_of(a.year, a.reports, a.companies, os.environ.get("GITHUB_WORKFLOW"))
    if mode == "xbrl":
        from . import fund_old, fund_xbrl
        listed, _ = fund_old.listed_by_month(store, a.year, codes)
        res = fund_xbrl.build_year(fetch, store, key, a.year, codes, max_calls=a.reports * 100, listed=listed,
                                   big=fund_xbrl.universe(store, codes, fund_old.sectors(store)))   # 2011~2019 후보 크기였던 비금융 회사(설계 #188)
        return xbrl_exit(res, fund_old.FATAL)
    if mode == "prelim":
        from . import events
        res = events.fetch_prelim(fetch, store, key, events.prelim_targets(store, codes))
        return prelim_exit(res)
    if mode == "probe":
        from . import fund_old
        alive = fund_old.alive_codes(store)
        listed, cover = fund_old.listed_by_month(store, a.year, codes, alive)
        api = None
        if a.year >= FIRST_YEAR:                                         # API가 있는 해: XBRL에서 꺼낸 값을 API 값과 맞춰 본다(파서 검증)
            from . import xbrl
            api = xbrl.api_index([store.get_frame(f"kr/fund/{y}{t}.parquet")
                                  for y, t in ((a.year - 1, "FY"), (a.year, "Q1"), (a.year, "Q2"), (a.year, "Q3"), (a.year, "FY"))])
        res = fund_old.probe(fetch, key, a.year, 150, fund_old.alive_corps(store, codes),
                             corps=set(codes.values()), listed=listed, sectors=fund_old.sectors(store), cover=cover, api=api,
                             stock_of={corp: code for code, corp in codes.items()})
        return probe_exit(res)
    bad = False
    if a.reports:
        res = fund_files(fetch, store, key, [codes[c] for c in sorted(codes)], date.today(), a.reports, years=[a.year] if a.year else None,
                         refresh=not a.no_refresh, codes=codes)
        print("재무:", res)
        mark_refreshed(store, res, date.today(), a.year, refresh=not a.no_refresh)
        bad = bool(res.get("stopped"))
    if a.companies:                                                      # 재무가 멈춰도 개황은 이어서 시도한다
        try:
            o = corp_overlap(store)
            print(f"회사 개황 겹침 점검: 여러 파일에 있는 회사 {o['overlap']}곳 · 값이 다른 회사 {o['differ']}곳 · "
                  f"옛 규칙이면 빈 줄이 이긴 회사 {o['blank_wins']}곳 · 옛 규칙과 업종 코드가 다른 회사 {o['sector_changed']}곳")
        except Exception as e:  # noqa: BLE001 — 점검일 뿐이라 받기를 막지 않는다. 종류만 남긴다
            print(f"회사 개황 겹침 점검 못함({type(e).__name__})")
        i, n = (int(x) for x in a.shard.split("/"))
        res = corp_table(fetch, store, key, codes, a.companies, shard=(i, n))
        print("개황:", res)
        bad = bad or bool(res.get("stopped"))
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
