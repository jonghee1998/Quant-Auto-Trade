"""KRX OPEN API(openapi.krx.co.kr): 한국 전 종목 일별매매정보. 키 KRX_API_KEY(GitHub secret).

- 호출: GET https://data-dbg.krx.co.kr/svc/apis/sto/<id>.json?basDd=YYYYMMDD, 인증키는 헤더 AUTH_KEY.
  한 번 호출하면 그 날짜 그 시장의 전 종목이 온다(그날 거래된 종목만이 아니라 상장 종목 전부 — 나중에 사라진 종목도 그날 줄에 있다).
- 2010-01-04부터 제공. 키와 '서비스별 이용신청'이 둘 다 승인돼야 한다(키만 있으면 401).
- 하루 한도 10,000번(키 1개). 10년 × 2시장 ≈ 4,900번.
- 약관: 비상업적 이용만, 받은 자료는 제3자에게 제공 금지 → 원자료는 R2에만 두고 공개 결과물에는 건수·수익률만 쓴다.
"""
from __future__ import annotations

from datetime import date

from .http import Fetch, HttpError, get_json

BASE = "https://data-dbg.krx.co.kr/svc/apis"
MARKETS = {"KOSPI": "sto/stk_bydd_trd", "KOSDAQ": "sto/ksq_bydd_trd"}
FIRST = date(2010, 1, 4)
# KRX 필드 → 우리 열. 명세가 바뀌어도 아는 이름만 쓰고 모르는 이름은 probe가 알려 준다.
FIELDS = {"MKT_NM": "market_nm", "TDD_OPNPRC": "open", "TDD_HGPRC": "high", "TDD_LWPRC": "low", "TDD_CLSPRC": "close",
          "CMPPREVDD_PRC": "chg", "FLUC_RT": "flt_rt", "ACC_TRDVOL": "volume", "ACC_TRDVAL": "value",
          "MKTCAP": "mcap", "LIST_SHRS": "shares"}
# 종목을 가리키는 이름은 서비스마다 다르다: 단축코드가 ISU_SRT_CD로 따로 오기도 하고, ISU_CD 한 칸에 6자리 단축코드나
# 12자리 ISIN으로 오기도 한다. 그래서 이름이 아니라 값의 모양으로 가린다.
CODE_KEYS = ("ISU_SRT_CD", "ISU_CD", "SRTN_CD")
NAME_KEYS = ("ISU_ABBRV", "ISU_NM", "HTS_KOR_ISNM")
KNOWN_EXTRA = {"BAS_DD", "SECT_TP_NM"}          # 아는 필드지만 우리 열로 쓰지 않는다


def ident(r: dict) -> tuple[str | None, str | None, str | None]:
    """한 줄에서 (단축코드, ISIN, 이름). ISIN만 오면 가운데 6자리가 단축코드다(KR7005930003 → 005930)."""
    vals = [str(r.get(k) or "").strip() for k in CODE_KEYS]
    code = next((v for v in vals if len(v) == 6 and v.isalnum()), None)
    isin = next((v for v in vals if len(v) == 12 and v.isalnum()), None)
    if code is None and isin:
        code = isin[3:9]
    name = next((str(r.get(k)).strip() for k in NAME_KEYS if str(r.get(k) or "").strip()), None)
    return code, isin, name


def num(v) -> float | None:
    """'1,234' · '-' · '' → 숫자 또는 None. KRX는 천 단위 쉼표를 넣고 값이 없으면 '-'를 준다."""
    s = str(v if v is not None else "").replace(",", "").strip()
    if s in ("", "-", "null", "None"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


BLOCK_KEYS = ("OutBlock_1", "outBlock_1", "output")


def out_block(data, source: str, d: date) -> list[dict]:
    """KRX 응답 → 하루치 원본 줄. 모르는 응답 모양은 휴장일(빈 목록)로 치지 않고 HttpError.
    - 아는 키(BLOCK_KEYS) 가운데 있는 첫 키의 값: 목록은 그대로, dict는 한 줄, None·빈 글자는 빈 목록, 그 밖의 형은 오류.
    - 아는 키가 하나도 없으면 완전히 빈 {}이면서 달력이 그날을 휴장이라고 할 때만 빈 목록, 그 밖은 오류.
    - 요청한 날과 다른 BAS_DD·basDd가 오면 오류. 메시지에는 소스 이름·날짜만 쓰고 본문·키 이름은 쓰지 않는다."""
    bad = HttpError(f"{source}: {d.isoformat()} 응답 모양 이상")
    if not isinstance(data, dict):
        raise bad
    key = next((k for k in BLOCK_KEYS if k in data), None)
    if key is None:
        if data or not _calendar_closed(d):
            raise bad
        return []
    v = data[key]
    if v is None or (isinstance(v, str) and v == ""):
        return []
    if isinstance(v, dict):
        v = [v]
    if not isinstance(v, list) or any(not isinstance(r, dict) for r in v):
        raise bad
    want = d.strftime("%Y%m%d")
    for r in v:
        got = str(r.get("BAS_DD") or r.get("basDd") or "").replace("-", "").replace("/", "").strip()
        if got and got != want:
            raise HttpError(f"{source}: 요청한 날({want})과 다른 날({got})이 왔다")
    return v


def _calendar_closed(d: date) -> bool:
    """달력이 지원하는 연도에서 휴장일(주말 포함)로 확인된 날만 True. 달력 밖 연도는 모름 → False."""
    from quant.kr_calendar import KR_MAX_YEAR, KR_MIN_YEAR, is_kr_session
    return KR_MIN_YEAR <= d.year <= KR_MAX_YEAR and not is_kr_session(d)


def raw_day(fetch: Fetch, market: str, d: date, key: str) -> list[dict]:
    """하루치 원본 줄. 휴장일은 빈 목록. 다른 날짜가 오면 멈춘다(요청한 날과 다르면 쓰면 안 된다)."""
    if market not in MARKETS:
        raise ValueError(f"시장: {sorted(MARKETS)} 중 하나")
    data = get_json(fetch, f"{BASE}/{MARKETS[market]}.json", {"basDd": d.strftime("%Y%m%d")},
                    {"AUTH_KEY": key}, source=f"krx/{market}")
    return out_block(data, f"krx/{market}", d)


def day_rows(fetch: Fetch, market: str, d: date, key: str) -> list[dict]:
    """하루치 전 종목 → 공공데이터포털 백필과 같은 열. 종가가 없는 줄(거래정지 등 값이 '-')은 그대로 둔다(거래 없음은 수집이 아니라 분석에서 가린다)."""
    out = []
    for r in raw_day(fetch, market, d, key):
        v = {dst: r.get(src) for src, dst in FIELDS.items()}
        code, isin, name = ident(r)
        if not code:
            continue
        flt = num(v.get("flt_rt"))
        out.append({"date": d.isoformat(), "code": code, "isin": isin, "name": name, "market": market,
                    "open": num(v.get("open")), "high": num(v.get("high")), "low": num(v.get("low")), "close": num(v.get("close")),
                    "chg": num(v.get("chg")), "ret": None if flt is None else flt / 100.0,
                    "volume": num(v.get("volume")), "value": num(v.get("value")),
                    "shares": num(v.get("shares")), "mcap": num(v.get("mcap"))})
    return out


def probe(fetch: Fetch, d: date, key: str, log=print) -> dict:
    """첫 실행용 확인(건수·필드 이름만, 종목 이름·코드는 남기지 않는다): 응답이 오나, 아는 필드가 다 있나, 모르는 필드가 있나."""
    out = {}
    for market in MARKETS:
        try:
            raw = raw_day(fetch, market, d, key)
        except HttpError as e:
            out[market] = {"오류": str(e)[:120]}
            continue
        keys = sorted({k for r in raw for k in r})
        rows = day_rows(fetch, market, d, key)
        filled = {c: sum(1 for r in rows if r.get(c) is not None) for c in ("close", "ret", "volume", "value", "shares", "mcap")}
        out[market] = {"줄 수": len(raw), "필드 수": len(keys),
                       "모르는 필드": [k for k in keys if k not in FIELDS and k not in KNOWN_EXTRA and k not in CODE_KEYS + NAME_KEYS],
                       "없는 필드": [k for k in FIELDS if k not in keys],
                       "종목 이름 칸": [k for k in CODE_KEYS + NAME_KEYS if k in keys],
                       "코드 가려낸 줄": len(rows), "값이 있는 줄": filled}
        log(f"krx probe {market} {d}: {out[market]}")
    return out
