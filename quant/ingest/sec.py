"""SEC EDGAR 재무(XBRL companyfacts). 공개 API, 키 없음. User-Agent(연락처)는 SEC_USER_AGENT 환경변수로만.

미래 데이터 금지: 각 값은 `filed`(공시 접수일) 다음 거래일부터 쓸 수 있다. 같은 기간 값이 정정되면 접수일이 다른 행으로 둘 다 남긴다.
"""
from __future__ import annotations

from .http import Fetch, HttpError, get_json

TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"

# 개념 → 후보 태그(앞에서부터 있는 것 사용)
CONCEPTS = {
    "revenue": ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet"],
    "operating_income": ["OperatingIncomeLoss"],
    "net_income": ["NetIncomeLoss"],
    "eps_diluted": ["EarningsPerShareDiluted"],
    "equity": ["StockholdersEquity"],
    "shares": ["CommonStockSharesOutstanding"],
}
FORMS = {"10-Q", "10-K", "10-Q/A", "10-K/A"}


def _cik(v) -> int | None:
    """cik_str → 양의 정수. 못 바꾸면 None."""
    if isinstance(v, bool):
        return None
    try:
        if isinstance(v, float) and not v.is_integer():
            return None
        n = int(v)
    except (TypeError, ValueError, OverflowError):
        return None
    return n if n > 0 else None


def parse_tickers(data) -> dict[str, int]:
    """회사 목록 응답 → {티커: CIK}. 깨진 항목은 건너뛰고, 목록 모양이 아니거나 담은 항목이 0개면 실패."""
    if not isinstance(data, dict):
        raise HttpError("sec: 회사 목록 모양 이상")
    out: dict[str, int] = {}
    for v in data.values():
        if not isinstance(v, dict):
            continue
        t, cik = v.get("ticker"), _cik(v.get("cik_str"))
        if not isinstance(t, str) or not t.strip() or cik is None:
            continue
        out[t.strip().upper()] = cik
    if not out:
        raise HttpError("sec: 회사 목록 모양 이상")
    return out


def ticker_map(fetch: Fetch, user_agent: str) -> dict[str, int]:
    return parse_tickers(get_json(fetch, TICKERS_URL, None, {"User-Agent": user_agent}, source="sec"))


def company_facts(fetch: Fetch, cik: int, ticker: str, user_agent: str) -> list[dict]:
    data = get_json(fetch, FACTS_URL.format(cik=cik), None, {"User-Agent": user_agent}, source="sec")
    if not isinstance(data, dict) or not isinstance(data.get("facts"), dict):
        raise HttpError("sec: 응답 모양 이상")
    gaap = data["facts"].get("us-gaap") or {}
    dei = data["facts"].get("dei") or {}
    rows: list[dict] = []
    for concept, tags in CONCEPTS.items():
        for tag in tags:
            node = gaap.get(tag) or dei.get(tag)
            if not node:
                continue
            for unit, items in (node.get("units") or {}).items():
                for it in items:
                    if it.get("form") not in FORMS or it.get("val") is None or not it.get("filed") or not it.get("end"):
                        continue
                    rows.append({"market": "US", "code": ticker.upper(), "concept": concept, "unit": unit,
                                 "period_start": it.get("start"), "period_end": it["end"],
                                 "fiscal_period": f"{it.get('fy')}{it.get('fp') or ''}", "value": float(it["val"]),
                                 "filed_date": it["filed"], "form": it["form"], "source": "sec"})
        # 태그를 모두 본다: 회사마다·해마다 쓰는 태그가 바뀐다(예: 매출이 Revenues → RevenueFromContract...).
        # 같은 기간이 여러 태그에 있으면 아래 중복 제거에서 앞 태그 값이 남는다.
    # 같은 (개념, 기간, 접수일) 중복 제거 — 앞 태그 우선
    seen, out = set(), []
    for r in rows:
        k = (r["concept"], r["period_start"], r["period_end"], r["filed_date"], r["unit"])
        if k not in seen:
            seen.add(k)
            out.append(r)
    return out
