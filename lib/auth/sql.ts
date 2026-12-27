// 로그인·즐겨찾기 SQL 문장(여기 한 곳). lib/auth/store.ts가 그대로 실행하고,
// tests/db/95_accounts.test.sql이 같은 문장을 PREPARE로 실제 PostgreSQL에서 돌린다(tests/auth.test.mjs가 두 곳이 같은지 비교).
// 값은 모두 $1, $2 … 매개변수로만 넘긴다.

/** 세션 유지 기간(일) */
export const SESSION_DAYS = 30;
/** 시도 제한: 같은 키 10분에 10회, 기록은 24시간 보관 */
export const RATE = Object.freeze({ windowMinutes: 10, max: 10, retentionHours: 24 });
/** 한 사람 즐겨찾기 최대 개수(화면 lib/watch.ts와 같다) */
export const MAX_FAVORITES = 50;

export const SQL = Object.freeze({
  /** $1 아이디 → 그 사람 salt·횟수(없으면 null)와 서버 비밀값 */
  salt: `select (select salt from users where login_id = $1) as salt,
       (select kdf_iter from users where login_id = $1) as iter,
       (select pepper from app_secret where id = 1) as pepper`,

  /** 시도 제한 1/3: $1 키 목록을 정렬 순서대로 잠근다(트랜잭션 끝에 풀림) */
  rateLock: `select pg_advisory_xact_lock(hashtextextended(k, 0)) from (select unnest($1::text[]) as k order by 1) s`,
  /** 시도 제한 2/3: $1 시간보다 오래된 기록을 지운다 */
  rateClean: `delete from login_attempts where at < now() - make_interval(hours => $1::int)`,
  /** 시도 제한 3/3: $1 키 목록, $2 분, $3 횟수. 하나라도 꽉 찼으면 기록 없이 blocked=true와 기다릴 초, 아니면 모든 키에 한 줄씩 기록 */
  rateCheck: `with recent as (
  select key, count(*)::int as n, min(at) as first from login_attempts
   where key = any($1::text[]) and at > now() - make_interval(mins => $2::int) group by key),
full_keys as (select * from recent where n >= $3::int),
ins as (
  insert into login_attempts (key, at) select k, now() from unnest($1::text[]) as k
   where not exists (select 1 from full_keys) returning 1)
select exists (select 1 from full_keys) as blocked,
       coalesce((select greatest(1, ceil(extract(epoch from (max(first) + make_interval(mins => $2::int) - clock_timestamp()))))::int from full_keys), 0) as retry,
       (select count(*) from ins)::int as recorded`,

  /** 가입: $1 아이디 $2 salt $3 횟수 $4 열쇠 해시 $5 복구 해시 $6 세션 토큰 해시. 아이디가 이미 있으면 0줄 */
  signup: `with u as (
  insert into users (login_id, salt, kdf_iter, key_hash, recovery_hash, last_login_at)
  values ($1, $2, $3, $4, $5, now()) on conflict (login_id) do nothing returning id)
insert into sessions (token_hash, user_id, expires_at)
select $6, id, now() + make_interval(days => ${SESSION_DAYS}) from u returning user_id::text`,

  /** $1 아이디 → 번호·열쇠 해시·복구 해시 */
  user: `select id::text as id, key_hash, recovery_hash from users where login_id = $1`,

  /** 만료 세션 정리 */
  sessionClean: `delete from sessions where expires_at <= now()`,
  /** 로그인: $1 번호 $2 확인한 열쇠 해시 $3 세션 토큰 해시. 그 사이 비밀번호가 바뀌었으면 0줄 */
  login: `with u as (update users set last_login_at = now() where id = $1::bigint and key_hash = $2 returning id)
insert into sessions (token_hash, user_id, expires_at)
select $3, id, now() + make_interval(days => ${SESSION_DAYS}) from u returning user_id::text`,

  /** 복구: $1 번호 $2 읽은 복구 해시 $3 새 salt $4 새 횟수 $5 새 열쇠 해시 $6 새 복구 해시 $7 새 세션 토큰 해시.
   *  복구 해시가 그대로일 때만 바꾸고(같은 코드는 한 번만), 그 사람의 옛 세션을 모두 지우고 새 세션 하나를 만든다. */
  recover: `with u as (
  update users set salt = $3, kdf_iter = $4, key_hash = $5, recovery_hash = $6, last_login_at = now()
   where id = $1::bigint and recovery_hash = $2 returning id),
gone as (delete from sessions where user_id in (select id from u))
insert into sessions (token_hash, user_id, expires_at)
select $7, id, now() + make_interval(days => ${SESSION_DAYS}) from u returning user_id::text`,

  /** $1 세션 토큰 해시 → 사람 번호·아이디·살아 있나 */
  session: `select s.user_id::text as user_id, u.login_id, s.expires_at > now() as live
  from sessions s join users u on u.id = s.user_id where s.token_hash = $1`,
  /** $1 세션 토큰 해시 하나 지우기(로그아웃·만료) */
  sessionDrop: `delete from sessions where token_hash = $1`,

  /** $1 번호 → 즐겨찾기(최근 순) */
  favList: `select item from favorites where user_id = $1::bigint order by created_at desc, item limit ${MAX_FAVORITES}`,
  /** $1 번호 $2 항목 목록 → 50개를 넘지 않게 더한다(이미 있으면 그대로) */
  favAdd: `insert into favorites (user_id, item)
select $1::bigint, it from unnest($2::text[]) with ordinality as t(it, n)
 where n <= ${MAX_FAVORITES} - (select count(*) from favorites where user_id = $1::bigint)
on conflict (user_id, item) do nothing`,
  /** $1 번호 $2 항목 하나 빼기 */
  favDrop: `delete from favorites where user_id = $1::bigint and item = $2`,
});

/** 관리자 화면(/admin) 문장. tests/db/96_admin.test.sql이 같은 문장을 PREPARE로 돌린다(이름은 admin_<키>). */
export const ADMIN_SQL = Object.freeze({
  /** $1 최대 줄 수 → 최근 가입 순 회원(아이디·가입·마지막 로그인·관심 수)과 전체 회원 수 */
  users: `select u.login_id, u.created_at::text as created_at, u.last_login_at::text as last_login_at,
       (select count(*) from favorites f where f.user_id = u.id)::int as favorites,
       (select count(*) from users)::int as total
  from users u order by u.created_at desc, u.id desc limit $1::int`,
  /** $1 최대 줄 수 → 많이 즐겨찾기한 항목(지표 Q:는 빼고 종목만) */
  popular: `select item, count(*)::int as n from favorites where item !~ '^Q:'
 group by item order by n desc, item limit $1::int`,
  /** 주요 사건 찾기 현황: 마지막 브리프가 남긴 job_status(events) + 그날 저장한 찾음·못 찾음 수 + 전체 수 */
  events: `with j as (select day, data, updated_at from job_status where name = 'events')
select (select day::text from j) as day, (select data from j) as data, (select updated_at::text from j) as updated_at,
       (select count(*) from market_events where last_try = (select day from j) and status = 'found')::int as found_day,
       (select count(*) from market_events where last_try = (select day from j) and status = 'none')::int as none_day,
       (select count(*) from market_events where status = 'found')::int as found_all,
       (select count(*) from market_events where status = 'none')::int as none_all`,
  /** 복구 코드 새로 만들기: $1 아이디 $2 새 복구 해시. 그 사람의 로그인(세션)도 모두 지운다. 없는 아이디면 0줄 */
  reset: `with u as (update users set recovery_hash = $2 where login_id = $1 returning id),
d as (delete from sessions where user_id in (select id from u))
select id::text as id from u`,
});
