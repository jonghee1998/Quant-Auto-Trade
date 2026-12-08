import pandas as pd

from quant.forecast import ledger10, ledger16, ledger18, ledger_cand
from quant.forecast import ledger_health as H

HOL = {pd.Timestamp("2027-01-20"), pd.Timestamp("2027-02-10")}  # 가짜 휴장일
CAL = pd.DatetimeIndex([d for d in pd.bdate_range("2027-01-04", "2027-02-26") if d not in HOL])
START = pd.Timestamp("2027-01-04")
TODAY = pd.Timestamp("2027-02-26")


def s(ds):
    return [d.strftime("%Y-%m-%d") for d in ds]


def idx(days, **kw):
    return {"version": "v1", "start": "2027-01-04", "days": days, **kw}


def run(index, mode="head", catchup=30, today=TODAY, start=START, cal=CAL, **kw):
    return H.check_one("T", index, cal, today, catchup=catchup, start=start, mode=mode, **kw)


def test_ok():
    r = run(idx(s(CAL)))
    assert r["status"] == "ok" and r["recorded"] == r["expected"] == len(CAL)
    assert r["missing"] == [] and r["lost"] == [] and r["extra"] == []


def test_tail_day_missing():
    for mode in ("tail", "head"):
        r = run(idx(s(CAL[:-1])), mode=mode)
        assert r["status"] == "missing" and r["missing"] == [s(CAL)[-1]] and r["lost"] == []


def test_gap_before_last_is_lost():
    days = s(CAL)
    gap = days.pop(len(days) - 3)
    for mode in ("tail", "head"):
        r = run(idx(days), mode=mode, catchup=30)
        assert r["status"] == "lost" and r["lost"] == [gap] and r["missing"] == []


def test_tail_old_unrecorded_after_last_is_lost():
    days = s(CAL[:10])  # last 뒤 빈 날이 많음
    r = run(idx(days), mode="tail", catchup=5)
    old = s(CAL[10:-5])
    assert r["lost"] == old
    assert r["missing"] == s(CAL[-5:])


def test_head_old_unrecorded_after_last_is_missing():
    days = s(CAL[:10])
    r = run(idx(days), mode="head", catchup=5)
    assert r["lost"] == [] and r["missing"] == s(CAL[10:])
    assert r["status"] == "missing"


def test_stale_boundary():
    last = CAL.max()  # 2027-02-26 금
    r5 = run(idx(s(CAL)), today=last + pd.Timedelta(days=7))  # 평일 5
    r6 = run(idx(s(CAL)), today=last + pd.Timedelta(days=10))  # 다음다음 월요일 = 평일 6
    assert not r5["stale"] and r5["status"] == "ok"
    assert r6["stale"] and r6["status"] == "stale"


def test_no_index():
    for ix in (None, {"version": "v1"}):
        r = run(ix)
        assert r["status"] == "no_index" and r["missing"] == [] and r["lost"] == []
        assert r["last_recorded"] is None and r["recorded"] == 0


def test_no_expected_days():
    r = run(None, start=pd.Timestamp("2027-03-01"))
    assert r["status"] == "ok" and r["expected"] == 0


def test_extra_only():
    r = run(idx(s(CAL) + ["2027-01-20", "2027-03-05"]))
    assert r["extra"] == ["2027-01-20", "2027-03-05"]
    assert r["status"] == "ok"


def test_start_mismatch():
    r = run({"version": "v1", "start": "2027-01-05", "days": s(CAL)})
    assert r["start_mismatch"] is True
    assert "start_mismatch" not in run(idx(s(CAL)))


def test_priority_lost_first():
    days = s(CAL)
    days.pop(5)
    days.pop()  # 끝 하루도 빠짐
    r = run(idx(days), today=TODAY + pd.Timedelta(days=30))
    assert r["stale"] and r["missing"] and r["lost"]
    assert r["status"] == "lost"


def test_summarize_no_state_values():
    ix = idx(s(CAL[:-1]), state={"보유": "TEST01"})
    lines = H.summarize([run(ix)])
    assert len(lines) == 1
    assert "TEST01" not in lines[0] and "보유" not in lines[0]
    assert "T" in lines[0] and "missing" in lines[0]


def test_summarize_limits_dates():
    r = run(idx(s(CAL[:3])))
    line = H.summarize([r])[0]
    assert "외 " in line and "일" in line


def test_ledgers_match_modules():
    mods = {"r10": ledger10, "cand": ledger_cand, "r16": ledger16, "r18": ledger18}
    for k, m in mods.items():
        assert H.LEDGERS[k][:3] == (m.ROOT, m.START, m.MAX_CATCHUP)
    assert H.LEDGERS["r10"][3] == "tail"
    assert all(H.LEDGERS[k][3] == "head" for k in ("cand", "r16", "r18"))
