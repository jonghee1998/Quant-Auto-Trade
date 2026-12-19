"""상세 화면 표(item_detail) 점검 규칙 — 읽기 전용.

종목·지표 상세 화면은 lib/detail.ts readDetail로 item_detail에서 키 한 줄을 읽는다(종목 '{market}:{code}',
지표 'Q:{id}'). data가 객체가 아니거나 data.chart가 배열이 아니면 화면은 상세 없이 보인다. 화면이 보여 주는
목록은 daily_brief의 가장 큰 날짜 행(미래 포함, lib/source.ts) payload의 universe(종목)·quotes(지표)다.
이 점검은 키 이름·data 값·payload 값 없이 건수·날짜로만 판정한다.

(1) 기준: today = 미국 시간대(America/New_York) 오늘(quant/snapshot.py가 daily_brief와 item_detail을 마지막 미국
    시세 날짜로 저장하므로). 최근 구간 since = today - (days - 1)일 ~ today(양끝 포함).
(2) 화면 요약 행 = daily_brief에서 date 내림차순 첫 행(미래 포함). 없으면 '화면 요약 없음'(참고). 그 행이
    (a) payload가 객체가 아니거나 quotes가 배열이 아니거나 summary가 문자열이 아니면 '화면 목록 못 읽음',
    (b) (a)가 아니면서 universe 배열 원소에 JSON null이 있으면 '화면 목록 null 원소'(lib/payload.ts가 u.r을 읽다
    예외를 내고 lib/source.ts catch가 샘플 화면으로 대체 — 상세 링크 없음)이고, 두 경우 (5) 목록 비교 전체를
    건너뛴다(참고, daily_brief 점검 몫). (4) 전체 표 집계는 그대로 한다.
(2c) (a)·(b)가 아니면서 quotes 배열 원소에 JSON null이 있으면 '지표 목록 null 원소'(참고): 지표 화면의
    d.quotes.find가 예외를 내 지표 상세가 보이지 않으므로 지표 쪽 비교만 건너뛴다 — 지표 키 집합을 만들지 않고
    (지표 키 수 None) 'Q:'로 시작하는 item_detail 행은 오래됨·앞섬·목록 밖에도 세지 않는다. null 위치는
    구분하지 않는다(보수적). 종목 비교와 전체 집계는 그대로.
(3) 화면 키 집합 = universe 원소 중 객체이면서 market·code가 문자열인 것의 market||':'||code, 그리고 (2c)가
    아닐 때 quotes 원소 중 객체이면서 id가 문자열인 것의 'Q:'||id. 배열이 아닌 universe는 빈 목록
    (jsonb_array_elements 인자를 case 식으로 넘겨 쿼리가 실패하지 않는다).
(4) item_detail 전체: total, recent(최근 구간), bad_key(키가 '^(US|KR|W):[A-Za-z0-9._^-]{1,20}$'도
    '^Q:[A-Za-z0-9_-]{1,30}$'도 아님), unreadable(data가 객체가 아니거나 data.chart가 배열이 아님 —
    lib/detail.ts와 같은 규칙), future(date > today).
(5) 화면 키 기준(목록을 읽었을 때만, 아니면 None): screen_stock·screen_q(화면 키 수), stale(화면 키 행 중
    date < 화면 요약일), ahead(date > 화면 요약일), missing(화면 키 중 상세 행 없음), orphan(상세 키 중 화면
    키 밖).
(6) 판정: 점검 = bad_key·unreadable·future·stale·ahead > 0, 비교한 화면 키가 1개 이상인데 전부 없음('상세 전부
    없음'), total = 0이면서 비교한 화면 키가 1개 이상('행 없음'). 참고(정상) = 일부 없음(시세 없는 종목은
    detail.build가 건너뜀)·목록 밖(예전 목록의 남은 행)·화면 요약 없음·목록 못 읽음·목록 null 원소·지표 목록
    null 원소. 오래됨은 snapshot의 '상세 실패'(종료 코드 0)로 상세가 옛 날짜로 남은 경우다.
(7) 출력 제한: SQL 결과 열은 count·불리언·to_char(date, 'YYYY-MM-DD') 텍스트뿐(key·data·payload·summary를
    고르지 않음). date 형 값을 결과 열로 내보내지 않는다 — psycopg 3 텍스트 date 로더는 세션 DateStyle을 따른다.
    날짜 비교는 SQL 안에서 date 형으로 한다. 한 스냅샷: rollback → SNAPSHOT_SQL('repeatable read, read only')
    → DETAIL_SQL → rollback. 연결은 autocommit이 꺼져 있어야 한다. insert·update·delete·commit·set 없음.
(9) 범위: 화면 목록 규칙은 (2)·(2c)의 세 형식 검사만 따른다. lib/payload.ts의 Number(br.above)·Number(br.total)
    같은 다른 변환 예외나 그리기 단계 예외로 화면이 샘플로 바뀌는 경우는 잡지 못하며, 그때도 목록 비교를
    계속하므로 오래됨·전부 없음 판정이 실제 화면과 다를 수 있다.
"""
from __future__ import annotations

import argparse
import functools
import os
import sys
from datetime import date, datetime, timedelta, timezone

from .filings_check import RULES as _FC_RULES
from .filings_check import local_today

NAME = "detail"
MARKET = "US"  # snapshot이 마지막 미국 시세 날짜로 저장한다
TZ = "America/New_York"
MAX_DAYS = 89

assert _FC_RULES[MARKET]["tz"] == TZ

# 읽기 트랜잭션의 첫 문장(daily_brief_check와 같은 문장). 쓰기는 거부된다.
SNAPSHOT_SQL = "set transaction isolation level repeatable read, read only"

# 파라미터: today, since(date). 결과 열은 count·불리언·to_char 텍스트 날짜뿐.
DETAIL_SQL = """
with b as (
  select date as shown_date,
         payload,
         (jsonb_typeof(payload) <> 'object'
          or jsonb_typeof(payload->'quotes') is distinct from 'array'
          or jsonb_typeof(payload->'summary') is distinct from 'string') as list_unreadable,
         exists (select 1
                   from jsonb_array_elements(case when jsonb_typeof(payload->'universe') = 'array'
                                                  then payload->'universe' else '[]'::jsonb end) as e(v)
                  where jsonb_typeof(e.v) = 'null') as universe_has_null,
         exists (select 1
                   from jsonb_array_elements(case when jsonb_typeof(payload->'quotes') = 'array'
                                                  then payload->'quotes' else '[]'::jsonb end) as e(v)
                  where jsonb_typeof(e.v) = 'null') as quotes_has_null
    from daily_brief
   order by date desc
   limit 1
), m as (
  select b.shown_date,
         b.payload,
         b.list_unreadable,
         (not b.list_unreadable and b.universe_has_null) as list_universe_null,
         (not b.list_unreadable and not b.universe_has_null) as listed,
         (not b.list_unreadable and not b.universe_has_null and b.quotes_has_null) as list_quotes_null
    from b
), k as (
  select (e.v->>'market') || ':' || (e.v->>'code') as key, false as is_q
    from m
   cross join jsonb_array_elements(case when m.listed and jsonb_typeof(m.payload->'universe') = 'array'
                                        then m.payload->'universe' else '[]'::jsonb end) as e(v)
   where jsonb_typeof(e.v) = 'object'
     and jsonb_typeof(e.v->'market') = 'string'
     and jsonb_typeof(e.v->'code') = 'string'
  union
  select 'Q:' || (e.v->>'id') as key, true as is_q
    from m
   cross join jsonb_array_elements(case when m.listed and not m.list_quotes_null
                                             and jsonb_typeof(m.payload->'quotes') = 'array'
                                        then m.payload->'quotes' else '[]'::jsonb end) as e(v)
   where jsonb_typeof(e.v) = 'object'
     and jsonb_typeof(e.v->'id') = 'string'
), d as (
  select key,
         date,
         (key !~ '^(US|KR|W):[A-Za-z0-9._^-]{1,20}$' and key !~ '^Q:[A-Za-z0-9_-]{1,30}$') as bad_key,
         (jsonb_typeof(data) <> 'object' or jsonb_typeof(data->'chart') is distinct from 'array') as unreadable
    from item_detail
), agg as (
  select count(*) as total,
         count(*) filter (where d.date between %(since)s::date and %(today)s::date) as recent,
         count(*) filter (where d.bad_key) as bad_key,
         count(*) filter (where d.unreadable) as unreadable,
         count(*) filter (where d.date > %(today)s::date) as future
    from d
), c as (
  select d.date,
         m.shown_date,
         exists (select 1 from k where k.key = d.key) as on_screen
    from d
   cross join m
   where m.listed
     and not (m.list_quotes_null and left(d.key, 2) = 'Q:')
), cmp as (
  select count(*) filter (where c.on_screen and c.date < c.shown_date) as stale,
         count(*) filter (where c.on_screen and c.date > c.shown_date) as ahead,
         count(*) filter (where not c.on_screen) as orphan
    from c
), kd as (
  select k.key,
         k.is_q,
         exists (select 1 from d where d.key = k.key) as has_detail
    from k
), scr as (
  select count(distinct kd.key) filter (where not kd.is_q) as screen_stock,
         count(distinct kd.key) filter (where kd.is_q) as screen_q,
         count(distinct kd.key) filter (where not kd.has_detail) as missing
    from kd
)
select agg.total as total,
       agg.recent as recent,
       agg.bad_key as bad_key,
       agg.unreadable as unreadable,
       agg.future as future,
       (m.shown_date is not null) as has_brief,
       to_char(m.shown_date, 'YYYY-MM-DD') as shown_date_iso,
       coalesce(m.list_unreadable, false) as list_unreadable,
       coalesce(m.list_universe_null, false) as list_universe_null,
       coalesce(m.list_quotes_null, false) as list_quotes_null,
       scr.screen_stock as screen_stock,
       scr.screen_q as screen_q,
       cmp.stale as stale,
       cmp.ahead as ahead,
       scr.missing as missing,
       cmp.orphan as orphan
  from agg
 cross join cmp
 cross join scr
  left join m on true
"""

DETAIL_COLUMNS = ("total", "recent", "bad_key", "unreadable", "future", "has_brief", "shown_date_iso",
                  "list_unreadable", "list_universe_null", "list_quotes_null", "screen_stock", "screen_q",
                  "stale", "ahead", "missing", "orphan")
_COUNT_ITEMS = ("bad_key", "unreadable", "future")
_SCREEN_ITEMS = ("screen_stock", "screen_q", "stale", "ahead", "missing", "orphan")

# 화면 목록 상태(참고 문구)
LIST_OK = "ok"
LIST_NONE = "none"
LIST_UNREADABLE = "unreadable"
LIST_UNIVERSE_NULL = "universe_null"
LIST_NOTES = {
    LIST_NONE: "화면 요약 없음",
    LIST_UNREADABLE: "화면 목록 못 읽음",
    LIST_UNIVERSE_NULL: "화면 목록 null 원소",
}
QUOTES_NULL_NOTE = "지표 목록 null 원소"


def detail_params(today: date, days: int) -> dict:
    """DETAIL_SQL 파라미터. 최근 구간은 today - (days - 1)부터 today까지."""
    return {"today": today, "since": today - timedelta(days=days - 1)}


def to_stats(row) -> dict:
    """DETAIL_SQL 한 줄을 판정용 사전으로. 목록을 읽지 못했으면 화면 비교 값은 None."""
    raw = dict(zip(DETAIL_COLUMNS, row)) if row is not None else {}
    iso = raw.get("shown_date_iso")
    shown = date.fromisoformat(iso) if iso else None
    if not raw.get("has_brief"):
        status = LIST_NONE
    elif raw.get("list_unreadable"):
        status = LIST_UNREADABLE
    elif raw.get("list_universe_null"):
        status = LIST_UNIVERSE_NULL
    else:
        status = LIST_OK
    quotes_null = status == LIST_OK and bool(raw.get("list_quotes_null"))
    s = {k: int(raw.get(k) or 0) for k in ("total", "recent", *_COUNT_ITEMS)}
    s.update(shown_date=shown, list_status=status, quotes_null=quotes_null)
    for k in _SCREEN_ITEMS:
        s[k] = int(raw.get(k) or 0) if status == LIST_OK else None
    if quotes_null:
        s["screen_q"] = None
    return s


def judge(stats: dict) -> list[str]:
    """to_stats 사전으로 문제 목록(항목 이름·건수만). 참고 항목은 넣지 않는다."""
    problems: list[str] = []
    listed = stats.get("list_status") == LIST_OK
    compared = ((stats.get("screen_stock") or 0) + (stats.get("screen_q") or 0)) if listed else 0
    if not int(stats.get("total") or 0):
        return ["행 없음"] if compared > 0 else []
    for key in _COUNT_ITEMS:
        n = int(stats.get(key) or 0)
        if n > 0:
            problems.append(f"{key} {n}")
    if not listed:
        return problems
    stale = int(stats.get("stale") or 0)
    if stale > 0:
        problems.append(f"상세가 요약보다 오래됨 {stale}개")
    ahead = int(stats.get("ahead") or 0)
    if ahead > 0:
        problems.append(f"상세가 요약보다 앞섬 {ahead}개")
    if compared > 0 and int(stats.get("missing") or 0) >= compared:
        problems.append("상세 전부 없음")
    return problems


# ---- 독립 명령 ------------------------------------------------------------------

ARG_ERROR = f"인자 오류 → --days는 1~{MAX_DAYS} 정수"


def _fmt_line(days: int, stats: dict, problems: list[str]) -> str:
    shown = stats.get("shown_date")
    parts = [f"{NAME}: 전체 {int(stats.get('total') or 0)}건", f"최근 {days}일 {int(stats.get('recent') or 0)}건",
             f"화면 요약일 {'없음' if shown is None else shown.isoformat()}"]
    status = stats.get("list_status", LIST_NONE)
    if status != LIST_OK:
        parts.append(f"{LIST_NOTES[status]}(참고)")
    else:
        q_txt = f"{QUOTES_NULL_NOTE}(참고)" if stats.get("quotes_null") else f"지표 {stats.get('screen_q')}"
        parts += [f"화면 키 종목 {stats.get('screen_stock')}·{q_txt}", f"오래됨 {stats.get('stale')}",
                  f"앞섬 {stats.get('ahead')}", f"없음 {stats.get('missing')}(참고)",
                  f"목록 밖 {stats.get('orphan')}(참고)"]
    head = ", ".join(parts)
    return f"{head} → 정상" if not problems else f"{head} → 점검: {' · '.join(problems)}"


def _check(conn, days: int, now: datetime):
    today = local_today(MARKET, now)
    params = detail_params(today, days)
    conn.rollback()  # 앞 트랜잭션을 닫는다(쓰기 없음)
    with conn.cursor() as cur:
        cur.execute(SNAPSHOT_SQL)
        cur.execute(DETAIL_SQL, params)
        row = cur.fetchone()
    conn.rollback()  # 스냅샷을 닫는다
    stats = to_stats(row)
    problems = judge(stats)
    return _fmt_line(days, stats, problems), problems


def run(conn, days: int = 7, now: datetime | None = None, out=print) -> dict:
    """한 읽기 전용 스냅샷에서 item_detail을 집계하고 한 줄과 합계를 쓴다.

    DB 예외는 밖으로 내보내지 않는다(종류 이름만). 연결은 autocommit이 꺼져 있어야 한다(psycopg.connect 기본).
    now가 naive면 SQL 실행 전에 ValueError를 그대로 던진다. commit은 부르지 않는다.
    """
    if now is not None and now.tzinfo is None:
        raise ValueError("now는 시간대가 있어야 한다")
    now = now or datetime.now(timezone.utc)
    ok, bad = 0, 0
    try:
        line, problems = _check(conn, days, now)
    except Exception as e:  # noqa: BLE001 — 메시지에 접속 문자열·값이 들 수 있어 종류만
        msg = f"점검 실패({type(e).__name__})"
        out(f"{NAME}: {msg}")
        problems = [msg]
        try:
            conn.rollback()
        except Exception as e2:  # noqa: BLE001
            out(f"연결 복구 실패({type(e2).__name__})")
    else:
        out(line)
    if problems:
        bad += 1
    else:
        ok += 1
    out(f"합계: 정상 {ok}, 점검 {bad}")
    return {"ok": ok, "problem": bad, "problems": {NAME: problems}}


class _Parser(argparse.ArgumentParser):
    """오류 메시지(사용자가 넘긴 값이 들 수 있음)를 쓰지 않고 고정 문구만 쓴다."""

    def error(self, message):  # noqa: ARG002
        sys.stderr.write(ARG_ERROR + "\n")
        raise SystemExit(2)


def _days_arg(s: str) -> int:
    try:
        n = int(s)
    except (TypeError, ValueError):
        raise argparse.ArgumentTypeError("정수가 아님") from None
    if not 1 <= n <= MAX_DAYS:
        raise argparse.ArgumentTypeError("범위 밖")
    return n


def main(argv: list[str] | None = None) -> int:
    ap = _Parser(prog="python -m quant.ingest.detail_check",
                 description="item_detail 표가 화면이 읽을 수 있는 모양인지와 화면 요약보다 오래됐는지를 읽기만 해서 "
                             "점검한다(건수·날짜만 출력).")
    ap.add_argument("--days", type=_days_arg, default=7, help=f"최근 상세 행 수 구간(일, 1~{MAX_DAYS}). 기본 7")
    a = ap.parse_args(argv)
    out = functools.partial(print, flush=True)
    url = os.environ.get("DATABASE_URL")
    if not url:
        out("DATABASE_URL 없음 → 점검 건너뜀")
        return 0
    try:
        import psycopg
        conn = psycopg.connect(url)  # 기본 autocommit 꺼짐 — run의 스냅샷에 필요
    except Exception as e:  # noqa: BLE001 — 메시지에 접속 문자열이 들 수 있어 종류만
        out(f"DB 연결 실패({type(e).__name__})")
        return 1
    s = None
    try:
        s = run(conn, days=a.days, out=out)
    except Exception as e:  # noqa: BLE001 — run은 DB 예외를 잡지만, 남은 예외도 종류만
        out(f"점검 실패({type(e).__name__})")
    finally:
        try:
            conn.close()
        except Exception as e:  # noqa: BLE001
            out(f"연결 닫기 실패({type(e).__name__})")
    return 1 if s is None or s["problem"] > 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
