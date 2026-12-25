"""추세선 돌파 자료 읽기(Fable 설계 #808 Step 1): 저장소 이름·못 읽음 목록·지수 편입·배당률·한국 후보. 가짜 저장소·연결만, 인터넷·DB 없음."""
import re

import numpy as np
import pandas as pd
import pytest
from bohelp import (KR_IDX, KR_US_IDX, LOAD_IDX, US_IDX, Bars, Conn, D, common, kr_long, kr_raw, kr_store, us_raw, us_store)

from quant.dl import members as M
from quant.kr import panel as P
from quant.lab.track import bodata as BD
from quant.lab.track import breakout as BO
from quant.lab.track import rules as R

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


@pytest.mark.parametrize("second", [ConnectionError("가짜 끊김 kr/px/manifest.json"), None, {}, ["2010-01"]], ids=["예외", "없음", "빈 사전", "사전 아님"])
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
    pack, bad = BD.load(Conn(), kr_store(df.assign(volume="x")), "kr")                      # 달 파일은 읽혔지만 표를 만들다 예외
    assert pack is None and len(bad) == 1 and bad[0].startswith("종목 자료 읽기 실패("), bad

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

def test_membership_edges_and_reused_symbol_dropped():
    bars = {f"TEST0{i}": Bars(US_IDX) for i in range(1, 5)}
    a, z = "2003-03-03", "2003-06-02"
    gap = lambda n: str((D("2002-01-10") + pd.Timedelta(days=n)).date())  # noqa: E731
    spells = [M.Spell("TEST01", a, z), M.Spell("TEST02", "1996-01-02", "2002-01-10"), M.Spell("TEST02", gap(365), None),
              M.Spell("TEST03", "1996-01-02", "2002-01-10"), M.Spell("TEST03", gap(366), None), M.Spell("TEST04", "2001-01-02", None)]
    pack = BD.build_us(us_raw(bars, spells=spells))
    assert "TEST03" not in pack.codes and "TEST02" in pack.codes and pack.counts["기호 다시 씀"] == 1
    on = lambda d: {pack.codes[j] for j in pack.candidates(d)}  # noqa: E731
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


def test_cut_symbol_tables():
    cut = KR_IDX.get_loc(D("2012-05-10"))
    dead = Bars(KR_IDX).cut(cut)
    dead.halt(cut - 1)                                                                        # 거래정지 줄도 줄이다(상장폐지 전날까지)
    up = Bars(KR_IDX).halt(50).bar(60, o=0.0)                                                 # 60번째 날은 거래는 있지만 시가가 깨짐
    pack = BD.build_kr(kr_raw({"900100": dead, "900110": up}))
    gone = KR_IDX[cut - 1]
    assert pack.delist == {"KS_900100": gone} and list(pack.end) == [cut - 1, -1]
    after = pack.rets.index > gone
    assert (pack.rets.loc[after & (pack.rets.index <= KR_IDX[-1]), "KS_900100"] == 0.0).all()
    assert pack.tradable["sell"].loc[after, "KS_900100"].all() and not pack.tradable["buy"].loc[after, "KS_900100"].any()
    assert not pack.tradable["sell"].loc[gone, "KS_900100"] and not pack.tradable["buy"].loc[KR_IDX[50], "KS_900110"]
    assert not pack.tradable["buy"].loc[KR_IDX[60], "KS_900110"] and pack.tradable["buy"].loc[KR_IDX[61], "KS_900110"]
    closed = [d for d in KR_US_IDX if d not in KR_IDX]
    assert closed and not pack.tradable["buy"].loc[closed].to_numpy().any()                  # 한국 휴장일은 못 사고판다
    assert 0 not in [j for d in KR_IDX[cut:cut + 40] for j in pack.candidates(d)]
    us = BD.build_us(us_raw({"TEST01": Bars(US_IDX).cut(700), "TEST02": Bars(US_IDX).drop(700)}))
    assert us.delist == {"US_TEST01": US_IDX[699]} and (us.rets["US_TEST01"].iloc[700:] == 0.0).all()
    assert us.tradable["sell"]["US_TEST01"].iloc[700:].all() and not us.tradable["buy"]["US_TEST01"].iloc[700:].any()
    assert not us.tradable["sell"]["US_TEST02"].iloc[700] and us.last[700, 1] == 96.0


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
