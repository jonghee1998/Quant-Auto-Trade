-- 한국 기준가 열(prices_daily.base_price)이 있고 null을 받으며 기본값이 없는지, 마이그레이션을 다시 적용해도 값이 남는지.
insert into instruments (market, code, name, kind) values ('KR', 'TESTKASQL', '가짜종목A', 'stock');
insert into prices_daily (instrument_id, date, close, base_price, source)
select id, d, 10100, b, 'fake' from instruments,
       (values (date '2026-03-10', null::double precision), (date '2026-03-11', 10000)) as t(d, b)
 where market = 'KR' and code = 'TESTKASQL';
-- 수집(ingest)은 매번 모든 마이그레이션을 다시 적용한다.
\ir ../../db/migrations/0014_prices_base_price.sql
do $$
begin
  if (select count(*) from information_schema.columns
      where table_schema = current_schema() and table_name = 'prices_daily' and column_name = 'base_price'
        and data_type = 'double precision' and is_nullable = 'YES' and column_default is null) <> 1 then
    raise exception 'base_price 열이 없거나 null 허용·기본값 없음이 아니다';
  end if;
  if (select array_agg(p.base_price order by p.date) from prices_daily p join instruments i on i.id = p.instrument_id
      where i.code = 'TESTKASQL') is distinct from array[null, 10000]::double precision[] then
    raise exception '다시 적용한 뒤 기준가가 바뀌었다';
  end if;
end $$;
delete from prices_daily where instrument_id in (select id from instruments where code = 'TESTKASQL');
delete from instruments where code = 'TESTKASQL';
