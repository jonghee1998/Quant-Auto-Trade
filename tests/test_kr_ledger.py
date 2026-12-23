"""주문 없는 장부(설계 #172) 테스트: 합성 시세·가짜 종목만, 인터넷·R2·DB 접속 없음."""
import hashlib
import re
from datetime import date, datetime, timezone

import numpy as np
import pandas as pd
import pytest

from quant.kr import backfill as BF
from quant.kr import fund_backfill as FB
from quant.kr import lab as L
from quant.kr import ledger as G
from quant.kr import ledger_eval as EV
from quant.kr import panel as P
from quant.kr.experiments import UNIV

QUIET = lambda s: None  # noqa: E731
CODE = re.compile(r"T\d{4}0")


def synth(start="2020-01-02", n_days=1210, n_codes=90, seed=7, gone=("T00000", 700), halt=("T00010", 400, 460)):
    """가짜 종목 n_codes개. gone: (종목, 이 날부터 줄이 없다) · halt: (종목, 거래정지 시작, 끝) — 줄은 있는데 거래량 0."""
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range(start, periods=n_days)
    quality = rng.standard_normal(n_codes)
    rows = []
    for j in range(n_codes):
        code = f"T{j:04d}0"
        r = 0.0004 * quality[j] + 0.02 * rng.standard_normal(n_days)
        close = 10000 * np.exp(np.cumsum(r))
        for i in range(gone[1] if code == gone[0] else n_days):
            halted = code == halt[0] and halt[1] <= i < halt[2]
            rows.append((dates[i], code, f"가짜종목{j}", "KOSPI" if j % 2 else "KOSDAQ", close[i], close[i] * 1.01, close[i] * 0.99,
                         0.0 if halted else float(np.exp(r[i]) - 1), 0.0 if halted else 1e5, 0.0 if halted else 5e9, 3e11 * (1 + j / n_codes)))
    px = pd.DataFrame(rows, columns=["date", "code", "name", "market", "close", "high", "low", "ret", "volume", "value", "mcap"])
    fund = []
    for j in range(n_codes):
        code = f"T{j:04d}0"
        for q, end in enumerate(pd.date_range(pd.Timestamp(start) - pd.offsets.QuarterEnd(6), dates[-1], freq="QE")):
            filed, g = end + pd.DateOffset(days=45), 1 + 0.05 * q + 0.2 * np.sin(q + j)
            for c, v in (("revenue", 1e10 * g), ("op_income", 1e9 * (1 + 0.3 * quality[j]) * g), ("net_income", 8e8 * (1 + 0.3 * quality[j]) * g)):
                fund.append((code, c, filed, end - pd.DateOffset(days=90), end, v, f"{end.year}Q{end.quarter}"))
            fund.append((code, "equity", filed, pd.NaT, end, 2e11 * (1 + 0.1 * j / n_codes), f"{end.year}Q{end.quarter}"))
            fund.append((code, "assets", filed, pd.NaT, end, 4e11, f"{end.year}Q{end.quarter}"))
    fund = pd.DataFrame(fund, columns=["code", "concept", "filed_date", "period_start", "period_end", "value", "fiscal_period"])
    corp = pd.DataFrame({"code": [f"T{j:04d}0" for j in range(n_codes)], "induty_code": [f"{20 + j % 4}110" for j in range(n_codes)]})
    return px, fund, corp


@pytest.fixture(scope="module")
def dev():
    return synth()


@pytest.fixture(scope="module")
def live():
    """장부가 실제로 적는 구간(2026-12~)을 덮는 합성 자료."""
    return synth(start="2024-01-02", n_days=900, seed=11, gone=("T00000", 800), halt=("T00010", 772, 800))


def month_days(px, month):
    d = pd.DatetimeIndex(sorted(px["date"].unique()))
    in_m = d[(d.year == int(month[:4])) & (d.month == int(month[5:]))]
    return in_m[-1], d[d > in_m[-1]][0], d


# ------------------------------------------------------------------ 종목 고르기
def test_selection_ignores_data_after_signal_day(dev):
    px, fund, _ = dev
    t, e, _ = month_days(px, "2022-03")
    a = G.select(px, fund, t)
    later = px.copy()
    later.loc[later["date"] > t, ["close", "ret", "value", "volume", "mcap"]] *= 3.0     # 신호일 뒤 자료를 마구 바꿔도
    f2 = fund.copy()
    f2.loc[f2["filed_date"] >= t, "value"] *= -5.0                                         # 신호일 당일·이후 접수된 재무를 바꿔도
    b = G.select(later, f2, t)
    assert a.universe == b.universe and a.ranked == b.ranked                              # 고른 목록은 같다
    assert a.cover == {"ttm": 1.0, "sue": 1.0}


def test_selection_scores_match_existing_backtest_path(dev):
    """장부의 순위는 1~5차가 쓰던 경로(`lab.build` → `lab.walk` 규칙 점수)와 같아야 한다."""
    px, fund, corp = dev
    t, _, _ = month_days(px, "2022-06")
    p = P.Panel.build(px[px["date"] <= t], traded_by="volume")
    ds = L.build(p, fund[fund["filed_date"] < t], corp, None, None, start="2022-06-01", end="2022-06-30", log=QUIET, **UNIV)
    sel = G.select(px, fund, t)
    for k in ("R6", "R4"):
        ref = L.walk(ds, {"kind": "rule", "spec": G.FAM[k]}, log=QUIET)[t]["score"].sort_values(ascending=False, kind="stable")
        assert sel.ranked[k] == list(ref.index)
    assert sel.universe == list(ds.X[t].index)


def test_exec_flags_match_panel_limit_rule(dev):
    px, _, _ = dev
    _, e, _ = month_days(px, "2021-08")                                # 거래정지 구간 안의 체결일
    cb, cs, _ = G.exec_flags(px, e)
    p = P.Panel.build(px[px["date"] <= e], traded_by="volume")
    b, s = p.limit_flags(p.dates.get_loc(e))
    assert {c for c, v in cb.items() if v} == set(b[b].index) and {c for c, v in cs.items() if v} == set(s[s].index)
    assert not cb["T00010"] and not cs["T00010"]                        # 거래량 0인 날은 사지도 팔지도 못한다


# ------------------------------------------------------------------ 매매 규칙
def test_trade_basket_equal_slots_and_cash_for_unbuyable():
    ranked = [f"C{i:02d}" for i in range(40)]
    can = {c: True for c in ranked}
    can["C03"] = False                                                 # 상위 30 안의 한 종목을 못 산다 → 그 칸은 현금
    pk = G.Pocket(cash=3_000_000.0)
    act = G.trade_basket(pk, ranked, can, can, 0.001, 0.003, top=30, keep=60)
    assert len(pk.val) == 29 and act["fail_buy"] == ["C03"]
    v = np.array(list(pk.val.values()))
    assert v.max() - v.min() < 1e-6                                     # 같은 금액
    assert pk.cash == pytest.approx(v[0], rel=1e-6)                     # 빈 칸 하나만큼 현금
    assert pk.nav() == pytest.approx(3_000_000 - act["buy_amt"] * 0.001, rel=1e-9)   # 사는 비용만큼만 줄었다

    cant_sell = dict(can, C00=False)
    worse = ranked[1:] + ["C00"]                                        # C00이 40위로 밀렸지만(60위 안) 계속 든다
    G.trade_basket(pk, worse, can, cant_sell, 0.001, 0.003, top=30, keep=60)
    assert "C00" in pk.val
    out = [c for c in ranked if c != "C00"] + [f"X{i}" for i in range(40)] + ["C00"]   # 60위 밖으로 밀렸는데 못 판다 → 계속 든다
    before = pk.val["C00"]
    act = G.trade_basket(pk, out, can, cant_sell, 0.001, 0.003, top=30, keep=60)
    assert act["stuck"] == ["C00"] and pk.val["C00"] == before          # 못 파는 종목은 금액 그대로


def test_trade_drift_buys_new_and_sells_leavers_only():
    uni = ["A", "B", "C", "D"]
    can = {c: True for c in uni + ["Z"]}
    bh = G.Pocket(cash=4_000_000.0)
    G.trade_drift(bh, uni, can, can, 0.001, 0.003)
    assert set(bh.val) == set(uni) and bh.cash == pytest.approx(0.0, abs=1e-6)
    bh.val["A"] *= 2.0                                                  # 값이 흘러가도 되돌리지 않는다
    snap = dict(bh.val)
    act = G.trade_drift(bh, ["A", "B", "C", "Z"], can, dict(can, D=False), 0.001, 0.003)   # D는 후보에서 빠졌는데 못 판다
    assert act["stuck"] == ["D"] and bh.val["D"] == snap["D"] and bh.val["A"] == snap["A"]
    assert "Z" not in bh.val or bh.val["Z"] <= bh.cash + bh.val["Z"]    # 현금이 없으면 새 종목을 못 산다(되돌려서 만들지 않는다)

    cap = G.Pocket(cash=4_000_000.0)
    w = pd.Series({"A": 4.0, "B": 3.0, "C": 2.0, "D": 1.0})
    G.trade_drift(cap, uni, can, can, 0.001, 0.003, weights=w)
    tot = sum(cap.val.values())
    assert cap.val["A"] / tot == pytest.approx(0.4) and cap.val["D"] / tot == pytest.approx(0.1)    # 시가총액 비중


# ------------------------------------------------------------------ 장부 적기
def test_replay_matches_existing_backtest_within_gate(dev):
    """장부 엔진을 개발 구간에 돌리면 기존 백테스트(K2_C1)와 달별로 같은 숫자가 나와야 한다(시작 관문의 축소판)."""
    px, fund, corp = dev
    ss = G.replay_dev(px, fund, log=QUIET)
    led, ref = G.returns_from(ss), G.reference_c1(px, fund, corp, "volume")
    d = (led["PL_C1"] - ref["c1"]).dropna().abs()
    assert len(d) == 42 and d.mean() <= G.G0_DIFF and d.max() < 0.001
    assert (led["PL_C1"] - (led["PL_R6"] + led["PL_R4"]) / 2).abs().max() < 1e-9      # 두 칸은 매달 반반
    assert sum(len(s.get("events", [])) for s in ss) == 4                              # 사라진 종목 하나가 네 칸에서 확정됐다


def test_halted_stock_cannot_be_sold_in_any_line(dev):
    px, fund, _ = dev
    ss = G.replay_dev(px, fund, log=QUIET)
    d = pd.DatetimeIndex(sorted(px["date"].unique()))
    inside = [s for s in ss[:-1] if d[400] <= pd.Timestamp(s["exec"]) <= d[459]]
    assert len(inside) >= 2
    for s in inside:
        assert s["pockets"]["PL_BH/ALL"]["n_stuck"] == 1 and s["pockets"]["PL_CAP/ALL"]["n_stuck"] == 1   # 기준선도 전략과 똑같이 못 판다
        assert s["pockets"]["PL_C1/R4"]["n_stuck"] + s["pockets"]["PL_C1/R6"]["n_stuck"] >= 1


def test_gone_stock_confirmed_after_twenty_days_and_loss_goes_to_its_month(dev):
    px, fund, _ = dev
    ss = G.replay_dev(px, fund, log=QUIET)
    last_row = pd.DatetimeIndex(sorted(px["date"].unique()))[699]
    hit = [(k, s) for k, s in enumerate(ss) if s.get("events")]
    assert len(hit) == 1
    k, s = hit[0]
    asof, e = pd.Timestamp(s["asof"]), pd.Timestamp(s["exec"])
    days = pd.DatetimeIndex(sorted(px["date"].unique()))
    assert len(days[(days > last_row) & (days <= asof)]) >= G.GONE_WAIT and last_row < e     # 20거래일 내리 줄이 없어야 확정
    assert all(ev["last_row"] == str(last_row.date()) and "code" not in ev for ev in s["events"])   # 요약에는 종목 코드가 없다
    ev = next(x for x in s["events"] if x["line"] == "PL_BH")
    assert ev["loss"] == pytest.approx(ev["value"] * 0.5)               # 마지막 값의 50%만 건진다
    # 확정을 한 달 늦춰 적어도(늦게 확정) 손실은 '사라진 달' 몫으로 옮겨진다
    late = [dict(x, events=[]) if i == k else x for i, x in enumerate(ss)]
    late[k + 1] = dict(late[k + 1], events=late[k + 1].get("events", []) + s["events"])
    for key in ("PL_BH/ALL",):
        late[k] = dict(late[k], pockets={**late[k]["pockets"], key: dict(late[k]["pockets"][key], nav_pre=late[k]["pockets"][key]["nav_pre"] + ev["loss"],
                                                                         nav_start=late[k]["pockets"][key]["nav_start"] + ev["loss"])})
        late[k + 1] = dict(late[k + 1], pockets={**late[k + 1]["pockets"], key: dict(late[k + 1]["pockets"][key])})
    a, b = G.returns_from(ss)["PL_BH"], G.returns_from(late)["PL_BH"]
    assert b.iloc[k - 1] == pytest.approx(a.iloc[k - 1], abs=1e-9)      # 사라진 달의 수익은 같다(손실이 그 달에 들어간다)


def test_ledger_is_write_once_and_months_cannot_be_skipped(live):
    px, fund, _ = live
    st = G.MemoryStore()
    r = G.record_month(st, px, fund, "2026-12", start_month="2026-12")
    assert r["wrote"] and st.get_json(f"{G.ROOT}/2026-12.json")["mode"] == "live"
    snap = st.get_frame(f"{G.ROOT}/2026-12.parquet").copy()
    with pytest.raises(G.LedgerError, match="이미 적었다"):
        G.record_month(st, px, fund, "2026-12", start_month="2026-12")
    pd.testing.assert_frame_equal(snap, st.get_frame(f"{G.ROOT}/2026-12.parquet"))     # 덮어쓰지 않았다
    with pytest.raises(G.LedgerError, match="건너뛸 수 없다"):
        G.record_month(st, px, fund, "2027-02", start_month="2026-12")                  # 2027-01을 건너뛸 수 없다
    assert G.record_month(st, px, fund, "2027-01", start_month="2026-12")["wrote"]
    with pytest.raises(G.LedgerError, match="덮어쓰지"):
        G.write_once(st, f"{G.ROOT}/2026-12.json", {})


def test_sealed_months_are_never_recorded(live, dev):
    """봉인 구간(2025-07~2026-11)과 그 앞은 장부에 적지 않는다. 재현 관문은 개발 구간 밖을 고르지 않는다."""
    px, fund, _ = live
    st = G.MemoryStore()
    for m in ("2025-07", "2026-11"):
        with pytest.raises(G.LedgerError, match="이전 신호일"):
            G.record_month(st, px, fund, m, start_month="2025-01")       # 시작 달을 잘못 줘도 하한(2026-12)이 막는다
    with pytest.raises(G.LedgerError, match="이전 신호일"):
        G.record_month(st, px, fund, "2026-12", start_month="2027-01")
    with pytest.raises(G.LedgerError, match="개발 구간"):
        G.record_month(st, dev[0], dev[1], "2024-07", start_month="2021-01", mode="replay")
    assert st.frames == {} and st.json == {}


def test_recording_does_not_depend_on_data_after_asof(live):
    px, fund, _ = live
    t, e, d = month_days(px, "2026-12")
    asof = d[d.get_loc(e) + 5]
    a, b = G.MemoryStore(), G.MemoryStore()
    G.record_month(a, px[px["date"] <= asof], fund, "2026-12", start_month="2026-12", asof=asof)
    noisy = px.copy()
    noisy.loc[noisy["date"] > asof, ["close", "ret", "mcap", "value"]] *= 7.0
    G.record_month(b, noisy, fund, "2026-12", start_month="2026-12", asof=asof)
    pd.testing.assert_frame_equal(a.get_frame(f"{G.ROOT}/2026-12.parquet"), b.get_frame(f"{G.ROOT}/2026-12.parquet"))


def test_log_and_counts_carry_no_codes_or_money(live):
    px, fund, _ = live
    st = G.MemoryStore()
    res = G.record_month(st, px, fund, "2026-12", start_month="2026-12")
    text = str(res)
    assert not CODE.search(text) and "가짜종목" not in text             # 종목 코드·이름이 없다
    assert "nav" not in text and "amount" not in text                   # 평가액·금액이 없다
    c = res["counts"]
    assert c["후보"] == 89 and c["보유 종목 수"]["PL_C1/R6"] == 30 and c["보유 종목 수"]["PL_BH/ALL"] == 89   # 거래정지 중인 한 종목은 후보가 아니다
    assert set(c) == {"신호일", "체결일", "늦은 거래일", "후보", "재무 보유율", "보유 종목 수", "새로 산 수", "판 수", "못 판 수", "못 산 수",
                      "현금 비중", "사라짐 확정", "한 칸보다 비싼 종목(2천만 기준)", "주문 ÷ 20일 평균 거래대금"}
    s = st.get_json(f"{G.ROOT}/2026-12.json")
    assert not CODE.search(str(s))                                      # 요약 JSON에도 코드가 없다(코드는 parquet에만)
    assert s["sell_tax"] == pytest.approx(G.sell_tax(2027)) and s["rules_version"] == G.RULES_VERSION


def test_low_fund_coverage_waits_instead_of_writing(live):
    px, fund, _ = live
    st = G.MemoryStore()
    thin = fund[fund["code"].isin([f"T{j:04d}0" for j in range(40)])]   # 90개 중 40개만 재무가 있다 → 44%
    r = G.record_month(st, px, thin, "2026-12", start_month="2026-12")
    assert not r["wrote"] and "보유율" in r["why"] and st.json == {}


class Disk(G.MemoryStore):
    """R2처럼 달 파일을 내주는 보관소: kr/px·kr/fund를 합성 자료에서 만든다."""

    def __init__(self, px, fund):
        super().__init__()
        for m, g in px.groupby(px["date"].dt.strftime("%Y-%m")):
            self.frames[f"kr/px/{m}.parquet"] = g.assign(date=g["date"].dt.strftime("%Y-%m-%d"))
        self.json["kr/px/manifest.json"] = {m[6:13]: {"rows": 1, "asked_through": "2027-06-30"} for m in self.frames}
        self.frames["kr/fund/2015FY.parquet"] = fund
        one = fund.head(1).assign(code="TEST01", concept="assets")                # 시세에 없는 코드 한 줄짜리 가짜 재무
        for y in range(2024, 2028):
            self.json[f"kr/fund/manifest-{y}.json"] = {f"{y}{t}": {"rows": 1} for t in G.FUND_TAGS}
            for t in G.FUND_TAGS:
                self.frames[f"kr/fund/{y}{t}.parquet"] = one.copy()


def test_record_due_waits_for_each_condition_then_writes_in_order(live):
    px, fund, _ = live
    logs = []
    st = Disk(px, fund)
    assert G.record_due(st, today=date(2027, 3, 10), log=logs.append) == [] and "시작 관문" in logs[-1]      # 시작 달이 없으면 적지 않는다
    st.json[f"{G.ROOT}/start.json"] = {"start_month": "2026-12"}
    assert G.record_due(st, today=date(2027, 3, 10), log=logs.append) == [] and "갱신" in logs[-1]           # 신호일 뒤 재무 갱신 표시가 없다
    st.json["kr/fund/refreshed-2026.json"] = {"at": "2026-12-20"}                                            # 신호일 전에 갱신된 것은 소용없다
    assert G.record_due(st, today=date(2027, 3, 10), log=logs.append) == []
    st.json["kr/fund/refreshed-2026.json"] = {"at": "2027-03-07"}
    out = G.record_due(st, today=date(2027, 3, 10), log=logs.append, limit=5)
    assert [r["month"] for r in out if r["wrote"]] == ["2026-12", "2027-01", "2027-02"]                      # 달 순서대로, 건너뛰지 않고
    assert not CODE.search("\n".join(logs)) and "nav" not in "\n".join(logs)
    again = G.record_due(st, today=date(2027, 3, 10), log=logs.append)
    assert [r for r in again if r["wrote"]] == []                                                             # 다시 불러도 덮어쓰지 않는다


# ------------------------------------------------------------------ 월말·체결일 시세 확정(px_ready)
WAIT_END, WAIT_EXEC = "월말 시세 확정 전", "체결일 시세 확정 전"


def weekdays(start, end, drop=()):
    """평일마다 줄이 있는 시세의 날짜. drop에 적은 날은 줄이 없다."""
    d = pd.bdate_range(start, end)
    return d[~d.isin(pd.to_datetime(list(drop)))]


@pytest.mark.parametrize("month, entry, drop, waits", [
    ("2027-04", {"asked_through": "2027-04-30"}, (), False),                       # 월말 당일까지 물어봤고 예정 마지막 거래일이 있다
    ("2026-12", {"asked_through": "2026-12-31"}, ("2026-12-31",), False),          # 연말 휴장: 예정 마지막 거래일은 12-30
    ("2027-04", None, (), True),                                                   # 달 기록이 없다
    ("2027-04", {"rows": 1}, (), True),                                            # asked_through 칸이 없다
    ("2027-04", {"asked_through": None}, (), True),
    ("2027-04", {"asked_through": ""}, (), True),
    ("2027-04", {"asked_through": "  "}, (), True),
    ("2027-04", {"asked_through": "2027-13-01"}, (), True),                        # 날짜로 못 읽는다
    ("2027-04", {"asked_through": 20270510}, (), True),
    ("2027-04", "2027-05-10", (), True),                                           # 달 기록이 dict가 아니다
    ("2027-04", {"asked_through": "2027-04-29"}, (), True),                        # 월말보다 이르다(줄이 있어도)
    ("2027-04", {"asked_through": "2027-05-09"}, ("2027-04-30",), True),           # 월말 + 9일, 예정 마지막 거래일 없음
    ("2027-04", {"asked_through": "2027-05-10"}, ("2027-04-30",), False),          # 월말 + 10일: 달력과 달라도 포털을 믿는다
    ("2028-03", {"asked_through": "2028-04-09"}, (), True),                        # 달력 밖 연도
    ("2028-03", {"asked_through": "2028-04-10"}, (), False),
])
def test_px_ready_signal_month_cases(month, entry, drop, waits):
    nxt = G.shift_ym(month, 1)
    man = {nxt: {"asked_through": f"{nxt}-28"}}                                    # 체결일 쪽은 늘 확정
    if entry is not None:
        man[month] = entry
    ok, why = G.px_ready(man, weekdays(f"{month}-01", f"{nxt}-28", drop), month)
    assert (ok, WAIT_END in why, WAIT_EXEC in why) == (not waits, waits, False)
    assert why == "" or not ok


@pytest.mark.parametrize("month, nxt_entry, drop, waits", [
    ("2027-04", None, (), False),                                                  # 첫 예정 거래일(5/3) 줄이 있으면 기록을 묻지 않는다
    ("2027-04", None, ("2027-05-03",), True),
    ("2027-04", {"rows": 1}, ("2027-05-03",), True),
    ("2027-04", {"asked_through": "모름"}, ("2027-05-03",), True),
    ("2027-04", {"asked_through": "2027-05-10"}, ("2027-05-03",), True),           # 1일 + 9일
    ("2027-04", {"asked_through": "2027-05-11"}, ("2027-05-03",), False),          # 1일 + 10일
    ("2027-12", None, (), True),                                                   # 다음 달(2028-01)이 달력 밖 → 줄이 있어도 기록으로만 판단
    ("2027-12", {"asked_through": "2028-01-10"}, (), True),
    ("2027-12", {"asked_through": "2028-01-11"}, (), False),
])
def test_px_ready_exec_day_cases(month, nxt_entry, drop, waits):
    nxt = G.shift_ym(month, 1)
    man = {month: {"asked_through": str(BF.month_end(month))}}
    if nxt_entry is not None:
        man[nxt] = nxt_entry
    ok, why = G.px_ready(man, weekdays(f"{month}-01", f"{nxt}-28", drop), month)
    assert (ok, WAIT_EXEC in why, WAIT_END in why) == (not waits, waits, False)
    assert why == "" or not ok


def test_px_ready_waits_when_nothing_is_known():
    asked = {"2027-04": {"asked_through": "2027-04-30"}}
    assert G.px_ready(asked, pd.DatetimeIndex([]), "2027-04") == (False, WAIT_END)
    for man in ({}, [], None, "2027-04"):
        assert G.px_ready(man, weekdays("2027-04-01", "2027-05-28"), "2027-04") == (False, WAIT_END)


def due_store(px, fund, start_month, asked):
    """재무 갱신 표시는 이미 있고(2026·2027) 달별 asked_through만 asked로 바꾼 보관소. 장부에 쓰인 이름을 보는 함수도 준다."""
    st = Disk(px, fund)
    st.json[f"{G.ROOT}/start.json"] = {"start_month": start_month}
    for y in (2026, 2027):
        st.json[f"kr/fund/refreshed-{y}.json"] = {"at": "2027-06-20"}
    for m, d in asked.items():
        st.json["kr/px/manifest.json"][m]["asked_through"] = d
    return st, lambda: sorted(k for k in [*st.json, *st.frames] if k.startswith(G.ROOT) and not k.endswith("start.json"))


def test_record_due_waits_until_month_end_row_arrives(live):
    """회귀: 월말 거래일이 빠진 시세로 적으면 신호일이 4/29로 굳는다(장부는 덮어쓰지 않는다)."""
    px, fund, _ = live
    px = px[px["date"] <= "2027-05-03"]
    st, written = due_store(px[px["date"] != "2027-04-30"], fund, "2027-04", {"2027-04": "2027-04-29", "2027-05": "2027-05-04"})
    logs = []
    for _ in range(2):                                                             # 다시 불러도 그대로 기다린다
        assert G.record_due(st, today=date(2027, 5, 5), log=logs.append) == [] and written() == []
        assert logs[-1] == f"장부: 2027-04 - {WAIT_END}(기다림)"
    ready, written = due_store(px, fund, "2027-04", {"2027-04": None, "2027-05": "2027-05-04"})
    assert G.record_due(ready, today=date(2027, 5, 5), log=logs.append) == [] and written() == []     # 줄이 와도 기록을 못 읽으면 기다린다
    ready.json["kr/px/manifest.json"]["2027-04"]["asked_through"] = "2027-05-04"
    out = G.record_due(ready, today=date(2027, 5, 5), log=logs.append)
    assert [r["month"] for r in out if r["wrote"]] == ["2027-04"]
    s = ready.json[f"{G.ROOT}/2027-04.json"]
    assert (s["signal"], s["exec"]) == ("2027-04-30", "2027-05-03")


def test_record_due_waits_until_exec_day_arrives(live):
    px, fund, _ = live
    px = px[(px["date"] <= "2027-05-04") & (px["date"] != "2027-05-03")]           # 다음 달 첫 거래일만 빠졌다
    st, written = due_store(px, fund, "2027-04", {"2027-04": "2027-05-04", "2027-05": "2027-05-04"})
    logs = []
    assert G.record_due(st, today=date(2027, 5, 5), log=logs.append) == [] and written() == []
    assert logs == [f"장부: 2027-04 - 2027-05 {WAIT_EXEC}(기다림)"]


def test_record_due_never_skips_an_unsettled_month(live):
    px, fund, _ = live
    st, written = due_store(px, fund, "2027-01", {"2027-01": "2027-01-30"})        # 1월만 확정 전, 2월부터는 확정
    logs = []
    assert G.record_due(st, today=date(2027, 6, 25), log=logs.append, limit=5) == [] and written() == []
    assert len(logs) == 1 and "2027-01" in logs[0] and WAIT_END in logs[0]
    st, written = due_store(px, fund, "2026-12", {"2027-01": "2027-01-30"})        # 앞 달을 적고 나서 막혀도 뒤 달로 가지 않는다
    out = G.record_due(st, today=date(2027, 6, 25), log=logs.append, limit=5)
    assert [r["month"] for r in out] == ["2026-12"] and written() == [f"{G.ROOT}/2026-12.json", f"{G.ROOT}/2026-12.parquet"]


def test_record_due_checks_prices_before_fund_marker(live, monkeypatch):
    px, fund, _ = live
    st, written = due_store(px, fund, "2027-01", {"2027-01": "2027-01-30"})
    monkeypatch.setattr(G, "fund_refreshed", lambda *a: pytest.fail("시세 확정 전에는 재무를 보지 않는다"))
    logs = []
    assert G.record_due(st, today=date(2027, 6, 25), log=logs.append) == [] and written() == []
    assert logs == [f"장부: 2027-01 - {WAIT_END}(기다림)"]


def test_record_due_wait_logs_carry_no_codes(live):
    px, fund, _ = live
    logs = []
    end, _ = due_store(px, fund, "2027-04", {"2027-04": "2027-04-29"})
    first, _ = due_store(px[px["date"] != "2027-05-03"], fund, "2027-04", {"2027-05": "2027-05-04"})
    for st in (end, first):
        assert G.record_due(st, today=date(2027, 6, 25), log=logs.append) == []
    assert len(logs) == 2 and WAIT_END in logs[0] and WAIT_EXEC in logs[1]
    text = "\n".join(logs)
    assert not CODE.search(text) and "가짜종목" not in text


# ------------------------------------------------------------------ 재무 파일 빠짐 검사(fund_gaps, run #728 Step 2)
def fund_store(first=2024, last=2027):
    """해마다 보고서 네 개(rows 1)와 한 줄짜리 표가 다 있는 가짜 보관소."""
    st = G.MemoryStore()
    for y in range(first, last + 1):
        st.json[f"kr/fund/manifest-{y}.json"] = {f"{y}{t}": {"rows": 1} for t in G.FUND_TAGS}
        for t in G.FUND_TAGS:
            st.frames[f"kr/fund/{y}{t}.parquet"] = pd.DataFrame({"code": ["TEST01"]})
    return st


T_END = pd.Timestamp("2026-12-30")


def test_fund_gaps_case_table():
    assert G.fund_gaps(fund_store(), T_END) == []
    st = fund_store()
    del st.json["kr/fund/manifest-2026.json"]["2026Q3"]
    assert G.fund_gaps(st, T_END) == ["2026Q3"]
    for rows in (0, -1, "3", "", "  ", True, False, None):
        st = fund_store()
        st.json["kr/fund/manifest-2026.json"]["2026Q3"] = {"rows": rows}
        assert G.fund_gaps(st, T_END) == ["2026Q3"], rows
    st = fund_store()
    st.json["kr/fund/manifest-2026.json"]["2026Q3"] = {}                      # rows 칸이 없다
    assert G.fund_gaps(st, T_END) == ["2026Q3"]
    st.json["kr/fund/manifest-2026.json"]["2026Q3"] = "ok"                     # 항목이 dict가 아니다
    assert G.fund_gaps(st, T_END) == ["2026Q3"]
    st = fund_store()
    del st.json["kr/fund/manifest-2026.json"]                                 # manifest가 통째로 없다: 요구 전인 FY는 정상
    assert G.fund_gaps(st, T_END) == ["2026Q1", "2026Q2", "2026Q3"]
    st.json["kr/fund/manifest-2026.json"] = []                                # 목록: 요구 전 FY까지 빠짐
    assert G.fund_gaps(st, T_END) == ["2026Q1", "2026Q2", "2026Q3", "2026FY"]
    st = fund_store()
    st.json["kr/fund/manifest-2025.json"] = {}                                # 해·보고서 순서로
    del st.json["kr/fund/manifest-2026.json"]["2026Q2"]
    assert G.fund_gaps(st, T_END) == ["2025Q1", "2025Q2", "2025Q3", "2025FY", "2026Q2"]


@pytest.mark.parametrize("name, signals, ok_before", [
    ("2026Q1", ("2026-05-24", "2026-05-25", "2026-05-29"), "2026-05-24"),
    ("2026Q2", ("2026-08-23", "2026-08-24", "2026-08-31"), "2026-08-23"),
    ("2026Q3", ("2026-11-23", "2026-11-24", "2026-11-30"), "2026-11-23"),
    ("2026FY", ("2027-03-27", "2027-03-28", "2027-03-31"), "2027-03-27"),
])
def test_fund_gaps_due_date_boundaries(name, signals, ok_before):
    st = fund_store()
    del st.json["kr/fund/manifest-2026.json"][name]
    for s in signals:
        assert G.fund_gaps(st, pd.Timestamp(s)) == ([] if s == ok_before else [name]), s


@pytest.mark.parametrize("entry, bad", [
    ("missing", False), ({"rows": 0}, False), ({"rows": 1}, False),
    ("x", True), (["a"], True), ({"rows": "3"}, True), ({"rows": ""}, True), ({"rows": "  "}, True), ({"rows": True}, True),
    ({"rows": None}, True), ({}, True), ({"rows": -1}, True), ({"rows": 10**18}, False),
])
def test_fund_gaps_before_due_shape_rules(entry, bad):
    st = fund_store()
    man = st.json["kr/fund/manifest-2026.json"]
    if entry == "missing":
        del man["2026Q2"]
    else:
        man["2026Q2"] = entry
    assert G.fund_gaps(st, pd.Timestamp("2026-05-24")) == (["2026Q2"] if bad else [])      # Q2는 8/24부터 요구


def test_fund_gaps_before_due_needs_parquet_when_rows_positive():
    t = pd.Timestamp("2026-05-24")
    st = fund_store()
    st.json["kr/fund/manifest-2026.json"]["2026Q2"] = {"rows": 2}
    assert G.fund_gaps(st, t) == []
    del st.frames["kr/fund/2026Q2.parquet"]
    assert G.fund_gaps(st, t) == ["2026Q2"]
    st.frames["kr/fund/2026Q2.parquet"] = pd.DataFrame({"code": []})
    assert G.fund_gaps(st, t) == ["2026Q2"]
    st.json["kr/fund/manifest-2026.json"]["2026Q2"] = {"rows": 0}                          # rows 0이면 표가 없어도 정상
    del st.frames["kr/fund/2026Q2.parquet"]
    assert G.fund_gaps(st, t) == []


def test_fund_gaps_ignores_years_before_y_minus_2():
    st = fund_store(first=2024, last=2026)
    assert G.fund_gaps(st, T_END) == []
    st.json["kr/fund/manifest-2024.json"] = {}                                              # y−2는 검사한다
    assert G.fund_gaps(st, T_END) == ["2024Q1", "2024Q2", "2024Q3", "2024FY"]
    st2 = fund_store(first=2025, last=2027)                                                 # 2027 신호일: 2024 파일이 없어도 정상
    assert G.fund_gaps(st2, pd.Timestamp("2027-04-30")) == []


def test_fund_gaps_first_year_floor():
    st = G.MemoryStore()                                                                    # 2016년 신호일: 2015·2016만 본다(2014 없음)
    for y in (2015, 2016):
        st.json[f"kr/fund/manifest-{y}.json"] = {f"{y}{t}": {"rows": 1} for t in G.FUND_TAGS}
        for t in G.FUND_TAGS:
            st.frames[f"kr/fund/{y}{t}.parquet"] = pd.DataFrame({"code": ["TEST01"]})
    assert G.fund_gaps(st, pd.Timestamp("2016-01-29")) == []


def gap_store(live, drop=("2026Q3",)):
    st, written = due_store(live[0], live[1], "2026-12", {})
    for n in drop:
        del st.frames[f"kr/fund/{n}.parquet"]                                               # manifest rows는 1 그대로
    return st, written


def test_record_due_refuses_to_write_with_missing_fund_file(live, monkeypatch):
    st, written = gap_store(live)
    loaded = []
    real = P.load_fund
    monkeypatch.setattr(P, "load_fund", lambda *a, **k: loaded.append(1) or real(*a, **k))
    logs = []
    with pytest.raises(G.LedgerError):
        G.record_due(st, today=date(2027, 6, 25), log=logs.append)
    assert loaded == [] and written() == []
    assert [k for k in [*st.json, *st.frames] if k.startswith(G.ROOT)] == [f"{G.ROOT}/start.json"]
    assert logs == ["장부: 2026-12 — 재무 파일 빠짐 2026Q3"] and not CODE.search(str(logs))
    st.frames["kr/fund/2026Q3.parquet"] = fund_store().frames["kr/fund/2026Q3.parquet"]     # 파일을 넣고 다시 부른다
    out = G.record_due(st, today=date(2027, 6, 25), log=logs.append, limit=1)
    assert [r["month"] for r in out if r["wrote"]] == ["2026-12"]


def test_ledger_hook_returns_false_on_missing_fund_file(live):
    st, written = gap_store(live)
    logs = []
    assert BF.ledger_hook(st, log=logs.append) is False
    assert written() == [] and logs == ["장부: 2026-12 — 재무 파일 빠짐 2026Q3", "장부: 실패(LedgerError) — 다음 실행에서 다시 시도"]


def test_record_due_checks_fund_gaps_only_after_price_and_marker(live, monkeypatch):
    monkeypatch.setattr(G, "fund_gaps", lambda *a: pytest.fail("재무 파일은 시세·갱신 표시 뒤에 본다"))
    st, written = due_store(live[0], live[1], "2027-01", {"2027-01": "2027-01-30"})       # 시세 확정 전
    assert G.record_due(st, today=date(2027, 6, 25), log=QUIET) == [] and written() == []
    st, written = due_store(live[0], live[1], "2026-12", {})                               # 재무 갱신 표시 없음
    del st.json["kr/fund/refreshed-2026.json"]
    logs = []
    assert G.record_due(st, today=date(2027, 6, 25), log=logs.append) == [] and written() == [] and "갱신" in logs[-1]


def test_record_due_fund_read_error_propagates_without_writing(live):
    class Broken(Disk):
        def get_json(self, name, default=None):
            if name == "kr/fund/manifest-2026.json":
                raise OSError("가짜 읽기 오류")
            return super().get_json(name, default)

    st = Broken(live[0], live[1])
    st.json[f"{G.ROOT}/start.json"] = {"start_month": "2026-12"}
    st.json["kr/fund/refreshed-2026.json"] = {"at": "2027-06-20"}
    with pytest.raises(OSError):
        G.record_due(st, today=date(2027, 6, 25), log=QUIET)
    assert [k for k in [*st.json, *st.frames] if k.startswith(G.ROOT)] == [f"{G.ROOT}/start.json"]


# ------------------------------------------------------------------ 끊긴 달 이어 적기·빠진 시세·오래 밀린 달 (run #693 Step 2)
class Cut(Disk):
    """이름이 cut으로 끝나는 파일을 쓰려 하면 예외를 내는 보관소(기록 중 끊김). cut=None이면 정상이다."""

    cut = None

    def put_frame(self, name, df):
        if self.cut and name.endswith(self.cut):
            raise OSError("가짜 쓰기 오류")
        super().put_frame(name, df)

    def put_json(self, name, obj):
        if self.cut and name.endswith(self.cut):
            raise OSError("가짜 쓰기 오류")
        super().put_json(name, obj)


def cut_store(live, start_month="2026-12"):
    st = Cut(live[0], live[1])
    st.json[f"{G.ROOT}/start.json"] = {"start_month": start_month}
    for y in (2026, 2027):
        st.json[f"kr/fund/refreshed-{y}.json"] = {"at": "2027-06-20"}
    return st


def book(st):
    """장부 파일만: (표, 요약). 요약에서 적은 시각은 뺀다."""
    frames = {k: v for k, v in st.frames.items() if k.startswith(G.ROOT)}
    return frames, {k: {a: b for a, b in v.items() if a != "written_at"} for k, v in st.json.items() if k.startswith(G.ROOT)}


def assert_same_book(a, b):
    (fa, ja), (fb, jb) = book(a), book(b)
    assert set(fa) == set(fb) and ja == jb
    for k in fa:
        pd.testing.assert_frame_equal(fa[k], fb[k])


@pytest.mark.parametrize("times", [1, 2])
@pytest.mark.parametrize("stale", [False, True], ids=["same", "stale"])
@pytest.mark.parametrize("cut, left", [("events-2027-01.parquet", ["2027-01.parquet"]),
                                       ("2027-01.json", ["2027-01.parquet", "events-2027-01.parquet"])], ids=["parquet", "parquet+events"])
def test_interrupted_month_is_rewritten_like_an_uninterrupted_one(live, cut, left, stale, times):
    """회귀: 요약 json 전에 끊기면 '이미 있다'로 그 달을 영영 못 적었다. 2027-01은 사라짐 확정(events)이 있는 달이다."""
    today, whole, st, logs = date(2027, 6, 25), cut_store(live), cut_store(live), []
    assert [r["month"] for r in G.record_due(whole, today=today, log=QUIET, limit=3)] == ["2026-12", "2027-01", "2027-02"]
    st.cut = cut
    for _ in range(times):
        with pytest.raises(OSError):
            G.record_due(st, today=today, log=QUIET, limit=3)
        assert sorted(k[len(G.ROOT) + 1:] for k in book(st)[0] if "2027" in k) == left and f"{G.ROOT}/2027-01.json" not in st.json
    if stale:                                                                      # 옛 조각이 이번 계산과 다르다
        for name in left:
            st.frames[f"{G.ROOT}/{name}"] = st.frames[f"{G.ROOT}/{name}"].head(1).assign(code="TEST01")
    st.cut = None
    out = G.record_due(st, today=today, log=logs.append, limit=2)
    assert [(r["month"], r["wrote"], r.get("partial")) for r in out] == [("2027-01", True, True), ("2027-02", True, None)]
    assert_same_book(st, whole)                                                    # 새로 계산한 표가 남고 다음 달도 같다
    assert logs.count("장부: 2027-01 — 끊긴 기록을 다시 적음") == 1 and sum("끊긴 기록" in s for s in logs) == 1
    assert not CODE.search("\n".join(logs)) and "TEST01" not in "\n".join(logs)


def test_leftover_events_without_new_events_are_left_alone(live):
    px, fund, _ = live
    whole, st = G.MemoryStore(), G.MemoryStore()
    old = pd.DataFrame({"code": ["TEST01"]})
    st.put_frame(f"{G.ROOT}/events-2026-12.parquet", old)
    assert "partial" not in G.record_month(whole, px, fund, "2026-12", start_month="2026-12")
    assert G.record_month(st, px, fund, "2026-12", start_month="2026-12")["partial"] is True      # events만 남아도 조각이다
    pd.testing.assert_frame_equal(st.frames.pop(f"{G.ROOT}/events-2026-12.parquet"), old)
    assert_same_book(st, whole)
    assert st.json[f"{G.ROOT}/2026-12.json"]["events"] == []


def test_partial_rewrite_stops_if_another_run_finished_the_month(live):
    """조각을 확인하는 사이 다른 실행이 그 달을 끝내면 그 표를 덮어쓰지 않는다."""
    px, fund, _ = live
    done = pd.DataFrame({"code": ["TEST01"]})

    class Raced(G.MemoryStore):
        def get_frame(self, name):
            if name == f"{G.ROOT}/2026-12.parquet":
                self.json[f"{G.ROOT}/2026-12.json"] = {"month": "2026-12"}
            return super().get_frame(name)

    st = Raced()
    st.frames[f"{G.ROOT}/2026-12.parquet"] = done.copy()
    with pytest.raises(G.LedgerError, match="덮어쓰지"):
        G.record_month(st, px, fund, "2026-12", start_month="2026-12")
    assert list(st.frames) == [f"{G.ROOT}/2026-12.parquet"] and st.json == {f"{G.ROOT}/2026-12.json": {"month": "2026-12"}}
    pd.testing.assert_frame_equal(st.frames[f"{G.ROOT}/2026-12.parquet"], done)


@pytest.mark.parametrize("gap", ["2025-06", "2027-03"])                            # 창 가운데 달 / 신호 달보다 뒤(사라짐 확정에 쓰는 구간)
@pytest.mark.parametrize("kind, error, why", [("manifest", G.LedgerError, "시세 목록에 빠진 달 1개"), ("missing", RuntimeError, "parquet 없음"),
                                              ("empty", RuntimeError, "parquet 없음")])
def test_record_due_fails_on_price_gaps_without_writing(live, gap, kind, error, why):
    st = cut_store(live)
    name = f"kr/px/{gap}.parquet"
    if kind == "manifest":
        del st.json["kr/px/manifest.json"][gap]
    elif kind == "missing":
        del st.frames[name]
    else:
        st.frames[name] = st.frames[name].head(0)
    before, logs = (set(st.frames), set(st.json)), []
    with pytest.raises(error, match=why):
        G.record_due(st, today=date(2027, 6, 25), log=logs.append)
    assert BF.ledger_hook(st, log=logs.append) is False
    assert (set(st.frames), set(st.json)) == before                                # 장부 파일이 하나도 생기지 않았다
    assert logs == [f"장부: 실패({error.__name__}) — 다음 실행에서 다시 시도"] and not CODE.search(str(logs))


def test_overdue_is_none_without_a_start_month():
    st = G.MemoryStore()
    assert G.overdue(st, today=date(2027, 6, 25)) is None
    for start in ({}, {"passed_on": "2026-12-01"}, {"start_month": ""}, {"start_month": None}):
        st.json[f"{G.ROOT}/start.json"] = start
        assert G.overdue(st, today=date(2027, 6, 25)) is None
    st.json[f"{G.ROOT}/start.json"] = {"start_month": "  "}                        # 읽을 수 없는 시작 달은 '밀린 달 없음'으로 치지 않는다
    with pytest.raises(ValueError):
        G.overdue(st, today=date(2027, 6, 25))


@pytest.mark.parametrize("start, done, today, expected", [
    ("2027-04", (), date(2027, 5, 20), None),                                      # 월말 + 20일
    ("2027-04", (), date(2027, 5, 21), "2027-04"),                                 # 월말 + 21일
    ("2027-04", (), date(2027, 4, 1), None),                                       # 아직 오지 않은 월말
    ("2027-04", ("2027-04",), date(2027, 6, 20), None),                            # 앞 달이 적혀 있으면 다음 달(5/31) 기준
    ("2027-04", ("2027-04",), date(2027, 6, 21), "2027-05"),
    ("2027-04", ("2027-05",), date(2027, 6, 25), "2027-04"),                       # 처음 비어 있는 달을 돌려준다
    ("2026-12", (), date(2027, 1, 20), None),                                      # 해 넘김
    ("2026-12", (), date(2027, 1, 21), "2026-12"),
    ("2026-12", ("2026-12",), date(2027, 2, 20), None),
    ("2026-12", ("2026-12",), date(2027, 2, 21), "2027-01"),
])
def test_overdue_boundaries(start, done, today, expected):
    st = G.MemoryStore()
    st.json[f"{G.ROOT}/start.json"] = {"start_month": start}
    for m in done:
        st.json[f"{G.ROOT}/{m}.json"] = {"month": m}
    assert G.OVERDUE_DAYS == 20 and G.overdue(st, today=today) == expected


def test_overdue_uses_kst_today_by_default(monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2027, 5, 20, 15, 30, tzinfo=timezone.utc).astimezone(tz)   # UTC 5/20, KST 5/21

    monkeypatch.setattr(G, "datetime", Clock)
    st = G.MemoryStore()
    st.json[f"{G.ROOT}/start.json"] = {"start_month": "2027-04"}
    assert G.overdue(st) == "2027-04"


def test_backfill_hook_swallows_ledger_failure():
    class Broken:
        def get_json(self, *a, **k):
            raise RuntimeError("T12340 비밀")

    logs = []
    BF.ledger_hook(Broken(), log=logs.append)                           # 장부가 죽어도 시세 백필은 끝난다
    assert logs == ["장부: 실패(RuntimeError) — 다음 실행에서 다시 시도"]   # 오류 종류만 남는다(메시지에 든 코드는 안 남는다)


def test_fund_refresh_marker_and_years_needed():
    st = G.MemoryStore()
    assert FB.mark_refreshed(st, {"left": 0}, date(2027, 1, 3), 2026, refresh=True) == [2026]
    assert st.get_json("kr/fund/refreshed-2026.json") == {"at": "2027-01-03"}
    assert FB.mark_refreshed(st, {"left": 2}, date(2027, 1, 3), 2025, refresh=True) == []       # 남은 것이 있으면 표시하지 않는다
    assert FB.mark_refreshed(st, {"left": 0}, date(2027, 1, 3), 2025, refresh=False) == []      # 다시 받지 않는 실행은 표시하지 않는다
    assert G.fund_years_needed(pd.Timestamp("2026-12-30")) == [2026]
    assert G.fund_years_needed(pd.Timestamp("2027-02-26")) == [2026]                            # 1~3월: 지난해 사업보고서
    assert G.fund_years_needed(pd.Timestamp("2027-04-30")) == [2026, 2027]
    assert G.fund_years_needed(pd.Timestamp("2027-08-31")) == [2027]
    assert G.fund_refreshed(st, pd.Timestamp("2026-12-30"))[0] and not G.fund_refreshed(st, pd.Timestamp("2027-01-29"))[0]


def test_start_month_is_first_month_end_after_gate_and_never_before_floor():
    assert G.start_month_after(date(2026, 11, 30)) == "2026-12"         # 11월 마지막 평일에 통과 → 처음 오는 월말은 12월
    assert G.start_month_after(date(2026, 12, 15)) == "2026-12"
    assert G.start_month_after(date(2026, 12, 31)) == "2027-01"
    assert G.start_month_after(date(2026, 6, 1)) == "2026-12"           # 하한보다 앞설 수 없다
    st, logs = G.MemoryStore(), []
    assert G.open_ledger(st, {"pass": False}, log=logs.append) is None and st.json == {}
    a = G.open_ledger(st, {"pass": True}, today=date(2026, 12, 1), log=logs.append)
    b = G.open_ledger(st, {"pass": True}, today=date(2027, 5, 1), log=logs.append)
    assert a["start_month"] == "2026-12" and b == a                     # 시작 달은 한 번만 정해진다


def test_rules_version_pins_holdings_on_fixed_data(dev):
    """규칙 판 고정: 같은 합성 자료에서 고른 보유 목록이 달라지면(= 종목 고르기가 바뀌면) 이 테스트가 깨진다.
    그때는 RULES_VERSION을 올리고(36달을 새로 센다) 아래 표에 새 판의 값을 더한다 — 옛 판의 줄은 지우지 않는다."""
    px, fund, _ = dev
    st = G.MemoryStore()
    G.record_month(st, px[px["date"] <= "2021-03-10"], fund, "2021-01", start_month="2021-01", mode="replay")
    G.record_month(st, px[px["date"] <= "2021-03-10"], fund, "2021-02", start_month="2021-01", mode="replay")
    df = st.get_frame(f"{G.ROOT}/2021-02.parquet")
    held = df[df["kind"] == "hold"].sort_values(["line", "pocket", "code"])
    digest = hashlib.sha256("|".join(f"{r.line}/{r.pocket}/{r.code}" for r in held.itertuples()).encode()).hexdigest()[:16]
    pinned = {"v1": PIN_V1}
    assert G.RULES_VERSION in pinned and digest == pinned[G.RULES_VERSION]


PIN_V1 = "2806be1a6fc22777"        # 2021-02 장부의 보유 목록(240줄) 지문


# ------------------------------------------------------------------ 평가(한 번만)
def fake_summaries(n, d_mean=0.012, sd=0.02, seed=3, late=()):
    """평가 로직용 요약 n + 1달(수익은 합성). PL_C1은 PL_BH보다 달마다 평균 d_mean만큼 더 번다."""
    rng = np.random.default_rng(seed)
    bh = rng.normal(0.005, 0.04, n)
    c1 = bh + rng.normal(d_mean, sd, n)
    nav = {"PL_C1/R6": 5e7, "PL_C1/R4": 5e7, "PL_BH/ALL": 1e8, "PL_CAP/ALL": 1e8}
    out, days = [], pd.bdate_range("2027-01-04", periods=(n + 2) * 21)
    for k in range(n + 1):
        t = pd.Timestamp("2026-12-01") + pd.DateOffset(months=k)
        p = {}
        for key, v in nav.items():
            p[key] = {"nav_pre": v, "nav_start": (nav["PL_C1/R6"] + nav["PL_C1/R4"]) / 2 if key.startswith("PL_C1") else v,
                      "nav_post": v, "cash_post": 0.0, "n_hold": 30, "n_buy": 3, "n_sold": 3, "n_stuck": 0, "n_fail_buy": 0,
                      "buy_amt": v * 0.2, "sell_amt": v * 0.2}
        out.append({"month": G.ym(t), "signal": str((t + pd.offsets.MonthEnd(0)).date()), "exec": str(days[k * 21].date()), "asof": str(days[k * 21 + 4].date()),
                    "late_days": 20 if k in late else 4, "rules_version": G.RULES_VERSION, "cover": {"ttm": 0.95, "sue": 0.9}, "pockets": p, "events": []})
        if k < n:
            half = (nav["PL_C1/R6"] + nav["PL_C1/R4"]) / 2
            nav["PL_C1/R6"], nav["PL_C1/R4"] = half * (1 + c1[k] + 0.002), half * (1 + c1[k] - 0.002)
            nav["PL_BH/ALL"] *= 1 + bh[k]
            nav["PL_CAP/ALL"] *= 1 + bh[k] + 0.001
    return out


def eval_store(ss):
    st = G.MemoryStore()
    st.json[f"{G.ROOT}/start.json"] = {"start_month": ss[0]["month"]}
    for s in ss:
        st.json[f"{G.ROOT}/{s['month']}.json"] = s
        st.frames[f"{G.ROOT}/{s['month']}.parquet"] = pd.DataFrame({"line": ["UNIV"] * 2, "pocket": [""] * 2, "code": ["T00010", "T00020"],
                                                                    "kind": ["univ"] * 2, "amount": [3.0, 3.0]})
    return st


SP = lambda execs: pd.Series(np.full(len(execs) - 1, 0.008))  # noqa: E731
ALIVE = {"T00010", "T00020"}


def test_eval_stops_before_36_months_without_lock_or_returns():
    st = eval_store(fake_summaries(36)[:30])                            # 29달치만 있다
    with pytest.raises(EV.EvalStop, match="아직 평가할 수 없다"):
        EV.evaluate(st, SP, alive=ALIVE, log=QUIET)
    assert st.get_json(f"{G.ROOT}/eval-lock-36.json") is None           # 잠금도 결과도 없다(수익을 계산하지 않았다)
    with pytest.raises(EV.EvalStop, match="S&P"):
        EV.evaluate(eval_store(fake_summaries(36)), None, alive=ALIVE, log=QUIET)


def test_eval_locks_before_computing_and_runs_only_once(monkeypatch):
    st = eval_store(fake_summaries(36))
    seen = {}

    def spy(summaries):
        seen["locked"] = st.get_json(f"{G.ROOT}/eval-lock-36.json") is not None   # 수익을 계산하는 순간 잠금이 이미 있어야 한다
        raise RuntimeError("중간에 죽음")
    monkeypatch.setattr(G, "returns_from", spy)
    with pytest.raises(RuntimeError):
        EV.evaluate(st, SP, alive=ALIVE, log=QUIET)
    assert seen["locked"] and st.get_json(f"{G.ROOT}/eval-result-36.json") is None
    monkeypatch.undo()
    with pytest.raises(EV.EvalStop, match="이유"):
        EV.evaluate(st, SP, alive=ALIVE, log=QUIET)                      # 잠금만 있고 결과가 없다 → 이유 없이는 다시 못 돈다
    res = EV.evaluate(st, SP, alive=ALIVE, reason="첫 실행이 메모리 부족으로 죽음", log=QUIET)
    assert res["lock"]["attempt"] == 2 and res["lock"]["retries"][0]["reason"].startswith("첫 실행")     # 다시 돌았다는 사실이 결과에 남는다
    with pytest.raises(EV.EvalStop, match="이미 끝났다"):
        EV.evaluate(st, SP, alive=ALIVE, reason="한 번 더", log=QUIET)    # 결과가 있으면 이유가 있어도 안 된다


def test_eval_classifies_each_registered_branch():
    good = EV.evaluate(eval_store(fake_summaries(36, d_mean=0.012, sd=0.008)), SP, alive=ALIVE, log=QUIET)
    assert good["skill"]["pass"] and good["code"] == "통과" and good["useful"]["pass"]              # 실력·쓸모 둘 다 넘으면 통과
    assert 0.5 < good["skill"]["dsr_1"] <= 1.0 and good["skill"]["dsr_cumulative"] <= good["skill"]["dsr_1"]   # 누적 시도 기준이 더 엄하다
    assert set(good["lines"]) == {"PL_C1", "PL_R6", "PL_R4", "PL_BH", "PL_CAP"}
    assert good["skill"]["alpha_t"] > 2.0 and 0.5 < good["skill"]["beta"] < 1.5 and good["skill"]["late_months"] == []   # 알파·민감도도 결과에 싣는다
    weak = EV.evaluate(eval_store(fake_summaries(36, d_mean=0.012, sd=0.02)), SP, alive=ALIVE, log=QUIET)
    assert weak["code"] == "애매" and not weak["skill"]["rules"]["S1"] and not weak["skill"]["close"]     # 평균은 플러스인데 t가 모자란다
    zero = EV.evaluate(eval_store(fake_summaries(36, d_mean=-0.002)), SP, alive=ALIVE, log=QUIET)
    assert zero["code"] == "닫음" and zero["skill"]["close"]
    mid = EV.evaluate(eval_store(fake_summaries(36, d_mean=0.006, sd=0.03, seed=5)), SP, alive=ALIVE, log=QUIET)
    assert mid["code"] in ("애매", "닫음") and not mid["skill"]["rules"]["S1"]

    s_ok = {"pass": True, "close": False}
    assert EV.classify({"pass": True}, s_ok, {"pass": True})[0] == "통과"
    assert EV.classify({"pass": True}, s_ok, {"pass": False})[0] == "실력만(보류)"
    assert EV.classify({"pass": True}, {"pass": False, "close": True}, {"pass": True})[0] == "닫음"
    assert EV.classify({"pass": True}, {"pass": False, "close": False}, {"pass": True})[0] == "애매"
    assert EV.classify({"pass": False}, s_ok, {"pass": True})[0] == "판정 불가"


def test_eval_data_gates_block_without_touching_returns(monkeypatch):
    monkeypatch.setattr(G, "returns_from", lambda s: (_ for _ in ()).throw(AssertionError("수익을 계산하면 안 된다")))
    late = EV.evaluate(eval_store(fake_summaries(36, late=(1, 5, 9, 13, 17))), SP, alive=ALIVE, log=QUIET)   # 늦게 채운 달이 5개(한도 4)
    assert late["code"] == "판정 불가" and "lock" not in late
    ss = fake_summaries(36)
    ss[10]["rules_version"] = "v2"
    assert EV.evaluate(eval_store(ss), SP, alive=ALIVE, log=QUIET)["code"] == "판정 불가"                     # 규칙 판이 중간에 바뀌었다
    assert EV.evaluate(eval_store(fake_summaries(36)), SP, alive=None, log=QUIET)["code"] == "판정 불가"      # 생존 편향을 확인하지 못했다


def test_eval_survivor_gap_and_second_look_rules():
    ss = fake_summaries(36)
    st = eval_store(ss)
    for s in ss:                                                         # 사라진 후보(T00020)는 재무가 없었다 → 차이 100%p
        st.frames[f"{G.ROOT}/{s['month']}.parquet"] = pd.DataFrame({"line": ["UNIV"] * 2, "pocket": [""] * 2, "code": ["T00010", "T00020"],
                                                                    "kind": ["univ"] * 2, "amount": [3.0, 0.0]})
    g = EV.survivor_gap(st, ss, {"T00010"})
    assert not g["pass"] and g["차이"] == pytest.approx(1.0)
    assert EV.survivor_gap(st, ss, {"T00010", "T00020"})["pass"]         # 사라진 후보가 없으면 통과
    with pytest.raises(EV.EvalStop, match="36달과 60달"):
        EV.evaluate(eval_store(fake_summaries(36)), SP, n=48, alive=ALIVE, log=QUIET)
    with pytest.raises(EV.EvalStop, match="애매"):
        EV.evaluate(eval_store(fake_summaries(60)), SP, n=60, alive=ALIVE, log=QUIET)   # 36달 결과 없이 60달로 건너뛸 수 없다


def test_useful_rule_needs_to_beat_both_sp_and_index_mix():
    a, b = {"after_tax_cagr": 0.10, "mdd": -0.20}, {"after_tax_cagr": 0.10, "mdd": -0.195}
    assert EV.better(a, b) and not EV.better({"after_tax_cagr": 0.10, "mdd": -0.22}, b)      # 수익이 같으면 낙폭이 1%p 넘게 깊으면 안 된다
    assert EV.better({"after_tax_cagr": 0.095, "mdd": -0.15}, b)                              # 수익이 1%p 안에서 낮아도 낙폭이 3%p 얕으면 낫다
    assert not EV.better({"after_tax_cagr": 0.08, "mdd": -0.10}, b)


def test_ledger_baselines_match_lab_money_books(dev):
    """장부의 기준선 두 줄은 실험실의 금액 장부(`lab.drift_book`·`lab.cap_book`)와 같은 숫자를 낸다 — 서로 다른 두 구현의 맞대기."""
    from quant.kr.experiments3 import month_arrays
    px, fund, corp = dev
    led = G.returns_from(G.replay_dev(px, fund, log=QUIET))
    days = pd.DatetimeIndex(sorted(px["date"].unique()))
    cut = days[(days.year == 2024) & (days.month == 8)][0]
    p = P.Panel.build(px[px["date"] <= cut], traded_by="volume")
    ds = L.build(p, fund, corp, None, None, start=G.DEV[0], end=G.DEV[1], gone_loss=G.GONE_RECOVER, log=QUIET, **UNIV)
    mk = L.market(p, ds.dates, G.GONE_RECOVER)
    months = [t for t in mk.me if t <= pd.Timestamp(G.DEV[1])]
    arr = month_arrays(L.walk(ds, {"kind": "rule", "spec": G.FAM["R4"]}, log=QUIET), mk, corp, months)
    idx = [G.ym(m["t"]) for m in arr]
    bh = pd.Series(L.drift_book(arr, screen=False, rebalance="never", tax_by_year={})["net"], index=idx)
    cap = pd.Series(L.cap_book(arr)["net"], index=idx)
    assert (led["PL_BH"] - bh).abs().max() < 1e-6
    assert (led["PL_CAP"] - cap).abs().max() < 1e-6


def test_report_only_earnings_line_is_reported_not_judged():
    """판정 #216: 실적 칸만의 줄은 결과에 적되 판정 규칙(S1~S6)에는 들어가지 않는다. 시도 수 339."""
    import numpy as np
    import pandas as pd

    from quant.kr import ledger_eval as LE
    rng = np.random.default_rng(0)
    n = 36
    ret = pd.DataFrame({k: rng.normal(0.01, 0.03, n) for k in ("PL_C1", "PL_BH", "PL_CAP", "PL_R6", "PL_R4")})
    s = LE.skill(ret, None)
    assert set(s["rules"]) == {"S1", "S2", "S3", "S4", "S5", "S6"} and s["report_only"]["months"] == n
    assert abs(s["report_only"]["PL_R6 − PL_BH 월 평균"] - float((ret["PL_R6"] - ret["PL_BH"]).mean())) < 1e-12
    assert LE.TRIALS == 339
