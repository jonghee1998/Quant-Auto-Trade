"""한국 종목 순위 3차(Fable 설계 #134): K2_E2(많이 출렁이는 하위 20%만 빼고 들기)의 검산·분해. 새 전략을 찾는 라운드가 아니다. 주문 코드 없음.

개발 구간(2021-01~2024-06)만 본다 — 검증 구간은 이미 두 번 썼고 봉인(2025-07~)은 열지 않는다. 재무는 읽지 않는다.
이 라운드는 E2를 떨어뜨릴 수는 있어도 증명할 수는 없다: 전부 통과해도 '개발 구간 안에서 흠을 못 찾았다'까지다.
"""
from __future__ import annotations

import time
from dataclasses import replace

import numpy as np
import pandas as pd

from . import experiments as E1
from . import lab as L
from . import panel as P

PLAN_ISSUE: int | None = 134
PREV_TRIALS, ROUND_TRIALS = 265, 18              # 실험 14 + P 묶음의 1천만 조건 4
N_TRIALS = PREV_TRIALS + ROUND_TRIALS            # 283
DROP, BACK, GONE = 0.20, 0.30, 0.5
E2_DEV = 0.0046                                  # 2차 개발 구간 K2_E2 월 초과(재현 관문 ±0.02%p)
HALF, RF = 0.0023, 0.0025                        # '절반' = +0.23%p, 금리 월 0.25%
SEEDS = 200
TAX_BY_YEAR = {2021: 0.0023, 2022: 0.0023, 2023: 0.0020, 2024: 0.0018}   # 사람 확인 필요
SHAPES = {"K3_P1": (50, False), "K3_P2": (100, False), "K3_P3": (50, True), "K3_P4": (100, True)}
PAIR = {"K3_P1": "BX50", "K3_P2": "BX100", "K3_P3": "BXS50", "K3_P4": "BXS100"}
NAMES = {"BE2": "K2_E2 그대로(재현)", "K3_A1": "하루 등락률 ±30%로 자름", "K3_A2": "의심일 등락률 0으로(신호·수익 다시 계산)", "K3_A3": "의심일 있는 종목-달 빼기(진단용)",
         "K3_A4": "사라진 종목 추가 손실 0%", "K3_A5": "달별 종목 수익 1%·99%에서 자름", "K3_D1": "시장 민감도·소형주 몫을 뺀 알파", "K3_D2": "크기×민감도 9칸 안에서 거르기",
         "K3_Z1": "대형(시총 1~200위)", "K3_Z2": "중형(201~500위)", "K3_Z3": "소형(501위~)", "K3_P1": "무작위 50종목·1주 단위", "K3_P2": "무작위 100종목·1주 단위",
         "K3_P3": "업종별 고르게 50종목", "K3_P4": "업종별 고르게 100종목"}
NOTE = "국내 주식 양도세 0 가정 · 연도별 거래세율 · 50~100종목을 한 날 종가 근처에 살 수 있는지는 사람 확인 필요. 배당은 양쪽 다 빠져 있다"


# ------------------------------------------------------------------ 자료 검산
def suspicious(p: P.Panel) -> dict[str, pd.DataFrame]:
    """의심일 표시(날짜 × 종목, 그날과 그 전 자료만 쓴다): ① 등락률 절댓값 > 30.5% ② 5거래일 이상 거래 없다가 다시 거래된 첫날
    ③ 상장주식수가 전 거래일보다 10% 이상 바뀐 날 ④ 주식수 변화 0.5% 미만인데 등락률과 (종가÷전일 종가−1)이 2%p 넘게 다른 날. 주식수가 없으면 ③④는 없다."""
    tr = p.traded.to_numpy()
    ret = p.ret.to_numpy()
    out = {"big": pd.DataFrame(np.abs(np.nan_to_num(ret)) > 0.305, index=p.dates, columns=p.codes)}
    pos = np.arange(len(p.dates))[:, None]
    last = np.maximum.accumulate(np.where(tr, pos, -1), axis=0)          # 그날까지 마지막 거래일 위치
    prev = np.vstack([np.full((1, tr.shape[1]), -1), last[:-1]])         # 전날까지 마지막 거래일 위치
    out["resume"] = pd.DataFrame(tr & (prev >= 0) & (pos - prev - 1 >= 5), index=p.dates, columns=p.codes)
    if p.shares is not None:
        sh, cl = p.shares.ffill(), p.close.ffill()
        dsh = (sh / sh.shift(1) - 1).abs()
        raw = cl / cl.shift(1) - 1
        t_ = p.traded & p.traded.shift(1, fill_value=False).cummax()
        out["shares"] = (dsh >= 0.10) & t_
        out["mismatch"] = (dsh < 0.005) & ((p.ret - raw).abs() > 0.02) & t_
    any_ = None
    for v in out.values():
        any_ = v if any_ is None else (any_ | v)
    out["any"] = any_.fillna(False)
    return out


def match_rate(p: P.Panel, sus: pd.DataFrame) -> float | None:
    """C1: 의심일이 아닌 거래일 중 '등락률'과 '종가÷전일 종가−1'의 차이가 0.5%p 안인 비율."""
    cl = p.close.ffill()
    raw = (cl / cl.shift(1) - 1).to_numpy()
    ok = p.traded.to_numpy() & ~sus.to_numpy() & np.isfinite(raw) & np.isfinite(p.ret.to_numpy())
    return float((np.abs(p.ret.to_numpy() - raw)[ok] <= 0.005).mean()) if ok.any() else None


def with_returns(p: P.Panel, ret: pd.DataFrame) -> P.Panel:
    """등락률만 바꾼 패널(이어 붙인 지수도 다시 계산). 후보를 정하는 시총·거래대금·종가는 그대로."""
    return replace(p, ret=ret, adj=(1 + ret.fillna(0)).cumprod().where((p.listed if p.listed is not None else p.traded).cummax()))


def lowvol_frames(p: P.Panel, dates: list) -> tuple[dict, dict, dict]:
    """달마다 (저변동 점수, 후보, 특성 원값). 점수 = 3개월 변동성·시장 뺀 변동성·1달 최대 일수익 순위 평균(낮을수록 높은 점수)."""
    sc, univ, feat = {}, {}, {}
    for t in dates:
        codes = P.universe(p, t, **E1.UNIV)
        if len(codes) < 50:
            continue
        f = P.price_features(p, t, codes)
        X = P.rank01(f[list(E1.FAM["R3"])])
        sc[t], univ[t], feat[t] = pd.DataFrame({"score": L.rule_score(X, E1.FAM["R3"])}), codes, f
    return sc, univ, feat


def holding_mask(p: P.Panel, sus: pd.DataFrame, mk: L.Market) -> pd.DataFrame:
    """보유 달(체결일 다음 날 ~ 다음 체결일) 안에 의심일이 있는 종목-달. 미래를 보고 가리므로 진단 전용."""
    me, s = list(p.month_ends()), sus.to_numpy()
    rows = {}
    for t in mk.me:
        i, j = p.dates.get_loc(t) + 1, p.dates.get_loc(me[me.index(t) + 1]) + 1
        rows[t] = s[i + 1:j + 1].any(axis=0)
    return pd.DataFrame(rows, index=p.codes).T


def winsor_market(mk: L.Market, univ: dict, lo: float = 0.01, hi: float = 0.99) -> L.Market:
    R = mk.R.copy()
    for t in mk.me:
        if t in univ:
            r = R.loc[t].reindex(univ[t])
            a, b = r.quantile(lo), r.quantile(hi)
            R.loc[t] = R.loc[t].clip(a, b)
    return replace(mk, R=R)


# ------------------------------------------------------------------ 숫자
def measure(net: pd.Series, base: pd.Series, months: list) -> dict:
    use = [t for t in months if t in net.index and t in base.index]
    n, b = net.reindex(use), base.reindex(use)
    ex = n - b
    up = b > 0
    top8 = b.sort_values().index[-8:] if len(b) >= 16 else b.index
    return {"months": len(use), "cagr": L.stats(n)["cagr"], "base_cagr": L.stats(b)["cagr"], "mdd": L.stats(n)["mdd"], "base_mdd": L.stats(b)["mdd"],
            "excess": float(ex.mean()) if len(ex) else None, "t": L.tstat(ex), "win": int((ex > 0).sum()), "down": L.down_capture(n, b),
            "up_excess": float(ex[up].mean()) if up.any() else None, "down_excess": float(ex[~up].mean()) if (~up).any() else None,
            "top8_excess": float(ex.reindex(top8).mean()), "_net": n, "_base": b, "_ex": ex}


def pass_a(m: dict) -> bool:
    return bool(m["excess"] is not None and m["excess"] >= HALF and m["t"] >= 2.0 and m["down"]["mean"] is not None and m["down"]["mean"] >= m["down"]["base"])


def decompose(net: pd.Series, eq: pd.Series, cap: pd.Series, kq_ks: pd.Series) -> dict:
    """D1: E2 달 수익을 (후보 평균 − 금리), 소형주 몫에 회귀한 알파(Newey-West 3). 대체 기준 2개도."""
    d = pd.concat([net, eq, cap, kq_ks], axis=1, keys=["y", "eq", "cap", "kq"]).dropna()
    y, one = (d["y"] - RF).to_numpy(), np.ones(len(d))
    mkt, smb = (d["eq"] - RF).to_numpy(), (d["eq"] - d["cap"]).to_numpy()
    specs = {"기본(시장+소형주)": np.column_stack([one, mkt, smb]), "시장만": np.column_stack([one, mkt]), "시장+소형주+코스닥": np.column_stack([one, mkt, smb, d["kq"].to_numpy()])}
    out = {}
    for k, X in specs.items():
        b, t = L.ols_hac(y, X, 3)
        out[k] = {"alpha": float(b[0]), "t": float(t[0]), "beta": float(b[1])}
    X = specs["기본(시장+소형주)"]
    roll = [float(np.linalg.lstsq(X[i:i + 24], y[i:i + 24], rcond=None)[0][0]) for i in range(0, len(d) - 23)]
    out["굴림 24달 알파가 플러스인 비율"] = float(np.mean([a > 0 for a in roll])) if roll else None
    base = out["기본(시장+소형주)"]
    out["pass"] = bool(base["alpha"] > 0 and base["t"] >= 2.0 and all(out[k]["alpha"] > 0 for k in ("시장만", "시장+소형주+코스닥")))
    return out


def cell_scores(sc: dict, feat: dict, p: P.Panel) -> dict:
    """D2: 신호일 시총 3등분 × 베타 3등분 = 9칸 안에서의 점수 순위."""
    out = {}
    for t, d in sc.items():
        f = feat[t]
        size = pd.qcut(p.mcap.loc[t].reindex(d.index).rank(method="first"), 3, labels=False)
        beta = pd.qcut(f["p_beta"].reindex(d.index).fillna(f["p_beta"].median()).rank(method="first"), 3, labels=False)
        out[t] = pd.DataFrame({"score": d["score"].groupby([size.to_numpy(), beta.to_numpy()]).rank(pct=True)})
    return out


def size_buckets(univ: dict, p: P.Panel) -> dict:
    out = {"K3_Z1": {}, "K3_Z2": {}, "K3_Z3": {}}
    for t, codes in univ.items():
        order = p.mcap.loc[t].reindex(codes).sort_values(ascending=False).index
        out["K3_Z1"][t], out["K3_Z2"][t], out["K3_Z3"][t] = order[:200], order[200:500], order[500:]
    return out


def month_arrays(sc: dict, mk: L.Market, corp: pd.DataFrame, months: list) -> list[dict]:
    """정수 주 장부용: 달마다 종목 번호 기준 배열."""
    codes = mk.R.columns
    sec = corp.drop_duplicates("code").set_index("code")["induty_code"].astype(str).str[:2].reindex(codes).fillna("NA") if len(corp) else pd.Series("NA", index=codes)
    small = sec.value_counts()
    sec = sec.where(sec.map(small) >= 5, "기타")
    sid = pd.Series(pd.factorize(sec)[0], index=codes).to_numpy()
    out = []
    for t in months:
        if t not in sc or t not in mk.R.index:
            continue
        rank = sc[t]["score"].rank(pct=True).reindex(codes).to_numpy(dtype=float)
        out.append({"t": t, "rank": rank, "px": mk.px.loc[t].to_numpy(dtype=float), "R": mk.R.loc[t].to_numpy(dtype=float), "can_buy": mk.can_buy.loc[t].to_numpy(),
                    "can_sell": mk.can_sell.loc[t].to_numpy(), "dead": mk.dead.loc[t].to_numpy(), "val20": np.nan_to_num(mk.val20.loc[t].to_numpy(dtype=float)), "sector": sid,
                    "mcap": np.nan_to_num(mk.mcap.loc[t].to_numpy(dtype=float))})    # 신호일 시가총액(시총 비중 금액 장부 `lab.cap_book`용)
    for m in out:
        m["px"] = np.where(np.isfinite(m["px"]), m["px"], np.inf)
    return out


def run_shape(arr: list[dict], base: pd.Series, n: int, stratify: bool, capital: float, screen: bool, seeds: int = SEEDS) -> dict:
    """씨앗 seeds개의 분포: 월 초과 평균·최악 손실·내린 달 평균의 중앙값과 10%·90% 분위."""
    idx = [m["t"] for m in arr]
    b = base.reindex(idx).to_numpy()
    ex, mdd, dn, extra, nets = [], [], [], [], []
    for sd in range(seeds):
        r = L.lots_book(arr, n=n, capital=capital, seed=sd, screen=screen, stratify=stratify, drop=DROP, back=BACK, tax_by_year=TAX_BY_YEAR)
        nets.append(r["net"])
        ex.append(float(np.mean(r["net"] - b)))
        mdd.append(L.stats(pd.Series(r["net"]))["mdd"])
        dn.append(float(r["net"][b < 0].mean()) if (b < 0).any() else 0.0)
        extra.append([r["cash"], r["held"], r["turn"], r["maxw"], r["liq_ok"], r["no_buy"]])
    e = np.array(extra)
    q = lambda v, x: float(np.quantile(v, x))  # noqa: E731
    return {"excess_med": q(ex, 0.5), "excess_q10": q(ex, 0.1), "excess_q90": q(ex, 0.9), "plus_share": float(np.mean(np.array(ex) > 0)), "mdd_med": q(mdd, 0.5),
            "down_med": q(dn, 0.5), "cash": float(e[:, 0].mean()), "held": float(e[:, 1].mean()), "turn": float(e[:, 2].mean()), "maxw": float(e[:, 3].max()),
            "liq_ok": float(e[:, 4].mean()), "no_buy": float(e[:, 5].mean()), "_seed0": pd.Series(nets[0], index=idx), "_med": pd.Series(np.median(np.array(nets), axis=0), index=idx)}


def pass_p(s: dict, pair: dict, base_mdd: float, base_down: float) -> dict:
    c = {"①": bool(s["excess_med"] >= 0.0025), "②": bool(s["excess_q10"] > 0), "③": bool(s["excess_med"] - pair["excess_med"] >= 0.0020),
         "④": bool(s["mdd_med"] - base_mdd >= -0.02 and s["down_med"] >= base_down), "⑤": bool(s["liq_ok"] >= 0.95)}
    return {"rules": c, "pass": all(c.values())}


def conclude(be2: float | None, a_pass: dict, c1: float | None, d1: bool, d2: bool, p_pass: dict, p_q10: dict, shares_ok: bool, labels_in: dict) -> dict:
    """결론을 기계적으로: 구현 오류 → (다) 자료 문제로 철회 → (나) 살 수 있는 모양 하나 → (가) E2 그대로 장부."""
    labels = []
    if labels_in.get("defensive"):
        labels.append("방어형(덜 빠지는 성질)")
    if labels_in.get("small_only"):
        labels.append("소형주 의존")
    if be2 is None or abs(be2 - E2_DEV) > 0.0002:
        return {"code": "오류", "text": f"구현 오류 — BE2 월 초과가 2차 숫자(+0.46%p)와 ±0.02%p 넘게 다르다. 결론 없음", "labels": labels}
    if not all(a_pass.values()) or (c1 is not None and c1 < 0.98):
        bad = [k for k, v in a_pass.items() if not v] + (["C1 자료 일치율"] if c1 is not None and c1 < 0.98 else [])
        return {"code": "다", "text": "(다) 자료 문제로 철회 — 미달: " + ", ".join(bad), "labels": labels}
    ok = [k for k, v in p_pass.items() if v]
    if d1 and d2 and ok and shares_ok:
        best = max(p_q10[k] for k in ok)
        near = [k for k in ok if best - p_q10[k] < 0.0005]
        pick = sorted(near, key=lambda k: (SHAPES[k][0], not SHAPES[k][1]))[0]
        return {"code": "나", "text": f"(나) 살 수 있는 모양 하나로 장부 기록 — {pick} {NAMES[pick]}, 씨앗 0 고정", "shape": pick, "labels": labels}
    if not (d1 and d2):
        labels.append("시장 민감도 낮추기(고유 효과 확인 안 됨)")
    why = "주식수 자료가 없어 의심일 ③④를 확인 못 함" if not shares_ok else "살 수 있는 모양(P)이 기준을 못 넘음" if not ok else "분해(D1·D2) 미달"
    return {"code": "가", "text": f"(가) K2_E2 그대로 장부에 계속 기록 — {why}", "labels": labels}


def run_round(px: pd.DataFrame, fund: pd.DataFrame, corp: pd.DataFrame, conn, *, period: str, ids: set[str], sha: str, log=print, seeds: int = SEEDS) -> dict:
    import warnings

    from .run import bench_sp500_krw, fresh_conn
    warnings.filterwarnings("ignore", category=RuntimeWarning)
    if period != "dev":
        raise SystemExit("3차는 개발 구간만 본다 — 검증 구간은 이미 두 번 썼고 봉인은 열지 않는다")
    t0 = time.time()
    start, end, cut_ym = E1.PERIODS["dev"]
    px["date"] = pd.to_datetime(px["date"])
    cut = E1.cut_date(pd.DatetimeIndex(sorted(px["date"].unique())), cut_ym)
    p = P.Panel.build(px[px["date"] <= cut])
    sig = [t for t in p.month_ends() if pd.Timestamp(E1.START) <= t <= pd.Timestamp(end) + pd.offsets.MonthEnd(0)]
    sc, univ, feat = lowvol_frames(p, sig)
    dates = list(sc)
    mk = L.market(p, dates, GONE)
    months = [t for t in mk.me if pd.Timestamp(start) <= t]
    sp = bench_sp500_krw(conn, p, mk.me) if conn is not None else None
    n_trials = N_TRIALS
    if conn is not None:
        from .experiments2 import _db_trials
        n_trials = max(N_TRIALS, _db_trials(conn))
        conn.commit()
    excl = lambda s_, m_, **kw: L.exclusion(s_, m_, drop=DROP, back=BACK, weight="eq", **kw)["net"]  # noqa: E731
    eq, cap = L.bench_eq(univ, mk), L.bench_cap(univ, mk)
    rows, frames = {}, {}

    def add(k, net, base, **kw):
        m = measure(net, base, months)
        rows[k] = {"id": k, "name": NAMES[k], **m, **kw}
        frames[k] = pd.DataFrame({"net": m["_net"], "base": m["_base"], "cap": cap.reindex(m["_net"].index), **({"sp500_krw": sp.reindex(m["_net"].index)} if sp is not None else {})})
        log(f"{k}: 월 초과 {m['excess'] * 100:+.2f}%p (t {m['t']:.1f}) · 내린 달 {m['down']['mean'] * 100:+.2f}% / {m['down']['base'] * 100:+.2f}% ({time.time() - t0:.0f}초)")
        return m

    be2 = add("BE2", excl(sc, mk), eq)
    # ---- A: 자료 검산
    sus = suspicious(p)
    shares_ok = p.shares is not None
    c1 = match_rate(p, sus["any"])
    pa1 = with_returns(p, p.ret.clip(-0.30, 0.30))
    mk1 = L.market(pa1, dates, GONE)
    a1 = add("K3_A1", excl(sc, mk1), L.bench_eq(univ, mk1))
    pa2 = with_returns(p, p.ret.mask(sus["any"] & p.ret.notna(), 0.0))
    sc2, univ2, _ = lowvol_frames(pa2, sig)
    mk2 = L.market(pa2, list(sc2), GONE)
    a2 = add("K3_A2", excl(sc2, mk2), L.bench_eq(univ2, mk2))
    hm = holding_mask(p, sus["any"], mk)
    a3 = add("K3_A3", excl(sc, mk, mask=hm), L.bench_eq(univ, mk, mask=hm))
    mk4 = L.market(p, dates, 0.0)
    a4 = add("K3_A4", excl(sc, mk4), L.bench_eq(univ, mk4))
    mk5 = winsor_market(mk, univ)
    a5 = add("K3_A5", excl(sc, mk5), L.bench_eq(univ, mk5))
    a_pass = {k: pass_a(rows[k]) for k in ("K3_A1", "K3_A2", "K3_A3", "K3_A4", "K3_A5")}
    for k, v in a_pass.items():
        rows[k]["pass"] = v
    # ---- D: 분해
    kq = pd.Series({t: float(mk.R.loc[t].reindex(univ[t][(p.market.reindex(univ[t]) == "KOSDAQ").to_numpy()]).mean()
                             - mk.R.loc[t].reindex(univ[t][(p.market.reindex(univ[t]) == "KOSPI").to_numpy()]).mean()) for t in months})
    d1 = decompose(be2["_net"], eq.reindex(months), cap.reindex(months), kq)
    rows["K3_D1"] = {"id": "K3_D1", "name": NAMES["K3_D1"], "decomp": d1, "pass": d1["pass"]}
    d2 = add("K3_D2", excl(cell_scores(sc, feat, p), mk), eq)
    rows["K3_D2"]["pass"] = bool(d2["excess"] >= HALF and d2["t"] >= 2.0)
    # ---- Z: 크기별
    for k, allowed in size_buckets(univ, p).items():
        zb = L.bench_eq(allowed, mk)
        if len(zb.reindex(months).dropna()) < 6:                          # 그 크기 묶음에 종목이 없다(후보가 적을 때)
            rows[k] = {"id": k, "name": NAMES[k], "months": 0, "pass": False}
            continue
        z = add(k, excl(sc, mk, allowed=allowed), zb)
        dropped = float(np.mean([(sc[t]["score"].rank(pct=True).reindex(allowed[t]) <= DROP).mean() for t in months if len(allowed[t])]))
        v20 = float(np.median([mk.val20.loc[t].reindex(allowed[t]).median() for t in months if len(allowed[t])]))
        rows[k].update({"pass": bool(z["excess"] >= 0.0020 and z["t"] >= 2.0), "dropped_share": dropped, "val20_median": v20})
    # ---- P: 살 수 있는 모양
    arr = month_arrays(sc, mk, corp, months)
    base_mdd, base_down = L.stats(eq.reindex(months))["mdd"], L.down_capture(eq.reindex(months), eq.reindex(months))["base"]
    p_pass, p_q10 = {}, {}
    for k, (n, strat) in SHAPES.items():
        a = time.time()
        s = run_shape(arr, eq, n, strat, 1e8, True, seeds)
        pair = run_shape(arr, eq, n, strat, 1e8, False, seeds)
        small = run_shape(arr, eq, n, strat, 1e7, True, seeds)
        j = pass_p(s, pair, base_mdd, base_down)
        p_pass[k], p_q10[k] = j["pass"], s["excess_q10"]
        frames[k] = pd.DataFrame({"net_seed0": s.pop("_seed0"), "net_median": s.pop("_med"), "base": eq.reindex(months)})
        for d_ in (pair, small):
            d_.pop("_seed0"), d_.pop("_med")
        rows[k] = {"id": k, "name": NAMES[k], "n": n, "shape": s, "pair": pair, "small": small, "rules": j["rules"], "pass": j["pass"], "pair_id": PAIR[k]}
        log(f"{k}: 중앙값 {s['excess_med'] * 100:+.2f}%p · 10% 분위 {s['excess_q10'] * 100:+.2f}%p · 짝 {pair['excess_med'] * 100:+.2f}%p · {'통과' if j['pass'] else '미달'} ({time.time() - a:.0f}초)")
    labels = {"defensive": bool((be2["up_excess"] or 0) < 0.0010 or (be2["top8_excess"] or 0) < 0), "small_only": not rows["K3_Z1"]["pass"] and not rows["K3_Z2"]["pass"]}
    con = conclude(be2["excess"], a_pass, c1 if shares_ok else None, d1["pass"], rows["K3_D2"]["pass"], p_pass, p_q10, shares_ok, labels)
    log("결론: " + con["text"] + (" · 딱지: " + ", ".join(con["labels"]) if con["labels"] else ""))
    # ---- 보고만 하는 숫자
    counts = {k: int(v.loc[p.dates >= pd.Timestamp(E1.START)].to_numpy().sum()) for k, v in sus.items()}
    by_year = {int(y): int(sus["any"].loc[p.dates.year == y].to_numpy().sum()) for y in sorted(set(p.dates.year))}
    in_drop, tot = 0, 0
    for t in months:
        r = sc[t]["score"].rank(pct=True)
        h = hm.loc[t].reindex(r.index).fillna(False).to_numpy()
        in_drop += int((h & (r <= DROP).to_numpy()).sum()); tot += int(h.sum())
    dec = {k: L.decile_profile({t: s_[t] for t in months if t in s_}, m_) for k, (s_, m_) in {"원래": (sc, mk), "A1": (sc, mk1), "A2": (sc2, mk2)}.items()}
    srs = [float(rows[k]["_ex"].mean() / rows[k]["_ex"].std(ddof=1)) for k in rows if "_ex" in rows[k] and rows[k]["_ex"].std(ddof=1) > 0]
    var = float(np.var(srs, ddof=1)) if len(srs) >= 2 else 0.0
    extra = {"C1 자료 일치율": c1, "주식수 자료": "있음" if shares_ok else "없음(의심일 ③④ 확인 못 함)", "의심일 수(2021~, 종류별)": counts, "의심일 수(연도별)": by_year,
             "의심 종목-달 중 빠진 20%에 든 비율": in_drop / tot if tot else None, "초과 중 의심 종목-달이 만든 몫(BE2 − A3)": be2["excess"] - a3["excess"],
             "점수 최하위 10분위 수익 − 평균(월)": {k: (v[0] if v else None) for k, v in dec.items()}, "누적 시도": n_trials, "DSR(BE2, 누적 시도)": L.dsr_monthly(be2["_ex"], n_trials, var),
             "S&P 원화 연수익(세전)": L.stats(sp.reindex(months))["cagr"] if sp is not None else None, "BE2 연수익": be2["cagr"], "후보 평균 연수익": be2["base_cagr"],
             "소요": f"{time.time() - t0:.0f}초"}
    out_rows = []
    for r in rows.values():
        out_rows.append({k: v for k, v in r.items() if not k.startswith("_")})
    if conn is not None:
        from quant.forecast.run import _plain
        from quant.lab.registry import DbRegistry, Experiment
        conn = fresh_conn(conn)
        reg = DbRegistry(conn)
        for r in out_rows:
            if r["id"].startswith("K3_"):
                reg.add(Experiment(r["id"], r["name"], {"plan": PLAN_ISSUE, "track": "kr"}, "dev", str(p.dates[-1].date()), sha, _plain(r), False))
        conn.commit()
        conn.close()
    md = table(out_rows, con, extra)
    return {"md": md, "json": {"meta": {"plan_issue": PLAN_ISSUE, "track": "kr", "round": 3, "period": "dev", "code_version": sha, "data_cut": str(cut.date()), "note": NOTE},
                               "rows": out_rows, "conclusion": con, "extra": extra}, "frames": frames}


def _p(v, d=2) -> str:
    return "—" if v is None or v != v else f"{v * 100:+.{d}f}%"


def table(rows: list[dict], con: dict, extra: dict) -> str:
    by = {r["id"]: r for r in rows}
    o = [f"# 한국 종목 순위 3차 — K2_E2 검산·분해, 개발 2021-01~2024-06 (Fable 설계 #{PLAN_ISSUE})", "",
         "이 라운드는 E2를 떨어뜨릴 수는 있어도 증명할 수는 없다. 같은 개발 구간을 다시 본 것이라 새 증거로 세지 않으며, 통과 기준(+0.23·+0.25%p)도 그 구간 숫자에서 나왔다. "
         "새 증거는 앞으로 쌓는 장부뿐이다. " + NOTE, "",
         f"## 결론: {con['text']}" + (f" · 딱지: {', '.join(con['labels'])}" if con["labels"] else ""), "",
         "## 자료 검산(A)·분해(D2)·크기별(Z) — 월 초과는 같은 처리를 한 기준선 대비", "",
         "| 항목 | 달 | 월 초과 | t | 이긴 달 | 내린 달 평균(실험/기준) | 오른 달 초과 | 내린 달 초과 | 최악 손실(실험/기준) | 통과 |", "|---|---|---|---|---|---|---|---|---|---|"]
    for k in ("BE2", "K3_A1", "K3_A2", "K3_A3", "K3_A4", "K3_A5", "K3_D2", "K3_Z1", "K3_Z2", "K3_Z3"):
        r = by.get(k)
        if not r or not r.get("months"):
            continue
        o.append(f"| {k} {r['name']} | {r['months']} | {_p(r['excess'])} | {r['t']:.1f} | {r['win']}/{r['months']} | {_p(r['down']['mean'])} / {_p(r['down']['base'])} | "
                 f"{_p(r['up_excess'])} | {_p(r['down_excess'])} | {_p(r['mdd'], 0)} / {_p(r['base_mdd'], 0)} | {'—' if 'pass' not in r else ('통과' if r['pass'] else '미달')} |")
    d1 = by["K3_D1"]["decomp"]
    o += ["", "## 분해(D1): E2 달 수익 − 금리를 회귀한 알파(Newey-West 3)", "", "| 기준 | 알파(월) | t | 시장 민감도 |", "|---|---|---|---|"]
    o += [f"| {k} | {_p(v['alpha'])} | {v['t']:.1f} | {v['beta']:.2f} |" for k, v in d1.items() if isinstance(v, dict)]
    o += ["", f"- D1 {'통과' if d1['pass'] else '미달'} · 굴림 24달 알파가 플러스인 비율 {_p(d1['굴림 24달 알파가 플러스인 비율'], 0)} · 가장 많이 오른 8달 초과 {_p(by['BE2']['top8_excess'])}",
          "- 크기별(대형 · 중형 · 소형): 빠진 비율 " + " · ".join(_p(by[k].get("dropped_share"), 0) for k in ("K3_Z1", "K3_Z2", "K3_Z3"))
          + ", 20일 평균 거래대금 중앙값 " + " · ".join(f"{by[k]['val20_median'] / 1e8:.0f}억" if by[k].get("val20_median") else "—" for k in ("K3_Z1", "K3_Z2", "K3_Z3")), "",
          f"## 살 수 있는 모양(P): 정수 주 장부, 씨앗 {SEEDS}개의 분포(1억으로 판정, KB_EQ 대비 월 초과)", "",
          "| 모양 | 중앙값 | 10% 분위 | 90% 분위 | 플러스 비율 | 짝(거르기 없음) 중앙값 | 최악 손실 중앙값 | 내린 달 평균 중앙값 | 거래대금 1% 안 | 현금 | 회전율 | 최대 한 종목 | 1천만: 중앙값 / 현금 / 못 사서 빠진 종목(달 평균) | 미달 | 통과 |",
          "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for k in SHAPES:
        r = by[k]
        s, pr, sm = r["shape"], r["pair"], r["small"]
        o.append(f"| {k} {r['name']} | {_p(s['excess_med'])} | {_p(s['excess_q10'])} | {_p(s['excess_q90'])} | {_p(s['plus_share'], 0)} | {_p(pr['excess_med'])} | {_p(s['mdd_med'], 0)} | "
                 f"{_p(s['down_med'])} | {_p(s['liq_ok'], 0)} | {_p(s['cash'], 1)} | {_p(s['turn'], 0)} | {_p(s['maxw'], 1)} | {_p(sm['excess_med'])} / {_p(sm['cash'], 0)} / {sm['no_buy']:.0f} | "
                 f"{','.join(a for a, b in r['rules'].items() if not b) or '—'} | {'통과' if r['pass'] else '미달'} |")
    o += ["", "①중앙값 ≥ +0.25%p ②10% 분위 > 0 ③짝보다 +0.20%p 이상 ④최악 손실이 KB_EQ보다 2%p 넘게 깊지 않고 내린 달 평균 ≥ KB_EQ ⑤보유 종목-달의 95% 이상이 20일 평균 거래대금의 1% 안.",
          "", "## 그 밖(보고만)", ""] + [f"- {k}: {v}" for k, v in extra.items()]
    return "\n".join(o) + "\n"
