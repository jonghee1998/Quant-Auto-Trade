-- 데이터 상태 화면의 7일 조회(lib/status.ts readStatus)가 같은 날·같은 dataset의 최신 실행(running 포함)만 보고
-- 점검(partial) 개수 warned와 가장 최근 점검 문구 warn을 실패 개수·문구와 같은 방식으로 세는지.
-- 아래 문장은 status.ts의 7일 조회와 글자 그대로 같아야 한다('--' 주석 줄 제외, tests/streak.test.mjs가 비교).
-- 문장이 now()를 쓰므로 합성 행은 어제(KST) 고정 시각에 넣어 모두 같은 날에 들어가게 한다. 가짜 소스·합성 행만 쓰고 끝에 지운다.
insert into ingest_runs (source, dataset, started_at, status, rows, error)
select v.source, v.dataset, (x.d + v.t) at time zone 'Asia/Seoul', v.status, v.rows, v.error
from (values
  ('FAKE_SRC_A', 'TEST01', time '10:00', 'partial', 5, 'fix'),
  ('FAKE_SRC_A', 'TEST01', time '11:00', 'success', 5, null),
  ('FAKE_SRC_A', 'TEST02', time '10:00', 'partial', 5, 'old'),
  ('FAKE_SRC_A', 'TEST02', time '12:00', 'partial', 5, 'new'),
  ('FAKE_SRC_A', 'TEST03', time '09:00', 'partial', 5, 'other'),
  ('FAKE_SRC_B', 'TEST01', time '10:00', 'partial', 5, 'pending'),
  ('FAKE_SRC_B', 'TEST01', time '11:00', 'running', null, null)
) as v(source, dataset, t, status, rows, error)
cross join (select (now() at time zone 'Asia/Seoul')::date - 1 as d) as x;

create temp table t60_runs as
      with r as (
        select source, dataset, (started_at at time zone 'Asia/Seoul')::date as day, status, coalesce(rows, 0) as n, error, started_at
        from ingest_runs where started_at >= now() - interval '7 days'),
      l as (select distinct on (source, day, dataset) * from r order by source, day, dataset, started_at desc)
      select source, day::text as day, bool_and(status <> 'failed') as ok, count(*)::int as jobs,
             (count(*) filter (where status = 'failed'))::int as failed, sum(n)::bigint as n,
             to_char(max(started_at) at time zone 'Asia/Seoul', 'MM/DD HH24:MI') as at,
             (array_agg(dataset || ': ' || error order by started_at desc) filter (where status = 'failed'))[1] as err,
             (count(*) filter (where status = 'partial'))::int as warned,
             (array_agg(dataset || ': ' || error order by started_at desc) filter (where status = 'partial'))[1] as warn
      from l group by source, day order by source, day desc;

do $$
declare
  y text := ((now() at time zone 'Asia/Seoul')::date - 1)::text;
  a t60_runs%rowtype;
  b t60_runs%rowtype;
begin
  if (select count(*) from t60_runs where source in ('FAKE_SRC_A', 'FAKE_SRC_B')) <> 2 then
    raise exception '가짜 소스는 각각 어제 하루만 나와야 한다';
  end if;
  select * into a from t60_runs where source = 'FAKE_SRC_A' and day = y;
  if a.warned is distinct from 2 then
    raise exception 'FAKE_SRC_A warned는 2여야 한다(partial 뒤 success는 빠짐): %', a.warned;
  end if;
  if a.warn is distinct from 'TEST02: new' then
    raise exception 'FAKE_SRC_A warn은 가장 최근 partial 문구여야 한다: %', a.warn;
  end if;
  if a.failed is distinct from 0 or a.ok is distinct from true or a.jobs is distinct from 3 then
    raise exception 'partial만 있는 날은 failed 0·ok true여야 한다: failed %, ok %, jobs %', a.failed, a.ok, a.jobs;
  end if;
  select * into b from t60_runs where source = 'FAKE_SRC_B' and day = y;
  if b.warned is distinct from 0 or b.warn is not null then
    raise exception 'partial 뒤 running이 시작되면 그 실행이 끝날 때까지 빠져야 한다: warned %, warn %', b.warned, b.warn;
  end if;
end $$;

drop table t60_runs;
delete from ingest_runs where source in ('FAKE_SRC_A', 'FAKE_SRC_B');
