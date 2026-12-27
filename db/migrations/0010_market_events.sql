-- 지표 화면 '주요 사건'(설계: 지표 탭 주요 사건 보기, 2026-12-13 사용자 확정).
-- 큰 변동일 후보(quant/events.py → item_detail Q:<지표>.events)마다 아침 브리프의 events 부분이 기사를 읽고 쓴 설명.
-- 날짜·묶음(us 미국 증시 / kr 한국 증시 / fx 환율 / copper 구리)마다 한 줄. 화면 설명용이며 백테스트·신호에 쓰지 않는다.
-- 1년이 지난 줄도 지우지 않는다(화면에서만 숨김).
create table if not exists market_events (
  date        date not null,                   -- 사건 날짜(묶음 안 대표 후보일)
  grp         text not null,                   -- us / kr / fx / copper
  qids        text[] not null default '{}',    -- 이 사건으로 움직인 지표(spx, vix …)
  status      text not null check (status in ('found', 'none')),   -- 이유를 찾음 / 못 찾음(회색 점)
  title       text,                            -- 한 줄 제목(40자 이하)
  what        text,                            -- 무슨 일이 있었나(300자 이하)
  why         text,                            -- 왜 값이 움직였나(300자 이하)
  sources     jsonb not null default '[]',     -- 근거 기사 [{outlet, date, title, url}]
  win_from    date,                            -- 기사를 찾아본 기간
  win_to      date,
  origin      text not null default 'ai',
  tries       integer not null default 1,      -- 찾아본 횟수(못 찾으면 7일 뒤 한 번 더)
  last_try    date,
  updated_at  timestamptz not null default now(),
  primary key (date, grp)
);
create index if not exists market_events_grp_date on market_events (grp, date desc);
