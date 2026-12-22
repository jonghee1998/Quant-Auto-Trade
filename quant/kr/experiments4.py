"""한국 종목 순위 4차(Fable 설계 #138): 검산 라운드 — ① 거래정지 처리 ② 거르기 덕인가, 되돌리지 않기·약한 기준선 덕인가 ③ 소형주 비용. 주문 코드 없음.

개발 구간(2021-01~2024-06)만 본다. 같은 구간을 네 번째 보는 것이라 통과해도 '흠을 못 찾았다'까지다. 검증·봉인으로 올라가는 것은 없다.
옛 패널 = 거래됨이 '종가 줄이 있다'(1~3차). V 패널 = 줄이 있고 거래량 > 0. 사라짐·죽음 판단은 두 패널 모두 줄 유무로 한다.
"""
from __future__ import annotations

import time

import numpy as np
import pandas as pd

from . import experiments as E1
from . import experiments3 as E3
from . import lab as L
from . import panel as P

PLAN_ISSUE: int | None = 138
PREV_TRIALS, ROUND_TRIALS = 283, 12
N_TRIALS = PREV_TRIALS + ROUND_TRIALS            # 295
DROP, BACK, GONE, SEEDS = E3.DROP, E3.BACK, E3.GONE, E3.SEEDS
E2_DEV, HALF, TOL = E3.E2_DEV, E3.HALF, 0.0010   # 재현 관문 +0.46%p, '절반' +0.23%p, 두 패널 차이 허용 ±0.10%p
TAX = E3.TAX_BY_YEAR
NOTE = E3.NOTE + ". 이 구간에서 S&P 원화와는 연 14%p쯤 차이가 난다(이번 라운드의 질문이 아니다)"


def nw(x) -> float:
    return L.tstat(x, 3)


def halt_counts(px: pd.DataFrame, p_old: P.Panel, p_v: P.Panel, univ_old: dict, sus_v: dict, trades: list) -> dict:
    """H0: 거래량 0인 줄을 센다(건수·비율만). '후보 안' = 그날 직전 월말의 옛 패널 후보."""
    d = px[px["date"] >= pd.Timestamp(E1.START)]
    if "volume" not in d.columns:
        return {"판정 가능": False, "이유": "거래량 열이 없다"}
    vol = d["volume"]
    zero = d[vol.notna() & (vol <= 0)]
    me = sorted(univ_old)
    inside = pd.Series(False, index=zero.index)
    for a, b in zip(me, me[1:] + [pd.Timestamp.max]):
        w = (zero["date"] > a) & (zero["date"] <= b)
        inside[w] = zero.loc[w, "code"].isin(univ_old[a]).to_numpy()
    yr = zero["date"].dt.year
    sig_zero = sum(int((~p_v.traded.loc[t].reindex(univ_old[t]).fillna(False)).sum()) for t in me)
    exec_zero = 0
    for t, bought, sold in trades:
        i = p_old.dates.get_loc(t) + 1
        if i < len(p_v.dates):
            exec_zero += int((~p_v.traded.iloc[i].reindex(bought + sold).fillna(False)).sum())
    res = sus_v["resume"].loc[sus_v["resume"].index >= pd.Timestamp(E1.START)]
    res_in = 0
    for a, b in zip(me, me[1:] + [pd.Timestamp.max]):
        blk = res.loc[(res.index > a) & (res.index <= b)]
        res_in += int(blk.reindex(columns=univ_old[a]).to_numpy().sum()) if len(blk) else 0
    nan_share = float(vol.isna().mean())
    n_res = int(res.to_numpy().sum())
    return {"판정 가능": bool(nan_share <= 0.01 and (len(zero) >= 1 or n_res >= 1)), "거래량 0인 줄 수": int(len(zero)), "그중 후보 안": int(inside.sum()),
            "연도별": {int(y): int(n) for y, n in yr.value_counts().sort_index().items()}, "연도별(후보 안)": {int(y): int(n) for y, n in yr[inside].value_counts().sort_index().items()},
            "거래량 빈 줄 비율": nan_share, "거래량 0인데 등락률 ≠ 0인 줄 수": int((zero["ret"].fillna(0).abs() > 1e-12).sum()),
            "신호일에 거래량 0인데 옛 후보에 든 종목-달": int(sig_zero), "체결일에 거래량 0인데 옛 엔진이 사고판 것으로 친 건수(BE2)": int(exec_zero),
            "V 패널 재개일(5거래일 넘게 쉬다 재개) 건수": n_res, "재개일 중 후보 안": res_in}


def seed_nets(arr: list[dict], n: int, stratify: bool, capital: float, screen: bool, seeds: int) -> np.ndarray:
    """정수 주 장부의 씨앗 × 달 순수익 행렬."""
    return np.array([L.lots_book(arr, n=n, capital=capital, seed=sd, screen=screen, stratify=stratify, drop=DROP, back=BACK, tax_by_year=TAX)["net"] for sd in range(seeds)])


def diff_stats(a: pd.Series, b: pd.Series) -> dict:
    """달 수익 차이(a − b): 평균, Newey-West 3 t, 보통 t, 이긴 달, 내린 달(b < 0) 평균, 오른 달·내린 달 차이."""
    d = pd.concat([a, b], axis=1, keys=["a", "b"]).dropna()
    x = d["a"] - d["b"]
    dn = d["b"] < 0
    return {"months": int(len(d)), "mean": float(x.mean()) if len(x) else None, "t": nw(x), "t_plain": L.tstat(x), "win": int((x > 0).sum()),
            "down_a": float(d.loc[dn, "a"].mean()) if dn.any() else None, "down_b": float(d.loc[dn, "b"].mean()) if dn.any() else None,
            "up_diff": float(x[~dn].mean()) if (~dn).any() else None, "down_diff": float(x[dn].mean()) if dn.any() else None,
            "cagr_a": L.stats(d["a"])["cagr"], "cagr_b": L.stats(d["b"])["cagr"], "mdd_a": L.stats(d["a"])["mdd"], "mdd_b": L.stats(d["b"])["mdd"], "_x": x}


def ok_half(s: dict, need: float = HALF, down: bool = False) -> bool:
    return bool(s["mean"] is not None and s["mean"] >= need and s["t"] >= 2.0 and (not down or (s["down_a"] is not None and s["down_a"] >= s["down_b"])))


def conclude(be2_old: float | None, h: dict, b2: bool | None, r2: bool | None, labels: list[str], dsr: dict, n_trials: int) -> dict:
    """오류 → (다) → (나) → (가). h: {'decidable', 'a'…'e'} — 거래정지 검산의 판정 가능 여부와 ⓐ~ⓔ."""
    tail = f" · 누적 시도 {n_trials}, DSR " + " / ".join(f"{k} {v:.2f}" if v == v and v is not None else f"{k} —" for k, v in dsr.items())
    worst = min([v for v in dsr.values() if v is not None and v == v], default=float("nan"))
    if not (worst >= 0.95):
        tail += f" → 우연 보정 미달(DSR {worst:.2f})" if worst == worst else " → 우연 보정 계산 불가"
    tail += " · S&P 원화 대비 연 −14%p 구간" + (" · 딱지: " + ", ".join(labels) if labels else "")
    if be2_old is None or abs(be2_old - E2_DEV) > 0.0002:
        return {"code": "오류", "text": "구현 오류 — 옛 패널 BE2가 +0.46%p ±0.02%p를 벗어났다. 결론 없음" + tail}
    bad = [k for k in ("a", "b", "c", "d", "e") if not h.get(k)]
    if not h.get("decidable") or bad:
        why = "자료로 거래정지를 가려낼 수 없다(판정 불가)" if not h.get("decidable") else "미달: " + ", ".join("ⓐⓑⓒⓓⓔ"["abcde".index(k)] for k in bad)
        return {"code": "다", "text": f"(다) 거래정지 처리 문제로 지금까지의 한국 숫자를 조건부로 돌림 — {why}. 1~3차 숫자(K1·K2·K3)는 '조건부(옛 거래정지 처리)'로 표시하고 장부에 무엇을 적을지는 다음 라운드로 미룬다" + tail}
    if b2 is False or r2 is False:
        miss = [n for n, v in (("R2(되돌리지 않는 보유끼리)", r2), ("B2(같은 씨앗 짝)", b2)) if v is False]
        return {"code": "나", "text": "(나) 거르기의 남는 몫이 없어 되돌리지 않는 보유로 바꿔 기록 — 미달: " + ", ".join(miss)
                + ". 장부의 주 기록은 '되돌리지 않는 보유'(후보 전체 KB_BH와 100종목 짝 BXS100), 거르기는 참고로 옆에" + tail}
    return {"code": "가", "text": "(가) K2_E2/K3_P4 장부 기록 유지 — 거르기 없는 짝·KB_BH·KB_CAP·S&P 원화를 나란히 적는다" + (" (R2 판정 불가, B2만으로 판정)" if r2 is None else "") + tail}


def run_round(px: pd.DataFrame, fund: pd.DataFrame, corp: pd.DataFrame, conn, *, period: str, ids: set[str], sha: str, log=print, seeds: int = SEEDS) -> dict:
    import warnings

    from .run import bench_sp500_krw, fresh_conn
    warnings.filterwarnings("ignore", category=RuntimeWarning)
    if period != "dev":
        raise SystemExit("4차는 개발 구간만 본다 — 검증 구간은 이미 두 번 썼고 봉인은 열지 않는다")
    t0 = time.time()
    start, end, cut_ym = E1.PERIODS["dev"]
    px["date"] = pd.to_datetime(px["date"])
    cut = E1.cut_date(pd.DatetimeIndex(sorted(px["date"].unique())), cut_ym)
    px = px[px["date"] <= cut]
    p0, pv = P.Panel.build(px), P.Panel.build(px, traded_by="volume")
    sig = [t for t in p0.month_ends() if pd.Timestamp(E1.START) <= t <= pd.Timestamp(end) + pd.offsets.MonthEnd(0)]
    excl = lambda s_, m_, **kw: L.exclusion(s_, m_, drop=DROP, back=BACK, weight="eq", **kw)["net"]  # noqa: E731

    def frame(p):
        sc, univ, _ = E3.lowvol_frames(p, sig)
        mk = L.market(p, list(sc), GONE)
        return sc, univ, mk, [t for t in mk.me if pd.Timestamp(start) <= t]
    sc0, univ0, mk0, months0 = frame(p0)
    scv, univv, mkv, monthsv = frame(pv)
    sp = bench_sp500_krw(conn, p0, mk0.me) if conn is not None else None
    n_trials = N_TRIALS
    if conn is not None:
        from .experiments2 import _db_trials
        n_trials = max(N_TRIALS, _db_trials(conn))
        conn.commit()
    rows, frames, series = {}, {}, {}

    def put(k, name, st, passed=None, **kw):
        rows[k] = {"id": k, "name": name, **{a: b for a, b in st.items() if not a.startswith("_")}, "pass": passed, **kw}
        if "_x" in st:
            series[k] = st["_x"]
        log(f"{k} {name}: {_p(st['mean'])}p (t {st['t']:.1f}, 보통 t {st['t_plain']:.1f}) {'' if passed is None else ('통과' if passed else '미달')} ({time.time() - t0:.0f}초)")

    # ---- 0·H: 재현과 거래정지 검산
    trades: list = []
    be2_old_net, eq_old = L.exclusion(sc0, mk0, drop=DROP, back=BACK, weight="eq", trades=trades)["net"], L.bench_eq(univ0, mk0)
    be2_old = diff_stats(be2_old_net.reindex(months0), eq_old.reindex(months0))
    put("BE2_OLD", "옛 패널 BE2(재현)", be2_old)
    sus_v = E3.suspicious(pv)
    h0 = halt_counts(px, p0, pv, univ0, sus_v, trades)
    decidable = bool(h0.get("판정 가능"))
    log(f"K4_H0: {h0}")
    sc, univ, mk, months, p = (scv, univv, mkv, monthsv, pv) if decidable else (sc0, univ0, mk0, months0, p0)
    eq, cap = L.bench_eq(univ, mk), L.bench_cap(univ, mk)
    be2_net = excl(sc, mk)
    h1 = diff_stats(be2_net.reindex(months), eq.reindex(months))
    h = {"decidable": decidable, "a": bool(abs(h1["mean"] - be2_old["mean"]) <= TOL), "b": bool(abs(float(eq.reindex(months).mean()) - float(eq_old.reindex(months0).mean())) <= TOL),
         "c": ok_half(h1, down=True)}
    put("K4_H1", "V 패널 BE2 − KB_EQ", h1, h["a"] and h["b"] and h["c"], abc={k: h[k] for k in "abc"}, kb_eq_gap=float(eq.reindex(months).mean() - eq_old.reindex(months0).mean()))
    arr0, arr = E3.month_arrays(sc0, mk0, corp, months0), E3.month_arrays(sc, mk, corp, months)
    a = time.time()
    p4_old = seed_nets(arr0, 100, True, 1e8, True, seeds)
    p4, p4_pair = seed_nets(arr, 100, True, 1e8, True, seeds), seed_nets(arr, 100, True, 1e8, False, seeds)
    idx = [m["t"] for m in arr]
    med_old = float(np.median((p4_old - eq_old.reindex([m["t"] for m in arr0]).to_numpy()).mean(axis=1)))
    med_v = float(np.median((p4 - eq.reindex(idx).to_numpy()).mean(axis=1)))
    h["d"] = bool(abs(med_v - med_old) <= TOL)
    rows["K4_H2"] = {"id": "K4_H2", "name": "V 패널 K3_P4(KB_EQ 대비 월 초과 중앙값)", "mean": med_v, "old": med_old, "pass": h["d"]}
    log(f"K4_H2: P4 중앙값 V {med_v * 100:+.2f}%p · 옛 {med_old * 100:+.2f}%p {'통과' if h['d'] else '미달'} ({time.time() - a:.0f}초)")
    hm = E3.holding_mask(p, sus_v["any"] if decidable else E3.suspicious(p)["any"], mk)
    h3 = diff_stats(excl(sc, mk, mask=hm).reindex(months), L.bench_eq(univ, mk, mask=hm).reindex(months))
    h["e"] = ok_half(h3)
    masked = int(sum(hm.loc[t].reindex(univ[t]).fillna(False).sum() for t in months))
    put("K4_H3", "재개일까지 넣어 의심 종목-달 가리기(진단용)", h3, h["e"], masked=masked)
    # ---- B: 기준선 바꾸기
    b1 = diff_stats(be2_net.reindex(months), cap.reindex(months))
    b1_ok = bool(b1["mean"] > 0 and b1["t"] >= 2.0)
    capv = cap.reindex(idx).to_numpy()
    p4_cap = pd.Series(np.median(p4, axis=0) - capv, index=idx)
    put("K4_B1", "BE2 − 시가총액 가중(KB_CAP)", b1, b1_ok, p4_median_vs_cap={"mean": float(p4_cap.mean()), "t": nw(p4_cap)},
        p4_seed0_vs_cap={"mean": float((p4[0] - capv).mean()), "t": nw(pd.Series(p4[0] - capv))},
        vs_sp={"be2": float((be2_net.reindex(months) - sp.reindex(months)).mean()), "p4_median": float((pd.Series(np.median(p4, axis=0), index=idx) - sp.reindex(idx)).mean())} if sp is not None else None)
    dmat = p4 - p4_pair
    dser = pd.Series(dmat.mean(axis=0), index=idx)
    eqs = eq.reindex(idx)
    b2 = {"months": len(dser), "mean": float(dser.mean()), "t": nw(dser), "t_plain": L.tstat(dser), "win": int((dser > 0).sum()), "plus_seeds": float((dmat.mean(axis=1) > 0).mean()),
          "down_diff": float(dser[eqs < 0].mean()), "up_diff": float(dser[eqs >= 0].mean()), "seed_t_median": float(np.median([nw(pd.Series(r)) for r in dmat])), "_x": dser}
    b2_ok = bool(b2["mean"] >= 0.0020 and b2["t"] >= 2.0 and b2["plus_seeds"] >= 0.80)
    put("K4_B2", "같은 씨앗끼리 (P4 거르기 − P4 짝)", b2, b2_ok)
    # ---- R: 되돌리지 않기
    book = lambda screen, reb, **kw: L.drift_book(arr, screen=screen, rebalance=reb, drop=DROP, back=BACK, **kw)  # noqa: E731
    kb = {m_: book(False, m_) for m_ in ("month", "quarter", "never")}
    e2 = {m_: book(True, m_) for m_ in ("month", "quarter", "never")}
    S = lambda d_: pd.Series(d_["net"], index=idx)  # noqa: E731
    gate_r = bool(abs(float(S(kb["month"]).mean()) - float(eqs.mean())) <= 0.0005)
    r1 = diff_stats(S(kb["never"]), S(kb["month"]))
    r1_ok = bool(r1["mean"] >= 0.0010 and r1["t"] >= 2.0)
    put("K4_R1", "안 되돌리는 보유 − 매달 되돌리기(거르기 없음)", r1, r1_ok if gate_r else None, gate=gate_r, kb_m_vs_bench_eq=float(S(kb["month"]).mean() - eqs.mean()),
        quarter_minus_month=float((S(kb["quarter"]) - S(kb["month"])).mean()), cash={k_: v["cash"] for k_, v in kb.items()}, turn={k_: v["turn"] for k_, v in kb.items()})
    r2 = diff_stats(S(e2["never"]), S(kb["never"]))
    r2_ok = ok_half(r2, need=0.0020, down=True)
    beta, tt = L.ols_hac(S(e2["never"]).to_numpy(), np.column_stack([np.ones(len(idx)), S(kb["never"]).to_numpy()]), 3)
    put("K4_R2", "되돌리지 않는 보유끼리 (거르기 − 전체)", r2, r2_ok if gate_r else None, gate=gate_r, quarter=float((S(e2["quarter"]) - S(kb["quarter"])).mean()),
        month=float((S(e2["month"]) - S(kb["month"])).mean()), alpha={"alpha": float(beta[0]), "t": float(tt[0]), "beta": float(beta[1])},
        be2_minus_kb_bh=float((be2_net.reindex(idx) - S(kb["never"])).mean()), cash={"E2_BH": e2["never"]["cash"], "KB_BH": kb["never"]["cash"]},
        cash_warning=bool(abs(e2["never"]["cash"] - kb["never"]["cash"]) > 0.02), held={"E2_BH": e2["never"]["held"], "KB_BH": kb["never"]["held"]})
    # ---- S: 비용 스트레스
    mk100 = L.market(p, list(sc), 1.0)
    small = E3.size_buckets(univ, p)["K3_Z3"]
    labels = []
    for k, name, slip, allowed, need in (("K4_S1", "전체, 슬리피지 0.30%·사라짐 −100%·연도별 거래세", 0.003, None, HALF), ("K4_S2", "전체, 슬리피지 0.50%", 0.005, None, 1e-12),
                                         ("K4_S3", "소형(501위~), 슬리피지 0.30%", 0.003, small, 0.0033), ("K4_S4", "소형(501위~), 슬리피지 0.50%", 0.005, small, 1e-12)):
        kw = {"slip": slip, "tax_by_year": TAX}
        s_ = diff_stats(excl(sc, mk100, **kw, **({"allowed": allowed} if allowed is not None else {})).reindex(months), L.bench_eq(allowed if allowed is not None else univ, mk100, **kw).reindex(months))
        put(k, name, s_, ok_half(s_, need=need))
    if not (rows["K4_S1"]["pass"] and rows["K4_S2"]["pass"]):
        labels.append("비용에 약함(전체)")
    if not (rows["K4_S3"]["pass"] and rows["K4_S4"]["pass"]):
        labels.append("비용에 약함(소형)")
    if not b1_ok:
        labels.append("지수형(시가총액 가중) 대비 유의하지 않음")
    if gate_r and r1_ok:
        labels.append("되돌리지 않기 자체가 효과")
    up = h1["up_diff"]
    if up is not None and up < 0.0010:
        labels.append("방어형(덜 빠지는 성질)")
    labels.append("소형주 의존(3차)")
    srs = [float(x.mean() / x.std(ddof=1)) for x in series.values() if x.std(ddof=1) > 0]
    var = float(np.var(srs, ddof=1)) if len(srs) >= 2 else 0.0
    dsr = {"BE2 − KB_EQ": L.dsr_monthly(h1["_x"], n_trials, var), "E2_BH − KB_BH": L.dsr_monthly(r2["_x"], n_trials, var), "P4 짝 차이": L.dsr_monthly(dser, n_trials, var)}
    con = conclude(be2_old["mean"], h, b2_ok, (r2_ok if gate_r else None), labels, dsr, n_trials)
    log("결론: " + con["text"])
    frames["series"] = pd.DataFrame({"be2": be2_net.reindex(idx), "kb_eq": eqs, "kb_cap": cap.reindex(idx), "kb_bh": S(kb["never"]), "kb_q": S(kb["quarter"]), "kb_m": S(kb["month"]),
                                     "e2_bh": S(e2["never"]), "e2_q": S(e2["quarter"]), "e2_m": S(e2["month"]), "p4_median": np.median(p4, axis=0), "p4_pair_median": np.median(p4_pair, axis=0),
                                     "p4_seed_mean_diff": dser, **({"sp500_krw": sp.reindex(idx)} if sp is not None else {})})
    yearly = {k_: {int(y): float(v) for y, v in x.groupby(x.index.year).mean().items()} for k_, x in (("BE2 − KB_EQ", h1["_x"]), ("E2_BH − KB_BH", r2["_x"]), ("P4 짝 차이", dser))}
    extra = {"기준 측정": "V 패널(거래량 > 0)" if decidable else "옛 패널(판정 불가)", "K4_H0 거래정지 세기": h0, "ⓐ~ⓔ": {k_: h.get(k_) for k_ in "abcde"}, "R 관문(KB_M ≈ bench_eq)": gate_r,
             "연수익": {"BE2": h1["cagr_a"], "KB_EQ": h1["cagr_b"], "KB_CAP": L.stats(cap.reindex(months))["cagr"], "KB_BH": L.stats(S(kb["never"]))["cagr"], "E2_BH": L.stats(S(e2["never"]))["cagr"],
                      "P4 중앙값": L.stats(pd.Series(np.median(p4, axis=0)))["cagr"], "P4 짝 중앙값": L.stats(pd.Series(np.median(p4_pair, axis=0)))["cagr"],
                      "S&P 원화": L.stats(sp.reindex(months))["cagr"] if sp is not None else None},
             "최악 손실": {"BE2": h1["mdd_a"], "KB_EQ": h1["mdd_b"], "KB_CAP": L.stats(cap.reindex(months))["mdd"], "KB_BH": L.stats(S(kb["never"]))["mdd"], "E2_BH": L.stats(S(e2["never"]))["mdd"]},
             "연도별 월 차이": yearly, "누적 시도": n_trials, "DSR": dsr, "남은 흠": "보통주 판별·시장·업종은 '마지막에 본 값'(영향 작음)", "소요": f"{time.time() - t0:.0f}초"}
    out_rows = list(rows.values())
    if conn is not None:
        from quant.forecast.run import _plain
        from quant.lab.registry import DbRegistry, Experiment
        conn = fresh_conn(conn)
        reg = DbRegistry(conn)
        for r in out_rows:
            if r["id"].startswith("K4_"):
                reg.add(Experiment(r["id"], r["name"], {"plan": PLAN_ISSUE, "track": "kr"}, "dev", str(p.dates[-1].date()), sha, _plain(r), False))
        reg.add(Experiment("K4_H0", "거래정지 세기(진단)", {"plan": PLAN_ISSUE, "track": "kr"}, "dev", str(p.dates[-1].date()), sha, _plain(h0), False))
        conn.commit()
        conn.close()
    return {"md": table(out_rows, con, extra), "json": {"meta": {"plan_issue": PLAN_ISSUE, "track": "kr", "round": 4, "period": "dev", "code_version": sha, "data_cut": str(cut.date()), "note": NOTE},
                                                        "rows": out_rows, "conclusion": con, "extra": extra}, "frames": frames}


def _p(v, d=2) -> str:
    return "—" if v is None or v != v else f"{v * 100:+.{d}f}%"


def table(rows: list[dict], con: dict, extra: dict) -> str:
    o = [f"# 한국 종목 순위 4차 — 검산(거래정지·기준선·되돌리지 않기·비용), 개발 2021-01~2024-06 (Fable 설계 #{PLAN_ISSUE})", "",
         "같은 개발 구간을 네 번째 본 것이라 통과해도 새 증거가 아니다. 어떤 결론이 나와도 모의투자·검증·봉인으로 올라가는 것은 없다. " + NOTE, "",
         f"## 결론: {con['text']}", "", "## 항목별(달 수익 차이 = 실험 − 같은 패널·같은 비용의 기준선)", "",
         "| 항목 | 달 | 월 차이 | t(Newey-West 3) | 보통 t | 이긴 달 | 내린 달 평균(실험/기준) | 오른 달 / 내린 달 차이 | 연수익(실험/기준) | 최악 손실(실험/기준) | 통과 |", "|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        ps = "—" if r.get("pass") is None else ("통과" if r["pass"] else "미달")
        if "months" not in r:
            o.append(f"| {r['id']} {r['name']} | — | {_p(r.get('mean'))} (옛 {_p(r.get('old'))}) | — | — | — | — | — | — | — | {ps} |")
            continue
        o.append(f"| {r['id']} {r['name']} | {r['months']} | {_p(r['mean'])} | {r['t']:.1f} | {r['t_plain']:.1f} | {r['win']}/{r['months']} | {_p(r.get('down_a'))} / {_p(r.get('down_b'))} | "
                 f"{_p(r.get('up_diff'))} / {_p(r.get('down_diff'))} | {_p(r.get('cagr_a'), 1)} / {_p(r.get('cagr_b'), 1)} | {_p(r.get('mdd_a'), 0)} / {_p(r.get('mdd_b'), 0)} | {ps} |")
    by = {r["id"]: r for r in rows}
    b1, b2, r1, r2 = by["K4_B1"], by["K4_B2"], by["K4_R1"], by["K4_R2"]
    o += ["", "## 같이 적는 숫자(판정에 안 씀)", "",
          f"- B1: P4 씨앗 중앙값 − KB_CAP {_p(b1['p4_median_vs_cap']['mean'])} (t {b1['p4_median_vs_cap']['t']:.1f}) · P4 씨앗 0 − KB_CAP {_p(b1['p4_seed0_vs_cap']['mean'])} (t {b1['p4_seed0_vs_cap']['t']:.1f})"
          + (f" · S&P 원화 대비 BE2 {_p(b1['vs_sp']['be2'])} · P4 중앙값 {_p(b1['vs_sp']['p4_median'])}" if b1.get("vs_sp") else ""),
          f"- B2: 차이가 플러스인 씨앗 {_p(b2['plus_seeds'], 0)} · 씨앗별 t 중앙값 {b2['seed_t_median']:.1f}",
          f"- R1: 관문(KB_M − bench_eq {_p(r1['kb_m_vs_bench_eq'])}) {'통과' if r1['gate'] else '미달 → R1·R2 판정 불가'} · 분기 − 매달 {_p(r1['quarter_minus_month'])} · 평균 현금 {({k: round(v, 3) for k, v in r1['cash'].items()})} · 회전율 {({k: round(v, 3) for k, v in r1['turn'].items()})}",
          f"- R2: 분기끼리 {_p(r2['quarter'])} · 매달끼리 {_p(r2['month'])} · E2_BH를 KB_BH에 회귀한 알파 {_p(r2['alpha']['alpha'])} (t {r2['alpha']['t']:.1f}, 기울기 {r2['alpha']['beta']:.2f}) · BE2 − KB_BH {_p(r2['be2_minus_kb_bh'])} · "
          f"평균 현금 {({k: round(v, 3) for k, v in r2['cash'].items()})}{' ⚠ 현금 차이 2%p 초과' if r2['cash_warning'] else ''} · 보유 수 {({k: round(v) for k, v in r2['held'].items()})}",
          "", "## 그 밖", ""] + [f"- {k}: {v}" for k, v in extra.items()]
    return "\n".join(o) + "\n"
