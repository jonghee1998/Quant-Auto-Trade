"""매일 장부 네 개의 main 종료 코드: 가짜 보관소·가짜 DB·합성 시세만, 인터넷 없음. 공개 로그에 코드·신호·예외 원문이 없는지도 본다."""
from __future__ import annotations

import contextlib
import json
import pathlib

import pandas as pd
import pytest

import test_ledger16 as T16
import test_ledger_cand as TC
import test_round18 as T18
from quant import dbconn
from quant.dl import store as S
from quant.forecast import ledger10 as L10
from quant.forecast import ledger16 as L16
from quant.forecast import ledger18 as L18
from quant.forecast import ledger_cand as LC
from quant.forecast import live_guard as G
from quant.forecast import ml16 as ML
from quant.forecast import round10 as R10
from quant.forecast import run as RUN
from quant.lab import cli as CLI
from test_ledger10 import inputs

BOOKS = {"r10": L10, "cand": LC, "r16": L16, "r18": L18}
ALL = list(BOOKS)
SECRET = "TEST01 비밀 원문 2026"                                             # 가짜 예외 메시지
PICKS = {"B_SPX": "TEST01", "D2_NDX": "TEST02", "D1_HDIV": "TEST03", "E2_QUAL": "TEST04", "C1_JAN": "TEST05"}


class Store:
    def __init__(self):
        self.j, self.frames, self.blobs, self.fail_put = {}, {}, {}, False

    def get_json(self, k, default=None):
        return json.loads(json.dumps(self.j[k])) if k in self.j else default

    def put_json(self, k, v):
        if self.fail_put:
            raise OSError(SECRET)
        self.j[k] = json.loads(json.dumps(v, default=str))

    def get(self, k):
        return self.blobs.get(k)

    def get_frame(self, k):
        return self.frames.get(k)

    def put_rows(self, what, df):
        """krx_index가 남기는 모양: 날마다 줄 수 manifest + 해마다 parquet."""
        df = df.assign(date=pd.to_datetime(df["date"]))
        self.j[f"kr/{what}/manifest.json"] = {str(d.date()): int(n) for d, n in df.groupby("date").size().items()}
        for y, g in df.groupby(df["date"].dt.year):
            self.frames[f"kr/{what}/{y}.parquet"] = g.reset_index(drop=True)


@contextlib.contextmanager
def _conn(*_a, **_k):
    yield object()


def _db(monkeypatch, inp):
    """load_inputs의 DB 쪽만 합성 값으로(지수·ETF는 가짜 보관소에서 진짜 길로 읽는다)."""
    monkeypatch.setenv("DATABASE_URL", "가짜")
    monkeypatch.setattr(dbconn, "connect", _conn)
    monkeypatch.setattr(CLI, "load_prices", lambda conn: (inp.spy.to_frame("SPY"), inp.fx))
    macro = pd.DataFrame({"ref_date": inp.rate.index, "release_date": inp.rate.index + pd.Timedelta(days=30), "value": inp.rate.to_numpy()})
    monkeypatch.setattr(RUN, "load_macro", lambda conn, series: {series[0]: macro})


def _put_model(st):
    m = T16.fake_model()
    st.blobs[ML.MODEL] = json.dumps(m).encode()
    st.j[ML.MANIFEST] = {"sha256": ML.sha256(m)}


def setup(book, monkeypatch):
    """장부 하나가 어제까지 정상으로 적을 수 있는 가짜 보관소와 '오늘'."""
    st = Store()
    if book == "r10":
        inp = inputs(end="2026-12-08")
        st.put_rows("idx", inp.idx)
        st.put_rows("etf", inp.etf)
        _db(monkeypatch, inp)
        today = "2026-12-09"
    elif book == "cand":
        days = TC._days("2026-12-03", "2026-12-09")
        inp = TC._inputs(days)
        inp.rate = pd.Series(2.5, index=pd.date_range("2024-01-01", "2026-11-01", freq="MS"))
        TC._k_full(monkeypatch, days[-1])
        st.put_rows("idx", inp.idx)
        st.put_rows("etf", inp.etf)
        st.j["kr/etf_names/manifest.json"] = {n: {"date": n} for n in LC.NAMES}
        for n in LC.NAMES:
            st.j[f"kr/etf_names/{n}.json"] = {"rows": TC.NAMES.to_dict("records")}
        _db(monkeypatch, inp)
        today = "2026-12-10"
    elif book == "r16":
        px = T16.prices(end="2026-12-09")
        rows = [pd.DataFrame({"date": px.index, "code": c, "close": px[s].to_numpy(), "value": 1e6}) for s, c in T16.CODES.items()]
        k200 = pd.DataFrame({"date": px.index, "code": "069500", "close": range(len(px)), "value": 1e9})
        etf = pd.concat([*rows, k200], ignore_index=True)
        cut = pd.Timestamp("2026-12-02")
        st.put_rows("etf_all", etf[etf["date"] <= cut])
        st.put_rows("etf", etf[etf["date"] > cut])
        st.put_rows("idx", pd.DataFrame({"date": px.index, "name": "코스피 200", "close": 1.0}))
        st.j[f"{LC.ROOT}/index.json"] = {"days": [], "picks": PICKS}
        _put_model(st)
        today = "2026-12-10"
    else:
        monkeypatch.setattr(L18, "START", pd.Timestamp("2024-11-11"))
        kr = T18.synth_kr(start="2023-01-02", end="2024-11-13", seed=2)
        cut = pd.Timestamp("2024-10-31")
        st.put_rows("etf_all", kr[kr["date"] <= cut])
        st.put_rows("etf", kr[kr["date"] > cut])
        st.put_rows("idx", kr[["date"]].drop_duplicates().assign(name="코스피 200", close=1.0))
        today = "2024-11-14"
    monkeypatch.setattr(S, "configured", lambda: True)
    monkeypatch.setattr(S, "R2", lambda: st)
    monkeypatch.setattr(G, "kst_today", lambda: pd.Timestamp(today))
    return st


def day_files(st, mod):
    return sorted(k for k in st.j if k.startswith(mod.ROOT + "/") and not k.endswith("index.json"))


def numbers(x):
    if isinstance(x, dict):
        return [n for v in x.values() for n in numbers(v)]
    if isinstance(x, list):
        return [n for v in x for n in numbers(v)]
    return [x] if isinstance(x, float) and x not in (0.0, 1.0) else []


def check_log(cap, st=None, mod=None):
    """stdout·stderr에 가짜 ETF 코드·신호 이름과 값·예외 원문이 없다."""
    c = cap.readouterr()
    text = c.out + c.err
    for bad in ("TEST", "069500", "Traceback", "비밀", "parquet", "kr/", "오늘", "내일", "보유", "몫", "비중", "nav"):
        assert bad not in text, bad
    if st is not None:
        vals = [v for k in day_files(st, mod) for v in numbers(st.j[k])]
        assert vals and not any(str(v) in text for v in vals)
    return c.out


@pytest.mark.parametrize("book", ALL)
def test_main_up_to_date_returns_zero(book, monkeypatch, capsys):
    st, mod = setup(book, monkeypatch), BOOKS[book]
    assert mod.main() == 0
    check_log(capsys, st, mod)
    files = {k: st.j[k] for k in day_files(st, mod)}
    assert len(files) >= 3 and st.j[f"{mod.ROOT}/index.json"]["days"][0] == str(mod.START.date())
    assert mod.main() == 0                                                  # 다시 돌려도 0, 이미 적은 날은 그대로
    assert {k: st.j[k] for k in day_files(st, mod)} == files


@pytest.mark.parametrize("book", ALL)
def test_main_without_r2_keys_fails(book, monkeypatch, capsys):
    for k in S.ENV:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("DATABASE_URL", "가짜")
    assert BOOKS[book].main() == 1
    assert "키 없음 → 장부를 적지 못함" in capsys.readouterr().out


@pytest.mark.parametrize("book", ["r10", "cand"])
def test_main_without_database_url_fails(book, monkeypatch, capsys):
    st = setup(book, monkeypatch)
    monkeypatch.delenv("DATABASE_URL")
    assert BOOKS[book].main() == 1 and not day_files(st, BOOKS[book])
    assert "DATABASE_URL 키 없음 → 장부를 적지 못함" in check_log(capsys)


def _no_kodex(st):
    for k in [k for k in st.frames if k.startswith("kr/etf/")]:
        st.frames[k] = st.frames[k].replace({"code": {"069500": "TEST99"}})   # 해 파일은 있고 KODEX 200 줄만 없음


REFUSE = {
    "K 없음": ("r10", _no_kodex),
    "이름 목록 없음": ("cand", lambda st: st.j.pop("kr/etf_names/manifest.json")),
    "모델 없음": ("r16", lambda st: st.blobs.clear()),
    "모델 해시 다름": ("r16", lambda st: st.j.update({f"{L16.ROOT}/index.json": {"days": [], "model_sha": "다른해시"}})),
    "후보 ETF 없음": ("r16", lambda st: st.j.pop(f"{LC.ROOT}/index.json")),
    "규칙 해시 다름": ("r18", lambda st: st.j.update({f"{L18.ROOT}/index.json": {"days": [], "cell_hash": "다른규칙"}})),
}


@pytest.mark.parametrize("why", list(REFUSE))
def test_main_stops_with_one_when_record_refuses(why, monkeypatch, capsys):
    book, spoil = REFUSE[why]
    st, mod = setup(book, monkeypatch), BOOKS[book]
    spoil(st)
    assert mod.main() == 1 and not day_files(st, mod)
    assert "실패(" not in check_log(capsys)                                 # 예외가 아니라 멈춤으로 끝난 것


def test_main18_without_data_fails(monkeypatch, capsys):
    st = setup("r18", monkeypatch)
    monkeypatch.setattr(L18, "load_k", lambda store: None)
    assert L18.main() == 1 and not day_files(st, L18)
    assert "실패(" not in check_log(capsys)


def test_main18_empty_store_fails(monkeypatch, capsys):
    setup("r18", monkeypatch)
    monkeypatch.setattr(S, "R2", Store)
    assert L18.main() == 1
    assert "RuntimeError" in check_log(capsys)


@pytest.mark.parametrize("book", ALL)
def test_main_hides_exception_message(book, monkeypatch, capsys):
    setup(book, monkeypatch)

    def boom(*a, **k):
        raise KeyError("TEST01")
    monkeypatch.setattr(BOOKS[book], "record", boom)
    assert BOOKS[book].main() == 1
    assert "KeyError" in check_log(capsys)


@pytest.mark.parametrize("book", ALL)
def test_main_store_write_error_fails(book, monkeypatch, capsys):
    st = setup(book, monkeypatch)
    st.fail_put = True
    assert BOOKS[book].main() == 1
    assert "OSError" in check_log(capsys)


@pytest.mark.parametrize("book", ["r10", "cand"])
def test_main_db_error_fails(book, monkeypatch, capsys):
    setup(book, monkeypatch)

    def boom(*a, **k):
        raise dbconn.DbConnectError(SECRET)
    monkeypatch.setattr(dbconn, "connect", boom)
    assert BOOKS[book].main() == 1
    assert "DbConnectError" in check_log(capsys)


LOADERS = [("r10", "idx"), ("r10", "etf"), ("cand", "idx"), ("cand", "etf"),
           ("r16", "idx"), ("r16", "etf"), ("r16", "etf_all"), ("r18", "idx"), ("r18", "etf"), ("r18", "etf_all")]


def _drop_year(st, what):
    del st.frames[max(k for k in st.frames if k.startswith(f"kr/{what}/"))]


@pytest.mark.parametrize("book,what", LOADERS)
def test_loaders_raise_when_year_file_missing(book, what, monkeypatch):
    st = setup(book, monkeypatch)
    load = {"r16": lambda: L16.load_prices(st), "r18": lambda: L18.load_k(st)}.get(book, lambda: R10.load_inputs(object(), st))
    load()                                                                  # 다 있으면 읽힌다
    _drop_year(st, what)
    with pytest.raises(RuntimeError):
        load()


@pytest.mark.parametrize("book,what", LOADERS)
def test_main_fails_when_year_file_missing(book, what, monkeypatch, capsys):
    st = setup(book, monkeypatch)
    _drop_year(st, what)
    assert BOOKS[book].main() == 1 and not day_files(st, BOOKS[book])
    out = check_log(capsys)
    assert "RuntimeError" in out and "2026" not in out and "2024" not in out and what not in out


def test_main_catching_up_fails_until_caught_up(monkeypatch):
    """한 번에 적는 날 수에 걸려 아직 5거래일 넘게 밀려 있으면 1, 다 따라잡은 실행은 0."""
    st = setup("r18", monkeypatch)
    monkeypatch.setattr(L18, "START", pd.Timestamp("2024-11-04"))           # 11-04~11-13, 거래일 8일
    monkeypatch.setattr(L18, "MAX_CATCHUP", 1)
    assert [L18.main() for _ in range(4)] == [1, 1, 0, 0]                   # 밀린 날 7·6·5·4
    assert len(day_files(st, L18)) == 4


def _today(monkeypatch, day):
    monkeypatch.setattr(G, "kst_today", lambda: pd.Timestamp(day))


# 장부 → (밀린 거래일이 5인 오늘, 6인 오늘). 자료 끝은 r10 2026-12-08, cand·r16 2026-12-09, r18 2024-11-13
BEHIND_DAYS = {"r10": ("2026-12-16", "2026-12-17"), "cand": ("2026-12-17", "2026-12-18"),
               "r16": ("2026-12-17", "2026-12-18"), "r18": ("2024-11-21", "2024-11-22")}


@pytest.mark.parametrize("book", ALL)
def test_main_fails_when_data_stops_for_six_sessions(book, monkeypatch, capsys):
    """새 자료가 끊겨 더 적지 못하면 5거래일까지는 0, 6거래일부터 1."""
    st, mod, (five, six) = setup(book, monkeypatch), BOOKS[book], BEHIND_DAYS[book]
    _today(monkeypatch, five)
    assert mod.main() == 0
    assert "밀림" not in check_log(capsys, st, mod)
    files = day_files(st, mod)
    _today(monkeypatch, six)
    assert mod.main() == 1 and day_files(st, mod) == files
    assert "6거래일 밀림" in check_log(capsys, st, mod)


def test_main10_waiting_for_us_close_turns_into_failure(monkeypatch, capsys):
    """미국 시세가 2026-12-01에서 멈춤: 며칠의 '기다림'은 0, 그대로 오래 가면 1."""
    st = setup("r10", monkeypatch)
    inp = inputs(end="2026-12-08")
    inp.spy = inp.spy[inp.spy.index <= "2026-12-01"]
    _db(monkeypatch, inp)
    _today(monkeypatch, "2026-12-09")
    assert L10.main() == 0 and day_files(st, L10) == [f"{L10.ROOT}/2026-12-02.json"]
    assert "2026-12-03 기다림" in check_log(capsys, st, L10)
    _today(monkeypatch, "2026-12-23")
    assert L10.main() == 1 and day_files(st, L10) == [f"{L10.ROOT}/2026-12-02.json"]
    assert "14거래일 밀림" in check_log(capsys, st, L10)


def test_main_cand_pending_decision_fails_until_decided(monkeypatch, capsys):
    """12월 달말 결정에 쓰는 미국 종가가 비면 어제까지 적었어도 1(새로 적은 날이 없어도), 자료가 와서 늦게 정하면 0."""
    st = setup("cand", monkeypatch)
    days = TC._days("2026-12-03", "2027-01-08")
    TC._k_full(monkeypatch, days[-1])

    def go(upto, hole):
        inp = TC._inputs(days)
        inp.rate = pd.Series(2.5, index=pd.date_range("2024-01-01", "2026-11-01", freq="MS"))
        if hole:
            inp.spy = inp.spy.drop(pd.Timestamp("2026-11-27"))
        st.put_rows("idx", inp.idx)
        st.put_rows("etf", inp.etf[inp.etf["date"] <= pd.Timestamp(upto)])
        _db(monkeypatch, inp)
        _today(monkeypatch, pd.Timestamp(upto) + pd.Timedelta(days=1))
        return LC.main(), st.j[f"{LC.ROOT}/index.json"]["days"][-1], check_log(capsys, st, LC)

    for _ in range(2):
        code, last, out = go("2027-01-06", True)
        assert code == 1 and last == "2027-01-06" and "장부 실패: 2026-12 결정 미룸" in out and "밀림" not in out
    code, last, out = go("2027-01-08", False)
    assert code == 0 and last == "2027-01-08" and "결정 미룸" not in out


LEDGER_STEPS = ["ledger10", "ledger_cand", "ledger16", "ledger18", "ledger21"]


def test_workflow_copy_runs_every_ledger():
    text = (pathlib.Path(__file__).parent.parent / "docs/workflows/ledger.yml").read_text(encoding="utf-8")
    steps = text.split("\n      - ")[1:]

    def step(mod):
        got = [s for s in steps if any(ln.strip().endswith(f"-m quant.forecast.{mod}") for ln in s.splitlines())]
        assert len(got) == 1, mod
        return [ln.strip() for ln in got[0].splitlines()]
    for mod in LEDGER_STEPS:
        assert "if: ${{ !cancelled() }}" in step(mod), mod
    assert "if: always()" in step("ledger_health")
    head = text.split("\non:")[0]
    assert "이 복사본에만 있다" not in head
    assert "실제 .github/workflows/ledger.yml에도 같은 점검 단계가 있다(복사본은 그 기록)" in head
    assert "앞 장부나 KRX 받기가 실패해도 나머지 장부를 적기 위한" in head
