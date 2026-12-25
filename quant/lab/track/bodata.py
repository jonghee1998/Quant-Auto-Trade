"""추세선 돌파(Fable 설계 #808) 자료 묶음: 읽기(load_raw)와 묶음 만들기(build_us·build_kr, 순수 함수)를 나눠 둔다(관문의 흔들기는 원자료를 바꿔 다시 만든다).

- 미국(TK_RULE_10): R2 prices/<기호>.parquet·members.csv·manifest.json(R2 클래스가 앞에 'dl/'을 붙인다), 2022-12-31까지. 한국(TK_RULE_11): R2 kr/px(kr.kr_stock_load)·
  코스피200(kr._k_levels). 공통: 켄 프렌치 달력·실러 배당·원/달러·SPY(data.load), SPY 시가(질의 하나). 종목 시세는 DB에서 읽지 않는다.
- 못 읽음·빈 값·모양 틀림은 모두 목록에 적고 묶음은 None(자료 대기). 목록에는 이유와 건수만 — 종목 기호·파일 이름을 넣지 않는다(공개 로그에 그대로 나간다).
- 가격은 모두 수정 가격(원래 값 × 배율). 미국 배율 = adj_factor, 한국 배율 = 등락률을 이은 지수(Panel.adj) ÷ 종가 — 그날까지 값만.
- 자산 이름: 'SPX', 미국 'US_<기호>', 한국 'KS_<코드>' — 메모리 안에서만 쓴다.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from quant.dl import members as M
from quant.lab.track import breakout as BO
from quant.lab.track import data as TD
from quant.lab.track import feats as FE
from quant.lab.track import kr as KR
from quant.lab.track import mixdata as MD
from quant.lab.track import rules as R

SPX = R.SPX
SPY = "SPY"
US_LAST = pd.Timestamp("2022-12-31")                  # 이 날 뒤 미국 종목 줄은 버린다(받은 자료의 끝)
SAMPLE_N = 200
REUSE_DAYS = 365                                       # 같은 기호의 지수 구간 사이가 이보다 길면 다른 회사일 수 있어 뺀다
DIV_MAX = 0.05                                         # 하루 배율 변화가 이보다 크면 분할로 본다
TOP_N = 200                                            # 한국 후보: 시가총액 상위
FIRST_YEAR = {"us": 2003, "kr": 2011}                  # 첫 시작 해 — 시장 필터(200거래일)를 위해 그 앞 해부터 SPX 값이 다 있어야 한다
PX_COLS = ("open", "high", "low", "close", "adj_factor", "volume")
_SPY_SQL = """select p.date, p.open, p.close from prices_daily p join instruments i on i.id = p.instrument_id
              where i.market = 'US' and i.code = 'SPY' and p.date <= %s order by p.date"""
_COMMON_NAMES = {R.MKT_FILE: "미국 시장 달력", SPY: "SPX 일 수익", R.FX_SERIES: "원/달러 환율", R.SHILLER_NAME: "SPX 배당수익률"}


@dataclass
class Pack:
    """한 시장의 묶음. 배열은 모두 그 시장 거래일 달력(cal) × 종목(cols)."""
    market: str
    cal: pd.DatetimeIndex
    codes: list                     # 기호·코드(동점 해시용, 공개 금지)
    cols: list                      # 자산 이름(장부용, 공개 금지)
    o: np.ndarray
    h: np.ndarray
    l: np.ndarray                   # noqa: E741
    c: np.ndarray                   # 수정 종가(줄이 없는 날 NaN)
    last: np.ndarray                # 수정 종가를 앞 값으로 이은 것(평가용)
    turn: np.ndarray                # 거래대금
    traded: np.ndarray              # 줄이 있고 거래량 > 0
    live: np.ndarray                # 거래됐고 값이 깨지지 않은 날(사고팔 수 있는 날)
    lock: np.ndarray                # 종일 하한가(한국만)
    cand: np.ndarray                # 그날 후보(지수 안 / 직전 달 끝 시총 상위 · 거래됨 · 거래된 날 252개 이상)
    end: np.ndarray                 # 끊긴 종목의 마지막 줄 날 번호(자료 끝까지 있으면 -1)
    gate: np.ndarray                # 시장 필터(지수 종가 > 200거래일 평균)
    rets: pd.DataFrame              # 미국 달력 일 수익: SPX + 종목(W 판·고루 들기·기준용)
    div: pd.DataFrame               # 같은 모양의 일 배당률
    fx: pd.Series
    spx_open: pd.Series             # SPX 시가 ÷ 종가
    tradable: dict                  # {'buy','sell'} 표(미국 달력 × 종목)
    kinds: dict
    delist: dict                    # 자산 → 마지막 줄 날(끊긴 종목)
    counts: dict
    dv: str
    w_lists: dict | None = None     # 한국 W 판: 한국 달력 날 번호 → 후보 열 번호(FE.stock_candidates 그대로)
    raw: dict | None = field(default=None, repr=False)

    def arrays(self) -> dict:
        return {"o": self.o, "h": self.h, "l": self.l, "c": self.c, "turn": self.turn, "traded": self.traded}

    def pos(self, d) -> int:
        """d까지의 마지막 이 시장 거래일 번호(없으면 -1)."""
        return int(self.cal.searchsorted(pd.Timestamp(d), side="right") - 1)

    def candidates(self, d) -> list[int]:
        """그날 후보의 열 번호. 신호·무작위 맞수·고루 들기·후보 수 세기가 모두 이것 하나를 쓴다."""
        i = self.pos(d)
        return [int(j) for j in np.flatnonzero(self.cand[i])] if i >= 0 else []

    def w_candidates(self, d) -> list[int]:
        """W 판 결정일 후보: 미국은 그날 후보, 한국은 #701의 후보 읽기(결정일 시총 상위 200)."""
        return self.candidates(d) if self.w_lists is None else list(self.w_lists.get(self.pos(d), []))

    def kind_of(self, c):
        return self.kinds.get(c)


# ---------------------------------------------------------------- 공통 자료

def _digest(x) -> str:
    b = x if isinstance(x, bytes) else json.dumps(x, sort_keys=True, ensure_ascii=False, default=str).encode()
    return hashlib.sha256(b).hexdigest()[:8]


def _spy_open(conn, idx) -> pd.Series | None:
    """SPY 시가 ÷ 종가(모르는 날 NaN). 줄이 없거나 읽기 실패면 None."""
    rows = TD._rows(conn, _SPY_SQL, (R.LAST.date(),))
    if not rows:
        return None
    df = pd.DataFrame(rows, columns=["date", "open", "close"])
    df["date"] = pd.to_datetime(df["date"])
    df = df[df["date"] <= R.LAST].drop_duplicates("date", keep="last").set_index("date").sort_index()
    x = df.apply(lambda s: pd.to_numeric(s, errors="coerce")).astype(float)
    x = x.where(np.isfinite(x) & (x > 0))
    return (x["open"] / x["close"]).reindex(idx)


def load_common(conn, store, market: str):
    """→ (공통 원자료 | None, 못 읽은 것 목록)."""
    from quant.lab.track import run as TR
    rets, fx, div, meta = TD.load(conn, store, [], [SPY])
    bad = []
    for m in meta.get("missing") or []:
        name = next((v for k, v in _COMMON_NAMES.items() if str(m).startswith(k)), "공통 자료")
        bad.append(f"{name}(없거나 모자람)")
    if bad:
        return None, list(dict.fromkeys(bad))
    cut = MD._cut_calendar(rets, fx, div)
    if cut is None:
        return None, ["원/달러 환율(시작 뒤 빈 날)"]
    rets, fx, div = cut
    last = min(US_LAST, R.LAST) if market == "us" else R.LAST
    idx = rets.index[rets.index <= last]
    ratio = _spy_open(conn, idx)
    need = idx >= pd.Timestamp(FIRST_YEAR[market] - 1, 1, 1)
    if not need.any():
        return None, ["SPX 일 수익(구간 날짜 없음)"]
    spx = rets.loc[idx, SPY].astype(float)
    n = int((~np.isfinite(spx[need])).sum())
    if n:
        bad.append(f"SPX 일 수익(빈 날 {n}일)")
    if ratio is None:
        bad.append("SPX 시가(줄 없음)")
    elif int(ratio[need].isna().sum()):
        bad.append(f"SPX 시가(빈 날 {int(ratio[need].isna().sum())}일)")
    if bad:
        return None, bad
    return {"spx": spx, "fx": fx.loc[idx].astype(float), "div": div.loc[idx, SPY].astype(float), "spx_open": ratio, "dv": TR._data_version(meta)}, []


# ---------------------------------------------------------------- 미국 읽기

_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


def _spells(data) -> list:
    """members.csv 바이트 → 지수 구간 목록. 열 이름·날짜 모양이 틀리거나 줄이 없으면 ValueError."""
    text = data.decode("utf-8") if isinstance(data, bytes) else data
    if not isinstance(text, str) or not text.strip():
        raise ValueError("빈 글")
    if not {"ticker", "start_date", "end_date"} <= {x.strip() for x in text.splitlines()[0].split(",")}:
        raise ValueError("열 이름 틀림")
    sp = M.parse(text)
    if not sp:
        raise ValueError("줄 없음")
    for s in sp:
        for x in (s.start, *([s.end] if s.end is not None else [])):
            if not _DAY.fullmatch(x):
                raise ValueError("날짜 모양 틀림")
            pd.Timestamp(x)
    return sp


def _clean_rows(df: pd.DataFrame) -> pd.DataFrame:
    """종목 줄: 같은 날짜는 마지막 줄만, 날짜 순 정렬, 숫자로, 2022-12-31 뒤 줄은 버림."""
    x = df[["date", *PX_COLS]].copy()
    x["date"] = pd.to_datetime(x["date"], errors="raise")
    if x["date"].isna().any():
        raise ValueError("날짜 없음")
    x = x.drop_duplicates("date", keep="last").set_index("date").sort_index()
    x = x.apply(lambda s: pd.to_numeric(s, errors="coerce")).astype(float)
    return x[x.index <= US_LAST]


def _usable(x: pd.DataFrame) -> bool:
    """가격 넷과 배율이 모두 유한한 양수이고 거래량을 아는 줄이 하나라도 있나. 없으면 그 종목은 '시세 없음'이 아니라 모름이다."""
    v = x[list(PX_COLS)].to_numpy(dtype=float)
    return bool((np.isfinite(v).all(axis=1) & (v[:, :-1] > 0).all(axis=1)).any())       # 거래량(마지막 열)은 0이어도 아는 값


def _load_us(store, sample_n: int):
    """→ (종목 원자료 사전 | None, 못 읽은 것 목록)."""
    bad, spells, man, dv = [], None, None, []
    try:
        blob = store.get("members.csv")
        if blob is None:
            bad.append("지수 구성종목 목록(없음)")
        else:
            spells = _spells(blob)
            dv.append(f"members:{_digest(blob if isinstance(blob, bytes) else str(blob).encode())}")
    except Exception as e:  # noqa: BLE001 — 읽기 실패·모양 틀림은 모름
        spells = None
        bad.append(f"지수 구성종목 목록(읽기 실패 {type(e).__name__})")
    try:
        man = store.get_json("manifest.json")
        if not isinstance(man, dict):
            man = None
            bad.append("미국 시세 받은 목록(없거나 모양 틀림)")
        else:
            dv.append(f"manifest:{_digest(man)}")
    except Exception as e:  # noqa: BLE001
        man = None
        bad.append(f"미국 시세 받은 목록(읽기 실패 {type(e).__name__})")
    if spells is None or man is None:
        return None, bad
    sample = M.sample(spells, sample_n)
    if len(sample) < sample_n:
        bad.append(f"지수 구성종목 표본 모자람({len(sample)}/{sample_n})")
    why, px, none = Counter(), {}, 0
    for t in sample:
        info = man.get(t)
        rows = info.get("rows") if isinstance(info, dict) else None
        if t not in man:
            why["받은 목록에 없음"] += 1
        elif isinstance(rows, bool) or not isinstance(rows, int) or rows < 0:
            why["줄 수 모름"] += 1
        elif rows == 0:
            none += 1                                              # 받았지만 시세가 없는 종목(건수만)
        else:
            try:
                f = store.get_frame(f"prices/{t}.parquet")
                if f is None:
                    why["파일 없음"] += 1
                elif not {"date", *PX_COLS} <= set(f.columns):
                    why["열 부족"] += 1
                elif not len(f):
                    why["빈 표"] += 1
                elif len(f) < rows:
                    why["줄 모자람"] += 1
                else:
                    x = _clean_rows(f)
                    if not len(x):
                        why["2022년까지 줄 없음"] += 1
                    elif not _usable(x):
                        why["쓸 수 있는 값 없음"] += 1
                    else:
                        px[t] = x
            except Exception as e:  # noqa: BLE001
                why[f"읽기 실패 {type(e).__name__}"] += 1
    bad += [f"미국 종목 시세 {n}건({k})" for k, n in sorted(why.items())]
    if bad:
        return None, bad
    return {"spells": [s for s in spells if s.ticker in set(sample)], "px": px, "counts": {"표본": len(sample), "시세 없음": none}, "dv": "|".join(dv)}, []


# ---------------------------------------------------------------- 묶음 만들기(순수)

def reused(spells) -> set:
    """지수 구간 사이가 365일을 넘게 떨어진 기호(다른 회사가 같은 기호를 쓴 것일 수 있음)."""
    by, out = {}, set()
    for s in spells:
        by.setdefault(s.ticker, []).append(s)
    for t, ss in by.items():
        ss = sorted(ss, key=lambda s: s.start)
        for a, b in zip(ss, ss[1:]):
            if a.end is not None and (pd.Timestamp(b.start) - pd.Timestamp(a.end)).days > REUSE_DAYS:
                out.add(t)
    return out


def _ends(row: np.ndarray) -> np.ndarray:
    """종목마다 마지막 줄 날 번호. 자료 끝 날에도 줄이 있으면 -1(끊긴 것이 아님)."""
    T = len(row)
    out = np.full(row.shape[1], -1, dtype=int)
    for j in range(row.shape[1]):
        i = np.flatnonzero(row[:, j])
        if len(i) and i[-1] < T - 1:
            out[j] = i[-1]
    return out


def _carry(c: np.ndarray) -> np.ndarray:
    return pd.DataFrame(np.where(np.isfinite(c) & (c > 0), c, np.nan)).ffill().to_numpy(dtype=float).reshape(c.shape)


def _finish(raw, cal, codes, prefix, kind, a, *, univ, lock, end, gate, stock_rets, stock_div, flags, counts, w_lists=None) -> Pack:
    com = raw["common"]
    idx = com["spx"].index
    cols = [prefix + str(c) for c in codes]
    live = a["traded"] & BO.valid_bars(a["o"], a["h"], a["l"], a["c"])
    cand = univ & a["traded"] & (np.cumsum(a["traded"], axis=0) >= BO.MIN_DAYS)
    rets, div = (pd.concat([pd.DataFrame({SPX: com[k]}), pd.DataFrame(np.asarray(t), index=idx, columns=cols)], axis=1)
                 for k, t in (("spx", stock_rets), ("div", stock_div)))
    gone = {cols[j]: cal[end[j]] for j in range(len(cols)) if end[j] >= 0}
    return Pack(market=raw["market"], cal=cal, codes=list(codes), cols=cols, o=a["o"], h=a["h"], l=a["l"], c=a["c"], last=_carry(a["c"]), turn=a["turn"],
                traded=a["traded"], live=live, lock=lock, cand=cand, end=end, gate=gate, rets=rets, div=div, fx=com["fx"], spx_open=com["spx_open"],
                tradable=flags(live, cols), kinds={SPX: "spx", **{c: kind for c in cols}}, delist=gone,
                counts={**raw.get("counts", {}), **counts, "종목": len(cols), "끊긴 종목": len(gone)}, dv=f"{com['dv']}|{raw['dv']}", w_lists=w_lists, raw=raw)


def _after_end(tab: pd.DataFrame, end, cal, value) -> pd.DataFrame:
    """끊긴 종목의 마지막 줄 뒤 날들을 value로."""
    for j, e in enumerate(end):
        if e >= 0:
            tab.iloc[tab.index > cal[e], j] = value
    return tab


def build_us(raw: dict) -> Pack:
    """미국 원자료 → 묶음. 후보 = 편입일부터 편출일 전날까지 지수 안에 있던 표본 종목."""
    com = raw["common"]
    cal = com["spx"].index[com["spx"].index <= US_LAST]
    drop = reused(raw["spells"]) & set(raw["px"])
    codes = sorted(t for t in raw["px"] if t not in drop)
    T, N = len(cal), len(codes)
    x = {c: np.full((T, N), np.nan) for c in PX_COLS}
    for j, t in enumerate(codes):
        f = raw["px"][t].reindex(cal)
        for c in PX_COLS:
            x[c][:, j] = f[c].to_numpy(dtype=float)
    row = np.isfinite(x["close"])
    with np.errstate(invalid="ignore", over="ignore"):
        fac = x["adj_factor"]                                                        # 유한한 양수가 아니면 그날 값이 깨진 것이 된다(valid_bars·_carry가 거름)
        a = {k: x[c] * fac for k, c in (("o", "open"), ("h", "high"), ("l", "low"), ("c", "close"))}
        a["turn"] = x["close"] * x["volume"]
        a["traded"] = row & (x["volume"] > 0)
    univ = np.zeros((T, N), dtype=bool)
    at = {t: j for j, t in enumerate(codes)}
    for s in raw["spells"]:
        if s.ticker in at:
            univ[(cal >= pd.Timestamp(s.start)) & ((cal < pd.Timestamp(s.end)) if s.end is not None else True), at[s.ticker]] = True
    last, carry = _carry(a["c"]), _carry(fac)
    rets, div = np.full((T, N), np.nan), np.zeros((T, N))
    if T:
        rets[1:] = last[1:] / last[:-1] - 1.0
        rets[np.isnan(rets) & np.isfinite(last)] = 0.0                              # 첫 줄이 있는 날
        y = np.zeros((T, N))
        y[1:] = np.nan_to_num(carry[1:] / carry[:-1] - 1.0)
        div = np.where((y > 0) & (y <= DIV_MAX + BO.EPS), y, 0.0)
    end = _ends(row)

    def flags(live, cols):
        buy = pd.DataFrame(live, index=cal, columns=cols)
        return {"buy": buy, "sell": _after_end(buy.copy(), end, cal, True)}         # 끊긴 뒤에는 마지막 값으로 팔 수 있다(칸이 묶이지 않게)
    level = (1.0 + com["spx"].fillna(0.0)).cumprod().where(com["spx"].notna())
    return _finish(raw, cal, codes, "US_", "us_stock", a, univ=univ, lock=np.zeros((T, N), dtype=bool), end=end, gate=BO.index_gate(level).reindex(cal).to_numpy(bool),
                   stock_rets=rets, stock_div=div, flags=flags, counts={"기호 다시 씀": len(drop)})


def build_kr(raw: dict, top_n: int = TOP_N) -> Pack:
    """한국 원자료 → 묶음. 후보 = 직전 달 마지막 한국 거래일의 시가총액 상위 top_n 보통주(FE.stock_candidates, 상장폐지 종목 포함)."""
    from quant.lab.track import run as TR
    com, stock = raw["common"], raw["stock"]
    p, cal = stock["panel"], stock["panel"].dates
    idx = com["spx"].index
    memo: dict[int, list] = {}

    def top(i):
        if i not in memo:
            memo[i] = FE.stock_candidates(stock, cal[i], top_n) if i >= 0 else []
        return memo[i]
    month = np.asarray(cal.year * 12 + cal.month)
    starts = [i for i in range(1, len(cal)) if month[i] != month[i - 1]]             # 새 달의 첫 거래일
    spans = [(i, (starts[m + 1] if m + 1 < len(starts) else len(cal)), top(i - 1)) for m, i in enumerate(starts)]
    decide = sorted({int(cal.searchsorted(d, side="right") - 1) for d in MD.decision_days(idx)} - {-1})
    codes = sorted({c for _, _, cs in spans for c in cs} | {c for i in decide for c in top(i)})
    at = {c: j for j, c in enumerate(codes)}
    T, N = len(cal), len(codes)
    arr = lambda f: f[codes].to_numpy(dtype=float)  # noqa: E731
    close, listed = arr(p.close), p.listed[codes].to_numpy(bool)
    with np.errstate(invalid="ignore", divide="ignore", over="ignore"):
        good = listed & np.isfinite(close) & (close > 0)
        fac = np.where(good, arr(p.adj) / close, np.nan)
        high, low = arr(p.high), arr(p.low)
        a = {"o": arr(p.open) * fac, "h": high * fac, "l": low * fac, "c": close * fac, "turn": arr(p.value), "traded": p.traded[codes].to_numpy(bool) & good}
        width = np.array([KR.limit_width(d) for d in cal]).reshape(-1, 1)
        lock = (high == low) & (arr(p.ret) <= -width)                  # 종일 하한가: 못 판다
    univ = np.zeros((T, N), dtype=bool)
    for i, j, cs in spans:
        univ[i:j, [at[c] for c in cs]] = True
    end = _ends(listed)
    ret = stock["ret"][codes]
    al = TR.align_kr_returns(ret, idx) if N else pd.DataFrame(index=idx)

    def flags(live, cols):
        out = []
        for k, t in enumerate(MD._stock_flags(p, codes)):
            f = pd.DataFrame(t.to_numpy(bool) & live, index=cal, columns=cols).reindex(idx, fill_value=False)      # 한국 휴장일은 거래 불가
            out.append(_after_end(f, end, cal, True) if k else f)                    # 끊긴 뒤에는 마지막 값으로 팔 수 있다
        return dict(zip(("buy", "sell"), out))
    w_lists = {i: [at[c] for c in top(i)] for i in decide}
    return _finish(raw, cal, codes, "KS_", "kr_stock", a, univ=univ, lock=lock, end=end, gate=BO.index_gate(raw["k"]).reindex(cal, fill_value=False).to_numpy(bool),
                   stock_rets=al.to_numpy(dtype=float), stock_div=np.zeros((len(idx), N)), flags=flags, counts={}, w_lists=w_lists)


def build(raw: dict) -> Pack:
    return build_us(raw) if raw["market"] == "us" else build_kr(raw)


# ---------------------------------------------------------------- 읽기

def _load_kr(conn, store):
    bad = []
    stock, b = KR.kr_stock_load(conn, store)
    files = sum("parquet" in x for x in b)
    bad += ([f"한국 주식 시세 {files}건(달 파일 없음)"] if files else []) + [x for x in b if "parquet" not in x]
    if not b:
        p = stock["panel"]
        for name, t in (("시가", p.open), ("고가", p.high), ("저가", p.low)):
            if t is None:
                bad.append(f"한국 주식 {name}(없음)")
                continue
            days = int((p.traded.to_numpy(bool).any(axis=1) & ~(t.to_numpy(dtype=float) > 0).any(axis=1)).sum())
            if days:                                               # 거래가 있던 날인데 어느 종목에도 값이 없음
                bad.append(f"한국 주식 {name}(빈 날 {days}일)")
    k = None
    try:
        k, _, why = KR._k_levels(store)
        if why:
            bad.append(why)
    except Exception as e:  # noqa: BLE001
        bad.append(f"코스피200 읽기 실패({type(e).__name__})")
    man = None
    if not bad:
        try:                                                       # 자료 버전용으로 한 번 더 읽는다 — 이 읽기의 실패도 모름
            man = store.get_json("kr/px/manifest.json")
            if not isinstance(man, dict) or not man:
                bad.append("한국 주식 받은 목록(없거나 모양 틀림)")
        except Exception as e:  # noqa: BLE001
            bad.append(f"한국 주식 받은 목록(읽기 실패 {type(e).__name__})")
    if bad:
        return None, bad
    return {"stock": stock, "k": k, "counts": {}, "dv": f"krpx:{_digest(man)}"}, []


def load_raw(conn, store, market: str, *, sample_n: int = SAMPLE_N):
    """→ (원자료 | None, 못 읽은 것 목록). 목록이 하나라도 있으면 원자료는 None."""
    if market not in FIRST_YEAR:
        raise ValueError(f"market은 us·kr 중 하나: {market!r}")
    com, own, bad = None, None, []
    try:
        com, b = load_common(conn, store, market)
        bad += b
    except Exception as e:  # noqa: BLE001 — 예상 못 한 모양·예외도 모름(종류만 적음)
        bad.append(f"공통 자료 읽기 실패({type(e).__name__})")
    try:
        own, b = _load_us(store, sample_n) if market == "us" else _load_kr(conn, store)
        bad += b
    except Exception as e:  # noqa: BLE001
        bad.append(f"종목 자료 읽기 실패({type(e).__name__})")
    return (None, bad) if bad else ({"market": market, "common": com, **own}, [])


def load(conn, store, market: str, *, sample_n: int = SAMPLE_N):
    """→ (Pack | None, 못 읽은 것 목록). 부르는 쪽은 목록이 비어 있지 않으면 '자료 대기'로 처리한다(잠그지 않음)."""
    raw, bad = load_raw(conn, store, market, sample_n=sample_n)
    if bad:
        return None, bad
    try:
        pack = build(raw)
    except Exception as e:  # noqa: BLE001 — 만들지 못하면 모름
        return None, [f"묶음 만들기 실패({type(e).__name__})"]
    if not pack.cols:
        return None, ["후보 종목 없음"]
    return pack, []
