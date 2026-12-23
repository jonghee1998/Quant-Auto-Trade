"""테스트 중 진짜로 쉬지 않는지 확인 (2026-12-12, tests/conftest.py)."""
import inspect
import time


def test_time_sleep_is_fake_in_tests():
    assert getattr(time.sleep, "is_test_fake", False), "tests/conftest.py의 가짜 sleep이 빠졌다 — 가짜 응답 재시도 테스트가 진짜로 쉰다"
    start = time.monotonic()
    time.sleep(30)
    assert time.monotonic() - start < 1


def test_collector_defaults_point_at_fake_sleep():
    from quant.ingest import http
    for fn in (http.get_json, http.get_text, http.get_bytes):
        assert inspect.signature(fn).parameters["sleep"].default is time.sleep, f"{fn.__name__} 기본 sleep이 진짜 time.sleep"
