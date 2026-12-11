"""실시간 줄 판정 핵심(순수 함수, 입출력 없음) — docs/LAB.md '주문 없는 실시간 장부'·'후보 장부' 규칙을 그대로 옮긴다.

- 날짜 관문: 2027-12-01 전 '기록만'(수익·승률·DSR·탈락 계산·출력 없음), 그 뒤 '보고만', 2028-12-01부터 '판정 가능'.
- 1년 구간(round13.windows_pair 방식): 줄 첫 날부터 자르고 기준을 같은 날짜로 맞춘다. 줄 쪽에만 start_cost 편도.
- 통과: 구간 13개 이상 · 이긴 비율 ≥ 0.55(같으면 짐) · 사슬 차이 > 0 · DSR ≥ 0.5(시도 수 N = 12 고정, nan이면 미달).
- 조기 탈락: 줄 첫 날 + 24개월 이상인 첫 기록 날 한 번만 잰다. 사슬 차이 < 0 이고 이긴 비율 < 0.5면 이후 늘 탈락.
- 순서: '판정 가능'에서 P3는 P2 통과일 때만, P4는 P3 통과일 때만 통과/미달을 정한다.
"""
from __future__ import annotations

import math

import pandas as pd

from quant.lab import metrics as M
from quant.lab import windows as W

LIVE_LINES = ('B_8020', 'C1_RM12', 'E2_QUAL', 'C1_JAN', 'D1_HDIV', 'D2_NDX',
              'B1_TILT', 'P1_MIX', 'P2_TRNDX', 'P3_RIDGE', 'P4_HGB', 'K1_ABN')
N_TRIALS = len(LIVE_LINES)
REPORT_FROM = pd.Timestamp('2027-12-01')
JUDGE_FROM = pd.Timestamp('2028-12-01')
MIN_WINDOWS = 13
EARLY_STOP_MONTHS = 24
WIN_BAR = 0.55
DSR_BAR = 0.5
SEQ = ('P2_TRNDX', 'P3_RIDGE', 'P4_HGB')

S_RECORD, S_REPORT, S_JUDGE = '기록만', '보고만', '판정 가능'
ST_PASS, ST_FAIL, ST_OUT, ST_SKIP = '통과', '미달', '탈락(기록 멈춤)', '판정 안 함(앞 단계 미통과)'
NAN = float('nan')


def stage(as_of) -> str:
    t = pd.Timestamp(as_of)
    if t < REPORT_FROM:
        return S_RECORD
    return S_JUDGE if t >= JUDGE_FROM else S_REPORT


def _day(t) -> str | None:
    return None if t is None else pd.Timestamp(t).strftime('%Y-%m-%d')


def _measure(nav: pd.Series, bench: pd.Series, start_cost) -> dict:
    """windows_pair 방식 구간 + 이긴 비율·사슬·DSR. nav는 줄의 첫 유효 날부터."""
    nav = nav.astype(float)
    bench = bench.astype(float).reindex(nav.index)
    starts = W.month_starts(nav.index)
    wr = W.window_returns(nav, starts, start_cost=start_cost)
    wb = W.window_returns(bench, starts)
    both = wr.index.intersection(wb.index)
    wr, wb = wr.loc[both], wb.loc[both]
    cr, cb = W.chain_mean(wr), W.chain_mean(wb)
    return {
        '구간 수': int(len(wr)),
        '이긴 비율': W.win_rate(wr, wb),
        '줄 사슬': cr, '기준 사슬': cb, '사슬 차이': cr - cb,
        'DSR': M.deflated_sharpe_excess(nav, bench, N_TRIALS),
        '첫 구간 시작': _day(wr.index[0]) if len(wr) else None,
    }


def _clean(s) -> pd.Series:
    if s is None:
        return pd.Series(dtype=float, index=pd.DatetimeIndex([]))
    return pd.Series(s).sort_index()


def _ge(a: float, bar: float) -> bool:
    return not math.isnan(a) and a >= bar


def judge_line(nav, bench, as_of, start_cost=None) -> dict:
    as_of = pd.Timestamp(as_of)
    nav, bench = _clean(nav), _clean(bench)
    nav = nav.loc[nav.index <= as_of]                                  # ① 미래 값 버림
    bench = bench.loc[bench.index <= as_of]
    st = stage(as_of)
    first = nav.first_valid_index()
    nav = nav.loc[first:] if first is not None else nav.iloc[:0]
    head = {'단계': st, '첫 날': _day(first), '마지막 날': _day(nav.index[-1]) if len(nav) else None,
            '기록 날 수': int(nav.notna().sum())}
    if st == S_RECORD:                                                 # ② 수익 계산 없음
        return head
    if first is None:
        return {**head, '상태': S_REPORT, '구간 수': 0, '이긴 비율': NAN, '줄 사슬': NAN,
                '기준 사슬': NAN, '사슬 차이': NAN, 'DSR': NAN, 'N': N_TRIALS}
    # ③ 조기 탈락 — 검사일 하루만
    cand = nav.index[nav.index >= first + pd.DateOffset(months=EARLY_STOP_MONTHS)]
    if len(cand):
        check = cand[0]
        m = _measure(nav.loc[:check], bench.loc[:check], start_cost)
        d, w = m['사슬 차이'], m['이긴 비율']
        if not math.isnan(d) and not math.isnan(w) and d < 0 and w < 0.5:
            return {**head, '마지막 날': _day(check), '기록 날 수': int(nav.loc[:check].notna().sum()),
                    '상태': ST_OUT, '탈락 검사일': _day(check), '구간 수': m['구간 수'],
                    '이긴 비율': w, '사슬 차이': d, 'N': N_TRIALS}
    # ④ 보고·판정
    m = _measure(nav, bench, start_cost)
    status = S_REPORT
    if st == S_JUDGE and m['구간 수'] >= MIN_WINDOWS:
        ok = _ge(m['이긴 비율'], WIN_BAR) and m['사슬 차이'] > 0 and _ge(m['DSR'], DSR_BAR)
        status = ST_PASS if ok else ST_FAIL
    return {**head, '상태': status, **m, 'N': N_TRIALS}


def judge_all(navs: dict, benches: dict, as_of, start_cost: dict | None = None) -> dict:
    """줄마다 결과 + 'N'(늘 12). 줄 이름은 LIVE_LINES 안이어야 한다."""
    start_cost = start_cost or {}
    for k in (*navs, *benches, *start_cost):
        if k not in LIVE_LINES:
            raise ValueError(f'실시간 줄이 아닌 이름: {k}')
    out = {ln: judge_line(navs.get(ln), benches.get(ln), as_of, start_cost.get(ln)) for ln in LIVE_LINES}
    if stage(as_of) == S_JUDGE:                                        # 순서 관문 P2 → P3 → P4
        for prev, ln in zip(SEQ, SEQ[1:]):
            r = out[ln]
            if r.get('상태') in (ST_PASS, ST_FAIL) and out[prev].get('상태') != ST_PASS:
                r['상태'] = ST_SKIP
    out['N'] = N_TRIALS
    return out
