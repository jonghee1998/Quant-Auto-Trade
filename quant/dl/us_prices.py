"""미국 주식(옛 S&P 500 구성 기호)·ETF 일별 시세를 Tiingo 무료 한도 안에서 R2 `us/`에 모은다. python -m quant.dl.backfill --batch 40

자료만 모은다: 실험·판정은 하나도 돌리지 않고 이 자료를 읽는 코드도 없다. 응답의 열을 그대로 둔다(빈 날 메우기·0 채우기·줄 버리기 없음).
R2(`R2` 클래스가 앞에 `dl/`을 붙임): us/px/<기호>.parquet, us/manifest.json, us/usage.json, us/members.csv, us/list/<받은 날>.parquet, us/status.json.
로그·status.json은 건수만(공개 로그: 기호·이름·값 없음). 회사가 같은지는 판정하지 않는다(identity "unchecked").
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import zipfile
from collections import Counter
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pandas as pd

from quant.ingest.http import HttpError

from . import members as M

LIST_URL = "https://apimedia.tiingo.com/docs/tiingo/daily/supported_tickers.zip"
API = "https://api.tiingo.com/tiingo/daily"
ET = ZoneInfo("America/New_York")
COLS = ["date", "open", "high", "low", "close", "volume", "adjOpen", "adjHigh", "adjLow", "adjClose", "adjVolume", "divCash", "splitFactor"]
PRICE_FROM = "1995-01-01"
MEMBER_FROM = "1996-01-01"
ETF_START_MAX = "2010-12-31"

# Tiingo 무료: 한 달 500종목·한 시간 50번·하루 1,000번·한 달 1GB(2026-12-31 가격 페이지). 500 = 매일 수집·화면·lab-data etf-px 180 + 백필 300 + 여유 20(2027-01-01 매일 수집에 장부 전용 SCHD 한 종목이 늘어 180→181, 여유 19)
MONTH_SYMBOLS = 300
HOUR_REQUESTS = 40
DAY_REQUESTS = 900
MONTH_BYTES = 700_000_000
STREAK_5XX = 3

ETF_KINDS = {
    "채권": "AGG BND TIP LQD HYG JNK MUB EMB BWX BIL SHV CWB IEI TLH".split(),
    "원자재·통화": "SLV USO UNG DBA GSG IAU PPLT UUP FXE FXY".split(),
    "부동산": "IYR RWX".split(),
    "크기·성격": "MDY IJH IJR IWB IWD IWF IWN IWO RSP VTI VTV VUG VIG DVY SDY USMV MTUM QUAL VLUE SCHD".split(),
    "산업": "SMH IBB XBI KRE KBE XHB ITB XRT XME XOP OIH GDX IYT ITA IYZ".split(),
    "나라·지역": "VEA VWO ACWI VT EWG EWU EWC EWA EWH EWI EWP EWQ EWL EWS EWW EZA EPP ILF FXI RSX".split(),
}
DAILY_KIND = "매일 수집"
DONE = ("받음", "없음", "0건")
SCREENED = ("목록에 없음", "기간 안 맞음")
GROUPS = ("etf_kind", "member", "etf_list")


def _utc(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def _iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _day(d: str, days: int) -> str:
    return str((pd.Timestamp(d) + pd.Timedelta(days=days)).date())


# ------------------------------------------------------------ 매일 수집이 먼저
def ingest_gate(fetch, repo: str | None, now: datetime) -> str | None:
    """쉬어야 하면 까닭, 물어도 되면 None. 공개 Actions 기록을 못 읽어도 쉰다."""
    hm = now.hour * 60 + now.minute
    if 4 * 60 + 30 <= hm < 5 * 60 + 37:
        return "매일 수집 시각(04:30~05:37 UTC)"
    if not repo:
        return "수집 기록을 못 읽음(저장소 이름 없음)"
    try:
        r = fetch(f"https://api.github.com/repos/{repo}/actions/workflows/ingest.yml/runs", {"per_page": 40},
                  {"Accept": "application/vnd.github+json"})
        if r.status != 200:
            return f"수집 기록을 못 읽음(HTTP {r.status})"
        runs = r.json()["workflow_runs"]
        parsed = [(x["status"], x["event"], _utc(x["created_at"]), _utc(x["updated_at"])) for x in runs]
    except Exception as e:  # noqa: BLE001
        return f"수집 기록을 못 읽음({type(e).__name__})"
    if any(p[0] != "completed" for p in parsed):
        return "수집이 돌거나 기다리는 중"
    done = [p for p in parsed if p[0] == "completed"]
    if not done:
        return "수집 기록이 비어 있음"
    if now - max(p[3] for p in done) <= timedelta(minutes=60):
        return "마지막 수집이 끝난 지 60분이 안 됨"
    anchor = now.replace(hour=5, minute=37, second=0, microsecond=0)
    if anchor > now:
        anchor -= timedelta(days=1)
    n = sum(1 for p in done if p[1] == "schedule" and p[2] >= anchor)
    midnight = (anchor + timedelta(days=1)).replace(hour=0, minute=0)
    if n >= 2 or (n == 1 and now >= midnight):
        return None
    return "오늘 몫 예약 수집이 아직 안 끝남"


# ------------------------------------------------------------ 한도
def _free() -> set[str]:
    from quant.ingest.universe import US_ETFS, US_STOCKS
    return set(US_ETFS) | set(US_STOCKS)


def _new_usage(month: str) -> dict:
    return {"month": month, "symbols": [], "bytes": 0, "requests": [], "list_month": None, "list_date": None, "streak": {}, "back": []}


def _load_usage(r2, manifest: dict, month: str, now: datetime) -> dict:
    u = r2.get_json("us/usage.json", None)
    if u is None:
        u = _new_usage(month)
        free = _free()
        for s, e in manifest.items():  # usage.json이 없으면 이번 달 받은 기록으로 다시 센다(0부터 세지 않음)
            at = e.get("fetched_at")
            if e.get("status") in DONE and at:
                if _utc(at).astimezone(ET).strftime("%Y-%m") == month:
                    if s not in free:
                        u["symbols"].append(s)
                    u["bytes"] += int(e.get("body_bytes") or 0)
                n = 1 if e.get("meta") is None else 2  # 회사 정보 답이 없으면 요청 한 번뿐
                u["requests"] += [at] * n  # 최근 60분·하루 요청도 기록에서 다시 센다
    if u.get("month") != month:  # 달은 미국 동부 시각으로 바뀐다
        u.update({"month": month, "symbols": [], "bytes": 0})
    cut = now - timedelta(hours=24)
    u["requests"] = [t for t in u.get("requests", []) if _utc(t) > cut]
    return u


def _hour_used(u: dict, now: datetime) -> int:
    return sum(1 for t in u["requests"] if _utc(t) > now - timedelta(minutes=60))


# ------------------------------------------------------------ Tiingo 목록
def _parse_list(raw: bytes) -> pd.DataFrame:
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        text = z.read(z.namelist()[0]).decode("utf-8", "replace")
    rows = [{k: (v or "").strip() for k, v in r.items() if k} for r in csv.DictReader(io.StringIO(text))]
    cols = ["ticker", "exchange", "assetType", "priceCurrency", "startDate", "endDate"]
    df = pd.DataFrame(rows, columns=cols).fillna("")
    df["ticker"] = df["ticker"].str.upper()
    return df


def _list_rows(df: pd.DataFrame) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for r in df.to_dict("records"):
        out.setdefault(r["ticker"], []).append({k: str(v) for k, v in r.items()})
    return out


def _overlap(rows: list[dict], spells: list[M.Spell]) -> bool:
    for r in rows:
        a, b = (r.get("startDate") or "")[:10], (r.get("endDate") or "")[:10] or "9999-12-31"
        if not a:
            continue
        if any((s.end is None or a < s.end) and s.start <= b for s in spells):  # 끝 날은 빠진 날(members_on과 같음)
            return True
    return False


def _lk(sym: str) -> str:
    """Tiingo 목록은 점 대신 -로 적는다(BRK.B → BRK-B)."""
    return sym.replace(".", "-")


def _alts(sym: str, listed: dict[str, list[dict]], spells: list[M.Spell]) -> list[str]:
    out = []
    k = _lk(sym)
    for c in (k + "Q", k[:-1] + "Q"):
        if c != k and c in listed and _overlap(listed[c], spells) and c not in out:
            out.append(c)
    return out


# ------------------------------------------------------------ 차례
def build_queue(spells: list[M.Spell], listed_df: pd.DataFrame) -> tuple[list[str], dict[str, dict], dict[str, list[str]]]:
    """(차례, 기호별 {groups, etf_kind}, 묶음별 기호)."""
    from quant.ingest.universe import US_ETFS
    info: dict[str, dict] = {}
    order: list[str] = []
    per: dict[str, list[str]] = {g: [] for g in GROUPS}

    def add(sym, group, kind=None):
        if sym not in info:
            info[sym] = {"groups": [], "etf_kind": None}
            order.append(sym)
        if group not in info[sym]["groups"]:
            info[sym]["groups"].append(group)
            per[group].append(sym)
        if kind and not info[sym]["etf_kind"]:
            info[sym]["etf_kind"] = kind

    for kind, syms in [*ETF_KINDS.items(), (DAILY_KIND, list(US_ETFS))]:
        for s in syms:
            add(s, "etf_kind", kind)
    for s in M.sample(spells, 10**9, (MEMBER_FROM, "9999-12-31")):
        add(s, "member")
    etf = listed_df[(listed_df["assetType"].str.lower() == "etf") & (listed_df["priceCurrency"].str.upper() == "USD")
                    & (listed_df["startDate"] != "") & (listed_df["startDate"].str[:10] <= ETF_START_MAX)]
    first = etf.assign(_s=etf["startDate"].str[:10]).groupby("ticker")["_s"].min()
    for sym in sorted(first.index, key=lambda t: (first[t], t)):
        add(sym, "etf_list")
    return order, info, per


# ------------------------------------------------------------ 요청
class _Stop(Exception):
    def __init__(self, kind, reason, n=0):
        self.kind, self.reason, self.n = kind, reason, n  # kind: "stop"(멈춤, 0) | "5xx" | "unknown"(1)


def _call(fetch, url, params, token, valid):
    """('ok', 데이터, 글자수) | ('none', None, 글자수). 404 말고는 _Stop. 다시 시도하지 않는다."""
    r = fetch(url, params, {"Authorization": f"Token {token}"})
    n = len((r.text or "").encode())
    if r.status == 404:
        return "none", None, n
    if r.status == 429 or r.status == 0:
        raise _Stop("stop", "한도·연결 문제", n)
    if r.status >= 500:
        raise _Stop("5xx", f"HTTP {r.status}", n)
    if r.status != 200:
        raise _Stop("unknown", f"모르는 응답(HTTP {r.status})", n)
    try:
        data = r.json()
    except json.JSONDecodeError:
        raise _Stop("unknown", "모르는 응답(JSON 아님)", n) from None
    if not valid(data):
        raise _Stop("unknown", "모르는 응답(모양이 다름)", n)
    return "ok", data, n


def _valid_prices(d) -> bool:
    return isinstance(d, list) and all(isinstance(x, dict) and all(c in x for c in COLS) for x in d)


def _valid_meta(d) -> bool:
    return isinstance(d, dict) and "ticker" in d


def _frame_bytes(df: pd.DataFrame) -> bytes:
    buf = io.BytesIO()
    df.to_parquet(buf, index=False)
    return buf.getvalue()


# ------------------------------------------------------------ 현황(건수만)
def _spell_class(entry, spell: M.Spell) -> str:
    if entry is None:
        return "아직 안 물음"
    if entry.get("status") != "받음" or not entry.get("first"):
        return "하나도 없음"
    s, e = max(spell.start, MEMBER_FROM), spell.end or entry.get("asked_to") or "9999-12-31"
    if entry["first"] > e or entry["last"] < s or (spell.end and entry["first"] >= spell.end):  # 끝 날은 빠진 날
        return "하나도 없음"
    if entry["first"] <= _day(s, 31) and entry["last"] >= _day(e, -31):
        return "기간 다 맞음(회사 미확인)"
    return "일부"


def status_of(spells, manifest, per, list_date, usage, listed=None) -> dict:
    out: dict = {"groups": {}, "list_date": list_date}
    for g in GROUPS:
        syms = per.get(g, [])
        c = Counter(manifest[s]["status"] for s in syms if s in manifest)
        out["groups"][g] = {"total": len(syms), "got": c.get("받음", 0), "status": dict(c), "left": sum(1 for s in syms if s not in manifest)}
    live = [s for s in spells if (s.end or "9999-12-31") >= MEMBER_FROM]
    sp_all, sp_end = Counter(), Counter()
    for sp in live:
        k = _spell_class(manifest.get(sp.ticker), sp)
        sp_all[k] += 1
        if sp.end:
            sp_end[k] += 1
    out["spells"], out["spells_ended"] = dict(sp_all), dict(sp_end)
    etf = [s for g in ("etf_kind", "etf_list") for s in per.get(g, [])]
    cut = _day(list_date, -7) if list_date else None
    ended = 0
    for s in dict.fromkeys(etf):
        rows = (listed or {}).get(_lk(s)) or (manifest.get(s) or {}).get("list_rows", [])  # 최신 목록 전체로 센다
        ends = [r.get("endDate", "")[:10] for r in rows]
        ended += bool(cut and ends and all(e and e < cut for e in ends))
    out["etf_ended"] = ended
    out["alt_candidates"] = sum(1 for e in manifest.values() if e.get("alt_candidates"))
    out["month"] = {"symbols": len(usage["symbols"]), "symbols_max": MONTH_SYMBOLS, "bytes": usage["bytes"], "bytes_max": MONTH_BYTES}
    return out


def _log_status(st: dict, log) -> None:
    for g, v in st["groups"].items():
        log(f"{g}: 전체 {v['total']} 받음 {v['got']} 상태 {v['status']} 남음 {v['left']}")
    log(f"지수 구간 {st['spells']} / 끝난 구간 {st['spells_ended']}")
    log(f"ETF 이미 끝난 것 {st['etf_ended']}, 대체 기호 후보 {st['alt_candidates']}, 이번 달 기호 {st['month']['symbols']}/{MONTH_SYMBOLS} 용량 {st['month']['bytes']}/{MONTH_BYTES}")


# ------------------------------------------------------------ 한 번 실행
def run(r2, fetch, token: str, batch: int = HOUR_REQUESTS, now=None, repo: str | None = None, log=print) -> int:
    """종료 코드: 0(끝·쉼·한도·연결 문제로 멈춤) / 1(모르는 응답·같은 기호 5xx가 세 번 이어짐)."""
    t = (now or (lambda: datetime.now(timezone.utc)))()
    month = t.astimezone(ET).strftime("%Y-%m")
    et_today = t.astimezone(ET).date()
    asked_to = str(et_today - timedelta(days=1))

    why = ingest_gate(fetch, repo, t)
    if why:
        log(f"쉼: {why}")
        return 0
    manifest = r2.get_json("us/manifest.json", {}) or {}
    usage = _load_usage(r2, manifest, month, t)
    cap = batch  # 이번 실행에 물을 요청 수. 지난 실행 요청은 시간당 한도(HOUR_REQUESTS)에서만 센다
    if cap < 2 or HOUR_REQUESTS - _hour_used(usage, t) < 2:
        log("쉼: 최근 60분 요청 한도")
        return 0

    try:
        spells = M.fetch_spells(fetch)
        if usage.get("list_month") != month or r2.get_frame(f"us/list/{usage.get('list_date')}.parquet") is None:
            lr = fetch(LIST_URL, None, None)  # 다시 시도하지 않는다
            if lr.status == 429 or lr.status == 0 or lr.status >= 500:
                log("쉼: 목록 받기 한도·연결 문제")
                return 0
            if lr.status != 200:
                log(f"멈춤: 목록 모르는 응답(HTTP {lr.status})")
                return 1
            lst = _parse_list(lr.content)
            usage["list_month"], usage["list_date"] = month, str(et_today)
            r2.put_frame(f"us/list/{et_today}.parquet", lst)
            for s in [s for s, e in manifest.items() if e.get("status") in SCREENED]:
                manifest.pop(s)  # 새 목록으로 다시 판정
            r2.put_json("us/manifest.json", manifest)  # 옛 판정을 지운 것을 먼저 저장(usage의 목록 기록보다 앞)
            r2.put_json("us/usage.json", usage)
            new_list = True
        else:
            lst, new_list = r2.get_frame(f"us/list/{usage['list_date']}.parquet"), False
    except (zipfile.BadZipFile, KeyError, IndexError):
        log("멈춤: 목록 파일 모양이 다름")
        return 1
    except HttpError as e:
        log(f"쉼: 목록·구성종목 받기 실패({str(e)[:40]})")
        return 1 if "HTTP 4" in str(e) and "HTTP 429" not in str(e) else 0
    r2.put("us/members.csv", ("ticker,start_date,end_date\n" + "\n".join(f"{s.ticker},{s.start},{s.end or ''}" for s in spells)).encode())

    order, info, per = build_queue(spells, lst)
    listed = _list_rows(lst)
    by_tk: dict[str, list[M.Spell]] = {}
    for s in spells:
        by_tk.setdefault(s.ticker, []).append(s)
    for s, e in manifest.items():
        if s in info:
            e["groups"], e["etf_kind"] = info[s]["groups"], info[s]["etf_kind"]
    back = list(usage.get("back", []))  # 뒤로 보낸 차례 그대로(먼저 보낸 것이 앞)
    todo = [s for s in order if s not in manifest]
    todo = [s for s in todo if s not in back] + [s for s in back if s in todo]
    free = _free()
    code, dirty, asked = 0, new_list, 0

    def save():
        r2.put_json("us/manifest.json", manifest)
        r2.put_json("us/usage.json", usage)

    def count_req():
        usage["requests"].append(_iso(datetime.now(timezone.utc) if now is None else t))
        r2.put_json("us/usage.json", usage)  # 보내기 전에 먼저 적는다

    for sym in todo:
        g = info[sym]["groups"]
        base = {"groups": g, "etf_kind": info[sym]["etf_kind"], "list_rows": listed.get(_lk(sym), []), "list_date": usage["list_date"],
                "identity": "unchecked"}
        if g == ["member"]:  # 목록만 보고 묻지 않는 경우
            rows = listed.get(_lk(sym), [])
            st = "목록에 없음" if not rows else None if _overlap(rows, by_tk.get(sym, [])) else "기간 안 맞음"
            if st:
                manifest[sym] = {**base, "status": st, "alt_candidates": _alts(sym, listed, by_tk.get(sym, []))}
                dirty = True
                continue
        # 한도: 요청 두 번 몫이 남아야 한다
        reason = None
        if cap - 2 * asked < 2 or HOUR_REQUESTS - _hour_used(usage, t) < 2:
            reason = "최근 60분 요청 한도"
        elif len(usage["requests"]) + 2 > DAY_REQUESTS:
            reason = "하루 요청 한도"
        elif sym not in free and sym not in usage["symbols"] and len(usage["symbols"]) >= MONTH_SYMBOLS:
            reason = "이번 달 새 기호 한도"
        elif usage["bytes"] >= MONTH_BYTES:
            reason = "이번 달 용량 한도"
        if reason:
            log(f"멈춤: {reason}")
            break
        if sym not in free and sym not in usage["symbols"]:
            usage["symbols"].append(sym)  # 답이 없던 기호도 센다
        got_bytes = 0
        meta, data, kind = None, None, "none"
        try:
            count_req()
            kind, meta, n = _call(fetch, f"{API}/{sym.replace('.', '-').lower()}", None, token, _valid_meta)
            got_bytes += n
            usage["bytes"] += n
            if kind == "ok":
                if usage["bytes"] >= MONTH_BYTES:
                    raise _Stop("stop", "이번 달 용량 한도")
                count_req()
                kind, data, n = _call(fetch, f"{API}/{sym.replace('.', '-').lower()}/prices",
                                      {"startDate": PRICE_FROM, "endDate": asked_to, "format": "json"}, token, _valid_prices)
                got_bytes += n
                usage["bytes"] += n
        except _Stop as e:
            usage["bytes"] += e.n
            if e.kind != "5xx":
                usage["streak"].pop(sym, None)  # 5xx가 '이어' 세 번일 때만 센다
            if e.kind == "5xx":
                s5 = usage["streak"].get(sym, 0) + 1
                usage["streak"][sym] = s5
                if s5 >= STREAK_5XX:
                    usage["streak"].pop(sym)
                    usage["back"] = [b for b in usage.get("back", []) if b != sym] + [sym]
                    code = 1
                    log("서버 오류(5xx)가 같은 기호에서 세 번 이어져 그 기호를 맨 뒤로 보냄")
                else:
                    log("멈춤: 서버 오류(5xx) — 다음 실행에서 이어 받음")
            else:
                log(f"멈춤: {e.reason}")
                code = 1 if e.kind == "unknown" else code
            break
        usage["streak"].pop(sym, None)
        e = {**base, "meta": meta, "asked_from": PRICE_FROM, "asked_to": asked_to, "first": None, "last": None,
             "rows": 0, "fetched_at": _iso(datetime.now(timezone.utc) if now is None else t), "body_bytes": got_bytes, "sha256": None}
        if kind == "none":
            e["status"] = "없음"
        elif not data:
            e["status"] = "0건"
        else:
            df = pd.DataFrame(data)[COLS]
            raw = _frame_bytes(df)
            r2.put(f"us/px/{sym}.parquet", raw)
            days = df["date"].astype(str).str[:10]
            e.update(status="받음", first=days.min(), last=days.max(), rows=len(df), sha256=hashlib.sha256(raw).hexdigest())
        manifest[sym] = e
        asked += 1
        save()
        dirty = False
    if dirty:
        save()
    else:
        r2.put_json("us/usage.json", usage)
    st = status_of(spells, manifest, per, usage["list_date"], usage, listed)
    r2.put_json("us/status.json", st)
    log(f"이번 실행에서 물은 기호 {asked}개")
    _log_status(st, log)
    return code


def main(batch: int = HOUR_REQUESTS) -> int:
    import os
    from quant.ingest.http import requests_fetch
    from .store import R2, configured
    if not configured() or not os.environ.get("TIINGO_TOKEN"):
        print("R2 또는 TIINGO_TOKEN 없음 → 건너뜀")
        return 0
    return run(R2(), requests_fetch(), os.environ["TIINGO_TOKEN"], batch, repo=os.environ.get("GITHUB_REPOSITORY"))
