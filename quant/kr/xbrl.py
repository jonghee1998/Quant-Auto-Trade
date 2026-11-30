"""XBRL 원본(ZIP)에서 주요 계정 다섯 개(매출·영업이익·순이익·자본·자산)의 값을 꺼낸다 — OpenDART 주요계정 API(`dart.to_rows`)와 같은 뜻으로.

2015 전 보고서에는 그 API가 없어 이것이 무료로 남은 경로다(`fund_old`). 고르는 규칙(연결/별도, 기간)은 **API가 있는 해(2015~)에서 API 값과
맞춰 본 결과로 정하고** 2015 전에는 그대로 쓴다. 그래서 여기서는 변형(명시적 연결·축 없음·명시적 별도)을 모두 꺼내 두고, 고르는 것은 `choose`가 한다.

- 계정: 접두어를 뗀 요소 이름이 CONCEPTS의 이름과 같으면 그 계정. 같은 이름이 없을 때만 '_이름'으로 끝나는 요소(회사 확장)를 쓴다.
- 맥락: 기간(시작·끝 또는 시점)과 차원. 연결/별도 축이 아닌 차원(부문별·자본 구성요소별 등)이 붙은 값은 쓰지 않는다.
- 연결/별도: 명시적 연결 → 축 없음 → 명시적 별도 순서로, 값이 하나라도 있는 첫 변형을 보고서 전체에 쓴다(API도 회사마다 연결이 있으면 연결만 쓴다).
  IFRS 분류체계에서 이 축의 기본값은 연결이고, 자회사가 없는 회사는 축 없는 값이 곧 별도다 — 맞는지는 API와 맞춰 보며 잰다.
- 기간: 손익은 보고서 기간 끝에 끝나는 3개월·9개월·12개월, 재무상태는 그 끝 시점. 같은 자리에 값이 둘 이상 다르게 있으면 고르지 않는다(모호).
값은 원 단위 그대로다. 회사 이름·고유번호는 다루지 않는다.
"""
from __future__ import annotations

import calendar
import io
import zipfile
from datetime import date
from xml.etree import ElementTree as ET

from . import revisions as R

# 계정마다 요소 이름을 **우선순위 순서로**: 앞의 이름이 있으면 그것만 쓴다(같은 값을 두 이름으로 적어도 모호해지지 않게).
# 뒤쪽은 옛 회계기준(K-GAAP, 2011년 접수 사업보고서 등)의 이름 — 2011~2012 점검(실행 46437368685)에서 회사 320여 곳이 쓴 것을 보고 더했다.
CONCEPTS = {"revenue": ("Revenue", "Revenues", "SalesRevenue"), "op_income": ("OperatingIncomeLoss", "OperatingProfitLoss"),
            "net_income": ("ProfitLoss", "NetIncomeLossIncomeStatement"), "equity": ("Equity", "TotalStockholdersEquity"),
            "assets": ("Assets", "TotalAssets")}
FLOW = ("revenue", "op_income", "net_income")
VARIANTS = ("CFS", "none", "OFS")                                   # 고르는 순서
SPANS = {"3m": (80, 100), "9m": (265, 280), "12m": (350, 380)}       # 손익 기간의 날 수(panel.fund_asof와 같은 폭)
AXIS = "ConsolidatedAndSeparateFinancialStatementsAxis"
NIL = "{http://www.w3.org/2001/XMLSchema-instance}nil"


def _local(tag) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _date(s) -> date | None:
    try:
        return date.fromisoformat(str(s or "").strip()[:10])
    except ValueError:
        return None


def period_end(name: str) -> date | None:
    """보고서 이름 '분기보고서 (2012.09)' → 2012-09-30(그달 말일)."""
    m = R.PERIOD.search(name or "")
    if not m or not 1 <= int(m.group(2)) <= 12:
        return None
    y, mo = int(m.group(1)), int(m.group(2))
    return date(y, mo, calendar.monthrange(y, mo)[1])


def span_of(start: date | None, end: date | None) -> str | None:
    """기간 → '3m'·'9m'·'12m'(손익), 시작이 없으면 'at'(시점). 어느 폭에도 안 맞으면 None."""
    if end is None:
        return None
    if start is None:
        return "at"
    days = (end - start).days
    return next((s for s, (lo, hi) in SPANS.items() if lo <= days <= hi), None)


def _context(c) -> dict:
    """맥락 하나 → {start, end, instant, cons(CFS·OFS·none), other(연결/별도 축이 아닌 차원이 붙었나)}."""
    start = end = None
    instant = False
    cons, other = "none", False
    for el in c.iter():
        n = _local(el.tag)
        if n == "instant":
            end, instant = _date(el.text), True
        elif n == "startDate":
            start = _date(el.text)
        elif n == "endDate":
            end = _date(el.text)
        elif n in ("explicitMember", "typedMember"):
            dim = (el.get("dimension") or "").rsplit(":", 1)[-1]
            mem = (el.text or "").strip().rsplit(":", 1)[-1]
            if dim.endswith(AXIS) and mem.endswith("ConsolidatedMember"):
                cons = "CFS"
            elif dim.endswith(AXIS) and mem.endswith("SeparateMember"):
                cons = "OFS"
            else:
                other = True
    return {"start": None if instant else start, "end": end, "instant": instant, "cons": cons, "other": other}


def facts(zip_bytes: bytes) -> tuple[int, list[tuple[str, dict, float]]]:
    """ZIP 안 인스턴스 문서 전부의 (요소 이름, 맥락, 값). 숫자가 아닌 값과 nil은 뺀다. (읽은 문서 수, 사실들)."""
    try:
        z = zipfile.ZipFile(io.BytesIO(zip_bytes))
    except zipfile.BadZipFile:
        return 0, []
    files, out = 0, []
    for n in z.namelist():
        if not n.lower().endswith(".xbrl"):
            continue
        try:
            root = ET.fromstring(z.read(n))
        except (ET.ParseError, zipfile.BadZipFile, KeyError):
            continue
        files += 1
        ctx = {c.get("id"): _context(c) for c in root.iter() if _local(c.tag) == "context"}
        for el in root.iter():
            ref = el.get("contextRef")
            if not ref or ref not in ctx or (el.get(NIL) or "").lower() == "true":
                continue
            try:
                v = float((el.text or "").strip().replace(",", ""))
            except ValueError:
                continue
            out.append((_local(el.tag), ctx[ref], v))
    return files, out


def _rank(name: str, ends: tuple) -> int | None:
    """요소 이름의 순위: 표준 이름은 목록 순서대로 0, 1, 2…, 회사 확장 요소('…_이름')는 그 뒤. 맞지 않으면 None."""
    if name in ends:
        return ends.index(name)
    for i, e in enumerate(ends):
        if name.endswith("_" + e):
            return len(ends) + i
    return None


def _how(name: str, ends: tuple) -> str | None:
    r = _rank(name, ends)
    return None if r is None else "exact" if r < len(ends) else "suffix"


def candidates(zip_bytes: bytes, report_name: str) -> tuple[int, dict]:
    """보고서 하나의 후보 값 → (문서 수, {(계정, 기간 종류, 변형): {value, how, n}}). 기간 끝이 보고서 기간 끝과 같은 값만.
    value는 같은 자리에 서로 다른 값이 둘 이상이면 None(모호, n이 그 개수). how: exact(표준 이름) 또는 suffix(확장 요소 — 표준 이름이 없을 때만)."""
    end = period_end(report_name)
    files, fs = facts(zip_bytes)
    found: dict[tuple, dict[int, set]] = {}
    for name, c, v in fs:
        if c["other"] or end is None or c["end"] != end:
            continue
        for k, ends in CONCEPTS.items():
            rank = _rank(name, ends)
            if rank is None:
                continue
            span = span_of(c["start"], c["end"])
            if span is None or (k in FLOW) == (span == "at"):
                continue
            found.setdefault((k, span, c["cons"]), {}).setdefault(rank, set()).add(v)
    out = {}
    for key, ranks in found.items():
        best = min(ranks)                                                # 앞선 이름이 있으면 그것만
        vals = ranks[best]
        out[key] = {"value": next(iter(vals)) if len(vals) == 1 else None, "how": "exact" if best < len(CONCEPTS[key[0]]) else "suffix",
                    "n": len(vals), "rank": best}
    return files, out


def names_with(zip_bytes: bytes, report_name: str, span: str, value: float) -> set[str]:
    """그 보고서에서 기간 종류가 span이고 값이 value와 같은(0.5% 안) 요소 이름들(긴 숫자는 #으로 가린다). 다른 차원이 붙은 값은 뺀다.
    진단용 — API 값을 우리가 못 꺼냈거나 다르게 꺼냈을 때, API가 어느 이름을 썼는지 짐작한다."""
    import re
    end = period_end(report_name)
    _, fs = facts(zip_bytes)
    out = set()
    for name, c, v in fs:
        if c["other"] or end is None or c["end"] != end or span_of(c["start"], c["end"]) != span:
            continue
        if close(v, value):
            out.add(re.sub(r"\d{4,}", "#", name))
    return out


def choose(cands: dict) -> tuple[str | None, dict]:
    """변형 하나를 고른다: 명시적 연결 → 축 없음 → 명시적 별도 중 값이 하나라도 있는 첫 변형. → (변형, {(계정, 기간 종류): 값})."""
    for var in VARIANTS:
        got = {(k, s): d["value"] for (k, s, v), d in cands.items() if v == var and d["value"] is not None}
        if got:
            return var, got
    return None, {}


def target_span(report_name: str, concept: str) -> str:
    """API 줄과 맞출 기간 종류: 재무상태는 시점, 손익은 사업보고서 12개월·그 밖 3개월."""
    if concept not in FLOW:
        return "at"
    return "12m" if "사업보고서" in (report_name or "") else "3m"


def api_index(frames: list) -> dict:
    """R2 `kr/fund/<연도><분기>.parquet`(API에서 받은 줄)들 → {(종목코드, 계정, 기간 끝, 기간 종류): {접수일: 값}}."""
    import pandas as pd
    out: dict[tuple, dict[str, float]] = {}
    for df in frames:
        if df is None or not len(df):
            continue
        for code, concept, ps, pe, filed, v in zip(df["code"].astype(str), df["concept"], df["period_start"], df["period_end"], df["filed_date"], df["value"]):
            end = _date(pe)
            start = None if ps is None or (isinstance(ps, float) and pd.isna(ps)) else _date(ps)
            span = span_of(start, end)
            if span is None or v is None or (isinstance(v, float) and pd.isna(v)):
                continue
            out.setdefault((code, concept, end, span), {})[str(filed)[:10]] = float(v)
    return out


def close(a: float, b: float, rel: float = 0.005) -> bool:
    """같은 값으로 볼까: 0.5% 안(반올림 단위 차이를 넘는 차이만 틀린 것으로 본다)."""
    return abs(a - b) <= max(1.0, rel * abs(b))
