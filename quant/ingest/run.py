"""매일 수집: python -m quant.ingest.run [--days N]

키(환경변수)가 없는 소스는 건너뛰고, DATABASE_URL이 없으면 저장 없이 건수만 출력한다.
키 값은 출력하지 않는다.
"""
from __future__ import annotations

import argparse
import functools
import time
from concurrent.futures import ThreadPoolExecutor
import os
from datetime import date, datetime, timedelta, timezone
from typing import Callable

from quant import dbconn
from . import dart, sec, sources as S, store, universe as U
from .http import Fetch, HttpError, redact, requests_fetch
from quant.kr_calendar import is_kr_session, is_kr_weekend, kr_sessions

from .quality import check_prices, split_us_holiday_rows

ENV = {"tiingo": ["TIINGO_TOKEN"], "fred": ["FRED_API_KEY"], "kr": ["DATA_GO_KR_KEY"],
       "naver": ["NAVER_CLIENT_ID", "NAVER_CLIENT_SECRET"], "finnhub": ["FINNHUB_TOKEN"], "sec": ["SEC_USER_AGENT"], "opendart": ["OPENDART_KEY"]}


# Tiingo는 마지막 저장일보다 이만큼 앞부터 받는다. 매일 5일 창만 돌아 이미 어긋난 최근 구간의 앞쪽까지 겹치게 해,
# 머지 뒤 첫 실행이 이미 생긴 어긋남도 고치게 하려는 것(수집이 멈춘 동안 빈 줄도 채운다). 요청 수는 그대로 종목당 1회.
ADJ_OVERLAP_DAYS = 60
DAILY_DAYS = 5  # 매일 수집이 받는 날 수(--days 기본값). 시간 부족을 실패로 적는 '매일 몫'의 기준이기도 하다


KR_GAP_DAYS = 30  # 한국 시세가 비어 있으면 매일 수집이 스스로 채우는 최근 일수(그보다 오래된 빈 날은 수동 백필)


def kr_gaps(today: date, days: int, have: set[tuple[str, str]]) -> list[tuple[str, date]]:
    """today-KR_GAP_DAYS ~ today-(days+1)일(양 끝 포함)의 토·일 아닌 날 중 have에 없는 (kind, 날짜).
    오래된 날부터, 같은 날은 stock 다음 etf. 휴장일 표로 빼지 않는다(표가 틀릴 수 있음 — kr_calendar 머리말)."""
    out: list[tuple[str, date]] = []
    for k in range(KR_GAP_DAYS, days, -1):  # k = today로부터 며칠 전, 오래된 날부터
        d = today - timedelta(days=k)
        if is_kr_weekend(d):
            continue
        for kind in ("stock", "etf"):
            if (kind, str(d)) not in have:
                out.append((kind, d))
    return out


def kr_empty_issue(dataset: str, today: date) -> str | None:
    """'stock:날짜'·'etf:날짜' 응답이 0건일 때 점검 문구. 그 날이 거래일이고 그 뒤 today 전날까지 거래일이 1일 이상 있어야 한다
    (자료는 다음 영업일 13시 이후 올라와 가장 최근 거래일의 0건은 정상일 수 있다). 판단 못 하면 None."""
    kind, _, text = dataset.partition(":")
    if kind not in ("stock", "etf") or len(text) != 10:
        return None
    try:
        d = date.fromisoformat(text)
        if not is_kr_session(d):
            return None
        later = kr_sessions(d + timedelta(days=1), today - timedelta(days=1))
    except ValueError:  # 날짜 아님 · 달력 밖 연도
        return None
    return "거래일인데 0건(임시 휴장일이거나 응답이 비었을 수 있음)" if later else None


KR_FIX_PER_RUN = 4  # 기준가 없이 쌓인 급변 날(store.kr_suspect_days)을 한 번 실행에서 다시 받는 최대 개수
KR_ADJ_DATASET = "한국 수정계수"  # 수정계수 다시 계산을 ingest_runs에 남기는 dataset
KR_ADJ_BROKEN = "날짜 이음이 끊긴 날이 있음(달력·수집 확인 필요)"
KR_BASE_MIN_ROWS = 100  # 응답이 이보다 적으면 기준가를 못 읽은 비율로 판단하지 않는다


def is_kr_daily(source: str, dataset: str) -> bool:
    """전 종목 일별 시세 작업('stock:날짜'·'etf:날짜')인지."""
    return source == "data.go.kr" and dataset.startswith(("stock:", "etf:"))


def kr_base_issue(rows: list[dict]) -> str | None:
    """전 종목 일별 응답에서 기준가를 못 읽은 줄이 절반을 넘으면 점검 문구. 수정계수 계산이 조용히 멈추는 일을 막는다."""
    unread = sum(r.get("base_price") is None for r in rows)
    if len(rows) < KR_BASE_MIN_ROWS or unread * 2 <= len(rows):
        return None
    return "기준가를 못 읽은 종목이 절반을 넘음(응답 칸이 바뀌었을 수 있음)"


def plan(env: dict, today: date, days: int, kr_have: set[tuple[str, str]] | None = None,
         kr_top: list[str] | None = None, us_last: dict[str, date] | None = None,
         gaps: list[tuple[str, date]] | tuple = ()) -> list[tuple[str, str, Callable[[Fetch], list[dict]], str]]:
    """(source, dataset, 수집함수, 저장 종류). 키가 없는 소스는 빠진다.
    kr_have: 이미 받은 data.go.kr (kind, 날짜) — 다시 받지 않는다(하루치가 2분쯤 걸려 이어 받기가 필요).
    us_last: 미국 종목마다 DB에 저장된 마지막 날 — 수정계수를 이어 고치려면 저장된 줄과 겹치게 받아야 한다.
    gaps: kr_gaps가 찾은 빈 날 — 매일 몫이 밀리지 않게 목록 맨 끝에 붙는다."""
    kr_have = kr_have or set()
    us_last = us_last or {}
    start = today - timedelta(days=days)
    jobs = []
    if env.get("TIINGO_TOKEN"):
        # Tiingo 무료 한도는 시간당 50건인데 대상이 그보다 많다 → 긴 과거용 펀드(실험실 관문 전용)는 긴 백필(days ≥ 365) 때만, 맨 먼저 받는다
        hist = U.US_HISTORY if days >= 365 else []
        for t in hist + U.US_ETFS + U.US_STOCKS + U.LEDGER_ONLY:  # 주식도 시세가 있어야 트렌드의 '주식'이 채워진다
            begin = min(start, us_last[t] - timedelta(days=ADJ_OVERLAP_DAYS)) if t in us_last else start
            if t in U.LEDGER_ONLY and t not in us_last:  # 장부 전용을 처음 받을 때는 장부 시작 날부터(그 뒤는 다른 종목과 같은 길)
                begin = min(begin, date.fromisoformat(U.LEDGER_FROM))
            jobs.append(("tiingo", t, lambda f, t=t, begin=begin: S.tiingo_daily(
                f, t, begin, today, env["TIINGO_TOKEN"], strict_adj=True), "prices"))
    if env.get("FRED_API_KEY"):
        for s in U.FRED_SERIES:
            jobs.append(("fred", s, lambda f, s=s: S.fred_series(
                f, s, S.fred_start(s, start, today), env["FRED_API_KEY"]), "macro"))
    # 화면용 원/달러(유럽중앙은행 기준환율, 키 없음, 평일마다). 최근 값이 며칠 비어도 메우게 최소 45일
    jobs.append(("ecb", "USDKRW", lambda f, b=min(start, today - timedelta(days=45)): S.ecb_usdkrw(f, b, today), "macro"))
    for y in range(start.year, today.year + 1):  # 구리(LME 현금가): 키 없는 공개 표, 해마다 한 번 요청
        jobs.append(("westmetall", f"LME_CU:{y}", lambda f, y=y: S.westmetall_cu(f, y), "macro"))
    if env.get("DATA_GO_KR_KEY"):
        for code in S.KR_INDEXES:  # 지수는 기간 한 번에(날짜당 호출 아님)
            jobs.append(("data.go.kr", f"index:{code}", lambda f, code=code: S.kr_index(
                f, code, min(start, today - timedelta(days=KR_GAP_DAYS)), today, env["DATA_GO_KR_KEY"]), "prices"))
        # 검산용 국내 S&P500 ETF 과거(실험실 5차): 긴 백필(days ≥ 365)일 때만, 해마다 한 묶음
        if days >= 365:
            for y in range(max(2019, (today - timedelta(days=days)).year), today.year + 1):
                s0, s1 = max(date(y, 1, 1), today - timedelta(days=days)), min(date(y, 12, 31), today)
                jobs.append(("data.go.kr", f"etf_hist:{y}", lambda f, s0=s0, s1=s1: S.kr_etf_history(f, s0, s1, env["DATA_GO_KR_KEY"]), "prices"))
        # 전 종목 일별은 하루 4천 행: days를 크게 줘도(지수·미국 백필용) 최근 KR_DAILY_MAX_DAYS까지만 → DB 용량 보호
        for k in range(1, min(days, KR_DAILY_MAX_DAYS) + 1):  # 토·일은 요청 안 함, 휴장 평일은 응답으로 판단(빈 응답이면 0건; 휴장일 표가 틀려 자료를 잃지 않게)
            d = today - timedelta(days=k)
            if is_kr_weekend(d):
                continue
            for kind in ("stock", "etf"):
                if k > 5 and (kind, str(d)) in kr_have:  # 최근 5일은 늘 다시 받는다(정정 반영, 상장주식수 기록)
                    continue
                jobs.append(("data.go.kr", f"{kind}:{d}", lambda f, kind=kind, d=d, k=k: S.kr_daily(
                    f, kind, d, env["DATA_GO_KR_KEY"], with_shares=k <= 5), "prices"))
    for q in U.KR_NEWS_QUERIES:  # 키 없는 한국 헤드라인(네이버 키가 없을 때의 기본)
        jobs.append(("google_news", q, lambda f, q=q: S.google_news(f, q), "news"))
    for q in U.US_NEWS_QUERIES:
        jobs.append(("google_news", f"en:{q}", lambda f, q=q: S.google_news(f, q, "en"), "news"))
    if env.get("NAVER_CLIENT_ID") and env.get("NAVER_CLIENT_SECRET"):
        for q in U.KR_NEWS_QUERIES:
            jobs.append(("naver", q, lambda f, q=q: S.naver_news(f, q, env["NAVER_CLIENT_ID"], env["NAVER_CLIENT_SECRET"]), "news"))
    if env.get("FINNHUB_TOKEN"):
        jobs.append(("finnhub", "market", lambda f: S.finnhub_market_news(f, env["FINNHUB_TOKEN"]), "news"))
        for t in U.US_NEWS_TICKERS:
            jobs.append(("finnhub", t, lambda f, t=t: S.finnhub_news(f, t, today - timedelta(days=2), today, env["FINNHUB_TOKEN"]), "news"))
    if env.get("OPENDART_KEY") and kr_top:  # 화면에 오르는 한국 주식(거래대금 상위)만, 최근 3년
        for name, fn in dart.jobs(env["OPENDART_KEY"], kr_top, today):
            jobs.append(("opendart", name, fn, "fundamentals"))
    if env.get("SEC_USER_AGENT"):
        ua = env["SEC_USER_AGENT"]
        cache: dict = {}

        def facts(f, t):
            if "map" not in cache:
                cache["map"] = sec.ticker_map(f, ua)
            cik = cache["map"].get(t)
            if not cik:
                raise HttpError("sec: CIK를 못 찾음")
            return sec.company_facts(f, cik, t, ua)
        for t in U.US_STOCKS:
            jobs.append(("sec", t, lambda f, t=t: facts(f, t), "fundamentals"))
    if env.get("DATA_GO_KR_KEY"):
        for kind, d in gaps:
            jobs.append(("data.go.kr", f"{kind}:{d}", lambda f, kind=kind, d=d: S.kr_daily(
                f, kind, d, env["DATA_GO_KR_KEY"], with_shares=False), "prices"))
    return jobs


SLOW_SOURCES = ("opendart", "sec")  # 오늘 받았으면 뒤로 미루는 재무 소스


def order_jobs(jobs: list, done: dict[Key, str], gap_keys: set[Key]) -> list:
    """① 앞 묶음: 시세·지표·뉴스는 오늘 받았어도 매번(1~2분이라 아낄 시간이 없다), 재무는 오늘 못 받은 것
    ② 한국 빈 날 채우기 ③ 오늘 success·partial인 재무(opendart·sec: 하루에 새 값이 거의 없고 오래 걸린다).
    묶음 안은 plan 순서(안정 정렬)."""
    def group(j) -> int:
        key = j[:2]
        if key in gap_keys:
            return 1
        if j[0] in SLOW_SOURCES and done.get(key) in ("success", "partial"):
            return 2
        return 0
    return sorted(jobs, key=group)


KR_DAILY_MAX_DAYS = 400  # 52주 통계(1년)까지. 한국은 현황용(실험 대상 아님) — 하루 약 4천 행, 저장 공간은 데이터 상태 화면에서 확인
PARALLEL = {"data.go.kr": 4}  # 동시에 받을 개수(그 외 소스는 1개씩: 한도·순서가 중요)
MAX_RECONNECTS = 5  # 한 번 실행에서 다시 연결하는 최대 횟수(DB가 정말 죽었으면 계속 붙잡지 않고 실패로 끝낸다)
SAVE = {"fundamentals": store.upsert_fundamentals, "prices": store.upsert_prices, "macro": store.upsert_macro, "news": store.upsert_news}


Key = tuple[str, str]  # (source, dataset)


def skip_notes(daily: set[Key], tried: set[Key], skipped: set[Key], done: dict[Key, str]) -> dict[str, int]:
    """시간 부족 표시를 적을 소스와 남은 수. 0은 앞 실행의 실패 표시를 푸는 줄이다.
    daily: 매일 몫, tried: 이번에 시작한 작업, skipped: 이번에 예산 때문에 시작하지 못한 작업, done: 오늘 완료 기록.
    daily에 작업이 없는 소스(고르지 않음, 키 없음 등)는 적지도 풀지도 않는다."""
    notes: dict[str, int] = {}
    for source in sorted({s for s, _ in daily}):
        left = {k for k in daily if k[0] == source} - tried - done.keys()
        if left & skipped:
            notes[source] = len(left)
        elif not left and done.get((source, store.SKIP_DATASET)) == "failed":
            notes[source] = 0
    return notes


def run(env: dict, fetch: Fetch, conn=None, today: date | None = None, days: int = DAILY_DAYS, out=print,
        sources: set[str] | None = None, budget_s: float | None = None, clock=time.monotonic,
        reconnect: Callable[[], object] | None = None, now: datetime | None = None) -> dict:
    """budget_s: 이 시간을 넘기면 남은 작업은 시작하지 않고 '시간 부족'으로 남긴다.
    (Actions 제한 시간에 걸려 로그·요약 없이 통째로 취소되는 일을 막는다)
    DB가 있으면 시세·지표·뉴스는 매번 먼저, 재무는 오늘 못 받은 것부터 돌고, 매일 몫을 시작하지 못한 소스를 ingest_runs에 실패로 적는다.
    reconnect: 새 DB 연결을 여는 함수. 오래 걸리는 수집 동안 DB(Neon)가 잠들어 연결이 끊기면
    다시 연결해 그 작업의 저장부터 이어 간다(전에는 실행 전체가 실패했다).
    now: 실행 시작 시각(시간대 필수, 기본은 지금). KST 자정을 넘겨 끝나도 시간 부족은 시작한 날에 적는다."""
    if now is not None and now.tzinfo is None:
        raise ValueError("now는 시간대가 있어야 한다")
    at = now or datetime.now(timezone.utc)
    today = today or date.today()
    t0 = clock()
    secrets = [v for k, v in env.items() if any(w in k for w in ("KEY", "TOKEN", "SECRET", "DATABASE_URL", "AGENT")) and v]
    raw_out = out
    out = lambda msg: raw_out(redact(msg, secrets))  # noqa: E731 — 모든 출력에서 비밀값 가림
    missing = [s for s, keys in ENV.items() if not all(env.get(k) for k in keys)]
    if missing:
        out(f"키 없음 → 건너뜀: {', '.join(missing)}")
    summary = {"ok": 0, "failed": 0, "rows": 0, "issues": 0, "skipped": 0}
    state = {"conn": conn, "reconnects": 0}
    dropped_by_day: dict[str, int] = {}  # 버린 미국 휴장일 줄 수(날짜별)

    def relink():
        """끊긴 연결을 버리고 새 연결로 바꾼다. 그 뒤의 DB 작업은 모두 새 연결을 쓴다."""
        state["reconnects"] += 1
        out(f"DB 연결이 끊겨 다시 연결함({state['reconnects']}번째) — 이 작업부터 이어서 저장")
        try:
            state["conn"].close()
        except Exception:  # noqa: BLE001 — 이미 끊긴 연결
            pass
        state["conn"] = reconnect()
        return state["conn"]

    kr_have = set()
    gaps: list[tuple[str, date]] = []
    if conn and env.get("DATA_GO_KR_KEY") and (not sources or "data.go.kr" in sources):
        kr_have = store.kr_done(conn, today - timedelta(days=max(days, KR_GAP_DAYS)))
        if kr_have:
            out(f"data.go.kr: 이미 받은 {len(kr_have)}개(종류·날짜)는 건너뜀")
        gaps = kr_gaps(today, days, kr_have)
        if gaps:
            out(f"data.go.kr: 최근 {KR_GAP_DAYS}일 빈 날 {len(gaps)}개(종류·날짜)를 매일 몫 다음에 채움")
        if days < KR_DAILY_MAX_DAYS:  # 그 이상이면 매일 몫 앞에 남는 날이 없다
            fixes: list[tuple[str, date]] = []
            try:
                fixes = store.kr_suspect_days(conn, today - timedelta(days=KR_DAILY_MAX_DAYS), today - timedelta(days=days), KR_FIX_PER_RUN)
            except Exception as e:  # noqa: BLE001 — 덤으로 하는 조회라 실패해도 매일 몫은 받는다
                try:
                    conn.rollback()  # 실패한 트랜잭션과 조회용 시간 제한을 함께 되돌린다
                except Exception:  # noqa: BLE001 — 끊긴 연결은 아래에서 다시 잇는다
                    pass
                out(f"::warning title=급변 날 조회 실패::{type(e).__name__}")
            if reconnect and dbconn.is_lost(conn):  # except 밖에서 잇는다: 다시 연결도 실패하면 원래 예외 글자가 로그에 딸려 나오지 않게
                conn = relink()  # 바로 뒤의 조회들은 db()를 거치지 않고 conn을 그대로 쓴다
            fixes = [x for x in fixes if x not in gaps]
            if fixes:
                out(f"data.go.kr: 기준가 없이 급변한 날 {len(fixes)}개(종류·날짜)를 다시 받음")
            gaps = gaps + fixes  # 빈 날처럼 매일 몫 다음에 돌고, 잘려도 실패로 적지 않는다
    kr_top: list[str] = []
    if conn and env.get("OPENDART_KEY") and (not sources or "opendart" in sources):
        kr_top = store.kr_top_stocks(conn, 300)
    us_last: dict[str, date] = {}
    if conn and env.get("TIINGO_TOKEN") and (not sources or "tiingo" in sources):
        us_last = store.us_last_dates(conn)
    jobs = plan(env, today, days, kr_have, kr_top, us_last, gaps)
    gap_keys = {("data.go.kr", f"{kind}:{d}") for kind, d in gaps}
    if sources:
        jobs = [j for j in jobs if j[0] in sources]
        out(f"고른 소스만: {', '.join(sorted(sources))}")

    def db(work):
        """DB 작업 하나. 연결이 끊겼으면(DB가 잠듦 등) 다시 연결해 같은 작업을 한 번 더 한다.
        끊긴 연결의 트랜잭션은 통째로 사라졌으므로 처음부터 다시 해도 안전하다(저장은 모두 upsert)."""
        try:
            return work(state["conn"])
        except Exception:
            if reconnect is None or not dbconn.is_lost(state["conn"]) or state["reconnects"] >= MAX_RECONNECTS:
                raise
        return work(relink())

    track = bool(conn) and budget_s is not None  # 시간 부족을 읽고 적는 실행인지
    done: dict[Key, str] = {}
    if track:  # 위 조회들은 db()를 거치지 않고 conn을 그대로 쓰므로, 다시 연결할 수 있는 이 읽기는 반드시 그 뒤에 둔다
        done = db(lambda c: store.runs_today(c, at))
        jobs = order_jobs(jobs, done, gap_keys)  # 안정 정렬: 앞 묶음(시세·지표·뉴스 + 못 받은 재무) → 빈 날 채우기 → 오늘 받은 재무
    tried: set[Key] = set()
    skipped: set[Key] = set()
    kr_saved = False  # 이번 실행에서 한국 전 종목 일별 시세가 1줄 이상 저장됐는지

    # 응답이 느린 소스는 여러 개를 동시에 받는다(받기만 병렬, 저장·로그는 순서대로 하나씩)
    i = 0
    with ThreadPoolExecutor(max_workers=max(PARALLEL.values())) as pool:
        while i < len(jobs):
            if budget_s is not None and clock() - t0 > budget_s:
                summary["skipped"] += len(jobs) - i
                skipped = {j[:2] for j in jobs[i:]}
                break
            src = jobs[i][0]
            size = PARALLEL.get(src, 1)
            batch = [jobs[i]]
            while len(batch) < size and i + len(batch) < len(jobs) and jobs[i + len(batch)][0] == src:
                batch.append(jobs[i + len(batch)])
            i += len(batch)
            tried.update(j[:2] for j in batch)

            def timed(collect):
                t = clock()
                try:
                    return collect(fetch), None, clock() - t
                except Exception as e:  # noqa: BLE001 — 한 작업 실패가 나머지를 막지 않는다
                    return None, e, clock() - t
            results = list(pool.map(lambda j: timed(j[2]), batch)) if len(batch) > 1 else [timed(batch[0][2])]
            for (source, dataset, _, kind), (rows, err, secs) in zip(batch, results):
                issues: list[str] = []
                keep, dropped = rows, []
                n = fixed = 0
                if err is None:
                    try:
                        if source == "tiingo" and not rows:  # 60일(새 종목도 5일) 창을 물었으므로 0건은 정상일 수 없다
                            raise HttpError("tiingo: 0건")
                        if source == "sec" and not rows:  # 대상 10종목은 모두 10-K를 내는 미국 회사라 전체 이력 0건은 정상일 수 없다
                            raise HttpError("sec: 0건")
                        issues = check_prices(rows) if kind == "prices" else []
                        if source == "westmetall" and not rows and dataset == f"LME_CU:{today.year}" and today.timetuple().tm_yday > 10:
                            issues = ["구리 표에서 행을 못 읽음(표 구조가 바뀌었을 수 있음)"]  # 0건이 정상 수집처럼 보이지 않게
                        if source == "ecb":
                            if not rows:
                                issues = ["0건(응답이 바뀌었을 수 있음)"]
                            elif (today - date.fromisoformat(str(rows[-1]["ref_date"]))).days > 7:
                                issues = ["새 값이 7일 넘게 없음"]
                        if source == "fred" and not rows and dataset not in S.FRED_REVISED_DAILY:
                            issues = ["0건(계열이 끊겼거나 응답이 바뀌었을 수 있음)"]
                        if not rows and (source in ("google_news", "naver") or (source == "finnhub" and dataset == "market")):
                            issues = ["0건(질의가 막혔거나 응답이 바뀌었을 수 있음)"]  # 종목 뉴스 빈 목록은 주말·연휴에 정상
                        if source == "data.go.kr" and not rows:
                            if dataset.startswith("index:"):  # kr_index는 totalCount 0·결과 코드 03이면 예외 없이 빈 목록을 돌려준다
                                issues = [*issues, "0건(지수 응답이 비었음 — 조회 창이 30일 이상이라 거래일이 반드시 있음)"]
                            elif (why := kr_empty_issue(dataset, today)):
                                issues = [*issues, why]
                        if is_kr_daily(source, dataset) and (why := kr_base_issue(rows)):
                            issues.insert(0, why)  # 저장은 앞 20개·500자까지라 맨 앞이어야 다른 점검에 밀려 사라지지 않는다
                        keep, dropped = split_us_holiday_rows(rows) if kind == "prices" else (rows, [])
                        if conn:
                            def save(c, source=source, dataset=dataset, kind=kind, rows=keep, issues=issues):
                                run_id = store.start_run(c, source, dataset)
                                # 새 줄을 저장하기 전에(겹치는 날의 옛 계수가 남아 있을 때) 옛 줄의 수정계수를 이어 고친다
                                fx = store.rescale_us_adj(c, rows) if source == "tiingo" and rows else 0
                                k = SAVE[kind](c, rows) if rows else 0
                                store.finish_run(c, run_id, "partial" if issues else "success", k, "; ".join(issues[:20]) or None)
                                c.commit()
                                return k, fx
                            n, fixed = db(save)
                            kr_saved = kr_saved or (n > 0 and is_kr_daily(source, dataset))
                        else:
                            n = len(keep)
                    except Exception as e:  # 한 소스 실패가 나머지를 막지 않는다
                        err = e
                if err is None:
                    summary["ok"] += 1
                    summary["rows"] += n
                    summary["issues"] += len(issues)
                    for r in dropped:
                        dropped_by_day[str(r["date"])] = dropped_by_day.get(str(r["date"]), 0) + 1
                    out(f"{source} {dataset}: {n}건" + (f", 점검 {len(issues)}" if issues else "")
                        + (f", 휴장일 버림 {len(dropped)}줄" if dropped else "") + f" ({secs:.0f}초)"
                        + (f", 수정계수 이어 고침 {fixed}줄" if fixed else ""))
                    continue
                if conn:
                    msg = redact(f"{type(err).__name__}: {err}", secrets)

                    def fail(c, source=source, dataset=dataset, msg=msg):
                        c.rollback()  # 실패한 저장은 되돌리고, 실패 기록만 새로 남긴다
                        store.finish_run(c, store.start_run(c, source, dataset), "failed", 0, msg)
                        c.commit()
                    db(fail)
                summary["failed"] += 1
                out(f"{source} {dataset}: 실패 {type(err).__name__}: {err} ({secs:.0f}초)")
    if kr_saved:  # 시세가 모두 저장된 뒤 한 번. 실패해도 저장된 시세는 그대로 두고 나머지를 이어 간다
        def adjust(c):
            run_id = store.start_run(c, "data.go.kr", KR_ADJ_DATASET)
            got = store.refresh_kr_adj(c)
            status, why = ("partial", KR_ADJ_BROKEN) if got["broken"] else ("success", None)
            store.finish_run(c, run_id, status, got["rows"], why)
            c.commit()
            return got
        failed_as = None
        try:
            adj = db(adjust)
        except Exception as e:  # noqa: BLE001 — 종류 이름만 남긴다
            failed_as = type(e).__name__
        if failed_as:
            def adjust_failed(c):
                c.rollback()
                store.finish_run(c, store.start_run(c, "data.go.kr", KR_ADJ_DATASET), "failed", 0, failed_as)
                c.commit()
            db(adjust_failed)
            summary["failed"] += 1
            out(f"data.go.kr {KR_ADJ_DATASET}: 실패 {failed_as}")
        else:
            out(f"data.go.kr {KR_ADJ_DATASET}: 사건 {adj['events']}건(주식 {adj['events_stock']}·ETF {adj['events_etf']})"
                f" · 고친 줄 {adj['rows']} · 이음 모름 {adj['unlinked']} · 범위 밖 {adj['odd']}"
                f" · 이음 끊김 {adj['broken']} · 기준가 없음 {adj['no_base']}")
    notes: dict[str, int] = {}
    if track and (skipped or any(ds == store.SKIP_DATASET and st == "failed" for (_, ds), st in done.items())):
        # 긴 백필(days=400)에서 잘린 옛 날짜는 매일 몫이 아니므로 days와 상관없이 DAILY_DAYS로 다시 계산한다
        daily = {j[:2] for j in plan(env, today, DAILY_DAYS, kr_have, kr_top, us_last) if not sources or j[0] in sources}
        notes = skip_notes(daily, tried - gap_keys, skipped - gap_keys, done)  # 채우기는 시도한 것도 잘린 것도 매일 몫으로 세지 않는다
    for source, left in notes.items():
        def note(c, source=source, left=left):
            store.note_skipped(c, source, at, left)
            c.commit()
        db(note)
    if state["reconnects"]:
        out(f"DB 다시 연결: {state['reconnects']}번 (오래 걸린 수집 동안 DB가 잠들어 연결이 끊김)")
    if summary["skipped"]:
        out(f"시간 부족({budget_s:.0f}초 초과)으로 {summary['skipped']}개 작업을 건너뜀 — 다음 실행에서 이어서 받는다")
    short = [f"{source} {left}개" for source, left in notes.items() if left]
    if short:  # Actions 화면에 경고로 뜨는 줄 — 소스 이름과 개수만
        out(f"::warning title=수집 시간 부족::{', '.join(short)}")
    drop_note = ""
    if dropped_by_day:
        total = sum(dropped_by_day.values())
        days_txt = (next(iter(dropped_by_day)) if len(dropped_by_day) == 1
                    else ", ".join(f"{d} {c}줄" for d, c in sorted(dropped_by_day.items())))
        drop_note = f", 휴장일 버림 {total}줄({days_txt})"
    out(f"합계: 성공 {summary['ok']}, 실패 {summary['failed']}, {summary['rows']}건, 점검 {summary['issues']}, 건너뜀 {summary['skipped']}{drop_note}")
    return summary


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=DAILY_DAYS)
    ap.add_argument("--budget-min", type=float, default=20, help="수집에 쓸 최대 분(Actions 제한 30분보다 작게)")
    ap.add_argument("--sources", default="", help="쉼표 구분: tiingo,fred,ecb,westmetall,data.go.kr,google_news,naver,finnhub,sec (빈칸=전부)")
    a = ap.parse_args()
    env = dict(os.environ)
    conn = None
    if env.get("DATABASE_URL"):
        conn = dbconn.connect(env["DATABASE_URL"])
    else:
        print("DATABASE_URL 없음 → 저장 없이 건수만 확인")
    sources = {x.strip() for x in a.sources.split(",") if x.strip()} or None
    out = functools.partial(print, flush=True)  # 파이프(tee)여도 줄마다 바로 로그에 남긴다
    reconnect = (lambda: dbconn.connect(env["DATABASE_URL"])) if conn else None
    s = run(env, requests_fetch(), conn, days=a.days, out=out, sources=sources, budget_s=a.budget_min * 60,
            reconnect=reconnect)
    return 1 if s["ok"] == 0 and s["failed"] > 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
