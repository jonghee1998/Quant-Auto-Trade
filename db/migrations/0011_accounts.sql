-- 로그인·사람별 즐겨찾기(설계: ai-teaching 방식 로그인, 2026-12-13 사용자 승인).
-- 비밀번호는 브라우저가 PBKDF2(SHA-256, kdf_iter회)로 늘린 열쇠만 보내고, 서버는 그 열쇠의 SHA-256만 둔다
-- (Cloudflare Workers 무료 요청 CPU 10ms 안에 느린 해시를 돌릴 수 없어서 느린 계산은 브라우저가 한다).
-- 복구 코드는 무작위 80비트라 SHA-256 한 번으로 충분하다. 비밀번호·복구 코드·세션 토큰 원문은 어디에도 저장하지 않는다.
create table if not exists users (
  id             bigserial primary key,
  login_id       text not null unique check (login_id ~ '^[a-z0-9]{4,20}$'),
  salt           text not null,                      -- 브라우저 열쇠 계산용(base64url 16바이트)
  kdf_iter       integer not null check (kdf_iter between 100000 and 10000000),
  key_hash       text not null,                      -- SHA-256(열쇠) hex
  recovery_hash  text not null,                      -- SHA-256(사용자 번호 + 복구 코드) hex
  created_at     timestamptz not null default now(),
  last_login_at  timestamptz
);

create table if not exists sessions (
  token_hash  text primary key,                      -- SHA-256(쿠키 토큰) hex
  user_id     bigint not null references users(id) on delete cascade,
  created_at  timestamptz not null default now(),
  expires_at  timestamptz not null
);
create index if not exists sessions_user on sessions (user_id);
create index if not exists sessions_expires on sessions (expires_at);

-- 가입·로그인·복구 시도 기록(같은 키 10분 10회). 키는 'id:<아이디>'·'ip:<주소>'. 24시간 지나면 지운다.
create table if not exists login_attempts (
  key  text not null,
  at   timestamptz not null default now()
);
create index if not exists login_attempts_key_at on login_attempts (key, at);

-- 사람별 즐겨찾기(관심 종목 별). item은 화면 키('US:XLK', 'KR:TEST01', 'W:EWJ', 'Q:vix' 모양).
create table if not exists favorites (
  user_id     bigint not null references users(id) on delete cascade,
  item        text not null check (item ~ '^(US|KR|W|Q):[A-Za-z0-9._^-]{1,24}$'),
  created_at  timestamptz not null default now(),
  primary key (user_id, item)
);
create index if not exists favorites_item on favorites (item);

-- 서버만 아는 무작위 값 한 줄(없는 아이디에도 그럴듯한 salt를 돌려줘 아이디가 있는지 숨기는 데 쓴다).
create table if not exists app_secret (
  id      smallint primary key default 1 check (id = 1),
  pepper  text not null default (replace(gen_random_uuid()::text || gen_random_uuid()::text, '-', ''))
);
insert into app_secret (id) values (1) on conflict (id) do nothing;
