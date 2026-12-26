"""추세선 돌파 확인(TK_RULE_10·11): 잠근 뒤 DB·R2·파일이 끊겨도 판정과 판별 값이 결과 글에 남는지, 관문과 같은 자료일 때만 잠그는지.
계산은 test_track_rerun.py의 _fast로 가짜, 저장소·연결은 bohelp.py의 가짜 — 인터넷·DB 없음."""
import builtins
import json
import os
from pathlib import Path
from types import SimpleNamespace

import psycopg
import pytest
from bohelp import BoConn, BoCur

from quant.kr import oneshot
from quant.kr import run as KR
from quant.lab.track import borun as BX
from quant.lab.track import run as TR
from quant.lab.track import spec as SP
from tests.test_track_rerun import ID, OOS, PLATES7, VOID1, _fast, go, packs, result, store_with_old  # noqa: F401 — _fast·packs는 이 파일에서도 쓰는 fixture

ROOT = Path(__file__).resolve().parents[1]
GATES = "lab/track/gates.json"
MISMATCH = "관문을 잰 자료와 다름 — TK_GATES 다시"
EARLY = "판정 전(판 7개만 잼)"
LEAKS = ("fake-host", "TEST01")                                                # 예외 원문에 든 가짜 글자
ORDER = ["장부 연결", "장부 쓰기"] * 7 + ["글 쓰기", "글 쓰기", "R2 저장", "옛 결과 읽기", "글 쓰기", "R2 저장"]
S_WRITE, FIRST, FILES, R2, OLD, LAST, LAST_R2 = 9, 14, 15, 16, 17, 18, 19      # ORDER의 자리: 판 S 장부 쓰기, 판 직후 글, 판정 직후 글·R2, 옛 결과, 맨 끝 글·R2
SAME = ("status", "verdict_hint", "criteria", "values", "errors", "plates")


class Down(Exception):
    """끊긴 바깥 호출. 원문에 새면 안 되는 글자가 들어 있다."""

    def __init__(self):
        super().__init__("fake-host.invalid TEST01")


# ---------------------------------------------------------------- 엿보기

class Watch:
    """잠금 뒤의 바깥 호출 기록. whats = _guard가 불린 차례, low = (자리, 낮은 호출 이름), outside = _guard 밖에서 불린 이름. broken = 그 안의 낮은 호출을 모두 실패시킬 자리."""

    def __init__(self, mp, broken=()):
        self.on, self.depth, self.whats, self.low, self.outside, self.broken = False, 0, [], [], [], set(broken)
        guard, lock = BX._guard, oneshot.acquire

        def watched(what, fn, log):
            self.whats.append(what)
            self.depth += 1
            try:
                return guard(what, fn, log)
            finally:
                self.depth -= 1

        def locked(*a, **k):
            got = lock(*a, **k)
            self.on = True
            return got
        mp.setattr(BX, "_guard", watched)
        mp.setattr(oneshot, "acquire", locked)
        for owner, name in ((TR, "_reopen"), (KR, "fresh_conn"), (Path, "write_text"), (Path, "mkdir"), (Path, "unlink"), (os, "replace"), (builtins, "open")):
            mp.setattr(owner, name, self.spy(getattr(owner, name), name))

    @property
    def site(self):
        return len(self.whats) - 1 if self.on and self.depth else None

    def spy(self, real, name):
        def call(*a, **k):
            self.touch(name)
            return real(*a, **k)
        return call

    def touch(self, name):
        if not self.on:
            return
        if not self.depth:
            self.outside.append(name)
            return
        self.low.append((self.site, name))
        if self.site in self.broken and name != "_reopen":                     # _reopen은 다시 하기를 하는 쪽이라 그 안의 fresh_conn이 실패한다
            raise Down()

    def names(self, site):
        return [n for s, n in self.low if s == site]


class Proxy:
    """저장소·연결의 대리. 어떤 메서드를 불러도 먼저 watch에 알린다."""

    def __init__(self, real, watch):
        self.__dict__.update(_real=real, _watch=watch)

    def __getattr__(self, name):
        got = getattr(self._real, name)
        return self._watch.spy(got, name) if callable(got) else got


class Ledger(BoConn):
    """장부. script = {판: [그 판을 커밋할 때마다의 일]} — '안 됨'은 커밋 없이 끊김, '응답 끊김'은 커밋된 뒤 끊김. dead면 다시 열기도 쓰기도 실패."""

    def __init__(self, dead_from=None, **script):
        super().__init__()
        self.script, self.dead_from, self.dead = {k: list(v) for k, v in script.items()}, dead_from, False

    def cursor(self):
        if self.dead:
            raise Down()
        return super().cursor()

    def commit(self):
        plate = self.rows[-1]["strategy"].removeprefix(f"{ID}_OOS2_") if len(self.rows) > len(self.kept) else None
        how = self.script[plate].pop(0) if self.script.get(plate) else ""
        if how == "안 됨":
            self.drop()
            raise Down()
        super().commit()
        if how == "응답 끊김":
            raise Down()

    def rollback(self):
        self.drop()

    def close(self):
        pass

    def new_lines(self):
        return [r["strategy"].removeprefix(f"{ID}_OOS2_") for r in self.lines()]


def play(packs, out, *, broken=(), conn=None, store=None, prep=None):
    """확인 한 번을 엿보며 돌린다. prep(m, w, conn, store) = 더 끼울 것."""
    conn, store, said = conn or Ledger(), store or store_with_old(), []
    with pytest.MonkeyPatch.context() as m:
        fresh, plate = KR.fresh_conn, BX.plate

        def reopen(old=None, connector=None):
            if conn.dead:
                raise Down()
            return fresh(old, connector)

        def measure(ctx, name):
            conn.dead = conn.dead or name == conn.dead_from
            return plate(ctx, name)
        m.setattr(KR, "fresh_conn", reopen)
        m.setattr(BX, "plate", measure)
        w = Watch(m, broken)
        c, s = Proxy(conn, w), Proxy(store, w)
        if prep:
            prep(m, w, c, s)
        try:
            rc = go(packs, out, conn=c, store=s, log=said.append)
        finally:
            w.on = False
    js, md = result(out)
    return SimpleNamespace(rc=rc, conn=conn, store=store, said=said, w=w, js=js, md=md)


@pytest.fixture
def clean(packs, tmp_path_factory):
    """실패를 넣지 않은 실행."""
    out = tmp_path_factory.mktemp("clean")
    got = play(packs, out)
    got.out = out
    return got


def judged(clean, got, rc):
    """판정이 실패 없는 실행과 같고 글에 남았다. 다시 부르면 멈추고 줄이 늘지 않는다. 예외 원문이 새지 않는다."""
    assert got.rc == rc and got.w.outside == []
    assert set(got.js["criteria"]) == {"c1", "c2", "c3", "c4"} and got.js["status"] == "보류" and f"상태: {got.js['status']}\n" in got.md
    assert {k: got.js[k] for k in SAME} == {k: clean.js[k] for k in SAME}
    text = "\n".join([got.md, json.dumps(got.js, ensure_ascii=False), json.dumps(got.store.puts, ensure_ascii=False), *got.said])
    assert not [x for x in LEAKS if x in text]


def again_stops(packs, out, got):
    n = len(got.conn.rows)
    got.conn.dead = False
    with pytest.raises(SystemExit):
        go(packs, out, conn=got.conn, store=got.store)
    assert len(got.conn.rows) == n


def snapshot(out, into):
    """보고만 계산을 시작하는 순간의 결과 글을 into에 담는 prep."""
    def prep(m, w, c, s):
        real = BX.report_only
        m.setattr(BX, "report_only", lambda *a, **k: into.append(result(out)) or real(*a, **k))
    return prep


# ---------------------------------------------------------------- 호출 목록

def test_outside_calls_after_the_lock(packs, clean):
    w = clean.w
    assert len(ORDER) == 20 and w.whats == ORDER and w.outside == [] and clean.rc == 0
    for i, what in enumerate(ORDER):                                           # 자리마다 엿보기가 실제로 닿았다
        want = {"장부 연결": {"_reopen", "fresh_conn"}, "장부 쓰기": {"cursor", "commit"}, "글 쓰기": {"mkdir", "write_text", "replace"}, "R2 저장": {"put_json"}, "옛 결과 읽기": {"get_json"}}[what]
        assert set(w.names(i)) == want, (i, what)
    assert sorted(p.name for p in clean.out.iterdir()) == [f"track-{ID}-oos.json", f"track-{ID}-oos.md"]
    assert clean.conn.new_lines() == list(PLATES7) and len(clean.conn.locks()) == 1 and "장부에 못 쓴 판" not in clean.md and "못 씀" not in clean.md
    assert clean.js["ledger_missing"] == [] and clean.js["ledger_lines"] == 7 and clean.js["ledger_retried"] is True and clean.js["save_errors"] == {}
    assert clean.store.puts[OOS] == clean.js
    assert "장부 7줄 · 못 쓴 판 0개" in clean.said[-1] and "저장 실패" not in clean.said[-1]
    judged(clean, clean, 0)
    again_stops(packs, clean.out, clean)


OUTSIDE = {"exists": lambda c, s, out: s.exists(OOS), "get": lambda c, s, out: s.get(OOS), "cursor": lambda c, s, out: c.cursor(), "commit": lambda c, s, out: c.commit(),
           "rollback": lambda c, s, out: c.rollback(), "close": lambda c, s, out: c.close(), "write_text": lambda c, s, out: (out / "x").write_text("x"),
           "mkdir": lambda c, s, out: (out / "y").mkdir(), "unlink": lambda c, s, out: (out / "z").unlink(missing_ok=True),
           "replace": lambda c, s, out: os.replace(out / f"track-{ID}-oos.md", out / "w"), "open": lambda c, s, out: open(os.devnull).close()}


@pytest.mark.parametrize("name", [*OUTSIDE, "_reopen"])
def test_watch_catches_a_call_outside_the_guard(packs, tmp_path, name):
    """엿보기가 살아 있다: _guard 밖에 바깥 호출 하나를 끼우면 outside에 남는다(그러면 위 시험이 실패한다)."""
    def prep(m, w, c, s):
        real = BX.status_of

        def sneaky(*a):
            OUTSIDE[name](c, s, tmp_path) if name in OUTSIDE else TR._reopen(None, print)
            return real(*a)
        m.setattr(BX, "status_of", sneaky)
    got = play(packs, tmp_path, prep=prep)
    assert got.w.outside == [name] and got.w.whats == ORDER


# ---------------------------------------------------------------- 자리마다 하나씩 끝까지 실패

@pytest.mark.parametrize("site", range(20), ids=[f"{i}-{x}" for i, x in enumerate(ORDER)])
def test_each_outside_failure_keeps_the_verdict(packs, clean, tmp_path, site):
    got = play(packs, tmp_path, broken=[site])
    judged(clean, got, 3 if site in (LAST, LAST_R2) else 0)
    tries = {"장부 연결": ("fresh_conn", 3), "장부 쓰기": ("cursor", 1), "글 쓰기": ("mkdir", 3), "R2 저장": ("put_json", 3), "옛 결과 읽기": ("get_json", 1)}[ORDER[site]]
    assert got.w.names(site).count(tries[0]) == tries[1]                       # 다시 하기까지 모두 실패했다
    assert sorted(got.conn.new_lines()) == sorted(PLATES7) and got.js["ledger_missing"] == []
    assert got.js["report_errors"] == ({"void_diff": "Down"} if site == OLD else {})
    again_stops(packs, tmp_path, got)


RETRY = ["장부 연결", "장부 확인", "장부 쓰기"]
AFTER_S = {(): (RETRY, 0), (18,): (RETRY[:1], 3), (19,): (RETRY[:2], 3), (20,): (RETRY + RETRY[:2], 3), (20, 21): (RETRY + RETRY[:1], 3), (20, 22): (RETRY + RETRY[:2], 3)}


@pytest.mark.parametrize("more", list(AFTER_S), ids=str)
def test_each_failure_in_the_retry_keeps_the_verdict(packs, clean, tmp_path, more):
    """판 S 장부 쓰기가 실패한 뒤 끝에서 다시 쓰는 자리(18 연결·19 확인·20 쓰기, 쓰기가 실패하면 21 연결·22 확인)."""
    tail, rc = AFTER_S[more]
    got = play(packs, tmp_path, broken=[S_WRITE, *more])
    assert got.w.whats == ORDER[:LAST] + tail + ORDER[LAST:]
    judged(clean, got, rc)
    lost = int(rc == 3)
    assert got.conn.new_lines() == [p for p in PLATES7 if p != "S"] + ["S"] * (1 - lost) and len(got.conn.locks()) == 1
    assert len(got.js["ledger_missing"]) == lost and got.js["ledger_lines"] == 7 - lost and got.js["ledger_retried"] is True and ("장부에 못 쓴 판 1개" in got.md) is bool(lost)
    assert "끝에서 다시 쓰기 전" not in got.md and got.store.puts[OOS] == got.js
    again_stops(packs, tmp_path, got)


# ---------------------------------------------------------------- 장부

def test_lost_line_is_written_at_the_end(packs, clean, tmp_path):
    got = play(packs, tmp_path, conn=Ledger(S=["안 됨"]))
    judged(clean, got, 0)
    assert got.conn.new_lines() == ["P", "PA", "PB", "H", "W_M", "W_Q", "S"] and got.conn.locks() == [f"{ID}_OOS2_LOCK"] and "장부에 못 쓴 판" not in got.md
    a, b = (next(r for r in x.conn.lines() if r["strategy"].endswith("_S")) for x in (clean, got))
    assert a == b and set(b["metrics"]) == {"mean", "n_windows", "error"}      # 늦게 써도 같은 줄


def test_committed_line_is_not_written_twice(packs, clean, tmp_path):
    got = play(packs, tmp_path, conn=Ledger(S=["응답 끊김"]))
    judged(clean, got, 0)
    assert got.conn.new_lines() == list(PLATES7) and got.w.whats[LAST:LAST + 3] == ["장부 연결", "장부 확인", "글 쓰기"] and got.js["ledger_missing"] == []


def test_database_dead_from_plate_s(packs, clean, tmp_path):
    got = play(packs, tmp_path, conn=Ledger(dead_from="S"))
    judged(clean, got, 3)
    assert got.conn.new_lines() == ["P", "PA", "PB", "H"] and got.js["ledger_lines"] == 4
    assert got.js["ledger_missing"] == [{"plate": p, "mean": got.js["plates"][p]["mean"], "n_windows": 2, "error": None, "why": "Down"} for p in ("S", "W_M", "W_Q")]
    line = next(x for x in got.md.splitlines() if "장부에 못 쓴 판" in x)
    assert "장부에 못 쓴 판 3개" in line and all(f"{p} 평균 +1.00%p(구간 2개)" in line for p in ("S", "W_M", "W_Q"))
    assert got.md.index("상태: ") < got.md.index("장부에 못 쓴 판") < got.md.index("- 대표 판")
    assert "장부 4줄 · 못 쓴 판 3개" in got.said[-1] and "1.00" not in "\n".join(got.said)
    again_stops(packs, tmp_path, got)


def test_unknown_ledger_is_not_written(packs, clean, tmp_path):
    got = play(packs, tmp_path, conn=Ledger(S=["안 됨"], W_M=["안 됨"]), broken=[LAST + 1])      # 끝의 '장부 확인'
    judged(clean, got, 3)
    assert got.w.whats[LAST:] == ["장부 연결", "장부 확인", "글 쓰기", "R2 저장"] and got.conn.new_lines() == ["P", "PA", "PB", "H", "W_Q"]
    assert [m["plate"] for m in got.js["ledger_missing"]] == ["S", "W_M"] and got.js["ledger_lines"] == 5


@pytest.mark.parametrize("how,rc", [("응답 끊김", 0), ("안 됨", 3)])
def test_last_line_is_checked_again(packs, clean, tmp_path, how, rc):
    """끝의 다시 쓰기가 마지막 줄에서 실패해도 장부를 한 번 더 확인한다: 커밋된 뒤 끊겼으면 쓴 것, 아니면 못 쓴 것."""
    got = play(packs, tmp_path, conn=Ledger(S=["안 됨", how]))
    judged(clean, got, rc)
    assert got.w.whats[LAST:] == [*RETRY, "장부 연결", "장부 확인", "글 쓰기", "R2 저장"]
    assert got.conn.new_lines().count("S") == (1 if rc == 0 else 0) and len(got.conn.lines()) == got.js["ledger_lines"] == (7 if rc == 0 else 6)
    assert len(got.js["ledger_missing"]) == (0 if rc == 0 else 1)
    again_stops(packs, tmp_path, got)


def test_retry_goes_on_or_stops(packs, clean, tmp_path):
    """못 쓴 줄 셋: 첫 줄의 다시 쓰기가 실패하면 다음 줄로 간다. 그 뒤의 확인까지 실패하면 남은 줄은 쓰지 않는다."""
    three = lambda: Ledger(S=["안 됨", "안 됨"], W_M=["안 됨"], W_Q=["안 됨"])  # noqa: E731
    got = play(packs, tmp_path / "on", conn=three())
    judged(clean, got, 3)
    assert got.conn.new_lines()[4:] == ["W_M", "W_Q"] and [m["plate"] for m in got.js["ledger_missing"]] == ["S"] and got.w.whats[LAST:-2] == [*RETRY, "장부 연결", "장부 확인", "장부 쓰기", "장부 쓰기"]
    got = play(packs, tmp_path / "stop", conn=three(), broken=[LAST + 4])
    judged(clean, got, 3)
    assert got.conn.new_lines()[4:] == [] and [m["plate"] for m in got.js["ledger_missing"]] == ["S", "W_M", "W_Q"] and got.w.whats[LAST:-2] == [*RETRY, "장부 연결", "장부 확인"]


@pytest.mark.parametrize("site", [LAST + 3, LAST + 4], ids=["두 번째 연결", "두 번째 확인"])
def test_line_once_seen_stays_written(packs, clean, tmp_path, site):
    """첫 확인에서 장부에 있던 줄(W_M)은 앞 줄(S)의 다시 쓰기가 실패하고 그 뒤의 연결·확인까지 실패해도 쓴 것이다. 아직 안 쓴 줄(W_Q)은 못 쓴 것으로 둔다."""
    got = play(packs, tmp_path / "a", conn=Ledger(S=["안 됨", "안 됨"], W_M=["응답 끊김"]), broken=[site])
    judged(clean, got, 3)
    assert got.w.whats[LAST:-2] == [*RETRY, *RETRY[:site - LAST - 2]] and got.conn.new_lines() == [p for p in PLATES7 if p != "S"]
    assert [m["plate"] for m in got.js["ledger_missing"]] == ["S"] and got.js["ledger_lines"] == 6 == len(got.conn.lines()) and "장부에 못 쓴 판 1개: S " in got.md
    got = play(packs, tmp_path / "b", conn=Ledger(S=["안 됨", "안 됨"], W_M=["응답 끊김"], W_Q=["안 됨"]), broken=[site])
    assert [m["plate"] for m in got.js["ledger_missing"]] == ["S", "W_Q"] and got.js["ledger_lines"] == 5 == len(got.conn.lines())


def test_first_save_says_the_retry_is_pending(packs, tmp_path):
    seen = []
    got = play(packs, tmp_path, conn=Ledger(S=["안 됨"]), prep=snapshot(tmp_path, seen))
    (js, md), = seen
    assert js["ledger_retried"] is False and [m["plate"] for m in js["ledger_missing"]] == ["S"] and js["ledger_lines"] == 6 and js["criteria"]
    assert "(끝에서 다시 쓰기 전 — 이 글이 마지막이면 장부에서 확인)" in next(x for x in md.splitlines() if "장부에 못 쓴 판 1개" in x)
    assert got.js["ledger_retried"] is True and got.js["ledger_missing"] == [] and "끝에서 다시 쓰기 전" not in got.md


def test_plate_error_line_is_kept_too(packs, tmp_path, monkeypatch):
    """계산 오류가 난 판의 줄(mean null)도 못 쓰면 끝에서 다시 쓰고, 끝내 못 쓰면 오류 종류와 함께 남긴다."""
    real = BX.plate
    monkeypatch.setattr(BX, "plate", lambda ctx, name: (_ for _ in ()).throw(ZeroDivisionError("TEST01")) if name == "H" else real(ctx, name))
    got = play(packs, tmp_path, conn=Ledger(H=["안 됨"]))
    assert got.rc == 3 and got.conn.new_lines()[-1] == "H" and got.conn.lines()[-1]["metrics"] == {"mean": None, "n_windows": 0, "error": "ZeroDivisionError"} and got.js["ledger_missing"] == []
    got = play(packs, tmp_path, conn=Ledger(H=["안 됨", "안 됨"]))
    assert got.js["ledger_missing"] == [{"plate": "H", "mean": None, "n_windows": 0, "error": "ZeroDivisionError", "why": "Down"}] and got.js["errors"] == {"plate_H": "ZeroDivisionError"}


# ---------------------------------------------------------------- 저장

def test_plates_are_saved_before_the_verdict(packs, tmp_path):
    seen = []

    def prep(m, w, c, s):
        real = BX.evaluate
        m.setattr(BX, "evaluate", lambda *a: seen.append((*result(tmp_path), s.did("put_json"))) or real(*a))
    play(packs, tmp_path, prep=prep)
    (js, md, puts), = seen
    assert js["status"] == EARLY and js["verdict_hint"] == "판정 불가" and js["pass"] is False and list(js["plates"]) == list(PLATES7) and js["data_version"] == "가짜자료|가짜자료"
    assert "criteria" not in js and "values" not in js and js["errors"] == {} and js["ledger_missing"] == [] and js["ledger_lines"] == 7 and js["ledger_retried"] is False and puts == []
    assert f"상태: {EARLY}\n" in md and all(f"- 판 {p}: 평균 +1.00%p" in md for p in PLATES7) and "기준 1" not in md


def test_early_r2_failure_does_not_matter(packs, clean, tmp_path):
    got = play(packs, tmp_path, broken=[R2])
    judged(clean, got, 0)
    js = got.store.puts[OOS]
    assert len(got.store.log) == 1 and js["report_only"] and js["void_diff"] and js["save_errors"] == {} and js == got.js


def test_r2_dead_to_the_end(packs, clean, tmp_path):
    got = play(packs, tmp_path, store=store_with_old(fail_put=[OOS]))
    judged(clean, got, 3)
    assert got.w.whats == [*ORDER, "글 쓰기"] and got.store.puts == {} and got.js["save_errors"] == {"r2": "SaveError"} and got.js["report_only"]
    assert "저장소(R2)에 못 씀(SaveError) — 이 글이 기록이다" in got.md and "저장 실패 종류 r2 SaveError" in got.said[-1]
    rows = {r["row"]: r for r in got.js["void_diff"]}                          # 저장소의 oos.json은 아직 옛 결과(0.02)다 — 새 칸은 이번 결과여야 한다
    assert rows["판 S 평균 차이"]["new"] == got.js["plates"]["S"]["mean"] == pytest.approx(0.01) and rows["판 S 평균 차이"]["old"] == 0.02
    assert ("get_json", OOS) not in got.store.calls and any("저장소(R2)에 oos.json 저장 실패, 출력 폴더의 글이 기록" in x and BX.NO_MORE in x for x in got.said)


def _half(ext):
    """맨 끝 글 쓰기에서 앞부분만 쓴 뒤 끊김(3번 모두)."""
    def prep(m, w, c, s):
        real = Path.write_text

        def write(self, text, *a, **k):
            if w.site == LAST and self.suffix == ext:
                real(self, text[:len(text) // 2], *a, **k)
                raise Down()
            return real(self, text, *a, **k)
        m.setattr(Path, "write_text", write)
    return prep


def _no_swap(ext):
    def prep(m, w, c, s):
        real = os.replace

        def swap(a, b):
            if w.site == LAST and str(b).endswith(ext):
                raise Down()
            return real(a, b)
        m.setattr(os, "replace", swap)
    return prep


BROKEN = {"쓰기 전": lambda m, w, c, s: w.broken.add(LAST), "앞부분만 md": _half(".md"), "앞부분만 json": _half(".json"), "바꿔 넣기 json": _no_swap(".json"), "바꿔 넣기 md": _no_swap(".md")}


@pytest.mark.parametrize("case", list(BROKEN))
def test_broken_last_write_keeps_the_verdict_file(packs, clean, tmp_path, case):
    seen = []

    def prep(*a):
        snapshot(tmp_path, seen)(*a)
        BROKEN[case](*a)
    got = play(packs, tmp_path, prep=prep)
    judged(clean, got, 3)
    (js, md), = seen
    assert got.md == md and md.endswith("\n") and (got.js == js or case == "바꿔 넣기 md")      # json을 먼저 바꾸므로 md만 못 바꾸면 json은 새 글이다(둘 다 온전함)
    assert sorted(p.name for p in tmp_path.iterdir()) == [f"track-{ID}-oos.json", f"track-{ID}-oos.md"]
    assert got.w.names(LAST).count("mkdir") == 3 and got.store.puts[OOS]["save_errors"] == {"files": "Down"} and got.store.puts[OOS]["report_only"] and "저장 실패 종류 files Down" in got.said[-1]


class Stuck(Exception):
    """임시 파일 지우기 실패(쓰기 실패와 다른 종류)."""


@pytest.mark.parametrize("first", [_half(".json"), _no_swap(".json")], ids=["쓰기", "바꿔 넣기"])      # 둘 다 임시 파일 두 개가 모두 생긴 뒤에 끊긴다
def test_cleanup_failure_does_not_hide_the_write_error(packs, clean, tmp_path, first):
    """임시 json을 지우다 실패해도: 올라오는 것은 처음 예외(Down)이고, 임시 md는 지워진다."""
    tried = []

    def prep(m, w, c, s):
        first(m, w, c, s)
        real = Path.unlink

        def unlink(self, *a, **k):
            if w.site == LAST:
                tried.append(self.suffix)
                if self.suffix == ".json":
                    raise Stuck("fake-host.invalid TEST01")
            return real(self, *a, **k)
        m.setattr(Path, "unlink", unlink)
    got = play(packs, tmp_path, prep=prep)
    judged(clean, got, 3)
    assert tried == [".json", ".md"] * 3 and sorted(p.name for p in tmp_path.iterdir()) == [f".track-{ID}-oos.new.json", f"track-{ID}-oos.json", f"track-{ID}-oos.md"]
    assert got.store.puts[OOS]["save_errors"] == {"files": "Down"} and "저장 실패 종류 files Down" in got.said[-1] and not [x for x in got.said if "Stuck" in x]


def test_rewritten_file_drops_the_old_file_error(packs, clean, tmp_path):
    got = play(packs, tmp_path / "ok", broken=[LAST, LAST_R2])
    judged(clean, got, 3)
    assert got.w.whats == [*ORDER, "글 쓰기"] and got.js["save_errors"] == {"r2": "SaveError"} and got.js["report_only"] and "저장 실패 종류 r2 SaveError" in got.said[-1]
    got = play(packs, tmp_path / "bad", broken=[LAST, LAST_R2, LAST_R2 + 1])    # 다시 쓰기도 실패: 판정 직후의 글이 남고 마지막 log에 둘 다
    judged(clean, got, 3)
    assert got.js["report_only"] is None and "저장 실패 종류 r2 SaveError, files Down" in got.said[-1]


def test_old_result_is_not_read_when_nothing_was_saved(packs, clean, tmp_path):
    """(가)의 저장은 판정이 아니므로 치지 않는다. 둘 가운데 하나라도 성공했으면 읽는다."""
    got = play(packs, tmp_path, broken=[FILES, R2])
    judged(clean, got, 0)
    assert "옛 결과 읽기" not in got.w.whats and not {OOS, VOID1} & set(got.store.did("get_json")) and got.js["report_errors"] == {"void_diff": "NotSaved"} and got.js["void_diff"] is None
    assert "- 만들지 못함(NotSaved)" in got.md
    for one in (FILES, R2):
        got = play(packs, tmp_path, broken=[one])
        assert got.js["void_diff"] and got.store.did("get_json").count(VOID1) == 1


def test_database_and_r2_both_dead(packs, clean, tmp_path):
    got = play(packs, tmp_path, conn=Ledger(dead_from="P"), store=store_with_old(fail_put=[OOS]))
    judged(clean, got, 3)
    assert got.conn.new_lines() == [] and got.js["ledger_lines"] == 0 and len(got.js["ledger_missing"]) == 7 and got.js["save_errors"] == {"r2": "SaveError"}
    again_stops(packs, tmp_path, got)


def test_report_only_crash_keeps_the_verdict(packs, clean, tmp_path):
    def prep(m, w, c, s):
        m.setattr(BX, "report_only", lambda *a: (_ for _ in ()).throw(Down()))
    got = play(packs, tmp_path, conn=Ledger(S=["안 됨"]), prep=prep)
    judged(clean, got, 0)
    assert got.js["report_only"] is None and got.js["report_errors"] == {"report_only": "Down"} and "- 만들지 못함(Down)" in got.md and "아직 재지 않음" not in got.md
    assert sorted(got.conn.new_lines()) == sorted(PLATES7) and got.js["void_diff"] and got.store.puts[OOS] == got.js


def test_md_crash_still_writes_json(packs, clean, tmp_path):
    def prep(m, w, c, s):
        m.setattr(BX, "to_md", lambda js: (_ for _ in ()).throw(Down()))
    got = play(packs, tmp_path, conn=Ledger(S=["안 됨"]), prep=prep)
    judged(clean, got, 0)
    assert "글 만들기 실패(Down)" in got.md and got.js["report_only"] and got.js["void_diff"] and sorted(got.conn.new_lines()) == sorted(PLATES7) and got.store.puts[OOS] == got.js


def test_interrupt_is_not_swallowed(packs, tmp_path):
    """사람이나 작업 제한이 끊은 것은 삼키지 않는다. 그래도 그때까지의 글은 남는다."""
    def prep(m, w, c, s):
        m.setattr(type(s._real), "put_json", lambda *a: (_ for _ in ()).throw(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        play(packs, tmp_path, prep=prep)
    assert result(tmp_path)[0]["status"] == "보류"
    with pytest.raises(SystemExit):
        BX._guard("글 쓰기", lambda: (_ for _ in ()).throw(SystemExit(1)), print)


# ---------------------------------------------------------------- 관문을 잰 자료와 같은지

DV = "가짜자료|가짜자료"


@pytest.mark.parametrize("dv", ["가짜자료|다른자료", DV + " ", " ", "", None, 7, "키 없음", "cut 없음", "읽기 예외"], ids=str)
def test_data_version_must_match_the_gate(packs, tmp_path, monkeypatch, dv):
    store, conn, said = store_with_old(), BoConn(), []
    cut = store.gates["tests"][ID]["cut"]
    assert cut["dv"] == DV
    if dv == "키 없음":
        del cut["dv"]
    elif dv == "cut 없음":
        del store.gates["tests"][ID]["cut"]
    elif dv == "읽기 예외":
        real = BX._checked
        monkeypatch.setattr(BX, "_checked", lambda *a: (real(*a), store.boom.add(GATES))[0])      # 관문을 확인한 뒤의 읽기만 실패
    else:
        cut["dv"] = dv
    assert go(packs, tmp_path, conn=conn, store=store, log=said.append) == 0
    js, md = result(tmp_path)
    assert js["why"] == MISMATCH and js["status"] == "관문 미통과" and js["pass"] is False and MISMATCH in md and sum(MISMATCH in x for x in said) == 1
    assert conn.added == [] and conn.said == [] and store.did("copy") == store.did("put_json") == store.did("exists") == [] and not [r for r in conn.rows if "void" in r["metrics"]]
    assert not [x for x in LEAKS if x in md + "".join(said)]


def test_same_data_version_locks(packs, tmp_path):
    conn = BoConn()
    assert go(packs, tmp_path, conn=conn, store=store_with_old()) == 0 and len(conn.locks()) == 1 and len(conn.lines()) == 7


# ---------------------------------------------------------------- DB 제한 시간

class Real(Ledger):
    """진짜 연결 모양(pgconn 있음): set local은 커밋·되돌리기·닫기로 풀린다. bare = 제한이 풀린 채 보낸 문장."""
    pgconn = object()

    def __init__(self, **script):
        super().__init__(**script)
        self.limit, self.bare, self.sets = False, [], 0

    def cursor(self):
        db = self

        class Cur(BoCur):
            def execute(self, sql, params=None):
                if sql.startswith("set local statement_timeout"):
                    db.limit, db.sets = True, db.sets + 1
                    return
                if not db.limit:
                    db.bare.append(sql[:40])
                super().execute(sql, params)
        return Cur(self)

    def commit(self):
        self.limit = False
        super().commit()

    def close(self):
        self.limit = False


def test_limit_is_set_again_after_commit(packs, tmp_path, monkeypatch):
    """무효 표시를 커밋한 뒤의 누적 시도 읽기, 한 연결에서 이어 쓰는 장부 줄까지 모든 문장이 제한 안에서 돈다."""
    conn, opened, seen = Real(S=["안 됨"], W_M=["안 됨"]), [], []
    monkeypatch.setenv("DATABASE_URL", "postgres://fake-host.invalid/fakedb")
    monkeypatch.setattr(psycopg, "connect", lambda url, **k: opened.append(k) or conn)
    real = TR._reopen
    monkeypatch.setattr(TR, "_reopen", lambda c, log, connector=None: seen.append(connector) or real(c, log, connector))
    assert go(packs, tmp_path, conn=conn, store=store_with_old()) == 0
    assert conn.bare == [] and sorted(conn.new_lines()) == sorted(PLATES7)
    from quant import dbconn
    assert len(seen) == len(opened) == 3 + 7 + 1 and all(x is dbconn.limited for x in seen) and all(k["connect_timeout"] == 20 for k in opened)
    assert conn.sets == len(opened) + 1 + 9                                    # 열 때마다 + 누적 시도 앞 + 장부 쓰기 9번(판 7 + 다시 쓰기 2) 직전


def test_fake_connection_gets_no_limit_statement(packs, tmp_path, monkeypatch):
    sent, real = [], BoCur.execute
    monkeypatch.setattr(BoCur, "execute", lambda self, sql, params=None: sent.append(sql) or real(self, sql, params))
    assert go(packs, tmp_path, conn=BoConn(), store=store_with_old()) == 0
    assert len(sent) > 20 and not [s for s in sent if "statement_timeout" in s]


# ---------------------------------------------------------------- 문서

def test_docs_tell_what_the_new_states_mean():
    runs, lab = ((ROOT / "docs" / n).read_text(encoding="utf-8") for n in ("LAB_RUN.md", "LAB.md"))
    part = runs[runs.index("- **추세선 돌파 TK_RULE_10·11(설계 #808"):runs.index("- 예측 저장: ML·DL")]
    for s in ("장부에 못 쓴 판", EARLY, "관문을 잰 자료와 다름", "④", "다시 재지 않는다", "30일", "판 직후", "판정 직후", "맨 끝"):
        assert s in part, s
    part = lab[lab.index("### 규칙 8 보강: 추세선 돌파 TK_RULE_10·11 등록·확인"):]
    line = lambda head: next(x for x in part.splitlines() if x.startswith(f"- **{head}"))  # noqa: E731
    assert "자료 버전" in line("다시 재기 순서") and "잠근 뒤" in line("다시 재기 순서")
    assert "cut.dv" in line("잠그기 전 점검") and "SPY 일 수익" in line("잠그기 전 점검") and "60초" in line("잠그기 전 점검")
    assert "장부에 못 쓴 판" in line("시간 마감 160분") and "by_window" in line("보고만")
    assert SP.REGISTRY[ID].gated is True
