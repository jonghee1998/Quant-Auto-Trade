"""한국 보유 지수(Fable 확정 설계 #816, C3·C4): 계산 예 1~12·가지 경계·기준가와 주식수의 빈칸·미래 값 금지. 합성 시세·가짜 종목만, 인터넷·DB 없음."""
import numpy as np
import pandas as pd
import pytest
from bohelp import KR_IDX, KR_US_IDX, Bars, D, kr_raw

from quant.lab.track import bodata as BD

L0 = KR_IDX.get_loc(D("2012-06-12"))                       # 멈추기 전 마지막으로 거래된 날(달 가운데 — 후보 목록에 영향 없음)
BRANCHES = ("재개 ①", "재개 ②", "재개 ③", "재개 ④")


def halt(close, base=None):
    return ("halt", close, close if base is None else base)


def trade(close, base, open_=None, s=1.0):
    return ("trade", close, base, base if open_ is None else open_, s)


BLANK = ("blank",)


def event(px, steps):
    """L0까지 px로 평평하게 거래되다가 L0+1부터 steps대로 움직이고, 그 뒤는 마지막 종가로 평평한 종목 → (Bars, 마지막 단계의 날 번호)."""
    b = Bars(KR_IDX, px)
    n = len(KR_IDX)
    b.chg, b.ret, b.shares = np.zeros(n), np.zeros(n), np.full(n, 1000.0)
    i = L0
    for st in steps:
        i += 1
        if st[0] == "blank":
            b.drop(i)
            continue
        c, base = st[1], st[2]
        b.flat(i, c)
        b.chg[i], b.ret[i] = c - base, c / base - 1.0
        if st[0] == "halt":
            b.halt(i)
        else:
            o = st[3]
            b.bar(i, o=o, h=max(o, c), l=min(o, c))
            b.shares[i:] = b.shares[i] * st[4]
    return b, i


def build(b, cut=None, **kw):
    return BD.build(kr_raw({"900100": b, "900110": Bars(KR_IDX)}, **kw), cut)


def branches(pack):
    return tuple(pack.counts[k] for k in BRANCHES)


H = halt(100.0)
EXAMPLES = {                                               # 번호: (L0 종가, 단계, 재개일 지수, 재개 가지, 다른 건수)
    "1": (100.0, [H, trade(72.0, 60.0)], 0.72, 0, {}),
    "2": (1000.0, [halt(1000.0), trade(8000.0, 8000.0, s=0.1)], 0.80, 0, {}),
    "3": (1000.0, [halt(1000.0), trade(5000.0, 5000.0)], 0.50, 2, {}),
    "4": (1000.0, [halt(1000.0), trade(200.0, 200.0, s=5.0)], 1.00, 1, {"분할로 봄": 1}),
    "5": (100.0, [H, trade(20.0, 20.0, s=10.0)], 0.20, 0, {"남의 몫 신주로 봄": 1}),
    "6": (100.0, [H, trade(70.0, 70.0, s=1.2)], 0.70, 0, {"남의 몫 신주로 봄": 1}),
    "9": (100.0, [BLANK, BLANK, BLANK, trade(72.0, 60.0)], 0.72, 0, {"1~19일 구멍": 1}),
    "11": (100.0, [H, trade(125.0, 100.0, 130.0)], 1.25, 1, {}),
    "12": (100.0, [H, trade(150.0, 150.0)], 0.50, 2, {}),
    "기준가 100·시가 60·종가 72": (100.0, [H, trade(72.0, 100.0, 60.0)], 0.72, 1, {}),
}


@pytest.mark.parametrize("name", list(EXAMPLES))
def test_worked_examples_resume(name):
    px, steps, want, branch, more = EXAMPLES[name]
    b, t = event(px, steps)
    pack = build(b)
    assert pack.c[L0, 0] == pytest.approx(1.0) and pack.c[t, 0] == pytest.approx(want, rel=1e-3) == pack.mark_full[t, 0] == pack.mark_cut[t, 0]
    assert branches(pack) == tuple(int(k == branch) for k in range(4))
    named = {k: pack.counts[k] for k in ("분할로 봄", "남의 몫 신주로 봄", "1~19일 구멍", "모르는 기준가(평소)", "모르는 기준가(재개)", "주식수 모름", "등락률로 구한 기준가", "어긋난 기준가")}
    assert {k: v for k, v in named.items() if v} == more
    if name == "9":
        assert pack.mark_cut[L0 + 1:t, 0] == pytest.approx([0.5] * 3) and pack.mark_full[L0 + 1:t, 0] == pytest.approx([1.0] * 3)
    if name.startswith("기준가"):
        assert pack.o[t, 0] == pytest.approx(0.60)


def test_worked_examples_ordinary_and_halt_lines():
    b, t = event(10000.0, [trade(9180.0, 9000.0)])                                            # 예 7: 평소 날은 기준가가 앞 종가와 달라도 그대로 잇는다
    pack = build(b)
    assert pack.c[t, 0] == pytest.approx(1.02) and branches(pack) == (0, 0, 0, 0) and pack.counts["평소 날 기준가 ≠ 앞 종가"] == 1
    b, t = event(100.0, [halt(70.0, 100.0), halt(77.0, 70.0), trade(80.0, 77.0)])             # 예 8: 정지 줄의 오름은 세지 않고 내림만 센다
    pack = build(b)
    assert pack.mark_full[L0 + 1:t, 0] == pytest.approx([0.70, 0.70]) and pack.mark_cut[t - 1, 0] == pytest.approx(0.70)
    assert pack.c[t, 0] == pytest.approx(0.70 * 80 / 77) and round(pack.c[t, 0], 3) == 0.727 and branches(pack) == (0, 0, 0, 1)
    b, t = event(10000.0, [trade(9800.0, 10000.0)])                                           # 예 10a
    b.chg[t] = b.ret[t] = b.shares[t] = np.nan
    b.cap = np.where(np.arange(len(KR_IDX)) == t, np.nan, 1000.0)
    pack = build(b)
    assert pack.c[t, 0] == pytest.approx(0.98) and pack.counts["모르는 기준가(평소)"] == 1 and pack.counts["모르는 기준가(재개)"] == 0
    b, t = event(100.0, [H, trade(72.0, 60.0, 60.0)])                                         # 예 10b
    b.chg[t] = b.ret[t] = b.shares[t] = np.nan
    b.cap = np.where(np.arange(len(KR_IDX)) == t, np.nan, 1000.0)
    pack = build(b)
    assert pack.c[t, 0] == pytest.approx(0.72) and pack.o[t, 0] == pytest.approx(0.60) and branches(pack) == (1, 0, 0, 0)
    assert (pack.counts["모르는 기준가(평소)"], pack.counts["모르는 기준가(재개)"], pack.counts["주식수 모름"]) == (0, 1, 1)


def test_no_cut_build():
    for name, want in (("3", 1.00), ("12", 1.00), ("1", 0.72), ("5", 0.20), ("9", 0.72)):      # 깎기 0은 ③만 H로 바꾼다. 기준가로 실제 확인된 손실(①)은 그대로
        px, steps, *_ = EXAMPLES[name]
        b, t = event(px, steps)
        pack = build(b, 0)
        assert pack.c[t, 0] == pytest.approx(want), name
        np.testing.assert_array_equal(pack.mark_cut, pack.mark_full)
    b, t = event(100.0, [halt(70.0, 100.0), trade(150.0, 150.0)])                              # H = 0.70인 채 ③: min(H, 1 − 깎기)
    assert build(b).c[t, 0] == pytest.approx(0.50) and build(b, 0).c[t, 0] == pytest.approx(0.70) and build(b, 0.2).c[t, 0] == pytest.approx(0.70)


def test_branch_boundaries_are_inclusive():
    def run(first, base, **kw):
        b, t = event(100.0, [first, trade(base, base, **kw)])
        pack = build(b)
        return round(float(pack.c[t, 0]), 9), branches(pack).index(1)
    flat, fell = H, halt(70.0, 100.0)
    assert run(flat, 98.0) == (1.0, 1) and run(flat, 102.0) == (1.0, 1)                        # 정확히 0.98H·1.02H는 ②
    assert run(flat, 97.99) == (0.9799, 0) and run(flat, 102.01) == (0.5, 2)
    assert run(fell, 68.6) == (0.7, 1) and run(fell, 71.4) == (0.7, 1)
    assert run(fell, 68.59) == (0.6859, 0) and run(fell, 71.41) == (0.7, 3) and run(fell, 102.0) == (0.7, 3) and run(fell, 102.01) == (0.5, 2)
    assert run(flat, 100.0, s=1.02) == (1.0, 1)                                                # s가 정확히 1.02면 늘어난 것으로 보지 않는다
    b, t = event(100.0, [H, trade(100.0, 100.0, s=1.03)])                                      # 1.03이면 남의 몫 → k = p = 1
    pack = build(b)
    assert pack.c[t, 0] == pytest.approx(1.0) and branches(pack) == (0, 1, 0, 0) and pack.counts["남의 몫 신주로 봄"] == 1
    for p, n in ((98.0, 1), (102.0, 1), (97.9, 0), (102.1, 0)):                                # k가 정확히 0.98·1.02면 분할
        b, t = event(100.0, [H, trade(p / 2, p / 2, s=2.0)])
        pack = build(b)
        assert (pack.counts["분할로 봄"], pack.counts["남의 몫 신주로 봄"]) == (n, 1 - n), p


def test_adjusted_open_ignores_todays_close():
    for steps in ([H], [], [BLANK], [halt(70.0, 100.0)]):                                       # 재개일·평소 날·구멍 뒤
        got = []
        for close in (72.0, 60.5, 90.0):
            b, t = event(100.0, [*steps, trade(close, 60.0, 61.0)])
            got.append(build(b))
        for p in got[1:]:
            assert p.o[t, 0] == pytest.approx(got[0].o[t, 0], rel=1e-12) and p.c[t, 0] != pytest.approx(got[0].c[t, 0])
            assert p.limit_open[t, 0] == got[0].limit_open[t, 0]


def test_resume_day_never_changes_earlier_days():
    b, t = event(100.0, [halt(70.0, 100.0), BLANK, trade(150.0, 150.0)])
    base = build(b)
    others = [event(100.0, [halt(70.0, 100.0), BLANK, trade(20.0, 20.0, s=10.0)])[0], event(100.0, [halt(70.0, 100.0), BLANK, trade(70.0, 70.0)])[0],
              event(100.0, [halt(70.0, 100.0), BLANK, BLANK, trade(150.0, 150.0)])[0], event(100.0, [halt(70.0, 100.0), BLANK])[0].cut(t)]
    for x in others:
        p = build(x)
        for k in ("c", "o", "mark_full", "mark_cut", "off", "blank", "dead"):
            np.testing.assert_array_equal(getattr(p, k)[:t], getattr(base, k)[:t], err_msg=k)
        assert p.mark_full[t, 0] != base.mark_full[t, 0]


def test_prefix_is_never_rewritten():
    """정지·구멍·빈 기준가·분할이 마구 섞인 자료: 어느 날 뒤 줄을 모두 지워도 그날까지의 표가 같고, 지수는 유한한 양수이며, 멈춘 동안의 값(H)보다 높게 다시 시작하지 않는다."""
    rng, bars = np.random.default_rng(816), {}
    n = len(KR_IDX)
    for j in range(12):
        b = Bars(KR_IDX)
        b.c = np.round(1000 * np.cumprod(1 + rng.normal(0, 0.03, n)), 2) * np.where(np.cumsum(rng.random(n) < 0.004) % 2, 0.2, 1.0)
        b.o, b.h, b.l = b.c * 1.001, b.c * 1.01, b.c * 0.99
        base = np.r_[b.c[0], b.c[:-1]] * np.where(rng.random(n) < 0.02, rng.uniform(0.3, 3.0, n), 1.0)
        b.chg, b.ret = b.c - base, b.c / base - 1.0
        b.chg[rng.random(n) < 0.05] = np.nan
        b.ret[rng.random(n) < 0.05] = np.nan
        b.chg[rng.random(n) < 0.01] = 1e18                                                     # 기준가가 0 이하 → 모름
        b.shares = 1000.0 * np.where(np.cumsum(rng.random(n) < 0.01) % 2, 5.0, 1.0)
        b.shares[rng.random(n) < 0.05] = np.nan
        i = 60
        while i < n - 40:
            k, mix = int(rng.integers(1, 30)), rng.choice([0.6, 0.6, 1.0, 0.0])
            for d in range(i, i + k):
                b.halt(d) if rng.random() < mix else b.drop(d)
            i += k + int(rng.integers(5, 80))
        bars[f"9{j:04d}0"] = b
    raw = kr_raw(bars)
    full = BD.build(raw)
    assert sum(branches(full)) > 50 and all(x > 0 for x in branches(full)) and full.dead.any()
    seen = np.isfinite(full.mark_full)
    assert (full.mark_full[seen] > 0).all() and (full.mark_cut[seen] <= full.mark_full[seen]).all() and np.isfinite(full.c[full.traded]).all()
    px = raw["kr_px"].set_index(["date", "code"])
    checked = 0
    for t, j in zip(*np.nonzero(full.traded[1:] & (full.off[:-1] > 0) & ~full.dead[1:])):
        row = px.loc[(KR_IDX[t + 1], full.codes[j])]
        base = max([b for b in (row["close"] - row["chg"], row["close"] / (1 + row["ret"])) if np.isfinite(b) and b > 0], default=np.nan)
        if np.isfinite(base):
            assert full.c[t + 1, j] / row["close"] * base <= full.mark_full[t, j] * (1 + 1e-3)
            checked += 1
    assert checked > 50
    line = raw["kr_px"].pivot(index="date", columns="code", values="close").reindex(KR_IDX)[full.codes].notna().to_numpy()
    ends = [int(np.flatnonzero(~x[:-1, j] & full.traded[1:, j])[1]) for j, x in ((0, line), (1, full.traded), (2, line), (3, full.traded))]      # 다시 거래되기 바로 앞날들: 내일 줄이 돌아온다는 것을 미리 쓰면 달라진다
    for t in (200, 333, 480, 701, *ends):
        cut = BD.build({**raw, "kr_px": raw["kr_px"][raw["kr_px"]["date"] <= KR_IDX[t]]})
        at = [full.codes.index(c) for c in cut.codes]
        assert len(at) >= 10
        for k in ("o", "h", "l", "c", "turn", "traded", "live", "open_ok", "limit_open", "limit_up_open", "blank", "off", "dead", "mark_full", "mark_cut", "cand"):
            np.testing.assert_array_equal(getattr(cut, k)[:t + 1], getattr(full, k)[:t + 1][:, at], err_msg=k)
        d = full.rets.index <= KR_IDX[t]
        pd.testing.assert_frame_equal(cut.rets[d], full.rets.loc[d, cut.rets.columns])


def test_base_price_sources():
    def run(chg, ret, close=72.0):
        b, t = event(100.0, [H, trade(close, 60.0, 55.0)])
        b.chg[t], b.ret[t] = chg, ret
        pack = build(b)
        n = pack.counts
        return round(float(pack.c[t, 0]), 4), (n["등락률로 구한 기준가"], n["어긋난 기준가"], n["모르는 기준가(재개)"])
    assert run(12.0, 0.2) == (0.72, (0, 0, 0)) and run(12.0, np.nan) == (0.72, (0, 0, 0))
    assert run(np.nan, 0.2) == (0.72, (1, 0, 0)) and run(80.0, 0.2) == (0.72, (1, 0, 0))         # chg로 구한 기준가가 0 이하면 빈 것
    assert run(12.0, 0.2001) == (0.72, (0, 0, 0))                                               # 0.1% 안의 차이는 끝자리 → chg 쪽
    assert run(np.nan, np.nan) == (0.72, (0, 0, 1))                                             # 시가 55 → k = 0.55, 0.55 × 72 ÷ 55
    assert run(np.nan, -1.0) == (0.72, (0, 0, 1))
    # 어긋나면 큰 쪽(수익이 낮은 쪽): 기준가 60과 90 → 90, 평소 날에서 값으로 확인
    for chg, ret in ((12.0, 72 / 90 - 1), (72.0 - 90.0, 0.2)):
        b, t = event(100.0, [trade(72.0, 60.0)])
        b.chg[t], b.ret[t] = chg, ret
        pack = build(b)
        assert pack.c[t, 0] == pytest.approx(72 / 90) and pack.counts["어긋난 기준가"] == 1
    b, t = event(100.0, [halt(80.0, 100.0), trade(40.0, 40.0, 0.0)])                             # 재개일에 시가도 없으면 그날 종가
    b.chg[t] = b.ret[t] = np.nan
    pack = build(b)
    assert pack.c[t, 0] == pytest.approx(0.40) and not pack.open_ok[t, 0] and pack.counts["모르는 기준가(재개)"] == 1
    b, t = event(100.0, [halt(80.0, 100.0), halt(60.0, 80.0)])                                   # 정지 줄은 앞 줄(정지 줄 포함) 종가
    b.chg[t] = b.ret[t] = np.nan
    pack = build(b)
    assert pack.mark_full[t, 0] == pytest.approx(0.60) and pack.counts["모르는 기준가(평소)"] == 1


def test_share_count_fallbacks():
    def run(tweak):
        b, t = event(1000.0, [halt(1000.0), trade(200.0, 200.0, s=5.0)])
        b.cap = b.shares * b.c                                                                  # 그날 줄의 원래 시총
        tweak(b, t)
        pack = build(b)
        return round(float(pack.c[t, 0]), 6), pack.counts["주식수 모름"]
    assert run(lambda b, t: None) == (1.0, 0)

    def put(name, i, v):
        def tw(b, t):
            getattr(b, name)[L0 if i == "L0" else t] = v
        return tw
    both = lambda *fs: (lambda b, t: [f(b, t) for f in fs])  # noqa: E731
    for i in ("L0", "t"):
        for blank in (np.nan, 0.0):
            assert run(put("shares", i, blank)) == (1.0, 0)                                     # 시총 ÷ 종가로
            assert run(both(put("shares", i, blank), put("cap", i, blank))) == (0.2, 1)         # 둘 다 모르면 s = 1 → 앞 날 시총을 채운 값은 쓰지 않는다


def test_first_line_halted_is_the_base():
    b, t = event(100.0, [halt(100.0), trade(130.0, 125.0)])
    b.row[:L0 + 1] = False                                                                      # 첫 줄이 정지 줄 → 그날이 L0, 다음 거래일은 평소 날
    pack = build(b)
    assert pack.c[L0 + 1, 0] == pack.mark_full[L0 + 1, 0] == 1.0 and pack.off[L0 + 1, 0] == 0 and not pack.blank[:L0 + 1, 0].any()
    assert pack.c[t, 0] == pytest.approx(130 / 125) and branches(pack) == (0, 0, 0, 0) and np.isnan(pack.mark_full[L0, 0])
    b, t = event(100.0, [halt(100.0), halt(100.0), trade(150.0, 150.0)])
    b.row[:L0 + 1] = False
    pack = build(b)
    assert pack.off[t - 1, 0] == 1 and pack.c[t, 0] == pytest.approx(0.50) and branches(pack) == (0, 0, 1, 0)


def test_open_limit_uses_base_price():
    def run(open_, base, first=None):
        b, t = event(100.0, [*([first] if first else []), trade(base, base, open_)])
        pack = build(b)
        return bool(pack.limit_open[t, 0]), bool(pack.limit_up_open[t, 0]), pack.counts["시가 하한가"]
    assert run(85.4, 100.0) == (True, False, 1) and run(85.6, 100.0) == (False, False, 0) and run(114.6, 100.0) == (False, True, 0)
    assert run(51.0, 60.0, H) == (True, False, 1) and run(52.0, 60.0, H) == (False, False, 0)   # 재개일도 앞 종가(100)가 아니라 기준가(60) 대비
    b, t = event(100.0, [H])
    assert not build(b).limit_open.any()                                                        # 정지 줄의 시가 0은 하한가가 아님
    days = pd.bdate_range("2014-01-02", "2015-12-30")
    x = Bars(days)
    old, new = days.get_loc(D("2015-06-12")), days.get_loc(D("2015-06-15"))
    x.bar(old, o=96 * 0.80, l=70.0).bar(new, o=96 * 0.80, l=60.0).bar(new + 1, o=96 * 0.70, l=60.0)
    pack = BD.build(kr_raw({"900100": x}, idx=KR_US_IDX.union(days)))
    assert list(np.flatnonzero(pack.limit_open[:, 0])) == [old, new + 1]                        # −20%는 15% 제도에서만 하한가
    assert not BD.build(_us()).limit_open.any() and not BD.build(_us()).limit_up_open.any()


def _us():
    from bohelp import US_IDX, us_raw
    return us_raw({"TEST01": Bars(US_IDX).bar(500, o=10.0, l=10.0).bar(600, o=200.0, h=200.0)})


def test_share_change_after_resume_is_only_counted():
    for lag, factor, n in ((20, 1.2, 1), (21, 1.2, 0), (5, 1.09, 0), (3, 0.5, 1)):
        b, t = event(100.0, [H, trade(100.0, 100.0)])
        pack0 = build(b)
        b.shares[t + lag:] *= factor
        pack = build(b)
        assert pack.counts["재개 뒤 주식수 바뀜"] == n, (lag, factor)
        np.testing.assert_array_equal(pack.c, pack0.c)
