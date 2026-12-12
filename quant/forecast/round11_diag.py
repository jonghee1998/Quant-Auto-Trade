"""11차 판정 #287 1~4번(시도 0, 잠금 없음, 실험 장부에 줄을 더하지 않는다): B3_FCS 통과 칸이 '고르기'인지 '기울이기'인지.

lab-kr `mode=run ids=R11_DIAG`. 11차 본 측정(잠금 R11, 누적 641)과 같은 자료·같은 장부(round11.book)로 잰다.
1. 그냥 들고 있기 기준선(SMALL·VALUE·MOM·PROF·CONS 1/5, 해마다 6월 말 신호로 한 번 맞춤) 대비 사슬 차이, 그리고
   시장·SMB·HML·MOM·RMW·CMA 위 회귀(HAC)의 남는 이득(절편, 연). **연 1%p 아래면 그 칸은 닫는다**('기울이기').
2. 비용 손익분기(시장 대비 사슬 차이 = 0이 되는 편도 비용), 1975-05(미국 위탁 수수료 고정 끝) 전 비용 5·10배(보고).
   **L=1 칸은 손익분기 < 0.5%면 12차에서 뺀다.**
3. 체결 5일 지연(d+5 종가): **L=1 칸은 시장 대비 사슬 차이 ≤ 0이면 12차에서 뺀다**(늦은 가격으로 생긴 가짜 이득 거르기).
4. 누수 검사 강화(열마다 다른 수·음수 섞기, round11.perturb_after)로 15줄 다시 확인(보고 — 하나라도 다르면 멈춘다).
"""
from __future__ import annotations

import json
import time

import numpy as np
import pandas as pd

from quant.lab import windows as W
from quant.lab.attribution import ols_hac

from . import round11 as R

JUDGE = 287
CELLS = [{"id": "B3_FCS", "factors": 5, "L": 12, "k": 2}, {"id": "B3_FCS", "factors": 5, "L": 1, "k": 1},
         {"id": "B3_FCS", "factors": 5, "L": 1, "k": 2}]                   # 11차가 올린 세 칸(promote.json과 같은 순서는 아님 — L=12 먼저, 판정 5번)
LEGS = ["SMALL", "VALUE", "MOM", "PROF", "CONS"]
ALPHA_BAR = 0.01                    # 남는 이득(연) 1%p
BREAKEVEN_BAR = 0.005               # L=1 칸 손익분기 편도 0.5%
FIXED_END = pd.Timestamp("1975-05-01")
DELAY = 5
FACS = ["SMB", "HML", "MOM", "RMW", "CMA"]


def name(c: dict) -> str:
    return "B3_FCS|factors=5|L={L}|k={k}".format(**c)


def hold_decisions(d: R.Data, start: pd.Timestamp) -> dict:
    """해마다 6월 말(첫해는 start 직전 달 말) 신호 → 다섯 다리 1/5."""
    me = d.days[R.month_ends(d.days)]
    first = R.first_decision(d.days, start)
    out = {first: {a: 0.2 for a in LEGS}}
    for t in me[(me > first) & (me.month == 6)]:
        out[t] = {a: 0.2 for a in LEGS}
    return out


def chain_vs(nav: pd.Series, ref: pd.Series, start: pd.Timestamp) -> float:
    ref = ref.reindex(nav.index)
    ref = ref / ref.iloc[0]
    return R._vs_market(nav, ref, start)[0]


def month_ret(level: pd.Series) -> pd.Series:
    m = level.groupby([level.index.year, level.index.month]).last()
    r = m.pct_change().iloc[1:]
    r.index = pd.PeriodIndex([pd.Period(year=y, month=mo, freq="M") for y, mo in r.index])
    return r


def attribution(d: R.Data, nav: pd.Series) -> dict:
    """규칙 달 초과(rf 뺌) ~ 시장 초과 + SMB·HML·MOM·RMW·CMA(일 수익 곱으로 만든 달 수익), HAC 6개월."""
    rn = month_ret(nav)
    rf = R.monthly(d.rf)
    rf.index = rf.index.to_period("M")
    mk = R.monthly(d.mkt)
    mk.index = mk.index.to_period("M")
    F = R.monthly(d.fac[FACS])
    F.index = F.index.to_period("M")
    X = pd.concat([(mk - rf).rename("MKT"), F], axis=1).reindex(rn.index)
    y = (rn - rf.reindex(rn.index)).to_numpy()
    r = ols_hac(y, X.to_numpy(), lags=6)
    return {"남는 이득(연)": float(r["coef"][0] * 12), "t(HAC)": float(r["t"][0]), "R2": r["r2"], "잔차 변동성(연)": r["resid_sd"] * np.sqrt(12),
            "남는 이득/잔차 변동성": float(r["coef"][0] * 12 / (r["resid_sd"] * np.sqrt(12))) if r["resid_sd"] > 0 else None,
            "기울기": {k: float(v) for k, v in zip(["MKT"] + FACS, r["coef"][1:])}, "달": r["n"]}


def breakeven(R_: pd.DataFrame, d: R.Data, dec: dict, start: pd.Timestamp, fee: float, bench: pd.Series) -> float | None:
    """시장 대비 사슬 차이 = 0이 되는 편도 비용(0~5%에서 이분법). 5%에서도 양수면 None(5% 넘음)."""
    def f(c):
        return chain_vs(R.book(R_, d.rf, dec, start, c, fee)[0], bench, start)
    lo, hi = 0.0, 0.05
    if f(hi) > 0:
        return None
    if f(lo) <= 0:
        return 0.0
    for _ in range(18):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if f(mid) > 0 else (lo, mid)
    return (lo + hi) / 2


def delayed(dec: dict, days: pd.DatetimeIndex, k: int) -> dict:
    """신호 날을 k−1 거래일 뒤로 → round11.book이 그다음 날(d+k) 종가에 체결."""
    out = {}
    for t, w in dec.items():
        i = days.searchsorted(t) + (k - 1)
        if i < len(days) - 1:
            out[days[i]] = w
    return out


def diagnose(d: R.Data) -> dict:
    rows = {}
    for c in CELLS:
        n = name(c)
        dec = R.decisions(d, c, {})
        start = d.days[d.days.searchsorted(min(dec)) + 1]
        U = R.universe_frame(d, c)
        fee = R.fee_of(c)
        nav, info = R.book(U, d.rf, dec, start, R.COST, fee)
        mkt = (1 + d.mkt.loc[start:]).cumprod()
        hold = R.book(U, d.rf, hold_decisions(d, start), start, R.COST, fee)[0]
        att = attribution(d, nav)
        be = breakeven(U, d, dec, start, fee, mkt)
        fixed = {m: chain_vs(R.book(U, d.rf, dec, start, pd.Series(np.where(d.days < FIXED_END, R.COST * m, R.COST), index=d.days), fee)[0], mkt, start)
                 for m in (5, 10)}
        late = chain_vs(R.book(U, d.rf, delayed(dec, d.days, DELAY), start, R.COST, fee)[0], mkt, start)
        short = c["L"] == 1
        why = []
        if att["남는 이득(연)"] < ALPHA_BAR:
            why.append(f"남는 이득 {att['남는 이득(연)']:+.2%} < 1%p(기울이기)")
        if short and be is not None and be < BREAKEVEN_BAR:
            why.append(f"손익분기 {be:.2%} < 0.5%")
        if short and late <= 0:
            why.append("5일 늦게 사면 시장보다 못함")
        rows[n] = {"시작": str(start.date()), "시장 대비 사슬": chain_vs(nav, mkt, start), "들고 있기 대비 사슬": chain_vs(nav, hold, start),
                   "들고 있기의 시장 대비 사슬": chain_vs(hold, mkt, start), "회전/년": info["turnover_per_year"], "회귀": att,
                   "손익분기 편도": be, "1975-05 전 비용 5배": fixed[5], "1975-05 전 비용 10배": fixed[10], f"{DELAY}일 늦게 사기": late,
                   "12차로": not why, "이유": why}
    return rows


def leak_again(d: R.Data) -> dict:
    lt = R.leak_test(d)
    la = R.leak_test_all(d)
    every = all(v["same"] == 1.0 and v.get("빈 결정", 0) == 0 for v in la["줄별"].values())
    return {"pass": lt["same"] == 1.0 and every, "A1·B2(30날)": lt, "모든 줄": la}


def table(meta: dict, rows: dict, leak: dict) -> str:
    md = [f"# 11차 판정 #{JUDGE} 1~4번 진단(시도 0, 잠금 없음) — B3_FCS가 '고르기'인가", "",
          f"코드 {meta['code_version']} · 자료 판 {meta['vintage']} · 비용 편도 {R.COST:.2%} · 걸린 시간 {meta.get('elapsed_s')}초", "",
          f"## 4. 누수 검사 강화(열마다 다른 수·음수): {'통과' if leak['pass'] else '미달 — 멈춤'}", "",
          f"- A1·B2 30날: {json.dumps(leak['A1·B2(30날)'], ensure_ascii=False)}",
          f"- 15줄: {json.dumps({k: v['same'] for k, v in leak['모든 줄']['줄별'].items()}, ensure_ascii=False)} · 힘(빠른 규칙 모아서) {leak['모든 줄']['힘(빠른 규칙 모아서)']}", ""]
    if not leak["pass"]:
        return "\n".join(md) + "\n"
    md += ["## 1~3. 칸별", "", "| 칸 | 시장 대비 | 들고 있기 대비 | 들고 있기의 시장 대비 | 남는 이득(연) | t(HAC) | R² | 손익분기 편도 | 1975 전 비용 5배 | 10배 | 5일 늦게 | 12차로 |",
           "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for n, r in rows.items():
        a = r["회귀"]
        be = "5% 넘음" if r["손익분기 편도"] is None else f"{r['손익분기 편도']:.2%}"
        md.append(f"| {n} | {R.pp(r['시장 대비 사슬'])} | {R.pp(r['들고 있기 대비 사슬'])} | {R.pp(r['들고 있기의 시장 대비 사슬'])} | {a['남는 이득(연)']:+.2%} | "
                  f"{a['t(HAC)']:.1f} | {a['R2']:.2f} | {be} | {R.pp(r['1975-05 전 비용 5배'])} | {R.pp(r['1975-05 전 비용 10배'])} | "
                  f"{R.pp(r[f'{DELAY}일 늦게 사기'])} | {'○' if r['12차로'] else '× ' + '; '.join(r['이유'])} |")
    md += ["", "회귀 기울기(시장·SMB·HML·MOM·RMW·CMA): " + "; ".join(f"{n.split('|', 2)[2]}: " + ", ".join(f"{k} {v:+.2f}" for k, v in r["회귀"]["기울기"].items())
                                                       for n, r in rows.items()),
           "", "## 12차 확인으로 올리는 칸", ""] + ([f"- {n}" for n, r in rows.items() if r["12차로"]] or ["- 없음 — B3_FCS를 닫는다"])
    return "\n".join(md) + "\n"


def run(store, *, sha: str, out, log=print) -> int:
    t0 = time.time()
    raw, man = R.load_raw(store)
    d = R.build(raw)
    meta = {"judge": JUDGE, "code_version": sha, "vintage": sorted({man.get(f, {}).get("vintage") for f in R.FILES} - {None})}
    leak = leak_again(d)
    log("누수 검사 강화: " + ("통과" if leak["pass"] else "미달"))
    rows = diagnose(d) if leak["pass"] else {}
    meta["elapsed_s"] = round(time.time() - t0)
    md = table(meta, rows, leak)
    (out / "r11_diag.md").write_text(md)
    (out / "r11_diag.json").write_text(json.dumps(R.plain({"meta": meta, "leak": leak, "rows": rows}), ensure_ascii=False, indent=1, default=str))
    if store is not None and rows:
        store.put_json("lab/r11/diag287.json", R.plain({"meta": meta, "rows": rows}))
    print(md)
    return 0 if leak["pass"] else 1
