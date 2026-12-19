"""실험실 8차(Fable 설계 #109): 맞히는 대상을 바꾼다 — 변동성 예측(V)·나쁜 쪽 분위수(Q)·비중 직접 학습(P)으로 SPY 노출 0.3~1.3배 조절.

단계: 0 자료 관문 → 1 구조 관문(BVX: 완벽히 맞혀도 되는 틀인가) → 2 예측력 관문 → 3 세금 0 관문 → 4 자격. 숫자는 계획 그대로.
판정은 1억·비용 1배, 청산 기준 평가액(그날 다 팔고 세금 낸 뒤)·원화. 주문 코드 없음.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, replace
from itertools import product

import numpy as np
import pandas as pd

from quant.lab.backtest import Costs, run_backtest
from quant.lab.metrics import beta_adjusted_alpha, cagr, deflated_sharpe_alpha, diebold_mariano, drawdown_in, pinball, qlike, qlike_each
from quant.lab.splits import DEFAULT_SPLITS, VALID_DRAWDOWNS
from quant.lab.strategy import BuyAndHold

from . import features8 as F
from . import models8 as M
from . import walk8 as W
from .round3 import safe_krw
from .round7 import BENCH7, WINDOWS7, _measure
from .rules7 import ASSETS8
from .rules8 import E_HI, E_LO, Exposure, Slots8, quantile_to_logvol, trend_exposure, vol_to_exposure

PREV_TRIALS8 = 92
RERUN_TRIALS8 = 22                   # 신경망 회귀(V3~V7)의 목표 표준화를 고친 뒤 다시 돌린 조합 수(8+4+4+4+2) — 시도 수에 더한다
N_TRIALS8 = 183 + RERUN_TRIALS8      # 92 + 탐색 68 + 기준선 3 + 상한 1.0 쌍둥이 17 + 원화 대피처 쌍둥이 최대 3 (+ 다시 돌린 22)
CAPITAL = 100_000_000.0
Z_TAU = {0.05: 1.6449, 0.10: 1.2816}
DEV_EPISODES = {"2007–09": ("2007-10-09", "2009-03-09"), "2010": ("2010-04-23", "2010-07-02"), "2011": ("2011-04-29", "2011-10-03"),
                "2015–16": ("2015-05-21", "2016-02-11")}
NOTE = "세법 숫자(22%·250만·배당 15%)·SSO(해외 2배 상품) 거래 요건은 사람 확인 필요 — 안 쓸 경우는 '상한 1.0' 숫자를 본다"
ORDER = {"rule": 0, "ridge": 1, "boost": 2, "boostq": 2, "boostp": 2}      # 단순한 쪽 우선(규칙 < 선형 < 부스팅 < 신경망)


@dataclass(frozen=True)
class Spec:
    id: str
    family: str          # V / Q / P
    kind: str            # ridge · boost · mlp · seq · img · boostq · boostp · pos_mlp · pos_seq · ens · slots
    hypothesis: str
    combos: tuple = ()
    run: int = 0         # 학습 실행 묶음(계획의 ①~⑨)

    @property
    def nn(self) -> bool:
        return self.kind in ("mlp", "seq", "img", "pos_mlp", "pos_seq", "slots")


def _c(**grid) -> tuple:
    keys = list(grid)
    out = []
    for vals in product(*grid.values()):
        d = dict(zip(keys, vals))
        for k in [k for k in d if isinstance(d[k], dict)]:     # 묶인 값 풀기
            d.update(d.pop(k))
        d["name"] = "|".join(f"{k}={_short(v)}" for k, v in sorted(d.items()))
        out.append(d)
    return tuple(out)


def _short(v) -> str:
    return "+".join(map(str, v)) if isinstance(v, (tuple, list)) else str(v)


G23, G234 = ("g2", "g3"), ("g2", "g3", "g4")
G123, G1234 = ("g1", "g2", "g3"), ("g1", "g2", "g3", "g4")
G12, G124 = ("g1", "g2"), ("g1", "g2", "g4")
ROUND8: list[Spec] = [
    Spec("R8_V1", "V", "ridge", "선형 모델에 고저 범위·VIX를 넣으면 SPY의 다음 21일 변동성을 HAR보다 QLIKE 2% 이상 잘 맞힌다",
         _c(groups=[("g2",), G23, G234], pool=[False, True]), 1),
    Spec("R8_V2", "V", "boost", "부스팅이 같은 과제에서 HAR보다 QLIKE 2% 이상 낫고 V1 이상이다",
         _c(groups=[G123, G1234], depth=[2, 3], lt=[{"lr": 0.05, "trees": 150}, {"lr": 0.03, "trees": 300}]), 1),
    Spec("R8_V3", "V", "mlp", "MLP가 같은 과제에서 부스팅(V2)보다 QLIKE가 낮다",
         _c(groups=[G123, G1234], widths=[(32, 16), (64, 32)], dropout=[0.1, 0.3]), 2),
    Spec("R8_V4", "V", "seq", "일별 입력을 순서대로 읽는 LSTM·GRU가 부스팅(V2)보다 QLIKE가 낮다",
         _c(net=["lstm", "gru"], window=[21, 63]), 3),
    Spec("R8_V5", "V", "seq", "1D-CNN(넓어지는 합성곱)이 V2보다 QLIKE가 낮다",
         _c(net=["tcn"], window=[63, 126], kw=[{"kw": {"channels": 16}}, {"kw": {"channels": 32}}]), 2),
    Spec("R8_V6", "V", "seq", "작은 트랜스포머(7일 조각)가 V2보다 QLIKE가 낮다",
         _c(net=["trans"], window=[63], kw=[{"kw": {"layers": a, "dim": b}} for a in (1, 2) for b in (16, 32)]), 4),
    Spec("R8_V7", "V", "img", "캔들차트 이미지를 본 CNN이 V2보다 QLIKE가 낮다", _c(net=["img"], window=[20, 60], step_mult=[2]), 5),
    Spec("R8_V8", "V", "ens", "예측을 평균하면(HAR + 부스팅 + 관문을 넘은 신경망) 개별 모델보다 QLIKE가 낮다"),
    Spec("R8_Q1", "Q", "boostq", "다음 21일 수익의 나쁜 쪽 분위수를 직접 맞히면 HAR 변동성으로 환산한 분위수보다 핀볼 손실이 2% 이상 낮다",
         _c(q=[0.05, 0.10], groups=[G123, G1234], depth=[2, 3], lr=[0.05], trees=[150]), 1),
    Spec("R8_P1", "P", "boostp", "부스팅이 다음 h일 SPY−SHY 초과수익을 예측해 노출을 정하면 비용만 넣은 순 샤프가 S&P 보유보다 높다",
         _c(h=[21, 63, 126], groups=[G12, G124], depth=[3], lr=[0.05], trees=[150]), 1),
    Spec("R8_P2", "P", "pos_mlp", "비중을 직접 내는 MLP를 비용·세금을 뺀 순수익 손실로 학습하면 순 샤프가 S&P 보유와 단순 추세 규칙보다 높다",
         _c(loss=["sharpe", "sortino"], tax=[False, True], groups=[G12, G124], net=["mlp"], kw=[{"kw": {"widths": (32, 16), "dropout": 0.1}}]), 6),
    Spec("R8_P3", "P", "pos_seq", "같은 손실로 LSTM이 직접 비중을 내면 P2보다 순 샤프가 높다",
         _c(loss=["sharpe", "sortino"], tax=[False, True], net=["lstm"], window=[63]), 7),
    Spec("R8_P4", "P", "pos_seq", "LSTM 위에 자기주의 1층을 얹으면 빠른 하락·반등에서 P3보다 덜 뒷북이다",
         _c(loss=["sharpe", "sortino"], tax=[False, True], net=["lstm_attn"], window=[63]), 8),
    Spec("R8_P5", "P", "slots", "8자산 칸마다 직접 포지션을 내면 그냥 든 8자산보다 연수익이 낮지 않고 최악 손실이 2%p 이상 얕다", (), 9),
]
BY_ID = {s.id: s for s in ROUND8}
N_COMBOS = sum(max(len(s.combos), 1) for s in ROUND8)          # 68
BASE_OF = {"V": ("BV0", "BV1"), "Q": ("BV0", "BV1"), "P": ("BP0",)}


# ------------------------------------------------------------------ 실현값·기준선 예측
class Frame:
    """SPY의 주 1회 시점 실현값과 기준선 예측(전부 저장된 예측과 같은 날짜 축)."""

    def __init__(self, data: W.Data):
        self.data = data
        w = data.wpos
        self.dates = data.index[w]
        s = lambda a: pd.Series(a[w], index=self.dates)  # noqa: E731
        self.logvol = s(data.label("SPY", "vol"))
        self.var = np.exp(2 * self.logvol)
        self.ret21 = s(data.label("SPY", "ret"))
        spy = pd.Series(data.close["SPY"], index=data.index)
        self.ref = F.ref_vol(spy).reindex(self.dates)
        self.bv0 = np.log(F.rv(spy, 21).clip(lower=1e-4)).reindex(self.dates)
        self.bp0 = trend_exposure(spy, pd.Series(data.close["SHY"], index=data.index), self.dates)
        aux = W.weekly_aux(data, "SPY", w)
        self.aux = {k: pd.Series(v, index=self.dates[1:]) for k, v in aux.items()}
        self.har = self._har()

    def _har(self) -> pd.Series:
        d = self.data
        c = pd.Series(d.close["SPY"])
        X = np.column_stack([np.log(F.rv(c, n).clip(lower=1e-4)).to_numpy() for n in (1, 5, 22)])
        y = d.label("SPY", "vol")
        out = pd.Series(np.nan, index=self.dates)
        for _, s, e in W.blocks(d, W.DEV_YEARS + W.VALID_YEARS, W.DATA_END):
            p = np.arange(d.vf["SPY"], s - F.H - W.EMBARGO + 1)
            if len(p) < 250:
                continue
            beta = M.har_fit(X[p], y[p])
            pp = W.weekly_in(d, s, e)
            out.loc[d.index[pp]] = M.har_predict(beta, X[pp])      # 입력이 비면 예측도 비운다
        return out

    def net(self, expo: pd.Series, tax: bool = False) -> pd.Series:
        """노출 경로의 주간 순수익(직접 포지션 손실과 같은 식, 기본은 비용만)."""
        e = expo.reindex(self.dates).ffill().fillna(1.0)
        a = {k: v.reindex(self.dates).fillna(0.0).to_numpy()[None, :] for k, v in self.aux.items()}
        nr = M.net_returns(e.to_numpy()[None, :], a["r"], a["shy"], a["lev"], a["gain"], tax)[0]
        return pd.Series(nr, index=self.dates[1:]).reindex(expo.index).dropna()

    def q_har(self, tau: float) -> pd.Series:
        return -Z_TAU[tau] * np.exp(self.har) * np.sqrt(F.H / F.ANN)


def mape_vol(real_logvol, pred_logvol) -> float:
    """변동성(연율) 예측의 평균 절대 백분율 오차: 평균(|예측 − 실제| ÷ 실제)."""
    r, p = np.exp(np.asarray(real_logvol, dtype=float)), np.exp(np.asarray(pred_logvol, dtype=float))
    ok = np.isfinite(r) & np.isfinite(p) & (r > 0)
    return float(np.mean(np.abs(p[ok] - r[ok]) / r[ok])) if ok.any() else float("nan")


def sharpe_w(x: pd.Series) -> float:
    x = x.dropna()
    return float(x.mean() / x.std() * np.sqrt(52)) if len(x) > 10 and x.std() > 0 else float("nan")


def metric_for(spec: Spec, fr: Frame, combo: dict | None = None):
    """조합 고르기 성적(낮을수록 좋음). V: QLIKE · Q: 핀볼 ÷ 같은 분위수의 HAR 핀볼 · P: −(비용만 넣은 주간 순 샤프)."""
    if spec.family == "V":
        return lambda m: qlike(fr.var.reindex(m.index), np.exp(2 * m))
    if spec.family == "Q":
        tau = combo["q"]
        return lambda m: pinball(fr.ret21.reindex(m.index), m, tau) / pinball(fr.ret21.reindex(m.index), fr.q_har(tau).reindex(m.index), tau)
    lo = (combo or {}).get("lo", E_LO)
    return lambda m: -sharpe_w(fr.net(lo + m))


def stitched(spec: Spec, frames: dict[str, pd.DataFrame], fr: Frame, period: str) -> dict:
    """블록마다 그 전 블록 성적으로 조합을 골라 이어 붙인다(조합별 잣대는 metric_for — Q는 분위수가 조합마다 다르다)."""
    by = {c["name"]: c for c in spec.combos}
    fs = {n: f for n, f in frames.items() if n in by}
    metric = lambda n, m: metric_for(spec, fr, by[n])(m)  # noqa: E731
    if period == "dev":
        return W.stitch(fs, metric, fr.data, W.DEV_YEARS, "2017-12-31")
    return W.stitch(fs, metric, fr.data, W.DEV_YEARS + W.VALID_YEARS, W.DATA_END, fixed_at=W.VALID_YEARS[0])


def to_exposure(spec: Spec, st: dict, fr: Frame, col=None) -> pd.Series:
    """이어 붙인 예측 → 주별 노출. col이 없으면 5시드 평균, 있으면 그 시드 하나."""
    p = st["preds"]
    if p.empty:
        return pd.Series(dtype=float)
    vals = p.drop(columns="_combo")
    m = vals.mean(axis=1) if col is None else vals[col]
    if spec.family == "V":
        return vol_to_exposure(m, fr.ref)
    if spec.family == "Q":
        by = {c["name"]: c for c in spec.combos}
        z = p["_combo"].map(lambda n: Z_TAU[by[n]["q"]])
        return vol_to_exposure(quantile_to_logvol(m, 1.0) - np.log(z), fr.ref)
    return (E_LO + m).clip(E_LO, E_HI)


# ------------------------------------------------------------------ 예측력 관문(2단계)
def dev_mask(fr: Frame, idx: pd.DatetimeIndex, period: str) -> pd.DatetimeIndex:
    years = tuple(y for y in W.DEV_YEARS if y >= W.FIRST_SCORED) if period == "dev" else W.VALID_YEARS
    end = "2017-12-31" if period == "dev" else W.DATA_END
    bl = W.blocks(fr.data, years, end)
    lo = fr.data.index[bl[0][1]]
    idx = idx[idx >= lo]
    return idx[W.scoring_mask(fr.data, idx, bl).to_numpy()]


def gate_pred(spec: Spec, st: dict, fr: Frame, period: str) -> dict:
    p = st["preds"]
    if p.empty:
        return {"pass": False, "why": "예측 없음"}
    vals = p.drop(columns="_combo")
    d = dev_mask(fr, vals.index, period)
    m = vals.mean(axis=1).reindex(d)
    seeds = [vals[c].reindex(d) for c in vals.columns]
    if spec.family == "V":
        base = qlike(fr.var.reindex(d), np.exp(2 * fr.har.reindex(d)))
        ql = qlike(fr.var.reindex(d), np.exp(2 * m))
        dm = diebold_mariano(qlike_each(fr.var.reindex(d), np.exp(2 * m)), qlike_each(fr.var.reindex(d), np.exp(2 * fr.har.reindex(d))))
        sq = [qlike(fr.var.reindex(d), np.exp(2 * s)) for s in seeds]
        ok = ql <= base * 0.98 and dm == dm and dm >= 1.65 and sum(x < base for x in sq) >= 4
        return {"pass": bool(ok), "metric": "QLIKE", "model": ql, "base": base, "gain": 1 - ql / base, "dm_t": dm, "seeds": sq,
                "mape": mape_vol(fr.logvol.reindex(d), m), "corr": float(np.corrcoef(fr.logvol.reindex(d).to_numpy(), m.to_numpy())[0, 1]),
                "seed_sd": float(np.std(sq)), "seeds_better": int(sum(x < base for x in sq)), "n": int(len(d))}
    if spec.family == "Q":
        by = {c["name"]: c for c in spec.combos}
        tau = p["_combo"].reindex(d).map(lambda n: by[n]["q"])
        y = fr.ret21.reindex(d)
        loss = lambda q: float(np.nanmean(np.maximum(tau * (y - q), (tau - 1) * (y - q))))  # noqa: E731
        qh = pd.Series(-tau.map(Z_TAU).to_numpy() * np.exp(fr.har.reindex(d)).to_numpy() * np.sqrt(F.H / F.ANN), index=d)
        base, pl = loss(qh), loss(m)
        sq = [loss(s) for s in seeds]
        return {"pass": bool(pl <= base * 0.98 and sum(x < base for x in sq) >= 4), "metric": "핀볼", "model": pl, "base": base, "gain": 1 - pl / base,
                "seeds": sq, "seed_sd": float(np.std(sq)), "seeds_better": int(sum(x < base for x in sq)), "n": int(len(d))}
    spy = sharpe_w(fr.net(pd.Series(1.0, index=d)))
    sh = sharpe_w(fr.net(E_LO + m))
    ss = [sharpe_w(fr.net(E_LO + s)) for s in seeds]
    years = [y for y in (W.DEV_YEARS if period == "dev" else W.VALID_YEARS) if y >= W.FIRST_SCORED]
    blocks_better = 0
    per = {}
    for y in years:
        dd = d[(d.year >= y) & (d.year < y + 2)]
        a, b = sharpe_w(fr.net(E_LO + m.reindex(dd))), sharpe_w(fr.net(pd.Series(1.0, index=dd)))
        per[y] = {"model": a, "spy": b}
        blocks_better += int(a == a and b == b and a > b)
    ok = sh > spy and sum(x > spy for x in ss) >= 4 and blocks_better >= (4 if period == "dev" else 2)
    return {"pass": bool(ok), "metric": "순 샤프(비용만)", "model": sh, "base": spy, "gain": sh - spy, "seeds": ss, "seed_sd": float(np.std(ss)),
            "seeds_better": int(sum(x > spy for x in ss)), "blocks_better": blocks_better, "blocks": per, "n": int(len(d))}


def slots_gate(fr: Frame, fs: dict[str, pd.DataFrame], period: str) -> dict:
    """R8_P5의 예측력 관문: 8칸의 주간 순수익(비용만) 평균의 샤프가 S&P 보유보다 높은가(5시드 평균·시드 4/5·블록)."""
    d = dev_mask(fr, next(iter(fs.values())).index, period)
    data = fr.data

    def port(col) -> pd.Series:
        nets = []
        for k, f in fs.items():
            a = k.split("|")[-1]
            z = (f.mean(axis=1) if col is None else f[col]).reindex(fr.dates).ffill().fillna(1.0).to_numpy()[None, :]
            x = {kk: np.nan_to_num(v, nan=0.0)[None, :] for kk, v in W.weekly_aux(data, a, data.wpos).items()}
            pad = lambda v: np.concatenate([np.zeros((1, 1)), v], axis=1)  # noqa: E731
            nets.append(M.net_returns(z, pad(x["r"]), pad(x["shy"]), pad(x["lev"]), pad(x["gain"]), False)[0])
        return pd.Series(np.mean(nets, axis=0), index=fr.dates[1:]).reindex(d).dropna()

    cols = list(next(iter(fs.values())).columns)
    spy = sharpe_w(fr.net(pd.Series(1.0, index=d)))
    sh, ss = sharpe_w(port(None)), [sharpe_w(port(c)) for c in cols]
    years = [y for y in (W.DEV_YEARS if period == "dev" else W.VALID_YEARS) if y >= W.FIRST_SCORED]
    m = port(None)
    better = sum(1 for y in years if sharpe_w(m[(m.index.year >= y) & (m.index.year < y + 2)]) > sharpe_w(fr.net(pd.Series(1.0, index=d[(d.year >= y) & (d.year < y + 2)]))))
    ok = sh > spy and sum(x > spy for x in ss) >= 4 and better >= (4 if period == "dev" else 2)
    return {"pass": bool(ok), "metric": "순 샤프(비용만)", "model": sh, "base": spy, "gain": sh - spy, "seeds": ss, "seed_sd": float(np.std(ss)),
            "seeds_better": int(sum(x > spy for x in ss)), "blocks_better": int(better), "n": int(len(d))}


# ------------------------------------------------------------------ 백테스트
class Bench:
    """같은 조건(비용 배수·세율)의 S&P 보유를 한 번만 돌려 재사용."""

    def __init__(self, px, fx, period, div):
        self.px, self.fx, self.div = px, fx, div
        self.start, self.end = DEFAULT_SPLITS.period(period)
        idx = px.index[(px.index >= pd.Timestamp(self.start)) & (px.index <= pd.Timestamp(self.end))]
        self.safe = safe_krw(px, fx, idx)
        self._spy = {}

    def costs(self, k: float, tax: bool) -> Costs:
        c = Costs().scaled(k)
        return c if tax else replace(c, tax_rate=0.0)

    def run(self, strat, k: float = 1.0, tax: bool = True, krw=frozenset()):
        return run_backtest(self.px, self.fx, strat, self.start, self.end, capital_krw=CAPITAL, rebalance="W", costs=self.costs(k, tax),
                            div_yield=self.div, krw_assets=krw)

    def spy(self, k: float, tax: bool):
        if (k, tax) not in self._spy:
            self._spy[(k, tax)] = self.run(BuyAndHold("SPY"), k, tax)
        return self._spy[(k, tax)]

    def measure(self, make, k: float = 1.0, tax: bool = True, krw=frozenset()) -> dict:
        strat = make()
        res = self.run(strat, k, tax, krw)
        m = _measure(res, self.spy(k, tax), self.safe, self.fx)
        path = getattr(strat, "path", None)
        if path:
            e = pd.Series([v for _, v in path], index=[d for d, _ in path])
            yrs = max((res.liq_nav.index[-1] - res.liq_nav.index[0]).days / 365.25, 1e-9)
            m["moves_per_year"], m["turn_per_year"] = len(e) / yrs, float(e.diff().abs().sum() / yrs)
        w = res.weights if res.weights is not None else pd.DataFrame()
        m["_expo"] = (w.get("SPY", 0) + 2 * w.get("SSO", 0)) if len(w) else pd.Series(dtype=float)
        return m


def windows_ok(liq: pd.Series, spy: pd.Series) -> dict:
    out = {}
    for a, z in WINDOWS7:
        s, b = liq.loc[f"{a}-01-01":f"{z}-12-31"], spy.loc[f"{a}-01-01":f"{z}-12-31"]
        if len(s) > 250:
            out[f"{a}-{z}"] = {"s": cagr(s), "spy": cagr(b)}
    return out


def rule1(m1: dict, m2: dict | None = None) -> bool:
    ok = m1["liq_cagr"] >= m1["bench_liq_cagr"] - 0.005
    return bool(ok and (m2 is None or m2["liq_cagr"] >= m2["bench_liq_cagr"] - 0.005))


def rule2(m: dict) -> bool:
    return bool(m["mdd"] - m["bench_mdd"] >= 0.03 and m["mdd_usd"] - m["bench_mdd_usd"] >= 0.05)


def rule3(win: dict) -> bool:
    near = [k for k, v in win.items() if v["s"] >= v["spy"] - 0.01]
    return len(near) >= 3 and any(k in ("2010-2016", "2011-2017") for k in near)


def score8(m: dict) -> float:
    return float((m["liq_cagr"] - m["bench_liq_cagr"]) + 0.5 * (m["mdd"] - m["bench_mdd"]))


def episodes(m: dict, liq: pd.Series, spy: pd.Series, eps: dict) -> dict:
    """하락마다: 전략·S&P가 빠진 정도, 하락 동안 평균 노출, 그 뒤 반등 3개월(63거래일) 평균 노출·수익 — 뒷북인지 본다."""
    out, ex = {}, m.get("_expo", pd.Series(dtype=float))
    for name, (a, z) in eps.items():
        after = liq.loc[z:].iloc[:64]
        out[name] = {"s": drawdown_in(liq, a, z), "spy": drawdown_in(spy, a, z),
                     "expo_in": float(ex.loc[a:z].mean()) if len(ex) else None, "expo_after": float(ex.loc[z:].iloc[:64].mean()) if len(ex) else None,
                     "after_s": float(after.iloc[-1] / after.iloc[0] - 1) if len(after) > 1 else None,
                     "after_spy": float(spy.loc[z:].iloc[:64].iloc[-1] / spy.loc[z:].iloc[0] - 1) if len(spy.loc[z:]) > 1 else None}
    return out


# ------------------------------------------------------------------ 집계(학습 없음 — 저장된 예측으로만)
def data_gate(data: W.Data) -> dict:
    """0단계: SPY ≤ 1994-01, VIX ≤ 1993-01, 풀 25개 중 20개 이상이 시가·고가·저가·거래량 결측 5% 미만."""
    first = lambda a: (str(data.index[np.flatnonzero(np.isfinite(a))[0]].date()) if np.isfinite(a).any() else None)  # noqa: E731
    spy0 = first(data.close.get("SPY", np.array([np.nan])))
    vix = data.macro.get("VIXCLS")
    vix0 = first(vix.to_numpy(dtype=float)) if vix is not None else None
    good = []
    for t in F.POOL:
        o = data.ohlcv.get(t)
        if o is None:
            continue
        live = o["c"].notna()
        if live.sum() and all(o.loc[live, c].isna().mean() < 0.05 for c in ("o", "h", "l", "v")):
            good.append(t)
    ok_core = bool(spy0 and spy0 <= "1994-01-31" and vix0 and vix0 <= "1993-01-31")
    return {"pass": ok_core, "spy_first": spy0, "vix_first": vix0, "ohlcv_ok": len(good), "g3_ok": len(good) >= 20,
            "missing": [t for t in F.POOL if t not in data.ohlcv], "why": "" if ok_core else "SPY·VIX 시작일이 모자람"}


def aggregate(data: W.Data, store, px: pd.DataFrame, fx: pd.Series, *, period: str, div, sso_ok: bool, n_trials: int = N_TRIALS8,
              only: set[str] | None = None, log=print) -> dict:
    """저장된 예측으로 V8 평균·관문·백테스트·자격을 계산한다. 예측 코드 버전·자료 날짜가 섞여 있으면 멈춘다."""
    fr = Frame(data)
    B = Bench(px, fx, period, div)
    version, data_date = W.pred_version(), str(data.index[-1].date())
    cap = E_HI if sso_ok else 1.0
    rows, stitches, mixed = [], {}, []

    def expo_rule(name, expo, **kw):
        return lambda: Exposure(name, expo, sso_ok=sso_ok, **{"cap": cap, **kw})

    def backtests(name, expo, make=None, krw=frozenset()) -> dict:
        mk = make or (lambda **kw: expo_rule(name, expo, **kw)())
        bt = {"c0t0": B.measure(lambda: mk(), 0.0, False, krw), "c1t0": B.measure(lambda: mk(), 1.0, False, krw),
              "c1t1": B.measure(lambda: mk(), 1.0, True, krw), "c2t1": B.measure(lambda: mk(), 2.0, True, krw)}
        if make is None:
            bt["cap1"] = B.measure(lambda: mk(cap=1.0), 1.0, True, krw)
            if period == "valid" and "KRWCASH" in px.columns:      # 올린 것의 '대피처 원화 현금'판(보고)
                bt["krw"] = B.measure(lambda: mk(shelter="KRWCASH"), 1.0, True, frozenset({"KRWCASH"}))
        return bt

    def finish(row, bt, liq_key="c1t1"):
        m = bt[liq_key]
        row["bt"] = bt
        row["windows7"] = windows_ok(m["_liq"], B.spy(1.0, True).liq_nav) if period == "dev" else {}
        row["episodes"] = episodes(m, m["_liq"], B.spy(1.0, True).liq_nav, DEV_EPISODES if period == "dev" else VALID_DRAWDOWNS)
        row["score"] = score8(m)
        row["stage3"] = bool(bt["c1t0"]["liq_cagr"] >= bt["c1t0"]["bench_liq_cagr"] and bt["c1t0"]["mdd"] > bt["c1t0"]["bench_mdd"]
                             and bt["c1t0"]["mdd_usd"] > bt["c1t0"]["bench_mdd_usd"])
        return row

    # --- 기준선(예측은 여기서 계산: 결정적, 학습 없음에 가깝다)
    d_all = fr.dates[(fr.dates >= pd.Timestamp(B.start) - pd.Timedelta(days=10)) & (fr.dates <= pd.Timestamp(B.end))]
    base_expo = {"BV0": vol_to_exposure(fr.bv0.reindex(d_all), fr.ref), "BV1": vol_to_exposure(fr.har.reindex(d_all), fr.ref),
                 "BP0": fr.bp0.reindex(d_all), "BVX": vol_to_exposure(fr.logvol.reindex(d_all), fr.ref)}
    for bid, expo in base_expo.items():
        t0 = time.time()
        row = {"id": bid, "family": "P" if bid == "BP0" else "V", "kind": "rule", "benchmark": True, "oracle": bid == "BVX",
               "hypothesis": {"BV0": "지난 21일 변동성을 그대로 예측으로", "BV1": "HAR(강한 기준선)", "BP0": "단순 추세 규칙(252일)",
                              "BVX": "신탁 상한 — 실제 미래 변동성을 안다고 침(누수, 보고 전용)"}[bid]}
        if bid in ("BV0", "BV1"):
            d = dev_mask(fr, d_all, period)
            p = (fr.bv0 if bid == "BV0" else fr.har).reindex(d)
            row["pred"] = {"metric": "QLIKE", "model": qlike(fr.var.reindex(d), np.exp(2 * p)), "n": int(len(d)),
                           "mape": mape_vol(fr.logvol.reindex(d), p), "corr": float(np.corrcoef(fr.logvol.reindex(d).to_numpy(), p.to_numpy())[0, 1])}
        finish(row, backtests(bid, expo))
        rows.append(row)
        log(f"{bid}: 청산 {row['bt']['c1t1']['liq_cagr'] * 100:+.2f}% (S&P {row['bt']['c1t1']['bench_liq_cagr'] * 100:+.2f}%), 세금 0 "
            f"{row['bt']['c1t0']['liq_cagr'] * 100:+.2f}%, 최악 {row['bt']['c1t1']['mdd'] * 100:.0f}% ({time.time() - t0:.0f}초)")
    by = {r["id"]: r for r in rows}
    bvx = by["BVX"]["bt"]["c1t0"]
    gate1 = {"pass": bool(bvx["liq_cagr"] >= bvx["bench_liq_cagr"] - 0.005 and rule2(bvx)), "cagr": bvx["liq_cagr"], "spy": bvx["bench_liq_cagr"],
             "mdd": bvx["mdd"], "spy_mdd": bvx["bench_mdd"], "mdd_usd": bvx["mdd_usd"], "spy_mdd_usd": bvx["bench_mdd_usd"]}
    log(f"1단계 구조 관문(BVX): {'통과' if gate1['pass'] else '미달'} — {gate1}")

    # --- 실험
    nn_pass_frames = []
    for spec in ROUND8:
        if only and spec.id not in only:
            continue
        row = {"id": spec.id, "family": spec.family, "kind": spec.kind, "benchmark": False, "oracle": False, "hypothesis": spec.hypothesis,
               "combos": len(spec.combos)}
        t0 = time.time()
        try:
            if spec.kind == "ens":
                comps = [("BV1", pd.DataFrame({i: fr.har for i in W.SEEDS}))] + [(i, s["preds"].drop(columns="_combo")) for i, s in stitches.items()
                                                                                if i == "R8_V2" or i in nn_pass_frames]
                if len(comps) < 2:
                    raise ValueError("평균할 재료(V2)가 없다")
                idx = comps[1][1].index
                avg = sum(c.reindex(idx) for _, c in comps) / len(comps)
                st = {"preds": avg.assign(_combo="avg"), "chosen": {"all": "+".join(i for i, _ in comps)}, "scores": {}}
                row["members"] = [i for i, _ in comps]
            elif spec.kind == "slots":
                df = store.get(spec.id)
                df = df[df["date"] >= pd.Timestamp(B.start) - pd.Timedelta(days=10)] if len(df) else df
                fs = W.frames(df) if len(df) else {}
                if not fs:
                    raise ValueError("예측 없음(학습 전)")
                if ((df["code_version"] != version) | (df["data_date"] != data_date)).any():
                    mixed.append(spec.id)
                    raise ValueError("예측 코드 버전·자료 날짜가 섞임 — 다시 학습 필요")
                expo = pd.DataFrame({k.split("|")[-1]: v.mean(axis=1) for k, v in fs.items()})
                row["pred"] = slots_gate(fr, fs, period)
                bm0 = next(b for b in BENCH7 if b.id == "BM0")
                bt = backtests(spec.id, None, make=lambda **kw: Slots8(spec.id, expo))
                finish(row, bt)
                row["bm0"] = {k: B.measure(bm0.make, 1.0, True)[k] for k in ("liq_cagr", "mdd", "mdd_usd")}
                row["gate2"] = row["pred"]["pass"]
                row["vs_bm0"] = bool(row["bt"]["c1t1"]["liq_cagr"] >= row["bm0"]["liq_cagr"] and row["bt"]["c1t1"]["mdd"] - row["bm0"]["mdd"] >= 0.02)
                rows.append(row)
                continue
            else:
                df = store.get(spec.id)
                if not len(df):
                    raise ValueError("예측 없음(학습 전)")
                bad = df[(df["code_version"] != version) | (df["data_date"] != data_date)]
                if len(bad):
                    mixed.append(spec.id)
                    raise ValueError(f"예측 코드 버전·자료 날짜가 섞임({len(bad)}줄) — 다시 학습 필요")
                fs = W.frames(df)
                need = {c["name"] for c in spec.combos}
                if need - set(fs):
                    raise ValueError(f"조합 {len(need - set(fs))}개 미완료")
                row["notes"] = sorted({n for n in df["note"].dropna().unique() if n})
                st = stitched(spec, fs, fr, period)
            stitches[spec.id] = st
            row["chosen"], row["combo_scores"] = st["chosen"], st["scores"]
            row["pred"] = gate_pred(spec, st, fr, period)
            row["gate2"] = row["pred"]["pass"]
            if spec.nn and spec.family == "V" and row["gate2"]:
                nn_pass_frames.append(spec.id)
            expo = to_exposure(spec, st, fr)
            finish(row, backtests(spec.id, expo))
            row["_st"] = st
            log(f"{spec.id}: {row['pred'].get('metric')} {row['pred'].get('model'):.4f} (기준 {row['pred'].get('base'):.4f}) 관문 {'통과' if row['gate2'] else '미달'} · "
                f"청산 {row['bt']['c1t1']['liq_cagr'] * 100:+.2f}% 세금 0 {row['bt']['c1t0']['liq_cagr'] * 100:+.2f}% 최악 {row['bt']['c1t1']['mdd'] * 100:.0f}% "
                f"({time.time() - t0:.0f}초)")
        except Exception as ex:  # noqa: BLE001
            row["error"] = f"{type(ex).__name__}: {ex}"
            log(f"{spec.id}: {row['error']}")
        rows.append(row)
    by = {r["id"]: r for r in rows}

    # --- 4단계 자격(개발) — 2·3단계를 넘은 것만 시드별·이웃 백테스트를 돈다
    if period == "dev":
        for r in rows:
            if "error" in r or r["oracle"]:
                continue
            closed = None
            if not r["benchmark"]:
                if r["family"] in ("V", "Q") and not gate1["pass"]:
                    closed = "1단계(구조 관문)"
                elif not r.get("gate2"):
                    closed = "2단계(예측력)"
            if closed is None and not r["stage3"]:
                closed = "3단계(세금 0)"
            r["closed_at"] = closed
            m1, m2 = r["bt"]["c1t1"], r["bt"]["c2t1"]
            e = {"1": rule1(m1, m2), "2": rule2(m1), "3": rule3(r["windows7"])}
            if r["benchmark"]:
                e.update({"4": True, "5": True, "6": True})
            elif closed is None:
                spec, st = BY_ID[r["id"]], r.get("_st")
                if spec.kind == "slots" or st is None:
                    e.update({"4": None, "5": None, "6": None})
                else:
                    cols = [c for c in st["preds"].columns if c != "_combo"]
                    seeds_ok = [rule1(B.measure(expo_rule(r["id"], to_exposure(spec, st, fr, c)))) for c in cols]
                    e["4"], r["seed_rule1"] = sum(seeds_ok) >= 4, seeds_ok
                    e["5"] = all(r["score"] > by[b]["score"] for b in BASE_OF[r["family"]] if b in by)
                    if len(spec.combos) > 1:
                        fs = W.frames(store.get(spec.id))
                        neigh = []
                        for c in spec.combos:
                            one = {"preds": fs[c["name"]].loc[st["preds"].index[0]:st["preds"].index[-1]].assign(_combo=c["name"])}
                            neigh.append(rule1(B.measure(expo_rule(r["id"], to_exposure(spec, one, fr)))))
                        e["6"], r["neighbors_rule1"] = sum(neigh) > len(neigh) / 2, neigh
                    else:
                        e["6"] = None
            r["elig"] = e
            r["fails"] = [k for k, v in e.items() if v is False]
            r["eligible"] = closed is None and all(v is not False for v in e.values()) and all(k in e for k in ("4", "5", "6"))
    else:
        for r in rows:
            if "error" in r or r["oracle"]:
                continue
            r["passes"] = pass_rules(r, by, fr, period)

    # --- 잔여 수익(같은 묶음 기준선 규칙까지 넣어 회귀)과 DSR
    srs = [r["bt"]["c1t1"]["alpha_sharpe_daily"] for r in rows if "bt" in r] + [r["bt"]["cap1"]["alpha_sharpe_daily"] for r in rows
                                                                               if "bt" in r and "cap1" in r["bt"]]
    srs = [x for x in srs if x == x]
    T = len(B.spy(1.0, True).liq_nav)
    var = max(float(np.var(srs, ddof=1)) if len(srs) >= 2 else 0.0, 1.0 / T)
    for r in rows:
        if "bt" not in r:
            continue
        m = r["bt"]["c1t1"]
        r["dsr_alpha"] = deflated_sharpe_alpha(m["_resid"], n_trials, var)
        base = by.get(BASE_OF[r["family"]][-1])
        if base is not None and not r["benchmark"] and "bt" in base:
            a = beta_adjusted_alpha(m["_liq"], base["bt"]["c1t1"]["_liq"], B.safe)
            r["alpha_vs_base"], r["alpha_vs_base_t"] = a["alpha"], a["t"]
        r["bvx_gap"] = r["score"] - by["BVX"]["score"]
        if "passes" in r:
            r["passes"]["7"] = bool(m.get("alpha", 0) > 0 and r["dsr_alpha"] == r["dsr_alpha"] and r["dsr_alpha"] >= 0.95)
            r["verdict"] = verdict(r["passes"])
    promote = promotion(rows, by) if period == "dev" else None
    return {"rows": rows, "gate1": gate1, "promote": promote, "mixed": mixed, "n_trials": n_trials, "trial_var": var, "pred_version": version,
            "data_date": data_date, "sso_ok": sso_ok}


def p5_spec(data: W.Data, store, fr: Frame) -> Spec:
    """R8_P5: P2~P4 가운데 안쪽 검증 1위(2016년 블록을 고를 때의 성적)의 구조·손실 그대로, 노출 범위만 0~1로 8자산에."""
    best = None
    for sid in ("R8_P2", "R8_P3", "R8_P4"):
        spec = BY_ID[sid]
        df = store.get(sid)
        if not len(df):
            continue
        sc = stitched(spec, W.frames(df), fr, "dev")["scores"].get(W.DEV_YEARS[-1], {})
        for n, v in sc.items():
            if v == v and (best is None or v < best[0]):
                best = (v, spec, n)
    if best is None:
        raise ValueError("R8_P5는 R8_P2~P4 예측이 저장된 뒤에 돌린다")
    _, spec, name = best
    combo = dict(next(c for c in spec.combos if c["name"] == name), lo=0.0)
    combo["name"] = f"p5:{spec.id}:{name}"
    return replace(BY_ID["R8_P5"], kind=spec.kind, combos=(combo,))


def ablate(spec: Spec, combo_name: str, data: W.Data, fr: Frame, log=print) -> dict:
    """빼기 실험(보고용): 고른 조합에서 입력 묶음을 하나씩 빼고 다시 학습해 예측 성적이 얼마나 나빠지는지."""
    combo = next(c for c in spec.combos if c["name"] == combo_name)
    groups = combo.get("groups")
    if not groups or len(groups) < 2:
        return {"note": "입력 묶음이 하나뿐이거나 순서 입력 — 빼기 실험 없음"}
    out = {}
    for g in (None,) + tuple(groups):
        c2 = dict(combo, groups=tuple(x for x in groups if x != g), name=f"ab:{g}")
        sp = replace(spec, id=f"{spec.id}_ab", combos=(c2,))
        st = W.MemStore()
        W.train_exp(sp, data, st, W.DEV_YEARS, "2017-12-31", version="ab", limit_s=1e9, log=lambda s: None)
        res = gate_pred(sp, stitched(sp, W.frames(st.get(sp.id)), fr, "dev"), fr, "dev")
        out["전체" if g is None else f"{g} 빼면"] = res.get("model")
        log(f"빼기 실험 {spec.id} {g}: {res.get('model')}")
    return out


def promotion(rows: list[dict], by: dict) -> dict:
    """올리기: V·Q 묶음에서 1위 하나, P 묶음에서 1위 하나. 기준선 규칙이 1~3번을 넘고 모델이 5번을 못 넘으면 기준선을 대신.
    점수 차이 0.2 미만이면 단순한 쪽(규칙 < 선형 < 부스팅 < 신경망)."""
    out = {}
    for fam, name in ((("V", "Q"), "VQ"), (("P",), "P")):
        cands = [r for r in rows if not r.get("oracle") and "elig" in r and r["family"] in fam and r.get("eligible") and not r["benchmark"]]
        bases = [r for r in rows if r["benchmark"] and not r["oracle"] and r["family"] in fam and r.get("closed_at") is None
                 and all(r["elig"].get(k) for k in ("1", "2", "3"))]
        pool = cands + (bases if not cands else [])
        if not pool:
            out[name] = None
            continue
        top = max(pool, key=lambda r: r["score"])
        near = [r for r in pool if top["score"] - r["score"] < 0.002]      # 점수는 소수(0.2%p = 0.002)
        best = min(near, key=lambda r: (ORDER.get(r["kind"], 3), -r["score"]))
        out[name] = best["id"]
    return out


def pass_rules(r: dict, by: dict, fr: Frame, period: str) -> dict:
    """검증 통과 기준 1~7(계획 그대로)."""
    m1, m2 = r["bt"]["c1t1"], r["bt"]["c2t1"]
    eps = r["episodes"]
    less = sum(1 for v in eps.values() if v["s"] - v["spy"] >= 0.02)
    p = {"1": bool(m1["liq_cagr"] >= m1["bench_liq_cagr"] - 0.005 and m2["liq_cagr"] >= m2["bench_liq_cagr"] - 0.01), "2": rule2(m1),
         "3": less >= 2, "4": bool(m1.get("up_capture", 0) >= 0.90 and m1.get("down_capture", 9) <= 0.90
                                    and m1.get("up_capture", 0) - m1.get("down_capture", 9) >= 0.10)}
    base = by.get(BASE_OF[r["family"]][-1])
    p["5"] = bool(base is None or r["benchmark"] or (m1["liq_cagr"] >= base["bt"]["c1t1"]["liq_cagr"] and m1["mdd"] > base["bt"]["c1t1"]["mdd"]))
    p["6"] = True if r["benchmark"] else bool((r.get("pred") or {}).get("model", np.inf) < (r.get("pred") or {}).get("base", -np.inf)) \
        if r["family"] in ("V", "Q") else bool((r.get("pred") or {}).get("seeds_better", 0) >= 4)
    p["7"] = None      # 알파·DSR은 집계 끝에서 채운다(table8)
    return p


def verdict(p: dict) -> str:
    if not all(p.get(k) for k in ("1", "2", "3")):
        return "탈락"
    if all(p.get(k) for k in ("1", "2", "3", "4", "5")):
        return "후보" if p.get("6") and p.get("7") else "보류"
    return "보류(4·5 미달)"


def strip(res: dict) -> dict:
    for r in res["rows"]:
        r.pop("_st", None)
        for m in (r.get("bt") or {}).values():
            for k in [k for k in m if k.startswith("_")]:
                m.pop(k)
    return res


def daily_frames(res: dict) -> dict[str, pd.DataFrame]:
    """실험별 일별 평가액·노출(판정 #96 지적: 결과 묶음에 넣는다). strip 전에 부른다."""
    out = {}
    for r in res["rows"]:
        m = (r.get("bt") or {}).get("c1t1")
        if m and "_liq" in m:
            out[r["id"]] = pd.DataFrame({"liq_krw": m["_liq"], "exposure": m["_expo"].reindex(m["_liq"].index)})
    return out


def _pct(v, d=2, sign=True) -> str:
    return "—" if v is None or v != v else f"{v * 100:{'+' if sign else ''}.{d}f}%"


def table8(res: dict, period: str, plan: int, gate0: dict, extra: dict) -> str:
    rows = [r for r in res["rows"]]
    L = [f"# 실험실 8차 — {'개발 2004~2017' if period == 'dev' else '검증 2018~2022'} (Fable 설계 #{plan})", "",
         f"1억·비용 1배, 청산 기준(그날 다 팔고 세금 낸 뒤)·원화. 누적 시도 {res['n_trials']}. {NOTE}", "",
         f"- 0단계 자료 관문: {'통과' if gate0['pass'] else '미달'} (SPY {gate0['spy_first']}, VIX {gate0['vix_first']}, 고저·거래량 온전한 풀 {gate0['ohlcv_ok']}/25)",
         f"- 1단계 구조 관문(BVX, 세금 0·비용만): {'통과' if res['gate1']['pass'] else '미달'} — 완벽히 맞힌 경우 연 {_pct(res['gate1']['cagr'])} "
         f"(S&P {_pct(res['gate1']['spy'])}), 최악 {_pct(res['gate1']['mdd'], 0)} (S&P {_pct(res['gate1']['spy_mdd'], 0)})",
         f"- SSO: {'사용' if res['sso_ok'] else '검산 미확인 → 상한 1.0'} · 예측 코드 버전 {res['pred_version']} · 자료 끝 {res['data_date']}", ""]
    L += ["## 예측력(2단계)", "", "| 실험 | 잣대 | 모델 | 기준 | 나아진 정도 | DM t | 시드(기준보다 나음) | 시드 흩어짐 | 관문 | MAPE | 상관 |", "|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        p = r.get("pred") or {}
        if "error" in r:
            L.append(f"| {r['id']} | — | — | — | — | — | — | — | {r['error']} |")
        elif p.get("metric") and "model" in p:
            g = p.get("gain")
            L.append(f"| {r['id']} | {p['metric']} | {p['model']:.4f} | {p.get('base', float('nan')):.4f} | "
                     f"{'—' if g is None else (_pct(g, 1) if p['metric'] != '순 샤프(비용만)' else f'{g:+.2f}')} | "
                     f"{'—' if p.get('dm_t') is None else format(p['dm_t'], '.2f')} | {p.get('seeds_better', '—')}/5 | "
                     f"{'—' if p.get('seed_sd') is None else format(p['seed_sd'], '.4f')} | {'통과' if p.get('pass') else ('—' if r['benchmark'] else '미달')} | "
                     f"{'—' if p.get('mape') is None else _pct(p['mape'], 1, False)} | {'—' if p.get('corr') is None else format(p['corr'], '.2f')} |")
    L += ["", "## 수익 분해와 자격" if period == "dev" else "## 수익 분해와 통과", "",
          "| 실험 | 비용 0·세금 0 | 비용만 | 비용 + 세금 | S&P(같은 조건) | 최악 원화/달러 | S&P 최악 | 상한 1.0 | 연 매매 | 어디서 닫혔나 | 못 넘은 번호 |",
          "|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        if "bt" not in r:
            continue
        b = r["bt"]
        m = b["c1t1"]
        tail = "보고 전용" if r["oracle"] else (r.get("closed_at") or ("자격 충족" if r.get("eligible") else "4단계(자격) 미달")) if period == "dev" else verdict(r.get("passes", {}))
        fails = ",".join(r.get("fails", [])) if period == "dev" else ",".join(k for k, v in (r.get("passes") or {}).items() if v is False)
        L.append(f"| {r['id']}{' (보고)' if r['oracle'] else ''} | {_pct(b['c0t0']['liq_cagr'])} | {_pct(b['c1t0']['liq_cagr'])} | {_pct(m['liq_cagr'])} | "
                 f"{_pct(b['c0t0']['bench_liq_cagr'])} / {_pct(b['c1t0']['bench_liq_cagr'])} / {_pct(m['bench_liq_cagr'])} | "
                 f"{_pct(m['mdd'], 0)} / {_pct(m['mdd_usd'], 0)} | {_pct(m['bench_mdd'], 0)} / {_pct(m['bench_mdd_usd'], 0)} | "
                 f"{_pct(b['cap1']['liq_cagr']) if 'cap1' in b else '—'} | {m.get('moves_per_year', float('nan')):.1f} | {tail} | {fails or '—'} |")
    L += ["", "## 하락 때 노출(뒷북인지)", "", "| 실험 | " + " | ".join(next((list(r["episodes"]) for r in rows if "episodes" in r), [])) + " |",
          "|---|" + "---|" * len(next((list(r["episodes"]) for r in rows if "episodes" in r), []))]
    for r in rows:
        if "episodes" in r:
            L.append(f"| {r['id']} | " + " | ".join(f"{_pct(v['s'], 0)} (S&P {_pct(v['spy'], 0)}), 노출 {v['expo_in']:.2f} → 반등 때 {v['expo_after']:.2f}"
                                                   if v.get("expo_in") is not None and v.get("expo_after") is not None else "—" for v in r["episodes"].values()) + " |")
    if res.get("promote") is not None:
        L += ["", f"## 검증으로 올리기: V·Q 묶음 → {res['promote'].get('VQ') or '없음'} · P 묶음 → {res['promote'].get('P') or '없음'}"]
    L += ["", "## 그 밖", ""] + [f"- {k}: {v}" for k, v in extra.items()]
    return "\n".join(L) + "\n"
