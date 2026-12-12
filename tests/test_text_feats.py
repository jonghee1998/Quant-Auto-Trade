"""quant/forecast/text_feats.py 테스트(인터넷·DB 없음, 가짜 코드·합성 헤드라인만)."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest
from pandas.testing import assert_frame_equal

from quant import text_panel as tp
from quant.forecast import features, text_feats as tf
from quant.market_calendar import us_sessions

ET = ZoneInfo("America/New_York")
D = date(2026, 3, 2)
START = date(2026, 2, 2)
COVERED = date(2026, 2, 16)
CODES = ["TEST01", "TEST02", "TEST03"]
DATES = pd.DatetimeIndex([pd.Timestamp(d) for d in us_sessions(START, D)])


def _news(i, title, d, h, code):
    return {"url_hash": f"fakehash{i:05d}", "title": title,
            "published_at": datetime.combine(d, time(h, 0), tzinfo=ET), "tickers": [code]}


def _filing(rn, code, d, h=12):
    return {"receipt_no": rn, "market": "US", "code": code, "kind": "8-K",
            "filed_at": datetime.combine(d, time(h, 0), tzinfo=ET)}


def _rows():
    nr, i = [], 0
    for d in us_sessions(date(2026, 1, 5), date(2026, 4, 10)):
        i += 1
        nr.append(_news(i, f"Synthetic headline alpha {i}", d, 10, "TEST01"))
        if d.toordinal() % 2 == 0:
            i += 1
            nr.append(_news(i, f"합성 헤드라인 급등 {i}", d, 11, "TEST02"))
    fr = [_filing("FAKE-R1", "TEST01", date(2026, 2, 10)),  # covered_from 앞
          _filing("FAKE-R2", "TEST02", date(2026, 2, 24))]
    return nr, fr


def _panel(end=D):
    nr, fr = _rows()
    return tp.build(nr, fr, "US", START, end)


def _wide(panel=None, dates=DATES, codes=CODES):
    return tf.wide(_panel() if panel is None else panel, dates, codes, COVERED)


def test_keys_and_shape():
    w = _wide()
    assert list(w) == tf.TEXT_FEATS == list(tp.COLS)
    for t in w.values():
        assert t.shape == (len(DATES), len(CODES))
        assert list(t.index) == list(DATES) and list(t.columns) == CODES


def test_before_covered_from_all_six_nan_after_zero():
    panel = _panel()
    days = panel.index.get_level_values("session_date")
    assert (days < pd.Timestamp(COVERED)).any()  # 앞 날짜 행이 일부러 섞여 있다
    w = _wide(panel)
    early = DATES < pd.Timestamp(COVERED)
    assert early.any() and (~early).any()
    for c in tf.TEXT_FEATS:
        assert w[c].loc[early].isna().all().all(), c
    late = w["news_count"].loc[~early]
    assert late.notna().all().all()
    assert (late["TEST03"] == 0).all()
    assert w["news_sent"].loc[~early].isna().any().any()
    for c in tf.COUNT_FEATS:
        assert w[c].loc[~early].notna().all().all(), c
    assert w["filing_count"].loc[pd.Timestamp(date(2026, 2, 24)), "TEST02"] == 1


def test_missing_code_column():
    w = _wide()
    late = DATES >= pd.Timestamp(COVERED)
    assert (w["news_count"].loc[late, "TEST03"] == 0).all()
    assert w["news_abn"].loc[late, "TEST03"].isna().all()
    assert w["news_sent"].loc[late, "TEST03"].isna().all()


def test_point_in_time_end_d_vs_d30():
    a = _wide(_panel(D))
    b = _wide(tp.as_of(_panel(D + timedelta(days=30)), D))
    assert set(a) == set(b)
    for c in a:
        assert_frame_equal(a[c], b[c], obj=c)


def test_rows_after_last_date_ignored():
    long_panel = _panel(D + timedelta(days=30))
    short = DATES[:-3]
    w = _wide(long_panel, dates=short)
    assert all(t.shape == (len(short), 3) for t in w.values())
    assert_frame_equal(w["news_count"], _wide(dates=short)["news_count"])


def test_stack_with_text_and_english_decay_nan():
    rng = np.random.default_rng(0)
    base = {"r5": pd.DataFrame(rng.normal(size=(len(DATES), 3)), index=DATES, columns=CODES)}
    text = _wide()
    on = features.stack(tf.with_text(base, text, True), DATES, CODES)
    off = features.stack(tf.with_text(base, text, False), DATES, CODES)
    assert set(on.columns) == {"r5", *tf.TEXT_FEATS}
    assert set(off.columns) == {"r5"}
    en = on["news_sent_decay"].xs("TEST01", level=1)
    assert len(en) == len(DATES) and en.isna().all()
    assert on["news_sent"].xs("TEST01", level=1).isna().all()
    assert on["news_sent_decay"].xs("TEST02", level=1).notna().any()


def test_with_text_overlap_and_no_mutation():
    base = {"r5": pd.DataFrame(), "news_count": pd.DataFrame()}
    text = {"news_count": pd.DataFrame(), "news_abn": pd.DataFrame()}
    with pytest.raises(ValueError):
        tf.with_text(base, text, True)
    assert list(base) == ["r5", "news_count"] and list(text) == ["news_count", "news_abn"]
    off = tf.with_text(base, text, False)
    assert off == base and off is not base
    merged = tf.with_text({"r5": 1}, {"x": 2}, True)
    assert merged == {"r5": 1, "x": 2}


def test_dates_duplicate_or_reversed_raise():
    p = _panel()
    dup = DATES[:3].append(DATES[2:3])
    with pytest.raises(ValueError):
        tf.wide(p, dup, CODES, COVERED)
    with pytest.raises(ValueError):
        tf.wide(p, DATES[::-1], CODES, COVERED)


def test_empty_codes_and_empty_panel_shapes():
    w = _wide(codes=[])
    assert list(w) == tf.TEXT_FEATS
    assert all(t.shape == (len(DATES), 0) for t in w.values())
    e = tf.wide(tp.build([], [], "US", START, D), DATES, CODES, COVERED)
    assert all(t.shape == (len(DATES), 3) for t in e.values())
    late = DATES >= pd.Timestamp(COVERED)
    assert (e["news_count"].loc[late] == 0).all().all() and e["news_abn"].isna().all().all()
    z = tf.wide(_panel(), DATES[:0], CODES, COVERED)
    assert all(t.shape == (0, 3) for t in z.values())
