"""실제 Postgres에서 미국 분할 읽기(load_inputs) 확인. TEST_DATABASE_URL 없으면 건너뜀. 한 연결 안에서 넣고 rollback."""
import os
from datetime import date, timedelta

import pytest

URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL 없음")


@pytest.fixture
def conn():
    import psycopg
    c = psycopg.connect(URL)
    yield c
    c.rollback()
    c.close()


def price(code, d, adj):
    return {"market": "US", "code": code, "date": d.isoformat(), "close": 10.0, "adj_factor": adj, "source": "fake", "kind": "stock"}


def share(code, filed):
    return {"market": "US", "code": code, "concept": "shares", "unit": "shares", "period_end": filed.isoformat(),
            "value": 100.0, "filed_date": filed.isoformat(), "source": "fake"}


def shares(funds, code):
    g = funds.get(("US", code))
    return [] if g is None else g[g["concept"] == "shares"].sort_values("filed_date")["value"].tolist()


def test_split_reads_from_db(conn, monkeypatch):
    from quant import detail
    from quant.ingest import store, universe
    monkeypatch.setattr(universe, "US_STOCKS", ["TESTSPLT", "TESTDIV", "TESTOLD", "TESTZERO"])
    t = date.today()
    d = lambda n: t - timedelta(days=n)
    prices = []
    prices += [price("TESTSPLT", d(10), 0.1), price("TESTSPLT", d(9), 1.0)]  # 10:1 분할
    prices += [price("TESTDIV", d(10), 0.99), price("TESTDIV", d(9), 1.0)]  # 배당만
    prices += [price("TESTOLD", d(902), 0.1), price("TESTOLD", d(901), 1.0)]  # 약 900일 전 분할
    prices += [price("TESTZERO", d(10), 0.0), price("TESTZERO", d(9), 1.0)]  # 앞 값 0 → ratio null
    store.upsert_prices(conn, prices)
    store.upsert_fundamentals(conn, [share("TESTSPLT", d(20)), share("TESTDIV", d(20)), share("TESTOLD", d(950)),
                                     share("TESTZERO", d(20)), share("TESTZERO", d(5))])
    _, _, _, funds = detail.load_inputs(conn, [])
    assert shares(funds, "TESTSPLT") == [1000.0]
    assert shares(funds, "TESTDIV") == [100.0]
    assert shares(funds, "TESTOLD") == [1000.0]
    assert shares(funds, "TESTZERO") == [100.0]  # d(20) 접수분은 모름이라 빠지고 d(5) 접수분만 남는다
