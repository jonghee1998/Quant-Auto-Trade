"""추세선 돌파(Fable 설계 #808) 신호와 체결 규칙 — 순수 함수만(DB·R2·시각 읽기 없음). 설계 글과 읽기 (가)~(하)는 docs/LAB_FORECAST.md
'추세선 돌파 규칙 판 TK_RULE_10·11'에 결과를 보기 전에 고정했다. 숫자를 결과를 본 뒤 바꾸지 않는다.

- 입력은 그 시장 거래일 달력 위의 T×N 배열(종목마다 한 열): 수정 시가·고가·저가·종가, 거래대금, 거래된 날(줄이 있고 거래량 > 0). 줄이 없는 날은 NaN.
- 어느 날 t의 값도 t 뒤의 시세를 보지 않는다: 고점·저점은 뒤 n일째(confirm_day)부터만 쓴다.
- 창의 셈법(읽기 (나)): 고점 앞뒤 창·앞 20일은 시장 달력, 120·60·252·63일은 그 종목이 거래된 날 수(count).
- 가격 비교에는 상대 오차 EPS를 둔다(배율을 곱해 생기는 끝자리 차이로 '같음'이 '넘음'이 되지 않게).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view

EPS = 1e-9
LINE_GAP = 120          # 하락선 두 고점의 최대 간격(그 종목이 거래된 날 수)
LINE_LIFE = 60          # 둘째 고점 뒤 선이 살아 있는 날 수
VOL_DAYS = 20           # 거래대금 평균 창(신호일 제외)
MIN_DAYS = 252          # 신호에 필요한 거래된 날 수
HIGH_DAYS = 252         # 최고 고가 창(신호일 포함)
INDEX_DAYS = 200        # 시장 필터의 평균 창(신호일 포함)
LEADER_DAYS = 63        # W 판: P 신호를 찾는 창(결정일 포함)
GAP_MAX = 0.03          # 시가 갭이 이보다 크면 건너뜀
WIDTH_MAX = 0.08        # 손절폭 ÷ 시가가 이보다 크면 건너뜀

NO_TRADE, GAP, UNDER, WIDE = "거래 없음", "시가 갭", "시가가 손절선 이하", "손절폭"      # 매수 건너뜀 이유
STOP, TARGET = "손절", "목표"
AT_OPEN, INTRADAY = "시가", "장중"


@dataclass(frozen=True)
class Knobs:
    """판 하나의 조절값(기본 = P). sell = 목표에 닿은 날 파는 몫(0.5 절반 · 0 안 팔고 손절선만 매수가로 · 1 전량)."""
    n: int = 5                      # 고점·저점 앞뒤 일수
    mult: float = 1.5               # 거래대금 배수
    target: float = 2.0             # 목표(R 배수)
    sell: float = 0.5
    near: float | None = None       # 신호일 종가 >= 252일 최고 고가 × near일 때만
    gate: bool = False              # 시장 지수 종가 > 200일 평균일 때만 새로 삼


PLATES = {
    "P": Knobs(),
    "PA": Knobs(sell=0.0),
    "PB": Knobs(sell=1.0),
    "H": Knobs(sell=0.0, near=0.85),
    "S": Knobs(sell=0.0, near=0.85, gate=True),
}


def _gt(a, b):
    """a가 b보다 엄격히 큼(EPS만큼의 끝자리 차이는 같음으로 봄). NaN은 False."""
    return a > b + EPS * np.abs(b)


def valid_bars(o, h, l, c):  # noqa: E741
    """값이 깨지지 않은 날: 네 값이 유한한 양수이고 고가 >= max(시가, 종가), 저가 <= min(시가, 종가)."""
    with np.errstate(invalid="ignore"):
        fin = np.isfinite(o) & np.isfinite(h) & np.isfinite(l) & np.isfinite(c) & (o > 0) & (h > 0) & (l > 0) & (c > 0)
        return fin & ~_gt(np.maximum(o, c), h) & ~_gt(l, np.minimum(o, c))


def pivots(x, ok, n: int, high: bool = True):
    """고점(high=True)·저점인 날 표. 앞뒤 n거래일보다 모두 엄격히 높아야(낮아야) 하고 2n+1일이 모두 ok여야 한다."""
    out = np.zeros(x.shape, dtype=bool)
    T = len(x)
    if T < 2 * n + 1 or not x.shape[1]:
        return out
    s = np.where(ok, x if high else -x, np.nan)
    w = sliding_window_view(s, n, axis=0).max(axis=-1)            # w[i] = i..i+n-1의 최댓값(NaN이 하나라도 있으면 NaN)
    mid = s[n:T - n]
    with np.errstate(invalid="ignore"):
        out[n:T - n] = _gt(mid, w[:T - 2 * n]) & _gt(mid, w[n + 1:T - n + 1])
    return out


def confirm_day(i: int, n: int) -> int:
    """i일의 고점·저점을 처음 쓸 수 있는 날: 뒤 n일째 종가가 나온 날."""
    return i + n


@dataclass
class Table:
    """종목마다 한 번 계산한 날짜×종목 표(모두 그날까지의 값만)."""
    hit: np.ndarray         # 신호 ①②③⑤(후보·고점 근처·시장 필터·이미 든 종목은 부르는 쪽이 거른다)
    down: np.ndarray        # 살아 있는 하락선의 그날 값(없으면 NaN). 처음 넘은 날까지만 있다
    up: np.ndarray          # 상승 추세선의 그날 값(없으면 NaN)
    peak: np.ndarray        # 그날까지 확정된 가장 최근 고점의 날 번호(없으면 -1)
    trough: np.ndarray      # 저점
    ratio: np.ndarray       # 거래대금 ÷ 앞 20거래일 평균(모두 거래된 날이 아니면 NaN)
    high252: np.ndarray     # 252거래일 최고 고가(당일 포함, 거래된 날 252개가 안 되면 NaN)
    count: np.ndarray       # 거래된 날 수(당일 포함)


def _pairs(where, n: int, T: int):
    """확정된 점 목록 → (앞 점 a, 뒤 점 b, 이 짝을 쓰는 첫날, 다음 점이 확정되는 날)."""
    for m, b in enumerate(where):
        a = where[m - 1] if m else -1
        yield int(a), int(b), confirm_day(int(b), n), (confirm_day(int(where[m + 1]), n) if m + 1 < len(where) else T)


def _down(h, c, cv, k, peaks, n, down, peak):
    """종목 하나의 하락선: down·peak 열을 채우고, 선을 처음 넘은 날 가운데 신호가 될 수 있는 날(확정일 뒤·유효 기간 안)을 준다."""
    T, first = len(c), []
    for a, b, start, stop in _pairs(peaks, n, T):
        peak[start:stop] = b
        if a < 0 or not _gt(h[a], h[b]) or k[b] - k[a] > LINE_GAP:
            continue
        stop = min(stop, int(np.searchsorted(k, k[b] + LINE_LIFE, side="right")))
        if stop <= b + 1:
            continue
        line = h[b] + (h[b] - h[a]) / (k[b] - k[a]) * (k[b + 1:stop] - k[b])
        over = np.flatnonzero(cv[b + 1:stop] & _gt(c[b + 1:stop], line))          # 둘째 고점 다음 날부터 — 확정 전에 넘어도 선은 끝
        end = b + 1 + int(over[0]) if len(over) else stop - 1                     # 선이 있는 마지막 날(처음 넘은 날 포함)
        start = max(start, b + 1)
        if end >= start:
            down[start:end + 1] = line[start - b - 1:end - b]
            if len(over):
                first.append(end)
    return first


def _up(low, k, troughs, n, up, trough):
    """종목 하나의 상승 추세선 값. 가장 최근 확정 저점 두 개가 오르는 순서일 때만, 간격·유효 기간 제한 없음."""
    T = len(low)
    for a, b, start, stop in _pairs(troughs, n, T):
        trough[start:stop] = b
        if a >= 0 and start < T and _gt(low[b], low[a]):
            up[start:stop] = low[b] + (low[b] - low[a]) / (k[b] - k[a]) * (k[start:stop] - k[b])


def _rolling_high(h, c, traded, days):
    """거래된 날 days개(당일 포함)의 최고 고가. 고가가 종가보다 낮은 깨진 날은 종가를 쓴다(문턱이 낮아지지 않게)."""
    out = np.full(h.shape, np.nan)
    top = np.fmax(np.where(np.isfinite(h), h, np.nan), np.where(np.isfinite(c), c, np.nan))
    for j in range(h.shape[1]):
        i = np.flatnonzero(traded[:, j])
        if len(i) >= days:
            out[i, j] = pd.Series(top[i, j]).rolling(days).max().to_numpy()
    return out


def table(a: dict, *, n: int = 5, mult: float = 1.5) -> Table:
    """a = {'o','h','l','c': 수정 가격, 'turn': 거래대금, 'traded': 거래된 날} (모두 T×N). n·mult는 이웃용 조절값."""
    o, h, lo, c, turn = (np.asarray(a[x], dtype=float) for x in ("o", "h", "l", "c", "turn"))
    traded = np.asarray(a["traded"], dtype=bool)
    shape, T = c.shape, len(c)
    ok = traded & valid_bars(o, h, lo, c)
    with np.errstate(invalid="ignore"):
        cv = traded & np.isfinite(c) & (c > 0)                                    # 종가로 판단할 수 있는 날
    count = np.cumsum(traded, axis=0, dtype=np.int64)
    hi, low = pivots(h, ok, n), pivots(lo, ok, n, high=False)
    down, up = np.full(shape, np.nan), np.full(shape, np.nan)
    peak, trough = np.full(shape, -1, dtype=np.int64), np.full(shape, -1, dtype=np.int64)
    cross = np.zeros(shape, dtype=bool)
    for j in range(shape[1]):
        for i in _down(h[:, j], c[:, j], cv[:, j], count[:, j], np.flatnonzero(hi[:, j]), n, down[:, j], peak[:, j]):
            cross[i, j] = True
        _up(lo[:, j], count[:, j], np.flatnonzero(low[:, j]), n, up[:, j], trough[:, j])
    ratio = np.full(shape, np.nan)
    if T > VOL_DAYS and shape[1]:
        v = np.where(traded & np.isfinite(turn), turn, np.nan)
        mean = sliding_window_view(v, VOL_DAYS, axis=0)[:-1].mean(axis=-1)        # i일의 앞 20거래일(하루라도 거래가 없으면 NaN)
        with np.errstate(invalid="ignore", divide="ignore"):
            ratio[VOL_DAYS:] = np.where(mean > 0, v[VOL_DAYS:] / mean, np.nan)
    prev = np.zeros(shape, dtype=bool)
    prev[1:] = cv[:-1]                                                            # 전날 종가를 모르면 '처음 넘은 날'이라 할 수 없다
    with np.errstate(invalid="ignore"):
        hit = cross & ok & prev & _gt(c, o) & _gt(ratio, mult) & (count >= MIN_DAYS)
    return Table(hit, down, up, peak, trough, ratio, _rolling_high(h, c, traded, HIGH_DAYS), count)


def near_high(t: Table, c, i: int, j: int, near: float) -> bool:
    """i일 종가가 252거래일 최고 고가 × near 이상인가(모르면 False)."""
    top = t.high252[i, j]
    return bool(np.isfinite(top) and np.isfinite(c[i, j]) and not _gt(top * near, c[i, j]))


def index_gate(level: pd.Series) -> pd.Series:
    """시장 필터: 지수 종가 > 200거래일 평균(당일 포함). 값이 200개보다 적거나 창 안에 빈 값이 있으면 False(닫힘)."""
    s = level.astype(float)
    return pd.Series(_gt(s.to_numpy(), s.rolling(INDEX_DAYS, min_periods=INDEX_DAYS).mean().to_numpy()), index=level.index, dtype=bool)


def skip_reason(open_: float, close_d: float, stop: float, tradable: bool) -> str | None:
    """다음 날 시가 매수를 건너뛸 이유(없으면 None). close_d = 신호일 종가, stop = 신호일 저가(모두 수정 가격)."""
    if not tradable:
        return NO_TRADE
    if _gt(open_, close_d * (1.0 + GAP_MAX)):
        return GAP
    if not _gt(open_, stop):
        return UNDER
    if (open_ - stop) / open_ > WIDTH_MAX + EPS:
        return WIDE
    return None


def day_fill(o: float, h: float, l: float, stop: float, target: float | None):  # noqa: E741
    """하루의 장중 주문 → (손절|목표, 체결 가격, 시가|장중) 또는 None. 같은 날 둘 다 닿으면 손절 먼저(전량) — 시가가 목표 위인 날도 저가가 손절선에 닿으면 손절."""
    if not _gt(o, stop):
        return STOP, float(o), AT_OPEN
    if not _gt(l, stop):
        return STOP, float(stop), INTRADAY
    if target is not None:
        if not _gt(target, o):
            return TARGET, float(o), AT_OPEN
        if not _gt(target, h):
            return TARGET, float(target), INTRADAY
    return None


def line_broken(c: float, up: float) -> bool:
    """종가가 상승 추세선 아래인가. 선이 없거나 종가를 모르면 False(같으면 깨진 것이 아님)."""
    return bool(np.isfinite(c) and c > 0 and np.isfinite(up) and _gt(up, c))


def leader_scores(t: Table, c, sig, i: int, js) -> dict:
    """W 판 점수: 최근 63거래일(당일 포함) 안의 가장 최근 P 신호일 종가 이상인 종목만 → {열 번호: 종가 ÷ 252거래일 최고 고가}. sig = 후보였던 날의 신호 표."""
    out = {}
    for j in js:
        s = np.flatnonzero(sig[:i + 1, j])
        if not len(s) or t.count[i, j] - t.count[s[-1], j] >= LEADER_DAYS:
            continue
        x, top = c[i, j], t.high252[i, j]
        if np.isfinite(x) and np.isfinite(top) and not _gt(c[s[-1], j], x):
            out[j] = float(x / top)
    return out
