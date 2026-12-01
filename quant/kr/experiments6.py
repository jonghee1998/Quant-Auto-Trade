"""한국 종목 순위 6차(설계 #188): 2012~2019 **금융업 제외 한국**에서 K2_C1(실적 반 + 가치 반, 순이익 없이)을 **한 번만** 잰다. 주문 코드 없음.

판정 #170 ②의 '조건부 통과 — 금융업 제외 실험으로만'. 새 조절값은 없다(1~5차·주문 없는 장부와 같은 값). 다른 점은
기간(2012~2016 상반기가 처음 들어감)·금융업 제외·기준선을 같은 금액 장부(`lab.drift_book`·`lab.cap_book`)로 바꾼 것뿐이다.

순서(설계의 '통과 기준'): 관문 G0~G3 → 구간 B 달 수 → 잡아낼 수 있는 최소 효과 → `oneshot.acquire`로 잠금 → 수익 → 미리 적은 결론.
관문 하나라도 미달이거나 구간 B가 60달 미만이면 **잠그지 않고** 멈춘다(판정 불가 — 숫자를 계산하지 않는다).

재무: API(`kr/fund`, 2015 사업연도~)와 XBRL(`kr/fund_xbrl`, 2011~2015 접수 원본)을 합친다 — 같은 (종목, 계정, 기간 끝, 기간 종류)면 API가 이긴다.
순이익은 **강제로 비운다**(K2_C1·주문 없는 장부와 같은 규칙, 이음새 앞뒤 같게). 2011 사업연도 전(기간 끝 2011-12-31 전) 1년 값은 쓰지 않는다.
같은 회사의 최근 분기와 1년 전 같은 분기의 연결/별도가 다르면 증가율·실적 서프라이즈를 비운다(가운데 값).
"""
from __future__ import annotations

import contextlib
import os
import time

import numpy as np
import pandas as pd

from . import experiments as E1
from . import experiments2 as E2
from . import experiments5 as E5
from . import lab as L
from . import panel as P

PLAN_ISSUE: int | None = 188
PREV_TRIALS, ROUND_TRIALS = 336, 6
N_TRIALS = PREV_TRIALS + ROUND_TRIALS            # 342(잠금 줄은 세지 않는다)
TRIAL_VAR = 0.0
GONE, TOP, KEEP = 0.5, E1.TOP, E1.KEEP
OOS = ("2012-01-01", "2019-11-30", "2020-03")    # 신호일 구간 B 후보 · 자료 끊는 달
DATA_START = "2011-01-01"
FIN = ("64", "65", "66")                         # 금융·보험업(관문을 잰 정의 그대로, 지주회사 64992 포함)
FY_FLOOR = pd.Timestamp("2011-12-31")            # 이 전에 끝나는 1년 값은 쓰지 않는다(옛 회계기준)
NEED, MIN_MONTHS, GAP_MAX = 0.80, 60, 0.10       # G2 보유율 · 구간 B 최소 달 · G3 생존 편향 차이(점 추정)
G1_SAME, G1_DIFF = 0.95, 0.01                    # 이음새: 0.5% 안으로 같은 비율 ≥ 95% · 다른 값 ≤ 1%
TAX_BY_YEAR = E5.TAX_BY_YEAR
TH_MAIN, TH_HALF, T_MAIN = E5.TH_C1, E5.TH_C1_HALF, E5.T_MAIN   # +0.40%p · 반증 +0.55%p · t 2.0
MDD_GAP, CAP_GAP, MIX_W = -0.03, 0.0020, 0.80
SD_DEV = 0.0287                                  # 2021~24 K2_C1 − 되돌리지 않는 보유의 달 차이 표준편차(장부 G0, 실행 46410209483) — 최소 효과 계산용
NAMES = {
    "K6_C1": "실적 반 + 가치 반(=K2_C1, 순이익 없이, 금융업 제외)",
    "K6_R6": "실적 칸(조건 재료)",
    "K6_R4": "가치 칸(조건 재료, 순이익 비움)",
    "K6_CAP": "K6_C1 vs 같은 후보 시총 가중 금액 장부",
    "K6_MIX": "S&P 원화 80% + K6_C1 20%",
    "K6_MIXCAP": "S&P 원화 80% + 시총 가중 20%(대조)",
}
NOTE = ("금융·보험업(KSIC 64~66) 제외 한국 · 국내 양도세 0 가정 · 연도별 거래세(2010~2019 0.30%) · 한국 배당 없음(한국에 불리) · "
        "업종 코드는 '지금' 기준(나중에 지주회사가 된 회사가 그 전에도 빠짐)")


# ------------------------------------------------------------------ 재무 합치기
def span_class(start, end) -> str:
    if start is None or pd.isna(start):
        return "at"
    days = (pd.Timestamp(end) - pd.Timestamp(start)).days
    return "3m" if 80 <= days <= 100 else "9m" if 260 <= days <= 290 else "12m" if 350 <= days <= 380 else "기타"


def merge_fund(api: pd.DataFrame, xbrl: pd.DataFrame, drop_net_income: bool = True) -> tuple[pd.DataFrame, dict]:
    """API + XBRL. 같은 (종목, 계정, 기간 끝, 기간 종류)면 API가 이기고 XBRL은 빈칸만 채운다. 순이익은 (켜면) 양쪽 모두 비운다.
    XBRL의 2011-12-31 전에 끝나는 1년 값은 버린다. → (합친 줄, 건수)."""
    cols = ["code", "concept", "filed_date", "period_start", "period_end", "value", "fiscal_period"]
    a = api.copy() if len(api) else pd.DataFrame(columns=cols)
    x = xbrl.copy() if len(xbrl) else pd.DataFrame(columns=cols + ["variant"])
    for df in (a, x):
        for c in ("filed_date", "period_start", "period_end"):
            if c in df:
                df[c] = pd.to_datetime(df[c])
    a["source"], a["variant"] = "api", None
    x["source"] = "xbrl"
    n0 = {"API 줄": int(len(a)), "XBRL 줄": int(len(x))}
    if drop_net_income:
        a, x = a[a["concept"] != "net_income"], x[x["concept"] != "net_income"]
    sp_x = [span_class(s, e) for s, e in zip(x["period_start"], x["period_end"])]
    x = x.assign(_span=sp_x)
    old = (x["_span"] == "12m") & (x["period_end"] < FY_FLOOR)
    x = x[~old]
    key = lambda df: list(zip(df["code"].astype(str), df["concept"], df["period_end"], df["_span"]))  # noqa: E731
    a = a.assign(_span=[span_class(s, e) for s, e in zip(a["period_start"], a["period_end"])])
    have = set(key(a))
    dup = pd.Series([k in have for k in key(x)], index=x.index, dtype=bool)
    out = pd.concat([a, x[~dup]], ignore_index=True).drop(columns="_span")
    n0.update({"XBRL 중 API와 겹쳐 버림": int(dup.sum()), "XBRL 2011 사업연도 전 1년 값 버림": int(old.sum()), "합친 줄": int(len(out))})
    return out, n0


def variant_clash(fund: pd.DataFrame, t: pd.Timestamp) -> set:
    """t 전에 접수된 분기 영업이익 중, 최근 분기와 1년 전 같은 분기의 연결/별도(둘 다 아는 XBRL 줄)가 다른 회사."""
    if not len(fund) or "variant" not in fund:
        return set()
    f = fund[(fund["filed_date"] < t) & (fund["concept"] == "op_income")]
    f = f[((f["period_end"] - f["period_start"]).dt.days).between(80, 100)].sort_values("filed_date").drop_duplicates(["code", "period_end"], keep="last")
    out = set()
    for code, g in f.groupby("code"):
        g = g.sort_values("period_end")
        last = g.iloc[-1]
        prev = g[((last["period_end"] - g["period_end"]).dt.days).between(350, 380)]
        if len(prev):
            v1, v0 = last.get("variant"), prev.iloc[-1].get("variant")
            if isinstance(v1, str) and isinstance(v0, str) and v1 != v0:
                out.add(code)
    return out


def is_fin(corp: pd.DataFrame, codes: pd.Index) -> pd.Series:
    """종목 → 금융·보험업인가(업종 코드 앞 두 자리 64~66). 업종을 모르면 False(넣는다)."""
    return P.sector_of(corp, codes, digits=2).isin(FIN)


@contextlib.contextmanager
def patched(corp: pd.DataFrame, fund: pd.DataFrame, avail: dict, clash_n: dict):
    """`lab.build` 안에서만: 후보에서 금융업을 빼고(전략·기준선 모두 같은 후보), 재무 특성의 연결/별도 엇갈림을 비우고,
    달마다 '재무 보유'(최근 4분기 영업이익·1년 전 같은 분기 영업이익·자본이 다 있음)를 적는다. 밖으로 나가면 원래대로."""
    uni0, ff0 = P.universe, P.fund_features

    def universe(p, t, **kw):
        codes = uni0(p, t, **kw)
        return codes[~is_fin(corp, codes).to_numpy()]

    def fund_features(p, f, t, codes):
        out = ff0(p, f, t, codes)
        bad = variant_clash(f, t) & set(out.index)
        if bad:
            for c in ("f_g_op", "f_g_rev", "f_sue"):
                if c in out:
                    out.loc[list(bad), c] = np.nan
        clash_n[t] = len(bad)
        cols = [c for c in ("f_op_p", "f_sue", "f_bp") if c in out]
        avail[t] = out[cols].notna().all(axis=1) if len(cols) == 3 else pd.Series(False, index=out.index)
        return out

    P.universe, P.fund_features = universe, fund_features
    try:
        yield
    finally:
        P.universe, P.fund_features = uni0, ff0


# ------------------------------------------------------------------ 관문
def section_b(avail: dict, months: list, need: float = NEED, min_months: int = MIN_MONTHS) -> dict:
    """G2: 보유율이 need 이상인 **첫 달**부터 끝까지가 구간 B(수익을 보지 않고 정한다). 그 뒤 달은 보유율과 상관없이 넣는다."""
    share = {t: float(avail[t].mean()) for t in months if t in avail and len(avail[t])}
    first = next((t for t in months if share.get(t, 0) >= need), None)
    use = [t for t in months if first is not None and t >= first]
    return {"start": str(first.date()) if first is not None else None, "months": len(use), "need": need,
            "보유율 중앙값": float(np.median([share[t] for t in use])) if use else None,
            "보유율 최저": float(min(share[t] for t in use)) if use else None,
            "pass": bool(len(use) >= min_months), "_months": use}


def g3_full(avail: dict, alive: pd.Series, months: list, early: tuple = ("2012-01-01", "2015-12-31")) -> dict:
    """G3(전수): 구간 B 후보-달 전체에서 나중에 사라진 종목과 살아남은 종목의 재무 보유율 차이 ≤ 10%p, 앞쪽(신호 2012~2015)만 따로 봐도 ≤ 10%p."""
    def gap(ms):
        g, a = [], []
        for t in ms:
            s = avail.get(t)
            if s is None or not len(s):
                continue
            live = alive.reindex(s.index).fillna(False).to_numpy(dtype=bool)
            if (~live).any():
                g.append(s[~live].to_numpy())
            if live.any():
                a.append(s[live].to_numpy())
        if not g or not a:
            return None, None, None
        gr, ar = float(np.concatenate(g).mean()), float(np.concatenate(a).mean())
        return ar - gr, ar, gr
    d, ar, gr = gap(months)
    lo, hi = pd.Timestamp(early[0]), pd.Timestamp(early[1])
    d2, ar2, gr2 = gap([t for t in months if lo <= t <= hi])
    ok = d is not None and abs(d) <= GAP_MAX and (d2 is None or abs(d2) <= GAP_MAX)
    return {"살아남은 쪽 보유율": ar, "사라진 쪽 보유율": gr, "차이": d, "앞쪽(2012~2015) 차이": d2, "pass": bool(ok)}


def g1_seam(api: pd.DataFrame, xbrl: pd.DataFrame) -> dict:
    """G1: API와 XBRL이 둘 다 있는 같은 (종목, 계정, 기간 끝, 기간 종류)에서 쓰는 세 계정(매출·영업이익·자본)과 4분기 값이 같은가."""
    def frame(df):
        if not len(df):
            return pd.DataFrame(columns=["k", "value"])
        d = P.add_q4(df.assign(**{c: pd.to_datetime(df[c]) for c in ("filed_date", "period_start", "period_end")}))
        d = d[d["concept"].isin(("revenue", "op_income", "equity"))]
        d = d.assign(k=list(zip(d["code"].astype(str), d["concept"], d["period_end"], [span_class(s, e) for s, e in zip(d["period_start"], d["period_end"])])))
        return d.sort_values("filed_date").drop_duplicates("k", keep="last")[["k", "value"]]
    m = frame(api).merge(frame(xbrl), on="k", suffixes=("_a", "_x"))
    if not len(m):
        return {"겹친 값": 0, "pass": False}
    same = np.abs(m["value_a"] - m["value_x"]) <= np.maximum(1.0, 0.005 * np.abs(m["value_a"]))
    s, n = float(same.mean()), int(len(m))
    return {"겹친 값": n, "같은 비율": s, "다른 값 비율": 1 - s, "pass": bool(s >= G1_SAME and (1 - s) <= G1_DIFF)}


def g0_c1(px: pd.DataFrame, fund_api: pd.DataFrame, corp: pd.DataFrame) -> dict:
    """G0: 지금 코드로 개발 구간(2021-01~2024-06, 금융업 포함, 옛 기준선)을 다시 계산해 K2_C1 +1.22%p ± 0.05%p."""
    from . import ledger
    ref = ledger.reference_c1(px, fund_api, corp, "rows")
    x = float((ref["c1"] - ref["eq"]).mean())
    return {"K2_C1 월 초과": x, "2차 값": ledger.G0_C1, "허용": ledger.G0_C1_TOL, "pass": bool(abs(x - ledger.G0_C1) <= ledger.G0_C1_TOL)}


# ------------------------------------------------------------------ 판정
def conditions(m: dict, stress: dict, r6: float | None, r4: float | None, src: tuple) -> dict:
    """추가 조건(설계 통과 기준 2): 전부 넘어야 한다."""
    c = {"낙폭": bool(m["mdd"] - m["base_mdd"] >= MDD_GAP and (m["down"].get("mean") is None or m["down"]["mean"] >= m["down"]["base"])),
         "위기 하나 빼고": bool((m.get("excess_no_crisis") or -1) > 0),
         "출처 두 쪽(XBRL 시절·API 시절)": bool(src[0] is not None and src[1] is not None and src[0] > 0 and src[1] > 0),
         "비용·지연": bool(stress and all(v is not None and v > 0 for v in stress.values())),
         "지수형 대비": bool((m.get("vs_cap") or -1) >= CAP_GAP),
         "한쪽 쏠림 아님": bool((r6 or -1) > 0 and (r4 or -1) > 0)}
    return {"rules": c, "pass": all(c.values()), "fails": [k for k, v in c.items() if not v]}


def conclusion(main: dict, cond: dict | None) -> str:
    """미리 적은 결론 문장(설계의 표)."""
    code = main["code"]
    if code == "판정 불가":
        return "판정 불가 — 숫자를 계산하지 않았다. 한국 2015 전 재무는 '쓸 수 없음'으로 닫는다."
    if code == "반증":
        return "반증 — 2021~24의 초과수익은 그 장세 한정이었다. 한국 실적·가치 길을 과거 자료로는 닫는다(장부를 멈출지는 사람 결정)."
    if code == "애매":
        return "애매 — 과거 자료로 더 재지 않는다. 한국 실적·가치는 장부 평가만 남는다."
    if cond and cond["pass"]:
        return ("재현 + 추가 조건 전부 — '한국 실적·가치는 2021~24와 2012~19 두 장세에서 나왔다(금융업 제외)'. 장부는 그대로 계속. "
                "모의투자·자동매매 후보로 올리지 않는다(그 길은 장부 평가 2030-01만 연다).")
    return (f"재현, 추가 조건 탈락({', '.join((cond or {}).get('fails', []))}) — '30종목 같은 비중 실적·가치 바구니'를 자동매매 후보에서 닫는다. "
            "변형을 과거 자료에 돌리지 않는다. 장부는 미리 정한 규칙대로 계속.")


# ------------------------------------------------------------------ 실행
def run_round(px: pd.DataFrame, fund_api: pd.DataFrame, fund_xbrl: pd.DataFrame, corp: pd.DataFrame, conn, *, period: str, sha: str,
              log=print) -> dict:
    import warnings

    from .experiments3 import month_arrays
    from .run import bench_sp500_krw, fresh_conn
    warnings.filterwarnings("ignore", category=RuntimeWarning)
    if period != "oos":
        raise SystemExit("6차는 밖 표본(period=oos)만 본다")
    from . import oneshot
    if oneshot.taken(conn, "K6") and not os.environ.get("K6_RERUN"):
        raise SystemExit("6차는 한 번만 돌린다 — 이미 잠겨 있다. 측정 코드 오류면 사람이 이유를 적어 K6_RERUN으로 넘긴다")
    t0 = time.time()
    start, end, cut_ym = OOS
    px = px.copy()
    px["date"] = pd.to_datetime(px["date"])
    cut = E1.cut_date(pd.DatetimeIndex(sorted(px["date"].unique())), cut_ym)
    gates = {"G0 재현": g0_c1(px, fund_api, corp)}
    log(f"G0: {gates['G0 재현']}")
    gates["G1 이음새"] = g1_seam(fund_api, fund_xbrl)
    log(f"G1: {gates['G1 이음새']}")
    fund, merge_n = merge_fund(fund_api, fund_xbrl)
    log(f"재무 합치기: {merge_n}")
    px = px[px["date"] <= cut]
    fund = fund[fund["filed_date"] <= cut]
    p = P.Panel.build(px, traded_by="volume")
    avail, clash_n = {}, {}
    with patched(corp, fund, avail, clash_n):
        ds = L.build(p, fund, corp, None, None, start=DATA_START, end=end, gone_loss=GONE, log=log, **E1.UNIV)
    mks = {g: L.market(p, ds.dates, g) for g in (GONE, 1.0)}
    mk = mks[GONE]
    months = [t for t in mk.me if pd.Timestamp(start) <= t <= pd.Timestamp(end)]
    secb = section_b(avail, months)
    months_b = secb.pop("_months")
    gates["G2 자료 보유율"] = secb
    alive = p.traded.iloc[-20:].any()
    gates["G3 생존 편향(전수)"] = g3_full(avail, alive, months_b)
    extra = {"관문": gates, "재무 합치기": merge_n, "연결/별도 엇갈려 비운 후보-달": int(sum(clash_n.get(t, 0) for t in months_b)),
             "후보 중앙값(금융업 제외)": int(np.median([len(ds.X[t]) for t in months_b])) if months_b else 0, "누적 시도": N_TRIALS}
    log(f"G2: {secb} · G3: {gates['G3 생존 편향(전수)']}")
    bad = [k for k, v in gates.items() if not v.get("pass")]
    if bad:
        main = {"code": "판정 불가", "why": f"관문 미달 {bad}"}
        log(f"판정 불가 — {bad}. 잠그지 않고 멈춘다(숫자를 계산하지 않는다)")
        return {"md": table([], main, None, [], conclusion(main, None), extra), "json": {"meta": meta(period, sha, cut), "main": main, "extra": extra}}

    sc = {k: v for k, v in E2.all_scores(ds, set(), log=log).items() if k in ("earn", "value")}
    arr = month_arrays(sc["earn"], mk, corp, months_b)                    # 후보 = 점수가 있는 종목(금융업 제외) — 기준선 모두 같은 후보
    idx = [m["t"] for m in arr]
    bh = pd.Series(L.drift_book(arr, screen=False, rebalance="never", tax_by_year=TAX_BY_YEAR, sweep_cash=True)["net"], index=idx)
    cap = pd.Series(L.cap_book(arr, tax_by_year=TAX_BY_YEAR)["net"], index=idx)

    def c1(mk_=mk, **kw):
        a, b = (L.basket(sc[x], mk_, top=TOP, keep=KEEP, tax_by_year=TAX_BY_YEAR, **kw)["net"] for x in ("earn", "value"))
        ix = a.index.intersection(b.index)
        return (a.loc[ix] + b.loc[ix]) / 2

    # 수익을 보기 전에: 잡아낼 수 있는 최소 효과(2021~24 K2_C1 − 되돌리지 않는 보유의 표준편차, 장부 G0에서 잰 값)
    mde = {"months": len(months_b), "sd(2021~24)": SD_DEV, "mde": (T_MAIN + 0.84) * SD_DEV / np.sqrt(max(len(months_b), 1))}
    extra["최소 검출 효과"] = mde
    log(f"최소 검출 효과: 월 {mde['mde'] * 100:.2f}%p ({len(months_b)}달) — 문턱은 바꾸지 않는다")

    if conn is not None:                                                 # 숫자를 계산하기 **전에** 잠근다
        oneshot.acquire(conn, "K6", plan=PLAN_ISSUE, period=period, sha=sha, reason=os.environ.get("K6_RERUN") or None)

    crisis = E5.crisis_window(cap.reindex(months_b))
    rows, ms = [], {}

    def add(key, net, base):
        m = E5.measure(net, base, months_b, cap=cap, crisis=crisis)
        ms[key] = m
        rows.append({"id": key, "name": NAMES[key], **{k: v for k, v in m.items() if not k.startswith("_")}})
        log(f"{key}: 월 초과 {(m['excess'] or 0) * 100:+.2f}%p t {m['t'] if m['t'] is not None else float('nan'):.1f} · 최악 {(m['mdd'] or 0) * 100:.0f}%/{(m['base_mdd'] or 0) * 100:.0f}%")
        return m

    c1_net = c1()
    m = add("K6_C1", c1_net, bh)
    nw = L.tstat(m["_ex"], nw_lags=3) if len(m["_ex"]) > 5 else None
    m["t"] = min(x for x in (m["t"], nw) if x is not None) if m["t"] is not None else None   # 보통 t와 Newey-West(시차 3) 중 작은 값
    rows[0]["t"], rows[0]["t_nw"] = m["t"], nw
    stress = {"슬리피지 0.30%": float((c1(cost_mult=2.0) - bh).reindex(months_b).dropna().mean()),
              "사라짐 −100%": float((c1(mks[1.0]) - bh).reindex(months_b).dropna().mean()),
              "체결 한 달 늦춤": float((c1(lag=1) - bh).reindex(months_b).dropna().mean())}
    r6 = add("K6_R6", L.basket(sc["earn"], mk, top=TOP, keep=KEEP, tax_by_year=TAX_BY_YEAR)["net"], bh)
    r4 = add("K6_R4", L.basket(sc["value"], mk, top=TOP, keep=KEEP, tax_by_year=TAX_BY_YEAR)["net"], bh)
    add("K6_CAP", c1_net, cap)
    d = m["_ex"]
    src = (float(d[d.index < pd.Timestamp("2016-01-01")].mean()) if (d.index < pd.Timestamp("2016-01-01")).any() else None,
           float(d[d.index >= pd.Timestamp("2016-01-01")].mean()) if (d.index >= pd.Timestamp("2016-01-01")).any() else None)
    main = E5.judge_c1(m) if len(months_b) >= MIN_MONTHS else {"code": "판정 불가", "why": "구간 B 60달 미만"}
    cond = conditions(m, stress, r6.get("excess"), r4.get("excess"), src) if main["code"] == "재현" else None
    extra.update({"스트레스": stress, "출처 두 쪽(신호 2012~2015 · 2016~2019)": src})

    target = {}
    sp = bench_sp500_krw(conn, p, mk.me) if conn is not None else None
    if sp is not None:
        sp_only = E2.mix_sp(pd.Series(0.0, index=months_b), sp.reindex(months_b), w=1.0)   # 같은 91달(판정 #216 — 전에는 S&P 전체 기간이었다)
        mix = E2.mix_sp(c1_net.reindex(months_b), sp.reindex(months_b), w=MIX_W)
        mixcap = E2.mix_sp(cap.reindex(months_b), sp.reindex(months_b), w=MIX_W)
        alone = E2.mix_sp(c1_net.reindex(months_b), sp.reindex(months_b), w=0.0)
        u1 = bool(mix["after_tax_cagr"] is not None and sp_only["after_tax_cagr"] is not None and (
            (mix["after_tax_cagr"] >= sp_only["after_tax_cagr"] and mix["mdd"] - sp_only["mdd"] >= -0.01)
            or (mix["after_tax_cagr"] >= sp_only["after_tax_cagr"] - 0.01 and mix["mdd"] - sp_only["mdd"] >= 0.03)))
        target = {"S&P 원화 세후": sp_only, "K6_MIX": mix, "K6_MIXCAP": mixcap, "K6_C1 혼자": alone, "U1": u1,
                  "U2": bool((mix["after_tax_cagr"] or -9) > (mixcap["after_tax_cagr"] or 9))}
        rows += [{"id": "K6_MIX", "name": NAMES["K6_MIX"], **mix, "report_only": True}, {"id": "K6_MIXCAP", "name": NAMES["K6_MIXCAP"], **mixcap, "report_only": True}]
    for r in rows:
        if r["id"] in ms:
            r["dsr"] = L.dsr_monthly(ms[r["id"]]["_ex"], N_TRIALS, TRIAL_VAR)
    con = conclusion(main, cond)
    if rows and (rows[0].get("dsr") or 0) < 0.95:
        con += " (여러 번 시도를 감안하면 우연을 배제하지 못함 — DSR < 0.95)"
    log(con)
    extra.update({"목표": target, "소요": f"{time.time() - t0:.0f}초"})
    if conn is not None:
        from quant.forecast.run import _plain
        from quant.lab.registry import DbRegistry, Experiment
        conn = fresh_conn(conn)
        reg = DbRegistry(conn)
        for r in rows:
            reg.add(Experiment(r["id"], r["name"], {"plan": PLAN_ISSUE, "track": "kr", "round": 6}, period, str(p.dates[-1].date()), sha,
                               _plain({k: v for k, v in r.items() if not k.startswith("_")} | {"conclusion": main["code"]}), False))
        conn.commit()
        conn.close()
    return {"md": table(rows, main, cond, [], con, extra), "json": {"meta": meta(period, sha, cut), "rows": rows, "main": main, "cond": cond,
                                                                    "conclusion": con, "extra": extra}}


def meta(period: str, sha: str, cut) -> dict:
    return {"plan_issue": PLAN_ISSUE, "track": "kr", "round": 6, "period": period, "code_version": sha, "data_cut": str(pd.Timestamp(cut).date()), "note": NOTE}


def table(rows: list[dict], main: dict, cond: dict | None, _unused, con: str, extra: dict) -> str:
    p = lambda v, d=2: "-" if v is None else f"{v * 100:+.{d}f}%"  # noqa: E731
    md = [f"# 한국 종목 순위 6차 — 2012~2019 금융업 제외 1회 측정 (설계 #{PLAN_ISSUE})", "", NOTE, "", "## 0. 관문", "", "| 관문 | 결과 |", "|---|---|"]
    for k, v in extra["관문"].items():
        md.append(f"| {k} | {'통과' if v.get('pass') else '미달'} — {', '.join(f'{a}: {b}' for a, b in v.items() if a != 'pass')} |")
    if "최소 검출 효과" in extra:
        md += ["", f"잡아낼 수 있는 최소 효과(수익보다 먼저): 월 {p(extra['최소 검출 효과']['mde'])}p · {extra['최소 검출 효과']['months']}달"]
    if rows:
        md += ["", "## 1. 결과", "", "| 실험 | 달 | 월 초과 (t) | 최악(실험/기준) | 위기 빼면 | 시총가중 대비 | DSR |", "|---|---|---|---|---|---|---|"]
        for r in rows:
            if r.get("report_only"):
                md.append(f"| {r['id']} {r['name']} | {r.get('months')} | 세후 연 {p(r.get('after_tax_cagr'), 1)} | 최악 {p(r.get('mdd'), 0)} | | | |")
            else:
                md.append(f"| {r['id']} {r['name']} | {r.get('months')} | {p(r.get('excess'))}p ({(r.get('t') or 0):.1f}) | "
                          f"{p(r.get('mdd'), 0)}/{p(r.get('base_mdd'), 0)} | {p(r.get('excess_no_crisis'))}p | {p(r.get('vs_cap'))}p | {(r.get('dsr') or 0):.2f} |")
    md += ["", "## 2. 판정", "", f"- 주 판정(K6_C1 − K6_BH): **{main['code']}** — {main.get('why', '')}"]
    if cond:
        md.append(f"- 추가 조건: {'전부 통과' if cond['pass'] else '미달 — ' + ', '.join(cond['fails'])}")
    md += ["", "## 3. 미리 적은 결론", "", f"- {con}", "", "봉인(신호 2025-07~)은 결과와 상관없이 열지 않는다. 이 구간은 한 번만 쓴다."]
    return "\n".join(md) + "\n"


def report(px: pd.DataFrame, fund_api: pd.DataFrame, fund_xbrl: pd.DataFrame, corp: pd.DataFrame, conn, log=print) -> dict:
    """판정 #216 '도구 손질': 수익을 다시 재지 않고(잠금과 무관) 보고표의 빈칸만 채운다.
    ① S&P 원화 세후를 6차 구간 B와 같은 달로 ② 보유율 80% 미만인 달 수 ③ 후보 가운데 업종을 모르는 종목·그중 사라진 종목 수."""
    from .run import bench_sp500_krw
    start, end, cut_ym = OOS
    px = px.copy()
    px["date"] = pd.to_datetime(px["date"])
    cut = E1.cut_date(pd.DatetimeIndex(sorted(px["date"].unique())), cut_ym)
    fund, _ = merge_fund(fund_api, fund_xbrl)
    px, fund = px[px["date"] <= cut], fund[fund["filed_date"] <= cut]
    p = P.Panel.build(px, traded_by="volume")
    avail, clash_n = {}, {}
    with patched(corp, fund, avail, clash_n):
        ds = L.build(p, fund, corp, None, None, start=DATA_START, end=end, gone_loss=GONE, log=log, **E1.UNIV)
    mk = L.market(p, ds.dates, GONE)
    months = [t for t in mk.me if pd.Timestamp(start) <= t <= pd.Timestamp(end)]
    secb = section_b(avail, months)
    mb = secb.pop("_months")
    low = [t for t in mb if float(avail[t].mean()) < NEED]
    alive = p.traded.iloc[-20:].any()
    sec = {t: P.sector_of(corp, ds.X[t].index, digits=2) for t in mb}
    unk = sorted({c for t in mb for c in sec[t].index[sec[t] == "NA"]})
    out = {"구간 B 달": len(mb), "보유율 80% 미만 달": len(low), "그 달들": [str(t.date()) for t in low],
           "업종 모르는 후보 종목": len(unk), "그중 사라진 종목": int(sum(1 for c in unk if not bool(alive.get(c, False)))),
           "연결/별도 엇갈려 비운 후보-달": int(sum(clash_n.get(t, 0) for t in mb))}
    sp = bench_sp500_krw(conn, p, mk.me) if conn is not None else None
    if sp is not None:
        out["S&P 원화 세후(같은 91달)"] = E2.mix_sp(pd.Series(0.0, index=mb), sp.reindex(mb), w=1.0)
    log(f"6차 보고 손질: {out}")
    return out
