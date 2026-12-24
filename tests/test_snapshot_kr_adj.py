"""한국 화면 목록 순위는 수정 전 종가 × 거래량 — 분할 종목이 밀리지 않고, 수정된 종가 표엔 가짜 −80%가 없다.
DB·인터넷 없음, 가짜 종목·합성 값만."""
import json
import re
from pathlib import Path

import pandas as pd

from quant import detail as DT
from quant import snapshot as SN

ROOT = Path(__file__).resolve().parent.parent
DAYS = pd.bdate_range("2024-01-02", periods=60)


def _split_rows(with_raw: bool):
    """TEST01: 앞 줄 수정 종가 10000·원래 종가 50000·거래량 100, 분할 뒤 10000·500. TEST02: 날마다 4,000,000."""
    rows = []
    for i, d in enumerate(DAYS):
        pre = i < 40
        r = [("TEST01", "가짜종목A", "stock", d, 10000.0, 100 if pre else 500),
             ("TEST02", "가짜종목B", "stock", d, 4000.0, 1000)]
        if with_raw:
            r[0] += (50000.0 if pre else 10000.0,)
            r[1] += (4000.0,)
        rows += r
    cols = ["code", "name", "kind", "date", "close", "volume"] + (["raw_close"] if with_raw else [])
    return pd.DataFrame(rows, columns=cols)


def test_split_stock_ranked_by_raw_close_value():
    rows = _split_rows(True)
    recent = rows[rows["date"] >= DAYS[-20]]
    raw = (recent["raw_close"] * recent["volume"]).groupby(recent["code"]).mean()
    assert raw["TEST01"] == 5_000_000 and raw["TEST02"] == 4_000_000  # 최근 20일은 모두 분할 뒤 → 5,000,000
    px, stocks, _ = SN.pick_kr(rows, n_stock=1, n_etf=0)
    assert list(stocks) == ["TEST01"]
    assert px["TEST01"].iloc[0] == 10000.0  # 종가 표는 계속 close


def test_split_stock_beats_other_even_when_window_straddles_split():
    # 분할이 최근 20일 한가운데: 원래 종가 평균은 (50000*100*10 + 10000*500*10)/20 = 5,000,000 > 4,000,000,
    # 수정 종가 × 거래량이면 (10000*100*10 + 10000*500*10)/20 = 3,000,000 < 4,000,000 으로 밀린다
    rows = _split_rows(True)
    rows.loc[rows["code"] == "TEST01", "volume"] = [100 if i < 50 else 500 for i in range(60)]
    rows.loc[(rows["code"] == "TEST01") & (rows["date"] >= DAYS[50]), "raw_close"] = 10000.0
    rows.loc[(rows["code"] == "TEST01") & (rows["date"] < DAYS[50]), "raw_close"] = 50000.0
    _, stocks, _ = SN.pick_kr(rows, n_stock=1, n_etf=0)
    assert list(stocks) == ["TEST01"]
    no_raw = SN.pick_kr(rows.drop(columns="raw_close"), n_stock=1, n_etf=0)[1]
    assert list(no_raw) == ["TEST02"]  # 수정 종가로 재면 밀림 — 그래서 raw_close가 필요


def test_without_raw_close_column_same_as_before():
    rows = _split_rows(False)
    px, stocks, _ = SN.pick_kr(rows, n_stock=2, n_etf=0)
    recent = rows[rows["date"] >= DAYS[-20]]
    expect = (recent["close"] * recent["volume"]).groupby(recent["code"]).mean().sort_values(ascending=False)
    assert list(stocks) == list(expect.index)  # close × volume: 10000*500 > 4000*1000
    assert set(px.columns) == {"TEST01", "TEST02"}


class _SqlCur:
    def __init__(self, log):
        self.log, self.out = log, []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=()):
        self.log.append(sql)
        if "min(d)" in sql:
            self.out = [(DAYS[0].date(),)]
        elif "group by i.code" in sql:
            self.out = [("TEST01", "가짜종목A", "stock", 5_000_000.0)]
        elif "group by i.kind, p.date" in sql:
            self.out = [("stock", DAYS[-1].date(), 1)]
        else:
            self.out = [("TEST01", DAYS[-1].date(), 10000.0)]

    def fetchall(self):
        return self.out

    def fetchone(self):
        return self.out[0] if self.out else None


class _SqlConn:
    def __init__(self):
        self.log = []

    def cursor(self):
        return _SqlCur(self.log)


def test_picked_sql_average_uses_raw_close_and_close_table_uses_adj():
    conn = _SqlConn()
    SN.load_kr_picked(conn)
    avg = next(s for s in conn.log if "avg(" in s)
    closes = next(s for s in conn.log if "any(%s)" in s)
    assert "adj_factor" not in avg and "p.close * coalesce(p.volume, 0)" in avg
    assert "p.close * p.adj_factor" in closes


def test_load_kr_returns_raw_close_column():
    class Cur(_SqlCur):
        def execute(self, sql, params=()):
            self.log.append(sql)
            self.out = [("TEST01", "가짜종목A", "stock", DAYS[0].date(), 10000.0, 100, 50000.0)]

    class Conn(_SqlConn):
        def cursor(self):
            return Cur(self.log)

    conn = Conn()
    df = SN.load_kr(conn)
    assert list(df.columns) == ["code", "name", "kind", "date", "close", "volume", "raw_close"]
    assert "p.close * p.adj_factor" in conn.log[0] and df["raw_close"].iloc[0] == 50000.0


def _kr_px(adjusted: bool) -> pd.DataFrame:
    # 40번째 날 5:1 분할 — 수정 전이면 50000 → 10000, 수정되면 계속 10000
    close = [10000.0 if adjusted or i >= 40 else 50000.0 for i in range(60)]
    return pd.DataFrame({"TEST01": close, "069500": [100.0 + i for i in range(60)]}, index=DAYS)


def test_adjusted_table_has_no_minus_80_in_return_or_drawdown():
    names = {"TEST01": "가짜종목A"}
    good = SN.build_payload(pd.DataFrame(), {}, [], _kr_px(True), names, as_of="2024-03-22")
    bad = SN.build_payload(pd.DataFrame(), {}, [], _kr_px(False), names, as_of="2024-03-22")
    r_good = next(u["r"] for u in good["universe"] if u["code"] == "TEST01")
    r_bad = next(u["r"] for u in bad["universe"] if u["code"] == "TEST01")
    assert r_bad[0] is not None and r_bad[0] < -70  # 수정 전이면 가짜 급락이 보인다(검증 장치)
    assert r_good[0] == 0 and all(x is None or x > -70 for x in r_good)
    assert DT.price_stats(_kr_px(True)["TEST01"])["mdd"] == 0
    assert DT.price_stats(_kr_px(False)["TEST01"])["mdd"] <= -79


def test_data_sources_doc_has_one_korean_adj_paragraph():
    text = (ROOT / "docs" / "DATA_SOURCES.md").read_text(encoding="utf-8")
    paras = [p for p in re.split(r"\n\s*\n", text) if p.startswith("한국 수정계수 채우기")]
    assert len(paras) == 1
    for word in ("base_price", "0.05%", "31%", "절반", "broken"):
        assert word in paras[0], word
    assert text.index("미국 수정계수 이어 고치기") < text.index("한국 수정계수 채우기")
    assert any(line.startswith("대상 목록:") for line in text.split("\n"))


def _kr_para():
    text = (ROOT / "docs" / "DATA_SOURCES.md").read_text(encoding="utf-8")
    return [p for p in re.split(r"\n\s*\n", text) if p.startswith("한국 수정계수 채우기")][0]


def test_korean_adj_paragraph_splits_partial_records():
    p = _kr_para()
    assert "`stock:<날짜>`·`etf:<날짜>`" in p
    assert "기준가를 못 읽은 종목이 절반을 넘음(응답 칸이 바뀌었을 수 있음)" in p
    assert "날짜 이음이 끊긴 날이 있음(달력·수집 확인 필요)" in p
    assert "100줄 이상" in p
    # 절반 점검이 '한국 수정계수' 기록을 partial로 만든다고 읽히는 옛 문장이 없다
    assert "(rows = 고친 줄 수)이고, 기준가를 못 읽은 종목이 절반을 넘으면 partial" not in p


def test_korean_adj_paragraph_covers_followup_notes():
    p = _kr_para()
    for word in (
        "최근 7일", "success·partial·failed", "--days 400", "시간 부족", "4개",
        "data.go.kr", "1줄 이상", "모든 저장 뒤", "unlinked", "odd", "no_base",
        "0.01~100", "가장 늦은 날", "400일",
    ):
        assert word in p, word


def test_architecture_json_mentions_base_price():
    raw = (ROOT / "docs" / "architecture.json").read_text(encoding="utf-8")
    json.loads(raw)
    assert "prices_daily.base_price" in raw
