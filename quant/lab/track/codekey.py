"""코드 지문(규칙 8 (22)): 관문·예측 저장·판 합치기가 '같은 코드'인지 가리는 값. 문서·화면만 바뀐 머지에는 그대로다."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path


def _raise(e):
    raise e


def code_key(root=None) -> str:
    """quant/ 아래 모든 .py(__pycache__ 제외)와 requirements.txt의 경로·길이·내용을 해시한 'src-' + 16진수 12자. root 기본값은 저장소 맨 위.

    .py가 하나도 없음·requirements.txt 없음·읽기 실패는 예외다(모름을 같은 코드로 치지 않는다).
    한계: requirements.txt의 글자(버전 범위)만 보고 실제 설치된 라이브러리 버전은 보지 않는다
    → 설치 버전이 바뀐 날은 지문이 같아도 관문(TK_GATES)부터 다시 돌린다."""
    root = Path(__file__).resolve().parents[3] if root is None else Path(root)
    rels = []
    for d, dirs, files in os.walk(root / "quant", onerror=_raise, followlinks=True):      # onerror: 못 여는 폴더를 조용히 건너뛰지 않는다
        dirs[:] = [x for x in dirs if x != "__pycache__"]
        rels += [(Path(d) / f).relative_to(root).as_posix() for f in files if f.endswith(".py")]
    if not rels:
        raise ValueError("quant 아래 .py 없음")
    h = hashlib.sha256()
    for rel in sorted([*rels, "requirements.txt"]):
        data = (root / rel).read_bytes()
        h.update(f"{rel}\0{len(data)}\0".encode())
        h.update(data)
    return "src-" + h.hexdigest()[:12]
