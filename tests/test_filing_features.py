from datetime import date, datetime, timezone

import pandas as pd
import pytest

from quant.filing_features import filing_features, filing_session_date

D = pd.Timestamp


def _f(no, filed_at, code="TEST01", market="US", kind="8-K"):
    return {"receipt_no": no, "market": market, "code": code, "kind": kind,
            "title": "합성 공시 가짜종목A", "filed_at": filed_at}


def test_filing_us_boundary_intraday_and_after_close():
    assert filing_session_date("2026-03-05T15:59:00-05:00", "US") == date(2026, 3, 5)
    assert filing_session_date("2026-03-05T16:00:00-05:00", "US") == date(2026, 3, 6)
    df = filing_features([_f("R1", "2026-03-05T15:59:00-05:00"),
                          _f("R2", "2026-03-05T16:00:00-05:00")], "US", window=1)
    assert df.loc[("TEST01", D("2026-03-05")), "filing_count"] == 1
    assert df.loc[("TEST01", D("2026-03-06")), "filing_count"] == 1


def test_filing_kr_boundary_1530():
    assert filing_session_date("2026-03-05T15:29:00+09:00", "KR") == date(2026, 3, 5)
    assert filing_session_date("2026-03-05T15:30:00+09:00", "KR") == date(2026, 3, 6)


def test_filing_date_only_string_goes_to_next_session():
    # 2026-03-05(목)은 거래일이어도 날짜만 공시는 다음 거래일
    assert filing_session_date("2026-03-05", "US") == date(2026, 3, 6)
    assert filing_session_date("2026-03-05", "KR") == date(2026, 3, 6)


def test_filing_midnight_timestamptz_kr_goes_to_next_session():
    assert filing_session_date("2026-03-05T00:00:00+09:00", "KR") == date(2026, 3, 6)
    # DB에서 UTC로 읽힌 같은 순간도 같은 배정
    utc = datetime(2026, 3, 4, 15, 0, tzinfo=timezone.utc)
    assert filing_session_date(utc, "KR") == date(2026, 3, 6)
    df = filing_features([_f("D1", "2026-03-05T00:00:00+09:00", market="KR", kind="주요사항보고")],
                         "KR", window=1)
    assert list(df.index) == [("TEST01", D("2026-03-06"))]


def test_filing_midnight_us_eastern_is_date_only():
    assert filing_session_date("2026-03-05T05:00:00+00:00", "US") == date(2026, 3, 6)
    # 자정 1초 뒤는 시각 있는 공시(장 전) → 그날
    assert filing_session_date("2026-03-05T00:00:01-05:00", "US") == date(2026, 3, 5)


def test_filing_date_object_goes_to_next_session():
    assert filing_session_date(date(2026, 3, 6), "KR") == date(2026, 3, 9)  # 금 → 월
    assert filing_session_date(date(2026, 3, 6), "US") == date(2026, 3, 9)


def test_filing_naive_time_raises():
    with pytest.raises(ValueError):
        filing_session_date("2026-03-05T10:00:00", "US")
    with pytest.raises(ValueError):
        filing_features([_f("N1", datetime(2026, 3, 5, 10, 0))], "US")


def test_filing_duplicate_receipt_no_counts_once():
    rows = [_f("R1", "2026-03-05T10:00:00-05:00"), _f("R1", "2026-03-05T10:00:00-05:00"),
            _f("R2", "2026-03-05T11:00:00-05:00")]
    df = filing_features(rows, "US", window=1)
    assert df.loc[("TEST01", D("2026-03-05")), "filing_count"] == 2


def test_filing_kinds_filter():
    rows = [_f("R1", "2026-03-05T10:00:00-05:00", kind="8-K"),
            _f("R2", "2026-03-05T11:00:00-05:00", kind="10-Q"),
            _f("R3", "2026-03-05T11:00:00-05:00", code="TEST02", kind="10-Q")]
    df = filing_features(rows, "US", kinds=["8-K"], window=1)
    assert list(df.index) == [("TEST01", D("2026-03-05"))]
    assert df["filing_count"].tolist() == [1]


def test_filing_other_market_rows_ignored():
    rows = [_f("R1", "2026-03-05T10:00:00-05:00"),
            _f("K1", "2026-03-05T10:00:00+09:00", code="TEST02", market="KR")]
    df = filing_features(rows, "US", window=1)
    assert set(df.index.get_level_values("code")) == {"TEST01"}
    kr = filing_features(rows, "KR", window=1)
    assert list(kr.index) == [("TEST02", D("2026-03-05"))]


def test_filing_recent_returns_to_zero_after_window():
    rows = [_f("R1", "2026-03-02T10:00:00-05:00"), _f("R2", "2026-03-12T10:00:00-05:00")]
    df = filing_features(rows, "US", window=3).loc["TEST01"]
    days = [d.strftime("%m-%d") for d in df.index]
    assert days == ["03-02", "03-03", "03-04", "03-05", "03-06", "03-09", "03-10", "03-11",
                    "03-12", "03-13", "03-16"]
    assert df["filing_recent"].tolist() == [1, 1, 1, 0, 0, 0, 0, 0, 1, 1, 1]
    assert df["filing_count"].tolist() == [1, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0]


def test_filing_skips_holidays():
    # KR: 2026-02-13(금) 장 후 → 설 연휴(2/16~18) 건너뛰고 2/19
    assert filing_session_date("2026-02-13T16:00:00+09:00", "KR") == date(2026, 2, 19)
    # US: 2026-04-02(목) 장 후 → Good Friday(4/3) 건너뛰고 4/6
    assert filing_session_date("2026-04-02T17:00:00-04:00", "US") == date(2026, 4, 6)
    df = filing_features([_f("K1", "2026-02-12T10:00:00+09:00", market="KR")], "KR", window=3)
    assert [d.strftime("%m-%d") for d in df.loc["TEST01"].index] == ["02-12", "02-13", "02-19"]


def test_filing_multiple_codes():
    rows = [_f("R1", "2026-03-05T10:00:00-05:00"),
            _f("R2", "2026-03-06T10:00:00-05:00", code="TEST02")]
    df = filing_features(rows, "US", window=2)
    assert list(df.index) == [("TEST01", D("2026-03-05")), ("TEST01", D("2026-03-06")),
                              ("TEST02", D("2026-03-06")), ("TEST02", D("2026-03-09"))]


def test_filing_empty_input():
    df = filing_features([], "US")
    assert df.empty and list(df.columns) == ["filing_count", "filing_recent"]
    df = filing_features([_f("K1", "2026-03-05T10:00:00+09:00", market="KR")], "US")
    assert df.empty and list(df.columns) == ["filing_count", "filing_recent"]


def test_filing_invalid_market_raises():
    with pytest.raises(ValueError):
        filing_features([], "JP")
    with pytest.raises(ValueError):
        filing_session_date("2026-03-05", "JP")


def test_filing_out_of_calendar_range_raises():
    # 2027-12-31은 휴장이고 날짜만 공시는 다음 거래일 → 2028 → 지원 범위 밖
    with pytest.raises(ValueError):
        filing_features([_f("K1", "2027-12-31", market="KR")], "KR")
    with pytest.raises(ValueError):
        filing_features([_f("K2", "2027-12-30", market="KR")], "KR")


def test_filing_trailing_fill_clipped_at_calendar_end():
    # 2027-12-30(목) 장중 공시: 12/31 휴장, 2028은 범위 밖 → 뒤쪽 채우기만 잘림
    df = filing_features([_f("K1", "2027-12-30T10:00:00+09:00", market="KR")], "KR", window=5)
    assert list(df.index) == [("TEST01", D("2027-12-30"))]
    assert df["filing_recent"].tolist() == [1]
