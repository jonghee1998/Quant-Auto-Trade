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

    def __init__(self, ai="없음", universe=(US, ETF), fail=(), ledger=(), pending=False, quotes=(), news=(), day=DAY):
        self.payload = {"quotes": list(quotes), "bench": {}, "universe": list(universe), **({} if ai == "없음" else {"ai": ai})}
        self.fail, self.ledger, self.events, self.queries, self._rows, self.pending = set(fail), list(ledger), [], [], [], pending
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
        elif "make_interval" in q:
            self._rows = list(self.news)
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

    def news_hours(self):
        """_news가 받은 시간 인자들."""
        return [a[0] for q, a in self.queries if "make_interval" in q]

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


# ------------------------------------------------------------------ 한국 지표 값 날짜·글 날짜(한국 값만 바뀐 날 다시 쓰기)
OLD, NEW = "2026-12-09", "2026-12-10"           # 한국 지표 값 날짜(옛·새). 미국 기준일은 DAY(2026-12-10)


def _quotes(**dates):
    """가짜 지표 목록. 값이 None이면 date 칸이 없는 옛 요약."""
    return [{"id": k, **({"date": v} if v else {})} for k, v in dates.items()]


def _qw(text="합성 이유"):
    return {"line": "합성 한 줄", "text": text, "evidence": [{"type": "뉴스", "label": "합성 기사", "url": "https://e.example/q"}]}


def _full_ai(kd=OLD, **kw):
    """전체 글이 저장된 뒤의 ai(글 날짜 = kd)."""
    return {"date": str(DAY), "today": TODAY, "generatedAt": "2026-12-09T09:00+09:00", "market": {"us": "옛 미국 글", "kr": "옛 한국 글"},
            "news": [{"id": "n0", "title": "합성 제목", "score": 1}], "why": {"US:FAKEA": {"line": "합성", "score": 1}},
            "quoteWhy": {"korea": _qw("옛 korea"), "kosdaq": _qw("옛 kosdaq"), "vkospi": _qw("옛 vkospi"), "spx": _qw("옛 spx")},
            "quoteDates": {"korea": kd, "kosdaq": kd, "vkospi": kd, "spx": str(DAY)}, **kw}


def _kr_out(*ids, **extra):
    return {"today": {**TODAY, "what": "새 한국 한 줄"}, "market": {"kr": "새 한국 글"}, "quotes": {i: _qw(f"새 {i}") for i in ids}, **extra}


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
    _write_out(a, {**MAIN_OUT, "quotes": {"korea": _qw("옛 korea"), "kosdaq": _qw("옛 kosdaq"), "spx": _qw("옛 spx")}})
    assert cli(conn, a) == 0 and conn.payload["ai"]["quoteDates"] == {"spx": "2026-12-18", "korea": "2026-12-17", "kosdaq": "2026-12-17", "vkospi": "2026-12-17"}
    conn.payload["quotes"] = _quotes(spx="2026-12-18", korea="2026-12-18", kosdaq="2026-12-17", vkospi="2026-12-18")       # 같은 미국 날짜, 한국 값만 새로 들어옴
    b = tmp_path / "b"
    assert R.prepare(conn, b, force=False, env={}) == {"main": 0} and _inputs(b) == ["main"]       # why-*·events 입력 없음
    inp = _kr_input(b)
    assert inp["only"] == "kr" and inp["changed"] == {"korea": "2026-12-18", "vkospi": "2026-12-18"} and inp["krDate"] == "2026-12-18"
    _write_out(b, _kr_out("korea"))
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
    conn = Conn(ai, quotes=_quotes(spx=NEW, korea=OLD, kosdaq=OLD, vkospi=OLD))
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
    assert conn.ledger == [] and not any("brief_scores" in q for q, _ in conn.queries)             # 점수 장부를 건드리지 않는다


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
    assert inp["krDate"] == "2026-12-18" and [t for c in inp["news"] for t in c["titles"]] == ["토요일 밤 설명 가짜기사", "금요일 마감 가짜소식"]
    assert {"savedNews", "savedToday", "savedMarket"} <= set(inp) and inp["savedToday"] == TODAY and inp["savedMarket"]["kr"] == "옛 한국 글"
    assert inp["bench"] == {} and inp["quotes"] == conn.payload["quotes"]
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
    assert inp["changed"] == {"vkospi": "2026-12-17"} and inp["krDate"] == "2026-12-18"       # 바뀐 지표만이 아니라 한국 지표 전체 중 가장 늦은 날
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
    inp = {"quotes": _quotes(korea=NEW, spx=NEW), "savedNews": [{"id": "n0", "title": "t"}]}
    out = _kr_out("korea", "spx", news=MAIN_OUT["news"])
    out["market"] = {"kr": "한국", "us": "미국"}
    res = B.check_kr(out, inp)
    assert set(res) == {"today", "marketKr", "quoteWhy", "quoteSkipped", "quoteDates"} and set(res["quoteWhy"]) == {"korea"} and res["quoteDates"] == {"korea": NEW}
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


def test_brief_md_rules_version_and_kr_section():
    from pathlib import Path
    text = (Path(__file__).resolve().parents[1] / "docs" / "BRIEF.md").read_text()
    assert B.rules_version(text) == "e57d1c1570a4"                                                         # '뉴스 점수' 절 그대로
    assert "- 입력의 날짜(`date`)보다 뒤의 일은 쓰지 않는다." in text and "only: kr" in text and "krDate" in text and "generatedAt" in text
    assert "한국 값 날짜가 글 날짜와 같으면" in text and "한국" in (R.__doc__ or "").splitlines()[2]
