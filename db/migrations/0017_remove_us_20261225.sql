-- 1회 정리(사용자 허락 2026-12-27): 2026-12-25는 미국 증시(NYSE) 휴장일인데 미국 시세 45줄과 브리핑 1줄이 그 날짜로 들어가
-- 화면의 기준일과 기간 수익률이 하루 밀렸다. 그 줄들을 removed_rows에 남기고 지운다. 새로 들어오는 것은 수집(quant/ingest/run.py)이 막는다.
-- 줄 수가 정확히 45·1일 때만 지우고, 매일 다시 돌아도 한 번만 지우게 schema_flags에 표시를 남긴다.
-- 로그는 공개이므로 줄 수만 쓴다.
--
-- 되살리는 법(아래 두 문장을 그대로 실행. tests/db/98_remove_us_20261225.test.sql이 이 줄을 읽어 돌려 본다):
-- insert into prices_daily select (jsonb_populate_record(null::prices_daily, data)).* from removed_rows where reason = '0017_remove_us_20261225' and tbl = 'prices_daily';
-- insert into daily_brief select (jsonb_populate_record(null::daily_brief, data)).* from removed_rows where reason = '0017_remove_us_20261225' and tbl = 'daily_brief';
create table if not exists removed_rows (
  id         bigserial primary key,
  reason     text not null,
  tbl        text not null,
  data       jsonb not null,
  removed_at timestamptz not null default now()
);
do $$
declare
  us  int;
  src int;
  br  int;
  n   int;
begin
  lock table instruments, prices_daily, daily_brief in share row exclusive mode;
  -- 표시는 잠근 뒤 여기서만 본다: 겹쳐 돌아도 뒤 실행은 앞 실행이 남긴 표시를 보고 끝난다
  if exists (select 1 from schema_flags where name = '0017_remove_us_20261225') then
    return;
  end if;

  select count(*), count(*) filter (where p.source = 'tiingo') into us, src
    from prices_daily p join instruments i on i.id = p.instrument_id
   where i.market = 'US' and p.date = '2026-12-25';
  select count(*) into br from daily_brief where date = '2026-12-25';
  if us = 0 and br = 0 then
    return;  -- 새 DB·시험 DB
  end if;
  if us <> 45 or src <> 45 or br <> 1 then
    -- 예외를 내면 매일 수집이 통째로 멈추므로 알리기만 한다
    raise notice '12-25 줄 지우지 않음: 미국 시세 %줄(tiingo %줄), 브리핑 %줄', us, src, br;
    return;
  end if;

  with gone as (
    delete from prices_daily p using instruments i
     where i.id = p.instrument_id and i.market = 'US' and p.date = '2026-12-25'
    returning p.*
  )
  insert into removed_rows (reason, tbl, data)
  select '0017_remove_us_20261225', 'prices_daily', to_jsonb(gone) from gone;
  get diagnostics n = row_count;
  if n <> 45 then
    raise exception '12-25 미국 시세 보관이 45줄이 아님: %줄', n;
  end if;

  with gone as (
    delete from daily_brief where date = '2026-12-25' returning *
  )
  insert into removed_rows (reason, tbl, data)
  select '0017_remove_us_20261225', 'daily_brief', to_jsonb(gone) from gone;
  get diagnostics n = row_count;
  if n <> 1 then
    raise exception '12-25 브리핑 보관이 1줄이 아님: %줄', n;
  end if;

  insert into schema_flags (name) values ('0017_remove_us_20261225');
  raise notice '12-25 줄 지움: 미국 시세 45줄, 브리핑 1줄(removed_rows에 남김)';
end $$;
