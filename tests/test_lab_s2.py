"""설계 S2 국내 자격 그릇 수 도구(quant/lab/s2.py) — 19차 s2_bowls와 같은 결과, 수익 없음, 가짜 값만."""
from __future__ import annotations

import json

import pandas as pd
import pytest

from quant.forecast import round17 as R17
from quant.forecast import round18 as R18
from quant.forecast import round19 as R19
from quant.lab import s0 as S0
from quant.lab import s2 as S2

# 날짜는 필요한 만큼만: 상장 1년 경계 앞의 영업일 몇 개 + 경계 줄(TEST11·TEST12) + 마지막 72영업일(60일 창 + 069500 빠지는 날 6일 + 여유).
EARLY = [pd.Timestamp(d) for d in ("2024-01-02", "2024-03-04", "2024-06-03")]
RECENT = list(pd.bdate_range(end="2025-06-30", periods=72))
LAST60 = RECENT[-60:]
B_ON = pd.Timestamp("2024-06-30")     # LAST − 1년(일요일) — TEST11의 첫 줄
B_AFTER = pd.Timestamp("2024-07-01")  # TEST12의 첫 줄

# 코드 → 이름
NAMES = {
    "TEST01": "가짜 미국나스닥100",            # HITEC
    "TEST02": "가짜 필라델피아반도체",          # CHIPS
    "TEST03": "가짜 미국배당다우존스",          # BIGVAL
    "TEST04": "가짜 미국러셀2000",             # SMALL
    "TEST05": "가짜 미국S&P500에너지",         # ENRGY
    "TEST06": "가짜 미국S&P500금융",           # MONEY
    "TEST07": "가짜 미국S&P500산업재",         # MANUF
    "TEST08": "가짜 미국S&P500",               # 대표 S&P500
    "TEST09": "가짜 미국나스닥100 레버리지",    # 제외
    "TEST10": "가짜 미국나스닥100(H)",          # 제외
    "TEST11": "가짜 필라델피아반도체 B",        # 경계: 첫 줄 2024-06-30
    "TEST12": "가짜 필라델피아반도체 C",        # 경계: 첫 줄 2024-07-01
}


def _build(ref069500: bool) -> pd.DataFrame:
    rows = []
    for code, name in NAMES.items():
        dates = [B_ON] + RECENT if code == "TEST11" else [B_AFTER] + RECENT if code == "TEST12" else EARLY + RECENT
        gap = 0.0005 if code == "TEST08" else 0.001
        for i, d in enumerate(dates):
            close = 10000.0 + (i % 7)
            rows.append({"date": d, "code": code, "name": name, "index_name": "", "close": close,
                         "nav": close / (1 + gap), "value": 1e8, "net_assets": 5e10 if code == "TEST08" else 1e9})
    if ref069500:
        rep = set(LAST60[5:8]) | {LAST60[20]}      # 휴장일처럼 앞 날 종가·거래대금 되풀이
        zero = {LAST60[30], LAST60[45]}            # 거래대금 0
        prev = None
        for i, d in enumerate(EARLY + RECENT):
            close, value = 30000.0 + i, 1e9 + i
            if d in rep and prev:
                close, value = prev
            if d in zero:
                value = 0.0
            prev = (close, value)
            rows.append({"date": d, "code": "069500", "name": "가짜 기준지수ETF", "index_name": "", "close": close,
                         "nav": close, "value": value, "net_assets": 1e10})
    return pd.DataFrame(rows)


# 기본 표 두 벌과 LAST 뒤 줄은 모듈을 읽을 때 한 번만 만든다.
BASE = {False: _build(False), True: _build(True)}
FUTURE = pd.DataFrame([{"date": d, "code": c, "name": NAMES[c], "index_name": "", "close": 99999.0, "nav": 1.0,
                        "value": 1.0, "net_assets": 1.0}
                       for d in pd.bdate_range("2025-07-01", periods=10) for c in ("TEST01", "TEST02", "TEST08")])


def make(*, ref069500: bool, weak=(), value_override=None, future=False) -> pd.DataFrame:
    """기본 표를 복사해 거래대금만 바꾸거나(weak = 1백만 원) LAST 뒤 줄을 붙인다."""
    kr = BASE[ref069500].copy()
    vals = {c: 1e6 for c in weak} | dict(value_override or {})
    for c, v in vals.items():
        kr.loc[kr["code"] == c, "value"] = v
    return pd.concat([kr, FUTURE], ignore_index=True) if future else kr


def run(kr, **kw):
    return S2.count(kr, classify=R19.kr_bowl, vessels=list(R19.BOWLS), last=R19.LAST, **kw)


def test_defaults_match_prior_rounds():
    assert S2.WINDOW == R17.S2_WIN
    assert S2.MIN_VALUE == R17.S2_VALUE
    assert S2.GAP_MEAN == R18.S2P_MEAN
    assert S2.GAP_ADD == R18.S2P_ADD
    assert S2.REF_EXCLUDE is R17.S2_EXCLUDE      # 복제가 아니라 19차가 쓰는 그 값
    assert S2._norm is R17._norm
    assert S0.MIN_VESSELS == R19.S2_MIN_BOWLS
    for s in ["미국 S&P500 TR", " a b\tc", None, "가짜 (H)"]:
        assert S2._norm(s) == R17._norm(s)


@pytest.mark.parametrize("ref", [False, True])
@pytest.mark.parametrize("weak", [(), ("TEST06",), ("TEST06", "TEST07")])
def test_same_as_round19(ref, weak):
    kr = make(ref069500=ref, weak=weak)
    r19, c = R19.s2_bowls(kr), run(kr)
    assert r19["ok"] == c["ok"]
    assert r19["pass"] == c["pass"]
    assert r19["bowls"] == c["vessels"]
    assert r19["sp500_median_base"] == c["sp500_median_base"]
    assert r19["days"] == c["days"]
    assert len(c["ok"]) == 7 - len(weak)


def test_069500_changes_days():
    a, b = run(make(ref069500=False)), run(make(ref069500=True))
    assert a["days"] == [str(LAST60[0].date()), str(LAST60[-1].date())]
    assert b["days"][1] == str(LAST60[-1].date())
    assert b["days"][0] != a["days"][0]          # 되풀이·거래대금 0 날이 빠져 60일 창이 더 앞으로 간다


def test_vessel_counts_and_ir_cap():
    assert run(make(ref069500=False, weak=("TEST06", "TEST07")))["ir_cap"] == 0.30   # 5개
    assert run(make(ref069500=False, weak=("TEST07",)))["ir_cap"] == 0.40            # 6개
    assert run(make(ref069500=False, weak=("TEST06", "TEST07")))["pass"] is True
    c = run(make(ref069500=False, weak=("TEST05", "TEST06", "TEST07")))             # 4개
    assert c["pass"] is False and c["ir_cap"] == 0.30


def test_listing_one_year_boundary():
    first = BASE[False].groupby("code")["date"].min()
    assert first["TEST11"] == B_ON == R19.LAST - pd.DateOffset(years=1) and B_ON.dayofweek == 6
    assert first["TEST12"] == B_AFTER
    c = run(make(ref069500=False))["vessels"]["CHIPS"]
    # TEST02(처음부터)·TEST11(2024-06-30 첫 줄) 상장1년, TEST12(2024-07-01 첫 줄)는 빠짐
    assert (c["후보"], c["상장1년"], c["자격"]) == (3, 2, 2)


def test_value_median_just_below_min():
    c = run(make(ref069500=False, value_override={"TEST01": 49_999_999.0}))["vessels"]["HITEC"]
    assert (c["후보"], c["거래대금"], c["자격"]) == (1, 0, 0)
    c = run(make(ref069500=False, value_override={"TEST01": 5e7}))["vessels"]["HITEC"]
    assert c["거래대금"] == 1


@pytest.mark.parametrize("ref", [False, True])
def test_rows_after_last_ignored(ref):
    assert run(make(ref069500=ref, future=True)) == run(make(ref069500=ref))


def test_no_reference_etf():
    kr = make(ref069500=False)
    kr = kr[kr["code"] != "TEST08"]
    c = run(kr)
    assert c["pass"] is False and c["why"] == "국내 S&P500 ETF 없음" and c["vessels"] == {} and c["ok"] == []


@pytest.mark.parametrize("kr", [None, pd.DataFrame()])
def test_empty(kr):
    c = run(kr)
    assert c["pass"] is False and c["why"] == "자료 없음" and c["vessels"] == {}


@pytest.mark.parametrize("ref", [False, True])
def test_result_has_counts_only(ref):
    s = json.dumps(run(make(ref069500=ref)), ensure_ascii=False)
    for bad in [*(f"TEST{i:02d}" for i in range(1, 13)), "가짜", "069500"]:
        assert bad not in s
