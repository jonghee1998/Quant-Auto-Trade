"""새 기준 트랙 1차(Fable 설계 #626) 룰 테스트 4개의 점수(TK_RULE_1~4). 시도 0, 주문 없음.

score(d, data, knobs, model) → {자산: 점수}(SPX 포함). 결정 날 d까지 알 수 있던 값만(특성은 feats.Panel). 특성이 없는 그릇은 NaN.
- RULE_1: w_val × v순위 + (1 − w_val)/2 × (m순위 + r순위) — 순위는 그날 SPX 포함 백분위(round21 V1_VMT와 같은 방식).
- RULE_2: (m > 0) + (r > 0), SPX 1 → 둘 다 좋을 때만 SPX 위.
- RULE_3: RULE_1(w_val 1/3) + SPX가 filter_m개 달말 평균 아래면 모든 그릇 점수를 SPX 아래로.
- RULE_4: 업종 10개(+ 한국 확인 때 K) (m순위 + r순위)/2.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from quant.lab.track import feats as FE
from quant.lab.track import kr as KR

SPX = FE.SPX
W_VAL_FIXED = 1.0 / 3.0            # RULE_3은 RULE_1의 w_val을 1/3로 고정
BELOW = 2.0                      # 필터가 켜지면 그릇 점수에서 빼는 값(순위 점수는 0~1이라 SPX 아래로 간다)


def _knob(knobs, name, kind=float):
    v = knobs[name]
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise ValueError(f"조절값 {name}가 숫자가 아님: {v!r}")
    return kind(v)


def _out(s: pd.Series) -> dict:
    return {str(a): float(v) for a, v in s.items()}


def _vmt(p, d, w_val: float) -> pd.Series:
    f = p.at(d)
    rk = {k: f[k].rank(pct=True) for k in ("v", "m", "r")}              # 값이 없는 그릇은 NaN(순위에서 빠짐)
    return w_val * rk["v"] + (1.0 - w_val) / 2.0 * (rk["m"] + rk["r"])


def rule1(d, data, knobs, model) -> dict:
    p = FE.panel_for(data, FE.B6_COLS, _knob(knobs, "mom_m", int), _knob(knobs, "trend_m", int))
    return _out(_vmt(p, d, _knob(knobs, "w_val")))


def spx_below_avg(p, d, filter_m: int):
    """SPX 결정 날 수준이 최근 filter_m개 달말 평균 아래인가. 모르면(달말이 모자람·값 없음) None."""
    me = getattr(p, "_spx_me", None)
    if me is None:
        me = p._spx_me = p.lv[SPX][FE.month_end_mask(p.days)]            # 달말 로그 수준(결정 날은 d까지)
    i = p.pos(d)
    if i < 0:
        return None
    hist = me[me.index <= p.days[i]].iloc[-filter_m:]
    cur = p.lv[SPX].iloc[i]
    if len(hist) < filter_m or not np.isfinite(cur) or not np.isfinite(hist.to_numpy(float)).all():
        return None
    return bool(np.exp(cur) < np.exp(hist.to_numpy(float)).mean())


def rule3(d, data, knobs, model) -> dict:
    p = FE.panel_for(data, FE.B6_COLS, _knob(knobs, "mom_m", int), _knob(knobs, "trend_m", int))
    s = _vmt(p, d, W_VAL_FIXED)
    below = spx_below_avg(p, d, _knob(knobs, "filter_m", int))
    if below is None:                                                     # 필터를 모르면 고르지 않는다
        s = s.where(s.index == SPX)
    elif below:
        s = s.where(s.index == SPX, s - BELOW)
    return _out(s)


def rule2(d, data, knobs, model) -> dict:
    p = FE.panel_for(data, [FE.QUAL_COL, FE.LVOL_COL], _knob(knobs, "mom_m", int), _knob(knobs, "trend_m", int))
    f = p.at(d)
    good = (f["m"] > 0).astype(float) + (f["r"] > 0).astype(float)
    s = good.where(f[["m", "r"]].notna().all(axis=1))
    s[SPX] = 1.0
    return _out(s)


def rule4_cols(data) -> list[str]:
    cols = list(FE.RULE4_ETF)
    rets = data.get("rets")
    if rets is not None and KR.K_COL in rets.columns:                     # 한국 확인 때만 코스피200(K)이 11번째 후보
        cols.append(KR.K_COL)
    return cols


def rule4(d, data, knobs, model) -> dict:
    p = FE.panel_for(data, rule4_cols(data), _knob(knobs, "mom_m", int), _knob(knobs, "trend_m", int))
    f = p.at(d)
    return _out((f["m"].rank(pct=True) + f["r"].rank(pct=True)) / 2.0)


# ---------------------------------------------------------------- 통합 바구니 판(Fable 설계 #701): RULE_5~9
# 점수 자료(data): krw(원화 일 수익표, SPX=원화 S&P) · etf·stock(kr.py 읽기 결과) · mix_cols(모든 후보 열) · x_etf(RULE_9의 BE/ME, ETF 이름 열·6개월 늦춤).
# 공개 산출물에는 건수·날짜만 — 종목 코드·이름은 메모리 안에서만 쓴다.

US_SECTORS = ("XLP", "XLI", "XLE", "XLB", "XLK", "XLC", "XLU", "XLY", "XLV", "XLF")   # RULE_5~8의 미국 업종 ETF 10개
B6_ETF5 = ("QQQ", "XLE", "XLF", "XLI", "SCHD")                                         # RULE_9의 B6 ETF 5개
K = KR.K_COL
MIX_KNOBS = {"mom_m": 11, "trend_m": 10}
MIX_W_VAL = 1.0 / 3.0


def _elig(data, d) -> dict:
    """결정일 d의 {'etf': [...], 'stock': [...]}. data['elig']에 미리 만든 표가 있으면 그것, 없으면 계산해 data['_ec']에 담는다(같은 결정일은 한 번만)."""
    d = pd.Timestamp(d)
    tbl = data.get("elig")
    if isinstance(tbl, dict) and d in tbl:
        return tbl[d]
    cache = data.setdefault("_ec", {}) if isinstance(data, dict) else {}
    if d not in cache:
        etf, stock = data.get("etf"), data.get("stock")
        cache[d] = {"etf": FE.etf_eligible(etf, d) if etf else [], "stock": FE.stock_candidates(stock, d, 200) if stock else []}
    return cache[d]


def _mix_panel(data, knobs, with_x=False):
    d = {"rets": data["krw"]}
    if with_x:
        d["x"] = data.get("x_etf")
    cols = list(data.get("mix_cols") or [c for c in data["krw"].columns if c != SPX])
    return FE.panel_for(d, cols, _knob(knobs, "mom_m", int), _knob(knobs, "trend_m", int))


def _mr(p, d, cols) -> pd.DataFrame:
    f = p.at(d)
    return f.reindex(cols)[["m", "r"]]


def _rank_avg(f: pd.DataFrame) -> pd.Series:
    """(m순위 + r순위)/2 — 둘 중 하나라도 모르면 NaN."""
    return (f["m"].rank(pct=True) + f["r"].rank(pct=True)) / 2.0


def etf_part(d, data, knobs, with_kr=True) -> pd.Series:
    """ETF 묶음 점수(SPX 포함, RULE_4와 같은 순위 평균). with_kr=False면 한국 뺀 판(미국 업종 10 + SPX)."""
    p = _mix_panel(data, knobs)
    cols = list(US_SECTORS)
    if with_kr:
        cols += [K, *_elig(data, d)["etf"]]
    cols = [c for c in dict.fromkeys(cols) if c in p.cols]
    f = pd.concat([_mr(p, d, cols), pd.DataFrame({"m": [0.0], "r": [0.0]}, index=[SPX])])        # SPX는 m=r=0(자기 자신 대비)
    return _rank_avg(f)


def rule5(d, data, knobs, model) -> dict:
    return _out(etf_part(d, data, knobs))


def rule5_nokr(d, data, knobs, model) -> dict:
    """RULE_4형: 한국 뺀 판(미국 업종 10 + SPX)."""
    return _out(etf_part(d, data, knobs, with_kr=False))


def stock_part(d, data, knobs, spx_score) -> pd.Series:
    """한국 주식 상위 200 점수: 주식끼리 (m순위 + r순위)/2, SPX 점수보다 높은 것만(나머지는 후보에서 뺌)."""
    codes = [c for c in _elig(data, d)["stock"]]
    p = _mix_panel(data, knobs)
    codes = [c for c in codes if c in p.cols]
    if not codes or not np.isfinite(spx_score):
        return pd.Series(dtype=float)
    s = _rank_avg(_mr(p, d, codes))
    return s[np.isfinite(s) & (s > spx_score)]


def market_open(etf_scores: pd.Series) -> bool:
    """시장 관문: 코스피200 점수가 SPX보다 높을 때만(같거나 모르면 닫힘)."""
    k, s = etf_scores.get(K, np.nan), etf_scores.get(SPX, np.nan)
    return bool(np.isfinite(k) and np.isfinite(s) and k > s)


def rule6(d, data, knobs, model) -> dict:
    e = etf_part(d, data, knobs)
    st = stock_part(d, data, knobs, float(e.get(SPX, np.nan)))
    return {**_out(e), **_out(st)}


def rule7(d, data, knobs, model) -> dict:
    e = etf_part(d, data, knobs)
    if not market_open(e):
        return _out(e)                                                     # 관문 닫힘: 한국 주식 후보 0
    st = stock_part(d, data, knobs, float(e.get(SPX, np.nan)))
    return {**_out(e), **_out(st)}


rule8 = rule6              # RULE_8은 점수가 RULE_6과 같고 주식 묶음 손절만 끈다(장부 쪽 stock_stop=False)


# ---- 후보 목록(기준용): 결정일 자격표의 후보 전체 — 전략 점수로 걸러지기 전. 무작위 점수 맞수·후보 고루 들기가 같은 후보를 쓴다.
# 반환 = 그날 점수를 낼 수 있는(m·r 유한) 후보 이름 목록(SPX 포함). 결정일 d까지의 값만.

def etf_pool(d, data, knobs) -> list:
    return [k for k, v in _out(etf_part(d, data, knobs)).items() if k == SPX or np.isfinite(v)]


def stock_pool(d, data, knobs) -> list:
    """결정일 자격 주식(상위 200) 가운데 m·r이 있는 것 — SPX 점수보다 높은지는 보지 않는다."""
    p = _mix_panel(data, knobs)
    codes = [c for c in _elig(data, d)["stock"] if c in p.cols]
    if not codes:
        return []
    f = _mr(p, d, codes)
    return [str(c) for c in f.index[np.isfinite(f["m"].to_numpy(float)) & np.isfinite(f["r"].to_numpy(float))]]


def pool_rule5(d, data, knobs) -> list:
    return etf_pool(d, data, knobs)


def pool_rule6(d, data, knobs) -> list:
    return [*etf_pool(d, data, knobs), *stock_pool(d, data, knobs)]


def pool_rule7(d, data, knobs) -> list:
    """시장 관문: 그 결정일 코스피200 점수가 SPX보다 높을 때만 한국 주식이 후보."""
    e = etf_part(d, data, knobs)
    return [*etf_pool(d, data, knobs), *(stock_pool(d, data, knobs) if market_open(e) else [])]


def v_rank(f: pd.DataFrame) -> pd.Series:
    """v 순위: v가 있는 것끼리 백분위, 코스피200(v 없음)은 가운데 0.5. 그 밖의 v 없음은 NaN(모르면 고르지 않음)."""
    rk = f["v"].rank(pct=True)
    if K in rk.index and not np.isfinite(f["v"].get(K, np.nan)):
        rk[K] = 0.5
    return rk


def b6_part(d, data, knobs, with_kr=True) -> pd.Series:
    p = _mix_panel(data, knobs, with_x=True)
    cols = list(B6_ETF5) + ([K] if with_kr else [])
    cols = [c for c in cols if c in p.cols]
    f = p.at(d).reindex(cols + [SPX])[["v", "m", "r"]]                    # SPX 줄은 Panel이 v=m=r=0으로 채움
    w = _knob(knobs, "w_val") if "w_val" in knobs else MIX_W_VAL
    return w * v_rank(f) + (1.0 - w) / 2.0 * (f["m"].rank(pct=True) + f["r"].rank(pct=True))


def rule9(d, data, knobs, model) -> dict:
    return _out(b6_part(d, data, knobs))


def pool_rule9(d, data, knobs) -> list:
    """RULE_9 후보: 점수를 낼 수 있는(v·m·r) B6 ETF와 코스피200(v 없음 → 가운데 순위)."""
    return [k for k, v in _out(b6_part(d, data, knobs)).items() if k == SPX or np.isfinite(v)]


def rule9_nokr(d, data, knobs, model) -> dict:
    """RULE_1형: 한국 뺀 판(B6 ETF 5개 + SPX)."""
    return _out(b6_part(d, data, knobs, with_kr=False))


def mix_kind(cols_kind: dict):
    """열 이름 → 종류 함수. 알려진 열만(그 밖은 None)."""
    return cols_kind.get


def rule4_kind(c):
    """업종 열은 그릇, 한국 K는 국내 주식형 ETF. 그 밖(SPY 같은 ETF 가격 열)은 후보가 아님."""
    if c == KR.K_COL:
        return "kr_etf"
    return "bowl" if "/" in str(c) else None
