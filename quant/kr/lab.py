"""한국 종목 순위 실험의 엔진(설계 #123): 월말마다 종목에 점수를 매기고 상위 N개를 같은 비중으로 들고 간다(롱 온리, 주문 코드 없음).

- 걸어가기: t월 말의 모델은 '라벨이 이미 끝난 달'(1개월 라벨은 t−2월, 3개월 라벨은 t−4월 말까지)로만 학습한다.
- 체결: 월말 신호 → 다음 거래일 종가. 상한가로 끝난 종목은 못 사고(그 칸은 현금), 하한가·거래 없음은 못 판다(계속 든다).
- 비용: 수수료·슬리피지(양쪽) + 매도 거래세. 일반 개인의 국내 주식 양도세는 0으로 둔다(사람 확인 필요).
- 성적: 달별 순위 상관(IC), 상위 10% − 후보 평균, 바구니의 후보 전체(같은 비중) 대비 초과수익.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from . import panel as P

FEE, SLIP, SELL_TAX = 0.00015, 0.0015, 0.0020      # 편도 수수료 0.015%, 편도 슬리피지 0.15%, 매도 거래세 0.20%
GROUPS = {"P": ("p_",), "F": ("f_",), "S": ("s_", "sec_"), "M": ("m_",), "X": ("x_",)}
SEEDS = (0, 1, 2, 3, 4)


@dataclass
class Dataset:
    dates: list = field(default_factory=list)       # 신호일(월말)
    X: dict = field(default_factory=dict)           # 날짜 → 특성(순위 0~1, m_*는 원값, sector_id는 정수)
    y: dict = field(default_factory=dict)           # 날짜 → 다음 1개월 수익(체결 기준). 아직 안 끝났으면 없음
    y3: dict = field(default_factory=dict)          # 날짜 → 다음 3개월 수익
    meta: dict = field(default_factory=dict)        # 날짜 → 자료 관문 숫자
    nofund: dict = field(default_factory=dict)      # 날짜 → 재무(최근 4분기 영업이익)가 없는 후보 종목


def build(p: P.Panel, fund: pd.DataFrame, corp: pd.DataFrame, macro: pd.DataFrame | None, levels: pd.DataFrame | None, *, start: str, end: str,
          min_mcap: float, min_value: float, gone_loss: float = 0.5, log=print) -> Dataset:
    ds, me = Dataset(), p.month_ends()
    sectors = sorted(set(P.sector_of(corp, p.codes)))
    sec_id = {s: i for i, s in enumerate(sectors)}
    for k, t in enumerate(me):
        if t < pd.Timestamp(start) or t > pd.Timestamp(end) + pd.offsets.MonthEnd(0):
            continue
        codes = P.universe(p, t, min_mcap=min_mcap, min_value=min_value)
        if len(codes) < 50:
            continue
        sec = P.sector_of(corp, codes)
        f = pd.concat([P.price_features(p, t, codes), P.fund_features(p, fund, t, codes)], axis=1)
        if levels is not None and len(levels):
            f = pd.concat([f, P.macro_sensitivity(p, levels, t, codes)], axis=1)
        ds.meta[t] = {"n": int(len(codes)), "ttm_share": float(f["f_op_p"].notna().mean()) if "f_op_p" in f else 0.0, "sector_share": float((sec != "NA").mean())}
        ds.nofund[t] = f.index[f["f_op_p"].isna()] if "f_op_p" in f else f.index
        f = P.add_sector(f, sec)
        X = P.rank01(f)
        X["sector_id"] = sec.map(sec_id).astype(float).to_numpy()
        X = X.drop(columns="sector")
        if macro is not None and len(macro) and len(macro.loc[:t]):
            for c, v in macro.loc[:t].iloc[-1].items():
                X[f"m_{c}"] = float(v) if np.isfinite(v) else 0.0
        ds.dates.append(t); ds.X[t] = X
        if k + 1 < len(me) and p.dates.get_loc(me[k + 1]) + 1 < len(p.dates):
            ds.y[t] = P.forward_return(p, t, me[k + 1], codes, gone_loss)
        if k + 3 < len(me) and p.dates.get_loc(me[k + 3]) + 1 < len(p.dates):
            ds.y3[t] = P.forward_return(p, t, me[k + 3], codes, gone_loss)
    if ds.dates:
        log(f"자료: 신호일 {len(ds.dates)}개({ds.dates[0].date()} ~ {ds.dates[-1].date()}), 후보 종목 수 중앙값 {int(np.median([len(ds.X[t]) for t in ds.dates]))}")
    return ds


def cols_of(X: pd.DataFrame, groups: tuple[str, ...]) -> list[str]:
    pre = tuple(x for g in groups for x in GROUPS[g])
    return [c for c in X.columns if c.startswith(pre)]


def target(y: pd.Series, kind: str = "rank") -> pd.Series:
    """학습 목표: 그달 후보 안에서의 수익 순위(0~1). 시장 전체 등락은 지워진다.
    kind: rank(순위 그대로) · top20(상위 20%면 1, 아니면 0 — 좋은 쪽만 가려낸다) · floor30(하위 30%는 모두 0.3 — 나쁜 쪽끼리의 순서는 배우지 않는다)."""
    r = y.rank(pct=True)
    if kind == "top20":
        return (r >= 0.8).astype(float).where(r.notna())
    if kind == "floor30":
        return r.clip(lower=0.3)
    return r


# ------------------------------------------------------------------ 점수 매기기
def rule_score(X: pd.DataFrame, spec: dict) -> pd.Series:
    """규칙: 고른 특성의 순위를 부호와 함께 평균(모델 없음). spec = {열: +1 또는 −1}. 음수 부호는 순위를 뒤집는다."""
    parts = [(X[c] if sgn > 0 else 1 - X[c]) for c, sgn in spec.items() if c in X]
    return sum(parts) / len(parts) if parts else pd.Series(0.5, index=X.index)


def family_score(X: pd.DataFrame, families: list[dict]) -> pd.Series:
    """가족 점수(각 규칙 점수)의 그냥 평균."""
    return sum(rule_score(X, f) for f in families) / len(families)


def screened(pick: pd.Series, screen: pd.Series, drop: float) -> pd.Series:
    """두 단계: screen 점수 하위 drop 비율을 뺀 뒤 pick 점수로 줄 세운다(빠진 종목은 점수 없음 → 사지 않는다)."""
    ok = screen.rank(pct=True) > drop
    return pick.where(ok.reindex(pick.index).fillna(False))


def fit_model(kind: str, Xtr: pd.DataFrame, ytr: pd.Series, t_idx: np.ndarray, cfg: dict, seed: int):
    from quant.forecast import models8 as M
    cols = list(Xtr.columns)
    A = Xtr.to_numpy(dtype=np.float32)
    if kind == "ridge":
        m = M.ridge(cfg.get("alpha", 10.0)).fit(A, ytr.to_numpy())
        return lambda X: m.predict(X[cols].to_numpy(dtype=np.float32))
    if kind == "boost":
        from sklearn.ensemble import HistGradientBoostingRegressor
        cat = [cols.index("sector_id")] if "sector_id" in cols else None       # 업종은 범주형으로(크기 순서가 뜻이 없다)
        m = HistGradientBoostingRegressor(max_depth=cfg.get("depth", 3), learning_rate=cfg.get("lr", 0.05), max_iter=cfg.get("trees", 200),
                                          min_samples_leaf=50, l2_regularization=1.0, max_features=0.8, random_state=seed, early_stopping=False,
                                          categorical_features=cat).fit(A, ytr.to_numpy())
        return lambda X: m.predict(X[cols].to_numpy(dtype=np.float32))
    if kind == "mlp":
        f = M.train_reg("mlp", {"widths": cfg.get("widths", (32, 16)), "dropout": cfg.get("dropout", 0.1)}, A, ytr.to_numpy(dtype=float), t_idx * 21, seed,   # 달 번호 → 거래일 단위(조기 종료용 끝 15%·간격 26일 규칙을 그대로 쓴다)
                       
                        epochs=cfg.get("epochs", 12))
        return lambda X: f(X[cols].to_numpy(dtype=np.float32))
    raise ValueError(kind)


def walk(ds: Dataset, exp: dict, *, seeds: tuple[int, ...] = SEEDS, log=print) -> dict:
    """달마다 점수를 낸다 → {날짜: DataFrame(score, s0…)}. exp: kind(rule/family/ridge/boost/mlp), groups, cfg, horizon(1·3), sector(범주형 업종)."""
    kind, out, fns, since = exp["kind"], {}, None, 10 ** 9
    h = exp.get("horizon", 1)
    lab = ds.y if h == 1 else ds.y3
    for k, t in enumerate(ds.dates):
        X = ds.X[t]
        if kind == "rule":
            out[t] = pd.DataFrame({"score": rule_score(X, exp["spec"])})
            continue
        if kind == "family":
            out[t] = pd.DataFrame({"score": family_score(X, exp["families"])})
            continue
        if kind == "two":                                               # 거르기(screen) → 고르기(pick). 둘 다 이미 낸 점수({날짜: DataFrame})
            sc_, pk_ = exp["screen_scores"].get(t), exp["pick_scores"].get(t)
            if sc_ is not None and pk_ is not None:
                out[t] = pd.DataFrame({"score": screened(pk_["score"].reindex(X.index), sc_["score"].reindex(X.index), exp.get("drop", 0.3))})
            continue
        cols = cols_of(X, tuple(exp["groups"])) + (["sector_id"] if exp.get("sector") else [])
        if fns is None or since >= exp.get("retrain", 3):
            tr = [d for d in ds.dates[:max(k - h, 0)] if d in lab]            # 라벨이 t 전에 끝난 달만(1개월: t−2월까지, 3개월: t−4월까지)
            if len(tr) <= exp.get("min_months", 12):
                continue
            Xtr = pd.concat([ds.X[d].reindex(columns=cols) for d in tr])
            ytr = pd.concat([target(lab[d], exp.get("target", "rank")) for d in tr])
            tix = np.concatenate([np.full(len(ds.X[d]), i) for i, d in enumerate(tr)])
            ok = ytr.notna().to_numpy()
            fns = [fit_model(kind, Xtr[ok], ytr[ok], tix[ok], exp.get("cfg", {}), sd) for sd in (seeds if kind != "ridge" else seeds[:1])]
            since = 0
        Z = X.reindex(columns=cols)
        ps = np.column_stack([f(Z) for f in fns])
        d = pd.DataFrame(ps, index=X.index, columns=[f"s{i}" for i in range(ps.shape[1])])
        d.insert(0, "score", ps.mean(axis=1))
        out[t] = d
        since += 1
    return out


# ------------------------------------------------------------------ 달별 시장 행렬(체결 기준)
@dataclass
class Market:
    me: list                    # 신호일
    R: pd.DataFrame             # 신호일 × 종목: 체결일 종가 → 다음 체결일 종가 수익(사라진 달은 추가 손실 반영)
    can_buy: pd.DataFrame
    can_sell: pd.DataFrame
    dead: pd.DataFrame          # 그 신호일 전에 이미 사라졌나
    mcap: pd.DataFrame          # 신호일 시가총액


def market(p: P.Panel, signals: list, gone_loss: float = 0.5) -> Market:
    me = list(p.month_ends())
    last = pd.Series(np.where(p.traded.any(), len(p.dates) - 1 - np.argmax(p.traded.to_numpy()[::-1], axis=0), -1), index=p.codes)
    R, B, S, D, MC, keep = {}, {}, {}, {}, {}, []
    for t in signals:
        k = me.index(t)
        i = p.dates.get_loc(t) + 1
        if k + 1 >= len(me) or i >= len(p.dates):
            continue
        j = p.dates.get_loc(me[k + 1]) + 1
        if j >= len(p.dates):
            continue
        r = p.adj.iloc[j] / p.adj.iloc[i] - 1
        gone = P.gone_mask(p, i, j)                                       # 이 달 안에 사라짐(다음 체결일부터 20거래일 동안 거래 없음 — 그 뒤 일은 보지 않는다)
        R[t] = r.where(~gone, (1 + r) * (1 - gone_loss) - 1)
        D[t] = last < i
        B[t], S[t] = p.limit_flags(i)
        MC[t] = p.mcap.loc[t]
        keep.append(t)
    f = lambda d: pd.DataFrame(d).T  # noqa: E731
    return Market(keep, f(R), f(B).astype(bool), f(S).astype(bool), f(D).astype(bool), f(MC))


# ------------------------------------------------------------------ 바구니
def drift_cost(prev_ret: pd.Series, prev_gross: float, slots_prev: int, slots_new: int, rate: float) -> float:
    """계속 드는 종목을 다시 같은 비중으로 되돌리는 매매 비용: 지난달 수익으로 벌어진 비중과 새 목표 비중(1/칸 수)의 차이 합 × 편도 평균 비용."""
    if not len(prev_ret) or not slots_prev or not slots_new:
        return 0.0
    w = (1 + prev_ret.to_numpy(dtype=float)) / slots_prev / (1 + prev_gross)
    return float(np.abs(w - 1.0 / slots_new).sum() * rate)


def basket(scores: dict, mk: Market, *, top: int = 30, keep: int = 60, cost_mult: float = 1.0, lag: int = 0, allowed: dict | None = None,
           third: bool = False, rebal: bool = True, trade_months: tuple[int, ...] | None = None) -> pd.DataFrame:
    """달 수익(비용 전·후)·회전율·못 산 칸·못 판 종목 수.
    third=True(3개월 보유): 바구니를 3묶음(top/3개씩)으로 나눠 매달 한 묶음만 새 점수로 바꾼다.
    trade_months: 주어지면 신호일의 달이 여기 들 때만 사고판다(첫 바구니는 첫 달에 만든다). 그 밖의 달은 매매 0, 비중은 흘러가는 대로."""
    buy, sell = (FEE + SLIP) * cost_mult, (FEE + SLIP) * cost_mult + SELL_TAX
    held: list[str] = []
    tr: list[list[str]] = [[], [], []]
    rows, w = [], None                                                  # w = 이번 달을 시작하는 비중(지난달 수익으로 흘러간 값). 나머지는 현금
    for n, t in enumerate(mk.me):
        src = mk.me[n - lag] if n - lag >= 0 else None
        if src is None or src not in scores:
            continue
        s = scores[src]["score"].dropna()                               # 점수 없는 종목(두 단계에서 걸러진 것)은 사지 않는다
        if allowed is not None:
            s = s[s.index.isin(allowed[t])]
        ranked = list(s.sort_values(ascending=False, kind="stable").index)   # 체결일에 거래가 없는 종목은 미리 빼지 않는다(못 사서 그 칸이 현금이 될 뿐)
        pos = {c: i for i, c in enumerate(ranked)}
        cb, cs, dead = mk.can_buy.loc[t], mk.can_sell.loc[t], mk.dead.loc[t]
        held = [c for c in held if not dead.get(c, True)]                # 사라진 종목: 손실은 지난달 수익에 이미 들어 있다
        if trade_months is not None and held and t.month not in trade_months and not third:
            w = w.reindex(held)
            r = mk.R.loc[t].reindex(held).fillna(0.0)
            gross = float((w * r).sum())
            rows.append({"date": t, "gross": gross, "net": gross, "turn": 0.0, "held": len(held), "fail_buy": 0, "stuck": 0})
            w = w * (1 + r) / (1 + gross)
            continue
        if third:
            j = n % 3
            tr = [[c for c in g if c in held] for g in tr]
            stuck = [c for c in tr[j] if not cs.get(c, False)]
            sold = [c for c in tr[j] if c not in stuck]
            others = set(tr[(j + 1) % 3]) | set(tr[(j + 2) % 3]) | set(stuck)
            want = [c for c in ranked if c not in others][:max(top // 3 - len(stuck), 0)]
            sold = [c for c in sold if c not in want]                     # 다시 뽑힌 종목은 팔지 않는다
            bought_try = [c for c in want if c not in tr[j]]
            bought = [c for c in bought_try if cb.get(c, False)]
            tr[j] = stuck + [c for c in want if c in tr[j] or c in bought]
            new_held = tr[0] + tr[1] + tr[2]
            fail = len(bought_try) - len(bought)
        else:
            stay = [c for c in held if pos.get(c, 10 ** 9) < keep]
            leave = [c for c in held if c not in stay]
            stuck = [c for c in leave if not cs.get(c, False)]
            sold = [c for c in leave if c not in stuck]
            bought_try = [c for c in ranked if c not in held][:max(top - len(stay) - len(stuck), 0)]
            bought = [c for c in bought_try if cb.get(c, False)]
            new_held = stay + stuck + bought
            fail = len(bought_try) - len(bought)
        slots = max(top, len(new_held))
        r = mk.R.loc[t].reindex(new_held).fillna(0.0)
        gross = float(r.sum() / slots) if slots else 0.0
        sold_w = float(w.reindex(sold).fillna(1.0 / slots).sum()) if w is not None else len(sold) / slots
        cost = len(bought) * buy / slots + sold_w * sell if slots else 0.0
        if rebal and w is not None:                                     # 계속 드는 종목을 같은 비중으로 되돌리는 매매(흘러간 비중 − 목표)
            kept = [c for c in new_held if c in w.index]
            cost += float(np.abs(w.reindex(kept).to_numpy() - 1.0 / slots).sum()) * (buy + sell) / 2
        rows.append({"date": t, "gross": gross, "net": gross - cost, "turn": len(bought) / top, "held": len(new_held), "fail_buy": fail, "stuck": len(stuck)})
        held = new_held
        w = pd.Series(1.0 / slots, index=new_held) * (1 + r) / (1 + gross) if slots else None
    return pd.DataFrame(rows).set_index("date") if rows else pd.DataFrame(columns=["gross", "net", "turn", "held", "fail_buy", "stuck"])


def bench_eq(universe: dict, mk: Market, cost_mult: float = 1.0) -> pd.Series:
    """후보 전체 같은 비중(매달 다시 맞춤). 비용은 들고 나는 종목 몫만."""
    buy, sell = (FEE + SLIP) * cost_mult, (FEE + SLIP) * cost_mult + SELL_TAX
    out, prev, last = {}, None, None
    for t in mk.me:
        if t not in universe:
            continue
        u = universe[t]
        r = mk.R.loc[t].reindex(u)
        turn = len(set(u) - set(prev)) / len(u) if prev is not None else 1.0
        cost = turn * (buy + sell)
        if last is not None:
            cost += drift_cost(last[0].reindex([c for c in u if c in last[0].index]), last[1], last[2], len(u), (buy + sell) / 2)
        rr = r.fillna(0.0)
        out[t] = float(r.mean()) - cost
        prev, last = u, (rr, float(rr.mean()), len(u))
    return pd.Series(out)


def exclusion(scores: dict, mk: Market, *, drop: float = 0.2, back: float | None = None, weight: str = "eq", cost_mult: float = 1.0, lag: int = 0) -> pd.DataFrame:
    """거르기 포트폴리오: 점수 하위 drop 비율만 빼고 나머지를 전부 든다(같은 비중 eq 또는 시가총액 가중 cap).
    back(> drop)을 주면 한번 빠진 종목은 점수 순위가 back 위로 올라와야 다시 산다(들락날락 줄이기). 못 파는 종목은 계속 든다.
    돌려주는 것: 달별 gross·net·turn(새로 산 비율)·held."""
    buy, sell = (FEE + SLIP) * cost_mult, (FEE + SLIP) * cost_mult + SELL_TAX
    held: set = set()
    rows, prev = [], None
    for n, t in enumerate(mk.me):
        src = mk.me[n - lag] if n - lag >= 0 else None
        if src is None or src not in scores:
            continue
        s = scores[src]["score"].dropna()
        r = s.rank(pct=True)
        cb, cs, dead = mk.can_buy.loc[t], mk.can_sell.loc[t], mk.dead.loc[t]
        held = {c for c in held if not dead.get(c, True)}
        good = set(r.index[r > drop])
        enter = set(r.index[r > (back if back is not None else drop)])
        stay = held & good
        stuck = {c for c in held - good if not cs.get(c, False)}
        bought = {c for c in enter - held if cb.get(c, False)} if held else {c for c in good if cb.get(c, False)}
        sold = held - stay - stuck
        new = stay | stuck | bought
        if not new:
            continue
        idx = sorted(new)
        w = pd.Series(1.0, index=idx) if weight == "eq" else mk.mcap.loc[t].reindex(idx).fillna(0.0)
        w = w / w.sum() if w.sum() > 0 else pd.Series(1.0 / len(idx), index=idx)
        ret = mk.R.loc[t].reindex(idx).fillna(0.0)
        gross = float((ret * w).sum())
        cost = float(w.reindex(sorted(bought)).sum()) * buy + (len(sold) / max(len(held), 1)) * sell if held else buy
        if weight == "eq" and prev is not None:
            kept = [c for c in idx if c in prev[0].index]
            cost += drift_cost(prev[0].reindex(kept), prev[1], prev[2], len(idx), (buy + sell) / 2)
        prev = (ret, gross, len(idx))
        rows.append({"date": t, "gross": gross, "net": gross - cost, "turn": float(w.reindex(sorted(bought)).sum()) if held else 1.0, "held": len(new),
                     "fail_buy": 0, "stuck": len(stuck)})
        held = new
    return pd.DataFrame(rows).set_index("date") if rows else pd.DataFrame(columns=["gross", "net", "turn", "held", "fail_buy", "stuck"])


def bench_cap(universe: dict, mk: Market) -> pd.Series:
    out = {}
    for t in mk.me:
        if t in universe:
            w = mk.mcap.loc[t].reindex(universe[t]).fillna(0.0)
            out[t] = float((mk.R.loc[t].reindex(universe[t]).fillna(0.0) * w).sum() / w.sum()) if w.sum() > 0 else np.nan
    return pd.Series(out)


def random_baskets(universe: dict, mk: Market, n: int = 200, top: int = 30, keep: int = 60, seed: int = 0) -> np.ndarray:
    """후보에서 아무렇게나 고른 바구니 n개의 '달 순수익 평균'. 30개만 들면 생기는 운의 범위."""
    rng = np.random.default_rng(seed)
    out = []
    for _ in range(n):
        sc = {t: pd.DataFrame({"score": rng.random(len(u))}, index=u) for t, u in universe.items()}
        out.append(float(basket(sc, mk, top=top, keep=keep)["net"].mean()))
    return np.array(out)


# ------------------------------------------------------------------ 성적
def ic_table(scores: dict, mk: Market, col: str = "score", labels: dict | None = None) -> pd.DataFrame:
    """달별 순위 상관(스피어만)과 상위 10% − 후보 평균, 상위 10% − 하위 10%. labels가 있으면 그 수익(3개월 등)으로."""
    rows = []
    for t, d in scores.items():
        if col not in d or (labels is None and t not in mk.R.index) or (labels is not None and t not in labels):
            continue
        y = (mk.R.loc[t] if labels is None else labels[t]).reindex(d.index)
        ok = y.notna() & d[col].notna()
        if ok.sum() < 30:
            continue
        r, yy = d.loc[ok, col].rank(pct=True), y[ok]
        rows.append({"date": t, "ic": float(np.corrcoef(r, yy.rank())[0, 1]), "n": int(ok.sum()),
                     "top_all": float(yy[r >= 0.9].mean() - yy.mean()), "spread": float(yy[r >= 0.9].mean() - yy[r <= 0.1].mean())})
    return pd.DataFrame(rows).set_index("date") if rows else pd.DataFrame(columns=["ic", "n", "top_all", "spread"])


def decile_profile(scores: dict, mk: Market, col: str = "score", bins: int = 10) -> list[float]:
    """점수 10분위별 '다음 달 수익 − 후보 평균'의 달 평균(낮은 점수 → 높은 점수). 어느 쪽(나쁜 것 거르기/좋은 것 고르기)에서 맞히는지 본다."""
    acc = []
    for t, d in scores.items():
        if col not in d or t not in mk.R.index:
            continue
        y = mk.R.loc[t].reindex(d.index)
        ok = y.notna() & d[col].notna()
        if ok.sum() < 5 * bins:
            continue
        b = ((d.loc[ok, col].rank(method="first") - 1) * bins // int(ok.sum())).astype(int)
        acc.append((y[ok] - y[ok].mean()).groupby(b.to_numpy()).mean().reindex(range(bins)))
    return [float(v) for v in pd.concat(acc, axis=1).mean(axis=1)] if acc else []


def down_capture(r: pd.Series, base: pd.Series) -> dict:
    """기준선이 내린 달(수익 < 0)의 평균 수익: 실험·기준선·달 수."""
    d = pd.concat([r, base], axis=1, keys=["r", "b"]).dropna()
    dn = d[d["b"] < 0]
    return {"months": int(len(dn)), "mean": float(dn["r"].mean()) if len(dn) else None, "base": float(dn["b"].mean()) if len(dn) else None}


def tstat(x: pd.Series, nw_lags: int = 0) -> float:
    """평균의 t값. nw_lags > 0이면 Newey-West(겹치는 라벨)."""
    x = pd.Series(x).dropna().to_numpy(dtype=float)
    n = len(x)
    if n < 6:
        return float("nan")
    e = x - x.mean()
    var = float(e @ e) / n
    for k in range(1, nw_lags + 1):
        var += 2 * (1 - k / (nw_lags + 1)) * float(e[k:] @ e[:-k]) / n
    return float(x.mean() / np.sqrt(var / n)) if var > 0 else float("nan")


def stats(r: pd.Series) -> dict:
    """달 수익 → 연수익·변동성·샤프·최악 손실(월말 기준)."""
    r = pd.Series(r).dropna()
    if len(r) < 3:
        return {"months": int(len(r)), "cagr": None, "vol": None, "sharpe": None, "mdd": None}
    nav = (1 + r).cumprod()
    peak = np.maximum(nav.cummax(), 1.0)
    return {"months": int(len(r)), "cagr": float(nav.iloc[-1] ** (12 / len(r)) - 1), "vol": float(r.std(ddof=1) * np.sqrt(12)),
            "sharpe": float(r.mean() / r.std(ddof=1) * np.sqrt(12)) if r.std(ddof=1) > 0 else None, "mdd": float((nav / peak - 1).min())}


def excess_t(a: pd.Series, b: pd.Series) -> dict:
    """달 수익 차이(a − b)의 평균과 t값."""
    d = (a - b).dropna()
    return {"months": int(len(d)), "mean": float(d.mean()) if len(d) else None, "t": tstat(d), "win": float((d > 0).mean()) if len(d) else None}


def alpha_vs(r: pd.Series, eq: pd.Series, cap: pd.Series) -> dict:
    """바구니 달 수익을 후보 평균(KB_EQ)과 소형주 몫(KB_EQ − KB_CAP)에 회귀한 알파와 t값."""
    d = pd.concat([r, eq, eq - cap], axis=1, keys=["y", "eq", "smb"]).dropna()
    if len(d) < 12:
        return {"alpha": None, "t": None}
    X = np.column_stack([np.ones(len(d)), d["eq"], d["smb"]])
    beta, *_ = np.linalg.lstsq(X, d["y"].to_numpy(), rcond=None)
    resid = d["y"].to_numpy() - X @ beta
    cov = (resid @ resid) / (len(d) - 3) * np.linalg.inv(X.T @ X)
    return {"alpha": float(beta[0]), "t": float(beta[0] / np.sqrt(cov[0, 0])), "beta_eq": float(beta[1]), "beta_small": float(beta[2])}


def dsr_monthly(x: pd.Series, n_trials: int, trial_var: float) -> float:
    """달 초과수익의 우연 보정 샤프(DSR): n_trials번 시도 중 가장 좋은 것이 우연히 낼 샤프를 넘을 확률."""
    from statistics import NormalDist
    x = pd.Series(x).dropna()
    n = len(x)
    if n < 12 or x.std(ddof=1) == 0:
        return float("nan")
    N = NormalDist()
    sr = float(x.mean() / x.std(ddof=1))
    g = 0.5772156649
    sr0 = np.sqrt(max(trial_var, 1.0 / n)) * ((1 - g) * N.inv_cdf(1 - 1.0 / n_trials) + g * N.inv_cdf(1 - 1.0 / (n_trials * np.e)))
    sk, ku = float(x.skew()), float(x.kurt()) + 3
    den = np.sqrt(max(1 - sk * sr + (ku - 1) / 4 * sr ** 2, 1e-9))
    return float(N.cdf((sr - sr0) * np.sqrt(n - 1) / den))
