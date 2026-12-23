"""3년 구간 목록과 구간별 표(새 기준 규칙 8 (1)·(13)). 구간 하나의 장부는 book.py, 여기는 구간을 돌며 전략·기준 연율을 모은다."""
from __future__ import annotations

import pandas as pd

from quant.lab.track import rules as R
from quant.lab.track.book import annualized, bench_window, bench_window_harvest, run_window, window_bounds
from quant.lab.windows import max_drawdown


def start_years(stage: str, first_year: int) -> list[int]:
    """구간 시작 해 목록. 'disc' = first_year~1997(1999-12-31 안에 끝남), 'oos_us' = max(2000, first_year)~2022,
    'oos_kr' = max(2002, first_year)~2022(끝이 2025-06-30 안). first_year는 테스트의 준비 기간이 끝난 해."""
    first = int(first_year)
    if stage == "disc":
        return list(range(first, R.DISC_LAST_START_YEAR + 1))
    if stage == "oos_us":
        return list(range(max(R.US_CONFIRM_FIRST_YEAR, first), R.US_CONFIRM_LAST_START_YEAR + 1))
    if stage == "oos_kr":
        return list(range(max(R.KR_CONFIRM_FIRST_YEAR, first), R.US_CONFIRM_LAST_START_YEAR + 1))
    if stage == "oos_mix":                        # 통합 바구니 판(#701): 2003~2022, 끝 ≤ 2025-06-30
        return list(range(max(R.MIX_FIRST_YEAR, first), R.US_CONFIRM_LAST_START_YEAR + 1))
    raise ValueError(f"stage는 disc·oos_us·oos_kr·oos_mix 중 하나: {stage!r}")


def harvest_bench(rets, fx, div_yield, years, *, costs=None, us_calendar: bool = False) -> dict:
    """보고만: 시작 해 → 세금 맞춘 기준(해마다 팔았다 다시 사는 SPX) 연율. years는 구간표에 실린 시작 해.
    table과 같은 window_bounds로 구간을 고른다. 오류는 삼키지 않는다(부른 쪽이 None으로 처리)."""
    return {int(a.year): annualized(bench_window_harvest(rets, fx, div_yield, a, z, costs=costs))
            for a, z in window_bounds(rets.index, years, us_calendar=us_calendar)}


def table(rets, fx, div_yield, years, decide, n_e, n_s, rebal, kind_of, *, costs=None,
          fee_gap: float = R.FEE_GAP, us_calendar: bool = False, closes_year_end: bool = False,
          fee_before=None, delay: int = 0, run_kw: dict | None = None, collect: list | None = None) -> list[dict]:
    """구간마다 {year(시작 해), strat(전략 연율), bench(기준 연율), diff(차이), mdd(낙폭), swaps(교체 수)}.
    자료가 모자라 잘린 구간은 목록에서 빠진다(window_bounds). 읽기·계산 오류는 삼키지 않는다(모름은 실패)."""
    out = []
    for a, z in window_bounds(rets.index, years, us_calendar=us_calendar, closes_year_end=closes_year_end):
        extra = {"fee_before": fee_before, "delay": delay} if (fee_before is not None or delay) else {}      # 보고만 비용 검사일 때만(기본 호출은 예전과 같은 인자)
        res = run_window(rets, fx, div_yield, a, z, decide, n_e, n_s, rebal, kind_of, costs=costs, fee_gap=fee_gap, **extra, **(run_kw or {}))
        if collect is not None:                       # 보고만: 구간별 장부 결과(거래·손절·종류별 세금·비용)를 부른 쪽이 모은다
            collect.append((int(a.year), a, z, res))
        strat = annualized(res["liq"])
        bench = annualized(bench_window(rets, fx, div_yield, a, z, costs=costs, **({"fee_before": fee_before} if fee_before is not None else {})))
        out.append({"year": int(a.year), "strat": strat, "bench": bench, "diff": strat - bench,
                    "mdd": max_drawdown(res["nav"]), "swaps": int(res["swaps"])})
    return out
