"""테스트는 진짜로 쉬지 않는다 (2026-12-12).

수집 코드는 429·5xx·JSON 아닌 응답이 오면 3초·6초씩 쉬고 다시 묻는다(quant/ingest/http.py 등).
가짜 응답으로 그 길을 시험하는 테스트가 sleep을 따로 넘기지 않으면 진짜로 쉬어서,
CI 테스트가 54초(테스트 4개)를 그냥 기다렸다. 그래서 모든 테스트에서 time.sleep을 '쉰 척'으로 바꾼다.

- 이 파일은 테스트 파일보다 먼저 읽히므로, quant 모듈의 `sleep=time.sleep` 기본값도 이 가짜를 가리킨다.
- 쉰 시간은 SLEPT에 더해 둔다(필요하면 테스트가 읽음). 테스트가 monkeypatch로 다른 sleep을 끼우면 그쪽이 우선이다.
- 재발 방지: tests/test_no_real_sleep.py가 이 바꿔치기가 살아 있는지, 수집 코드의 기본값까지 닿았는지 확인한다.
"""
import time

REAL_SLEEP = time.sleep
SLEPT = {"seconds": 0.0}


def _no_sleep(seconds):
    SLEPT["seconds"] += float(seconds)


_no_sleep.is_test_fake = True
time.sleep = _no_sleep


# ---------------------------------------------------------------------------
# CI 나눠 돌리기 (2026-12-22): 전체 파이썬 테스트가 CI 한 작업에서 5.5~12분 걸렸다(PR #633·#637).
# CI는 같은 테스트를 작업 3개로 나눠 동시에 돌린다(.github/workflows/ci.yml pytest 작업, PYTEST_SHARD="1/3"…"3/3").
# 나누는 법: 모든 테스트를 이름(nodeid) 순으로 세우고 k번째를 (k % n)+1번 작업에 준다 — 무거운 테스트가 한 파일에 몰려도 고르게 갈린다.
# 작업마다 같은 목록을 같은 순서로 세우므로 셋을 합치면 빠짐·겹침 없이 전체다(tests/test_shard.py가 지킨다).
# PYTEST_SHARD가 없으면 전체를 돈다(npm test·로컬). 값이 이상하면 조용히 전체나 0개를 돌지 않고 멈춘다.
import os
import re

import pytest

SHARD_ENV = "PYTEST_SHARD"


def parse_shard(spec):
    """'2/3' → (2, 3). 빈 값이면 None. 1 <= i <= n, n <= 50이 아니면 ValueError."""
    if spec is None or str(spec).strip() == "":
        return None
    m = re.fullmatch(r"\s*(\d{1,3})\s*/\s*(\d{1,3})\s*", str(spec))
    if not m:
        raise ValueError(f"{SHARD_ENV}={spec!r}: 'i/n' 꼴이어야 한다")
    i, n = int(m.group(1)), int(m.group(2))
    if not (1 <= n <= 50 and 1 <= i <= n):
        raise ValueError(f"{SHARD_ENV}={spec!r}: 1 <= i <= n <= 50 이어야 한다")
    return i, n


def shard_keep(nodeids, spec):
    """이 작업이 돌 nodeid 집합. spec이 없으면 전체."""
    parsed = parse_shard(spec)
    if parsed is None:
        return set(nodeids)
    i, n = parsed
    order = sorted(set(nodeids))
    return {nid for k, nid in enumerate(order) if k % n == i - 1}


def pytest_collection_modifyitems(config, items):
    spec = os.environ.get(SHARD_ENV)
    try:
        keep = shard_keep([it.nodeid for it in items], spec)
    except ValueError as e:
        raise pytest.UsageError(str(e))
    if len(keep) == len(items):
        return
    selected = [it for it in items if it.nodeid in keep]
    deselected = [it for it in items if it.nodeid not in keep]
    config.hook.pytest_deselected(items=deselected)
    items[:] = selected
