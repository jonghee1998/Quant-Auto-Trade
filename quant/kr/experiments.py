"""한국 종목 순위 실험 1차(Fable 설계 #123): 실험 15개, 기준선, 단계 0~3, 자격·올리기·통과를 코드가 판정한다. 주문 코드 없음.

구간(신호일 기준): 개발 2021-01 ~ 2024-06, 검증 2024-07 ~ 2025-06, 봉인 2025-07 이후(열지 않는다).
개발 실행은 2024-08 첫 거래일 뒤, 검증 실행은 2025-08 첫 거래일 뒤 시세를 읽지 않는다.
"""
from __future__ import annotations

import time

import numpy as np
import pandas as pd

from . import lab as L
from . import panel as P

PLAN_ISSUE: int | None = 314
PREV_TRIALS, ROUND_TRIALS = 205, 27              # 실험 15 + 빼기 실험 12
N_TRIALS = PREV_TRIALS + ROUND_TRIALS            # 232
UNIV = {"min_mcap": 1e11, "min_value": 5e8}      # 시가총액 1000억 · 20일 평균 거래대금 5억
LARGE = {"min_mcap": 5e11, "min_value": 3e9}     # 대형만: 5000억 · 30억
TOP, KEEP, GONE = 30, 60, 0.5
START = "2021-01-01"
PERIODS = {"dev": ("2021-01-01", "2024-06-30", "2024-08"), "valid": ("2024-07-01", "2025-06-30", "2025-08")}
NOTE = "국내 주식 양도세 0(대주주 제외)·거래세 0.20%·배당(수익에서 빠져 있음)·30종목을 한 날 종가 근처로 체결할 수 있는지는 사람 확인 필요"

FAM = {
    "R1": {"p_r12_1": 1}, "R2": {"p_r1m": -1}, "R3": {"p_vol3m": -1, "p_ivol": -1, "p_maxret1m": -1},
    "R4": {"f_ep": 1, "f_bp": 1, "f_op_p": 1, "f_sp": 1}, "R5": {"f_roe": 1, "f_roa": 1, "f_margin": 1, "f_g_asset": -1},
    "R6": {"f_sue": 1, "f_g_op": 1, "f_g_rev": 1},
}
R7 = {f"s_{c}": s for k in ("R4", "R5", "R6") for c, s in FAM[k].items()}
PFS = ("P", "F", "S")
BOOST = {"depth": 3, "lr": 0.05, "trees": 200}
EXPS: list[dict] = [
    {"id": "K1_R1", "g": "R", "name": "모멘텀(12-1개월)", "kind": "rule", "spec": FAM["R1"], "needs": "P"},
    {"id": "K1_R2", "g": "R", "name": "단기 되돌림(1개월)", "kind": "rule", "spec": FAM["R2"], "needs": "P"},
    {"id": "K1_R3", "g": "R", "name": "저변동성", "kind": "rule", "spec": FAM["R3"], "needs": "P"},
    {"id": "K1_R4", "g": "R", "name": "가치", "kind": "rule", "spec": FAM["R4"], "needs": "F"},
    {"id": "K1_R5", "g": "R", "name": "수익성", "kind": "rule", "spec": FAM["R5"], "needs": "F"},
    {"id": "K1_R6", "g": "R", "name": "실적 개선", "kind": "rule", "spec": FAM["R6"], "needs": "F"},
    {"id": "K1_R7", "g": "R", "name": "업종 안 가치·수익성·실적", "kind": "rule", "spec": R7, "needs": "FS"},
    {"id": "K1_R8", "g": "R", "name": "복합 규칙(여섯 가족 평균)", "kind": "family", "families": list(FAM.values()), "needs": "F"},
    {"id": "K1_L1", "g": "L", "name": "릿지(가격만)", "kind": "ridge", "groups": ("P",), "cfg": {"alpha": 10.0}, "needs": "P"},
    {"id": "K1_L2", "g": "L", "name": "릿지(가격+재무+업종 상대)", "kind": "ridge", "groups": PFS, "cfg": {"alpha": 10.0}, "needs": "FS"},
    {"id": "K1_B1", "g": "B", "name": "부스팅(가격+재무+업종 상대)", "kind": "boost", "groups": PFS, "cfg": BOOST, "needs": "FS"},
    {"id": "K1_B2", "g": "B", "name": "부스팅(+업종 이름·거시)", "kind": "boost", "groups": PFS + ("M",), "sector": True, "cfg": BOOST, "needs": "FSM"},
    {"id": "K1_X1", "g": "L", "name": "릿지(+종목별 거시 민감도)", "kind": "ridge", "groups": PFS + ("X",), "cfg": {"alpha": 10.0}, "needs": "FSX"},
    {"id": "K1_N1", "g": "B", "name": "MLP(가격+재무+업종 상대)", "kind": "mlp", "groups": PFS, "cfg": {"widths": (32, 16), "dropout": 0.1, "epochs": 12}, "needs": "FS"},
    {"id": "K1_H3", "g": "L", "name": "릿지(3개월 라벨, 1/3씩 교체)", "kind": "ridge", "groups": PFS, "cfg": {"alpha": 10.0}, "horizon": 3, "third": True, "needs": "FS"},
]
BY_ID = {e["id"]: e for e in EXPS}
ABLATE = {"K1_L2": [("P",), ("F",), ("S",)], "K1_B1": [("P",), ("F",), ("S",)], "K1_N1": [("P",), ("F",), ("S",)],
          "K1_B2": [("M", "sector"), ("sector",)], "K1_X1": [("X",)]}      # 12개: 묶음을 하나씩 뺀다(B2는 거시+업종 이름, 업종 이름만)
SIMPLER = {"L": "K1_R8", "B": "K1_L2"}           # 단순한 쪽 우선: 이것보다 초과수익 t가 높아야 올린다


def cut_date(dates: pd.DatetimeIndex, ym: str) -> pd.Timestamp:
    d = dates[(dates.year == int(ym[:4])) & (dates.month == int(ym[5:]))]
    if not len(d):
        raise SystemExit(f"{ym} 시세가 없다 — 그 구간은 아직 돌릴 수 없다")
    return d[0]


def data_gate(ds: L.Dataset, months: list) -> dict:
    """0단계: 신호일마다 후보 중 최근 4분기 영업이익 있는 종목 80% 이상 · 업종 코드 있는 종목 90% 이상. 못 넘는 달이 20%를 넘으면 가격 실험만."""
    bad = [t for t in months if ds.meta[t]["ttm_share"] < 0.8 or ds.meta[t]["sector_share"] < 0.9]
    return {"pass": len(bad) <= 0.2 * max(len(months), 1), "months": len(months), "bad_months": len(bad),
            "ttm_min": min((ds.meta[t]["ttm_share"] for t in months), default=None), "ttm_median": float(np.median([ds.meta[t]["ttm_share"] for t in months])) if months else None,
            "sector_min": min((ds.meta[t]["sector_share"] for t in months), default=None)}


def evaluate(e: dict, scores: dict, ds: L.Dataset, mks: dict, base: dict, months: list, n_trials: int) -> dict:
    """한 실험의 모든 숫자(구간 months). mks: gone_loss별 Market, base: 기준선 달 수익(eq·eq2·cap·sp·eq100·rnd)."""
    mk = mks[GONE]
    third = bool(e.get("third"))
    sub = {t: scores[t] for t in scores}
    ic = L.ic_table({t: sub[t] for t in months if t in sub}, mk, labels=ds.y3 if e.get("horizon", 1) == 3 else None)
    out = {"months": int(len(ic))}
    if len(ic) < 6:
        return {**out, "error": "점수가 나온 달이 6달 미만"}
    nw = 2 if e.get("horizon", 1) == 3 else 0
    out.update({"ic": float(ic["ic"].mean()), "ic_t": L.tstat(ic["ic"], nw), "ic_pos": float((ic["ic"] > 0).mean()),
                "top_all": float(ic["top_all"].mean()), "spread": float(ic["spread"].mean()), "first": str(ic.index[0].date())})
    seed_cols = [c for c in next(iter(sub.values())).columns if c.startswith("s") and c != "score"]
    if len(seed_cols) > 1:
        seed_ic = [float(L.ic_table({t: sub[t] for t in months if t in sub}, mk, col=c, labels=ds.y3 if nw else None)["ic"].mean()) for c in seed_cols]
        out["seed_ic"], out["seeds_same"] = seed_ic, int(sum(np.sign(x) == np.sign(out["ic"]) for x in seed_ic))
    use = [t for t in months if t in sub and t in mk.R.index]

    def run(mk_=mk, **kw):
        return L.basket(sub, mk_, top=kw.pop("top", TOP), keep=kw.pop("keep", KEEP), third=third, **kw).reindex(use)

    b1, b2 = run(), run(cost_mult=2.0)
    eq, eq2, cap = base["eq"].reindex(use), base["eq2"].reindex(use), base["cap"].reindex(use)
    ex = b1["net"] - eq
    out["basket"] = {**L.stats(b1["net"]), "gross_cagr": L.stats(b1["gross"])["cagr"], "turn": float(b1["turn"].mean()),
                     "fail_buy": int(b1["fail_buy"].sum()), "stuck": int(b1["stuck"].sum())}
    out["eq"], out["cap"] = L.stats(eq), L.stats(cap)
    out["excess"] = {"mean": float(ex.mean()), "t": L.tstat(ex), "win": float((ex > 0).mean()), "mean_2x": float((b2["net"] - eq2).mean()),
                     "gross_mean": float((b1["gross"] - eq).mean())}
    out["alpha"] = L.alpha_vs(b1["net"], eq, cap)
    rnd = base["rnd"].get(tuple(use[:1]) + (len(use),))
    out["rnd95"] = float(np.quantile(rnd, 0.95)) if rnd is not None else None
    out["above_rnd95"] = bool(rnd is not None and float(b1["net"].mean()) > out["rnd95"])
    h = len(ex) // 2
    out["halves"] = [float(ex.iloc[:h].mean()), float(ex.iloc[h:].mean())]
    out["drop_best3"] = float(ex.sort_values().iloc[:-3].mean()) if len(ex) > 6 else None
    out["lag1"] = float((run(lag=1)["net"] - eq).mean())
    out["gone100"] = float((run(mks[1.0])["net"] - base["eq100"].reindex(use)).mean())
    out["gone0"] = float((run(mks[0.0])["net"] - base["eq0"].reindex(use)).mean())
    out["neighbors"] = {"top20": float((run(top=20, keep=40)["net"] - eq).mean()), "top50": float((run(top=50, keep=100)["net"] - eq).mean()),
                        "large": float((run(allowed=base["large"])["net"] - eq).mean())}
    if base.get("sp") is not None:
        sp = base["sp"].reindex(use)
        out["sp"] = L.stats(sp)
        out["vs_sp"] = {"cagr_gap": (out["basket"]["cagr"] - out["sp"]["cagr"]) if out["sp"]["cagr"] is not None else None,
                        "mdd_gap": (out["basket"]["mdd"] - out["sp"]["mdd"]) if out["sp"]["mdd"] is not None else None}
    out["deciles"] = L.decile_profile({t: sub[t] for t in use}, mk)                      # 보고용(고르는 데 쓰지 않는다)
    out["by_year"] = {int(y): float(v) for y, v in ex.groupby(ex.index.year).mean().items()}
    out["_ex"], out["_net"] = ex, b1["net"]
    return out


def judge_dev(e: dict, m: dict, gate_ok: bool) -> dict:
    """1단계(예측력)·2단계(비용)·자격 7가지·실패 원인."""
    if "error" in m:
        return {"stage": "오류", "eligible": False, "fails": [], "why": [m["error"]]}
    model = e["kind"] not in ("rule", "family")
    s1 = bool(m["ic"] > 0 and m["ic_t"] >= 2.0 and m["top_all"] > 0 and (not model or m.get("seeds_same", 5) >= 4 or e["kind"] == "ridge"))
    s2 = bool(m["excess"]["mean"] > 0 and m["excess"]["mean_2x"] > 0)
    b, q = m["basket"], m["eq"]
    el = {"1": bool(b["cagr"] is not None and q["cagr"] is not None and b["cagr"] - q["cagr"] >= 0.03), "2": bool(m["excess"]["t"] >= 2.0),
          "3": bool(b["mdd"] - q["mdd"] >= -0.03), "4": bool((m["alpha"].get("alpha") or -1) > 0 and (m["alpha"].get("t") or 0) >= 1.5 and m["above_rnd95"]),
          "5": bool(min(m["halves"]) > 0 and (m["drop_best3"] or -1) > 0), "6": bool(m["lag1"] > 0 and m["gone100"] > 0),
          "7": bool(sum(v > 0 for v in m["neighbors"].values()) >= 2)}
    why = []
    if not (m["ic"] > 0 and m["ic_t"] >= 2.0):
        why.append("① 예측력 없음(IC t < 2)")
    elif m["top_all"] <= 0 < m["spread"]:
        why.append("② 하위만 맞힘(공매도가 없어 쓸 수 없음)")
    if m["excess"]["gross_mean"] > 0 >= m["excess"]["mean"]:
        why.append(f"③ 비용에 먹힘(회전율 월 {m['basket']['turn']:.0%})")
    if m["excess"]["mean"] > 0 and not ((m["alpha"].get("alpha") or -1) > 0 and (m["alpha"].get("t") or 0) >= 1.5):
        why.append("④ 시장·소형주 쏠림을 빼면 남는 게 약함")
    if m["excess"]["mean"] > 0 and not el["5"]:
        why.append("⑤ 특정 구간에만")
    if m["basket"]["fail_buy"] + m["basket"]["stuck"] > 0.05 * TOP * m["months"]:
        why.append("⑥ 못 사고 못 파는 종목이 많음")
    stage = "0단계(자료)" if not gate_ok and "P" != e["needs"] else "1단계(예측력)" if not s1 else "2단계(비용)" if not s2 else None
    eligible = stage is None and all(el.values())
    return {"s1": s1, "s2": s2, "elig": el, "fails": [k for k, v in el.items() if not v], "stage": stage or ("자격 충족" if eligible else "3단계(자격)"),
            "eligible": eligible, "why": why}


def promote(rows: list[dict]) -> dict:
    """묶음(규칙 R / 선형 L / 비선형 B)마다 초과수익 t가 가장 높은 자격 통과 1개. 모델은 더 단순한 것(공통 창)보다 t가 높아야 한다."""
    by = {r["id"]: r for r in rows}
    out = {}
    for g in ("R", "L", "B"):
        c = [r for r in rows if r["g"] == g and r.get("eligible")]
        if g in SIMPLER:
            ref = by.get(SIMPLER[g])
            ref_t = (ref or {}).get("common", {}).get("t")
            c = [r for r in c if ref_t is None or (r.get("common", {}).get("t") or -9) > ref_t]
        out[g] = max(c, key=lambda r: r["m"]["excess"]["t"])["id"] if c else None
    return out


def judge_valid(m: dict, both: dict, n_trials: int, var: float) -> dict:
    """검증 통과 4가지와 이름 붙이기."""
    if "error" in m:
        return {"pass": False, "name": "오류"}
    p = {"1": bool(m["ic"] > 0 and m["ic_pos"] * m["months"] >= 7), "2": bool(m["excess"]["mean"] > 0 and m["excess"]["mean_2x"] > 0),
         "3": bool(m["basket"]["mdd"] - m["eq"]["mdd"] >= -0.03), "4": bool("error" not in both and both["excess"]["t"] >= 2.5)}
    ok = all(p.values())
    name = "탈락"
    if ok:
        dsr = L.dsr_monthly(both["_ex"], n_trials, var)
        beats_sp = bool(both.get("vs_sp") and (both["vs_sp"]["cagr_gap"] or -1) >= 0 and (both["vs_sp"]["mdd_gap"] or -1) >= -0.05)
        name = "모의투자 후보" if dsr >= 0.95 and beats_sp else "장부 후보" if beats_sp else "장부 후보(한국 몫 안의 기능 — S&P에는 짐)"
        p["dsr"], p["beats_sp"] = dsr, beats_sp
    return {"pass": ok, "rules": p, "name": name}


def run_round(px: pd.DataFrame, fund: pd.DataFrame, corp: pd.DataFrame, conn, *, period: str, ids: set[str], sha: str, log=print) -> dict:
    import warnings

    from .run import bench_sp500_krw, macro_frames
    warnings.filterwarnings("ignore", category=RuntimeWarning)       # 빈 칸 평균 등 — 결과에는 영향 없음(결측은 0·중앙값으로 채운다)
    t0 = time.time()
    start, end, cut_ym = PERIODS[period]
    px["date"] = pd.to_datetime(px["date"])
    cut = cut_date(pd.DatetimeIndex(sorted(px["date"].unique())), cut_ym)
    px = px[px["date"] <= cut]                                       # 이 구간 뒤 시세는 읽지 않는다
    fund = fund[fund["filed_date"] <= cut] if len(fund) else fund
    p = P.Panel.build(px)
    macro, levels = macro_frames(conn, p.dates) if conn is not None else (None, None)
    ds = L.build(p, fund, corp, macro, levels, start=START, end=end, gone_loss=GONE, log=log, **UNIV)
    mks = {g: L.market(p, ds.dates, g) for g in (GONE, 1.0, 0.0)}
    mk = mks[GONE]
    months = [t for t in mk.me if pd.Timestamp(start) <= t <= pd.Timestamp(end) + pd.offsets.MonthEnd(0)]
    univ = {t: ds.X[t].index for t in ds.dates}
    large = {t: P.universe(p, t, **LARGE) for t in ds.dates}
    gate = data_gate(ds, months)
    log(f"0단계 자료 관문: {gate} ({time.time() - t0:.0f}초)")
    late = float(((fund["filed_date"] - fund["period_end"]).dt.days > 120).mean()) if len(fund) else None
    base = {"eq": L.bench_eq(univ, mk), "eq2": L.bench_eq(univ, mk, 2.0), "cap": L.bench_cap(univ, mk), "eq100": L.bench_eq(univ, mks[1.0]),
            "eq0": L.bench_eq(univ, mks[0.0]), "large": large, "sp": bench_sp500_krw(conn, p, mk.me) if conn is not None else None, "rnd": {}}
    if conn is not None:
        conn.commit()                                                    # 읽기만 했다 — 열린 거래를 닫아 둔다(오래 두면 DB가 연결을 끊는다)
    rows, frames, score_cache = [], {}, {}
    todo = [e for e in EXPS if not ids or e["id"] in ids]
    for e in todo:
        a = time.time()
        row = {"id": e["id"], "g": e["g"], "name": e["name"], "kind": e["kind"]}
        need_extra = set(e["needs"]) - {"P"}
        try:
            if not gate["pass"] and need_extra:
                raise ValueError("0단계 자료 관문 미달 — 재무·업종이 들어간 실험은 돌리지 않는다")
            if conn is None and (set(e["needs"]) & {"M", "X"}):
                raise ValueError("거시 자료(DB) 없음")
            sc = L.walk(ds, e, log=log)
            score_cache[e["id"]] = sc
            use = [t for t in months if t in sc]
            use = [t for t in use if t in mk.R.index]
            key = tuple(use[:1]) + (len(use),)
            if use and key not in base["rnd"]:
                sub_u = {t: univ[t] for t in ds.dates if t >= use[0]}
                rm = L.market(p, [t for t in ds.dates if t >= use[0]], GONE)
                base["rnd"][key] = L.random_baskets({t: sub_u[t] for t in rm.me if t in months}, rm, n=200, top=TOP, keep=KEEP) if period == "dev" else None
            m = evaluate(e, sc, ds, mks, base, months, N_TRIALS)
            row["m"] = m
            if period == "dev":
                row.update(judge_dev(e, m, gate["pass"]))
            if "_net" in m:
                frames[e["id"]] = pd.DataFrame({"net": m["_net"], "eq": base["eq"].reindex(m["_net"].index), "cap": base["cap"].reindex(m["_net"].index),
                                                **({"sp500_krw": base["sp"].reindex(m["_net"].index)} if base["sp"] is not None else {})})
            if "error" not in m:
                log(f"{e['id']}: IC {m['ic']:+.3f} (t {m['ic_t']:.1f}) · 상위−평균 {m['top_all'] * 100:+.2f}%/월 · 바구니 연 {m['basket']['cagr'] * 100:+.1f}% "
                    f"(후보 평균 {m['eq']['cagr'] * 100:+.1f}%) · 초과 t {m['excess']['t']:.1f} · {row.get('stage', '')} ({time.time() - a:.0f}초)")
        except Exception as ex:  # noqa: BLE001
            row["error"] = f"{type(ex).__name__}: {ex}"
            log(f"{e['id']}: {row['error']}")
        rows.append(row)
    ok = [r for r in rows if "m" in r and "error" not in r["m"]]
    srs = [float(r["m"]["_ex"].mean() / r["m"]["_ex"].std(ddof=1)) for r in ok if r["m"]["_ex"].std(ddof=1) > 0]
    var = float(np.var(srs, ddof=1)) if len(srs) >= 2 else 0.0
    model_first = min((pd.Timestamp(r["m"]["first"]) for r in ok if r["kind"] not in ("rule", "family")), default=None)
    for r in ok:
        m = r["m"]
        r["dsr"] = {"누적": L.dsr_monthly(m["_ex"], N_TRIALS, var), "이번": L.dsr_monthly(m["_ex"], ROUND_TRIALS, var)}
        if model_first is not None:
            r["common"] = {"t": L.tstat(m["_ex"].loc[model_first:]), "mean": float(m["_ex"].loc[model_first:].mean()), "from": str(model_first.date())}
    extra = {"0단계": gate, "접수가 분기 끝 + 120일보다 늦은 재무 줄 비율": late, "누적 시도": N_TRIALS, "초과수익 샤프의 실험 간 분산": var,
             "후보 종목 수(중앙값)": int(np.median([len(univ[t]) for t in months])) if months else None, "소요": f"{time.time() - t0:.0f}초"}
    promo = None
    if period == "dev":
        promo = promote(ok)
        ab = {}
        for eid, drops in ABLATE.items():
            if eid not in score_cache or (ids and eid not in ids):
                continue
            e, full = BY_ID[eid], next(r for r in rows if r["id"] == eid)["m"].get("ic")
            ab[eid] = {"전체": round(full, 4) if full is not None else None}
            for d in drops:
                e2 = dict(e, groups=tuple(g for g in e["groups"] if g not in d), sector=bool(e.get("sector")) and "sector" not in d)
                ic = L.ic_table({t: v for t, v in L.walk(ds, e2, log=log).items() if t in months}, mk)
                ab[eid]["−" + "·".join(d)] = round(float(ic["ic"].mean()), 4) if len(ic) else None
            log(f"빼기 실험 {eid}: {ab[eid]}")
        extra["빼기 실험(IC, 클수록 좋음)"] = ab
    else:
        dev_months = [t for t in mk.me if pd.Timestamp(PERIODS["dev"][0]) <= t <= pd.Timestamp(end) + pd.offsets.MonthEnd(0)]
        for r in ok:
            both = evaluate(BY_ID[r["id"]], score_cache[r["id"]], ds, mks, base, dev_months, N_TRIALS)
            r["both"] = {k: v for k, v in both.items() if not k.startswith("_")}
            r["valid"] = judge_valid(r["m"], both, N_TRIALS, var)
    if conn is not None:
        from quant.forecast.run import _plain
        from quant.lab.registry import DbRegistry, Experiment

        from .run import fresh_conn
        conn = fresh_conn(conn)                                          # 계산이 길어 처음 연결은 끊겨 있을 수 있다
        reg = DbRegistry(conn)
        for r in ok:
            reg.add(Experiment(r["id"], r["name"], {"group": r["g"], "plan": PLAN_ISSUE, "track": "kr"}, period, str(p.dates[-1].date()), sha,
                               _plain({k: v for k, v in r["m"].items() if not k.startswith("_")} | {"stage": r.get("stage"), "valid": r.get("valid")}), False))
        conn.commit()
        conn.close()
    for r in ok:
        for k in [k for k in r["m"] if k.startswith("_")]:
            r["m"].pop(k)
    md = table(rows, period, gate, promo, extra)
    return {"md": md, "json": {"meta": {"plan_issue": PLAN_ISSUE, "track": "kr", "period": period, "code_version": sha, "data_cut": str(cut.date()), "note": NOTE},
                               "rows": rows, "promote": promo, "extra": extra}, "frames": frames}


def _p(v, d=1) -> str:
    return "—" if v is None or v != v else f"{v * 100:+.{d}f}%"


def table(rows: list[dict], period: str, gate: dict, promo: dict | None, extra: dict) -> str:
    title = "개발 2021-01~2024-06" if period == "dev" else "검증 2024-07~2025-06"
    L_ = [f"# 한국 종목 순위 1차 — {title} (Fable 설계 #{PLAN_ISSUE})", "",
          f"상위 {TOP}개 같은 비중(60위 안이면 계속 보유), 월 1회, 신호 다음 거래일 체결, 비용·거래세 포함, 사라진 종목 −50%. {NOTE}", "",
          f"- 0단계 자료 관문: {'통과' if gate['pass'] else '미달'} (최근 4분기 영업이익 있는 종목 비율 중앙값 {_p(gate['ttm_median'], 0)}·최저 {_p(gate['ttm_min'], 0)}, 업종 코드 최저 {_p(gate['sector_min'], 0)}, 못 넘은 달 {gate['bad_months']}/{gate['months']})", "",
          "## 예측력과 바구니", "",
          "| 실험 | 달 | IC | IC t | 상위10%−평균(월) | 바구니 연수익 | 후보 평균 | 초과(월) | 초과 t | 비용 2배 초과 | 최악 손실(바구니/평균) | 회전율(월) | S&P 원화 연수익 | 결과 | 못 넘은 자격 |",
          "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        m = r.get("m")
        if not m or "error" in m:
            L_.append(f"| {r['id']} {r['name']} | — | — | — | — | — | — | — | — | — | — | — | — | {r.get('error') or (m or {}).get('error')} | — |")
            continue
        res = r.get("stage") if period == "dev" else (r.get("valid") or {}).get("name")
        fails = ",".join(r.get("fails", [])) if period == "dev" else ",".join(k for k, v in ((r.get("valid") or {}).get("rules") or {}).items() if v is False)
        L_.append(f"| {r['id']} {r['name']} | {m['months']} | {m['ic']:+.3f} | {m['ic_t']:.1f} | {_p(m['top_all'], 2)} | {_p(m['basket']['cagr'])} | {_p(m['eq']['cagr'])} | "
                  f"{_p(m['excess']['mean'], 2)} | {m['excess']['t']:.1f} | {_p(m['excess']['mean_2x'], 2)} | {_p(m['basket']['mdd'], 0)} / {_p(m['eq']['mdd'], 0)} | "
                  f"{m['basket']['turn']:.0%} | {_p((m.get('sp') or {}).get('cagr'))} | {res} | {fails or '—'} |")
    L_ += ["", "## 버팀·쏠림 확인(월 초과수익)", "",
           "| 실험 | 알파(월) | 알파 t | 무작위 95% 위 | 앞 절반 / 뒤 절반 | 좋은 3달 빼면 | 한 달 늦게 | 사라진 종목 −100% | top20 / top50 / 대형만 | 못 산 칸 / 못 판 | DSR(누적/이번) | 실패 원인 |",
           "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        m = r.get("m")
        if not m or "error" in m:
            continue
        nb = m["neighbors"]
        L_.append(f"| {r['id']} | {_p(m['alpha'].get('alpha'), 2)} | {(m['alpha'].get('t') or float('nan')):.1f} | {'예' if m['above_rnd95'] else '아니오'} | "
                  f"{_p(m['halves'][0], 2)} / {_p(m['halves'][1], 2)} | {_p(m['drop_best3'], 2)} | {_p(m['lag1'], 2)} | {_p(m['gone100'], 2)} | "
                  f"{_p(nb['top20'], 2)} / {_p(nb['top50'], 2)} / {_p(nb['large'], 2)} | {m['basket']['fail_buy']} / {m['basket']['stuck']} | "
                  f"{(r.get('dsr') or {}).get('누적', float('nan')):.2f} / {(r.get('dsr') or {}).get('이번', float('nan')):.2f} | {'; '.join(r.get('why', [])) or '—'} |")
    L_ += ["", "## 점수 10분위별 다음 달 수익 − 후보 평균(월, 낮은 점수 → 높은 점수) · 연도별 월 초과수익 — 보고용", "", "| 실험 | 10분위(1 → 10) | 연도별 |", "|---|---|---|"]
    for r in rows:
        m = r.get("m")
        if m and "error" not in m:
            L_.append(f"| {r['id']} | {' '.join(f'{v * 100:+.1f}' for v in m.get('deciles', []))} | {' · '.join(f'{y}: {_p(v, 2)}' for y, v in m.get('by_year', {}).items())} |")
    if promo is not None:
        L_ += ["", f"## 검증으로 올리기: 규칙 → {promo.get('R') or '없음'} · 선형 → {promo.get('L') or '없음'} · 비선형 → {promo.get('B') or '없음'}"]
    L_ += ["", "## 그 밖", ""] + [f"- {k}: {v}" for k, v in extra.items()]
    return "\n".join(L_) + "\n"
