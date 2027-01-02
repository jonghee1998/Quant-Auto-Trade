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
# CI는 같은 테스트를 작업 12개로 나눠 동시에 돌린다(.github/workflows/ci.yml pytest 작업, PYTEST_SHARD="1/12"…"12/12").
# 나누는 법: 모든 테스트를 이름(nodeid) 순으로 세우고 k번째를 (k % n)+1번 작업에 준다 — 무거운 테스트가 한 파일에 몰려도 고르게 갈린다.
# 작업마다 같은 목록을 같은 순서로 세우므로 모두 합치면 빠짐·겹침 없이 전체다(tests/test_shard.py가 지킨다).
# PYTEST_SHARD가 없으면 전체를 돈다(npm test·로컬). 값이 이상하면 조용히 전체나 0개를 돌지 않고 멈춘다.
import json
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


# 2026-12-23: 이름 순 나누기만 하면 무거운 테스트가 한 작업에 몰렸다(PR #669 기록: 갈래 3이 4분 54초, 1·2는 2분 36~38초 —
# 갈래 3에 174초·83초·55초·55초짜리가 다 감). 그래서 오래 걸린다고 기록된 테스트(tests/shard_weights.json, CI의 --durations 결과)를
# 먼저 무거운 순으로 가장 덜 찬 작업에 하나씩 주고, 나머지는 예전처럼 이름 순 k % n으로 나눈다. 기록에 없는(새·이름 바뀐) 테스트는
# 가벼운 쪽으로 갈 뿐 빠지지 않는다. 같은 작업 안 순서는 그대로 둔다 — 무거운 것을 앞에 모으면 xdist(기본 load)가 처음에
# 연속된 묶음을 작업자 하나에 줘서 무거운 테스트가 한 작업자에 줄을 선다(#670 검수 지적).
WEIGHTS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "shard_weights.json")


def load_weights(path=WEIGHTS_FILE):
    """{nodeid: 초}. 파일이 없거나 깨졌거나 값이 이상하면 그 항목은 버린다(나누기는 이름 순으로 계속)."""
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    return {k: float(v) for k, v in raw.items() if isinstance(k, str) and isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0}


def shard_keep(nodeids, spec, weights=None):
    """이 작업이 돌 nodeid 집합. spec이 없으면 전체. weights가 있으면 기록된 무거운 테스트부터 덜 찬 작업에 준다."""
    parsed = parse_shard(spec)
    if parsed is None:
        return set(nodeids)
    i, n = parsed
    order = sorted(set(nodeids))
    weights = weights or {}
    heavy = sorted((nid for nid in order if weights.get(nid, 0) > 0), key=lambda nid: (-weights[nid], nid))
    load = [0.0] * n
    owner = {}
    for nid in heavy:
        k = min(range(n), key=lambda j: (load[j], j))
        owner[nid] = k
        load[k] += weights[nid]
    rest = [nid for nid in order if nid not in owner]
    for k, nid in enumerate(rest):
        owner[nid] = k % n
    return {nid for nid, k in owner.items() if k == i - 1}


@pytest.fixture(autouse=True)
def _track_cost_checks_off(request, monkeypatch):
    """새 기준 트랙 테스트(test_track_*)는 기본 실행의 계산 횟수·끊김 지점을 센다. 보고만 비용 검사(LAB_COST_CHECKS)는
    표를 더 만들어 그 횟수를 바꾸므로 여기서는 끈다. 켠 경로는 tests/test_track_cost_checks.py가 따로 시험한다."""
    name = request.module.__name__.rsplit(".", 1)[-1]
    if name.startswith("test_track_") and name != "test_track_cost_checks":
        monkeypatch.setenv("LAB_COST_CHECKS", "0")


REAL_CUT_GATE = ("test_track_bo", "test_track_bo_gates", "test_track_cutcheck", "test_track_gate6", "test_track_mix", "test_track_mix_cut", "test_track_mix_gates")


@pytest.fixture(autouse=True)
def _track_cut_gate_open(request, monkeypatch):
    """새 기준 트랙의 옛 시험은 누수 관문(run._cut_ok)이 생기기 전의 확인 동작을 시험하므로 그 관문만 통과로 둔다. 관문 자체는 REAL_CUT_GATE의 파일들이 진짜로 시험한다.
    run 모듈은 여기서만 불러온다 — CI의 가벼운 검사는 pytest만 설치하고 이 파일을 읽는다."""
    name = request.module.__name__.rsplit(".", 1)[-1]
    if name.startswith("test_track_") and name not in REAL_CUT_GATE:
        from quant.lab.track import run
        monkeypatch.setattr(run, "_cut_ok", lambda store, spec, log, code: True)


def pytest_make_parametrize_id(config, val, argname):
    """바이트 값은 테스트 이름에 넣지 않고 인자 이름을 쓴다(겹치면 pytest가 번호를 붙임).

    ZIP 바이트에는 만든 시각이 들어 있어, xdist 작업마다 이름이 달라 'Different tests were collected'로 실패했다(2026-12-23).
    바이트가 아닌 값은 None을 돌려 pytest 기본 이름을 그대로 쓴다. 손으로 적은 ids는 이 훅보다 우선한다.
    """
    if isinstance(val, (bytes, bytearray)):
        return argname
    return None


def pytest_collection_modifyitems(config, items):
    spec = os.environ.get(SHARD_ENV)
    try:
        weights = load_weights() if parse_shard(spec) else {}
        keep = shard_keep([it.nodeid for it in items], spec, weights)
    except ValueError as e:
        raise pytest.UsageError(str(e))
    if len(keep) == len(items):
        return
    selected = [it for it in items if it.nodeid in keep]
    deselected = [it for it in items if it.nodeid not in keep]
    config.hook.pytest_deselected(items=deselected)
    items[:] = selected   # 순서는 그대로(무거운 것을 앞에 모으지 않음 — 위 설명)
