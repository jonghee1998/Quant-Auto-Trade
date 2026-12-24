"""소스별 수집 → DB 스키마 모양의 행(dict) 목록. 저장은 store 단계에서 한다."""
from __future__ import annotations

import hashlib
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import html
import math
import re
from typing import Any

from .http import Fetch, HttpError, get_json, get_text

_TAG = re.compile(r"<[^>]+>")


def _num(v: Any) -> float | None:
    if v is None or v == "" or v == ".":
        return None
    try:
        return float(str(v).replace(",", ""))
    except ValueError:
        return None


def _clean(s: str) -> str:
    return html.unescape(_TAG.sub("", s or "")).strip()


def url_hash(url: str) -> str:
    return hashlib.sha256(url.strip().encode()).hexdigest()[:32]


# ---------------------------------------------------------------- 미국 일봉: Tiingo
def tiingo_daily(fetch: Fetch, ticker: str, start: date, end: date, token: str, strict_adj: bool = False) -> list[dict]:
    """strict_adj: 수정 종가를 못 읽은 줄이 하나라도 있으면 HttpError(기본은 계수 1.0으로 둔다).
    매일 수집은 이 계수로 옛 줄 전체를 이어 고치므로(store.rescale_us_adj) 모르는 값을 1.0으로 치면 안 된다."""
    data = get_json(fetch, f"https://api.tiingo.com/tiingo/daily/{ticker.lower()}/prices",
                    {"startDate": start.isoformat(), "endDate": end.isoformat(), "format": "json"},
                    {"Authorization": f"Token {token}"}, source="tiingo")
    if strict_adj and (not isinstance(data, list) or not all(isinstance(d, dict) for d in data)):
        raise HttpError("tiingo: 응답 모양 이상")  # 본문은 넣지 않는다
    rows, bad = [], 0
    for d in data or []:
        close, adj = _num(d.get("close")), _num(d.get("adjClose"))
        if close is None or close <= 0:
            continue
        if strict_adj and not (adj is not None and 0 < adj < math.inf and 0 < adj / close < math.inf):
            bad += 1
            continue
        rows.append({"market": "US", "code": ticker.upper(), "date": d["date"][:10],
                     "open": _num(d.get("open")), "high": _num(d.get("high")), "low": _num(d.get("low")),
                     "close": close, "adj_factor": (adj / close) if adj else 1.0,
                     "volume": _num(d.get("volume")), "source": "tiingo"})
    if bad:
        raise HttpError(f"tiingo: 수정 종가를 못 읽은 줄 {bad}개")
    return rows


# ---------------------------------------------------------------- 매크로·VIX: FRED
FRED_WEEKLY_RELEASE = {"DTWEXBGS", "DEXKOUS"}
# 시장 금리의 월평균(사후 수정 없음): ALFRED 빈티지가 늦게 시작해도 '그 달 끝 + 15일'에 알 수 있던 값으로 본다(계획 #73)
FRED_MARKET_MONTHLY = {"IR3TIB01KRM156N"}  # 일별 값이지만 H.10 보고서로 주 1회 묶어 발표
FRED_DAILY = {"VIXCLS", "VXVCLS", "DEXKOUS", "DGS10", "DGS2", "T10Y2Y", "T10Y3M", "DFF", "BAMLH0A0HYM2",
              "USEPUINDXD", "WLEMUINDXD", "DTWEXBGS", "DCOILWTICO", "T5YIE", "DFII10", "BAMLC0A0CM", "BAA10Y", "DTB3"}


# 신문 기사 지수는 발표 뒤에 값이 고쳐진다. 창을 넓히면 고쳐진 값이 '다음 날 알던 값'(release_date = ref + 1일)을
# 덮으므로 일부러 넓히지 않는다(start 그대로).
FRED_REVISED_DAILY = {"USEPUINDXD", "WLEMUINDXD"}
# 가정: 나머지 일간 계열(DEXKOUS·DTWEXBGS·DCOILWTICO처럼 한 주 치가 한꺼번에 나오는 것 포함)은 뒤에 값이
# 고쳐지는 일이 드물다고 보고 45일 창으로 넓힌다. 고쳐지면 그 값이 '7일 뒤 알던 값'을 덮을 수 있는 위험을
# 알고 받아들인다. 고쳐지는 계열이 확인되면 FRED_REVISED_DAILY에 더한다.
FRED_DAILY_WINDOW = 45
# 월간·주간·그 밖의 모르는 계열: 기준일보다 한참 늦게 발표되므로 200일 창.
FRED_SLOW_WINDOW = 200


def fred_start(series: str, start: date, today: date) -> date:
    """계열마다 observation_start. 언제나 min(start, 계산값)이라 긴 백필의 시작일을 뒤로 밀지 않는다."""
    if series in FRED_REVISED_DAILY:
        return start
    window = FRED_DAILY_WINDOW if series in FRED_DAILY else FRED_SLOW_WINDOW
    return min(start, today - timedelta(days=window))


def fred_series(fetch: Fetch, series: str, start: date, api_key: str) -> list[dict]:
    """release_date = 그 값이 처음 공개된 날. 백테스트는 이 날짜 이후에만 쓴다.

    ALFRED '처음 발표된 값만'(output_type=4)으로 받아 정정 전 값과 첫 발표일을 쓴다.
    발표 기록(빈티지)이 시작되기 전 값은 realtime_start가 기록 시작일(수년 뒤)이다 → 그대로 둔다.
    즉 '그날 전에는 몰랐던 값'으로 남긴다. (예전엔 기준일+35일로 바꿔 넣어, 나중에 다시 계산된 값이
    당시에 알던 값처럼 들어갔다 — Fable 판정 #57에서 발견한 누수)
    일간 시장 시리즈는 빈티지가 너무 많아 다음 날 공개로, 주 1회 묶어 발표되는 것(달러지수·원/달러)은 7일 뒤로 본다.
    """
    params = {"series_id": series, "observation_start": start.isoformat(), "api_key": api_key, "file_type": "json"}
    daily = series in FRED_DAILY
    market_monthly = series in FRED_MARKET_MONTHLY
    if not daily and not market_monthly:
        # 일간 시장 시리즈는 빈티지가 수천 개라 FRED가 거절(최대 2,000) → 다음 날 발표로 보고 첫 발표값 조회는 월간·주간만
        params.update({"realtime_start": "1776-07-04", "realtime_end": "9999-12-31", "output_type": 4})
    data = get_json(fetch, "https://api.stlouisfed.org/fred/series/observations", params, source="fred")
    obs = data.get("observations") if isinstance(data, dict) else None
    if not isinstance(obs, list) or not all(isinstance(o, dict) for o in obs):
        raise HttpError("fred: 응답 모양 이상")  # 본문은 넣지 않는다. 0건 성공으로 치지 않음
    lag = timedelta(days=7 if series in FRED_WEEKLY_RELEASE else 1 if daily else 45 if market_monthly else 35)
    rows = []
    for o in obs:
        v = _num(o.get("value"))
        if v is None:
            continue
        ref = date.fromisoformat(o["date"])
        rel = date.fromisoformat(o.get("realtime_start") or o["date"])
        if daily or market_monthly or rel < ref:  # 일간은 다음 날(또는 주간 발표 7일), 기록이 이상하면(발표일 < 기준일) 보수적으로
            rel = ref + lag
        rows.append({"series": series, "ref_date": o["date"], "release_date": rel.isoformat(), "value": v, "source": "fred"})
    return rows


# ---------------------------------------------------------------- LME 구리 현금가(달러/톤): Westmetall
# 키 없는 공개 표. 가격은 LME 라이선스 대상이라 DB에만 저장하고 저장소·테스트·로그에는 값을 남기지 않는다.
WESTMETALL_URL = "https://www.westmetall.com/en/markdaten.php"
_MONTHS = {m: i for i, m in enumerate(
    ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
     "November", "December"], 1)}
_CU_DATE = re.compile(r"(\d{1,2})\.\s*([A-Za-z]+)\s+(\d{4})")


def westmetall_cu(fetch: Fetch, year: int) -> list[dict]:
    """그 해의 'LME Copper Cash-Settlement'(달러/톤). 표: 날짜 | 현금가 | 3개월 | 재고, 월이 바뀔 때 머리글 행이 반복된다.

    release_date = 다음 날: LME 공식 무료 값이 다음 날 공개라서, 신호에 쓸 때도 그날 값을 그날 알았다고 보지 않는다.
    """
    text = get_text(fetch, WESTMETALL_URL, {"action": "table", "field": "LME_Cu_cash", "year": year}, source="westmetall")
    rows: dict[str, dict] = {}
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", text, re.S | re.I):
        cells = [_clean(c) for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tr, re.S | re.I)]
        m = _CU_DATE.fullmatch(cells[0]) if len(cells) >= 2 else None
        v = _num(cells[1]) if m else None
        mon = _MONTHS.get(m.group(2).capitalize()) if m else None
        if v is None or mon is None:
            continue
        ref = date(int(m.group(3)), mon, int(m.group(1)))
        rows[ref.isoformat()] = {"series": "LME_CU", "ref_date": ref.isoformat(),
                                 "release_date": (ref + timedelta(days=1)).isoformat(), "value": v, "source": "westmetall"}
    return sorted(rows.values(), key=lambda r: r["ref_date"])


# ---------------------------------------------------------------- 한국 시세: 공공데이터포털(금융위원회)
# 지금 발급되는 키는 V2 주소에만 등록된다. 예전 /service/... 주소는 같은 키를 "등록되지 않은 키"(403)로 거부.
DATA_GO_KR = "https://apis.data.go.kr/1160100"
KR_ENDPOINTS = {
    "stock": f"{DATA_GO_KR}/GetStockSecuritiesInfoService_V2/getStockPriceInfo_V2",
    "etf": f"{DATA_GO_KR}/GetSecuritiesProductInfoService_V2/getETFPriceInfo_V2",
}


# 지수(금융위원회_지수시세정보 V2). 이름은 포털 표기와 정확히 같아야 해서 후보를 여럿 둔다.
KR_INDEX_URL = f"{DATA_GO_KR}/GetMarketIndexInfoService_V2"
KR_INDEXES = {  # code: (오퍼레이션, 검색어, 허용 이름들)
    "KOSPI": ("getStockMarketIndex_V2", "코스피", ("코스피",)),
    "KOSDAQ": ("getStockMarketIndex_V2", "코스닥", ("코스닥",)),
    "KOSPI200": ("getStockMarketIndex_V2", "코스피", ("코스피 200", "코스피200")),
    "VKOSPI": ("getDerivationProductMarketIndex_V2", "변동성", ("코스피 200 변동성지수", "코스피200 변동성지수", "VKOSPI")),
}


_RESULT_CODE = re.compile(r"[0-9]{1,3}")
_TOTAL = re.compile(r"[0-9]+")


def kr_page(data: Any, source: str, page: int, page_size: int,
            expected_total: int | None = None) -> tuple[list[dict], int]:
    """공공데이터포털 응답 한 쪽 → (원본 줄 목록, totalCount). 모르는 모양·오류·잘린 목록은 HttpError.
    메시지에는 소스 이름과 결과 코드(숫자 1~3자리일 때만)만 넣는다. resultMsg·본문·키는 넣지 않는다."""
    if not isinstance(data, dict) or not isinstance(data.get("response"), dict):
        raise HttpError(f"{source}: 응답 모양 이상(response 없음)")
    response = data["response"]
    if "header" in response:
        header = response["header"]
        if not isinstance(header, dict):
            raise HttpError(f"{source}: 응답 header 모양 이상")
        if "resultCode" in header:
            raw = header["resultCode"]
            code = raw if isinstance(raw, str) else None  # 공백을 지우지 않는다: ' 00 '은 형식 밖
            if code == "03" and page < 2:
                return [], 0
            if code != "00":
                shown = code if code is not None and _RESULT_CODE.fullmatch(code) else "형식 밖"
                raise HttpError(f"{source}: 결과 코드 {shown}")
    body = response.get("body")
    if not isinstance(body, dict):
        raise HttpError(f"{source}: 응답 모양 이상(body 없음)")
    tc = body.get("totalCount")
    if isinstance(tc, float) and tc.is_integer():
        tc = int(tc)
    if isinstance(tc, str) and _TOTAL.fullmatch(tc.strip()):
        tc = int(tc.strip())
    if isinstance(tc, bool) or not isinstance(tc, int) or tc < 0:
        raise HttpError(f"{source}: totalCount 이상")
    if expected_total is not None and tc != expected_total:
        raise HttpError(f"{source}: 쪽 사이 totalCount 달라짐")
    raw_items = body.get("items")
    if raw_items is None or raw_items == "":
        items: Any = []
    elif isinstance(raw_items, dict):
        items = raw_items.get("item")  # 키 없음·null은 모르는 모양 → 아래에서 실패
        if isinstance(items, dict):
            items = [items]
    else:
        raise HttpError(f"{source}: items 모양 이상")
    if not isinstance(items, list) or not all(isinstance(it, dict) for it in items):
        raise HttpError(f"{source}: items 모양 이상")
    if tc == 0 and page >= 2:
        raise HttpError(f"{source}: 목록이 잘림")  # 0건은 1쪽(휴장일)일 때만 정상
    need = max(0, min(page_size, tc - (page - 1) * page_size))
    if len(items) < need:
        raise HttpError(f"{source}: 목록이 잘림")
    return items, tc


def kr_index(fetch: Fetch, code: str, start: date, end: date, service_key: str, page_size: int = 1000) -> list[dict]:
    """한 지수의 기간 일별 종가. 이름이 안 맞으면 응답에 있던 이름을 오류에 담아 고칠 수 있게 한다."""
    op, like, names = KR_INDEXES[code]
    service_key = kr_service_key(service_key)
    seen: set[str] = set()
    rows, page, total = [], 1, None
    while True:
        data = get_json(fetch, f"{KR_INDEX_URL}/{op}",
                        {"serviceKey": service_key, "resultType": "json", "numOfRows": page_size, "pageNo": page,
                         "likeIdxNm": like, "beginBasDt": start.strftime("%Y%m%d"),
                         "endBasDt": (end + timedelta(days=1)).strftime("%Y%m%d")},  # endBasDt는 끝 날짜 미포함
                        source=f"data.go.kr/index")
        items, page_total = kr_page(data, "data.go.kr/index", page, page_size, total)
        total = page_total if page == 1 else total
        for it in items:
            nm = str(it.get("idxNm", "")).strip()
            seen.add(nm)
            close = _num(it.get("clpr"))
            if nm not in names or close is None or close <= 0:
                continue
            d = it["basDt"]
            rows.append({"market": "KR", "code": code, "name": nm, "kind": "index", "date": f"{d[:4]}-{d[4:6]}-{d[6:]}",
                         "open": _num(it.get("mkp")), "high": _num(it.get("hipr")), "low": _num(it.get("lopr")),
                         "close": close, "adj_factor": 1.0, "volume": None, "source": "data.go.kr"})
        if page * page_size >= total:
            break
        page += 1
    if not rows and seen:
        raise ValueError(f"지수 이름 불일치({code}): 응답 이름 예 {sorted(seen)[:12]}")
    return rows


def kr_service_key(key: str) -> str:
    """포털의 '인코딩 키'(%2B 등)를 넣어도 두 번 인코딩되지 않게 원래 키로 되돌린다."""
    from urllib.parse import unquote
    key = key.strip()
    return unquote(key) if "%" in key else key


KR_BASE_TOL = 0.00015  # 등락률(fltRt)은 소수 둘째 자리까지라 반올림 오차만 허용한다


def kr_base_price(close: float | None, vs: float | None, flt: float | None) -> float | None:
    """기준가(그날 등락을 재는 바탕 가격) = 종가 − 전일 대비. 모르거나 등락률(%)과 맞지 않으면 None.
    등락률 대조는 부호가 빠지거나 칸 뜻이 바뀐 응답을 거른다."""
    if any(v is None or not math.isfinite(v) for v in (close, vs, flt)) or close <= 0:
        return None
    base = close - vs
    if not math.isfinite(base) or base <= 0 or abs(close / base - 1 - flt / 100) > KR_BASE_TOL:
        return None
    return base


def kr_daily(fetch: Fetch, kind: str, bas_dt: date, service_key: str, page_size: int = 1000,
             with_shares: bool = False) -> list[dict]:
    """하루치 전 종목(페이지 반복). T+1 13시 이후 반영. with_shares: 상장주식수(lstgStCnt)도 담는다(PER·PBR용).
    base_price: 기준가(모르면 None). 수정계수는 저장한 뒤 store.refresh_kr_adj가 이 값으로 다시 계산한다."""
    service_key = kr_service_key(service_key)
    rows, page, total = [], 1, None
    while True:
        data = get_json(fetch, KR_ENDPOINTS[kind],
                        {"serviceKey": service_key, "resultType": "json", "numOfRows": page_size,
                         "pageNo": page, "basDt": bas_dt.strftime("%Y%m%d")}, source=f"data.go.kr/{kind}")
        items, page_total = kr_page(data, f"data.go.kr/{kind}", page, page_size, total)
        total = page_total if page == 1 else total
        for it in items:
            close = _num(it.get("clpr"))
            if close is None or close <= 0:
                continue
            d = it["basDt"]
            rows.append({"market": "KR", "code": it["srtnCd"], "name": it.get("itmsNm"), "kind": kind,
                         "date": f"{d[:4]}-{d[4:6]}-{d[6:]}", "open": _num(it.get("mkp")),
                         "high": _num(it.get("hipr")), "low": _num(it.get("lopr")), "close": close,
                         "adj_factor": 1.0, "base_price": kr_base_price(close, _num(it.get("vs")), _num(it.get("fltRt"))),
                         "volume": _num(it.get("trqu")), "source": "data.go.kr",
                         **({"shares": _num(it.get("lstgStCnt"))} if with_shares and kind == "stock" else {})})
        if page * page_size >= total:
            return rows
        page += 1


# 검산용 국내 상장 S&P500 ETF(실험실 5차, 계획 #79): 이름으로 고른다 — 레버리지·인버스·커버드콜·채권혼합 등은 뺀다
KR_TRACK_NAME = re.compile(r"^(TIGER|KODEX|ACE|RISE|KBSTAR|SOL|KIWOOM|KOSEF|HANARO|1Q|PLUS) ?미국S&P500(TR)?(\(H\))?$")


def kr_etf_history(fetch: Fetch, start: date, end: date, service_key: str, like: str = "S&P500", page_size: int = 1000) -> list[dict]:
    """이름에 like가 든 ETF의 기간 일별 종가(공공데이터포털 증권상품시세, 기간 조회). 검산용 종목 이름 규칙만 남긴다."""
    service_key = kr_service_key(service_key)
    rows, page, total = [], 1, None
    while True:
        data = get_json(fetch, KR_ENDPOINTS["etf"],
                        {"serviceKey": service_key, "resultType": "json", "numOfRows": page_size, "pageNo": page,
                         "likeItmsNm": like, "beginBasDt": start.strftime("%Y%m%d"),
                         "endBasDt": (end + timedelta(days=1)).strftime("%Y%m%d")}, source="data.go.kr/etf_hist")
        items, page_total = kr_page(data, "data.go.kr/etf_hist", page, page_size, total)
        total = page_total if page == 1 else total
        for it in items:
            name = (it.get("itmsNm") or "").strip()
            close = _num(it.get("clpr"))
            if not KR_TRACK_NAME.match(name) or close is None or close <= 0:
                continue
            d = it["basDt"]
            rows.append({"market": "KR", "code": it["srtnCd"], "name": name, "kind": "etf", "date": f"{d[:4]}-{d[4:6]}-{d[6:]}",
                         "open": _num(it.get("mkp")), "high": _num(it.get("hipr")), "low": _num(it.get("lopr")), "close": close,
                         "adj_factor": 1.0, "volume": _num(it.get("trqu")), "source": "data.go.kr"})
        if page * page_size >= total:
            return rows
        page += 1


# ---------------------------------------------------------------- 뉴스: Naver(한국), Finnhub(미국)
NAVER_NEWS_URL = "https://naverapihub.apigw.ntruss.com/search/v1/news"


def _is_text(v: Any) -> bool:
    return isinstance(v, str) and bool(v.strip())


def _rfc_time(v: Any) -> str | None:
    """RFC 2822 게시 시각 → 시간대 있는 ISO 문자열. 못 읽으면 None(시간대가 없으면 UTC)."""
    if not _is_text(v):
        return None
    try:
        d = parsedate_to_datetime(v)
        return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).isoformat()
    except (TypeError, ValueError, OverflowError, IndexError):
        return None


def _unix_time(v: Any) -> str | None:
    """Finnhub datetime(정수·숫자 문자열, 0 이하는 무효) → UTC ISO 문자열. 못 읽으면 None."""
    if isinstance(v, bool) or not isinstance(v, (int, str)):
        return None
    try:
        n = int(v)
        return datetime.fromtimestamp(n, timezone.utc).isoformat() if n > 0 else None
    except (ValueError, OverflowError, OSError):
        return None


def _check_dropped(source: str, kept: int, dropped: int) -> None:
    if dropped > kept:  # 버린 줄이 더 많으면 필드 이름이 바뀐 것으로 본다
        raise HttpError(f"{source}: 읽지 못한 기사가 더 많음")


def _finnhub_rows(data: Any, tickers: list[str], source: str) -> list[dict]:
    if not isinstance(data, list):
        raise HttpError("finnhub: 응답 모양 이상")  # 본문은 넣지 않는다
    rows, dropped = [], 0
    for it in data:
        row = None
        if isinstance(it, dict):
            url, head, pub = it.get("url"), it.get("headline"), _unix_time(it.get("datetime"))
            if _is_text(url) and _is_text(head) and pub:
                row = {"url_hash": url_hash(url), "url": url, "title": head.strip(), "publisher": it.get("source"),
                       "published_at": pub, "tickers": list(tickers), "source": source}
        if row:
            rows.append(row)
        else:
            dropped += 1
    _check_dropped("finnhub", len(rows), dropped)
    return rows


def naver_news(fetch: Fetch, query: str, client_id: str, client_secret: str, display: int = 100) -> list[dict]:
    # 2026-07-31부터 검색 API는 NAVER API HUB(네이버 클라우드)로 이관: 주소·헤더가 바뀌었고 키도 HUB에서 새로 받는다.
    data = get_json(fetch, NAVER_NEWS_URL,
                    {"query": query, "display": display, "start": 1, "sort": "date"},
                    {"X-NCP-APIGW-API-KEY-ID": client_id.strip(), "X-NCP-APIGW-API-KEY": client_secret.strip()}, source="naver")
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        raise HttpError("naver: 응답 모양 이상")  # 본문은 넣지 않는다
    rows, dropped = [], 0
    for it in data["items"]:
        row = None
        if isinstance(it, dict):
            url = it.get("originallink") or it.get("link")
            title = it.get("title")
            pub = _rfc_time(it.get("pubDate"))
            if _is_text(url) and isinstance(title, str) and _clean(title) and pub:
                row = {"url_hash": url_hash(url), "url": url, "title": _clean(title),
                       "publisher": None, "published_at": pub, "tickers": [], "source": "naver"}
        if row:
            rows.append(row)
        else:
            dropped += 1
    _check_dropped("naver", len(rows), dropped)
    return rows


GOOGLE_NEWS_URL = "https://news.google.com/rss/search"


def google_news(fetch: Fetch, query: str, lang: str = "ko", when: str = "1d") -> list[dict]:
    """한국 시장 헤드라인(키 없음). 구글 뉴스 RSS: 제목·언론사·시각만 있고 본문 요약은 없다.
    공식 API가 아니라 형식이 바뀔 수 있다 → 파싱 실패는 HttpError처럼 이 소스만 실패로 남는다."""
    import xml.etree.ElementTree as ET
    loc = {"ko": ("ko", "KR", "KR:ko"), "en": ("en-US", "US", "US:en")}[lang]
    text = get_text(fetch, GOOGLE_NEWS_URL, {"q": f"{query} when:{when}", "hl": loc[0], "gl": loc[1], "ceid": loc[2]},
                    {"User-Agent": "Mozilla/5.0 (quant-auto-trade)"}, source="google_news")
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        raise HttpError("google_news: 응답 모양 이상") from None  # 본문은 넣지 않는다
    if root.tag != "rss" or root.find("channel") is None:
        raise HttpError("google_news: 응답 모양 이상")
    rows, dropped = [], 0
    for it in root.iter("item"):
        url, title, pub = it.findtext("link"), it.findtext("title") or "", _rfc_time(it.findtext("pubDate"))
        publisher = (it.findtext("source") or "").strip() or None
        if publisher and title.endswith(f" - {publisher}"):  # 제목 끝의 " - 언론사"는 따로 둔다
            title = title[: -len(publisher) - 3]
        if not _is_text(url) or not pub or not _clean(title):
            dropped += 1
            continue
        rows.append({"url_hash": url_hash(url), "url": url, "title": _clean(title), "publisher": publisher,
                     "published_at": pub, "tickers": [],
                     "source": "google_news" if lang == "ko" else "google_news_en"})
    _check_dropped("google_news", len(rows), dropped)
    return rows


ECB_90D_URL = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist-90d.xml"
ECB_ALL_URL = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist.xml"
ECB_90D_SPAN_DAYS = 80  # start가 today−80일 이후면 최근 90일 파일로 충분하다(휴일·지연 여유)


def _local(tag: Any) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _positive(v: Any) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) and x > 0 else None


def ecb_usdkrw(fetch: Fetch, start: date, today: date) -> list[dict]:
    """유럽중앙은행(ECB) 기준환율로 계산한 원/달러(키 없음, 평일 하루 한 번). 1유로당 값이라 KRW÷USD.
    유럽 낮 14시쯤 시세가 한국 시각 자정 무렵 발표된다 → 다음 날(release_date)에 알게 된 값으로 적는다. 화면 전용(백테스트 금지)."""
    import xml.etree.ElementTree as ET
    url = ECB_90D_URL if start >= today - timedelta(days=ECB_90D_SPAN_DAYS) else ECB_ALL_URL
    text = get_text(fetch, url, None, {"User-Agent": "Mozilla/5.0 (quant-auto-trade)"}, source="ecb")
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        raise HttpError("ecb: 응답 모양 이상") from None  # 본문은 넣지 않는다
    days = [e for e in root.iter() if _local(e.tag) == "Cube" and "time" in e.attrib]
    if not days:
        raise HttpError("ecb: 응답 모양 이상")
    by_day: dict[date, float] = {}
    dropped = 0
    for d in days:
        try:
            ref = date.fromisoformat(str(d.attrib["time"]).strip())
        except ValueError:
            dropped += 1  # 날짜를 못 읽는 묶음은 창과 상관없이 센다
            continue
        if ref < start or ref > today:
            continue
        rates = {c.attrib.get("currency"): c.attrib.get("rate") for c in d if _local(c.tag) == "Cube"}
        usd, krw = _positive(rates.get("USD")), _positive(rates.get("KRW"))
        value = round(krw / usd, 2) if usd and krw else None
        if value is None or not math.isfinite(value) or value <= 0:
            dropped += 1
            continue
        by_day[ref] = value  # 같은 날짜는 뒤에 나온 것
    rows = [{"series": "ECB_USDKRW", "ref_date": ref.isoformat(), "release_date": (ref + timedelta(days=1)).isoformat(),
             "value": v, "source": "ecb"}
            for ref, v in sorted(by_day.items())]
    if dropped > len(rows):
        raise HttpError("ecb: 읽지 못한 날짜가 더 많음")
    return rows


def finnhub_market_news(fetch: Fetch, token: str) -> list[dict]:
    """시장 전체 뉴스(Finnhub general). 종목 뉴스와 달리 개별 기업 홍보 기사가 거의 없다 → 홈 미국 뉴스의 기본."""
    data = get_json(fetch, "https://finnhub.io/api/v1/news", {"category": "general"},
                    {"X-Finnhub-Token": token}, source="finnhub")
    return _finnhub_rows(data, [], "finnhub_market")


def finnhub_news(fetch: Fetch, symbol: str, start: date, end: date, token: str) -> list[dict]:
    data = get_json(fetch, "https://finnhub.io/api/v1/company-news",
                    {"symbol": symbol, "from": start.isoformat(), "to": end.isoformat()},
                    {"X-Finnhub-Token": token}, source="finnhub")
    return _finnhub_rows(data, [symbol.upper()], "finnhub")
