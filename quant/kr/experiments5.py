"""한국 종목 순위 5차(Fable 설계 #159): 2010~2019 **밖 표본 1회 측정**. 주문 코드 없음.

1~4차(2021-01~2024-06 개발 · 2024-07~2025-06 검증)에서 이미 굳힌 규칙을 **그대로** 2010~2019에 한 번만 잰다.
새 규칙·조절값 탐색은 없다. 조절값을 바꿔 다시 돌리면 그 순간 밖 표본이 또 하나의 개발 구간이 되므로, 실행은 한 번뿐이고 코드가 두 번째 실행을 거부한다.

구간 A(가격만 쓰는 실험): 신호일 2011-01~2019-11. 구간 B(재무 쓰는 실험): 자료 보유율만으로 정한다(수익을 보지 않는다).
관문 G0~G3을 먼저 찍고, 최소 검출 효과 표를 수익 평균보다 **먼저** 출력한다. 결론 문장은 설계에 미리 적힌 표대로 코드가 만든다.
"""
from __future__ import annotations

import os
import time

import numpy as np
import pandas as pd

from . import experiments as E1
from . import experiments2 as E2
from . import lab as L
from . import panel as P

PLAN_ISSUE: int | None = 159
PREV_TRIALS, ROUND_TRIALS = 327, 9               # 한국 295(미국 8차까지의 205 포함) + 미국 9차에서 늘어난 32
N_TRIALS = PREV_TRIALS + ROUND_TRIALS            # 336
CONSERVATIVE_TRIALS = 541                        # 보수적으로 205를 두 번 센 값(설계 #159가 같이 적으라고 한 숫자)
TRIAL_VAR = 0.0                                  # DSR 분산 통일(= 1/달 수)

DROP, BACK, GONE, TOP, KEEP = 0.20, 0.30, 0.5, E1.TOP, E1.KEEP
SEEDS_P4, CAPITAL = 200, 1e8
MIX_W, RF_SERIES = 0.77, "IR3TIB01KRM156N"       # 2021~24에서 잰 민감도로 고정 · 한국 3개월 금리(전월 값)

# 신호일 구간과 자료 끊는 달. 구간 A는 2011-01부터(가격 특성에 252거래일이 필요해 2010년은 준비 기간)
OOS = ("2011-01-01", "2019-11-30", "2020-03")
DATA_START = "2010-01-01"

# 연도별 매도 거래세(코스피는 농어촌특별세 포함). 2019-06-03부터 0.25%지만 2019년 전체를 0.30%로 둔다(전략에 불리한 쪽)
TAX_BY_YEAR = {y: 0.0030 for y in range(2010, 2020)} | {2020: 0.0025, 2021: 0.0023, 2022: 0.0023, 2023: 0.0020, 2024: 0.0018, 2025: 0.0015, 2026: 0.0020}

# G0 재현 관문: 지금 코드로 개발 구간(2021-01~2024-06)을 다시 계산했을 때 나와야 하는 2~3차 숫자
G0_REF = {"BE2": (0.0046, 0.0002), "K2_C1": (0.0122, 0.0005), "BR6": (0.0127, 0.0005)}

# 통과 문턱(설계 #159, 결과를 보기 전에 고정)
TH_C1, TH_C1_HALF = 0.0040, 0.0055               # 재현 +0.40%p · 반증은 m + 1.28se < +0.55%p
TH_E2, TH_E2_ALPHA, TH_P4 = 0.00215, 0.0015, 0.0020
MDD_GAP, CAP_GAP = -0.03, 0.0020                 # 낙폭은 기준선보다 3%p 넘게 깊지 않게 · 시총가중 대비 +0.20%p
T_MAIN = 2.0

NAMES = {
    "K5_C1": "실적 바구니 반 + 가치 바구니 반(=K2_C1)",
    "K5_R6": "실적 개선 바구니(=K1_R6, 방향 확인용)",
    "K5_R4": "가치 바구니(=K1_R4, 방향 확인용)",
    "K5_E2": "저변동 하위 20%만 빼고 전부(=K2_E2)",
    "K5_E2BH": "같은 거르기, 되돌리지 않는 금액 장부",
    "K5_E2CAP": "거르기 보유 vs 시총 가중",
    "K5_E2MIX": "거르기 보유 vs 시총가중 77% + 현금 23%",
    "K5_P4": "업종별 고르게 100종목·1주 단위(=K3_P4)",
    "K5_M1": "S&P 75% + K5_C1 25%(보고 전용)",
}
FIN_IDS = ("K5_C1", "K5_R6", "K5_R4", "K5_M1")   # 재무를 쓰는 실험 = 구간 B
NOTE = ("국내 주식 양도세 0 가정(대주주 제외) · 연도별 거래세율(2010~2019 0.30%) · 30~100종목을 한 날 종가 근처에 체결할 수 있는지는 "
        "주문금액 ÷ 20일 평균 거래대금으로 보고한다. 배당은 한국 쪽에 빠져 있다(한국에 불리한 쪽)")


# ------------------------------------------------------------------ 구간·관문
def section_b(ds: L.Dataset, months: list, need: float = 0.8) -> dict:
    """구간 B(재무 실험)의 시작 달: 후보 중 최근 4분기 영업이익이 있는 종목과 실적 개선 점수가 되는 종목이 **둘 다** need 이상인 첫 달.
    수익을 보지 않고 자료 보유율만으로 정한다(결과가 좋은 시작점을 고르는 것을 막으려고)."""
    ok = [t for t in months if ds.meta.get(t, {}).get("ttm_share", 0) >= need and ds.meta.get(t, {}).get("sue_share", 0) >= need]
    first = ok[0] if ok else None
    use = [t for t in months if first is not None and t >= first]
    return {"start": first, "months": len(use), "need": need, "_months": use,
            "ttm_median": float(np.median([ds.meta[t]["ttm_share"] for t in use])) if use else None,
            "sue_median": float(np.median([ds.meta[t]["sue_share"] for t in use])) if use else None}


def min_effect(diff: pd.Series | None, months: int, t_need: float = T_MAIN, power_z: float = 0.84) -> dict:
    """이 표본으로 잡아낼 수 있는 최소 효과 = (t문턱 + 0.84) × 달 차이 표준편차 ÷ √달 수.
    문턱을 정하는 데 쓰지 않는다(문턱은 설계에 고정). 수익 평균보다 먼저 찍어, 통과 못 한 것이 '효과 없음'의 증거가 아닌 경우를 미리 보이게 한다."""
    if diff is None or len(diff) < 3:
        return {"months": int(0 if diff is None else len(diff)), "sd": None, "mde": None}
    sd = float(diff.std(ddof=1))
    return {"months": int(len(diff)), "sd": sd, "mde": float((t_need + power_z) * sd / np.sqrt(len(diff)))}


def crisis_window(base: pd.Series) -> tuple[pd.Timestamp, pd.Timestamp] | None:
    """기준선의 최대 낙폭 구간(고점 다음 달 ~ 저점 달). 결과를 보고 구간을 고르지 않도록 '기준선으로' 정의를 고정한다."""
    if base is None or len(base) < 3:
        return None
    nav = (1 + base.fillna(0)).cumprod()
    dd = nav / nav.cummax() - 1
    low = dd.idxmin()
    peak = nav.loc[:low].idxmax()
    after = [t for t in base.index if t > peak]
    return (after[0], low) if after and low > peak else None


def drop_crisis(x: pd.Series, win: tuple | None) -> pd.Series:
    return x if win is None else x[(x.index < win[0]) | (x.index > win[1])]


def fill_ratio(mk: L.Market, months: list, univ: dict, n: int, capital: float = CAPITAL) -> dict:
    """체결 가능성 진단: 한 종목 주문금액(자본 ÷ n) ÷ 20일 평균 거래대금. 후보 전체에 대해 달마다 중앙값·95% 분위를 낸다.
    종가 단일가에 몰리는 거래량 비율은 우리 자료에 없다 → 이 비율과 슬리피지 0.30% 스트레스로 대신 본다."""
    order = capital / max(n, 1)
    med, p95, worst = [], [], []
    for t in months:
        if t not in mk.val20.index:
            continue
        v = mk.val20.loc[t].reindex(univ.get(t, [])).replace(0, np.nan).dropna()
        if not len(v):
            continue
        r = order / v
        med.append(float(r.median()))
        p95.append(float(r.quantile(0.95)))
        worst.append(float(r.max()))
    if not med:
        return {}
    return {"주문금액": order, "중앙값": float(np.median(med)), "95% 분위": float(np.median(p95)), "최악 달의 최악 종목": float(np.max(worst)),
            "달 수": len(med)}


def g1_source(px: pd.DataFrame, p: P.Panel) -> dict:
    """G1 출처 이음새: KRX(2010~2019)와 공공데이터포털(2020~)이 같은 뜻·단위인가.
    ① 등락률이 종가 변화와 맞는 줄 비율 ② 시총 ÷ (종가 × 주식수) 중앙값 ③ 2019-12 → 2020-01 시총·거래대금 중앙값 비율."""
    out = {}
    d = px.copy()
    d["date"] = pd.to_datetime(d["date"])
    if "source" in d:
        out["출처별 줄"] = {str(k): int(v) for k, v in d["source"].value_counts().items()}
    cl, rt = p.close.ffill(), p.ret
    raw = cl / cl.shift(1) - 1
    ok = ((rt - raw).abs() <= 0.005) & p.traded & p.traded.shift(1, fill_value=False)
    tot = (p.traded & p.traded.shift(1, fill_value=False)).to_numpy().sum()
    out["등락률↔종가 일치"] = float(ok.to_numpy().sum() / tot) if tot else None
    if p.shares is not None:
        implied = (p.mcap / (p.close * p.shares)).replace([np.inf, -np.inf], np.nan)
        out["시총÷(종가×주식수) 중앙값"] = float(np.nanmedian(implied.to_numpy()))
    for col, name in (("mcap", "시총"), ("value", "거래대금")):
        a = getattr(p, col).loc[getattr(p, col).index < "2020-01-01"]
        b = getattr(p, col).loc[getattr(p, col).index >= "2020-01-01"]
        if len(a) and len(b):
            x, y = float(np.nanmedian(a.iloc[-1].to_numpy())), float(np.nanmedian(b.iloc[0].to_numpy()))
            out[f"경계 {name} 비율(2020-01÷2019-12)"] = float(y / x) if x else None
    out["pass"] = bool((out.get("등락률↔종가 일치") or 0) >= 0.98
                       and 0.98 <= (out.get("시총÷(종가×주식수) 중앙값") or 0) <= 1.02
                       and all(0.8 <= (out.get(f"경계 {n_} 비율(2020-01÷2019-12)") or 1.0) <= 1.25 for n_ in ("시총", "거래대금")))
    return out


def g3_survivor(ds: L.Dataset, p: P.Panel, months: list) -> dict:
    """G3 재무 쪽 생존 편향: '나중에 사라진 후보'와 '살아남은 후보'의 재무 보유율 차이. 20%p를 넘으면 딱지를 붙인다."""
    alive_last = p.traded.iloc[-20:].any()
    gone_rate, live_rate = [], []
    for t in months:
        codes = ds.X.get(t)
        if codes is None or not len(codes):
            continue
        have = ~codes.index.isin(ds.nofund.get(t, []))
        gone = ~alive_last.reindex(codes.index).fillna(False).to_numpy()
        if gone.any():
            gone_rate.append(float(have[gone].mean()))
        if (~gone).any():
            live_rate.append(float(have[~gone].mean()))
    if not gone_rate or not live_rate:
        return {"pass": True, "note": "사라진 후보가 없어 비교하지 않았다"}
    g, l_ = float(np.mean(gone_rate)), float(np.mean(live_rate))
    return {"사라진 후보 재무 보유율": g, "살아남은 후보 재무 보유율": l_, "차이": l_ - g, "pass": bool(abs(l_ - g) <= 0.20)}


def g0_replication(px: pd.DataFrame, log=print) -> dict:
    """G0 재현 관문: 지금 코드로 개발 구간(2021-01~2024-06)을 다시 계산해 2~3차 숫자가 나오나.
    새 증거로 세지 않는다(같은 구간을 다시 보는 것). 어긋나면 수익을 찍지 않고 멈춘다."""
    start, end, cut_ym = E1.PERIODS["dev"]
    d = px.copy()
    d["date"] = pd.to_datetime(d["date"])
    cut = E1.cut_date(pd.DatetimeIndex(sorted(d["date"].unique())), cut_ym)
    p = P.Panel.build(d[d["date"] <= cut])
    sig = [t for t in p.month_ends() if pd.Timestamp(E1.START) <= t <= pd.Timestamp(end) + pd.offsets.MonthEnd(0)]
    ds = L.build(p, pd.DataFrame(), pd.DataFrame(), None, None, start=E1.START, end=end, gone_loss=GONE, log=lambda s: None, **E1.UNIV)
    mk = L.market(p, ds.dates, GONE)
    months = [t for t in mk.me if pd.Timestamp(start) <= t]
    univ = {t: ds.X[t].index for t in ds.dates}
    lv = L.walk(ds, {"kind": "rule", "spec": E2.LOWVOL}, log=lambda s: None)
    eq = L.bench_eq(univ, mk)
    net = L.exclusion(lv, mk, drop=DROP, back=BACK, weight="eq")["net"]
    be2 = float((net.reindex(months) - eq.reindex(months)).dropna().mean())
    ref, tol = G0_REF["BE2"]
    out = {"BE2 월 초과": be2, "2차 값": ref, "허용": tol, "달": len(months), "pass": bool(abs(be2 - ref) <= tol)}
    log(f"G0 재현: BE2 {be2 * 100:+.2f}%p (2차 {ref * 100:+.2f}%p ±{tol * 100:.2f}) → {'통과' if out['pass'] else '미달'}")
    return out


# ------------------------------------------------------------------ 측정
def measure(net: pd.Series, base: pd.Series, months: list, cap: pd.Series | None = None, crisis: tuple | None = None) -> dict:
    """한 실험의 숫자. '가장 큰 위기 하나를 뺀' 값을 기본으로 함께 낸다(판정 #149 숙제)."""
    n = net.reindex(months).dropna()
    b = base.reindex(n.index).dropna()
    ix = n.index.intersection(b.index)
    n, b = n.reindex(ix), b.reindex(ix)
    d = (n - b).dropna()
    half = len(d) // 2
    out = {"months": int(len(d)), "cagr": L.stats(n)["cagr"], "base_cagr": L.stats(b)["cagr"], "mdd": L.stats(n)["mdd"], "base_mdd": L.stats(b)["mdd"],
           "excess": float(d.mean()) if len(d) else None, "t": L.tstat_safe(d) if len(d) > 2 else None,
           "win": float((d > 0).mean()) if len(d) else None, "se": float(d.std(ddof=1) / np.sqrt(len(d))) if len(d) > 1 else None,
           "half1": float(d.iloc[:half].mean()) if half else None, "half2": float(d.iloc[half:].mean()) if half else None,
           "down": L.down_capture(n, b), "up_diff": float(d[b > 0].mean()) if (b > 0).any() else None,
           "_net": n, "_base": b, "_ex": d}
    if crisis is not None:
        dc = drop_crisis(d, crisis)
        out["excess_no_crisis"] = float(dc.mean()) if len(dc) else None
        out["cagr_no_crisis"] = L.stats(drop_crisis(n, crisis))["cagr"] if len(drop_crisis(n, crisis)) > 2 else None
    if cap is not None:
        dc = (n - cap.reindex(n.index)).dropna()
        out["vs_cap"] = float(dc.mean()) if len(dc) else None
        out["vs_cap_t"] = L.tstat_safe(dc) if len(dc) > 2 else None
    return out


def judge_c1(m: dict) -> dict:
    """재무 계열 판정: 재현 / 반증 / 애매 (설계 #159 통과 기준 1)."""
    if not m or m.get("excess") is None or (m.get("months") or 0) < 36:
        return {"code": "판정 불가", "why": "구간 B가 36달 미만이거나 숫자가 없다"}
    x, se, t = m["excess"], m.get("se") or 0.0, m.get("t") or 0.0
    if x >= TH_C1 and t >= T_MAIN:
        return {"code": "재현", "why": f"월 {x * 100:+.2f}%p ≥ +0.40%p · t {t:.1f} ≥ 2.0"}
    if x <= 0 or x + 1.28 * se < TH_C1_HALF:
        return {"code": "반증", "why": f"월 {x * 100:+.2f}%p · 2021~24 크기의 절반(+0.55%p)에도 못 미친다고 90% 확신"}
    return {"code": "애매", "why": f"월 {x * 100:+.2f}%p (t {t:.1f}) — 재현도 반증도 아니다"}


def seal_ready(m: dict, extra: dict) -> dict:
    """'재현'일 때 봉인 자격: 낙폭·위기 제외·절반·비용·지연·지수형 대비·한쪽 쏠림·자료(G4)."""
    c = {"낙폭": bool(m["mdd"] - m["base_mdd"] >= MDD_GAP and (m["down"].get("mean") is None or m["down"]["mean"] >= m["down"]["base"])),
         "위기 하나 빼고": bool((m.get("excess_no_crisis") or -1) > 0),
         "앞뒤 절반": bool((m.get("half1") or -1) > 0 and (m.get("half2") or -1) > 0),
         "비용·지연": bool(all(v is not None and v > 0 for v in extra.get("stress", {}).values())),
         "지수형 대비": bool((m.get("vs_cap") or -1) >= CAP_GAP),
         "한쪽 쏠림 아님": bool(extra.get("r6", -1) > 0 and extra.get("r4", -1) > 0),
         "자료(G4)": bool(extra.get("g4", True))}
    return {"rules": c, "pass": all(c.values()), "fails": [k for k, v in c.items() if not v]}


def judge_e2(m: dict, bh: dict | None, p4: dict | None, mix_ok: bool, cap_ok: bool) -> dict:
    """거르기 계열 판정: 틀 안 재현 · 남는 몫 · 봉인 자격 (설계 #159 통과 기준 2)."""
    inside = bool(m and m.get("excess") is not None and m["excess"] >= TH_E2 and (m.get("t") or 0) >= T_MAIN
                  and all(v is None or v >= TH_E2 for v in (m.get("stress") or {}).values()))
    alpha = (bh or {}).get("alpha")
    rest = bool(alpha is not None and alpha >= TH_E2_ALPHA and ((bh or {}).get("alpha_t") or 0) >= T_MAIN
                and ((bh or {}).get("excess_no_crisis") or -1) > 0)
    shape = bool(p4 and (p4.get("excess_med") or -1) >= TH_P4 and (p4.get("plus_share") or 0) >= 0.8)   # 씨앗 사이의 t는 쓰지 않는다(판정 #170 — 같은 달 수익을 여러 번 센 값이라 뜻이 없다)
    return {"inside": inside, "rest": rest, "shape": shape, "seal": bool(inside and rest and shape and mix_ok and cap_ok)}


def labels_of(m: dict, large: dict | None) -> list[str]:
    out = []
    if m and m.get("up_diff") is not None and m["up_diff"] < 0.0010:
        out.append("방어형(오른 달의 차이가 +0.10%p 미만)")
    if large is not None and (large.get("excess") or 0) <= 0:
        out.append("소형주 의존(대형 1~200위 안에서는 차이 없음)")
    return out


def conclusions(c1: dict, seal: dict | None, e2: dict, target: dict, labels: list[str]) -> list[str]:
    """설계 #159 '결론 사전 등록' 표 그대로. 결과를 보고 고르는 것이 아니라 결과가 이 문장을 고른다."""
    out = []
    if c1["code"] == "재현" and seal and seal["pass"]:
        out.append("**봉인(2025-07~) 열 자격** — 사람 승인 뒤 K5_C1 하나로 한 번만. 봉인 통과 기준도 지금 고정: "
                   "KB_BH 대비 월평균 > 0, 이긴 달 ≥ 절반, 최악 손실 차이 ≥ −3%p. 통과해도 '주문 없는 장부 후보'까지이고, "
                   "모의투자 후보는 2016~19와 봉인 둘 다 '목표 도달'이며 DSR ≥ 0.95일 때만.")
    elif c1["code"] == "재현":
        out.append("**K5_C1은 재현됐지만 추가 조건에서 탈락** — 2021~25에서 두 번 나온 모양이 세 번째다. "
                   "**'30종목 같은 비중 집중 바구니'를 자동매매 후보에서 닫는다.** 봉인은 열지 않는다. "
                   "낙폭을 고치려는 변형(종목 수 늘리기·현금 섞기·거르기 얹기)을 2010~2019나 2021~2024에 돌리지 않는다"
                   f"(미달: {', '.join(seal['fails']) if seal else '-'}). 남는 것은 주문 없는 장부에 지금 규칙 그대로 기록하는 것뿐(사람 결정).")
    elif c1["code"] == "애매":
        out.append("**K5_C1 애매** — 봉인을 열지 않는다. 과거 자료로 더 재지 않는다. 재무 계열은 '쉼' — "
                   "봉인 구간이 36달 쌓이는 2028-07 이후에 한 번만 다시 본다.")
    elif c1["code"] == "반증":
        out.append("**K5_C1 반증 — 재무 계열을 닫는다.** \"2021~24의 초과수익은 그 장세 한정이었다\"로 적는다.")
    else:
        out.append(f"**K5_C1 판정 불가({c1['why']})** — 재무 계열 숫자는 '참고'로만 적고 결론을 내지 않는다. "
                   "2015년 이전 재무를 따로 구할지는 사람 결정.")
    if not e2["inside"]:
        out.append("**K5_E2 틀 안 재현 실패 — 거르기를 완전히 닫는다**(성질조차 다른 장세에 없다).")
    elif not e2["rest"]:
        out.append("**K5_E2는 재현, 남는 몫은 미달** — 판정 #140과 같은 결론을 확정: '방어형 성질, 초과수익 없음'. 전략 후보로는 닫고 메모만 남긴다.")
    elif e2["seal"]:
        out.append("**거르기 봉인 자격 충족** — K3_P4 모양(씨앗 0)으로. 딱지는 '한국 몫 안의 기능'.")
    seal_any = (c1["code"] == "재현" and seal and seal["pass"]) or e2["seal"]
    if not seal_any:
        out.append("**재무 계열·거르기 모두 자격 없음 → 한국 종목 순위 트랙을 닫는다.** 2010~2024 자료로 하는 한국 종목 실험은 끝. "
                   "기본 전략은 S&P 보유 + 자동 적립 유지.")
    if target:
        out.append("목표와의 거리: " + " · ".join(f"{k} {v}" for k, v in target.items()))
    if labels:
        out.append("딱지: " + " · ".join(labels))
    return out


def already_run(conn) -> list[str]:
    """1회 실행 잠금: 실험 장부에 K5 결과가 있으면 돌리지 않는다(밖 표본은 한 번만 쓴다)."""
    if conn is None:
        return []
    try:
        with conn.cursor() as cur:
            cur.execute("select distinct strategy from experiments where strategy like 'K5!_%%' escape '!'")
            return sorted(r[0] for r in cur.fetchall())
    except Exception:  # noqa: BLE001
        return []


def alpha_on(y: pd.Series, x: pd.Series) -> dict:
    """y를 x에 회귀한 알파(시장 민감도 몫을 뺀 남는 수익)와 HAC t값."""
    d = pd.concat([y, x], axis=1, keys=["y", "x"]).dropna()
    if len(d) < 12:
        return {"alpha": None, "alpha_t": None, "beta": None}
    X = np.column_stack([np.ones(len(d)), d["x"].to_numpy()])
    beta, tval = L.ols_hac(d["y"].to_numpy(), X, lags=3)                # ols_hac는 (계수, t값)을 준다 — 표준오차가 아니다
    return {"alpha": float(beta[0]), "alpha_t": float(tval[0]) if np.isfinite(tval[0]) else None, "beta": float(beta[1])}


def cash_mix(cap: pd.Series, rf: pd.Series | None, w: float = MIX_W) -> pd.Series:
    """시총 가중 w + 원화 현금 (1−w). 매달 w로 되돌리고 비용은 0으로 둔다(기준선에 유리하게)."""
    r = pd.Series(0.0, index=cap.index) if rf is None else rf.reindex(cap.index).ffill().fillna(0.0)
    return cap * w + r * (1 - w)


# ------------------------------------------------------------------ 라운드
def run_round(px: pd.DataFrame, fund: pd.DataFrame, corp: pd.DataFrame, conn, *, period: str, ids: set[str], sha: str, log=print,
              seeds: int = SEEDS_P4) -> dict:
    import warnings

    from .run import bench_sp500_krw, fresh_conn, macro_frames
    warnings.filterwarnings("ignore", category=RuntimeWarning)
    if period != "oos":
        raise SystemExit("5차는 밖 표본(period=oos)만 본다 — 개발·검증 구간은 다 썼고 봉인은 사람 승인으로만 연다")
    done = already_run(conn)
    if done and not os.environ.get("K5_RERUN"):
        raise SystemExit(f"5차는 한 번만 돌린다 — 실험 장부에 이미 {len(done)}개의 K5 결과가 있다. "
                         "측정 코드 오류로 다시 돌려야 하면 K5_RERUN=1을 주고, 이유를 결과 문서에 적고 시도 수에 9를 더한다")
    if conn is not None:                                                 # 숫자를 계산하기 **전에** 잠근다(판정 #170 — 기록 실패로 여러 번 도는 일을 막는다)
        from . import oneshot
        oneshot.acquire(conn, "K5", plan=PLAN_ISSUE, period=period, sha=sha, reason=os.environ.get("K5_RERUN") or None)
    t0 = time.time()
    start, end, cut_ym = OOS
    px["date"] = pd.to_datetime(px["date"])
    cut = E1.cut_date(pd.DatetimeIndex(sorted(px["date"].unique())), cut_ym)
    px_all = px                                                          # G0 재현(개발 구간 2021~2024)에만 쓴다 — 밖 표본 측정에는 쓰지 않는다
    px = px[px["date"] <= cut]                                           # 이 달 뒤 시세는 읽지 않는다
    fund = fund[fund["filed_date"] <= cut] if len(fund) else fund
    p = P.Panel.build(px, traded_by="volume")                            # V 패널(거래량 > 0일 때만 거래됨) — 4차 이후 기준
    log(f"패널: {len(p.dates)}일 × {len(p.codes)}종목 · 자료 끊는 날 {cut.date()} ({time.time() - t0:.0f}초)")

    gates = {"G1 출처 이음새": g1_source(px, p)}
    log(f"G1: {gates['G1 출처 이음새']}")
    gates["G0 재현"] = g0_replication(px_all, log=log)                   # 개발 구간을 다시 계산하는 검산이라 끊지 않은 시세를 쓴다

    ds = L.build(p, fund, corp, None, None, start=DATA_START, end=end, gone_loss=GONE, log=log, **E1.UNIV)
    mks = {g: L.market(p, ds.dates, g) for g in (GONE, 1.0)}
    mk = mks[GONE]
    months_a = [t for t in mk.me if pd.Timestamp(start) <= t <= pd.Timestamp(end)]
    univ = {t: ds.X[t].index for t in ds.dates}
    secb = section_b(ds, months_a)
    months_b = secb["_months"]
    med_univ = int(np.median([len(univ[t]) for t in months_a])) if months_a else 0
    gates["G2 후보 수"] = {"구간 A 달": len(months_a), "구간 B 달": len(months_b), "구간 B 시작": str(secb["start"].date()) if secb["start"] else None,
                       "후보 중앙값": med_univ, "pass": bool(len(months_a) >= 60 and med_univ >= 100)}
    # 구간 B가 36달 미만인 것은 관문 미달이 아니라 **재무 계열 판정 불가**다(설계 #159의 사전 등록 갈래). 가격만 쓰는 실험은 그대로 간다.
    gates["G3 재무 생존 편향"] = g3_survivor(ds, p, months_b or months_a)
    log(f"G2: {gates['G2 후보 수']} · G3: {gates['G3 재무 생존 편향']}")
    hard = [k for k in ("G0 재현", "G1 출처 이음새", "G2 후보 수") if not gates[k].get("pass")]
    if hard:
        raise SystemExit(f"자료 관문 미달 {hard} — 한 번뿐인 측정을 버그에 쓰지 않는다. 고친 뒤 처음부터")

    need = {"earn", "value", "lowvol"}
    sc = {k: v for k, v in E2.all_scores(ds, set(), log=log).items() if k in need}
    cap = L.bench_cap(univ, mk)
    eq = L.bench_eq(univ, mk, tax_by_year=TAX_BY_YEAR)
    sp = bench_sp500_krw(conn, p, mk.me) if conn is not None else None
    rf = None
    if conn is not None:
        try:
            _, levels = macro_frames(conn, p.dates)
            rf = (levels[RF_SERIES] / 1200.0).reindex(p.dates).ffill() if levels is not None and RF_SERIES in levels else None
            if rf is not None:
                rf = rf.reindex(mk.me).shift(1)
        except Exception as ex:  # noqa: BLE001
            log(f"한국 금리 못 읽음({type(ex).__name__}) → 현금 수익 0으로 둔다")
        conn.commit()
    crisis = crisis_window(cap.reindex(months_a))
    log(f"위기 구간(기준선 최대 낙폭): {crisis[0].date()} ~ {crisis[1].date()}" if crisis else "위기 구간 없음")

    # 최소 검출 효과 — 수익 평균보다 먼저 찍는다
    excl = lambda **kw: L.exclusion(sc["lowvol"], mk, drop=DROP, back=BACK, weight="eq", tax_by_year=TAX_BY_YEAR, **kw)["net"]  # noqa: E731
    e2_net = excl()
    mde = {"K5_E2 − KB_EQ": min_effect((e2_net - eq).reindex(months_a).dropna(), len(months_a))}
    mde["K5_E2 − KB_CAP"] = min_effect((e2_net - cap).reindex(months_a).dropna(), len(months_a))
    log("최소 검출 효과(문턱은 바꾸지 않는다): " + " · ".join(
        f"{k} {v['mde'] * 100:.2f}%p/월(달 {v['months']})" for k, v in mde.items() if v.get("mde") is not None))

    rows, frames, ms = [], {}, {}

    def add(key: str, net: pd.Series, base: pd.Series, months: list, **kw) -> dict:
        m = measure(net, base, months, cap=cap, crisis=crisis)
        ms[key] = m
        rows.append({"id": key, "name": NAMES[key], **{k: v for k, v in m.items() if not k.startswith("_")}, **kw})
        frames[key] = pd.DataFrame({"net": m["_net"], "base": m["_base"], "cap": cap.reindex(m["_net"].index),
                                    **({"sp500_krw": sp.reindex(m["_net"].index)} if sp is not None else {})})
        log(f"{key}: 연 {(m['cagr'] or 0) * 100:+.1f}% (기준 {(m['base_cagr'] or 0) * 100:+.1f}%) · 월 초과 {(m['excess'] or 0) * 100:+.2f}%p "
            f"t {m['t'] if m['t'] is not None else float('nan'):.1f} · 최악 {(m['mdd'] or 0) * 100:.0f}%/{(m['base_mdd'] or 0) * 100:.0f}% "
            f"· 위기 빼면 {(m.get('excess_no_crisis') or 0) * 100:+.2f}%p ({time.time() - t0:.0f}초)")
        return m

    # ① 거르기 계열 (구간 A)
    m_e2 = add("K5_E2", e2_net, eq, months_a)
    m_e2["stress"] = {"슬리피지 0.30%": float((excl(slip=0.0030) - eq).reindex(months_a).dropna().mean()),
                      "사라짐 −100%": float((L.exclusion(sc["lowvol"], mks[1.0], drop=DROP, back=BACK, weight="eq",
                                                      tax_by_year=TAX_BY_YEAR)["net"] - L.bench_eq(univ, mks[1.0], tax_by_year=TAX_BY_YEAR))
                                           .reindex(months_a).dropna().mean())}
    log(f"K5_E2 스트레스: {m_e2['stress']}")

    # ② 거르기: 되돌리지 않는 금액 장부 · 시총 가중 · 시총가중+현금 (구간 A)
    from .experiments3 import month_arrays
    arr = month_arrays(sc["lowvol"], mk, corp, months_a)
    idx = [m["t"] for m in arr]
    book = lambda **kw: pd.Series(L.drift_book(arr, rebalance="never", drop=DROP, back=BACK, tax_by_year=TAX_BY_YEAR, sweep_cash=True, **kw)["net"], index=idx)  # noqa: E731
    e2bh, allbh = book(screen=True), book(screen=False)
    m_bh = add("K5_E2BH", e2bh, allbh, months_a)
    m_bh.update(alpha_on(m_bh["_net"], m_bh["_base"]))
    rows[-1].update({k: m_bh[k] for k in ("alpha", "alpha_t", "beta")})   # 알파·민감도를 결과 파일에도 싣는다(판정 #170 — 줄을 먼저 만들어 빠져 있었다)
    log(f"K5_E2BH 알파: {m_bh['alpha'] if m_bh['alpha'] is not None else float('nan'):+.4f} (t {m_bh['alpha_t'] if m_bh['alpha_t'] is not None else float('nan'):.1f})")
    add("K5_E2CAP", e2bh, cap, months_a)
    add("K5_E2MIX", e2bh, cash_mix(cap, rf), months_a)

    # ③ 거르기: 업종별 고르게 100종목·1주 단위, 씨앗 0~199의 같은 씨앗끼리 차이 (구간 A)
    p4 = None
    if seeds:
        a = time.time()
        diffs, plus = [], 0
        for sd in range(seeds):
            r_s = L.lots_book(arr, n=100, capital=CAPITAL, seed=sd, screen=True, stratify=True, drop=DROP, back=BACK, tax_by_year=TAX_BY_YEAR)
            r_p = L.lots_book(arr, n=100, capital=CAPITAL, seed=sd, screen=False, stratify=True, drop=DROP, back=BACK, tax_by_year=TAX_BY_YEAR)
            d = pd.Series(r_s["net"] - r_p["net"], index=idx).reindex(months_a).dropna()
            diffs.append(float(d.mean()))
            plus += int(d.mean() > 0)
        arr_d = np.array(diffs)
        p4 = {"excess_med": float(np.median(arr_d)), "excess_q10": float(np.quantile(arr_d, 0.1)), "plus_share": plus / seeds, "seeds": seeds}
        rows.append({"id": "K5_P4", "name": NAMES["K5_P4"], **p4})
        log(f"K5_P4: 같은 씨앗 차이 중앙값 {p4['excess_med'] * 100:+.2f}%p · 플러스 씨앗 {p4['plus_share']:.0%} ({time.time() - a:.0f}초)")

    # ④ 대형 안에서만(소형주 의존 딱지용)
    large = None
    if months_a:
        big = {t: P.universe(p, t, **E1.LARGE) for t in ds.dates}
        lv_big = {t: sc["lowvol"][t].loc[sc["lowvol"][t].index.intersection(big[t])] for t in sc["lowvol"] if t in big}
        if any(len(v) >= 50 for v in lv_big.values()):
            large = measure(L.exclusion(lv_big, mk, drop=DROP, back=BACK, weight="eq", tax_by_year=TAX_BY_YEAR)["net"],
                            L.bench_eq(big, mk, tax_by_year=TAX_BY_YEAR), months_a)
            log(f"대형(1~200위) 안 거르기: 월 {(large['excess'] or 0) * 100:+.2f}%p")

    # ⑤ 재무 계열 (구간 B)
    m_c1 = r6 = r4 = None
    if len(months_b) >= 36:
        run = E2.runner({"id": "K5_C1", "kind": "half", "parts": ("earn", "value")}, sc, mks, {})
        c1_net = run()["net"]
        m_c1 = add("K5_C1", c1_net, allbh, months_b)
        m_c1["stress"] = {
            "비용 2배": float((run(cost_mult=2.0)["net"] - allbh).reindex(months_b).dropna().mean()),
            "신호 한 달 늦춤": float((run(lag=1)["net"] - allbh).reindex(months_b).dropna().mean()),
            "사라짐 −100%": float((run(gone=1.0)["net"] - allbh).reindex(months_b).dropna().mean()),
        }
        log(f"K5_C1 스트레스: {m_c1['stress']}")
        r6 = add("K5_R6", L.basket(sc["earn"], mk, top=TOP, keep=KEEP, tax_by_year=TAX_BY_YEAR)["net"], allbh, months_b)
        r4 = add("K5_R4", L.basket(sc["value"], mk, top=TOP, keep=KEEP, tax_by_year=TAX_BY_YEAR)["net"], allbh, months_b)
        mde["K5_C1 − KB_BH"] = min_effect(m_c1["_ex"], len(months_b))
    else:
        log(f"구간 B가 {len(months_b)}달뿐 — 재무 계열은 판정 불가(설계 #159)")

    # ⑥ 판정·결론
    c1_j = judge_c1(m_c1) if m_c1 else {"code": "판정 불가", "why": f"구간 B {len(months_b)}달"}
    seal = None
    if m_c1 and c1_j["code"] == "재현":
        seal = seal_ready(m_c1, {"stress": m_c1.get("stress", {}), "r6": (r6 or {}).get("excess", -1), "r4": (r4 or {}).get("excess", -1), "g4": True})
    e2_j = judge_e2(dict(m_e2, stress=m_e2.get("stress")), m_bh, p4,
                    mix_ok=bool((ms.get("K5_E2MIX") or {}).get("excess", -1) > 0), cap_ok=bool((ms.get("K5_E2CAP") or {}).get("excess", -1) > 0))
    labels = labels_of(m_e2, large)

    # ⑦ 목표(S&P 원화 세후)와의 거리 — 판정과 따로
    target = {}
    if sp is not None:
        sp_only = E2.mix_sp(pd.Series(0.0, index=sp.index), sp, w=1.0)
        target["KB_SP 세후 연수익"] = f"{(sp_only['after_tax_cagr'] or 0) * 100:+.1f}% (최악 {(sp_only['mdd'] or 0) * 100:.0f}%)"
        for key in ("K5_C1", "K5_E2"):
            if key in ms:
                mm = E2.mix_sp(ms[key]["_net"], sp.reindex(ms[key]["_net"].index), w=0.0)
                reach = (mm["after_tax_cagr"] or -9) >= (sp_only["after_tax_cagr"] or 9) and (mm["mdd"] or -9) - (sp_only["mdd"] or 0) >= -0.05
                target[key] = f"{(mm['after_tax_cagr'] or 0) * 100:+.1f}% (최악 {(mm['mdd'] or 0) * 100:.0f}%) → " + ("목표 도달" if reach else "목표 미달 — 한국 몫 안의 기능")
        if m_c1 is not None:
            mix = E2.mix_sp(m_c1["_net"], sp.reindex(m_c1["_net"].index), w=0.75)
            rows.append({"id": "K5_M1", "name": NAMES["K5_M1"], "after_tax_cagr": mix["after_tax_cagr"], "mdd": mix["mdd"], "report_only": True})
            log(f"K5_M1(보고 전용): S&P 75% + K5_C1 25% 세후 연 {(mix['after_tax_cagr'] or 0) * 100:+.1f}% 최악 {(mix['mdd'] or 0) * 100:.0f}%")

    con = conclusions(c1_j, seal, e2_j, target, labels)
    for line in con:
        log(line)

    # ⑧ DSR·체결 진단·기록
    n_trials = N_TRIALS
    if conn is not None:
        n_trials = max(N_TRIALS, E2._db_trials(conn))
    for r in rows:
        key = r["id"]
        if key in ms:
            r["dsr"] = L.dsr_monthly(ms[key]["_ex"], n_trials, TRIAL_VAR)
            r["dsr_conservative"] = L.dsr_monthly(ms[key]["_ex"], CONSERVATIVE_TRIALS, TRIAL_VAR)
    fills = {"30종목": fill_ratio(mk, months_a, univ, 30), "100종목": fill_ratio(mk, months_a, univ, 100)}
    extra = {"관문": gates, "구간 A 달": len(months_a), "구간 B": {k: v for k, v in secb.items() if not k.startswith("_")},
             "최소 검출 효과": {k: v for k, v in mde.items()}, "위기 구간": [str(crisis[0].date()), str(crisis[1].date())] if crisis else None,
             "체결 진단(주문금액 ÷ 20일 평균 거래대금)": fills, "누적 시도": n_trials, "보수적 시도": CONSERVATIVE_TRIALS,
             "대형 안 거르기 월 초과": (large or {}).get("excess"), "소요": f"{time.time() - t0:.0f}초"}

    if conn is not None:
        from quant.forecast.run import _plain
        from quant.lab.registry import DbRegistry, Experiment
        conn = fresh_conn(conn)
        reg = DbRegistry(conn)
        for r in rows:
            reg.add(Experiment(r["id"], r["name"], {"plan": PLAN_ISSUE, "track": "kr", "round": 5}, period, str(p.dates[-1].date()), sha,
                               _plain({k: v for k, v in r.items() if not k.startswith("_")} | {"conclusion": c1_j["code"]}), False))
        conn.commit()
        conn.close()
    for m in ms.values():
        for k in [k for k in m if k.startswith("_")]:
            m.pop(k)
    md = table(rows, c1_j, seal, e2_j, target, labels, con, extra)
    return {"md": md, "json": {"meta": {"plan_issue": PLAN_ISSUE, "track": "kr", "round": 5, "period": period, "code_version": sha,
                                        "data_cut": str(cut.date()), "note": NOTE},
                               "rows": rows, "c1": c1_j, "seal": seal, "e2": e2_j, "target": target, "labels": labels,
                               "conclusions": con, "extra": extra}, "frames": frames}


def _p(v, d=2, unit="%") -> str:
    return "-" if v is None else f"{v * 100:+.{d}f}{unit}"


def table(rows: list[dict], c1: dict, seal: dict | None, e2: dict, target: dict, labels: list[str], con: list[str], extra: dict) -> str:
    md = [f"# 한국 종목 순위 5차 — 2010~2019 밖 표본 1회 측정 (설계 #{PLAN_ISSUE})", "",
          f"구간 A {extra['구간 A 달']}달 · 구간 B {extra['구간 B']['months']}달(시작 {extra['구간 B']['start']}) · 누적 시도 {extra['누적 시도']}"
          f"(보수적 {extra['보수적 시도']}) · {NOTE}", "",
          "## 0. 관문", "", "| 관문 | 결과 |", "|---|---|"]
    for k, v in extra["관문"].items():
        md.append(f"| {k} | {'통과' if v.get('pass') else '미달'} — {', '.join(f'{a}: {b}' for a, b in v.items() if a != 'pass')} |")
    md += ["", "## 1. 이 자료로 잡아낼 수 있는 최소 효과 (수익보다 먼저)", "", "| 비교 | 달 | 달 차이 표준편차 | 최소 효과(월) |", "|---|---|---|---|"]
    for k, v in extra["최소 검출 효과"].items():
        md.append(f"| {k} | {v.get('months')} | {_p(v.get('sd'), 2)} | {_p(v.get('mde'), 2)} |")
    md += ["", "통과하지 못한 비교 중 '본 크기 < 최소 효과'인 것은 **효과 없음의 증거가 아니다**(잡아낼 힘이 모자란 것).", "",
           "## 2. 한국 평균 대비", "",
           "| 실험 | 달 | 연수익 | 기준 | 월 초과 (t) | 이긴 달 | 최악(실험/기준) | 위기 빼면 | 앞/뒤 절반 | 시총가중 대비 | DSR |", "|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        if r.get("report_only") or "excess" not in r:
            continue
        md.append(f"| {r['id']} {r['name']} | {r.get('months')} | {_p(r.get('cagr'), 1)} | {_p(r.get('base_cagr'), 1)} | "
                  f"{_p(r.get('excess'))} ({r.get('t'):.1f}) | {(r.get('win') or 0) * 100:.0f}% | "
                  f"{_p(r.get('mdd'), 0)}/{_p(r.get('base_mdd'), 0)} | {_p(r.get('excess_no_crisis'))} | "
                  f"{_p(r.get('half1'))}/{_p(r.get('half2'))} | {_p(r.get('vs_cap'))} | {r.get('dsr', 0):.2f} |"
                  if r.get("t") is not None else f"| {r['id']} {r['name']} | {r.get('months')} | - | - | - | - | - | - | - | - | - |")
    p4 = next((r for r in rows if r["id"] == "K5_P4"), None)
    if p4:
        md += ["", f"K5_P4(업종별 고르게 100종목·1주 단위, 씨앗 {p4.get('seeds')}개): 같은 씨앗 차이 중앙값 {_p(p4.get('excess_med'))} · "
               f"10% 분위 {_p(p4.get('excess_q10'))} · 플러스 씨앗 {(p4.get('plus_share') or 0):.0%}"]
    md += ["", "## 3. 목표(S&P 500 원화 세후)와의 거리 — 판정과 따로", ""]
    md += [f"- {k}: {v}" for k, v in target.items()] or ["- S&P 자료를 읽지 못해 비교하지 못했다"]
    md += ["", "2010~2019는 한국 시장이 S&P 원화에 크게 밀린 구간이다. '목표 미달'이 기본값이라고 보고 읽는다.", "",
           "## 4. 체결 진단", "", "| 종목 수 | 한 종목 주문금액 | 주문÷20일 평균 거래대금(중앙값) | 95% 분위 | 최악 |", "|---|---|---|---|---|"]
    for k, v in (extra.get("체결 진단(주문금액 ÷ 20일 평균 거래대금)") or {}).items():
        if v:
            md.append(f"| {k} | {v['주문금액']:,.0f}원 | {v['중앙값'] * 100:.2f}% | {v['95% 분위'] * 100:.2f}% | {v['최악 달의 최악 종목'] * 100:.1f}% |")
    md += ["", "## 5. 판정", "", f"- 재무 계열(K5_C1): **{c1['code']}** — {c1['why']}"]
    if seal:
        md.append(f"- 봉인 자격: {'충족' if seal['pass'] else '미달 — ' + ', '.join(seal['fails'])}")
    md.append(f"- 거르기: 틀 안 재현 {'O' if e2['inside'] else 'X'} · 남는 몫 {'O' if e2['rest'] else 'X'} · 모양 {'O' if e2['shape'] else 'X'}"
              f" · 봉인 자격 {'O' if e2['seal'] else 'X'}")
    md += ["", "## 6. 사전 등록한 결론", ""] + [f"- {c}" for c in con]
    if labels:
        md += ["", f"딱지: {' · '.join(labels)}"]
    md += ["", f"실행 소요 {extra['소요']}. 이 구간은 한 번만 쓴다 — 조절값·기준을 바꿔 다시 돌리지 않는다."]
    return "\n".join(md) + "\n"
