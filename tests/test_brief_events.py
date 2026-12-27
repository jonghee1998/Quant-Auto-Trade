"""지표 주요 사건: 아침 브리프 events 부분(quant/brief/events.py, run.py 연결). 가짜 값만 쓴다."""
import json
from datetime import date

import pytest

from quant.brief import events as EV

DAY = date(2026, 12, 10)


def _ev(d, kind="day", ratio=3.0, show=True, start=None, change=-4.0):
    e = {"date": d, "kind": kind, "change": change, "ratio": ratio, "value": 100.0, "extreme": [], "show": show,
         "after1w": 1.0, "after4w": None}
    if start:
        e["start"] = start
    return e


def _details():
    return {"spx": {"group": "us", "events": [_ev("2026-11-20"), _ev("2026-11-03", ratio=2.6, show=False), _ev(str(DAY))]},
            "vix": {"group": "us", "events": [_ev("2026-11-21", ratio=4.0, change=30.0)]},
            "korea": {"group": "kr", "events": [_ev("2026-09-05", kind="5d", start="2026-09-01")]}}


def test_pending_groups_nearby_dates_skips_today_hidden_and_done():
    todo = EV.pending(_details(), [], DAY, {"spx": "S&P 500", "vix": "VIX", "korea": "코스피"})
    assert [(e["date"], e["group"]) for e in todo] == [("2026-11-21", "us"), ("2026-09-05", "kr")]
    us = todo[0]
    assert {i["id"] for i in us["indicators"]} == {"spx", "vix"}          # 7일 안의 같은 묶음 → 사건 하나, 대표는 배수 큰 날
    assert us["window"] == {"from": "2026-11-17", "to": "2026-11-23"}
    assert todo[1]["window"]["from"] == "2026-08-29"                       # 5일 급변은 누적 시작일 3일 전부터
    assert all(i["date"] != str(DAY) for e in todo for i in e["indicators"])   # 오늘 것은 내일 찾는다
    assert all(i["date"] != "2026-11-03" for e in todo for i in e["indicators"])  # 화면에 안 보이는 후보는 찾지 않는다


def test_pending_skips_found_and_recent_none_but_retries_old_none_once():
    found = [{"date": date(2026, 11, 20), "grp": "us", "status": "found", "tries": 1, "last_try": date(2026, 11, 22),
              "sources": [{"date": "2026-11-20"}, {"date": "2026-11-21"}]}]       # 두 후보(11-20·11-21) 모두 사건 날 기사가 있다
    todo = EV.pending(_details(), found, DAY)
    assert [e["group"] for e in todo] == ["kr"]
    recent_none = [{"date": date(2026, 11, 21), "grp": "us", "status": "none", "tries": 1, "last_try": date(2026, 12, 8)}]
    assert [e["group"] for e in EV.pending(_details(), recent_none, DAY)] == ["kr"]
    old_none = [{"date": date(2026, 11, 21), "grp": "us", "status": "none", "tries": 1, "last_try": date(2026, 11, 25)}]
    todo = EV.pending(_details(), old_none, DAY)
    assert todo[0]["group"] == "us" and todo[0]["retry"] and todo[0]["date"] == "2026-11-21"   # 같은 줄을 고쳐 쓰게 같은 날짜
    tried_twice = [dict(old_none[0], tries=2)]
    assert [e["group"] for e in EV.pending(_details(), tried_twice, DAY)] == ["kr"]


def test_pending_cap_and_newest_first():
    det = {"spx": {"group": "us", "events": [_ev(f"2026-{m:02d}-15") for m in range(1, 12)]},
           "korea": {"group": "kr", "events": [_ev(f"2026-{m:02d}-10") for m in range(1, 12)]}}
    todo = EV.pending(det, [], DAY)
    assert len(todo) == EV.CAP and todo[0]["date"] == "2026-11-15"
    assert [e["date"] for e in todo] == sorted((e["date"] for e in todo), reverse=True)


def test_build_input_adds_hints_and_window_news_by_market():
    todo = EV.pending(_details(), [], DAY)
    hints = {"2026-11-21": {"vix": {"line": "가짜 이유", "text": "가짜", "evidence": []}, "korea": {"line": "다른 지표"}}}
    news = [{"title": "Fake market selloff", "url": "https://example.com/1", "publisher": "가짜통신", "source": "finnhub",
             "published_at": "2026-11-21T14:00:00+00:00"},
            {"title": "가짜 코스피 기사", "url": "https://example.com/2", "publisher": "가짜일보", "source": "naver",
             "published_at": "2026-11-21T01:00:00+00:00"},
            {"title": "Old fake news", "url": "https://example.com/3", "publisher": "가짜통신", "source": "finnhub",
             "published_at": "2026-10-01T00:00:00+00:00"}]
    inp = EV.build_input(DAY, todo, hints, news)
    us = inp["events"][0]
    assert list(us["hints"]) == ["2026-11-21:vix"]
    assert [c["titles"][0] for c in us["news"]] == ["Fake market selloff"]   # 미국 묶음엔 미국 기사, 기간 밖 기사 없음
    json.dumps(inp)


def _inp():
    return EV.build_input(DAY, EV.pending(_details(), [], DAY), {}, [])


def _src(d="2026-11-21", url="https://example.com/a"):
    return {"outlet": "가짜통신", "date": d, "title": "가짜 기사 제목", "url": url}


def test_check_events_keeps_valid_found_and_none():
    out = {"events": [
        {"date": "2026-11-21", "group": "us", "status": "found", "title": "가짜 사건", "what": "가짜 일", "why": "가짜 이유",
         "sources": [_src(), _src(d="2026-12-01"), _src(url=None)]},
        {"date": "2026-09-05", "group": "kr", "status": "none"},
        {"date": "2026-01-01", "group": "us", "status": "found", "title": "입력에 없음", "what": "x", "why": "x", "sources": [_src()]}]}
    rows, notes = EV.check_events(out, _inp())
    assert [(r["date"], r["grp"], r["status"]) for r in rows] == [("2026-11-21", "us", "found"), ("2026-09-05", "kr", "none")]
    assert rows[0]["sources"] == [_src()] and rows[0]["qids"] == ["spx", "vix"]     # 기간 밖·주소 없는 기사는 버림
    assert rows[1]["title"] is None and rows[1]["sources"] == []


def test_check_events_found_without_usable_source_becomes_none_and_bad_text_is_not_saved():
    out = {"events": [
        {"date": "2026-11-21", "group": "us", "status": "found", "title": "가짜", "what": "가짜", "why": "가짜", "sources": [_src(d="2025-01-01")]},
        {"date": "2026-09-05", "group": "kr", "status": "found", "title": "제" * 41, "what": "x", "why": "x", "sources": [_src(d="2026-09-02")]}]}
    rows, notes = EV.check_events(out, _inp())
    assert [(r["grp"], r["status"]) for r in rows] == [("us", "none")]     # 근거 없는 설명은 싣지 않는다
    assert any("40자" in n for n in notes)


def test_check_events_rejects_garbage():
    assert EV.check_events({"events": "x"}, _inp())[0] == []
    assert EV.check_events([], _inp())[0] == []
    for bad in (5, True):                                                  # 숫자·true도 예외 없이 빈 결과
        assert EV.check_events({"events": bad}, _inp()) == ([], [])
        assert EV.check_events(bad, _inp()) == ([], [])
    rows, _ = EV.check_events({"events": [{"date": "2026-11-21", "group": "us", "status": "maybe"}]}, _inp())
    assert rows == []


_US = {"date": "2026-11-21", "group": "us", "status": "found", "title": "가짜 사건", "what": "가짜 일", "why": "가짜 이유"}
_KR_NONE = {"date": "2026-09-05", "group": "kr", "status": "none"}


@pytest.mark.parametrize("sources", [{"0": _src()}, {}, "가짜 글자", "", False, 3])
def test_check_events_wrong_sources_shape_is_not_saved_as_none(sources):
    # 형식 오류를 '못 찾음'으로 적으면 7일 동안 다시 묻지 않는다 — 줄을 남기지 않아야 다음 날 다시 묻는다
    rows, notes = EV.check_events({"events": [{**_US, "sources": sources}, _KR_NONE]}, _inp())
    assert [(r["grp"], r["status"]) for r in rows] == [("kr", "none")]
    assert len(notes) == 1 and "2026-11-21 us" in notes[0] and "sources" in notes[0] and "가짜 글자" not in notes[0]


@pytest.mark.parametrize("extra", [{}, {"sources": None}, {"sources": []}])
def test_check_events_missing_sources_still_becomes_none(extra):
    rows, _ = EV.check_events({"events": [{**_US, **extra}]}, _inp())
    assert [(r["grp"], r["status"]) for r in rows] == [("us", "none")]


@pytest.mark.parametrize("group", [["us"], {"us": 1}, 7, None])
def test_check_events_skips_non_string_group(group):
    rows, _ = EV.check_events({"events": [{**_US, "group": group, "sources": [_src()]}, {**_US, "sources": [_src()]}]}, _inp())
    assert [(r["grp"], r["status"]) for r in rows] == [("us", "found")]


class _Cur:
    def __init__(self, conn):
        self.c = conn

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, q, args=None):
        self.c.queries.append(q)
        self.c.calls.append((q, args))
        if "payload -> 'universe'" in q:
            self._rows = [(self.c.payload.get("universe"),)]
        elif "from daily_brief order by date desc" in q:
            self._rows = [(DAY, self.c.payload)]
        elif "from item_detail" in q:
            self._rows = [(f"Q:{k}", v["events"], v["group"]) for k, v in _details().items()]
        elif "from market_events" in q:
            self._rows = []
        elif "payload -> 'ai' -> 'quoteWhy'" in q:
            self._rows = []
        else:
            self._rows = []

    def executemany(self, q, rows):
        self.c.many.append((q, rows))

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return self._rows


class _Conn:
    def __init__(self, payload):
        self.payload, self.queries, self.calls, self.many, self.commits = payload, [], [], [], 0

    def cursor(self):
        return _Cur(self)

    def commit(self):
        self.commits += 1

    def rollback(self):
        pass


def test_prepare_events_writes_input_only_when_pending(tmp_path):
    from quant.brief.run import prepare_events
    conn = _Conn({})
    assert prepare_events(conn, tmp_path, DAY) == 2
    inp = json.loads((tmp_path / "in-events.json").read_text())
    assert inp["date"] == str(DAY) and len(inp["events"]) == 2
    assert all(i["name"] != i["id"] for i in inp["events"][0]["indicators"])   # 지표 이름이 붙는다


def test_save_events_only_part_goes_to_market_events_and_leaves_ai_untouched(tmp_path):
    from quant.brief.run import save
    conn = _Conn({"ai": {"date": "2026-12-09", "generatedAt": "x"}})
    inp = _inp()
    (tmp_path / "in-events.json").write_text(json.dumps(inp))
    (tmp_path / "out-events.json").write_text(json.dumps({"events": [{"date": "2026-09-05", "group": "kr", "status": "none"}]}))
    st = save(conn, tmp_path, out=lambda s: None, env={})
    assert st["events"].startswith("ok")
    assert not any("update daily_brief" in q for q in conn.queries)     # ai.date를 찍지 않아 아침 브리프가 막히지 않는다
    (q, rows), = conn.many
    assert "insert into market_events" in q and rows[0]["grp"] == "kr" and rows[0]["day"] == str(DAY)


def test_pending_groups_only_candidates_within_two_days():
    # 사건 날짜가 12-03과 12-07인 같은 묶음 후보는 사건 둘, 하루 차이(12-03·12-04)는 하나. 대표 날짜에서 2일 넘는 후보는 다른 사건.
    det = {"spx": {"group": "us", "events": [_ev("2026-12-03", ratio=3.0), _ev("2026-12-07", ratio=4.0)]},
           "vix": {"group": "us", "events": [_ev("2026-12-04", ratio=2.6)]}}
    todo = EV.pending(det, [], DAY)
    assert [(e["date"], sorted(i["date"] for i in e["indicators"])) for e in todo] == [("2026-12-07", ["2026-12-07"]), ("2026-12-03", ["2026-12-03", "2026-12-04"])]
    chain = {"spx": {"group": "us", "events": [_ev("2026-11-01", ratio=4.0), _ev("2026-11-03", ratio=3.0), _ev("2026-11-05", ratio=2.6)]}}
    todo = EV.pending(chain, [], DAY)                                         # 사슬(2일씩 이어짐)로는 묶지 않는다
    for e in todo:
        key = date.fromisoformat(e["date"])
        assert all(abs((date.fromisoformat(i["date"]) - key).days) <= EV.GROUP_NEAR for i in e["indicators"])
    assert [e["date"] for e in todo] == ["2026-11-05", "2026-11-01"] and EV.GROUP_NEAR == 2


def _fit_rows(day_str="2026-11-08", **kw):
    return {"date": date.fromisoformat(day_str), "grp": "us", "status": "none", "tries": 1, "last_try": date(2026, 11, 20), **kw}


def test_pending_retry_group_keeps_retry_date_and_only_near_candidates():
    det = {"spx": {"group": "us", "events": [_ev("2026-11-01", ratio=4.0), _ev("2026-11-08", ratio=3.0), _ev("2026-11-09", ratio=2.6), _ev("2026-11-15", ratio=2.5)]}}
    todo = EV.pending(det, [_fit_rows()], DAY)                                # 옛 none 줄(기간 없음)이 7일 안 후보를 모두 덮는다
    retry = [e for e in todo if e["retry"]]
    assert len(retry) == 1 and retry[0]["date"] == "2026-11-08"
    assert {i["date"] for i in retry[0]["indicators"]} == {"2026-11-08", "2026-11-09"}       # 2일 안의 후보만
    far = [e for e in todo if not e["retry"]]
    assert sorted(e["date"] for e in far) == ["2026-11-01", "2026-11-15"]    # 멀리 있는 후보는 자기 사건으로 따로 묻는다
    assert all("replace" not in e for e in todo)


def test_slide_window_runs_from_start_to_end():
    # 몇 주 급변은 시작일 3일 전부터 끝난 날 2일 뒤까지 기사를 찾는다(끝부분 기사만 보면 시작 이유를 놓친다).
    e = _ev("2026-10-28", kind="slide", change=-20.0)
    e["end"] = "2026-11-25"
    todo = EV.pending({"copper": {"group": "copper", "events": [e]}}, [], DAY)
    assert todo[0]["date"] == "2026-10-28"
    assert todo[0]["window"] == {"from": "2026-10-25", "to": "2026-11-27"}
    assert todo[0]["indicators"][0]["end"] == "2026-11-25"


def _slide_cand():
    e = _ev("2026-10-28", kind="slide", change=-20.0)
    e["end"] = "2026-11-25"
    return {"copper": {"group": "copper", "events": [e]}}


def test_slide_refreshes_a_nearby_explanation_that_did_not_look_to_its_end():
    # Codex P2(#531): 시작 무렵에 이미 찾은 하루짜리 설명(10.30)이 있으면 몇 주 급락 전체의 이유로 그대로 붙었다.
    old = {"date": date(2026, 10, 30), "grp": "copper", "status": "found", "tries": 1, "last_try": date(2026, 10, 31),
           "win_to": date(2026, 11, 1), "sources": [{"date": "2026-10-30"}]}
    todo = EV.pending(_slide_cand(), [old], DAY)
    assert len(todo) == 1 and todo[0]["retry"] and todo[0]["date"] == "2026-10-30"   # 같은 줄을 고쳐 쓴다
    assert todo[0]["window"] == {"from": "2026-10-25", "to": "2026-11-27"}
    done = dict(old, win_to=date(2026, 11, 27))                                     # 끝까지 찾아본 뒤에는 다시 묻지 않는다
    assert EV.pending(_slide_cand(), [done], DAY) == []
    day_row = dict(old, date=date(2026, 11, 20), grp="us", win_to=date(2026, 11, 22), sources=[{"date": "2026-11-20"}, {"date": "2026-11-21"}])
    assert [e["group"] for e in EV.pending(_details(), [day_row], DAY)] == ["kr"]      # 하루 후보는 예전처럼 덮인다


def test_save_keeps_a_found_explanation_but_widens_the_searched_window():
    # 다시 찾아 '못 찾음'이 와도 설명은 지우지 않고, 찾아본 기간만 넓혀 다음 날 또 묻지 않게 한다.
    # (로컬 Postgres에서 found → none → found 순서로 실제 확인함 — 설명 유지, 기간은 합집합, tries 증가)
    from quant.brief.run import KEEP_FOUND, save_events
    conn = _Conn({})
    row = {"date": "2026-10-30", "grp": "copper", "qids": ["copper"], "status": "none", "title": None, "what": None, "why": None,
           "sources": [], "win_from": "2026-10-25", "win_to": "2026-11-27"}
    assert save_events(conn, [row], DAY) == 1
    (q, _rows), = conn.many
    for col in ("status", "title", "what", "why", "sources"):
        assert f"{col} = case when {KEEP_FOUND} then market_events.{col} else excluded.{col} end" in q
    assert "greatest(market_events.win_to, excluded.win_to)" in q and "least(market_events.win_from, excluded.win_from)" in q
    assert "where market_events.status" not in q                                   # 찾은 줄도 기간·tries는 고친다
    assert "not %(replace)s::boolean" in KEEP_FOUND and [r["replace"] for r in _rows] == [False]    # replace 칸이 없는 줄도 False로 채워 넘긴다


def test_pending_without_cap_returns_whole_backlog_and_status_counts_it():
    # 관리자 화면 '사건 찾기 현황': 하루 한도(CAP) 때문에 밀린 수를 묶음별로 센다.
    det = {"spx": {"group": "us", "events": [_ev(f"2026-{m:02d}-15") for m in range(1, 12)]},
           "korea": {"group": "kr", "events": [_ev(f"2026-{m:02d}-10") for m in range(1, 12)]}}
    every = EV.pending(det, [], DAY, cap=None)
    assert len(every) == 22 and EV.pending(det, [], DAY) == every[:EV.CAP]
    st = EV.status(every, every[:EV.CAP])
    assert st == {"asked": EV.CAP, "backlog": 22 - EV.CAP, "cap": EV.CAP, "byGroup": {"kr": 11, "us": 11}}
    assert EV.status([], []) == {"asked": 0, "backlog": 0, "cap": EV.CAP, "byGroup": {}}


def test_prepare_events_saves_job_status_for_admin(tmp_path):
    from quant.brief.run import prepare_events
    conn = _Conn({})
    prepare_events(conn, tmp_path, DAY)
    (q, params), = [(q, p) for q, p in conn.calls if "job_status" in q]
    assert params[0] == "events" and params[1] == str(DAY)
    assert json.loads(params[2]) == {"asked": 2, "backlog": 0, "cap": EV.CAP, "byGroup": {"kr": 1, "us": 1}}


def test_pending_puts_market_groups_before_favorited_stocks_within_the_cap():
    # 사용자 확정: 시장 지표 먼저, 즐겨찾기 종목은 남는 한도로(하루 15건 그대로)
    det = {"spx": {"group": "us", "events": [_ev(f"2026-{m:02d}-15") for m in range(1, 11)]},
           "US:FAKEA": {"group": "US:FAKEA", "events": [_ev("2026-12-01"), _ev("2026-11-05"), _ev("2026-10-01"),
                                                        _ev("2026-09-01"), _ev("2026-08-01"), _ev("2026-07-01")]},
           "US:SKIP": {"group": None, "events": [_ev("2026-12-02")]}}   # 즐겨찾기 아님(묶음 없음) → 찾지 않음
    every = EV.pending(det, [], DAY, {"US:FAKEA": "가짜종목A"}, cap=None)
    assert [e["group"] for e in every] == ["us"] * 10 + ["US:FAKEA"] * 6
    assert every[10]["date"] == "2026-12-01" and every[10]["groupName"] == "가짜종목A"
    todo = EV.pending(det, [], DAY, {"US:FAKEA": "가짜종목A"})
    assert len(todo) == EV.CAP and sum(e["group"] == "US:FAKEA" for e in todo) == EV.CAP - 10
    assert EV.status(every, todo)["byGroup"] == {"US:FAKEA": 6, "us": 10}


def test_where_and_stock_news_only_mention_the_stock():
    assert EV.where("KR:TEST01") == ("한국",) and EV.where("US:FAKEA") == ("미국",) and EV.where("W:EWJ") == ("미국", "한국")
    assert EV.where("fx") == EV.WHERE["fx"]
    det = {"US:FAKEA": {"group": "US:FAKEA", "events": [_ev("2026-11-20")]}}
    todo = EV.pending(det, [], DAY, {"US:FAKEA": "Fakeco"})
    news = [{"title": "Fakeco shares slump on guidance", "url": "https://example.com/a", "publisher": "가짜통신", "source": "finnhub",
             "published_at": "2026-11-20T14:00:00+00:00"},
            {"title": "Market wrap: stocks mixed", "url": "https://example.com/b", "publisher": "가짜통신", "source": "finnhub",
             "published_at": "2026-11-20T15:00:00+00:00"}]
    inp = EV.build_input(DAY, todo, {}, news)
    titles = [t for c in inp["events"][0]["news"] for t in c["titles"]]
    assert titles == ["Fakeco shares slump on guidance"]


def test_check_events_log_notes_never_name_a_favorited_stock():
    # 공개 로그(수집·브리프)에 누가 무엇을 즐겨찾기했는지 드러나지 않게
    det = {"US:FAKEA": {"group": "US:FAKEA", "events": [_ev("2026-11-20")]}}
    inp = EV.build_input(DAY, EV.pending(det, [], DAY, {"US:FAKEA": "Fakeco"}), {}, [])
    out = {"events": [{"date": inp["events"][0]["date"], "group": "US:FAKEA", "status": "found", "title": "가짜", "what": "가짜",
                       "why": "가짜", "sources": [{"outlet": "x", "date": "2020-01-01", "title": "t", "url": "https://example.com/z"}]}]}
    rows, notes = EV.check_events(out, inp)
    assert rows[0]["grp"] == "US:FAKEA" and rows[0]["status"] == "none"
    assert notes and all("FAKEA" not in n and "즐겨찾기 종목" in n for n in notes)


def test_prepare_events_reads_favorited_stock_rows_with_names(tmp_path):
    from quant.brief.run import prepare_events

    class Cur(_Cur):
        def execute(self, q, args=None):
            super().execute(q, args)
            if "from item_detail" in q:
                assert "data ? 'events'" in q
                self._rows = [("US:FAKEA", [_ev("2026-11-20")], "US:FAKEA")]

    class Conn(_Conn):
        def cursor(self):
            return Cur(self)

    conn = Conn({"universe": [{"market": "US", "code": "FAKEA", "name": "가짜종목A"}]})
    assert prepare_events(conn, tmp_path, DAY) == 1
    e, = json.loads((tmp_path / "in-events.json").read_text())["events"]
    assert e["group"] == "US:FAKEA" and e["groupName"] == "가짜종목A" and e["indicators"][0]["name"] == "가짜종목A"


def _reason(text, ev_date="2026-12-18", line="환율 이유"):
    ev = {"type": "뉴스", "label": "가짜통신: 합성 기사", "url": "https://example.com/r"}
    return {"line": line, "text": text, "evidence": [{**ev, "date": ev_date} if ev_date else ev]}


def _hint_rows():
    d = date.fromisoformat
    return [
        # 12-18 줄: 원/달러는 아직 12-11 값(며칠 늦게 들어오는 지표) — 12-18 사건의 이유가 아니다
        (d("2026-12-18"), {"usdkrw": _reason("12월 11일 환율 이유", "2026-12-11"), "spx": _reason("미국 증시 이유", None)}, {"usdkrw": "2026-12-11", "spx": "2026-12-18"}),
        # 12-19 줄: 12-18 값의 이유가 처음 들어옴
        (d("2026-12-19"), {"usdkrw": _reason("먼저 쓴 12월 18일 환율 이유")}, {"usdkrw": "2026-12-18"}),
        # 12-22 줄: 같은 (12-18, usdkrw)가 다시 있음 → 뒤 줄의 것
        (d("2026-12-22"), {"usdkrw": _reason("뒤에 쓴 12월 18일 환율 이유")}, {"usdkrw": "2026-12-18"}),
    ]


def test_hints_use_the_row_where_the_reason_date_matches():
    got = EV.quote_hints(_hint_rows(), {"2026-12-18", "2026-12-11"})
    assert got["2026-12-18"]["usdkrw"]["text"] == "뒤에 쓴 12월 18일 환율 이유"          # 같은 (날짜, 지표)는 뒤 줄
    assert got["2026-12-11"]["usdkrw"]["text"] == "12월 11일 환율 이유"                  # 12-18 줄의 12-11 값 이유는 12-11 사건에만
    assert got["2026-12-18"]["spx"]["text"] == "미국 증시 이유"                          # 근거에 date가 없는 줄의 spx는 그 줄 날짜
    only18 = EV.quote_hints(_hint_rows(), {"2026-12-18"})
    assert list(only18) == ["2026-12-18"] and only18["2026-12-18"]["usdkrw"]["text"] == "뒤에 쓴 12월 18일 환율 이유" and "spx" in only18["2026-12-18"]
    assert EV.quote_hints(_hint_rows()[:1], {"2026-12-18"})["2026-12-18"].keys() == {"spx"}      # 12-11 값의 이유는 12-18 힌트로 주지 않는다
    assert EV.quote_hints(_hint_rows(), set()) == {}


def test_hints_old_rows_without_quote_dates_only_spx_and_ndx():
    d = date.fromisoformat
    why = {"spx": _reason("미국 증시 이유", None), "ndx": _reason("나스닥 이유", None), "usdkrw": _reason("환율 이유", None), "korea": _reason("한국 이유", None)}
    for dates in (None, {}, "글자", [1]):
        got = EV.quote_hints([(d("2026-12-18"), why, dates)], {"2026-12-18"})
        assert set(got["2026-12-18"]) == {"spx", "ndx"}
    mixed = EV.quote_hints([(d("2026-12-22"), {"usdkrw": _reason("환율 이유", None)}, {"usdkrw": "2026-12-18"})], {"2026-12-18", "2026-12-22"})
    assert mixed == {}                                                                    # quoteDates가 있어도 근거에 date가 없으면 믿지 않는다


def test_hints_dated_reason_missing_from_quote_dates_is_old_row():
    d = date.fromisoformat("2026-12-18")
    why = {"spx": _reason("미국 증시 이유"), "usdkrw": _reason("환율 이유")}            # 근거에 date가 있음
    for dates in (None, {"vix": "2026-12-18"}, {"spx": "깨짐", "usdkrw": 5}, {"spx": None}, "글자"):
        got = EV.quote_hints([(d, why, dates)], {"2026-12-18"})
        assert list(got["2026-12-18"]) == ["spx"], dates                                # spx는 그 줄 날짜로, 나머지는 버림
    ok = EV.quote_hints([(d, why, {"spx": "2026-12-18", "usdkrw": "2026-12-18"})], {"2026-12-18"})
    assert set(ok["2026-12-18"]) == {"spx", "usdkrw"}


def test_hints_drop_reasons_that_talk_about_later_days():
    d = date.fromisoformat
    late = _reason("22일 종가는 6.9원 올랐어요")                                          # 값 날짜 12-18 뒤의 22일을 말함
    ok = EV.quote_hints([(d("2026-12-22"), {"usdkrw": late}, {"usdkrw": "2026-12-18"})], {"2026-12-18"})
    assert ok == {}
    untrusted = EV.quote_hints([(d("2026-12-22"), {"usdkrw": _reason("22일 종가는 올랐어요", None)}, {"usdkrw": "2026-12-18"})], {"2026-12-18"})
    assert untrusted == {}
    fine = EV.quote_hints([(d("2026-12-22"), {"usdkrw": _reason("12월 18일 환율이 내렸어요", line="그날 환율 하락")}, {"usdkrw": "2026-12-18"})], {"2026-12-18"})
    assert fine["2026-12-18"]["usdkrw"]["line"] == "그날 환율 하락"
    in_line = _reason("그날 내렸어요", line="22일 환율 하락")                                # line에 있어도 버린다
    assert EV.quote_hints([(d("2026-12-22"), {"usdkrw": in_line}, {"usdkrw": "2026-12-18"})], {"2026-12-18"}) == {}


def test_hints_tolerate_bad_shapes():
    d = date.fromisoformat("2026-12-18")
    good = {"spx": _reason("미국 증시 이유", None)}
    rows = [(d, None, None), (d, "글자", "글자"), (d, [1], [1]), (d, {"spx": "글자", "ndx": None, "vix": 5}, {}), (d, {"spx": {"evidence": "글자"}}, {"spx": 5}),
            (None, good, {}), ("깨짐", good, {}), (), (d,), None, 5, ("2026-12-18", '{"spx": {"line": "문자열 JSON", "text": "이유", "evidence": []}}', "{")]
    for bad in (rows, None, "글자", 5):
        EV.quote_hints(bad, {"2026-12-18"})                                                # 예외 없음
    got = EV.quote_hints(rows, {"2026-12-18"})
    assert got == {"2026-12-18": {"spx": {"line": "문자열 JSON", "text": "이유", "evidence": []}}}      # 읽을 수 있는 줄만 쓴다(JSON 글자로 온 칸도 읽는다)


def test_prepare_events_reads_the_hint_rows_from_the_reason_date():
    from quant.brief.run import prepare_events

    class Cur(_Cur):
        def execute(self, q, args=None):
            super().execute(q, args)
            if "payload -> 'ai' -> 'quoteWhy'" in q:
                d = date.fromisoformat
                self._rows = [(d("2026-11-20"), {"spx": _reason("미국 증시 이유", None)}, None),
                              (d("2026-11-22"), {"vix": _reason("11월 21일 VIX 이유", "2026-11-21")}, {"vix": "2026-11-21"}),
                              (d("2026-11-21"), {"vix": _reason("11월 20일 VIX 이유", "2026-11-20")}, {"vix": "2026-11-20"})]

    class Conn(_Conn):
        def cursor(self):
            return Cur(self)

    import tempfile
    from pathlib import Path
    conn = Conn({})
    with tempfile.TemporaryDirectory() as tmp:
        assert prepare_events(conn, Path(tmp), DAY) == 2
        inp = json.loads((Path(tmp) / "in-events.json").read_text())
    (q, args), = [(q, a) for q, a in conn.calls if "payload -> 'ai' -> 'quoteWhy'" in q]
    assert args == ("2026-09-05", "2026-12-05") and "quoteDates" in q                        # 가장 이른 날부터 가장 늦은 날+14일까지
    us = next(e for e in inp["events"] if e["group"] == "us")
    assert sorted(us["hints"]) == ["2026-11-20:spx", "2026-11-20:vix", "2026-11-21:vix"]
    assert us["hints"]["2026-11-20:vix"]["text"] == "11월 20일 VIX 이유" and us["hints"]["2026-11-21:vix"]["text"] == "11월 21일 VIX 이유"       # 줄 날짜가 아니라 이유의 날짜로 모은다


def test_rate_events_keep_the_percentage_point_marker_through_brief_input():
    # 회귀(#533 리뷰): 미국 10년 금리는 change가 %p라 diff: True가 브리프 입력까지 살아 있어야 한다
    rate = {**_ev("2026-11-20", change=0.30), "diff": True}
    det = {"us10y": {"group": "usrate", "events": [rate]}, "dollar": {"group": "usrate", "events": [_ev("2026-11-20")]}}
    e, = EV.pending(det, [], DAY, {"us10y": "미국 10년 금리", "dollar": "달러 지수"})
    by = {i["id"]: i for i in e["indicators"]}
    assert by["us10y"]["diff"] is True and by["us10y"]["change"] == 0.30
    assert "diff" not in by["dollar"]
    inp = EV.build_input(DAY, [e], {}, [])
    assert {i["id"]: i.get("diff") for i in inp["events"][0]["indicators"]} == {"us10y": True, "dollar": None}


# ---------------------------------------------------------------- 설명이 그 사건의 것인가(공용 예시·묶기·같은 줄 지키기·바꾸기)
from datetime import timedelta  # noqa: E402
from itertools import permutations  # noqa: E402
from pathlib import Path  # noqa: E402

FIT_CASES = json.loads((Path(__file__).parent / "fixtures" / "event_fit_cases.json").read_text())["cases"]


def test_event_fit_cases_match_expected():
    # 화면 쪽(tests/event-marks.test.mjs '공용 예시')이 같은 파일을 읽어 같은 답을 내야 한다
    assert len(FIT_CASES) >= 10
    for c in FIT_CASES:
        got = EV._covered(c["rows"], c["cand"])
        assert (got["date"] if got else None) == c["expect"], c["name"]
        assert (got is not None) == any(EV.row_fits(r, c["cand"]) for r in c["rows"]), c["name"]


def _found(d, srcs, **kw):
    return {"date": d, "grp": "us", "status": "found", "tries": 1, "last_try": d, "win_from": None, "win_to": None,
            "sources": [{"date": s} for s in srcs], **kw}


def _none(d, wf, wt, tries=1, last_try=None, grp="us"):
    return {"date": d, "grp": grp, "status": "none", "tries": tries, "last_try": last_try or d, "win_from": wf, "win_to": wt, "sources": []}


def _one(id_, events, grp="us"):
    return {id_: {"group": grp, "events": events}}


def _ids(todo):
    return [sorted((i["id"], i["date"]) for i in e["indicators"]) for e in todo]


def test_saved_matching_found_row_is_never_asked_again():
    d1, d2 = date(2026, 12, 20), date(2026, 12, 20)
    for cand in ("2026-12-03", "2026-12-07", "2026-12-04"):
        det = _one("spx", [_ev(cand)])
        todo = EV.pending(det, [], d1)
        assert len(todo) == 1
        out = {"events": [{"date": todo[0]["date"], "group": "us", "status": "found", "title": "가짜", "what": "가짜", "why": "가짜",
                           "sources": [_src(d=cand)]}]}
        rows, _ = EV.check_events(out, EV.build_input(d1, todo, {}, []))
        assert [r["status"] for r in rows] == ["found"]
        assert EV.pending(det, [dict(r, last_try=d2.isoformat(), tries=1) for r in rows], d2) == []


def test_old_none_row_covering_far_candidate_does_not_pull_it_into_retry():
    # (예 1) 옛 none 줄 12-03(기간 11-30~12-10)이 후보 12-03·12-08을 덮는다. 7일 뒤 12-03 사건에는 12-08이 없다.
    det = {"spx": {"group": "us", "events": [_ev("2026-12-03"), _ev("2026-12-08")]}}
    row = _none("2026-12-03", "2026-11-30", "2026-12-10", last_try="2026-12-10")
    day = date(2026, 12, 17)
    assert EV.pending(det, [row], date(2026, 12, 16)) == []                       # 7일 전에는 묻지 않는다
    todo = EV.pending(det, [row], day)
    by_date = {e["date"]: e for e in todo}
    assert set(by_date) == {"2026-12-03", "2026-12-08"} and by_date["2026-12-03"]["retry"] and not by_date["2026-12-08"]["retry"]
    assert [i["date"] for i in by_date["2026-12-03"]["indicators"]] == ["2026-12-03"]
    seen = [i for e in todo for i in _ids([e])[0]]
    assert len(seen) == len(set(seen))                                              # 한 후보는 한 사건에만 들어간다
    inp = EV.build_input(day, [by_date["2026-12-03"]], {}, [])
    out = {"events": [{"date": "2026-12-03", "group": "us", "status": "found", "title": "가짜", "what": "가짜", "why": "가짜", "sources": [_src(d="2026-12-03")]}]}
    rows, _ = EV.check_events(out, inp)
    assert [(r["date"], r["status"]) for r in rows] == [("2026-12-03", "found")]    # 12-03 기사만으로 found


def test_candidate_with_its_own_closer_found_row_is_not_added_to_a_retry():
    # (예 2) none 줄 12-07(기간 12-04부터)이 12-04 후보도 덮지만 12-04 후보는 더 가까운 자기 found 줄이 있다
    det = {"spx": {"group": "us", "events": [_ev("2026-12-04"), _ev("2026-12-07")]}}
    rows = [_none("2026-12-07", "2026-12-04", "2026-12-12", last_try="2026-12-08"), _found("2026-12-04", ["2026-12-04"])]
    todo = EV.pending(det, rows, date(2026, 12, 16))
    assert len(todo) == 1 and todo[0]["retry"] and todo[0]["date"] == "2026-12-07"
    assert [i["date"] for i in todo[0]["indicators"]] == ["2026-12-07"]
    # 자기 줄이 없으면(12-07 줄이 가장 가까운 맞는 줄) 그 줄에 기대는 후보라 함께 들어간다 — 7일이 아직 안 된 날 12-07이 따로 묻는 경우는 아래 simulation
    only = EV.pending(det, [_none("2026-12-07", "2026-12-04", "2026-12-12", last_try="2026-12-08")], date(2026, 12, 14))
    assert only == []


def test_replace_event_carries_the_candidate_that_only_the_old_row_covers():
    # 옛 found 줄 12-07(기사 12-03)은 후보 12-07에 맞지 않고 4일 떨어진 후보 12-03에만 맞는다
    det = {"spx": {"group": "us", "events": [_ev("2026-12-07"), _ev("2026-12-03", ratio=2.6)]}}
    old = _found("2026-12-07", ["2026-12-03"])
    day = date(2026, 12, 20)
    todo = EV.pending(det, [old], day)
    assert len(todo) == 1 and todo[0]["date"] == "2026-12-07" and todo[0]["replace"] is True and not todo[0]["retry"]
    assert [i["date"] for i in todo[0]["indicators"]] == ["2026-12-03", "2026-12-07"]       # 지켜지도록 함께 묻는다
    assert todo[0]["window"]["from"] == "2026-11-30"
    inp = EV.build_input(day, todo, {}, [])
    out = {"events": [{"date": "2026-12-07", "group": "us", "status": "found", "title": "가짜", "what": "가짜", "why": "가짜", "sources": [_src(d="2026-12-07")]}]}
    rows, notes = EV.check_events(out, inp)
    assert rows[0]["status"] == "none" and rows[0]["replace"] is True and any("사건 날의 기사가 없어" in n for n in notes)   # 12-03 후보의 기사가 없어 못 찾음


def test_dependent_candidates_never_join_an_asked_event():
    # 같은 줄에 기대지만 이번에 따로 묻는(due) 후보는 끼어들지 않는다
    det = {"spx": {"group": "us", "events": [_ev("2026-12-03"), _ev("2026-12-08")]}}
    row = _none("2026-12-03", "2026-11-30", "2026-12-10", last_try="2026-12-10")
    todo = EV.pending(det, [row], date(2026, 12, 17))
    flat = [i for e in todo for i in _ids([e])[0]]
    assert sorted(flat) == [("spx", "2026-12-03"), ("spx", "2026-12-08")]


def test_check_events_early_only_sources_become_none_with_fixed_note():
    det = {"US:FAKEA": {"group": "US:FAKEA", "events": [_ev("2026-11-20")]}}
    inp = EV.build_input(DAY, EV.pending(det, [], DAY, {"US:FAKEA": "Fakeco"}), {}, [])
    out = {"events": [{"date": "2026-11-20", "group": "US:FAKEA", "status": "found", "title": "가짜", "what": "가짜", "why": "가짜",
                       "sources": [_src(d="2026-11-18"), _src(d="2026-11-19", url="https://example.com/b")]}]}
    rows, notes = EV.check_events(out, inp)
    assert [(r["status"], r["sources"]) for r in rows] == [("none", [])]
    assert notes == ["2026-11-20 즐겨찾기 종목: 사건 날의 기사가 없어 '못 찾음'으로 저장"]
    assert all("FAKEA" not in n and "가짜 기사 제목" not in n for n in notes)


def test_check_events_keeps_background_source_with_event_day_source():
    det = {"spx": {"group": "us", "events": [_ev("2026-11-20")]}}
    inp = EV.build_input(DAY, EV.pending(det, [], DAY), {}, [])
    out = {"events": [{"date": "2026-11-20", "group": "us", "status": "found", "title": "가짜", "what": "가짜", "why": "가짜",
                       "sources": [_src(d="2026-11-20"), _src(d="2026-11-18", url="https://example.com/b")]}]}
    rows, notes = EV.check_events(out, inp)
    assert rows[0]["status"] == "found" and [s["date"] for s in rows[0]["sources"]] == ["2026-11-20", "2026-11-18"] and notes == []


def test_check_events_requires_a_source_for_every_indicator():
    det = {"spx": {"group": "us", "events": [_ev("2026-11-20", ratio=3.0)]}, "vix": {"group": "us", "events": [_ev("2026-11-22", ratio=2.6)]}}
    inp = EV.build_input(DAY, EV.pending(det, [], DAY), {}, [])
    assert len(inp["events"]) == 1 and len(inp["events"][0]["indicators"]) == 2
    ev = lambda *ds: {"events": [{"date": "2026-11-20", "group": "us", "status": "found", "title": "가짜", "what": "가짜", "why": "가짜",   # noqa: E731
                                  "sources": [_src(d=d, url=f"https://example.com/{n}") for n, d in enumerate(ds)]}]}
    assert EV.check_events(ev("2026-11-20"), inp)[0][0]["status"] == "none"           # 11-20 기사는 11-20 후보에만 맞는다(11-22 후보의 구간 앞)
    assert EV.check_events(ev("2026-11-22"), inp)[0][0]["status"] == "found"          # 11-22 기사는 두 후보에 모두 맞는다(11-20 후보는 이틀 뒤까지)
    assert EV.check_events(ev("2026-11-20", "2026-11-23"), inp)[0][0]["status"] == "found"
    assert EV.check_events(ev("2026-11-17", "2026-11-18"), inp)[0][0]["status"] == "none"


def test_check_events_reads_only_first_three_sources():
    det = {"spx": {"group": "us", "events": [_ev("2026-11-20")]}}
    inp = EV.build_input(DAY, EV.pending(det, [], DAY), {}, [])
    ds = ["2026-11-17", "2026-11-18", "2026-11-19", "2026-11-20"]          # 사건 날 기사가 네 번째면 잘려 못 찾음
    out = {"events": [{"date": "2026-11-20", "group": "us", "status": "found", "title": "가짜", "what": "가짜", "why": "가짜",
                       "sources": [_src(d=d, url=f"https://example.com/{d}") for d in ds]}]}
    assert EV.check_events(out, inp)[0][0]["status"] == "none"
    out["events"][0]["sources"] = out["events"][0]["sources"][::-1]
    rows, _ = EV.check_events(out, inp)
    assert rows[0]["status"] == "found" and len(rows[0]["sources"]) == 3


def test_check_events_carries_replace_and_defaults_it_to_false():
    det = {"spx": {"group": "us", "events": [_ev("2026-12-07")]}}
    inp = EV.build_input(DAY, EV.pending(det, [_found("2026-12-07", ["2026-12-03"])], date(2026, 12, 20)), {}, [])
    assert inp["events"][0]["replace"] is True
    none = {"events": [{"date": "2026-12-07", "group": "us", "status": "none"}]}
    assert EV.check_events(none, inp)[0][0]["replace"] is True
    plain = EV.build_input(DAY, EV.pending(det, [], date(2026, 12, 20)), {}, [])
    assert EV.check_events(none, plain)[0][0]["replace"] is False


# --- 저장 규칙을 파이썬으로 흉내(quant/brief/run.py save_events의 SQL과 같은 규칙)
def _sim_save(rows, saved, day):
    for r in saved:
        cur = next((x for x in rows if x["date"] == r["date"] and x["grp"] == r["grp"]), None)
        if cur is None:
            rows.append({"date": r["date"], "grp": r["grp"], "status": r["status"], "sources": r["sources"], "win_from": r["win_from"],
                         "win_to": r["win_to"], "tries": 1, "last_try": day.isoformat()})
            continue
        rep = bool(r.get("replace"))
        if not (cur["status"] == "found" and r["status"] != "found" and not rep):
            cur["status"], cur["sources"] = r["status"], r["sources"]
        cur["win_from"] = r["win_from"] if rep or not cur["win_from"] else min(cur["win_from"], r["win_from"])
        cur["win_to"] = r["win_to"] if rep or not cur["win_to"] else max(cur["win_to"], r["win_to"])
        cur["tries"] = 1 if rep else cur["tries"] + 1
        cur["last_try"] = day.isoformat()


def _ai(e, mode, n):
    key = {"date": e["date"], "group": e["group"]}
    if mode == "none":
        return {**key, "status": "none"}
    inds = e["indicators"]
    if mode == "early":
        days = [e["window"]["from"]]                                           # 사건 날보다 앞선 기사뿐
    elif mode == "first":
        days = [inds[0].get("start") or inds[0]["date"]]                       # 이른 쪽 후보의 기사뿐
    elif mode == "mid":                                                        # 몇 주 급변은 구간 중간 기사만(하루 후보에는 안 맞음)
        days = [(date.fromisoformat(i["date"]) + timedelta(days=10)).isoformat() for i in inds if i.get("end")]
        days = [d for d in days if d <= e["window"]["to"]] or [e["window"]["to"]]
    else:
        days = [i.get("start") or i["date"] for i in inds][:3]                 # 후보마다 자기 날짜 기사
    return {**key, "status": "found", "title": "가짜", "what": "가짜", "why": "가짜",
            "sources": [{"outlet": "가짜통신", "date": d, "title": "가짜 기사 제목", "url": f"https://example.com/{n}-{k}"} for k, d in enumerate(days)]}


def _simulate(details_fn, rows, seq, first=date(2026, 12, 1), days=30, strict=True):
    asks: dict[tuple, int] = {}
    n = 0
    for k in range(days):
        day = first + timedelta(days=k)
        todo = EV.pending(details_fn(day), rows, day, cap=None)
        flat = [(i["id"], i["date"]) for e in todo for i in e["indicators"]]
        assert len(flat) == len(set(flat)), (day, "한 후보가 두 사건에")
        inp = EV.build_input(day, todo, {}, [])
        out = {"events": []}
        for e in inp["events"]:
            out["events"].append(_ai(e, seq[n % len(seq)], n))
            n += 1
        was_found = {(r["date"], r["grp"]) for r in rows if r["status"] == "found"}
        keep_exempt = {(e["date"], e["group"]) for e in todo if e.get("replace")}
        if strict:
            assert not keep_exempt, (day, "replace가 없어야 하는 시나리오")        # 찾은 줄은 아무 예외 없이 끝까지 found
        saved, _ = EV.check_events(out, inp)
        _sim_save(rows, saved, day)
        for key in was_found - keep_exempt:                                     # 한 번 저장된 found는 replace가 아니면 못 찾음으로 지워지지 않는다
            assert next(r for r in rows if (r["date"], r["grp"]) == key)["status"] == "found", (day, key)
        for f in flat:
            asks[f] = asks.get(f, 0) + 1
    last = first + timedelta(days=days - 1)
    for qid, det in details_fn(last).items():
        for c in det["events"]:
            if c["show"] and date.fromisoformat(c["date"]) < last:
                assert EV._covered(rows, {**c, "id": qid}) is not None, (qid, c["date"], "맞는 줄 없음")
    return asks


def _slide(d, end):
    e = _ev(d, kind="slide", change=-20.0, ratio=4.0)
    e["end"] = end
    return e


def _scenarios():
    five = _ev("2026-11-20", kind="5d", start="2026-11-16", ratio=2.6)
    return {
        "하루+5일 급변(같은 날짜)": (lambda day: {"spx": {"group": "us", "events": [_ev("2026-11-20")]}, "vix": {"group": "us", "events": [five]}}, []),
        "하루+몇 주 급변(첫날부터 함께)": (lambda day: {"spx": {"group": "us", "events": [_ev("2026-11-10")]},
                                                  "ndx": {"group": "us", "events": [_slide("2026-11-10", "2026-11-27")]}}, []),
        "slide가 나중에: 하루 후보 이미 none 2번": (
            lambda day: {"spx": {"group": "us", "events": [_ev("2026-11-10")]},
                         "ndx": {"group": "us", "events": [_slide("2026-11-10", "2026-11-27")] if day >= date(2026, 12, 4) else []}},
            [_none("2026-11-10", "2026-11-07", "2026-11-12", tries=2, last_try="2026-11-20")]),
        "slide가 나중에: 하루 후보 이미 found": (
            lambda day: {"spx": {"group": "us", "events": [_ev("2026-11-10")]},
                         "ndx": {"group": "us", "events": [_slide("2026-11-10", "2026-11-27")] if day >= date(2026, 12, 4) else []}},
            [_found("2026-11-10", ["2026-11-10"], win_from="2026-11-07", win_to="2026-11-12")]),
        "이틀 떨어진 두 후보": (lambda day: {"spx": {"group": "us", "events": [_ev("2026-11-20")]}, "vix": {"group": "us", "events": [_ev("2026-11-22", ratio=2.6)]}}, []),
        "5일 떨어진 후보를 함께 덮은 옛 none 줄": (
            lambda day: {"spx": {"group": "us", "events": [_ev("2026-11-20"), _ev("2026-11-25", ratio=2.6)]}},
            [_none("2026-11-20", "2026-11-17", "2026-11-30", last_try="2026-11-22")]),
        "맞지 않는 옛 found 줄": (
            lambda day: {"spx": {"group": "us", "events": [_ev("2026-11-24")]}, "vix": {"group": "us", "events": [_ev("2026-11-20", ratio=2.6)]}},
            [_found("2026-11-24", ["2026-11-20"], win_from="2026-11-17", win_to="2026-11-26")]),
    }


def test_thirty_day_simulation_never_asks_a_candidate_more_than_three_times():
    for name, (details_fn, seed) in _scenarios().items():
        strict = "맞지 않는 옛 found" not in name
        for seq in permutations(["early", "first", "mid", "all", "none"]):
            rows = [dict(r) for r in seed]
            asks = _simulate(details_fn, rows, seq, strict=strict)
            assert asks and max(asks.values()) <= 3, (name, seq, asks)
        for seq in (("all",), ("none",), ("early",), ("first",), ("mid",)):    # 같은 답만 계속 와도 3번을 넘지 않는다
            rows = [dict(r) for r in seed]
            assert max(_simulate(details_fn, rows, seq, strict=strict).values()) <= 3, (name, seq)
        rows = [dict(r) for r in seed]
        assert max(_simulate(details_fn, rows, ("all",), strict=strict).values()) <= 2, name      # 사건 날 기사를 주는 답만 오면 많아야 처음 한 번에 몇 주 급변 끝까지 다시 찾는 한 번


def test_replace_row_is_saved_over_a_stale_found_row():
    det = _one("spx", [_ev("2026-12-07")])
    day = date(2026, 12, 20)
    rows = [_found("2026-12-07", ["2026-12-03"], tries=2, win_from="2026-11-30", win_to="2026-12-10")]
    todo = EV.pending(det, rows, day)
    assert todo[0]["replace"] is True
    inp = EV.build_input(day, todo, {}, [])
    none = EV.check_events({"events": [{"date": "2026-12-07", "group": "us", "status": "none"}]}, inp)[0]
    assert none[0]["status"] == "none" and none[0]["replace"] is True
    from quant.brief.run import save_events
    conn = _Conn({})
    assert save_events(conn, none, day) == 1
    (q, saved), = conn.many
    assert saved[0]["replace"] is True and saved[0]["status"] == "none"
    assert "when %(replace)s::boolean then 1 else market_events.tries + 1 end" in q
    assert "when %(replace)s::boolean then excluded.win_from" in q and "when %(replace)s::boolean then excluded.win_to" in q
    _sim_save(rows, none, day)
    assert (rows[0]["status"], rows[0]["tries"], rows[0]["win_from"], rows[0]["win_to"]) == ("none", 1, inp["events"][0]["window"]["from"], inp["events"][0]["window"]["to"])
    rows2 = [_found("2026-12-07", ["2026-12-03"], tries=2, win_from="2026-11-30", win_to="2026-12-10")]
    found = EV.check_events({"events": [_ai(inp["events"][0], "all", 1)]}, inp)[0]
    assert found[0]["status"] == "found" and found[0]["replace"] is True
    _sim_save(rows2, found, day)
    assert rows2[0]["status"] == "found" and rows2[0]["sources"][0]["date"] == "2026-12-07" and rows2[0]["tries"] == 1
    # replace가 아닌 줄은 found를 none으로 덮지 않는다
    rows3 = [_found("2026-12-07", ["2026-12-07"], tries=1, win_from="2026-12-04", win_to="2026-12-09")]
    _sim_save(rows3, [dict(none[0], replace=False)], day)
    assert rows3[0]["status"] == "found" and rows3[0]["tries"] == 2


def test_replaced_none_row_is_asked_once_after_seven_days():
    det = _one("spx", [_ev("2026-12-07")])
    day = date(2026, 12, 20)
    rows = [_found("2026-12-07", ["2026-12-03"], win_from="2026-11-30", win_to="2026-12-10")]
    todo = EV.pending(det, rows, day)
    inp = EV.build_input(day, todo, {}, [])
    saved = EV.check_events({"events": [{"date": "2026-12-07", "group": "us", "status": "none"}]}, inp)[0]
    _sim_save(rows, saved, day)
    for k in range(1, 7):
        assert EV.pending(det, rows, day + timedelta(days=k)) == [], k           # 7일 전에는 다시 묻지 않는다
    again = EV.pending(det, rows, day + timedelta(days=7))
    assert len(again) == 1 and again[0]["retry"] and "replace" not in again[0]
    _sim_save(rows, EV.check_events({"events": [{"date": "2026-12-07", "group": "us", "status": "none"}]}, EV.build_input(day, again, {}, []))[0], day + timedelta(days=7))
    assert all(EV.pending(det, rows, day + timedelta(days=k)) == [] for k in range(8, 30))        # 한 번만 묻는다


def test_save_events_fills_missing_replace_with_false():
    from quant.brief.run import save_events
    conn = _Conn({})
    base = {"date": "2026-10-30", "grp": "copper", "qids": ["copper"], "status": "none", "title": None, "what": None, "why": None,
            "sources": [], "win_from": "2026-10-25", "win_to": "2026-11-27"}
    assert save_events(conn, [base, {**base, "date": "2026-10-31", "replace": True}, {**base, "date": "2026-11-01", "replace": None}], DAY) == 3
    (_q, saved), = conn.many
    assert [r["replace"] for r in saved] == [False, True, False]


def test_equal_distance_rows_are_picked_in_the_screen_order_whatever_the_input_order():
    # 화면(lib/events.ts)은 date desc로 읽는다. 거리가 같으면 목록에서 앞의 것 = 날짜가 늦은 줄. 읽는 순서가 달라도 같은 줄을 골라야 한다.
    det = _one("ndx", [_slide("2026-11-10", "2026-11-27")])
    a = _found("2026-11-08", ["2026-11-10"], win_from="2026-11-05", win_to="2026-11-29")
    b = _found("2026-11-12", ["2026-11-12"], win_from="2026-11-09", win_to="2026-11-14")
    asc, desc = EV.pending(det, [a, b], DAY), EV.pending(det, [b, a], DAY)
    assert asc == desc and len(asc) == 1 and asc[0]["retry"] and asc[0]["date"] == "2026-11-12"   # 11-12 줄은 끝까지 안 찾아봤다
    src = (Path(__file__).parents[1] / "quant" / "brief" / "run.py").read_text()
    assert "from market_events where date >= %s order by date desc" in src


def test_slide_after_found_day_row_keeps_the_found_row_and_carries_the_day_candidate():
    # slide가 하루 후보보다 늦게 나타나고 하루 설명은 이미 found: retry에는 replace가 없고 하루 후보가 함께 들어간다
    det = {"spx": {"group": "us", "events": [_ev("2026-11-10")]}, "ndx": {"group": "us", "events": [_slide("2026-11-10", "2026-11-27")]}}
    rows = [_found("2026-11-10", ["2026-11-10"], win_from="2026-11-07", win_to="2026-11-12")]
    day = date(2026, 12, 4)
    todo = EV.pending(det, rows, day)
    assert len(todo) == 1 and todo[0]["retry"] and "replace" not in todo[0]
    assert sorted(i["id"] for i in todo[0]["indicators"]) == ["ndx", "spx"]
    inp = EV.build_input(day, todo, {}, [])
    for mode in ("mid", "none"):                                                  # 중간 기사만 → 하루 후보에 기사가 없어 못 찾음, 그래도 옛 설명은 남는다
        saved, _ = EV.check_events({"events": [_ai(inp["events"][0], mode, 1)]}, inp)
        assert saved[0]["status"] == "none" and saved[0]["replace"] is False
        copy = [dict(r) for r in rows]
        _sim_save(copy, saved, day)
        assert copy[0]["status"] == "found" and copy[0]["sources"] == rows[0]["sources"] and copy[0]["win_to"] >= "2026-11-27"


def test_slide_after_none_day_row_carries_the_day_candidate_and_saves_no_found_that_next_day_erases():
    det = {"spx": {"group": "us", "events": [_ev("2026-11-10")]}, "ndx": {"group": "us", "events": [_slide("2026-11-10", "2026-11-27")]}}
    rows = [_none("2026-11-10", "2026-11-07", "2026-11-12", tries=2, last_try="2026-11-20")]
    day = date(2026, 12, 4)
    todo = EV.pending(det, rows, day)
    assert len(todo) == 1 and not todo[0]["retry"] and "replace" not in todo[0]   # 대표 날짜의 none 줄에는 replace를 붙이지 않는다
    assert sorted(i["id"] for i in todo[0]["indicators"]) == ["ndx", "spx"]       # 이 줄에 기대는 하루 후보가 함께 간다
    inp = EV.build_input(day, todo, {}, [])
    saved, _ = EV.check_events({"events": [_ai(inp["events"][0], "mid", 1)]}, inp)
    assert saved[0]["status"] == "none"                                           # 하루 후보 기사가 없어 found가 되지 않는다
    _sim_save(rows, saved, day)
    assert rows[0]["tries"] == 3 and rows[0]["win_from"] == "2026-11-07" and rows[0]["win_to"] == inp["events"][0]["window"]["to"] >= "2026-11-27"
    assert EV.pending(det, rows, date(2026, 12, 5)) == []


def test_window_of_a_replace_event_reaches_two_days_past_the_later_carried_candidate():
    det = {"spx": {"group": "us", "events": [_ev("2026-12-07"), _ev("2026-12-11", ratio=2.6)]}}
    todo = EV.pending(det, [_found("2026-12-07", ["2026-12-11"])], date(2026, 12, 20))
    assert len(todo) == 1 and todo[0]["replace"] is True
    assert [i["date"] for i in todo[0]["indicators"]] == ["2026-12-07", "2026-12-11"]
    assert todo[0]["window"] == {"from": "2026-12-04", "to": "2026-12-13"}
