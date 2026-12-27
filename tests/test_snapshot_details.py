"""상세 저장(snapshot.save_details)과 run의 상세 부분 — 가짜 연결·합성 값만(인터넷·DB 없음).

읽기·계산·저장은 실제 함수를 그대로 돌리고 연결만 흉내 낸다.
"""
import json
from datetime import date, datetime, timezone

import numpy as np
import pandas as pd
import pytest

from quant import dbconn
from quant import detail as DT
from quant import events as EV
from quant import snapshot as SN
from quant.dbconn import DbConnectError

IDX = pd.bdate_range("2025-01-02", periods=300)
DAY = IDX[-1].date()
NOW = datetime(DAY.year, DAY.month, DAY.day, 20, tzinfo=timezone.utc)
CODES = ["SPY", "TEST01", "TEST02", "TEST03"]
PAYLOAD = {"universe": [{"market": "US", "code": c} for c in CODES[1:]]}
KEYS = {"US:TEST01", "US:TEST02", "US:TEST03", "Q:spx"}
SECRET = "SECRET-TEXT US:TEST01"


class OperationalError(Exception):
    pass


def closes(k: int) -> np.ndarray:
    v = np.linspace(100 + k, 130 + k, len(IDX))
    v[250:] *= 0.8                                          # 한 번 크게 빠진 가짜 시세(사건 후보가 나오게)
    return v


PRICES = [("US", c, d.date(), float(v)) for k, c in enumerate(CODES) for d, v in zip(IDX, closes(k))]


class Cur:
    def __init__(self, conn):
        self.conn, self.out = conn, []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=()):
        c = self.conn
        c.step("favorites" if "from favorites" in sql else "brief" if "insert into daily_brief" in sql else "read")
        self.out = []
        if "from favorites" in sql:
            self.out = [(x,) for x in c.favorites]
        elif "lag(p.adj_factor)" in sql:
            self.out = []  # 분할 읽기: 분할 없음
        elif "from prices_daily" in sql:
            self.out = PRICES
        elif "insert into daily_brief" in sql:
            c.pending.append(("brief", params[0]))

    def executemany(self, sql, rows):
        self.conn.step("save")
        self.conn.pending += [("detail", k, d, json.loads(v)) for k, d, v in rows]

    def fetchall(self):
        return self.out

    def fetchone(self):
        return self.out[0] if self.out else None


class Conn:
    """psycopg 흉내: fail 단계에서 예외를 내고, lost면 그때 끊긴다. 끊긴 뒤에는 모든 문장과 rollback이 예외."""

    def __init__(self, fail=None, lost=False, favorites=("US:TEST01",), close_error=False):
        self.fail, self.lost, self.favorites, self.close_error = fail, lost, favorites, close_error
        self.closed, self.closes, self.pending, self.committed = False, 0, [], []

    def step(self, name):
        if self.closed:
            raise OperationalError(f"{SECRET} 이미 끊긴 연결")
        if name == self.fail:
            self.closed = self.lost
            raise OperationalError(f"{SECRET} {name} 실패")

    def cursor(self):
        return Cur(self)

    def commit(self):
        self.step("commit" if any(p[0] == "detail" for p in self.pending) else "commit-brief")
        self.committed += self.pending
        self.pending = []

    def rollback(self):
        if self.closed:
            raise OperationalError(f"{SECRET} 되돌리기 실패")
        self.pending = []

    def close(self):
        self.closes += 1
        self.closed = True
        if self.close_error:
            raise OperationalError(f"{SECRET} 닫기 실패")

    @property
    def details(self) -> dict:
        return {p[1]: p[3] for p in self.committed if p[0] == "detail"}


class Reconnect:
    def __init__(self, *conns):
        self.conns, self.calls = list(conns), 0

    def __call__(self):
        self.calls += 1
        c = self.conns.pop(0)
        if isinstance(c, Exception):
            raise c
        return c


def go(conn, reconnect=None) -> list[str]:
    lines: list[str] = []
    SN.save_details(conn, PAYLOAD, DAY, reconnect=reconnect, out=lines.append)
    text = "\n".join(lines)
    assert "SECRET-TEXT" not in text and "US:TEST01" not in text and "TEST0" not in text
    return lines


def warns(lines) -> list[str]:
    return [x for x in lines if x.startswith("::warning")]


FAILED = ["::warning title=상세 실패::OperationalError", "상세 실패: OperationalError"]
OK_LINE = "상세: 4개 (즐겨찾기 종목 사건 후보 1종목)"
UNKNOWN_FAV = "::warning title=즐겨찾기 못 읽음::이전 사건 후보를 그대로 둠"


@pytest.fixture
def keeps(monkeypatch):
    """DT.save에 넘어간 keep_events 값."""
    seen, real = [], DT.save

    def save(conn, details, day, keep_events=False):
        seen.append(keep_events)
        return real(conn, details, day, keep_events=keep_events)
    monkeypatch.setattr(DT, "save", save)
    return seen


# ---------------------------------------------------------------- 정상

def test_all_ok_has_no_warning(keeps):
    conn, again = Conn(), Reconnect()
    lines = go(conn, again)
    assert set(conn.details) == KEYS and {p[2] for p in conn.committed} == {DAY}
    assert conn.details["US:TEST01"]["events"] and "events" not in conn.details["US:TEST02"]
    assert warns(lines) == [] and len(lines) == 2 and lines[0] == OK_LINE
    assert lines[1].startswith("큰 변동일 후보(1년, 2배/2.5배/3배): spx ")
    assert keeps == [False] and again.calls == 0 and conn.closes == 0     # 받은 연결은 부른 쪽이 닫는다


def test_empty_favorites_is_not_unknown(keeps):
    lines = go(Conn(favorites=()))
    assert keeps == [False] and warns(lines) == [] and lines[0] == "상세: 4개 (즐겨찾기 종목 사건 후보 0종목)"


# ---------------------------------------------------------------- 끊김·재연결

def test_lost_connection_reconnects_once_and_closes():
    first, second = Conn(fail="save", lost=True), Conn()
    again = Reconnect(second)
    lines = go(first, again)
    assert again.calls == 1 and first.details == {} and set(second.details) == KEYS
    assert second.closes == 1 and warns(lines) == [] and lines[0] == OK_LINE and len(lines) == 2


def test_lost_at_commit_saves_again_once():
    first, second = Conn(fail="commit", lost=True), Conn()
    again = Reconnect(second)
    lines = go(first, again)
    assert again.calls == 1 and set(second.details) == KEYS and warns(lines) == []


def test_second_failure_does_not_reconnect_again():
    second = Conn(fail="read", lost=True)
    again = Reconnect(second, Conn())
    assert go(Conn(fail="read", lost=True), again) == FAILED
    assert again.calls == 1 and second.closes == 1


@pytest.mark.parametrize("fail", ["read", "save", "commit"])
def test_healthy_connection_failure_is_not_retried(fail):
    conn, again = Conn(fail=fail), Reconnect(Conn())
    assert go(conn, again) == FAILED
    assert again.calls == 0 and conn.details == {} and conn.pending == []


@pytest.mark.parametrize("fail,kind", [("read", "OperationalError"), ("favorites", "ConnectionError"), ("save", "OperationalError")])
def test_lost_without_reconnect_only_logs(fail, kind):
    assert go(Conn(fail=fail, lost=True)) == [f"::warning title=상세 실패::{kind}", f"상세 실패: {kind}"]   # 끊긴 까닭의 종류가 남는다


def test_lost_while_reading_favorites_reconnects(keeps):
    second = Conn()
    again = Reconnect(second)
    lines = go(Conn(fail="favorites", lost=True), again)
    assert again.calls == 1 and keeps == [False] and warns(lines) == []
    assert second.details["US:TEST01"]["events"] and second.closes == 1


def test_reconnect_error_is_logged_once():
    again = Reconnect(DbConnectError(f"DB 연결 실패({SECRET})"), Conn())
    lines = go(Conn(fail="read", lost=True), again)
    assert again.calls == 1 and lines == ["::warning title=상세 실패::DbConnectError", "상세 실패: DbConnectError"]


def test_close_error_after_save_is_ignored():
    second = Conn(close_error=True)
    lines = go(Conn(fail="read", lost=True), Reconnect(second))
    assert set(second.details) == KEYS and warns(lines) == []


# ---------------------------------------------------------------- 즐겨찾기 모름

def test_unknown_favorites_keeps_old_events(keeps):
    conn, again = Conn(fail="favorites"), Reconnect(Conn())
    lines = go(conn, again)
    assert keeps == [True] and warns(lines) == [UNKNOWN_FAV] and again.calls == 0
    assert set(conn.details) == KEYS and not any("events" in v for k, v in conn.details.items() if not k.startswith("Q:"))
    assert "events" in conn.details["Q:spx"]


def test_unknown_favorites_on_second_connection(keeps):
    second = Conn(fail="favorites")
    lines = go(Conn(fail="read", lost=True), Reconnect(second))
    assert keeps == [True] and warns(lines) == [UNKNOWN_FAV] and set(second.details) == KEYS


# ---------------------------------------------------------------- 일부 실패·로그

def fail_stats(monkeypatch, errors: dict):
    """종목 코드 → 예외. 나머지 종목은 실제 계산."""
    real = DT.price_stats
    by_first = {float(closes(CODES.index(c))[0]): e for c, e in errors.items()}

    def stats(s, bench=None):
        e = by_first.get(float(s.iloc[0]))
        if e:
            raise e(SECRET)
        return real(s, bench)
    monkeypatch.setattr(DT, "price_stats", stats)


def test_partial_failure_saves_rest_and_counts_kinds(monkeypatch):
    fail_stats(monkeypatch, {"TEST01": KeyError, "TEST02": ValueError, "TEST03": KeyError})
    conn = Conn()
    lines = go(conn)
    assert set(conn.details) == {"Q:spx"}
    assert warns(lines) == ["::warning title=상세 일부 실패::3개(KeyError 2, ValueError 1)"]
    assert lines[0] == "상세: 1개 (즐겨찾기 종목 사건 후보 0종목)" and len(lines) == 3


def test_every_key_failed_saves_nothing_new(monkeypatch):
    def boom(*_a):
        raise TypeError(SECRET)
    monkeypatch.setattr(DT, "weekly_chart", boom)
    conn = Conn()
    lines = go(conn)
    assert conn.details == {} and lines[0].startswith("상세: 0개")
    assert warns(lines) == ["::warning title=상세 일부 실패::4개(TypeError 4)"]


def test_logs_never_contain_error_text_or_keys(monkeypatch):
    """예외 문구마다 SECRET(비밀 문구 + 종목 키)이 들어 있다. go가 출력에 없는지 본다."""
    fail_stats(monkeypatch, {"TEST01": KeyError})
    assert "::warning title=상세 일부 실패::1개(KeyError 1)" in go(Conn(fail="favorites"))
    for step in ("read", "favorites", "save", "commit"):
        assert go(Conn(fail=step, lost=True), Reconnect(Conn(fail="read"))) == FAILED


def test_count_line_failure_is_only_a_warning(monkeypatch):
    def boom(_c):
        raise ZeroDivisionError(SECRET)
    monkeypatch.setattr(EV, "count_line", boom)
    conn, again = Conn(), Reconnect(Conn())
    lines = go(conn, again)
    assert lines == [OK_LINE, "::warning title=사건 개수 줄 실패::ZeroDivisionError"]
    assert set(conn.details) == KEYS and again.calls == 0


# ---------------------------------------------------------------- run·main

@pytest.fixture
def run(monkeypatch):
    us = pd.DataFrame({c: closes(k) for k, c in enumerate([*CODES, "XLK", "AAPL", "EWJ"])}, index=IDX)
    monkeypatch.setattr(SN, "load_from_db", lambda c: (us, {}, []))
    monkeypatch.setattr(SN, "load_kr_picked", lambda c: (pd.DataFrame(), {}, {}, {}))

    def _run(conn, **kw):
        lines: list[str] = []
        code = SN.run(conn, now=NOW, out=lines.append, **kw)
        assert "SECRET-TEXT" not in "\n".join(lines)
        assert ("brief", DAY) in conn.committed              # 홈 요약은 상세와 상관없이 이미 저장됨
        return code, lines
    return _run


def details_fail(monkeypatch, lost):
    """요약을 저장한 뒤 상세를 읽는 때에만 실패하는 연결."""
    conn, real = Conn(lost=lost), DT.load_inputs

    def load(c, codes):
        if c is conn:
            c.fail = "read"
        return real(c, codes)
    monkeypatch.setattr(DT, "load_inputs", load)
    return conn


def test_run_saves_details_with_day(run):
    conn = Conn()
    code, lines = run(conn)
    assert code == 0 and "Q:spx" in conn.details and any(x.startswith("상세: ") for x in lines)
    assert not any("상세" in w for w in warns(lines))


def test_run_keeps_brief_when_detail_fails(run, monkeypatch):
    conn, again = details_fail(monkeypatch, lost=False), Reconnect(Conn())
    code, lines = run(conn, reconnect=again)
    assert code == 0 and conn.details == {} and lines[-2:] == FAILED and again.calls == 0


def test_run_keeps_brief_when_reconnect_fails(run, monkeypatch):
    again = Reconnect(DbConnectError(SECRET))
    code, lines = run(details_fail(monkeypatch, lost=True), reconnect=again)
    assert code == 0 and again.calls == 1 and lines[-2:] == ["::warning title=상세 실패::DbConnectError", "상세 실패: DbConnectError"]


def test_main_passes_reconnect(monkeypatch):
    class Ctx:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    urls, got = [], {}
    monkeypatch.setenv("DATABASE_URL", "postgres://FAKE.invalid/fakedb")
    monkeypatch.setattr(dbconn, "connect", lambda url: urls.append(url) or Ctx())
    monkeypatch.setattr(SN, "run", lambda conn, reconnect=None: got.update(reconnect=reconnect) or 0)
    assert SN.main() == 0 and len(urls) == 1
    assert isinstance(got["reconnect"](), Ctx) and urls == ["postgres://FAKE.invalid/fakedb"] * 2
