-- 2026-12-25 미국 시세 45줄·브리핑 1줄을 남겨 둔 뒤 한 번만 지우는 마이그레이션(0017)을 실제 PostgreSQL에서 다시 돌려 본다.
-- 가짜 종목(TESTUS01~46, TESTKR01)과 가짜 값만 쓴다. 경우마다 begin으로 시작해 rollback으로 끝내므로
-- 넣은 줄·표시·removed_rows 줄은 그때마다 모두 사라진다(맨 끝에서 확인).
-- 시험 이름은 \echo 줄에 test(…) 모양으로 적는다(엔진이 경우 표와 맞춰 보는 모양). 판정은 그 아래 expect들이 한다.

create or replace function pg_temp.expect(ok boolean, msg text) returns void language plpgsql as $$
begin if not coalesce(ok, false) then raise exception '%', msg; end if; end $$;

-- 표의 줄 전부를 모든 칸까지 글자 하나로(조건을 주면 맞는 줄만)
create or replace function pg_temp.rows_of(tbl text, cond text default 'true') returns text language plpgsql as $$
declare r text;
begin
  execute format('select coalesce(string_agg(t::text, E''\n'' order by t::text), '''') from %I t where %s', tbl, cond) into r;
  return r;
end $$;

-- 마이그레이션이 만지는 표 넷의 전체 상태
create or replace function pg_temp.state() returns text language sql as $$
  select concat_ws(E'\n--\n', pg_temp.rows_of('prices_daily'), pg_temp.rows_of('daily_brief'),
                   pg_temp.rows_of('removed_rows'), pg_temp.rows_of('schema_flags'))
$$;

-- 지울 대상: 미국 12-25 시세 n줄(모두 tiingo). 1번 줄은 비어도 되는 칸이 모두 null
create or replace function pg_temp.add_prices(n int) returns void language sql as $$
  insert into instruments (market, code, name, kind)
  select 'US', 'TESTUS' || lpad(g::text, 2, '0'), '가짜종목' || g, 'stock' from generate_series(1, n) g
  on conflict (market, code) do nothing;
  insert into prices_daily (instrument_id, date, open, high, low, close, adj_factor, volume, base_price, source)
  select i.id, '2026-12-25', case when g > 1 then g + 0.1 end, case when g > 1 then g + 0.7 end, case when g > 1 then g / 3.0 end,
         100 + g, 1 / (g + 2.0), case when g > 1 then g * 1000 end, case when g > 1 then g + 0.05 end, 'tiingo'
    from generate_series(1, n) g join instruments i on i.market = 'US' and i.code = 'TESTUS' || lpad(g::text, 2, '0');
$$;

-- 지울 대상: 12-25 브리핑 1줄(따옴표·줄바꿈·들여쓴 글·겹친 payload)
create or replace function pg_temp.add_brief() returns void language sql as $$
  insert into daily_brief (date, summary, payload, generated_at) values
    ('2026-12-25', E'가짜 "요약" 첫 줄\n  들여쓴 \'둘째\' 줄\n\t탭과 \\ 역슬래시',
     jsonb_build_object('ai', jsonb_build_object('text', E'가짜 "글"\n    들여쓴 \'줄\'', 'list', jsonb_build_array(1, null, 0.1, jsonb_build_object('a', '')))),
     '2026-12-25 22:01:02.345678+00');
$$;

-- 남아야 할 이웃 줄: 미국 12-24, 한국 12-25, 12-24 브리핑
create or replace function pg_temp.add_neighbors() returns void language sql as $$
  insert into instruments (market, code, name, kind) values ('US', 'TESTUS01', '가짜종목1', 'stock'), ('KR', 'TESTKR01', '가짜종목A', 'stock')
  on conflict (market, code) do nothing;
  insert into prices_daily (instrument_id, date, open, close, source)
  select id, '2026-12-24', 1.5, 2.5, 'tiingo' from instruments where market = 'US' and code = 'TESTUS01';
  insert into prices_daily (instrument_id, date, close, base_price, source)
  select id, '2026-12-25', 10100, 10000, 'data.go.kr' from instruments where market = 'KR' and code = 'TESTKR01';
  insert into daily_brief (date, summary, payload) values ('2026-12-24', '가짜 전날 요약', '{"k": 1}');
$$;

-- 이웃을 뺀 지울 대상 조건(위 pg_temp.rows_of의 cond)
\set us_1225 'date = \'2026-12-25\' and instrument_id in (select id from instruments where market = \'US\')'
\set br_1225 'date = \'2026-12-25\''
select pg_temp.rows_of('removed_rows') || pg_temp.rows_of('prices_daily', :'us_1225') || pg_temp.rows_of('daily_brief')
       || pg_temp.rows_of('schema_flags', $$name = '0017_remove_us_20261225'$$) = '' as clean \gset
select pg_temp.expect(:'clean', '시험 DB에 이미 12-25 줄이나 0017 표시·보관이 있다');

\echo 'test("(가) 12-25 미국 시세 45줄과 브리핑 1줄만 지우고 남긴다")'
begin;
select pg_temp.add_neighbors(), pg_temp.add_prices(45), pg_temp.add_brief();
select pg_temp.rows_of('prices_daily', 'not (' || :'us_1225' || ')') as keep_p,
       pg_temp.rows_of('daily_brief', 'not (' || :'br_1225' || ')') as keep_b,
       pg_temp.rows_of('schema_flags') as flags,
       pg_temp.rows_of('instruments') as inst \gset
\i db/migrations/0017_remove_us_20261225.sql
select pg_temp.expect(count(distinct relation) = 3, '세 표를 잠그지 않았다') from pg_locks
 where pid = pg_backend_pid() and mode = 'ShareRowExclusiveLock' and granted
   and relation in ('instruments'::regclass, 'prices_daily'::regclass, 'daily_brief'::regclass);
select pg_temp.expect(pg_temp.rows_of('prices_daily', :'us_1225') = '', '12-25 미국 시세가 남았다');
select pg_temp.expect(pg_temp.rows_of('daily_brief', :'br_1225') = '', '12-25 브리핑이 남았다');
select pg_temp.expect(count(*) = 2, '남아야 할 시세(미국 12-24, 한국 12-25)가 없다')
  from prices_daily p join instruments i on i.id = p.instrument_id where i.code in ('TESTUS01', 'TESTKR01');
select pg_temp.expect(count(*) = 1, '12-24 브리핑이 없다') from daily_brief where date = '2026-12-24';
select pg_temp.expect(pg_temp.rows_of('prices_daily') = :'keep_p', '다른 날·한국 시세가 바뀌었다');
select pg_temp.expect(pg_temp.rows_of('daily_brief') = :'keep_b', '다른 날 브리핑이 바뀌었다');
select pg_temp.expect(pg_temp.rows_of('instruments') = :'inst', '종목 표가 바뀌었다');
select pg_temp.expect(count(*) = 46 and count(*) filter (where tbl = 'prices_daily') = 45 and count(*) filter (where tbl = 'daily_brief') = 1
                      and bool_and(reason = '0017_remove_us_20261225'), 'removed_rows가 45줄 + 1줄이 아니다') from removed_rows;
select pg_temp.expect(count(*) = 1, '표시가 1줄이 아니다') from schema_flags where name = '0017_remove_us_20261225';
select pg_temp.expect(pg_temp.rows_of('schema_flags', $$name <> '0017_remove_us_20261225'$$) = :'flags', '다른 표시가 바뀌었다');

\echo 'test("(가2) 표시가 있으면 다시 들어온 줄을 지우지 않는다")'
-- 줄 수가 45·1로 다시 맞아야 표시만이 막는 까닭이 된다
select pg_temp.add_prices(45), pg_temp.add_brief();
select pg_temp.state() as before \gset
\i db/migrations/0017_remove_us_20261225.sql
select pg_temp.expect(pg_temp.state() = :'before', '표시가 있는데 다시 지웠다');
rollback;

\echo 'test("(가3) 표시가 이미 있어도 세 표를 잠근 뒤에 본다")'
-- 잠금은 트랜잭션 끝까지 남으므로, 표시를 보고 바로 끝난 실행만 있는 트랜잭션에서 본다(표시를 먼저 보면 잠금 없이 끝난다)
begin;
insert into schema_flags (name) values ('0017_remove_us_20261225');
\i db/migrations/0017_remove_us_20261225.sql
select pg_temp.expect(count(distinct relation) = 3, '세 표를 잠그기 전에 표시를 봤다') from pg_locks
 where pid = pg_backend_pid() and mode = 'ShareRowExclusiveLock' and granted
   and relation in ('instruments'::regclass, 'prices_daily'::regclass, 'daily_brief'::regclass);
rollback;

\echo 'test("(나1) 미국 시세가 44줄이면 아무것도 안 지운다")'
begin;
select pg_temp.add_neighbors(), pg_temp.add_prices(44), pg_temp.add_brief();
select pg_temp.state() as before \gset
\i db/migrations/0017_remove_us_20261225.sql
select pg_temp.expect(pg_temp.state() = :'before', '44줄인데 지우거나 표시를 남겼다');
rollback;

\echo 'test("(나2) 미국 시세가 46줄이면 아무것도 안 지운다")'
begin;
select pg_temp.add_neighbors(), pg_temp.add_prices(46), pg_temp.add_brief();
select pg_temp.state() as before \gset
\i db/migrations/0017_remove_us_20261225.sql
select pg_temp.expect(pg_temp.state() = :'before', '46줄인데 지우거나 표시를 남겼다');
-- 46줄 가운데 tiingo가 45줄이면 전체 줄 수만이 막는다
update prices_daily set source = 'fake' where date = '2026-12-25' and instrument_id = (select id from instruments where market = 'US' and code = 'TESTUS46');
select pg_temp.state() as before \gset
\i db/migrations/0017_remove_us_20261225.sql
select pg_temp.expect(pg_temp.state() = :'before', '46줄(tiingo 45줄)인데 지우거나 표시를 남겼다');
rollback;

\echo 'test("(나3) 출처가 tiingo가 아닌 줄이 있으면 아무것도 안 지운다")'
begin;
select pg_temp.add_neighbors(), pg_temp.add_prices(45), pg_temp.add_brief();
update prices_daily set source = 'fake' where date = '2026-12-25' and instrument_id = (select id from instruments where market = 'US' and code = 'TESTUS07');
select pg_temp.state() as before \gset
\i db/migrations/0017_remove_us_20261225.sql
select pg_temp.expect(pg_temp.state() = :'before', '출처가 다른데 지우거나 표시를 남겼다');
rollback;

\echo 'test("(나4) 브리핑이 0줄이면 아무것도 안 지운다")'
begin;
select pg_temp.add_neighbors(), pg_temp.add_prices(45);
select pg_temp.state() as before \gset
\i db/migrations/0017_remove_us_20261225.sql
select pg_temp.expect(pg_temp.state() = :'before', '브리핑이 없는데 지우거나 표시를 남겼다');
rollback;

\echo 'test("(다) 지울 줄이 없으면 표시도 보관도 남기지 않는다")'
begin;
select pg_temp.add_neighbors();
select pg_temp.state() as before \gset
\i db/migrations/0017_remove_us_20261225.sql
select pg_temp.expect(pg_temp.state() = :'before', '지울 줄이 없는데 표시나 보관이 생겼다');
rollback;

\echo 'test("(다2) 지울 줄이 없으면 아무 말도 하지 않는다")'
-- 알림(NOTICE)은 SQL에서 읽을 수 없어 psql을 따로 띄워 출력을 받는다. 그쪽도 begin~rollback이라 남는 줄이 없다.
-- removed_rows 표가 이미 있다는 알림(create table if not exists) 말고는 끝 표시만 나와야 한다
\set out `psql -X -q -At -v ON_ERROR_STOP=1 -h :'HOST' -p :'PORT' -U :'USER' -d :'DBNAME' -c "begin" -f db/migrations/0017_remove_us_20261225.sql -c "rollback" -c "select 't98-done'" 2>&1`
select pg_temp.expect(string_agg(line, E'\n') = 't98-done', '지울 줄이 없는데 알림이나 오류가 나왔다: ' || :'out')
  from regexp_split_to_table(:'out', E'\n') line where line not like '%"removed_rows"%';

\echo 'test("(나5) 줄 수가 다르면 줄 수만 알린다")'
-- 미국 1줄·브리핑 0줄. 한쪽만 0줄이면 조용히 넘기지 않는다((다2)가 알림을 실제로 볼 수 있다는 확인이기도 하다)
\set out `psql -X -q -At -v ON_ERROR_STOP=1 -h :'HOST' -p :'PORT' -U :'USER' -d :'DBNAME' -c "begin" -c "with i as (insert into instruments (market, code, name, kind) values ('US', 'TESTUS01', '가짜종목1', 'stock') returning id) insert into prices_daily (instrument_id, date, close, source) select id, '2026-12-25', 1, 'tiingo' from i" -f db/migrations/0017_remove_us_20261225.sql -c "rollback" -c "select 't98-done'" 2>&1`
select pg_temp.expect(count(*) = 2 and bool_or(line = 't98-done')
                      and bool_or(line like '%NOTICE:  12-25 줄 지우지 않음: 미국 시세 1줄(tiingo 1줄), 브리핑 0줄'), '줄 수 알림이 다르다: ' || :'out')
  from regexp_split_to_table(:'out', E'\n') line where line not like '%"removed_rows"%';

\echo 'test("(라) 파일 주석의 되살리는 SQL로 모든 칸이 돌아온다")'
begin;
select pg_temp.add_neighbors(), pg_temp.add_prices(45), pg_temp.add_brief();
select pg_temp.expect(count(*) = 1, '비어도 되는 칸이 모두 null인 시세가 1줄이 아니다') from prices_daily
 where date = '2026-12-25' and source = 'tiingo' and num_nulls(open, high, low, volume, base_price) = 5;
select pg_temp.rows_of('prices_daily') as before_p, pg_temp.rows_of('daily_brief') as before_b \gset
\i db/migrations/0017_remove_us_20261225.sql
select pg_temp.expect(pg_temp.rows_of('prices_daily', :'us_1225') || pg_temp.rows_of('daily_brief', :'br_1225') = '', '되살리기 전에 지워지지 않았다');
-- 되살리는 두 문장은 옮겨 적지 않고 마이그레이션 파일의 주석에서 읽어 그대로 돌린다
\set file `cat db/migrations/0017_remove_us_20261225.sql`
select pg_temp.expect(count(*) = 2, '파일 주석에 되살리는 문장이 2개가 아니다') from regexp_split_to_table(:'file', E'\n') line where line ~ '^-- insert into .*;$';
select substr(line, 4) from regexp_split_to_table(:'file', E'\n') line where line ~ '^-- insert into .*;$' \gexec
select pg_temp.expect(pg_temp.rows_of('prices_daily') = :'before_p', '되살린 시세가 지우기 전과 다르다');
select pg_temp.expect(pg_temp.rows_of('daily_brief') = :'before_b', '되살린 브리핑이 지우기 전과 다르다');
rollback;

\echo 'test("(마1) 브리핑 보관이 실패하면 지운 시세까지 되돌아간다")'
begin;
select pg_temp.add_neighbors(), pg_temp.add_prices(45), pg_temp.add_brief();
alter table removed_rows add constraint t98_no_brief check (tbl <> 'daily_brief');
select pg_temp.state() as before \gset
savepoint t98;
\set ON_ERROR_STOP off
\i db/migrations/0017_remove_us_20261225.sql
\set code :SQLSTATE
\set ON_ERROR_STOP on
rollback to savepoint t98;
select pg_temp.expect(:'code' = '23514', '보관 실패(23514)가 아니다: ' || :'code');
select pg_temp.expect(pg_temp.state() = :'before', '보관이 실패했는데 지운 줄·표시·보관이 되돌아가지 않았다');
rollback;

-- 오류 없이 덜 보관되는 경우: 보관 줄을 말없이 버리는 트리거로 흉내 낸다. 넣은 수를 확인하는 예외(P0001)가 막아야 한다
create or replace function pg_temp.skip_row() returns trigger language plpgsql as $$ begin return null; end $$;

\echo 'test("(마2) 브리핑 보관 수가 1이 아니면 모두 되돌아간다")'
begin;
select pg_temp.add_neighbors(), pg_temp.add_prices(45), pg_temp.add_brief();
create trigger t98_skip before insert on removed_rows for each row when (new.tbl = 'daily_brief') execute function pg_temp.skip_row();
select pg_temp.state() as before \gset
savepoint t98;
\set ON_ERROR_STOP off
\i db/migrations/0017_remove_us_20261225.sql
\set code :SQLSTATE
\set ON_ERROR_STOP on
rollback to savepoint t98;
select pg_temp.expect(:'code' = 'P0001', '브리핑이 덜 보관됐는데 예외(P0001)가 없다: ' || :'code');
select pg_temp.expect(pg_temp.state() = :'before', '브리핑이 덜 보관됐는데 되돌아가지 않았다');
rollback;

\echo 'test("(마3) 시세 보관 수가 45가 아니면 모두 되돌아간다")'
begin;
select pg_temp.add_neighbors(), pg_temp.add_prices(45), pg_temp.add_brief();
create trigger t98_skip before insert on removed_rows for each row
  when (new.tbl = 'prices_daily' and new.data ->> 'close' = '107') execute function pg_temp.skip_row();
select pg_temp.state() as before \gset
savepoint t98;
\set ON_ERROR_STOP off
\i db/migrations/0017_remove_us_20261225.sql
\set code :SQLSTATE
\set ON_ERROR_STOP on
rollback to savepoint t98;
select pg_temp.expect(:'code' = 'P0001', '시세가 44줄만 보관됐는데 예외(P0001)가 없다: ' || :'code');
select pg_temp.expect(pg_temp.state() = :'before', '시세가 덜 보관됐는데 되돌아가지 않았다');
rollback;

\echo 'test("(끝) 시험이 남긴 줄이 없다")'
select pg_temp.expect(pg_temp.rows_of('removed_rows') || pg_temp.rows_of('prices_daily', :'us_1225') || pg_temp.rows_of('daily_brief')
                      || pg_temp.rows_of('schema_flags', $$name = '0017_remove_us_20261225'$$)
                      || pg_temp.rows_of('instruments', $$code like 'TESTUS%' or code = 'TESTKR01'$$) = '', '시험이 넣은 줄이 남았다');
