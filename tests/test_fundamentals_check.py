"""quant/ingest/fundamentals_check.py 규칙·SQL 상수·순수 함수 테스트(인터넷·DB 없음, 합성 값만)."""
from datetime import date, datetime, timedelta, timezone

import pytest

from quant.ingest import dart, sec
from quant.ingest import filings_check as fc
from quant.ingest import fundamentals_check as fu

TODAY = date(2030, 1, 16)  # 합성 날짜


def ok_stats(**over):
    s = {k: 0 for k in fu.MARKET_COLUMNS}
    s.update(total=10, recent=3, codes=2)
    s.update(over)
    return s


def all_concepts(market, n=1):
    return {c: n for c in fu.RULES[market]["required_concepts"]}


def norm(sql: str) -> str:
    return " ".join(sql.split()).lower()


def _select_items(sql: str) -> list[str]:
    body = norm(sql).split("select", 1)[1]
    depth, cur, items = 0, "", []
    i = 0
    while i < len(body):
        ch = body[i]
        if depth == 0 and body.startswith(" from ", i):
            break
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            items.append(cur.strip())
            cur = ""
        else:
            cur += ch
        i += 1
    items.append(cur.strip())
    return items


ALL_SQL = (fu.MARKET_SQL, fu.CONCEPT_SQL, fu.LATEST_SQL, fu.RUNS_SQL)


# 규칙 표

def test_rules_from_collectors():
    assert fu.MARKETS == ("KR", "US")
    us, kr = fu.RULES["US"], fu.RULES["KR"]
    assert us["main_source"] == "sec" and kr["main_source"] == "opendart"
    assert us["allowed"] == {"sec": (set(sec.CONCEPTS), None)}
    assert kr["allowed"] == {"opendart": (set(dart.ACCOUNTS.values()), "KRW"),
                             "data.go.kr": ({"shares"}, "shares")}
    assert us["required_concepts"] == set(sec.CONCEPTS)
    assert kr["required_concepts"] == set(dart.ACCOUNTS.values())
    assert "net_income" in kr["required_concepts"]
    assert us["stale_days"] == 100 and kr["stale_days"] == 130
    assert kr["code_re"] == "^[0-9A-Z]{6}$" and us["code_re"] is None
    for m in fu.MARKETS:
        assert fu.RULES[m]["tz"] == fc.RULES[m]["tz"]
    assert fu.local_today is fc.local_today and fu.weekdays_after is fc.weekdays_after


# judge

@pytest.mark.parametrize("market", fu.MARKETS)
def test_judge_ok(market):
    assert fu.judge(market, ok_stats(), all_concepts(market), TODAY, {"failed": 0, "total": 3}, TODAY) == []


@pytest.mark.parametrize("item", list(fu.MARKET_COLUMNS[3:]))
def test_judge_each_violation(item):
    assert "bad_shares" in fu.MARKET_COLUMNS
    got = fu.judge("KR", ok_stats(**{item: 2}), all_concepts("KR"), TODAY, None, TODAY)
    assert got == [f"{item} 2"]


def test_judge_bad_shares():
    assert fu.judge("KR", ok_stats(bad_shares=1), all_concepts("KR"), TODAY, None, TODAY) == ["bad_shares 1"]


def test_judge_no_rows_with_failures():
    got = fu.judge("US", {"total": 0}, {}, None, {"failed": 3, "total": 4}, TODAY)
    assert got == ["행 없음", "최근 수집 실패 3건"]


def test_judge_failures():
    got = fu.judge("KR", ok_stats(), all_concepts("KR"), TODAY, {"failed": 1, "total": 5}, TODAY)
    assert got == ["최근 수집 실패 1건"]


def test_judge_missing_net_income():
    counts = all_concepts("KR")
    counts["net_income"] = 0
    assert fu.judge("KR", ok_stats(), counts, TODAY, None, TODAY) == ["개념 없음(net_income)"]
    del counts["net_income"]
    assert fu.judge("KR", ok_stats(), counts, TODAY, None, TODAY) == ["개념 없음(net_income)"]


def test_judge_missing_sorted_and_unknown_ignored():
    counts = {"가짜개념X": 5, "revenue": 1}
    got = fu.judge("US", ok_stats(), counts, TODAY, None, TODAY)
    missing = sorted(set(sec.CONCEPTS) - {"revenue"})
    assert got == [f"개념 없음({','.join(missing)})"]
    assert "가짜개념X" not in got[0]


@pytest.mark.parametrize("market", fu.MARKETS)
def test_judge_stale_boundary(market):
    n = fu.RULES[market]["stale_days"]
    c = all_concepts(market)
    assert fu.judge(market, ok_stats(), c, TODAY - timedelta(days=n), None, TODAY) == []
    last = TODAY - timedelta(days=n + 1)
    assert fu.judge(market, ok_stats(), c, last, None, TODAY) == [f"멈춤(마지막 접수일 {last.isoformat()}, {n + 1}일)"]
    assert fu.judge(market, ok_stats(), c, None, None, TODAY) == ["멈춤(마지막 접수일 없음)"]


# concept_summary

def test_concept_summary_only_required():
    counts = {"revenue": 3, "net_income": 2, "가짜개념X": 9}
    s = fu.concept_summary("KR", counts)
    assert "가짜개념X" not in s and "9" not in s
    assert s == ", ".join(f"{c} {counts.get(c, 0)}" for c in sorted(dart.ACCOUNTS.values()))
    assert "net_income 2" in s and "assets 0" in s
    us = fu.concept_summary("US", {})
    assert us == ", ".join(f"{c} 0" for c in sorted(sec.CONCEPTS))


# SQL

def test_sql_read_only_and_columns():
    for sql in ALL_SQL:
        low = norm(sql)
        for word in ("insert", "update", "delete", "commit", "truncate", "alter", "drop"):
            assert word not in low
    m_items = _select_items(fu.MARKET_SQL)
    for item in m_items:
        assert item.startswith("count(")
    assert [x.split(" as ")[-1] for x in m_items] == list(fu.MARKET_COLUMNS)
    assert _select_items(fu.CONCEPT_SQL) == ["concept", "count(*) as n"]
    assert _select_items(fu.LATEST_SQL) == ["max(filed_date) as latest"]
    r_items = _select_items(fu.RUNS_SQL)
    assert [x.split(" as ")[-1] for x in r_items] == ["failed", "total", "last_at"]
    r = norm(fu.RUNS_SQL)
    assert "error" not in r and "dataset" not in r
    assert "source = %(source)s" in r and "started_at between %(since_ts)s and %(now_ts)s" in r
    forbidden = {"code", "value", "form", "fiscal_period", "error", "dataset", "*", "f.*"}
    for sql in ALL_SQL:
        for item in _select_items(sql):
            expr = item.split(" as ")[0].strip()
            assert expr not in forbidden
            assert not expr.endswith(".*")
            # code·value는 count 집계 안에서만
            if "code" in expr.replace("code_re", "") or "value" in expr:
                assert expr.startswith("count(")
    for sql in (fu.CONCEPT_SQL, fu.LATEST_SQL):
        low = norm(sql)
        assert "filed_date <= %(today)s" in low and "source = %(source)s" in low


def test_market_sql_expressions():
    m = norm(fu.MARKET_SQL)
    assert "filed_date > %(today)s" in m
    assert "period_end > filed_date" in m
    assert "period_start is not null and period_start >= period_end" in m
    assert "period_days <> coalesce(period_end - period_start, 0)" in m
    assert "not (value > '-infinity'::float8 and value < 'infinity'::float8)" in m
    assert "concept <> all(%(opendart_concepts)s::text[])" in m
    assert "code !~ %(code_re)s::text" in m
    shares = m.split(") as bad_code,", 1)[1]
    for frag in ("source = 'data.go.kr'", "period_start is not null", "period_end <> filed_date",
                 "period_days <> 0"):
        assert frag in shares
    assert shares.rstrip().split(" from ")[0].endswith("as bad_shares")


def test_market_params():
    since = TODAY - timedelta(days=6)
    kr = fu.market_params("KR", TODAY, since)
    assert kr["market"] == "KR" and kr["today"] == TODAY and kr["since"] == since
    assert kr["source"] == "opendart" and kr["sources"] == ["data.go.kr", "opendart"]
    assert kr["opendart_concepts"] == sorted(dart.ACCOUNTS.values()) and kr["opendart_unit"] == "KRW"
    assert kr["datagokr_concepts"] == ["shares"] and kr["datagokr_unit"] == "shares"
    assert kr["sec_concepts"] is None and kr["code_re"] == "^[0-9A-Z]{6}$"
    us = fu.market_params("US", TODAY, since)
    assert us["source"] == "sec" and us["sources"] == ["sec"]
    assert us["sec_concepts"] == sorted(sec.CONCEPTS)
    assert us["opendart_concepts"] is None and us["opendart_unit"] is None
    assert us["datagokr_concepts"] is None and us["datagokr_unit"] is None and us["code_re"] is None
    for p in (kr, us):
        for name in ("market", "today", "since", "source", "sources", "code_re", "sec_concepts",
                     "opendart_concepts", "datagokr_concepts", "opendart_unit", "datagokr_unit"):
            assert f"%({name})s" in fu.MARKET_SQL + fu.CONCEPT_SQL + fu.LATEST_SQL
            assert name in p


def test_runs_params():
    a = datetime(2030, 1, 10, tzinfo=timezone.utc)
    b = datetime(2030, 1, 16, tzinfo=timezone.utc)
    assert fu.runs_params("US", a, b) == {"source": "sec", "since_ts": a, "now_ts": b}
    assert fu.runs_params("KR", a, b) == {"source": "opendart", "since_ts": a, "now_ts": b}
