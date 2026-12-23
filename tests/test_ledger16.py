"""16차 실시간 장부 P2·P3·P4(설계 #331): 합성 종가·가짜 ETF 코드만, 인터넷 없음."""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from quant.forecast import ledger16 as L
from quant.forecast import ml16 as ML

CODES = {"U": "TEST01", "NDX": "TEST02", "HDIV": "TEST03", "QUAL": "TEST04"}


class St:
    def __init__(self):
        self.j = {}

    def get_json(self, k, d=None):
        return json.loads(json.dumps(self.j[k])) if k in self.j else d

    def put_json(self, k, v):
        self.j[k] = json.loads(json.dumps(v))


def fake_model(coef=(1.0, 0, 0, 0, 0, 0)) -> dict:
    """릿지 = 지난 1개월 상대수익을 그대로 예측(모멘텀), 부스팅 = 0. 표준화 없음."""
    return {"feats": ML.FEATS, "mu": {f: 0.0 for f in ML.FEATS}, "sd": {f: 1.0 for f in ML.FEATS},
            "ridge": {"coef": list(coef), "intercept": 0.0}, "hgb": [{"baseline": 0.0, "trees": []}]}


def prices(seed: int = 2, end: str = "2027-03-31", trend_ndx: float = 0.0008) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    days = pd.bdate_range("2023-01-02", end)
    u = 100 * np.exp(np.cumsum(rng.normal(0.0004, 0.01, len(days))))
    return pd.DataFrame({"U": u, "NDX": u * np.exp(np.cumsum(rng.normal(trend_ndx - 0.0004, 0.006, len(days)))),
                         "HDIV": u * np.exp(np.cumsum(rng.normal(-0.0002, 0.005, len(days)))),
                         "QUAL": u * np.exp(np.cumsum(rng.normal(0.0001, 0.004, len(days))))}, index=days)


def test_p2_band_and_cooldown():
    assert L.p2_target({"u_ma": 1.02, "rel": 0.03}, "U") == "NDX"
    assert L.p2_target({"u_ma": 1.005, "rel": 0.03}, "U") == "U"                     # 띠 안 → 그대로
    assert L.p2_target({"u_ma": 1.005, "rel": 0.01}, "NDX") == "NDX"
    assert L.p2_target({"u_ma": 0.98, "rel": 0.05}, "NDX") == "U" and L.p2_target({"u_ma": 1.05, "rel": -0.03}, "NDX") == "U"
    assert L.p2_step("U", 0, {"u_ma": 1.02, "rel": 0.03}) == ("NDX", True, L.COOL)
    assert L.p2_step("NDX", 3, {"u_ma": 0.9, "rel": -0.1}) == ("NDX", False, 2)         # 쉬는 날에는 안 바꿈


def test_p2_relative_return_uses_shared_dates():
    """한쪽(NDX) 옛 값이 빠져도 상대수익은 같은 두 날짜로 잰다 — 같은 길을 걸은 두 다리는 상대 0(Codex #332)."""
    days = pd.bdate_range("2025-01-01", periods=300)
    path = 100 * np.exp(np.linspace(0, 0.3, len(days)))
    px = pd.DataFrame({"U": path, "NDX": path, "HDIV": path, "QUAL": path}, index=days)
    px.loc[days[200], "NDX"] = np.nan
    sig = L.p2_signal(px, days[-1])
    assert sig is not None and abs(sig["rel"]) < 1e-12
    px.loc[days[-1 - L.REL_N], "NDX"] = np.nan                                        # 기준 날 값이 없으면 신호 없음
    assert L.p2_signal(px, days[-1]) is None


def test_month_levels_same_date():
    """달말 수준은 그릇마다 따로 '마지막 값'을 고르지 않고 같은 날짜(U가 있는 마지막 거래일) 값만 — 그날 빠진 그릇은 그 달 빈 값."""
    px = prices()
    me = pd.Timestamp("2026-11-30")
    px.loc[me, "NDX"] = np.nan
    ml = L.month_levels(px, pd.Timestamp("2026-12-15"))
    assert np.isnan(ml.loc[pd.Period("2026-11", "M"), "NDX"]) and ml.loc[pd.Period("2026-11", "M"), "U"] == px.at[me, "U"]


def test_record_once_catchup_and_restore():
    px = prices()
    st = St()
    s1 = L.record(px, CODES, fake_model(), "h1", st, log=lambda *_: None)
    assert s1["적음"] == L.MAX_CATCHUP and st.j[f"{L.ROOT}/index.json"]["days"][0] == str(L.START.date())
    first = st.j[f"{L.ROOT}/{L.START.date()}.json"]
    assert set(first["lines"]) == set(L.LINES) and first["codes"] == CODES and "state_after" in first
    st.j[f"{L.ROOT}/{L.START.date()}.json"]["lines"]["P2_TRNDX"]["오늘"] = "바꿈"
    del st.j[f"{L.ROOT}/index.json"]                                                   # 기록 뒤·index 전에 멈춘 셈
    L.record(px, CODES, fake_model(), "h1", st, log=lambda *_: None)
    assert st.j[f"{L.ROOT}/{L.START.date()}.json"]["lines"]["P2_TRNDX"]["오늘"] == "바꿈"   # 덮어쓰지 않음
    clean = St()
    for _ in range(3):
        L.record(px, CODES, fake_model(), "h1", clean, log=lambda *_: None)
    k = sorted(clean.j[f"{L.ROOT}/index.json"]["days"])[45]                         # 두 번째 실행(되살린 뒤)이 적은 날
    assert st.j[f"{L.ROOT}/{k}.json"]["lines"] == clean.j[f"{L.ROOT}/{k}.json"]["lines"]    # 되살린 상태로 이어 적어도 같다


def test_record_without_state_reports_reason():
    """상태 없는 기록을 만나면 앞서 되살린 날의 index만 저장하고 '이유'를 돌려준다(그 뒤 날은 적지 않는다)."""
    st, days = St(), ["2026-12-07", "2026-12-08", "2026-12-09"]
    L.record(prices(end=days[-1]), CODES, fake_model(), "h1", st, log=lambda *_: None)
    del st.j[f"{L.ROOT}/index.json"], st.j[f"{L.ROOT}/{days[2]}.json"]["state_after"]
    before = {k: v for k, v in st.j.items()}
    s = L.record(prices(end="2026-12-15"), CODES, fake_model(), "h1", st, log=lambda *_: None)
    assert s["이유"] == "기록에 상태 없음" and s["적음"] == 0 and s["마지막 날"] == days[1]
    assert st.j[f"{L.ROOT}/index.json"]["days"] == days[:2]
    assert {k: v for k, v in st.j.items() if not k.endswith("index.json")} == before


def test_model_hash_and_codes_must_match():
    px = prices()
    st = St()
    L.record(px, CODES, fake_model(), "h1", st, log=lambda *_: None)
    assert L.record(px, CODES, fake_model(), "다른해시", st, log=lambda *_: None)["이유"] == "모델 해시 다름"
    assert L.record(px, CODES | {"NDX": "TEST09"}, fake_model(), "h1", st, log=lambda *_: None)["이유"] == "그릇 다름"
    assert L.record(px, CODES, None, None, St(), log=lambda *_: None)["이유"] == "모델 없음"
    del st.j[f"{L.ROOT}/index.json"]                                                   # index가 사라져도 되살리는 기록이 지킨다
    assert L.record(px, CODES, fake_model(), "다른해시", st, log=lambda *_: None)["이유"] == "되살린 기록의 모델·그릇 다름"
    assert L.record(px, CODES | {"QUAL": "TEST09"}, fake_model(), "h1", st, log=lambda *_: None)["이유"] == "되살린 기록의 모델·그릇 다름"


def test_month_end_decisions_and_listing_rule():
    px = prices()
    d = pd.Timestamp("2027-01-29")
    preds = L.p3_preds(fake_model(), "ridge", px, d)
    assert set(preds) == {"U", "NDX", "HDIV", "QUAL"} and preds["U"] == 0.0
    young = px.copy()
    young.loc[:"2026-03-31", "QUAL"] = np.nan                                         # 상장 10개월 → 못 고름
    assert "QUAL" not in L.p3_preds(fake_model(), "ridge", young, d)
    assert L.p3_target({"U": 0.0, "NDX": -0.01, "HDIV": -0.002}, "NDX") == "U"        # 모두 0 이하 → U
    assert L.p3_target({"U": 0.0, "NDX": 0.004, "HDIV": 0.002}, "U") == "NDX"
    assert L.p3_target({"U": 0.0, "NDX": 0.004, "HDIV": 0.002}, "HDIV") == "HDIV"      # 0.3%p 넘게 높지 않으면 그대로
    st = St()
    for _ in range(4):
        L.record(px, CODES, fake_model(), "h1", st, log=lambda *_: None)
    recs = [st.j[f"{L.ROOT}/{x}.json"] for x in st.j[f"{L.ROOT}/index.json"]["days"]]
    per_month: dict = {}
    for r in recs:
        dd = pd.Timestamp(r["date"])
        p3 = r["lines"]["P3_RIDGE"]
        if p3["예측"] is not None:
            assert L.is_month_end(dd) and not p3["늦게 정함"]                           # 달 마지막 거래일에 정함(합성 달력엔 달말 휴장 없음)
            per_month[dd.to_period("M")] = per_month.get(dd.to_period("M"), 0) + 1
        else:
            assert p3["내일"] == p3["오늘"] or p3["내일"] == "U"
    assert per_month and all(v == 1 for v in per_month.values())                      # 달마다 한 번만(합성 12/31처럼 달말로 보이는 날이 또 와도)


def test_month_end_holiday_decides_late_and_missing_etf_day_waits():
    """달 마지막 평일이 휴장이면 다음 달 첫 기록 날에 그 달 실제 마지막 거래일 값으로 늦게 정하고(Codex #332),
    지수 달력에는 있는데 ETF 자료가 아직 없는 날은 건너뛰지 않고 기다린다."""
    px = prices()
    px = px.drop(pd.Timestamp("2027-01-29"))                                         # 1월 마지막 평일이 휴장인 셈
    st = St()
    for _ in range(4):
        L.record(px, CODES, fake_model(), "h1", st, log=lambda *_: None)
    jan28 = st.j[f"{L.ROOT}/2027-01-28.json"]["lines"]["P3_RIDGE"]
    feb1 = st.j[f"{L.ROOT}/2027-02-01.json"]["lines"]["P3_RIDGE"]
    assert jan28["예측"] is None and feb1["늦게 정함"] and feb1["신호 날"] == "2027-01-28" and feb1["예측"] is not None
    gap = prices()
    hole = pd.Timestamp("2026-12-15")
    gap.loc[hole, :] = np.nan                                                         # 그날 ETF 자료가 아직 안 옴
    g = St()
    L.record(gap, CODES, fake_model(), "h1", g, log=lambda *_: None)
    assert g.j[f"{L.ROOT}/index.json"]["days"][-1] < str(hole.date())                 # 그 앞에서 멈춤(건너뛰지 않음)
    L.record(prices(), CODES, fake_model(), "h1", g, log=lambda *_: None)
    assert f"{L.ROOT}/{hole.date()}.json" in g.j                                      # 자료가 오면 그날부터 이어 적음


def test_future_prices_do_not_change_past_decisions():
    px = prices(end="2027-02-26")
    T = pd.Timestamp("2027-01-15")
    a, b = St(), St()
    for _ in range(3):
        L.record(px, CODES, fake_model(), "h1", a, log=lambda *_: None)
    shaken = px.copy()
    rng = np.random.default_rng(9)
    shaken.loc[shaken.index > T] = rng.uniform(1, 500, shaken.loc[shaken.index > T].shape)
    for _ in range(3):
        L.record(shaken, CODES, fake_model(), "h1", b, log=lambda *_: None)
    days = [x for x in a.j[f"{L.ROOT}/index.json"]["days"] if pd.Timestamp(x) <= T]
    assert days and all(a.j[f"{L.ROOT}/{x}.json"]["lines"] == b.j[f"{L.ROOT}/{x}.json"]["lines"] for x in days)
    early = St()                                                                      # 힘: 하루 당긴 판(다음 날 값을 오늘로)은 결정이 달라진다
    for _ in range(3):
        L.record(px.shift(-1).dropna(), CODES, fake_model(), "h1", early, log=lambda *_: None)
    common = [x for x in days if f"{L.ROOT}/{x}.json" in early.j]
    assert any(a.j[f"{L.ROOT}/{x}.json"]["lines"]["P2_TRNDX"]["신호"] != early.j[f"{L.ROOT}/{x}.json"]["lines"]["P2_TRNDX"]["신호"] for x in common)


def test_missing_sleeve_moves_to_u():
    px = prices()
    st = St()
    L.record(px, CODES, fake_model(), "h1", st, log=lambda *_: None)
    idx = st.j[f"{L.ROOT}/index.json"]
    idx["state"]["P3_RIDGE"] = {"보유": "HDIV"}
    st.j[f"{L.ROOT}/index.json"] = idx
    nxt = px.index[px.index > pd.Timestamp(idx["days"][-1])][0]
    px.loc[nxt:, "HDIV"] = np.nan                                                     # 줄이 끊김(상장폐지 같은 일)
    L.record(px, CODES, fake_model(), "h1", st, log=lambda *_: None)
    r = st.j[f"{L.ROOT}/{nxt.date()}.json"]["lines"]["P3_RIDGE"]
    assert r["오늘"] == "HDIV" and (r["내일"] == "U" or L.is_month_end(nxt))
