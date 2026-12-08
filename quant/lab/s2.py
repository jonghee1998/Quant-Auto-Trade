"""설계 S2 국내 자격 그릇 수(수익 없음) — 19차 `round19.s2_bowls`를 그릇 목록·분류 함수를 주입받게 일반화했다.

쓰는 값은 상장일·거래대금·종가÷NAV 괴리뿐이다(수익 계산 없음). 결과에는 그릇별 건수만 담고 ETF 코드·이름은 넣지 않는다.
DB·R2·네트워크·환경변수를 읽지 않는다. 표(kr)는 호출하는 쪽이 준다.
"""
from __future__ import annotations

import re
from typing import Callable

import pandas as pd

from quant.lab import s0 as S0

WINDOW = 60                 # round17.S2_WIN
MIN_VALUE = 5e7             # round17.S2_VALUE
GAP_MEAN = 0.003            # round18.S2P_MEAN
GAP_ADD = 0.0025            # round18.S2P_ADD
REF_NAME_RE = r"미국S&P500(TR)?(\(합성\))?$"
REF_EXCLUDE = ("(H)", "커버드", "레버리지", "인버스", "액티브", "TOP", "동일가중", "2X", "3X")  # round17.S2_EXCLUDE
KEYS = ("후보", "상장1년", "거래대금", "S2′", "자격")


def _norm(s) -> str:
    return re.sub(r"\s+", "", str(s or "")).upper()    # round17._norm과 같다(테스트로 확인)


def _fail(why: str) -> dict:
    return {"pass": False, "why": why, "ok": [], "vessels": {}, "ir_cap": None}


def count(kr, classify: Callable, vessels, last, *, window: int = WINDOW, min_value: float = MIN_VALUE,
          gap_mean: float = GAP_MEAN, gap_add: float = GAP_ADD, min_vessels: int = S0.MIN_VESSELS,
          ref_name_re: str = REF_NAME_RE, ref_exclude=REF_EXCLUDE) -> dict:
    if kr is None or not len(kr):
        return _fail("자료 없음")
    last = pd.Timestamp(last)
    df = kr.assign(date=pd.to_datetime(kr["date"]))
    df = df[df["date"] <= last]
    first_seen = df.groupby("code")["date"].min()
    if (df["code"] == "069500").any():
        from quant.forecast import round10 as R10     # 늦은 import(순환 방지)
        cal = R10.etf_trading_days(df)
    else:
        cal = pd.DatetimeIndex(sorted(df["date"].unique()))
    days = pd.DatetimeIndex(sorted(set(cal)))[-window:]
    rec = df[df["date"].isin(days)].copy()
    rec["gap"] = pd.to_numeric(rec["close"], errors="coerce") / pd.to_numeric(rec["nav"], errors="coerce") - 1
    stat = rec.groupby("code").agg(mean=("gap", "mean"), med=("gap", lambda s: s.abs().median()),
                                   value=("value", lambda s: pd.to_numeric(s, errors="coerce").median()))
    lastrow = rec.drop_duplicates("code", keep="last").set_index("code")
    if not len(lastrow):
        return _fail("국내 S&P500 ETF 없음")
    nm = lastrow["name"].map(_norm)
    sp = [c for c, n in nm.items() if re.search(ref_name_re, n) and not any(x in n for x in ref_exclude)]
    na = pd.to_numeric(lastrow.loc[sp, "net_assets"], errors="coerce").dropna() if sp else pd.Series(dtype=float)
    if na.empty:
        return _fail("국내 S&P500 ETF 없음")
    base = float(stat.loc[na.idxmax(), "med"])
    idx_name = lastrow["index_name"] if "index_name" in lastrow.columns else pd.Series("", index=lastrow.index)
    per = {b: {k: 0 for k in KEYS} for b in vessels}
    cutoff = last - pd.DateOffset(years=1)
    for c in lastrow.index:
        b = classify(lastrow.at[c, "name"], idx_name.get(c, ""))
        if b is None or b not in per:
            continue
        s = stat.loc[c]
        old = bool(first_seen.get(c, last) <= cutoff)
        val = bool(s["value"] == s["value"] and s["value"] >= min_value)
        gap = bool(s["mean"] == s["mean"] and abs(s["mean"]) <= gap_mean and s["med"] <= base + gap_add)
        p = per[b]
        p["후보"] += 1
        p["상장1년"] += old
        p["거래대금"] += val
        p["S2′"] += gap
        p["자격"] += old and val and gap
    ok = [b for b in vessels if per[b]["자격"] > 0]
    return {"pass": len(ok) >= min_vessels, "ok": ok, "vessels": per, "ir_cap": S0.ir_cap(len(ok)) if ok else None,
            "sp500_median_base": round(base, 5),
            "days": [str(days[0].date()), str(days[-1].date())] if len(days) else None}
