"""바이트 parametrize 값이 테스트 이름에 들어가지 않는다 (2026-12-23 'Different tests were collected' 재발 방지)."""
import os
import subprocess
import sys
from pathlib import Path

import conftest as C

TESTS_DIR = Path(__file__).resolve().parent
REPO = TESTS_DIR.parent


def _env():
    env = dict(os.environ)
    env.pop("PYTEST_SHARD", None)
    # 임시 폴더에는 conftest가 없으니, 이 저장소의 tests/conftest.py를 플러그인으로 불러 같은 훅을 쓴다.
    env["PYTHONPATH"] = str(TESTS_DIR) + os.pathsep + env.get("PYTHONPATH", "")
    return env


def _collect(path, *args, cwd):
    r = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", "-p", "conftest", *args, str(path)],
        cwd=str(cwd), env=_env(), capture_output=True, text=True, timeout=120,
    )
    names = [ln.strip() for ln in r.stdout.splitlines() if "::" in ln]
    return r.returncode, names


def _write_bytes_test(path, stamp):
    path.write_text(
        "import pytest\n\n"
        "@pytest.mark.parametrize('raw', [b'PK\\x03\\x04" + stamp + "', b'PK\\x03\\x04" + stamp + "zz'])\n"
        "def test_x(raw):\n    assert raw\n",
        encoding="utf-8",
    )


def test_hook_same_name_for_any_bytes():
    a = C.pytest_make_parametrize_id(None, b"PK\x03\x04t1", "raw")
    b = C.pytest_make_parametrize_id(None, b"PK\x03\x04t2", "raw")
    assert a == b == "raw"
    assert C.pytest_make_parametrize_id(None, bytearray(b"abc"), "raw") == "raw"
    assert C.pytest_make_parametrize_id(None, b"", "raw") == "raw"
    assert C.pytest_make_parametrize_id(None, bytearray(b""), "raw") == "raw"


def test_hook_leaves_other_values_alone():
    for v in ("", "abc", 7, 1.5, None, (b"x", 1), True):
        assert C.pytest_make_parametrize_id(None, v, "raw") is None


def test_collect_names_stable_across_times(tmp_path):
    f = tmp_path / "test_tmp_bytes.py"
    _write_bytes_test(f, "1111")
    rc1, n1 = _collect(f, cwd=tmp_path)
    _write_bytes_test(f, "2222")
    rc2, n2 = _collect(f, cwd=tmp_path)
    assert rc1 == 0 and rc2 == 0
    assert n1 == n2
    assert len(n1) == 2 and len(set(n1)) == 2
    assert all("PK" not in n and "\\x03" not in n for n in n1)


def test_outer_shard_env_not_inherited(tmp_path, monkeypatch):
    monkeypatch.setenv("PYTEST_SHARD", "3/3")
    f = tmp_path / "test_tmp_bytes.py"
    _write_bytes_test(f, "1111")
    rc, names = _collect(f, cwd=tmp_path)
    assert rc == 0
    assert len(names) == 2


def test_real_file_names_have_no_zip_bytes():
    rc, names = _collect(TESTS_DIR / "test_dart_corp_retry.py", cwd=REPO)
    assert rc == 0
    raw = [n for n in names if "test_corp_codes_bad_200_no_retry[raw" in n]
    assert len(raw) == 4
    assert all("PK" not in n and "\\x03" not in n for n in names)
