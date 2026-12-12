"""quant/text_panel.py 테스트(인터넷·실DB 없음, 가짜 티커·코드·합성 헤드라인만)."""
from __future__ import annotations

import math
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import pandas as pd
import pytest
from pandas.testing import assert_frame_equal

from quant import text_panel as tp
from quant.ingest import news_check as nc
from quant.market_calendar import us_sessions

ET = ZoneInfo("America/New_York")
KST = ZoneInfo("Asia/Seoul")
UTC = timezone.utc

D = date(2026, 3, 2)  # 월요일, 미국 거래일
START = date(2026, 2, 2)
D30 = D + timedelta(days=30)


def ts(d: date, h: int, m: int = 0, s: int = 0, tz=ET) -> datetime:
    return datetime.combine(d, time(h, m, s), tzinfo=tz)


def news(i, title, published_at, tickers):
    return {"url_hash": f"fakehash{i:05d}", "title": title, "published_at": published_at, "tickers": list(tickers)}


def filing(receipt_no, code, filed_at, market="US", kind="8-K"):
    return {"receipt_no": receipt_no, "market": market, "code": code, "kind": kind, "filed_at": filed_at}


def us_news_rows():
    """2026-01 ~ 2026-04 합성 미국 뉴스. TEST01 영어 제목, TEST02 한글(사전 단어) 제목."""
    rows = []
    i = 0
    for d in us_sessions(date(2026, 1, 5), date(2026, 4, 10)):
        n = 1 + (d.toordinal() % 3)
        for k in range(n):
            i += 1
            rows.append(news(i, f"Synthetic headline alpha {i}", ts(d, 9 + k), ["TEST01"]))
        if d.toordinal() % 2 == 0:
            i += 1
            rows.append(news(i, f"합성 헤드라인 급등 {i}", ts(d, 11), ["TEST02"]))
    # D 경계 근처
    rows.append(news(90001, "Synthetic headline edge a", ts(D, 15, 59, 59), ["TEST01"]))
    rows.append(news(90002, "Synthetic headline edge b", ts(D, 16, 0, 0), ["TEST01"]))
    rows.append(news(90003, "Synthetic headline edge c", ts(D, 17, 30), ["TEST02"]))
    return rows


def us_filing_rows():
    eod = time(23, 59, 59)
    return [
        filing("FAKE-R1", "TEST01", datetime.combine(date(2026, 1, 20), eod, tzinfo=ET)),
        filing("FAKE-R2", "TEST01", datetime.combine(date(2026, 2, 10), eod, tzinfo=ET)),
        filing("FAKE-R3", "TEST02", datetime.combine(date(2026, 2, 27), eod, tzinfo=ET)),  # 금 → 월 D
        filing("FAKE-R4", "TEST03", ts(D, 12)),  # D 장중 → D
        filing("FAKE-R5", "TEST02", datetime.combine(D + timedelta(days=4), eod, tzinfo=ET)),
    ]


# ---- cutoff_ts ------------------------------------------------------------------------

def test_cutoff_ts_markets():
    us = tp.cutoff_ts(date(2026, 3, 2), "US")
    assert us == datetime(2026, 3, 2, 16, 0, tzinfo=ET) and us.tzinfo is not None
    assert us.utcoffset() == timedelta(hours=-5)
    kr = tp.cutoff_ts(date(2026, 3, 2), "KR")
    assert kr == datetime(2026, 3, 2, 15, 30, tzinfo=KST)
    assert kr.utcoffset() == timedelta(hours=9)
    with pytest.raises(ValueError):
        tp.cutoff_ts(date(2026, 3, 2), "JP")


def test_constants():
    assert tp.COLS == ("news_count", "news_abn", "news_sent", "news_sent_decay", "filing_count", "filing_recent")
    assert tp.MARKETS == ("US", "KR")
    assert tp.WARMUP_DAYS == 120 and tp.MAX_SPAN_DAYS == 400
    assert tp.CAL_START == {"US": date(2000, 1, 1), "KR": date(2024, 1, 1)}


# ---- load(가짜 연결) -------------------------------------------------------------------

class FakeCursor:
    def __init__(self, conn):
        self.conn = conn
        self.last = None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        self.conn.events.append(("execute", sql, params))
        self.last = sql

    def fetchall(self):
        if self.last == tp.NEWS_SQL:
            return list(self.conn.news)
        if self.last == tp.FILINGS_SQL:
            return list(self.conn.filings)
        return []


class FakeConn:
    def __init__(self, news_rows=(), filing_rows=()):
        self.news = list(news_rows)
        self.filings = list(filing_rows)
        self.events: list = []
        self.closed = False

    def cursor(self):
        return FakeCursor(self)

    def rollback(self):
        self.events.append(("rollback",))

    def commit(self):
        raise AssertionError("commit 호출")

    def close(self):
        self.closed = True

    @property
    def executes(self):
        return [e for e in self.events if e[0] == "execute"]


WRITE_WORDS = ("insert", "update", "delete", "commit")


def test_load_sql_order_snapshot_params_and_read_only():
    now = datetime(2026, 3, 2, 18, 0, tzinfo=UTC)  # ET 13:00 → 장 마감 전
    conn = FakeConn(
        news_rows=[("fakehash00001", "합성 헤드라인 하나", ts(D, 10), ["TEST01"])],
        filing_rows=[("FAKE-R1", "US", "TEST01", "8-K", ts(D, 9))],
    )
    news_rows, filing_rows = tp.load(conn, "US", START, D, now=now)
    ex = conn.executes
    assert [e[1] for e in ex] == [nc.SNAPSHOT_SQL, tp.NEWS_SQL, tp.FILINGS_SQL]
    assert conn.events[0] == ("rollback",) and conn.events[-1] == ("rollback",)
    assert len(conn.events) == 5
    for _, sql, _ in ex:
        low = sql.lower()
        for w in WRITE_WORDS:
            assert w not in low
    np_ = ex[1][2]
    fp = ex[2][2]
    assert np_["sources"] == sorted(nc.RULES["US"]["sources"])
    assert np_["cutoff_ts"] == now  # now가 장 마감보다 이르면 now
    assert np_["since_ts"] == datetime(2025, 10, 5, 0, 0, tzinfo=ET)  # START − 120일
    assert fp["market"] == "US" and fp["cutoff_ts"] == now and fp["since_ts"] == np_["since_ts"]
    assert news_rows == [{"url_hash": "fakehash00001", "title": "합성 헤드라인 하나",
                          "published_at": ts(D, 10), "tickers": ["TEST01"]}]
    assert isinstance(news_rows[0]["tickers"], list)
    assert filing_rows == [{"receipt_no": "FAKE-R1", "market": "US", "code": "TEST01", "kind": "8-K",
                            "filed_at": ts(D, 9)}]


def test_load_cutoff_is_close_when_now_later():
    conn = FakeConn()
    now = datetime(2026, 6, 1, tzinfo=UTC)
    assert tp.load(conn, "US", START, D, now=now) == ([], [])
    for _, _, p in conn.executes[1:]:
        assert p["cutoff_ts"] == tp.cutoff_ts(D, "US")


def test_sql_constants_bounds():
    assert "published_at < %(cutoff_ts)s" in tp.NEWS_SQL
    assert "filed_at < %(cutoff_ts)s" in tp.FILINGS_SQL
    assert "cardinality(tickers) > 0" in tp.NEWS_SQL
    assert "code is not null" in tp.FILINGS_SQL
    for sql in (tp.NEWS_SQL, tp.FILINGS_SQL):
        assert "<=" not in sql


def test_load_kr_since_clamped_to_calendar_start():
    conn = FakeConn()
    tp.load(conn, "KR", date(2024, 1, 2), date(2024, 3, 29), now=datetime(2026, 1, 1, tzinfo=UTC))
    for _, _, p in conn.executes[1:]:
        assert p["since_ts"] == datetime(2024, 1, 1, 0, 0, tzinfo=KST)
        assert p["since_ts"].utcoffset() == timedelta(hours=9)
    assert conn.executes[1][2]["sources"] == sorted(nc.RULES["KR"]["sources"])
    assert conn.executes[2][2]["market"] == "KR"


def test_load_us_since_clamped_to_2000():
    conn = FakeConn()
    tp.load(conn, "US", date(2000, 3, 1), date(2000, 6, 30), now=datetime(2026, 1, 1, tzinfo=UTC))
    for _, _, p in conn.executes[1:]:
        assert p["since_ts"] == datetime(2000, 1, 1, 0, 0, tzinfo=ET)


@pytest.mark.parametrize("market,start,end", [
    ("US", date(2026, 3, 3), date(2026, 3, 2)),          # start > end
    ("US", date(2025, 1, 1), date(2025, 1, 1) + timedelta(days=401)),  # 401일
    ("KR", date(2023, 12, 31), date(2024, 1, 31)),      # 달력 시작 전
    ("US", date(1999, 12, 31), date(2000, 1, 31)),
    ("JP", date(2026, 1, 2), date(2026, 1, 31)),
])
def test_load_rejects_bad_range(market, start, end):
    conn = FakeConn()
    with pytest.raises(ValueError):
        tp.load(conn, market, start, end, now=datetime(2026, 6, 1, tzinfo=UTC))
    assert conn.events == []


def test_load_accepts_exact_max_span():
    conn = FakeConn()
    tp.load(conn, "US", date(2025, 1, 1), date(2025, 1, 1) + timedelta(days=400),
            now=datetime(2026, 6, 1, tzinfo=UTC))
    assert len(conn.executes) == 3


# ---- 시점 기준(미래 데이터 금지) --------------------------------------------------------

def test_point_in_time_end_d_equals_later_end_as_of_d():
    nr, fr = us_news_rows(), us_filing_rows()
    a = tp.build(nr, fr, "US", START, D)
    b = tp.as_of(tp.build(nr, fr, "US", START, D30), D)
    assert len(a) > 0
    assert_frame_equal(a, b)
    assert (tp.build(nr, fr, "US", START, D30).index.get_level_values("session_date") > pd.Timestamp(D)).any()


def test_point_in_time_cutoff_filtered_rows_match():
    nr, fr = us_news_rows(), us_filing_rows()
    cut = tp.cutoff_ts(D, "US")
    nr_cut = [r for r in nr if r["published_at"] < cut]
    fr_cut = [r for r in fr if r["filed_at"] < cut]
    assert len(nr_cut) < len(nr) and len(fr_cut) < len(fr)
    a = tp.build(nr_cut, fr_cut, "US", START, D)
    b = tp.as_of(tp.build(nr, fr, "US", START, D30), D)
    assert len(a) > 0
    assert_frame_equal(a, b)


def _eod(d: date, tz) -> datetime:
    return datetime.combine(d, time(23, 59, 59), tzinfo=tz)


@pytest.mark.parametrize("market,tz", [("US", ET), ("KR", KST)])
def test_future_filing_after_long_gap_adds_no_past_rows(market, tz):
    """공시 간격이 window(5거래일)보다 길 때 뒤 공시가 과거 빈 행을 만들지 않는다(Codex 반례)."""
    d = date(2026, 3, 3)
    rows = [filing("FAKE-G1", "TEST01", _eod(date(2026, 2, 2), tz), market=market),
            filing("FAKE-G2", "TEST01", _eod(date(2026, 3, 25), tz), market=market)]
    cut = [r for r in rows if r["filed_at"] < tp.cutoff_ts(d, market)]
    a = tp.build([], cut, market, date(2026, 1, 5), d)
    b = tp.as_of(tp.build([], rows, market, date(2026, 1, 5), D30), d)
    assert len(a) == 5  # 공시 다음 거래일 + window 4거래일
    assert_frame_equal(a, b)
    # 공시 사이 구간의 '건수 0·최근 0' 행은 없다
    full = tp.build([], rows, market, date(2026, 1, 5), date(2026, 4, 10))
    assert not ((full["filing_count"] == 0) & (full["filing_recent"] == 0)).any()
    assert int(full["filing_count"].sum()) == 2 and len(full) == 10


def _gappy_rows(market, tz, code_a, code_b):
    """간격이 들쭉날쭉한 합성 뉴스·공시(긴 공백, 장중·마감 뒤·자정 공시, 뉴스 없는 공시 종목)."""
    eod = [date(2026, 1, 6), date(2026, 1, 7), date(2026, 2, 3), date(2026, 3, 30), date(2026, 4, 20)]
    fr = [filing(f"FAKE-A{i}", code_a, _eod(x, tz), market=market) for i, x in enumerate(eod)]
    fr += [filing("FAKE-B1", code_b, datetime.combine(date(2026, 2, 10), time(10, 0), tzinfo=tz), market=market),
           filing("FAKE-B2", code_b, datetime.combine(date(2026, 2, 24), time(0, 0), tzinfo=tz), market=market),
           filing("FAKE-B3", code_b, datetime.combine(date(2026, 3, 16), time(18, 0), tzinfo=tz), market=market),
           filing("FAKE-C1", "TEST09", _eod(date(2026, 3, 20), tz), market=market)]
    news_days = [date(2026, 1, 8), date(2026, 1, 9), date(2026, 2, 26), date(2026, 3, 18), date(2026, 4, 15)]
    nr = [news(i, f"합성 헤드라인 급등 {i}", datetime.combine(x, time(11, 0), tzinfo=tz), [code_a])
          for i, x in enumerate(news_days)]
    nr += [news(100 + i, f"Synthetic headline beta {i}", datetime.combine(x, time(20, 0), tzinfo=tz), [code_b])
           for i, x in enumerate([date(2026, 2, 11), date(2026, 3, 27)])]
    return nr, fr


@pytest.mark.parametrize("market,tz,code_a,code_b", [("US", ET, "TEST01", "TEST02"),
                                                     ("KR", KST, "000001", "000002")])
def test_point_in_time_every_session_with_gaps(market, tz, code_a, code_b):
    """범위 안 모든 거래일 D에서: < cutoff_ts(D) 줄만으로 만든 표 == 전체 표를 as_of(D)로 자른 것."""
    from quant.kr_calendar import kr_sessions
    nr, fr = _gappy_rows(market, tz, code_a, code_b)
    start, late = date(2026, 1, 5), date(2026, 5, 15)
    full = tp.build(nr, fr, market, start, late)
    sessions = us_sessions if market == "US" else kr_sessions
    checked = 0
    for d in sessions(start, date(2026, 4, 30)):
        cut = tp.cutoff_ts(d, market)
        a = tp.build([r for r in nr if r["published_at"] < cut], [r for r in fr if r["filed_at"] < cut],
                     market, start, d)
        assert_frame_equal(a, tp.as_of(full, d), obj=f"D={d.isoformat()}")
        b = tp.as_of(tp.build(nr, fr, market, start, d + timedelta(days=30)), d)
        assert_frame_equal(a, tp.as_of(tp.build(nr, fr, market, start, d), d))
        assert_frame_equal(a, b)
        checked += 1
    assert checked > 60


def test_close_boundary_news_goes_to_next_session():
    nxt = date(2026, 3, 3)
    rows = [
        news(1, "Synthetic headline a", ts(D, 15, 59, 59), ["TEST01"]),
        news(2, "Synthetic headline b", ts(D, 16, 0, 0), ["TEST01"]),
        news(3, "Synthetic headline c", ts(D, 16, 0, 1), ["TEST01"]),
    ]
    p = tp.build(rows, [], "US", D, nxt)
    assert p.loc[("TEST01", pd.Timestamp(D)), "news_count"] == 1
    assert p.loc[("TEST01", pd.Timestamp(nxt)), "news_count"] == 2


def test_as_of_returns_new_frame():
    p = tp.build(us_news_rows(), us_filing_rows(), "US", START, D30)
    q = tp.as_of(p, D)
    assert q is not p
    assert (q.index.get_level_values("session_date") <= pd.Timestamp(D)).all()
    assert len(q) < len(p)


# ---- 공시 ---------------------------------------------------------------------------

def test_filing_end_of_day_next_session_dedupe_other_market():
    eod = datetime.combine(date(2026, 2, 27), time(23, 59, 59), tzinfo=ET)  # 금요일 밤
    rows = [
        filing("FAKE-R1", "TEST01", eod),
        filing("FAKE-R1", "TEST01", eod),  # 같은 receipt_no
        filing("FAKE-K1", "000001", datetime(2026, 2, 27, 10, 0, tzinfo=KST), market="KR"),  # 다른 시장
    ]
    p = tp.build([], rows, "US", date(2026, 2, 26), D)
    assert set(p.index.get_level_values("code")) == {"TEST01"}
    assert p.loc[("TEST01", pd.Timestamp(D)), "filing_count"] == 1
    assert p.loc[("TEST01", pd.Timestamp(D)), "filing_recent"] == 1
    assert pd.Timestamp(date(2026, 2, 27)) not in p.index.get_level_values("session_date")


def test_kr_filing_end_of_day_next_session():
    eod = datetime.combine(date(2026, 3, 9), time(23, 59, 59), tzinfo=KST)
    p = tp.build([], [filing("FAKE-K1", "000001", eod, market="KR")], "KR", date(2026, 3, 9), date(2026, 3, 11))
    assert p.loc[("000001", pd.Timestamp(date(2026, 3, 10))), "filing_count"] == 1
    assert ("000001", pd.Timestamp(date(2026, 3, 9))) not in p.index


# ---- 결합 규칙 -------------------------------------------------------------------------

def test_join_fill_rules_columns_index_and_range():
    nr = [
        news(1, "Synthetic headline w", ts(date(2026, 2, 25), 10), ["TEST01"]),  # 워밍업(start 앞)
        news(2, "Synthetic headline x", ts(D, 10), ["TEST01"]),
        news(3, "Synthetic headline y", ts(date(2026, 3, 10), 10), ["TEST01"]),  # end 뒤
    ]
    fr = [filing("FAKE-R9", "TEST02", ts(D, 11))]
    p = tp.build(nr, fr, "US", D, date(2026, 3, 4))
    assert tuple(p.columns) == tp.COLS
    assert tuple(p.index.names) == ("code", "session_date")
    dates = p.index.get_level_values("session_date")
    assert dates.min() >= pd.Timestamp(D) and dates.max() <= pd.Timestamp(date(2026, 3, 4))
    assert p.index.is_monotonic_increasing
    # 뉴스만 있는 날
    r = p.loc[("TEST01", pd.Timestamp(D))]
    assert r["news_count"] == 1 and r["filing_count"] == 0 and r["filing_recent"] == 0
    # 공시만 있는 날
    r = p.loc[("TEST02", pd.Timestamp(D))]
    assert r["news_count"] == 0 and r["filing_count"] == 1 and r["filing_recent"] == 1
    assert math.isnan(r["news_abn"]) and math.isnan(r["news_sent"]) and math.isnan(r["news_sent_decay"])
    # 공시 window 채우기 행(end 안)은 남고 count 0
    r = p.loc[("TEST02", pd.Timestamp(date(2026, 3, 3)))]
    assert r["filing_count"] == 0 and r["filing_recent"] == 1 and r["news_count"] == 0
    for c in ("news_count", "filing_count", "filing_recent"):
        assert not p[c].isna().any()


# ---- 감성 -------------------------------------------------------------------------------

def test_english_only_sent_and_decay_nan():
    rows = [news(i, f"Synthetic headline alpha {i}", ts(d, 10), ["TEST01"])
            for i, d in enumerate(us_sessions(date(2026, 2, 2), D))]
    p = tp.build(rows, [], "US", date(2026, 2, 2), D)
    assert (p["news_count"] > 0).all() and len(p) > 0
    assert p["news_sent"].isna().all()
    assert p["news_sent_decay"].isna().all()


def test_korean_title_sent_and_decay_numeric():
    days = [date(2026, 3, 9), date(2026, 3, 10), date(2026, 3, 11)]
    rows = [news(i, "합성 헤드라인 급등", ts(d, 10, tz=KST), ["000001"]) for i, d in enumerate(days)]
    p = tp.build(rows, [], "KR", days[0], days[-1])
    assert len(p) == 3
    assert (p["news_sent"] == 1.0).all()
    assert p["news_sent_decay"].notna().all()


def test_custom_score_fn_used():
    rows = [news(1, "Synthetic headline alpha", ts(D, 10), ["TEST01"])]
    p = tp.build(rows, [], "US", D, D, score_fn=lambda t: 0.5)
    assert p.loc[("TEST01", pd.Timestamp(D)), "news_sent"] == 0.5
    assert p.loc[("TEST01", pd.Timestamp(D)), "news_sent_decay"] == 0.5


# ---- 빈 입력·달력 밖 ---------------------------------------------------------------------

def test_empty_inputs():
    p = tp.build([], [], "US", START, D)
    assert len(p) == 0 and tuple(p.columns) == tp.COLS
    assert tuple(p.index.names) == ("code", "session_date")


def test_rows_outside_range_only_gives_empty():
    rows = [news(1, "Synthetic headline alpha", ts(date(2026, 1, 5), 10), ["TEST01"])]
    p = tp.build(rows, [], "US", START, D)
    assert len(p) == 0 and tuple(p.columns) == tp.COLS


def test_kr_untickered_news_gives_no_news_values():
    # SQL이 티커 없는 줄을 걸러 입력이 0줄
    conn = FakeConn(news_rows=[], filing_rows=[])
    nr, fr = tp.load(conn, "KR", date(2026, 3, 3), date(2026, 3, 11), now=datetime(2026, 6, 1, tzinfo=UTC))
    p = tp.build(nr, fr, "KR", date(2026, 3, 3), date(2026, 3, 11))
    assert int((p["news_count"] > 0).sum()) == 0 and len(p) == 0


def test_kr_2023_news_in_build_raises():
    rows = [news(1, "합성 헤드라인 급등", datetime(2023, 12, 20, 10, 0, tzinfo=KST), ["000001"])]
    with pytest.raises(ValueError):
        tp.build(rows, [], "KR", date(2024, 1, 2), date(2024, 1, 31))


# ---- main -------------------------------------------------------------------------------

ARGS = ["--market", "US", "--start", "2026-02-02", "--end", "2026-03-02"]
FAKE_DB = "postgresql://fakeuser:pw@fakehost/fakedb"


def test_main_skips_without_database_url(capsys):
    assert tp.main(ARGS, environ={}) == 0
    out = capsys.readouterr().out
    assert out.strip() == "건너뜀: DATABASE_URL 없음"


def test_main_connect_failure_hides_message(capsys):
    def bad(url):
        raise RuntimeError("postgres://user:pw@host")

    assert tp.main(ARGS, environ={"DATABASE_URL": FAKE_DB}, connector=bad) == 1
    cap = capsys.readouterr()
    text = cap.out + cap.err
    assert "DB 연결 실패(RuntimeError)" in text
    for bad_txt in ("postgres://", "pw", "fakehost"):
        assert bad_txt not in text


@pytest.mark.parametrize("argv", [
    ["--market", "JP", "--start", "2026-01-02", "--end", "2026-01-31"],
    ["--market", "US", "--start", "2026-13-01", "--end", "2026-12-31"],
    ["--market", "US", "--start", "2026-03-02", "--end", "2026-03-01"],
    ["--market", "US", "--start", "2025-01-01", "--end", "2026-02-06"],
    ["--market", "KR", "--start", "2023-12-31", "--end", "2024-01-31"],
    ["--market", "US", "--start", "2026-01-02"],
])
def test_main_arg_errors_return_2(argv, capsys):
    called = []
    assert tp.main(argv, environ={"DATABASE_URL": FAKE_DB}, connector=lambda u: called.append(u)) == 2
    assert called == []
    text = "".join(capsys.readouterr())
    assert "2026-13-01" not in text


@pytest.mark.parametrize("bad", ["20260202", "2026-W06-1", "2026W061", "2026-2-2", "2026-02-2",
                                 "２０２６-０２-０２", "2026-02-02T00:00", "2026-02-02 ", " 2026-02-02",
                                 "2026-02-02\n", "2026/02/02", "+2026-02-02", ""])
@pytest.mark.parametrize("which", ["--start", "--end"])
def test_main_non_ymd_date_returns_2_before_db(bad, which, capsys):
    """YYYY-MM-DD가 아닌 날짜(fromisoformat이 받는 다른 형식 포함)는 DB·환경 확인 전에 2."""
    vals = {"--start": "2026-02-02", "--end": "2026-03-02", which: bad}
    argv = ["--market", "US", "--start", vals["--start"], "--end", vals["--end"]]
    called = []
    assert tp.main(argv, environ={}, connector=lambda u: called.append(u)) == 2
    assert tp.main(argv, environ={"DATABASE_URL": FAKE_DB}, connector=lambda u: called.append(u)) == 2
    assert called == []
    assert "건너뜀" not in capsys.readouterr().out


def _fake_db_rows():
    nr = [(r["url_hash"], r["title"], r["published_at"], r["tickers"]) for r in us_news_rows()]
    fr = [(r["receipt_no"], r["market"], r["code"], r["kind"], r["filed_at"]) for r in us_filing_rows()]
    return nr, fr


def test_main_success_one_line_no_private_text(capsys):
    nr, fr = _fake_db_rows()
    conn = FakeConn(nr, fr)
    now = datetime(2026, 6, 1, tzinfo=UTC)
    rc = tp.main(ARGS, environ={"DATABASE_URL": FAKE_DB}, connector=lambda u: conn, now=now)
    assert rc == 0
    out = capsys.readouterr().out
    lines = out.strip().splitlines()
    assert len(lines) == 1
    line = lines[0]
    assert line.startswith("TEXT US 2026-02-02~2026-03-02: 행 ")
    assert "· 종목 3 ·" in line  # TEST01·TEST02(뉴스·공시), TEST03(공시만)
    assert "첫 날 2026-02-02" in line and "마지막 날 2026-03-02" in line
    assert "news_sent_decay" in line and "filing_recent" in line
    for bad_txt in ("TEST01", "TEST02", "TEST03", "FAKE-R", "합성 헤드라인", "http", "postgres", "fakehost", "Synthetic"):
        assert bad_txt not in out
    assert conn.closed
    # 첫·마지막 execute 앞뒤 rollback, commit 없음
    assert conn.events[0] == ("rollback",) and conn.events[-1] == ("rollback",)


def test_main_success_counts_match_panel(capsys):
    nr, fr = _fake_db_rows()
    conn = FakeConn(nr, fr)
    now = datetime(2026, 6, 1, tzinfo=UTC)
    assert tp.main(ARGS, environ={"DATABASE_URL": FAKE_DB}, connector=lambda u: conn, now=now) == 0
    line = capsys.readouterr().out.strip()
    news_rows, filing_rows = tp.load(FakeConn(nr, fr), "US", START, D, now=now)
    p = tp.build(news_rows, filing_rows, "US", START, D)
    assert f"행 {len(p)} ·" in line
    assert f"news_count {int((p['news_count'] > 0).sum())}," in line
    assert f"news_sent {int(p['news_sent'].notna().sum())}," in line
    assert f"filing_recent {int((p['filing_recent'] > 0).sum())}" in line


def test_main_empty_result_dash_dates(capsys):
    conn = FakeConn()
    rc = tp.main(ARGS, environ={"DATABASE_URL": FAKE_DB}, connector=lambda u: conn,
                 now=datetime(2026, 6, 1, tzinfo=UTC))
    assert rc == 0
    line = capsys.readouterr().out.strip()
    assert "행 0 · 종목 0 · 첫 날 - · 마지막 날 -" in line


def test_main_build_failure_reports_kind_only(capsys):
    conn = FakeConn(news_rows=[("fakehash1", "합성 헤드라인", datetime(2026, 3, 2, 10, 0), ["TEST01"])])  # 시간대 없음
    rc = tp.main(ARGS, environ={"DATABASE_URL": FAKE_DB}, connector=lambda u: conn,
                 now=datetime(2026, 6, 1, tzinfo=UTC))
    assert rc == 1
    out = capsys.readouterr().out
    assert out.strip() == "특성 계산 실패(ValueError)"
    assert conn.closed


def test_main_close_failure_reported(capsys):
    class BadClose(FakeConn):
        def close(self):
            raise OSError("postgres://x:pw@h")

    rc = tp.main(ARGS, environ={"DATABASE_URL": FAKE_DB}, connector=lambda u: BadClose(),
                 now=datetime(2026, 6, 1, tzinfo=UTC))
    out = capsys.readouterr().out
    assert rc == 0
    assert "연결 닫기 실패(OSError)" in out and "postgres://" not in out
