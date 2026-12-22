"""한국 7차(설계 #221) 사건표: 정기보고서 **원본** 접수 = 사건 하나. 주문 코드 없음.

- 값: 2011~2016 접수분은 XBRL 원본(`kr/fund_xbrl`), 2017 접수분부터는 API(`kr/fund`) — 그 보고서 원본의 숫자(접수일에 알 수 있던 값).
  1년 전 같은 분기 값은 **같은 출처**에서 그보다 먼저 접수된 줄로 찾는다. 4분기는 1년 − 3분기 누적(`panel.add_q4`).
- 서프라이즈 `sue_mc` = (이번 분기 영업이익 − 1년 전 같은 분기) ÷ **접수 전 거래일** 시가총액. 연결/별도가 1년 전과 다르면 뺀다.
- 신호일 = 접수일(휴일이면 다음 거래일). 체결은 그 뒤(`lab.slot_book`이 정한다). 후보·시총은 모두 접수 전 거래일 값.
- 잠정실적 공시 목록(K7_NOPRE 전용): OpenDART 거래소공시(I) 가운데 제목에 '잠정'과 '실적'이 함께 든 것의 **날짜만**.
  R2 `kr/disclosures/prelim-<연도>.json`({고유번호: [접수일…]}), 진행 `prelim-progress.json`. 로그에는 건수만 남긴다.
"""
from __future__ import annotations

import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd

from quant.ingest import dart as D
from quant.ingest.http import Fetch, HttpError

from . import panel as P
from . import revisions as R

ROOT = "kr/disclosures"
PRELIM_RANGE = ("20110101", "20250630")
PRELIM_YEARS = range(2011, 2026)
TARGET_YEARS = range(2020, 2026)               # 2011~2019는 XBRL 대상 회사(`kr/fund_xbrl/corps.json`), 2020~는 여기서 새로 고른다
FLUSH, WORKERS = 200, 3
FY_FLOOR = pd.Timestamp("2011-12-31")
SEAM = pd.Timestamp("2017-01-01")              # 이 날 전 접수는 XBRL, 이 날부터는 API
STOP = ("010", "011", "012", "020", "021", "901")   # 키·한도 오류 → 저장하고 멈춘다


# ------------------------------------------------------------------ 잠정실적 공시 목록
def is_prelim(name: str) -> bool:
    n = str(name or "")
    return "잠정" in n and "실적" in n


def prelim_dates(fetch: Fetch, key: str, corp: str, bgn: str = PRELIM_RANGE[0], end: str = PRELIM_RANGE[1], sleep=time.sleep) -> tuple[list[str], int]:
    """한 회사의 잠정실적 공시 접수일(YYYYMMDD, 정정 포함) → (날짜들, 호출 수)."""
    out, calls, walk = [], 0, D.ListWalk()
    while walk.more():
        d = R.list_page(fetch, key, bgn, end, None, walk.page, kind="I", corp_code=corp, sleep=sleep)
        calls += 1
        if not d["list"]:   # 1쪽 013 = 공시 없음
            break
        out += [str(it.get("rcept_dt") or "") for it in walk.take(d) if is_prelim(it.get("report_nm"))]
    walk.finish()   # 목록이 잘리면 HttpError → fetch_prelim이 그 회사를 '받음'으로 굳히지 않는다
    return sorted(x for x in out if len(x) == 8), calls


def prelim_targets(store, codes: dict[str, str], log=print) -> list[str]:
    """받을 회사: XBRL 대상(2011~2019 후보 크기였던 비금융) ∪ 2020~2025 후보 크기였던 비금융. 한 번 정하면 `corps.json`에 둔다."""
    got = store.get_json(f"{ROOT}/corps.json", None)
    if got and got.get("corps"):
        return got["corps"]
    from . import fund_old as FO
    from . import fund_xbrl as FX
    old = set((store.get_json(f"{FX.ROOT}/corps.json", {}) or {}).get("corps") or [])
    big = FX.big_corps(*[FO.listed_by_month(store, y, codes)[0] for y in TARGET_YEARS]) or set()
    sec = FO.sectors(store)
    new = {c for c in big if str(sec.get(c, ""))[:2] not in FO.FIN}
    corps = sorted(old | new)
    store.put_json(f"{ROOT}/corps.json", {"corps": corps, "XBRL 대상": len(old), "2020~ 후보 크기(비금융)": len(new), "합": len(corps)})
    log(f"잠정실적 대상 회사: XBRL 대상 {len(old)} ∪ 2020~ {len(new)} = {len(corps)}곳")
    return corps


def fetch_prelim(fetch: Fetch, store, key: str, corps: list[str], *, max_calls: int = 15000, log=print, sleep=time.sleep) -> dict:
    """회사마다 2011~2025 잠정실적 공시 날짜를 받는다. 이어서 할 수 있다(진행 파일). 키·한도 오류면 저장하고 멈춘다."""
    prog = store.get_json(f"{ROOT}/prelim-progress.json", {}) or {}
    done = set(prog.get("done") or [])
    by_year = {y: (store.get_json(f"{ROOT}/prelim-{y}.json", {}) or {}) for y in PRELIM_YEARS}
    todo = [c for c in corps if c not in done]
    calls, status, stop, fail = int(prog.get("calls") or 0), Counter(), None, 0
    used = 0

    def flush():
        for y, m in by_year.items():
            store.put_json(f"{ROOT}/prelim-{y}.json", m)
        store.put_json(f"{ROOT}/prelim-progress.json", {"done": sorted(done), "calls": calls, "targets": len(corps), "fail": fail,
                                                         "range": list(PRELIM_RANGE)})

    def ask(c):
        try:
            return c, prelim_dates(fetch, key, c, sleep=sleep), None
        except HttpError as e:
            return c, None, str(e)

    with ThreadPoolExecutor(WORKERS) as ex:
        for i in range(0, len(todo), FLUSH):
            if stop or used >= max_calls:
                break
            batch = todo[i:i + FLUSH]
            for c, got, err in ex.map(ask, batch):
                if err is not None:
                    st = next((s for s in STOP if f"status {s}" in err), None)
                    status[st or "오류"] += 1
                    if st:
                        stop = st
                    else:
                        fail += 1
                    continue
                dates, n = got
                calls += n
                used += n
                status["000"] += 1
                done.add(c)
                for d in dates:
                    by_year.setdefault(int(d[:4]), {}).setdefault(c, [])
                    if int(d[:4]) in by_year and d not in by_year[int(d[:4])][c]:
                        by_year[int(d[:4])][c].append(d)
            flush()
            log(f"잠정실적 목록: {len(done)}/{len(corps)}곳 · 호출 누적 {calls} · 상태 {dict(status)}")
    flush()
    res = {"대상": len(corps), "받은 회사": len(done), "남음": len(corps) - len(done), "실패(다음에 다시)": fail, "멈춤": stop,
           "잠정실적 공시 건수": sum(len(v) for m in by_year.values() for v in m.values())}
    log(f"잠정실적 목록 받기: {res}")
    return res


def load_prelim(store) -> tuple[set, dict]:
    """(받은 회사, {고유번호: 날짜 배열(Timestamp, 정렬)}). 받은 회사인데 날짜가 없으면 '잠정실적 없음'이다."""
    prog = store.get_json(f"{ROOT}/prelim-progress.json", {}) or {}
    out: dict[str, list] = {}
    for y in PRELIM_YEARS:
        for c, ds in (store.get_json(f"{ROOT}/prelim-{y}.json", {}) or {}).items():
            out.setdefault(c, []).extend(ds)
    return set(prog.get("done") or []), {c: np.array(sorted(pd.to_datetime(v)), dtype="datetime64[ns]") for c, v in out.items()}


# ------------------------------------------------------------------ 빠른 후보 판정(`panel.universe`와 같은 규칙)
class Universe:
    """`panel.universe`를 날마다 부르면 느려서(상장 일수를 매번 처음부터 센다) 한 번 미리 세어 둔다. 규칙은 똑같다."""

    def __init__(self, p: P.Panel, *, min_mcap: float, min_value: float, min_price: float = 1000.0, min_days: int = 252, drop: np.ndarray | None = None):
        tr = p.traded.to_numpy(dtype=bool)
        self.tr, self.cum = tr, tr.cumsum(axis=0)
        self.tr20 = p.traded.astype(float).rolling(20, min_periods=1).sum().to_numpy()
        self.val20 = p.value.rolling(20, min_periods=1).mean().to_numpy()
        self.mcap, self.close = p.mcap.to_numpy(), p.close.to_numpy()
        self.common = p.common.reindex(p.codes).fillna(False).to_numpy(dtype=bool)
        if drop is not None:
            self.common = self.common & ~drop
        self.k = (min_mcap, min_value, min_price, min_days)

    def mask(self, i: int) -> np.ndarray:
        mm, mv, mp, md = self.k
        with np.errstate(invalid="ignore"):
            return (self.tr[i] & self.common & (self.cum[i] >= md) & (np.nan_to_num(self.mcap[i]) >= mm) & (np.nan_to_num(self.val20[i]) >= mv)
                    & (np.nan_to_num(self.close[i]) >= mp) & (self.tr20[i] >= 15))


# ------------------------------------------------------------------ 사건표
def _quarters(f: pd.DataFrame, concept: str) -> pd.DataFrame:
    """3개월 흐름 줄(4분기 합성 포함). 2011-12-31 전에 끝나는 1년 값에서 만든 4분기는 뺀다."""
    if not len(f):
        return pd.DataFrame(columns=["code", "filed_date", "period_end", "value", "variant", "fiscal_period"])
    q = f[(f["concept"] == concept) & f["period_start"].notna()]
    q = q[((q["period_end"] - q["period_start"]).dt.days).between(80, 100)]
    q4 = q["fiscal_period"].astype(str).str.endswith("Q4")
    q = q[~(q4 & (q["period_end"] < FY_FLOOR))]
    cols = ["code", "filed_date", "period_end", "value", "fiscal_period"] + (["variant"] if "variant" in q else [])
    q = q[cols].copy()
    if "variant" not in q:
        q["variant"] = None
    q["code"] = q["code"].astype(str)
    return q.sort_values(["code", "period_end", "filed_date"]).drop_duplicates(["code", "period_end", "filed_date"], keep="first")


def _prev(now: pd.DataFrame, hist: pd.DataFrame) -> pd.DataFrame:
    """now의 줄마다 같은 회사, 기간 끝이 350~380일 앞이고 **그보다 먼저 접수된** 줄 가운데 가장 늦게 접수된 것(값·변형)."""
    m = now[["code", "filed_date", "period_end"]].reset_index().merge(
        hist[["code", "filed_date", "period_end", "value", "variant"]].rename(columns={"filed_date": "f0", "period_end": "pe0"}), on="code")
    m = m[((m["period_end"] - m["pe0"]).dt.days).between(350, 380) & (m["f0"] < m["filed_date"])]
    m = m.sort_values(["index", "f0"]).drop_duplicates("index", keep="last").set_index("index")
    return m[["value", "variant"]]


def build_events(fund_x: pd.DataFrame, fund_a: pd.DataFrame, p: P.Panel, *, uni: Universe | None = None, corp_of: dict | None = None,
                 prelim: tuple[set, dict] | None = None, seam: pd.Timestamp = SEAM) -> pd.DataFrame:
    """정기보고서 원본 접수 사건표. fund_x: XBRL 줄(접수 seam 전만 사건), fund_a: API 줄(접수 seam부터 사건). 1년 전 값은 같은 출처에서.
    열: code, corp, source, filed_date, period_end, fiscal_period, variant, op_q, op_q_prev, rev_q, rev_q_prev, clash,
        prev_i(접수 전 거래일), sig_i(신호일), mcap_prev, sue_mc, in_universe, pre."""
    parts = []
    for src, f, keep in (("xbrl", fund_x, lambda d: d < seam), ("api", fund_a, lambda d: d >= seam)):
        op, rv = _quarters(f, "op_income"), _quarters(f, "revenue")
        if not len(op):
            continue
        ev = op[keep(op["filed_date"])].copy()
        ev["source"] = src
        pr = _prev(ev, op)
        ev["op_q"], ev["op_q_prev"], ev["variant_prev"] = ev["value"], pr["value"].reindex(ev.index), pr["variant"].reindex(ev.index)
        same = rv.rename(columns={"value": "rev_q"})[["code", "filed_date", "period_end", "rev_q"]]
        ev = ev.reset_index(drop=True).merge(same.drop_duplicates(["code", "filed_date", "period_end"]), on=["code", "filed_date", "period_end"], how="left")
        rp = _prev(ev, rv)
        ev["rev_q_prev"] = rp["value"].reindex(ev.index)
        parts.append(ev.drop(columns=["value"]))
    if not parts:
        return pd.DataFrame()
    ev = pd.concat(parts, ignore_index=True)
    ev = ev.sort_values(["code", "filed_date", "period_end"]).drop_duplicates(["code", "filed_date"], keep="last").reset_index(drop=True)  # 같은 날 원본 둘 → 하나
    ev["clash"] = [isinstance(a, str) and isinstance(b, str) and a != b for a, b in zip(ev["variant"], ev["variant_prev"])]
    dates = p.dates.values
    ev["sig_i"] = np.searchsorted(dates, ev["filed_date"].values, side="left")            # 접수일 또는 그다음 거래일
    ev["prev_i"] = ev["sig_i"] - 1                    # 접수 전 거래일(접수일보다 앞선 마지막 거래일)
    ci = {c: k for k, c in enumerate(p.codes.astype(str))}
    ev["ci"] = ev["code"].map(ci)
    ok = ev["ci"].notna() & (ev["prev_i"] >= 0) & (ev["sig_i"] < len(dates))
    ev = ev[ok].copy()
    ev["ci"] = ev["ci"].astype(int)
    mc = p.mcap.to_numpy()
    ev["mcap_prev"] = mc[ev["prev_i"].to_numpy(), ev["ci"].to_numpy()]
    good = ~ev["clash"] & ev["op_q_prev"].notna() & (ev["mcap_prev"] > 0)
    ev["sue_mc"] = np.where(good, (ev["op_q"] - ev["op_q_prev"]) / ev["mcap_prev"], np.nan)
    if uni is not None:
        cache: dict[int, np.ndarray] = {}
        inu = []
        for i, c in zip(ev["prev_i"], ev["ci"]):
            if i not in cache:
                cache[i] = uni.mask(i)
            inu.append(bool(cache[i][c]))
        ev["in_universe"] = inu
    else:
        ev["in_universe"] = True
    ev["corp"] = ev["code"].map(corp_of or {})
    ev["pre"] = pre_flags(ev, prelim) if prelim is not None else np.nan
    return ev.drop(columns=["variant_prev"]).reset_index(drop=True)


def pre_flags(ev: pd.DataFrame, prelim: tuple[set, dict]) -> pd.Series:
    """분기 끝 다음 날 ~ 접수 전날 사이에 잠정실적 공시가 있었나(1.0/0.0). 그 회사 목록을 못 받았으면 NaN. 날짜만 쓴다."""
    done, dates = prelim
    out = []
    for corp, pe, fd in zip(ev["corp"], ev["period_end"], ev["filed_date"]):
        if corp not in done:
            out.append(np.nan)
            continue
        d = dates.get(corp)
        if d is None or not len(d):
            out.append(0.0)
            continue
        lo, hi = np.searchsorted(d, np.datetime64(pe), side="right"), np.searchsorted(d, np.datetime64(fd), side="left")
        out.append(1.0 if hi > lo else 0.0)
    return pd.Series(out, index=ev.index, dtype=float)


def kind_of(fiscal_period: str) -> str | None:
    """사건의 분기 표시 → 공시 목록의 보고서 종류(revisions.period_of와 같은 글자)."""
    s = str(fiscal_period)
    return {"Q1": "Q", "Q3": "Q", "Q2": "Q2", "Q4": "FY", "FY": "FY"}.get(s[-2:])


def originals(rows: list[dict]) -> dict:
    """공시 목록 → {(고유번호, 기간 열쇠): 원본 첫 접수일(Timestamp)}. 정정은 뺀다."""
    out = {}
    for r in rows:
        if r.get("revised") or not r.get("corp"):
            continue
        k = R.period_of(r.get("name", ""))
        d = str(r.get("rcept_dt") or "")
        if not k or len(d) != 8:
            continue
        t = pd.Timestamp(f"{d[:4]}-{d[4:6]}-{d[6:]}")
        key = (r["corp"], k)
        if key not in out or t < out[key]:
            out[key] = t
    return out


def period_key(pe: pd.Timestamp, fiscal_period: str) -> str | None:
    k = kind_of(fiscal_period)
    return f"{pe.year}.{pe.month:02d} {k}" if k else None


# ------------------------------------------------------------------ 9차(설계 #235): 잠정실적 공시일 사건
DEDUP_DAYS = 40


def prelim_events(prelim: tuple[set, dict], corp_of: dict, p: P.Panel, uni: Universe, periodic: pd.DataFrame | None = None,
                  *, dedup: int = DEDUP_DAYS, first_seen: dict | None = None) -> tuple[pd.DataFrame, dict]:
    """잠정실적 공시 접수일 → 사건표(열 ci·code·f·sig_i·filed). f = 접수일 이상 첫 거래일, sig_i = f+1(반응을 안 날) → entry_lag 1이면 f+2 체결.
    같은 회사가 dedup거래일 안에 다시 내면 첫 것만. 같은 회사 정기보고서(periodic의 sig_i)가 [f−20, f+1]에 있으면 버린다. f−1에 후보인 것만."""
    done, dates = prelim
    code_of = {}
    for code, corp in corp_of.items():
        if str(code).endswith("0") or corp not in code_of:
            code_of[corp] = str(code)
    ci = {c: k for k, c in enumerate(p.codes.astype(str))}
    per = {}
    if periodic is not None and len(periodic):
        for c, g in periodic.groupby("code"):
            per[str(c)] = np.sort(g["sig_i"].to_numpy(int))
    dv = p.dates.values
    rows, cnt = [], {"공시": 0, "중복": 0, "정기보고서 겹침": 0, "후보 아님": 0, "시세 없음": 0, "시세 없음(이유·해)": {}}

    def miss(why: str, d, k: int = 1):
        cnt["시세 없음"] += k
        y = int(pd.Timestamp(d).year)
        cnt["시세 없음(이유·해)"].setdefault(why, {}).setdefault(y, 0)
        cnt["시세 없음(이유·해)"][why][y] += k
    cache: dict[int, np.ndarray] = {}
    for corp, ds in dates.items():
        code = code_of.get(corp)
        if code is None or code not in ci:
            fs = (first_seen or {}).get(code)
            why = ("고유번호에 맞는 종목코드가 회사표에 없음" if code is None
                   else "패널 끝 뒤 상장(전체 시세에서 첫 거래일이 끊은 날 뒤)" if fs is not None and fs > p.dates[-1]
                   else "종목코드는 있으나 전체 시세에도 없음" if fs is None else "패널 기간 안 시세 있으나 코드 불일치")
            for d in ds:
                miss(why, d)
            cnt["공시"] += len(ds)
            continue
        j = ci[code]
        last = -10 ** 9
        for d in ds:
            cnt["공시"] += 1
            f = int(np.searchsorted(dv, np.datetime64(d), side="left"))
            if f < 1 or f + 2 >= len(dv):
                miss("시세 기간 밖(시작 전·끊은 뒤)", d)
                continue
            if f - last < dedup:
                cnt["중복"] += 1
                continue
            last = f
            s = per.get(code)
            if s is not None and len(s) and ((s >= f - 20) & (s <= f + 1)).any():
                cnt["정기보고서 겹침"] += 1
                continue
            if f - 1 not in cache:
                cache[f - 1] = uni.mask(f - 1)
            if not cache[f - 1][j]:
                cnt["후보 아님"] += 1
                continue
            rows.append((j, code, f, f + 1, pd.Timestamp(d)))
    ev = pd.DataFrame(rows, columns=["ci", "code", "f", "sig_i", "filed"])
    return ev.sort_values(["f", "ci"]).reset_index(drop=True), cnt


def reaction(ev: pd.DataFrame, A: np.ndarray, gone_day: np.ndarray, peer_fn, gone_loss: float = 0.5) -> np.ndarray:
    """반응: f−1 종가 → f+1 종가의 수익 − 같은 창 칸 맞수(체결일 f+2 기준) 같은 비중 평균. f+1 종가 뒤 시세는 읽지 않는다."""
    out = []
    for ci, f in zip(ev["ci"].astype(int), ev["f"].astype(int)):
        a, b = f - 1, f + 1
        pe = np.asarray(peer_fn(ci, f + 2), dtype=int)
        if not len(pe):
            out.append(np.nan)
            continue
        def win(u):
            with np.errstate(invalid="ignore", divide="ignore"):
                r = A[b, u] / A[a, u] - 1
            g = (gone_day[u] > a) & (gone_day[u] <= b)
            return np.where(g, (1 + r) * (1 - gone_loss) - 1, r)
        out.append(float(win(np.array([ci]))[0] - np.nanmean(win(pe))))
    return np.array(out, dtype=float)
