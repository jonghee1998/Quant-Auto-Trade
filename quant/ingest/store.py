"""수집 행 → Postgres upsert. 연결은 주입받는다(psycopg 3 호환 연결)."""
from __future__ import annotations

import math
from datetime import date, datetime, timedelta, timezone
from typing import Iterable

from quant.kr_calendar import kr_sessions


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
    """한국 포털(data.go.kr) 줄은 저장돼 있던 수정계수를 지킨다: 최근 며칠을 매일 다시 받는데 받은 줄의 계수는 늘 1.0이라,
    덮으면 refresh_kr_adj가 채운 값이 되돌아간다. 기준가(base_price)는 새 값이 있을 때만 바꾼다."""
    ids = upsert_instruments(conn, rows)
    with conn.cursor() as cur:
        cur.executemany(
            """insert into prices_daily (instrument_id, date, open, high, low, close, adj_factor, base_price, volume, source)
               values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
               on conflict (instrument_id, date) do update set open = excluded.open, high = excluded.high,
                 low = excluded.low, close = excluded.close,
                 adj_factor = case when excluded.source = 'data.go.kr' then prices_daily.adj_factor else excluded.adj_factor end,
                 base_price = coalesce(excluded.base_price, prices_daily.base_price),
                 volume = excluded.volume, source = excluded.source""",
            [(ids[(r["market"], r["code"])], r["date"], r.get("open"), r.get("high"), r.get("low"), r["close"],
              r.get("adj_factor", 1.0), r.get("base_price"), r.get("volume"), r["source"]) for r in rows])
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


KR_ADJ_MIN = 0.0005                      # 기준가와 앞 종가의 차이가 이보다 커야 사건(분할·증자·감자·분배락)으로 본다
KR_ADJ_LOW, KR_ADJ_HIGH = 0.01, 100.0    # 사건 비율이 이 밖이면 잘못된 값으로 보고 쓰지 않는다

# 짝마다 '뒤 날 기준가 ÷ 앞 날 종가(수정 전)'가 1에서 벗어난 줄(step)과, 그 가운데 사건으로 쓰는 줄(ev).
# 앞 날 종가가 0 이하이면 비율을 0으로 두어 '범위 밖'으로 센다.
_KR_EVENTS = """
    with pairs as (
      select * from unnest(%(kinds)s::text[], %(prevs)s::date[], %(days)s::date[]) as t(kind, prev_day, this_day)
    ), step as (
      select c.instrument_id, i.kind, c.date, case when b.close > 0 then c.base_price / b.close else 0 end as ratio
      from pairs t
      join instruments i on i.market = 'KR' and i.kind = t.kind
      join prices_daily c on c.instrument_id = i.id and c.date = t.this_day and c.source = 'data.go.kr' and c.base_price is not null
      join prices_daily b on b.instrument_id = i.id and b.date = t.prev_day and b.source = 'data.go.kr'
      where abs(c.base_price - b.close) > %(min)s * b.close
    ), ev as (
      select * from step where ratio >= %(low)s and ratio <= %(high)s
    )"""


def kr_day_pairs(days: Iterable[date]) -> list[tuple[date, date]]:
    """바로 이웃한 (앞 날, 뒤 날) 가운데 사이에 빠진 거래일이 없는 짝만. 달력 밖 연도가 끼면 모르므로 뺀다."""
    ordered = sorted(set(days))
    pairs = []
    for a, b in zip(ordered, ordered[1:]):
        try:
            between = [d for d in kr_sessions(a, b) if a < d < b]
        except ValueError:
            continue
        if not between:
            pairs.append((a, b))
    return pairs


def refresh_kr_adj(conn, min_rows: int = 100) -> dict[str, int]:
    """한국 주식·ETF의 adj_factor를 저장된 기준가·종가에서 통째로 다시 계산한다. commit은 부르는 쪽이 한다(예외면 rollback).

    사건 비율 = 그날 기준가 ÷ 앞 거래일 종가, 계수 = 그 줄보다 뒤에 있는 사건 비율의 곱(없으면 1).
    늘 절대값을 새로 쓰므로 여러 번 돌려도, 날짜를 어떤 순서로 저장해도 결과가 같다.
    모르는 것은 사건으로 만들지 않고 건수로 돌려준다(저장된 날 = 그 종류의 줄이 min_rows개 이상인 날):
    unlinked 가장 늦은 날에 바로 앞 저장 날 줄만 없는 종목, no_base 가장 늦은 날 기준가가 없는 종목, odd 비율이 범위 밖인 줄,
    broken 기준가가 있는 날인데 앞 저장 날과의 사이에 거래일이 빠졌거나 달력 밖이라 잇지 못한 짝.
    화면 표시용이다: 뒤에 일어난 사건이 앞 날의 값을 바꾸므로 백테스트·신호 입력으로 쓰지 않는다."""
    with conn.cursor() as cur:
        cur.execute("set local statement_timeout = '60s'")
        cur.execute("""select i.kind, p.date, count(*), count(p.base_price)
                       from prices_daily p join instruments i on i.id = p.instrument_id
                       where i.market = 'KR' and i.kind in ('stock', 'etf') and p.source = 'data.go.kr'
                       group by i.kind, p.date having count(*) >= %s order by i.kind, p.date""", (min_rows,))
        with_base: dict[str, dict[date, int]] = {}
        no_base: dict[str, int] = {}             # 종류마다 가장 늦은 날의 값이 남는다(날짜 순)
        for kind, day, n, n_base in cur.fetchall():
            with_base.setdefault(kind, {})[day] = n_base
            no_base[kind] = n - n_base

        linked, broken, last = [], 0, []
        for kind, days in with_base.items():
            ordered = list(days)
            pairs = kr_day_pairs(ordered)
            linked += [(kind, a, b) for a, b in pairs]
            broken += sum(days[b] > 0 for a, b in set(zip(ordered, ordered[1:])) - set(pairs))
            last += [(kind, a, b) for a, b in zip(ordered[-2:], ordered[-1:])]
        params = {**_pair_params(linked), "min": KR_ADJ_MIN, "low": KR_ADJ_LOW, "high": KR_ADJ_HIGH}

        cur.execute(_KR_EVENTS + """
            select (select count(*) from ev where kind = 'stock'), (select count(*) from ev where kind = 'etf'),
                   (select count(*) from step) - (select count(*) from ev)""", params)
        n_stock, n_etf, odd = cur.fetchone()

        # seg: 사건과 사건 사이 구간 [from_day, to_day)의 계수 = to_day부터 뒤쪽 사건 비율을 모두 곱한 값
        cur.execute(_KR_EVENTS + """, seg as (
              select instrument_id, date as to_day, lag(date) over (partition by instrument_id order by date) as from_day,
                     exp(sum(ln(ratio)) over (partition by instrument_id order by date desc)) as factor
              from ev
            ), target as (
              select instrument_id from ev
              union
              select p.instrument_id from prices_daily p join instruments i on i.id = p.instrument_id
              where i.market = 'KR' and i.kind in ('stock', 'etf') and p.source = 'data.go.kr' and p.adj_factor <> 1
            ), want as (
              select p.instrument_id, p.date, coalesce(s.factor, 1) as factor
              from target t
              join prices_daily p on p.instrument_id = t.instrument_id and p.source = 'data.go.kr'
              left join seg s on s.instrument_id = p.instrument_id and p.date < s.to_day
                              and (s.from_day is null or p.date >= s.from_day)
            )
            update prices_daily p set adj_factor = w.factor from want w
            where p.instrument_id = w.instrument_id and p.date = w.date and abs(p.adj_factor - w.factor) > 1e-9 * w.factor""", params)
        fixed = cur.rowcount

        cur.execute("""select count(*) from unnest(%(kinds)s::text[], %(prevs)s::date[], %(days)s::date[]) as t(kind, prev_day, this_day)
                       join instruments i on i.market = 'KR' and i.kind = t.kind
                       join prices_daily p on p.instrument_id = i.id and p.date = t.this_day and p.source = 'data.go.kr'
                       where p.base_price is not null
                         and not exists (select 1 from prices_daily b where b.instrument_id = i.id and b.date = t.prev_day
                                         and b.source = 'data.go.kr')
                         and exists (select 1 from prices_daily e where e.instrument_id = i.id and e.date < t.prev_day
                                     and e.source = 'data.go.kr')""", _pair_params(last))
        unlinked = cur.fetchone()[0]
        cur.execute("set local statement_timeout to default")
    return {"events": n_stock + n_etf, "events_stock": n_stock, "events_etf": n_etf, "rows": fixed, "unlinked": unlinked,
            "odd": odd, "broken": broken, "no_base": sum(no_base.values())}


KR_SUSPECT_JUMP = 0.31      # 하루 가격제한폭 30%를 넘는 종가 변화 = 분할·감자 등으로 보이는 급변
_KR_LONGEST_BREAK = 30      # since의 앞 거래일을 찾으려고 더 읽는 날 수(가장 긴 연휴보다 넉넉히)


def kr_suspect_days(conn, since: date, before: date, limit: int, min_rows: int = 100) -> list[tuple[str, date]]:
    """기준가가 생기기 전에 쌓인 날(그 종류의 모든 줄이 기준가 없음) 가운데 종가가 앞 거래일보다 31% 넘게 바뀐 종목이 있는
    (kind, 날짜). since 이상 before 미만, 최근 날짜부터 limit개, 같은 날은 stock 다음 etf. 읽기만 한다(예외면 부르는 쪽이 rollback).

    최근 7일 안에 받아 본 기록(성공이든 실패든)이 있는 날은 뺀다 — 계속 실패하는 날이 다른 날을 막지 않게.
    범위 밖: 31% 이하로 바뀐 옛 증자는 이 방법으로 못 찾는다. 새로 받는 날은 기준가가 있어 refresh_kr_adj가
    0.05%를 넘는 사건을 모두 잡는다."""
    with conn.cursor() as cur:
        cur.execute("set local statement_timeout = '60s'")
        cur.execute("""select i.kind, p.date, count(p.base_price)
                       from prices_daily p join instruments i on i.id = p.instrument_id
                       where i.market = 'KR' and i.kind in ('stock', 'etf') and p.source = 'data.go.kr'
                         and p.date >= %s and p.date < %s
                       group by i.kind, p.date having count(*) >= %s order by i.kind, p.date""",
                    (since - timedelta(days=_KR_LONGEST_BREAK), before, min_rows))
        with_base: dict[str, dict[date, int]] = {}
        for kind, day, n_base in cur.fetchall():
            with_base.setdefault(kind, {})[day] = n_base
        pairs = [(kind, a, b) for kind, days in with_base.items() for a, b in kr_day_pairs(days)
                 if b >= since and days[b] == 0]
        cur.execute("""select t.kind, t.this_day
                       from unnest(%(kinds)s::text[], %(prevs)s::date[], %(days)s::date[]) as t(kind, prev_day, this_day)
                       where not exists (select 1 from ingest_runs r where r.source = 'data.go.kr'
                                           and r.dataset = t.kind || ':' || to_char(t.this_day, 'YYYY-MM-DD')
                                           and r.status in ('success', 'partial', 'failed')
                                           and r.started_at >= now() - interval '7 days')
                         and exists (select 1 from instruments i
                                     join prices_daily c on c.instrument_id = i.id and c.date = t.this_day and c.source = 'data.go.kr'
                                     join prices_daily b on b.instrument_id = i.id and b.date = t.prev_day and b.source = 'data.go.kr'
                                     where i.market = 'KR' and i.kind = t.kind
                                       and b.close > 0 and abs(c.close - b.close) > %(jump)s * b.close)
                       order by t.this_day desc, t.kind desc limit %(limit)s""",
                    {**_pair_params(pairs), "jump": KR_SUSPECT_JUMP, "limit": limit})
        found = [(kind, day) for kind, day in cur.fetchall()]
        cur.execute("set local statement_timeout to default")
    return found


def _pair_params(pairs: list[tuple[str, date, date]]) -> dict[str, list]:
    return {"kinds": [k for k, _, _ in pairs], "prevs": [a for _, a, _ in pairs], "days": [b for _, _, b in pairs]}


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
