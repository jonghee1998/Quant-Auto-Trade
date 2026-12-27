"""한국 종목 순위 3차(검산·분해) 테스트: 합성 시세·가짜 종목만."""
import numpy as np
import pandas as pd
import pytest

from quant.kr import experiments as E
from quant.kr import experiments3 as E3
from quant.kr import lab as L
from quant.kr import panel as P
from tests.test_kr_lab import QUIET, synth


def tiny_panel():
    dates = pd.bdate_range("2021-01-04", periods=12)
    rows = []
    for code, base in (("TEST010", 1000.0), ("TEST020", 2000.0), ("TEST030", 3000.0), ("TEST040", 4000.0), ("TEST050", 5000.0)):
        close = base
        for i, d in enumerate(dates):
            ret, shares = 0.01, 1e6
            if code == "TEST020" and i == 5:
                ret = 0.40                                       # ① 하루 +40%
            if code == "TEST030" and 2 <= i <= 7:
                continue                                         # ② 6거래일 거래 없음 → 8번째 날 재개
            if code == "TEST040" and i >= 6:
                shares = 2e6                                     # ③ 주식수 2배
            close = close * (1 + ret)
            px = close * (0.9 if code == "TEST050" and i == 9 else 1.0)   # ④ 등락률은 +1%인데 종가는 −9%
            rows.append((d, code, "가짜종목" + code[-3:], "KOSPI", px, px, px, ret, 1e9, shares, px * shares))
    return P.Panel.build(pd.DataFrame(rows, columns=["date", "code", "name", "market", "close", "high", "low", "ret", "value", "shares", "mcap"]))


def test_suspicious_days_four_kinds_and_no_peeking():
    p = tiny_panel()
    s = E3.suspicious(p)
    d = p.dates
    assert bool(s["big"].loc[d[5], "TEST020"]) and s["big"].to_numpy().sum() == 1
    assert bool(s["resume"].loc[d[8], "TEST030"]) and s["resume"].to_numpy().sum() == 1
    assert bool(s["shares"].loc[d[6], "TEST040"]) and s["shares"].to_numpy().sum() == 1
    assert bool(s["mismatch"].loc[d[9], "TEST050"]) and not s["any"]["TEST010"].any()
    cut = P.Panel.build(pd.concat([p.close.stack().rename("close"), p.ret.stack().rename("ret"), p.shares.stack().rename("shares"), p.value.stack().rename("value"),
                                   p.mcap.stack().rename("mcap")], axis=1).reset_index().rename(columns={"level_0": "date", "level_1": "code"})
                        .assign(name="가짜종목", market="KOSPI").query("date <= @d[7]"))
    pd.testing.assert_frame_equal(E3.suspicious(cut)["any"], s["any"].loc[:d[7]], check_freq=False)      # 뒤 날짜를 지워도 그날까지 표시는 같다
    assert E3.match_rate(p, s["any"]) > 0.9
    p0 = E3.with_returns(p, p.ret.mask(s["any"] & p.ret.notna(), 0.0))
    assert p0.ret.loc[d[5], "TEST020"] == 0 and p0.adj.loc[d[5], "TEST020"] == pytest.approx(p0.adj.loc[d[4], "TEST020"])
    assert E3.with_returns(p, p.ret.clip(-0.3, 0.3)).ret.max().max() == pytest.approx(0.3)


def toy_month(t, rank, px, R, **kw):
    n = len(rank)
    m = {"t": pd.Timestamp(t), "rank": np.array(rank, dtype=float), "px": np.array(px, dtype=float), "R": np.array(R, dtype=float), "can_buy": np.ones(n, dtype=bool),
         "can_sell": np.ones(n, dtype=bool), "dead": np.zeros(n, dtype=bool), "val20": np.full(n, 1e12), "sector": np.arange(n) % 2}
    m.update({k: np.array(v) for k, v in kw.items()})
    return m


def test_lots_book_rules():
    rank = [0.9, 0.8, 0.7, 0.6, 0.1]
    px = [1000.0, 1000.0, 1000.0, 6_000_000.0, 1000.0]           # 넷째는 칸 금액(500만)보다 비싸 뽑기에서 빠진다, 다섯째는 순위가 낮아 안 뽑힌다
    m1 = toy_month("2021-01-29", rank, px, [0.1, 0.0, 0.0, 0.0, 0.0], can_buy=[True, False, True, True, True])     # 둘째는 상한가 → 못 산다(그 칸은 현금)
    m2 = toy_month("2022-01-31", [0.1, 0.8, 0.05, 0.6, 0.1], px, [0.0] * 5, can_sell=[True, True, False, True, True])   # 첫째는 순위가 떨어져 판다, 셋째는 하한가 → 못 판다
    a = L.lots_book([m1, m2], n=2, capital=1e7, seed=0, tax_by_year={2022: 0.0023})
    b = L.lots_book([m1, m2], n=2, capital=1e7, seed=0, tax_by_year={2022: 0.0023})
    assert np.array_equal(a["net"], b["net"]) and a["held"] <= 2 and a["cash"] >= 0 and a["no_buy"] == 1.0   # 씨앗이 같으면 결과가 같다
    c = L.lots_book([m1, m2], n=2, capital=1e7, seed=0, tax_by_year={2022: 0.0})
    assert c["net"][1] >= a["net"][1]                             # 거래세가 해마다 다르게 붙는다
    z = L.lots_book([toy_month("2021-01-29", [0.9, 0.9], [6e6, 7e6], [0.5, 0.5])], n=2, capital=1e7, seed=1)
    assert z["held"] == 0 and z["net"][0] == 0 and z["cash"] == 1.0    # 1주도 못 사면 현금
    pair = L.lots_book([m1, m2], n=2, capital=1e7, seed=0, screen=False)
    assert pair["turn"] == 0 or pair["held"] >= a["held"] - 1     # 짝은 순위가 떨어져도 팔지 않는다
    many = [toy_month("2021-01-29", np.linspace(0.31, 1, 40), [1000.0] * 40, [0.0] * 40)]
    s = L.lots_book(many, n=10, capital=1e7, seed=3, stratify=True)
    assert s["held"] == 10 and s["maxw"] <= 0.11                  # 업종 칸 배분의 합 = N


def test_exclusion_allowed_mask_and_hac():
    me = list(pd.to_datetime(["2021-01-29", "2021-02-26"]))
    codes = [f"TEST{i:02d}" for i in range(10)]
    R = pd.DataFrame([[-0.2, -0.1] + [0.01] * 7 + [0.5]] * 2, index=me, columns=codes)
    yes = pd.DataFrame(True, index=me, columns=codes)
    mk = L.Market(me, R, yes.copy(), yes.copy(), ~yes, R * 0 + 1)
    s = {t: pd.DataFrame({"score": np.arange(10.0)}, index=codes) for t in me}
    base = L.exclusion(s, mk, drop=0.2)
    pd.testing.assert_frame_equal(base, L.exclusion(s, mk, drop=0.2, allowed=None, mask=None))      # 안 주면 이전과 같다
    half = L.exclusion(s, mk, drop=0.2, allowed={t: codes[:6] for t in me})
    assert (half["held"] == 4).all()                              # 순위는 전체 기준, 드는 대상만 좁힌다(02~05)
    mask = pd.DataFrame(False, index=me, columns=codes)
    mask["TEST09"] = True
    assert L.exclusion(s, mk, drop=0.2, mask=mask)["gross"].iloc[0] == pytest.approx(0.01)        # +50% 종목-달을 뺀다
    assert L.bench_eq({t: pd.Index(codes) for t in me}, mk, mask=mask).iloc[0] < L.bench_eq({t: pd.Index(codes) for t in me}, mk).iloc[0]
    rng = np.random.default_rng(0)
    x = rng.standard_normal(200)
    b, t = L.ols_hac(0.5 + 2 * x + 0.1 * rng.standard_normal(200), np.column_stack([np.ones(200), x]), 3)
    assert b[0] == pytest.approx(0.5, abs=0.05) and b[1] == pytest.approx(2, abs=0.05) and t[1] > 20


def test_conclude_rules():
    ok = {f"K3_A{i}": True for i in range(1, 6)}
    pp, q = {"K3_P1": False, "K3_P2": True, "K3_P3": True, "K3_P4": True}, {"K3_P1": 0.0, "K3_P2": 0.0010, "K3_P3": 0.0008, "K3_P4": 0.0012}
    assert E3.conclude(0.0030, ok, 0.99, True, True, pp, q, True, {})["code"] == "오류"
    assert E3.conclude(0.0046, {**ok, "K3_A2": False}, 0.99, True, True, pp, q, True, {})["code"] == "다"
    assert E3.conclude(0.0046, ok, 0.97, True, True, pp, q, True, {})["code"] == "다"
    c = E3.conclude(0.0046, ok, 0.99, True, True, pp, q, True, {"defensive": True})
    assert c["code"] == "나" and c["shape"] == "K3_P3" and "방어형(덜 빠지는 성질)" in c["labels"]   # 차이 0.05%p 미만이면 종목 수 적은 쪽
    g = E3.conclude(0.0046, ok, 0.99, False, True, pp, q, True, {"small_only": True})
    assert g["code"] == "가" and any("고유 효과" in x for x in g["labels"]) and "소형주 의존" in g["labels"]
    assert E3.conclude(0.0046, ok, None, True, True, pp, q, False, {})["code"] == "가"                # 주식수 자료가 없으면 (가)까지만
    assert E3.conclude(0.0046, ok, 0.99, True, True, {k: False for k in pp}, q, True, {})["code"] == "가"
    assert E3.N_TRIALS == 283 and E3.PLAN_ISSUE == 134 and len(E3.NAMES) == 15


def test_round3_runs_dev_only_without_codes():
    px, fund, corp, _ = synth(n_codes=120, n_days=700)
    px["shares"] = px["mcap"] / px["close"]
    old = dict(E.PERIODS), dict(E.UNIV)
    E.PERIODS["dev"], E.UNIV = ("2021-01-01", "2022-03-31", "2022-05"), {"min_mcap": 1e11, "min_value": 1e9}
    try:
        with pytest.raises(SystemExit):
            E3.run_round(px.copy(), fund, corp, None, period="valid", ids={"K3"}, sha="test", log=QUIET, seeds=3)
        res = E3.run_round(px.copy(), fund, corp, None, period="dev", ids={"K3"}, sha="test", log=QUIET, seeds=3)
    finally:
        E.PERIODS.clear(); E.PERIODS.update(old[0]); E.UNIV = old[1]
    rows = {r["id"]: r for r in res["json"]["rows"]}
    assert {"BE2", "K3_A1", "K3_A5", "K3_D1", "K3_D2", "K3_P1", "K3_P4"} <= set(rows) and res["json"]["conclusion"]["code"] in {"오류", "가", "나", "다"}
    assert rows["K3_A1"]["excess"] == pytest.approx(rows["BE2"]["excess"])                             # ±30% 넘는 날이 없으면 자르기는 아무것도 안 바꾼다
    assert "가짜종목" not in res["md"] and "T0001" not in str(res["json"]) and res["json"]["meta"]["data_cut"] < "2022-06"
