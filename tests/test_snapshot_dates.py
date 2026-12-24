"""홈 요약 문장의 한국 날짜 표시와 AI 글 없을 때 홈 뉴스의 72시간 범위 — 가짜 연결·합성 값만."""
import pytest

from quant import snapshot as SN


def line(us_date, kr_date, us_change=0.5, kr_change=-3.0, **extra):
    spx = {"id": "spx", "change": us_change, "dailyStd": 1.0}
    kr = {"id": "korea", "change": kr_change, "dailyStd": 1.0}
    if us_date != "missing":
        spx["date"] = us_date
    if kr_date != "missing":
        kr["date"] = kr_date
    return SN.summary_line([spx, kr], **extra)


BASE = "미국은 조금 올랐고, 한국은 크게 내렸어요."


def test_summary_line_same_day_unchanged():
    assert line("2030-12-30", "2030-12-30") == BASE
    assert line("missing", "missing") == BASE


@pytest.mark.parametrize("us,kr,text", [
    ("2030-12-31", "2030-12-30", "한국은 12월 30일에"),   # 한국이 하루 앞
    ("2030-12-30", "2030-12-31", "한국은 12월 31일에"),   # 한국이 하루 뒤
    ("2031-01-02", "2030-12-30", "한국은 12월 30일에"),   # 연말을 넘김
    ("2030-12-30", "2030-12-05", "한국은 12월 5일에"),    # 앞 0 없음
])
def test_summary_line_korea_date_differs(us, kr, text):
    assert line(us, kr) == f"미국은 조금 올랐고, {text} 크게 내렸어요."


@pytest.mark.parametrize("bad", ["missing", None, "2030-02-30", 20301230, "", "2030-1-5", "2030-12-30T01:00"])
def test_summary_line_date_unreadable_keeps_text(bad):
    assert line("2030-12-30", bad) == BASE
    assert line(bad, "2030-12-29") == BASE


def test_summary_line_without_us_part_keeps_text():
    only_kr = SN.summary_line([{"id": "korea", "change": -3.0, "dailyStd": 1.0, "date": "2030-12-29"},
                               {"id": "spx", "change": None, "date": "2030-12-30"}])
    assert only_kr == "한국은 크게 내렸어요."


class Cur:
    def __init__(self, news_rows):
        self.calls, self.news_rows = [], news_rows
        self.last = ""

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        self.calls.append((sql, params))
        self.last = sql

    def fetchall(self):
        return self.news_rows if "from news" in self.last else []


class Conn:
    def __init__(self, news_rows):
        self.cur = Cur(news_rows)

    def cursor(self):
        return self.cur


@pytest.mark.parametrize("rows", [[], [("가짜 기사", "src", "가짜 매체")]])
def test_load_from_db_news_window_in_inner_select(rows):
    conn = Conn(rows)
    _, _, news = SN.load_from_db(conn)
    sql, params = next(c for c in conn.cur.calls if "from news" in c[0])
    assert SN.HOME_NEWS_HOURS == 72
    assert params == (72,)
    assert "make_interval(hours => %s)" in sql and "published_at <= now()" in sql
    # 조건은 row_number를 매기는 안쪽 select(from news)와 바깥 where rn 사이에 있다
    assert sql.index("from news") < sql.index("published_at >= now()") < sql.index("where rn <= 50")
    assert sql.index("row_number()") < sql.index("from news")
    assert news == [{"title": t, "source": s, "publisher": p} for t, s, p in rows]
