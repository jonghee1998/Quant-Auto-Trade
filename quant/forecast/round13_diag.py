"""13차 판정 #311 진단(시도 0, 잠금·장부 줄 없음, 새 판정 없음 — 보고만): lab-kr `ids=R13_DIAG`.

③ 나라 갈아타기 = 달러 방향 베팅인가: 잰 쌍 5칸(A3·A4·B1·B2·C2)의 모은 장부 달 초과수익(− U)을 같은 달 '외국 통화 대 달러' 변화에
   회귀(절편 + 기울기, Newey-West 12). 외국 통화 변화 = 켄 프렌치 묶음의 달러 수익과 현지 통화 수익 차이((1 + 달러) ÷ (1 + 현지) − 1),
   그 달 자료가 있는 17개국 같은 비중. 닫는 규칙(돌리기 전에 정함, LAB_RESULTS 13차 PM 처리): R² 중앙값 ≥ 0.30이거나
   달러를 뺀 남는 이득(절편 × 12)이 다섯 칸 모두 ≤ 0이면 A·B·C 나라 가족을 영구히 닫는다.
④ 발견 끝 민감도(D칸만, 보고만): 장부 끝을 1998-12·1999-12(원래)·2000-12로. 2000-12 판은 확인 구간 1년을 들여다보는 것이라
   보고만이고, D칸은 이미 닫혔다(판정 #311).
"""
from __future__ import annotations

import json
import time

import numpy as np
import pandas as pd

from quant.lab.attribution import ols_hac

from . import round11 as R11
from . import round13 as R

CELLS = ("A3_RVAL", "A4_VM", "B1_TILT_M", "B2_TILT_VM", "C2_HGB")
R2_BAR = 0.30
ENDS = ("1998-12-31", "1999-12-31", "2000-12-31")


def local_monthly(long: pd.DataFrame, end: pd.Period | None = R.DISC_LAST) -> pd.DataFrame:
    """나라 묶음의 현지 통화 'Not Reqd' Mkt(달 × iso)."""
    d = long[(long["freq"] == "M") & (long["series"] == "Mkt")]
    secs = [s for s in dict.fromkeys(d["section"]) if "not reqd" in s.lower() and "local" in s.lower()]
    if not secs:
        raise ValueError("현지 통화 표 없음")
    w = d[d["section"] == secs[0]].pivot_table(index="date", columns="iso", values="value", aggfunc="last").sort_index()
    w.index = R._per(w.index)
    return w.loc[:end] if end is not None else w


def fx_index(raw: dict, months: pd.PeriodIndex) -> pd.Series:
    """그 달 외국 통화(17개국 같은 비중)가 달러 대비 오른 비율. + = 달러 약세."""
    usd = R.country_monthly(raw["ctry"]).reindex(index=months, columns=list(R.PAIRS))
    loc = local_monthly(raw["ctry"]).reindex(index=months, columns=list(R.PAIRS))
    fx = (1 + usd) / (1 + loc) - 1
    return fx.mean(axis=1, skipna=True)


def dollar_regression(d: R.Data, raw: dict, plans: dict) -> dict:
    out = {}
    fx = fx_index(raw, d.rH.index)
    for n in CELLS:
        plan, t0s = plans[n]
        ev = R.eval_pairs(d, plan, t0s)
        a = ev["pooled"].pct_change().iloc[1:]
        u = ev["u"].pct_change().iloc[1:]
        y = pd.Series((a - u).to_numpy(), index=a.index.to_period("M"))
        j = pd.concat([y, fx.reindex(y.index)], axis=1, keys=["y", "x"]).dropna()
        r = ols_hac(j["y"].to_numpy(), j[["x"]].to_numpy(), lags=12)
        out[n] = {"months": int(len(j)), "r2": float(r["r2"]), "beta": float(r["coef"][1]), "beta_t": float(r["t"][1]),
                  "alpha_ann": float(r["coef"][0] * 12), "alpha_t": float(r["t"][0]), "excess_ann": float(j["y"].mean() * 12)}
    r2s = [v["r2"] for v in out.values()]
    close = bool(np.median(r2s) >= R2_BAR or all(v["alpha_ann"] <= 0 for v in out.values()))
    return {"cells": out, "r2_median": float(np.median(r2s)), "close_family": close}


def end_sensitivity(raw: dict) -> dict:
    out = {}
    for e in ENDS:
        fr = R.d_frames(raw, end=pd.Timestamp(e))
        for cid in ("D1_HDIV", "D2_TECH", "D3_LGRW"):
            nav, ref = R.d_book(fr, cid)
            wr, wb = R.windows_pair(nav, ref)
            from quant.lab import windows as W
            out.setdefault(cid, {})[e[:7]] = {"chain_diff": W.chain_mean(wr) - W.chain_mean(wb), "win": W.win_rate(wr, wb)}
    return out


def table(meta: dict, dr: dict, es: dict) -> str:
    md = [f"# 13차 판정 #311 진단(시도 0, 보고만) · 코드 {meta['sha']} · {meta['elapsed_s']}초", "",
          "## ③ 나라 갈아타기 = 달러 방향 베팅인가 — 모은 장부 달 초과수익(− U) ~ 외국 통화 대 달러 변화(HAC 12)", "",
          "| 칸 | 달 | R² | 기울기(t) | 달러 뺀 남는 이득(연, t) | 그냥 초과(연) |", "|---|---|---|---|---|---|"]
    for n, v in dr["cells"].items():
        md.append(f"| {n} | {v['months']} | {v['r2']:.2f} | {v['beta']:+.2f}({v['beta_t']:.1f}) | {v['alpha_ann']:+.2%}({v['alpha_t']:.1f}) | {v['excess_ann']:+.2%} |")
    md += ["", f"R² 중앙값 {dr['r2_median']:.2f} (닫는 규칙: ≥ {R2_BAR:.2f}이거나 남는 이득이 모두 ≤ 0) → "
               + ("**A·B·C 나라 가족 영구히 닫음**" if dr["close_family"] else "닫지 않음 — 'C2를 국제 1990~ 자료로 한 번'만 검토"), "",
           "## ④ 발견 끝 민감도(D칸, 보고만 — 2000-12 판은 확인 구간 1년을 들여다봄, D칸은 이미 닫힘)", "",
           "| 칸 | " + " | ".join(f"끝 {e[:7]}" for e in ENDS) + " |", "|---|" + "---|" * len(ENDS)]
    for cid, v in es.items():
        md.append(f"| {cid} | " + " | ".join(f"{R11.pp(v[e[:7]]['chain_diff'])} · {R11.pct(v[e[:7]]['win'], 0)}" for e in ENDS) + " |")
    return "\n".join(md) + "\n"


def run(store, *, sha: str, out, log=print) -> int:
    t0 = time.time()
    raw, man = R.load_raw(store)
    d = R.build(raw)
    _, plans, _ = R.prechecks(d, raw, [c for c in R.cells() if c["id"] in CELLS])
    dr = dollar_regression(d, raw, plans)
    log(f"달러 회귀 끝 ({time.time() - t0:.0f}초)")
    es = end_sensitivity(raw)
    meta = {"sha": sha, "elapsed_s": round(time.time() - t0), "plan": R.PLAN_ISSUE, "judgment": 311}
    md = table(meta, dr, es)
    js = R11.plain({"meta": meta, "dollar": dr, "end_sensitivity": es})
    (out / "r13_diag.md").write_text(md)
    (out / "r13_diag.json").write_text(json.dumps(js, ensure_ascii=False, indent=1))
    if store is not None:
        store.put_json("lab/r13/diag311.json", js)
    print(md)
    return 0
