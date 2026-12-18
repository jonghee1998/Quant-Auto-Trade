"""뉴스·공시 특성표(text_panel)를 예측 실험의 날짜×종목 특성 dict로 잇는다. 읽기·계산만, DB·인터넷 없음.

흐름: text_panel.build → text_feats.wide → features.stack(with_text(base, text, use_text), dates, codes).
- 수집 시작일(covered_from) 앞 날짜는 여섯 열 모두 NaN('모름' — 수집 전이라 0이 아님).
- 수집 구간의 count류 빈 칸은 0, news_abn·news_sent·news_sent_decay 빈 칸은 NaN 그대로.
- 단독 신호로 쓰지 않고 with_text(use_text=True/False) 짝으로 넣었을 때·뺐을 때를 비교한다.
"""
from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd

from quant import text_panel

TEXT_FEATS = list(text_panel.COLS)
COUNT_FEATS = ("news_count", "filing_count", "filing_recent")


def wide(panel: pd.DataFrame, dates: pd.DatetimeIndex, codes: list[str], covered_from: date) -> dict[str, pd.DataFrame]:
    """(code, session_date) × COLS 표 → 특성 이름 → (dates × codes) 표."""
    dates = pd.DatetimeIndex(dates)
    if not dates.is_unique or not dates.is_monotonic_increasing:
        raise ValueError("dates는 오름차순이고 중복이 없어야 한다")
    codes = list(codes)
    before = np.asarray(dates < pd.Timestamp(covered_from))[:, None]
    out: dict[str, pd.DataFrame] = {}
    for c in TEXT_FEATS:
        if len(panel):
            t = panel[c].astype("float64").unstack("code")
            t = t.reindex(index=dates, columns=codes)
        else:
            t = pd.DataFrame(np.nan, index=dates, columns=codes, dtype="float64")
        if c in COUNT_FEATS:
            t = t.fillna(0.0)
        t = t.mask(np.broadcast_to(before, t.shape))
        t.index.name = None
        t.columns.name = None
        out[c] = t
    return out


def with_text(base: dict, text: dict, use_text: bool) -> dict:
    """use_text False면 base의 얕은 복사, True면 base+text를 합친 새 dict(키가 겹치면 ValueError)."""
    if not use_text:
        return dict(base)
    dup = sorted(set(base) & set(text))
    if dup:
        raise ValueError(f"특성 이름이 겹친다: {dup}")
    return {**base, **text}
