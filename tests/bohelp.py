"""추세선 돌파(#808) 시험 도우미: 합성 시세·가짜 저장소·가짜 연결. 인터넷·DB 없음(종목 기호·이름은 모두 가짜: TEST01·가짜종목A)."""
import copy
import json
from datetime import date

import numpy as np
import pandas as pd
from mixhelp import FakeConn, FakeCur

from quant import market_calendar as mc
from quant.dl import members as M
from quant.lab.household import Costs5
from quant.lab.track import rules as R

D = pd.Timestamp
ZERO = Costs5(0.0, 0.0, 0.0)
US_IDX = pd.DatetimeIndex(mc.us_sessions(date(2001, 1, 1), date(2005, 12, 31)))      # 실제 미국 거래일 달력(값은 모두 합성)
US_START, US_END = D("2003-01-02"), D("2005-12-30")
KR_US_IDX = pd.DatetimeIndex(mc.us_sessions(date(2010, 1, 1), date(2014, 1, 31)))
KR_IDX = pd.bdate_range("2010-01-04", "2014-01-31").drop([D("2011-02-03"), D("2011-02-04"), D("2011-12-30"), D("2012-01-23"), D("2012-12-31"), D("2013-12-31"), D("2014-01-01")])
KR_START, KR_END = D("2011-01-03"), D("2013-12-31")


# ---------------------------------------------------------------- 종목 하나의 막대

class Bars:
    """종목 하나의 원래 가격·거래량 배열. 기본은 매일 같은 값(고점·저점 없음)."""

    def __init__(self, idx, px=96.0, vol=1000.0):
        n = len(idx)
        self.idx = idx
        self.o, self.h, self.l, self.c = (np.full(n, float(px)) for _ in range(4))
        self.v, self.f = np.full(n, float(vol)), np.ones(n)
        self.row = np.ones(n, dtype=bool)

    def bar(self, i, o=None, h=None, l=None, c=None, v=None):  # noqa: E741
        for name, x in (("o", o), ("h", h), ("l", l), ("c", c), ("v", v)):
            if x is not None:
                getattr(self, name)[i] = x
        return self

    def flat(self, i, px):
        """i번째 날부터 끝까지 네 가격을 px로."""
        for a in (self.o, self.h, self.l, self.c):
            a[i:] = px
        return self

    def plant(self, s, *, low=95.0, close=99.0, vol=3.0, after=100.0):
        """s일 종가에 신호 하나: 고점 112(s−25)·106(s−15) → s일의 선 97.0, 앞날 종가 96 <= 97.6. 그 뒤는 after로 평평."""
        self.h[s - 25], self.h[s - 15] = 112.0, 106.0
        self.flat(s + 1, after)
        base = self.v[s - 1]
        self.bar(s, o=96.0, h=max(close, 99.5), l=low, c=close, v=base * vol)
        return self

    def scale(self, k):
        """네 가격을 모두 k배(모양은 그대로)."""
        for a in (self.o, self.h, self.l, self.c):
            a *= k
        return self

    def cut(self, i):
        """i번째 날부터 줄이 없음."""
        self.row[i:] = False
        return self

    def drop(self, i):
        self.row[i] = False
        return self

    def halt(self, i):
        """거래정지: 줄은 있고 거래량 0, 시가·고가·저가 0(한국 원자료 모양)."""
        self.v[i] = self.o[i] = self.h[i] = self.l[i] = 0.0
        return self

    def frame(self):
        df = pd.DataFrame({"open": self.o, "high": self.h, "low": self.l, "close": self.c, "adj_factor": self.f, "volume": self.v}, index=self.idx)
        return df[self.row]


def post_bars(idx, s):
    """게시물 모양: s일 돌파(저가 95) → s+1 시가 100 매수 → s+11 목표 110 → 상승 추세선 → s+26 종가 이탈 → s+27 시가 117."""
    b = Bars(idx).plant(s)
    e = s + 1
    for k in range(0, 40):
        c = 102.0 + 0.8 * k
        o = 100.0 if k == 0 else 102.0 + 0.8 * (k - 1)
        b.bar(e + k, o=o, h=c + 0.5, l=min(o, c) - 0.5, c=c)
    b.bar(e + 7, l=101.5)                         # 첫 상승 저점
    b.bar(e + 17, l=108.0)                        # 둘째 상승 저점(확정 e+22) → 선 108 + 0.65 × (k − 17)
    b.bar(e + 25, l=112.0, c=112.5)               # 선 113.2 아래로 종가 이탈
    b.flat(e + 26, 117.0)
    return b


def walk(idx, seed):
    """무작위로 걷는 합성 시세(신호가 여러 번 나게)."""
    rng, n = np.random.default_rng(seed), len(idx)
    b = Bars(idx)
    b.c = 100 * np.cumprod(1 + rng.normal(0.0004, 0.02, n))
    b.o = np.r_[b.c[0], b.c[:-1]] * (1 + rng.normal(0, 0.004, n))
    b.h = np.maximum(b.o, b.c) * (1 + np.abs(rng.normal(0, 0.006, n)))
    b.l = np.minimum(b.o, b.c) * (1 - np.abs(rng.normal(0, 0.006, n)))
    b.v = np.exp(rng.normal(10, 0.6, n))
    return b


def arrays(bars):
    """Bars 목록 → breakout이 받는 T×N 배열 사전(배율 = f)."""
    bars = bars if isinstance(bars, (list, tuple)) else [bars]
    st = lambda f: np.column_stack([f(b) for b in bars])  # noqa: E731
    nan = lambda b, x: np.where(b.row, x, np.nan)  # noqa: E731
    return {"o": st(lambda b: nan(b, b.o * b.f)), "h": st(lambda b: nan(b, b.h * b.f)), "l": st(lambda b: nan(b, b.l * b.f)),
            "c": st(lambda b: nan(b, b.c * b.f)), "turn": st(lambda b: nan(b, b.c * b.v)), "traded": st(lambda b: b.row & (b.v > 0))}


# ---------------------------------------------------------------- 묶음 원자료

def shiller_of(idx, div):
    """일 배당률(상수·시리즈)이 나오도록 하는 실러 월 값: 그달 거래일 수를 곱해 세 달 앞 달에 둔다."""
    d = div if isinstance(div, pd.Series) else pd.Series(float(div), index=idx)
    g = d.groupby(idx.to_period("M"))
    s = g.mean() * g.size()
    return pd.Series(s.to_numpy(dtype=float), index=(s.index - 3).to_timestamp())


def common(idx, spy_ret=None, ratio=None, fx=1000.0, div=0.0):
    """공통 원자료: SPY 일 수익·원/달러·실러 월 배당률(div = 바라는 일 배당률)·SPY 시가 ÷ 종가."""
    ser = lambda x, base: base.copy() if x is None else (x if isinstance(x, pd.Series) else pd.Series(float(x), index=idx))  # noqa: E731
    r = ser(spy_ret, pd.Series(0.0, index=idx)).copy()
    r.iloc[0] = np.nan
    return {"spx": r, "fx": ser(fx, pd.Series(1000.0, index=idx)), "shiller": shiller_of(idx, div),
            "spx_open": ser(ratio, pd.Series(1.0, index=idx)), "dv": "가짜자료"}


def us_raw(bars: dict, *, spells=None, idx=US_IDX, **kw):
    sp = spells if spells is not None else [M.Spell(t, "1996-01-02", None) for t in bars]
    return {"market": "us", "common": common(idx, **kw), "spells": sp, "px": {t: b.frame() for t, b in bars.items()},
            "counts": {"표본": len(bars), "시세 없음": 0}, "dv": "가짜자료"}


def kr_long(bars: dict, mcap=None, tweak=None):
    """코드 → Bars를 한국 원자료 긴 표로. ret = 종가 등락률(거래정지 0), chg = 종가 − 기준가, shares = 1000. Bars에 ret·chg·shares·cap 배열을 달면 그 값을 쓴다."""
    parts = []
    for i, (code, b) in enumerate(bars.items()):
        ret = np.r_[0.0, b.c[1:] / b.c[:-1] - 1.0]
        ret = getattr(b, "ret", ret)
        mc_ = getattr(b, "cap", (mcap or {}).get(code, 1000.0 - i))
        parts.append(pd.DataFrame({"date": b.idx, "code": code, "name": f"가짜종목{chr(65 + i % 26)}", "market": "KOSPI", "ret": ret, "open": b.o, "high": b.h,
                                   "low": b.l, "close": b.c, "chg": getattr(b, "chg", b.c - b.c / (1.0 + ret)), "volume": b.v, "value": b.c * b.v,
                                   "shares": getattr(b, "shares", 1000.0), "mcap": mc_})[b.row])
    df = pd.concat(parts, ignore_index=True)
    return tweak(df) if tweak else df


def kr_raw(bars: dict, *, k=None, idx=KR_US_IDX, mcap=None, tweak=None, **kw):
    cal = next(iter(bars.values())).idx
    lvl = pd.Series(100.0, index=cal) if k is None else k
    return {"market": "kr", "common": common(idx, **kw), "kr_px": kr_long(bars, mcap, tweak), "kr_cal": cal, "k": lvl, "counts": {}, "dv": "가짜자료"}


def up(idx, r=0.0005):
    """매일 r씩 오르는 수익(시장 필터가 열린 상태를 만들 때)."""
    return pd.Series(float(r), index=idx)


# ---------------------------------------------------------------- 가짜 저장소·연결(읽기 시험)

LOAD_IDX = pd.DatetimeIndex(mc.us_sessions(date(2000, 1, 3), date(2025, 6, 30)))


class Store:
    """R2 흉내: 이름 → 바이트·표·사전. asked에 읽은 이름을 남긴다."""

    def __init__(self, blobs=None, frames=None, jsons=None, boom=()):
        self.blobs, self.frames, self.jsons, self.boom, self.asked = blobs or {}, frames or {}, jsons or {}, set(boom), []

    def _look(self, name):
        self.asked.append(name)
        if name in self.boom:
            raise RuntimeError(f"읽기 실패(가짜) {name}")

    def get(self, name):
        self._look(name)
        if name in self.blobs:
            return self.blobs[name]
        return json.dumps(self.jsons[name]).encode() if name in self.jsons else None

    def get_json(self, name, default=None):
        self._look(name)
        return self.jsons.get(name, default)

    def get_frame(self, name):
        self._look(name)
        f = self.frames.get(name)
        return None if f is None else f.copy()


class Conn:
    """DB 흉내: SPY 수정 종가·SPY 시가·원/달러만 답하고 나머지 질의는 실패시킨다. sqls에 (질의, 인자)를 남긴다."""

    def __init__(self, idx=LOAD_IDX, *, spy_open=True, open_gap=None, fx_until=None, spy_rows=None, fx_bump=None, open_bump=None):
        self.fx_bump, self.open_bump = (None if x is None else D(x) for x in (fx_bump, open_bump))         # 그날 값만 1% 바꿈
        self.idx, self.spy_open, self.open_gap, self.fx_until, self.spy_rows, self.sqls = idx, spy_open, open_gap, fx_until, spy_rows, []

    def cursor(self):
        return _Cur(self)


class _Cur:
    def __init__(self, db):
        self.db, self.rows = db, []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        db, s = self.db, " ".join(sql.split())
        db.sqls.append((s, params))
        px = 100.0 * np.cumprod(np.full(len(db.idx), 1.0002))
        if "macro_series" in s:
            days = db.idx if db.fx_until is None else db.idx[db.idx <= D(db.fx_until)]
            self.rows = [(d.date(), 1010.0 if d == db.fx_bump else 1000.0) for d in days]
        elif "prices_daily" in s and "p.open" in s:
            gap = None if db.open_gap is None else D(db.open_gap)
            self.rows = [] if not db.spy_open else [(d.date(), None if d == gap else float(x) * (0.989 if d == db.open_bump else 0.999), float(x)) for d, x in zip(db.idx, px)]
        elif "prices_daily" in s:
            self.rows = [("SPY", d.date(), float(x)) for d, x in zip(db.idx, px)] if db.spy_rows is None else db.spy_rows
        else:
            raise AssertionError(f"모르는 SQL: {s[:40]}")

    def fetchall(self):
        return list(self.rows)


def ff_frames(idx=LOAD_IDX):
    """TD.load가 읽는 켄 프렌치 시장 파일·실러 표(합성)."""
    ff = pd.concat([pd.DataFrame({"date": idx, "freq": "D", "section": "가짜", "series": s, "value": v}) for s, v in (("Mkt-RF", 0.0002), ("RF", 0.0))],
                   ignore_index=True)
    months = pd.date_range("1999-01-01", "2025-12-01", freq="MS")
    sh = pd.concat([pd.DataFrame({"date": months, "series": s, "value": v}) for s, v in (("P", 1000.0), ("D", 20.0))], ignore_index=True)
    return {f"ff/{R.MKT_FILE}.parquet": ff, f"longrun/{R.SHILLER_NAME}.parquet": sh}


def file_frame(b, idx):
    """Bars → R2 prices/<기호>.parquet 모양(날짜는 글자)."""
    f = b.frame().reset_index(names="date")
    return f.assign(date=[str(x.date()) for x in f["date"]])


def us_store(n=3, end="2023-03-31", tweak=None):
    """표본 n종목이 모두 있는 정상 저장소. tweak(store)로 하나씩 망가뜨린다."""
    idx = LOAD_IDX[LOAD_IDX <= D(end)]
    syms = [f"TEST{i:02d}" for i in range(1, n + 1)]
    frames, man = ff_frames(), {}
    for i, t in enumerate(syms):
        b = Bars(idx, 50.0 + i)
        b.h[600], b.h[620] = 60.0 + i, 58.0 + i
        frames[f"prices/{t}.parquet"] = f = file_frame(b, idx)
        man[t] = {"first": f["date"].min(), "last": f["date"].max(), "rows": len(f)}
    text = "ticker,start_date,end_date\n" + "\n".join(f"{t},1996-01-02," for t in syms)
    st = Store({"members.csv": text.encode()}, frames, {"manifest.json": man, "ff/manifest.json": {}})
    if tweak:
        tweak(st)
    return st


def kr_store(df, *, k_days=None, tweak=None):
    """한국 주식 달 파일 + 코스피200 지수·ETF 표(합성)."""
    frames, man = ff_frames(), {}
    for ym, g in df.groupby(df["date"].dt.strftime("%Y-%m")):
        frames[f"kr/px/{ym}.parquet"] = g.reset_index(drop=True)
        man[ym] = 1
    days = pd.DatetimeIndex(sorted(df["date"].unique())) if k_days is None else k_days
    lv = 100.0 * np.cumprod(np.full(len(days), 1.0003))
    idx = pd.DataFrame({"date": days, "cls": "KOSPI", "name": "코스피 200", "close": lv, "ret": np.nan, "open": np.nan, "high": np.nan, "low": np.nan,
                        "volume": 1.0, "value": 1.0, "mcap": 1.0})
    etf = pd.DataFrame({"date": days, "code": "069500", "name": "가짜대표200", "close": lv, "nav": lv, "ret": np.nan, "net_assets": 1.0, "index_name": "",
                        "index_close": np.nan, "value": 1.0, "shares": 1.0})
    jsons = {"kr/px/manifest.json": man, "ff/manifest.json": {}}
    for nm, t in (("idx", idx), ("etf", etf)):
        jsons[f"kr/{nm}/manifest.json"] = {str(y): 1 for y in sorted({x.year for x in days})}
        for y, g in t.groupby(t["date"].dt.year):
            frames[f"kr/{nm}/{y}.parquet"] = g.reset_index(drop=True)
    st = Store({}, frames, jsons)
    if tweak:
        tweak(st)
    return st


# ---------------------------------------------------------------- 확인·관문 시험용 묶음(구간 2개, 신호·체결이 여러 번 있음)

BO_YEARS = {"us": [2003, 2004], "kr": [2011, 2012]}
US_LONG = pd.DatetimeIndex(mc.us_sessions(date(2001, 1, 1), date(2006, 12, 31)))
KR_US_LONG = pd.DatetimeIndex(mc.us_sessions(date(2009, 6, 1), date(2014, 12, 31)))
KR_LONG = pd.bdate_range("2009-06-01", "2015-01-30")
BO_WORDS = ("TEST", "가짜종목", "US_", "KS_", *(f"9{i:04d}0" for i in range(1, 13)))      # 합성 종목의 코드·이름 — 공개 산출물에 나오면 안 된다


def calm_walk(idx, seed, drift=0.0006):
    """고점 가까이에서 신호가 자주 나는 합성 시세(변동이 작고 오르는 쪽)."""
    rng, n = np.random.default_rng([7, seed]), len(idx)
    b = Bars(idx)
    b.c = 100 * np.cumprod(1 + rng.normal(drift, 0.012, n))
    b.o = np.r_[b.c[0], b.c[:-1]] * (1 + rng.normal(0, 0.002, n))
    b.h = np.maximum(b.o, b.c) * (1 + np.abs(rng.normal(0, 0.004, n)))
    b.l = np.minimum(b.o, b.c) * (1 - np.abs(rng.normal(0, 0.004, n)))
    b.v = np.exp(rng.normal(10, 0.7, n))
    return b


def ramp_after_signal(idx, seed, drift=0.0):
    """대표 판이 네 기준을 모두 이기는 모양: 홀수 종목만 신호가 한 번 나고 그 뒤 60일 오른다(짝수 종목은 평평 — 맞수가 고르면 얻는 것이 없음)."""
    b = Bars(idx)
    if seed % 2 == 0:
        return b
    s = 780 + 25 * seed                          # 두 구간에 모두 들어가는 날(셋째 해 뒤)
    b.plant(s)
    for k in range(60):
        o, c = 100.0 + 2.0 * max(k - 1, 0), 100.0 + 2.0 * k
        b.bar(s + 1 + k, o=o, h=c + 0.5, l=min(o, c) - 0.5, c=c)
    return b.flat(s + 61, 218.0)


def bo_raw(market="us", *, n=12, drift=0.0006, spy=0.0004, make=calm_walk, **kw):
    """관문·확인 시험용 원자료. 미국에는 편출된 종목과 나중에 편입된 종목이 하나씩 있다."""
    idx = US_LONG if market == "us" else KR_US_LONG
    r = np.random.default_rng(11).normal(spy, 0.006, len(idx))
    kw = {"spy_ret": pd.Series(r, index=idx), "fx": pd.Series(1100.0 + 40 * np.sin(np.arange(len(idx)) / 90), index=idx), "div": 0.00007, "ratio": 0.999, **kw}
    if market == "us":
        bars = {f"TEST{i:02d}": make(idx, i, drift) for i in range(1, n + 1)}
        names = list(bars)
        sp = [M.Spell(t, "1996-01-02", None) for t in names[:-2]] + [M.Spell(names[-2], "1996-01-02", "2005-03-01"), M.Spell(names[-1], "2004-06-01", None)]
        return us_raw(bars, idx=idx, spells=sp, **kw)
    bars = {f"9{i:04d}0": make(KR_LONG, i, drift) for i in range(1, n + 1)}
    k = pd.Series(100 * np.cumprod(1 + np.random.default_rng(12).normal(spy, 0.006, len(KR_LONG))), index=KR_LONG)
    return kr_raw(bars, idx=idx, **{"k": k, **kw})


def bo_pack(market="us", **kw):
    from quant.lab.track import bodata as BD
    return BD.build(bo_raw(market, **kw))


class BoStore:
    """R2 흉내: 관문 결과(gates.json)를 돌려주고, 저장한 것은 puts에 차례로는 log에 남긴다. calls = 모든 읽기·복사·저장의 (일, 이름) 기록. old = 처음부터 있던 파일(첫 실행의 결과 등)."""

    def __init__(self, gates=None, boom=(), fail_put=(), old=None, fail_copy=None):
        self.gates, self.boom, self.fail_put, self.puts, self.log = gates, set(boom), set(fail_put), {}, []
        self.old, self.fail_copy, self.calls = dict(old or {}), fail_copy, []

    def _has(self, key):
        return self.puts if key in self.puts else self.old if key in self.old else None

    def get_json(self, key, default=None):
        self.calls.append(("get_json", key))
        if key in self.boom:
            raise RuntimeError("읽기 실패(가짜)")
        if key == "lab/track/gates.json":
            return self.gates
        return self._has(key)[key] if self._has(key) is not None else default

    def get(self, key):
        self.calls.append(("get", key))
        return None

    def get_frame(self, key):
        self.calls.append(("get_frame", key))
        return None

    def exists(self, key):
        self.calls.append(("exists", key))
        return self._has(key) is not None

    def copy(self, key, new):
        self.calls.append(("copy", key))
        if self.fail_copy is not None:
            raise self.fail_copy
        if self._has(key) is None:
            return False
        self.old[new] = json.loads(json.dumps(self._has(key)[key]))
        return True

    def did(self, what):
        return [k for w, k in self.calls if w == what]

    def put_json(self, key, obj):
        self.calls.append(("put_json", key))
        if key in self.fail_put:
            raise OSError("저장 실패(가짜)")
        self.puts[key] = json.loads(json.dumps(obj))
        self.log.append((key, self.puts[key]))


PLATES7 = ("P", "PA", "PB", "H", "S", "W_M", "W_Q")
PERIOD_DEF = "CHECK ((period = ANY (ARRAY['oos'::text, 'oos_us'::text, 'oos_mix'::text])))"


def ledger_row(strategy, *, period="oos_mix", final=False, **metrics):
    return {"strategy": strategy, "params": {}, "period": period, "metrics": metrics, "final": final}


def first_run(*ids):
    """무효가 된 첫 실행의 장부: id마다 잠금 1줄 + 판 7줄(값은 가짜)."""
    return [r for i in ids for r in (ledger_row(f"{i}_OOS_LOCK", locked=True), *(ledger_row(f"{i}_OOS_{p}", mean=0.5, n_windows=2, error=None) for p in PLATES7))]


class BoSql:
    """커서에 섞는 것: 확인 실행기의 준비 점검·무효 표시·누적 시도 문장. 문장의 이름·조건·표시 글자를 읽어 그대로 따른다. db.said에 한 일을 남긴다."""
    rowcount = -1

    def execute(self, sql, params=None):
        s, db = " ".join(sql.split()), self.db
        what = ("제약" if "pg_constraint" in s else "권한" if "has_table_privilege" in s else "옛 줄" if "group by strategy" in s
                else "표시" if s.startswith("update experiments") else "누적" if "strategy <> all(%s)" in s else None)
        if what is None:
            return super().execute(sql, params)
        db.said.append(what)
        if what in db.fail:
            raise db.fail[what]
        if what == "제약":
            self.rows = [(d,) for d in db.defs]
        elif what == "권한":
            assert "'insert'" in s and "'update'" in s
            self.rows = [tuple(db.grants)]
        elif what == "옛 줄":
            assert "metrics" not in s                                    # 옛 줄의 값은 고르지 않는다
            mine = [r for r in db.rows if r["strategy"] in params[0]]
            self.rows = [(n, sum(r["strategy"] == n for r in mine), sum(r["strategy"] == n and r["period"] == "oos_mix" and not r["final"] for r in mine))
                         for n in sorted({r["strategy"] for r in mine})]
        elif what == "누적":
            assert "not final" in s and "'%%!_LOCK'" in s
            self.rows = [(sum(1 for r in db.rows if not r["final"] and not r["strategy"].endswith("_LOCK") and r["strategy"] not in params[0]),)]
        else:
            assert "returning" not in s and "period = 'oos_mix' and not final and not (metrics ? 'void')" in s
            add = json.loads(s.split("metrics || '")[1].split("'::jsonb")[0])
            hit = [r for r in db.rows if r["strategy"] in params[0] and r["period"] == "oos_mix" and not r["final"] and "void" not in r["metrics"]]
            for r in hit:
                r["metrics"] = {**r["metrics"], **add}
            self.rowcount = len(hit)


class BoCur(BoSql, FakeCur):
    pass


class BoConn(FakeConn):
    """첫 실행의 줄이 이미 있는 장부. added·locks·lines는 이번 시험에서 더한 줄만. fail = {한 일: 예외}, defs = 구간 제약 정의, grants = (넣기, 고치기) 권한.
    commit한 것만 확정이다: 진짜 연결이 닫힐 때처럼 drop()을 부르면 커밋하지 않은 변경이 사라진다."""

    def __init__(self, rows=None, *, defs=(PERIOD_DEF,), grants=(True, True), fail=None):
        super().__init__()
        self.rows = first_run("TK_RULE_10", "TK_RULE_11") if rows is None else list(rows)
        self.base, self.defs, self.grants, self.fail, self.said = len(self.rows), defs, grants, dict(fail or {}), []
        self.kept = copy.deepcopy(self.rows)

    def cursor(self):
        return BoCur(self)

    def commit(self):
        self.kept = copy.deepcopy(self.rows)

    def drop(self):
        """연결이 닫힘: 마지막 커밋으로 되돌아간다."""
        self.rows[:] = copy.deepcopy(self.kept)
        return self

    @property
    def added(self):
        return self.rows[self.base:]

    def locks(self):
        return [r["strategy"] for r in self.added if r["strategy"].endswith("_LOCK")]

    def lines(self):
        return [r for r in self.added if not r["strategy"].endswith("_LOCK")]


def cut_ok():
    """누수 관문을 통과했다는 가짜 기록. dv = 이 파일의 합성 묶음의 자료 버전."""
    from quant.lab.track import cutcheck as CC
    return {"ok": True, "ver": CC.VERSION, "dv": "가짜자료|가짜자료"}


def gates_ok(*ids, n_random=200, code="CODE"):
    return {"sha": code, "tests": {i: {"pass": True, "time": {"ok": True, "n_random": n_random}, "cut": cut_ok()} for i in ids}}
