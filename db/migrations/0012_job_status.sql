-- 관리자 화면(/admin)용 작업 현황. 작업마다 한 줄(마지막 실행만). 화면 설명용이며 백테스트·신호에 쓰지 않는다.
-- events: 아침 브리프 '주요 사건' — {"asked": 오늘 찾으라고 넘긴 수, "backlog": 한도 때문에 밀린 수, "cap": 하루 한도, "byGroup": {묶음: 남은 수}}
create table if not exists job_status (
  name        text primary key,
  day         date not null,
  data        jsonb not null default '{}',
  updated_at  timestamptz not null default now()
);
