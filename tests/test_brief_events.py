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
    found = [{"date": date(2026, 11, 20), "grp": "us", "status": "found", "tries": 1, "last_try": date(2026, 11, 22)}]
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


def test_pending_never_groups_a_candidate_more_than_7_days_from_the_saved_date():
    # 11-01(배수 큰 날)·11-08·11-15가 사슬로 이어져도, 대표 날짜에서 7일 넘는 후보는 다른 사건이어야 한다.
    # (화면은 저장 날짜 ±7일로 설명을 붙이므로, 넘으면 설명이 안 붙고 매일 다시 묻게 된다)
    det = {"spx": {"group": "us", "events": [_ev("2026-11-01", ratio=4.0), _ev("2026-11-08", ratio=3.0), _ev("2026-11-15", ratio=2.6)]}}
    todo = EV.pending(det, [], DAY)
    for e in todo:
        key = date.fromisoformat(e["date"])
        assert all(abs((date.fromisoformat(i["date"]) - key).days) <= EV.NEAR for i in e["indicators"])
    assert sorted(i["date"] for e in todo for i in e["indicators"]) == ["2026-11-01", "2026-11-08", "2026-11-15"]
    assert [e["date"] for e in todo] == ["2026-11-15", "2026-11-01"]


def test_pending_retry_group_keeps_retry_date_and_only_near_candidates():
    det = {"spx": {"group": "us", "events": [_ev("2026-11-01", ratio=4.0), _ev("2026-11-08", ratio=3.0), _ev("2026-11-15", ratio=2.6)]}}
    old_none = [{"date": date(2026, 11, 8), "grp": "us", "status": "none", "tries": 1, "last_try": date(2026, 11, 20)}]
    todo = EV.pending(det, old_none, DAY)
    retry = [e for e in todo if e["retry"]]
    assert len(retry) == 1 and retry[0]["date"] == "2026-11-08"
    assert {i["date"] for i in retry[0]["indicators"]} == {"2026-11-01", "2026-11-08", "2026-11-15"}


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
           "win_to": date(2026, 11, 1)}
    todo = EV.pending(_slide_cand(), [old], DAY)
    assert len(todo) == 1 and todo[0]["retry"] and todo[0]["date"] == "2026-10-30"   # 같은 줄을 고쳐 쓴다
    assert todo[0]["window"] == {"from": "2026-10-25", "to": "2026-11-27"}
    done = dict(old, win_to=date(2026, 11, 27))                                     # 끝까지 찾아본 뒤에는 다시 묻지 않는다
    assert EV.pending(_slide_cand(), [done], DAY) == []
    day_row = dict(old, date=date(2026, 11, 20), grp="us", win_to=date(2026, 11, 22))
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
    assert "win_to = greatest(market_events.win_to, excluded.win_to)" in q and "win_from = least(" in q
    assert "where market_events.status" not in q                                   # 찾은 줄도 기간·tries는 고친다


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
