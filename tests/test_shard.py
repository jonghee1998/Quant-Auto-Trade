"""CI 나눠 돌리기(tests/conftest.py shard_keep) 재발 방지 (2026-12-22).

작업 3개가 나눠 돈 테스트를 합치면 빠짐·겹침 없이 전체여야 한다. 하나라도 빠지면 그 테스트는 CI에서 아무도 안 돈다.
"""
import pytest

from conftest import parse_shard, shard_keep

IDS = [f"tests/test_{f}.py::test_{k}" for f in "abcde" for k in range(7)] + ["tests/test_z.py::T::test_p[1-2]", "tests/test_z.py::T::test_p[3-4]"]


@pytest.mark.parametrize("n", [1, 2, 3, 4, 37, 50])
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
