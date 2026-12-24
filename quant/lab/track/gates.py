"""관문 모드 ids=TK_GATES(규칙 8 K): 시도 0, 장부 기록·잠금 없음. 결과는 md·json과 R2 lab/track/gates.json.

테스트마다: 자료 파일·SHA(못 읽음 없음), 2025-07 뒤 0줄, 특성 첫 날·탐색 구간 수, ETF 첫 날, 한국 이음새(한국 확인 가능 여부),
흔들기 검사(결정 날 t 뒤 자료를 바꿔도 t까지 점수가 같고, 하루 당긴 자료에서는 달라야 함), 시간 관문(판 하나·테스트 하나 시간 어림, 150분 넘는 판은 실행 불가).
확인 단계의 자료 점검(빈 날·잘린 달력·한국 원본 구멍, 규칙 8 (24))은 oos_data로 미리 보고만 한다(pass에 넣지 않음).
하나라도 실패하면 pass False — 그 테스트의 탐색·확인(gated 스펙)은 돌지 않는다. 모르면(예외·자료 없음) 실패.
공개 산출물에는 건수·날짜·분·이름만(한국 자산 이름·키 없음)."""
from __future__ import annotations

import time

import numpy as np
import pandas as pd

from quant.lab.track import book as B
from quant.lab.track import rules as R
from quant.lab.track import run as TR
from quant.lab.track import schedule as SC
from quant.lab.track import spec as SP
from quant.lab.track import windows3 as W3

LIMIT_MIN = 150.0           # 판 하나가 이 분을 넘으면 '실행 불가'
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


def run(conn, store, sha, out, log=print, clock=time.monotonic, code=None) -> int:
    """모든 등록 테스트의 관문을 재고 gates.json에 쓴다. 장부(experiments)에는 아무것도 쓰지 않는다(시도 0).
    gates.json의 sha 자리에는 실행기가 비교하는 코드 지문(code, None이면 sha)을, commit에는 커밋 번호를 적는다.
    종료 코드: 예외로 '관문 오류'가 된 테스트가 있으면 모두 저장한 뒤 TR.CALC_ERROR, 보통 실패(자료 대기·흔들기·시간 초과)는 0."""
    tests, rc = {}, 0
    from quant.lab.track import tests_mix as TM
    for sid in sorted(SP.REGISTRY):
        if TM.is_mix(sid):                               # 통합 판 관문(한국 자료 흔들기·시간 관문)은 다음 스텝 — 그때까지 통과를 적지 않아 실행하지 않는다(fail-closed)
            tests[sid] = {"pass": False, "reasons": ["통합 판 관문 아직 없음"]}
            log(f"{sid} 관문: 실패 — {tests[sid]['reasons'][0]}")
            continue
        try:
            conn = TR._reopen(conn, log)                 # 앞 테스트를 재는 동안 끊겼으면 자료 읽기가 거짓 '자료 대기'가 된다
            tests[sid] = _one(conn, store, SP.REGISTRY[sid], clock)
        except TR.ETC.IngredientWait:                    # ETC_5: 관문은 재료 예측 저장을 읽지 않는다 → 계산 오류가 아니라 자료 대기(gated가 아니라 탐색을 막지 않음)
            tests[sid] = {"pass": False, "reasons": [f"{TR.WAIT}: 재료 예측 없음"]}
        except Exception as e:  # noqa: BLE001 — 모르면 실패
            tests[sid] = {"pass": False, "reasons": [f"관문 오류({type(e).__name__})"]}
            rc = TR.CALC_ERROR
        log(f"{sid} 관문: {'통과' if tests[sid]['pass'] else '실패 — ' + '; '.join(tests[sid]['reasons'])}" + _oos_note(tests[sid]))
    js = TR._clean({"sha": sha if code is None else code, "commit": sha, "limit_min": LIMIT_MIN, "trials": 0, "tests": tests})
    store.put_json("lab/track/gates.json", js)
    lines = [f"- {k}: {'통과' if v['pass'] else '실패'}" + (f" · {'; '.join(v['reasons'])}" if v["reasons"] else "")
             + (f" · 탐색 구간 {v['disc_windows']}" if v.get("disc_windows") else "") + _oos_note(v) for k, v in tests.items()]
    TR._write(out, "track-gates", "# 관문(시도 0, 장부 기록 없음)\n\n" + "\n".join(lines) + "\n", js)
    return rc
