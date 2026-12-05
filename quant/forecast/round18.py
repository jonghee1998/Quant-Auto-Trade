"""18차(Fable 설계 #341) — 돈의 흐름(ETF 좌수) 둘째 라운드. lab-kr `ids=R18_GATES`·`R18_DIAG`·`R18`·`R18C`.

① F 가족(F1~F4 + 조건부 M1~M3, 함께 'FM'): 17차 F 가설을 사람 결정(2026-12-05)대로 국내에서 거래대금을 넘는 6개 업종 그릇
   (XLE·XLF·XLI·XLK·XLP·XLV)으로 잰다. 미국 좌수(SSGA)·달러·기준 SPY, 발견 2006 중반~2018-12, 확인 R18C 2019-01~2025-06(1칸만).
② K 가족(K1·K2): 국내 상장 환노출 미국 주식 ETF를 기초지수별 '지수 묶음'으로 나눠, 평소보다 돈이 덜 들어온 묶음 들기(K1)·몰린 묶음
   빼기(K2). 국내 좌수(KRX `kr/etf_all` 상장주식수)·원화·한국 달력, 기준 = 국내 S&P500 묶음 대표 ETF(분배 대리 포함). 구간을 나누지 않는다.
③ 시도 0 진단(판정에 쓰지 않음): D1·D2(17차 T1이 진 이유), D3(해외 ETF용 괴리 잣대 S2′), D4(일반 계좌 세금 판), D5(F 9업종 판).

공통 '1/3·1/2' 규칙: 자격 그릇이 G개면 들기 n = max(2, G÷3), 유지 띠 G÷2(내림). 빼기도 같은 수(빼기 max(2, G÷3), 복귀 G÷2 밖).
결정은 달 마지막 거래일 T, 체결은 T+1 종가. 미국 좌수·M 특성은 T−2까지, 국내 좌수·순자산·거래대금은 T−1까지.
누적 시도 673 + 이번에 실제로 잰 칸. DSR 시도 수 = 이번 라운드에서 잰 칸 수, 프로그램 전체 N으로 센 DSR을 나란히 적는다.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from dataclasses import dataclass, field, replace

import numpy as np
import pandas as pd

from quant.lab import multitest as MT
from quant.lab import windows as W

from . import round10 as R10
from . import round11 as R11
from . import round13 as R13
from . import round15 as R15
from . import round17 as R17

PLAN_ISSUE = 341
PREV_TRIALS = 673
KEY = "R18"
PERIOD = "dev"
LAST, SEAL, DISC_END, CONF_FIRST = R17.LAST, R17.SEAL, R17.DISC_END, R17.CONF_FIRST
MAX_CELLS = 9
S0_FLOOR = 0.25
SECTORS6 = ("XLE", "XLF", "XLI", "XLK", "XLP", "XLV")                 # 사람 결정 2026-12-05(국내 거래대금 5천만 원을 넘는 업종)
REF = R17.REF
COST_F, FEE_F = R17.COST_F, R17.FEE_F
COST_K = 0.0015
REF_START = R17.REF_START
DELAY, DELAY_LATE, DELAY_MONTH = 1, 6, 22
WIN_BAR, CONF_WIN_BAR, DSR_BAR = 0.55, 0.50, 0.50
K_LAG = 1                        # 국내 좌수·순자산·거래대금은 T−1까지
K_FLOW_DAYS = 21
K_LIST_DAYS = 60                 # 새 상장 ETF의 첫 60거래일(운용사 씨앗 돈)은 설정에서 뺀다
K_REP_MONTHS = 7                 # 대표 ETF 상장 7개월
K_VALUE_MIN, K_VALUE_WIN = 5e7, 20
K_MIN_GROUPS = 6
K_MIN_MONTHS = 48                # KG1: 자격 묶음 6개 이상이 2025-06까지 끊김 없이 4년 이상
K_ABN_MONTHS = 6
K_NA_GAP = 0.005                 # KG2: 좌수 × NAV ≈ 순자산(차이 중앙값 ≤ 0.5%)
K_NA_BAD_SHARE = 0.10            # KG2: 그 조건을 못 넘어 빼는 ETF가 10% 넘으면 미달(PM)
DIST_WHT = 0.85                  # 분배 대리: 미국 배당 × (1 − 원천징수 15%)
KG3_TOL = 0.005                  # KG3: 국내 S&P500 대표 ETF(종가 + 대리 분배) vs 10차 U 연 차이 ±0.5%p
TAX = 0.154                      # D4 일반 계좌(이익의 15.4%, 손실 상계 없음)
CRISIS_K = (pd.Timestamp("2022-01-01"), pd.Timestamp("2022-12-31"))   # K 관문 9: 2022년을 뺀 판
SEED = 20261205
S2P_MEAN, S2P_ADD = 0.003, 0.0025                                     # D3 S2′: |부호 있는 평균| ≤ 0.3%, 중앙값 ≤ S&P500 대표 + 0.25%p
FAMILY = {"FM": "미국 업종 좌수(국내 6개 업종 그릇)", "K": "국내 상장 미국 주식 ETF 지수 묶음 좌수"}
K_EXCLUDE = ("(H)", "커버드", "액티브", "레버리지", "인버스", "2X", "3X", "채권", "혼합", "국채", "회사채", "금리", "달러", "TDF", "TRF",
             "버퍼", "BUFFER", "프리미엄", "타겟")               # 설계 제외 + 같은 뜻의 낱말(옵션 덧씌우기·채권형, PM)
K_US_INDEX = ("S&P500", "NASDAQ", "나스닥", "다우존스", "DOWJONES", "RUSSELL", "러셀", "PHLX", "필라델피아")
K_OTHER_REGION = ("중국", "차이나", "일본", "인도", "유럽", "베트남", "글로벌", "GLOBAL", "선진국", "신흥", "WORLD", "아시아", "ASIA")
TR_TAILS = ("TR", "NTR", "GTR", "TOTALRETURN", "NETTOTALRETURN", "GROSSTOTALRETURN", "총수익", "NETRETURN")


# ---------------------------------------------------------------- 칸

def cells() -> list[dict]:
    """설계 #341 표 그대로(수익을 보기 전에 고정)."""
    f = {"family": "FM", "cost": COST_F, "fee": FEE_F}
    k = {"family": "K", "cost": COST_K, "fee": 0.0, "L": K_FLOW_DAYS, "avg": K_ABN_MONTHS}
    cs = [
        {"name": "F1_LOW1M", "kind": "low", "L": 21, **f, "cap": 0.04, "hyp": "지난 1개월 돈이 가장 적게 들어온 업종(6개 그릇)을 들면 비용 뒤 SPY보다 낫다"},
        {"name": "F2_LOW3M", "kind": "low", "L": 63, **f, "cap": 0.04, "hyp": "지난 3개월 돈이 가장 적게 들어온 업종을 들면 SPY보다 낫다"},
        {"name": "F3_AVOID", "kind": "avoid", "L": 21, **f, "cap": 0.02, "hyp": "6개 업종을 고루 들되 지난 1개월 돈이 가장 몰린 업종만 빼면 SPY보다 낫다"},
        {"name": "F4_ABN", "kind": "abn", "L": 21, "avg": 12, **f, "cap": 0.04, "hyp": "평소보다 돈이 빠진 업종(1개월 설정 − 지난 12개 달 평균)을 들면 SPY보다 낫다"},
        {"name": "M1_RIDGE", "kind": "ml", "model": "ridge", "alpha": 1.0, **f, "cap": 0.04, "cond": "F 가운데 하나라도 사슬 > 0·이긴 비율 ≥ 50%",
         "hyp": "설정·모멘텀·관심 특성 13개의 선형 점수 상위 업종이 가장 좋은 F 규칙보다 낫다"},
        {"name": "M2_HGB", "kind": "ml", "model": "hgb", **f, "cap": 0.04, "cond": "M1 사슬 > 가장 좋은 F", "hyp": "같은 특성의 부스팅이 M1보다 낫다"},
        {"name": "M3_MLP", "kind": "ml", "model": "mlp", **f, "cap": 0.04, "cond": "M2 사슬 > M1, 학습 표본 1만 줄 넘을 때만", "hyp": "같은 특성의 작은 신경망이 M2보다 낫다"},
        {"name": "K1_ABN", "kind": "low", **k, "cap": 0.04, "hyp": "국내 상장 미국 주식 ETF 지수 묶음 가운데 평소보다 돈이 덜 들어온 묶음을 들면 국내 S&P500 ETF 보유보다 낫다"},
        {"name": "K2_AVOID", "kind": "avoid", **k, "cap": 0.04, "hyp": "자격 묶음을 고루 들되 평소보다 돈이 가장 몰린 묶음만 빼면 국내 S&P500 ETF 보유보다 낫다"},
    ]
    for c in cs:
        c["id"] = c["hyp"]
        c["hash"] = hashlib.sha256(json.dumps({x: y for x, y in c.items() if x not in ("name", "id")}, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]
    return cs


def cells_hash(cs: list[dict]) -> str:
    return hashlib.sha256(json.dumps([[c["name"], c["hash"]] for c in cs]).encode()).hexdigest()[:12]


def rule_n(G: int) -> int:
    return max(2, G // 3)


def rule_keep(G: int) -> int:
    return G // 2


# ---------------------------------------------------------------- 그릇 장부(F·K 같이 씀)

def gbook(ret: pd.DataFrame, plan: dict[int, dict[str, str]], *, cost: float, fee: float = 0.0, tax: bool = False,
          reroute=None) -> tuple[pd.Series, dict]:
    """묶음(그릇) 장부. plan: 체결 위치 → {묶음: 그날 들 ETF}. 묶음 집합이 바뀔 때와 1월 체결에만 같은 비중으로 맞추고, 그 밖엔 흘러가게 둔다.
    같은 묶음의 ETF가 바뀌면(대표 교체) 그 비중을 옮긴다. 거래 비중 = ETF별 |새 − 옛| 합 × 편도 비용. 첫 매수는 구간 시작 비용이 맡는다.
    reroute(g, t) → 그날 들 수 없게 된(상장폐지) ETF 대신 들 ETF(없으면 None). tax: 팔 때마다 이익의 15.4%(손실 상계 없음, 평균 단가)."""
    cols = list(ret.columns)
    R = np.nan_to_num(ret.to_numpy(float), nan=0.0)
    alive = ret.notna().to_numpy()
    last_alive = {c: (int(np.nonzero(alive[:, j])[0].max()) if alive[:, j].any() else -1) for j, c in enumerate(cols)}
    col = {c: j for j, c in enumerate(cols)}
    n = len(ret)
    H: dict[str, float] = {}          # 묶음 → 가치(장부 1 단위)
    C: dict[str, str] = {}            # 묶음 → ETF
    B: dict[str, float] = {}          # ETF → 단가 합(세금)
    v, started, traded, trades, taxes = 1.0, False, 0.0, 0, 0.0
    nav = np.full(n, np.nan)

    def code_w(h: dict, c: dict) -> dict:
        out: dict[str, float] = {}
        for g, x in h.items():
            out[c[g]] = out.get(c[g], 0.0) + x
        return out

    def trade(old_h: dict, old_c: dict, new_h: dict, new_c: dict) -> dict:
        """old → new(같은 합)로 옮기고 비용(·세금)을 뺀 new를 돌려준다."""
        nonlocal traded, trades, taxes
        tot = sum(old_h.values())
        ow, nw = code_w(old_h, old_c), code_w(new_h, new_c)
        tr = sum(abs(nw.get(c, 0.0) - ow.get(c, 0.0)) for c in set(ow) | set(nw))
        if tr <= 1e-12 or tot <= 0:
            return new_h
        tx = 0.0
        if tax:
            for c, x in ow.items():
                sold = max(x - nw.get(c, 0.0), 0.0)
                if sold > 1e-12 and x > 0:
                    basis = B.get(c, x)
                    tx += TAX * max(sold * (1 - basis / x), 0.0)
                    B[c] = basis * (1 - sold / x)
            for c, x in nw.items():
                bought = max(x - ow.get(c, 0.0), 0.0)
                if bought > 1e-12:
                    B[c] = B.get(c, 0.0) + bought
        scale = max(tot - cost * tr - tx, 0.0) / tot
        taxes += tx
        traded += tr / tot
        trades += 1
        return {g: x * scale for g, x in new_h.items()}

    for t in range(n):
        if started:
            for g in list(H):
                H[g] *= 1 + R[t, col[C[g]]]
            if fee:
                for g in H:
                    H[g] *= 1 - fee / 252
            v = sum(H.values())
            if reroute is not None:                                   # 상장폐지: 마지막 값으로 팔고 다음 대표로
                for g in list(H):
                    if last_alive.get(C[g], -1) < t and t > 0:
                        nc = reroute(g, t)
                        if nc is not None and nc != C[g]:
                            old_c = dict(C)
                            C[g] = nc
                            H = trade(dict(H), old_c, dict(H), C)
                v = sum(H.values())
        if t in plan:
            sel = plan[t]
            if not started:
                H = {g: 1.0 / len(sel) for g in sel}
                C = dict(sel)
                if tax:
                    for c, x in code_w(H, C).items():
                        B[c] = x
                v, started = 1.0, True
            else:
                tot = sum(H.values())
                if set(sel) != set(H) or ret.index[t].month == 1:
                    new_h = {g: tot / len(sel) for g in sel}
                else:
                    new_h = {g: H[g] for g in sel}
                H = trade(dict(H), dict(C), new_h, dict(sel))
                C = dict(sel)
                v = sum(H.values())
        if started:
            nav[t] = v
    s = pd.Series(nav, index=ret.index)
    live = s.dropna()
    yrs = W.years_between(live.index[0], live.index[-1]) if len(live) > 1 else float("nan")
    return s, {"traded_per_year": traded / yrs if yrs == yrs else float("nan"), "trades": trades, "taxes": taxes}


# ---------------------------------------------------------------- F(미국 업종 6개 그릇)

def f_selections(d: R17.Data, cell: dict, names: list[str], sig: dict[int, pd.Series]) -> dict[int, list[str]]:
    """'1/3·1/2' 규칙: 그달 자격 그릇 G개로 들기 수·유지 띠를 정한다."""
    out, prev, excl = {}, [], set()
    for i in sorted(sig):
        el = R17.eligible(d, names, i)
        G = len(el)
        if G < 2:
            continue
        if cell["kind"] == "avoid":
            r = R17.select_avoid(excl, sig[i], el, rule_n(G), rule_keep(G))
            if r is None:
                continue
            held, excl = r
        else:
            held = R17.select_low(prev, sig[i], el, rule_n(G), rule_keep(G))
            if held is None:
                continue
        out[i] = held
        prev = held
    return out


def f_signals(d: R17.Data, cell: dict, names: list[str], preds: dict | None = None) -> dict[int, pd.Series]:
    if preds is not None:
        return {i: -p.reindex(names) for i, p in preds.items()}
    return R17.signals(d, {"kind": cell["kind"], "L": cell["L"], "avg": cell.get("avg", 12)}, names)


def f_ret(d: R17.Data, names: list[str]) -> pd.DataFrame:
    return d.px[names].ffill().pct_change(fill_method=None)


def run_f(d: R17.Data, cell: dict, names: list[str], *, sig: dict, delay: int = DELAY, cost: float | None = None, sel: dict | None = None,
          tax: bool = False) -> tuple[pd.Series, dict, dict]:
    sel = sel if sel is not None else f_selections(d, cell, names, sig)
    plan = {i + delay: {k: k for k in s} for i, s in sel.items() if i + delay < len(d.days)}
    nav, st = gbook(f_ret(d, names), plan, cost=cell["cost"] if cost is None else cost, fee=cell["fee"], tax=tax)
    return nav, st, sel


def ew_plan(days: pd.DatetimeIndex, decisions: dict[int, dict[str, str]], first: int | None, delay: int = DELAY) -> dict[int, dict[str, str]]:
    """관문 8 '고루 들기': 첫 결정과 1월 체결에만 그때 자격 그릇으로 맞춘다."""
    out, n = {}, len(days)
    for i in sorted(decisions):
        if first is not None and i < first:
            continue
        e = i + delay
        if e >= n:
            continue
        if out and days[e].month != 1:
            continue
        out[e] = decisions[i]
    return out


def chain_vs_ew(nav: pd.Series, ew: pd.Series, ref: pd.Series, c_cell: float) -> float:
    wr, _ = R17.pair(nav, ref, c_cell)
    we, _ = R17.pair(ew.loc[nav.first_valid_index():], ref, c_cell)
    both = wr.index.intersection(we.index)
    return W.chain_mean(wr.loc[both]) - W.chain_mean(we.loc[both]) if len(both) else float("nan")


def measure_f(d: R17.Data, cell: dict, names: list[str], *, preds: dict | None = None, extra: bool = True) -> dict:
    sig = f_signals(d, cell, names, preds)
    nav, st, sel = run_f(d, cell, names, sig=sig)
    ref = d.px[REF]
    out = R17.score(nav, ref, cell["cost"]) | {k: x for k, x in st.items() if not k.startswith("_")}
    out["cost_x2"] = R17.chain_diff(run_f(d, cell, names, sig=sig, sel=sel, cost=2 * cell["cost"])[0], ref, 2 * cell["cost"])
    out["delay5"] = R17.chain_diff(run_f(d, cell, names, sig=sig, sel=sel, delay=DELAY_LATE)[0], ref, cell["cost"])
    out["delay_month_report"] = R17.chain_diff(run_f(d, cell, names, sig=sig, sel=sel, delay=DELAY_MONTH)[0], ref, cell["cost"])
    first = min(sel) if sel else None
    dec = {i: {k: k for k in R17.eligible(d, names, i)} for i in R17.month_end_pos(d.days)}
    ew, _ = gbook(f_ret(d, names), ew_plan(d.days, dec, first), cost=cell["cost"], fee=cell["fee"])
    out["vs_ew"] = chain_vs_ew(nav, ew, ref, cell["cost"])
    loo = {}
    for k in names:
        rest = [x for x in names if x != k]
        sg = {i: p.drop(k, errors="ignore") for i, p in sig.items()}
        loo[k] = R17.chain_diff(run_f(d, cell, rest, sig=sg)[0], ref, cell["cost"])
    out["loo"], out["loo_min"] = loo, (min(loo.values()) if loo else float("nan"))
    if extra:
        krw = lambda s: (s * d.fx.reindex(s.index)).dropna()  # noqa: E731
        out["krw_report"] = R17.chain_diff(krw(nav.dropna()), krw(ref), cell["cost"])
        out["paper_in_report"] = R17.slice_chain(nav, ref, R17.PAPER[0], R17.PAPER[1], cell["cost"])
        out["paper_before_report"] = R17.slice_chain(nav, ref, None, R17.PAPER[0] - pd.Timedelta(days=1), cell["cost"])
        out["paper_after_report"] = R17.slice_chain(nav, ref, R17.PAPER[1] + pd.Timedelta(days=1), None, cell["cost"])
        try:
            mom = R17.sector_mom(d, names)
            y = R17.monthly(nav) - R17.monthly(ref)
            X = pd.DataFrame({"ew_spy": R17.monthly(ew) - R17.monthly(ref), "mom_ew": R17.monthly(mom) - R17.monthly(ew)})
            out["hac_report"] = R17.hac_alpha(y, X) if X.notna().sum().min() >= 36 else {"unavailable": "요인 달 부족"}
        except Exception as e:  # noqa: BLE001 — 보고만
            out["hac_report"] = {"unavailable": type(e).__name__}
    out["_nav"], out["_sel"], out["_sig"] = nav, sel, sig
    return out


def precheck_f(d: R17.Data, cell: dict, names: list[str], preds: dict | None = None) -> dict:
    sig = f_signals(d, cell, names, preds)
    nav, st, _ = run_f(d, cell, names, sig=sig)
    live = nav.dropna()
    if len(live) < 260:
        return {"measure": False, "why": "장부가 1년 미만"}
    ex = R13.monthly_ex(live, d.px[REF].reindex(live.index))
    yrs = W.years_between(live.index[0], live.index[-1])
    a = s0(R17.ann_te(ex), yrs, st["traded_per_year"] * cell["cost"], cell["cap"])
    why = [] if a["pass"] else [f"S0 μ* {a['mu_star']:.2%} > c {a['cap']:.2%}"]
    return {"measure": not why, "s0": a, "s1": 1.0, "why": "; ".join(why) or "잰다", "traded_per_year": st["traded_per_year"],
            "start": str(live.index[0].date())}


def s0(te: float, years: float, turnover_cost: float, cap: float) -> dict:
    bar = max(S0_FLOOR, MT.expected_max_sr(MAX_CELLS, years))
    mu = bar * te + turnover_cost
    return {"te": te, "years": years, "bar": bar, "turnover_cost": turnover_cost, "mu_star": mu, "cap": cap, "pass": bool(mu <= cap)}


# ---------------------------------------------------------------- K(국내 상장 미국 주식 ETF 지수 묶음)

def _n(s) -> str:
    return re.sub(r"\s+", "", str(s or "")).upper()


def us_equity(name, index_name) -> bool:
    """국내 상장 환노출 미국 주식 ETF(이름에 '미국'이나 기초지수에 미국 지수 낱말, 다른 지역·제외 낱말 없음)."""
    n, i = _n(name), _n(index_name)
    if any(w in n for w in K_EXCLUDE) or any(w in n or w in i for w in K_OTHER_REGION):
        return False
    return "미국" in n or any(w in i or w in n for w in K_US_INDEX)


def is_tr(name, index_name) -> bool:
    n, i = _n(name), re.sub(r"[()\[\]{}\-_.,·/]", "", _n(index_name)).replace("INDEX", "").replace("지수", "")
    return bool(re.search(r"TR(\(합성\))?$", n)) or any(i.endswith(t) for t in TR_TAILS if len(i) > len(t))


def proxy_of(key: str | None) -> str | None:
    """묶음 열쇠 → 분배 대리 미국 ETF(수익 보기 전 PM 고정). 없으면 None(분배 0 — 칸에 불리한 쪽)."""
    if not key:
        return None
    k = key.upper()
    sector = {"ENERGY": "XLE", "에너지": "XLE", "FINANCIAL": "XLF", "금융": "XLF", "INDUSTRIAL": "XLI", "산업재": "XLI", "TECHNOLOGY": "XLK",
              "테크놀로지": "XLK", "정보기술": "XLK", "STAPLES": "XLP", "필수소비재": "XLP", "UTILITIES": "XLU", "유틸리티": "XLU",
              "HEALTHCARE": "XLV", "헬스케어": "XLV", "DISCRETIONARY": "XLY", "경기소비재": "XLY", "임의소비재": "XLY", "MATERIALS": "XLB",
              "소재": "XLB", "REALESTATE": "XLRE", "부동산": "XLRE", "COMMUNICATION": "XLC", "커뮤니케이션": "XLC"}
    if k == "S&P500":
        return "SPY"
    if k in ("NASDAQ100", "나스닥100"):
        return "QQQ"
    if "DOWJONESINDUSTRIAL" in k or k in ("DJIA", "다우존스산업평균", "다우존스30"):
        return "DIA"
    if "PHLXSEMICONDUCTOR" in k or "필라델피아반도체" in k:
        return "SOXX"
    if "RUSSELL2000" in k or "러셀2000" in k:
        return "IWM"
    if "DIVIDEND100" in k or "미국배당다우존스" in k:
        return "SCHD"
    if k.startswith("S&P500") or "SELECTSECTOR" in k:
        for w, t in sector.items():
            if w in k:
                return t
    return None


@dataclass
class KData:
    days: pd.DatetimeIndex
    close: pd.DataFrame
    nav: pd.DataFrame
    na: pd.DataFrame
    sh: pd.DataFrame                           # 분할 고친 좌수
    sh_raw: pd.DataFrame                       # 고치기 전 좌수(그날 좌수 × NAV ≈ 순자산 확인용)
    value: pd.DataFrame
    key: pd.DataFrame                          # 그날 이름으로 정한 묶음 열쇠
    first_pos: pd.Series                       # ETF → 첫 줄 위치(달력)
    ret: pd.DataFrame                          # 하루 총수익(종가 + 대리 분배)
    bad: pd.DataFrame
    unsure: pd.DataFrame
    excluded: list = field(default_factory=list)
    info: dict = field(default_factory=dict)
    blocked: frozenset = frozenset()          # 하나씩 뺀 판: 고를 그릇에서만 뺀다(기준·자격 셈은 그대로)


def us_dividend(px_adj: pd.Series, px_close: pd.Series) -> pd.Series:
    """미국 ETF 하루 배당 수익 = 수정 종가 수익 − 종가 수익(그날 배당락이면 양수, 아니면 0)."""
    a = px_adj.pct_change(fill_method=None)
    c = px_close.pct_change(fill_method=None)
    y = (a - c)
    return y.where((y > 1e-6) & (y <= 0.05), 0.0).fillna(0.0)         # 5% 넘는 날은 분할 등으로 보고 버림(cli.div_yield_from_factors와 같은 규칙)


def dist_on_kr(div: pd.Series, kr_days: pd.DatetimeIndex) -> pd.Series:
    """미국 배당락 날 d의 배당 → d 뒤 첫 한국 거래일(국내 종가는 전날 밤 미국 종가를 반영)."""
    out = pd.Series(0.0, index=kr_days)
    for d_, y in div[div > 0].items():
        pos = kr_days.searchsorted(d_, side="right")
        if pos < len(kr_days):
            out.iloc[pos] += float(y)
    return out


def build_k(etf: pd.DataFrame, kr_days: pd.DatetimeIndex, us_px: dict[str, tuple[pd.Series, pd.Series]], *, end: pd.Timestamp = LAST) -> KData:
    """etf: KRX ETF 일별(전체). 미국 주식 ETF만 남겨 날짜 × ETF 표로. us_px: 대리 티커 → (수정 종가, 종가)."""
    df = etf.assign(date=pd.to_datetime(etf["date"]))
    df = df[df["date"] <= end]
    days = pd.DatetimeIndex(sorted(set(kr_days[kr_days <= end])))
    first_all = df.groupby("code")["date"].min()
    pairs = df[["name", "index_name"]].astype(str).drop_duplicates()
    ok = {(a, b): us_equity(a, b) for a, b in zip(pairs["name"], pairs["index_name"])}
    keyf = {(a, b): R15.group_key(a, b) for (a, b), v in ok.items() if v}
    nm = list(zip(df["name"].astype(str), df["index_name"].astype(str)))
    df = df[np.array([ok[x] for x in nm], dtype=bool)].copy()
    df["key"] = [keyf[x] for x in zip(df["name"].astype(str), df["index_name"].astype(str))]
    for c in ("close", "nav", "net_assets", "shares", "value"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df.sort_values("date").drop_duplicates(["date", "code"], keep="last")
    piv = lambda c: df.pivot(index="date", columns="code", values=c).reindex(days)  # noqa: E731
    close, nav, na, value, sh_raw = piv("close"), piv("nav"), piv("net_assets"), piv("value"), piv("shares")
    key = df.pivot(index="date", columns="code", values="key").reindex(days).ffill(limit=5)
    sh, navf, bad, uns, info, excluded = {}, {}, {}, {}, {}, []
    for code, g in df.groupby("code"):
        gg = g[["date", "nav", "shares", "net_assets"]].rename(columns={"net_assets": "net_assets"})
        if gg["shares"].notna().sum() == 0:
            continue
        j = gg.dropna(subset=["shares", "nav", "net_assets"])
        j = j[(j["net_assets"] > 0) & (j["shares"] > 0)]
        gap = float((j["shares"] * j["nav"] / j["net_assets"] - 1).abs().median()) if len(j) else float("nan")
        if not (gap <= K_NA_GAP):
            excluded.append(code)                                    # KG2 보고용(관문) — 설정에서는 날마다 그날 줄로 거른다(k_flows, 미래 줄 안 씀)
        fx_, inf = R17.fix_splits(gg)
        if fx_.empty:
            continue
        s = fx_.set_index("date")["shares"]
        sh[code] = s[~s.index.duplicated(keep="last")].reindex(days)
        nf = fx_.set_index("date")["nav"]
        navf[code] = nf[~nf.index.duplicated(keep="last")].reindex(days)
        b = pd.Series(False, index=days)
        for x in inf["bad"]:
            p = days.searchsorted(pd.Timestamp(x))
            if p < len(days):
                b.iloc[p] = True
        u = pd.Series(False, index=days)
        for a_, b_ in inf["unsure"]:
            mm = days >= pd.Timestamp(a_)
            if b_ is not None:
                mm &= days < pd.Timestamp(b_)
            u[mm] = True
        bad[code], uns[code] = b, u
        info[code] = {"fixed": len(inf["fixed"]), "units": len(inf["units"]), "bad": len(inf["bad"]), "left": inf["left"], "gap": gap}
    cols = list(close.columns)
    mk = lambda d_: pd.DataFrame(d_, index=days).reindex(columns=cols)  # noqa: E731
    first_pos = pd.Series({c: int(days.searchsorted(first_all[c])) for c in cols})
    # 하루 총수익 = 종가 수익 + 대리 분배(그날 이름·묶음으로 TR형·대리를 정함 — TR형·대리 없는 묶음은 0)
    divs = {t: dist_on_kr(us_dividend(*us_px[t]), days) for t in us_px}
    names_p = df.pivot(index="date", columns="code", values="name").reindex(days).ffill()
    idxn_p = df.pivot(index="date", columns="code", values="index_name").reindex(days).ffill()
    dist = pd.DataFrame(0.0, index=days, columns=cols)
    trc: dict = {}
    for c in cols:
        kk = key[c].to_numpy(object)
        nn, ii = names_p[c].to_numpy(object), idxn_p[c].to_numpy(object)
        col_d = np.zeros(len(days))
        for t_ in {proxy_of(x) for x in kk if isinstance(x, str)} - {None}:
            if t_ not in divs:
                continue
            m = np.array([isinstance(x, str) and proxy_of(x) == t_ for x in kk])
            for j in np.nonzero(m)[0]:
                pair_ = (nn[j], ii[j])
                if pair_ not in trc:
                    trc[pair_] = is_tr(*pair_)
                if not trc[pair_]:
                    col_d[j] = divs[t_].iloc[j] * DIST_WHT
        dist[c] = col_d
    # 거래가 없는 날(거래대금 0)의 종가는 앞 값 되풀이 → 빈 값. 분할 단위: 고친 NAV와 원래 NAV의 비(앞 값으로 이어 붙임)로 종가를 같은 단위로
    traded = close.where(value.fillna(0) > 0)
    nf = mk(navf)
    with np.errstate(divide="ignore", invalid="ignore"):
        unit = (nav / nf).where(lambda x: np.isfinite(x) & (x > 0))
    unit = unit.reindex(columns=cols).ffill().bfill().fillna(1.0)
    adj = traded / unit
    r = adj.ffill().pct_change(fill_method=None)
    r = r.where(traded.notna())                                        # 그날 거래가 없으면 수익 없음(빈 값 → 장부에서 0, 다음 거래 날에 몰아서)
    dc = dist.cumsum()
    dct = dc.where(traded.notna()).ffill().fillna(0.0)
    dist_t = dct.diff().fillna(dct)                                    # 거래 없는 날의 분배는 다음 거래 날에 몰아서
    ret = r + dist_t.where(traded.notna(), 0.0)
    prox: dict[str, int] = {}
    for c in cols:
        if dist[c].sum() > 0:
            kc = key[c].dropna()
            t = proxy_of(kc.iloc[-1]) if len(kc) else None
            prox[str(t)] = prox.get(str(t), 0) + 1
    return KData(days, close, nav, na, mk(sh), sh_raw, value, key, first_pos, ret, mk(bad).fillna(False).astype(bool), mk(uns).fillna(False).astype(bool),
                 excluded, {"codes": len(cols), "excluded_na_gap": len(excluded), "split": info, "proxied_etfs": prox})


def k_flows(k: KData, *, lag: int = K_LAG, L: int = K_FLOW_DAYS) -> pd.DataFrame:
    """날 × 묶음 1개월 설정 = Σ(좌수 변화 × L일 전 NAV) ÷ Σ(L일 전 순자산). 좌수 변화 × NAV를 (분할 고친 좌수 비율 − 1) × L일 전 순자산으로
    계산한다(그날 좌수 × NAV ≈ 순자산을 확인한 줄만 — 같은 값이지만 분할을 지나도 단위가 맞고, 미래 분할로 앞쪽 좌수를 고쳐도 변하지 않는다).
    상장 60거래일 지난 ETF만, 못 고친 분할을 지나거나 판정이 안 끝난 ETF는 뺀다. 행 p의 값은 p 날 자료(결정 T에는 p = T − lag 줄)."""
    sh, nav, na = k.sh.to_numpy(float), k.nav.to_numpy(float), k.na.to_numpy(float)
    sh_raw = k.sh_raw.to_numpy(float)
    with np.errstate(divide="ignore", invalid="ignore"):
        good = np.abs(sh_raw * nav / na - 1) <= K_NA_GAP                # 그날 줄의 좌수 × NAV ≈ 순자산(같은 날 단위끼리 — 고치기 전 좌수)
    keys = k.key.to_numpy(object)
    bad = k.bad.to_numpy(bool)
    uns = k.unsure.to_numpy(bool)
    fp = k.first_pos.reindex(k.close.columns).to_numpy(float)
    n = len(k.days)
    badroll = pd.DataFrame(bad).rolling(L, min_periods=1).sum().to_numpy() > 0
    rows = {}
    for p in range(L, n):
        q = p - L
        ok = (p - fp >= K_LIST_DAYS) & np.isfinite(sh[p]) & np.isfinite(sh[q]) & np.isfinite(nav[q]) & np.isfinite(na[q]) & (na[q] > 0)
        ok &= ~badroll[p] & ~uns[p] & good[p] & good[q]
        if not ok.any():
            continue
        num, den = {}, {}
        for j in np.nonzero(ok)[0]:
            g = keys[p, j]
            if g is None or g != g:
                continue
            num[g] = num.get(g, 0.0) + (sh[p, j] / sh[q, j] - 1) * na[q, j]
            den[g] = den.get(g, 0.0) + na[q, j]
        rows[p] = {g: num[g] / den[g] for g in num if den[g] > 0}
    return pd.DataFrame.from_dict(rows, orient="index").reindex(range(n))


def k_reps(k: KData, p: int) -> dict[str, str]:
    """p 날 묶음마다 순자산이 가장 큰 ETF(그날 종가가 있는 것)."""
    na = k.na.iloc[p]
    keys = k.key.iloc[p]
    alive = k.close.iloc[p].notna()
    out, best = {}, {}
    for c, g in keys.items():
        if g is None or g != g or not alive.get(c, False):
            continue
        v = na.get(c, np.nan)
        if v == v and (g not in best or v > best[g]):
            best[g], out[g] = v, c
    return out


def k_eligible(k: KData, p: int, reps: dict[str, str]) -> list[str]:
    """자격 묶음: 대표 ETF 상장 7개월·p까지 20일 거래대금 중앙값 ≥ 5천만 원."""
    out = []
    t = k.days[p]
    for g, c in reps.items():
        fp = int(k.first_pos.get(c, p))
        if k.days[fp] > t - pd.DateOffset(months=K_REP_MONTHS):
            continue
        v = k.value[c].iloc[max(0, p - K_VALUE_WIN + 1):p + 1].median()
        if v == v and v >= K_VALUE_MIN:
            out.append(g)
    return sorted(out)


SP_KEY = "S&P500"


def k_decisions(k: KData, cell: dict, flows: pd.DataFrame | None = None, *, lag: int = K_LAG) -> tuple[dict[int, dict[str, str]], dict]:
    """결정일(한국 달 마지막 거래일) → {묶음: 대표 ETF}. 신호 = 이번 설정 − 앞선 6개 달 값 평균(다 있어야). 자격 묶음 6개 이상(S&P500 포함)일 때만."""
    fl = flows if flows is not None else k_flows(k, lag=lag)
    ends = [i for i in R17.month_end_pos(k.days) if i - lag >= 0]
    vals = {i: (fl.iloc[i - lag] if (i - lag) in fl.index else pd.Series(dtype=float)) for i in ends}
    out, meta, prev, excl = {}, {"G": {}, "first": None}, [], set()
    keys = sorted(vals)
    for j, i in enumerate(keys):
        if j < cell["avg"]:
            continue
        hist = pd.concat([vals[x] for x in keys[j - cell["avg"]:j]], axis=1)
        sig = vals[i] - hist.mean(axis=1, skipna=False)
        reps = k_reps(k, i - lag)
        el = k_eligible(k, i - lag, reps)
        meta["G"][i] = len(el)
        if len(el) < K_MIN_GROUPS or SP_KEY not in el:
            continue
        el = [g for g in el if g not in k.blocked]
        G = len(el)
        if cell["kind"] == "avoid":
            r = R17.select_avoid(excl, sig, el, rule_n(G), rule_keep(G))
            if r is None:
                continue
            held, excl = r
        else:
            held = R17.select_low(prev, sig, el, rule_n(G), rule_keep(G))
            if held is None:
                continue
        out[i] = {g: reps[g] for g in held}
        prev = held
        meta["first"] = meta["first"] if meta["first"] is not None else i
    return out, meta


def k_ref(k: KData) -> pd.Series:
    """기준: 국내 S&P500 묶음 대표 ETF(전날 순자산 최대, 분배 대리 포함) 사슬 — 대표 교체 비용 없음."""
    r = np.zeros(len(k.days))
    for t in range(1, len(k.days)):
        reps = k_reps(k, t - 1)
        c = reps.get(SP_KEY)
        if c is not None:
            x = k.ret[c].iloc[t]
            r[t] = 0.0 if x != x else x
    return pd.Series(np.cumprod(1 + r), index=k.days)


def k_reroute(k: KData):
    def f(g: str, t: int):
        return k_reps(k, t - 1).get(g)
    return f


def run_k(k: KData, cell: dict, *, dec: dict | None = None, delay: int = DELAY, cost: float | None = None, tax: bool = False,
          drop: str | None = None) -> tuple[pd.Series, dict, dict]:
    dec = dec if dec is not None else k_decisions(k, cell)[0]
    if drop is not None:
        dec = {i: {g: c for g, c in s.items() if g != drop} for i, s in dec.items()}
        dec = {i: s for i, s in dec.items() if s}
    plan = {i + delay: s for i, s in dec.items() if i + delay < len(k.days)}
    nav, st = gbook(k.ret, plan, cost=cell["cost"] if cost is None else cost, tax=tax, reroute=k_reroute(k))
    return nav, st, dec


def k_ew_decisions(k: KData, first: int | None, *, lag: int = K_LAG) -> dict[int, dict[str, str]]:
    out = {}
    for i in R17.month_end_pos(k.days):
        if i - lag < 0 or (first is not None and i < first):
            continue
        reps = k_reps(k, i - lag)
        el = k_eligible(k, i - lag, reps)
        if len(el) >= K_MIN_GROUPS and SP_KEY in el:
            out[i] = {g: reps[g] for g in el}
    return out


def measure_k(k: KData, cell: dict) -> dict:
    dec, meta = k_decisions(k, cell)
    nav, st, _ = run_k(k, cell, dec=dec)
    ref = k_ref(k)
    out = R17.score(nav, ref, cell["cost"]) | {x: y for x, y in st.items() if not x.startswith("_")}
    out["cost_x2"] = R17.chain_diff(run_k(k, cell, dec=dec, cost=2 * cell["cost"])[0], ref, 2 * cell["cost"])
    out["delay5"] = R17.chain_diff(run_k(k, cell, dec=dec, delay=DELAY_LATE)[0], ref, cell["cost"])
    out["delay_month_report"] = R17.chain_diff(run_k(k, cell, dec=dec, delay=DELAY_MONTH)[0], ref, cell["cost"])
    first = min(dec) if dec else None
    ewd = k_ew_decisions(k, first)
    ew, _ = gbook(k.ret, ew_plan(k.days, ewd, first), cost=cell["cost"], reroute=k_reroute(k))
    out["vs_ew"] = chain_vs_ew(nav, ew, ref, cell["cost"])
    groups = sorted({g for s in ewd.values() for g in s})
    loo = {}
    fl = k_flows(k)
    for g in groups:
        kk = _drop_group(k, g)
        d2, _ = k_decisions(kk, cell, fl)
        loo[g] = R17.chain_diff(run_k(kk, cell, dec=d2)[0], ref, cell["cost"]) if d2 else float("nan")
    out["loo"] = loo
    out["loo_min"] = float("nan") if any(x != x for x in loo.values()) else min(loo.values(), default=float("nan"))   # 결정이 없는 판도 미달(F와 같게)
    live = nav.dropna()
    out["no_2022"] = R17.chain_diff(R17.neutralize(live, *CRISIS_K), R17.neutralize(ref.reindex(live.index).ffill(), *CRISIS_K), cell["cost"])
    out["groups_avg"] = float(np.mean([v for v in meta["G"].values()])) if meta["G"] else float("nan")
    out["_nav"], out["_dec"] = nav, dec
    return out


def _drop_group(k: KData, g: str) -> KData:
    """하나씩 뺀 판: 그 묶음을 고를 그릇에서 뺀다(자격 셈·기준은 그대로)."""
    return replace(k, blocked=frozenset(set(k.blocked) | {g}))


def precheck_k(k: KData, cell: dict) -> dict:
    dec, meta = k_decisions(k, cell)
    if not dec:
        return {"measure": False, "why": "결정 없음(자격 묶음 6개 미만)"}
    nav, st, _ = run_k(k, cell, dec=dec)
    live = nav.dropna()
    if len(live) < 260:
        return {"measure": False, "why": "장부가 1년 미만"}
    ref = k_ref(k)
    ex = R13.monthly_ex(live, ref.reindex(live.index))
    yrs = W.years_between(live.index[0], live.index[-1])
    a = s0(R17.ann_te(ex), yrs, st["traded_per_year"] * cell["cost"], cell["cap"])
    why = [] if a["pass"] else [f"S0 μ* {a['mu_star']:.2%} > c {a['cap']:.2%}"]
    return {"measure": not why, "s0": a, "s1": 1.0, "why": "; ".join(why) or "잰다", "traded_per_year": st["traded_per_year"],
            "start": str(live.index[0].date())}


# ---------------------------------------------------------------- K 자료 관문(수익 안 봄)

def kg0(etf: pd.DataFrame, idx_days: pd.DatetimeIndex) -> dict:
    d = pd.DatetimeIndex(sorted(set(pd.to_datetime(etf["date"]))))
    cal = idx_days[(idx_days >= pd.Timestamp("2010-01-04")) & (idx_days <= LAST)]
    if not len(cal):
        return {"pass": False, "why": "지수 날 없음"}
    miss = float(1 - len(cal.intersection(d)) / len(cal))
    return {"pass": miss <= 0.01, "missing": round(miss, 5), "days": int(len(cal))}


def kg1(k: KData, cell: dict) -> dict:
    """자격 묶음 6개 이상(S&P500 포함)인 달이 2025-06까지 끊김 없이 몇 달인가(≥ 48)."""
    ends = [i for i in R17.month_end_pos(k.days) if i - K_LAG >= 0]
    ok = []
    for i in ends:
        reps = k_reps(k, i - K_LAG)
        el = k_eligible(k, i - K_LAG, reps)
        ok.append(len(el) >= K_MIN_GROUPS and SP_KEY in el)
    run = 0
    for x in reversed(ok):
        if not x:
            break
        run += 1
    start = k.days[ends[len(ends) - run]] if run else None
    return {"pass": run >= K_MIN_MONTHS, "months": run, "start": str(start.date()) if start is not None else None}


def kg2(k: KData) -> dict:
    left = {c: v["left"] for c, v in k.info["split"].items() if v["left"]}
    share = k.info["excluded_na_gap"] / max(k.info["codes"], 1)
    return {"pass": not left and share <= K_NA_BAD_SHARE, "excluded_na_gap": k.info["excluded_na_gap"], "codes": k.info["codes"],
            "split_fixed": sum(v["fixed"] + v["units"] for v in k.info["split"].values()), "split_bad": sum(v["bad"] for v in k.info["split"].values()),
            "split_like_left": len(left)}


def kg3(k: KData, spy: pd.Series, fx: pd.Series, first: pd.Timestamp | None) -> dict:
    """분배 대리 검산: 국내 S&P500 대표 ETF 사슬(종가 + 대리 분배) vs 10차 U(SPY × 원/달러, 연 0.45%) 연 차이."""
    if first is None:
        return {"pass": False, "why": "기간 없음"}
    ref = k_ref(k).loc[first:]
    u = R10.with_fee(R10.us_on_kr(spy, fx, pd.DatetimeIndex(ref.index)).ffill(), R10.FEES["U"]).reindex(ref.index)
    j = pd.concat([ref, u], axis=1, keys=["k", "u"]).dropna()
    if len(j) < 250:
        return {"pass": False, "why": "겹치는 날 부족"}
    yrs = W.years_between(j.index[0], j.index[-1])
    diff = (j["k"].iloc[-1] / j["k"].iloc[0]) ** (1 / yrs) - (j["u"].iloc[-1] / j["u"].iloc[0]) ** (1 / yrs)
    return {"pass": abs(diff) <= KG3_TOL, "ann_diff": round(float(diff), 5), "years": round(yrs, 2)}


def kg4(k: KData) -> dict:
    return {"pass": int((k.days >= SEAL).sum()) == 0, "rows_after_seal": int((k.days >= SEAL).sum())}


def _shake_rows(df: pd.DataFrame, after: pd.Timestamp, cols: list[str], rng) -> pd.DataFrame:
    """after 뒤 원자료 줄의 값을 열·ETF마다 다른 수(음수 포함)로 흔든다."""
    x = df.copy()
    m = pd.to_datetime(x["date"]) > after
    codes = x.loc[m, "code"].unique() if "code" in x else []
    for c in cols:
        mult = pd.Series(rng.uniform(-2.0, 3.0, size=len(codes)), index=codes)
        x.loc[m, c] = pd.to_numeric(x.loc[m, c], errors="coerce") * x.loc[m, "code"].map(mult).to_numpy()
    return x


def kg5(etf: pd.DataFrame, kr_days: pd.DatetimeIndex, us_px: dict, cs: list[dict], *, n_dates: int = 2, seed: int = 341) -> dict:
    """원자료 단계 흔들기: T−1 뒤 줄(좌수·NAV·순자산·종가·거래대금)을 흔들고 분할 고치기부터 다시 만들어도 T까지 결정이 같고, 하루 당긴 판은 다르다."""
    rng = np.random.default_rng(seed)
    k = build_k(etf, kr_days, us_px)
    kc = [c for c in cs if c["family"] == "K"]
    base = {c["name"]: k_decisions(k, c)[0] for c in kc}
    ends = sorted({i for v in base.values() for i in v})
    if len(ends) < 4:
        return {"pass": False, "why": "결정이 너무 적음", "checks": 0}
    picks = sorted(rng.choice(np.array(ends[1:-1]), size=min(n_dates, len(ends) - 2), replace=False).tolist())
    same = []
    for i in picks:
        after = k.days[i - K_LAG]
        kk = build_k(_shake_rows(etf, after, ["shares", "nav", "net_assets", "close", "value"], rng), kr_days, us_px)
        for c in kc:
            alt = k_decisions(kk, c)[0]
            same.append({p: s for p, s in base[c["name"]].items() if p <= i} == {p: s for p, s in alt.items() if p <= i})
    shifted = {c["name"]: k_decisions(k, c, lag=0)[0] for c in kc}
    differs = any(shifted[x] != base[x] for x in base)
    return {"pass": bool(same and all(same) and differs), "dates": [str(k.days[i].date()) for i in picks], "checks": len(same), "same": int(sum(same)),
            "shift_differs": bool(differs)}


# ---------------------------------------------------------------- F 자료 관문 + 원자료 흔들기

def _f_decisions(d: R17.Data, cs: list[dict], names: list[str], *, lag: int = R17.SH_LAG, panel: list[str] | None = None) -> dict:
    out = {}
    for c in cs:
        if c["family"] == "FM" and c["kind"] != "ml":
            sig = R17.signals(d, {"kind": c["kind"], "L": c["L"], "avg": c.get("avg", 12)}, names, lag=lag)
            out[c["name"]] = f_selections(d, c, names, sig)
    if panel:
        ends = [i for i in R17.month_end_pos(d.days) if i - lag >= 0]
        out["_ml"] = R17.ml_rows(R17.ml_frames(d, panel), ends, lag=lag)
    return out


def leak_test_f(d: R17.Data, cs: list[dict], names: list[str], *, panel: list[str] | None = None, n_dates: int = 3, seed: int = 341) -> dict:
    """FG5(17차와 같은 방식, 18차 '1/3·1/2' 규칙으로): T−2 뒤 좌수·가격을 흔들어도 결정·M 특성이 같고, 이틀 당긴 판은 다르다."""
    rng = np.random.default_rng(seed)
    base = _f_decisions(d, cs, names, panel=panel)
    firsts = [min(v) for k, v in base.items() if k != "_ml" and len(v)]
    start = max(firsts) if firsts else len(d.days)
    ends = np.array([i for i in R17.month_end_pos(d.days) if i >= start])
    pool = ends[len(ends) // 4: -2] if len(ends) > 12 else ends[1:-1]
    picks = sorted(rng.choice(pool, size=min(n_dates, len(pool)), replace=False).tolist()) if len(pool) else []
    same = []
    for i in picks:
        alt = _f_decisions(R17._perturb(d, i - R17.SH_LAG, rng), cs, names, panel=panel)
        for k, v in base.items():
            if k == "_ml":
                a = v[v.index.get_level_values("pos") <= i] if len(v) else v
                b = alt[k][alt[k].index.get_level_values("pos") <= i] if len(alt[k]) else alt[k]
                same.append(bool((len(a) == 0 and len(b) == 0) or a.equals(b)))
            else:
                same.append({p: x for p, x in v.items() if p <= i} == {p: x for p, x in alt[k].items() if p <= i})
    shifted = _f_decisions(d, cs, names, lag=0)
    differs = any(shifted.get(k) != v for k, v in base.items() if k != "_ml")
    return {"pass": bool(same and all(same) and differs), "dates": [str(d.days[i].date()) for i in picks], "checks": len(same),
            "same": int(sum(same)), "shift_differs": bool(differs)}


def raw_leak_f(raw: dict, cs: list[dict], names: list[str], *, n_dates: int = 2, seed: int = 342) -> dict:
    """원자료 단계 흔들기(판정 #339 ⑤): T−2 뒤 운용사 줄(좌수·NAV·순자산)을 흔들고 분할 고치기부터 다시 만들어도 결정이 같은가."""
    rng = np.random.default_rng(seed)
    fc = [c for c in cs if c["family"] == "FM" and c["kind"] != "ml"]
    d = R17.build(raw, end=DISC_END)
    base = {c["name"]: f_selections(d, c, names, f_signals(d, c, names)) for c in fc}
    ends = sorted({i for v in base.values() for i in v})
    if len(ends) < 6:
        return {"pass": False, "why": "결정이 너무 적음", "checks": 0}
    pool = np.array(ends[len(ends) // 4:-2])
    picks = sorted(rng.choice(pool, size=min(n_dates, len(pool)), replace=False).tolist())
    same = []
    for i in picks:
        after = d.days[i - R17.SH_LAG]
        sh2 = {}
        for t, g in raw["shares"].items():
            x = g.copy()
            m = pd.to_datetime(x["date"]) > after
            for c in ("shares", "nav", "net_assets"):
                x.loc[m, c] = pd.to_numeric(x.loc[m, c], errors="coerce") * rng.uniform(-2.0, 3.0)
            sh2[t] = x
        d2 = R17.build({**raw, "shares": sh2}, end=DISC_END)
        for c in fc:
            alt = f_selections(d2, c, names, f_signals(d2, c, names))
            same.append({p: s for p, s in base[c["name"]].items() if p <= i} == {p: s for p, s in alt.items() if p <= i})
    return {"pass": bool(same and all(same)), "dates": [str(d.days[i].date()) for i in picks], "checks": len(same), "same": int(sum(same))}


def s2_prime(kr: pd.DataFrame, k: KData | None) -> dict:
    """D3 S2′(보고만, 시도 0): 마지막 60거래일 ① |종가÷NAV−1의 부호 있는 평균| ≤ 0.3% ② |종가÷NAV−1| 중앙값 ≤ 순자산 최대 국내 S&P500 ETF 값 + 0.25%p.
    6개 업종 후보(17차 S2와 같은 이름 규칙)와 K 묶음 대표 ETF에 적용해 수만 적는다(19차부터 관문)."""
    if kr is None or kr.empty:
        return {"why": "kr/etf_all 없음"}
    df = kr.assign(date=pd.to_datetime(kr["date"]))
    df = df[df["date"] <= LAST]
    cal = R10.etf_trading_days(df) if (df["code"] == "069500").any() else pd.DatetimeIndex(sorted(df["date"].unique()))
    days = pd.DatetimeIndex(sorted(set(cal)))[-R17.S2_WIN:]
    rec = df[df["date"].isin(days)].copy()
    rec["gap"] = pd.to_numeric(rec["close"], errors="coerce") / pd.to_numeric(rec["nav"], errors="coerce") - 1
    stat = rec.groupby("code")["gap"].agg(mean="mean", med=lambda s: s.abs().median())
    last = rec.drop_duplicates("code", keep="last").set_index("code")
    nm = last["name"].map(R17._norm)
    sp = [c for c, n in nm.items() if re.search(r"미국S&P500(TR)?(\(합성\))?$", n) and not any(x in n for x in R17.S2_EXCLUDE)]
    if not sp:
        return {"why": "국내 S&P500 ETF 없음"}
    na_last = pd.to_numeric(last.loc[sp, "net_assets"], errors="coerce").dropna()
    if na_last.empty:
        return {"why": "국내 S&P500 ETF 순자산 없음"}
    base = float(stat.loc[na_last.idxmax(), "med"])

    def ok(c) -> bool:
        if c not in stat.index:
            return False
        return bool(abs(stat.at[c, "mean"]) <= S2P_MEAN and stat.at[c, "med"] <= base + S2P_ADD)

    sec = {}
    for t in SECTORS6:
        hits = [c for c, n in nm.items() if "미국" in n and "S&P" in n and not any(x in n for x in R17.S2_EXCLUDE)
                and any((re.search(r"(?<![A-Z])IT(?![A-Z])", n) if w == "IT" else (w in n)) for w in R17.SECTOR_WORDS[t])]
        sec[t] = {"후보": len(hits), "S2′ 넘음": sum(ok(c) for c in hits)}
    kreps = {}
    if k is not None:
        reps = k_reps(k, len(k.days) - 1)
        kreps = {"묶음": len(reps), "S2′ 넘음": sum(ok(c) for c in reps.values())}
    return {"sp500_median_base": round(base, 5), "sectors": sec, "k_reps": kreps}


# ---------------------------------------------------------------- 진단 D1·D2·D4(시도 0)

def t1_mix(d: R17.Data, cell: dict) -> dict:
    """D1: T1과 '현금 비중을 T1이 실제 현금으로 있던 날 비율로 고정해 달마다 맞춘 섞기'의 사슬 차이. D2: 달별 상태를 돌려 민 판 가운데 T1의 순위."""
    nav, U, st = R17.run_T1(d, cell)
    live = nav.dropna()
    hold = st["_hold"].loc[live.index]
    w_c = float((hold == "C").mean())
    _, C, _, _ = R17.t1_levels(d)
    rU = U.pct_change().reindex(live.index).fillna(0.0)
    rC = C.pct_change().reindex(live.index).fillna(0.0)
    m = live.index.to_period("M")
    v, wc, out = 1.0, w_c, []
    prev_m = None
    for t, (a, b) in enumerate(zip(rU.to_numpy(), rC.to_numpy())):
        if t > 0:
            gu, gc = (1 - wc) * (1 + a), wc * (1 + b)
            v *= gu + gc
            wc = gc / (gu + gc)
        if m[t] != prev_m:                                            # 달마다 맞춤(비용 편도 0.05% × 옮긴 비중)
            if prev_m is not None:
                v *= 1 - cell["cost"] * abs(wc - w_c) * 2
            wc, prev_m = w_c, m[t]
        out.append(v)
    mix = pd.Series(out, index=live.index)
    wr, _ = R17.pair(live, U, cell["cost"])
    wm, _ = R17.pair(mix, U, cell["cost"])
    both = wr.index.intersection(wm.index)
    d1 = W.chain_mean(wr.loc[both]) - W.chain_mean(wm.loc[both]) if len(both) else float("nan")
    states = st["_states"]
    keys = sorted(states)
    seq = [states[x] for x in keys]
    base = R17.chain_diff(live, U, cell["cost"])
    rot = []
    for s in range(1, len(seq)):
        st2 = dict(zip(keys, seq[s:] + seq[:s]))
        n2, _ = R17.t1_book(U, C, st2, cost=cell["cost"])
        rot.append(R17.chain_diff(n2, U, cell["cost"]))
    rot = np.array([x for x in rot if x == x])
    pct = float(np.mean(rot >= base)) if len(rot) else float("nan")       # T1보다 같거나 좋은 돌린 판의 비율(작을수록 T1이 위)
    return {"D1_cash_weight": round(w_c, 3), "D1_t1_minus_mix": d1, "D1_read": "신호가 틀렸다 → 가족 닫음" if d1 <= 0 else "타이밍 몫 남음(칸은 다시 열지 않음)",
            "D2_rotations": int(len(rot)), "D2_share_ge_t1": pct, "D2_read": "상위 20% 밖 → 닫음" if not (pct <= 0.20) else "상위 20% 안(칸은 다시 열지 않음)",
            "t1_chain_diff": base}


def _mix_path(U: pd.Series, C: pd.Series, idx: pd.DatetimeIndex, w_c: float, cost: float) -> pd.Series:
    """현금 비중 w_c로 고정해 달 첫날마다 맞춘 섞기(옮긴 비중 × 편도 × 2)."""
    rU = U.pct_change().reindex(idx).fillna(0.0).to_numpy()
    rC = C.pct_change().reindex(idx).fillna(0.0).to_numpy()
    m = idx.to_period("M")
    v, wc, out, prev_m = 1.0, w_c, [], None
    for t in range(len(idx)):
        if t > 0:
            gu, gc = (1 - wc) * (1 + rU[t]), wc * (1 + rC[t])
            v *= gu + gc
            wc = gc / (gu + gc)
        if m[t] != prev_m:
            if prev_m is not None:
                v *= 1 - cost * abs(wc - w_c) * 2
            wc, prev_m = w_c, m[t]
        out.append(v)
    return pd.Series(out, index=idx)


def t1_views(d: R17.Data, cell: dict) -> dict:
    """판정 #343 ②(시도 0): D1·D2를 전체·2008-09~2009-03 뺀 판·2020-01~2025-06만으로. 섞기의 현금 비중은 그 판에서 T1이 현금이던 날 비율.
    미리 정한 읽기: 위기 뺀 판이나 2020 뒤에서 D1 ≤ 0이거나 D2가 상위 20% 밖이면 '레버리지 쏠림 → 현금' 가족을 닫는다."""
    nav, U, st = R17.run_T1(d, cell)
    live = nav.dropna()
    hold = st["_hold"].loc[live.index]
    _, C, _, _ = R17.t1_levels(d)
    states = st["_states"]
    keys = sorted(states)
    seq = [states[x] for x in keys]
    rots = []
    for s_ in range(1, len(seq)):
        n2, _ = R17.t1_book(U, C, dict(zip(keys, seq[s_:] + seq[:s_])), cost=cell["cost"])
        rots.append(n2.reindex(live.index))
    crisis = (live.index >= R17.CRISIS[0]) & (live.index <= R17.CRISIS[1])
    views = {"전체": (None, np.ones(len(live), bool)), "위기 뺌": ("neutral", ~crisis), "2020 뒤": ("slice", live.index >= R17.POST_FIRST)}
    out = {}
    for name, (how, mask) in views.items():
        w_c = float((hold[mask] == "C").mean())
        mix = _mix_path(U, C, live.index, w_c, cell["cost"])

        def tf(x: pd.Series) -> pd.Series:
            x = x.reindex(live.index).ffill()
            if how == "neutral":
                return R17.neutralize(x, *R17.CRISIS)
            if how == "slice":
                y = x.loc[R17.POST_FIRST:]
                return y / y.iloc[0]
            return x
        t1v, mixv, uv = tf(live), tf(mix), tf(U)
        wr, _ = R17.pair(t1v, uv, cell["cost"])
        wm, _ = R17.pair(mixv, uv, cell["cost"])
        both = wr.index.intersection(wm.index)
        d1 = W.chain_mean(wr.loc[both]) - W.chain_mean(wm.loc[both]) if len(both) else float("nan")
        base = R17.chain_diff(t1v, uv, cell["cost"])
        rr = np.array([R17.chain_diff(tf(r), uv, cell["cost"]) for r in rots])
        rr = rr[np.isfinite(rr)]
        share = float(np.mean(rr >= base)) if len(rr) else float("nan")
        out[name] = {"cash_weight": round(w_c, 3), "t1_vs_u": base, "D1_t1_minus_mix": d1, "D2_share_ge_t1": share}
    keep = all(out[v]["D1_t1_minus_mix"] > 0 and out[v]["D2_share_ge_t1"] <= 0.20 for v in ("위기 뺌", "2020 뒤"))
    out["읽기"] = ("위기 뺀 판·2020 뒤에서도 남음 → 과거로 다시 재지 않고 약한 판만 실시간 줄 후보(사람 결정)" if keep
                 else "위기 뺀 판이나 2020 뒤에서 남지 않음 → '레버리지 쏠림 → 현금' 가족을 닫는다")
    return out


def t1_tax(d: R17.Data, cell: dict) -> dict:
    """D4(보고만): T1 일반 계좌 판 — 갈아탈 때 판 쪽 이익의 15.4%(손실 상계 없음), 기준 U는 1년 구간 끝에 한 번."""
    nav, U, st = R17.run_T1(d, cell)
    states = st["_states"]
    _, C, _, _ = R17.t1_levels(d)
    rU = U.pct_change(fill_method=None).fillna(0.0).to_numpy(float)
    rC = C.pct_change(fill_method=None).fillna(0.0).to_numpy(float)
    n = len(U)
    execs = {i + DELAY: s for i, s in states.items() if i + DELAY < n}
    pos, v, basis = None, 1.0, 1.0
    out = np.full(n, np.nan)
    for t in range(n):
        if pos is not None:
            v *= 1 + (rU[t] if pos == "U" else rC[t])
        if t in execs:
            s = execs[t]
            if pos is None:
                pos, basis = s, v
            elif s != pos:
                gain = v - basis
                v -= TAX * max(gain, 0.0)
                v *= 1 - 2 * cell["cost"]
                pos, basis = s, v
        if pos is not None:
            out[t] = v
    nav_t = pd.Series(out, index=U.index)
    wr, wb = R17.pair(nav_t, U, cell["cost"])
    wb_t = wb - TAX * wb.clip(lower=0)
    return {"D4_t1_chain_diff_tax": W.chain_mean(wr) - W.chain_mean(wb_t) if len(wr) else float("nan")}


def tax_report(nav_tax: pd.Series, ref: pd.Series, c_cell: float) -> float:
    wr, wb = R17.pair(nav_tax, ref, c_cell)
    wb_t = wb - TAX * wb.clip(lower=0)
    return W.chain_mean(wr) - W.chain_mean(wb_t) if len(wr) else float("nan")


# ---------------------------------------------------------------- 판정

def gate_cells(rows: dict, cs: list[dict]) -> dict:
    by = {c["name"]: c for c in cs}
    n = len(rows)
    ok_rows = {k: v for k, v in rows.items() if "error" not in v}
    ex = {k: v["_ex_monthly"] for k, v in ok_rows.items()}
    fam = {k: by[k]["family"] for k in ex}
    dsr = MT.dsr_cells(ex, fam, max(n, 1)) if ex else {}
    dsr_prog = MT.dsr_cells(ex, fam, PREV_TRIALS + n) if ex else {}
    rw = {}
    for f in ("FM", "K"):
        ks = [k for k in ex if fam[k] == f]
        if len(ks) >= 2:
            t = MT.romano_wolf(pd.DataFrame({k: ex[k] for k in ks}))
            rw.update({k: float(t.loc[k, "p_adj"]) for k in ks})
    out = {}
    for k, r in rows.items():
        if "error" in r:
            out[k] = {"pass": False, "why": r["error"]}
            continue
        g = {"1 이긴 비율 ≥ 55%": r["win"] >= WIN_BAR, "2 사슬 > 기준": r["chain_diff"] > 0, "3 DSR ≥ 0.5": (dsr.get(k) or 0) >= DSR_BAR,
             "4 앞·뒤 절반": r["half1"] > 0 and r["half2"] > 0, "5 비용 2배": r["cost_x2"] > 0, "6 최고 12개월 뺌": r["chain_diff_no_block"] > 0,
             "7 5거래일 늦춤": r["delay5"] > 0, "8 고루 들기보다 높음·하나씩 뺌": r["vs_ew"] > 0 and r["loo_min"] > 0}
        if by[k]["family"] == "K":
            g["9 2022 뺌"] = r["no_2022"] > 0
        g = {a: bool(b) for a, b in g.items()}
        out[k] = {"pass": all(g.values()), "gates": g, "dsr": dsr.get(k), "dsr_program_report": dsr_prog.get(k), "rw_p_report": rw.get(k)}
    return {"cells": out, "n_round": n, "n_program": PREV_TRIALS + n}


def promote(gate: dict, cs: list[dict]) -> dict:
    """FM: 통과 칸 가운데 DSR 가장 높은 1칸(같으면 규칙 > ML, 그다음 갈아타기 적은 쪽) → R18C. K: DSR 가장 높은 1칸 → 주문 없는 장부 후보."""
    by = {c["name"]: c for c in cs}
    ok = [k for k, v in gate["cells"].items() if v.get("pass")]
    key = lambda k: (-(gate["cells"][k].get("dsr") or 0), by[k]["kind"] == "ml", gate.get("_trades", {}).get(k, 0))  # noqa: E731
    fm = sorted([k for k in ok if by[k]["family"] == "FM"], key=key)
    kk = sorted([k for k in ok if by[k]["family"] == "K"], key=key)
    return {"fm": fm[0] if fm else None, "k": kk[0] if kk else None}


def confirm_f(d: R17.Data, cell: dict, names: list[str], *, preds: dict | None = None) -> dict:
    sig = f_signals(d, cell, names, preds)
    nav, st, sel = run_f(d, cell, names, sig=sig)
    ref = d.px[REF]
    part = nav.loc[CONF_FIRST:].dropna()
    part = part / part.iloc[0]
    r = R17.score(part, ref, cell["cost"])
    dec = {i: {k: k for k in R17.eligible(d, names, i)} for i in R17.month_end_pos(d.days)}
    ew, _ = gbook(f_ret(d, names), ew_plan(d.days, dec, min(sel) if sel else None), cost=cell["cost"], fee=cell["fee"])
    r["vs_ew"] = chain_vs_ew(part, ew.loc[part.index[0]:] / ew.loc[part.index[0]:].dropna().iloc[0], ref, cell["cost"])
    g = {"사슬 > SPY": r["chain_diff"] > 0, "이긴 비율 ≥ 50%": r["win"] >= CONF_WIN_BAR, "사슬 > 6개 업종 고루 들기": r["vs_ew"] > 0}
    r["gates"] = {a: bool(b) for a, b in g.items()}
    r["pass"] = all(r["gates"].values())
    return r


# ---------------------------------------------------------------- 읽기·표·실행

def plain(v):
    return R11.plain(v)


def load_raw(conn, store) -> dict:
    """17차 자료(좌수·가격·환율·금리) + KRX ETF 전체(`kr/etf_all`, 2010~2025-06)·지수 날(`kr/idx`) + 분배 대리 미국 가격(DB·R2 SCHD)."""
    from quant.ingest import etf_shares as E
    from quant.kr import krx_index as KI
    raw = R17.load_raw(conn, store)
    kr = KI.load(store, "etf_all")
    if len(kr):
        kr = kr[pd.to_datetime(kr["date"]) <= LAST]
    idx = KI.load(store, "idx")
    idx_days = pd.DatetimeIndex(sorted(set(pd.to_datetime(idx["date"])))) if len(idx) else pd.DatetimeIndex([])
    proxies = ("SPY", "QQQ", "DIA", "SOXX", "IWM", "XLE", "XLF", "XLI", "XLK", "XLP", "XLU", "XLV", "XLY", "XLB", "XLRE", "XLC")
    with conn.cursor() as cur:
        cur.execute("""select i.code, p.date, p.close, p.close * p.adj_factor from prices_daily p join instruments i on i.id = p.instrument_id
                       where i.market = 'US' and i.code = any(%s) and p.date <= %s""", (list(proxies), LAST.date()))
        pr = pd.DataFrame(cur.fetchall(), columns=["code", "date", "close", "adj"])
    us_px = {}
    for t, g in pr.groupby("code"):
        g = g.assign(date=pd.to_datetime(g["date"])).set_index("date").sort_index()
        us_px[t] = (g["adj"].astype(float), g["close"].astype(float))
    f = store.get_frame(f"{E.PX_ROOT}/SCHD.parquet")
    if f is not None and len(f):
        f = f.assign(date=pd.to_datetime(f["date"])).set_index("date").sort_index()
        f = f[f.index <= LAST]
        us_px["SCHD"] = (f["adj_close"].astype(float), f["close"].astype(float))
    raw.update({"kr_all": kr, "idx_days": idx_days, "us_px": us_px})
    return raw


def kr_days(raw: dict) -> pd.DatetimeIndex:
    kr = raw.get("kr_all")
    idx = raw.get("idx_days")
    ds = (set(idx) if idx is not None else set()) | (set(R10.etf_trading_days(kr)) if kr is not None and len(kr) else set())
    return pd.DatetimeIndex(sorted(x for x in ds if x <= LAST))


def table(meta: dict, gates: dict, pre: dict | None = None, rows: dict | None = None, gate: dict | None = None, diag: dict | None = None) -> str:
    L = [f"# 18차(설계 #{PLAN_ISSUE}) 돈의 흐름 둘째 라운드 · 코드 {meta.get('code_version')} · 칸 해시 {meta.get('cells_hash')}", "",
         f"잰 칸 {meta.get('measured', 0)} · 누적 N {meta.get('n_trials')} · DSR 시도 수 = 이번 라운드에서 잰 칸 수(프로그램 전체 N DSR은 나란히 보고)", "",
         "## 자료 관문(평균 수익은 출력하지 않음)", ""]
    for k, v in gates.items():
        if isinstance(v, dict):
            vv = {a: b for a, b in v.items() if a != "pass"}
            L.append(f"- {k}: {'○' if v.get('pass') else '×'} {json.dumps(plain(vv), ensure_ascii=False, default=str)[:3000]}")
    if pre:
        L += ["", "## 수익 보기 전 점검(S0 TE·회전 — 장부는 돌리되 평균 수익은 보지 않음)", "", "| 칸 | 잼 | 시작 | TE | 회전 비용 | 문턱 | μ* | c | 이유 |",
              "|---|---|---|---|---|---|---|---|---|"]
        for n, p in pre.items():
            a = p.get("s0") or {}
            L.append(f"| {n} | {'○' if p.get('measure') else '×'} | {p.get('start', '—')} | {R11.pct(a.get('te'))} | {R11.pct(a.get('turnover_cost'), 2)} | "
                     f"{a.get('bar', float('nan')):.2f} | {R11.pct(a.get('mu_star'))} | {R11.pct(a.get('cap'))} | {p.get('why')} |")
    if rows:
        L += ["", "## 발견(F·M 2006~2018-12 달러 vs SPY, K 원화 vs 국내 S&P500 대표)", "",
              "| 칸 | 이긴 비율 | 사슬 차이 | DSR | DSR(전체 N) | 앞 절반 | 뒤 절반 | 비용 2배 | 12개월 뺌 | 5일 늦춤 | 고루 들기 대비 | 하나씩 뺀 최소 | 2022 뺌 | TE | 통과 |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
        for n, r in rows.items():
            if "error" in r:
                L.append(f"| {n} | 오류: {r['error']} |")
                continue
            g = (gate or {}).get("cells", {}).get(n, {})
            f2 = lambda x: "—" if x is None or x != x else f"{x:.2f}"  # noqa: E731
            L.append(f"| {n} | {R11.pct(r['win'], 0)} | {R11.pp(r['chain_diff'])} | {f2(g.get('dsr'))} | {f2(g.get('dsr_program_report'))} | "
                     f"{R11.pp(r['half1'])} | {R11.pp(r['half2'])} | {R11.pp(r['cost_x2'])} | {R11.pp(r['chain_diff_no_block'])} | {R11.pp(r['delay5'])} | "
                     f"{R11.pp(r.get('vs_ew'))} | {R11.pp(r.get('loo_min'))} | {R11.pp(r.get('no_2022'))} | {R11.pct(r['te'])} | {'○' if g.get('pass') else '×'} |")
        if gate:
            L += ["", f"올림: {json.dumps(plain(gate.get('promote')), ensure_ascii=False)}"]
    if diag:
        L += ["", "## 진단(시도 0, 판정에 쓰지 않음)", ""] + [f"- {k}: {json.dumps(plain(v), ensure_ascii=False, default=str)[:1500]}" for k, v in diag.items()]
    return "\n".join(L) + "\n"


def _write(out, name: str, md: str, js: dict) -> None:
    (out / f"{name}.md").write_text(md)
    (out / f"{name}.json").write_text(json.dumps(plain(js), ensure_ascii=False, indent=1, default=str))
    print(md)


def _strip(r: dict) -> dict:
    return {k: v for k, v in r.items() if not k.startswith("_")}


def _lock_count(conn) -> int:
    if conn is None or not hasattr(conn, "cursor"):
        return 0
    from quant.kr.oneshot import LOCK
    with conn.cursor() as cur:
        cur.execute("select count(*) from experiments where strategy = %s", (KEY + LOCK,))
        return int(cur.fetchone()[0])


def gates_all(raw: dict, cs: list[dict]) -> tuple[dict, dict]:
    """F: 17차 FG0~FG5(6개 업종) + 원자료 흔들기. K: KG0~KG5. D3 S2′(보고)."""
    from quant.ingest import etf_shares as E
    d = R17.build(raw)
    need = list(SECTORS6) + [REF]
    g = {"FG0 받기": R17.fg0(raw.get("manifest") or {}, d, need, [t for t in E.SSGA if t != REF], raw.get("px_extra") or set()),
         "FG1 기간·빈 날": R17.fg1(d), "FG2 좌수×NAV≈순자산": R17.fg2(raw.get("shares") or {}, need), "FG3 분할 고침": R17.fg3(d, need),
         "FG4 봉인 뒤 0줄": R17.fg4(d)}
    dd = d.cut(DISC_END)
    g["FG5 누수 흔들기"] = leak_test_f(dd, cs, list(SECTORS6), panel=[t for t in E.SSGA if t != REF and t in dd.sh and t in dd.px][:12])
    g["FG5′ 원자료 흔들기"] = raw_leak_f(raw, cs, list(SECTORS6))
    days_k = kr_days(raw)
    kr = raw.get("kr_all")
    k = build_k(kr, days_k, raw.get("us_px") or {}) if kr is not None and len(kr) else None
    if k is not None:
        k1 = kg1(k, cs[-2])
        idx = raw.get("idx_days")
        g["KG0 빈 날"] = kg0(kr, idx if idx is not None and len(idx) else days_k)
        g["KG1 자격 묶음 6개 4년"] = k1
        g["KG2 좌수×NAV≈순자산·분할"] = kg2(k)
        g["KG3 분배 대리 검산"] = kg3(k, d.px[REF], d.fx, pd.Timestamp(k1["start"]) if k1.get("start") else None)
        g["KG4 봉인 뒤 0줄"] = kg4(k)
        g["KG5 원자료 흔들기"] = kg5(kr, days_k, raw.get("us_px") or {}, cs)
        groups = {}
        for c in k.key.columns:
            kc = k.key[c].dropna()
            if len(kc):
                groups[kc.iloc[-1]] = proxy_of(kc.iloc[-1])
        g["K 묶음(기초지수 이름 → 분배 대리)"] = {"pass": True, "n": len(groups), "map": dict(sorted(groups.items()))}
    else:
        g["KG0 빈 날"] = {"pass": False, "why": "kr/etf_all 없음"}
    f_ok = all(g[x]["pass"] for x in ("FG0 받기", "FG2 좌수×NAV≈순자산", "FG3 분할 고침", "FG4 봉인 뒤 0줄", "FG5 누수 흔들기", "FG5′ 원자료 흔들기")) \
        and g["FG1 기간·빈 날"]["fm"] != "×"
    k_ok = k is not None and all(g[x]["pass"] for x in ("KG0 빈 날", "KG1 자격 묶음 6개 4년", "KG2 좌수×NAV≈순자산·분할", "KG3 분배 대리 검산",
                                                         "KG4 봉인 뒤 0줄", "KG5 원자료 흔들기"))
    g["D3 S2′(보고)"] = {"pass": True, **s2_prime(kr, k)}
    g["pass"] = bool(f_ok or k_ok)
    return g, {"families": {"FM": bool(f_ok), "K": bool(k_ok)}, "d": d, "k": k}


def run(conn, store, *, ids: set[str], sha: str, out, log=print) -> int:
    """R18_GATES: 관문·S0·D3(잠금 없음). R18_DIAG: D1·D2(시도 0). R18: 관문 → 점검 → 잠금 → 1회 → 판정 → 조건부 M → D4·D5 → 기록. R18C: 올린 FM 칸 확인."""
    from quant.ingest import etf_shares as E
    from quant.kr import oneshot
    from quant.kr.run import fresh_conn
    t_0 = time.time()
    cs = cells()
    by = {c["name"]: c for c in cs}
    meta = {"plan_issue": PLAN_ISSUE, "round": 18, "code_version": sha, "n_trials": PREV_TRIALS, "cells": len(cs), "cells_hash": cells_hash(cs)}
    if "R18C" in ids:
        return run_confirm(conn, store, sha=sha, out=out, log=log, meta=meta)
    raw = load_raw(conn, store)
    if "R18_DIAG" in ids:
        d = R17.build(raw)
        t1 = [c for c in R17.cells() if c["name"] == "T1_SSI"][0]
        diag = {"D1·D2 T1": t1_mix(d, t1), "D4 T1 세금 판": t1_tax(d, t1), "D1·D2 판별(판정 #343 ②)": t1_views(d, t1)}
        _write(out, "r18-diag", table(meta | {"note": "진단만(시도 0)"}, {}, diag=diag), {"meta": meta, "diag": diag})
        return 0
    reason = os.environ.get("R18_RERUN") or None
    if "R18" in ids and oneshot.taken(conn, KEY) and not reason:
        raise SystemExit(f"{KEY}: 이미 잠겨 있다 — 한 번만 잰다")
    g, ctx = gates_all(raw, cs)
    fam = ctx["families"]
    log("자료 관문: " + ("통과" if g["pass"] else "미달") + f" · 가족 {fam}")
    d, k = ctx["d"], ctx["k"]
    dd = d.cut(DISC_END)
    names = list(SECTORS6)
    pre = {}
    for c in cs:
        if c["family"] == "FM" and not fam["FM"]:
            pre[c["name"]] = {"measure": False, "why": "F 자료 관문 미달 → 재지 않음"}
        elif c["family"] == "K" and not fam["K"]:
            pre[c["name"]] = {"measure": False, "why": "K 자료 관문 미달 → 재지 않음(규칙을 실시간 줄로 얼릴지는 사람에게 묻는다)"}
        elif c["kind"] == "ml":
            pre[c["name"]] = {"measure": False, "conditional": True, "why": f"조건부 — {c['cond']}"}
        elif c["family"] == "K":
            pre[c["name"]] = precheck_k(k, c)
        else:
            pre[c["name"]] = precheck_f(dd, c, names)
    if not g["pass"] or "R18" not in ids:
        _write(out, "r18", table(meta, g, pre), {"meta": meta, "gates": g, "pre": pre, "families": fam})
        return 0 if (g["pass"] or "R18" not in ids) else 1
    measured = [n for n, p in pre.items() if p.get("measure")]
    excluded = [n for n, p in pre.items() if not p.get("measure") and not p.get("conditional")]
    if not measured:
        meta["note"] = "S0를 넘은 칸 없음 → 잠그지 않고 끝(시도 0)"
        _write(out, "r18", table(meta, g, pre), {"meta": meta, "gates": g, "pre": pre, "families": fam})
        return 0
    ex_hash = hashlib.sha256(",".join(excluded).encode()).hexdigest()[:8]
    if store is not None:
        store.put_json("lab/r18/cells.json", {"hash": meta["cells_hash"], "plan": PLAN_ISSUE, "cells": cs, "pre": plain(pre), "excluded": excluded,
                                              "names": names, "families": fam})
    conn = fresh_conn(conn)
    before = _lock_count(conn)
    oneshot.acquire(conn, KEY, plan=PLAN_ISSUE, period=PERIOD, sha=sha, data_version=f"cells:{meta['cells_hash']}|excl:{len(excluded)}:{ex_hash}",
                    reason=reason)
    rows: dict = {}
    for n in measured:
        try:
            rows[n] = measure_k(k, by[n]) if by[n]["family"] == "K" else measure_f(dd, by[n], names)
        except Exception as e:  # noqa: BLE001 — 오류 난 칸도 센다
            rows[n] = {"error": f"{type(e).__name__}: {str(e)[:120]}"}
    gate = gate_cells(rows, cs)
    ml_info = {}
    if fam["FM"]:
        panel = R17.ml_panel(dd, [t for t in E.SSGA if t != REF])
        frames = None
        for mname in ("M1_RIDGE", "M2_HGB", "M3_MLP"):
            c = by[mname]
            fm_rows = {x: y for x, y in rows.items() if by[x]["family"] == "FM"}
            if not R17.ml_go(mname, fm_rows, R17.cells()):
                pre[mname]["why"] = f"조건 미달({c['cond']}) → 재지 않음(N에 안 넣음)"
                break
            try:
                frames = frames if frames is not None else R17.ml_frames(dd, panel)
                preds, info = R17.ml_predict(dd, panel, names, c["model"], frames=frames, alpha=c.get("alpha", 10.0))
                ml_info[mname] = info
                pc = precheck_f(dd, c, names, preds=preds) if preds else {"measure": False, "why": "예측 없음(학습 표본 부족)"}
                pre[mname] = pc | {"conditional": True}
                if not pc["measure"]:
                    break
                rows[mname] = measure_f(dd, c, names, preds=preds)
                rows[mname]["_preds"] = preds
            except Exception as e:  # noqa: BLE001
                rows[mname] = {"error": f"{type(e).__name__}: {str(e)[:120]}"}
            gate = gate_cells(rows, cs)
    gate["_trades"] = {x: y.get("trades", 0) for x, y in rows.items() if "error" not in y}
    gate["promote"] = promote(gate, cs)
    gate.pop("_trades", None)
    # D4 세금 판·D5 9업종 판(보고만)
    diag = {}
    t1 = [c for c in R17.cells() if c["name"] == "T1_SSI"][0]
    try:
        diag["D4 T1 세금 판"] = t1_tax(d, t1)
    except Exception as e:  # noqa: BLE001
        diag["D4 T1 세금 판"] = {"error": type(e).__name__}
    for n, r in rows.items():
        if "error" in r or not gate["cells"].get(n, {}).get("pass"):
            continue
        try:
            if by[n]["family"] == "K":
                nt, _, _ = run_k(k, by[n], dec=r["_dec"], tax=True)
                diag[f"D4 {n} 세금 판"] = tax_report(nt, k_ref(k), by[n]["cost"])
            else:
                nt, _, _ = run_f(dd, by[n], names, sig=r["_sig"], sel=r["_sel"], tax=True)
                diag[f"D4 {n} 세금 판"] = tax_report(nt, dd.px[REF], by[n]["cost"])
        except Exception as e:  # noqa: BLE001
            diag[f"D4 {n} 세금 판"] = {"error": type(e).__name__}
    for n, r in rows.items():
        if by[n]["family"] == "FM" and by[n]["kind"] != "ml" and "error" not in r:
            try:
                r9 = measure_f(dd, by[n], list(R17.CORE9), extra=False)
                diag[f"D5 {n} 9업종 판"] = {"win": r9["win"], "chain_diff": r9["chain_diff"]}
            except Exception as e:  # noqa: BLE001
                diag[f"D5 {n} 9업종 판"] = {"error": type(e).__name__}
    n_trials = PREV_TRIALS + len(rows) * (before + 1)
    meta.update({"n_trials": n_trials, "measured": len(rows), "excluded": len(excluded)})
    if reason:
        meta["rerun"] = {"reason": reason, "run_no": before + 1}
    log(f"잰 칸 {len(rows)} · 통과 {sum(1 for v in gate['cells'].values() if v.get('pass'))} · 올림 {gate['promote']} ({time.time() - t_0:.0f}초)")
    if store is not None:
        pm = gate["promote"]
        store.put_json("lab/r18/promote.json", {"plan": PLAN_ISSUE, "cells_hash": meta["cells_hash"], "names": names,
                                                "fm": {"name": pm["fm"], "cell": by[pm["fm"]]} if pm["fm"] else None,
                                                "k": {"name": pm["k"], "cell": by[pm["k"]]} if pm["k"] else None})
    conn = fresh_conn(conn)
    if conn is not None:
        from quant.lab.registry import DbRegistry, Experiment
        reg = DbRegistry(conn)
        dv = f"etf_shares:{len(raw['shares'])}|kr_etf:{0 if k is None else k.info['codes']}"
        for n, r in rows.items():
            m = _strip(r) | {"gate": plain(gate["cells"].get(n)), "n_trials": n_trials, "n_round": len(rows), "domain": "discovery",
                             "family": by[n]["family"], "hash": by[n]["hash"], "pre": plain(pre.get(n))}
            reg.add(Experiment(f"R18_{n}", by[n]["id"], {"plan": PLAN_ISSUE, "round": 18, "cell": {x: y for x, y in by[n].items() if x != "name"}},
                               PERIOD, dv, sha, plain(m), False))
        conn.commit()
    meta["elapsed_s"] = round(time.time() - t_0)
    _write(out, "r18", table(meta, g, pre, rows, gate, diag), {"meta": meta, "gates": g, "families": fam, "pre": pre, "gate": gate, "ml": ml_info,
                                                               "diag": diag, "rows": {n: _strip(r) for n, r in rows.items()}})
    return 0


def run_confirm(conn, store, *, sha: str, out, log=print, meta: dict) -> int:
    """R18C: 올린 FM 칸 1개만, 2019-01~2025-06 한 번(조절값 그대로). 올린 칸이 없으면 돌리지 않는다."""
    from quant.ingest import etf_shares as E
    from quant.kr import oneshot
    from quant.kr.run import fresh_conn
    prom = (store.get_json("lab/r18/promote.json", {}) or {}) if store is not None else {}
    if not (prom.get("fm") or {}).get("name"):
        print("18차 확인: 올린 F·M 칸 없음 → 돌리지 않는다(확인 구간은 열지 않음)")
        return 0
    key = KEY + "C"
    reason = os.environ.get("R18_RERUN") or None
    if oneshot.taken(conn, key) and not reason:
        raise SystemExit(f"{key}: 이미 잠겨 있다 — 확인은 한 번만")
    cell = prom["fm"]["cell"] | {"name": prom["fm"]["name"]}
    names = prom.get("names") or list(SECTORS6)
    raw = R17.load_raw(conn, store)
    d = R17.build(raw)
    conn = fresh_conn(conn)
    oneshot.acquire(conn, key, plan=PLAN_ISSUE, period="valid", sha=sha, data_version=f"cell:{cell['name']}:{cell['hash']}", reason=reason)
    preds = None
    if cell["kind"] == "ml":
        panel = R17.ml_panel(d, [t for t in E.SSGA if t != REF])
        preds, _ = R17.ml_predict(d, panel, names, cell["model"], alpha=cell.get("alpha", 10.0))
    r = confirm_f(d, cell, names, preds=preds)
    log(f"18차 확인 {cell['name']}: {'통과' if r['pass'] else '미달'}")
    if store is not None:
        store.put_json("lab/r18/confirm.json", {"plan": PLAN_ISSUE, "name": cell["name"], "pass": r["pass"], "gates": r["gates"]})
    conn = fresh_conn(conn)
    if conn is not None:
        from quant.lab.registry import DbRegistry, Experiment
        DbRegistry(conn).add(Experiment(f"R18C_{cell['name']}", cell["id"], {"plan": PLAN_ISSUE, "round": 18, "confirm": True}, "valid",
                                        "2019-01~2025-06", sha, plain(_strip(r)), False))
        conn.commit()
    md = "\n".join([f"# 18차 확인(R18C) {cell['name']} — 2019-01~2025-06", "",
                    f"- 이긴 비율 {R11.pct(r['win'], 0)} · 사슬 차이 {R11.pp(r['chain_diff'])} · 고루 들기 대비 {R11.pp(r['vs_ew'])}",
                    f"- 관문: {json.dumps(r['gates'], ensure_ascii=False)} → {'통과' if r['pass'] else '미달'}"]) + "\n"
    _write(out, "r18c", md, {"meta": meta, "cell": cell, "result": _strip(r)})
    return 0
