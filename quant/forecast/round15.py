"""15차(Fable 설계 #323) — 같은 지수를 따르는 국내 상장 ETF 형제 사이 '상대 괴리' 갈아타기(X 가족). lab-kr `ids=R15_GATES`·`R15`.

질문: 같은 기초지수 ETF 묶음 안에서 그날 값(종가 ÷ NAV)이 형제보다 비싼 것을 팔고 가장 싼 것으로 옮겨 타면, 비용 뒤에도 그 지수를
그냥 들기(묶음이 처음 열린 날 순자산 최대 ETF)보다 1년 구간 60% 이상에서 더 버는가. 시장 방향 노출은 0이다(늘 같은 지수).

- 자료: R2 `kr/etf_all/`(KRX 'ETF 일별매매정보' 전부, 레버리지·인버스 제외). 발견 2010-01-04~2023-12-28, S&P500 환노출 현물 묶음은
  읽자마자 버린다(확인 구간 보호 — 남아 있으면 멈춤). 확인(R15C)은 올린 칸이 있을 때만 따로 만든다.
- 묶음: 기초지수 이름(공백·대소문자·괄호·TR/PR/NTR/총수익·원화 꼬리 뗌) + 환헤지 표시. 이름에 레버리지·인버스·2X·커버드콜·액티브·타겟이 든 ETF는 뺀다.
- 자격: 상장(첫 줄) 뒤 60거래일, 전날까지 20일 거래대금 중앙값 ≥ 5억 원, 그날 거래량 > 0. 자격 ETF 2개 이상이면 묶음이 열린다.
- 총수익: 종가 + 분배금. 분배금은 NAV 하루 수익이 자기 기초지수 수익보다 0.3%p 넘게 낮은 날(분배락)에 (지수 수익 − NAV 수익) × 전날 NAV.
- 신호: rp = ln(종가 ÷ NAV) − 묶음 자격 ETF들의 중앙값, dv = rp − 그 ETF rp의 지난 60거래일 평균. d 종가 신호 → d+1 종가 체결.
- 비용: 갈아탈 때 파는 쪽·사는 쪽 각각 편도 0.05%, 1년 구간마다 시작일에 칸 쪽 편도 0.05%(`start_cost`). 보수는 NAV·가격에 이미 빠짐.
- 장부: 묶음마다 '칸'과 '기준'을 따로 굴리고, 그날 들어와 있는 묶음들의 하루 수익을 같은 비중으로 평균해 모은 장부를 만든다.
누적 시도(N 672)와 실효 독립 시도 N_eff(설계 표 62 → 15차 +1 = 63, DB 기록으로 다시 센 값이 크면 그것)를 같이 적는다. DSR은 N_eff로.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import time
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from quant.lab import multitest as MT
from quant.lab import windows as W

from . import round10 as R10
from . import round11 as R11
from . import round13 as R13

PLAN_ISSUE = 323
PREV_TRIALS = 672
KEY = "R15"
PERIOD = "dev"
DISC_FIRST = pd.Timestamp("2010-01-04")
DISC_END = pd.Timestamp("2023-12-28")
N_EFF_TABLE = 62                       # 1~14차 묶음 수(설계 #323 표)
N_EFF_ADD = 1                          # 15차 X 가족
LIST_DAYS = 60
VALUE_MIN = 5e8
VALUE_WIN = 20
COST = 0.0005                          # 편도
EX_GAP = -0.001                        # 분배락: NAV 수익 − 지수 수익 < −0.10%p — 설계 0.30%p가 XG3에서 미달(연 −0.68%p)해 미리 정한 대응 ②로 바꿈(관문 2회차, 수익 안 봄)
EX_GAP_DESIGN = -0.003                 # 설계 #323의 문턱(보고용)
BLOCK_AFTER = 3                        # 찾은 분배락 날 포함 3거래일(그날·+1·+2) 사고팔지 않음
BLOCK_MONTH_END = 4                    # 지난해까지 분배락이 있었던 달의 마지막 4거래일(앞쪽 2일을 미래 정보 없이 대신 — PM)
DV_WIN = 60
CLEAN_CORR = 0.98                      # 분배 재구성: 자기 기초지수와 NAV 하루 수익 상관(PM — 환율 섞인 지수는 분배락을 못 찾음)
NAV_CORR = 0.99                        # XG2: 묶음 안 NAV 하루 수익 상관
MIN_OBS = 60
WIN_BAR = 0.60
DSR_BAR = 0.50
FWER = 0.10
SEED = 20261203
MISSING_MAX = 0.01                     # XG0 빈 날 ≤ 1%
XG3_TOL = 0.0065                       # 0.5%p + 보수 차이 0.15%p(국내 코스피200 ETF 보수 범위 — 자료에 보수가 없음, PM)
KODEX200 = "069500"
EXCLUDE_WORDS = ("레버리지", "인버스", "2X", "3X", "커버드콜", "액티브", "타겟")
HEDGE_WORDS = ("(H)", "HEDGED", "HEDGE", "환헤지", "헤지")
SUFFIXES = ("GROSSTOTALRETURN", "NETTOTALRETURN", "TOTALRETURN", "PRICERETURN", "NETRETURN", "총수익", "NTR", "GTR", "TR", "PR", "NET")
DROP_TOKENS = ("INDEX", "지수", "원화환산", "원화", "KRW")
CONFIRM_KEY = "S&P500"                 # 확인 묶음(환노출 현물) — 발견에서 버림
FAMILY = {"X": "같은 지수 ETF 상대 괴리"}


def cells() -> list[dict]:
    cs = [
        {"id": "X1_RP10", "family": "X", "rule": "rule", "feat": "rp", "theta": 0.0010},
        {"id": "X2_RP25", "family": "X", "rule": "rule", "feat": "rp", "theta": 0.0025},
        {"id": "X3_DV10", "family": "X", "rule": "rule", "feat": "dv", "theta": 0.0010, "win": DV_WIN},
        {"id": "X4_DV25", "family": "X", "rule": "rule", "feat": "dv", "theta": 0.0025, "win": DV_WIN},
        {"id": "X5_RIDGE", "family": "X", "rule": "ml", "model": "ridge", "theta": 0.0010, "after": ["X1_RP10", "X2_RP25", "X3_DV10", "X4_DV25"]},
        {"id": "X6_HGB", "family": "X", "rule": "ml", "model": "hgb", "theta": 0.0010, "after": ["X5_RIDGE"]},
        {"id": "X7_MLP", "family": "X", "rule": "ml", "model": "mlp", "theta": 0.0010, "after": ["X6_HGB"]},
    ]
    for c in cs:
        c["name"] = c["id"]
        c["hash"] = hashlib.sha256(json.dumps({k: v for k, v in c.items() if k != "name"}, sort_keys=True).encode()).hexdigest()[:12]
    return cs


def cells_hash(cs: list[dict]) -> str:
    return hashlib.sha256(json.dumps([c["hash"] for c in cs]).encode()).hexdigest()[:16]


# ---------------------------------------------------------------- 묶음 이름

def _up(s) -> str:
    return re.sub(r"\s+", "", str(s or "")).upper()


def excluded_name(name) -> bool:
    n = _up(name)
    return any(w in n for w in EXCLUDE_WORDS)


def hedged(name, index_name) -> bool:
    n, i = _up(name), _up(index_name)
    return any(w in n for w in HEDGE_WORDS) or any(w in i for w in HEDGE_WORDS)


def index_key(index_name) -> str | None:
    """기초지수 이름 → 묶음 열쇠: 공백·대소문자·괄호·'지수·INDEX·원화' 빼고, TR/PR/NTR/총수익 꼬리를 뗀다. 환헤지 낱말도 뗀다(표시는 따로)."""
    s = _up(index_name)
    if not s or s in ("NAN", "NONE", "-"):
        return None
    s = s.replace("(H)", "")
    s = re.sub(r"[()\[\]{}\-_.,·/]", "", s)
    for w in ("HEDGED", "HEDGE", "환헤지", "헤지") + DROP_TOKENS:
        s = s.replace(_up(w), "")
    changed = True
    while changed and s:
        changed = False
        for suf in SUFFIXES:
            if s.endswith(suf) and len(s) > len(suf):
                s, changed = s[: -len(suf)], True
    return s or None


def group_key(name, index_name) -> str | None:
    k = index_key(index_name)
    if k is None:
        return None
    return k + ("|H" if hedged(name, index_name) else "")


def is_confirm(key: str | None) -> bool:
    return key == CONFIRM_KEY


def confirm_like_name(name) -> bool:
    """이름으로 다시 보는 차단(설계 '남아 있으면 멈춤'): 환헤지 아닌 S&P500 현물 이름(TOP·성장·배당 등 다른 지수 이름은 제외)."""
    n = _up(name)
    if hedged(name, None) or "선물" in n or "FUTURES" in n:
        return False
    m = re.search(r"S&P500(TR|PR)?(\(합성\))?$", n)
    return bool(m)


# ---------------------------------------------------------------- 자료 → 묶음 패널

@dataclass
class Panel:
    key: str
    dates: pd.DatetimeIndex
    codes: list[str]
    close: np.ndarray
    nav: np.ndarray
    tr: np.ndarray          # 그날 총수익(종가 + 분배금), 줄이 없으면 NaN
    elig: np.ndarray        # bool
    block: np.ndarray       # bool: 사고팔지 않는 날
    na: np.ndarray          # 순자산
    value: np.ndarray
    shares: np.ndarray
    exdiv: np.ndarray       # bool: 찾은 분배락
    info: dict = field(default_factory=dict)


def trading_days(df: pd.DataFrame) -> pd.DatetimeIndex:
    """한국 거래일: 069500 줄로 본 거래일(휴장일 되풀이 줄 뺌, 10차와 같음). 069500이 없으면 줄이 있는 날 전부."""
    if (df["code"] == KODEX200).any():
        return R10.etf_trading_days(df)
    return pd.DatetimeIndex(sorted(pd.to_datetime(df["date"]).unique()))


def _per_code(g: pd.DataFrame, cal: pd.DatetimeIndex, *, gap: float = EX_GAP, ref: pd.Series | None = None) -> pd.DataFrame:
    """한 ETF의 날짜별 줄(거래일 달력에 맞춤) + 분배락·총수익·자격 재료. gap·ref(기준 지수 값)는 진단에서만 바꾼다."""
    g = g.drop_duplicates("date", keep="last").set_index("date").sort_index()
    first = g.index[0]
    g = g.reindex(cal[(cal >= first) & (cal <= g.index[-1])])
    idx = g["index_close"] if ref is None else ref.reindex(g.index)
    # 빈 줄·빈 칸 다음 날은 마지막 값부터(빈 날 수익 0, 움직임은 다음 날에 — Codex #325). 분배락은 NAV와 지수가 둘 다 있는 날끼리만 비교한다.
    both = g["nav"].notna() & idx.notna()
    pn = g["nav"].where(both).ffill().shift(1)
    pi = idx.where(both).ffill().shift(1)
    rn = (g["nav"] / pn - 1).where(both)
    rr = (idx / pi - 1).where(both)
    ex = ((rn - rr) < gap) & rn.notna() & rr.notna()
    dist = ((rr - rn) * pn).where(ex, 0.0).fillna(0.0)
    have = g["close"].notna()
    cum = dist.cumsum()                                                    # 종가가 빈 날의 분배금은 다음 종가 날로 넘긴다(Codex #325)
    carried = (cum - cum.where(have).ffill().shift(1).fillna(0.0)).where(have)
    pc = g["close"].ffill().shift(1)
    g["tr"] = g["close"] / pc - 1 + carried / pc
    g["exdiv"] = ex
    g["rn"], g["rr"] = rn, rr
    g["rn_nav"] = g["nav"] / g["nav"].ffill().shift(1) - 1
    g["listed"] = np.arange(len(g)) >= LIST_DAYS
    g["vmed"] = g["value"].shift(1).rolling(VALUE_WIN, min_periods=VALUE_WIN).median()
    return g


def clean_index(g: pd.DataFrame) -> bool:
    """분배금을 재구성할 수 있는 ETF: NAV 하루 수익이 자기 기초지수 하루 수익과 상관 ≥ 0.98(원화 기준으로 같이 움직임)."""
    j = g[["rn", "rr"]].dropna()
    j = j[(j["rn"].abs() < 0.3) & (j["rr"].abs() < 0.3)]
    if len(j) < MIN_OBS or j["rn"].std() == 0 or j["rr"].std() == 0:
        return False
    return bool(j["rn"].corr(j["rr"]) >= CLEAN_CORR)


def _month_end_block(dates: pd.DatetimeIndex, ex: pd.Series) -> np.ndarray:
    """지난해까지(그해 1월 1일 전) 분배락이 있었던 달(1~12월)의 마지막 BLOCK_MONTH_END 거래일 — 미래 정보 없이 '분배락 앞 2일'을 대신."""
    out = np.zeros(len(dates), dtype=bool)
    if not ex.any():
        return out
    exd = pd.DatetimeIndex(ex.index[ex.eq(True).to_numpy(dtype=bool)])
    per = pd.Series(np.arange(len(dates)), index=dates)
    last_k = per.groupby(dates.to_period("M")).apply(lambda s: list(s.iloc[-BLOCK_MONTH_END:]))
    for p, idxs in last_k.items():
        seen = exd[(exd.year < p.year) & (exd.month == p.month)]
        if len(seen):
            out[idxs] = True
    return out


def prepare(etf: pd.DataFrame, *, first: pd.Timestamp = DISC_FIRST, last: pd.Timestamp = DISC_END, drop_confirm: bool = True,
            fixed: dict | None = None) -> tuple[dict[str, Panel], dict]:
    """KRX 전체 ETF 일별 → 묶음 패널. fixed: 자료 품질 결정(깨끗한 지수·XG2 뺄 ETF)을 바깥에서 고정(흔들기 검사용)."""
    df = etf.copy()
    df["date"] = pd.to_datetime(df["date"])
    df = df[(df["date"] >= first) & (df["date"] <= last)]
    info: dict = {"rows_in": int(len(df))}
    cal = trading_days(df)
    df = df[df["date"].isin(cal)]
    df = df[~df["name"].map(excluded_name)]
    pairs = {pr: group_key(*pr) for pr in set(zip(df["name"], df["index_name"]))}
    df["key"] = [pairs[pr] for pr in zip(df["name"], df["index_name"])]
    info["no_index_name"] = int(df["key"].isna().sum())
    df = df[df["key"].notna()]
    conf = df["key"].map(is_confirm) | df["name"].map(confirm_like_name)
    info["confirm_rows_dropped"] = int(conf.sum())
    if drop_confirm:
        df = df[~conf]
    info["confirm_rows_left"] = int((df["key"].map(is_confirm) | df["name"].map(confirm_like_name)).sum()) if drop_confirm else None
    for c in ("close", "nav", "index_close", "value", "volume", "net_assets", "shares"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    per: dict[str, pd.DataFrame] = {}
    keys: dict[str, str] = {}
    for (code, k), g in df.groupby(["code", "key"], sort=True):          # 기초지수가 바뀐 ETF는 그날부터 다른 묶음의 새 줄(미래 이름을 쓰지 않음)
        m = f"{code}@{k}"
        per[m] = _per_code(g, cal)
        keys[m] = k
    clean = fixed["clean"] if fixed else {c: clean_index(g) for c, g in per.items()}
    info["etf"] = len(per)
    info["unclean_dropped"] = sum(1 for c in per if not clean.get(c, False))
    if not fixed:                                                          # 진단: 왜 빠졌나(지수 값 없음 / 상관 낮음), 열쇠별
        why = {}
        for c, g in per.items():
            if clean.get(c, False):
                continue
            j = g[["rn", "rr"]].dropna()
            why["지수 값 모자람" if len(j) < MIN_OBS else "상관 < 0.98"] = why.get("지수 값 모자람" if len(j) < MIN_OBS else "상관 < 0.98", 0) + 1
        info["unclean_why"] = why
        cnt = pd.Series(keys).value_counts()
        cl = pd.Series({k: sum(1 for c in per if keys[c] == k and clean.get(c, False)) for k in cnt.index})
        info["keys_ge2_members"] = int((cnt >= 2).sum())
        info["keys_ge2_clean"] = int((cl >= 2).sum())
        rates = {}                                                         # 진단: 분배락으로 잡힌 날이 (ETF·년)마다 몇 번인가(문턱별) — 낮은 문턱의 헛잡음 보기
        for name, gap in (("0.30", EX_GAP_DESIGN), ("0.10", -0.001), ("0.05", -0.0005)):
            r = []
            for c, g in per.items():                                       # (ETF, 해)마다 센다 — 관측 200일 이상인 해만(부분 해 제외)
                if not clean.get(c, False):
                    continue
                ok = g["rn"].notna() & g["rr"].notna()
                hit = ((g["rn"] - g["rr"]) < gap) & ok
                by = pd.DataFrame({"ok": ok, "hit": hit}).groupby(g.index.year).sum()
                r += [float(h) for h, o in zip(by["hit"], by["ok"]) if o >= 200]
            rates[name] = {"중앙값": round(float(np.median(r)), 1), "90%": round(float(np.percentile(r, 90)), 1)} if r else None
        info["exdiv_per_year"] = rates
    by_key: dict[str, list[str]] = {}
    for c in per:
        if clean.get(c, False):
            by_key.setdefault(keys[c], []).append(c)
    nav_drop = fixed["nav_drop"] if fixed else nav_consistency(per, by_key)
    info["xg2_dropped"] = len(nav_drop)
    panels: dict[str, Panel] = {}
    for k, codes in sorted(by_key.items()):
        codes = [c for c in codes if c not in nav_drop]
        if len(codes) < 2:
            continue
        lo = min(per[c].index[0] for c in codes)
        hi = max(per[c].index[-1] for c in codes)
        dates = cal[(cal >= lo) & (cal <= hi)]
        M = {f: np.full((len(dates), len(codes)), np.nan) for f in ("close", "nav", "tr", "net_assets", "value", "shares", "volume", "vmed")}
        elig = np.zeros((len(dates), len(codes)), dtype=bool)
        block = np.zeros_like(elig)
        exd = np.zeros_like(elig)
        for j, c in enumerate(codes):
            g = per[c].reindex(dates)
            for f in M:
                M[f][:, j] = g[f].to_numpy(dtype=float)
            have = g["close"].notna() & g["nav"].notna() & (g["close"] > 0) & (g["nav"] > 0)
            el = have & g["listed"].eq(True) & (g["vmed"] >= VALUE_MIN) & (g["volume"] > 0)
            elig[:, j] = el.to_numpy(dtype=bool)
            e = g["exdiv"].eq(True).to_numpy(dtype=bool)
            exd[:, j] = e
            b = np.zeros(len(dates), dtype=bool)
            for t in np.flatnonzero(e):
                b[t:t + BLOCK_AFTER] = True
            b |= _month_end_block(dates, g["exdiv"].eq(True))
            block[:, j] = b
        panels[k] = Panel(k, dates, codes, M["close"], M["nav"], M["tr"], elig, block, M["net_assets"], M["value"], M["shares"], exd,
                          {"etf_days": int(elig.sum())})
    info["groups"] = len(panels)
    info["_fixed"] = {"clean": clean, "nav_drop": nav_drop}
    return panels, info


def nav_consistency(per: dict[str, pd.DataFrame], by_key: dict[str, list[str]]) -> set[str]:
    """XG2: 묶음 안에서 NAV 하루 수익이 다른 형제들의 중앙값과 상관 < 0.99인 ETF(날짜 어긋남 의심)는 뺀다(수익 안 봄)."""
    drop = set()
    for _k, codes in by_key.items():
        if len(codes) < 2:
            continue
        rn = pd.DataFrame({c: per[c]["rn_nav"] for c in codes})
        rn = rn.where(rn.abs() < 0.3)
        for c in codes:
            others = rn.drop(columns=c)
            med = others.median(axis=1)
            j = pd.concat([rn[c], med], axis=1).dropna()
            if len(j) < MIN_OBS:
                continue                                                   # 겹친 날이 적으면 판단하지 않음
            if j.iloc[:, 0].std() == 0 or j.iloc[:, 1].std() == 0 or j.iloc[:, 0].corr(j.iloc[:, 1]) < NAV_CORR:
                drop.add(c)
    return drop


# ---------------------------------------------------------------- 신호

def rp_all(p: Panel) -> np.ndarray:
    """ln(종가 ÷ NAV) − 그날 자격 ETF들의 중앙값(자격 ETF가 없으면 NaN). 자격 없는 ETF도 값은 만든다(dv의 평소 몫 계산용)."""
    lr = np.log(np.where((p.close > 0) & (p.nav > 0), p.close / np.where(p.nav > 0, p.nav, np.nan), np.nan))
    el = np.where(p.elig, lr, np.nan)
    with np.errstate(all="ignore"):
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", category=RuntimeWarning)
            med = np.nanmedian(el, axis=1)
    return lr - med[:, None]


def signal(p: Panel, feat: str, win: int = DV_WIN) -> np.ndarray:
    r = rp_all(p)
    if feat == "rp":
        s = r
    elif feat == "dv":
        base = pd.DataFrame(r).shift(1).rolling(win, min_periods=win).mean().to_numpy()
        s = r - base
    else:
        raise ValueError(feat)
    return np.where(p.elig, s, np.nan)


# ---------------------------------------------------------------- 장부(묶음 하나)

@dataclass
class GroupBook:
    cell: np.ndarray        # 하루 수익(들어오기 전 NaN)
    base: np.ndarray
    hold_c: np.ndarray      # 칸이 든 열(−1 = 없음)
    hold_b: np.ndarray
    switches: int
    base_moves: int
    start: int              # 첫 체결 날(장부에 들어오는 날)
    cancels: int = 0        # 체결 날 막혀 지운 주문 수


def _largest(p: Panel, t: int, ok: np.ndarray) -> int:
    na = np.where(ok, np.nan_to_num(p.na[t], nan=-1.0), -np.inf)
    j = int(np.argmax(na))
    return j if ok[j] else -1


def book_group(p: Panel, sig: np.ndarray | None, theta: float, *, cost: float = COST, delay: int = 1, pred: np.ndarray | None = None) -> GroupBook | None:
    """d 종가 신호 → d+delay 종가 체결. 칸·기준 모두 묶음이 처음 열린 날 순자산 최대 ETF로 시작(편도 비용).
    칸: 든 ETF가 묶음에서 가장 싼 것보다 θ 넘게 비싸면(pred가 있으면 예측 상대수익이 θ 넘게 낮으면) 그쪽으로.
    든 ETF가 자격을 잃으면 칸은 가장 싼 것(없으면 순자산 최대), 기준은 순자산 최대로 옮긴다.
    분배락 막힌 ETF는 사고팔지 않는다 — 결정할 때와 체결하는 날 모두 본다. 체결 날 파는 쪽·사는 쪽이 막혔거나 값이 없으면 그 주문과
    뒤 주문을 지우고 목표를 지금 보유로 되돌린다(그날 다시 결정, Codex #325)."""
    T, M = p.elig.shape
    n_el = p.elig.sum(axis=1)
    opens = np.flatnonzero(n_el >= 2)
    if not len(opens):
        return None
    d0 = int(opens[0])
    cell = np.full(T, np.nan)
    base = np.full(T, np.nan)
    hc = np.full(T, -1, dtype=int)
    hb = np.full(T, -1, dtype=int)
    tr = np.nan_to_num(p.tr, nan=0.0)
    arr = {"c": cell, "b": base}
    holds = {"c": hc, "b": hb}
    cur = {"c": -1, "b": -1}
    tgt = {"c": -1, "b": -1}
    q: dict[str, dict[int, int]] = {"c": {}, "b": {}}
    cnt = {"sw": 0, "bm": 0, "cancel": 0}
    start = -1

    def trade(side: str, t: int, j: int) -> None:
        """t 종가에 side를 j로 바꾼다(그날 수익은 옛 보유가 번 뒤): 처음이면 편도 1번, 아니면 파는 쪽·사는 쪽 2번.
        갈아타기 수는 실제로 체결된 것만 센다(처음 들어가기 제외, Codex #325)."""
        k = 2 if cur[side] >= 0 else 1
        if cur[side] >= 0:
            cnt["sw" if side == "c" else "bm"] += 1
        a = arr[side]
        a[t] = (1 + (0.0 if np.isnan(a[t]) else a[t])) * (1 - cost * k) - 1
        cur[side] = j
        holds[side][t] = j

    def can_fill(t: int, old: int, new: int) -> bool:
        """파는 쪽·사는 쪽이 막혔거나 사는 쪽 값이 없으면 안 된다. 파는 쪽 값이 없으면(상장폐지·빈 줄) 마지막 값으로 판 것으로 본다(그날 수익 0)."""
        return not (old >= 0 and p.block[t, old]) and not p.block[t, new] and bool(np.isfinite(p.close[t, new]))

    def order(side: str, t: int, j: int) -> None:
        tgt[side] = j
        if delay == 0:                                                     # 보고 전용: 신호를 만든 종가에 바로
            trade(side, t, j)
        else:
            q[side][t + delay] = j

    for t in range(d0, T):
        for side in ("c", "b"):
            arr[side][t] = tr[t, cur[side]] if cur[side] >= 0 else 0.0
            holds[side][t] = cur[side]
        for side in ("c", "b"):
            if t in q[side]:
                new = q[side].pop(t)
                if can_fill(t, cur[side], new):
                    trade(side, t, new)
                    if start < 0 and side == "c":
                        start = t
                else:
                    q[side].clear()
                    tgt[side] = cur[side]
                    cnt["cancel"] += 1
        if t + delay >= T:
            continue
        el, bl = p.elig[t], p.block[t]
        okbuy = el & ~bl
        if n_el[t] >= 2 and tgt["c"] < 0 and tgt["b"] < 0 and cur["c"] < 0 and cur["b"] < 0:
            e0 = _largest(p, t, okbuy)                                     # 처음 들어가기(취소됐으면 다시): 칸·기준 같은 ETF
            if e0 >= 0:
                order("c", t, e0)
                order("b", t, e0)
                if delay == 0 and start < 0:
                    start = t
            continue
        if tgt["b"] >= 0 and not bl[tgt["b"]] and not el[tgt["b"]]:      # 기준: 든 것이 자격을 잃으면 순자산 최대로
            j = _largest(p, t, okbuy)
            if j >= 0 and j != tgt["b"]:
                order("b", t, j)
        h = tgt["c"]
        if h < 0 or bl[h]:                                                 # 칸(분배락 막힌 ETF는 팔지 않음)
            continue
        score = pred[t] if pred is not None else sig[t]
        cand = okbuy & ~np.isnan(score)
        cand[h] = False
        j = -1
        if not el[h]:
            if cand.any():
                j = int(np.argmax(np.where(cand, score, -np.inf))) if pred is not None else int(np.argmin(np.where(cand, score, np.inf)))
            else:
                j = _largest(p, t, okbuy)
        elif n_el[t] >= 2 and cand.any() and not np.isnan(score[h]):
            if pred is not None:
                jj = int(np.argmax(np.where(cand, score, -np.inf)))
                gap = score[jj] - score[h]
            else:
                jj = int(np.argmin(np.where(cand, score, np.inf)))
                gap = score[h] - score[jj]
            if gap > theta:
                j = jj
        if j >= 0 and j != h:
            order("c", t, j)
    if start < 0:
        return None
    cell[:start] = np.nan
    base[:start] = np.nan
    alive = np.isfinite(p.tr).any(axis=1) | np.isfinite(p.close).any(axis=1)
    last = int(np.flatnonzero(alive)[-1]) if alive.any() else T - 1
    cell[last + 1:] = np.nan
    base[last + 1:] = np.nan
    bk = GroupBook(cell, base, hc, hb, cnt["sw"], cnt["bm"], start)
    bk.cancels = cnt["cancel"]
    return bk


# ---------------------------------------------------------------- 모은 장부

def pooled(panels: dict[str, Panel], books: dict[str, GroupBook], cal: pd.DatetimeIndex, drop: set[str] | None = None) -> tuple[pd.Series, pd.Series, pd.Series]:
    """그날 들어와 있는 묶음들의 하루 수익을 같은 비중으로 평균 → 칸·기준 평가액(첫 체결 날 = 1)과 그날 묶음 수."""
    cc, bb = {}, {}
    for k, bk in books.items():
        if bk is None or (drop and k in drop):
            continue
        p = panels[k]
        cc[k] = pd.Series(bk.cell, index=p.dates).reindex(cal)
        bb[k] = pd.Series(bk.base, index=p.dates).reindex(cal)
    C = pd.DataFrame(cc, index=cal, dtype=float)
    B = pd.DataFrame(bb, index=cal, dtype=float)
    if C.empty or not C.notna().any().any():
        e = pd.Series(dtype=float)
        return e, e, e
    n = C.notna().sum(axis=1)
    rc, rb = C.mean(axis=1), B.mean(axis=1)
    first = n[n > 0].index[0]
    rc, rb, n = rc.loc[first:].fillna(0.0), rb.loc[first:].fillna(0.0), n.loc[first:]
    return (1 + rc).cumprod(), (1 + rb).cumprod(), n


def run_cell(panels: dict[str, Panel], cal: pd.DatetimeIndex, cell: dict, *, cost: float = COST, delay: int = 1, preds: dict | None = None,
             sigs: dict | None = None) -> dict:
    books = {}
    for k, p in panels.items():
        if cell["rule"] == "ml":
            books[k] = book_group(p, None, cell["theta"], cost=cost, delay=delay, pred=(preds or {}).get(k))
        else:
            s = sigs[k] if sigs is not None else signal(p, cell["feat"], cell.get("win", DV_WIN))
            books[k] = book_group(p, s, cell["theta"], cost=cost, delay=delay)
    nc, nb, n = pooled(panels, books, cal)
    return {"books": books, "nav": nc, "ref": nb, "n_groups": n}


def start_cost(nav: pd.Series, mult: float = 1.0) -> pd.Series:
    return pd.Series(COST * mult, index=nav.index)


def chain_split(nav: pd.Series, ref: pd.Series, mult: float = 1.0) -> tuple[float, float, pd.Timestamp]:
    """칸마다 자기 첫날~끝날 가운데로 나눈 앞·뒤 절반의 사슬 차이(설계 관문 5)."""
    mid = nav.index[0] + (nav.index[-1] - nav.index[0]) / 2
    a, b = nav.loc[:mid], nav.loc[mid:]
    ra, rb = ref.loc[:mid], ref.loc[mid:]
    return (R13.chain_vs(a, ra, start_cost(a, mult)), R13.chain_vs(b, rb, start_cost(b, mult)), mid)


def turnover(res: dict) -> dict:
    """묶음·년마다 칸 갈아타기 수(기준의 자격 잃어 옮기기 포함 따로)."""
    yrs, sw, bm = 0.0, 0, 0
    for bk in res["books"].values():
        if bk is None:
            continue
        live = np.isfinite(bk.cell).sum()
        yrs += live / 252.0
        sw += bk.switches
        bm += bk.base_moves
    return {"switches_per_group_year": sw / yrs if yrs else float("nan"), "base_moves_per_group_year": bm / yrs if yrs else float("nan"),
            "group_years": yrs}


def cell_sigs(panels: dict[str, Panel], cell: dict) -> dict | None:
    return None if cell["rule"] == "ml" else {k: signal(p, cell["feat"], cell.get("win", DV_WIN)) for k, p in panels.items()}


def score_cell(panels: dict[str, Panel], cal: pd.DatetimeIndex, cell: dict, *, preds: dict | None = None, largest: str | None = None) -> dict:
    sg = cell_sigs(panels, cell)
    res = run_cell(panels, cal, cell, preds=preds, sigs=sg)
    nav, ref = res["nav"], res["ref"]
    sc = start_cost(nav)
    wr, wb = R13.windows_pair(nav, ref, sc)
    blk = W.best_block(wr, wb)
    h1, h2, mid = chain_split(nav, ref)
    ex = R13.monthly_ex(nav, ref)
    tov = turnover(res)
    out = {"win": W.win_rate(wr, wb), "chain_diff": W.chain_mean(wr) - W.chain_mean(wb),
           "chain_diff_no_block": W.chain_mean(W.without_block(wr, blk)) - W.chain_mean(W.without_block(wb, blk)),
           "half1": h1, "half2": h2, "split": str(mid.date()),
           "n_windows": int(len(wr)), "start": str(nav.index[0].date()), "end": str(nav.index[-1].date()),
           "ex_sharpe_ann": float(ex.mean() / ex.std() * math.sqrt(12)) if len(ex) > 2 and ex.std() > 0 else float("nan"),
           "te": float(ex.std() * math.sqrt(12)) if len(ex) > 2 else float("nan"),
           "cagr": W.continuous_cagr(nav, nav.index[0]), "cagr_ref": W.continuous_cagr(ref, ref.index[0]),
           "mdd": float((nav / nav.cummax() - 1).min()), "groups_avg": float(res["n_groups"].mean()), **tov, "_ex_monthly": ex, "_res": res}
    r2 = run_cell(panels, cal, cell, cost=2 * COST, preds=preds, sigs=sg)
    out["cost_x2"] = R13.chain_vs(r2["nav"], r2["ref"], start_cost(r2["nav"], 2.0))
    r3 = run_cell(panels, cal, cell, delay=2, preds=preds, sigs=sg)          # 예측·신호는 d까지 — 늦춤은 체결만
    out["delay2"] = R13.chain_vs(r3["nav"], r3["ref"], start_cost(r3["nav"]))
    if largest:
        nc, nb, _ = pooled(panels, res["books"], cal, drop={largest})
        out["no_largest"] = R13.chain_vs(nc, nb, start_cost(nc)) if len(nc) else float("nan")
    r0 = run_cell(panels, cal, cell, delay=0, preds=preds, sigs=sg)          # 보고만: d 종가 체결(하루에 사라지는 몫)
    out["same_close_report"] = R13.chain_vs(r0["nav"], r0["ref"], start_cost(r0["nav"]))
    return out


def largest_group(panels: dict[str, Panel]) -> str | None:
    """관문 8 '가장 큰 묶음' = 발견 구간 자격 ETF·일 수가 가장 많은 묶음(돌리기 전에 정함)."""
    if not panels:
        return None
    return max(panels, key=lambda k: (panels[k].info.get("etf_days", 0), k))


# ---------------------------------------------------------------- 수익 보기 전 점검(시도 0)

def holds_differ_share(res: dict, cal: pd.DatetimeIndex) -> float:
    """S1: 1년 구간 가운데 칸이 기준과 다른 ETF를 하루라도 든 구간의 비율(결정표만)."""
    diff = pd.Series(False, index=cal)
    for k, bk in res["books"].items():
        if bk is None:
            continue
        d = (bk.hold_c != bk.hold_b) & (bk.hold_c >= 0) & (bk.hold_b >= 0)
        dates = res["_dates"][k] if "_dates" in res else None
        s = pd.Series(d, index=dates) if dates is not None else None
        if s is not None:
            diff = diff | s.reindex(cal, fill_value=False)
    nav = res["nav"]
    if not len(nav):
        return float("nan")
    diff = diff.reindex(nav.index, fill_value=False)
    starts = W.month_starts(nav.index)
    ok = []
    for s in starts:
        e = s + pd.DateOffset(months=12)
        if e > nav.index[-1]:
            break
        ok.append(bool(diff.loc[s:e].any()))
    return float(np.mean(ok)) if ok else float("nan")


def s0(te: float, years: float, switches_per_year: float, n_eff: int, cap_mult: float = 1.0) -> dict:
    bar = max(0.25, MT.expected_max_sr(n_eff, years))
    tc = switches_per_year * 2 * COST
    mu = bar * te + tc
    cap = cap_mult * te
    return {"te": te, "years": years, "bar": bar, "turnover_cost": tc, "mu_star": mu, "cap": cap, "pass": bool(mu <= cap)}


def prechecks(panels: dict[str, Panel], cal: pd.DatetimeIndex, cs: list[dict], n_eff: int) -> dict:
    """S0(TE·회전만 — 평균 수익은 보지 않음)·S1(결정표)·S2는 따로(확인 묶음 자격 수)."""
    out = {}
    for c in cs:
        if c["rule"] == "ml":
            out[c["name"]] = {"measure": False, "conditional": True, "why": "조건부 — 앞 단계가 관문을 넘을 때만"}
            continue
        res = run_cell(panels, cal, c, sigs=cell_sigs(panels, c))
        res["_dates"] = {k: p.dates for k, p in panels.items()}
        ex = R13.monthly_ex(res["nav"], res["ref"])
        te = float(ex.std() * math.sqrt(12)) if len(ex) > 2 else float("nan")
        yrs = W.years_between(res["nav"].index[0], res["nav"].index[-1]) if len(res["nav"]) else 0.0
        tov = turnover(res)
        a = s0(te, yrs, tov["switches_per_group_year"], n_eff)
        s1 = holds_differ_share(res, cal)
        why = []
        if not a["pass"]:
            why.append(f"S0 μ* {a['mu_star']:.2%} > c {a['cap']:.2%}")
        if not (s1 >= 0.75):
            why.append(f"S1 {s1:.0%} < 75%")
        out[c["name"]] = {"measure": not why, "s0": a, "s1": s1, "why": "; ".join(why) or "잰다", **tov}
    return out


# ---------------------------------------------------------------- 자료 관문(수익 안 봄)

def xg0(etf: pd.DataFrame, man: dict | None, idx_dates: pd.DatetimeIndex | None = None) -> dict:
    """자료 있음 + 빈 날 ≤ 1%: 한국 거래일(지수 서비스 `kr/idx`가 줄을 준 날) 가운데 ETF 거래일이 없는 날의 비율. 지수가 없으면 받은 평일 기준."""
    df = etf.assign(date=pd.to_datetime(etf["date"]))
    df = df[(df["date"] >= DISC_FIRST) & (df["date"] <= DISC_END)]
    if df.empty:
        return {"pass": False, "why": "자료 없음"}
    cal = set(trading_days(df))
    wk = pd.bdate_range(DISC_FIRST, DISC_END)
    asked = sum(1 for d in wk if str(d.date()) in (man or {})) / len(wk) if man else float("nan")
    if idx_dates is not None and len(idx_dates):
        ref = [d for d in pd.DatetimeIndex(idx_dates) if DISC_FIRST <= d <= DISC_END]
        miss = sum(1 for d in ref if d not in cal) / max(len(ref), 1)
        basis = "지수 거래일"
    else:
        ref = [d for d in wk if (man or {}).get(str(d.date()), 1) != 0]
        miss = sum(1 for d in ref if d not in cal) / max(len(ref), 1)
        basis = "받은 평일"
    return {"pass": bool(miss <= MISSING_MAX), "basis": basis, "trading_days": len(cal), "missing_share": miss, "asked_share": asked, "rows": int(len(df))}


def xg1(panels: dict[str, Panel], info: dict) -> dict:
    yrs = {k: round(float((p.elig.sum(axis=1) >= 2).sum()) / 252.0, 1) for k, p in panels.items()}
    open_years = sorted(yrs.values(), reverse=True)
    top = sorted(panels, key=lambda k: -yrs[k])[:15]
    return {"pass": bool(len(panels) >= 2), "groups": len(panels), "etf": info.get("etf"), "unclean_dropped": info.get("unclean_dropped"),
            "unclean_why": info.get("unclean_why"), "keys_ge2_members": info.get("keys_ge2_members"), "keys_ge2_clean": info.get("keys_ge2_clean"),
            "exdiv_per_year": info.get("exdiv_per_year"),
            "no_index_name": info.get("no_index_name"), "open_years_top10": open_years[:10],
            "groups_open_ge5y": int(sum(1 for v in open_years if v >= 5)),
            "top_groups": [{"묶음": k, "ETF": len(panels[k].codes), "열린 년": yrs[k]} for k in top]}            # 기초지수 이름(공개)만, ETF 코드 없음


def xg3(etf: pd.DataFrame) -> dict:
    """분배금 재구성 검산: 코스피200 PR(069500, 분배)을 재구성한 총수익 vs 코스피200 TR 추종 ETF(분배 없음) — 연 차이 ≤ 0.65%p.
    진단(보고만, 수익 규칙과 무관): 분배락 문턱별·TR 지수 기준별 차이, 종가 대신 NAV로 본 차이(괴리 잡음 뺌)."""
    df = etf.assign(date=pd.to_datetime(etf["date"]))
    df = df[(df["date"] >= DISC_FIRST) & (df["date"] <= DISC_END)]
    cal = trading_days(df)
    df = df[df["date"].isin(cal)]
    for c in ("close", "nav", "index_close", "net_assets"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    pr = df[df["code"] == KODEX200]
    from quant.kr.krx_index import tr200
    is_tr = pd.Series([tr200(n, i) for n, i in zip(df["name"], df["index_name"])], index=df.index)
    trs = df[is_tr & ~df["name"].map(excluded_name)]
    if pr.empty or trs.empty:
        return {"pass": False, "why": "코스피200 PR·TR ETF가 같이 없음"}
    big = trs.groupby("code")["net_assets"].median().sort_values(ascending=False).index[0]
    b = _per_code(trs[trs["code"] == big], cal)
    tr_idx = trs[trs["code"] == big].drop_duplicates("date").set_index("date")["index_close"]

    def ann(x: pd.Series, y: pd.Series) -> tuple[float, int]:
        j = pd.concat([x, y], axis=1).dropna()
        if len(j) < 250:
            return float("nan"), len(j)
        yrs = len(j) / 252.0
        return float((1 + j.iloc[:, 0]).prod() ** (1 / yrs) - (1 + j.iloc[:, 1]).prod() ** (1 / yrs)), len(j)

    a = _per_code(pr, cal)
    diff, n = ann(a["tr"], b["tr"])
    if not np.isfinite(diff):
        return {"pass": False, "why": f"겹친 날 {n}"}
    out = {"pass": bool(abs(diff) <= XG3_TOL), "ann_diff": diff, "years": round(n / 252.0, 1), "exdiv_found": int(a["exdiv"].sum())}
    raw = a["close"] / a["close"].ffill().shift(1) - 1
    out["ann_diff_without_dist"] = ann(raw, b["tr"])[0]
    diag = {}
    for name, gap, ref in (("설계 문턱0.30", EX_GAP_DESIGN, None), ("문턱0.10", -0.001, None), ("문턱0.05", -0.0005, None), ("TR지수·0.30", EX_GAP_DESIGN, tr_idx),
                           ("TR지수·0.10", -0.001, tr_idx),
                           ("TR지수·0.05", -0.0005, tr_idx)):
        x = _per_code(pr, cal, gap=gap, ref=ref)
        navtr = x["nav"] / x["nav"].ffill().shift(1) - 1 + (x["tr"] - (x["close"] / x["close"].ffill().shift(1) - 1)) * x["close"].ffill().shift(1) / x["nav"].ffill().shift(1)
        bnav = b["nav"] / b["nav"].ffill().shift(1) - 1
        diag[name] = {"ann_diff": ann(x["tr"], b["tr"])[0], "nav_ann_diff": ann(navtr, bnav)[0], "exdiv": int(x["exdiv"].sum())}
    out["진단"] = diag
    return out


def xg4(info: dict) -> dict:
    return {"pass": bool(info.get("confirm_rows_left") == 0), "dropped": info.get("confirm_rows_dropped"), "left": info.get("confirm_rows_left")}


def xg6_s2(etf: pd.DataFrame) -> dict:
    """S2: 확인 묶음(S&P500 환노출 현물)의 자격 ETF 수가 2021~2026-11에 늘 2개 이상인가 — 자격 재료(상장·거래대금·거래량)만, 가격 수익은 보지 않는다."""
    df = etf.assign(date=pd.to_datetime(etf["date"]))
    df = df[(df["date"] >= pd.Timestamp("2020-01-01")) & (df["date"] <= pd.Timestamp("2026-11-30"))]
    if df.empty:
        return {"pass": False, "why": "자료 없음"}
    cal = trading_days(df)
    df = df[df["date"].isin(cal) & ~df["name"].map(excluded_name)]
    key = [group_key(n, i) for n, i in zip(df["name"], df["index_name"])]
    sel = pd.Series([is_confirm(k) for k in key], index=df.index) | df["name"].map(confirm_like_name)
    s = df[sel][["date", "code", "value", "volume"]].copy()
    if s.empty:
        return {"pass": False, "why": "확인 묶음 줄 없음"}
    for c in ("value", "volume"):
        s[c] = pd.to_numeric(s[c], errors="coerce")
    cnt = pd.Series(0, index=cal)
    for _c, g in s.groupby("code"):
        g = g.set_index("date").sort_index().reindex(cal[(cal >= g["date"].min()) & (cal <= g["date"].max())])
        ok = (np.arange(len(g)) >= LIST_DAYS) & (g["value"].shift(1).rolling(VALUE_WIN, min_periods=VALUE_WIN).median() >= VALUE_MIN) & (g["volume"] > 0)
        cnt = cnt.add(ok.astype(int).reindex(cal, fill_value=0), fill_value=0)
    cnt = cnt.loc[pd.Timestamp("2021-01-01"):]
    two = cnt >= 2
    first = two[two].index[0] if two.any() else None
    after = cnt.loc[first:] if first is not None else cnt.iloc[:0]
    gaps = _longest_false_run(after >= 2)
    return {"pass": bool(first is not None and gaps <= 252), "first_two": str(first.date()) if first is not None else None,
            "longest_gap_days": int(gaps), "max_count": int(cnt.max()) if len(cnt) else 0}


def _longest_false_run(s: pd.Series) -> int:
    run = best = 0
    for v in s.to_numpy(dtype=bool):
        run = 0 if v else run + 1
        best = max(best, run)
    return best


def _perturb(etf: pd.DataFrame, after: pd.Timestamp, rng) -> pd.DataFrame:
    """after 뒤 줄의 숫자 열을 열마다 다른 수(음수 포함)로 바꾼다."""
    df = etf.copy()
    m = pd.to_datetime(df["date"]) > after
    for c in ("close", "nav", "index_close", "value", "volume", "net_assets", "shares"):
        df[c] = pd.to_numeric(df[c], errors="coerce").astype(float)
        df.loc[m, c] = rng.normal(0, 1000, int(m.sum())) * rng.choice([-1, 1], int(m.sum()))
    return df


def _shift_day(etf: pd.DataFrame) -> pd.DataFrame:
    """하루 당긴 판(힘 보기): 각 ETF의 다음 거래일 값을 그날 값으로."""
    df = etf.copy().sort_values(["code", "date"])
    for c in ("close", "nav", "index_close", "value", "volume", "net_assets"):
        df[c] = df.groupby("code")[c].shift(-1)
    return df


def _holds_until(panels: dict[str, Panel], cal: pd.DatetimeIndex, cell: dict, until: pd.Timestamp) -> dict:
    """묶음마다 until까지 날짜별 칸·기준 보유(ETF 이름, 없으면 ''). 아직 안 들어간 묶음도 빈 보유로 넣는다 — 열 번호가 아니라 이름으로 비교."""
    res = run_cell(panels, cal, cell, sigs=cell_sigs(panels, cell))
    out = {}
    for k, p in panels.items():
        m = p.dates <= until
        if not m.any():
            continue
        bk = res["books"].get(k)
        if bk is None:
            hc = hb = [""] * int(m.sum())
        else:
            hc = [p.codes[j] if j >= 0 else "" for j in bk.hold_c[m]]
            hb = [p.codes[j] if j >= 0 else "" for j in bk.hold_b[m]]
        out[k] = (list(p.dates[m]), hc, hb)
    return out


def _sparse(h: dict) -> dict:
    """(묶음, 날) → (칸, 기준) 보유 — 들고 있는 날만. 아직 안 들어간 묶음·날은 비교에서 같게 본다."""
    return {(k, d): (c, b) for k, (dates, hc, hb) in h.items() for d, c, b in zip(dates, hc, hb) if c or b}


def leak_test(etf: pd.DataFrame, fixed: dict, cs: list[dict], *, n_dates: int = 3, seed: int = 323, keys: list[str] | None = None) -> dict:
    """XG5: T 뒤 값을 흔들어도 T까지의 칸·기준 보유가 100% 같고, 하루 당긴 판은 바뀐다(힘). 자료 품질 결정(fixed)은 고정한다."""
    rng = np.random.default_rng(seed)
    base_p, _ = prepare(etf, fixed=fixed)
    if keys:
        base_p = {k: v for k, v in base_p.items() if k in keys}
    if not base_p:
        return {"pass": False, "why": "묶음 없음"}
    cal = pd.DatetimeIndex(sorted(set().union(*[set(p.dates) for p in base_p.values()])))
    span = cal[(cal > cal[0] + pd.Timedelta(days=400)) & (cal < cal[-1] - pd.Timedelta(days=30))]
    if not len(span):
        return {"pass": False, "why": "기간 짧음"}
    Ts = sorted(rng.choice(span, size=min(n_dates, len(span)), replace=False))
    rules = [c for c in cs if c["rule"] == "rule"]
    same, tot = 0, 0
    for T in Ts:
        T = pd.Timestamp(T)
        pp, _ = prepare(_perturb(etf, T, rng), fixed=fixed)
        pp = {k: v for k, v in pp.items() if k in base_p}
        for c in rules:
            a = _sparse(_holds_until(base_p, cal, c, T))
            b = _sparse(_holds_until(pp, cal, c, T))
            tot += 1
            same += int(a == b)
    sh, _ = prepare(_shift_day(etf), fixed=fixed)
    sh = {k: v for k, v in sh.items() if k in base_p}
    changed = 0
    for c in rules:
        a = _sparse(_holds_until(base_p, cal, c, cal[-1]))
        b = _sparse(_holds_until(sh, cal, c, cal[-1]))
        changed += int(a != b)
    return {"pass": bool(same == tot), "same_share": same / tot if tot else float("nan"), "dates": [str(pd.Timestamp(t).date()) for t in Ts],
            "shift_changed": changed / len(rules) if rules else float("nan")}


def data_gates(etf: pd.DataFrame, man: dict | None, cs: list[dict], *, idx_dates: pd.DatetimeIndex | None = None,
               leak_keys: int = 6) -> tuple[dict, dict[str, Panel], dict]:
    g: dict = {"XG0 자료": xg0(etf, man, idx_dates)}
    panels, info = prepare(etf)
    g["XG1 묶음"] = xg1(panels, info)
    g["XG2 NAV 맞춤"] = {"pass": True, "dropped": info.get("xg2_dropped")}
    g["XG3 분배 재구성"] = xg3(etf)
    g["XG4 확인 묶음 차단"] = xg4(info)
    big = sorted(panels, key=lambda k: -panels[k].info.get("etf_days", 0))[:leak_keys]
    g["XG5 흔들기"] = leak_test(etf, info["_fixed"], cs, keys=big) if panels else {"pass": False, "why": "묶음 없음"}
    g["XG6 확인 묶음 자격(S2)"] = xg6_s2(etf)
    g["pass"] = all(v.get("pass") for k, v in g.items() if isinstance(v, dict))
    return g, panels, info


# ---------------------------------------------------------------- 실효 독립 시도 수

def recount_neff(conn) -> dict | None:
    """설계 #323 규칙대로 DB 실험 기록을 (라운드·계획, 가족) 묶음으로 다시 센다 — 잠금 줄·보고 전용·시도 0 진단은 뺀다. 없으면 None."""
    if conn is None or not hasattr(conn, "cursor"):
        return None
    from quant.kr.oneshot import LOCK
    with conn.cursor() as cur:
        cur.execute("select strategy, params from experiments")
        rows = cur.fetchall()
    return {"clusters": len(clusters_of(rows, LOCK)), "rows": len(rows)}


def clusters_of(rows: list, lock: str = "_LOCK") -> set:
    out = set()
    for s, p in rows:
        s = str(s or "")
        if s.endswith(lock):
            continue
        p = p if isinstance(p, dict) else (json.loads(p) if p else {})
        grp = p.get("group")
        if grp in ("보고",) or "DIAG" in s.upper():
            continue
        fam = (p.get("cell") or {}).get("family") or grp
        rest = re.sub(r"^(R|K)\d+_", "", s)
        if not fam:
            m = re.match(r"[A-Za-z]+", rest)
            fam = m.group(0) if m else rest
        rnd = p.get("round") or p.get("plan") or s.split("_")[0]
        trk = p.get("track") or ""
        out.add((str(trk), str(rnd), str(fam)))
    return out


def n_eff_used(conn) -> dict:
    rc = recount_neff(conn)
    table = N_EFF_TABLE
    base = max(table, rc["clusters"]) if rc else table
    return {"table": table, "recount": rc, "base": base, "n_eff": base + N_EFF_ADD}


# ---------------------------------------------------------------- 관문 판정

def gate_cells(rows: dict, cs: list[dict], n_eff: int) -> dict:
    by = {c["name"]: c for c in cs}
    good = [n for n in rows if "error" not in rows[n]]
    ex = {n: rows[n]["_ex_monthly"] for n in good}
    fam = {n: by[n]["family"] for n in good}
    dsr = MT.dsr_cells(ex, fam, n_eff) if ex else {}
    rw = MT.romano_wolf(pd.DataFrame(ex), reps=2000, block=12.0, seed=SEED, alpha=FWER).to_dict("index") if ex else {}
    out = {}
    for n, r in rows.items():
        if "error" in r:
            out[n] = {"pass": False, "why": r["error"]}
            continue
        g = {"g1_win": r["win"] >= WIN_BAR, "g2_chain": r["chain_diff"] > 0, "g3_dsr": (dsr.get(n) or 0) >= DSR_BAR,
             "g4_rw": bool(rw.get(n, {}).get("reject", False)), "g5_halves": r["half1"] > 0 and r["half2"] > 0, "g6_cost2": r["cost_x2"] > 0,
             "g7_delay2": r["delay2"] > 0, "g8_no_largest": (r.get("no_largest") or -1) > 0}
        out[n] = {**{k: bool(v) for k, v in g.items()}, "dsr": dsr.get(n), "rw_p": rw.get(n, {}).get("p_adj"), "pass": bool(all(g.values()))}
    return {"cells": out, "n_eff": n_eff, "bars": {f"{y}년": round(MT.expected_max_sr(n_eff, y), 2) for y in (5, 14, 20)}}


def promote_list(gate: dict, rows: dict, cs: list[dict]) -> list[str]:
    """규칙 칸 최대 1(DSR 높은 것, 같으면 θ 큰 것) + ML 1(올린 규칙 칸보다 사슬이 클 때)."""
    by = {c["name"]: c for c in cs}
    ok = [n for n, g in gate["cells"].items() if g.get("pass")]
    rules = sorted([n for n in ok if by[n]["rule"] == "rule"], key=lambda n: (-(gate["cells"][n].get("dsr") or 0), -by[n]["theta"]))
    out = rules[:1]
    mls = sorted([n for n in ok if by[n]["rule"] == "ml"], key=lambda n: -rows[n]["chain_diff"])
    if mls and (not out or rows[mls[0]]["chain_diff"] > rows[out[0]]["chain_diff"]):
        out.append(mls[0])
    return out


# ---------------------------------------------------------------- 조건부 ML(X5→X6→X7)

ML_FEATS = ["rp", "dv", "drp1", "drp5", "dsh1", "dsh5", "value_rank", "na_rank", "to_dist"]


def ml_panel(panels: dict[str, Panel]) -> pd.DataFrame:
    """묶음 × 날짜 × ETF 표: 특성(그날까지) + 라벨(d+1 종가 → d+6 종가 그 ETF 총수익 − 묶음 중앙값). 자격 있는 줄만."""
    parts = []
    for k, p in panels.items():
        rp = rp_all(p)
        RP = pd.DataFrame(rp, index=p.dates, columns=p.codes)
        DV = RP - RP.shift(1).rolling(DV_WIN, min_periods=DV_WIN).mean()
        SH = pd.DataFrame(p.shares, index=p.dates, columns=p.codes)
        VA = pd.DataFrame(p.value, index=p.dates, columns=p.codes).shift(1).rolling(VALUE_WIN, min_periods=5).median()
        NA = pd.DataFrame(p.na, index=p.dates, columns=p.codes)
        LR = np.log1p(pd.DataFrame(np.nan_to_num(p.tr, nan=0.0), index=p.dates, columns=p.codes)).cumsum()
        fwd = np.expm1(LR.shift(-6) - LR.shift(-1))                       # d+1 종가 → d+6 종가
        lab = fwd.sub(fwd.median(axis=1), axis=0)
        E = pd.DataFrame(p.elig, index=p.dates, columns=p.codes)
        feats = {"rp": RP, "dv": DV, "drp1": RP.diff(1), "drp5": RP.diff(5), "dsh1": SH.pct_change(1, fill_method=None),
                 "dsh5": SH.pct_change(5, fill_method=None), "value_rank": VA.rank(axis=1, pct=True), "na_rank": NA.rank(axis=1, pct=True),
                 "to_dist": _days_to_dist(p), "y": lab}
        st = pd.DataFrame({f: v.where(E).stack(future_stack=True) for f, v in feats.items()})
        st.index.names = ["date", "code"]
        st = st.reset_index()
        le = pd.Series(p.dates, index=p.dates).shift(-6)
        st["label_end"] = st["date"].map(le)
        st["group"] = k
        parts.append(st.dropna(subset=["rp"]))
    return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()


def _days_to_dist(p: Panel) -> pd.DataFrame:
    """분배 달까지 남은 거래일(지난해까지 분배락이 있었던 달의 마지막 거래일까지) — 미래 정보 없음. 모르면 252."""
    out = np.full(p.elig.shape, 252.0)
    per = pd.Series(np.arange(len(p.dates)), index=p.dates)
    month_last = per.groupby(p.dates.to_period("M")).max()
    for j in range(len(p.codes)):
        exd = p.dates[p.exdiv[:, j]]
        for t, d in enumerate(p.dates):
            months = sorted({m for m in exd[exd < pd.Timestamp(d.year, 1, 1)].month})
            if not months:
                continue
            best = 252.0
            for add in range(0, 13):
                pm = (d.to_period("M") + add)
                if pm.month in months and pm in month_last.index:
                    best = float(month_last[pm] - t)
                    if best >= 0:
                        break
            out[t, j] = best
    return pd.DataFrame(out, index=p.dates, columns=p.codes)


def _model(name: str, seed: int):
    from sklearn.ensemble import HistGradientBoostingRegressor
    from sklearn.linear_model import Ridge
    from sklearn.neural_network import MLPRegressor
    if name == "ridge":
        return Ridge(alpha=10.0)
    if name == "hgb":
        return HistGradientBoostingRegressor(max_depth=3, learning_rate=0.05, max_iter=200, l2_regularization=1.0, random_state=seed)
    if name == "mlp":
        return MLPRegressor(hidden_layer_sizes=(32, 16), activation="relu", alpha=1e-3, max_iter=50, early_stopping=False, random_state=seed)
    raise ValueError(name)


def ml_predict(panels: dict[str, Panel], model: str, seeds: int = 5) -> dict[str, np.ndarray]:
    """Y년 모델: 라벨 끝이 (Y−1)년 12월 15일 이전인 표본으로 해마다 1월 첫 거래일에 다시 학습(확장 창, 2010-01부터). 결측·표준화는 학습 창 안에서."""
    tab = ml_panel(panels)
    if tab.empty:
        return {}
    tab["year"] = pd.to_datetime(tab["date"]).dt.year
    pred = pd.Series(np.nan, index=tab.index)
    for Y in sorted(tab["year"].unique()):
        cut = pd.Timestamp(Y - 1, 12, 15)
        tr = tab[(pd.to_datetime(tab["label_end"]) < cut) & tab["y"].notna()]
        te = tab[tab["year"] == Y]
        if len(tr) < 1000 or te.empty:
            continue
        mu, sd = tr[ML_FEATS].mean(), tr[ML_FEATS].std().replace(0, 1.0)
        Xtr = ((tr[ML_FEATS] - mu) / sd).fillna(0.0).to_numpy()
        Xte = ((te[ML_FEATS] - mu) / sd).fillna(0.0).to_numpy()
        ys = []
        for s in range(seeds if model != "ridge" else 1):
            m = _model(model, SEED + s)
            m.fit(Xtr, tr["y"].to_numpy())
            ys.append(m.predict(Xte))
        pred.loc[te.index] = np.mean(ys, axis=0)
    tab["pred"] = pred
    out = {}
    for k, p in panels.items():
        sub = tab[tab["group"] == k]
        P = sub.pivot_table(index="date", columns="code", values="pred", aggfunc="last").reindex(index=p.dates, columns=p.codes)
        out[k] = P.to_numpy(dtype=float)
    return out


# ---------------------------------------------------------------- 표·실행

def plain(v):
    return R11.plain(v)


def table(meta: dict, gates: dict, pre: dict | None = None, rows: dict | None = None, gate: dict | None = None) -> str:
    L = [f"# 15차(설계 #{PLAN_ISSUE}) 같은 지수 ETF 상대 괴리 · 코드 {meta.get('code_version')} · 칸 해시 {meta.get('cells_hash')}", "",
         f"N_eff {meta.get('n_eff')}(설계 표 {N_EFF_TABLE}, DB 다시 셈 {((meta.get('n_eff_info') or {}).get('recount') or {}).get('clusters')}, 큰 값 + 15차 1) · 누적 N {meta.get('n_trials')}", "",
         "## 자료 관문(수익 안 봄)", ""]
    for k, v in gates.items():
        if isinstance(v, dict):
            vv = {a: b for a, b in v.items() if a != "pass"}
            L.append(f"- {k}: {'○' if v.get('pass') else '×'} {json.dumps(plain(vv), ensure_ascii=False)[:2500]}")
    if pre:
        L += ["", "## 수익 보기 전 점검(S0 TE·회전, S1 결정표)", "", "| 칸 | 잼 | TE | 연 갈아타기/묶음 | μ* | c | S1 | 이유 |", "|---|---|---|---|---|---|---|---|"]
        for n, p in pre.items():
            a = p.get("s0") or {}
            L.append(f"| {n} | {'○' if p['measure'] else '×'} | {R11.pct(a.get('te'))} | {p.get('switches_per_group_year', float('nan')):.1f} | "
                     f"{R11.pct(a.get('mu_star'))} | {R11.pct(a.get('cap'))} | {R11.pct(p.get('s1'), 0)} | {p['why']} |")
    if rows:
        L += ["", "## 발견(2010-01~2023-12, 모은 장부 '칸 − 기준')", "",
              "| 칸 | 이긴 비율 | 사슬 차이 | 블록 뺀 | 앞 절반 | 뒤 절반 | 비용 2배 | d+2 체결 | 큰 묶음 뺀 | 초과 샤프 | TE | 연 갈아타기 | DSR(N_eff) | RW p | 통과 |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
        for n, r in rows.items():
            if "error" in r:
                L.append(f"| {n} | 오류: {r['error']} |")
                continue
            g = (gate or {}).get("cells", {}).get(n, {})
            L.append(f"| {n} | {R11.pct(r['win'], 0)} | {R11.pp(r['chain_diff'])} | {R11.pp(r['chain_diff_no_block'])} | {R11.pp(r['half1'])} | "
                     f"{R11.pp(r['half2'])} | {R11.pp(r['cost_x2'])} | {R11.pp(r['delay2'])} | {R11.pp(r.get('no_largest'))} | "
                     f"{r['ex_sharpe_ann']:.2f} | {R11.pct(r['te'])} | {r['switches_per_group_year']:.1f} | {g.get('dsr') if g.get('dsr') is None else round(g['dsr'], 2)} | "
                     f"{g.get('rw_p') if g.get('rw_p') is None else round(g['rw_p'], 2)} | {'○' if g.get('pass') else '×'} |")
        if gate:
            L += ["", f"올림: {gate.get('promote') or '없음'} · 문턱(우연 최고, N_eff {gate['n_eff']}): {gate['bars']}"]
    return "\n".join(L) + "\n"


def _lock_count(conn) -> int:
    if conn is None or not hasattr(conn, "cursor"):
        return 0
    from quant.kr.oneshot import LOCK
    with conn.cursor() as cur:
        cur.execute("select count(*) from experiments where strategy = %s", (KEY + LOCK,))
        return int(cur.fetchone()[0])


def load_raw(store) -> tuple[pd.DataFrame, dict, pd.DatetimeIndex]:
    from quant.kr import krx_index as KI
    idx = KI.load(store, "idx")
    days = pd.DatetimeIndex(sorted(pd.to_datetime(idx["date"]).unique())) if len(idx) else pd.DatetimeIndex([])
    return KI.load(store, "etf_all"), (store.get_json("kr/etf_all/manifest.json", {}) or {}), days


def measure(panels: dict[str, Panel], cal: pd.DatetimeIndex, c: dict, largest: str | None, preds: dict | None = None) -> dict:
    return score_cell(panels, cal, c, preds=preds, largest=largest)


def run(conn, store, *, ids: set[str], sha: str, out, log=print) -> int:
    """R15_GATES: 자료 관문 + S0·S1·S2(잠금 없음). R15: 관문 → 점검 → 잠금 → 1회 → 판정 → 조건부 ML → 기록."""
    from quant.kr import oneshot
    from quant.kr.run import fresh_conn
    if "R15C" in ids:
        prom = (store.get_json("lab/r15/promote.json", {}) or {}) if store is not None else {}
        if not prom.get("promote"):
            print("15차 확인: 올린 칸 없음 → 돌리지 않는다")
            return 0
        raise SystemExit("15차 확인: 올린 칸이 있다 — 설계 #323 절차대로 확인 코드를 만든 뒤 돌린다")
    t_0 = time.time()
    etf, man, idx_days = load_raw(store)
    cs = cells()
    ne = n_eff_used(conn)
    meta = {"plan_issue": PLAN_ISSUE, "round": 15, "code_version": sha, "n_trials": PREV_TRIALS, "cells": len(cs), "cells_hash": cells_hash(cs),
            "n_eff": ne["n_eff"], "n_eff_info": ne}
    reason = os.environ.get("R15_RERUN") or None
    if "R15" in ids and oneshot.taken(conn, KEY) and not reason:
        raise SystemExit(f"{KEY}: 이미 잠겨 있다 — 한 번만 잰다")
    log(f"N_eff {ne['n_eff']} (설계 표 {ne['table']}, DB 다시 셈 {(ne['recount'] or {}).get('clusters')}) · 누적 N {PREV_TRIALS}")
    g, panels, info = data_gates(etf, man, cs, idx_dates=idx_days) if not etf.empty else ({"XG0 자료": {"pass": False, "why": "kr/etf_all 없음"}, "pass": False}, {}, {})
    log("자료 관문: " + ("통과" if g["pass"] else "미달") + " " + " ".join(f"{k.split()[0]}={'○' if v.get('pass') else '×'}" for k, v in g.items() if isinstance(v, dict)))
    cal = pd.DatetimeIndex(sorted(set().union(*[set(p.dates) for p in panels.values()]))) if panels else pd.DatetimeIndex([])
    pre = None
    if g["pass"]:
        pre = prechecks(panels, cal, cs, ne["n_eff"])
        if not g["XG6 확인 묶음 자격(S2)"]["pass"]:
            for n in pre:
                pre[n].update({"measure": False, "why": "S2 확인 묶음 자격 미달 → 가족 전체 재지 않음"})
    if not g["pass"] or "R15" not in ids:
        md = table(meta, g, pre)
        (out / "r15.md").write_text(md)
        (out / "r15.json").write_text(json.dumps(plain({"meta": meta, "gates": g, "pre": pre}), ensure_ascii=False, indent=1, default=str))
        print(md)
        return 0 if (g["pass"] or "R15" not in ids) else 1
    measured = [n for n, p in pre.items() if p["measure"]]
    excluded = [n for n, p in pre.items() if not p["measure"] and not p.get("conditional")]
    ex_hash = hashlib.sha256(",".join(excluded).encode()).hexdigest()[:8]
    if store is not None:
        store.put_json("lab/r15/cells.json", {"hash": meta["cells_hash"], "plan": PLAN_ISSUE, "cells": cs, "pre": plain(pre), "excluded": excluded,
                                              "groups": sorted(panels), "n_eff": ne})
    conn = fresh_conn(conn)
    before = _lock_count(conn)
    oneshot.acquire(conn, KEY, plan=PLAN_ISSUE, period=PERIOD, sha=sha, data_version=f"cells:{meta['cells_hash']}|excl:{len(excluded)}:{ex_hash}|neff:{ne['n_eff']}",
                    reason=reason)
    by = {c["name"]: c for c in cs}
    big = largest_group(panels)
    rows: dict = {}
    for n in measured:
        try:
            rows[n] = measure(panels, cal, by[n], big)
        except Exception as e:  # noqa: BLE001 — 오류 난 칸도 센다
            rows[n] = {"error": f"{type(e).__name__}: {str(e)[:120]}"}
    n_eff = ne["n_eff"]
    gate = gate_cells(rows, cs, n_eff)
    for ml in ("X5_RIDGE", "X6_HGB", "X7_MLP"):                          # 조건부: 앞 단계가 관문을 넘고, ML은 사슬도 앞 단계 최고보다 클 때만 다음으로
        c = by[ml]
        prev_ok = [p for p in c["after"] if gate["cells"].get(p, {}).get("pass")]
        if not prev_ok:
            pre[ml]["why"] = "앞 단계 미통과 → 재지 않음(N에 안 넣음)"
            continue
        if c["model"] != "ridge":
            best_rule = max((rows[p]["chain_diff"] for p in ("X1_RP10", "X2_RP25", "X3_DV10", "X4_DV25") if p in rows and "error" not in rows[p]), default=-1)
            if rows[prev_ok[0]]["chain_diff"] <= best_rule:
                pre[ml]["why"] = "앞 ML 칸 사슬이 규칙 칸 최고보다 크지 않음 → 재지 않음"
                continue
        try:
            rows[ml] = measure(panels, cal, c, big, ml_predict(panels, c["model"]))
        except Exception as e:  # noqa: BLE001
            rows[ml] = {"error": f"{type(e).__name__}: {str(e)[:120]}"}
        gate = gate_cells(rows, cs, n_eff)
    gate["promote"] = promote_list(gate, rows, cs)
    n_trials = PREV_TRIALS + len(rows) * (before + 1)
    meta.update({"n_trials": n_trials, "measured": len(rows), "excluded": len(excluded)})
    if reason:
        meta["rerun"] = {"reason": reason, "run_no": before + 1}
    log(f"잰 칸 {len(rows)} · 통과 {sum(1 for v in gate['cells'].values() if v.get('pass'))} · 올림 {len(gate['promote'])} ({time.time() - t_0:.0f}초)")
    if store is not None:
        store.put_json("lab/r15/promote.json", {"plan": PLAN_ISSUE, "cells_hash": meta["cells_hash"], "promote": [{"name": n, "cell": by[n]} for n in gate["promote"]]})
    conn = fresh_conn(conn)
    if conn is not None:
        from quant.lab.registry import DbRegistry, Experiment
        reg = DbRegistry(conn)
        dv = f"kr/etf_all:{len(man)}일"
        for n, r in rows.items():
            m = {k: v for k, v in r.items() if not k.startswith("_")} | {"gate": plain(gate["cells"].get(n)), "n_trials": n_trials, "n_eff": n_eff,
                                                                        "domain": "discovery", "family": by[n]["family"], "hash": by[n]["hash"], "pre": plain(pre.get(n))}
            reg.add(Experiment(f"R15_{n}", by[n]["id"], {"plan": PLAN_ISSUE, "round": 15, "cell": {k: v for k, v in by[n].items() if k != "name"}},
                               PERIOD, dv, sha, plain(m), False))
        conn.commit()
    meta["elapsed_s"] = round(time.time() - t_0)
    md = table(meta, g, pre, rows, gate)
    (out / "r15.md").write_text(md)
    (out / "r15.json").write_text(json.dumps(plain({"meta": meta, "gates": g, "pre": pre, "gate": gate,
                                                    "rows": {n: {k: v for k, v in r.items() if not k.startswith("_")} for n, r in rows.items()}}),
                                             ensure_ascii=False, indent=1, default=str))
    print(md)
    return 0
