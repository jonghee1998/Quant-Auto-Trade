"""FRED 매일 수집 창(fred_start)·응답 모양·0건 점검. 가짜 fetch만 쓰고 인터넷에 접속하지 않는다."""
import json
from datetime import date, timedelta
from pathlib import Path

import pytest

from quant.ingest import sources as S
from quant.ingest.http import NETWORK_ERROR, HttpError, Response
from quant.ingest.run import plan, run
from quant.ingest.universe import FRED_SERIES

ENV = {"FRED_API_KEY": "FAKE"}
REVISED = {"USEPUINDXD", "WLEMUINDXD"}


def _obs_fetch(seen):
    def fetch(url, params=None, headers=None):
        seen.append((params["series_id"], params["observation_start"]))
        return Response(200, json.dumps({"observations": []}))
    return fetch


def _fred_jobs(today, days):
    return [j for j in plan(ENV, today, days) if j[0] == "fred"]


def test_fred_window_per_series():
    seen = []
    jobs = _fred_jobs(date(2030, 6, 20), 5)
    assert [j[1] for j in jobs] == FRED_SERIES
    for _, _, fn, _ in jobs:
        fn(_obs_fetch(seen))
    assert sorted(s for s, _ in seen) == sorted(FRED_SERIES)  # 계열마다 정확히 1회
    got = dict(seen)
    for s in FRED_SERIES:
        if s in REVISED:
            want = "2030-06-15"
        elif s in S.FRED_DAILY:
            want = "2030-05-06"
        else:
            want = "2029-12-02"
        assert got[s] == want, s


def test_long_backfill_keeps_start():
    seen = []
    for _, _, fn, _ in _fred_jobs(date(2030, 6, 20), 400):
        fn(_obs_fetch(seen))
    want = (date(2030, 6, 20) - timedelta(days=400)).isoformat()
    assert len(seen) == len(FRED_SERIES) and all(v == want for _, v in seen)


def test_unknown_series_gets_slow_window():
    assert S.fred_start("FAKE_NEW", date(2030, 6, 15), date(2030, 6, 20)) == date(2029, 12, 2)
    assert S.FRED_SLOW_WINDOW == 200 and S.FRED_DAILY_WINDOW == 45


# ---- 발표 달력 흉내 -------------------------------------------------------
# 가짜 서버가 가진 자료의 기준일은 2030-03-01부터만 둔다(새 창이 45일·200일이라 그 앞 기준일이 있으면
# 모아서 비교가 깨진다). 비교할 때도 모은 (계열, 기준일) 가운데 기준일이 2030-03-01 이후인 것만 고른다.
# 수집은 실제로 하루 두 번(05:37·09:07 UTC)이라 발표 당일에는 아직 안 보이고 다음 날 실행부터 보인다고 가정한다.
# - 월간: 기준일은 매달 1일, 다음 달 14일 실행부터 보임
# - 주간: 기준일은 토요일, 6일 뒤(금요일) 실행부터 보임
# - DEXKOUS·DTWEXBGS·DCOILWTICO: 평일 값, 한 주 치가 다음 월요일 실행부터 보임
# - 그 밖의 일간: 매일 값, 다음 날부터 보임
DATA_START = date(2030, 3, 1)
FIRST, LAST = date(2030, 3, 1), date(2030, 6, 30)
WEEKLY = {"ICSA", "NFCI", "STLFSI4"}
MONTHLY = {"CPIAUCSL", "UNRATE", "INDPRO", "UMCSENT", "SAHMREALTIME", "IR3TIB01KRM156N"}
WEEK_BATCH = {"DEXKOUS", "DTWEXBGS", "DCOILWTICO"}


def _calendar(series):
    """[(기준일, 처음 보이는 실행일)]"""
    out = []
    d = DATA_START
    while d <= LAST:
        if series in MONTHLY:
            if d.day == 1:
                y, m = (d.year, d.month + 1) if d.month < 12 else (d.year + 1, 1)
                out.append((d, date(y, m, 14)))
        elif series in WEEKLY:
            if d.weekday() == 5:
                out.append((d, d + timedelta(days=6)))
        elif series in WEEK_BATCH:
            if d.weekday() < 5:
                out.append((d, d + timedelta(days=7 - d.weekday())))
        else:
            out.append((d, d + timedelta(days=1)))
        d += timedelta(days=1)
    return out


def _collect():
    got = set()
    day = FIRST
    while day <= LAST:
        def fetch(url, params=None, headers=None, day=day):
            s, start = params["series_id"], params["observation_start"]
            obs = [{"date": r.isoformat(), "value": "1"} for r, vis in _calendar(s)
                   if r.isoformat() >= start and vis <= day]
            return Response(200, json.dumps({"observations": obs}))
        for _, ds, fn, _ in _fred_jobs(day, 5):
            for row in fn(fetch):
                if date.fromisoformat(row["ref_date"]) >= DATA_START:
                    got.add((row["series"], row["ref_date"]))
        day += timedelta(days=1)
    return got


def _expected():
    return {(s, r.isoformat()) for s in FRED_SERIES for r, vis in _calendar(s) if vis <= LAST and r >= DATA_START}


def test_daily_runs_collect_every_visible_fred_value():
    assert _collect() == _expected()


def test_old_start_as_is_misses_monthly_weekly_and_batch_values(monkeypatch):
    monkeypatch.setattr(S, "fred_start", lambda series, start, today: start)  # 옛 동작
    missing = _expected() - _collect()
    assert {s for s, _ in missing} >= {"CPIAUCSL", "ICSA", "DEXKOUS"}
    assert any(s in MONTHLY for s, _ in missing)
    assert any(s in WEEKLY for s, _ in missing)
    assert any(s == "DEXKOUS" for s, _ in missing)


# ---- 응답 모양 ------------------------------------------------------------
BODY = "BODYTEXTXYZ"
KEY = "FAKEKEYXYZ123"


@pytest.mark.parametrize("body", [
    {"nothing": BODY},
    {"observations": {"a": BODY}},
    {"observations": None},
    [BODY],
    {"observations": [BODY]},
])
def test_fred_series_bad_shape_raises_without_body(body):
    def fetch(url, params=None, headers=None):
        return Response(200, json.dumps(body))
    with pytest.raises(HttpError) as e:
        S.fred_series(fetch, "CPIAUCSL", date(2030, 1, 1), KEY)
    assert "응답 모양 이상" in str(e.value)
    assert BODY not in str(e.value) and KEY not in str(e.value)


def test_fred_series_empty_observations_returns_empty():
    def fetch(url, params=None, headers=None):
        return Response(200, json.dumps({"observations": []}))
    assert S.fred_series(fetch, "CPIAUCSL", date(2030, 1, 1), KEY) == []


def test_run_fred_empty_observations_flags_all_but_revised_daily():
    def fetch(url, params=None, headers=None):
        return Response(200, json.dumps({"observations": []}))
    out = []
    s = run(ENV, fetch, None, today=date(2030, 6, 20), out=out.append, sources={"fred"})
    assert s["issues"] == len(FRED_SERIES) - 2 and s["failed"] == 0 and s["ok"] == len(FRED_SERIES)
    assert not any(("USEPUINDXD" in o or "WLEMUINDXD" in o) and "점검" in o for o in out)


def test_run_fred_bad_shape_and_http_errors_are_failed():
    n = len(FRED_SERIES)
    for resp in (Response(200, json.dumps({"x": 1})), Response(NETWORK_ERROR, "ConnectTimeout"), Response(500, "")):
        s = run(ENV, lambda url, params=None, headers=None, r=resp: r, None, today=date(2030, 6, 20),
                out=lambda m: None, sources={"fred"})
        assert s["failed"] == n and s["ok"] == 0


def test_data_sources_doc_mentions_fred_window():
    text = (Path(__file__).resolve().parent.parent / "docs" / "DATA_SOURCES.md").read_text(encoding="utf-8")
    assert any(all(w in p for w in ("fred_start", "45일", "200일", "USEPUINDXD")) for p in text.split("\n\n"))
