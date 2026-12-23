"""회사 개황 합쳐 읽기(corp_merged)·겹침 점검(corp_overlap)·조각 배정과 받기(corp_table). 가짜 코드·합성 표·가짜 저장소만 쓴다(인터넷·R2 접속 없음)."""
import json
import re

import pandas as pd
import pytest

from quant.ingest.http import Response
from quant.kr import fund_backfill as FB
from quant.kr import fund_old as FO
from quant.kr import run as RUN

ROOT = "kr/corp.parquet"
NAN = float("nan")
EMPTIES = [None, NAN, "", "  "]


class Store:
    """R2 대신: 파일 이름 → 표. 쓰기는 모두 writes에 남기고, fail에 든 이름을 읽으면 예외."""
    def __init__(self, files=None, fail=()):
        self.files, self.fail, self.writes, self.reads = dict(files or {}), set(fail), [], []

    def get_frame(self, name):
        self.reads.append(name)
        if name in self.fail:
            raise RuntimeError("읽기 실패 000001 가짜종목A")
        return self.files.get(name)

    def get_json(self, name, default=None):
        return default

    def put_frame(self, name, df):
        self.writes.append(name)

    def put_json(self, name, obj):
        self.writes.append(name)

    def put(self, name, data):
        self.writes.append(name)


def shard(i):
    return f"kr/corp/{i}.parquet"


def row(code, induty=None, cls=None, acc=None, corp=None):
    return {"code": code, "corp_code": corp or f"00{code}", "induty_code": induty, "corp_cls": cls, "acc_mt": acc}


def frame(*rows):
    return pd.DataFrame(list(rows), columns=FB.CORP_COLS)


def old_concat(store):
    """옛 run.py: 붙여서 code마다 마지막 줄."""
    parts = [store.get_frame(ROOT)] + [store.get_frame(shard(i)) for i in range(8)]
    parts = [c for c in parts if c is not None and len(c)]
    return pd.concat(parts, ignore_index=True).drop_duplicates("code", keep="last")


def old_sectors(store):
    """옛 fund_old.sectors를 그대로 옮긴 것."""
    out = {}
    for name in ["kr/corp.parquet"] + [f"kr/corp/{i}.parquet" for i in range(8)]:
        df = store.get_frame(name)
        if df is None or not len(df) or "induty_code" not in df or "corp_code" not in df:
            continue
        for corp, ind in zip(df["corp_code"].astype(str), df["induty_code"]):
            if isinstance(ind, str) and ind.strip():
                out[corp] = ind.strip()
    return out


def one(store, code="000001"):
    df = FB.corp_merged(store)
    assert list(df.columns) == FB.CORP_COLS and not df["code"].duplicated().any()
    return df.set_index("code").loc[code].to_dict()


# ------------------------------------------------------------------ 합쳐 읽기
def test_corp_files_cover_all_shards():
    assert FB.CORP_FILES == [ROOT] + [shard(i) for i in range(8)]
    st = Store({n: frame(row(f"00000{i}", f"{i}00")) for i, n in enumerate(FB.CORP_FILES)})
    assert list(FB.corp_merged(st)["code"]) == [f"00000{i}" for i in range(9)] and st.reads == FB.CORP_FILES


@pytest.mark.parametrize("empty", EMPTIES)
def test_filled_row_beats_later_blank_row(empty):
    full, blank = frame(row("000001", "264", "Y", "12")), frame(row("000001", empty, empty, empty))
    for a, b in ((full, blank), (blank, full)):
        got = one(Store({ROOT: a, shard(3): b}))
        assert (got["induty_code"], got["corp_cls"], got["acc_mt"]) == ("264", "Y", "12")


def test_partial_row_beats_later_blank_row():
    for part in (row("000001", cls="Y"), row("000001", acc="12")):
        got = one(Store({shard(0): frame(part), shard(5): frame(row("000001"))}))
        assert (got["corp_cls"], got["acc_mt"]) == (part["corp_cls"], part["acc_mt"])


@pytest.mark.parametrize("empty", EMPTIES)
def test_sector_survives_later_row_with_only_corp_cls(empty):
    st = Store({shard(0): frame(row("000001", "A")), shard(1): frame(row("000001", empty, "Y"))})
    assert one(st)["induty_code"] == "A" and FO.sectors(st) == {"00000001": "A"}


def test_same_grade_takes_later_file():
    for later in (row("000001", "B"), row("000001", "B", "Y")):                        # 둘 다 업종 있음 → 뒤
        st = Store({shard(0): frame(row("000001", "A", "K", "12")), shard(1): frame(later)})
        assert one(st)["induty_code"] == "B" and one(st)["corp_cls"] == later["corp_cls"] and FO.sectors(st) == {"00000001": "B"}
    st = Store({ROOT: frame(row("000001", cls="Y")), shard(1): frame(row("000001", cls="K"))})
    assert one(st)["corp_cls"] == "K"                                                  # 둘 다 다른 칸만 → 뒤
    st = Store({ROOT: frame(row("000001", corp="00000091")), shard(1): frame(row("000001", corp="00000092"))})
    assert one(st)["corp_code"] == "00000092"                                          # 둘 다 빈 줄 → 뒤 파일의 빈 줄


def test_duplicate_code_in_one_file_keeps_last_row():
    st = Store({shard(0): frame(row("000001", "A"), row("000002", "C"), row("000001", "B"))})
    df = FB.corp_merged(st)
    assert list(zip(df["code"], df["induty_code"])) == [("000002", "C"), ("000001", "B")]   # 남은 줄의 원래 자리
    st = Store({shard(0): frame(row("000001", "A"), row("000001"))})
    assert one(st)["induty_code"] is None                                              # 같은 파일 안에서는 등급이 아니라 마지막 줄
    assert FB.corp_overlap(st) == {"overlap": 0, "differ": 0, "blank_wins": 0, "sector_changed": 0}


def test_none_and_zero_row_files_are_skipped():
    zero = {"overlap": 0, "differ": 0, "blank_wins": 0, "sector_changed": 0}
    for files in ({}, {ROOT: frame(), shard(7): pd.DataFrame()}):
        df = FB.corp_merged(Store(files))
        assert list(df.columns) == FB.CORP_COLS and len(df) == 0
        assert FB.corp_overlap(Store(files)) == zero and FO.sectors(Store(files)) == {}
    st = Store({ROOT: frame(), shard(2): frame(row("000001", "A")), shard(7): pd.DataFrame()})
    assert len(FB.corp_merged(st)) == 1 and FO.sectors(st) == {"00000001": "A"}          # 한 파일에만 있으면 그 줄


def test_missing_columns_filled_and_no_code_file_skipped():
    st = Store({ROOT: pd.DataFrame({"code": ["000001", "000002"], "corp_code": ["00000001", "00000002"], "induty_code": ["A", None]}),
                shard(0): pd.DataFrame({"corp_code": ["00000003"], "induty_code": ["C"]}),
                shard(1): frame(row("000002", cls="Y"))})
    df = FB.corp_merged(st)
    assert list(df["code"]) == ["000001", "000002"] and list(df.columns) == FB.CORP_COLS
    got = one(st)
    assert got["induty_code"] == "A" and got["corp_cls"] is None and got["acc_mt"] is None
    assert one(st, "000002")["corp_cls"] == "Y" and FB.corp_overlap(st)["overlap"] == 1


def test_code_is_read_as_text():
    st = Store({ROOT: pd.DataFrame({"code": [100001], "corp_code": ["00000001"], "induty_code": ["A"]}), shard(0): frame(row("100001", corp="00000001"))})
    df = FB.corp_merged(st)
    assert list(df["code"]) == ["100001"] and list(df["induty_code"]) == ["A"]


# ------------------------------------------------------------------ 읽는 곳
def test_load_all_uses_filled_row_unlike_old_rule(monkeypatch):
    st = Store({shard(0): frame(row("000001", "264", "Y", "12"), row("000002", "C")), shard(4): frame(row("000001"))})
    assert old_concat(st).set_index("code").loc["000001", "induty_code"] is None
    monkeypatch.setattr(RUN.P, "load_prices", lambda store, months: pd.DataFrame())
    monkeypatch.setattr(RUN.P, "load_fund", lambda store, names: pd.DataFrame())
    logs = []
    corp = RUN.load_all(st, log=logs.append)[2]
    assert corp.set_index("code")["induty_code"].to_dict() == {"000001": "264", "000002": "C"}
    assert logs == ["시세 0달 · 0줄, 재무 0줄, 회사 개황 2곳"]
    assert list(RUN.P.sector_of(corp, pd.Index(["000001", "000009"]))) == ["26", "NA"]


def test_sectors_same_as_old_without_overlap():
    st = Store({ROOT: frame(row("000001", " 264 "), row("000002")), shard(0): frame(row("000003", "  "), row("000004", "C", "Y")),
                shard(6): pd.DataFrame({"code": ["000005"], "corp_code": ["00000005"], "induty_code": ["D"]}),
                shard(7): pd.DataFrame({"code": ["000006"], "induty_code": ["E"]})})       # 고유번호 열이 없는 파일
    assert FO.sectors(st) == old_sectors(st) == {"00000001": "264", "00000004": "C", "00000005": "D"}


@pytest.mark.parametrize("first,second", [("000001", "000002"), ("000002", "000001")])
def test_sectors_same_as_old_when_corp_code_has_two_codes(first, second):
    a, b = row(first, "A", corp="00000009"), row(second, "B", corp="00000009")
    for files in ({shard(0): frame(a), shard(1): frame(b)}, {shard(0): frame(a, b)}, {ROOT: frame(row("000003", "C"), a), shard(7): frame(b)}):
        st = Store(files)
        assert FO.sectors(st)["00000009"] == old_sectors(st)["00000009"] == "B"
    # 뒤 파일에서 온 줄이 앞 파일의 채워진 줄보다 등급이 낮아 밀려나도, 순서는 고른 줄의 파일로 정한다
    st = Store({shard(0): frame(a), shard(1): frame(b), shard(2): frame(row(first, corp="00000009"))})
    assert FO.sectors(st) == old_sectors(st) == {"00000009": "B"}


def test_sectors_skips_rows_without_corp_code():
    st = Store({ROOT: pd.DataFrame({"code": ["000001", "000002", "000003"], "corp_code": [None, NAN, "00000003"], "induty_code": ["A", "B", "C"]})})
    assert FO.sectors(st) == {"00000003": "C"}


# ------------------------------------------------------------------ 겹침 점검
def test_overlap_zero_when_no_overlap():
    st = Store({ROOT: frame(row("000001", "A")), shard(0): frame(row("000002"), row("000003", cls="Y"))})
    assert FB.corp_overlap(st) == {"overlap": 0, "differ": 0, "blank_wins": 0, "sector_changed": 0} and st.writes == []


def test_overlap_counts():
    st = Store({shard(0): frame(row("000001", "A", "Y", "12"), row("000002", "A", "Y", "12"), row("000003", "C", "K", "12"), row("000004", "D")),
                shard(1): frame(row("000001"), row("000002", "B", "Y", "12"), row("000003", "C", "K", "12"))})
    assert FB.corp_overlap(st) == {"overlap": 3, "differ": 2, "blank_wins": 1, "sector_changed": 1}
    assert st.writes == []
    # 등급 1이 등급 0에 진 경우: 빈 줄이 이겼지만 업종은 둘 다 없음 → sector_changed는 그대로 0. 세 파일에 있어도 회사는 한 번만 센다
    st = Store({ROOT: frame(row("000001", cls="Y")), shard(1): frame(row("000001")), shard(2): frame(row("000001"))})
    assert FB.corp_overlap(st) == {"overlap": 1, "differ": 1, "blank_wins": 1, "sector_changed": 0}


def test_overlap_treats_all_empties_as_same():
    st = Store({n: frame(row("000001", "A", v, "12"), row("000002", v, v, v)) for n, v in zip(FB.CORP_FILES, EMPTIES)})
    assert FB.corp_overlap(st) == {"overlap": 2, "differ": 0, "blank_wins": 0, "sector_changed": 0}


@pytest.mark.parametrize("name", [ROOT, shard(0), shard(7)])
def test_read_errors_are_raised(monkeypatch, name):
    monkeypatch.setattr(RUN.P, "load_prices", lambda store, months: pd.DataFrame())
    monkeypatch.setattr(RUN.P, "load_fund", lambda store, names: pd.DataFrame())
    for read in (FB.corp_merged, FB.corp_overlap, FO.sectors, lambda s: RUN.load_all(s, log=lambda x: None)):
        with pytest.raises(RuntimeError):
            read(Store({shard(3): frame(row("000001", "A"))}, fail=[name]))


# ------------------------------------------------------------------ 조각 배정·이미 받음 판단 (corp_table)
FAKE = [f"TEST{i:03d}" for i in range(300)]


class SavingStore(Store):
    """쓴 것을 실제로 담아 두는 가짜 저장소."""
    def __init__(self, files=None, fail=()):
        super().__init__(files, fail)
        self.json = {}

    def get_json(self, name, default=None):
        return self.json.get(name, default)

    def put_frame(self, name, df):
        super().put_frame(name, df)
        self.files[name] = df

    def put_json(self, name, obj):
        super().put_json(name, obj)
        self.json[name] = obj


def in_shard(i, count, n=6):
    return [c for c in FAKE if FB.shard_of(c, n) == i][:count]


def ask(store, codes, sh, limit=1000, none=()):
    """corp_table을 한 번 돌린다 → (결과, 물은 종목 코드, 로그). none에 든 회사는 013(개황 없음)."""
    asked, logs = [], []

    def fetch(url, params=None, headers=None):
        code = params["corp_code"].removeprefix("00")
        asked.append(code)
        body = {"status": "013"} if code in none else {"status": "000", "induty_code": "26110", "corp_cls": "Y", "acc_mt": "12"}
        return Response(200, json.dumps(body))
    res = FB.corp_table(fetch, store, "가짜키", {c: f"00{c}" for c in codes}, limit, log=logs.append, sleep=lambda s: None, shard=sh)
    return res, asked, logs


def as_rows(df):
    return [tuple(None if FB._empty(v) else v for v in r) for r in df[FB.CORP_COLS].itertuples(index=False)]


def test_shard_of_values():
    assert FB.shard_of("TEST01", 2) == 1 and FB.shard_of("TEST02", 2) == 0
    assert {FB.shard_of(c, 1) for c in FAKE} == {0}


def test_shard_of_is_stable_and_even():
    base = {c: FB.shard_of(c, 6) for c in FAKE}
    assert {c: FB.shard_of(c, 6) for c in FAKE} == base                                # 다시 불러도 같다
    for codes in (["AAAA00", *FAKE], FAKE[:150] + FAKE[151:]):
        now = {c: FB.shard_of(c, 6) for c in sorted(codes)}
        assert all(now[c] == base[c] for c in FAKE if c in now)
    sizes = [list(base.values()).count(i) for i in range(6)]
    assert sum(sizes) == 300 and min(sizes) >= 25


def test_corp_table_assignment_does_not_shift_when_list_changes():
    def assigned(codes):
        out = {}
        for i in range(6):
            st = SavingStore()
            _, asked, _ = ask(st, codes, (i, 6))
            assert st.writes == [shard(i)] and not set(asked) & set(out)                # 자기 조각 파일에만 쓰고 조각끼리 겹치지 않는다
            out.update({c: i for c in asked})
        return out
    base = assigned(FAKE)
    assert base == {c: FB.shard_of(c, 6) for c in FAKE}
    more, less = assigned(["AAAA00", *FAKE]), assigned(FAKE[:150] + FAKE[151:])
    assert {c: more[c] for c in FAKE} == base and less == {c: i for c, i in base.items() if c != FAKE[150]}


def test_corp_table_skips_company_filled_in_other_file():
    a, b, c, d = in_shard(1, 4)
    st = SavingStore({shard(3): frame(row(a, "A"), row(b, "B")), shard(1): frame(row(b), row(c, cls="K")), ROOT: frame(row(c))})
    _, asked, _ = ask(st, [a, b, c, d], (1, 6))
    assert asked == [d]                                                                # 채워진 줄이 어느 파일에 있든 묻지 않고, 어디에도 없는 회사만 묻는다
    assert as_rows(st.files[shard(1)]) == as_rows(frame(row(b), row(c, cls="K"), row(d, "26110", "Y", "12")))


@pytest.mark.parametrize("empty", EMPTIES)
def test_corp_table_blank_anywhere_is_requeried_not_new(empty):
    a, b = in_shard(1, 2)
    other = frame(row(a, empty, empty, empty))
    st = SavingStore({shard(3): other})
    res, asked, logs = ask(st, [a, b], (1, 6), limit=1)
    assert asked == [b] and res["requeried"] == 0                                      # 새 회사 먼저
    res, asked, logs = ask(st, [a, b], (1, 6))
    assert asked == [a] and (res["requeried"], res["still_blank"], res["done"], res["left"]) == (1, 0, 1, 0)
    assert st.files[shard(3)] is other and list(st.files[shard(1)]["code"]) == [b, a]     # 다른 파일은 두고 자기 파일에 새 줄로 더한다
    assert any("(새 회사 0곳)" in s for s in logs)
    assert set(st.writes) == {shard(1), "kr/corp/1-retry.json"} and st.json == {"kr/corp/1-retry.json": {"after": a}}
    st.writes.clear()
    assert ask(st, [a, b], (1, 6))[1] == [] and st.writes == []                          # 채운 뒤에는 다시 묻지 않는다


def test_corp_table_013_for_blank_in_other_file_writes_no_frame():
    a, = in_shard(1, 1)
    st = SavingStore({shard(3): frame(row(a))})
    res, asked, _ = ask(st, [a], (1, 6), none=[a])
    assert asked == [a] and res["still_blank"] == 1 and res["total"] == 1
    assert st.writes == ["kr/corp/1-retry.json"]                                       # 받은 줄이 없으면 0줄 파일을 만들지 않는다


def test_corp_table_keeps_every_old_row_and_writes_only_own_file():
    mine, filled, waiting, fresh = in_shard(1, 4)
    theirs, theirs_blank = in_shard(2, 2)
    gone = "TESTZZ"                                                                    # 지금 목록에 없는 회사
    old = [row(theirs, "C", "K", "12"), row(theirs_blank), row(mine, "A"), row(mine, "B", "Y"), row(filled), row(waiting), row(gone, "D")]
    st = SavingStore({shard(1): frame(*old), shard(4): frame(row(filled, "E"))})
    _, asked, _ = ask(st, [mine, filled, waiting, fresh, theirs, theirs_blank], (1, 6), limit=1)
    assert asked == [fresh] and st.writes == [shard(1)]
    assert as_rows(st.files[shard(1)]) == as_rows(frame(*old, row(fresh, "26110", "Y", "12")))
    # 빈 줄을 다시 물어 채우면 그 회사의 줄만 그 자리에서 채워지고 나머지는 그대로
    st.writes.clear()
    _, asked, _ = ask(st, [mine, filled, waiting, fresh, theirs, theirs_blank], (1, 6))
    assert asked == [waiting] and st.writes == [shard(1), "kr/corp/1-retry.json"]
    want = [r if r["code"] != waiting else row(waiting, "26110", "Y", "12") for r in old]
    assert as_rows(st.files[shard(1)]) == as_rows(frame(*want, row(fresh, "26110", "Y", "12")))


def test_corp_table_refill_updates_last_duplicate_row():
    a, = in_shard(1, 1)
    st = SavingStore({shard(1): frame(row(a, "A"), row(a))})                              # 한 파일에 두 줄: 합친 표는 마지막 줄(빈 줄)을 본다
    _, asked, _ = ask(st, [a], (1, 6))
    assert asked == [a] and as_rows(st.files[shard(1)]) == as_rows(frame(row(a, "A"), row(a, "26110", "Y", "12")))
    assert one(st, a)["induty_code"] == "26110"


@pytest.mark.parametrize("name", [shard(1), shard(3), ROOT])
def test_corp_table_read_error_stops_before_fetch_and_write(name):
    a, b = in_shard(1, 2)
    st, asked = SavingStore({shard(1): frame(row(a))}, fail=[name]), []
    with pytest.raises(RuntimeError):
        FB.corp_table(lambda *x, **k: asked.append(x), st, "가짜키", {a: "1", b: "2"}, 5, log=lambda s: None, sleep=lambda s: None, shard=(1, 6))
    assert asked == [] and st.writes == []


def test_corp_table_missing_files_are_not_errors():
    a, = in_shard(1, 1)
    for files in ({}, {shard(1): frame(), shard(2): pd.DataFrame()}):
        st = SavingStore(files)
        res, asked, _ = ask(st, [a], (1, 6))
        assert asked == [a] and res["total"] == 1 and st.writes == [shard(1)] and list(st.files[shard(1)]["code"]) == [a]


def test_corp_table_rejects_shard_outside_merged_files():
    st, asked = SavingStore(), []
    with pytest.raises(ValueError):
        FB.corp_table(lambda *x, **k: asked.append(x), st, "가짜키", {c: c for c in FAKE}, 5, log=lambda s: None, sleep=lambda s: None, shard=(8, 9))
    assert asked == [] and st.writes == []


def test_corp_table_counts_only_assigned_companies():
    mine, blank, new, new_none, later = in_shard(1, 5)
    theirs = in_shard(2, 10)
    st = SavingStore({shard(1): frame(*[row(c, "C") for c in theirs], row(blank)), shard(3): frame(row(mine, "A"))})
    codes = [mine, blank, new, new_none, later, *theirs]
    res, asked, logs = ask(st, codes, (1, 6), limit=2, none=[new_none])
    assert asked == [new, new_none]
    assert res["total"] == 4 and res["with_sector"] == 2                               # 다른 파일에 있는 회사·개황 없는 줄도 '받아 둔 회사', 남의 조각 줄 10개는 세지 않음
    assert logs[0] == "회사 개황: 이번에 2곳(새 회사 2곳) · 누적 4/5곳 · 업종 코드 있는 곳 2 · 실패 0"
    res, asked, logs = ask(st, codes, (1, 6), none=[new_none])
    assert asked == [later, blank, new_none] and res["done"] == 3 and res["total"] == 5 and res["with_sector"] == 4
    assert logs[0] == "회사 개황: 이번에 3곳(새 회사 1곳) · 누적 5/5곳 · 업종 코드 있는 곳 4 · 실패 0"   # 빈 줄 다시 묻기 응답 2곳은 새 회사가 아니다
    assert not any(c in s for s in logs for c in codes)                                # 종목 코드는 로그에 없다


# ------------------------------------------------------------------ main 로그
def run_main(monkeypatch, capsys, store, *, stopped=False, companies="5"):
    calls, real = [], FB.corp_overlap
    monkeypatch.setattr("sys.argv", ["fund_backfill", "--reports", "0", "--companies", companies, "--shard", "1/6"])
    monkeypatch.setattr(FB, "requests_fetch", lambda: None)
    monkeypatch.setattr(FB, "R2", lambda: store)
    monkeypatch.setattr(FB, "configured", lambda: True)
    monkeypatch.setattr(FB.D, "corp_codes", lambda fetch, key: {"000001": "00000001", "000002": "00000002"})
    monkeypatch.setattr(FB, "corp_overlap", lambda s: calls.append("overlap") or real(s))
    monkeypatch.setattr(FB, "corp_table", lambda *a, **k: calls.append("corp") or {"done": 1, "stopped": stopped})
    monkeypatch.setenv("GITHUB_WORKFLOW", "kr-fund-backfill")
    monkeypatch.setenv("OPENDART_KEY", "가짜키")
    return FB.main(), calls, capsys.readouterr().out


def test_main_logs_counts_only(monkeypatch, capsys):
    st = Store({shard(0): frame(row("000001", "A"), row("000002", "A")), shard(1): frame(row("000001"), row("000002", "B"))})
    code, calls, out = run_main(monkeypatch, capsys, st)
    assert code == 0 and calls == ["overlap", "corp"] and st.writes == []
    lines = [x for x in out.splitlines() if "겹침 점검" in x]
    assert lines == ["회사 개황 겹침 점검: 여러 파일에 있는 회사 2곳 · 값이 다른 회사 2곳 · 옛 규칙이면 빈 줄이 이긴 회사 1곳 · 옛 규칙과 업종 코드가 다른 회사 1곳"]
    assert not re.search(r"\d{6}", out)                                               # 종목 코드·고유번호 없음


@pytest.mark.parametrize("stopped,want", [(False, 0), (True, 1)])
def test_main_overlap_failure_does_not_change_exit_code(monkeypatch, capsys, stopped, want):
    code, calls, out = run_main(monkeypatch, capsys, Store(fail=[shard(2)]), stopped=stopped)
    assert code == want and calls == ["overlap", "corp"]
    assert [x for x in out.splitlines() if "겹침 점검" in x] == ["회사 개황 겹침 점검 못함(RuntimeError)"]
    assert "가짜종목A" not in out and not re.search(r"\d{6}", out)                      # 예외 글자는 찍지 않는다


def test_main_without_companies_skips_overlap(monkeypatch, capsys):
    code, calls, out = run_main(monkeypatch, capsys, Store(), companies="0")
    assert code == 0 and calls == [] and "겹침 점검" not in out
