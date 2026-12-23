"""ECOS 값 점검(quant.ingest.ecos_check) — 합성 값과 가짜 커넥션만, 인터넷·DB 없음."""
import sys
import types
from datetime import date, timedelta

import pytest

from quant.ingest import ecos as E
from quant.ingest import ecos_check as C

FAKE_DB = "postgresql://u:p@h/fakedb"
SECRET_VAL = 1234.5678  # 합성 값 — 출력에 나오면 안 된다
D0 = date(2030, 1, 1)


def _days(vals, start=D0):
    return [(start + timedelta(days=i), v) for i, v in enumerate(vals)]


def _months(vals, year=2028):
    return [(date(year + i // 12, i % 12 + 1, 1), v) for i, v in enumerate(vals)]


def _healthy():
    return {
        "KR_BASE_RATE": _days([3.5, 3.5, 3.25, 3.25, 3.0]),
        "KR_KTB3Y": _days([2.9, 2.95, 3.01, 2.97, 2.99]),
        "KR_USDKRW": _days([1300.0, 1310.0, 1305.0, 1299.0, 1301.0]),
        "KR_CPI": _months([100.0 + i * 0.2 for i in range(24)]),
        "DEXKOUS": _days([1301.0, 1309.0, 1304.0, 1300.0, 1300.0]),
    }


# ---------- check ----------

def test_healthy_all_empty_and_no_dexkous_key():
    r = C.check(_healthy())
    assert r == {n: [] for n in E.SERIES}
    assert "DEXKOUS" not in r


def test_empty_input_and_no_rows():
    assert C.check({}) == {}
    assert C.check({"KR_KTB3Y": []}) == {"KR_KTB3Y": ["no_rows"]}
    assert C.check({"DEXKOUS": _days([1300.0])}) == {}


def test_range_edges_inclusive():
    for name, (lo, hi) in C.RANGES.items():
        rows = _months([lo, hi]) if name == "KR_CPI" else _days([lo, hi])
        assert C.check({name: rows})[name] == []
    r = C.check({"KR_KTB3Y": _days([-1.01, 15.01, 3.0])})
    assert r["KR_KTB3Y"] == ["out_of_range 2"]
    r = C.check({"KR_USDKRW": _days([499.9, 1300.0, 3000.1])})
    assert r["KR_USDKRW"] == ["out_of_range 2"]


def test_rate_step():
    assert C.check({"KR_BASE_RATE": _days([3.5, 3.25, 2.75, 3.25, 3.25])})["KR_BASE_RATE"] == []
    assert C.check({"KR_BASE_RATE": _days([3.5, 3.4, 3.5, 3.6])})["KR_BASE_RATE"] == ["rate_step 3"]
    # 부동소수 오차는 허용
    assert C.check({"KR_BASE_RATE": _days([0.1 + 0.2, 0.6])})["KR_BASE_RATE"] == ["rate_step 1"]
    assert C.check({"KR_BASE_RATE": _days([0.1 + 0.2 + 0.25, 0.3 + 0.75])})["KR_BASE_RATE"] == []


def test_cpi_month_start_and_yoy():
    rows = [(date(2030, 1, 15), 100.0), (date(2030, 2, 1), 100.0)]
    assert C.check({"KR_CPI": rows})["KR_CPI"] == ["cpi_not_month_start 1"]
    exact = [(date(2029, 3, 1), 100.0), (date(2030, 3, 1), 115.0), (date(2029, 4, 1), 100.0),
             (date(2030, 4, 1), 85.0)]
    assert C.check({"KR_CPI": exact})["KR_CPI"] == []
    jump = [(date(2029, 3, 1), 100.0), (date(2030, 3, 1), 115.1), (date(2029, 4, 1), 100.0),
            (date(2030, 4, 1), 84.0)]
    assert C.check({"KR_CPI": jump})["KR_CPI"] == ["cpi_yoy_jump 2"]
    # 전년 값이 0 이하면 건너뛴다(범위 밖으로만 잡힘)
    zero = [(date(2029, 3, 1), 0.0), (date(2030, 3, 1), 100.0)]
    assert C.check({"KR_CPI": zero})["KR_CPI"] == ["out_of_range 1"]


def test_fx_gap_exact_two_percent_is_ok():
    fx = _days([1020.0, 980.0, 1000.0, 1000.0, 1000.0])
    ref = _days([1000.0] * 5)
    assert C.check({"KR_USDKRW": fx, "DEXKOUS": ref})["KR_USDKRW"] == []
    fx = _days([1020.5, 979.0, 1000.0, 1000.0, 1000.0])
    assert C.check({"KR_USDKRW": fx, "DEXKOUS": ref})["KR_USDKRW"] == ["fx_gap 2/5"]


def test_fx_overlap_short_boundary():
    ref = _days([1000.0] * 5)
    assert C.check({"KR_USDKRW": _days([1000.0] * 4), "DEXKOUS": ref})["KR_USDKRW"] == ["fx_overlap_short 4"]
    assert C.check({"KR_USDKRW": _days([1000.0] * 5), "DEXKOUS": ref})["KR_USDKRW"] == []
    # 날짜가 안 겹치면 0
    far = _days([1000.0] * 5, start=date(2031, 1, 1))
    assert C.check({"KR_USDKRW": far, "DEXKOUS": ref})["KR_USDKRW"] == ["fx_overlap_short 0"]
    # DEXKOUS가 비어 있으면 겹침 점검 없음
    assert C.check({"KR_USDKRW": far, "DEXKOUS": []})["KR_USDKRW"] == []


def test_no_dexkous_no_fx_items():
    r = C.check({"KR_USDKRW": _days([2000.0, 1000.0])})
    assert r == {"KR_USDKRW": []}


def test_duplicate_ref_date_uses_last():
    rows = [(D0, 3.4), (D0 + timedelta(days=1), 3.5), (D0, 3.5)]
    assert C.check({"KR_BASE_RATE": rows})["KR_BASE_RATE"] == []
    rows = [(D0, 3.5), (D0 + timedelta(days=1), 3.5), (D0, 3.4)]
    assert C.check({"KR_BASE_RATE": rows})["KR_BASE_RATE"] == ["rate_step 1"]


def test_nan_and_inf_counted_and_excluded():
    rows = _days([3.5, float("nan"), 3.25, float("inf")])
    assert C.check({"KR_BASE_RATE": rows})["KR_BASE_RATE"] == ["bad_value 2"]
    fx = _days([float("nan"), 1000.0, 1000.0, 1000.0, 1000.0, 1000.0])
    ref = _days([1000.0] * 6)
    assert C.check({"KR_USDKRW": fx, "DEXKOUS": ref})["KR_USDKRW"] == ["bad_value 1"]


def test_items_have_no_values_or_dates():
    r = C.check({"KR_USDKRW": _days([SECRET_VAL]), "KR_CPI": [(date(2030, 1, 15), SECRET_VAL)]})
    text = " ".join(" ".join(v) for v in r.values())
    assert str(SECRET_VAL) not in text and "2030" not in text


# ---------- load / run (가짜 커넥션) ----------

class Cursor:
    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=()):
        self.conn.calls.append((sql, params))

    def fetchall(self):
        names = self.conn.calls[-1][1][0]
        return [(s, d, v) for s, rows in self.conn.data.items() if s in names for d, v in rows]


class Conn:
    def __init__(self, data):
        self.data, self.calls, self.closed = data, [], False

    def cursor(self):
        return Cursor(self)

    def close(self):
        self.closed = True


def _run(data, **kw):
    lines = []
    conn = Conn(data)
    n = C.run(conn, 400, out=lines.append, **kw)
    return n, lines, conn


def test_load_fills_missing_names_and_sorts():
    conn = Conn({"KR_KTB3Y": [(D0 + timedelta(days=1), 3.0), (D0, 2.9)]})
    got = C.load(conn, ["KR_KTB3Y", "KR_CPI"], 30)
    assert got == {"KR_KTB3Y": [(D0, 2.9), (D0 + timedelta(days=1), 3.0)], "KR_CPI": []}
    sql, params = conn.calls[0]
    assert sql == C.LOAD_SQL and params == (["KR_KTB3Y", "KR_CPI"], 30)


def test_run_default_reads_dexkous_and_flags_fx_gap():
    data = _healthy()
    data["KR_USDKRW"] = _days([SECRET_VAL] * 5)
    data["DEXKOUS"] = _days([SECRET_VAL * 1.031] * 5)
    n, lines, conn = _run(data)
    names = conn.calls[0][1][0]
    assert "DEXKOUS" in names and all(s in names for s in E.SERIES)
    text = "\n".join(lines)
    assert n == 1
    assert "KR_USDKRW: 5건, 점검: fx_gap 5/5" in text
    assert "KR_BASE_RATE: 5건, 이상 없음" in text
    assert "DEXKOUS" not in text
    assert lines[-1] == "합계: 점검 걸린 계열 1/4"
    assert "1234.5678" not in text and "1234" not in text and "2030" not in text


def test_run_healthy_and_subset_names():
    n, lines, _ = _run(_healthy())
    assert n == 0 and lines[-1] == "합계: 점검 걸린 계열 0/4" and len(lines) == 5
    n, lines, _ = _run(_healthy(), names=["KR_KTB3Y", "KR_CPI"])
    assert n == 0 and lines[-1] == "합계: 점검 걸린 계열 0/2" and len(lines) == 3


def test_run_no_rows_flags():
    n, lines, _ = _run({})
    assert n == 4 and "KR_CPI: 0건, 점검: no_rows" in lines and lines[-1] == "합계: 점검 걸린 계열 4/4"


# ---------- main ----------

def _fake_psycopg(monkeypatch, connect):
    monkeypatch.setitem(sys.modules, "psycopg", types.SimpleNamespace(connect=connect))


def test_main_without_database_url_skips(monkeypatch, capsys):
    monkeypatch.delenv("DATABASE_URL", raising=False)

    def no_connect(*a, **k):
        raise AssertionError("DB에 붙으면 안 된다")

    _fake_psycopg(monkeypatch, no_connect)
    assert C.main(["--days", "10"]) == 0
    assert "DATABASE_URL 없음 → 건너뜀: ecos_check" in capsys.readouterr().out


def test_main_connect_failure_returns_1_without_message(monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", FAKE_DB)

    def boom(url, *a, **k):
        raise RuntimeError(f"합성메시지 {url}")

    _fake_psycopg(monkeypatch, boom)
    assert C.main(["--days", "10"]) == 1
    out = capsys.readouterr().out
    assert "DB 연결 실패(RuntimeError)" in out
    assert "합성메시지" not in out and FAKE_DB not in out


def test_main_exit_codes_with_fake_conn(monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", FAKE_DB)
    conns = []

    def connect_with(data):
        def connect(url, *a, **k):
            c = Conn(data)
            conns.append(c)
            return c
        return connect

    _fake_psycopg(monkeypatch, connect_with(_healthy()))
    assert C.main(["--days", "10"]) == 0
    assert conns[-1].calls[0][1][1] == 10 and conns[-1].closed
    bad = _healthy()
    bad["KR_KTB3Y"] = _days([SECRET_VAL])
    _fake_psycopg(monkeypatch, connect_with(bad))
    assert C.main([]) == 1
    assert conns[-1].calls[0][1][1] == C.DEFAULT_DAYS and conns[-1].closed
    out = capsys.readouterr().out
    assert "out_of_range 1" in out and "1234.5678" not in out and FAKE_DB not in out


@pytest.mark.parametrize("bad", ["0", "4001", "x"])
def test_main_bad_days_exit_2(bad, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(SystemExit) as e:
        C.main(["--days", bad])
    assert e.value.code == 2
