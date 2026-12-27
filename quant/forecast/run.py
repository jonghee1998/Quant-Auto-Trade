"""예측·규칙 실험 일괄 실행: python -m quant.forecast.run --period dev [--ids A01,K02] [--out lab-out] [--round 2]

2차(Fable 설계 #59): 실험마다 네 조건(자금 1천만·1억 × 비용 1배·2배)으로 돌리고, 기준 조건(1억·1배)으로 점수·DSR·검증 자격을 정한다.
- 연수익 비교는 '청산 세후'(마지막 날 다 팔고 세금까지 낸 금액)로. S&P(SPY 그냥 보유)도 같은 조건.
- DSR은 날마다 '전략 − S&P' 수익으로, 시도 수는 묶음 전체 같은 값(개발 48), 시도 간 분산은 묶음을 다 돌린 뒤 한 번에.
- 기준선(B80·B60·BEQ)은 자: 시도 수에 안 세고 검증에 안 올린다.
- 결과: markdown 표, JSON(코드 버전·데이터 날짜·특성별 첫 사용 날짜·조건별 결과·자격), 실험별 날짜별 평가액 CSV.
홀드아웃(2023~)은 여기서 돌리지 않는다. 1차(30개)는 --round 1 로만(예전 방식 그대로 evaluate).
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import time
from pathlib import Path

import numpy as np
import pandas as pd

from quant import dbconn
from quant.lab.backtest import Costs, run_backtest
from quant.lab.cli import load_div_yield, load_prices
from quant.lab.metrics import deflated_sharpe_excess, drawdown_in, excess_sharpe, liquidated_cagr, max_drawdown, summary
from quant.lab.registry import DbRegistry, Experiment
from quant.lab.splits import DEFAULT_SPLITS, STRESS, VALID_DRAWDOWNS
from quant.lab.strategy import BuyAndHold

from .experiments import BENCHMARKS, CLEAN_MARKET, MACRO_SERIES, PLAN_ISSUE, PREV_TRIALS as PREV_TRIALS4, PREV_TRIALS_R3, ROUND1, ROUND2, Exp
from .features import macro_panel

CONDITIONS = [(100_000_000.0, 1.0), (10_000_000.0, 1.0), (100_000_000.0, 2.0), (10_000_000.0, 2.0)]
BASE = CONDITIONS[0]


def cond_key(c: tuple[float, float]) -> str:
    return f"{int(c[0] / 1e6)}M_x{c[1]:g}"


def load_macro(conn, series: list[str]) -> dict[str, pd.DataFrame]:
    with conn.cursor() as cur:
        cur.execute("select series, ref_date, release_date, value from macro_series where series = any(%s)", (series,))
        df = pd.DataFrame(cur.fetchall(), columns=["series", "ref_date", "release_date", "value"])
    return {k: g.drop(columns="series") for k, g in df.groupby("series")}


def dev_score(m: dict) -> float:
    """계획 #59 개발 점수: (청산 세후 연수익 − S&P 청산 세후) + 0.5 × (S&P 최악 손실 − 전략 최악 손실, 덜 빠진 만큼)."""
    ex = (m.get("liq_cagr") or 0) - (m.get("bench_liq_cagr") or 0)
    dd = (m.get("mdd") or 0) - (m.get("bench_mdd") or 0)  # 둘 다 음수: 덜 빠지면 양수
    return float(ex + 0.5 * dd)


def equity_weight(w: pd.DataFrame | None) -> pd.Series | None:
    """날짜별 주식 노출(SHY 제외, SSO는 2배로 셈)."""
    if w is None or w.empty:
        return None
    cols = [c for c in w.columns if c != "SHY"]
    return sum((w[c] * (2.0 if c == "SSO" else 1.0) for c in cols), pd.Series(0.0, index=w.index))


def run_one(prices, fx, e: Exp, mf, start, end, capital, k, div_yield, bench_res):
    strat = e.build(prices, mf)
    res = run_backtest(prices, fx, strat, start, end, capital_krw=capital, rebalance=e.rebalance, costs=Costs().scaled(k),
                       div_yield=div_yield)
    m = summary(res.nav, bench_res.nav)
    m["liq_cagr"] = liquidated_cagr(res.after_tax_if_liquidated, capital, res.nav)
    m["bench_liq_cagr"] = liquidated_cagr(bench_res.after_tax_if_liquidated, capital, bench_res.nav)
    m["taxes_paid"] = float(sum(res.taxes.values()))
    m["dividend_taxes"] = float(res.dividend_taxes)
    m["trades"] = len(res.trades)
    m["excess_sharpe_daily"] = excess_sharpe(res.nav, bench_res.nav)
    ew = equity_weight(res.weights)
    m["avg_equity"] = float(ew.mean()) if ew is not None else None
    m["score"] = dev_score(m)
    return strat, res, m


def run_batch(prices: pd.DataFrame, fx: pd.Series, exps: list[Exp], benches: list[Exp], mf: pd.DataFrame, *,
              period: str = "dev", div_yield: pd.DataFrame | None = None, conditions=CONDITIONS,
              n_trials: int | None = None, log=print) -> dict:
    """DB 없이 돌 수 있는 본체. 반환: {"rows": [...], "bench": {...}, "n_trials", "trial_var", "daily": {id: DataFrame}}."""
    start, end = DEFAULT_SPLITS.period(period)
    spy = {c: run_backtest(prices, fx, BuyAndHold("SPY"), start, end, capital_krw=c[0], rebalance="M",
                           costs=Costs().scaled(c[1]), div_yield=div_yield) for c in conditions}
    rows, daily = [], {}
    for e in exps + benches:
        t0 = time.time()
        row = {"id": e.id, "group": e.group, "hypothesis": e.hypothesis, "rebalance": e.rebalance,
               "benchmark": e in benches, "cond": {}}
        try:
            for c in conditions:
                strat, res, m = run_one(prices, fx, e, mf, start, end, c[0], c[1], div_yield, spy[c])
                if c == conditions[0]:
                    ic = getattr(strat, "ic", None)
                    row["ic"] = ic() if callable(ic) else {}
                    row["_nav"], row["_bench"] = res.nav, spy[c].nav
                    daily[e.id] = pd.DataFrame({"nav": res.nav, "bench": spy[c].nav, "equity": equity_weight(res.weights)})
                row["cond"][cond_key(c)] = m
            b = row["cond"][cond_key(conditions[0])]
            log(f"{e.id}: 청산 세후 {b['liq_cagr'] * 100:+.1f}% (S&P {b['bench_liq_cagr'] * 100:+.1f}%), "
                f"최악 {b['mdd'] * 100:.0f}% (S&P {b['bench_mdd'] * 100:.0f}%), 점수 {b['score'] * 100:+.1f} ({time.time() - t0:.0f}초)")
        except Exception as ex:  # noqa: BLE001 — 한 실험 실패가 나머지를 막지 않는다
            row["error"] = f"{type(ex).__name__}: {ex}"
            log(f"{e.id}: 실패 {row['error']}")
        rows.append(row)
    # DSR 2단계: 묶음(기준선 제외)을 다 돌린 뒤 시도 간 '초과 샤프' 분산을 한 번에, 시도 수는 모두 같은 값
    trials = [r for r in rows if not r["benchmark"] and "error" not in r]
    srs = [r["cond"][cond_key(conditions[0])]["excess_sharpe_daily"] for r in trials]
    srs = [s for s in srs if s == s]
    var = float(np.var(srs, ddof=1)) if len(srs) >= 2 else None
    n = n_trials if n_trials is not None else 37 + len(ROUND2) + (0 if period == "dev" else len(trials))  # 2차 계획 #59 값
    for r in trials:
        r["cond"][cond_key(conditions[0])]["dsr_excess"] = deflated_sharpe_excess(r["_nav"], r["_bench"], n, var)
        r["cond"][cond_key(conditions[0])]["n_trials"] = n
    if period == "valid":
        for r in rows:
            if "error" in r:
                continue
            r["valid_drawdowns"] = {k: {"strategy": drawdown_in(r["_nav"], *v), "spy": drawdown_in(r["_bench"], *v)}
                                    for k, v in VALID_DRAWDOWNS.items()}
            if r["group"] in ("A", "L"):
                r["stress"] = stress_check(prices, fx, next(e for e in exps if e.id == r["id"]), mf, div_yield)
    for r in rows:
        r.pop("_nav", None), r.pop("_bench", None)
    return {"rows": rows, "n_trials": n, "trial_var": var, "daily": daily}


def stress_check(prices, fx, e: Exp, mf, div_yield) -> dict:
    """과거 스트레스 구간(2005~2009) 최악 손실(보고 전용, 통과 기준 9번). 시세가 모자라면 '확인 못 함'."""
    try:
        s, t = pd.Timestamp(STRESS[0]), pd.Timestamp(STRESS[1])
        need = prices.loc[s:t, ["SPY", "SHY"]]
        if need.dropna().empty or need.dropna().index[0] > s + pd.Timedelta(days=366):
            return {"status": "확인 못 함(시세 없음)"}
        first = need.dropna().index[0]
        res = run_backtest(prices, fx, e.build(prices, mf), first, t, capital_krw=BASE[0], rebalance=e.rebalance, div_yield=div_yield)
        b = run_backtest(prices, fx, BuyAndHold("SPY"), first, t, capital_krw=BASE[0], rebalance="M", div_yield=div_yield)
        return {"status": "ok", "from": str(first.date()), "mdd": max_drawdown(res.nav), "spy_mdd": max_drawdown(b.nav)}
    except Exception as ex:  # noqa: BLE001
        return {"status": f"확인 못 함({type(ex).__name__}: {ex})"}


def eligibility(rows: list[dict]) -> dict:
    """계획 #59 '검증으로 올리는 규칙'을 숫자 그대로. 반환: {id: (자격, 이유)}, promoted(최대 2, 묶음마다 1)."""
    by = {r["id"]: r for r in rows if "error" not in r}
    base, x2 = cond_key(BASE), cond_key((BASE[0], 2.0))
    sc = lambda i: by[i]["cond"][base]["score"] if i in by else float("-inf")  # noqa: E731
    beq = by.get("BEQ", {}).get("cond", {}).get(base, {}).get("liq_cagr")
    out: dict[str, tuple[bool, str]] = {}

    def k_ok(i):
        m = by[i]["cond"][base]
        if beq is None or not (m["liq_cagr"] > beq):
            return False, "BEQ보다 청산 세후 연수익이 높지 않음"
        if i in ("K02", "K03") and not ((by[i].get("ic") or {}).get("ic_mean") or 0) > 0:
            return False, "IC 평균 ≤ 0"
        return True, ""

    for i in ["A01", "A02", "A03", "A04", "L01", "L02", "T07", "T08", "K01", "K02", "K03"]:
        if i not in by:
            out[i] = (False, "실행 실패·없음")
            continue
        m, m2 = by[i]["cond"][base], by[i]["cond"][x2]
        if not m["score"] > 0:
            out[i] = (False, "점수 ≤ 0")
            continue
        if not m2["score"] > 0:
            out[i] = (False, "비용 2배 점수 ≤ 0")
            continue
        g = by[i]["group"]
        ok, why = True, ""
        if i == "A04" and not (sc("A01") > 0 and (sc("A02") > 0 or sc("A03") > 0)):
            ok, why = False, "A01과 (A02 또는 A03) 점수가 각각 > 0 이 아님"
        elif g == "L" and m["mdd"] < m["bench_mdd"]:
            ok, why = False, "개발 최악 손실이 S&P보다 큼"
        elif g == "T":
            ic = by[i].get("ic") or {}
            p = ic.get("base_rate")
            if p is None or ic.get("hit") is None or ic.get("brier") is None:
                ok, why = False, "적중률·브라이어 없음"
            elif not (ic["hit"] > p and ic["brier"] < p * (1 - p)):
                ok, why = False, "적중률·브라이어가 기본 비율 예측보다 낫지 않음"
        elif g == "K":
            ok, why = k_ok(i)
        out[i] = (ok, why)
    if out.get("K03", (False,))[0] and not out.get("K02", (False,))[0]:
        out["K03"] = (False, "K02가 자격 없음")
    passed = sorted([i for i, (ok, _) in out.items() if ok], key=lambda i: -sc(i))
    promoted, groups = [], set()
    for i in passed:
        g = by[i]["group"]
        if g not in groups and len(promoted) < 2:
            promoted.append(i)
            groups.add(g)
    return {"by_id": {i: {"eligible": ok, "why": why} for i, (ok, why) in out.items()}, "promoted": promoted}


def table(res: dict, period: str, elig: dict | None) -> str:
    p = lambda v, d=1: "—" if v is None or v != v else f"{v * 100:+.{d}f}%"  # noqa: E731
    x = lambda v, d=2: "—" if v is None or v != v else f"{v:.{d}f}"  # noqa: E731
    base, keys = cond_key(BASE), [cond_key(c) for c in CONDITIONS]
    out = [f"### 실험실 2차 · Fable 설계 #59 · {period} · 기준 조건 1억·비용 1배", "",
           "| 실험 | 묶음 | 청산 세후 | S&P | 최악 손실 | S&P | 오른/내린 달 | 매매 | 평균 주식 | 예측력 | S&P 대비 DSR | 점수(1억·1배 / 1천만·1배 / 1억·2배 / 1천만·2배) | 자격 |",
           "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    rows = sorted(res["rows"], key=lambda r: (r["benchmark"], -(r.get("cond", {}).get(base, {}).get("score", -9))))
    for r in rows:
        if "error" in r:
            out.append(f"| {r['id']} | {r['group']} | 실패: {r['error'][:60]} |" + " |" * 10)
            continue
        m, ic = r["cond"][base], r.get("ic") or {}
        pred = (f"IC {ic['ic_mean']:+.3f} (t {ic['ic_t']:.1f})" if ic.get("ic_mean") is not None
                else f"적중 {ic['hit'] * 100:.0f}%/기본 {ic['base_rate'] * 100:.0f}%" if ic.get("hit") is not None else "—")
        scores = " / ".join(f"{r['cond'][k]['score'] * 100:+.1f}" for k in keys)
        e = (elig or {}).get("by_id", {}).get(r["id"])
        tag = "기준선" if r["benchmark"] else ("—" if e is None else ("✅ 올림" if r["id"] in elig["promoted"] else "자격" if e["eligible"] else f"✗ {e['why']}"))
        out.append(f"| {r['id']} | {r['group']} | {p(m['liq_cagr'])} | {p(m['bench_liq_cagr'])} | {p(m['mdd'], 0)} | {p(m['bench_mdd'], 0)} | "
                   f"{x(m['up_capture'])}/{x(m['down_capture'])} | {m['trades']} | {x(m.get('avg_equity'))} | {pred} | "
                   f"{x(m.get('dsr_excess'))} | {scores} | {tag} |")
    out += ["", f"시도 수 {res['n_trials']}(묶음 전체 같은 값), 시도 간 초과 샤프 분산은 묶음을 다 돌린 뒤 계산. "
            "청산 세후 = 마지막 날 다 팔고 양도세까지 낸 금액 기준 연수익(배당세 15%·슬리피지·환전 포함). "
            "점수 = 청산 세후 차이 + 0.5 × 최악 손실 개선."]
    if elig is not None:
        out += ["", f"검증으로 올림(계획 규칙대로 자동): {', '.join(elig['promoted']) or '없음 → 검증 안 돌리고 라운드 종료'}"]
    if period == "valid":
        out += ["", "| 실험 | " + " | ".join(VALID_DRAWDOWNS) + " | 스트레스 2005~09 |", "|---|" + "---|" * (len(VALID_DRAWDOWNS) + 1)]
        for r in rows:
            if "valid_drawdowns" not in r:
                continue
            cells = [f"{p(v['strategy'], 0)} vs {p(v['spy'], 0)}" for v in r["valid_drawdowns"].values()]
            st = r.get("stress")
            st_s = "—" if st is None else (f"{p(st['mdd'], 0)} vs {p(st['spy_mdd'], 0)}" if st["status"] == "ok" else st["status"])
            out.append(f"| {r['id']} | " + " | ".join(cells) + f" | {st_s} |")
    return "\n".join(out)


def _clean(v):
    """jsonb는 NaN을 못 받는다 → None(중첩 포함)."""
    if isinstance(v, dict):
        return {k: _clean(x) for k, x in v.items()}
    if isinstance(v, float) and v != v:
        return None
    return v


def first_dates(mf: pd.DataFrame, cols: list[str]) -> dict[str, str | None]:
    return {c: (str(mf[c].first_valid_index().date()) if c in mf and mf[c].first_valid_index() is not None else None) for c in cols}


def _round1(a, conn, prices, fx, mf, sha):
    """1차 30개(기록용): 예전 방식(evaluate)."""
    from quant.lab.run import evaluate
    reg = DbRegistry(conn)
    pick = {s.strip() for s in a.ids.split(",") if s.strip()}
    for e in [e for e in ROUND1 if not pick or e.id in pick]:
        m = evaluate(prices, fx, e.build(prices, mf), hypothesis=e.hypothesis, params={"group": e.group, "rebalance": e.rebalance},
                     period=a.period, registry=reg, data_version=str(prices.index[-1].date()), code_version=sha, rebalance=e.rebalance)
        conn.commit()
        print(f"{e.id}: 연수익 {m['cagr'] * 100:+.1f}%", flush=True)
    return 0


def _round3(a, conn, prices, fx, mf, sha, out: Path) -> int:
    """3차(계획 #66): 청산 기준 평가액으로 모든 지표, 베타 보정 알파, 계획 규칙대로 자격·통과."""
    from .experiments import BENCHMARKS3, ROUND3
    from .round3 import BASE, ck, eligibility3, pass_table3, run_batch3, table3
    div = load_div_yield(conn)
    reg = DbRegistry(conn)
    pick = {s.strip() for s in a.ids.split(",") if s.strip()}
    exps = [e for e in ROUND3 if not pick or e.id in pick]
    db_trials = reg.distinct_trials()
    if a.period == "dev":
        n = max(PREV_TRIALS_R3 + len(ROUND3), db_trials)
    else:
        n = 5 + len(exps)  # 검증에 올라간 전략 수: 1차 5 + 이번에 올린 수(계획 #66 통과 기준 7)
    # 실업률 첫 발표값 점검: 2003~2022에 발표가 기준월보다 60일 넘게 늦게 기록된 값이 있으면 멈춘다(계획 #66)
    um = load_macro(conn, ["UNRATE"]).get("UNRATE")
    if um is not None and not um.empty:
        late = um[(pd.to_datetime(um["ref_date"]) >= "2003-01-01") & (pd.to_datetime(um["ref_date"]) <= "2022-12-31")
                  & ((pd.to_datetime(um["release_date"]) - pd.to_datetime(um["ref_date"])).dt.days > 60)]
        if len(late):
            print(f"멈춤: 실업률 발표일이 60일 넘게 늦은 값 {len(late)}개(예: {late.iloc[0]['ref_date']}) — 계획 #66 규칙")
            return 1
    else:
        print("멈춤: 실업률(UNRATE) 기록이 없다")
        return 1
    first = {t: (str(prices[t].first_valid_index().date()) if t in prices and prices[t].first_valid_index() is not None else None)
             for t in ["SPY", "IVV", "SHY", "TLT", "GLD"]}
    if a.period == "dev" and (first["SPY"] is None or first["SHY"] is None or first["SPY"] > "2003-01-01" or first["SHY"] > "2003-01-01"):
        print(f"멈춤: SPY·SHY 시세가 2003-01-01 이전부터 없다 {first}")
        return 1
    res = run_batch3(prices, fx, exps, BENCHMARKS3, mf, period=a.period, div_yield=div, n_trials=n,
                     log=lambda s: print(s, flush=True))
    elig = eligibility3(res["rows"]) if a.period == "dev" else None
    passes, combined = None, {}
    if a.period == "valid":
        both = run_batch3(prices, fx, exps, [], mf, period="valid", div_yield=div, conditions=[BASE], n_trials=n,
                          start="2004-01-01", end="2022-12-31", log=lambda s: print("[2004~2022] " + s, flush=True))
        combined = {r["id"]: r["cond"][ck(BASE)]["alpha_t"] for r in both["rows"] if "error" not in r}
        passes = pass_table3(res["rows"], combined)
    data_date = str(prices.index[-1].date())
    for r in res["rows"]:
        if r["benchmark"] or "error" in r:
            continue
        m = {k: v for k, v in r["cond"][ck(BASE)].items() if k not in ("year_end", "bench_year_end", "valid_drawdowns")}
        m["conditions"] = {k: {kk: v.get(kk) for kk in ("liq_cagr", "mdd", "alpha", "score", "trades")} for k, v in r["cond"].items()}
        reg.add(Experiment(r["id"], r["hypothesis"], {"group": r["group"], "rebalance": r["rebalance"], "plan": 66},
                           a.period, data_date, sha, _clean(m), False))
    conn.commit()
    for k, df in res.pop("daily").items():
        df.to_csv(out / f"daily-{a.period}-{k}.csv", index_label="date")
    meta = {"plan_issue": 66, "round": 3, "code_version": sha, "data_date": data_date, "period": a.period,
            "split": [str(x.date()) if x is not None else None for x in DEFAULT_SPLITS.period(a.period)],
            "n_trials": n, "db_distinct_trials": db_trials, "price_first_dates": first,
            "unrate_first": str(mf["unrate_latest"].first_valid_index()) if "unrate_latest" in mf else None,
            "dividend_days": int(div.notna().sum().sum()) if not div.empty else 0, "combined_alpha_t": combined}
    md = table3(res, a.period, 66, elig, passes)
    (out / f"forecast-{a.period}.md").write_text(md)
    (out / f"forecast-{a.period}.json").write_text(json.dumps({"meta": meta, **res, "eligibility": elig, "passes": passes},
                                                              ensure_ascii=False, default=str, indent=1))
    print(md)
    return 0 if any("error" not in r for r in res["rows"]) else 1


def load_kr_etfs(conn) -> dict[str, pd.Series]:
    """검산용 실제 국내 상장 S&P500 ETF(환노출 1개·환헤지 1개) 종가. 이름으로 고른다(공개 시세)."""
    out = {}
    with conn.cursor() as cur:
        cur.execute("""select i.name, p.date, p.close * coalesce(p.adj_factor, 1) from prices_daily p join instruments i on i.id = p.instrument_id
                       where i.market = 'KR' and i.name ilike '%%S&P500%%' and i.name not ilike '%%레버리지%%'
                         and i.name not ilike '%%인버스%%' and i.name not ilike '%%커버드%%' and i.name not ilike '%%TR%%'""")
        df = pd.DataFrame(cur.fetchall(), columns=["name", "date", "close"])
    if df.empty:
        return out
    df["date"] = pd.to_datetime(df["date"])
    n = df.groupby("name").size()
    hedged = [x for x in n.index if "(H)" in x]
    plain = [x for x in n.index if "(H)" not in x and x.endswith("S&P500")]
    for key, names in (("U", plain), ("H", hedged)):
        if names:
            best = max(names, key=lambda x: n[x])
            out[key] = df[df["name"] == best].set_index("date")["close"].astype(float).sort_index().rename(best)
    return out


def _round4(a, conn, prices, fx, mf, sha, out: Path) -> int:
    """4차(계획 #73): 계좌 모형·크기별, 구조 몫·판단 몫, 계획 규칙대로 자격·통과, R4_GL 보고."""
    from . import synthetic as SYN
    from .experiments import BENCHMARKS4, ROUND4
    from .features import asof_series, unrate_signal
    from .round4 import BASE, Ctx, ck, eligibility4, gl_report, pass_table4, run_batch4, table4
    from quant.lab.splits import DEV_FX
    macro = load_macro(conn, ["IR3TIB01KRM156N", "DTB3", "UNRATE"])
    for need in ("IR3TIB01KRM156N", "DTB3"):
        if need not in macro or macro[need].empty:
            print(f"멈춤: {need} 기록이 없다(수집 먼저)")
            return 1
    idx = prices.index
    kr3m, us3m = asof_series(macro["IR3TIB01KRM156N"], idx), asof_series(macro["DTB3"], idx)
    syn = SYN.build(prices, fx, kr3m, us3m)
    px = prices.join(syn)
    mf = mf.copy()
    mf["fx_lag"] = fx.reindex(idx).ffill().shift(1)  # 신호에는 전 영업일까지의 환율만
    div = load_div_yield(conn)
    first = {t: (str(px[t].first_valid_index().date()) if t in px and px[t].first_valid_index() is not None else None)
             for t in ["SPY", "IVV", "SHY", "VFINX", "KSPX_U", "KSPX_H", "KUST_U", "KRWCASH"]}
    fx_first = str(fx.dropna().index[0].date()) if len(fx.dropna()) else None
    exps = [e for e in ROUND4 if not ({s.strip() for s in a.ids.split(",") if s.strip()}) or e.id in {s.strip() for s in a.ids.split(",")}]
    if first["SPY"] is None or first["SPY"] > "1998-03-01" or fx_first is None or fx_first > "1998-03-01":
        # 계획: SPY 1998년 시세를 못 받으면 F도 2004~2017로
        import quant.lab.splits as SP
        SP.DEV_FX = ("2004-01-01", "2017-12-31")
        import quant.forecast.round4 as R4
        R4.DEV_FX = SP.DEV_FX
        print(f"F 개발 구간을 2004~2017로(SPY·환율 첫 날 {first['SPY']}·{fx_first})")
    reg = DbRegistry(conn)
    db_trials = reg.distinct_trials()
    n = max(PREV_TRIALS4 + len(ROUND4), db_trials)
    f_var = None
    if a.period == "valid":
        rows = [r for r in reg.all() if r["strategy"].startswith("R4_F") and r["period"] == "dev" and (r["metrics"] or {}).get("f_var")]
        f_var = float(rows[-1]["metrics"]["f_var"]) if rows else None
    ctx = Ctx(px, fx, mf, div)
    res = run_batch4(ctx, exps, BENCHMARKS4, period=a.period, n_trials=n, f_var=f_var, log=lambda s: print(s, flush=True))
    # 합성 시세 검산: 실제 국내 ETF와 연 추적 차이(0.5%p 넘으면 I·F 결과 '믿기 어려움', 검증에 안 올림)
    real = load_kr_etfs(conn)
    track = {k: dict(SYN.tracking_gap(syn["KSPX_U" if k == "U" else "KSPX_H"], v), name=v.name) for k, v in real.items()}
    doubtful = any((t.get("gap") is not None and abs(t["gap"]) > 0.005) for t in track.values())
    elig, passes, gl = None, None, None
    if a.period == "dev":
        elig = eligibility4(res["rows"])
        if doubtful:
            kept = [i for i in elig["promoted"] if not (i.startswith("R4_I") or i.startswith("R4_F"))]
            elig["dropped_for_tracking"] = [i for i in elig["promoted"] if i not in kept]
            elig["promoted"] = kept
        vf = px[["VFINX"]].rename(columns={"VFINX": "SPY"}) if "VFINX" in px else pd.DataFrame()
        if not vf.empty:
            bill = (1 + us3m.reindex(px.index).ffill().fillna(0) / 100 / 252).cumprod() * 100
            vf["SHY"] = bill
            um = macro.get("UNRATE")
            late = 0
            if um is not None and not um.empty:
                late = int((((pd.to_datetime(um["release_date"]) - pd.to_datetime(um["ref_date"])).dt.days > 60)
                            & (pd.to_datetime(um["ref_date"]) >= "1979-01-01")).sum())
            if late:
                gl = {"status": f"확인 못 함(실업률 발표일이 60일 넘게 늦은 값 {late}개 — 첫 발표 기록이 그 전엔 없음)"}
            else:
                gl = gl_report(vf, unrate_signal(um, px.index))
        else:
            gl = {"status": "확인 못 함(VFINX 시세 없음)"}
    else:
        passes = pass_table4(res, exps, BENCHMARKS4)
    data_date = str(prices.index[-1].date())
    for r in res["rows"]:
        if r["benchmark"] or "error" in r:
            continue
        m = {k: v for k, v in r["cond"][ck(BASE)].items() if k not in ("year_end", "valid_drawdowns", "i1_valid_drawdowns", "judge_years")}
        if r["group"] == "F" and a.period == "dev":
            m["f_var"] = res["f_var"]
        m["conditions"] = {k: {kk: v.get(kk) for kk in ("liq_cagr", "mdd", "struct_share", "judge_share", "trades")} for k, v in r["cond"].items()}
        reg.add(Experiment(r["id"], r["hypothesis"], {"group": r["group"], "account": r["account"], "plan": 73},
                           a.period, data_date, sha, _clean(m), False))
    conn.commit()
    for k, df in res.pop("daily").items():
        df.to_csv(out / f"daily-{a.period}-{k}.csv", index_label="date")
    res.pop("_runner", None)
    meta = {"plan_issue": 73, "round": 4, "code_version": sha, "data_date": data_date, "period": a.period,
            "n_trials": n, "db_distinct_trials": db_trials, "f_var": res["f_var"], "first_dates": first, "fx_first": fx_first,
            "dev_fx": __import__("quant.lab.splits", fromlist=["DEV_FX"]).DEV_FX, "tracking": track, "tracking_doubtful": doubtful,
            "gl": gl, "dividend_days": int(div.notna().sum().sum()) if not div.empty else 0}
    md = table4(res, a.period, 73, elig, passes, {"합성 시세 검산": track, "R4_GL(보고 전용)": gl} if a.period == "dev" else {"합성 시세 검산": track})
    (out / f"forecast-{a.period}.md").write_text(md)
    (out / f"forecast-{a.period}.json").write_text(json.dumps({"meta": meta, **res, "eligibility": elig, "passes": passes},
                                                              ensure_ascii=False, default=str, indent=1))
    print(md)
    return 0 if any("error" not in r for r in res["rows"]) else 1


def load_kr_sp500(conn) -> dict[str, pd.Series]:
    """검산용 국내 상장 S&P500 ETF 전부(이름 → 종가). 수집 쪽 이름 규칙(KR_TRACK_NAME)을 다시 쓴다."""
    from quant.ingest.sources import KR_TRACK_NAME
    with conn.cursor() as cur:
        cur.execute("""select i.name, p.date, p.close from prices_daily p join instruments i on i.id = p.instrument_id
                       where i.market = 'KR' and i.name ilike '%%S&P500%%'""")
        df = pd.DataFrame(cur.fetchall(), columns=["name", "date", "close"])
    out = {}
    for name, g in df.groupby("name"):
        if KR_TRACK_NAME.match(name.strip()):
            out[name] = g.assign(date=pd.to_datetime(g["date"])).set_index("date")["close"].astype(float).sort_index()
    return out


def _round5(a, conn, prices, fx, mf, sha, out: Path) -> int:
    """5차(계획 #79): 검산 먼저 → 입금 일정 × 계좌 구조(가계 모형) → 계획 규칙대로 자격·통과 + 재보고(R4_GL·4차 I)."""
    from . import synthetic as SYN
    from .features import asof_series, unrate_signal
    from .round4 import gl_report
    from .round5 import BENCH5, ROUND5, ck, eligibility5, pass_table5, run_batch5, strip, table5
    macro = load_macro(conn, ["IR3TIB01KRM156N", "DTB3", "UNRATE"])
    idx = prices.index
    kr3m, us3m = asof_series(macro["IR3TIB01KRM156N"], idx), asof_series(macro["DTB3"], idx)
    div = load_div_yield(conn)
    syn = SYN.build(prices, fx, kr3m, us3m)
    syn["KSPX_N"] = SYN.with_us_div_tax(syn["KSPX_U"], div["SPY"] if "SPY" in div else None)
    # 0. 검산(실험보다 먼저, 차이만 출력). 판정용 = 재투자형(TR) 중 가장 긴 것, 없으면 일반 중 가장 긴 것
    real = load_kr_sp500(conn)
    track, judge_name = {}, None
    for name, s in real.items():
        if "(H)" in name:
            continue
        cells = {}
        for col in ("KSPX_U", "KSPX_N"):
            cells[col] = {"all": SYN.tracking_trend(syn[col], s), "~2024": SYN.tracking_trend(syn[col], s.loc[:"2024-12-31"]),
                          "2025~": SYN.tracking_trend(syn[col], s.loc["2025-01-01":])}
        track[name] = cells
    cands = sorted([n for n in track if "TR" in n], key=lambda n: -len(real[n])) or sorted(track, key=lambda n: -len(real[n]))
    verdict = {"status": "확인 못 함", "deduct": None, "why": "실제 ETF 시세 없음"}
    if cands:
        judge_name = cands[0]
        verdict = SYN.tracking_verdict(track[judge_name]["KSPX_N"]["all"])
    tracking_ok = verdict["status"] == "확인됨"
    g = verdict.get("deduct") or 0.0
    if g > 0:
        syn["KSPX_N"] = SYN.haircut(syn["KSPX_N"], g)
    print(f"검산: {judge_name} → {verdict}", flush=True)
    px = prices.join(syn)
    pick = {s.strip() for s in a.ids.split(",") if s.strip()}
    exps = [e for e in ROUND5 if not pick or e.id in pick]
    res = run_batch5(px, fx, div, exps, BENCH5, period=a.period, log=lambda s: print(s, flush=True))
    extra = {"합성 시세 검산(차이만)": {"judge_etf": judge_name, "verdict": verdict,
                                  "cells": {n: {c: {k: {kk: vv for kk, vv in v.items() if kk in ("n", "g", "upper95")} for k, v in d.items()}
                                                for c, d in cells.items()} for n, cells in track.items()}}}
    elig = passes = None
    if a.period == "dev":
        elig = eligibility5(res, px, fx, div, tracking_ok)
        # 재보고 1: 4차 I1~I3(배당세 0, KSPX_U) — 같은 가계 엔진으로
        from .round5 import E5, Hold
        r4 = [E5("R4_I1(재)", "재보고", "", lambda: Hold("x", "isa", {"KSPX_N": 1.0}), ("L1억",), "L1억"),
              E5("R4_I2(재)", "재보고", "", lambda: Hold("x", "isa", {"KSPX_N": 0.9, "KUST_U": 0.1}, rebalance="band"), ("L1억",), "L1억"),
              E5("R4_I3(재)", "재보고", "", lambda: Hold("x", "isa", {"KSPX_N": 0.8, "KUST_U": 0.2}, rebalance="band"), ("L1억",), "L1억")]
        px4 = px.copy()
        px4["KSPX_N"] = px["KSPX_U"]
        rr = run_batch5(px4, fx, div, r4, [], period="dev", log=lambda s: print("[4차 재] " + s, flush=True))
        extra["4차 I 재계산(배당세 0)"] = {r["id"]: {k: round(v["irr"] * 100, 2) for k, v in r["cond"].items() if "_x1" in k}
                                      for r in strip(rr)["rows"] if "error" not in r}
        # 재보고 2: R4_GL — 늦은 발표 검사는 기준일 1979-01~2020-12 안만, 범위 안이면 실제 발표일 그대로 쓰고 날짜 출력
        um = macro.get("UNRATE")
        late = um[((pd.to_datetime(um["release_date"]) - pd.to_datetime(um["ref_date"])).dt.days > 60)] if um is not None else None
        late_in = late[(pd.to_datetime(late["ref_date"]) >= "1979-01-01") & (pd.to_datetime(late["ref_date"]) <= "2020-12-31")] if late is not None else []
        vf = px[["VFINX"]].rename(columns={"VFINX": "SPY"}).copy() if "VFINX" in px else None
        if vf is not None:
            vf["SHY"] = (1 + us3m.reindex(px.index).ffill().fillna(0) / 100 / 252).cumprod() * 100
            gl = gl_report(vf, unrate_signal(um, px.index))
        else:
            gl = {"status": "확인 못 함(VFINX 없음)"}
        gl["late_all"] = [] if late is None else [str(x) for x in late["ref_date"].tolist()]
        gl["late_in_range"] = [] if late_in is None or len(late_in) == 0 else [str(x) for x in late_in["ref_date"].tolist()]
        extra["R4_GL 재보고"] = gl
    else:
        passes = pass_table5(res, px, fx, div)
    reg = DbRegistry(conn)
    data_date = str(prices.index[-1].date())
    for r in res["rows"]:
        if r["benchmark"] or "error" in r:
            continue
        b = r["cond"].get(r["base"]) or next(iter(r["cond"].values()))
        m = {k: v for k, v in b.items() if not k.startswith("_") and k not in ("declines",)}
        m["conditions"] = {k: {kk: v.get(kk) for kk in ("irr", "struct_share", "mdd_krw", "mdd_usd")} for k, v in r["cond"].items()}
        reg.add(Experiment(r["id"], r["hypothesis"], {"group": r["group"], "plan": 79, "base": r["base"]}, a.period, data_date,
                           sha, _clean(m), False))
    conn.commit()
    strip(res)
    md = table5(res, a.period, 79, elig, passes, extra)
    meta = {"plan_issue": 79, "round": 5, "code_version": sha, "data_date": data_date, "period": a.period,
            "tracking_ok": tracking_ok, "deduct": g, "db_distinct_trials": reg.distinct_trials()}
    (out / f"forecast-{a.period}.md").write_text(md)
    (out / f"forecast-{a.period}.json").write_text(json.dumps({"meta": meta, **res, "eligibility": elig, "passes": passes, "extra": extra},
                                                              ensure_ascii=False, default=str, indent=1))
    print(md)
    return 0 if any("error" not in r for r in res["rows"]) else 1


def load_raw_close(conn, code: str) -> pd.Series:
    with conn.cursor() as cur:
        cur.execute("""select p.date, p.close from prices_daily p join instruments i on i.id = p.instrument_id
                       where i.market = 'US' and i.code = %s order by p.date""", (code,))
        df = pd.DataFrame(cur.fetchall(), columns=["date", "close"])
    return df.assign(date=pd.to_datetime(df["date"])).set_index("date")["close"].astype(float)


def _round6(a, conn, prices, fx, mf, sha, out: Path) -> int:
    """6차(계획 #85): 검산(방법 B — 분배금 자료 없음) → H·W·G → 긴 과거 관문(G0) → K1 보고. 모든 표에 '세법 확인 필요'."""
    from . import synthetic as SYN
    from .features import asof_series, unrate_signal
    from .household_bridge import k1_report
    from .round6 import BENCH6, ROUND6, TAX_NOTE, eligibility6, gl_report6, pass_table6, run_batch6, strip, table6
    macro = load_macro(conn, ["IR3TIB01KRM156N", "DTB3", "UNRATE"])
    idx = prices.index
    kr3m, us3m = asof_series(macro["IR3TIB01KRM156N"], idx), asof_series(macro["DTB3"], idx)
    div = load_div_yield(conn)
    syn = SYN.build(prices, fx, kr3m, us3m)
    syn["KSPX_N"] = SYN.with_us_div_tax(syn["KSPX_U"], div["SPY"] if "SPY" in div else None)
    # 검산: 분배금 자료(SEIBRO·KRX)를 자동으로 받을 출처를 못 찾음 → 계획의 방법 B(가격끼리: SPY 수정 전 종가 × 환율 − 보수)
    raw = load_raw_close(conn, "SPY")
    syn["KSPX_P"] = SYN.price_only(raw, fx).reindex(idx)
    real = load_kr_sp500(conn)
    pick = lambda key: next((n for n in real if n.replace(" ", "").startswith(key)), None)  # noqa: E731
    jn, cn = pick("TIGER미국S&P500"), pick("ACE미국S&P500")
    win = ("2021-01-04", "2025-12-30")
    tr_main = SYN.tracking_trend(syn["KSPX_P"], real[jn].loc[win[0]:win[1]]) if jn else {"n": 0, "g": None}
    tr_chk = SYN.tracking_trend(syn["KSPX_P"], real[cn].loc[win[0]:win[1]]) if cn else None
    verdict = SYN.tracking_verdict6(tr_main, tr_chk) if jn else {"status": "확인 못 함", "deduct": None, "why": "판정 종목 시세 없음"}
    tracking_ok = verdict["status"] == "확인됨"
    if (verdict.get("deduct") or 0) > 0:
        syn["KSPX_N"] = SYN.haircut(syn["KSPX_N"], verdict["deduct"])
    print(f"검산(방법 B, {jn} / 확인 {cn}): {verdict}", flush=True)
    px = prices.join(syn)
    unrate = unrate_signal(macro.get("UNRATE"), idx)
    ctx = {"spy": prices["SPY"], "unrate": unrate}
    # G0 관문(긴 과거, 달러·세금 0·비용 포함)
    gate = {"status": "확인 못 함(VFINX 없음)", "pass": False}
    if "VFINX" in px:
        vf = px[["VFINX"]].rename(columns={"VFINX": "SPY"}).copy()
        vf["SHY"] = (1 + us3m.reindex(idx).ffill().fillna(0) / 100 / 252).cumprod() * 100
        gate = gl_report6(vf, unrate)
    print(f"R6_G0 관문: {gate.get('less')}/{gate.get('n')} 덜 빠짐, 1980~2003 {gate.get('cagr_80_03')} vs {gate.get('hold_80_03')} → {gate.get('pass')}", flush=True)
    ids = {s.strip() for s in a.ids.split(",") if s.strip()}
    exps = [e for e in ROUND6 if not ids or e.id in ids]
    res = run_batch6(px, fx, div, ctx, exps, BENCH6, period=a.period, log=lambda s: print(s, flush=True))
    extra = {"검산(방법 B·차이만)": {"judge": jn, "check": cn, "window": win,
                                "main": {k: v for k, v in tr_main.items() if k in ("n", "g", "upper95")},
                                "check_g": None if not tr_chk else {k: v for k, v in tr_chk.items() if k in ("n", "g", "upper95")},
                                "verdict": verdict, "note": "분배금 자료 자동 수집 출처 없음 → 계획의 방법 B"},
             "R6_G0 관문": {k: v for k, v in gate.items() if k != "episodes"},
             "R6_G0 하락 목록": gate.get("episodes")}
    elig = passes = None
    if a.period == "dev":
        elig = eligibility6(res, px, fx, div, ctx, tracking_ok, gate)
        if jn:
            extra["R6_K1(보고·차이만)"] = k1_report(px, fx, div, real[jn], syn["KSPX_P"])
    else:
        passes = pass_table6(res)
    reg = DbRegistry(conn)
    data_date = str(prices.index[-1].date())
    for r in res["rows"]:
        if r["benchmark"] or "error" in r:
            continue
        b = r["cond"][r["base"]]
        m = {k: v for k, v in b.items() if not k.startswith("_") and k not in ("valid_dd",)}
        m["conditions"] = {k: {kk: v.get(kk) for kk in ("irr", "irr_E0", "struct_share", "judge_share")} for k, v in r["cond"].items()}
        reg.add(Experiment(r["id"], r["hypothesis"], {"group": r["group"], "plan": PLAN_ISSUE, "base": r["base"]}, a.period, data_date,
                           sha, _clean(m), False))
    for gid in ("R6_G0", "R6_K1"):  # 보고용도 시도 수에 넣는다(계획 #85)
        if not ids or gid in ids:
            reg.add(Experiment(gid, "보고 전용", {"group": "보고", "plan": PLAN_ISSUE}, a.period, data_date, sha,
                               _clean({"gate_pass": gate.get("pass"), "less": gate.get("less"), "n": gate.get("n")}), False))
    conn.commit()
    strip(res)
    md = table6(res, a.period, PLAN_ISSUE, elig, passes, extra)
    meta = {"plan_issue": PLAN_ISSUE, "round": 6, "code_version": sha, "data_date": data_date, "period": a.period, "tax_note": TAX_NOTE,
            "tracking_ok": tracking_ok, "db_distinct_trials": reg.distinct_trials()}
    (out / f"forecast-{a.period}.md").write_text(md)
    (out / f"forecast-{a.period}.json").write_text(json.dumps({"meta": meta, **res, "eligibility": elig, "passes": passes, "extra": extra},
                                                              ensure_ascii=False, default=str, indent=1))
    print(md)
    return 0 if any("error" not in r for r in res["rows"]) else 1


def _round7(a, conn, prices, fx, mf, sha, out: Path) -> int:
    """7차(계획 #93): SSO 합성 2배 검산 → 긴 과거 관문(G0-M·G0-X) → M·E·X → 자격(개발)·통과(검증). 주문 코드 없음."""
    from . import synthetic as SYN
    from .features import asof_series
    from .round7 import BENCH7, NOTE, PREV_TRIALS7, ROUND7, eligibility7, gate7, pass_table7, run_batch7, strip, table7
    need = ["SPY", "SHY", "EFA", "IEF", "TLT"]
    miss = [t for t in need if t not in prices or prices[t].first_valid_index() is None or prices[t].first_valid_index() > pd.Timestamp("2003-01-01")]
    if miss:
        print(f"멈춤: 2003-01-01 이전부터 있어야 하는 시세가 없다 {miss}")
        return 1
    macro = load_macro(conn, ["IR3TIB01KRM156N", "DTB3"])
    idx = prices.index
    kr3m, us3m = asof_series(macro["IR3TIB01KRM156N"], idx), asof_series(macro["DTB3"], idx)
    div = load_div_yield(conn)
    px = prices.copy()
    px["KRWCASH"] = SYN.build(prices, fx, kr3m, us3m)["KRWCASH"]
    # SSO: 2006-06 이전은 합성 2배로 잇는다. 검산은 개발 구간 안(2006-07~2017-12)에서만
    syn2 = SYN.leveraged2x(prices["SPY"], us3m)
    tr = {"n": 0, "g": None}
    if "SSO" in prices and prices["SSO"].notna().any():
        tr = SYN.same_day_slope(syn2, prices["SSO"].loc["2006-07-01":"2017-12-31"])
    verdict = SYN.leverage_verdict(tr)
    sso_ok = verdict["status"] == "확인됨"
    if (verdict.get("deduct") or 0) > 0:
        syn2 = SYN.haircut(syn2.dropna(), verdict["deduct"]).reindex(idx)
    px["SSO"] = SYN.splice(syn2, prices["SSO"]).reindex(idx) if "SSO" in prices else syn2
    print(f"SSO 합성 2배 검산: {verdict} (n {tr.get('n')}, 연 차이 {tr.get('g')})", flush=True)
    gate = gate7(prices, us3m)
    print(f"R7_G0 관문: M {gate['M'].get('pass')} · X {gate['X'].get('pass')} {gate.get('why', '')}", flush=True)
    ids = {s.strip() for s in a.ids.split(",") if s.strip()}
    exps = [e for e in ROUND7 if not ids or e.id in ids]
    reg = DbRegistry(conn)
    db_trials = reg.distinct_trials()
    n = max(db_trials, PREV_TRIALS7 + 10)
    res = run_batch7(px, fx, exps, BENCH7, period=a.period, div_yield=div, n_trials=n, log=lambda s: print(s, flush=True))
    by = {r["id"]: r for r in res["rows"] if "error" not in r}
    first = {t: (str(prices[t].first_valid_index().date()) if t in prices and prices[t].first_valid_index() is not None else None)
             for t in ["SPY", "EFA", "EEM", "VNQ", "IEF", "TLT", "GLD", "DBC", "PDBC", "SHY", "SSO", "VFINX", "VWIGX", "VEIEX", "FRESX", "VFITX", "VUSTX"]}
    g_short = {k: ({kk: vv for kk, vv in v.items() if kk != "episodes"} if isinstance(v, dict) else v) for k, v in gate.items()}
    extra = {"SSO 합성 2배 검산(2006-07~2017-12, 같은 날 종가)": {"n": tr.get("n"), "g": tr.get("g"), "upper95": tr.get("upper95"), "verdict": verdict},
             "R7_G0 긴 과거 관문": g_short,
             "R7_G0 하락 목록(M: 정적 보유 −10% 초과 · X: S&P −15% 초과)": {k: gate[k].get("episodes") for k in ("M", "X")},
             "시세 시작일": first}
    if "DBC" in prices and "PDBC" in prices:
        w = prices[["DBC", "PDBC"]].loc["2015-01-01":"2017-12-31"].dropna()
        if len(w) > 250:
            extra["DBC ↔ PDBC 2015~2017 연수익(실거래 대체 확인)"] = {t: float((w[t].iloc[-1] / w[t].iloc[0]) ** (252 / len(w)) - 1) for t in w}
    if "R7_M1" in by and "R7_M4" in by:
        k = next(iter(by["R7_M1"]["cond"]))
        extra["R7_M4 확인(대피처 달러 − 원화 현금, 원화 최악 손실 차이)"] = by["R7_M1"]["cond"][k]["mdd"] - by["R7_M4"]["cond"][k]["mdd"]
    elig = passes = None
    if a.period == "dev":
        elig = eligibility7(res, gate, sso_ok)
        extra["2008-01~2009-06을 뺀 연수익(일수익 이어 붙임, 보고)"] = {i: {"s": r["cond"][next(iter(r["cond"]))].get("ex0809"),
                                                              "spy": r["cond"][next(iter(r["cond"]))].get("bench_ex0809")} for i, r in by.items()}
    else:
        passes = pass_table7(res)
    data_date = str(prices.index[-1].date())
    for r in res["rows"]:
        if r["benchmark"] or "error" in r:
            continue
        b = r["cond"][next(iter(r["cond"]))]
        m = {k: v for k, v in b.items() if not k.startswith("_") and k not in ("windows7", "valid_drawdowns")}
        m["conditions"] = {k: {kk: v.get(kk) for kk in ("liq_cagr", "mdd", "mdd_usd", "score", "trades")} for k, v in r["cond"].items()}
        reg.add(Experiment(r["id"], r["hypothesis"], {"group": r["group"], "plan": PLAN_ISSUE, "static": r["static"]}, a.period, data_date,
                           sha, _clean(m), False))
    if not ids or "R7_G0" in ids:   # 관문도 시도 수에 넣는다(계획 #93: 82 + 10)
        reg.add(Experiment("R7_G0", "긴 과거 관문(보고)", {"group": "보고", "plan": PLAN_ISSUE}, a.period, data_date, sha,
                           _clean({"gate_M": gate["M"].get("pass"), "gate_X": gate["X"].get("pass"), "sso_ok": sso_ok}), False))
    conn.commit()
    strip(res)
    md = table7(res, a.period, PLAN_ISSUE, elig, passes, extra)
    meta = {"plan_issue": PLAN_ISSUE, "round": 7, "code_version": sha, "data_date": data_date, "period": a.period, "note": NOTE,
            "n_trials": n, "db_distinct_trials": db_trials, "sso_ok": sso_ok, "dividend_days": int(div.notna().sum().sum()) if not div.empty else 0}
    (out / f"forecast-{a.period}.md").write_text(md)
    (out / f"forecast-{a.period}.json").write_text(json.dumps({"meta": meta, **res, "eligibility": elig, "passes": passes, "extra": extra, "gate": gate},
                                                              ensure_ascii=False, default=str, indent=1))
    print(md)
    return 0 if any("error" not in r for r in res["rows"]) else 1


def _plain(v):
    """jsonb에 넣을 수 있게: NaN·무한대 → None, numpy 값 → 파이썬 값, 목록·사전 안까지."""
    if isinstance(v, dict):
        return {str(k): _plain(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_plain(x) for x in v]
    if isinstance(v, (bool, np.bool_)):
        return bool(v)
    if isinstance(v, (int, np.integer)):
        return int(v)
    if isinstance(v, (float, np.floating)):
        return float(v) if np.isfinite(v) else None
    return v if v is None or isinstance(v, str) else str(v)


def _round8(a, conn, prices, fx, mf, sha, out: Path) -> int:
    """8차(계획 #109): --ids가 있으면 그 실험들을 학습해 예측을 저장, 빈칸이면 집계(학습 없이 저장된 예측으로 관문·백테스트·자격). 주문 코드 없음."""
    import time as _time
    from . import features8 as F8
    from . import synthetic as SYN
    from . import walk8 as W8
    from .features import asof_series
    from .round8 import (BY_ID, N_TRIALS8, NOTE, ROUND8, Frame, ablate, aggregate, daily_frames, data_gate, p5_spec, strip, table8)
    from .rules7 import ASSETS8
    t0 = _time.time()
    prices = prices.loc[:W8.DATA_END]
    fx = fx.loc[:W8.DATA_END]
    idx = prices.index
    series = F8.G4_SERIES + ["DTB3", "IR3TIB01KRM156N"]
    raw = load_macro(conn, series)
    macro = {k: asof_series(raw[k], idx) for k in series if k in raw}
    codes = sorted(set(F8.POOL) | set(ASSETS8) | {"SHY", "SSO"})
    data = W8.Data.build(F8.load_ohlcv(conn, codes), macro, idx)
    gate0 = data_gate(data)
    print(f"0단계 자료 관문: {gate0}", flush=True)
    if not gate0["pass"] or not gate0["g3_ok"] or "SHY" not in data.close:
        print("멈춤: 자료 관문 미달 — ingest를 긴 기간(days 15200, sources tiingo,fred)으로 다시 돌린다")
        return 1
    us3m = macro["DTB3"]
    div = load_div_yield(conn)
    px = prices.copy()
    if "IR3TIB01KRM156N" in macro:
        px["KRWCASH"] = SYN.build(prices, fx, macro["IR3TIB01KRM156N"], us3m)["KRWCASH"]
    syn2 = SYN.leveraged2x(prices["SPY"], us3m)
    tr = SYN.same_day_slope(syn2, prices["SSO"].loc["2006-07-01":"2017-12-31"]) if "SSO" in prices and prices["SSO"].notna().any() else {"n": 0, "g": None}
    verdict = SYN.leverage_verdict(tr)
    sso_ok = verdict["status"] == "확인됨"
    if (verdict.get("deduct") or 0) > 0:
        syn2 = SYN.haircut(syn2.dropna(), verdict["deduct"]).reindex(idx)
    px["SSO"] = SYN.splice(syn2, prices["SSO"]).reindex(idx) if "SSO" in prices else syn2
    print(f"SSO 합성 2배 검산: {verdict}", flush=True)
    store = W8.DbStore(conn)
    version = W8.pred_version()
    data_date = str(data.index[-1].date())
    ids = [s.strip() for s in a.ids.split(",") if s.strip()]
    years, end = (W8.DEV_YEARS, "2017-12-31") if a.period == "dev" else (W8.VALID_YEARS, W8.DATA_END)
    log = lambda s: print(s, flush=True)  # noqa: E731
    reg = DbRegistry(conn)
    if ids:     # ---------- 학습(예측 저장)
        fr = Frame(data)
        done = []
        for spec in [s for s in ROUND8 if s.id in ids]:
            if spec.kind == "ens":
                continue
            assets = ("SPY",)
            if spec.kind == "slots":
                spec, assets = p5_spec(data, store, fr), ASSETS8
            done.append(W8.train_exp(spec, data, store, years, end, version=version, clock_start=t0, assets=assets, log=log))
        lines = [f"# 실험실 8차 학습 — {a.period} (설계 #{PLAN_ISSUE})", "", f"예측 코드 버전 {version} · 자료 끝 {data_date} · 0단계 {gate0}", "",
                 "| 실험 | 끝낸 (조합·블록) | 남은 것 | 시간 초과로 멈춤 | 줄인 설정 |", "|---|---|---|---|---|"]
        lines += [f"| {d['id']} | {d['blocks_done']} | {d['blocks_left']} | {'예' if d['stopped'] else '아니오'} | {d['note'] or '없음'} |" for d in done]
        if a.period == "dev" and "R8_V1" in ids:    # 첫 실행에서 구조 관문(BVX)을 본다 — 미달이면 V3~V7은 돌리지 않는다
            g1 = aggregate(data, store, px, fx, period="dev", div=div, sso_ok=sso_ok, only=set(ids), log=log)   # 고른 실험만 중간 표로
            lines += ["", f"**1단계 구조 관문(BVX)**: {'통과 — V3~V7 진행' if g1['gate1']['pass'] else '미달 — V3~V7은 돌리지 않는다'} {g1['gate1']}", "",
                      table8(strip(g1), "dev", PLAN_ISSUE, gate0, {"주의": "학습 실행의 중간 표(고른 실험만) — 판정은 집계 실행으로"})]
        md = "\n".join(lines) + "\n"
        (out / f"forecast-{a.period}.md").write_text(md)
        (out / f"train-{a.period}.json").write_text(json.dumps({"done": done, "gate0": gate0, "pred_version": version, "data_date": data_date},
                                                              ensure_ascii=False, default=str, indent=1))
        print(md)
        return 0 if all(d["blocks_left"] == 0 for d in done) else 0
    # ---------- 집계
    db_trials = reg.distinct_trials()
    n = max(db_trials, N_TRIALS8)
    res = aggregate(data, store, px, fx, period=a.period, div=div, sso_ok=sso_ok, n_trials=n, log=log)
    if res["mixed"]:
        print(f"멈춤: 예측 코드 버전·자료 날짜가 섞였다 {res['mixed']} — 그 실험을 다시 학습한 뒤 집계한다")
        return 1
    extra = {"SSO 합성 2배 검산": verdict, "0단계": gate0, "예측 코드 버전": version}
    if a.period == "dev":
        fr = Frame(data)
        ab = {}
        for r in res["rows"]:
            if not r["benchmark"] and r.get("gate2") and r.get("chosen") and BY_ID[r["id"]].combos and _time.time() - t0 < 100 * 60:
                last = r["chosen"].get(max(k for k in r["chosen"] if isinstance(k, int)))
                ab[r["id"]] = ablate(BY_ID[r["id"]], last, data, fr, log)
        extra["빼기 실험(예측 성적, 낮을수록 좋음 — P는 −샤프가 아닌 샤프)"] = ab or "관문을 넘은 실험 없음"
    for k, df in daily_frames(res).items():
        df.to_csv(out / f"daily-{a.period}-{k}.csv", index_label="date")
    for r in res["rows"]:
        if "error" in r or r["oracle"] or "bt" not in r:
            continue
        m = {k: v for k, v in r["bt"]["c1t1"].items() if not k.startswith("_")}
        m.update({"pred": r.get("pred"), "closed_at": r.get("closed_at"), "elig": r.get("elig"), "passes": r.get("passes"), "score": r.get("score"),
                  "tax0_cagr": r["bt"]["c1t0"]["liq_cagr"], "nocost_cagr": r["bt"]["c0t0"]["liq_cagr"], "cap1_cagr": (r["bt"].get("cap1") or {}).get("liq_cagr"),
                  "dsr_alpha": r.get("dsr_alpha")})
        reg.add(Experiment(r["id"] if not r["benchmark"] else f"R8_{r['id']}", r["hypothesis"],
                           _plain({"group": r["family"], "plan": PLAN_ISSUE, "combos": r.get("combos"), "chosen": r.get("chosen")}), a.period, data_date, sha,
                           _plain(m), False))
    conn.commit()
    strip(res)
    md = table8(res, a.period, PLAN_ISSUE, gate0, extra)
    meta = {"plan_issue": PLAN_ISSUE, "round": 8, "code_version": sha, "pred_version": version, "data_date": data_date, "period": a.period, "note": NOTE,
            "n_trials": n, "db_distinct_trials": db_trials, "sso_ok": sso_ok}
    (out / f"forecast-{a.period}.md").write_text(md)
    (out / f"forecast-{a.period}.json").write_text(json.dumps({"meta": meta, **res, "gate0": gate0, "extra": extra}, ensure_ascii=False, default=str, indent=1))
    print(md)
    return 0 if any("error" not in r for r in res["rows"]) else 1


def _round9(a, conn, prices, fx, mf, sha, out: Path) -> int:
    """9차(계획 #116, 8차 후속): --ids가 있으면 P 묶음을 학습해 예측을 저장(round = 9), 빈칸이면 집계(규칙 S·N은 학습이 없어 여기서 계산). 주문 코드 없음."""
    import time as _time
    from . import features8 as F8
    from . import synthetic as SYN
    from . import walk8 as W8
    from .features import asof_series
    from .round8 import NOTE, daily_frames, data_gate, strip
    from .round9 import N_TRIALS9, ROUND9, ROUND_NO, aggregate9, table9
    t0 = _time.time()
    prices, fx = prices.loc[:W8.DATA_END], fx.loc[:W8.DATA_END]
    idx = prices.index
    series = F8.G4_SERIES + ["DTB3", "IR3TIB01KRM156N"]
    raw = load_macro(conn, series)
    macro = {k: asof_series(raw[k], idx) for k in series if k in raw}
    data = W8.Data.build(F8.load_ohlcv(conn, sorted(set(F8.POOL) | {"SHY", "SSO"})), macro, idx)
    gate0 = data_gate(data)
    print(f"0단계 자료 관문: {gate0}", flush=True)
    if not gate0["pass"] or "SHY" not in data.close:
        print("멈춤: 자료 관문 미달 — ingest를 긴 기간(days 15200, sources tiingo,fred)으로 다시 돌린다")
        return 1
    us3m = macro["DTB3"]
    div = load_div_yield(conn)
    px = prices.copy()
    syn2 = SYN.leveraged2x(prices["SPY"], us3m)
    tr = SYN.same_day_slope(syn2, prices["SSO"].loc["2006-07-01":"2017-12-31"]) if "SSO" in prices and prices["SSO"].notna().any() else {"n": 0, "g": None}
    verdict = SYN.leverage_verdict(tr)
    sso_ok = verdict["status"] == "확인됨"
    if (verdict.get("deduct") or 0) > 0:
        syn2 = SYN.haircut(syn2.dropna(), verdict["deduct"]).reindex(idx)
    px["SSO"] = SYN.splice(syn2, prices["SSO"]).reindex(idx) if "SSO" in prices else syn2
    print(f"SSO 합성 2배 검산: {verdict}", flush=True)
    store = W8.DbStore(conn, ROUND_NO)
    version, data_date = W8.pred_version(), str(data.index[-1].date())
    ids = [s.strip() for s in a.ids.split(",") if s.strip()]
    years, end = (W8.DEV_YEARS, "2017-12-31") if a.period == "dev" else (W8.VALID_YEARS, W8.DATA_END)
    log = lambda s: print(s, flush=True)  # noqa: E731
    reg = DbRegistry(conn)
    if ids:     # ---------- 학습(예측 저장)
        done = [W8.train_exp(spec, data, store, years, end, version=version, clock_start=t0, log=log) for spec in ROUND9 if spec.id in ids]
        lines = [f"# 실험실 9차 학습 — {a.period} (설계 #{PLAN_ISSUE})", "", f"예측 코드 버전 {version} · 자료 끝 {data_date} · 0단계 {gate0}", "",
                 "| 실험 | 끝낸 (조합·블록) | 남은 것 | 시간 초과로 멈춤 | 줄인 설정 |", "|---|---|---|---|---|"]
        lines += [f"| {d['id']} | {d['blocks_done']} | {d['blocks_left']} | {'예' if d['stopped'] else '아니오'} | {d['note'] or '없음'} |" for d in done]
        md = "\n".join(lines) + "\n"
        (out / f"forecast-{a.period}.md").write_text(md)
        (out / f"train-{a.period}.json").write_text(json.dumps({"done": done, "gate0": gate0, "pred_version": version, "data_date": data_date},
                                                              ensure_ascii=False, default=str, indent=1))
        print(md)
        return 0
    # ---------- 집계
    db_trials = reg.distinct_trials()
    n = max(db_trials, N_TRIALS9)
    res = aggregate9(data, store, px, fx, period=a.period, div=div, sso_ok=sso_ok, n_trials=n, log=log)
    if res["mixed"]:
        print(f"멈춤: 예측 코드 버전·자료 날짜가 섞였다 {res['mixed']} — 그 실험을 다시 학습한 뒤 집계한다")
        return 1
    extra = {"SSO 합성 2배 검산": verdict, "0단계": gate0, "예측 코드 버전": version,
             "주의": "학습 풀 25개는 지금 살아 있는 ETF(약한 생존 편향, 매매는 SPY·SHY·SSO뿐) · 같은 평균 고정 혼합은 구간 전체 평균 노출을 쓴다(기준선에 유리한 쪽)"}
    for k, df in daily_frames(res).items():
        df.to_csv(out / f"daily-{a.period}-{k}.csv", index_label="date")
    for r in res["rows"]:
        if "error" in r or "bt" not in r:
            continue
        m = {k: v for k, v in r["bt"]["c1t1"].items() if not k.startswith("_")}
        m.update({"pred": r.get("pred"), "struct": r.get("struct"), "closed_at": r.get("closed_at"), "elig": r.get("elig"), "passes": r.get("passes"), "score": r.get("score"),
                  "tax0_cagr": r["bt"]["c1t0"]["liq_cagr"], "cap1_cagr": (r["bt"].get("cap1") or {}).get("liq_cagr"), "dsr_alpha": r.get("dsr_alpha")})
        reg.add(Experiment(r["id"] if not r["benchmark"] else f"R9_{r['id']}", r["hypothesis"],
                           _plain({"group": r["family"], "plan": PLAN_ISSUE, "combos": r.get("combos"), "chosen": r.get("chosen")}), a.period, data_date, sha, _plain(m), False))
    conn.commit()
    strip(res)
    md = table9(res, a.period, PLAN_ISSUE, gate0, extra)
    meta = {"plan_issue": PLAN_ISSUE, "round": 9, "code_version": sha, "pred_version": version, "data_date": data_date, "period": a.period, "note": NOTE,
            "n_trials": n, "db_distinct_trials": db_trials, "sso_ok": sso_ok, "elapsed_s": round(_time.time() - t0)}
    (out / f"forecast-{a.period}.md").write_text(md)
    (out / f"forecast-{a.period}.json").write_text(json.dumps({"meta": meta, **res, "gate0": gate0, "extra": extra}, ensure_ascii=False, default=str, indent=1))
    print(md)
    return 0 if any("error" not in r for r in res["rows"]) else 1


def _round_gc(a, prices, sha, out: Path) -> int:
    """설계 #247: GC_D1·GC_D2 진단 — 상태·날짜·횟수만. Registry에 시도로 기록하지 않는다."""
    from . import cross_diag as G
    r = G.report(prices.get("SPY"), prices.get("VFINX"))
    lines = G.conclude(r)
    meta = {"plan_issue": 247, "code_version": sha, "data_date": str(prices.index[-1].date()), "시도": "0(진단)"}
    md = ["# 골든크로스 진단(설계 #247) — 시도 0, 수익 계산 없음", "", "## GC_D1 200일선과 같은가", ""]
    for k, v in r["GC_D1"].items():
        md.append(f"- {k}: {v}")
    md += ["", "## GC_D2 큰 하락에서 피함 신호", ""] + [f"- {k}: {v}" for k, v in r["GC_D2"].items()]
    md += ["", "## 미리 적은 결론", ""] + [f"- {x}" for x in lines]
    text = "\n".join(md) + "\n"
    (out / f"forecast-{a.period}.md").write_text(text)
    (out / f"forecast-{a.period}.json").write_text(json.dumps({"meta": meta, **r, "conclusion": lines}, ensure_ascii=False, default=str, indent=1))
    print(text)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--period", choices=["dev", "valid"], default="dev")
    ap.add_argument("--ids", default="", help="쉼표로 고르기(빈칸=2차 11개 전부, 기준선은 늘 같이)")
    ap.add_argument("--out", default="lab-out")
    ap.add_argument("--round", type=int, choices=[1, 2, 3, 4, 5, 6, 7, 8, 9], default=9)
    a = ap.parse_args()
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL 없음 → 실행 안 함")
        return 0
    sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip() or "unknown"
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    if any(i.strip().startswith("GC_") for i in a.ids.split(",")):          # 골든크로스 진단(설계 #247): 시도 0, 수익 계산 없음
        with dbconn.connect(url) as conn:
            prices, _ = load_prices(conn)
        return _round_gc(a, prices, sha, out)
    with dbconn.connect(url) as conn:
        prices, fx = load_prices(conn)
        prices = prices.loc[:, [c for c in prices.columns if prices[c].notna().any()]]
        mf = macro_panel(load_macro(conn, MACRO_SERIES), prices.index)
        if a.round == 1:
            return _round1(a, conn, prices, fx, mf, sha)
        if a.round == 3:
            return _round3(a, conn, prices, fx, mf, sha, out)
        if a.round == 4:
            return _round4(a, conn, prices, fx, mf, sha, out)
        if a.round == 5:
            return _round5(a, conn, prices, fx, mf, sha, out)
        if a.round == 6:
            return _round6(a, conn, prices, fx, mf, sha, out)
        if a.round == 7:
            return _round7(a, conn, prices, fx, mf, sha, out)
        if a.round == 9:
            return _round9(a, conn, prices, fx, mf, sha, out)
        if a.round == 8:
            return _round8(a, conn, prices, fx, mf, sha, out)
        div = load_div_yield(conn)
        pick = {s.strip() for s in a.ids.split(",") if s.strip()}
        exps = [e for e in ROUND2 if not pick or e.id in pick]
        res = run_batch(prices, fx, exps, BENCHMARKS, mf, period=a.period, div_yield=div,
                        log=lambda s: print(s, flush=True))
        elig = eligibility(res["rows"]) if a.period == "dev" else None
        reg = DbRegistry(conn)
        data_date = str(prices.index[-1].date())
        for r in res["rows"]:
            if r["benchmark"] or "error" in r:
                continue
            m = dict(r["cond"][cond_key(BASE)], **{f"ic_{k}": v for k, v in (r.get("ic") or {}).items()})
            m["conditions"] = {k: {kk: v.get(kk) for kk in ("liq_cagr", "mdd", "score", "trades")} for k, v in r["cond"].items()}
            reg.add(Experiment(r["id"], r["hypothesis"], {"group": r["group"], "rebalance": r["rebalance"], "plan": 59},
                               a.period, data_date, sha, _clean(m), False))
        conn.commit()
    for k, df in res.pop("daily").items():
        df.to_csv(out / f"daily-{a.period}-{k}.csv", index_label="date")
    meta = {"plan_issue": 59, "code_version": sha, "data_date": data_date, "period": a.period,
            "conditions": [cond_key(c) for c in CONDITIONS], "base": cond_key(BASE),
            "feature_first_dates": first_dates(mf, CLEAN_MARKET),
            "price_first_dates": {t: (str(prices[t].first_valid_index().date()) if t in prices else None)
                                  for t in ["SPY", "SHY", "SSO", "XLRE", "XLC"]},
            "dividend_days": int(div.notna().sum().sum()) if not div.empty else 0}
    md = table(res, a.period, elig)
    (out / f"forecast-{a.period}.md").write_text(md)
    (out / f"forecast-{a.period}.json").write_text(json.dumps({"meta": meta, **res, "eligibility": elig}, ensure_ascii=False,
                                                              default=str, indent=1))
    print(md)
    return 0 if any("error" not in r for r in res["rows"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
