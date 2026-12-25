"""날짜 잘라 비교 관문(cutcheck): 누수 없는 코드는 구간 안 모든 거래일에서 통과하고, 누수를 하나씩 넣으면 막는다. 합성 시세·가짜 종목만 — 인터넷·DB 없음."""
import dataclasses
import functools
import gc
import inspect
import json
import textwrap
import weakref

import cuthelp as H
import numpy as np
import pandas as pd
import pytest
from bohelp import BO_YEARS, US_LONG, Bars, D, bo_raw, calm_walk, kr_raw, us_raw

from quant.dl import members as M
from quant.lab.track import bodata as BD
from quant.lab.track import book as B
from quant.lab.track import breakout as BK
from quant.lab.track import cutcheck as CC
from quant.lab.track import daybook as DB
from quant.lab.track import feats as FE

MARKETS = pytest.mark.parametrize("market", ["us", "kr"])
US_W, KR_W = H.US_CUT.get_loc(H.US_SPAN[0]), H.KR_CUT.get_loc(H.KR_SPAN[0])
FILL_DAY, YEAR_END, AFTER_YEAR = D("2011-12-02"), D("2011-12-30"), D("2012-01-03")      # W 대기 매수·고루 들기 매수 날 · 연말 교체일 · 고루 들기 일부 매도 날


def us(k):
    return H.US_CUT[US_W + k]


def kr(k):
    return H.KR_CUT[KR_W + k]


@functools.lru_cache(maxsize=None)
def clean(market):
    """누수 없는 코드의 관문(작업자마다 한 번만 만든다). 구간 안 모든 거래일을 넣는다."""
    c = H.check(H.cut_raw(market), H.days_of(market))
    c.names()
    return c


def of_day(c, d, *heads):
    """날짜 d의 묶음 이름들(heads를 주면 그 머리만)."""
    return [n for n in c.names() if str(d.date()) in n and (not heads or n.split("|")[0] in heads)]


def run_day(c, d, *heads, end=""):
    names = [n for n in of_day(c, d, *heads) if n.endswith(end)]
    assert names, d
    return [c.run(n) for n in names]


def passes(rs):
    assert [(r["name"], r["items"]) for r in rs if not r["ok"]] == []


# ---------------------------------------------------------------- 누수 없는 코드(완료 1)

@pytest.mark.parametrize("d", H.days_of("us"), ids=lambda d: str(d.date()))
def test_clean_us_every_day(d):
    rs = run_day(clean("us"), d)
    passes(rs)
    inner = H.US_SPAN[0] < d < H.US_SPAN[1]
    assert [r["name"].split("|")[0] for r in rs] == ["G1"] + ["G2"] * inner
    assert all(r["counts"]["비교한 줄"] > 0 for r in rs)


@pytest.mark.parametrize("d", H.days_of("kr"), ids=lambda d: str(d.date()))
def test_clean_kr_every_day(d):
    c = clean("kr")
    rs = run_day(c, d)
    passes(rs)
    got = [r["name"].split("|")[0] for r in rs]
    assert got.count("G1") == 2 and got.count("G2") == int(d in H.KR_CUT and H.KR_SPAN[0] < d < H.KR_SPAN[1])
    fills = {x.date for x in tape(c)["고루 들기"] if x.kind == "체결" and x.stage == B.CLOSE and x.asset != "SPX"} - {YEAR_END}      # 연말에는 세금용 매도뿐
    assert got.count("G2밤") == int(d in fills)


@MARKETS
def test_clean_one_day_pull(market):
    c = clean(market)
    names = [n for n in c.names() if n.startswith("G3")]
    assert names == ["G3|전부", {"us": "G3|편입일", "kr": "G3|달 끝 시총"}[market]]
    passes([c.run(n) for n in names])
    assert not [n for n in c.names() if "없음" in n or "모자람" in n]


# ---------------------------------------------------------------- 합성 자료에 어려운 날이 있음(완료 4)

@functools.lru_cache(maxsize=None)
def _tape(market):
    _, p, tab = clean(market)._base(CC.RAW)
    a, z = H.SPAN[market]
    return CC.books(p, tab, a, z, z), p


def tape(c):
    return _tape(c.raw["market"])[0]


def test_kr_data_has_the_hard_days():
    b, _ = _tape("kr")
    late = [x for x in b["판 S"] if x.kind == "체결" and x.date == YEAR_END and x.value[-1] == "연말 세금" and x.asset.startswith("KS_")]
    assert late and YEAR_END not in H.KR_CUT                                          # 연말 세금용으로 한국 주식을 판다(매일 장부)
    for name in ("판 W_M", "고루 들기"):
        assert any(x.kind == "체결" and x.date == YEAR_END and x.asset.startswith("KS_") and x.value[0] == "sell" for x in b[name])
    waits = {x.date for x in b["판 W_M"] if x.kind == "대기 매도" and x.asset.startswith("KS_")}
    ends = {D("2011-11-30"), YEAR_END}
    assert H.KR_FX_JUMP in waits - ends and YEAR_END in waits                         # W 손절: 교체일이 아닌 날과 교체일
    buys = [x for x in b["판 W_M"] if x.kind == "체결" and x.date == FILL_DAY and x.asset.startswith("KS_") and x.value[0] == "buy"]
    tax = [x for x in b["판 W_M"] if x.kind == "세금" and x.date == FILL_DAY and x.asset == "foreign"]
    assert buys and tax and tax[0].value[0] > 0                                       # SPX 배당세가 있는 날의 W 대기 매수 체결


@MARKETS
def test_data_mixes_the_events(market):
    b, p = _tape(market)
    why = {(x.stage, x.value[-1]) for x in b["판 P"] if x.kind == "체결" and x.asset != "SPX"}
    assert {(DB.OPEN, BK.STOP), (DB.INTRA, BK.STOP), (DB.INTRA, BK.TARGET), (DB.OPEN, BK.TARGET), (DB.OPEN, "추세선"), (DB.OPEN, DB.GONE)} <= why
    a, z = (p.pos(d) for d in H.SPAN[market])
    inside = slice(a, z)
    assert p.blank[inside].any() and p.dead[inside].any() and (p.off[inside] > 0).any() and (np.diff(p.cand[inside].astype(int), axis=0) != 0).any()
    if market == "kr":
        assert any(x.kind == "미룸" for x in b["판 S"]) and p.counts["재개 ①"] > 0


# ---------------------------------------------------------------- 바꾼 가공 전 자료(완료 3)

def _head(raw, t, side):
    """자르는 때까지의 가공 전 줄(비교용)."""
    com, idx = raw["common"], raw["common"]["spx"].index
    m = idx < t if side == CC.EVE else idx <= t
    out = {k: com[k][m] for k in ("spx", "fx", "spx_open")}
    out["shiller"] = com["shiller"][com["shiller"].index.to_period("M") < t.to_period("M") - 2]
    if raw["market"] == "us":
        return {**out, **{k: f[f.index <= t] for k, f in raw["px"].items()}}
    x = raw["kr_px"]
    return {**out, "px": x[x["date"] <= t].sort_values(["date", "code"]).reset_index(drop=True), "k": raw["k"][raw["k"].index <= t]}


@MARKETS
def test_variants_keep_rows_until_cut_and_calendar(market):
    raw = H.cut_raw(market)
    base = BD.build(raw)
    days = [us(0), us(8), us(11), H.days_of("us")[-1]] if market == "us" else [kr(0), kr(11), D("2011-11-24"), YEAR_END]
    for t in days:
        for side in clean(market).sides:
            for v in CC.VARIANTS[market]:
                alt = CC.change_after(raw, t, side, v)
                x, y = _head(raw, t, side), _head(alt, t, side)
                assert x.keys() == y.keys()
                for k in x:
                    (pd.testing.assert_series_equal if isinstance(x[k], pd.Series) else pd.testing.assert_frame_equal)(x[k], y[k], check_dtype=False, check_freq=False)
                assert alt["common"]["spx"].index.equals(raw["common"]["spx"].index)
                p = BD.build(alt)
                assert p.cal.equals(base.cal) and p.rets.index.equals(base.rets.index)
                if market == "kr":
                    assert alt["kr_cal"].equals(raw["kr_cal"])
                    if t in raw["common"]["spx"].index:                               # 미국 값은 ⓐ에서 t부터, ⓑ에서 t 뒤부터 바뀐다
                        assert (alt["common"]["fx"][t] != raw["common"]["fx"][t]) == (side == CC.EVE)
                late = p.pos(t) + 1
                lines = p.c[late:late + 40]
                assert np.isfinite(lines).any() == (v != CC.GONE)


@MARKETS
@pytest.mark.parametrize("at", [3, 11])
def test_variants_change_every_input_after_cut(market, at):
    """자르는 때 뒤의 입력을 열마다 정말 바꾼다: 종목 줄의 모든 열(값 바뀜), 공통 값과 코스피200(모든 변형), 실러는 t가 속한 달의 두 달 전 달부터."""
    raw, t = H.cut_raw(market), us(at) if market == "us" else kr(at)
    com, idx = raw["common"], raw["common"]["spx"].index
    for side in clean(market).sides:
        cut = idx >= t if side == CC.EVE else idx > t
        for v in CC.VARIANTS[market]:
            alt = CC.change_after(raw, t, side, v)
            for k in ("spx", "spx_open", "fx"):
                assert cut.sum() > 40 and (com[k][cut] != alt["common"][k][cut]).all(), (v, k)
            y0, y1 = com["shiller"], alt["common"]["shiller"]
            late = y0.index.to_period("M") >= t.to_period("M") - 2
            assert late.any() and (~late).any() and (y0[late] != y1[late]).all() and y0[~late].equals(y1[~late]), v
            if market == "kr":
                m = raw["k"].index > t
                assert m.sum() > 40 and (raw["k"][m] != alt["k"][m]).all(), v
        alt = CC.change_after(raw, t, side, CC.VALUE)
        if market == "us":
            for c, f in raw["px"].items():
                a, b = f[f.index > t], alt["px"][c][alt["px"][c].index > t]
                assert a.index.equals(b.index) and (a != b).all().all(), c
            assert alt["spells"] != raw["spells"]
            continue
        a, b = (r["kr_px"][r["kr_px"]["date"] > t].set_index(["date", "code"]).sort_index() for r in (raw, alt))
        assert a.index.equals(b.index) and len(a) > 400
        for k in ("open", "high", "low", "close", "volume", "value", "ret", "chg", "shares", "name"):
            assert (a[k] != b[k]).all(), k
        rank = lambda x: x["mcap"].groupby(level=0).rank()  # noqa: E731
        assert (a["mcap"] != b["mcap"]).mean() > 0.9 and rank(a).corr(rank(b)) < -0.9            # 시총은 그날 순위를 뒤집는다(가운데 하나는 그대로일 수 있음)


def test_halt_flip_resumes_with_new_base_and_shares():
    """정지 뒤집기: t에 정지 중인 종목은 t+1에 기준가와 주식수가 멈추기 전과 다른 채 다시 거래된다."""
    raw, t = H.cut_raw("kr"), kr(11)
    px = raw["kr_px"]
    halted = set(px.loc[(px["date"] == t) & (px["volume"] == 0), "code"])
    before = px[(px["date"] <= t) & (px["volume"] > 0)].groupby("code").last()
    alt = CC.change_after(raw, t, CC.NIGHT, CC.HALT)["kr_px"]
    new = alt[alt["date"] == kr(12)].set_index("code")
    assert halted
    for c in halted:
        x = new.loc[c]
        assert x["volume"] > 0 and abs((x["close"] - x["chg"]) / before.loc[c, "close"] - 1) > 0.02      # 기준가
        assert x["shares"] / before.loc[c, "shares"] > 2.0                                                # 다른 변형의 폭(0.5~2배)보다 크게


def _lines(p, code, d):
    """d 다음 거래일부터 30거래일의 줄 유무."""
    i, j = p.pos(d) + 1, p.codes.index(code)
    return np.isfinite(p.c[i:i + 30, j])


@MARKETS
def test_variant_shapes(market):
    raw, t = H.cut_raw(market), us(13) if market == "us" else kr(13)                  # '구멍' 종목의 줄이 없는 날
    p, side = BD.build(raw), CC.US if market == "us" else CC.NIGHT
    gone, back = (BD.build(CC.change_after(raw, t, side, v)) for v in (CC.LOST, CC.BACK))
    hole = [c for j, c in enumerate(p.codes) if p.blank[p.pos(t), j]]
    here = [c for j, c in enumerate(p.codes) if np.isfinite(p.c[p.pos(t), j])]
    assert len(hole) >= 2 and not any(c in gone.codes and _lines(gone, c, t).any() for c in hole)
    left = sum(bool(c in gone.codes and _lines(gone, c, t).any()) for c in here)
    assert 0 < left <= len(here) // 2                                                  # 나머지 절반은 영영 사라진다
    assert all(_lines(back, c, t)[0] for c in hole)                                    # 바로 다음 거래일에 돌아온다
    empty = sorted({int(np.argmax(_lines(back, c, t))) for c in here} - {0})
    assert empty and set(empty) <= set(CC.GAPS) and len(empty) >= 3
    if market == "kr":
        t = kr(11)
        flip, i = BD.build(CC.change_after(raw, t, side, CC.HALT)), p.pos(t)
        rest = [c for j, c in enumerate(p.codes) if p.off[i, j] > 0 and not p.blank[i, j]]
        assert rest and all(flip.traded[i + 1, flip.codes.index(c)] for c in rest)
        stopped = [c for j, c in enumerate(p.codes) if p.traded[i, j] and not flip.traded[i + 1:i + 4, flip.codes.index(c)].any() and np.isfinite(flip.c[i + 1:i + 4, flip.codes.index(c)]).all()]
        assert 4 <= len(stopped) <= len(p.codes) // 2 + 1


def test_changed_members():
    sp = [M.Spell("TEST01", "1996-01-02", None), M.Spell("TEST02", "1996-01-02", "2001-05-01"), M.Spell("TEST03", "2004-12-20", None), M.Spell("TEST04", "1996-01-02", "2004-12-20"),
          M.Spell("TEST05", "1996-01-02", None), M.Spell("TEST06", "1996-01-02", None)]
    got = CC._spells_after(sp, D("2004-12-01"))
    by = {t: [(s.start, s.end) for s in got if s.ticker == t] for t in {s.ticker for s in sp}}
    assert by["TEST01"][0] == ("1996-01-02", "2004-12-02") and by["TEST04"][0] == ("1996-01-02", "2004-12-02")      # 안에 있던 종목은 다음 날 나간다
    assert by["TEST03"] == [("2004-12-02", None)] and by["TEST02"][0] == ("1996-01-02", "2001-05-01")               # 나중 편입은 다음 날로
    far = [t for t, ss in by.items() if ss[-1][0] == "2006-01-05"]
    assert 1 <= len(far) <= 3 and "TEST03" not in far                                                                # 일부는 1년 넘게 뒤의 새 구간


# ---------------------------------------------------------------- 당일 값 바꾸기(G2)

@MARKETS
@pytest.mark.parametrize("stage", [CC.AT_OPEN, CC.AT_INTRA])
def test_same_day_change_keeps_what_is_known(market, stage):
    raw, t = H.cut_raw(market), us(11) if market == "us" else kr(11)                  # 정지 중인 종목이 있는 날
    alt = CC.change_day(raw, t, stage)
    idx, c0, c1 = raw["common"]["spx"].index, raw["common"], alt["common"]
    off = idx != t
    for k in ("spx", "fx", "spx_open"):
        assert c0[k][off].equals(c1[k][off]) and c0[k][t] != c1[k][t]
    pd.testing.assert_series_equal(c0["shiller"], c1["shiller"])
    if market == "us":                                                                # SPX 시가 값은 그대로
        assert (1 + c1["spx"][t]) * c1["spx_open"][t] == pytest.approx((1 + c0["spx"][t]) * c0["spx_open"][t], rel=1e-12)
        x, y = (pd.DataFrame({k: f.loc[t] for k, f in r["px"].items() if t in f.index}).T for r in (raw, alt))
        rest = [(f[f.index != t], alt["px"][k][alt["px"][k].index != t]) for k, f in raw["px"].items()]
    else:
        x, y = (r["kr_px"][r["kr_px"]["date"] == t].set_index("code") for r in (raw, alt))
        rest = [(raw["kr_px"][raw["kr_px"]["date"] != t], alt["kr_px"][alt["kr_px"]["date"] != t])]
        live = x["volume"] > 0
        np.testing.assert_allclose((x["close"] - x["chg"])[live], (y["close"] - y["chg"])[live], rtol=1e-12)                 # 기준가
        np.testing.assert_allclose((y["close"] / (1 + y["ret"]))[live], (y["close"] - y["chg"])[live], rtol=1e-9)            # 등락률·전일 대비가 새 종가에 맞음
        np.testing.assert_allclose((y["mcap"] / y["close"])[live], (x["mcap"] / x["close"])[live], rtol=1e-9)
        assert x["shares"].equals(y["shares"])
    for a, b in rest:
        pd.testing.assert_frame_equal(a, b, check_dtype=False)
    live, flat = x["volume"] > 0, x["high"] == x["low"]
    assert (~live).any() and x[~live].equals(y[~live]) and x["open"].equals(y["open"]) and (y["volume"][live] > 0).all()
    if stage == CC.AT_OPEN:
        assert all((x[k][live] != y[k][live]).all() for k in ("high", "low", "close", "volume"))
    else:
        assert flat[live].any() and x[["high", "low", "volume"]].equals(y[["high", "low", "volume"]])
        assert (x["close"][live & ~flat] != y["close"][live & ~flat]).all() and (x["close"][flat] == y["close"][flat]).all()      # 고가 = 저가는 바꿀 값이 없음
    assert ((y["low"] <= y[["open", "close"]].min(axis=1)) & (y["high"] >= y[["open", "close"]].max(axis=1)))[live].all()


@pytest.mark.parametrize("stage", [CC.AT_OPEN, CC.AT_INTRA])
def test_same_day_change_keeps_whole_won_base_exactly(stage):
    """원 단위 자료에서는 기준가가 끝자리까지 같다(시가 하한가 문턱에 걸친 종목이 헛되이 어긋나지 않게)."""
    raw, t = H.cut_raw("kr"), kr(9)
    px = raw["kr_px"].copy()
    for k in ("open", "high", "low", "close", "chg"):
        px[k] = (px[k] * 100).round()
    m = px["date"] == t
    y = CC.change_day({**raw, "kr_px": px}, t, stage)["kr_px"]
    assert (px["close"] - px["chg"])[m].tolist() == (y["close"] - y["chg"])[m].tolist() and (px["close"][m] != y["close"][m]).sum() >= 10


class _Mid:
    """늘 구간의 가운데(고르기는 첫 값)를 주는 가짜 난수."""

    def uniform(self, a, b):
        return (a + b) / 2.0

    def choice(self, xs):
        return xs[0]


@pytest.mark.parametrize("k", [1e-300, 1e-6, 1.0, 1e12, 1e300, 1.7e306])
def test_day_bar_extreme_prices(k):
    """아주 작은·큰 가격에서도 바꾼 종가가 유한하고 저가와 고가 사이이며 원래와 다르다(뽑은 값이 원래 종가와 같은 때 포함)."""
    o, h, lo = 99.0 * k, 105.0 * k, 95.0 * k
    for c in (100.0 * k, 104.0 * k, lo, h):                                           # 첫 값은 뽑은 값과 같아 대체 값을 쓴다
        assert CC._day_bar(_Mid(), o, h, lo, c, CC.AT_INTRA)[:2] == (h, lo)
        new = CC._day_bar(_Mid(), o, h, lo, c, CC.AT_INTRA)[2]
        assert np.isfinite(new) and lo < new < h and abs(new - c) > 1e-6 * h
        high, low, close = CC._day_bar(_Mid(), o, h, lo, c, CC.AT_OPEN)
        assert np.isfinite([high, low, close]).all() and 0 < low < min(o, close) and high > max(o, close) and close != c
    tight = 100.0 * k * (1 + 1e-9)                                                    # 고가와 저가가 거의 붙은 날
    assert 100.0 * k < CC._day_bar(_Mid(), 100.0 * k, tight, 100.0 * k, tight, CC.AT_INTRA)[2] < tight
    for bad in (np.nan, np.inf):
        assert CC._day_bar(_Mid(), o, bad, lo, 100.0 * k, CC.AT_INTRA) is None
    assert CC._day_bar(_Mid(), o, h, h, h, CC.AT_INTRA) is None and CC._day_bar(_Mid(), o, h, 0.0, h, CC.AT_INTRA) is None


def test_night_change_touches_us_values_only():
    raw = H.cut_raw("kr")
    alt = CC.change_day(raw, FILL_DAY, CC.AT_NIGHT)
    assert alt["kr_px"] is raw["kr_px"] and alt["k"] is raw["k"]
    c0, c1 = raw["common"], alt["common"]
    assert all(c0[k][FILL_DAY] != c1[k][FILL_DAY] for k in ("spx", "fx", "spx_open"))
    assert (1 + c1["spx"][FILL_DAY]) * c1["spx_open"][FILL_DAY] != pytest.approx((1 + c0["spx"][FILL_DAY]) * c0["spx_open"][FILL_DAY])


@MARKETS
def test_gap_target_exception_is_only_the_low(monkeypatch, market):
    """G2 시가의 예외는 갭 목표가 그날 저가를 보는 것뿐이다: 바꾼 날에만 저가를 안 보고(시가에 목표), 다른 날은 장부 그대로(저가가 손절선 이하면 손절). 예외를 끄면 그날은 P·PB만 어긋난다."""
    raw, t = H.cut_raw(market), us(11) if market == "us" else kr(11)
    if market == "us":
        f = raw["px"]["TEST06"].copy()
        f.loc[t, "low"] = 90.0
        low = {**raw, "px": {**raw["px"], "TEST06": f}}
    else:
        x = raw["kr_px"].copy()
        x.loc[(x["code"] == "900600") & (x["date"] == t), "low"] = 90.0
        low = {**raw, "kr_px": x}
    p = BD.build(low)
    tab, col = BK.table(p.arrays()), p.cols[5]

    def sold(blind):
        notes = CC.books(p, tab, *H.SPAN[market], t, day_only=True, blind=blind)["판 P"]
        return [(x.stage, x.value[-1]) for x in notes if x.date == t and x.kind == "체결" and x.asset == col]
    assert sold(None) == sold(t - pd.Timedelta(days=1)) == [(DB.INTRA, BK.STOP)] and sold(t) == [(DB.OPEN, BK.TARGET), (DB.INTRA, BK.STOP)]
    monkeypatch.setattr(CC._Blind, "_low_first", DB._Run._low_first)
    r = run_day(H.check(raw, [t]), t, "G2")[0]
    assert not r["ok"] and {x.split()[2] for x in r["items"]} == {"P", "PB"} and "시가: 판 P 체결" in r["items"]


# 종가만 고가·저가 밖인 날(cuthelp의 깨진… 종목): 구간 첫날부터 센 번호 · 종목 번호 · 판 P의 체결 단계 · 까닭 · 종가가 고가 위인가(아니면 저가 아래)
OUT_DAYS = [(30, 15, DB.INTRA, BK.STOP, True), (29, 16, DB.INTRA, BK.STOP, False), (31, 17, DB.INTRA, BK.TARGET, True), (34, 17, DB.INTRA, BK.STOP, False),
            (32, 18, DB.INTRA, BK.STOP, True), (32, 19, DB.OPEN, BK.TARGET, False)]


def at_day(market, k):
    return us(k) if market == "us" else kr(k)


@MARKETS
def test_days_with_close_outside_the_bar_pass(market):
    """든 종목의 종가가 고가보다 높거나 저가보다 낮은 날: 장중 손절·목표·갭 목표가 정말 있고, 그날 G2가 통과한다."""
    b, p = _tape(market)
    assert {k for k, *_ in OUT_DAYS} == set(H.CLOSE_OUT)
    for k, n, stage, why, above in OUT_DAYS:
        d, j = at_day(market, k), p.codes.index(f"TEST{n:02d}" if market == "us" else f"9{n:03d}00")
        i = p.pos(d)
        assert (p.c[i, j] > p.h[i, j]) if above else (p.c[i, j] < p.l[i, j])
        assert not p.live[i, j] and p.open_ok[i, j]
        assert any(x.date == d and x.kind == "체결" and x.asset == p.cols[j] and (x.stage, x.value[-1]) == (stage, why) for x in b["판 P"]), (k, n)
    for k in H.CLOSE_OUT:
        passes(run_day(clean(market), at_day(market, k), "G2"))


@MARKETS
@pytest.mark.parametrize("name,k", [*(("_intraday", k) for k in H.CLOSE_OUT), ("_low_first", 32)])
def test_broken_day_judged_with_the_close_is_caught(monkeypatch, market, name, k):
    """장중 판단이나 갭 목표의 저가 확인을 종가까지 보는 live로 되돌리면 막힌다(앞날의 목표 도달이 달라지지 않게 그날만 되돌린다)."""
    d, old = at_day(market, k), "self._bar_ok(t, x.j)"
    new = f"(self.p.live[t, x.j] if self.p.cal[t] == pd.Timestamp('{d.date()}') else {old})"
    rs = caught(monkeypatch, market, d, lambda: rewrite(monkeypatch, DB, DB._Run, name, (old, new)), "G2", want=["장중: 판 P 체결"])
    items = {x for r in rs for x in r["items"]}
    assert not any(x.startswith("시가") for x in items)
    if name == "_low_first":                                                          # 그날 저가를 보는 판은 P·PB뿐
        assert {x.split()[2] for x in items} <= {"P", "PB"}


# ---------------------------------------------------------------- 비교 함수

def test_tolerance_boundary():
    x = [B.Note(D("2011-12-01"), B.CLOSE, "체결", "KS_900100", ("buy", 100.0))]
    y = lambda v: [x[0]._replace(value=("buy", v))]  # noqa: E731
    assert CC._same_notes(x, y(100.0 * (1 + 5e-10))) and not CC._same_notes(x, y(100.0 * (1 + 2e-9)))
    assert not CC._same_notes(x, []) and not CC._same_notes(x, [x[0]._replace(asset="KS_900200")]) and not CC._same_notes(x, [x[0]._replace(value=("sell", 100.0))])
    assert CC._same([np.nan, 1.0], [np.nan, 1.0]) and not CC._same([np.nan], [1.0]) and not CC._same([0.0], [1e-300])


@MARKETS
def test_every_compared_item_is_watched(market):
    """표 하나의 t 줄을 바꾸면 그 항목 이름이 나오고, t 다음 줄을 바꾸면 아무것도 나오지 않는다."""
    c = clean(market)
    _, p, tab = c._base(CC.RAW)
    t = us(20) if market == "us" else D("2011-12-05")
    side, n, m = c.sides[-1], p.pos(t), p.rets.index.get_loc(t)
    assert CC.diff_tables(p, tab, p, tab, t, side) == []

    def bump(x, i):
        y = x.copy()
        y[i] = ~y[i] if y.dtype == bool else np.where(np.isfinite(y[i]), y[i] * 1.1 + 1, 7)
        return y
    for i, hit in ((n, True), (n + 1, False)):
        for k, name in {**CC._ON_CAL, "gate": "시장 필터"}.items():
            assert (name in CC.diff_tables(p, tab, dataclasses.replace(p, **{k: bump(getattr(p, k), i)}), tab, t, side)) is hit, name
        for k, name in CC._SIGNALS.items():
            assert (name in CC.diff_tables(p, tab, p, dataclasses.replace(tab, **{k: bump(getattr(tab, k), i)}), t, side)) is hit, name

    def table(x, i, spx):
        y = x.copy()
        cols = [j for j, k in enumerate(y.columns) if (k == "SPX") == spx]
        y.iloc[i, cols] = ~y.iloc[i, cols].to_numpy(dtype=bool) if y.dtypes.iloc[-1] == bool else y.iloc[i, cols].fillna(0.0).to_numpy(dtype=float) + 1.0
        return y

    def found(**kw):
        return CC.diff_tables(p, tab, dataclasses.replace(p, **kw), tab, t, side)
    for i, hit in ((m, True), (m + 1, False)):
        for k, name in CC._ON_US.items():
            assert (name in found(**{k: table(getattr(p, k), i, False)})) is hit
        for k in ("rets", "div"):
            assert (f"{CC._ON_US[k]}(SPX)" in found(**{k: table(getattr(p, k), i, True)})) is hit
        for k, name in (("buy", "살 수 있는 날"), ("sell", "팔 수 있는 날")):
            assert (name in found(tradable={**p.tradable, k: table(p.tradable[k], i, False)})) is hit
        for k, name in (("fx", "환율"), ("spx_open", "SPX 시가")):
            assert (name in found(**{k: getattr(p, k) + np.where(np.arange(len(p.rets)) == i, 1.0, 0.0)})) is hit
    if market == "kr":
        early = {**p.w_lists, p.pos(D("2011-11-30")): [0]}
        assert "W 후보" in found(w_lists=early) and found(w_lists={**p.w_lists, p.pos(YEAR_END): [0]}) == []
        eve = CC.diff_tables(p, tab, dataclasses.replace(p, fx=p.fx + np.where(np.arange(len(p.rets)) == m, 1.0, 0.0), rets=table(p.rets, m, True)), tab, t, CC.EVE)
        assert eve == [] and "수익표" in CC.diff_tables(p, tab, dataclasses.replace(p, rets=table(p.rets, m, False)), tab, t, CC.EVE)      # ⓐ: 미국 값만 t 앞까지
    names = ["TESTXX", *p.codes[1:]]                                                  # 한쪽에만 있는 종목
    assert CC._ALONE in found(codes=names)
    never = p.cand.copy()
    never[:, 0] = False
    lists = None if p.w_lists is None else {i: [j for j in js if j] for i, js in p.w_lists.items()}
    q = dataclasses.replace(p, cand=never, w_lists=lists)
    assert CC.diff_tables(q, tab, dataclasses.replace(q, codes=names), tab, t, side) == []
    assert CC.diff_tables(p, tab, dataclasses.replace(p, cal=p.cal + pd.Timedelta(days=1)), tab, t, side) == ["달력"]


@MARKETS
def test_every_book_line_is_watched(market):
    """기록 한 줄의 값을 바꾸면 그 장부·종류가 어긋난다."""
    b, p = _tape(market)
    z, last = H.SPAN[market][1], False
    side = clean(market).sides[-1]
    assert CC.diff_books(b, b, z, side, last)[0] == []
    seen = set()
    for name, notes in b.items():
        for i, x in enumerate(notes):
            if (name, x.kind) in seen:
                continue
            seen.add((name, x.kind))
            alt = {**b, name: [*notes[:i], x._replace(value=(*x.value, 1)), *notes[i + 1:]]}
            assert CC.diff_books(b, alt, z, side, last)[0] == [f"{name} {x.kind}"]
    for name in ("판 P", "판 PA", "판 PB", "판 H", "판 S"):
        assert {(name, k) for k in ("주문", "걸린 매도", "체결", "순자산", "비용", "세금")} <= seen
    assert {("판 W_M", k) for k in ("점수", "목표", "대기 매도", "체결", "순자산", "비용", "세금")} <= seen
    assert {("고루 들기", k) for k in ("목표", "대기 매도", "체결", "비용", "세금", *(("대기 매수",) if market == "kr" else ()))} <= seen
    assert {(f"맞수 {k}", "맞수 선택") for k in (0, 1)} <= seen and {(k, "체결") for k in ("S&P 보유", "세금 중립")} <= seen
    assert market == "us" or {("맞수 0", "미리 판 금액"), ("판 W_M", "대기 매수")} <= seen


def test_eve_leaves_out_only_the_night():
    """ⓐ에서 날짜 t에 빼는 줄: 단계가 미국 밤인 것·SPX만 드는 기준·연말 세금용 매도. 한국 종가 체결·점수·고루 들기 비중과 대기 종목은 남는다."""
    b, p = _tape("kr")
    idx = p.rets.index

    def left(name, t):
        return {(x[1], k) for k, xs in CC.view(name, b[name], t, CC.EVE, CC._year_last(idx, t)).items() for x in xs if x[0] == t}
    assert (B.CLOSE, "체결") in left("판 W_M", FILL_DAY) and not any(s == B.NIGHT for s, k in left("판 S", FILL_DAY))
    assert left("S&P 보유", FILL_DAY) == set() and left("세금 중립", FILL_DAY) == set()
    end = {n: left(n, YEAR_END) for n in ("판 W_M", "고루 들기", "판 S")}
    assert end["판 W_M"] == {(B.CLOSE, "점수")} and end["고루 들기"] == {(B.CLOSE, "목표")} and end["판 S"] == set()
    sale = D("2011-12-01")                                                            # SPX를 팔아 한국 주식을 살 돈을 마련하는 밤: 종목은 비교하고 금액은 뺀다
    assert (B.NIGHT, "대기 매수 종목") in left("고루 들기", sale) and (B.NIGHT, "대기 매수 종목") in left("판 W_M", sale)
    assert (B.NIGHT, "대기 매수") not in left("고루 들기", sale)
    assert not CC._year_last(idx, FILL_DAY) and CC._year_last(idx, YEAR_END) and not CC._year_last(idx, D("2011-12-26"))


# ---------------------------------------------------------------- 누수 넣기(완료 2)

def rewrite(monkeypatch, module, owner, name, *pairs):
    """함수의 소스에서 글자를 바꿔 다시 만든 것으로 갈아 끼운다(글자가 꼭 한 번 있어야 한다)."""
    src = textwrap.dedent(inspect.getsource(getattr(owner, name)))
    for old, new in pairs:
        assert src.count(old) == 1, old
        src = src.replace(old, new)
    made = {}
    exec(compile(src, f"<누수 {name}>", "exec"), module.__dict__, made)  # noqa: S102 — 시험 안에서 저장소 코드만
    monkeypatch.setattr(owner, name, made[name])


def caught(monkeypatch, market, d, leak, *heads, end="", want=()):
    """누수를 빼면 같은 날짜에서 통과하고, 넣으면 ok False에 항목 이름이 있다(want = 꼭 있어야 하는 항목 글자)."""
    passes(run_day(clean(market), d, *heads, end=end))
    leak()
    rs = run_day(H.check(H.cut_raw(market), H.days_of(market)), d, *heads, end=end)
    bad = [r for r in rs if not r["ok"]]
    items = [x for r in bad for x in r["items"]]
    assert bad and items and not any("예외" in x or x in (CC.NO_DAY, CC.NO_FILL, CC.NOTHING) for x in items), items
    for w in want:
        assert any(w in x for x in items), (w, items)
    return rs


def wrap_build(monkeypatch, name, fn):
    real = getattr(BD, name)
    monkeypatch.setattr(BD, name, lambda *a, **k: fn(real, *a, **k))


def old_ends(real, raw, cut=None):
    p = real(raw, cut)
    line = np.isfinite(p.mark_full) & ~p.blank
    for j in range(line.shape[1]):
        i = np.flatnonzero(line[:, j])
        if len(i) and i[-1] < len(line) - 1:                                          # 전체 시계열의 마지막 줄 다음 날 청산
            p.dead[i[-1] + 1:, j] = True
    return p


@MARKETS
def test_leak_01_old_end_sale(monkeypatch, market):
    d = us(9) if market == "us" else kr(9)
    caught(monkeypatch, market, d, lambda: wrap_build(monkeypatch, "build", old_ends), "G1", want=["판 S 체결", "돌아옴"])


@MARKETS
def test_leak_02_rival_sees_next_day_trading(monkeypatch, market):
    d = us(9) if market == "us" else kr(5)                                           # 진짜 판이 주문한 날
    caught(monkeypatch, market, d, lambda: rewrite(monkeypatch, DB, DB._Run, "_rival", ("np.flatnonzero(self.p.cand[t])", "np.flatnonzero(self.p.cand[t] & self.p.open_ok[t + 1])")),
           "G1", want=["맞수 0 맞수 선택"])


@MARKETS
def test_leak_03_close_filters_open_buy(monkeypatch, market):
    d = us(2) if market == "us" else kr(7)
    caught(monkeypatch, market, d, lambda: rewrite(monkeypatch, DB, DB._Run, "_entries", ('why = BO.skip_reason(op, o["ref"], o["stop"], ok)',
           'why = BO.skip_reason(op, o["ref"], o["stop"], ok) or (BO.GAP if self.p.c[s.t, o["j"]] < op else None)')), "G2", want=["시가: 판 S 체결"])


def test_leak_04_all_day_limit_known_at_open(monkeypatch):
    caught(monkeypatch, "kr", kr(12), lambda: rewrite(monkeypatch, DB, DB._Run, "_open", ("if s.low[j]:", "if s.low[j] and self.p.h[s.t, j] == self.p.l[s.t, j]:")), "G2", want=["시가: 판 S 미룸"])


def test_leak_05_index_entry_one_day_early(monkeypatch):
    def early(real, raw, cut=None):
        idx = raw["common"]["spx"].index
        return real({**raw, "spells": [M.Spell(s.ticker, CC._prev_day(idx, s.start), s.end) for s in raw["spells"]]}, cut)
    caught(monkeypatch, "us", us(3), lambda: wrap_build(monkeypatch, "build_us", early), "G1", want=["값 바뀜: 후보"])


def test_leak_06_open_fill_uses_tonight_rate(monkeypatch):
    caught(monkeypatch, "us", us(2), lambda: rewrite(monkeypatch, DB, DB._Run, "_seen", ("AtOpen(t, d, self.rt,", "AtOpen(t, d, float(p.fx[d]),")), "G2", want=["시가: 판 S 체결"])


TONIGHT = ("{**row, SPX: prev[SPX]}, float(rates[max(i - 1, 0)])", "row, float(rates[i])")


def test_leak_07_equal_hold_uses_tonight(monkeypatch):
    rs = caught(monkeypatch, "kr", AFTER_YEAR, lambda: rewrite(monkeypatch, DB, DB, "equal_hold_window", TONIGHT), "G1", "G2밤", want=["고루 들기 체결", "밤: 고루 들기 한국 주식 체결"])
    ok = {r["name"].split("|")[0] + r["name"][-1]: r["ok"] for r in rs}
    assert ok["G1ⓐ"] is False and ok["G2밤3"] is False and ok["G1ⓑ"] is True


def test_leak_08_later_spell_removes_earlier(monkeypatch):
    def one_life(real, raw, cut=None):
        by = {}
        for s in raw["spells"]:
            by.setdefault(s.ticker, []).append(s)
        far = {t for t, ss in by.items() for a, b in zip(ss, ss[1:]) if a.end and (D(b.start) - D(a.end)).days > 365}
        return real({**raw, "spells": [s for s in raw["spells"] if s.ticker not in far]}, cut)
    caught(monkeypatch, "us", us(3), lambda: wrap_build(monkeypatch, "build_us", one_life), "G1", want=["값 바뀜: 후보"])


def test_leak_09_next_day_candidates(monkeypatch):
    def ahead(self, d):
        i = min(self.pos(d) + 1, len(self.cal) - 1)
        return [int(j) for j in np.flatnonzero(self.cand[i])]
    caught(monkeypatch, "us", D("2004-11-30"), lambda: monkeypatch.setattr(BD.Pack, "candidates", ahead), "G1", want=["고루 들기 목표", "판 W_M 점수"])


def test_leak_10_halt_index_knows_resume(monkeypatch):
    def knows(real, o, c, chg, ret, shares, raw_mcap, line, traded, cut):
        val, fac, base, n = real(o, c, chg, ret, shares, raw_mcap, line, traded, cut)
        for j in range(val.shape[1]):
            nxt = np.nan
            for i in range(len(val) - 1, -1, -1):                                     # 정지 줄의 평가를 재개일의 값으로 고친다
                if line[i, j] and traded[i, j]:
                    nxt = val[i, j]
                elif line[i, j] and np.isfinite(nxt):
                    val[i, j] = nxt
        return val, fac, base, n
    caught(monkeypatch, "kr", kr(11), lambda: wrap_build(monkeypatch, "kr_holder_index", knows), "G1", want=["정지 뒤집기: 평가값", "정지 뒤집기: 판 S 순자산"])


@MARKETS
def test_leak_11_intraday_sees_close(monkeypatch, market):
    d = us(8) if market == "us" else kr(8)
    rs = caught(monkeypatch, market, d, lambda: rewrite(monkeypatch, DB, DB._Run, "_intraday", ("self._sell(x, got[1], t, d, rt, BO.STOP)", "self._sell(x, float(p.c[t, x.j]), t, d, rt, BO.STOP)")), "G2",
                want=["장중: 판 S 체결"])
    assert not any(x.startswith("시가") for r in rs for x in r["items"])


# ---------------------------------------------------------------- 한국의 두 번 자르기(완료 4)

def test_kr_close_quantity_using_tonight_is_caught(monkeypatch):
    """W 대기 매수·고루 들기 매수가 체결되는 날: 고루 들기가 그날 밤 환율로 뗀 배당세를 뺀 돈으로 산다 → ⓐ와 G2밤이 막고, ⓑ는 하루가 다 끝난 뒤라 같다."""
    rs = caught(monkeypatch, "kr", FILL_DAY, lambda: rewrite(monkeypatch, DB, DB, "equal_hold_window", ("    trade(i, lambda a: a != SPX,", "    b.cash -= tax\n        tax = 0.0\n        trade(i, lambda a: a != SPX,")),
                "G1", "G2밤", want=["고루 들기 체결", "밤: "])
    ok = {r["name"][:3] + r["name"][-1]: r["ok"] for r in rs}
    assert (ok["G1|ⓐ"], ok["G1|ⓑ"], ok["G2밤2"]) == (False, True, False)


def test_kr_dividend_tax_before_fill_is_caught(monkeypatch):
    real = B.run_window
    caught(monkeypatch, "kr", FILL_DAY, lambda: monkeypatch.setattr(B, "run_window", lambda *a, **k: real(*a, **{**k, "late_div": False})), "G1", end=CC.EVE, want=["판 W_M 체결"])


NIGHTS = {
    "연말 세금용 매도": (YEAR_END, ("acct.year_end(row, rt, d,", "acct.year_end(row, float(rate.iloc[i + 1]), d,"), "판 W_M 체결"),
    "W 손절": (D("2011-12-29"), ("flagged = flagged_slots(d, row, rt)", "flagged = flagged_slots(d, px.iloc[i + 1], float(rate.iloc[i + 1]))"), "판 W_M 대기 매도"),
    "교체일의 W 대기 주문": (YEAR_END, ("flagged = flagged_slots(d, row, rt)", "flagged = flagged_slots(d, px.iloc[i + 1], float(rate.iloc[i + 1]))"), "판 W_M 대기 매도"),
}


@pytest.mark.parametrize("name", list(NIGHTS))
def test_night_decisions_seeing_tomorrow_are_caught(monkeypatch, name):
    d, pair, want = NIGHTS[name]
    caught(monkeypatch, "kr", d, lambda: rewrite(monkeypatch, B, B, "run_window", pair), "G1", end=CC.NIGHT, want=[want])


# ---------------------------------------------------------------- 하루 당기기(완료 6)

@MARKETS
def test_same_after_one_day_pull_fails(monkeypatch, market):
    if market == "us":                                                                # 편입일을 보지 않는 코드
        wrap_build(monkeypatch, "build_us", lambda real, raw, cut=None: real({**raw, "spells": [M.Spell(t, "1996-01-02", None) for t in raw["px"]]}, cut))
    else:                                                                             # 달 끝 시총을 보지 않는 코드
        monkeypatch.setattr(FE, "stock_candidates", lambda stock, d, n=200: list(stock["panel"].codes))
    c = H.check(H.cut_raw(market), H.days_of(market)[:1])
    r = c.run([n for n in c.names() if n.startswith("G3")][-1])
    assert not r["ok"] and r["items"] == ["하루 당겨도 같음: 후보"]
    monkeypatch.setattr(CC, "pull_one_day", lambda raw: raw)
    r = c.run("G3|전부")
    assert not r["ok"] and r["items"] == ["하루 당겨도 같음: 신호", "하루 당겨도 같음: 판"]


@MARKETS
def test_pull_moves_one_trading_day(market):
    raw = H.cut_raw(market)
    one, who = CC.pull_one_day(raw), CC.pull_membership(raw)
    assert one["common"]["fx"].iloc[5] == raw["common"]["fx"].iloc[6]
    if market == "us":
        assert one["px"]["TEST01"].iloc[5].equals(raw["px"]["TEST01"].iloc[6])
        entry = [(a.start, b.start, b.end) for a, b in zip(raw["spells"], who["spells"]) if a.start == str(us(9).date())]
        assert entry == [(str(us(9).date()), str(us(8).date()), None)] and all(a.end == b.end for a, b in zip(raw["spells"], who["spells"]))
        assert who["px"] is raw["px"]
        return
    a, b = (r["kr_px"].set_index(["date", "code"]) for r in (raw, one))
    assert b.loc[(kr(4), "900100"), "close"] == a.loc[(kr(5), "900100"), "close"] and one["k"].iloc[5] == raw["k"].iloc[6]
    c, end = who["kr_px"].set_index(["date", "code"]), D("2011-11-30")
    assert c.loc[(end, "900900"), "mcap"] == a.loc[(D("2011-12-01"), "900900"), "mcap"] != a.loc[(end, "900900"), "mcap"]
    keep = c.index.get_level_values(0) != end
    pd.testing.assert_series_equal(c["mcap"][keep], a["mcap"][keep])
    pd.testing.assert_frame_equal(c.drop(columns="mcap"), a.drop(columns="mcap"))


# ---------------------------------------------------------------- 묶음 목록·만든 자료·실패(완료 5, 7)

def gappy(idx, seed, drift):
    """빈 날·정지는 없고 40거래일마다 시가부터 7% 내려앉는 종목(시가 손절이 자연히 있게)."""
    b = calm_walk(idx, seed, drift + 0.0018)
    for i in range(300 + 7 * seed, len(idx), 40):
        H.shift(b, i, 0.93)
    return b


def long_raw(market):
    return bo_raw(market, make=gappy)


def long_check(market, raw=None):
    """설계의 날짜를 쓰는 관문: 3년 구간 둘(1월·6월·12월 달 끝이 모두 있음). 빈 날·정지가 자연히 없는 자료."""
    raw = long_raw(market) if raw is None else raw
    return CC.Check(raw, B.window_bounds(raw["common"]["spx"].index, BO_YEARS[market], us_calendar=True))


@pytest.fixture(scope="module")
def longs():
    return functools.lru_cache(maxsize=None)(long_check)


@MARKETS
def test_made_days_fill_the_gaps(longs, market):
    c = longs(market)
    names = c.names()
    assert not [n for n in names if "없음" in n or "모자람" in n]
    kinds = {CC.BLANK: 3, CC.EDGE: 3, **({CC.REST: 3, CC.RESUME: 1} if market == "kr" else {})}
    for k, n in kinds.items():
        assert (c.natural[k], c.made[k]) == (0, n), k
    assert c.natural[CC.SIGNAL] == 3 and c.natural[CC.MONTH] == 3 and c.natural[CC.FILL] == 3
    assert market == "kr" or (c.natural[CC.REST], c.made[CC.REST]) == (0, 0)          # 미국 정지는 있으면만
    for base in sorted(c._specs):                                                     # 만든 자료의 그날이 정말 그 상태이고 진짜 판이 들고 있다
        kind, code, first = c._specs[base]
        for n in [n for n in names if f"|{base}|" in n]:
            d = D(n.split("|")[2])
            _, p, tab = c._base(base)
            i, j = p.pos(d), p.codes.index(code)
            if kind == CC.RESUME:
                assert p.traded[i, j] and p.off[i - 1, j] == 2
                assert any(x.date == d and x.asset == p.cols[j] and x.kind == "체결" and x.stage == DB.OPEN for x in _s_tape(c, p, tab, d))
                continue
            assert p.blank[i, j] == (kind != CC.REST) and p.off[i, j] == i - p.pos(first) + 1
            assert any(x.date == d and x.asset == p.cols[j] and x.kind == "걸린 매도" for x in _s_tape(c, p, tab, d)), n


def _s_tape(c, p, tab, d):
    out = []
    DB.run_days(p, tab, *c.span(d), BK.PLATES[CC.REAL], trace=out)
    return out


def _made_names(market):
    kinds = [CC.BLANK] + ([CC.REST, CC.RESUME] if market == "kr" else [])
    return [(market, k) for k in kinds]


@pytest.mark.parametrize("market,kind", [x for m in ("us", "kr") for x in _made_names(m)])
def test_made_bundles_pass(longs, market, kind):
    c = longs(market)
    name = [n for n in c.names() if n.split("|")[1].startswith(f"{kind}1")][-1]
    r = c.run(name)
    passes([r])
    assert r["counts"]["만듦"][kind] >= 1 and r["counts"]["자연"][kind] == 0 and r["counts"]["비교한 줄"] > 0


def test_edges_are_the_right_days():
    """빈 날 경계: 만든 자료의 L+1·L+19·L+20 종가, 자연히 있으면 그것을 쓴다."""
    raw, base = long_raw("us"), f"{CC.BLANK}1"
    c = long_check("us", raw)
    days = [n for n in c.names() if f"|{base}|" in n]
    p = c._base(base)[1]
    code, first = c._specs[base][1:]
    last = np.flatnonzero(np.isfinite(p.c[:, p.codes.index(code)]))[-1]
    assert [p.pos(D(n.split("|")[2])) - last for n in days] == [1, 2, 19, 20]         # 2는 만든 빈 날 셋 가운데 하나
    f = raw["px"][code]
    hole = p.cal[p.pos(first):p.pos(first) + 2]                                       # 이틀 구멍이 자연히 있는 자료
    d = long_check("us", {**raw, "px": {**raw["px"], code: f[~f.index.isin(hole)]}})
    d.names()
    assert d.natural[CC.EDGE] == 1 and d.made[CC.EDGE] == 2 and d.natural[CC.BLANK] == 2 and d.made[CC.BLANK] == 1


def test_month_ends_follow_the_middle_signal_day():
    """달 끝의 해 = G1 신호일 가운데 날의 해. 신호 날이 넷이고 가운데 두 날의 해가 다른 자료."""
    days = ["2003-03-14", "2003-10-15", "2004-03-15", "2004-10-15"]
    bars = {f"TEST{i + 1:02d}": Bars(US_LONG).plant(US_LONG.get_loc(D(d))) for i, d in enumerate(days)}
    c = long_check("us", us_raw(bars, idx=US_LONG, spy_ret=pd.Series(0.0005, index=US_LONG)))
    names = c.names()
    assert c.signals == [D(d) for d in days]
    shown = [d for d in days if f"G1|원래|{d}|종가" in names]
    year = shown[1][:4]
    ends = [n.split("|")[2] for n in names if n.startswith("G1|원래|") and n.split("|")[2] not in days]
    assert len(shown) == 3 and ends == [str(US_LONG[(US_LONG.year == int(year)) & (US_LONG.month == m)][-1].date()) for m in (1, 6, 12)]


@MARKETS
def test_names_are_stable_and_unique(longs, market):
    c, again = longs(market), long_check(market)
    assert c.names() == again.names() == c.names() and len(set(c.names())) == len(c.names())
    small, twice = clean(market), H.check(H.cut_raw(market), [*H.days_of(market), H.days_of(market)[0]])
    assert small.names() == twice.names() and len(set(small.names())) == len(small.names())
    n = of_day(small, D("2004-11-09") if market == "us" else D("2011-11-09"))[0]
    a, b = small.run(n), small.run(n)
    assert {k: v for k, v in a.items() if k != "min"} == {k: v for k, v in b.items() if k != "min"}


def quiet(market, gap=None):
    """신호가 없거나(gap None) 신호 다음 날 시가가 크게 뛰어 하나도 사지 못하는 자료."""
    idx, w = (H.US_CUT, US_W) if market == "us" else (H.KR_CUT, KR_W)
    bars = {}
    for i in range(1, 4):
        b = Bars(idx)
        if gap:
            b.plant(w + 2 + i, after=100.0 * gap)
        bars[f"TEST{i:02d}" if market == "us" else f"9{i:03d}00"] = b
    up = pd.Series(0.001, index=H.US_CUT if market == "us" else H.KR_US_CUT)
    if market == "us":
        return us_raw(bars, idx=idx, spy_ret=up)
    return kr_raw(bars, idx=H.KR_US_CUT, spy_ret=up, k=pd.Series(100 * 1.001 ** np.arange(len(idx)), index=idx))


@MARKETS
def test_no_signal_fails(market):
    c = H.check(quiet(market))
    assert [(n, c.run(n)["ok"], c.run(n)["items"]) for n in c.names()] == [("G1|신호일|없음", False, [CC.NO_DAY])]


@MARKETS
def test_no_stock_fill_fails(market):
    c = H.check(quiet(market, gap=1.2), H.days_of(market)[3:5])
    rs = [c.run(n) for n in c.names()]
    assert len(rs) >= 4 and not any(r["ok"] for r in rs) and any(r["items"] == [CC.NO_FILL] for r in rs)
    assert all(r["items"] in ([CC.NO_FILL], [CC.NO_DAY]) for r in rs)


def test_no_night_fill_day_fails(monkeypatch):
    monkeypatch.setattr(DB, "equal_hold_window", lambda *a, **k: 1.0)
    c = H.check(H.cut_raw("kr"), [kr(4)])
    name = [n for n in c.names() if n.startswith("G2밤")]
    assert name == ["G2밤|고루 들기 체결일|없음"] and c.run(name[0])["items"] == [CC.NO_DAY] and not c.run(name[0])["ok"]


def test_short_dates_fail():
    """준 날이 구간 밖이거나, 짧은 구간이라 달 끝 세 날을 채우지 못하면 실패할 묶음이 남는다."""
    c = H.check(H.cut_raw("us"), [D("2003-09-02")])
    bad = [n for n in c.names() if "모자람" in n]
    assert bad == ["G1·G2|준 날|모자람"] and not c.run(bad[0])["ok"]
    c = H.check(H.cut_raw("us"))
    assert "G1·G2|달 끝|모자람" in c.names() and not c.run("G1·G2|달 끝|모자람")["ok"]


def test_build_error_fails(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("TEST01 비밀 글자")
    monkeypatch.setattr(BD, "build", boom)
    c = H.check(H.cut_raw("us"))
    r = [c.run(n) for n in c.names()]
    assert [(x["ok"], x["items"]) for x in r] == [(False, ["예외 RuntimeError"])] and "TEST01" not in json.dumps(r, ensure_ascii=False)


@pytest.mark.parametrize("name,head", [("change_after", "G1"), ("change_day", "G2"), ("change_day", "G2밤"), ("pull_one_day", "G3")])
def test_variant_error_fails(monkeypatch, name, head):
    c = H.check(H.cut_raw("kr"), [FILL_DAY])
    n = [n for n in c.names() if n.split("|")[0] == head][0]
    assert c.run(n)["ok"]

    def boom(*a, **k):
        raise ZeroDivisionError("KS_900100")
    monkeypatch.setattr(CC, name, boom)
    r = c.run(n)
    assert not r["ok"] and r["items"] == ["예외 ZeroDivisionError"]


def test_unknown_name_is_rejected():
    with pytest.raises(ValueError):
        clean("us").run("G1|원래|1999-01-04|종가")


def test_one_changed_pack_at_a_time(monkeypatch):
    real, alive, most = BD.build, [], []

    def build(raw, cut=None):
        gc.collect()
        most.append(sum(r() is not None for r in alive))
        p = real(raw, cut)
        alive.append(weakref.ref(p.o))
        return p
    monkeypatch.setattr(BD, "build", build)
    c = H.check(H.cut_raw("kr"), [FILL_DAY])
    for n in c.names():
        assert c.run(n)["ok"]
    assert len(most) == 1 + 2 * 5 + 2 + 1 + 2 and max(most) == 1                      # 새로 만들 때 살아 있는 것은 바탕 하나뿐


@MARKETS
def test_result_text_has_no_names_or_returns(monkeypatch, market):
    d = us(9) if market == "us" else kr(9)
    c = H.check(H.cut_raw(market), [d])
    rs = [c.run(n) for n in c.names()]
    wrap_build(monkeypatch, "build", old_ends)                                       # 어긋난 결과의 글자도 본다
    c = H.check(H.cut_raw(market), [d])
    rs += [c.run(n) for n in c.names()]
    assert any(r["ok"] for r in rs) and any(not r["ok"] for r in rs)
    text = json.dumps(rs, ensure_ascii=False)
    assert not [w for w in (*H.WORDS, "%", "연율", "수익률") if w in text]
    for r in rs:
        assert set(r) == {"name", "ok", "items", "counts", "min"} and isinstance(r["ok"], bool) and r["ok"] == (not r["items"])
        flat = [v for k, v in r["counts"].items() if not isinstance(v, dict)] + [v for d in (r["counts"]["자연"], r["counts"]["만듦"]) for v in d.values()]
        assert all(type(v) is int for v in flat)                                      # 건수뿐(소수는 걸린 분만)


def test_minutes_come_from_the_clock():
    now = iter([0.0, 90.0])
    c = H.check(H.cut_raw("us"), [us(9)], clock=lambda: next(now))
    assert c.run("G3|편입일")["min"] == 1.5


def test_does_not_import_gate_or_runner():
    src = inspect.getsource(CC)
    assert not [w for w in ("import bogates", "import borun", "bogates as", "borun as") if w in src]
    assert isinstance(CC.VERSION, int)


def test_earliest_window_that_holds_the_day():
    c = CC.Check({"market": "us"}, [(D("2003-01-02"), D("2005-12-30")), (D("2004-01-02"), D("2006-12-29"))])
    assert c.span(D("2004-06-01"))[0] == D("2003-01-02") and c.span(D("2005-12-30"))[0] == D("2004-01-02") and c.span(D("2006-12-29"))[1] == D("2006-12-29")
    assert c.span(D("2002-12-31")) is None and c.span(D("2007-01-03")) is None
