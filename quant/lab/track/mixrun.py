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
SPX = R.SPX


def cells_of(spec) -> list[tuple]:
    return SP.variants(spec)


def _cell_name(spec, cell) -> str:
    return V.cell_name(spec.id, cell[0], None)


# ---------------------------------------------------------------- 점수 → 결정 함수

def _memo_score(bundle, fn, knobs):
    """결정일 점수를 한 번만 계산해 같은 실행의 모든 표(기준·무작위 맞수·보고만 판)가 같이 쓴다."""
    memo = bundle.setdefault("_memo", {}).setdefault(id(fn), {})
    sd = bundle["score_data"]

    def get(d):
        d = pd.Timestamp(d)
        if d not in memo:
            memo[d] = fn(d, sd, knobs, None)
        return memo[d]
    return get


def random_decide(base, seed: int, i: int):
    """무작위 점수 맞수 i번: 그날 전략이 점수를 낸 후보(SPX 포함)와 같은 후보에 씨앗 고정 난수 점수. 같은 (씨앗, i, 날짜)는 늘 같은 값."""
    def decide(d):
        sc = base(d)
        keys = sorted(k for k, v in sc.items() if k == SPX or (isinstance(v, (int, float)) and np.isfinite(v)))      # 점수를 낸(유한한) 후보만
        rng = np.random.default_rng([int(seed), int(i), int(pd.Timestamp(d).toordinal())])
        return dict(zip(keys, rng.random(len(keys)).tolist()))
    return decide


def equal_decide(bundle, cols):
    """후보 고루 들기: 그날 값이 있는(상장한) 고정 후보에 같은 점수(순서만 다름) — 칸 수는 후보 수."""
    rets = bundle["rets"]
    have = [c for c in cols if c in rets.columns]
    listed = rets[have].notna().cummax() if have else pd.DataFrame(index=rets.index)

    def decide(d):
        i = int(rets.index.searchsorted(pd.Timestamp(d), side="right") - 1)
        ok = [c for c in have if i >= 0 and bool(listed[c].iloc[i])]
        return {SPX: 0.0, **{a: 1.0 - k * 1e-6 for k, a in enumerate(ok)}}
    return decide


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
    """한국을 든 시간 비율(구간 평균)과 한국을 든 칸의 성적(그 칸이 같은 때 원화 S&P보다 얼마나). 연말 비례 매도는 칸을 끊어 셈(어림, 보고만)."""
    shares, ex = [], {"kr_etf": [], "kr_stock": []}
    for _, a, z, res in coll:
        days = krw.loc[a:z].index
        held = np.zeros(len(days), bool)
        open_, spans = {}, []
        for tr in sorted(res["trades"], key=lambda x: x["date"]):
            t, k = tr["ticker"], kinds.get(tr["ticker"])
            if k not in KR_KINDS:
                continue
            if tr["side"] == "buy":
                open_.setdefault(t, pd.Timestamp(tr["date"]))
            elif t in open_:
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
        pair_other = stored_diffs(store, mx["pair"], cell)
        errors["pair"] = None if pair_other else "PairMissing"
    pair = RP.paired(mine, pair_other) if pair_other else None
    # 후보 고루 들기
    eq_tbl, e = _safe(lambda: make_table(bundle, spec, equal_decide(bundle, mx["equal"]), cell, n_e=len(mx["equal"]), n_s=0, years=years))
    errors["equal"] = _failed(eq_tbl, e, expected)
    eq = RP.paired(mine, RP.diffs_by_year(eq_tbl))
    # 세금 중립 기준(해마다 팔았다 다시 사는 S&P)
    tm, tm_err = None, None
    try:
        tm = RP.vs_tax_matched(table, W3.harvest_bench(bundle["rets"], bundle["fx"], bundle["div"], [r["year"] for r in table], us_calendar=True)) if table else None
    except Exception as ex:  # noqa: BLE001
        tm_err = type(ex).__name__
    errors["tax_matched"] = tm_err or (None if tm else "NoWindows")
    # 무작위 점수 맞수(장부 줄·시도 수에 안 들어감)
    rmeans = []
    for i in range(int(n_random)):
        t, e = _safe(lambda i=i: make_table(bundle, spec, random_decide(base, RANDOM_SEED, i), cell, **kw))
        rmeans.append(V.train_mean(t) if not e and len(t) >= expected else float("nan"))
    bar = V.random_bar(rmeans) if rmeans else float("nan")
    if rmeans and not np.isfinite(bar):
        errors["random"] = "NotFinite"
    crit = V.judge_mix(mean, pair["mean"] if pair else None, eq["mean"] if eq else None, bar, tm["mean"] if tm else None,
                       expect_negative_pair=bool(mx.get("expect_negative_pair")))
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
    ro["pair_reading"] = RP.pair_reading(pair["mean"] if pair else None)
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


def stored_diffs(store, pid: str, cell) -> dict | None:
    """짝 상대(다른 테스트)의 확인 결과 oos.json에서 같은 판의 {시작 해: diff}. 없음·읽기 실패·형식 오류는 None(모름)."""
    try:
        js = store.get_json(f"lab/track/{pid}/oos.json", None)
        if not isinstance(js, dict) or js.get("id") != pid:
            return None
        d = js["cells"][V.cell_name(pid, cell[0], None)]["diffs"]
        out = {int(k): float(v) for k, v in d.items() if v is not None}
        return out or None
    except Exception:  # noqa: BLE001
        return None


# ---------------------------------------------------------------- 실행

def _pct(x):
    return "모름" if x is None or not np.isfinite(x) else f"{x * 100:+.2f}%p"


def cell_line(name, rep, r) -> str:
    c, ro = r["criteria"], r["ro"]
    ok = lambda b: "예" if b else "아니오"  # noqa: E731
    pair = r["pair"]
    return (f"- {name}{'(대표)' if rep else '(보고만)'}: 평균 차이 {_pct(r['mean'])} · 구간 {len(r['diffs'])}/{r['expected']} · 짝 차이 {_pct(pair['mean'] if pair else None)}({ro.get('pair_reading')}) · "
            f"고루 들기 대비 {_pct((r['ro'].get('vs_equal_hold') or {}).get('mean'))} · 무작위 90분위 {_pct(r['bar'])} · 세금 중립 대비 {_pct((ro.get('vs_tax_matched') or {}).get('mean'))} · "
            f"기준 1~4 {ok(c['c1'])}/{ok(c['c2'])}/{ok(c['c3'])}/{ok(c['c4'])}"
            + (f" · {ro['stock_stop_loss']}" if ro.get("stock_stop_loss") else ""))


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
    if bundle is not None and pair_id and pair_id != "no_kr":
        for c in cells_of(spec):
            if stored_diffs(store, pair_id, c) is None:
                missing = [*missing, "짝 상대 결과 없음"]
                break
    if bundle is None or missing:
        pub = [m for m in dict.fromkeys(missing)] if missing else ["자료 없음"]
        log(f"{spec.id}: {WAIT} — 없거나 모자란 자료 {len(pub)}개 → 잠그지 않음")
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

def build_tradable(etf, stock, index, kinds) -> dict:
    """한국 자산의 날짜×자산 사기·팔기 가능 표(미국 달력). 한국이 쉬는 날은 둘 다 False, 한국 거래일은 거래정지·상하한가를 반영. 미국 열·K는 표에 없음(늘 가능)."""
    etf_cols = [c for c, k in kinds.items() if k == "kr_etf" and etf and c in etf["buy_ok"].columns]
    st_cols = [c for c, k in kinds.items() if k == "kr_stock" and stock and c in stock["panel"].codes]
    buy = pd.DataFrame(False, index=index, columns=[*etf_cols, *st_cols])
    sell = buy.copy()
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
                buy.iloc[i, len(etf_cols):] = b.reindex(st_cols).fillna(False).to_numpy(bool)
                sell.iloc[i, len(etf_cols):] = s.reindex(st_cols).fillna(False).to_numpy(bool)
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
    return build_bundle(spec, rets, fx, div, k_ret, k_div, etf, stock, extra, meta), []


def build_bundle(spec, rets, fx, div, k_ret, k_div, etf, stock, extra, meta=None) -> dict:
    """읽은 자료 → 점수·장부 자료 묶음. SPX는 SPY 수정 종가(ETF 판과 같음). 한국 후보 열은 결정일 자격표에 한 번이라도 든 것만."""
    from quant.lab.track import run as TR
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
    delist = {}
    if stock:
        last = stock["ret"].apply(lambda s: s.last_valid_index())
        end = pd.DatetimeIndex(stock["dates"])[-1]
        delist = {c: last[c] for c in st_codes if c in last.index and last[c] is not None and last[c] < end - pd.Timedelta(days=7)}
    return {"rets": book, "fx": fx, "div": bdiv, "kinds": kinds, "krw": krw, "score_data": sd, "delist": delist,
            "tradable": build_tradable(etf, stock, book.index, kinds), "data_version": "|".join(f"{k}:{(v or 'none')[:8]}" for k, v in sorted(((meta or {}).get("sha") or {}).items())) or "none"}
