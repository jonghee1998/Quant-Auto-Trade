"""확인(한 번만) 전반: 잠그기 전에 자료 빈 날·잘린 달력·한국 원본 구멍을 자료 대기로 거르기(규칙 8 (24)).
합성 값·가짜 저장소·가짜 연결만 — 인터넷·DB 없음."""
import datetime as dt
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from quant import market_calendar as MC
from quant.lab.track import run as TR
from quant.lab.track import spec as SP
from tests import test_track_conn as TRC
from tests import test_track_run as TRN
from tests import test_track_run2 as TR2

ROOT = Path(__file__).resolve().parent.parent
BOWL, ETF = TRN.BOWL, TRN.ETF
SID = "TK_RULE_1"
OOS, WAIT_KEY, GATES = f"lab/track/{SID}/oos.json", f"lab/track/{SID}/oos_wait.json", "lab/track/gates.json"
KA, KB = "가짜한국A", "가짜한국B"                        # 한국 열 이름 — 공개 산출물(log·md·json)에 나오면 안 된다


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.delenv("TK_RERUN", raising=False)
    monkeypatch.setattr(SP, "REGISTRY", {})


def us_frame(start, end):
    """미국 거래일(2000년부터는 실제 거래일 달력)만 있는 합성 표(그릇·ETF·SPY)."""
    rets, fx, div = TRN.synth(start, end, bowl_drift=0.0010, with_etf=True)
    first = max(pd.Timestamp(start), pd.Timestamp("2000-01-01")).date()
    ses = set(MC.us_sessions(first, pd.Timestamp(end).date()))
    keep = [d.year < 2000 or d.date() in ses for d in rets.index]
    return rets[keep], fx[keep], div[keep]


def cut(frame, mask):
    return tuple(x[mask(x.index)] for x in frame)


def poke(frame, col, day, value=np.nan):
    """frame의 수익표 한 칸만 바꾼 새 표."""
    rets = frame[0].copy()
    rets.loc[pd.Timestamp(day), col] = value
    return rets, *frame[1:]


def dropped(x, a, b):
    """날짜 a~b(양 끝 포함) 줄을 뺀 표."""
    return x[(x.index < a) | (x.index > b)]


def kr_tab(start="2021-06-01", end="2025-06-30", cols=(KA,), drop=()):
    idx = pd.bdate_range(start, end)
    t = pd.DataFrame({c: np.random.default_rng(5 + i).normal(0.0012, 0.009, len(idx)) for i, c in enumerate(cols)}, index=idx)
    for a, b in drop:
        t = dropped(t, a, b)
    return t


def loader(kr):
    return lambda c, s: (kr, pd.DataFrame(0.0, index=kr.index, columns=kr.columns), [])


class Oos:
    """확인 한 번을 돌리는 가짜 세계."""

    def __init__(self, monkeypatch, out, frame=None, **kw):
        self.mp, self.out = monkeypatch, out
        self.conn, self.store, self.logs = TRN.FakeConn(), TRN.FakeStore(disc=TRN.prom_json()), []
        spec = TRN.register(monkeypatch, TRN.oos_spec(**kw))
        self.calls = TRN.calls_counter(monkeypatch, spec)
        self.load(frame or TRN.oos_frame())

    def load(self, frame):
        TRN.patch_load(self.mp, frame)

    def go(self):
        return TR.run(self.conn, self.store, [SID], "oos", "t", self.out, self.logs.append)

    def md(self):
        return (self.out / f"track-{SID}-oos.md").read_text(encoding="utf-8")

    def public(self):
        return "\n".join([*self.logs, *(p.read_text(encoding="utf-8") for p in self.out.glob("track-*"))])

    def assert_waits(self, *words):
        """TK_RERUN이 없을 때와 있을 때 모두 자료 대기: 잠금·장부 0줄, 점수 호출 0회, oos.json 없음."""
        for reason in (None, "가짜 이유"):
            if reason:
                self.mp.setenv("TK_RERUN", reason)
            assert self.go() == 0
            assert self.conn.rows == [] and self.calls["n"] == 0 and OOS not in self.store.puts
            md = self.md()
            assert "자료 대기" in md and all(w in md for w in words), md
            js = (self.out / f"track-{SID}-oos.json").read_text(encoding="utf-8")
            assert '"status": "자료 대기"' in js and all(w in js for w in words)
            TRC.assert_clean(self.logs)
        self.mp.delenv("TK_RERUN")

    def assert_ran(self, periods):
        assert self.go() == 0
        assert self.conn.locks() == [f"{SID}_OOS_LOCK"] and self.calls["n"] > 0 and OOS in self.store.puts
        assert sorted(r["period"] for r in self.conn.results()) == sorted(periods)
        assert all(r["metrics"]["error"] is None for r in self.conn.results())


# ---------------------------------------------------------------- 순수 함수

def test_data_gaps_table():
    """첫 시작 해 2022, 보는 기간 2022-01-01~2024-12-31(표는 2021-11~2025-06)."""
    idx = pd.bdate_range("2021-11-01", "2025-06-30")
    base = pd.DataFrame({"SPX": 0.001, BOWL: 0.002}, index=idx)
    cols = {"SPX": "SPY", BOWL: ETF}

    def gaps(col, days, value=np.nan):
        t = base.copy()
        t.loc[days, col] = value
        return TR.data_gaps(t, cols, 2022, "oos_us")
    mid = pd.Timestamp("2023-05-10")
    inside = idx[(idx >= "2022-01-01") & (idx <= "2024-12-31")]
    assert TR.data_gaps(base, cols, 2022, "oos_us") == []
    assert gaps("SPX", mid) == ["SPY(빈 날 1일)"]
    n = int(((idx >= "2022-01-01") & (idx < "2022-01-15")).sum())
    assert gaps("SPX", idx < "2022-01-15") == [f"SPY(빈 날 {n}일)"] and n == 10          # SPX는 앞쪽 빈 날도 셈
    assert gaps(BOWL, idx < "2023-03-01") == []                                              # 상장 전
    assert gaps(BOWL, mid) == [f"{ETF}(빈 날 1일)"]
    assert gaps(BOWL, inside[-5:]) == [f"{ETF}(빈 날 5일)"]
    assert gaps(BOWL, idx >= inside[-5]) == [f"{ETF}(빈 날 5일)"]                            # 기간 뒤 빈 날은 세지 않음
    for v in (np.inf, -np.inf):
        assert gaps(BOWL, mid, v) == [f"{ETF}(빈 날 1일)"] and gaps("SPX", mid, v) == ["SPY(빈 날 1일)"]
    assert gaps(BOWL, idx) == [f"{ETF}(값 없음)"] and gaps("SPX", idx) == ["SPY(값 없음)"]
    assert TR.data_gaps(base[["SPX"]], cols, 2022, "oos_us") == [f"{ETF}(값 없음)"]
    assert gaps("SPX", idx < "2022-01-01") == [] and gaps("SPX", idx > "2024-12-31") == [] and gaps(BOWL, idx > "2024-12-31") == []
    first_day = pd.Timestamp("2021-11-01")                                                   # 표의 첫 값 뒤, 기간 앞의 구멍은 보지 않음
    assert gaps(BOWL, (idx > first_day) & (idx < "2022-01-01")) == []
    assert gaps(BOWL, (idx > first_day) & (idx < "2022-01-05")) == [f"{ETF}(빈 날 2일)"]      # 상장은 됐는데 기간 앞에서부터 빔
    assert gaps(BOWL, [mid, inside[-1]]) == [f"{ETF}(빈 날 2일)"]
    assert TR.data_gaps(base[base.index < "2022-01-01"], cols, 2022, "oos_us") == ["구간 날짜 없음"]
    both = base.copy()
    both.loc[mid] = np.nan
    assert TR.data_gaps(both, cols, 2022, "oos_us") == ["SPY(빈 날 1일)", f"{ETF}(빈 날 1일)"]


TRUNCATED = {                                          # 이름: (첫 시작 해, 표를 자르는 함수, 잘린 구간 수)
    "끝이 12월 초": (2022, lambda i: i <= "2024-12-06", 1),
    "중간 달이 빔": (2022, lambda i: (i < "2023-05-01") | (i > "2023-05-31"), 1),
    "1월 둘째 주부터": (2022, lambda i: (i < "2022-01-01") | (i >= "2022-01-10"), 1),
    "두 해 중 하나만": (2021, lambda i: (i < "2021-01-01") | (i >= "2021-01-11"), 1),
}


def test_window_gaps_table():
    idx = us_frame("2020-11-02", "2024-12-31")[0].index
    for stage in ("oos_us", "oos_kr"):
        for first in (2021, 2022):
            assert TR.window_gaps(idx, first, stage) == [], stage
        for name, (first, mask, k) in TRUNCATED.items():
            assert TR.window_gaps(idx[mask(idx)], first, stage) == [f"구간 {k}개 잘림(날짜 모자람)"], name
        both = (idx < "2023-05-01") | (idx > "2023-05-31")
        assert TR.window_gaps(idx[both], 2021, stage) == ["구간 2개 잘림(날짜 모자람)"]
        assert TR.window_gaps(idx[:0], 2021, stage) == ["구간 2개 잘림(날짜 모자람)"]
    # 미국 달력은 하루만 모자라도 잘림(장부와 같은 규칙), 한국 판은 12월 마지막 주까지면 됨
    assert TR.window_gaps(idx[:-1], 2022, "oos_us") == ["구간 1개 잘림(날짜 모자람)"] and TR.window_gaps(idx[:-1], 2022, "oos_kr") == []


def test_no_start_years_checks_nothing():
    rets = TRN.oos_frame()[0]
    assert TR.data_gaps(rets * np.nan, {"SPX": "SPY", "없는열": "없는열"}, 2023, "oos_us") == []
    assert TR.window_gaps(rets.index[:3], 2023, "oos_us") == [] and TR.kr_raw_gaps(rets.iloc[:3], 2023) == []


def test_kr_raw_gaps_table():
    """첫 시작 해 2022: S = 2022-01-01, E = 2024-12-31."""
    def g(**kw):
        return TR.kr_raw_gaps(kr_tab(**kw), 2022)
    late, hole, end = (f"{KA}(한국 자료 {w})" for w in ("시작 늦음", "중간 구멍", "끝 잘림"))
    assert g() == []
    assert g(drop=[("2023-05-01", "2023-05-31")]) == [hole] and g(drop=[("2023-01-01", "2023-12-31")]) == [hole]
    assert g(start="2022-03-01") == [late] and g(end="2024-11-29") == [end]
    assert g(drop=[("2024-01-01", "2024-12-31")]) == [hole]                                  # q가 E 뒤(2025-01)
    assert g(drop=[("2021-11-01", "2022-02-28")]) == [hole]                                  # p가 S 앞, q가 S 뒤
    assert g(drop=[("2021-08-01", "2021-09-30")]) == [] and g(drop=[("2025-01-01", "2025-03-31")]) == []      # 구간과 겹치지 않음
    assert g(start="2022-03-01", end="2024-11-29", drop=[("2023-05-01", "2023-05-31")]) == [f"{KA}(한국 자료 시작 늦음·중간 구멍·끝 잘림)"]
    # 경계: 하루 한 줄짜리 표에서 간격 14일은 통과·15일은 구멍, 첫 날 1/1은 통과·1/2는 늦음, 끝 12/24는 통과·12/23은 잘림
    days = pd.date_range("2022-01-01", "2024-12-24")
    daily = pd.DataFrame({KA: 0.001}, index=days)
    assert TR.kr_raw_gaps(daily, 2022) == []
    assert TR.kr_raw_gaps(dropped(daily, "2023-05-02", "2023-05-14"), 2022) == [] and TR.kr_raw_gaps(dropped(daily, "2023-05-02", "2023-05-15"), 2022) == [hole]
    assert TR.kr_raw_gaps(daily.iloc[1:], 2022) == [late] and TR.kr_raw_gaps(daily.iloc[:-1], 2022) == [end]
    # 간격이 S·E에 딱 닿기만 하면 겹치지 않음
    ext = pd.DataFrame({KA: 0.001}, index=pd.date_range("2021-01-01", "2025-06-30"))
    assert TR.kr_raw_gaps(dropped(ext, "2021-06-01", "2021-12-31"), 2022) == [] and TR.kr_raw_gaps(dropped(ext, "2021-06-01", "2022-01-01"), 2022) == [hole]
    assert TR.kr_raw_gaps(dropped(ext, "2025-01-01", "2025-05-31"), 2022) == [] and TR.kr_raw_gaps(dropped(ext, "2024-12-31", "2025-05-31"), 2022) == [hole]
    # NaN·inf는 값이 있는 날이 아님, 날짜 순서가 뒤섞여도 같음, 값이 하나도 없는 열
    for v in (np.nan, np.inf):
        t = kr_tab()
        t.loc["2023-05-01":"2023-05-31", KA] = v
        assert TR.kr_raw_gaps(t, 2022) == [hole] and TR.kr_raw_gaps(t.iloc[::-1], 2022) == [hole]
    assert TR.kr_raw_gaps(kr_tab().iloc[::-1], 2022) == []
    assert TR.kr_raw_gaps(kr_tab() * np.nan, 2022) == [f"{KA}(한국 자료 값 없음)"]
    # 같은 날짜가 두 번이면 align_kr_returns처럼 마지막 줄만 본다
    may = kr_tab().loc["2023-05-01":"2023-05-31"]
    assert TR.kr_raw_gaps(pd.concat([kr_tab(), may * np.nan]).sort_index(kind="stable"), 2022) == [hole]
    # 걸린 열마다 한 항목
    two = kr_tab(cols=(KA, KB))
    two.loc["2023-05-01":"2023-05-31", KB] = np.nan
    assert TR.kr_raw_gaps(two, 2022) == [f"{KB}(한국 자료 중간 구멍)"]
    two.loc["2023-05-01":"2023-05-31", KA] = np.nan
    assert TR.kr_raw_gaps(two, 2022) == [hole, f"{KB}(한국 자료 중간 구멍)"]


# ---------------------------------------------------------------- 확인 실행: 미국

@pytest.mark.parametrize("name", list(TRUNCATED))
def test_oos_truncated_calendar_waits_before_lock(monkeypatch, tmp_path, name):
    first, mask, k = TRUNCATED[name]
    full = us_frame("2020-11-02", "2024-12-31")
    Oos(monkeypatch, tmp_path, cut(full, mask), first_year=first).assert_waits(f"구간 {k}개 잘림(날짜 모자람)")
    Oos(monkeypatch, tmp_path, full, first_year=first).assert_ran(["oos_us", "oos_us"])       # 자르지 않은 같은 자료는 돈다


def test_oos_empty_day_waits_before_lock(monkeypatch, tmp_path):
    day, f = "2023-05-10", TRN.oos_frame()
    for frame, word, others in ((poke(f, "SPY", day), "SPY(빈 날 1일)", (ETF, BOWL)), (poke(f, ETF, day), f"{ETF}(빈 날 1일)", ("SPY", BOWL)),
                                (poke(f, BOWL, day), f"{BOWL}(빈 날 1일)", ("SPY", ETF)), (poke(f, "SPX", day), "SPX(빈 날 1일)", ("SPY", ETF)),
                                (poke(f, ETF, day, np.inf), f"{ETF}(빈 날 1일)", ("SPY", BOWL)),
                                ((f[0].drop(columns=[ETF]), *f[1:]), "ETF 표(값 없음)", ("SPY", BOWL))):
        o = Oos(monkeypatch, tmp_path, frame)
        o.assert_waits(word)
        assert not any(x in o.md() for x in others)                                          # 멀쩡한 열은 적지 않음
        assert WAIT_KEY not in o.store.puts and "한국" not in o.public()


def test_wait_then_filled_data_runs(monkeypatch, tmp_path):
    o = Oos(monkeypatch, tmp_path, poke(TRN.oos_frame(), "SPY", "2023-05-10"))
    o.assert_waits("SPY")
    o.load(TRN.oos_frame())                                                                  # 잠기지 않았으므로 자료를 채우고 그대로 다시(TK_RERUN 없이)
    o.assert_ran(["oos_us", "oos_us"])


def test_oos_listing_mid_window_still_runs(monkeypatch, tmp_path):
    Oos(monkeypatch, tmp_path, TR2.listing_frame()).assert_ran(["oos_us", "oos_us"])
    Oos(monkeypatch, tmp_path, TR2.listing_frame("2023-07-03")).assert_ran(["oos_us", "oos_us"])


# ---------------------------------------------------------------- 확인 실행: 한국

def assert_kr_waits(o, n, *names):
    """공개 산출물에는 건수만, 이름은 oos_wait.json에만."""
    o.assert_waits(f"한국 자료 {n}개")
    pub = o.public()
    assert KA not in pub and KB not in pub and any(f"한국 자료 {n}개" in s for s in o.logs)
    kept = o.store.puts[WAIT_KEY]["kr_missing"]
    assert len(kept) == n and all(any(w in k for k in kept) for w in names), kept


def test_oos_korea_cut_end_waits_and_hides_name(monkeypatch, tmp_path):
    assert_kr_waits(Oos(monkeypatch, tmp_path, korea=True, kr_load=loader(kr_tab(end="2024-10-31"))), 1, f"{KA}(한국 자료 끝 잘림)")
    # 12월 24일 뒤에 끊기면 원본 점검은 지나지만, 미국 달력에 맞춘 표의 끝 2거래일이 비어 걸린다
    assert_kr_waits(Oos(monkeypatch, tmp_path, korea=True, kr_load=loader(kr_tab(end="2024-12-27"))), 1, f"{KA}(빈 날 2일)")


def test_oos_korea_unreadable_waits(monkeypatch, tmp_path):
    assert_kr_waits(Oos(monkeypatch, tmp_path, korea=True, kr_load=lambda c, s: (None, None, [KA])), 1, KA)
    assert_kr_waits(Oos(monkeypatch, tmp_path, korea=True, kr_load=lambda c, s: (None, None, [KA, KB])), 2, KA, KB)


def test_korea_raw_check_failure_is_wait(monkeypatch, tmp_path):
    good = kr_tab()
    nat = good.copy()
    nat.index = pd.DatetimeIndex([*good.index[:-1], pd.NaT])
    for bad in (good.reset_index(drop=True), nat):
        assert_kr_waits(Oos(monkeypatch, tmp_path, korea=True, kr_load=lambda c, s, t=bad: (t, t, [])), 1, "한국 자료 점검 실패(")


HOLES = {
    "한 달": dict(drop=[("2023-05-01", "2023-05-31")]),
    "한 해": dict(drop=[("2023-01-01", "2023-12-31")]),
    "늦은 시작": dict(start="2022-03-01"),
}


@pytest.mark.parametrize("name", list(HOLES))
def test_oos_korea_raw_holes_wait(monkeypatch, tmp_path, name):
    assert_kr_waits(Oos(monkeypatch, tmp_path, korea=True, kr_load=loader(kr_tab(**HOLES[name]))), 1, KA)
    two = kr_tab(cols=(KA, KB))
    two[KB] = kr_tab(**HOLES[name])[KA].reindex(two.index)                                   # 두 열 중 하나만 구멍
    o = Oos(monkeypatch, tmp_path, korea=True, kr_load=loader(two))
    assert_kr_waits(o, 1, KB)
    assert not any(KA in k for k in o.store.puts[WAIT_KEY]["kr_missing"])


BOUNDARY = {                                          # p는 구간 안·q는 E 뒤 / p는 S 앞·q는 S 뒤
    "마지막 구간 해가 통째로 빔": dict(drop=[("2024-01-01", "2024-12-31")]),
    "첫 시작 해 앞뒤 두 달": dict(drop=[("2021-11-01", "2022-02-28")]),
}


@pytest.mark.parametrize("name", list(BOUNDARY))
def test_oos_korea_boundary_holes_wait(monkeypatch, tmp_path, name):
    load = loader(kr_tab(**BOUNDARY[name]))
    assert_kr_waits(Oos(monkeypatch, tmp_path, korea=True, kr_load=load), 1, f"{KA}(한국 자료 중간 구멍)")
    t = gate(monkeypatch, tmp_path, TRN.oos_frame(), korea=True, kr_load=load, first_year=2022)[0]
    assert t["oos_data"] == {"us": [], "kr": 1} and t["kr_ok"] is False


def test_korea_gap_outside_period_runs(monkeypatch, tmp_path):
    for drop in ([("2021-08-01", "2021-09-30")], [("2025-01-01", "2025-04-30")]):
        Oos(monkeypatch, tmp_path, korea=True, kr_load=loader(kr_tab(drop=drop))).assert_ran(["oos_us", "oos_us", "oos_kr"])


def test_oos_korea_weekly_sessions_still_run(monkeypatch, tmp_path):
    kr, _ = TRN.kr_frames((KA,))
    kr = pd.concat([kr.iloc[5::7], kr.iloc[[-1]]])                                           # 7거래일마다만 열림 + 마지막 날
    assert max(np.diff(kr.index)) <= np.timedelta64(14, "D")
    o = Oos(monkeypatch, tmp_path, korea=True, kr_load=loader(kr), etf_map=None, etf_tickers=[])
    o.assert_ran(["oos_us", "oos_kr"])                                                       # ETF 대응 없는 스펙: 미국 그릇·한국 한 줄씩


def test_oos_truncated_calendar_counts_korea_too(monkeypatch, tmp_path):
    o = Oos(monkeypatch, tmp_path, cut(TRN.oos_frame(), lambda i: i <= "2024-12-06"), korea=True, kr_load=loader(kr_tab()))
    o.assert_waits("구간 1개 잘림(날짜 모자람)", "한국 자료 1개")
    assert o.store.puts[WAIT_KEY]["kr_missing"] == ["구간 1개 잘림(날짜 모자람)"]


# ---------------------------------------------------------------- 관문 미리 보고

def gate(monkeypatch, out, frame, **kw):
    """→ (gates.json의 이 테스트, 종료 코드, log, md)."""
    k = dict(score=TR2.clean_score, gated=True, first_year=1997)
    k.update(kw)
    TRN.register(monkeypatch, TRN.oos_spec(**k))
    TRN.patch_load(monkeypatch, frame)
    conn, store, logs = TRN.FakeConn(), TR2.Store2(), []
    rc = TR.run(conn, store, ["TK_GATES"], "disc", "t", out, logs.append)
    assert conn.rows == [] and rc == 0
    pub = "\n".join([*logs, *(p.read_text(encoding="utf-8") for p in out.glob("track-gates*"))])
    assert KA not in pub and KB not in pub
    return store.puts[GATES]["tests"][SID], logs, (out / "track-gates.md").read_text(encoding="utf-8")


def test_gates_preview_us_gaps_without_blocking(monkeypatch, tmp_path):
    full = us_frame("1996-12-02", "2024-12-31")
    t, logs, md = gate(monkeypatch, tmp_path, full)
    assert t["pass"] is True and t["oos_data"] == {"us": [], "kr": 0}
    assert not any("확인 때 자료 대기" in s for s in [*logs, md])
    for frame, want in ((poke(full, "SPY", "2010-05-10"), "SPY(빈 날 1일)"), (cut(full, lambda i: i <= "2024-12-06"), "구간 1개 잘림(날짜 모자람)"),
                        ((full[0].drop(columns=[ETF]), *full[1:]), "ETF 표(값 없음)")):
        t, logs, md = gate(monkeypatch, tmp_path, frame)
        assert t["oos_data"] == {"us": [want], "kr": 0}
        assert t["pass"] is True and t["reasons"] == []                                      # 탐색을 막지 않음
        for text in (*logs, md):
            assert f"확인 때 자료 대기: {want}" in text


def test_gates_preview_korea_count(monkeypatch, tmp_path):
    full = us_frame("1996-12-02", "2024-12-31")
    long = dict(start="2001-06-01")
    cases = ((loader(kr_tab(**long)), 0), (lambda c, s: (None, None, [KA, KB]), 2), (loader(kr_tab(**long, drop=[("2010-01-01", "2010-12-31")])), 1),
             (loader(kr_tab(**long, end="2024-12-27")), 1), (None, 1))
    for load, n in cases:
        t, logs, md = gate(monkeypatch, tmp_path, full, korea=True, kr_load=load)
        assert t["oos_data"] == {"us": [], "kr": n} and t["pass"] is True and t["reasons"] == []
        for text in (*logs, md):
            assert (f"확인 때 자료 대기: 한국 자료 {n}개" in text) is (n > 0)
    t, logs, md = gate(monkeypatch, tmp_path, poke(full, ETF, "2010-05-10"), korea=True, kr_load=None)
    assert f"확인 때 자료 대기: {ETF}(빈 날 1일), 한국 자료 1개" in md and t["oos_data"]["kr"] == 1


# ---------------------------------------------------------------- 문서

def test_docs_describe_oos_guard():
    lines = (ROOT / "docs" / "LAB.md").read_text(encoding="utf-8").splitlines()
    new = [x for x in lines if x.lstrip().startswith("- (24)")]
    old = [x for x in lines if x.lstrip().startswith("- (22)")]
    assert len(new) == 1 and len(old) == 1
    assert len(new[0]) - len(new[0].lstrip()) == len(old[0]) - len(old[0].lstrip()) == 3
    text = (ROOT / "docs" / "LAB_RUN.md").read_text(encoding="utf-8")
    assert "자료 대기" in text and "oos_data" in text and "확인이 자료 대기로 끝났을 때" in text
