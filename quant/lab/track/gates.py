"""관문 모드 ids=TK_GATES(규칙 8 K): 시도 0, 장부 기록·잠금 없음. 결과는 md·json과 R2 lab/track/gates.json.

테스트마다: 자료 파일·SHA(못 읽음 없음), 2025-07 뒤 0줄, 특성 첫 날·탐색 구간 수, ETF 첫 날, 한국 이음새(한국 확인 가능 여부),
흔들기 검사(결정 날 t 뒤 자료를 바꿔도 t까지 점수가 같고, 하루 당긴 자료에서는 달라야 함), 시간 관문(판 하나·테스트 하나 시간 어림, 150분 넘는 판은 실행 불가).
추세선 돌파(TK_RULE_10·11)의 관문은 bogates.py에 있다. 180분 안에 다 못 재면 partial로 남기고 다음 실행이 이어서 잰다(run). 확인 단계의 자료 점검(빈 날·잘린 달력·한국 원본 구멍, 규칙 8 (24))은 oos_data로 미리 보고만 한다(pass에 넣지 않음).
하나라도 실패하면 pass False — 그 테스트의 탐색·확인(gated 스펙)은 돌지 않는다. 모르면(예외·자료 없음) 실패.
공개 산출물에는 건수·날짜·분·이름만(한국 자산 이름·키 없음)."""
from __future__ import annotations

import dataclasses as _dc
import hashlib
import json
import time

import numpy as np
import pandas as pd

from quant.lab.track import book as B
from quant.lab.track import cutcheck as CC
from quant.lab.track import rules as R
from quant.lab.track import run as TR
from quant.lab.track import schedule as SC
from quant.lab.track import spec as SP
from quant.lab.track import windows3 as W3

LIMIT_MIN = 150.0           # 판 하나가 이 분을 넘으면 '실행 불가'
TOTAL_LIMIT_MIN = 170.0     # 통합 바구니: 두 판 합계·자료 읽기·고루 들기·한국 뺀 판·무작위 맞수를 모두 더한 어림이 이 분을 넘으면 '실행 불가'(한 번뿐인 확인이 작업 제한 3시간에 끊기지 않게)
TOL = 1e-9
MAX_SHAKE_DATES = 3


def _call(spec, d, data, knobs, model):
    if B.accepts_held(spec.score, 5, varargs=False):
        return spec.score(d, data, knobs, model, [])
    return spec.score(d, data, knobs, model)


def same_scores(a: dict, b: dict) -> bool:
    """점수 사전 둘이 같은가(NaN은 NaN끼리 같음, 오차 TOL)."""
    if set(a) != set(b):
        return False
    for k, x in a.items():
        x, y = float(x), float(b[k])
        if np.isnan(x) != np.isnan(y):
            return False
        if not np.isnan(x) and abs(x - y) > TOL * max(1.0, abs(x)):
            return False
    return True


def _num_cols(x):
    return x.select_dtypes("number").columns


def perturb_after(data: dict, t) -> dict:
    """결정 날 t 뒤 줄(날짜 인덱스가 있는 모든 표)을 다른 값으로 바꾼다(t까지는 그대로)."""
    out = {}
    for k, x in data.items():
        if isinstance(x, (pd.DataFrame, pd.Series)) and isinstance(x.index, pd.DatetimeIndex):
            y = x.copy()
            m = y.index > t
            if isinstance(y, pd.Series):
                y.loc[m] = y.loc[m].fillna(0.0) * 2.0 + 0.01
            else:
                c = _num_cols(y)
                y.loc[m, c] = y.loc[m, c].fillna(0.0) * 2.0 + 0.01
            out[k] = y
        else:
            out[k] = x
    return out


def pull_one_day(data: dict) -> dict:
    """하루 당긴 자료: 모든 날짜 표를 한 줄 앞으로 당겨(shift(-1)) t의 점수가 t+1 자료를 보게 한다."""
    return {k: (x.shift(-1) if isinstance(x, (pd.DataFrame, pd.Series)) and isinstance(x.index, pd.DatetimeIndex) else x) for k, x in data.items()}


def _check_dates(spec, score_data, models):
    """검사할 결정 날: 쓸 수 있는 첫 해(모델 있는 첫 예측 해 또는 first_year−1)의 달 마지막 거래일 중 뒤에 줄이 남은 것, 최대 3개."""
    idx = score_data["rets"].index
    if models:
        years = sorted(models)
    else:
        years = [y for y in sorted(set(idx.year)) if y >= spec.first_year - 1]
    cand = []
    for y in years[:2]:
        yi = idx[idx.year == y]
        for m in sorted(set(yi.month)):
            d = yi[yi.month == m][-1]
            if d < idx[-1]:
                cand.append(d)
    if len(cand) > MAX_SHAKE_DATES:
        cand = [cand[int(round(i * (len(cand) - 1) / (MAX_SHAKE_DATES - 1)))] for i in range(MAX_SHAKE_DATES)]
    return cand


def shake_check(spec, score_data, cell=None, knobs=None) -> dict:
    """{'ok', 'dates', 'leaks'(t 뒤 자료를 바꾸자 점수가 달라진 날 수), 'sensitive'(하루 당기자 점수가 달라졌나)}. 예외·검사할 날 없음은 ok False."""
    cell = cell or SP.variants(spec)[0]
    knobs = knobs or {k: v[0] for k, v in spec.knobs.items()}
    models = TR._models(spec, score_data, cell[0], cell[1], knobs)
    dates = _check_dates(spec, score_data, models)
    if not dates:
        return {"ok": False, "dates": 0, "leaks": 0, "sensitive": False, "why": "검사할 날 없음"}
    leaks, moved = 0, False
    shifted = pull_one_day(score_data)
    for t in dates:
        m = None if models is None else models[int(t.year)].get()      # 모델은 학습 끝 날 앞 자료만 쓰므로 t 뒤를 바꿔도 같다
        base = _call(spec, t, score_data, knobs, m)
        if not same_scores(base, _call(spec, t, perturb_after(score_data, t), knobs, m)):
            leaks += 1
        if not same_scores(base, _call(spec, t, shifted, knobs, m)):
            moved = True
    return {"ok": leaks == 0 and moved, "dates": len(dates), "leaks": leaks, "sensitive": moved}


def time_check(spec, score_data, clock=time.monotonic, limit=LIMIT_MIN) -> dict:
    """시간 관문: 판마다 '한 해 학습 1회'를 재어(가장 긴 학습 창) 판 하나(= 기본 + 이웃 실행 × 학습 해 수)와 테스트 하나(판 합) 분을 어림.
    fit 없는 테스트(룰)는 0분. 판 하나가 limit(150분)을 넘으면 그 판이 '실행 불가'."""
    if spec.fit is None or spec.train is None:
        return {"ok": True, "cells": {}, "total_min": 0.0, "blocked": []}
    rets = score_data["rets"]
    fs = spec.feature_start(score_data) if spec.feature_start is not None else None
    knobs = {k: v[0] for k, v in spec.knobs.items()}
    runs = 1 + 2 * len(spec.knobs) + (1 if spec.drop_col else 0)      # 보고만 'HITEC 뺀 판'(기본 조절값)도 모델을 해마다 다시 학습한다
    cells, blocked = {}, []
    for rebal, train in SP.variants(spec):
        h = 1 if rebal == "M" else 3
        sl = SC.train_slices(rets.index, train, h, fs)
        years = {int(p.year) for _, _, p, _ in sl}
        used = {k for y in W3.start_years("disc", spec.first_year) if all(k in years for k in range(y - 1, y + R.WINDOW_YEARS)) for k in range(y - 1, y + R.WINDOW_YEARS)}
        if not sl or not used:
            cells[f"{rebal}_{train}"] = None
            blocked.append(f"{rebal}_{train}")
            continue
        tr_s, tr_e, _, _ = sl[-1]
        ctx = {"rebal": rebal, "h": h, "train": train, "feature_start": fs, "tr_s": tr_s, "tr_e": tr_e}
        t0 = clock()
        spec.fit({k: TR._cut_at(v, tr_e) for k, v in score_data.items()}, knobs, ctx)
        sec = max(0.0, clock() - t0)
        cells[f"{rebal}_{train}"] = round(sec * len(used) * runs / 60.0, 2)
        if cells[f"{rebal}_{train}"] > limit:
            blocked.append(f"{rebal}_{train}")
    total = round(sum(v for v in cells.values() if v is not None), 2)
    return {"ok": not blocked, "cells": cells, "total_min": total, "blocked": blocked}


# ---------------------------------------------------------------- 통합 바구니(#701, TK_RULE_5~9) 한국 자료 관문
# 공개 산출물에는 건수·비율·분만(한국 종목 이름·코드 없음). 종목 코드는 메모리 안에서만 쓴다.

_RAW_ATTRS = ("ret", "adj", "close", "value", "mcap", "traded", "listed", "high", "low")        # 한국 주식 panel의 날짜 표
FAR_PAST = pd.Timestamp("1990-01-01")


def _dated(x) -> bool:
    return isinstance(x, (pd.DataFrame, pd.Series)) and isinstance(x.index, pd.DatetimeIndex)


def _dtypes(y):
    return [y.dtype] if isinstance(y, pd.Series) else list(y.dtypes)


def _after(x, t):
    """결정일 t 뒤 줄만 뒤집는다(불리언은 반대로, 숫자는 부호를 바꿔 순위도 뒤집음, 글자는 '변경'). t까지는 그대로."""
    y = x.copy()
    m = y.index > t
    if not m.any():
        return y
    dts = _dtypes(y)
    if all(pd.api.types.is_bool_dtype(d) for d in dts):
        y.loc[m] = ~y.loc[m]
    elif all(pd.api.types.is_numeric_dtype(d) for d in dts):
        y.loc[m] = -(y.loc[m].fillna(0.0) * 2.0 + 0.01)
    else:
        y.loc[m] = "변경"
    return y


def _shift_back(x):
    """하루 당김: t 줄이 t+1 줄 값을 갖는다."""
    return x.shift(-1, fill_value=False) if all(pd.api.types.is_bool_dtype(d) for d in _dtypes(x)) else x.shift(-1)


def _tx_raw(raw, fn, first_fn=None):
    """한국 원자료(ETF·주식 사전, 주식 panel 포함)의 날짜 표마다 fn을 적용한 사본. first(코드별 처음 본 날)는 first_fn이 있을 때만 바꾼다."""
    import copy
    out = {}
    for grp, d in (raw or {}).items():
        if not d:
            out[grp] = d
            continue
        nd = {}
        for k, v in d.items():
            if k == "panel":
                q = copy.copy(v)
                for a in _RAW_ATTRS:
                    if _dated(getattr(v, a, None)):
                        setattr(q, a, fn(getattr(v, a)))
                nd[k] = q
            elif k == "first" and first_fn is not None and isinstance(v, pd.Series):
                nd[k] = first_fn(v)
            else:
                nd[k] = fn(v) if _dated(v) else v
        out[grp] = nd
    return out


def _alt_bundle(b, tab_fn, raw_fn=None):
    """자료 묶음의 날짜 표(원화 점수 표·장부 표·환율·배당·종가·6개월 늦춘 BE/ME)에 tab_fn을 적용한 새 묶음.
    raw_fn이 있으면 한국 원자료(시총·거래대금·상장일·이름·ETF 값)도 바꿔 후보 목록(자격)을 기억 없이 원자료에서 다시 만든다."""
    import dataclasses as dc
    keys = ("book", "fx", "div", "tab", "x", "closes")
    new = dc.replace(b, **tab_fn({k: getattr(b, k) for k in keys if getattr(b, k) is not None}))
    if raw_fn is not None:
        raw2 = raw_fn(b.raw)
        ee, es = b.elig_from(raw2)
        new = dc.replace(new, raw=raw2, elig_etf=ee, elig_stock=es)
    return new


def _pull_kr_cols(data, kr):
    """한국 열(코스피200·한국 ETF·한국 주식)만 하루 당긴 표 — 미국 열은 그대로."""
    out = {}
    for k, x in data.items():
        if isinstance(x, pd.DataFrame) and isinstance(x.index, pd.DatetimeIndex):
            y = x.copy()
            for c in [c for c in x.columns if c in kr]:
                y[c] = x[c].shift(-1)
            out[k] = y
        else:
            out[k] = x
    return out


def _snap(sc, t):
    """결정일 t의 점수 재료 전부: 후보 목록, 후보 점수, 점수 판정(decide), 원값 m·r. (사전, 후보 목록 묶음) — 자산 이름은 메모리 안에서만."""
    c = sc.cands(t)
    p = sc.parts(t)
    i = sc.p.pos(pd.Timestamp(t))
    flat = {"spx": p["spx"], "spx_stock": float("nan") if p["spx_stock"] is None else p["spx_stock"]}
    for sleeve in ("etf", "stock"):
        flat.update({f"{sleeve}:{a}": v for a, v in p[sleeve].items()})
    flat.update({f"d:{a}": v for a, v in sc.decide(t).items()})
    if i >= 0:
        for k in ("m", "r"):
            flat.update({f"{k}:{a}": v for a, v in sc._row(k, i).items()})
    return flat, (tuple(c["etf"]), tuple(c["stock"]))


def _mix_dates(bundle, sc, var) -> list:
    """검사할 결정일: 후보가 있고 뒤에 줄이 남은 결정일 중 처음·가운데·끝(최대 3개) + 한국 ETF 자격 통과가 있는 날의 가운데 + 한국 주식 후보가 있는 날의 가운데
    (처음 날에는 한국 ETF·주식 후보가 없어 그것만으로는 자격 누수를 못 본다)."""
    from quant.lab.track import mixdata as MD
    idx = bundle.book.index
    days = [d for d in MD.decision_days(idx) if d < idx[-1]]
    ok = [d for d in days if sc.cands(d)["etf"] or sc.cands(d)["stock"]]
    if len(ok) > MAX_SHAKE_DATES:
        ok = [ok[int(round(i * (len(ok) - 1) / (MAX_SHAKE_DATES - 1)))] for i in range(MAX_SHAKE_DATES)]
    for on, fn in ((var.kr_etf == "all", bundle.elig_etf), (var.stock, bundle.elig_stock)):
        g = [d for d in days if fn(d)] if on else []
        if g:
            ok.append(g[len(g) // 2])
    return sorted(set(ok))


def _kr_view(flat, cands, kr):
    """점수 사전·후보 목록에서 한국 자산 몫만."""
    return ({k: v for k, v in flat.items() if k.split(":", 1)[-1] in kr}, tuple(tuple(a for a in g if a in kr) for g in cands))


def mix_shake(bundle, var, knobs, dates=None) -> dict:
    """한국 자료 흔들기: 결정일 t 뒤 한국 원자료(시총·종가·거래·상장·이름·ETF 거래대금·수익)와 표(시세·환율·배당·종가·BE/ME)를 바꿔도 t의 후보 목록(자격 함수를 원자료에서 기억 없이 다시 계산)·점수가
    같아야 하고(leaks 0), 한국 열·원자료만 하루 당긴 자료에서는 한국 후보의 점수나 후보 목록이 달라야 한다(sensitive).
    {'ok','dates','leaks','sensitive'}. 검사할 날이 없거나 원자료·자격 재계산이 없으면 ok False."""
    from quant.lab.track import mixscore as MS
    if bundle.raw is None or bundle.elig_from is None:
        return {"ok": False, "dates": 0, "leaks": 0, "sensitive": False, "why": "후보 목록을 원자료에서 다시 만들 수 없음"}
    kr = {c for c, k in bundle.kinds.items() if k in R.KRW_KINDS}
    base = MS.Scorer(bundle, var, knobs)
    ds = list(dates) if dates is not None else _mix_dates(bundle, base, var)
    if not ds:
        return {"ok": False, "dates": 0, "leaks": 0, "sensitive": False, "why": "검사할 날 없음"}
    pulled = MS.Scorer(_alt_bundle(bundle, lambda x: pull_korea_day(x, kr), lambda r: _tx_raw(r, _shift_back)), var, knobs)
    leaks, moved = 0, False
    for t in ds:
        s0, c0 = _snap(base, t)
        pb = _alt_bundle(bundle, lambda x, t=t: {k: _after(v, t) if _dated(v) else v for k, v in x.items()}, lambda r, t=t: _tx_raw(r, lambda y: _after(y, t), lambda s: s.where(~(s > t), FAR_PAST)))
        s1, c1 = _snap(MS.Scorer(pb, var, knobs), t)
        if c0 != c1 or not same_scores(s0, s1):
            leaks += 1
        s2, c2 = _snap(pulled, t)
        k0, k2 = _kr_view(s0, c0, kr), _kr_view(s2, c2, kr)
        if k0[1] != k2[1] or not same_scores(k0[0], k2[0]):
            moved = True
    fx = mix_fx_check(bundle, var, knobs, ds, base)
    return {"ok": leaks == 0 and moved and fx["ok"], "dates": len(ds), "leaks": leaks, "sensitive": moved, "fx": fx}


def mix_fx_check(bundle, var, knobs, ds, base=None) -> dict:
    """환율 흔들기: 결정 날 d의 환율(DEXKOUS d)을 바꿔도 d의 후보 목록·점수가 같아야 한다(점수의 원화 환산은 d−1 환율). 하루 앞(d−1) 환율을 바꾸면 달라야 한다(sensitive — 안 달라지면 이 검사가 환율을 못 보는 것).
    원화 점수 표를 다시 만드는 연결(make_tab)이 없으면 ok False."""
    from quant.lab.track import mixscore as MS
    if bundle.make_tab is None:
        return {"ok": False, "dates": 0, "leaks": 0, "sensitive": False, "why": "점수 표를 환율로 다시 만들 수 없음"}
    base = base or MS.Scorer(bundle, var, knobs)
    idx, leaks, moved = bundle.fx.index, 0, False
    for t in ds:
        s0, c0 = _snap(base, t)
        i = int(idx.get_loc(pd.Timestamp(t)))
        for pos, want_same in ((i, True), (i - 1, False)):
            if pos < 0:
                continue
            f = bundle.fx.copy()
            f.iloc[pos] = f.iloc[pos] * 1.37
            s1, c1 = _snap(MS.Scorer(_dc.replace(bundle, tab=bundle.make_tab(None, f)), var, knobs), t)
            same = c0 == c1 and same_scores(s0, s1)
            if want_same:
                leaks += int(not same)
            else:
                moved = moved or not same
    return {"ok": bool(ds) and leaks == 0 and moved, "dates": len(ds), "leaks": leaks, "sensitive": moved}


def pull_korea_day(data, kr):
    """한국 열만 하루 당긴 표(_pull_kr_cols). 시험이 이 함수를 바꿔 '한국을 당기지 않는' 검사를 흉내 낸다."""
    return _pull_kr_cols(data, kr)


def mix_counts(bundle, info) -> dict:
    """결정일마다 후보 수(건수만): 한국 ETF 자격 통과 수·한국 주식 후보 수(상한 200)."""
    from quant.lab.track import mixdata as MD
    from quant.lab.track import kr as KR
    days = [d for d in MD.decision_days(bundle.book.index)]
    e = [len(bundle.elig_etf(d)) if info.main.kr_etf == "all" else 0 for d in days]
    s = [len(bundle.elig_stock(d)) if info.main.stock else 0 for d in days]
    out = {"days": len(days), "etf_days": sum(1 for x in e if x), "etf_max": max(e, default=0), "etf_median": float(np.median(e)) if e else 0.0,
           "stock_days": sum(1 for x in s if x), "stock_full_days": sum(1 for x in s if x >= KR.STOCK_TOP_N), "stock_max": max(s, default=0),
           "stock_cap": KR.STOCK_TOP_N}
    out["ok"] = bool(days) and (info.main.kr_etf != "all" or out["etf_days"] > 0) and (not info.main.stock or out["stock_days"] > 0) and out["stock_max"] <= KR.STOCK_TOP_N
    return out


def mix_blank(bundle, years=None) -> dict:
    """빈 날: SPX·미국 ETF·코스피200 표의 빈 칸 수와 비율(건수·비율만), 그리고 잠그기 전 점검이 자료 대기로 볼 항목 수."""
    from quant.lab.track import mixdata as MD
    from quant.lab.track import mixrun as MX
    us, kr = MD.pre_lock_gaps(bundle) if years is None else MX._gaps_for(bundle, years)
    if years is not None and bundle.k_col:                    # 구간 수를 줄여 돌릴 때(시험)는 코스피200 빈 날도 여기서 센다
        k = pd.to_numeric(bundle.book[bundle.k_col], errors="coerce")
        win = (k.index >= pd.Timestamp(years[0], 1, 1)) & (k.index <= pd.Timestamp(years[-1] + R.WINDOW_YEARS - 1, 12, 31))
        if int((win & ~np.isfinite(k.to_numpy(dtype=float))).sum()):
            kr = [*kr, "코스피200 빈 날"]
    ys = list(years) if years is not None else list(W3.start_years("oos_mix", R.MIX_FIRST_YEAR))
    lo, hi = (pd.Timestamp(ys[0], 1, 1), pd.Timestamp(ys[-1] + R.WINDOW_YEARS - 1, 12, 31)) if ys else (None, None)
    krc = [c for c, k in bundle.kinds.items() if k in R.KRW_KINDS and c in bundle.book.columns and c != bundle.k_col]
    cols = [c for c in (R.SPX, *bundle.us_cols, bundle.k_col, *krc) if c and c in bundle.book.columns]
    s = bundle.book[cols].apply(pd.to_numeric, errors="coerce")
    if lo is not None:
        s = s.loc[(s.index >= lo) & (s.index <= hi)]
    blank = kr_blank = 0
    for c in cols:
        ok = np.isfinite(s[c].to_numpy(dtype=float))
        if ok.any():
            n = int((~ok[int(ok.argmax()):]).sum())
            blank += n
            kr_blank += n if c in krc else 0                       # 한국 ETF·주식 열은 상장 뒤 빈 날이 없어야 한다(읽을 때 0 수익으로 채우므로 있으면 이상)
    raw = raw_blank(bundle.raw)
    raw_gaps = sum(v["cal_gaps"] for v in raw.values())
    if kr_blank:
        kr = [*kr, "한국 ETF·주식 빈 날"]
    if raw_gaps:
        kr = [*kr, "한국 원본 달력 구멍"]
    cells = int(s.size)
    return {"ok": not us and not kr, "gaps_us": len(us), "gaps_kr": len(kr), "blank_cells": blank, "cells": cells,
            "ratio": round(blank / cells, 6) if cells else None, "kr_blank_cells": kr_blank, "raw": raw, "raw_cal_gaps": raw_gaps}


def raw_blank(raw) -> dict:
    """한국 ETF·주식 원자료(읽은 뒤 0 수익으로 채우기 전)의 빈 날: 달력 구멍 수(이웃한 거래일 간격이 14일 넘음 — 휴장이 아니라 파일에서 빠진 날)와
    상장 뒤 거래 없는 칸의 건수·비율(거래정지·폐지 포함, 보고만). 건수·비율만."""
    out = {}
    for grp in ("etf", "stock"):
        d = (raw or {}).get(grp)
        if not d:
            continue
        dates = d.get("dates")
        if dates is None and isinstance(d.get("ret"), (pd.DataFrame, pd.Series)):
            dates = d["ret"].index
        dts = pd.DatetimeIndex(dates) if dates is not None else pd.DatetimeIndex([])
        dts = dts[(dts >= pd.Timestamp("2002-12-01")) & (dts <= R.LAST)]
        gaps = int((dts.to_series().diff() > TR.KR_MAX_GAP).sum()) if len(dts) > 1 else 0
        tr = d.get("tradable") if grp == "etf" else getattr(d.get("panel"), "traded", None)
        blank = cells = 0
        if isinstance(tr, pd.DataFrame) and len(tr.columns):
            tt = tr.fillna(False).astype(bool)
            after = tt.cummax()
            blank, cells = int((after & ~tt).to_numpy().sum()), int(after.to_numpy().sum())
        out[grp] = {"cal_gaps": gaps, "blank": blank, "cells": cells, "ratio": round(blank / cells, 6) if cells else None}
    return out


def seam_check(ew, k) -> dict:
    """코스피200 이음새: 미국 상장 이음 자료(ew)와 코스피200(k)의 겹치는 달 수익 상관 ≥ 0.95(kr.MIN_CORR)이어야 한다. 모자라거나 모르면 ok False."""
    from quant.lab.track import kr as KR
    corr, n = KR._month_corr(ew, k)
    ok = n >= KR.MIN_OVERLAP_MONTHS and bool(np.isfinite(corr)) and corr >= KR.MIN_CORR
    return {"ok": bool(ok), "corr": round(float(corr), 4) if np.isfinite(corr) else None, "months": int(n), "min_corr": KR.MIN_CORR}


def _seam_real(conn, store) -> dict:
    from quant.lab.track import kr as KR
    try:
        k, _, why = KR._k_levels(store)
        ew, _, why2 = KR._ewy(conn)
        if why or why2:
            return {"ok": False, "corr": None, "months": 0, "min_corr": KR.MIN_CORR}
        return seam_check(ew, k)
    except Exception:  # noqa: BLE001 — 모르면 실패
        return {"ok": False, "corr": None, "months": 0, "min_corr": KR.MIN_CORR}


def mix_time_check(bundle, info, knobs, years=None, clock=time.monotonic, limit=LIMIT_MIN) -> dict:
    """시간 관문: 대표 구간 하나(첫 시작 해)를 재어 판(M·Q) 하나의 분을 어림 = 한 구간 초 × 구간 수 × (짝 상대 포함 2 + 대표 판이면 무작위 맞수·보고만 판). 한도 초과 판은 실행 불가."""
    from quant.lab.track import mixrun as MX
    from quant.lab.track import mixscore as MS
    ctx = MX.Ctx(bundle, knobs, years)
    n = len(ctx.years)
    if not n:
        return {"ok": False, "cells": {}, "total_min": 0.0, "blocked": list(R.REBAL)}
    picks = [ctx.years[0]] + ([ctx.years[-1]] if n > 1 else [])          # 한국 ETF·주식 후보가 늦게 생기므로 첫 구간만 재면 낮게 나온다 — 앞·뒤 구간을 재어 큰 값을 쓴다
    cells, blocked, secs = {}, [], {}
    for rebal in R.REBAL:
        sec = 0.0
        for y in picks:
            one = MX.Ctx(bundle, knobs, [y])
            sc = one.scorer(info.main)
            t0 = clock()
            MX.window_rows(one, info.main, rebal, sc.decide, stats=False)
            sec = max(sec, clock() - t0)
        secs[rebal] = sec
        mult = 2 + (MS.N_RANDOM + 8 if rebal == info.rep else 0)
        cells[rebal] = round(sec * n * mult / 60.0, 2)
        if cells[rebal] > limit:
            blocked.append(rebal)
    return {"ok": not blocked, "cells": cells, "total_min": round(sum(cells.values()), 2), "blocked": blocked, "sec": secs}


def mix_time_total(bundle, info, knobs, years=None, clock=time.monotonic, read_sec=0.0, limit=TOTAL_LIMIT_MIN) -> dict:
    """통합 바구니 시간 어림 합계(분): 자료 읽기 + 판(M·Q)마다 넣은 판 + 한국 뺀 판(없으면 대표 판의 짝) + 대표 판의 무작위 맞수 200개 + 고루 들기.
    구간 하나(첫·끝 시작 해 중 큰 쪽)를 구성 요소마다 재어 구간 수를 곱한다. 합계가 limit(170분)을 넘으면 ok False(실행 불가, 잠그기 전에 멈춤)."""
    from quant.lab.track import mixrun as MX
    from quant.lab.track import mixscore as MS
    ctx = MX.Ctx(bundle, knobs, years)
    n = len(ctx.years)
    if not n:
        return {"ok": False, "all_min": 0.0, "limit_min": limit, "parts": {}}
    picks = [ctx.years[0]] + ([ctx.years[-1]] if n > 1 else [])

    def timed(fn, times=1):
        """구간 하나(첫·끝 시작 해)마다 fn(한 번 돌린 Ctx)을 times번 불러 번마다 잰 초 중 가장 긴 것(times=1이면 한 숫자)."""
        best = [0.0] * times
        for y in picks:
            one = MX.Ctx(bundle, knobs, [y])
            for k in range(times):
                t0 = clock()
                fn(one, k)
                best[k] = max(best[k], clock() - t0)
        return best[0] if times == 1 else best
    parts = {"read": float(read_sec)}
    for rebal in R.REBAL:
        parts[f"main_{rebal}"] = timed(lambda one, k, r=rebal: MX.window_rows(one, info.main, r, one.scorer(info.main).decide, stats=False)) * n
        if info.partner_kind == "kr_less" or rebal == info.rep:
            parts[f"partner_{rebal}"] = timed(lambda one, k, r=rebal: MX.window_rows(one, info.partner, r, one.scorer(info.partner).decide, stats=False)) * n
    # 무작위 맞수는 본판의 점수표를 공유한다: 첫 실행에는 점수표 만드는 시간이 들어 있으므로 준비는 한 번만, 맞수 하나의 시간(준비 뒤)은 200개를 곱한다
    first, warm = timed(lambda one, k: MX.window_rows(one, info.main, info.rep, one.scorer(info.main).random_decide(k), stats=False), 2)
    parts["random_setup"] = max(first - warm, 0.0)
    parts["random"] = warm * n * MS.N_RANDOM
    parts["equal"] = timed(lambda one, k: MX.equal_rows(one, info.main, info.rep)) * n
    mins = {k: round(v / 60.0, 2) for k, v in parts.items()}
    total_s = sum(parts.values())
    return {"ok": total_s <= limit * 60.0, "all_min": round(total_s / 60.0, 2), "limit_min": limit, "parts": mins}


def mix_name_changes(raw) -> dict:
    """한국 ETF·주식 원자료(날짜별 이름표)에서 이름이 2개 이상인 코드 수(건수만). 둘 다 0이면 '이름 시점 확인 안 됨' 경고(막지는 않음)."""
    out = {}
    for grp in ("etf", "stock"):
        nm = ((raw or {}).get(grp) or {}).get("name")
        out[grp] = int((nm.nunique(dropna=True) >= 2).sum()) if isinstance(nm, pd.DataFrame) and len(nm.columns) else 0
    out["total"] = out["etf"] + out["stock"]
    if not out["total"]:
        out["warn"] = "이름 시점 확인 안 됨"
    return out


def mix_gate(bundle, info, knobs, *, seam, years=None, clock=time.monotonic, limit=LIMIT_MIN, read_sec=0.0, total_limit=TOTAL_LIMIT_MIN) -> dict:
    """통합 판 관문 한 테스트: 흔들기(환율 포함)·빈 날·이음 상관·후보 수·시간(판 하나·합계)·누수 관문(날짜 잘라 비교·합성 자료). 하나라도 실패하면 pass False. seam이 None(모름)이면 실패.
    t['cut']은 cutcheck.mix_cut의 결과로, ok가 True여야 확인이 돈다."""
    t = {"pass": False, "reasons": []}
    late = sum(int((x.index > R.LAST).sum()) for x in (bundle.book, bundle.tab, bundle.fx, bundle.div, bundle.x, bundle.closes) if _dated(x))
    t["rows_after_seal"] = late
    if late:
        t["reasons"].append(f"2025-07 뒤 {late}줄")
    t["seam"] = seam
    if not seam or not seam.get("ok"):
        t["reasons"].append(f"{TR.WAIT}: 코스피200 이음 상관 미달 또는 모름(기준 {0.95})")
    t["blank"] = mix_blank(bundle, years)
    if not t["blank"]["ok"]:
        t["reasons"].append(f"{TR.WAIT}: 빈 날·잘린 구간 {t['blank']['gaps_us'] + t['blank']['gaps_kr']}건")
    t["cands"] = mix_counts(bundle, info)
    if not t["cands"]["ok"]:
        t["reasons"].append("후보 수 이상(후보가 하나도 없거나 상한 초과)")
    t["shake"] = mix_shake(bundle, info.main, knobs)
    if not t["shake"]["ok"]:
        t["reasons"].append("흔들기 검사 실패(미래 값을 쓰거나 하루 당겨도 점수가 같음)")
    if not t["blank"]["ok"]:                                   # 빈 날이 있으면 장부가 오류로 멈추므로 시간은 재지 않는다(자료 대기가 이미 실패 이유)
        t["time"] = {"ok": False, "cells": {}, "total_min": 0.0, "blocked": [], "skipped": True}
    else:
        t["time"] = mix_time_check(bundle, info, knobs, years, clock, limit)
    if not t["time"]["ok"] and not t["time"].get("skipped"):
        t["reasons"].append(f"실행 불가: 판 {', '.join(t['time']['blocked'])}이 {limit:.0f}분 초과(또는 구간 없음)")
    if t["time"]["ok"] and not t["time"].get("skipped"):
        t["time"]["total"] = mix_time_total(bundle, info, knobs, years, clock, read_sec, total_limit)
        if not t["time"]["total"]["ok"]:
            t["time"]["ok"] = False
            t["reasons"].append(f"실행 불가: 시간 어림 합계 {t['time']['total']['all_min']:.0f}분이 {total_limit:.0f}분 초과(또는 구간 없음)")
    t["name_changes"] = mix_name_changes(bundle.raw)
    t["cut"] = CC.mix_cut(bundle, info, knobs)
    if not t["cut"]["ok"]:
        t["reasons"].append("누수 검사 실패(날짜 잘라 비교·합성 자료 중 하나라도 다르거나 모름) — 확인 실행 금지")
    t["pass"] = not t["reasons"]
    return t


def _one_mix(conn, store, spec, clock, years=None) -> dict:
    from quant.lab.track import mixdata as MD
    from quant.lab.track import tests_mix as TM
    info = TM.MIX[spec.id]
    t0 = clock()
    bundle, us_wait, kr_wait = MD.build_bundle(conn, store, spec, need_etf=info.main.kr_etf == "all", need_stock=info.main.stock)
    read_sec = clock() - t0
    if bundle is None:
        return {"pass": False, "reasons": [f"{TR.WAIT}: 없는 자료 미국 {len(us_wait)}건·한국 {len(kr_wait)}건"]}
    knobs = {k: v[0] for k, v in spec.knobs.items()}
    return mix_gate(bundle, info, knobs, seam=_seam_real(conn, store), years=years, clock=clock, read_sec=read_sec)


def _one(conn, store, spec, clock) -> dict:
    rets, fx, div, meta, missing, extra = TR._load(conn, store, spec)
    t = {"pass": False, "reasons": [], "data_sha": {k: (v or "none")[:8] for k, v in (meta.get("sha") or {}).items()}}
    if missing:
        t["reasons"].append(f"{TR.WAIT}: 없는 자료 {len(missing)}개")
        t["missing"] = missing
        return t
    score_data = {"rets": rets, "fx": fx, "div": div, **extra}
    late = {k: int((x.index > R.LAST).sum()) for k, x in score_data.items() if isinstance(x, (pd.DataFrame, pd.Series)) and isinstance(x.index, pd.DatetimeIndex)}
    t["rows_after_seal"] = sum(late.values())
    if t["rows_after_seal"]:
        t["reasons"].append(f"2025-07 뒤 {t['rows_after_seal']}줄")
    fs = spec.feature_start(score_data) if spec.feature_start is not None else None
    t["feature_start"] = str(pd.Timestamp(fs).date()) if fs is not None else None
    wins = {}
    for rebal, train in SP.variants(spec):
        sl = SC.train_slices(rets.index, train, 1 if rebal == "M" else 3, fs) if train else None
        ys = W3.start_years("disc", spec.first_year)
        if sl is not None:
            have = {int(p.year) for _, _, p, _ in sl}
            ys = [y for y in ys if all(k in have for k in range(y - 1, y + R.WINDOW_YEARS))]
        wins[f"{rebal}_{train or 'rule'}"] = len(ys)
    t["disc_windows"] = wins
    if not all(wins.values()):
        t["reasons"].append("탐색 구간 0개인 판 있음")
    if spec.etf_map:
        t["etf_first"] = {c: (str(rets[x].first_valid_index().date()) if x in rets.columns and rets[x].first_valid_index() is not None else None)
                          for c, x in {"SPX": "SPY", **spec.etf_map}.items()}
    book_kr, kr_missing = None, []
    if spec.korea:                                       # 한국 이음새(상관 ≥ 0.95)·자료는 kr_load가, 원본 구멍은 _join_korea가 확인 — 못 읽으면 한국 확인만 자료 대기(탐색은 막지 않음)
        book_kr, _, kr_missing = TR._join_korea(spec, conn, store, rets, div)      # 한국 열은 확인의 ETF 판 표에서도 이 표와 같다
        t["kr_ok"] = not kr_missing
    us, kr = TR.oos_gaps(spec, rets, TR._etf_rets(spec, rets)[0] if spec.etf_map else None, book_kr, kr_missing)
    t["oos_data"] = {"us": us, "kr": len(kr)}            # 확인이 잠그기 전에 보는 점검의 미리 보고 — pass·reasons에 넣지 않는다. 한국 쪽은 건수만
    sh = shake_check(spec, score_data)
    t["shake"] = sh
    if not sh["ok"]:
        t["reasons"].append("흔들기 검사 실패(미래 값을 쓰거나 하루 당겨도 점수가 같음)")
    tm = time_check(spec, score_data, clock)
    t["time"] = tm
    if not tm["ok"]:
        t["reasons"].append(f"실행 불가: 판 {', '.join(tm['blocked'])}이 {LIMIT_MIN:.0f}분 초과(또는 학습 해 없음)")
    t["pass"] = not t["reasons"]
    return t


def _oos_note(t) -> str:
    """관문 log·md 줄 끝에 붙일 미리 보고: 확인 단계가 자료 대기로 끝날 이유(없거나 점검 전에 끝난 테스트는 빈 글자)."""
    d = t.get("oos_data") or {"us": [], "kr": 0}
    pub = TR.public_gaps(d["us"], d["kr"])
    return f" · 확인 때 {TR.WAIT}: {', '.join(pub)}" if pub else ""


# ---------------------------------------------------------------- 실행: 덜 끝난 관문을 이어서 잰다

GATES = "lab/track/gates.json"
LEFT = "관문 덜 끝남"
ERROR = "관문 오류"
NO_LINK = "연결 함수 없음"
_SHA_FILES = ("ff", "longrun")                          # manifest의 sha256 값만 본다
_DAY_FILES = ("kr/px", "kr/etf_all", "kr/idx", "kr/etf")      # manifest의 키(달 또는 날짜)가 봉인 달까지인 항목만 본다


def data_key(store) -> str | None:
    """14개·통합 바구니의 자료 지문: 저장소 manifest의 해시(파일이 없으면 '없음'). 하나라도 예외·모양 틀림이면 None(모름) — None끼리도 같은 것으로 치지 않는다."""
    none, last = object(), R.LAST.strftime("%Y-%m")

    def read(root, pick):
        man = store.get_json(f"{root}/manifest.json", none)
        if man is none:
            return "없음"
        if not isinstance(man, dict):
            raise ValueError("모양 틀림")
        return pick(man)
    def shas(man):
        got = {k: v["sha256"] for k, v in man.items()}
        if not all(isinstance(x, str) and x for x in got.values()):
            raise ValueError("해시 없음")
        return got
    try:
        got = {r: read(r, shas) for r in _SHA_FILES}
        got |= {r: read(r, lambda m: {k: v for k, v in m.items() if k[:7] <= last}) for r in _DAY_FILES}
        return hashlib.sha256(json.dumps(got, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]
    except Exception:  # noqa: BLE001
        return None


def _saved(store, code) -> dict:
    """이어 쓸 앞 실행의 {id: 결과}: gates.json이 partial이고 코드 지문·누수 검사 VERSION이 지금과 같을 때만. 읽기 실패·모양 틀림·그 밖은 {}(처음부터)."""
    try:
        js = store.get_json(GATES, None)
        ok = js["partial"] is True and isinstance(code, str) and bool(code) and js["sha"] == code and type(js["cut_ver"]) is int and js["cut_ver"] == CC.VERSION
        return dict(js["tests"]) if ok and isinstance(js["tests"], dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _starts(t, *heads) -> bool:
    return any(r.startswith(heads) for r in t["reasons"])


def _rank(t, bo: bool, code, key):
    """앞 결과 하나를 이번에 어떻게 다룰지 → 도는 순서(0 끊긴 묶음이 있음 · 1 결과가 없거나 덜 끝남 · 2 끝난 추세선 돌파의 자료 점검 · 3 오류·자료 대기라 다시 잼) 또는 None(그대로 이어 씀)."""
    from quant.lab.track import bogates as BG
    if not (isinstance(t, dict) and isinstance(t.get("pass"), bool) and isinstance(t.get("reasons"), list) and all(isinstance(r, str) for r in t["reasons"]) and t["pass"] is not bool(t["reasons"])):
        return 1
    if bo and BG.interrupted(t, code):
        return 0
    if _starts(t, LEFT, BG.LEFT):
        return 1
    if _starts(t, ERROR, TR.WAIT):
        return 3
    if bo:
        return 2 if BG.same_cut(t.get("cut"), code) else 1
    return None if key is not None and t.get("data_key") == key else 1


def _no_link() -> dict:
    return {"ok": False, "ver": CC.VERSION, "why": NO_LINK}


def run(conn, store, sha, out, log=print, clock=time.monotonic, code=None) -> int:
    """모든 등록 테스트의 관문을 재고 gates.json에 쓴다. 장부(experiments)에는 아무것도 쓰지 않는다(시도 0).
    gates.json의 sha 자리에는 실행기가 비교하는 코드 지문(code, None이면 sha)을, commit에는 커밋 번호를 적는다.
    작업 제한(180분) 안에 다 못 재면 partial true로 남기고 끝낸다. 다음 실행은 partial이고 코드 지문·누수 검사 VERSION이 같을 때만 이어 쓴다:
    14개·통합 바구니는 그것을 잰 실행의 자료 지문(data_key)이 지금과 같을 때, 추세선 돌파는 자료를 다시 읽어 자료 버전이 같은 묶음만. 오류·자료 대기로 끝난 것은 맨 뒤에 다시 잰다.
    종료 코드: 이번 실행에서 잰 테스트에 '관문 오류'가 있으면 모두 저장한 뒤 TR.CALC_ERROR, 보통 실패(자료 대기·흔들기·시간 초과)와 덜 끝남은 0. 저장 실패는 예외(TR.SaveError)."""
    from quant.lab.track import bogates as BG
    from quant.lab.track import tests_bo as TB
    from quant.lab.track import tests_mix as TM
    start, code = clock(), sha if code is None else code
    key, old = data_key(store), _saved(store, code)
    rank = {sid: _rank(old.get(sid), TB.is_bo(sid), code, key) for sid in sorted(SP.REGISTRY)}
    tests, measured, rc = {}, set(), 0

    def wait_for(sid) -> dict:
        """아직 재지 않은 테스트의 결과. 오류·자료 대기로 끝난 것과 자료 점검만 남은 것은 앞 결과 그대로, 나머지는 '덜 끝남'(추세선 돌파의 끝난 묶음은 남긴다). 자료 지문이 다른 옛 결과는 버린다."""
        t = old.get(sid)
        if rank[sid] in (2, 3):
            return t
        kept = t if TB.is_bo(sid) and isinstance(t, dict) and BG.same_cut(t.get("cut"), code) else {}
        return {**kept, "pass": False, "reasons": [f"{LEFT} — {BG.AGAIN}"], "cut": {**kept["cut"], "ok": False} if kept else BG.fresh_cut(code) if TB.is_bo(sid) else _no_link()}

    def save(partial: bool) -> dict:
        js = TR._clean({"sha": code, "commit": sha, "limit_min": LIMIT_MIN, "trials": 0, "partial": partial, "cut_ver": CC.VERSION, "tests": tests})
        TR._save(store, GATES, js, log, "gates.json 저장 실패 → 멈춤(마지막으로 저장한 뒤에 잰 것은 남지 않음)")
        return js

    def measure(sid) -> dict:
        nonlocal conn, rc
        turn = None

        def keep(t):
            tests[sid] = t
            save(True)
        try:
            conn = TR._reopen(conn, log)                 # 앞 테스트를 재는 동안 끊겼으면 자료 읽기가 거짓 '자료 대기'가 된다
            if TB.is_bo(sid):                            # 추세선 돌파(RULE_10·11)·통합 판(RULE_5~9)은 저마다의 관문
                turn = BG.Turn(clock, start, code, old.get(sid), keep, lambda m: log(f"{sid} {m}"))
                return BG.one(conn, store, SP.REGISTRY[sid], clock, turn)
            t = (_one_mix if TM.is_mix(sid) else _one)(conn, store, SP.REGISTRY[sid], clock)
        except TR.SaveError:                             # 저장 실패는 이 테스트의 오류로 삼키지 않는다
            raise
        except TR.ETC.IngredientWait:                    # ETC_5: 관문은 재료 예측 저장을 읽지 않는다 → 계산 오류가 아니라 자료 대기(gated가 아니라 탐색을 막지 않음)
            t = {"pass": False, "reasons": [f"{TR.WAIT}: 재료 예측 없음"]}
        except Exception as e:  # noqa: BLE001 — 모르면 실패
            t = {"pass": False, "reasons": [f"{ERROR}({type(e).__name__})"]}
            rc = TR.CALC_ERROR
        if TB.is_bo(sid):
            return {**t, "cut": BG.fresh_cut(code) if turn is None else {**turn.cut, "ok": False}}
        cut = t.get("cut") if TM.is_mix(sid) and isinstance(t.get("cut"), dict) else _no_link()      # 통합 바구니는 mix_gate가 cut을 준다. 나머지는 누수 검사(cutcheck)에 가공 전 자료를 넘길 연결 함수가 없어 확인이 돌지 않는다. pass·reasons는 그대로
        return {**t, "cut": cut, "data_key": key}

    def line(sid) -> str:
        t = tests[sid]
        return ("통과" if t["pass"] else "실패 — " + "; ".join(t["reasons"])) + _oos_note(t) + (BG.note(t) if TB.is_bo(sid) else (" · 누수 관문 통과" if t.get("cut", {}).get("ok") is True else " · 확인 실행 불가(누수 관문 미통과)" if t.get("cut", {}).get("why") != NO_LINK else " · 확인 실행 불가(누수 관문 연결 없음)") if TM.is_mix(sid) else " · 확인 실행 불가(누수 관문 연결 없음)")
    tests.update({sid: old[sid] if r is None else wait_for(sid) for sid, r in rank.items()})
    for sid in sorted((s for s, r in rank.items() if r is not None), key=lambda s: (rank[s], s)):
        if measured and (clock() - start) / 60.0 >= BG.STOP_MIN:
            break
        tests[sid] = measure(sid)
        measured.add(sid)
        save(True)
        log(f"{sid} 관문: {line(sid)}")
        if TB.is_bo(sid):
            for x in BG.count_lines(tests[sid]):
                log(f"{sid} {x}")
    for sid, r in rank.items():
        if sid not in measured:
            log(f"{sid} 관문: {'앞 실행 결과를 이어 씀' if r is None else '이번에 다시 재지 못해 앞 결과를 둠' if r in (2, 3) else '이번에 재지 못함'} — {line(sid)}")
    partial = any(r is not None and sid not in measured for sid, r in rank.items()) or any(_starts(t, LEFT, BG.LEFT) for t in tests.values())
    js = save(partial)
    md = [f"- {sid}: {line(sid)}" + (f" · 탐색 구간 {t['disc_windows']}" if t.get("disc_windows") else "") for sid, t in tests.items()]
    md += [f"  - {sid} {x}" for sid, t in tests.items() if TB.is_bo(sid) for x in BG.count_lines(t)]
    if partial:
        log(f"관문 덜 끝남 — {BG.AGAIN}")
    TR._write(out, "track-gates", "# 관문(시도 0, 장부 기록 없음)\n\n" + (f"덜 끝남 — {BG.AGAIN}\n\n" if partial else "") + "\n".join(md) + "\n", js)
    return rc
