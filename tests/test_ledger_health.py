import pandas as pd
import pytest

from quant.forecast import ledger10, ledger16, ledger18, ledger21, ledger_cand
from quant.forecast import ledger_health as H

HOL = {pd.Timestamp("2027-01-20"), pd.Timestamp("2027-02-10")}  # 가짜 휴장일
CAL = pd.DatetimeIndex([d for d in pd.bdate_range("2027-01-04", "2027-02-26") if d not in HOL])
START = pd.Timestamp("2027-01-04")
TODAY = pd.Timestamp("2027-02-26")
# 가짜 미국 달력: 한국 휴장 1-20·2-10은 미국 거래일, 미국 휴장 2-15는 한국 거래일
US_CAL = pd.DatetimeIndex([d for d in pd.bdate_range("2027-01-04", "2027-02-26") if d != pd.Timestamp("2027-02-15")])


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
    mods = {"r10": ledger10, "cand": ledger_cand, "r16": ledger16, "r18": ledger18, "r21": ledger21}
    for k, m in mods.items():
        assert H.LEDGERS[k][:3] == (m.ROOT, m.START, m.MAX_CATCHUP)
    assert set(H.LEDGERS) == set(mods) and all(H.LEDGERS[k][3] == "head" for k in mods)


# ---- run / main (가짜 저장소·합성 달력) ----
import json  # noqa: E402


class St:
    def __init__(self, files=None):
        self.j = files or {}

    def get_json(self, k, d=None):
        return json.loads(json.dumps(self.j[k])) if k in self.j else d

    def put_json(self, k, v):
        self.j[k] = v


def full_store(drop_last=0, only=None):
    j = {}
    for name, (root, start, _c, _m) in H.LEDGERS.items():
        days = s(US_CAL if name in H.US_LEDGERS else CAL)
        if name == only and drop_last:
            days = days[:len(days) - drop_last]
        j[f"{root}/index.json"] = {"version": "v1", "start": "2027-01-04", "days": days}
        for d in days:
            j[f"{root}/{d}.json"] = {"state": "TEST01"}
    return j


def go(store, cal=CAL, us_cal=US_CAL):
    out = []
    code = H.run(store, TODAY, cal=cal, log=out.append, us_cal=us_cal)
    return code, out


def patch_starts(monkeypatch):
    monkeypatch.setattr(H, "LEDGERS", {k: (r, START, c, m) for k, (r, _s, c, m) in H.LEDGERS.items()})


def test_run_all_ok(monkeypatch):
    patch_starts(monkeypatch)
    code, out = go(St(full_store()))
    assert code == 0 and len(out) == 6
    assert all(" ok " in ln for ln in out[:5]) and out[-1].startswith("kr not_started")


def test_run_lost(monkeypatch):
    patch_starts(monkeypatch)
    j = full_store()
    j[f"{H.LEDGERS['r16'][0]}/index.json"]["days"].remove(s(CAL)[5])
    code, out = go(St(j))
    assert code == 1 and any(" lost " in ln for ln in out)


def test_run_recent_missing_warns(monkeypatch):
    patch_starts(monkeypatch)
    code, out = go(St(full_store(drop_last=2, only="r18")))
    assert code == 0
    assert any("경고" in ln for ln in out if ln.startswith("r18"))


def test_run_old_missing_fails(monkeypatch):
    patch_starts(monkeypatch)
    code, out = go(St(full_store(drop_last=8, only="r16")))
    assert code == 1 and any("오래 안 채워짐" in ln for ln in out)


def test_run_last_file_missing(monkeypatch):
    patch_starts(monkeypatch)
    j = full_store()
    del j[f"{H.LEDGERS['cand'][0]}/{s(CAL)[-1]}.json"]
    code, out = go(St(j))
    assert code == 1 and any("마지막 날 파일 없음" in ln for ln in out)


def test_run_no_calendar():
    code, out = go(St(), cal=pd.DatetimeIndex([]))
    assert code == 1 and any("달력 없음" in ln for ln in out)


def test_run_log_has_no_state_or_exception_text(monkeypatch):
    patch_starts(monkeypatch)
    code, out = go(St(full_store()))
    assert not any("TEST01" in ln for ln in out)

    class Bad:
        def get_json(self, k, d=None):
            raise RuntimeError("비밀메시지XYZ")

    code, out = go(Bad())
    assert code == 1
    text = "\n".join(out)
    assert "비밀메시지XYZ" not in text and "RuntimeError" in text


def test_main_unconfigured(monkeypatch):
    import quant.dl.store as S
    monkeypatch.setattr(S, "configured", lambda: False)
    assert H.main() == 1


# ---- 한국 월 장부(kr/ledger/v1) 점검 ----
from quant.kr.ledger import ROOT as KR  # noqa: E402


def kr_store(start="2027-01", data=("2027-01", "2027-02", "2027-03", "2027-04"), rec=()):
    j = full_store()
    if start is not None:
        j[f"{KR}/start.json"] = {"start_month": start, "x": "TEST01"}
    if data is not None:
        j["kr/px/manifest.json"] = {m: 123456 for m in data}
    for m in rec:
        j[f"{KR}/{m}.json"] = {"picks": ["TEST01"], "ret": 123456}
    return j


def kr_go(j, monkeypatch):
    patch_starts(monkeypatch)
    code, out = go(St(j))
    return code, out[5:], out


def test_monthly_not_started_variants(monkeypatch):
    for extra in (None, {}, {"other": 1}, {"start_month": ""}):
        j = kr_store(start=None)
        if extra is not None:
            j[f"{KR}/start.json"] = extra
        code, kl, _ = kr_go(j, monkeypatch)
        assert code == 0 and len(kl) == 1 and kl[0].startswith("kr not_started")


def test_monthly_ok_and_last_month_not_due():
    r = H.check_monthly("2027-01", ["2027-01", "2027-02", "2027-03", "2027-04"], ["2027-01", "2027-02", "2027-03"])
    assert r["status"] == "ok" and r["expected"] == 3 and r["recorded"] == 3 and r["last_recorded"] == "2027-03"
    r = H.check_monthly("2027-01", ["2027-01", "2027-02"], ["2027-01", "2027-02"])
    assert r["expected"] == 1 and r["extra"] == 1 and r["status"] == "ok"


def test_monthly_missing_one_warns(monkeypatch):
    code, kl, _ = kr_go(kr_store(rec=("2027-01", "2027-02")), monkeypatch)
    assert code == 0 and "kr missing" in kl[0] and "경고" in kl[0] and "2027-03" in kl[0]


def test_monthly_missing_two_fails(monkeypatch):
    code, kl, _ = kr_go(kr_store(rec=("2027-01",)), monkeypatch)
    assert code == 1 and "오래 안 채워짐" in kl[0]


def test_monthly_gap_fails(monkeypatch):
    code, kl, _ = kr_go(kr_store(rec=("2027-01", "2027-03")), monkeypatch)
    assert code == 1 and "kr gap" in kl[0] and "건너뛴 달 2027-02" in kl[0]
    r = H.check_monthly("2027-01", ["2027-01", "2027-02", "2027-03", "2027-04"], ["2027-01", "2027-03"])
    assert r["gap"] == ["2027-02"] and r["missing"] == []


def test_monthly_extra_before_start():
    r = H.check_monthly("2027-02", ["2027-01", "2027-02", "2027-03"], ["2027-01", "2027-02"])
    assert r["extra"] == 1 and r["expected"] == 1 and r["recorded"] == 1 and r["status"] == "ok"


def test_monthly_no_manifest(monkeypatch):
    code, kl, _ = kr_go(kr_store(data=None), monkeypatch)
    assert code == 1 and "시세 목록 없음" in kl[0]
    for bad in ([], {}, {"abc": 1, "2027-1": 1}):
        j = kr_store()
        j["kr/px/manifest.json"] = bad
        code, kl, _ = kr_go(j, monkeypatch)
        assert code == 1 and "시세 목록 없음" in kl[0]


def _od(today, monkeypatch, data=("2027-01", "2027-02"), **kw):
    patch_starts(monkeypatch)
    out = []
    code = H.run(St(kr_store(data=data, rec=())), pd.Timestamp(today), cal=CAL, log=out.append)
    return code, out


def test_monthly_overdue_boundary(monkeypatch):
    # 시작 달 2027-01 의 다음 달 시세가 없어 '적을 차례'가 아니다. 월말 01-31 + 20일 = 02-20
    code, out = _od("2027-02-20", monkeypatch, data=("2027-01",))
    assert code == 0 and "오래 밀린 달" not in out[-1]
    code, out = _od("2027-02-21", monkeypatch, data=("2027-01",))
    assert code == 1 and "오래 밀린 달 2027-01" in out[-1]


def test_monthly_overdue_exception_hidden(monkeypatch):
    import quant.kr.ledger as KL

    def boom(store, today=None):
        raise ValueError("SECRET-TEXT")

    monkeypatch.setattr(KL, "overdue", boom)
    code, out = _od("2027-02-26", monkeypatch)
    text = "\n".join(out)
    assert code == 1 and "SECRET-TEXT" not in text and "kr 점검 실패 (ValueError)" in text


class FrameSt(St):
    """합성 parquet(가짜 줄)을 주되 gone 에 든 보관 이름의 해 파일만 없다."""
    def __init__(self, files, gone=()):
        super().__init__(files)
        self.gone = set(gone)

    def get_frame(self, k):
        what = k.split("/")[1]
        if what in self.gone:
            return None
        n = len(CAL)
        if what == "idx":
            return pd.DataFrame({"date": list(CAL), "code": "TEST01", "close": 1.0})
        return pd.DataFrame({"date": list(CAL), "code": "069500", "name": "가짜종목A",
                             "close": [100.0 + i for i in range(n)], "value": 1000.0})


def _cal_store():
    j = kr_store(rec=("2027-01", "2027-02", "2027-03"))
    for w in ("idx", "etf_all", "etf"):
        j[f"kr/{w}/manifest.json"] = {"2027-01": 5}   # 목록에는 있는데 parquet 은 gone 이 정함
    return j


@pytest.mark.parametrize("gone", [("idx",), ("etf",), ("etf_all",), ("idx", "etf_all", "etf")])
def test_run_missing_year_parquet_fails_calendar(monkeypatch, gone):
    patch_starts(monkeypatch)
    out = []
    code = H.run(FrameSt(_cal_store(), gone), TODAY, log=out.append)
    assert code == 1 and "달력 만들기 실패 (RuntimeError)" in out[0]
    assert out[-1].startswith("kr ok") and len(out) == 2


def test_run_calendar_ok_when_all_year_parquets_present(monkeypatch):
    patch_starts(monkeypatch)
    j = _cal_store()
    j.update(full_store())
    out = []
    code = H.run(FrameSt(j), TODAY, log=out.append)
    assert code == 0 and not any("달력 만들기 실패" in ln for ln in out)
    assert any(" ok " in ln for ln in out[:4])


def test_monthly_ignores_non_month_keys(monkeypatch):
    j = kr_store(rec=("2027-01", "2027-02", "2027-03"))
    j["kr/px/manifest.json"].update({"abc": 1, "2027-1": 1, "2027-04-01": 1})
    code, kl, _ = kr_go(j, monkeypatch)
    assert code == 0 and kl[0].startswith("kr ok") and "3/3달" in kl[0]


def test_monthly_year_boundary():
    r = H.check_monthly("2026-12", ["2026-12", "2027-01", "2027-02"], ["2026-12"])
    assert r["expected"] == 2 and r["missing"] == ["2027-01"] and r["status"] == "missing"


def test_monthly_exception_hidden(monkeypatch):
    patch_starts(monkeypatch)

    class KBad(St):
        def get_json(self, k, d=None):
            if k.startswith("kr/"):
                raise RuntimeError("SECRET-TEXT")
            return super().get_json(k, d)

    code, out = go(KBad(full_store()))
    text = "\n".join(out)
    assert code == 1 and "SECRET-TEXT" not in text and "kr 점검 실패 (RuntimeError)" in text
    assert len(out) == 6 and all(" ok " in ln for ln in out[:5])


def test_monthly_calendar_failure_still_prints_kr(monkeypatch):
    def boom(store):
        raise RuntimeError("SECRET-TEXT")

    monkeypatch.setattr(H, "_build_cal", boom)
    out = []
    code = H.run(St(kr_store(rec=("2027-01", "2027-02", "2027-03"))), TODAY, log=out.append)
    assert code == 1 and "달력 만들기 실패" in out[0] and out[-1].startswith("kr ok") and len(out) == 2
    assert "SECRET-TEXT" not in "\n".join(out)


def test_monthly_log_has_no_other_values(monkeypatch):
    code, kl, out = kr_go(kr_store(rec=("2027-01", "2027-02", "2027-03")), monkeypatch)
    assert code == 0
    text = "\n".join(out)
    assert "TEST01" not in text and "123456" not in text


# ---- 점검 범위: 새 장부 모듈이 LEDGERS에서 빠지면 실패 ----
import re
from pathlib import Path

_ROOT_RE = re.compile(r'^ROOT\s*=\s*f"(ledger/[A-Za-z0-9_]+/\{VERSION\})"\s*$', re.M)
_FORECAST = Path(__file__).resolve().parent.parent / "quant" / "forecast"


def _roots_in(files):
    """(파일 이름, 소스 글자) 목록에서 모듈 수준 ROOT 형식을 가진 장부의 '파일 이름→ROOT' 를 돌려준다."""
    out = {}
    for fname, src in files:
        m = _ROOT_RE.search(src)
        if m:
            out[fname] = m.group(1)
    return out


def _uncovered(files, ledgers):
    """LEDGERS 에 없는 장부 ROOT 를 가진 파일 이름 목록."""
    have = {v[0].replace("/v1", "/{VERSION}") for v in ledgers.values()}
    return sorted(f for f, r in _roots_in(files).items() if r not in have)




def _forecast_files():
    return [(p.name, p.read_text(encoding="utf-8"))
            for p in sorted(_FORECAST.glob("ledger*.py")) if p.name != "ledger_health.py"]


def test_scope_all_forecast_ledgers_in_ledgers():
    files = _forecast_files()
    # 형식이 달라 정규식으로 못 가르는 ledger*.py 가 없어야 한다
    assert set(_roots_in(files)) == {f for f, _ in files}
    assert len(files) >= 4
    assert _uncovered(files, H.LEDGERS) == []
    roots = {r.replace("{VERSION}", "v1") for r in _roots_in(files).values()}
    assert roots == {v[0] for v in H.LEDGERS.values()}


def test_scope_negative_fake_module_detected():
    fake = [("ledger99.py", 'VERSION = "v1"\nROOT = f"ledger/r99/{VERSION}"\n')]
    assert _uncovered(fake, H.LEDGERS) == ["ledger99.py"]
    assert _uncovered(fake + _forecast_files(), H.LEDGERS) == ["ledger99.py"]


def test_scope_kr_root_matches_prefix():
    src = (_FORECAST.parent / "kr" / "ledger.py").read_text(encoding="utf-8")
    assert re.search(r'^ROOT\s*=\s*f"kr/ledger/\{RULES_VERSION\}"', src, re.M)
    assert H.KR_ROOT == "kr/ledger/v1"


# ---- r21: 미국 거래일 달력 ----
def test_r21_missing_us_session_reported_and_fails(monkeypatch):
    patch_starts(monkeypatch)
    j = full_store()
    root = H.LEDGERS["r21"][0]
    j[f"{root}/index.json"]["days"].remove("2027-01-13")
    code, out = go(St(j))
    line = next(ln for ln in out if ln.startswith("r21"))
    assert code == 1 and " lost " in line and "2027-01-13" in line


def test_r21_korea_closed_us_open_counts_missing_but_us_closed_does_not(monkeypatch):
    patch_starts(monkeypatch)
    j = full_store()
    root = H.LEDGERS["r21"][0]
    assert "2027-01-20" in j[f"{root}/index.json"]["days"] and "2027-02-15" not in j[f"{root}/index.json"]["days"]
    code, out = go(St(j))                                              # 미국 휴장·한국 거래일 2-15가 없어도 정상
    assert code == 0 and any(ln.startswith("r21 ok ") for ln in out)
    j[f"{root}/index.json"]["days"].remove("2027-01-20")               # 한국 휴장이지만 미국 거래일
    code, out = go(St(j))
    assert code == 1 and "2027-01-20" in next(ln for ln in out if ln.startswith("r21"))


def test_us_calendar_default_ends_yesterday():
    cal = H.us_calendar("2027-01-04", "2027-01-08")
    assert [d.strftime("%Y-%m-%d") for d in cal] == ["2027-01-04", "2027-01-05", "2027-01-06", "2027-01-07"]
    assert len(H.us_calendar("2027-01-04", "2027-01-03")) == 0
