-- 뉴스 점수 장부(계획 #151): 브리핑이 붙인 점수(+1/0/−1)를 저장할 때마다 줄을 추가만 한다(고치거나 지우지 않는다).
-- daily_brief.payload.ai 는 같은 날 다시 쓰면 덮어써지므로, 몇 달 뒤 수익과 맞춰 볼 기록은 여기에 따로 남긴다. 화면에는 쓰지 않는다.
create table if not exists brief_scores (
  id            bigserial primary key,
  saved_at      timestamptz not null default now(),
  generated_at  timestamptz,           -- ai.generatedAt(쓴 시각)
  data_date     date,                  -- ai.date(어느 날 데이터로 썼나)
  brief_date    date not null,         -- daily_brief.date
  run_id        text,                  -- GITHUB_RUN_ID
  kind          text not null,         -- 뉴스 / 종목
  key           text not null,         -- 뉴스 id 또는 KR:코드 · US:코드
  market        text,                  -- 미국 / 한국
  item_kind     text,                  -- 주식 / ETF (종목만)
  score         smallint,              -- −1/0/1, 칸이 없거나 틀려서 버려졌으면 null(0과 구분)
  confidence    text,
  outlets       integer,
  cat           text,
  fresh         boolean,               -- 이번 실행에서 새로 썼나(이전 값이 넘어왔으면 false, 옮겨 온 옛 기록은 null)
  part          text,                  -- main, why-kr-stock-1 …
  n_news        integer,               -- 그 종목에 준 뉴스 제목 수
  side          text,                  -- 강한 / 약한 / 둘 다
  rules_version text,                  -- docs/BRIEF.md 뉴스 점수 절의 SHA-256 앞 12자
  model         text
);
create index if not exists brief_scores_date on brief_scores (brief_date, kind);
