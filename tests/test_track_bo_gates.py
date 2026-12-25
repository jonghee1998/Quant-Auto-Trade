"""추세선 돌파(Fable 설계 #808) 관문: 흔들기·자료 항목·시간·gates.run 연결. 합성 시세·가짜 종목·가짜 저장소만 — 인터넷·DB 없음."""
import dataclasses
import gc
import json
import re
import weakref

import numpy as np
import pandas as pd
import pytest
from bohelp import BO_WORDS, BO_YEARS, KR_LONG, Bars, BoStore, Conn, D, bo_pack, bo_raw, calm_walk, post_bars, us_store
from mixhelp import FakeConn

from quant.lab.track import bodata as BD
from quant.lab.track import bogates as BG
from quant.lab.track import borun as BX
from quant.lab.track import breakout as BK
from quant.lab.track import daybook as DB
from quant.lab.track import feats as FE
from quant.lab.track import gates as G
from quant.lab.track import rules as R
from quant.lab.track import run as TR
from quant.lab.track import spec as SP
from quant.lab.track import tests_bo as TB

MARKETS = pytest.mark.parametrize("market", ["us", "kr"])
BOTH = {"TK_RULE_10": "us", "TK_RULE_11": "kr"}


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


def shake(pack):
    return BG.shake(pack, BX.Ctx(pack, BO_YEARS[pack.market]))


def gate(pack, clock=None, **kw):
    return BG.gate(pack, BO_YEARS[pack.market], clock=clock or Tick(0.001), **kw)


# ---------------------------------------------------------------- 흔들기

@MARKETS
def test_clean_data_passes(market):
    t = gate(bo_pack(market))
    s = t["shake"]
    assert t["pass"] is True and t["reasons"] == [] and s["ok"] and s["leaks"] == 0 and s["sensitive"] is True and s["dates"] == 3
    assert s["stock_fills"]["P"] > s["stock_fills"]["S"] > 0 and t["data"]["rows_after_seal"] == 0


def test_perturbed_raw_keeps_rows_until_t():
    """t까지의 줄은 그대로, t 뒤 줄은 모든 자료 항목에서 달라진다(한국의 미국 줄은 날짜 t부터)."""
    t = D("2004-06-15")
    raw = bo_raw("us")
    alt = BG.perturb_after(raw, t, True)
    for a, b in ((raw["common"][k], alt["common"][k]) for k in ("spx", "fx", "spx_open")):
        assert a[a.index <= t].equals(b[b.index <= t]) and (a[a.index > t] != b[b.index > t]).all()
    y, z, two = raw["common"]["shiller"], alt["common"]["shiller"], D("2004-04-01")          # 6월까지는 3월 값을 쓴다 → 두 달 전 달(4월)부터 바뀐다
    assert y[y.index < two].equals(z[z.index < two]) and (y[y.index >= two] != z[z.index >= two]).all() and z.index.max() > two
    f, g = raw["px"]["TEST01"], alt["px"]["TEST01"]
    assert f[f.index <= t].equals(g[g.index <= t]) and (f[f.index > t] != g[g.index > t]).all().all()
    inside = lambda sp, d: {s.ticker for s in sp if s.start <= d and (s.end is None or d < s.end)}  # noqa: E731
    assert all(inside(raw["spells"], d) == inside(alt["spells"], d) for d in ("2003-01-02", "2004-06-01", "2004-06-15"))
    assert inside(raw["spells"], "2004-06-16") and not inside(alt["spells"], "2004-06-16")
    early = BG.perturb_after(raw, D("2004-05-03"), True)["spells"]
    assert inside(early, "2004-05-04") == {"TEST12"}                                          # 나중 편입(6월) 종목이 다음 날 들어온다
    raw = bo_raw("kr")
    alt = BG.perturb_after(raw, D("2012-06-15"), True)
    t = D("2012-06-15")
    for k in ("spx", "fx", "spx_open"):
        a, b = raw["common"][k], alt["common"][k]
        assert a[a.index < t].equals(b[b.index < t]) and (a[a.index >= t] != b[b.index >= t]).all()
    old, two = BD.stock_of(raw), D("2012-04-01")
    y, z = raw["common"]["shiller"], alt["common"]["shiller"]
    assert y[y.index < two].equals(z[z.index < two]) and (y[y.index >= two] != z[z.index >= two]).all()
    p, q = old["panel"], alt["stock"]["panel"]
    for k in ("open", "high", "low", "close", "adj", "ret", "value", "mcap"):
        a, b = getattr(p, k), getattr(q, k)
        assert a[a.index <= t].equals(b[b.index <= t]) and (a[a.index > t] != b[b.index > t]).to_numpy().mean() > 0.9, k
    for k in ("listed", "traded"):
        a, b = getattr(p, k), getattr(q, k)
        assert a[a.index <= t].equals(b[b.index <= t]) and not a.equals(b), k
    n0, n1 = old["name"], alt["stock"]["name"]
    assert n0[n0.index <= t].equals(n1[n1.index <= t]) and (n1[n1.index > t] == "변경").all().all()
    assert (raw["k"][raw["k"].index > t] != alt["k"][alt["k"].index > t]).all() and raw["k"].loc[:t].equals(alt["k"].loc[:t])


def test_far_apart_spells_do_not_leak():
    """구간 사이가 1년 넘게 떨어진 기호도 이제 구간마다 후보다. 바꾼 자료에서도 t까지의 후보가 같아 거짓 누수가 안 난다."""
    from quant.dl import members as M
    raw = bo_raw("us")
    raw["spells"] = [*raw["spells"][1:], M.Spell("TEST01", "1996-01-02", "2003-06-02"), M.Spell("TEST01", "2005-06-01", None)]
    pack = BD.build(raw)
    j = pack.codes.index("TEST01")
    assert pack.counts["지수 구간 둘 이상인 기호"] == 1 and [bool(pack.cand[pack.pos(d), j]) for d in ("2003-05-01", "2004-05-03", "2006-05-01")] == [True, False, True]
    for t in (D("2003-03-10"), D("2004-03-10"), D("2006-03-10")):
        assert BD.reused(BG.perturb_after(raw, t, True)["spells"]) == {"TEST01"}
    assert shake(pack)["leaks"] == 0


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

    def build(raw):
        p = real(raw)
        return dataclasses.replace(p, cand=np.roll(p.cand, -1, axis=0))
    m.setattr(BD, "build", build)


def _later_top(m):
    real = FE.stock_candidates
    m.setattr(FE, "stock_candidates", lambda stock, d, n=200: real(stock, pd.Timestamp(d) + pd.Timedelta(days=60), 6))


def _gate_ahead(m):
    real = BK.index_gate
    m.setattr(BK, "index_gate", lambda level: real(level).shift(-1, fill_value=False))


LEAKS = {"고점을 확정 전에 씀": lambda m: m.setattr(BK, "confirm_day", lambda i, n: i), "t 뒤 구성종목(미국)": _roll_members, "t 뒤 시총(한국)": _later_top,
         "다음 날 지수 필터": _gate_ahead, "다음 날 SPY로 금액": _next_us("spy", "next"), "다음 날 환율로 금액": _next_us("fx", "next")}


@pytest.mark.parametrize("market,name", [(m, k) for k in LEAKS for m in ("us", "kr") if (m, k) not in (("kr", "t 뒤 구성종목(미국)"), ("us", "t 뒤 시총(한국)"))])
def test_leaks_are_caught(monkeypatch, market, name):
    LEAKS[name](monkeypatch)
    pack = bo_pack(market)
    s = shake(pack)
    assert s["leaks"] > 0 and s["ok"] is False
    t = gate(pack)
    assert t["pass"] is False and any("흔들기" in r for r in t["reasons"])


@pytest.mark.parametrize("name", ["spy", "fx"])
def test_korea_tonight_us_value_is_caught(monkeypatch, name):
    _next_us(name, "tonight")(monkeypatch)
    s = shake(bo_pack("kr"))
    assert s["leaks"] > 0 and s["ok"] is False


SELL_S = 800                                                                                  # 여덟 종목의 신호일 — 26일 뒤 종가가 상승 추세선을 깬다


def _sell_near_signal(idx, seed, drift):
    """추세선 이탈(신호 26일 뒤) 바로 앞날에 다른 종목의 신호가 나는 자료 — 매도 예약을 신호일 t에서 비교할 수 있다."""
    if seed <= 8:
        return post_bars(idx, SELL_S)
    return Bars(idx).plant(SELL_S + (25 if seed <= 10 else 100)) if seed <= 11 else Bars(idx)


@MARKETS
def test_sell_decision_looking_ahead_is_caught(monkeypatch, market):
    """추세선 매도 판단이 다음 날 종가를 보게 바꾼 코드: 매도 주문은 t 뒤에야 체결되므로 예약 자체를 비교해야 잡힌다."""
    pack = bo_pack(market, make=_sell_near_signal, spy_ret=0.0004)
    clean = shake(pack)
    assert clean["ok"] is True and clean["leaks"] == 0

    def ahead(self, t):
        for x in self.pos:
            if x.armed >= 0 and x.exit is None and BK.line_broken(self.p.c[t + 1, x.j], self.t.up[t, x.j]):
                x.exit = "추세선"
    monkeypatch.setattr(DB._Run, "_trend", ahead)
    s = shake(pack)
    assert s["leaks"] > 0 and s["ok"] is False


@MARKETS
def test_open_orders_are_recorded_until_t(market):
    """t 종가에 걸려 있는 매도 주문(전량 매도 예약·내일의 손절선·목표)을 날마다 적는다."""
    pack = bo_pack(market, make=_sell_near_signal, spy_ret=0.0004)
    ctx = BX.Ctx(pack, BO_YEARS[market])
    t = pack.cal[SELL_S + 26]
    got = BG.book_until(pack, ctx.base(), "S", *ctx.bounds()[0], t)["open"]
    assert max(r[0] for r in got) == t and min(r[0] for r in got) == pack.cal[SELL_S + 1]
    of = lambda i: [r for r in got if r[0] == pack.cal[SELL_S + i] and r[1] == pack.cols[0]][0]  # noqa: E731
    buy = float(pack.o[SELL_S + 1, 0])
    assert of(26)[2] == "추세선" and of(25)[2] == ""
    assert of(1)[3] == pytest.approx(float(pack.l[SELL_S, 0])) and of(1)[4] > buy                # 목표에 닿기 전: 신호일 저가와 2R
    assert of(25)[3] == pytest.approx(buy) and np.isnan(of(25)[4])                               # 닿은 뒤(절반 매도 없는 판은 체결이 없음): 매수가 손절선, 목표 없음


def test_same_when_pulled_fails(monkeypatch):
    monkeypatch.setattr(BG, "pull_one_day", lambda raw: raw)
    s = shake(bo_pack("us"))
    assert s["leaks"] == 0 and s["sensitive"] is False and s["ok"] is False


@MARKETS
def test_no_signal_day_fails(market):
    pack = bo_pack(market, make=lambda idx, seed, drift: Bars(idx))
    s = shake(pack)
    assert (s["ok"], s["dates"], s["rebuilds"], s["why"]) == (False, 0, 0, "검사할 날 없음") and gate(pack)["pass"] is False


def _gapped(idx, seed, drift):
    """신호는 나지만 다음 날 시가가 늘 +5%라 아무것도 사지 않는다."""
    b = Bars(idx)
    b.plant(600 + 30 * seed, after=105.0)
    return b


@MARKETS
def test_no_stock_fill_fails(market):
    s = shake(bo_pack(market, make=_gapped, spy_ret=0.0004))
    assert s["dates"] == 3 and s["leaks"] == 0 and s["stock_fills"] == {"P": 0, "S": 0} and s["ok"] is False
    closed = shake(bo_pack(market, **({"spy_ret": -0.0004} if market == "us" else {"k": pd.Series(np.linspace(200.0, 50.0, len(KR_LONG)), index=KR_LONG)})))
    assert closed["stock_fills"]["P"] > 0 and closed["stock_fills"]["S"] == 0 and closed["ok"] is False      # 시장 필터가 늘 닫혀 S만 빈 장부


@MARKETS
def test_rebuilds_at_most_four_times(monkeypatch, market):
    pack, real, live = bo_pack(market), BD.build, []

    def build(raw):
        gc.collect()
        assert not [w for w in live if w() is not None]                                       # 앞에 바꾼 묶음은 이미 메모리에서 사라짐(한 번에 하나만)
        got = real(raw)
        live.append(weakref.ref(got.mark_full))
        return got
    monkeypatch.setattr(BD, "build", build)
    t = gate(pack)
    assert len(live) == t["shake"]["rebuilds"] == 4 and t["pass"] is True


def test_same_signals_compares_every_item():
    """고점·저점·선·신호·후보·시장 필터를 하나씩 바꿔 본다: t 이하가 다르면 다름, t 뒤만 다르면 같음."""
    pack = bo_pack("us")
    tab, t = BX.Ctx(pack, BO_YEARS["us"]).base(), D("2004-06-15")
    i = pack.pos(t)
    assert BG.same_signals(pack, tab, pack, tab, t) is True
    for own, names in ((pack, ("gate", "cand")), (tab, ("hit", "peak", "trough", "down", "up", "ratio", "high252"))):
        for name in names:
            for row, same in ((i, False), (i + 1, True)):
                x = getattr(own, name).copy()
                x[row] = ~x[row] if x.dtype == bool else np.where(np.isfinite(x[row]), x[row] + 1, 1)
                alt = dataclasses.replace(own, **{name: x})
                got = BG.same_signals(pack, tab, alt, tab, t) if own is pack else BG.same_signals(pack, tab, pack, alt, t)
                assert got is same, (name, row)
    kr = bo_pack("kr")
    tab = BX.Ctx(kr, BO_YEARS["kr"]).base()
    t = D("2012-06-29")                                                                       # 결정일(미국 달 마지막 거래일): W 판 후보도 본다
    alt = dataclasses.replace(kr, w_lists={**kr.w_lists, kr.pos(t): kr.w_lists[kr.pos(t)][1:]})
    assert BG.same_signals(kr, tab, kr, tab, t) is True and BG.same_signals(kr, tab, alt, tab, t) is False


def test_check_days_first_middle_last():
    pack = bo_pack("us")
    ctx = BX.Ctx(pack, BO_YEARS["us"])
    tab = ctx.base()
    days = [d for d, h in zip(pack.cal, (tab.hit & pack.cand).any(axis=1)) if h and D("2003-01-02") <= d < D("2006-12-29")]
    got = BG.check_days(pack, tab, ctx.bounds())
    assert got[0] == days[0] and got[-1] == days[-1] and len(got) == 3 and got[1] in days[len(days) // 2 - 1:len(days) // 2 + 2]
    assert BG.check_days(pack, tab, []) == []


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
    assert got["pass"] is False and got["reasons"] == [f"자료 대기: 하루 평균 후보 12개 미만인 해 1개({years[0] + 2})"] and "shake" not in got
    assert got["data"]["cands"][str(years[0] + 2)] == 12.0                                     # 반올림한 값이 아니라 실제 평균으로 본다


def test_rows_after_seal():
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


# ---------------------------------------------------------------- 시간

def test_time_limit_boundaries():
    sec = {"load": 0.0, "table": 0.0, "s": 0.0, "w": 0.0, "equal": 0.0, "random": 1.0}
    est = lambda windows: (lambda n: BG.estimate_min(sec, windows, n, 5))  # noqa: E731
    assert BG.LIMIT_MIN == 150.0
    assert BG.pick_random(est(45)) == (200, 150.0)                                             # 45 × 200초 = 정확히 150분
    n, m = BG.pick_random(est(46))
    assert n == 100 and m == pytest.approx(46 * 100 / 60)
    assert BG.pick_random(est(90)) == (100, 150.0) and BG.pick_random(est(91))[0] is None
    assert BG.pick_random(lambda n: float("nan"))[0] is None                                   # 모르면 실행 불가
    one = dict.fromkeys(sec, 1.0)                                                             # 판 7 + 이웃 6 + 보고만 6 + 뺀 판 1 + 고루 들기 1 + 맞수를 모두 셈
    assert BG.estimate_min(one, 18, 200, 6) == pytest.approx((1 + 5 + 18 * (7 + 6 + 6 + 1 + 1 + 200)) / 60)
    assert len(BX.report_plates("us")) == len(BX.report_plates("kr")) == 6


def test_time_gate_with_fake_clock():
    pack = bo_pack("us")
    total = lambda n: 5 + 2 * (21 + n)  # noqa: E731                                            한 항목이 1초일 때 구간 2개의 전체 초
    for step, n in ((9000 / total(200) * 0.999, 200), (9000 / total(200) * 1.001, 100), (9000 / total(100) * 0.999, 100), (9000 / total(100) * 1.001, None)):
        t = gate(pack, Tick(step))
        assert t["time"]["n_random"] == n and t["pass"] is (n is not None) and t["time"]["ok"] is (n is not None)
        assert t["time"]["total_min"] == pytest.approx(step * total(n or 100) / 60, abs=0.01)
    assert t["reasons"] == ["실행 불가: 맞수 100개로도 150분 초과"]
    assert gate(pack, Tick(0.001), load_sec=9000.1)["time"]["n_random"] is None                 # 자료 읽기도 센다


def test_too_slow_gate_blocks_the_lock(tmp_path, monkeypatch):
    """100개로도 넘으면 관문이 실패로 적히고 확인이 잠그지 않는다(관문 → gates.json → 확인을 이어서)."""
    monkeypatch.setattr(SP, "REGISTRY", {k: SP.REGISTRY[k] for k in BOTH})
    monkeypatch.setattr(BD, "load", lambda conn, store, market: (bo_pack(market), []))
    monkeypatch.setattr(TB, "BO", {k: dataclasses.replace(v, years=tuple(BO_YEARS[v.market])) for k, v in TB.BO.items()})
    store, conn = _Live(), FakeConn()
    assert G.run(conn, store, "sha", tmp_path, lambda s: None, clock=Tick(60.0), code="CODE") == 0
    assert store.puts["lab/track/gates.json"]["tests"]["TK_RULE_10"]["pass"] is False
    assert BX.run_oos(conn, store, SP.REGISTRY["TK_RULE_10"], "sha", "CODE", tmp_path, lambda s: None, pack=bo_pack("us"), years=BO_YEARS["us"]) == 0 and conn.rows == []
    assert G.run(conn, store, "sha", tmp_path, lambda s: None, clock=Tick(30.0), code="CODE") == 0
    seen = []
    monkeypatch.setattr(BX, "random_means", lambda ctx, runs, n: seen.append(n) or [0.0] * n)
    BX.run_oos(conn, store, SP.REGISTRY["TK_RULE_10"], "sha", "CODE", tmp_path, lambda s: None, pack=bo_pack("us"), years=BO_YEARS["us"])
    assert seen == [100] and conn.locks() == ["TK_RULE_10_OOS_LOCK"]                          # 관문이 줄인 100개로 돈다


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
def test_one_gate_error_keeps_others(tmp_path, monkeypatch, bad):
    def load(conn, store, market):
        if market == bad:
            raise ZeroDivisionError("KS_900010 TEST01")
        return bo_pack(market), []
    rc, js, said = _run_gates(tmp_path, monkeypatch, load)
    hurt, fine = (next(i for i, m in BOTH.items() if (m == bad) is x) for x in (True, False))
    assert rc == 3 and js["tests"][hurt] == {"pass": False, "reasons": ["관문 오류(ZeroDivisionError)"]}
    assert js["tests"][fine]["pass"] is True and js["tests"][fine]["time"]["n_random"] == 200


def test_gate_dispatch(tmp_path, monkeypatch):
    seen, reg = {}, SP.REGISTRY
    for mod, name in ((BG, "one"), (G, "_one_mix"), (G, "_one")):
        monkeypatch.setattr(mod, name, lambda conn, store, spec, clock, name=name: seen.setdefault(spec.id, name) and {"pass": False, "reasons": ["가짜"]})
    assert G.run(None, BoStore(), "sha", tmp_path, lambda s: None) == 0
    mix = {f"TK_RULE_{i}" for i in range(5, 10)}
    assert seen == {i: "one" if i in BOTH else "_one_mix" if i in mix else "_one" for i in reg} and len(seen) == 21


@MARKETS
def test_gate_output_has_no_names_or_returns(tmp_path, monkeypatch, market):
    sid = next(i for i, m in BOTH.items() if m == market)
    rc, js, said = _run_gates(tmp_path, monkeypatch, lambda conn, store, m: (bo_pack(m), []), ids=(sid,))
    text = "\n".join([*said, *(p.read_text(encoding="utf-8") for p in tmp_path.iterdir())])
    t = js["tests"][sid]
    assert rc == 0 and t["pass"] is True and not [w for w in BO_WORDS if w in text]
    assert any(re.search(r"확인 어림 [\d.]+분 · 무작위 맞수 200개 · 관문 [\d.]+분", s) for s in said) and "gate_min" in t
    assert not re.search(r"%p|liq|strat|diff|bench|nav|연율|수익", text)
    keys = {"pass", "reasons", "data", "shake", "time", "gate_min"}
    assert set(t) == keys and set(t["shake"]) == {"ok", "dates", "leaks", "sensitive", "stock_fills", "rebuilds"}
    assert set(t["time"]) == {"ok", "n_random", "total_min", "limit_min", "sec"} and set(t["data"]) <= {"rows_after_seal", "blank_days", "cut_windows", "cands", "k_blank_days", "calendar_gaps", "wait", "ok"}


def test_gate_waits_when_data_cannot_be_read(tmp_path, monkeypatch):
    rc, js, said = _run_gates(tmp_path, monkeypatch, BD.load)                                  # 빈 저장소·연결: 실제 읽기 경로
    for sid in BOTH:
        t = js["tests"][sid]
        assert t["pass"] is False and t["reasons"] and all(r.startswith(f"{TR.WAIT}: ") for r in t["reasons"]) and "gate_min" in t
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
