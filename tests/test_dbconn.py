"""quant/dbconn.py: DB 접속 실패 때 종류만 남기는지 (인터넷·DB 없이 가짜 연결 함수만 씀)."""
from __future__ import annotations

import ast
import sys
import traceback
from pathlib import Path

import psycopg
import pytest

from quant import dbconn
from quant.dbconn import DbConnectError
from quant.kr import run as KR
from quant.lab import cli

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


# ---------------------------------------------------------------- 시간 제한이 있는 연결(추세선 돌파 확인만 씀)

class LimitConn:
    """보낸 문장과 닫힘을 적는 가짜 연결. fail = 문장이 실패."""

    def __init__(self, fail=False, close_fails=False):
        self.sent, self.closed, self.fail, self.close_fails = [], False, fail, close_fails

    def cursor(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        if self.fail:
            failing(FAKE_URL)
        self.sent.append(sql)

    def close(self):
        self.closed = True
        if self.close_fails:
            raise ValueError("닫기 실패(가짜)")


def test_limited_sets_time_limits(monkeypatch):
    conn, calls = LimitConn(), []
    monkeypatch.setattr(psycopg, "connect", lambda *a, **k: calls.append((a, k)) or conn)
    assert dbconn.connect(FAKE_URL, connector=dbconn.limited) is conn
    assert calls == [((FAKE_URL,), dict(connect_timeout=20, keepalives=1, keepalives_idle=20, keepalives_interval=10, keepalives_count=3, tcp_user_timeout=60000))]
    assert conn.sent == ["set local statement_timeout = '60s'"] and not conn.closed and (dbconn.CONNECT_SEC, dbconn.STATEMENT_SEC) == (20, 60)


@pytest.mark.parametrize("close_fails", [False, True])
def test_limited_closes_when_the_limit_fails(monkeypatch, close_fails):
    conn = LimitConn(fail=True, close_fails=close_fails)
    monkeypatch.setattr(psycopg, "connect", lambda *a, **k: conn)
    with pytest.raises(DbConnectError) as ei:
        dbconn.connect(FAKE_URL, connector=dbconn.limited)
    text = "".join(traceback.format_exception(ei.value))
    assert conn.closed and str(ei.value) == "DB 연결 실패(FakeOperationalError)" and not [x for x in ("FAKE-HOST", "FAKEUSER") if x in text]


def test_default_connection_is_unchanged(monkeypatch):
    """connector를 주지 않으면 psycopg.connect(url)만 부른다: 다른 인자도 추가 문장도 없음. fresh_conn은 받은 connector를 그대로 넘긴다."""
    conn, calls = LimitConn(), []
    monkeypatch.setattr(psycopg, "connect", lambda *a, **k: calls.append((a, k)) or conn)
    monkeypatch.setenv("DATABASE_URL", FAKE_URL)
    assert dbconn.connect(FAKE_URL) is conn and KR.fresh_conn(None) is conn and KR.fresh_conn(RealLikeConn()) is conn
    assert calls == [((FAKE_URL,), {})] * 3 and conn.sent == []
    assert KR.fresh_conn(None, connector=lambda url: ("다른 접속", url)) == ("다른 접속", FAKE_URL) and len(calls) == 3


def test_only_breakout_confirm_limits_the_connection():
    """다시 열기를 부르는 곳: borun은 도우미 하나로 모두 dbconn.limited, 다른 실행기(run·mixrun·gates)는 접속 함수를 주지 않는다."""
    seen = {}
    for name in ("borun", "mixrun", "run", "gates", "bogates"):
        for n in ast.walk(ast.parse((ROOT / f"quant/lab/track/{name}.py").read_text(encoding="utf-8"))):
            if isinstance(n, ast.Call) and (n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "")) in ("_reopen", "fresh_conn"):
                seen.setdefault(name, []).append(ast.unparse(n))
    assert seen["borun"] == ["TR._reopen(conn, log, connector=dbconn.limited)"]
    assert set(seen["mixrun"]) == set(seen["gates"]) == {"TR._reopen(conn, log)"} and len(seen["mixrun"]) == 3 and "bogates" not in seen
    assert sorted(set(seen["run"])) == ["KR.fresh_conn(conn)", "KR.fresh_conn(conn, connector=connector)", "_reopen(conn, log)"]


@pytest.mark.parametrize("rel", ["quant/ingest/run.py", "quant/snapshot.py"])
def test_daily_commands_use_dbconn(rel):
    src = (ROOT / rel).read_text(encoding="utf-8")
    assert "psycopg.connect(" not in src
    assert "dbconn" in src


# ---------------------------------------------------------------- 새 위반 막기: quant/ 의 모든 접속은 dbconn 을 쓰거나 종류만 찍게 감싼다

EXEMPT = "quant/dbconn.py"
# 처리기 안에 있으면 예외 원문을 내는 이름(traceback·sys·logging 의 것). 별명 import 는 원래 이름으로 풀어서 본다.
RAW_OUTPUT = {"print_exc", "format_exc", "print_exception", "format_exception", "exception", "exc_info"}
LATER = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.GeneratorExp)   # 안의 코드가 나중에 실행돼 바깥 try 가 못 잡는 자리


def _inside(stmts: list, node: ast.AST) -> bool:
    return any(node is n for s in stmts for n in ast.walk(s))


def _handler_leaks(h: ast.ExceptHandler, parent: dict, origin: dict) -> bool:
    """처리기가 예외 원문을 낼 수 있는지. 예외 이름은 type(e) 의 인자로만 쓸 수 있다."""
    names = {n.name for n in ast.walk(h) if isinstance(n, ast.ExceptHandler) and n.name}
    for n in ast.walk(h):
        if isinstance(n, ast.Raise):
            return True
        if isinstance(n, ast.Name) and n.id in names:
            c = parent[n]
            if not (isinstance(c, ast.Call) and isinstance(c.func, ast.Name) and c.func.id == "type" and c.args == [n] and not c.keywords):
                return True
        if (isinstance(n, ast.Attribute) and n.attr in RAW_OUTPUT) or (isinstance(n, ast.Name) and origin.get(n.id, n.id) in RAW_OUTPUT):
            return True
        if isinstance(n, ast.keyword) and n.arg == "exc_info" and not (isinstance(n.value, ast.Constant) and not n.value.value):
            return True
    return False


def _wrapped(use: ast.AST, parent: dict, origin: dict) -> bool:
    """접속 '호출'이 try 본문 안에 있고, 그 (가장 가까운) try 가 except Exception 으로 받아 종류만 남기는지."""
    call = parent.get(use)
    if not (isinstance(call, ast.Call) and call.func is use):
        return False                                            # 대입·인자로 넘기기: 어디서 불릴지 모른다
    n = parent.get(call)
    while n is not None and not isinstance(n, LATER):
        if isinstance(n, (ast.Try, ast.TryStar)) and _inside(n.body, call):
            return (isinstance(n, ast.Try) and any(isinstance(h.type, ast.Name) and h.type.id == "Exception" for h in n.handlers)
                    and not any(_handler_leaks(h, parent, origin) for h in n.handlers))
        n = parent.get(n)
    return False


def raw_connect_problems(src: str, rel: str) -> list[str]:
    """소스에서 접속 오류 원문이 로그에 나올 수 있는 psycopg 의 connect 사용을 찾는다. 빈 목록이면 통과.

    위반: quant/dbconn.py 가 아닌 파일에서 psycopg 의 connect 를 쓰는 것(부르지 않는 속성 참조도 위반).
    허용은 하나뿐: 호출이 try 본문 안에 있고, 그 try 에 except Exception 이 있으며, 모든 처리기가 raise 를 하지 않고,
    잡은 예외 이름을 type(e) 의 인자로만 쓰고, 원문을 내는 이름(RAW_OUTPUT)·exc_info=True 를 쓰지 않는 경우.
    구문 오류는 문제로 센다(모름을 통과로 치지 않음).

    지원하는 모양: import psycopg 뒤 psycopg.connect, import psycopg as 별명 뒤 별명.connect,
    from psycopg import connect(별명 포함). 이름의 범위(함수·모듈)는 나누지 않고 파일 전체로 본다.
    지원하지 않는 모양: getattr·importlib 로 부르기, psycopg_pool, psycopg.Connection.connect,
    처리기가 다른 함수를 불러 그 안에서 원문을 내는 것, 모듈을 다른 변수에 담아 부르기(p = psycopg).
    """
    try:
        tree = ast.parse(src)
    except (SyntaxError, ValueError, RecursionError) as e:
        return [f"{rel}: 읽지 못함({type(e).__name__})"]
    if rel == EXEMPT:
        return []
    modules, funcs, origin = set(), set(), {}
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                if a.name == "psycopg" or (a.name.startswith("psycopg.") and not a.asname):
                    modules.add(a.asname or "psycopg")
        elif isinstance(n, ast.ImportFrom):
            for a in n.names:
                origin[a.asname or a.name] = a.name
                if n.module == "psycopg" and n.level == 0 and a.name == "connect":
                    funcs.add(a.asname or a.name)
    parent = {c: n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}
    lines = []
    for n in ast.walk(tree):
        is_attr = isinstance(n, ast.Attribute) and n.attr == "connect" and isinstance(n.value, ast.Name) and n.value.id in modules
        is_name = isinstance(n, ast.Name) and n.id in funcs
        if (is_attr or is_name) and not _wrapped(n, parent, origin):
            lines.append(n.lineno)
    return [f"{rel}:{ln}: psycopg connect 를 감싸지 않음 — quant/dbconn.py 의 connect 를 쓴다" for ln in sorted(lines)]


def scan_quant(root: Path) -> tuple[list[str], list[str]]:
    """root/quant 아래 모든 .py 를 훑어 (훑은 상대 경로, 문제 목록). 읽지 못한 파일도 문제로 센다."""
    seen, problems = [], []
    for p in sorted((root / "quant").rglob("*.py")):
        rel = p.relative_to(root).as_posix()
        seen.append(rel)
        try:
            src = p.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as e:
            problems.append(f"{rel}: 읽지 못함({type(e).__name__})")
            continue
        problems += raw_connect_problems(src, rel)
    return seen, problems


def test_no_raw_psycopg_connect_in_quant():
    seen, problems = scan_quant(ROOT)
    assert {"quant/kr/run.py", "quant/brief/run.py", "quant/lab/cli.py"} <= set(seen)
    assert problems == []


def wrapped(handlers: str, head: str = "import psycopg", call: str = "conn = psycopg.connect(url)") -> str:
    return f"{head}\nimport logging, sys, traceback\ndef main(url, log=logging):\n    try:\n        {call}\n{handlers}\n    return 0\n"


GOOD = "    except Exception as e:\n        print(f'DB 연결 실패({type(e).__name__})')\n        return 1"


def handler(line: str) -> str:
    return wrapped(f"    except Exception as e:\n        {line}\n        return 1")


VIOLATIONS = {
    "감싸지 않음": "import psycopg\nconn = psycopg.connect(url)\n",
    "with 문": "import psycopg\nwith psycopg.connect(url) as conn:\n    pass\n",
    "모듈 별명": "import psycopg as pg\nconn = pg.connect(url)\n",
    "from import": "from psycopg import connect\nconn = connect(url)\n",
    "from import 별명": "from psycopg import connect as c\nconn = c(url)\n",
    "하위 모듈 import": "import psycopg.rows\nconn = psycopg.connect(url)\n",
    "대입": "import psycopg\nconnector = psycopg.connect\n",
    "감싼 try 안의 대입": wrapped(GOOD, call="connector = psycopg.connect"),
    "f-문자열로 e": handler("print(f'실패 {e}')"),
    "str(e)": handler("print(str(e))"),
    "repr(e)": handler("print(repr(e))"),
    "type 의 다른 인자": handler("print(type('X', (), {'e': e}))"),
    "안쪽 처리기의 e2": handler("\n        ".join(["try:", "    log.close()", "except Exception as e2:", "    print(e2)"])),
    "traceback.print_exc": handler("traceback.print_exc()"),
    "traceback.format_exc": handler("print(traceback.format_exc())"),
    "from traceback 별명": wrapped("    except Exception:\n        show()", head="import psycopg\nfrom traceback import print_exc as show"),
    "logging.exception": handler("logging.exception('실패')"),
    "sys.exc_info": handler("print(sys.exc_info())"),
    "exc_info=True": handler("log.error('실패', exc_info=True)"),
    "raise": handler("raise"),
    "다른 예외로 raise": handler("raise RuntimeError('실패')"),
    "좁은 예외만": wrapped("    except psycopg.OperationalError as e:\n        print(type(e).__name__)"),
    "좁은 내장 예외만": wrapped("    except OSError as e:\n        print(type(e).__name__)"),
    "넓은 예외 앞의 새는 처리기": wrapped("    except psycopg.OperationalError as e:\n        print(e)\n" + GOOD),
    "try/finally 만": wrapped("    finally:\n        print('끝')"),
    "안쪽 좁은 try": wrapped(GOOD, call="\n        ".join(["try:", "    psycopg.connect(url)", "except ValueError as e:", "    print(e)"])),
    "처리기 안의 접속": wrapped("    except Exception:\n        psycopg.connect(url)", call="url.strip()"),
    "else 안의 접속": wrapped(GOOD + "\n    else:\n        psycopg.connect(url)", call="url.strip()"),
    "finally 안의 접속": wrapped(GOOD + "\n    finally:\n        psycopg.connect(url)", call="url.strip()"),
    "try 안 lambda": wrapped(GOOD, call="later = lambda: psycopg.connect(url)"),
    "try 안 함수": wrapped(GOOD, call="def later(): return psycopg.connect(url)"),
    "except*": wrapped("    except* Exception as e:\n        print(type(e).__name__)"),
    "구문 오류": "def (:\n",
}


@pytest.mark.parametrize("name", list(VIOLATIONS))
def test_raw_connect_violations(name):
    if name != "구문 오류":
        ast.parse(VIOLATIONS[name])                             # 사례 자체가 깨져서 위반으로 나온 것이 아님
    problems = raw_connect_problems(VIOLATIONS[name], "quant/fake.py")
    assert len(problems) == 1 and problems[0].startswith("quant/fake.py")
    assert ("읽지 못함" in problems[0]) == (name == "구문 오류")


ALLOWED = {
    "빈 소스": "",
    "종류만 찍고 return 1": wrapped(GOOD),
    "import 가 try 안": "def main(url):\n    try:\n        import psycopg\n        conn = psycopg.connect(url)\n" + GOOD + "\n",
    "이름 없는 처리기": wrapped("    except Exception:\n        print('DB 연결 실패')"),
    "좁은 처리기도 종류만": wrapped("    except psycopg.OperationalError as e:\n        print(type(e).__name__)\n" + GOOD),
    "exc_info=False": handler("log.error('실패', exc_info=False)"),
    "from import 도 감싸면": wrapped(GOOD, head="from psycopg import connect as c", call="conn = c(url)"),
    "주석·문자열": "import psycopg\n# psycopg.connect(url)\nTEXT = 'psycopg.connect(url)'\n",
    "dbconn 사용": "from quant import dbconn\nconn = dbconn.connect(url)\n",
    "다른 모듈의 connect": "import sqlite3\nconn = sqlite3.connect('x')\n",
}


@pytest.mark.parametrize("name", list(ALLOWED))
def test_raw_connect_allowed(name):
    assert raw_connect_problems(ALLOWED[name], "quant/fake.py") == []


def test_raw_connect_reports_every_line():
    src = "import psycopg\na = psycopg.connect(url)\nb = 1\nc = psycopg.connect(url)\n"
    assert [p.split(":")[1] for p in raw_connect_problems(src, "quant/fake.py")] == ["2", "4"]


def test_only_dbconn_file_is_exempt():
    src = VIOLATIONS["대입"]
    assert raw_connect_problems(src, "quant/dbconn.py") == []
    assert len(raw_connect_problems(src, "quant/kr/dbconn.py")) == 1
    assert len(raw_connect_problems("def (:\n", "quant/dbconn.py")) == 1


def test_scan_reports_unreadable_file(tmp_path):
    (tmp_path / "quant" / "sub").mkdir(parents=True)
    (tmp_path / "quant" / "sub" / "bad.py").write_bytes(b"x = '\xff\xfe'\n")
    (tmp_path / "quant" / "ok.py").write_text("x = 1\n", encoding="utf-8")
    seen, problems = scan_quant(tmp_path)
    assert seen == ["quant/ok.py", "quant/sub/bad.py"]
    assert problems == ["quant/sub/bad.py: 읽지 못함(UnicodeDecodeError)"]


# ---------------------------------------------------------------- 실제 진입점: 접속 실패 때 원문이 트레이스백에 없다

def _fresh(tmp_path):
    return KR.fresh_conn(None)


def _kr_main(tmp_path):
    return KR.main()


def _lab_main(tmp_path):
    return cli.main()


@pytest.mark.parametrize("call, argv", [
    (_fresh, []),
    (_kr_main, ["--mode", "run", "--ids", "TK_RULE_1"]),
    (_lab_main, ["buy_and_hold"]),
], ids=["fresh_conn", "kr_run_main", "lab_cli_main"])
def test_entrypoints_hide_connect_error(monkeypatch, tmp_path, call, argv):
    monkeypatch.setattr(psycopg, "connect", failing)
    monkeypatch.setenv("DATABASE_URL", FAKE_URL)
    monkeypatch.setattr(KR, "configured", lambda: True)
    monkeypatch.setattr(KR, "R2", lambda: "store")
    if call is _kr_main:
        argv = [*argv, "--out", str(tmp_path)]
    monkeypatch.setattr(sys, "argv", ["x", *argv])
    with pytest.raises(DbConnectError) as ei:
        call(tmp_path)
    text = "".join(traceback.format_exception(ei.value))
    assert "DB 연결 실패(FakeOperationalError)" in text
    for bad in ("FAKE-HOST", "FAKEUSER", "FAKEPASS", "postgres://"):
        assert bad not in text


class RealLikeConn:
    """psycopg 연결처럼 pgconn 이 있는 가짜."""
    pgconn = object()

    def __init__(self, close_fails: bool = False):
        self.closed, self.close_fails = False, close_fails

    def close(self):
        self.closed = True
        if self.close_fails:
            raise FakeOperationalError("close")


@pytest.mark.parametrize("url", [None, "", FAKE_URL], ids=["no_url", "empty_url", "fake_url"])
def test_fresh_conn_returns_same_without_connecting(monkeypatch, url):
    calls = []
    monkeypatch.setattr(psycopg, "connect", lambda u: calls.append(u))
    if url is None:
        monkeypatch.delenv("DATABASE_URL", raising=False)
    else:
        monkeypatch.setenv("DATABASE_URL", url)
    fake = object()                                             # pgconn 없음
    assert KR.fresh_conn(fake) is fake
    if not url:                                                 # 주소가 없으면 실제 연결 모양이어도 닫지 않고 그대로
        real = RealLikeConn()
        assert KR.fresh_conn(real) is real and real.closed is False
        assert KR.fresh_conn(None) is None
    assert calls == []


@pytest.mark.parametrize("close_fails", [False, True])
def test_fresh_conn_closes_old_then_reconnects(monkeypatch, close_fails):
    old, new, calls = RealLikeConn(close_fails), object(), []
    monkeypatch.setattr(psycopg, "connect", lambda u: calls.append((u, old.closed)) or new)
    monkeypatch.setenv("DATABASE_URL", FAKE_URL)
    assert KR.fresh_conn(old) is new
    assert calls == [(FAKE_URL, True)]


def test_fresh_conn_second_failure_is_not_old_conn(monkeypatch):
    first = RealLikeConn()
    monkeypatch.setattr(psycopg, "connect", lambda u: first)
    monkeypatch.setenv("DATABASE_URL", FAKE_URL)
    assert KR.fresh_conn(None) is first
    monkeypatch.setattr(psycopg, "connect", failing)
    with pytest.raises(DbConnectError):
        KR.fresh_conn(first)
