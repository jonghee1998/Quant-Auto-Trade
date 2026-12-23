"""아침 브리프 다시 쓰기(prepare)와 종료 코드(main save). 가짜 값·가짜 연결만 쓴다(인터넷·DB 없음)."""
import datetime as dt
import json
import sys

import pytest

from quant.brief import core as B
from quant.brief import run as R

DAY = dt.date(2026, 12, 10)
SECRET = "비밀 오류 원문"
TODAY = {"what": "합성 한 줄", "why": "합성 이유", "why_news": [], "next": [{"what": "합성 일정", "why": "합성"}]}
EV_IN = {"date": "2026-11-20", "group": "us", "window": {"from": "2026-11-17", "to": "2026-11-22"}, "indicators": [{"id": "spx", "date": "2026-11-20"}]}
EV_OUT = {"events": [{"date": "2026-11-20", "group": "us", "status": "none"}]}
MAIN_OUT = {"today": {"what": "합성 한 줄", "why": "합성 이유", "why_news": [], "next": [{"what": "합성 일정", "why": "합성"}]},
            "market": {"us": "합성", "kr": "합성"},
            "news": [{"id": f"n{i}", "cat": "기타", "title": "합성 제목", "summary": ["합성"], "meaning": "합성", "where": "미국", "outlets": 1, "score": 0,
                      "links": [{"name": "통신A", "url": "https://e.example/a"}]} for i in range(3)]}


def _why(*keys):
    return {"items": {k: {"line": "합성", "text": f"합성 설명 {i}", "tags": [], "confidence": "보통", "score": 1,
                          "evidence": [{"type": "뉴스", "label": "합성 기사", "url": "https://e.example/w"}]} for i, k in enumerate(keys)}}


def _u(code, market="US", kind="업종", name="가짜종목A"):
    return {"code": code, "name": name, "market": market, "kind": kind, "r": [1, 2, 3]}


US, ETF, STOCK = _u("FAKEA"), _u("TEST02", "KR", "업종", "가짜ETF"), _u("TEST01", "KR", "주식")


class Conn:
    """가짜 DB: daily_brief 한 줄, brief_scores·market_events 추가, prepare가 읽는 표. fail에 든 이름의 쿼리는 예외를 낸다."""

    def __init__(self, ai="없음", universe=(US, ETF), fail=(), ledger=(), pending=False):
        self.payload = {"quotes": [], "bench": {}, "universe": list(universe), **({} if ai == "없음" else {"ai": ai})}
        self.fail, self.ledger, self.events, self.queries, self._rows, self.pending = set(fail), list(ledger), [], [], [], pending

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
            self._rows = [(DAY, self.payload)]
        elif q.startswith("select kind, key from brief_scores"):
            self._boom("ledger-read")
            self._rows = list(self.ledger)
        elif "distinct brief_date" in q:
            self._rows = [(DAY,)]
        elif "payload -> 'universe'" in q:
            self._rows = [(self.payload["universe"],)]
        elif "from item_detail" in q:
            self._boom("item_detail")
            ev = {"date": "2026-11-20", "kind": "day", "change": -4.0, "ratio": 3.0, "value": 100.0, "extreme": [], "show": True}
            self._rows = [("Q:spx", [ev], "us")] if self.pending else []

    def executemany(self, q, rows):
        if "market_events" in q:
            self._boom("market_events")
            self.events += rows
        else:
            assert q.startswith("insert into brief_scores")
            self._boom("ledger-insert")
            self.ledger += [(r[B.SCORE_COLS.index("kind")], r[B.SCORE_COLS.index("key")]) for r in rows]

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return self._rows

    def commit(self):
        pass

    def rollback(self):
        pass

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


def test_prepare_rewrites_main_and_skips_groups_already_written(tmp_path, fetched):
    (tmp_path / "in-why-us.json").write_text("{}")                      # 지난 실행이 남긴 입력
    conn = Conn({"date": str(DAY), "why": {"US:FAKEA": {"line": "합성"}}}, [US, _u("FAKEB"), ETF, STOCK], pending=True)
    sizes = R.prepare(conn, tmp_path, force=False, env={}, fetch=fetched)
    assert _inputs(tmp_path) == ["events", "main", "why-kr-etf", "why-kr-stock"] and "why-us" not in sizes
    assert not {"FAKEA", "FAKEB"} & set(conn.item_news()) and len(fetched.calls) == 1     # 안 쓴 한국 묶음만 찾는다


def test_prepare_skipped_stock_group_makes_no_news_query_and_no_fetch(tmp_path, fetched):
    conn = Conn({"date": str(DAY), "why": {"KR:TEST01": {"line": "합성"}}}, [US, _u("TEST03", "KR", "주식", "가짜종목B"), STOCK])
    R.prepare(conn, tmp_path, force=False, env={}, fetch=fetched)
    assert _inputs(tmp_path) == ["main", "why-us"] and conn.item_news() == ["FAKEA"] and fetched.calls == []


def test_prepare_skips_every_chunk_of_a_written_group(tmp_path):
    many = [_u(f"FAKE{i:02d}") for i in range(30)]
    R.prepare(Conn(None, many), tmp_path / "a", force=False, env={})
    assert _inputs(tmp_path / "a") == ["main", "why-us-1", "why-us-2"]
    R.prepare(Conn({"date": str(DAY), "why": {"US:FAKE07": {}}}, many), tmp_path / "b", force=False, env={})
    assert _inputs(tmp_path / "b") == ["main"]


@pytest.mark.parametrize("ai", [{"date": str(DAY), "today": None}, {"date": str(DAY), "today": "x"}, {"date": str(DAY), "today": {}}, None, ["글자"],
                                {"date": str(DAY), "why": ["글자"]}])
def test_prepare_writes_main_when_ai_or_today_is_not_usable(tmp_path, ai):
    R.prepare(Conn(ai), tmp_path, force=False, env={})
    assert _inputs(tmp_path) == ["main", "why-kr-etf", "why-us"]


def test_prepare_force_writes_everything_again(tmp_path):
    R.prepare(Conn(_done(why={"US:FAKEA": {}}), pending=True), tmp_path, force=True, env={})
    assert _inputs(tmp_path) == ["events", "main", "why-kr-etf", "why-us"]


def test_prepare_other_date_writes_everything(tmp_path):
    R.prepare(Conn({**_done(why={"US:FAKEA": {}}), "date": "2026-12-09"}), tmp_path, force=False, env={})
    assert _inputs(tmp_path) == ["main", "why-kr-etf", "why-us"]


@pytest.mark.parametrize("ai, force", [("없음", False), (_done(), True), ({"date": str(DAY), "why": {"KR:TEST99": {}}}, False)])
def test_prepare_never_writes_empty_parts(tmp_path, ai, force):
    R.prepare(Conn(ai, [US]), tmp_path / "a", force=force, env={})
    assert _inputs(tmp_path / "a") == ["main", "why-us"]
    R.prepare(Conn(ai, []), tmp_path / "b", force=force, env={})
    assert _inputs(tmp_path / "b") == ["main"]


def test_prepare_events_failure_leaves_a_marker_until_next_success(tmp_path, capsys):
    mark = tmp_path / "prepare-events-failed.txt"
    R.prepare(Conn(fail={"item_detail"}), tmp_path, env={})
    assert mark.read_text() == "RuntimeError" and _inputs(tmp_path) == ["main", "why-kr-etf", "why-us"]
    assert SECRET not in capsys.readouterr().out
    R.prepare(Conn(), tmp_path, env={})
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
    conn = Conn()
    assert cli(conn, tmp_path / "a", "prepare", "--skip-if-done") == 0
    _put(tmp_path / "a", {"why-us": _why("US:FAKEA"), "why-kr-etf": _why("KR:TEST02")}, inputs={})
    assert cli(conn, tmp_path / "a") == 1 and "today" not in conn.payload["ai"]
    assert cli(conn, tmp_path / "b", "prepare", "--skip-if-done") == 0 and _inputs(tmp_path / "b") == ["main"]
    _put(tmp_path / "b", {"main": MAIN_OUT}, inputs={})
    assert cli(conn, tmp_path / "b") == 0 and set(conn.payload["ai"]["why"]) == {"US:FAKEA", "KR:TEST02"}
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
    assert cli(conn, _put(tmp_path / "a", ALL)) == 0 and len(conn.events) == 1 and list(conn.payload["ai"]["why"]) == ["US:FAKEA"]
    assert "브리프 일부 실패" not in capsys.readouterr().out


def test_exit_1_when_main_is_malformed_but_items_are_saved(tmp_path, cli, capsys):
    for i, ai in enumerate(("없음", _done())):                        # 그날 main이 이미 있어도 이번 실패는 빨간색
        conn = Conn(ai)
        assert cli(conn, _put(tmp_path / str(i), {**ALL, "main": ["글자"]})) == 1
        assert list(conn.payload["ai"]["why"]) == ["US:FAKEA"] and len(conn.events) == 1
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


@pytest.mark.parametrize("fail, word", [("market_events", "events 저장 실패"), ("ledger-insert", "ledger 실패"), ("ledger-read", "ledger 실패")])
def test_exit_1_when_a_ledger_or_event_save_fails(tmp_path, cli, capsys, fail, word):
    conn = Conn(fail={fail})
    assert cli(conn, _put(tmp_path / "a", ALL)) == 1 and conn.payload["ai"]["today"]["what"] == "합성 한 줄"
    assert f"브리프 일부 실패: {word}\n" in capsys.readouterr().out


def test_exit_0_when_carried_rows_are_filtered_and_no_reason_found(tmp_path, cli, capsys):
    ai = _done(news=[], why={"US:FAKEB": {"score": 1}})
    conn = Conn(ai, ledger=[("종목", "US:FAKEB")])
    inputs = {"why-us": {"items": [{"key": "US:FAKEA", "kind": "업종", "news": []}]}}
    assert cli(conn, _put(tmp_path / "a", {"why-us": {"items": {}}}, inputs)) == 0
    assert "뉴스 점수 장부: 0줄 추가" in (text := capsys.readouterr().out) and "ok 0/1개" in text and len(conn.ledger) == 1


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
    assert cli(Conn(fail={"market_events", "ledger-read"}), d) == 1
    got = capsys.readouterr()
    assert "브리프 일부 실패: main 실패, events 저장 실패, ledger 실패, main 없음\n" in got.out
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
