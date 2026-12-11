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
