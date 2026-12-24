-- 연속 일수 조회(lib/streak.ts STREAK_DAYS_SQL·REQUIRED_SOURCES_SQL)가 running을 먼저 빼고 같은 날·같은 dataset의
-- 마지막 완료 기록만 고르는지, 창 밖 날짜와 running만 있는 소스가 빠지는지. 아래 두 문장은 상수와 글자 그대로 같아야 한다
-- ($1·$2만 날짜로 바꿈, tests/streak.test.mjs가 비교). 가짜 소스·합성 행만 쓰고 끝에 지운다.
insert into ingest_runs (source, dataset, started_at, status, rows) values
  ('FAKE_SRC_A', 'TEST01', '2030-01-10 09:00:00+09', 'failed', 0),
  ('FAKE_SRC_A', 'TEST01', '2030-01-10 10:00:00+09', 'success', 1),
  ('FAKE_SRC_A', 'TEST01', '2030-01-10 11:00:00+09', 'running', null),
  ('FAKE_SRC_A', 'TEST01', '2029-12-21 12:00:00+09', 'success', 1),
  ('FAKE_SRC_B', 'TEST01', '2030-01-12 09:00:00+09', 'running', null);

create temp table t50_days as
with r as (select source, dataset, (started_at at time zone 'Asia/Seoul')::date as day, status, started_at from ingest_runs
  where status <> 'running' and (started_at at time zone 'Asia/Seoul')::date between '2029-12-22'::date and '2030-01-20'::date),
  l as (select distinct on (source, day, dataset) * from r order by source, day, dataset, started_at desc)
  select source, day::text as day, array_agg(status) as statuses from l group by source, day;

create temp table t50_req as
select distinct source from ingest_runs where status <> 'running';

do $$
begin
  if (select statuses from t50_days where source = 'FAKE_SRC_A' and day = '2030-01-10') is distinct from array['success']::text[] then
    raise exception '같은 날·같은 dataset에서 running을 빼고 마지막 완료 기록(success)만 골라야 한다';
  end if;
  if exists (select 1 from t50_days where source = 'FAKE_SRC_B') then
    raise exception 'running만 있는 날은 결과에 나오면 안 된다';
  end if;
  if exists (select 1 from t50_days where source = 'FAKE_SRC_A' and day = '2029-12-21') then
    raise exception '창(2029-12-22~2030-01-20) 밖 날짜가 결과에 들어갔다';
  end if;
  if (select count(*) from t50_days where source = 'FAKE_SRC_A') <> 1 then
    raise exception 'FAKE_SRC_A는 창 안의 하루만 나와야 한다';
  end if;
  if not exists (select 1 from t50_req where source = 'FAKE_SRC_A') then
    raise exception '완료 기록이 있는 소스가 필수 소스에서 빠졌다';
  end if;
  if exists (select 1 from t50_req where source = 'FAKE_SRC_B') then
    raise exception 'running만 있는 소스가 필수 소스에 들어갔다';
  end if;
end $$;

drop table t50_days;
drop table t50_req;
delete from ingest_runs where source in ('FAKE_SRC_A', 'FAKE_SRC_B');
