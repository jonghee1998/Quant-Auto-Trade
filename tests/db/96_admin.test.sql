-- 관리자 화면(/admin) 문장(lib/auth/sql.ts ADMIN_SQL)을 실제 PostgreSQL에서 돌린다(0011 회원 표, 0012 job_status, 0010 market_events).
-- 아래 prepare 문장은 ADMIN_SQL 상수와 글자 그대로 같아야 한다(tests/auth.test.mjs가 비교).
-- 가짜 아이디·가짜 해시만 쓰고 끝에 지운다.
delete from users where login_id like 'fakeadm%';
delete from job_status where name = 'events';
delete from market_events where grp = 'fakegrp';

prepare admin_users as
select u.login_id, u.created_at::text as created_at, u.last_login_at::text as last_login_at,
       (select count(*) from favorites f where f.user_id = u.id)::int as favorites,
       (select count(*) from users)::int as total
  from users u order by u.created_at desc, u.id desc limit $1::int;

prepare admin_popular as
select item, count(*)::int as n from favorites where item !~ '^Q:'
 group by item order by n desc, item limit $1::int;

prepare admin_events as
with j as (select day, data, updated_at from job_status where name = 'events')
select (select day::text from j) as day, (select data from j) as data, (select updated_at::text from j) as updated_at,
       (select count(*) from market_events where last_try = (select day from j) and status = 'found')::int as found_day,
       (select count(*) from market_events where last_try = (select day from j) and status = 'none')::int as none_day,
       (select count(*) from market_events where status = 'found')::int as found_all,
       (select count(*) from market_events where status = 'none')::int as none_all;

prepare admin_reset as
with u as (update users set recovery_hash = $2 where login_id = $1 returning id),
d as (delete from sessions where user_id in (select id from u))
select id::text as id from u;

create or replace function pg_temp.expect(ok boolean, msg text) returns void language plpgsql as $$
begin if not coalesce(ok, false) then raise exception '%', msg; end if; end $$;

-- 가짜 회원 셋: a(관심 2), b(관심 1), c(관심 0). b·c가 같은 종목, 지표(Q:)는 인기 종목에서 뺀다
insert into users (login_id, salt, kdf_iter, key_hash, recovery_hash, created_at) values
  ('fakeadma', 's', 600000, 'k1', 'r1', now() - interval '3 days'),
  ('fakeadmb', 's', 600000, 'k2', 'r2', now() - interval '2 days'),
  ('fakeadmc', 's', 600000, 'k3', 'r3', now() - interval '1 day');
insert into favorites (user_id, item) select id, it from users, unnest('{US:FAKEA,Q:vix}'::text[]) it where login_id = 'fakeadma';
insert into favorites (user_id, item) select id, 'US:FAKEA' from users where login_id = 'fakeadmb';
insert into favorites (user_id, item) select id, 'KR:TEST01' from users where login_id = 'fakeadmc';
insert into sessions (token_hash, user_id, expires_at) select 'fakeadm-tok', id, now() + interval '1 day' from users where login_id = 'fakeadmb';

-- 1) 회원 목록: 최근 가입 순, 관심 수, 전체 수
create temp table t_users as execute admin_users(2);
select pg_temp.expect((select count(*) from t_users) = 2, '줄 수 제한이 안 먹는다');
select pg_temp.expect((select login_id from t_users order by created_at desc limit 1) = 'fakeadmc', '최근 가입 순이 아니다');
select pg_temp.expect((select total from t_users limit 1) = (select count(*) from users), '전체 회원 수가 틀렸다');
drop table t_users;
create temp table t_users as execute admin_users(1000);
select pg_temp.expect((select favorites from t_users where login_id = 'fakeadma') = 2, 'a의 관심 수가 2가 아니다');
select pg_temp.expect((select favorites from t_users where login_id = 'fakeadmc') = 1, 'c의 관심 수가 1이 아니다');

-- 2) 인기 종목: 지표 빼고, 많은 순
create temp table t_pop as execute admin_popular(50);
select pg_temp.expect((select n from t_pop where item = 'US:FAKEA') = 2, 'FAKEA가 2명이 아니다');
select pg_temp.expect(not exists (select 1 from t_pop where item like 'Q:%'), '지표가 인기 종목에 들어갔다');
select pg_temp.expect((select item from t_pop order by n desc, item limit 1) = 'US:FAKEA', '많은 순이 아니다');

-- 3) 사건 찾기 현황: 기록 없을 때는 빈 값, 있으면 그날 찾음·못 찾음 수
create temp table t_ev0 as execute admin_events;
select pg_temp.expect((select day is null and data is null from t_ev0), '기록이 없는데 값이 있다');
insert into job_status (name, day, data) values ('events', '2026-12-10', '{"asked": 2, "backlog": 5, "cap": 15, "byGroup": {"us": 7}}');
insert into market_events (date, grp, status, last_try) values
  ('2026-11-01', 'fakegrp', 'found', '2026-12-10'), ('2026-11-02', 'fakegrp', 'none', '2026-12-10'), ('2026-10-01', 'fakegrp', 'found', '2026-12-09');
create temp table t_ev as execute admin_events;
select pg_temp.expect((select day from t_ev) = '2026-12-10', '날짜가 틀렸다');
select pg_temp.expect((select (data ->> 'backlog')::int from t_ev) = 5, '남은 수가 틀렸다');
select pg_temp.expect((select found_day from t_ev) >= 1 and (select none_day from t_ev) >= 1, '그날 찾음·못 찾음 수가 틀렸다');
select pg_temp.expect((select found_all from t_ev) >= 2, '전체 찾음 수가 틀렸다');

-- 4) 복구 코드 새로 만들기: 해시가 바뀌고 그 회원 세션이 지워진다. 없는 아이디는 0줄
execute admin_reset('fakeadmb', 'new-r2');
select pg_temp.expect(:ROW_COUNT = 1, '있는 회원인데 0줄');
select pg_temp.expect((select recovery_hash from users where login_id = 'fakeadmb') = 'new-r2', '복구 해시가 안 바뀌었다');
select pg_temp.expect(not exists (select 1 from sessions where token_hash = 'fakeadm-tok'), '그 회원 세션이 남았다');
select pg_temp.expect((select recovery_hash from users where login_id = 'fakeadma') = 'r1', '다른 회원 해시가 바뀌었다');
execute admin_reset('fakeadmnobody', 'x');
select pg_temp.expect(:ROW_COUNT = 0, '없는 회원인데 줄이 나왔다');

delete from users where login_id like 'fakeadm%';
delete from job_status where name = 'events';
delete from market_events where grp = 'fakegrp';
