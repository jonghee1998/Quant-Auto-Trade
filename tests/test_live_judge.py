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
    assert len(J.LIVE_LINES) == 13 == J.N_TRIALS and 'V1_VMT' in J.LIVE_LINES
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
    assert r['N'] == 13
    assert r['P2_TRNDX']['상태'] == '미달'
    for k in ('P3_RIDGE', 'P4_HGB'):
        assert r[k]['상태'] == '판정 안 함(앞 단계 미통과)'
        assert r[k]['구간 수'] >= 13 and 'DSR' in r[k] and r[k]['이긴 비율'] >= 0.55
    rep = J.judge_all(navs, benches, '2028-03-01')
    for k in ('P3_RIDGE', 'P4_HGB'):
        assert rep[k]['상태'] == '보고만' and '이긴 비율' in rep[k]
    assert rep['N'] == 13


def test_sequence_passes_through_when_p2_passes():
    navs = {'P2_TRNDX': GOOD, 'P3_RIDGE': GOOD, 'P4_HGB': BENCH}
    r = J.judge_all(navs, {k: BENCH for k in navs}, '2029-03-01')
    assert [r[k]['상태'] for k in J.SEQ] == ['통과', '통과', '미달']


def test_n_always_thirteen_and_unknown_name_rejected():
    assert J.judge_all({}, {}, '2027-01-01')['N'] == 13
    assert J.judge_all({'B1_TILT': GOOD}, {'B1_TILT': BENCH}, '2029-03-01')['N'] == 13
    with pytest.raises(ValueError):
        J.judge_all({'B_SPX': GOOD}, {'B_SPX': BENCH}, '2029-03-01')


# ---------------------------------------------------------------- 기록 → 평가액 (가짜 코드·합성 가격)
C = 0.001
D5 = list(pd.bdate_range('2026-12-07', periods=5))


def px_table(days, **cols):
    return pd.DataFrame({k: [float(x) if x is not None else np.nan for x in v] for k, v in cols.items()}, index=pd.DatetimeIndex(days))


def recs_single(days, held, key='rules', line='C1_RM12'):
    out = []
    for i, d in enumerate(days):
        nxt = held[i + 1] if i + 1 < len(held) else held[i]
        out.append({'date': str(d.date()), key: {line: {'오늘': held[i], '내일': nxt}}})
    return out


def test_cost_constants():
    assert J.COST['P1_MIX'] == J.COST['P2_TRNDX'] == J.COST['B1_TILT'] == J.COST['E2_QUAL'] == 0.0005
    assert J.COST['B_8020'] == J.COST['C1_RM12'] == J.R10.Knobs().cost
    assert J.BENCH_SOURCE['B_8020'] == J.BENCH_SOURCE['B1_TILT'] == 'r10'
    assert J.BENCH_SOURCE['P1_MIX'] == J.BENCH_SOURCE['K1_ABN'] == 'cand'


def test_single_same_asset_is_price_ratio():
    px = px_table(D5, TEST01=[100, 101, 99, 105, 110])
    nav, cnt = J.nav_single(recs_single(D5, ['TEST01'] * 5, line='E2_QUAL'), 'E2_QUAL', px, 0.0005)
    assert nav.iloc[0] == 1.0
    assert np.allclose(nav.to_numpy(), px['TEST01'].to_numpy() / 100)
    assert cnt == {'채운 날': 0, '건너뛴 날': 0}


def test_single_one_day_late_fill_and_switch_cost_x2():
    px = px_table(D5, TEST01=[100, 110, 121, 121, 121], TEST02=[100, 100, 100, 50, 50])
    # d1 종가 뒤 신호 '내일 TEST02' → d1 기록 '오늘'은 아직 TEST01, d2 기록부터 TEST02
    held = ['TEST01', 'TEST01', 'TEST02', 'TEST02', 'TEST02']
    nav, _ = J.nav_single(recs_single(D5, held, key='lines', line='P2_TRNDX'), 'P2_TRNDX', px, C)
    assert nav.iloc[1] == pytest.approx(1.10)
    assert nav.iloc[2] == pytest.approx(1.21 * (1 - 2 * C))          # d1→d2는 옛 자산 TEST01, d2 종가에 × 2
    assert nav.iloc[3] == pytest.approx(1.21 * (1 - 2 * C) * 0.5)    # 그 뒤 TEST02


def test_single_cash_switch_x1():
    px = px_table(D5, U=[100, 110, 120, 130, 140], C=[1, 1, 1, 1, 1])
    held = ['U', 'C', 'C', 'U', 'U']
    nav, _ = J.nav_single(recs_single(D5, held), 'C1_RM12', px, C)
    assert nav.iloc[1] == pytest.approx(1.10 * (1 - C))
    assert nav.iloc[2] == pytest.approx(1.10 * (1 - C))
    assert nav.iloc[3] == pytest.approx(1.10 * (1 - C) ** 2)
    assert nav.iloc[4] == pytest.approx(1.10 * (1 - C) ** 2 * 140 / 130)


def test_price_gap_forward_filled_and_counted():
    px = px_table(D5, TEST01=[100, None, None, 130, 140])
    nav, cnt = J.nav_single(recs_single(D5, ['TEST01'] * 5, line='D2_NDX'), 'D2_NDX', px, 0.0005)
    assert nav.iloc[1] == nav.iloc[2] == 1.0                          # 빈 날 수익 0
    assert nav.iloc[3] == pytest.approx(1.30)                         # 그 사이 움직임이 한꺼번에
    assert cnt['채운 날'] == 2


def test_record_day_missing_from_prices_skipped():
    px = px_table([D5[0], D5[1], D5[3], D5[4]], TEST01=[100, 110, 120, 130])
    nav, cnt = J.nav_single(recs_single(D5, ['TEST01'] * 5, line='E2_QUAL'), 'E2_QUAL', px, 0.0005)
    assert cnt['건너뛴 날'] == 1 and len(nav) == 4
    assert nav.iloc[-1] == pytest.approx(1.30)


def test_shuffled_records_sorted():
    px = px_table(D5, TEST01=[100, 110, 121, 121, 121], TEST02=[100, 100, 100, 50, 50])
    held = ['TEST01', 'TEST01', 'TEST02', 'TEST02', 'TEST02']
    recs = recs_single(D5, held, line='C1_JAN')
    a, _ = J.nav_single(recs, 'C1_JAN', px, C)
    b, _ = J.nav_single([recs[i] for i in (3, 0, 4, 2, 1)], 'C1_JAN', px, C)
    pd.testing.assert_series_equal(a, b)
    assert b.index.is_monotonic_increasing


def rec8020(d, share, due):
    return {'date': str(pd.Timestamp(d).date()), 'rules': {'B_8020': {'한국 몫': share, '내일 다시 맞춤': due}}}


def test_8020_drift_no_cost_then_rebalance_cost():
    days = D5[:4]
    px = px_table(days, U=[100, 100, 100, 100], K=[100, 150, 150, 150])
    # d0 몫 0.2 → d1 K +50%: 흘러간 몫 0.3/1.1. d1 기록 몫은 흘러 바뀌었지만 다시 맞추지 않음 → 비용 0
    s1 = 0.3 / 1.1
    recs = [rec8020(days[0], 0.2, False), rec8020(days[1], s1, True), rec8020(days[2], 0.2, False), rec8020(days[3], 0.2, False)]
    nav, _ = J.nav_8020(recs, px, C)
    assert nav.iloc[1] == pytest.approx(1.1)                           # 비용 없음
    assert nav.iloc[2] == pytest.approx(1.1 * (1 - 2 * abs(s1 - 0.2) * C))   # 맞춘 날(d1 '내일 다시 맞춤')만 비용
    assert nav.iloc[3] == pytest.approx(nav.iloc[2])


def test_8020_year_change_rebalances():
    days = pd.DatetimeIndex(['2027-12-30', '2027-12-31', '2028-01-03'])
    px = px_table(days, U=[100, 100, 100], K=[100, 100, 200])
    recs = [rec8020(days[0], 0.2, False), rec8020(days[1], 0.2, False), rec8020(days[2], 0.2, False)]
    nav, _ = J.nav_8020(recs, px, C)
    s2 = 0.4 / 1.2
    assert nav.iloc[1] == 1.0
    assert nav.iloc[2] == pytest.approx(1.2 * (1 - 2 * abs(s2 - 0.2) * C))


def rectilt(d, today, nxt, change):
    return {'date': str(pd.Timestamp(d).date()), 'rules': {'B1_TILT': {'오늘 K 몫': today, '내일 K 몫': nxt, '내일 맞춤': change}}}


def test_tilt_drifts_and_costs_only_after_rebalance():
    days = D5
    px = px_table(days, U=[100] * 5, K=[100, 200, 400, 400, 400])
    recs = [rectilt(days[0], 0.5, 0.5, False), rectilt(days[1], 0.5, 0.5, False),
            rectilt(days[2], 0.5, 0.8, True), rectilt(days[3], 0.8, 0.8, False), rectilt(days[4], 0.8, 0.8, False)]
    nav, _ = J.nav_tilt(recs, px, C)
    # 매일 0.5로 다시 가중하면 d2 = 1.5 × 1.5 = 2.25; 흘러가게 두면 K 몫이 커져 0.5·4 + 0.5 = 2.5
    assert nav.iloc[1] == pytest.approx(1.5)
    assert nav.iloc[2] == pytest.approx(2.5)
    s = 2.0 / 2.5                                                      # 흘러간 K 몫 0.8 → 목표 0.8: 비용 0
    assert nav.iloc[3] == pytest.approx(2.5 * (1 - 2 * abs(s - 0.8) * C))
    # 맞춤 날 비용이 실제로 생기는 경우: 목표 0.2
    recs[2] = rectilt(days[2], 0.5, 0.2, True)
    nav2, _ = J.nav_tilt(recs, px, C)
    assert nav2.iloc[2] == pytest.approx(2.5)                         # 맞춤 신호 날 자체는 비용 없음
    assert nav2.iloc[3] == pytest.approx(2.5 * (1 - 2 * 0.6 * C))
    assert nav2.iloc[4] == pytest.approx(nav2.iloc[3])


def test_recorded_nav_skips_leading_none_and_fills():
    recs = [{'date': '2026-12-07', 'nav': None}, {'date': '2026-12-09', 'nav': 1.05},
            {'date': '2026-12-08', 'nav': None}, {'date': '2026-12-10', 'nav': None}, {'date': '2026-12-11', 'nav': 2.1}]
    nav, cnt = J.nav_recorded(recs)
    assert str(nav.index[0].date()) == '2026-12-09'
    assert nav.tolist() == pytest.approx([1.0, 1.0, 2.0])
    assert cnt == {'채운 날': 1, '건너뛴 날': 0}


def test_p1_mix_same_returns_equal_and_yearly_rebalance_cost():
    days = pd.bdate_range('2027-12-27', '2028-01-07')
    same = pd.Series(np.linspace(1, 1.2, len(days)), index=days)
    navs = {k: same for k in J.P1_PARTS}
    nav, _ = J.nav_p1_mix(navs, 0.0005)
    assert nav.index[0] == days[1]                                     # 다섯 줄이 모두 기록된 첫 날의 다음 거래일
    assert np.allclose(nav.to_numpy(), (same / same.iloc[1]).iloc[1:].to_numpy())
    # 한 줄만 오르면 비중이 흘러 바뀌고, 해 첫 거래일(2028-01-03) 다음 날에만 비용
    up = pd.Series([1.0] * len(days), index=days)
    up[days >= '2027-12-29'] = 2.0
    navs2 = {k: pd.Series(1.0, index=days) for k in J.P1_PARTS} | {'E2_QUAL': up}
    nav2, _ = J.nav_p1_mix(navs2, 0.0005)
    jan3, jan4 = pd.Timestamp('2028-01-03'), pd.Timestamp('2028-01-04')
    assert nav2.loc['2027-12-29'] == pytest.approx(1.2)
    assert nav2.loc[jan3] == pytest.approx(1.2)                        # 신호 날 비용 없음
    w = np.array([2, 1, 1, 1, 1]) / 6
    assert nav2.loc[jan4] == pytest.approx(1.2 * (1 - 0.0005 * np.abs(w - 0.2).sum()))
    assert nav2.iloc[-1] == pytest.approx(nav2.loc[jan4])


def test_p1_mix_start_waits_for_all_five():
    days = pd.bdate_range('2026-12-07', periods=6)
    navs = {k: pd.Series(1.0, index=days) for k in J.P1_PARTS}
    navs['B1_TILT'] = pd.Series(1.0, index=days[2:])
    nav, cnt = J.nav_p1_mix(navs, 0.0005)
    assert nav.index[0] == days[3] and nav.iloc[0] == 1.0
    assert cnt['채운 날'] == 0


def test_start_cost_zero_on_cash():
    days = pd.bdate_range('2026-12-07', '2027-02-26')
    held = pd.Series('U', index=days, dtype=object)
    held[days >= '2027-01-01'] = 'C'
    held[days >= '2027-02-01'] = 'K'
    sc = J.start_cost(pd.Series(1.0, index=days), 0.001, held)
    assert sc.tolist() == [0.001, 0.0, 0.001]


def test_no_network_imports_at_top():
    import pathlib
    top = [ln for ln in pathlib.Path(J.__file__).read_text(encoding='utf-8').splitlines()
           if ln.startswith(('import ', 'from '))]
    assert not [ln for ln in top if any(m in ln for m in ('requests', 'urllib', 'psycopg', 'boto3'))]


# ---------------------------------------------------------------- 잠긴 명령 run / etf_table / r10_table (가짜 store·가짜 코드·합성 가격)
FAKE = {'B_SPX': 'TEST01', 'E2_QUAL': 'TEST02', 'C1_JAN': 'TEST03', 'D1_HDIV': 'TEST04', 'D2_NDX': 'TEST05'}
PROFIT_KEYS = {'이긴 비율', '줄 사슬', '기준 사슬', '사슬 차이', 'DSR', '구간 수'}
FOUR = ('B_8020', 'C1_RM12', 'B1_TILT', 'P1_MIX')
LDAYS = pd.bdate_range('2026-12-07', '2029-02-28')


class MemStore:
    def __init__(self):
        self.j, self.reads = {}, []

    def get_json(self, name, default=None):
        self.reads.append(name)
        return self.j.get(name, default)

    def put_json(self, name, obj):
        self.j[name] = __import__('json').loads(__import__('json').dumps(obj))


def _walk(seed, n, mu=0.0003, sd=0.01):
    return 100 * np.cumprod(1 + np.random.default_rng(seed).normal(mu, sd, n))


def fake_prices(idx=LDAYS):
    n = len(idx)
    etf = pd.DataFrame({c: _walk(i + 10, n) for i, c in enumerate(FAKE.values())}, index=idx)
    for s, ln in J.L16.SLEEVE_OF.items():
        etf[s] = etf[FAKE[ln]]
    r10 = pd.DataFrame({'U': _walk(31, n), 'K': _walk(32, n), 'C': np.cumprod(np.full(n, 1.0001))}, index=idx)
    return {'r10': r10, 'etf': etf, 'spy': pd.Series(_walk(33, n), index=idx)}


def fake_store(idx=LDAYS):
    st = MemStore()
    ds = [str(d.date()) for d in idx]
    for root, extra in ((J.L10.ROOT, {}), (J.LC.ROOT, {'picks': FAKE}), (J.L16.ROOT, {}), (J.L18.ROOT, {}), (J.L21.ROOT, {})):
        st.j[f'{root}/index.json'] = {'days': ds, **extra}
    k1 = _walk(41, len(idx))
    for i, d in enumerate(idx):
        day = ds[i]
        rm = 'K' if (i // 60) % 2 else 'U'
        st.j[f'{J.L10.ROOT}/{day}.json'] = {'date': day, 'rules': {
            'B_SPX': {'오늘': 'U', '내일': 'U'}, 'C1_RM12': {'오늘': rm, '내일': rm},
            'B_8020': {'한국 몫': 0.2, '내일 다시 맞춤': False}}}
        jan = FAKE['C1_JAN'] if d.month == 1 else FAKE['B_SPX']
        st.j[f'{J.LC.ROOT}/{day}.json'] = {'date': day, 'picks': FAKE, 'rules': {
            **{ln: {'오늘': FAKE[ln], '내일': FAKE[ln]} for ln in ('B_SPX', 'E2_QUAL', 'D1_HDIV', 'D2_NDX')},
            'C1_JAN': {'오늘': jan, '내일': jan},
            'B1_TILT': {'오늘 K 몫': 0.5, '내일 K 몫': 0.5, '내일 맞춤': False}}}
        st.j[f'{J.L16.ROOT}/{day}.json'] = {'date': day, 'lines': {
            'P2_TRNDX': {'오늘': 'U', '내일': 'U'}, 'P3_RIDGE': {'오늘': 'NDX', '내일': 'NDX'}, 'P4_HGB': {'오늘': 'QUAL', '내일': 'QUAL'}}}
        st.j[f'{J.L18.ROOT}/{day}.json'] = {'date': day, 'nav': None if i < 3 else float(k1[i])}
        st.j[f'{J.L21.ROOT}/{day}.json'] = {'date': day, '기록': {'V1_VMT': {'nav': float(k1[i]) / 100}, 'V0_MT': {'nav': 1.0}}}
    return st


def _log():
    lines = []
    return lines, lines.append


def _no_secret_in_log(lines):
    text = '\n'.join(lines)
    assert '%' not in text
    assert not any(c in text for c in FAKE.values())
    assert not any(k in text for k in ('이긴', '사슬', 'DSR', '몫'))


def test_record_only_stage_no_prices_no_profit(monkeypatch):
    def boom(*a, **k):
        raise AssertionError('수익 계산 경로에 들어감')
    for f in ('build_navs', 'judge_all', 'nav_single', 'nav_8020', 'nav_tilt', 'nav_recorded', 'nav_v1', 'nav_p1_mix'):
        monkeypatch.setattr(J, f, boom)
    st = fake_store()
    lines, log = _log()
    r = J.run(st, None, '2027-06-01', log=log)
    assert r['단계'] == '기록만' and r['N'] == 13
    for ln in J.LIVE_LINES:
        x = r['줄'][ln]
        assert not (set(x) & PROFIT_KEYS)
        assert x['상태'] == '기록만' and x['첫 날'] == '2026-12-07' and x['마지막 날'] == '2027-06-01'
        assert x['기록 날 수'] == len(pd.bdate_range('2026-12-07', '2027-06-01'))
    saved = st.j['ledger/judge/v1/2027-06-01.json']
    assert not any(set(v) & PROFIT_KEYS for v in saved['줄'].values())
    _no_secret_in_log(lines)
    assert any('기록만' in ln for ln in lines)


def test_judge_stage_saves_statuses():
    st = fake_store()
    lines, log = _log()
    r = J.run(st, fake_prices(), '2029-01-15', log=log)
    assert r['단계'] == '판정 가능' and r['N'] == 13 and r['저장'] is True
    path = 'ledger/judge/v1/2029-01-15.json'
    assert r['경로'] == path and path in st.j
    ok = {'통과', '미달', '탈락(기록 멈춤)', '판정 안 함(앞 단계 미통과)', '보고만'}
    for ln in J.LIVE_LINES:
        assert r['줄'][ln]['상태'] in ok, ln
        assert st.j[path]['줄'][ln]['상태'] == r['줄'][ln]['상태']
    assert r['줄']['C1_JAN']['구간 수'] >= 13
    _no_secret_in_log(lines)


def test_existing_judge_file_not_overwritten():
    st = fake_store()
    st.j['ledger/judge/v1/2029-01-15.json'] = {'old': 1}
    lines, log = _log()
    r = J.run(st, fake_prices(), '2029-01-15', log=log)
    assert r['저장'] is False and st.j['ledger/judge/v1/2029-01-15.json'] == {'old': 1}
    assert any('덮어쓰지 않음' in ln for ln in lines)


def test_records_after_as_of_ignored():
    as_of = '2028-12-15'
    base = J.run(fake_store(pd.bdate_range('2026-12-07', as_of)), fake_prices(), as_of, log=lambda *_: None)
    st = fake_store()
    for k in list(st.j):                                                # 뒤 날짜 기록을 망가뜨려도 결과 같음
        if k[-15:-5] > as_of and not k.endswith('index.json'):
            st.j[k] = {'date': k[-15:-5], 'rules': {'C1_RM12': {'오늘': 'ZZZ'}}, 'nav': -1}
    r = J.run(st, fake_prices(), as_of, log=lambda *_: None)
    assert not [n for n in st.reads if n.endswith('.json') and not n.endswith('index.json') and n[-15:-5] > as_of]
    assert repr(r['줄']) == repr(base['줄'])


def test_no_r10_prices_four_lines_no_data():
    p = fake_prices()
    del p['r10']
    lines, log = _log()
    r = J.run(fake_store(), p, '2029-01-15', log=log)
    assert r['N'] == 13
    for ln in FOUR:
        assert r['줄'][ln]['상태'] == '자료 없음'
        assert r['줄'][ln]['기록 날 수'] > 0
    for ln in set(J.LIVE_LINES) - set(FOUR):
        assert r['줄'][ln]['상태'] != '자료 없음', ln
    _no_secret_in_log(lines)


def test_report_stage_without_prices_all_no_data():
    r = J.run(fake_store(), None, '2028-01-14', log=lambda *_: None)
    assert r['단계'] == '보고만' and all(r['줄'][ln]['상태'] == '자료 없음' for ln in J.LIVE_LINES)


def test_empty_store_no_data_not_stopped():
    r = J.run(MemStore(), fake_prices(), '2029-01-15', log=lambda *_: None)
    assert r['N'] == 13 and all(r['줄'][ln]['상태'] == '자료 없음' for ln in J.LIVE_LINES)


def test_etf_table_has_all_pick_codes_and_sleeves():
    cal = pd.bdate_range('2027-01-04', periods=6)
    rows = [{'date': d, 'code': c, 'close': 100.0 + i + 10 * j} for i, d in enumerate(cal) for j, c in enumerate(FAKE.values())]
    rows.append({'date': cal[0], 'code': 'TEST99', 'close': 1.0})
    t = J.etf_table(pd.DataFrame(rows), cal, FAKE)
    assert set(t.columns) == set(FAKE.values()) | {'U', 'NDX', 'HDIV', 'QUAL'}
    assert 'TEST03' in t.columns                                        # C1_JAN 소형주 ETF
    assert t['U'].tolist() == t['TEST01'].tolist()
    assert t['NDX'].tolist() == t['TEST05'].tolist()
    part = J.etf_table(pd.DataFrame(rows), cal, {k: v for k, v in FAKE.items() if k != 'D2_NDX'})
    assert 'NDX' not in part.columns and 'TEST05' not in part.columns and 'U' in part.columns


def test_r10_table_uses_kodex_nav_and_as_of(monkeypatch):
    seen = {}
    idx = pd.bdate_range('2027-01-04', periods=4)
    lvl = {'U': pd.Series(1.0, index=idx), 'K': pd.Series(2.0, index=idx), 'C': pd.Series(3.0, index=idx), 'X': pd.Series(9.0, index=idx)}

    def fake_build(k, spy, fx, rate, **kw):
        seen.update(kw, k=k)
        return type('A', (), {'level': lvl})()
    monkeypatch.setattr(J.R10, 'kodex_k', lambda i, e: (pd.Series(1.0, index=idx), {}))
    monkeypatch.setattr(J.R10, 'build_assets', fake_build)
    inp = J.R10.Inputs(idx=pd.DataFrame(), etf=pd.DataFrame(), spy=pd.Series(dtype=float), fx=pd.Series(dtype=float), rate=pd.Series(dtype=float))
    t = J.r10_table(inp, '2027-01-07')
    assert list(t.columns) == ['U', 'K', 'C'] and t['K'].tolist() == [2.0] * 4
    assert seen['end'] == pd.Timestamp('2027-01-07') and seen['k_kind'] == J.R10.K_NAV
    monkeypatch.setattr(J.R10, 'kodex_k', lambda i, e: (None, {}))
    assert J.r10_table(inp, '2027-01-07') is None


def test_main_without_r2_keys(monkeypatch, capsys):
    for k in ('R2_ACCESS_KEY_ID', 'R2_SECRET_ACCESS_KEY', 'R2_ENDPOINT', 'R2_BUCKET'):
        monkeypatch.delenv(k, raising=False)
    assert J.main() == 0
    assert 'R2 키 없음' in capsys.readouterr().out


def test_main_year_file_missing_leaves_no_judge_file(monkeypatch):
    """판정 파일은 한 번만 쓰는 기록 → 목록에는 있는 해의 parquet이 없으면 RuntimeError로 끝나고 아무것도 쓰지 않는다."""
    from quant.dl import store as S
    ds = pd.bdate_range('2027-01-04', periods=6)
    etf = pd.DataFrame([{'date': d, 'code': c, 'close': 100.0 + i, 'value': 1e6 + i} for i, d in enumerate(ds) for c in [*FAKE.values(), '069500']])

    def filled():
        st = MemStore()
        st.frames, st.puts = {}, []
        for what in ('idx', 'etf', 'etf_all'):
            st.j[f'kr/{what}/manifest.json'] = {str(d.date()): 1 for d in ds}
            st.frames[f'kr/{what}/2027.parquet'] = etf[['date']].drop_duplicates() if what == 'idx' else etf
        st.j[f'{J.LC.ROOT}/index.json'] = {'days': [], 'picks': FAKE}
        st.get_frame = st.frames.get
        st.put_json = lambda k, v: st.puts.append(k)
        return st

    monkeypatch.setattr(J, 'stage', lambda as_of: '보고만')
    monkeypatch.setattr(S, 'configured', lambda: True)
    monkeypatch.delenv('DATABASE_URL', raising=False)
    ok = filled()
    assert list(J._etf_prices(ok, FAKE).index) == list(ds)
    monkeypatch.setattr(S, 'R2', lambda: ok)
    assert J.main() == 0 and len(ok.puts) == 1                             # 자료가 다 있으면 판정 파일 하나
    for what in ('idx', 'etf', 'etf_all'):
        st = filled()
        del st.frames[f'kr/{what}/2027.parquet']
        with pytest.raises(RuntimeError):
            J._etf_prices(st, FAKE)
        monkeypatch.setattr(S, 'R2', lambda: st)
        with pytest.raises(RuntimeError):
            J.main()
        assert st.puts == []


def test_dbconn_import_only_inside_main():
    import ast
    import pathlib
    src = pathlib.Path(J.__file__).read_text(encoding='utf-8')
    assert 'import psycopg' not in src and 'from psycopg' not in src

    def hits(node):
        return [n.lineno for n in ast.walk(node) if isinstance(n, (ast.Import, ast.ImportFrom)) and 'dbconn' in ast.unparse(n)]
    tree = ast.parse(src)
    main = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'main')
    assert hits(main) and hits(main) == hits(tree)


# ---------------------------------------------------------------- 21차 V1_VMT 줄
def test_v1_record_only_never_touches_prices():
    class Boom(dict):
        def __getitem__(self, k):
            raise AssertionError('가격을 읽음')
        get = __getitem__
    lines, log = _log()
    r = J.run(fake_store(), Boom(), '2027-06-01', log=log)
    x = r['줄']['V1_VMT']
    assert x['상태'] == '기록만' and x['첫 날'] == '2026-12-07' and x['마지막 날'] == '2027-06-01'
    assert x['기록 날 수'] == len(pd.bdate_range('2026-12-07', '2027-06-01')) and not (set(x) & PROFIT_KEYS)


def test_v1_no_records_is_no_data_and_n_stays():
    st = fake_store()
    for k in [k for k in st.j if k.startswith(J.L21.ROOT)]:
        del st.j[k]
    r = J.run(st, fake_prices(), '2029-01-15', log=lambda *_: None)
    assert r['줄']['V1_VMT']['상태'] == '자료 없음' and r['줄']['V1_VMT']['기록 날 수'] == 0 and r['N'] == 13
    assert r['줄']['C1_JAN']['상태'] != '자료 없음'


def test_v1_judged_against_spy_with_recorded_nav_and_start_cost():
    assert J.BENCH_SOURCE['V1_VMT'] == 'spy' and J.START_COST_REC['V1_VMT'] == 0.0015
    recs = [{'date': d, '기록': {'V1_VMT': {'nav': n}}} for d, n in (('2027-01-04', 2.0), ('2027-01-05', 3.0), ('2027-01-06', 1.0))]
    nav, cnt = J.nav_v1(recs)
    assert nav.tolist() == [1.0, 1.5, 0.5] and cnt['채운 날'] == 0
    st = fake_store()
    p = fake_prices()
    navs, benches, sc, _ = J.build_navs({'r21': J.read_book(st, J.L21.ROOT, '2029-01-15')}, p, FAKE)
    assert benches['V1_VMT'].equals(p['spy'].astype(float).sort_index().ffill())
    assert (sc['V1_VMT'] == 0.0015).all() and len(sc['V1_VMT']) >= 13
    r = J.run(st, p, '2029-01-15', log=lambda *_: None)
    assert r['줄']['V1_VMT']['구간 수'] >= 13 and r['줄']['V1_VMT']['N'] == 13


def test_v1_without_spy_is_no_data():
    p = fake_prices()
    del p['spy']
    r = J.run(fake_store(), p, '2029-01-15', log=lambda *_: None)
    assert r['줄']['V1_VMT']['상태'] == '자료 없음' and r['줄']['V1_VMT']['기록 날 수'] > 0
