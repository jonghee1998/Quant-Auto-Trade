"""CI 나눠 돌리기(tests/conftest.py shard_keep) 재발 방지 (2026-12-22).

작업들이 나눠 돈 테스트를 합치면 빠짐·겹침 없이 전체여야 한다. 하나라도 빠지면 그 테스트는 CI에서 아무도 안 돈다.
"""
import re
from pathlib import Path

import pytest

from conftest import parse_shard, shard_keep

IDS = [f"tests/test_{f}.py::test_{k}" for f in "abcde" for k in range(7)] + ["tests/test_z.py::T::test_p[1-2]", "tests/test_z.py::T::test_p[3-4]"]


@pytest.mark.parametrize("n", [1, 2, 3, 4, 6, 12, 37, 50])
def test_shards_cover_everything_once(n):
    parts = [shard_keep(IDS, f"{i}/{n}") for i in range(1, n + 1)]
    union = set().union(*parts)
    assert union == set(IDS), "합치면 전체"
    assert sum(len(p) for p in parts) == len(IDS), "겹침 없음"
    sizes = [len(p) for p in parts]
    assert max(sizes) - min(sizes) <= 1, f"고르게 나눔: {sizes}"


def test_same_split_whatever_the_collection_order():
    """xdist 작업자·CI 작업마다 수집 순서가 달라도 같은 몫(이름 순으로 나눔)."""
    assert shard_keep(IDS, "2/3") == shard_keep(list(reversed(IDS)), "2/3")


def test_heavy_file_is_spread():
    """한 파일에 몰린 테스트도 여러 작업으로 갈린다(파일 단위로 나누지 않음)."""
    heavy = [i for i in IDS if "test_a.py" in i]
    owners = {i: k for k in (1, 2, 3) for i in shard_keep(IDS, f"{k}/3")}
    assert len({owners[i] for i in heavy}) == 3


@pytest.mark.parametrize("spec", [None, "", "   "])
def test_no_shard_runs_everything(spec):
    assert shard_keep(IDS, spec) == set(IDS)


@pytest.mark.parametrize("spec", ["0/3", "4/3", "1/0", "3", "a/b", "1/3/5", "-1/3", "1/51", "1/999999"])
def test_bad_shard_value_stops(spec):
    with pytest.raises(ValueError):
        parse_shard(spec)


def test_empty_and_duplicate_collection():
    assert shard_keep([], "1/3") == set()
    assert shard_keep(["x::a", "x::a", "x::b"], "1/2") | shard_keep(["x::a", "x::a", "x::b"], "2/2") == {"x::a", "x::b"}


# 2026-12-23: 무거운 테스트 기록(tests/shard_weights.json)으로 고르게 나누기 재발 방지.
# PR #669 기록에서 이름 순 나누기는 갈래 3에 174초·83초·55초·55초짜리를 몰아 4분 54초, 갈래 1·2는 2분 36~38초였다.
from conftest import load_weights, pytest_collection_modifyitems  # noqa: E402

W = {IDS[0]: 170.0, IDS[3]: 80.0, IDS[6]: 55.0, IDS[9]: 55.0, IDS[12]: 45.0, "tests/test_gone.py::test_renamed": 99.0}


@pytest.mark.parametrize("n", [1, 2, 3, 4, 6, 12, 50])
def test_weighted_shards_still_cover_everything_once(n):
    parts = [shard_keep(IDS, f"{i}/{n}", W) for i in range(1, n + 1)]
    assert set().union(*parts) == set(IDS), "합치면 전체(기록에만 있고 없는 테스트는 끼지 않음)"
    assert sum(len(p) for p in parts) == len(IDS), "겹침 없음"


def test_weighted_heavy_tests_are_balanced():
    """이름 순으로는 IDS[0]·3·6·9·12가 모두 1번 작업에 간다. 기록이 있으면 무거운 순으로 덜 찬 작업에 준다."""
    assert all(i in shard_keep(IDS, "1/3") for i in (IDS[0], IDS[3], IDS[6], IDS[9], IDS[12])), "예전 방식의 쏠림(전제)"
    load = [sum(W.get(x, 0) for x in shard_keep(IDS, f"{k}/3", W)) for k in (1, 2, 3)]
    assert sorted(load) == [110.0, 125.0, 170.0], load   # 170 | 80+45 | 55+55 — 가장 무거운 하나보다 더 쌓이지 않음


def test_weighted_split_same_whatever_the_collection_order():
    assert shard_keep(IDS, "2/3", W) == shard_keep(list(reversed(IDS)), "2/3", W)


def test_order_inside_a_shard_is_not_changed(monkeypatch):
    """무거운 테스트를 앞에 모으지 않는다: xdist 기본 load는 처음에 연속된 묶음을 작업자 하나에 줘서, 앞에 모으면
    무거운 테스트가 한 작업자에 줄을 선다(#670 검수 지적). 고른 몫만 남기고 수집 순서는 그대로."""
    class It:
        def __init__(self, nodeid):
            self.nodeid = nodeid

    class Hook:
        def pytest_deselected(self, items):
            pass

    class Cfg:
        hook = Hook()

    import conftest
    monkeypatch.setenv("PYTEST_SHARD", "1/2")
    monkeypatch.setattr(conftest, "load_weights", lambda: {"t::z": 50.0, "t::y": 40.0})
    items = [It(n) for n in ["t::a", "t::b", "t::c", "t::y", "t::d", "t::z"]]
    pytest_collection_modifyitems(Cfg(), items)
    kept = [it.nodeid for it in items]
    assert kept == sorted(kept, key=["t::a", "t::b", "t::c", "t::y", "t::d", "t::z"].index), "수집 순서 유지"
    assert ("t::z" in kept) != ("t::y" in kept), "무거운 둘은 서로 다른 작업으로"


def test_weights_file_reads_and_bad_values_are_dropped(tmp_path):
    p = tmp_path / "w.json"
    p.write_text('{"t::a": 5, "t::b": -1, "t::c": "x", "t::d": true, "t::e": 0.5}', encoding="utf-8")
    assert load_weights(str(p)) == {"t::a": 5.0, "t::e": 0.5}
    p.write_text("not json", encoding="utf-8")
    assert load_weights(str(p)) == {}
    assert load_weights(str(tmp_path / "none.json")) == {}
    p.write_text("[1, 2]", encoding="utf-8")
    assert load_weights(str(p)) == {}


def test_repo_weights_file_is_valid():
    """저장소의 기록 파일은 읽히고, 비어 있지 않고, 모두 tests/ 아래 테스트 이름이다."""
    w = load_weights()
    assert len(w) >= 10
    assert all(k.startswith("tests/") and "::" in k for k in w)


def test_recorded_weights_split_evenly_in_ci_shards():
    """실제 기록으로 CI의 갈래 수(ci.yml)로 나누면 가장 무거운 갈래가 평균의 1.2배 안(가장 무거운 테스트 하나가 그보다 크지 않은 한)."""
    ci = (Path(__file__).parents[1] / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    w, n = load_weights(), int(re.search(r"PYTEST_SHARD: \$\{\{ matrix\.shard \}\}/(\d+)", ci)[1])
    load = [sum(w[x] for x in shard_keep(list(w), f"{k}/{n}", w)) for k in range(1, n + 1)]
    assert max(load) <= max(max(w.values()), 1.2 * sum(load) / n), load
