"""코드 지문(quant/lab/track/codekey.py)과 그 지문에 묶인 관문·판 합치기·예측 저장. 합성 값·가짜 저장소·가짜 연결만 — 인터넷·DB 없음."""
import os
import re
import sys
from pathlib import Path

import psycopg
import pytest

import quant.kr.run as KR
from quant.lab.track import codekey as CK
from quant.lab.track import run as TR
from quant.lab.track import spec as SP
from tests import test_track_run as TRN
from tests import test_track_run2 as T2

ROOT = Path(__file__).resolve().parent.parent
A, B = "src-aaaaaaaaaaaa", "src-bbbbbbbbbbbb"             # 가짜 코드 지문
ML_DISC, GATES = "lab/track/TK_ML_1/disc.json", "lab/track/gates.json"

BASE = {"quant/__init__.py": b"", "quant/a.py": b"A = 1\n", "quant/lab/b.py": b"B = 2\n", "quant/lab/deep/c.py": b"C = 3\n",
        "requirements.txt": b"fake-lib>=1\n", "docs/X.md": b"doc\n", "app/page.tsx": b"tsx\n", "tests/test_x.py": b"T = 1\n"}


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.delenv("TK_RERUN", raising=False)
    monkeypatch.setattr(SP, "REGISTRY", {})


def make(root, files):
    for rel, data in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    return root


def key(tmp_path, name, files):
    return CK.code_key(make(tmp_path / name, files))


def without(*names):
    return {k: v for k, v in BASE.items() if k not in names}


# ---------------------------------------------------------------- ① 지문

def test_code_key_same_when_only_docs_app_tests_change(tmp_path):
    base = key(tmp_path, "base", BASE)
    assert re.fullmatch(r"src-[0-9a-f]{12}", base) and key(tmp_path, "same", BASE) == base
    for i, extra in enumerate(({"docs/X.md": b"changed\n"}, {"app/page.tsx": b"changed\n"}, {"tests/test_x.py": b"T = 2\n"}, {"docs/new.md": b"n"},
                               {"quant/__pycache__/a.py": b"junk", "quant/lab/__pycache__/b.cpython-312.pyc": b"junk"}, {"quant/lab/note.txt": b"n"})):
        assert key(tmp_path, f"v{i}", {**BASE, **extra}) == base, extra


def test_code_key_changes_with_quant_or_requirements(tmp_path):
    variants = {
        "그대로": BASE,
        "내용": {**BASE, "quant/lab/deep/c.py": b"C = 4\n"},
        "추가": {**BASE, "quant/lab/deep/d.py": b"D = 1\n"},
        "빈 파일 추가": {**BASE, "quant/lab/deep/__init__.py": b""},
        "삭제": without("quant/lab/deep/c.py"),
        "이름": {**without("quant/lab/deep/c.py"), "quant/lab/deep/c2.py": BASE["quant/lab/deep/c.py"]},
        "옮김": {**without("quant/lab/deep/c.py"), "quant/lab/c.py": BASE["quant/lab/deep/c.py"]},
        "맞바꿈": {**BASE, "quant/a.py": BASE["quant/lab/b.py"], "quant/lab/b.py": BASE["quant/a.py"]},
        "requirements": {**BASE, "requirements.txt": b"fake-lib>=2\n"},
    }
    keys = {n: key(tmp_path, f"v{i}", f) for i, (n, f) in enumerate(variants.items())}
    assert len(set(keys.values())) == len(variants), keys
    (tmp_path / "v0" / "quant" / "linked").symlink_to(make(tmp_path / "ext", {"z.py": b"Z = 1\n"}), target_is_directory=True)
    assert CK.code_key(tmp_path / "v0") != keys["그대로"]                  # 이어 붙인 폴더의 .py도 빠뜨리지 않는다


def test_code_key_ignores_creation_order(tmp_path, monkeypatch):
    fwd = key(tmp_path, "fwd", BASE)
    assert key(tmp_path, "rev", dict(reversed(list(BASE.items())))) == fwd
    real = os.walk                                                      # 파일 시스템이 목록을 거꾸로 돌려줘도 같다

    def backwards(*a, **k):
        for d, dirs, files in reversed(list(real(*a, **k))):
            yield d, dirs, files[::-1]
    monkeypatch.setattr(os, "walk", backwards)
    assert CK.code_key(tmp_path / "fwd") == fwd


def test_code_key_length_separates_files(tmp_path):
    """길이 없이 이어 붙이면 같은 바이트가 되는 두 저장소: 파일 둘 / 파일 하나 안에 다음 파일 이름까지 든 것."""
    for i, sep in enumerate((b"", b"\0", b"\n")):
        two = {"quant/a.py": b"A", "quant/b.py": b"B", "requirements.txt": b"r"}
        one = {"quant/a.py": b"Aquant/b.py" + sep + b"B", "requirements.txt": b"r"}
        assert key(tmp_path, f"two{i}", two) != key(tmp_path, f"one{i}", one), sep


def test_code_key_unknown_raises(tmp_path):
    (tmp_path / "nopy" / "quant").mkdir(parents=True)
    for name, files in (("nopy", {"requirements.txt": b"r", "quant/readme.txt": b"x", "quant/__pycache__/a.py": b"x"}),
                        ("noreq", without("requirements.txt")), ("noquant", {"requirements.txt": b"r"})):
        with pytest.raises((OSError, ValueError)):
            key(tmp_path, name, files)


def test_code_key_read_failure_raises(tmp_path, monkeypatch):
    root = make(tmp_path / "r", BASE)
    real_read, real_scan = Path.read_bytes, os.scandir

    def bad_read(self):
        if self.name == "b.py":
            raise OSError("읽기 실패(가짜)")
        return real_read(self)
    with monkeypatch.context() as m:
        m.setattr(Path, "read_bytes", bad_read)
        with pytest.raises(OSError):
            CK.code_key(root)

    def bad_scan(p="."):
        if str(p).endswith("deep"):
            raise PermissionError("목록 읽기 실패(가짜)")
        return real_scan(p)
    with monkeypatch.context() as m:                                    # 못 여는 하위 폴더를 조용히 빼지 않는다
        m.setattr(os, "scandir", bad_scan)
        with pytest.raises(OSError):
            CK.code_key(root)
    assert CK.code_key(root)


def test_code_key_real_repo_format():
    k = CK.code_key()
    assert re.fullmatch(r"src-[0-9a-f]{12}", k) and CK.code_key(ROOT) == k


# ---------------------------------------------------------------- ② 실행기: 비교는 code, 장부는 커밋 sha

def go(conn, store, ids, tmp_path, sha, code=None, stage="disc"):
    assert TR.run(conn, store, ids, stage, sha, tmp_path, lambda s: None, code) == 0


def world(monkeypatch, **kw):
    fits = []
    TRN.register(monkeypatch, T2.ml_spec(fits, **kw))                  # 판 2개(M_all·Q_all), 판마다 기본 + 이웃 2 = 3줄
    TRN.patch_load(monkeypatch, T2.ml_frame())
    return fits, TRN.FakeConn(), T2.Store2()


def test_sha_change_keeps_gate_cells_and_predictions(monkeypatch, tmp_path):
    fits, conn, store = world(monkeypatch, gated=True)
    go(conn, store, ["TK_GATES"], tmp_path, "c1", A)
    assert store.puts[GATES]["sha"] == A and store.puts[GATES]["commit"] == "c1" and store.puts[GATES]["tests"]["TK_ML_1"]["pass"] is True
    go(conn, store, ["TK_ML_1@M_all"], tmp_path, "c2", A)              # 커밋만 바뀜: 관문 통과 유지
    js = store.puts[ML_DISC]
    assert js["complete"] is False and len(conn.results("disc")) == 3
    go(conn, store, ["TK_ML_1@Q_all"], tmp_path, "c3", A)              # 다른 커밋에서 나머지 판
    js = store.puts[ML_DISC]
    assert sorted(js["cells"]) == ["TK_ML_1_M_all", "TK_ML_1_Q_all"] and js["complete"] is True
    assert (js["sha"], js["code"]) == ("c3", A) and {c["ident"]["sha"] for c in js["cells"].values()} == {A}
    n = len(fits)
    go(conn, store, ["TK_ML_1@M_all"], tmp_path, "c4", A)              # 같은 판 되풀이: 저장한 예측을 읽어 학습 없음
    assert len(fits) == n > 0 and store.puts[ML_DISC]["complete"] is True
    assert [r["code_version"] for r in conn.results("disc")] == ["c2"] * 3 + ["c3"] * 3 + ["c4"] * 3


def test_code_change_invalidates_gate_even_with_same_sha(monkeypatch, tmp_path):
    fits, conn, store = world(monkeypatch, gated=True)
    go(conn, store, ["TK_GATES"], tmp_path, "c1", A)
    n = len(fits)
    go(conn, store, ["TK_ML_1"], tmp_path, "c1", B)
    assert conn.rows == [] and ML_DISC not in store.puts and len(fits) == n
    TRN.register(monkeypatch, TRN.oos_spec(gated=True))                # 확인도 잠그지 않는다
    TRN.patch_load(monkeypatch, TRN.oos_frame())
    store.disc = TRN.prom_json()
    store.puts[GATES]["tests"]["TK_RULE_1"] = {"pass": True}
    go(conn, store, ["TK_RULE_1"], tmp_path, "c1", B, "oos")
    assert conn.rows == [] and conn.locks() == []
    go(conn, store, ["TK_RULE_1"], tmp_path, "c1", A, "oos")           # 같은 지문이면 돈다(위 0줄이 다른 이유가 아님)
    assert conn.locks() == ["TK_RULE_1_OOS_LOCK"]


def test_code_change_drops_cells_and_refits(monkeypatch, tmp_path):
    fits, conn, store = world(monkeypatch)
    go(conn, store, ["TK_ML_1@M_all"], tmp_path, "c1", A)
    n = len(fits)
    go(conn, store, ["TK_ML_1@Q_all"], tmp_path, "c1", B)              # 커밋은 같고 코드만 다름: 옛 판을 합치지 않음
    js = store.puts[ML_DISC]
    assert list(js["cells"]) == ["TK_ML_1_Q_all"] and js["complete"] is False and js["code"] == B
    q = len(fits)
    go(conn, store, ["TK_ML_1@M_all"], tmp_path, "c1", B)              # 같은 판도 다시 학습
    assert len(fits) == q + n and n > 0
    go(conn, store, ["TK_ML_1@M_all"], tmp_path, "c1", A)              # 코드를 되돌려도 덮인 저장을 옛 것으로 읽지 않음
    assert len(fits) == q + 2 * n and list(store.puts[ML_DISC]["cells"]) == ["TK_ML_1_M_all"]


def test_oos_uses_code_for_keys_and_sha_for_ledger(monkeypatch, tmp_path):
    TRN.register(monkeypatch, TRN.oos_spec(gated=True))
    TRN.patch_load(monkeypatch, TRN.oos_frame())
    conn, store = TRN.FakeConn(), T2.Store2(disc=TRN.prom_json())
    store.puts[GATES] = {"sha": A, "commit": "c1", "tests": {"TK_RULE_1": {"pass": True}}}
    go(conn, store, ["TK_RULE_1"], tmp_path, "c2", A, "oos")
    js = store.puts["lab/track/TK_RULE_1/oos.json"]
    keys = js["cells"]["TK_RULE_1_M_rule"]["cache_keys"]
    assert (js["sha"], js["code"]) == ("c2", A) and set(keys) == {"", "etf"} and all(k.split("|")[0] == A for k in keys.values())
    assert conn.locks() == ["TK_RULE_1_OOS_LOCK"] and len(conn.rows) == 3 and {r["code_version"] for r in conn.rows} == {"c2"}   # 잠금 1 + 그릇·ETF 2


def test_code_none_uses_sha(monkeypatch, tmp_path):
    fits, conn, store = world(monkeypatch, gated=True)
    go(conn, store, ["TK_GATES"], tmp_path, "c1")
    assert store.puts[GATES]["sha"] == store.puts[GATES]["commit"] == "c1"
    go(conn, store, ["TK_ML_1@M_all"], tmp_path, "c1")
    js = store.puts[ML_DISC]
    assert js["sha"] == js["code"] == js["cells"]["TK_ML_1_M_all"]["ident"]["sha"] == "c1"


def test_blank_code_is_not_gate_pass(monkeypatch, tmp_path):
    fits, conn, store = world(monkeypatch, gated=True)
    go(conn, store, ["TK_GATES"], tmp_path, "c1", A)
    for written, now in ((A, ""), (A, "  "), ("", ""), ("c1", ""), ("c1", A)):      # 빈 지문은 sha로 바꿔 치지 않고, 커밋 번호가 적힌 관문도 통과 아님
        store.puts[GATES]["sha"] = written
        go(conn, store, ["TK_ML_1"], tmp_path, "c1", now)
        assert conn.rows == [] and ML_DISC not in store.puts, (written, now)


# ---------------------------------------------------------------- ③ 진입점

def test_kr_run_code_key_failure_stops_before_db(monkeypatch, tmp_path, capsys):
    calls = []

    def boom():
        raise OSError("가짜원문-비공개경로")
    monkeypatch.setattr(KR, "configured", lambda: True)
    monkeypatch.setattr(KR, "R2", lambda: "store")
    monkeypatch.setattr(psycopg, "connect", lambda url: calls.append("db"))
    monkeypatch.setattr(TR, "run", lambda *a, **k: calls.append("run") or 0)
    monkeypatch.setattr(CK, "code_key", boom)
    monkeypatch.setenv("DATABASE_URL", "postgres://fake")
    monkeypatch.setattr(sys, "argv", ["x", "--mode", "run", "--period", "dev", "--ids", "TK_RULE_1", "--out", str(tmp_path)])
    assert KR.main() == 1 and calls == []
    cap = capsys.readouterr()
    assert "OSError" in cap.out and "실행 안 함" in cap.out and "가짜원문" not in cap.out + cap.err


# ---------------------------------------------------------------- ④ 문서

def test_docs_run_guide_and_code_key_rule():
    guide = (ROOT / "docs" / "LAB_RUN.md").read_text(encoding="utf-8")
    assert "등록된 테스트는 아직 없다" not in guide and "TK_GATES" in guide and "tests14.py" in guide
    rule = [ln for ln in (ROOT / "docs" / "LAB.md").read_text(encoding="utf-8").splitlines() if ln.strip().startswith("- (22)")]
    assert len(rule) == 1 and any("설치" in s and "지문" in s for s in rule[0].split(". "))
