"""DB 접속을 열고, 실패하면 예외 종류만 남긴다.

공개 Actions 로그에 접속 오류 원문(호스트·사용자 이름·접속 주소)이 나오지 않게
원래 예외 연결을 끊고(`from None`) 'DB 연결 실패(<예외 클래스 이름>)'만 남긴다.
"""
from __future__ import annotations

from typing import Any, Callable


class DbConnectError(RuntimeError):
    """DB 접속 실패. 메시지에는 원래 예외의 클래스 이름만 있다."""


def connect(url: str | None, connector: Callable[[str], Any] | None = None) -> Any:
    """url로 접속한 연결 객체를 그대로 돌려준다(with 문에 쓸 수 있음).

    connector가 없으면 psycopg.connect를 쓴다(늦게 import).
    """
    if not url:
        raise ValueError("DATABASE_URL 없음")
    if connector is None:
        import psycopg

        connector = psycopg.connect
    try:
        return connector(url)
    except Exception as e:  # noqa: BLE001 — 종류만 남기고 원문은 버린다
        kind = type(e).__name__
    raise DbConnectError(f"DB 연결 실패({kind})") from None


CONNECT_SEC = 20            # limited: 접속을 기다리는 초
STATEMENT_SEC = 60          # limited: 문장 하나의 최대 초


def limit_statement(conn: Any) -> None:
    """지금 트랜잭션에만 문장 시간 제한을 건다. set local이라 커밋·되돌리기로 풀린다(풀러를 거쳐도 다른 일의 연결에 남지 않게) — 커밋한 뒤에는 다시 부른다."""
    with conn.cursor() as cur:
        cur.execute(f"set local statement_timeout = '{STATEMENT_SEC}s'")


def limited(url: str) -> Any:
    """접속·응답·문장마다 시간 제한이 있는 연결. connect(url, connector=limited)로만 쓴다(오류 원문은 connect가 종류만 남긴다)."""
    import psycopg

    conn = psycopg.connect(url, connect_timeout=CONNECT_SEC, keepalives=1, keepalives_idle=20, keepalives_interval=10, keepalives_count=3, tcp_user_timeout=60000)
    try:
        limit_statement(conn)
    except Exception:
        try:
            conn.close()
        except Exception:  # noqa: BLE001 — 닫기 실패가 처음 예외를 가리지 않게
            pass
        raise
    return conn


def is_lost(conn: Any) -> bool:
    """연결이 끊겨 다시 쓸 수 없는지(psycopg 3의 closed·broken).

    Neon 무료 DB는 5분쯤 요청이 없으면 잠들며 열어 둔 연결을 끊는다
    (12/13 수집 실패: 공시 수집이 5분 넘게 걸린 뒤 'SSL connection has been closed unexpectedly').
    """
    return bool(getattr(conn, "closed", False) or getattr(conn, "broken", False))
