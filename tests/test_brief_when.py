"""글의 날짜 판단(quant/brief/when.py)과 지표 이유 검사. 가짜 값만 쓴다(인터넷·DB 없음)."""
import datetime as dt
import math
import re
from pathlib import Path

import pytest

from quant import snapshot as SN
from quant.brief import core as B
from quant.brief import when as W

ROOT = Path(__file__).resolve().parents[1]
IDS = [i for i, _n, _k, _s in SN.QUOTE_DEFS]
BASE = dt.date(2030, 12, 18)
D = lambda n: (BASE + dt.timedelta(days=n)).isoformat()      # noqa: E731 — 기준일 + n일
URL = "https://e.example/a"


def _quote(qid="usdkrw", date=None, change=-2.6):
    return {"id": qid, "date": date or D(0), "change": change}


def _x(date=None, move="down", line="그날 내렸어요", text="그날 환율이 내린 이유를 설명해요", ev=None):
    date = date or D(0)
    return {"line": line, "text": text, "date": date, "move": move,
            "evidence": [{"type": "뉴스", "label": "가짜통신: 합성 기사", "url": URL, "date": date}] if ev is None else ev}


def _arts(day=None):
    return {URL: BASE if day is None else day}


def _problem(x, quote, today=None, articles=None, base=None):
    return W.reason_problem(x, quote, base or D(0), _arts() if articles is None else articles, today or D(5))


# ---------------------------------------------------------------- 표
def test_quote_info_matches_quote_defs():
    assert set(W.QUOTE_INFO) == set(IDS) and len(IDS) == 11
    for qid, info in W.QUOTE_INFO.items():
        assert info["basis"].strip() and info["words"].strip() and re.compile(info["words"], re.I), qid


def test_usdkrw_words_ignore_verb_won():
    assert not W.title_matches("usdkrw", "Fakeco won a contract") and not W.title_matches("usdkrw", "가짜팀 won the game in Seoul")
    assert W.title_matches("usdkrw", "Korean WON slides against the dollar") and W.title_matches("usdkrw", "원/달러 환율 하락")
    assert not W.title_matches("nope", "환율") and not W.title_matches("usdkrw", None)
    for qid, title in {"vix": "VIX jumps", "vkospi": "변동성지수 급등", "copper": "Copper rallies", "dollar": "Dollar index firm", "us10y": "Treasury yield falls",
                       "wti": "Crude oil slips", "korea": "코스피 마감", "kosdaq": "코스닥 마감", "spx": "Nasdaq closes lower", "ndx": "Nasdaq closes lower"}.items():
        assert W.title_matches(qid, title), qid


@pytest.mark.parametrize("change, want", [(1, "up"), (0.01, "up"), (-0.01, "down"), (0, "flat"), (0.0, "flat"), (-0.0, "flat"), (1e308, "up"), (-1e308, "down"),
                                          (None, None), (math.nan, None), (math.inf, None), (-math.inf, None), ("1.2", None), (True, None), (False, None), ([1], None)])
def test_move_of_cases(change, want):
    assert W.move_of(change) == want


def test_kst_day_cases():
    assert W.kst_day("2030-12-18T15:30:00+00:00") == dt.date(2030, 12, 19)       # UTC 15:30 = 한국 다음 날 0:30
    assert W.kst_day("2030-12-18T15:30:00Z") == dt.date(2030, 12, 19) and W.kst_day("2030-12-18 14:59:00+00:00") == BASE
    assert W.kst_day("2030-12-18T15:30:00") == dt.date(2030, 12, 19)              # 시간대가 없으면 UTC
    assert W.kst_day(dt.datetime(2030, 12, 18, 15, 30, tzinfo=dt.timezone.utc)) == dt.date(2030, 12, 19)
    assert W.kst_day(dt.datetime(2030, 12, 18, 15, 30)) == dt.date(2030, 12, 19)
    assert W.kst_day("2030-12-18") == BASE and W.kst_day("2030-12-31") == dt.date(2030, 12, 31)
    for bad in (None, "", " ", "2030-13-45", "글자", 5, True, "2030-12-1", ["2030-12-18"], {}):
        assert W.kst_day(bad) is None
    assert W.window("2030-12-18") == (BASE, dt.date(2030, 12, 19)) and W.window("깨짐") is None and W.window(None) is None


@pytest.mark.parametrize("text, want", [
    ("22일 종가", True), ("12월 22일", True), ("2030-12-22", True), ("12월22일", True), ("12월 22 일", True),
    ("18일", False), ("17일", False), ("1~18일", False), ("5일 연속", False), ("13거래일째", False), ("최근 20일", False), ("20일 이동평균", False),
    ("3일째", False), ("10일간", False), ("1월 27일 회의", False),                                    # 앞으로의 일정은 걸지 않는다
    ("19일 새벽 가짜통신", True), ("22일 안", False), ("22일치", False), ("22일물 금리", False), ("20일선", False), ("22일 이상", False),
    ("20일만에", False), ("최근20일", False), ("120일", False), ("2.5일", False), ("1일 평균", False),
    ("2월 30일", False), ("0일", False), ("32일", False), ("2030-13-45", False),                        # 없는 날짜는 건너뜀
    ("", False), ("   ", False), ("날짜 없는 글", False),
    ("17일에는 올랐고 22일에는 내렸다", True), ("5일 연속 올랐지만 22일 종가는", True), ("2031-01-02", False),
    # 제외 글자로 시작할 뿐인 다른 낱말은 날짜다
    ("22일 내렸어요", True), ("22일 내린 뒤", True), ("22일내렸다", True), ("22일 물가 발표 뒤", True), ("22일 선물 가격", True),
    ("22일 안전자산 선호", True), ("22일 안정", True), ("22일 만기", True), ("22일 새로 나온", True), ("22일 치솟았다", True), ("22일 간밤", True),
    ("22일 하락했어요", True), ("22일 이동했다", True), ("22일 평균 단가", False),
    # 기간·단위 낱말(뒤가 끝·공백·문장부호·조사)은 날짜가 아니다
    ("22일 내", False), ("22일 내에", False), ("22일 안에", False), ("22일 만에", False), ("22일 내는", False), ("22일 안,", False), ("22일 동안.", False),
    ("5일 연속으로", False), ("20일 새", False), ("20일 이동평균선", False), ("22일물", False), ("22일 간", False),
])
def test_later_day_cases(text, want):
    assert W.later_day(text, "2030-12-18", "2030-12-23") is want


@pytest.mark.parametrize("word", ["내렸어요", "내린 뒤", "물가 발표", "선물 가격", "안전자산 선호", "만기", "치솟았다", "간밤", "새로 나온", "안정"])
def test_later_day_words_after_a_day_number(word):
    # 같은 낱말이 앞에 와도 뒤에 와도(순서 두 방향) 날짜는 걸린다. 기간 낱말만 있는 글은 걸리지 않는다
    assert W.later_day(f"22일 {word}", "2030-12-18", "2030-12-23") is True
    assert W.later_day(f"{word} 22일 종가", "2030-12-18", "2030-12-23") is True
    assert W.later_day("22일 내에 20일 안에 5일 연속", "2030-12-18", "2030-12-23") is False
    assert W.later_day(f"22일 내에서 {word}", "2030-12-18", "2030-12-23") is False      # 앞 낱말이 기간이면 뒤 낱말은 날짜가 아니다(날짜는 22일 하나뿐)


def test_value_day_text_with_period_lookalike_words_is_dropped():
    inp = {"date": "2030-12-22", "writtenOn": "2030-12-23", "quotes": [{"id": "usdkrw", "date": "2030-12-18", "change": -2.6}], "news": []}
    ev = [{"type": "뉴스", "label": "가짜통신: 합성 기사", "url": URL, "date": "2030-12-18"}]
    mk = lambda line, text, ev=ev: {"usdkrw": {"line": line, "text": text, "date": "2030-12-18", "move": "down", "evidence": ev}}      # noqa: E731
    for text in ("환율은 22일 내렸어요", "환율은 22일 내린 뒤 쉬었어요", "22일 물가 발표 뒤 내렸어요", "22일 안전자산 선호가 커졌어요"):
        skipped: list = []
        assert B._quote_why(mk("그날 내렸어요", text), inp, skipped) == {} and skipped == ["usdkrw: 값 날짜 뒤의 일을 씀"], text
        assert B._quote_why(mk(text, "그날 내렸어요"), inp, []) == {}                             # line에 있어도 버린다
    assert set(B._quote_why(mk("그날 내렸어요", "그날 환율이 20일 이동평균 아래로 내렸어요"), inp, [])) == {"usdkrw"}
    # 근거 label에 값 날짜+1 뒤(D+2)의 날짜가 있으면 그 근거만 빠진다
    two = [*ev, {"type": "뉴스", "label": "가짜통신: 20일 내렸다는 기사", "url": URL + "2", "date": "2030-12-19"}]
    got = B._quote_why(mk("그날 내렸어요", "그날 환율이 내렸어요", two), inp, [])
    assert [e["url"] for e in got["usdkrw"]["evidence"]] == [URL]


# 아래 수는 모두 day 다음 날~today 사이(19~23)라, 기간 낱말 규칙이 없으면 날짜로 걸린다
@pytest.mark.parametrize("text", [
    "20일째예요", "20일째다", "20일째였어요", "20일째이고", "20일째", "20일째를 맞았다", "20일 연속이에요", "20일 연속이다", "20일 연속으로", "20일 연속 내렸다",
    "20일 만", "20일 만이에요", "20일 만이다", "20일 만에", "20일 만에는", "20일 만에야", "20일 만의 하락", "20일 만이었어요", "20일 만이며", "20일 만입니다", "20일 만인 셈",
    "20일선", "20일선이", "20일선은", "20일선을 밑돌았다", "20일선까지", "20일선보다", "20일선과", "20일선에서", "20일선으로", "20일선이나", "20일선이에요", "20일선마저",
    "20일선도 무너졌다", "20일선 아래", "20일 선까지", "20일선과의 거리", "20일선돌파", "20일선아래로", "20일간보다",
    "20일 이동평균이", "20일 이동평균보다", "20일 이동평균선이", "20일 이동평균이 있는 자리까지", "20일 이동 평균보다", "20일 이동평균선까지", "20일 이동선", "20일 이동",
    "20일 평균보다", "20일 평균이", "20일 평균치", "20일 평균가격",
    "20일간", "20일간이나", "20일간의", "20일간이에요", "20일간이 고비", "20일간은", "20일간 이어진", "20일 간격으로",
    "20일 동안이나", "20일 동안이에요", "20일 동안의", "20일 동안만", "20일치가", "20일치를", "20일치예요", "20일치보다", "20일치와", "20일치의", "20일 치", "20일치씩",
    "20일물이", "20일물은", "20일물과", "20일물보다", "20일물이에요", "20일물까지", "20일짜리가", "20일짜리예요", "20일짜리와",
    "20일 안에", "20일 안에는", "20일 안에서", "20일 안으로", "20일 안이에요", "20일 안팎", "20일 내", "20일 내에", "20일 내에서", "20일 내로", "20일 내예요", "20일 내외로",
    "20일 이상이에요", "20일 이상이", "20일 이상이나", "20일 이하예요", "20일 이하로", "20일 이하가", "20일씩", "20일씩이나", "20일 새에", "20일 만.", "20일 만)",
])
def test_later_day_period_words_with_endings(text):
    assert W.later_day(text, "2030-12-18", "2030-12-23") is False
    assert W.later_day(text.replace("20일", "22일", 1), "2030-12-18", "2030-12-23") is False


@pytest.mark.parametrize("text", [
    "22일 안도 랠리", "22일 안도 랠리로 올랐어요", "22일 안도 심리", "22일 안도 매수", "22일 안도감", "22일 안보 우려", "22일 안을 내놨다", "22일 안건", "22일 안전", "22일 안정세",
    "22일 선도 업종이 내렸어요", "22일선도 업종", "22일 선도주", "22일 선을 그었다", "22일 선을 보인 상품", "22일 선거", "22일 선임", "22일 선언", "22일 선반영", "22일 선의의 경쟁",
    "22일 만도 주가", "22일 만료", "22일 만일 내리면", "22일 만나", "22일 만장일치", "22일 만기가", "22일만은 올랐다",
    "22일 내가", "22일 내년 전망", "22일 내일", "22일 내부", "22일 내수", "22일 내놓은", "22일 내다봤다", "22일 내다 팔았다", "22일 내림세",
    "22일 물량", "22일 물의를 빚은", "22일 물러났다", "22일 물류",
    "22일 치를 선거", "22일 치를 예정", "22일 치는 시험", "22일 치열한", "22일 치고 올라", "22일 치료제",
    "22일 간이 심사", "22일 간담회", "22일 간부 회의", "22일 간신히", "22일 간접", "22일 간만에 올랐다",
    "22일 이동통신", "22일 이동했다", "22일 이상기후", "22일 이하늘", "22일 씩씩하게", "22일 새로운", "22일 새해", "22일이에요", "22일까지", "22일보다", "22일",
])
def test_later_day_words_that_only_look_like_periods(text):
    assert W.later_day(text, "2030-12-18", "2030-12-23") is True


def test_later_day_period_and_date_in_both_orders():
    period, day = "20일 만이에요", "22일 안도 랠리"
    late = lambda text: W.later_day(text, "2030-12-18", "2030-12-23")      # noqa: E731
    assert late(f"{period}. {day}") is True and late(f"{day}. {period}") is True
    assert late(f"{period}. 20일선이 21일 이동평균보다 낮고 19일째예요") is False
    assert late(f"{period}. 20일선이 21일 이동평균보다 낮고 19일째예요. {day}") is True


def test_later_day_on_the_usual_next_day_run():
    late = lambda text: W.later_day(text, "2030-12-04", "2030-12-05")      # noqa: E731
    assert not any(late(t) for t in ("5일 만이에요", "5일 이동평균보다", "5일째예요", "5일선까지", "5일 연속이다"))
    assert all(late(t) for t in ("5일 안도 랠리", "5일 선도 업종", "5일 만도 주가", "5일 내렸어요"))


def test_value_day_reason_with_period_or_relief_rally():
    inp = {"date": "2030-12-22", "writtenOn": "2030-12-23", "quotes": [{"id": "usdkrw", "date": "2030-12-18", "change": -2.6}], "news": []}
    ev = [{"type": "뉴스", "label": "가짜통신: 20일 만에 내린 환율", "url": URL, "date": "2030-12-18"}]
    mk = lambda line, text, ev=ev: {"usdkrw": {"line": line, "text": text, "date": "2030-12-18", "move": "down", "evidence": ev}}      # noqa: E731
    for text in ("환율이 내린 것은 20일 만이에요", "환율이 20일 이동평균이 있는 자리까지 내렸어요", "환율이 20일선도 밑돌았어요"):
        for out in (mk(text, "그날 내렸어요"), mk("그날 내렸어요", text)):
            skipped: list = []
            assert set(B._quote_why(out, inp, skipped)) == {"usdkrw"} and skipped == [], text
    for text in ("환율은 22일 안도 랠리에 내렸어요", "22일 선도 업종이 올라 내렸어요", "22일 만도 주가가 올랐어요"):
        for out in (mk(text, "그날 내렸어요"), mk("그날 내렸어요", text)):
            skipped = []
            assert B._quote_why(out, inp, skipped) == {} and skipped == ["usdkrw: 값 날짜 뒤의 일을 씀"], text
    two = [*ev, {"type": "뉴스", "label": "가짜통신: 22일 안도 랠리", "url": URL + "2", "date": "2030-12-19"}]
    assert [e["url"] for e in B._quote_why(mk("그날 내렸어요", "그날 환율이 내렸어요", two), inp, [])["usdkrw"]["evidence"]] == [URL]


def test_later_day_across_months_and_unknowns():
    assert W.later_day("2일", "2030-12-31", "2031-01-03") is True and W.later_day("30일", "2030-12-31", "2031-01-03") is False
    assert W.later_day("1월 2일", "2030-12-31", "2031-01-03") is True and W.later_day("12월 30일", "2030-12-31", "2031-01-03") is False
    assert W.later_day("2월 29일", "2031-02-27", "2031-03-05") is False                               # 윤일이 없는 해
    assert W.later_day("2030-12-23", "2030-12-18", "2030-12-23") is True and W.later_day("2030-12-24", "2030-12-18", "2030-12-23") is False
    assert W.later_day(None, "2030-12-18", "2030-12-23") is True and W.later_day(5, "2030-12-18", "2030-12-23") is True
    assert W.later_day("22일", None, "2030-12-23") is True and W.later_day("22일", "2030-12-18", "깨짐") is True and W.later_day("", "x", "y") is True
    assert W.later_day("22일", BASE, dt.date(2030, 12, 23)) is True                                    # 날짜 객체도 받는다


def test_main_span_cases():
    utc = dt.timezone.utc
    kst = lambda d, h, m=0: dt.datetime(*map(int, d.split("-")), h, m, tzinfo=W.KST)      # noqa: E731
    h, cut = W.main_span("2030-12-18", [], kst("2030-12-19", 22))                           # 기준일 다음 날 밤
    assert h == 36 and cut == kst("2030-12-19", 23, 59)
    assert W.main_span("2030-12-18", [], kst("2030-12-19", 23, 59))[0] == 36 and W.main_span("2030-12-18", [], kst("2030-12-18", 3))[0] == 36
    assert W.main_span("2030-12-18", [], kst("2030-12-20", 1))[0] == 49                      # 기준일+2일 새벽 1시 = 기준일 0시부터 49시간
    assert W.main_span("2030-12-18", [], kst("2030-12-20", 0, 1))[0] == 49 and W.main_span("2030-12-18", [], kst("2030-12-20", 0, 0))[0] == 48
    assert W.main_span("2030-12-18", [], kst("2030-12-21", 9))[0] == 81                      # 사흘 뒤
    assert W.main_span("2030-12-18", [], kst("2031-03-01", 9))[0] == 168                     # 168을 넘지 않는다
    assert W.main_span("2030-12-18", [], dt.datetime(2030, 12, 20, 0, 30, tzinfo=utc))[0] == 58      # UTC 0:30 = 한국 9:30 → 57.5시간 올림
    assert W.main_span("2030-12-18", [], dt.datetime(2030, 12, 19, 15, 30))[0] == 49                     # 시간대가 없으면 UTC(= 한국 12-20 0:30)
    assert W.main_span("2030-12-18", ["2030-12-20"], kst("2030-12-19", 22))[1] == kst("2030-12-21", 23, 59)      # 한국 값 날짜가 더 늦으면 그다음 날
    assert W.main_span("2030-12-18", ["2030-12-10", "깨짐", None], kst("2030-12-19", 22))[1] == kst("2030-12-19", 23, 59)
    for base in (None, "", "깨짐", 5):
        assert W.main_span(base, ["2030-12-20"], kst("2030-12-25", 9)) == (36, None)
    assert W.main_span("2030-12-18", None, None) == (36, kst("2030-12-19", 23, 59)) and W.main_span("2030-12-18", 5, "x")[0] == 36


# ---------------------------------------------------------------- 지표 이유 검사 하나
def test_reason_problem_accepts_a_good_reason_and_adds_dates():
    p, kept = _problem(_x(), _quote())
    assert p is None and kept == [{"type": "뉴스", "label": "가짜통신: 합성 기사", "url": URL, "date": D(0)}]


@pytest.mark.parametrize("name, x, quote, want", [
    ("값 날짜 없음", _x(), {"id": "usdkrw", "change": -1.0}, "값 날짜 없음"),
    ("틀린 값 날짜", _x(), _quote(date="2030-12"), "값 날짜 없음"),
    ("새 값 대기", _x(), _quote(change=None), "하루 변화 없음(새 값 대기)"),
    ("다른 날 이유", _x(date=D(-1)), _quote(), "다른 날 이유"),
    ("방향이 다른 이유", _x(move="up"), _quote(), "방향이 다른 이유"),
])
def test_reason_problem_fixed_problem_texts(name, x, quote, want):
    assert _problem(x, quote)[0] == want and _problem(x, quote)[1] == []


# ---------------------------------------------------------------- 지표 11개 × 값 날짜 4가지
def _inp(qid, offset, **kw):
    """기준일 D(0), 값 날짜 D(offset), 글 쓴 날 D(5)."""
    vd = D(offset)
    return {"date": D(0), "writtenOn": D(5), "quotes": [{"id": qid, "date": vd, "change": -2.6}], "news": [], **kw}


def _out(qid, offset, **over):
    vd = D(offset)
    x = {"line": "그날 내려서 이유를 적었어요", "text": f"{qid} 값이 그날 내린 이유를 설명해요", "date": vd, "move": "down",
         "evidence": [{"type": "뉴스", "label": "가짜통신: 합성 기사", "url": URL, "date": vd}]}
    return {qid: {**x, **over}}


@pytest.mark.parametrize("qid", IDS)
@pytest.mark.parametrize("offset", [0, -1, -4, 1])
def test_all_quotes_four_offsets(qid, offset):
    vd = D(offset)
    day_of_article = vd                                                    # 기사는 값 날짜에 나왔다
    inp = {**_inp(qid, offset), "news": [{"id": "c", "articles": [{"url": URL, "at": f"{day_of_article}T03:00:00+09:00", "name": "가짜통신"}]}]}
    ok =B._quote_why(_out(qid, offset), inp, [])
    assert list(ok) == [qid] and ok[qid]["evidence"][0]["date"] == vd and ok[qid]["evidence"][0]["url"] == URL
    bad = {
        "date": _out(qid, offset, date=D(offset - 1)),                              # 다른 날 이유
        "move": _out(qid, offset, move="up"),                                       # 반대 방향
        "window": _out(qid, offset, evidence=[{"type": "뉴스", "label": "합성", "url": "https://e.example/far", "date": D(offset + 2)}]),       # 근거 기사가 창 밖
        "later": _out(qid, offset, text=f"{qid} 값이 내렸고 {(BASE + dt.timedelta(days=offset + 2)).day}일 종가는 더 내렸어요"),     # 값 날짜 뒤의 날짜
    }
    for name, out in bad.items():
        skipped: list = []
        both = {**out, **{"other": _out("other", offset)["other"]}}
        got = B._quote_why(both, {**inp, "quotes": [*inp["quotes"], {"id": "other", "date": D(offset), "change": -1.0}]}, skipped)
        assert qid not in got and len(skipped) == 1 and skipped[0].startswith(f"{qid}: "), (name, skipped)
        assert "other" in got                                                       # 다른 지표는 저장된다


def test_real_screens_are_dropped():
    # 화면 ① 값은 18일 −2.6원인데 글이 '22일 종가는 6.9원 올랐다'(AI가 date·move를 값에 맞게 적어도 글의 22일 때문에 버려짐)
    inp = {"date": "2030-12-22", "writtenOn": "2030-12-23", "quotes": [{"id": "usdkrw", "date": "2030-12-18", "change": -2.6},
                                                                       {"id": "korea", "date": "2030-12-22", "change": -2.2}], "news": []}
    ev = lambda d: [{"type": "뉴스", "label": "가짜통신: 합성 기사", "url": URL, "date": d}]      # noqa: E731
    out = {"usdkrw": {"line": "달러 강세로 올랐어요", "text": "22일 종가는 6.9원 올랐어요", "date": "2030-12-18", "move": "down", "evidence": ev("2030-12-18")},
           # 화면 ② 값은 22일에 내렸는데 '화면의 숫자는 21일 종가예요'
           "korea": {"line": "외국인이 팔았어요", "text": "화면의 숫자는 21일 종가예요. 외국인이 사서 올랐어요", "date": "2030-12-22", "move": "down", "evidence": ev("2030-12-22")}}
    skipped: list = []
    assert B._quote_why(out, inp, skipped) == {} and skipped == ["usdkrw: 값 날짜 뒤의 일을 씀", "korea: 화면 숫자를 설명함"]
    fixed = {k: {**v, "text": "그날 외국인이 팔았어요"} for k, v in out.items()}
    assert set(B._quote_why(fixed, inp, [])) == {"usdkrw", "korea"}                      # 글만 고치면 저장된다


def test_after_base_korean_quote_today_word():
    inp = {"date": "2030-12-18", "writtenOn": "2030-12-20", "quotes": [{"id": "korea", "date": "2030-12-19", "change": 1.0}], "news": []}
    ev = [{"type": "뉴스", "label": "가짜통신: 합성 기사", "url": URL, "date": "2030-12-19"}]
    mk = lambda text, line="오른 이유": {"korea": {"line": line, "text": text, "date": "2030-12-19", "move": "up", "evidence": ev}}      # noqa: E731
    skipped: list = []
    assert B._quote_why(mk("오늘 외국인이 샀어요"), inp, skipped) == {} and skipped == ["korea: '오늘'이라고 씀"]
    assert B._quote_why(mk("외국인이 샀어요", line="오늘 오른 이유"), inp, []) == {}                 # line에 있어도 버려진다
    assert set(B._quote_why(mk("12월 19일 외국인이 샀어요"), inp, [])) == {"korea"}              # 'M월 D일'로 쓰면 남는다
    same = {**inp, "quotes": [{"id": "korea", "date": "2030-12-18", "change": 1.0}]}             # 기준일과 같아도 글은 다음 날 아침에 읽히므로 버려진다
    out = {"korea": {**mk("오늘 외국인이 샀어요")["korea"], "date": "2030-12-18", "evidence": [{**ev[0], "date": "2030-12-18"}]}}
    assert B._quote_why(out, same, []) == {}


def test_today_word_is_rejected_even_on_the_base_day():
    inp = {"date": "2030-12-18", "writtenOn": "2030-12-19", "quotes": [{"id": "korea", "date": "2030-12-18", "change": 1.0}], "news": []}
    ev = [{"type": "뉴스", "label": "가짜통신: 합성 기사", "url": URL, "date": "2030-12-18"}]
    mk = lambda text, line="오른 이유": {"korea": {"line": line, "text": text, "date": "2030-12-18", "move": "up", "evidence": ev}}      # noqa: E731
    for out in (mk("오늘 외국인이 샀어요"), mk("외국인이 샀어요", line="오늘 오른 이유")):
        skipped: list = []
        assert B._quote_why(out, inp, skipped) == {} and skipped == ["korea: '오늘'이라고 씀"]
    assert set(B._quote_why(mk("12월 18일 외국인이 샀어요"), inp, [])) == {"korea"}
    assert set(B._quote_why(mk("어제 간밤 외국인이 샀어요"), inp, [])) == {"korea"}              # 다른 낱말(어제·간밤)은 검사하지 않는다


def test_basis_of_ecb_only_for_usdkrw_with_ecb_source():
    from quant.brief import when as W
    ecb = W.basis_of({"id": "usdkrw", "source": "ecb"})
    assert ecb.startswith("유럽중앙은행 기준환율로 계산한 원/달러") and "서울 외환시장 오후 3시 30분 종가" in ecb
    plain = W.QUOTE_INFO["usdkrw"]["basis"]
    for q in ({"id": "usdkrw"}, {"id": "usdkrw", "source": "fred"}, {"id": "usdkrw", "source": 5}, {"id": "usdkrw", "source": []},
              {"id": "usdkrw", "source": None}, {"id": "usdkrw", "source": "ECB"}):
        assert W.basis_of(q) == plain, q
    assert W.basis_of({"id": "spx", "source": "ecb"}) == W.QUOTE_INFO["spx"]["basis"]
    assert W.basis_of({"id": "nope", "source": "ecb"}) is None and W.basis_of(None) is None
    from quant.brief.run import _with_basis
    got = _with_basis([{"id": "usdkrw", "source": "ecb", "date": "2030-12-18"}, {"id": "usdkrw", "source": "fred"}, {"id": "spx", "source": "ecb"}, 5])
    assert got[0]["basis"] == ecb and got[1]["basis"] == plain and got[2]["basis"] == W.QUOTE_INFO["spx"]["basis"] and got[3] == 5


def test_evidence_label_dates():
    # 미국 지표 값 날짜 D, 한국 기사는 D+1에 나왔고 label이 'D+1일 새벽 가짜통신: …'
    inp = {**_inp("spx", 0), "writtenOn": D(4), "news": [{"id": "c", "articles": [{"url": URL, "at": f"{D(1)}T05:00:00+09:00"}]}],
           "quotes": [{"id": "spx", "date": D(0), "change": -1.0}]}
    day1, day2 = (BASE + dt.timedelta(days=1)).day, (BASE + dt.timedelta(days=2)).day
    ev = lambda label, url=URL: {"type": "뉴스", "label": label, "url": url, "date": D(1)}      # noqa: E731
    out = lambda *evs: {"spx": {"line": "내렸어요", "text": "그날 미국 증시가 내렸어요", "date": D(0), "move": "down", "evidence": list(evs)}}      # noqa: E731
    got = B._quote_why(out(ev(f"{day1}일 새벽 가짜통신: 미국 증시 하락")), inp, [])
    assert list(got) == ["spx"] and got["spx"]["evidence"][0]["date"] == D(1)
    got = B._quote_why(out(ev(f"{day1}일 새벽 가짜통신: 하락"), ev(f"{day2}일 새벽 가짜통신: 추가 하락", "https://e.example/b")), inp, [])
    assert len(got["spx"]["evidence"]) == 1 and got["spx"]["evidence"][0]["label"].startswith(f"{day1}일")   # D+2 날짜 label은 그 근거만 빠진다
    # AI가 쓴 주소 근거(입력에 없는 기사)도 날짜가 창 안이면 남는다
    assert list(B._quote_why(out(ev("가짜통신: 웹 검색 기사", "https://e.example/web")), inp, [])) == ["spx"]
    skipped: list = []
    assert B._quote_why(out(ev(f"{day2}일 새벽 가짜통신: 추가 하락")), inp, skipped) == {} and skipped == ["spx: 그날 근거 없음"]


def test_evidence_dates_from_input_articles():
    inp = {**_inp("vix", 0), "news": [{"id": "c", "articles": [{"url": URL, "at": f"{D(3)}T10:00:00+09:00"},                    # 실제 기사는 창 밖(D+3)
                                                              {"url": "https://e.example/in", "at": f"{D(0)}T10:00:00+09:00"},
                                                              {"url": "https://e.example/bad", "at": "읽을 수 없음"}]}]}
    lie = {"type": "뉴스", "label": "가짜통신: 합성", "url": URL, "date": D(0)}                                                  # AI는 창 안이라고 적었다
    good = {"type": "뉴스", "label": "가짜통신: 합성 둘", "url": "https://e.example/in", "date": D(3)}                              # AI가 틀린 날짜를 적어도 입력 날짜가 우선
    unreadable = {"type": "뉴스", "label": "가짜통신: 합성 셋", "url": "https://e.example/bad", "date": D(0)}                     # at을 못 읽으면 AI date가 맞아도 버림
    price = {"type": "가격", "label": "VIX 종가", "url": None, "date": D(0)}
    old_price = {"type": "가격", "label": "VIX 어제 종가", "url": None, "date": D(-1)}
    out = lambda *evs: {"vix": {"line": "내렸어요", "text": "그날 VIX가 내렸어요", "date": D(0), "move": "down", "evidence": list(evs)}}      # noqa: E731
    got = B._quote_why(out(lie, good, unreadable, price, old_price), inp, [])
    assert [e["label"] for e in got["vix"]["evidence"]] == ["가짜통신: 합성 둘", "VIX 종가"]               # 근거 하나씩 판단, 이유는 남는다
    assert B._quote_why(out(lie), inp, []) == {} and B._quote_why(out(unreadable), inp, []) == {} and B._quote_why(out(old_price), inp, []) == {}
    assert B._articles({"news": [{"articles": [{"url": URL, "at": "깨짐"}, {"url": URL, "at": D(0)}]}]}) == {URL: BASE}      # 같은 주소는 읽히는 날짜를 쓴다


def test_unknown_cases_drop_only_that_quote():
    inp = {"date": D(0), "writtenOn": D(5), "news": [], "quotes": [
        {"id": "spx", "date": D(0), "change": 1.0}, {"id": "ndx", "change": 1.0}, {"id": "korea", "date": "깨짐", "change": 1.0},
        {"id": "vix", "date": D(0), "change": None}, {"id": "vkospi", "date": D(0), "change": math.nan}, {"id": "copper", "date": D(0), "change": "1.2"},
        {"id": "dollar", "date": D(0), "change": True}, {"id": "wti", "date": D(0), "change": 1.0}, {"id": "us10y", "date": D(0), "change": 1.0},
        {"id": "kosdaq", "date": D(0), "change": 1.0}, {"id": "usdkrw", "date": D(0), "change": 1.0}, "객체 아님", None, 5]}
    ev = [{"type": "뉴스", "label": "가짜통신: 합성", "url": "https://e.example/new", "date": D(0)}]
    ok = {"line": "올랐어요", "text": "그날 올랐어요", "date": D(0), "move": "up", "evidence": ev}
    out = {"spx": ok, "ndx": ok, "korea": ok, "vix": ok, "vkospi": ok, "copper": ok, "dollar": ok,
           "wti": {k: v for k, v in ok.items() if k != "date"}, "us10y": {k: v for k, v in ok.items() if k != "move"},
           "kosdaq": {**ok, "evidence": [{**ev[0], "date": None}]}, "usdkrw": {**ok, "evidence": [{k: v for k, v in ev[0].items() if k != "date"}]}}
    skipped: list = []
    assert list(B._quote_why(out, inp, skipped)) == ["spx"] and len(skipped) == 10                 # 예외 없이 그 지표만 빠진다
    assert B._quote_why({"spx": ok}, {**inp, "quotes": ["객체 아님"]}, []) == {} and B._quote_why({"spx": ok}, {"quotes": None}, []) == {}
    assert list(B._quote_why({"spx": ok}, {k: v for k, v in inp.items() if k != "writtenOn"}, [])) == ["spx"]       # writtenOn이 없으면 기준일+1
    assert B._quote_why({"spx": ok}, {k: v for k, v in inp.items() if k not in ("writtenOn", "date")}, []) == {}   # 기준일도 모르면 통과시키지 않는다
    for x in (None, "글자", [], 5):
        assert W.reason_problem(x, _quote(), D(0), {}, D(5))[0] == "다른 날 이유"
    assert W.reason_problem(ok, None, D(0), {}, D(5))[0] == "값 날짜 없음" and W.reason_problem(ok, "글자", D(0), None, D(5))[0] == "값 날짜 없음"
    junk = {**ok, "evidence": ["글자", None, {"label": 5, "url": "https://e.example/new", "date": D(0)}]}
    assert W.reason_problem(junk, _quote(change=1.0, date=D(0)), D(0), None, D(5)) == ("그날 근거 없음", [])


def test_merge_default_generated_at_is_kst():
    p = B.merge({}, {"main": {"today": {}, "market": {}, "news": []}})
    at = dt.datetime.fromisoformat(p["ai"]["generatedAt"])
    assert p["ai"]["generatedAt"].endswith("+09:00") and abs((dt.datetime.now(dt.timezone.utc) - at).total_seconds()) < 60


def test_merge_rewrite_parts_leave_everything_else():
    before = {"date": D(0), "today": {"what": "a"}, "market": {"us": "u", "kr": "k"}, "news": [1], "why": {"US:FAKEA": {}}, "generatedAt": "t",
              "quoteWhy": {"vix": {"line": "옛"}, "spx": {"line": "그대로"}}, "quoteDates": {"vix": D(-1), "spx": D(0)}}
    res = {"quoteWhy": {}, "quoteSkipped": ["x"], "quoteDates": {"vix": D(0)}}
    ai = B.merge({"ai": before}, {"quotes": res})["ai"]
    assert ai["quoteWhy"] == {"spx": {"line": "그대로"}} and ai["quoteDates"] == {"vix": D(0), "spx": D(0)}
    assert {k: v for k, v in ai.items() if k not in ("quoteWhy", "quoteDates")} == {k: v for k, v in before.items() if k not in ("quoteWhy", "quoteDates")}
    new = {"line": "새"}
    same = B.merge({"ai": {**before, "quoteDates": {"vix": D(0)}}}, {"quotes": {"quoteWhy": {}, "quoteSkipped": [], "quoteDates": {"vix": D(0)}}})["ai"]
    assert same["quoteWhy"]["vix"] == {"line": "옛"}                                              # 같은 날짜에 새 이유가 없으면 그대로
    assert B.merge({"ai": before}, {"quotes": {"quoteWhy": {"vix": new}, "quoteSkipped": [], "quoteDates": {"vix": D(0)}}})["ai"]["quoteWhy"]["vix"] == new


def test_check_quotes_shape_and_changed_only():
    inp = {**_inp("vix", 0), "changed": {"vix": D(0)}, "quotes": [{"id": "vix", "date": D(0), "change": -2.6}, {"id": "spx", "date": D(0), "change": 1.0}]}
    ev = [{"type": "뉴스", "label": "가짜통신: 합성", "url": "https://e.example/new", "date": D(0)}]
    one = {"line": "내렸어요", "text": "그날 내렸어요", "date": D(0), "move": "down", "evidence": ev}
    res = B.check_quotes({"quotes": {"vix": one, "spx": {**one, "move": "up"}}, "today": {"what": "x"}, "market": {"us": "x"}, "news": [1]}, inp)
    assert set(res) == {"quoteWhy", "quoteSkipped", "quoteDates"} and set(res["quoteWhy"]) == {"vix"} and res["quoteDates"] == {"vix": D(0)}
    assert B.check_quotes({"quotes": {}}, inp)["quoteWhy"] == {}
    for bad in (None, [], "글자", {}, {"quotes": None}, {"quotes": []}, {"quotes": "글자"}, {"today": {}}):
        with pytest.raises(B.BriefError):
            B.check_quotes(bad, inp)


def test_moved_with_all_quotes_and_waiting_values():
    q = lambda i, d, c=1.0: {"id": i, "date": d, "change": c}      # noqa: E731
    pay = {"quotes": [q("vix", D(1)), q("usdkrw", D(1), None), q("spx", D(0)), q("korea", D(1), None), {"id": "wti", "date": D(1), "change": math.nan}, q("copper", None)],
           "ai": {"quoteDates": {"vix": D(0), "usdkrw": D(0), "spx": D(0), "korea": D(0), "wti": D(0)}}}
    assert B.moved(pay) == {"vix": D(1), "korea": D(1)}                                    # 새 값 대기는 한국 지표만 넣는다
    assert B.moved({**pay, "ai": {}}) == {"vix": D(1), "spx": D(0), "korea": D(1)} and B.moved({**pay, "ai": None}) == B.moved({**pay, "ai": {}})   # 글 날짜를 모르면 다른 것
    assert B.moved({"quotes": "글자"}) == {} and B.moved(None) == {} and B.moved({}) == {} and B.moved({"quotes": [None, "x", {"id": 3}]}) == {}
    assert B.moved({"quotes": [q("vix", D(0))], "ai": {"quoteDates": {"vix": D(0)}}}) == {}
    assert B.kr_moved(pay) == {"korea": D(1)}                                              # kr_moved는 그대로


# ---------------------------------------------------------------- docs/BRIEF.md
def _all_brief_text():
    """BRIEF.md와 docs/brief/의 나눈 문서를 이어 붙인 글(규칙 문장 찾기용)."""
    return "\n".join(p.read_text() for p in [ROOT / "docs" / "BRIEF.md", *sorted((ROOT / "docs" / "brief").glob("*.md"))])


def test_brief_md_says_events_and_today_rules():
    text = _all_brief_text()
    assert B.rules_version((ROOT / "docs" / "BRIEF.md").read_text()) == "e57d1c1570a4"                                          # '뉴스 점수' 절은 그대로
    for phrase in ("다음 날 아침에 읽힌다", "이틀 뒤까지", "'오늘'·'어제'·'간밤'", "입력 `date`에 시장을 움직인", "사건 날 기사를 먼저", "원/달러는 보통 하루 안쪽"):
        assert phrase in text, phrase
    assert "오늘 시장을 움직인" not in text and "원/달러·달러 지수는 한 주 치가 한꺼번에" not in text
    assert "값 날짜가 입력 `date`와 다르면(앞이든" not in text and "값 날짜가 입력 `date`와 다른데 `line`" not in text


def test_brief_md_documents_the_checks():
    text = _all_brief_text()
    assert B.rules_version((ROOT / "docs" / "BRIEF.md").read_text()) == "e57d1c1570a4"
    for phrase in ("only: quotes", "quoteNews", "basis", "writtenOn", "값 날짜 하루의 움직임", "`date`에는 입력의 값 날짜", "`move`에는", "값 날짜와 그다음 날에 나온 것만",
                   "값 날짜 뒤에 일어난 일", "'화면의 값은", "그날 왜", "'오늘'을 쓰지 않고", "M월 D일", "저장할 때 버려진다"):
        assert phrase in text, phrase
    sec = text.split("### 지표별 이유(`quotes`)")[1].split("\n### ")[0]
    example = re.search(r"```json\n(.*?)```", text.split("### 지표별 이유(`quotes`)")[1], re.S)
    assert example is not None
    import json
    obj = json.loads(example.group(1))
    (qid, x), = obj["quotes"].items()
    assert qid in W.QUOTE_INFO and {"line", "text", "date", "move", "evidence"} <= set(x) and {"type", "label", "url", "date"} <= set(x["evidence"][0])
    assert x["move"] in ("up", "down", "flat") and "|" not in x["move"]
    assert "date" in sec and "move" in sec
    # 검사 코드(when.reason_problem)가 읽는 칸이 예시와 같다
    src = (ROOT / "quant" / "brief" / "when.py").read_text()
    for field in ("date", "move", "line", "text", "evidence", "label", "url"):
        assert f'.get("{field}")' in src, field


def test_brief_md_is_short_and_table_files_exist():
    raw = (ROOT / "docs" / "BRIEF.md").read_bytes()
    assert len(raw) <= 4000                                                                # 다시 길어지지 않게
    files = re.findall(r"`(docs/brief/[a-z]+\.md)`", raw.decode().split("## 부분별 문서")[1].split("표에 없는")[0])
    assert {"docs/brief/main.md", "docs/brief/why.md", "docs/brief/events.md"} <= set(files)
    assert all((ROOT / f).is_file() for f in files)


KR3 = ("korea", "kosdaq", "vkospi")


def _q(i, d):
    return {"id": i, "date": d, "change": 1.0}


def test_input_days_us_and_kr_differ():
    quotes = [_q("spx", "2026-12-24"), _q("korea", "2026-12-23"), _q("kosdaq", "2026-12-23"), _q("usdkrw", "2026-12-26")]
    assert W.input_days(quotes, KR3) == {"us": "2026-12-24", "kr": "2026-12-23"}
    assert W.input_days([_q("spx", "2026-12-29"), _q("korea", "2026-12-29")], KR3) == {"us": "2026-12-29", "kr": "2026-12-29"}      # 같은 날


def test_input_days_kr_only_rewrite_takes_latest_kr():
    quotes = [_q("spx", "2026-12-24"), _q("korea", "2026-12-28"), _q("vkospi", "2026-12-24")]
    assert W.input_days(quotes, KR3) == {"us": "2026-12-24", "kr": "2026-12-28"}


def test_input_days_missing_is_null_per_country():
    no_kr = [_q("spx", "2026-12-24"), {"id": "korea", "change": 1.0}, {"id": "kosdaq", "date": None}, {"id": "vkospi", "date": ""}]
    assert W.input_days(no_kr, KR3) == {"us": "2026-12-24", "kr": None}
    assert W.input_days([_q("korea", "2026-12-23")], KR3) == {"us": None, "kr": "2026-12-23"}
    assert W.input_days(None, KR3) == {"us": None, "kr": None}
