-- 표별 저장 공간 조회(lib/storage.ts TABLE_SIZES_SQL)가 마이그레이션된 public 표를 크기 0 이상으로 내고
-- 크기 내림차순·이름 오름차순으로 정렬하는지. 아래 문장은 상수와 글자 그대로 같아야 한다(tests/storage.test.mjs가 비교).
-- 카탈로그만 읽는다: 가짜 행을 넣지 않고, 쓰기는 임시 표(pg_temp, public 아님)뿐이다.
create temp table t80_sizes as
select c.relname::text as name,
       pg_total_relation_size(c.oid)::bigint as bytes,
       c.reltuples::float8 as est_rows
  from pg_class c
  join pg_namespace n on n.oid = c.relnamespace
 where n.nspname = 'public'
   and c.relkind in ('r', 'm')
 order by bytes desc, name asc;

do $$
declare
  t text;
  bad int;
begin
  foreach t in array array['prices_daily', 'macro_series', 'ingest_runs'] loop
    if not exists (select 1 from t80_sizes where name = t) then
      raise exception '표 크기 결과에 % 가 없다', t;
    end if;
    if (select bytes from t80_sizes where name = t) is null or (select bytes from t80_sizes where name = t) < 0 then
      raise exception '% 크기는 0 이상이어야 한다', t;
    end if;
  end loop;
  if exists (select 1 from t80_sizes where name = 't80_sizes') then
    raise exception '임시 표(public 아님)는 결과에 없어야 한다';
  end if;
  -- 새 임시 표는 문장 결과 순서대로 쌓이므로 물리 순서(ctid)로 이웃 행을 비교한다
  select count(*) into bad from (
    select bytes, name, lag(bytes) over (order by ctid) as pb, lag(name) over (order by ctid) as pn from t80_sizes) x
   where pb is not null and (pb < bytes or (pb = bytes and pn > name));
  if bad > 0 then
    raise exception '크기 내림차순·이름 오름차순이 아니다(% 곳)', bad;
  end if;
end $$;

drop table t80_sizes;
