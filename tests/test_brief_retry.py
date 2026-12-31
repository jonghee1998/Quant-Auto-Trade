"""아침 브리프 다시 쓰기(prepare)와 종료 코드(main save). 가짜 값·가짜 연결만 쓴다(인터넷·DB 없음)."""
import datetime as dt
import json
import sys

import pytest

from quant.brief import core as B
from quant.brief import run as R
from quant.brief import when as W

DAY = dt.date(2026, 12, 10)
SECRET = "비밀 오류 원문"
TODAY = {"what": "합성 한 줄", "why": "합성 이유", "why_news": [], "next": [{"what": "합성 일정", "why": "합성"}]}
EV_IN = {"date": "2026-11-20", "group": "us", "window": {"from": "2026-11-17", "to": "2026-11-22"}, "indicators": [{"id": "spx", "date": "2026-11-20"}]}
EV_OUT = {"events": [{"date": "2026-11-20", "group": "us", "status": "none"}]}
MAIN_OUT = {"today": {"what": "합성 한 줄", "why": "합성 이유", "why_news": [], "next": [{"what": "합성 일정", "why": "합성"}]},
            "market": {"us": "합성", "kr": "합성"},
            "news": [{"id": f"n{i}", "cat": "기타", "title": "합성 제목", "summary": ["합성"], "meaning": "합성", "where": "미국", "outlets": 1,
                      "links": [{"name": "통신A", "url": "https://e.example/a"}]} for i in range(3)]}


def _why(*keys):
    return {"items": {k: {"line": "합성", "text": f"합성 설명 {i}", "tags": [], "confidence": "보통",
                          "evidence": [{"type": "뉴스", "label": "합성 기사", "url": "https://e.example/w"}]} for i, k in enumerate(keys)}}


def _u(code, market="US", kind="업종", name="가짜종목A"):
    return {"code": code, "name": name, "market": market, "kind": kind, "r": [1, 2, 3]}


US, ETF, STOCK = _u("FAKEA"), _u("TEST02", "KR", "업종", "가짜ETF"), _u("TEST01", "KR", "주식")


class Conn:
    """가짜 DB: daily_brief 한 줄, market_events 추가, prepare가 읽는 표. fail에 든 이름의 쿼리는 예외를 낸다."""

    def __init__(self, ai="없음", universe=(US, ETF), fail=(), pending=False, quotes=(), news=(), day=DAY, notes=None, price_days="없음", rows=(), fund=None):
        self.payload = {"quotes": list(quotes), "bench": {}, "universe": list(universe), **({} if ai == "없음" else {"ai": ai}),
                        **({} if price_days == "없음" else {"priceDays": price_days})}
        self.notes = dict(notes or {})      # 종목 설명 표(stock_notes) {키: 글}
        self.saved_notes: list[str] = []     # 이번에 저장한 종목 키
        self.none_saved: list[str] = []      # '이유 없음'으로 저장한 종목 키(note null)
        # 종목 설명 표의 (since, asked_at): 기본은 빈 표(맡길 종목 없음), "전부"면 모든 종목이 오래전부터 목록에 있고 아직 안 쓴 상태
        self.rows = {f"{u['market']}:{u['code']}": (dt.datetime(2000, 1, 1, tzinfo=dt.timezone.utc), None) for u in universe} if rows == "전부" else dict(rows)
        self.fund = dict(fund or {})        # 상세(item_detail) data.fund.quarters {키: 분기 목록}
        self.fail, self.events, self.queries, self._rows, self.pending = set(fail), [], [], [], pending
        self.day, self.news = day, list(news)

    def cursor(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def _boom(self, name):
        if name in self.fail:
            raise RuntimeError(SECRET)

    def execute(self, q, args=None):
        q = " ".join(q.split())
        self.queries.append((q, args))
        self._rows = []
        if q.startswith("update daily_brief"):
            self.payload = json.loads(args[0])
        elif q == "select date, payload from daily_brief order by date desc limit 1":
            self._rows = [(self.day, self.payload)]
        elif q == "select key, since, asked_at from stock_notes":
            self._boom("notes-read")
            self._rows = [(k, *v) for k, v in self.rows.items()]
        elif q.startswith("select data -> 'fund' -> 'quarters' from item_detail"):
            self._rows = [(self.fund[args[0]],)] if args[0] in self.fund else []
        elif "make_interval" in q:
            self._rows = list(self.news)
        elif "from news where published_at >= %s and published_at < %s" in q:       # 지표 기간 뉴스: 받은 경계 안의 기사만 돌려준다
            self._boom("between")
            lo, hi = args
            self._rows = [r for r in self.news if lo <= W._utc(r[4]) < hi]
        elif "payload -> 'universe'" in q:
            self._rows = [(self.payload["universe"],)]
        elif "from item_detail" in q:
            self._boom("item_detail")
            ev = {"date": "2026-11-20", "kind": "day", "change": -4.0, "ratio": 3.0, "value": 100.0, "extreme": [], "show": True}
            self._rows = [("Q:spx", [ev], "us")] if self.pending else []

    def executemany(self, q, rows):
        if "stock_notes" in q:
            self._boom("notes-save")
            for r in rows:
                self.rows[r[0]] = ((self.rows.get(r[0]) or (dt.datetime(2000, 1, 1, tzinfo=dt.timezone.utc),))[0], dt.datetime(2100, 1, 1, tzinfo=dt.timezone.utc))    # 저장하면 asked_at이 찍힌다
                if "%s::jsonb" in q:
                    self.notes[r[0]] = json.loads(r[1])
                    self.saved_notes.append(r[0])
                else:
                    self.notes[r[0]] = None
                    self.none_saved.append(r[0])
        elif "market_events" in q:
            self._boom("market_events")
            self.events += rows
        else:
            raise AssertionError("점수 줄을 더하면 안 된다")

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return self._rows

    def commit(self):
        pass

    def rollback(self):
        pass

    def news_hours(self):
        """_news가 받은 시간 인자들."""
        return [a[0] for q, a in self.queries if "make_interval" in q]

    def between(self):
        """지표 기간 뉴스 쿼리에 넘긴 (시작, 끝) 경계들."""
        return [a for q, a in self.queries if "from news where published_at >= %s and published_at < %s" in q]

    def item_news(self):
        """종목 뉴스 쿼리에 넘긴 값(미국 코드·한국 이름)."""
        return [a[0] for q, a in self.queries if "= any(tickers)" in q or "title like" in q]


def _inputs(d):
    return sorted(f.name[3:-5] for f in d.glob("in-*.json"))


def _done(**kw):
    return {"date": str(DAY), "today": TODAY, **kw}


@pytest.fixture
def fetched():
    """한국 주식 뉴스 찾기 호출을 세는 가짜 fetch. 빈 RSS를 돌려준다."""
    from quant.ingest.http import Response

    class Fetch:
        calls = []

        def __call__(self, url, params=None, headers=None):
            self.calls.append(params["q"])
            return Response(200, "<rss><channel></channel></rss>")
    f = Fetch()
    f.calls = []
    return f


# ------------------------------------------------------------------ 다시 쓰기(prepare)
def test_prepare_does_nothing_when_main_is_written(tmp_path):
    conn = Conn(_done(), pending=True)
    assert R.prepare(conn, tmp_path, force=False, env={}) == {} and list(tmp_path.iterdir()) == []


PD = {"US": "2026-12-24", "KR": "2026-12-23"}          # 한국만 시세가 그대로인 날
KR_ITEMS = [US, _u("EWJ", "W", "나라"), ETF, STOCK]


def _old(**keys):
    """priceDay를 가진 지난 종목 글(종목 설명 표의 줄). keys = {글 키: priceDay}."""
    return {k: {**_why(k)["items"][k], "priceDay": d} for k, d in keys.items()}


SAT = dt.datetime(2027, 1, 2, 22, 0, tzinfo=__import__("quant.snapshot").snapshot.KST9)      # 토요일 22시(한국): 회차 시작 = 같은 날 12시


def test_prepare_asks_only_unwritten_stocks_and_main_done_does_not_matter(tmp_path, fetched):
    """같은 회차에 이미 쓴 종목은 빼고, main을 이미 썼어도(예약 실행) 종목 입력은 만든다. 한국 주식은 분기 실적을 받는다."""
    old = dt.datetime(2026, 12, 31, tzinfo=dt.timezone.utc)
    two = [_u("TEST01", "KR", "주식"), _u("TEST03", "KR", "주식", "가짜종목B"), _u("TEST04", "KR", "주식", "가짜종목C")]
    q = [{"end": f"2026-0{i}-30", "revenue": 100 + i, "opIncome": i, "netIncome": -i, "revYoY": 1.0} for i in range(1, 8)]
    rows = {"KR:TEST01": (old, dt.datetime(2027, 1, 2, 13, tzinfo=dt.timezone.utc)), "KR:TEST03": (old, None), "KR:TEST04": (old, None)}     # 01은 이번 회차에 이미 씀
    conn = Conn(_done(), two, rows=rows, fund={"KR:TEST03": q})
    sizes = R.prepare(conn, tmp_path, force=False, env={}, fetch=fetched, now=SAT)
    assert _inputs(tmp_path) == ["why-kr-stock"] and sizes == {"why-kr-stock": 2, "why-kr-stock 뉴스 있는 종목": 0}     # in-main 없음, main은 안 다시 씀
    items = {i["key"]: i for i in json.loads((tmp_path / "in-why-kr-stock.json").read_text())["items"]}
    assert set(items) == {"KR:TEST03", "KR:TEST04"} and [x["end"] for x in items["KR:TEST03"]["fundamentals"]] == [f"2026-0{i}-30" for i in range(3, 8)]
    assert set(items["KR:TEST03"]["fundamentals"][0]) == {"end", "revenue", "opIncome", "netIncome"} and "fundamentals" not in items["KR:TEST04"]     # 재무가 없으면 그 칸 없이


def test_prepare_notes_unreadable_asks_nothing(tmp_path, capsys):
    conn = Conn(None, [US, ETF], fail=("notes-read",), price_days=PD)       # 표(또는 since 칸)를 못 읽음 → 0개, 다음 수집 뒤 다시
    sizes = R.prepare(conn, tmp_path, force=True, env={})
    assert _inputs(tmp_path) == ["main"] and sizes == {"main": 0, "events": 0}
    shown = capsys.readouterr().out
    assert "종목 설명 읽기: 실패(RuntimeError)" in shown and SECRET not in shown


def test_save_stores_none_with_null_note_and_all_none_chunk_stores_nothing(tmp_path, cli):
    keys = [f"KR:TEST{i:02d}" for i in range(22)]
    ins = lambda ks: {"main": {"news": [], "quotes": []}, "why-kr-stock": {"items": [{"key": k, "kind": "주식", "news": []} for k in ks]}}
    out = {"items": {keys[0]: _why(keys[0])["items"][keys[0]]}, "none": [keys[1], "KR:OTHER"]}      # 하나는 글, 하나는 이유 없음(입력에 없는 키는 버림), 나머지는 어디에도 없음
    conn = Conn(notes={})
    assert cli(conn, _put(tmp_path / "a", {"main": MAIN_OUT, "why-kr-stock": out}, inputs=ins(keys))) == 0
    assert conn.saved_notes == [keys[0]] and conn.none_saved == [keys[1]] and conn.notes[keys[1]] is None and keys[2] not in conn.notes
    bad = Conn(notes={})
    assert cli(bad, _put(tmp_path / "b", {"main": MAIN_OUT, "why-kr-stock": {"items": {}, "none": keys}}, inputs=ins(keys))) == 1
    assert bad.notes == {} and bad.none_saved == []


def test_save_writes_notes_one_row_per_item_and_leaves_ai_why(tmp_path, cli):
    old = {"line": "옛 글", "priceDay": "2026-12-20"}
    ins = {"main": {"news": [], "quotes": []}, "why-us": {"items": [{"key": "US:FAKEA", "kind": "업종", "news": []}]}}
    conn = Conn(notes={"KR:TEST02": old, "KR:KEEP": {"line": "건드리지 않음"}})
    assert cli(conn, _put(tmp_path / "a", {"main": MAIN_OUT, "why-us": _why("US:FAKEA")}, inputs=ins)) == 0
    assert conn.saved_notes == ["US:FAKEA"] and set(conn.notes) == {"US:FAKEA", "KR:TEST02", "KR:KEEP"} and conn.notes["KR:TEST02"] == old     # 출력에 없는 종목 줄은 그대로
    assert "why" not in conn.payload["ai"]
    again = Conn(notes=conn.notes)
    out = {"items": {"US:FAKEA": {**_why("US:FAKEA")["items"]["US:FAKEA"], "text": "바뀐 글"}}}
    assert cli(again, _put(tmp_path / "b", {"main": MAIN_OUT, "why-us": out}, inputs=ins)) == 0
    assert again.notes["US:FAKEA"]["text"] == "바뀐 글" and len(again.notes) == 3 and again.saved_notes == ["US:FAKEA"]          # 새로 쓰면 그 줄을 바꿈


def test_check_why_copies_price_day_from_input_not_from_ai():
    inp = {"items": [{"key": "US:FAKEA", "priceDay": "2026-12-24"}, {"key": "US:FAKEB"}]}
    out = {"items": {k: {**_why(k)["items"][k], "priceDay": "1999-01-01"} for k in ("US:FAKEA", "US:FAKEB")}}
    got = B.check_why(out, inp)["items"]
    assert got["US:FAKEA"]["priceDay"] == "2026-12-24" and "priceDay" not in got["US:FAKEB"]


def test_snapshot_payload_has_price_days():
    import pandas as pd
    from quant import snapshot as SN
    days = pd.bdate_range("2026-06-01", periods=30)
    px = pd.DataFrame({"SPY": range(100, 130), "QQQ": range(200, 230)}, index=days, dtype=float)
    assert SN.build_payload(px, {}, [], as_of="2026-07-10")["priceDays"] == {"US": "2026-07-10", "KR": None}


@pytest.mark.parametrize("ai", [{"date": str(DAY), "today": None}, {"date": str(DAY), "today": "x"}, {"date": str(DAY), "today": {}}, None, ["글자"],
                                {"date": str(DAY), "why": ["글자"]}])
def test_prepare_writes_main_when_ai_or_today_is_not_usable(tmp_path, ai):
    R.prepare(Conn(ai, rows="전부"), tmp_path, force=False, env={})
    assert _inputs(tmp_path) == ["main", "why-kr-etf", "why-us"]


def test_prepare_force_writes_everything_again(tmp_path):
    R.prepare(Conn(_done(why={"US:FAKEA": {}}), pending=True, rows="전부"), tmp_path, force=True, env={})
    assert _inputs(tmp_path) == ["events", "main", "why-kr-etf", "why-us"]


def test_prepare_other_date_writes_everything(tmp_path):
    R.prepare(Conn({**_done(why={"US:FAKEA": {}}), "date": "2026-12-09"}, rows="전부"), tmp_path, force=False, env={})
    assert _inputs(tmp_path) == ["main", "why-kr-etf", "why-us"]


@pytest.mark.parametrize("ai, force", [("없음", False), (_done(), True), ({"date": str(DAY), "why": {"KR:TEST99": {}}}, False)])
def test_prepare_never_writes_empty_parts(tmp_path, ai, force):
    R.prepare(Conn(ai, [US], rows="전부"), tmp_path / "a", force=force, env={})
    assert _inputs(tmp_path / "a") == ["main", "why-us"]
    R.prepare(Conn(ai, []), tmp_path / "b", force=force, env={})
    assert _inputs(tmp_path / "b") == ["main"]


def test_prepare_events_failure_leaves_a_marker_until_next_success(tmp_path, capsys):
    mark = tmp_path / "prepare-events-failed.txt"
    R.prepare(Conn(fail={"item_detail"}, rows="전부"), tmp_path, env={})
    assert mark.read_text() == "RuntimeError" and _inputs(tmp_path) == ["main", "why-kr-etf", "why-us"]
    assert SECRET not in capsys.readouterr().out
    R.prepare(Conn(rows="전부"), tmp_path, env={})
    assert not mark.exists() and (tmp_path / "in-main.json").exists()


# ------------------------------------------------------------------ 저장과 종료 코드
def _put(d, outs, inputs=None):
    """입력 파일은 모두, 출력 파일은 outs에 있는 부분만 만든다."""
    d.mkdir(exist_ok=True)
    default = {"main": {"news": [], "quotes": []}, "why-us": {"items": [{"key": "US:FAKEA", "kind": "업종", "news": []}]}, "events": {"events": [EV_IN]}}
    for part, inp in (default if inputs is None else inputs).items():
        (d / f"in-{part}.json").write_text(json.dumps({"date": str(DAY), **inp}))
    for part, out in outs.items():
        (d / f"out-{part}.json").write_text(json.dumps(out))
    return d


ALL = {"main": MAIN_OUT, "why-us": _why("US:FAKEA"), "events": EV_OUT}


@pytest.fixture
def cli(monkeypatch):
    """main()을 가짜 연결로 부른다. 기본은 예약 실행."""
    monkeypatch.setenv("DATABASE_URL", "FAKE")
    monkeypatch.setenv("GITHUB_EVENT_NAME", "workflow_run")
    monkeypatch.delenv("GITHUB_EVENT_PATH", raising=False)

    def call(conn, d, cmd="save", *args):
        monkeypatch.setattr(R.dbconn, "connect", lambda url: conn)
        monkeypatch.setattr(sys, "argv", ["run", cmd, "--dir", str(d), *args])
        return R.main()
    return call


@pytest.fixture
def dispatch(monkeypatch, tmp_path):
    """수동 실행 흉내: 이벤트 JSON(또는 깨진 글)을 써서 GITHUB_EVENT_PATH로 가리킨다."""
    def call(text):
        f = tmp_path / "event.json"
        f.write_text(text if isinstance(text, str) else json.dumps(text))
        monkeypatch.setenv("GITHUB_EVENT_NAME", "workflow_dispatch")
        monkeypatch.setenv("GITHUB_EVENT_PATH", str(f))
    return call


def test_order_items_first_then_main_is_rewritten_once(tmp_path, cli):
    conn = Conn(price_days=PD, rows="전부")
    assert cli(conn, tmp_path / "a", "prepare", "--skip-if-done") == 0
    _put(tmp_path / "a", {"why-us": _why("US:FAKEA"), "why-kr-etf": _why("KR:TEST02")}, inputs={})
    assert cli(conn, tmp_path / "a") == 1 and "today" not in conn.payload["ai"]
    assert cli(conn, tmp_path / "b", "prepare", "--skip-if-done") == 0 and _inputs(tmp_path / "b") == ["main"]
    _put(tmp_path / "b", {"main": MAIN_OUT}, inputs={})
    assert cli(conn, tmp_path / "b") == 0 and set(conn.notes) == {"US:FAKEA", "KR:TEST02"}
    assert R.prepare(conn, tmp_path / "c", force=False, env={}) == {} and _inputs(tmp_path / "c") == []


def test_order_main_first_then_failed_items_is_not_rewritten(tmp_path, cli):
    conn = Conn()
    assert cli(conn, _put(tmp_path / "a", {"main": MAIN_OUT, "why-us": ["글자"], "events": EV_OUT})) == 1
    assert R.prepare(conn, tmp_path / "b", force=False, env={}) == {} and _inputs(tmp_path / "b") == []


def test_save_main_over_unusable_ai(tmp_path, cli):
    for i, ai in enumerate((["글자"], "글자", {"date": str(DAY), "why": ["글자"]})):
        conn = Conn(ai)
        assert cli(conn, _put(tmp_path / str(i), ALL)) == 0 and conn.payload["ai"]["today"]["what"] == "합성 한 줄"


def test_exit_0_when_everything_is_fine(tmp_path, cli, capsys):
    conn = Conn()
    assert cli(conn, _put(tmp_path / "a", ALL)) == 0 and len(conn.events) == 1 and list(conn.notes) == ["US:FAKEA"]
    assert "브리프 일부 실패" not in capsys.readouterr().out


def test_exit_1_when_main_is_malformed_but_items_are_saved(tmp_path, cli, capsys):
    for i, ai in enumerate(("없음", _done())):                        # 그날 main이 이미 있어도 이번 실패는 빨간색
        conn = Conn(ai)
        assert cli(conn, _put(tmp_path / str(i), {**ALL, "main": ["글자"]})) == 1
        assert list(conn.notes) == ["US:FAKEA"] and len(conn.events) == 1
        assert ("main 실패" in (text := capsys.readouterr().out)) and ("main 없음" in text) == (i == 0)


def test_exit_1_when_an_output_is_missing_on_schedule(tmp_path, cli, monkeypatch, capsys):
    for i, part in enumerate(ALL):
        conn = Conn(_done())
        assert cli(conn, _put(tmp_path / str(i), {k: v for k, v in ALL.items() if k != part})) == 1
        assert f"브리프 일부 실패: {part} 출력 없음\n" in capsys.readouterr().out
    monkeypatch.delenv("GITHUB_EVENT_NAME")
    assert cli(Conn(), _put(tmp_path / "x", {"main": MAIN_OUT, "events": EV_OUT})) == 1


def test_exit_1_when_events_output_is_empty_for_asked_events(tmp_path, cli, capsys):
    conn = Conn()
    assert cli(conn, _put(tmp_path / "a", {**ALL, "events": {"events": []}})) == 1
    assert "브리프 일부 실패: events 저장할 줄 없음\n" in capsys.readouterr().out and "today" in conn.payload["ai"]


def test_events_empty_output_is_fine_when_nothing_was_asked(tmp_path, cli):
    inputs = {"main": {"news": [], "quotes": []}, "events": {"events": []}}
    assert cli(Conn(), _put(tmp_path / "a", {"main": MAIN_OUT, "events": {"events": []}}, inputs)) == 0


@pytest.mark.parametrize("fail, word", [("market_events", "events 저장 실패")])
def test_exit_1_when_an_event_save_fails(tmp_path, cli, capsys, fail, word):
    conn = Conn(fail={fail})
    assert cli(conn, _put(tmp_path / "a", ALL)) == 1 and conn.payload["ai"]["today"]["what"] == "합성 한 줄"
    assert f"브리프 일부 실패: {word}\n" in capsys.readouterr().out


def test_exit_0_when_no_reason_found(tmp_path, cli, capsys):
    ai = _done(news=[], why={"US:FAKEB": {"line": "합성"}})
    conn = Conn(ai)
    inputs = {"why-us": {"items": [{"key": "US:FAKEA", "kind": "업종", "news": []}]}}
    assert cli(conn, _put(tmp_path / "a", {"why-us": {"items": {}}}, inputs)) == 0
    assert "ok 0/1개" in capsys.readouterr().out and not any("brief_scores" in q for q, _ in conn.queries)


def test_exit_1_when_event_prepare_failed(tmp_path, cli, capsys):
    d = _put(tmp_path / "a", ALL)
    (d / "prepare-events-failed.txt").write_text("RuntimeError")
    assert cli(Conn(), d) == 1 and "브리프 일부 실패: events 준비 실패\n" in capsys.readouterr().out


def test_exit_1_when_there_is_no_input(tmp_path, cli, capsys):
    assert cli(Conn(_done()), tmp_path) == 1 and "정상 부분 없음" in capsys.readouterr().out
    conn = Conn()
    conn.payload = None                                                # 요약이 아예 없는 날도 멈추지 않고 1로 끝난다
    assert cli(conn, tmp_path) == 1 and "main 없음, 정상 부분 없음" in capsys.readouterr().out


def test_failure_output_has_no_item_key_or_error_text(tmp_path, cli, capsys):
    d = _put(tmp_path / "a", {"main": {**MAIN_OUT, "news": [{**MAIN_OUT["news"][0], "outlets": SECRET}] * 3}, "why-us": _why("US:FAKEA"),
                              "events": EV_OUT})
    assert cli(Conn(fail={"market_events"}), d) == 1
    got = capsys.readouterr()
    assert "브리프 일부 실패: main 실패, events 저장 실패, main 없음\n" in got.out
    assert not any(x in got.out + got.err for x in ("US:FAKEA", "FAKEA", SECRET))


# ------------------------------------------------------------------ 수동 실행에서 고른 부분
WHY1 = {"items": [{"key": "US:FAKEA", "kind": "업종", "news": []}]}
WHY2 = {"items": [{"key": "KR:TEST02", "kind": "업종", "news": []}]}


def test_dispatch_with_blank_parts_counts_every_part(tmp_path, cli, dispatch):
    dispatch({"inputs": {"parts": ""}})
    assert cli(Conn(), _put(tmp_path / "a", ALL)) == 0
    assert cli(Conn(), _put(tmp_path / "b", {"main": MAIN_OUT, "events": EV_OUT})) == 1


def test_dispatch_chosen_parts_must_all_have_output(tmp_path, cli, dispatch, capsys):
    inputs = {"main": {}, "why-us": WHY1, "why-kr-etf": WHY2}
    dispatch({"inputs": {"parts": "why-us,why-kr-etf"}})
    assert cli(Conn(_done()), _put(tmp_path / "a", {"why-us": _why("US:FAKEA")}, inputs)) == 1
    assert "브리프 일부 실패: why-kr-etf 출력 없음\n" in capsys.readouterr().out      # 고르지 않은 main은 세지 않는다
    dispatch({"inputs": {"parts": "why-kr-stock"}})
    inputs = {"main": {}, "why-kr-stock-1": WHY1, "why-kr-stock-2": WHY2}
    assert cli(Conn(_done()), _put(tmp_path / "b", {"why-kr-stock-1": _why("US:FAKEA")}, inputs)) == 1
    assert "브리프 일부 실패: why-kr-stock-2 출력 없음\n" in capsys.readouterr().out


def test_dispatch_unchosen_parts_are_not_counted(tmp_path, cli, dispatch, capsys):
    dispatch({"inputs": {"parts": "why-us"}})
    assert cli(Conn(_done()), _put(tmp_path / "a", {"why-us": _why("US:FAKEA")})) == 0
    assert cli(Conn(), _put(tmp_path / "b", {"why-us": _why("US:FAKEA")})) == 1
    assert "브리프 일부 실패: main 없음\n" in capsys.readouterr().out


def test_dispatch_with_unreadable_event_counts_every_part(tmp_path, cli, dispatch, monkeypatch):
    d = _put(tmp_path / "a", {"why-us": _why("US:FAKEA"), "main": MAIN_OUT})
    dispatch({"inputs": {"parts": "why-us"}})
    assert cli(Conn(_done()), d) == 0                                  # 읽히면 고르지 않은 events는 세지 않는다
    for bad in ("{깨진", "[]", "{}", {"inputs": None}, {"inputs": {"parts": 3}}, {"inputs": {"parts": ["why-us"]}}):
        dispatch(bad)
        assert cli(Conn(_done()), d) == 1
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(tmp_path / "없는파일.json"))
    assert cli(Conn(_done()), d) == 1
    monkeypatch.delenv("GITHUB_EVENT_PATH")
    assert cli(Conn(_done()), d) == 1


def test_chosen_parts_rules(tmp_path):
    names = ["events", "main", "why-kr-etf", "why-kr-stock-1", "why-kr-stock-2", "why-us", "why-usx"]
    f = tmp_path / "e.json"

    def pick(parts, name="workflow_dispatch", path=str(f)):
        f.write_text(json.dumps({"inputs": {"parts": parts}}))
        return sorted(R.chosen_parts(names, {"GITHUB_EVENT_NAME": name, "GITHUB_EVENT_PATH": path}))
    assert pick(" why-us , ,main ") == ["main", "why-us"]              # 공백·빈 칸은 버리고 'why-usx'는 앞글자만 같아 고르지 않는다
    assert pick("why-kr-stock") == ["why-kr-stock-1", "why-kr-stock-2"] and pick("why-kr-stock-2") == ["why-kr-stock-2"]
    assert pick("why") == [n for n in names if n.startswith("why-")] and pick("why-k") == []
    for blank in ("", "  ", " , ", None):
        assert pick(blank) == names
    for path in ("", str(tmp_path)):
        assert pick("why-us", path=path) == names
    assert pick("why-us", name="workflow_run") == names and sorted(R.chosen_parts(names, {})) == names


# ------------------------------------------------------------------ 한국 지표 값 날짜·글 날짜(한국 값만 바뀐 날 다시 쓰기)
OLD, NEW = "2026-12-09", "2026-12-10"           # 한국 지표 값 날짜(옛·새). 미국 기준일은 DAY(2026-12-10)


def _quotes(**dates):
    """가짜 지표 목록. 값이 None이면 date 칸이 없는 옛 요약. 한국 지표는 하루 변화(change)가 있다(이유를 쓸 수 있는 값)."""
    return [{"id": k, **({"date": v} if v else {}), **({"change": 1.0} if k in B.KR_QUOTES else {})} for k, v in dates.items()]


def _qw(text="합성 이유", date=NEW, move="up"):
    """AI가 쓴 지표 이유(값 날짜 = date, 올랐음). 근거 기사는 입력에 없는 주소라 AI가 적은 날짜로 판단한다."""
    return {"line": "합성 한 줄", "text": text, "date": date, "move": move,
            "evidence": [{"type": "뉴스", "label": "합성 기사", "url": "https://e.example/q", "date": date}]}


def _full_ai(kd=OLD, **kw):
    """전체 글이 저장된 뒤의 ai(글 날짜 = kd)."""
    return {"date": str(DAY), "today": TODAY, "generatedAt": "2026-12-09T09:00+09:00", "market": {"us": "옛 미국 글", "kr": "옛 한국 글"},
            "news": [{"id": "n0", "title": "합성 제목", "score": 1}], "why": {"US:FAKEA": {"line": "합성", "score": 1}},
            "quoteWhy": {"korea": _qw("옛 korea"), "kosdaq": _qw("옛 kosdaq"), "vkospi": _qw("옛 vkospi"), "spx": _qw("옛 spx")},
            "quoteDates": {"korea": kd, "kosdaq": kd, "vkospi": kd, "spx": str(DAY)}, **kw}


def _kr_out(*ids, date=NEW, **extra):
    return {"today": {**TODAY, "what": "새 한국 한 줄"}, "market": {"kr": "새 한국 글"}, "quotes": {i: _qw(f"새 {i}", date) for i in ids}, **extra}


def _write_out(d, out):
    (d / "out-main.json").write_text(json.dumps(out))


def _kr_input(d):
    return json.loads((d / "in-main.json").read_text())


def test_kr_rewrite_full_chain_saturday_then_date_moves(tmp_path, cli):
    day = dt.date(2026, 12, 18)
    conn = Conn(None, quotes=_quotes(spx="2026-12-18", korea="2026-12-17", kosdaq="2026-12-17", vkospi="2026-12-17"), day=day)
    a = tmp_path / "a"
    assert cli(conn, a, "prepare", "--skip-if-done") == 0                  # 토요일 전체 글
    for f in a.glob("in-why-*.json"):
        f.unlink()
    _write_out(a, {**MAIN_OUT, "quotes": {"korea": _qw("옛 korea", "2026-12-17"), "kosdaq": _qw("옛 kosdaq", "2026-12-17"), "spx": _qw("옛 spx", "2026-12-18")}})
    assert cli(conn, a) == 0 and conn.payload["ai"]["quoteDates"] == {"spx": "2026-12-18", "korea": "2026-12-17", "kosdaq": "2026-12-17", "vkospi": "2026-12-17"}
    conn.payload["quotes"] = _quotes(spx="2026-12-18", korea="2026-12-18", kosdaq="2026-12-17", vkospi="2026-12-18")       # 같은 미국 날짜, 한국 값만 새로 들어옴
    b = tmp_path / "b"
    assert R.prepare(conn, b, force=False, env={}) == {"main": 0} and _inputs(b) == ["main"]       # why-*·events 입력 없음
    inp = _kr_input(b)
    assert inp["only"] == "kr" and inp["changed"] == {"korea": "2026-12-18", "vkospi": "2026-12-18"} and inp["days"]["kr"] == "2026-12-18" and "krDate" not in inp
    _write_out(b, _kr_out("korea", date="2026-12-18"))
    assert cli(conn, b) == 0
    ai = conn.payload["ai"]
    assert ai["quoteDates"]["korea"] == "2026-12-18" and ai["quoteDates"]["vkospi"] == "2026-12-18" and ai["quoteDates"]["kosdaq"] == "2026-12-17"
    assert ai["quoteWhy"]["korea"]["text"] == "새 korea" and ai["quoteWhy"]["kosdaq"]["text"] == "옛 kosdaq" and "vkospi" not in ai["quoteWhy"]
    assert ai["market"]["kr"] == "새 한국 글" and ai["today"]["what"] == "새 한국 한 줄"
    c = tmp_path / "c"
    assert R.prepare(conn, c, force=False, env={}) == {} and list(c.iterdir()) == []          # 같은 값으로 두 번 쓰지 않는다


@pytest.mark.parametrize("name, old_dates, quotes", [
    ("미국만 쉼", {"korea": "2026-12-09", "kosdaq": "2026-12-09", "spx": "2026-12-09"}, _quotes(spx="2026-12-09", korea="2026-12-11", kosdaq="2026-12-09")),
    ("첫 수집에서 한국 실패", {"spx": "2026-12-10"}, _quotes(spx="2026-12-10", korea=OLD, kosdaq=OLD)),
])
def test_kr_rewrite_us_holiday_and_late_korea_make_input(tmp_path, name, old_dates, quotes):
    conn = Conn(_full_ai(quoteDates=old_dates), quotes=quotes)
    R.prepare(conn, tmp_path, force=False, env={})
    assert _inputs(tmp_path) == ["main"] and _kr_input(tmp_path)["only"] == "kr"
    assert set(_kr_input(tmp_path)["changed"]) == ({"korea"} if name == "미국만 쉼" else {"korea", "kosdaq"})


def test_korea_holiday_writes_full_and_nothing_moved(tmp_path, cli):
    ai = {**_full_ai(), "date": "2026-12-09"}                                  # 미국 날짜만 새로 바뀜, 한국 값 날짜는 그대로(OLD)
    conn = Conn(ai, quotes=_quotes(spx=NEW, korea=OLD, kosdaq=OLD, vkospi=OLD), rows="전부")
    R.prepare(conn, tmp_path, force=False, env={})
    assert "why-us" in _inputs(tmp_path) and "only" not in _kr_input(tmp_path)
    for f in tmp_path.glob("in-why-*.json"):
        f.unlink()
    _write_out(tmp_path, MAIN_OUT)
    assert cli(conn, tmp_path) == 0 and B.kr_moved(conn.payload) == {}
    assert conn.payload["ai"]["quoteDates"] == {"spx": NEW, "korea": OLD, "kosdaq": OLD, "vkospi": OLD}


def test_kr_rewrite_saves_and_leaves_everything_else(tmp_path, cli):
    before = _full_ai()
    conn = Conn(before, quotes=_quotes(spx=NEW, korea=NEW, kosdaq=NEW, vkospi=OLD))
    R.prepare(conn, tmp_path, force=False, env={})
    assert _kr_input(tmp_path)["changed"] == {"korea": NEW, "kosdaq": NEW}
    out = _kr_out(news=MAIN_OUT["news"], why={"US:FAKEB": {"line": "x"}})
    out["market"] = {"kr": "새 한국 글", "us": "새 미국 글"}
    out["quotes"] = {"korea": _qw("새 korea"), "spx": _qw("새 spx"), "kosdaq": ["형식 틀림"]}
    _write_out(tmp_path, out)
    assert cli(conn, tmp_path) == 0
    ai = conn.payload["ai"]
    for k in ("news", "why", "generatedAt", "date"):
        assert ai[k] == before[k]
    assert ai["market"] == {"us": "옛 미국 글", "kr": "새 한국 글"} and ai["quoteWhy"]["spx"]["text"] == "옛 spx"
    assert ai["quoteWhy"]["korea"]["text"] == "새 korea" and "kosdaq" not in ai["quoteWhy"]       # 이유를 못 쓴 지표는 옛 이유가 사라진다
    assert ai["quoteWhy"]["vkospi"]["text"] == "옛 vkospi" and ai["quoteDates"]["korea"] == NEW and ai["quoteDates"]["vkospi"] == OLD
    assert not any("brief_scores" in q for q, _ in conn.queries)             # 점수 장부를 건드리지 않는다


def test_kr_rewrite_partial_move_keeps_other_reasons(tmp_path, cli):
    ai = _full_ai(quoteDates={"korea": NEW, "kosdaq": NEW, "vkospi": OLD, "spx": str(DAY)})        # 첫 실행이 korea·kosdaq를 새 날짜로 썼다
    conn = Conn(ai, quotes=_quotes(spx=NEW, korea=NEW, kosdaq=NEW, vkospi=NEW))
    R.prepare(conn, tmp_path, force=False, env={})
    assert _kr_input(tmp_path)["changed"] == {"vkospi": NEW}
    _write_out(tmp_path, _kr_out("vkospi"))
    assert cli(conn, tmp_path) == 0
    why = conn.payload["ai"]["quoteWhy"]
    assert why["korea"]["text"] == "옛 korea" and why["kosdaq"]["text"] == "옛 kosdaq" and why["vkospi"]["text"] == "새 vkospi"
    assert conn.payload["ai"]["quoteDates"] == {"korea": NEW, "kosdaq": NEW, "vkospi": NEW, "spx": str(DAY)}


def test_quotes_rewrite_answer_missing_but_notes_pass_keeps_home_time(tmp_path, cli):
    conn = _vix_conn()                                                                      # VIX 값 날짜만 바뀐 예약 실행
    before = json.loads(json.dumps(conn.payload["ai"]))
    d = tmp_path / "a"
    R.prepare(conn, d, force=False, env={}, now=NOW)
    assert _kr_input(d)["only"] == "quotes"
    (d / "in-why-kr-stock-1.json").write_text(json.dumps({"date": str(DAY), "items": [{"key": "KR:TEST01", "kind": "주식", "news": []}]}))
    (d / "out-why-kr-stock-1.json").write_text(json.dumps(_why("KR:TEST01")))             # 지표 답 파일은 없음, 종목 글만 통과
    assert cli(conn, d) == 1 and conn.saved_notes == ["KR:TEST01"]
    assert conn.payload["ai"]["generatedAt"] == before["generatedAt"] and conn.payload["ai"]["quoteWhy"] == before["quoteWhy"]


def test_kr_rewrite_failure_keeps_old_ai_and_retries(tmp_path, cli, capsys):
    before = _full_ai()
    conn = Conn(before, quotes=_quotes(spx=NEW, korea=NEW, kosdaq=OLD, vkospi=OLD))
    for i, out in enumerate((None, ["글자"], {**_kr_out("korea"), "market": {"us": "미국만"}}, {**_kr_out("korea"), "today": {**TODAY, "next": []}})):
        d = tmp_path / str(i)
        R.prepare(conn, d, force=False, env={})
        if out is not None:
            _write_out(d, out)
        assert cli(conn, d) == 1 and conn.payload["ai"] == before                        # 옛 글이 남는다
        assert "브리프 일부 실패: main " in capsys.readouterr().out
        assert R.prepare(conn, tmp_path / f"again{i}", force=False, env={}) == {"main": 0}   # 다음 예약 실행이 다시 시도한다
    d = tmp_path / "race"                                                              # 쓰는 사이 수집이 한국 값을 또 바꿈
    R.prepare(conn, d, force=False, env={})
    _write_out(d, _kr_out("korea"))
    conn.payload["quotes"] = _quotes(spx=NEW, korea="2026-12-11", kosdaq=OLD, vkospi=OLD)
    assert cli(conn, d) == 0 and conn.payload["ai"]["quoteDates"]["korea"] == NEW      # 글 날짜는 입력의 날짜
    R.prepare(conn, tmp_path / "next", force=False, env={})
    assert _kr_input(tmp_path / "next")["changed"] == {"korea": "2026-12-11"}


def test_prepare_kr_news_window_and_cutoff(tmp_path):
    day = dt.date(2026, 12, 21)                                                            # 월요일, 한국 값은 금요일
    utc = dt.timezone.utc
    rows = [("금요일 마감 가짜소식", "https://e.example/1", "통신A", "naver", dt.datetime(2026, 12, 18, 10, 0, tzinfo=utc)),
            ("토요일 밤 설명 가짜기사", "https://e.example/2", "통신B", "google_news", "2026-12-19T14:00:00+00:00"),       # 토 23:00 KST — 남음
            ("일요일 새벽 다른 가짜뉴스", "https://e.example/3", "통신C", "naver", dt.datetime(2026, 12, 19, 15, 30, tzinfo=utc)),   # 일 00:30 KST — 빠짐
            ("월요일 아침 또다른 가짜글", "https://e.example/4", "통신D", "naver", dt.datetime(2026, 12, 20, 22, 0, tzinfo=utc)),
            ("US fake headline text", "https://e.example/5", "통신E", "finnhub", dt.datetime(2026, 12, 18, 12, 0, tzinfo=utc))]
    ai = {**_full_ai("2026-12-17"), "date": str(day)}
    conn = Conn(ai, quotes=_quotes(spx="2026-12-21", korea="2026-12-18", kosdaq="2026-12-18", vkospi="2026-12-18"), news=rows, day=day)
    now = dt.datetime(2026, 12, 21, 10, 0, tzinfo=utc)
    assert R.prepare(conn, tmp_path, force=False, env={}, now=now) == {"main": 2}
    (hours,) = conn.news_hours()
    assert 36 < hours <= 168 and now - dt.timedelta(hours=hours) <= dt.datetime(2026, 12, 17, 15, 0, tzinfo=utc)     # 금요일 0시(KST)를 덮는다
    inp = _kr_input(tmp_path)
    assert inp["days"]["kr"] == "2026-12-18" and [t for c in inp["news"] for t in c["titles"]] == ["토요일 밤 설명 가짜기사", "금요일 마감 가짜소식"]
    assert {"savedNews", "savedToday", "savedMarket"} <= set(inp) and inp["savedToday"] == TODAY and inp["savedMarket"]["kr"] == "옛 한국 글"
    assert inp["bench"] == {} and [{k: v for k, v in q.items() if k != "basis"} for q in inp["quotes"]] == conn.payload["quotes"]
    assert all("basis" in q for q in inp["quotes"]) and not any("basis" in q for q in conn.payload["quotes"])       # basis는 입력에만 더한다
    plain = Conn(None, quotes=_quotes(korea="2026-12-18"), news=rows, day=day)                  # 보통 실행은 36시간, 날짜 필터 없음
    R.prepare(plain, tmp_path / "p", force=False, env={}, now=now)
    assert plain.news_hours() == [36] and len(_kr_input(tmp_path / "p")["news"]) == 5


def _kr_row(title, at, pub="통신A", url=None):
    return (title, url or f"https://e.example/{abs(hash(title))}", pub, "naver", at)


def test_prepare_kr_news_caps_at_40_clusters(tmp_path):
    utc = dt.timezone.utc
    at = dt.datetime(2026, 12, 18, 10, 0, tzinfo=utc)
    rows = [_kr_row("".join(chr(0xAC00 + (i * 97 + k * 389) % 11000) for k in range(8)), at, f"통신{i}") for i in range(60)]     # 서로 겹치지 않는 제목
    day = dt.date(2026, 12, 21)
    conn = Conn({**_full_ai("2026-12-17"), "date": str(day)}, quotes=_quotes(korea="2026-12-18"), news=rows, day=day)
    got = R.prepare(conn, tmp_path, force=False, env={}, now=dt.datetime(2026, 12, 21, 10, 0, tzinfo=utc))
    assert len(B.cluster_news([dict(zip(("title", "url", "publisher", "source", "published_at"), r)) for r in rows])) > 40
    assert got == {"main": 40} and len(_kr_input(tmp_path)["news"]) == 40


def test_prepare_kr_news_filters_articles_before_clustering(tmp_path):
    utc = dt.timezone.utc
    fri = _kr_row("코스피 금요일 외국인 순매도 마감 가짜소식", dt.datetime(2026, 12, 18, 10, 0, tzinfo=utc), "통신A", "https://e.example/f")
    mon = _kr_row("코스피 금요일 외국인 순매도 마감 가짜소식 월요일", dt.datetime(2026, 12, 20, 22, 0, tzinfo=utc), "통신B", "https://e.example/m")
    day = dt.date(2026, 12, 21)
    conn = Conn({**_full_ai("2026-12-17"), "date": str(day)}, quotes=_quotes(korea="2026-12-18"), news=[mon, fri], day=day)
    assert R.prepare(conn, tmp_path, force=False, env={}, now=dt.datetime(2026, 12, 21, 10, 0, tzinfo=utc)) == {"main": 1}
    (cluster,) = _kr_input(tmp_path)["news"]
    assert [a["url"] for a in cluster["articles"]] == ["https://e.example/f"] and cluster["outlets"] == 1      # 월요일 기사가 섞여 묶음 시각이 늦어지지 않는다


def test_prepare_kr_krdate_is_latest_of_all_kr_quotes_and_hours_round_up(tmp_path):
    utc = dt.timezone.utc
    day = dt.date(2026, 12, 21)
    ai = {**_full_ai("2026-12-18"), "date": str(day), "quoteDates": {"korea": "2026-12-18", "kosdaq": "2026-12-18", "vkospi": "2026-12-16", "spx": str(day)}}
    conn = Conn(ai, quotes=_quotes(spx=str(day), korea="2026-12-18", kosdaq="2026-12-18", vkospi="2026-12-17"), day=day)
    R.prepare(conn, tmp_path, force=False, env={}, now=dt.datetime(2026, 12, 21, 10, 1, tzinfo=utc))
    inp = _kr_input(tmp_path)
    assert inp["changed"] == {"vkospi": "2026-12-17"} and inp["days"]["kr"] == "2026-12-18"       # 바뀐 지표만이 아니라 한국 지표 전체 중 가장 늦은 날
    assert conn.news_hours() == [R.kr_news_hours({"vkospi": "2026-12-17"}, dt.datetime(2026, 12, 21, 10, 0, tzinfo=utc)) + 1]
    mon = dt.datetime(2026, 12, 21, 10, 1, tzinfo=utc)
    h = R.kr_news_hours({"korea": "2026-12-18"}, mon)
    assert h == 92 and R.kr_news_hours({"korea": "2026-12-18"}, mon.replace(minute=0)) == 91        # 1분이 남으면 시간으로 올림
    assert mon - dt.timedelta(hours=h) <= dt.datetime(2026, 12, 17, 15, 0, tzinfo=utc)


def test_kr_rewrite_judges_old_reasons_by_input_file_dates(tmp_path, cli):
    ai = _full_ai(quoteDates={"korea": NEW, "kosdaq": NEW, "vkospi": OLD, "spx": str(DAY)})
    conn = Conn(ai, quotes=_quotes(spx=NEW, korea=NEW, kosdaq=NEW, vkospi=NEW))
    R.prepare(conn, tmp_path, force=False, env={})
    _write_out(tmp_path, _kr_out("vkospi"))
    conn.payload["quotes"] = _quotes(spx=NEW, korea="2026-12-11", kosdaq=NEW, vkospi=NEW)      # 저장 직전 수집이 korea를 더 새 날짜로 바꿈
    assert cli(conn, tmp_path) == 0
    got = conn.payload["ai"]
    assert got["quoteWhy"]["korea"]["text"] == "옛 korea" and got["quoteDates"]["korea"] == NEW and got["quoteWhy"]["vkospi"]["text"] == "새 vkospi"
    R.prepare(conn, tmp_path / "next", force=False, env={})
    assert _kr_input(tmp_path / "next")["changed"] == {"korea": "2026-12-11"}


def test_kr_news_hours_bounds():
    utc = dt.timezone.utc
    mon = dt.datetime(2026, 12, 21, 10, 0, tzinfo=utc)                                       # 월요일 저녁(KST 19시)
    assert 36 < R.kr_news_hours({"korea": "2026-12-18"}, mon) <= 168
    assert mon - dt.timedelta(hours=R.kr_news_hours({"korea": "2026-12-18"}, mon)) <= dt.datetime(2026, 12, 17, 15, 0, tzinfo=utc)
    assert R.kr_news_hours({"korea": "2026-11-01"}, mon) == 168 and R.kr_news_hours({"korea": "2026-12-21"}, mon) == 36
    assert R.kr_news_hours({"korea": "깨진 날짜"}, mon) == 36 and R.kr_news_hours({}, mon) == 36 and R.kr_news_hours({"korea": " "}, mon) == 36
    assert R.kr_news_hours({"korea": "2026-12-18"}, mon.replace(tzinfo=None)) == R.kr_news_hours({"korea": "2026-12-18"}, mon)    # 시간대 없으면 UTC


def test_kr_news_hours_partial_unreadable_date():
    mon = dt.datetime(2026, 12, 21, 10, 0, tzinfo=dt.timezone.utc)
    one = R.kr_news_hours({"korea": "2026-12-18"}, mon)
    assert R.kr_news_hours({"korea": "2026-12-18", "vkospi": "깨짐"}, mon) == one > 36
    assert R.kr_news_hours({"korea": "깨짐", "vkospi": "깨짐"}, mon) == 36
    assert R.kr_news_hours({"korea": "2026-12-18", "kosdaq": "2026-12-20"}, mon) == one                 # 가장 이른 날짜


def test_prepare_kr_clears_leftover_files_and_exit_is_clean(tmp_path, cli):
    (tmp_path / "in-why-us.json").write_text("{}")
    (tmp_path / "in-events.json").write_text("{}")
    (tmp_path / R.EVENTS_FAILED).write_text("RuntimeError")
    conn = Conn(_full_ai(), quotes=_quotes(spx=NEW, korea=NEW, kosdaq=OLD, vkospi=OLD), pending=True)
    R.prepare(conn, tmp_path, force=False, env={})
    assert sorted(f.name for f in tmp_path.iterdir()) == ["in-main.json"] and not any("item_detail" in q for q, _ in conn.queries)
    _write_out(tmp_path, _kr_out("korea"))
    assert cli(conn, tmp_path) == 0


@pytest.mark.parametrize("news, want", [
    ("없음", []), (None, []), ("글자", []), ({"id": "n1"}, []), ([], []),
    ([None, "글자", {"title": "t"}, {"id": 5}, {"id": "n1", "title": "합성 제목"}, {"id": "n2"}], [{"id": "n1", "title": "합성 제목"}, {"id": "n2", "title": ""}]),
])
def test_prepare_kr_saved_news_tolerates_bad_shapes(tmp_path, news, want):
    ai = {k: v for k, v in _full_ai().items() if k != "news"} | ({} if news == "없음" else {"news": news})
    R.prepare(Conn(ai, quotes=_quotes(korea=NEW)), tmp_path, force=False, env={})
    assert _kr_input(tmp_path)["savedNews"] == want


def test_kr_rewrite_why_news_only_keeps_saved_news_ids(tmp_path, cli):
    conn = Conn(_full_ai(), quotes=_quotes(korea=NEW))
    R.prepare(conn, tmp_path, force=False, env={})
    _write_out(tmp_path, _kr_out("korea") | {"today": {**TODAY, "why_news": ["n0", "새것", "n9"]}})
    assert cli(conn, tmp_path) == 0 and conn.payload["ai"]["today"]["why_news"] == ["n0"]


# ---- 순수 함수
@pytest.mark.parametrize("payload, want", [
    ({"quotes": _quotes(korea=NEW)}, {"korea": NEW}),                                                    # ai 없음
    ({"quotes": _quotes(korea=NEW), "ai": {"date": "x"}}, {"korea": NEW}),                              # quoteDates 없음
    ({"quotes": _quotes(korea=NEW), "ai": {"quoteDates": [NEW]}}, {"korea": NEW}),                       # 목록
    ({"quotes": _quotes(korea=NEW), "ai": {"quoteDates": "글자"}}, {"korea": NEW}),
    ({"quotes": _quotes(korea=NEW), "ai": "글자"}, {"korea": NEW}),
    ({"quotes": _quotes(korea=NEW), "ai": {"quoteDates": {"korea": OLD}}}, {"korea": NEW}),            # 뒤로 간 경우도 같다
    ({"quotes": _quotes(korea=OLD), "ai": {"quoteDates": {"korea": NEW}}}, {"korea": OLD}),
    ({"quotes": _quotes(korea=NEW), "ai": {"quoteDates": {"korea": NEW}}}, {}),
    ({"quotes": "글자"}, {}), ({"quotes": None}, {}), ({}, {}), (None, {}),
    ({"quotes": _quotes(korea=None)}, {}), ({"quotes": _quotes(korea="")}, {}), ({"quotes": [None, "x", {"id": 3, "date": NEW}]}, {}),
    ({"quotes": _quotes(vix=NEW, spx=NEW)}, {}),                                                         # 한국 지표가 아니다
    ({"quotes": _quotes(vix=NEW, vkospi=NEW, kosdaq=OLD), "ai": {"quoteDates": {"kosdaq": OLD}}}, {"vkospi": NEW}),
])
def test_kr_moved_unknown_written_date_counts_as_moved(payload, want):
    assert B.kr_moved(payload) == want


def test_kr_moved_unknown_value_date_is_not_moved():
    assert B.kr_moved({"quotes": _quotes(korea=None, kosdaq=NEW), "ai": {"quoteDates": {}}}) == {"kosdaq": NEW}
    assert B.quote_dates(_quotes(spx=NEW, korea=OLD), B.KR_QUOTES) == {"korea": OLD} and B.quote_dates(_quotes(spx=NEW, korea=OLD)) == {"spx": NEW, "korea": OLD}
    assert B.quote_dates({"id": "korea"}) == {} and B.quote_dates([{"id": "korea", "date": 5}]) == {}


def test_check_kr_keeps_korean_parts_only():
    inp = {"date": NEW, "writtenOn": "2026-12-11", "quotes": _quotes(korea=NEW, spx=NEW), "savedNews": [{"id": "n0", "title": "t"}]}
    out = _kr_out("korea", "spx", news=MAIN_OUT["news"])
    out["quotes"]["spx"]["move"] = "up"
    out["market"] = {"kr": "한국", "us": "미국"}
    res = B.check_kr(out, inp)
    assert set(res) == {"today", "marketKr", "quoteWhy", "quoteSkipped", "quoteDates"} and set(res["quoteWhy"]) == {"korea"} and res["quoteDates"] == {"korea": NEW}
    both = B.check_kr(out, {**inp, "quotes": [*inp["quotes"][:1], {**inp["quotes"][1], "change": 1.0}], "changed": {"spx": NEW}})     # changed에 든 한국 밖 지표도 받는다
    assert set(both["quoteWhy"]) == {"korea", "spx"} and both["quoteDates"] == {"korea": NEW, "spx": NEW}
    for bad in ({**_kr_out("korea"), "market": {}}, {**_kr_out("korea"), "market": {"kr": "가" * 401}}, {**_kr_out("korea"), "today": None}):
        with pytest.raises(B.BriefError):
            B.check_kr(bad, inp)
    assert B.check_main(MAIN_OUT, {"news": [], "quotes": _quotes(spx=NEW, korea=OLD)})["quoteDates"] == {"spx": NEW, "korea": OLD}


def test_merge_kr_unknown_input_date_keeps_old_reason():
    ai = _full_ai()
    kr = {"today": TODAY, "marketKr": "새", "quoteWhy": {}, "quoteSkipped": [], "quoteDates": {}}          # 입력에 값 날짜가 없는 옛 요약
    out = B.merge({"ai": ai}, {"kr": kr})["ai"]
    assert out["quoteWhy"] == ai["quoteWhy"] and out["quoteDates"] == ai["quoteDates"] and out["generatedAt"] == ai["generatedAt"]
    junk = B.merge({"ai": {"market": "글자", "quoteWhy": "글자", "quoteDates": [1]}}, {"kr": {**kr, "quoteDates": {"korea": NEW}, "quoteWhy": {"korea": _qw()}}})["ai"]
    assert junk["market"] == {"kr": "새"} and set(junk["quoteWhy"]) == {"korea"} and junk["quoteDates"] == {"korea": NEW} and "why" not in junk


def test_kr_quote_ids_agree_in_three_places():
    import re
    from pathlib import Path

    from quant import snapshot as SN
    ts = re.search(r"export const KR_QUOTES = \[([^\]]*)\]", (Path(__file__).resolve().parents[1] / "lib" / "payload.ts").read_text()).group(1)
    assert [x.strip().strip("'\"") for x in ts.split(",") if x.strip()] == list(B.KR_QUOTES) == [i for i, _n, kind, _s in SN.QUOTE_DEFS if kind == "kr"]


def test_brief_md_kr_section():
    from pathlib import Path
    docs = Path(__file__).resolve().parents[1] / "docs"
    text = "\n".join(p.read_text() for p in [docs / "BRIEF.md", *sorted((docs / "brief").glob("*.md"))])
    assert "- 입력의 날짜(`date`)보다 뒤의 일은 쓰지 않는다." in text and "only: kr" in text and "`days`" in text and "krDate" not in text and "generatedAt" in text
    assert "한국 값 날짜가 글 날짜와 같으면" in text and "한국" in (R.__doc__ or "").splitlines()[2]


# ------------------------------------------------------------------ 모든 지표 다시 쓰기(only: quotes)·전체 글 입력의 지표 기사
UTC = dt.timezone.utc
VIX_URL = "https://e.example/vix"
NOW = dt.datetime(2026, 12, 11, 16, 0, tzinfo=UTC)       # 한국 12-12 01:00(기준일 12-10 + 2일 새벽)


def _vix_news():
    return [("VIX volatility index drops on fake rally", VIX_URL, "통신A", "finnhub", dt.datetime(2026, 12, 10, 20, 0, tzinfo=UTC)),       # 한국 12-11 05:00 — 기간 안
            ("Fake oil price slides on fake supply", "https://e.example/oil", "통신B", "finnhub", dt.datetime(2026, 12, 10, 12, 0, tzinfo=UTC)),   # VIX와 상관없는 제목
            ("Old VIX volatility spike fades", "https://e.example/old", "통신C", "finnhub", dt.datetime(2026, 12, 8, 12, 0, tzinfo=UTC)),        # 기간 앞
            ("Late VIX volatility story resurfaces", "https://e.example/late", "통신D", "finnhub", dt.datetime(2026, 12, 12, 3, 0, tzinfo=UTC))]    # 한국 12-12 12:00 — 기간 뒤


def _vix_conn(vix_date=NEW, **kw):
    """전체 글이 저장된 뒤 같은 기준일(DAY)에서 vix 값 날짜만 OLD → vix_date로 바뀐 날."""
    quotes = [{"id": "spx", "date": str(DAY), "change": -1.0}, {"id": "vix", "date": vix_date, "change": -3.0}]
    ai = {**_full_ai(), "quoteDates": {"spx": str(DAY), "vix": OLD, "korea": OLD},
          "quoteWhy": {"spx": _qw("옛 spx", str(DAY), "down"), "vix": _qw("옛 vix", OLD, "down"), "korea": _qw("옛 korea", OLD)}}
    return Conn(ai, quotes=quotes, news=kw.pop("news", _vix_news()), **kw)


def _vix_reason(text="새 vix", date="2026-12-30"):
    """AI가 근거 날짜를 틀리게 적어도 입력 기사(VIX_URL)의 날짜로 판단한다."""
    return {"line": "미국 증시가 올라 VIX가 내렸어요", "text": text, "date": NEW, "move": "down",
            "evidence": [{"type": "뉴스", "label": "가짜통신: VIX 하락", "url": VIX_URL, "date": date}]}


def test_vix_value_moves_rewrites_only_vix(tmp_path, cli):
    conn = _vix_conn()
    before = json.loads(json.dumps(conn.payload["ai"]))
    a = tmp_path / "a"
    assert R.prepare(conn, a, force=False, env={}, now=NOW) == {"main": 1}
    assert sorted(f.name for f in a.iterdir()) == ["in-main.json"]                       # 입력 파일은 하나뿐
    inp = _kr_input(a)
    assert inp["only"] == "quotes" and inp["changed"] == {"vix": NEW} and inp["writtenOn"] == "2026-12-12" and set(inp["quoteNews"]) == {"vix"}
    news = inp["quoteNews"]["vix"]
    assert (news["from"], news["to"]) == (NEW, "2026-12-11") and [t for c in news["news"] for t in c["titles"]] == ["VIX volatility index drops on fake rally"]
    assert "today" not in inp and all("basis" in q for q in inp["quotes"]) and not any("basis" in q for q in conn.payload["quotes"])
    out = {"quotes": {"vix": _vix_reason(), "spx": _qw("새 spx", str(DAY), "down")}, "today": {**TODAY, "what": "바뀌면 안 됨"}, "market": {"us": "바뀌면 안 됨", "kr": "바뀌면 안 됨"},
           "news": MAIN_OUT["news"], "why": {"US:FAKEB": {"line": "x"}}}
    _write_out(a, out)
    assert cli(conn, a) == 0
    ai = conn.payload["ai"]
    assert ai["quoteWhy"]["vix"]["text"] == "새 vix" and ai["quoteDates"]["vix"] == NEW
    assert ai["quoteWhy"]["vix"]["evidence"][0]["date"] == "2026-12-11"                  # 근거 날짜는 입력 기사의 한국 날짜
    for k in ("today", "market", "news", "why", "generatedAt", "date"):
        assert ai[k] == before[k], k
    assert ai["quoteWhy"]["spx"] == before["quoteWhy"]["spx"] and ai["quoteWhy"]["korea"] == before["quoteWhy"]["korea"] and ai["quoteDates"]["spx"] == str(DAY)
    assert not any("brief_scores" in q for q, _ in conn.queries)    # 점수 장부를 건드리지 않는다
    b = tmp_path / "b"
    assert R.prepare(conn, b, force=False, env={}, now=NOW) == {} and list(b.iterdir()) == []       # 같은 값으로 두 번 쓰지 않는다


def test_only_quotes_empty_and_bad_outputs(tmp_path, cli, capsys):
    conn = _vix_conn()
    R.prepare(conn, tmp_path / "a", force=False, env={}, now=NOW)
    _write_out(tmp_path / "a", {"quotes": {}})                                          # 이유를 못 찾음 = 정상
    assert cli(conn, tmp_path / "a") == 0 and "vix" not in conn.payload["ai"]["quoteWhy"] and conn.payload["ai"]["quoteDates"]["vix"] == NEW
    assert R.prepare(conn, tmp_path / "again", force=False, env={}, now=NOW) == {}      # 글 날짜가 바뀌어 다시 묻지 않는다
    for i, out in enumerate((None, ["글자"], {"quotes": ["글자"]}, {"quotes": "글자"}, {"quotes": None}, {"today": TODAY})):
        conn = _vix_conn()
        before = json.loads(json.dumps(conn.payload["ai"]))
        d = tmp_path / f"f{i}"
        R.prepare(conn, d, force=False, env={}, now=NOW)
        if out is not None:
            _write_out(d, out)
        assert cli(conn, d) == 1 and conn.payload["ai"] == before                       # 옛 글이 그대로
        assert "브리프 일부 실패: main " in capsys.readouterr().out
        assert R.prepare(conn, tmp_path / f"retry{i}", force=False, env={}, now=NOW) == {"main": 1}      # 다음 예약 실행이 다시 만든다
    conn = _vix_conn()                                                                   # prepare와 save 사이에 값 날짜가 또 바뀜
    d = tmp_path / "race"
    R.prepare(conn, d, force=False, env={}, now=NOW)
    _write_out(d, {"quotes": {"vix": _vix_reason()}})
    conn.payload["quotes"] = [{"id": "spx", "date": str(DAY), "change": -1.0}, {"id": "vix", "date": "2026-12-11", "change": 2.0}]
    assert cli(conn, d) == 0 and conn.payload["ai"]["quoteDates"]["vix"] == NEW          # 글 날짜는 입력 파일의 날짜
    R.prepare(conn, tmp_path / "next", force=False, env={}, now=NOW)
    assert _kr_input(tmp_path / "next")["changed"] == {"vix": "2026-12-11"}


def test_kr_and_vix_together(tmp_path, cli):
    quotes = _quotes(korea=NEW) + [{"id": "spx", "date": str(DAY), "change": -1.0}, {"id": "vix", "date": NEW, "change": -3.0}]
    ai = {**_full_ai(), "quoteDates": {"korea": OLD, "vix": OLD, "spx": str(DAY)},
          "quoteWhy": {"korea": _qw("옛 korea", OLD), "vix": _qw("옛 vix", OLD, "down"), "spx": _qw("옛 spx", str(DAY))}}
    conn = Conn(ai, quotes=quotes, news=_vix_news())
    R.prepare(conn, tmp_path, force=False, env={}, now=NOW)
    inp = _kr_input(tmp_path)
    assert inp["only"] == "kr" and inp["changed"] == {"korea": NEW, "vix": NEW} and "vix" in inp["quoteNews"] and sorted(f.name for f in tmp_path.iterdir()) == ["in-main.json"]
    out = _kr_out("korea")
    out["quotes"]["vix"] = _vix_reason()
    _write_out(tmp_path, out)
    assert cli(conn, tmp_path) == 0                                                     # 한 번의 저장으로 둘 다 새 글
    got = conn.payload["ai"]
    assert got["quoteWhy"]["korea"]["text"] == "새 korea" and got["quoteWhy"]["vix"]["text"] == "새 vix" and got["quoteWhy"]["spx"]["text"] == "옛 spx"
    assert got["quoteDates"] == {"korea": NEW, "vix": NEW, "spx": str(DAY)} and got["today"]["what"] == "새 한국 한 줄" and got["generatedAt"] == ai["generatedAt"]
    assert R.prepare(conn, tmp_path / "next", force=False, env={}, now=NOW) == {}


def test_moved_with_all_quotes_and_waiting_values(tmp_path):
    waiting = Conn({**_full_ai(), "quoteDates": {"spx": str(DAY), "usdkrw": OLD}},
                   quotes=[{"id": "spx", "date": str(DAY), "change": -1.0}, {"id": "usdkrw", "date": NEW, "change": None}])
    assert R.prepare(waiting, tmp_path / "w", force=False, env={}, now=NOW) == {} and list((tmp_path / "w").iterdir()) == []     # 새 값 대기만 다르면 만들지 않는다
    no_dates = {k: v for k, v in _full_ai().items() if k != "quoteDates"}                  # 글 날짜가 아예 없는 ai는 다른 것으로 본다
    conn = Conn(no_dates, quotes=[{"id": "spx", "date": str(DAY), "change": -1.0}, {"id": "vix", "date": NEW, "change": -3.0}])
    R.prepare(conn, tmp_path / "n", force=False, env={}, now=NOW)
    assert _kr_input(tmp_path / "n")["only"] == "quotes" and _kr_input(tmp_path / "n")["changed"] == {"spx": str(DAY), "vix": NEW}


def _fx_news():
    return [("Korean won weakens as fake dollar firms", "https://e.example/usd", "통신A", "finnhub", dt.datetime(2026, 12, 6, 6, 0, tzinfo=UTC)),
            ("Fakeco won a contract for fake parts", "https://e.example/won", "통신B", "finnhub", dt.datetime(2026, 12, 6, 7, 0, tzinfo=UTC)),
            ("환율 급등 가짜 소식 뒤늦게 전해져", "https://e.example/late", "통신C", "naver", dt.datetime(2026, 12, 9, 3, 0, tzinfo=UTC)),
            ("Fake stocks wrap up the week quietly", "https://e.example/spx", "통신D", "finnhub", dt.datetime(2026, 12, 10, 3, 0, tzinfo=UTC))]


def test_full_input_quote_news_basis_and_cut(tmp_path, cli):
    quotes = [{"id": "spx", "date": str(DAY), "change": -1.0}, {"id": "usdkrw", "date": "2026-12-06", "change": -2.6}]
    conn = Conn(None, universe=[], quotes=quotes, news=_fx_news())
    assert R.prepare(conn, tmp_path, force=False, env={}, now=NOW)["main"] == 4
    inp = _kr_input(tmp_path)
    assert set(inp["quoteNews"]) == {"usdkrw"} and "only" not in inp and inp["writtenOn"] == "2026-12-12"      # 기준일과 같은 spx는 없다
    fx = inp["quoteNews"]["usdkrw"]
    assert (fx["from"], fx["to"]) == ("2026-12-06", "2026-12-07") and [t for c in fx["news"] for t in c["titles"]] == ["Korean won weakens as fake dollar firms"]
    (lo, hi), = conn.between()                                                           # 기간 쿼리는 시간대 있는 한국 0시 경계(날짜 글자가 아니다)
    assert lo == dt.datetime(2026, 12, 6, tzinfo=W.KST) and hi == dt.datetime(2026, 12, 8, tzinfo=W.KST) and lo.tzinfo is not None and hi.tzinfo is not None
    assert [{k: v for k, v in q.items() if k != "basis"} for q in inp["quotes"]] == conn.payload["quotes"] and all("basis" in q for q in inp["quotes"])
    _write_out(tmp_path, MAIN_OUT)
    assert cli(conn, tmp_path) == 0 and not any("basis" in q for q in conn.payload["quotes"])      # 저장된 payload에는 basis가 없다
    quiet = Conn(None, universe=[], quotes=[quotes[0]], news=_fx_news())
    R.prepare(quiet, tmp_path / "q", force=False, env={}, now=NOW)
    assert quiet.between() == [] and _kr_input(tmp_path / "q")["quoteNews"] == {}        # 기준일과 다른 지표가 없으면 기간 쿼리 0번
    odd = [{"id": "zzz", "date": "2026-12-06", "change": 1.0}, {"id": "usdkrw", "date": "깨짐", "change": 1.0}, "글자", None]
    assert R._with_basis(odd)[0] == odd[0] and R._with_basis(odd)[2:] == ["글자", None] and R._with_basis(None) is None
    other = Conn(None, universe=[], quotes=odd, news=_fx_news())
    R.prepare(other, tmp_path / "odd", force=False, env={}, now=NOW)
    assert _kr_input(tmp_path / "odd")["quoteNews"] == {} and other.between() == []      # 모르는 지표·읽을 수 없는 날짜는 건너뜀


def test_quote_news_query_failure_is_not_swallowed(tmp_path):
    conn = Conn(None, universe=[], quotes=[{"id": "usdkrw", "date": "2026-12-06", "change": -2.6}], news=_fx_news(), fail={"between"})
    with pytest.raises(RuntimeError):
        R.prepare(conn, tmp_path, force=False, env={}, now=NOW)


def test_full_input_late_run_news_span_and_cut(tmp_path):
    rows = [("Fake base day market wrap news", "https://e.example/b", "통신A", "finnhub", dt.datetime(2026, 12, 10, 5, 0, tzinfo=UTC)),
            ("Completely different late story headline", "https://e.example/c", "통신B", "finnhub", dt.datetime(2026, 12, 11, 20, 0, tzinfo=UTC))]     # 한국 12-12 05:00 — cut(12-11 23:59) 뒤
    quotes = [{"id": "spx", "date": str(DAY), "change": -1.0}, {"id": "korea", "date": str(DAY), "change": 1.0}]
    conn = Conn(None, universe=[], quotes=quotes, news=rows)
    R.prepare(conn, tmp_path / "late", force=False, env={}, now=dt.datetime(2026, 12, 13, 1, 0, tzinfo=UTC))     # 한국 12-13 10:00 — 사흘 늦게 돈 실행
    assert conn.news_hours() == [82] and [t for c in _kr_input(tmp_path / "late")["news"] for t in c["titles"]] == ["Fake base day market wrap news"]
    normal = Conn(None, universe=[], quotes=quotes, news=rows)                            # 기준일 다음 날 밤 실행은 36시간
    R.prepare(normal, tmp_path / "normal", force=False, env={}, now=dt.datetime(2026, 12, 11, 13, 0, tzinfo=UTC))
    assert normal.news_hours() == [36]


def test_full_run_with_korean_value_date_after_base_keeps_that_days_articles(tmp_path):
    day = dt.date(2026, 12, 11)                                                          # 금요일 기준일, 코스피 값은 월요일 12-14
    rows = [("월요일 코스피 마감 외국인 가짜소식", "https://e.example/mon", "통신A", "naver", dt.datetime(2026, 12, 14, 2, 0, tzinfo=UTC)),
            ("금요일 미국 마감 전혀 다른 가짜기사", "https://e.example/fri", "통신B", "naver", dt.datetime(2026, 12, 11, 2, 0, tzinfo=UTC)),
            ("수요일 한참 뒤늦은 또다른 가짜글", "https://e.example/wed", "통신C", "naver", dt.datetime(2026, 12, 16, 3, 0, tzinfo=UTC))]       # 한국 12-16 — cut(12-15 23:59) 뒤
    quotes = [{"id": "spx", "date": str(day), "change": -1.0}, {"id": "korea", "date": "2026-12-14", "change": 1.0}]
    conn = Conn(None, universe=[], quotes=quotes, news=rows, day=day)
    R.prepare(conn, tmp_path, force=False, env={}, now=dt.datetime(2026, 12, 14, 13, 0, tzinfo=UTC))         # 월요일 밤(한국 22시)
    titles = {t for c in _kr_input(tmp_path)["news"] for t in c["titles"]}
    assert titles == {"월요일 코스피 마감 외국인 가짜소식", "금요일 미국 마감 전혀 다른 가짜기사"}


def _qn_titles(inp, qid):
    return sorted(t for c in inp["quoteNews"][qid]["news"] for t in c["titles"])


def test_quote_news_splits_one_query_by_each_quotes_own_period(tmp_path):
    def at(d, h=3):
        return dt.datetime(2026, 12, d, h, 0, tzinfo=UTC)
    rows = [("VIX volatility on the sixth", "https://e.example/v6", "통신A", "finnhub", at(6)), ("VIX volatility on the ninth", "https://e.example/v9", "통신B", "finnhub", at(9)),
            ("Korean won on the sixth", "https://e.example/u6", "통신C", "finnhub", at(6)), ("Korean won on the ninth", "https://e.example/u9", "통신D", "finnhub", at(9))]
    quotes = [{"id": "vix", "date": "2026-12-09", "change": 1.0}, {"id": "usdkrw", "date": "2026-12-06", "change": -1.0}]
    conn = Conn(None, universe=[], quotes=quotes, news=rows)
    R.prepare(conn, tmp_path, force=False, env={}, now=NOW)
    inp = _kr_input(tmp_path)
    assert len(conn.between()) == 1                                                      # 기간 전체를 한 번에 읽는다
    assert _qn_titles(inp, "vix") == ["VIX volatility on the ninth"] and _qn_titles(inp, "usdkrw") == ["Korean won on the sixth"]


def test_quote_news_keeps_only_first_eight_clusters(tmp_path):
    rows = [(f"VIX volatility uniqa{i} uniqb{i} uniqc{i} uniqd{i}", f"https://e.example/n{i}", f"통신{i}", "finnhub", dt.datetime(2026, 12, 9, 3, i, tzinfo=UTC)) for i in range(10)]
    conn = Conn(None, universe=[], quotes=[{"id": "vix", "date": "2026-12-09", "change": 1.0}], news=rows)
    R.prepare(conn, tmp_path, force=False, env={}, now=NOW)
    assert len(_kr_input(tmp_path)["quoteNews"]["vix"]["news"]) == 8


def test_quote_news_skips_waiting_values(tmp_path):
    conn = Conn(None, universe=[], quotes=[{"id": "spx", "date": str(DAY), "change": -1.0}, {"id": "usdkrw", "date": "2026-12-06", "change": None}], news=_fx_news())
    R.prepare(conn, tmp_path, force=False, env={}, now=NOW)
    assert _kr_input(tmp_path)["quoteNews"] == {} and conn.between() == []                # 새 값 대기는 기사를 찾지 않는다


def test_kr_rewrite_news_hours_use_korean_indicators_only(tmp_path):
    quotes = _quotes(korea=NEW) + [{"id": "vix", "date": "2026-12-06", "change": -3.0}]
    ai = {**_full_ai(), "quoteDates": {"korea": OLD, "vix": OLD}}
    conn = Conn(ai, quotes=quotes, news=_vix_news())
    R.prepare(conn, tmp_path, force=False, env={}, now=NOW)
    inp = _kr_input(tmp_path)
    assert inp["only"] == "kr" and set(inp["changed"]) == {"korea", "vix"} and conn.news_hours() == [49]      # 한국 값 날짜(12-10)부터, vix(12-06)는 세지 않는다


def _full_days(tmp_path, name, day, **q):
    R.prepare(Conn(None, quotes=_quotes(**q), day=day), tmp_path / name, force=True, env={})
    return _kr_input(tmp_path / name)


def test_days_full_write_us_and_kr_differ(tmp_path):
    a = _full_days(tmp_path, "a", dt.date(2026, 12, 24), spx="2026-12-24", korea="2026-12-23", kosdaq="2026-12-23", vkospi="2026-12-23")
    assert a["days"] == {"us": "2026-12-24", "kr": "2026-12-23"} and "krDate" not in a


def test_days_kr_only_monday(tmp_path):
    qd = {"spx": "2026-12-24", "korea": "2026-12-23", "kosdaq": "2026-12-23", "vkospi": "2026-12-23"}
    conn = Conn(_full_ai(quoteDates=qd, date="2026-12-24"), quotes=_quotes(spx="2026-12-24", korea="2026-12-28", kosdaq="2026-12-28", vkospi="2026-12-28"), day=dt.date(2026, 12, 24))
    R.prepare(conn, tmp_path, force=False, env={})
    b = _kr_input(tmp_path)
    assert b["only"] == "kr" and b["days"] == {"us": "2026-12-24", "kr": "2026-12-28"} and "krDate" not in b


def test_days_same_day_and_missing(tmp_path):
    c = _full_days(tmp_path, "c", dt.date(2026, 12, 29), spx="2026-12-29", korea="2026-12-29")
    assert c["days"] == {"us": "2026-12-29", "kr": "2026-12-29"}
    e = _full_days(tmp_path, "e", dt.date(2026, 12, 24), korea="2026-12-23")                      # S&P 500 없음
    assert e["days"] == {"us": None, "kr": "2026-12-23"}
    f = _full_days(tmp_path, "f", dt.date(2026, 12, 24), spx="2026-12-24", korea=None, kosdaq=None, vkospi=None)       # 한국 날짜 모두 없음
    assert f["days"] == {"us": "2026-12-24", "kr": None}
