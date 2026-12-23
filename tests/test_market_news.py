import math
from datetime import date

import numpy as np
import pandas as pd

from quant import market as MK
from quant import news_features as NF


def _px(vals):
    return pd.Series(vals, index=pd.bdate_range("2023-01-02", periods=len(vals)), dtype=float)


def test_trend_light_and_breadth():
    up = _px(np.linspace(100, 200, 260))
    down = _px(np.linspace(200, 100, 260))
    assert MK.trend_light(up)["state"] == "green" and MK.trend_light(up)["gap_pct"] > 0
    assert MK.trend_light(down)["state"] == "red"
    assert MK.trend_light(up.iloc[:50])["state"] is None
    b = MK.breadth(pd.DataFrame({"TEST01": up, "TEST02": down, "TEST03": up.iloc[:50]}))
    assert b == {"above": 1, "total": 2}


def test_relative_strength_and_move_z():
    idx = pd.bdate_range("2023-01-02", periods=130)
    prices = pd.DataFrame({"TEST01": 100 * 1.002 ** np.arange(130), "TEST02": 100 * 0.999 ** np.arange(130)}, index=idx)
    bench = pd.Series(100 * 1.001 ** np.arange(130), index=idx)
    rs = MK.relative_strength(prices, bench, 63)
    assert rs["TEST01"] > 0 > rs["TEST02"]
    rng = np.random.default_rng(0)
    s = pd.Series(np.cumprod(1 + rng.normal(0, 0.01, 80)), index=pd.bdate_range("2023-01-02", periods=80))
    s.iloc[-1] = s.iloc[-2] * 1.05
    z = MK.move_z(s)
    assert z["z"] > 2
    assert MK.move_z(s.iloc[:10])["z"] is None


def test_session_date_cutoff_and_weekend():
    assert NF.session_date("2024-03-05T20:59:00+00:00") == date(2024, 3, 5)   # 15:59 ET
    assert NF.session_date("2024-03-05T21:00:00+00:00") == date(2024, 3, 6)   # 16:00 ET → 다음 날
    assert NF.session_date("2024-03-08T22:00:00+00:00") == date(2024, 3, 11)  # 금요일 장 후 → 월요일
    assert NF.session_date("2024-03-09T15:00:00+00:00") == date(2024, 3, 11)  # 토요일
    try:
        NF.session_date("2024-03-05T10:00:00")
        assert False
    except ValueError:
        pass


def _n(h, title, ts, tickers=("TEST01",)):
    return {"url_hash": h, "url": f"https://example.com/{h}", "title": title, "published_at": ts, "tickers": list(tickers), "source": "fake"}


def test_dedupe_and_features():
    rows = [
        _n("a", "합성 헤드라인: 가짜종목A 신제품", "2024-03-05T14:00:00+00:00"),
        _n("a", "합성 헤드라인: 가짜종목A 신제품", "2024-03-05T14:00:00+00:00"),       # 같은 URL
        _n("b", "합성 헤드라인 — 가짜종목A 신제품!", "2024-03-05T15:00:00+00:00"),     # 같은 제목(기호 무시)
        _n("c", "합성 헤드라인: 가짜종목A 실적 좋음", "2024-03-05T16:00:00+00:00"),
    ]
    assert len(NF.dedupe(rows)) == 2
    hist = [_n(f"h{i}", f"합성 기사 {i}", f"2024-02-{i:02d}T14:00:00+00:00") for i in range(1, 29) if date(2024, 2, i).weekday() < 5]
    feats = NF.daily_features(hist + rows, score_fn=lambda t: 1.0 if "좋음" in t else 0.0)
    today = feats.loc[("TEST01", pd.Timestamp("2024-03-05"))]
    assert today["news_count"] == 2
    assert today["news_abn"] > 1.5          # 평소 하루 1건 수준 → 2건
    assert today["news_sent"] == 0.5
    empty = NF.daily_features([])
    assert list(empty.columns) == ["news_count", "news_abn", "news_sent", "news_sent_decay"]
    no_score = NF.daily_features(rows)
    assert math.isnan(no_score.iloc[0]["news_sent"])


def test_session_date_skips_us_holidays():
    assert NF.session_date("2024-03-28T21:00:00+00:00") == date(2024, 4, 1)   # 목 17:00 ET → Good Friday 건너뜀
    assert NF.session_date("2024-07-03T21:30:00+00:00") == date(2024, 7, 5)   # 7/3 장 후 → 7/4 휴장 건너뜀
    assert NF.session_date("2024-07-04T15:00:00+00:00") == date(2024, 7, 5)   # 휴장일 낮


def test_session_date_year_bounds_apply_to_candidate():
    assert NF.session_date("1999-12-31T22:00:00+00:00") == date(2000, 1, 3)   # 금 17:00 ET, 후보 2000-01-01
    try:
        NF.session_date("1999-12-31T15:00:00+00:00")                          # 금 10:00 ET, 후보 1999-12-31
        assert False
    except ValueError:
        pass


def test_daily_features_uses_us_sessions():
    days = ["2024-03-25", "2024-03-26", "2024-03-27", "2024-03-28", "2024-04-01", "2024-04-02"]
    rows = [_n(f"s{i}", f"합성 장중 기사 {i}", f"{d}T14:00:00+00:00") for i, d in enumerate(days)]
    feats = NF.daily_features(rows)
    dates = feats.index.get_level_values("session_date")
    assert pd.Timestamp("2024-03-29") not in dates
    assert math.isnan(feats.loc[("TEST01", pd.Timestamp("2024-04-01"))]["news_abn"])  # 이전 관측 4개 < 5
    assert feats.loc[("TEST01", pd.Timestamp("2024-04-02"))]["news_abn"] == 1.0       # 3/29 0건이 섞이면 1.2


def _raises_value_error(fn, *a, **kw):
    try:
        fn(*a, **kw)
    except ValueError:
        return True
    return False


def test_kr_session_date_cutoff_weekend_holiday():
    assert NF.kr_session_date("2026-03-05T06:29:00+00:00") == date(2026, 3, 5)   # 15:29 KST
    assert NF.kr_session_date("2026-03-05T06:30:00+00:00") == date(2026, 3, 6)   # 15:30 KST → 다음 날
    assert NF.kr_session_date("2026-03-06T07:00:00+00:00") == date(2026, 3, 9)   # 금 16:00 KST → 월요일
    assert NF.kr_session_date("2026-09-24T03:00:00+00:00") == date(2026, 9, 28)  # 추석 낮 12:00 KST
    assert NF.kr_session_date("2026-12-31T07:00:00+00:00") == date(2027, 1, 4)   # 연말 휴장·신정·주말 건너뜀


def test_kr_session_date_errors():
    assert _raises_value_error(NF.kr_session_date, "2026-03-05T10:00:00")          # 시간대 없음
    assert _raises_value_error(NF.kr_session_date, "2023-06-01T01:00:00+00:00")    # 지원 범위 밖


def test_kr_dedupe_same_session_title():
    rows = [
        _n("k1", "합성 헤드라인 가짜종목A 급등", "2026-03-05T07:00:00+00:00"),      # 16:00 KST → 3/6
        _n("k2", "합성 헤드라인: 가짜종목A 급등!", "2026-03-06T01:00:00+00:00"),    # 10:00 KST 3/6, 같은 제목
        _n("k3", "합성 헤드라인 가짜종목A 급등", "2026-03-05T01:00:00+00:00"),      # 10:00 KST 3/5 — 다른 거래일
    ]
    out = NF.dedupe(rows, market="KR")
    assert [r["url_hash"] for r in out] == ["k1", "k3"]
    assert [r["session_date"] for r in out] == [date(2026, 3, 6), date(2026, 3, 5)]
    # 미국 경계(기본값)로는 k1·k3 가 3/5, k2 가 3/6 이라 결과가 다르다
    assert [r["url_hash"] for r in NF.dedupe(rows)] == ["k1", "k2"]


def test_kr_daily_features_uses_kr_sessions():
    days = ["2026-09-17", "2026-09-18", "2026-09-21", "2026-09-22", "2026-09-23", "2026-09-24", "2026-09-28"]
    rows = [_n(f"k{i}", f"합성 장중 기사 {i}", f"{d}T01:00:00+00:00") for i, d in enumerate(days)]  # 10:00 KST
    feats = NF.daily_features(rows, market="KR")
    dates = feats.index.get_level_values("session_date")
    assert pd.Timestamp("2026-09-24") not in dates and pd.Timestamp("2026-09-25") not in dates
    assert list(feats.index.names) == ["ticker", "session_date"]
    today = feats.loc[("TEST01", pd.Timestamp("2026-09-28"))]
    assert today["news_count"] == 2            # 추석 낮 기사 + 9/28 기사
    assert today["news_abn"] == 2.0            # 휴장일 0건이 섞이면 2.8


def test_kr_invalid_market_raises():
    rows = [_n("x", "합성 헤드라인 가짜종목A", "2026-03-05T01:00:00+00:00")]
    assert _raises_value_error(NF.dedupe, rows, market="JP")
    assert _raises_value_error(NF.daily_features, rows, market="jp")
