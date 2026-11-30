"""2015년 이전 한국 재무를 무료로 구할 수 있나 — **자료 관문만**(판정 #170 '다음 라운드' 2번). 수익은 계산하지 않는다.

배경: OpenDART의 재무 API(주요계정·전체 재무제표)는 2015 사업연도부터만 준다(분기는 2016부터). 그래서 5차(설계 #159)에서 실적·가치 바구니를
2010~2019로 재지 못했다(쓸 수 있는 구간 31달). 남은 무료 경로는 **정기보고서에 붙은 XBRL 원본 파일**(`fnlttXbrl.xml`, 접수번호로 받는다)이다.
이 파일은 그 경로가 2011~2014 보고서에도 열려 있는지, 주요 계정(매출·영업이익·순이익·자본·자산)이 들어 있는지,
그리고 **나중에 사라진 회사**의 것도 살아남은 회사만큼 받아지는지를 표본으로 잰다. 관문: 받아지는 비율과 사라진·살아남은 회사의 차이(10%p).

`python -m quant.kr.fund_backfill --year 2012`처럼 2015 전 연도를 주면 이 점검이 돈다. 로그에는 건수·비율만 남긴다(회사 이름·종목코드 없음).
"""
from __future__ import annotations

import hashlib
import io
import re
import time
import zipfile
from xml.etree import ElementTree as ET

from quant.ingest.http import Fetch, HttpError, get_bytes

from . import revisions as R

BASE = "https://opendart.fss.or.kr/api"
REPRT = {"03": "11013", "06": "11012", "09": "11014", "12": "11011"}     # 보고서 기간의 달 → 보고서 코드
# 주요 계정을 가리키는 XBRL 요소 이름(끝이 이것과 같으면 그 계정으로 본다 — 접두어는 해마다 다르다)
CONCEPTS = {"revenue": ("Revenue", "Revenues", "SalesRevenue"), "op_income": ("OperatingIncomeLoss", "OperatingProfitLoss"),
            "net_income": ("ProfitLoss",), "equity": ("Equity",), "assets": ("Assets",)}
GATE_OK, GATE_GAP = 0.80, 0.10                    # 받아지는 비율 하한 · 사라진 회사와 살아남은 회사의 차이 상한(판정 #170)
STATUS = re.compile(rb"<status>\s*(\d+)\s*</status>")


def reprt_code(name: str) -> str | None:
    """보고서 이름 '사업보고서 (2012.12)' → 보고서 코드."""
    m = R.PERIOD.search(name)
    return REPRT.get(m.group(2)) if m else None


def xbrl_zip(fetch: Fetch, key: str, rcept_no: str, code: str) -> tuple[bytes | None, str]:
    """XBRL 원본 파일(ZIP). 없으면 (None, 상태 코드)."""
    b = get_bytes(fetch, f"{BASE}/fnlttXbrl.xml", {"crtfc_key": key, "rcept_no": rcept_no, "reprt_code": code}, source="opendart/xbrl")
    if b[:2] == b"PK":
        return b, "000"
    m = STATUS.search(b[:400])
    return None, m.group(1).decode() if m else "모름"


def concepts_in(zip_bytes: bytes) -> dict:
    """ZIP 안 인스턴스 문서에 주요 계정이 몇 개씩 있나. 값은 읽지 않는다(있고 없음만)."""
    try:
        z = zipfile.ZipFile(io.BytesIO(zip_bytes))
        names = [n for n in z.namelist() if n.lower().endswith(".xbrl")]
        if not names:
            return {"instance": False}
        tags = [el.tag.rsplit("}", 1)[-1] for el in ET.fromstring(z.read(names[0])).iter()]
    except (zipfile.BadZipFile, ET.ParseError):
        return {"instance": False}
    out = {"instance": True, "contexts": sum(1 for t in tags if t == "context")}
    for k, ends in CONCEPTS.items():
        out[k] = sum(1 for t in tags if t in ends or any(t.endswith("_" + e) for e in ends))
    return out


def sample(rows: list[dict], n: int) -> list[dict]:
    """성적과 무관하게 고른 표본: 접수번호 해시 순서(다시 돌려도 같은 표본). 정정 보고서와 보고서 코드를 모르는 줄은 뺀다."""
    ok = [r for r in rows if not r["revised"] and reprt_code(r["name"]) and r["rcept"]]
    return sorted(ok, key=lambda r: hashlib.sha256(r["rcept"].encode()).hexdigest())[:n]


def probe(fetch: Fetch, key: str, year: int, n: int, alive_corps: set | None, log=print, sleep=time.sleep, corps: set | None = None) -> dict:
    """year년에 접수된 정기보고서 표본 n건으로 XBRL 원본 경로를 잰다. alive_corps: 지금도 시세가 있는 회사의 고유번호(생존 편향 비교용).
    corps: 종목코드가 있었던 회사의 고유번호 — 상장폐지된 회사도 표본에 들어오게 법인 구분 없이 받은 뒤 이 회사들만 남긴다."""
    rows = R.filings(fetch, key, year, year, log=lambda s: None, sleep=sleep, keep=corps)
    picks = sample(rows, n)
    got, full, status, by = 0, 0, {}, {"alive": [0, 0], "gone": [0, 0]}
    found = {k: 0 for k in CONCEPTS}
    for r in picks:
        try:
            b, st = xbrl_zip(fetch, key, r["rcept"], reprt_code(r["name"]))
        except HttpError:
            b, st = None, "연결 실패"
        status[st] = status.get(st, 0) + 1
        c = concepts_in(b) if b else {}
        ok = bool(c.get("instance"))
        got += ok
        full += bool(ok and all(c.get(k, 0) > 0 for k in CONCEPTS))
        for k in CONCEPTS:
            found[k] += int(c.get(k, 0) > 0)
        if alive_corps is not None:
            side = by["alive" if r["corp"] in alive_corps else "gone"]
            side[0] += 1
            side[1] += ok
        sleep(0.15)
    rate = lambda a: (a[1] / a[0]) if a[0] else None  # noqa: E731
    out = {"연도": year, "정기보고서(접수 기준)": len(rows), "그중 원본": sum(1 for r in rows if not r["revised"]), "표본": len(picks),
           "XBRL 원본을 받은 비율": got / len(picks) if picks else None, "주요 계정 5개가 다 있는 비율": full / len(picks) if picks else None,
           "계정별 있는 비율": {k: v / len(picks) for k, v in found.items()} if picks else {}, "응답 상태": status,
           "살아남은 회사": {"표본": by["alive"][0], "받은 비율": rate(by["alive"])}, "사라진 회사": {"표본": by["gone"][0], "받은 비율": rate(by["gone"])}}
    a, g = rate(by["alive"]), rate(by["gone"])
    out["생존 편향 차이"] = (a - g) if a is not None and g is not None else None
    out["pass"] = bool(picks and out["주요 계정 5개가 다 있는 비율"] >= GATE_OK and (out["생존 편향 차이"] is None or abs(out["생존 편향 차이"]) <= GATE_GAP))
    log(f"{year}년 재무 자료 관문(XBRL 원본 경로): {out}")
    return out


def alive_corps(store, codes: dict[str, str]) -> set | None:
    """가장 최근 달 시세에 줄이 있는 종목의 고유번호. codes: 종목코드 → 고유번호."""
    man = store.get_json("kr/px/manifest.json", {}) or {}
    months = sorted(k for k in man if len(k) == 7)
    df = store.get_frame(f"kr/px/{months[-1]}.parquet") if months else None
    if df is None or not len(df):
        return None
    return {codes[c] for c in set(df["code"].astype(str)) if c in codes}
