"""상세 재무 계산(quant/detail.py): 매출 없는 회사의 분기, 접수일, 미국 분할 기준 맞추기. 가짜 코드·합성 값만."""
import math

import pandas as pd
import pytest

from quant import detail as D

COLS = ["concept", "period_start", "period_end", "value", "filed_date"]
Q = [("2023-10-01", "2023-12-31"), ("2024-01-01", "2024-03-31"), ("2024-04-01", "2024-06-30"), ("2024-07-01", "2024-09-30")]


def frame(rows):
    return pd.DataFrame(rows, columns=COLS)


def q_rows(concept, values, filed="2024-11-14", qs=Q):
    return [(concept, s, e, v, filed) for (s, e), v in zip(qs, values)]


def test_no_revenue_company_shows_quarters_per_pbr():
    rows = frame(q_rows("op_income", [15, 25, 35, 45]) + q_rows("net_income", [10, 20, 30, 40])
                 + [("shares", None, "2024-11-01", 1000, "2024-11-01"), ("equity", None, "2024-09-30", 25000, "2024-11-14")])
    out = D.fundamentals_view(rows, 50.0)
    assert len(out["quarters"]) == 4
    for q, ni, op in zip(out["quarters"], [10, 20, 30, 40], [15, 25, 35, 45]):
        assert q["revenue"] is None and q["revYoY"] is None
        assert q["netIncome"] == ni and q["opIncome"] == op
    assert out["per"] == 500.0  # 50 × 1000 ÷ 100
    assert out["pbr"] == 2.0  # 50000 ÷ 25000
    assert out["perBasis"] == "최근 4분기 이익 기준"


def test_quarters_union_sorted_and_capped_at_8():
    rows = frame(q_rows("revenue", [100, 110], qs=Q[2:]) + q_rows("net_income", [1, 2, 3], qs=Q[1:]))
    qs = D.fundamentals_view(rows, None)["quarters"]
    assert [q["end"] for q in qs] == ["2024-03-31", "2024-06-30", "2024-09-30"]
    assert [q["revenue"] for q in qs] == [None, 100, 110]
    assert qs[0]["revYoY"] is None and qs[1]["revYoY"] is None
    ends = pd.date_range("2022-03-31", periods=10, freq="QE")
    many = frame([("net_income", (e - pd.Timedelta(days=89)).strftime("%Y-%m-%d"), e.strftime("%Y-%m-%d"), i, "2025-01-01")
                  for i, e in enumerate(ends)])
    qs = D.fundamentals_view(many, None)["quarters"]
    assert len(qs) == 8 and qs[0]["end"] == ends[2].strftime("%Y-%m-%d") and qs[-1]["netIncome"] == 9


def test_operating_income_only_quarter_is_listed():
    rows = frame(q_rows("net_income", [1, 2], qs=Q[1:3]) + q_rows("op_income", [7], qs=Q[3:]))
    qs = D.fundamentals_view(rows, None)["quarters"]
    assert [q["end"] for q in qs] == ["2024-03-31", "2024-06-30", "2024-09-30"]
    assert qs[-1]["revenue"] is None and qs[-1]["netIncome"] is None and qs[-1]["opIncome"] == 7
    assert qs[-1]["revYoY"] is None


def test_revenue_yoy_none_without_current_or_valid_prior_revenue():
    # 1년 전 매출만 있고 이번 분기 매출이 없음
    rows = frame([("revenue", "2023-01-01", "2023-03-31", 100, "2023-05-01"), ("net_income", "2024-01-01", "2024-03-31", 5, "2024-05-01")])
    q = D.fundamentals_view(rows, None)["quarters"][-1]
    assert q["end"] == "2024-03-31" and q["revenue"] is None and q["revYoY"] is None
    # 1년 전 매출이 음수 또는 0
    for prior in (-5, 0):
        rows = frame([("revenue", "2023-01-01", "2023-03-31", prior, "2023-05-01"), ("revenue", "2024-01-01", "2024-03-31", 100, "2024-05-01")])
        q = D.fundamentals_view(rows, None)["quarters"][-1]
        assert q["revenue"] == 100 and q["revYoY"] is None


def test_revenue_yoy_still_computed():
    rows = frame([("revenue", "2023-04-01", "2023-06-30", 100, "2023-08-01"), ("revenue", "2024-04-01", "2024-06-30", 125, "2024-08-01")])
    assert D.fundamentals_view(rows, None)["quarters"][-1]["revYoY"] == 25.0


def test_only_shares_rows_no_quarters_no_filed():
    out = D.fundamentals_view(frame([("shares", None, "2024-11-01", 1000, "2024-11-01")]), 10.0)
    assert out["quarters"] == [] and "filed" not in out


def test_filed_ignores_shares_rows():
    rows = frame(q_rows("net_income", [1, 2, 3, 4]) + [("shares", None, "2024-12-20", 1000, "2024-12-20")])
    assert D.fundamentals_view(rows, 10.0)["filed"] == "2024-11-14"


@pytest.mark.parametrize("ratio,want", [(2.0, 2), (10.03, 10), (0.1, 0.1), (1.5, 1.5), (0.6667, 2 / 3), (1.0, 1.0), (1.01, 1.0),
                                        (1.17, None), (150, None), (0, None), (-1, None), (float("nan"), None),
                                        (float("inf"), None), (None, None), ("x", None), (1e300, None), (1e-300, None),
                                        (2.5, 2.5), (4 / 3, 4 / 3), (1.25, 1.25), (1.2, 1.2), (0.4, 0.4), (0.75, 0.75),
                                        (0.8, 0.8), (1 / 1.2, 1 / 1.2), (1.1, 1.0), (0.9, 1.0), (10.09, 10), (10.2, None)])
def test_split_factor_table(ratio, want):
    got = D.split_factor(ratio)
    if want is None:
        assert got is None
    else:
        assert got == pytest.approx(want, rel=1e-3)


def eps_rows(filed):
    return [("eps_diluted", "2023-01-01", "2023-12-31", 5.0, filed), ("shares", None, "2023-12-31", 100, filed),
            ("equity", None, "2023-12-31", 50000, filed)]


def test_split_adjusted_per_pbr_matches_no_split():
    base = frame(q_rows("net_income", [1000, 1000, 1000, 1000], filed="2024-02-01") + eps_rows("2024-02-01"))
    split = [("2024-06-03", 10.0)]
    ref = D.fundamentals_view(base, 1000.0)
    got = D.fundamentals_view(D.on_split_basis(base, split), 100.0)
    assert got["per"] == ref["per"] and got["pbr"] == ref["pbr"] and got["per"] is not None
    # 연간 EPS 경로
    ann = frame(eps_rows("2024-02-01"))
    ref = D.fundamentals_view(ann, 1000.0)
    got = D.fundamentals_view(D.on_split_basis(ann, split), 100.0)
    assert ref["per"] == 200.0 and got["per"] == 200.0 and got["pbr"] == ref["pbr"] == 2.0


def val(df, concept):
    return df[df["concept"] == concept]["value"].tolist()


def test_split_on_or_before_filing_leaves_rows():
    rows = frame(eps_rows("2024-06-03"))
    out = D.on_split_basis(rows, [("2024-06-03", 10.0), ("2024-01-01", 2.0)])
    assert val(out, "shares") == [100] and val(out, "eps_diluted") == [5.0]


def test_two_splits_multiply_and_order_independent():
    rows = frame([("shares", None, "2023-12-31", 100, "2024-01-10"), ("shares", None, "2024-03-31", 100, "2024-04-10"),
                  ("eps_diluted", "2023-01-01", "2023-12-31", 10.0, "2024-01-10")])
    before = rows.copy(deep=True)
    sp = [("2024-02-01", 2.0), (pd.Timestamp("2024-06-01").date(), 5.0)]
    a = D.on_split_basis(rows, sp)
    b = D.on_split_basis(rows, sp[::-1])
    assert val(a, "shares") == [1000, 500] and val(a, "eps_diluted") == [1.0]
    assert a.equals(b)
    pd.testing.assert_frame_equal(rows, before)


def test_on_split_basis_empty_inputs_unchanged():
    rows = frame(eps_rows("2024-02-01"))
    assert D.on_split_basis(rows, []).equals(rows)
    assert D.on_split_basis(rows.iloc[0:0], [("2024-06-03", 10.0)]).empty


def test_unknown_split_drops_shares_and_eps_keeps_rest():
    rows = frame(q_rows("net_income", [1000] * 4, filed="2024-02-01") + q_rows("revenue", [5000] * 4, filed="2024-02-01") + eps_rows("2024-02-01"))
    out = D.on_split_basis(rows, [("2024-06-03", 1.17)])
    assert "shares" not in set(out["concept"]) and "eps_diluted" not in set(out["concept"])
    assert {"revenue", "net_income", "equity"} <= set(out["concept"])
    v = D.fundamentals_view(out, 100.0)
    assert v.get("per") is None and v.get("pbr") is None and len(v["quarters"]) == 4
    # NaN ratio(앞 값 0)도 모름
    assert "shares" not in set(D.on_split_basis(rows, [("2024-06-03", None)])["concept"])


class FakeCur:
    def __init__(self, split_rows=None, err=None):
        self.split_rows, self.err, self.out = split_rows or [], err, []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=()):
        if "lag(p.adj_factor)" in sql:
            if self.err:
                raise self.err
            self.out = self.split_rows
            self.params = params
        elif "from fundamentals" in sql:
            f = pd.Timestamp("2024-02-01").date()
            self.out = [(m, "SAME1", "shares", None, f, 100, f) for m in ("US", "KR")]
        else:
            self.out = []

    def fetchall(self):
        return self.out


class FakeConn:
    def __init__(self, cur):
        self.c = cur

    def cursor(self):
        return self.c


def test_load_inputs_applies_splits_to_us_only():
    cur = FakeCur([("SAME1", pd.Timestamp("2024-06-03").date(), 10.0)])
    _, _, _, funds = D.load_inputs(FakeConn(cur), ["SAME1"])
    assert val(funds[("US", "SAME1")], "shares") == [1000.0]
    assert val(funds[("KR", "SAME1")], "shares") == [100]
    assert cur.params[1] == D.FUND_DAYS and cur.params[2] == D.SPLIT_MIN
    # 분할 결과가 없으면 그대로
    _, _, _, funds = D.load_inputs(FakeConn(FakeCur()), ["SAME1"])
    assert val(funds[("US", "SAME1")], "shares") == [100]


def test_load_inputs_split_read_error_propagates():
    with pytest.raises(RuntimeError, match="boom"):
        D.load_inputs(FakeConn(FakeCur(err=RuntimeError("boom"))), [])
