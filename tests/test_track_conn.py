"""트랙 실행기의 실행 안전(규칙 8 (21)): 긴 계산 뒤 끊긴 DB 연결 다시 열기 · 판마다 disc.json 저장(옛 판 보존) · 이어 돌리기.
합성 값·가짜 저장소·가짜 연결만 — 인터넷·DB 없음."""
import json
import re
import time

import pytest

import quant.kr.run as KR
from quant.lab.track import data as TD
from quant.lab.track import run as TR
from quant.lab.track import spec as SP
from tests import test_track_run as TRN
from tests import test_track_run2 as TRN2

HOST = "db.fake-host.example"               # 가짜 호스트 — 로그에 나오면 안 되는 글자
CELLS6 = TRN2.CELLS6
STRONG = None


def strong():
    global STRONG
    if STRONG is None:
        STRONG = TRN2.strong_frame()
    return STRONG


class Conn(TRN.FakeConn):
    """장부 줄 목록을 여러 연결이 함께 쓰는 가짜 연결. dead면 cursor()가 예외."""

    def __init__(self, world):
        self.world, self.rows, self.dead = world, world.rows, False

    def cursor(self):
        if self.dead:
            raise RuntimeError(f"SSL connection closed {HOST}")
        return super().cursor()


class Rows(list):
    def __init__(self, world):
        super().__init__()
        self.world = world

    def append(self, row):
        self.world.note("lock" if row["strategy"].endswith("_LOCK") else "row")
        super().append(row)
        if self.world.die_at_row == len(self):
            self.world.live.dead = True


class Store(TRN2.Store2):
    """fail(key, 몇 번째 시도)가 True면 저장하지 않고 예외, cut(…)이 True면 저장을 반영한 뒤 KeyboardInterrupt."""

    def __init__(self, world=None, **kw):
        super().__init__(**kw)
        self.world, self.tries = world, {}
        self.fail = self.cut = lambda key, n: False

    def put_json(self, key, obj):
        n = self.tries[key] = self.tries.get(key, 0) + 1
        if self.fail(key, n):
            raise RuntimeError(f"Could not connect to https://{HOST}/bucket")
        super().put_json(key, json.loads(json.dumps(obj)))              # 실제 저장소처럼 그때의 값만 남긴다
        if self.world is not None:
            self.world.note("put")
        if self.cut(key, n):
            raise KeyboardInterrupt


class World:
    """점수 함수가 불리면 지금 연결이 죽고(긴 계산 흉내), 가짜 fresh_conn만 산 연결을 준다."""

    def __init__(self, monkeypatch, frame=None):
        self.events, self.calls, self.scores, self.die_at_row = [], 0, 0, 0
        self.rows = Rows(self)
        self.fail = lambda n: False             # n번째 재접속이 실패하나
        self.stop = lambda: False               # 점수 계산 중 중단하나
        self.same = self.die_after_load = False
        self.live = self.first = Conn(self)
        monkeypatch.setattr(KR, "fresh_conn", self.fresh)
        self.frame = frame or strong()
        monkeypatch.setattr(TD, "load", self.load)

    def note(self, what):
        if not (what in ("score", "row") and self.events and self.events[-1] == what):
            self.events.append(what)

    def fresh(self, old=None):
        self.calls += 1
        if self.fail(self.calls):
            raise RuntimeError(f"connection to {HOST} failed")
        self.note("fresh")
        if self.same:
            return old
        old.dead = True                                                  # 진짜 fresh_conn처럼 예전 연결은 닫는다
        self.live = Conn(self)
        return self.live

    def load(self, conn, store, ff, etf):
        self.note("load")
        missing = ["가짜환율"] if conn is None or conn.dead else []        # data._rows는 예외를 None으로 바꿔 '없음'으로 적는다
        if self.die_after_load:
            conn.dead = True
        rets, fx, div = self.frame
        return rets, fx, div, {"missing": missing, "sha": {"FF": "abcdef0123"}, "last": "2025-06-30"}

    def score(self, inner=TRN.score_bowl):
        def sc(d, data, knobs, model):
            self.scores += 1
            self.note("score")
            if self.stop():
                raise KeyboardInterrupt
            self.live.dead = True
            return inner(d, data, knobs, model)
        return sc

    def names(self):
        return [r["strategy"] for r in self.rows if not r["strategy"].endswith("_LOCK")]

    def locks(self):
        return [r["strategy"] for r in self.rows if r["strategy"].endswith("_LOCK")]


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.delenv("TK_RERUN", raising=False)
    monkeypatch.setattr(SP, "REGISTRY", {})


def go(w, store, ids, tmp_path, stage="disc", sha="t"):
    """(종료 코드, 로그). 새 실행은 새 연결로 시작한다."""
    w.logs = []
    w.live = Conn(w)
    return TR.run(w.live, store, ids, stage, sha, tmp_path, w.logs.append)


def rule(w, *ids, **kw):
    for i in ids:
        SP.REGISTRY[i] = TRN.mk(i, score=w.score(), **kw)


def six(w, **kw):
    SP.REGISTRY["TK_ETC_1"] = TRN.mk("TK_ETC_1", "etc", train=("all", "y10", "y5"), score=w.score(), **kw)


def disc(store, sid="TK_RULE_1"):
    return store.puts[f"lab/track/{sid}/disc.json"]


def no_leak(logs):
    text = "\n".join(logs)
    assert HOST not in text and "%p" not in text and not re.search(r"\d\.\d", text), text          # 호스트·수익률 없음
    return text


def last_left(logs):
    """마지막 저장 성공 로그의 남은 '@' 목록. 저장 로그가 없으면 None."""
    for line in reversed(logs):
        if "저장 완료" in line:
            m = re.search(r"ids=(\S+)", line)
            return m.group(1).split(",") if m else []
    return None


# ---------------------------------------------------------------- 탐색: 끊긴 연결

def test_disc_survives_dead_connection(monkeypatch, tmp_path):
    w = World(monkeypatch)
    rule(w, "TK_RULE_1")
    store = Store(w)
    assert go(w, store, ["TK_RULE_1"], tmp_path) == 0
    assert len(w.names()) == len(set(w.names())) == 14 and disc(store)["complete"] is True
    assert w.events == ["fresh", "load"] + ["score", "fresh", "row", "put"] * 2       # 장부 쓰기와 저장 사이에 계산 없음
    text = no_leak(w.logs)
    assert last_left(w.logs) == [] and "남은 판 없음" in text
    # 가짜 fresh_conn이 받은 연결을 그대로 돌려주면(= 다시 열지 않으면) 죽는다 — 검사가 헛돌지 않음
    w2 = World(monkeypatch)
    w2.same = True
    rule(w2, "TK_RULE_1")
    store2 = Store(w2)
    with pytest.raises(RuntimeError):
        go(w2, store2, ["TK_RULE_1"], tmp_path)
    assert w2.names() == [] and store2.puts == {}


def test_two_ids_disc_no_false_data_wait(monkeypatch, tmp_path):
    w = World(monkeypatch)
    rule(w, "TK_RULE_1", "TK_RULE_2")
    store = Store()
    assert go(w, store, ["TK_RULE_1", "TK_RULE_2"], tmp_path) == 0
    assert TR.WAIT not in "\n".join(w.logs)
    for sid in ("TK_RULE_1", "TK_RULE_2"):
        assert sum(n.startswith(sid) for n in w.names()) == 14 and disc(store, sid)["complete"] is True
    assert len(w.names()) == 28


# ---------------------------------------------------------------- 확인

def oos_world(monkeypatch):
    w = World(monkeypatch, TRN.oos_frame())
    w.die_after_load = True                                              # 자료 읽기도 길 수 있다 → 잠그기 직전에 새 연결이 필요
    SP.REGISTRY["TK_RULE_1"] = TRN.oos_spec(score=w.score())
    return w, Store(disc=TRN.prom_json())


OOS = "lab/track/TK_RULE_1/oos.json"


def test_oos_order_fresh_lock_score_fresh_row(monkeypatch, tmp_path):
    w, store = oos_world(monkeypatch)
    assert go(w, store, ["TK_RULE_1"], tmp_path, "oos") == 0
    assert w.events == ["fresh", "load", "fresh", "lock"] + ["score", "fresh", "row"] * 2
    assert w.locks() == ["TK_RULE_1_OOS_LOCK"] and w.names() == ["TK_RULE_1_OOS_US_BOWL_M_rule", "TK_RULE_1_OOS_US_ETF_M_rule"]
    assert OOS in store.puts
    n = w.scores
    with pytest.raises(SystemExit):
        go(w, store, ["TK_RULE_1"], tmp_path, "oos")
    assert w.scores == n and len(w.rows) == 3


def test_oos_reopen_fails_before_lock(monkeypatch, tmp_path):
    w, store = oos_world(monkeypatch)
    w.fail = lambda n: n >= 2                                            # 자료 읽기 앞은 성공, 잠그기 앞은 계속 실패
    with pytest.raises(RuntimeError):
        go(w, store, ["TK_RULE_1"], tmp_path, "oos")
    assert w.calls == 1 + 3 and list(w.rows) == [] and w.scores == 0 and store.puts == {}
    no_leak(w.logs)


def test_oos_reopen_fails_after_lock(monkeypatch, tmp_path):
    w, store = oos_world(monkeypatch)
    w.fail = lambda n: bool(w.locks())
    with pytest.raises(RuntimeError):
        go(w, store, ["TK_RULE_1"], tmp_path, "oos")
    assert w.calls == 2 + 3 and w.scores > 0
    assert w.locks() == ["TK_RULE_1_OOS_LOCK"] and w.names() == [] and store.puts == {}
    no_leak(w.logs)
    w.fail = lambda n: False
    with pytest.raises(SystemExit):
        go(w, store, ["TK_RULE_1"], tmp_path, "oos")
    assert w.names() == []


def test_oos_json_put_failure_keeps_lock_and_warns(monkeypatch, tmp_path):
    w, store = oos_world(monkeypatch)
    store.fail = lambda key, n: key == OOS
    with pytest.raises(Exception) as e:
        go(w, store, ["TK_RULE_1"], tmp_path, "oos")
    assert HOST not in str(e.value) and e.value.__suppress_context__       # 트레이스백도 공개 로그에 찍힌다
    assert store.tries[OOS] == 3 and OOS not in store.puts and len(w.locks()) == 1 and len(w.names()) == 2
    text = no_leak(w.logs)
    assert "확인 결과 줄은 썼으나 oos.json 저장 실패, 잠금이 있어 TK_RERUN 없이는 다시 못 돌림" in text and "RuntimeError" in text


def test_oos_json_put_retry_succeeds(monkeypatch, tmp_path):
    w, store = oos_world(monkeypatch)
    store.fail = lambda key, n: n == 1
    assert go(w, store, ["TK_RULE_1"], tmp_path, "oos") == 0
    assert OOS in store.puts and store.tries[OOS] == 2 and len(w.names()) == 2 and "다시 못 돌림" not in "\n".join(w.logs)


# ---------------------------------------------------------------- 관문

def gate_world(monkeypatch, n):
    w = World(monkeypatch, TRN.disc_frame())
    for i in range(1, n + 1):
        SP.REGISTRY[f"TK_RULE_{i}"] = TRN.mk(f"TK_RULE_{i}", score=w.score(TRN2.clean_score), gated=True)
    return w, Store()


def test_gates_survive_dead_connection(monkeypatch, tmp_path):
    w, store = gate_world(monkeypatch, 2)
    assert go(w, store, ["TK_GATES"], tmp_path) == 0
    t = store.puts["lab/track/gates.json"]["tests"]
    assert [t[k]["pass"] for k in ("TK_RULE_1", "TK_RULE_2")] == [True, True] and list(w.rows) == []


def test_gates_reopen_failure_only_that_test(monkeypatch, tmp_path):
    w, store = gate_world(monkeypatch, 3)
    w.fail = lambda n: n in (2, 3, 4)                                    # 둘째 테스트의 세 번 시도만 모두 실패
    assert go(w, store, ["TK_GATES"], tmp_path) == 0
    t = store.puts["lab/track/gates.json"]["tests"]
    assert t["TK_RULE_1"]["pass"] is True and t["TK_RULE_3"]["pass"] is True
    assert t["TK_RULE_2"] == {"pass": False, "reasons": ["관문 오류(RuntimeError)"]} and list(w.rows) == []
    assert HOST not in "\n".join(w.logs)


# ---------------------------------------------------------------- 판마다 저장 · 이어 돌리기

def etc(cells):
    return [f"TK_ETC_1@{c}" for c in cells]


def etc_names(cells):
    return sorted(f"TK_ETC_1_{c}" for c in cells)


def interrupt_six(w, store, tmp_path, saved):
    """판 6개 탐색을 '@' 없이 돌려 saved판을 저장한 뒤 다음 판 계산 중에 끊는다."""
    w.stop = lambda: len(w.rows) >= 7 * saved
    with pytest.raises(KeyboardInterrupt):
        go(w, store, ["TK_ETC_1"], tmp_path)
    w.stop = lambda: False
    return w.logs


@pytest.mark.parametrize("backward", [False, True])
def test_interrupt_third_cell_then_resume(monkeypatch, tmp_path, backward):
    w, store = World(monkeypatch), Store()
    six(w)
    logs = interrupt_six(w, store, tmp_path, 2)
    js = disc(store, "TK_ETC_1")
    assert sorted(js["cells"]) == etc_names(CELLS6[:2]) and js["complete"] is False and js["promising"] is False and len(w.names()) == 14
    no_leak(logs)
    left = last_left(logs)
    assert left == etc(CELLS6[2:])
    for ids in ([[i] for i in reversed(left)] if backward else [left]):
        assert go(w, store, ids, tmp_path) == 0
    js = disc(store, "TK_ETC_1")
    assert js["complete"] is True and js["promising"] is True and sorted(js["cells"]) == etc_names(CELLS6)
    assert len(w.names()) == len(set(w.names())) == 42


@pytest.mark.parametrize("saved", [2, 4])
def test_resume_interrupted_again_before_first_cell(monkeypatch, tmp_path, saved):
    """이어 돌리다 첫 판 장부 기록 전에 다시 끊기면 새 저장 로그가 없다 → 이번에 입력한 '@' 목록을 그대로 쓴다."""
    w, store = World(monkeypatch), Store()
    six(w)
    left = last_left(interrupt_six(w, store, tmp_path, saved))
    assert left == etc(CELLS6[saved:])
    w.stop = lambda: True
    with pytest.raises(KeyboardInterrupt):
        go(w, store, left, tmp_path)
    assert last_left(w.logs) is None and len(w.names()) == 7 * saved and sorted(disc(store, "TK_ETC_1")["cells"]) == etc_names(CELLS6[:saved])
    w.stop = lambda: False
    assert go(w, store, left, tmp_path) == 0
    assert disc(store, "TK_ETC_1")["complete"] is True and len(w.names()) == 42
    for c in etc_names(CELLS6):
        assert sum(n == c or n.startswith((f"{c}_a_", f"{c}_b_", f"{c}_c_")) for n in w.names()) == 7


@pytest.mark.parametrize("rows, expect", [(7, ["TK_RULE_1@Q_rule", "TK_RULE_2@M_rule", "TK_RULE_2@Q_rule"]),
                                          (14, ["TK_RULE_2@M_rule", "TK_RULE_2@Q_rule"])])
def test_two_ids_resume_from_logged_list(monkeypatch, tmp_path, rows, expect):
    w, store = World(monkeypatch), Store()
    rule(w, "TK_RULE_1", "TK_RULE_2")
    w.stop = lambda: len(w.rows) >= rows
    with pytest.raises(KeyboardInterrupt):
        go(w, store, ["TK_RULE_1", "TK_RULE_2"], tmp_path)
    assert len(w.names()) == rows
    left = last_left(w.logs)
    assert left == expect                                                # 뒤 id의 판까지
    w.stop = lambda: False
    assert go(w, store, left, tmp_path) == 0
    assert len(w.names()) == len(set(w.names())) == 28
    assert disc(store, "TK_RULE_1")["complete"] is True and disc(store, "TK_RULE_2")["complete"] is True


def logged_ident(logs, sid):
    return next(json.loads(s.split("ident ", 1)[1]) for s in logs if s.startswith(f"{sid}: ident "))


def resume_ids(logs, asked, store):
    """docs/LAB_RUN.md의 이어 돌리기 절차: 마지막 목록(없으면 입력을 판으로 푼 목록)에서 disc.json에 같은 ident로 저장된 판을 뺀다."""
    ids = last_left(logs)
    if ids is None:
        ids = [i if "@" in i else f"{i}@{r}_{t or 'rule'}" for i in asked for r, t in ([(None, None)] if "@" in i else SP.variants(SP.REGISTRY[i]))]
    out = []
    for i in ids:
        sid, cell = i.split("@")
        c = (store.get_json(f"lab/track/{sid}/disc.json") or {}).get("cells", {}).get(f"{sid}_{cell}")
        if c is None or c["ident"] != logged_ident(logs, sid):
            out.append(i)
    return out


@pytest.mark.parametrize("nth, expect", [(1, ["TK_RULE_1@Q_rule"]), (2, [])])
def test_interrupt_after_put_applied_resume_by_disc_json(monkeypatch, tmp_path, nth, expect):
    """disc.json 저장이 반영된 직후 끊기면 저장 로그가 없다 — 로그만 믿지 않고 disc.json과 대조하면 줄이 또 쌓이지 않는다."""
    w, store = World(monkeypatch), Store()
    rule(w, "TK_RULE_1")
    store.cut = lambda key, n: n == nth
    with pytest.raises(KeyboardInterrupt):
        go(w, store, ["TK_RULE_1"], tmp_path)
    assert last_left(w.logs) == (None if nth == 1 else ["TK_RULE_1@Q_rule"]) and len(w.names()) == 7 * nth
    ids = resume_ids(w.logs, ["TK_RULE_1"], store)
    assert ids == expect
    if ids:
        assert go(w, store, ids, tmp_path) == 0
    assert len(w.names()) == len(set(w.names())) == 14 and disc(store)["complete"] is True


# ---------------------------------------------------------------- 옛 판 보존

def collect(w, store, ids, tmp_path, sha="t"):
    """옛 판을 모으고, 새로 잰 판과 구별되게 표시한다."""
    assert go(w, store, ids, tmp_path, sha=sha) == 0
    for c in disc(store, "TK_ETC_1")["cells"].values():
        c["옛 판"] = True
    return len(w.rows)


def fresh_cells(js):
    return sorted(k for k, v in js["cells"].items() if "옛 판" not in v)


def test_bare_rerun_interrupt_keeps_old_cells(monkeypatch, tmp_path):
    w, store = World(monkeypatch), Store()
    six(w)
    n = collect(w, store, ["TK_ETC_1"], tmp_path)
    w.stop = lambda: len(w.rows) >= n + 7
    with pytest.raises(KeyboardInterrupt):
        go(w, store, ["TK_ETC_1"], tmp_path)
    js = disc(store, "TK_ETC_1")
    assert sorted(js["cells"]) == etc_names(CELLS6) and js["complete"] is True
    assert fresh_cells(js) == etc_names(CELLS6[:1])
    assert last_left(w.logs) == etc(CELLS6[1:])                              # 명시적 재측정: 옛 판이 있어도 자동으로 빼지 않는다


def test_at_collected_then_bare_interrupt_keeps_cells(monkeypatch, tmp_path):
    w, store = World(monkeypatch), Store()
    six(w)
    n = collect(w, store, etc(CELLS6[1:5]), tmp_path)
    for more, have in ((0, CELLS6[1:5]), (7, CELLS6[:5])):
        w.stop = lambda: len(w.rows) >= n + more
        with pytest.raises(KeyboardInterrupt):
            go(w, store, ["TK_ETC_1"], tmp_path)
        assert sorted(disc(store, "TK_ETC_1")["cells"]) == etc_names(have)
    assert disc(store, "TK_ETC_1")["complete"] is False


def test_other_ident_cells_dropped_from_snapshot(monkeypatch, tmp_path):
    w, store = World(monkeypatch), Store()
    six(w)
    n = collect(w, store, ["TK_ETC_1"], tmp_path, sha="old")
    w.stop = lambda: len(w.rows) >= n + 7
    with pytest.raises(KeyboardInterrupt):
        go(w, store, ["TK_ETC_1"], tmp_path)
    js = disc(store, "TK_ETC_1")
    assert list(js["cells"]) == etc_names(CELLS6[:1]) and js["complete"] is False and js["promising"] is False


def test_bare_disc_read_failure_runs_nothing(monkeypatch, tmp_path):
    w, store = World(monkeypatch), Store()
    rule(w, "TK_RULE_1")

    def boom(key, default=None):
        raise RuntimeError(f"https://{HOST}/bucket")
    store.get_json = boom
    assert go(w, store, ["TK_RULE_1"], tmp_path) == 0
    assert list(w.rows) == [] and store.tries == {} and w.scores == 0
    assert "RuntimeError" in no_leak(w.logs)


@pytest.mark.parametrize("when", ["before", "mid"])
def test_waiting_cell_keeps_old_result(monkeypatch, tmp_path, when):
    w, store = World(monkeypatch), Store()
    six(w)
    n = collect(w, store, ["TK_ETC_1"], tmp_path)
    if when == "before":                                                  # 돌기 전에 재료가 없음을 안 경우
        monkeypatch.setattr(TR, "_etc_wait_cells", lambda *a, **k: [("M", "y5")])
    else:                                                                 # 셋째 판 계산 중에 재료가 모자란 경우
        once = []

        class IngredientWait(RuntimeError):
            pass

        def wait():
            if len(w.rows) == n + 14 and not once:
                once.append(1)
                raise IngredientWait
            return False
        w.stop = wait
    assert go(w, store, ["TK_ETC_1"], tmp_path) == 0
    js = disc(store, "TK_ETC_1")
    assert sorted(js["cells"]) == etc_names(CELLS6) and js["complete"] is True
    assert fresh_cells(js) == etc_names([c for c in CELLS6 if c != "M_y5"])
    assert len(w.rows) == n + 35 and not any(r.startswith("TK_ETC_1_M_y5") for r in w.names()[n:])
    assert last_left(w.logs) == ["TK_ETC_1@M_y5"]                              # 못 잰 판은 남은 목록에 있다


# ---------------------------------------------------------------- 저장·다시 열기 실패

def test_disc_put_failure_warns_and_raises(monkeypatch, tmp_path):
    w, store = World(monkeypatch), Store()
    rule(w, "TK_RULE_1")
    store.fail = lambda key, n: True
    with pytest.raises(Exception) as e:
        go(w, store, ["TK_RULE_1"], tmp_path)
    assert HOST not in str(e.value) and e.value.__suppress_context__
    assert store.tries == {"lab/track/TK_RULE_1/disc.json": 3} and store.puts == {} and len(w.names()) == 7
    text = no_leak(w.logs)
    assert "TK_RULE_1_M_rule: 장부는 썼으나 저장 실패, 다시 돌리면 줄이 또 쌓임" in text and "RuntimeError" in text and "저장 완료" not in text


def test_disc_put_retry_succeeds(monkeypatch, tmp_path):
    w, store = World(monkeypatch), Store()
    rule(w, "TK_RULE_1")
    store.fail = lambda key, n: n == 1
    assert go(w, store, ["TK_RULE_1"], tmp_path) == 0
    assert disc(store)["complete"] is True and "TK_RULE_1_M_rule" in disc(store)["cells"] and len(w.names()) == 14
    assert store.tries == {"lab/track/TK_RULE_1/disc.json": 3} and "장부는 썼으나" not in "\n".join(w.logs)


def test_report_only_interrupt_leaves_no_ledger_rows(monkeypatch, tmp_path):
    w, store = World(monkeypatch), Store()
    rule(w, "TK_RULE_1")

    def boom(*a, **k):
        raise KeyboardInterrupt
    monkeypatch.setattr(TR, "_report_only", boom)
    with pytest.raises(KeyboardInterrupt):
        go(w, store, ["TK_RULE_1"], tmp_path)
    assert w.scores > 0 and list(w.rows) == [] and store.puts == {}


def test_partial_ledger_rows_cell_not_saved(monkeypatch, tmp_path):
    w, store = World(monkeypatch), Store()
    rule(w, "TK_RULE_1")
    w.die_at_row = 10                                                      # 둘째 판의 3줄째 뒤 연결이 끊김
    with pytest.raises(RuntimeError):
        go(w, store, ["TK_RULE_1"], tmp_path)
    assert len(w.names()) == 10 and list(disc(store)["cells"]) == ["TK_RULE_1_M_rule"]
    assert last_left(w.logs) == ["TK_RULE_1@Q_rule"]


def test_reopen_retries_twice_then_succeeds(monkeypatch, tmp_path):
    w, store = World(monkeypatch), Store()
    rule(w, "TK_RULE_1")
    slept = []
    monkeypatch.setattr(time, "sleep", slept.append)
    w.fail = lambda n: n in (2, 3)                                         # 첫 판 장부 쓰기 직전에 두 번 실패
    assert go(w, store, ["TK_RULE_1"], tmp_path) == 0
    assert slept == [5, 15] and len(w.names()) == 14 and disc(store)["complete"] is True
    assert "RuntimeError" in no_leak(w.logs)


def test_reopen_fails_three_times_no_ledger(monkeypatch, tmp_path):
    w, store = World(monkeypatch), Store()
    rule(w, "TK_RULE_1")
    w.fail = lambda n: n >= 3                                              # 첫 판은 저장, 둘째 판 직전부터 계속 실패
    with pytest.raises(RuntimeError):
        go(w, store, ["TK_RULE_1"], tmp_path)
    assert w.calls == 2 + 3
    assert len(w.names()) == 7 and not any("_Q_" in n for n in w.names()) and list(disc(store)["cells"]) == ["TK_RULE_1_M_rule"]
    assert "RuntimeError" in no_leak(w.logs)


def test_conn_none_never_connects(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", f"postgres://fake@{HOST}/x")
    w, store = oos_world(monkeypatch)
    w.die_after_load = False
    monkeypatch.setattr(TD, "load", lambda *a: (*TRN.oos_frame(), {"missing": [], "sha": {}}))
    assert TR.run(None, store, ["TK_RULE_1"], "disc", "t", tmp_path, lambda s: None) == 1
    with pytest.raises(SystemExit):
        TR.run(None, store, ["TK_RULE_1"], "oos", "t", tmp_path, lambda s: None)
    assert w.calls == 0 and w.scores == 0 and store.puts == {}
