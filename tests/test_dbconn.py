"""quant/dbconn.py: DB 접속 실패 때 종류만 남기는지 (인터넷·DB 없이 가짜 연결 함수만 씀)."""
from __future__ import annotations

import traceback
from pathlib import Path

import pytest

from quant import dbconn
from quant.dbconn import DbConnectError

ROOT = Path(__file__).resolve().parent.parent
FAKE_URL = "postgres://FAKEUSER:FAKEPASS@FAKE-HOST.invalid/fakedb"


class FakeOperationalError(Exception):
    pass


def failing(url: str):
    raise FakeOperationalError('connection to server at "FAKE-HOST.invalid" failed for user "FAKEUSER"')


def test_failure_keeps_only_kind():
    with pytest.raises(DbConnectError) as ei:
        dbconn.connect(FAKE_URL, connector=failing)
    e = ei.value
    msg = str(e)
    assert msg == "DB 연결 실패(FakeOperationalError)"
    for bad in ("FAKE-HOST", "FAKEUSER", "FAKEPASS", "postgres://"):
        assert bad not in msg
    assert e.__cause__ is None
    assert e.__suppress_context__ is True
    assert isinstance(e, RuntimeError)


def test_traceback_has_no_host_or_user():
    with pytest.raises(DbConnectError) as ei:
        dbconn.connect(FAKE_URL, connector=failing)
    text = "".join(traceback.format_exception(ei.value))
    for bad in ("FAKE-HOST", "FAKEUSER", "FAKEPASS"):
        assert bad not in text


def test_success_returns_same_object():
    sentinel = object()
    seen = []

    def ok(url: str):
        seen.append(url)
        return sentinel

    assert dbconn.connect(FAKE_URL, connector=ok) is sentinel
    assert seen == [FAKE_URL]


@pytest.mark.parametrize("url", ["", None])
def test_empty_url_is_value_error(url):
    with pytest.raises(ValueError, match="DATABASE_URL 없음"):
        dbconn.connect(url, connector=failing)


@pytest.mark.parametrize("rel", ["quant/ingest/run.py", "quant/snapshot.py"])
def test_daily_commands_use_dbconn(rel):
    src = (ROOT / rel).read_text(encoding="utf-8")
    assert "psycopg.connect(" not in src
    assert "dbconn" in src
