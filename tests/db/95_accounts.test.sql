-- 0011_accounts.sql 표 + lib/auth/sql.ts 문장들(로그인·세션·시도 제한·즐겨찾기)을 실제 PostgreSQL에서 돌린다.
-- 아래 prepare 문장은 lib/auth/sql.ts의 SQL 상수와 글자 그대로 같아야 한다(tests/auth.test.mjs가 비교).
-- 가짜 아이디·가짜 해시만 쓰고 끝에 지운다.

prepare auth_salt as
select (select salt from users where login_id = $1) as salt,
       (select kdf_iter from users where login_id = $1) as iter,
       (select pepper from app_secret where id = 1) as pepper;

prepare auth_rateLock as
select pg_advisory_xact_lock(hashtextextended(k, 0)) from (select unnest($1::text[]) as k order by 1) s;

prepare auth_rateClean as
delete from login_attempts where at < now() - make_interval(hours => $1::int);

prepare auth_rateCheck as
with recent as (
  select key, count(*)::int as n, min(at) as first from login_attempts
   where key = any($1::text[]) and at > now() - make_interval(mins => $2::int) group by key),
full_keys as (select * from recent where n >= $3::int),
ins as (
  insert into login_attempts (key, at) select k, now() from unnest($1::text[]) as k
   where not exists (select 1 from full_keys) returning 1)
select exists (select 1 from full_keys) as blocked,
       coalesce((select greatest(1, ceil(extract(epoch from (max(first) + make_interval(mins => $2::int) - clock_timestamp()))))::int from full_keys), 0) as retry,
       (select count(*) from ins)::int as recorded;

prepare auth_signup as
with u as (
  insert into users (login_id, salt, kdf_iter, key_hash, recovery_hash, last_login_at)
  values ($1, $2, $3, $4, $5, now()) on conflict (login_id) do nothing returning id)
insert into sessions (token_hash, user_id, expires_at)
select $6, id, now() + make_interval(days => 30) from u returning user_id::text;

prepare auth_user as
select id::text as id, key_hash, recovery_hash from users where login_id = $1;

prepare auth_sessionClean as
delete from sessions where expires_at <= now();

prepare auth_login as
with u as (update users set last_login_at = now() where id = $1::bigint and key_hash = $2 returning id)
insert into sessions (token_hash, user_id, expires_at)
select $3, id, now() + make_interval(days => 30) from u returning user_id::text;

prepare auth_recover as
with u as (
  update users set salt = $3, kdf_iter = $4, key_hash = $5, recovery_hash = $6, last_login_at = now()
   where id = $1::bigint and recovery_hash = $2 returning id),
gone as (delete from sessions where user_id in (select id from u))
insert into sessions (token_hash, user_id, expires_at)
select $7, id, now() + make_interval(days => 30) from u returning user_id::text;

prepare auth_session as
select s.user_id::text as user_id, u.login_id, s.expires_at > now() as live
  from sessions s join users u on u.id = s.user_id where s.token_hash = $1;

prepare auth_sessionDrop as
delete from sessions where token_hash = $1;

prepare auth_favList as
select item from favorites where user_id = $1::bigint order by created_at desc, item limit 50;

prepare auth_favAdd as
insert into favorites (user_id, item)
select $1::bigint, it from unnest($2::text[]) with ordinality as t(it, n)
 where n <= 50 - (select count(*) from favorites where user_id = $1::bigint)
on conflict (user_id, item) do nothing;

prepare auth_favDrop as
delete from favorites where user_id = $1::bigint and item = $2;

-- 지난 실패가 남긴 가짜 줄 정리
delete from users where login_id like 'fakeuser%';
delete from login_attempts where key like 'id:fake%' or key like 'ip:192.0.2.%';

-- 결과 줄 수·값 확인 도우미(psql 변수 :ROW_COUNT·\gset 값은 따옴표 밖에서만 바뀌므로 함수로 넘긴다)
create function pg_temp.expect(ok boolean, msg text) returns void language plpgsql as $$
begin
  if ok is not true then raise exception '%', msg; end if;
end $$;

-- 1) 없는 아이디: salt 없음, 서버 비밀값은 있음
create temp table t_salt0 as execute auth_salt('nosuchuser');
do $$ begin
  if (select salt from t_salt0) is not null then raise exception '없는 아이디에 salt가 나왔다'; end if;
  if length((select pepper from t_salt0)) <> 64 then raise exception '서버 비밀값 길이가 64가 아니다'; end if;
end $$;

-- 2) 가입: 첫 번째는 세션 한 줄, 같은 아이디 두 번째는 0줄
execute auth_signup('fakeuser1', 'AAAAAAAAAAAAAAAAAAAAAA', 600000, 'keyhash-a', 'rec-a', 'tok-1');
select pg_temp.expect(:ROW_COUNT = 1, '가입이 세션을 만들지 않았다');
execute auth_signup('fakeuser1', 'BBBBBBBBBBBBBBBBBBBBBB', 600000, 'keyhash-b', 'rec-b', 'tok-2');
select pg_temp.expect(:ROW_COUNT = 0, '같은 아이디가 두 번 가입됐다');
create temp table t_salt1 as execute auth_salt('fakeuser1');
create temp table t_user1 as execute auth_user('fakeuser1');
do $$ begin
  if (select salt from t_salt1) <> 'AAAAAAAAAAAAAAAAAAAAAA' or (select iter from t_salt1) <> 600000 then raise exception '가입한 salt·횟수가 아니다'; end if;
  if (select key_hash from t_user1) <> 'keyhash-a' then raise exception '두 번째 가입이 열쇠를 덮어썼다'; end if;
  if not exists (select 1 from sessions where token_hash = 'tok-1') then raise exception '가입 세션이 없다'; end if;
  begin
    insert into users (login_id, salt, kdf_iter, key_hash, recovery_hash) values ('Bad Id', 's', 600000, 'k', 'r');
    raise exception '모양이 틀린 아이디가 들어갔다';
  exception when check_violation then null;
  end;
end $$;

-- 3) 로그인: 확인한 열쇠 해시가 그대로일 때만 세션
select id as uid from t_user1 \gset
execute auth_login(:'uid', 'keyhash-a', 'tok-3');
select pg_temp.expect(:ROW_COUNT = 1, '맞는 열쇠로 세션이 안 생겼다');
execute auth_login(:'uid', 'keyhash-old', 'tok-4');
select pg_temp.expect(:ROW_COUNT = 0, '바뀐 열쇠로 세션이 생겼다');
do $$ begin
  if (select last_login_at from users where login_id = 'fakeuser1') is null then raise exception '마지막 로그인 시각이 비었다'; end if;
end $$;

-- 4) 세션 읽기·만료 정리
insert into sessions (token_hash, user_id, expires_at) select 'tok-old', id, now() - interval '1 day' from users where login_id = 'fakeuser1';
create temp table t_s_live as execute auth_session('tok-3');
create temp table t_s_dead as execute auth_session('tok-old');
execute auth_sessionClean;
do $$ begin
  if not (select live from t_s_live) or (select login_id from t_s_live) <> 'fakeuser1' then raise exception '살아 있는 세션을 못 읽었다'; end if;
  if (select live from t_s_dead) then raise exception '만료 세션이 살아 있다고 나왔다'; end if;
  if exists (select 1 from sessions where token_hash = 'tok-old') then raise exception '만료 세션이 안 지워졌다'; end if;
end $$;
execute auth_sessionDrop('tok-3');
do $$ begin
  if exists (select 1 from sessions where token_hash = 'tok-3') then raise exception '로그아웃 세션이 남았다'; end if;
end $$;

-- 5) 복구: 읽은 복구 해시가 그대로일 때만, 옛 세션은 모두 지우고 새 세션 하나. 같은 코드 두 번은 0줄
execute auth_recover(:'uid', 'rec-a', 'CCCCCCCCCCCCCCCCCCCCCC', 700000, 'keyhash-c', 'rec-c', 'tok-5');
select pg_temp.expect(:ROW_COUNT = 1, '복구가 안 됐다');
execute auth_recover(:'uid', 'rec-a', 'DDDDDDDDDDDDDDDDDDDDDD', 700000, 'keyhash-d', 'rec-d', 'tok-6');
select pg_temp.expect(:ROW_COUNT = 0, '같은 복구 코드가 두 번 쓰였다');
do $$ begin
  if exists (select 1 from sessions where token_hash = 'tok-1') then raise exception '복구 뒤 옛 세션이 남았다'; end if;
  if not exists (select 1 from sessions where token_hash = 'tok-5') then raise exception '복구 세션이 없다'; end if;
  if (select key_hash from users where login_id = 'fakeuser1') <> 'keyhash-c' or (select kdf_iter from users where login_id = 'fakeuser1') <> 700000 then
    raise exception '복구가 열쇠·횟수를 바꾸지 않았다';
  end if;
end $$;

-- 6) 시도 제한: 같은 키 10번까지 기록, 11번째는 막고 기록하지 않음
delete from login_attempts where key in ('id:fakeuser1', 'ip:192.0.2.1');
begin;
execute auth_rateLock('{id:fakeuser1,ip:192.0.2.1}');
execute auth_rateClean(24);
commit;
do $$ begin
  for i in 1..10 loop
    insert into login_attempts (key, at) values ('id:fakeuser1', now());
  end loop;
end $$;
execute auth_rateCheck('{id:fakeuser1,ip:192.0.2.1}', 10, 10) \gset r11_
select pg_temp.expect(:'r11_blocked'::boolean and :r11_retry between 1 and 600 and :r11_recorded = 0, '11번째 시도를 막지 않았다');
select pg_temp.expect(not exists (select 1 from login_attempts where key = 'ip:192.0.2.1'), '막힌 시도가 기록됐다');
execute auth_rateCheck('{id:fakeuser2,ip:192.0.2.2}', 10, 10) \gset ro_
select pg_temp.expect(not :'ro_blocked'::boolean and :ro_recorded = 2, '다른 키가 막히거나 기록되지 않았다');
insert into login_attempts (key, at) values ('id:fakeold', now() - interval '25 hours');
execute auth_rateClean(24);
do $$ begin
  if exists (select 1 from login_attempts where key = 'id:fakeold') then raise exception '24시간 지난 기록이 안 지워졌다'; end if;
end $$;

-- 7) 즐겨찾기: 중복은 그대로, 빼기, 50개까지만
execute auth_favAdd(:'uid', '{US:XLK,KR:TEST01,Q:vix,US:XLK}');
execute auth_favAdd(:'uid', '{KR:TEST01,W:EWJ}');
execute auth_favDrop(:'uid', 'Q:vix');
create temp table t_fav as execute auth_favList(:'uid');
do $$ begin
  if (select count(*) from t_fav) <> 3 then raise exception '즐겨찾기 개수가 3이 아니다(%)', (select count(*) from t_fav); end if;
  if exists (select 1 from t_fav where item = 'Q:vix') then raise exception '뺀 항목이 남았다'; end if;
  begin
    insert into favorites (user_id, item) select id, 'XX:bad' from users where login_id = 'fakeuser1';
    raise exception '모양이 틀린 항목이 들어갔다';
  exception when check_violation then null;
  end;
end $$;
select array_agg('US:FAKE' || g)::text as many from generate_series(1, 60) g \gset
execute auth_favAdd(:'uid', :'many');
do $$ begin
  if (select count(*) from favorites f join users u on u.id = f.user_id where u.login_id = 'fakeuser1') <> 50 then
    raise exception '즐겨찾기가 50개를 넘었다';
  end if;
end $$;

-- 8) 사람을 지우면 세션·즐겨찾기도 지워진다
delete from users where login_id = 'fakeuser1';
do $$ begin
  if exists (select 1 from sessions where token_hash = 'tok-5') then raise exception '지운 사람의 세션이 남았다'; end if;
  if exists (select 1 from favorites f left join users u on u.id = f.user_id where u.id is null) then raise exception '지운 사람의 즐겨찾기가 남았다'; end if;
end $$;
delete from login_attempts where key like 'id:fake%' or key like 'ip:192.0.2.%';
