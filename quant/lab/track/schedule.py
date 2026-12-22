"""ML·DL 재학습 일정(규칙 8 (15)): 해마다 1월 첫 거래일 앞에서 다시 학습한다.

학습 자료 판: 'all'(처음부터, 학습 길이가 15년 쌓인 뒤부터 예측), 'y10'(최근 10년), 'y5'(최근 5년).
학습 끝과 첫 예측 사이 틈 = 맞히는 기간(M이면 1달, Q면 3달) — 학습 끝 날짜의 정답이 첫 예측일 앞에서 끝나도록.
"""
from __future__ import annotations

import pandas as pd

TRAIN_KINDS = ("all", "y10", "y5")
ALL_MIN_YEARS = 15
YEARS = {"y10": 10, "y5": 5}


def train_slices(dates, kind: str, horizon_months: int, feature_start=None) -> list[tuple[pd.Timestamp, pd.Timestamp, pd.Timestamp, pd.Timestamp]]:
    """해마다 (학습 시작, 학습 끝, 예측 시작, 예측 끝). 예측 시작 = 그해 첫 거래일, 예측 끝 = 그해 마지막 거래일,
    학습 끝 = 예측 시작보다 horizon_months개월 앞(포함 안 함)의 마지막 거래일. 학습 길이가 모자라면(all 15년, y10·y5 각 10·5년) 그해는 예측 없음.
    feature_start: 특성이 다 있는 첫 날. 주면 학습 길이(all 15년·y10·y5)를 수익표 첫 날이 아니라 이 날부터 센다(없으면 예전과 같음)."""
    if kind not in TRAIN_KINDS:
        raise ValueError(f"kind는 {TRAIN_KINDS} 중 하나: {kind!r}")
    if isinstance(horizon_months, bool) or not isinstance(horizon_months, int) or horizon_months < 1:
        raise ValueError("horizon_months는 1 이상의 정수")
    idx = pd.DatetimeIndex(dates).sort_values().unique()
    out = []
    if not len(idx):
        return out
    first = idx[0]
    if feature_start is not None:
        later = idx[idx >= pd.Timestamp(feature_start)]
        if not len(later):
            return out
        first = later[0]
    need = ALL_MIN_YEARS if kind == "all" else YEARS[kind]
    for y in sorted(set(idx.year)):
        yr = idx[idx.year == y]
        pr_s, pr_e = yr[0], yr[-1]
        cut = pr_s - pd.DateOffset(months=horizon_months)
        before = idx[idx < cut]
        if not len(before):
            continue
        tr_e = before[-1]
        if tr_e < first + pd.DateOffset(years=need):
            continue                                     # 학습 길이 부족
        tr_s = first if kind == "all" else idx[idx >= tr_e - pd.DateOffset(years=need)][0]
        out.append((tr_s, tr_e, pr_s, pr_e))
    return out
