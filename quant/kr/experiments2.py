"""한국 종목 순위 2차(Fable 설계 #130): 모델·저변동 점수로 '맨 아래'를 거르고, 남은 종목에서 실적 개선·가치로 고른다. 주문 코드 없음.

1차(experiments.py)와 구간·후보·비용이 같다. 새 측정: 곧 사라질 종목을 미리 빼지 않음, 같은 비중 되돌리기 비용, 재무는 접수일이 신호일보다 앞선 것만.
검증 구간(2024-07~2025-06)은 K1_R6에 한 번 썼다 — 이번 검증은 두 번째 사용이다. 봉인(2025-07~)은 열지 않는다.
"""
from __future__ import annotations

import time

import numpy as np
import pandas as pd

from . import experiments as E1
from . import lab as L
from . import panel as P

PLAN_ISSUE: int | None = 130
PREV_TRIALS, ROUND_TRIALS = 232, 33              # 실험 15 + 이웃 18
N_TRIALS = PREV_TRIALS + ROUND_TRIALS            # 265
TOP, KEEP, GONE, DROP, BACK = 30, 60, 0.5, 0.20, 0.30
QUARTER = (3, 5, 8, 11)                          # 공시 직후 달(신호일의 달)
US_COST = 0.0005 + 0.001 + 0.0003                # S&P 쪽 편도: 수수료 0.05% + 환전 0.1% + 슬리피지 0.03%
US_TAX, US_FREE = 0.22, 2_500_000
NOTE = E1.NOTE

EARN, VALUE, LOWVOL = E1.FAM["R6"], E1.FAM["R4"], E1.FAM["R3"]
# kind: basket(점수 → 상위 N) · half(두 바구니 반반) · excl(하위만 빼고 넓게) · mix(S&P와 섞기)
EXPS: list[dict] = [
    {"id": "K2_S1", "name": "저변동 거르기 → 실적", "kind": "basket", "screen": "lowvol", "pick": "earn", "pair": "BR6", "g": "C"},
    {"id": "K2_S2", "name": "릿지가격 거르기 → 실적", "kind": "basket", "screen": "ridgeP", "pick": "earn", "pair": "BR6", "g": "C", "model": True},
    {"id": "K2_S3", "name": "저변동 거르기 → 실적+가치", "kind": "basket", "screen": "lowvol", "pick": "ev", "pair": "K2_C2", "g": "C"},
    {"id": "K2_S4", "name": "릿지가격 거르기 → 실적+가치", "kind": "basket", "screen": "ridgeP", "pick": "ev", "pair": "K2_C2", "g": "C", "model": True},
    {"id": "K2_C1", "name": "실적 바구니 반 + 가치 바구니 반", "kind": "half", "parts": ("earn", "value"), "g": "C"},
    {"id": "K2_C2", "name": "실적+가치 평균 점수", "kind": "basket", "pick": "ev", "g": "C"},
    {"id": "K2_Q1", "name": "실적, 공시 직후 달에만 교체", "kind": "basket", "pick": "earn", "trade_months": QUARTER, "g": "C"},
    {"id": "K2_Q2", "name": "저변동 거르기 → 실적, 공시 직후 달에만", "kind": "basket", "screen": "lowvol", "pick": "earn", "trade_months": QUARTER, "pair": "K2_Q1", "g": "C"},
    {"id": "K2_W1", "name": "저변동 거르기 → 실적, 50종목", "kind": "basket", "screen": "lowvol", "pick": "earn", "top": 50, "keep": 100, "pair": "BR6w", "g": "C"},
    {"id": "K2_E1", "name": "릿지가격 하위 20%만 빼고 전부(같은 비중)", "kind": "excl", "screen": "ridgeP", "weight": "eq", "g": "W", "model": True},
    {"id": "K2_E2", "name": "저변동 하위 20%만 빼고 전부(같은 비중)", "kind": "excl", "screen": "lowvol", "weight": "eq", "g": "W"},
    {"id": "K2_E3", "name": "저변동 하위 20%만 빼고 전부(시총 가중)", "kind": "excl", "screen": "lowvol", "weight": "cap", "g": "W", "base": "cap"},
    {"id": "K2_T1", "name": "릿지, 목표 = 상위 20%에 드나", "kind": "basket", "pick": "t1", "g": "C", "model": True, "ref": "BL2"},
    {"id": "K2_T2", "name": "MLP, 목표 = 상위 20%에 드나", "kind": "basket", "pick": "t2", "g": "C", "model": True, "seeds": True, "ref": "BN1"},
    {"id": "K2_M1", "name": "S&P 75% + K2_S1 25%", "kind": "mix", "of": "K2_S1", "g": "M"},
]
BASES: list[dict] = [                            # 기준선(실험 수에 넣지 않음): 1차 설정 그대로, 측정만 새것
    {"id": "BR6", "name": "실적(=K1_R6)", "kind": "basket", "pick": "earn", "g": "C"},
    {"id": "BR4", "name": "가치(=K1_R4)", "kind": "basket", "pick": "value", "g": "C"},
    {"id": "BR6w", "name": "실적 50종목", "kind": "basket", "pick": "earn", "top": 50, "keep": 100, "g": "C"},
    {"id": "BL2", "name": "릿지 순위 목표(=K1_L2)", "kind": "basket", "pick": "l2", "g": "C", "model": True},
    {"id": "BN1", "name": "MLP 순위 목표(=K1_N1)", "kind": "basket", "pick": "n1", "g": "C", "model": True, "seeds": True},
]
BY_ID = {e["id"]: e for e in EXPS + BASES}
PROMOTE_KEY = "K2_PROMOTE"


# ------------------------------------------------------------------ 점수
def all_scores(ds: L.Dataset, need: set[str], log=print) -> dict:
    """이름 → {날짜: DataFrame(score…)}. 모델 점수는 필요한 것만 한 번 계산한다."""
    k1 = E1.BY_ID
    sc = {"earn": L.walk(ds, {"kind": "rule", "spec": EARN}, log=log), "value": L.walk(ds, {"kind": "rule", "spec": VALUE}, log=log),
          "lowvol": L.walk(ds, {"kind": "rule", "spec": LOWVOL}, log=log), "ev": L.walk(ds, {"kind": "family", "families": [EARN, VALUE]}, log=log)}
    models = {"ridgeP": k1["K1_L1"], "l2": k1["K1_L2"], "n1": k1["K1_N1"], "t1": dict(k1["K1_L2"], target="top20"), "t2": dict(k1["K1_N1"], target="top20")}
    for name, exp in models.items():
        if name in need:
            a = time.time()
            sc[name] = L.walk(ds, exp, log=log)
            log(f"점수 {name}: {len(sc[name])}달 ({time.time() - a:.0f}초)")
    return sc


def two_stage(sc: dict, screen: str, pick: str, drop: float, cache: dict) -> dict:
    key = (screen, pick, round(drop, 2))
    if key not in cache:
        cache[key] = {t: pd.DataFrame({"score": L.screened(sc[pick][t]["score"], sc[screen][t]["score"].reindex(sc[pick][t].index), drop)})
                      for t in sc[pick] if t in sc[screen]}
    return cache[key]


def runner(e: dict, sc: dict, mks: dict, cache: dict):
    """실험 → run(gone=, cost_mult=, lag=, top=, keep=, allowed=, drop=) → DataFrame(gross, net, turn, held, fail_buy, stuck)."""
    def run(gone=GONE, cost_mult=1.0, lag=0, top=None, keep=None, allowed=None, drop=None):
        mk = mks[gone]
        if e["kind"] == "excl":
            d = DROP if drop is None else drop
            return L.exclusion(sc[e["screen"]], mk, drop=d, back=d + (BACK - DROP), weight=e["weight"], cost_mult=cost_mult, lag=lag)
        if e["kind"] == "half":
            a, b = (L.basket(sc[x], mk, top=top or TOP, keep=keep or KEEP, cost_mult=cost_mult, lag=lag, allowed=allowed) for x in e["parts"])
            ix = a.index.intersection(b.index)
            out = (a.loc[ix] + b.loc[ix]) / 2
            out[["fail_buy", "stuck"]] = a.loc[ix, ["fail_buy", "stuck"]] + b.loc[ix, ["fail_buy", "stuck"]]
            return out
        s = two_stage(sc, e["screen"], e["pick"], DROP if drop is None else drop, cache) if e.get("screen") else sc[e["pick"]]
        return L.basket(s, mk, top=top or e.get("top", TOP), keep=keep or e.get("keep", KEEP), cost_mult=cost_mult, lag=lag, allowed=allowed,
                        trade_months=e.get("trade_months"))
    return run


# ------------------------------------------------------------------ S&P와 섞기
def mix_sp(basket_net: pd.Series, sp: pd.Series, w: float = 0.75, rebalance_month: int = 12, start: float = 1e8, cost_k: float = L.FEE + L.SLIP) -> dict:
    """S&P(원화) w + 한국 바구니 (1 − w). 신호일의 달이 rebalance_month일 때만 w로 되돌린다. S&P 쪽: 매매 비용, 판 만큼의 이익에 22%(연 250만 공제, 평균 단가).
    끝에 다 팔고 세금 낸 값으로 세후 연수익. w = 1이면 S&P만. 최악 손실은 세전 월말 평가액 기준."""
    d = pd.concat([basket_net, sp], axis=1, keys=["k", "s"]).dropna()
    if len(d) < 3:
        return {"months": int(len(d)), "after_tax_cagr": None, "mdd": None, "tax": 0.0}
    S, K, basis = start * w * (1 - US_COST), start * (1 - w) * (1 - cost_k), start * w * (1 - US_COST)
    gain_year, year, tax_paid, nav = 0.0, d.index[0].year, 0.0, []

    def settle(gain):                                                   # 그해 실현 이익에 대한 세금
        return US_TAX * max(gain - US_FREE, 0.0)
    for n, (t, row) in enumerate(d.iterrows()):
        if t.year != year:
            tax = settle(gain_year)
            S, basis, tax_paid, gain_year, year = S - tax, basis * (1 - tax / S) if S > 0 else basis, tax_paid + tax, 0.0, t.year
        if n and t.month == rebalance_month and 0 < w < 1:
            tot = S + K
            x = S - tot * w                                             # > 0이면 S&P를 판다
            if x > 0:
                gain_year += x * (1 - basis / S)
                basis *= 1 - x / S
                S, K = S - x, K + x * (1 - US_COST) * (1 - cost_k)
            elif x < 0:
                K, S, basis = K + x, S - x * (1 - cost_k - L.SELL_TAX) * (1 - US_COST), basis - x * (1 - cost_k - L.SELL_TAX) * (1 - US_COST)
        S, K = S * (1 + row["s"]), K * (1 + row["k"])
        nav.append(S + K)
    gain_year += S * (1 - US_COST) - basis                              # 끝에 다 판다
    tax = settle(gain_year)
    final = S * (1 - US_COST) - tax + K * (1 - cost_k - L.SELL_TAX)
    nav = pd.Series(nav, index=d.index)
    peak = np.maximum(nav.cummax(), start)
    return {"months": int(len(d)), "after_tax_cagr": float((final / start) ** (12 / len(d)) - 1), "mdd": float((nav / peak - 1).min()), "tax": float(tax_paid + tax)}


def judge_mix(mix: dict, sp100: dict) -> dict:
    if mix.get("after_tax_cagr") is None or sp100.get("after_tax_cagr") is None:
        return {"pass": False, "name": "계산 불가"}
    ok = bool(mix["after_tax_cagr"] >= sp100["after_tax_cagr"] - 0.01 and mix["mdd"] - sp100["mdd"] >= 0.03)
    return {"pass": ok, "name": "섞기 통과" if ok else "S&P에 섞을 이유 없음", "cagr_gap": mix["after_tax_cagr"] - sp100["after_tax_cagr"], "mdd_gap": mix["mdd"] - sp100["mdd"]}


# ------------------------------------------------------------------ 숫자·판정
def evaluate(e: dict, run, base: dict, months: list, sc: dict, mks: dict, rnd: dict, first_model) -> dict:
    """한 실험의 숫자(구간 months만). base: eq·eq2·eq100·cap·cap는 달 수익, large는 대형주 후보."""
    b1 = run()
    use = [t for t in months if t in b1.index]
    if len(use) < 6:
        return {"months": len(use), "error": "수익이 나온 달이 6달 미만"}
    b1 = b1.loc[use]
    bk = e.get("base", "eq")
    bs, bs2, bs100 = base[bk].reindex(use), base[bk + "2"].reindex(use), base[bk + "100"].reindex(use)
    ex = b1["net"] - bs
    out = {"months": len(use), "first": str(use[0].date()), "basket": {**L.stats(b1["net"]), "turn": float(b1["turn"].mean()), "held": float(b1["held"].mean()),
                                                                       "fail_buy": int(b1["fail_buy"].sum()), "stuck": int(b1["stuck"].sum())},
           "base": L.stats(bs), "excess": {"mean": float(ex.mean()), "t": L.tstat(ex), "win": int((ex > 0).sum()),
                                           "mean_2x": float((run(cost_mult=2.0)["net"].reindex(use) - bs2).mean())},
           "down": L.down_capture(b1["net"], bs), "alpha": L.alpha_vs(b1["net"], bs, base["cap"].reindex(use) if bk == "eq" else base["eq"].reindex(use))}
    h = len(ex) // 2
    out["halves"] = [float(ex.iloc[:h].mean()), float(ex.iloc[h:].mean())]
    out["drop_best3"] = float(ex.sort_values().iloc[:-3].mean()) if len(ex) > 6 else None
    out["lag1"] = float((run(lag=1)["net"].reindex(use) - bs).mean())
    out["gone100"] = float((run(gone=1.0)["net"].reindex(use) - bs100).mean())
    if e["g"] == "C":
        n = e.get("top", TOP)
        r95 = rnd.get((n, use[0]))
        out["rnd95"], out["above_rnd95"] = (float(r95), bool(float(b1["net"].mean()) > r95)) if r95 is not None else (None, False)
        out["neighbors"] = {"top20": float((run(top=20, keep=40)["net"].reindex(use) - bs).mean()), "top50": float((run(top=50, keep=100)["net"].reindex(use) - bs).mean()),
                            "large": float((run(allowed=base["large"])["net"].reindex(use) - bs).mean())}
    if e.get("screen"):
        out["drops"] = {f"{d:.2f}": float((run(drop=d)["net"].reindex(use) - bs).mean()) for d in (0.10, 0.30)}
    pick = e.get("pick")
    if e["kind"] == "basket" and pick in sc and not e.get("screen"):
        ic = L.ic_table({t: sc[pick][t] for t in use if t in sc[pick]}, mks[GONE])
        if len(ic):
            out["ic"], out["ic_t"], out["top_all"] = float(ic["ic"].mean()), L.tstat(ic["ic"]), float(ic["top_all"].mean())
            cols = [c for c in next(iter(sc[pick].values())).columns if c != "score"]
            if e.get("seeds") and len(cols) > 1:
                s_ic = [float(L.ic_table({t: sc[pick][t] for t in use if t in sc[pick]}, mks[GONE], col=c)["ic"].mean()) for c in cols]
                out["seeds_same"] = int(sum(np.sign(x) == np.sign(out["ic"]) for x in s_ic))
    if first_model is not None:
        c = ex.loc[first_model:]
        out["common"] = {"t": L.tstat(c), "mean": float(c.mean()) if len(c) else None, "months": int(len(c))}
    out["by_year"] = {int(y): float(v) for y, v in ex.groupby(ex.index.year).mean().items()}
    out["_ex"], out["_net"], out["_base"] = ex, b1["net"], bs
    return out


def screen_effect(m: dict, pm: dict) -> dict:
    """D8: 거르기를 넣은 것(m)과 짝(pm)을 같은 달끼리 비교."""
    d = pd.concat([m["_net"], pm["_net"], m["_base"]], axis=1, keys=["a", "p", "b"]).dropna()
    if len(d) < 6:
        return {"effect": False, "months": int(len(d))}
    diff, dn = d["a"] - d["p"], d[d["b"] < 0]
    mdd_a, mdd_p = L.stats(d["a"])["mdd"], L.stats(d["p"])["mdd"]
    down = float((dn["a"] - dn["p"]).mean()) if len(dn) else 0.0
    eff = bool((mdd_a - mdd_p >= 0.02 or down >= 0.002) and diff.mean() >= -0.002)
    return {"effect": eff, "months": int(len(d)), "diff": float(diff.mean()), "t": L.tstat(diff), "down_diff": down, "mdd": mdd_a, "mdd_pair": mdd_p, "mdd_diff": mdd_a - mdd_p}


def judge_dev(e: dict, m: dict) -> dict:
    """개발 자격 D1~D7."""
    if "error" in m:
        return {"eligible": False, "fails": [], "stage": m["error"]}
    b, q, x = m["basket"], m["base"], m["excess"]
    need = 0.03 if e["g"] == "C" else 0.02
    d = {"D1": bool(b["cagr"] is not None and q["cagr"] is not None and b["cagr"] - q["cagr"] >= need),
         "D2": bool(x["mean"] > 0 and x["mean_2x"] > 0 and x["t"] >= 2.0),
         "D3": bool(b["mdd"] - q["mdd"] >= -0.03 and m["down"]["mean"] is not None and m["down"]["mean"] >= m["down"]["base"]),
         "D4": bool((m["alpha"].get("alpha") or -1) > 0 and (m["alpha"].get("t") or 0) >= 1.5 and (e["g"] != "C" or m.get("above_rnd95", False))),
         "D5": bool(min(m["halves"]) > 0 and (m["drop_best3"] or -1) > 0),
         "D6": bool(m["lag1"] > 0 and m["gone100"] > 0),
         "D7": bool((e["g"] != "C" or sum(v > 0 for v in m["neighbors"].values()) >= 2) and all(v > 0 for v in m.get("drops", {}).values())
                    and (not e.get("seeds") or m.get("seeds_same", 0) >= 4))}
    fails = [k for k, v in d.items() if not v]
    return {"elig": d, "fails": fails, "eligible": not fails, "stage": "자격 충족" if not fails else "자격 미달"}


def promote(rows: list[dict]) -> dict:
    """묶음(집중 C / 넓게 W)마다 1개: 자격 통과(거르기 실험은 '효과 있음'일 때만) 중 공통 창 t 최고. 모델이 들어간 실험은 규칙만 쓴 최고보다 0.3 이상 높아야 한다."""
    out = {}
    for g in ("C", "W"):
        c = [r for r in rows if r["g"] == g and r["id"].startswith("K2_") and r.get("eligible") and (not r.get("pair") or (r.get("effect") or {}).get("effect"))]
        t = lambda r: (r["m"].get("common") or {}).get("t") or -9.0  # noqa: E731
        rules, models = [r for r in c if not r.get("model")], [r for r in c if r.get("model")]
        br, bm = (max(rules, key=t) if rules else None), (max(models, key=t) if models else None)
        out[g] = (bm if bm is not None and (br is None or t(bm) >= t(br) + 0.3) else br)
        out[g] = out[g]["id"] if out[g] is not None else None
    return out


def judge_valid(e: dict, m: dict, eff: dict | None) -> dict:
    """검증 통과 V1~V5 — 검증 12달만의 숫자."""
    if "error" in m:
        return {"pass": False, "name": "오류", "rules": {}}
    x = m["excess"]
    v = {"V1": bool(x["mean"] > 0 and x["mean_2x"] > 0), "V2": bool(x["win"] >= 7),
         "V3": bool(m["basket"]["mdd"] - m["base"]["mdd"] >= -0.03 and (m["down"]["mean"] is None or m["down"]["mean"] >= m["down"]["base"])),
         "V4": bool(x["t"] >= 1.0)}
    if e.get("pair"):
        v["V5"] = bool(eff is not None and "diff" in eff and eff["mdd_diff"] >= 0 and eff["diff"] >= -0.002)
    ok = all(v.values())
    return {"pass": ok, "rules": v, "name": "장부 후보" if ok else "탈락"}


def revision_check(fund: pd.DataFrame) -> dict:
    """C1: 같은 종목·항목·기간에 접수일이 둘 이상인 묶음의 비율, 그중 값이 달라진 비율(정정 공시의 흔적)."""
    if not len(fund):
        return {}
    f = fund[~fund["fiscal_period"].astype(str).str.contains("Q4$")]      # 4분기는 계산값
    g = f.groupby(["code", "concept", "period_start", "period_end"], dropna=False)
    n_dates, n_vals = g["filed_date"].nunique(), g["value"].nunique()
    multi = n_dates > 1
    return {"묶음 수": int(len(n_dates)), "접수일이 둘 이상인 비율": float(multi.mean()), "그중 값이 달라진 비율": float((n_vals[multi] > 1).mean()) if multi.any() else 0.0}


def nofund_check(ds: L.Dataset, mk: L.Market, months: list) -> dict:
    """C2: 재무 없는 후보 종목의 '다음 달 수익 − 후보 평균'의 달 평균."""
    rows = []
    for t in months:
        if t in mk.R.index and t in ds.nofund and len(ds.nofund[t]):
            r = mk.R.loc[t].reindex(ds.X[t].index)
            rows.append((float(r.reindex(ds.nofund[t]).mean() - r.mean()), len(ds.nofund[t]) / len(ds.X[t])))
    return {"달 평균 수익 차이": float(np.mean([a for a, _ in rows])), "비율": float(np.mean([b for _, b in rows])), "달 수": len(rows)} if rows else {}


def _db_trials(conn) -> int:
    try:
        with conn.cursor() as cur:
            from .oneshot import NOT_LOCK
            cur.execute("select count(*) from experiments where not final and " + NOT_LOCK)   # 잠금 줄은 시도가 아니다
            return int(cur.fetchone()[0])
    except Exception:  # noqa: BLE001
        return 0


def _promoted(conn) -> list[str] | None:
    try:
        with conn.cursor() as cur:
            cur.execute("select metrics from experiments where strategy = %s order by id desc limit 1", (PROMOTE_KEY,))
            row = cur.fetchone()
        if not row:
            return None
        m = row[0] if isinstance(row[0], dict) else __import__("json").loads(row[0])
        return [x for x in m.get("ids", []) if x]
    except Exception:  # noqa: BLE001
        return None


def run_round(px: pd.DataFrame, fund: pd.DataFrame, corp: pd.DataFrame, conn, *, period: str, ids: set[str], sha: str, log=print, promoted: list[str] | None = None) -> dict:
    import warnings

    from .run import bench_sp500_krw, fresh_conn
    warnings.filterwarnings("ignore", category=RuntimeWarning)
    t0 = time.time()
    ids = {i for i in ids if i != "K2"}
    start, end, cut_ym = E1.PERIODS[period]
    if period == "valid":
        allow = promoted if promoted is not None else (_promoted(conn) if conn is not None else None)
        if not allow:
            raise SystemExit("검증으로 올린 실험이 없다(개발 결과의 올리기 목록이 비었거나 기록이 없다)")
        if not ids or not ids <= set(allow):
            raise SystemExit(f"검증 실행은 올리기 목록 {allow} 안의 id만 받는다")
    px["date"] = pd.to_datetime(px["date"])
    cut = E1.cut_date(pd.DatetimeIndex(sorted(px["date"].unique())), cut_ym)
    px = px[px["date"] <= cut]
    fund = fund[fund["filed_date"] <= cut] if len(fund) else fund
    p = P.Panel.build(px)
    ds = L.build(p, fund, corp, None, None, start=E1.START, end=end, gone_loss=GONE, log=log, **E1.UNIV)
    mks = {g: L.market(p, ds.dates, g) for g in (GONE, 1.0)}
    mk = mks[GONE]
    months = [t for t in mk.me if pd.Timestamp(start) <= t <= pd.Timestamp(end) + pd.offsets.MonthEnd(0)]
    univ = {t: ds.X[t].index for t in ds.dates}
    gate = E1.data_gate(ds, months)
    log(f"자료 관문: {gate} ({time.time() - t0:.0f}초)")
    sp = bench_sp500_krw(conn, p, mk.me) if conn is not None else None
    n_trials = max(N_TRIALS, _db_trials(conn)) if conn is not None else N_TRIALS
    if conn is not None:
        conn.commit()
        log("S&P 원화: SPY 수정종가(배당 포함) × 원달러 — 한국 쪽은 배당이 빠져 있다(한국에 불리한 쪽)")
    cap, cap100 = L.bench_cap(univ, mk), L.bench_cap(univ, mks[1.0])
    base = {"eq": L.bench_eq(univ, mk), "eq2": L.bench_eq(univ, mk, 2.0), "eq100": L.bench_eq(univ, mks[1.0]), "cap": cap, "cap2": cap, "cap100": cap100,
            "large": {t: P.universe(p, t, **E1.LARGE) for t in ds.dates}}
    want = [e for e in EXPS if not ids or e["id"] in ids]
    todo_ids = {e["id"] for e in want} | {e["pair"] for e in want if e.get("pair")} | {e["of"] for e in want if e.get("of")} | {e["ref"] for e in want if e.get("ref")}
    todo_ids |= {BY_ID[i]["pair"] for i in list(todo_ids) if BY_ID[i].get("pair")}
    if period == "dev" and not ids:
        todo_ids |= {b["id"] for b in BASES}
    todo = [e for e in BASES + EXPS if e["id"] in todo_ids and e["kind"] != "mix"]
    need = {x for e in todo for x in (e.get("screen"), e.get("pick")) if x} | {x for e in todo for x in e.get("parts", ())}
    if not gate["pass"]:
        raise SystemExit("자료 관문 미달 — 2차 실험은 모두 재무가 필요하다")
    sc = all_scores(ds, need, log=log)
    model_names = [n for n in ("ridgeP", "l2", "n1", "t1", "t2") if n in sc and sc[n]]
    first_model = max(min(sc[n]) for n in model_names) if model_names else None
    if first_model is None and period == "dev":
        first_model = min(L.walk(ds, E1.BY_ID["K1_L1"], log=log), default=None)
    rnd, cache = {}, {}
    rows, frames, ms = [], {}, {}
    for e in todo:
        a = time.time()
        row = {"id": e["id"], "g": e["g"], "name": e["name"], "kind": e["kind"], "model": bool(e.get("model")), "pair": e.get("pair"), "is_base": e["id"] in {b["id"] for b in BASES}}
        try:
            run = runner(e, sc, mks, cache)
            if period == "dev" and e["g"] == "C":
                probe = run()
                use0 = [t for t in months if t in probe.index]
                key = (e.get("top", TOP), use0[0]) if use0 else None
                if key and key not in rnd:
                    sub = {t: univ[t] for t in use0}
                    rm = L.market(p, [t for t in ds.dates if t >= use0[0]], GONE)
                    rnd[key] = float(np.quantile(L.random_baskets({t: sub[t] for t in rm.me if t in sub}, rm, n=200, top=key[0], keep=2 * key[0]), 0.95))
            m = evaluate(e, run, base, months, sc, mks, rnd, first_model if period == "dev" else None)
            ms[e["id"]] = m
            row["m"] = m
            if "error" not in m:
                if period == "dev":
                    row.update(judge_dev(e, m))
                log(f"{e['id']}: 연 {m['basket']['cagr'] * 100:+.1f}% (기준 {m['base']['cagr'] * 100:+.1f}%) · 초과 {m['excess']['mean'] * 100:+.2f}%/월 t {m['excess']['t']:.1f} · "
                    f"최악 {m['basket']['mdd'] * 100:.0f}%/{m['base']['mdd'] * 100:.0f}% · {row.get('stage', '')} {','.join(row.get('fails', []))} ({time.time() - a:.0f}초)")
        except Exception as ex:  # noqa: BLE001
            row["error"] = f"{type(ex).__name__}: {ex}"
            log(f"{e['id']}: {row['error']}")
        rows.append(row)
    ok = [r for r in rows if "m" in r and "error" not in r["m"]]
    for r in ok:                                                         # D8·V5: 짝과 비교
        if r.get("pair") and r["pair"] in ms and "error" not in ms[r["pair"]]:
            r["effect"] = screen_effect(r["m"], ms[r["pair"]])
    srs = [float(r["m"]["_ex"].mean() / r["m"]["_ex"].std(ddof=1)) for r in ok if r["id"].startswith("K2_") and r["m"]["_ex"].std(ddof=1) > 0]
    var = float(np.var(srs, ddof=1)) if len(srs) >= 2 else 0.0
    for r in ok:
        r["dsr"] = L.dsr_monthly(r["m"]["_ex"], n_trials, var)
        if period == "valid" and not r["is_base"] and r["id"] in ids:
            r["valid"] = judge_valid(BY_ID[r["id"]], r["m"], r.get("effect"))
        frames[r["id"]] = pd.DataFrame({"net": r["m"]["_net"], "base": r["m"]["_base"], **({"pair": ms[r["pair"]]["_net"]} if r.get("pair") in ms and "_net" in ms.get(r["pair"], {}) else {}),
                                        **({"sp500_krw": sp.reindex(r["m"]["_net"].index)} if sp is not None else {})})
    mix = None
    if sp is not None and "K2_S1" in ms and "error" not in ms["K2_S1"] and (not ids or "K2_M1" in ids or (period == "valid" and "K2_S1" in ids)):
        net, s = ms["K2_S1"]["_net"], sp.reindex(ms["K2_S1"]["_net"].index)
        a, b = mix_sp(net, s, 0.75), mix_sp(net, s, 1.0)
        mix = {"mix": a, "sp100": b, **judge_mix(a, b)}
        log(f"K2_M1: 섞기 세후 연 {a['after_tax_cagr'] * 100:+.1f}% 최악 {a['mdd'] * 100:.0f}% · S&P만 {b['after_tax_cagr'] * 100:+.1f}% 최악 {b['mdd'] * 100:.0f}% → {mix['name']}")
    promo = promote(ok) if period == "dev" and not ids else None
    extra = {"자료 관문": gate, "누적 시도": n_trials, "초과수익 샤프의 실험 간 분산": var, "공통 창 시작": str(first_model.date()) if first_model is not None else None,
             "C1 정정 공시 흔적": revision_check(fund), "C2 재무 없는 종목": nofund_check(ds, mk, months), "후보 종목 수(중앙값)": int(np.median([len(univ[t]) for t in months])) if months else None,
             "S&P 원화 연수익(세전)": L.stats(sp.reindex(months))["cagr"] if sp is not None else None, "소요": f"{time.time() - t0:.0f}초"}
    if conn is not None:
        from quant.forecast.run import _plain
        from quant.lab.registry import DbRegistry, Experiment
        conn = fresh_conn(conn)
        reg = DbRegistry(conn)
        for r in ok:
            if r["id"].startswith("K2_"):
                reg.add(Experiment(r["id"], r["name"], {"group": r["g"], "plan": PLAN_ISSUE, "track": "kr"}, period, str(p.dates[-1].date()), sha,
                                   _plain({k: v for k, v in r["m"].items() if not k.startswith("_")} | {"stage": r.get("stage"), "valid": r.get("valid"), "effect": r.get("effect")}), False))
        if promo is not None:
            reg.add(Experiment(PROMOTE_KEY, "2차 검증 올리기 목록", {"plan": PLAN_ISSUE, "track": "kr"}, period, str(p.dates[-1].date()), sha, {"ids": [v for v in promo.values() if v]}, False))
        conn.commit()
        conn.close()
    for r in ok:
        for k in [k for k in r["m"] if k.startswith("_")]:
            r["m"].pop(k)
    md = table(rows, period, promo, mix, extra, ids)
    return {"md": md, "json": {"meta": {"plan_issue": PLAN_ISSUE, "track": "kr", "round": 2, "period": period, "code_version": sha, "data_cut": str(cut.date()), "note": NOTE},
                               "rows": rows, "promote": promo, "mix": mix, "extra": extra}, "frames": frames}


def _p(v, d=1) -> str:
    return "—" if v is None or v != v else f"{v * 100:+.{d}f}%"


def _f(v, d=1) -> str:
    return "—" if v is None or v != v else f"{v:.{d}f}"


def table(rows: list[dict], period: str, promo: dict | None, mix: dict | None, extra: dict, ids: set[str]) -> str:
    title = "개발 2021-01~2024-06" if period == "dev" else "검증 2024-07~2025-06 (검증 구간 두 번째 사용 — 12달만의 숫자)"
    out = [f"# 한국 종목 순위 2차 — {title} (Fable 설계 #{PLAN_ISSUE})", "",
           "질문: 모델·저변동 점수로 맨 아래 20%를 거르고 남은 종목에서 실적 개선·가치로 고르면, 초과수익을 지키면서 덜 빠지는가. "
           "새 측정(곧 사라질 종목 미리 빼지 않음 · 같은 비중 되돌리기 비용 · 재무는 접수 다음 날부터) 적용. 2021~2024 한 장세 기준. " + NOTE, "",
           "## 실험과 기준선(B…)", "",
           "| 실험 | 달 | 연수익 | 기준 | 월 초과 | t | 비용 2배 | 최악 손실(실험/기준) | 내린 달 평균(실험/기준) | 회전율 | 종목 수 | 공통 창 t | 결과 | 못 넘은 것 |",
           "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        m = r.get("m")
        if not m or "error" in m:
            out.append(f"| {r['id']} {r['name']} | — | — | — | — | — | — | — | — | — | — | — | {r.get('error') or (m or {}).get('error')} | — |")
            continue
        if period == "dev":
            res, fails = ("기준선" if r["is_base"] else r.get("stage")), ("—" if r["is_base"] else ",".join(r.get("fails", [])) or "—")
        else:
            v = r.get("valid") or {}
            res, fails = (v.get("name") or "짝·기준선"), ",".join(k for k, x in (v.get("rules") or {}).items() if not x) or "—"
        out.append(f"| {r['id']} {r['name']} | {m['months']} | {_p(m['basket']['cagr'])} | {_p(m['base']['cagr'])} | {_p(m['excess']['mean'], 2)} | {_f(m['excess']['t'])} | "
                   f"{_p(m['excess']['mean_2x'], 2)} | {_p(m['basket']['mdd'], 0)} / {_p(m['base']['mdd'], 0)} | {_p(m['down']['mean'], 2)} / {_p(m['down']['base'], 2)} | "
                   f"{m['basket']['turn']:.0%} | {m['basket']['held']:.0f} | {_f((m.get('common') or {}).get('t'))} | {res} | {fails} |")
    out += ["", "## 거르기 효과(짝과 같은 달끼리: 실험 − 짝)", "", "| 실험 | 짝 | 달 | 월 수익 차이 | t | 내린 달 차이 | 최악 손실(실험/짝) | 판정 |", "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        ef = r.get("effect")
        if ef and "diff" in ef:
            out.append(f"| {r['id']} | {r['pair']} | {ef['months']} | {_p(ef['diff'], 2)} | {_f(ef['t'])} | {_p(ef['down_diff'], 2)} | {_p(ef['mdd'], 0)} / {_p(ef['mdd_pair'], 0)} | "
                       f"{'효과 있음' if ef['effect'] else '효과 없음'} |")
    out += ["", "## 버팀·쏠림(월 초과수익)", "",
            "| 실험 | 알파(월) | 알파 t | 무작위 95% 위 | 앞 / 뒤 절반 | 좋은 3달 빼면 | 한 달 늦게 | 사라진 종목 −100% | top20 / top50 / 대형만 | 거르기 10% / 30% | 이긴 달 | DSR | 연도별 |",
            "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        m = r.get("m")
        if not m or "error" in m:
            continue
        nb, dr = m.get("neighbors"), m.get("drops")
        out.append(f"| {r['id']} | {_p(m['alpha'].get('alpha'), 2)} | {_f(m['alpha'].get('t'))} | {('예' if m.get('above_rnd95') else '아니오') if 'above_rnd95' in m else '—'} | "
                   f"{_p(m['halves'][0], 2)} / {_p(m['halves'][1], 2)} | {_p(m['drop_best3'], 2)} | {_p(m['lag1'], 2)} | {_p(m['gone100'], 2)} | "
                   f"{' / '.join(_p(nb[k], 2) for k in ('top20', 'top50', 'large')) if nb else '—'} | {' / '.join(_p(v, 2) for v in dr.values()) if dr else '—'} | "
                   f"{m['excess']['win']}/{m['months']} | {_f(r.get('dsr'), 2)} | {' · '.join(f'{y}: {_p(v, 2)}' for y, v in m.get('by_year', {}).items())} |")
    if mix is not None:
        a, b = mix["mix"], mix["sp100"]
        out += ["", "## K2_M1 — S&P 75% + K2_S1 25% (원화, 1억, 12월 말에만 되돌림, 끝에 다 팔고 세금 낸 뒤)", "",
                f"- 섞기: 세후 연 {_p(a['after_tax_cagr'])}, 최악 손실 {_p(a['mdd'], 0)} · S&P만: 세후 연 {_p(b['after_tax_cagr'])}, 최악 손실 {_p(b['mdd'], 0)} → **{mix['name']}**"]
    if promo is not None:
        out += ["", f"## 검증으로 올리기: 집중 → {promo.get('C') or '없음'} · 넓게 들기 → {promo.get('W') or '없음'}"]
    if period == "valid":
        out += ["", "12달은 힘이 약한 시험이다: 개발과 같은 실력이면 기대 t가 1.3쯤, 실력이 0이어도 V4(t ≥ 1.0) 하나는 약 16% 확률로 넘는다. 통과해도 '장부 후보'(주문 없이 기록)까지다."]
    out += ["", "## 그 밖", ""] + [f"- {k}: {v}" for k, v in extra.items()]
    return "\n".join(out) + "\n"
