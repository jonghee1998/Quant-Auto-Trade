"""한국 종목 순위 실험의 엔진: 월말마다 종목에 점수를 매기고 상위 N개를 같은 비중으로 들고 간다(롱 온리, 주문 코드 없음).

- 걸어가기: t월 말의 모델은 '라벨이 이미 끝난 달'(t−2월 말까지)로만 학습한다. retrain 달마다 다시 맞춘다.
- 체결: 월말 신호 → 다음 거래일 종가. 비용: 수수료·슬리피지(양쪽) + 매도 거래세. 일반 개인의 국내 주식 양도세는 0으로 둔다(사람 확인 필요).
- 성적: 달별 순위 상관(IC), 상위−하위 수익 차, 상위 N 바구니의 수익·최악 손실·회전율.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from . import panel as P

FEE, SLIP, SELL_TAX = 0.00015, 0.0015, 0.0020      # 편도 수수료 0.015%, 편도 슬리피지 0.15%, 매도 거래세 0.20%
GROUPS = {"P": ("p_",), "F": ("f_",), "S": ("s_", "sec_"), "M": ("m_",)}


@dataclass
class Dataset:
    dates: list[pd.Timestamp] = field(default_factory=list)       # 신호일(월말)
    X: dict = field(default_factory=dict)                         # 날짜 → 특성(순위 0~1, sector 글자 열)
    y: dict = field(default_factory=dict)                         # 날짜 → 다음 달 수익(체결 기준). 아직 안 끝났으면 없음
    raw: dict = field(default_factory=dict)                       # 날짜 → 순위 전 원값(진단용)


def build(p: P.Panel, fund: pd.DataFrame, corp: pd.DataFrame, macro: pd.DataFrame | None, *, start: str, min_mcap: float, min_value: float,
          gone_loss: float = 0.0, log=print) -> Dataset:
    ds, me = Dataset(), p.month_ends()
    me = me[me >= pd.Timestamp(start)]
    for k, t in enumerate(me):
        codes = P.universe(p, t, min_mcap=min_mcap, min_value=min_value)
        if len(codes) < 50:
            continue
        f = pd.concat([P.price_features(p, t, codes), P.fund_features(p, fund, t, codes)], axis=1)
        f = P.add_sector(f, P.sector_of(corp, codes))
        X = P.rank01(f)
        if macro is not None and len(macro):
            m = macro.loc[:t].iloc[-1] if len(macro.loc[:t]) else None
            if m is not None:
                for c, v in m.items():
                    X[f"m_{c}"] = float(v) if np.isfinite(v) else 0.0
        ds.dates.append(t); ds.X[t] = X; ds.raw[t] = f
        if k + 1 < len(me):
            ds.y[t] = P.forward_return(p, t, me[k + 1], codes, gone_loss)
    log(f"자료: 신호일 {len(ds.dates)}개({ds.dates[0].date()} ~ {ds.dates[-1].date()}), 후보 종목 수 중앙값 {int(np.median([len(ds.X[t]) for t in ds.dates]))}")
    return ds


def cols_of(X: pd.DataFrame, groups: tuple[str, ...]) -> list[str]:
    pre = tuple(x for g in groups for x in GROUPS[g])
    return [c for c in X.columns if c.startswith(pre)]


def target(y: pd.Series) -> pd.Series:
    """학습 목표: 그달 후보 안에서의 수익 순위(0~1). 시장 전체 등락은 지워진다."""
    return y.rank(pct=True)


# ------------------------------------------------------------------ 점수 매기기
def rule_score(X: pd.DataFrame, spec: dict) -> pd.Series:
    """규칙: 고른 특성의 순위를 부호와 함께 평균(모델 없음). spec = {열: +1 또는 −1}."""
    return sum(sgn * X[c] for c, sgn in spec.items() if c in X) / max(len(spec), 1)


def fit_model(kind: str, Xtr: pd.DataFrame, ytr: pd.Series, t_idx: np.ndarray, cfg: dict, seed: int):
    from quant.forecast import models8 as M
    cols = list(Xtr.columns)
    A = Xtr.to_numpy(dtype=np.float32)
    if kind == "ridge":
        m = M.ridge(cfg.get("alpha", 10.0)).fit(A, ytr.to_numpy())
        return lambda X: m.predict(X[cols].to_numpy(dtype=np.float32))
    if kind == "boost":
        m = M.boost(cfg.get("depth", 3), cfg.get("lr", 0.05), cfg.get("trees", 200), seed).fit(A, ytr.to_numpy())
        return lambda X: m.predict(X[cols].to_numpy(dtype=np.float32))
    if kind == "mlp":
        f = M.train_reg("mlp", {"widths": cfg.get("widths", (32, 16)), "dropout": cfg.get("dropout", 0.1)}, A, ytr.to_numpy(dtype=float), t_idx, seed,
                        epochs=cfg.get("epochs", 12))
        return lambda X: f(X[cols].to_numpy(dtype=np.float32))
    raise ValueError(kind)


def walk(ds: Dataset, exp: dict, *, first: str, seeds: tuple[int, ...] = (0, 1, 2), log=print) -> pd.DataFrame:
    """달마다 점수를 낸다 → (date, code, score, fwd). exp: kind(rule/ridge/boost/mlp), groups, cfg, retrain(달), window(달, 없으면 늘려 가며)."""
    kind, out, model, since = exp["kind"], [], None, 10 ** 9
    for k, t in enumerate(ds.dates):
        if t < pd.Timestamp(first):
            continue
        X = ds.X[t]
        if kind == "rule":
            s = rule_score(X, exp["spec"])
        else:
            if model is None or since >= exp.get("retrain", 6):
                tr = [d for d in ds.dates[:max(k - 1, 0)] if d in ds.y]            # 라벨이 t 전에 끝난 달만(t−2월 말까지)
                if exp.get("window"):
                    tr = tr[-exp["window"]:]
                if len(tr) < exp.get("min_months", 12):
                    continue
                cols = cols_of(X, tuple(exp["groups"]))
                Xtr = pd.concat([ds.X[d][cols] for d in tr])
                ytr = pd.concat([target(ds.y[d]) for d in tr])
                tix = np.concatenate([np.full(len(ds.X[d]), i) for i, d in enumerate(tr)])
                ok = ytr.notna().to_numpy()
                fns = [fit_model(kind, Xtr[ok], ytr[ok], tix[ok], exp.get("cfg", {}), sd) for sd in (seeds if kind != "ridge" else seeds[:1])]
                model, since = (lambda Z, fns=fns: np.mean([f(Z) for f in fns], axis=0)), 0
            s = pd.Series(model(X), index=X.index)
            since += 1
        y = ds.y.get(t)
        out.append(pd.DataFrame({"date": t, "code": X.index, "score": s.to_numpy(), "fwd": (y.reindex(X.index).to_numpy() if y is not None else np.nan)}))
    return pd.concat(out, ignore_index=True) if out else pd.DataFrame(columns=["date", "code", "score", "fwd"])


# ------------------------------------------------------------------ 성적
def ic_table(sc: pd.DataFrame) -> pd.DataFrame:
    """달별 순위 상관(스피어만)과 상위 10% − 하위 10% 수익 차."""
    rows = []
    for t, g in sc.dropna(subset=["fwd"]).groupby("date"):
        if len(g) < 30:
            continue
        r = g["score"].rank(pct=True)
        rows.append({"date": t, "ic": float(np.corrcoef(r, g["fwd"].rank())[0, 1]), "n": len(g),
                     "spread": float(g.loc[r >= 0.9, "fwd"].mean() - g.loc[r <= 0.1, "fwd"].mean()),
                     "top": float(g.loc[r >= 0.9, "fwd"].mean()), "all": float(g["fwd"].mean())})
    return pd.DataFrame(rows).set_index("date") if rows else pd.DataFrame(columns=["ic", "n", "spread", "top", "all"])


def ic_summary(ic: pd.DataFrame) -> dict:
    n = len(ic)
    if n < 3:
        return {"months": n}
    t = lambda x: float(x.mean() / x.std(ddof=1) * np.sqrt(n)) if x.std(ddof=1) > 0 else float("nan")  # noqa: E731
    return {"months": n, "ic": float(ic["ic"].mean()), "ic_t": t(ic["ic"]), "ic_pos": float((ic["ic"] > 0).mean()),
            "spread": float(ic["spread"].mean()), "spread_t": t(ic["spread"]), "top_minus_all": float((ic["top"] - ic["all"]).mean())}


def portfolio(sc: pd.DataFrame, *, top: int = 30, keep: int | None = None, cost_mult: float = 1.0, sell_tax: float = SELL_TAX) -> dict:
    """상위 top개 같은 비중. keep이 있으면 이미 든 종목은 순위가 keep 안이면 계속 든다(갈아타기 줄이기).
    달 수익 = 평균(보유 종목의 다음 달 수익) − 비용. 비용 = 산 몫 × (수수료 + 슬리피지) + 판 몫 × (수수료 + 슬리피지 + 거래세)."""
    held: list[str] = []
    rows = []
    for t, g in sc.dropna(subset=["fwd"]).groupby("date"):
        g = g.sort_values("score", ascending=False)
        rank = {c: i for i, c in enumerate(g["code"])}
        stay = [c for c in held if c in rank and rank[c] < (keep or top)]
        new = [c for c in g["code"] if c not in stay][:max(top - len(stay), 0)]
        cur = stay + new
        if not cur:
            continue
        turn = len(set(cur) - set(held)) / len(cur)                # 새로 산 비율(판 비율과 같다고 본다)
        buy, sell = (FEE + SLIP) * cost_mult, (FEE + SLIP) * cost_mult + sell_tax
        gross = float(g.set_index("code").loc[cur, "fwd"].mean())
        rows.append({"date": t, "gross": gross, "net": gross - turn * (buy + sell), "turn": turn, "n": len(cur),
                     "bench_eq": float(g["fwd"].mean())})
        held = cur
    df = pd.DataFrame(rows).set_index("date") if rows else pd.DataFrame(columns=["gross", "net", "turn", "n", "bench_eq"])
    return {"monthly": df, **stats(df["net"] if len(df) else pd.Series(dtype=float)), "turn": float(df["turn"].mean()) if len(df) else None,
            "gross_cagr": stats(df["gross"])["cagr"] if len(df) else None}


def stats(r: pd.Series) -> dict:
    """달 수익 → 연수익·변동성·샤프·최악 손실(월말 기준)."""
    r = r.dropna()
    if len(r) < 3:
        return {"months": len(r), "cagr": None, "vol": None, "sharpe": None, "mdd": None}
    nav = (1 + r).cumprod()
    return {"months": int(len(r)), "cagr": float(nav.iloc[-1] ** (12 / len(r)) - 1), "vol": float(r.std(ddof=1) * np.sqrt(12)),
            "sharpe": float(r.mean() / r.std(ddof=1) * np.sqrt(12)) if r.std(ddof=1) > 0 else None,
            "mdd": float((nav / nav.cummax() - 1).min())}


def excess_t(a: pd.Series, b: pd.Series) -> dict:
    """달 수익 차이(a − b)의 평균과 t값."""
    d = (a - b).dropna()
    n = len(d)
    if n < 6 or d.std(ddof=1) == 0:
        return {"months": n, "mean": None, "t": None}
    return {"months": n, "mean": float(d.mean()), "t": float(d.mean() / d.std(ddof=1) * np.sqrt(n)), "win": float((d > 0).mean())}
