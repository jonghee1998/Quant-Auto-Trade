"""16차(Fable 설계 #331) 얼린 ML 장부 줄 P3_RIDGE·P4_HGB의 학습(1회): lab-kr `ids=R16_TRAIN` — 시도 0, 학습 구간 수익은 내지 않는다.

- 그릇 4개: U(미국 시장) · NDX(10산업 HiTec) · HDIV(D/P 상위 30%) · QUAL(OP 상위 30%) — 켄 프렌치 값 가중 대리 다리, 1963-07~2025-06.
- 특성(그릇 s, 달말 t, R = ln(s 수준) − ln(U 수준)): 상대수익 1·3·6개월, 12-1개월, 상대 변동성 3개월(일 ΔR의 표준편차 × √252)·12개월(달 ΔR × √12).
  HDIV는 켄 프렌치에 일 자료가 없어 3개월 상대 변동성이 늘 빈 값(학습·실시간 모두 같은 규칙 → 표준화 뒤 0).
- 라벨: 다음 달 상대수익 R(t+1) − R(t). 라벨 달 ≤ 2025-06(봉인 전)만 — 넘으면 멈춘다. U는 기준이라 예측 0(학습 안 함).
- 모델: 릿지(α = 10) · HistGradientBoosting(깊이 3, 학습률 0.05, 200회, 잎 최소 50, 시드 5개 평균). 표준화는 학습 자료로만, 결측 0.
- 얼리기: 릿지 계수와 부스팅 나무 마디를 JSON으로 꺼내(사이킷런 판이 바뀌어도 같은 예측) R2 `ledger/r16/models/ml16.json`에 두고
  SHA-256을 `manifest.json`에 적는다. 꺼낸 나무로 다시 계산한 예측이 사이킷런 예측과 같은지 학습 때 확인한다.
"""
from __future__ import annotations

import hashlib
import json
import math
import time

import numpy as np
import pandas as pd

PLAN_ISSUE = 331
SLEEVES = ("NDX", "HDIV", "QUAL")
FEATS = ["r1", "r3", "r6", "r12_1", "rv3", "rv12"]
FIRST = pd.Period("1963-07", "M")
LABEL_LAST = pd.Period("2025-06", "M")
KF_M, KF_D = "F-F_Research_Data_Factors", "F-F_Research_Data_Factors_daily"
PROXY = {"NDX": ("10_Industry_Portfolios", "10_Industry_Portfolios_daily", "HiTec"),
         "HDIV": ("Portfolios_Formed_on_D-P", None, "Hi 30"),
         "QUAL": ("Portfolios_Formed_on_OP", "Portfolios_Formed_on_OP_Daily", "Hi 30")}
RIDGE_ALPHA = 10.0
HGB = {"max_depth": 3, "learning_rate": 0.05, "max_iter": 200, "min_samples_leaf": 50}
SEEDS = 5
SEED = 20261203
MODEL = "ledger/r16/models/ml16.json"
MANIFEST = "ledger/r16/models/manifest.json"


# ---------------------------------------------------------------- 특성(학습·실시간 같은 함수)

def features(month_lv: pd.DataFrame, day_lv: pd.DataFrame | None, sleeves=SLEEVES, no_daily=("HDIV",)) -> pd.DataFrame:
    """month_lv: 달(Period) × ['U', 그릇...] 달말 수준. day_lv: 날 × 같은 열 일 수준(없으면 rv3 빈 값).
    반환: (달, 그릇) 줄 × FEATS. 상대값만 쓰므로 모든 열에 같은 배수(환율)를 곱해도 같다."""
    rows = []
    lm = np.log(month_lv)
    for s in sleeves:
        if s not in lm:
            continue
        R = lm[s] - lm["U"]
        f = pd.DataFrame({"r1": R - R.shift(1), "r3": R - R.shift(3), "r6": R - R.shift(6), "r12_1": R.shift(1) - R.shift(12),
                          "rv12": (R - R.shift(1)).rolling(12, min_periods=12).std() * math.sqrt(12)})
        if day_lv is not None and s in day_lv and s not in no_daily:
            dR = (np.log(day_lv[s]) - np.log(day_lv["U"])).diff()
            v = dR.rolling(63, min_periods=63).std() * math.sqrt(252)
            last = pd.Series(v.index, index=v.index).groupby(v.index.to_period("M")).max()   # 달의 마지막 날 값 그대로(빈 값이면 빈 값 — 앞날 값으로 메우지 않음, Codex #332)
            f["rv3"] = pd.Series(v.loc[last.to_numpy()].to_numpy(), index=last.index).reindex(f.index)
        else:
            f["rv3"] = np.nan
        f["sleeve"] = s
        rows.append(f[FEATS + ["sleeve"]])
    out = pd.concat(rows)
    out.index.name = "month"
    return out.reset_index()


def labels(month_lv: pd.DataFrame, sleeves=SLEEVES) -> pd.DataFrame:
    lm = np.log(month_lv)
    parts = []
    for s in sleeves:
        R = lm[s] - lm["U"]
        parts.append(pd.DataFrame({"month": R.index, "sleeve": s, "y": (R.shift(-1) - R).to_numpy()}))
    return pd.concat(parts, ignore_index=True)


# ---------------------------------------------------------------- 켄 프렌치 대리 다리

def proxy_levels(raw: dict) -> tuple[pd.DataFrame, pd.DataFrame]:
    """달말 수준(달 × U·NDX·HDIV·QUAL)과 일 수준(날 × U·NDX·QUAL), 1963-07~2025-06만."""
    from quant.ingest.french import wide

    from .round13 import vw_section
    fm = wide(raw[KF_M], None, "M")
    fm.columns = [str(c).strip() for c in fm.columns]
    fd = wide(raw[KF_D], None, "D")
    fd.columns = [str(c).strip() for c in fd.columns]
    rm = pd.DataFrame({"U": fm["Mkt-RF"] + fm["RF"]})
    rm.index = pd.DatetimeIndex(rm.index).to_period("M")
    rd = pd.DataFrame({"U": fd["Mkt-RF"] + fd["RF"]})
    for s, (fmn, fdn, col) in PROXY.items():
        lg = raw[fmn]
        w = wide(lg, vw_section(lg, "M"), "M")
        w.columns = [str(c).strip() for c in w.columns]
        x = w[col]
        x.index = pd.DatetimeIndex(x.index).to_period("M")
        rm[s] = x
        if fdn:
            ld = raw[fdn]
            wd = wide(ld, vw_section(ld, "D"), "D")
            wd.columns = [str(c).strip() for c in wd.columns]
            rd[s] = wd[col]
    rm = rm.loc[FIRST:LABEL_LAST]
    rd = rd.loc[FIRST.to_timestamp():LABEL_LAST.to_timestamp(how="end")]
    return (1 + rm).cumprod(), (1 + rd).cumprod()


def panel(raw: dict) -> pd.DataFrame:
    ml, dl = proxy_levels(raw)
    f = features(ml, dl)
    y = labels(ml)
    t = f.merge(y, on=["month", "sleeve"], how="left")
    t["label_month"] = t["month"] + 1
    if (t.dropna(subset=["y"])["label_month"] > LABEL_LAST).any():
        raise RuntimeError("학습 컷: 라벨 달이 2025-06을 넘는다 — 멈춤")
    return t


# ---------------------------------------------------------------- 학습·얼리기·예측(JSON)

def _std(tr: pd.DataFrame) -> tuple[dict, dict]:
    mu = tr[FEATS].mean()
    sd = tr[FEATS].std().replace(0, 1.0).fillna(1.0)
    return {k: float(v) if np.isfinite(v) else 0.0 for k, v in mu.items()}, {k: float(v) for k, v in sd.items()}


def design_matrix(df: pd.DataFrame, mu: dict, sd: dict) -> np.ndarray:
    X = (df[FEATS] - pd.Series(mu)) / pd.Series(sd)
    return X.fillna(0.0).to_numpy(dtype=float)


def _trees(model) -> dict:
    """HistGradientBoostingRegressor의 나무 마디를 JSON으로(사이킷런 내부 배열 — 학습 때 예측이 같은지 확인한다)."""
    trees = []
    for it in model._predictors:                                            # noqa: SLF001 — 얼리기 위해 내부 배열을 읽는다
        for p in it:
            nd = p.nodes
            trees.append({"feature": nd["feature_idx"].astype(int).tolist(), "thr": nd["num_threshold"].astype(float).tolist(),
                          "left": nd["left"].astype(int).tolist(), "right": nd["right"].astype(int).tolist(),
                          "leaf": nd["is_leaf"].astype(bool).tolist(), "value": nd["value"].astype(float).tolist(),
                          "miss_left": nd["missing_go_to_left"].astype(bool).tolist()})
    base = float(np.ravel(model._baseline_prediction)[0])                  # noqa: SLF001
    return {"baseline": base, "trees": trees}


def _tree_predict(t: dict, x: np.ndarray) -> float:
    i = 0
    while not t["leaf"][i]:
        v = x[t["feature"][i]]
        go_left = t["miss_left"][i] if np.isnan(v) else v <= t["thr"][i]
        i = t["left"][i] if go_left else t["right"][i]
    return t["value"][i]


def hgb_predict(h: dict, X: np.ndarray) -> np.ndarray:
    return np.array([h["baseline"] + sum(_tree_predict(t, x) for t in h["trees"]) for x in X])


def predict(model: dict, df: pd.DataFrame, which: str) -> np.ndarray:
    X = design_matrix(df, model["mu"], model["sd"])
    if which == "ridge":
        return X @ np.array(model["ridge"]["coef"]) + model["ridge"]["intercept"]
    if which == "hgb":
        return np.mean([hgb_predict(h, X) for h in model["hgb"]], axis=0)
    raise ValueError(which)


def canonical(model: dict) -> bytes:
    return json.dumps(model, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def sha256(model: dict) -> str:
    return hashlib.sha256(canonical(model)).hexdigest()


def train(tab: pd.DataFrame, seeds: int = SEEDS) -> tuple[dict, dict]:
    """얼린 모델(JSON)과 보고(표본 수·특성 평균 — 수익 없음)."""
    from sklearn.ensemble import HistGradientBoostingRegressor
    from sklearn.linear_model import Ridge
    tr = tab.dropna(subset=["y"])
    tr = tr[tr[["r1", "r3", "r6", "r12_1", "rv12"]].notna().all(axis=1)]
    if (tr["label_month"] > LABEL_LAST).any():
        raise RuntimeError("학습 컷 위반")
    mu, sd = _std(tr)
    X, y = design_matrix(tr, mu, sd), tr["y"].to_numpy(dtype=float)
    r = Ridge(alpha=RIDGE_ALPHA).fit(X, y)
    hs = []
    for s in range(seeds):
        m = HistGradientBoostingRegressor(random_state=SEED + s, **HGB).fit(X, y)
        h = _trees(m)
        if not np.allclose(hgb_predict(h, X[:200]), m.predict(X[:200]), atol=1e-10):
            raise RuntimeError("꺼낸 나무 예측이 사이킷런과 다르다 — 멈춤")
        hs.append(h)
    model = {"plan": PLAN_ISSUE, "feats": FEATS, "sleeves": list(SLEEVES), "label_last": str(LABEL_LAST), "mu": mu, "sd": sd,
             "ridge": {"coef": [float(c) for c in r.coef_], "intercept": float(r.intercept_), "alpha": RIDGE_ALPHA}, "hgb": hs,
             "hgb_params": HGB | {"seeds": seeds}}
    rep = {"samples": int(len(tr)), "months": [str(tr["month"].min()), str(tr["month"].max())], "label_last": str(tr["label_month"].max()),
           "feat_means": {k: round(v, 6) for k, v in mu.items()}, "trees": sum(len(h["trees"]) for h in hs)}
    return model, rep


def load_model(store) -> tuple[dict | None, str | None]:
    man = store.get_json(MANIFEST, None) if store is not None else None
    b = store.get(MODEL) if store is not None else None
    if not man or not b:
        return None, None
    model = json.loads(b)
    h = sha256(model)
    if h != man.get("sha256"):
        raise RuntimeError("16차 모델: 저장된 해시와 다르다 — 멈춤")
    return model, h


def run(store, *, sha: str, out, log=print) -> int:
    """R16_TRAIN: 학습 1회 → R2에 얼려 둔다. 이미 있으면 다시 학습하지 않는다(설계: 학습 1회)."""
    t0 = time.time()
    if store.get_json(MANIFEST, None):
        print(f"16차 모델이 이미 있다(SHA-256 {store.get_json(MANIFEST)['sha256'][:16]}…) → 다시 학습하지 않는다")
        return 0
    from quant.ingest import french as F
    raw = {k: F.load(store, k) for k in {KF_M, KF_D} | {f for v in PROXY.values() for f in v[:2] if f}}
    miss = [k for k, v in raw.items() if v is None]
    if miss:
        print(f"켄 프렌치 파일 없음: {sorted(miss)} → 멈춤")
        return 1
    model, rep = train(panel(raw))
    h = sha256(model)
    store.put(MODEL, canonical(model))
    store.put_json(MANIFEST, {"sha256": h, "plan": PLAN_ISSUE, "code": sha, "trained_at": pd.Timestamp.now(tz="UTC").isoformat(timespec="seconds"),
                              **rep})
    md = (f"# 16차 얼린 ML 학습(시도 0, 학습 구간 수익 없음) · 코드 {sha} · {time.time() - t0:.0f}초\n\n"
          f"- SHA-256 `{h}`\n- 표본 {rep['samples']}줄(그릇 3 × 달), 달 {rep['months'][0]}~{rep['months'][1]}, 마지막 라벨 달 {rep['label_last']}\n"
          f"- 특성 평균(표준화 값): {json.dumps(rep['feat_means'], ensure_ascii=False)}\n- 부스팅 나무 {rep['trees']}개(시드 {SEEDS}개)\n")
    (out / "r16_train.md").write_text(md)
    print(md)
    return 0
