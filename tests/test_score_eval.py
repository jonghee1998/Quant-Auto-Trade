"""뉴스 점수 평가 수익 계층(quant/brief/score_eval.py) — 합성 장부·합성 시세만, 인터넷·DB 없음."""
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from quant.brief import score_eval as E

KST = ZoneInfo("Asia/Seoul")
UTC = timezone.utc


def _row(bd, kind="종목", key="KR:TEST01", score=1, gen="2026-12-01T10:00:00+09:00", saved=None, id=1, fresh=True, item_kind="주식",
         market="한국", rules="ver-a", confidence="보통"):
    return {"id": id, "saved_at": saved, "generated_at": gen, "brief_date": bd, "kind": kind, "key": key, "market": market,
            "item_kind": item_kind if kind == "종목" else None, "score": score, "confidence": confidence, "fresh": fresh, "side": None,
            "rules_version": rules, "model": None}


def _weekdays(a, b, skip=()):
    d, out = date.fromisoformat(a), []
    while d <= date.fromisoformat(b):
        if d.weekday() < 5 and d.isoformat() not in skip:
            out.append(d)
        d += timedelta(days=1)
    return out


KR_DAYS = _weekdays("2026-11-30", "2027-02-26", skip=("2026-12-25", "2027-01-01"))


# ── C0 ────────────────────────────────────────────────────────────────
def test_kst_1510_next_day_1450_same_day():
    t1510 = datetime(2026, 12, 1, 15, 10, tzinfo=KST)
    t1450 = datetime(2026, 12, 1, 14, 50, tzinfo=KST)
    assert E.start_close(t1510, "한국", KR_DAYS) == date(2026, 12, 2)
    assert E.start_close(t1450, "한국", KR_DAYS) == date(2026, 12, 1)


def test_exact_30_minutes_counts_as_same_close():
    assert E.start_close(datetime(2026, 12, 1, 15, 0, tzinfo=KST), "한국", KR_DAYS) == date(2026, 12, 1)


def test_us_daylight_saving_before_and_after():
    us = _weekdays("2026-10-26", "2026-11-06")
    # 서머타임 중(10-30 금, 종가 16:00 EDT = 20:00 UTC)
    assert E.close_time("2026-10-30", "미국") == datetime(2026, 10, 30, 20, 0, tzinfo=UTC)
    assert E.start_close(datetime(2026, 10, 30, 19, 20, tzinfo=UTC), "미국", us) == date(2026, 10, 30)
    assert E.start_close(datetime(2026, 10, 30, 19, 40, tzinfo=UTC), "미국", us) == date(2026, 11, 2)
    # 서머타임 끝난 뒤(11-02 월, 종가 16:00 EST = 21:00 UTC): 20:20 UTC는 그날 종가 전
    assert E.close_time("2026-11-02", "미국") == datetime(2026, 11, 2, 21, 0, tzinfo=UTC)
    assert E.start_close(datetime(2026, 11, 2, 20, 20, tzinfo=UTC), "US", us) == date(2026, 11, 2)


def test_holiday_skipped_and_none_after_last_day():
    assert E.start_close(datetime(2026, 12, 24, 15, 10, tzinfo=KST), "한국", KR_DAYS) == date(2026, 12, 28)
    assert E.start_close(datetime(2027, 2, 26, 15, 10, tzinfo=KST), "한국", KR_DAYS) is None


# ── 기록 고르기 ────────────────────────────────────────────────────────
def test_same_day_two_saves_keeps_last():
    rows = [_row("2026-12-01", score=1, saved="2026-12-01T09:00:00+09:00", id=1),
            _row("2026-12-01", score=-1, saved="2026-12-01T12:00:00+09:00", id=2),
            _row("2026-12-02", score=0, saved=None, id=4), _row("2026-12-02", score=1, saved=None, id=3)]
    out, c = E.select_records(rows)
    assert [(r["brief_date"], r["score"]) for r in out] == [(date(2026, 12, 1), -1), (date(2026, 12, 2), 0)]
    assert c["같은 날 이전 저장"] == 2


def test_fresh_false_excluded_fresh_none_kept_and_counted():
    rows = [_row("2026-12-01", key="KR:TEST01", fresh=False), _row("2026-12-01", key="KR:TEST02", fresh=None),
            _row("2026-12-01", key="KR:TEST03", fresh=True)]
    out, c = E.select_records(rows)
    assert {r["key"] for r in out} == {"KR:TEST02", "KR:TEST03"}
    assert c["새로 쓰지 않음"] == 1 and c["옛 기록(fresh 빈칸)"] == 1


def test_etf_excluded_item_kind_none_kept_and_counted():
    rows = [_row("2026-12-01", key="KR:TEST01", item_kind="ETF"), _row("2026-12-01", key="KR:TEST02", item_kind=None, fresh=None),
            _row("2026-12-01", key="KR:TEST03", item_kind="주식"), _row("2026-12-01", key="US:FAKE1", item_kind="업종", market="미국")]
    out, c = E.select_records(rows)
    assert {r["key"] for r in out} == {"KR:TEST02", "KR:TEST03"}
    assert c["ETF"] == 1 and c["주식 아님"] == 1 and c["옛 기록(종류 빈칸)"] == 1


def test_generated_at_iso_parsing_and_naive_excluded():
    rows = [_row("2026-12-01", key="KR:TEST01", gen="2026-12-01T15:10:00+09:00"),
            _row("2026-12-01", key="KR:TEST02", gen="2026-12-01T15:10:00"),
            _row("2026-12-01", key="KR:TEST03", gen=None),
            _row("2026-12-01", key="KR:TEST04", gen=datetime(2026, 12, 1, 6, 10, tzinfo=UTC)),
            _row("2026-12-01", key="KR:TEST05", gen="2026-12-01T06:10:00Z")]
    out, c = E.select_records(rows)
    assert {r["key"] for r in out} == {"KR:TEST01", "KR:TEST04", "KR:TEST05"}
    assert out[0]["T"] == datetime(2026, 12, 1, 15, 10, tzinfo=KST)
    assert c["generated_at 시간대 없음"] == 1 and c["generated_at 없음"] == 1


def test_blank_score_and_out_of_period_counted():
    rows = [_row("2026-12-01", key="KR:TEST01", score=None), _row("2026-11-28", key="KR:TEST02"), _row("2027-06-01", key="KR:TEST03"),
            _row("2026-12-01", kind="뉴스", key="n-fake", fresh=None)]
    out, c = E.select_records(rows)
    assert [r["kind"] for r in out] == ["뉴스"]
    assert c["빈칸"] == 1 and c["기간 밖"] == 2


def test_rules_changed_from_drops_rest():
    rows = [_row("2026-12-01", key="KR:TEST01", rules=None, fresh=None, item_kind=None), _row("2026-12-02", key="KR:TEST01", rules="ver-a"),
            _row("2026-12-03", key="KR:TEST01", rules="ver-b"), _row("2026-12-04", key="KR:TEST01", rules="ver-a")]
    out, c = E.select_records(rows)
    assert c["rules_changed_from"] == "2026-12-03"
    assert [r["brief_date"] for r in out] == [date(2026, 12, 1), date(2026, 12, 2)]
    assert c["rules_version"] == {"옛 기록": 1, "ver-a": 2, "ver-b": 1} and c["규칙 바뀐 뒤(탐색)"] == 2
    # 기준 버전을 인자로 주면 그와 다른 첫 날부터 뺀다
    _, c2 = E.select_records(rows, rules="ver-b")
    assert c2["rules_changed_from"] == "2026-12-02"
    _, c3 = E.select_records(rows[:2])
    assert "rules_changed_from" not in c3


# ── 기준 지수 ──────────────────────────────────────────────────────────
def test_pick_kr_index_069500_when_kospi_gaps_over_5pct():
    kr = _weekdays("2026-11-30", "2027-05-31")
    n = len(kr)
    few = int(n * 0.05)  # 5% 이하
    assert E.pick_kr_index(kr[few:], kr) == "KOSPI"
    assert E.pick_kr_index(kr[few + 1:], kr) == "069500"
    assert E.pick_kr_index(kr, kr) == E.KR_INDEX


# ── 5거래일 수익 ────────────────────────────────────────────────────────
DAYS = _weekdays("2026-12-01", "2027-04-30", skip=("2026-12-25", "2027-01-01"))


def test_forward_return_basic_and_c0_volume_zero():
    s = {d: (100.0 + i, 10) for i, d in enumerate(DAYS)}
    r, why = E.forward_return(s, DAYS[0], DAYS)
    assert why is None and r == pytest.approx(105 / 100 - 1)
    s[DAYS[0]] = (100.0, 0)
    assert E.forward_return(s, DAYS[0], DAYS) == (None, "C0 거래 없음")
    assert E.forward_return(s, DAYS[-3], DAYS) == (None, "기간 미도래")


def test_forward_return_halt_uses_last_price():
    s = {d: (100.0, 10) for d in DAYS}
    s[DAYS[2]] = (110.0, 10)
    for d in DAYS[3:8]:
        del s[d]  # C0+3 ~ C0+7 정지, 그 뒤 다시 거래
    r, why = E.forward_return(s, DAYS[0], DAYS)
    assert why is None and r == pytest.approx(0.10)


def test_forward_return_gone_after_20_days_is_minus_half():
    s = {d: (100.0, 10) for d in DAYS[:3]}  # C0+2 뒤로 시세 없음
    assert E.forward_return(s, DAYS[0], DAYS) == (-0.5, None)
    # 20거래일이 아직 다 오지 않았으면 판정하지 않는다
    assert E.forward_return(s, DAYS[0], DAYS[:15]) == (None, "기간 미도래")


# ── 종목·시장 성적 ──────────────────────────────────────────────────────
D1, D2 = date(2026, 12, 2), date(2026, 12, 3)


def test_stock_y_same_day_demean_by_hand():
    recs = [{"key": "가짜종목A", "market": "한국", "score": 1, "c0": D1}, {"key": "가짜종목B", "market": "한국", "score": -1, "c0": D1},
            {"key": "가짜종목C", "market": "한국", "score": 0, "c0": D1}, {"key": "가짜종목D", "market": "미국", "score": 1, "c0": D1},
            {"key": "가짜종목E", "market": "미국", "score": 1, "c0": D2}]
    ret = {("가짜종목A", D1): 0.05, ("가짜종목B", D1): -0.01, ("가짜종목C", D1): 0.02, ("가짜종목D", D1): 0.03}
    mret = {("한국", D1): 0.01, ("미국", D1): 0.01}
    out = E.stock_y(recs, ret, mret)
    # 한국 초과: 0.04, −0.02, 0.01 → 평균 0.01. y: A = +0.03, B = −1 × (−0.03) = +0.03, C = 0. 미국 D 혼자 → 0
    y = {x["key"]: x["y"] for x in out["rows"]}
    assert y["가짜종목A"] == pytest.approx(0.03) and y["가짜종목B"] == pytest.approx(0.03) and y["가짜종목C"] == 0
    assert y["가짜종목D"] == pytest.approx(0.0)
    assert out["daily"][D1] == pytest.approx((0.03 + 0.03 + 0.0) / 3)  # 0 아닌 기록(A, B, D) 평균
    assert out["excluded"] == {"수익 없음": 1}


def test_stock_y_side_demean_and_missing_history():
    recs = [{"key": "가짜종목A", "market": "한국", "score": 1, "c0": D1}, {"key": "가짜종목B", "market": "한국", "score": -1, "c0": D1},
            {"key": "가짜종목C", "market": "한국", "score": 1, "c0": D1}, {"key": "가짜종목D", "market": "한국", "score": -1, "c0": D1}]
    ret = {("가짜종목A", D1): 0.04, ("가짜종목B", D1): 0.00, ("가짜종목C", D1): 0.02, ("가짜종목D", D1): 0.01}
    past = {("가짜종목A", D1): 0.2, ("가짜종목B", D1): 0.1, ("가짜종목C", D1): -0.1}
    out = E.stock_y(recs, ret, {("한국", D1): 0.0}, demean_by="side", past=past)
    y = {x["key"]: x["y"] for x in out["rows"]}
    # 강: A 0.04, B 0.00 → 평균 0.02 → A +0.02, B +0.02. 약: C 혼자 → 0. D는 63거래일 없음
    assert y == pytest.approx({"가짜종목A": 0.02, "가짜종목B": 0.02, "가짜종목C": 0.0})
    assert out["excluded"] == {"63거래일 시세 없음": 1}


def test_past_relative_uses_closes_known_at_T():
    s = {d: (100.0 + i, 10) for i, d in enumerate(DAYS)}
    idx = {d: (100.0, 0) for d in DAYS}
    T = datetime.combine(DAYS[63], datetime.min.time(), tzinfo=KST).replace(hour=15, minute=40)
    assert E.past_relative(s, idx, T, "한국", DAYS) == pytest.approx(163 / 100 - 1)
    assert E.past_relative(s, idx, T - timedelta(hours=1), "한국", DAYS) is None  # 63거래일 모자람


def test_market_signal_sum_zero_gives_zero():
    recs = [{"market": "한국", "score": 1, "c0": D1}, {"market": "한국", "score": -1, "c0": D1},
            {"market": "미국", "score": 1, "c0": D1}, {"market": "미국", "score": 1, "c0": D2}, {"market": "미국", "score": 1, "c0": D2}, {"market": "미국", "score": -1, "c0": D2}]
    idx = {("한국", D1): 0.02, ("한국", D2): 0.00, ("미국", D1): 0.03, ("미국", D2): -0.01}
    out = E.market_signal(recs, idx)
    assert out["days"][("한국", D1)]["S"] == 0 and out["days"][("한국", D1)]["y"] == 0
    assert out["days"][("미국", D1)]["S"] == 1 and out["days"][("미국", D1)]["y"] == pytest.approx(0.03 - 0.01)
    assert out["days"][("미국", D2)]["S"] == 1 and out["days"][("미국", D2)]["y"] == pytest.approx(-0.01 - 0.01)


# ── 관문 건수 ──────────────────────────────────────────────────────────
def test_gate_counts_by_hand_uses_c0_not_brief_date():
    td = {"한국": KR_DAYS, "미국": _weekdays("2026-11-30", "2027-01-29", skip=("2026-12-25",))}
    rows = [
        # 12-01: +1(14:50 → C0 12-01)과 −1(15:10 → C0 12-02) — 같은 brief_date지만 C0가 달라 '둘 다 있는 날' 아님
        _row("2026-12-01", key="KR:TEST01", score=1, gen="2026-12-01T14:50:00+09:00"),
        _row("2026-12-01", key="KR:TEST02", score=-1, gen="2026-12-01T15:10:00+09:00"),
        # 12-03: 같은 C0에 +1·−1·0
        _row("2026-12-03", key="KR:TEST01", score=1, gen="2026-12-03T10:00:00+09:00"),
        _row("2026-12-03", key="KR:TEST02", score=-1, gen="2026-12-03T10:00:00+09:00"),
        _row("2026-12-03", key="KR:TEST03", score=0, gen="2026-12-03T10:00:00+09:00"),
        # 뉴스: 한국 12-03 합 +1, 미국 12-03 합 0, 미국 12-04 합 −2
        _row("2026-12-03", kind="뉴스", key="n-fake-1", score=1, fresh=None, gen="2026-12-03T10:00:00+09:00"),
        _row("2026-12-03", kind="뉴스", key="n-fake-2", score=1, market="미국", fresh=None, gen="2026-12-03T10:00:00+09:00"),
        _row("2026-12-03", kind="뉴스", key="n-fake-3", score=-1, market="미국", fresh=None, gen="2026-12-03T10:00:00+09:00"),
        _row("2026-12-04", kind="뉴스", key="n-fake-4", score=-1, market="미국", fresh=None, gen="2026-12-04T10:00:00+09:00"),
        _row("2026-12-04", kind="뉴스", key="n-fake-5", score=-1, market="미국", fresh=None, gen="2026-12-04T10:00:00+09:00"),
    ]
    recs, _ = E.select_records(rows)
    g = E.gate_counts(recs, td)
    assert g["점수 있는 날"] == 3
    assert g["종목"] == {"0 아닌 점수": 4, "+1": 2, "−1": 2, "+1·−1 같은 날": 1}
    assert g["시장"]["한국"] == {"신호 날": 1, "+날": 1, "−날": 0}
    assert g["시장"]["미국"] == {"신호 날": 1, "+날": 0, "−날": 1}
    assert g["시작 종가 없음"] == 0


def test_constants_match_preregistration():
    assert (E.GATE_DAYS, E.GATE_STOCK_NONZERO, E.GATE_STOCK_EACH, E.GATE_STOCK_BOTH_DAYS) == (100, 1500, 300, 80)
    assert (E.GATE_MKT_DAYS, E.GATE_MKT_EACH) == (60, 15)
    assert E.GATE_STOCK_MDE == pytest.approx(0.006) and E.GATE_MKT_MDE == pytest.approx(0.01)
    assert (E.T_PASS, E.T_REMEASURE, E.N_SHUFFLE, E.SEED, E.MDE_MULT) == (2.0, 2.2, 2000, 20261129, 2.8)
    assert E.TRIALS_BEFORE + E.TRIALS_ADDED == 335 and E.KOSPI_GAP_MAX == 0.05


# ══ Step 2: 통계·판정 ═══════════════════════════════════════════════════
import json
import random

import numpy as np

ALL_DAYS = _weekdays("2026-08-03", "2027-07-30")
BRIEF_DAYS = _weekdays("2026-12-01", "2027-05-05")[:105]
TD = {"한국": ALL_DAYS, "미국": ALL_DAYS}
FLAT = {d: (100.0, 1000) for d in ALL_DAYS}


def _kst(d):
    return datetime(d.year, d.month, d.day, 10, 0, tzinfo=KST)


def _synth(mode="effect", seed=7, with_news=False):
    """합성 장부 + 시세. 기록마다 종목 키가 하나씩이고 시세는 필요한 날만 둔다. 지수는 평평(수익 0)."""
    rnd = random.Random(seed)
    recs, series = [], {}
    n = 0
    for bd in BRIEF_DAYS:
        for m in ("한국", "미국"):
            T = _kst(bd)
            c0 = E.start_close(T, m, ALL_DAYS)
            i = ALL_DAYS.index(c0)
            for j in range(12):
                n += 1
                key = f"TEST{n:05d}"
                sc = (1, -1, 0)[j % 3]
                past = rnd.uniform(-0.2, 0.2)
                if mode == "momentum":
                    past = (0.2 if sc > 0 else -0.2) if sc else rnd.choice((0.2, -0.2))
                    r = 0.01 * (1 if past > 0 else -1) + rnd.gauss(0, 0.02)
                elif mode == "effect":
                    r = 0.01 * sc + rnd.gauss(0, 0.02)
                else:
                    sc = rnd.choice((1, -1, 0))
                    r = rnd.gauss(0, 0.02)
                k = i - 1
                series[key] = {ALL_DAYS[k - 63]: (100.0, 1000), ALL_DAYS[k]: (100.0 * (1 + past), 1000), c0: (100.0, 1000),
                               ALL_DAYS[i + 5]: (100.0 * (1 + r), 1000)}
                recs.append({**_row(bd.isoformat(), key=key, score=sc, market=m, confidence=("높음", "보통", "낮음")[j % 3]), "T": _kst(bd), "brief_date": bd})
            if with_news:
                recs.append({**_row(bd.isoformat(), kind="뉴스", key=f"N:{m}", score=rnd.choice((1, -1)), market=m), "T": _kst(bd), "brief_date": bd})
    return recs, (lambda k: series[k]), (lambda m: FLAT)


# ── t값 ───────────────────────────────────────────────────────────────
def test_nw_t_hand_calculated_lag1():
    # x=[1,2,3,4], lags=1 → 평균 2.5, S = 1.25 + 2*0.5*0.3125 = 1.5625, se = sqrt(S/4) = 0.625 → t = 4
    assert E.nw_t([1, 2, 3, 4], lags=1) == pytest.approx(4.0)


def test_nw_t_lag0_is_plain_population_t():
    x = [0.0, 1.0, 0.0, 1.0, 1.0, 0.0]
    e = np.array(x) - 0.5
    assert E.nw_t(x, lags=0) == pytest.approx(0.5 / np.sqrt((e @ e / 6) / 6))


def test_nw_t_too_few_or_constant_is_nan():
    assert np.isnan(E.nw_t([1, 2, 3], lags=5))
    assert np.isnan(E.nw_t([0.01] * 20))


def test_weekly_t_keeps_first_day_of_each_iso_week():
    dates = ["2026-12-01", "2026-12-02", "2026-12-08", "2026-12-09", "2026-12-15", "2026-12-16", "2026-12-22"]
    x = [1.0, 99.0, 2.0, 99.0, 3.0, 99.0, 4.0]   # 주 첫 값만: 1,2,3,4 → 평균 2.5, sd 1.2910, t 3.873
    assert E.weekly_t(dates, x) == pytest.approx(2.5 / (np.std([1, 2, 3, 4], ddof=1) / 2))


def test_weekly_t_and_t_stat_nan_when_short():
    assert np.isnan(E.weekly_t(["2026-12-01", "2026-12-02"], [1.0, 2.0]))
    assert np.isnan(E.t_stat(["2026-12-01", "2026-12-02"], [1.0, 2.0]))


def test_t_stat_is_min_of_two():
    dates = [d.isoformat() for d in _weekdays("2026-12-01", "2027-02-26")]
    rnd = random.Random(3)
    x = [0.002 + rnd.gauss(0, 0.01) for _ in dates]
    assert E.t_stat(dates, x) == min(E.nw_t(x), E.weekly_t(dates, x))


# ── 무작위 비교 ───────────────────────────────────────────────────────
def _perm_rows(seed=1):
    rnd = random.Random(seed)
    return [{"c0": d, "market": m, "score": rnd.choice((1, -1, 0)), "ex": rnd.gauss(0, 0.02)}
            for d in KR_DAYS[:30] for m in ("한국", "미국") for _ in range(8)]


def test_perm_stock_same_seed_same_result_20261129():
    rows = _perm_rows()
    a, b = E.perm_stock(rows, n=50, seed=20261129), E.perm_stock(rows, n=50, seed=20261129)
    assert np.array_equal(a, b) and len(a) == 50
    assert not np.array_equal(a, E.perm_stock(rows, n=50, seed=1))


def test_perm_stock_defaults_are_2000_and_20261129():
    import inspect
    sig = inspect.signature(E.perm_stock)
    assert sig.parameters["n"].default == 2000 and sig.parameters["seed"].default == 20261129
    assert len(E.perm_stock(_perm_rows())) == 2000


def test_perm_stock_shuffles_only_within_day_and_market():
    # 묶음 안 ex가 모두 같으면 평균을 빼면 0 → 어떻게 섞어도 y는 0
    rows = [{"c0": KR_DAYS[0], "market": "한국", "score": s, "ex": 0.01} for s in (1, -1, 1, 0)]
    assert np.allclose(E.perm_stock(rows, n=20), 0.0)


def test_perm_market_excludes_small_shifts_and_is_circular():
    S = [1] + [0] * 16 + [-1]
    y = [float(i) for i in range(len(S))]
    d = E.perm_market(S, y)
    assert len(d) == len(S) - 2 * E.SHIFT_EXCLUDE - 1   # k = 6 .. L−6
    assert d[0] == pytest.approx(0.5)   # k=6: +1은 6번, −1은 5번 자리 → (y6 − y5)/2


def test_perm_market_pools_markets_and_empty_when_short():
    assert len(E.perm_market([1, -1, 1], [0.1, 0.2, 0.3])) == 0
    S = {"한국": [1, 0] * 10, "미국": [0, -1] * 10}
    y = {"한국": [0.01] * 20, "미국": [0.02] * 20}
    assert len(E.perm_market(S, y)) > 0


def test_min_effect_and_p_value_are_separate():
    dist = np.array([-2.0, -1.0, 0.0, 1.0, 2.0])
    assert E.min_effect(dist) == pytest.approx(np.std(dist, ddof=1) * 2.8)
    assert E.p_value(dist, 1.0) == pytest.approx(0.4) and E.p_value(dist, 5.0) == 0.0
    assert np.isnan(E.min_effect([1.0])) and np.isnan(E.p_value([], 1.0))


# ── 관문 ──────────────────────────────────────────────────────────────
def _counts(**kw):
    c = {"점수 있는 날": 120, "종목": {"0 아닌 점수": 2000, "+1": 1000, "−1": 1000, "+1·−1 같은 날": 100},
         "시장": {m: {"신호 날": 80, "+날": 40, "−날": 40} for m in E.MARKETS}}
    c.update(kw)
    return c


def test_gate_open_when_counts_ok_and_no_mde_checked():
    g = E.gate(_counts())
    assert g["NS1"]["결정"] == "열기" and g["NS2"]["결정"] == "열기"


def test_gate_defers_on_each_count_with_reason():
    c = _counts(종목={"0 아닌 점수": 1499, "+1": 299, "−1": 1000, "+1·−1 같은 날": 79})
    g = E.gate(c)
    assert g["NS1"]["결정"] == "미룸" and len(g["NS1"]["이유"]) == 3 and g["NS2"]["결정"] == "열기"
    assert E.gate(_counts(**{"점수 있는 날": 99}))["NS1"]["결정"] == "미룸"
    c = _counts()
    c["시장"]["미국"]["−날"] = 14
    assert E.gate(c)["NS2"]["결정"] == "미룸" and E.gate(c)["NS1"]["결정"] == "열기"


def test_gate_min_effect_thresholds():
    assert E.gate(_counts(), 0.0060, 0.0100)["NS1"]["결정"] == "열기"
    assert E.gate(_counts(), 0.0061, None)["NS1"]["결정"] == "미룸"
    assert E.gate(_counts(), None, 0.0101)["NS2"]["결정"] == "미룸"
    assert E.gate(_counts(), float("nan"), None)["NS1"]["결정"] == "미룸"


# ── 판정(순수 함수) ───────────────────────────────────────────────────
_OK = dict(mean=0.0030, t=2.5, p=0.01, hit=0.55, halves=(0.002, 0.004))


def test_verdict_ns2_passes_and_each_condition_blocks():
    assert E.verdict(**_OK, min_mean=0.0030) == "통과"
    assert E.verdict(**{**_OK, "mean": 0.00299}, min_mean=0.0030) == "판정 불가"
    assert E.verdict(**{**_OK, "t": 1.99}, min_mean=0.0030) == "판정 불가"
    assert E.verdict(**{**_OK, "p": 0.051}, min_mean=0.0030) == "판정 불가"
    assert E.verdict(**{**_OK, "hit": 0.5}, min_mean=0.0030) == "판정 불가"
    assert E.verdict(**{**_OK, "halves": (0.002, -0.001)}, min_mean=0.0030) == "판정 불가"


def test_verdict_final_t21_is_undecided():
    assert E.verdict(**{**_OK, "t": 2.1}, min_mean=0.0030, t_min=2.2) == "판정 불가"


def test_verdict_final_t22_passes():
    assert E.verdict(**{**_OK, "t": 2.2}, min_mean=0.0030, t_min=2.2) == "통과"


def test_verdict_fail_when_t_below_1_or_mean_not_positive():
    assert E.verdict(**{**_OK, "t": 0.9}, min_mean=0.0030) == "미달"
    assert E.verdict(**{**_OK, "t": 1.0}, min_mean=0.0030) == "판정 불가"
    assert E.verdict(**{**_OK, "mean": 0.0}, min_mean=0.0030) == "미달"
    assert E.verdict(**{**_OK, "mean": -0.001}, min_mean=0.0030) == "미달"


def test_verdict_ns1_needs_ns6():
    assert E.verdict(**_OK, ns6_mean=0.001, ns6_t=1.0, min_mean=0.0020) == "통과"
    assert E.verdict(**_OK, ns6_mean=0.001, ns6_t=0.99, min_mean=0.0020) == "판정 불가"
    assert E.verdict(**_OK, ns6_mean=0.0, ns6_t=3.0, min_mean=0.0020) == "판정 불가"


def test_verdict_ns2_min_effect_over_1pp_undecided():
    assert E.verdict(**_OK, min_mean=0.0030, mde=0.011, mde_max=0.01) == "판정 불가"
    assert E.verdict(**_OK, min_mean=0.0030, mde=0.010, mde_max=0.01) == "통과"


# ── evaluate ──────────────────────────────────────────────────────────
def test_evaluate_ns1_passes_with_planted_effect():
    recs, prices, index = _synth("effect")
    res = E.evaluate(recs, prices, index, TD, items=("NS1",), n_shuffle=200)
    ns1 = res["항목"]["NS1"]
    assert ns1["관문"] == "열기" and ns1["판정"] == "통과", ns1
    assert ns1["평균"] > 0.002 and res["누적 시도(문서 기준)"] == 335
    assert res["탐색"]["NS6"]["평균"] > 0 and set(res["탐색"]) >= {"NS3", "NS5", "NS6", "NS7"}


def test_evaluate_random_returns_do_not_pass():
    recs, prices, index = _synth("random")
    res = E.evaluate(recs, prices, index, TD, items=("NS1",), n_shuffle=200)
    assert res["항목"]["NS1"]["판정"] != "통과"


def test_evaluate_momentum_only_blocked_by_ns6():
    recs, prices, index = _synth("momentum")
    ns1 = E.evaluate(recs, prices, index, TD, items=("NS1",), n_shuffle=200)["항목"]["NS1"]
    assert ns1["평균"] > E.NS1_MEAN_MIN and ns1["t"] >= 2.0 and ns1["p"] <= 0.05   # NS6만 없으면 통과했을 숫자
    assert ns1["판정"] != "통과"
    assert E.verdict(ns1["평균"], ns1["t"], ns1["p"], ns1["적중률"], (ns1["앞절반"], ns1["뒤절반"]), min_mean=E.NS1_MEAN_MIN) == "통과"


def test_evaluate_ns1_and_ns2_together_with_news():
    recs, prices, index = _synth("effect", with_news=True)
    res = E.evaluate(recs, prices, index, TD, n_shuffle=100)
    assert set(res["항목"]) == {"NS1", "NS2"}
    assert res["항목"]["NS2"]["판정"] in E.VERDICTS and res["항목"]["NS1"]["판정"] in E.VERDICTS


def test_evaluate_below_counts_never_calls_price_functions():
    recs, _, _ = _synth("effect")
    calls = []

    def spy(k):
        calls.append(k)
        return {}
    res = E.evaluate(recs[:60], spy, spy, TD, n_shuffle=10)
    assert calls == []
    assert all(v["관문"] == "미룸" and v["판정"] == "판정 불가" for v in res["항목"].values())


def test_evaluate_items_only_requested_are_measured():
    recs, _, _ = _synth("effect")
    res = E.evaluate(recs[:60], lambda k: {}, lambda k: {}, TD, items=("NS2",), n_shuffle=10)
    assert set(res["항목"]) == {"NS2"}


def test_evaluate_min_effect_computed_before_actual(monkeypatch):
    order = []
    real_me, real_p = E.min_effect, E.p_value
    monkeypatch.setattr(E, "min_effect", lambda d: (order.append("min_effect"), real_me(d))[1])
    monkeypatch.setattr(E, "p_value", lambda d, a: (order.append("p_value"), real_p(d, a))[1])
    recs, prices, index = _synth("effect")
    E.evaluate(recs, prices, index, TD, items=("NS1",), n_shuffle=50)
    assert order == ["min_effect", "p_value"]


def test_evaluate_result_has_no_keys_and_writes_json(tmp_path):
    recs, prices, index = _synth("effect")
    f = tmp_path / "r.json"
    res = E.evaluate(recs, prices, index, TD, items=("NS1",), n_shuffle=50, out=str(f))
    assert "TEST0" not in json.dumps(res, ensure_ascii=False) and "TEST0" not in f.read_text(encoding="utf-8")
    assert json.loads(f.read_text(encoding="utf-8"))["누적 시도(문서 기준)"] == 335


def test_evaluate_rejects_unknown_item():
    with pytest.raises(ValueError):
        E.evaluate([], {}, {}, TD, items=("NS9",))


# ══ Step 3: 창 계획 · score-eval 명령 ══════════════════════════════════
def _res(win, item, verdict, mode="첫 평가"):
    return {"strategy": f"NSE{win}_{item}_RESULT", "metrics": {"mode": mode, "verdict": verdict}}


def test_plan_window_before_first_is_none_and_first_eval():
    assert E.plan_window("2027-06-14", []) is None
    p = E.plan_window("2027-06-15", [])
    assert p["window"] == "2706"
    for it in ("NS1", "NS2"):
        got = {k: p["items"][it][k] for k in ("mode", "start", "end", "t_min", "on_short")}
        assert got == {"mode": "첫 평가", "start": "2026-11-29", "end": "2027-05-31", "t_min": 2.0, "on_short": "미룸"}


def test_plan_window_2709_redoes_only_deferred_item():
    p = E.plan_window("2027-09-15", [_res("2706", "NS1", "통과"), _res("2706", "NS2", "미룸")])
    assert p["window"] == "2709"
    assert "skip" in p["items"]["NS1"]
    ns2 = p["items"]["NS2"]
    assert (ns2["mode"], ns2["start"], ns2["end"], ns2["t_min"], ns2["on_short"]) == ("미룬 평가", "2026-11-29", "2027-08-31", 2.0, "미룸")


def test_plan_window_2712_confirm_after_pass():
    p = E.plan_window("2027-12-16", [_res("2706", "NS1", "통과"), _res("2706", "NS2", "미달")])
    ns1 = p["items"]["NS1"]
    assert (ns1["mode"], ns1["start"], ns1["end"], ns1["t_min"]) == ("확인", "2027-06-01", "2027-11-30", 2.0)
    assert "skip" in p["items"]["NS2"]


def test_plan_window_2712_remeasure_after_undecided():
    p = E.plan_window("2027-12-16", [_res("2706", "NS1", "판정 불가"), _res("2709", "NS2", "통과", "미룬 평가")])
    ns1 = p["items"]["NS1"]
    assert (ns1["mode"], ns1["start"], ns1["end"], ns1["t_min"]) == ("재측정", "2026-11-29", "2027-11-30", 2.2)
    assert p["items"]["NS2"]["mode"] == "확인"


def test_plan_window_2712_short_closes_and_closed_items_skip():
    p = E.plan_window("2027-12-16", [_res("2706", "NS1", "미룸"), _res("2709", "NS1", "미룸", "미룬 평가"),
                                     _res("2706", "NS2", "판정 불가"), _res("2712", "NS2", "통과", "재측정")])
    ns1 = p["items"]["NS1"]
    assert (ns1["mode"], ns1["end"], ns1["on_short"]) == ("미룬 평가", "2027-11-30", "판정 불가 — 자료 부족")
    assert "이미 결과" in p["items"]["NS2"]["skip"]
    p = E.plan_window("2028-03-01", [_res("2712", "NS1", "판정 불가 — 자료 부족", "미룬 평가"), _res("2712", "NS2", "통과", "확인")])
    assert all("skip" in v for v in p["items"].values())


def test_plan_window_passed_or_undecided_wait_until_2712_and_fail_closes():
    p = E.plan_window("2027-09-15", [_res("2706", "NS1", "판정 불가"), _res("2706", "NS2", "통과")])
    assert all("skip" in v for v in p["items"].values())
    p = E.plan_window("2027-12-16", [_res("2706", "NS1", "미달"), _res("2709", "NS2", "판정 불가 — 자료 부족", "미룬 평가")])
    assert all("skip" in v for v in p["items"].values())


# ── 명령: 가짜 conn · 가짜 로더 두 개 ─────────────────────────────────
from quant.brief import run as R  # noqa: E402


class _Cur:
    def __init__(self, conn):
        self.c, self.res = conn, []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        c = self.c
        s = " ".join(sql.split())
        if "from brief_scores" in s:
            c.log.append("ledger")
            self.res = [tuple(r.get(k) for k in R.LEDGER_COLS) for r in c.ledger]
        elif "strategy like 'NSE%!_RESULT'" in s:
            c.log.append("prior")
            self.res = [(e["strategy"], e["metrics"]) for e in c.exp if e["strategy"].endswith("_RESULT")]
        elif s.startswith("select distinct strategy from experiments"):
            pre = params[0].replace("!_", "_")[:-1]
            self.res = [(e["strategy"],) for e in c.exp if e["strategy"].startswith(pre)]
        elif s.startswith("select count(*) from experiments"):
            self.res = [(sum(1 for e in c.exp if not e["final"] and not e["strategy"].endswith("_LOCK")) + c.base_trials,)]
        elif s.startswith("select strategy, hypothesis"):
            self.res = [(e["strategy"], "", {}, "oos", "", "", e["metrics"], e["final"], 1, None) for e in c.exp]
        elif s.startswith("insert into experiments"):
            st = params[0]
            c.log.append(("lock" if st.endswith("_LOCK") else "result", st))
            c.exp.append({"strategy": st, "metrics": json.loads(params[6]), "final": params[7], "period": params[3]})
        else:
            raise AssertionError(s)

    def fetchall(self):
        return self.res

    def fetchone(self):
        return self.res[0] if self.res else None


class FakeConn:
    def __init__(self, ledger, exp=(), base_trials=362):
        self.ledger, self.exp, self.log, self.base_trials = ledger, list(exp), [], base_trials

    def cursor(self):
        return _Cur(self)

    def commit(self):
        pass

    def rollback(self):
        pass


def _ledger_rows(n_days=105):
    """평가 기간 안의 합성 장부(_synth와 같은 기록, 종목 키는 TEST 가짜 키, generated_at은 ISO 문자열)."""
    recs, prices, index = _synth("effect")
    rows = []
    for i, r in enumerate(recs):
        if r["brief_date"] > BRIEF_DAYS[n_days - 1]:
            continue
        rows.append({**{k: r.get(k) for k in R.LEDGER_COLS}, "id": i + 1, "generated_at": r["T"].isoformat()})
    return rows, prices, index


def _loaders(log, prices, index):
    def load_days(conn):
        log.append("load_days")
        return {"SPY": ALL_DAYS, "KOSPI": ALL_DAYS, "069500": ALL_DAYS}

    def load_prices(conn, keys, kr):
        log.append("load_prices")
        return prices, index
    return load_days, load_prices


def test_score_eval_before_2027_06_15_touches_nothing():
    conn = FakeConn(_ledger_rows()[0])
    lines = []
    ld, lp = _loaders(conn.log, {}, {})
    code = R.score_eval(conn, today="2027-06-14", load_days=ld, load_prices=lp, out=lines.append)
    assert code != 0
    assert conn.log == [] and conn.exp == []        # 장부 조회·load_days·load_prices 모두 0회
    assert "score-counts" in lines[-1] and "평가 전" in lines[-1]


def test_score_eval_2027_06_15_gate_short_no_prices_no_lock():
    rows, prices, index = _ledger_rows(n_days=40)        # 점수 있는 날 40 < 100
    conn = FakeConn(rows)
    lines = []
    ld, lp = _loaders(conn.log, prices, index)
    assert R.score_eval(conn, today="2027-06-15", load_days=ld, load_prices=lp, out=lines.append) == 0
    assert "load_days" in conn.log and conn.log.count("load_prices") == 0
    assert not any(e["strategy"].endswith("_LOCK") for e in conn.exp)
    res = {e["strategy"]: e["metrics"] for e in conn.exp}
    assert set(res) == {"NSE2706_NS1_RESULT", "NSE2706_NS2_RESULT"}
    assert all(m["verdict"] == "미룸" and m["mode"] == "첫 평가" and "평균" not in m["result"] for m in res.values())
    assert all(m["누적 시도(문서 기준)"] == 335 for m in res.values())
    assert [m["장부 기준 시도 수"] for m in res.values()] == [363, 364]
    assert all(e["final"] is False and e["period"] == "oos" for e in conn.exp)
    assert any("다음 날짜 2027-09-15" in x for x in lines)
    assert not any("TEST0" in x for x in lines)


def test_score_eval_2027_09_15_reruns_only_deferred():
    rows, prices, index = _ledger_rows(n_days=40)
    conn = FakeConn(rows, [{"strategy": "NSE2706_NS1_RESULT", "metrics": {"mode": "첫 평가", "verdict": "통과"}, "final": False},
                           {"strategy": "NSE2706_NS2_RESULT", "metrics": {"mode": "첫 평가", "verdict": "미룸"}, "final": False}])
    ld, lp = _loaders(conn.log, prices, index)
    R.score_eval(conn, today="2027-09-15", load_days=ld, load_prices=lp, out=lambda s: None)
    new = [e for e in conn.exp if e["strategy"].startswith("NSE2709")]
    assert [e["strategy"] for e in new] == ["NSE2709_NS2_RESULT"] and new[0]["metrics"]["end"] == "2027-08-31"


def test_score_eval_2027_12_16_gate_short_closes_as_insufficient():
    rows, prices, index = _ledger_rows(n_days=40)
    conn = FakeConn(rows, [{"strategy": f"NSE{w}_{i}_RESULT", "metrics": {"mode": "첫 평가", "verdict": "미룸"}, "final": False}
                           for w in ("2706", "2709") for i in ("NS1", "NS2")])
    ld, lp = _loaders(conn.log, prices, index)
    lines = []
    R.score_eval(conn, today="2027-12-16", load_days=ld, load_prices=lp, out=lines.append)
    new = [e for e in conn.exp if e["strategy"].startswith("NSE2712")]
    assert len(new) == 2 and {e["metrics"]["verdict"] for e in new} == {"판정 불가 — 자료 부족"}
    assert conn.log.count("load_prices") == 0 and any("닫음" in x for x in lines)


def test_score_eval_lock_before_prices_and_min_effect_before_mean(monkeypatch):
    rows, prices, index = _ledger_rows()
    conn = FakeConn(rows, [{"strategy": "NSE2706_NS2_RESULT", "metrics": {"mode": "첫 평가", "verdict": "미달"}, "final": False}])
    real_me, real_p = E.min_effect, E.p_value
    monkeypatch.setattr(E, "min_effect", lambda d: (conn.log.append("min_effect"), real_me(d))[1])
    monkeypatch.setattr(E, "p_value", lambda d, a: (conn.log.append("actual"), real_p(d, a))[1])
    lines = []
    ld, lp = _loaders(conn.log, prices, index)
    assert R.score_eval(conn, today="2027-06-15", load_days=ld, load_prices=lp, out=lines.append, n_shuffle=50) == 0
    seq = [x if isinstance(x, str) else x[0] + ":" + x[1] for x in conn.log]
    i_lock, i_px = seq.index("lock:NSE2706_NS1_LOCK"), seq.index("load_prices")
    assert seq.index("ledger") < seq.index("load_days") < i_lock < i_px < seq.index("min_effect") < seq.index("actual")
    assert seq[-1] == "result:NSE2706_NS1_RESULT"
    m = conn.exp[-1]["metrics"]
    assert m["verdict"] in E.VERDICTS and m["mode"] == "첫 평가" and m["t_min"] == 2.0
    assert m["누적 시도(문서 기준)"] == 335 and m["장부 기준 시도 수"] == 364
    assert "TEST0" not in json.dumps(m, ensure_ascii=False)
    text = "\n".join(lines)
    assert "TEST01" not in text and "TEST0" not in text and "NS1 결과" in text


def test_score_eval_existing_lock_stops_without_reason():
    rows, prices, index = _ledger_rows()
    lock = {"strategy": "NSE2706_NS1_LOCK", "metrics": {"locked": True}, "final": False}
    done = {"strategy": "NSE2706_NS2_RESULT", "metrics": {"mode": "첫 평가", "verdict": "미달"}, "final": False}
    conn = FakeConn(rows, [lock, done])
    ld, lp = _loaders(conn.log, prices, index)
    with pytest.raises(SystemExit):
        R.score_eval(conn, today="2027-06-15", load_days=ld, load_prices=lp, out=lambda s: None, n_shuffle=20)
    assert conn.log.count("load_prices") == 0
    conn = FakeConn(rows, [lock, done])
    ld, lp = _loaders(conn.log, prices, index)
    assert R.score_eval(conn, today="2027-06-15", load_days=ld, load_prices=lp, reason="측정 코드 오류 수정", out=lambda s: None, n_shuffle=20) == 0
    assert conn.log.count("load_prices") == 1


def test_score_eval_without_price_loader_stops_before_lock():
    rows, prices, index = _ledger_rows()
    conn = FakeConn(rows)
    ld, _ = _loaders(conn.log, prices, index)
    assert R.score_eval(conn, today="2027-06-15", load_days=ld, load_prices=None, out=lambda s: None) == 4
    assert not any(e["strategy"].endswith("_LOCK") for e in conn.exp)


def test_score_eval_rules_change_stops_with_counts_only():
    rows, prices, index = _ledger_rows()
    rows[-1] = {**rows[-1], "rules_version": "ver-b"}
    conn = FakeConn(rows)
    lines = []
    ld, lp = _loaders(conn.log, prices, index)
    assert R.score_eval(conn, today="2027-06-15", load_days=ld, load_prices=lp, out=lines.append) == 3
    assert "load_days" not in conn.log and conn.exp == [] and "바뀜" in lines[-1]
