"""quant/ingest/filings_check.py 순수 함수·SQL 상수 테스트(인터넷·DB 없음, 합성 값만)."""
import re
from datetime import date, datetime, timezone

import pytest

from quant.ingest import filings, filings_check as fc

TODAY = date(2030, 1, 16)  # 수요일(합성 날짜)


def ok_stats(**over):
    s = {"total": 10, "recent": 5, "latest_day": TODAY, "future": 0, "not_eod": 0,
         "bad_source": 0, "bad_kind": 0, "bad_code": 0, "bad_receipt": 0}
    s.update(over)
    return s


def norm(sql: str) -> str:
    return " ".join(sql.split()).lower()


# weekdays_after

def test_weekdays_after_boundaries():
    fri = date(2030, 1, 11)
    assert fri.weekday() == 4
    assert fc.weekdays_after(fri, fri) == 0
    assert fc.weekdays_after(fri, date(2030, 1, 14)) == 1          # 금 → 월
    assert fc.weekdays_after(fri, date(2030, 1, 18)) == 5          # 금 → 다음 금
    assert fc.weekdays_after(date(2030, 1, 18), fri) == 0          # a > b
    assert fc.weekdays_after(fri, date(2030, 1, 13)) == 0          # 금 → 일
    assert fc.weekdays_after(date(2030, 1, 7), date(2030, 1, 28)) == 15


# judge

def test_judge_ok_is_empty():
    assert fc.judge("KR", ok_stats(), None, TODAY) == []
    assert fc.judge("US", ok_stats(), ("success", datetime(2030, 1, 16, tzinfo=timezone.utc)), TODAY) == []


def test_judge_no_rows_only():
    assert fc.judge("KR", ok_stats(total=0, latest_day=None, future=3), ("failed", None), TODAY) == ["행 없음"]


def test_judge_count_items():
    assert fc.judge("KR", ok_stats(future=1), None, TODAY) == ["future 1"]
    assert fc.judge("KR", ok_stats(not_eod=2), None, TODAY) == ["not_eod 2"]
    assert fc.judge("US", ok_stats(bad_source=1, bad_kind=2, bad_code=3, bad_receipt=4), None, TODAY) == [
        "bad_source 1", "bad_kind 2", "bad_code 3", "bad_receipt 4"]


def test_judge_stale_boundary():
    # 수(TODAY) 기준: 지난 금 → 평일 3일(월·화·수) 정상, 지난 목 → 4일 멈춤(주말을 낌)
    assert fc.judge("KR", ok_stats(latest_day=date(2030, 1, 11)), None, TODAY) == []
    assert fc.judge("KR", ok_stats(latest_day=date(2030, 1, 10)), None, TODAY) == [
        "멈춤(마지막 접수일 2030-01-10, 평일 4일)"]
    # 주말 날짜에 마지막 접수: 토 → 수는 평일 3일 정상
    assert fc.judge("KR", ok_stats(latest_day=date(2030, 1, 12)), None, TODAY) == []
    # 평일만: 월 → 금은 4일 멈춤
    assert fc.judge("US", ok_stats(latest_day=date(2030, 1, 14)), None, date(2030, 1, 18)) == [
        "멈춤(마지막 접수일 2030-01-14, 평일 4일)"]


def test_judge_latest_none_is_stale():
    assert fc.judge("KR", ok_stats(latest_day=None, future=10), None, TODAY) == [
        "future 10", "멈춤(마지막 접수일 없음)"]


def test_judge_last_run_status():
    # KST로 바꾼 날짜: UTC 2030-01-15 15:00 = KST 2030-01-16
    at = datetime(2030, 1, 15, 15, 0, tzinfo=timezone.utc)
    assert fc.judge("KR", ok_stats(), ("failed", at), TODAY) == ["최근 수집 실패(2030-01-16)"]
    # NY로 바꾼 날짜: UTC 2030-01-16 04:59:59 = EST 2030-01-15
    at_us = datetime(2030, 1, 16, 4, 59, 59, tzinfo=timezone.utc)
    assert fc.judge("US", ok_stats(), ("failed", at_us), TODAY) == ["최근 수집 실패(2030-01-15)"]
    for status in ("running", "success", "partial"):
        assert fc.judge("KR", ok_stats(), (status, at), TODAY) == []
    assert fc.judge("KR", ok_stats(), None, TODAY) == []


# local_today

def test_local_today_kr():
    assert fc.local_today("KR", datetime(2030, 1, 16, 14, 59, 59, tzinfo=timezone.utc)) == date(2030, 1, 16)
    assert fc.local_today("KR", datetime(2030, 1, 16, 15, 0, 0, tzinfo=timezone.utc)) == date(2030, 1, 17)


def test_local_today_us_winter_and_summer():
    # 겨울(EST): UTC 이튿날 04:59:59 = NY 전날 23:59:59
    assert fc.local_today("US", datetime(2030, 1, 17, 4, 59, 59, tzinfo=timezone.utc)) == date(2030, 1, 16)
    assert fc.local_today("US", datetime(2030, 1, 17, 5, 0, 0, tzinfo=timezone.utc)) == date(2030, 1, 17)
    # 여름(EDT): UTC 이튿날 03:59:59 = NY 전날 23:59:59
    assert fc.local_today("US", datetime(2030, 7, 17, 3, 59, 59, tzinfo=timezone.utc)) == date(2030, 7, 16)
    assert fc.local_today("US", datetime(2030, 7, 17, 4, 0, 0, tzinfo=timezone.utc)) == date(2030, 7, 17)


def test_local_today_needs_aware():
    with pytest.raises(ValueError):
        fc.local_today("KR", datetime(2030, 1, 16, 12, 0))


# SQL 상수

def test_sql_read_only_and_columns():
    m, r = norm(fc.MARKET_SQL), norm(fc.RUNS_SQL)
    for sql in (m, r):
        for word in ("insert", "update", "delete"):
            assert word not in sql
    assert "error" not in r
    assert "order by started_at desc, id desc" in r
    assert "limit 1" in r
    assert "dataset = 'filings'" in r
    assert "title" not in m
    assert "%(now)s" not in m
    for col in fc.MARKET_COLUMNS:
        assert f" as {col}" in m
    for p in ("%(market)s", "%(tz)s", "%(today)s", "%(since)s", "%(source)s", "%(kinds)s",
              "%(code_re)s", "%(receipt_re)s"):
        assert p in m
    assert "d > %(today)s" in m
    assert "max(d) filter (where d <= %(today)s)" in m


# 규칙 표

def test_rules_match_filings_constants():
    assert fc.RULES["KR"]["kinds"] == list(filings.KR_KINDS.values())
    assert fc.RULES["US"]["kinds"] == sorted(filings.US_FORMS)
    assert fc.RULES["KR"]["run_source"] == filings.SOURCE_KR
    assert fc.RULES["US"]["run_source"] == filings.SOURCE_US
    assert (fc.RULES["KR"]["source"], fc.RULES["US"]["source"]) == ("opendart", "sec")
    assert set(fc.RULES) == set(filings.MARKETS)
    assert fc.STALE_WEEKDAYS == 3


def test_rules_regex():
    kr, us = fc.RULES["KR"], fc.RULES["US"]
    assert re.search(kr["code_re"], "TEST01")
    assert not re.search(kr["code_re"], "BAD")
    assert re.search(kr["receipt_re"], "20300116000001")
    assert not re.search(kr["receipt_re"], "TESTRCPT0001")
    assert re.search(us["receipt_re"], "0000000000-24-000001")
    assert not re.search(us["receipt_re"], "TESTRCPT0001")
    assert re.search(us["code_re"], "TEST")
    assert not re.search(us["code_re"], "")
