"""추세선 돌파(Fable 설계 #808, 확정판 #816) 자료 묶음: 읽기(load_raw = 가공 전 자료와 달력)와 묶음 만들기(build, 순수 함수)를 나눠 둔다(관문의 흔들기는 가공 전 자료를 바꿔 다시 만든다).

- 미국(TK_RULE_10): R2 prices/<기호>.parquet·members.csv·manifest.json(R2 클래스가 앞에 'dl/'을 붙인다), 2022-12-31까지. 한국(TK_RULE_11): R2 kr/px(kr.kr_stock_read)·
  코스피200(kr._k_levels). 공통: 켄 프렌치 달력·실러 배당·원/달러·SPY(data.load), SPY 시가(질의 하나). 종목 시세는 DB에서 읽지 않는다.
- 못 읽음·빈 값·모양 틀림은 모두 목록에 적고 묶음은 None(자료 대기). 목록에는 이유와 건수만 — 종목 기호·파일 이름을 넣지 않는다(공개 로그에 그대로 나간다).
- 가격은 모두 수정 가격(원래 값 × 배율). 미국 배율 = adj_factor, 한국 배율 = 보유 지수(kr_holder_index: 앞 날까지의 지수 ÷ 그날 기준가) — 그날 종가가 배율에 들어가지 않는다.
- 말뜻(미국·한국 공통, 모두 그날까지의 줄만으로): 줄 = 종가가 유한한 양수인 날. 빈 날 = 첫 줄 뒤 줄이 없는 날, 정지 날 = 줄은 있는데 거래되지 않은 날, 쉰 날 수 = 마지막으로 거래된 날 뒤
  이어진 거래 없는 날 수, 깎은 상태 = 오늘이 빈 날이거나 쉰 날 21일 이상, 죽음 = 빈 날이 20일 이어진 다음 날부터 영영. 자료 끝 날도 특별 취급하지 않는다.
- 값마다 아는·쓰는 시각은 docs/LAB_FORECAST.md '2026-12-25 확정판(#816)' 값 표 V1~V32(FIELD_V가 필드와 잇는다).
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
from quant.kr import panel as P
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
GONE_DAYS = 20                                         # 빈 날이 이만큼 이어지면 다음 날부터 죽음. 쉰 날이 이보다 많으면 깎은 상태
CUT = {"kr": 0.5, "us": 0.3}                           # 깎기(대표)
TOL_BASE = 0.001                                       # 전일 대비로 구한 기준가와 등락률로 구한 기준가의 허용 차이
TOL_FIT = 0.02                                         # 재개일 '맞음'의 허용 폭
ID_MASK = {"WEN": "2008-09-30", "LSI": "2014-05-31", "AGN": "2015-03-31"}      # 같은 기호를 다른 회사가 쓰던 때: 이 날까지(포함) 후보가 아니다
SHILLER_LAG = 3                                        # 그달에 쓰는 SPX 배당수익률 = 세 달 전 달의 실러 값
SHARE_JUMP = 0.10                                      # 재개 뒤 GONE_DAYS 안에 주식수가 이보다 크게 바뀌면 건수(진단만)
MONTH_DROP = 0.20                                      # 달별 종목 수가 앞 달보다 이보다 크게 준 달을 센다
REUSE_DAYS = 365                                       # (옛 이름, 관문의 흔들기만 씀) 같은 기호의 지수 구간 사이가 이보다 길면 다른 회사일 수 있다
DIV_MAX = 0.05                                         # 하루 배율 변화가 이보다 크면 분할로 본다
TOP_N = 200                                            # 한국 후보: 시가총액 상위
FIRST_YEAR = {"us": 2003, "kr": 2011}                  # 첫 시작 해 — 시장 필터(200거래일)를 위해 그 앞 해부터 SPX 값이 다 있어야 한다
PX_COLS = ("open", "high", "low", "close", "adj_factor", "volume")
_SPY_SQL = """select p.date, p.open, p.close from prices_daily p join instruments i on i.id = p.instrument_id
              where i.market = 'US' and i.code = 'SPY' and p.date <= %s order by p.date"""
_COMMON_NAMES = {R.MKT_FILE: "미국 시장 달력", SPY: "SPX 일 수익", R.FX_SERIES: "원/달러 환율"}
_KR_NUM = ("open", "high", "low", "close", "chg", "ret", "volume", "value", "shares", "mcap")
_KR_KEEP = ("date", "code", "name", "market", *_KR_NUM)
_KR_NAMES = {"open": "시가", "high": "고가", "low": "저가", "chg": "전일 대비", "volume": "거래량", "shares": "상장주식수"}

# Pack 필드 → docs/LAB_FORECAST.md 값 표의 번호. 여기에도 메타 목록에도 없는 필드가 생기면 시험이 실패한다(언제 아는 값인지 정하지 않은 값을 쓰지 않게).
FIELD_V = {
    "cal": (22,), "o": (1, 2), "h": (1, 2), "l": (1, 2), "c": (1, 2, 32), "turn": (3,), "traded": (4, 32), "live": (1, 2), "cand": (5, 6), "gate": (7,),
    "open_ok": (8,), "limit_open": (14,), "limit_up_open": (14,), "blank": (16,), "off": (16,), "dead": (16,), "mark_full": (16, 10), "mark_cut": (16, 24), "cut": (16, 24),
    "no_stop": (29,), "tax_skip": (23,), "rets": (16, 18, 29), "div": (19, 20), "fx": (17,), "spx_open": (18,), "tradable": (29,), "kinds": (21,), "w_lists": (6, 29),
}
FIELD_META = ("market", "codes", "cols", "counts", "dv", "raw")
FIELD_OLD = ("last", "end", "delist", "lock")          # 장부가 아직 읽는 옛 필드(2단계가 지운다)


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
    last: np.ndarray                # (옛 필드) 깎기 전 평가값
    turn: np.ndarray                # 거래대금
    traded: np.ndarray              # 줄이 있고 거래량 > 0
    live: np.ndarray                # 거래됐고 값이 깨지지 않은 날(종가로 사고팔 수 있는 날)
    lock: np.ndarray                # (옛 필드) 종일 하한가(한국만)
    cand: np.ndarray                # 그날 후보(지수 안 / 직전 달 끝 시총 상위 · 거래됨 · 거래된 날 252개 이상 · 죽지 않음)
    end: np.ndarray                 # (옛 필드) 끊긴 종목의 마지막 줄 날 번호(자료 끝까지 있으면 -1)
    gate: np.ndarray                # 시장 필터(지수 종가 > 200거래일 평균)
    open_ok: np.ndarray             # 시가에 체결할 수 있는 날: 줄이 있고 시가가 유한한 양수이고 거래됨(고가·저가·종가는 안 봄)
    limit_open: np.ndarray          # 시가가 하한가(기준가 대비, 한국만)
    limit_up_open: np.ndarray       # 시가가 상한가(건수용)
    blank: np.ndarray               # 빈 날
    off: np.ndarray                 # 쉰 날 수
    dead: np.ndarray                # 죽음(되돌리지 않음)
    mark_full: np.ndarray           # 깎기 전 평가값(수정 가격)
    mark_cut: np.ndarray            # 깎은 뒤 평가값
    cut: float                      # 이 묶음의 깎기(0 = 깎기 없는 판)
    no_stop: pd.DataFrame           # 미국 달력 × 종목: 깎은 상태나 죽은 날(손절을 멈춤)
    tax_skip: pd.DataFrame          # 같은 모양: 빈 날(연말 세금용 비례 매도에서 뺌)
    rets: pd.DataFrame              # 미국 달력 일 수익: SPX + 종목(= mark_cut의 하루 변화, W 판·고루 들기·기준용)
    div: pd.DataFrame               # 같은 모양의 일 배당률
    fx: pd.Series
    spx_open: pd.Series             # SPX 시가 ÷ 종가
    tradable: dict                  # {'buy','sell'} 표(미국 달력 × 종목). 죽은 날부터는 마지막 값으로 팔 수 있다
    kinds: dict
    delist: dict                    # (옛 필드) 자산 → 마지막 줄 날(끊긴 종목)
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

    def shaved(self, i: int) -> np.ndarray:
        """i번째 날에 이미 깎은 상태(또는 죽음)인 종목."""
        return self.blank[i] | (self.off[i] > GONE_DAYS) | self.dead[i]

    def rets_until(self, end) -> pd.DataFrame:
        """구간 끝 청산용 수익표: 끝 날까지의 마지막 이 시장 거래일에 거래가 없는데 아직 깎지 않은 종목만 끝 날 수익에 (1 − 깎기)를 곱한다(깎기는 한 번만)."""
        end = pd.Timestamp(end)
        if end not in self.rets.index:
            raise ValueError("구간 끝이 미국 거래일이 아니다")
        out, i = self.rets.copy(), self.pos(end)
        if i >= 0:
            js = np.flatnonzero(~self.traded[i] & ~self.shaved(i) & np.isfinite(self.mark_full[i]))
            row, at = out.index.get_loc(end), [out.columns.get_loc(self.cols[j]) for j in js]
            out.iloc[row, at] = (1.0 + out.iloc[row, at].to_numpy(dtype=float)) * (1.0 - self.cut) - 1.0
        return out


# ---------------------------------------------------------------- 공통 자료

def _digest(x) -> str:
    b = x if isinstance(x, bytes) else json.dumps(x, sort_keys=True, ensure_ascii=False, default=str).encode()
    return hashlib.sha256(b).hexdigest()[:8]


def _values_digest(s) -> str:
    """날짜와 소수 10자리로 반올림한 값의 해시."""
    return _digest([[str(pd.Timestamp(d).date()), round(float(v), 10) if np.isfinite(v) else None] for d, v in s.astype(float).items()])


def _shiller_need(shiller, idx) -> pd.Series:
    """idx의 달마다 쓰는 실러 월 값(세 달 전 달, 색인 = 그 달 1일). 없거나 쓸 수 없는 달은 NaN."""
    v = pd.Series(shiller.to_numpy(dtype=float), index=pd.DatetimeIndex(shiller.index).to_period("M"))
    v = v[~v.index.duplicated(keep="last")].reindex(idx.to_period("M").unique() - SHILLER_LAG)
    return pd.Series(v.where(np.isfinite(v) & (v >= 0)).to_numpy(), index=v.index.to_timestamp())


def spx_div(shiller, idx) -> pd.Series:
    """SPX 일 배당률: 세 달 전 달의 실러 값 ÷ 그달 거래일 수(달력). 필요한 달이 없으면 ValueError(0으로 채우지 않는다)."""
    need = _shiller_need(shiller, idx)
    if need.isna().any():
        raise ValueError("SPX 배당수익률 달 모자람")
    per = idx.to_period("M")
    month = pd.Series(need.to_numpy(), index=per.unique()).reindex(per).to_numpy()
    return pd.Series(month / pd.Series(1, index=per).groupby(level=0).transform("sum").to_numpy(), index=idx)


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
    rets, fx, _, meta = TD.load(conn, store, [], [SPY])
    bad = []
    for m in meta.get("missing") or []:
        if str(m).startswith(R.SHILLER_NAME):                      # 배당은 세 달 전 달만 쓰므로 아래에서 필요한 달만 본다
            continue
        name = next((v for k, v in _COMMON_NAMES.items() if str(m).startswith(k)), "공통 자료")
        bad.append(f"{name}(없거나 모자람)")
    if bad:
        return None, list(dict.fromkeys(bad))
    cut = MD._cut_calendar(rets, fx, pd.DataFrame())
    if cut is None:
        return None, ["원/달러 환율(시작 뒤 빈 날)"]
    rets, fx, _ = cut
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
    shiller = TD._shiller_monthly(store)
    if shiller is None:
        bad.append("SPX 배당수익률(없음)")
    else:
        shiller = _shiller_need(shiller, idx)
        if shiller.isna().any():
            bad.append(f"SPX 배당수익률(빈 달 {int(shiller.isna().sum())}개)")
    if bad:
        return None, bad
    fx = fx.loc[idx].astype(float)
    dv = "|".join([TR._data_version(meta), *(f"{k}:{_values_digest(s)}" for k, s in (("shiller", shiller), ("fx", fx), ("spyopen", ratio)))])      # SPY 일 수익은 넣지 않는다(수정계수가 다시 맞춰지면 끝자리가 달라짐)
    return {"spx": spx, "fx": fx, "shiller": shiller, "spx_open": ratio, "dv": dv}, []


# ---------------------------------------------------------------- 미국 읽기

_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_MONTH = re.compile(r"\d{4}-\d{2}")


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
            spells = [s for s in _spells(blob) if s.start <= str(US_LAST.date())]      # 자료 끝 뒤에 시작하는 구간은 읽을 때 버린다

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
    """(옛 이름) 지수 구간 사이가 365일을 넘게 떨어진 기호. build_us는 쓰지 않는다 — 관문의 흔들기만 쓴다(4단계가 지운다)."""
    by, out = {}, set()
    for s in spells:
        by.setdefault(s.ticker, []).append(s)
    for t, ss in by.items():
        ss = sorted(ss, key=lambda s: s.start)
        for a, b in zip(ss, ss[1:]):
            if a.end is not None and (pd.Timestamp(b.start) - pd.Timestamp(a.end)).days > REUSE_DAYS:
                out.add(t)
    return out


def stock_of(raw: dict) -> dict:
    """한국 자료 사전: raw에 'stock'이 있으면(옛 흔들기가 바꾼 표) 그것, 없으면 긴 표에서 새로 만든다(4단계가 지운다)."""
    return raw["stock"] if "stock" in raw else KR.kr_stock_make(raw["kr_px"], raw["kr_cal"], extra=True)


def _cut_of(market: str, cut) -> float:
    x = CUT[market] if cut is None else float(cut)
    if not 0.0 <= x < 1.0:                                                           # NaN도 여기서 걸린다
        raise ValueError(f"깎기는 0 이상 1 미만: {cut!r}")
    return x


def _ends(row: np.ndarray) -> np.ndarray:
    """종목마다 마지막 줄 날 번호. 자료 끝 날에도 줄이 있으면 -1(끊긴 것이 아님)."""
    T = len(row)
    out = np.full(row.shape[1], -1, dtype=int)
    for j in range(row.shape[1]):
        i = np.flatnonzero(row[:, j])
        if len(i) and i[-1] < T - 1:
            out[j] = i[-1]
    return out


def _positive(x) -> np.ndarray:
    return np.isfinite(x) & (x > 0)


def _carry(c: np.ndarray) -> np.ndarray:
    return pd.DataFrame(np.where(_positive(c), c, np.nan)).ffill().to_numpy(dtype=float).reshape(c.shape)


def day_states(line: np.ndarray, traded: np.ndarray):
    """줄·거래 표 → (빈 날, 쉰 날 수, 이어진 빈 날 수, 죽음). 거래된 날이 아직 없으면 첫 줄 날을 마지막 거래일로 본다. 어느 날의 값도 그날까지의 줄만 본다."""
    i = np.arange(len(line)).reshape(-1, 1)
    last = np.maximum.accumulate(np.where(line, i, -1), axis=0)                      # 마지막 줄 날
    seen = last >= 0
    first = line & (np.cumsum(line, axis=0) == 1)
    rest = np.maximum.accumulate(np.where((traded & line) | first, i, -1), axis=0)   # 마지막으로 거래된 날
    off, gone = np.where(seen, i - rest, 0), np.where(seen, i - last, 0)
    dead = np.zeros(line.shape, dtype=bool)
    dead[1:] = np.maximum.accumulate(gone[:-1] >= GONE_DAYS, axis=0)
    return seen & ~line, off, gone, dead


def _base_price(c, chg, ret):
    """기준가 B(모르면 NaN)·등락률로 구한 칸·어긋난 칸. B = 종가 − 전일 대비, 비면 종가 ÷ (1 + 등락률). 0 이하는 빈 것. 어긋나면 큰 쪽(수익이 낮은 쪽)."""
    a, b = c - chg, c / (1.0 + ret)
    a, b = np.where(_positive(a), a, np.nan), np.where(_positive(b), b, np.nan)
    clash = np.abs(a - b) > TOL_BASE * a
    return np.where(clash, np.fmax(a, b), np.where(np.isfinite(a), a, b)), np.isfinite(b) & ~np.isfinite(a), clash


def kr_holder_index(o, c, chg, ret, shares, raw_mcap, line, traded, cut: float):
    """한국 보유 지수(#816 C3) → (값, 배율, 기준가, 건수). 입력은 모두 원래 값의 날짜 × 종목 표.
    값 = 거래된 줄은 지수(첫 줄 날 1), 정지 줄은 정지 중 평가. 배율 = 앞 날까지의 지수 × g ÷ 기준가 — 그날 종가가 들어가지 않는다(첫 줄 날만 1 ÷ 종가로 크기를 정한다).
    g: 평소 날 1. 재개일은 한 주가 몇 배 값이 됐나(p = B ÷ 멈추기 전 종가)와 주식수 변화(s)로 k = p × s를 구해 멈춘 동안의 하락 H와 견준다."""
    T, N = c.shape
    val, fac, used = (np.full((T, N), np.nan) for _ in range(3))
    n = Counter({k: 0 for k in ("평소 날 기준가 ≠ 앞 종가", "등락률로 구한 기준가", "어긋난 기준가", "모르는 기준가(평소)", "모르는 기준가(재개)", "주식수 모름",
                                "재개 ①", "재개 ②", "재개 ③", "재개 ④", "남의 몫 신주로 봄", "분할로 봄", "재개 뒤 주식수 바뀜")})
    idx0, c0, n0, prev = (np.full(N, np.nan) for _ in range(4))                      # 마지막 거래일의 지수·원래 종가·주식수, 앞 줄의 원래 종가
    H, seen, gap = np.ones(N), np.zeros(N, dtype=bool), np.zeros(N, dtype=bool)      # gap = 마지막 거래일 뒤에 거래 없는 날이 있었나
    back_at = []
    with np.errstate(all="ignore"):
        base, by_ret, clash = _base_price(np.where(line, c, np.nan), chg, ret)
        num = np.where(_positive(shares), shares, np.where(_positive(raw_mcap) & line, raw_mcap / c, np.nan))
        for i in range(T):
            ln, tr = line[i], traded[i] & line[i]
            new, old = ln & ~seen, ln & seen
            back, usual, stop = old & tr & gap, old & tr & ~gap, old & ~tr
            b, no = base[i], ~np.isfinite(base[i])
            b = np.where(no & back, np.where(_positive(o[i]), o[i], c[i]), np.where(no & old, prev, b))
            p, s = b / c0, num[i] / n0
            blind = ~np.isfinite(s)
            s = np.where(blind, 1.0, s)
            k, more = p * s, BO._gt(s, 1.0 + TOL_FIT)
            split = ~BO._gt(1.0 - TOL_FIT, k) & ~BO._gt(k, 1.0 + TOL_FIT)
            k = np.where(more & ~split, p, k)                                        # 늘어난 주식은 남의 몫
            low, high = BO._gt((1.0 - TOL_FIT) * H, k), BO._gt(k, (1.0 + TOL_FIT) * H)
            cured = high & BO._gt(p, 1.0 + TOL_FIT)
            g = np.where(low, k, np.where(cured, np.minimum(H, 1.0 - cut), H))
            f = np.where(back, idx0 * g, np.where(stop, idx0 * H, idx0)) / b
            fac[i] = np.where(new, 1.0 / c[i], np.where(old, f, np.nan))
            H = np.where(stop, H * np.minimum(1.0, c[i] / b), H)
            val[i] = np.where(new, 1.0, np.where(stop, idx0 * H, np.where(old, f * c[i], np.nan)))
            used[i] = b
            for name, hit in (("평소 날 기준가 ≠ 앞 종가", usual & ~no & (np.abs(b / prev - 1.0) > TOL_BASE)), ("등락률로 구한 기준가", old & by_ret[i]), ("어긋난 기준가", old & clash[i]),
                              ("모르는 기준가(평소)", (usual | stop) & no), ("모르는 기준가(재개)", back & no), ("주식수 모름", back & blind), ("재개 ①", back & low),
                              ("재개 ②", back & ~low & ~high), ("재개 ③", back & cured), ("재개 ④", back & high & ~cured), ("남의 몫 신주로 봄", back & more & ~split),
                              ("분할로 봄", back & more & split)):
                n[name] += int(hit.sum())
            back_at += [(i, j) for j in np.flatnonzero(back)]
            reset = new | back | usual
            idx0, c0, n0, H = np.where(reset, val[i], idx0), np.where(reset, c[i], c0), np.where(reset, num[i], n0), np.where(reset, 1.0, H)
            gap = ~reset & (gap | (seen & ~tr))
            prev, seen = np.where(ln, c[i], prev), seen | ln
        for i, j in back_at:                                                         # 진단만: 재개 뒤의 주식수는 지수에 쓰지 않는다
            n["재개 뒤 주식수 바뀜"] += int(bool((np.abs(num[i + 1:i + 1 + GONE_DAYS, j] / num[i, j] - 1.0) > SHARE_JUMP).any()))
    return val, fac, used, dict(n)


def _change(level: np.ndarray) -> np.ndarray:
    """평가값 표 → 하루 변화. 첫 값이 있는 날은 0, 그 앞은 NaN."""
    r = np.full(level.shape, np.nan)
    r[1:] = level[1:] / level[:-1] - 1.0
    r[np.isnan(r) & np.isfinite(level)] = 0.0
    return r


def _finish(raw, cal, codes, prefix, kind, a, *, cut, line, value, opened, univ, gate, div, buy, sell, counts, lock=None, limits=None, w_lists=None) -> Pack:
    """시장마다 만든 표 → 묶음. value = 줄이 있는 날의 깎기 전 평가값, div·buy·sell = 이 시장 달력 표(죽음은 여기서 넣는다)."""
    com, N = raw["common"], len(codes)
    idx, cols = com["spx"].index, [prefix + str(c) for c in codes]
    blank, off, gone, dead = day_states(line, a["traded"])
    full = _carry(np.where(line & ~dead, value, np.nan))                             # 죽은 뒤에는 줄이 돌아와도 마지막 줄 날의 값 그대로
    state = blank | (off > GONE_DAYS) | dead
    mark = np.where(state, full * (1.0 - cut), full)
    bars = BO.valid_bars(a["o"], a["h"], a["l"], a["c"])
    live = a["traded"] & bars
    cand = univ & a["traded"] & (np.cumsum(a["traded"], axis=0) >= BO.MIN_DAYS) & ~dead
    at = cal.searchsorted(idx, side="right") - 1                                     # 미국 날마다 그날까지의 마지막 이 시장 거래일(휴장이면 앞 날의 상태를 잇는다)

    def carry(x, empty):
        out = np.full((len(idx), N), empty, dtype=x.dtype)
        out[at >= 0] = x[at[at >= 0]]
        return out

    def table(x):
        return pd.DataFrame(x, index=idx, columns=cols)

    def own(x, empty):                                                               # 이 시장이 쉬는 미국 날은 empty
        return pd.DataFrame(x, index=cal, columns=cols).reindex(idx, fill_value=empty)
    gone_us = carry(dead, False)
    tab = {k: pd.concat([pd.DataFrame({SPX: s}), t], axis=1) for k, s, t in (
        ("rets", com["spx"], table(_change(carry(mark, np.nan)))), ("div", spx_div(com["shiller"], idx), own(np.where(dead, 0.0, div), 0.0)))}
    end = _ends(line)
    lost = {cols[j]: cal[end[j]] for j in range(N) if end[j] >= 0}
    holes = np.zeros(line.shape, dtype=int)
    holes[1:] = np.where(line[1:], gone[:-1], 0)                                     # 줄이 돌아온 날에 앞의 빈 날 수
    no = np.zeros(line.shape, dtype=bool)
    low, high = limits if limits is not None else (no, no)
    low, high = low & opened, high & opened
    counts = {**raw.get("counts", {}), **counts, "종목": N, "끊긴 종목": len(lost), "줄이 끝난 종목": len(lost), "1~19일 구멍": int(((holes > 0) & (holes < GONE_DAYS)).sum()),
              "20거래일 넘게 비었다 돌아온 종목": int((holes >= GONE_DAYS).any(axis=0).sum()), "쉰 날 21일 이상": int((off > GONE_DAYS).sum()),
              "시가 하한가": int(low.sum()), "시가 상한가": int(high.sum()), "시가만 정상인 날": int((opened & ~bars).sum())}
    return Pack(market=raw["market"], cal=cal, codes=list(codes), cols=cols, o=a["o"], h=a["h"], l=a["l"], c=a["c"], last=full, turn=a["turn"], traded=a["traded"], live=live,
                lock=no if lock is None else lock, cand=cand, end=end, gate=gate, open_ok=opened, limit_open=low, limit_up_open=high, blank=blank, off=off, dead=dead,
                mark_full=full, mark_cut=mark, cut=cut, no_stop=table(carry(state, False)), tax_skip=table(carry(blank, False)), rets=tab["rets"], div=tab["div"], fx=com["fx"],
                spx_open=com["spx_open"], tradable={"buy": own(buy & ~dead, False), "sell": own(sell, False) | gone_us}, kinds={SPX: "spx", **{c: kind for c in cols}}, delist=lost,
                counts=counts, dv=f"{com['dv']}|{raw['dv']}", w_lists=None if w_lists is None else {i: [j for j in js if not dead[i, j]] for i, js in w_lists.items()}, raw=raw)


def _late_quotes(spells, cal, line, at) -> int:
    """편출된 뒤에도(다음 편입 전까지) 시세 줄이 GONE_DAYS거래일 넘게 이어지는 기호 수."""
    out = set()
    for t, j in at.items():
        ss = sorted((s for s in spells if s.ticker == t), key=lambda s: s.start)
        for s, nxt in zip(ss, [*ss[1:], None]):
            if s.end is not None:
                m = (cal >= pd.Timestamp(s.end)) & ((cal < pd.Timestamp(nxt.start)) if nxt is not None else True)
                if int(line[m, j].sum()) > GONE_DAYS:
                    out.add(t)
    return len(out)


def build_us(raw: dict, cut=None) -> Pack:
    """미국 원자료 → 묶음. 후보 = 편입일부터 편출일 전날까지 지수 안에 있던 표본 종목(구간마다 그 날짜대로), 정체 제외 기호는 정한 날까지 뺀다."""
    com, cut = raw["common"], _cut_of("us", cut)
    cal = com["spx"].index[com["spx"].index <= US_LAST]
    codes = sorted(raw["px"])
    T, N = len(cal), len(codes)
    x = {c: np.full((T, N), np.nan) for c in PX_COLS}
    for j, t in enumerate(codes):
        f = raw["px"][t].reindex(cal)
        for c in PX_COLS:
            x[c][:, j] = f[c].to_numpy(dtype=float)
    line = _positive(x["close"])
    with np.errstate(invalid="ignore", over="ignore"):
        fac = x["adj_factor"]                                                        # 유한한 양수가 아니면 그날 값이 깨진 것이 된다(valid_bars·_carry가 거름)
        a = {k: x[c] * fac for k, c in (("o", "open"), ("h", "high"), ("l", "low"), ("c", "close"))}
        a["turn"] = x["close"] * x["volume"]
        a["traded"] = line & (x["volume"] > 0)                                       # 거래량을 모르면 정지 날
    at = {t: j for j, t in enumerate(codes)}
    univ = np.zeros((T, N), dtype=bool)
    for s in raw["spells"]:
        if s.ticker in at:
            univ[(cal >= pd.Timestamp(s.start)) & ((cal < pd.Timestamp(s.end)) if s.end is not None else True), at[s.ticker]] = True
    for t, day in ID_MASK.items():
        if t in at:
            univ[cal <= pd.Timestamp(day), at[t]] = False
    carry, y = _carry(fac), np.zeros((T, N))
    if T:
        y[1:] = np.nan_to_num(carry[1:] / carry[:-1] - 1.0)
    many = Counter(s.ticker for s in raw["spells"] if s.ticker in at)
    live = a["traded"] & BO.valid_bars(a["o"], a["h"], a["l"], a["c"])
    level = (1.0 + com["spx"].fillna(0.0)).cumprod().where(com["spx"].notna())
    return _finish(raw, cal, codes, "US_", "us_stock", a, cut=cut, line=line, value=a["c"], opened=a["traded"] & _positive(a["o"]), univ=univ, gate=BO.index_gate(level).reindex(cal).to_numpy(bool),
                   div=np.where((y > 0) & (y <= DIV_MAX + BO.EPS), y, 0.0), buy=live, sell=live,
                   counts={"지수 구간 둘 이상인 기호": sum(k > 1 for k in many.values()), "편출 뒤 시세가 이어진 기호": _late_quotes(raw["spells"], cal, line, at), "정체 제외 구간": len(ID_MASK)})


def build_kr(raw: dict, top_n: int = TOP_N, cut=None) -> Pack:
    """한국 원자료 → 묶음. 후보 = 직전 달 마지막 한국 거래일의 시가총액 상위 top_n 보통주(FE.stock_candidates, 상장폐지 종목 포함). 거래일은 긴 표가 아니라 kr_cal이 정한다."""
    cut, stock = _cut_of("kr", cut), stock_of(raw)
    p, cal = stock["panel"], stock["panel"].dates
    memo: dict[int, list] = {}

    def top(i):
        if i not in memo:
            memo[i] = FE.stock_candidates(stock, cal[i], top_n) if i >= 0 else []
        return memo[i]
    month = np.asarray(cal.year * 12 + cal.month)
    starts = [i for i in range(1, len(cal)) if month[i] != month[i - 1]]             # 새 달의 첫 거래일
    spans = [(i, (starts[m + 1] if m + 1 < len(starts) else len(cal)), top(i - 1)) for m, i in enumerate(starts)]
    decide = sorted({int(cal.searchsorted(d, side="right") - 1) for d in MD.decision_days(raw["common"]["spx"].index)} - {-1})
    codes = sorted({c for _, _, cs in spans for c in cs} | {c for i in decide for c in top(i)})
    at = {c: j for j, c in enumerate(codes)}
    arr = lambda f: f[codes].to_numpy(dtype=float)  # noqa: E731
    o, c, high, low = arr(p.open), arr(p.close), arr(p.high), arr(p.low)
    line = p.listed[codes].to_numpy(bool) & _positive(c)
    traded = p.traded[codes].to_numpy(bool) & line
    value, fac, base, counts = kr_holder_index(o, c, arr(stock["chg"]), arr(p.ret), arr(p.shares), arr(stock["raw_mcap"]), line, traded, cut)
    width = np.array([KR.limit_width(d) for d in cal]).reshape(-1, 1)
    with np.errstate(invalid="ignore", divide="ignore", over="ignore"):
        a = {"o": o * fac, "h": high * fac, "l": low * fac, "c": value, "turn": arr(p.value), "traded": traded}
        lock = (high == low) & (arr(p.ret) <= -width)                                # 종일 하한가: 못 판다
        jump = o / base - 1.0
        limits = jump <= -width, jump >= width
    univ = np.zeros((len(cal), len(codes)), dtype=bool)
    for i, j, cs in spans:
        univ[i:j, [at[c] for c in cs]] = True
    per = pd.DataFrame(p.listed.to_numpy(bool)).groupby(month).any().sum(axis=1).to_numpy()
    counts["종목 수 급감 달"] = int((per[1:] < (1.0 - MONTH_DROP) * per[:-1]).sum())
    live = traded & BO.valid_bars(a["o"], a["h"], a["l"], a["c"])
    buy, sell = (t.to_numpy(bool) & live for t in MD._stock_flags(p, codes))
    return _finish(raw, cal, codes, "KS_", "kr_stock", a, cut=cut, line=line, value=value, opened=traded & _positive(o), univ=univ, lock=lock, limits=limits,
                   gate=BO.index_gate(raw["k"]).reindex(cal, fill_value=False).to_numpy(bool), div=np.zeros(line.shape), buy=buy, sell=sell, counts=counts,
                   w_lists={i: [at[c] for c in top(i)] for i in decide})


def build(raw: dict, cut=None) -> Pack:
    """가공 전 자료 → 묶음. cut = 깎기(None이면 CUT[시장], 0이면 깎기 없는 묶음, 음수·1 이상은 ValueError)."""
    return build_us(raw, cut) if raw["market"] == "us" else build_kr(raw, cut=cut)


# ---------------------------------------------------------------- 읽기

def _kr_gaps(px: pd.DataFrame) -> list[str]:
    """한국 긴 표에서 모자란 것: 없는 열·통째로 빈 열·어느 종목에도 값이 없는 날(건수만). 읽을 때만 본다."""
    x = px[px["market"].isin(P.MARKETS)].drop_duplicates(["date", "code"])            # Panel.build가 고르는 줄과 같다
    col = {c: x[c] if c in x.columns else pd.Series(np.nan, index=x.index) for c in _KR_NUM}
    ok = {c: (np.isfinite(v) & (v > 0)) if c not in ("chg", "ret", "volume", "value") else np.isfinite(v) for c, v in col.items()}      # 등락·거래량의 0은 아는 값
    bad, empty = [], set()
    for c, name in _KR_NAMES.items():
        if c not in x.columns or not ok[c].any():
            empty.add(c)
            bad.append(f"한국 주식 {name}({'없음' if c not in x.columns else '빈 값'})")
    line = ok["close"]
    traded = line & (col["volume"].where(col["volume"].notna(), col["value"]) > 0)
    checks = [(_KR_NAMES[c], traded, ok[c]) for c in ("open", "high", "low") if c not in empty]
    checks += [("전일 대비·등락률", traded, ok["chg"] | ok["ret"]), ("상장주식수·시가총액", line, ok["shares"] | ok["mcap"]), ("거래량·거래대금", line, ok["volume"] | ok["value"])]
    for name, need, have in checks:
        day = pd.DataFrame({"need": need, "have": have}).groupby(x["date"].to_numpy()).any()
        n = int((day["need"] & ~day["have"]).sum())
        if n:                                                                        # 줄이 있는 날인데 어느 종목에도 값이 없음
            bad.append(f"한국 주식 {name}(빈 날 {n}일)")
    return bad


def _load_kr(conn, store):
    px, b = KR.kr_stock_read(conn, store)
    files = sum("parquet" in x for x in b)
    bad = ([f"한국 주식 시세 {files}건(달 파일 없음)"] if files else []) + [x for x in b if "parquet" not in x]
    if not b:
        px = px[[c for c in _KR_KEEP if c in px.columns]].copy()
        for c in _KR_NUM:
            if c in px.columns:
                px[c] = pd.to_numeric(px[c], errors="coerce").astype(float)
        bad += _kr_gaps(px)
    k = None
    try:
        k, _, why = KR._k_levels(store)
        if why:
            bad.append(why)
    except Exception as e:  # noqa: BLE001
        bad.append(f"코스피200 읽기 실패({type(e).__name__})")
    used = {}
    if not bad:
        try:                                                       # 자료 버전용으로 한 번 더 읽는다 — 이 읽기의 실패도 모름
            man = store.get_json("kr/px/manifest.json")
            if not isinstance(man, dict) or not man:
                bad.append("한국 주식 받은 목록(없거나 모양 틀림)")
            else:                                                  # 봉인 뒤 달은 쓰지 않는 자료라 버전에 넣지 않는다(이번 달 항목은 평일마다 바뀐다)
                used = {m: v for m, v in man.items() if isinstance(m, str) and _MONTH.fullmatch(m) and m <= R.LAST.strftime("%Y-%m")}
                if not used:
                    bad.append("한국 주식 받은 목록(봉인 앞 달 없음)")
        except Exception as e:  # noqa: BLE001
            bad.append(f"한국 주식 받은 목록(읽기 실패 {type(e).__name__})")
    if bad:
        return None, bad
    cal = pd.DatetimeIndex(np.sort(px.loc[px["market"].isin(P.MARKETS), "date"].unique()))
    return {"kr_px": px, "kr_cal": cal, "k": k, "counts": {}, "dv": f"krpx:{_digest([used, _values_digest(k)])}"}, []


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
