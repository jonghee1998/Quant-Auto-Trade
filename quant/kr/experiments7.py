"""한국 7차(설계 #221): 정기보고서 원본 접수 직후 흐름 — 일 단위·사건 기반. 주문 코드 없음.

질문: 접수 다음 거래일 종가에 '영업이익이 1년 전 같은 분기보다 시총의 1% 넘게 늘어난' 종목을 사서 20거래일 들면,
같은 날 같은 돈으로 후보 전체를 산 것(같은 시점 기준선)보다 비용·거래세 뒤에 더 버는가? 초과분은 접수 직후에 몰려 있는가?

순서(설계의 '통과 기준'): 관문 G0~G4 → 최소 검출 효과(무작위 사건 200개) → `oneshot.acquire`(K7_DEV·K7_VALID·K7_CONFIRM) → 수익 → 미리 적은 결론.
관문 G0~G3 하나라도 미달이거나 개발 구간 최소 검출 효과가 월 +0.80%p를 넘으면 **잠그지 않고** 멈춘다(판정 불가).
G4(잠정실적 목록) 미달은 K7_NOPRE만 판정 불가로 두고 나머지는 진행한다.

구간(사건 접수일 기준, 미리 나눔): 개발 2012~2016(시세 2017-04 첫 거래일에서 끊음) · 검증 2017-01~2019-11(2020-03) ·
확인 2020-03~2025-04(2025-07, 검증 통과 뒤 사람 승인으로 한 번). 봉인(신호 2025-07~)은 열지 않는다.
"""
from __future__ import annotations

import os
import time

import numpy as np
import pandas as pd

from . import events as V
from . import experiments as E1
from . import experiments2 as E2
from . import experiments5 as E5
from . import experiments6 as E6
from . import lab as L
from . import panel as P

PLAN_ISSUE: int | None = 221
PREV_TRIALS, ROUND_TRIALS = 342, 8               # 가설 줄 8개(D20·D5·D60·LAG5·NEG·NOPRE·REV·REACT). 보고 전용·스트레스·대조는 세지 않는다
RERUNS = 1                                       # 측정 코드 오류로 다시 돈 횟수 — 한 번마다 시도 8을 더한다(설계 #221 '한 번만 재기')
N_TRIALS = PREV_TRIALS + ROUND_TRIALS * (1 + RERUNS)   # 358
RERUN_REASON = ("개발 실행 46754609467이 잠금·수익 계산 뒤 보고 전용 K7_MIX 단계에서 죽었다(S&P 달 열쇠를 '마지막 거래일 + MonthEnd(1)'로 만들어 "
                "달이 겹침 → reindex 오류). 장부 기록·스트레스·판정표가 남지 않았다. 열쇠를 달력 달 끝으로 고치고 보고 전용 계산이 기록을 막지 못하게 했다. 입력·조절값은 그대로.")
TH_GOOD, TH_BAD = 0.010, -0.010                  # 서프라이즈 문턱(시총의 1%) — 고정
SLOTS, HOLD, GONE = 40, 20, 0.5
TAX_BY_YEAR = E5.TAX_BY_YEAR
SLIP2 = 0.0030
PERIODS = {"dev": ("2012-01-01", "2016-12-31", "2017-04"), "valid": ("2017-01-01", "2019-11-30", "2020-03"),
           "confirm": ("2020-03-01", "2025-04-30", "2025-07")}
LOCKS = {"dev": "K7_DEV", "valid": "K7_VALID", "confirm": "K7_CONFIRM"}
HALF_SPLIT = pd.Timestamp("2015-01-01")          # 개발 앞 절반 2012~2014 · 뒤 절반 2015~2016
TH_DEV, T_DEV = 0.0040, 2.0
TH_VALID, T_VALID = 0.0020, 1.65
MDD_GAP, MISS_MAX, MDE_MAX = -0.03, 0.20, 0.0080
G0_NEED, G1_NEED, G2_NEED, G3_GAP, G4_NEED = 0.99, 0.98, 0.75, 0.10, 0.98
N_RND = 200
DIFF_T = 1.65
VAR_EDGE = {"K7_NOPRE": 0.010, "K7_REV": 0.0020, "K7_REACT": 0.0020}   # 'D20보다 나음'(NOPRE는 사건당, 나머지는 월)
MIX_W = 0.80
NAMES = {
    "K7_D20": "좋은 사건 접수 다음 날 종가 매수 · 20거래일 보유(주 실험)",
    "K7_D5": "같은 사건 · 5거래일 보유(모양)",
    "K7_D60": "같은 사건 · 60거래일 보유(모양: 사건당 초과가 20일의 1.5배 이상)",
    "K7_LAG5": "신호 뒤 6번째 거래일 매수 · 20거래일(모양: 사건당 초과가 D20의 절반 이하)",
    "K7_NEG": "나쁜 사건 20거래일 사건 연구(모양: 후보 평균보다 −1.0% 이하)",
    "K7_NOPRE": "잠정실적 공시가 없던 좋은 사건만(변형)",
    "K7_REV": "매출도 늘어난 좋은 사건만(변형)",
    "K7_REACT": "처음 이틀 반응한 좋은 사건만, 신호 + 2거래일 매수(변형)",
    "K7_RND": "무작위 사건 200개(대조, 시도 아님)",
    "K7_CAP": "D20 vs 같은 날 후보 시총 가중(보고 전용)",
    "K7_COST2": "D20 슬리피지 2배(스트레스)",
    "K7_MIX": "S&P 원화 80% + D20 20%(보고 전용)",
}
NOTE = ("금융·보험업(KSIC 64~66) 제외 한국 · 순이익 안 씀 · 원본 숫자(2011~2016 접수 XBRL, 2017~ API) · 국내 양도세 0 가정 · 연도별 거래세 · "
        "한국 배당 없음 · 업종 코드는 '지금' 기준 · 쉬는 돈은 두 장부 모두 전날 후보 시총 가중 수익(매매 비용 없음 — 두 장부 똑같이)")


# ------------------------------------------------------------------ 자료
def corp_map(corp: pd.DataFrame) -> dict:
    """종목코드 → 고유번호."""
    if not len(corp) or "corp_code" not in corp:
        return {}
    c = corp.dropna(subset=["corp_code"])
    return dict(zip(c["code"].astype(str), c["corp_code"].astype(str)))


def split_sources(fund_api: pd.DataFrame, fund_xbrl: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(XBRL, API) — 날짜 열을 맞추고 순이익은 뺀다."""
    out = []
    for f in (fund_xbrl, fund_api):
        f = f.copy() if len(f) else pd.DataFrame(columns=["code", "concept", "filed_date", "period_start", "period_end", "value", "fiscal_period"])
        for c in ("filed_date", "period_start", "period_end"):
            f[c] = pd.to_datetime(f[c])
        out.append(f[f["concept"] != "net_income"])
    return out[0], out[1]


# ------------------------------------------------------------------ 관문
def g0_match(ev: pd.DataFrame, fx: pd.DataFrame, fa: pd.DataFrame, p: P.Panel, uni: V.Universe, months: list) -> dict:
    """G0: 월말마다 후보(금융업 제외)의 '최근 사건의 영업이익 증가분'(= sue_mc × 접수 전 시총)이 6차 계산(`panel.fund_asof`, 같은 출처 줄)의
    op_income_q − op_income_q_prev와 1e-6 안으로 같은가. 둘 다 계산된 (종목, 월말)만 비교한다(연결/별도 엇갈림은 둘 다 뺀다)."""
    fx6 = fx[~((fx["period_end"] < V.FY_FLOOR) & (((fx["period_end"] - fx["period_start"]).dt.days > 300)
                                                   | fx["fiscal_period"].astype(str).str.endswith("Q4")))]
    src = {"xbrl": fx6, "api": fa}
    e = ev.sort_values(["filed_date", "period_end"])          # 최근 사건을 먼저 고르고(서프라이즈가 없는 사건도 포함) 그다음에 계산된 것만 비교한다
    codes = p.codes.astype(str)
    same = tot = 0
    for t in months:
        i = p.dates.get_loc(t)
        u = set(codes[uni.mask(i)])
        last = e[(e["filed_date"] < t) & e["code"].isin(u)]
        last = last.sort_values(["period_end", "filed_date"]).drop_duplicates("code", keep="last")
        last = last[last["sue_mc"].notna()]                  # 최근 사건이 연결/별도 엇갈림·1년 전 값 없음이면 그 (종목, 월말)은 비교하지 않는다
        for s, g in last.groupby("source"):
            a = P.fund_asof(src[s], t)
            if not len(a):
                continue
            ref = (a["op_income_q"] - a["op_income_q_prev"]).reindex(g["code"])
            mine = (g["op_q"] - g["op_q_prev"]).to_numpy()
            ok = ref.notna().to_numpy()
            r = ref.to_numpy()[ok]
            m = mine[ok]
            tot += int(ok.sum())
            same += int((np.abs(r - m) <= 1e-6 * np.maximum(np.abs(r), 1.0)).sum())
    share = same / tot if tot else None
    return {"비교한 (종목, 월말)": tot, "같은 비율": share, "pass": bool(share is not None and share >= G0_NEED)}


def g1_dates(ev: pd.DataFrame, orig: dict) -> dict:
    """G1: 사건의 접수일 = 공시 목록의 원본 첫 접수일(대상: 원본 정기보고서)."""
    hit = same = 0
    by = {"xbrl": [0, 0], "api": [0, 0]}
    for corp, pe, fp, fd, s in zip(ev["corp"], ev["period_end"], ev["fiscal_period"], ev["filed_date"], ev["source"]):
        k = V.period_key(pe, fp)
        o = orig.get((corp, k)) if k else None
        if o is None:
            continue
        hit += 1
        by[s][0] += 1
        if o == fd:
            same += 1
            by[s][1] += 1
    share = same / hit if hit else None
    return {"목록에서 찾은 사건": hit, "전체 사건": int(len(ev)), "같은 비율": share,
            "출처별(찾음, 같음)": by, "pass": bool(share is not None and share >= G1_NEED)}


def filing_universe(rows: list[dict], p: P.Panel, uni: V.Universe, corp_codes: dict, start, end) -> pd.DataFrame:
    """G2 분모: 구간 안에 접수된 원본 정기보고서 가운데, 접수 전 거래일에 후보(금융업 제외)였던 회사의 것 → (code, filed_date, year)."""
    code_of = {v: k for k, v in corp_codes.items() if str(k).endswith("0")}
    dates = p.dates.values
    ci = {c: k for k, c in enumerate(p.codes.astype(str))}
    lo, hi = pd.Timestamp(start), pd.Timestamp(end)
    out, cache = [], {}
    for r in rows:
        if r.get("revised") or not R_period(r):
            continue
        d = str(r.get("rcept_dt") or "")
        if len(d) != 8:
            continue
        t = pd.Timestamp(f"{d[:4]}-{d[4:6]}-{d[6:]}")
        code = code_of.get(r.get("corp"))
        if not (lo <= t <= hi) or code not in ci:
            continue
        i = int(np.searchsorted(dates, np.datetime64(t), side="left")) - 1
        if i < 0:
            continue
        if i not in cache:
            cache[i] = uni.mask(i)
        if cache[i][ci[code]]:
            out.append((code, t))
    return pd.DataFrame(out, columns=["code", "filed_date"]).drop_duplicates()


def R_period(r: dict) -> bool:
    from . import revisions as R
    return R.period_of(r.get("name", "")) is not None


def g2_g3(den: pd.DataFrame, ev: pd.DataFrame, alive: set) -> tuple[dict, dict]:
    """G2 사건 보유율(분모: 후보였던 회사의 원본 정기보고서, 분자: sue_mc를 계산한 사건)과 G3 생존 편향(사라진 쪽 vs 살아남은 쪽 차이)."""
    if not len(den):
        return {"보고서": 0, "pass": False}, {"pass": False}
    have = ev[ev["sue_mc"].notna()][["code", "filed_date"]].drop_duplicates().assign(ok=True)
    m = den.merge(have, on=["code", "filed_date"], how="left")
    m["ok"] = m["ok"].eq(True)
    m["year"] = m["filed_date"].dt.year
    share = float(m["ok"].mean())
    g2 = {"보고서": int(len(m)), "보유율": share, "해마다": {int(y): round(float(g["ok"].mean()), 3) for y, g in m.groupby("year")},
          "pass": bool(share >= G2_NEED)}
    live = m["code"].isin(alive)
    a, g = (float(m.loc[live, "ok"].mean()) if live.any() else None), (float(m.loc[~live, "ok"].mean()) if (~live).any() else None)
    d = (a - g) if a is not None and g is not None else None
    return g2, {"살아남은 쪽": a, "사라진 쪽": g, "차이": d, "사라진 쪽 보고서": int((~live).sum()),
                "pass": bool(d is None or abs(d) <= G3_GAP)}


def g4_prelim(ev: pd.DataFrame, done: set) -> dict:
    corps = set(ev["corp"].dropna())
    share = len(corps & done) / len(corps) if corps else None
    return {"사건 회사": len(corps), "목록 받은 비율": share, "pass": bool(share is not None and share >= G4_NEED)}


# ------------------------------------------------------------------ 측정
def measure(b: dict, months: pd.DatetimeIndex, crisis=None) -> dict:
    """장부 하나 → 달 초과(사건 − 같은 시점 기준선)와 판정 숫자."""
    me, mb = L.monthly(b["nav"]).reindex(months), L.monthly(b["nav_base"]).reindex(months)
    d = (me - mb).dropna()
    good = b["n"]["사건"]
    miss = (b["n"]["슬롯 부족"] + b["n"]["상한가·거래 없음"]) / good if good else None
    out = {"months": int(len(d)), "excess": float(d.mean()) if len(d) else None, "t": L.tstat_safe(d) if len(d) > 2 else None,
           "se": float(d.std(ddof=1) / np.sqrt(len(d))) if len(d) > 1 else None,
           "half1": float(d[d.index < HALF_SPLIT].mean()) if (d.index < HALF_SPLIT).any() else None,
           "half2": float(d[d.index >= HALF_SPLIT].mean()) if (d.index >= HALF_SPLIT).any() else None,
           "mdd": L.stats(me.dropna())["mdd"], "base_mdd": L.stats(mb.dropna())["mdd"], "cagr": L.stats(me.dropna())["cagr"],
           "base_cagr": L.stats(mb.dropna())["cagr"], "missed": miss, "n": b["n"], "liq": b["liq"], "_ex": d, "_net": me}
    if crisis is not None:
        dc = E5.drop_crisis(d, crisis)
        out["excess_no_crisis"] = float(dc.mean()) if len(dc) else None
    return out


def dev_rules(m: dict, cost2: float | None, gone100: float | None, rnd95: float | None) -> dict:
    """개발 통과 조건 1~7."""
    c = {"1 월 +0.40%p·t 2.0": bool((m["excess"] or -1) >= TH_DEV and (m["t"] or 0) >= T_DEV),
         "2 앞·뒤 절반 모두 +": bool((m.get("half1") or -1) > 0 and (m.get("half2") or -1) > 0),
         "3 위기 하나 빼도 +": bool((m.get("excess_no_crisis") or -1) > 0),
         "4 슬리피지 2배·사라짐 −100%에서 +": bool((cost2 or -1) > 0 and (gone100 or -1) > 0),
         "5 무작위 95% 분위 위": bool(rnd95 is not None and (m["excess"] or -1) > rnd95),
         "6 최악 손실 3%p 넘게 깊지 않음": bool(m["mdd"] is not None and m["base_mdd"] is not None and m["mdd"] - m["base_mdd"] >= MDD_GAP),
         "7 못 산 좋은 사건 20% 이하": bool(m.get("missed") is not None and m["missed"] <= MISS_MAX)}
    return {"rules": c, "pass": all(c.values()), "fails": [k for k, v in c.items() if not v]}


def valid_judge(m: dict, cost2: float | None) -> dict:
    x, se, t = m.get("excess"), m.get("se") or 0.0, m.get("t") or 0.0
    if x is None:
        return {"code": "판정 불가", "why": "숫자가 없다"}
    if x >= TH_VALID and t >= T_VALID and (cost2 or -1) > 0 and m["mdd"] - m["base_mdd"] >= MDD_GAP:
        return {"code": "통과", "why": f"월 {x * 100:+.2f}%p ≥ +0.20%p · t {t:.1f} ≥ 1.65 · 슬리피지 2배 + · 낙폭 기준 안"}
    if x + 1.28 * se < TH_VALID:
        return {"code": "반증", "why": f"월 {x * 100:+.2f}%p + 1.28 × 표준오차 < +0.20%p"}
    return {"code": "애매", "why": f"월 {x * 100:+.2f}%p (t {t:.1f})"}


def diff_t(a: pd.Series, b: pd.Series) -> tuple[float | None, float | None]:
    d = (a - b).dropna()
    return (float(d.mean()) if len(d) else None), (L.tstat_safe(d) if len(d) > 2 else None)


def car_months(c: pd.DataFrame) -> pd.Series:
    return c.groupby(c["entry"].dt.to_period("M"))["car"].mean() if len(c) else pd.Series(dtype=float)


def react_score(ev: pd.DataFrame, ctx: L.BookCtx) -> np.ndarray:
    """처음 이틀 반응: 신호 전 거래일 종가 → 신호 다음 거래일 종가 수익 − 같은 창의 후보(신호 전 거래일 기준) 같은 비중 평균."""
    n = len(ctx.dates)
    out, cache = [], {}
    for ci, sig in zip(ev["ci"].astype(int), ev["sig_i"].astype(int)):
        a, b = sig - 1, sig + 1
        if a < 0 or b >= n:
            out.append(np.nan)
            continue
        if a not in cache:
            u = np.flatnonzero(ctx.mask(a))
            with np.errstate(invalid="ignore", divide="ignore"):
                cache[a] = float(np.nanmean(ctx.A[b, u] / ctx.A[a, u] - 1))
        out.append(ctx.A[b, ci] / ctx.A[a, ci] - 1 - cache[a])
    return np.array(out, dtype=float)


def conclusion(stage: str, code: str) -> str:
    return {"불가": "판정 불가. 사건형 한국 실험은 자료가 생길 때까지 쉰다.",
            "개발 탈락": "정기보고서 기준 공시 직후 흐름은 비용 뒤 남지 않는다. 닫는다. 한국은 주문 없는 장부만 남는다.",
            "개발 통과": "개발 통과 — 미리 정한 줄만 검증(2017-01~2019-11)에 올린다. 검증은 한 번만 잰다.",
            "반증": "개발 구간 결과는 재현되지 않았다. 닫는다.",
            "애매": "애매. 과거 자료로 더 재지 않는다.",
            "목표 미달": "흐름은 있으나 목표 미달. 장부 보고 줄 후보(사람 결정).",
            "목표 통과": "확인 구간을 한 번 연다(사람 승인). 그 뒤에야 모의투자 후보.",
            "확인": "확인 구간 결과 — '다른 장세에서도 같은 방향인가'로만 읽는다."}[code]


# ------------------------------------------------------------------ 실행
def run_round(px: pd.DataFrame, fund_api: pd.DataFrame, fund_xbrl: pd.DataFrame, corp: pd.DataFrame, filings: list[dict],
              prelim: tuple[set, dict] | None, alive: set, conn, store=None, *, period: str, ids: set, sha: str, log=print) -> dict:
    import warnings
    warnings.filterwarnings("ignore", category=RuntimeWarning)
    from . import oneshot
    if period not in PERIODS:
        raise SystemExit("7차 period는 dev·valid·confirm")
    key = LOCKS[period]
    reason = os.environ.get("K7_RERUN") or (RERUN_REASON if "K7_RERUN" in ids else None)   # 다시 돌기는 사람이 ids에 K7_RERUN을 적을 때만
    if oneshot.taken(conn, key) and not reason:
        raise SystemExit(f"{key}: 이미 잠겨 있다 — 한 번만 잰다. 측정 코드 오류면 사람이 이유를 적어 K7_RERUN으로 넘긴다")
    prior = None
    if period in ("valid", "confirm"):
        prior = (store.get_json(f"kr/lab/k7/{'dev' if period == 'valid' else 'valid'}.json", None) if store is not None else None) or {}
        if period == "valid" and not prior.get("promoted"):
            raise SystemExit("검증에 올라간 줄이 없다(개발 결과 kr/lab/k7/dev.json) — 검증을 돌리지 않는다")
        if period == "confirm" and ("K7_CONFIRM" not in ids or not prior.get("passed")):
            raise SystemExit("확인 구간은 검증 통과 뒤 사람 승인(ids에 K7_CONFIRM)으로만 연다")
    t0 = time.time()
    start, end, cut_ym = PERIODS[period]
    px = px.copy()
    px["date"] = pd.to_datetime(px["date"])
    cut = E1.cut_date(pd.DatetimeIndex(sorted(px["date"].unique())), cut_ym)
    px = px[px["date"] <= cut]
    p = P.Panel.build(px, traded_by="volume")
    fin = E6.is_fin(corp, p.codes).to_numpy()
    uni = V.Universe(p, **E1.UNIV, drop=fin)
    ctx = L.book_ctx(p, uni)
    fx, fa = split_sources(fund_api, fund_xbrl)
    fx, fa = fx[fx["filed_date"] <= cut], fa[fa["filed_date"] <= cut]
    cm = corp_map(corp)
    ev_all = V.build_events(fx, fa, p, uni=uni, corp_of=cm, prelim=prelim)
    lo, hi = pd.Timestamp(start), pd.Timestamp(end)
    ev = ev_all[(ev_all["filed_date"] >= lo) & (ev_all["filed_date"] <= hi) & ev_all["in_universe"]].copy()
    log(f"사건: 전체 {len(ev_all)} · 구간 안 후보 {len(ev)} · sue 있음 {int(ev['sue_mc'].notna().sum())} · 연결/별도 엇갈림 {int(ev['clash'].sum())}")

    me_all = p.month_ends()
    months_g = [t for t in me_all if lo <= t <= hi]
    gates = {"G0 재현": g0_match(ev_all, fx, fa, p, uni, months_g)}
    log(f"G0: {gates['G0 재현']}")
    gates["G1 사건 날짜"] = g1_dates(ev, V.originals(filings))
    den = filing_universe(filings, p, uni, cm, lo, hi)
    gates["G2 사건 보유율"], gates["G3 생존 편향"] = g2_g3(den, ev, alive)
    g4 = g4_prelim(ev, prelim[0] if prelim else set())
    log(f"G1: {gates['G1 사건 날짜']} · G2: {gates['G2 사건 보유율']} · G3: {gates['G3 생존 편향']} · G4: {g4}")
    good = ev[ev["sue_mc"] >= TH_GOOD]
    bad = ev[ev["sue_mc"] <= TH_BAD]
    pool = ev[ev["sue_mc"].notna()]
    fin_codes = int(len(set(p.codes[fin]) & set(ev_all.loc[(ev_all["filed_date"] >= lo) & (ev_all["filed_date"] <= hi), "code"])))
    extra = {"관문": gates, "G4 잠정실적 목록": g4, "누적 시도": N_TRIALS, "사건(구간·후보)": int(len(ev)), "좋은 사건": int(len(good)),
             "나쁜 사건": int(len(bad)), "좋은 사건 비율(해마다)": {int(y): round(float((g["sue_mc"] >= TH_GOOD).mean()), 3) for y, g in pool.groupby(pool["filed_date"].dt.year)},
             "금융업이라 빠진 회사(사건 있던)": fin_codes,
             "2017~ API 사건 중 나중에 정정된 보고서": revised_share(ev, filings)}
    bad_g = [k for k, v in gates.items() if not v.get("pass")]
    meta = {"plan_issue": PLAN_ISSUE, "track": "kr", "round": 7, "period": period, "code_version": sha, "data_cut": str(cut.date()), "note": NOTE}
    if bad_g:
        log(f"판정 불가 — 관문 미달 {bad_g}. 잠그지 않고 멈춘다")
        con = conclusion("", "불가") + f" (관문 미달: {', '.join(bad_g)})"
        return {"md": table(period, [], extra, con), "json": {"meta": meta, "extra": extra, "conclusion": con}}

    start_i = int(np.searchsorted(p.dates.values, np.datetime64(lo), side="left"))
    end_i = len(p.dates) - 1
    first = int(good["sig_i"].min()) + 1 if len(good) else start_i
    allm = L.monthly(pd.Series(1.0, index=p.dates[start_i:end_i + 1])).index
    months = allm[allm >= p.dates[min(first, end_i)] + pd.offsets.MonthEnd(0)]      # 첫 좋은 사건을 산 달부터 시세 끊는 달까지(모든 줄이 같은 달)

    def book(e, **kw):
        kw.setdefault("hold", HOLD)
        return L.slot_book(e, ctx, start_i=start_i, end_i=end_i, slots=SLOTS, tax_by_year=TAX_BY_YEAR, gone_loss=kw.pop("gone_loss", GONE), **kw)

    # 수익을 보기 전에: 무작위 사건 대조 200개 → 최소 검출 효과
    rnd = []
    for s in range(N_RND):
        b = book(good, seed=s, pool=pool)
        d = (L.monthly(b["nav"]) - L.monthly(b["nav_base"])).reindex(months).dropna()
        rnd.append(d)
    sd = float(pd.concat(rnd).std(ddof=1)) if rnd else float("nan")
    rnd_means = np.array([float(d.mean()) for d in rnd])
    mde = 2.8 * sd / np.sqrt(max(len(months), 1))
    extra["최소 검출 효과"] = {"months": int(len(months)), "sd": sd, "mde": mde, "무작위 평균의 95% 분위": float(np.quantile(rnd_means, 0.95)),
                          "무작위 평균의 평균": float(rnd_means.mean())}
    log(f"최소 검출 효과: 월 {mde * 100:.2f}%p ({len(months)}달, 무작위 {N_RND}개 sd {sd * 100:.2f}%p) — 문턱은 바꾸지 않는다")
    if period == "dev" and not mde <= MDE_MAX:
        con = conclusion("", "불가") + f" (최소 검출 효과 월 {mde * 100:.2f}%p > +0.80%p)"
        log(con)
        return {"md": table(period, [], extra, con), "json": {"meta": meta, "extra": extra, "conclusion": con}}

    oneshot.acquire(conn, key, plan=PLAN_ISSUE, period=period, sha=sha, reason=reason)   # 숫자를 계산하기 **전에** 잠근다
    from .run import fresh_conn
    conn = fresh_conn(conn)

    rows, ms = [], {}
    base0 = L.monthly(book(good)["nav_base"]).reindex(months)
    crisis = E5.crisis_window(base0.dropna())

    def add(k, b, **more):
        m = measure(b, months, crisis)
        ms[k] = m
        rows.append({"id": k, "name": NAMES[k], **{a: v for a, v in m.items() if not a.startswith("_")}, **more})
        log(f"{k}: 월 초과 {(m['excess'] or 0) * 100:+.2f}%p t {(m['t'] or 0):.1f} · 최악 {(m['mdd'] or 0) * 100:.0f}%/{(m['base_mdd'] or 0) * 100:.0f}% · 못 산 {m['missed']}")
        return m

    def stress(e, **kw):
        c2 = measure(book(e, slip=SLIP2, **kw), months)["excess"]
        g1 = measure(book(e, gone_loss=1.0, **kw), months)["excess"]
        return c2, g1

    lines = {"K7_D20": (good, {})}
    if period == "dev":
        rev_ok = good[(good["rev_q"] > good["rev_q_prev"]) & good["rev_q_prev"].notna()]
        rs = react_score(good, ctx)
        lines["K7_REV"] = (rev_ok, {})
        lines["K7_REACT"] = (good[rs > 0], {"entry_lag": 2})
        if g4["pass"]:
            lines["K7_NOPRE"] = (good[good["pre"] == 0], {})
    else:
        lines = {k: v for k, v in {"K7_D20": (good, {}), "K7_REV": (good[(good["rev_q"] > good["rev_q_prev"]) & good["rev_q_prev"].notna()], {}),
                                   "K7_REACT": (good[react_score(good, ctx) > 0], {"entry_lag": 2}),
                                   "K7_NOPRE": (good[good["pre"] == 0], {})}.items() if k in prior.get("promoted" if period == "valid" else "passed", [])}
    rnd95 = extra["최소 검출 효과"]["무작위 평균의 95% 분위"]
    judged = {}
    for k, (e, kw) in lines.items():
        m = add(k, book(e, **kw))
        c2, g1 = stress(e, **kw)
        m["cost2"], m["gone100"] = c2, g1
        rows[-1].update({"슬리피지 2배": c2, "사라짐 −100%": g1, "dsr": L.dsr_monthly(m["_ex"], N_TRIALS, 0.0)})
        judged[k] = dev_rules(m, c2, g1, rnd95) if period == "dev" else valid_judge(m, c2)
        rows[-1]["판정"] = judged[k]
    shape = {}
    if period == "dev":
        add("K7_D5", book(good, hold=5))
        shape["K7_D5"] = bool((ms["K7_D5"]["excess"] or -1) > 0)
        add("K7_D60", book(good, hold=60))
        c20, c60 = L.event_car(good, ctx, h=20), L.event_car(good, ctx, h=60)
        s20, s60 = L.car_summary(c20), L.car_summary(c60)
        shape["K7_D60"] = bool(s20["mean"] is not None and s60["mean"] is not None and s60["mean"] >= 1.5 * s20["mean"] and s20["mean"] > 0)
        lag = L.car_summary(L.event_car(good, ctx, h=20, lag=6))
        shape["K7_LAG5"] = bool(s20["mean"] is not None and lag["mean"] is not None and s20["mean"] > 0 and lag["mean"] <= 0.5 * s20["mean"])
        neg = L.car_summary(L.event_car(bad, ctx, h=20))
        shape["K7_NEG"] = bool(neg["mean"] is not None and neg["mean"] <= -0.010)
        extra["사건 연구(비용 전)"] = {"20일": s20, "60일": s60, "6번째 날 매수 20일": lag, "나쁜 사건 20일": neg}
        if g4["pass"]:
            cn, cp = L.event_car(good[good["pre"] == 0], ctx, h=20), L.event_car(good[good["pre"] == 1], ctx, h=20)
            dm, dt = diff_t(car_months(cn), car_months(cp))
            extra["사건 연구(비용 전)"]["잠정 없음 − 있음"] = {"없음": L.car_summary(cn), "있음": L.car_summary(cp), "차이": dm, "t": dt}
            ms["_pre"] = measure(book(good[good["pre"] == 1]), months)
            extra["잠정 있던 사건 장부"] = {k: v for k, v in ms["_pre"].items() if not k.startswith("_")}
        else:
            extra["K7_NOPRE"] = "판정 불가(G4 잠정실적 목록 미달)"
        add("K7_CAP", book(good, base="cap"))
        extra["모양(미리 적은 문장대로 맞음/틀림)"] = shape
    # 변형의 'D20보다 나음'
    promoted = []
    if period == "dev" and judged.get("K7_D20", {}).get("pass"):
        promoted.append("K7_D20")
        cand = []
        for k in ("K7_NOPRE", "K7_REV", "K7_REACT"):
            if k not in judged or not judged[k]["pass"]:
                continue
            if k == "K7_NOPRE":
                x = extra["사건 연구(비용 전)"].get("잠정 없음 − 있음", {})
                dm, dt = x.get("차이"), x.get("t")
            else:
                dm, dt = diff_t(ms[k]["_ex"], ms["K7_D20"]["_ex"])
            if dm is not None and dt is not None and dm >= VAR_EDGE[k] and dt >= DIFF_T:
                cand.append((dt, k))
        if cand:
            promoted.append(max(cand)[1])
    extra["검증에 올림"] = promoted

    target = {}
    main_k = "K7_D20" if "K7_D20" in ms else next(iter(ms), None)
    try:                                                                # 보고 전용: 여기서 오류가 나도 장부 기록을 막지 않는다
        from .run import bench_sp500_krw
        sp = bench_sp500_krw(conn, p, list(me_all)) if conn is not None else None
        if sp is not None and main_k:
            spc = sp_calendar(sp).reindex(months)
            net = ms[main_k]["_net"]
            sp_only = E2.mix_sp(pd.Series(0.0, index=months), spc, w=1.0)
            mix = E2.mix_sp(net, spc, w=MIX_W)
            target = {"S&P 원화 세후(같은 달)": sp_only, "K7_MIX": mix,
                      "목표": bool(mix["after_tax_cagr"] is not None and sp_only["after_tax_cagr"] is not None and mix["after_tax_cagr"] >= sp_only["after_tax_cagr"]
                                 and (mix["mdd"] or 0) - (sp_only["mdd"] or 0) >= MDD_GAP)}
            rows.append({"id": "K7_MIX", "name": NAMES["K7_MIX"], **mix, "report_only": True})
    except Exception as e:  # noqa: BLE001
        target = {"오류(보고 전용)": f"{type(e).__name__}: {str(e)[:120]}"}
        log(f"K7_MIX 계산 실패(보고 전용, 기록은 계속): {type(e).__name__}")
    extra["목표"] = target

    if period == "dev":
        con = conclusion("", "개발 통과" if promoted else "개발 탈락")
        if promoted:
            con += f" 올린 줄: {', '.join(promoted)}."
        if (judged.get("K7_D20") or {}).get("fails") == ["7 못 산 좋은 사건 20% 이하"]:
            con = conclusion("", "불가") + " (용량 부족: 못 산 좋은 사건 20% 초과)"
    elif period == "valid":
        codes = {k: v["code"] for k, v in judged.items()}
        passed = [k for k, v in codes.items() if v == "통과"]
        if passed:
            con = conclusion("", "목표 통과" if target.get("목표") else "목표 미달")
        elif codes and all(v == "반증" for v in codes.values()):
            con = conclusion("", "반증")
        else:
            con = conclusion("", "애매")
        extra["검증 통과"] = passed
    else:
        con = conclusion("", "확인")
    d20 = ms.get("K7_D20")
    if d20 is not None and (rows[0].get("dsr") or 0) < 0.95:
        con += " (여러 번 시도를 감안하면 우연을 배제하지 못함 — DSR < 0.95)"
    log(con)
    extra["소요"] = f"{time.time() - t0:.0f}초"
    if store is not None:
        store.put_json(f"kr/lab/k7/{period}.json", {"promoted": promoted, "passed": extra.get("검증 통과", []), "conclusion": con, "sha": sha})
    if conn is not None:
        from quant.forecast.run import _plain
        from quant.lab.registry import DbRegistry, Experiment
        reg = DbRegistry(conn)
        for r in rows:
            reg.add(Experiment(r["id"], r["name"], {"plan": PLAN_ISSUE, "track": "kr", "round": 7}, period, str(p.dates[-1].date()), sha,
                               _plain({a: v for a, v in r.items() if not a.startswith("_")} | {"conclusion": con}), False))
        conn.commit()
    return {"md": table(period, rows, extra, con), "json": {"meta": meta, "rows": rows, "extra": extra, "conclusion": con}}


def sp_calendar(sp: pd.Series) -> pd.Series:
    """`run.bench_sp500_krw`의 달 수익(열쇠 = 신호 달의 마지막 **거래일**, 값 = 그다음 달 보유) → 열쇠를 보유한 달의 **달력 달 끝**으로.
    마지막 거래일 + MonthEnd(1)은 거래일이 달 끝이 아닐 때 같은 달 끝이 되어 달이 겹친다(개발 실행 46754609467의 오류)."""
    idx = pd.DatetimeIndex([pd.Timestamp(t) + pd.offsets.MonthBegin(1) + pd.offsets.MonthEnd(0) for t in sp.index])
    return pd.Series(sp.to_numpy(), index=idx)


def revised_share(ev: pd.DataFrame, filings: list[dict]) -> float | None:
    """2017~ API 쪽 사건 가운데 나중에 정정된 보고서의 비율(`revisions.revised_originals`)."""
    from . import revisions as R
    rv = R.revised_originals(filings)
    a = ev[ev["source"] == "api"]
    if not len(a):
        return None
    hit = sum(1 for c, pe, fp in zip(a["corp"], a["period_end"], a["fiscal_period"]) if (c, V.period_key(pe, fp)) in rv)
    return hit / len(a)


def table(period: str, rows: list[dict], extra: dict, con: str) -> str:
    p = lambda v, d=2: "-" if v is None else f"{v * 100:+.{d}f}%"  # noqa: E731
    md = [f"# 한국 7차 — 공시 직후 흐름 ({period}, 설계 #{PLAN_ISSUE})", "", NOTE, "", "## 0. 관문", "", "| 관문 | 결과 |", "|---|---|"]
    for k, v in extra["관문"].items():
        md.append(f"| {k} | {'통과' if v.get('pass') else '미달'} — {', '.join(f'{a}: {b}' for a, b in v.items() if a != 'pass')} |")
    g4 = extra.get("G4 잠정실적 목록") or {}
    md.append(f"| G4 잠정실적 목록 | {'통과' if g4.get('pass') else '미달(K7_NOPRE만 판정 불가)'} — 목록 받은 비율 {g4.get('목록 받은 비율')} |")
    if "최소 검출 효과" in extra:
        x = extra["최소 검출 효과"]
        md += ["", f"최소 검출 효과(수익보다 먼저): 월 {p(x['mde'])}p · {x['months']}달 · 무작위 95% 분위 {p(x['무작위 평균의 95% 분위'])}p"]
    if rows:
        md += ["", "## 1. 결과", "", "| 실험 | 달 | 월 초과 (t) | 최악(실험/기준) | 위기 빼면 | 슬리피지 2배 | 못 산 비율 | DSR |", "|---|---|---|---|---|---|---|---|"]
        for r in rows:
            if r.get("report_only"):
                md.append(f"| {r['id']} {r['name']} | {r.get('months')} | 세후 연 {p(r.get('after_tax_cagr'), 1)} | 최악 {p(r.get('mdd'), 0)} | | | | |")
                continue
            md.append(f"| {r['id']} {r['name']} | {r.get('months')} | {p(r.get('excess'))}p ({(r.get('t') or 0):.1f}) | {p(r.get('mdd'), 0)}/{p(r.get('base_mdd'), 0)} | "
                      f"{p(r.get('excess_no_crisis'))}p | {p(r.get('슬리피지 2배'))}p | {'-' if r.get('missed') is None else f'{r['missed']:.0%}'} | "
                      f"{(r.get('dsr') or 0):.2f} |")
    for k in ("사건 연구(비용 전)", "모양(미리 적은 문장대로 맞음/틀림)", "검증에 올림", "목표"):
        if extra.get(k):
            md += ["", f"- {k}: {extra[k]}"]
    md += ["", "## 미리 적은 결론", "", f"- {con}", "", "봉인(신호 2025-07~)은 열지 않는다. 각 구간은 한 번만 잰다."]
    return "\n".join(md) + "\n"
