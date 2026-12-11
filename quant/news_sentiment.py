"""감성 사전 점수. 영어는 Loughran–McDonald(LM) Master Dictionary CSV 형식을 읽기만 하고, 한국어는 자체 사전을 쓴다.

LM 사전 파일은 저장소에 넣지 않는다(라이선스 확인 전) — 호출하는 쪽이 글(text)을 넘긴다.
점수는 (긍정 − 부정) / (긍정 + 부정), 둘 다 0이면 NaN(중립 0과 구분).
make_score_fn 결과는 quant.news_features.daily_features의 score_fn으로 그대로 쓴다.
"""
from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass
from typing import Callable

_NAN = float("nan")
_EN_TOKEN = re.compile(r"[a-z]+")
_HANGUL = re.compile(r"[ㄱ-ㆎ가-힣]")


@dataclass(frozen=True)
class Lexicon:
    positive: frozenset
    negative: frozenset


def _flag(v) -> bool:
    try:
        return float((v or "0").strip() or 0) != 0
    except ValueError:
        return False


def load_lm_csv(text: str) -> Lexicon:
    """LM Master Dictionary CSV(Word·Positive·Negative 열; 0이 아닌 값=해당 범주)를 소문자 단어 집합으로."""
    reader = csv.DictReader(io.StringIO(text))
    fields = reader.fieldnames or []
    missing = [c for c in ("Word", "Positive", "Negative") if c not in fields]
    if missing:
        raise ValueError(f"LM CSV에 필요한 열이 없다: {missing}")
    pos: set = set()
    neg: set = set()
    for row in reader:
        w = (row["Word"] or "").strip().lower()
        if not w:
            continue
        if _flag(row["Positive"]):
            pos.add(w)
        if _flag(row["Negative"]):
            neg.add(w)
    return Lexicon(frozenset(pos), frozenset(neg))


KO_LEXICON = Lexicon(
    positive=frozenset([
        "급등", "호재", "흑자전환", "최대 실적", "상향", "신고가", "수주", "호실적", "어닝서프라이즈",
        "배당 증액","증가", "반등", "강세", "돌파", "승인", "성장", "턴어라운드", "호조", "개선", "회복",
        "확대", "사상 최고", "매수 추천",
    ]),
    negative=frozenset([
        "급락", "악재", "적자전환", "하향", "소송", "리콜", "폭락", "부진", "적자지속", "하락세", "약세",
        "부도", "상장폐지", "횡령", "배임", "감소", "파산", "제재", "과징금", "위기", "쇼크", "우려",
        "불확실",
    ]),
)


def score_text(text: str, lex: Lexicon, *, substring: bool | None = None) -> float:
    """사전 점수. 영어: [a-z]+ 토큰 완전 일치. 한국어: 사전 낱말이 들어 있는 횟수(부분 문자열).

    substring=None(기본)이면 사전 낱말에 한글이 하나라도 있을 때 한국어(부분 문자열)로 센다.
    """
    if substring is None:
        substring = any(_HANGUL.search(w) for w in lex.positive | lex.negative)
    if substring:
        p = sum(text.count(w) for w in lex.positive)
        n = sum(text.count(w) for w in lex.negative)
    else:
        toks = _EN_TOKEN.findall(text.lower())
        p = sum(t in lex.positive for t in toks)
        n = sum(t in lex.negative for t in toks)
    return (p - n) / (p + n) if p + n else _NAN


def make_score_fn(en: Lexicon | None = None, ko: Lexicon = KO_LEXICON) -> Callable[[str], float]:
    """제목에 한글이 있으면 ko(부분 문자열), 없으면 en(토큰 일치; None이면 NaN)."""
    def fn(title: str) -> float:
        if _HANGUL.search(title):
            return score_text(title, ko, substring=True)
        if en is None:
            return _NAN
        return score_text(title, en)
    return fn
