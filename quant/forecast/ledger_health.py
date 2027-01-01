"""실시간 장부 빠진 날 점검 — index.json의 날짜 '있음'만 본다.

장부 다섯 개(ledger10·ledger_cand·ledger16·ledger18·ledger21)의 index.json을 달력(r21만 미국 거래일, 나머지 KRX)과
맞춰 빠진 날·영구히 빠진 날·자료 늦음을 날짜와 건수로만 알린다.
날 파일 안의 신호·보유·수익 값은 읽지도 출력하지도 않는다. 주문 코드 없음.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from quant.forecast import ledger10, ledger16, ledger18, ledger21, ledger_cand
from quant.kr.ledger import ROOT as KR_ROOT, shift_ym

# 장부 이름 → (ROOT, START, MAX_CATCHUP, mode). 값은 장부 모듈 상수를 그대로 쓴다.
# mode 근거:
#  r10·cand 'head': ledger10.py·ledger_cand.py todo_days 가 days[:MAX_CATCHUP] (앞쪽 30일)
#  r16·r18 'head': 앞에서부터 새로 30건을 적고 멈춘 뒤 다음 실행에서 이어 감
#  ('tail' = 뒤쪽 30일만 적어 오래된 빈 날을 건너뛰는 방식. 지금 쓰는 장부는 없고 check_one의 처리만 남겨 둔다)
LEDGERS = {
    "r10": (ledger10.ROOT, ledger10.START, ledger10.MAX_CATCHUP, "head"),
    "cand": (ledger_cand.ROOT, ledger_cand.START, ledger_cand.MAX_CATCHUP, "head"),
    "r16": (ledger16.ROOT, ledger16.START, ledger16.MAX_CATCHUP, "head"),
    "r18": (ledger18.ROOT, ledger18.START, ledger18.MAX_CATCHUP, "head"),
    "r21": (ledger21.ROOT, ledger21.START, ledger21.MAX_CATCHUP, "head"),
}
# 미국 거래일 달력(market_calendar.us_sessions)으로 맞추는 장부 — 나머지는 KRX 달력.
# r21 기록 날 = 시작 뒤 미국 거래일, 오늘 한국 날짜의 미국 거래일은 아직 없으므로 어제까지.
US_LEDGERS = {"r21"}

_SEVERITY = ["lost", "missing", "no_index", "stale"]


def _d(x) -> str:
    return pd.Timestamp(x).strftime("%Y-%m-%d")


def check_one(name, index, cal, today, *, catchup, start, mode, stale_weekdays=5) -> dict:
    cal = pd.DatetimeIndex(cal).normalize().sort_values().unique()
    start = pd.Timestamp(start).normalize()
    today = pd.Timestamp(today).normalize()
    data_last = cal.max() if len(cal) else None
    expected = cal[cal >= start] if len(cal) else cal
    exp_s = [_d(x) for x in expected]
    exp_set = set(exp_s)

    has_index = isinstance(index, dict) and isinstance(index.get("days"), list)
    days = sorted(str(x) for x in index["days"]) if has_index else []
    day_set = set(days)

    res = {
        "ledger": name,
        "start": _d(start),
        "mode": mode,
        "recorded": len(day_set & exp_set),
        "expected": len(exp_s),
        "last_recorded": days[-1] if days else None,
        "data_last": _d(data_last) if data_last is not None else None,
        "missing": [],
        "lost": [],
        "extra": sorted(day_set - {_d(x) for x in cal}),
        "stale": False,
        "status": "ok",
    }
    if isinstance(index, dict) and index.get("start") is not None:
        if str(index["start"])[:10] != _d(start):
            res["start_mismatch"] = True

    if data_last is not None:
        nwd = int(np.busday_count((data_last + pd.Timedelta(days=1)).date(),
                                  (today + pd.Timedelta(days=1)).date()))
        res["stale"] = nwd > stale_weekdays

    problems = []
    if exp_s and not has_index:
        problems.append("no_index")
    elif exp_s:
        last = res["last_recorded"]
        recent = {_d(x) for x in cal[-catchup:]} if catchup > 0 else set()
        lost, missing = [], []
        for d in exp_s:
            if d in day_set:
                continue
            if last is not None and d < last:
                lost.append(d)
            elif mode == "tail" and d not in recent:
                lost.append(d)
            else:
                missing.append(d)
        res["lost"], res["missing"] = lost, missing
        if lost:
            problems.append("lost")
        if missing:
            problems.append("missing")
    if res["stale"]:
        problems.append("stale")
    for s in _SEVERITY:
        if s in problems:
            res["status"] = s
            break
    return res


def _fmt(days: list[str], limit: int = 10) -> str:
    if not days:
        return "-"
    s = ",".join(days[:limit])
    return s + (f" 외 {len(days) - limit}일" if len(days) > limit else "")


def summarize(results) -> list[str]:
    out = []
    for r in results:
        line = (
            f"{r['ledger']} {r['status']} 기록 {r['recorded']}/{r['expected']}건"
            f" 마지막 기록 {r['last_recorded'] or '-'} 자료 끝 {r['data_last'] or '-'}"
            f" 빠진 날 {_fmt(r['missing'])} 영구 결손 {_fmt(r['lost'])}"
        )
        if r.get("start_mismatch"):
            line += " 시작일 불일치"
        if r.get("extra"):
            line += f" 달력 밖 {len(r['extra'])}일"
        out.append(line)
    return out


def _old_missing(r, stale_weekdays: int = 5) -> bool:
    """가장 오래된 빠진 날이 자료 끝보다 평일 stale_weekdays일 넘게 앞이면 True(오래 안 채워짐)."""
    if not r["missing"] or not r["data_last"]:
        return False
    n = int(np.busday_count(pd.Timestamp(r["missing"][0]).date(), pd.Timestamp(r["data_last"]).date()))
    return n > stale_weekdays


def check_monthly(start_month, data_months, recorded_months) -> dict:
    """한국 월 장부(quant/kr/ledger.py record_due와 같은 규칙)의 빠진 달 점검 — 달 이름만 쓴다."""
    res = {"ledger": "kr", "start_month": start_month or None, "expected": 0, "recorded": 0,
           "last_recorded": None, "missing": [], "gap": [], "extra": 0, "status": "not_started"}
    if not start_month:
        return res
    data = set(data_months)
    rec = set(recorded_months)
    due, m = [], start_month
    while shift_ym(m, 1) in data:
        due.append(m)
        m = shift_ym(m, 1)
    due_set = set(due)
    done = [x for x in due if x in rec]
    last = max(done) if done else None
    res["expected"], res["recorded"], res["last_recorded"] = len(due), len(done), last
    res["gap"] = [x for x in due if x not in rec and last is not None and x < last]
    res["missing"] = [x for x in due if x not in rec and not (last is not None and x < last)]
    res["extra"] = len(rec - due_set)
    res["status"] = "gap" if res["gap"] else "missing" if res["missing"] else "ok"
    return res


def summarize_monthly(r) -> str:
    return (
        f"{r['ledger']} {r['status']} 기록 {r['recorded']}/{r['expected']}달"
        f" 마지막 기록 {r['last_recorded'] or '-'}"
        f" 빠진 달 {_fmt(r['missing'])} 건너뛴 달 {_fmt(r['gap'])}"
        + (f" 범위 밖 {r['extra']}달" if r.get("extra") else "")
    )


def _run_monthly(store, log, today=None) -> int:
    try:
        start = store.get_json(f"{KR_ROOT}/start.json", None)
        sm = start.get("start_month") if isinstance(start, dict) and start else None
        if not sm or not isinstance(sm, str):
            r = check_monthly(None, [], [])
            log(summarize_monthly(r))
            return 0
        man = store.get_json("kr/px/manifest.json", None)
        data = [k for k in man if isinstance(k, str) and len(k) == 7] if isinstance(man, dict) else []
        if not data:
            log("kr 시세 목록 없음")
            return 1
        dset = set(data)
        rec, m = [], sm
        while shift_ym(m, 1) in dset:
            if store.get_json(f"{KR_ROOT}/{m}.json", None) is not None:
                rec.append(m)
            m = shift_ym(m, 1)
        r = check_monthly(sm, data, rec)
        line = summarize_monthly(r)
        code = 0
        if r["gap"] or len(r["missing"]) >= 2:
            line += " 오래 안 채워짐"
            code = 1
        elif r["missing"]:
            line += " 경고(자료·재무 갱신 기다림·다음 실행이 채울 수 있음)"
        from quant.kr.ledger import overdue
        late = overdue(store, pd.Timestamp(today).date() if today is not None else None)
        if late:
            line += f" 오래 밀린 달 {late}"
            code = 1
        log(line)
        return code
    except Exception as e:  # noqa: BLE001
        log(f"kr 점검 실패 ({type(e).__name__})")
        return 1


def _build_cal(store) -> pd.DatetimeIndex:
    """ledger16.load_prices 와 같은 방법의 KRX 합집합 달력."""
    from quant.forecast import round10 as R10
    from quant.kr import krx_index as KI
    etf = pd.concat([KI.load(store, "etf_all", strict=True), KI.load(store, "etf", strict=True)], ignore_index=True)
    if len(etf):
        etf["date"] = pd.to_datetime(etf["date"])
        etf = etf.drop_duplicates(["date", "code"], keep="last")
    return R10.kr_calendar(KI.load(store, "idx", strict=True), etf)


def us_calendar(start, today) -> pd.DatetimeIndex:
    from quant.market_calendar import us_sessions
    end = pd.Timestamp(today).normalize() - pd.Timedelta(days=1)
    return pd.DatetimeIndex([pd.Timestamp(d) for d in us_sessions(pd.Timestamp(start).date(), end.date())])


def run(store, today, *, cal=None, log=print, stale_weekdays: int = 5, us_cal=None) -> int:
    """장부 다섯 개를 점검해 줄을 찍는다. 장부 이름·status·날짜·건수만 — 예외 메시지·날 파일 내용은 찍지 않는다."""
    code = 0
    try:
        if cal is None:
            cal = _build_cal(store)
        cal = pd.DatetimeIndex(cal)
    except Exception as e:  # noqa: BLE001
        log(f"장부 점검: 달력 만들기 실패 ({type(e).__name__})")
        cal, code = None, 1
    if cal is not None and len(cal) == 0:
        log("장부 점검: 달력 없음")
        cal, code = None, 1
    for name, (root, start, catchup, mode) in (LEDGERS.items() if cal is not None else ()):
        try:
            index = store.get_json(f"{root}/index.json", None)
            if name in US_LEDGERS:
                lcal = pd.DatetimeIndex(us_cal) if us_cal is not None else us_calendar(start, today)
            else:
                lcal = cal
            r = check_one(name, index, lcal, today, catchup=catchup, start=start, mode=mode,
                          stale_weekdays=stale_weekdays)
            line = summarize([r])[0]
            fail = r["status"] in ("lost", "no_index", "stale") or r["stale"]
            last = r["last_recorded"]
            if last and store.get_json(f"{root}/{last}.json", None) is None:
                line += " 마지막 날 파일 없음"
                fail = True
            if _old_missing(r, stale_weekdays):
                line += " 오래 안 채워짐"
                fail = True
            elif r["missing"] and not fail:
                line += " 경고(자료 기다림·다음 실행이 채울 수 있음)"
            if r["stale"]:
                line += " 자료 늦음"
            log(line)
            if fail:
                code = 1
        except Exception as e:  # noqa: BLE001
            log(f"{name} 점검 실패 ({type(e).__name__})")
            code = 1
    if _run_monthly(store, log, today):
        code = 1
    return code


def main() -> int:
    from quant.dl.store import R2, configured
    if not configured():
        print("장부 점검: R2 키 없음 → 점검하지 못함")
        return 1
    today = pd.Timestamp.now(tz="Asia/Seoul").tz_localize(None).normalize()
    return run(R2(), today)


if __name__ == "__main__":
    raise SystemExit(main())
