"""한국 9차(설계 #235): 잠정실적(공정공시) 공시일을 사건으로 — 날짜만 쓰는 1단계. 주문 코드 없음.

잠정실적이 나온 날(f) 시장이 칸 맞수보다 +3% 넘게 반응한 종목(f−1 → f+1 종가)을 f+2 종가에 사서 20일(또는 60일) 들면,
비용 뒤에도, 그리고 S&P 원화 세후를 메울 만큼 더 버는가? 나쁜 사건 빼기(K9_X*)는 시도가 아니라 위험 메모로만 낸다.

돌리기 전 문턱(설계): 장부가 그냥 들고 있기 cap보다 연 9.3%p 더 벌어야 S&P 원화 세후와 비긴다 →
사건 하나의 비용 전 크기 g* = 0.63% + 9.3% ÷ (1년 회전 수 × 슬롯이 찬 비율 u). u는 수익 없이 미리 굴려 잠그기 전에 적는다.

순서: 관문 G0~G5 → 무작위 칸 대조 200개(G6 최소 검출 효과, 보고 시즌 묶음) → g* → `oneshot.acquire`(K9_DEV·K9_VALID) → 수익 → 미리 적은 결론 틀.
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

PLAN_ISSUE: int | None = 235
# 판정 #243 2번(사람 승인 2026-12-02): K9_UP 한 줄만, G6 잣대를 왕복 비용 대신 g*(20일, 수익 없이 굴린 u)로 바꿔 한 번 더 돈다.
# 시도는 +1만(누적 363). K9_UP60·K9_DN은 이번에 재지 않는다.
PREV_TRIALS, ROUND_TRIALS, RERUNS = 362, 1, 0
N_TRIALS = PREV_TRIALS + ROUND_TRIALS * (1 + RERUNS)   # 365
RERUN_REASON = ""
TH_UP, TH_DN, LAG, GAP, COST_RT = 0.03, -0.03, 2, 0.093, 0.0063
HOLDS = (20,)                                       # 승인된 다시 돌기는 20일 한 줄(설계 #235의 60일 줄은 재지 않는다)
G6_REF = "g*"                                       # 최소 검출 효과를 g*(20일)와 비교(설계 원안은 왕복 비용 0.63%)
GONE, SLIP2 = 0.5, 0.0030
TAX_BY_YEAR = E5.TAX_BY_YEAR
PERIODS = {"dev": ("2012-01-01", "2016-12-31", "2017-04"), "valid": ("2017-01-01", "2019-11-30", "2020-03")}
LOCKS = {"dev": "K9_DEV", "valid": "K9_VALID"}
HALF_SPLIT = pd.Timestamp("2015-01-01")
K7_D20_EXCESS, G0_TOL = 0.00369, 0.00005
G1_SHARE, G2_GAP, G3_N, G4_MED, G4_FALL, G5_UP, G5_SEASONS = 0.70, 0.10, 50, 15, 0.10, 300, 20
T_D1, T_D3, T_VALID = 2.0, 2.0, 1.65
MDD_GAP, MISS_MAX, MEMO_MDD = -0.03, 0.20, 0.005
N_RND = 200
# 맞수 규칙(판정 #238 1번): 수익 없이 맞수 수(G4)만 보고 고른다. 순서는 재기 전에 정했다(LAB_RESULTS) —
# ① 맞수 제외를 반응 창 [f−1, f+1]에 잠정실적을 낸 종목으로 좁히기(체결일 d=f+2 기준 3거래일) → G4 통과면 이것
# ② 칸 3×3(크기3×이익수익률3), 제외는 원래대로 20일 → ①이 미달이고 이것이 통과면 이것
# ③ 둘 다 미달이면: 원래 칸·제외, 크기 칸 대체를 허용하되 '칸'과 '크기 칸만' 결과를 나란히 낸다(G4 대체 비율 문턱 없이 숫자만 보고)
PEER_RULES = {"①제외3일": {"scheme": "cell", "excl_days": 3}, "②칸3x3": {"scheme": "cell3", "excl_days": 20},
              "③원래(크기 칸 대체 허용)": {"scheme": "cell", "excl_days": 20}}
PEER_RULE: str | None = "①제외3일"                  # 탐침 46829946845: ① 중앙값 21·대체 9.0% → 미리 정한 순서대로 ①
NOTE = E7.NOTE + " · 잠정실적은 공시 날짜만(시각·숫자 없음) · 체결 f+2 종가"


def slot_k(ev: pd.DataFrame, start_i: int, end_i: int, hold: int) -> dict:
    """K = 보유 창 안 동시 UP 사건 수의 95% 분위를 10 단위로 올림, [40, 200](사건표만)."""
    return C.slot_rule(ev, start_i, end_i, hold=hold, lag=1)


def g1_years(prelim: tuple[set, dict]) -> dict:
    """G1: 해마다 잠정실적 사건 수(회사마다 56일 = 대략 40거래일 안 중복은 하나로) — 2012~2016 각 해 ≥ 2012~2019 중앙값의 70%. 시세 없이 센다."""
    cnt = {y: 0 for y in range(2012, 2020)}
    for ds in prelim[1].values():
        last = None
        for d in pd.to_datetime(ds):
            if last is not None and (d - last).days < 56:
                continue
            last = d
            if d.year in cnt:
                cnt[d.year] += 1
    med = float(np.median(list(cnt.values())))
    ok = all(cnt[y] >= G1_SHARE * med for y in range(2012, 2017))
    return {"해마다": cnt, "중앙값(2012~2019)": med, "pass": bool(ok)}


def g2_survive(ev: pd.DataFrame, p: P.Panel, uni: V.Universe, alive: set, lo, hi) -> dict:
    """G2: 후보 회사-해 가운데 잠정실적이 한 번이라도 있는 비율 — 사라진 쪽과 살아남은 쪽 차이 ≤ 10%p."""
    codes = p.codes.astype(str)
    me = [t for t in p.month_ends() if lo <= t <= hi]
    cy = set()
    for t in me:
        for c in codes[uni.mask(p.dates.get_loc(t))]:
            cy.add((c, t.year))
    have = {(c, pd.Timestamp(p.dates[f]).year) for c, f in zip(ev["code"], ev["f"])}
    df = pd.DataFrame(sorted(cy), columns=["code", "year"])
    df["has"] = [(c, y) in have for c, y in zip(df["code"], df["year"])]
    live = df["code"].isin(alive)
    a = float(df.loc[live, "has"].mean()) if live.any() else None
    g = float(df.loc[~live, "has"].mean()) if (~live).any() else None
    d = (a - g) if a is not None and g is not None else None
    return {"살아남은 쪽": a, "사라진 쪽": g, "차이": d, "회사-해": int(len(df)), "pass": bool(d is None or abs(d) <= G2_GAP)}


def g3_leak(px: pd.DataFrame, q: pd.DataFrame, p: P.Panel, ev: pd.DataFrame, react: np.ndarray, sample: list[int], fin_of, univ: dict,
            excl: pd.DataFrame, rule: dict | None = None) -> dict:
    """G3: f+1 종가 뒤 시세(재무는 f+2 이후 접수)를 지운 자료로 반응·칸을 다시 계산해 같은지(실자료)."""
    same = tot = 0
    for k in sample:
        f, code = int(ev["f"].iloc[k]), str(ev["code"].iloc[k])
        pt = P.Panel.build(px[px["date"] <= p.dates[f + 1]], traded_by="volume")
        ut = V.Universe(pt, **univ, drop=fin_of(pt.codes))
        tt = C.ttm_matrix(q[q["filed_date"] < p.dates[f + 2]], pt)
        cit = {c: j for j, c in enumerate(pt.codes.astype(str))}
        ex = excl[excl["code"].isin(cit)].assign(ci=lambda d: d["code"].map(cit), sig_i=lambda d: d["f"])
        ex = ex[ex["f"] <= f + 1]
        lst = (pt.listed if pt.listed is not None else pt.traded).to_numpy(dtype=bool)
        n = len(pt.dates)
        last = np.where(lst.any(axis=0), n - 1 - np.argmax(lst[::-1], axis=0), -1)
        gone = np.where((last >= 0) & (last + 20 < n), last + 20, 10 ** 9)
        cells = C.Cells(ut.mask, pt.mcap.to_numpy(), pt.adj.to_numpy(), tt)
        rule = rule or {"scheme": "cell", "excl_days": C.EXCL_DAYS}
        pe = C.Peers(cells, ex[["ci", "sig_i"]], rule["scheme"], excl_days=rule["excl_days"])   # 본 계산과 같은 맞수 규칙(46831737518에서 빠뜨림)
        one = pd.DataFrame({"ci": [cit[code]], "f": [f]})
        r = V.reaction(one, pt.adj.to_numpy(), gone, pe)[0]
        tot += 1
        same += int(np.isclose(r, react[k], rtol=1e-9, atol=1e-12) or (np.isnan(r) and np.isnan(react[k])))
    share = same / tot if tot else None
    return {"검사한 사건": tot, "같은 비율": share, "pass": bool(share == 1.0)}


def season_series(c: pd.DataFrame) -> pd.Series:
    if not len(c):
        return pd.Series(dtype=float)
    return c.groupby(c["entry"].dt.to_period("Q"))["car"].mean()


def conclusion(code: str, **kv) -> str:
    return {"관문": "판정 불가 — 관문 미달. 잠그지 않고 멈춘다.",
            "G6": "잴 힘 없음 — 숫자 받기 보류, 장부만.",
            "D1": "잠정실적 반응 흐름은 S&P를 메울 크기가 아니다. 한국 사건형은 과거 자료로 더 재지 않는다.",
            "탈락": f"개발 통과 조건 미달({kv.get('fails')}). 검증에 올리지 않는다.",
            "D9": "판정 불가 — 무작위 대조가 0 근처가 아니다(측정을 믿을 수 없다).",
            "통과": f"개발 통과 — {kv.get('line')} 한 줄을 2017-01~2019-11 검증에 올린다. 검증은 한 번만 잰다.",
            "검증 통과": "검증 통과 — 주문 없는 장부 후보로만 올린다(사람 결정). 실돈 후보가 아니다.",
            "검증 미달": f"검증 미달({kv.get('fails')}). 닫는다."}[code]


def run_round(px: pd.DataFrame, fund_api: pd.DataFrame, fund_xbrl: pd.DataFrame, corp: pd.DataFrame, filings: list[dict],
              prelim, alive: set, conn, store=None, *, period: str, ids: set, sha: str, log=print) -> dict:
    import warnings
    warnings.filterwarnings("ignore", category=RuntimeWarning)
    from . import oneshot
    if period not in PERIODS:
        raise SystemExit("9차 period는 dev·valid")
    key = LOCKS[period]
    reason = os.environ.get("K9_RERUN") or (RERUN_REASON if "K9_RERUN" in ids and RERUN_REASON else None)
    if oneshot.taken(conn, key) and not reason:
        raise SystemExit(f"{key}: 이미 잠겨 있다 — 한 번만 잰다")
    prior = {}
    if period == "valid":
        prior = (store.get_json("kr/lab/k9/dev.json", None) if store is not None else None) or {}
        if not prior.get("promoted"):
            raise SystemExit("검증에 올라간 줄이 없다(kr/lab/k9/dev.json) — 검증을 돌리지 않는다")
    t0 = time.time()
    start, end, cut_ym = PERIODS[period]
    px = px.copy()
    px["date"] = pd.to_datetime(px["date"])
    cut = E1.cut_date(pd.DatetimeIndex(sorted(px["date"].unique())), cut_ym)
    first_seen = px.groupby(px["code"].astype(str))["date"].min().to_dict()   # '종목코드 없음'을 가르는 데만 쓴다(판정 #243 3번) — 날짜 말고 값은 안 본다
    px = px[px["date"] <= cut]
    p = P.Panel.build(px, traded_by="volume")
    fin_of = lambda codes: E6.is_fin(corp, codes).to_numpy()  # noqa: E731
    uni = V.Universe(p, **E1.UNIV, drop=fin_of(p.codes))
    ctx = L.book_ctx(p, uni)
    fx, fa = E7.split_sources(fund_api, fund_xbrl)
    fx, fa = fx[fx["filed_date"] <= cut], fa[fa["filed_date"] <= cut]
    cm = E7.corp_map(corp)
    per_all = V.build_events(fx, fa, p, uni=uni, corp_of=cm, prelim=None)
    lo, hi = pd.Timestamp(start), pd.Timestamp(end)
    n_days = len(p.dates)
    pe_all, cnt = V.prelim_events(prelim, cm, p, uni, per_all, first_seen=first_seen)
    ev = pe_all[(pe_all["filed"] >= lo) & (pe_all["filed"] <= hi)].reset_index(drop=True)
    q = C.quarter_table(fx, fa)
    ttm = C.ttm_matrix(q, p)
    cells = C.Cells(ctx.mask, ctx.mcap, ctx.A, ttm)
    excl = pe_all[["ci", "sig_i"]].assign(sig_i=pe_all["f"])
    if "K9_G4PROBE" in ids:                                  # 맞수 수만 센다 — 반응·수익을 계산하지 않고, 잠그지 않는다
        out = {}
        for nm, r in PEER_RULES.items():
            pr = C.Peers(cells, excl, r["scheme"], excl_days=r["excl_days"])
            for ci, f, fd in zip(pe_all["ci"].astype(int), pe_all["f"].astype(int), pe_all["filed"]):
                if lo <= fd <= hi:
                    pr(ci, f + 2)
            out[nm] = {"중앙값": float(np.median(pr.sizes)) if pr.sizes else 0.0, "크기 칸으로 내려간 비율": pr.fallback / pr.calls if pr.calls else None,
                       "사건": pr.calls, "G4": bool(pr.sizes and np.median(pr.sizes) >= G4_MED and pr.fallback / pr.calls <= G4_FALL)}
        log(f"G4 탐침(수익 없음): {out}")
        return {"md": table(period, {"G4 탐침": out, "잠정실적 걸러내기": cnt}, ["맞수 수만 센 탐침 — 잠그지 않음, 수익 계산 없음"]),
                "json": {"meta": {"plan_issue": PLAN_ISSUE, "probe": "G4"}, "extra": {"G4 탐침": out, "잠정실적 걸러내기": cnt}}}
    if PEER_RULE is None:
        raise SystemExit("맞수 규칙(PEER_RULE)을 먼저 정한다 — ids에 K9_G4PROBE로 맞수 수만 세고, 미리 정한 순서대로 고른다(판정 #238)")
    rule = PEER_RULES[PEER_RULE]
    peers = C.Peers(cells, excl, rule["scheme"], excl_days=rule["excl_days"])
    peers_size = C.Peers(cells, excl, "size", excl_days=rule["excl_days"]) if PEER_RULE.startswith("③") else None
    react = V.reaction(ev, ctx.A, ctx.gone_day, peers)
    ev["react"] = react
    up, dn = ev[ev["react"] >= TH_UP], ev[ev["react"] <= TH_DN]
    meta = {"plan_issue": PLAN_ISSUE, "track": "kr", "round": 9, "period": period, "code_version": sha, "data_cut": str(cut.date()), "note": NOTE}
    extra: dict = {"누적 시도": PREV_TRIALS, "잠정실적 걸러내기": cnt, "사건(구간·후보)": int(len(ev)), "UP": int(len(up)), "DN": int(len(dn))}
    start_i = int(np.searchsorted(p.dates.values, np.datetime64(lo), side="left"))

    # ---------------- 관문
    gates = {}
    if period == "dev":
        evp = per_all[(per_all["filed_date"] >= lo) & (per_all["filed_date"] <= hi) & per_all["in_universe"]]
        good7 = evp[evp["sue_mc"] >= 0.010]
        first = int(good7["sig_i"].min()) + 1
        allm = L.monthly(pd.Series(1.0, index=p.dates[start_i:])).index
        m7m = allm[allm >= p.dates[first] + pd.offsets.MonthEnd(0)]
        b7 = L.slot_book(good7, ctx, hold=20, start_i=start_i, end_i=n_days - 1, slots=40, tax_by_year=TAX_BY_YEAR, gone_loss=GONE)
        x7 = E7.measure(b7, m7m)["excess"]
        gates["G0 7차 재현"] = {"K7_D20": x7, "기록": K7_D20_EXCESS, "pass": bool(x7 is not None and abs(x7 - K7_D20_EXCESS) <= G0_TOL)}
        gates["G1 연도별 보유"] = g1_years(prelim)
    gates["G2 생존 편향"] = g2_survive(ev, p, uni, alive, lo, hi)
    rng = np.random.default_rng(235)
    smp = sorted(rng.choice(len(ev), size=min(G3_N, len(ev)), replace=False).tolist()) if len(ev) else []
    gates["G3 누수"] = g3_leak(px, q, p, ev, react, smp, fin_of, E1.UNIV, pe_all[["code", "f"]], rule)
    gates["G4 맞수"] = {"중앙값": float(np.median(peers.sizes)) if peers.sizes else 0.0,
                      "크기 칸으로 내려간 비율": peers.fallback / peers.calls if peers.calls else 1.0}
    gates["G4 맞수"]["규칙"] = PEER_RULE
    gates["G4 맞수"]["pass"] = bool(gates["G4 맞수"]["중앙값"] >= G4_MED and
                                  (PEER_RULE.startswith("③") or gates["G4 맞수"]["크기 칸으로 내려간 비율"] <= G4_FALL))   # ③은 대체 비율을 숫자로만 낸다
    seasons_up = up["filed"].dt.to_period("Q").nunique() if len(up) else 0
    n_seasons = len(pd.period_range(lo, hi, freq="Q"))
    gates["G5 표본"] = {"UP 사건": int(len(up)), "UP 있는 시즌": int(seasons_up), "시즌": n_seasons,
                      "pass": bool(len(up) >= (G5_UP if period == "dev" else 1) and seasons_up >= min(G5_SEASONS, n_seasons))}   # 모든 시즌에 UP 사건
    extra["관문"] = gates
    log(f"관문: { {k: v.get('pass') for k, v in gates.items()} } · 잠정실적 {cnt} · UP {len(up)} · DN {len(dn)}")
    bad = [k for k, v in gates.items() if not v.get("pass")]
    if bad:
        con = conclusion("관문") + f" ({', '.join(bad)})"
        log(con)
        return {"md": table(period, extra, [con]), "json": {"meta": meta, "extra": extra, "conclusion": con}}

    # ---------------- G6 최소 검출 효과(무작위 칸 대조, 보고 시즌 묶음) — 수익보다 먼저
    def rnd_pick(seed):
        r = np.random.default_rng(seed)
        return lambda ci, d: (lambda pp: pp[[r.integers(len(pp))]] if len(pp) else pp)(peers(ci, d))
    ss = []
    for s in range(N_RND):
        ss.append(season_series(L.event_car(up, ctx, h=HOLDS[0], lag=1, bench=peers, pick=rnd_pick(s))))
    allss = pd.concat(ss) if ss else pd.Series(dtype=float)
    sd = float(allss.std(ddof=1)) if len(allss) > 1 else float("nan")
    mde = 2.8 * sd / np.sqrt(n_seasons)
    avg = pd.concat(ss, axis=1).mean(axis=1) if ss else pd.Series(dtype=float)
    t_rnd = L.tstat_safe(avg) if len(avg) > 2 else None
    # ---------------- g*(수익 없이)
    ks, gs = {}, {}
    for h in HOLDS:
        end_h = L.book_end(p.dates, hi, h, lag=LAG)
        k = int(prior.get(f"K{h}")) if period == "valid" and prior.get(f"K{h}") else slot_k(up, start_i, end_h, h)["K"]
        occ = L.occupancy(up, ctx, hold=h, slots=k, start_i=start_i, end_i=end_h, order_col="react")
        ks[h], gs[h] = k, L.g_star(occ["u"], h, GAP, COST_RT)
        extra[f"슬롯·g*({h}일)"] = {"K": k, **occ, "g*": gs[h]}
        log(f"{h}일: K {k} · 슬롯 찬 비율 u {occ['u']:.2f} · g* {gs[h] * 100:.2f}%")


    ref = gs[HOLDS[0]] if G6_REF == "g*" else COST_RT
    extra["G6 최소 검출 효과"] = {"시즌 sd": sd, "시즌": n_seasons, "mde": mde, "잣대": G6_REF, "잣대 값": ref, "왕복 비용": COST_RT, "무작위 시즌 평균 t": t_rnd}
    log(f"G6: 최소 검출 효과 {mde * 100:.2f}% (시즌 {n_seasons}, sd {sd * 100:.2f}%) vs {G6_REF} {ref * 100:.2f}%")
    if not mde <= ref:
        con = conclusion("G6")
        log(con)
        return {"md": table(period, extra, [con]), "json": {"meta": meta, "extra": extra, "conclusion": con}}

    from .run import fresh_conn
    conn = fresh_conn(conn)
    oneshot.acquire(conn, key, plan=PLAN_ISSUE, period=period, sha=sha, reason=reason)   # 수익을 계산하기 **전에** 잠근다
    extra["누적 시도"] = N_TRIALS                             # 잠근 뒤에야 이번 라운드 시도를 더한다
    conn = fresh_conn(conn)

    # ---------------- 수익
    sp = None
    try:
        from .run import bench_sp500_krw
        sp = E7.sp_calendar(bench_sp500_krw(conn, p, list(p.month_ends()))) if conn is not None else None
    except Exception as e:  # noqa: BLE001
        log(f"S&P 읽기 실패(보고 전용 아님 — D2를 못 잰다): {type(e).__name__}")

    def line(h, entry_lag=1, slip=None, gone=GONE):
        end_h = L.book_end(p.dates, hi, h, lag=LAG + entry_lag - 1)
        b = L.slot_book(up, ctx, hold=h, start_i=start_i, end_i=end_h, slots=ks[h], entry_lag=entry_lag, order_col="react",
                        slip=slip, tax_by_year=TAX_BY_YEAR, gone_loss=gone)
        hb = L.hold_bench(ctx, start_i, end_h)
        allm = L.monthly(b["nav"]).index
        first = p.dates[int(up["sig_i"].min()) + entry_lag] + pd.offsets.MonthEnd(0)
        months = allm[allm >= first]
        return b, hb, months, L.abs_report(b, hb, months)

    res, rules_all, decided = {}, {}, None
    for h in HOLDS:
        name = "K9_UP" if h == 20 else "K9_UP60"
        c = L.event_car(up, ctx, h=h, lag=1, bench=peers)
        st = L.season_stats(c, cost=COST_RT)
        b, hb, months, ab = line(h)
        diff = (L.monthly(b["nav"]) - L.monthly(hb["eq"])).reindex(months).dropna()
        hc = L.monthly(hb["cap"]).reindex(months)
        dn_m, up_m = diff[hc.reindex(diff.index) < 0], diff[hc.reindex(diff.index) > 0]
        crisis = E5.crisis_window(hc.dropna())
        dc = E5.drop_crisis(diff, crisis) if crisis is not None else diff
        stress = {}
        for nm, kw in (("슬리피지 2배", {"slip": SLIP2}), ("사라짐 −100%", {"gone": 1.0}), ("체결 f+3", {"entry_lag": 2})):
            try:
                stress[nm] = line(h, **kw)[3]["장부 − 들고 있기 eq"]["mean"]
            except Exception as e:  # noqa: BLE001
                stress[nm] = None
                log(f"{name} 스트레스 {nm} 오류: {type(e).__name__}")
        spc = sp.reindex(months) if sp is not None else None
        sp_only = E2.mix_sp(pd.Series(0.0, index=months), spc, w=1.0) if spc is not None else None
        book_after = E2.mix_sp(L.monthly(b["nav"]).reindex(months), spc, w=0.0) if spc is not None else None
        mix = E2.mix_sp(L.monthly(b["nav"]).reindex(months), spc, w=0.80) if spc is not None else None
        missed = (b["n"]["슬롯 부족"] + b["n"]["상한가·거래 없음"]) / b["n"]["사건"] if b["n"]["사건"] else None
        rules = {
            "D1 시즌 평균 ≥ g*·t 2": bool((st["mean"] or -1) >= gs[h] and (st["t"] or 0) >= T_D1),
            "D2 장부 절대 세후 ≥ S&P 원화 세후": bool(book_after is not None and sp_only is not None and book_after.get("after_tax_cagr") is not None
                                              and sp_only.get("after_tax_cagr") is not None and book_after["after_tax_cagr"] >= sp_only["after_tax_cagr"]),
            "D3 장부 − 들고 있기 eq t 2": bool((ab["장부 − 들고 있기 eq"]["t"] or 0) >= T_D3),
            "D4 스트레스 셋 모두 > 0": bool(all(v is not None and v > 0 for v in stress.values())),
            "D5 내린·오른 달 ≥ 0·위기 빼도 > 0": bool(len(dn_m) and dn_m.mean() >= 0 and len(up_m) and up_m.mean() >= 0 and len(dc) and dc.mean() > 0),
            "D6 앞·뒤 절반 > 0": bool(diff[diff.index < HALF_SPLIT].mean() > 0 and diff[diff.index >= HALF_SPLIT].mean() > 0)
            if period == "dev" else True,
            "D7 못 산 UP ≤ 20%": bool(missed is not None and missed <= MISS_MAX),
            "D8 최악 손실 eq보다 3%p 넘게 깊지 않음": bool(ab["장부"]["mdd"] is not None and ab["그냥 들고 있기 eq"]["mdd"] is not None
                                                 and ab["장부"]["mdd"] - ab["그냥 들고 있기 eq"]["mdd"] >= MDD_GAP),
            "D9 무작위 대조 |t| < 2": bool(t_rnd is None or abs(t_rnd) < 2),
        }
        rules_all[name] = rules
        res[name] = {"장부 끝 겹침": L.overlap_note(p.dates, hi, L.book_end(p.dates, hi, h, lag=LAG)), "사건 연구(시즌)": st, "g*": gs[h], "절대": ab, "내린 달": float(dn_m.mean()) if len(dn_m) else None,
                     "오른 달": float(up_m.mean()) if len(up_m) else None, "위기 빼면": float(dc.mean()) if len(dc) else None,
                     "스트레스(장부 − eq)": stress, "못 산 비율": missed, "S&P 혼자": sp_only, "장부 세후": book_after, "K9_MIX": mix,
                     "체결 진단": b["liq"], "dsr": L.dsr_monthly(diff, N_TRIALS, 0.0) if len(diff) > 2 else None, "rules": rules}
        log(f"{name}: 시즌 평균 {(st['mean'] or 0) * 100:+.2f}% (t {(st['t'] or 0):.1f}) vs g* {gs[h] * 100:.2f}% · 장부 연 {(ab['장부']['cagr'] or 0) * 100:+.1f}% "
            f"· 들고 있기 eq {(ab['그냥 들고 있기 eq']['cagr'] or 0) * 100:+.1f}% · 못 산 {missed}")

    if period == "dev":
        def guard(nm, fn):
            try:
                return fn()
            except Exception as e:  # noqa: BLE001
                log(f"{nm} 계산 실패(보고 전용): {type(e).__name__}: {str(e)[:100]}")
                return {"오류": type(e).__name__}
        if ROUND_TRIALS >= 3:                                # K9_DN은 시도 줄 — 승인된 한 줄 다시 돌기에서는 재지 않는다
            dn_st = guard("K9_DN", lambda: L.season_stats(L.event_car(dn, ctx, h=20, lag=1, bench=peers)))
            extra["K9_DN"] = {**dn_st, "맞음": bool((dn_st.get("mean") or 0) <= -0.010 and (dn_st.get("t") or 0) <= -2)}
        extra["K9_UP 들고 있기 cap 대비(보고)"] = guard("K9_UP_CAP", lambda: {h: L.season_stats(L.event_car(up, ctx, h=h, lag=1, bench="cap"), cost=COST_RT)
                                                                          for h in HOLDS})
        if peers_size is not None:
            extra["K9_UP 크기 칸만(보고, ③)"] = guard("K9_UP_SIZE", lambda: {h: L.season_stats(L.event_car(up, ctx, h=h, lag=1, bench=peers_size), cost=COST_RT)
                                                                       for h in HOLDS})
        extra["K9_ALL"] = guard("K9_ALL", lambda: L.season_stats(L.event_car(ev, ctx, h=20, lag=1, bench=peers), cost=COST_RT))
        lag6 = guard("K9_LAG6", lambda: L.season_stats(L.event_car(up, ctx, h=20, lag=5, bench=peers)))
        extra["K9_LAG6"] = {**lag6, "맞음": bool(lag6.get("mean") is not None and res["K9_UP"]["사건 연구(시즌)"]["mean"] is not None
                                               and lag6["mean"] < res["K9_UP"]["사건 연구(시즌)"]["mean"])}
        extra["K9_PRE20"] = guard("K9_PRE20", lambda: L.season_stats(L.event_car(up, ctx, h=-20, lag=-2, bench=lambda ci, d: peers(ci, d + 3))))

        def after():
            evp = per_all[per_all["in_universe"]]
            rows = []
            for ci, f in zip(up["ci"].astype(int), up["f"].astype(int)):
                nx = evp[(evp["ci"] == ci) & (evp["sig_i"] > f + 1) & (evp["sig_i"] <= f + 70)]
                if len(nx):
                    rows.append((ci, int(nx["sig_i"].min())))
            a = pd.DataFrame(rows, columns=["ci", "sig_i"])
            s = L.season_stats(L.event_car(a, ctx, h=20, lag=1, bench=peers))
            return {**s, "꼬리": bool(s.get("mean") is not None and abs(s["mean"]) < 0.003)}
        extra["K9_AFTER"] = guard("K9_AFTER", after)

        def memo():
            end_m = L.book_end(p.dates, hi, 20, lag=LAG)
            evp = per_all[(per_all["filed_date"] >= lo) & (per_all["filed_date"] <= hi) & per_all["in_universe"]]
            bad7 = evp[evp["sue_mc"] <= -0.010]
            hb = L.hold_bench(ctx, start_i, end_m)
            out = {}
            for nm, evx, base, lagx in (("K9_XCAP", bad7, "cap", 1), ("K9_XEQ", bad7, "eq", 1), ("K9_XPRE", dn, "cap", 1)):
                x = L.exclusion_hold(ctx, evx, base=base, days=20, start_i=start_i, end_i=end_m, entry_lag=lagx, tax_by_year=TAX_BY_YEAR)
                a, b = L.stats(L.monthly(x["nav"])), L.stats(L.monthly(hb[base]))
                worth = bool(a["cagr"] is not None and b["cagr"] is not None and a["cagr"] - b["cagr"] >= 0 and a["mdd"] - b["mdd"] >= MEMO_MDD)
                out[nm] = {"빼기": a, "들고 있기": b, "연수익 차이": (a["cagr"] or 0) - (b["cagr"] or 0), "최악 손실 차이": (a["mdd"] or 0) - (b["mdd"] or 0),
                           "뺀 비중 평균": x["뺀 비중 평균"], "뺀 비중 최대": x["뺀 비중 최대"],
                           "판정": "메모로 남길 값어치 있음" if worth else "빼기 규칙 닫음"}
            return out
        extra["위험 메모"] = guard("K9_X*", memo)

    # ---------------- 결정
    promoted, lines = [], []
    for name in [n for n in ("K9_UP", "K9_UP60") if n in res]:
        st, ab = res[name]["사건 연구(시즌)"], res[name]["절대"]
        lines.append(f"{name}: 칸 대비 시즌 평균(비용 전) {(st['mean'] or 0) * 100:+.2f}%(t {(st['t'] or 0):.1f}), g* {res[name]['g*'] * 100:.2f}%. "
                     f"장부는 비용·거래세를 낸 뒤 세후 연 {(ab['장부']['cagr'] or 0) * 100:+.1f}%, 그냥 들고 있기 eq 연 {(ab['그냥 들고 있기 eq']['cagr'] or 0) * 100:+.1f}%, "
                     f"cap 연 {(ab['그냥 들고 있기 cap']['cagr'] or 0) * 100:+.1f}%.")
    if period == "dev":
        f20 = [k for k, v in rules_all["K9_UP"].items() if not v]
        f60 = [k for k, v in rules_all["K9_UP60"].items() if not v] if "K9_UP60" in rules_all else ["재지 않음"]
        if not rules_all["K9_UP"]["D9 무작위 대조 |t| < 2"]:
            dec = conclusion("D9")
        elif not f20:
            dec, promoted = conclusion("통과", line="K9_UP"), ["K9_UP"]
        elif "K9_UP60" in rules_all and not f60:
            dec, promoted = conclusion("통과", line="K9_UP60"), ["K9_UP60"]
        elif not rules_all["K9_UP"]["D1 시즌 평균 ≥ g*·t 2"] and not rules_all.get("K9_UP60", {}).get("D1 시즌 평균 ≥ g*·t 2", False):
            dec = conclusion("D1")
        else:
            dec = conclusion("탈락", fails=f"K9_UP: {', '.join(f20)} / K9_UP60: {', '.join(f60)}")
    else:
        name = prior["promoted"][0]
        st, ab, mx, so = res[name]["사건 연구(시즌)"], res[name]["절대"], res[name]["K9_MIX"], res[name]["S&P 혼자"]
        vr = {"시즌 평균 ≥ 0.63%·t 1.65": bool((st["mean"] or -1) >= COST_RT and (st["t"] or 0) >= T_VALID),
              "장부 절대 세후 ≥ 들고 있기 eq": bool((ab["장부"]["cagr"] or -1) >= (ab["그냥 들고 있기 eq"]["cagr"] or 0)),
              "K9_MIX ≥ S&P 혼자": bool(mx is not None and so is not None and (mx.get("after_tax_cagr") or -1) >= (so.get("after_tax_cagr") or 0)),
              "최악 손실 ≤ eq + 3%p": bool(ab["장부"]["mdd"] - ab["그냥 들고 있기 eq"]["mdd"] >= MDD_GAP)}
        fails = [k for k, v in vr.items() if not v]
        extra["검증 규칙"] = vr
        dec = conclusion("검증 통과") if not fails else conclusion("검증 미달", fails=", ".join(fails))
    dsr = res["K9_UP"].get("dsr")
    lines.append(dec + (f" 여러 번 시도(누적 {N_TRIALS})를 감안한 DSR(K9_UP 장부 − eq)은 {dsr:.2f}다." if dsr is not None else ""))
    extra["줄"] = res
    extra["검증에 올림"] = promoted
    extra["소요"] = f"{time.time() - t0:.0f}초"
    for s_ in lines:
        log(s_)
    if store is not None:
        store.put_json(f"kr/lab/k9/{period}.json", {"promoted": promoted, **{f"K{h}": ks[h] for h in ks}, "conclusion": lines, "sha": sha})
    if conn is not None:
        from quant.forecast.run import _plain
        from quant.lab.registry import DbRegistry, Experiment
        reg = DbRegistry(conn)
        for name, r in res.items():
            reg.add(Experiment(name, name, {"plan": PLAN_ISSUE, "track": "kr", "round": 9}, period, str(p.dates[-1].date()), sha,
                               _plain(r | {"conclusion": lines}), False))
        conn.commit()
    return {"md": table(period, extra, lines), "json": {"meta": meta, "extra": extra, "conclusion": lines}}


def table(period: str, extra: dict, lines: list[str]) -> str:
    md = [f"# 한국 9차 — 잠정실적 공시일 사건 ({period}, 설계 #{PLAN_ISSUE})", "", NOTE, ""]
    for k, v in extra.items():
        if k == "관문":
            md += ["## 관문", ""] + [f"- {a}: {'통과' if b.get('pass') else '미달'} — {b}" for a, b in v.items()] + [""]
        else:
            md.append(f"- {k}: {v}")
    md += ["", "## 미리 적은 결론", ""] + [f"- {s}" for s in lines] + ["", "확인 구간·봉인(신호 2025-07~)은 열지 않는다. 각 구간은 한 번만 잰다."]
    return "\n".join(md) + "\n"
