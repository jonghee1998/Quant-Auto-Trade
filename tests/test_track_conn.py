"""트랙 실행기의 연결 다시 열기·판마다 저장(규칙 8 (21)). 합성 값·가짜 저장소·가짜 연결만 — 인터넷·DB 없음.

가짜 연결은 점수 계산이 불릴 때마다 죽는다(긴 계산 동안 DB가 연결을 끊는 상황). 가짜 fresh_conn은 같은 장부 줄 목록을 이어받은 산 연결을 준다.
"""
import json
import re

import pytest

import quant.kr.run as KR
from quant.lab.track import run as TR
from quant.lab.track import scores_etc as ETC
from quant.lab.track import spec as SP
from quant.lab.track import windows3 as W3
from tests import test_track_run as TRN
from tests import test_track_run2 as TR2

HOST = "fake-db-host.invalid"
DIFF = 0.0123                                         # 가짜 구간표의 차이 — log에 나오면 안 되는 수익률
RULE, RULE2, ETC1 = "TK_RULE_1", "TK_RULE_2", "TK_ETC_1"
RULE_CELLS = [f"{i}@{c}" for i in (RULE, RULE2) for c in ("M_rule", "Q_rule")]      # 두 id의 모든 판(도는 순서)
CELLS6 = TR2.CELLS6


class FakeLost(Exception):
    """접속 실패·끊김 흉내(원문에 가짜 호스트가 들어 있다)."""


class Conn(TRN.FakeConn):
    def __init__(self, net):
        super().__init__()
        self.net, self.rows, self.dead = net, net.rows, False

    def cursor(self):
        if self.dead:
            raise FakeLost(f"끊긴 연결 {HOST}")
        return Cur(self)


class Cur(TRN.FakeCur):
    def execute(self, sql, params=None):
        if sql.lstrip().startswith("insert into experiments"):
            if len(self.db.rows) + 1 == self.db.net.boom_row:
                self.db.net.boom_row = None                       # 한 번만 실패(다시 쓰면 성공할 상황) — 그래도 다시 쓰지 않아야 한다
                raise FakeLost(f"쓰기 실패 {HOST}")
            self.db.net.event("lock" if params[0].endswith("_LOCK") else "row")
        super().execute(sql, params)


class Net:
    """가짜 DB. rows = 장부, live = 마지막으로 연 연결. fail = 실패할 fresh_conn 호출 번호(1부터), passthrough = 받은 연결을 그대로 돌려줌."""

    def __init__(self, monkeypatch):
        self.rows, self.events, self.calls, self.fail, self.passthrough, self.boom_row = [], [], 0, set(), False, None
        self.connectors = []                                      # 다시 열 때 받은 접속 함수(추세선 돌파 확인만 준다)
        self.live = self.first = Conn(self)
        monkeypatch.setattr(KR, "fresh_conn", self.fresh)

    def event(self, name):
        if not self.events or self.events[-1] != name:           # 이어진 같은 일은 한 번으로
            self.events.append(name)

    def fresh(self, old=None, connector=None):
        self.calls += 1
        self.connectors.append(connector)
        if self.calls in self.fail:
            raise FakeLost(f"접속 실패 {HOST}")
        self.event("fresh")
        if self.passthrough:
            return old
        old.dead = True                                           # 진짜 fresh_conn처럼 옛 연결은 닫힌다
        self.live = Conn(self)
        return self.live

    def results(self):
        return [r for r in self.rows if not r["strategy"].endswith("_LOCK")]

    def locks(self):
        return [r["strategy"] for r in self.rows if r["strategy"].endswith("_LOCK")]


class Store(TR2.Store2):
    """key_fail = {키 끝: 실패할 저장 횟수}. raise_key = 읽으면 예외인 키.
    cut = (n, 예외): n번째부터 disc.json 저장은 반영된 직후(돌려주기 전)에 예외를 낸다."""

    def __init__(self, raise_key=None, **kw):
        super().__init__(**kw)
        self.key_fail, self.raise_key, self.tries, self.cut = {}, raise_key, [], None

    def get_json(self, key, default=None):
        if key == self.raise_key:
            raise FakeLost(f"읽기 실패 {HOST}")
        return super().get_json(key, default)

    def put_json(self, key, obj):
        self.tries.append(key)
        for end, n in self.key_fail.items():
            if key.endswith(end) and n > 0:
                self.key_fail[end] = n - 1
                raise FakeLost(f"저장 실패 {HOST}")
        super().put_json(key, obj)
        if self.cut and sum(k.endswith("disc.json") for k in self.tries) >= self.cut[0]:
            raise self.cut[1]


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.delenv("TK_RERUN", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(SP, "REGISTRY", {})


@pytest.fixture
def net(monkeypatch):
    return Net(monkeypatch)


@pytest.fixture
def fast(monkeypatch):
    """구간 계산만 가짜로(점수 함수는 실행 하나에 한 번 부른다) — 판·장부·저장 순서를 빨리 본다."""
    def table(rets, fx, div, years, decide, *a, **k):
        decide(rets.index[-30], [])
        return [{"year": y, "strat": 0.1, "bench": 0.1 - DIFF, "diff": DIFF, "mdd": -0.1, "swaps": 1} for y in (1995, 1996, 1997)]
    monkeypatch.setattr(W3, "table", table)


def patch_load(monkeypatch, net, frame):
    """자료 읽기 가짜: 죽은 연결을 받으면 못 읽은 이름을 meta missing에 적는다(data.load처럼 예외는 내지 않음)."""
    def load(conn, store, ff, etf):
        net.event("load")
        return *frame, {"missing": ["가짜환율"] if conn is None or conn.dead else [], "sha": {"FF": "abcdef0123"}, "last": "2025-06-30"}
    monkeypatch.setattr(TR.TD, "load", load)


class Score:
    """점수 함수: 부를 때마다 산 연결을 죽인다. stop = 이 번째 호출에서 KeyboardInterrupt, wait = 이 번째 호출에서 재료 대기."""

    def __init__(self, net, inner=TRN.score_bowl):
        self.net, self.inner, self.n, self.stop, self.wait = net, inner, 0, None, None

    def spec_fn(self):
        def score(d, data, knobs, model):
            self.n += 1
            self.net.event("score")
            self.net.live.dead = True
            if self.n == self.stop:
                raise KeyboardInterrupt
            if self.n == self.wait:
                raise ETC.IngredientWait("가짜 재료 없음")
            return self.inner(d, data, knobs, model)
        return score

    def again(self, stop=None, wait=None):
        self.n, self.stop, self.wait = 0, stop, wait


def go(net, store, ids, out, stage="disc", sha="t", logs=None):
    return TR.run(net.live, store, ids, stage, sha, out, (logs if logs is not None else []).append)


def setup_etc(monkeypatch, net):
    """판 6개·판당 7줄 테스트."""
    sc = Score(net)
    TRN.register(monkeypatch, TRN.mk(ETC1, "etc", train=("all", "y10", "y5"), score=sc.spec_fn()))
    patch_load(monkeypatch, net, TRN.disc_frame())
    return sc


def disc(store, sid=ETC1):
    return store.puts[f"lab/track/{sid}/disc.json"]


def cells(store):
    return [k.removeprefix(ETC1 + "_") for k in disc(store)["cells"]]


def at(*names):
    return [f"{ETC1}@{c}" for c in names]


def saves(logs):
    """저장 성공 log의 남은 판 목록들(마지막이 가장 새것)."""
    return [re.findall(r"TK_\w+@\w+", s) for s in logs if "남은 판" in s]


def remaining(store, logs, asked):
    """docs/LAB_RUN.md의 대조 절차: 마지막 남은 목록(없으면 입력 목록)에서, disc.json에 이번 실행과 같은 ident로 이미 있는 판을 뺀다."""
    idents = {sid: json.loads(js) for sid, js in (re.match(r"(TK_\w+): 이번 실행 ident (.+)", s).groups() for s in logs if "이번 실행 ident" in s)}

    def stored(w):
        sid, c = w.split("@")
        cell = store.puts.get(f"lab/track/{sid}/disc.json", {}).get("cells", {}).get(f"{sid}_{c}")
        return cell is not None and sid in idents and cell["ident"] == idents[sid]
    return [w for w in (saves(logs) or [asked])[-1] if not stored(w)]


def setup_rules(monkeypatch, net):
    """룰 테스트 두 개(판 2개씩·판당 7줄)."""
    sc = Score(net)
    for sid in (RULE, RULE2):
        TRN.register(monkeypatch, TRN.mk(sid, score=sc.spec_fn()))
    patch_load(monkeypatch, net, TRN.disc_frame())
    return sc


def assert_unique_rows(net, n):
    names = [r["strategy"] for r in net.results()]
    assert len(names) == n and len(set(names)) == n


def assert_clean(logs):
    text = "\n".join(logs)
    assert HOST not in text and "0.0123" not in text and "1.23" not in text


def mark_old(store):
    for c in disc(store)["cells"].values():
        c["mark"] = "옛 결과"


def old_marks(store):
    return sorted(k.removeprefix(ETC1 + "_") for k, c in disc(store)["cells"].items() if c.get("mark"))


# ---------------------------------------------------------------- 연결 다시 열기: 탐색

def test_disc_reopens_conn_after_long_compute(monkeypatch, tmp_path, net):
    sc = Score(net)
    TRN.register(monkeypatch, TRN.mk(RULE, score=sc.spec_fn()))
    patch_load(monkeypatch, net, TRN.disc_frame())
    store = Store()
    assert go(net, store, [RULE], tmp_path) == 0
    assert len(net.results()) == 14 and disc(store, RULE)["complete"] is True and net.calls == 3   # 자료 읽기 전 1번 + 판마다 1번
    assert net.first.dead and sc.n > 14
    # 받은 연결을 그대로 돌려주면(= 다시 열지 않으면) 예외 — 이 검사가 헛돌지 않는다
    net.rows.clear()
    net.passthrough, net.live = True, Conn(net)
    store2 = Store()
    with pytest.raises(FakeLost):
        go(net, store2, [RULE], tmp_path)
    assert net.rows == [] and store2.puts == {}


def test_two_ids_in_one_run_do_not_fake_data_wait(monkeypatch, tmp_path, net, fast):
    sc = Score(net)
    for sid in (RULE, "TK_RULE_2"):
        TRN.register(monkeypatch, TRN.mk(sid, score=sc.spec_fn()))
    patch_load(monkeypatch, net, TRN.disc_frame())
    store, logs = Store(), []
    assert go(net, store, [RULE, "TK_RULE_2"], tmp_path, logs=logs) == 0
    assert len(net.results()) == 28 and not any(TR.WAIT in s for s in logs)
    for sid in (RULE, "TK_RULE_2"):
        assert disc(store, sid)["complete"] is True and sum(r["strategy"].startswith(sid) for r in net.results()) == 14


def test_reopen_retries_then_succeeds(monkeypatch, tmp_path, net, fast):
    slept = []
    monkeypatch.setattr(TR.time, "sleep", slept.append)           # 부를 때 읽는지도 함께 확인
    setup_etc(monkeypatch, net)
    net.fail, logs, store = {2, 3}, [], Store()                    # 첫 판 장부 직전: 두 번 실패, 세 번째 성공
    assert go(net, store, at("M_all"), tmp_path, logs=logs) == 0
    assert len(net.results()) == 7 and cells(store) == ["M_all"] and slept == [5, 15] and net.calls == 4
    assert sum("FakeLost" in s for s in logs) == 2
    assert_clean(logs)


@pytest.mark.parametrize("first", [1, 2, 3])
def test_reopen_fails_three_times_cell_nowhere(monkeypatch, tmp_path, net, fast, first):
    """first번째 다시 열기(1 = 자료 읽기 전, 2 = 첫 판, 3 = 둘째 판)가 끝내 실패."""
    setup_etc(monkeypatch, net)
    net.fail, logs, store = {first, first + 1, first + 2}, [], Store()
    with pytest.raises(FakeLost):
        go(net, store, [ETC1], tmp_path, logs=logs)
    done = max(0, first - 2)
    assert net.calls == first + 2 and len(net.results()) == 7 * done
    assert (cells(store) if store.puts else []) == CELLS6[:done]
    assert sum("FakeLost" in s for s in logs) == 3
    assert_clean(logs)


def test_conn_none_never_connects(monkeypatch, tmp_path, net, fast):
    monkeypatch.setenv("DATABASE_URL", f"postgres://{HOST}/fake")
    sc = Score(net)
    TRN.register(monkeypatch, TRN.oos_spec(score=sc.spec_fn()))
    TRN.patch_load(monkeypatch, TRN.oos_frame())
    store = Store(disc=TRN.prom_json())
    assert TR.run(None, store, [RULE], "disc", "t", tmp_path, lambda s: None) == 1
    with pytest.raises(SystemExit):
        TR.run(None, store, [RULE], "oos", "t", tmp_path, lambda s: None)
    assert net.calls == 0 and sc.n == 0 and store.puts == {}


# ---------------------------------------------------------------- 확인

def setup_oos(monkeypatch, net, **kw):
    sc = Score(net)
    TRN.register(monkeypatch, TRN.oos_spec(score=sc.spec_fn(), **kw))
    patch_load(monkeypatch, net, TRN.oos_frame())
    return sc, Store(disc=TRN.prom_json())


def test_oos_order_fresh_lock_score_fresh_row(monkeypatch, tmp_path, net):
    kr, kd = TRN.kr_frames()
    sc, store = setup_oos(monkeypatch, net, korea=True, kr_load=lambda c, s: (kr, kd, ["죽은 연결"] if c.dead else []))
    assert go(net, store, [RULE], tmp_path, "oos") == 0
    assert net.events == ["fresh", "load", "fresh", "lock"] + ["score", "fresh", "row"] * 3
    assert net.locks() == ["TK_RULE_1_OOS_LOCK"] and [r["period"] for r in net.results()] == ["oos_us", "oos_us", "oos_kr"]
    assert "lab/track/TK_RULE_1/oos.json" in store.puts and net.connectors == [None] * 5
    n = sc.n
    with pytest.raises(SystemExit):
        go(net, store, [RULE], tmp_path, "oos")
    assert sc.n == n and len(net.rows) == 4


def test_oos_reopen_fails_before_lock(monkeypatch, tmp_path, net, fast):
    sc, store = setup_oos(monkeypatch, net)
    net.fail, logs = {2, 3, 4}, []
    with pytest.raises(FakeLost):
        go(net, store, [RULE], tmp_path, "oos", logs=logs)
    assert net.rows == [] and sc.n == 0 and store.puts == {} and net.calls == 4
    assert_clean(logs)


def test_oos_reopen_fails_after_lock_keeps_lock(monkeypatch, tmp_path, net, fast):
    sc, store = setup_oos(monkeypatch, net)
    net.fail, logs = {3, 4, 5}, []
    with pytest.raises(FakeLost):
        go(net, store, [RULE], tmp_path, "oos", logs=logs)
    assert net.locks() == ["TK_RULE_1_OOS_LOCK"] and net.results() == [] and store.puts == {} and sc.n == 1
    assert any("FakeLost" in s for s in logs)
    assert_clean(logs)
    with pytest.raises(SystemExit):
        go(net, store, [RULE], tmp_path, "oos")
    assert sc.n == 1 and len(net.rows) == 1


def test_oos_json_save_failure_is_not_success(monkeypatch, tmp_path, net, fast):
    sc, store = setup_oos(monkeypatch, net)
    store.key_fail, logs = {"oos.json": 3}, []
    with pytest.raises(Exception) as e:
        go(net, store, [RULE], tmp_path, "oos", logs=logs)
    assert HOST not in str(e.value) and e.value.__cause__ is None and e.value.__context__ is None     # 트레이스백에도 원문 없음
    assert len(net.locks()) == 1 and len(net.results()) == 2 and store.puts == {} and len(store.tries) == 3
    assert any("확인 결과 줄은 썼으나 oos.json 저장 실패, 잠금이 있어 TK_RERUN 없이는 다시 못 돌림" in s for s in logs)
    assert_clean(logs)


def test_oos_json_save_retry_succeeds(monkeypatch, tmp_path, net, fast):
    sc, store = setup_oos(monkeypatch, net)
    store.key_fail, logs = {"oos.json": 1}, []
    assert go(net, store, [RULE], tmp_path, "oos", logs=logs) == 0
    assert "lab/track/TK_RULE_1/oos.json" in store.puts and len(store.tries) == 2 and len(net.results()) == 2
    assert not any("TK_RERUN" in s for s in logs)
    assert_clean(logs)


# ---------------------------------------------------------------- 관문

def test_gates_reopen_per_test_and_isolate_failure(monkeypatch, tmp_path, net):
    ids = [RULE, "TK_RULE_2", "TK_RULE_3"]
    for sid in ids:
        TRN.register(monkeypatch, TRN.mk(sid, score=Score(net, TR2.clean_score).spec_fn(), gated=True))
    patch_load(monkeypatch, net, TRN.disc_frame())

    def gates(logs, rc=0):
        store = Store()
        assert go(net, store, ["TK_GATES"], tmp_path, logs=logs) == rc and net.rows == []
        return store.puts["lab/track/gates.json"]["tests"]
    t = gates([])
    assert [t[i]["pass"] for i in ids] == [True] * 3 and net.calls == 3 and net.connectors == [None] * 3
    net.calls, net.fail, logs = 0, {2, 3, 4}, []                   # 둘째 테스트의 다시 열기만 끝까지 실패
    t = gates(logs, rc=3)
    assert (t["TK_RULE_2"]["pass"], t["TK_RULE_2"]["reasons"]) == (False, ["관문 오류(FakeLost)"])
    assert t[RULE]["pass"] is True and t["TK_RULE_3"]["pass"] is True
    assert_clean(logs)
    net.fail, net.passthrough, net.live = set(), True, Conn(net)     # 다시 열지 않으면 둘째부터 거짓 자료 대기
    t = gates([])
    assert t[RULE]["pass"] is True and TR.WAIT in t["TK_RULE_2"]["reasons"][0]


# ---------------------------------------------------------------- 판마다 저장·이어 돌리기

@pytest.mark.parametrize("order", ["한 번에", "앞에서부터", "거꾸로"])
def test_interrupted_disc_keeps_finished_cells_and_resumes(monkeypatch, tmp_path, net, fast, order):
    sc = setup_etc(monkeypatch, net)
    store, logs = Store(), []
    sc.again(stop=2 * 7 + 1)                                       # 3판째 첫 계산
    with pytest.raises(KeyboardInterrupt):
        go(net, store, [ETC1], tmp_path, logs=logs)
    js = disc(store)
    assert cells(store) == CELLS6[:2] and js["complete"] is False and js["promising"] is False
    assert len(js["promising_cells"]) == 2 and len(net.results()) == 14
    left = saves(logs)[-1]
    assert left == at(*CELLS6[2:]) and any(f"{ETC1}_M_y10" in s and "남은 판 4개" in s for s in logs)
    assert_clean(logs)
    sc.again()
    for ids in {"한 번에": [left], "앞에서부터": [[i] for i in left], "거꾸로": [[i] for i in reversed(left)]}[order]:
        assert go(net, store, ids, tmp_path) == 0
    assert disc(store)["complete"] is True and disc(store)["promising"] is True and sorted(cells(store)) == sorted(CELLS6)
    assert len(net.results()) == 42


@pytest.mark.parametrize("done", [2, 4])
def test_resume_interrupted_again_uses_same_list(monkeypatch, tmp_path, net, fast, done):
    """docs/LAB_RUN.md 안내 그대로: 마지막 저장 성공 log의 남은 목록 → 첫 판에서 또 끊기면(새 저장 log 없음) 같은 목록을 다시."""
    sc = setup_etc(monkeypatch, net)
    store, logs = Store(), []
    sc.again(stop=done * 7 + 1)
    with pytest.raises(KeyboardInterrupt):
        go(net, store, [ETC1], tmp_path, logs=logs)
    left = saves(logs)[-1]
    assert left == at(*CELLS6[done:]) and len(net.results()) == 7 * done
    logs2 = []
    sc.again(stop=3)                                                # 재개한 첫 판의 이웃 계산 중
    with pytest.raises(KeyboardInterrupt):
        go(net, store, left, tmp_path, logs=logs2)
    assert saves(logs2) == [] and len(net.results()) == 7 * done and cells(store) == CELLS6[:done]
    logs3 = []
    sc.again()
    assert go(net, store, left, tmp_path, logs=logs3) == 0
    assert disc(store)["complete"] is True and len(net.results()) == 42
    assert sorted({r["strategy"] for r in net.results()}) == sorted(r["strategy"] for r in net.results())   # 같은 줄이 두 번 없음
    assert saves(logs3)[-1] == [] and any("남은 판 없음" in s for s in logs3)


@pytest.mark.parametrize("again", [False, True], ids=["한 번 끊김", "재개도 끊김"])
@pytest.mark.parametrize("done", [1, 2, 3])
def test_two_ids_interrupted_resume_from_logged_list(monkeypatch, tmp_path, net, fast, done, again):
    """두 id 동시 탐색을 7·14·21줄 직후 중단 → log의 목록 그대로 재개하면 뒤 id까지 빠짐·중복 없이 28줄."""
    sc = setup_rules(monkeypatch, net)
    store, logs = Store(), []
    sc.again(stop=done * 7 + 1)
    with pytest.raises(KeyboardInterrupt):
        go(net, store, [RULE, RULE2], tmp_path, logs=logs)
    left = saves(logs)[-1]
    assert_unique_rows(net, 7 * done)
    assert left == RULE_CELLS[done:] and not any("남은 판 없음" in s for s in logs)
    if again:                                                        # 재개한 첫 판의 장부 앞에서 또 끊김 → 새 저장 log 없음 → 같은 목록
        sc.again(stop=2)
        logs2 = []
        with pytest.raises(KeyboardInterrupt):
            go(net, store, left, tmp_path, logs=logs2)
        assert saves(logs2) == []
    sc.again()
    logs3 = []
    assert go(net, store, left, tmp_path, logs=logs3) == 0
    assert_unique_rows(net, 28)
    assert disc(store, RULE)["complete"] is True and disc(store, RULE2)["complete"] is True
    assert ["남은 판 없음" in s for s in logs3 if "남은 판" in s] == [False] * (3 - done) + [True]      # 전체 요청이 모두 저장된 마지막 줄만
    assert_clean(logs + logs3)


@pytest.mark.parametrize("wait", ["한 판", "모든 판", "자료 없음"])
def test_unmeasured_cells_of_earlier_id_stay_in_later_list(monkeypatch, tmp_path, net, fast, wait):
    setup_rules(monkeypatch, net)
    if wait == "자료 없음":
        load, n = TR.TD.load, []

        def first_missing(*a):
            n.append(1)
            got = load(*a)
            return (*got[:3], {**got[3], "missing": ["가짜환율"]}) if len(n) == 1 else got
        monkeypatch.setattr(TR.TD, "load", first_missing)
    else:
        monkeypatch.setattr(TR, "_etc_wait_cells", lambda store, spec, cs, stage, tags=("",): [] if spec.id != RULE else cs[:1] if wait == "한 판" else list(cs))
    store, logs = Store(), []
    assert go(net, store, [RULE, RULE2], tmp_path, logs=logs) == 0
    kept = RULE_CELLS[:1] if wait == "한 판" else RULE_CELLS[:2]
    assert saves(logs)[-1] == kept and not any("남은 판 없음" in s for s in logs)
    assert disc(store, RULE2)["complete"] is True


def test_left_list_has_only_requested_cells(monkeypatch, tmp_path, net, fast):
    setup_rules(monkeypatch, net)
    store, logs = Store(), []
    assert go(net, store, [f"{RULE}@Q_rule", RULE2], tmp_path, logs=logs) == 0
    assert saves(logs) == [RULE_CELLS[2:], RULE_CELLS[3:], []] and len(net.results()) == 21


@pytest.mark.parametrize("exc", [KeyboardInterrupt(), FakeLost(f"응답 없음 {HOST}")], ids=["중단", "응답 실패"])
@pytest.mark.parametrize("ids, n", [([RULE], 1), ([RULE], 2), (RULE_CELLS[:2], 1), ([RULE, RULE2], 2), ([RULE, RULE2], 3), ([RULE, RULE2], 4)])
def test_save_applied_but_not_logged_reconcile(monkeypatch, tmp_path, net, fast, ids, n, exc):
    """n번째 판이 disc.json에 반영된 직후(저장 완료 log 전)에 끊김 → 대조 절차로 남은 '@'만 재개하면 중복 줄이 없다."""
    setup_rules(monkeypatch, net)
    asked = [w for w in RULE_CELLS if w in ids or w.split("@")[0] in ids]
    store, logs = Store(), []
    store.cut = (n, exc)
    with pytest.raises((KeyboardInterrupt, TR.SaveError)):
        go(net, store, ids, tmp_path, logs=logs)
    assert_unique_rows(net, 7 * n)
    assert len(saves(logs)) == n - 1 and any("장부는 썼으나 저장 실패" in s for s in logs) is isinstance(exc, FakeLost)
    left = remaining(store, logs, asked)
    assert left == asked[n:]
    store.cut = None
    if left:                                                         # 남은 것이 없으면 다시 돌리지 않는다
        assert go(net, store, left, tmp_path) == 0
    assert_unique_rows(net, 7 * len(asked))
    assert all(disc(store, sid)["complete"] is True for sid in {w.split("@")[0] for w in asked})
    assert_clean(logs)


def test_reconcile_ignores_other_ident(monkeypatch, tmp_path, net, fast):
    """코드가 다른 옛 판이 disc.json에 있어도 저장된 판으로 치지 않는다."""
    sc = setup_rules(monkeypatch, net)
    store, logs = Store(), []
    assert go(net, store, [RULE], tmp_path, sha="a") == 0
    net.rows.clear()
    sc.again(stop=1)
    with pytest.raises(KeyboardInterrupt):
        go(net, store, [RULE], tmp_path, sha="b", logs=logs)
    left = remaining(store, logs, RULE_CELLS[:2])
    assert left == RULE_CELLS[:2]
    sc.again()
    assert go(net, store, left, tmp_path, sha="b") == 0
    assert_unique_rows(net, 14)
    assert disc(store, RULE)["complete"] is True


def test_explicit_remeasure_is_not_skipped(monkeypatch, tmp_path, net, fast):
    setup_rules(monkeypatch, net)
    store = Store()
    assert go(net, store, [RULE], tmp_path) == 0
    disc(store, RULE)["cells"][f"{RULE}_Q_rule"]["mark"] = "옛 결과"
    assert go(net, store, [f"{RULE}@Q_rule"], tmp_path) == 0
    assert len(net.results()) == 21 and "mark" not in disc(store, RULE)["cells"][f"{RULE}_Q_rule"]


def test_old_cells_kept_when_rerun_interrupted(monkeypatch, tmp_path, net, fast):
    sc = setup_etc(monkeypatch, net)
    store = Store()
    assert go(net, store, [ETC1], tmp_path) == 0
    mark_old(store)
    logs = []
    sc.again(stop=7 + 1)
    with pytest.raises(KeyboardInterrupt):
        go(net, store, [ETC1], tmp_path, logs=logs)
    assert sorted(cells(store)) == sorted(CELLS6) and old_marks(store) == sorted(CELLS6[1:])
    assert disc(store)["complete"] is True and len(net.results()) == 42 + 7
    assert saves(logs)[-1] == at(*CELLS6[1:])                       # 이번 실행에서 아직 다시 재지 않은 판


def test_at_collected_cells_kept_when_bare_run_interrupted(monkeypatch, tmp_path, net, fast):
    sc = setup_etc(monkeypatch, net)
    for have, after in ((CELLS6[2:], 5), (CELLS6[:4], 4)):         # 첫 판이 새 판이면 늘고, 이미 모인 판이면 그대로
        store = Store()
        sc.again()
        assert go(net, store, at(*have), tmp_path) == 0
        sc.again(stop=7 + 1)
        with pytest.raises(KeyboardInterrupt):
            go(net, store, [ETC1], tmp_path)
        assert set(have) <= set(cells(store)) and len(cells(store)) == after and disc(store)["complete"] is False


def test_interim_save_drops_other_ident(monkeypatch, tmp_path, net, fast):
    sc = setup_etc(monkeypatch, net)
    store = Store()
    assert go(net, store, [ETC1], tmp_path, sha="a") == 0
    sc.again(stop=7 + 1)
    with pytest.raises(KeyboardInterrupt):
        go(net, store, [ETC1], tmp_path, sha="b")
    assert cells(store) == CELLS6[:1] and disc(store)["complete"] is False and disc(store)["promising"] is False


def test_disc_read_failure_runs_nothing(monkeypatch, tmp_path, net, fast):
    sc = setup_etc(monkeypatch, net)
    store, logs = Store(raise_key="lab/track/TK_ETC_1/disc.json"), []
    assert go(net, store, [ETC1], tmp_path, logs=logs) == 0
    assert net.rows == [] and store.tries == [] and sc.n == 0
    assert len(logs) == 1 and "FakeLost" in logs[0] and "기록 없음" in logs[0]
    assert_clean(logs)


@pytest.mark.parametrize("i", [0, 2, 5])
@pytest.mark.parametrize("when", ["시작 전", "계산 중"])
def test_waiting_cell_keeps_old_result(monkeypatch, tmp_path, net, fast, i, when):
    sc = setup_etc(monkeypatch, net)
    store, logs = Store(), []
    assert go(net, store, [ETC1], tmp_path) == 0
    mark_old(store)
    if when == "시작 전":
        monkeypatch.setattr(TR, "_etc_wait_cells", lambda store, spec, cs, stage, tags=("",): [cs[i]])
        sc.again()
    else:
        sc.again(wait=i * 7 + 1)
    assert go(net, store, [ETC1], tmp_path, logs=logs) == 0
    assert sorted(cells(store)) == sorted(CELLS6) and old_marks(store) == [CELLS6[i]]
    assert disc(store)["complete"] is True and len(net.results()) == 42 + 35
    assert saves(logs)[-1] == at(CELLS6[i])                         # 못 잰 판은 남은 판에 그대로 있다


def test_all_cells_waiting_keeps_disc_json(monkeypatch, tmp_path, net, fast):
    setup_etc(monkeypatch, net)
    store = Store()
    assert go(net, store, [ETC1], tmp_path) == 0
    mark_old(store)
    monkeypatch.setattr(TR, "_etc_wait_cells", lambda store, spec, cs, stage, tags=("",): list(cs))
    assert go(net, store, [ETC1], tmp_path) == 0
    assert old_marks(store) == sorted(CELLS6) and len(net.results()) == 42


# ---------------------------------------------------------------- 장부 뒤 저장 실패·장부 앞 중단

@pytest.mark.parametrize("ok_cells", [0, 1])
def test_disc_json_save_failure_after_ledger(monkeypatch, tmp_path, net, fast, ok_cells):
    setup_etc(monkeypatch, net)
    store, logs = Store(), []
    if ok_cells:
        assert go(net, store, at(CELLS6[0]), tmp_path) == 0
    store.key_fail, store.tries = {"disc.json": 3}, []
    with pytest.raises(Exception) as e:
        go(net, store, at(*CELLS6[ok_cells:]), tmp_path, logs=logs)
    assert HOST not in str(e.value) and e.value.__cause__ is None and e.value.__context__ is None
    assert len(store.tries) == 3 and len(net.results()) == 7 * (ok_cells + 1)      # 다음 판으로 넘어가지 않는다
    assert (cells(store) if store.puts else []) == CELLS6[:ok_cells]
    name = f"{ETC1}_{CELLS6[ok_cells]}"
    assert any(s.startswith(f"{name}: 장부는 썼으나 저장 실패, 다시 돌리면 줄이 또 쌓임") and "FakeLost" in s for s in logs)
    assert saves(logs) == []                                         # 저장 성공 log는 없다
    assert_clean(logs)


def test_disc_json_save_retry_succeeds(monkeypatch, tmp_path, net, fast):
    setup_etc(monkeypatch, net)
    store, logs = Store(), []
    store.key_fail = {"disc.json": 1}
    assert go(net, store, at("M_all"), tmp_path, logs=logs) == 0
    assert cells(store) == ["M_all"] and len(store.tries) == 2 and len(net.results()) == 7
    assert not any("장부는 썼으나" in s for s in logs)
    assert_clean(logs)


@pytest.mark.parametrize("where", ["_report_only", "_model_years"])
def test_interrupt_before_ledger_writes_no_rows(monkeypatch, tmp_path, net, fast, where):
    setup_etc(monkeypatch, net)

    def stop(*a, **k):
        raise KeyboardInterrupt
    monkeypatch.setattr(TR, where, stop)
    store = Store()
    with pytest.raises(KeyboardInterrupt):
        go(net, store, at("M_all"), tmp_path)
    assert net.rows == [] and store.puts == {}


@pytest.mark.parametrize("where", ["_report_only", "_model_years"])
def test_conn_lost_during_report_only_reopens_before_ledger(monkeypatch, tmp_path, net, fast, where):
    """기본·이웃 계산 뒤의 계산(보고만·모델 해) 중에 끊겨도 새 연결은 그 뒤에 연다."""
    setup_etc(monkeypatch, net)
    real = getattr(TR, where)

    def lost(*a, **k):
        out = real(*a, **k)
        net.live.dead = True
        return out
    monkeypatch.setattr(TR, where, lost)
    store = Store()
    assert go(net, store, [ETC1], tmp_path) == 0
    assert len(net.results()) == 42 and disc(store)["complete"] is True


def test_conn_lost_during_drop_col_rerun_reopens_before_ledger(monkeypatch, tmp_path, net, fast):
    """진짜 drop_col 경로: 보고만 '열 하나 뺀 판'을 다시 재는 점수 계산이 연결을 죽인다."""
    sc = Score(net)
    TRN.register(monkeypatch, TRN.mk(RULE, score=sc.spec_fn(), drop_col=TRN.BOWL))
    patch_load(monkeypatch, net, TRN.disc_frame())
    store = Store()
    assert go(net, store, [RULE], tmp_path) == 0
    assert sc.n == 16 and len(net.results()) == 14 and disc(store, RULE)["complete"] is True      # 판마다 기본 + 이웃 6 + 보고만 1


def test_ledger_failure_midway_is_not_retried(monkeypatch, tmp_path, net, fast):
    setup_etc(monkeypatch, net)
    net.boom_row = 3
    store = Store()
    with pytest.raises(FakeLost):
        go(net, store, at("M_all"), tmp_path)
    assert len(net.results()) == 2 and store.puts == {} and net.calls == 2
