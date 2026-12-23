"""실제 Postgres(CI 일회용 DB)에서 text_panel.load의 NEWS_SQL·FILINGS_SQL을 psycopg로 실행해 확인.

- TEST_DATABASE_URL이 없으면 건너뛴다. 있으면 로컬 _test DB가 아니면 실패(접속 가드는 test_news_check_pg와 같음).
- 실제 public news·filings는 읽지도 쓰지도 않는다: 연결마다 db/migrations/0001_init.sql 정의 그대로의 임시 표를
  만들고(기본 search_path에서 pg_temp가 먼저 찾아진다) 합성 행만 넣는다.
- 확인: 장 마감 정각·그 뒤·now 뒤·워밍업 앞·다른 출처·티커 없음·다른 시장·code 없음 줄은 빠지고, 나머지는
  published_at·filed_at 순서로 온다. commit 0회.
"""
import os
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from tests.integration.test_news_check_pg import NEWS_DDL, safe_connect_kwargs

ET = ZoneInfo("America/New_York")
UTC = timezone.utc
START = date(2026, 2, 2)
END = date(2026, 3, 2)

# db/migrations/0001_init.sql 정의 그대로(임시 표)
FILINGS_DDL = """
create temp table filings (
  receipt_no    text primary key,
  market        text not null check (market in ('US', 'KR')),
  code          text,
  kind          text,
  title         text not null,
  filed_at      timestamptz not null,
  source        text not null
)
"""


@pytest.fixture
def conn():
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL 없음")
    kwargs = safe_connect_kwargs(url, os.environ)
    if kwargs is None:
        pytest.fail("TEST_DATABASE_URL이 로컬 _test DB가 아님", pytrace=False)
    import psycopg
    c = psycopg.connect(**kwargs)
    try:
        with c.cursor() as cur:
            cur.execute(NEWS_DDL)
            cur.execute(FILINGS_DDL)
        c.commit()
        with c.cursor() as cur:
            for name in ("news", "filings"):
                cur.execute("select n.nspname from pg_class k join pg_namespace n on n.oid = k.relnamespace "
                            "where k.oid = to_regclass(%s)", (name,))
                assert cur.fetchone()[0].startswith("pg_temp_")
                cur.execute(f"select count(*) from {name}")
                assert cur.fetchone()[0] == 0
        c.commit()
        yield c
        c.rollback()
    finally:
        c.close()


class NoCommit:
    def __init__(self, real):
        self.real = real
        self.commits = 0

    def cursor(self):
        return self.real.cursor()

    def rollback(self):
        self.real.rollback()

    def commit(self):
        self.commits += 1
        raise AssertionError("commit 호출")


def add_news(conn, key, published_at, tickers=("TEST01",), source="finnhub"):
    with conn.cursor() as cur:
        cur.execute("insert into news (url_hash, url, title, publisher, published_at, tickers, source) "
                    "values (%s, %s, %s, %s, %s, %s::text[], %s)",
                    (f"fakehash-{key}", f"https://example.com/fake-{key}", f"합성 헤드라인 {key}", "가짜언론사",
                     published_at, list(tickers), source))
    conn.commit()


def add_filing(conn, receipt_no, filed_at, code="TEST01", market="US"):
    with conn.cursor() as cur:
        cur.execute("insert into filings (receipt_no, market, code, kind, title, filed_at, source) "
                    "values (%s, %s, %s, %s, %s, %s, %s)",
                    (receipt_no, market, code, "8-K", "합성 공시", filed_at, "fake"))
    conn.commit()


def test_load_real_postgres_bounds_and_order(conn):
    from quant import text_panel as tp
    close = tp.cutoff_ts(END, "US")
    now = datetime(2026, 6, 1, tzinfo=UTC)
    # 들어와야 하는 줄(삽입 순서를 일부러 섞음)
    add_news(conn, "b", datetime(2026, 2, 20, 10, 0, tzinfo=ET), tickers=("TEST01", "TEST02"), source="google_news_en")
    add_news(conn, "a", datetime(2025, 10, 5, 0, 0, tzinfo=ET))  # since_ts 정각(포함)
    add_news(conn, "c", datetime(2026, 3, 2, 15, 59, 59, tzinfo=ET))
    # 빠져야 하는 줄
    add_news(conn, "x1", close)  # 장 마감 정각
    add_news(conn, "x2", datetime(2026, 3, 2, 17, 0, tzinfo=ET))
    add_news(conn, "x3", datetime(2025, 10, 4, 23, 59, tzinfo=ET))  # 워밍업 앞
    add_news(conn, "x4", datetime(2026, 2, 20, 10, 0, tzinfo=ET), tickers=())  # 티커 없음
    add_news(conn, "x5", datetime(2026, 2, 20, 10, 0, tzinfo=ET), source="naver")  # KR 출처
    add_filing(conn, "FAKE-F2", datetime(2026, 2, 27, 23, 59, 59, tzinfo=ET))
    add_filing(conn, "FAKE-F1", datetime(2026, 2, 10, 23, 59, 59, tzinfo=ET))
    add_filing(conn, "FAKE-X1", close)
    add_filing(conn, "FAKE-X2", datetime(2026, 2, 10, 12, 0, tzinfo=ET), market="KR", code="000001")
    add_filing(conn, "FAKE-X3", datetime(2026, 2, 10, 12, 0, tzinfo=ET), code=None)

    proxy = NoCommit(conn)
    news_rows, filing_rows = tp.load(proxy, "US", START, END, now=now)
    assert proxy.commits == 0
    assert [r["url_hash"] for r in news_rows] == ["fakehash-a", "fakehash-b", "fakehash-c"]
    assert news_rows[1]["tickers"] == ["TEST01", "TEST02"]
    assert all(r["published_at"] < close for r in news_rows)
    assert [r["receipt_no"] for r in filing_rows] == ["FAKE-F1", "FAKE-F2"]
    assert set(filing_rows[0]) == {"receipt_no", "market", "code", "kind", "filed_at"}

    # now가 장 마감보다 이르면 now 이후 줄도 빠진다
    early = datetime(2026, 2, 25, tzinfo=UTC)
    news_rows, filing_rows = tp.load(proxy, "US", START, END, now=early)
    assert [r["url_hash"] for r in news_rows] == ["fakehash-a", "fakehash-b"]
    assert [r["receipt_no"] for r in filing_rows] == ["FAKE-F1"]

    # 읽은 줄로 build가 돈다
    p = tp.build(*tp.load(proxy, "US", START, END, now=now), "US", START, END)
    assert tuple(p.columns) == tp.COLS and len(p) > 0
