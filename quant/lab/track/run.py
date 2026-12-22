"""새 기준 트랙 테스트 실행기(규칙 8 (14)·(16)): lab-kr ids=TK_… period=dev(탐색)/valid(확인).

stage 'disc'(탐색): 판 + 판마다의 이웃을 모두 돌려 실행마다 장부에 한 줄(period 'disc') → R2 lab/track/<id>/disc.json.
stage 'oos'(확인): disc.json에서 유망 판만 → 자료 전부 있는지 확인 → '<id>_OOS' 잠금 → 미국(그릇·ETF)·한국 확인 → R2 lab/track/<id>/oos.json.
모름(파일 없음·읽기 예외·형식 오류·자료 대기)은 늘 실패 쪽 — 잠그지도 돌리지도 않는다. 공개 로그·md에는 수익률·비율·건수·날짜·지수 이름만.
"""
from __future__ import annotations

import datetime as _dt
import json
import math
import os
from pathlib import Path

import numpy as np
import pandas as pd

from quant.lab.registry import DbRegistry, Experiment
from quant.lab.track import book as B
from quant.lab.track import data as TD
from quant.lab.track import rules as R
from quant.lab.track import schedule as SC
from quant.lab.track import spec as SP
from quant.lab.track import verdict as V
from quant.lab.track import windows3 as W3

DOC_TRIALS = 678            # 문서(LAB_RESULTS) 기준 누적 시도 — DB가 이보다 적게 세어도 이 밑으로는 내리지 않는다
WAIT = "자료 대기"


def _n(x):
    """JSON용: 유한한 수만 그대로, 나머지(NaN·inf·None)는 None."""
    return float(x) if isinstance(x, (int, float, np.integer, np.floating)) and not isinstance(x, bool) and math.isfinite(x) else None


def _kind_fn(spec: SP.TestSpec, etf_cols=frozenset()):
    if spec.kind_of is not None:
        base = spec.kind_of
    else:
        def base(c):
            return "bowl" if "/" in str(c) else ("us_etf" if c in spec.etf_tickers else None)
    return lambda c: "us_etf" if c in etf_cols else base(c)


def _tickers(spec: SP.TestSpec) -> list[str]:
    extra = ["SPY", *spec.etf_map.values()] if spec.etf_map else []
    return list(dict.fromkeys([*spec.etf_tickers, *extra]))


def _prior_trials(conn) -> int:
    """실행 전 누적 시도(잠금·최종 평가 제외). 읽지 못하면 예외 — 모르면 돌지 않는다."""
    from quant.kr.oneshot import NOT_LOCK
    with conn.cursor() as cur:
        cur.execute("select count(*) from experiments where not final and " + NOT_LOCK)
        return max(DOC_TRIALS, int(cur.fetchone()[0]))


def _cut_at(x, end):
    """표(날짜 인덱스 DataFrame·Series)를 end까지만. 날짜 인덱스가 없는 값은 그대로."""
    if isinstance(x, (pd.DataFrame, pd.Series)) and isinstance(x.index, pd.DatetimeIndex):
        return x.loc[:end]
    return x


def _models(spec, score_data, rebal, train, knobs):
    """해마다 재학습한 모델 {예측 해: model}. 재학습이 없는 룰(또는 fit 없음)은 None.
    fit(train_data, knobs, ctx): train_data는 score_data의 모든 표를 학습 끝 날(tr_e)에서 자른 사전(모델이 스스로 자르지 않음)."""
    if train is None or spec.fit is None:
        return None
    rets = score_data["rets"]
    fs = spec.feature_start(score_data) if spec.feature_start is not None else None
    h = 1 if rebal == "M" else 3
    out = {}
    for tr_s, tr_e, pr_s, _ in SC.train_slices(rets.index, train, h, fs):
        ctx = {"rebal": rebal, "h": h, "train": train, "feature_start": fs, "tr_s": tr_s, "tr_e": tr_e}
        out[int(pr_s.year)] = spec.fit({k: _cut_at(v, tr_e) for k, v in score_data.items()}, knobs, ctx)
    return out


def _table(spec, book_rets, fx, div, score_data, stage, cell, values, *, etf_cols=frozenset()):
    rebal, train = cell
    models = _models(spec, score_data, rebal, train, values)
    years = W3.start_years(stage, spec.first_year)
    if models is not None:                            # 첫날 점수(앞 해 12월)부터 끝까지 모델이 있는 구간만
        years = [y for y in years if all(k in models for k in range(y - 1, y + R.WINDOW_YEARS))]

    with_held = B.accepts_held(spec.score, 5, varargs=False)

    def decide(d, held=()):
        m = None if models is None else models[int(d.year)]
        return spec.score(d, score_data, values, m, list(held)) if with_held else spec.score(d, score_data, values, m)
    return W3.table(book_rets, fx, div, years, decide, spec.n_e, spec.n_s, rebal, _kind_fn(spec, etf_cols),
                    us_calendar=(stage == "oos_us"))


def _safe_table(*a, **k):
    """실행 하나. 계산 오류는 삼키지 않고 기록하되 평균은 NaN(통과 아님)으로 — 오류 이름만 남긴다."""
    try:
        return _table(*a, **k), None
    except Exception as e:  # noqa: BLE001
        return [], f"{type(e).__name__}"


def _etf_rets(spec, rets):
    """실제 ETF 판 자료: 열 이름은 그대로 두고 내용을 미국 ETF 수정 종가 수익으로 바꾼다(SPX는 SPY). 없으면 None."""
    need = ["SPY", *spec.etf_map.values()]
    if any(t not in rets.columns for t in need):
        return None, set()
    r = rets.copy()
    r["SPX"] = rets["SPY"]
    for col, t in spec.etf_map.items():
        r[col] = rets[t]
    return r, set(spec.etf_map)


def _data_version(meta):
    return "|".join(f"{k}:{(v or 'none')[:8]}" for k, v in sorted((meta.get("sha") or {}).items())) or "none"


def _load_extra(conn, store, spec):
    """spec.extra_load → ({이름: 표}, 못 읽은 이름 목록). 2025-06-30 뒤 줄은 버리고, 표가 아니거나 유한 값이 하나도 없는 표는 못 읽음."""
    if spec.extra_load is None:
        return {}, []
    try:
        got = spec.extra_load(conn, store)
        tabs, bad = got
        bad = [str(b) for b in (bad or [])]
        if not isinstance(tabs, dict):
            return {}, bad + ["추가 자료 형식 오류"]
    except Exception as e:  # noqa: BLE001
        return {}, [f"추가 자료 읽기 실패({type(e).__name__})"]
    out = {}
    for name, t in tabs.items():
        try:
            if not isinstance(t, (pd.DataFrame, pd.Series)):
                raise TypeError
            t = t.copy()
            if not isinstance(t.index, pd.DatetimeIndex):
                # 숫자·불리언 색인은 1970년 나노초로 읽히므로 날짜가 아님 → 못 읽음. 글자(날짜 문자열) 색인만 변환
                if not (pd.api.types.is_object_dtype(t.index) or pd.api.types.is_string_dtype(t.index)):
                    raise TypeError("날짜 색인 아님")
                if not all(isinstance(x, (str, pd.Timestamp, _dt.date)) for x in t.index):
                    raise TypeError("날짜 색인 아님")
                t.index = pd.DatetimeIndex(pd.to_datetime(t.index))
            if t.index.hasnans or len(t.index) == 0:
                raise ValueError("날짜 비었음")
            t = t.loc[t.index <= R.LAST].sort_index()
            ok = np.isfinite(pd.DataFrame(t).apply(pd.to_numeric, errors="coerce").to_numpy(dtype=float)).any()
        except Exception:  # noqa: BLE001
            ok = False
        if ok:
            out[str(name)] = t
        else:
            bad.append(str(name))
    return out, bad


def _load(conn, store, spec):
    rets, fx, div, meta = TD.load(conn, store, spec.ff_names, _tickers(spec))
    extra, extra_bad = _load_extra(conn, store, spec)
    missing = list(meta.get("missing") or []) + extra_bad
    return rets, fx, div, meta, missing, extra


def _write(out, name, md, js):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{name}.md").write_text(md, encoding="utf-8")
    (out / f"{name}.json").write_text(json.dumps(js, ensure_ascii=False, indent=1, default=str), encoding="utf-8")


def _pct(x):
    return "—" if _n(x) is None else f"{x * 100:+.2f}%p"


def _disc(conn, store, spec, sha, out, log) -> int:
    if conn is None:
        log(f"{spec.id}: DB 연결 없음 → 실행 안 함(모든 시도는 장부에 기록돼야 한다)")
        return 1
    rets, fx, div, meta, missing, extra = _load(conn, store, spec)
    if missing:
        log(f"{spec.id}: {WAIT} — 없는 자료 {len(missing)}개({', '.join(missing)}) → 기록 없음")
        _write(out, f"track-{spec.id}-disc", f"# {spec.id} 탐색\n\n{WAIT}: {', '.join(missing)}\n", {"id": spec.id, "status": WAIT, "missing": missing})
        return 0
    prior = _prior_trials(conn)                       # 실행 전에 한 번만 읽는다 — 기록 뒤 다시 세지 않음
    cells = SP.variants(spec)
    n_trials = V.trial_count(len(cells), sum(len(SP.neighbors(spec, c)) for c in cells), prior)
    reg = DbRegistry(conn)
    dv = _data_version(meta)
    score_data = {"rets": rets, "fx": fx, "div": div, **extra}
    base = {k: v[0] for k, v in spec.knobs.items()}
    res, lines = {}, []
    for cell in cells:
        name = V.cell_name(spec.id, *cell)

        def run_one(rec_name, values, extra):
            table, err = _safe_table(spec, rets, fx, div, score_data, "disc", cell, values)
            mean = V.train_mean(table)
            rep = V.report(table, n_trials=n_trials)
            reg.add(Experiment(rec_name, spec.hypothesis, {"id": spec.id, "rebal": cell[0], "train": cell[1] or "rule", "knobs": values, **extra},
                               "disc", dv, sha, {"mean": _n(mean), "n_windows": len(table), "wins": rep["wins"], "error": err}, False))
            return mean, rep, err
        mean, rep, err = run_one(name, base, {})
        nb = {}
        for item, nm in zip(SP.neighbors(spec, cell), V.neighbor_names(name, spec.knobs)):
            m, _, _ = run_one(nm, item["values"], {"neighbor": f"{item['knob']}_{item['side']}"})
            nb[nm] = m
        promising = V.is_promising(mean, list(nb.values()))
        res[name] = {"mean": _n(mean), "neighbors": {k: _n(v) for k, v in nb.items()}, "promising": promising, "error": err, "report": {k: _n(v) if k not in ("n", "wins", "worst_year") else v for k, v in rep.items()}}
        lines.append(f"- {name}: 평균 차이 {_pct(mean)} · 구간 {rep['n']}개 중 {rep['wins']}개 이김 · 이웃 {len(nb)}개 중 {sum(1 for v in nb.values() if V._pos(v))}개 > 0 · 유망 {'예' if promising else '아니오'}")
    prom = [n for n, r in res.items() if r["promising"]]
    js = {"id": spec.id, "sha": sha, "prior_trials": prior, "n_trials": n_trials, "cells": res, "promising_cells": prom, "promising": bool(prom)}
    store.put_json(f"lab/track/{spec.id}/disc.json", js)
    md = f"# {spec.id} 탐색(1999-12-31 안에 끝나는 구간)\n\n기록 {n_trials - prior}줄(판 {len(cells)} + 이웃 {n_trials - prior - len(cells)}) · 시도 수 n = {n_trials}(누적 {prior} 포함)\n\n" + "\n".join(lines) + f"\n\n유망 판 {len(prom)}개\n"
    _write(out, f"track-{spec.id}-disc", md, js)
    log(f"{spec.id} 탐색: 판 {len(cells)}개, 유망 {len(prom)}개, n={n_trials}")
    return 0


def _promising_cells(store, spec) -> list[tuple]:
    """disc.json에서 유망 판(이 스펙의 판 이름과 맞는 것만). 없음·읽기 예외·형식 오류는 []."""
    try:
        js = store.get_json(f"lab/track/{spec.id}/disc.json", None)
        if not isinstance(js, dict) or js.get("promising") is not True or js.get("id") != spec.id:
            return []
        names = js.get("promising_cells")
        if not isinstance(names, list) or not names:
            return []
        by = {V.cell_name(spec.id, *c): c for c in SP.variants(spec)}
        if not all(isinstance(n, str) and n in by for n in names):
            return []
        cells_js = js.get("cells")
        if not isinstance(cells_js, dict) or not all(isinstance(cells_js.get(n), dict) and cells_js[n].get("promising") is True for n in names):
            return []
        return [by[n] for n in dict.fromkeys(names)]
    except Exception:  # noqa: BLE001 — 읽기 실패는 유망 아님
        return []


def align_kr_returns(kr: pd.DataFrame, index: pd.DatetimeIndex) -> pd.DataFrame:
    """한국 일 수익을 미국 거래일 달력에 누적 가격으로 맞춘다 — 일 수익을 그대로 reindex하지 않는다.
    미국 휴장·한국 개장일의 수익은 다음 미국 거래일에 복리로 합쳐지고, 한국 휴장·미국 개장일은 가격 유지(수익 0).
    한국 자료의 첫 값 앞·마지막 값 뒤는 NaN(없는 자료를 만들어 내지 않음)."""
    kr = kr.sort_index()
    kr = kr[~kr.index.duplicated(keep="last")].astype(float)
    cum = (1.0 + kr).cumprod().ffill()                       # 한국 자체 결측일은 직전 가격 유지
    union = cum.index.union(index)
    lvl = cum.reindex(union).ffill().reindex(index)
    out = lvl / lvl.shift(1) - 1.0
    for c in kr.columns:
        first, last = kr[c].first_valid_index(), kr[c].last_valid_index()
        if first is None:
            out[c] = np.nan
            continue
        out.loc[(out.index > last), c] = np.nan
        out.loc[(out.index < first), c] = np.nan
        if len(out) and first <= out.index[0] <= last:       # 구간 첫날: 그날 한국 수익(없으면 0)
            v = kr[c].get(out.index[0], np.nan)
            out.iloc[0, out.columns.get_loc(c)] = float(v) if np.isfinite(v) else 0.0
    return out


def align_kr_dividends(kd: pd.DataFrame, index: pd.DatetimeIndex) -> pd.DataFrame:
    """한국 배당률을 미국 거래일에 맞춘다 — 미국 휴장일에 있던 배당은 다음 미국 거래일에 합산한다."""
    kd = kd.sort_index()
    kd = kd[~kd.index.duplicated(keep="last")].astype(float).fillna(0.0)
    cum = kd.cumsum()
    union = cum.index.union(index)
    lvl = cum.reindex(union).ffill().fillna(0.0).reindex(index)
    out = lvl.diff()
    out.iloc[0] = kd.reindex([index[0]]).fillna(0.0).iloc[0] if len(index) else out.iloc[0]
    return out.fillna(0.0)


def _join_korea(spec, conn, store, rets, div):
    """한국 자산 일 수익·배당표를 미국 표에 붙인다 → (rets, div, 못 읽은 것 목록). 목록이 비어 있지 않으면 자료 대기.
    kr_load(conn, store) → (수익표, 배당률표, 못 읽은 이름 목록). 표가 없음·빈 표·정렬 뒤 값 없는 열·열 겹침·배당 열 없음은 모두 못 읽음."""
    if spec.kr_load is None:
        return rets, div, ["한국 자료 읽기 없음"]
    try:
        got = spec.kr_load(conn, store)
        kr, kdiv, kr_missing = got if len(got) == 3 else (got[0], None, got[-1])
    except Exception as e:  # noqa: BLE001
        return rets, div, [f"한국 자료 읽기 실패({type(e).__name__})"]
    bad = list(kr_missing or [])
    if bad:
        return rets, div, bad
    if not isinstance(kr, pd.DataFrame) or not len(kr.columns):
        return rets, div, ["한국 자료 없음"]
    if any(c in rets.columns for c in kr.columns):
        return rets, div, ["한국 자료 열 겹침"]
    al = align_kr_returns(kr, rets.index)
    dead =[c for c in al.columns if not np.isfinite(al[c].to_numpy(dtype=float)).any()]
    if dead:
        return rets, div, [f"한국 자료 값 없음 {len(dead)}열"]
    if not isinstance(kdiv, pd.DataFrame) or any(c not in kdiv.columns for c in kr.columns):
        return rets, div, ["한국 배당 자료 없음"]
    kd = align_kr_dividends(kdiv[list(kr.columns)], rets.index)
    return rets.join(al), (div.join(kd) if len(div.columns) else kd), []


def _oos(conn, store, spec, sha, out, log) -> int:
    from quant.kr import oneshot
    cells = _promising_cells(store, spec)
    if not cells:
        log(f"{spec.id}: 유망 판 없음(탐색 기록 없음·읽기 실패·형식 오류 포함) → 잠그지 않고 돌리지 않음")
        _write(out, f"track-{spec.id}-oos", f"# {spec.id} 확인\n\n유망 아님 — 잠그지 않음, 돌리지 않음\n", {"id": spec.id, "status": "유망 아님", "pass": False})
        return 0
    rets, fx, div, meta, missing, extra = _load(conn, store, spec)
    kr_missing, rets_kr, div_kr = [], None, None
    if spec.korea:                                    # 한국 열은 한국 확인(oos_kr) 표에만 — 미국 그릇·ETF 판 표에는 섞지 않는다
        rets_kr, div_kr, kr_missing = _join_korea(spec, conn, store, rets, div)
    if missing or kr_missing:
        missing = sorted(dict.fromkeys(missing))
        kr_missing = sorted(dict.fromkeys(kr_missing))
        pub = missing + ([f"한국 자료 {len(kr_missing)}개"] if kr_missing else [])   # 한국 쪽 이름은 공개 산출물에 쓰지 않는다
        log(f"{spec.id}: {WAIT} — 없는 자료 {len(pub)}개 → 잠그지 않음")
        if kr_missing:
            try:
                store.put_json(f"lab/track/{spec.id}/oos_wait.json", {"id": spec.id, "kr_missing": kr_missing})   # 이름은 R2에만
            except Exception:  # noqa: BLE001
                pass
        _write(out, f"track-{spec.id}-oos", f"# {spec.id} 확인\n\n{WAIT}: {', '.join(pub)}\n", {"id": spec.id, "status": WAIT, "missing": pub, "pass": False})
        return 0
    reason = os.environ.get("TK_RERUN") or None
    dv = _data_version(meta)
    oneshot.acquire(conn, f"{spec.id}_OOS", plan=None, period="oos_us", sha=sha, data_version=dv, reason=reason)   # 계산 전에 잠근다
    reg = DbRegistry(conn)
    score_data = {"rets": rets, "fx": fx, "div": div, **extra}
    score_kr = {**score_data, "rets": rets_kr, "div": div_kr} if spec.korea else None
    etf_book, etf_cols = _etf_rets(spec, rets) if spec.etf_map else (None, set())
    etf_book_kr = _etf_rets(spec, rets_kr)[0] if spec.korea and spec.etf_map else None
    base = {k: v[0] for k, v in spec.knobs.items()}
    res, lines = {}, []
    for cell in cells:
        name = V.cell_name(spec.id, *cell)
        row = {}

        def run_one(tag, period, book, stage, cols, sd=score_data, dv_=div):
            if book is None:
                return float("nan"), None, WAIT
            table, err = _safe_table(spec, book, fx, dv_, sd, stage, cell, base, etf_cols=cols)
            mean = V.train_mean(table)
            reg.add(Experiment(f"{spec.id}_OOS_{tag}_{cell[0]}_{cell[1] or 'rule'}", spec.hypothesis, {"id": spec.id, "knobs": base, "rerun_reason": reason},
                               period, dv, sha, {"mean": _n(mean), "n_windows": len(table), "error": err}, False))
            return mean, table, err
        us_bowl, t_bowl, _ = run_one("US_BOWL", "oos_us", rets, "oos_us", set())
        us_etf, t_etf, e_etf = (run_one("US_ETF", "oos_us", etf_book, "oos_us", etf_cols) if spec.etf_map else (float("nan"), None, None))
        kr_m = float("nan")
        if spec.korea:
            kr_m, _, _ = run_one("KR", "oos_kr", etf_book_kr if etf_book_kr is not None else rets_kr, "oos_kr", etf_cols, score_kr, div_kr)
        ok = V.judge_pass({"knobs": len(spec.knobs), "etf": bool(spec.etf_map), "korea": spec.korea}, True, us_bowl, us_etf, kr_m)
        res[name] = {"us_bowl": _n(us_bowl), "us_etf": _n(us_etf), "kr": _n(kr_m), "pass": ok,
                     "report": {k: _n(v) if k not in ("n", "wins", "worst_year") else v for k, v in V.report(t_bowl).items()}}
        lines.append(f"- {name}: 미국 그릇 판 {_pct(us_bowl)} · 미국 ETF 판 {_pct(us_etf)} · 한국 {_pct(kr_m)} · 통과 {'예' if ok else '아니오'}")
    passed = any(r["pass"] for r in res.values())
    js = {"id": spec.id, "sha": sha, "cells": res, "pass": passed, "rerun": bool(reason)}
    store.put_json(f"lab/track/{spec.id}/oos.json", js)
    _write(out, f"track-{spec.id}-oos", f"# {spec.id} 확인(한 번만 잼)\n\n" + "\n".join(lines) + f"\n\n통과 {'예' if passed else '아니오'}\n", js)
    log(f"{spec.id} 확인: 통과 {'예' if passed else '아니오'}")
    return 0


def run(conn, store, ids, stage, sha, out, log=print) -> int:
    """종료 코드: 0 정상(자료 대기·유망 아님 포함), 1 DB 없음(탐색), 2 모르는 TK id. 확인에서 DB 없음·잠김은 SystemExit(oneshot.acquire)."""
    wanted = sorted({str(i).strip() for i in (ids or []) if str(i).strip()})
    if not wanted or any(i not in SP.REGISTRY for i in wanted):
        log("모르는 TK id: " + ", ".join(wanted or ["(없음)"]))
        return 2
    if stage not in ("disc", "oos"):
        log(f"stage는 disc·oos: {stage!r}")
        return 2
    code = 0
    for i in wanted:
        spec = SP.REGISTRY[i]
        code = max(code, (_disc if stage == "disc" else _oos)(conn, store, spec, sha, out, log))
    return code
