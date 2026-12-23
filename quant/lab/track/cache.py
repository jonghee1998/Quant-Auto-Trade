"""예측 저장(규칙 8 J): 해마다 학습한 모델의 결정일 점수를 R2 lab/track/cache/<id>/<판>-<조절값 해시>[-<자료 꼬리표>]/<해>.parquet에 저장.

있고 키(코드 지문 + 자료 지문 + 조절값 — 인자 이름은 sha)가 같으면 다시 학습하지 않고 읽는다. 읽기 실패·키 다름·형식 오류는 모두 '없음'(다시 학습) — 캐시를 믿지 않는다.
보유 목록을 받는 점수(ML_5처럼 경로에 따라 달라짐)는 저장하지 않는다. 저장 실패는 실행을 멈추지 않는다(다음에 다시 학습할 뿐)."""
from __future__ import annotations

import hashlib
import json

import pandas as pd

ROOT = "lab/track/cache"


def knob_hash(knobs) -> str:
    return hashlib.sha1(json.dumps(knobs, sort_keys=True, default=str).encode()).hexdigest()[:8]


def cell_dir(test_id: str, cell: tuple, knobs, tag: str = "") -> str:
    """cell = (rebal, train). 다른 테스트(ETC_5)가 같은 이름을 만들어 읽을 수 있게 공개."""
    return f"{ROOT}/{test_id}/{cell[0]}_{cell[1] or 'rule'}-{knob_hash(knobs)}{('-' + tag) if tag else ''}"


def key_of(sha, knobs) -> str:
    return f"{sha}|{json.dumps(knobs, sort_keys=True, default=str)}"


def read_year(store, test_id, cell, knobs, sha, year, tag="") -> dict:
    """{결정일(Timestamp): {자산: 점수}}. 없음·읽기 실패·키 다름·형식 오류는 {}."""
    try:
        df = store.get_frame(f"{cell_dir(test_id, cell, knobs, tag)}/{int(year)}.parquet")
        if df is None or df.empty or not {"date", "asset", "score", "key"} <= set(df.columns):
            return {}
        df = df[df["key"] == key_of(sha, knobs)]
        out: dict = {}
        for d, a, s in zip(pd.to_datetime(df["date"]), df["asset"], df["score"]):
            out.setdefault(pd.Timestamp(d), {})[str(a)] = float(s)
        return out
    except Exception:  # noqa: BLE001 — 읽기 실패는 캐시 없음
        return {}


def write_year(store, test_id, cell, knobs, sha, year, rows: dict, tag="") -> bool:
    try:
        recs = [(pd.Timestamp(d), a, float(s), key_of(sha, knobs)) for d, sc in rows.items() for a, s in sc.items()]
        if not recs:
            return False
        df = pd.DataFrame(recs, columns=["date", "asset", "score", "key"])
        store.put_frame(f"{cell_dir(test_id, cell, knobs, tag)}/{int(year)}.parquet", df)
        return True
    except Exception:  # noqa: BLE001 — 저장 실패는 다음에 다시 학습할 뿐
        return False


class YearCache:
    """판 하나·조절값 하나의 해별 예측 저장. get(d) → 점수 사전|None, put(d, 점수), flush(year)."""

    def __init__(self, store, test_id, cell, knobs, sha, tag=""):
        self.a = (store, test_id, cell, knobs, sha)
        self.tag = tag
        self.loaded: dict[int, dict] = {}
        self.dirty: set[int] = set()

    def _year(self, y: int) -> dict:
        if y not in self.loaded:
            self.loaded[y] = read_year(*self.a, y, self.tag)
        return self.loaded[y]

    def get(self, d):
        sc = self._year(int(d.year)).get(pd.Timestamp(d))
        return dict(sc) if sc is not None else None

    def put(self, d, scores: dict):
        y = int(d.year)
        def f(s):
            try:
                return float(s)
            except (TypeError, ValueError):
                return float("nan")
        self._year(y)[pd.Timestamp(d)] = {str(a): f(s) for a, s in scores.items()}
        self.dirty.add(y)

    def flush(self, year=None):
        for y in sorted(self.dirty if year is None else self.dirty & {int(year)}):
            write_year(*self.a, y, self.loaded[y], self.tag)
            self.dirty.discard(y)
