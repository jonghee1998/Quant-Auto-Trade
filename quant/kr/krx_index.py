"""KRX OPEN API 지수·ETF 일별 받기(설계 #259): python -m quant.kr.krx_index --what idx|etf [--probe] [--calls 9000] | --names 날짜,날짜

10차(최종 목표 첫 공식 답)는 코스피200 총수익(K)과 국내 상장 ETF 검산(G2·G3)이 필요하다.
- 지수: 'KOSPI 시리즈 일별시세정보'(idx/kospi_dd_trd). 하루 한 번 부르면 그날 KOSPI 시리즈 지수 전부(코스피 200 포함)가 온다.
- ETF: 'ETF 일별매매정보'(etp/etf_bydd_trd). 그날 상장 ETF 전부가 오지만 실험에 쓰는 것만 남긴다
  (코스피200 대표 069500, 이름이나 기초지수 이름에 S&P500이 든 것, 그리고 2026-12-03부터 미국 주식 ETF 전부 — 후보 장부 `ledger_cand`).
- 2010-01-04부터 어제까지 평일만 부른다. 휴장일은 빈 응답 → manifest에 0줄로 적어 다시 부르지 않는다. 달력상 거래일이 비었거나 값 검사에 못 미치면 0으로 굳히지 않고 기다린다(`run`·`run_all`, docs/DATA_SOURCES.md).
- 하루 한도(키 1개 10,000번)를 넘지 않게 --calls로 끊고, 받은 날은 건너뛴다. 실패하면 받은 데까지 저장하고 멈춘다.
- 키: KRX_API_KEY + 서비스별 이용신청(지수 'KOSPI 시리즈 일별시세정보', 증권상품 'ETF 일별매매정보'). 없으면 401.
- 약관: 비상업적 이용, 재배포 금지 → 원자료는 R2(`kr/idx/<연도>.parquet`, `kr/etf/<연도>.parquet`)에만. 로그에는 건수만.
- `--what etf_all`(15차 설계 #323): 같은 서비스에서 레버리지·인버스만 빼고 모든 ETF 줄(거래량 포함)을 `kr/etf_all/<연도>.parquet` + manifest에 따로 둔다.
"""
from __future__ import annotations

import argparse
import os
import time
from datetime import date, timedelta

import pandas as pd

from quant.ingest.http import Fetch, HttpError, get_json
from quant.kr_calendar import KR_MAX_YEAR, KR_MIN_YEAR, is_kr_session
from quant.ingest.krx import BASE, FIRST, ident, num, out_block

SERVICES = {"idx": "idx/kospi_dd_trd", "etf": "etp/etf_bydd_trd", "etf_all": "etp/etf_bydd_trd"}
IDX_FIELDS = {"IDX_CLSS": "cls", "IDX_NM": "name", "CLSPRC_IDX": "close", "CMPPREVDD_IDX": "chg", "FLUC_RT": "flt_rt",
              "OPNPRC_IDX": "open", "HGPRC_IDX": "high", "LWPRC_IDX": "low", "ACC_TRDVOL": "volume", "ACC_TRDVAL": "value", "MKTCAP": "mcap"}
ETF_FIELDS = {"TDD_CLSPRC": "close", "NAV": "nav", "FLUC_RT": "flt_rt", "CMPPREVDD_PRC": "chg", "TDD_OPNPRC": "open", "TDD_HGPRC": "high",
              "TDD_LWPRC": "low", "ACC_TRDVOL": "volume", "ACC_TRDVAL": "value", "MKTCAP": "mcap", "INVSTASST_NETASST_TOTAMT": "net_assets",
              "LIST_SHRS": "shares", "IDX_IND_NM": "index_name", "OBJ_STKPRC_IDX": "index_close", "CMPPREVDD_IDX": "index_chg",
              "FLUC_RT_IDX": "index_flt_rt"}
KNOWN_EXTRA = {"BAS_DD"}
KODEX200 = "069500"
IDX_COLS = ["date", "cls", "name", "close", "ret", "open", "high", "low", "volume", "value", "mcap"]
ETF_COLS = ["date", "code", "name", "close", "nav", "ret", "net_assets", "index_name", "index_close", "value", "shares"]
ETF_ALL_COLS = ETF_COLS + ["volume"]
LEV_WORDS = ("레버리지", "인버스", "2X", "3X")                              # 15차(설계 #323) 전체 ETF 판에서 빼는 이름


def _norm(s) -> str:
    return str(s or "").replace(" ", "").upper()


def tr200(name: str | None, index_name: str | None) -> bool:
    """기초지수가 '코스피 200 TR'인 ETF(그 줄의 기초지수 값 = 코스피 200 총수익 지수). KOSPI 시리즈 서비스에는 TR 지수가 없다(probe 2026-12-02)."""
    return _norm(index_name) == "코스피200TR" or ("200TR" in _norm(name) and "레버리지" not in _norm(name) and "인버스" not in _norm(name))


def keep_etf(code: str | None, name: str | None, index_name: str | None) -> bool:
    """실험에 쓰는 ETF만: 코스피200 대표(069500), 코스피 200 TR 추종(총수익 지수 값), S&P500 이름이 든 것(검산 G2·G3용),
    미국 주식 ETF(후보 장부의 퀄리티·러셀2000·배당다우존스·나스닥100 등 — 이 줄을 넣은 날부터 앞으로만 쌓인다)."""
    return code == KODEX200 or tr200(name, index_name) or "S&P500" in _norm(name) or "S&P500" in _norm(index_name) or us_like(name, index_name)


def raw(fetch: Fetch, what: str, d: date, key: str) -> list[dict]:
    """하루치 원본 줄. 휴장일은 빈 목록. 요청한 날과 다른 날이 오면 멈춘다."""
    if what not in SERVICES:
        raise ValueError(f"what: {sorted(SERVICES)} 중 하나")
    data = get_json(fetch, f"{BASE}/{SERVICES[what]}.json", {"basDd": d.strftime("%Y%m%d")}, {"AUTH_KEY": key}, source=f"krx/{what}")
    return out_block(data, f"krx/{what}", d)


def idx_rows(rows: list[dict], d: date) -> list[dict]:
    out = []
    for r in rows:
        v = {dst: r.get(src) for src, dst in IDX_FIELDS.items()}
        name = str(v.get("name") or "").strip()
        if not name:
            continue
        flt = num(v.get("flt_rt"))
        out.append({"date": d.isoformat(), "cls": str(v.get("cls") or "").strip(), "name": name, "close": num(v.get("close")),
                    "ret": None if flt is None else flt / 100.0, "open": num(v.get("open")), "high": num(v.get("high")),
                    "low": num(v.get("low")), "volume": num(v.get("volume")), "value": num(v.get("value")), "mcap": num(v.get("mcap"))})
    return out


def etf_rows(rows: list[dict], d: date) -> list[dict]:
    out = []
    for r in rows:
        v = {dst: r.get(src) for src, dst in ETF_FIELDS.items()}
        code, _isin, name = ident(r)
        index_name = str(v.get("index_name") or "").strip() or None
        if not code or not keep_etf(code, name, index_name):
            continue
        flt = num(v.get("flt_rt"))
        out.append({"date": d.isoformat(), "code": code, "name": name, "close": num(v.get("close")), "nav": num(v.get("nav")),
                    "ret": None if flt is None else flt / 100.0, "net_assets": num(v.get("net_assets")), "index_name": index_name,
                    "index_close": num(v.get("index_close")), "value": num(v.get("value")), "shares": num(v.get("shares"))})
    return out


def etf_all_rows(rows: list[dict], d: date) -> list[dict]:
    """15차(설계 #323, 같은 지수 ETF 상대 괴리): 레버리지·인버스를 뺀 그날 모든 ETF 줄(거래량 포함). 경로 `kr/etf_all/` — 기존 `kr/etf/`와 장부는 그대로."""
    out = []
    for r in rows:
        v = {dst: r.get(src) for src, dst in ETF_FIELDS.items()}
        code, _isin, name = ident(r)
        if not code or any(w in _norm(name) for w in LEV_WORDS):
            continue
        flt = num(v.get("flt_rt"))
        out.append({"date": d.isoformat(), "code": code, "name": name, "close": num(v.get("close")), "nav": num(v.get("nav")),
                    "ret": None if flt is None else flt / 100.0, "net_assets": num(v.get("net_assets")),
                    "index_name": str(v.get("index_name") or "").strip() or None, "index_close": num(v.get("index_close")),
                    "value": num(v.get("value")), "shares": num(v.get("shares")), "volume": num(v.get("volume"))})
    return out


PARSE = {"idx": (idx_rows, IDX_COLS), "etf": (etf_rows, ETF_COLS), "etf_all": (etf_all_rows, ETF_ALL_COLS)}


def weekdays(first: date, last: date) -> list[date]:
    n = (last - first).days + 1
    return [first + timedelta(days=i) for i in range(max(n, 0)) if (first + timedelta(days=i)).weekday() < 5]


WAIT_DAYS = 7                                                              # --recheck 7과 같은 창: 이보다 가까운 빈 거래일은 아직 안 올라온 것으로 기다린다
NAME_K200 = "코스피 200"


def _in_calendar(d: date) -> bool:
    return KR_MIN_YEAR <= d.year <= KR_MAX_YEAR


def _calendar_trading(d: date) -> bool:
    """달력이 거래일이라고 하는 날(지원 연도 안 + 정규장 거래일)."""
    return _in_calendar(d) and is_kr_session(d)


def _num_ok(v) -> bool:
    return v is not None and not pd.isna(v)


def ok_day(what: str, d: date, raw_rows: list[dict], parsed: list[dict], prev: tuple | None) -> bool:
    """'받은 날'인가. 달력이 거래일이라고 하는 날(KR_MIN_YEAR~KR_MAX_YEAR)에만 값을 검사하고, 그 밖의 날은 True(검사 없음).
    원본 줄은 있는데 읽은 줄이 0이면(필드 이름이 바뀐 셈) HttpError. 원본 0줄이면 False.
    idx: 이름이 '코스피 200'인 줄의 종가가 값. etf·etf_all: 069500 줄의 종가·NAV가 값이고 거래대금 > 0이며,
    (종가, 거래대금)이 prev(앞 받은 날의 (종가, 거래대금))와 같지 않을 것(같으면 앞 날 되풀이)."""
    if not _calendar_trading(d):
        return True
    if not raw_rows:
        return False
    if not parsed:
        raise HttpError(f"krx/{what}: {d.isoformat()} 응답 모양 이상(읽은 줄 없음)")
    if what == "idx":
        return any(r["name"] == NAME_K200 and _num_ok(r["close"]) for r in parsed)
    k = next((r for r in parsed if r["code"] == KODEX200), None)
    if k is None or not _num_ok(k["close"]) or not _num_ok(k["nav"]) or not _num_ok(k["value"]) or not k["value"] > 0:
        return False
    return prev is None or (k["close"], k["value"]) != prev


def _prev_etf(what: str, d: date, buf: dict[int, list[dict]], frames: dict, store) -> tuple | None:
    """d보다 앞선 날 가운데 069500 줄의 종가가 값이고 거래대금 > 0인 가장 늦은 줄의 (종가, 거래대금)(round10.etf_trading_days와 같은 기준,
    NAV 조건 없음). 이번 run에서 받은 줄(buf)과 저장된 해마다 parquet을 합쳐 d의 해에서 찾고, 없으면 작년에서 찾는다."""
    iso = d.isoformat()
    for y in (d.year, d.year - 1):
        cands = [(r["date"], r["close"], r["value"]) for r in buf.get(y, []) if r["code"] == KODEX200]
        if y not in frames:
            frames[y] = store.get_frame(f"kr/{what}/{y}.parquet")
        df = frames[y]
        if df is not None and not df.empty:
            k = df[df["code"] == KODEX200]
            cands += list(zip(k["date"].astype(str), k["close"], k["value"]))
        cands = [c for c in cands if c[0] < iso and _num_ok(c[1]) and _num_ok(c[2]) and c[2] > 0]
        if cands:
            best = max(cands, key=lambda c: c[0])
            return float(best[1]), float(best[2])
    return None


def run(fetch: Fetch, store, key: str, what: str, calls: int, *, last: date | None = None, recheck: int = 0, log=print, sleep=time.sleep) -> dict:
    """아직 안 받은 평일을 calls번까지 부른다. 해마다 parquet 하나(받은 줄을 덧붙임), manifest는 {날짜: 줄 수}(휴장일 0).
    recheck: last에서 그 날수 안의 '줄 0'(휴장일로 적힌) 날을 다시 부른다 — 매일 이어 받을 때 아직 안 올라온 날을 휴장일로 굳히지 않으려고.
    달력이 거래일이라는 날이 비었거나 값 검사(ok_day)에 못 미치면: last에서 7일 안이면 manifest에 적지 않고 거기서 멈춘다(stopped 'not_ready', wait=그 날).
    7일 넘게 지났으면 임시휴장일일 수 있어 보류하고 뒤의 '받은 날'이 나오면 교차 확인(etf는 지수 manifest) 뒤 0으로 적는다. 안 나오면 stale.
    반환의 wait는 이 날 앞까지만 이어진다는 뜻(멈춘 날, 없으면 None)."""
    parse, cols = PARSE[what]
    last = last or (date.today() - timedelta(days=1))
    man = store.get_json(f"kr/{what}/manifest.json", {}) or {}
    if recheck:
        lo = last - timedelta(days=recheck)
        for k_ in [k for k, v in man.items() if not v and date.fromisoformat(k) > lo]:
            man.pop(k_)
    todo = [d for d in weekdays(FIRST, last) if d.isoformat() not in man]
    buf: dict[int, list[dict]] = {}
    frames: dict = {}
    held: list[date] = []
    n_calls, stopped, wait = 0, None, None
    iman = (store.get_json("kr/idx/manifest.json", {}) or {}) if what != "idx" else {}

    def flush():
        for y, rows in sorted(buf.items()):
            if not rows:
                continue
            old = store.get_frame(f"kr/{what}/{y}.parquet")
            new = pd.DataFrame(rows, columns=cols)
            df = new if old is None or old.empty else pd.concat([old, new], ignore_index=True)
            df = df.drop_duplicates(subset=[c for c in ("date", "name", "code") if c in df.columns], keep="last")
            store.put_frame(f"kr/{what}/{y}.parquet", df.sort_values("date").reset_index(drop=True))
        buf.clear()
        frames.clear()
        store.put_json(f"kr/{what}/manifest.json", man)

    def early(d: date) -> str:
        return min([d, *held]).isoformat()

    def confirm_held() -> date | None:
        """보류한 날을 0으로 적어도 되나. idx는 그대로 적고, etf·etf_all은 지수 manifest 값이 0(임시휴장 확인)일 때만. 막힌 가장 이른 날(없으면 None)."""
        if what == "idx":
            return None
        cur = store.get_json("kr/idx/manifest.json", {}) or {}
        return next((h for h in held if cur.get(h.isoformat()) != 0), None)

    for d in todo:
        if n_calls >= calls:
            stopped, wait = "calls", early(d)
            break
        calendar_day = _calendar_trading(d)
        believed = calendar_day or d.year > KR_MAX_YEAR                  # 달력이 없는 먼 해는 모름 → 거래일 쪽
        try:
            rr = raw(fetch, what, d, key)
            rows = parse(rr, d)
            prev = _prev_etf(what, d, buf, frames, store) if (calendar_day and what != "idx" and rr and rows) else None
            if calendar_day:
                got = ok_day(what, d, rr, rows, prev)
            else:
                got = bool(rr)
                if believed and rr and not rows:                          # 달력 밖 연도: 값 검사는 없지만 읽은 줄이 0이면 필드가 바뀐 것
                    raise HttpError(f"krx/{what}: {d.isoformat()} 응답 모양 이상(읽은 줄 없음)")
        except HttpError as e:
            stopped, wait = f"{type(e).__name__}: {str(e)[:100]}", early(d)
            break
        n_calls += 1
        if believed and got:                                              # 받은 날: 보류를 풀어 줄 수 있다
            if calendar_day and what != "idx" and iman.get(d.isoformat(), -1) == 0:
                # 지수가 이 거래일을 휴장으로 굳혔다 → 저장하지 않고, 지수 0을 지워 다음 실행의 idx가 다시 묻게 한다
                cur = store.get_json("kr/idx/manifest.json", {}) or {}
                cur.pop(d.isoformat(), None)
                store.put_json("kr/idx/manifest.json", cur)
                stopped, wait = "stale", early(d)
                break
            blocked = confirm_held()
            if blocked is not None:
                stopped, wait = "stale", blocked.isoformat()
                break
            for h in held:
                man[h.isoformat()] = 0
            if held:
                log(f"krx {what}: 거래일인데 줄 없는 날 {len(held)}일을 휴장으로 적음")
            held.clear()
            man[d.isoformat()] = len(rows)
            buf.setdefault(d.year, []).extend(rows)
        elif not believed:                                                # 휴장일·달력 앞 연도: 지금처럼 그대로
            man[d.isoformat()] = len(rows)
            buf.setdefault(d.year, []).extend(rows)
        elif (last - d).days < WAIT_DAYS:                                 # 아직 안 올라온 것으로 보고 거기서 기다린다
            stopped, wait = ("stale" if held else "not_ready"), early(d)
            break
        elif rr and what == "idx":                                        # 지수는 휴장일에 줄을 주지 않는다 → 줄이 있는데 못 받았으면 휴장이 아니다
            stopped, wait = "stale", early(d)
            break
        else:
            held.append(d)
        if len(buf) > 1 or sum(len(v) for v in buf.values()) > 200_000:
            flush()
        sleep(0.12)
    if held and stopped in (None, "not_ready"):
        stopped, wait = "stale", held[0].isoformat()
    flush()
    got_days = sorted(k for k, v in man.items() if v)
    s = {"what": what, "calls": n_calls, "left": max(len(todo) - n_calls, 0), "days_with_rows": len(got_days), "holidays": sum(1 for v in man.values() if not v),
         "first": got_days[0] if got_days else None, "last": got_days[-1] if got_days else None, "rows": int(sum(man.values())), "stopped": stopped, "wait": wait}
    log(f"krx {what} 요약: {s}")
    return s


def run_all(fetch: Fetch, store, key: str, whats: list[str], calls: int, *, recheck: int = 0, last: date | None = None, log=print, sleep=time.sleep) -> int:
    """whats를 차례로 받는다. idx가 wait(not_ready·stale·calls·HttpError)를 돌려주면 뒤의 etf·etf_all은 last를 그 하루 전으로 줄여
    지수와 ETF 날짜가 어긋나지 않게 한다. 종료 코드: stale이나 HttpError가 하나라도 있으면 1, 그 밖(None·calls·not_ready)은 0."""
    cur = last or (date.today() - timedelta(days=1))
    bad = False
    for what in whats:
        s = run(fetch, store, key, what, calls, last=cur, recheck=recheck, log=log, sleep=sleep)
        if s["stopped"] not in (None, "calls", "not_ready"):
            bad = True
        if what == "idx" and s["wait"]:
            cur = min(cur, date.fromisoformat(s["wait"]) - timedelta(days=1))
    return 1 if bad else 0


def load(store, what: str, *, strict: bool = False) -> pd.DataFrame:
    """R2에 받아 둔 해마다 파일을 이어 붙인다(없으면 빈 표). strict=True면 목록이 없거나 값이 있는 해의 파일이 없을 때 RuntimeError."""
    raw_man = store.get_json(f"kr/{what}/manifest.json", {})
    if strict:
        if not isinstance(raw_man, dict) or any(v is not None and (isinstance(v, bool) or not isinstance(v, (int, float))) for v in raw_man.values()):
            raise RuntimeError(f"kr/{what}: 받은 목록 없음")
        years = sorted({int(k[:4]) for k, v in raw_man.items() if v and v > 0})
        if not years:
            raise RuntimeError(f"kr/{what}: 받은 목록 없음")
    else:
        man = raw_man or {}
        years = sorted({int(k[:4]) for k, v in man.items() if v})
    parts = []
    for y in years:
        f = store.get_frame(f"kr/{what}/{y}.parquet")
        if strict and (f is None or not len(f)):
            raise RuntimeError(f"kr/{what}/{y}.parquet 없음")
        if f is not None:
            parts.append(f)
    if not parts:
        return pd.DataFrame(columns=PARSE[what][1])
    df = pd.concat(parts, ignore_index=True)
    df["date"] = pd.to_datetime(df["date"])
    return df.sort_values("date").reset_index(drop=True)


def probe(fetch: Fetch, d: date, key: str, log=print) -> dict:
    """첫 실행용: 응답이 오나, 아는 필드가 다 있나. 지수는 '200'이 든 지수 이름(공개 지수명)과 TR 여부, ETF는 건수·있는지만."""
    out = {}
    for what, fields in (("idx", IDX_FIELDS), ("etf", ETF_FIELDS)):
        try:
            rows = raw(fetch, what, d, key)
        except HttpError as e:
            out[what] = {"오류": str(e)[:120]}
            log(f"krx probe {what} {d}: {out[what]}")
            continue
        keys = sorted({k for r in rows for k in r})
        info = {"줄 수": len(rows), "필드 수": len(keys),
                "모르는 필드": [k for k in keys if k not in fields and k not in KNOWN_EXTRA and k not in ("ISU_CD", "ISU_SRT_CD", "ISU_NM", "ISU_ABBRV")],
                "없는 필드": [k for k in fields if k not in keys]}
        if what == "idx":
            names = sorted({str(r.get("IDX_NM") or "").strip() for r in rows})
            k200 = [n for n in names if "200" in n and "코스피" in n]
            info.update({"코스피200 계열 지수 이름": k200[:30], "코스피 200 있음": "코스피 200" in names,
                         "TR 이름 있음": any("TR" in _norm(n) for n in k200)})
        else:
            kept = etf_rows(rows, d)
            info.update({"남기는 줄": len(kept), "069500 있음": any(r["code"] == KODEX200 for r in kept),
                         "S&P500 이름 ETF 수": sum(1 for r in kept if "S&P500" in _norm(r["name"]) or "S&P500" in _norm(r["index_name"])),
                         "코스피 200 TR 추종 ETF 수": sum(1 for r in kept if tr200(r["name"], r["index_name"])),
                         "NAV 있는 줄": sum(1 for r in kept if r["nav"] is not None)})
        out[what] = info
        log(f"krx probe {what} {d}: {info}")
    return out


US_WORDS = ("미국", "나스닥", "NASDAQ", "S&P", "다우존스", "DOWJONES", "RUSSELL", "러셀", "PHLX", "필라델피아")   # 18차 K1 실시간 줄 그릇과 같게(2026-12-05)


def us_like(name: str | None, index_name: str | None) -> bool:
    """이름이나 기초지수 이름이 미국 주식을 가리키는 ETF(13차 S2 실행 가능 점검용)."""
    n, i = _norm(name), _norm(index_name)
    return any(_norm(w) in n or _norm(w) in i for w in US_WORDS)


def hedged(name: str | None) -> bool:
    """환헤지 표시: 국내 ETF 이름 끝의 '(H)'."""
    return "(H)" in _norm(name)


def etf_names(fetch: Fetch, store, key: str, asked: list[date], *, log=print, sleep=time.sleep, back: int = 7) -> dict:
    """정한 날마다(휴장이면 앞 평일로 최대 back일) 상장 ETF 전부를 한 번 불러 미국 주식 ETF의 이름·기초지수·환헤지 표시만 남긴다.
    R2 `kr/etf_names/<그날>.json`({date, asked, rows:[{code, name, index_name, hedged}]}) + `kr/etf_names/manifest.json`. 로그에는 건수만."""
    man = store.get_json("kr/etf_names/manifest.json", {}) or {}
    out = {}
    for a in asked:
        d, rows = a, []
        for _ in range(back):
            while d.weekday() >= 5:
                d -= timedelta(days=1)
            rows = raw(fetch, "etf", d, key)
            sleep(0.12)
            if rows:
                break
            d -= timedelta(days=1)
        if not rows:
            log(f"{a}: {back}일 안에 줄이 없음")
            out[a.isoformat()] = None
            continue
        kept = []
        for r in rows:
            code, _isin, name = ident(r)
            index_name = str(r.get("IDX_IND_NM") or "").strip() or None
            if code and us_like(name, index_name):
                kept.append({"code": code, "name": name, "index_name": index_name, "hedged": hedged(name)})
        kept.sort(key=lambda x: x["code"])
        store.put_json(f"kr/etf_names/{d.isoformat()}.json", {"date": d.isoformat(), "asked": a.isoformat(), "rows": kept})
        man[a.isoformat()] = {"date": d.isoformat(), "all": len(rows), "kept": len(kept), "unhedged": sum(1 for k in kept if not k["hedged"])}
        out[a.isoformat()] = man[a.isoformat()]
        log(f"ETF 이름 {a} → {d}: 전체 {len(rows)} · 미국 주식 {len(kept)} · 환노출 {man[a.isoformat()]['unhedged']}")
    store.put_json("kr/etf_names/manifest.json", man)
    return out


def load_names(store, asked: str) -> pd.DataFrame | None:
    """etf_names가 남긴 그날 목록(없으면 None)."""
    m = (store.get_json("kr/etf_names/manifest.json", {}) or {}).get(asked)
    if not m:
        return None
    js = store.get_json(f"kr/etf_names/{m['date']}.json", None)
    return None if js is None else pd.DataFrame(js["rows"], columns=["code", "name", "index_name", "hedged"])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--what", choices=["idx", "etf", "both", "etf_all"], default="both", help="etf_all: 레버리지·인버스 뺀 모든 ETF → kr/etf_all/(15차)")
    ap.add_argument("--calls", type=int, default=4500, help="이번 실행에서 부를 최대 횟수(서비스마다)")
    ap.add_argument("--probe", action="store_true", help="하루만 불러 응답 형식만 확인(저장하지 않음)")
    ap.add_argument("--probe-date", default="2015-06-15")
    ap.add_argument("--recheck", type=int, default=0, help="최근 며칠 안의 '줄 0' 날을 다시 부른다(매일 이어 받기용)")
    ap.add_argument("--names", default="", help="쉼표로 나눈 날짜(예 2026-11-30,2025-11-28)마다 미국 주식 ETF 이름 목록만 저장")
    a = ap.parse_args()
    key = os.environ.get("KRX_API_KEY")
    if not key:
        print("KRX_API_KEY 없음 → 건너뜀")
        return 0
    from quant.ingest.http import requests_fetch
    if a.probe:
        res = probe(requests_fetch(), date.fromisoformat(a.probe_date), key)
        return 0 if all("오류" not in v for v in res.values()) else 1
    from quant.dl.store import R2, configured
    if not configured():
        print("R2 키 없음 → 건너뜀")
        return 0
    if a.names:
        res = etf_names(requests_fetch(), R2(), key, [date.fromisoformat(x.strip()) for x in a.names.split(",") if x.strip()])
        return 0 if all(v for v in res.values()) else 1
    return run_all(requests_fetch(), R2(), key, ["idx", "etf"] if a.what == "both" else [a.what], a.calls, recheck=a.recheck)


if __name__ == "__main__":
    raise SystemExit(main())
