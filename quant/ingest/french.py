"""켄 프렌치 자료실(Kenneth R. French Data Library) 받기: python -m quant.ingest.french [--probe FILE] [--files a,b]

대규모 탐색(사람 지시 2026-12-03)의 '발견' 자료: 미국 1926~ 시장·팩터·산업 포트폴리오 일·월 수익, 국제·지역 팩터(1990~).
- 무료·키 없음. 파일마다 CSV 하나가 든 zip. 표가 여러 개(월·연, 가치가중·동일가중, 종목 수 등)라 표 이름(section)째로 남긴다.
- 값은 %라서 ÷100. 빈 값(−99.99, −999)은 버린다.
- 원자료는 R2에만(설계 #274): 받은 zip 그대로 `ff/raw/<받은 날>/<파일>.zip`, 긴 표(section, freq, date, series, value) `ff/<파일>.parquet`,
  `ff/manifest.json`(SHA-256·받은 날 = 판 고정 — 켄 프렌치는 해마다 과거 값을 조금씩 고친다). 로그에는 건수·기간만.
- HTTP는 주입받는다(테스트는 가짜 응답). 없는 파일(404)은 건너뛰고 적는다.
"""
from __future__ import annotations

import argparse
import io
import re
import time
import zipfile

import pandas as pd

from .http import Fetch, HttpError, get_bytes, get_text
from .keep import shrunk

BASE = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp"
LIBRARY = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/data_library.html"
_LINK = re.compile(r"ftp/([A-Za-z0-9_.\-]+?)_CSV\.zip", re.IGNORECASE)
_TXT = re.compile(r"ftp/([A-Za-z0-9_.\-]+?)_TXT\.zip", re.IGNORECASE)
_ZIP = re.compile(r"ftp/([A-Za-z0-9_.\-]+?)\.zip", re.IGNORECASE)        # _CSV·_TXT 없이 올라온 묶음(예: F-F_International_Countries.zip)
US = ["F-F_Research_Data_Factors", "F-F_Research_Data_Factors_daily", "F-F_Research_Data_5_Factors_2x3", "F-F_Research_Data_5_Factors_2x3_daily",
      "F-F_Momentum_Factor", "F-F_Momentum_Factor_daily", "F-F_ST_Reversal_Factor", "F-F_ST_Reversal_Factor_daily",
      "F-F_LT_Reversal_Factor", "F-F_LT_Reversal_Factor_daily"]
INDUSTRY = [f"{n}_Industry_Portfolios{d}" for n in (10, 12, 17, 30, 49) for d in ("", "_daily")]
SORTS = ["Portfolios_Formed_on_ME", "Portfolios_Formed_on_BE-ME", "Portfolios_Formed_on_OP", "Portfolios_Formed_on_INV",
         "Portfolios_Formed_on_ME_Daily", "Portfolios_Formed_on_BE-ME_Daily", "Portfolios_Formed_on_OP_Daily", "Portfolios_Formed_on_INV_Daily",
         "10_Portfolios_Prior_12_2", "10_Portfolios_Prior_12_2_Daily", "25_Portfolios_5x5", "6_Portfolios_2x3", "6_Portfolios_2x3_daily",
         "Portfolios_Formed_on_D-P",                                       # 배당수익률 정렬(달 판만 있음, 13차 D1)
         "Portfolios_Formed_on_BETA", "Portfolios_Formed_on_VAR", "Portfolios_Formed_on_VAR_Daily", "Portfolios_Formed_on_RESVAR",
         "Portfolios_Formed_on_E-P", "Portfolios_Formed_on_CF-P", "Portfolios_Formed_on_NI", "Portfolios_Formed_on_AC",
         "6_Portfolios_ME_Prior_12_2", "6_Portfolios_ME_Prior_12_2_Daily"]  # 14차(설계 #314): 저변동·모멘텀 대형 등
INTL = [f"{r}_{k}" for r in ("Developed", "Developed_ex_US", "Europe", "Japan", "Asia_Pacific_ex_Japan", "North_America")
        for k in ("3_Factors", "3_Factors_Daily", "5_Factors", "5_Factors_Daily", "Mom_Factor", "Mom_Factor_Daily")] + \
       ["Emerging_5_Factors", "Emerging_MOM_Factor"] + \
       [f"Developed_ex_US_6_Portfolios_{k}{d}" for k in ("ME_BE-ME", "ME_Prior_12_2", "ME_OP", "ME_INV") for d in ("", "_Daily")]
FILES = US + INDUSTRY + SORTS + INTL


def url(name: str) -> str:
    return f"{BASE}/{name}_CSV.zip"


def bundle_url(name: str) -> str:
    """_CSV·_TXT 꼬리 없이 올라온 묶음(예: F-F_International_Countries) — 안에 파일이 여럿."""
    return f"{BASE}/{name}.zip"


def bundle_members(blob: bytes) -> dict[str, str]:
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        return {n: z.read(n).decode("latin-1") for n in z.namelist() if not n.endswith("/")}


COUNTRY_ISO = {"Austria": "AUT", "Austrlia": "AUS", "Belgium": "BEL", "Canada": "CAN", "Denmark": "DNK", "Finland": "FIN", "France": "FRA",
               "Germany": "DEU", "HongKong": "HKG", "Ireland": "IRL", "Italy": "ITA", "Japan": "JPN", "Malaysia": "MYS", "Nethrlnd": "NLD",
               "NewZland": "NZL", "Norway": "NOR", "Singapor": "SGP", "Spain": "ESP", "Sweden": "SWE", "Swtzrlnd": "CHE", "UK": "GBR"}
BUNDLES = ["F-F_International_Countries", "F-F_International_Countries_Wout_Div"]


def parse_dat(text: str) -> pd.DataFrame:
    """나라별 .Dat(고정 폭 글) → 긴 표(section, freq, date, series='Mkt', value). 표 이름은 'Returns'가 든 제목 줄, 열은 첫 숫자(Mkt)만.
    값은 %라서 ÷100, −99.99(빈 값)는 버린다."""
    rows, section = [], "main"
    for line in text.splitlines():
        t = line.strip()
        if not t:
            continue
        tok = t.split()
        d = _date(tok[0])
        if d is None:
            if "return" in t.lower():
                section = " ".join(t.split())
            continue
        if len(tok) < 2:
            continue
        try:
            v = float(tok[1])
        except ValueError:
            continue
        if v <= -99.0:
            continue
        dt, freq = d
        rows.append((section, freq, dt, "Mkt", v / 100.0))
    return pd.DataFrame(rows, columns=["section", "freq", "date", "series", "value"])


def parse_bundle(blob: bytes) -> pd.DataFrame:
    """묶음 zip(나라 .Dat 여럿) → 긴 표(iso, country, section, freq, date, series, value)."""
    parts = []
    for name, text in bundle_members(blob).items():
        stem = name.rsplit("/", 1)[-1].rsplit(".", 1)[0]
        df = parse_dat(text)
        if df.empty:
            continue
        df.insert(0, "country", stem)
        df.insert(0, "iso", COUNTRY_ISO.get(stem, stem.upper()[:3]))
        parts.append(df)
    return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=["iso", "country", "section", "freq", "date", "series", "value"])


def run_bundles(fetch: Fetch, store, names: list[str], log=print, sleep=time.sleep, today: str | None = None) -> dict:
    """묶음 zip을 받아 R2 ff/raw/<날>/<이름>.zip + ff/<이름>.parquet + ff/manifest.json(SHA-256)."""
    import hashlib
    today = today or pd.Timestamp.now(tz="UTC").strftime("%Y-%m-%d")
    man = store.get_json("ff/manifest.json", {}) or {}
    got, missing, kept = 0, [], []
    for name in names:
        try:
            blob = get_bytes(fetch, bundle_url(name), source=f"french/{name}", sleep=sleep)
            df = parse_bundle(blob)
        except (HttpError, zipfile.BadZipFile) as e:
            missing.append(name)
            log(f"{name}: 건너뜀({type(e).__name__}: {str(e)[:80]})")
            continue
        if df.empty:
            missing.append(name)
            log(f"{name}: 표를 못 읽음")
            continue
        why = shrunk(store.get_frame(f"ff/{name}.parquet"), df, ("iso", "section", "freq", "series"))   # 읽기 예외는 그대로 올린다
        if why:
            missing.append(name)
            kept.append(name)
            log(f"{name}: 덮지 않음({why})")
            continue
        store.put(f"ff/raw/{today}/{name}.zip", blob)
        store.put_frame(f"ff/{name}.parquet", df)
        man[name] = {"rows": int(len(df)), "series": int(df["iso"].nunique()), "sections": sorted(df["section"].unique().tolist()),
                     "sha256": hashlib.sha256(blob).hexdigest(), "vintage": today, "raw": f"ff/raw/{today}/{name}.zip", "bundle": True}
        store.put_json("ff/manifest.json", man)
        got += 1
        log(f"{name}: 줄 {len(df):,} · 나라 {df['iso'].nunique()} · 표 {df['section'].nunique()} · {df['date'].min().date()}~{df['date'].max().date()}")
        sleep(0.5)
    s = {"받음": got, "건너뜀": missing}
    if kept:
        s["덮지 않음"] = kept
    log(f"켄 프렌치 묶음 요약: {s}")
    return s


def unzip_text(blob: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        names = [n for n in z.namelist() if n.lower().endswith(".csv")] or z.namelist()
        return z.read(names[0]).decode("latin-1")


_NUM = re.compile(r"^\s*(\d{4}|\d{6}|\d{8})\s*$")


def _date(tok: str) -> tuple[pd.Timestamp, str] | None:
    t = tok.strip()
    if not _NUM.match(t):
        return None
    if len(t) == 8:
        return pd.Timestamp(int(t[:4]), int(t[4:6]), int(t[6:])), "D"
    if len(t) == 6:
        m = int(t[4:])
        if not 1 <= m <= 12:
            return None
        return pd.Timestamp(int(t[:4]), m, 1) + pd.offsets.MonthEnd(0), "M"
    return pd.Timestamp(int(t), 12, 31), "A"


TITLE_WORDS = ("Monthly", "Annual", "Daily", "Returns", "Factors", "Factor", "Number of Firms", "Firm Size", "Sum of", "Average", "Weight")


def _title(line: str) -> str | None:
    t = line.strip().strip(",").strip()
    return t if t and len(t) <= 90 and any(w.lower() in t.lower() for w in TITLE_WORDS) and "created" not in t.lower() else None


def parse(text: str) -> pd.DataFrame:
    """CSV 글 → 긴 표(section, freq, date, series, value). 표 머리는 ',이름,이름…'으로 시작하는 줄, 표 이름은 그 앞의 제목 줄(없으면 main)."""
    rows, section, cols, title = [], "main", None, None
    for raw in text.splitlines():
        line = raw.rstrip("\r\n")
        if not line.strip():
            continue
        parts = [p.strip() for p in line.split(",")]
        if parts[0] == "" and len(parts) > 1 and any(parts[1:]):          # 표 머리
            cols = parts[1:]
            section, title = title or "main", None
            continue
        d = _date(parts[0]) if len(parts) > 1 else None
        if d is not None and cols is not None:
            dt, freq = d
            for c, v in zip(cols, parts[1:]):
                try:
                    x = float(v)
                except ValueError:
                    continue
                if x <= -99.0:                                            # −99.99·−999 = 빈 값
                    continue
                rows.append((section, freq, dt, c, x))
            continue
        if d is None:                                                     # 글 줄: 제목이면 다음 표 이름, 아니면 설명
            t = _title(line)
            if t:
                title, cols = t, None
    df = pd.DataFrame(rows, columns=["section", "freq", "date", "series", "value"])
    if df.empty:
        return df
    pct = ~df["section"].str.contains(r"Number of Firms|Firm Size|Sum of BE|Average of BE", case=False, regex=True)
    df.loc[pct, "value"] = df.loc[pct, "value"] / 100.0                   # 수익률(%)만 ÷100, 종목 수·크기는 그대로
    return df


def list_names(fetch: Fetch, pattern: str = "", sleep=time.sleep) -> list[str]:
    """자료실 첫 화면에 걸린 CSV 파일 이름 전부(공개 목록). pattern(정규식)으로 거른다 — 12차 국제 국가 파일 이름 찾기용."""
    return list_links(fetch, pattern, sleep)[0]


def list_links(fetch: Fetch, pattern: str = "", sleep=time.sleep, page: str | None = None) -> tuple[list[str], list[str]]:
    """(CSV가 있는 이름, TXT만 있는 이름). page를 주면 자료실 아래 다른 쪽(예: Data_Library/int_country_port_formed.html)의 링크."""
    url_ = LIBRARY if not page else LIBRARY.rsplit("/", 1)[0] + "/" + page.lstrip("/")
    html = get_text(fetch, url_, source="french/library", sleep=sleep)
    csv = sorted(dict.fromkeys(_LINK.findall(html)))
    low = {n.lower() for n in csv}
    txt = sorted(n for n in dict.fromkeys(_TXT.findall(html)) if n.lower() not in low)
    keep = (lambda ns: [n for n in ns if re.search(pattern, n, re.IGNORECASE)]) if pattern else (lambda ns: ns)
    other = sorted(n for n in dict.fromkeys(_ZIP.findall(html)) if not re.search(r"_(CSV|TXT)$", n, re.IGNORECASE))
    list_links.other = keep(other)                                         # 함수 속성으로 돌려준다(반환 모양은 그대로)
    return keep(csv), keep(txt)


def fetch_raw(fetch: Fetch, name: str, sleep=time.sleep) -> bytes:
    return get_bytes(fetch, url(name), source=f"french/{name}", sleep=sleep)


def fetch_file(fetch: Fetch, name: str, sleep=time.sleep) -> pd.DataFrame:
    return parse(unzip_text(fetch_raw(fetch, name, sleep)))


def summary(df: pd.DataFrame) -> dict:
    if df.empty:
        return {"rows": 0}
    g = df.groupby(["section", "freq"])["date"].agg(["min", "max", "count"])
    cols = df.groupby(["section", "freq"])["series"].agg(lambda x: list(dict.fromkeys(x)))
    return {"rows": int(len(df)), "series": int(df["series"].nunique()),
            "sections": {f"{s} [{f}]": [str(a.date()), str(b.date()), int(n)] for (s, f), (a, b, n) in g.iterrows()},
            "columns": {f"{s} [{f}]": v[:12] for (s, f), v in cols.items()}}


def run(fetch: Fetch, store, names: list[str], log=print, sleep=time.sleep, today: str | None = None) -> dict:
    import hashlib
    today = today or pd.Timestamp.now(tz="UTC").strftime("%Y-%m-%d")
    man = store.get_json("ff/manifest.json", {}) or {}
    got, missing, kept = 0, [], []
    for name in names:
        try:
            blob = fetch_raw(fetch, name, sleep)
            df = parse(unzip_text(blob))
        except (HttpError, zipfile.BadZipFile) as e:
            missing.append(name)
            log(f"{name}: 건너뜀({type(e).__name__}: {str(e)[:80]})")
            continue
        if df.empty:
            missing.append(name)
            log(f"{name}: 표를 못 읽음")
            continue
        why = shrunk(store.get_frame(f"ff/{name}.parquet"), df, ("section", "freq", "series"))   # 읽기 예외는 그대로 올린다
        if why:
            missing.append(name)
            kept.append(name)
            log(f"{name}: 덮지 않음({why})")
            continue
        store.put(f"ff/raw/{today}/{name}.zip", blob)
        store.put_frame(f"ff/{name}.parquet", df)
        sm = summary(df)
        man[name] = {"rows": sm["rows"], "series": sm["series"], "sections": sm["sections"], "sha256": hashlib.sha256(blob).hexdigest(),
                     "vintage": today, "raw": f"ff/raw/{today}/{name}.zip"}
        store.put_json("ff/manifest.json", man)
        got += 1
        first, last = df["date"].min().date(), df["date"].max().date()
        log(f"{name}: 줄 {len(df):,} · 표 {df['section'].nunique()} · {first}~{last}")
        sleep(0.5)
    s = {"받음": got, "건너뜀": missing, "파일 수(전체)": len(man)}
    if kept:
        s["덮지 않음"] = kept
    log(f"켄 프렌치 요약: {s}")
    return s


def load(store, name: str) -> pd.DataFrame | None:
    df = store.get_frame(f"ff/{name}.parquet")
    if df is not None and not df.empty:
        df["date"] = pd.to_datetime(df["date"])
    return df


def wide(df: pd.DataFrame, section: str | None = None, freq: str = "M") -> pd.DataFrame:
    """긴 표 → 날짜×이름(한 표). section 없으면 그 빈도의 첫 표."""
    d = df[df["freq"] == freq]
    if section is None:
        section = d["section"].iloc[0] if len(d) else None
    d = d[d["section"] == section]
    return d.pivot_table(index="date", columns="series", values="value", aggfunc="last").sort_index()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--files", default="", help="쉼표로 고르기(빈칸=전부)")
    ap.add_argument("--probe", default="", help="파일 하나만 받아 표 이름·기간만 출력(저장 안 함)")
    ap.add_argument("--list", nargs="?", const="", default=None, help="자료실 파일 이름 목록(정규식으로 거르기, 저장 안 함)")
    ap.add_argument("--bundle-probe", default="", help="묶음 zip 하나의 안쪽 파일 이름과 첫 파일 머리를 출력(저장 안 함)")
    ap.add_argument("--bundles", default="", help="묶음 zip 받기(쉼표, 'all' = 나라별 수익 두 판)")
    a = ap.parse_args()
    from .http import requests_fetch
    if a.bundle_probe:
        try:
            mem = bundle_members(get_bytes(requests_fetch(), bundle_url(a.bundle_probe), source=f"french/{a.bundle_probe}"))
        except (HttpError, zipfile.BadZipFile) as e:
            print(f"묶음 probe 실패: {e}")
            return 1
        names = sorted(mem)
        print(f"묶음 {a.bundle_probe}: 파일 {len(names)}개 — {names[:40]}")
        for n in names[:2]:
            print(f"--- {n} 첫 30줄")
            for line in mem[n].splitlines()[:30]:
                print("  " + line[:160])
        return 0
    if a.list is not None:
        page, pat = None, a.list
        if pat.startswith("page:"):                                          # 'page:Data_Library/xxx.html[|정규식]'
            page, _, pat = pat[5:].partition("|")
            if not re.fullmatch(r"[A-Za-z0-9_./-]+\.html?", page):
                print("page는 자료실 안 html 경로")
                return 1
        try:
            names, txt = list_links(requests_fetch(), pat, page=page)
        except HttpError as e:
            print(f"목록 실패: {e}")
            return 1
        print(f"자료실 파일 {len(names)}개(CSV) · TXT만 {len(txt)}개" + (f"(거름: {a.list})" if a.list else ""))
        for n in names:
            print(n)
        for n in txt:
            print(f"TXT만: {n}")
        for n in getattr(list_links, "other", []):
            print(f"묶음 zip: {n}")
        return 0
    if a.probe:
        try:
            df = fetch_file(requests_fetch(), a.probe)
        except HttpError as e:
            print(f"probe 실패: {e}")
            return 1
        print(f"probe {a.probe}: {summary(df)}")
        return 0
    from quant.dl.store import R2, configured
    if not configured():
        print("R2 키 없음 → 건너뜀")
        return 0
    if a.bundles:
        names_b = BUNDLES if a.bundles == "all" else [n.strip() for n in a.bundles.split(",") if n.strip()]
        sb = run_bundles(requests_fetch(), R2(), names_b)
        return 0 if sb["받음"] and not sb.get("덮지 않음") else 1
    names = [n.strip() for n in a.files.split(",") if n.strip()] or FILES
    s = run(requests_fetch(), R2(), names)
    return 0 if s["받음"] and not s.get("덮지 않음") else 1


if __name__ == "__main__":
    raise SystemExit(main())
