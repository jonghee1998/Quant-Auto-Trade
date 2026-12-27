"""연구 자료 덮어쓰기 보호: 새로 받은 표가 R2 저장본보다 모자라면 덮지 않게 하는 순수 함수.

`shrunk(old, new, by)`는 이유 글(건수·종류만, 값 없음)을 돌려주고, 문제가 없으면 None이다.
처음 걸리는 이유 하나만 돌려준다(순서: 빠진 묶음 → 시작이 늦어짐 → 끝이 당겨짐 → 줄 수 감소).
- 묶음 = `by` 열의 값이 같은 줄(by가 비면 표 전체가 한 묶음). 날짜는 `pd.to_datetime`으로 맞춰 비교한다.
- 시작·끝은 EDGE_DAYS(31일)까지 어긋나도 통과(정확히 31일 차이는 통과). 줄 수는 MIN_ROWS(90%) 미만일 때만(정확히 90%는 통과).

사람이 줄어든 자료를 받아들이려면: R2의 그 parquet와 manifest 항목을 지우고 다시 받는다.
저장본이 없으면 검사하지 않으므로 그대로 저장된다. 강제로 덮는 옵션은 일부러 만들지 않았다.
"""
from __future__ import annotations

import pandas as pd

EDGE_DAYS = 31
MIN_ROWS = 0.9


def _spans(df: pd.DataFrame, by) -> dict:
    t = pd.DataFrame({"_d": pd.to_datetime(df["date"], errors="coerce").to_numpy()})
    keys = list(by)
    for c in keys:
        t[c] = df[c].to_numpy()
    if not keys:
        t["_all"] = 0
        keys = ["_all"]
    g = t.groupby(keys, dropna=False)["_d"].agg(["min", "max"])
    return {k: (r["min"], r["max"]) for k, r in g.iterrows()}


def shrunk(old: pd.DataFrame | None, new: pd.DataFrame, by=()) -> str | None:
    if old is None or len(old) == 0:
        return None
    o = _spans(old, by)
    n = _spans(new, by) if len(new) else {}
    missing = [k for k in o if k not in n]
    if missing:
        return f"빠진 묶음 {len(missing)}개"
    edge = pd.Timedelta(EDGE_DAYS, unit="D")
    late = sum(1 for k, (a, _) in o.items() if pd.notna(a) and (pd.isna(n[k][0]) or n[k][0] - a > edge))
    if late:
        return f"시작이 늦어진 묶음 {late}개"
    early = sum(1 for k, (_, b) in o.items() if pd.notna(b) and (pd.isna(n[k][1]) or b - n[k][1] > edge))
    if early:
        return f"끝이 당겨진 묶음 {early}개"
    if len(new) < len(old) * MIN_ROWS - 1e-9:
        return "줄 수가 줄어듦"
    return None
