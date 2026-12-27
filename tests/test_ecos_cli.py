"""ECOS 독립 명령(quant.ingest.ecos.run/main) — 가짜 Fetch·가짜 conn만, 인터넷 없음. 값은 모두 합성."""
import json
import sys
import types
from datetime import date

import pytest

from quant.ingest import ecos as E
from quant.ingest.http import Response

FAKE_KEY = "FAKEECOSKEY0123456"
FAKE_DB = "postgresql://u:p@h/fakedb"
VAL_A, VAL_B, VAL_M = "123.4567", "765.4321", "98.7654"  # 합성 값 — 출력에 나오면 안 된다
FORBIDDEN = (FAKE_KEY, FAKE_DB, VAL_A, VAL_B, VAL_M, "ecos.bok.or.kr", "합성메시지")
NO_SLEEP = lambda s: None  # noqa: E731
TODAY = date(2024, 1, 10)  # 수요일
ENV = {"ECOS_API_KEY": FAKE_KEY, "DATABASE_URL": FAKE_DB}


def _ok(rows):
    return {"StatisticSearch": {"list_total_count": len(rows), "row": rows}}


def _day(t, v):
    return {"TIME": t, "DATA_VALUE": v, "STAT_CODE": "x"}


def _none():
    return {"RESULT": {"CODE": "INFO-200", "MESSAGE": "합성메시지 해당하는 데이터가 없습니다"}}


DEFAULT = {
    "KR_BASE_RATE": _ok([_day("20240109", VAL_A), _day("20240110", VAL_A)]),
    "KR_KTB3Y": _ok([_day("20240110", VAL_B)]),
    "KR_USDKRW": _ok([_day("20240110", VAL_B)]),
    "KR_CPI": _ok([_day("202312", VAL_M)]),
}


class Fake:
    """URL의 통계표 코드로 계열을 찾아 가짜 응답. bodies[이름] → dict 또는 Response."""

    def __init__(self, bodies=None):
        self.bodies = dict(DEFAULT, **(bodies or {}))
        self.calls = []

    def __call__(self, url, params=None, headers=None):
        self.calls.append(url)
        name = next(n for n, (stat, *_rest) in E.SERIES.items() if f"/{stat}/" in url)
        body = self.bodies[name]
        return body if isinstance(body, Response) else Response(200, json.dumps(body))


class NoFetch:
    def __call__(self, *a, **k):
        raise AssertionError("키가 없으면 호출하면 안 된다")


class Cursor:
    def __init__(self, conn):
        self.conn = conn
        self._one = None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=()):
        if "insert into ingest_runs" in sql:
            self.conn.next_id += 1
            self.conn.log.append(("start", params[0], params[1], self.conn.next_id))
            self._one = (self.conn.next_id,)
        elif "update ingest_runs" in sql:
            _, status, rows, error, run_id = params
            self.conn.log.append(("finish", run_id, status, rows, error))

    def executemany(self, sql, seq):
        seq = list(seq)
        if "insert into macro_series" in sql:
            self.conn.saved.extend(seq)
            self.conn.log.append(("upsert", len(seq)))

    def fetchone(self):
        return self._one


class Conn:
    def __init__(self):
        self.log, self.saved, self.next_id = [], [], 0

    def cursor(self):
        return Cursor(self)

    def commit(self):
        self.log.append(("commit",))

    def rollback(self):
        self.log.append(("rollback",))

    def finishes(self):
        """(dataset, status, rows, error)."""
        ds = {e[3]: e[2] for e in self.log if e[0] == "start"}
        return [(ds[e[1]], e[2], e[3], e[4]) for e in self.log if e[0] == "finish"]

    def text(self):
        return "".join(str(e) for e in self.log if e[0] != "upsert")


def _run(fake, conn=None, env=ENV, **kw):
    lines = []
    s = E.run(env, fake, conn, today=TODAY, out=lines.append, sleep=NO_SLEEP, **kw)
    return s, "\n".join(lines), lines


def _assert_clean(text):
    for bad in FORBIDDEN:
        assert bad not in text


def test_missing_key_skips_without_calls_or_runs():
    conn = Conn()
    s, _, lines = _run(NoFetch(), conn, env={"DATABASE_URL": FAKE_DB})
    assert lines == ["키 없음 → 건너뜀: ecos"]
    assert conn.log == [] and s["ok"] == 0 and s["failed"] == 0


def test_success_all_series_records_runs():
    conn = Conn()
    s, text, _ = _run(Fake(), conn, days=3)
    assert s["ok"] == 4 and s["failed"] == 0 and s["rows"] == 5
    starts = [(e[1], e[2]) for e in conn.log if e[0] == "start"]
    assert starts == [("ecos", f"macro:{n}") for n in E.SERIES]
    assert conn.finishes() == [("macro:KR_BASE_RATE", "success", 2, None), ("macro:KR_KTB3Y", "success", 1, None),
                               ("macro:KR_USDKRW", "success", 1, None), ("macro:KR_CPI", "success", 1, None)]
    assert [e[0] for e in conn.log][:4] == ["start", "upsert", "finish", "commit"]
    # 저장 행: 일 계열 발표일 = 다음 날, 월 계열 = 다음 달 1일 + 14일
    saved = {(r[0], r[1]): r[2] for r in conn.saved}
    assert saved[("KR_BASE_RATE", "2024-01-10")] == "2024-01-11"
    assert saved[("KR_CPI", "2023-12-01")] == "2024-01-15"
    # 출력 기간: 일 계열은 요청 기간, 월 계열은 MONTHLY_LOOKBACK개월 넓힌 기간
    assert "ecos KR_BASE_RATE: 2건, 호출 1, 기간 20240108~20240110" in text
    assert "ecos KR_CPI: 1건, 호출 1, 기간 202310~202401" in text
    _assert_clean(text + conn.text())


def test_without_conn_counts_only():
    s, text, _ = _run(Fake(), None)
    assert s["ok"] == 4 and s["rows"] == 5
    assert text.count("(저장 안 함)") == 4
    _assert_clean(text)


def test_partial_with_dropped_counts_only():
    bad = _ok([_day("20240110", "-"), _day("20240109", ""), _day("2024-01-08", VAL_A), _day("20240108", VAL_A)])
    conn = Conn()
    _, text, _ = _run(Fake({"KR_KTB3Y": bad}), conn, series=["KR_KTB3Y"])
    assert conn.finishes() == [("macro:KR_KTB3Y", "partial", 1, "dropped_bad_value 2; dropped_bad_date 1")]
    assert "점검: dropped_bad_value 2" in text
    _assert_clean(text + conn.text())


def test_daily_zero_rows_info200_is_partial_no_rows():
    conn = Conn()
    s, text, _ = _run(Fake({"KR_USDKRW": _none()}), conn, series=["KR_USDKRW"], days=1)
    assert s["ok"] == 1 and s["partial"] == 1
    assert conn.finishes() == [("macro:KR_USDKRW", "partial", 0, "no_rows")]
    assert "ecos KR_USDKRW: 0건, 호출 1, 기간 20240110~20240110, 점검: no_rows" in text
    _assert_clean(text + conn.text())


def test_failure_does_not_block_next_series_and_hides_secrets():
    leaky = Response(401, f"bad key {FAKE_KEY} {VAL_A} {FAKE_DB}")
    conn = Conn()
    s, text, _ = _run(Fake({"KR_BASE_RATE": leaky}), conn)
    assert s["ok"] == 3 and s["failed"] == 1
    assert [e[0] for e in conn.log][:5] == ["start", "rollback", "start", "finish", "commit"]
    fin = conn.finishes()
    assert fin[0] == ("macro:KR_BASE_RATE", "failed", 0, "HttpError")
    assert [f[1] for f in fin[1:]] == ["success"] * 3
    assert "ecos KR_BASE_RATE: 실패 HttpError, 기간 20240101~20240110" in text
    _assert_clean(text + conn.text())


def test_ecos_error_keeps_code_only():
    err = {"RESULT": {"CODE": "INFO-100", "MESSAGE": f"합성메시지 인증키 {FAKE_KEY}"}}
    conn = Conn()
    _, text, _ = _run(Fake({"KR_CPI": err}), conn, series=["KR_CPI"])
    assert conn.finishes() == [("macro:KR_CPI", "failed", 0, "ecos INFO-100")]
    _assert_clean(text + conn.text())


def test_truncated_series_fails_alone_and_saves_nothing():
    class Cut(Fake):
        """KR_USDKRW만 둘째 묶음에서 INFO-200(목록이 잘림)."""

        def __call__(self, url, params=None, headers=None):
            if f"/{E.SERIES['KR_USDKRW'][0]}/" in url and "/kr/1001/" in url:
                self.calls.append(url)
                return Response(200, json.dumps(_none()))
            return super().__call__(url, params, headers)

    first_page = {"StatisticSearch": {"list_total_count": 1500, "row": [_day("20240110", VAL_B)] * 1000}}
    conn = Conn()
    s, text, _ = _run(Cut({"KR_USDKRW": first_page}), conn)
    assert s["failed"] == 1 and s["ok"] == 3
    fin = {d: (st, err) for d, st, _, err in conn.finishes()}
    assert fin["macro:KR_USDKRW"] == ("failed", "목록이 잘림")
    assert all(fin[f"macro:{n}"][0] == "success" for n in E.SERIES if n != "KR_USDKRW")
    assert all(row[0] != "KR_USDKRW" for row in conn.saved)
    _assert_clean(text + conn.text())


def test_run_rejects_bad_args():
    with pytest.raises(ValueError):
        E.run({}, NoFetch(), days=0, out=lambda s: None)
    with pytest.raises(ValueError):
        E.run({}, NoFetch(), days=4001, out=lambda s: None)
    with pytest.raises(ValueError):
        E.run({}, NoFetch(), series=["DEXKOUS"], out=lambda s: None)


def test_series_names_do_not_clash_with_fred():
    assert all(n.startswith("KR_") for n in E.SERIES)
    assert "DEXKOUS" not in E.SERIES


def test_main_without_key_skips(monkeypatch, capsys):
    for k in ("ECOS_API_KEY", "DATABASE_URL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(E, "requests_fetch", lambda: NoFetch())
    assert E.main(["--days", "3"]) == 0
    assert capsys.readouterr().out.strip() == "키 없음 → 건너뜀: ecos"


def test_main_without_db_counts_only(monkeypatch, capsys):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("ECOS_API_KEY", FAKE_KEY)
    monkeypatch.setattr(E, "requests_fetch", lambda: Fake())
    assert E.main(["--series", "KR_CPI"]) == 0
    out = capsys.readouterr().out
    assert "DATABASE_URL 없음 → 저장 없이 건수만 확인" in out and "(저장 안 함)" in out
    assert "KR_BASE_RATE" not in out
    _assert_clean(out)


def test_main_db_connect_failure_returns_1(monkeypatch, capsys):
    def boom(url):
        raise RuntimeError(f"could not connect {url}")

    monkeypatch.setitem(sys.modules, "psycopg", types.SimpleNamespace(connect=boom))
    monkeypatch.setenv("DATABASE_URL", FAKE_DB)
    monkeypatch.setenv("ECOS_API_KEY", FAKE_KEY)
    assert E.main([]) == 1
    out = capsys.readouterr()
    assert "DB 연결 실패(RuntimeError)" in out.out
    _assert_clean(out.out + out.err)


def test_main_all_failed_returns_1(monkeypatch, capsys):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("ECOS_API_KEY", FAKE_KEY)
    leaky = Response(500, f"down {FAKE_KEY}")
    monkeypatch.setattr(E, "requests_fetch", lambda: Fake({n: leaky for n in E.SERIES}))
    monkeypatch.setattr(E.time, "sleep", NO_SLEEP)  # main은 기본 sleep — 재시도가 실제로 기다리지 않게
    assert E.main([]) == 1
    _assert_clean(capsys.readouterr().out)


@pytest.mark.parametrize("bad", ["0", "4001", "x"])
def test_main_rejects_days_out_of_range(bad, capsys):
    with pytest.raises(SystemExit) as e:
        E.main(["--days", bad])
    assert e.value.code == 2


def test_main_rejects_unknown_series(capsys):
    with pytest.raises(SystemExit) as e:
        E.main(["--series", "KR_CPI,DEXKOUS"])
    assert e.value.code == 2
