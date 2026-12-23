"""주문 없는 실시간 장부 — 18차(Fable 설계 #341) K1_ABN 줄(사람 결정 2026-12-05: 관문 S0에서 빠진 K1 규칙을 그대로 얼려 새 날로 잰다).

**주문 코드 없음 — 기록만 한다.** 규칙은 `round18`의 K1_ABN 그대로(칸 해시가 처음 적은 값과 다르면 멈춘다):
- 국내 상장 환노출 미국 주식 ETF를 기초지수별 '지수 묶음'으로 나누고, 달 마지막 한국 거래일 T에 T−1까지의 좌수로
  묶음 1개월 설정 − 앞선 6개 달 평균이 가장 낮은 묶음 max(2, G÷3)개(유지 띠 G÷2)를 고른다. 자격 묶음 6개 이상·S&P500 묶음 자격일 때만.
- 묶음마다 T−1 순자산 최대 ETF를 든다. 같은 비중은 묶음이 바뀔 때와 1월에만, 대표가 바뀌면 그 비중을 옮긴다(편도 0.15% 양쪽).
- 결정은 T−1 자료만 쓰므로 다음 달 첫 기록 날(= T+1)에 정하고 그날 종가에 체결한다(달말 휴장을 미리 알 필요 없음).
- 수익: 종가만(분배금 없음 — 다른 실시간 줄과 같음), 국내 ETF 분할은 NAV 단위로 이어 붙이고 거래대금 0인 날은 수익 없음.
  새로 고른 대표에 T+1 줄이 없으면 그 매수는 T 종가로 잡힌다(큰 ETF라 드묾).
  대표가 상장폐지되면 마지막 값으로 팔고 전날 순자산 최대 ETF로 옮긴다.
- 첫 상태: 시작 전 마지막으로 끝난 달의 결정(시작 날 종가에 산다고 보고 비용 없음).
- 저장: R2 `ledger/r18/v1/<한국 거래일>.json`(한 번 적은 날은 덮어쓰지 않음, 날마다 `state_after`) + `index.json`. 최대 30일 따라잡기.
  금액·수량 없음(장부 1 단위). 공개 로그에는 날짜·건수만(ETF 코드·묶음 이름 없음).
판정: 24개월 뒤 후보 장부 B_SPX(종가)와 비교, 시도 수 = 판정 때의 실시간 줄 수(`docs/LAB.md` '18차 실시간 줄').
"""
from __future__ import annotations

import subprocess

import numpy as np
import pandas as pd

from . import round10 as R10
from . import round18 as R18
from .live_guard import exit_code

VERSION = "v1"
ROOT = f"ledger/r18/{VERSION}"
START = pd.Timestamp("2026-12-07")
MAX_CATCHUP = 30
LINE = "K1_ABN"


def k1_cell() -> dict:
    return [c for c in R18.cells() if c["name"] == LINE][0]


def decide(k: R18.KData, cell: dict, t_pos: int, flows: pd.DataFrame) -> dict[str, str] | None:
    """T(달 마지막 거래일 위치)의 결정 — round18.k_decisions를 그 달까지 돌려 그 달 결정(없으면 None = 보유 그대로)."""
    sub = R18.replace(k, days=k.days[:t_pos + 1])
    dec, _ = R18.k_decisions(sub, cell, flows.iloc[:t_pos + 1])
    return dec.get(t_pos)


def step_returns(k: R18.KData, p: int, H: dict, C: dict) -> dict:
    out = {}
    for g, x in H.items():
        r = k.ret[C[g]].iloc[p] if C[g] in k.ret else np.nan
        out[g] = x * (1 + (0.0 if r != r else float(r)))
    return out


def rebalance(H: dict, C: dict, sel: dict[str, str], d: pd.Timestamp, cost: float, *, equalize: bool | None = None) -> tuple[dict, dict, float]:
    """묶음 집합이 바뀌거나 1월이면 같은 비중, 아니면 비중 그대로 대표만 옮김(equalize로 정할 수 있음). 거래 비중 × 편도 비용."""
    tot = sum(H.values())
    if not H:
        return {g: 1.0 / len(sel) for g in sel}, dict(sel), 0.0
    eq = (set(sel) != set(H) or d.month == 1) if equalize is None else equalize
    new_h = {g: tot / len(sel) for g in sel} if eq else {g: H[g] for g in sel}
    ow, nw = {}, {}
    for g, x in H.items():
        ow[C[g]] = ow.get(C[g], 0.0) + x
    for g, x in new_h.items():
        nw[sel[g]] = nw.get(sel[g], 0.0) + x
    tr = sum(abs(nw.get(c, 0.0) - ow.get(c, 0.0)) for c in set(ow) | set(nw))
    scale = max(tot - cost * tr, 0.0) / tot if tot > 0 else 1.0
    return {g: x * scale for g, x in new_h.items()}, dict(sel), tr / tot if tot > 0 else 0.0


def record(k: R18.KData, store, *, sha: str = "", log=print) -> dict:
    cell = k1_cell()
    idx_path = f"{ROOT}/index.json"
    index = store.get_json(idx_path, {}) or {}
    if index.get("cell_hash") and index["cell_hash"] != cell["hash"]:
        log("18차 K1 장부: 규칙(칸 해시)이 처음 적은 것과 다름 → 멈춤")
        return {"적음": 0, "이유": "규칙 다름"}
    done = sorted(index.get("days", []))
    state = index.get("state") or {}
    cal = k.days
    last = max((pd.Timestamp(x) for x in done), default=START - pd.Timedelta(days=1))
    todo = [p for p in range(len(cal)) if cal[p] > last and cal[p] >= START]
    flows = R18.k_flows(k)
    wrote = 0
    for p in todo:
        d = cal[p]
        if wrote >= MAX_CATCHUP:
            break
        path = f"{ROOT}/{d.date()}.json"
        old = store.get_json(path, None)
        if old is not None:                                                  # 지난 실행이 적고 index 전에 멈춤 → 상태를 되살린다
            if not old.get("state_after") or old.get("cell_hash") != cell["hash"]:
                log(f"18차 K1 장부: {d.date()} 기록의 상태·규칙이 맞지 않음 → 멈춤")
                return {"적음": wrote, "이유": "되살린 기록 다름"}
            state = old["state_after"]
            done.append(str(d.date()))
            continue
        if not k.close.iloc[p].notna().any():
            log(f"18차 K1 장부: {d.date()} ETF 자료 없음 → 다음에 다시")
            break
        H, C = dict(state.get("H") or {}), dict(state.get("C") or {})
        decided = state.get("정한 달")
        rec = {"date": str(d.date()), "version": VERSION, "code": sha, "cell_hash": cell["hash"],
               "written_at": pd.Timestamp.now(tz="UTC").isoformat(timespec="seconds")}
        if H:                                                                # 오늘 수익(어제 종가 보유)
            H = step_returns(k, p, H, C)
            for g in list(H):                                                # 상장폐지(3거래일 줄 없음): 마지막 값으로 팔고 전날 순자산 최대로
                gone = C[g] not in k.close or k.close[C[g]].iloc[max(0, p - 2):p + 1].isna().all()
                if gone and p >= 3:
                    nc = R18.k_reps(k, p - 1).get(g)
                    if nc and nc != C[g]:
                        sel = {x: C[x] for x in H}
                        sel[g] = nc
                        H, C, _ = rebalance(H, C, sel, d, cell["cost"], equalize=False)
                        rec["상장폐지 옮김"] = rec.get("상장폐지 옮김", 0) + 1
        month = d.to_period("M")
        prev_m = month - 1
        trade = None
        if decided is None or pd.Period(decided, "M") < prev_m:              # 지난달(끝난 달) 결정을 오늘(T+1) 정하고 종가 체결
            prior = [i for i in range(p) if cal[i].to_period("M") == prev_m]
            if prior:
                t_pos = prior[-1]
                sel = decide(k, cell, t_pos, flows)
                if sel:
                    H, C, tr = rebalance(H, C, sel, d, cell["cost"] if H else 0.0)
                    trade = {"묶음 수": len(sel), "거래 비중": round(tr, 6), "신호 날": str(cal[t_pos].date())}
            decided = str(prev_m)
        nav = float(sum(H.values())) if H else None
        rec.update({"line": LINE, "nav": nav, "보유 묶음 수": len(H), "체결": trade, "정한 달": decided,
                    "보유": {g: C[g] for g in H}, "비중": {g: (H[g] / nav if nav else None) for g in H}})
        after = {"H": H, "C": C, "정한 달": decided}
        rec["state_after"] = after
        store.put_json(path, rec)
        state = after
        done.append(str(d.date()))
        wrote += 1
    index = {"version": VERSION, "start": str(START.date()), "line": LINE, "cell_hash": cell["hash"], "days": sorted(set(done)), "state": state}
    store.put_json(idx_path, index)
    s = {"적음": wrote, "적은 날 수(전체)": len(index["days"]), "마지막 날": index["days"][-1] if index["days"] else None}
    log(f"18차 K1 장부(주문 없음) 요약: {s}")
    return s


def load_k(store) -> R18.KData | None:
    """kr/etf_all(2026-12-02까지) + kr/etf(그 뒤 미국 주식 ETF 매일), 한국 달력. 분배 대리 없음(종가만)."""
    from quant.kr import krx_index as KI
    etf = pd.concat([KI.load(store, "etf_all", strict=True), KI.load(store, "etf", strict=True)], ignore_index=True)
    if etf.empty:
        return None
    etf["date"] = pd.to_datetime(etf["date"])
    etf = etf.drop_duplicates(["date", "code"], keep="last")
    for c in ("volume",):
        if c not in etf:
            etf[c] = np.nan
    cal = R10.kr_calendar(KI.load(store, "idx", strict=True), etf)
    end = pd.Timestamp.today().normalize()
    return R18.build_k(etf, cal, {}, end=end)


def main() -> int:
    from quant.dl.store import R2, configured
    if not configured():
        print("18차 K1 장부: R2 키 없음 → 장부를 적지 못함")
        return 1
    try:
        store = R2()
        k = load_k(store)
        if k is None:
            print("18차 K1 장부: ETF 자료 없음 → 장부를 적지 못함")
            return 1
        sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip() or "unknown"
        return exit_code(record(k, store, sha=sha), START)
    except Exception as e:  # noqa: BLE001 — 메시지에 종목 코드·자료 이름이 들어갈 수 있어 종류 이름만 찍는다
        print(f"18차 K1 장부: 실패({type(e).__name__})")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

