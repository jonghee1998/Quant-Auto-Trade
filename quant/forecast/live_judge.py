"""실시간 줄 판정 핵심(순수 함수, 입출력 없음) — docs/LAB.md '주문 없는 실시간 장부'·'후보 장부' 규칙을 그대로 옮긴다.

- 날짜 관문: 2027-12-01 전 '기록만'(수익·승률·DSR·탈락 계산·출력 없음), 그 뒤 '보고만', 2028-12-01부터 '판정 가능'.
- 1년 구간(round13.windows_pair 방식): 줄 첫 날부터 자르고 기준을 같은 날짜로 맞춘다. 줄 쪽에만 start_cost 편도.
- 통과: 구간 13개 이상 · 이긴 비율 ≥ 0.55(같으면 짐) · 사슬 차이 > 0 · DSR ≥ 0.5(시도 수 N = 줄 수 13 고정, nan이면 미달).
- 조기 탈락: 줄 첫 날 + 24개월 이상인 첫 기록 날 한 번만 잰다. 사슬 차이 < 0 이고 이긴 비율 < 0.5면 이후 늘 탈락.
- 순서: '판정 가능'에서 P3는 P2 통과일 때만, P4는 P3 통과일 때만 통과/미달을 정한다.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from quant.forecast import ledger10 as L10
from quant.forecast import ledger16 as L16
from quant.forecast import ledger18 as L18
from quant.forecast import ledger21 as L21
from quant.forecast import ledger_cand as LC
from quant.forecast import round10 as R10
from quant.lab import metrics as M
from quant.lab import windows as W

LIVE_LINES = ('B_8020', 'C1_RM12', 'E2_QUAL', 'C1_JAN', 'D1_HDIV', 'D2_NDX',
              'B1_TILT', 'P1_MIX', 'P2_TRNDX', 'P3_RIDGE', 'P4_HGB', 'K1_ABN', 'V1_VMT')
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
    """줄마다 결과 + 'N'(늘 줄 수 13). 줄 이름은 LIVE_LINES 안이어야 한다."""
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


# ---------------------------------------------------------------- 기록 → 줄별 평가액(순수 함수, 가격 표는 인자로)
# 체결(10차·16차와 같음): 기록 d_i의 '오늘'을 (d_i 종가 → d_{i+1} 종가) 동안 들고, d_i의 '내일'은 d_{i+1} 종가에 체결.
# 첫 기록 날 평가액 = 1(첫 상태를 사는 비용 없음). 가격이 빈 날은 앞 값으로 채우고('채운 날'), 가격 표에 없는 기록 날은 건너뛴다('건너뛴 날').

COST_ETF = 0.0005                                                     # 후보·16차 편도 0.05%(LAB.md)
COST = {'P1_MIX': COST_ETF, 'P2_TRNDX': COST_ETF, 'P3_RIDGE': COST_ETF, 'P4_HGB': COST_ETF,
        'E2_QUAL': COST_ETF, 'C1_JAN': COST_ETF, 'D1_HDIV': COST_ETF, 'D2_NDX': COST_ETF, 'B1_TILT': COST_ETF,
        'B_8020': R10.Knobs().cost, 'C1_RM12': R10.Knobs().cost}
# 기준(구현 고정): 10차 줄·B1_TILT는 10차 표 'U'(같은 출처), 그 밖은 후보 장부 B_SPX ETF 종가.
BENCH_SOURCE = {ln: ('r10' if ln in ('B_8020', 'C1_RM12', 'B1_TILT') else 'spy' if ln == 'V1_VMT' else 'cand') for ln in LIVE_LINES}
# V1_VMT(21차)는 같은 DB의 SPY 수정 종가(달러)가 기준.
CASH = 'C'
W_8020 = 0.2                                                          # B_8020 한국 목표 몫
P1_PARTS = ('E2_QUAL', 'C1_JAN', 'D1_HDIV', 'D2_NDX', 'B1_TILT')


def _sorted(records) -> list[dict]:
    """날짜순, 같은 날짜가 여럿이면 마지막 것."""
    by = {}
    for r in records:
        by[pd.Timestamp(r['date'])] = r
    return [by[d] for d in sorted(by)]


def _rule(rec: dict, line: str) -> dict | None:
    """줄 기록 자리: 10차·후보는 rules, 16차는 lines."""
    for k in ('rules', 'lines'):
        v = (rec.get(k) or {}).get(line)
        if v is not None:
            return v
    return None


class _Px:
    """가격 표 조회: 빈 값은 앞 값으로 채우고 채운 날을 모은다."""

    def __init__(self, px: pd.DataFrame):
        px = px.sort_index()
        px.index = pd.DatetimeIndex(px.index)
        self.raw, self.fill = px, px.ffill()
        self.filled: set = set()

    def has(self, d) -> bool:
        return d in self.raw.index

    def at(self, d, a) -> float:
        v = self.raw.at[d, a]
        if pd.isna(v):
            self.filled.add(d)
            return float(self.fill.at[d, a])
        return float(v)

    def ret(self, d0, d1, a) -> float:
        """d0 종가 → d1 종가 수익. 현금 열이 없으면 0, 채운 뒤에도 값이 없으면(앞 값이 아예 없음) 0."""
        if a == CASH and a not in self.raw.columns:
            return 0.0
        p0, p1 = self.at(d0, a), self.at(d1, a)
        return 0.0 if (math.isnan(p0) or math.isnan(p1) or p0 == 0) else p1 / p0 - 1


def _prep(records, line: str, px: pd.DataFrame):
    recs = _sorted(r for r in records if _rule(r, line) is not None)
    P = _Px(px)
    kept = [r for r in recs if P.has(pd.Timestamp(r['date']))]
    return kept, [pd.Timestamp(r['date']) for r in kept], P, len(recs) - len(kept)


def _out(days, vals, P: _Px, skipped: int):
    return (pd.Series(vals, index=pd.DatetimeIndex(days), dtype=float),
            {'채운 날': len(P.filled & set(days[1:])), '건너뛴 날': skipped})


def _legs(a: str, b: str) -> int:
    return int(a != CASH) + int(b != CASH)


def nav_single(records, line: str, px: pd.DataFrame, cost: float):
    """'오늘'이 자산 하나(px 열 이름)인 줄. 다음 기록의 '오늘'이 바뀐 날 종가에 편도 × 2(현금 'C' 쪽은 × 1)."""
    recs, days, P, skipped = _prep(records, line, px)
    vals = []
    for i in range(len(recs)):
        if i == 0:
            vals.append(1.0)
            continue
        a0, a1 = _rule(recs[i - 1], line)['오늘'], _rule(recs[i], line)['오늘']
        v = vals[-1] * (1 + P.ret(days[i - 1], days[i], a0))
        if a1 != a0:
            v *= 1 - cost * _legs(a0, a1)
        vals.append(v)
    return _out(days, vals, P, skipped)


def held_series(records, line: str) -> pd.Series:
    """기록 날별 '오늘' 보유(start_cost에서 현금 날을 0으로 두는 데 쓴다)."""
    recs = _sorted(r for r in records if _rule(r, line) is not None)
    return pd.Series([_rule(r, line)['오늘'] for r in recs], index=pd.DatetimeIndex([r['date'] for r in recs]), dtype=object)


def start_cost(nav: pd.Series, cost: float, held: pd.Series | None = None) -> pd.Series:
    """1년 구간 시작일(month_starts(nav 날짜))마다 편도 cost. 그날 현금('C')을 들고 있으면 0."""
    starts = W.month_starts(nav.dropna().index)
    c = pd.Series(cost, index=starts, dtype=float)
    if held is not None:
        c[(held.reindex(starts) == CASH).to_numpy()] = 0.0
    return c


def _drift(s: float, rk: float, ru: float) -> tuple[float, float]:
    """K 몫 s로 구간 수익과 흘러간 K 몫."""
    gk, gu = s * (1 + rk), (1 - s) * (1 + ru)
    g = gk + gu
    return g - 1, (gk / g if g else s)


def nav_8020(records, px: pd.DataFrame, cost: float):
    """B_8020(round10.book_8020 방식): 구간 (d_i, d_{i+1}] 수익은 기록 d_i '한국 몫'으로 가중. d_i '내일 다시 맞춤'이거나
    해가 바뀌면 d_{i+1} 종가에 2 × |흘러간 몫 − 0.2| × 편도. 그 밖에는 기록 몫이 흘러 바뀌어도 비용 0. px: 10차 표 'U'·'K'."""
    line = 'B_8020'
    recs, days, P, skipped = _prep(records, line, px)
    vals = []
    for i in range(len(recs)):
        if i == 0:
            vals.append(1.0)
            continue
        d0, d1 = days[i - 1], days[i]
        r0 = _rule(recs[i - 1], line)
        g, s2 = _drift(float(r0['한국 몫']), P.ret(d0, d1, 'K'), P.ret(d0, d1, 'U'))
        v = vals[-1] * (1 + g)
        if r0.get('내일 다시 맞춤') or d1.year != d0.year:
            v *= 1 - cost * 2 * abs(s2 - W_8020)
        vals.append(v)
    return _out(days, vals, P, skipped)


def nav_tilt(records, px: pd.DataFrame, cost: float):
    """B1_TILT: 시작 K 몫 = 첫 기록 '오늘 K 몫'(비용 없음), 그 뒤 흘러가게(목표 몫으로 매일 다시 가중하지 않음). d_i '내일 맞춤'이면
    d_{i+1} 종가에 '내일 K 몫'으로 맞추고 2 × |흘러간 몫 − 새 목표| × 편도. px: 10차 표(K = KODEX 200 NAV + 분배금, U = SPY × 원/달러)."""
    line = 'B1_TILT'
    recs, days, P, skipped = _prep(records, line, px)
    vals, s = [], NAN
    for i in range(len(recs)):
        if i == 0:
            vals.append(1.0)
            s = float(_rule(recs[0], line)['오늘 K 몫'])
            continue
        d0, d1 = days[i - 1], days[i]
        r0 = _rule(recs[i - 1], line)
        g, s = _drift(s, P.ret(d0, d1, 'K'), P.ret(d0, d1, 'U'))
        v = vals[-1] * (1 + g)
        if r0.get('내일 맞춤'):
            tgt = float(r0['내일 K 몫'])
            v *= 1 - cost * 2 * abs(s - tgt)
            s = tgt
        vals.append(v)
    return _out(days, vals, P, skipped)


def nav_recorded(records):
    """K1_ABN: 기록 'nav'를 이어 붙인다(비용은 이미 들어 있음). 앞쪽 None은 버리고 첫 숫자로 나눠 1에서 시작, 중간 None은 앞 값('채운 날')."""
    days, vals, filled, base = [], [], 0, None
    for r in _sorted(records):
        x = r.get('nav')
        if base is None:
            if x is None:
                continue
            base = float(x)
        if x is None:
            filled += 1
            v = vals[-1]
        else:
            v = float(x) / base
        days.append(pd.Timestamp(r['date']))
        vals.append(v)
    return pd.Series(vals, index=pd.DatetimeIndex(days), dtype=float), {'채운 날': filled, '건너뛴 날': 0}


def nav_v1(records, line: str = 'V1_VMT'):
    """V1_VMT: 기록 '기록'[줄]['nav'](체결 비용이 이미 들어 있음)를 첫 숫자로 나눠 1에서 시작. 날짜순, 중간 None은 앞 값('채운 날')."""
    days, vals, filled, base = [], [], 0, None
    for r in _sorted(records):
        x = ((r.get('기록') or {}).get(line) or {}).get('nav')
        if base is None:
            if x is None:
                continue
            base = float(x)
        if x is None:
            filled += 1
            v = vals[-1]
        else:
            v = float(x) / base
        days.append(pd.Timestamp(r['date']))
        vals.append(v)
    return pd.Series(vals, index=pd.DatetimeIndex(days), dtype=float), {'채운 날': filled, '건너뛴 날': 0}


def nav_p1_mix(navs5: dict, cost: float):
    """P1_MIX(LAB.md 16차 식): 후보 5줄 평가액을 1/5씩. 시작 = 다섯 줄이 모두 기록된 첫 날의 다음 거래일(그날 종가에 1/5, 비용 없음).
    해마다 첫 거래일 종가 신호 → 다음 거래일 종가에 1/5로 되맞추며 바뀐 비중 합 × 편도. 그 사이에는 흘러가게.
    다섯 평가액은 같은 날짜(후보 장부 기록 날)로 맞추고, 한 줄만 빈 날은 앞 값으로 채운다('채운 날')."""
    df = pd.concat({k: pd.Series(navs5[k], dtype=float) for k in P1_PARTS}, axis=1).sort_index()
    df.index = pd.DatetimeIndex(df.index)
    gaps = (df.isna() & df.notna().cumsum().gt(0)).any(axis=1)        # 줄이 시작된 뒤 빈 날
    df = df.ffill()
    allin = df.notna().all(axis=1).to_numpy()
    if not allin.any() or int(allin.argmax()) + 1 >= len(df):
        return pd.Series(dtype=float, index=pd.DatetimeIndex([])), {'채운 날': 0, '건너뛴 날': 0}
    s0 = int(allin.argmax()) + 1
    days, a, n = df.index, df.to_numpy(), len(P1_PARTS)
    w = np.full(n, 1.0 / n)
    vals, due = [1.0], None
    for i in range(s0 + 1, len(days)):
        w = w * a[i] / a[i - 1]
        v = float(w.sum())
        if due == i:
            v *= 1 - cost * float(np.abs(w / w.sum() - 1.0 / n).sum())
            w, due = np.full(n, v / n), None
        elif days[i].year != days[i - 1].year:                           # 해 첫 거래일 종가 신호 → 다음 거래일 체결
            due = i + 1
        vals.append(v)
    out_days = days[s0:]
    return pd.Series(vals, index=out_days, dtype=float), {'채운 날': int(gaps.loc[out_days[1:]].sum()), '건너뛴 날': 0}


# ---------------------------------------------------------------- 잠긴 명령: 기록(R2) → 평가액 → 판정 → ledger/judge/v1/<as_of>.json
# 날짜 관문 '기록만'에서는 가격 표를 읽지도 평가액을 만들지도 않는다(줄마다 기록 날 수·첫 날·마지막 날만).
# 공개 로그에는 단계·줄별 상태 단어·건수·날짜만(수익·승률·DSR·ETF 코드·비중 숫자 없음). 주문 코드 없음.

JUDGE_ROOT = 'ledger/judge/v1'
ST_NODATA = '자료 없음'
START_COST_K1 = 0.0015                                                # K1_ABN 1년 구간 시작 편도(round18 COST_K 0.15%) — 평가액엔 체결 비용이 이미 들어 있음
START_COST_REC = {'K1_ABN': START_COST_K1, 'V1_VMT': 0.0015}         # 기록 평가액을 쓰는 줄의 1년 구간 시작 편도(V1_VMT: 21차 0.15%)
BOOKS = {'r10': (L10.ROOT, ('B_8020', 'C1_RM12')),
         'cand': (LC.ROOT, ('E2_QUAL', 'C1_JAN', 'D1_HDIV', 'D2_NDX', 'B1_TILT')),
         'r16': (L16.ROOT, ('P2_TRNDX', 'P3_RIDGE', 'P4_HGB')),
         'r18': (L18.ROOT, ('K1_ABN',)),
         'r21': (L21.ROOT, ('V1_VMT',))}
BOOK_OF = {ln: b for b, (_, lines) in BOOKS.items() for ln in lines} | {'P1_MIX': 'cand'}


def etf_table(etf: pd.DataFrame, cal, picks: dict) -> pd.DataFrame:
    """후보 장부 picks의 모든 ETF 코드 열(C1_JAN 소형주 ETF 포함) + 16차 그릇 열 U/NDX/HDIV/QUAL. 빠진 줄의 코드는 넣지 않는다."""
    picks = {k: v for k, v in (picks or {}).items() if v}
    codes = {c: c for c in picks.values()}
    codes |= {s: picks[r] for s, r in L16.SLEEVE_OF.items() if r in picks}
    return L16.closes(etf, codes, pd.DatetimeIndex(cal))


def r10_table(inp: R10.Inputs, as_of) -> pd.DataFrame | None:
    """10차 표 U/K/C(ledger10.signals_on과 같은 길: KODEX 200 NAV + 분배금, end = as_of). K가 없으면 None."""
    k, _ = R10.kodex_k(inp.idx, inp.etf)
    if k is None:
        return None
    a = R10.build_assets(k, inp.spy, inp.fx, inp.rate, end=pd.Timestamp(as_of), k_kind=R10.K_NAV)
    return pd.DataFrame({'U': a.level['U'], 'K': a.level['K'], 'C': a.level['C']})


def read_book(store, root: str, as_of) -> list[dict]:
    """index.json의 날 가운데 as_of까지만 읽는다(뒤 날짜 파일은 열지 않음)."""
    as_of = pd.Timestamp(as_of)
    index = store.get_json(f'{root}/index.json', {}) or {}
    out = []
    for d in sorted(set(index.get('days') or [])):
        if pd.Timestamp(d) > as_of:
            continue
        rec = store.get_json(f'{root}/{d}.json', None)
        if rec:
            out.append({**rec, 'date': str(pd.Timestamp(rec.get('date') or d).date())})
    return out


def _line_days(books: dict, line: str) -> list:
    recs = books.get(BOOK_OF[line]) or []
    if line == 'K1_ABN':
        ok = recs
    elif line == 'V1_VMT':
        ok = [r for r in recs if (r.get('기록') or {}).get(line)]
    elif line == 'P1_MIX':
        ok = [r for r in recs if all(_rule(r, p) is not None for p in P1_PARTS)]
    else:
        ok = [r for r in recs if _rule(r, line) is not None]
    return sorted({pd.Timestamp(r['date']) for r in ok})


def _head(st: str, ds: list, status: str) -> dict:
    return {'단계': st, '상태': status, '첫 날': _day(ds[0]) if ds else None,
            '마지막 날': _day(ds[-1]) if ds else None, '기록 날 수': len(ds)}


def _single_needs(recs, line: str) -> set:
    return {_rule(r, line)['오늘'] for r in recs if _rule(r, line) is not None} - {CASH}


def build_navs(books: dict, prices: dict, picks: dict) -> tuple[dict, dict, dict, dict]:
    """가격 표가 있는 줄만 평가액·기준·시작 비용·채운/건너뛴 날. 없으면 그 줄은 빠진다(→ '자료 없음')."""
    navs, benches, sc, cnt = {}, {}, {}, {}
    r10, etf, spx = prices.get('r10'), prices.get('etf'), picks.get('B_SPX')
    b_r10 = r10['U'].astype(float).ffill() if r10 is not None and 'U' in r10.columns else None
    spy = prices.get('spy')
    b_spy = spy.astype(float).sort_index().ffill() if spy is not None and len(spy) else None
    b_cand = etf[spx].astype(float).ffill() if etf is not None and spx and spx in etf.columns else None

    def put(line, res, held=None):
        nav, c = res
        bench = {'r10': b_r10, 'spy': b_spy}.get(BENCH_SOURCE[line], b_cand)
        if not len(nav) or bench is None:
            return
        navs[line], benches[line], cnt[line] = nav, bench, c
        sc[line] = start_cost(nav, START_COST_REC.get(line, COST.get(line)), held)

    rec10, recc = books.get('r10') or [], books.get('cand') or []
    if r10 is not None:
        if {'U', 'K'} <= set(r10.columns):
            put('B_8020', nav_8020(rec10, r10, COST['B_8020']))
            put('B1_TILT', nav_tilt(recc, r10, COST['B1_TILT']))
        if _single_needs(rec10, 'C1_RM12') <= set(r10.columns):
            put('C1_RM12', nav_single(rec10, 'C1_RM12', r10, COST['C1_RM12']), held_series(rec10, 'C1_RM12'))
    if etf is not None:
        for book, lines in (('cand', ('E2_QUAL', 'C1_JAN', 'D1_HDIV', 'D2_NDX')), ('r16', BOOKS['r16'][1])):
            recs = books.get(book) or []
            for line in lines:
                if _single_needs(recs, line) <= set(etf.columns):
                    put(line, nav_single(recs, line, etf, COST[line]), held_series(recs, line))
    put('K1_ABN', nav_recorded(books.get('r18') or []))
    put('V1_VMT', nav_v1(books.get('r21') or []))
    if all(p in navs for p in P1_PARTS):
        put('P1_MIX', nav_p1_mix({p: navs[p] for p in P1_PARTS}, COST['P1_MIX']))
    return navs, benches, sc, cnt


def _plain(x):
    """JSON에 NaN 대신 None."""
    if isinstance(x, dict):
        return {k: _plain(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_plain(v) for v in x]
    if isinstance(x, (float, np.floating)):
        return None if math.isnan(float(x)) else float(x)
    if isinstance(x, np.integer):
        return int(x)
    return x


def _picks(store) -> dict:
    return {k: v for k, v in ((store.get_json(f'{LC.ROOT}/index.json', {}) or {}).get('picks') or {}).items() if v}


def run(store, prices: dict | None, as_of, log=print) -> dict:
    """as_of까지의 장부 기록으로 13줄 판정. '기록만'이면 prices를 보지 않는다. 결과는 ledger/judge/v1/<as_of>.json에 한 번만 적는다."""
    as_of = pd.Timestamp(as_of).normalize()
    st = stage(as_of)
    books = {b: read_book(store, root, as_of) for b, (root, _) in BOOKS.items()}
    days = {ln: _line_days(books, ln) for ln in LIVE_LINES}
    lines = {ln: _head(st, days[ln], S_RECORD if days[ln] else ST_NODATA) for ln in LIVE_LINES}
    counts: dict = {}
    if st != S_RECORD:                                                 # '기록만'에서는 이 아래(수익 계산)에 들어가지 않는다
        navs, benches, sc, counts = build_navs(books, prices, _picks(store)) if prices else ({}, {}, {}, {})
        res = judge_all(navs, benches, as_of, sc)
        for ln in LIVE_LINES:
            lines[ln] = res[ln] if ln in navs else _head(st, days[ln], ST_NODATA)
    out = {'as_of': _day(as_of), '단계': st, 'N': N_TRIALS, '줄': lines,
           '자료': {ln: counts.get(ln, {'채운 날': 0, '건너뛴 날': 0}) for ln in LIVE_LINES}}
    path = f'{JUDGE_ROOT}/{_day(as_of)}.json'
    saved = store.get_json(path, None) is None
    if saved:
        store.put_json(path, _plain(out))
    log(f'실시간 줄 판정(주문 없음): {_day(as_of)} 단계 {st}, 줄 {len(LIVE_LINES)}개, 시도 수 N {N_TRIALS}')
    for ln in LIVE_LINES:
        log(f'  {ln}: {lines[ln]["상태"]} · 기록 {len(days[ln])}일')
    log(f'판정 파일: {path} ' + ('저장' if saved else '이미 있음 → 덮어쓰지 않음'))
    return {**out, '경로': path, '저장': saved}


def _etf_prices(store, picks: dict) -> pd.DataFrame | None:
    """ledger16.load_prices와 같은 자료 길(kr/etf_all + kr/etf, (date, code) 중복은 마지막), 열은 etf_table.
    목록에는 있는 해의 파일이 없으면 RuntimeError — 판정 파일은 한 번만 쓰므로 빠진 자료로 판정하지 않는다."""
    from quant.kr import krx_index as KI
    if not picks:
        return None
    etf = pd.concat([KI.load(store, 'etf_all', strict=True), KI.load(store, 'etf', strict=True)], ignore_index=True)
    etf['date'] = pd.to_datetime(etf['date'])
    etf = etf.drop_duplicates(['date', 'code'], keep='last')
    cal = R10.kr_calendar(KI.load(store, 'idx', strict=True), etf)
    return etf_table(etf, cal, picks)


def _spy_prices(conn, end) -> pd.Series | None:
    """같은 DB의 SPY 수정 종가(달러, close × adj_factor). 없으면 None."""
    with conn.cursor() as cur:
        cur.execute("""select p.date, p.close * p.adj_factor from prices_daily p join instruments i on i.id = p.instrument_id
                       where i.market = 'US' and i.code = 'SPY' and p.date <= %s""", (pd.Timestamp(end).date(),))
        rows = cur.fetchall()
    if not rows:
        return None
    return pd.Series([float(v) for _, v in rows], index=pd.DatetimeIndex([pd.Timestamp(d) for d, _ in rows])).sort_index()


def main() -> int:
    import os
    from quant.dl.store import R2, configured
    if not configured():
        print('R2 키 없음 → 건너뜀')
        return 0
    store = R2()
    as_of = pd.Timestamp.now(tz='Asia/Seoul').tz_localize(None).normalize()
    prices = None
    if stage(as_of) != S_RECORD:                                       # '기록만'이면 가격을 읽지 않는다
        prices = {}
        etf = _etf_prices(store, _picks(store))
        if etf is not None:
            prices['etf'] = etf
        if os.environ.get('DATABASE_URL'):
            from quant import dbconn
            with dbconn.connect(os.environ['DATABASE_URL']) as conn:
                inp = R10.load_inputs(conn, store)
                spy = _spy_prices(conn, as_of)
            t = r10_table(inp, as_of)
            if t is not None:
                prices['r10'] = t
            if spy is not None:
                prices['spy'] = spy
        else:
            print('DATABASE_URL 없음 → 10차 표·SPY 없이(10차 두 줄·B1_TILT·P1_MIX·V1_VMT 자료 없음)')
    run(store, prices, as_of)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
