"""추세선 돌파 확인을 고친 뒤 한 번만 다시 재기(고친 설계 #816): 잠그기 전 순서·준비 점검·옛 파일 복사·무효 표시·시도 수·첫 실행과의 차이 표.
합성 시세·가짜 종목·가짜 저장소/연결만 — 인터넷·DB 없음. 장부 문장은 tests/db/57_void_mark.test.sql이 실제 PostgreSQL에서 돌린다."""
import copy
import json
from pathlib import Path

import pytest
from bohelp import BO_WORDS, BO_YEARS, PERIOD_DEF, PLATES7, BoConn, BoStore, D, bo_pack, first_run, gates_ok, ledger_row

from quant.kr import oneshot
from quant.lab.track import bodata as BD
from quant.lab.track import borun as BX
from quant.lab.track import run as TR
from quant.lab.track import spec as SP
from quant.lab.track import tests_bo as TB

ROOT = Path(__file__).resolve().parents[1]
ID, KR = "TK_RULE_10", "TK_RULE_11"
OOS, VOID1 = f"lab/track/{ID}/oos.json", f"lab/track/{ID}/oos.void1.json"
OLD = {"note": "TEST01 가짜종목A", "plates": {**{p: {"mean": 0.02, "trades": 40, "delisted_exits": 3} for p in PLATES7[:5]}, "W_M": {"mean": 0.02}, "W_Q": {"mean": None}},
       "values": {"mean_diff": 0.02, "eq_mean": 0.01, "rand_p90": 0.005, "tax_mean": 0.03}, "criteria": {"c1": True, "c2": True, "c3": True, "c4": False}}


@pytest.fixture(scope="module")
def packs():
    return {"us": bo_pack("us"), "kr": bo_pack("kr")}


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    """계산만 가짜로(절차를 빨리 본다). 계산 자체는 test_track_bo.py가 진짜로 시험한다."""
    monkeypatch.delenv("TK_RERUN", raising=False)
    monkeypatch.setattr(TB, "MIN_CANDS", {"us": 5, "kr": 5})

    def rows(ctx):
        return [{"year": y, "strat": 0.11, "bench": 0.10, "diff": 0.01, "mdd": -0.1, "mdd_spx": -0.2, "swaps": 1, "tax": {}, "cost": {}, "stops": 0} for y in ctx.years]

    def runs(ctx):
        t = {"pnl": 1.0, "buy": D("2004-01-05"), "asset": "가짜", "win": True, "pnl_r": 1.0, "days": 3, "width": 0.05, "why": "사라짐 처리"}
        return {y: {"trades": [t], "signals": 1, "orders": {}, "skips": {}, "stock_weight": 0.1} for y in ctx.years}
    monkeypatch.setattr(BX, "plate", lambda ctx, name: (rows(ctx), None if name.startswith("W_") else runs(ctx)))
    monkeypatch.setattr(BX, "day_rows", lambda ctx, *a, **k: (rows(ctx), runs(ctx)))
    monkeypatch.setattr(BX, "equal_rows", lambda ctx: [{"year": y, "strat": 0.10} for y in ctx.years])
    monkeypatch.setattr(BX, "harvest", lambda ctx, round_trip_fx=False: {y: 0.10 for y in ctx.years})
    monkeypatch.setattr(BX, "random_means", lambda ctx, run, n: [0.0] * n)


def store_with_old(sid=ID, **kw):
    return BoStore(gates_ok(ID, KR), old={f"lab/track/{sid}/oos.json": copy.deepcopy(OLD)}, **kw)


def go(packs, out, *, sid=ID, conn=None, store=None, log=None):
    market = TB.BO[sid].market
    return BX.run_oos(conn, store, SP.REGISTRY[sid], "sha", "CODE", out, log or (lambda s: None), pack=packs[market], years=BO_YEARS[market], n_random=2)


def result(out, sid=ID):
    return (json.loads((out / f"track-{sid}-oos.json").read_text(encoding="utf-8")), (out / f"track-{sid}-oos.md").read_text(encoding="utf-8"))


# ---------------------------------------------------------------- 한 번만

def test_first_run_writes_new_lock_and_seven_lines(packs, tmp_path, monkeypatch):
    monkeypatch.setenv("TK_RERUN", "가짜 이유")                                              # 환경변수의 이유는 쓰지 않는다(승인 목록의 이유만)
    conn, store, seen = BoConn(), store_with_old(), []
    real = oneshot.acquire
    monkeypatch.setattr(oneshot, "acquire", lambda c, key, **k: seen.append((key, k["once"])) or real(c, key, **k))
    before = copy.deepcopy([r for r in conn.rows if r["strategy"].startswith(KR) or r["strategy"].endswith("_LOCK")])
    assert go(packs, tmp_path, conn=conn, store=store) == 0
    assert [r["strategy"] for r in conn.added] == [f"{ID}_OOS2_LOCK", *(f"{ID}_OOS2_{p}" for p in PLATES7)] and seen == [(f"{ID}_OOS2", True)]
    for r in conn.added:
        p = r["params"]
        assert r["period"] == "oos_mix" and (p["plan"], p["fix_plan"], p["nth"], p["approved"], p["rerun_reason"]) == (808, 816, 2, "2026-12-25", "미래 정보 고침, 앞 숫자 안 봄")
    old = conn.rows[:conn.base]
    assert [r["strategy"] for r in old] == [r["strategy"] for r in first_run(ID, KR)]             # 옛 잠금·옛 줄은 남아 있다
    assert [r for r in old if r["strategy"].startswith(KR) or r["strategy"].endswith("_LOCK")] == before      # 다른 id와 잠금 줄은 그대로
    assert all(r["metrics"] == {"mean": 0.5, "n_windows": 2, "error": None, "void": "계산 오류로 무효(미래 정보)"} for r in old if r["strategy"] in TB.ledger_names(ID, "_OOS"))
    assert store.old[VOID1] == OLD and result(tmp_path)[0]["rerun"] == TB.RERUN[ID]


def test_second_call_stops_even_with_rerun_reason(packs, tmp_path, monkeypatch):
    conn, store = BoConn(), store_with_old()
    go(packs, tmp_path, conn=conn, store=store)
    n, old = len(conn.rows), copy.deepcopy(store.old)
    monkeypatch.setenv("TK_RERUN", "가짜 이유")
    conn.said.clear()
    store.calls.clear()
    with pytest.raises(SystemExit):
        go(packs, tmp_path, conn=conn, store=store)
    assert len(conn.rows) == n and conn.said == [] and store.did("copy") == store.did("exists") == [] and store.old == old
    for left in (f"{ID}_OOS2_LOCK", f"{ID}_OOS2_S"):                                              # 새 줄이 하나라도(잠금만, 결과만)
        conn, store = BoConn([*first_run(ID), ledger_row(left)]), store_with_old()
        with pytest.raises(SystemExit):
            go(packs, tmp_path, conn=conn, store=store)
        assert conn.added == [] and conn.said == [] and store.did("copy") == []


def test_no_connection_stops_without_touching_old_records(packs, tmp_path):
    store = store_with_old()
    with pytest.raises(SystemExit):
        go(packs, tmp_path, conn=None, store=store)
    assert store.did("copy") == store.did("exists") == store.did("put_json") == [] and set(store.old) == {OOS}


def test_lock_checks_again_right_before_writing(packs, tmp_path, monkeypatch):
    """준비 점검을 지난 뒤 다른 실행이 새 줄을 썼으면 잠그지 않고 멈춘다."""
    conn, real = BoConn(), BX.prior_trials
    monkeypatch.setattr(BX, "prior_trials", lambda c: conn.rows.append(ledger_row(f"{ID}_OOS2_LOCK")) or real(c))
    with pytest.raises(SystemExit):
        go(packs, tmp_path, conn=conn, store=store_with_old())
    assert len(conn.added) == 1 and conn.lines() == []


def test_id_not_on_approved_list_is_not_run(packs, tmp_path, monkeypatch):
    monkeypatch.setattr(TB, "RERUN", {KR: TB.RERUN[KR]})
    conn, store, said = BoConn(), store_with_old(), []
    assert go(packs, tmp_path, conn=conn, store=store, log=said.append) == 3
    assert conn.added == [] and conn.said == [] and store.calls == [] and "승인 목록에 없음" in result(tmp_path)[1] and any("승인 목록" in x for x in said)


def test_approved_list_is_fixed():
    want = {"nth": 2, "reason": "미래 정보 고침, 앞 숫자 안 봄", "approved": "2026-12-25", "fix_plan": 816}
    assert TB.RERUN == {ID: want, KR: want} and TB.PLAN_ISSUE == 808
    names = TB.trial_names()
    assert len(names) == len(set(names)) == 28 and set(names) == {f"{i}{k}_{p}" for i in (ID, KR) for k in ("_OOS", "_OOS2") for p in PLATES7}


def test_acquire_default_is_unchanged():
    conn, kw = BoConn([]), dict(plan=999, period="oos", sha="abc1234")
    oneshot.acquire(conn, "K9", **kw)
    with pytest.raises(SystemExit):
        oneshot.acquire(conn, "K9", **kw)
    oneshot.acquire(conn, "K9", **kw, reason="가짜 이유")                                      # 기본은 예전처럼 이유가 있으면 다시 잠근다
    assert [r["params"] for r in conn.rows] == [{"plan": 999, "rerun_reason": None}, {"plan": 999, "rerun_reason": "가짜 이유"}]
    with pytest.raises(SystemExit):
        oneshot.acquire(conn, "K9", **kw, reason="가짜 이유", once=True)
    oneshot.acquire(conn, "K8", **kw, reason="가짜 이유", once=True, extra={"nth": 2, "plan": 1, "rerun_reason": "덮기"})
    assert len(conn.rows) == 3 and conn.rows[-1]["params"] == {"nth": 2, "plan": 999, "rerun_reason": "가짜 이유"}


# ---------------------------------------------------------------- 잠그기 전

def test_prelock_order(packs, tmp_path, monkeypatch):
    conn, store = BoConn(), store_with_old()
    conn.said = did = store.calls                                                                 # 저장소와 DB의 일을 한 줄로
    for mod, name, what in ((TR, "_cut_ok", "누수 관문"), (BX, "_checked", "자료"), (oneshot, "acquire", "잠금"), (BX, "plate", "계산")):
        real = getattr(mod, name)
        monkeypatch.setattr(mod, name, lambda *a, real=real, what=what, **k: did.append(what) or real(*a, **k))
    go(packs, tmp_path, conn=conn, store=store)
    got = [x if isinstance(x, str) else x[0] for x in did if x != ("get_json", "lab/track/gates.json")]
    assert got[:got.index("계산") + 1] == ["누수 관문", "자료", "제약", "권한", "옛 줄", "exists", "copy", "표시", "누적", "잠금", "계산"]
    assert not {"제약", "권한", "옛 줄", "exists", "copy", "표시", "누적", "잠금"} & set(got[got.index("계산"):])


SHORT = [r for r in first_run(ID) if r["strategy"] != f"{ID}_OOS_S"]
NOT_READY = {
    "제약에 oos_mix 없음": (dict(defs=(PERIOD_DEF.replace("oos_mix", "oos_kr"),)), "oos_mix가 없음"),
    "제약 못 찾음": (dict(defs=()), "찾지 못함"),
    "제약 글자가 아님": (dict(defs=(None,)), "찾지 못함"),
    "넣을 권한 없음": (dict(grants=(False, True)), "권한이 없음"),
    "고칠 권한 없음": (dict(grants=(True, False)), "권한이 없음"),
    "권한 모름": (dict(grants=(None, None)), "권한이 없음"),
    "옛 줄 6개": (dict(rows=SHORT), "7개가 아님(6줄, 이름 6개)"),
    "옛 줄 8개": (dict(rows=[*first_run(ID), ledger_row(f"{ID}_OOS_S", mean=0.1)]), "7개가 아님(8줄, 이름 7개)"),
    "옛 줄 없음": (dict(rows=[]), "7개가 아님(0줄, 이름 0개)"),
    "옛 줄 하나의 구간이 다름": (dict(rows=[*SHORT, ledger_row(f"{ID}_OOS_S", period="oos_us", mean=0.1)]), "7개가 아님(7줄, 이름 7개)"),
}


@pytest.mark.parametrize("case", list(NOT_READY))
def test_db_not_ready_stops_before_copy_and_lock(packs, tmp_path, case):
    kw, why = NOT_READY[case]
    conn, store, said = BoConn(**kw), store_with_old(), []
    was = copy.deepcopy(conn.rows)
    assert go(packs, tmp_path, conn=conn, store=store, log=said.append) == 3
    js, md = result(tmp_path)
    assert conn.rows == was and "표시" not in conn.said and store.did("copy") == [] and store.puts == {}
    assert js["status"] == "잠그기 전 멈춤" and js["pass"] is False and why in js["why"] and why in md and any(why in x for x in said)


class Boom(Exception):
    """원문에 새면 안 되는 글자(가짜 주소)가 든 예외."""


BOOM = Boom("fake-host.invalid TEST01")
FAILS = {"복사": (dict(fail_copy=BOOM), {}, "옛 결과 파일 복사 실패(Boom)", []), "표시": ({}, {"표시": BOOM}, "첫 실행 줄 무효 표시 실패(Boom)", ["copy"]),
         "누적": ({}, {"누적": BOOM}, "누적 시도 읽기 실패(Boom)", ["copy"]), "제약 읽기": ({}, {"제약": BOOM}, "DB 준비 점검 실패(Boom)", []),
         "옛 줄 읽기": ({}, {"옛 줄": BOOM}, "DB 준비 점검 실패(Boom)", [])}


@pytest.mark.parametrize("case", list(FAILS))
def test_prelock_errors_leave_reason_and_no_lock(packs, tmp_path, case):
    kw, fail, why, copied = FAILS[case]
    conn, store, said = BoConn(fail=fail), store_with_old(**kw), []
    assert go(packs, tmp_path, conn=conn, store=store, log=said.append) == 3
    js, md = result(tmp_path)
    assert conn.added == [] and store.puts == {} and js["why"] == why and why in md and (VOID1 in store.old) is bool(copied)
    text = "\n".join([md, json.dumps(js, ensure_ascii=False), *said])
    assert "invalid" not in text and "TEST01" not in text


def test_connection_or_lock_error_is_reported(packs, tmp_path, monkeypatch):
    calls, real = [], TR._reopen

    def reopen(conn, log, connector=None):
        calls.append(1)
        if len(calls) == bad:
            raise BOOM
        return real(conn, log, connector)
    monkeypatch.setattr(TR, "_reopen", reopen)
    for bad in (1, 2, 3):                                                                         # 관문 뒤·자료 읽은 뒤·잠그기 바로 전
        calls.clear()
        conn = BoConn()
        assert go(packs, tmp_path, conn=conn, store=store_with_old()) == 3 and conn.added == [] and result(tmp_path)[0]["why"] == "DB 연결 실패(Boom)"
    bad = 0
    monkeypatch.setattr(oneshot, "acquire", lambda *a, **k: (_ for _ in ()).throw(BOOM))
    conn = BoConn()
    assert go(packs, tmp_path, conn=conn, store=store_with_old()) == 3 and conn.added == [] and "잠금 쓰기 실패(Boom)" in result(tmp_path)[1]


def test_unknown_mark_count_stops(packs, tmp_path, monkeypatch):
    class Odd(BoConn):
        def cursor(self):
            cur = super().cursor()
            run = cur.execute

            def execute(sql, params=None):
                run(sql, params)
                cur.rowcount = -1
            cur.execute = execute
            return cur
    conn = Odd()
    assert go(packs, tmp_path, conn=conn, store=store_with_old()) == 3 and conn.added == [] and "한 줄 수를 모름" in result(tmp_path)[1]


def test_uncut_build_failure_is_data_wait(packs, tmp_path, monkeypatch):
    real = BD.build
    monkeypatch.setattr(BD, "build", lambda raw, cut=None: real(raw, cut) if cut != 0 else (_ for _ in ()).throw(BOOM))
    conn, store = BoConn(), store_with_old()
    assert go(packs, tmp_path, conn=conn, store=store) == 0
    js, _ = result(tmp_path)
    assert js["status"] == "자료 대기" and js["missing"] == ["깎기 없는 묶음 만들기 실패(Boom)"] and conn.added == [] and conn.said == [] and store.did("copy") == []


def test_void_mark_twice_is_the_same():
    conn = BoConn()
    was = copy.deepcopy(conn.rows)
    assert BX.mark_void(conn, ID) == 7
    once = copy.deepcopy(conn.rows)
    assert BX.mark_void(conn, ID) == 0 and conn.rows == once
    for a, b in zip(was, once):
        extra = {"void": "계산 오류로 무효(미래 정보)"} if a["strategy"] in TB.ledger_names(ID, "_OOS") else {}
        assert b == {**a, "metrics": {**a["metrics"], **extra}}                                   # mean 등 다른 키와 다른 줄은 그대로


def _voided(conn):
    return [r["strategy"] for r in conn.rows if "void" in r["metrics"]]


def test_void_mark_is_committed_before_reconnect(packs, tmp_path, monkeypatch):
    """연결을 다시 열면 옛 연결의 커밋 안 된 변경은 사라진다(fresh_conn이 옛 연결을 닫음). 그래도 무효 표시와 잠금·새 7줄이 모두 남는다."""
    monkeypatch.setattr(TR, "_reopen", lambda conn, log, connector=None: conn.drop())
    conn = BoConn()
    assert go(packs, tmp_path, conn=conn, store=store_with_old()) == 0
    conn.drop()                                                                                   # 실행이 끝나 연결이 닫힘
    assert _voided(conn) == TB.ledger_names(ID, "_OOS") and len(conn.locks()) == 1 and len(conn.lines()) == 7


def test_void_mark_stays_when_next_step_fails(packs, tmp_path, monkeypatch):
    """표시 바로 다음 단계(누적 시도 읽기)에서 멈춰 연결이 닫혀도 표시는 확정돼 있다."""
    monkeypatch.setattr(TR, "_reopen", lambda conn, log, connector=None: conn.drop())
    conn = BoConn(fail={"누적": BOOM})
    assert go(packs, tmp_path, conn=conn, store=store_with_old()) == 3
    conn.drop()
    assert _voided(conn) == TB.ledger_names(ID, "_OOS") and conn.added == []


def test_resume_after_stop_keeps_void_copy(packs, tmp_path):
    conn, store = BoConn(fail={"누적": BOOM}), store_with_old()
    assert go(packs, tmp_path, conn=conn, store=store) == 3 and store.old[VOID1] == OLD
    marked = copy.deepcopy(conn.rows)
    store.old[OOS] = {"plates": {}, "나중에 바뀐": "파일"}                                        # void1을 다시 만들면 드러나게
    conn.fail.clear()
    assert go(packs, tmp_path, conn=conn, store=store) == 0
    assert store.old[VOID1] == OLD and store.did("copy") == [OOS] and conn.rows[:conn.base] == marked and len(conn.added) == 8
    assert "덮지 않음" in result(tmp_path)[0]["void_file"]


def test_trial_count_does_not_depend_on_order(packs, tmp_path):
    others = [ledger_row(f"가짜전략_{i}", period="dev") for i in range(700)] + [ledger_row("가짜_LOCK"), ledger_row("가짜최종", final=True)]
    for order in ((ID, KR), (KR, ID)):
        conn = BoConn(first_run(ID, KR) + others)
        for sid in order:
            assert go(packs, tmp_path, sid=sid, conn=conn, store=store_with_old(sid)) == 0
            assert result(tmp_path, sid)[0]["trials"] == {"prior": 700, "this": 28}
            assert "앞 누적 700 + 두 테스트의 옛·새 판 28" in result(tmp_path, sid)[1]
    assert BX.prior_trials(BoConn(first_run(ID, KR))) == 678                                      # 문서 기준보다 적으면 문서 기준


# ---------------------------------------------------------------- 첫 실행과의 차이 표

def test_old_result_is_read_only_after_new_verdict_is_saved(packs, tmp_path):
    conn, store, said = BoConn(), store_with_old(), []
    go(packs, tmp_path, conn=conn, store=store, log=said.append)
    saves = [i for i, c in enumerate(store.calls) if c == ("put_json", OOS)]
    reads = [i for i, (w, k) in enumerate(store.calls) if w in ("get", "get_json", "get_frame") and k in (OOS, VOID1)]
    assert len(saves) == 2 and reads and min(reads) > saves[0] and {store.calls[i] for i in reads} == {("get_json", VOID1)}      # 저장소의 oos.json은 읽지 않는다
    assert store.log[0][1]["void_diff"] is None and store.log[0][1]["status"] == store.log[1][1]["status"] and store.log[0][1]["criteria"] == store.log[1][1]["criteria"]
    js, md = result(tmp_path)
    head = "## 참고: 무효가 된 첫 실행과의 차이"
    tail = md[md.index(head):]
    assert md.count(head) == 1 and tail.count("\n## ") == 0 and md.rstrip().splitlines()[-1].startswith("| 판 S 사라짐 처리 |")      # 맨 끝
    for line in ("| 판 S 평균 차이 | +2.00%p | +1.00%p | -1.00%p |", "| 판 W_Q 평균 차이 | 모름 | +1.00%p | 모름 |", "| 기준 3 맞수 상위 10% 선을 넘는 폭 | +1.50%p | +1.00%p | -0.50%p |",
                 "| 기준 4 세금 중립 기준 대비 충족 여부 | 미달 | 충족 | 바뀜 |", "| 기준 1 S&P 보유 대비 충족 여부 | 충족 | 충족 | 같음 |", "| 판 P 거래 수 | 40건 | 2건 | -38건 |",
                 "| 판 PA 사라짐 처리 | 3건 | 2건 | -1건 |"):
        assert line in tail, line
    assert len(js["void_diff"]) == 7 + 8 + 5 + 5 and js["report_errors"] == {}
    text = "\n".join([md, json.dumps(js, ensure_ascii=False), *said])
    assert not [w for w in BO_WORDS if w in text] and not any("-38" in x or "차이" in x for x in said)      # 옛 파일의 글자는 옮기지 않고, 로그에는 표가 없다


def test_missing_old_file_is_unknown_in_diff(packs, tmp_path):
    conn, store = BoConn(), BoStore(gates_ok(ID))
    assert go(packs, tmp_path, conn=conn, store=store) == 0
    js, md = result(tmp_path)
    assert len(conn.added) == 8 and js["void_file"] == "없음" and "옛 결과 파일: 없음" in md and VOID1 not in store.old
    assert all(r["old"] is None and r["diff"] is None for r in js["void_diff"]) and "| 판 S 평균 차이 | 모름 | +1.00%p | 모름 |" in md


def test_save_failure_keeps_result_in_files(packs, tmp_path, monkeypatch):
    """R2가 끝까지 실패해도 멈추지 않는다: 종료 코드 3, 결과 글에 새 판정·보고만·차이 표가 모두 있다. 옛 결과(void1)는 새 판정을 출력 폴더에 쓴 뒤에만 읽고 저장소의 oos.json은 읽지 않는다."""
    conn, store, said, seen = BoConn(), store_with_old(fail_put=[OOS]), [], []
    real = store.get_json
    monkeypatch.setattr(store, "get_json", lambda key, default=None: (seen.append(result(tmp_path)[0]["status"]) if key == VOID1 else None, real(key, default))[1])
    assert go(packs, tmp_path, conn=conn, store=store, log=said.append) == 3
    js, md = result(tmp_path)                                                                     # 다시 잴 수 없으므로 결과 글은 남는다
    assert len(conn.lines()) == 7 and js["status"] == "보류" and all(js["criteria"].values()) and js["report_only"]["badges"] is not None and store.puts == {}
    assert "| 판 S 평균 차이 | +2.00%p | +1.00%p | -1.00%p |" in md and "| 매수를 그날 종가로 한 판 |" in md
    assert seen == ["보류"] and ("get_json", OOS) not in store.calls                              # 읽는 순간 출력 폴더에 이미 새 판정이 있었다
    assert any(BX.NO_MORE in x for x in said) and not any("TK_RERUN" in x for x in said)


def test_diff_table_error_is_report_only(packs, tmp_path):
    conn, store = BoConn(), store_with_old(boom=[VOID1])
    assert go(packs, tmp_path, conn=conn, store=store) == 0
    js, md = result(tmp_path)
    assert js["report_errors"] == {"void_diff": "RuntimeError"} and js["errors"] == {} and js["status"] == "보류" and js["void_diff"] is None
    assert md.rstrip().endswith("- 만들지 못함(RuntimeError)")


def test_void_rows_unknown_cells():
    new = {"plates": {"S": {"mean": 0.01, "trades": 5, "사라짐 처리": 1}}, "values": {"mean_diff": 0.01, "rand_p90": 0.0}, "criteria": {"c1": True}}
    for old in (None, [], "글자", {}, {"plates": None, "values": [1], "criteria": "x"}, {"plates": {"S": {"mean": "0.1", "trades": True, "delisted_exits": float("nan")}}, "criteria": {"c1": 1}}):
        rows = {r["row"]: r for r in BX.void_rows(old, new)}
        assert all(r["old"] is None and r["diff"] is None for r in rows.values()) and rows["판 S 평균 차이"]["new"] == 0.01 and rows["판 P 평균 차이"]["new"] is None
    same = {**new, "plates": {"S": {"mean": 0.01, "trades": 5, "delisted_exits": 1}}}
    rows = {r["row"]: r for r in BX.void_rows(same, new)}
    assert (rows["판 S 평균 차이"]["diff"], rows["판 S 거래 수"]["diff"], rows["판 S 사라짐 처리"]["diff"], rows["기준 1 S&P 보유 대비 충족 여부"]["diff"]) == (0.0, 0.0, 0.0, False)


# ---------------------------------------------------------------- 장부 문장(실제 PostgreSQL 시험과 한 벌)

def test_db_test_uses_the_same_sql():
    text = " ".join((ROOT / "tests" / "db" / "57_void_mark.test.sql").read_text(encoding="utf-8").split())
    for name, sql in {"void_period": BX.SQL_PERIOD, "void_grant": BX.SQL_GRANT, "void_old": BX.SQL_OLD, "void_mark": BX.SQL_VOID, "void_prior": BX.SQL_PRIOR}.items():
        want = f"prepare {name}{'(text[])' if '%s' in sql else ''} as {' '.join(sql.replace('%s', '$1').replace('%%', '%').split())};"
        assert text.count(f"prepare {name}") == 1 and want in text, name
    assert "returning" not in BX.SQL_VOID and "metrics" not in BX.SQL_OLD + BX.SQL_PRIOR and oneshot.NOT_LOCK in BX.SQL_PRIOR.replace("%%", "%")
