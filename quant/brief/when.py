"""글의 날짜 판단을 모두 모은 곳(순수 함수 — DB·지금 시각을 스스로 읽지 않고 예외를 내지 않는다).

core.py를 import하지 않는다(core·run·events가 이 파일을 쓴다).
용어: '값 날짜' = 지표(quotes) 원소의 date, '기준일' = 입력 date(미국 시세 마지막 날), '글 날짜' = ai.quoteDates[지표 id].
날짜·시각은 한국 시각(Asia/Seoul)의 달력 날짜로 비교한다(값 날짜 글자는 그대로 쓴다).
"""
from __future__ import annotations

import math
import re
from datetime import date, datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")
KR_NEWS_MIN_HOURS, KR_NEWS_MAX_HOURS = 36, 168
_YMD = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# 지표마다: basis = 이 값이 어느 때 값인지, words = 기사 제목에서 이 지표 기사를 찾는 정규식(대소문자 구분 없음)
QUOTE_INFO: dict[str, dict[str, str]] = {
    "spx": {"basis": "미국 ETF의 뉴욕 장 마감 값", "words": r"s&p|spx|나스닥|nasdaq|다우|뉴욕증시|미국 증시|월가|wall street|\bstocks?\b"},
    "ndx": {"basis": "미국 ETF의 뉴욕 장 마감 값", "words": r"나스닥|nasdaq|s&p|뉴욕증시|미국 증시|월가|wall street|\bstocks?\b"},
    "korea": {"basis": "한국 장 마감 값", "words": r"코스피|kospi"},
    "kosdaq": {"basis": "한국 장 마감 값", "words": r"코스닥|kosdaq"},
    "usdkrw": {"basis": "뉴욕 정오 환율(미국 연준 발표). 서울 외환시장 오후 3시 30분 종가와 숫자와 방향이 다를 수 있음",
               "words": r"환율|원/달러|원·달러|달러/원|korean won|won[- ]dollar|dollar[-/ ]won"},
    "vix": {"basis": "미국 장 마감 값", "words": r"\bvix\b|변동성|volatility|공포지수"},
    "vkospi": {"basis": "한국 장 마감 값", "words": r"vkospi|변동성지수|코스피"},
    "copper": {"basis": "런던금속거래소 현금가(런던 낮 공식 가격)", "words": r"구리|copper"},
    "dollar": {"basis": "미국 연준의 넓은 범위 달러 지수(뉴욕 정오). 흔히 말하는 DXY와 다른 지수", "words": r"달러|dollar|\bdxy\b"},
    "us10y": {"basis": "그날 미국 10년 만기 국채 금리(미국 재무부·연준 발표)", "words": r"국채|금리|treasur|yield"},
    "wti": {"basis": "미국 쿠싱 현물 가격(미국 에너지정보청 발표). 선물 종가와 숫자가 다를 수 있음", "words": r"유가|원유|wti|crude|\boil\b"},
}


ECB_BASIS = "유럽중앙은행 기준환율로 계산한 원/달러(유럽 낮 2시쯤, 한국 밤 9~10시쯤 시세). 서울 외환시장 오후 3시 30분 종가와 숫자와 방향이 다를 수 있음"


def basis_of(quote: Any) -> str | None:
    """지표 하나의 basis 글. usdkrw이면서 source가 정확히 'ecb'일 때만 유럽중앙은행 글, 그 밖은 QUOTE_INFO의 basis(모르는 지표는 None)."""
    if not isinstance(quote, dict) or not isinstance(quote.get("id"), str) or quote["id"] not in QUOTE_INFO:
        return None
    src = quote.get("source")
    if quote["id"] == "usdkrw" and isinstance(src, str) and src == "ecb":
        return ECB_BASIS
    return QUOTE_INFO[quote["id"]]["basis"]


def title_matches(qid: str, title: Any) -> bool:
    """기사 제목이 그 지표 기사로 보이나(QUOTE_INFO words). 모르는 지표·글자가 아닌 제목은 False."""
    info = QUOTE_INFO.get(qid) if isinstance(qid, str) else None
    return bool(info and isinstance(title, str) and re.search(info["words"], title, re.I))


def _day(v) -> date | None:
    try:
        return date.fromisoformat(v) if isinstance(v, str) else None
    except ValueError:
        return None


def _utc(v) -> datetime | None:
    """기사 시각(datetime 또는 ISO 글자) → 시간대 있는 datetime. 시간대가 없으면 UTC로 본다. 읽지 못하면 None."""
    try:
        t = v if isinstance(v, datetime) else datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def ymd(v: Any) -> date | None:
    """값 날짜 글자('YYYY-MM-DD' 10글자)만 읽는다. 그 밖은 None."""
    return _day(v) if isinstance(v, str) and _YMD.match(v) else None


def kst_day(v: Any) -> date | None:
    """시간대 있는 datetime·ISO 시각 글자 → 한국 시각 날짜(시간대가 없으면 UTC로 봄). 'YYYY-MM-DD' 10글자는 그 날짜 그대로. 못 읽으면 None."""
    try:
        if isinstance(v, datetime):
            return _utc(v).astimezone(KST).date()
        if isinstance(v, date):
            return v
        if not isinstance(v, str):
            return None
        s = v.strip()
        if len(s) == 10:
            return ymd(s)
        t = _utc(s)
        return t.astimezone(KST).date() if t else None
    except (ValueError, OverflowError, OSError):
        return None


def move_of(change: Any) -> str | None:
    """하루 변화 → 'up' | 'down' | 'flat'. 유한한 숫자가 아니면(bool 포함) None. 화면(lib/format.ts whyTitle)과 같은 규칙."""
    if isinstance(change, bool) or not isinstance(change, (int, float)) or not math.isfinite(change):
        return None
    return "flat" if change == 0 else "up" if change > 0 else "down"


def window(day: Any) -> tuple[date, date] | None:
    """값 날짜 D의 이유로 쓸 수 있는 기사가 나온 날(D ~ D+1). 미국 장 마감이 한국 시각 다음 날 새벽이라 하루 뒤까지 본다."""
    d = kst_day(day)
    return (d, d + timedelta(days=1)) if d else None


# ---------------------------------------------------------------- 글에 적힌 날짜
_ISO = r"(?<!\d)(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)"
_MD = r"(?<!\d)(\d{1,2})\s*월\s*(\d{1,2})\s*일"
_BARE = r"(?<![\d.])(\d+)(거래)?일"
_DATES = re.compile(f"{_ISO}|{_MD}|{_BARE}")
# 'N일' 뒤가 기간·단위 낱말이면 날짜가 아니다.
# ① 다른 말과 헷갈리지 않는 낱말은 뒤 글자를 따지지 않는다. ② 나머지는 낱말마다 실제로 기간을 뜻하는 꼴(글 끝·한글 아닌 글자·맞는 조사·'이다' 꼴)만 적는다.
#    목록에 없는 꼴은 날짜로 본다('내렸어요'·'물가'·'안도'·'선도'·'만도'처럼 첫 글자만 같은 다른 말).
_END = r"(?![가-힣])"                                                       # 낱말이 여기서 끝남
_MORE = rf"(?:는|은|도|만|의|야){_END}|{_END}"                              # '에는'·'까지도'처럼 조사 뒤에 붙는 조사
_IS = r"(?:이다|이에요|이예요|예요|이었|였|이고|이며|이라|이던|이네|이죠|이지|이면|이니|이어|이란|이군|입니|인데|인지)"      # '이다' 꼴의 앞부분
_CLEAR = r"째|연속|동안|이동\s*평균|이동선|평균|짜리|씩(?!씩)|안팎|간격|내외(?:로|의|예요)"
_BY_WORD = (
    rf"(?:이상|이하|이동)(?:{_END}|(?:이|가|은|는|을|를|의|도|인|이자){_END}|(?:에서|에|으로|로|과|와|보다|까지|부터|만|이나|나)(?:{_MORE})|씩|{_IS})",
    rf"만(?:{_END}|(?:의|인|임|이자){_END}|이\s+아니|에(?:서야|{_MORE})|{_IS})",
    rf"물(?:{_END}|(?:이|은|을|의|도|인){_END}|(?:에서|에|로|과|보다|까지|부터|만|이나)(?:{_MORE})|{_IS})",
    rf"선(?:{_END}|(?:이|은|의|마저|조차){_END}|을{_END}(?!\s+(?:그|긋|보))|(?:에서|에|으로|과|보다|까지|부터|만|이나)(?:{_MORE})|{_IS})",      # '선을 그었다'·'선을 보였다'는 다른 말
    rf"내(?:{_END}|(?:는|의){_END}|(?:에서|에|로)(?:{_MORE})|{_IS})",
    rf"안(?:{_END}|의{_END}|(?:에서|에|으로)(?:{_MORE})|{_IS})",
    rf"치(?:{_END}|(?:가|의|도|라|인){_END}|[는를]{_END}(?!\s*(?:예정|시험|수능|\S*(?:선거|총선|대선|경선)))|(?:에|로|와|보다|까지|부터|만|이나|나)(?:{_MORE})|씩|{_IS})",      # '치를 선거'는 치르다
    rf"간(?:{_END}|(?:의|은){_END}|(?:에|보다|만|이나)(?:{_MORE})|씩|{_IS})",
)
# 'N일'에 붙여 썼을 때만 기간인 꼴: '20일선도 무너졌다'(이동평균선+도)·'20일선돌파'·'20일간이 고비'. 띄어 쓴 '선도 업종'·'간이 심사'는 다른 말
_JOINED = rf"선도{_END}(?!\s*(?:업종|기업|산업|종목|기술|업체|주자|그룹|국))|선(?:위|아래|밑|부근|근처|돌파|이탈|지지)|간(?:이|을|과|도){_END}"
_NOT_A_DAY_AFTER = re.compile(rf"^(?:\s*(?:{_CLEAR}|{'|'.join(_BY_WORD)})|{_JOINED})")
_NOT_A_DAY_AFTER_SAE = re.compile(r"^\s*새(?:에서|에는|에도|에|의|는|은|도|를|을)?(?![가-힣])")   # '새로 나온'의 새로는 기간이 아니다


def _closest_year(month: int, dom: int, day: date) -> date | None:
    best = None
    for y in (day.year - 1, day.year, day.year + 1):
        try:
            c = date(y, month, dom)
        except ValueError:
            continue
        if best is None or (abs((c - day).days), c) < (abs((best - day).days), best):
            best = c
    return best


def _closest_month(dom: int, day: date) -> date | None:
    best = None
    for k in (-1, 0, 1):
        y, m = divmod(day.year * 12 + day.month - 1 + k, 12)
        try:
            c = date(y, m + 1, dom)
        except ValueError:
            continue
        if best is None or (abs((c - day).days), c) < (abs((best - day).days), best):
            best = c
    return best


def later_day(text: Any, day: Any, today: Any) -> bool:
    """글에 'day 다음 날부터 today(글 쓰는 날)까지'의 날짜가 적혀 있나. 아는 모양은 'YYYY-MM-DD'·'M월 D일'·달 없는 'N일' 셋뿐.
    연도가 없으면 day와 가장 가까운 해로, 달도 없으면 day와 가장 가까운 달로 읽는다(없는 날짜는 건너뜀).
    달 없는 'N일'은 뒤가 째·간·연속 같은 말이거나 앞이 '최근'이거나 13거래일처럼 이어지면 날짜로 보지 않는다. today보다 뒤는 앞으로의 일정이라 걸지 않는다.
    text가 글자가 아니거나 day·today를 못 읽으면 True(모름을 '맞음'으로 치지 않는다)."""
    d0, d1 = kst_day(day), kst_day(today)
    if not isinstance(text, str) or d0 is None or d1 is None:
        return True
    for m in _DATES.finditer(text):
        try:
            if m.group(1) and m.group(2):
                c = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            elif m.group(4):
                c = _closest_year(int(m.group(4)), int(m.group(5)), d0)
            else:
                rest = text[m.end():]
                if m.group(7) or len(m.group(6)) > 2 or _NOT_A_DAY_AFTER.match(rest) or _NOT_A_DAY_AFTER_SAE.match(rest) or text[:m.start()].rstrip().endswith("최근"):
                    continue
                c = _closest_month(int(m.group(6)), d0)
        except ValueError:
            continue
        if c is not None and d0 < c <= d1:
            return True
    return False


# ---------------------------------------------------------------- 뉴스 기간
def kr_news_hours(moved: dict, now: datetime) -> int:
    """한국 다시 쓰기에서 볼 뉴스 기간(시간): 바뀐 지표의 값 날짜 중 가장 이른 날 0시(한국 시각)부터 now까지를 올림해 36~168로 자른다.
    읽지 못하는 날짜는 건너뛰고, 하나도 못 읽으면 36."""
    days = [x for x in (_day(v) for v in moved.values()) if x]
    if not days:
        return KR_NEWS_MIN_HOURS
    now = now if now.tzinfo else now.replace(tzinfo=timezone.utc)
    start = datetime.combine(min(days), time(0), tzinfo=KST)
    return max(KR_NEWS_MIN_HOURS, min(KR_NEWS_MAX_HOURS, math.ceil((now - start).total_seconds() / 3600)))


def input_days(quotes: Any, kr_ids: Any) -> dict[str, str | None]:
    """main 입력의 `days`: us = S&P 500(spx) 값 날짜, kr = kr_ids 지표 값 날짜 중 가장 늦은 날. 값 날짜가 없거나 읽지 못하면 그 칸은 None.
    전체 쓰기와 한국만 다시 쓰기(only: kr)가 같이 쓴다."""
    rows = [q for q in quotes if isinstance(q, dict)] if isinstance(quotes, list) else []
    us = next((ymd(q.get("date")) for q in rows if q.get("id") == "spx"), None)
    kr = max((d for q in rows if q.get("id") in kr_ids and (d := ymd(q.get("date")))), default=None)
    return {"us": us.isoformat() if us else None, "kr": kr.isoformat() if kr else None}


def main_span(base: Any, kr_days: Any, now: Any) -> tuple[int, datetime | None]:
    """main 전체를 쓸 때의 뉴스 기간 (시간, cut). 실행 날(한국)이 기준일+1일 이하면 36시간, 더 늦으면 기준일 0시(한국)부터 now까지를
    올림해 36~168로 자른다. cut = base와 kr_days 중 가장 늦은 날의 다음 날 23:59(한국 시각). base를 못 읽으면 (36, None)."""
    b = kst_day(base)
    if b is None:
        return KR_NEWS_MIN_HOURS, None
    try:
        values = list(kr_days) if kr_days is not None and not isinstance(kr_days, (str, bytes)) else []
    except TypeError:
        values = []
    days = [b] + [x for x in (kst_day(v) for v in values) if x]
    cut = datetime.combine(max(days) + timedelta(days=1), time(23, 59), tzinfo=KST)
    if not isinstance(now, datetime):
        return KR_NEWS_MIN_HOURS, cut
    now = now if now.tzinfo else now.replace(tzinfo=timezone.utc)
    if now.astimezone(KST).date() <= b + timedelta(days=1):
        return KR_NEWS_MIN_HOURS, cut
    start = datetime.combine(b, time(0), tzinfo=KST)
    return max(KR_NEWS_MIN_HOURS, min(KR_NEWS_MAX_HOURS, math.ceil((now - start).total_seconds() / 3600))), cut


# ---------------------------------------------------------------- 지표 이유 검사
_SCREEN = ("화면의", "화면에는", "화면에 나온")


def reason_problem(x: Any, quote: Any, base: Any, articles: Any, today: Any) -> tuple[str | None, list[dict]]:
    """AI가 쓴 지표 이유 하나를 검사한다. 반환: (문제 글 또는 None, 남긴 근거 목록). 문제 글은 고정 글만 쓴다(AI가 쓴 글을 공개 로그에 옮기지 않는다).
    x: AI 출력 객체, quote: 입력 quotes의 그 지표, base: 입력의 기준일 글자, articles: {기사 주소: 기사가 나온 한국 날짜(못 읽으면 None)}, today: 글 쓰는 날."""
    quote = quote if isinstance(quote, dict) else {}
    qd = ymd(quote.get("date"))
    if qd is None:
        return "값 날짜 없음", []
    move = move_of(quote.get("change"))
    if move is None:
        return "하루 변화 없음(새 값 대기)", []
    if not isinstance(x, dict) or x.get("date") != quote["date"]:
        return "다른 날 이유", []
    if x.get("move") != move:
        return "방향이 다른 이유", []
    lo, hi = qd, qd + timedelta(days=1)
    known = articles if isinstance(articles, dict) else {}
    kept: list[dict] = []
    for e in x.get("evidence") if isinstance(x.get("evidence"), list) else []:
        if not isinstance(e, dict):
            continue
        url = e.get("url") if isinstance(e.get("url"), str) and e.get("url") else None
        d = known[url] if url in known else ymd(e.get("date"))
        if d is None or not (lo <= d <= hi if url else d == qd) or later_day(e.get("label"), hi, today):
            continue
        kept.append({**e, "date": d.isoformat()})
    if not kept:
        return "그날 근거 없음", []
    texts = (x.get("line"), x.get("text"))
    if any(later_day(t, qd, today) for t in texts):
        return "값 날짜 뒤의 일을 씀", []
    if any(isinstance(t, str) and any(w in t for w in _SCREEN) for t in texts):
        return "화면 숫자를 설명함", []
    if any(isinstance(t, str) and "오늘" in t for t in texts):    # 글은 다음 날 아침에 읽히므로 값 날짜가 기준일이어도 '오늘'은 틀린 말이다
        return "'오늘'이라고 씀", []
    return None, kept
