"""추세선 돌파(Fable 설계 #808·#816) 관문: 누수 검사 연결·건수 문턱(G4)·자료 항목·시간·덜 끝난 관문 이어 돌리기(gates.run). 합성 시세·가짜 종목·가짜 저장소만 — 인터넷·DB 없음."""
import copy
import dataclasses
import json
import re
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from bohelp import BO_WORDS, BO_YEARS, KR_LONG, Bars, BoConn, BoStore, Conn, D, bo_pack, bo_raw, calm_walk, gates_ok, post_bars, us_store
from cuthelp import shift
from mixhelp import FakeConn

from quant.dl import members as M
from quant.lab.track import bodata as BD
from quant.lab.track import bogates as BG
from quant.lab.track import borun as BX
from quant.lab.track import breakout as BK
from quant.lab.track import cutcheck as CC
from quant.lab.track import daybook as DB
from quant.lab.track import feats as FE
from quant.lab.track import gates as G
from quant.lab.track import rules as R
from quant.lab.track import run as TR
from quant.lab.track import spec as SP
from quant.lab.track import tests_bo as TB

MARKETS = pytest.mark.parametrize("market", ["us", "kr"])
BOTH = {"TK_RULE_10": "us", "TK_RULE_11": "kr"}
GATES = "lab/track/gates.json"


@pytest.fixture(autouse=True)
def _small(monkeypatch):
    """합성 종목은 12개라 후보 하한만 낮춘다."""
    monkeypatch.setattr(TB, "MIN_CANDS", {"us": 5, "kr": 5})


class Tick:
    """부를 때마다 step초씩 가는 가짜 시계."""

    def __init__(self, step):
        self.t, self.step = 0.0, step

    def __call__(self):
        self.t += self.step
        return self.t


class Clean:
    """늘 통과하는 가짜 누수 검사(시간·연결만 보는 시험용)."""

    def __init__(self, raw, bounds, days=None, *, clock=None):
        assert raw is not None and bounds

    def names(self):
        return ["가", "나"]

    def run(self, name):
        return {"name": name, "ok": True, "items": [], "counts": {}, "min": 0.0}


@pytest.fixture
def clean_cut(monkeypatch):
    monkeypatch.setattr(CC, "Check", Clean)


@pytest.fixture
def few_cuts(monkeypatch):
    """진짜 누수 검사 가운데 처음·가운데·끝 신호일(한국은 ⓐ만)과 하루 당기기만 돌린다 — 모든 묶음은 test_clean_data_passes와 tests/test_track_cutcheck.py가 본다."""
    real = CC.Check.names

    def names(self):
        got = real(self)
        days = {str(d.date()) for d in CC._three(self.signals)}
        return [n for n in got if n == "G3|전부" or "없음" in n or (n.startswith("G1|원래|") and n.split("|")[2] in days and n.split("|")[3] in (CC.US, CC.EVE))]
    monkeypatch.setattr(CC.Check, "names", names)


def gate(pack, clock=None, **kw):
    return BG.gate(pack, BO_YEARS[pack.market], clock=clock or Tick(0.001), **kw)


# ---------------------------------------------------------------- 누수 검사(진짜 cutcheck)

def _gappy(idx, seed, drift):
    """40거래일마다 시가부터 7% 내려앉는 종목(시가 손절이 자연히 있게)."""
    b = calm_walk(idx, seed, drift + 0.0018)
    for i in range(300 + 7 * seed, len(idx), 40):
        shift(b, i, 0.93)
    return b


def test_clean_data_passes():
    """미국: 설계의 묶음 전부."""
    t = gate(bo_pack("us", make=_gappy))
    cut = t["cut"]
    assert t["pass"] is True and t["reasons"] == [] and t["data"]["rows_after_seal"] == 0
    assert cut["ok"] is True and len(cut["names"]) == len(cut["parts"]) >= 15 and cut["started"] is None and cut["breaks"] == {} and all(p["ok"] and p["items"] == [] for p in cut["parts"])
    assert {n.split("|")[0] for n in cut["names"]} == {"G1", "G2", "G3"}


@MARKETS
def test_clean_signal_days_pass(few_cuts, market):
    t = gate(bo_pack(market))
    assert t["pass"] is True and t["cut"]["ok"] is True and len(t["cut"]["parts"]) == 4


def _next_us(name, ahead):
    """주문 금액을 정할 때 다음 미국 날(ahead='next') 또는 오늘 밤(ahead='tonight')의 SPY·환율을 보는 코드."""
    real = DB._Run._judge

    def judge(self, t):
        keep = self.row[R.SPX], self.rt
        i = int(self.W.searchsorted(self.p.cal[t], side="right" if ahead == "next" else "left"))
        if i < len(self.W):
            if name == "spy":
                self.row[R.SPX] = float(self.spx[i])
            else:
                self.rt = float(self.rate[i])
        try:
            return real(self, t)
        finally:
            self.row[R.SPX], self.rt = keep
    return lambda m: m.setattr(DB._Run, "_judge", judge)


def _roll_members(m):
    real = BD.build

    def build(raw, cut=None):
        p = real(raw, cut)
        return dataclasses.replace(p, cand=np.roll(p.cand, -1, axis=0))
    m.setattr(BD, "build", build)


def _later_top(m):
    real = FE.stock_candidates
    m.setattr(FE, "stock_candidates", lambda stock, d, n=200: real(stock, pd.Timestamp(d) + pd.Timedelta(days=60), 6))


def _gate_ahead(m):
    real = BK.index_gate
    m.setattr(BK, "index_gate", lambda level: real(level).shift(-1, fill_value=False))


LEAKS = {"고점을 확정 전에 씀": lambda m: m.setattr(BK, "confirm_day", lambda i, n: i), "t 뒤 구성종목(미국)": _roll_members, "t 뒤 시총(한국)": _later_top,
         "다음 날 지수 필터": _gate_ahead, "다음 날 SPY로 금액": _next_us("spy", "next"), "다음 날 환율로 금액": _next_us("fx", "next"),
         "오늘 밤 SPY로 금액(한국)": _next_us("spy", "tonight"), "오늘 밤 환율로 금액(한국)": _next_us("fx", "tonight")}


@pytest.mark.parametrize("market,name", [(m, k) for k in LEAKS for m in ("us", "kr") if not (("(미국)" in k and m == "kr") or ("(한국)" in k and m == "us"))])
def test_leaks_are_caught(monkeypatch, few_cuts, market, name):
    LEAKS[name](monkeypatch)
    t = gate(bo_pack(market))
    assert t["pass"] is False and t["cut"]["ok"] is False and any(r.startswith("누수 검사 실패") for r in t["reasons"])
    assert any(not p["ok"] and p["name"].startswith("G1|") for p in t["cut"]["parts"])


SELL_S = 800                                                                                  # 여덟 종목의 신호일 — 26일 뒤 종가가 상승 추세선을 깬다


def _sell_near_signal(idx, seed, drift):
    """추세선 이탈(신호 26일 뒤) 바로 앞날에 다른 종목의 신호가 나는 자료 — 매도 예약을 신호일 t에서 비교할 수 있다."""
    if seed <= 8:
        return post_bars(idx, SELL_S)
    return Bars(idx).plant(SELL_S + (25 if seed <= 10 else 100)) if seed <= 11 else Bars(idx)


@MARKETS
def test_sell_decision_looking_ahead_is_caught(monkeypatch, few_cuts, market):
    """추세선 매도 판단이 다음 날 종가를 보게 바꾼 코드: 매도 주문은 t 뒤에야 체결되므로 예약 자체를 비교해야 잡힌다."""
    pack = bo_pack(market, make=_sell_near_signal, spy_ret=0.0004)
    clean = gate(pack)
    assert clean["cut"]["ok"] is True and clean["pass"] is True

    def ahead(self, t):
        for x in self.pos:
            if x.armed >= 0 and x.exit is None and BK.line_broken(self.p.c[t + 1, x.j], self.t.up[t, x.j]):
                x.exit = "추세선"
    monkeypatch.setattr(DB._Run, "_trend", ahead)
    t = gate(pack)
    assert t["pass"] is False and any("걸린 매도" in i for p in t["cut"]["parts"] for i in p["items"])


def test_same_when_pulled_fails(monkeypatch, few_cuts):
    monkeypatch.setattr(CC, "pull_one_day", lambda raw: raw)
    t = gate(bo_pack("us"))
    assert t["pass"] is False and [p["name"] for p in t["cut"]["parts"] if not p["ok"]] == ["G3|전부"]


@MARKETS
def test_no_signal_day_fails(market):
    t = gate(bo_pack(market, make=lambda idx, seed, drift: Bars(idx)))
    assert t["pass"] is False and [p["items"] for p in t["cut"]["parts"]] == [[CC.NO_DAY]] and t["reasons"] == ["누수 검사 실패(묶음 1개: G1|신호일|없음)"]


def _gapped(idx, seed, drift):
    """신호는 나지만 다음 날 시가가 늘 +5%라 아무것도 사지 않는다."""
    b = Bars(idx)
    b.plant(600 + 30 * seed, after=105.0)
    return b


@MARKETS
def test_no_stock_fill_fails(few_cuts, market):
    closed = {"spy_ret": -0.0004} if market == "us" else {"k": pd.Series(np.linspace(200.0, 50.0, len(KR_LONG)), index=KR_LONG)}      # 시장 필터가 늘 닫혀 대표 판만 빈 장부
    for pack in (bo_pack(market, make=_gapped, spy_ret=0.0004), bo_pack(market, **closed)):
        t = gate(pack)
        assert t["pass"] is False and t["cut"]["parts"] and all(p["items"] == [CC.NO_FILL] for p in t["cut"]["parts"])


# ---------------------------------------------------------------- 자료 항목

@MARKETS
def test_candidate_floor(monkeypatch, market):
    pack, years = bo_pack(market), BO_YEARS[market]
    cands = BG.data_items(pack, years)["cands"]
    assert list(cands) == [str(y) for y in range(years[0], years[0] + 4)]
    monkeypatch.setitem(TB.MIN_CANDS, market, 12)
    c = np.tile(np.arange(len(pack.cols)) < 12, (len(pack.cal), 1))
    full = dataclasses.replace(pack, cand=c)
    assert BG.data_items(full, years)["ok"] is True                                           # 정확히 하한이면 통과
    c[np.flatnonzero(pack.cal.year == years[0] + 2)[0], 0] = False                             # 한 해에 하루 하나만 모자라도
    got = gate(full)
    assert got["pass"] is False and got["reasons"] == [f"자료 대기: 하루 평균 후보 12개 미만인 해 1개({years[0] + 2})"] and "time" not in got and got["cut"]["parts"] == []
    assert got["data"]["cands"][str(years[0] + 2)] == 12.0                                     # 반올림한 값이 아니라 실제 평균으로 본다


def test_rows_after_seal(clean_cut):
    pack = bo_pack("us")
    raw, row = pack.raw, lambda x, d: pd.concat([x, x.iloc[-1:].set_axis([D(d)])])
    late = {**raw, "px": {**raw["px"], "TEST03": row(raw["px"]["TEST03"], "2023-01-03")}}
    ok = {**raw, "px": {**raw["px"], "TEST03": row(raw["px"]["TEST03"], "2022-12-30")}}
    seal = {**raw, "common": {**raw["common"], "fx": row(raw["common"]["fx"], "2025-07-01")}}
    for r, n in ((ok, 0), (late, 1), (seal, 1)):
        t = gate(dataclasses.replace(pack, raw=r))
        assert t["data"]["rows_after_seal"] == n and t["pass"] is (n == 0) and (n == 0 or t["reasons"] == ["자료 대기: 봉인 뒤 자료 1줄"])
    kr = bo_pack("kr")
    t = gate(dataclasses.replace(kr, raw={**kr.raw, "k": row(kr.raw["k"], "2025-07-01")}))
    assert t["pass"] is False and t["data"]["rows_after_seal"] == 1
    with pytest.raises(ValueError):
        BG.data_items(dataclasses.replace(pack, raw=None), BO_YEARS["us"])                      # 원자료를 모르면 통과시키지 않는다


def test_blank_days_and_cut_windows():
    pack = bo_pack("us")

    def hole(name, d):
        s = getattr(pack, name).copy()
        s.loc[D(d)] = np.nan
        return dataclasses.replace(pack, **{name: s})
    r = pack.rets.copy()
    r.loc[D("2005-05-03"), R.SPX] = np.nan
    for p, want in ((hole("spx_open", "2004-05-03"), "SPY 시가(빈 날 1일)"), (hole("fx", "2004-05-03"), "원/달러 환율(빈 날 1일)"), (dataclasses.replace(pack, rets=r), "SPY 종가(빈 날 1일)")):
        t = gate(p)
        assert t["pass"] is False and t["reasons"] == [f"자료 대기: {want}"] and "time" not in t
    assert BG.data_items(hole("spx_open", "2002-05-03"), BO_YEARS["us"])["ok"] is True          # 구간 기간 밖
    assert BG.data_items(pack, [2003, 2004, 2005])["cut_windows"] == 1


def test_korean_calendar_holes():
    pack, years = bo_pack("kr"), BO_YEARS["kr"]
    keep = lambda f: dataclasses.replace(pack, cal=pack.cal[f(pack.cal)], cand=pack.cand[f(pack.cal)])  # noqa: E731
    look = lambda p: BG.data_items(p, years)["wait"]  # noqa: E731
    assert look(pack) == []
    out14 = keep(lambda c: ~((c > D("2012-03-01")) & (c < D("2012-03-15"))))                   # 3월 1일 → 15일 = 14일: 넘지 않음
    assert look(out14) == []
    assert look(keep(lambda c: ~((c > D("2012-03-01")) & (c < D("2012-03-16"))))) == ["한국 거래일 간격 14일 초과 1건"]
    assert "한국 주식 시세가 마지막 구간 끝보다 먼저 끝남" in look(keep(lambda c: c < D("2014-12-30")))
    assert any("14일 초과" in w for w in look(keep(lambda c: c > D("2010-02-01"))))              # 앞이 늦게 시작
    k = pack.raw["k"].drop(D("2012-05-02"))
    assert look(dataclasses.replace(pack, raw={**pack.raw, "k": k})) == ["코스피200(빈 날 1일)"]


# ---------------------------------------------------------------- 건수(G4)

BACK, DROP = "20거래일 넘게 비었다 돌아온 종목", "종목 수 급감 달"


def counted(pack, **n):
    return dataclasses.replace(pack, counts={**pack.counts, **n})


@MARKETS
def test_gap_return_threshold(market):
    """종목 수의 정확히 2%는 통과, 하나라도 넘으면 자료 대기."""
    pack, years = bo_pack(market), BO_YEARS[market]
    for n, back, ok in ((100, 2, True), (100, 3, False), (99, 2, False), (50, 1, True), (49, 1, False), (12, 0, True), (150, 3, True), (149, 3, False)):
        d = BG.data_items(counted(pack, **{"종목": n, BACK: back}), years)
        assert d["ok"] is ok and d["wait"] == ([] if ok else [f"20거래일 넘게 비었다 돌아온 종목 {back}개(종목 {n}개의 2% 초과)"]), (n, back)
        assert d["counts"][BACK] == back


def test_gap_return_counts_real_gaps():
    """진짜 자료에서: 한 종목의 줄이 19일 비면 세지 않고, 20일 넘게 비었다 돌아오면 자료 대기(12개 중 1개는 2% 초과)."""
    raw = bo_raw("us")
    f = raw["px"]["TEST03"]
    for n, ok in ((19, True), (21, False)):
        d = BG.data_items(BD.build({**raw, "px": {**raw["px"], "TEST03": f.drop(f.index[700:700 + n])}}), BO_YEARS["us"])
        assert (d["counts"][BACK], d["ok"]) == (int(not ok), ok)


def test_month_drop_threshold():
    """한국 달별 종목 수: 앞 달보다 정확히 20% 줄면 통과, 넘게 줄면 자료 대기. 미국은 보지 않는다."""
    def pack(gone, n=10):
        """n종목 가운데 앞의 gone개가 2012-06-01부터 상장 목록에서 사라짐."""
        raw = bo_raw("kr", n=n)
        codes = sorted(set(raw["kr_px"]["code"]))[:gone]
        px = raw["kr_px"]
        return BD.build({**raw, "kr_px": px[~(px["code"].isin(codes) & (px["date"] >= D("2012-06-01")))]})
    for gone, n, ok in ((2, 10, True), (3, 10, False), (3, 15, True), (4, 15, False), (0, 10, True)):
        d = BG.data_items(pack(gone, n), BO_YEARS["kr"])
        assert d["ok"] is ok and d["wait"] == ([] if ok else ["종목 수가 앞 달보다 20% 넘게 준 달 1개"]), (gone, n)
    assert BG.data_items(counted(bo_pack("us"), **{DROP: 5}), BO_YEARS["us"])["ok"] is True


@MARKETS
def test_missing_count_is_unknown(market):
    pack = bo_pack(market)
    for key in ("종목", BACK, *((DROP,) if market == "kr" else ())):
        with pytest.raises(KeyError):
            BG.data_items(dataclasses.replace(pack, counts={k: v for k, v in pack.counts.items() if k != key}), BO_YEARS[market])


@pytest.mark.parametrize("market,bad", [("us", {BACK: 3, "종목": 100}), ("kr", {BACK: 3, "종목": 100}), ("kr", {DROP: 1})])
def test_confirm_stops_before_lock_on_counts(tmp_path, monkeypatch, market, bad):
    """관문이 이미 통과를 적었어도 확인이 같은 함수로 다시 보고 잠그기 전에 멈춘다."""
    sid = next(i for i, m in BOTH.items() if m == market)
    monkeypatch.setattr(BX, "plate", lambda *a: pytest.fail("장부를 돌리면 안 된다"))
    conn, store = FakeConn(), BoStore(gates_ok(sid))
    assert BX.run_oos(conn, store, SP.REGISTRY[sid], "sha", "CODE", tmp_path, lambda s: None, pack=counted(bo_pack(market), **bad), years=BO_YEARS[market]) == 0
    js = json.loads((tmp_path / f"track-{sid}-oos.json").read_text(encoding="utf-8"))
    assert js["status"] == "자료 대기" and conn.rows == [] and store.puts == {}


@MARKETS
def test_data_items_never_runs_books(monkeypatch, clean_cut, market):
    pack, calls = bo_pack(market), []
    for name in ("run_days", "run_random"):
        monkeypatch.setattr(DB, name, lambda *a, name=name, real=getattr(DB, name), **k: calls.append(name) or real(*a, **k))
    assert BG.data_items(pack, BO_YEARS[market])["ok"] is True and calls == []
    assert gate(pack)["pass"] is True and {"run_days", "run_random"} <= set(calls)                # 관문은 부른다(세는 장치가 살아 있음)


@MARKETS
def test_book_counts(monkeypatch, market):
    """대표 판은 구간마다 한 번, 맞수는 구간마다 씨앗 0·1. 특별 처리 건수의 합이 장부 결과와 같다."""
    pack, years, seen = bo_pack(market), BO_YEARS[market], []
    real, rival = DB.run_days, DB.run_random

    def days(p, tab, a, z, knobs, **k):
        got = real(p, tab, a, z, knobs, **k)
        if k.get("plan") is None:
            seen.append(("S" if knobs is BK.PLATES["S"] else "?", a.year))
            got["counts"] = {**got["counts"], DB.END_REST: 10 + a.year % 2, DB.KR_TAXED: 1}
        return got

    def rnd(p, tab, a, z, r, k, **kw):
        got = rival(p, tab, a, z, r, k, **kw)
        seen.append((k, a.year))
        got["counts"] = {**got["counts"], DB.UP_BUY: 100 + k}
        return got
    monkeypatch.setattr(DB, "run_days", days)
    monkeypatch.setattr(DB, "run_random", rnd)
    b = BG.book_items(pack, years)
    assert sorted(seen, key=str) == sorted([(w, y) for y in years for w in ("S", 0, 1)], key=str)
    assert b["S"][DB.END_REST] == 21 and b["S"][DB.KR_TAXED] == 2 and b["맞수"][DB.UP_BUY] == 402
    assert set(b["S"]) == set(b["맞수"]) == {DB.END_REST, DB.GONE, DB.LOCKED, DB.UP_BUY, DB.KR_TAXED, DB.KR_TAXED_REST}


def test_secured_share_by_year():
    """미국 시세 확보율: 그해 하루라도 지수 안이던 표본 종목 중 하루라도 후보가 된 비율. 시세 없는 종목은 분모에만 든다."""
    raw = bo_raw("us")
    raw["spells"] = [*raw["spells"], M.Spell("TEST98", "2004-12-31", "2005-01-04"), M.Spell("TEST99", "1996-01-02", "2003-01-01")]      # 시세 없음: 하나는 2004·2005년에 걸치고 하나는 2003년 앞에 나감
    pack = BD.build(raw)
    d = BG.data_items(pack, BO_YEARS["us"])
    assert d["secured"] == {"2003": 1.0, "2004": round(12 / 13, 4), "2005": round(12 / 13, 4), "2006": 1.0}      # 2003년 분모 11(나중 편입 하나 빠짐)
    assert BG.secured(pack, [1990]) == {"1990": None} and "secured" not in BG.data_items(bo_pack("kr"), BO_YEARS["kr"])


# ---------------------------------------------------------------- 시간

def test_time_limit_boundaries():
    sec = {"load": 0.0, "build": 0.0, "table": 0.0, "s": 0.0, "w": 0.0, "equal": 0.0, "random": 0.5}
    est = lambda windows: (lambda n: BG.estimate_min(sec, windows, n, 5))  # noqa: E731
    assert BG.LIMIT_MIN == 150.0
    assert BG.pick_random(est(45)) == (200, 150.0)                                             # 45 × 200개 × 0.5초 × 두 판 = 정확히 150분
    n, m = BG.pick_random(est(46))
    assert n == 100 and m == pytest.approx(46 * 100 / 60)
    assert BG.pick_random(est(90)) == (100, 150.0) and BG.pick_random(est(91))[0] is None
    assert BG.pick_random(lambda n: float("nan"))[0] is None                                   # 모르면 실행 불가
    one = dict.fromkeys(sec, 1.0)
    # 읽기 + 깎기 없는 묶음 + 신호 표 6 · 구간마다 판 7 + 깎기 없는 S + 이웃 6 + 보고만 6 + 뺀 판 1 + 고루 들기 2 + 맞수 두 판
    assert BG.estimate_min(one, 18, 200, 6) == pytest.approx((1 + 1 + 6 + 18 * (7 + 1 + 6 + 6 + 1 + 2 + 2 * 200)) / 60)
    for k, n in (("random", 18 * 400), ("equal", 18 * 2), ("s", 18 * (5 + 1 + 6 + 6 + 1)), ("w", 18 * 2), ("table", 6), ("build", 1), ("load", 1)):
        assert BG.estimate_min({**dict.fromkeys(sec, 0.0), k: 60.0}, 18, 200, 6) == pytest.approx(n), k
    assert len(BX.report_plates("us")) == len(BX.report_plates("kr")) == 6


def test_time_gate_with_fake_clock(clean_cut, monkeypatch):
    monkeypatch.setattr(BG, "STOP_MIN", 1e9)                                                  # 시계가 빨라도 묶음은 돌린다(어림만 보는 시험)
    pack = bo_pack("us")
    total = lambda n: 7 + 2 * (23 + 2 * n)  # noqa: E731                                       한 항목이 1초일 때 구간 2개의 전체 초(읽기 0)
    for step, n in ((9000 / total(200) * 0.999, 200), (9000 / total(200) * 1.001, 100), (9000 / total(100) * 0.999, 100), (9000 / total(100) * 1.001, None)):
        t = gate(pack, Tick(step))
        assert t["time"]["n_random"] == n and t["pass"] is (n is not None) and t["time"]["ok"] is (n is not None)
        assert t["time"]["total_min"] == pytest.approx(step * total(n or 100) / 60, abs=0.01)
    assert t["reasons"] == ["실행 불가: 맞수 100개로도 150분 초과"]
    assert gate(pack, Tick(0.001), load_sec=9000.1)["time"]["n_random"] is None                 # 자료 읽기도 센다


def test_too_slow_gate_blocks_the_lock(tmp_path, monkeypatch, clean_cut):
    """100개로도 넘으면 관문이 실패로 적히고 확인이 잠그지 않는다(관문 → gates.json → 확인을 이어서)."""
    monkeypatch.setattr(SP, "REGISTRY", {k: SP.REGISTRY[k] for k in BOTH})
    monkeypatch.setattr(BD, "load", lambda conn, store, market: (bo_pack(market), []))
    monkeypatch.setattr(TB, "BO", {k: dataclasses.replace(v, years=tuple(BO_YEARS[v.market])) for k, v in TB.BO.items()})
    monkeypatch.setattr(BG, "STOP_MIN", 1e9)
    store, conn = _Live(), BoConn()
    assert G.run(conn, store, "sha", tmp_path, lambda s: None, clock=Tick(30.0), code="CODE") == 0
    assert store.puts["lab/track/gates.json"]["tests"]["TK_RULE_10"]["pass"] is False
    assert BX.run_oos(conn, store, SP.REGISTRY["TK_RULE_10"], "sha", "CODE", tmp_path, lambda s: None, pack=bo_pack("us"), years=BO_YEARS["us"]) == 0 and conn.added == []
    assert G.run(conn, store, "sha", tmp_path, lambda s: None, clock=Tick(15.0), code="CODE") == 0
    seen = []
    monkeypatch.setattr(BX, "random_means", lambda ctx, runs, n: seen.append(n) or [0.0] * n)
    BX.run_oos(conn, store, SP.REGISTRY["TK_RULE_10"], "sha", "CODE", tmp_path, lambda s: None, pack=bo_pack("us"), years=BO_YEARS["us"])
    assert seen == [100, 100] and conn.locks() == ["TK_RULE_10_OOS2_LOCK"]                    # 관문이 줄인 100개로 두 판(대표·깎기 없는 판)을 돈다


class _Live(BoStore):
    """저장한 gates.json을 다시 읽어 주는 저장소."""

    def get_json(self, key, default=None):
        return self.puts.get(key, default)


# ---------------------------------------------------------------- gates.run 연결

def _run_gates(tmp_path, monkeypatch, load, ids=tuple(BOTH), clock=None):
    monkeypatch.setattr(SP, "REGISTRY", {k: SP.REGISTRY[k] for k in ids})
    monkeypatch.setattr(BD, "load", load)
    monkeypatch.setattr(TB, "BO", {k: dataclasses.replace(v, years=tuple(BO_YEARS[v.market])) for k, v in TB.BO.items()})
    store, conn, said = _Live(), FakeConn(), []
    rc = G.run(conn, store, "sha", tmp_path, said.append, clock=clock or Tick(0.01), code="CODE")
    assert conn.rows == []                                                                    # 장부 줄 0·잠금 0
    return rc, store.puts["lab/track/gates.json"], said


@pytest.mark.parametrize("bad", ["us", "kr"])
def test_one_gate_error_keeps_others(tmp_path, monkeypatch, clean_cut, bad):
    def load(conn, store, market):
        if market == bad:
            raise ZeroDivisionError("KS_900010 TEST01")
        return bo_pack(market), []
    rc, js, said = _run_gates(tmp_path, monkeypatch, load)
    hurt, fine = (next(i for i, m in BOTH.items() if (m == bad) is x) for x in (True, False))
    assert rc == 3 and js["partial"] is False and set(js["tests"][hurt]) == {"pass", "reasons", "cut"}
    assert (js["tests"][hurt]["pass"], js["tests"][hurt]["reasons"], js["tests"][hurt]["cut"]["ok"]) == (False, ["관문 오류(ZeroDivisionError)"], False)
    assert js["tests"][fine]["pass"] is True and js["tests"][fine]["time"]["n_random"] == 200


def test_gate_dispatch(tmp_path, monkeypatch):
    seen, reg = {}, SP.REGISTRY
    for mod, name in ((BG, "one"), (G, "_one_mix"), (G, "_one")):
        monkeypatch.setattr(mod, name, lambda conn, store, spec, clock, turn=None, name=name: seen.setdefault(spec.id, name) and {"pass": False, "reasons": ["가짜"]})
    assert G.run(None, BoStore(), "sha", tmp_path, lambda s: None) == 0
    mix = {f"TK_RULE_{i}" for i in range(5, 10)}
    assert seen == {i: "one" if i in BOTH else "_one_mix" if i in mix else "_one" for i in reg} and len(seen) == 21


def test_other_tracks_keep_verdict_and_get_no_cut(tmp_path, monkeypatch):
    """14개와 통합 바구니: 저마다의 관문이 준 pass·reasons·다른 칸은 그대로이고 cut만 '연결 함수 없음'으로 붙는다."""
    own, others = {}, [i for i in SP.REGISTRY if i not in BOTH]
    for n, sid in enumerate(others):
        own[sid] = {"pass": True, "reasons": [], "shake": {"ok": True}} if n % 3 else {"pass": False, "reasons": [f"흔들기 검사 실패(가짜 {n})", "2025-07 뒤 3줄"]}
    for name in ("_one", "_one_mix"):
        monkeypatch.setattr(G, name, lambda conn, store, spec, clock: copy.deepcopy(own[spec.id]))
    monkeypatch.setattr(BG, "one", lambda conn, store, spec, clock, turn: {"pass": False, "reasons": ["가짜"], "cut": turn.cut})
    store, said = _Live(), []
    assert G.run(None, store, "sha", tmp_path, said.append, code="CODE") == 0
    js = store.puts[GATES]
    assert len(others) == 19 and js["partial"] is False
    for sid in others:
        t = js["tests"][sid]
        assert {k: v for k, v in t.items() if k not in ("cut", "data_key")} == own[sid]
        assert t["cut"] == {"ok": False, "ver": CC.VERSION, "why": "연결 함수 없음"}
        line = [x for x in said if x.startswith(f"{sid} 관문: ")]
        assert len(line) == 1 and line[0].endswith("확인 실행 불가(누수 관문 연결 없음)")
        assert TR._cut_ok(store, SP.REGISTRY[sid], lambda s: None, "CODE") is False
    assert not any("연결 없음" in x for x in said if x.startswith(("TK_RULE_10 ", "TK_RULE_11 ")))


@MARKETS
def test_gate_output_has_no_names_or_returns(tmp_path, monkeypatch, few_cuts, market):
    sid = next(i for i, m in BOTH.items() if m == market)
    rc, js, said = _run_gates(tmp_path, monkeypatch, lambda conn, store, m: (bo_pack(m), []), ids=(sid,))
    text = "\n".join([*said, *(p.read_text(encoding="utf-8") for p in tmp_path.iterdir())])
    t = js["tests"][sid]
    assert rc == 0 and t["pass"] is True and t["cut"]["ok"] is True and not [w for w in BO_WORDS if w in text]
    assert any(re.search(r"확인 어림 [\d.]+분 · 무작위 맞수 200개씩 두 판 · 누수 검사 4/4 묶음 통과 · 관문 [\d.]+분", s) for s in said) and "gate_min" in t
    assert not re.search(r"%p|liq|strat|diff|bench|nav|연율|수익", text)
    assert set(t) == {"pass", "reasons", "data", "time", "books", "cut", "gate_min"} and set(t["cut"]) == {"ok", "ver", "code", "dv", "names", "parts", "started", "breaks"}
    assert all(set(p) == {"name", "ok", "code", "dv", "ver", "min", "items"} for p in t["cut"]["parts"])
    assert set(t["time"]) == {"ok", "n_random", "total_min", "limit_min", "sec"}
    assert set(t["data"]) <= {"rows_after_seal", "blank_days", "cut_windows", "cands", "k_blank_days", "calendar_gaps", "counts", "secured", "wait", "ok"}
    log = "\n".join(said)
    counts = next(x for x in said if x.startswith(f"{sid} 자료 건수: "))
    assert all(f"{k} {v}" in counts for k, v in bo_pack(market).counts.items())                 # 1단계 건수 전부
    assert (DROP in counts) is (market == "kr") and ("지수 구간 둘 이상인 기호" in counts and "편출 뒤 시세가 이어진 기호" in counts) is (market == "us")
    assert ("시세 확보율" in log) is (market == "us") and all(f"{sid} 장부 건수({w}): " in log for w in ("S", "맞수"))
    assert all(k in log for k in (DB.END_REST, DB.UP_BUY, DB.KR_TAXED))
    assert all(x in (tmp_path / "track-gates.md").read_text(encoding="utf-8") for x in ("자료 건수", "장부 건수"))


def test_failed_bundle_names_are_public_safe(tmp_path, monkeypatch, few_cuts):
    """누수가 있을 때의 로그·md·json에도 종목·수익률이 없다."""
    LEAKS["다음 날 지수 필터"](monkeypatch)
    rc, js, said = _run_gates(tmp_path, monkeypatch, lambda conn, store, m: (bo_pack(m), []), ids=("TK_RULE_10",))
    text = "\n".join([*said, *(p.read_text(encoding="utf-8") for p in tmp_path.iterdir())])
    assert rc == 0 and js["tests"]["TK_RULE_10"]["pass"] is False and js["partial"] is False and "누수 검사 실패" in text
    assert any("다름" in x for x in said) and not [w for w in BO_WORDS if w in text] and not re.search(r"%p|liq|strat|diff|bench|nav|연율|수익", text)


def test_gate_waits_when_data_cannot_be_read(tmp_path, monkeypatch):
    rc, js, said = _run_gates(tmp_path, monkeypatch, BD.load)                                  # 빈 저장소·연결: 실제 읽기 경로
    for sid in BOTH:
        t = js["tests"][sid]
        assert t["pass"] is False and t["reasons"] and all(r.startswith(f"{TR.WAIT}: ") for r in t["reasons"]) and "gate_min" in t and t["cut"]["ok"] is False
    assert rc == 0 and not [w for w in BO_WORDS if w in "\n".join(said) + json.dumps(js, ensure_ascii=False)]


def test_gate_output_has_no_names_when_stock_files_fail(tmp_path, monkeypatch):
    """종목 파일 하나는 읽기 예외, 하나는 없음(실제 읽기 경로): 로그·gates.json·md에 종목 이름 없이 이유와 건수만 남는다."""
    def tweak(st):
        st.boom.add("prices/TEST02.parquet")
        del st.frames["prices/TEST03.parquet"]
    store, puts, said = us_store(3, tweak=tweak), {}, []
    store.put_json = puts.__setitem__
    monkeypatch.setattr(SP, "REGISTRY", {k: SP.REGISTRY[k] for k in BOTH})
    assert G.run(Conn(), store, "sha", tmp_path, said.append, clock=Tick(0.01), code="CODE") == 0
    assert "prices/TEST02.parquet" in store.asked and "prices/TEST03.parquet" in store.asked      # 이름이 샐 수 있는 길을 실제로 지났다
    files = {p.name: p.read_text(encoding="utf-8") for p in tmp_path.iterdir()}
    assert set(files) == {"track-gates.md", "track-gates.json"}
    for text in ("\n".join(said), files["track-gates.md"], files["track-gates.json"], json.dumps(puts, ensure_ascii=False)):
        assert "미국 종목 시세 1건(읽기 실패 RuntimeError)" in text and "미국 종목 시세 1건(파일 없음)" in text
        assert not [w for w in BO_WORDS if w in text]


def test_calm_walk_is_deterministic():
    a, b = calm_walk(KR_LONG, 3), calm_walk(KR_LONG, 3)
    assert (a.c == b.c).all() and (a.v == b.v).all()


# ---------------------------------------------------------------- 덜 끝난 관문 이어 돌리기

ML, DL, RU, US, KR = "TK_ML_1", "TK_DL_1", "TK_RULE_1", "TK_RULE_10", "TK_RULE_11"
OTHERS = (DL, ML, RU)
AGAIN = "같은 ids=TK_GATES로 다시 돌리면 이어서 잰다"
MAN = {"ff/manifest.json": {"가짜파일": {"sha256": "a1", "vintage": "2026-01-01"}}, "longrun/manifest.json": {"가짜월값": {"sha256": "b1"}},
       "kr/px/manifest.json": {"2025-05": {"rows": 1}, "2025-06": {"rows": 1}, "2025-07": {"rows": 1}},
       **{f"kr/{w}/manifest.json": {"2025-06-13": 3, "2025-06-30": 3, "2025-07-01": 3} for w in ("etf_all", "idx", "etf")}}


class Files(BoStore):
    """manifest와 저장한 json을 돌려주는 저장소. boom에 넣은 이름은 읽기 예외, put_at번째 저장부터 세 번(다시 하기까지 모두) 실패."""

    def __init__(self):
        super().__init__()
        self.files, self.put_at, self.n = copy.deepcopy(MAN), None, 0

    def get_json(self, key, default=None):
        if key in self.boom:
            raise RuntimeError("읽기 실패(가짜)")
        return copy.deepcopy(self.files[key]) if key in self.files else copy.deepcopy(self.puts[key]) if key in self.puts else default

    def put_json(self, key, obj):
        self.n += 1
        if self.put_at is not None and self.put_at <= self.n < self.put_at + 3:
            raise OSError("저장 실패(가짜)")
        super().put_json(key, obj)


class World:
    """gates.run과 bogates.gate·one은 진짜, 재는 일(다른 줄기의 관문·자료 읽기·시간 재기·누수 검사 묶음)은 가짜 — 부른 순서를 calls에 적고 정한 분만큼 시계를 민다."""

    def __init__(self, monkeypatch, tmp_path, ids=(DL, ML, RU, US, KR)):
        self.mp, self.out, self.store, self.t, self.code = monkeypatch, tmp_path, Files(), 0.0, "CODE"
        self.calls, self.said, self.dv, self.names = [], [], {"us": "자료1", "kr": "자료1"}, {"us": ["가", "나", "다"], "kr": ["라", "마"]}
        self.mins, self.does = {}, {}                                                       # {테스트 id·묶음 이름: 걸리는 분}, {…: 부르면 할 일(예외·바꾼 결과)}
        reg = {i: SP.REGISTRY[i] for i in ids}
        monkeypatch.setattr(SP, "REGISTRY", reg)
        w = self

        def act(key, base):
            w.calls.append(key)
            w.t += 60.0 * w.mins.get(key, 1.0)
            do = w.does.get(key)
            if isinstance(do, BaseException):
                raise do
            return base if do is None else {**base, **do}
        monkeypatch.setattr(G, "_one", lambda conn, store, spec, clock: act(spec.id, {"pass": True, "reasons": []}))

        def load(conn, store, market):
            sid = next(i for i, m in BOTH.items() if m == market)
            act(sid, {})
            if w.does.get(f"대기 {market}"):
                return None, ["가짜 자료(없음)"]
            return SimpleNamespace(market=market, dv=w.dv[market], raw={"market": market}), []
        monkeypatch.setattr(BD, "load", load)
        monkeypatch.setattr(BG, "data_items", lambda pack, years: w.calls.append(f"점검 {pack.market}") or {"ok": True, "wait": []})
        monkeypatch.setattr(BG, "time_items", lambda pack, *a: act(f"시간 {pack.market}", {"ok": True, "n_random": 200, "total_min": 1.0}))
        monkeypatch.setattr(BG, "book_items", lambda pack, years: act(f"장부 {pack.market}", {"S": {}, "맞수": {}}))
        monkeypatch.setattr(BX, "Ctx", lambda pack, years: SimpleNamespace(bounds=lambda: []))
        for k in ("시간 us", "시간 kr", "장부 us", "장부 kr"):
            self.mins[k] = 0.0

        class Check:
            def __init__(self, raw, bounds, days=None, *, clock=None):
                self.market = raw["market"]

            def names(self):
                return list(w.names[self.market])

            def run(self, name):
                got = act(name, {"ok": True, "items": []})
                return {"name": name, "counts": {}, "min": w.mins.get(name, 1.0), **got}
        monkeypatch.setattr(CC, "Check", Check)

    def clock(self):
        return self.t

    def go(self, stop=None):
        """관문 한 번. stop = 나야 할 예외."""
        self.calls.clear()
        self.said.clear()
        run = lambda: G.run(None, self.store, "sha", self.out, self.said.append, clock=self.clock, code=self.code)  # noqa: E731
        if stop is None:
            return run()
        with pytest.raises(stop):
            run()

    def ran(self):
        """부른 것 가운데 테스트와 묶음만(점검·시간·장부 빼고)."""
        return [c for c in self.calls if " " not in c]

    @property
    def js(self):
        return self.store.puts[GATES]

    def test(self, sid):
        return self.js["tests"][sid]


@pytest.fixture
def w(monkeypatch, tmp_path):
    return World(monkeypatch, tmp_path)


FULL = [DL, ML, RU, US, "가", "나", "다", KR, "라", "마"]


def test_all_done_in_one_run(w):
    assert w.go() == 0 and w.ran() == FULL and w.js["partial"] is False
    assert all(t["pass"] is True and t["reasons"] == [] for t in w.js["tests"].values())
    assert w.test(US)["cut"]["ok"] is w.test(KR)["cut"]["ok"] is True and w.js["cut_ver"] == CC.VERSION and w.js["sha"] == "CODE"
    assert TR._cut_ok(w.store, SP.REGISTRY[US], lambda s: None, "CODE") is True


def test_out_of_time_saves_partial_and_resumes(w):
    """묶음마다 60분: 첫 실행은 셋째 묶음을 시작하지 못하고, 두 번째 실행이 남은 묶음만 돌려 통과한다."""
    w.mins.update({"가": 60.0, "나": 60.0, "다": 60.0})
    assert w.go() == 0 and w.ran() == [DL, ML, RU, US, "가", "나", KR, "라", "마"]
    t = w.test(US)
    assert w.js["partial"] is True and t["pass"] is False and t["reasons"] == [f"누수 검사 덜 끝남(2/3 묶음) — {AGAIN}"] and t["cut"]["ok"] is False
    assert [(p["name"], p["ok"], p["code"], p["dv"], p["ver"], p["min"], p["items"]) for p in t["cut"]["parts"]] == [(n, True, "CODE", "자료1", CC.VERSION, 60.0, []) for n in ("가", "나")]
    assert TR._cut_ok(w.store, SP.REGISTRY[US], lambda s: None, "CODE") is False and "덜 끝남" in (w.out / "track-gates.md").read_text(encoding="utf-8")
    assert w.go() == 0 and w.ran() == [US, "다", KR]                                            # 다른 테스트·끝난 묶음은 다시 부르지 않는다(한국은 자료 점검만)
    assert [c for c in w.calls if " " in c] == ["점검 us", "점검 kr"]                             # 자료 점검은 다시, 시간·장부 건수는 앞 값
    assert w.js["partial"] is False and all(x["pass"] is True for x in w.js["tests"].values()) and w.test(US)["cut"]["ok"] is True
    assert [p["name"] for p in w.test(US)["cut"]["parts"]] == ["가", "나", "다"]


def test_started_is_saved_before_the_bundle(w):
    seen = []
    act = CC.Check.run

    def run(self, name):
        c = w.js["tests"][US if self.market == "us" else KR]["cut"]
        seen.append((c["started"], name, [p["name"] for p in c["parts"]]))
        return act(self, name)
    w.mp.setattr(CC.Check, "run", run)
    assert w.go() == 0
    assert seen == [("가", "가", []), ("나", "나", ["가"]), ("다", "다", ["가", "나"]), ("라", "라", []), ("마", "마", ["라"])]
    saves = [js["tests"][US]["cut"] for _, js in w.store.log]
    assert any(c["started"] is None and [p["name"] for p in c["parts"]] == ["가"] for c in saves)      # 묶음이 끝날 때마다도 저장한다
    assert all(js["partial"] is True for _, js in w.store.log[:-1]) and w.store.log[-1][1]["partial"] is False


@pytest.mark.parametrize("what", ["코드 지문", "VERSION"])
def test_code_or_version_change_restarts_everything(w, what):
    w.mins.update({"가": 60.0, "나": 60.0, "다": 60.0})
    w.go()
    if what == "VERSION":
        w.mp.setattr(CC, "VERSION", CC.VERSION + 1)
    else:
        w.code = "CODE2"
    assert w.go() == 0 and w.ran() == [DL, ML, RU, US, "가", "나", KR, "라", "마"] and w.js["partial"] is True


def test_dv_change_restarts_only_that_test(w):
    w.mins.update({"가": 60.0, "나": 60.0})
    w.names["us"].append("바")
    w.mins["다"] = 60.0
    w.go()
    assert w.ran()[-1] == "마" and w.js["partial"] is True
    w.dv["us"] = "자료2"
    assert w.go() == 0 and w.ran() == [US, "가", "나", KR]                                       # 미국 묶음만 처음부터, 한국·다른 테스트는 이어 씀
    assert [c for c in w.calls if " " in c] == ["점검 us", "시간 us", "장부 us", "점검 kr"]
    assert {p["dv"] for p in w.test(US)["cut"]["parts"]} == {"자료2"} == {w.test(US)["cut"]["dv"]}


def half(w):
    """다른 테스트 셋은 끝나고 추세선 돌파는 덜 끝난 상태를 만든다."""
    w.mins.update({"가": 60.0, "나": 60.0, "다": 60.0})
    w.go()
    assert w.js["partial"] is True and {w.test(i)["data_key"] for i in OTHERS} == {G.data_key(w.store)}


@pytest.mark.parametrize("root,item,again", [
    ("ff", ("가짜파일", {"sha256": "a2", "vintage": "2026-01-01"}), True), ("longrun", ("가짜월값", {"sha256": "b2"}), True), ("ff", ("새파일", {"sha256": "c1"}), True),
    ("kr/px", ("2025-06", {"rows": 2}), True), ("kr/px", ("2025-05", {"rows": 2}), True), ("kr/etf_all", ("2025-06-30", 4), True), ("kr/idx", ("2025-06-13", 4), True), ("kr/etf", ("2025-06-15", 0), True),
    ("ff", ("가짜파일", {"sha256": "a1", "vintage": "2026-02-02"}), False), ("kr/px", ("2025-07", {"rows": 9}), False), ("kr/etf_all", ("2025-07-01", 9), False), ("kr/idx", ("2025-07-01", 9), False),
    ("kr/etf", ("2025-07-01", 9), False), ("kr/etf", ("2026-01-02", 9), False)])
def test_data_change_remeasures_finished_tests(w, root, item, again):
    half(w)
    w.store.files[f"{root}/manifest.json"][item[0]] = item[1]
    assert w.go() == 0 and w.ran() == ([DL, ML, RU, US, "다", KR] if again else [US, "다", KR])
    assert w.js["partial"] is False and {w.test(i)["data_key"] for i in OTHERS} == {G.data_key(w.store)}


def test_data_key_reads_only_what_counts():
    """파일이 없으면 '없음'으로 적은 지문(있는 것·빈 것과 다르다), 예외·모양 틀림·해시 없음은 None."""
    s = Files()
    base = G.data_key(s)
    keys = {base}
    for k in MAN:
        s = Files()
        del s.files[k]
        keys.add(G.data_key(s))
        s.files[k] = {}
        keys.add(G.data_key(s))
    assert None not in keys and len(keys) == 1 + 2 * len(MAN) and G.data_key(Files()) == base
    for k in MAN:
        for bad in (None, [], "x"):
            s = Files()
            s.files[k] = bad
            assert G.data_key(s) is None, (k, bad)
        s = Files()
        s.boom.add(k)
        assert G.data_key(s) is None
    for bad in ({"가짜파일": {}}, {"가짜파일": {"sha256": None}}, {"가짜파일": "a1"}):
        s = Files()
        s.files["ff/manifest.json"] = bad
        assert G.data_key(s) is None, bad


@pytest.mark.parametrize("case", ["첫 실행만", "두 번째만", "둘 다", "지문 칸 없음"])
def test_unreadable_data_key_is_never_reused(w, case):
    bad = "kr/idx/manifest.json"
    if case in ("첫 실행만", "둘 다"):
        w.store.boom.add(bad)
    w.mins.update({"가": 60.0, "나": 60.0, "다": 60.0})
    w.go()
    assert w.js["partial"] is True and {w.test(i)["data_key"] for i in OTHERS} == {None if w.store.boom else G.data_key(w.store)}
    if case == "첫 실행만":
        w.store.boom.clear()
    if case == "두 번째만":
        w.store.boom.add(bad)
    if case == "지문 칸 없음":
        for i in OTHERS:
            del w.js["tests"][i]["data_key"]
    assert w.go() == 0 and w.ran() == [DL, ML, RU, US, "다", KR]


def test_killed_second_run_keeps_old_key(w):
    """자료가 바뀐 두 번째 실행이 하나만 다시 재고 끊김 → 세 번째 실행은 그 하나만 이어 쓰고 나머지는 다시 잰다."""
    half(w)
    w.store.files["ff/manifest.json"]["가짜파일"]["sha256"] = "a2"
    w.does[ML] = KeyboardInterrupt()
    w.go(KeyboardInterrupt)
    assert w.ran() == [DL, ML] and w.js["partial"] is True and w.test(DL)["data_key"] == G.data_key(w.store)
    assert all(w.test(i).get("data_key") != G.data_key(w.store) and w.test(i)["pass"] is False for i in (ML, RU))      # 옛 자료로 잰 통과를 지금 자료의 통과로 남기지 않는다
    w.does.clear()
    assert w.go() == 0 and w.ran() == [ML, RU, US, "다", KR] and w.js["partial"] is False


def test_error_and_wait_are_retried_last(w):
    """첫 실행의 오류·자료 대기(추세선 돌파 포함)는 이어 돌릴 때 나머지 뒤에 다시 재고, 통과하면 통과로 바뀐다."""
    w.does.update({DL: ValueError("가짜"), ML: {"pass": False, "reasons": ["자료 대기: 없는 자료 1개"]}, "대기 kr": True})
    w.mins[RU] = 150.0
    assert w.go() == 3 and w.ran() == [DL, ML, RU]
    assert w.test(DL)["reasons"] == ["관문 오류(ValueError)"] and w.test(US)["reasons"] == w.test(KR)["reasons"] == [f"관문 덜 끝남 — {AGAIN}"]
    w.mins[US] = 150.0
    assert w.go() == 0 and w.ran() == [US] and w.js["partial"] is True and w.test(DL)["reasons"] == ["관문 오류(ValueError)"]      # 나머지가 먼저, 오류 난 것은 그대로 남음
    w.mins[US] = 1.0
    assert w.go() == 3 and w.ran() == [US, "가", "나", "다", KR, DL, ML]                           # 이번에 다시 재어도 오류라 3, 끝난 것으로 친다
    assert w.test(KR)["reasons"] == ["자료 대기: 가짜 자료(없음)"] and w.js["partial"] is False


def test_retry_that_passes_turns_into_pass(w):
    w.does.update({DL: ValueError("가짜"), ML: {"pass": False, "reasons": ["자료 대기: 없는 자료 1개"]}, "대기 us": True})
    w.names["kr"] = ["라", "마", "바"]
    w.mins["라"] = 149.0
    assert w.go() == 3 and w.ran() == [DL, ML, RU, US, KR, "라"] and w.js["partial"] is True
    assert w.test(US)["reasons"] == ["자료 대기: 가짜 자료(없음)"] and w.test(US)["cut"]["ok"] is False
    w.does.clear()
    assert w.go() == 0 and w.ran() == [KR, "마", "바", DL, ML, US, "가", "나", "다"]                 # 덜 끝난 것 → 오류·자료 대기
    assert w.js["partial"] is False and all(t["pass"] is True for t in w.js["tests"].values())


def test_retry_still_error_is_final(w):
    half(w)
    w.does[DL] = ValueError("가짜")
    w.js["tests"][DL].update({"pass": False, "reasons": ["관문 오류(KeyError)"]})
    assert w.go() == 3 and w.ran() == [US, "다", KR, DL]
    assert w.js["partial"] is False and w.test(DL)["reasons"] == ["관문 오류(ValueError)"]


def test_late_retry_keeps_the_old_result(w):
    """오류·자료 대기를 다시 재기 전에 150분이 지나면 앞 결과를 그대로 두고 partial true, 종료 코드 0(이번에 잰 것에는 오류가 없음)."""
    w.does[DL] = ValueError("가짜")
    w.names["us"] = ["가", "나", "다", "바"]
    w.mins.update({"가": 70.0, "나": 70.0, "다": 70.0, "바": 85.0})
    assert w.go() == 3 and w.ran() == [DL, ML, RU, US, "가", "나", KR, "라", "마"]
    assert w.go() == 0 and w.ran() == [US, "다", "바"]
    assert w.js["partial"] is True and w.test(DL)["reasons"] == ["관문 오류(ValueError)"] and w.test(US)["pass"] is True
    assert w.test(KR)["pass"] is True and any(s.startswith(f"{DL} 관문: 이번에 다시 재지 못해 앞 결과를 둠") for s in w.said)
    w.does.clear()
    assert w.go() == 0 and w.ran() == [US, KR, DL] and w.js["partial"] is False and w.test(DL)["pass"] is True


def test_no_new_test_after_150_minutes(w):
    w.mins.update({DL: 100.0, ML: 50.0})
    assert w.go() == 0 and w.ran() == [DL, ML] and w.js["partial"] is True                       # 정확히 150분이면 시작하지 않는다
    assert w.test(DL)["pass"] is w.test(ML)["pass"] is True
    for i in (RU, US, KR):
        assert (w.test(i)["pass"], w.test(i)["reasons"], w.test(i)["cut"]["ok"]) == (False, [f"관문 덜 끝남 — {AGAIN}"], False)
    assert TR._gate_ok(w.store, SP.REGISTRY[RU], lambda s: None, "CODE") is False
    assert w.go() == 0 and w.ran() == FULL[2:] and w.js["partial"] is False


def test_error_code_survives_running_out_of_time(w):
    w.does[DL] = ValueError("가짜")
    w.mins[DL] = 151.0
    assert w.go() == 3 and w.ran() == [DL] and w.js["partial"] is True


def test_one_test_is_measured_even_when_late(w):
    """아직 아무 테스트도 재지 않았으면 이미 150분이 지났어도 하나는 잰다(끝없이 되풀이하지 않게)."""
    real = Files.get_json

    def slow(self, key, default=None):
        w.t += 2000.0 if key != GATES else 0.0
        return real(self, key, default)
    w.mp.setattr(Files, "get_json", slow)
    assert w.go() == 0 and w.ran() == [DL] and w.go() == 0 and w.ran() == [ML]


def test_start_limits(w):
    """새 묶음: 150분부터는 시작하지 않고, 남은 시간(170 − 지난 분)이 가장 긴 앞 묶음과 정확히 같으면 시작한다. 앞 묶음이 없으면 150분만 본다."""
    def full(spent, *parts):
        t = BG.Turn(lambda: spent * 60.0, 0.0, "CODE")
        t.cut["parts"] = [{"min": m} for m in parts]
        return t.full()
    assert [full(149.99), full(150.0), full(151.0)] == [False, True, True]
    assert [full(100.0, 70.0), full(100.1, 70.0), full(100.0, 5.0, 70.1, 5.0), full(149.0, 1.0)] == [False, True, True, False]


def test_interrupted_bundle_runs_first_and_twice_is_infeasible(w):
    """한국의 둘째 묶음 도중 끊김 → 다음 실행은 그 테스트의 그 묶음부터 → 또 끊기면 실행 불가."""
    w.names["kr"] = ["라", "마", "바"]
    w.does["마"] = KeyboardInterrupt()
    w.does[ML] = {"pass": False, "reasons": ["자료 대기: 없는 자료 1개"]}
    w.go(KeyboardInterrupt)
    assert w.ran() == [DL, ML, RU, US, "가", "나", "다", KR, "라", "마"] and w.js["partial"] is True and w.test(KR)["cut"]["started"] == "마"
    w.go(KeyboardInterrupt)
    assert w.ran() == [KR, "마"] and w.test(KR)["cut"]["breaks"] == {"마": 1} and w.test(KR)["cut"]["started"] == "마" and w.test(US)["pass"] is True
    assert [p["name"] for p in w.test(KR)["cut"]["parts"]] == ["라"]
    assert w.go() == 0 and w.ran() == [KR, US, ML] and w.js["partial"] is False                  # 더 돌리지 않는다
    t = w.test(KR)
    assert t["pass"] is False and t["reasons"] == ["실행 불가: 누수 검사의 같은 묶음이 2번 끊김(마)"] and t["cut"]["breaks"] == {"마": 2} and t["cut"]["ok"] is False


def test_interrupted_once_then_passes(w):
    w.does["나"] = KeyboardInterrupt()
    w.go(KeyboardInterrupt)
    w.does.clear()
    assert w.go() == 0 and w.ran() == [US, "나", "다", KR, "라", "마"]                             # 끊긴 묶음부터, 끝난 것은 다시 부르지 않는다
    assert w.test(US)["pass"] is True and w.test(US)["cut"]["breaks"] == {"나": 1} and w.js["partial"] is False


def test_interrupted_test_goes_before_unfinished_ones(w):
    """미국은 시간이 모자라 덜 끝났고 한국은 묶음 도중에 끊김 → 다음 실행은 한국의 끊긴 묶음이 가장 먼저."""
    w.mins.update({"가": 60.0, "나": 60.0, "다": 60.0})
    w.does["마"] = KeyboardInterrupt()
    w.go(KeyboardInterrupt)
    assert w.test(US)["pass"] is False and w.test(KR)["cut"]["started"] == "마"
    w.does.clear()
    assert w.go() == 0 and w.ran() == [KR, "마", US, "다"] and w.js["partial"] is False


def test_different_bundles_interrupted_once_each(w):
    """서로 다른 묶음이 한 번씩 끊긴 것은 실행 불가가 아니다."""
    for n in ("가", "나"):
        w.does = {n: KeyboardInterrupt()}
        w.go(KeyboardInterrupt)
    w.does = {}
    assert w.go() == 0 and w.test(US)["pass"] is True and w.test(US)["cut"]["breaks"] == {"가": 1, "나": 1}


@pytest.mark.parametrize("what", ["dv", "코드 지문"])
def test_break_count_resets_when_restarted(w, what):
    w.does["나"] = KeyboardInterrupt()
    w.go(KeyboardInterrupt)
    if what == "dv":
        w.dv["us"] = "자료2"
    else:
        w.code = "CODE2"
    w.go(KeyboardInterrupt)
    assert "가" in w.ran() and w.test(US)["cut"]["breaks"] == {} and w.test(US)["cut"]["started"] == "나"
    w.does.clear()
    assert w.go() == 0 and w.test(US)["pass"] is True and w.test(US)["cut"]["breaks"] == {"나": 1}


def test_break_before_the_data_is_read_is_counted_once(w):
    """끊긴 다음 실행이 자료를 읽다가 또 죽어도(묶음은 시작도 안 함) 한 번만 센다."""
    w.does["가"] = KeyboardInterrupt()
    w.go(KeyboardInterrupt)
    w.does = {US: KeyboardInterrupt()}
    w.go(KeyboardInterrupt)
    w.does = {}
    assert w.ran() == [US] and w.go() == 0 and w.test(US)["cut"]["breaks"] == {"가": 1} and w.test(US)["pass"] is True


@pytest.mark.parametrize("kind", ["자료 대기", "관문 오류"])
def test_bundles_survive_a_wait(w, kind):
    """묶음이 있던 테스트가 자료 대기·오류로 끝나도 끝난 묶음은 남고, 자료가 돌아오면 이어 쓴다."""
    half(w)
    w.does.update({"대기 us": True} if kind == "자료 대기" else {US: ZeroDivisionError("가짜")})
    w.does[KR] = KeyboardInterrupt()
    w.go(KeyboardInterrupt)
    t = w.test(US)
    assert t["reasons"][0].startswith(kind) and [p["name"] for p in t["cut"]["parts"]] == ["가", "나"] and t["cut"]["ok"] is False
    w.does.clear()
    assert w.go() == 0 and w.ran() == [KR, US, "다"] and w.test(US)["pass"] is True


def test_finished_breakout_only_rechecks_data(w):
    """이미 통과한 추세선 돌파: 이어 돌릴 때 자료 점검은 다시 하고, 자료 대기면 통과를 거둔다. 시간이 없으면 앞 결과를 두고 partial true."""
    half(w)
    assert w.test(KR)["pass"] is True
    w.does["대기 kr"] = True
    assert w.go() == 0 and w.ran() == [US, "다", KR]
    assert (w.test(KR)["pass"], w.test(KR)["reasons"], w.test(KR)["cut"]["ok"]) == (False, ["자료 대기: 가짜 자료(없음)"], False) and w.js["partial"] is False


def test_finished_breakout_waits_when_late(w):
    half(w)
    w.mins["다"] = 151.0
    w.mins["가"] = w.mins["나"] = 60.0
    assert w.go() == 0 and w.ran() == [US, "다"] and w.js["partial"] is True and w.test(KR)["pass"] is True


def test_bundle_over_150_minutes_is_infeasible(w):
    for mins, ok in ((150.0, True), (150.1, False)):
        w.store = Files()
        w.names["us"] = ["가"]
        w.mins["가"] = mins
        assert w.go() == 0
        t = w.test(US)
        assert t["pass"] is ok and t["reasons"] == ([] if ok else ["실행 불가: 누수 검사 묶음 하나가 150분 초과"])
    assert w.js["partial"] is True and w.go() == 0 and w.ran() == [KR, "라", "마", US]             # 확정된 실패라 묶음을 다시 돌리지 않는다
    assert w.test(US)["pass"] is False and w.js["partial"] is False


def test_leak_is_final(w):
    """누수가 나오면 이번 실행의 남은 시간에는 나머지도 보지만, 다음 실행은 새 묶음을 돌리지 않고 실패로 둔다."""
    w.does["가"] = {"ok": False, "items": ["값 바뀜: 신호"]}
    w.mins.update({"가": 60.0, "나": 60.0, "다": 60.0})
    w.mins["라"] = 40.0
    assert w.go() == 0 and w.ran() == [DL, ML, RU, US, "가", "나", KR, "라"]
    t = w.test(US)
    assert t["pass"] is False and t["cut"]["ok"] is False and t["reasons"] == ["누수 검사 실패(묶음 1개: 가)"] and any("다름 1개 — 값 바뀜: 신호" in s for s in w.said)
    w.does.clear()
    assert w.go() == 0 and w.ran() == [KR, "마", US] and w.test(US)["reasons"] == t["reasons"] and w.js["partial"] is False


def cut_of(names=("가", "나"), **kw):
    c = {**BG.fresh_cut("CODE", "자료1"), "names": list(names)}
    c["parts"] = [{"name": n, "ok": True, "code": "CODE", "dv": "자료1", "ver": CC.VERSION, "min": 1.0, "items": []} for n in names]
    return {**c, **kw}


def _part(**kw):
    c = cut_of()
    c["parts"][1].update(kw)
    return c


NOT_WHOLE = {
    "하나 없음": {**cut_of(), "parts": cut_of()["parts"][:1]}, "하나 실패": _part(ok=False), "ok가 1": _part(ok=1), "ok 글자": _part(ok="true"), "코드 지문 섞임": _part(code="OLD"),
    "자료 버전 섞임": _part(dv="자료2"), "VERSION 섞임": _part(ver=CC.VERSION + 1), "이름 겹침": _part(name="가"), "목록 밖 이름": _part(name="다"), "이름 목록 모름": cut_of(names=("가", "나")) | {"names": None},
    "이름 0개": cut_of(names=()), "분 모름": _part(min=None), "분 NaN": _part(min=float("nan")), "분 무한": _part(min=float("inf")), "분 음수": _part(min=-1.0), "분 True": _part(min=True), "끊긴 횟수 모양 틀림": cut_of(breaks=[]), "parts가 사전": cut_of(parts={}), "parts가 글자": cut_of(parts="가나"),
}


@pytest.mark.parametrize("case", list(NOT_WHOLE))
def test_cut_ok_needs_every_bundle(w, case):
    """저장된 묶음이 하나라도 모자라거나 섞였으면 통과로 치지 않는다 — 이어 돌려도 모자란 것은 다시 돌고, 섞인 것은 그 테스트를 처음부터 돈다."""
    assert BG.whole(cut_of()) is True and BG.whole(NOT_WHOLE[case]) is False
    half(w)
    w.names["us"] = ["가", "나"]
    w.js["tests"][US].update({"pass": True, "reasons": [], "cut": {**copy.deepcopy(NOT_WHOLE[case]), "ok": True}})
    w.does["나"] = KeyboardInterrupt()
    if case == "이름 목록 모름":                                                                 # 목록만 다시 만들면 두 묶음이 다 있다
        assert w.go() == 0 and w.ran() == [US, KR] and w.test(US)["cut"]["ok"] is True and w.test(US)["cut"]["names"] == ["가", "나"]
        return
    if case == "하나 실패":
        assert w.go() == 0 and w.test(US)["reasons"] == ["누수 검사 실패(묶음 1개: 나)"] and w.test(US)["cut"]["ok"] is False
        return
    w.go(KeyboardInterrupt)
    assert w.ran()[-1] == "나" and w.test(US)["pass"] is False and w.test(US)["cut"]["ok"] is False


def test_finished_run_starts_over(w):
    w.go()
    assert w.js["partial"] is False and w.go() == 0 and w.ran() == FULL


@pytest.mark.parametrize("bad", ["읽기 예외", None, [], "x", {"partial": True}, "partial 1", "tests 목록", "tests 값 글자", "cut_ver 없음"])
def test_bad_saved_file_starts_over(w, bad):
    half(w)
    js = w.store.puts[GATES]
    if bad == "읽기 예외":
        w.store.boom.add(GATES)
    elif bad == "partial 1":
        js["partial"] = 1
    elif bad == "tests 목록":
        js["tests"] = list(js["tests"].values())
    elif bad == "tests 값 글자":
        js["tests"] = dict.fromkeys(js["tests"], "통과")
    elif bad == "cut_ver 없음":
        del js["cut_ver"]
    else:
        w.store.puts[GATES] = bad
    assert w.go() == 0 and w.ran() == [DL, ML, RU, US, "가", "나", KR, "라", "마"]


def test_blank_code_is_never_resumed(w):
    w.code = ""
    w.go()
    w.store.puts[GATES]["partial"] = True
    assert w.go() == 0 and w.ran() == FULL and w.test(US)["pass"] is False                      # 빈 지문은 이어 쓰지도 통과시키지도 않는다


@pytest.mark.parametrize("at", [1, 5, 8])
def test_save_failure_is_not_success(w, at):
    """첫 테스트 뒤·묶음 앞·묶음 뒤의 저장 실패: 관문 오류로 삼키고 넘어가지 않고 멈춘다."""
    w.store.put_at = at
    w.go(TR.SaveError)
    assert len(w.store.log) == at - 1 and not any("관문 오류" in s for s in w.said) and any("저장 실패" in s for s in w.said)
    assert not (w.out / "track-gates.json").exists()
    w.store.put_at = None
    assert w.go() == 0 and w.js["partial"] is False and all(t["pass"] is True for t in w.js["tests"].values())
