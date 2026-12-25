"""추세선 돌파 자료 읽기(Fable 설계 #808 Step 1): 저장소 이름·못 읽음 목록·지수 편입·배당률·한국 후보. 가짜 저장소·연결만, 인터넷·DB 없음."""
import dataclasses
import re
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from bohelp import (KR_IDX, KR_US_IDX, LOAD_IDX, US_IDX, Bars, Conn, D, common, kr_long, kr_raw, kr_store, shiller_of, us_raw, us_store)

from quant.dl import members as M
from quant.kr import panel as P
from quant.lab.track import bodata as BD
from quant.lab.track import breakout as BO
from quant.lab.track import kr as KR
from quant.lab.track import rules as R

MARKETS = pytest.mark.parametrize("market", ["us", "kr"])
SYMS = ("TEST01", "TEST02", "TEST03")


def load_us(tweak=None, conn=None, n=3):
    return BD.load(conn or Conn(), us_store(tweak=tweak), "us", sample_n=n)


@pytest.fixture(scope="module")
def us():
    st, conn = us_store(), Conn()
    pack, bad = BD.load(conn, st, "us", sample_n=3)
    assert bad == []
    return pack, st, conn


# ---------------------------------------------------------------- 정상 읽기

def test_us_load_reads_plain_names(us):
    pack, st, _ = us
    assert {"members.csv", "manifest.json", *(f"prices/{t}.parquet" for t in SYMS)} <= set(st.asked)
    assert not [n for n in st.asked if n.startswith("dl/")]                                # 'dl/'은 R2 클래스가 붙인다
    assert sorted(pack.codes) == sorted(SYMS) and pack.cols == [f"US_{t}" for t in pack.codes]
    assert pack.cal[0] >= D("2000-01-01") and pack.cal[-1] == D("2022-12-30") and list(pack.rets.columns) == ["SPX", *pack.cols] == list(pack.div.columns)
    assert pack.spx_open.iloc[-1] == pytest.approx(0.999) and (pack.fx == 1000.0).all() and pack.div["SPX"].iloc[-1] > 0
    assert pack.kind_of("SPX") == "spx" and {pack.kind_of(c) for c in pack.cols} == {"us_stock"}
    assert pack.counts["표본"] == 3 and pack.counts["시세 없음"] == 0


def test_rows_zero_is_counted_only():
    def tw(st):
        st.jsons["manifest.json"]["TEST02"] = {"first": None, "last": None, "rows": 0, "error": "가짜"}
        del st.frames["prices/TEST02.parquet"]
    st = us_store(tweak=tw)
    pack, bad = BD.load(Conn(), st, "us", sample_n=3)
    assert bad == [] and pack.codes == ["TEST01", "TEST03"] and pack.counts["시세 없음"] == 1
    assert "prices/TEST02.parquet" not in st.asked


def test_shuffled_and_duplicate_rows_same_pack(us):
    def tw(st):
        f = st.frames["prices/TEST01.parquet"]
        wrong = f.iloc[100:110].assign(close=1.0, high=1.0, low=1.0, open=1.0)               # 같은 날짜의 앞선 틀린 줄 → 마지막 줄이 이긴다
        rest = f.sample(frac=1.0, random_state=1)
        st.frames["prices/TEST01.parquet"] = pd.concat([wrong, rest], ignore_index=True)
    pack, bad = load_us(tw)
    assert bad == []
    x = pack.raw["px"]["TEST01"]
    assert x.index.is_monotonic_increasing and x.index.is_unique
    for k in ("o", "h", "l", "c", "turn", "traded", "live", "cand"):
        np.testing.assert_array_equal(getattr(pack, k), getattr(us[0], k))
    pd.testing.assert_frame_equal(pack.rets, us[0].rets)


def test_data_version_follows_content(us):
    base = us[0].dv
    assert re.search(r"members:[0-9a-f]{8}\|manifest:[0-9a-f]{8}$", base) and load_us()[0].dv == base
    assert re.search(r"\|shiller:[0-9a-f]{8}\|fx:[0-9a-f]{8}\|spyopen:[0-9a-f]{8}\|", base)

    def text(st):
        st.blobs["members.csv"] += b"\nTEST99,1990-01-02,1991-01-02"

    def man(st):
        st.jsons["manifest.json"]["TEST01"]["error"] = "가짜 메모"
    got = {base, load_us(text)[0].dv, load_us(man)[0].dv}
    assert len(got) == 3
    df = kr_long({"900100": Bars(KR_IDX)})
    k0 = kr_store(df)
    k1 = kr_store(df, tweak=lambda st: st.jsons["kr/px/manifest.json"].update({"2010-01": 2}))
    v = [BD.load(Conn(), s, "kr")[0].dv for s in (k0, k1)]
    assert v[0] != v[1] and re.search(r"krpx:[0-9a-f]{8}$", v[0])


# ---------------------------------------------------------------- 못 읽음은 모두 목록에, 종목 기호 없이

def _set(**kw):
    def tw(st):
        for k, v in kw.items():
            store = {"blobs": st.blobs, "man": st.jsons["manifest.json"]}[k]
            store.update(v)
    return tw


def _frame(fn):
    def tw(st):
        st.frames["prices/TEST01.parquet"] = fn(st.frames["prices/TEST01.parquet"])
    return tw


HEAD = b"ticker,start_date,end_date\n"
US_BAD = {
    "manifest에 없는 종목": lambda st: st.jsons["manifest.json"].pop("TEST01"),
    "rows > 0인데 파일 없음": lambda st: st.frames.pop("prices/TEST01.parquet"),
    "빈 표": _frame(lambda f: f.iloc[:0]),
    "열 부족": _frame(lambda f: f.drop(columns=["open"])),
    "줄 모자람": _frame(lambda f: f.iloc[:-5]),
    "날짜 모양 틀림": _frame(lambda f: f.assign(date="가짜")),
    "2022년까지 줄 없음": _frame(lambda f: f.assign(date=[str((D("2023-01-02") + pd.Timedelta(i, "D")).date()) for i in range(len(f))])),
    "종가가 모두 빈 값": _frame(lambda f: f.assign(close=np.nan)),
    "종가가 모두 글자": _frame(lambda f: f.assign(close="x")),
    "시가가 모두 빈 값": _frame(lambda f: f.assign(open=np.nan)),
    "고가가 모두 0": _frame(lambda f: f.assign(high=0.0)),
    "저가가 모두 무한대": _frame(lambda f: f.assign(low=np.inf)),
    "배율이 모두 빈 값": _frame(lambda f: f.assign(adj_factor=np.nan)),
    "거래량이 모두 빈 값": _frame(lambda f: f.assign(volume=np.nan)),
    "종목 파일 읽기 예외":lambda st: st.boom.add("prices/TEST01.parquet"),
    "rows가 글자": _set(man={"TEST01": {"rows": "10"}}),
    "rows가 음수": _set(man={"TEST01": {"rows": -1}}),
    "rows가 참거짓": _set(man={"TEST01": {"rows": True}}),
    "rows 칸 없음": _set(man={"TEST01": {}}),
    "항목이 사전이 아님": _set(man={"TEST01": 7}),
    "members.csv 없음": lambda st: st.blobs.pop("members.csv"),
    "members.csv 빈 글": _set(blobs={"members.csv": b""}),
    "members.csv 공백만": _set(blobs={"members.csv": b"  \n "}),
    "members.csv 머리줄만": _set(blobs={"members.csv": HEAD}),
    "members.csv 열 이름 틀림": _set(blobs={"members.csv": b"symbol,from,to\nTEST01,1996-01-02,"}),
    "members.csv 날짜 모양 틀림": _set(blobs={"members.csv": HEAD + b"TEST01,1996/01/02,\nTEST02,1996-01-02,\nTEST03,1996-01-02,"}),
    "members.csv 없는 날짜": _set(blobs={"members.csv": HEAD + b"TEST01,1996-02-31,\nTEST02,1996-01-02,\nTEST03,1996-01-02,"}),
    "members.csv 읽기 예외": lambda st: st.boom.add("members.csv"),
    "manifest.json 없음": lambda st: st.jsons.pop("manifest.json"),
    "manifest.json 사전 아님": lambda st: st.jsons.update({"manifest.json": ["TEST01"]}),
    "manifest.json 읽기 예외": lambda st: st.boom.add("manifest.json"),
    "표본 수 모자람": _set(blobs={"members.csv": HEAD + b"TEST01,1996-01-02,\nTEST02,1996-01-02,"}),
}


@pytest.mark.parametrize("name", list(US_BAD))
def test_us_missing_cases(name):
    pack, bad = load_us(US_BAD[name])
    assert pack is None and len(bad) == 1, bad
    if name in ("빈 표", "열 부족", "줄 모자람", "2022년까지 줄 없음"):
        assert bad == [f"미국 종목 시세 1건({name})"]
    if "모두" in name:
        assert bad == ["미국 종목 시세 1건(쓸 수 있는 값 없음)"]
    assert not re.search(r"TEST\d|\.csv|\.json|parquet", " ".join(bad)), bad              # 목록은 공개 로그에 그대로 나간다: 기호·파일 이름 없이 이유와 건수만


def test_missing_reasons_are_counted_together():
    many = us_store(tweak=lambda st: [st.frames.pop(f"prices/{t}.parquet") for t in SYMS])
    assert BD.load(Conn(), many, "us", sample_n=3) == (None, ["미국 종목 시세 3건(파일 없음)"])


@pytest.mark.parametrize("kw,word", [(dict(spy_open=False), "SPX 시가(줄 없음)"), (dict(open_gap="2012-05-10"), "SPX 시가(빈 날 1일)"),(dict(fx_until="2010-06-30"), "원/달러 환율"),
                                     (dict(spy_rows=[]), "SPX 일 수익"), (dict(spy_rows=[("SPY", d.date(), 100.0) for d in LOAD_IDX if d.year != 2012]), "빈 날")])
def test_common_missing_cases(kw, word):
    for market, st in (("us", us_store()), ("kr", kr_store(kr_long({"900100": Bars(KR_IDX)})))):
        pack, bad = BD.load(Conn(**kw), st, market, sample_n=3)
        assert pack is None and [b for b in bad if word in b], (market, bad)
        assert "SPY" not in " ".join(bad) and "DEXKOUS" not in " ".join(bad)
    for drop in ("ff/F-F_Research_Data_Factors_daily.parquet", "longrun/ie_data.parquet"):
        pack, bad = load_us(lambda st: st.frames.pop(drop))
        assert pack is None and len(bad) >= 1
    assert BD.load(None, us_store(), "us", sample_n=3)[0] is None                            # DB 연결 없음도 모름
    with pytest.raises(ValueError):
        BD.load(Conn(), us_store(), "jp")


def test_kr_missing_cases():
    df = kr_long({"900100": Bars(KR_IDX), "900110": Bars(KR_IDX)})
    pack, bad = BD.load(Conn(), kr_store(df), "kr")
    assert bad == [] and pack.cols == ["KS_900100", "KS_900110"] and pack.kind_of("KS_900100") == "kr_stock"
    cases = {"시가": kr_store(df.drop(columns=["open"])), "고가": kr_store(df.drop(columns=["high"])),
             "빈 날": kr_store(df.assign(open=df["open"].where(df["date"] != KR_IDX[300]))),
             "달 파일": kr_store(df, tweak=lambda st: st.frames.pop("kr/px/2012-05.parquet")), "K": kr_store(df, tweak=lambda st: st.jsons.pop("kr/etf/manifest.json")),
             "코스피200 읽기 실패": kr_store(df, tweak=lambda st: st.boom.add("kr/idx/manifest.json")),
             "달 목록": kr_store(df, tweak=lambda st: st.jsons.pop("kr/px/manifest.json")), "후보 종목 없음": kr_store(df.assign(mcap=0.0))}
    for word, st in cases.items():
        pack, bad = BD.load(Conn(), st, "kr")
        assert pack is None and [b for b in bad if word in b], (word, bad)
        assert not re.search(r"\d{6}|parquet", " ".join(bad)), bad


@pytest.mark.parametrize("second", [ConnectionError("가짜 끊김 kr/px/manifest.json"), None, {}, ["2010-01"], {"2025-07": 1, "메모": 2}],
                         ids=["예외", "없음", "빈 사전", "사전 아님", "봉인 뒤 달만"])
def test_kr_manifest_second_read_failure_waits(second):
    """받은 목록의 첫 읽기는 성공하고 자료 버전용 둘째 읽기만 실패하는 경우: 예외를 올리지도, 정상 묶음을 주지도 않는다."""
    st, seen = kr_store(kr_long({"900100": Bars(KR_IDX)})), []
    first = st.get_json

    def flaky(name, default=None):
        if name == "kr/px/manifest.json":
            seen.append(name)
            if len(seen) > 1:
                if isinstance(second, Exception):
                    raise second
                return default if second is None else second
        return first(name, default)
    st.get_json = flaky
    pack, bad = BD.load(Conn(), st, "kr")
    assert len(seen) == 2 and pack is None and len(bad) == 1 and bad[0].startswith("한국 주식 받은 목록("), bad
    assert "json" not in bad[0] and "가짜" not in bad[0]


def test_unexpected_shape_is_waiting_not_exception(monkeypatch):
    df = kr_long({"900100": Bars(KR_IDX)})
    pack, bad = BD.load(Conn(), kr_store(df.assign(code=[["x"]] * len(df))), "kr")          # 달 파일은 읽혔지만 코드 칸이 예상 못 한 모양
    assert pack is None and len(bad) == 1 and bad[0].startswith("종목 자료 읽기 실패("), bad
    assert BD.load(Conn(), kr_store(df.assign(volume="x")), "kr") == (None, ["한국 주식 거래량(빈 값)"])      # 숫자가 아닌 값은 모름
    with monkeypatch.context() as m:
        m.setattr(BD, "build", lambda raw: 1 / 0)
        assert load_us() == (None, ["묶음 만들기 실패(ZeroDivisionError)"])

    def boom(*a, **k):
        raise KeyError("SPY")
    monkeypatch.setattr(BD, "_spy_open", boom)
    assert load_us() == (None, ["공통 자료 읽기 실패(KeyError)"])


def test_queries_only_spy_and_fx(us):
    _, _, conn = us
    kr = Conn()
    assert BD.load(kr, kr_store(kr_long({"900100": Bars(KR_IDX)})), "kr")[1] == []
    for c in (conn, kr):
        px = [(s, p) for s, p in c.sqls if "prices_daily" in s]
        fx = [(s, p) for s, p in c.sqls if "macro_series" in s]
        assert len(px) == 2 and len(fx) == 1 and len(c.sqls) == 3
        assert all("SPY" in s or p[0] == ["SPY"] for s, p in px) and fx[0][1][0] == R.FX_SERIES
        assert all(p[-1] == R.LAST.date() for _, p in c.sqls)
        assert not re.search(r"TEST\d|900100", str(c.sqls))


# ---------------------------------------------------------------- 후보·날짜 경계

def test_membership_edges_and_far_apart_spells():
    bars = {f"TEST0{i}": Bars(US_IDX) for i in range(1, 5)}
    a, z = "2003-03-03", "2003-06-02"
    gap = lambda n: str((D("2002-01-10") + pd.Timedelta(days=n)).date())  # noqa: E731
    spells = [M.Spell("TEST01", a, z), M.Spell("TEST02", "1996-01-02", "2002-01-10"), M.Spell("TEST02", gap(365), None),
              M.Spell("TEST03", "1996-01-02", "2002-01-10"), M.Spell("TEST03", gap(366), None), M.Spell("TEST04", "2001-01-02", None)]
    pack = BD.build_us(us_raw(bars, spells=spells))
    assert pack.codes == ["TEST01", "TEST02", "TEST03", "TEST04"] and "기호 다시 씀" not in pack.counts
    assert pack.counts["지수 구간 둘 이상인 기호"] == 2 and pack.counts["편출 뒤 시세가 이어진 기호"] == 3 and pack.counts["정체 제외 구간"] == 3
    on = lambda d: {pack.codes[j] for j in pack.candidates(d)}  # noqa: E731
    assert "TEST03" in on("2002-01-09") and "TEST03" not in on("2002-01-10") and "TEST03" not in on(gap(364)) and "TEST03" in on(gap(368))      # 366일 떨어진 두 구간에서 각각 후보
    before = US_IDX[US_IDX < D(a)][-1], US_IDX[US_IDX < D(z)][-1]
    assert "TEST01" not in on(before[0]) and "TEST01" in on(a) and "TEST01" in on(before[1]) and "TEST01" not in on(z)      # 편입일은 후보, 편출일은 아님
    assert "TEST02" not in on("2002-06-03") and "TEST02" in on(gap(365))
    assert on(US_IDX[250]) == set() and "TEST04" in on(US_IDX[251])                          # 거래된 날 252개째부터
    assert pack.candidates("2000-01-03") == []
    b = Bars(US_IDX)
    b.v[400] = 0.0
    halted = BD.build_us(us_raw({"TEST01": b}))
    assert halted.candidates(US_IDX[400]) == [] and halted.candidates(US_IDX[401]) == [0]     # 그날 거래되지 않으면 후보가 아님


def test_rows_after_end_are_dropped(us):
    pack, st, _ = us
    assert st.frames["prices/TEST01.parquet"]["date"].max() > "2023-03-01"
    assert pack.cal[-1] <= BD.US_LAST and max(x.index.max() for x in pack.raw["px"].values()) <= BD.US_LAST
    assert pack.rets.index[-1] <= BD.US_LAST and pack.delist == {}                           # 2022년 끝까지 줄이 있으면 끊긴 것이 아님
    late = pd.bdate_range("2010-01-04", "2025-09-30")
    kr, bad = BD.load(Conn(pd.bdate_range("2000-01-03", "2025-09-30")), kr_store(kr_long({"900100": Bars(late)})), "kr")
    assert bad == [] and kr.cal[-1] <= R.LAST and kr.rets.index[-1] <= R.LAST and kr.fx.index[-1] <= R.LAST


def test_dividend_yield_from_factor_change():
    b = Bars(US_IDX)
    b.f[:] = 1.0
    b.f[100:] *= 1.05
    b.f[200:] *= 1.0501
    b.f[300:] *= 0.98
    b.f[400:] *= 1.003
    b.f[500:] *= 2.0
    b.drop(400)                                                                               # 줄이 빠진 날의 변화는 다음 줄에서(어제 = 앞 줄)
    pack = BD.build_us(us_raw({"TEST01": b}))
    y = pack.div["US_TEST01"]
    assert {US_IDX.get_loc(d): round(v, 6) for d, v in y[y > 0].items()} == {100: 0.05, 401: 0.003}
    assert pack.rets["US_TEST01"].iloc[100] == pytest.approx(0.05) and pack.c[100, 0] == pytest.approx(96 * 1.05)


def test_kr_candidates_use_prior_month_end():
    codes = ["900100", "900110", "900120"]
    bars = {c: Bars(KR_IDX) for c in codes}
    month = (KR_IDX.year == 2012) & (KR_IDX.month == 4)
    first, prev = KR_IDX[month][0], KR_IDX[KR_IDX < KR_IDX[month][0]][-1]

    def cap(changes):
        def tw(df):
            for code, since, until, v in changes:
                df.loc[(df["code"] == code) & (df["date"] >= since) & (df["date"] <= until), "mcap"] = v
            return df
        return tw
    build = lambda ch: BD.build_kr(kr_raw(bars, tweak=cap(ch)), top_n=2)  # noqa: E731
    on = lambda p, d: {p.codes[j] for j in p.candidates(d)}  # noqa: E731
    base = build([])
    assert on(base, first) == {"900100", "900110"}
    now = build([("900120", first, KR_IDX[-1], 9e9)])                                        # 이번 달 시총이 바뀌어도 이번 달 후보는 그대로, 다음 달부터 바뀜
    after = KR_IDX[KR_IDX > KR_IDX[month][-1]][0]
    assert {frozenset(on(now, d)) for d in KR_IDX[month]} == {frozenset({"900100", "900110"})} and on(now, after) == {"900100", "900120"}
    last = build([("900120", prev, prev, 9e9)])
    assert on(last, first) == {"900100", "900120"} and on(last, prev) == {"900100", "900110"}      # 직전 달 마지막 거래일 하루의 시총으로 정한다
    assert [now.codes[j] for j in now.w_candidates(KR_IDX[month][-1])] == ["900120", "900100"]     # W 판은 결정일 시총
    assert base.candidates("2009-12-31") == [] and base.w_candidates("2009-12-31") == []


def test_late_spells_do_not_change_candidates(us):
    late = M.Spell("TEST02", "2023-01-03", None)

    def tw(st):
        st.blobs["members.csv"] += b"\nTEST02,2023-01-03,\nTEST03,2024-05-01,2025-01-02\nTEST98,2023-02-01,"
    pack, bad = load_us(tw)
    assert bad == [] and pack.codes == us[0].codes and [s for s in pack.raw["spells"] if s.start > "2022-12-31"] == []      # 읽을 때 버린다
    np.testing.assert_array_equal(pack.cand, us[0].cand)
    raw = us[0].raw
    np.testing.assert_array_equal(BD.build({**raw, "spells": [*raw["spells"], late]}).cand, us[0].cand)


def test_id_mask_days():
    idx = LOAD_IDX[(LOAD_IDX >= D("2006-01-01")) & (LOAD_IDX <= D("2016-12-31"))]
    pack = BD.build_us(us_raw({t: Bars(idx) for t in ("AGN", "LSI", "TEST01", "WEN")}, idx=idx))
    first = {t: pack.cal[np.flatnonzero(pack.cand[:, j])[0]] for j, t in enumerate(pack.codes)}
    assert first == {"WEN": D("2008-10-01"), "LSI": D("2014-06-02"), "AGN": D("2015-04-01"), "TEST01": idx[251]}      # 정한 날까지(그날 포함) 후보가 아님
    assert BD.ID_MASK == {"WEN": "2008-09-30", "LSI": "2014-05-31", "AGN": "2015-03-31"}


def test_cut_symbol_tables():
    cut = KR_IDX.get_loc(D("2012-05-10"))
    dead = Bars(KR_IDX).cut(cut)
    dead.halt(cut - 1)                                                                        # 거래정지 줄도 줄이다(상장폐지 전날까지)
    up = Bars(KR_IDX).halt(50).bar(60, o=0.0)                                                 # 60번째 날은 거래는 있지만 시가가 깨짐
    pack = BD.build_kr(kr_raw({"900100": dead, "900110": up}))
    gone = KR_IDX[cut - 1]
    assert pack.delist == {"KS_900100": gone} and list(pack.end) == [cut - 1, -1]
    r, sell = pack.rets["KS_900100"], pack.tradable["sell"]["KS_900100"]
    died = KR_IDX[cut - 1 + 21]                                                               # 마지막 줄 날 + 21거래일
    assert r[r.index > gone][r != 0.0].to_dict() == {KR_IDX[cut]: -0.5}                       # 줄이 없는 첫날 한 번만 깎임
    assert sell[sell.index >= died].all() and not sell[(sell.index >= gone) & (sell.index < died)].any()      # 죽기 전에는 못 판다
    assert not pack.tradable["buy"].loc[pack.rets.index > gone, "KS_900100"].any()
    assert not pack.tradable["sell"].loc[gone, "KS_900100"] and not pack.tradable["buy"].loc[KR_IDX[50], "KS_900110"]
    assert not pack.tradable["buy"].loc[KR_IDX[60], "KS_900110"] and pack.tradable["buy"].loc[KR_IDX[61], "KS_900110"]
    closed = [d for d in KR_US_IDX if d not in KR_IDX]
    assert closed and not pack.tradable["buy"].loc[closed].to_numpy().any()                  # 한국 휴장일은 못 사고판다
    assert 0 not in [j for d in KR_IDX[cut:cut + 40] for j in pack.candidates(d)]
    us = BD.build_us(us_raw({"TEST01": Bars(US_IDX).cut(700), "TEST02": Bars(US_IDX).drop(700)}))
    assert us.delist == {"US_TEST01": US_IDX[699]} and us.rets["US_TEST01"].iloc[700] == pytest.approx(-0.3) and (us.rets["US_TEST01"].iloc[701:] == 0.0).all()
    sell = us.tradable["sell"]["US_TEST01"]
    assert sell.iloc[720:].all() and not sell.iloc[700:720].any() and not us.tradable["buy"]["US_TEST01"].iloc[700:].any()
    assert not us.tradable["sell"]["US_TEST02"].iloc[700] and us.last[700, 1] == 96.0 and us.mark_cut[700, 1] == pytest.approx(96 * 0.7)


def test_kr_scale_lock_and_gate():
    b = Bars(KR_IDX)
    b.flat(400, 48.0)                                                                         # 2대 1 분할: 등락률은 0
    b.bar(500, o=40.0, h=40.0, l=40.0, c=40.0).bar(501, o=33.0, h=34.0, l=33.0, c=33.0)
    ret = np.r_[0.0, b.c[1:] / b.c[:-1] - 1.0]
    ret[400] = 0.0
    b.ret = ret
    k = pd.Series(100.0 * np.cumprod(np.full(len(KR_IDX), 1.0005)), index=KR_IDX)
    k.iloc[600:] = 50.0
    pack = BD.build_kr(kr_raw({"900100": b}, k=k))
    assert pack.c[399, 0] == pytest.approx(pack.c[400, 0]) and pack.o[401, 0] == pytest.approx(1.0)
    assert pack.lock[500, 0] and not pack.lock[501, 0] and pack.lock.sum() == 1                # −16.7%이고 고가 = 저가인 날만 종일 하한가
    assert not pack.gate[198] and pack.gate[199] and pack.gate[599] and not pack.gate[600]     # 값 200개째부터 열릴 수 있고, 평균 아래면 닫힘
    holes = k.drop(k.index[300])
    assert not BD.build_kr(kr_raw({"900100": b}, k=holes)).gate[300]                          # 그날 지수 값을 모르면 닫힘
    flat = BO.index_gate(pd.Series(100.0, index=KR_IDX))
    assert not flat.any() and not BO.index_gate(k.iloc[:199]).any()
    gap = k.copy()
    gap.iloc[450] = np.nan
    g = BO.index_gate(gap)
    assert g.iloc[449] and not g.iloc[450:649].any()


# ---------------------------------------------------------------- 평가값: 빈 날·정지 날·죽음(미국·한국 공통)

G = {"us": US_IDX.get_loc(D("2003-06-10")), "kr": KR_IDX.get_loc(D("2012-06-12"))}


def life(market, shape, cut=None):
    """한 종목만 shape(Bars, 마지막 거래일 번호)로 바꾼 묶음. TEST01·900100이 0번 열."""
    idx = {"us": US_IDX, "kr": KR_IDX}[market]
    b = Bars(idx)
    shape(b, G[market])
    raw = us_raw({"TEST01": b, "TEST02": Bars(idx)}) if market == "us" else kr_raw({"900100": b, "900110": Bars(idx)})
    pack = BD.build(raw, cut)
    return pack, pack.rets.iloc[:, 1], 1.0 - pack.cut


def holes(n):
    return lambda b, i: [b.drop(d) for d in range(i + 1, i + 1 + n)]


def halts(n):
    return lambda b, i: [b.halt(d) for d in range(i + 1, i + 1 + n)]


@MARKETS
def test_nineteen_day_hole_recovers(market):
    i = G[market]
    pack, r, keep = life(market, holes(19))
    full = pack.mark_full[i, 0]
    assert not pack.dead.any() and pack.blank[:, 0].sum() == 19 and list(pack.off[i:i + 21, 0]) == [*range(20), 0]
    assert pack.mark_cut[i + 1:i + 20, 0] == pytest.approx([full * keep] * 19) and pack.mark_full[i + 1:i + 20, 0] == pytest.approx([full] * 19)
    assert pack.mark_cut[i + 20, 0] == pytest.approx(full) == pack.c[i + 20, 0]                 # 다시 거래된 날 실제 값으로 돌아온다
    assert pack.cand[i + 45, 0] and pack.counts["1~19일 구멍"] == 1 and pack.counts["20거래일 넘게 비었다 돌아온 종목"] == 0
    moved = r[r.abs() > 1e-12]
    assert list(moved) == pytest.approx([keep - 1, 1 / keep - 1])


@MARKETS
@pytest.mark.parametrize("n", [20, 30])
def test_dead_after_twenty_blank_days(market, n):
    i = G[market]

    def shape(b, i):
        holes(n)(b, i)
        b.flat(i + n + 1, 300.0)                                                                # 돌아온 줄의 값이 달라도 쓰지 않는다
    pack, r, keep = life(market, shape)
    assert not pack.dead[:i + 21, 0].any() and pack.dead[i + 21:, 0].all() and not pack.dead[:, 1].any()
    assert pack.traded[i + n + 1:, 0].all() and not pack.cand[i + 1:, 0].any() and pack.cand[i, 0]
    assert pack.mark_cut[i + 1:, 0] == pytest.approx(np.full(len(pack.cal) - i - 1, pack.mark_full[i, 0] * keep))
    died = pack.cal[i + 21]
    assert (r[r.index >= died] == 0.0).all() and pack.tradable["sell"].iloc[:, 0][r.index >= died].all() and not pack.tradable["buy"].iloc[:, 0][r.index >= died].any()
    assert pack.counts["20거래일 넘게 비었다 돌아온 종목"] == 1 and pack.counts["1~19일 구멍"] == 0 and pack.no_stop.iloc[:, 0][r.index >= died].all()
    if market == "kr":
        assert all(0 not in js for d, js in pack.w_lists.items() if d > i) and any(0 in js for d, js in pack.w_lists.items() if d <= i)


@MARKETS
def test_halt_cut_starts_on_day_21(market):
    i = G[market]
    pack, r, keep = life(market, halts(25))
    full = pack.mark_full[i, 0]
    assert list(pack.off[i + 19:i + 23, 0]) == [19, 20, 21, 22] and not pack.blank.any() and not pack.dead.any()
    assert pack.mark_cut[i + 20, 0] == pack.mark_full[i + 20, 0] == pytest.approx(full)
    assert pack.mark_cut[i + 21:i + 26, 0] == pytest.approx([full * keep] * 5) and pack.mark_cut[i + 26, 0] == pytest.approx(full)
    assert pack.counts["쉰 날 21일 이상"] == 5
    d = pack.cal[[i + 20, i + 21, i + 26]]
    assert list(pack.no_stop.iloc[:, 0][d]) == [False, True, False] and not pack.tax_skip.to_numpy().any()      # 정지 줄은 세금 매도에서 빼지 않는다
    tr = {k: t.iloc[:, 0] for k, t in pack.tradable.items()}
    assert not any(tr[k][pack.cal[i + 1]:pack.cal[i + 25]].any() for k in tr) and not pack.open_ok[i + 1:i + 26, 0].any()


@MARKETS
def test_cut_applies_once(market):
    i = G[market]

    def shape(b, i):
        halts(15)(b, i)
        for d in range(i + 16, i + 26):
            b.drop(d)
    pack, r, keep = life(market, shape)
    full = pack.mark_full[i, 0]
    assert pack.off[i + 25, 0] == 25 and pack.blank[i + 25, 0]
    assert pack.mark_cut[i + 15, 0] == pytest.approx(full) and pack.mark_cut[i + 16:i + 26, 0] == pytest.approx([full * keep] * 10)
    zero, _, _ = life(market, shape, cut=0)
    np.testing.assert_array_equal(zero.mark_cut, zero.mark_full)
    assert zero.cut == 0.0 and zero.no_stop.iloc[:, 0][pack.cal[i + 25]]


def test_us_halt_uses_its_adjusted_close():
    b = Bars(US_IDX)
    b.bar(600, c=48.0, v=0.0)
    b.f[600:] = 2.5
    b.bar(601, v=np.nan)
    pack = BD.build(us_raw({"TEST01": b}))
    assert pack.mark_full[600, 0] == pytest.approx(48 * 2.5) and pack.mark_full[601, 0] == pytest.approx(96 * 2.5) and list(pack.off[599:603, 0]) == [0, 1, 2, 0]


def test_cut_values():
    raw = us_raw({"TEST01": Bars(US_IDX)})
    assert BD.CUT == {"kr": 0.5, "us": 0.3} and BD.build(raw).cut == 0.3 and BD.build(kr_raw({"900100": Bars(KR_IDX)})).cut == 0.5 and BD.build(raw, 0.99).cut == 0.99
    for bad in (-0.01, 1, 1.5, float("nan"), float("inf")):
        for x in (raw, kr_raw({"900100": Bars(KR_IDX)})):
            with pytest.raises(ValueError):
                BD.build(x, bad)


def test_broken_close_is_not_a_line():
    for v in (np.nan, 0.0, -5.0, np.inf):
        for market, i in G.items():
            pack, _, _ = life(market, lambda b, i: b.bar(i + 1, c=v))
            assert pack.blank[i + 1, 0] and not pack.traded[i + 1, 0] and not pack.open_ok[i + 1, 0] and pack.mark_full[i + 1, 0] == pack.mark_full[i, 0], (market, v)


@MARKETS
def test_open_ok_ignores_other_prices(market):
    i = G[market]
    pack, _, _ = life(market, lambda b, i: b.bar(i + 1, h=1.0, l=500.0).bar(i + 2, o=0.0).bar(i + 3, o=np.nan))
    assert list(pack.open_ok[i:i + 4, 0]) == [True, True, False, False] and list(pack.live[i:i + 4, 0]) == [True, False, False, False]
    assert pack.counts["시가만 정상인 날"] == 1


@MARKETS
def test_blank_volume_cell(market):
    def shape(b, i):
        b.v[i + 1] = np.nan
    i = G[market]
    assert life(market, shape)[0].off[i + 1, 0] == 1                                          # 거래대금도 모르면(합성 표의 거래대금 = 종가 × 거래량) 정지 날
    if market == "kr":
        b = Bars(KR_IDX)
        b.v[i + 1] = np.nan
        raw = kr_raw({"900100": b}, tweak=lambda df: df.assign(value=df["value"].fillna(5.0)))
        assert BD.build(raw).traded[i + 1, 0]


def test_us_calendar_tables_carry_korean_state():
    i = KR_IDX.get_loc(D("2012-01-20"))                                                       # 다음 평일 01-23은 한국 휴장, 미국은 열림
    b = Bars(KR_IDX).drop(i)
    pack = BD.build(kr_raw({"900100": b, "900110": Bars(KR_IDX)}))
    shut = D("2012-01-23")
    assert shut in KR_US_IDX and shut not in KR_IDX
    assert pack.no_stop.loc[shut, "KS_900100"] and pack.tax_skip.loc[shut, "KS_900100"] and pack.rets.loc[shut, "KS_900100"] == 0.0
    assert not pack.no_stop.loc[D("2012-01-24"), "KS_900100"] and pack.rets.loc[D("2012-01-24"), "KS_900100"] == pytest.approx(1.0)
    assert not pack.no_stop["KS_900110"].any() and list(pack.no_stop.columns) == list(pack.tax_skip.columns) == pack.cols and pack.no_stop.index.equals(pack.rets.index)
    j = KR_IDX.get_loc(D("2012-02-20"))                                                       # 미국만 쉬는 날: 이틀 변화가 다음 미국 날에 합쳐진다
    assert KR_IDX[j] not in KR_US_IDX and KR_IDX[j + 1] in KR_US_IDX
    x = Bars(KR_IDX).flat(j, 96 * 1.1).flat(j + 1, 96 * 1.21)
    assert BD.build(kr_raw({"900100": x})).rets.loc[KR_IDX[j + 1], "KS_900100"] == pytest.approx(0.21)


def test_calendar_survives_removed_rows():
    raw = kr_raw({"900100": Bars(KR_IDX), "900110": Bars(KR_IDX).flat(700, 50.0)})
    base, t = BD.build(raw), KR_IDX[500]
    df = raw["kr_px"]
    less = BD.build({**raw, "kr_px": df[df["date"] <= t]})
    assert less.cal.equals(base.cal) and len(less.cal) == len(KR_IDX) and less.blank[501:].all() and less.dead[521:].all() and not less.dead[:521].any()
    middle = BD.build({**raw, "kr_px": df[(df["date"] < KR_IDX[300]) | (df["date"] > KR_IDX[304])]})
    assert middle.cal.equals(base.cal) and middle.blank[300:305].all() and middle.traded[305].all()


@MARKETS
def test_rets_until_cuts_once(market):
    i = G[market]
    steps = {"정지": (halts(5), 3, True), "빈 날": (holes(5), 3, False), "거래됨": (lambda b, i: None, 3, False), "정지 20일째": (halts(25), 20, True), "정지 21일째": (halts(25), 21, False),
             "죽음": (holes(40), 30, False)}
    for name, (shape, day, more) in steps.items():
        pack, r, keep = life(market, shape)
        end = pack.cal[i + day]
        assert end in pack.rets.index
        got = pack.rets_until(end)
        want = (1 + r[end]) * keep - 1 if more else r[end]
        assert got.iloc[:, 1][end] == pytest.approx(want), name
        level = (1 + got.iloc[:, 1][got.index <= end]).prod() * pack.mark_full[0, 0]
        assert level == pytest.approx(pack.mark_full[i, 0] * (1.0 if name == "거래됨" else keep)), name      # 앞에서 깎였든 끝 날에 깎이든 한 번뿐
        rest = got.drop(index=end)
        pd.testing.assert_frame_equal(rest, pack.rets.drop(index=end))
        pd.testing.assert_series_equal(got.iloc[:, 2], pack.rets.iloc[:, 2])
        assert got["SPX"].equals(pack.rets["SPX"])
    with pytest.raises(ValueError):
        pack.rets_until("2003-06-08")
    if market == "kr":                                                                        # 끝 날이 한국 휴장이면 앞 한국 거래일의 상태로 본다
        b = Bars(KR_IDX).halt(KR_IDX.get_loc(D("2012-01-20")))
        pack = BD.build(kr_raw({"900100": b}))
        assert pack.rets_until("2012-01-23").loc[D("2012-01-23"), "KS_900100"] == pytest.approx(-0.5) and pack.rets.loc[D("2012-01-23"), "KS_900100"] == 0.0


# ---------------------------------------------------------------- SPX 배당률·자료 버전

def test_spx_yield_is_three_months_old():
    raw = us_raw({"TEST01": Bars(US_IDX)}, div=0.0001)
    base = BD.build(raw).div["SPX"]
    y = raw["common"]["shiller"].copy()
    y[D("2003-02-01")] *= 2
    got = BD.build({**raw, "common": {**raw["common"], "shiller": y}}).div["SPX"]
    assert {(d.year, d.month) for d in got.index[got != base]} == {(2003, 5)}
    may = (US_IDX.year == 2003) & (US_IDX.month == 5)
    assert got[may].to_numpy() == pytest.approx(np.full(may.sum(), y[D("2003-02-01")] / may.sum()))      # 세 달 전 달 값 ÷ 그달 거래일 수
    assert base.to_numpy() == pytest.approx(np.full(len(US_IDX), 0.0001))


def test_missing_shiller_month_waits():
    name = f"longrun/{R.SHILLER_NAME}.parquet"

    def drop(month):
        def tw(st):
            f = st.frames[name]
            st.frames[name] = f[f["date"] != D(month)]
        return tw
    df = kr_long({"900100": Bars(KR_IDX)})
    for market, load, late in (("us", lambda tw: load_us(tw), "2022-10-01"), ("kr", lambda tw: BD.load(Conn(), kr_store(df, tweak=tw), "kr"), "2025-04-01")):
        assert load(drop("2012-02-01")) == (None, ["SPX 배당수익률(빈 달 1개)"]), market
        assert load(drop("1999-10-01"))[0] is None and load(drop("1999-09-01"))[1] == []        # 2000-01이 쓰는 달부터 필요
        assert load(drop(late))[1] == [], market                                               # 어느 날도 쓰지 않는 마지막 달들은 없어도 된다
        zero = lambda st: st.frames.update({name: st.frames[name].assign(value=st.frames[name]["value"].where((st.frames[name]["series"] != "P") | (st.frames[name]["date"] != D("2012-02-01")), 0.0))})  # noqa: E731
        assert load(zero)[0] is None                                                          # P = 0 → 값이 무한대인 달도 모름
    raw = us_raw({"TEST01": Bars(US_IDX)})
    y = raw["common"]["shiller"]
    for bad in (y.drop(D("2003-02-01")), y.where(y.index != D("2003-02-01"))):
        with pytest.raises(ValueError):
            BD.build({**raw, "common": {**raw["common"], "shiller": bad}})
    assert shiller_of(US_IDX, 0.0).index[0] == D("2000-10-01")


def test_common_version_follows_values():
    name = f"longrun/{R.SHILLER_NAME}.parquet"

    def shift(st):
        f = st.frames[name]
        st.frames[name] = f.assign(value=f["value"] * np.where((f["series"] == "D") & (f["date"] == D("2012-02-01")), 1.01, 1.0))

    def spy(conn):                                                                             # 수정계수가 다시 맞춰져 SPY 수익의 끝자리만 달라진 경우
        conn.spy_rows = [("SPY", d.date(), float(x) * (1 + 1e-13 * (n % 3))) for n, (d, x) in enumerate(zip(LOAD_IDX, 100.0 * np.cumprod(np.full(len(LOAD_IDX), 1.0002))))]
        return conn
    df = kr_long({"900100": Bars(KR_IDX)})
    for load in (lambda conn, tw=None: BD.load(conn, us_store(tweak=tw), "us", sample_n=3), lambda conn, tw=None: BD.load(conn, kr_store(df, tweak=tw), "kr")):
        base = load(Conn())[0].dv
        assert load(Conn())[0].dv == base and load(spy(Conn()))[0].dv == base
        got = [load(Conn(), shift)[0].dv, load(Conn(fx_bump="2012-05-10"))[0].dv, load(Conn(open_bump="2012-05-10"))[0].dv]
        assert len({base, *got}) == 4
    x = pd.Series(np.linspace(1.0, 3.0, 50), index=US_IDX[:50])
    assert BD._values_digest(x * (1 + 1e-14)) == BD._values_digest(x) != BD._values_digest(x + 1e-9)      # 소수 10자리로 반올림한 값으로


def test_kr_version_ignores_months_after_seal():
    days = pd.bdate_range("2010-01-04", "2025-06-30")
    df = kr_long({"900100": Bars(days)})

    def dv(tweak=None):
        pack, bad = BD.load(Conn(), kr_store(df, tweak=tweak), "kr")
        assert bad == []
        return pack.dv
    man = lambda **kw: (lambda st: st.jsons["kr/px/manifest.json"].update({k.replace("m", "").replace("_", "-"): v for k, v in kw.items()}))  # noqa: E731
    base = dv(man(m2025_07=1))
    assert dv() == base == dv(man(m2025_07=99, m2025_08={"rows": 5}, m2026_01=3))                # 봉인 뒤 달을 바꾸거나 더해도 그대로
    assert dv(man(m2025_06=2)) != base and dv(man(m2010_01=2)) != base

    def k200(st):
        f = st.frames["kr/etf/2015.parquet"]
        st.frames["kr/etf/2015.parquet"] = f.assign(nav=f["nav"] * np.where(np.arange(len(f)) == 50, 1.0005, 1.0))
    assert dv(k200) != base


# ---------------------------------------------------------------- 한국 긴 표의 빈칸은 자료 대기

KR_COLS = {"chg": "전일 대비", "shares": "상장주식수", "volume": "거래량", "open": "시가", "high": "고가", "low": "저가"}


@pytest.fixture(scope="module")
def two():
    return kr_long({"900100": Bars(KR_IDX), "900110": Bars(KR_IDX)})


def test_kr_blank_columns_wait(two):
    for c, name in KR_COLS.items():
        assert BD.load(Conn(), kr_store(two.drop(columns=[c])), "kr") == (None, [f"한국 주식 {name}(없음)"])
        assert BD.load(Conn(), kr_store(two.assign(**{c: np.nan})), "kr") == (None, [f"한국 주식 {name}(빈 값)"])
    konex = two.assign(market=np.where(two["code"] == "900110", "KONEX", "KOSPI"), chg=two["chg"].where(two["code"] == "900110"))
    assert BD.load(Conn(), kr_store(konex), "kr") == (None, ["한국 주식 전일 대비(빈 값)"])      # 쓰지 않는 시장의 값으로 통과하지 않는다


def _blank(df, m, *cols):
    return df.assign(**{c: df[c].where(~m) for c in cols})


def test_kr_blank_month_waits(two):
    m = two["date"].dt.strftime("%Y-%m") == "2012-05"
    n = int(((KR_IDX.year == 2012) & (KR_IDX.month == 5)).sum())
    for cols, name in ((("chg", "ret"), "전일 대비·등락률"), (("shares", "mcap"), "상장주식수·시가총액"), (("volume", "value"), "거래량·거래대금")):
        assert BD.load(Conn(), kr_store(_blank(two, m, *cols)), "kr") == (None, [f"한국 주식 {name}(빈 날 {n}일)"])
        one = two["date"] == D("2012-05-10")
        assert BD.load(Conn(), kr_store(_blank(two, one, *cols)), "kr") == (None, [f"한국 주식 {name}(빈 날 1일)"])
        for c in cols:                                                                        # 둘 중 하나만 비면 다른 쪽으로 구할 수 있다
            assert BD.load(Conn(), kr_store(_blank(two, m, c)), "kr")[1] == [], c
    zero = two.assign(volume=two["volume"].where(two["date"] != D("2012-05-10"), 0.0), value=two["value"].where(two["date"] != D("2012-05-10"), 0.0))
    assert BD.load(Conn(), kr_store(zero), "kr")[1] == []                                       # 0은 아는 값(모두 정지한 날)
    raw = kr_raw({"900100": Bars(KR_IDX)})
    assert BD.build({**raw, "kr_px": _blank(raw["kr_px"], raw["kr_px"]["date"].dt.year == 2012, "chg", "ret", "shares", "mcap")}).cols == ["KS_900100"]      # 이 점검은 읽기에서만


def test_kr_one_blank_stock_passes(two):
    m = (two["code"] == "900100") & (two["date"] == D("2012-05-10"))
    pack, bad = BD.load(Conn(), kr_store(_blank(two, m, "chg", "ret", "shares", "mcap", "volume", "value")), "kr")
    assert bad == [] and pack.off[pack.pos("2012-05-10"), pack.codes.index("900100")] == 1


def test_monthly_drop_is_counted():
    cut = KR_IDX.get_loc(D("2012-05-31")) + 1
    full = {f"9001{i}0": Bars(KR_IDX) for i in range(10)}
    for gone, n in ((2, 0), (3, 1)):
        bars = {c: (Bars(KR_IDX).cut(cut) if i < gone else b) for i, (c, b) in enumerate(full.items())}
        pack = BD.build(kr_raw(dict(reversed(bars.items()))))
        assert pack.counts["종목 수 급감 달"] == n and pack.counts["줄이 끝난 종목"] == gone      # 정확히 20%는 넘은 것이 아님


# ---------------------------------------------------------------- 나누기·값 표

def test_stock_load_is_read_plus_make(two):
    st = kr_store(two)
    whole, bad = KR.kr_stock_load(None, st)
    px, b = KR.kr_stock_read(None, st)
    assert bad == b == [] and list(whole) == ["panel", "ret", "dates", "name"]
    part = KR.kr_stock_make(px)
    more = KR.kr_stock_make(px, cal=whole["dates"], extra=True)
    assert set(more) == {*whole, "chg", "raw_mcap"}
    for x in (part, more):
        for k in ("ret", "name"):
            pd.testing.assert_frame_equal(x[k], whole[k])
        for f in P.Panel.__dataclass_fields__:
            u, v = getattr(x["panel"], f), getattr(whole["panel"], f)
            assert u.equals(v) if hasattr(v, "equals") else u is v, f
    gone = px[~((px["code"] == "900100") & (px["date"] == D("2012-05-10")))]
    gone = gone[gone["date"] != D("2012-06-01")]
    x = KR.kr_stock_make(gone, cal=whole["dates"], extra=True)
    p, d, h = x["panel"], D("2012-06-01"), D("2012-05-10")
    assert p.dates.equals(whole["dates"]) and not p.listed.loc[d].any() and not p.traded.loc[d].any() and p.close.loc[d].isna().all()
    assert (p.mcap.loc[d] > 0).all() and (p.adj.loc[d] == 1.0).all() and (x["ret"].loc[d] == 0.0).all() and x["name"].loc[d].notna().all()
    assert p.listed.dtypes.eq(bool).all() and np.isnan(x["raw_mcap"].loc[h, "900100"]) and p.mcap.loc[h, "900100"] == 1000.0      # 채운 시총과 채우지 않은 시총
    bad_store = kr_store(two.assign(market="KONEX"))
    assert KR.kr_stock_load(None, bad_store) == ({}, ["한국 주식 시장 줄 없음"]) and KR.kr_stock_read(None, bad_store)[0] is None


def test_every_pack_field_has_a_value_row():
    fields = {f.name for f in dataclasses.fields(BD.Pack)}
    groups = [set(BD.FIELD_V), set(BD.FIELD_META), set(BD.FIELD_OLD)]
    assert set.union(*groups) == fields and sum(map(len, groups)) == len(fields)               # 새 필드는 언제 아는 값인지 표에 적어야 한다
    assert set(BD.FIELD_META) == {"market", "codes", "cols", "counts", "dv", "raw"} and set(BD.FIELD_OLD) == {"last", "end", "delist", "lock"}
    text = (Path(__file__).parents[1] / "docs" / "LAB_FORECAST.md").read_text(encoding="utf-8")
    part = text[text.index("### 2026-12-25 확정판(#816): 결과 보기 전"):]
    part = part[:part.index("\n## ")]
    rows = [int(x) for x in re.findall(r"^\| V(\d+) \|", part, re.M)]
    assert rows == list(range(1, 33)) and all(v and set(v) <= set(rows) for v in BD.FIELD_V.values())


@MARKETS
def test_counts_are_flat_integers(market):
    pack, _, _ = life(market, halts(3))
    assert all(isinstance(k, str) and type(v) is int for k, v in pack.counts.items()) and not re.search(r"TEST|9001|가짜", str(pack.counts))


# ---------------------------------------------------------------- Panel.open


def test_panel_open_is_last_optional_field():
    df = kr_long({"900100": Bars(KR_IDX[:30], 100.0), "900110": Bars(KR_IDX[:30])})
    p = P.Panel.build(df, traded_by="volume")
    assert list(P.Panel.__dataclass_fields__)[-1] == "open" and list(P.Panel.__dataclass_fields__)[-2] == "listed"
    assert (p.open["900100"] == 100.0).all() and p.open.shape == p.close.shape
    q = P.Panel.build(df.drop(columns=["open"]), traded_by="volume")
    assert q.open is None
    for f in ("ret", "adj", "close", "value", "mcap", "traded", "high", "low", "volume", "listed"):
        pd.testing.assert_frame_equal(getattr(p, f), getattr(q, f))


def test_common_helper_matches_loader_shape():
    assert set(common(US_IDX)) == set(BD.load_common(Conn(), us_store(), "us")[0])            # 시험용 원자료가 실제 읽기와 같은 칸을 갖는다
