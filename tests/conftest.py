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
