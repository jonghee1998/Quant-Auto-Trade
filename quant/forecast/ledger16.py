"""주문 없는 실시간 장부 — 16차(Fable 설계 #331) P2·P3·P4 줄. 과거 자료로 미리 돌려 보지 않는다(새 날만 시험).

**주문 코드 없음 — 기록만 한다.** 그릇 ETF는 후보 장부(`ledger/cand/v1/index.json`)가 고정한 B_SPX(U)·D2_NDX(NDX)·D1_HDIV(HDIV)·E2_QUAL(QUAL)을 그대로 쓴다.
- P2_TRNDX(일): U 종가가 200거래일 평균 × 1.01 위이고 ln(N/N₋₁₂₆) − ln(U/U₋₁₂₆) > +2%p면 NDX, U < 평균 × 0.99이거나 상대 < −2%p면 U,
  그 사이는 지금 보유. 바꾸기로 정한 날 뒤 10거래일은 다시 정하지 않는다. d 종가 신호 → d+1 종가 체결.
- P3_RIDGE·P4_HGB(달): 달 마지막 거래일 종가에 얼린 모델(`ml16`)로 NDX·HDIV·QUAL의 다음 달 U 대비 상대수익을 예측(U = 0).
  달 마지막 평일이 휴장이라 그날을 못 알아보면 다음 달 첫 기록 날에 그 달 실제 마지막 거래일 값으로 늦게 정한다('늦게 정함').
  모두 0 이하면 U, 아니면 최고가 지금 보유보다 +0.3%p 넘게 높고 0보다 클 때만 바꾼다. 상장 13개월이 안 된 그릇은 못 고른다. 다음 거래일 체결.
- 첫 상태: P2는 시작 전날까지의 가격으로 규칙을 돌려 얻은 보유(수익은 계산하지 않음), P3·P4는 시작 전 마지막 달말의 결정.
- 저장: R2 `ledger/r16/v1/<한국 거래일>.json`(한 번 적은 날은 덮어쓰지 않음, 날마다 `state_after`) + `index.json`. 최대 30일 따라잡기.
  모델 SHA-256이 처음 적은 값과 다르면 멈춘다. 금액·수량 없음. 공개 로그에는 날짜·건수만.
- P1_MIX는 코드가 없다 — 판정 때 후보 장부 기록으로 계산한다(`docs/LAB.md` '후보 장부'의 식).
"""
from __future__ import annotations

import math
import os
import subprocess

import numpy as np
import pandas as pd

from . import ledger_cand as LC
from . import ml16 as ML
from . import round10 as R10
from .live_guard import exit_code

VERSION = "v1"
ROOT = f"ledger/r16/{VERSION}"
START = pd.Timestamp("2026-12-07")
MAX_CATCHUP = 30
SLEEVE_OF = {"U": "B_SPX", "NDX": "D2_NDX", "HDIV": "D1_HDIV", "QUAL": "E2_QUAL"}
MA_N, BAND, REL_N, REL_BAR, COOL = 200, 0.01, 126, 0.02, 10
THETA = 0.003
LIST_MONTHS = 13
LINES = ("P2_TRNDX", "P3_RIDGE", "P4_HGB")


def closes(etf: pd.DataFrame, codes: dict[str, str], cal: pd.DatetimeIndex) -> pd.DataFrame:
    """그릇별 종가(거래일 달력, 휴장일 되풀이 줄 뺌). 같은 날 줄이 여럿이면 마지막."""
    e = etf[etf["code"].isin(set(codes.values()))].assign(date=lambda x: pd.to_datetime(x["date"]))
    out = pd.DataFrame(index=cal)
    for s, c in codes.items():
        g = e[e["code"] == c].drop_duplicates("date", keep="last").set_index("date")["close"]
        out[s] = pd.to_numeric(g, errors="coerce").reindex(cal)
    return out


def p2_signal(px: pd.DataFrame, d: pd.Timestamp) -> dict | None:
    """d까지의 종가로 U/200일 평균(U 종가 200개)과 6개월 상대수익. 상대수익은 두 다리 모두 같은 거래일 달력의 d와 126거래일 전 값으로
    (한쪽 값이 빠졌다고 날짜가 어긋나지 않게 — Codex #332). 필요한 값이 없으면 None."""
    cal = px.index[px.index <= d]
    if len(cal) <= REL_N or cal[-1] != d:
        return None
    a, b = cal[-1 - REL_N], d
    vals = [px.at[x, c] for x in (a, b) for c in ("U", "NDX")]
    if any(pd.isna(v) or v <= 0 for v in vals):
        return None
    u = px["U"].loc[:d].dropna()
    if len(u) < MA_N:
        return None
    ma = float(u.iloc[-MA_N:].mean())
    rel = math.log(px.at[b, "NDX"] / px.at[a, "NDX"]) - math.log(px.at[b, "U"] / px.at[a, "U"])
    return {"u_ma": float(px.at[d, "U"] / ma), "rel": float(rel)}


def p2_target(sig: dict | None, cur: str) -> str:
    if sig is None:
        return cur
    if sig["u_ma"] > 1 + BAND and sig["rel"] > REL_BAR:
        return "NDX"
    if sig["u_ma"] < 1 - BAND or sig["rel"] < -REL_BAR:
        return "U"
    return cur


def p2_step(cur: str, cool: int, sig: dict | None) -> tuple[str, bool, int]:
    """하루 결정: 쉬는 날이면 그대로(쉬는 날 1 줄임), 아니면 규칙. 바꾸기로 정하면 그 뒤 COOL거래일은 다시 정하지 않는다."""
    if cool > 0:
        return cur, False, cool - 1
    t = p2_target(sig, cur)
    return (t, True, COOL) if t != cur else (cur, False, 0)


def p2_history_state(px: pd.DataFrame, until: pd.Timestamp) -> dict:
    """시작 전날까지 규칙을 돌려 얻은 보유·쉬는 날(수익은 계산하지 않는다)."""
    cur, cool = "U", 0
    for d in px.index[px.index <= until]:
        cur, _, cool = p2_step(cur, cool, p2_signal(px, d))
    return {"보유": cur, "쉬는 날": cool}


def month_levels(px: pd.DataFrame, d: pd.Timestamp) -> pd.DataFrame:
    """달마다 U 종가가 있는 마지막 거래일의 모든 그릇 값(같은 날짜) — 그날 값이 없는 그릇은 그 달 빈 값(그 달 상대값을 만들지 않음)."""
    p = px.loc[:d]
    p = p[p["U"].notna()]
    last = pd.Series(p.index, index=p.index).groupby(p.index.to_period("M")).max()
    out = p.loc[last.to_numpy()]
    out.index = last.index
    return out


def p3_preds(model: dict, which: str, px: pd.DataFrame, d: pd.Timestamp) -> dict[str, float]:
    """달말 d까지의 가격으로 그릇별 다음 달 U 대비 예측(상장 13개월 미만·자료 없음은 빼고). U = 0."""
    ml = month_levels(px, d)
    dl = px.loc[:d]
    f = ML.features(ml, dl)
    f = f[f["month"] == d.to_period("M")]
    out = {"U": 0.0}
    for _, row in f.iterrows():
        s = row["sleeve"]
        first = px[s].first_valid_index()
        if first is None or (d.to_period("M") - first.to_period("M")).n < LIST_MONTHS or pd.isna(px[s].get(d)):
            continue
        if row[["r1", "r3", "r6", "r12_1", "rv12"]].isna().any():
            continue
        out[s] = float(ML.predict(model, row[ML.FEATS].astype(float).to_frame().T, which)[0])
    return out


def p3_target(preds: dict[str, float], cur: str) -> str:
    others = {k: v for k, v in preds.items() if k != "U"}
    if not others or max(others.values()) <= 0:
        return "U"
    best = max(others, key=others.get)
    if best != cur and others[best] > preds.get(cur, 0.0) + THETA and others[best] > 0:
        return best
    return cur if cur in preds else "U"


def is_month_end(d: pd.Timestamp) -> bool:
    return LC.krx_next(d).month != d.month


def record(px: pd.DataFrame, codes: dict[str, str], model: dict | None, model_sha: str | None, store, *, sha: str = "", log=print) -> dict:
    idx_path = f"{ROOT}/index.json"
    index = store.get_json(idx_path, {}) or {}
    if index.get("model_sha") and model_sha and index["model_sha"] != model_sha:
        log("16차 장부: 모델 해시가 처음 적은 값과 다름 → 멈춤")
        return {"적음": 0, "이유": "모델 해시 다름"}
    if index.get("codes") and index["codes"] != codes:
        log("16차 장부: 그릇 ETF가 처음 적은 것과 다름 → 멈춤")
        return {"적음": 0, "이유": "그릇 다름"}
    if model is None:
        log("16차 장부: 얼린 모델 없음(R16_TRAIN 먼저) → 안 적음")
        return {"적음": 0, "이유": "모델 없음"}
    done = sorted(index.get("days", []))
    state = index.get("state") or {}
    cal = px.index                                                          # 거래일 달력 그대로(ETF 자료가 늦은 날도 빼지 않고, U가 없으면 거기서 기다림 — Codex #332)
    last = max((pd.Timestamp(x) for x in done), default=START - pd.Timedelta(days=1))
    days = list(cal[(cal > last) & (cal >= START)])
    wrote, reason = 0, None
    for d in days:
        if wrote >= MAX_CATCHUP:                                             # 새로 적는 날만 센다(이미 적힌 날을 되살리는 것은 세지 않음)
            break
        path = f"{ROOT}/{d.date()}.json"
        old = store.get_json(path, None)
        if old is not None:                                                  # 지난 실행이 적고 index 전에 멈춤 → 뒤 상태를 되살린다
            if not old.get("state_after"):
                log(f"16차 장부: {d.date()} 기록에 상태가 없음 → 멈춤")
                reason = "기록에 상태 없음"
                break
            if old.get("model_sha") != model_sha or old.get("codes") != codes:  # 되살리는 기록도 얼린 모델·그릇이 같아야 한다(Codex #332)
                log(f"16차 장부: {d.date()} 기록의 모델 해시·그릇이 지금과 다름 → 멈춤")
                return {"적음": wrote, "이유": "되살린 기록의 모델·그릇 다름"}
            state = old["state_after"]
            done.append(str(d.date()))
            continue
        if pd.isna(px.loc[d, "U"]):
            log(f"16차 장부: {d.date()} U 종가 없음 → 다음에 다시")
            break
        prev = px.index[px.index < d]
        if not state:
            state["P2_TRNDX"] = p2_history_state(px, prev[-1]) if len(prev) else {"보유": "U", "쉬는 날": 0}
            done_months = sorted(set(prev.to_period("M")) - {d.to_period("M")})   # 시작 전 마지막으로 끝난 달의 실제 마지막 거래일에 정한 값
            for line, which in (("P3_RIDGE", "ridge"), ("P4_HGB", "hgb")):
                if done_months:
                    m0 = done_months[-1]
                    sd = prev[prev.to_period("M") == m0][-1]
                    state[line] = {"보유": p3_target(p3_preds(model, which, px, sd), "U"), "정한 달": str(m0)}
                else:
                    state[line] = {"보유": "U", "정한 달": str(d.to_period("M") - 1)}
        rec = {"date": str(d.date()), "version": VERSION, "code": sha, "model_sha": model_sha, "codes": codes,
               "written_at": pd.Timestamp.now(tz="UTC").isoformat(timespec="seconds"), "lines": {}}
        after = {}
        s2 = state["P2_TRNDX"]
        cur, cool = s2["보유"], int(s2.get("쉬는 날", 0))
        sig = p2_signal(px, d)
        nxt, changed, cool2 = p2_step(cur, cool, sig)
        if nxt != "U" and pd.isna(px.loc[d, nxt]):                         # 그릇 줄이 없으면 U로(옮김 표시)
            nxt, changed, cool2 = "U", cur != "U", COOL if cur != "U" else cool2
        rec["lines"]["P2_TRNDX"] = {"오늘": cur, "내일": nxt, "바꿈": changed, "신호": sig, "쉬는 날": cool}
        after["P2_TRNDX"] = {"보유": nxt, "쉬는 날": cool2}
        month = d.to_period("M")
        for line, which in (("P3_RIDGE", "ridge"), ("P4_HGB", "hgb")):
            cur3 = state[line]["보유"]
            decided = pd.Period(state[line].get("정한 달", str(month - 1)), "M")
            nxt3, preds, late, sig_day, due = cur3, None, False, None, None
            if is_month_end(d):                                              # 달 마지막 거래일 종가 신호
                due, sig_day = month, d
            elif decided < month - 1:                                        # 달말이 휴장(12/31·1/1 밖)이라 놓쳤으면 그 달 실제 마지막 거래일 값으로 늦게
                prior = px.index[(px.index < d) & (px.index.to_period("M") == month - 1)]
                due = month - 1
                if len(prior):
                    sig_day, late = prior[-1], True
            if due is not None and decided < due:
                if sig_day is not None:
                    preds = p3_preds(model, which, px, sig_day)
                    nxt3 = p3_target(preds, cur3)
                decided = due
            if nxt3 != "U" and pd.isna(px.loc[d, nxt3]):                    # 그릇 줄이 없으면 U로
                nxt3 = "U"
            rec["lines"][line] = {"오늘": cur3, "내일": nxt3, "바꿈": nxt3 != cur3, "예측": preds, "늦게 정함": late,
                                  "신호 날": str(sig_day.date()) if sig_day is not None else None}
            after[line] = {"보유": nxt3, "정한 달": str(decided)}
        rec["state_after"] = after
        store.put_json(path, rec)
        state = after
        done.append(str(d.date()))
        wrote += 1
    index = {"version": VERSION, "start": str(START.date()), "days": sorted(set(done)), "codes": codes, "model_sha": model_sha, "state": state}
    store.put_json(idx_path, index)
    s = {"적음": wrote, "적은 날 수(전체)": len(index["days"]), "마지막 날": index["days"][-1] if index["days"] else None}
    if reason:
        s["이유"] = reason
    log(f"16차 장부(주문 없음) 요약: {s}")
    return s


def load_prices(store) -> tuple[pd.DataFrame | None, dict | None]:
    """후보 장부의 고정 ETF로 그릇 종가: kr/etf_all(2026-12-02까지) + kr/etf(그 뒤 미국 주식 ETF 매일)."""
    from quant.kr import krx_index as KI
    cand = store.get_json(f"{LC.ROOT}/index.json", {}) or {}
    picks = cand.get("picks") or {}
    if not all(picks.get(v) for v in SLEEVE_OF.values()):
        return None, None
    codes = {s: picks[r] for s, r in SLEEVE_OF.items()}
    etf = pd.concat([KI.load(store, "etf_all", strict=True), KI.load(store, "etf", strict=True)], ignore_index=True)
    etf["date"] = pd.to_datetime(etf["date"])
    etf = etf.drop_duplicates(["date", "code"], keep="last")
    cal = R10.kr_calendar(KI.load(store, "idx", strict=True), etf)
    return closes(etf, codes, cal), codes


def main() -> int:
    from quant.dl.store import R2, configured
    if not configured():
        print("16차 장부: R2 키 없음 → 장부를 적지 못함")
        return 1
    try:
        store = R2()
        px, codes = load_prices(store)
        if px is None:
            print("16차 장부: 후보 장부가 아직 ETF를 고르지 않음 → 장부를 적지 못함")
            return 1
        model, h = ML.load_model(store)
        sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip() or "unknown"
        return exit_code(record(px, codes, model, h, store, sha=sha), START)
    except Exception as e:  # noqa: BLE001 — 메시지에 종목 코드·자료 이름이 들어갈 수 있어 종류 이름만 찍는다
        print(f"16차 장부: 실패({type(e).__name__})")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
