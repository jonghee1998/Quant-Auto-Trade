"""덮어쓰기 보호 순수 함수 shrunk: 가짜 합성 표만."""
from __future__ import annotations

import pandas as pd

from quant.ingest.keep import EDGE_DAYS, MIN_ROWS, shrunk


def frame(start="2020-01-01", n=100, key="A", freq="D") -> pd.DataFrame:
    d = pd.date_range(start, periods=n, freq=freq)
    return pd.DataFrame({"date": d, "series": key, "value": 1.0})


def test_constants():
    assert EDGE_DAYS == 31 and MIN_ROWS == 0.9


def test_shrunk_old_none_or_empty_is_none():
    assert shrunk(None, frame()) is None
    assert shrunk(frame().iloc[0:0], frame()) is None
    assert shrunk(None, frame().iloc[0:0], ("series",)) is None


def test_shrunk_same_and_grown_is_none():
    old = frame(n=24, freq="MS")
    assert shrunk(old, old.copy()) is None
    assert shrunk(old, frame(n=25, freq="MS")) is None                       # 새 달이 더해짐
    assert shrunk(old, frame(n=25, freq="MS"), ("series",)) is None


def test_shrunk_new_empty_with_old():
    old = frame(n=10)
    assert shrunk(old, old.iloc[0:0]) == "빠진 묶음 1개"
    two = pd.concat([frame(key="A"), frame(key="B")], ignore_index=True)
    assert shrunk(two, two.iloc[0:0], ("series",)) == "빠진 묶음 2개"


def test_shrunk_missing_group():
    old = pd.concat([frame(key="A"), frame(key="B")], ignore_index=True)
    assert shrunk(old, frame(key="A", n=100), ("series",)) == "빠진 묶음 1개"
    assert shrunk(old, old.copy(), ("series",)) is None
    assert shrunk(old, frame(key="A", n=100)) == "줄 수가 줄어듦"             # by가 비면 표 전체가 한 묶음 → 빠진 묶음이 아니라 줄 수


def test_shrunk_start_later_boundary():
    old = frame("2020-01-01", n=200)
    ok = frame("2020-02-01", n=200)                                          # 정확히 31일 늦음 → 통과
    late = frame("2020-02-02", n=200)                                        # 32일
    assert shrunk(old, ok) is None
    assert shrunk(old, late) == "시작이 늦어진 묶음 1개"
    two = pd.concat([old.assign(series="A"), old.assign(series="B")], ignore_index=True)
    new = pd.concat([late.assign(series="A"), old.assign(series="B")], ignore_index=True)
    assert shrunk(two, new, ("series",)) == "시작이 늦어진 묶음 1개"


def test_shrunk_end_earlier_boundary():
    big = frame("2020-01-01", n=1000)                                        # 일 단위 1000줄
    assert shrunk(big, frame("2020-01-01", n=1000 - 31)) is None             # 끝이 정확히 31일 이름, 줄 96.9% → 통과
    assert shrunk(big, frame("2020-01-01", n=1000 - 32)) == "끝이 당겨진 묶음 1개"
    two = pd.concat([big.assign(series="A"), big.assign(series="B")], ignore_index=True)
    new = pd.concat([big.assign(series="A"), frame("2020-01-01", n=1000 - 32).assign(series="B")], ignore_index=True)
    assert shrunk(two, new, ("series",)) == "끝이 당겨진 묶음 1개"


def test_shrunk_row_ratio_boundary():
    old = frame(n=100, freq="MS")
    # 같은 날짜 범위에서 줄 수만 줄이려고 같은 날짜를 되풀이하지 않고, 가운데를 비운다
    keep90 = old.drop(old.index[10:20])
    keep89 = old.drop(old.index[10:21])
    assert len(keep90) == 90 and shrunk(old, keep90) is None
    assert len(keep89) == 89 and shrunk(old, keep89) == "줄 수가 줄어듦"


def test_shrunk_string_and_timestamp_dates_agree():
    old = frame("2020-01-01", n=100)
    as_str = lambda df: df.assign(date=df["date"].dt.strftime("%Y-%m-%d"))      # noqa: E731
    for new in (frame("2020-02-01", n=100), frame("2020-02-02", n=100), frame("2020-01-01", n=60)):
        assert shrunk(old, new) == shrunk(as_str(old), as_str(new)) == shrunk(as_str(old), new) == shrunk(old, as_str(new))


def test_docs_mention_overwrite_protection():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1] / "docs"
    assert (root / "DATA_SOURCES.md").read_text(encoding="utf-8").count("## 연구 자료 덮어쓰기 보호") == 1
    assert (root / "PM_HANDOFF.md").read_text(encoding="utf-8").count("연구 자료 덮어쓰기 보호(run #728") == 1


def test_shrunk_reason_order_and_no_values():
    old = pd.concat([frame(key="A"), frame(key="B")], ignore_index=True)
    new = frame("2021-01-01", n=10, key="A")                                  # 묶음 빠짐 + 시작 늦음 + 줄 수 감소 → 첫 이유만
    why = shrunk(old, new, ("series",))
    assert why == "빠진 묶음 1개" and "A" not in why and "2021" not in why
