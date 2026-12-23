"""미국 ETF 좌수(설정·환매) 이력 받기(17차 설계 #335): python -m quant.ingest.etf_shares --probe XLK,SSO | --all

- SSGA(SPDR): ETF별 'NAV 이력' 엑셀(날짜·NAV·좌수·순자산). 업종 SPDR 11 + SPY·DIA·MDY + 산업·스타일 SPDR(17차 M 학습 패널).
- ProShares: ETF별 'Historical NAV' CSV(날짜·NAV·좌수·순자산). 2배 SSO·QLD·DDM, 인버스 2배 SDS·QID·DXD(17차 T1).
- 주소는 운용사마다 후보 몇 개를 차례로 시도한다(`--probe`로 먼저 어느 것이 되는지·열 이름·기간을 확인). 키 없음.
- 원본은 R2 `us/etf_shares/raw/<운용사>/<티커>.<확장자>`(SHA-256을 manifest에), 정리본은 `us/etf_shares/<운용사>/<티커>.parquet`
  (date·nav·shares·net_assets). 로그에는 티커·줄 수·기간만(값 없음).
- `--px`: 17차 M 학습 패널 가운데 DB 수집 목록(`universe.py`)에 없는 SSGA ETF의 일별 가격(종가·배당 포함 수정 종가·거래량)을 Tiingo로
  한 번 받아 `us/etf_shares/px/<티커>.parquet`에 둔다(`TIINGO_TOKEN`, 시간당 50건 한도 안).
"""
from __future__ import annotations

import argparse
import hashlib
import io
import os
import re
import time
from datetime import date

import pandas as pd

from .http import Fetch, HttpError, get_bytes
from .keep import shrunk

SSGA = ["XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY", "SPY", "DIA", "MDY",
        "KBE", "KRE", "KIE", "XAR", "XBI", "XES", "XHB", "XHE", "XHS", "XME", "XOP", "XPH", "XRT", "XSD", "XSW", "XTL", "XTN",
        "SPYG", "SPYV", "SPYD", "SDY", "MDYG", "MDYV", "SLYG", "SLYV", "SPLG", "SPMD", "SPSM"]
PROSHARES = ["SSO", "QLD", "DDM", "SDS", "QID", "DXD"]
URLS = {
    "ssga": ["https://www.ssga.com/us/en/intermediary/etfs/library-content/products/fund-data/etfs/us/navhist-us-en-{t}.xlsx",
             "https://www.ssga.com/us/en/individual/etfs/library-content/products/fund-data/etfs/us/navhist-us-en-{t}.xlsx",
             "https://www.ssga.com/us/en/institutional/etfs/library-content/products/fund-data/etfs/us/navhist-us-en-{t}.xlsx"],
    "proshares": ["https://accounts.profunds.com/etfdata/ByFund/{T}-historical_nav.csv",
                  "https://www.proshares.com/etfdata/ByFund/{T}-historical_nav.csv"],
}
HEADERS = {"User-Agent": "Mozilla/5.0 (research; quant-auto-trade)"}
COLS = ["date", "nav", "shares", "net_assets"]
ROOT = "us/etf_shares"
PX_ROOT = f"{ROOT}/px"
PX_START = date(1998, 1, 1)


def px_extra() -> list[str]:
    """M 학습 패널 가운데 DB 가격 수집 목록에 없는 SSGA ETF."""
    from .universe import SECTORS as U_SECTORS
    from .universe import US_ETFS
    have = set(US_ETFS) | set(U_SECTORS)
    return [t for t in SSGA if t not in have]


def source_of(ticker: str) -> str:
    return "proshares" if ticker in PROSHARES else "ssga"


def _table(raw: pd.DataFrame) -> pd.DataFrame | None:
    """머리줄('date'와 'shares'가 든 줄)을 찾아 그 아래를 표로."""
    for i in range(min(len(raw), 60)):
        cells = [str(x).strip().lower() for x in raw.iloc[i].tolist()]
        if any(c == "date" or c.startswith("date") for c in cells) and any("shares" in c for c in cells):
            t = raw.iloc[i + 1:].copy()
            t.columns = [str(x).strip() for x in raw.iloc[i].tolist()]
            return t
    return None


def standardize(t: pd.DataFrame) -> pd.DataFrame:
    """열 이름 낱말로 date·nav·shares·net_assets를 고른다. 'Shares Outstanding (000)'은 천 좌 단위."""
    names = {c: str(c).strip().lower() for c in t.columns}
    pick = {}
    for c, n in names.items():
        if "date" in n and "date" not in pick:
            pick["date"] = c
        elif "shares" in n and "out" in n and "shares" not in pick:
            pick["shares"] = c
        elif ("net assets" in n or "assets under" in n or n in ("aum", "total net assets")) and "net_assets" not in pick:
            pick["net_assets"] = c
        elif (n == "nav" or (n.startswith("nav") and "change" not in n and "prior" not in n)) and "nav" not in pick:
            pick["nav"] = c
    if "date" not in pick or "shares" not in pick:
        raise ValueError(f"열을 못 찾음: {sorted(names.values())[:12]}")

    def num(s: pd.Series) -> pd.Series:
        return pd.to_numeric(s.astype(str).str.replace(r"[,$%\s]", "", regex=True).replace({"": None, "nan": None, "None": None, "-": None}),
                             errors="coerce")

    out = pd.DataFrame({"date": pd.to_datetime(t[pick["date"]], errors="coerce", format="mixed")})
    out["nav"] = num(t[pick["nav"]]) if "nav" in pick else float("nan")
    out["shares"] = num(t[pick["shares"]])
    if "(000)" in str(pick["shares"]) or "000s" in names[pick["shares"]] or "thousand" in names[pick["shares"]]:
        out["shares"] = out["shares"] * 1000
    out["net_assets"] = num(t[pick["net_assets"]]) if "net_assets" in pick else float("nan")
    out = out.dropna(subset=["date"]).drop_duplicates("date", keep="last").sort_values("date").reset_index(drop=True)
    return out[COLS]


def parse(blob: bytes, kind: str) -> pd.DataFrame:
    if kind == "xlsx":
        raw = pd.read_excel(io.BytesIO(blob), header=None, sheet_name=0, dtype=object)
    else:
        text = blob.decode("utf-8-sig", errors="replace")
        raw = pd.read_csv(io.StringIO(text), header=None, dtype=str, on_bad_lines="skip", engine="python")
    t = _table(raw)
    if t is None:
        raise ValueError("머리줄(Date·Shares)을 못 찾음")
    return standardize(t)


def fetch_one(fetch: Fetch, ticker: str, *, sleep=time.sleep) -> tuple[bytes, str, int]:
    """후보 주소를 차례로 — 처음 받힌 것. 반환 (원본, 확장자, 후보 번호)."""
    src = source_of(ticker)
    last = None
    for i, u in enumerate(URLS[src]):
        url = u.format(t=ticker.lower(), T=ticker.upper())
        try:
            b = get_bytes(fetch, url, headers=HEADERS, source=f"etf_shares/{src}", retries=1, sleep=sleep)
        except HttpError as e:
            last = e
            continue
        if b:
            return b, ("xlsx" if url.endswith(".xlsx") else "csv"), i
    raise HttpError(f"etf_shares/{src}: 모든 후보 주소 실패({type(last).__name__ if last else '빈 응답'})")


def probe(fetch: Fetch, tickers: list[str], log=print) -> dict:
    out = {}
    for t in tickers:
        try:
            b, kind, i = fetch_one(fetch, t)
            df = parse(b, kind)
            out[t] = {"후보": i, "형식": kind, "줄": len(df), "처음": str(df["date"].min().date()) if len(df) else None,
                      "끝": str(df["date"].max().date()) if len(df) else None, "좌수 빈 칸": int(df["shares"].isna().sum())}
        except Exception as e:  # noqa: BLE001 — 확인용
            out[t] = {"오류": f"{type(e).__name__}: {str(e)[:120]}"}
        log(f"{t}: {out[t]}")
    return out


def _shares_shrunk(old: pd.DataFrame | None, new: pd.DataFrame) -> str | None:
    """좌수·NAV·순자산마다 '값이 있는 줄'끼리 비교한다(날짜는 같고 값만 빈 칸이 된 응답도 잡기 위해).
    저장본의 nav·순자산 열이 원래 전부 비어 있으면 그 열은 검사하지 않는다."""
    if old is None or len(old) == 0:
        return None
    for col, label in (("shares", "좌수"), ("nav", "NAV"), ("net_assets", "순자산")):
        if col not in old or not old[col].notna().any():
            continue
        why = shrunk(old[old[col].notna()], new[new[col].notna()])
        if why:
            return f"{label} {why}"
    return None


def run(fetch: Fetch, store, tickers: list[str], *, log=print, sleep=time.sleep) -> dict:
    man = store.get_json(f"{ROOT}/manifest.json", {}) or {}
    ok, bad, kept = 0, [], []
    for t in tickers:
        src = source_of(t)
        try:
            b, kind, i = fetch_one(fetch, t, sleep=sleep)
            df = parse(b, kind)
            if df.empty or not df["shares"].notna().any():
                raise ValueError("쓸 수 있는 좌수 줄 없음")  # 빈 응답이 이전 이력을 덮지 않게
        except Exception as e:  # noqa: BLE001 — 하나가 실패해도 나머지는 받는다
            bad.append(t)
            log(f"{t}: 실패 {type(e).__name__}")
            continue
        why = _shares_shrunk(store.get_frame(f"{ROOT}/{src}/{t}.parquet"), df)         # 읽기 예외는 그대로 올린다(try 밖)
        if why:
            bad.append(t)
            kept.append(t)
            log(f"{t}: 덮지 않음({why})")
            continue
        store.put(f"{ROOT}/raw/{src}/{t}.{kind}", b)
        store.put_frame(f"{ROOT}/{src}/{t}.parquet", df)
        man[t] = {"src": src, "rows": int(len(df)), "first": str(df["date"].min().date()) if len(df) else None,
                  "last": str(df["date"].max().date()) if len(df) else None, "sha256": hashlib.sha256(b).hexdigest(), "url_idx": i,
                  "fetched_at": pd.Timestamp.now(tz="UTC").isoformat(timespec="seconds")}
        store.put_json(f"{ROOT}/manifest.json", man)                                   # 티커마다 저장 직후(중간에 예외가 나도 서로 맞게)
        ok += 1
        sleep(0.5)
    s = {"받음": ok, "실패": bad, "전체": len(man)}
    if kept:
        s["덮지 않음"] = kept
    log(f"etf_shares 요약: {s}")
    return s


def run_px(fetch: Fetch, store, tickers: list[str], token: str, *, end: date | None = None, log=print, sleep=time.sleep) -> dict:
    """Tiingo 일별 가격 → `us/etf_shares/px/<티커>.parquet`(date·close·adj_close·volume). 빈 응답은 실패로 세고 이전 저장본을 덮지 않는다."""
    from .sources import tiingo_daily
    man = store.get_json(f"{PX_ROOT}/manifest.json", {}) or {}
    ok, bad, kept = 0, [], []
    for t in tickers:
        try:
            rows = tiingo_daily(fetch, t, PX_START, end or date.today(), token)
            if not rows:
                raise ValueError("빈 응답")
            df = pd.DataFrame(rows)
            out = pd.DataFrame({"date": pd.to_datetime(df["date"]), "close": df["close"].astype(float),
                                "adj_close": (df["close"] * df["adj_factor"]).astype(float), "volume": pd.to_numeric(df["volume"], errors="coerce")})
            out = out.drop_duplicates("date", keep="last").sort_values("date").reset_index(drop=True)
        except Exception as e:  # noqa: BLE001 — 하나가 실패해도 나머지는 받는다
            bad.append(t)
            log(f"{t}: 가격 실패 {type(e).__name__}")
            continue
        why = shrunk(store.get_frame(f"{PX_ROOT}/{t}.parquet"), out)                  # 읽기 예외는 그대로 올린다(try 밖)
        if why:
            bad.append(t)
            kept.append(t)
            log(f"{t}: 덮지 않음({why})")
            continue
        store.put_frame(f"{PX_ROOT}/{t}.parquet", out)
        man[t] = {"rows": int(len(out)), "first": str(out["date"].min().date()), "last": str(out["date"].max().date()),
                  "fetched_at": pd.Timestamp.now(tz="UTC").isoformat(timespec="seconds")}
        store.put_json(f"{PX_ROOT}/manifest.json", man)                                # 티커마다 저장 직후
        ok += 1
        sleep(1.0)
    s = {"받음": ok, "실패": bad, "전체": len(man)}
    if kept:
        s["덮지 않음"] = kept
    log(f"etf_shares 가격 요약: {s}")
    return s


def load(store, ticker: str) -> pd.DataFrame | None:
    df = store.get_frame(f"{ROOT}/{source_of(ticker)}/{ticker}.parquet")
    if df is not None and not df.empty:
        df["date"] = pd.to_datetime(df["date"])
    return df


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--probe", default="", help="쉼표로 나눈 티커 — 받아서 형식·기간만 출력(저장 안 함)")
    ap.add_argument("--all", action="store_true", help="SSGA·ProShares 목록 전부 받기")
    ap.add_argument("--tickers", default="", help="쉼표로 나눈 티커만 받기")
    ap.add_argument("--px", default="", help="Tiingo 가격: 'extra'(DB 목록에 없는 SSGA 전부) 또는 쉼표 티커")
    a = ap.parse_args()
    from .http import requests_fetch
    if a.probe:
        tickers = [x.strip().upper() for x in a.probe.split(",") if re.fullmatch(r"[A-Za-z]{2,6}", x.strip())]
        res = probe(requests_fetch(), tickers)
        return 0 if any("오류" not in v for v in res.values()) else 1
    from quant.dl.store import R2, configured
    if not configured():
        print("R2 키 없음 → 건너뜀")
        return 0
    if a.px:
        token = os.environ.get("TIINGO_TOKEN", "")
        if not token:
            print("TIINGO_TOKEN 없음 → 건너뜀")
            return 1
        tickers = px_extra() if a.px == "extra" else [x.strip().upper() for x in a.px.split(",") if re.fullmatch(r"[A-Za-z]{2,6}", x.strip())]
        s = run_px(requests_fetch(), R2(), tickers, token)
        return 0 if s["받음"] and not s.get("덮지 않음") else 1
    tickers = SSGA + PROSHARES if a.all else [x.strip().upper() for x in a.tickers.split(",") if re.fullmatch(r"[A-Za-z]{2,6}", x.strip())]
    s = run(requests_fetch(), R2(), tickers)
    return 0 if s["받음"] and not s.get("덮지 않음") else 1


if __name__ == "__main__":
    raise SystemExit(main())
