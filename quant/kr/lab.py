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
        ds.meta[t] = {"n": int(len(codes)), "ttm_share": float(f["f_op_p"].notna().mean()) if "f_op_p" in f else 0.0, "sector_share": float((sec != "NA").mean()),
                      "sue_share": float(f["f_sue"].notna().mean()) if "f_sue" in f else 0.0}   # 실적 개선 점수가 되는 종목 비율(5차 구간 B 결정용)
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
    px: pd.DataFrame = None     # 체결일 종가(1주 단위 매매용)
    val20: pd.DataFrame = None  # 신호일까지 20거래일 평균 거래대금


def market(p: P.Panel, signals: list, gone_loss: float = 0.5) -> Market:
    me = list(p.month_ends())
    alive = p.listed if p.listed is not None else p.traded
    last = pd.Series(np.where(alive.any(), len(p.dates) - 1 - np.argmax(alive.to_numpy()[::-1], axis=0), -1), index=p.codes)
    R, B, S, D, MC, PX, V20, keep = {}, {}, {}, {}, {}, {}, {}, []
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
        PX[t] = p.close.iloc[i]
        V20[t] = p.value.iloc[max(i - 20, 0):i].mean()
        keep.append(t)
    f = lambda d: pd.DataFrame(d).T  # noqa: E731
    return Market(keep, f(R), f(B).astype(bool), f(S).astype(bool), f(D).astype(bool), f(MC), f(PX), f(V20))


# ------------------------------------------------------------------ 바구니
def drift_cost(prev_ret: pd.Series, prev_gross: float, slots_prev: int, slots_new: int, rate: float) -> float:
    """계속 드는 종목을 다시 같은 비중으로 되돌리는 매매 비용: 지난달 수익으로 벌어진 비중과 새 목표 비중(1/칸 수)의 차이 합 × 편도 평균 비용."""
    if not len(prev_ret) or not slots_prev or not slots_new:
        return 0.0
    w = (1 + prev_ret.to_numpy(dtype=float)) / slots_prev / (1 + prev_gross)
    return float(np.abs(w - 1.0 / slots_new).sum() * rate)


def basket(scores: dict, mk: Market, *, top: int = 30, keep: int = 60, cost_mult: float = 1.0, lag: int = 0, allowed: dict | None = None,
           third: bool = False, rebal: bool = True, trade_months: tuple[int, ...] | None = None,
           tax_by_year: dict | None = None) -> pd.DataFrame:
    """달 수익(비용 전·후)·회전율·못 산 칸·못 판 종목 수.
    third=True(3개월 보유): 바구니를 3묶음(top/3개씩)으로 나눠 매달 한 묶음만 새 점수로 바꾼다.
    trade_months: 주어지면 신호일의 달이 여기 들 때만 사고판다(첫 바구니는 첫 달에 만든다). 그 밖의 달은 매매 0, 비중은 흘러가는 대로."""
    buy = (FEE + SLIP) * cost_mult
    sell_of = lambda t_: buy + (tax_by_year or {}).get(t_.year, SELL_TAX)   # noqa: E731  연도별 거래세(주면), 없으면 기본값
    sell = buy + SELL_TAX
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
        sell = sell_of(t)
        cost = len(bought) * buy / slots + sold_w * sell if slots else 0.0
        if rebal and w is not None:                                     # 계속 드는 종목을 같은 비중으로 되돌리는 매매(흘러간 비중 − 목표)
            kept = [c for c in new_held if c in w.index]
            cost += float(np.abs(w.reindex(kept).to_numpy() - 1.0 / slots).sum()) * (buy + sell) / 2
        rows.append({"date": t, "gross": gross, "net": gross - cost, "turn": len(bought) / top, "held": len(new_held), "fail_buy": fail, "stuck": len(stuck)})
        held = new_held
        w = pd.Series(1.0 / slots, index=new_held) * (1 + r) / (1 + gross) if slots else None
    return pd.DataFrame(rows).set_index("date") if rows else pd.DataFrame(columns=["gross", "net", "turn", "held", "fail_buy", "stuck"])


def bench_eq(universe: dict, mk: Market, cost_mult: float = 1.0, mask: pd.DataFrame | None = None, slip: float | None = None,
             tax_by_year: dict | None = None) -> pd.Series:
    """후보 전체 같은 비중(매달 다시 맞춤). 비용은 들고 나는 종목 몫과 비중 되돌리기."""
    buy = (FEE + (SLIP if slip is None else slip)) * cost_mult
    out, prev, last = {}, None, None
    for t in mk.me:
        if t not in universe or not len(universe[t]):
            continue
        sell = buy + (tax_by_year or {}).get(t.year, SELL_TAX)
        u = universe[t]
        r = mk.R.loc[t].reindex(u)
        if mask is not None:
            r = r[~mask.loc[t].reindex(u).fillna(False).to_numpy()]
        turn = len(set(u) - set(prev)) / len(u) if prev is not None else 1.0
        cost = turn * (buy + sell)
        if last is not None:
            cost += drift_cost(last[0].reindex([c for c in u if c in last[0].index]), last[1], last[2], len(u), (buy + sell) / 2)
        rr = r.fillna(0.0)
        out[t] = float(r.mean()) - cost
        prev, last = u, (rr, float(rr.mean()), len(u))
    return pd.Series(out)


def exclusion(scores: dict, mk: Market, *, drop: float = 0.2, back: float | None = None, weight: str = "eq", cost_mult: float = 1.0, lag: int = 0,
              allowed: dict | None = None, mask: pd.DataFrame | None = None, slip: float | None = None, tax_by_year: dict | None = None,
              trades: list | None = None) -> pd.DataFrame:
    """거르기 포트폴리오: 점수 하위 drop 비율만 빼고 나머지를 전부 든다(같은 비중 eq 또는 시가총액 가중 cap).
    back(> drop)을 주면 한번 빠진 종목은 점수 순위가 back 위로 올라와야 다시 산다(들락날락 줄이기). 못 파는 종목은 계속 든다.
    돌려주는 것: 달별 gross·net·turn(새로 산 비율)·held."""
    buy = (FEE + (SLIP if slip is None else slip)) * cost_mult
    held: set = set()
    rows, prev = [], None
    for n, t in enumerate(mk.me):
        src = mk.me[n - lag] if n - lag >= 0 else None
        if src is None or src not in scores:
            continue
        sell = buy + (tax_by_year or {}).get(t.year, SELL_TAX)
        s = scores[src]["score"].dropna()
        r = s.rank(pct=True)
        cb, cs, dead = mk.can_buy.loc[t], mk.can_sell.loc[t], mk.dead.loc[t]
        held = {c for c in held if not dead.get(c, True)}
        good = set(r.index[r > drop])
        enter = set(r.index[r > (back if back is not None else drop)])
        if allowed is not None:                                          # 순위는 전체 기준 그대로, 드는 대상만 좁힌다
            ok = set(allowed[t])
            good, enter = good & ok, enter & ok
        stay = held & good
        stuck = {c for c in held - good if not cs.get(c, False)}
        bought = {c for c in enter - held if cb.get(c, False)} if held else {c for c in good if cb.get(c, False)}
        sold = held - stay - stuck
        new = stay | stuck | bought
        if trades is not None:
            trades.append((t, sorted(bought), sorted(sold)))
        if not new:
            continue
        idx = sorted(new)
        if mask is not None:                                             # 가린 종목-달은 그달 비중에서 뺀다(진단용)
            hide = mask.loc[t]
            idx = [c for c in idx if not hide.get(c, False)] or idx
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


def ols_hac(y: np.ndarray, X: np.ndarray, lags: int = 3) -> tuple[np.ndarray, np.ndarray]:
    """최소제곱 회귀(상수항은 X에 넣어서 준다)와 Newey-West 표준오차의 t값. → (계수, t값)."""
    y, X = np.asarray(y, dtype=float), np.asarray(X, dtype=float)
    n, k = X.shape
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    u = y - X @ beta
    xu = X * u[:, None]
    S = xu.T @ xu
    for lag in range(1, lags + 1):
        g = xu[lag:].T @ xu[:-lag]
        S += (1 - lag / (lags + 1)) * (g + g.T)
    bread = np.linalg.inv(X.T @ X)
    cov = bread @ S @ bread * n / max(n - k, 1)
    return beta, beta / np.sqrt(np.diag(cov))


def lots_book(month: list[dict], *, n: int, capital: float, seed: int, screen: bool = True, stratify: bool = False, drop: float = 0.2, back: float = 0.3,
              tax_by_year: dict | None = None) -> dict:
    """정수 주 장부(설계 #134): 거르기 통과 종목에서 n개를 무작위로 뽑아 1주 단위로 든다. 비중 되돌리기 없음.
    month: 달마다 {t, rank(종목 번호 → 점수 순위 0~1, 후보가 아니면 NaN), px, R, can_buy, can_sell, dead, val20, sector} — 전부 같은 길이의 numpy 배열.
    screen=False(짝): 거르기 없이 후보 전체에서 뽑고 후보에서 빠질 때만 판다. 돌려주는 것: 달 순수익 배열과 요약(현금 비중·보유 수·회전율·최대 비중·거래대금 1% 안 비율)."""
    rng = np.random.default_rng(seed)
    cost = FEE + SLIP
    val: dict[int, float] = {}
    cash, nets, cash_w, held_n, turn, maxw, liq_ok, liq_all, no_buy = float(capital), [], [], [], [], [], 0, 0, 0
    for m in month:
        rank, px, R = m["rank"], m["px"], m["R"]
        tax = (tax_by_year or {}).get(m["t"].year, SELL_TAX)
        start = cash + sum(val.values())
        for c in list(val):                                             # 팔기
            gone = m["dead"][c]
            out = np.isnan(rank[c]) or (screen and rank[c] <= drop)
            if gone:
                cash += val.pop(c)                                      # 사라진 종목: 손실은 지난달 수익에 이미 들어 있다
            elif out and m["can_sell"][c]:
                cash += val.pop(c) * (1 - cost - tax)
        total = cash + sum(val.values())
        slot = total / n
        empty = n - len(val)
        bought = 0.0
        if empty > 0:
            pool = np.flatnonzero((rank > (back if screen else -1.0)) & (px <= slot))
            pool = pool[~np.isin(pool, list(val))] if val else pool
            no_buy += int(((rank > (back if screen else -1.0)) & ~(px <= slot)).sum())
            if stratify and len(pool):
                passed = np.flatnonzero(rank > (drop if screen else -1.0))
                sec, cnt = np.unique(m["sector"][passed], return_counts=True)
                raw = cnt / cnt.sum() * n
                tgt = np.floor(raw).astype(int)
                for i in np.argsort(-(raw - tgt), kind="stable")[: n - tgt.sum()]:
                    tgt[i] += 1
                need = dict(zip(sec.tolist(), tgt.tolist()))
                for c in val:
                    need[m["sector"][c]] = need.get(m["sector"][c], 0) - 1
                by = {}
                for c in rng.permutation(pool):
                    by.setdefault(m["sector"][c], []).append(int(c))
                picks = []
                for _ in range(empty):
                    cand = [s_ for s_ in by if by[s_]]
                    if not cand:
                        break
                    s_ = max(cand, key=lambda z: (need.get(z, 0), -z))
                    picks.append(by[s_].pop())
                    need[s_] = need.get(s_, 0) - 1
            else:
                picks = [int(c) for c in rng.permutation(pool)[:empty]]
            for c in picks:
                if not m["can_buy"][c]:
                    continue                                            # 상한가·거래 없음: 그 칸은 현금
                q = int(slot // (px[c] * (1 + cost)))                    # 칸 금액 안에서 비용까지 내고 살 수 있는 주 수
                spend = q * px[c] * (1 + cost)
                if q <= 0 or spend > cash:
                    continue
                cash -= spend
                val[c] = q * px[c]
                bought += q * px[c]
        after = cash + sum(val.values())
        for c, v in val.items():
            liq_all += 1
            liq_ok += int(v <= 0.01 * m["val20"][c])
        cash_w.append(cash / after if after > 0 else 1.0); held_n.append(len(val)); turn.append(bought / total if total > 0 else 0.0)
        maxw.append(max(val.values()) / after if val and after > 0 else 0.0)
        for c in val:
            r = R[c]
            val[c] *= 1 + (r if np.isfinite(r) else 0.0)
        nets.append((cash + sum(val.values())) / start - 1 if start > 0 else 0.0)
    return {"net": np.array(nets), "cash": float(np.mean(cash_w)), "held": float(np.mean(held_n)), "turn": float(np.mean(turn[1:])) if len(turn) > 1 else 0.0,
            "maxw": float(np.max(maxw)) if maxw else 0.0, "liq_ok": liq_ok / liq_all if liq_all else 1.0, "no_buy": no_buy / max(len(month), 1)}


def drift_book(month: list[dict], *, screen: bool = False, rebalance: str = "never", drop: float = 0.2, back: float = 0.3, slip: float | None = None,
               tax_by_year: dict | None = None, sweep_cash: bool = False) -> dict:
    """금액 단위 장부(설계 #138): 후보에 새로 들어온 종목만 사고, 후보에서 빠지거나(거르기면 순위 ≤ drop) 할 때만 판다.
    rebalance: never(안 되돌림) · quarter(3·6·9·12월 말 신호) · month(매달) — 되돌리는 달에는 사고팔 수 있는 보유 종목과 현금을 같은 금액으로 맞춘다.
    sweep_cash=True: 사고 남은 현금을 살 수 있는 보유 종목에 지금 비중대로 나눠 넣는다(비용 포함) — 거르기 쪽에만 현금이 쌓여 내린 장에서 유리해지는 것을 막는 비교용(판정 #140).
    month: experiments3.month_arrays의 달별 배열. 돌려주는 것: 달 순수익 배열, 평균 현금 비중·회전율·보유 수."""
    cost = FEE + (SLIP if slip is None else slip)
    val, cash = np.zeros(len(month[0]["rank"])) if month else np.zeros(0), 1.0
    nets, cash_w, turn, held_n = [], [], [], []
    for k, m in enumerate(month):
        rank, t = m["rank"], m["t"]
        tax = (tax_by_year or {}).get(t.year, SELL_TAX)
        start = cash + val.sum()
        held = val > 0
        dead = held & m["dead"]
        cash += val[dead].sum(); val[dead] = 0.0                         # ① 손실은 지난달 수익에 이미 들어 있다
        held = val > 0
        out = held & (np.isnan(rank) | ((rank <= drop) if screen else False)) & m["can_sell"]
        cash += val[out].sum() * (1 - cost - tax); val[out] = 0.0       # ② 판다
        held = val > 0
        enter = (rank > ((drop if k == 0 else back) if screen else -1.0)) & ~held & m["can_buy"]
        nb, traded = int(enter.sum()), float(0.0)
        if nb:                                                           # ③ 새로 들어온 종목만 산다
            per = min((cash + val.sum()) / (int(held.sum()) + nb), cash / (nb * (1 + cost)))
            val[enter] = per
            cash -= per * nb * (1 + cost)
            traded += per * nb
        if rebalance == "month" or (rebalance == "quarter" and t.month in (3, 6, 9, 12)):
            T = (val > 0) & m["can_buy"] & m["can_sell"]                 # ④ 사고팔 수 있는 보유 종목(+현금)을 같은 금액으로
            if T.sum():
                target = (val[T].sum() + cash) / T.sum()
                d = target - val[T]
                fee = np.where(d > 0, d * cost, -d * (cost + tax)).sum()
                val[T] = target - fee / T.sum()
                cash = 0.0
                traded += float(np.abs(d).sum()) / 2
        if sweep_cash and cash > 1e-12:
            T = (val > 0) & m["can_buy"]
            if T.sum():
                add = cash / (1 + cost)
                val[T] += add * val[T] / val[T].sum()
                traded += add
                cash = 0.0
        tot = cash + val.sum()
        cash_w.append(cash / tot if tot > 0 else 1.0); held_n.append(int((val > 0).sum())); turn.append(traded / tot if tot > 0 else 0.0)
        val *= 1 + np.where(np.isfinite(m["R"]), m["R"], 0.0)
        nets.append((cash + val.sum()) / start - 1 if start > 0 else 0.0)
    return {"net": np.array(nets), "cash": float(np.mean(cash_w)) if cash_w else 0.0, "turn": float(np.mean(turn[1:])) if len(turn) > 1 else 0.0,
            "held": float(np.mean(held_n)) if held_n else 0.0}


def cap_book(month: list[dict], *, slip: float | None = None, tax_by_year: dict | None = None) -> dict:
    """시가총액 비중 금액 장부(판정 #170): 새로 후보에 든 종목을 시총 비중만큼 사고 빠진 종목만 판다(되돌리지 않음 — 시총 가중은 값이 흘러가며 저절로 유지된다).
    `drift_book`과 같은 장부라 전략과 대우가 같다: **못 파는 종목은 계속 들고, 비용도 같은 표로 문다.** `bench_cap`(비용 0·후보에서 빠지면 멈춘 가격에 판 것으로 침)을
    앞으로의 측정에서 대신한다. month: `experiments3.month_arrays`의 달별 배열(mcap 포함)."""
    cost = FEE + (SLIP if slip is None else slip)
    val, cash = np.zeros(len(month[0]["rank"])) if month else np.zeros(0), 1.0
    nets, cash_w, held_n = [], [], []
    for m in month:
        rank, t = m["rank"], m["t"]
        tax = (tax_by_year or {}).get(t.year, SELL_TAX)
        start = cash + val.sum()
        dead = (val > 0) & m["dead"]
        cash += val[dead].sum(); val[dead] = 0.0                         # 손실은 지난달 수익에 이미 들어 있다
        out = (val > 0) & np.isnan(rank) & m["can_sell"]
        cash += val[out].sum() * (1 - cost - tax); val[out] = 0.0
        held = val > 0
        enter = ~np.isnan(rank) & ~held & m["can_buy"]
        w = np.where(held | enter, np.nan_to_num(m["mcap"]), 0.0)
        if enter.any() and w.sum() > 0:
            amt = (cash + val.sum()) * np.where(enter, w, 0.0) / w.sum()
            need = amt.sum() * (1 + cost)
            k = min(1.0, cash / need) if need > 0 else 0.0
            val[enter] = amt[enter] * k
            cash -= amt.sum() * k * (1 + cost)
        tot = cash + val.sum()
        cash_w.append(cash / tot if tot > 0 else 1.0); held_n.append(int((val > 0).sum()))
        val *= 1 + np.where(np.isfinite(m["R"]), m["R"], 0.0)
        nets.append((cash + val.sum()) / start - 1 if start > 0 else 0.0)
    return {"net": np.array(nets), "cash": float(np.mean(cash_w)) if cash_w else 0.0, "held": float(np.mean(held_n)) if held_n else 0.0}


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


def tstat_safe(x: pd.Series, nw_lags: int = 3) -> float:
    """판정용 t: 보통 t와 Newey-West t 중 절댓값이 작은 쪽(판정 #140 — 달마다 엇갈리는 차이 수익은 Newey-West가 더 크게 나온다)."""
    a, b = tstat(x), tstat(x, nw_lags)
    if not (a == a and b == b):
        return a if a == a else b
    return a if abs(a) <= abs(b) else b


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
    """달 초과수익의 우연 보정 샤프(DSR): n_trials번 시도 중 가장 좋은 것이 우연히 낼 샤프를 넘을 확률.
    trial_var(시도 간 샤프 분산)는 1/달 수보다 작으면 1/달 수를 쓴다. 라운드마다 값이 흔들리지 않게 앞으로는 trial_var=0(= 1/달 수)으로 통일한다(판정 #140)."""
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


# ------------------------------------------------------------------ 사건형 금액 장부(7차 설계 #221)
@dataclass
class BookCtx:
    """일 단위 장부에 쓰는 배열을 한 번 만들어 둔다(날짜 × 종목)."""
    dates: pd.DatetimeIndex
    R: np.ndarray            # 일수익(거래 없던 날 0)
    A: np.ndarray            # 등락률을 이어 붙인 지수(`panel.adj`)
    can_buy: np.ndarray      # 그날 종가에 살 수 있나(거래됨 · 상한가 마감 아님)
    can_sell: np.ndarray     # 그날 종가에 팔 수 있나(거래됨 · 하한가 마감 아님)
    gone_day: np.ndarray     # 종목이 사라졌다고 보는 날(마지막 줄 + wait). 사라지지 않았으면 아주 큰 수
    mcap: np.ndarray
    val20: np.ndarray        # 20일 평균 거래대금
    idle_ret: np.ndarray     # 쉬는 돈의 일수익: 전날 후보의 시가총액 가중(두 장부가 똑같이 쓴다)
    uni: object              # events.Universe
    _masks: dict = field(default_factory=dict)

    def mask(self, i: int) -> np.ndarray:
        if i not in self._masks:
            self._masks[i] = self.uni.mask(i)
        return self._masks[i]


def trade_flags(p: P.Panel) -> tuple[np.ndarray, np.ndarray]:
    """날마다 (살 수 있나, 팔 수 있나) — `Panel.limit_flags`와 같은 규칙을 모든 날에 한꺼번에."""
    tr = p.traded.to_numpy(dtype=bool)
    r, c = p.ret.to_numpy(), p.close.to_numpy()
    lim = np.where(p.dates < P.LIMIT_CHANGE, P.LIMIT_OLD, P.LIMIT_NEW)[:, None]
    with np.errstate(invalid="ignore"):
        up, dn = r >= lim, r <= -lim
        if p.high is not None:
            up &= p.high.to_numpy() == c
        if p.low is not None:
            dn &= p.low.to_numpy() == c
    return tr & ~np.nan_to_num(up, nan=False).astype(bool), tr & ~np.nan_to_num(dn, nan=False).astype(bool)


def book_ctx(p: P.Panel, uni, wait: int = 20) -> BookCtx:
    cb, cs = trade_flags(p)
    lst = (p.listed if p.listed is not None else p.traded).to_numpy(dtype=bool)
    n = len(p.dates)
    last = np.where(lst.any(axis=0), n - 1 - np.argmax(lst[::-1], axis=0), -1)
    gone = np.where((last >= 0) & (last + wait < n), last + wait, 10 ** 9)
    R = np.nan_to_num(p.ret.to_numpy(), nan=0.0)
    mc = p.mcap.to_numpy()
    idle = np.zeros(n)
    for d in range(1, n):
        m = uni.mask(d - 1)
        w = np.where(m, np.nan_to_num(mc[d - 1]), 0.0)
        idle[d] = float(w @ R[d] / w.sum()) if w.sum() > 0 else 0.0
    val20 = p.value.rolling(20, min_periods=1).mean().to_numpy()
    return BookCtx(p.dates, R, p.adj.to_numpy(), cb, cs, gone, mc, val20, idle, uni)


class _Book:
    def __init__(self):
        self.cash, self.slots = 1.0, []          # slot = [종목 번호 배열, 금액 배열, 파는 날, 사건 종목]

    def nav(self) -> float:
        return self.cash + sum(float(s[1].sum()) for s in self.slots)

    def step(self, ctx: BookCtx, d: int, cost: float, tax: float, gone_loss: float):
        self.cash *= 1 + ctx.idle_ret[d]
        keep = []
        for s in self.slots:
            idx, val, due = s[0], s[1], s[2]
            val *= 1 + ctx.R[d, idx]
            g = ctx.gone_day[idx] == d
            if g.any():
                self.cash += float(val[g].sum()) * (1 - gone_loss)
                val[g] = 0.0
            if d >= due:
                m = ctx.can_sell[d, idx] & (val > 0)
                extra = s[4] if len(s) > 4 else 0.0           # 거래대금 대비 큰 주문의 충격 비용(판정 #246 2-④)
                self.cash += float(val[m].sum()) * (1 - cost - extra - tax)
                val[m] = 0.0
            if (val > 0).any():
                keep.append(s)
        self.slots = keep

    def buy(self, idx: np.ndarray, w: np.ndarray, frac: float, due: int, cost: float, tag: int = -1) -> float:
        """평가액의 frac만큼(현금이 모자라면 있는 만큼) w 비중으로 산다 → 실제로 넣은 금액."""
        nav = self.nav()
        amt = min(frac * nav, max(self.cash, 0.0) / (1 + cost))
        if amt <= 0 or not len(idx):
            return 0.0
        self.slots.append([idx, amt * w / w.sum(), due, tag])
        self.cash -= amt * (1 + cost)
        return amt


def slot_book(ev: pd.DataFrame, ctx: BookCtx, *, hold: int, start_i: int, end_i: int, slots: int = 40, entry_lag: int = 1, base: str = "eq",
              slip: float | None = None, tax_by_year: dict | None = None, gone_loss: float = 0.5, seed: int | None = None,
              pool: pd.DataFrame | None = None, peer_fn=None, pick_fn=None, order_col: str = "sue_mc",
              impact: tuple[float, float, float] | None = None) -> dict:
    """사건 바구니(슬롯 40개, 사건 하나에 그날 평가액의 1/40) vs **같은 시점 기준선**(같은 날 같은 비율로 그날 후보 전체를 같은 비중 eq 또는 시총 cap).
    ev: 살 사건(열 ci·sig_i·sue_mc). 체결 = 신호일 + entry_lag거래일 종가, 판다 = 그로부터 hold거래일 뒤 종가(못 팔면 팔 수 있는 첫날).
    상한가·거래 없음이면 그 사건은 버린다(미루지 않는다). 같은 종목을 이미 들고 있으면 사지 않는다. 슬롯이 모자라면 sue_mc 큰 순(같으면 종목 순).
    seed가 있으면 대조(K7_RND): 날마다 pool(그날 사건 전부) 가운데 ev의 그날 건수만큼 무작위로 고른다.
    쉬는 돈은 두 장부 모두 `ctx.idle_ret`(전날 후보 시총 가중)을 똑같이 번다 — 차이는 '무엇을 샀나'에서만 나온다.
    8차: base="cell"이면 기준선은 peer_fn(ci, d)(칸 맞수)을 같은 비중으로 산다. pick_fn(ci, d)를 주면 사건 장부가 사건 종목 대신
    그 종목들을 같은 비중으로 산다(복제 바구니·무작위 칸 대조). 둘 다 없으면 7차와 똑같다.
    impact=(자본 원, 문턱, 추가 편도 비용): 사건 종목 주문(자본 × 넣은 비율)이 전날 20일 평균 거래대금의 문턱(예 5%)을 넘으면
    사고팔 때 추가 비용을 문다(사건 장부만, 스트레스용). 없으면 그대로.
    → 날별 평가액(사건·기준선), 매수·못 산 건수, 체결 진단(1억 주문 ÷ 20일 평균 거래대금)."""
    cost = FEE + (SLIP if slip is None else slip)
    E, B = _Book(), _Book()
    ev = ev.assign(entry=ev["sig_i"] + entry_lag)
    ev = ev[(ev["entry"] >= start_i) & (ev["entry"] <= end_i)]
    todays: dict[int, list] = {}
    if seed is None:
        for d, g in ev.sort_values(["entry", order_col, "ci"], ascending=[True, False, True]).groupby("entry", sort=False):
            todays[int(d)] = list(zip(g["ci"].astype(int), g["sig_i"].astype(int)))
    else:
        rng = np.random.default_rng(seed)
        pl = pool.assign(entry=pool["sig_i"] + entry_lag)
        need = ev.groupby("entry").size()
        for d, g in pl[pl["entry"].isin(need.index)].groupby("entry"):
            pick = rng.permutation(len(g))[:int(need[d])]
            todays[int(d)] = list(zip(g["ci"].to_numpy(int)[pick], g["sig_i"].to_numpy(int)[pick]))
    navE, navB = np.ones(end_i - start_i + 1), np.ones(end_i - start_i + 1)
    n = {"사건": int(len(ev)), "샀음": 0, "슬롯 부족": 0, "상한가·거래 없음": 0, "이미 보유": 0}
    liq = []
    for k, d in enumerate(range(start_i, end_i + 1)):
        tax = (tax_by_year or {}).get(ctx.dates[d].year, SELL_TAX)
        E.step(ctx, d, cost, tax, gone_loss)
        B.step(ctx, d, cost, tax, gone_loss)
        held = {int(s[3]) for s in E.slots}
        for ci, _sig in todays.get(d, []):
            if ci in held:
                n["이미 보유"] += 1
                continue
            if not ctx.can_buy[d, ci]:
                n["상한가·거래 없음"] += 1
                continue
            if len(E.slots) >= slots:
                n["슬롯 부족"] += 1
                continue
            navE_d = E.nav()
            mine = np.array([ci]) if pick_fn is None else np.asarray(pick_fn(ci, d), dtype=int)
            if pick_fn is not None:
                mine = mine[ctx.can_buy[d, mine]] if len(mine) else mine
                if not len(mine):
                    n["상한가·거래 없음"] += 1
                    continue
            extra = 0.0
            if impact is not None and pick_fn is None:
                cap_won, thr, add = impact
                v = ctx.val20[d - 1, ci]
                want = cap_won * min(navE_d / slots, max(E.cash, 0.0))
                if not v or v <= 0 or want / v > thr:
                    extra = add
                    n["충격 비용"] = n.get("충격 비용", 0) + 1
            amt = E.buy(mine, np.ones(len(mine)), 1.0 / slots, d + hold, cost + extra, tag=ci)
            if amt <= 0:
                n["슬롯 부족"] += 1
                continue
            if extra:
                E.slots[-1].append(extra)
            held.add(ci)
            n["샀음"] += 1
            if base == "cell":
                u = np.asarray(peer_fn(ci, d), dtype=int)
                u = u[ctx.can_buy[d, u]] if len(u) else u
            else:
                u = np.flatnonzero(ctx.mask(d - 1) & ctx.can_buy[d])
            w = np.ones(len(u)) if base in ("eq", "cell") else np.nan_to_num(ctx.mcap[d - 1, u])
            B.buy(u, w if w.sum() > 0 else np.ones(len(u)), amt / navE_d, d + hold, cost)
            v = ctx.val20[d - 1, ci]
            liq.append(1e8 / v if v and v > 0 else np.nan)
        navE[k], navB[k] = E.nav(), B.nav()
    idx = ctx.dates[start_i:end_i + 1]
    lq = np.array([x for x in liq if np.isfinite(x)])
    return {"nav": pd.Series(navE, index=idx), "nav_base": pd.Series(navB, index=idx), "n": n,
            "liq": {"중앙값": float(np.median(lq)) if len(lq) else None, "95%": float(np.quantile(lq, 0.95)) if len(lq) else None,
                    "최악": float(lq.max()) if len(lq) else None}}


def monthly(nav: pd.Series) -> pd.Series:
    """날별 평가액(첫날 전 1.0) → 달 수익(달 끝 기준)."""
    me = nav.groupby([nav.index.year, nav.index.month]).last()
    me.index = pd.DatetimeIndex([pd.Timestamp(y, m, 1) + pd.offsets.MonthEnd(0) for y, m in me.index])
    return me / me.shift(1).fillna(1.0) - 1


def _win(ctx: BookCtx, u: np.ndarray, e: int, x: int, gone_loss: float) -> np.ndarray:
    with np.errstate(invalid="ignore", divide="ignore"):
        r = ctx.A[x, u] / ctx.A[e, u] - 1
    g = (ctx.gone_day[u] > e) & (ctx.gone_day[u] <= x)
    return np.where(g, (1 + r) * (1 - gone_loss) - 1, r)


def event_car(ev: pd.DataFrame, ctx: BookCtx, *, h: int, lag: int = 1, gone_loss: float = 0.5, bench=None, pick=None) -> pd.DataFrame:
    """사건 연구(비용 전): 신호일 + lag거래일 종가 → +h거래일 종가의 수익 − 같은 창의 그날 후보(전날 기준) 같은 비중 평균.
    살 수 없던 사건(상한가·거래 없음)은 뺀다. → 열 car·entry(체결일)·ci.
    8차: bench(ci, e)를 주면 기준이 그 종목들(칸 맞수)의 같은 창 같은 비중 평균이다. pick(ci, e)를 주면 사건 종목 대신 그 종목들의 평균(무작위 대조).
    h가 음수면 체결일 전 창(e+h → e)을 잰다(해석용, 매매 불가)."""
    n = len(ctx.dates)
    out, cache = [], {}
    for ci, sig in zip(ev["ci"].astype(int), ev["sig_i"].astype(int)):
        e = sig + lag
        if e >= n or e < 1 or not ctx.can_buy[e, ci]:
            continue
        x = min(e + h, n - 1)
        if h < 0:
            e, x = e + h, e
            if e < 0:
                continue
        if isinstance(bench, str) and bench == "cap":            # 들고 있기 cap 대비(같은 창, 전날 후보 시총 가중)
            u = np.flatnonzero(ctx.mask(e - 1))
            w = np.nan_to_num(ctx.mcap[e - 1, u])
            ru = _win(ctx, u, e, x, gone_loss)
            ok = np.isfinite(ru) & (w > 0)
            rb = float(ru[ok] @ w[ok] / w[ok].sum()) if ok.any() else np.nan
            r = float(_win(ctx, np.array([ci]), e, x, gone_loss)[0])
            out.append((ctx.dates[sig + lag], r - rb, ci))
            continue
        if bench is not None or pick is not None:
            b = bench(ci, sig + lag) if bench is not None else None
            if b is not None and not len(b):
                continue
            rb = float(np.nanmean(_win(ctx, b, e, x, gone_loss))) if b is not None else None
            if rb is None:
                u = np.flatnonzero(ctx.mask(e - 1))
                rb = float(np.nanmean(_win(ctx, u, e, x, gone_loss)))
            if pick is not None:
                pk = pick(ci, sig + lag)
                if not len(pk):
                    continue
                r = float(np.nanmean(_win(ctx, np.asarray(pk), e, x, gone_loss)))
            else:
                r = float(_win(ctx, np.array([ci]), e, x, gone_loss)[0])
            out.append((ctx.dates[sig + lag], r - rb, ci))
            continue
        if (e, x) not in cache:
            u = np.flatnonzero(ctx.mask(e - 1))
            with np.errstate(invalid="ignore", divide="ignore"):
                ru = ctx.A[x, u] / ctx.A[e, u] - 1
            g = (ctx.gone_day[u] > e) & (ctx.gone_day[u] <= x)
            ru = np.where(g, (1 + ru) * (1 - gone_loss) - 1, ru)
            cache[(e, x)] = float(np.nanmean(ru)) if np.isfinite(ru).any() else np.nan
        r = ctx.A[x, ci] / ctx.A[e, ci] - 1
        if e < ctx.gone_day[ci] <= x:
            r = (1 + r) * (1 - gone_loss) - 1
        out.append((ctx.dates[e], r - cache[(e, x)], ci))
    return pd.DataFrame(out, columns=["entry", "car", "ci"])


def car_summary(c: pd.DataFrame) -> dict:
    """사건당 평균과, 체결 달별 평균의 t(사건이 마감일에 몰리므로 사건을 독립 표본으로 세지 않는다)."""
    if not len(c):
        return {"events": 0, "mean": None, "t": None}
    m = c.groupby(c["entry"].dt.to_period("M"))["car"].mean()
    return {"events": int(len(c)), "mean": float(c["car"].mean()), "months": int(len(m)), "t": tstat_safe(m) if len(m) > 2 else None}


# ------------------------------------------------------------------ 측정 도구: '그냥 들고 있기'와 비교(판정 #227 1번, 시도 아님)
def hold_bench(ctx: BookCtx, start_i: int, end_i: int) -> pd.DataFrame:
    """회전 비용 없이 그냥 들고 있는 기준선 2개의 날별 평가액: 전날 후보의 시가총액 가중(cap)·같은 비중(eq).
    비용·세금을 물리지 않는다 — 사건 장부(비용 냄)와 나란히 놓으면 매매로 잃는 돈이 그대로 보인다."""
    eq = np.zeros(end_i - start_i + 1)
    for k, d in enumerate(range(start_i, end_i + 1)):
        u = np.flatnonzero(ctx.mask(d - 1)) if d > 0 else np.array([], dtype=int)
        eq[k] = float(ctx.R[d, u].mean()) if len(u) else 0.0
    idx = ctx.dates[start_i:end_i + 1]
    cap = np.cumprod(1 + ctx.idle_ret[start_i:end_i + 1])
    return pd.DataFrame({"cap": cap, "eq": np.cumprod(1 + eq)}, index=idx)


def abs_report(book: dict, hold: pd.DataFrame, months: pd.DatetimeIndex | None = None) -> dict:
    """사건 장부의 **절대** 세후 수익(매매 비용·거래세를 이미 낸 평가액, 국내 양도세 0 가정)과 '그냥 들고 있기' 대비 차이.
    `slot_book`의 같은 시점 기준선은 같은 비용을 내서 차이에서 비용이 지워진다 — 이 표가 그 빈칸을 채운다."""
    r = monthly(book["nav"])
    rb = monthly(book["nav_base"])
    hc, he = monthly(hold["cap"]), monthly(hold["eq"])
    if months is not None:
        r, rb, hc, he = (x.reindex(months) for x in (r, rb, hc, he))
    out = {"장부": stats(r), "같은 시점 기준선(비용 냄)": stats(rb), "그냥 들고 있기 cap": stats(hc), "그냥 들고 있기 eq": stats(he),
           "장부 − 들고 있기 cap": excess_t(r, hc), "장부 − 들고 있기 eq": excess_t(r, he),
           "기준선 회전 비용(기준선 − 들고 있기 eq, 월)": excess_t(rb, he)["mean"]}
    return out


# ------------------------------------------------------------------ 측정 도구(판정 #233 1·2번, 시도 아님)
def season_stats(c: pd.DataFrame, cost: float | None = None) -> dict:
    """사건 연구를 '보고 시즌'(체결일의 달력 분기) 묶음으로 잰다. 사건이 마감일에 몰려 몇 건짜리 달이 t와 최소 검출 효과를 흔드는 문제(8차) 대신
    시즌마다 사건 수 가중 평균을 내고, 시즌 평균의 t와 2.8 × sd ÷ √시즌 수를 낸다. 사건을 모두 모은 평균(사건 수 가중)도 함께 낸다."""
    if not len(c):
        return {"events": 0, "seasons": 0, "mean": None, "t": None, "mde": None}
    s = c.groupby(c["entry"].dt.to_period("Q"))["car"].agg(["mean", "size"])
    m = s["mean"]
    sd = float(m.std(ddof=1)) if len(m) > 1 else None
    out = {"events": int(len(c)), "seasons": int(len(m)), "mean": float(m.mean()), "event_weighted": float(c["car"].mean()),
           "t": tstat_safe(m) if len(m) > 2 else None, "sd": sd, "mde": 2.8 * sd / np.sqrt(len(m)) if sd is not None else None,
           "events_per_season_median": float(s["size"].median())}
    if cost is not None:
        out["mean_minus_cost"] = out["mean"] - cost
    return out


def book_end(dates: pd.DatetimeIndex, window_end, hold: int, lag: int = 1) -> int:
    """장부를 끝낼 날: 구간 마지막 거래일 + 체결 지연 + 보유 기간. 개발 숫자가 그 뒤(검증 구간) 시장 수익을 보지 않게 자른다."""
    i = int(np.searchsorted(dates.values, np.datetime64(pd.Timestamp(window_end)), side="right")) - 1
    return int(min(i + lag + hold, len(dates) - 1))


# ------------------------------------------------------------------ 9차(설계 #235) 도구
def g_star(u: float, hold: int, gap: float = 0.093, cost: float = 0.0063) -> float:
    """사건 하나가 비용 전에 벌어야 하는 크기: 왕복 비용 + (S&P 원화 세후를 메울 연 차이) ÷ (1년 회전 수 × 슬롯이 찬 비율)."""
    turns = 252 / hold
    return float(cost + gap / (turns * max(u, 1e-9)))


def occupancy(ev: pd.DataFrame, ctx: BookCtx, *, hold: int, slots: int, start_i: int, end_i: int, entry_lag: int = 1,
              order_col: str = "sue_mc") -> dict:
    """수익 없이 슬롯 장부를 굴려 슬롯이 찬 비율 u와 못 산 사건 수를 낸다. 수익 배열(ctx.R·ctx.A)을 읽지 않는다 — 매매 가능 여부만."""
    e = ev.assign(entry=ev["sig_i"] + entry_lag)
    e = e[(e["entry"] >= start_i) & (e["entry"] <= end_i)].sort_values(["entry", order_col, "ci"], ascending=[True, False, True])
    by = {int(d): g["ci"].astype(int).tolist() for d, g in e.groupby("entry", sort=False)}
    held: dict[int, int] = {}
    occ, miss, bought = [], 0, 0
    for d in range(start_i, end_i + 1):
        for ci in [c for c, due in held.items() if d >= due and ctx.can_sell[d, c]]:
            del held[ci]
        for ci in by.get(d, []):
            if ci in held:
                continue
            if not ctx.can_buy[d, ci] or len(held) >= slots:
                miss += 1
                continue
            held[ci] = d + hold
            bought += 1
        occ.append(len(held) / slots)
    return {"u": float(np.mean(occ)) if occ else 0.0, "bought": bought, "missed": miss, "events": int(len(e))}


def exclusion_hold(ctx: BookCtx, bad: pd.DataFrame, *, base: str, days: int, start_i: int, end_i: int, entry_lag: int = 1,
                   slip: float | None = None, tax_by_year: dict | None = None) -> dict:
    """그냥 들고 있기(전날 후보 cap 또는 eq, 날마다 되돌림 — `hold_bench`와 같다)에서 사건 종목만 체결일 종가에 팔고 days거래일 뒤 종가에 다시 산다.
    파는 날은 수수료·슬리피지·거래세, 사는 날은 수수료·슬리피지를 그 종목 비중만큼 낸다. 뺀 돈은 남은 종목에 비중대로. 뺄 것이 없으면 hold_bench와 같다."""
    cost = FEE + (SLIP if slip is None else slip)
    n = ctx.R.shape[1]
    todays: dict[int, list] = {}
    for ci, sig in zip(bad["ci"].astype(int), bad["sig_i"].astype(int)):
        todays.setdefault(sig + entry_lag, []).append(ci)
    out = np.zeros(n, dtype=bool)
    back = np.full(n, -1)
    nav, navs, frac = 1.0, [], []
    for d in range(start_i, end_i + 1):
        m = ctx.mask(d - 1) if d > 0 else np.zeros(n, dtype=bool)
        w = np.where(m, np.nan_to_num(ctx.mcap[d - 1]) if base == "cap" else 1.0, 0.0)
        tot = w.sum()
        keep = m & ~out
        wk = w[keep].sum()
        if wk > 0:
            nav *= 1 + float(w[keep] @ ctx.R[d, keep] / wk)
        tax = (tax_by_year or {}).get(ctx.dates[d].year, SELL_TAX)
        ret_in = out & (back == d)
        if ret_in.any():
            nav -= nav * (w[ret_in].sum() / tot if tot > 0 else 0.0) * cost
            out[ret_in] = False
        for ci in todays.get(d, []):
            if m[ci] and not out[ci] and ctx.can_sell[d, ci] and tot > 0:
                nav -= nav * (w[ci] / tot) * (cost + tax)
                out[ci] = True
                back[ci] = d + days
        navs.append(nav)
        frac.append(float(w[out & m].sum() / tot) if tot > 0 else 0.0)
    idx = ctx.dates[start_i:end_i + 1]
    return {"nav": pd.Series(navs, index=idx), "뺀 비중 평균": float(np.mean(frac)) if frac else 0.0, "뺀 비중 최대": float(np.max(frac)) if frac else 0.0}


def hold_bench_monthly(ctx: BookCtx, start_i: int, end_i: int, *, base: str = "eq", slip: float | None = None,
                       tax_by_year: dict | None = None) -> pd.Series:
    """그냥 들고 있기의 '실제로 할 수 있는' 판(판정 #246 2-①): 달마다 마지막 거래일 종가에 그날 후보로 eq(또는 cap) 비중을 다시 맞추고,
    바꾼 만큼 수수료·슬리피지(산 쪽·판 쪽)와 판 쪽 거래세를 낸다. 사이에는 비중이 흘러간다. `hold_bench`(날마다 공짜로 되돌림)의 착시를 덜어낸다."""
    cost = FEE + (SLIP if slip is None else slip)
    n = ctx.R.shape[1]
    w = np.zeros(n)
    nav, out = 1.0, []
    dates = ctx.dates
    for d in range(start_i, end_i + 1):
        if w.sum() > 0:
            g = w * (1 + ctx.R[d])
            gone = ctx.gone_day == d
            g[gone] = 0.0
            nav *= g.sum() / w.sum() if w.sum() > 0 else 1.0
            w = g / g.sum() if g.sum() > 0 else g
        month_end = d == end_i or dates[d + 1].month != dates[d].month
        if month_end or w.sum() == 0:
            m = ctx.mask(d)
            tgt = np.where(m, np.nan_to_num(ctx.mcap[d]) if base == "cap" else 1.0, 0.0)
            tgt = tgt / tgt.sum() if tgt.sum() > 0 else tgt
            sold = np.clip(w - tgt, 0, None).sum()
            bought = np.clip(tgt - w, 0, None).sum()
            tax = (tax_by_year or {}).get(dates[d].year, SELL_TAX)
            nav *= 1 - sold * (cost + tax) - bought * cost
            w = tgt
        out.append(nav)
    return pd.Series(out, index=dates[start_i:end_i + 1])


def overlap_note(dates: pd.DatetimeIndex, window_end, end_i: int) -> dict:
    """장부가 구간 끝 뒤로 얼마나 이어졌나(판정 #246 2-③) — 결과 파일에 함께 적는다."""
    last = int(np.searchsorted(dates.values, np.datetime64(pd.Timestamp(window_end)), side="right")) - 1
    return {"구간 마지막 거래일": str(dates[last].date()), "장부 끝": str(dates[end_i].date()), "겹친 거래일": int(max(end_i - last, 0))}
