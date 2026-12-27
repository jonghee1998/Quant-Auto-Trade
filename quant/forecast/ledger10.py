"""주문 없는 실시간 장부(판정 #270 ②·#280 ⑧·#296): 10차 규칙 B_SPX·B_8020·C1_RM12의 '그날 종가 뒤 신호'를 한국 거래일마다 한 번 적는다.

**주문 코드 없음 — 기록만 한다.** 국장·미장·현금 갈아타기 가족에는 깨끗한 홀드아웃이 남지 않아(판정 #270), 깨끗한 시험은
2026-12-02 이후 앞으로 쌓이는 날뿐이다. 규칙은 10차에서 고정한 그대로(round10.Knobs 기본값)이고 여기서 바꾸지 않는다.

- 자료: 10차와 같은 길 — R2 `kr/idx`·`kr/etf`(KRX) → K = KODEX 200 NAV + 분배금(round10.kodex_k), DB SPY × 원/달러 → U(그 한국 날보다
  이른 마지막 미국 종가), 한국 3개월 금리 → C. 그날(end)까지의 값만 쓴다(round10.build_assets(end=...)).
- 신호: C1은 round10.simulate 그대로(5일 확인·10일 쉬기·여유 3%p). 그날 종가 뒤 결정은 다음 거래일 종가에 체결되므로 '내일 들 것'을 같이
  적는다 — 마지막 날 뒤에 같은 값의 가짜 하루를 붙여, 큐에 든 결정을 그 하루에 꺼낸다. B_8020은 한국 몫과 내일 다시 맞추는지, B_SPX는 늘 U.
- 저장: R2 `ledger/r10/v1/<날>.json` — 한 번 적은 날은 덮어쓰지 않는다. 금액·수량 없음(규칙 이름과 비중만). 공개 로그에는 날짜·건수만(신호 값은 R2에만).
- 빠진 날은 다음 실행에서 그날까지의 자료로 채운다(START 이후, 앞쪽부터 한 번에 최대 MAX_CATCHUP일). 그날 뒤 값은 쓰지 않는다.
- 그날에 필요한 미국 종가·환율이 아직 안 왔으면(live_guard.us_ready) 그날부터는 적지 않고 기다린다.
실행: `python -m quant.forecast.ledger10`(워크플로 ledger, 매일). 평가는 12개월 이상 쌓인 뒤 따로(판정 #270).
"""
from __future__ import annotations

import os
import subprocess

import pandas as pd

from quant import dbconn

from . import round10 as R10
from .live_guard import exit_code, us_ready

VERSION = "v1"                       # 규칙·자료 길이 바뀌면 올린다 → 그날부터 새로 센다
ROOT = f"ledger/r10/{VERSION}"
START = pd.Timestamp("2026-12-02")    # 판정 #270: 이 날 뒤가 깨끗한 시험
MAX_CATCHUP = 30
RULES = ("B_SPX", "B_8020", "C1_RM12")


def extend_one_day(a: R10.Assets) -> R10.Assets:
    """마지막 날 뒤에 같은 값의 가짜 평일 하루를 붙인다(그날 종가 뒤 결정을 '내일'에 꺼내기 위해). 가짜 날의 새 결정은 범위 밖이라 버려진다."""
    nxt = a.days[-1] + pd.offsets.BDay(1)
    days = a.days.append(pd.DatetimeIndex([nxt]))

    def ext(s: pd.Series) -> pd.Series:
        return pd.concat([s, pd.Series([s.iloc[-1]], index=[nxt])])
    return R10.Assets(days, {k: ext(v) for k, v in a.level.items()}, {k: ext(v) for k, v in a.sig.items()}, ext(a.sig_cash), a.k_kind)


def state_8020(a: R10.Assets, start_i: int, lag: int = 1, w: float = 0.8, lo: float = 0.15, hi: float = 0.25) -> tuple[float, bool]:
    """round10.book_8020과 같은 규칙으로 마지막 날 종가 뒤 한국 몫, 그리고 다음 거래일에 다시 맞추는지(띠를 벗어난 날의 lag일 뒤 또는 새해 첫 거래일)."""
    ru = a.level["U"].pct_change(fill_method=None).fillna(0.0).to_numpy()
    rk = a.level["K"].pct_change(fill_method=None).fillna(0.0).to_numpy()
    yr = a.days.year.to_numpy()
    T = len(a.days)
    su, sk, due = w, 1 - w, None
    for i in range(start_i + 1, T):
        su, sk = su * (1 + ru[i]), sk * (1 + rk[i])
        v = su + sk
        if yr[i] != yr[i - 1] or due == i:
            su, sk, due = v * w, v * (1 - w), None
        elif due is None and not (lo <= sk / v <= hi):
            due = i + lag
    nxt = a.days[-1] + pd.offsets.BDay(1)
    return float(sk / (su + sk)), bool(due == T or nxt.year != a.days[-1].year)


def signals_on(inp: R10.Inputs, k: pd.Series, end: pd.Timestamp) -> dict:
    """end(한국 거래일) 종가 뒤 신호. end까지의 자료만."""
    a = R10.build_assets(k, inp.spy, inp.fx, inp.rate, end=end, k_kind=R10.K_NAV)
    day = a.days[-1]
    kn = R10.Knobs()
    res = R10.run_rules(extend_one_day(a), kn, ["C1_RM12"])
    held = res["C1_RM12"]["held"]
    share, due = state_8020(a, R10.first_index(a, kn), kn.lag)
    u_last = a.level["U"].dropna().index.max()
    return {"date": str(day.date()),
            "rules": {"B_SPX": {"오늘": "U", "내일": "U"}, "C1_RM12": {"오늘": held[-2], "내일": held[-1]},
                      "B_8020": {"한국 몫": round(share, 4), "내일 다시 맞춤": due}},
            "data": {"K 마지막 날": str(day.date()), "U 마지막 값의 날": str(u_last.date()) if u_last == u_last else None,
                     "SPY 마지막 날": str(inp.spy.index.max().date()) if len(inp.spy) else None,
                     "환율 마지막 날": str(inp.fx.dropna().index.max().date()) if len(inp.fx.dropna()) else None,
                     "금리 마지막 달": str(inp.rate.dropna().index.max().date()) if len(inp.rate.dropna()) else None}}


def todo_days(cal: pd.DatetimeIndex, done: list[str], today_last: pd.Timestamp) -> list[pd.Timestamp]:
    """아직 안 적은 한국 거래일(START 이후, 마지막으로 적은 날 뒤, 자료 끝까지)을 앞쪽부터 MAX_CATCHUP일. 처음이면 START부터."""
    last = max((pd.Timestamp(d) for d in done), default=START - pd.Timedelta(days=1))
    days = cal[(cal > last) & (cal >= START) & (cal <= today_last)]
    return list(days[:MAX_CATCHUP])


def record(inp: R10.Inputs, store, *, sha: str = "", log=print) -> dict:
    k, kinfo = R10.kodex_k(inp.idx, inp.etf)
    if k is None or k.dropna().empty:
        log("장부: K(KODEX 200) 자료 없음 → 안 적음")
        return {"적음": 0, "이유": "K 없음"}
    k = k.dropna()
    idx_path = f"{ROOT}/index.json"
    index = store.get_json(idx_path, {}) or {}
    done = sorted(index.get("days", []))
    cal = pd.DatetimeIndex(k.index)
    days = todo_days(cal, done, cal.max())
    wrote, waiting = 0, None
    for d in days:
        path = f"{ROOT}/{d.date()}.json"
        if store.get_json(path, None) is not None:                         # 한 번 적은 날은 그대로
            done.append(str(d.date()))
            continue
        ready, why = us_ready(inp.spy, inp.fx, d)
        if not ready:                                                       # 옛 미국 값으로 적으면 고칠 수 없다 → 이 날과 뒤 날은 다음 실행에
            waiting = str(d.date())
            log(f"장부: {waiting} 기다림({why})")
            break
        rec = signals_on(inp, k, d) | {"version": VERSION, "code": sha, "written_at": pd.Timestamp.now(tz="UTC").isoformat(timespec="seconds"),
                                         "k_info": {kk: v for kk, v in (kinfo or {}).items() if isinstance(v, (str, int, float))}}
        store.put_json(path, rec)
        done.append(str(d.date()))
        wrote += 1
    index = {"version": VERSION, "start": str(START.date()), "days": sorted(set(done))}
    store.put_json(idx_path, index)
    s = {"적음": wrote, "적은 날 수(전체)": len(index["days"]), "마지막 날": index["days"][-1] if index["days"] else None}
    if waiting:
        s["기다림"] = waiting
    log(f"장부(주문 없음) 요약: {s}")                                       # 신호 값은 로그에 안 찍는다(R2에만)
    return s


def main() -> int:
    from quant.dl.store import R2, configured
    if not configured():
        print("장부: R2 키 없음 → 장부를 적지 못함")
        return 1
    if not os.environ.get("DATABASE_URL"):
        print("장부: DATABASE_URL 키 없음 → 장부를 적지 못함")
        return 1
    try:
        sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip() or "unknown"
        with dbconn.connect(os.environ["DATABASE_URL"]) as conn:
            inp = R10.load_inputs(conn, R2())
        return exit_code(record(inp, R2(), sha=sha), START)
    except Exception as e:  # noqa: BLE001 — 메시지에 종목 코드·자료 이름이 들어갈 수 있어 종류 이름만 찍는다
        print(f"장부: 실패({type(e).__name__})")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
