"""수집 행 → Postgres upsert. 연결은 주입받는다(psycopg 3 호환 연결)."""
from __future__ import annotations

import math
from datetime import date, datetime, timezone
from typing import Iterable


def _now() -> datetime:
    return datetime.now(timezone.utc)


def upsert_instruments(conn, rows: Iterable[dict]) -> dict[tuple[str, str], int]:
    """(market, code) → id. 이름·종류는 새 값이 있을 때만 갱신.
    종목마다 한 번씩 왕복하면 한국 전 종목(약 4천)에 2분 넘게 걸려서, 넣기 1번·읽기 1번으로 끝낸다."""
    uniq: dict[tuple[str, str], dict] = {}
    for r in rows:
        uniq.setdefault((r["market"], r["code"]), r)
    if not uniq:
        return {}
    with conn.cursor() as cur:
        cur.executemany(
            """insert into instruments (market, code, name, kind) values (%s, %s, %s, %s)
               on conflict (market, code) do update set name = coalesce(excluded.name, instruments.name)""",
            [(m, c, r.get("name"), r.get("kind") or "etf") for (m, c), r in uniq.items()])
        cur.execute(
            """select i.market, i.code, i.id from instruments i
               join unnest(%s::text[], %s::text[]) as k(market, code) on i.market = k.market and i.code = k.code""",
            ([m for m, _ in uniq], [c for _, c in uniq]))
        return {(m, c): i for m, c, i in cur.fetchall()}


def upsert_prices(conn, rows: list[dict]) -> int:
    ids = upsert_instruments(conn, rows)
    with conn.cursor() as cur:
        cur.executemany(
            """insert into prices_daily (instrument_id, date, open, high, low, close, adj_factor, volume, source)
               values (%s, %s, %s, %s, %s, %s, %s, %s, %s)
               on conflict (instrument_id, date) do update set open = excluded.open, high = excluded.high,
                 low = excluded.low, close = excluded.close, adj_factor = excluded.adj_factor,
                 volume = excluded.volume, source = excluded.source""",
            [(ids[(r["market"], r["code"])], r["date"], r.get("open"), r.get("high"), r.get("low"), r["close"],
              r.get("adj_factor", 1.0), r.get("volume"), r["source"]) for r in rows])
    if any(r.get("shares") for r in rows):
        upsert_kr_shares(conn, rows)
    return len(rows)


def us_last_dates(conn) -> dict[str, date]:
    """미국 종목 코드 → DB에 저장된 마지막 날."""
    with conn.cursor() as cur:
        cur.execute("""select i.code, max(p.date) from prices_daily p join instruments i on i.id = p.instrument_id
                       where i.market = 'US' group by i.code""")
        return dict(cur.fetchall())


ADJ_SAME = 1e-6  # 새·옛 계수의 비율이 1에서 이만큼 안이면 배당·분할이 없었던 것으로 본다(소수 계산 오차)
_NO_OVERLAP = "수정계수를 이어 붙일 겹치는 날이 없음"


def _positive(v) -> bool:
    return isinstance(v, (int, float)) and math.isfinite(v) and v > 0


def adj_ratio(stored: dict[str, float], fetched: dict[str, float]) -> tuple[str, float] | None:
    """{날짜: adj_factor} 둘에서 (겹치는 가장 이른 날 b, 새 계수(b) ÷ 옛 계수(b)). 저장된 줄이 없으면(새 종목) None.
    배당·분할은 그 전 날들의 계수를 모두 같은 배수로 바꾸므로, b보다 이른 줄에 이 비율을 곱하면 정확히 이어진다."""
    if not stored:
        return None
    common = stored.keys() & fetched.keys()
    if not common:
        raise ValueError(_NO_OVERLAP)
    b = min(common)
    old, new = stored[b], fetched[b]
    if not _positive(old) or not _positive(new) or not _positive(new / old):  # 몫이 넘치거나 0으로 꺼져도 실패
        raise ValueError("겹치는 날의 수정계수가 유한한 양수가 아님")
    return b, new / old


def rescale_us_adj(conn, rows: list[dict]) -> int:
    """새로 받은 줄(한 종목)보다 이른 저장 줄의 adj_factor를 새 기준으로 고치고, 고친 줄 수를 돌려준다. commit은 부르는 쪽이 한다.
    새 줄을 저장(upsert_prices)하기 전에 불러야 한다 — 먼저 저장하면 겹치는 날의 옛 계수를 잃는다."""
    if not rows:
        return 0
    keys = {(r["market"], r["code"]) for r in rows}
    if len(keys) != 1 or next(iter(keys))[0] != "US":
        raise ValueError("수정계수 이어 고치기는 미국 종목 하나씩만")
    [(_, code)] = keys
    fetched = {str(r["date"]): r.get("adj_factor") for r in rows}
    with conn.cursor() as cur:
        # for update: 다른 실행이 같은 종목을 고치는 중이면 끝날 때까지 기다렸다가 고쳐진 계수를 읽는다(두 번 곱하지 않음)
        cur.execute("""select p.date, p.adj_factor from prices_daily p join instruments i on i.id = p.instrument_id
                       where i.market = 'US' and i.code = %s and p.date >= %s::date order by p.date for update of p""",
                    (code, min(fetched)))
        stored = {str(d): f for d, f in cur.fetchall()}
        if not stored:
            cur.execute("""select 1 from prices_daily p join instruments i on i.id = p.instrument_id
                           where i.market = 'US' and i.code = %s limit 1""", (code,))
            if cur.fetchone():
                raise ValueError(_NO_OVERLAP)
            return 0
        b, ratio = adj_ratio(stored, fetched)
        if abs(ratio - 1) <= ADJ_SAME:
            return 0
        missing = sum(d >= b and d not in fetched for d in stored)
        if missing:  # 빠진 줄만 옛 계수로 남아 구간 안에 가짜 등락이 다시 생긴다
            raise ValueError(f"수정계수를 이어 붙일 응답이 잘렸거나 날이 빠짐: {missing}일")
        cur.execute("""update prices_daily set adj_factor = adj_factor * %s
                       where instrument_id = (select id from instruments where market = 'US' and code = %s) and date < %s::date""",
                    (ratio, code, b))
        return cur.rowcount


def upsert_kr_shares(conn, rows: list[dict]) -> int:
    """한국 상장주식수: 바뀐 날만 한 줄(매일 4천 행이 쌓이지 않게). 그날 시세 발표로 알 수 있었던 값이라 접수일 = 그날."""
    new = {r["code"]: (r["date"], r["shares"]) for r in rows if r.get("shares")}
    with conn.cursor() as cur:
        cur.execute("""select distinct on (code) code, value from fundamentals where market = 'KR' and concept = 'shares'
                       and code = any(%s) order by code, period_end desc""", (list(new),))
        have = dict(cur.fetchall())
        todo = [(c, d, v) for c, (d, v) in new.items() if have.get(c) != v]
        cur.executemany(
            """insert into fundamentals (market, code, concept, unit, period_start, period_end, period_days, fiscal_period, value,
                 filed_date, form, source) values ('KR', %s, 'shares', 'shares', null, %s, 0, null, %s, %s, 'data.go.kr', 'data.go.kr')
               on conflict (market, code, concept, unit, period_end, period_days, filed_date) do update set value = excluded.value""",
            [(c, d, v, d) for c, d, v in todo])
    return len(todo)


def upsert_macro(conn, rows: list[dict]) -> int:
    with conn.cursor() as cur:
        cur.executemany(
            """insert into macro_series (series, ref_date, release_date, value, source) values (%s, %s, %s, %s, %s)
               on conflict (series, ref_date, release_date) do update set value = excluded.value""",
            [(r["series"], r["ref_date"], r["release_date"], r["value"], r["source"]) for r in rows])
    return len(rows)


def upsert_news(conn, rows: list[dict]) -> int:
    """같은 URL이 여러 종목에 걸리면 tickers를 합친다."""
    with conn.cursor() as cur:
        cur.executemany(
            """insert into news (url_hash, url, title, publisher, published_at, tickers, source)
               values (%s, %s, %s, %s, %s, %s, %s)
               on conflict (url_hash) do update set tickers =
                 (select array(select distinct unnest(news.tickers || excluded.tickers)))""",
            [(r["url_hash"], r["url"], r["title"], r.get("publisher"), r["published_at"], r.get("tickers", []),
              r["source"]) for r in rows])
    return len(rows)


def _days(r: dict) -> int:
    """기간 길이(일). 분기(약 90일)와 누적(180·270일), 시점 값(0)을 구분하는 키."""
    if not r.get("period_start"):
        return 0
    return (date.fromisoformat(str(r["period_end"])[:10]) - date.fromisoformat(str(r["period_start"])[:10])).days


def upsert_fundamentals(conn, rows: list[dict]) -> int:
    with conn.cursor() as cur:
        cur.executemany(
            """insert into fundamentals (market, code, concept, unit, period_start, period_end, period_days, fiscal_period, value,
                 filed_date, form, source) values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
               on conflict (market, code, concept, unit, period_end, period_days, filed_date) do update set value = excluded.value""",
            [(r["market"], r["code"], r["concept"], r["unit"], r.get("period_start"), r["period_end"], _days(r),
              r.get("fiscal_period"), r["value"], r["filed_date"], r.get("form"), r["source"]) for r in rows])
    return len(rows)


def start_run(conn, source: str, dataset: str) -> int:
    with conn.cursor() as cur:
        cur.execute("insert into ingest_runs (source, dataset, started_at, status) values (%s, %s, %s, 'running') returning id",
                    (source, dataset, _now()))
        return cur.fetchone()[0]


def finish_run(conn, run_id: int, status: str, rows: int, error: str | None = None) -> None:
    with conn.cursor() as cur:
        cur.execute("update ingest_runs set finished_at = %s, status = %s, rows = %s, error = %s where id = %s",
                    (_now(), status, rows, (error or None) and error[:500], run_id))


SKIP_DATASET = "시작 못 한 작업"  # 시간 부족 표시 줄의 dataset(소스마다 한 줄, 실제 작업 이름이 아님)


def runs_today(conn, at: datetime) -> dict[tuple[str, str], str]:
    """at이 속한 KST 날짜에 시작한 완료 기록에서 (source, dataset)마다 가장 늦게 시작한 것의 status.
    날짜 계산은 lib/streak.ts와 같은 식이라 데이터 상태 화면의 '그날'과 어긋나지 않는다."""
    with conn.cursor() as cur:
        cur.execute("""select distinct on (source, dataset) source, dataset, status from ingest_runs
                       where status <> 'running'
                         and (started_at at time zone 'Asia/Seoul')::date = (%s::timestamptz at time zone 'Asia/Seoul')::date
                       order by source, dataset, started_at desc, id desc""", (at,))
        return {(source, dataset): status for source, dataset, status in cur.fetchall()}


def note_skipped(conn, source: str, at: datetime, left: int) -> None:
    """시간 부족으로 시작하지 못한 매일 몫의 개수를 한 줄로 남긴다. left가 0이면 앞 실행의 실패 표시를 덮는 성공 줄.
    commit은 부르는 쪽이 한다. at은 실행 시작 시각 — KST 자정을 넘겨 끝나도 시작한 날에 기록한다."""
    status, error = ("failed", f"시간 부족으로 {left}개 작업을 시작하지 못함") if left else ("success", None)
    with conn.cursor() as cur:
        cur.execute("""insert into ingest_runs (source, dataset, started_at, finished_at, rows, status, error)
                       values (%s, %s, %s, %s, %s, %s, %s)""", (source, SKIP_DATASET, at, _now(), 0, status, error))


def kr_done(conn, since) -> set[tuple[str, str]]:
    """data.go.kr에서 이미 받은 (kind, 날짜). 하루치가 충분히(100종목 이상) 들어온 날만 완료로 본다."""
    with conn.cursor() as cur:
        cur.execute("""select i.kind, p.date from prices_daily p join instruments i on i.id = p.instrument_id
                       where i.market = 'KR' and p.source = 'data.go.kr' and p.date >= %s
                       group by i.kind, p.date having count(*) >= 100""", (since,))
        return {(k, str(d)) for k, d in cur.fetchall()}


def kr_top_stocks(conn, n: int = 300) -> list[str]:
    """최근 20거래일 거래대금 상위 한국 주식 코드(화면 목록과 같은 기준)."""
    with conn.cursor() as cur:
        cur.execute("""with d as (select distinct p.date from prices_daily p join instruments i on i.id = p.instrument_id
                                  where i.market = 'KR' and p.date >= current_date - 45 order by p.date desc limit 20)
                       select i.code from prices_daily p join instruments i on i.id = p.instrument_id
                       where i.market = 'KR' and i.kind = 'stock' and p.date in (select date from d)
                       group by i.code order by avg(p.close * coalesce(p.volume, 0)) desc limit %s""", (n,))
        return [c for (c,) in cur.fetchall()]
