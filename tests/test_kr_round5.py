"""한국 5차(설계 #159) 테스트: 가짜 종목·합성 시세만, 인터넷·DB 접속 없음."""
import numpy as np
import pandas as pd
import pytest

from quant.kr import experiments5 as E5
from quant.kr import lab as L
from quant.kr import panel as P

QUIET = lambda s: None  # noqa: E731


def months(n, start="2011-01-31"):
    return pd.DatetimeIndex(pd.date_range(start, periods=n, freq="ME"))


def test_tax_table_matches_law_by_year():
    """2019-06-03 전 0.30%(코스피는 농특세 포함) → 2019년 전체를 0.30%로(불리한 쪽). 이후 연도도 설계대로."""
    assert all(E5.TAX_BY_YEAR[y] == 0.0030 for y in range(2010, 2020))
    assert E5.TAX_BY_YEAR[2020] == 0.0025 and E5.TAX_BY_YEAR[2021] == 0.0023
    assert E5.TAX_BY_YEAR[2023] == 0.0020 and E5.TAX_BY_YEAR[2024] == 0.0018
    assert E5.TAX_BY_YEAR[2025] == 0.0015 and E5.TAX_BY_YEAR[2026] == 0.0020   # 2026년 환원


def test_price_limit_switches_on_2015_06_15():
    """가격제한폭: 2015-06-15 전 ±15%, 그 뒤 ±30%. 같은 +20% 상승이 날짜에 따라 상한가인지 달라진다."""
    dates = pd.DatetimeIndex(["2015-06-12", "2015-06-16"])
    codes = pd.Index(["TEST01"])
    f = lambda v: pd.DataFrame([[v]] * 2, index=dates, columns=codes)  # noqa: E731
    close = f(1200.0)
    pan = P.Panel(dates, codes, f(0.20), f(1.2), close, f(1e9), f(1e11), f(True),
                  pd.Series(["KOSPI"], index=codes), pd.Series([True], index=codes), high=close, low=close)
    assert not bool(pan.limit_flags(0)[0].iloc[0])        # 옛 제도(±15%): +20%는 상한가 → 못 산다
    assert bool(pan.limit_flags(1)[0].iloc[0])            # 새 제도(±30%): 상한가가 아니다 → 살 수 있다
    assert bool(pan.limit_flags(0, lim=0.295)[0].iloc[0])  # lim을 직접 주면 그 값을 쓴다(1~4차 동작 유지)

    down = P.Panel(dates, codes, f(-0.20), f(0.8), f(800.0), f(1e9), f(1e11), f(True),
                   pd.Series(["KOSPI"], index=codes), pd.Series([True], index=codes), high=f(800.0), low=f(800.0))
    assert not bool(down.limit_flags(0)[1].iloc[0])        # 옛 제도: −20%는 하한가 → 못 판다
    assert bool(down.limit_flags(1)[1].iloc[0])


def test_section_b_decided_by_data_only():
    """구간 B 시작은 재무 보유율로만 정한다 — 수익을 보지 않는다."""
    ms = list(months(10))
    ds = L.Dataset(dates=ms)
    for i, t in enumerate(ms):
        share = 0.5 if i < 4 else 0.9
        ds.meta[t] = {"n": 100, "ttm_share": share, "sector_share": 0.95, "sue_share": share}
    out = E5.section_b(ds, ms)
    assert out["start"] == ms[4] and out["months"] == 6
    ds.meta[ms[7]]["sue_share"] = 0.5                                    # 한쪽만 모자라도 그 달은 후보가 아니다
    assert E5.section_b(ds, ms)["start"] == ms[4]
    for t in ms:
        ds.meta[t]["ttm_share"] = 0.1
    assert E5.section_b(ds, ms)["start"] is None                         # 끝까지 모자라면 재무 실험 없음


def test_min_effect_formula_and_crisis_window():
    d = pd.Series([0.01] * 100)                                          # 분산 0 → 최소 효과 0
    assert E5.min_effect(d, 100)["mde"] == pytest.approx(0.0, abs=1e-12)
    rng = np.random.RandomState(1)
    d2 = pd.Series(rng.normal(0, 0.02, 100))
    mde = E5.min_effect(d2, 100)
    assert mde["mde"] == pytest.approx((2.0 + 0.84) * d2.std(ddof=1) / 10, rel=1e-6)

    base = pd.Series([0.02, 0.03, -0.20, -0.10, 0.05, 0.04], index=months(6))
    win = E5.crisis_window(base)
    assert win == (base.index[2], base.index[3])                         # 고점 다음 달 ~ 저점 달
    kept = E5.drop_crisis(pd.Series(1.0, index=base.index), win)
    assert len(kept) == 4 and base.index[2] not in kept.index


def test_judge_c1_three_branches():
    se = 0.0020
    assert E5.judge_c1({"excess": 0.0060, "t": 2.5, "se": se, "months": 43})["code"] == "재현"
    assert E5.judge_c1({"excess": -0.0010, "t": -0.3, "se": se, "months": 43})["code"] == "반증"
    assert E5.judge_c1({"excess": 0.0010, "t": 0.5, "se": 0.0001, "months": 43})["code"] == "반증"   # 절반에도 못 미친다고 90% 확신
    assert E5.judge_c1({"excess": 0.0030, "t": 1.2, "se": 0.0030, "months": 43})["code"] == "애매"
    assert E5.judge_c1({"excess": 0.0060, "t": 3.0, "se": se, "months": 20})["code"] == "판정 불가"   # 36달 미만
    assert E5.judge_c1(None)["code"] == "판정 불가"


def test_seal_ready_needs_every_rule():
    m = {"mdd": -0.20, "base_mdd": -0.19, "down": {"mean": -0.03, "base": -0.035}, "excess_no_crisis": 0.004,
         "half1": 0.003, "half2": 0.005, "vs_cap": 0.0030}
    extra = {"stress": {"비용 2배": 0.002, "지연": 0.001}, "r6": 0.004, "r4": 0.003, "g4": True}
    assert E5.seal_ready(m, extra)["pass"]
    assert not E5.seal_ready(dict(m, excess_no_crisis=-0.001), extra)["pass"]      # 위기 하나 빼면 사라지는 효과
    assert not E5.seal_ready(dict(m, mdd=-0.30), extra)["pass"]                    # 낙폭이 3%p 넘게 깊다
    assert not E5.seal_ready(m, dict(extra, r4=-0.001))["pass"]                    # 한쪽 쏠림
    assert not E5.seal_ready(m, dict(extra, stress={"비용 2배": -0.001}))["pass"]   # 비용 2배에서 사라짐
    assert not E5.seal_ready(m, dict(extra, g4=False))["pass"]                     # 자료 관문


def test_conclusions_cover_registered_branches():
    e2_fail = {"inside": False, "rest": False, "shape": False, "seal": False}
    e2_def = {"inside": True, "rest": False, "shape": False, "seal": False}
    e2_seal = {"inside": True, "rest": True, "shape": True, "seal": True}

    txt = " ".join(E5.conclusions({"code": "재현", "why": ""}, {"pass": True, "fails": []}, e2_fail, {}, []))
    assert "봉인(2025-07~) 열 자격" in txt and "거르기를 완전히 닫는다" in txt

    txt = " ".join(E5.conclusions({"code": "재현", "why": ""}, {"pass": False, "fails": ["낙폭"]}, e2_def, {}, []))
    assert "자동매매 후보에서 닫는다" in txt and "한국 종목 순위 트랙을 닫는다" in txt    # 둘 다 자격 없음

    txt = " ".join(E5.conclusions({"code": "애매", "why": ""}, None, e2_def, {}, []))
    assert "2028-07 이후에 한 번만" in txt

    txt = " ".join(E5.conclusions({"code": "반증", "why": ""}, None, e2_def, {}, []))
    assert "재무 계열을 닫는다" in txt

    txt = " ".join(E5.conclusions({"code": "판정 불가", "why": "구간 B 20달"}, None, e2_seal, {}, ["방어형"]))
    assert "참고'로만" in txt and "거르기 봉인 자격 충족" in txt and "한국 종목 순위 트랙을 닫는다" not in txt
    assert "딱지: 방어형" in txt


def test_judge_e2_gates():
    m = {"excess": 0.0030, "t": 2.5, "stress": {"슬리피지": 0.0025, "사라짐": 0.0022}}
    bh = {"alpha": 0.0020, "alpha_t": 2.2, "excess_no_crisis": 0.001}
    p4 = {"excess_med": 0.0025, "t": 2.1, "plus_share": 0.85}
    out = E5.judge_e2(m, bh, p4, mix_ok=True, cap_ok=True)
    assert out == {"inside": True, "rest": True, "shape": True, "seal": True}
    assert not E5.judge_e2(dict(m, stress={"슬리피지": 0.0010}), bh, p4, True, True)["inside"]   # 스트레스에서 문턱 아래
    assert not E5.judge_e2(m, dict(bh, alpha=0.0005), p4, True, True)["rest"]
    assert not E5.judge_e2(m, bh, dict(p4, plus_share=0.5), True, True)["seal"]
    assert not E5.judge_e2(m, bh, p4, mix_ok=False, cap_ok=True)["seal"]


def test_labels_defensive_and_small_only():
    m = {"up_diff": 0.0005}
    assert "방어형" in " ".join(E5.labels_of(m, None))
    assert "소형주 의존" in " ".join(E5.labels_of(m, {"excess": -0.001}))
    assert E5.labels_of({"up_diff": 0.005}, {"excess": 0.003}) == []


def test_second_run_is_refused():
    """밖 표본은 한 번만 쓴다 — 장부에 K5 결과가 있으면 거부."""
    class Cur:
        def __init__(self, rows):
            self.rows = rows

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def execute(self, *a):
            pass

        def fetchall(self):
            return self.rows

    class Conn:
        def __init__(self, rows):
            self.rows = rows

        def cursor(self):
            return Cur(self.rows)

    assert E5.already_run(Conn([("K5_C1",), ("K5_E2",)])) == ["K5_C1", "K5_E2"]
    assert E5.already_run(Conn([])) == []
    assert E5.already_run(None) == []

    px = pd.DataFrame({"date": ["2011-01-03"], "code": ["TEST01"], "close": [1000.0], "ret": [0.0], "volume": [1.0],
                       "value": [1e9], "mcap": [1e11], "market": ["KOSPI"], "name": ["가짜종목A"]})
    with pytest.raises(SystemExit, match="한 번만"):
        E5.run_round(px, pd.DataFrame(), pd.DataFrame(), Conn([("K5_C1",)]), period="oos", ids={"K5"}, sha="x", log=QUIET)
    with pytest.raises(SystemExit, match="밖 표본"):
        E5.run_round(px, pd.DataFrame(), pd.DataFrame(), None, period="dev", ids={"K5"}, sha="x", log=QUIET)


def test_fill_ratio_reports_order_vs_turnover():
    """체결 진단: 주문금액 ÷ 20일 평균 거래대금."""
    ms = months(2)
    codes = pd.Index(["TEST01", "TEST02"])
    val = pd.DataFrame([[1e9, 5e8]] * 2, index=ms, columns=codes)
    mk = L.Market(list(ms), pd.DataFrame(0.0, index=ms, columns=codes), None, None, None, None, None, val)
    out = E5.fill_ratio(mk, list(ms), {t: codes for t in ms}, 30, capital=3e7)
    assert out["주문금액"] == pytest.approx(1e6)
    assert out["중앙값"] == pytest.approx(0.0015, rel=1e-6)              # (1e6/1e9 + 1e6/5e8)/2 의 중앙값
    assert out["최악 달의 최악 종목"] == pytest.approx(0.002, rel=1e-6)


def test_cash_mix_keeps_equity_share():
    cap = pd.Series([0.10, -0.10], index=months(2))
    rf = pd.Series([0.002, 0.002], index=cap.index)
    mix = E5.cash_mix(cap, rf)
    assert mix.iloc[0] == pytest.approx(0.10 * E5.MIX_W + 0.002 * (1 - E5.MIX_W))
    assert E5.cash_mix(cap, None).iloc[1] == pytest.approx(-0.10 * E5.MIX_W)


def test_g0_uses_uncut_prices():
    """G0는 개발 구간(2021~2024)을 다시 계산하는 검산이다 → 밖 표본용으로 끊은 시세가 아니라 끊지 않은 시세를 받아야 한다."""
    import inspect
    src = inspect.getsource(E5.run_round)
    assert "px_all = px" in src and "g0_replication(px_all" in src
    assert src.index("px_all = px") < src.index("px = px[px[\"date\"] <= cut]")   # 끊기 전에 원본을 따로 둔다


def test_short_section_b_is_not_a_hard_stop():
    """구간 B가 36달 미만이면 '재무 계열 판정 불가'로 가야 한다 — 관문 미달로 전체를 멈추면 안 된다(설계 #159 사전 등록 갈래)."""
    import inspect
    src = inspect.getsource(E5.run_round)
    g2 = src[src.index('gates["G2 후보 수"]'):src.index('gates["G3')]
    cond = g2[g2.index('"pass"'):g2.index("}\n")]
    assert "36" not in cond                                              # 36달 조건이 관문 통과 조건에 들어가면 안 된다
    assert "med_univ >= 100" in cond and "len(months_a) >= 60" in cond
    assert 'if len(months_b) >= 36:' in src                              # 재무 실험은 그때만 돌린다
    assert E5.judge_c1({"excess": 0.01, "t": 5.0, "se": 0.001, "months": 31})["code"] == "판정 불가"


def test_alpha_on_returns_t_value_not_alpha_over_t():
    """첫 5차 실행에서 알파 t가 0.0으로 찍혔다: ols_hac가 주는 t값을 표준오차로 잘못 알고 다시 나눴다.
    알파가 뚜렷한 합성 자료에서 t가 크게 나와야 하고, 알파가 없으면 작아야 한다."""
    rng = np.random.RandomState(7)
    x = pd.Series(rng.normal(0.0, 0.04, 120), index=months(120))
    y = 0.004 + 1.0 * x + pd.Series(rng.normal(0.0, 0.005, 120), index=x.index)
    out = E5.alpha_on(y, x)
    assert out["alpha"] == pytest.approx(0.004, abs=0.0015) and out["beta"] == pytest.approx(1.0, abs=0.05)
    assert out["alpha_t"] > 5.0                                          # 0.004 ÷ (0.005/√120) ≈ 8.8
    flat = E5.alpha_on(1.0 * x + pd.Series(rng.normal(0.0, 0.005, 120), index=x.index), x)
    assert abs(flat["alpha_t"]) < 3.0
    assert E5.alpha_on(y.iloc[:5], x.iloc[:5]) == {"alpha": None, "alpha_t": None, "beta": None}


class FakeLedgerDb:
    """실험 장부(experiments 표) 흉내: 넣은 줄을 기억한다. DB 접속 없음."""

    def __init__(self, rows=()):
        self.rows, self.commits = [dict(r) for r in rows], 0
        self._out = []

    def cursor(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, args=()):
        q = " ".join(sql.split())
        if q.startswith("insert into experiments"):
            self.rows.append({"strategy": args[0], "params": args[2], "period": args[3], "final": args[7]})
            self._out = []
        elif "like" in q:
            pre = args[0].replace("!_", "_").rstrip("%")
            self._out = sorted({(r["strategy"],) for r in self.rows if r["strategy"].startswith(pre)})
        elif q.startswith("select count(*)"):                           # DbRegistry.trials()
            self._out = [(sum(1 for r in self.rows if r["strategy"] == args[0] and not r.get("final", False)),)]
        elif q.startswith("select exists"):                             # DbRegistry.has_final()
            self._out = [(any(r["strategy"] == args[0] and r.get("final", False) for r in self.rows),)]
        else:                                                           # DbRegistry.all()
            self._out = [(r["strategy"], "", "{}", r.get("period", "oos"), "", "", "{}", r.get("final", False), 1, None) for r in self.rows]

    def fetchall(self):
        return self._out

    def fetchone(self):
        return self._out[0]

    def commit(self):
        self.commits += 1


def test_oneshot_lock_is_written_before_any_number():
    """판정 #170: 한 번만 재는 실행은 숫자를 계산하기 전에 잠근다. 잠겨 있으면 사람이 이유를 적어야 다시 돈다."""
    from quant.kr import oneshot
    db = FakeLedgerDb()
    assert oneshot.taken(db, "K9") == []
    oneshot.acquire(db, "K9", plan=999, period="oos", sha="abc1234")
    assert [r["strategy"] for r in db.rows] == ["K9_LOCK"] and db.commits >= 1      # 결과가 하나도 없어도 잠금은 남는다
    with pytest.raises(SystemExit, match="이미 잠겨 있다"):
        oneshot.acquire(db, "K9", plan=999, period="oos", sha="abc1234")           # 기록에 실패한 실행 뒤에도 다시 돌 수 없다
    oneshot.acquire(db, "K9", plan=999, period="oos", sha="abc1234", reason="결과 기록 단계의 제약 오류")
    assert len(db.rows) == 2 and "제약 오류" in db.rows[1]["params"]                 # 다시 돌린 이유가 장부에 남는다
    assert oneshot.taken(FakeLedgerDb([{"strategy": "K90_X"}]), "K9") == []          # 이름이 비슷한 다른 실행은 세지 않는다
    with pytest.raises(SystemExit, match="잠글 수 없다"):
        oneshot.acquire(None, "K9", plan=999, period="oos", sha="abc1234")          # 장부가 없으면 한 번뿐인 측정을 돌리지 않는다


def test_lock_rows_are_not_counted_as_trials():
    """잠금 줄은 가설이 아니다 — 시도 수(DSR의 N)에 넣지 않는다. 조건 문장은 한 곳(oneshot.NOT_LOCK)에만 두고, DB 테스트가 같은 문장으로 실제 동작을 확인한다."""
    import pathlib

    from quant.kr import experiments2 as E2
    from quant.kr import oneshot

    seen = []

    class Conn:
        def cursor(self):
            return self

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def execute(self, sql, args=()):
            seen.append(" ".join(sql.split()))

        def fetchone(self):
            return (7,)

    assert E2._db_trials(Conn()) == 7
    assert seen == ["select count(*) from experiments where not final and " + oneshot.NOT_LOCK]
    assert oneshot.NOT_LOCK in pathlib.Path("tests/db/40_oneshot_lock.test.sql").read_text(encoding="utf-8")
    db = FakeLedgerDb()
    oneshot.acquire(db, "K9", plan=999, period="oos", sha="abc1234")
    assert db.rows[0]["strategy"].endswith(oneshot.LOCK) and db.rows[0]["final"] is False   # oos 구간에서는 final을 켤 수 없다(DB 제약) — 이름으로 가려낸다


def test_seed_t_is_not_part_of_the_shape_rule():
    """판정 #170: 씨앗 200개의 t는 같은 달 수익을 여러 번 센 값이라 뜻이 없다 — 모양 판정은 차이 중앙값과 플러스 씨앗 비율만 본다."""
    m = {"excess": 0.0030, "t": 2.5, "stress": {"슬리피지": 0.0025}}
    bh = {"alpha": 0.0020, "alpha_t": 2.2, "excess_no_crisis": 0.001}
    assert E5.judge_e2(m, bh, {"excess_med": 0.0025, "plus_share": 0.85}, True, True)["shape"]          # t가 없어도 된다
    assert not E5.judge_e2(m, bh, {"excess_med": 0.0015, "plus_share": 0.99, "t": 15.1}, True, True)["shape"]   # t가 아무리 커도 중앙값이 모자라면 안 된다


def test_cap_weight_book_treats_untradable_like_the_strategy():
    """판정 #170: 기준선도 전략과 같은 장부로 — 못 파는 종목은 계속 들고 비용을 문다. 시총 비중으로 사는지도 본다."""
    t0, t1 = pd.Timestamp("2021-01-29"), pd.Timestamp("2021-02-26")
    base = {"px": np.ones(4), "dead": np.zeros(4, bool), "val20": np.ones(4), "sector": np.zeros(4, int), "mcap": np.array([4e11, 3e11, 2e11, 1e11])}
    m0 = dict(base, t=t0, rank=np.array([0.9, 0.6, 0.4, 0.1]), R=np.array([0.10, 0.0, 0.0, -0.20]), can_buy=np.ones(4, bool), can_sell=np.ones(4, bool))
    m1 = dict(base, t=t1, rank=np.array([0.9, 0.6, 0.4, np.nan]), R=np.zeros(4), can_buy=np.ones(4, bool), can_sell=np.array([True, True, True, False]))
    one = L.cap_book([m0])
    cost = L.FEE + L.SLIP
    gross = 0.4 * 0.10 + 0.1 * -0.20
    assert one["net"][0] == pytest.approx((1 + gross) / (1 + cost) - 1, abs=1e-9)        # 시총 비중 0.4·0.3·0.2·0.1로 샀고 사는 비용을 물었다
    two = L.cap_book([m0, m1])
    assert two["held"] == pytest.approx(4.0)                                             # 후보에서 빠졌지만 못 파는 종목을 계속 든다
    sellable = L.cap_book([m0, dict(m1, can_sell=np.ones(4, bool))])
    assert sellable["net"][1] < 0 and two["net"][1] == pytest.approx(0.0, abs=1e-12)     # 팔 수 있으면 파는 비용이 나가고, 못 팔면 매매가 없다
