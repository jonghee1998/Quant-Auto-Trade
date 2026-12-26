"""새 기준 트랙 테스트 실행기(규칙 8 (14)·(16)): lab-kr ids=TK_… period=dev(탐색)/valid(확인).

stage 'disc'(탐색): 판 + 판마다의 이웃을 모두 돌려 실행마다 장부에 한 줄(period 'disc') → R2 lab/track/<id>/disc.json.
stage 'oos'(확인): disc.json에서 유망 판만 → 자료가 다 있고 빈 날·잘린 달력·한국 원본 구멍이 없는지 확인(규칙 8 (24)) → '<id>_OOS' 잠금 → 미국(그릇·ETF)·한국 확인 → R2 lab/track/<id>/oos.json.
모름(파일 없음·읽기 예외·형식 오류·자료 대기)은 늘 실패 쪽 — 잠그지도 돌리지도 않는다. 공개 로그·md에는 수익률·비율·건수·날짜·지수 이름만.
판 하나가 수십 분이라 그사이 DB가 놀던 연결을 끊는다: 자료 읽기 전·잠금 직전·장부 쓰기 직전마다 연결을 다시 열고, 탐색은 판이 끝날 때마다 disc.json을 저장한다(규칙 8 (21)).
관문·판 합치기·예측 저장은 코드 지문(code, codekey.py)이 같을 때만 이어 쓰고, 장부·잠금 줄에는 커밋 sha를 적는다(규칙 8 (22)).
탐색의 계산 오류는 '유망 아님'으로 숨기지 않는다: 장부·disc.json에 종류를 적고 complete False·종료 코드 3(규칙 8 (23)).
확인도 계산 오류·모자란 구간을 '탈락'으로 숨기지 않는다: oos.json에 판마다 errors·windows·status를 적고 '측정 실패'나 오류가 있으면 종료 코드 3, 잠금은 그대로(규칙 8 (25)).
"""
from __future__ import annotations

import dataclasses as _dc
import datetime as _dt
import hashlib
import json
import math
import os
import time
from pathlib import Path

import numpy as np
import pandas as pd

from quant.lab.household import Costs5
from quant.lab.registry import DbRegistry, Experiment
from quant.lab.track import book as B
from quant.lab.track import cache as CA
from quant.lab.track import data as TD
from quant.lab.track import report as RP
from quant.lab.track import rules as R
from quant.lab.track import schedule as SC
from quant.lab.track import scores_etc as ETC
from quant.lab.track import spec as SP
from quant.lab.track import verdict as V
from quant.lab.track import windows3 as W3

DOC_TRIALS = 678            # 문서(LAB_RESULTS) 기준 누적 시도 — DB가 이보다 적게 세어도 이 밑으로는 내리지 않는다
WAIT = "자료 대기"
CALC_ERROR = 3              # 종료 코드: 결과는 저장했지만 이번에 잰 판(관문은 테스트)에 계산 오류가 있거나(규칙 8 (23)) 확인이 '측정 실패'다(규칙 8 (25))
PASSED, LOST, UNMEASURED = "통과", "탈락", "측정 실패"      # 확인 결과의 상태(oos_status)
OOS_LABEL = {"": "미국 그릇 판", "etf": "미국 ETF 판", "kr": "한국"}      # 확인의 예측 저장 꼬리표 → 보여 줄 이름
NO_CUT = "관문 미통과(누수 관문)"      # 확인이 누수 관문(_cut_ok)에서 멈췄을 때의 상태
RETRY_WAITS = (5, 15)       # 연결 다시 열기·결과 저장: 실패하면 이 초만큼 쉬고 다시(모두 3번)


class SaveError(RuntimeError):
    """결과 저장(R2) 실패. 메시지에는 원래 예외의 종류만 있다(원문에는 저장소 주소가 들어 있을 수 있다)."""


def _retry(what, f, log):
    """f()를 3번까지. 실패는 예외 종류만 log에 남기고, 마지막 예외는 그대로 올린다."""
    for wait in (*RETRY_WAITS, None):
        try:
            return f()
        except Exception as e:  # noqa: BLE001
            log(f"{what} 실패({type(e).__name__})" + (" → 멈춤" if wait is None else f" → {wait}초 뒤 다시"))
            if wait is None:
                raise
        time.sleep(wait)


def _reopen(conn, log, connector=None):
    """긴 계산 뒤 쓸 새 DB 연결. conn이 None이면 접속하지 않고 None(DB 없이 도는 실행이 몰래 접속하지 않게). connector = 접속 함수(추세선 돌파 확인만 준다)."""
    if conn is None:
        return None

    def fresh():
        from quant.kr import run as KR
        return KR.fresh_conn(conn) if connector is None else KR.fresh_conn(conn, connector=connector)
    return _retry("DB 연결 다시 열기", fresh, log)


def _save(store, key, js, log, failed):
    """결과 json 저장(3번까지). 끝내 실패하면 failed 문구를 log에 남기고 SaveError — 성공으로 치지 않는다."""
    try:
        return _retry("결과 저장", lambda: store.put_json(key, js), log)
    except Exception as e:  # noqa: BLE001 — 종류만 남기고 원문은 버린다
        kind = type(e).__name__
    log(f"{failed}({kind})")
    raise SaveError(f"결과 저장 실패({kind})")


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


class _Lazy:
    """해마다 모델: 처음 쓸 때만 학습한다(캐시가 있으면 학습하지 않음)."""

    def __init__(self, f):
        self.f, self.done, self.v = f, False, None

    def get(self):
        if not self.done:
            self.v, self.done = self.f(), True
        return self.v


def _models(spec, score_data, rebal, train, knobs):
    """해마다 재학습할 모델 {예측 해: _Lazy}. 재학습이 없는 룰(또는 fit 없음)은 None.
    fit(train_data, knobs, ctx): train_data는 score_data의 모든 표를 학습 끝 날(tr_e)에서 자른 사전(모델이 스스로 자르지 않음)."""
    if train is None or spec.fit is None:
        return None
    rets = score_data["rets"]
    fs = spec.feature_start(score_data) if spec.feature_start is not None else None
    h = 1 if rebal == "M" else 3
    out = {}
    for tr_s, tr_e, pr_s, _ in SC.train_slices(rets.index, train, h, fs):
        ctx = {"rebal": rebal, "h": h, "train": train, "feature_start": fs, "tr_s": tr_s, "tr_e": tr_e}
        out[int(pr_s.year)] = _Lazy(lambda ctx=ctx, tr_e=tr_e: spec.fit({k: _cut_at(v, tr_e) for k, v in score_data.items()}, knobs, ctx))
    return out


def _is_etc(spec) -> bool:
    return getattr(spec.score, "__wrapped__", spec.score) is ETC.score


def _model_years(spec, score_data, cell, knobs):
    """이 판이 해마다 학습한 모델의 예측 해(정렬 목록). 학습 없는 판은 []. 학습하지 않고 계산 — ETC_5가 재료 구간을 맞추는 데 쓴다."""
    m = _models(spec, score_data, cell[0], cell[1], knobs)
    return sorted(m) if m else []


def _etc_wait_cells(store, spec, cells, stage, tags=("",)):
    """ETC_5 같은 합치기 테스트의 판 중 재료 결과·예측 저장(꼬리표마다)을 못 읽는 판(자료 대기). 다른 테스트는 []."""
    if not _is_etc(spec):
        return []
    out = []
    for c in cells:
        try:
            infos = ETC.ingredient_infos(store, c, stage, tags[0])
            have = ETC.eligible_years(infos)
            need = set()
            for y in W3.start_years(stage, spec.first_year):          # _table이 실제로 읽는 해: 시작해 앞 해 12월부터 구간 끝해까지
                span = range(y - 1, y + R.WINDOW_YEARS)
                if all(k in have for k in span):
                    need.update(span)
            if not need:                                              # 두 재료가 함께 예측한 구간이 하나도 없으면 빈 결과로 끝나므로 자료 대기
                raise ETC.IngredientWait("쓸 수 있는 구간 없음")
            for tag in tags:
                ETC.check_predictions(store, c, stage, tag, need)
        except ETC.IngredientWait:
            out.append(c)
    return out


def _etc_tags(spec):
    """확인에서 이 테스트가 읽을 예측 저장 꼬리표: 미국 그릇('') + ETF 판('etf') + 한국('kr')."""
    return ("",) + (("etf",) if spec.etf_map else ()) + (("kr",) if spec.korea else ())


def usable_years(years, have) -> list:
    """시작 해 y 가운데 첫날 점수(앞 해 12월)부터 구간 끝 해까지 모두 모델(재료 예측)이 있는 해만. have = 모델이 있는 해 집합, None이면 전부."""
    return list(years) if have is None else [y for y in years if all(k in have for k in range(y - 1, y + R.WINDOW_YEARS))]


def _have_years(spec, models, stage, cell, cache_ctx):
    """점수를 낼 수 있는 해 집합(usable_years의 have): 모델이 있으면 예측 해, ETC_5는 두 재료가 모두 예측한 해, 룰은 None(전부).
    ETC_5면 재료 예측 저장을 읽을 곳도 묶는다(ETC.bind)."""
    if cache_ctx and _is_etc(spec):
        return set(ETC.eligible_years(ETC.bind(cache_ctx[0], stage, cache_ctx[2], cell)))
    return None if models is None else set(models)


def _expected(spec, score_data, stage, cell, knobs, cache_ctx):
    """이 자료로 재야 하는 구간 수 → (수, None). 세다가 예외가 나면 (None, 종류) — _table과 같은 해 고르기를 쓴다."""
    try:
        have = _have_years(spec, _models(spec, score_data, cell[0], cell[1], knobs), stage, cell, cache_ctx)
        return len(usable_years(W3.start_years(stage, spec.first_year), have)), None
    except Exception as e:  # noqa: BLE001 — 종류만 남기고 원문은 버린다
        return None, type(e).__name__


def _table(spec, book_rets, fx, div, score_data, stage, cell, values, *, etf_cols=frozenset(), cache_ctx=None, cost_kw=None):
    """cache_ctx = (저장소, 코드 지문|자료 지문, 자료 꼬리표) — 있으면 해마다 결정일 점수를 저장·재사용한다(보유 목록을 받는 점수는 제외)."""
    rebal, train = cell
    models = _models(spec, score_data, rebal, train, values)
    years = usable_years(W3.start_years(stage, spec.first_year), _have_years(spec, models, stage, cell, cache_ctx))
    with_held = B.accepts_held(spec.score, 5, varargs=False)
    yc = CA.YearCache(cache_ctx[0], spec.id, cell, values, cache_ctx[1], cache_ctx[2]) if (cache_ctx and models is not None and not with_held) else None
    last = [None]

    def decide(d, held=()):
        y = int(d.year)
        if yc is not None:
            if last[0] is not None and last[0] != y:
                yc.flush(last[0])                     # 해가 바뀌면 앞 해를 저장 — 끊겨도 이어 돌 수 있게
            last[0] = y
            hit = yc.get(d)
            if hit is not None:
                return hit
        m = None if models is None else models[y].get()
        sc = spec.score(d, score_data, values, m, list(held)) if with_held else spec.score(d, score_data, values, m)
        if yc is not None:
            yc.put(d, sc)
        return sc
    try:
        return W3.table(book_rets, fx, div, years, decide, spec.n_e, spec.n_s, rebal, _kind_fn(spec, etf_cols),
                        us_calendar=(stage == "oos_us"), **(cost_kw or {}))      # cost_kw = 보고만 비용 검사(costs·fee_before·delay), 기본은 없음
    finally:
        if yc is not None:
            yc.flush()


def _safe_table(*a, **k):
    """실행 하나. 계산 오류는 삼키지 않고 기록하되 평균은 NaN(통과 아님)으로 — 오류 이름만 남긴다."""
    try:
        return _table(*a, **k), None
    except Exception as e:  # noqa: BLE001
        return [], f"{type(e).__name__}"


def fail_kind(table, err):
    """실행 하나의 계산 오류 종류(없으면 None): 예외가 났으면 그 이름, 구간 0개는 None(규칙 8 (14)의 '실패'이지 계산 오류가 아님),
    구간표에 유한한 diff가 없는 줄이 하나라도 있으면 'NotFinite'."""
    if err:
        return err
    return "NotFinite" if any(not isinstance(r, dict) or not V._num(r.get("diff")) for r in (table or [])) else None


def oos_status(plates) -> str:
    """확인 판 하나의 상태(규칙 8 (25)). plates = 필요한 꼬리표마다 (평균, 오류 종류|None[, 구간 부족]) — 구간 부족은 오류 없이 잰 구간이 기대보다 적음.
    ① 오류 없는 것 중 평균이 0 이하이거나 구간이 0개(기대도 0개)인 것이 있으면 '탈락' — 이미 진 것이 확실하므로 다른 것의 오류가 다시 잴 핑계가 되지 않는다.
    ② 아니면 오류·구간 부족이 하나라도 있으면 '측정 실패'(plates가 비어도). ③ 모두 > 0이면 '통과'."""
    ps = [(p[0], p[1], len(p) > 2 and bool(p[2])) for p in plates]
    if any(kind is None and (m <= 0 if V._num(m) else not short) for m, kind, short in ps):
        return LOST
    if not ps or any(kind is not None or short for _, kind, short in ps):
        return UNMEASURED
    return PASSED


def _safe_model_years(spec, score_data, cell, knobs):
    """_model_years를 예외 없이 → (예측 해 목록, 오류 종류|None). 오류면 목록은 [] — ETC_5의 cell_info가 빈 목록을 거부한다."""
    try:
        return _model_years(spec, score_data, cell, knobs), None
    except Exception as e:  # noqa: BLE001 — 종류만 남기고 원문은 버린다
        return [], type(e).__name__


def _cell_ok(c) -> bool:
    """disc.json의 판에 계산 오류가 없음이 확인됐나. 오류 키가 없는 옛 모양 판은 모름 → False."""
    return "error" in c and c["error"] is None and c.get("neighbor_errors") == {}


def _cell_errors(c) -> list[str]:
    """판의 계산 오류 문구 ['기본 ValueError', '이웃 2개 KeyError', …]. 오류가 적혀 있지 않으면 []."""
    nb = c.get("neighbor_errors")
    kinds = list(nb.values()) if isinstance(nb, dict) else []
    return ([f"기본 {c['error']}"] if c.get("error") is not None else []) + [f"이웃 {kinds.count(k)}개 {k}" for k in dict.fromkeys(kinds)]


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


def _etf_score_data(spec, rets, score_data):
    """확인의 실제 ETF 판 점수 자료(규칙 8 G): 수익 열은 ETF 수정 종가 수익 — 상장 전 기간은 같은 그릇(SPX는 켄 프렌치 시장) 수익을 이어 붙인다.
    spec.etf_lag_extra의 표(BE/ME)는 6개월 늦춘다(ETF 시대에는 6개월 늦게 알 수 있던 값만). 매매(장부) 자료는 _etf_rets(상장 전 NaN)가 따로 만든다.
    ETF 열이 없으면 None."""
    need = ["SPY", *spec.etf_map.values()]
    if any(t not in rets.columns for t in need):
        return None
    r = rets.copy()
    for col, t in [("SPX", "SPY"), *spec.etf_map.items()]:
        first = rets[t].first_valid_index()
        if first is None:
            return None
        pre = rets.index < first
        r[col] = rets[t].where(~pre, rets[col])
    sd = {**score_data, "rets": r}
    for name in spec.etf_lag_extra:
        t = score_data.get(name)
        if isinstance(t, (pd.DataFrame, pd.Series)) and isinstance(t.index, pd.DatetimeIndex):
            t = t.copy()
            t.index = t.index + pd.DateOffset(months=6)
            sd[name] = t
    return sd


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


def _gate_ok(store, spec, log, code) -> bool:
    """gated 스펙은 관문(TK_GATES)이 gates.json에 '통과'를 적은 경우에만 돈다. 없음·읽기 실패·형식 오류는 모름 → 돌지 않음."""
    if not spec.gated:
        return True
    try:
        js = store.get_json("lab/track/gates.json", None)
        t = ((js or {}).get("tests") or {}).get(spec.id) if isinstance(js, dict) else None
        ok = isinstance(t, dict) and t.get("pass") is True and isinstance(code, str) and bool(code) and js.get("sha") == code  # 관문이 잰 코드 지문(gates.json의 sha 자리)과 지금 돌릴 코드가 같을 때만
    except Exception:  # noqa: BLE001
        ok = False
    if not ok:
        log(f"{spec.id}: 관문 미통과(gates.json 없음·코드 지문 다름 포함) → 실행 안 함, 기록 없음")
    return ok


def _cut_ok(store, spec, log, code) -> bool:
    """확인(oos)만 보는 누수 관문(cutcheck): gates.json의 이 테스트에 cut.ok가 정확히 True이고, cut.ver가 지금 VERSION이며, 관문이 잰 코드 지문이 지금 코드와 같을 때만 True.
    gated가 False인 테스트도 예외가 아니다. 없음·읽기 예외·형식 오류는 모름 → False. 탐색은 보지 않는다."""
    from quant.lab.track import cutcheck as CC
    try:
        js = store.get_json("lab/track/gates.json", None)
        cut = js["tests"][spec.id]["cut"]
        ok = cut["ok"] is True and type(cut["ver"]) is int and cut["ver"] == CC.VERSION and isinstance(code, str) and bool(code) and js["sha"] == code
    except Exception:  # noqa: BLE001
        ok = False
    if not ok:
        log(f"{spec.id}: {NO_CUT}(기록 없음·검사 안 됨·코드 지문이나 검사 버전 다름 포함) → 잠그지 않음, 돌리지 않음, 기록 없음")
    return ok


def _clean(x):
    """JSON용 재귀 정리: 비유한 수는 None."""
    if isinstance(x, dict):
        return {str(k): _clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_clean(v) for v in x]
    if isinstance(x, (float, np.floating)):
        return float(x) if math.isfinite(x) else None
    if isinstance(x, np.integer):
        return int(x)
    return x


def _wrap_score(spec, fn, **kw):
    """spec.score를 fn(scores) → scores로 감싼 스펙(인자 수는 그대로: 5개 받으면 보유 목록도 넘김)."""
    inner = spec.score
    if B.accepts_held(inner, 5, varargs=False):
        def sc(d, data, knobs, model, held):
            return fn(inner(d, data, knobs, model, held))
    else:
        def sc(d, data, knobs, model):
            return fn(inner(d, data, knobs, model))
    sc.__wrapped__ = inner
    return _dc.replace(spec, score=sc, **kw)


def _pair_cell_name(pid, cell):
    """짝 상대 테스트 pid에서 내 판(rebal, train)과 맞는 판 이름. 상대가 룰(train 없음)이면 같은 rebal의 'rule' 판,
    상대에 내 train이 있으면 같은 train, 룰인 내가 ML 판을 짝으로 두면(맞는 판 없음) None. 상대가 등록돼 있지 않으면 같은 꼴로 이름만 만든다."""
    rebal, train = cell
    other = SP.REGISTRY.get(pid)
    if other is None:
        return V.cell_name(pid, rebal, train)
    if rebal not in other.rebal:
        return None
    if other.train is None:
        return V.cell_name(pid, rebal, None)
    return V.cell_name(pid, rebal, train) if train in other.train else None


def _fingerprint(sd) -> str:
    """점수·학습 자료(표 전부)의 지문 — 자료가 고쳐지면 달라진다(예측 저장·'@' 합치기의 키)."""
    h = hashlib.sha1()
    for k in sorted(sd):
        v = sd[k]
        h.update(str(k).encode())
        if isinstance(v, (pd.DataFrame, pd.Series)):
            h.update(str(list(v.columns) if isinstance(v, pd.DataFrame) else v.name).encode() + str(len(v)).encode())
            h.update(pd.util.hash_pandas_object(v, index=True).to_numpy().tobytes())
        else:
            h.update(repr(v).encode())
    return h.hexdigest()[:12]


def _equal_hold_spec(spec):
    """고루 들기 기준 스펙: 그릇 수만큼 칸, 점수는 늘 같은 순서(규칙 판)."""
    names = list(spec.equal_hold)
    return _dc.replace(spec, track="rule", n_e=len(names), n_s=0, fit=None, train=None,
                       score=lambda d, data, knobs, model: {"SPX": 0.0, **{a: 1.0 - i * 1e-6 for i, a in enumerate(names)}})


def _tax_matched(table, rets, fx, div, stage):
    """보고만: (vs_tax_matched, 오류 종류). 구간표가 비었거나 못 만들면 None — 예외는 종류만 남기고 삼킨다(판정·종료 코드에 안 씀)."""
    if not table:
        return None, None
    try:
        h = W3.harvest_bench(rets, fx, div, [r["year"] for r in table], us_calendar=(stage == "oos_us"))
        return RP.vs_tax_matched(table, h), None
    except Exception as e:  # noqa: BLE001
        return None, type(e).__name__


def _ro_cols(ro, rep=None) -> str:
    """결과 md 보고만 열: 세금 맞춘 기준 대비·고루 들기 대비 평균(수익률 차이), 비용 검사, 겹침 감안 DSR(rep = V.report 결과)·1985년 이후 평균. 모르면 '모름'. 판정에 안 씀."""
    ro = ro or {}
    rep = rep or {}
    def _f(x):
        return f"{x:.2f}" if isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) else "모름"
    s85 = ro.get("since1985")
    tail = (f" · 겹침 감안 DSR(보고만) {_f(rep.get('dsr_overlap'))}(문턱 {_f(rep.get('dsr_bar_overlap'))})"
            + " · 1985년 이후 평균(보고만) " + (f"{_pct(s85['mean'])}({s85['n']}구간)" if isinstance(s85, dict) and s85.get("mean") is not None else "모름"))
    def col(label, key):
        m = (ro.get(key) or {}).get("mean") if key in ro else None
        return f" · {label} " + (_pct(m) if m is not None else "모름")
    cc = ro.get("cost_checks")
    def cost(label, key):
        m = (cc.get(key) or {}).get("mean")
        return f"{label} " + (_pct(m) if m is not None else "모름")
    return (col("세금 맞춘 기준 대비(보고만)", "vs_tax_matched") + (col("고루 들기 대비(보고만)", "vs_equal_hold") if "vs_equal_hold" in ro else "")
            + (" · 비용 검사 평균 차이(보고만) " + " / ".join(cost(l, k) for l, k in (("비용 2배", "x2"), ("1975-05 전 0.50%", "pre1975"), ("5거래일 늦춤", "delay5"))) if isinstance(cc, dict) else "") + tail)


COST_BUDGET = 3.0          # 비용 검사 전체가 기본 실행 시간의 이 배수를 넘기면 남은 검사는 건너뛴다


def _cost_checks_on() -> bool:
    """env LAB_COST_CHECKS=0이면 끈다(180분 한도용). 그 밖의 값·없음은 켬."""
    return os.environ.get("LAB_COST_CHECKS", "").strip() != "0"


def _cost_stat(tbl, err, base_years):
    """보고만: 다시 돌린 구간표 → {'mean','nw_t'}(전략−기준 구간 평균 차이). 오류·유한하지 않은 줄·기본보다 모자란 구간이면 None."""
    if err or fail_kind(tbl, err) is not None:
        return None
    d = RP.diffs_by_year(tbl)
    if not d or set(d) != set(base_years):
        return None
    return {"mean": float(sum(d.values()) / len(d)), "nw_t": RP.newey_west_t(list(d.values()))}


def _cost_checks(spec, rets, fx, div, score_data, stage, cell, base, table, *, etf_cols=frozenset(), cache_ctx=None, base_sec=None):
    """보고만(판정·장부에 안 씀): 비용 2배 · 1975-05 앞 체결 편도 0.50% · 체결 5거래일 늦춤을 다시 돌린 (전략−기준) 평균 차이.
    기준은 bench_window 그대로(같은 비용 조건의 같은 계좌). → (cost_checks|None, 오류 종류). 꺼져 있으면 (None, {}).
    못 만든 항목은 None. 시간: 시작 뒤 base_sec×COST_BUDGET을 넘기면 남은 검사는 하지 않는다(오류 'TimeBudget')."""
    if not _cost_checks_on():
        return None, {}
    base_years = RP.diffs_by_year(table)
    out, errs = {"x2": None, "pre1975": None, "delay5": None}, {}
    plan = (("x2", {"costs": Costs5().scaled(2)}),
            ("pre1975", {"fee_before": (B.PRE1975_CUTOFF, B.PRE1975_FEE)}),
            ("delay5", {"delay": 5}))
    t0 = time.monotonic()
    for key, kw in plan:
        if key == "pre1975" and (not base_years or min(base_years) >= 1975):
            continue                                   # 첫 구간 시작이 1975년 이후면 pre1975는 None(지시)
        if not base_years:
            break
        if base_sec is not None and time.monotonic() - t0 > COST_BUDGET * base_sec:
            errs[f"cost_{key}"] = "TimeBudget"
            continue
        try:
            tbl, err = _safe_table(spec, rets, fx, div, score_data, stage, cell, base, etf_cols=etf_cols, cache_ctx=cache_ctx, cost_kw=kw)
            out[key] = _cost_stat(tbl, err, base_years)
            if out[key] is None:
                errs[f"cost_{key}"] = fail_kind(tbl, err) or "Short"
        except Exception as e:  # noqa: BLE001 — 보고만: 종류만 남기고 삼킨다
            errs[f"cost_{key}"] = type(e).__name__
    return out, errs


def _report_only(conn, store, spec, rets, fx, div, score_data, cell, base, table, name, *, cache_ctx=None, base_sec=None) -> dict:
    """보고만 항목(규칙 8 H) — 장부에 줄을 남기지 않는다. 못 만든 것은 None(판정에 안 씀)."""
    no_drop = eq = None
    errors = {}
    tm, tm_err = _tax_matched(table, rets, fx, div, "disc")
    errors["tax_matched"] = tm_err
    if spec.drop_col:
        def drop(sc):
            return {a: (float("nan") if a == spec.drop_col else v) for a, v in sc.items()}
        no_drop, err = _safe_table(_wrap_score(spec, drop), rets, fx, div, score_data, "disc", cell, base,
                                   cache_ctx=((store, "", "") if _is_etc(spec) else None))     # ETC_5는 재료 예측을 읽어야 하므로 저장소를 알려 준다(자체 저장은 없음)
        errors["no_drop"] = fail_kind(no_drop, err)
    if spec.equal_hold:
        eq_spec = _equal_hold_spec(spec)
        eq, err = _safe_table(eq_spec,rets, fx, div, score_data, "disc", (cell[0], None), base)
        errors["equal_hold"] = fail_kind(eq, err)
    mine = RP.diffs_by_year(table)
    pairs, means = {}, {}
    for pid in spec.pair_with:
        try:
            other = _pair_cell_name(pid, cell)
            js = store.get_json(f"lab/track/{pid}/disc.json", None)
            if other is None or not isinstance(js, dict) or js.get("id") != pid:
                raise KeyError(pid)
            w = {int(k): float(v) for k, v in js["cells"][other]["windows"].items() if v is not None}
            pairs[pid] = RP.paired(mine, w)
            ys = set(mine) & set(w)
            means[pid] = sum(w[y] for y in ys) / len(ys) if ys else None
        except Exception:  # noqa: BLE001 — 상대 결과가 없거나 틀리면 모름
            pairs[pid] = None
    good = [k for k, v in pairs.items() if v and means.get(k) is not None]
    if len(spec.pair_with) > 1 and good:                  # 'ETC_5 − 세 재료 중 최고': 같은 시작 해에서 평균이 가장 높은 재료와 비교
        b = max(good, key=lambda k: means[k])
        pairs["best"] = {**pairs[b], "id": b}
    ex = RP.extras(table, no_drop=no_drop, equal_hold=eq, pair=pairs if spec.pair_with else None, tax_matched=tm)
    ex["badges"] = RP.badges(spec.badges, ex)
    cc, cc_errs = _cost_checks(spec, rets, fx, div, score_data, "disc", cell, base, table, cache_ctx=cache_ctx, base_sec=base_sec)
    if cc is not None:
        ex["cost_checks"] = cc
        errors.update(cc_errs)
    ex["errors"] = {k: v for k, v in errors.items() if v is not None}      # 보고만이라 판정·complete·종료 코드에는 쓰지 않는다
    return _clean(ex)


def _read_disc(store, spec):
    """기존 disc.json의 cells(이번에 다시 재지 않는 판은 이어 쓴다). 없으면 {}, 읽기 예외는 그대로 올린다(모르면 돌지 않음)."""
    js = store.get_json(f"lab/track/{spec.id}/disc.json", None)
    if isinstance(js, dict) and js.get("id") == spec.id and isinstance(js.get("cells"), dict):
        by = {V.cell_name(spec.id, *c) for c in SP.variants(spec)}
        return {k: v for k, v in js["cells"].items() if k in by and isinstance(v, dict)}
    return {}


def _at(sid, cell) -> str:
    """판 하나만 돌리는 ids 표기 '<id>@<rebal>_<train|rule>'."""
    return f"{sid}@{cell[0]}_{cell[1] or 'rule'}"


def _disc(conn, store, spec, sha, code, out, log, only, todo) -> int:
    """only = 이번에 돌릴 판 집합(None이면 전부). todo = 이 실행 전체(여러 id)가 요청한 판 표기 목록 — 저장에 성공한 판만 여기서 뺀다."""
    if conn is None:
        log(f"{spec.id}: DB 연결 없음 → 실행 안 함(모든 시도는 장부에 기록돼야 한다)")
        return 1
    if not _gate_ok(store, spec, log, code):
        _write(out, f"track-{spec.id}-disc", f"# {spec.id} 탐색\n\n관문 미통과 — 실행 안 함\n", {"id": spec.id, "status": "관문 미통과"})
        return 0
    try:                                              # 판마다 저장하므로 '@' 없는 실행도 옛 판을 읽어 둔다 — 안 그러면 첫 판 저장이 옛 판을 모두 덮는다
        old = _read_disc(store, spec)
    except Exception as e:  # noqa: BLE001
        log(f"{spec.id}: 기존 disc.json 읽기 실패({type(e).__name__}) → 실행 안 함, 기록 없음")
        return 0
    conn = _reopen(conn, log)                         # 앞 id의 긴 계산 동안 끊겼으면 원/달러 읽기가 거짓 '자료 대기'가 된다
    rets, fx, div, meta, missing, extra = _load(conn, store, spec)
    if missing:
        log(f"{spec.id}: {WAIT} — 없는 자료 {len(missing)}개({', '.join(missing)}) → 기록 없음")
        _write(out, f"track-{spec.id}-disc", f"# {spec.id} 탐색\n\n{WAIT}: {', '.join(missing)}\n", {"id": spec.id, "status": WAIT, "missing": missing})
        return 0
    prior = _prior_trials(conn)                       # 실행 전에 한 번만 읽는다 — 기록 뒤 다시 세지 않음
    all_cells = SP.variants(spec)
    cells = [c for c in all_cells if only is None or c in only]
    waiting = _etc_wait_cells(store, spec, cells, "disc")        # 재료 예측이 없는 판 = 자료 대기: 기록 0·합치지 않음(다음에 다시 돌 수 있게)
    if waiting:
        names = [V.cell_name(spec.id, *c) for c in waiting]
        log(f"{spec.id}: {WAIT} — 재료 예측 없는 판 {len(waiting)}개 → 기록 없음")
        cells = [c for c in cells if c not in waiting]
        if not cells:
            _write(out, f"track-{spec.id}-disc", f"# {spec.id} 탐색\n\n{WAIT}: 재료 예측 없음 — {', '.join(names)}\n", {"id": spec.id, "status": WAIT, "waiting_cells": names})
            return 0
    n_trials = V.trial_count(len(cells), sum(len(SP.neighbors(spec, c)) for c in cells), prior)
    dv = _data_version(meta)
    score_data = {"rets": rets, "fx": fx, "div": div, **extra}
    fp = _fingerprint(score_data)
    ident = {"sha": code, "knobs": CA.knob_hash(spec.knobs), "data": f"{dv}|{fp}"}
    old = {k: v for k, v in old.items() if v.get("ident") == ident}      # 코드·조절값·자료가 다른 옛 판은 이어 쓰지 않는다(다시 돌려야 함)
    log(f"{spec.id}: 이번 실행 ident {json.dumps(ident)}")       # 저장 log 전에 끊기면 disc.json의 판이 이번 실행 것인지 이 값과 대조한다(docs/LAB_RUN.md)
    base = {k: v[0] for k, v in spec.knobs.items()}
    res, lines = {}, []

    def save(cell, name):
        """지금까지 모인 판(이번에 아직 다시 재지 않은 같은 ident의 옛 판 + 이번에 끝낸 판)을 disc.json에 저장하고 그 내용을 돌려준다."""
        merged = {**old, **res}
        complete = all(V.cell_name(spec.id, *c) in merged for c in all_cells) and all(_cell_ok(c) for c in merged.values())      # 계산 오류가 있거나 모르는 판이 섞이면 확정하지 않는다
        prom = [V.cell_name(spec.id, *c) for c in all_cells if V.cell_name(spec.id, *c) in merged and merged[V.cell_name(spec.id, *c)].get("promising") is True]
        # 테스트 전체 'promising'은 모든 판이 계산 오류 없이 모였을 때만 확정 — 아니면 False(확인 단계는 잠그지 않음)
        js = {"id": spec.id, "sha": sha, "code": code, "prior_trials": prior, "n_trials": n_trials, "cells": merged, "promising_cells": prom,
              "complete": complete, "promising": bool(prom) and complete}
        _save(store, f"lab/track/{spec.id}/disc.json", js, log, f"{name}: 장부는 썼으나 저장 실패, 다시 돌리면 줄이 또 쌓임")
        todo.remove(_at(spec.id, cell))                    # 자료 대기로 못 잰 판(앞 id 포함)과 아직 시작하지 않은 뒤 id의 판은 그대로 남는다
        log(f"{name}: 저장 완료 · " + (f"남은 판 {len(todo)}개(끊기면 ids에 이 목록만): {','.join(todo)}" if todo else "남은 판 없음"))
        return js
    for cell in cells:
        name = V.cell_name(spec.id, *cell)
        t_cell = time.monotonic()

        pending, waited = [], []

        def run_one(rec_name, values, extra, years_err=None):
            """years_err = 모델 해 계산의 오류 종류(기본 실행만) — 점수 계산에 오류가 없을 때만 이 실행의 오류로 적는다."""
            table, err = _safe_table(spec, rets, fx, div, score_data, "disc", cell, values, cache_ctx=(store, f"{code}|{ident['data']}", ""))
            if err == "IngredientWait":                    # 재료 예측이 중간에 모자람 → 이 판은 기록하지 않는다(자료 대기)
                waited.append(rec_name)
            err = fail_kind(table, err) or years_err
            mean = V.train_mean(table)
            rep = V.report(table, n_trials=n_trials)
            pending.append(Experiment(rec_name, spec.hypothesis, {"id": spec.id, "rebal": cell[0], "train": cell[1] or "rule", "knobs": values, **extra},
                                      "disc", dv, sha, {"mean": _n(mean), "n_windows": len(table), "wins": rep["wins"], "error": err}, False))
            return mean, rep, err, table
        model_years, years_err = _safe_model_years(spec, score_data, cell, base)      # 장부 줄(pending)을 만들기 전에 — 장부와 disc.json의 오류가 같게
        t_base = time.monotonic()
        mean, rep, err, tbl = run_one(name, base, {}, years_err)
        base_sec = time.monotonic() - t_base                 # 기본 실행 시간 — 보고만 비용 검사의 시간 한도 기준
        nb, nb_err = {}, {}
        for item, nm in zip(SP.neighbors(spec, cell), V.neighbor_names(name, spec.knobs)):
            if waited:
                break
            m, _, kind, _ = run_one(nm, item["values"], {"neighbor": f"{item['knob']}_{item['side']}"})
            nb[nm] = m
            if kind is not None:
                nb_err[nm] = kind
        if waited:
            waiting.append(cell)
            log(f"{name}: {WAIT} — 재료 예측 모자람 → 기록 없음")
            continue
        promising = V.is_promising(mean, list(nb.values()))
        ro = _report_only(conn, store, spec, rets, fx, div, score_data, cell, base, tbl, name,
                          cache_ctx=(store, f"{code}|{ident['data']}", ""), base_sec=base_sec)
        done = {"ident": ident, "mean": _n(mean), "neighbors": {k: _n(v) for k, v in nb.items()}, "promising": promising, "error": err, "neighbor_errors": nb_err,
                "report": {k: _n(v) if k not in ("n", "wins", "worst_year") else v for k, v in rep.items()},
                "model_years": model_years,
                "windows": {str(y): _n(v) for y, v in RP.diffs_by_year(tbl).items()}, "report_only": ro,
                "elapsed_sec": round(time.monotonic() - t_cell, 1)}          # 판 하나(기본 + 이웃 + 보고만) 걸린 시간 — 150분 관문의 실제 값과 견주는 용도
        # 계산이 모두 끝난 뒤: 새 연결 → 장부 → 곧바로 저장(사이에 긴 계산을 두지 않는다). 연결을 끝내 못 열면 이 판은 장부·disc.json 어디에도 없다.
        # 장부 쓰기는 다시 시도하지 않는다 — 몇 줄만 쓰고 실패하면 다시 돌릴 때 시도 수가 많아지는 쪽(보수적)이라 그대로 둔다.
        conn = _reopen(conn, log)
        reg = DbRegistry(conn)
        for e in pending:                                  # 판이 끝까지 돌았을 때만 장부에 쓴다
            reg.add(e)
        res[name] = done
        js = save(cell, name)
        lines.append(f"- {name}: 평균 차이 {_pct(mean)} · 구간 {rep['n']}개 중 {rep['wins']}개 이김 · 이웃 {len(nb)}개 중 {sum(1 for v in nb.values() if V._pos(v))}개 > 0 · 유망 {'예' if promising else '아니오'}"
                     + (f" · 겹침 감안 t {ro['nw_t']:.2f}" if ro.get("nw_t") is not None else "") + (f" · 딱지 {', '.join(ro['badges'])}" if ro.get("badges") else "") + _ro_cols(ro, rep)
                     + (f" · 계산 오류({err})" if err is not None else "") + (f" · 이웃 계산 오류 {len(nb_err)}개" if nb_err else "")
                     + (f" · 보고만 계산 오류({', '.join(f'{k}: {v}' for k, v in ro['errors'].items())})" if ro.get("errors") else ""))
    if not res:                                        # 모든 판이 자료 대기 — disc.json을 건드리지 않는다
        names = [V.cell_name(spec.id, *c) for c in waiting]
        _write(out, f"track-{spec.id}-disc", f"# {spec.id} 탐색\n\n{WAIT}: 재료 예측 없음 — {', '.join(names)}\n", {"id": spec.id, "status": WAIT, "waiting_cells": names})
        return 0
    merged, prom, complete = js["cells"], js["promising_cells"], js["complete"]      # 마지막에 끝낸 판의 저장본이 곧 마지막 저장본(뒤에 못 잰 판이 있어도 내용이 같다)
    bad = [(c, _cell_errors(merged[n])) for c in all_cells if (n := V.cell_name(spec.id, *c)) in merged]      # 이전 실행에서 남은 오류 판도 함께 알린다
    bad = [f"{_at(spec.id, c)}({' · '.join(es)})" for c, es in bad if es]
    bad_line = f"{spec.id}: 계산 오류 판 {len(bad)}개 — {', '.join(bad)}" if bad else ""
    md = (f"# {spec.id} 탐색(1999-12-31 안에 끝나는 구간)\n\n기록 {n_trials - prior}줄(판 {len(cells)} + 이웃 {n_trials - prior - len(cells)}) · 시도 수 n = {n_trials}(누적 {prior} 포함)\n\n"
          + "\n".join(lines) + f"\n\n유망 판 {len(prom)}개 · 판 {len(merged)}/{len(all_cells)}개 모임\n" + (f"\n{bad_line}\n" if bad else "")
          + (f"\n{WAIT}(재료 예측 없음, 기록 없음): {', '.join(V.cell_name(spec.id, *c) for c in waiting)}\n" if waiting else ""))
    _write(out, f"track-{spec.id}-disc", md, js)
    if bad:
        log(bad_line)
    state = "완료" if complete else f"{len(merged)}/{len(all_cells)}" + ("(계산 오류이거나 오류 기록이 없는 판 있음 — 확정 아님)" if len(merged) == len(all_cells) else "")
    log(f"{spec.id} 탐색: 판 {len(cells)}개, 유망 {len(prom)}개, n={n_trials}, 판 모임 {state}")
    return 0 if all(_cell_ok(c) for c in res.values()) else CALC_ERROR      # 이번에 잰 판만 본다(결과는 이미 저장됨)


def _promising_cells(store, spec) -> list[tuple]:
    """disc.json에서 유망 판(이 스펙의 판 이름과 맞는 것만). 없음·읽기 예외·형식 오류·판이 다 모이지 않음은 []."""
    try:
        js = store.get_json(f"lab/track/{spec.id}/disc.json", None)
        if not isinstance(js, dict) or js.get("promising") is not True or js.get("id") != spec.id or js.get("complete", True) is not True:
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


def _period(stage, first_year):
    """이 단계의 구간들이 쓰는 기간 (첫 시작 해 1월 1일, 마지막 구간 끝 해 12월 31일). 시작 해가 없으면 None."""
    ys = W3.start_years(stage, first_year)
    return (pd.Timestamp(ys[0], 1, 1), pd.Timestamp(ys[-1] + R.WINDOW_YEARS - 1, 12, 31)) if ys else None


def _finite_mask(s: pd.Series) -> np.ndarray:
    return np.isfinite(pd.to_numeric(s, errors="coerce").to_numpy(dtype=float))


def data_gaps(book, cols, first_year, stage) -> list[str]:
    """장부 수익표에서 확인 구간 안의 빈 날(NaN·inf) → ['이름(빈 날 N일)', …](없으면 []). cols = {열 이름: 보여 줄 이름}.
    SPX는 기간 안 모든 날, 다른 열은 표에서 처음 유한한 날(상장)부터 기간 끝까지 본다. 유한 값이 없거나 표에 없는 열은 '이름(값 없음)'.
    수익률 값은 돌려주지 않는다."""
    per = _period(stage, first_year)
    if per is None:
        return []
    inside = np.asarray((book.index >= per[0]) & (book.index <= per[1]))
    if not inside.any():
        return ["구간 날짜 없음"]
    out = []
    for c, label in cols.items():
        ok = _finite_mask(book[c]) if c in book.columns else np.zeros(len(book), dtype=bool)
        if not ok.any():
            out.append(f"{label}(값 없음)")
            continue
        look = inside if c == R.SPX else inside & (np.arange(len(ok)) >= int(ok.argmax()))
        n = int((look & ~ok).sum())
        if n:
            out.append(f"{label}(빈 날 {n}일)")
    return out


def window_gaps(index, first_year, stage) -> list[str]:
    """필요한 시작 해 가운데 장부(book.window_bounds)가 조용히 빼는 해의 수 → ['구간 k개 잘림(날짜 모자람)'](없으면 []).
    빈 값이 아니라 없는 줄을 잡는다. 인자는 _table이 구간표를 만들 때와 같다."""
    k = sum(1 for y in W3.start_years(stage, first_year) if not B.window_bounds(index, [y], us_calendar=(stage == "oos_us")))
    return [f"구간 {k}개 잘림(날짜 모자람)"] if k else []


KR_MAX_GAP = pd.Timedelta(days=14)      # 한국 원본 표에서 이웃한 유한 날의 간격이 이보다 길면 휴장이 아니라 구멍


def kr_raw_gaps(kr, first_year) -> list[str]:
    """align_kr_returns로 맞추기 전 한국 원본 표의 늦은 시작·중간 구멍·끝 잘림 → 걸린 열마다 한 항목(이름이 있으므로 공개하지 않는 목록용).
    맞춘 뒤에는 중간 구멍이 수익 0으로 채워져 보이지 않는다. 구멍은 구간으로 자르지 않고 열 전체에서 찾는다(한쪽 끝이 구간 밖이어도 걸림)."""
    per = _period("oos_kr", first_year)
    if per is None:
        return []
    if not isinstance(kr.index, pd.DatetimeIndex) or kr.index.hasnans:
        raise ValueError("날짜 색인 아님")
    start, end = per
    kr = kr.sort_index()
    kr = kr[~kr.index.duplicated(keep="last")]                # align_kr_returns와 같은 줄을 본다
    out = []
    for c in kr.columns:
        d = kr.index[_finite_mask(kr[c])]
        if not len(d):
            out.append(f"{c}(한국 자료 값 없음)")
            continue
        p, q = d[:-1], d[1:]
        hole = bool(((q - p > KR_MAX_GAP) & (p < end) & (q > start)).any())
        why = [w for w, hit in (("시작 늦음", d[0] > start), ("중간 구멍", hole), ("끝 잘림", d[-1] < pd.Timestamp(end.year, 12, 24))) if hit]
        if why:
            out.append(f"{c}(한국 자료 {'·'.join(why)})")
    return out


def oos_gaps(spec, rets, etf_book, book_kr, kr_missing) -> tuple[list[str], list[str]]:
    """확인이 쓰는 장부 표 세 가지(그릇·ETF·한국)의 빈 날·잘린 구간 → (미국 쪽 목록, 한국 쪽 목록). 확인(잠그기 전)과 관문(미리 보고)이 함께 쓴다.
    book_kr = 한국 확인의 장부 표, kr_missing = _join_korea가 못 읽은 것·원본 구멍(있으면 한국 열이 붙지 않았으므로 그 목록 그대로)."""
    y, etf = spec.first_year, spec.etf_map or {}
    us = data_gaps(rets, {c: c for c in (R.SPX, *etf)}, y, "oos_us") + window_gaps(rets.index, y, "oos_us")
    if etf:
        us += ["ETF 표(값 없음)"] if etf_book is None else data_gaps(etf_book, {R.SPX: "SPY", **etf}, y, "oos_us")
    kr = list(kr_missing)
    if spec.korea and not kr:
        kr = data_gaps(book_kr, {c: c for c in book_kr.columns if c not in rets.columns}, y, "oos_kr") + window_gaps(book_kr.index, y, "oos_kr")
    return list(dict.fromkeys(us)), list(dict.fromkeys(kr))


def public_gaps(us, n_kr) -> list[str]:
    """공개 산출물에 쓸 목록: 미국 쪽은 이름, 한국 쪽은 건수만."""
    return [*us, *([f"한국 자료 {n_kr}개"] if n_kr else [])]


def _join_korea(spec, conn, store, rets, div):
    """한국 자산 일 수익·배당표를 미국 표에 붙인다 → (rets, div, 못 읽은 것 목록). 목록이 비어 있지 않으면 자료 대기.
    kr_load(conn, store) → (수익표, 배당률표, 못 읽은 이름 목록). 표가 없음·빈 표·원본의 늦은 시작·중간 구멍·끝 잘림(kr_raw_gaps)·
    정렬 뒤 값 없는 열·열 겹침·배당 열 없음은 모두 못 읽음."""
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
    try:
        holes = kr_raw_gaps(kr, spec.first_year)
    except Exception as e:  # noqa: BLE001 — 점검하지 못하면 모름 → 자료 대기
        holes = [f"한국 자료 점검 실패({type(e).__name__})"]
    if holes:
        return rets, div, holes
    al = align_kr_returns(kr, rets.index)
    dead =[c for c in al.columns if not np.isfinite(al[c].to_numpy(dtype=float)).any()]
    if dead:
        return rets, div, [f"한국 자료 값 없음 {len(dead)}열"]
    if not isinstance(kdiv, pd.DataFrame) or any(c not in kdiv.columns for c in kr.columns):
        return rets, div, ["한국 배당 자료 없음"]
    kd = align_kr_dividends(kdiv[list(kr.columns)], rets.index)
    return rets.join(al), (div.join(kd) if len(div.columns) else kd), []


def _oos_wait(store, spec, out, log, us, kr) -> int:
    """확인의 자료 대기: 잠그지 않고 기록 없이 끝낸다. 한국 쪽은 공개 산출물에 건수만, 이름은 R2 oos_wait.json에만."""
    us, kr = sorted(dict.fromkeys(us)), sorted(dict.fromkeys(kr))
    pub = public_gaps(us, len(kr))
    log(f"{spec.id}: {WAIT} — 없거나 모자란 자료 {len(pub)}개({', '.join(pub)}) → 잠그지 않음")
    if kr:
        try:
            store.put_json(f"lab/track/{spec.id}/oos_wait.json", {"id": spec.id, "kr_missing": kr})
        except Exception:  # noqa: BLE001
            pass
    _write(out, f"track-{spec.id}-oos", f"# {spec.id} 확인\n\n{WAIT}: {', '.join(pub)}\n", {"id": spec.id, "status": WAIT, "missing": pub, "pass": False})
    return 0


def _oos(conn, store, spec, sha, code, out, log) -> int:
    from quant.kr import oneshot
    if not _gate_ok(store, spec, log, code):
        _write(out, f"track-{spec.id}-oos", f"# {spec.id} 확인\n\n관문 미통과 — 잠그지 않음, 돌리지 않음\n", {"id": spec.id, "status": "관문 미통과", "pass": False})
        return 0
    if not _cut_ok(store, spec, log, code):
        _write(out, f"track-{spec.id}-oos", f"# {spec.id} 확인\n\n{NO_CUT} — 잠그지 않음, 돌리지 않음\n", {"id": spec.id, "status": NO_CUT, "pass": False})
        return 0
    cells = _promising_cells(store, spec)
    if not cells:
        log(f"{spec.id}: 유망 판 없음(탐색 기록 없음·읽기 실패·형식 오류 포함) → 잠그지 않고 돌리지 않음")
        _write(out, f"track-{spec.id}-oos", f"# {spec.id} 확인\n\n유망 아님 — 잠그지 않음, 돌리지 않음\n", {"id": spec.id, "status": "유망 아님", "pass": False})
        return 0
    conn = _reopen(conn, log)
    rets, fx, div, meta, missing, extra = _load(conn, store, spec)
    kr_missing, rets_kr, div_kr = [], None, None
    if spec.korea:                                    # 한국 열은 한국 확인(oos_kr) 표에만 — 미국 그릇·ETF 판 표에는 섞지 않는다
        rets_kr, div_kr, kr_missing = _join_korea(spec, conn, store, rets, div)
    if missing or kr_missing:
        return _oos_wait(store, spec, out, log, missing, kr_missing)
    ewait = _etc_wait_cells(store, spec, cells, "oos_us", _etc_tags(spec))           # 재료 확인 결과(예측 저장 키)가 없으면 잠그기 전에 자료 대기
    if ewait:
        names = [V.cell_name(spec.id, *c) for c in ewait]
        log(f"{spec.id}: {WAIT} — 재료 예측 없는 판 {len(ewait)}개 → 잠그지 않음")
        _write(out, f"track-{spec.id}-oos", f"# {spec.id} 확인\n\n{WAIT}: 재료 예측 없음 — {', '.join(names)}\n", {"id": spec.id, "status": WAIT, "waiting_cells": names, "pass": False})
        return 0
    etf_book, etf_cols = _etf_rets(spec, rets) if spec.etf_map else (None, set())
    etf_book_kr = _etf_rets(spec, rets_kr)[0] if spec.korea and spec.etf_map else None
    book_kr = etf_book_kr if etf_book_kr is not None else rets_kr
    us_gaps, kr_gaps = oos_gaps(spec, rets, etf_book, book_kr, kr_missing)      # 잠금은 되돌릴 수 없으므로 TK_RERUN이 있어도 건너뛰지 않는다
    if us_gaps or kr_gaps:
        return _oos_wait(store, spec, out, log, us_gaps, kr_gaps)
    reason = os.environ.get("TK_RERUN") or None
    dv = _data_version(meta)
    conn = _reopen(conn, log)                         # 자료 읽기가 길었을 수 있다. conn이 None이면 그대로 None → acquire가 멈춘다
    oneshot.acquire(conn, f"{spec.id}_OOS", plan=None, period="oos_us", sha=sha, data_version=dv, reason=reason)   # 계산 전에 잠근다
    score_data = {"rets": rets, "fx": fx, "div": div, **extra}
    score_kr = {**score_data, "rets": rets_kr, "div": div_kr} if spec.korea else None
    score_etf = _etf_score_data(spec, rets, score_data) if spec.etf_map else None      # 점수 자료: ETF 수익(상장 전은 그릇 수익)·6개월 늦춘 BE/ME
    first_valid = {c: rets[t].first_valid_index() for c, t in ({"SPX": "SPY", **spec.etf_map}.items() if spec.etf_map and "SPY" in rets.columns else {})} if etf_book is not None else {}
    base = {k: v[0] for k, v in spec.knobs.items()}
    res, lines, fps = {}, [], {}
    bowl_sec = [None]
    for cell in cells:
        name = V.cell_name(spec.id, *cell)
        keys = {}                                         # 이 판의 예측 저장 키(꼬리표별) — ETC_5가 재료로 읽는다
        plates, errors, windows = [], {}, {}                # 꼬리표별 (평균, 오류 종류, 구간 부족)·오류 종류·구간 수(잰 것/기대) — 이 판의 상태를 정한다

        def run_one(tag, period, book, stage, cols, sd=score_data, dv_=div, years_err=None):
            """years_err = 모델 해 계산의 오류 종류(그릇 판만) — 점수 계산에 오류가 없을 때만 이 실행의 오류로 적는다."""
            nonlocal conn
            ctag = {"US_BOWL": "", "US_ETF": "etf", "KR": "kr"}[tag]
            if book is None or sd is None:                  # 재지 못함: 구간 0개(탈락)가 아니라 오류로 센다
                plates.append((float("nan"), WAIT, False))
                errors[ctag], windows[ctag] = WAIT, {"n": 0, "expected": None}
                return float("nan"), None
            fkey = id(sd)
            if fkey not in fps:
                fps[fkey] = _fingerprint(sd)
            ckey = f"{code}|{dv}|{fps[fkey]}"
            keys[ctag] = ckey
            t_run = time.monotonic()
            table, err = _safe_table(spec, book, fx, dv_, sd, stage, cell, base, etf_cols=cols, cache_ctx=(store, ckey, ctag))
            if tag == "US_BOWL":
                bowl_sec[0] = time.monotonic() - t_run        # 보고만 비용 검사의 시간 한도 기준
            expected, exp_err = _expected(spec, sd, stage, cell, base, (store, ckey, ctag))
            err = fail_kind(table, err) or years_err or exp_err
            mean = V.train_mean(table)
            plates.append((mean, err, err is None and len(table) < expected))
            errors[ctag], windows[ctag] = err, {"n": len(table), "expected": expected}
            conn = _reopen(conn, log)                       # 끝내 못 열면 예외: 잠금은 남고, 잰 결과는 R2·로그에 따로 남기지 않는다
            reg = DbRegistry(conn)
            reg.add(Experiment(f"{spec.id}_OOS_{tag}_{cell[0]}_{cell[1] or 'rule'}", spec.hypothesis, {"id": spec.id, "knobs": base, "rerun_reason": reason},
                               period, dv, sha, {"mean": _n(mean), "n_windows": len(table), "error": err}, False))
            return mean, table
        model_years, years_err = _safe_model_years(spec, score_data, cell, base)
        us_bowl, t_bowl = run_one("US_BOWL", "oos_us", rets, "oos_us", set(), years_err=years_err)
        us_etf, t_etf = run_one("US_ETF", "oos_us", etf_book, "oos_us", etf_cols, score_etf) if spec.etf_map else (float("nan"), None)
        kr_m = float("nan")
        if spec.korea:
            kr_m, _ = run_one("KR", "oos_kr", book_kr, "oos_kr", etf_cols, score_kr, div_kr)
        ok = V.judge_pass({"knobs": len(spec.knobs), "etf": bool(spec.etf_map), "korea": spec.korea}, True, us_bowl, us_etf, kr_m)
        status = oos_status(plates)
        ok = ok is True and status == PASSED                # 판정 함수는 그대로 — 구간이 모자라거나 오류가 있는 판은 판정이 True여도 통과가 아니다
        # 보고만(판정·통과·종료 코드에 안 씀): 세금 맞춘 기준 대비(그릇·ETF 판), 고루 들기 대비(그릇 판) — 못 만들면 None, 오류는 종류만
        ro_err = {}
        tm_b, ro_err["tax_matched"] = _tax_matched(t_bowl, rets, fx, div, "oos_us")
        tm_e, e_err = _tax_matched(t_etf, etf_book, fx, div, "oos_us") if t_etf is not None else (None, None)
        eq_b = None
        if spec.equal_hold and t_bowl is not None:
            eq_b, ro_err["equal_hold"] = _safe_table(_equal_hold_spec(spec), rets, fx, div, score_data, "oos_us", (cell[0], None), base)
            ro_err["equal_hold"] = fail_kind(eq_b, ro_err["equal_hold"])
        ro_etf = _clean(RP.extras(t_etf, common=RP.common_window_mean(t_etf, first_valid), tax_matched=tm_e)) if t_etf is not None else None
        if ro_etf is not None:
            ro_etf["badges"] = RP.badges((), ro_etf)
            ro_etf["errors"] = {k: v for k, v in {"tax_matched": e_err}.items() if v is not None}
        ro_bowl = _clean(RP.extras(t_bowl, equal_hold=eq_b, tax_matched=tm_b)) if t_bowl is not None else None
        if ro_bowl is not None:
            ro_bowl["badges"] = RP.badges((), ro_bowl)
            cc, cc_errs = _cost_checks(spec, rets, fx, div, score_data, "oos_us", cell, base, t_bowl, cache_ctx=(store, keys.get("", ""), ""), base_sec=bowl_sec[0])
            if cc is not None:                              # 보고만: 확인 판정·잠금·종료 코드에 안 씀
                ro_bowl["cost_checks"] = _clean(cc)
                ro_err.update(cc_errs)
            ro_bowl["errors"] = {k: v for k, v in ro_err.items() if v is not None}
        res[name] = {"us_bowl": _n(us_bowl), "us_etf": _n(us_etf), "kr": _n(kr_m), "pass": ok, "status": status, "errors": errors, "windows": windows,
                     "cache_keys": dict(keys), "model_years": model_years,
                     "report": {k: _n(v) if k not in ("n", "wins", "worst_year") else v for k, v in V.report(t_bowl).items()},
                     "report_only": {"bowl": ro_bowl, "etf": ro_etf},
                     "badges": list(spec.badges)}
        seen = {t: f"구간 {w['n']}/{'모름' if w['expected'] is None else w['expected']}" + (f" · 오류 {errors[t]}" if errors[t] is not None else "") for t, w in windows.items()}
        lines.append(f"- {name}: " + " · ".join(f"{OOS_LABEL[t]} {_pct(m)}" + (f"({seen[t]})" if t in seen else "") for t, m in (("", us_bowl), ("etf", us_etf), ("kr", kr_m)))
                     + f" · 통과 {'예' if ok else '아니오'} · {status}" + _ro_cols(ro_bowl, res[name]["report"]))
        log(f"{name}: " + " · ".join(f"{OOS_LABEL[t]}({w})" for t, w in seen.items()) + f" · {status}")      # 수익률은 log에 쓰지 않는다
    passed = any(r["pass"] for r in res.values())
    states = [r["status"] for r in res.values()]
    status = next((s for s in (PASSED, UNMEASURED) if s in states), LOST)
    js = {"id": spec.id, "sha": sha, "code": code, "cells": res, "pass": passed, "status": status, "rerun": bool(reason)}
    hint = "잠금은 그대로 — 원인을 고친 뒤 사람이 TK_RERUN에 이유를 적어야 다시 잴 수 있음" if UNMEASURED in states else ""      # 이미 진 판(탈락)에는 다시 잴 길을 안내하지 않는다
    _save(store, f"lab/track/{spec.id}/oos.json", js, log, f"{spec.id}: 확인 결과 줄은 썼으나 oos.json 저장 실패, 잠금이 있어 TK_RERUN 없이는 다시 못 돌림")
    _write(out, f"track-{spec.id}-oos", f"# {spec.id} 확인(한 번만 잼)\n\n" + "\n".join(lines) + f"\n\n통과 {'예' if passed else '아니오'} · {status}\n" + (f"\n{hint}\n" if hint else ""), js)
    log(f"{spec.id} 확인: 통과 {'예' if passed else '아니오'} · {status}")
    if hint:
        log(f"{spec.id}: {hint}")
    return CALC_ERROR if hint or any(e is not None for r in res.values() for e in r["errors"].values()) else 0      # 탈락이어도 오류가 있으면 3


def _parse_ids(wanted):
    """['TK_DL_3@M_all', 'TK_RULE_1', …] → {id: 판 집합|None(전부)}. 모르는 id·판이면 None.
    '@<rebal>_<train|rule>'는 그 판(기본 + 이웃)만 돌린다. 같은 id가 판 없이도 들어 있으면 전부."""
    jobs: dict = {}
    for w in wanted:
        sid, at, cn = w.partition("@")
        spec = SP.REGISTRY.get(sid)
        if spec is None:
            return None
        if not at:
            jobs[sid] = None
            continue
        rebal, _, train = cn.partition("_")
        cell = (rebal, None if train == "rule" else train)
        if cell not in SP.variants(spec):
            return None
        if sid not in jobs:
            jobs[sid] = set()
        if jobs[sid] is not None:
            jobs[sid].add(cell)
    return jobs


def run(conn, store, ids, stage, sha, out, log=print, code=None) -> int:
    """종료 코드: 0 정상(자료 대기·유망 아님 포함), 1 DB 없음(탐색), 2 모르는 TK id·추세선 돌파 확인을 다른 id와 함께 부름, 3 계산 오류(탐색·관문·확인)나 확인의 '측정 실패'(뒤 id까지 돌고 저장한 뒤). 확인에서 DB 없음·잠김은 SystemExit(oneshot.acquire).
    ids에 'TK_GATES'(혼자)면 관문 모드(시도 0, 장부 기록 없음). 'TK_X@M_all'은 탐색에서 그 판만(확인 단계에서는 id의 전체 판을 쓴다).
    sha = 커밋 번호(장부·잠금 줄에 적음), code = 코드 지문(관문·판 합치기·예측 저장을 이어 쓸지 가림, None이면 sha)."""
    code = sha if code is None else code
    wanted = sorted({str(i).strip() for i in (ids or []) if str(i).strip()})
    if "TK_GATES" in wanted:
        if wanted != ["TK_GATES"]:
            log("TK_GATES는 다른 id와 함께 쓰지 않는다")
            return 2
        from quant.lab.track import gates as G
        return G.run(conn, store, sha, out, log, code=code)
    jobs = _parse_ids(wanted) if wanted else None
    if not wanted or jobs is None:
        log("모르는 TK id: " + ", ".join(wanted or ["(없음)"]))
        return 2
    if stage not in ("disc", "oos"):
        log(f"stage는 disc·oos: {stage!r}")
        return 2
    from quant.lab.track import tests_bo as TB
    if stage == "oos" and len(jobs) > 1 and any(TB.is_bo(i) for i in jobs):
        log("추세선 돌파(TK_RULE_10·11) 확인은 하나씩 돌린다(180분 제한) — 다른 id와 함께 부르지 않는다. 아무것도 돌리지 않음, 잠그지 않음")
        return 2
    rc = 0
    todo = [_at(i, c) for i, cells in jobs.items() for c in SP.variants(SP.REGISTRY[i]) if cells is None or c in cells]      # 도는 순서 그대로
    for i, cells in jobs.items():
        spec = SP.REGISTRY[i]
        from quant.lab.track import tests_mix as TM
        if TM.is_mix(i):                                  # 통합 바구니(#701) RULE_5~9: 탐색 없음, 확인은 mixrun이 한 번만 잰다
            if stage == "disc":
                log(f"{i}: 탐색 없음(확인만 있는 테스트) → 돌리지 않음, 기록 없음")
                continue
            from quant.lab.track import mixrun as MX
            rc = max(rc, MX.run_oos(conn, store, spec, sha, code, out, log))
            continue
        if TB.is_bo(i):                                   # 추세선 돌파(#808) RULE_10·11: 탐색 없음, 확인은 borun이 한 번만 잰다
            if stage == "disc":
                log(f"{i}: 탐색 없음(확인만 있는 테스트) → 돌리지 않음, 기록 없음")
                continue
            from quant.lab.track import borun as BX
            rc = max(rc, BX.run_oos(conn, store, spec, sha, code, out, log))
            continue
        rc = max(rc, _disc(conn, store, spec, sha, code, out, log, cells, todo) if stage == "disc" else _oos(conn, store, spec, sha, code, out, log))
    return rc
