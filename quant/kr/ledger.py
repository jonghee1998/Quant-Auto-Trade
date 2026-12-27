"""주문 없는 장부(Fable 설계 #172): 앞으로의 달을 증거로 모으는 기록 장치. **주문 코드 없음 — 기록만 한다.**

과거 자료(2010~2024)는 다 썼다. 새 증거는 앞으로 쌓이는 달뿐이라, 규칙을 지금 고정해 두고 매달 '그날 실제로 알던 값'으로 고른 종목을 적어 둔다.
36달이 차면 `ledger_eval.py`가 한 번 평가한다. 그 전에는 **건수만** 본다 — 이 파일은 수익률·평가액을 화면·로그에 내지 않는다.

장부에 나란히 적는 줄(조절값은 전부 1~5차에서 굳힌 값):
- PL_C1: 실적 개선(R6) 바구니 반 + 가치(R4) 바구니 반. 칸마다 상위 30개를 사고 60위 밖으로 밀리면 판다. 매달 같은 금액으로 되돌리고 두 칸은 반반.
- PL_BH: 후보 전체를 사서 되돌리지 않는다(새로 든 종목만 사고 빠진 종목만 판다).
- PL_CAP: 후보 전체를 시가총액 비중으로 든다(되돌리지 않음).
세 줄 모두 **같은 금액 장부**로 적는다: 거래량 0·하한가면 못 팔고, 거래량 0·상한가면 못 산다. 비용표도 같다(판정 #170의 흠을 처음부터 반영).

미래 데이터 금지: 종목 고르기에는 신호일까지의 시세와 접수일 < 신호일인 재무만 넘긴다. 체결은 다음 거래일 종가.
사라진 종목: 앞날을 미리 알고 빼지 않는다. 줄이 없어지면 '못 파는 보유'로 두고, 20거래일 내리 줄이 없으면 사라짐으로 확정해 마지막 값의 50%만 건진다.
저장: R2의 한 번만 쓰는 파일 `kr/ledger/<규칙 판>/<신호 달>.parquet`·`.json`(덮어쓰지 않는다). `.json`을 마지막에 쓰며, 그것이 없는 달의 표는 끊긴 실행의 조각이라 다시 쓴다. 종목 코드는 R2에만 두고 로그에는 건수만 남긴다.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pandas as pd

from quant.kr_calendar import kr_sessions

from . import lab as L
from . import panel as P
from .backfill import SETTLE_DAYS, asked_through, month_end, months as month_range   # backfill은 이 모듈을 함수 안에서만 import한다(순환 없음)
from .experiments import FAM, UNIV

PLAN_ISSUE: int | None = 172
RULES_VERSION = "v1"                             # 종목 고르기나 수익이 달라지는 변경이면 올린다 → 그날부터 36달을 새로 센다
ROOT = f"kr/ledger/{RULES_VERSION}"
TOP, KEEP, CAPITAL = 30, 60, 1e8
BUY = L.FEE + L.SLIP                             # 편도 수수료 0.015% + 슬리피지 0.15%
GONE_WAIT, GONE_RECOVER = 20, 0.5                # 20거래일 내리 줄이 없으면 사라짐 확정, 마지막 값의 50%만 건짐
MIN_COVER, MIN_UNIVERSE = 0.8, 50                # 후보 중 재무(최근 4분기 영업이익·실적 개선 점수) 보유율 하한 · 후보 수 하한
WINDOW_MONTHS = 48                               # 종목 고르기에 넘기는 시세 길이(상장 252거래일 조건에 넉넉하다)
FUND_FIRST_YEAR, FUND_TAGS = 2015, ("Q1", "Q2", "Q3", "FY")
DEV = ("2021-01-01", "2024-06-30")               # 재현 관문은 이 신호일까지만 돌린다(이미 여러 번 본 구간)
LIVE_FLOOR = "2026-12"                           # 이 달 전의 신호일은 장부에 적지 않는다(봉인 2025-07~2026-11을 열지 않는다)
POCKETS = {"PL_C1": ("R6", "R4"), "PL_BH": ("ALL",), "PL_CAP": ("ALL",)}
SLOT_20M = 2e7 / 2 / TOP                         # '전체의 20%(2천만 원)'만 쓸 때 한 칸 금액 — 이보다 비싼 종목 수를 건수로 본다
# 이 날수를 넘기면 밀린 달로 알린다: 평소 기록(신호일 뒤 3~9일)·시세 확정(월말 + 10일)·주간 재무 갱신을 넉넉히 덮고,
# 평가 규칙의 '15거래일 넘게 늦은 달'이 되기 전에 알리려는 값
OVERDUE_DAYS = 20
KST = timezone(timedelta(hours=9))

# 연도별 매도 거래세(코스피는 농어촌특별세 포함). 표에 없는 해는 마지막으로 아는 세율을 쓴다 — 법이 바뀌면 여기에 더한다(사실 갱신, 규칙 변경 아님)
TAX_BY_YEAR = {2021: 0.0023, 2022: 0.0023, 2023: 0.0020, 2024: 0.0018, 2025: 0.0015, 2026: 0.0020}


class LedgerError(RuntimeError):
    """장부를 적으면 안 되는 상황(이미 있음·순서 건너뜀·막힌 구간). 메시지에 종목 코드를 넣지 않는다."""


def sell_tax(year: int) -> float:
    return TAX_BY_YEAR.get(year, TAX_BY_YEAR[max(TAX_BY_YEAR)])


def ym(d) -> str:
    return f"{d.year:04d}-{d.month:02d}"


def shift_ym(s: str, n: int) -> str:
    k = int(s[:4]) * 12 + int(s[5:]) - 1 + n
    return f"{k // 12:04d}-{k % 12 + 1:02d}"


# ------------------------------------------------------------------ 장부 한 칸
@dataclass
class Pocket:
    val: dict = field(default_factory=dict)      # 종목 → 금액(체결일 종가 기준)
    cash: float = 0.0

    def nav(self) -> float:
        return float(self.cash + sum(self.val.values()))


def fresh_state() -> dict:
    """모든 줄은 현금 1억(가상)에서 시작한다. PL_C1은 두 칸에 반씩."""
    return {(line, pk): Pocket(cash=CAPITAL / len(pks)) for line, pks in POCKETS.items() for pk in pks}


# ------------------------------------------------------------------ 종목 고르기(신호일까지의 자료만)
@dataclass
class Selection:
    t: pd.Timestamp
    universe: list
    ranked: dict                                 # "R6"·"R4" → 점수 높은 순 종목 목록
    mcap: pd.Series
    val20: pd.Series                             # 신호일까지 20거래일 평균 거래대금
    has_ttm: pd.Series
    has_sue: pd.Series

    @property
    def cover(self) -> dict:
        return {"ttm": float(self.has_ttm.mean()) if len(self.has_ttm) else 0.0, "sue": float(self.has_sue.mean()) if len(self.has_sue) else 0.0}


def select(px: pd.DataFrame, fund: pd.DataFrame, t: pd.Timestamp) -> Selection:
    """신호일 t의 후보와 두 바구니 순위. 넘어온 자료를 **여기서 다시 자른다**(뒤 자료가 섞여 와도 못 본다).
    점수는 1~5차와 같다: 재무 특성을 그날 후보 안 순위(0~1, 결측 0.5)로 바꿔 부호대로 평균(`lab.rule_score`). 두 바구니는 재무 특성만 쓴다."""
    t = pd.Timestamp(t)
    px = px[px["date"] <= t]
    fund = fund[fund["filed_date"] < t] if len(fund) else fund          # 당일 접수는 다음 날부터(장 마감 뒤 공시일 수 있다)
    p = P.Panel.build(px, traded_by="volume")                            # V 패널: 거래량 > 0일 때만 거래됨. 보통주·시장 구분도 신호일 그날의 이름으로
    if t not in p.dates:
        raise LedgerError(f"신호일 {t.date()}의 시세가 없다")
    codes = P.universe(p, t, **UNIV)
    if len(codes) < MIN_UNIVERSE:
        raise LedgerError(f"후보가 {len(codes)}개뿐이다(하한 {MIN_UNIVERSE})")
    f = P.fund_features(p, fund, t, codes)
    X = P.rank01(f) if len(f.columns) else f
    ranked = {k: list(L.rule_score(X, FAM[k]).reindex(codes).sort_values(ascending=False, kind="stable").index) for k in ("R6", "R4")}
    i = p.dates.get_loc(t)
    has = lambda c: (f[c].notna() if c in f else pd.Series(False, index=codes)).reindex(codes).fillna(False)  # noqa: E731
    return Selection(t, list(codes), ranked, p.mcap.iloc[i].reindex(codes), p.value.iloc[max(i - 19, 0):i + 1].mean().reindex(codes),
                     has("f_op_p"), has("f_sue"))


# ------------------------------------------------------------------ 체결일 자료
def _listed(px: pd.DataFrame) -> pd.DataFrame:
    return px[px["market"].isin(P.MARKETS)] if "market" in px else px


def exec_flags(px: pd.DataFrame, e: pd.Timestamp) -> tuple[dict, dict, pd.Series]:
    """체결일 e: (살 수 있나, 팔 수 있나, 종가). 거래량 0이면 둘 다 못 한다. 상한가로 끝났으면 못 사고 하한가로 끝났으면 못 판다(`Panel.limit_flags`와 같은 규칙)."""
    d = _listed(px[px["date"] == e]).drop_duplicates("code").set_index("code")
    vol = d["volume"] if "volume" in d else d["value"]
    vol = vol.where(vol.notna(), d["value"])
    traded = d["close"].notna() & (vol > 0)
    lim = P.LIMIT_OLD if e < P.LIMIT_CHANGE else P.LIMIT_NEW
    up = (d["ret"] >= lim) & ((d["high"] == d["close"]) if "high" in d else True)
    dn = (d["ret"] <= -lim) & ((d["low"] == d["close"]) if "low" in d else True)
    return (traded & ~up).to_dict(), (traded & ~dn).to_dict(), d["close"]


def mark_ratio(px: pd.DataFrame, e0: pd.Timestamp, e1: pd.Timestamp, codes) -> pd.Series:
    """e0 종가 → e1 종가 사이 값의 배수(등락률을 이어 곱한 것). 줄이 없는 날은 1 — 값이 그대로 멈춘다."""
    codes = list(codes)
    d = px[(px["date"] > e0) & (px["date"] <= e1) & px["code"].isin(codes)]
    r = (1.0 + d["ret"].fillna(0.0)).groupby(d["code"]).prod() if len(d) else pd.Series(dtype=float)
    return r.reindex(codes).fillna(1.0)


def gone_codes(px: pd.DataFrame, codes, asof: pd.Timestamp, wait: int = GONE_WAIT) -> dict:
    """asof까지 wait거래일 내리 줄이 없는 종목 → 마지막으로 줄이 있던 날. 거래정지(줄은 있는데 거래량 0)는 사라짐이 아니다."""
    codes = list(codes)
    if not codes:
        return {}
    d = px[px["date"] <= asof]
    days = sorted(d["date"].unique())
    pos = {x: k for k, x in enumerate(days)}
    last = d[d["code"].isin(codes)].groupby("code")["date"].max()
    return {c: last[c] for c in codes if c in last.index and len(days) - 1 - pos[last[c]] >= wait}


# ------------------------------------------------------------------ 매매(금액 장부)
def trade_basket(pk: Pocket, ranked: list, can_buy: dict, can_sell: dict, buy_c: float, sell_c: float, top: int = TOP, keep: int = KEEP) -> dict:
    """바구니 한 칸: `lab.basket`과 같은 순서 — 남기기(순위 < keep) → 팔기 → 못 팔면 계속 듦 → 상위에서 채우기 → 같은 금액으로 되돌리기.
    못 사는 종목의 칸은 현금으로 남는다. 사고팔 수 없는 보유 종목은 되돌리지 않는다(금액 그대로)."""
    pos = {c: k for k, c in enumerate(ranked)}
    held = list(pk.val)
    stay = [c for c in held if pos.get(c, 10 ** 9) < keep]
    leave = [c for c in held if c not in stay]
    stuck = [c for c in leave if not can_sell.get(c, False)]
    sold = [c for c in leave if c not in stuck]
    want = [c for c in ranked if c not in pk.val][:max(top - len(stay) - len(stuck), 0)]
    bought = [c for c in want if can_buy.get(c, False)]
    sell_amt = float(sum(pk.val[c] for c in sold))
    cash = pk.cash + sell_amt * (1 - sell_c)
    val = {c: pk.val[c] for c in stay + stuck}
    slots = max(top, len(val) + len(bought))
    total = cash + sum(val.values())
    est, tr = 0.0, {}
    for _ in range(4):                                                   # 매매 비용만큼을 뺀 금액을 칸 수로 나눈다(비용이 금액에 달려 있어 몇 번 되풀이)
        target = (total - est) / slots
        tr = {c: target for c in bought}
        for c in stay:
            d = target - val[c]
            if (d > 0 and can_buy.get(c, False)) or (d < 0 and can_sell.get(c, False)):
                tr[c] = d
        est = sum(d * buy_c if d > 0 else -d * sell_c for d in tr.values())
    spend = sum(tr.values()) + est
    if spend > cash + 1e-6 and sum(d for d in tr.values() if d > 0) > 0:   # 못 파는 종목이 자리를 차지해 현금이 모자라면 사는 금액을 줄인다
        buys = sum(d for d in tr.values() if d > 0)
        k = max(0.0, 1.0 - (spend - cash) / (buys * (1 + buy_c)))
        tr = {c: (d * k if d > 0 else d) for c, d in tr.items()}
        est = sum(d * buy_c if d > 0 else -d * sell_c for d in tr.values())
    for c, d in tr.items():
        val[c] = val.get(c, 0.0) + d
    pk.val = {c: val[c] for c in stay + stuck + bought if val.get(c, 0.0) > 0}
    pk.cash = cash - sum(tr.values()) - est
    return {"buy": {c: tr[c] for c in bought}, "sold": sold, "stuck": stuck, "fail_buy": [c for c in want if c not in bought],
            "buy_amt": float(sum(d for d in tr.values() if d > 0)), "sell_amt": sell_amt + float(sum(-d for d in tr.values() if d < 0))}


def trade_drift(pk: Pocket, universe: list, can_buy: dict, can_sell: dict, buy_c: float, sell_c: float, weights: pd.Series | None = None) -> dict:
    """되돌리지 않는 보유(`lab.drift_book` rebalance="never"와 같은 규칙): 후보에서 빠진 종목만 팔고 새로 든 종목만 산다.
    weights가 없으면 새 종목을 같은 금액으로(PL_BH), 있으면 시가총액 비중만큼(PL_CAP). 못 파는 종목은 계속 든다."""
    uni = set(universe)
    out = [c for c in pk.val if c not in uni]
    stuck = [c for c in out if not can_sell.get(c, False)]
    sold = [c for c in out if c not in stuck]
    sell_amt = float(sum(pk.val[c] for c in sold))
    pk.cash += sell_amt * (1 - sell_c)
    for c in sold:
        pk.val.pop(c)
    want = [c for c in universe if c not in pk.val]
    enter = [c for c in want if can_buy.get(c, False)]
    buys = {}
    if enter:
        total = pk.nav()
        if weights is None:
            per = min(total / (len(pk.val) + len(enter)), pk.cash / (len(enter) * (1 + buy_c)))
            buys = {c: per for c in enter}
        else:
            w = weights.reindex(list(pk.val) + enter).fillna(0.0).clip(lower=0.0)
            if w.sum() > 0:
                amt = total * w.reindex(enter) / w.sum()
                need = float(amt.sum()) * (1 + buy_c)
                k = min(1.0, pk.cash / need) if need > 0 else 0.0
                buys = {c: float(amt[c] * k) for c in enter if amt[c] > 0}
        buys = {c: a for c, a in buys.items() if a > 0}
        for c, a in buys.items():
            pk.val[c] = a
        pk.cash -= sum(buys.values()) * (1 + buy_c)
    return {"buy": buys, "sold": sold, "stuck": stuck, "fail_buy": [c for c in want if c not in enter],
            "buy_amt": float(sum(buys.values())), "sell_amt": sell_amt}


# ------------------------------------------------------------------ 한 달 적기
def step(state: dict | None, sel: Selection, px: pd.DataFrame, e: pd.Timestamp, asof: pd.Timestamp, prev_exec: pd.Timestamp | None,
         tax: float | None = None) -> tuple[dict, pd.DataFrame, dict, pd.DataFrame]:
    """지난달 장부 → 이번 달 장부. ① 값 매기기(지난 체결일 → 이번 체결일) ② 사라짐 확정 ③ 매매.
    돌려주는 것: 새 장부, 줄 표(보유·매매·후보), 건수 요약(JSON), 사라짐 확정 표."""
    first = state is None
    state = fresh_state() if first else state
    can_buy, can_sell, close = exec_flags(px, e)
    buy_c, sell_c = BUY, BUY + (sell_tax(e.year) if tax is None else tax)
    events, pockets = [], {}
    if not first:
        held = sorted({c for pk in state.values() for c in pk.val})
        ratio = mark_ratio(px, prev_exec, e, held)
        gone = {c: lr for c, lr in gone_codes(px, held, asof).items() if lr < e}   # 이번 체결일에도 줄이 있던 종목은 다음 달에 확정한다(늦게 채울 때)
        for (line, name), pk in state.items():
            pk.val = {c: v * float(ratio[c]) for c, v in pk.val.items()}
            for c in [c for c in pk.val if c in gone]:
                v = pk.val.pop(c)
                pk.cash += v * GONE_RECOVER
                events.append({"line": line, "pocket": name, "code": c, "last_row": str(pd.Timestamp(gone[c]).date()), "value": v, "loss": v * (1 - GONE_RECOVER)})
    for line, names in POCKETS.items():
        pre = {n: state[(line, n)].nav() for n in names}
        share = sum(pre.values()) / len(names)
        for n in names:                                                  # 칸이 둘이면 매달 반반으로 맞춘다(현금만 옮긴다)
            state[(line, n)].cash += share - pre[n]
            pockets[f"{line}/{n}"] = {"nav_pre": pre[n], "nav_start": share}
    rows = []
    for (line, name), pk in state.items():
        if line == "PL_C1":
            act = trade_basket(pk, sel.ranked[name], can_buy, can_sell, buy_c, sell_c)
        else:
            act = trade_drift(pk, sel.universe, can_buy, can_sell, buy_c, sell_c, sel.mcap if line == "PL_CAP" else None)
        rows += [{"line": line, "pocket": name, "code": c, "kind": "hold", "amount": float(v)} for c, v in pk.val.items()]
        rows += [{"line": line, "pocket": name, "code": c, "kind": "buy", "amount": float(a)} for c, a in act["buy"].items()]
        rows += [{"line": line, "pocket": name, "code": c, "kind": k, "amount": 0.0} for k in ("sold", "stuck", "fail_buy") for c in act[k]]
        s = pockets[f"{line}/{name}"]
        s.update({"nav_post": pk.nav(), "cash_post": float(pk.cash), "n_hold": len(pk.val), "n_buy": len(act["buy"]), "n_sold": len(act["sold"]),
                  "n_stuck": len(act["stuck"]), "n_fail_buy": len(act["fail_buy"]), "buy_amt": act["buy_amt"], "sell_amt": act["sell_amt"]})
        if line == "PL_C1":
            b = pd.Series(act["buy"], dtype=float)
            r = (b / sel.val20.reindex(b.index).replace(0, np.nan)).dropna()
            s["fill"] = {"n": int(len(r)), "median": float(r.median()) if len(r) else None, "p95": float(r.quantile(0.95)) if len(r) else None,
                         "max": float(r.max()) if len(r) else None}
            s["pricey_20m"] = int((close.reindex(list(pk.val)) > SLOT_20M).sum())
    rows += [{"line": "UNIV", "pocket": "", "code": c, "kind": "univ", "amount": float(sel.has_ttm[c]) + 2.0 * float(sel.has_sue[c])} for c in sel.universe]
    days = sorted(px.loc[px["date"] <= asof, "date"].unique())
    summary = {"signal": str(sel.t.date()), "exec": str(pd.Timestamp(e).date()), "asof": str(pd.Timestamp(asof).date()),
               "late_days": int(sum(1 for d in days if d > e)), "rules_version": RULES_VERSION, "plan_issue": PLAN_ISSUE,
               "universe": len(sel.universe), "cover": sel.cover, "sell_tax": sell_c - BUY, "pockets": pockets,
               "events": [{k: v for k, v in ev.items() if k != "code"} for ev in events]}
    return state, pd.DataFrame(rows, columns=["line", "pocket", "code", "kind", "amount"]), summary, pd.DataFrame(events)


def closeout(state: dict, px: pd.DataFrame, e: pd.Timestamp, asof: pd.Timestamp, prev_exec: pd.Timestamp) -> dict:
    """마지막 달의 수익을 닫기 위한 값 매기기(종목을 고르지도 사고팔지도 않는다). 재현 관문에서만 쓴다."""
    held = sorted({c for pk in state.values() for c in pk.val})
    ratio, events, pockets = mark_ratio(px, prev_exec, e, held), [], {}
    gone = {c: lr for c, lr in gone_codes(px, held, asof).items() if lr < e}
    for (line, name), pk in state.items():
        pk.val = {c: v * float(ratio[c]) for c, v in pk.val.items()}
        for c in [c for c in pk.val if c in gone]:
            v = pk.val.pop(c)
            pk.cash += v * GONE_RECOVER
            events.append({"line": line, "pocket": name, "last_row": str(pd.Timestamp(gone[c]).date()), "value": v, "loss": v * (1 - GONE_RECOVER)})
        pockets[f"{line}/{name}"] = {"nav_pre": pk.nav()}
    return {"exec": str(pd.Timestamp(e).date()), "pockets": pockets, "events": events, "closeout": True}


# ------------------------------------------------------------------ 달 수익(평가·재현 관문에서만 계산)
def returns_from(summaries: list[dict]) -> pd.DataFrame:
    """달별 순수익(신호 달 → 줄·칸). 달 수익 = 다음 달 체결일의 매매 전 평가액 ÷ 이번 달 시작 금액 − 1 (이번 달 매매 비용은 이번 달 몫 — 1~5차와 같은 잣대).
    사라짐 확정으로 생긴 손실은 **사라진 달** 몫으로 옮긴다(확정은 20거래일 뒤라 한 달쯤 늦게 적힌다).
    이 함수는 장부 기록 명령에서 부르지 않는다 — 수익은 평가 때와 재현 관문에서만 본다."""
    ss = sorted(summaries, key=lambda s: s["exec"])
    ex = [pd.Timestamp(s["exec"]) for s in ss]
    keys = sorted(ss[0]["pockets"])
    pre = {k: np.array([s["pockets"][k]["nav_pre"] for s in ss], dtype=float) for k in keys}
    start = {k: np.array([s["pockets"][k].get("nav_start", np.nan) for s in ss], dtype=float) for k in keys}
    for c, s in enumerate(ss):
        for ev in s.get("events", []):
            lr = pd.Timestamp(ev["last_row"])
            d = max([m for m in range(len(ex)) if ex[m] <= lr], default=None)   # 사라진 달 = 마지막 줄이 든 구간
            if d is None or d >= c - 1:
                continue
            k = f"{ev['line']}/{ev['pocket']}"
            pre[k][d + 1:c] -= ev["loss"]
            start[k][d + 1:c] -= ev["loss"]
    out, n = {}, len(ss) - 1
    for line, names in POCKETS.items():
        ks = [f"{line}/{x}" for x in names]
        out[line] = sum(pre[k][1:] for k in ks) / sum(start[k][:n] for k in ks) - 1
        if len(ks) > 1:
            for k, x in zip(ks, names):
                out[f"PL_{x}"] = pre[k][1:] / start[k][:n] - 1
    return pd.DataFrame(out, index=pd.Index([ym(pd.Timestamp(s["signal"])) for s in ss[:n]], name="signal_month"))


# ------------------------------------------------------------------ 저장(한 번만 쓰는 파일)
class MemoryStore:
    """R2 대신 쓰는 메모리 보관소(재현 관문·테스트)."""

    def __init__(self):
        self.frames, self.json = {}, {}

    def get_frame(self, name):
        return self.frames.get(name)

    def put_frame(self, name, df):
        self.frames[name] = df.copy()

    def get_json(self, name, default=None):
        return self.json.get(name, default)

    def put_json(self, name, obj):
        self.json[name] = obj


def write_once(store, name: str, obj) -> None:
    """이미 있으면 덮어쓰지 않고 멈춘다. 장부는 추가만 된다."""
    is_frame = isinstance(obj, pd.DataFrame)
    if (store.get_frame(name) if is_frame else store.get_json(name, None)) is not None:
        raise LedgerError(f"{name}: 이미 있다 — 장부는 덮어쓰지 않는다")
    (store.put_frame if is_frame else store.put_json)(name, obj)


def load_state(store, month: str) -> tuple[dict, pd.Timestamp]:
    """month(신호 달)의 장부 → (장부 상태, 체결일)."""
    s, df = store.get_json(f"{ROOT}/{month}.json", None), store.get_frame(f"{ROOT}/{month}.parquet")
    if s is None or df is None:
        raise LedgerError(f"{month} 장부가 없다 — 달을 건너뛸 수 없다")
    state = {(line, n): Pocket(cash=float(s["pockets"][f"{line}/{n}"]["cash_post"])) for line, names in POCKETS.items() for n in names}
    for r in df[df["kind"] == "hold"].itertuples():
        state[(r.line, r.pocket)].val[r.code] = float(r.amount)
    return state, pd.Timestamp(s["exec"])


def record_month(store, px: pd.DataFrame, fund: pd.DataFrame, month: str, *, start_month: str, mode: str = "live", asof: pd.Timestamp | None = None,
                 tax: float | None = None, commit: str = "") -> dict:
    """신호 달 month를 적는다. 돌려주는 것은 건수뿐이다(끊긴 앞 실행의 조각을 바꿔 적었으면 'partial': True).
    mode="live": start_month(≥ LIVE_FLOOR) 이후만. mode="replay": 재현 관문 — 개발 구간 신호일까지만."""
    days = pd.DatetimeIndex(sorted(px["date"].unique()))
    in_m = days[(days.year == int(month[:4])) & (days.month == int(month[5:]))]
    after = days[days > in_m[-1]] if len(in_m) else days[:0]
    if not len(in_m) or not len(after):
        return {"month": month, "wrote": False, "why": "다음 달 첫 거래일 시세가 아직 없다"}
    t, e = in_m[-1], after[0]
    if mode == "live" and (month < LIVE_FLOOR or month < start_month):
        raise LedgerError(f"{month}: 시작 달({max(start_month, LIVE_FLOOR)}) 이전 신호일은 적지 않는다 — 지난 달을 채워 시작하지 않는다")
    if mode == "replay" and t > pd.Timestamp(DEV[1]):
        raise LedgerError(f"{month}: 재현 관문은 개발 구간({DEV[1]})까지만 돌린다")
    if mode not in ("live", "replay"):
        raise LedgerError("mode는 live 또는 replay")
    if store.get_json(f"{ROOT}/{month}.json", None) is not None:
        raise LedgerError(f"{month}: 이미 적었다 — 장부는 덮어쓰지 않는다")
    asof = days[-1] if asof is None else pd.Timestamp(asof)
    lo = t - pd.DateOffset(months=WINDOW_MONTHS)
    sel = select(px[(px["date"] > lo) & (px["date"] <= t)], fund, t)
    if min(sel.cover.values()) < MIN_COVER:
        return {"month": month, "wrote": False, "why": f"재무 보유율 {min(sel.cover.values()):.0%} < {MIN_COVER:.0%} — 자료가 온 뒤 늦게 채운다"}
    state, prev_exec = (None, None) if month == start_month else load_state(store, shift_ym(month, -1))
    pxw = px[px["date"] <= asof]
    state, rows, summary, events = step(state, sel, pxw, e, asof, prev_exec, tax=tax)
    summary.update({"month": month, "written_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "commit": commit, "mode": mode})
    f_rows, f_events = f"{ROOT}/{month}.parquet", f"{ROOT}/events-{month}.parquet"
    partial = any(store.get_frame(n) is not None for n in (f_rows, f_events))   # 요약 json이 '적힌 달'의 표시다 — json 없이 남은 표는 끊긴 앞 실행의 조각
    if partial and store.get_json(f"{ROOT}/{month}.json", None) is not None:   # 조각을 바꾸기 직전에 다시 본다(그 사이 다른 실행이 끝냈으면 그 표가 기록이다)
        raise LedgerError(f"{month}: 이미 적었다 — 장부는 덮어쓰지 않는다")
    put = store.put_frame if partial else (lambda name, df: write_once(store, name, df))
    put(f_rows, rows)
    if len(events):                                                      # 없으면 옛 events 조각은 그대로 둔다(요약 json의 events가 기준)
        put(f_events, events)
    write_once(store, f"{ROOT}/{month}.json", summary)                   # 늘 마지막에 쓴다
    return {"month": month, "wrote": True, "counts": counts(summary), **({"partial": True} if partial else {})}


def counts(s: dict) -> dict:
    """요약에서 **건수만**: 수익·평가액은 내지 않는다(평가 전에는 누구도 보지 않는다)."""
    p = s["pockets"]
    return {"신호일": s["signal"], "체결일": s["exec"], "늦은 거래일": s["late_days"], "후보": s["universe"],
            "재무 보유율": {k: round(v, 3) for k, v in s["cover"].items()},
            "보유 종목 수": {k: v["n_hold"] for k, v in p.items()}, "새로 산 수": {k: v["n_buy"] for k, v in p.items()},
            "판 수": {k: v["n_sold"] for k, v in p.items()}, "못 판 수": {k: v["n_stuck"] for k, v in p.items()},
            "못 산 수": {k: v["n_fail_buy"] for k, v in p.items()},
            "현금 비중": {k: abs(round(v["cash_post"] / v["nav_post"], 3)) if v["nav_post"] else None for k, v in p.items()},
            "사라짐 확정": len(s.get("events", [])),
            "한 칸보다 비싼 종목(2천만 기준)": sum(v.get("pricey_20m", 0) for v in p.values()),
            "주문 ÷ 20일 평균 거래대금": {k: {a: (round(b, 5) if isinstance(b, float) else b) for a, b in v["fill"].items()} for k, v in p.items() if "fill" in v}}


# ------------------------------------------------------------------ 매일 도는 작업에 얹는 기록 명령
def fund_names(today: date) -> list[str]:
    return [f"{y}{tag}" for y in range(FUND_FIRST_YEAR, today.year + 1) for tag in FUND_TAGS]


def fund_years_needed(t: pd.Timestamp) -> list[int]:
    """신호일 t 뒤에 한 번은 갱신돼 있어야 하는 재무 연도: 1~4월은 지난해(사업보고서), 4월부터는 그해(분기보고서)."""
    return ([t.year - 1] if t.month <= 4 else []) + ([t.year] if t.month >= 4 else [])


def fund_refreshed(store, t: pd.Timestamp) -> tuple[bool, str]:
    for y in fund_years_needed(t):
        r = store.get_json(f"kr/fund/refreshed-{y}.json", None)
        if not r or pd.Timestamp(r.get("at")) <= t:
            return False, f"{y}년 재무가 신호일 뒤에 아직 갱신되지 않았다"
    return True, ""


FUND_GRACE_DAYS = 10                                         # 분기보고서 제출 마감 뒤 여유
FUND_DUE = {"Q1": (5, 15), "Q2": (8, 14), "Q3": (11, 14)}   # 분기보고서 제출 마감(월, 일)
FY_REQUIRED = (3, 28)                                      # 사업보고서(FY)는 다음 해 이 날짜 이하의 신호일부터 요구한다


def _fund_required_from(year: int, tag: str) -> date:
    if tag == "FY":
        return date(year + 1, *FY_REQUIRED)
    return date(year, *FUND_DUE[tag]) + timedelta(days=FUND_GRACE_DAYS)


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def fund_gaps(store, t: pd.Timestamp) -> list[str]:
    """신호일 t로 적기 전에 있어야 하는데 빠진 재무 보고서 이름(예: 2026Q3)을 해·보고서 순서로 돌려준다. 읽기만 한다(읽기 예외는 그대로 올린다).

    검사 범위: max(FUND_FIRST_YEAR, y−2)~y해의 kr/fund/manifest-<해>.json. y−3 이전 해는 종목 고르기의 최근 4분기·1년 전 분기에
    쓰이지 않아 보지 않는다. 있어야 하는 날: Q1 5/25·Q2 8/24·Q3 11/24(제출 마감 + FUND_GRACE_DAYS) 이후 신호일, FY는 다음 해 3/28 이후
    신호일(위험: 3월 마지막 며칠에 접수된 FY는 3월 말 신호 때 아직 없을 수 있다 — 그때는 적지 않고 실패하며, 파일이 들어오면 다음 실행이 적는다).
    요구 날짜 뒤: manifest 항목이 없거나 dict가 아니거나 rows가 0 이하·숫자가 아니면 빠짐. 요구 날짜 전: 항목이 없거나 rows가 정수 0이면 정상,
    항목이 있는데 모양을 모르면(dict 아님·rows가 정수 아님·음수) 빠짐. 어느 때든 rows가 0보다 크면 parquet이 있고 비어 있지 않아야 한다."""
    d, y, gaps = t.date(), t.year, []
    for yr in range(max(FUND_FIRST_YEAR, y - 2), y + 1):
        man = store.get_json(f"kr/fund/manifest-{yr}.json", None)
        for tag in FUND_TAGS:
            name, due = f"{yr}{tag}", d >= _fund_required_from(yr, tag)
            if man is not None and not isinstance(man, dict):
                gaps.append(name)
                continue
            if man is None or name not in man:
                if due:
                    gaps.append(name)
                continue
            ent = man[name]
            rows = ent.get("rows") if isinstance(ent, dict) else None
            if not isinstance(ent, dict) or (not (isinstance(rows, (int, float)) and not isinstance(rows, bool)) if due else not _is_int(rows)) or rows < 0:
                gaps.append(name)
            elif rows == 0:
                if due:
                    gaps.append(name)
            else:
                df = store.get_frame(f"kr/fund/{name}.parquet")
                if df is None or not len(df):
                    gaps.append(name)
    return gaps


def _sessions_of(month: str) -> list[date]:
    """그 달의 예정 거래일(휴장일 달력). 달력 지원 범위 밖이면 빈 목록 — 모르는 것으로 본다."""
    try:
        return kr_sessions(date(int(month[:4]), int(month[5:]), 1), month_end(month))
    except ValueError:
        return []


def px_ready(man, days: pd.DatetimeIndex, month: str) -> tuple[bool, str]:
    """신호 달 month의 월말 시세와 다음 달 첫 거래일(체결일) 시세가 둘 다 확정됐나 → (확정, 기다리는 이유).
    man: kr/px/manifest.json · days: 읽은 시세의 날짜. 기록이 없거나 못 읽으면 확정으로 치지 않는다. 이유에 종목 코드를 넣지 않는다."""
    asked = lambda m: asked_through(man.get(m)) if isinstance(man, dict) else None  # noqa: E731
    settle = timedelta(days=SETTLE_DAYS)
    a, end = asked(month), month_end(month)
    if a is None or a < end:
        return False, "월말 시세 확정 전"
    if a < end + settle:                                                 # 확정 기간이 차면 달력과 달라도 포털이 준 날짜를 믿는다
        plan = _sessions_of(month)
        if not plan or pd.Timestamp(plan[-1]) not in days:
            return False, "월말 시세 확정 전"
    nxt = shift_ym(month, 1)
    plan = _sessions_of(nxt)
    if not plan or pd.Timestamp(plan[0]) not in days:
        b = asked(nxt)
        if b is None or b < end + timedelta(days=1) + settle:            # 다음 달 1일 + SETTLE_DAYS
            return False, f"{nxt} 체결일 시세 확정 전"
    return True, ""


def record_due(store, today: date | None = None, log=print, limit: int = 2, commit: str = "") -> list[dict]:
    """적을 차례인 달이 있으면 적는다(달 순서대로, 건너뛰지 않는다). 매일 불러도 된다 — 조건이 안 되면 아무것도 읽지 않고 돌아간다."""
    start = store.get_json(f"{ROOT}/start.json", None)
    if not start:
        log("장부: 시작 관문을 아직 통과하지 않았다 — 적지 않음")
        return []
    today = today or datetime.now(KST).date()
    man = store.get_json("kr/px/manifest.json", {}) or {}
    month, out = start["start_month"], []
    while store.get_json(f"{ROOT}/{month}.json", None) is not None:
        month = shift_ym(month, 1)
    for _ in range(limit):
        if shift_ym(month, 1) not in man:                                # 다음 달 시세가 한 줄도 없으면 아직 신호일이 확정되지 않았다
            log(f"장부: {month} — 다음 달 시세가 아직 없다")
            break
        months = [m for m in sorted(k for k in man if len(k) == 7) if shift_ym(month, -WINDOW_MONTHS) <= m]
        gap = [m for m in month_range(date.fromisoformat(f"{months[0]}-01"), date.fromisoformat(f"{months[-1]}-01")) if m not in man]
        if gap:                                                          # 가운데 달이 빠진 시세로 적으면 틀린 달이 영구히 남는다(첫 달이 창 시작보다 늦은 것은 허용)
            raise LedgerError(f"시세 목록에 빠진 달 {len(gap)}개")
        px = P.load_prices(store, months, strict=True)
        days = pd.DatetimeIndex(sorted(px["date"].unique()))
        in_m = days[(days.year == int(month[:4])) & (days.month == int(month[5:]))]
        if not len(in_m) or not len(days[days > in_m[-1]]):
            log(f"장부: {month} — 다음 달 첫 거래일 시세가 아직 없다")
            break
        ok, why = px_ready(man, days, month)                             # 장부는 덮어쓰지 않는다 — 월말 거래일이 빠진 시세로 적으면 신호일이 영구히 틀린다
        if not ok:
            log(f"장부: {month} - {why}(기다림)")
            break
        ok, why = fund_refreshed(store, in_m[-1])
        if not ok:
            log(f"장부: {month} — {why}(기다림)")
            break
        miss = fund_gaps(store, in_m[-1])                              # 장부는 덮어쓸 수 없다 — 재무 파일이 빠진 채 적으면 영구히 틀린다
        if miss:
            log(f"장부: {month} — 재무 파일 빠짐 {' '.join(miss)}")
            raise LedgerError(f"재무 파일 빠짐 {len(miss)}개")
        fund = P.load_fund(store, fund_names(today))
        fund = fund[fund["concept"] != "net_income"] if len(fund) and "concept" in fund else fund   # v1은 순이익 없는 자료로 검증됐다(G0) — 자료가 고쳐져도 장부는 그대로(사람 결정 (가), 판정 #216)
        res = record_month(store, px, fund, month, start_month=start["start_month"], commit=commit)
        out.append(res)
        if res.get("partial"):
            log(f"장부: {month} — 끊긴 기록을 다시 적음")
        log(f"장부: {month} — " + (f"적음 {res['counts']}" if res["wrote"] else res["why"]))
        if not res["wrote"]:
            break
        month = shift_ym(month, 1)
    return out


def overdue(store, today: date | None = None) -> str | None:
    """처음 비어 있는 달의 월말에서 OVERDUE_DAYS일이 넘게 지났으면 그 달, 아니면 None. 시작 달이 정해지지 않았으면 None."""
    start = store.get_json(f"{ROOT}/start.json", None)
    month = start.get("start_month") if start else None
    if not month:
        return None
    while store.get_json(f"{ROOT}/{month}.json", None) is not None:
        month = shift_ym(month, 1)
    today = today or datetime.now(KST).date()
    return month if today > month_end(month) + timedelta(days=OVERDUE_DAYS) else None


# ------------------------------------------------------------------ 시작 관문
def start_month_after(passed: date) -> str:
    """관문을 통과한 뒤 **처음 오는 월말**이 든 달. 그달의 마지막 평일이 이미 지났으면 다음 달."""
    last = date(passed.year + (passed.month == 12), passed.month % 12 + 1, 1) - timedelta(days=1)
    while last.weekday() >= 5:
        last -= timedelta(days=1)
    m = ym(passed) if last > passed else shift_ym(ym(passed), 1)
    return max(m, LIVE_FLOOR)


def replay_dev(px: pd.DataFrame, fund: pd.DataFrame, lag: int = 5, tax: float | None = L.SELL_TAX, log=print) -> list[dict]:
    """재현 관문용: 개발 구간(이미 여러 번 본 2021-01~2024-06)에만 장부 엔진을 돌린다. 2024-07 이후 신호일은 고르지 않는다.
    기록 시각은 '체결일 + lag거래일'로 흉내 낸다(실제로는 3~9일 뒤에 적힌다). 거래세는 비교 대상(2차 K2_C1)과 같은 0.20%로 둔다."""
    store = MemoryStore()
    days = pd.DatetimeIndex(sorted(px["date"].unique()))
    months, m = [], ym(pd.Timestamp(DEV[0]))
    while m <= ym(pd.Timestamp(DEV[1])):
        months.append(m)
        m = shift_ym(m, 1)
    for m in months:
        in_m = days[(days.year == int(m[:4])) & (days.month == int(m[5:]))]
        e = days[days > in_m[-1]][0]
        asof = days[min(days.get_loc(e) + lag, len(days) - 1)]
        res = record_month(store, px[px["date"] <= asof], fund, m, start_month=months[0], mode="replay", asof=asof, tax=tax)
        if not res["wrote"]:
            raise LedgerError(f"재현 {m}: {res['why']}")
    state, prev = load_state(store, months[-1])
    nxt = shift_ym(months[-1], 1)
    in_n = days[(days.year == int(nxt[:4])) & (days.month == int(nxt[5:]))]
    e = days[days > in_n[-1]][0]                                         # 마지막 달 수익을 닫는 값 매기기만(고르지 않는다)
    asof = days[min(days.get_loc(e) + lag, len(days) - 1)]
    log(f"재현: {len(months)}달 적음({months[0]} ~ {months[-1]})")
    return [store.get_json(f"{ROOT}/{m}.json") for m in months] + [dict(closeout(state, px[px["date"] <= asof], e, asof, prev), signal=str(in_n[-1].date()))]


def reference_c1(px: pd.DataFrame, fund: pd.DataFrame, corp: pd.DataFrame, traded_by: str) -> dict:
    """기존 백테스트 경로(`lab.build` → 규칙 점수 → `lab.basket`)로 낸 개발 구간의 K2_C1 달 순수익과 같은 비중 기준선. 장부 엔진과 맞대 볼 기준이다."""
    start, end = DEV
    days = pd.DatetimeIndex(sorted(px["date"].unique()))
    nxt = shift_ym(ym(pd.Timestamp(end)), 2)
    cut = days[(days.year == int(nxt[:4])) & (days.month == int(nxt[5:]))][0]     # 2024-08 첫 거래일(2차와 같은 끊는 날)
    p = P.Panel.build(px[px["date"] <= cut], traded_by=traded_by)
    ds = L.build(p, fund[fund["filed_date"] <= cut] if len(fund) else fund, corp, None, None, start=start, end=end, gone_loss=GONE_RECOVER,
                 log=lambda s_: None, **UNIV)
    mk = L.market(p, ds.dates, GONE_RECOVER)
    months = [t for t in mk.me if pd.Timestamp(start) <= t <= pd.Timestamp(end) + pd.offsets.MonthEnd(0)]
    net = {k: L.basket(L.walk(ds, {"kind": "rule", "spec": FAM[k]}, log=lambda s_: None), mk, top=TOP, keep=KEEP)["net"] for k in ("R6", "R4")}
    key = lambda s_: pd.Series(s_.reindex(months).to_numpy(), index=[ym(t) for t in months])  # noqa: E731
    return {"c1": key((net["R6"] + net["R4"]) / 2), "eq": key(L.bench_eq({t: ds.X[t].index for t in ds.dates}, mk))}


G0_C1, G0_C1_TOL, G0_DIFF = 0.0122, 0.0005, 0.0002   # 2차 기록 +1.22%p(±0.05) · 장부 − 백테스트 달별 차이 절댓값 평균 ≤ 0.02%p


def gate(px: pd.DataFrame, fund: pd.DataFrame, corp: pd.DataFrame, log=print) -> dict:
    """시작 관문 G0: 장부 엔진이 개발 구간에서 기존 백테스트와 같은 숫자를 내는가. **이미 여러 번 본 구간만** 돌린다(2024-07 이후 신호일은 고르지 않는다).
    ① 옛 패널 백테스트가 2차에 기록된 K2_C1(한국 평균 대비 월 +1.22%p)을 그대로 내는가 — 기준 자체가 멀쩡한지
    ② 장부(V 패널)와 같은 V 패널 백테스트의 달별 순수익 차이 절댓값 평균 ≤ 0.02%p
    그리고 달 차이의 실제 표준편차를 찍는다(설계 #172의 추정값 옆에 적을 값 — 문턱은 바꾸지 않는다)."""
    px = px[px["date"] >= pd.Timestamp(DEV[0]) - pd.DateOffset(months=WINDOW_MONTHS + 1)]
    old, ref = reference_c1(px, fund, corp, "rows"), reference_c1(px, fund, corp, "volume")
    led = returns_from(replay_dev(px, fund, log=log))
    x_old = float((old["c1"] - old["eq"]).mean())
    d, d_old = (led["PL_C1"] - ref["c1"]).dropna().abs(), (led["PL_C1"] - old["c1"]).dropna().abs()
    sd = {k: float((led["PL_C1"] - led[k]).std(ddof=1)) for k in ("PL_BH", "PL_CAP")}
    out = {"달": int(len(d)), "옛 패널 K2_C1 월 초과": x_old, "2차 기록": G0_C1, "허용": G0_C1_TOL,
           "장부 − 백테스트(V 패널) 달별 차이 절댓값 평균": float(d.mean()), "문턱": G0_DIFF, "최대": float(d.max()),
           "장부 − 백테스트(옛 패널) 달별 차이 절댓값 평균(참고)": float(d_old.mean()),
           "달 차이 표준편차": {f"PL_C1 − {k}": v for k, v in sd.items()},
           "36달 최소 효과(월)": {f"PL_C1 − {k}": (2.0 + 0.84) * v / 6.0 for k, v in sd.items()}}
    out["pass"] = bool(len(d) >= 40 and abs(x_old - G0_C1) <= G0_C1_TOL and d.mean() <= G0_DIFF)
    log(f"장부 시작 관문 G0: {out}")
    return out


def open_ledger(store, g: dict, commit: str = "", today: date | None = None, log=print) -> dict | None:
    """관문을 통과했으면 시작 달을 한 번만 적는다(이미 있으면 그대로 둔다)."""
    cur = store.get_json(f"{ROOT}/start.json", None)
    if cur:
        log(f"장부: 이미 시작 달이 정해져 있다({cur['start_month']})")
        return cur
    if not g.get("pass"):
        log("장부: 시작 관문 미달 — 시작 달을 적지 않는다")
        return None
    today = today or datetime.now(KST).date()
    start = {"start_month": start_month_after(today), "passed_on": today.isoformat(), "rules_version": RULES_VERSION, "plan_issue": PLAN_ISSUE,
             "commit": commit, "gate": g}
    write_once(store, f"{ROOT}/start.json", start)
    log(f"장부: 시작 달 {start['start_month']}(이 달 마지막 거래일 신호부터 적는다)")
    return start
