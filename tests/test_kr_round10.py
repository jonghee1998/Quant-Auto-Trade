"""설계 #247 한국 쪽(시도 0) — K200P·KB_MIX·KR_REV20 대조 고르기. 합성 자료만."""
from __future__ import annotations

import numpy as np
import pandas as pd

from test_kr_round7 import _ctx, _synth


def test_k200p_composition_uses_previous_day_mcap():
    from quant.kr import experiments10 as X
    px, _, corp, _ = _synth(n=12, end="2011-12-31", vol=0.01)
    p, uni, ctx = _ctx(px, corp)
    _, comp = X.k200p(p, ctx.gone_day, n_top=5)
    d = pd.Timestamp(sorted(comp)[0])                                       # 첫 재구성일
    px2 = px.copy()
    px2.loc[px2["date"] == d, "mcap"] = np.where(px2.loc[px2["date"] == d, "code"] == "T00110", 9e15, 1.0)   # 당일 시총만 크게 바꿈
    p2, _, ctx2 = _ctx(px2, corp)
    _, comp2 = X.k200p(p2, ctx2.gone_day, n_top=5)
    assert comp[str(d.date())] == comp2[str(d.date())]


def test_mix_band_hand_calculation():
    from quant.kr import experiments2 as E2
    from quant.kr import experiments10 as X
    i = pd.DatetimeIndex(["2015-01-31", "2015-02-28", "2015-03-31"])
    kr = pd.Series([1.0, 0.0, 0.0], index=i)                                # 한국이 첫 달 두 배 → 몫이 25% 넘어 되맞춤
    sp = pd.Series([0.0, 0.0, 0.0], index=i)
    r = X.mix_band(kr, sp, div=0.0)
    S = 0.8e8 * (1 - E2.US_COST)
    K = 0.2e8 * (1 - X.K_COST) * 2 * (1 - X.K_FEE_Y / 12)
    x = K - (S + K) * 0.2
    K -= x
    S += x * (1 - X.K_COST) * (1 - E2.US_COST)
    basis = 0.8e8 * (1 - E2.US_COST) + x * (1 - X.K_COST) * (1 - E2.US_COST)
    K *= (1 - X.K_FEE_Y / 12) ** 2
    final = S * (1 - E2.US_COST) - E2.US_TAX * max(S * (1 - E2.US_COST) - basis - E2.US_FREE, 0) + K * (1 - X.K_COST)
    assert np.isclose(r["after_tax_cagr"], (final / 1e8) ** 4 - 1)
    sp_only = X.mix_band(kr, sp, w_kr=0.0)
    assert np.isclose(sp_only["after_tax_cagr"], ((1 - E2.US_COST) ** 2) ** 4 - 1)


def test_candidate_features_ignore_prices_after_g_plus_1():
    from quant.kr import experiments10 as X
    px, _, corp, _ = _synth(n=12, end="2013-12-31", vol=0.01)
    p, uni, ctx = _ctx(px, corp)
    peers = lambda c, d: np.array([1, 2, 4])  # noqa: E731
    a = X.cand_features(ctx.A, ctx.gone_day, peers, 3, 400)
    A2 = ctx.A.copy()
    A2[402:] = np.nan
    b = X.cand_features(A2, ctx.gone_day, peers, 3, 400)
    assert np.allclose(a, b)


def test_kb_verdict_rules():
    from quant.kr import experiments10 as X
    low = {"a": {"mix": {"after_tax_cagr": 0.08, "mdd": -0.10}, "sp": {"after_tax_cagr": 0.10, "mdd": -0.11}}}
    assert X.kb_verdict(low).startswith("한국 몫 0")
    good = {"a": {"mix": {"after_tax_cagr": 0.099, "mdd": -0.05}, "sp": {"after_tax_cagr": 0.10, "mdd": -0.10}}}
    assert X.kb_verdict(good).startswith("분산 용도")


def test_k200p_uses_market_at_the_time():
    from quant.kr import experiments10 as X
    px, _, corp, _ = _synth(n=8, end="2011-12-31", vol=0.01)
    p, uni, ctx = _ctx(px, corp)
    kos = np.ones((len(p.dates), len(p.codes)), dtype=bool)
    kos[:, 0] = False                                                       # 첫 종목은 그때 코스닥
    _, comp = X.k200p(p, ctx.gone_day, n_top=8, kospi_at=kos)
    assert all(p.codes[0] not in v for v in comp.values())


def test_paired_rev_says_cannot_tell_without_power():
    from quant.kr import experiments10 as X
    px, _, corp, _ = _synth(n=12, end="2013-12-31", vol=0.03)
    p, uni, ctx = _ctx(px, corp)
    peers = lambda c, d: np.array([k for k in range(12) if k != c][:6])  # noqa: E731
    up = pd.DataFrame({"ci": [1, 2, 3], "f": [300, 400, 500], "sig_i": [301, 401, 501]})
    ctrl = pd.DataFrame({"ci": [5, 6, 7, 8], "sig_i": [303, 402, 499, 305], "f_of": [300, 400, 500, 300], "ci_of": [1, 2, 3, 9]})
    r = X.paired_rev(up, ctrl, ctx, peers)
    assert r["짝"] == 3 and r["결론"].startswith("판정 불가")              # 같은 날 다른 사건(ci 9)의 대조는 짝에 섞이지 않는다
