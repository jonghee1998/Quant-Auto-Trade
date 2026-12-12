"""14차 판정 #318 진단(시도 0, 잠금·장부 줄 없음, 새 판정 없음 — 보고만, 올리기 불가): lab-kr `ids=R14_DIAG`.

① F 장부 빈 값 버그를 고친 판(헤지 판 금리가 있는 달부터 통화를 연다 — 장부와 기준 U가 같은 통화 바구니)으로 F 다섯 칸을 다시 잰다.
② 판정 #318 ②의 DSR(칸마다 자기 길이, 분산은 가족 안 또는 1/T)로 잰 7칸의 DSR을 다시 적는다(같은 N 672).
⑥ E2 퀄리티: 시장·SMB·HML·RMW·CMA·MOM(FF5 + 모멘텀, HAC 12) 위 남는 이득 — 0 근처면 '알려진 팩터'로 닫는다.
"""
from __future__ import annotations

import json
import time

import numpy as np
import pandas as pd

from quant.lab import multitest as MT
from quant.lab import windows as W
from quant.lab.attribution import ols_hac

from . import round11 as R11
from . import round13 as R13
from . import round14 as R

F_CELLS = ("F0_H50", "F1_CARRY", "F2_PPP", "F3_CV", "F7_TRH")
MEASURED = F_CELLS + ("E2_QUAL", "C1_JAN")
N_TRIALS = 672
FF5 = "F-F_Research_Data_5_Factors_2x3"


FACTORS = ("Mkt-RF", "SMB", "HML", "RMW", "CMA", "MOM")


def ff5_alpha(raw: dict, nav: pd.Series, ref: pd.Series) -> dict:
    """FF5 + 모멘텀 위 남는 이득. 여섯 요인 중 하나라도 없으면 줄인 모형을 같은 이름으로 내지 않고 '잴 수 없음'을 돌려준다(Codex #319)."""
    from quant.ingest.french import wide
    if raw.get(FF5) is None or raw.get("F-F_Momentum_Factor") is None:
        return {"unavailable": "FF5 또는 모멘텀 자료 없음"}
    f5 = wide(raw[FF5], None, "M")
    f5.columns = [str(c).strip() for c in f5.columns]
    f5.index = pd.DatetimeIndex(f5.index).to_period("M")
    m = wide(raw["F-F_Momentum_Factor"], None, "M")
    m.index = pd.DatetimeIndex(m.index).to_period("M")
    if any(c not in f5.columns for c in FACTORS[:5]) or m.shape[1] == 0:
        return {"unavailable": "요인 열이 모자람"}
    X = f5[list(FACTORS[:5])].copy()
    X["MOM"] = m.iloc[:, 0]
    y = R13.monthly_ex(nav, ref)
    j = pd.concat([y.rename("y"), X], axis=1).dropna()
    if len(j) < 60:
        return {"unavailable": f"겹치는 달 {len(j)}개(60 미만)"}
    r = ols_hac(j["y"].to_numpy(), j.drop(columns="y").to_numpy(), lags=12)
    cols = list(j.drop(columns="y").columns)
    return {"alpha_ann": float(r["coef"][0] * 12), "t": float(r["t"][0]), "r2": float(r["r2"]), "months": int(len(j)),
            "factors": cols, "betas": {c: float(b) for c, b in zip(cols, r["coef"][1:])}}


def run(store, *, sha: str, out, log=print) -> int:
    t0 = time.time()
    raw, man = R.load_raw(store)
    from quant.ingest import french as F
    for k in (FF5, "F-F_Momentum_Factor"):                                # 14차 본 측정의 팩터 회귀는 모멘텀을 못 읽어 3팩터였다 → 여기선 둘 다 읽는다
        if raw.get(k) is None and store is not None:
            raw[k] = F.load(store, k)
    keep = R.q2(raw, R.q1(raw)["keep"])["keep"]
    d = R.build_f(raw, keep)
    us = R.us_frames(raw)
    cs = {c["id"]: c for c in R.cells()}
    plans, rows, ex, fam = {}, {}, {}, {}
    for cid in F_CELLS:
        plan, t0s = R.f_plan(d, cs[cid])
        plans[cid] = (plan, t0s)
        r, ev = R.score_f(d, plan, t0s)
        rows[cid] = {"win": r["win"], "chain_diff": r["chain_diff"], "ccy_open": r["ccy_open"], "ccy_scored": r["ccy_scored"],
                     "ccy_win_median": r["ccy_win_median"], "switches_per_ccy_year": r["switches_per_ccy_year"], "start": r["start"]}
        if cid != "F0_H50":
            rows[cid]["vs_f0"] = R13.chain_vs(ev["pooled"], R.eval_f(d, *plans["F0_H50"])["pooled"])
        ex[cid], fam[cid] = r["_ex_monthly"], "F"
    for cid in ("E2_QUAL", "C1_JAN"):
        r, nav, ref = R.score_e(us, raw, cs[cid])
        ex[cid], fam[cid] = r["_ex_monthly"], cs[cid]["family"]
        if cid == "E2_QUAL":
            rows[cid] = {"ff5_mom": ff5_alpha(raw, nav, ref)}
    dsr = MT.dsr_cells(ex, fam, N_TRIALS)
    js = R11.plain({"meta": {"sha": sha, "judgment": 318, "n_trials": N_TRIALS, "elapsed_s": round(time.time() - t0)}, "rows": rows, "dsr_new": dsr,
                    "bars": {k: round(MT.expected_max_sr(N_TRIALS, len(v.dropna()) / 12), 2) for k, v in ex.items()}})
    md = [f"# 14차 판정 #318 진단(시도 0, 보고만 — 올리기 불가) · 코드 {sha} · {js['meta']['elapsed_s']}초", "",
          "## ① F 장부 고친 판(헤지 금리가 있는 달부터 열기, 장부·기준 같은 바구니)", "",
          "| 칸 | 첫 달 | 열린/잰 통화 | 이긴 비율 | 사슬 차이 | 통화 승률 중앙값 | F0 대비 | 갈아타기/통화·년 |", "|---|---|---|---|---|---|---|---|"]
    for cid in F_CELLS:
        r = rows[cid]
        md.append(f"| {cid} | {r['start']} | {r['ccy_open']}/{r['ccy_scored']} | {R11.pct(r['win'], 0)} | {R11.pp(r['chain_diff'])} | {R11.pct(r['ccy_win_median'], 0)} | "
                  f"{R11.pp(r.get('vs_f0'))} | {r['switches_per_ccy_year']:.2f} |")
    md += ["", "## ② 판정 #318 ② 방식 DSR(N 672, 칸마다 자기 길이·가족 안 분산)", "", "| 칸 | 년수 | 우연 최고 샤프(표) | DSR |", "|---|---|---|---|"]
    for k in MEASURED:
        md.append(f"| {k} | {len(ex[k].dropna()) / 12:.0f} | {js['bars'][k]:.2f} | {dsr[k]:.2f} |")
    e2 = rows["E2_QUAL"]["ff5_mom"]
    if "unavailable" in e2:
        md += ["", f"## ⑥ E2 퀄리티 — FF5 + 모멘텀 위 남는 이득: **잴 수 없음**({e2['unavailable']}) — 닫는 규칙을 쓰지 않는다."]
    else:
        md += ["", f"## ⑥ E2 퀄리티 — FF5 + 모멘텀 위 남는 이득: 연 {e2['alpha_ann']:+.2%}(t {e2['t']:.1f}, R² {e2['r2']:.2f}, {e2['months']}달) · RMW 기울기 {e2['betas'].get('RMW', float('nan')):+.2f}",
               f"쓴 요인: {'·'.join(e2['factors'])} · 기울기: " + ", ".join(f"{k} {v:+.2f}" for k, v in e2["betas"].items()),
               "닫는 규칙(돌리기 전에 정함): |t| < 2면 '알려진 팩터(수익성)'로 닫는다."]
    md = "\n".join(md) + "\n"
    (out / "r14_diag.md").write_text(md)
    (out / "r14_diag.json").write_text(json.dumps(js, ensure_ascii=False, indent=1))
    if store is not None:
        store.put_json("lab/r14/diag318.json", js)
    print(md)
    return 0
