import math

import pytest

from quant.news_features import daily_features
from quant.news_sentiment import KO_LEXICON, Lexicon, load_lm_csv, make_score_fn, score_text

CSV = "Word,Negative,Positive,Seq\nGOODX,0,2009,1\nBADX,2011,0,2\nPROFIT,0,2009,3\nNEUTRALX,0,0,4\n"
CSV2 = "Seq,Positive,Word,Negative\n1,0,FAKEBAD,2014\n2,2012,FAKEGOOD,0\n"
EN = Lexicon(frozenset(["profit", "goodx"]), frozenset(["badx"]))


def test_load_lm_csv():
    lex = load_lm_csv(CSV)
    assert lex.positive == {"goodx", "profit"}
    assert lex.negative == {"badx"}
    lex2 = load_lm_csv(CSV2)
    assert lex2.positive == {"fakegood"} and lex2.negative == {"fakebad"}


def test_score_text_korean_lexicon_branches_by_itself():
    assert score_text("합성 가짜종목A 급등", KO_LEXICON) == 1.0
    assert score_text("합성 가짜종목A 급락", KO_LEXICON) == -1.0
    assert score_text("합성 가짜종목A 급등 후 급락", KO_LEXICON) == 0.0
    assert math.isnan(score_text("합성 가짜종목A 공시", KO_LEXICON))
    assert score_text("합성 가짜종목A 급등", KO_LEXICON) == make_score_fn()("합성 가짜종목A 급등")


def test_load_lm_csv_missing_column():
    with pytest.raises(ValueError):
        load_lm_csv("Word,Positive\nx,1\n")


def test_english_exact_token():
    assert math.isnan(score_text("Profitable quarter", EN))
    assert score_text("Profit quarter", EN) == 1.0
    assert score_text("profit goodx badx", EN) == pytest.approx(1 / 3)


def test_korean_scores():
    f = make_score_fn()
    assert f("합성 헤드라인 가짜종목A 급등") == 1.0
    assert f("합성 헤드라인 가짜종목A 급락") == -1.0
    assert f("가짜종목A 급등 후 악재") == 0.0
    assert f("급등 호재 악재") == pytest.approx(1 / 3)
    assert math.isnan(f("합성 헤드라인 가짜종목A"))


def test_ko_lexicon_properties():
    p, n = KO_LEXICON.positive, KO_LEXICON.negative
    assert len(p) >= 20 and len(n) >= 20 and not (p & n)
    w = p | n
    assert not any(a != b and a in b for a in w for b in w)


def test_make_score_fn_picks_language():
    f = make_score_fn(EN)
    assert f("TEST01 profit") == 1.0
    assert f("TEST01 급락") == -1.0
    assert math.isnan(make_score_fn()("TEST01 profit"))


def test_daily_features_with_score_fn():
    rows = [
        {"published_at": "2026-03-10T10:00:00+09:00", "title": "합성 가짜종목A 급등", "url_hash": "h1",
         "tickers": ["TEST01"]},
        {"published_at": "2026-03-10T11:00:00+09:00", "title": "합성 가짜종목A 악재 급락", "url_hash": "h2",
         "tickers": ["TEST01"]},
    ]
    df = daily_features(rows, score_fn=make_score_fn(), market="KR")
    assert df["news_sent"].iloc[0] == pytest.approx(0.0)
    assert df["news_count"].iloc[0] == 2
