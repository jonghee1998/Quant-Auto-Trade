"""날짜 잘라 비교 관문(cutcheck) 시험 자료: 가짜 종목 19~20개에 거래정지·상장폐지·재개(기준가·주식수 바뀜)·지수 편입/제외·하루 구멍·종일 하한가·종가가 고가와 저가 밖인 날을 섞은 합성 시세, 구간 하나(달 첫 거래일에 시작해 달 끝 둘과 연말을 낀 약 47거래일).

- 신호(대표 판까지)는 bohelp.Bars.plant가 심은 날에 난다: 손절선 95, 다음 날 시가 100 매수, 목표 110.
- 환율이 구간 초에 크게 뛰어(세 배) SPX가 넘쳐 나고, 달 끝에 판 SPX의 이익으로 연말 세금이 생긴다. 연말 거래일에 한 번 더 뛰어 교체일의 W 손절이 켜진다.
"""
from datetime import date

import numpy as np
import pandas as pd
from bohelp import Bars, D, calm_walk, kr_raw, us_raw

from quant import market_calendar as mc
from quant.dl import members as M
from quant.lab.track import cutcheck as CC

US_CUT = pd.DatetimeIndex(mc.us_sessions(date(2003, 8, 1), date(2005, 3, 31)))
US_SPAN = (D("2004-11-01"), D("2005-01-06"))
KR_US_CUT = pd.DatetimeIndex(mc.us_sessions(date(2010, 7, 1), date(2012, 3, 30)))
KR_CUT = pd.bdate_range("2010-07-01", "2012-03-30").drop([D("2011-02-03"), D("2011-02-04"), D("2011-09-12"), D("2011-09-13"), D("2011-12-30"), D("2012-01-23"), D("2012-01-24")])
KR_SPAN = (D("2011-11-01"), D("2012-01-06"))
SPAN = {"us": US_SPAN, "kr": KR_SPAN}
WORDS = ("TEST", "가짜종목", "US_", "KS_", "바뀐", "새이름", *(f"9{i:03d}00" for i in range(1, 21)))
KR_FX_JUMP, KR_FX_END = D("2011-11-03"), D("2011-12-30")


def moving(idx, s, **kw):
    """s일에 신호, 그 뒤로 날마다 조금씩 움직이는 종목(고가 > 저가라 종가를 바꿀 수 있음)."""
    b = Bars(idx).plant(s, **kw)
    n = len(idx) - s - 1
    c = 100.0 + 0.2 * np.where(np.arange(n) % 2 == 0, 1.0, -1.0)
    b.o[s + 1:], b.c[s + 1:], b.h[s + 1:], b.l[s + 1:] = 100.0, c, 100.7, 99.3
    return b


def shift(b, i, k):
    """i번째 날부터 네 가격에 k를 곱한다."""
    for a in (b.o, b.h, b.l, b.c):
        a[i:] *= k
    return b


def _shared(idx, w):
    """두 시장이 같이 쓰는 종목 모양. w = 구간 첫날의 번호."""
    out = {"장중손절": moving(idx, w + 2), "구멍": moving(idx, w + 1), "폐지": moving(idx, w + 3).cut(w + 9), "정지": moving(idx, w + 4), "목표": moving(idx, w + 5), "갭목표": moving(idx, w + 6),
           "앞신호1": moving(idx, w - 10), "앞신호2": moving(idx, w - 20), "편입": moving(idx, w + 9), "제외": moving(idx, w - 5), "늦은신호": moving(idx, w + 26), "걷기": calm_walk(idx, 3),
           "이미폐지": Bars(idx, 90.0).cut(w - 30), "새상장": Bars(idx, 80.0)}
    out["장중손절"].bar(w + 8, l=94.0, c=101.0, h=101.5)
    out["구멍"].drop(w + 6)
    for i in range(3):
        out["구멍"].drop(w + 12 + i)
    b = out["목표"]
    b.bar(w + 10, h=111.0, c=109.0)
    shift(b, w + 11, 1.09)
    b.bar(w + 16, l=106.0)
    b.bar(w + 24, l=107.5)                                      # 오르는 저점 둘 → 상승 추세선
    b.bar(w + 33, l=104.0, c=104.5, h=109.0)                    # 선 아래로 끝남 → 다음 날 시가에 전량 매도
    b = out["갭목표"].bar(w + 6, o=98.5, l=98.0)                # 손절선 98 · 목표 104: 하루 값을 바꾸면 저가가 손절선을 넘나든다
    shift(b, w + 11, 1.06)                                      # 시가 106 >= 목표 104
    b.bar(w + 11, l=104.5, h=107.5)
    out["새상장"].row[:w - 3] = False
    for k, sig in (("깨진손절", 27), ("깨진매수일", 28), ("깨진목표", 27), ("깨진갭손절", 27), ("깨진갭목표", 26)):      # 종가만 고가·저가 밖인 날(CLOSE_OUT)
        out[k] = moving(idx, w + sig)
    out["깨진손절"].bar(w + 30, l=94.0, c=100.9)                 # 손절선에 닿고 종가 > 고가
    out["깨진매수일"].bar(w + 29, l=94.0, c=93.8)               # 산 날 바로 손절, 종가 < 저가
    shift(out["깨진목표"].bar(w + 31, h=111.0, c=111.3), w + 32, 1.09).bar(w + 34, l=99.5, c=99.2)      # 목표에 닿고 종가 > 고가, 그 뒤 매수가 손절선에 닿고 종가 < 저가
    out["깨진갭손절"].bar(w + 32, o=111.0, h=112.0, l=94.0, c=112.3)      # 시가 >= 목표인데 저가 <= 손절선, 종가 > 고가
    shift(out["깨진갭목표"].bar(w + 32, o=111.0, h=112.0, l=104.5, c=104.2), w + 33, 1.06)      # 시가 >= 목표, 종가 < 저가
    return out


CLOSE_OUT = (30, 29, 31, 34, 32)                                # 위에서 종가가 고가·저가 밖인 날(구간 첫날부터 센 번호)


def us_cut_raw():
    """미국 원자료: 편입·제외·멀리 떨어진 두 구간이 섞인 구성종목."""
    idx = US_CUT
    w = idx.get_loc(US_SPAN[0])
    s = _shared(idx, w)
    b = s["정지"]
    for i in (w + 10, w + 11, w + 12):
        b.v[i] = 0.0
    shift(b, w + 13, 0.9)                                       # 다시 거래된 날 시가가 손절선 아래
    names = {k: f"TEST{i + 1:02d}" for i, k in enumerate(s)}
    day = lambda i: str(idx[i].date())  # noqa: E731
    special = {"편입": [("", w + 9, None)], "제외": [("1996-01-02", None, w + 24)], "앞신호2": [("1996-01-02", None, "2001-05-01"), ("2003-08-01", None, None)]}
    spells = []
    for k, t in names.items():
        for start, i, end in special.get(k, [("1996-01-02", None, None)]):
            spells.append(M.Spell(t, start or day(i), end if end is None or isinstance(end, str) else day(end)))
    n = len(idx)
    spy = pd.Series(np.random.default_rng(21).normal(0.0006, 0.005, n), index=idx)
    spy.iloc[[w + 7, idx.get_loc(D("2004-12-31"))]] = 0.13                            # 구간 안에서 W 손절이 켜지는 날(교체일 아님 · 연말 교체일)
    fx = pd.Series(1000.0 + 30 * np.sin(np.arange(n) / 9), index=idx)
    fx.iloc[w + 3:] *= 3.0
    return us_raw({names[k]: b for k, b in s.items()}, spells=spells, idx=idx, spy_ret=spy, fx=fx, div=0.0002, ratio=pd.Series(0.998 + 0.001 * np.cos(np.arange(n)), index=idx))


def kr_cut_raw():
    """한국 원자료: 재개일에 기준가·주식수가 바뀐 종목, 종일 하한가, 달 끝 다음 날에야 시총이 생기는 종목."""
    idx, us = KR_CUT, KR_US_CUT
    w = int(idx.get_loc(KR_SPAN[0]))
    s = _shared(idx, w)
    b = s["정지"]                                               # 사흘 멈췄다가 5주를 1주로 합치고 기준가도 내려 다시 거래된다
    shift(b, w + 13, 4.4)
    b.c[w + 10:w + 13] = b.c[w + 9]
    for i in (w + 10, w + 11, w + 12):
        b.v[i] = b.o[i] = b.h[i] = b.l[i] = 0.0
    b.ret = np.r_[0.0, b.c[1:] / b.c[:-1] - 1.0]
    b.chg = b.c - b.c / (1.0 + b.ret)
    b.ret[w + 13], b.chg[w + 13] = b.c[w + 13] / 450.0 - 1.0, b.c[w + 13] - 450.0
    b.shares = np.where(np.arange(len(idx)) < w + 13, 1000.0, 200.0)
    b = s["하한가"] = moving(idx, w + 7)                         # 종일 하한가 하루, 다음 날은 시가에 팔린다
    b.c[w + 11] = 100.0
    b.bar(w + 12, o=85.0, h=85.0, l=85.0, c=85.0)
    shift(b, w + 13, 0.84)
    b = s["편입"]
    b.cap = np.where(idx <= D("2011-11-30"), 0.0, 990.0)        # 달 끝에는 시총이 없어 12월 후보가 아니다(하루 당기면 들어온다)
    bars = {f"9{i + 1:03d}00": x for i, x in enumerate(s.values())}
    n = len(us)
    fx = pd.Series(1000.0 + 20 * np.sin(np.arange(n) / 9), index=us)
    fx[us >= KR_FX_JUMP] *= 3.0
    fx[us >= KR_FX_END] *= 1.16
    spy = pd.Series(np.random.default_rng(22).normal(0.0004, 0.005, n), index=us)
    k = pd.Series(100 * np.cumprod(1 + np.random.default_rng(23).normal(0.0008, 0.004, len(idx))), index=idx)
    return kr_raw(bars, k=k, idx=us, spy_ret=spy, fx=fx, div=0.0002, ratio=0.997)


def cut_raw(market):
    return us_cut_raw() if market == "us" else kr_cut_raw()


def days_of(market):
    """구간 안의 모든 거래일(한국은 한국·미국 거래일 모두, 끝 날 포함)."""
    a, z = SPAN[market]
    idx = US_CUT if market == "us" else KR_US_CUT.union(KR_CUT)
    return [d for d in idx if a <= d <= z]


def check(raw, days=None, **kw):
    return CC.Check(raw, [SPAN[raw["market"]]], days, **kw)
