"""추세선 돌파 신호·체결 규칙(Fable 설계 #808 Step 1): 고점·하락선·신호·상승선·건너뜀·장중 체결. 합성 시세·가짜 종목만, 인터넷·DB 없음."""
import re
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from bohelp import US_END, US_IDX, US_START, ZERO, Bars, arrays, post_bars, us_raw

from quant.lab.track import bodata as BD
from quant.lab.track import breakout as BO
from quant.lab.track import daybook as DB

ROOT = Path(__file__).resolve().parents[1]
IDX = US_IDX
S = IDX.get_loc(US_START) + 60             # 신호일(구간 안, 앞에 거래된 날 252개 넘음)


def table(b, **kw):
    return BO.table(arrays(b), **kw)


def hits(b, j=0, **kw):
    return list(np.flatnonzero(table(b, **kw).hit[:, j]))


# ---------------------------------------------------------------- 게시물 재현

def test_post_shape_replay_135():
    pack = BD.build_us(us_raw({"TEST01": post_bars(IDX, S)}))
    tab = BO.table(pack.arrays())
    assert list(np.flatnonzero(tab.hit[:, 0])) == [S]
    res = DB.run_days(pack, tab, US_START, US_END, BO.PLATES["P"], costs=ZERO)
    fills = [(f["date"], f["side"], round(f["price"], 6), f["why"]) for f in res["fills"] if f["asset"] == "US_TEST01"]
    assert fills == [(IDX[S + 1], "buy", 100.0, "매수"), (IDX[S + 11], "sell", 110.0, "목표"), (IDX[S + 27], "sell", 117.0, "추세선")]
    t, = res["trades"]
    assert (t["signal"], t["buy"], t["target"], t["sell"]) == (IDX[S], IDX[S + 1], IDX[S + 11], IDX[S + 27])      # 체결 날짜 4개
    assert t["R"] == pytest.approx(5.0) and t["pnl_r"] * t["R"] / 100.0 == pytest.approx(0.135, abs=0.001)          # 비용 전 +13.5%
    assert t["days"] == 26
    far = DB.run_days(pack, tab, US_START, US_END, replace(BO.PLATES["P"], target=50.0), costs=ZERO)
    assert [f["why"] for f in far["fills"] if f["side"] == "sell" and f["asset"] != "SPX"] == ["구간 끝"]              # 목표에 닿기 전에는 상승 추세선으로 팔지 않는다


# ---------------------------------------------------------------- 확정 시차·미래 데이터

KEYS = ("hit", "down", "up", "peak", "trough", "ratio", "high252", "count")


def shaken_differs(s, t) -> bool:
    """t 뒤의 시가·고가·저가·종가·거래량·배율을 모두 바꿨을 때 t까지의 표가 하나라도 달라지면 True."""
    b = post_bars(IDX, s)
    base = table(b)
    rng = np.random.default_rng(7)
    w = post_bars(IDX, s)
    n = len(IDX) - t - 1
    mid = rng.uniform(50, 200, n)
    w.o[t + 1:], w.c[t + 1:] = mid, mid * rng.uniform(0.97, 1.03, n)
    w.h[t + 1:] = np.maximum(w.o, w.c)[t + 1:] * rng.uniform(1.0, 1.05, n)
    w.l[t + 1:] = np.minimum(w.o, w.c)[t + 1:] * rng.uniform(0.95, 1.0, n)
    w.v[t + 1:] = rng.uniform(1, 1e5, n)
    w.f[t + 1:] = rng.uniform(0.2, 3.0, n)
    other = table(w)
    return any(not np.array_equal(getattr(base, k)[:t + 1], getattr(other, k)[:t + 1], equal_nan=True) for k in KEYS)


DAYS = {"고점 직후": S - 14, "확정 하루 전": S - 11, "확정일": S - 10, "돌파 전날": S - 1, "돌파일": S, "목표일": S + 11, "이탈일": S + 26, "저점 확정 하루 전": S + 22}


def test_confirm_lag_no_future():
    for name, t in DAYS.items():
        assert not shaken_differs(S, t), name
    tab = table(post_bars(IDX, S))
    p2 = S - 15
    assert tab.peak[p2 + 4, 0] == S - 25 and np.isnan(tab.down[p2 + 4, 0])          # 확정 하루 전: 그 고점은 아직 안 쓰임(앞 고점 하나뿐이라 선 없음)
    assert tab.peak[p2 + 5, 0] == p2 and tab.down[p2 + 5, 0] == pytest.approx(103.0)   # 확정일부터 선이 생김: 106 − 0.6 × 5
    assert tab.trough[S + 4, 0] != S and tab.trough[S + 5, 0] == S


def test_leaky_confirm_is_caught(monkeypatch):
    monkeypatch.setattr(BO, "confirm_day", lambda i, n: i)                      # 고점을 그날 바로 쓰는 틀린 함수
    assert any(shaken_differs(S, t) for t in DAYS.values())
    assert shaken_differs(S, DAYS["고점 직후"])


# ---------------------------------------------------------------- 경계

def test_peak_ties_halts_and_broken_days():
    base = table(Bars(IDX).plant(S))
    assert base.hit[S, 0]
    for off in (-5, -1, 1, 5):
        assert not hits(Bars(IDX).plant(S).bar(S - 15 + off, h=106.0)), off     # 같은 고가 → 고점 아님
        assert not hits(Bars(IDX).plant(S).bar(S - 15 + off, v=0.0)), off       # 11일 안 거래 없는 날
        assert not hits(Bars(IDX).plant(S).drop(S - 15 + off)), off             # 줄이 없는 날
        assert not hits(Bars(IDX).plant(S).bar(S - 15 + off, h=95.0)), off      # 깨진 날(고가 < 종가)
        assert not hits(Bars(IDX).plant(S).bar(S - 15 + off, l=97.0)), off      # 깨진 날(저가 > 시가·종가)
        assert not hits(Bars(IDX).plant(S).bar(S - 15 + off, o=np.nan)), off
        assert not hits(Bars(IDX).plant(S).bar(S - 15 + off, l=0.0)), off
        assert not hits(Bars(IDX).plant(S).bar(S - 15 + off, h=np.inf)), off
    assert hits(Bars(IDX).plant(S).bar(S - 21, h=106.0)) == [S]                 # 6일 밖의 같은 고가는 상관없다
    low = Bars(IDX).plant(S)
    assert table(low).trough[S + 5, 0] == S
    assert table(low.bar(S + 3, l=95.0)).trough[S + 5, 0] != S                  # 저점도 같으면 아님


def line_bars(gap, life, *, h1=112.0, h2=106.0, close=None):
    """고점 간격 gap, 둘째 고점 뒤 life일째에 처음 선을 넘는 시세(그 전 종가는 선 아래)."""
    b = Bars(IDX, 96.0)
    slope = (h2 - h1) / gap
    p2 = S - life
    b.h[p2 - gap], b.h[p2] = h1, h2
    for i in range(p2 + 1, S):                                                  # 선보다 3 아래를 따라 내려감
        b.bar(i, *(4 * [min(96.0, h2 + slope * (i - p2) - 3.0)]))
    line = h2 + slope * life
    b.flat(S + 1, line + 3)
    b.bar(S, o=line - 2, l=line - 3, c=line + 2, h=line + 2.5, v=3000.0)
    return b


def test_line_gap_120_and_life_60():
    assert hits(line_bars(120, 30)) == [S] and hits(line_bars(121, 30)) == []
    assert hits(line_bars(30, 60)) == [S] and hits(line_bars(30, 61)) == []
    halted = line_bars(120, 30)
    halted = halted.halt(S - 30 - 60)                                           # 가운데 거래정지 하루 → 거래된 날 수로 119
    assert hits(halted) == [S]
    g = line_bars(121, 30)
    g.halt(S - 30 - 60)                                                         # 달력으로 121, 거래된 날 수로 120
    assert hits(g) == [S]
    ghost = line_bars(120, 40).halt(S - 25)
    ghost.c[S - 25] = 200.0                                                     # 거래 없는 날의 종가가 선 위여도 넘은 것이 아님
    assert hits(ghost) == [S]
    assert hits(line_bars(30, 30, h1=106.0, h2=106.0)) == []                    # 고가가 낮아지지 않으면 선 없음
    assert hits(line_bars(30, 30, h1=105.0, h2=106.0)) == []


def test_line_dies_on_first_cross():
    early = Bars(IDX).plant(S)
    early.bar(S - 13, o=96, l=96, c=105.0, h=105.5)                             # p2+2: 확정 전에 종가가 선(104.8) 위 → 선 끝
    assert hits(early) == []
    touch = Bars(IDX).plant(S)
    touch.bar(S - 13, o=96, l=96, c=104.8, h=105.5)                             # 종가 = 선은 넘은 것이 아니다
    assert hits(touch) == [S]
    weak = Bars(IDX).plant(S)
    weak.bar(S - 3, o=96, l=95.5, c=99.5, h=99.8)                               # 거래대금이 모자란 날 처음 넘음(선 98.8) → 뒤에 다시 신호 없음
    assert hits(weak) == []
    onconf = line_bars(10, 5)
    assert hits(onconf) == [S]                                                  # 확정일(p2+5) 당일에 처음 넘으면 신호
    early = line_bars(10, 4).bar(S, h=105.7).bar(S + 1, o=101.0, l=100.0, c=105.0, h=105.5, v=9000.0).flat(S + 2, 104.0)
    t = table(early)
    assert t.peak[S + 1, 0] == S - 4 and not t.hit.any()                        # 확정 하루 전에 넘으면 확정일에 다른 조건이 다 맞아도 신호 없음


def test_min_252_traded_days():
    for skip, want in ((S + 1 - 252, [S]), (S + 1 - 251, [])):
        b = Bars(IDX).plant(S)
        b.row[:skip] = False                                                    # 신호일이 252번째 / 251번째 거래된 날
        assert hits(b) == want
        assert table(b).count[S, 0] == S + 1 - skip
    b = Bars(IDX).plant(S)
    b.row[:S + 1 - 252] = False
    b.halt(S - 100)                                                             # 달력 252일이지만 거래된 날은 251
    assert hits(b) == []


def test_volume_window_needs_20_traded_days():
    assert hits(Bars(IDX).plant(S)) == [S] and hits(Bars(IDX).plant(S).halt(S - 5)) == []      # 고점 창 밖, 앞 20일 안의 하루 정지
    assert hits(line_bars(30, 30).halt(S - 20)) == []                           # 앞 20일의 첫날
    assert hits(line_bars(30, 30).halt(S - 21)) == [S]                          # 21일 앞의 정지는 상관없다


def test_each_condition_blocks_signal():
    ok = lambda **kw: Bars(IDX).plant(S, **kw)  # noqa: E731
    assert hits(ok()) == [S]
    assert hits(ok(close=97.0)) == []                                           # ① 종가 = 선
    assert hits(ok().bar(S, o=99.0)) == [] and hits(ok().bar(S, o=99.2)) == []  # ② 종가 = 시가, 종가 < 시가
    assert hits(ok(vol=1.5 * 96.0 / 99.0)) == []                                # ③ 거래대금이 정확히 1.5배(넘지 않음)
    assert hits(ok(vol=1.52 * 96.0 / 99.0)) == [S]
    assert hits(ok(vol=2.0), mult=3.0) == [] and hits(ok(vol=1.2), mult=1.0) == [S]     # 이웃(배수)도 같은 함수
    assert hits(ok().bar(S - 1, c=0.0)) == []                                   # 전날 종가를 모르면 처음 넘은 날이라 할 수 없다
    broken = ok()
    broken.h[S] = 98.0                                                          # 신호일이 깨진 날
    assert hits(broken) == []
    for n in (3, 10):
        assert hits(ok(), n=n) == ([S] if n == 3 else [])                       # 앞뒤 10일: 고점 간격이 10일이라 고점이 안 됨


def test_scale_constant_and_split_invariance():
    ref = post_bars(IDX, S)
    want = table(ref)
    k = table_after(ref, lambda b: b.f.__imul__(0.37))
    split_at = S - 8                                                            # 고점과 신호 사이에 2대 1 분할

    def split(b):
        for a in (b.o, b.h, b.l, b.c):
            a[split_at:] /= 2.0
        b.v[split_at:] *= 2.0
        b.f[:split_at] *= 0.5
    sp = table_after(ref, split)
    for got in (k, sp):
        assert np.array_equal(got[0].hit, want.hit)
        assert got[1] == pytest.approx(widths(arrays(ref), want))
        assert got[2] == skips(arrays(ref), want)
    edge = Bars(IDX).plant(S, close=100.0).flat(S + 1, 103.0)                   # 시가가 정확히 +3%: 배율을 곱해도 판단이 같다
    e = arrays(edge)
    for f in (1.0, 0.37, 1e-6, 1e6):
        assert BO.skip_reason(e["o"][S + 1, 0] * f, e["c"][S, 0] * f, 95.0 * f, True) is None


def table_after(ref, change):
    b = post_bars(IDX, S)
    change(b)
    a = arrays(b)
    t = BO.table(a)
    return t, widths(a, t), skips(a, t)


def widths(a, t):
    i = np.flatnonzero(t.hit[:, 0])
    return list((a["o"][i + 1, 0] - a["l"][i, 0]) / a["o"][i + 1, 0])


def skips(a, t):
    return [BO.skip_reason(a["o"][i + 1, 0], a["c"][i, 0], a["l"][i, 0], True) for i in np.flatnonzero(t.hit[:, 0])]


# ---------------------------------------------------------------- 체결 규칙

@pytest.mark.parametrize("bar,want", [
    ((100, 111, 94, 100), ("손절", 95.0, "장중")),              # 둘 다 닿음 → 손절선에 전량
    ((94, 111, 90, 100), ("손절", 94.0, "시가")),               # 시가가 손절선 아래
    ((95, 100, 93, 97), ("손절", 95.0, "시가")),                # 시가 = 손절선
    ((112, 115, 109, 113), ("목표", 112.0, "시가")),            # 시가가 목표 위
    ((112, 115, 95, 113), ("손절", 95.0, "장중")),              # 시가는 목표 위인데 저가가 손절선 이하
    ((100, 110, 96, 108), ("목표", 110.0, "장중")),             # 고가 = 목표
    ((100, 105, 95, 100), ("손절", 95.0, "장중")),              # 저가 = 손절선
    ((100, 109.9, 95.1, 100), None)])
def test_fill_rules(bar, want):
    o, h, lo, _ = map(float, bar)
    assert BO.day_fill(o, h, lo, 95.0, 110.0) == want
    if want is None or want[0] == "목표":
        assert BO.day_fill(o, h, lo, 95.0, None) is None        # 목표가 없는 판(목표에 이미 닿은 뒤)


def test_skip_rules_boundaries():
    f = BO.skip_reason
    assert f(103.0, 100.0, 98.0, True) is None and f(103.01, 100.0, 98.0, True) == "시가 갭"
    assert f(100.0, 100.0, 92.0, True) is None and f(100.0, 100.0, 91.9, True) == "손절폭"
    assert f(95.0, 97.0, 95.0, True) == "시가가 손절선 이하" and f(94.0, 97.0, 95.0, True) == "시가가 손절선 이하"
    assert f(100.0, 100.0, 95.0, False) == "거래 없음"
    cases = {"없음": dict(open_=100.0), "시가 갭": dict(open_=102.5), "시가가 손절선 이하": dict(open_=95.0), "손절폭": dict(low=91.0), "거래 없음": dict(vol=0.0)}
    for want, kw in cases.items():                               # 장부에서도 이유별 건수로 센다
        b = Bars(IDX).plant(S, low=kw.get("low", 95.0))
        b.bar(S + 1, o=kw.get("open_"), h=103.0, l=min(100.0, kw.get("open_", 100.0)), v=kw.get("vol"))
        pack = BD.build_us(us_raw({"TEST01": b}))
        res = DB.run_days(pack, BO.table(pack.arrays()), US_START, US_END, BO.PLATES["P"], costs=ZERO)
        assert len(res["trades"]) == (1 if want == "없음" else 0), want
        assert {k: v for k, v in res["skips"].items() if v} == ({} if want == "없음" else {want: 1})


def test_target_day_stop_moves_next_day():
    def run(edit, plate="P"):
        b = Bars(IDX).plant(S)
        edit(b)
        pack = BD.build_us(us_raw({"TEST01": b}))
        res = DB.run_days(pack, BO.table(pack.arrays()), US_START, US_END, BO.PLATES[plate], costs=ZERO)
        return [(IDX.get_loc(f["date"]) - S, f["price"], f["why"]) for f in res["fills"] if f["asset"] != "SPX" and f["side"] == "sell"]
    hit = lambda b: b.flat(S + 3, 108.0).bar(S + 2, o=100.0, h=110.0, l=97.0, c=108.0)  # noqa: E731  목표 날 저가 97 < 매수가 100
    got = run(hit)
    assert got[0][:3] == (2, pytest.approx(110.0), "목표") and got[1][2] == "구간 끝"             # 그날은 매수가 손절선을 쓰지 않음
    got = run(lambda b: hit(b).bar(S + 3, o=108.0, h=108.0, l=99.0, c=105.0))
    assert got[1] == (3, pytest.approx(100.0), "손절")                                            # 다음 날부터는 매수가에 손절
    assert run(lambda b: b.bar(S + 1, l=94.0))[0] == (1, pytest.approx(95.0), "손절")            # 매수 당일 손절
    both = run(lambda b: b.bar(S + 2, h=111.0, l=94.0))
    assert both == [(2, pytest.approx(95.0), "손절")]                                             # 같은 날 둘 다 → 손절선에 전량
    assert run(lambda b: b.bar(S + 2, o=112.0, h=113.0, l=95.0, c=108.0)) == [(2, pytest.approx(95.0), "손절")]
    assert run(lambda b: b.flat(S + 3, 113.0).bar(S + 2, o=112.0, h=113.0, l=111.0, c=113.0), "PB") == [(2, pytest.approx(112.0), "목표")]


def test_rising_line_rules():
    tab = table(post_bars(IDX, S))
    e = S + 1
    assert np.isnan(tab.up[e + 11, 0])                                          # 저점이 하나뿐이면 선 없음
    assert tab.up[e + 12, 0] == pytest.approx(101.5 + 6.5 / 8 * 5)              # 매수 전 저점(95)도 쓴다
    assert tab.up[e + 22, 0] == pytest.approx(108 + 0.65 * 5) and tab.up[e + 25, 0] == pytest.approx(113.2)
    fall = post_bars(IDX, S).bar(e + 17, l=101.5)                               # 오르는 순서가 아니면(같음) 선 없음
    assert np.isnan(table(fall).up[e + 22, 0])
    far = Bars(IDX)
    far.bar(100, l=80.0).bar(700, l=90.0)                                       # 상승선에는 간격·유효 기간 제한이 없다
    assert table(far).up[900, 0] == pytest.approx(90 + 10 / 600 * 200)


def test_leader_scores_use_latest_signal():
    b = Bars(IDX).plant(S)
    c = Bars(IDX).plant(S).flat(S + 10, 98.0)                                   # 결정일 종가 98 < 신호일 종가 99
    a = arrays([b, c])
    t = BO.table(a)
    top = max(112.0, 100.0)
    assert BO.leader_scores(t, a["c"], t.hit, S + 40, [0, 1]) == {0: pytest.approx(100.0 / top)}
    assert BO.leader_scores(t, a["c"], t.hit, S + 62, [0]) != {} and BO.leader_scores(t, a["c"], t.hit, S + 63, [0]) == {}      # 63거래일(당일 포함) 안
    sig = t.hit.copy()
    sig[S + 20, 1] = True                                                       # 더 가까운 신호(그날 종가 98)가 기준이 된다
    assert set(BO.leader_scores(t, a["c"], sig, S + 40, [0, 1])) == {0, 1}
    assert BO.leader_scores(t, a["c"], t.hit, S + 40, []) == {}


def test_high252_uses_close_on_broken_day():
    t = table(Bars(IDX).bar(S - 100, c=150.0))                                  # 고가 96 < 종가 150인 깨진 날: 문턱이 낮아지지 않게 종가를 쓴다
    assert t.high252[S, 0] == 150.0 and t.high252[S + 151, 0] == 150.0 and t.high252[S + 152, 0] == 96.0
    assert np.isnan(t.high252[250, 0]) and t.high252[251, 0] == 96.0


def test_short_or_empty_arrays():
    for n in (0, 1, 5, 11, 30):
        t = table(Bars(IDX[:n]))
        assert t.hit.shape == (n, 1) and not t.hit.any() and np.isnan(t.up).all()
    none = BO.table({k: np.zeros((40, 0)) for k in ("o", "h", "l", "c", "turn")} | {"traded": np.zeros((40, 0), bool)})
    assert none.hit.shape == (40, 0)
    gone = Bars(IDX)
    gone.row[:] = False
    assert not hits(gone)


# ---------------------------------------------------------------- 문서(결과 보기 전 고정)

def test_docs_keep_the_fixed_design():
    doc = (ROOT / "docs/LAB_FORECAST.md").read_text(encoding="utf-8")
    prev, head = "## 통합 바구니 규칙 판 5개(Fable 설계 #701", "## 추세선 돌파 규칙 판 TK_RULE_10·11(Fable 설계 #808, 결과 보기 전 고정)"
    heads = re.findall(r"^## .*$", doc, re.M)
    k = heads.index(head)
    assert heads[k - 1].startswith(prev)
    sec = doc[doc.index(head):]
    sec = sec[:sec.find("\n## ", 5)]
    for i in range(1, 11):
        assert re.search(rf"^{i}\. \*\*", sec, re.M), f"규칙 {i}"
    for p in ("P", "PA", "PB", "H", "S(대표)", "W_M", "W_Q"):
        assert re.search(rf"^\| {re.escape(p)} \|", sec, re.M), p
    for mark in "가나다라마바사아자차카타파하":
        assert f"- ({mark}) " in sec, mark
    for s in ("TK_RULE_10", "TK_RULE_11", "2003~2020", "2011~2022", "장부 14줄", "1.0·3.0", "3·10일", "1R·3R", "현금 판", "비용 2배", "그날 종가로", "환전 넣은 판",
              "상장폐지 −100% 판은 없앴다", "게시물 크기 판", "후보 고루 들기", "무작위 맞수", "200개", "bench_window_harvest", "90분위", "보류", "사람 결정", "주문 없는 실시간 기록 후보"):
        assert s in sec, s
    assert "국내 상장 ETF 갈아타기" not in sec
    res = (ROOT / "docs/LAB_RESULTS.md").read_text(encoding="utf-8")
    assert "추세선 돌파 TK_RULE_10·11 — 첫 확인 실행(2026-12-25)은 미래 정보 오류로 무효, 숫자는 아무도 안 봄, 고친 뒤 한 번 더 잼(장부 28줄로 셈)" in res
    assert max(int(x) for x in re.findall(r"누적 시도 (\d+)", res)) == 678
    lab = (ROOT / "docs/LAB.md").read_text(encoding="utf-8")
    part = lab[lab.index("### 규칙 8 보강: 추세선 돌파 장부(#808 Step 1)"):]
    assert "no_fx" in part and "배당세 → 시가" in part
    src = (ROOT / "docs/DATA_SOURCES.md").read_text(encoding="utf-8")
    assert "dl/prices" in src and "dl/members.csv" in src and "추세선 돌파" in src
    assert "추세선 돌파(#808" in (ROOT / "docs/PM_HANDOFF.md").read_text(encoding="utf-8")


def test_plate_constants_match_design():
    p = BO.PLATES
    assert (p["P"].n, p["P"].mult, p["P"].target, p["P"].sell, p["P"].near, p["P"].gate) == (5, 1.5, 2.0, 0.5, None, False)
    assert p["PA"].sell == 0.0 and p["PB"].sell == 1.0 and p["H"].near == 0.85 and p["S"].gate is True and p["S"].near == 0.85 and p["S"].sell == 0.0
    assert (BO.LINE_GAP, BO.LINE_LIFE, BO.VOL_DAYS, BO.MIN_DAYS, BO.HIGH_DAYS, BO.GAP_MAX, BO.WIDTH_MAX, BO.LEADER_DAYS) == (120, 60, 20, 252, 252, 0.03, 0.08, 63)
    assert (DB.SLOTS, DB.STAKE, DB.CAP) == (10, 0.05, 0.5)
    assert pd.Timestamp("2022-12-31") == BD.US_LAST
