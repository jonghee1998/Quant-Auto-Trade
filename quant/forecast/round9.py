"""실험실 9차(Fable 설계 #116, 8차 판정 #114의 후속): ① 잘못 잰 직접 포지션 학습(P)을 잣대를 고쳐 한 번만 다시 잰다
② 느린 변동성 규칙(S) ③ 평균 노출을 S&P와 같게 맞춘 변동성 맞추기(N). 새 자료 없음. 주문 코드 없음.

고친 잣대: SHY를 뺀 초과수익 샤프 · 하루 늦춘 체결(w에 정한 노출이 w+1 종가부터 수익) · 평균 노출 1 벌점 λ = 5.
단계: 0 자료 → 1 예측력(P만) → 2 구조(평균 노출을 맞춘 뒤 남는 수익) → 3 세금 0 → 4 자격 6가지. 숫자는 계획 그대로.
"""
from __future__ import annotations

import time

import numpy as np
import pandas as pd

from quant.lab.metrics import beta_adjusted_alpha, deflated_sharpe_alpha
from quant.lab.splits import VALID_DRAWDOWNS

from . import features8 as F
from . import walk8 as W
from .round8 import (DEV_EPISODES, G12, G124, NOTE, Bench, Frame, Spec, _c, _pct, daily_frames, data_gate, dev_mask, episodes, rule1, rule2, rule3,  # noqa: F401
                     score8, sharpe_w, strip, verdict, windows_ok)
from .rules8 import BAND, E_HI, E_LO, Exposure, inv_vol_matched, vol_to_exposure

ROUND_NO = 9
PREV_TRIALS9 = 205
N_TRIALS9 = PREV_TRIALS9 + 16 + 6 + 3 + 2 + 5      # P2~P4 다시 학습 16 + P1 다시 재기 6 + S 3 + N 2 + 상한 1.0 쌍둥이 5 = 237
LAMBDA, MARGIN, N_CAP = 5.0, 0.05, 1.5
FIX = {"excess": [True], "mean_pen": [LAMBDA], "ann": [True], "delay": [1]}      # 고친 손실(지금 고정)
ROUND9: list[Spec] = [
    Spec("R9_P1", "P", "boostp", "부스팅이 다음 h일 SPY−SHY 초과수익을 예측해 노출을 정하면 고친 잣대로도 순 초과 샤프가 S&P 보유보다 0.05 이상 높다",
         _c(h=[21, 63, 126], groups=[G12, G124], depth=[3], lr=[0.05], trees=[150]), 1),
    Spec("R9_P2", "P", "pos_mlp", "비중을 직접 내는 MLP를 고친 손실로 학습하면 순 초과 샤프가 S&P 보유·252일 추세 규칙·부스팅보다 높다",
         _c(loss=["sharpe", "sortino"], tax=[False, True], groups=[G12, G124], net=["mlp"], kw=[{"kw": {"widths": (32, 16), "dropout": 0.1}}], **FIX), 1),
    Spec("R9_P3", "P", "pos_seq", "같은 고친 손실로 LSTM이 직접 비중을 내면 R9_P2보다 순 초과 샤프가 높다",
         _c(loss=["sharpe", "sortino"], tax=[False, True], net=["lstm"], window=[63], **FIX), 2),
    Spec("R9_P4", "P", "pos_seq", "LSTM 위에 자기주의 1층을 얹으면 R9_P3보다 순 초과 샤프가 높고 하락 뒤 반등 3개월의 평균 노출이 더 높다(덜 뒷북)",
         _c(loss=["sharpe", "sortino"], tax=[False, True], net=["lstm_attn"], window=[63], **FIX), 3),
]
BY_ID = {s.id: s for s in ROUND9}
# 규칙(학습 없음): (가설, 변동성 창, 띠, 평균 노출 맞춤 여부)
RULES = {
    "R9_S1": ("느린 변동성 규칙(63일 변동성 + 띠 0.30)은 빠른 규칙 BV0보다 세후 연수익이 0.5%p 이상 높고 최악 손실은 1%p 넘게 깊지 않다", 63, 0.30, False),
    "R9_S1a": ("(이웃·보고) 창은 21일 그대로 두고 띠만 0.30으로 넓혀도 BV0보다 세후 연수익이 0.5%p 이상 높다 = 이득이 '덜 움직임'에서 온다", 21, 0.30, False),
    "R9_S1b": ("(이웃·보고) 띠는 0.15 그대로 두고 창만 63일로 늘려도 BV0보다 세후 연수익이 0.5%p 이상 높다 = 이득이 '느린 신호'에서 온다", 63, BAND, False),
    "R9_N1": ("변동성 맞추기의 평균 노출을 1로 맞추면(21일·띠 0.15) 세금 0에서 S&P 대비 남는 수익(베타 보정 알파)이 양수이고 t ≥ 1.65다", 21, BAND, True),
    "R9_N2": ("같은 가설의 느린 판(63일·띠 0.30) — 평균 노출을 1로 맞춘 뒤에도 느린 쪽이 N1보다 점수가 높다", 63, 0.30, True),
}
NEIGH = {"R9_S1": ("R9_S1a", "R9_S1b"), "R9_N1": ("R9_N2",), "R9_N2": ("R9_N1",)}
ORDER9 = {"rule": 0, "boostp": 1, "pos_mlp": 2, "pos_seq": 3}
HALVES = (("2004-01-01", "2010-12-31"), ("2011-01-01", "2017-12-31"))


class Frame9(Frame):
    """8차 Frame에 하루 늦춘 주간 재료를 쓴다: w에 정한 노출이 w+1 종가 → 다음 주 w+1 종가 수익을 받는다."""

    def __init__(self, data: W.Data):
        super().__init__(data)
        aux = W.weekly_aux(data, "SPY", data.wpos, delay=1)
        self.aux = {k: pd.Series(v, index=self.dates[1:]) for k, v in aux.items()}

    def xnet(self, expo: pd.Series) -> pd.Series:
        """노출 경로의 주간 순수익(비용만) − 그 주 SHY 수익."""
        n = self.net(expo)
        return n - self.aux["shy"].reindex(n.index)


def xsharpe(fr: Frame9, expo: pd.Series) -> float:
    return sharpe_w(fr.xnet(expo))


def to_expo(m: pd.Series) -> pd.Series:
    return (E_LO + m).clip(E_LO, E_HI)


def metric9(spec: Spec, fr: Frame9):
    """조합 고르기 성적(낮을수록 좋음): −순 초과 샤프, 신경망(P2~P4)은 학습 손실과 같이 λ × (평균 노출 − 1)²을 더한다."""
    pen = LAMBDA if spec.kind != "boostp" else 0.0

    def f(m: pd.Series) -> float:
        e = to_expo(m.dropna())
        s = xsharpe(fr, e)
        return float("nan") if s != s else -s + pen * float((e.mean() - 1.0) ** 2)
    return f


def stitched9(spec: Spec, frames: dict[str, pd.DataFrame], fr: Frame9, period: str) -> dict:
    names = {c["name"] for c in spec.combos}
    fs = {n: f for n, f in frames.items() if n in names}
    metric = lambda n, m: metric9(spec, fr)(m)  # noqa: E731
    if period == "dev":
        return W.stitch(fs, metric, fr.data, W.DEV_YEARS, "2017-12-31")
    return W.stitch(fs, metric, fr.data, W.DEV_YEARS + W.VALID_YEARS, W.DATA_END, fixed_at=W.VALID_YEARS[0])


def gate_pred9(spec: Spec, st: dict, fr: Frame9, period: str) -> dict:
    """1단계(P만): 순 초과 샤프가 S&P 보유보다 0.05 이상 높고(5시드 평균 경로), 시드 4/5·블록 4/7에서 높고, 노출이 실제로 움직인다."""
    p = st["preds"]
    if p.empty:
        return {"pass": False, "why": "예측 없음"}
    vals = p.drop(columns="_combo")
    d = dev_mask(fr, vals.index, period)
    m = vals.mean(axis=1).reindex(d)
    e = to_expo(m)
    one = pd.Series(1.0, index=d)
    spy, sh = xsharpe(fr, one), xsharpe(fr, e)
    ss = [xsharpe(fr, to_expo(vals[c].reindex(d))) for c in vals.columns]
    years = [y for y in (W.DEV_YEARS if period == "dev" else W.VALID_YEARS) if y >= W.FIRST_SCORED]
    per, better = {}, 0
    for y in years:
        dd = d[(d.year >= y) & (d.year < y + 2)]
        a, b = xsharpe(fr, e.reindex(dd)), xsharpe(fr, one.reindex(dd))
        per[y] = {"model": a, "spy": b}
        better += int(a == a and b == b and a > b)
    sd, mean = float(e.std()), float(e.mean())
    nn = spec.kind != "boostp"
    stuck = bool(nn and mean < 0.85)
    ok = bool(sh == sh and sh >= spy + MARGIN and sum(x > spy for x in ss) >= 4 and better >= (4 if period == "dev" else 2) and sd >= 0.05 and not stuck)
    return {"pass": ok, "metric": "순 초과 샤프(비용만·하루 늦춤)", "model": sh, "base": spy, "gain": sh - spy, "seeds": ss, "seed_sd": float(np.std(ss)),
            "seeds_better": int(sum(x > spy for x in ss)), "blocks_better": better, "blocks": per, "expo_sd": sd, "expo_mean": mean, "stuck": stuck, "n": int(len(d))}


def gate_struct(B: Bench, bt: dict, period: str, cap: float, sso_ok: bool) -> dict:
    """2단계(전부): 세금 0·비용 1배에서 평균 노출을 맞춘 뒤 남는 수익이 있는가.
    일별 (전략 − 단기채) = α + β(S&P − 단기채), Newey-West 5: α > 0, t ≥ 1.65 · 앞·뒤 절반 각각 α > 0 · 같은 평균 노출 고정 혼합보다 연수익이 낮지 않고 최악 손실이 얕다."""
    m = bt["c1t0"]
    spy = B.spy(1.0, False).liq_nav
    halves = []
    if period == "dev":
        for a, z in HALVES:
            h = beta_adjusted_alpha(m["_liq"].loc[a:z], spy.loc[a:z], B.safe)
            halves.append(h["alpha"])
    ebar = float(m["_expo"].mean()) if len(m["_expo"]) else 1.0
    mix = lambda: Exposure("mix", pd.Series(dtype=float), cap=max(cap, ebar), sso_ok=sso_ok, lo=min(E_LO, ebar))  # noqa: E731
    mk = lambda: _Fixed(mix(), ebar)  # noqa: E731
    x0, x1 = B.measure(mk, 1.0, False), B.measure(mk, 1.0, True)
    vs_mix = bool(m["liq_cagr"] >= x0["liq_cagr"] and m["mdd"] > x0["mdd"])
    ok = bool(m["alpha"] == m["alpha"] and m["alpha"] > 0 and m["alpha_t"] >= 1.65 and all(h == h and h > 0 for h in halves) and vs_mix)
    return {"pass": ok, "alpha": m["alpha"], "t": m["alpha_t"], "beta": m["beta"], "halves": halves, "expo_mean": ebar, "vs_mix": vs_mix,
            "mix": {"tax0_cagr": x0["liq_cagr"], "tax0_mdd": x0["mdd"], "cagr": x1["liq_cagr"], "mdd": x1["mdd"]}}


class _Fixed:
    """같은 평균 노출 고정 혼합: 노출 ē를 한 번 잡고 띠 0.15 안에서는 그대로 둔다(Exposure의 규칙 그대로, 목표만 상수)."""

    def __init__(self, inner: Exposure, e: float):
        self.inner, self.e, self.name = inner, e, "mix"

    def weights(self, as_of, history):
        self.inner.expo = pd.Series({as_of: self.e})
        return self.inner.weights(as_of, history)

    @property
    def path(self):
        return self.inner.path


def rule_exposures(fr: Frame9, dates: pd.DatetimeIndex) -> dict[str, tuple[pd.Series, dict]]:
    spy = pd.Series(fr.data.close["SPY"], index=fr.data.index)
    lv = {n: np.log(F.rv(spy, n).clip(lower=1e-4)).reindex(dates) for n in (21, 63)}
    out = {"BV0": (vol_to_exposure(lv[21], fr.ref), {}), "BP0": (fr.bp0.reindex(dates), {})}
    for rid, (_, win, band, matched) in RULES.items():
        if matched:
            out[rid] = (inv_vol_matched(spy, win, dates, lo=E_LO, hi=N_CAP), {"band": band, "cap": N_CAP})
        else:
            out[rid] = (vol_to_exposure(lv[win], fr.ref), {"band": band})
    return out


def aggregate9(data: W.Data, store, px: pd.DataFrame, fx: pd.Series, *, period: str, div, sso_ok: bool, n_trials: int = N_TRIALS9, log=print) -> dict:
    """저장된 9차 예측(P)과 규칙(S·N)으로 관문·백테스트·자격을 계산한다. 예측 코드 버전·자료 날짜가 섞여 있으면 멈춘다."""
    fr = Frame9(data)
    B = Bench(px, fx, period, div)
    version, data_date = W.pred_version(), str(data.index[-1].date())
    rows, mixed = [], []
    d_all = fr.dates[(fr.dates >= pd.Timestamp(B.start) - pd.Timedelta(days=10)) & (fr.dates <= pd.Timestamp(B.end))]

    def run_bt(name, expo, kw, twin: bool) -> dict:
        cap = kw.get("cap", E_HI) if sso_ok else 1.0
        mk = lambda **o: Exposure(name, expo, sso_ok=sso_ok, **{**kw, "cap": cap, **o})  # noqa: E731
        bt = {"c1t0": B.measure(lambda: mk(), 1.0, False), "c1t1": B.measure(lambda: mk(), 1.0, True), "c2t1": B.measure(lambda: mk(), 2.0, True)}
        if twin:
            bt["cap1"] = B.measure(lambda: mk(cap=1.0), 1.0, True)
        return bt

    def finish(row, bt, kw):
        m = bt["c1t1"]
        row["bt"] = bt
        row["windows7"] = windows_ok(m["_liq"], B.spy(1.0, True).liq_nav) if period == "dev" else {}
        row["episodes"] = episodes(m, m["_liq"], B.spy(1.0, True).liq_nav, DEV_EPISODES if period == "dev" else VALID_DRAWDOWNS)
        row["score"] = score8(m)
        row["struct"] = gate_struct(B, bt, period, kw.get("cap", E_HI) if sso_ok else 1.0, sso_ok)
        t0 = bt["c1t0"]
        row["stage3"] = bool(t0["liq_cagr"] >= t0["bench_liq_cagr"] and t0["mdd"] > t0["bench_mdd"] and t0["mdd_usd"] > t0["bench_mdd_usd"])
        return row

    # --- 기준선과 규칙
    rx = rule_exposures(fr, d_all)
    for rid, (expo, kw) in rx.items():
        t0 = time.time()
        base = rid in ("BV0", "BP0")
        row = {"id": rid, "family": "P" if rid == "BP0" else ("N" if rid.startswith("R9_N") else "S"), "kind": "rule", "benchmark": base, "oracle": False,
               "hypothesis": {"BV0": "지난 21일 변동성 맞추기(띠 0.15) — S·N의 자", "BP0": "단순 추세 규칙(252일) — P의 자"}.get(rid) or RULES[rid][0], "_expo_kw": kw}
        finish(row, run_bt(rid, expo, kw, twin=rid == "R9_S1"), kw)
        rows.append(row)
        m = row["bt"]
        log(f"{rid}: 청산 {m['c1t1']['liq_cagr'] * 100:+.2f}% (S&P {m['c1t1']['bench_liq_cagr'] * 100:+.2f}%) · 세금 0 {m['c1t0']['liq_cagr'] * 100:+.2f}% · 최악 {m['c1t1']['mdd'] * 100:.0f}% · "
            f"알파 {row['struct']['alpha'] * 100:+.2f}% (t {row['struct']['t']:.2f}) 평균 노출 {row['struct']['expo_mean']:.2f} ({time.time() - t0:.0f}초)")
    # --- P 묶음(저장된 예측)
    for spec in ROUND9:
        row = {"id": spec.id, "family": "P", "kind": spec.kind, "benchmark": False, "oracle": False, "hypothesis": spec.hypothesis, "combos": len(spec.combos), "_expo_kw": {}}
        t0 = time.time()
        try:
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
            st = stitched9(spec, fs, fr, period)
            row["chosen"], row["combo_scores"] = st["chosen"], st["scores"]
            row["pred"] = gate_pred9(spec, st, fr, period)
            row["gate1"] = row["pred"]["pass"]
            expo = to_expo(st["preds"].drop(columns="_combo").mean(axis=1))
            finish(row, run_bt(spec.id, expo, {}, twin=True), {})
            row["_st"], row["_fs"] = st, fs
            log(f"{spec.id}: 순 초과 샤프 {row['pred']['model']:.3f} (S&P {row['pred']['base']:.3f}) 1단계 {'통과' if row['gate1'] else '미달'} · 평균 노출 {row['pred']['expo_mean']:.2f} · "
                f"청산 {row['bt']['c1t1']['liq_cagr'] * 100:+.2f}% 세금 0 {row['bt']['c1t0']['liq_cagr'] * 100:+.2f}% 최악 {row['bt']['c1t1']['mdd'] * 100:.0f}% ({time.time() - t0:.0f}초)")
        except Exception as ex:  # noqa: BLE001
            row["error"] = f"{type(ex).__name__}: {ex}"
            log(f"{spec.id}: {row['error']}")
        rows.append(row)
    by = {r["id"]: r for r in rows}

    def r1_of(expo, kw) -> bool:
        cap = kw.get("cap", E_HI) if sso_ok else 1.0
        return rule1(B.measure(lambda: Exposure("x", expo, sso_ok=sso_ok, **{**kw, "cap": cap})))

    if period == "dev":
        for r in rows:
            if "error" in r:
                continue
            closed = None
            if not r["benchmark"]:
                if r["family"] == "P" and not r.get("gate1"):
                    closed = "1단계(예측력)" + (" — 붙음" if (r.get("pred") or {}).get("stuck") else "")
                elif not r["struct"]["pass"]:
                    closed = "2단계(구조)"
                elif not r["stage3"]:
                    closed = "3단계(세금 0)"
            r["closed_at"] = closed
            m1, m2 = r["bt"]["c1t1"], r["bt"]["c2t1"]
            e = {"1": rule1(m1, m2), "2": rule2(m1), "3": rule3(r["windows7"])}
            if r["benchmark"]:
                e.update({"4": True, "5": True, "6": True})
            elif closed is None:
                if r["family"] == "P":
                    spec, st = BY_ID[r["id"]], r["_st"]
                    vals = st["preds"].drop(columns="_combo")
                    seeds_ok = [r1_of(to_expo(vals[c]), {}) for c in vals.columns]
                    e["4"], r["seed_rule1"] = sum(seeds_ok) >= 4, seeds_ok
                    bases = ["BP0"] + (["R9_P1"] if spec.kind != "boostp" else [])
                    e["5"] = all(r["score"] > by[b]["score"] for b in bases if b in by and "score" in by[b])
                    lo, hi = st["preds"].index[0], st["preds"].index[-1]
                    neigh = [r1_of(to_expo(r["_fs"][c["name"]].loc[lo:hi].mean(axis=1)), {}) for c in spec.combos]
                    e["6"], r["neighbors_rule1"] = sum(neigh) > len(neigh) / 2, neigh
                else:
                    e["4"] = True
                    e["5"] = bool(r["score"] > by["BV0"]["score"])
                    neigh = [rule1(by[n]["bt"]["c1t1"]) for n in NEIGH.get(r["id"], ()) if n in by]
                    e["6"], r["neighbors_rule1"] = (sum(neigh) > len(neigh) / 2 if neigh else None), neigh
            r["elig"] = e
            r["fails"] = [k for k, v in e.items() if v is False]
            r["eligible"] = closed is None and all(v is not False for v in e.values()) and all(k in e for k in ("4", "5", "6"))
    else:
        for r in rows:
            if "error" not in r:
                r["passes"] = pass_rules9(r, by)
    # --- DSR(시도 237)
    srs = [r["bt"][k]["alpha_sharpe_daily"] for r in rows if "bt" in r for k in ("c1t1", "cap1") if k in r["bt"]]
    srs = [x for x in srs if x == x]
    T = len(B.spy(1.0, True).liq_nav)
    var = max(float(np.var(srs, ddof=1)) if len(srs) >= 2 else 0.0, 1.0 / T)
    for r in rows:
        if "bt" not in r:
            continue
        m = r["bt"]["c1t1"]
        r["dsr_alpha"] = deflated_sharpe_alpha(m["_resid"], n_trials, var)
        if "passes" in r:
            r["passes"]["7"] = bool(m.get("alpha", 0) > 0 and r["dsr_alpha"] == r["dsr_alpha"] and r["dsr_alpha"] >= 0.95)
            r["verdict"] = verdict(r["passes"])
    for r in rows:
        r.pop("_fs", None)
        r.pop("_expo_kw", None)
    return {"rows": rows, "promote": promotion9(rows) if period == "dev" else None, "conclusions": conclusions(by) if period == "dev" else None, "mixed": mixed,
            "n_trials": n_trials, "trial_var": var, "pred_version": version, "data_date": data_date, "sso_ok": sso_ok}


def promotion9(rows: list[dict]) -> dict:
    """묶음마다 점수 1위 하나(P 1개 + 규칙 S·N 1개). 점수 차이 0.2%p 미만이면 단순한 쪽. S1a·S1b는 이웃이라 올리지 않는다."""
    out = {}
    for name, ok in (("P", lambda r: r["family"] == "P"), ("규칙", lambda r: r["id"] in ("R9_S1", "R9_N1", "R9_N2"))):
        pool = [r for r in rows if not r["benchmark"] and r.get("eligible") and ok(r)]
        if not pool:
            out[name] = None
            continue
        top = max(pool, key=lambda r: r["score"])
        near = [r for r in pool if top["score"] - r["score"] < 0.002]
        out[name] = min(near, key=lambda r: (ORDER9.get(r["kind"], 9), 1 if "attn" in str(r.get("chosen")) else 0, -r["score"]))["id"]
    return out


def conclusions(by: dict) -> dict:
    """올리기와 별개로 미리 정한 결론 규칙(가설 4·3·1)."""
    out = {}
    cg = lambda i: by[i]["bt"]["c1t1"]["liq_cagr"]  # noqa: E731
    if all(k in by and "bt" in by[k] for k in ("R9_S1", "R9_S1a", "BV0")):
        ok = cg("R9_S1") >= cg("BV0") + 0.005 and cg("R9_S1a") >= cg("BV0") + 0.005 and by["R9_S1"]["struct"]["pass"]
        out["가설 4(느린 규칙)"] = "인정 — S1·S1a 둘 다 BV0보다 세후 +0.5%p 이상이고 S1이 2단계를 넘음" if ok else "'V6는 우연'으로 확정 — 느린 변동성 규칙을 닫는다(다른 창·띠는 시도하지 않는다)"
    if all(k in by and "struct" in by[k] for k in ("R9_N1", "R9_N2")):
        ok = by["R9_N1"]["struct"]["pass"] or by["R9_N2"]["struct"]["pass"]
        out["가설 3(구조)"] = "남는 수익 있음 — N 묶음을 3·4단계로 본다" if ok else "'변동성에 맞춰 비중 조절' 틀 전체를 닫는다(규칙·모델 모두) — 덜 빠지는 건 주식을 덜 든 것일 뿐"
    nn = [by[k] for k in ("R9_P2", "R9_P3", "R9_P4") if k in by]
    if nn and all("error" not in r for r in nn):
        ok = any(r.get("gate1") and r["struct"]["pass"] for r in nn)
        out["가설 1(직접 포지션 학습)"] = "1·2단계를 넘은 것이 있음" if ok else "'ETF 가격·시장 지표만 넣은 직접 포지션 학습은 안 된다'로 닫는다 — 조합·손실·구조를 바꿔 다시 돌리지 않는다"
    elif nn:
        out["가설 1(직접 포지션 학습)"] = "판정 불가 — 학습이 끝나지 않은 실험이 있다"
    return out


def pass_rules9(r: dict, by: dict) -> dict:
    """검증 통과 기준 1~7(계획 그대로). 7은 집계 끝에서 채운다."""
    m1, m2 = r["bt"]["c1t1"], r["bt"]["c2t1"]
    less = sum(1 for v in r["episodes"].values() if v["s"] - v["spy"] >= 0.02)
    p = {"1": bool(m1["liq_cagr"] >= m1["bench_liq_cagr"] - 0.005 and m2["liq_cagr"] >= m2["bench_liq_cagr"] - 0.01), "2": rule2(m1), "3": less >= 2,
         "4": bool(m1.get("up_capture", 0) >= 0.90 and m1.get("down_capture", 9) <= 0.90 and m1.get("up_capture", 0) - m1.get("down_capture", 9) >= 0.10)}
    base = by.get("BP0" if r["family"] == "P" else "BV0")
    mix = r["struct"]["mix"]
    vs_base = base is None or r["benchmark"] or (m1["liq_cagr"] >= base["bt"]["c1t1"]["liq_cagr"] and m1["mdd"] > base["bt"]["c1t1"]["mdd"])
    p["5"] = bool(vs_base and m1["liq_cagr"] >= mix["cagr"] and m1["mdd"] > mix["mdd"])
    if r["benchmark"]:
        p["6"] = True
    elif r["family"] == "P":
        p["6"] = bool((r.get("pred") or {}).get("seeds_better", 0) >= 4)
    else:
        p["6"] = bool(r["struct"]["alpha"] == r["struct"]["alpha"] and r["struct"]["alpha"] > 0)
    p["7"] = None
    return p


def table9(res: dict, period: str, plan: int, gate0: dict, extra: dict) -> str:
    rows = res["rows"]
    L = [f"# 실험실 9차(8차 후속) — {'개발 2004~2017' if period == 'dev' else '검증 2018~2022'} (Fable 설계 #{plan})", "",
         f"1억·비용 1배, 청산 기준(그날 다 팔고 세금 낸 뒤)·원화. 누적 시도 {res['n_trials']}. 같은 개발 구간을 9번째 쓴다. {NOTE}", "",
         f"- 0단계 자료 관문: {'통과' if gate0['pass'] else '미달'} (SPY {gate0['spy_first']}, VIX {gate0['vix_first']})",
         f"- SSO: {'사용' if res['sso_ok'] else '검산 미확인 → 상한 1.0(N 묶음은 후보가 될 수 없다)'} · 예측 코드 버전 {res['pred_version']} · 자료 끝 {res['data_date']}", "",
         "## 1단계 예측력(P만): 순 초과 샤프(비용만 · SHY를 뺌 · 하루 늦춘 체결)", "",
         "| 실험 | 모델 | S&P 보유 | 차이(≥ 0.05) | 시드(S&P보다 높음) | 블록(높음) | 시드 흩어짐 | 평균 노출 | 노출 표준편차 | 관문 |", "|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        p = r.get("pred")
        if "error" in r:
            L.append(f"| {r['id']} | — | — | — | — | — | — | — | — | {r['error']} |")
        elif p and "model" in p:
            L.append(f"| {r['id']} | {p['model']:.3f} | {p['base']:.3f} | {p['gain']:+.3f} | {p['seeds_better']}/5 | {p['blocks_better']}/{len(p['blocks'])} | {p['seed_sd']:.3f} | "
                     f"{p['expo_mean']:.2f} | {p['expo_sd']:.2f} | {'통과' if p['pass'] else ('미달 — 붙음' if p.get('stuck') else '미달')} |")
    L += ["", "## 2단계 구조(세금 0·비용 1배): 평균 노출을 맞춘 뒤 남는 수익", "",
          "| 실험 | 알파(연) | t(≥ 1.65) | 베타 | 앞 절반 / 뒤 절반 알파 | 평균 노출 | 연수익 | 같은 평균 고정 혼합 | 최악(전략 / 혼합) | 관문 |", "|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        s = r.get("struct")
        if s:
            m = r["bt"]["c1t0"]
            L.append(f"| {r['id']} | {_pct(s['alpha'])} | {s['t']:.2f} | {s['beta']:.2f} | {' / '.join(_pct(h) for h in s['halves']) or '—'} | {s['expo_mean']:.2f} | {_pct(m['liq_cagr'])} | "
                     f"{_pct(s['mix']['tax0_cagr'])} | {_pct(m['mdd'], 0)} / {_pct(s['mix']['tax0_mdd'], 0)} | {'통과' if s['pass'] else '미달'}{' (자)' if r['benchmark'] else ''} |")
    L += ["", "## 수익과 자격" if period == "dev" else "## 수익과 통과", "",
          "| 실험 | 세금 0 | 비용 + 세금 | 비용 2배 | S&P(세금 0 / 세후) | 최악 원화/달러 | S&P 최악 | 상한 1.0 | 연 매매 | 점수 | DSR | 어디서 닫혔나 | 못 넘은 번호 |",
          "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        if "bt" not in r:
            continue
        b = r["bt"]
        m = b["c1t1"]
        if period == "dev":
            tail = "자" if r["benchmark"] else (r.get("closed_at") or ("자격 충족" if r.get("eligible") else "4단계(자격) 미달"))
            fails = ",".join(r.get("fails", []))
        else:
            tail, fails = r.get("verdict", "—"), ",".join(k for k, v in (r.get("passes") or {}).items() if v is False)
        L.append(f"| {r['id']} | {_pct(b['c1t0']['liq_cagr'])} | {_pct(m['liq_cagr'])} | {_pct(b['c2t1']['liq_cagr'])} | {_pct(b['c1t0']['bench_liq_cagr'])} / {_pct(m['bench_liq_cagr'])} | "
                 f"{_pct(m['mdd'], 0)} / {_pct(m['mdd_usd'], 0)} | {_pct(m['bench_mdd'], 0)} / {_pct(m['bench_mdd_usd'], 0)} | {_pct(b['cap1']['liq_cagr']) if 'cap1' in b else '—'} | "
                 f"{m.get('moves_per_year', float('nan')):.1f} | {_pct(r.get('score'))} | {r.get('dsr_alpha', float('nan')):.2f} | {tail} | {fails or '—'} |")
    eps = next((list(r["episodes"]) for r in rows if "episodes" in r), [])
    L += ["", "## 하락 때 노출(뒷북인지)", "", "| 실험 | " + " | ".join(eps) + " |", "|---|" + "---|" * len(eps)]
    for r in rows:
        if "episodes" in r:
            L.append(f"| {r['id']} | " + " | ".join(f"{_pct(v['s'], 0)} (S&P {_pct(v['spy'], 0)}), 노출 {v['expo_in']:.2f} → 반등 때 {v['expo_after']:.2f}"
                                                   if v.get("expo_in") is not None and v.get("expo_after") is not None else "—" for v in r["episodes"].values()) + " |")
    if res.get("promote") is not None:
        L += ["", f"## 검증으로 올리기: P 묶음 → {res['promote'].get('P') or '없음'} · 규칙 묶음(S·N) → {res['promote'].get('규칙') or '없음'}"]
    if res.get("conclusions"):
        L += ["", "## 미리 정한 결론 규칙", ""] + [f"- **{k}**: {v}" for k, v in res["conclusions"].items()]
    L += ["", "## 그 밖", ""] + [f"- {k}: {v}" for k, v in extra.items()]
    return "\n".join(L) + "\n"
