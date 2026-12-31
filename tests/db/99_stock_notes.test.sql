-- 종목 설명 표(0018_stock_notes)와 옛 글 옮기기를 실제 PostgreSQL에서 다시 돌려 본다.
-- 가짜 종목(KR:TEST001~)과 가짜 글만 쓴다. 경우마다 begin으로 시작해 rollback으로 끝내므로 넣은 줄은 그때마다 사라진다(맨 끝에서 확인).
-- 시험 이름은 \echo 줄에 test(…) 모양으로 적는다(엔진이 경우 표와 맞춰 보는 모양). 판정은 그 아래 expect들이 한다.

create or replace function pg_temp.expect(ok boolean, msg text) returns void language plpgsql as $$
begin if not coalesce(ok, false) then raise exception '%', msg; end if; end $$;

-- 표의 줄 전부를 모든 칸까지 글자 하나로
create or replace function pg_temp.rows_of(tbl text) returns text language plpgsql as $$
declare r text;
begin
  execute format('select coalesce(string_agg(t::text, E''\n'' order by t::text), '''') from %I t', tbl) into r;
  return r;
end $$;

create or replace function pg_temp.state() returns text language sql as $$
  select concat_ws(E'\n--\n', pg_temp.rows_of('stock_notes'), pg_temp.rows_of('daily_brief'))
$$;

-- 날짜 줄 하나: ai.why에 글 n개(KR:TEST001~). gen이 null이면 generatedAt 칸이 없다. n = 0이면 why 칸 자체가 없다
create or replace function pg_temp.add_day(d date, n int, gen text) returns void language sql as $$
  insert into daily_brief (date, summary, payload)
  values (d, '가짜 요약', jsonb_build_object('ai',
    jsonb_strip_nulls(jsonb_build_object('generatedAt', gen)) ||
    case when n > 0 then jsonb_build_object('why', (select jsonb_object_agg('KR:TEST' || lpad(g::text, 3, '0'),
      jsonb_build_object('line', '가짜 한 줄 ' || g, 'text', '가짜 글 ' || g, 'tags', jsonb_build_array('가짜'), 'confidence', '보통',
                         'evidence', jsonb_build_array(), 'priceDay', '2026-12-23')) from generate_series(1, n) g)) else '{}'::jsonb end));
$$;

select pg_temp.rows_of('stock_notes') || pg_temp.rows_of('daily_brief') = '' as clean \gset
select pg_temp.expect(:'clean', '시험 DB에 이미 종목 설명이나 브리핑 줄이 있다');

\echo 'test("(가) 가장 늦은 글 줄의 151개가 표로 151개 옮겨지고 쓴 때가 남는다 · 옛 줄은 그대로")'
begin;
select pg_temp.add_day('2026-12-20', 3, '2026-12-20T09:00+09:00'), pg_temp.add_day('2026-12-27', 151, '2026-12-27T09:30+09:00'), pg_temp.add_day('2026-12-28', 0, null);
select pg_temp.rows_of('daily_brief') as brief_before \gset
\i db/migrations/0018_stock_notes.sql
select pg_temp.expect(count(*) = 151, '표가 151개가 아니다') from stock_notes;
select pg_temp.expect(bool_and(asked_at = '2026-12-27 09:30+09') and bool_and(note ->> 'priceDay' = '2026-12-23'), '쓴 때나 글이 다르다') from stock_notes;
select pg_temp.expect(note ->> 'text' = '가짜 글 7', '글이 그대로 옮겨지지 않았다') from stock_notes where key = 'KR:TEST007';
select pg_temp.expect(pg_temp.rows_of('daily_brief') = :'brief_before', '옛 daily_brief 줄이 바뀌었다');
-- 글 쓴 때가 없거나 못 읽으면 그 줄 날짜의 한국 0시
delete from stock_notes;
update daily_brief set payload = jsonb_set(payload, '{ai,generatedAt}', '"읽을 수 없는 글자"') where date = '2026-12-27';
\i db/migrations/0018_stock_notes.sql
select pg_temp.expect(count(*) = 151 and bool_and(asked_at = '2026-12-27 00:00+09'), '못 읽는 쓴 때가 한국 0시가 아니다') from stock_notes;
rollback;

\echo 'test("(나) 옮길 글이 없으면 0개로 끝나고, 표에 글이 있으면 두 번 돌아도 같다")'
begin;
select pg_temp.add_day('2026-12-28', 0, null);
select pg_temp.state() as before \gset
\i db/migrations/0018_stock_notes.sql
select pg_temp.expect(pg_temp.state() = :'before', '옮길 글이 없는데 표나 줄이 바뀌었다');
select pg_temp.add_day('2026-12-27', 5, '2026-12-27T09:30+09:00');
\i db/migrations/0018_stock_notes.sql
select pg_temp.expect(count(*) = 5, '표가 5개가 아니다') from stock_notes;
select pg_temp.state() as once \gset
-- 표의 글을 하나 새로 쓴 것처럼 바꾸고 다시 돌려도 덮어쓰지 않는다
update stock_notes set note = jsonb_set(note, '{text}', '"새로 쓴 글"'), asked_at = '2026-12-31 01:00+09' where key = 'KR:TEST002';
select pg_temp.state() as edited \gset
\i db/migrations/0018_stock_notes.sql
select pg_temp.expect(pg_temp.state() = :'edited', '두 번째 실행이 표를 바꿨다');
delete from stock_notes where key <> 'KR:TEST002';
select pg_temp.state() as partial \gset
\i db/migrations/0018_stock_notes.sql
select pg_temp.expect(pg_temp.state() = :'partial', '표에 글이 하나라도 있는데 다시 옮겼다');
rollback;

\echo 'test("(다) 옮긴 개수가 다르면 옮긴 것을 모두 되돌리고 멈추지 않는다")'
begin;
select pg_temp.add_day('2026-12-27', 151, '2026-12-27T09:30+09:00');
create or replace function pg_temp.skip_row() returns trigger language plpgsql as $$ begin return null; end $$;
create trigger t99_skip before insert on stock_notes for each row when (new.key = 'KR:TEST100') execute function pg_temp.skip_row();
select pg_temp.state() as before \gset
savepoint t99;
\set ON_ERROR_STOP off
\i db/migrations/0018_stock_notes.sql
\set code :SQLSTATE
\set ON_ERROR_STOP on
select pg_temp.expect(:'code' = '00000', '개수가 달라도 예외로 멈추면 안 된다: ' || :'code');
select pg_temp.expect(count(*) = 0, '개수가 다른데 옮긴 글이 남았다') from stock_notes;
select pg_temp.expect(pg_temp.state() = :'before', '되돌린 뒤 상태가 처음과 다르다');
drop trigger t99_skip on stock_notes;
\i db/migrations/0018_stock_notes.sql
select pg_temp.expect(count(*) = 151, '표가 비어 있으니 다음 실행에서 다시 옮겨야 한다') from stock_notes;
rollback;

\echo 'test("(다) 0019: since 칸이 생기고 asked_at·note가 비어도 되며, 옛 글은 그대로이고 두 번 돌아도 같다")'
begin;
select pg_temp.add_day('2026-12-27', 5, '2026-12-27T09:30+09:00');
\i db/migrations/0018_stock_notes.sql
select pg_temp.state() as old \gset
\i db/migrations/0019_stock_notes_since.sql
select pg_temp.expect(count(*) = 5 and count(since) = 0 and bool_and(note is not null), '옛 글이 바뀌었거나 since가 이미 차 있다') from stock_notes;
insert into stock_notes (key, since) values ('KR:TEST900', '2026-12-31 22:00+09');          -- 글을 아직 안 쓴 줄: since만 있고 둘 다 null
insert into stock_notes (key, since, asked_at, note) values ('KR:TEST901', '2026-12-31 22:00+09', '2027-01-02 22:30+09', null);   -- 조사했지만 이유 없음
select pg_temp.expect(count(*) = 7 and count(*) filter (where asked_at is null and note is null) = 1, '빈 줄을 넣을 수 없다') from stock_notes;
\i db/migrations/0019_stock_notes_since.sql
select pg_temp.expect(count(*) = 7 and count(since) = 2, '두 번째 실행이 줄을 바꿨다') from stock_notes;
rollback;

\echo 'test("(끝) 시험이 남긴 줄이 없다")'
select pg_temp.expect(pg_temp.rows_of('stock_notes') || pg_temp.rows_of('daily_brief') = '', '시험이 넣은 줄이 남았다');
