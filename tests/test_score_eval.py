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
