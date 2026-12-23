"""load_kr_picked(좁게 읽기)가 옛 load_kr + pick_kr와 같은 결과를 내는지 — 가짜 연결, 합성 값만."""
import datetime as dt

import pandas as pd
import pytest

from quant import snapshot as SN

DAYS = 30
IDX = [d.date() for d in pd.bdate_range("2024-01-02", periods=DAYS)]
# (코드, 이름, 종류, 종가, 거래량) — TEST05·TEST06은 거래대금이 같은 동점, TEST09는 최근 20일 시세 없음
SPEC = [("TEST01", "가짜종목A", "stock", 1000, 10), ("TEST02", "가짜종목B", "stock", 10, 10),
        ("TEST05", "가짜종목C", "stock", 50, 10), ("TEST06", "가짜종목D", "stock", 50, 10),
        ("TEST07", "", "stock", 20, 10), ("TEST08", "   ", "stock", 20, 10),
        ("TEST03", "가짜ETF 레버리지", "etf", 1000, 100), ("TEST04", "가짜ETF", "etf", 500, 10),
        ("TEST10", "가짜ETF2", "etf", 300, 10), ("069500", "기준ETF", "etf", 100, 1),
        ("KOSPI", "코스피", "index", 2500, 0), ("TEST09", "가짜종목E", "stock", 5000, 10)]


def _table():
    rows = []
    for code, name, kind, close, vol in SPEC:
        days = IDX[:5] if code == "TEST09" else IDX
        rows += [(code, name, kind, d, close * (1 + i / 100), vol) for i, d in enumerate(days)]
    return rows


class FakeCur:
    def __init__(self, table, log):
        self.table, self.log, self.out = table, log, []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=()):
        if self.log.get("fail"):
            raise RuntimeError("가짜 읽기 실패")
        t = self.table
        if "min(d)" in sql:
            ds = sorted({r[3] for r in t}, reverse=True)[:20]
            self.out = [(min(ds),)] if ds else [(None,)]
        elif "group by i.code" in sql:
            lo = params[0]
            g: dict = {}
            for c, n, k, d, cl, v in t:
                if d >= lo:
                    g.setdefault((c, n, k), []).append(cl * v)
            self.out = [(c, n, k, sum(v) / len(v)) for (c, n, k), v in g.items()]
        elif "group by i.kind, p.date" in sql:
            g2: dict = {}
            for c, n, k, d, cl, v in t:
                if d >= params[0]:
                    g2.setdefault((k, d), set()).add(c)
            self.out = [(k, d, len(s)) for (k, d), s in g2.items()]
            self.log["totals"] = len(self.out)
        elif "any(%s)" in sql:
            self.out = [(c, d, cl) for c, n, k, d, cl, v in t if c in params[0]]
            self.log["closes"] = len(self.out)
        else:
            raise AssertionError("모르는 쿼리")

    def fetchall(self):
        return self.out

    def fetchone(self):
        return self.out[0] if self.out else None


class FakeConn:
    def __init__(self, table, **log):
        self.table, self.log = table, dict(log)

    def cursor(self):
        return FakeCur(self.table, self.log)


def _old(table, **kw):
    rows = pd.DataFrame(table, columns=["code", "name", "kind", "date", "close", "volume"])
    px, stocks, etfs = SN.pick_kr(rows, **kw)
    last = rows[rows["date"] == rows["date"].max()]
    return px, stocks, etfs, last.groupby("kind")["code"].nunique().to_dict()


@pytest.mark.parametrize("kw", [dict(n_stock=300, n_etf=100), dict(n_stock=2, n_etf=1), dict(n_stock=3, n_etf=5)])
def test_narrow_matches_old_on_synthetic(kw):
    table = _table()
    new = SN.load_kr_picked(FakeConn(table), **kw)
    old = _old(table, **kw)
    pd.testing.assert_frame_equal(new[0], old[0], check_dtype=False)
    assert list(new[1].items()) == list(old[1].items())  # 순서까지 같음
    assert list(new[2].items()) == list(old[2].items())
    assert new[3] == old[3]
    assert new[1].get("TEST07") == "TEST07" and new[1].get("TEST08", "   ") == "   " if kw["n_stock"] > 5 else True
    if kw["n_stock"] > 5:
        assert "TEST09" not in new[0].columns


def test_ties_same_as_old():
    table = _table()
    new, old = SN.load_kr_picked(FakeConn(table), n_stock=4, n_etf=2), _old(table, n_stock=4, n_etf=2)
    assert list(new[1]) == list(old[1]) and "TEST05" in new[1] and "TEST06" in new[1]


def test_narrow_reads_only_picked_rows():
    conn = FakeConn(_table())
    px, stocks, etfs, _ = SN.load_kr_picked(conn, n_stock=2, n_etf=1)
    codes = set(stocks) | set(etfs) | {SN.KR_BENCH, *SN.KR_INDEX_CODES}
    assert conn.log["closes"] <= len(codes) * DAYS
    assert conn.log["closes"] < len(_table())  # 전 종목 줄보다 적음
    assert "TEST02" not in px.columns


def _rows(code, kind, days):
    return [(code, f"가짜 {code}", kind, d, 100 + i, 10) for i, d in enumerate(days)]


def test_totals_when_index_is_one_day_ahead():
    table = [r for r in _table() if r[2] == "index" or r[3] < IDX[-1]]
    totals = SN.load_kr_picked(FakeConn(table))[3]
    assert totals == {"stock": 6, "etf": 4, "index": 1}


def test_totals_when_last_day_has_one_stock():
    table = _rows("KOSPI", "index", IDX) + _rows("TEST0000", "stock", IDX)
    for i in range(1, 300):
        table += _rows(f"TEST{i:04d}", "stock", IDX[:-1])
    conn = FakeConn(table)
    assert SN.load_kr_picked(conn, n_stock=5)[3] == {"index": 1, "stock": 300}
    assert conn.log["totals"] <= 2 * 20                      # 종류·날짜별로 묶인 줄만 읽는다


def test_totals_half_boundary_and_max_in_window():
    d1, d2, d3 = IDX[:3]
    assert SN.kind_totals([("stock", d1, 10), ("stock", d2, 5), ("stock", d3, 4)]) == {"stock": 5}   # 절반이면 그날, 모자라면 앞날
    assert SN.kind_totals([("stock", d3, 4), ("stock", d1, 10)]) == {"stock": 10}                   # 줄 순서와 무관
    assert SN.kind_totals([]) == {}


def test_empty_kr_returns_empty():
    px, stocks, etfs, totals = SN.load_kr_picked(FakeConn([]))
    assert px.empty and stocks == {} and etfs == {} and totals == {}


def test_query_error_propagates():
    with pytest.raises(RuntimeError):
        SN.load_kr_picked(FakeConn(_table(), fail=True))
