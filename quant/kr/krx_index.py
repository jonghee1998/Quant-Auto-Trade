"""KRX OPEN API 지수·ETF 일별 받기(설계 #259): python -m quant.kr.krx_index --what idx|etf [--probe] [--calls 9000] | --names 날짜,날짜

10차(최종 목표 첫 공식 답)는 코스피200 총수익(K)과 국내 상장 ETF 검산(G2·G3)이 필요하다.
- 지수: 'KOSPI 시리즈 일별시세정보'(idx/kospi_dd_trd). 하루 한 번 부르면 그날 KOSPI 시리즈 지수 전부(코스피 200 포함)가 온다.
- ETF: 'ETF 일별매매정보'(etp/etf_bydd_trd). 그날 상장 ETF 전부가 오지만 실험에 쓰는 것만 남긴다
  (코스피200 대표 069500, 이름이나 기초지수 이름에 S&P500이 든 것, 그리고 2026-12-03부터 미국 주식 ETF 전부 — 후보 장부 `ledger_cand`).
- 2010-01-04부터 어제까지 평일만 부른다. 휴장일은 빈 응답 → manifest에 0줄로 적어 다시 부르지 않는다.
- 하루 한도(키 1개 10,000번)를 넘지 않게 --calls로 끊고, 받은 날은 건너뛴다. 실패하면 받은 데까지 저장하고 멈춘다.
- 키: KRX_API_KEY + 서비스별 이용신청(지수 'KOSPI 시리즈 일별시세정보', 증권상품 'ETF 일별매매정보'). 없으면 401.
- 약관: 비상업적 이용, 재배포 금지 → 원자료는 R2(`kr/idx/<연도>.parquet`, `kr/etf/<연도>.parquet`)에만. 로그에는 건수만.
- `--what etf_all`(15차 설계 #323): 같은 서비스에서 레버리지·인버스만 빼고 모든 ETF 줄(거래량 포함)을 `kr/etf_all/<연도>.parquet` + manifest에 따로 둔다.
"""
from __future__ import annotations

import argparse
import os
import time
from datetime import date, timedelta

import pandas as pd

from quant.ingest.http import Fetch, HttpError, get_json
from quant.ingest.krx import BASE, FIRST, ident, num

SERVICES = {"idx": "idx/kospi_dd_trd", "etf": "etp/etf_bydd_trd", "etf_all": "etp/etf_bydd_trd"}
IDX_FIELDS = {"IDX_CLSS": "cls", "IDX_NM": "name", "CLSPRC_IDX": "close", "CMPPREVDD_IDX": "chg", "FLUC_RT": "flt_rt",
              "OPNPRC_IDX": "open", "HGPRC_IDX": "high", "LWPRC_IDX": "low", "ACC_TRDVOL": "volume", "ACC_TRDVAL": "value", "MKTCAP": "mcap"}
ETF_FIELDS = {"TDD_CLSPRC": "close", "NAV": "nav", "FLUC_RT": "flt_rt", "CMPPREVDD_PRC": "chg", "TDD_OPNPRC": "open", "TDD_HGPRC": "high",
              "TDD_LWPRC": "low", "ACC_TRDVOL": "volume", "ACC_TRDVAL": "value", "MKTCAP": "mcap", "INVSTASST_NETASST_TOTAMT": "net_assets",
              "LIST_SHRS": "shares", "IDX_IND_NM": "index_name", "OBJ_STKPRC_IDX": "index_close", "CMPPREVDD_IDX": "index_chg",
              "FLUC_RT_IDX": "index_flt_rt"}
KNOWN_EXTRA = {"BAS_DD"}
KODEX200 = "069500"
IDX_COLS = ["date", "cls", "name", "close", "ret", "open", "high", "low", "volume", "value", "mcap"]
ETF_COLS = ["date", "code", "name", "close", "nav", "ret", "net_assets", "index_name", "index_close", "value", "shares"]
ETF_ALL_COLS = ETF_COLS + ["volume"]
LEV_WORDS = ("레버리지", "인버스", "2X", "3X")                              # 15차(설계 #323) 전체 ETF 판에서 빼는 이름


def _norm(s) -> str:
    return str(s or "").replace(" ", "").upper()


def tr200(name: str | None, index_name: str | None) -> bool:
    """기초지수가 '코스피 200 TR'인 ETF(그 줄의 기초지수 값 = 코스피 200 총수익 지수). KOSPI 시리즈 서비스에는 TR 지수가 없다(probe 2026-12-02)."""
    return _norm(index_name) == "코스피200TR" or ("200TR" in _norm(name) and "레버리지" not in _norm(name) and "인버스" not in _norm(name))


def keep_etf(code: str | None, name: str | None, index_name: str | None) -> bool:
    """실험에 쓰는 ETF만: 코스피200 대표(069500), 코스피 200 TR 추종(총수익 지수 값), S&P500 이름이 든 것(검산 G2·G3용),
    미국 주식 ETF(후보 장부의 퀄리티·러셀2000·배당다우존스·나스닥100 등 — 이 줄을 넣은 날부터 앞으로만 쌓인다)."""
    return code == KODEX200 or tr200(name, index_name) or "S&P500" in _norm(name) or "S&P500" in _norm(index_name) or us_like(name, index_name)


def raw(fetch: Fetch, what: str, d: date, key: str) -> list[dict]:
    """하루치 원본 줄. 휴장일은 빈 목록. 요청한 날과 다른 날이 오면 멈춘다."""
    if what not in SERVICES:
        raise ValueError(f"what: {sorted(SERVICES)} 중 하나")
    data = get_json(fetch, f"{BASE}/{SERVICES[what]}.json", {"basDd": d.strftime("%Y%m%d")}, {"AUTH_KEY": key}, source=f"krx/{what}")
    rows = data.get("OutBlock_1") or data.get("outBlock_1") or data.get("output") or []
    if isinstance(rows, dict):
        rows = [rows]
    want = d.strftime("%Y%m%d")
    for r in rows:
        got = str(r.get("BAS_DD") or r.get("basDd") or "").replace("-", "").replace("/", "").strip()
        if got and got != want:
            raise HttpError(f"krx/{what}: 요청한 날({want})과 다른 날({got})이 왔다")
    return rows


def idx_rows(rows: list[dict], d: date) -> list[dict]:
    out = []
    for r in rows:
        v = {dst: r.get(src) for src, dst in IDX_FIELDS.items()}
        name = str(v.get("name") or "").strip()
        if not name:
            continue
        flt = num(v.get("flt_rt"))
        out.append({"date": d.isoformat(), "cls": str(v.get("cls") or "").strip(), "name": name, "close": num(v.get("close")),
                    "ret": None if flt is None else flt / 100.0, "open": num(v.get("open")), "high": num(v.get("high")),
                    "low": num(v.get("low")), "volume": num(v.get("volume")), "value": num(v.get("value")), "mcap": num(v.get("mcap"))})
    return out


def etf_rows(rows: list[dict], d: date) -> list[dict]:
    out = []
    for r in rows:
        v = {dst: r.get(src) for src, dst in ETF_FIELDS.items()}
        code, _isin, name = ident(r)
        index_name = str(v.get("index_name") or "").strip() or None
        if not code or not keep_etf(code, name, index_name):
            continue
        flt = num(v.get("flt_rt"))
        out.append({"date": d.isoformat(), "code": code, "name": name, "close": num(v.get("close")), "nav": num(v.get("nav")),
                    "ret": None if flt is None else flt / 100.0, "net_assets": num(v.get("net_assets")), "index_name": index_name,
                    "index_close": num(v.get("index_close")), "value": num(v.get("value")), "shares": num(v.get("shares"))})
    return out


def etf_all_rows(rows: list[dict], d: date) -> list[dict]:
    """15차(설계 #323, 같은 지수 ETF 상대 괴리): 레버리지·인버스를 뺀 그날 모든 ETF 줄(거래량 포함). 경로 `kr/etf_all/` — 기존 `kr/etf/`와 장부는 그대로."""
    out = []
    for r in rows:
        v = {dst: r.get(src) for src, dst in ETF_FIELDS.items()}
        code, _isin, name = ident(r)
        if not code or any(w in _norm(name) for w in LEV_WORDS):
            continue
        flt = num(v.get("flt_rt"))
        out.append({"date": d.isoformat(), "code": code, "name": name, "close": num(v.get("close")), "nav": num(v.get("nav")),
                    "ret": None if flt is None else flt / 100.0, "net_assets": num(v.get("net_assets")),
                    "index_name": str(v.get("index_name") or "").strip() or None, "index_close": num(v.get("index_close")),
                    "value": num(v.get("value")), "shares": num(v.get("shares")), "volume": num(v.get("volume"))})
    return out


PARSE = {"idx": (idx_rows, IDX_COLS), "etf": (etf_rows, ETF_COLS), "etf_all": (etf_all_rows, ETF_ALL_COLS)}


def weekdays(first: date, last: date) -> list[date]:
    n = (last - first).days + 1
    return [first + timedelta(days=i) for i in range(max(n, 0)) if (first + timedelta(days=i)).weekday() < 5]


def run(fetch: Fetch, store, key: str, what: str, calls: int, *, last: date | None = None, recheck: int = 0, log=print, sleep=time.sleep) -> dict:
    """아직 안 받은 평일을 calls번까지 부른다. 해마다 parquet 하나(받은 줄을 덧붙임), manifest는 {날짜: 줄 수}(휴장일 0).
    recheck: last에서 그 날수 안의 '줄 0'(휴장일로 적힌) 날을 다시 부른다 — 매일 이어 받을 때 아직 안 올라온 날을 휴장일로 굳히지 않으려고."""
    parse, cols = PARSE[what]
    last = last or (date.today() - timedelta(days=1))
    man = store.get_json(f"kr/{what}/manifest.json", {}) or {}
    if recheck:
        lo = last - timedelta(days=recheck)
        for k_ in [k for k, v in man.items() if not v and date.fromisoformat(k) > lo]:
            man.pop(k_)
    todo = [d for d in weekdays(FIRST, last) if d.isoformat() not in man]
    buf: dict[int, list[dict]] = {}
    n_calls, stopped = 0, None

    def flush():
        for y, rows in sorted(buf.items()):
            if not rows:
                continue
            old = store.get_frame(f"kr/{what}/{y}.parquet")
            new = pd.DataFrame(rows, columns=cols)
            df = new if old is None or old.empty else pd.concat([old, new], ignore_index=True)
            df = df.drop_duplicates(subset=[c for c in ("date", "name", "code") if c in df.columns], keep="last")
            store.put_frame(f"kr/{what}/{y}.parquet", df.sort_values("date").reset_index(drop=True))
        buf.clear()
        store.put_json(f"kr/{what}/manifest.json", man)

    for d in todo:
        if n_calls >= calls:
            stopped = "calls"
            break
        try:
            rows = parse(raw(fetch, what, d, key), d)
        except HttpError as e:
            stopped = f"{type(e).__name__}: {str(e)[:100]}"
            break
        n_calls += 1
        man[d.isoformat()] = len(rows)
        buf.setdefault(d.year, []).extend(rows)
        if len(buf) > 1 or sum(len(v) for v in buf.values()) > 200_000:
            flush()
        sleep(0.12)
    flush()
    got = sorted(k for k, v in man.items() if v)
    s = {"what": what, "calls": n_calls, "left": max(len(todo) - n_calls, 0), "days_with_rows": len(got), "holidays": sum(1 for v in man.values() if not v),
         "first": got[0] if got else None, "last": got[-1] if got else None, "rows": int(sum(man.values())), "stopped": stopped}
    log(f"krx {what} 요약: {s}")
    return s


def load(store, what: str) -> pd.DataFrame:
    """R2에 받아 둔 해마다 파일을 이어 붙인다(없으면 빈 표)."""
    man = store.get_json(f"kr/{what}/manifest.json", {}) or {}
    years = sorted({int(k[:4]) for k, v in man.items() if v})
    parts = [f for y in years if (f := store.get_frame(f"kr/{what}/{y}.parquet")) is not None]
    if not parts:
        return pd.DataFrame(columns=PARSE[what][1])
    df = pd.concat(parts, ignore_index=True)
    df["date"] = pd.to_datetime(df["date"])
    return df.sort_values("date").reset_index(drop=True)


def probe(fetch: Fetch, d: date, key: str, log=print) -> dict:
    """첫 실행용: 응답이 오나, 아는 필드가 다 있나. 지수는 '200'이 든 지수 이름(공개 지수명)과 TR 여부, ETF는 건수·있는지만."""
    out = {}
    for what, fields in (("idx", IDX_FIELDS), ("etf", ETF_FIELDS)):
        try:
            rows = raw(fetch, what, d, key)
        except HttpError as e:
            out[what] = {"오류": str(e)[:120]}
            log(f"krx probe {what} {d}: {out[what]}")
            continue
        keys = sorted({k for r in rows for k in r})
        info = {"줄 수": len(rows), "필드 수": len(keys),
                "모르는 필드": [k for k in keys if k not in fields and k not in KNOWN_EXTRA and k not in ("ISU_CD", "ISU_SRT_CD", "ISU_NM", "ISU_ABBRV")],
                "없는 필드": [k for k in fields if k not in keys]}
        if what == "idx":
            names = sorted({str(r.get("IDX_NM") or "").strip() for r in rows})
            k200 = [n for n in names if "200" in n and "코스피" in n]
            info.update({"코스피200 계열 지수 이름": k200[:30], "코스피 200 있음": "코스피 200" in names,
                         "TR 이름 있음": any("TR" in _norm(n) for n in k200)})
        else:
            kept = etf_rows(rows, d)
            info.update({"남기는 줄": len(kept), "069500 있음": any(r["code"] == KODEX200 for r in kept),
                         "S&P500 이름 ETF 수": sum(1 for r in kept if "S&P500" in _norm(r["name"]) or "S&P500" in _norm(r["index_name"])),
                         "코스피 200 TR 추종 ETF 수": sum(1 for r in kept if tr200(r["name"], r["index_name"])),
                         "NAV 있는 줄": sum(1 for r in kept if r["nav"] is not None)})
        out[what] = info
        log(f"krx probe {what} {d}: {info}")
    return out


US_WORDS = ("미국", "나스닥", "NASDAQ", "S&P", "다우존스", "DOWJONES", "RUSSELL", "러셀", "PHLX", "필라델피아")   # 18차 K1 실시간 줄 그릇과 같게(2026-12-05)


def us_like(name: str | None, index_name: str | None) -> bool:
    """이름이나 기초지수 이름이 미국 주식을 가리키는 ETF(13차 S2 실행 가능 점검용)."""
    n, i = _norm(name), _norm(index_name)
    return any(_norm(w) in n or _norm(w) in i for w in US_WORDS)


def hedged(name: str | None) -> bool:
    """환헤지 표시: 국내 ETF 이름 끝의 '(H)'."""
    return "(H)" in _norm(name)


def etf_names(fetch: Fetch, store, key: str, asked: list[date], *, log=print, sleep=time.sleep, back: int = 7) -> dict:
    """정한 날마다(휴장이면 앞 평일로 최대 back일) 상장 ETF 전부를 한 번 불러 미국 주식 ETF의 이름·기초지수·환헤지 표시만 남긴다.
    R2 `kr/etf_names/<그날>.json`({date, asked, rows:[{code, name, index_name, hedged}]}) + `kr/etf_names/manifest.json`. 로그에는 건수만."""
    man = store.get_json("kr/etf_names/manifest.json", {}) or {}
    out = {}
    for a in asked:
        d, rows = a, []
        for _ in range(back):
            while d.weekday() >= 5:
                d -= timedelta(days=1)
            rows = raw(fetch, "etf", d, key)
            sleep(0.12)
            if rows:
                break
            d -= timedelta(days=1)
        if not rows:
            log(f"{a}: {back}일 안에 줄이 없음")
            out[a.isoformat()] = None
            continue
        kept = []
        for r in rows:
            code, _isin, name = ident(r)
            index_name = str(r.get("IDX_IND_NM") or "").strip() or None
            if code and us_like(name, index_name):
                kept.append({"code": code, "name": name, "index_name": index_name, "hedged": hedged(name)})
        kept.sort(key=lambda x: x["code"])
        store.put_json(f"kr/etf_names/{d.isoformat()}.json", {"date": d.isoformat(), "asked": a.isoformat(), "rows": kept})
        man[a.isoformat()] = {"date": d.isoformat(), "all": len(rows), "kept": len(kept), "unhedged": sum(1 for k in kept if not k["hedged"])}
        out[a.isoformat()] = man[a.isoformat()]
        log(f"ETF 이름 {a} → {d}: 전체 {len(rows)} · 미국 주식 {len(kept)} · 환노출 {man[a.isoformat()]['unhedged']}")
    store.put_json("kr/etf_names/manifest.json", man)
    return out


def load_names(store, asked: str) -> pd.DataFrame | None:
    """etf_names가 남긴 그날 목록(없으면 None)."""
    m = (store.get_json("kr/etf_names/manifest.json", {}) or {}).get(asked)
    if not m:
        return None
    js = store.get_json(f"kr/etf_names/{m['date']}.json", None)
    return None if js is None else pd.DataFrame(js["rows"], columns=["code", "name", "index_name", "hedged"])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--what", choices=["idx", "etf", "both", "etf_all"], default="both", help="etf_all: 레버리지·인버스 뺀 모든 ETF → kr/etf_all/(15차)")
    ap.add_argument("--calls", type=int, default=4500, help="이번 실행에서 부를 최대 횟수(서비스마다)")
    ap.add_argument("--probe", action="store_true", help="하루만 불러 응답 형식만 확인(저장하지 않음)")
    ap.add_argument("--probe-date", default="2015-06-15")
    ap.add_argument("--recheck", type=int, default=0, help="최근 며칠 안의 '줄 0' 날을 다시 부른다(매일 이어 받기용)")
    ap.add_argument("--names", default="", help="쉼표로 나눈 날짜(예 2026-11-30,2025-11-28)마다 미국 주식 ETF 이름 목록만 저장")
    a = ap.parse_args()
    key = os.environ.get("KRX_API_KEY")
    if not key:
        print("KRX_API_KEY 없음 → 건너뜀")
        return 0
    from quant.ingest.http import requests_fetch
    if a.probe:
        res = probe(requests_fetch(), date.fromisoformat(a.probe_date), key)
        return 0 if all("오류" not in v for v in res.values()) else 1
    from quant.dl.store import R2, configured
    if not configured():
        print("R2 키 없음 → 건너뜀")
        return 0
    if a.names:
        res = etf_names(requests_fetch(), R2(), key, [date.fromisoformat(x.strip()) for x in a.names.split(",") if x.strip()])
        return 0 if all(v for v in res.values()) else 1
    store, ok = R2(), True
    for what in (["idx", "etf"] if a.what == "both" else [a.what]):
        s = run(requests_fetch(), store, key, what, a.calls, recheck=a.recheck)
        ok = ok and (s["stopped"] in (None, "calls"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
