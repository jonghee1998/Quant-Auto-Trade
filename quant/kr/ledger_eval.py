"""주문 없는 장부의 평가(Fable 설계 #172): 달 수익 36개가 다 찬 뒤 **한 번**. python -m quant.kr.ledger_eval

이 파일은 장부를 시작하기 **전에** 고정해 둔다 — '결과를 본 뒤 잣대를 만들었다'는 의심을 없애려는 것이다. 통과 기준은 `docs/LEDGER_EVAL.md`와 같다.
순서: ① 달 수·자료 관문을 **건수만으로** 확인(미달이면 수익을 계산하지 않고 멈춘다) ② **잠금을 먼저 쓴다** ③ 그다음에야 수익을 계산한다.
잠금이 있는데 결과가 없으면(중간에 죽음) 사람이 이유를 적어 넘긴 경우에만 다시 돌고, 그 사실이 결과에 남는다.

판정은 두 겹이다. 실력(S): PL_C1 − PL_BH(한국 안에서 고르는 힘) — 통계로 판정하는 유일한 줄. 쓸모(U): S&P 80% + PL_C1 20%가
S&P 100%보다, 그리고 S&P 80% + 한국 지수형(PL_CAP) 20%보다 나은가. '혼자서 S&P를 이김'은 합격 조건이 아니다(숫자는 적는다).
"""
from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from quant import dbconn

from . import lab as L
from . import ledger as G
from .experiments5 import alpha_on, crisis_window, drop_crisis

N_FIRST, N_SECOND = 36, 60                       # 첫 평가 36달. 애매·실력만이면 60달에서 한 번 더(마지막)
S1_MEAN, S1_T, S1_T_SECOND = 0.0040, 2.0, 2.2    # 5차 설계 #159의 '재현' 문턱 그대로 · 두 번째는 t 2.2
CLOSE_HALF = 0.0055                              # 닫음: 평균 + 1.28 × 표준오차 < +0.55%p(과거 크기의 절반에도 못 미친다고 90% 확신)
MDD_GAP, CAP_GAP = -0.03, 0.0020
MAX_LATE_MONTHS, LATE_DAYS, SURVIVOR_GAP = 4, 15, 0.10
MIX_W, EXTRA_SLIP = 0.80, L.SLIP                 # 섞는 비율 · 슬리피지 2배 = 0.15%를 한 번 더
TRIALS = 339                                     # 누적 336 + 판정 줄 2개(S·U) + 보고 전용 실적 칸 1(판정 #216)
DIV_TAX = 0.15                                   # S&P 배당세


class EvalStop(RuntimeError):
    """평가를 열면 안 되는 상황. 수익을 계산하기 전에 멈춘다."""


# ------------------------------------------------------------------ 자료(건수만)
def load_summaries(store, start_month: str, n: int) -> list[dict]:
    """시작 달부터 n + 1달의 요약. 달 수익 n개에는 장부 n + 1달이 필요하다(마지막 달은 값 매기기에만 쓴다)."""
    out, m = [], start_month
    for _ in range(n + 1):
        s = store.get_json(f"{G.ROOT}/{m}.json", None)
        if s is None:
            raise EvalStop(f"아직 평가할 수 없다 — 달 수익 {n}개 중 {max(len(out) - 1, 0)}개만 찼다(다음에 필요한 장부: {m})")
        out.append(s)
        m = G.shift_ym(m, 1)
    return out


def survivor_gap(store, summaries: list[dict], alive: set | None) -> dict:
    """재무 생존 편향: 장부 기간에 사라진 후보와 살아남은 후보의 '신호일 재무 보유율' 차이. alive = 평가 시점에 아직 줄이 있는 종목."""
    if alive is None:
        return {"pass": False, "note": "지금 살아 있는 종목 목록이 없어 확인하지 못했다"}
    gone, live = [], []
    for s in summaries:
        df = store.get_frame(f"{G.ROOT}/{s['month']}.parquet")
        u = df[df["kind"] == "univ"] if df is not None else None
        if u is None or not len(u):
            continue
        has = (u["amount"].astype(int) & 1).astype(bool).to_numpy()          # 최근 4분기 영업이익이 있었나
        g = ~u["code"].isin(alive).to_numpy()
        if g.any():
            gone.append(float(has[g].mean()))
        if (~g).any():
            live.append(float(has[~g].mean()))
    if not gone:
        return {"pass": True, "note": "장부 기간에 사라진 후보가 없다"}
    a, b = float(np.mean(gone)), float(np.mean(live)) if live else float("nan")
    return {"사라진 후보 재무 보유율": a, "살아남은 후보 재무 보유율": b, "차이": b - a, "pass": bool(abs(b - a) <= SURVIVOR_GAP)}


def data_gates(summaries: list[dict], survivor: dict) -> dict:
    """평가를 열기 전 자료 관문 — 전부 건수만으로 확인한다."""
    late = [s["month"] for s in summaries if s.get("late_days", 0) > LATE_DAYS]
    cover = min(min(s["cover"].values()) for s in summaries)
    versions = sorted({s.get("rules_version") for s in summaries})
    g = {"달 수익": len(summaries) - 1, "재무 보유율 최저": cover, "늦게 채운 달(15거래일 초과)": len(late), "규칙 판": versions, "재무 생존 편향": survivor}
    g["pass"] = bool(cover >= G.MIN_COVER and len(late) <= MAX_LATE_MONTHS and len(versions) == 1 and survivor.get("pass"))
    return g


# ------------------------------------------------------------------ 잠금(수익을 계산하기 전에)
def lock(store, n: int, today: str, commit: str, reason: str | None) -> dict:
    name, done = f"{G.ROOT}/eval-lock-{n}.json", store.get_json(f"{G.ROOT}/eval-result-{n}.json", None)
    if done is not None:
        raise EvalStop(f"{n}달 평가는 이미 끝났다 — 한 번만 한다")
    cur = store.get_json(name, None)
    if cur is not None and not reason:
        raise EvalStop(f"{n}달 평가 잠금이 이미 걸려 있는데 결과가 없다(중간에 멈춘 실행). 다시 돌리려면 사람이 이유를 적어 넘겨야 한다")
    rec = {"locked_at": today, "commit": commit, "attempt": (cur or {}).get("attempt", 0) + 1,
           "retries": (cur or {}).get("retries", []) + ([{"at": today, "reason": reason}] if cur is not None else [])}
    store.put_json(name, rec)
    return rec


# ------------------------------------------------------------------ 판정(여기부터 수익을 본다)
def extra_cost(summaries: list[dict], rate: float = EXTRA_SLIP) -> pd.DataFrame:
    """슬리피지를 rate만큼 더 물었을 때 줄어드는 달 수익(사고판 금액 ÷ 시작 금액 × rate)."""
    n, out = len(summaries) - 1, {}
    for line, names in G.POCKETS.items():
        amt = np.array([sum(s["pockets"][f"{line}/{x}"]["buy_amt"] + s["pockets"][f"{line}/{x}"]["sell_amt"] for x in names) for s in summaries[:n]])
        base = np.array([sum(s["pockets"][f"{line}/{x}"]["nav_start"] for x in names) for s in summaries[:n]])
        out[line] = rate * amt / base
    return pd.DataFrame(out, index=[s["month"] for s in summaries[:n]])


def skill(ret: pd.DataFrame, extra: pd.DataFrame | None, t_need: float = S1_T) -> dict:
    """실력(S1~S6): PL_C1 − PL_BH. t는 보통 t와 Newey-West(시차 3) 중 작은 값."""
    c1, bh, cap = ret["PL_C1"], ret["PL_BH"], ret["PL_CAP"]
    d = c1 - bh
    n, half = len(d), len(d) // 2
    mean, se, t = float(d.mean()), float(d.std(ddof=1) / np.sqrt(n)), float(L.tstat_safe(d))
    dn = bh < 0
    win = crisis_window(pd.Series(bh.to_numpy(), index=pd.RangeIndex(n)))
    no_crisis = float(drop_crisis(pd.Series(d.to_numpy(), index=pd.RangeIndex(n)), win).mean())
    s = {"S1": bool(mean >= S1_MEAN and t >= t_need),
         "S2": bool(L.stats(c1)["mdd"] - L.stats(bh)["mdd"] >= MDD_GAP and (not dn.any() or float(c1[dn].mean()) >= float(bh[dn].mean()))),
         "S3": bool(float(d.iloc[:half].mean()) > 0 and float(d.iloc[half:].mean()) > 0 and no_crisis > 0),
         "S4": bool(float((c1 - cap).mean()) >= CAP_GAP),
         "S5": bool(float((ret["PL_R6"] - bh).mean()) > 0 and float((ret["PL_R4"] - bh).mean()) > 0),
         "S6": bool(extra is not None and float((d - (extra["PL_C1"].to_numpy() - extra["PL_BH"].to_numpy())).mean()) > 0)}
    return {"rules": s, "pass": all(s.values()), "mean": mean, "se": se, "t": t, "months": n, "no_crisis": no_crisis,
            "half1": float(d.iloc[:half].mean()), "half2": float(d.iloc[half:].mean()), "vs_cap": float((c1 - cap).mean()),
            "mdd": L.stats(c1)["mdd"], "base_mdd": L.stats(bh)["mdd"],
            "close": bool(mean <= 0 or mean + 1.28 * se < CLOSE_HALF),
            "report_only": report_r6(ret)}


def report_r6(ret: pd.DataFrame) -> dict:
    """보고 전용(판정 #216): 실적 칸(PL_R6) − 되돌리지 않는 보유. 판정에 쓰지 않는다 — 두 장세에서 실적 쪽이 강했지만 과거에서 고르면
    여러 번 시도한 셈이라, 장부가 쌓는 앞으로의 달로만 본다. 시도 수에 1을 더했다(TRIALS)."""
    d = (ret["PL_R6"] - ret["PL_BH"]).dropna()
    if len(d) < 3:
        return {"months": int(len(d))}
    return {"months": int(len(d)), "PL_R6 − PL_BH 월 평균": float(d.mean()), "t": float(L.tstat_safe(d)),
            "dsr_cumulative": L.dsr_monthly(d, TRIALS, 0.0)}


def psr(x: pd.Series) -> float:
    """시도가 한 번뿐일 때의 우연 보정 샤프: 참 샤프가 0보다 클 확률(왜도·첨도 반영). `lab.dsr_monthly`에서 '우연히 나올 최고 샤프'를 0으로 둔 것과 같다."""
    from statistics import NormalDist
    x = pd.Series(x).dropna()
    n = len(x)
    if n < 12 or x.std(ddof=1) == 0:
        return float("nan")
    sr, sk, ku = float(x.mean() / x.std(ddof=1)), float(x.skew()), float(x.kurt()) + 3
    return float(NormalDist().cdf(sr * np.sqrt(n - 1) / np.sqrt(max(1 - sk * sr + (ku - 1) / 4 * sr ** 2, 1e-9))))


def better(a: dict, b: dict) -> bool:
    """U1의 '낫다': (세후 연수익 ≥ 이고 최악 손실이 1%p 넘게 깊지 않음) 또는 (세후 연수익 ≥ −1%p 이고 최악 손실이 3%p 이상 얕음)."""
    return bool((a["after_tax_cagr"] >= b["after_tax_cagr"] and a["mdd"] >= b["mdd"] - 0.01)
                or (a["after_tax_cagr"] >= b["after_tax_cagr"] - 0.01 and a["mdd"] >= b["mdd"] + 0.03))


def useful(ret: pd.DataFrame, sp: pd.Series, signals: list) -> dict:
    """쓸모(U1·U2): 다 팔고 세금 낸 뒤 원화 기준. 섞기는 12월 말 신호 때만 80:20으로 되돌린다(`experiments2.mix_sp`)."""
    from .experiments2 import mix_sp
    ix = pd.DatetimeIndex(signals)
    s = pd.Series(sp.to_numpy(), index=ix)
    k = lambda x: pd.Series(ret[x].to_numpy(), index=ix)  # noqa: E731
    sp_only = mix_sp(pd.Series(0.0, index=ix), s, w=1.0)
    mix, mixcap, alone = mix_sp(k("PL_C1"), s, w=MIX_W), mix_sp(k("PL_CAP"), s, w=MIX_W), mix_sp(k("PL_C1"), s, w=0.0)
    u = {"U1": better(mix, sp_only), "U2": bool(mix["after_tax_cagr"] > mixcap["after_tax_cagr"] and mix["mdd"] >= mixcap["mdd"] - 0.01)}
    return {"rules": u, "pass": all(u.values()), "PL_SP": sp_only, "PL_MIX": mix, "PL_MIXCAP": mixcap, "PL_C1 혼자(합격 조건 아님)": alone}


def classify(gates: dict, s: dict | None, u: dict | None) -> tuple[str, str]:
    if not gates.get("pass") or s is None:
        return "판정 불가", "자료 관문 미달 — 건수만 보고하고 수익은 열지 않는다"
    if s["pass"]:
        if u is not None and u["pass"]:
            return "통과", "봉인 확인(사람 승인으로 2025-07~2026-11을 한 번 연다)으로 간다. 바로 자동매매가 아니다"
        return "실력만(보류)", "고르는 힘은 보였지만 지금 S&P에 섞을 이유는 없다. 봉인은 열지 않고 60달까지 이어 쓸모(U)를 한 번 더 본다"
    if s["close"]:
        return "닫음", "한국 실적·가치 길을 닫는다. 장부 기록을 멈추고, 같은 기록을 다른 잣대로 다시 캐지 않는다"
    return "애매", "'효과 없음'이 아니라 '있다고 못 보였다'. 60달에서 한 번 더(t ≥ 2.2), 그것이 마지막이다"


def sp_returns(conn, execs: list) -> pd.Series:
    """S&P 500(SPY) 원화 달 수익: 장부 체결일 → 다음 체결일. 배당 포함, 배당세 15%를 뺀다. 그날까지 알려진 마지막 값을 쓴다."""
    with conn.cursor() as cur:
        cur.execute("""select p.date, p.close, p.adj_factor from prices_daily p join instruments i on i.id = p.instrument_id
                       where i.market = 'US' and i.code = 'SPY' order by p.date""")
        px = pd.DataFrame(cur.fetchall(), columns=["date", "close", "adj"])
        cur.execute("""select distinct on (ref_date) ref_date, value from macro_series where series = 'DEXKOUS' order by ref_date, release_date desc""")
        fx = pd.DataFrame(cur.fetchall(), columns=["date", "value"])
    px["date"], fx["date"] = pd.to_datetime(px["date"]), pd.to_datetime(fx["date"])
    px, fx = px.set_index("date").astype(float), fx.set_index("date")["value"].astype(float).sort_index()
    out = []
    for a, b in zip(execs[:-1], execs[1:]):
        p0, p1 = px.loc[:a].iloc[-1], px.loc[:b].iloc[-1]
        price, total = p1["close"] / p0["close"] - 1, p1["close"] * p1["adj"] / (p0["close"] * p0["adj"]) - 1
        usd = total - DIV_TAX * max(total - price, 0.0)                    # 배당 몫에서 15%를 뺀다
        out.append((1 + usd) * float(fx.loc[:b].iloc[-1] / fx.loc[:a].iloc[-1]) - 1)
    return pd.Series(out, dtype=float)


def evaluate(store, sp_loader, *, n: int = N_FIRST, today: str | None = None, commit: str = "", reason: str | None = None, alive: set | None = None,
             log=print) -> dict:
    """한 번만 하는 평가. 관문·잠금을 지나야 수익을 계산한다. sp_loader(체결일 목록) → S&P 원화 달 수익(체결일 사이)."""
    start = store.get_json(f"{G.ROOT}/start.json", None)
    if not start:
        raise EvalStop("장부가 시작되지 않았다")
    if sp_loader is None:
        raise EvalStop("S&P 자료를 읽을 방법이 없다 — 쓸모(U)를 판정할 수 없어 평가를 열지 않는다")
    if n not in (N_FIRST, N_SECOND):
        raise EvalStop(f"평가는 {N_FIRST}달과 {N_SECOND}달에만 한다")
    if n == N_SECOND:
        first = store.get_json(f"{G.ROOT}/eval-result-{N_FIRST}.json", None)
        if not first or first.get("code") not in ("애매", "실력만(보류)"):
            raise EvalStop("60달 평가는 36달 결과가 '애매'나 '실력만'일 때만 한다")
    summaries = load_summaries(store, start["start_month"], n)             # 달 수가 모자라면 여기서 멈춘다(수익 계산 전)
    gates = data_gates(summaries, survivor_gap(store, summaries, alive))
    today = today or datetime.now(timezone.utc).isoformat(timespec="seconds")
    res = {"plan_issue": G.PLAN_ISSUE, "rules_version": G.RULES_VERSION, "months": n, "start_month": start["start_month"], "gates": gates,
           "evaluated_at": today, "commit": commit}
    if not gates["pass"]:                                                  # 수익을 보지 않았으므로 잠그지도, 결과를 남기지도 않는다
        res["code"], res["meaning"] = classify(gates, None, None)
        log(f"장부 평가({n}달): {res['code']} — {res['meaning']} · 관문 {gates}")
        return res
    res["lock"] = lock(store, n, today, commit, reason)                    # 수익을 계산하기 **전에** 잠근다
    ret = G.returns_from(summaries)
    s = skill(ret, extra_cost(summaries), t_need=S1_T if n == N_FIRST else S1_T_SECOND)
    d = ret["PL_C1"] - ret["PL_BH"]
    s["dsr_1"], s["dsr_cumulative"] = psr(d), L.dsr_monthly(d, TRIALS, 0.0)   # 미리 정한 한 번짜리 시험(시도 1회)과 누적 시도 기준을 둘 다 적는다
    s.update(alpha_on(ret["PL_C1"], ret["PL_BH"]))                         # 시장 민감도 몫을 뺀 알파·t·민감도(판정에는 쓰지 않고 적어 둔다)
    late = [x["month"] for x in summaries[:n] if x.get("late_days", 0) > LATE_DAYS]
    s["late_months"], s["mean_without_late"] = late, float(d.drop(index=late, errors="ignore").mean())   # 늦게 채운 달을 넣은 값·뺀 값 둘 다
    u = useful(ret, sp_loader([pd.Timestamp(x["exec"]) for x in summaries]), [pd.Timestamp(x["signal"]) for x in summaries[:n]])
    res.update({"skill": s, "useful": u, "lines": {c: L.stats(ret[c]) for c in ret}})
    res["code"], res["meaning"] = classify(gates, s, u)
    store.put_json(f"{G.ROOT}/eval-result-{n}.json", json.loads(json.dumps(res, ensure_ascii=False, default=str)))
    log(f"장부 평가({n}달): {res['code']} — {res['meaning']}")
    return res


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--months", type=int, default=N_FIRST, choices=[N_FIRST, N_SECOND])
    ap.add_argument("--reason", default="", help="잠금이 걸린 채 멈춘 평가를 다시 돌리는 이유(사람이 적는다)")
    a = ap.parse_args()
    from quant.dl.store import R2, configured
    if not configured() or not os.environ.get("DATABASE_URL"):
        print("R2 키 또는 DATABASE_URL 없음 → 평가하지 않음")
        return 0
    from . import panel as P
    store = R2()
    man = store.get_json("kr/px/manifest.json", {}) or {}
    last = sorted(k for k in man if len(k) == 7)[-2:]
    px = P.load_prices(store, last)
    days = sorted(px["date"].unique())[-G.GONE_WAIT:]
    alive = set(px[px["date"].isin(days)]["code"].astype(str))             # 최근 20거래일에 줄이 있는 종목 = 살아 있음
    try:
        with dbconn.connect(os.environ["DATABASE_URL"]) as conn:
            res = evaluate(store, lambda execs: sp_returns(conn, execs), n=a.months, commit=os.environ.get("GITHUB_SHA", "")[:7],
                           reason=a.reason or None, alive=alive)
    except EvalStop as e:
        print(f"평가 멈춤: {e}")
        return 0
    print(json.dumps({k: v for k, v in res.items() if k != "lock"}, ensure_ascii=False, indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
