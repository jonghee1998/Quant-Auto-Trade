"""한국 8차(설계 #229): 7차 이익은 '사건 흐름'인가 '싼 소형주 성질'인가. 주문 코드 없음.

같은 날 같은 크기·이익수익률 칸의 다른 종목(칸 맞수)을 기준선으로 세워, 좋은 사건 종목의 20일 초과가 왕복 비용 이상 남는지 본다.
개발 구간(2012~2016 접수)은 7차가 한 번 쓴 표본이라 결과는 **증거가 아니라 거르기**다 — 통과하면 K8_CELL 한 줄만 검증(2017-01~2019-11)에 올린다.

순서: 관문 G0(7차 K7_D20 재현)·G1 칸 보유율·G2 맞수 수·G3 이음새·누수(실자료 50일) + 7차 G1~G4 → 슬롯 수 K(사건표만)
→ 무작위 칸 대조 200개로 최소 검출 효과 → `oneshot.acquire`(K8_DEV·K8_VALID) → 수익 → 미리 적은 결론 틀(표가 잰 숫자만).
"""
from __future__ import annotations

import os
import time

import numpy as np
import pandas as pd

from . import chars as C
from . import events as V
from . import experiments as E1
from . import experiments2 as E2
from . import experiments5 as E5
from . import experiments6 as E6
from . import experiments7 as E7
from . import lab as L
from . import panel as P

PLAN_ISSUE: int | None = 229
PREV_TRIALS, ROUND_TRIALS, RERUNS = 358, 4, 0     # 가설 줄 4개(CELL·MOM3·DOSE·LAG6C). 다시 돌 때마다 +4
N_TRIALS = PREV_TRIALS + ROUND_TRIALS * (1 + RERUNS)   # 362
RERUN_REASON = ""
TH_GOOD, HOLD, GONE = 0.010, 20, 0.5
TAX_BY_YEAR = E5.TAX_BY_YEAR
SLIP2 = 0.0030
PERIODS = {"dev": ("2012-01-01", "2016-12-31", "2017-04"), "valid": ("2017-01-01", "2019-11-30", "2020-03")}
LOCKS = {"dev": "K8_DEV", "valid": "K8_VALID"}
HALF_SPLIT = pd.Timestamp("2015-01-01")
K7_D20_EXCESS, G0_TOL = 0.00369, 0.00005
G1_NEED, G2_MED, G2_FALL, G3_DAYS = 0.80, 15, 0.10, 50
T_D1, T_MOM, T_VALID, T_DOSE, RHO_DOSE = 2.0, 1.65, 1.65, 2.0, 0.9
MDD_GAP, MISS_MAX = -0.03, 0.20
N_RND = 200
DOSE_EDGES = (-0.010, -0.002, 0.002, 0.010)       # 고정 숫자(분위 아님): ≤−1% / −1~−0.2% / −0.2~+0.2% / +0.2~+1% / ≥+1%
MIX_W = 0.80
NAMES = {
    "K8_CELL": "좋은 사건 · 칸(크기5×이익수익률5) 맞수 대비 20일(주 실험)",
    "K8_MOM3": "27칸(크기3×이익수익률3×6-1개월3) 맞수 대비 20일(사건 연구)",
    "K8_DOSE": "서프라이즈 5칸 단계성(칸 대비, 사건 연구)",
    "K8_LAG6C": "신호+6 매수 칸 대비(모양)",
    "K8_K7CELL": "7차 장부(40슬롯) 기준선만 칸 맞수로(보고)",
    "K8_SIZE": "7차 장부 · 크기 칸만(보고)",
    "K8_EY": "7차 장부 · 이익수익률 칸만(보고)",
    "K8_REPL": "같은 칸 맞수만 산 복제 바구니 vs 후보 전체(보고)",
    "K8_MIX": "S&P 원화 80% + K8_CELL 20%(보고)",
}
NOTE = E7.NOTE + " · 이익수익률은 영업이익 기준(순이익 안 씀)"


def round_trip(year: int) -> float:
    return 2 * (L.FEE + L.SLIP) + TAX_BY_YEAR.get(year, L.SELL_TAX)


def ttm_known(cells: C.Cells, ev: pd.DataFrame, lag: int = 1) -> pd.Series:
    """사건(체결일 d = 신호+lag)의 이익수익률이 '모름'이 아닌가."""
    out = []
    for ci, sig in zip(ev["ci"].astype(int), ev["sig_i"].astype(int)):
        d = sig + lag
        out.append(bool(np.isfinite(cells.ttm[d - 1, ci])) if d - 1 < len(cells.ttm) else False)
    return pd.Series(out, index=ev.index)


def g3_leak(px: pd.DataFrame, q: pd.DataFrame, p: P.Panel, cells: C.Cells, days: list[int], fin_of, univ: dict) -> dict:
    """G3: d 뒤 자료(시세는 d−1 뒤, 재무는 d 이후 접수)를 잘라 낸 자료로 칸을 다시 만들어 이미 만든 칸과 같은지(실자료)."""
    same = tot = 0
    codes = p.codes.astype(str)
    for d in days:
        t_prev, t_d = p.dates[d - 1], p.dates[d]
        pt = P.Panel.build(px[px["date"] <= t_prev], traded_by="volume")
        ut = V.Universe(pt, **univ, drop=fin_of(pt.codes))
        qt = q[q["filed_date"] < t_d]
        tt = C.ttm_matrix(qt, pt)
        # 잘린 패널에는 d가 없다 → d−1까지로 칸을 만들 수 있게 한 줄 덧붙인다(값은 쓰지 않는다)
        n = len(pt.dates)
        ct = C.Cells(ut.mask, pt.mcap.to_numpy(), np.vstack([pt.adj.to_numpy(), pt.adj.to_numpy()[-1:]]), np.vstack([tt, tt[-1:]]))
        _, full_t, _ = ct.day(n, "cell")
        _, full, _ = cells.day(d, "cell")
        mt = dict(zip(pt.codes.astype(str), full_t))
        a = np.array([mt.get(c, -9) for c in codes])
        u = np.flatnonzero(cells.mask_fn(d - 1))
        tot += len(u)
        same += int((a[u] == full[u]).sum())
    share = same / tot if tot else None
    return {"검사한 날": len(days), "비교한 (종목, 날)": tot, "같은 비율": share, "pass": bool(share == 1.0)}


def monthly_car(c: pd.DataFrame) -> pd.Series:
    if not len(c):
        return pd.Series(dtype=float)
    m = c.groupby(c["entry"].dt.to_period("M"))["car"].mean()
    m.index = m.index.to_timestamp(how="end").normalize()
    return m


def car_stats(c: pd.DataFrame, net_of_cost: bool = False) -> dict:
    m = monthly_car(c)
    out = {"events": int(len(c)), "months": int(len(m)), "monthly_mean": float(m.mean()) if len(m) else None,
           "t": L.tstat_safe(m) if len(m) > 2 else None, "pooled_mean": float(c["car"].mean()) if len(c) else None,
           "se": float(m.std(ddof=1) / np.sqrt(len(m))) if len(m) > 1 else None}
    if len(c):
        cost = monthly_car(c.assign(car=[round_trip(t.year) for t in c["entry"]]))
        out["round_trip"] = float(cost.mean())
    return out


def conclusion_lines(a: dict) -> list[str]:
    """미리 적은 결론 틀(설계 #229) — 숫자가 있는 문장만 낸다. '비용' 문장은 K8_ABS 숫자가 있을 때만."""
    f = lambda v, d=2: "-" if v is None else f"{v * 100:+.{d}f}"  # noqa: E731
    out = []
    if a.get("A") is not None and a.get("C") is not None:
        s = (f"7차 장부(40슬롯)의 월 초과는 같은 시점 후보 대비 {f(a['A'])}%p, 같은 크기·이익수익률 칸 대비 {f(a['C'])}%p(t {a.get('tC') or 0:.1f})다. "
             f"같은 칸 맞수만 산 복제 바구니는 같은 시점 후보 대비 {f(a.get('R'))}%p(t {a.get('tR') or 0:.1f})였다.")
        if a["A"] > 0 and a["C"] <= 0.5 * a["A"] and (a.get("R") or -1) >= 0.5 * a["A"]:
            s += " 7차 초과의 절반 넘게가 같은 칸의 다른 종목에서도 나왔다."
        elif a["A"] > 0 and a["C"] > 0.5 * a["A"]:
            s += " 칸을 맞춰도 7차 초과의 절반 넘게가 남았다."
        out.append(s)
    if a.get("dose"):
        q = ", ".join(f(x) + "%" for x in a["dose"])
        out.append(f"서프라이즈 다섯 칸의 칸 대비 20일 초과(비용 전, 달별 평균)는 [{q}]이고, 5칸 − 1칸은 {f(a.get('d51'))}%(달별 t {a.get('t51') or 0:.1f})다 — "
                   f"미리 정한 단계성 기준 {'맞음' if a.get('dose_ok') else '틀림'}.")
    if a.get("down") is not None:
        out.append(f"그냥 들고 있기 cap이 내린 {a['n_down']}달의 월 초과는 {f(a['down'])}%p, 오른 {a['n_up']}달은 {f(a['up'])}%p다.")
    if a.get("abs_book") is not None and a.get("abs_cap") is not None:
        out.append(f"K8_CELL 장부는 비용·거래세를 낸 뒤 세후 연 {f(a['abs_book'], 1)}%, 그냥 들고 있기 cap은 연 {f(a['abs_cap'], 1)}%, eq는 연 {f(a.get('abs_eq'), 1)}%였다"
                   f"(슬리피지 2배에서 장부 연 {f(a.get('abs_book2'), 1)}%).")
    return out


def decision(stage: str, fails: list[str] | None = None, dsr: float | None = None) -> str:
    s = {"통과": "K8_CELL 한 줄을 2017-01~2019-11 검증에 올린다. 검증은 한 번만 잰다.",
         "D1 탈락": f"칸 대비 사건당 초과가 왕복 비용에 못 미쳤다(미달 조건: {', '.join(fails or [])}). 정기보고서 사건형 한국 실험은 과거 자료로 더 재지 않는다.",
         "탈락": f"K8_CELL은 개발 통과 조건을 넘지 못했다(미달 조건: {', '.join(fails or [])}). 검증에 올리지 않는다.",
         "불가": "판정 불가(이 표본으로는 비용 크기의 효과를 가릴 수 없다).",
         "관문": "판정 불가 — 관문 미달. 잠그지 않고 멈춘다.",
         "검증 통과": "검증 통과 — 그래도 모의투자 후보는 K8_MIX가 S&P 혼자보다 세후로 나을 때만이다.",
         "검증 반증": "검증에서 반증 — 정기보고서 사건형 한국 실험은 닫는다.",
         "검증 애매": "검증 애매 — 과거 자료로 더 재지 않는다."}[stage]
    return s + (f" 여러 번 시도(누적 {N_TRIALS})를 감안한 DSR은 {dsr:.2f}다." if dsr is not None else "")


def run_round(px: pd.DataFrame, fund_api: pd.DataFrame, fund_xbrl: pd.DataFrame, corp: pd.DataFrame, filings: list[dict],
              prelim, alive: set, conn, store=None, *, period: str, ids: set, sha: str, log=print) -> dict:
    import warnings
    warnings.filterwarnings("ignore", category=RuntimeWarning)
    from . import oneshot
    if period not in PERIODS:
        raise SystemExit("8차 period는 dev·valid")
    key = LOCKS[period]
    reason = os.environ.get("K8_RERUN") or (RERUN_REASON if "K8_RERUN" in ids and RERUN_REASON else None)
    if oneshot.taken(conn, key) and not reason:
        raise SystemExit(f"{key}: 이미 잠겨 있다 — 한 번만 잰다")
    prior = {}
    if period == "valid":
        prior = (store.get_json("kr/lab/k8/dev.json", None) if store is not None else None) or {}
        if not prior.get("promoted"):
            raise SystemExit("검증에 올라간 줄이 없다(kr/lab/k8/dev.json) — 검증을 돌리지 않는다")
    t0 = time.time()
    start, end, cut_ym = PERIODS[period]
    px = px.copy()
    px["date"] = pd.to_datetime(px["date"])
    cut = E1.cut_date(pd.DatetimeIndex(sorted(px["date"].unique())), cut_ym)
    px = px[px["date"] <= cut]
    p = P.Panel.build(px, traded_by="volume")
    fin_of = lambda codes: E6.is_fin(corp, codes).to_numpy()  # noqa: E731
    uni = V.Universe(p, **E1.UNIV, drop=fin_of(p.codes))
    ctx = L.book_ctx(p, uni)
    fx, fa = E7.split_sources(fund_api, fund_xbrl)
    fx, fa = fx[fx["filed_date"] <= cut], fa[fa["filed_date"] <= cut]
    cm = E7.corp_map(corp)
    ev_all = V.build_events(fx, fa, p, uni=uni, corp_of=cm, prelim=prelim)
    lo, hi = pd.Timestamp(start), pd.Timestamp(end)
    ev = ev_all[(ev_all["filed_date"] >= lo) & (ev_all["filed_date"] <= hi) & ev_all["in_universe"]].copy()
    n_days = len(p.dates)
    ev = ev[ev["sig_i"] + 6 + HOLD < n_days + HOLD]          # 체결일이 자료 안
    good = ev[ev["sue_mc"] >= TH_GOOD]
    q = C.quarter_table(fx, fa)
    ttm = C.ttm_matrix(q, p)
    cells = C.Cells(ctx.mask, ctx.mcap, ctx.A, ttm)
    peers = {s: C.Peers(cells, good, s) for s in ("cell", "size", "ey", "mom3")}
    meta = {"plan_issue": PLAN_ISSUE, "track": "kr", "round": 8, "period": period, "code_version": sha, "data_cut": str(cut.date()), "note": NOTE}
    extra: dict = {"누적 시도": N_TRIALS, "사건(구간·후보)": int(len(ev)), "좋은 사건": int(len(good))}

    start_i = int(np.searchsorted(p.dates.values, np.datetime64(lo), side="left"))
    end_i = L.book_end(p.dates, hi, HOLD)                  # 판정 #233 2번: 구간 끝 + 마지막 보유 20일에서 자른다(검증 구간 시장 수익을 보지 않게)
    first = int(good["sig_i"].min()) + 1 if len(good) else start_i
    allm = L.monthly(pd.Series(1.0, index=p.dates[start_i:end_i + 1])).index
    months = allm[allm >= p.dates[min(first, end_i)] + pd.offsets.MonthEnd(0)]

    def book(e, **kw):
        kw.setdefault("hold", HOLD)
        return L.slot_book(e, ctx, start_i=start_i, end_i=end_i, tax_by_year=TAX_BY_YEAR, gone_loss=kw.pop("gone_loss", GONE), **kw)

    # ---------------- 관문
    gates = {}
    if period == "dev":
        b7 = book(good, slots=40)
        m7 = E7.measure(b7, months)
        gates["G0 7차 재현"] = {"K7_D20(같은 시점 eq) 월 초과": m7["excess"], "기록": K7_D20_EXCESS,
                              "pass": bool(m7["excess"] is not None and abs(m7["excess"] - K7_D20_EXCESS) <= G0_TOL)}
    known = ttm_known(cells, good)
    by_y = known.groupby(good["filed_date"].dt.year).mean()
    gates["G1 칸 보유율"] = {"이익수익률 아는 좋은 사건": float(known.mean()) if len(known) else None,
                         "해마다": {int(y): round(float(v), 3) for y, v in by_y.items()}, "pass": bool(len(known) and known.mean() >= G1_NEED)}
    pc = peers["cell"]
    for ci, sig in zip(good["ci"].astype(int), good["sig_i"].astype(int)):
        pc(ci, sig + 1)
    med = float(np.median(pc.sizes)) if pc.sizes else 0.0
    fall = pc.fallback / pc.calls if pc.calls else 1.0
    gates["G2 맞수 수"] = {"중앙값": med, "크기 칸으로 내려간 비율": fall, "pass": bool(med >= G2_MED and fall <= G2_FALL)}
    rng = np.random.default_rng(229)
    cand_days = sorted(set((good["sig_i"].astype(int) + 1).tolist()))
    days = sorted(rng.choice(cand_days, size=min(G3_DAYS, len(cand_days)), replace=False).tolist()) if cand_days else []
    gates["G3 이음새·누수"] = g3_leak(px, q, p, cells, days, fin_of, E1.UNIV)
    gates["G1 사건 날짜(7차)"] = E7.g1_dates(ev, V.originals(filings))
    den = E7.filing_universe(filings, p, uni, cm, lo, hi)
    gates["G2 사건 보유율(7차)"], gates["G3 생존 편향(7차)"] = E7.g2_g3(den, ev, alive)
    extra["관문"] = gates
    log(f"관문: { {k: v.get('pass') for k, v in gates.items()} }")
    bad_g = [k for k, v in gates.items() if not v.get("pass")]
    if bad_g:
        con = decision("관문") + f" ({', '.join(bad_g)})"
        log(con)
        return {"md": table(period, [], extra, [con]), "json": {"meta": meta, "extra": extra, "conclusion": con}}

    # ---------------- 슬롯 수(사건표만)
    K = int(prior.get("K")) if period == "valid" and prior.get("K") else C.slot_rule(good, start_i, end_i)["K"]
    sr = C.slot_rule(good, start_i, end_i)
    sr["K(쓰는 값)"] = K
    close = p.close.to_numpy()
    one = [float(close[sig + 1, ci] > 1e8 / K) for ci, sig in zip(good["ci"].astype(int), good["sig_i"].astype(int)) if sig + 1 < n_days]
    sr["1주 값 > 1억/K 비율"] = float(np.mean(one)) if one else None
    extra["슬롯 규칙"] = sr
    log(f"슬롯 수 K = {K} ({sr})")

    # ---------------- 무작위 칸 대조 → 최소 검출 효과(수익보다 먼저)
    def rnd_pick(seed):
        r = np.random.default_rng(seed)
        return lambda ci, d: (lambda pp: pp[[r.integers(len(pp))]] if len(pp) else pp)(pc(ci, d))

    es, bk = [], []
    for s in range(N_RND):
        c = L.event_car(good, ctx, h=HOLD, bench=pc, pick=rnd_pick(s))
        es.append(monthly_car(c))
        b = book(good, slots=K, base="cell", peer_fn=pc, pick_fn=rnd_pick(10_000 + s))
        bk.append(float((L.monthly(b["nav"]) - L.monthly(b["nav_base"])).reindex(months).dropna().mean()))
    sd = float(pd.concat(es).std(ddof=1)) if es else float("nan")
    n_m = int(np.median([len(x) for x in es])) if es else 0
    mde = 2.8 * sd / np.sqrt(max(n_m, 1))
    rt = round_trip(lo.year)
    extra["최소 검출 효과"] = {"사건 연구 달별 sd": sd, "달 수": n_m, "mde": mde, "왕복 비용": rt,
                          "장부 무작위 95% 분위": float(np.quantile(bk, 0.95)) if bk else None}
    log(f"최소 검출 효과(사건 연구): 월 {mde * 100:.2f}% vs 왕복 비용 {rt * 100:.2f}%")
    power_ok = bool(mde <= rt)

    from .run import fresh_conn
    conn = fresh_conn(conn)                                   # 관문·대조 계산이 길어 처음 연결은 쉬다가 끊긴다(첫 실행 46816196945) — 잠그기 직전에 새로 연다
    oneshot.acquire(conn, key, plan=PLAN_ISSUE, period=period, sha=sha, reason=reason)   # 수익을 계산하기 **전에** 잠근다
    conn = fresh_conn(conn)

    # ---------------- 수익
    hold = L.hold_bench(ctx, start_i, end_i)
    hc = L.monthly(hold["cap"]).reindex(months)
    rows, A = [], {}

    def rowadd(k, **kv):
        rows.append({"id": k, "name": NAMES.get(k, k), **kv})

    c1 = L.event_car(good, ctx, h=HOLD, bench=pc)
    s1 = car_stats(c1)
    m1 = monthly_car(c1)
    b_cell = book(good, slots=K, base="cell", peer_fn=pc)
    mc = E7.measure(b_cell, months)
    ab = L.abs_report(b_cell, hold, months)
    b_c2 = book(good, slots=K, base="cell", peer_fn=pc, slip=SLIP2)
    b_g1 = book(good, slots=K, base="cell", peer_fn=pc, gone_loss=1.0)
    d3 = ab["장부 − 들고 있기 cap"]["mean"]
    d4a = L.abs_report(b_c2, hold, months)["장부 − 들고 있기 cap"]["mean"]
    d4b = L.abs_report(b_g1, hold, months)["장부 − 들고 있기 cap"]["mean"]
    crisis = E5.crisis_window(hc.dropna())
    m1c = E5.drop_crisis(m1, crisis) if crisis is not None else m1
    up = m1[m1.index.isin(hc[hc > 0].index)]
    rules = {}
    if period == "dev":
        mm = None
        try:
            mm = car_stats(L.event_car(good, ctx, h=HOLD, bench=peers["mom3"]))
        except Exception as e:  # noqa: BLE001
            log(f"K8_MOM3 오류: {type(e).__name__}")
        rules = {
            "D1 칸 대비 달별 평균 ≥ 왕복 비용·t 2.0": bool((s1["monthly_mean"] or -1) >= (s1.get("round_trip") or rt) and (s1["t"] or 0) >= T_D1),
            "D2 장부 > 무작위 95% 분위": bool(mc["excess"] is not None and extra["최소 검출 효과"]["장부 무작위 95% 분위"] is not None
                                       and mc["excess"] > extra["최소 검출 효과"]["장부 무작위 95% 분위"]),
            "D3 절대 세후 − 들고 있기 cap ≥ 0": bool(d3 is not None and d3 >= 0),
            "D4 슬리피지 2배·사라짐 −100%에서 ≥ 0": bool(d4a is not None and d4b is not None and d4a >= 0 and d4b >= 0),
            "D5 앞·뒤 절반 > 0": bool(m1[m1.index < HALF_SPLIT].mean() > 0 and m1[m1.index >= HALF_SPLIT].mean() > 0),
            "D6 위기 빼도·오른 달만 > 0": bool(len(m1c) and m1c.mean() > 0 and len(up) and up.mean() > 0),
            "D7 27칸도 ≥ 비용·t 1.65": bool(mm is not None and (mm["monthly_mean"] or -1) >= (mm.get("round_trip") or rt) and (mm["t"] or 0) >= T_MOM),
            "D8 최악 손실 3%p 넘게 깊지 않음": bool(ab["장부"]["mdd"] is not None and ab["그냥 들고 있기 cap"]["mdd"] is not None
                                          and ab["장부"]["mdd"] - ab["그냥 들고 있기 cap"]["mdd"] >= MDD_GAP),
            "D9 못 산 좋은 사건 ≤ 20%": bool(mc["missed"] is not None and mc["missed"] <= MISS_MAX)}
        extra["K8_MOM3"] = mm
    dsr = L.dsr_monthly(m1 - (s1.get("round_trip") or rt), N_TRIALS, 0.0) if len(m1) > 2 else None
    rowadd("K8_CELL", 사건연구=s1, 장부=_slim(mc), 절대=ab, D4=(d4a, d4b), 위기뺌=float(m1c.mean()) if len(m1c) else None,
           오른달=float(up.mean()) if len(up) else None, dsr=dsr, rules=rules)
    log(f"K8_CELL: 칸 대비 달별 {(s1['monthly_mean'] or 0) * 100:+.2f}% t {(s1['t'] or 0):.1f} · 장부 절대 − cap {(d3 or 0) * 100:+.2f}%p · 못 산 {mc['missed']}")
    A.update({"abs_book": ab["장부"]["cagr"], "abs_cap": ab["그냥 들고 있기 cap"]["cagr"], "abs_eq": ab["그냥 들고 있기 eq"]["cagr"],
              "abs_book2": L.abs_report(b_c2, hold, months)["장부"]["cagr"]})

    if period == "dev":
        # 풀어 보기·모양(보고 전용은 오류가 나도 기록을 막지 않는다)
        def guard(name, fn):
            try:
                return fn()
            except Exception as e:  # noqa: BLE001
                log(f"{name} 계산 실패(보고 전용): {type(e).__name__}: {str(e)[:100]}")
                extra.setdefault("보고 오류", {})[name] = f"{type(e).__name__}"
                return None

        def k7cell():
            out = {}
            for k, s in (("K8_K7CELL", "cell"), ("K8_SIZE", "size"), ("K8_EY", "ey")):
                m = E7.measure(book(good, slots=40, base="cell", peer_fn=peers[s]), months)
                out[k] = m
                rowadd(k, 장부=_slim(m))
            return out
        kc = guard("K8_K7CELL", k7cell) or {}
        rep = guard("K8_REPL", lambda: E7.measure(book(good, slots=40, pick_fn=pc), months))
        if rep:
            rowadd("K8_REPL", 장부=_slim(rep))
        A.update({"A": m7["excess"], "C": (kc.get("K8_K7CELL") or {}).get("excess"), "tC": (kc.get("K8_K7CELL") or {}).get("t"),
                  "R": (rep or {}).get("excess"), "tR": (rep or {}).get("t")})

        def dose(bench):
            ev_s = ev[ev["sue_mc"].notna()]
            b = np.digitize(ev_s["sue_mc"].to_numpy(), DOSE_EDGES, right=False)
            ms = {}
            for k in range(5):
                c = L.event_car(ev_s[b == k], ctx, h=HOLD, bench=bench)
                ms[k] = monthly_car(c)
            qv = [float(ms[k].mean()) if len(ms[k]) else None for k in range(5)]
            d51 = (ms[4] - ms[0]).dropna()
            ok = None not in qv
            rho = float(pd.Series(qv).rank().corr(pd.Series(range(5)), method="spearman")) if ok else None
            return {"칸": qv, "사건 수": [int((b == k).sum()) for k in range(5)], "5−1": float(d51.mean()) if len(d51) else None,
                    "t": L.tstat_safe(d51) if len(d51) > 2 else None, "rho": rho}
        dz = guard("K8_DOSE", lambda: dose(pc)) or {}
        dza = guard("K8_DOSE_ALL", lambda: dose(None)) or {}
        dose_ok = bool(dz.get("rho") is not None and dz["rho"] >= RHO_DOSE and (dz.get("t") or 0) >= T_DOSE)
        extra["K8_DOSE"], extra["K8_DOSE_ALL"] = dz, dza
        A.update({"dose": dz.get("칸") if dz.get("칸") and None not in dz["칸"] else None, "d51": dz.get("5−1"), "t51": dz.get("t"), "dose_ok": dose_ok})
        lag6 = guard("K8_LAG6C", lambda: car_stats(L.event_car(good, ctx, h=HOLD, lag=6, bench=pc)))
        lag_ok = bool(lag6 and (s1["monthly_mean"] or 0) > 0 and lag6["monthly_mean"] is not None and lag6["monthly_mean"] <= 0.5 * s1["monthly_mean"])
        extra["K8_LAG6C"] = {"신호+1": s1["monthly_mean"], "신호+6": (lag6 or {}).get("monthly_mean"), "맞음": lag_ok}
        pre = guard("K8_PRE20", lambda: car_stats(L.event_car(good, ctx, h=-HOLD, lag=-1, bench=lambda ci, d: pc(ci, d + 2))))
        extra["K8_PRE20"] = pre

        def updn():
            out = {}
            for k, b in (("K8_CELL", b_cell), ("K8_K7CELL", None)):
                if b is None:
                    b = book(good, slots=40, base="cell", peer_fn=pc)
                x = (L.monthly(b["nav"]) - L.monthly(b["nav_base"])).reindex(months)
                dn, upm = x[hc < 0].dropna(), x[hc > 0].dropna()
                out[k] = {"내린 달": int(len(dn)), "내린 달 초과": float(dn.mean()) if len(dn) else None,
                          "오른 달": int(len(upm)), "오른 달 초과": float(upm.mean()) if len(upm) else None}
            return out
        ud = guard("K8_UPDN", updn) or {}
        extra["K8_UPDN"] = ud
        if ud.get("K8_K7CELL"):
            x = ud["K8_K7CELL"]
            A.update({"down": x["내린 달 초과"], "up": x["오른 달 초과"], "n_down": x["내린 달"], "n_up": x["오른 달"]})
        extra["K8_K7CELL 절대"] = guard("K8_ABS(K7CELL)", lambda: L.abs_report(book(good, slots=40, base="cell", peer_fn=pc), hold, months))

    # ---------------- 목표(보고 전용)
    try:
        from .run import bench_sp500_krw
        sp = bench_sp500_krw(conn, p, list(p.month_ends())) if conn is not None else None
        if sp is not None:
            spc = E7.sp_calendar(sp).reindex(months)
            net = L.monthly(b_cell["nav"]).reindex(months)
            so, mix = E2.mix_sp(pd.Series(0.0, index=months), spc, w=1.0), E2.mix_sp(net, spc, w=MIX_W)
            extra["K8_MIX"] = {"S&P 혼자": so, "K8_MIX": mix, "목표": bool(mix["after_tax_cagr"] is not None and so["after_tax_cagr"] is not None
                                                                        and mix["after_tax_cagr"] >= so["after_tax_cagr"])}
    except Exception as e:  # noqa: BLE001
        extra["K8_MIX"] = {"오류(보고 전용)": f"{type(e).__name__}"}

    # ---------------- 결정
    promoted = []
    if period == "dev":
        fails = [k for k, v in rules.items() if not v]
        if not power_ok:
            dec = decision("불가", dsr=dsr)
        elif not fails:
            dec, promoted = decision("통과", dsr=dsr), ["K8_CELL"]
        elif not rules.get("D1 칸 대비 달별 평균 ≥ 왕복 비용·t 2.0"):
            dec = decision("D1 탈락", fails, dsr=dsr)
        else:
            dec = decision("탈락", fails, dsr=dsr)
    else:
        x, se, t = s1["monthly_mean"], s1.get("se") or 0.0, s1.get("t") or 0.0
        rtv = s1.get("round_trip") or rt
        if x is not None and x >= rtv and t >= T_VALID and (d3 or -1) >= 0 and (d4a or -1) >= 0 and (d4b or -1) >= 0 \
                and ab["장부"]["mdd"] - ab["그냥 들고 있기 cap"]["mdd"] >= MDD_GAP:
            dec = decision("검증 통과", dsr=dsr)
        elif x is not None and x + 1.28 * se < rtv:
            dec = decision("검증 반증", dsr=dsr)
        else:
            dec = decision("검증 애매", dsr=dsr)
    lines = conclusion_lines(A) + [dec]
    extra["검증에 올림"] = promoted
    extra["소요"] = f"{time.time() - t0:.0f}초"
    for s_ in lines:
        log(s_)
    if store is not None:
        store.put_json(f"kr/lab/k8/{period}.json", {"promoted": promoted, "K": K, "conclusion": lines, "sha": sha})
    if conn is not None:
        from quant.forecast.run import _plain
        from quant.lab.registry import DbRegistry, Experiment
        reg = DbRegistry(conn)
        for r in rows:
            reg.add(Experiment(r["id"], r["name"], {"plan": PLAN_ISSUE, "track": "kr", "round": 8}, period, str(p.dates[-1].date()), sha,
                               _plain({a: v for a, v in r.items()} | {"conclusion": lines}), False))
        conn.commit()
    return {"md": table(period, rows, extra, lines), "json": {"meta": meta, "rows": rows, "extra": extra, "conclusion": lines}}


def _slim(m: dict) -> dict:
    return {k: v for k, v in m.items() if not k.startswith("_")}


def table(period: str, rows: list[dict], extra: dict, lines: list[str]) -> str:
    md = [f"# 한국 8차 — 사건 흐름 vs 싼 소형주 ({period}, 설계 #{PLAN_ISSUE})", "", NOTE, "", "## 0. 관문", ""]
    for k, v in (extra.get("관문") or {}).items():
        md.append(f"- {k}: {'통과' if v.get('pass') else '미달'} — {', '.join(f'{a}: {b}' for a, b in v.items() if a != 'pass')}")
    for k in ("슬롯 규칙", "최소 검출 효과"):
        if extra.get(k):
            md.append(f"- {k}: {extra[k]}")
    if rows:
        md += ["", "## 1. 줄", ""]
        for r in rows:
            md.append(f"- **{r['id']}** {r['name']}: " + ", ".join(f"{a}: {b}" for a, b in r.items() if a not in ("id", "name")))
    for k in ("K8_MOM3", "K8_DOSE", "K8_DOSE_ALL", "K8_LAG6C", "K8_PRE20", "K8_UPDN", "K8_K7CELL 절대", "K8_MIX", "보고 오류"):
        if extra.get(k) is not None:
            md.append(f"- {k}: {extra[k]}")
    md += ["", "## 미리 적은 결론", ""] + [f"- {s}" for s in lines] + ["", "확인 구간·봉인(신호 2025-07~)은 열지 않는다. 각 구간은 한 번만 잰다."]
    return "\n".join(md) + "\n"
