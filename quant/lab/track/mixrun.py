"""통합 바구니 판(Fable 설계 #701) 확인 실행기 — TK_RULE_5~9. 확인 한 번뿐('<id>_OOS' 잠금 1회), 탐색 없음, 주문 없음.

같은 실행에서: 대표·보조 판(M·Q) 각각 구간표 → 한국 뺀 판(RULE_4형·RULE_1형)과 같은 시작 해끼리 짝 차이 → 후보 고루 들기·무작위 점수 맞수(씨앗 고정)·
세금 맞춘 기준·코스피200 보유·보고만 항목. 기준들은 장부 줄·시도 수에 넣지 않는다(시도 0). 통과 기준 1~4는 verdict.judge_mix(대표 판 하나).
공개 산출물(md·json·로그)에는 수익률·비율·건수·날짜만 — 한국 종목 이름·코드는 쓰지 않는다(메모리 안에서만).
모름(자료 없음·예외·구간 0개)은 통과 아님. DB·R2·읽기 함수는 주입받는다(테스트는 가짜).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from quant.lab.household import Costs5
from quant.lab.track import feats as FE
from quant.lab.track import kr as KR
from quant.lab.track import report as RP
from quant.lab.track import rules as R
from quant.lab.track import spec as SP
from quant.lab.track import verdict as V
from quant.lab.track import windows3 as W3
from quant.lab.windows import max_drawdown

RANDOM_N = 200               # 무작위 점수 맞수 개수(장부 줄·시도 수에 넣지 않음)
RANDOM_SEED = 701            # 씨앗 고정
WAIT = "자료 대기"
PASSED, LOST, UNMEASURED = "통과", "탈락", "측정 실패"
DELIST_RET = -0.999999       # 보고만: 상장폐지 −100%(장부가 가격 0으로 나누지 않게 −99.9999%)
DIV15 = 0.015                # 보고만: 한국 주식 배당 연 1.5% 넣은 판
KR_KINDS = ("kr_etf", "kr_stock")
LEFT_EPS = 1e-9              # 판 뒤 남은 수량이 이보다 작으면 전량 매도로 본다
MIX_PREP_START = pd.Timestamp(2000, 1, 1)      # 점수 준비 기간 시작: 환율(2000년 이후만 있음)이 없는 옛 날짜는 묶음에서 자른다
SPX = R.SPX


def cells_of(spec) -> list[tuple]:
    return SP.variants(spec)


def _cell_name(spec, cell) -> str:
    return V.cell_name(spec.id, cell[0], None)


# ---------------------------------------------------------------- 점수 → 결정 함수

def _memo_score(bundle, fn, knobs, pool: bool = False):
    """결정일 점수(pool=True면 후보 목록)를 한 번만 계산해 같은 실행의 모든 표(기준·무작위 맞수·보고만 판)가 같이 쓴다."""
    memo = bundle.setdefault("_memo", {}).setdefault((id(fn), pool), {})
    sd = bundle["score_data"]

    def get(d):
        d = pd.Timestamp(d)
        if d not in memo:
            memo[d] = fn(d, sd, knobs) if pool else fn(d, sd, knobs, None)
        return memo[d]
    return get


def _pool_keys(pool, d) -> list:
    return sorted({str(k) for k in pool(d)} | {SPX})


def random_decide(pool, seed: int, i: int):
    """무작위 점수 맞수 i번: 그날 결정일 자격 후보 전체(pool(d), SPX 포함 — 전략 점수로 거르기 전)에 씨앗 고정 난수 점수.
    같은 (씨앗, i, 날짜)는 늘 같은 값."""
    def decide(d):
        keys = _pool_keys(pool, d)
        rng = np.random.default_rng([int(seed), int(i), int(pd.Timestamp(d).toordinal())])
        return dict(zip(keys, rng.random(len(keys)).tolist()))
    return decide


def equal_decide(pool):
    """후보 고루 들기: 그날 결정일 자격 후보 전체(미국 업종·코스피200·한국 ETF, 주식 넣은 판은 주식도)에 같은 점수(순서만 다름).
    칸 수는 후보 수(equal_slots) — 칸이 남으면 S&P."""
    def decide(d):
        return {SPX: 0.0, **{a: 1.0 - k * 1e-6 for k, a in enumerate(k for k in _pool_keys(pool, d) if k != SPX)}}
    return decide


def equal_slots(bundle, spec) -> tuple[int, int]:
    """후보 고루 들기의 (ETF 칸, 주식 칸): 결정일 자격표에서 가장 많았던 후보 수(미국 업종 + 코스피200 + 한국 ETF / 한국 주식, 상한 200)."""
    mx, elig = spec.mix, (bundle["score_data"].get("elig") or {})
    n_e = len(mx["us"]) + 1 + (max((len(v["etf"]) for v in elig.values()), default=0) if mx.get("kr_etf") else 0)
    n_s = min(200, max((len(v["stock"]) for v in elig.values()), default=0)) if mx.get("kr_stock") else 0
    return n_e, n_s


def hold_decide(col):
    return lambda d: {SPX: 0.0, col: 1.0}


# ---------------------------------------------------------------- 구간표

def _years(spec, years=None):
    return list(years) if years is not None else W3.start_years("oos_mix", spec.first_year)


def make_table(bundle, spec, decide, cell, *, n_e, n_s, stock_stop=True, costs=None, delay=0, years=None, collect=None, rets=None, div=None):
    """통합 판 구간표(미국 달력, 미국→한국 매수 하루 늦춤, 못 사고파는 날 미루기). 오류는 삼키지 않는다."""
    return W3.table(bundle["rets"] if rets is None else rets, bundle["fx"], bundle["div"] if div is None else div, _years(spec, years), decide,
                    n_e, n_s, cell[0], bundle["kinds"].get, costs=costs, us_calendar=True, delay=delay, collect=collect,
                    run_kw={"kr_buy_lag": 1, "tradable": bundle.get("tradable"), "stock_stop": stock_stop})


def _safe(f):
    """→ (표, 오류 종류|None). 오류는 이름만 남긴다."""
    try:
        return f(), None
    except Exception as e:  # noqa: BLE001
        return [], type(e).__name__


def _failed(table, err, expected) -> str | None:
    if err:
        return err
    if not table:
        return "NoWindows"
    if any(not isinstance(r, dict) or not V._num(r.get("diff")) for r in table):
        return "NotFinite"
    return "Short" if len(table) < expected else None


# ---------------------------------------------------------------- 보고만 통계

def _span_ret(s: pd.Series, d0, d1) -> float:
    seg = s.loc[(s.index > d0) & (s.index <= d1)].fillna(0.0)
    return float((1.0 + seg).prod() - 1.0)


def kr_hold_stats(coll, krw: pd.DataFrame, kinds: dict) -> dict:
    """한국을 든 시간 비율(구간 평균)과 한국을 든 칸의 성적(그 칸이 같은 때 원화 S&P보다 얼마나).
    보유는 전량 매도(판 뒤 남은 수량 left = 0)일 때만 끝난 것으로 본다 — 연말 세금용 비례 매도처럼 일부만 판 뒤에도 남은 수량은 계속 들고 있다(보고만)."""
    shares, ex = [], {"kr_etf": [], "kr_stock": []}
    for _, a, z, res in coll:
        days = krw.loc[a:z].index
        held = np.zeros(len(days), bool)
        open_, spans = {}, []
        for tr in sorted(res["trades"], key=lambda x: x["date"]):      # 안정 정렬: 같은 날 줄은 장부 순서 그대로
            t, k = tr["ticker"], kinds.get(tr["ticker"])
            if k not in KR_KINDS:
                continue
            if tr["side"] == "buy":
                open_.setdefault(t, pd.Timestamp(tr["date"]))
            elif t in open_:
                left = tr.get("left")
                if left is not None and np.isfinite(left) and left > LEFT_EPS:
                    continue                                              # 일부 매도: 남은 수량이 있어 보유가 이어진다
                spans.append((t, open_.pop(t), pd.Timestamp(tr["date"])))
        spans += [(t, d0, z) for t, d0 in open_.items()]
        for t, d0, d1 in spans:
            held |= np.asarray((days > d0) & (days <= d1))
            if t in krw.columns and SPX in krw.columns:
                ex[kinds[t]].append(_span_ret(krw[t], d0, d1) - _span_ret(krw[SPX], d0, d1))
        shares.append(float(held.mean()) if len(days) else float("nan"))
    allx = ex["kr_etf"] + ex["kr_stock"]
    mean = lambda v: float(sum(v) / len(v)) if v else None  # noqa: E731
    return {"share": mean([s for s in shares if np.isfinite(s)]), "n_holds": len(allx), "excess": mean(allx),
            "excess_etf": mean(ex["kr_etf"]), "excess_stock": mean(ex["kr_stock"])}


def frac_share_rate(coll, px_kr, kinds) -> dict:
    """보고만(소수점 매수 가정 점검): 한국 주식·한국 ETF 매수 가운데 한 주 값(원)이 그 매수 금액(칸 크기)보다 큰 매수의 비율.
    px_kr = 날짜×코드 종가(원). 값을 모르는 매수는 세지 않는다. → {'n': 센 매수 수, 'share': 비율|None}."""
    n = big = 0
    if isinstance(px_kr, pd.DataFrame) and len(px_kr):
        for _, _, _, res in coll:
            for tr in res["trades"]:
                t = tr["ticker"]
                if tr["side"] != "buy" or kinds.get(t) not in KR_KINDS or t == KR.K_COL or t not in px_kr.columns:
                    continue
                p = px_kr[t].asof(pd.Timestamp(tr["date"]))
                if not np.isfinite(p) or p <= 0:
                    continue
                n += 1
                big += int(float(tr["krw"]) < float(p))
    return {"n": n, "share": (big / n) if n else None}


def rule4_kr_effect(store) -> dict | None:
    """보고만: 기존 TK_RULE_4 한국 판의 (한국 넣은 − 뺀) 차이 — 저장된 확인 결과 oos.json의 판마다 kr − us_bowl 평균. 없음·읽기 실패·모름은 None."""
    try:
        js = store.get_json("lab/track/TK_RULE_4/oos.json", None)
        if not isinstance(js, dict) or js.get("id") != "TK_RULE_4":
            return None
        d = [float(c["kr"]) - float(c["us_bowl"]) for c in js["cells"].values()
             if isinstance(c, dict) and V._num(c.get("kr")) and V._num(c.get("us_bowl"))]
        return {"n": len(d), "mean": float(sum(d) / len(d))} if d else None
    except Exception:  # noqa: BLE001
        return None


def kind_sums(coll) -> dict:
    """자산 종류별 세금·비용 합 / (구간 수 × 투자금) — 비율만."""
    n = max(len(coll), 1) * R.CAPITAL
    out = {"taxes": {}, "costs": {}}
    for key, name in (("taxes_by_kind", "taxes"), ("costs_by_kind", "costs")):
        for _, _, _, res in coll:
            for k, v in (res.get(key) or {}).items():
                out[name][k] = out[name].get(k, 0.0) + float(v) / n
    return out


def _mean_stat(table, base_years) -> float | None:
    d = RP.diffs_by_year(table)
    return float(sum(d.values()) / len(d)) if d and set(d) == set(base_years) else None


# ---------------------------------------------------------------- 보고만 변형 판

def variant_rets(bundle, kind: str):
    """보고만 변형 자료 → (rets, div). 'div15' = 한국 주식 배당 연 1.5%(수익에 더하고 분배금 세금), 'delist' = 상장폐지 종목을 마지막 값 대신 −100%."""
    rets, div = bundle["rets"].copy(), bundle["div"].copy()
    stocks = [c for c, k in bundle["kinds"].items() if k == "kr_stock" and c in rets.columns]
    if kind == "div15":
        y = DIV15 / R.TRADING_DAYS
        for c in stocks:
            rets[c] = rets[c] + y * rets[c].notna()
            div[c] = rets[c].notna().astype(float) * y
    elif kind == "delist":
        for c, last in (bundle.get("delist") or {}).items():
            if c in rets.columns:
                i = int(rets.index.searchsorted(pd.Timestamp(last), side="right"))
                if i < len(rets):
                    rets.iloc[i, rets.columns.get_loc(c)] = DELIST_RET
    else:
        raise ValueError(kind)
    return rets, div


# ---------------------------------------------------------------- 판 하나

def evaluate_cell(bundle, spec, cell, store, *, n_random=RANDOM_N, variants=True, years=None, log=print) -> dict:
    """대표·보조 판 하나의 모든 계산. 반환: {table, diffs, mean, pair, criteria, ro, errors, no_kr(table)|None}. 장부에 쓰지 않는다."""
    mx = spec.mix
    knobs = {k: v[0] for k, v in spec.knobs.items()}
    expected = len(_years(spec, years))
    errors: dict = {}
    base = _memo_score(bundle, spec.score, knobs)
    coll: list = []
    kw = dict(n_e=spec.n_e, n_s=spec.n_s, stock_stop=mx.get("stock_stop", True), years=years)
    table, err = _safe(lambda: make_table(bundle, spec, base, cell, collect=coll, **kw))
    errors["main"] = _failed(table, err, expected)
    mine = RP.diffs_by_year(table)
    mean = V.train_mean(table)
    # 짝 상대
    pair_tbl, pair_other = None, None
    if mx.get("pair") == "no_kr":
        nk = _memo_score(bundle, mx["no_kr_score"], knobs)
        pair_tbl, e = _safe(lambda: make_table(bundle, spec, nk, cell, n_e=spec.n_e, n_s=spec.n_s, years=years))
        errors["no_kr"] = _failed(pair_tbl, e, expected)
        pair_other = RP.diffs_by_year(pair_tbl)
    elif mx.get("pair"):
        pair_other = stored_diffs(store, mx["pair"], cell, years=_years(spec, years))       # 해가 일부만·측정 실패·오류가 있으면 None(모름)
        errors["pair"] = None if pair_other else "PairMissing"
    pair = RP.paired(mine, pair_other) if pair_other else None
    if pair is not None and pair["n"] != expected:                  # 겹치는 해만의 평균은 20개 구간 평균이 아니다
        errors["pair"] = errors.get("pair") or "Short"
    # 후보 고루 들기: 결정일 자격 후보 전체(같은 장부·같은 칸 구조의 묶음 몫)
    pool_eq = _memo_score(bundle, mx["pool_eq"], knobs, pool=True)
    en, es = equal_slots(bundle, spec)
    eq_tbl, e = _safe(lambda: make_table(bundle, spec, equal_decide(pool_eq), cell, n_e=en, n_s=es, stock_stop=mx.get("stock_stop", True), years=years))
    errors["equal"] = _failed(eq_tbl, e, expected)
    eq = RP.paired(mine, RP.diffs_by_year(eq_tbl))
    if eq is not None and eq["n"] != expected:
        errors["equal"] = errors["equal"] or "Short"
    # 세금 중립 기준(해마다 팔았다 다시 사는 S&P)
    tm, tm_err = None, None
    try:
        tm = RP.vs_tax_matched(table, W3.harvest_bench(bundle["rets"], bundle["fx"], bundle["div"], [r["year"] for r in table], us_calendar=True)) if table else None
    except Exception as ex:  # noqa: BLE001
        tm_err = type(ex).__name__
    errors["tax_matched"] = tm_err or (None if tm else "NoWindows")
    if tm is not None and tm["n"] != expected:
        errors["tax_matched"] = errors["tax_matched"] or "Short"
    # 무작위 점수 맞수(장부 줄·시도 수에 안 들어감): 후보는 결정일 자격 후보 전체(전략 점수로 거르기 전)
    pool = _memo_score(bundle, mx["pool"], knobs, pool=True)
    rmeans = []
    for i in range(int(n_random)):
        t, e = _safe(lambda i=i: make_table(bundle, spec, random_decide(pool, RANDOM_SEED, i), cell, **kw))
        rmeans.append(V.train_mean(t) if not e and len(t) >= expected else float("nan"))
    bar = V.random_bar(rmeans) if rmeans else float("nan")
    if not np.isfinite(bar):
        errors["random"] = "NotFinite"
    # 통과 기준: 오류가 있는 값은 모름(None) — 구간이 모자란 평균을 통과 근거로 쓰지 않는다
    good = lambda key, val: val if errors.get(key) is None and errors["main"] is None else None  # noqa: E731
    crit = V.judge_mix(good("main", mean), good("pair", pair["mean"] if pair else None) if errors.get("no_kr") is None else None,
                       good("equal", eq["mean"] if eq else None), bar if errors.get("random") is None and errors["main"] is None else None,
                       good("tax_matched", tm["mean"] if tm else None), expect_negative_pair=bool(mx.get("expect_negative_pair")))
    ro = _report_only(bundle, spec, cell, store, table, coll, mine, pair, eq, tm, rmeans, bar, mean, errors, variants=variants, years=years, expected=expected, kw=kw)
    return {"table": table, "diffs": mine, "mean": mean, "pair": pair, "criteria": crit, "ro": ro, "errors": errors, "no_kr": pair_tbl, "bar": bar, "expected": expected}


def _report_only(bundle, spec, cell, store, table, coll, mine, pair, eq, tm, rmeans, bar, mean, errors, *, variants, years, expected, kw) -> dict:
    mx = spec.mix
    ro: dict = {}
    ro["nw_t"] = RP.newey_west_t(list(mine.values()))
    ro["nonoverlap_t"] = RP.nonoverlap_t(mine)
    ro["wins"], ro["n"] = sum(1 for v in mine.values() if v > 0), len(mine)
    ro["split"] = RP.split_means(mine)
    if table:
        w = min((r for r in table if V._num(r.get("diff"))), key=lambda r: r["diff"], default=None)
        if w is not None:
            a = next((x for x in coll if x[0] == w["year"]), None)
            spx_mdd = None
            if a is not None and SPX in bundle["krw"].columns:
                s = (1.0 + bundle["krw"][SPX].loc[a[1]:a[2]].fillna(0.0)).cumprod()
                spx_mdd = max_drawdown(s)
            ro["worst"] = {"year": w["year"], "diff": w["diff"], "mdd": w["mdd"], "spx_mdd": spx_mdd}
        mdds = [r["mdd"] for r in table if V._num(r.get("mdd"))]
        ro["mdd_worst"] = min(mdds) if mdds else None
        ro["swaps_per_year"] = sum(r.get("swaps", 0) for r in table) / (len(table) * R.WINDOW_YEARS)
        ro["stops_per_year"] = sum(len(res.get("stops") or []) for _, _, _, res in coll) / (max(len(coll), 1) * R.WINDOW_YEARS)
    ro["kr_hold"] = kr_hold_stats(coll, bundle["krw"], bundle["kinds"])
    ro["kinds"] = kind_sums(coll)
    ro["random"] = {"n": len(rmeans), "bar": bar if np.isfinite(bar) else None}
    ro["pair_reading"] = RP.pair_reading_kind(mx.get("pair_kind"), pair["mean"] if pair and not errors.get("pair") and not errors.get("no_kr") else None)
    ro["frac_share"] = frac_share_rate(coll, bundle.get("px_kr"), bundle["kinds"])
    ro["rule4_kr_diff"] = rule4_kr_effect(store)
    ro["vs_equal_hold"], ro["vs_tax_matched"] = eq, tm
    if mx.get("expect_negative_pair") and pair and pair.get("mean") is not None and pair["mean"] >= 0:
        ro["stock_stop_loss"] = "주식 손절은 손해"                        # 주식 손절을 꺼도 RULE_6보다 낮지 않음 = 손절은 이익을 깎지 않음
    ro["errors"] = {}
    if not variants:
        return ro
    base_years = list(mine)
    def var(name, f):
        t, e = _safe(f)
        ro[name] = _mean_stat(t, base_years) if not e else None
        if ro[name] is None:
            ro["errors"][name] = e or "Short"
    kk = dict(n_e=spec.n_e, n_s=spec.n_s, stock_stop=mx.get("stock_stop", True), years=years)
    memo = _memo_score(bundle, spec.score, {k: v[0] for k, v in spec.knobs.items()})
    var("cost_x2", lambda: make_table(bundle, spec, memo, cell, costs=Costs5().scaled(2), **kk))
    var("delay5", lambda: make_table(bundle, spec, memo, cell, delay=5, **kk))
    if mx.get("kr_stock"):
        var("div15", lambda: make_table(bundle, spec, memo, cell, rets=variant_rets(bundle, "div15")[0], div=variant_rets(bundle, "div15")[1], **kk))
        var("delist", lambda: make_table(bundle, spec, memo, cell, rets=variant_rets(bundle, "delist")[0], div=variant_rets(bundle, "delist")[1], **kk))
    var("k_hold", lambda: make_table(bundle, spec, hold_decide(SR_K), cell, n_e=1, n_s=0, years=years))
    return ro


SR_K = KR.K_COL


def stored_diffs(store, pid: str, cell, years=None) -> dict | None:
    """짝 상대(다른 테스트)의 확인 결과 oos.json에서 같은 판의 {시작 해: diff}. 없음·읽기 실패·형식 오류는 None(모름).
    상대가 '측정 실패'이거나 그 판에 오류가 있거나 diff가 하나라도 null·유한하지 않거나, years가 주어졌는데 해가 하나라도 모자라거나 남으면 None
    (일부 해만 겹친 평균을 20개 구간 평균처럼 쓰지 않는다)."""
    try:
        js = store.get_json(f"lab/track/{pid}/oos.json", None)
        if not isinstance(js, dict) or js.get("id") != pid or js.get("status") not in (PASSED, LOST):
            return None
        c = js["cells"][V.cell_name(pid, cell[0], None)]
        if c.get("errors"):
            return None
        out = {int(k): float(v) for k, v in c["diffs"].items()}            # null → TypeError → None
        if not out or not all(np.isfinite(v) for v in out.values()):
            return None
        if years is not None and set(out) != {int(y) for y in years}:
            return None
        return out
    except Exception:  # noqa: BLE001
        return None


# ---------------------------------------------------------------- 실행

def _pct(x):
    return "모름" if x is None or not np.isfinite(x) else f"{x * 100:+.2f}%p"


def _num_s(x, fmt="{:.2f}") -> str:
    return "모름" if x is None or not np.isfinite(x) else fmt.format(x)


def _ratio(x) -> str:
    return "모름" if x is None or not np.isfinite(x) else f"{x * 100:.1f}%"


def report_lines(r) -> list[str]:
    """결과 md에 적는 보고만 항목(문턱 없음). 수익률·비율·건수만 — 종목 이름·코드는 없다."""
    ro = r["ro"]
    sp = ro.get("split") or {}
    e, l = sp.get("early") or {}, sp.get("late") or {}
    kh, kd = ro.get("kr_hold") or {}, ro.get("kinds") or {}
    w = ro.get("worst")
    cell = lambda k: _pct(ro.get(k))  # noqa: E731
    out = [f"  - 시기별 평균 차이: 시작 해 2003~2011 {_pct(e.get('mean'))}({e.get('n', 0)}개) · 2012~2022 {_pct(l.get('mean'))}({l.get('n', 0)}개)",
           f"  - 이긴 구간 {ro.get('wins', 0)}/{ro.get('n', 0)} · 안 겹치는 구간 t {_num_s(ro.get('nonoverlap_t'))} · Newey-West t {_num_s(ro.get('nw_t'))}"]
    if w:
        out.append(f"  - 최악 구간(시작 {w['year']}): 차이 {_pct(w['diff'])} · 낙폭 전략 {_ratio(w.get('mdd'))} / S&P {_ratio(w.get('spx_mdd'))} · 전체 구간 중 최악 낙폭 {_ratio(ro.get('mdd_worst'))}")
    out.append(f"  - 연 교체 {_num_s(ro.get('swaps_per_year'), '{:.1f}')}회 · 연 손절 {_num_s(ro.get('stops_per_year'), '{:.1f}')}회")
    out.append(f"  - 한국을 든 시간 비율 {_ratio(kh.get('share'))} · 한국을 든 칸 {kh.get('n_holds', 0)}개의 같은 때 S&P 대비 {_pct(kh.get('excess'))}(ETF {_pct(kh.get('excess_etf'))} · 주식 {_pct(kh.get('excess_stock'))})")
    kinds = sorted(set(kd.get("taxes", {})) | set(kd.get("costs", {})))
    out.append("  - 자산 종류별 세금·비용(투자금 대비 구간 평균): " + (" · ".join(f"{k} 세금 {_ratio(kd.get('taxes', {}).get(k))} 비용 {_ratio(kd.get('costs', {}).get(k))}" for k in kinds) or "모름"))
    out.append(f"  - 비용 2배 {cell('cost_x2')} · 5거래일 늦춘 체결 {cell('delay5')} · 코스피200 그냥 보유 {cell('k_hold')}"
               + (f" · 한국 주식 배당 연 1.5% {cell('div15')} · 상장폐지 −100% {cell('delist')}" if "div15" in ro or "delist" in ro else ""))
    fs = ro.get("frac_share") or {}
    out.append(f"  - 소수점 매수 가정 점검: 한 주 값이 매수 금액보다 큰 한국 매수 {_ratio(fs.get('share'))}(매수 {fs.get('n', 0)}건)")
    r4 = ro.get("rule4_kr_diff")
    out.append(f"  - 기존 TK_RULE_4 한국 판의 넣은 − 뺀 차이 {_pct(r4.get('mean') if r4 else None)}(판 {r4.get('n', 0) if r4 else 0}개 평균)")
    errs = {k: v for k, v in r["errors"].items() if v is not None}
    if errs:
        out.append("  - 오류: " + " · ".join(f"{k} {v}" for k, v in sorted(errs.items())))
    return out


def cell_line(name, rep, r) -> str:
    c, ro = r["criteria"], r["ro"]
    ok = lambda b: "예" if b else "아니오"  # noqa: E731
    pair = r["pair"]
    head = (f"- {name}{'(대표)' if rep else '(보고만)'}: 평균 차이 {_pct(r['mean'])} · 구간 {len(r['diffs'])}/{r['expected']} · 짝 차이 {_pct(pair['mean'] if pair else None)}({ro.get('pair_reading')}) · "
            f"고루 들기 대비 {_pct((r['ro'].get('vs_equal_hold') or {}).get('mean'))} · 무작위 90분위 {_pct(r['bar'])} · 세금 중립 대비 {_pct((ro.get('vs_tax_matched') or {}).get('mean'))} · "
            f"기준 1~4 {ok(c['c1'])}/{ok(c['c2'])}/{ok(c['c3'])}/{ok(c['c4'])}"
            + (f" · {ro['stock_stop_loss']}" if ro.get("stock_stop_loss") else ""))
    return "\n".join([head, *report_lines(r)])


def run_oos(conn, store, spec, sha, code, out, log=print, *, loaders=None, n_random=RANDOM_N, variants=True, years=None,
            acquire=None, reg_factory=None, reopen=None, writer=None, _bundle=None) -> int:
    """확인 한 번(잠금 1회). 종료 코드 0 정상(자료 대기·관문 미통과 포함), 3 계산 오류·측정 실패. 반환 전에 oos.json을 저장한다."""
    from quant.lab.registry import DbRegistry, Experiment
    from quant.lab.track import run as TR
    if not TR._gate_ok(store, spec, log, code):
        (writer or TR._write)(out, f"track-{spec.id}-oos", f"# {spec.id} 확인\n\n관문 미통과 — 잠그지 않음, 돌리지 않음\n", {"id": spec.id, "status": "관문 미통과", "pass": False})
        return 0
    bundle, missing = (_bundle, []) if _bundle is not None else load_bundle(conn, store, spec, loaders)      # _bundle: 테스트가 만든 합성 자료 묶음
    pair_id = (spec.mix or {}).get("pair")
    us_gaps: list = []
    kr_gaps: list = []
    if bundle is not None and not missing:
        if pair_id and pair_id != "no_kr":
            for c in cells_of(spec):
                if stored_diffs(store, pair_id, c, years=_years(spec, years)) is None:      # 없음·측정 실패·일부 해만·오류 → 잠그기 전에 자료 대기
                    missing = [*missing, "짝 상대 결과 없음"]
                    break
        try:
            us_gaps, kr_gaps = pre_lock_gaps(bundle, spec, years)       # 한 번뿐인 잠금 전에: 빈 날·잘린 구간·한국 원본 구멍
        except Exception as e:  # noqa: BLE001 — 점검하지 못하면 모름 → 자료 대기
            kr_gaps = [f"자료 점검 실패({type(e).__name__})"]
    if bundle is None or missing or us_gaps or kr_gaps:
        miss = list(dict.fromkeys(missing)) if missing else ([] if us_gaps or kr_gaps else ["자료 없음"])
        pub = [*miss, *TR.public_gaps(sorted(dict.fromkeys(us_gaps)), len(set(kr_gaps)))]     # 한국 쪽은 건수만(이름은 R2 oos_wait.json에만)
        log(f"{spec.id}: {WAIT} — 없거나 모자란 자료 {len(pub)}개 → 잠그지 않음")                 # 건수만
        if kr_gaps:
            try:
                store.put_json(f"lab/track/{spec.id}/oos_wait.json", {"id": spec.id, "kr_missing": sorted(dict.fromkeys(kr_gaps))})
            except Exception:  # noqa: BLE001
                pass
        (writer or TR._write)(out, f"track-{spec.id}-oos", f"# {spec.id} 확인\n\n{WAIT}: {len(pub)}개\n", {"id": spec.id, "status": WAIT, "missing": len(pub), "pass": False})
        return 0
    if acquire is None:
        from quant.kr import oneshot
        acquire = oneshot.acquire
    import os
    reason = os.environ.get("TK_RERUN") or None
    conn = (reopen or TR._reopen)(conn, log)
    acquire(conn, f"{spec.id}_OOS", plan=None, period="oos_mix", sha=sha, data_version=bundle.get("data_version", ""), reason=reason)   # 계산 전에 잠근다
    res, lines, rc = {}, [], 0
    for cell in cells_of(spec):
        name = _cell_name(spec, cell)
        r = evaluate_cell(bundle, spec, cell, store, n_random=n_random, variants=variants, years=years, log=log)
        rep = cell[0] == spec.mix["rep"]
        errs = {k: v for k, v in r["errors"].items() if v is not None}
        res[name] = {"rep": rep, "mean": TR._n(r["mean"]), "diffs": {str(y): TR._n(v) for y, v in r["diffs"].items()}, "criteria": r["criteria"],
                     "pair": r["pair"], "errors": errs, "report_only": TR._clean(r["ro"]), "expected": r["expected"], "n": len(r["diffs"])}
        lines.append(cell_line(name, rep, r))
        for key, tbl in ((name, r["table"]), (name + "_NOKR", r["no_kr"])):               # 장부 줄: 넣은 판 + (있으면) 한국 뺀 판. 무작위·고루 들기 등 기준은 줄 없음(시도 0)
            if key.endswith("_NOKR") and tbl is None:
                continue
            tag = "MIXNOKR" if key.endswith("_NOKR") else "MIX"
            conn = (reopen or TR._reopen)(conn, log)
            (reg_factory or DbRegistry)(conn).add(Experiment(f"{spec.id}_OOS_{tag}_{cell[0]}_rule", spec.hypothesis, {"id": spec.id, "knobs": {k: v[0] for k, v in spec.knobs.items()}, "rerun_reason": reason},
                                                             "oos_mix", bundle.get("data_version", ""), sha, {"mean": TR._n(V.train_mean(tbl)), "n_windows": len(tbl), "error": None if tbl else "NoWindows"}, False))
        log(f"{name}: 구간 {len(r['diffs'])}/{r['expected']} · 대표 {'예' if rep else '아니오'}")           # 수익률은 log에 쓰지 않는다
    rep_name = _cell_name(spec, (spec.mix["rep"], None))
    rr = res[rep_name]
    bad = bool(rr["errors"]) or rr["n"] < rr["expected"] or rr["n"] == 0
    status = UNMEASURED if bad else (PASSED if rr["criteria"]["pass"] else LOST)
    js = {"id": spec.id, "sha": sha, "code": code, "rep": spec.mix["rep"], "cells": res, "pass": status == PASSED, "status": status, "rerun": bool(reason)}
    TR._save(store, f"lab/track/{spec.id}/oos.json", js, log, f"{spec.id}: 확인 결과 줄은 썼으나 oos.json 저장 실패, 잠금이 있어 TK_RERUN 없이는 다시 못 돌림")
    (writer or TR._write)(out, f"track-{spec.id}-oos", f"# {spec.id} 확인(한 번만 잼)\n\n" + "\n".join(lines) + f"\n\n통과 {'예' if js['pass'] else '아니오'} · {status}\n", js)
    log(f"{spec.id} 확인: 통과 {'예' if js['pass'] else '아니오'} · {status}")
    return TR.CALC_ERROR if status == UNMEASURED else rc


# ---------------------------------------------------------------- 자료 읽기

def build_tradable(etf, stock, index, kinds, k_dates=None) -> dict:
    """한국 자산의 날짜×자산 사기·팔기 가능 표(미국 달력). 한국이 쉬는 날은 둘 다 False, 한국 거래일은 거래정지·상하한가를 반영.
    코스피200(K)도 한국 시장 자산이라 k_dates(K 원본 수익의 날짜)가 아닌 날은 둘 다 False. 미국 열은 표에 없음(늘 가능)."""
    etf_cols = [c for c, k in kinds.items() if k == "kr_etf" and etf and c in etf["buy_ok"].columns]
    st_cols = [c for c, k in kinds.items() if k == "kr_stock" and stock and c in stock["panel"].codes]
    k_cols = [KR.K_COL] if k_dates is not None and KR.K_COL in kinds else []
    buy = pd.DataFrame(False, index=index, columns=[*etf_cols, *st_cols, *k_cols])
    sell = buy.copy()
    if k_cols:
        on_k = index.isin(pd.DatetimeIndex(k_dates))
        buy.loc[on_k, k_cols[0]] = True
        sell.loc[on_k, k_cols[0]] = True
    if etf_cols:
        d = pd.DatetimeIndex(etf["dates"])
        on = index.isin(d)
        buy.loc[on, etf_cols] = etf["buy_ok"].reindex(index[on])[etf_cols].fillna(False).to_numpy(bool)
        sell.loc[on, etf_cols] = etf["sell_ok"].reindex(index[on])[etf_cols].fillna(False).to_numpy(bool)
    if st_cols:
        pd_ = pd.DatetimeIndex(stock["dates"])
        for i, day in enumerate(index):
            if day in pd_:
                b, s = KR.stock_flags(stock, day)
                buy.iloc[i, len(etf_cols):len(etf_cols) + len(st_cols)] = b.reindex(st_cols).fillna(False).to_numpy(bool)
                sell.iloc[i, len(etf_cols):len(etf_cols) + len(st_cols)] = s.reindex(st_cols).fillna(False).to_numpy(bool)
    return {"buy": buy, "sell": sell}


def load_bundle(conn, store, spec, loaders=None):
    """→ (자료 묶음|None, 못 읽은 것 목록). loaders = {'us','k','etf','stock','extra'} 읽기 함수 주입(없으면 기본). 못 읽으면 (None, [이름]) — 부르는 쪽은 '자료 대기'.
    한국 후보는 자료가 생긴 날부터(자격표)이고 2025-06-30 뒤 줄은 읽는 쪽에서 이미 버린다."""
    from quant.lab.track import data as TD
    from quant.lab.track import run as TR
    ld = {"us": TD.load, "k": KR.kr_load, "etf": KR.kr_etf_load, "stock": KR.kr_stock_load, "extra": TR._load_extra, **(loaders or {})}
    mx = spec.mix
    try:
        rets, fx, div, meta = ld["us"](conn, store, [], list(spec.etf_tickers))
        missing = list(meta.get("missing") or [])
        k_ret, k_div, bad = ld["k"](conn, store)
        missing += list(bad or [])
        etf = stock = None
        if mx.get("kr_etf"):
            etf, bad = ld["etf"](conn, store)
            missing += list(bad or [])
        if mx.get("kr_stock"):
            stock, bad = ld["stock"](conn, store)
            missing += list(bad or [])
        extra, bad = ld["extra"](conn, store, spec) if spec.extra_load is not None else ({}, [])
        missing += list(bad or [])
    except Exception as e:  # noqa: BLE001
        return None, [f"읽기 실패({type(e).__name__})"]
    if missing:
        return None, missing
    if "SPY" not in rets.columns:
        return None, ["SPY"]
    try:
        return build_bundle(spec, rets, fx, div, k_ret, k_div, etf, stock, extra, meta), []
    except Exception as e:  # noqa: BLE001 — 묶음을 못 만들면 모름: 잠그기 전 자료 대기(뒤 id까지 멈추지 않는다)
        return None, [f"묶음 만들기 실패({type(e).__name__})"]


def _since(x, cut):
    """표·시리즈에서 cut 이전 줄을 자른다(날짜 색인이 아니거나 비었으면 그대로)."""
    if x is None or not len(x) or not isinstance(x.index, pd.DatetimeIndex):
        return x
    return x[x.index >= cut]


def build_bundle(spec, rets, fx, div, k_ret, k_div, etf, stock, extra, meta=None) -> dict:
    """읽은 자료 → 점수·장부 자료 묶음. SPX는 SPY 수정 종가(ETF 판과 같음). 한국 후보 열은 결정일 자격표에 한 번이라도 든 것만.
    미국 달력(켄 프렌치 시장 파일은 1920년대부터)은 점수 준비 기간(MIX_PREP_START, 2000년 이후)으로 자른다 — 환율은 2000년 이후만 있다."""
    from quant.lab.track import run as TR
    rets, fx, div = _since(rets, MIX_PREP_START), _since(fx, MIX_PREP_START), _since(div, MIX_PREP_START)
    rets = rets.copy()
    rets["SPX"] = rets["SPY"]
    idx = rets.index
    days = idx[(idx >= pd.Timestamp(R.MIX_FIRST_YEAR - 1, 12, 1)) & (idx <= R.LAST)]
    ends = pd.Series(days, index=days).groupby([days.year, days.month]).max()
    elig = FE.elig_table(etf, stock, list(ends)) if (etf or stock) else {}
    etf_codes = sorted({c for v in elig.values() for c in v["etf"]})
    st_codes = sorted({c for v in elig.values() for c in v["stock"]})
    parts, dparts = [k_ret], [k_div]
    if etf and etf_codes:
        parts.append(etf["ret"][etf_codes])
        dparts.append(etf["div"][etf_codes].fillna(0.0))
    if stock and st_codes:
        parts.append(stock["ret"][st_codes])
    kr_ret = pd.concat(parts, axis=1)
    kr_div = pd.concat(dparts, axis=1)
    kinds = {t: "us_etf" for t in spec.mix["us"]}
    kinds[KR.K_COL] = "kr_etf"
    kinds.update({c: "kr_etf" for c in etf_codes})
    kinds.update({c: "kr_stock" for c in st_codes})
    us = rets[[c for c in rets.columns if c == SPX or c in spec.mix["us"]]]
    book = us.join(TR.align_kr_returns(kr_ret, idx))
    bdiv = (div[[c for c in div.columns if c in us.columns]] if len(div.columns) else pd.DataFrame(index=idx)).join(TR.align_kr_dividends(kr_div, idx))
    krw = FE.krw_table(rets, fx, kr_ret)
    x_etf = None
    x = extra.get("x") if isinstance(extra, dict) else None
    if isinstance(x, pd.DataFrame) and spec.mix.get("b6_etf"):
        inv = {ff: t for ff, t in spec.mix["b6_etf"].items() if ff in x.columns}
        x_etf = x[list(inv)].rename(columns=inv)
        x_etf.index = x_etf.index + pd.DateOffset(months=6)              # ETF 판처럼 BE/ME는 6개월 늦춰 쓴다
    cols = [c for c in krw.columns if c != SPX and (c in spec.mix["us"] or c in kinds)]
    sd = {"rets": book, "fx": fx, "div": bdiv, "krw": krw, "etf": etf, "stock": stock, "elig": elig, "mix_cols": cols, "x_etf": x_etf}
    return {"rets": book, "fx": fx, "div": bdiv, "kinds": kinds, "krw": krw, "score_data": sd, "delist": delisted(stock, st_codes),
            "tradable": build_tradable(etf, stock, book.index, kinds, k_dates=k_ret.index),
            "kr_raw": k_ret, "etf_dates": None if etf is None else pd.DatetimeIndex(etf["dates"]), "stock_dates": None if stock is None else pd.DatetimeIndex(stock["dates"]),
            "px_kr": kr_prices(etf, stock, etf_codes, st_codes, book.index),
            "data_version": "|".join(f"{k}:{(v or 'none')[:8]}" for k, v in sorted(((meta or {}).get("sha") or {}).items())) or "none"}


def delisted(stock, codes) -> dict:
    """상장폐지 종목 → 마지막 상장일(종가 줄이 있던 마지막 날, 자료 끝 7일 전보다 이르면 폐지). 채우기(fill_life) 전 상장 표(panel.listed)로 센다 —
    채운 뒤 수익표는 폐지 뒤에도 0이 이어져 마지막 유효일이 늘 자료 끝이다."""
    if not stock:
        return {}
    p = stock["panel"]
    lst = p.listed if getattr(p, "listed", None) is not None else p.close.notna()
    end = pd.DatetimeIndex(stock["dates"])[-1]
    out = {}
    for c in codes:
        if c not in lst.columns:
            continue
        on = lst[c].fillna(False).astype(bool)
        d = on.index[on.to_numpy()]
        if len(d) and d[-1] < end - pd.Timedelta(days=7):
            out[c] = d[-1]
    return out


def kr_prices(etf, stock, etf_codes, st_codes, index) -> pd.DataFrame | None:
    """보고만(소수점 매수 점검): 한국 ETF·주식 종가(원) 날짜×코드 표(미국 달력으로 앞으로 채움). 없으면 None."""
    parts = []
    if etf and etf.get("close") is not None and etf_codes:
        parts.append(etf["close"].reindex(columns=etf_codes))
    if stock and st_codes:
        parts.append(stock["panel"].close.reindex(columns=st_codes))
    if not parts:
        return None
    px = pd.concat(parts, axis=1)
    return px.reindex(px.index.union(index)).ffill().reindex(index)


def _calendar_gaps(dates, first_year, years, label) -> list[str]:
    """한국 ETF·주식 달력의 구멍: 이웃한 거래일 간격이 14일 넘음(구간 안)·끝 잘림·빈 달력. 자료가 생긴 날부터이므로 늦은 시작은 구멍이 아니다. 이름 없이 라벨만."""
    from quant.lab.track import run as TR
    per = TR._period("oos_mix", first_year, years)
    if per is None:
        return []
    d = pd.DatetimeIndex(sorted(set(pd.DatetimeIndex(dates))))
    if not len(d):
        return [f"{label} 달력 없음"]
    hole = bool(((d[1:] - d[:-1] > TR.KR_MAX_GAP) & (d[:-1] < per[1]) & (d[1:] > per[0])).any())
    why = [w for w, hit in (("구멍", hole), ("끝 잘림", d[-1] < pd.Timestamp(per[1].year, 12, 24))) if hit]
    return [f"{label} 달력 {'·'.join(why)}"] if why else []


def pre_lock_gaps(bundle, spec, years=None) -> tuple[list[str], list[str]]:
    """잠그기 전 점검 → (미국 쪽 목록, 한국 쪽 목록). 미국 SPX·ETF의 구간 안 빈 날, 구간(20개)이 모두 만들어지는지(미국 달력),
    코스피200 원본의 늦은 시작·중간 구멍·끝 잘림, 한국 ETF·주식 달력의 구멍·끝 잘림. 한국 쪽은 공개 산출물에 건수만 쓴다."""
    from quant.lab.track import run as TR
    y, mx = spec.first_year, spec.mix
    book = bundle["rets"]
    us = TR.data_gaps(book, {c: c for c in (SPX, *mx["us"])}, y, "oos_mix", years) + TR.window_gaps(book.index, y, "oos_mix", years)
    kr: list[str] = []
    raw = bundle.get("kr_raw")
    if raw is None:
        kr.append("한국 원본 자료 없음")
    else:
        kr += TR.kr_raw_gaps(raw, y, "oos_mix", years)
    for key, label, need in (("etf_dates", "한국 ETF", mx.get("kr_etf")), ("stock_dates", "한국 주식", mx.get("kr_stock"))):
        if not need:
            continue
        if bundle.get(key) is None:
            kr.append(f"{label} 달력 없음")
        else:
            kr += _calendar_gaps(bundle[key], y, years, label)
    return list(dict.fromkeys(us)), list(dict.fromkeys(kr))
