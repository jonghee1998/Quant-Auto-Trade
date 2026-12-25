"""주문 없는 실시간 장부 — 후보판(사람 결정 2026-12-03, 판정 #318 ⑧): 13·14차에서 가까웠던 규칙을 앞으로 쌓이는 새 자료로 잰다.

**주문 코드 없음 — 기록만 한다.** 과거 자료는 여러 번 본 탓에 깨끗한 시험이 아니다. 이 장부의 날들(START 뒤)은 누구도 본 적 없는 바깥 표본이다.
규칙은 아래로 고정한다(바꾸면 VERSION을 올리고 그날부터 새로 센다). 발견 관문을 넘은 칸이 아니라서 '장부 후보'일 뿐이다.

- E2_QUAL: 국내 상장 미국 퀄리티 ETF(환노출)를 늘 100% (14차 E2 — 미국 수익성 상위 30% 고정 보유의 실행판)
- C1_JAN: 12월 마지막 거래일 종가 뒤 → 다음 거래일부터 미국 러셀2000·중소형 ETF, 1월 마지막 거래일 종가 뒤 → 다음 거래일부터 S&P500 ETF (14차 C1)
- D1_HDIV: 미국배당다우존스 ETF 늘 100% (13차 D1)
- D2_NDX: 미국 나스닥100 ETF 늘 100% (13차 D2 '기술 산업 고정'의 실행판)
- B1_TILT: 코스피200(K) ↔ S&P500 원화(U) 기울이기 — 달 마지막 거래일에 (K − U)의 12-1개월 수익 차이가 ≥ +5%p면 K 0.8, ≤ −5%p면 0.2,
  사이면 0.5. 목표가 바뀔 때만 다음 거래일에 맞춘다(13차 B1, 쌍 하나 = 국장↔미장). 첫 목표는 START 전 마지막 달말 값으로.
- 기준 B_SPX: S&P500 ETF(환노출) 늘 100%.
ETF 고르기(돌리기 전에 정함): KRX 목록 두 날(2025-11-28·2026-11-30)에 모두 있는 환노출 ETF 가운데 이름에 키워드가 있고 레버리지·인버스·
커버드콜·타겟·채권·혼합이 아닌 것, 그중 처음 적는 날 순자산이 가장 큰 것 → index.json에 고정(그 뒤로 안 바꿈). S&P500은 이름이 'S&P500'으로 끝나는 것.
자료: R2 `kr/etf`(KRX 일별 — 미국 주식 ETF는 2026-12-03부터 모두 남김), K·U는 10차 길(`round10.load_inputs`, K = KODEX 200 NAV + 분배금, U = SPY × 원/달러).
저장: R2 `ledger/cand/v1/<날>.json`(한 번 적은 날은 덮어쓰지 않음) + `index.json`. 금액·수량 없음. 공개 로그에는 날짜·건수만.
날마다 기록에 '뒤 상태'(state_after)를 같이 적는다 — 실행이 기록 뒤·index 전에 멈춰도 다음 실행이 그 기록에서 고른 ETF와 상태를 되살린다.
B1 달말 결정에 쓸 K·U 달말 값이 모자라거나 그 달말의 미국 종가·환율이 아직 안 왔으면(live_guard.us_ready) 결정을 미루고(정한 달 그대로)
다음 기록 날에 '늦게 정함'으로 다시 정한다. 미룸이 남아 있으면 실행 요약의 '결정 미룸'에 아직 못 정한 달 이름을 넣는다.
"""
from __future__ import annotations

import os
import subprocess

import numpy as np
import pandas as pd

from quant import dbconn

from . import round10 as R10
from .live_guard import exit_code, us_ready

VERSION = "v1"
ROOT = f"ledger/cand/{VERSION}"
START = pd.Timestamp("2026-12-04")
MAX_CATCHUP = 30
NAMES = ("2025-11-28", "2026-11-30")
PICK = {"B_SPX": ("S&P500",), "E2_QUAL": ("퀄리티",), "C1_JAN": ("러셀2000", "중소형"), "D1_HDIV": ("배당다우존스",), "D2_NDX": ("나스닥100",)}
EXCLUDE = ("레버리지", "인버스", "커버드콜", "타겟", "채권", "혼합", "2X", "선물")
TILT = {"buf": 0.05, "w": (0.2, 0.5, 0.8)}
RULES = ("B_SPX", "E2_QUAL", "C1_JAN", "D1_HDIV", "D2_NDX", "B1_TILT")


def _norm(s) -> str:
    return str(s or "").replace(" ", "").upper()


def candidates(names: list[pd.DataFrame], words: tuple[str, ...], plain_spx: bool = False) -> set[str]:
    """두 목록 모두에 있는 환노출 ETF 코드 가운데 키워드가 있고 제외어가 없는 것."""
    out = None
    for df in names:
        n = df["name"].map(_norm)
        sel = np.logical_or.reduce([n.str.contains(_norm(w), regex=False) for w in words]) & ~df["hedged"].astype(bool)
        sel &= ~np.logical_or.reduce([n.str.contains(_norm(w), regex=False) for w in EXCLUDE])
        if plain_spx:
            sel &= n.str.endswith("S&P500")
        codes = set(df.loc[sel, "code"])
        out = codes if out is None else out & codes
    return out or set()


def pick(names: list[pd.DataFrame], etf_day: pd.DataFrame) -> dict:
    """규칙마다 ETF 하나: 후보 가운데 그날 순자산이 가장 큰 것(같으면 코드 작은 것). 고를 수 없으면 None."""
    out = {}
    for rule, words in PICK.items():
        cs = candidates(names, words, plain_spx=(rule == "B_SPX"))
        day = etf_day[etf_day["code"].isin(cs)].dropna(subset=["net_assets"])
        out[rule] = None if day.empty else str(day.sort_values(["net_assets", "code"], ascending=[False, True])["code"].iloc[0])
    return out


def krx_next(d: pd.Timestamp) -> pd.Timestamp:
    """d 다음 한국 거래일(어림): 주말과 해마다 쉬는 12월 31일·1월 1일을 건넌다. 그 밖의 휴장일은 다음 기록 날에 늦게 맞춘다."""
    n = d + pd.offsets.BDay(1)
    while (n.month, n.day) in ((12, 31), (1, 1)) or n.weekday() >= 5:
        n += pd.offsets.BDay(1)
    return n


def jan_state(d: pd.Timestamp, spx: str, small: str) -> str:
    """C1_JAN: d 종가 뒤 '내일(다음 거래일 종가에 체결) 들 것' = 다음 거래일이 1월이면 작은 종목, 아니면 S&P500.
    → 12월 마지막 거래일 신호로 1월 첫 거래일에 들어가고, 1월 마지막 거래일 신호로 2월 첫 거래일에 나온다(14차 C1과 같다)."""
    return small if krx_next(d).month == 1 else spx


def month_end_levels(level: pd.Series, upto: pd.Timestamp) -> pd.Series:
    s = level.dropna()
    s = s[s.index <= upto]
    m = s.groupby(s.index.to_period("M")).last()
    return m


def tilt_target(k: pd.Series, u: pd.Series, month: pd.Period) -> tuple[float | None, float | None]:
    """month 달말에 정하는 K 몫 목표: (K − U)의 12-1개월 수익 차이(달 t−11 ~ t−1 = 달말 t−1 ÷ 달말 t−12). 자료가 모자라면 None."""
    a, b = month - 1, month - 12
    if any(x not in k.index or x not in u.index for x in (a, b)):
        return None, None
    diff = float((k[a] / k[b] - 1) - (u[a] / u[b] - 1))
    lo, mid, hi = TILT["w"]
    return (hi if diff >= TILT["buf"] else lo if diff <= -TILT["buf"] else mid), diff


def ku_levels(inp: R10.Inputs, end: pd.Timestamp) -> tuple[pd.Series, pd.Series]:
    """그날까지의 K(KODEX 200 NAV + 분배금)와 U(그 한국 날보다 이른 마지막 미국 종가 × 환율) 달말 수준."""
    k, _ = R10.kodex_k(inp.idx, inp.etf)
    if k is None:
        return pd.Series(dtype=float), pd.Series(dtype=float)
    k = k.dropna()
    k = k[k.index <= end]
    u = R10.us_on_kr(inp.spy, inp.fx, pd.DatetimeIndex(k.index))
    return month_end_levels(k, end), month_end_levels(u, end)


def tilt_us_ready(inp: R10.Inputs, cal: pd.DatetimeIndex, due: pd.Period) -> bool:
    """due 달말 결정에 쓰는 두 달(due−1·due−12)의 U 달말 값에 필요한 미국 자료가 모두 왔는지. 그 달 거래일이 달력에 없으면 False."""
    months = cal.to_period("M")
    for m in (due - 1, due - 12):
        x = cal[months == m]
        if not len(x) or not us_ready(inp.spy, inp.fx, x.max())[0]:
            return False
    return True


def pending_month(index: dict) -> str | None:
    """아직 못 정한 B1 달말 결정의 달 이름: 마지막 상태의 '정한 달'이 마지막 기록 날 달 − 1보다 앞이면 그 다음 달, 아니면 None."""
    decided = ((index.get("state") or {}).get("B1_TILT") or {}).get("정한 달")
    days = index.get("days")
    if not decided or not days:
        return None
    decided = pd.Period(decided, "M")
    return str(decided + 1) if decided < pd.Timestamp(days[-1]).to_period("M") - 1 else None


def todo_days(cal: pd.DatetimeIndex, done: list[str]) -> list[pd.Timestamp]:
    last = max((pd.Timestamp(d) for d in done), default=START - pd.Timedelta(days=1))
    days = cal[(cal > last) & (cal >= START)]
    return list(days[:MAX_CATCHUP])


def record(inp: R10.Inputs, names: list[pd.DataFrame] | None, store, *, sha: str = "", log=print) -> dict:
    etf = inp.etf
    if etf is None or not len(etf) or not names or any(n is None for n in names):
        log("후보 장부: ETF 자료나 KRX 이름 목록이 없음 → 안 적음")
        return {"적음": 0, "이유": "자료 없음"}
    etf = etf.assign(date=pd.to_datetime(etf["date"]))
    idx_path = f"{ROOT}/index.json"
    index = store.get_json(idx_path, {}) or {}
    done = sorted(index.get("days", []))
    picks = index.get("picks")
    state = index.get("state") or {}
    cal = R10.kr_calendar(inp.idx, etf)                                    # 휴장일에 앞 날을 되풀이한 ETF 줄은 거래일로 안 본다(10차 달력, Codex)
    cal = cal[cal <= etf["date"].max()]
    wrote, reason = 0, None
    for d in todo_days(cal, done):
        path = f"{ROOT}/{d.date()}.json"
        old = store.get_json(path, None)
        if old is not None:                                                  # 지난 실행이 이 날을 적고 index 전에 멈췄다 → 그 기록의 고른 ETF·뒤 상태를 되살린다
            if not old.get("state_after") or not old.get("picks"):
                log(f"후보 장부: {d.date()} 기록에 상태가 없음 → 멈춤(덮어쓰지 않음)")
                reason = "기록에 상태 없음"
                break
            picks = picks or old["picks"]
            state = old["state_after"]
            done.append(str(d.date()))
            continue
        if not picks:
            p = pick(names, etf[etf["date"] == d])
            if any(v is None for v in p.values()):
                log(f"후보 장부: {d.date()}에 고를 ETF가 모자람({sorted(k for k, v in p.items() if v is None)}) → 다음 날 다시")
                break
            picks = p
        spx, small = picks["B_SPX"], picks["C1_JAN"]
        kl, ul = ku_levels(inp, d)
        month = d.to_period("M")
        if "B1_TILT" not in state:                                       # 첫 목표: START 전 마지막 달말에 정한 값(그때까지의 자료만)
            t0, diff0 = tilt_target(kl, ul, month - 1)                     # 자료가 모자라면 0.5로 두고 그 결정은 미룬 채(정한 달 = 그 전 달) 다음 기록 날에 다시
            state["B1_TILT"] = {"K 몫": t0 if t0 is not None else 0.5, "12-1 차이": diff0, "정한 달": str(month - 1 if t0 is not None else month - 2)}
        if "C1_JAN" not in state:
            state["C1_JAN"] = small if d.month == 1 and krx_next(d - pd.offsets.BDay(1)).month == 1 else spx
        tilt_today = state["B1_TILT"]["K 몫"]
        tilt_next, diff, change, late, pending = tilt_today, None, False, False, False
        decided = pd.Period(state["B1_TILT"]["정한 달"], "M")
        due = month if krx_next(d).month != d.month else None              # 달 마지막 거래일 종가 뒤 결정
        if due is None and decided < month - 1:                            # 그 달 마지막 날이 휴장이었거나 자료가 늦었으면 다음 기록 날에 늦게
            due, late = month - 1, True
        if due is not None and decided < due:
            tgt, diff = tilt_target(kl, ul, due) if tilt_us_ready(inp, cal, due) else (None, None)
            if tgt is None:                                                # 자료가 모자람(미국 시세·환율 늦음 포함) → 정한 달을 그대로 두어 다음 기록 날에 다시 정한다
                pending, late = True, False
            else:
                decided = due
                if abs(tgt - tilt_today) > 1e-12:
                    tilt_next, change = tgt, True
        jan_today = state["C1_JAN"]
        jan_next = jan_state(d, spx, small)
        after = {"B1_TILT": {"K 몫": tilt_next, "12-1 차이": diff if diff is not None else state["B1_TILT"].get("12-1 차이"), "정한 달": str(decided)},
                 "C1_JAN": jan_next}
        rec = {"date": str(d.date()), "version": VERSION, "code": sha, "written_at": pd.Timestamp.now(tz="UTC").isoformat(timespec="seconds"),
               "picks": picks,
               "rules": {"B_SPX": {"오늘": spx, "내일": spx}, "E2_QUAL": {"오늘": picks["E2_QUAL"], "내일": picks["E2_QUAL"]},
                         "D1_HDIV": {"오늘": picks["D1_HDIV"], "내일": picks["D1_HDIV"]}, "D2_NDX": {"오늘": picks["D2_NDX"], "내일": picks["D2_NDX"]},
                         "C1_JAN": {"오늘": jan_today, "내일": jan_next},
                         "B1_TILT": {"오늘 K 몫": tilt_today, "내일 K 몫": tilt_next, "내일 맞춤": change, "12-1 차이": diff, "늦게 정함": late,
                                     "결정 미룸": pending}},
               "state_after": after}                                       # 다음 날을 이어 적는 데 필요한 상태 — index가 늦어도 이것으로 되살린다
        store.put_json(path, rec)
        state = after
        done.append(str(d.date()))
        wrote += 1
    index = {"version": VERSION, "start": str(START.date()), "days": sorted(set(done)), "picks": picks, "state": state}
    store.put_json(idx_path, index)
    s = {"적음": wrote, "적은 날 수(전체)": len(index["days"]), "마지막 날": index["days"][-1] if index["days"] else None}
    if reason:
        s["이유"] = reason
    behind = pending_month(index)
    if behind:                                                             # 기록은 계속 나아가 날짜 밀림으로는 안 보인다 → 요약에 달 이름만 드러낸다
        s["결정 미룸"] = behind
        log(f"후보 장부: {behind} 결정 미룸 유지")
    log(f"후보 장부(주문 없음) 요약: {s}")                                  # 신호·ETF 코드는 로그에 안 찍는다(R2에만)
    return s


def main() -> int:
    from quant.dl.store import R2, configured
    if not configured():
        print("후보 장부: R2 키 없음 → 장부를 적지 못함")
        return 1
    if not os.environ.get("DATABASE_URL"):
        print("후보 장부: DATABASE_URL 키 없음 → 장부를 적지 못함")
        return 1
    from quant.kr import krx_index as KI
    try:
        sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip() or "unknown"
        store = R2()
        with dbconn.connect(os.environ["DATABASE_URL"]) as conn:
            inp = R10.load_inputs(conn, store)
        return exit_code(record(inp, [KI.load_names(store, n) for n in NAMES], store, sha=sha), START)
    except Exception as e:  # noqa: BLE001 — 메시지에 종목 코드·자료 이름이 들어갈 수 있어 종류 이름만 찍는다
        print(f"후보 장부: 실패({type(e).__name__})")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
