"""설계 #247(골든크로스 판단, 사용자 제안) 한국 쪽 — 진단·기준선·해석만. 시도 0(누적 363 그대로), 잠금 없음, 올릴 수 있는 줄 없음.

- K200P: 한국 지수 대역 — 유가증권 보통주 가운데 6월·12월 마지막 거래일 **전날** 시총 상위 200, 시총 가중, 등락률을 이어 붙임(배당 없음).
- GC_D3: K200P(2010~2019)·KODEX 200 실제 시세(2020-01~2025-06, 봉인 2025-07~은 읽지 않음)에서 골든크로스 상태 vs 200일선 상태.
- KB_MIX: 'S&P 원화 80% + 한국 지수 20%'(한국 몫 15~25% 밖이면 20%로 되맞춤)를 같은 달 S&P 원화 100%와 비교 — 세후, 배당 0과 한국 쪽 연 +2.0%p 두 가지.
  KB_MIX_CAP은 한국 몫을 '그냥 들고 있기 cap'으로 바꾼 판. 구간 B(2010~2019-11)는 9차 검증 구간의 시장 수익을 본다(LAB_RESULTS에 적음).
- KR_REV20: K9_UP 사건의 20일 칸 대비 수익을, 잠정실적·정기보고서가 없는 날 같은 크기로 반응한 종목(대조)과 비교 — 반등이 정보인지 단기 되돌림인지.
"""
from __future__ import annotations

import hashlib
import time

import numpy as np
import pandas as pd

from quant.forecast import cross_diag as G

from . import chars as C
from . import events as V
from . import experiments as E1
from . import experiments2 as E2
from . import experiments6 as E6
from . import experiments7 as E7
from . import experiments9 as E9
from . import lab as L
from . import panel as P

PLAN_ISSUE = 247
TRIALS = 363                                       # 이번에 쓰는 시도 0
SEAL = pd.Timestamp("2025-06-30")
K_FEE_Y, K_COST, K_DIV = 0.0005, 0.0005, 0.02      # 한국 지수 ETF 보수 연·편도 비용·배당 민감도(연)
W_KR, BAND = 0.20, (0.15, 0.25)
MIX_A, MIX_B = ("2012-01-01", "2016-12-31"), ("2010-01-01", "2019-11-30")
REV_BUCKETS = (0.03, 0.06, 0.10)
REV_WIN, REV_QUIET, REV_MAX, REV_MIN_N = 10, 20, 3, 300


# ------------------------------------------------------------------ K200P
def k200p(p: P.Panel, gone_day: np.ndarray, n_top: int = 200, gone_loss: float = 0.5, kospi_at: np.ndarray | None = None) -> tuple[pd.Series, dict]:
    """한국 지수 대역의 날별 지수. 구성은 6·12월 마지막 거래일의 **전날** 시총으로 정하고 다음 거래일부터 쓴다(시작은 첫날 시총).
    kospi_at(날 × 종목): 그날 유가증권 시장이었나(그 시점 값, 판정 #252). 없으면 마지막으로 본 시장."""
    common = p.common.reindex(p.codes).fillna(False).to_numpy(dtype=bool)
    kospi_last = (p.market.reindex(p.codes) == "KOSPI").to_numpy() & common
    mc = p.mcap.to_numpy()
    R = np.nan_to_num(p.ret.to_numpy(), nan=0.0)
    tr = p.traded.to_numpy(dtype=bool)
    dates = p.dates
    recon = {i for i in range(1, len(dates) - 1) if dates[i].month in (6, 12) and dates[i + 1].month != dates[i].month}

    def pick(i):
        kospi = (kospi_at[i] & common) if kospi_at is not None else kospi_last
        m = np.where(kospi & tr[i] & np.isfinite(mc[i]), mc[i], -np.inf)
        top = np.argsort(-m)[:n_top]
        return top[np.isfinite(m[top])]
    mem, nav, out, comp = pick(0), 1.0, [1.0], {}
    for d in range(1, len(dates)):
        w = np.nan_to_num(mc[d - 1, mem])
        if w.sum() > 0:
            r = R[d, mem]
            g = gone_day[mem] == d
            r = np.where(g, -gone_loss, r)
            nav *= 1 + float(w @ r / w.sum())
        out.append(nav)
        if d in recon:
            mem = pick(d - 1)                         # 전날 시총
            comp[str(dates[d].date())] = frozenset(p.codes[mem].astype(str))
    return pd.Series(out, index=dates), comp


# ------------------------------------------------------------------ KB_MIX
def mix_band(kr: pd.Series, sp: pd.Series, *, w_kr: float = W_KR, band=BAND, div: float = 0.0, start: float = 1e8) -> dict:
    """S&P 원화(달 수익) 1−w + 한국 지수(달 수익) w. 달 끝마다 한국 몫이 band 밖이면 w로 되맞춘다.
    S&P 쪽은 `experiments2.mix_sp`와 같은 비용·세금(편도 US_COST, 판 만큼의 이익에 22%, 연 250만 공제, 평균 단가, 끝에 다 팔고 세금).
    한국 쪽은 ETF: 편도 0.05%, 매매차익 비과세, 보수 연 0.05%(달마다 1/12), 배당 민감도는 달마다 div/12를 더한다."""
    d = pd.concat([kr, sp], axis=1, keys=["k", "s"]).dropna()
    if len(d) < 3:
        return {"months": int(len(d)), "after_tax_cagr": None, "mdd": None}
    S = start * (1 - w_kr) * (1 - E2.US_COST)
    basis = S
    K = start * w_kr * (1 - K_COST)
    year, gain_year, tax_paid, nav = d.index[0].year, 0.0, 0.0, []

    def settle(g):
        return E2.US_TAX * max(g - E2.US_FREE, 0.0)
    for t, row in d.iterrows():
        if t.year != year:
            tax = settle(gain_year)
            S, basis, tax_paid, gain_year, year = S - tax, basis * (1 - tax / S) if S > 0 else basis, tax_paid + tax, 0.0, t.year
        S *= 1 + row["s"]
        K *= (1 + row["k"] + div / 12) * (1 - K_FEE_Y / 12)
        tot = S + K
        if w_kr > 0 and not (band[0] <= K / tot <= band[1]):
            x = K - tot * w_kr                              # > 0이면 한국을 팔아 S&P를 산다
            if x > 0:
                K -= x
                buy = x * (1 - K_COST) * (1 - E2.US_COST)
                S, basis = S + buy, basis + buy
            else:
                y = -x                                      # S&P를 판다
                gain_year += y * (1 - basis / S)
                basis *= 1 - y / S
                S -= y
                K += y * (1 - E2.US_COST) * (1 - K_COST)
        nav.append(S + K)
    gain_year += S * (1 - E2.US_COST) - basis
    tax = settle(gain_year)
    final = S * (1 - E2.US_COST) - tax + K * (1 - K_COST)
    nav = pd.Series(nav, index=d.index)
    peak = np.maximum(nav.cummax(), start)
    return {"months": int(len(d)), "after_tax_cagr": float((final / start) ** (12 / len(d)) - 1), "mdd": float((nav / peak - 1).min()),
            "tax": float(tax_paid + tax)}


def kb_verdict(rows: dict) -> str:
    """설계 #247 표: 두 구간 모두(배당 +2%p 민감도에서도) 섞은 것이 S&P보다 0.3%p 넘게 낮고 최악 손실 개선 2%p 미만 → 한국 몫 0 권고."""
    def gap(x):
        return (x["mix"]["after_tax_cagr"] - x["sp"]["after_tax_cagr"], x["mix"]["mdd"] - x["sp"]["mdd"])
    allg = [gap(v) for v in rows.values() if v["mix"].get("after_tax_cagr") is not None and v["sp"].get("after_tax_cagr") is not None]
    if not allg:
        return "계산 불가"
    if all(c < -0.003 and m < 0.02 for c, m in allg):
        return "한국 몫 0 권고(사람 결정). 한국 지수 골든크로스도 닫는다."
    if any(c >= -0.003 and m > 0.03 for c, m in allg):
        return "분산 용도로 한국 지수 20%는 고려할 만함 → 다음 라운드에 한 줄만 설계 허용(데드크로스 때 원화 현금, 시도 +1)."
    return "애매 — 한국 몫은 사람 결정. 골든크로스는 돌리지 않음."


# ------------------------------------------------------------------ KR_REV20
def cand_features(A: np.ndarray, gone: np.ndarray, peers, c: int, g: int) -> tuple[float, float]:
    """후보(c, g)의 반응(g−1 → g+1)과 발표 전 20일(g−21 → g−1) 칸 대비 수익. g+1 뒤 시세는 읽지 않는다."""
    pe = np.asarray(peers(c, g + 2), dtype=int)
    if not len(pe) or g - 21 < 0:
        return np.nan, np.nan

    def rel(a, b):
        with np.errstate(invalid="ignore", divide="ignore"):
            r = A[b, c] / A[a, c] - 1
            rp = A[b, pe] / A[a, pe] - 1
        gb = (gone[pe] > a) & (gone[pe] <= b)
        rp = np.where(gb, (1 + rp) * 0.5 - 1, rp)
        return float(r - np.nanmean(rp))
    return rel(g - 1, g + 1), rel(g - 21, g - 1)


def bucket(x: float) -> int:
    return int(np.searchsorted(REV_BUCKETS, x, side="right")) - 1     # 0: +3~6%, 1: +6~10%, 2: >10%, −1: +3% 미만


def _h(c: int, g: int) -> str:
    return hashlib.md5(f"{c}:{g}".encode()).hexdigest()


def pick_controls(up: pd.DataFrame, A, gone, peers, busy: dict, n_days: int) -> tuple[pd.DataFrame, dict]:
    """사건마다 같은 칸(맞수)·같은 반응 구간·같은 발표 전 3분위·±10거래일에서, 앞뒤 20거래일 안 잠정실적·정기보고서가 없는 종목-날짜를 해시 순으로 최대 3개."""
    pre_up = np.array([cand_features(A, gone, peers, c, f)[1] for c, f in zip(up["ci"].astype(int), up["f"].astype(int))])
    edges = np.nanquantile(pre_up, [1 / 3, 2 / 3])
    terc = lambda x: int(np.searchsorted(edges, x, side="right"))  # noqa: E731
    rows, stat = [], {"사건": 0, "대조 0개": 0}
    for (c0, f, rc), pre in zip(zip(up["ci"].astype(int), up["f"].astype(int), up["react"]), pre_up):
        stat["사건"] += 1
        want = (bucket(rc), terc(pre))
        got = []
        cands = [(c, g) for c in np.asarray(peers(c0, f + 2), dtype=int) for g in range(f - REV_WIN, f + REV_WIN + 1)]
        for c, g in sorted(cands, key=lambda x: _h(*x)):
            if g < 22 or g + 2 + 20 >= n_days:
                continue
            b = busy.get(int(c))
            if b is not None and len(b) and ((b >= g - REV_QUIET) & (b <= g + REV_QUIET)).any():
                continue
            r, pr = cand_features(A, gone, peers, int(c), g)
            if np.isnan(r) or r < REV_BUCKETS[0] or (bucket(r), terc(pr)) != want:
                continue
            got.append((int(c), g + 1, f, c0))
            if len(got) >= REV_MAX:
                break
        if not got:
            stat["대조 0개"] += 1
        rows += got
    return pd.DataFrame(rows, columns=["ci", "sig_i", "f_of", "ci_of"]), stat


def paired_rev(up: pd.DataFrame, ctrl: pd.DataFrame, ctx, peers) -> dict:
    """판정 #252 2번: 대조가 있는 사건만 같은 사건끼리 짝지어(사건 car − 그 사건 대조 car 평균) 차이를 낸다.
    시즌 묶음 평균·t, 중앙값, 5% 절사평균, 사건 수 가중 평균. 잴 힘(2.8 × 시즌 sd ÷ √시즌)을 먼저 적고, 그것이 0.5%p를 넘으면 '가를 수 없음(잴 힘 없음)'."""
    def one(ci, sig):
        c = L.event_car(pd.DataFrame({"ci": [ci], "sig_i": [sig]}), ctx, h=20, lag=1, bench=peers)
        return (c["car"].iloc[0], c["entry"].iloc[0]) if len(c) else (np.nan, None)
    rows = []
    keys = ["f_of", "ci_of"] if "ci_of" in ctrl else ["f_of"]
    for k, g in ctrl.groupby(keys):
        f, c0 = (k if isinstance(k, tuple) and len(k) == 2 else (k[0] if isinstance(k, tuple) else k, None))
        e = up[(up["f"] == f) & ((up["ci"] == c0) if c0 is not None else True)]
        if not len(e):
            continue
        ce, ent = one(int(e["ci"].iloc[0]), int(e["sig_i"].iloc[0]))
        cs = [one(int(c), int(s))[0] for c, s in zip(g["ci"], g["sig_i"])]
        cs = [x for x in cs if np.isfinite(x)]
        if np.isfinite(ce) and cs and ent is not None:
            rows.append((ent, ce - float(np.mean(cs))))
    if not rows:
        return {"짝": 0, "결론": "판정 불가(짝 없음)"}
    d = pd.DataFrame(rows, columns=["entry", "car"])
    ss = L.season_stats(d)
    x = d["car"].to_numpy()
    lo, hi = np.quantile(x, [0.05, 0.95])
    out = {"짝": int(len(d)), "시즌": ss, "중앙값": float(np.median(x)), "5% 절사평균": float(x[(x >= lo) & (x <= hi)].mean()),
           "사건 수 가중 평균": float(x.mean())}
    mde = ss.get("mde")
    if len(d) < REV_MIN_N:
        out["결론"] = f"판정 불가(짝 {len(d)}개 < {REV_MIN_N})"
    elif mde is None or mde > 0.005:
        out["결론"] = f"가를 수 없음(잴 힘 없음 — 최소 검출 효과 {(mde or 0) * 100:.2f}%p > 0.5%p). 잠정 숫자는 받지 않는다(크기가 g*에 못 미침)."
    elif abs(ss["mean"]) <= 0.005:
        out["결론"] = "잠정실적 반등은 대부분 단기 되돌림 — 정보 효과로 보지 않음. 잠정실적 숫자 받기는 하지 않는다."
    elif ss["mean"] > 0.005 and (ss.get("t") or 0) >= 2:
        out["결론"] = "정보 성분이 있어 보이지만 크기가 g*(3.29%)에 못 미친다. 개발 구간 사건형은 닫힌 채로 둔다."
    else:
        out["결론"] = "가를 수 없음."
    return out


# ------------------------------------------------------------------ 실행
def run_round(px, fund_api, fund_xbrl, corp, filings, prelim, alive, conn, store=None, *, period: str, ids: set, sha: str, log=print) -> dict:
    import warnings
    warnings.filterwarnings("ignore", category=RuntimeWarning)
    t0 = time.time()
    px = px.copy()
    px["date"] = pd.to_datetime(px["date"])
    px = px[px["date"] <= SEAL]                                         # 봉인(2025-07~)은 읽지 않는다
    extra: dict = {"시도": "0(진단·기준선·해석)", "누적 시도": TRIALS}
    out_lines: list[str] = []

    # K200P·GC_D3·KB_MIX — 2010~2020-06 패널
    pk = P.Panel.build(px[px["date"] <= "2020-06-30"], traded_by="volume")
    fin_k = E6.is_fin(corp, pk.codes).to_numpy()
    uk = V.Universe(pk, **E1.UNIV, drop=fin_k)
    ck = L.book_ctx(pk, uk)
    pxk = px[px["date"] <= "2020-06-30"]
    mk = (pxk.assign(k=pxk["market"] == "KOSPI").pivot_table(index="date", columns="code", values="k", aggfunc="last")
          .reindex(index=pk.dates, columns=pk.codes).fillna(False).to_numpy(dtype=bool))
    idx, comp = k200p(pk, ck.gone_day, kospi_at=mk)
    extra["K200P 구성"] = {"재구성 횟수": len(comp), "종목 수(처음 세 번)": [len(v) for v in list(comp.values())[:3]]}
    kodex = None
    spy = None
    try:
        if conn is not None:
            with conn.cursor() as cur:
                cur.execute("""select p.date, p.close * coalesce(p.adj_factor, 1) from prices_daily p join instruments i on i.id = p.instrument_id
                               where i.market = 'KR' and (i.code = '069500' or i.name = 'KODEX 200') and p.date <= %s order by p.date""", (SEAL.date(),))
                kd = cur.fetchall()
            if kd:
                kodex = pd.Series([float(v) for _, v in kd], index=pd.to_datetime([d for d, _ in kd]))
            from quant.lab.cli import load_prices
            spy = load_prices(conn)[0].get("SPY")
    except Exception as e:  # noqa: BLE001
        log(f"DB 시세 읽기 실패: {type(e).__name__}")
    k_in = idx[(idx.index >= "2010-01-01") & (idx.index <= "2019-12-31")]
    gc3 = {"K200P 2010~2019 전체": G.agreement(G.cross_state(k_in), G.trend_state_series(k_in, band=0.02))}
    k1216 = idx[(idx.index >= "2011-01-01") & (idx.index <= "2016-12-31")]
    g1216 = G.cross_state(k1216)
    g1216 = g1216[g1216.index >= "2012-01-01"]
    gc3["K200P 2012~2016 골든크로스 연 전환"] = float(g1216.dropna().diff().abs().sum() / (len(g1216.dropna()) / 252)) if len(g1216.dropna()) else None
    if spy is not None:
        gs = G.cross_state(spy.dropna())
        gs = gs[(gs.index >= "2004-01-01") & (gs.index <= "2017-12-31")].dropna()
        gc3["SPY 2004~2017 골든크로스 연 전환"] = float(gs.diff().abs().sum() / (len(gs) / 252)) if len(gs) else None
    if kodex is not None and len(kodex) > 250:
        kk = kodex[kodex.index >= "2019-01-01"]
        st_g, st_t = G.cross_state(kk), G.trend_state_series(kk, band=0.02)
        cut = lambda x: x[x.index >= "2020-01-01"]  # noqa: E731
        gc3["KODEX 200 2020-01~2025-06"] = G.agreement(cut(st_g), cut(st_t))
        a = pd.concat([idx.pct_change(), kodex.pct_change()], axis=1, keys=["p", "k"]).dropna()
        a = a[(a.index >= "2020-01-01") & (a.index <= "2020-06-30")]
        gc3["이음새 2020-01~06(보고)"] = {"일수익 상관": float(a["p"].corr(a["k"])) if len(a) > 5 else None,
                                       "연 차이(대역−실제)": float((a["p"].mean() - a["k"].mean()) * 252) if len(a) else None}
    else:
        gc3["KODEX 200 2020-01~2025-06"] = "자료 없음"
    extra["GC_D3"] = gc3
    if (gc3.get("K200P 2012~2016 골든크로스 연 전환") or 0) > (gc3.get("SPY 2004~2017 골든크로스 연 전환") or 1e9):
        out_lines.append("한국 박스권에서는 흔들림이 많아 지수 타이밍 가설은 비용·뒷북에 더 불리하다.")
    log(f"GC_D3: {gc3}")

    from .run import bench_sp500_krw, fresh_conn
    conn = fresh_conn(conn)                                             # 앞 계산이 길어 연결이 쉬다 끊기지 않게
    kb = {}
    try:
        me = list(pk.month_ends())
        sp = E7.sp_calendar(bench_sp500_krw(conn, pk, me)) if conn is not None else None
        km = L.monthly(idx)
        hb = L.hold_bench(ck, 1, len(pk.dates) - 1)
        kc = L.monthly(hb["cap"])
        for nm, (a, b) in (("A 2012~2016", MIX_A), ("B 2010~2019-11", MIX_B)):
            months = [t for t in km.index if pd.Timestamp(a) <= t <= pd.Timestamp(b) + pd.offsets.MonthEnd(0)]   # 보유 달 = 구간 안 달력 달(판정 #252: 꼬리표 맞춤)
            for dv in (0.0, K_DIV):
                for side, ser in (("KB_MIX", km), ("KB_MIX_CAP", kc)):
                    k = f"{side} {nm} 배당{'+2%p' if dv else '0'}"
                    if sp is None:
                        kb[k] = {"상태": "S&P 없음"}
                        continue
                    s_ = sp.reindex(months)
                    kb[k] = {"mix": mix_band(ser.reindex(months), s_, div=dv), "sp": mix_band(ser.reindex(months), s_, w_kr=0.0),
                             "한국 혼자 연": L.stats(ser.reindex(months))["cagr"]}
    except Exception as e:  # noqa: BLE001
        kb["오류"] = f"{type(e).__name__}: {str(e)[:100]}"
    extra["KB_MIX"] = kb
    v1 = kb_verdict({k: v for k, v in kb.items() if k.startswith("KB_MIX ") and "mix" in v})
    v2 = kb_verdict({k: v for k, v in kb.items() if k.startswith("KB_MIX_CAP") and "mix" in v})
    extra["KB_MIX 결론"], extra["KB_MIX_CAP 결론"] = v1, v2
    out_lines.append(v1 if v1 == v2 else f"{v1} (단, KB_MIX_CAP은 '{v2}' — 대역에 따라 다름, 다음 라운드 허용하지 않음)")
    log(f"KB_MIX: {v1} / CAP: {v2}")

    # KR_REV20 — 9차와 같은 개발 자료(2017-04에서 끊음)
    try:
        cut9 = E1.cut_date(pd.DatetimeIndex(sorted(px["date"].unique())), "2017-04")
        p = P.Panel.build(px[px["date"] <= cut9], traded_by="volume")
        uni = V.Universe(p, **E1.UNIV, drop=E6.is_fin(corp, p.codes).to_numpy())
        ctx = L.book_ctx(p, uni)
        fx, fa = E7.split_sources(fund_api, fund_xbrl)
        fx, fa = fx[fx["filed_date"] <= cut9], fa[fa["filed_date"] <= cut9]
        cm = E7.corp_map(corp)
        per = V.build_events(fx, fa, p, uni=uni, corp_of=cm, prelim=None)
        pe_all, _ = V.prelim_events(prelim, cm, p, uni, per)
        lo, hi = pd.Timestamp("2012-01-01"), pd.Timestamp("2016-12-31")
        ev = pe_all[(pe_all["filed"] >= lo) & (pe_all["filed"] <= hi)].reset_index(drop=True)
        cells = C.Cells(ctx.mask, ctx.mcap, ctx.A, C.ttm_matrix(C.quarter_table(fx, fa), p))
        rule = E9.PEER_RULES[E9.PEER_RULE]
        peers = C.Peers(cells, pe_all[["ci", "sig_i"]].assign(sig_i=pe_all["f"]), rule["scheme"], excl_days=rule["excl_days"])
        ev["react"] = V.reaction(ev, ctx.A, ctx.gone_day, peers)
        up = ev[ev["react"] >= E9.TH_UP].reset_index(drop=True)
        busy: dict[int, list] = {}
        for c, f in zip(pe_all["ci"].astype(int), pe_all["f"].astype(int)):
            busy.setdefault(c, []).append(f)
        for c, s_ in zip(per["ci"].astype(int), per["sig_i"].astype(int)):
            busy.setdefault(c, []).append(s_)
        busy = {k: np.array(sorted(v)) for k, v in busy.items()}
        ctrl, st = pick_controls(up, ctx.A, ctx.gone_day, peers, busy, len(p.dates))
        rev = paired_rev(up, ctrl, ctx, peers)
        rev.update({"대조 수": int(len(ctrl)), **st})
        rev["주의"] = "대조의 '앞뒤 20일 안 공시 없음'은 표본 정의라 앞날 정보가 들어간다 — 매매 규칙이 아니다."
    except Exception as e:  # noqa: BLE001
        rev = {"오류": f"{type(e).__name__}: {str(e)[:120]}"}
    extra["KR_REV20"] = rev
    if rev.get("결론"):
        out_lines.append("KR_REV20: " + rev["결론"])
    log(f"KR_REV20: {rev}")
    extra["소요"] = f"{time.time() - t0:.0f}초"
    md = ["# 설계 #247 한국 쪽 — 골든크로스·분산·반등 진단(시도 0)", ""] + [f"- {k}: {v}" for k, v in extra.items()]
    md += ["", "## 미리 적은 결론", ""] + [f"- {x}" for x in out_lines]
    return {"md": "\n".join(md) + "\n", "json": {"meta": {"plan_issue": PLAN_ISSUE, "code_version": sha}, "extra": extra, "conclusion": out_lines}}
