"""한국 코스피200(K) 읽기(Fable 설계 #626, RULE_4 한국 확인용). spec.kr_load = kr_load.

- 2010-01~: R2 kr/etf·kr/idx의 KODEX 200 NAV + 분배금 다시 넣기(10차 방식 `round10.kodex_k`).
- 2001-06~2009: 미국 상장 EWY 수정 종가 × 원/달러(DB). 2010~ 겹치는 달 수익 상관 ≥ 0.95일 때만 이음, 미달이면 못 읽음.
- 배당률(일): 2010~ 분배락 날의 (기준 지수 수익 − NAV 수익), 2010 전 EWY 수정계수 변화로 어림. 못 만들면 못 읽음.
- 2025-06-30 뒤 줄은 읽자마자 버린다. 못 읽으면 (빈 표, 빈 표, [이름 목록]) — 이름에 종목 코드·키를 쓰지 않는다.
- DB·R2는 주입받는다(conn·store). 테스트는 가짜로 돌린다.
"""
from __future__ import annotations

import dataclasses
import re

import numpy as np
import pandas as pd

from quant.lab.track import data as TD
from quant.lab.track import rules as R

K_COL = "K"
EWY = "EWY"
EWY_START = pd.Timestamp("2001-06-01")
K_START = pd.Timestamp("2010-01-01")
MIN_CORR = 0.95
MIN_OVERLAP_MONTHS = 24
_EWY_SQL = """select p.date, p.close, p.adj_factor from prices_daily p join instruments i on i.id = p.instrument_id
              where i.market = 'US' and i.code = %s and p.date <= %s order by p.date"""


def _empty(why: list[str]):
    return pd.DataFrame(), pd.DataFrame(), why


def _k_frames(store):
    from quant.kr import krx_index as KI
    return KI.load(store, "idx"), KI.load(store, "etf")


def _upto(df, t):
    """날짜 열이 있는 긴 표에서 t 뒤 줄을 버린다(t가 None이면 그대로)."""
    return df if t is None else df[pd.to_datetime(df["date"]) <= t]


def _k_levels(store, t=None, frames=None):
    """→ (K 총수익 수준, 분배락 날 배당률 시리즈) 또는 (None, None, 이유). t를 주면 그날까지의 입력만으로 다시 만든다(관문의 날짜 잘라 비교)."""
    from quant.forecast import round10 as R10
    idx, etf = frames if frames is not None else _k_frames(store)
    idx, etf = _upto(idx, t), _upto(etf, t)
    k, _info = R10.kodex_k(idx, etf)
    if k is None or len(k) < 250:
        return None, None, "한국 K 자료 없음"
    k_tr, k_px, _ = R10.k_series(idx)
    ref = k_tr if k_tr is not None else R10.proxy_k(k_px)
    gap = -0.003 if k_tr is not None else -0.001
    kx = etf[etf["code"] == "069500"]
    nav = kx.assign(date=pd.to_datetime(kx["date"])).groupby("date")["nav"].last().astype(float).sort_index()
    j = pd.concat([nav, ref], axis=1, keys=["n", "r"]).dropna()
    rn, rr = j["n"].pct_change(), j["r"].pct_change()
    dist = (rn - rr) < gap
    div = (rr - rn).where(dist, 0.0).fillna(0.0).clip(lower=0.0)
    return k[k.index <= R.LAST], div[div.index <= R.LAST], None


def _ewy(conn, lag=0, t=None, fx=None, read=None):
    """EWY 수정 종가 × 원/달러 수준, 일 배당률 어림. → (수준, 배당률, 이유).
    lag=1이면 날 d의 원화 환산에 d−1 환율을 쓴다(점수용: 공식 환율은 다음 날 나온다). t를 주면 그날까지의 입력만 쓴다.
    fx(날짜 색인 환율)를 주면 DB 환율 대신 쓴다(관문의 환율 흔들기). read = (EWY 줄, 환율 줄) 미리 읽은 것."""
    rows = read[0] if read is not None else TD._rows(conn, _EWY_SQL, (EWY, R.LAST.date()))
    if not rows:
        return None, None, "한국 이음 자료 없음"
    df = pd.DataFrame(rows, columns=["date", "close", "adj_factor"])
    df["date"] = pd.to_datetime(df["date"])
    df = df[(df["date"] <= R.LAST) & (df["date"] >= EWY_START)]
    if t is not None:
        df = df[df["date"] <= t]
    df = df.drop_duplicates("date", keep="last").set_index("date").sort_index()
    close = pd.to_numeric(df["close"], errors="coerce").astype(float)
    adjf = pd.to_numeric(df["adj_factor"], errors="coerce").astype(float)
    adj = close * adjf
    ok = np.isfinite(adj) & (adj > 0) & np.isfinite(close) & (close > 0)
    if ok.sum() < 250 or ok.mean() < 0.99:
        return None, None, "한국 이음 자료 부족"
    adj, close = adj[ok], close[ok]
    if fx is not None:
        obs = pd.Series(fx).dropna().astype(float)
    else:
        f = read[1] if read is not None else TD._rows(conn, TD._FX_SQL, (R.FX_SERIES, R.LAST.date()))
        if not f:
            return None, None, "한국 이음 환율 없음"
        fxr = pd.DataFrame(f, columns=["date", "value"]).dropna()
        obs = pd.Series(fxr["value"].astype(float).to_numpy(), index=pd.DatetimeIndex(pd.to_datetime(fxr["date"])))
    obs = obs[~obs.index.duplicated(keep="last")].sort_index()
    if t is not None:
        obs = obs[obs.index <= t]
    fxd = TD._fx_on_calendar(obs, adj.index)
    if fxd.isna().any():
        return None, None, "한국 이음 환율 빈 날"
    if lag:
        fxd = fxd.shift(int(lag)).fillna(fxd.iloc[0])
    lvl = adj * fxd
    pr_ret = (close * fxd).pct_change()
    tot_ret = lvl.pct_change()
    div = (((1 + tot_ret) / (1 + pr_ret)) - 1.0).where(lambda s: s > 1e-6, 0.0).fillna(0.0).clip(lower=0.0)
    if not np.isfinite(div.to_numpy()).all():
        return None, None, "한국 이음 배당 못 만듦"
    return lvl, div, None


def _month_corr(a: pd.Series, b: pd.Series) -> tuple[float, int]:
    ma = a.groupby(a.index.to_period("M")).last().pct_change()
    mb = b.groupby(b.index.to_period("M")).last().pct_change()
    j = pd.concat([ma, mb], axis=1, keys=["a", "b"]).dropna()
    j = j[j.index >= K_START.to_period("M") + 1]
    if len(j) < 2:
        return float("nan"), len(j)
    return float(j["a"].corr(j["b"])), len(j)


# ---------------------------------------------------------------- 통합 판(Fable 설계 #701): 한국 ETF·주식 읽기
# 공개 산출물에는 건수·날짜만. 종목 코드·이름은 메모리 안에서만 쓰고 이름 목록(bad)에도 넣지 않는다.

ETF_WIN = 60                     # 거래대금 중앙값 창(거래일) — s2.WINDOW와 같음
ETF_MIN_VALUE = 5e7              # 중앙값 5천만 원 이상 — s2.MIN_VALUE와 같음
ETF_MIN_YEARS = 1                # 상장 1년 이상
STOCK_TOP_N = 200
ETF_EXCLUDE_WORDS = ("레버리지", "인버스", "2X", "3X", "(H)", "커버드",                       # 레버리지·인버스·환헤지·커버드콜
                     "합성H", "채권", "국채", "국고채", "회사채", "금리", "머니마켓", "KOFR", "MMF", "단기통안", "통안", "유동자금",   # 환헤지·주식형이 아닌 것
                     "골드", "금현물", "은선물", "원유", "구리", "달러", "엔선물", "통화", "REIT", "리츠",
                     "은행채", "금융채", "국공채", "특수채", "공사채", "단기채", "중기채", "장기채", "물가채", "종합채", "크레딧", "하이일드",   # 채권 표기
                     "양도성예금", "CD금리", "CD91", "SOFR", "TDF", "TRF", "TARGETDATE", "혼합", "자산배분", "멀티에셋",                    # 단기금융·혼합형
                     "농산물", "원자재", "상품선물",                                                                                        # 원자재
                     "전단채", "사채", "국고", "신종자본")                                                                                   # '채권' 글자가 없는 채권 표기
BRAND_WORDS = ("S&P", "다우존스", "DOWJONES", "RUSSELL", "러셀")   # 지수 회사 이름: 한국 표시(KOREA_RE)가 있으면 국내 지수, 없으면 해외 지수
FOREIGN_WORDS = ("미국", "나스닥", "NASDAQ", "PHLX", "필라델피아",
                 "중국", "차이나", "CHINA", "CHINEXT", "CSI", "항셍", "HANGSENG", "홍콩", "HONGKONG", "일본", "JAPAN", "JPX", "니케이", "NIKKEI", "TOPIX", "인도", "INDIA", "베트남", "VIETNAM",
                 "유럽", "EURO", "독일", "GERMANY", "선진국", "신흥국", "이머징", "EMERGING", "MSCIEM", "MSCIACWI", "글로벌", "GLOBAL", "WORLD", "월드", "대만", "TAIWAN",
                 "브라질", "BRAZIL", "라틴", "LATIN", "멕시코", "MEXICO", "러시아", "RUSSIA", "필리핀", "PHILIPPINES", "싱가포르", "SINGAPORE", "심천",
                 "인도네시아", "INDONESIA", "터키", "TURKEY", "동남아", "아시아", "ASIA", "ADR",
                 "엔비디아", "테슬라", "애플", "구글", "마이크로소프트", "버크셔", "TSMC")   # 해외 기업 묶음(밸류체인 등)
# 공백을 지운 글자열에서 부분 글자로 찾으므로, 국내 이름의 일부가 될 수 있는 낱말은 앞뒤 글자를 같이 본다(낱말 → 정규식)
WORD_GUARD = {
    "니케이": "(?<!커뮤)니케이",                                                                              # 커뮤니케이션
    "글로벌": "(?<!코스닥)(?<!KOSDAQ)글로벌", "GLOBAL": "(?<!코스닥)(?<!KOSDAQ)GLOBAL",                        # 코스닥 글로벌(국내 지수)
    "아시아": "아시아(?!나)", "ASIA": "ASIA(?!NA)", "인도": "(?<!할)인도", "EURO": "(?<!N)EURO|EUROP",        # 아시아나 · 할인 도소매 · NEURO
    "애플": "(?<!파인)애플",
    "리츠": "(?<!메)리츠", "통화": "(?<![유교])통화", "통안": "(?<![유교])통안", "원유": "원유(?![통틸])",     # 메리츠 · 유통 화장품 · 교통 안전 · 병원 유통·자원 유틸리티
    "국고": "국고(?!배당)", "금융채": "금융채(?!널)", "특수채": "특수채(?!널)", "종합채": "종합채(?!널)",      # 한국 고배당 · 종합 채널
}
BRAND_RE = re.compile(r"(?:" + "|".join(BRAND_WORDS) + r")(?!\d{3})")          # S&P500·러셀2000처럼 번호가 붙으면 한국 표시가 있어도 해외
KOREA_RE = re.compile(r"(?<!(?<!IND)EX)(?<!(?<!IND)EX-)KOREA|(?:코리아|한국)(?!제외)|KRX|코스피|코스닥|KOSPI|KOSDAQ")   # ex-Korea·한국 제외는 한국 표시가 아님(Index Korea는 맞음)
DOMESTIC_THEME_RE = re.compile("중국(?:내수|소비)테마")                          # FnGuide 중국내수테마: 중국 소비로 돈 버는 국내 상장 종목 지수
K_INDEX_NAMES = frozenset({"코스피200", "코스피200TR"})   # 코스피200 본지수와 그 TR은 K 후보와 같아 뺀다. '코스피 200 건설' 같은 섹터·규모 지수는 다른 지수라 후보


def _norm(s) -> str:
    return "" if s is None or (isinstance(s, float) and s != s) else str(s).replace(" ", "").upper()


def fill_life(ret: pd.DataFrame, started: pd.DataFrame | None = None) -> pd.DataFrame:
    """일 수익표 → 상장 뒤 빈 날은 0(휴장·거래정지·상장폐지 뒤는 마지막 값 그대로), 상장 전은 NaN."""
    st = ret.notna().cummax() if started is None else started.cummax()
    return ret.fillna(0.0).where(st)


def _words_re(words) -> re.Pattern:
    return re.compile("|".join(WORD_GUARD.get(w, re.escape(w)) for w in words))


_EXCLUDE_RE, _FOREIGN_RE = _words_re(ETF_EXCLUDE_WORDS), _words_re(FOREIGN_WORDS + BRAND_WORDS)


def excluded_etf(name, index_name) -> bool:
    """한국 주식형이 아닌 ETF인가(이름·기초지수 글자로 판정). 지수 회사 이름은 기초지수에 한국 표시가 있으면 둘 다 국내로 보고,
    한국 표시가 ETF 이름에만 있으면 이름 안의 것만 국내로 본다(기초지수는 해외 S&P 지수일 수 있어서)."""
    n, i = _norm(name), _norm(index_name)
    if _EXCLUDE_RE.search(n) or _EXCLUDE_RE.search(i):
        return True
    k_index = KOREA_RE.search(i) is not None
    if k_index:
        i = BRAND_RE.sub("|", i)
    if k_index or KOREA_RE.search(n):
        n = BRAND_RE.sub("|", n)
    return any(_FOREIGN_RE.search(DOMESTIC_THEME_RE.sub("|", s)) for s in (n, i))


def is_common_name(code, name) -> bool:
    """보통주 판정(통합 판): 코드 끝자리 0 · 스팩·기업인수목적·리츠 이름 제외('메리츠'는 리츠가 아님) · 이름이 비면 단정 못 해 False."""
    if not isinstance(name, str) or not name.strip() or not str(code).endswith("0"):
        return False
    return re.search(r"스팩|기업인수목적|(?<!메)리츠", name) is None


def kr_etf_read(store):
    """한국 ETF 긴 표 읽기(R2 kr/etf_all) → (긴 표, 못 읽은 이름 목록). 못 읽으면 ({}, [이름]) — 부르는 쪽은 '자료 대기'. 2025-06-30 뒤 줄은 만들 때 버린다."""
    try:
        man = store.get_json("kr/etf_all/manifest.json", {})
        if not isinstance(man, dict) or any(v is not None and (isinstance(v, bool) or not isinstance(v, (int, float))) for v in man.values()):
            return {}, ["한국 ETF 받은 목록 없음"]
        years = sorted({int(k[:4]) for k, v in man.items() if v and v > 0 and int(k[:4]) <= R.LAST.year})
        if not years:
            return {}, ["한국 ETF 받은 목록 없음"]
        parts, bad = [], []
        for y in years:
            f = store.get_frame(f"kr/etf_all/{y}.parquet")
            if f is None or not len(f):
                bad.append(f"kr/etf_all/{y}.parquet 없음")                  # 목록에 있는 해의 파일이 없으면 조용히 건너뛰지 않는다
            else:
                parts.append(f)
        if bad:
            return {}, bad
        df = pd.concat(parts, ignore_index=True)
    except Exception as e:  # noqa: BLE001
        return {}, [f"한국 ETF 읽기 실패({type(e).__name__})"]
    return df, []


def kr_etf_load(conn, store):
    """한국 ETF(R2 kr/etf_all) → (자료 사전, 못 읽은 이름 목록). 못 읽으면 ({}, [이름]) — 부르는 쪽은 '자료 대기'.
    자료 사전: ret(총수익 일 수익, 상장 뒤 빈 날 0) · div(분배금 다시 넣은 일 비율) · value(거래대금) · tradable(종가 있고 거래대금>0) ·
    name·index_name(날짜×코드, 앞으로 채움) · first(코드별 처음 본 날). 2025-06-30 뒤 줄은 읽자마자 버린다. conn은 쓰지 않는다."""
    df, bad = kr_etf_read(store)
    return ({}, bad) if bad else kr_etf_make(df)


def kr_etf_make(df):
    """한국 ETF 긴 표(날짜·코드·이름·종가·NAV·기초지수·거래대금) → (자료 사전, 못 읽은 이름 목록). 관문은 t까지 자른 긴 표로 다시 만들어 본다."""
    from quant.forecast import round10 as R10
    from quant.forecast import round15 as R15
    from quant.kr import panel as P
    need = {"date", "code", "name", "close", "nav", "index_name", "index_close", "value"}
    if not need <= set(df.columns):
        return {}, ["한국 ETF 열 부족"]
    df = df.assign(date=pd.to_datetime(df["date"]))
    df = df[df["date"] <= R.LAST].drop_duplicates(["date", "code"], keep="last")
    if not len(df):
        return {}, ["한국 ETF 2025-06-30까지 자료 없음"]
    cal = R10.etf_trading_days(df) if (df["code"] == "069500").any() else pd.DatetimeIndex(sorted(df.loc[df["value"].fillna(0) > 0, "date"].unique()))
    df = df[df["date"].isin(cal)]
    if not len(df):
        return {}, ["한국 ETF 거래일 없음"]
    piv = lambda c: df.pivot(index="date", columns="code", values=c).sort_index()  # noqa: E731
    num = lambda c: piv(c).apply(pd.to_numeric, errors="coerce").astype(float)  # noqa: E731
    close, nav, idxc, value = num("close"), num("nav"), num("index_close"), num("value")
    close, nav, idxc = close.where(close > 0), nav.where(nav > 0), idxc.where(idxc > 0)
    dn = piv("name").ffill()
    ix = piv("index_name").ffill()
    key = ix.fillna("").astype(str).apply(lambda s: s.str.replace(" ", "").str.upper())
    # 15차 _per_code와 같은 규칙: NAV와 지수가 둘 다 있고 기초지수가 안 바뀐 날끼리만 비교(앞 비교 날부터의 수익), 종가가 빈 날의 분배금은 다음 종가 날로 넘김
    both = nav.notna() & idxc.notna()
    pn, pi = nav.where(both).ffill().shift(1), idxc.where(both).ffill().shift(1)
    same_key = key.where(both).ffill().shift(1) == key
    cmp_ = both & same_key & pn.notna() & pi.notna()
    rn, rr = (nav / pn - 1.0).where(cmp_), (idxc / pi - 1.0).where(cmp_)
    # 지수와 같이 움직이는 ETF만 분배를 다시 넣는다(clean_index: 하루 수익 상관 ≥ 0.98): 그날까지의 값만 쓰는 누적 상관
    use = cmp_ & (rn.abs() < 0.3) & (rr.abs() < 0.3)
    x, y = rn.where(use, 0.0).fillna(0.0), rr.where(use, 0.0).fillna(0.0)
    n = use.astype(float).cumsum()
    sx, sy, sxx, syy, sxy = x.cumsum(), y.cumsum(), (x * x).cumsum(), (y * y).cumsum(), (x * y).cumsum()
    with np.errstate(divide="ignore", invalid="ignore"):
        vx, vy = sxx / n - (sx / n) ** 2, syy / n - (sy / n) ** 2
        corr = (sxy / n - sx * sy / (n * n)) / np.sqrt(vx * vy)
    clean = (n >= R15.MIN_OBS) & (vx > 1e-12) & (vy > 1e-12) & (corr >= R15.CLEAN_CORR)
    ex = ((rn - rr) < R15.EX_GAP) & clean & rn.notna() & rr.notna()
    dist = ((rr - rn) * pn).where(ex, 0.0).fillna(0.0)
    have = close.notna()
    cum = dist.cumsum()
    carried = (cum - cum.where(have).ffill().shift(1).fillna(0.0)).where(have)
    pc = close.ffill().shift(1)
    rc = (close / pc - 1.0)
    div = (carried / pc).where(have)
    total = (rc + div.fillna(0.0)).where(have)
    ret = fill_life(total, have)
    tradable = have & (value.fillna(0.0) > 0)
    lim = pd.Series(np.where(ret.index < P.LIMIT_CHANGE, P.LIMIT_OLD, P.LIMIT_NEW), index=ret.index)
    up, dn_ = rc.ge(lim, axis=0), rc.le(-lim, axis=0)
    return {"ret": ret, "div": div, "clean": clean, "value": value.fillna(0.0), "tradable": tradable,
            "buy_ok": tradable & ~up, "sell_ok": tradable & ~dn_,                 # 상한가로 끝난 날은 못 사고, 하한가로 끝난 날은 못 판다(등락률로 판단)
            "name": dn, "index_name": ix, "first": close.apply(lambda s: s.first_valid_index()), "dates": ret.index}, []


def limit_width(d) -> float:
    """그날의 가격제한폭(2015-06-15 전 ±15%, 뒤 ±30%; 끝자리 잘림을 감안해 0.145·0.295) — Panel.limit_flags와 같다."""
    from quant.kr import panel as P
    return P.LIMIT_OLD if pd.Timestamp(d) < P.LIMIT_CHANGE else P.LIMIT_NEW


def stock_flags(stock: dict, d) -> tuple[pd.Series, pd.Series]:
    """결정·체결 날 d(없으면 그 전 마지막 한국 거래일)의 (살 수 있나, 팔 수 있나): 거래정지·상한가(못 삼)·하한가(못 팖) 반영."""
    p = stock["panel"]
    i = int(p.dates.searchsorted(pd.Timestamp(d), side="right") - 1)
    if i < 0:
        return pd.Series(False, index=p.codes), pd.Series(False, index=p.codes)
    return p.limit_flags(i)


def etf_flags(etf: dict, d) -> tuple[pd.Series, pd.Series]:
    i = int(pd.DatetimeIndex(etf["dates"]).searchsorted(pd.Timestamp(d), side="right") - 1)
    if i < 0:
        e = pd.Series(False, index=etf["buy_ok"].columns)
        return e, e.copy()
    return etf["buy_ok"].iloc[i], etf["sell_ok"].iloc[i]


def kr_stock_read(conn, store):
    """한국 주식 긴 표 읽기(R2 kr/px 달 파일, 2025-06-30까지) → (긴 표, 못 읽은 이름 목록). 목록이 있으면 표는 None. conn은 쓰지 않는다."""
    from quant.kr import panel as P
    try:
        man = store.get_json("kr/px/manifest.json", {}) or {}
        months = sorted(k for k in man if isinstance(k, str) and len(k) == 7)
    except Exception as e:  # noqa: BLE001
        return None, [f"한국 주식 목록 읽기 실패({type(e).__name__})"]
    try:
        months = [m for m in months if pd.Timestamp(m + "-01") <= R.LAST]
    except Exception:  # noqa: BLE001
        return None, ["한국 주식 달 목록 형식 오류"]
    if not months:
        return None, ["한국 주식 달 목록 없음"]
    full = [str(p) for p in pd.period_range(months[0], months[-1], freq="M")]
    gaps = [m for m in full if m not in set(months)]
    if gaps:
        return None, [f"kr/px/{m}.parquet 목록에 없음" for m in gaps]        # 가운데 달이 빠지면 앞 달 종목이 후보로 새지 않게 통째로 못 읽음
    try:
        px = P.load_prices(store, months, strict=True)
    except RuntimeError as e:
        return None, [str(e)]                                  # 메시지에는 달 파일 이름만 있다
    except Exception as e:  # noqa: BLE001
        return None, [f"한국 주식 읽기 실패({type(e).__name__})"]
    need = {"date", "code", "name", "market", "ret", "close", "value", "mcap"}
    if not need <= set(px.columns):
        return None, ["한국 주식 열 부족"]
    px = px[px["date"] <= R.LAST]
    if not len(px):
        return None, ["한국 주식 2025-06-30까지 자료 없음"]
    if not px["market"].isin(P.MARKETS).any():
        return None, ["한국 주식 시장 줄 없음"]
    return px, []


def _on_calendar(p, cal):
    """Panel의 날짜 표를 달력 cal에 맞춘다: 없는 날은 NaN·False, 시총·지수는 앞 값을 잇는다."""
    def fit(name, t):
        if name in ("mcap", "adj"):
            return t.reindex(t.index.union(cal)).ffill().reindex(cal)
        return t.reindex(cal, fill_value=False) if name in ("traded", "listed") else t.reindex(cal)
    tabs = {f.name: getattr(p, f.name) for f in dataclasses.fields(p)}
    return dataclasses.replace(p, dates=cal, **{k: fit(k, t) for k, t in tabs.items() if isinstance(t, pd.DataFrame)})


def kr_stock_make(px, cal=None, extra=False):
    """긴 표 → 자료 사전: panel(quant.kr.panel.Panel: 거래정지는 거래량 0, 상하한가 표시용 high·low) · ret(상장 뒤 빈 날 0, 폐지 뒤 마지막 값 그대로) · dates · name.
    cal을 주면 표를 모두 그 달력에 맞춘다(줄이 지워져도 거래일이 줄지 않게). extra=True면 chg(전일 대비)와 raw_mcap(앞 값으로 채우지 않은 그날 시총) 표를 더 준다."""
    from quant.kr import panel as P
    p = P.Panel.build(px, traded_by="volume")
    if cal is not None:
        p = _on_calendar(p, pd.DatetimeIndex(cal))
    ret = fill_life(p.ret.astype(float).where(p.listed), p.listed)
    # 날짜×코드 이름표(앞으로 채움): 보통주 판정을 결정일까지의 이름으로 한다(Panel.common은 마지막 이름이라 미래 값이 섞임)
    nm = px.drop_duplicates(["date", "code"], keep="last").pivot(index="date", columns="code", values="name")
    nm = nm.reindex(index=p.dates.union(nm.index)).sort_index().ffill().reindex(index=p.dates, columns=p.codes)
    out = {"panel": p, "ret": ret, "dates": p.dates, "name": nm}
    if extra:
        own = px[px["market"].isin(P.MARKETS)].drop_duplicates(["date", "code"])          # Panel.build가 고르는 줄과 같다
        for k, c in (("chg", "chg"), ("raw_mcap", "mcap")):
            out[k] = own.pivot(index="date", columns="code", values=c).reindex(index=p.dates, columns=p.codes)
    return out


def kr_stock_load(conn, store):
    """한국 주식(R2 kr/px 달 파일) → (자료 사전, 못 읽은 이름 목록). 상장폐지 종목도 들어 있다(그 날까지 줄이 있음). 자료 사전은 kr_stock_make."""
    px, bad = kr_stock_read(conn, store)
    return ({}, bad) if bad else (kr_stock_make(px), [])


class KInputs:
    """한국 K 입력(R2 지수·ETF 표, DB의 EWY·환율 줄)을 처음 쓸 때 한 번만 읽어 둔다 — 같은 입력으로 장부용·점수용·날짜 잘라 다시 만들기를 모두 한다."""

    def __init__(self, conn, store):
        self.conn, self.store, self._f, self._e = conn, store, None, None

    def frames(self):
        if self._f is None:
            self._f = _k_frames(self.store)
        return self._f

    def ewy(self):
        if self._e is None:
            self._e = (TD._rows(self.conn, _EWY_SQL, (EWY, R.LAST.date())), TD._rows(self.conn, TD._FX_SQL, (R.FX_SERIES, R.LAST.date())))
        return self._e


def kr_make(inp, fx_lag=0, t=None, fx=None, seam=True):
    """→ (일 수익표 {K}, 같은 열 일 배당률표, 못 읽은 이름 목록). fx_lag=1이면 2010 전 EWY 이음의 원화 환산에 전날 환율(점수용).
    t를 주면 그날까지의 입력만으로 다시 만든다(시작 전이라 K 표가 없으면 EWY만). seam=False면 이음새 상관 점검은 하지 않는다(그 판정은 2010 뒤 자료로 이을지만 정하므로 날짜 잘라 만들 때는 뺀다)."""
    t = None if t is None else pd.Timestamp(t)
    try:
        k, kdiv, why = _k_levels(inp.store, t, inp.frames())
    except Exception as e:  # noqa: BLE001
        return _empty([f"한국 K 읽기 실패({type(e).__name__})"])
    if why:
        if t is None:
            return _empty([why])
        k, kdiv = pd.Series(dtype=float, index=pd.DatetimeIndex([])), pd.Series(dtype=float, index=pd.DatetimeIndex([]))
    try:
        ew, ediv, why = _ewy(inp.conn, fx_lag, t, fx, inp.ewy())
    except Exception as e:  # noqa: BLE001
        return _empty([f"한국 이음 읽기 실패({type(e).__name__})"])
    if why:
        return _empty([why])
    if seam:
        corr, n = _month_corr(ew, k)
        if n < MIN_OVERLAP_MONTHS or not np.isfinite(corr) or corr < MIN_CORR:
            return _empty(["한국 이음새 상관 미달"])
    kr_ret = k.pct_change().dropna()
    k_ret = kr_ret[kr_ret.index >= K_START]
    if not len(k_ret) and t is None:
        return _empty(["한국 K 2010 뒤 자료 없음"])
    first = k_ret.index[0] if len(k_ret) else K_START
    e_ret = ew.pct_change().dropna()
    e_ret = e_ret[e_ret.index < first]               # K가 시작하기 전 날만 EWY로(겹치는 날은 K)
    if not len(e_ret):
        return _empty(["한국 이음 앞 구간 없음"])
    rets = pd.concat([e_ret, k_ret]).sort_index()
    rets = rets[~rets.index.duplicated(keep="last")]
    rets = rets[(rets.index <= R.LAST) & np.isfinite(rets)]
    d_pre = ediv.reindex(e_ret.index).fillna(0.0)
    d_post = kdiv.reindex(k_ret.index).fillna(0.0)
    div = pd.concat([d_pre, d_post]).sort_index()
    div = div[~div.index.duplicated(keep="last")].reindex(rets.index).fillna(0.0)
    return pd.DataFrame({K_COL: rets}), pd.DataFrame({K_COL: div}), []


def kr_load(conn, store, inp=None):
    """→ (일 수익표 {K}, 같은 열 일 배당률표, 못 읽은 이름 목록). inp(KInputs)를 주면 이미 읽은 입력을 쓴다."""
    return kr_make(inp if inp is not None else KInputs(conn, store))
