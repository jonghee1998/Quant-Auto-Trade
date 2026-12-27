"""계좌 종류별 세후 비교(계산만) — 손 계산."""
from __future__ import annotations

import numpy as np

from quant.tax.accounts import DIV_TAX, OVS_FREE, OVS_GAIN, Plan, compare, domestic_general, isa, overseas, pension


def test_zero_return_means_no_tax_anywhere():
    p = Plan(yearly=1_000_000, years=3, r=0.0, d=0.0, fee=0.0)
    for f in (overseas, domestic_general, isa):
        assert np.isclose(f(p)["손에 쥠"], 3_000_000)
    assert np.isclose(pension(p)["손에 쥠"], 3_000_000 * (1 - 0.055) + 3_000_000 * 0.132)


def test_overseas_one_year_hand_calc_and_harvest_helps():
    p = Plan(yearly=100_000_000, years=1, r=0.10, d=0.0, fee=0.0, sell_years=1)
    want = 110_000_000 - OVS_GAIN * (10_000_000 - OVS_FREE)
    assert np.isclose(overseas(p)["손에 쥠"], want)
    q = Plan(yearly=10_000_000, years=10, r=0.08, d=0.0, fee=0.0, sell_years=1)
    assert overseas(q, harvest=True)["손에 쥠"] > overseas(q)["손에 쥠"]


def test_domestic_general_one_year_under_threshold():
    p = Plan(yearly=10_000_000, years=1, r=0.10, d=0.0, fee=0.0, sell_years=1)
    assert np.isclose(domestic_general(p)["손에 쥠"], 11_000_000 - DIV_TAX * 1_000_000)


def test_isa_tax_only_above_free_limit():
    p = Plan(yearly=20_000_000, years=1, r=0.05, d=0.0, fee=0.0, isa_cycle=5)
    gain = 1_000_000                                                        # 200만 아래 → 비과세
    assert np.isclose(isa(p)["손에 쥠"], 20_000_000 + gain)


def test_compare_lists_all_accounts():
    c = compare(Plan())
    assert {"해외 직접", "국내 상장 ETF 일반 계좌", "ISA(+넘친 몫 일반 계좌)"} <= set(c)
