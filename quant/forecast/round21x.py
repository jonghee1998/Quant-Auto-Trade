"""21차 실행 판 검산 R21X(판정 #561 ②, 규칙은 docs/LAB_RESULTS.md 21차 'R21X' 절 1~10 — 결과를 보기 전에 고정). lab-kr `ids=R21X`.

질문: V1_VMT를 실시간으로 구할 수 있는 신호로 2002-01~2025-06 한 번 다시 계산하면 SPY보다 사슬이 높은가.
- 수익·달력: 미국 ETF 수정 종가(HITEC QQQ·ENRGY XLE·MONEY XLF·MANUF XLI·BIGVAL SCHD·U SPY), SPY 거래일. 켄 프렌치 수익은 쓰지 않는다.
- 모멘텀·추세는 ETF 종가로(규칙 3), 가치 v는 21차와 같은 BE/ME 표·z 점수이되 쓸 수 있는 날을 달력 6개월 늦춘다(규칙 4).
- 첫 결정(자격 그릇 3개 이상인 첫 1·4·7·10월 마지막 거래일) 전에는 모든 묶음이 SPY 100%(비용 없음, 규칙 5).
- 결론: 사슬 차이 > 0 → '장부를 열 수 있음(사람 결정)', ≤ 0 → '장부를 열지 않음', 계산할 수 없음 → '모름 → 장부를 열지 않음'(규칙 7).
- 장부(ledger)를 여는 코드·주문 코드 없음. 검산 보고만. 새 칸이 아니라 누적 시도에 더하지 않는다.
"""
from __future__ import annotations

import json
import math
import os

import numpy as np
import pandas as pd

from quant.lab import windows as W

from . import round11 as R11
from . import round19 as R19
from . import round21 as R21

KEY = "R21X"
EXEC_BOWLS = ["HITEC", "ENRGY", "MONEY", "MANUF", "BIGVAL", "U"]   # 규칙 1(promote.json 에 bowls 가 없을 때)
BM_LAG_MONTHS = 6
R21C_ETF = 0.0158                                                  # 판정 #561: R21C 미국 ETF 판 vs SPY +1.58%p(보고용 비교)
OPEN = "장부를 열 수 있음(사람 결정)"
CLOSED = "장부를 열지 않음"
UNKNOWN = "모름 → 장부를 열지 않음"
PERIOD_NOTE = "2002-01~2025-06(실행 가능한 신호)"
U = R21.U
ALL = R21.ALL


def _last(last) -> pd.Timestamp:
    return pd.Timestamp(last) if last is not None else R21.LAST


# ---------------------------------------------------------------- 규칙 2·7(가): ETF 수익 표(잠그기 전 검사)

def _clean(s) -> pd.Series:
    if s is None or not len(s):
        return pd.Series(dtype=float, index=pd.DatetimeIndex([]))
    s = pd.Series(s, dtype=float)
    s.index = pd.DatetimeIndex(s.index)
    s = s[~s.index.duplicated(keep="last")]
    return s.where(s > 0).dropna().sort_index()


def etf_frame(etf: dict, bowls: list[str], *, last=None) -> dict:
    """SPY 달력의 그릇 일 수익 R·가격 P(빈 날은 빈 값, 채우지 않음)와 '모름' 이유 why.
    가격이 아예 없거나 길이 0(SCHD 포함) → '가격 없음: [..]'. 각 ETF 첫 값 뒤 2002-01-01~last 안에 빈 날 → 'ETF 수익 빈 날'."""
    last = _last(last)
    need = list(dict.fromkeys([R21.ETF.get(b, b) for b in bowls] + [R21.ETF[U]]))
    px = {t: _clean(etf.get(t)) for t in need}
    px = {t: s[s.index <= last] for t, s in px.items()}
    miss = [t for t in need if not len(px[t])]
    if miss:
        return {"R": None, "P": None, "why": f"가격 없음: {miss}", "holes": {}}
    days = pd.DatetimeIndex(px[R21.ETF[U]].index)
    P = pd.DataFrame(np.nan, index=days, columns=ALL)
    for b in dict.fromkeys(bowls + [U]):
        P[b] = px[R21.ETF[b]].reindex(days)
    holes = {}
    for b in dict.fromkeys(bowls + [U]):
        f = P[b].first_valid_index()
        holes[b] = int(P[b].loc[max(f, R21.ETF_FIRST):last].isna().sum())
    if any(v > 0 for v in holes.values()):
        return {"R": None, "P": None, "why": "ETF 수익 빈 날", "holes": holes}
    R = P.pct_change(fill_method=None)
    return {"R": R, "P": P, "why": None, "holes": holes}


# ---------------------------------------------------------------- 규칙 3~5: 결정 날 점수

def late_x(x: pd.DataFrame, months: int = BM_LAG_MONTHS) -> pd.DataFrame:
    """x(쓸 수 있는 날 × 그릇)의 날짜에 달력 months개월을 더한다(규칙 4). months=0은 켄 프렌치 관례 판(보고만)."""
    y = x.copy()
    if months and len(y):
        y.index = pd.DatetimeIndex(y.index) + pd.DateOffset(months=months)
    return y.sort_index()


def decision_days(days: pd.DatetimeIndex, last) -> list[pd.Timestamp]:
    """SPY 달력의 1·4·7·10월 마지막 거래일 가운데 2002-01-01~last."""
    me = days[R11.month_ends(days)]
    return [t for t in me if t.month in R21.SLEEVE_MONTHS and R21.ETF_FIRST <= t <= _last(last)]


def exec_frames(R: pd.DataFrame, x_late: pd.DataFrame, P: pd.DataFrame, *, last=None) -> dict[pd.Timestamp, pd.DataFrame]:
    """결정 날 T → 그릇 × (v, m, r, elig). T 뒤 값은 쓰지 않는다(달 표는 뒤로만 굴리고, x 는 쓸 수 있는 날 ≤ T 인 줄만)."""
    M = R11.monthly(R[ALL])
    with np.errstate(invalid="ignore", divide="ignore"):
        rel = np.log1p(M).sub(np.log1p(M[U]), axis=0)
        lp = np.log(P[ALL])
    mom = rel.shift(1).rolling(R21.MOM_M, min_periods=R21.MOM_M).sum()
    lvm = lp.iloc[R11.month_ends(P.index)]
    trend = lvm - lvm.rolling(R21.TREND_M, min_periods=R21.TREND_M).mean()
    out = {}
    for T in decision_days(pd.DatetimeIndex(R.index), last):
        f = pd.DataFrame(index=ALL, columns=["v", "m", "r"], dtype=float)
        xs = x_late[x_late.index <= T]
        for b in R21.BOWLS:
            s = xs[b].dropna() if b in xs.columns else pd.Series(dtype=float)
            if len(s) >= R21.MIN_BM_YEARS and s.std(ddof=1) > 0:
                f.at[b, "v"] = float((s.iloc[-1] - s.mean()) / s.std(ddof=1))
            f.at[b, "m"] = float(mom.at[T, b]) if T in mom.index else np.nan
        f.at[U, "v"] = 0.0
        f.at[U, "m"] = 0.0
        for c in ALL:
            f.at[c, "r"] = float(trend.at[T, c]) if T in trend.index and pd.notna(R.at[T, c]) else np.nan
        f["elig"] = f[["v", "m", "r"]].notna().all(axis=1)      # 그릇 제한은 `round21.scores(allowed=bowls)`
        out[T] = f
    return out


# ---------------------------------------------------------------- 규칙 5·6: 장부(첫 결정 전 SPY 100%, 비용 없음)

def exec_book(R: pd.DataFrame, decs: list[dict]) -> tuple[pd.Series, dict]:
    """묶음마다 2002 첫 거래일 앞 날(없으면 첫날)에 U 100%로 열고(그 체결은 비용 0), 그 뒤는 21차와 같은 체결(결정 → 다음 거래일 종가)."""
    days = pd.DatetimeIndex(R.index)
    i = days.searchsorted(R21.ETF_FIRST)
    k = i - 1 if i > 0 else 0
    if k + 1 >= len(days):
        return pd.Series(dtype=float), {"turnover_per_year": float("nan")}
    seed, start = days[k], days[k + 1]
    cs = pd.Series(R21.COST, index=days)
    cs.iloc[k + 1] = 0.0
    navs, infos = [], []
    for dec in decs:
        dd = {seed: {U: 1.0}} | {t: w for t, w in sorted(dec.items()) if t > seed}
        nav, info = R11.book(R[ALL], pd.Series(0.0, index=days), dd, start, cs, 0.0, extra_fee={b: R21.FEE for b in R21.BOWLS}, weights=True)
        navs.append(nav)
        infos.append(info)
    yrs = max((days[-1] - start).days / 365.25, 1e-9)
    turn = float(np.mean([x["turnover_per_year"] for x in infos])) - 1.0 / yrs      # 첫 U 열기(현금 → SPY)는 회전에서 뺀다
    return pd.concat(navs, axis=1).mean(axis=1), {"turnover_per_year": turn, "weights": [x["weights"] for x in infos]}


def _verdict(cd) -> tuple[bool, str]:
    """사슬 차이가 유한하고 > 0 일 때만 열 수 있음. None·NaN·inf 는 모름(fail-closed), ≤ 0 은 열지 않음."""
    try:
        v = float(cd)
    except (TypeError, ValueError):
        return False, UNKNOWN
    if not math.isfinite(v):
        return False, UNKNOWN
    return (True, OPEN) if v > 0 else (False, CLOSED)


def _chain(R: pd.DataFrame, fr: dict, parts: list[str], bowls: list[str], spy: pd.Series):
    sc = R21.scores(fr, parts, bowls)
    if not sc:
        return float("nan"), pd.Series(dtype=float), {}, sc
    nav, info = exec_book(R, R21.sleeve_decisions(sc))
    return R21.chain_diff(nav, spy), nav, info, sc


def _report(fn):
    try:
        v = fn()
        return float(v) if v is not None else float("nan")
    except Exception:  # noqa: BLE001 — 보고만(판정 숫자에 영향 없음)
        return float("nan")


def exec_rows(d, ef: dict, bowls: list[str], *, months: int = BM_LAG_MONTHS, last=None) -> dict:
    """판정 숫자(사슬 차이 vs SPY)와 보고 줄(규칙 8). d: `round21.build(end=LAST)` 의 Data(x 만 쓴다)."""
    R, P = ef["R"], ef["P"]
    spy = P[U]
    fr = exec_frames(R, late_x(d.x, months), P, last=last)
    cd, nav, info, sc = _chain(R, fr, ["v", "m", "r"], bowls, spy)
    open_ok, verdict = _verdict(cd)
    out = {"chain_diff": cd, "first_decision": str(min(sc).date()) if sc else None, "decisions": len(sc),
           "open_ok": open_ok, "verdict": verdict}
    if not sc:
        out["why"] = "자격 그릇 3개 이상인 결정 날 없음"
    elif not open_ok and verdict == UNKNOWN:
        out["why"] = "사슬 차이를 계산할 수 없음(NaN·inf)"
    out["win"] = _report(lambda: W.win_rate(*R19.pair(nav, spy, R21.COST)) if len(nav) else float("nan"))
    out["v0_chain_diff_report"] = _report(lambda: _chain(R, fr, ["m", "r"], bowls, spy)[0])
    out["kf_bm_report"] = _report(lambda: _chain(R, exec_frames(R, late_x(d.x, 0), P, last=last), ["v", "m", "r"], bowls, spy)[0])
    out["turnover_per_year"] = _report(lambda: info.get("turnover_per_year"))
    out["vs_r21c_etf_report"] = float(cd) - R21C_ETF if open_ok or verdict == CLOSED else float("nan")
    out["_nav"], out["_frames"], out["_weights"] = nav, fr, info.get("weights", [])
    return out


# ---------------------------------------------------------------- 실행(규칙 7·9: 결과를 보기 전에 잠그고, 잠그기 전에는 자료만 검사)

def _md(meta: dict, name: str, bowls: list[str], r: dict, reason: str | None) -> str:
    head = [f"다시 잼: {reason}", ""] if reason else []
    L = head + [f"# 21차 실행 판 검산(R21X) {name} — {r['verdict']} · {PERIOD_NOTE} · 그릇 {','.join(bowls)} · 누적 N {meta.get('n_trials')} 그대로", ""]
    L.append(f"- 사슬 차이(vs SPY) {R11.pp(r.get('chain_diff'))} · 첫 결정 날 {r.get('first_decision') or '—'}")
    if r.get("why"):
        L.append(f"- 이유: {r['why']}" + (f" {json.dumps(r['holes'], ensure_ascii=False)}" if r.get("holes") else ""))
    if "win" in r:
        L.append(f"- 보고만: 1년 이긴 비율 {R11.pct(r.get('win'), 0)} · V0형 사슬 차이 {R11.pp(r.get('v0_chain_diff_report'))} · "
                 f"켄 프렌치 관례 BE/ME(늦춤 0개월) 판 {R11.pp(r.get('kf_bm_report'))} · 연 회전 {R11.pct(r.get('turnover_per_year'), 0)} · "
                 f"R21C 미국 ETF 판(+1.58%p) 대비 {R11.pp(r.get('vs_r21c_etf_report'))}")
    L.append(f"- {meta.get('n_trials_note')}")
    return "\n".join(L) + "\n"


def _save(out, meta: dict, name: str, bowls: list[str], r: dict, reason: str | None) -> None:
    """r21x.md·r21x.json 을 쓴다. 공개 로그에는 따로 결론·사슬 차이·첫 결정 날만(run_exec 의 log)."""
    (out / "r21x.md").write_text(_md(meta, name, bowls, r, reason))
    (out / "r21x.json").write_text(json.dumps(R21.plain({"meta": meta, "name": name, "bowls": bowls, "result": R21._strip(r)}),
                                              ensure_ascii=False, indent=1, default=str))


def run_exec(conn, store, *, sha: str, out, log=print, meta: dict) -> int:
    from quant.kr import oneshot
    from quant.kr.run import fresh_conn
    meta = meta | {"n_trials": R21.n_program(R21.ROUND_CELLS), "n_trials_note": "실행 판 검산은 새 칸이 아니라 누적 시도에 더하지 않음"}
    prom = (store.get_json("lab/r21/promote.json", {}) or {}) if store is not None else {}
    if prom.get("name") != "V1_VMT":
        print("21차 실행 판 검산: 올린 칸 V1_VMT 없음 → 돌리지 않는다(잠그지 않음)")
        return 0
    conf = (store.get_json("lab/r21/confirm.json", {}) or {}) if store is not None else {}
    if conf.get("pass") is not True:
        print("21차 실행 판 검산: 확인(R21C) 통과 기록 없음 → 돌리지 않는다(잠그지 않음)")
        return 0
    reason = os.environ.get("R21_RERUN") or None
    if oneshot.taken(conn, KEY) and not reason:
        raise SystemExit(f"{KEY}: 이미 잠겨 있다 — 실행 판 검산은 한 번만(다시 돌리려면 R21_RERUN 이유)")
    name = prom["name"]
    bowls = list(prom.get("bowls") or EXEC_BOWLS)
    meta["bowls"] = ",".join(bowls)
    if reason:
        meta["rerun"] = {"reason": reason}
    src = R21.load_raw(conn, store)
    d = R21.build(src["ff"], end=R21.LAST)
    etf = R21.load_etf(conn, store)
    ef = etf_frame(etf, bowls, last=R21.LAST)
    if ef["why"]:                                                         # 규칙 7 (가): 잠그기 전, 자료만으로 아는 '모름'
        r = {"chain_diff": None, "open_ok": False, "verdict": UNKNOWN, "why": ef["why"], "holes": ef["holes"]}
        _save(out, meta, name, bowls, r, reason)
        if store is not None:
            store.put_json("lab/r21/exec.json", R21.plain({"plan": R21.PLAN_ISSUE, "name": name, "open_ok": False, "verdict": UNKNOWN,
                                                           "why": ef["why"], "holes": ef["holes"]}))
        log(f"21차 실행 판 검산 {name}: {UNKNOWN} · 잠그지 않음 · 이유 {ef['why']}")
        return 1
    conn = fresh_conn(conn)
    oneshot.acquire(conn, KEY, plan=R21.PLAN_ISSUE, period="valid", sha=sha,
                    data_version=f"cell:{name}|bowls:{','.join(bowls)}|bm_lag:{BM_LAG_MONTHS}m|etf:{','.join(R21.ETF[b] for b in bowls)}",
                    reason=reason)
    try:                                                                  # 규칙 7 (나): 잠근 뒤 — 예외도 '모름'(잠금 유지)
        r = exec_rows(d, ef, bowls, last=R21.LAST)
    except Exception as e:  # noqa: BLE001 — 예외 종류 이름만 남긴다(메시지·값은 공개 로그에 쓰지 않음)
        r = {"chain_diff": None, "open_ok": False, "verdict": UNKNOWN, "why": type(e).__name__}
    open_ok, verdict = _verdict(r.get("chain_diff"))
    r["open_ok"], r["verdict"] = open_ok, verdict
    unknown = verdict == UNKNOWN
    cd = float(r["chain_diff"]) if not unknown else None
    ex = {"plan": R21.PLAN_ISSUE, "name": name, "chain_diff": cd, "open_ok": open_ok, "verdict": verdict}
    if unknown:
        r["chain_diff"] = None
        ex["why"] = r.get("why") or "사슬 차이를 계산할 수 없음"
    if store is not None:
        store.put_json("lab/r21/exec.json", ex)
    conn = fresh_conn(conn)
    if conn is not None:
        from quant.lab.registry import DbRegistry, Experiment
        cell = prom.get("cell") or {c["name"]: c for c in R21.cells()}[name]
        DbRegistry(conn).add(Experiment(f"{KEY}_{name}", cell["id"], {"plan": R21.PLAN_ISSUE, "round": 21, "exec": True, "bm_lag_months": BM_LAG_MONTHS},
                                        "valid", PERIOD_NOTE, sha, R21.plain(R21._strip(r)), False))
        conn.commit()
    _save(out, meta, name, bowls, r, reason)
    log(f"21차 실행 판 검산 {name}: {verdict} · 사슬 차이 {R11.pp(cd)} · 첫 결정 날 {r.get('first_decision') or '—'}")
    return 1 if unknown else 0
