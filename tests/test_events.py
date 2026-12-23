"""지표 '주요 사건' 후보 날짜(quant/events.py). 합성 시세만 쓴다."""
import json

import numpy as np
import pandas as pd

from quant import detail as DT
from quant import events as EV


def _series(rets_pct, start="2025-01-02", base=100.0):
    """하루 변동률(%) 목록 → 값. 첫날은 base."""
    v = base * np.cumprod(np.r_[1.0, 1 + np.asarray(rets_pct, dtype=float) / 100])
    return pd.Series(v, index=pd.bdate_range(start, periods=len(v)))


def _quiet(n, seed=1, sd=1.0):
    return np.random.default_rng(seed).normal(0, sd, n)


def test_one_day_shock_is_a_day_candidate_with_ratio():
    r = _quiet(400)
    r[300] = -7.0                       # 평소(약 1%)의 7배쯤
    s = _series(r)
    c = EV.candidates(s)
    hit = [x for x in c if x["date"] == s.index[301].strftime("%Y-%m-%d")]
    assert hit and hit[0]["kind"] == "day" and hit[0]["change"] < -6.5 and hit[0]["ratio"] >= 5


def test_slow_five_day_drop_is_a_5d_candidate():
    r = np.zeros(400) + np.tile([0.4, -0.4], 200)   # 평소 하루 0.4% 안팎, 하루 2.5배 넘는 날 없음
    r[300:305] = -0.9                                # 하루씩은 2.5배 아래지만 5일 누적은 크다
    s = _series(r)
    c = EV.candidates(s)
    five = [x for x in c if x["kind"] == "5d"]
    assert five and all(x["kind"] != "day" for x in c if x["date"] == five[0]["date"])
    assert five[0]["change"] < -4 and five[0]["start"] < five[0]["date"]


def test_candidates_within_five_trading_days_become_one():
    r = _quiet(400)
    r[300], r[302], r[304] = -5.0, -8.0, 4.5         # 같은 사건으로 보고 가장 큰 하루(−8%)만 남는다
    s = _series(r)
    c = EV.candidates(s)
    near = [x for x in c if s.index[296] <= pd.Timestamp(x["date"]) <= s.index[310]]
    assert len(near) == 1 and near[0]["change"] < -7.5


def test_no_future_dates_and_only_last_year():
    r = _quiet(500, seed=3)
    r[100], r[450] = 9.0, -9.0                       # 100번째는 1년보다 오래 전
    s = _series(r)
    c = EV.candidates(s)
    last = s.index[-1].strftime("%Y-%m-%d")
    first = (s.index[-1] - pd.Timedelta(days=365)).strftime("%Y-%m-%d")
    assert c and all(first <= x["date"] <= last for x in c)
    assert all(x.get("start", x["date"]) >= first for x in c)


def test_keep_and_show_limits():
    r = _quiet(400, seed=5)
    for i in range(140, 400, 12):                    # 큰 날이 20개 넘게
        r[i] = 6.0 if i % 24 else -6.0
    c = EV.candidates(_series(r))
    assert len(c) <= EV.KEEP and sum(x["show"] for x in c) == EV.SHOW
    shown = [x for x in c if x["show"] and not x["extreme"]]
    hidden = [x for x in c if not x["show"] and not x["extreme"]]
    assert not hidden or min(x["ratio"] for x in shown) >= max(x["ratio"] for x in hidden)
    assert [x["date"] for x in c] == sorted((x["date"] for x in c), reverse=True)


def test_unconfirmed_recent_high_is_not_a_candidate():
    r = np.r_[np.full(300, 0.05), np.full(5, 0.0), np.full(3, 0.3)]   # 마지막 날이 1년 최고(아직 안 굳음)
    r = r + np.tile([0.2, -0.2], len(r) // 2)
    c = EV.candidates(_series(r))
    assert not any("high" in x["extreme"] for x in c)


def test_confirmed_high_and_low_are_kept_and_shown():
    noise = _quiet(340, seed=11, sd=0.5)
    r = np.r_[np.full(70, 0.0), np.full(100, 0.3), np.full(140, -0.4), np.full(30, 0.1)] + noise
    c = EV.candidates(_series(r))
    kinds = {k for x in c for k in x["extreme"]}
    assert {"high", "low"} <= kinds
    assert all(x["show"] for x in c if x["extreme"])


def test_extreme_merged_into_a_small_move_is_not_dropped():
    r = _quiet(400, seed=13)
    r[200:260] -= 0.4                                # 260 근처가 1년 최저
    r[258] = -3.2                                    # 최저일 바로 옆의 작은 급변(배수는 작음)
    for i in range(280, 400, 12):                    # 더 큰 급변이 많아도
        r[i] = 7.0 if i % 24 else -7.0
    c = EV.candidates(_series(r))
    assert "low" in {k for x in c for k in x["extreme"]}


def test_after_moves_use_daily_values_and_are_none_at_the_end():
    r = _quiet(400, seed=7)
    r[383] = -8.0                                    # 끝에서 16거래일 전 → 4주 뒤 값 없음
    r[395] = 8.0                                     # 끝에서 4거래일 전 → 1주 뒤 값 없음
    s = _series(r)
    c = {x["date"]: x for x in EV.candidates(s)}
    a = c[s.index[384].strftime("%Y-%m-%d")]
    want = round((s.iloc[389] / s.iloc[384] - 1) * 100, 2)
    assert a["after1w"] == want and a["after4w"] is None
    b = c[s.index[396].strftime("%Y-%m-%d")]
    assert b["after1w"] is None


def test_short_or_empty_series():
    assert EV.candidates(pd.Series(dtype=float)) == []
    assert EV.candidates(_series(_quiet(40))) == []


def test_count_line_has_counts_but_no_dates_or_values():
    r = _quiet(400)
    r[300] = -7.0
    line = EV.count_line(EV.counts({"spx": _series(r)}))
    assert line.startswith("큰 변동일 후보(1년, 2배/2.5배/3배): spx ")
    assert "-" not in line.split(": ")[1] and "20" not in line.split(": ")[1][:6]


def test_every_quote_has_a_group():
    from quant.snapshot import QUOTE_DEFS
    assert {q[0] for q in QUOTE_DEFS} == set(EV.GROUP) and set(EV.GROUP.values()) == set(EV.GROUP_NAME)


def test_build_puts_events_and_group_in_indicator_detail():
    idx = pd.bdate_range("2025-01-02", periods=300)
    spy = _series(np.r_[_quiet(250), [-8.0], _quiet(48, seed=2)]).set_axis(idx)
    us = pd.DataFrame({"SPY": spy}, index=idx)
    out = DT.build({"universe": []}, us, pd.DataFrame(), {}, {})
    assert out["Q:spx"]["group"] == "us" and any(x["kind"] == "day" for x in out["Q:spx"]["events"])
    json.dumps(out, allow_nan=False)


def _slow_slide(n_before=320, days=20, step=-1.0, n_after=40, seed=3):
    """평소 하루 1% 안팎으로 움직이다가 20거래일 동안 매일 1%씩 빠지는 시세(하루·5일로는 평소의 2.5배가 안 됨)."""
    lead = np.full(10, -0.2 if step > 0 else 0.2)                       # 급락 직전 열흘은 살짝 올라 꼭대기가 분명하게
    r = np.r_[_quiet(n_before - 10, seed=seed), lead, np.full(days, step), -np.sign(step) * np.full(min(n_after, 5), 0.8),
              _quiet(max(n_after - 5, 0), seed=seed + 1, sd=0.3)]                # 끝난 뒤 닷새 되돌림 → 바닥이 분명하게
    return _series(r), n_before


def _slides_near(s, k0, **kw):
    """급락 부근(시작 30거래일 전부터)의 몇 주 급변만 — 앞쪽 무작위 시세에서 우연히 생긴 흐름은 뺀다."""
    lo = s.index[k0 - 30].strftime("%Y-%m-%d")
    return [x for x in EV.candidates(s, keep=999, show=999, **kw) if x["kind"] == "slide" and x["date"] >= lo]


def test_slow_multi_week_slide_is_caught_from_its_start():
    # 2026-12-13 회귀: 구리가 몇 주에 걸쳐 약 20% 빠졌는데 하루·5일 기준에 안 걸려 시작 무렵 점이 없었다.
    s, k0 = _slow_slide()
    c = EV.candidates(s, keep=999, show=999)
    sl = _slides_near(s, k0)
    peak = s.index[k0]                                                    # 급락 직전 꼭대기
    assert len(sl) == 1
    x = sl[0]
    assert x["date"] == peak.strftime("%Y-%m-%d")                         # 날짜는 급락이 시작된 꼭대기
    assert x["end"] == s.index[k0 + 20].strftime("%Y-%m-%d")              # 끝은 바닥
    assert x["change"] < -15 and x["ratio"] >= EV.K
    assert x["value"] == round(float(s.iloc[k0 + 20]), 4)                 # 값·그 뒤 흐름은 끝난 날 기준
    assert x["after1w"] == round((s.iloc[k0 + 25] / s.iloc[k0 + 20] - 1) * 100, 2)
    near = [y for y in c if y["kind"] in ("day", "5d") and abs((pd.Timestamp(y["date"]) - peak).days) <= 10]
    assert not near                                                       # 하루·5일 기준으로는 시작 무렵이 안 잡힌다


def test_slide_is_one_event_not_many_overlapping_windows():
    s, k0 = _slow_slide(days=35)
    sl = _slides_near(s, k0)
    assert len(sl) == 1 and sl[0]["change"] < -25


def test_unfinished_slide_waits_until_it_stops():
    s, k0 = _slow_slide(n_after=3)                                        # 바닥이 사흘 전 → 끝이 아직 바뀔 수 있다
    assert not _slides_near(s, k0)


def test_slow_rise_is_a_slide_too_and_quiet_series_has_few():
    s, k0 = _slow_slide(step=1.0)
    up = _slides_near(s, k0)
    assert len(up) == 1 and up[0]["change"] > 15
    n = [sum(x["kind"] == "slide" for x in EV.candidates(_series(_quiet(400, seed=i)), keep=999, show=999)) for i in range(40)]
    assert sum(n) / len(n) < 1.5                                          # 아무 일 없는 시세에서 1년에 1개 안팎


def test_slide_end_follows_new_lows_after_the_window_test_stops():
    # Codex P2(#531): 하락이 느려져 20일 창 기준이 끊겨도 그 뒤 며칠 안에 더 내려가면 끝을 늦춰야 한다
    # (안 그러면 아직 내려가는 중인데 '끝났다'고 내고, 끝난 날·변동률·기사 기간이 틀린다).
    r = np.r_[np.tile([1.0, -1.0], 160), np.full(20, -1.0), np.full(8, -0.6), np.full(40, 0.3)]
    s = _series(r)
    sl = _slides_near(s, 320)
    trough = int(s.values.argmin())
    assert len(sl) == 1 and sl[0]["end"] == s.index[trough].strftime("%Y-%m-%d")   # 실제 바닥까지
    ch = (s.iloc[trough] / s[pd.Timestamp(sl[0]["date"])] - 1) * 100
    assert abs(sl[0]["change"] - round(ch, 2)) < 0.01


def test_slow_tail_defers_until_the_bottom_then_ends_there():
    # 급락 뒤 느린 하락(-0.1%/일)이 되돌림 없이 이어지면 아직 끝난 게 아니라 내지 않고(검수 #531),
    # 느린 하락이 멈추고 되돌면 실제 바닥을 끝으로 낸다.
    base = np.r_[np.tile([1.0, -1.0], 160), np.full(20, -1.0), np.full(15, -0.1)]
    assert not _slides_near(_series(base), 320)
    s = _series(np.r_[base, np.full(10, 0.5)])
    sl = _slides_near(s, 320)
    assert len(sl) == 1 and sl[0]["end"] == s.index[int(s.values.argmin())].strftime("%Y-%m-%d")


def test_rebound_right_after_a_slide_is_its_own_slide():
    # 급락 바닥에서 바로 몇 주 급반등하면 두 흐름이 바닥 하루를 함께 쓴다. 그 하루 때문에 반등이 빠지면 안 된다.
    r = [1.0 if i % 2 else -1.0 for i in range(320)] + [-1.0] * 20 + [1.5] * 20 + [0.2 if i % 2 else -0.2 for i in range(40)]
    s = _series(r)
    sl = [x for x in EV.candidates(s, keep=999, show=999) if x["kind"] == "slide"]
    bottom = s.index[340].strftime("%Y-%m-%d")
    down = [x for x in sl if x["change"] < 0 and x["end"] == bottom]
    up = [x for x in sl if x["change"] > 0 and x["date"] == bottom]
    assert len(down) == 1 and len(up) == 1
    assert up[0]["change"] > 30


# --- 2026-12-13 지표 확대: 달러 지수·미국 10년 금리·WTI 유가 ---

def test_every_group_has_news_regions():
    """새 묶음을 GROUP_NAME에만 넣고 기사 지역(WHERE)을 빠뜨리면 아침 브리프 입력 만들기가 KeyError로 멈춘다(재발 방지)."""
    from quant.brief import events as BE
    assert set(BE.WHERE) == set(EV.GROUP_NAME)


def test_new_indicators_share_groups_and_are_search_only():
    from quant.snapshot import QUOTE_DEFS, SEARCH_ONLY, quote
    ids = {q[0] for q in QUOTE_DEFS}
    assert {"dollar", "us10y", "wti"} <= ids <= set(EV.GROUP)
    assert EV.GROUP["dollar"] == EV.GROUP["us10y"] == "usrate" and EV.GROUP["wti"] == "oil"
    # 시장 화면 목록은 그대로(원래 7개만) — 새 지표는 검색·함께 보는 지표로만 들어간다
    assert ids - SEARCH_ONLY == {"spx", "ndx", "korea", "kosdaq", "usdkrw", "vix", "vkospi"}
    assert quote("us10y", "미국 10년 국채 금리", _series(_quiet(30)))["searchOnly"] is True


def _rate(levels):
    return pd.Series(levels, index=pd.bdate_range("2025-01-02", periods=len(levels)))


def test_rate_events_use_differences_not_percent():
    """금리는 %p 차이로 잰다: 4.00%에서 하루 0.30%p 오른 날의 change는 +0.30(변동률 +7.5%가 아님)."""
    rng = np.random.default_rng(5)
    lv = 4.0 + np.cumsum(rng.normal(0, 0.03, 400))
    lv[300:] += 0.30                                   # 300번째 거래일에 0.30%p 점프(평소 하루 0.03%p의 10배)
    s = _rate(lv)
    c = {x["date"]: x for x in EV.candidates(s, diff=True)}
    d = c[s.index[300].strftime("%Y-%m-%d")]
    assert d["diff"] is True and d["kind"] == "day"
    assert abs(d["change"] - round(lv[300] - lv[299], 2)) < 1e-9
    assert d["after1w"] == round(lv[305] - lv[300], 2)
    assert all("diff" not in x for x in EV.candidates(s))   # 기본(변동률)은 표시가 없다


def test_build_marks_rate_detail_as_diff():
    idx = pd.bdate_range("2025-01-02", periods=300)
    rng = np.random.default_rng(6)
    lv = 4.0 + np.cumsum(rng.normal(0, 0.03, 300))
    lv[260:] += 0.4
    out = DT.build({"universe": []}, pd.DataFrame(), pd.DataFrame(), {"DGS10": pd.Series(lv, index=idx)}, {})
    ev = out["Q:us10y"]["events"]
    assert out["Q:us10y"]["group"] == "usrate" and ev and all(x.get("diff") for x in ev)


class UndefinedTable(Exception):
    """psycopg.errors.UndefinedTable과 이름만 같은 가짜."""


class FavCur:
    def __init__(self, rows, boom):
        self.rows, self.boom = rows, boom

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, q, args=None):
        if self.boom:
            raise self.boom("relation favorites does not exist")
        assert "favorites" in q and "Q:" in q

    def fetchall(self):
        return self.rows


class FavConn:
    def __init__(self, rows=(), boom=None, rollback_boom=None):
        self.rows, self.boom, self.rollback_boom, self.rolled = list(rows), boom, rollback_boom, 0

    def cursor(self):
        return FavCur(self.rows, self.boom)

    def rollback(self):
        self.rolled += 1
        if self.rollback_boom:
            raise self.rollback_boom("가짜 되돌리기 실패")


def test_stock_group_shape_and_favorites_loading():
    assert EV.is_stock("US:XLK") and EV.is_stock("KR:005930") and EV.is_stock("W:EWJ")
    assert not EV.is_stock("us") and not EV.is_stock("Q:vix") and not EV.is_stock(None) and not EV.is_stock("US:")

    assert EV.load_favorites(FavConn([("US:XLK",), ("KR:TEST01",), ("bad item",)])) == {"US:XLK", "KR:TEST01"}
    c = FavConn(boom=UndefinedTable)
    assert EV.load_favorites(c) == set() and c.rolled == 1   # 표가 없어도 상세 계산은 그대로


def test_load_favorites_read_failure_is_none():
    c = FavConn(boom=RuntimeError)
    assert EV.load_favorites(c) is None and c.rolled == 1    # 모름은 '즐겨찾기 없음'이 아니다


def test_load_favorites_rollback_failure_is_swallowed():
    c = FavConn(boom=RuntimeError, rollback_boom=OSError)
    assert EV.load_favorites(c) is None and c.rolled == 1
