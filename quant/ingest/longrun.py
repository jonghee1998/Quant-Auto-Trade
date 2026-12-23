"""오래된 공개 자료 받기(12차 발견용, 설계 #274 · 13차 #300): python -m quant.ingest.longrun --what shiller|fred|jst [--probe]

- Shiller `ie_data.xls`(1871~ 월: S&P 종합 가격·배당·이익·CPI·장기금리·CAPE). 실러 교수 자료는 예일 주소에서 shillerdata.com으로
  옮겨 갔다 → 그 첫 화면에서 ie_data.xls 링크를 찾고, 없으면 예일 주소를 쓴다. 키 없음.
- FRED 월 시장 금리 `AAA`·`BAA`(1919~)·`TB3MS`(1934~)·`GS10`(1953~): 시장 금리의 월평균이라 사후 수정이 없다 →
  ALFRED 첫 발표값 대신 '그 달 1일 + 45일'에 알았다고 본다(`sources.FRED_MARKET_MONTHLY`와 같은 규칙). 키는 FRED_API_KEY.
- 원자료는 R2에만: `longrun/raw/<받은 날>/<이름>` + 긴 표 `longrun/<이름>.parquet`(date, series, value[, release_date]) +
  `longrun/manifest.json`(SHA-256·받은 날·기간). 로그에는 건수·기간만. HTTP는 주입받는다(테스트는 가짜 응답).
- 늦춰 쓰기(이익 3개월·CPI 1개월 등)는 여기서 하지 않는다 — 쓰는 쪽(12차 코드)이 설계대로 한다.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import os
import re
import time

import pandas as pd

from .http import Fetch, HttpError, get_bytes, get_json, get_text, redact
from .keep import shrunk

SHILLER_HOME = "https://shillerdata.com/"
SHILLER_YALE = "http://www.econ.yale.edu/~shiller/data/ie_data.xls"
_XLS = re.compile(r"""((?:https?:)?//[^"'\s<>]+?ie_data\.xls[^"'\s<>]*)""", re.IGNORECASE)   # shillerdata.com은 '//img1.wsimg.com/…' 꼴
FRED_URL = "https://api.stlouisfed.org/fred/series/observations"
JST_PAGES = ("https://www.macrohistory.net/database/", "https://www.macrohistory.net/", "https://www.nber.org/research/data/jorda-schularick-taylor-macrohistory")
_JST = re.compile(r"""href=["']([^"']*JST[^"']*\.(?:xlsx|dta|csv)[^"']*)["']""", re.IGNORECASE)
JST_COLS = ("year", "iso", "country", "eq_tr", "eq_dp", "eq_capgain", "xrusd", "bill_rate", "bond_tr", "cpi")
FRED_LONG = {"AAA": "1919-01-01", "BAA": "1919-01-01", "TB3MS": "1934-01-01", "GS10": "1953-04-01"}
FRED_LAG_DAYS = 45
SHILLER_COLS = {"date": "date", "p": "P", "d": "D", "e": "E", "cpi": "CPI", "rate gs10": "GS10", "long interest rate gs10": "GS10",
                "cape": "CAPE", "tr cape": "TR_CAPE", "real price": "REAL_P", "real total return price": "REAL_TR_P",
                "real dividend": "REAL_D", "real earnings": "REAL_E", "monthly total bond returns": "BOND_TR"}


# ---------------------------------------------------------------- Shiller

def shiller_url(fetch: Fetch, sleep=time.sleep, log=None) -> tuple[str, str]:
    """(주소, 어디서 찾았나). shillerdata.com 첫 화면의 ie_data.xls 링크 → 없으면 예일 옛 주소. log가 있으면 찾은 흔적을 적는다(probe)."""
    try:
        html = get_text(fetch, SHILLER_HOME, source="shiller/home", sleep=sleep).replace("&amp;", "&")
        m = _XLS.search(html)
        if m:
            u = m.group(1)
            return ("https:" + u if u.startswith("//") else u), "shillerdata.com"
        if log:
            links = re.findall(r"""href=["']([^"']+)["']""", html)
            log(f"shillerdata.com: 글자 {len(html):,} · 링크 {len(links)} · xls 든 링크 {[x[:120] for x in links if 'xls' in x.lower()][:5]}")
    except HttpError as e:
        if log:
            log(f"shillerdata.com: {str(e)[:120]}")
    return SHILLER_YALE, "yale"


def _month(x) -> pd.Timestamp | None:
    """실러 날짜 1871.01 = 1월, 1871.1 = 10월(소수 둘째 자리까지가 달)."""
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    if v != v:
        return None
    y = int(v)
    m = int(round((v - y) * 100))
    if not 1 <= m <= 12 or y < 1800:
        return None
    return pd.Timestamp(y, m, 1)


def parse_shiller(sheet: pd.DataFrame) -> pd.DataFrame:
    """'Data' 시트(머리글 없이 읽은 표) → 긴 표(date = 그 달 1일, series, value). 머리글 줄은 'Date'·'CAPE'가 든 줄."""
    hdr = None
    for i in range(min(len(sheet), 40)):                                   # 맨 앞 칸이 'Date'이고 'P'가 있는 줄(오른쪽 다른 작은 표의 머리글에 속지 않게)
        cells = [str(c).strip().lower() for c in sheet.iloc[i].tolist()]
        if cells and cells[0] == "date" and "p" in cells:
            hdr = i
            break
    if hdr is None:
        raise ValueError("실러 표에서 머리글 줄(Date·P·CAPE)을 못 찾음")
    names = [str(c).strip().lower() for c in sheet.iloc[hdr].tolist()]

    def joined(j):                                                         # 여러 줄로 나뉜 머리글(예: Monthly / Total / Bond / Returns)
        parts = [str(sheet.iat[i, j]).strip() for i in range(max(0, hdr - 4), hdr + 1)]
        return " ".join(" ".join(p for p in parts if p and p.lower() != "nan").lower().split())
    keep, seen = {}, set()
    for j, n in enumerate(names):                                          # 같은 이름이 또 나오면 처음 것만(오른쪽 다른 표)
        key = n if n in SHILLER_COLS else joined(j)
        if key in SHILLER_COLS and SHILLER_COLS[key] not in seen:
            keep[j] = SHILLER_COLS[key]
            seen.add(SHILLER_COLS[key])
    if "date" not in [SHILLER_COLS.get(n) for n in names]:
        raise ValueError("Date 열이 없음")
    dj = next(j for j, n in keep.items() if n == "date")
    rows = []
    for i in range(hdr + 1, len(sheet)):
        t = _month(sheet.iat[i, dj])
        if t is None:
            continue
        for j, name in keep.items():
            if name == "date":
                continue
            v = pd.to_numeric(sheet.iat[i, j], errors="coerce")
            if v == v:
                rows.append((t, name, float(v)))
    df = pd.DataFrame(rows, columns=["date", "series", "value"])
    if df.empty:
        raise ValueError("실러 표가 비었다")
    return df.drop_duplicates(["date", "series"], keep="last").sort_values(["series", "date"]).reset_index(drop=True)


def read_xls(blob: bytes) -> pd.DataFrame:
    return pd.read_excel(io.BytesIO(blob), sheet_name="Data", header=None)


# ---------------------------------------------------------------- JST Macrohistory(연, 1870~, 18개국) — 13차 설계 #300 ⑥ 긴 역사 부호 점검

def jst_url(fetch: Fetch, sleep=time.sleep, log=None) -> str | None:
    """macrohistory.net(또는 NBER) 쪽에서 JST 자료 링크를 찾는다. xlsx를 먼저, 판(R6 등) 번호가 큰 것을 먼저."""
    found = []
    for page in JST_PAGES:
        try:
            html = get_text(fetch, page, source="jst/page", sleep=sleep).replace("&amp;", "&")
        except HttpError as e:
            if log:
                log(f"jst {page}: {str(e)[:100]}")
            continue
        for u in _JST.findall(html):
            if u.startswith("//"):
                u = "https:" + u
            elif u.startswith("/"):
                u = re.match(r"https?://[^/]+", page).group(0) + u
            found.append(u)
        if log:
            log(f"jst {page}: 링크 {len(found)}개 {[x[:120] for x in found[:6]]}")
        if found:
            break
    if not found:
        return None
    def rank(u):
        m = re.search(r"R(\d+)", u)
        return (u.lower().split("?")[0].endswith(".xlsx"), int(m.group(1)) if m else 0)
    return sorted(found, key=rank, reverse=True)[0]


def parse_jst(df: pd.DataFrame) -> pd.DataFrame:
    """JST 표(나라·해마다 한 줄) → 긴 표(date = 그해 12월 31일, iso, series, value). 숫자 열만, 있는 것만."""
    cols = {c.lower().strip(): c for c in df.columns}
    if "year" not in cols or "iso" not in cols:
        raise ValueError("JST 표에 year·iso 열이 없다")
    keep = [cols[c] for c in JST_COLS if c in cols and c not in ("year", "iso", "country")]
    long = df.melt(id_vars=[cols["year"], cols["iso"]], value_vars=keep, var_name="series", value_name="value")
    long.columns = ["year", "iso", "series", "value"]
    long["value"] = pd.to_numeric(long["value"], errors="coerce")
    long = long.dropna(subset=["value"])
    long["date"] = pd.to_datetime(long["year"].astype(int).astype(str) + "-12-31")
    long["series"] = long["series"].str.lower()
    return long[["date", "iso", "series", "value"]].sort_values(["iso", "series", "date"]).reset_index(drop=True)


def read_jst(blob: bytes, url: str) -> pd.DataFrame:
    if url.lower().split("?")[0].endswith(".dta"):
        return pd.read_stata(io.BytesIO(blob))
    if url.lower().split("?")[0].endswith(".csv"):
        return pd.read_csv(io.BytesIO(blob))
    return pd.read_excel(io.BytesIO(blob), sheet_name=0)


# ---------------------------------------------------------------- FRED 월 시장 금리(1919~)

def fred_long(fetch: Fetch, series: str, api_key: str, sleep=time.sleep) -> pd.DataFrame:
    params = {"series_id": series, "observation_start": FRED_LONG[series], "api_key": api_key, "file_type": "json"}
    data = get_json(fetch, FRED_URL, params, source=f"fred/{series}", sleep=sleep)
    rows = []
    for o in data.get("observations", []):
        v = pd.to_numeric(o.get("value"), errors="coerce")
        if v != v:
            continue
        ref = pd.Timestamp(o["date"])
        rows.append((ref, series, float(v), ref + pd.Timedelta(days=FRED_LAG_DAYS)))
    return pd.DataFrame(rows, columns=["date", "series", "value", "release_date"])


# ---------------------------------------------------------------- 저장

def _record(store, man: dict, name: str, blob: bytes, df: pd.DataFrame, today: str, src: str) -> dict:
    store.put(f"longrun/raw/{today}/{name}", blob)
    store.put_frame(f"longrun/{name.split('.')[0]}.parquet", df)
    man[name.split(".")[0]] = {"rows": int(len(df)), "series": sorted(df["series"].unique().tolist()), "first": str(df["date"].min().date()),
                               "last": str(df["date"].max().date()), "sha256": hashlib.sha256(blob).hexdigest(), "vintage": today, "source": src}
    store.put_json("longrun/manifest.json", man)
    return man


def _why_shrunk(store, name: str, df: pd.DataFrame, by) -> str | None:
    """저장 직전 검사: 저장본(`_record`가 쓰는 longrun/<첫 점 앞>.parquet)보다 모자라면 이유. 읽기 예외는 그대로 올린다."""
    return shrunk(store.get_frame(f"longrun/{name.split('.')[0]}.parquet"), df, by)


def run(fetch: Fetch, store, what: str, *, api_key: str = "", log=print, sleep=time.sleep, today: str | None = None, probe: bool = False) -> dict:
    today = today or pd.Timestamp.now(tz="UTC").strftime("%Y-%m-%d")
    man = (store.get_json("longrun/manifest.json", {}) or {}) if store is not None else {}
    got, bad, kept = [], [], []
    if what == "shiller":
        url, src = shiller_url(fetch, sleep, log if probe else None)
        try:
            blob = get_bytes(fetch, url, source="shiller/xls", sleep=sleep)
            sh = read_xls(blob)
            if probe:                                                      # 공개 자료의 머리글 모양만(머리글 4줄 전부 칸 + 첫 자료 줄)
                for i in range(3, min(10, len(sh))):
                    log(f"  시트 {i}: " + " | ".join(f"{j}:{str(x)[:18]}" for j, x in enumerate(sh.iloc[i].tolist()) if str(x) != "nan"))
            df = parse_shiller(sh)
        except (HttpError, ValueError) as e:
            log(f"shiller: 실패({type(e).__name__}: {str(e)[:120]}) · 찾은 곳 {src}")
            return {"받음": [], "실패": ["shiller"]}
        span = f"{df['date'].min().date()}~{df['date'].max().date()}"
        log(f"shiller({src}): 줄 {len(df):,} · 열 {sorted(df['series'].unique())} · {span}")
        if not probe:
            why = _why_shrunk(store, "ie_data.xls", df, ("series",))
            if why:
                log(f"shiller: 덮지 않음({why})")
                return {"받음": [], "실패": ["shiller"], "덮지 않음": ["shiller"]}
            _record(store, man, "ie_data.xls", blob, df, today, src)
        got.append("shiller")
    elif what == "jst":
        url = jst_url(fetch, sleep, log if probe else None)
        if not url:
            log("jst: 자료 링크를 못 찾음")
            return {"받음": [], "실패": ["jst"]}
        try:
            blob = get_bytes(fetch, url, source="jst/file", sleep=sleep)
            raw_df = read_jst(blob, url)
            df = parse_jst(raw_df)
        except (HttpError, ValueError) as e:
            log(f"jst: 실패({type(e).__name__}: {str(e)[:120]})")
            return {"받음": [], "실패": ["jst"]}
        log(f"jst: 줄 {len(df):,} · 나라 {df['iso'].nunique()} · 열 {sorted(df['series'].unique())} · {df['date'].min().year}~{df['date'].max().year}")
        if not probe:
            jname = "jst" + ("." + url.lower().split("?")[0].rsplit(".", 1)[-1])
            why = _why_shrunk(store, jname, df, ("iso", "series"))
            if why:
                log(f"jst: 덮지 않음({why})")
                return {"받음": [], "실패": ["jst"], "덮지 않음": ["jst"]}
            _record(store, man, jname, blob, df, today, url.split("?")[0][:200])
        got.append("jst")
    elif what == "fred":
        if not api_key:
            log("FRED_API_KEY 없음 → 건너뜀")
            return {"받음": [], "실패": list(FRED_LONG)}
        for s in FRED_LONG:
            try:
                df = fred_long(fetch, s, api_key, sleep)
            except HttpError as e:
                bad.append(s)
                log(f"{s}: 실패({redact(str(e), [api_key])[:120]})")
                continue
            if df.empty:
                bad.append(s)
                log(f"{s}: 값 없음")
                continue
            log(f"{s}: 달 {len(df):,} · {df['date'].min().date()}~{df['date'].max().date()}")
            if not probe:
                why = _why_shrunk(store, f"fred_{s}.csv", df, ("series",))
                if why:
                    bad.append(s)
                    kept.append(s)
                    log(f"{s}: 덮지 않음({why})")
                    continue
                blob = df.to_csv(index=False).encode()
                _record(store, man, f"fred_{s}.csv", blob, df, today, "fred")
            got.append(s)
            sleep(0.5)
    else:
        raise ValueError(what)
    s = {"받음": got, "실패": bad}
    if kept:
        s["덮지 않음"] = kept
    log(f"longrun 요약: {s}")
    return s


def load(store, name: str) -> pd.DataFrame | None:
    df = store.get_frame(f"longrun/{name}.parquet")
    if df is not None and not df.empty:
        df["date"] = pd.to_datetime(df["date"])
        if "release_date" in df:
            df["release_date"] = pd.to_datetime(df["release_date"])
    return df


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--what", choices=["shiller", "fred", "jst"], required=True)
    ap.add_argument("--probe", action="store_true", help="받아서 기간만 출력(저장 안 함)")
    a = ap.parse_args()
    from .http import requests_fetch
    store = None
    if not a.probe:
        from quant.dl.store import R2, configured
        if not configured():
            print("R2 키 없음 → 건너뜀")
            return 0
        store = R2()
    s = run(requests_fetch(), store, a.what, api_key=os.environ.get("FRED_API_KEY", ""), probe=a.probe)
    return 0 if s["받음"] and not s.get("덮지 않음") else 1


if __name__ == "__main__":
    raise SystemExit(main())
