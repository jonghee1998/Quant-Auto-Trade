"""실시간 줄 판정 핵심 — 합성 일별 평가액(가짜 날짜·숫자)만, 인터넷 없음."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from quant.forecast import live_judge as J

REC_KEYS = {'단계', '첫 날', '마지막 날', '기록 날 수'}
OUT = '탈락(기록 멈춤)'


def days(a, b):
    return pd.bdate_range(a, b)


def bench_nav(idx, seed=1, mu=0.0003, sd=0.008):
    r = np.random.default_rng(seed).normal(mu, sd, len(idx))
    return pd.Series(100 * np.cumprod(1 + r), index=idx), r


def line_from(idx, bench_r, extra, seed=2, noise=0.002):
    """기준 일수익 + 초과(평균 extra, 흔들림 noise)."""
    ex = np.random.default_rng(seed).normal(extra, noise, len(idx))
    return pd.Series(100 * np.cumprod(1 + bench_r + ex), index=idx)


IDX = days('2026-12-07', '2029-03-30')
BENCH, BR = bench_nav(IDX)
GOOD = line_from(IDX, BR, 0.0006)


def test_constants():
    assert len(J.LIVE_LINES) == 12 == J.N_TRIALS
    assert 'B_SPX' not in J.LIVE_LINES


def test_stage_gates():
    assert J.stage('2027-11-30') == '기록만'
    assert J.stage('2027-12-01') == '보고만'
    assert J.stage('2028-11-30') == '보고만'
    assert J.stage('2028-12-01') == '판정 가능'


def test_record_only_keys_even_when_bad_and_past_24_months():
    idx = days('2025-01-02', '2027-12-31')
    b, br = bench_nav(idx)
    bad = line_from(idx, br, -0.001)
    r = J.judge_line(bad, b, '2027-11-30')
    assert set(r) == REC_KEYS
    assert r['단계'] == '기록만'


def test_report_stage_before_judge_date():
    for d in ('2027-12-01', '2028-11-30'):
        r = J.judge_line(GOOD, BENCH, d)
        assert r['상태'] == '보고만' and r['단계'] == '보고만'


def test_pass_with_noisy_positive_excess():
    r = J.judge_line(GOOD, BENCH, '2029-03-01')
    assert r['단계'] == '판정 가능' and r['구간 수'] >= 13
    assert r['이긴 비율'] >= 0.55 and r['사슬 차이'] > 0 and r['DSR'] >= 0.5
    assert r['상태'] == '통과'


def test_same_as_bench_is_loss_not_pass():
    r = J.judge_line(BENCH, BENCH, '2029-03-01')
    assert r['이긴 비율'] == 0.0 and r['상태'] == '미달'


def test_zero_wiggle_excess_dsr_nan_is_fail():
    flat = pd.Series(1.0, index=IDX)                                   # 일수익 정확히 0
    dbl = pd.Series(2.0 ** np.arange(len(IDX)), index=IDX)             # 일수익 정확히 1
    r = J.judge_line(dbl, flat, '2029-03-01')
    assert math.isnan(r['DSR']) and r['이긴 비율'] == 1.0 and r['구간 수'] >= 13
    assert r['상태'] == '미달'


def test_twelve_windows_stays_report_only():
    idx = days('2027-01-04', '2029-03-30')
    r = J.judge_line(GOOD.reindex(idx), BENCH, '2028-12-01')
    assert r['단계'] == '판정 가능' and r['구간 수'] == 12 and r['상태'] == '보고만'
    r13 = J.judge_line(GOOD, BENCH, '2028-12-01')
    assert r13['구간 수'] == 13 and r13['상태'] == '통과'


def _early_case():
    idx = days('2025-01-02', '2028-12-29')
    b, br = bench_nav(idx, seed=5)
    return idx, b, br


def test_early_stop_and_stays_after_improvement():
    idx, b, br = _early_case()
    bad = line_from(idx, br, -0.0008)
    r = J.judge_line(bad, b, '2028-12-05')
    assert r['상태'] == OUT and '탈락 검사일' in r
    chk = pd.Timestamp(r['탈락 검사일'])
    assert chk >= pd.Timestamp('2027-01-02')
    better = bad.copy()
    after = better.index > chk
    better[after] = better[after] * np.linspace(1, 50, after.sum())
    r2 = J.judge_line(better, b, '2028-12-05')
    assert r2['상태'] == OUT and r2['탈락 검사일'] == r['탈락 검사일']


def test_good_at_check_day_not_dropped_after_decline():
    idx, b, br = _early_case()
    ok = line_from(idx, br, 0.0006)
    chk = idx[idx >= pd.Timestamp('2027-01-02')][0]
    worse = ok.copy()
    after = worse.index > chk
    worse[after] = worse[after] * np.linspace(1, 0.05, after.sum())
    r = J.judge_line(worse, b, '2028-12-05')
    assert r['상태'] != OUT and '탈락 검사일' not in r


def test_zero_windows_at_check_is_not_dropout():
    idx = days('2025-01-02', '2025-03-31').append(days('2027-01-04', '2028-12-29'))
    b, br = bench_nav(idx, seed=7)
    bad = line_from(idx, br, -0.002)
    r = J.judge_line(bad, b, '2028-12-05')
    assert r['상태'] != OUT and '탈락 검사일' not in r


def test_early_stop_uses_same_start_cost():
    idx, b, _ = _early_case()
    cost = pd.Series(0.01, index=idx)
    assert J.judge_line(b, b, '2028-12-05')['상태'] != OUT
    assert J.judge_line(b, b, '2028-12-05', cost)['상태'] == OUT


def test_future_values_ignored():
    as_of = '2028-12-01'
    base = J.judge_line(GOOD, BENCH, as_of)
    g2, b2 = GOOD.copy(), BENCH.copy()
    g2[g2.index > pd.Timestamp(as_of)] *= 0.01
    b2[b2.index > pd.Timestamp(as_of)] *= 7
    assert repr(base) == repr(J.judge_line(g2, b2, as_of))


def test_late_opened_line_windows_start_at_its_first_day():
    late = GOOD.copy()
    late[late.index < pd.Timestamp('2027-01-04')] = np.nan
    r = J.judge_line(late, BENCH, '2029-03-01')
    assert r['첫 날'] == '2027-01-04' and r['첫 구간 시작'] == '2027-01-04'
    assert r['구간 수'] >= 13


def test_sequence_gate_only_in_judge_stage():
    navs = {'P2_TRNDX': BENCH, 'P3_RIDGE': GOOD, 'P4_HGB': GOOD}
    benches = {k: BENCH for k in navs}
    r = J.judge_all(navs, benches, '2029-03-01')
    assert r['N'] == 12
    assert r['P2_TRNDX']['상태'] == '미달'
    for k in ('P3_RIDGE', 'P4_HGB'):
        assert r[k]['상태'] == '판정 안 함(앞 단계 미통과)'
        assert r[k]['구간 수'] >= 13 and 'DSR' in r[k] and r[k]['이긴 비율'] >= 0.55
    rep = J.judge_all(navs, benches, '2028-03-01')
    for k in ('P3_RIDGE', 'P4_HGB'):
        assert rep[k]['상태'] == '보고만' and '이긴 비율' in rep[k]
    assert rep['N'] == 12


def test_sequence_passes_through_when_p2_passes():
    navs = {'P2_TRNDX': GOOD, 'P3_RIDGE': GOOD, 'P4_HGB': BENCH}
    r = J.judge_all(navs, {k: BENCH for k in navs}, '2029-03-01')
    assert [r[k]['상태'] for k in J.SEQ] == ['통과', '통과', '미달']


def test_n_always_twelve_and_unknown_name_rejected():
    assert J.judge_all({}, {}, '2027-01-01')['N'] == 12
    assert J.judge_all({'B1_TILT': GOOD}, {'B1_TILT': BENCH}, '2029-03-01')['N'] == 12
    with pytest.raises(ValueError):
        J.judge_all({'B_SPX': GOOD}, {'B_SPX': BENCH}, '2029-03-01')
