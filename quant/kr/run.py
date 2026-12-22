"""한국 종목 순위 실험 실행: python -m quant.kr.run --mode summary|run --period dev|valid --ids ... --out lab-out

자료는 R2(kr/px·kr/fund·kr/corp), 비교용 S&P·거시 지표는 DB. 결과는 건수·비율·수익률만 남긴다(종목 이름·코드 없음). 주문 코드 없음.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import time
from pathlib import Path

import numpy as np
import pandas as pd

from quant import dbconn
from quant.dl.store import R2, configured

from . import lab as L
from . import panel as P

MACRO = {"oil": ("DCOILWTICO", "pct"), "fx": ("DEXKOUS", "pct"), "us10y": ("DGS10", "diff"), "vix": ("VIXCLS", "level"), "curve": ("T10Y2Y", "level")}


def load_all(store, log=print):
    man = store.get_json("kr/px/manifest.json", {}) or {}
    months = sorted(k for k in man if len(k) == 7)
    px = P.load_prices(store, months)
    from datetime import date

    from .fund_backfill import fund_names
    fman = [n for n in fund_names(date.today())]
    fund = P.load_fund(store, fman)
    parts = [store.get_frame("kr/corp.parquet")] + [store.get_frame(f"kr/corp/{i}.parquet") for i in range(8)]
    parts = [c for c in parts if c is not None and len(c)]
    corp = pd.concat(parts, ignore_index=True).drop_duplicates("code", keep="last") if parts else pd.DataFrame(columns=["code", "induty_code"])
    log(f"시세 {len(months)}달 · {len(px):,}줄, 재무 {len(fund):,}줄, 회사 개황 {len(corp):,}곳")
    return px, fund, corp, man, fman


def data_summary(px: pd.DataFrame, fund: pd.DataFrame, corp: pd.DataFrame, p: P.Panel) -> dict:
    """설계에 쓸 자료 규모(건수·비율만)."""
    first_seen, last_seen = p.traded.idxmax(), p.traded[::-1].idxmax()
    end = p.dates[-1]
    gone = last_seen < end - pd.DateOffset(days=30)
    common = p.common.reindex(p.codes).fillna(False)
    by_year = {}
    for y in sorted(set(p.dates.year)):
        d = p.dates[p.dates.year == y]
        t = d[-1]
        codes = p.codes[(p.traded.loc[t] & common.to_numpy()).to_numpy()]
        big = P.universe(p, t, min_mcap=1e11, min_value=5e8) if p.dates.get_loc(t) >= 260 else []
        fa = P.fund_asof(fund, t)
        by_year[int(y)] = {"days": int(len(d)), "common_traded": int(len(codes)), "universe_1000억_5억": int(len(big)),
                           "with_fund": int(len(set(codes) & set(fa.index))) if len(fa) else 0,
                           "with_ttm": int(fa["op_income_ttm"].reindex(codes).notna().sum()) if len(fa) else 0}
    zero = {}
    if "volume" in px.columns:                                           # 거래량 0인 줄(거래정지로 보이는 줄) — 건수·비율만
        d = px.sort_values(["code", "date"])
        prev_close, prev_sh = d.groupby("code")["close"].shift(1), (d.groupby("code")["shares"].shift(1) if "shares" in d.columns else None)
        z = d[d["volume"].notna() & (d["volume"] <= 0)]
        nz = z[z["ret"].fillna(0).abs() > 1e-12]
        raw = nz["close"] / prev_close.reindex(nz.index) - 1
        sh = ((nz["shares"] / prev_sh.reindex(nz.index) - 1).abs() >= 0.005) if prev_sh is not None else pd.Series(False, index=nz.index)
        zero = {"rows": int(len(z)), "share_of_all": float(len(z) / max(len(d), 1)), "ret_nonzero": int(len(nz)),
                "ret_matches_close_change": int(((nz["ret"] - raw).abs() <= 0.005).sum()), "close_unchanged": int((raw.abs() <= 1e-9).sum()),
                "shares_changed": int(sh.sum()), "abs_ret_over_10pct": int((nz["ret"].abs() >= 0.10).sum()), "abs_ret_under_1pct": int((nz["ret"].abs() < 0.01).sum()),
                "ret_nonzero_by_year": {int(y): int(n) for y, n in nz["date"].dt.year.value_counts().sort_index().items()},
                "value_positive": int((nz["value"].fillna(0) > 0).sum()) if "value" in nz.columns else None}
    sec = P.sector_of(corp, p.codes[common.to_numpy()])
    jumps = (p.ret.abs() > 0.31).sum().sum()
    return {"first": str(p.dates[0].date()), "last": str(end.date()), "days": int(len(p.dates)), "codes": int(len(p.codes)), "common": int(common.sum()),
            "gone_codes": int(gone.sum()), "gone_common": int((gone & common.to_numpy()).sum()), "ret_missing": float(px["ret"].isna().mean()),
            "ret_over_31pct": int(jumps), "sector_known": float((sec != "NA").mean()), "sectors": int(sec.nunique()), "by_year": by_year, "zero_volume": zero}


def bench_sp500_krw(conn, p: P.Panel, signals: list) -> pd.Series:
    """같은 보유 구간(신호 다음 날 종가 → 다음 신호 다음 날 종가)의 S&P 500(SPY) 원화 수익. 세금을 빼지 않은 비교용."""
    from quant.lab.cli import load_prices
    prices, fx = load_prices(conn)
    spy = (prices["SPY"] * fx.reindex(prices.index).ffill()).dropna()
    return sp_holding_returns(spy, p, signals)


def sp_holding_returns(spy: pd.Series, p: P.Panel, signals: list) -> pd.Series:
    me, out = list(p.month_ends()), {}
    for t in signals:
        k, i = me.index(t), p.dates.get_loc(t) + 1
        if k + 1 >= len(me) or p.dates.get_loc(me[k + 1]) + 1 >= len(p.dates):
            continue
        a, b = spy.loc[:p.dates[i]], spy.loc[:p.dates[p.dates.get_loc(me[k + 1]) + 1]]      # 그날까지 알려진 마지막 값
        if len(a) and len(b):
            out[t] = float(b.iloc[-1] / a.iloc[-1] - 1)
    return pd.Series(out, dtype=float)


def macro_frames(conn, dates: pd.DatetimeIndex) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(거시 변화, 거시 수준). 발표일 기준으로 맞추고 하루 늦춰 쓴다. 변화: 21거래일 변화율·차이 또는 수준(m_*용), 수준: 민감도(x_*)용."""
    from quant.forecast.features import asof_series
    from quant.forecast.run import load_macro
    raw = load_macro(conn, [v[0] for v in MACRO.values()])
    chg, lev = {}, {}
    for name, (series, how) in MACRO.items():
        if series not in raw:
            continue
        s = asof_series(raw[series], dates).shift(1)            # 하루 늦춰 쓴다(시차·발표 지연)
        lev[name] = s
        chg[name] = s.pct_change(21) if how == "pct" else s.diff(21) if how == "diff" else s
    return pd.DataFrame(chg, index=dates), pd.DataFrame(lev, index=dates)


def fresh_conn(old=None):
    """오래 걸린 계산 뒤 기록용 새 DB 연결(예전 연결은 닫는다). 테스트에서 넘긴 가짜 연결은 그대로 쓴다."""
    if not os.environ.get("DATABASE_URL") or (old is not None and not hasattr(old, "pgconn")):
        return old
    try:
        if old is not None:
            old.close()
    except Exception:  # noqa: BLE001
        pass
    return dbconn.connect(os.environ["DATABASE_URL"])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["summary", "run", "ledger-gate", "k6-report"], default="run")
    ap.add_argument("--period", default="dev")
    ap.add_argument("--ids", default="")
    ap.add_argument("--out", default="lab-out")
    a = ap.parse_args()
    if not configured():
        print("R2 키 없음 → 실행 안 함")
        return 0
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    if a.mode == "run" and any(s.strip() == "R16_TRAIN" for s in a.ids.split(",")):       # 16차(설계 #331): 얼린 ML 학습 1회(R2만, 시도 0)
        from quant.forecast import ml16 as ML16
        sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip() or "unknown"
        return ML16.run(R2(), sha=sha, out=out, log=lambda s: print(s, flush=True))
    if a.mode == "run" and any(s.strip().startswith("TK") for s in a.ids.split(",")):   # 새 기준 트랙 테스트(규칙 8): 켄 프렌치·실러(R2) + 원/달러·ETF 가격·잠금·장부(DB). dev=탐색, valid=확인
        from quant.lab.track import codekey as CK
        from quant.lab.track import run as TK
        if not os.environ.get("DATABASE_URL"):
            print("DATABASE_URL 없음 → 실행 안 함(트랙 테스트는 잠금·장부가 DB에 있다)")
            return 1
        try:                                                             # DB에 접속하기 전에: 지문을 모르면 관문·예측 저장이 같은 코드 것인지 가릴 수 없다
            code = CK.code_key()
        except Exception as e:  # noqa: BLE001 — 종류만 남긴다
            print(f"코드 지문 계산 실패({type(e).__name__}) → 실행 안 함")
            return 1
        sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip() or "unknown"
        idsk = [s.strip() for s in a.ids.split(",") if s.strip()]
        return TK.run(dbconn.connect(os.environ["DATABASE_URL"]), R2(), idsk, "oos" if a.period == "valid" else "disc", sha, out, lambda s: print(s, flush=True), code)
    if a.mode == "run" and any(s.strip().startswith("R21") for s in a.ids.split(",")):   # 21차(설계 #556): 켄 프렌치 그릇·BE/ME(R2)·KRX ETF 전체(S2) + 원/달러·잠금·장부(DB)
        from quant.forecast import round21 as R21
        if not os.environ.get("DATABASE_URL"):
            print("DATABASE_URL 없음 → 실행 안 함(21차는 잠금·장부가 DB에 있다)")
            return 1
        sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip() or "unknown"
        ids21 = {s.strip() for s in a.ids.split(",") if s.strip()}
        return R21.run(dbconn.connect(os.environ["DATABASE_URL"]), R2(), ids=ids21, sha=sha, out=out, log=lambda s: print(s, flush=True))
    if a.mode == "run" and any(s.strip().startswith("R20") for s in a.ids.split(",")):   # 20차(설계 #380): 켄 프렌치 나라·미국(R2)·OECD 수출·금리(R2)·KRX ETF 전체(S2) + 잠금·장부(DB)
        from quant.forecast import round20 as R20
        if not os.environ.get("DATABASE_URL"):
            print("DATABASE_URL 없음 → 실행 안 함(20차는 잠금·장부가 DB에 있다)")
            return 1
        sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip() or "unknown"
        ids20 = {s.strip() for s in a.ids.split(",") if s.strip()}
        return R20.run(dbconn.connect(os.environ["DATABASE_URL"]), R2(), ids=ids20, sha=sha, out=out, log=lambda s: print(s, flush=True))
    if a.mode == "run" and any(s.strip().startswith("R19") for s in a.ids.split(",")):   # 19차(설계 #348): 켄 프렌치(R2)·KRX ETF 전체(S2) + 원/달러·미국 ETF 가격·잠금·장부(DB)
        from quant.forecast import round19 as R19
        if not os.environ.get("DATABASE_URL"):
            print("DATABASE_URL 없음 → 실행 안 함(19차는 잠금·장부가 DB에 있다)")
            return 1
        sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip() or "unknown"
        ids19 = {s.strip() for s in a.ids.split(",") if s.strip()}
        return R19.run(dbconn.connect(os.environ["DATABASE_URL"]), R2(), ids=ids19, sha=sha, out=out, log=lambda s: print(s, flush=True))
    if a.mode == "run" and any(s.strip().startswith("R18") for s in a.ids.split(",")):   # 18차(설계 #341): 미국·국내 ETF 좌수(R2) + 가격·환율·금리·잠금·장부(DB)
        from quant.forecast import round18 as R18
        if not os.environ.get("DATABASE_URL"):
            print("DATABASE_URL 없음 → 실행 안 함(18차는 가격·금리·잠금·장부가 DB에 있다)")
            return 1
        sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip() or "unknown"
        ids18 = {s.strip() for s in a.ids.split(",") if s.strip()}
        return R18.run(dbconn.connect(os.environ["DATABASE_URL"]), R2(), ids=ids18, sha=sha, out=out, log=lambda s: print(s, flush=True))
    if a.mode == "run" and any(s.strip().startswith("R17") for s in a.ids.split(",")):   # 17차(설계 #335): ETF 좌수(R2) + 가격·환율·금리·잠금·장부(DB)
        from quant.forecast import round17 as R17
        if not os.environ.get("DATABASE_URL"):
            print("DATABASE_URL 없음 → 실행 안 함(17차는 가격·금리·잠금·장부가 DB에 있다)")
            return 1
        sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip() or "unknown"
        ids17 = {s.strip() for s in a.ids.split(",") if s.strip()}
        return R17.run(dbconn.connect(os.environ["DATABASE_URL"]), R2(), ids=ids17, sha=sha, out=out, log=lambda s: print(s, flush=True))
    if a.mode == "run" and any(s.strip().startswith("R15") for s in a.ids.split(",")):   # 15차(설계 #323): KRX 전체 ETF·지수 날(R2) + 잠금·장부(DB)
        from quant.forecast import round15 as R15
        if not os.environ.get("DATABASE_URL"):
            print("DATABASE_URL 없음 → 실행 안 함(15차는 잠금·장부·N_eff 다시 셈이 DB에 있다)")
            return 1
        sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip() or "unknown"
        ids15 = {s.strip() for s in a.ids.split(",") if s.strip()}
        return R15.run(dbconn.connect(os.environ["DATABASE_URL"]), R2(), ids=ids15, sha=sha, out=out, log=lambda s: print(s, flush=True))
    if a.mode == "run" and any(s.strip().startswith("R14") for s in a.ids.split(",")):   # 14차(설계 #314): 켄 프렌치·FRED OECD·KRX 이름(R2) + 잠금·장부(DB)
        from quant.forecast import round14 as R14
        if not os.environ.get("DATABASE_URL"):
            print("DATABASE_URL 없음 → 실행 안 함(14차는 잠금·장부가 DB에 있다)")
            return 1
        sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip() or "unknown"
        ids14 = {s.strip() for s in a.ids.split(",") if s.strip()}
        return R14.run(dbconn.connect(os.environ["DATABASE_URL"]), R2(), ids=ids14, sha=sha, out=out, log=lambda s: print(s, flush=True))
    if a.mode == "run" and any(s.strip().startswith("R13") for s in a.ids.split(",")):   # 13차(설계 #300): 켄 프렌치 나라·미국·실러·JST·KRX 이름(R2) + 잠금·장부(DB)
        from quant.forecast import round13 as R13
        if not os.environ.get("DATABASE_URL"):
            print("DATABASE_URL 없음 → 실행 안 함(13차는 잠금·장부가 DB에 있다)")
            return 1
        sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip() or "unknown"
        ids13 = {s.strip() for s in a.ids.split(",") if s.strip()}
        return R13.run(dbconn.connect(os.environ["DATABASE_URL"]), R2(), ids=ids13, sha=sha, out=out, log=lambda s: print(s, flush=True))
    if a.mode == "run" and any(s.strip().startswith("R12") for s in a.ids.split(",")):   # 12차(설계 #290): 실러·FRED·켄 프렌치(R2) + 잠금·장부(DB)
        from quant.forecast import round12 as R12
        if not os.environ.get("DATABASE_URL"):
            print("DATABASE_URL 없음 → 실행 안 함(12차는 잠금·장부가 DB에 있다)")
            return 1
        sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip() or "unknown"
        ids12 = {s.strip() for s in a.ids.split(",") if s.strip()}
        return R12.run(dbconn.connect(os.environ["DATABASE_URL"]), R2(), ids=ids12, sha=sha, out=out, log=lambda s: print(s, flush=True))
    if a.mode == "run" and any(s.strip().startswith("R11") for s in a.ids.split(",")):   # 11차(설계 #274): 켄 프렌치 자료(R2) + 잠금·장부(DB)
        from quant.forecast import round11 as R11
        if not os.environ.get("DATABASE_URL"):
            print("DATABASE_URL 없음 → 실행 안 함(11차는 잠금·장부가 DB에 있다)")
            return 1
        sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip() or "unknown"
        ids11 = {s.strip() for s in a.ids.split(",") if s.strip()}
        return R11.run(dbconn.connect(os.environ["DATABASE_URL"]), R2(), ids=ids11, sha=sha, out=out, log=lambda s: print(s, flush=True))
    if a.mode == "run" and any(s.strip().startswith("R10") for s in a.ids.split(",")):   # 10차(설계 #259): 지수·ETF(R2) + SPY·환율·금리(DB)만 읽는다
        from quant.forecast import round10 as R10
        if not os.environ.get("DATABASE_URL"):
            print("DATABASE_URL 없음 → 실행 안 함(10차는 잠금·SPY·환율이 DB에 있다)")
            return 1
        sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip() or "unknown"
        ids10 = {s.strip() for s in a.ids.split(",") if s.strip()}
        return R10.run(dbconn.connect(os.environ["DATABASE_URL"]), R2(), ids=ids10, sha=sha, out=out, log=lambda s: print(s, flush=True))
    px, fund, corp, man, fman = load_all(R2())
    if a.mode == "summary":
        p = P.Panel.build(px)
        print(f"패널: {len(p.dates)}일 × {len(p.codes)}종목 ({time.time() - t0:.0f}초)", flush=True)
        s = data_summary(px, fund, corp, p)
        md = ["# 한국 종목 자료 요약", "", f"- 기간 {s['first']} ~ {s['last']} ({s['days']}거래일), 종목 {s['codes']}개(보통주 {s['common']}개)",
              f"- 지금은 사라진 종목 {s['gone_codes']}개(보통주 {s['gone_common']}개) — 사라지기 전 시세가 들어 있다",
              f"- 등락률 결측 {s['ret_missing']:.2%}, 하루 ±31% 넘는 등락률 {s['ret_over_31pct']}건(상한가 30% 밖 — 신규 상장일 등)",
              f"- 업종 코드가 있는 보통주 {s['sector_known']:.0%}, 업종(중분류) {s['sectors']}개", "",
              "| 연말 | 거래일 | 거래된 보통주 | 후보(시총 1000억·거래대금 5억 이상) | 재무 있는 종목 | 최근 4분기 영업이익 있는 종목 |", "|---|---|---|---|---|---|"]
        md += [f"| {y} | {v['days']} | {v['common_traded']} | {v['universe_1000억_5억']} | {v['with_fund']} | {v['with_ttm']} |" for y, v in s["by_year"].items()]
        z = s.get("zero_volume") or {}
        if z:
            md += ["", "## 거래량 0인 줄(거래정지로 보이는 줄)", "", f"- 전체 {z['rows']:,}줄({z['share_of_all']:.2%}), 그중 등락률이 0이 아닌 줄 {z['ret_nonzero']:,}개",
                   f"- 등락률이 0이 아닌 줄의 내역: 등락률이 종가 변화와 맞음 {z['ret_matches_close_change']:,} · 종가는 그대로 {z['close_unchanged']:,} · 주식수 바뀜 {z['shares_changed']:,} · "
                   f"절댓값 10% 이상 {z['abs_ret_over_10pct']:,} · 1% 미만 {z['abs_ret_under_1pct']:,} · 거래대금은 있음 {z['value_positive']}",
                   f"- 연도별: {z['ret_nonzero_by_year']}"]
        text = "\n".join(md) + "\n"
        (out / "kr-summary.md").write_text(text)
        (out / "kr-summary.json").write_text(json.dumps(s, ensure_ascii=False, indent=1))
        print(text)
        return 0
    if a.mode == "ledger-gate":                                          # 주문 없는 장부(설계 #172)의 시작 관문: 개발 구간에서만 장부 엔진을 기존 백테스트와 맞대 본다
        from . import ledger as G
        sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip() or "unknown"
        g = G.gate(px, fund, corp, log=lambda s: print(s, flush=True))
        start = G.open_ledger(R2(), g, commit=sha, log=lambda s: print(s, flush=True))
        (out / "ledger-gate.json").write_text(json.dumps({"gate": g, "start": start}, ensure_ascii=False, indent=1, default=str))
        return 0
    if a.mode == "k6-report":                                            # 판정 #216 도구 손질: 6차 보고표 빈칸만(수익 재측정 없음, 잠금과 무관)
        from . import fund_xbrl
        from .experiments6 import report
        conn = None
        if os.environ.get("DATABASE_URL"):
            conn = dbconn.connect(os.environ["DATABASE_URL"])
        rep = report(px, fund, fund_xbrl.load(R2(), list(range(2011, 2017))), corp, conn, log=lambda s: print(s, flush=True))
        (out / "k6-report.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1, default=str))
        return 0
    ids = {s.strip() for s in a.ids.split(",") if s.strip()}
    if any(i[:2] in ("K7", "K8", "K9") or i.startswith("K10") for i in ids):  # 7·8·9차(설계 #221·#229·#235): XBRL 원본·공시 목록·잠정실적 날짜를 함께 읽는다
        from . import events, fund_xbrl
        from . import revisions as RV
        from .experiments7 import run_round as rr7
        if any(i.startswith("K8") for i in ids):
            from .experiments8 import run_round as rr7
        if any(i.startswith("K9") for i in ids):
            from .experiments9 import run_round as rr7
        if any(i.startswith("K10") for i in ids):                       # 설계 #247 한국 쪽 진단(시도 0)
            from .experiments10 import run_round as rr7
        store = R2()
        xbrl = fund_xbrl.load(store, list(range(2011, 2017)))
        filings = [r for y in range(2011, 2026) for r in (store.get_json(f"{RV.CACHE}-{y}.json", None) or [])]
        prelim = events.load_prelim(store)
        last = sorted(px["date"].unique())[-20:]
        alive = set(px.loc[px["date"].isin(last), "code"].astype(str))
        print(f"7차 자료: XBRL 줄 {len(xbrl):,} · 공시 목록 {len(filings):,}줄 · 잠정실적 목록 받은 회사 {len(prelim[0])}", flush=True)

        def run_round(px, fund, corp, conn, *, period, ids, sha, log):
            return rr7(px, fund, xbrl, corp, filings, prelim, alive, conn, store, period=period, ids=ids, sha=sha, log=log)
    elif any(i.startswith("K6") for i in ids):                             # 6차(설계 #188): 2012~2019 금융업 제외 1회 측정 — XBRL 재무를 함께 읽는다
        from . import fund_xbrl
        from .experiments6 import run_round as rr6
        xbrl = fund_xbrl.load(R2(), list(range(2011, 2017)))

        def run_round(px, fund, corp, conn, *, period, ids, sha, log):  # noqa: ARG001
            return rr6(px, fund, xbrl, corp, conn, period=period, sha=sha, log=log)
    elif any(i.startswith("K5") for i in ids):                           # 5차(설계 #159): 2010~2019 밖 표본 1회 측정
        from .experiments5 import run_round
    elif any(i.startswith("K4") for i in ids):                             # 4차(설계 #138): 거래정지·기준선·되돌리지 않기·비용 검산, 개발 구간만
        from .experiments4 import run_round
    elif any(i.startswith("K3") for i in ids):                             # 3차(설계 #134): K2_E2 검산·분해, 개발 구간만
        from .experiments3 import run_round
    elif any(i.startswith("K2") for i in ids):                             # 2차(설계 #130): ids가 K2로 시작(K2만 쓰면 전부)
        from .experiments2 import run_round
    else:
        from .experiments import run_round
    sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip() or "unknown"
    conn = None
    if os.environ.get("DATABASE_URL"):
        conn = dbconn.connect(os.environ["DATABASE_URL"])
    try:
        res = run_round(px, fund, corp, conn, period=a.period, ids=ids, sha=sha, log=lambda s: print(s, flush=True))
    finally:
        try:
            if conn is not None:
                conn.close()
        except Exception:  # noqa: BLE001
            pass
    (out / f"forecast-{a.period}.md").write_text(res["md"])
    (out / f"forecast-{a.period}.json").write_text(json.dumps(res["json"], ensure_ascii=False, default=str, indent=1))
    for k, df in res.get("frames", {}).items():
        df.to_csv(out / f"monthly-{a.period}-{k}.csv")
    print(res["md"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
