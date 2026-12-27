-- 새 기준 트랙 테스트의 AI 판정 기록. 판정 Issue 하나가 테스트마다 한 줄이고, issue는 근거 글의 위치(이 저장소의 Issue 번호)다.
-- 쓰는 곳은 scripts/lab_verdicts.py(이미 있는 줄은 고치지 않음), 읽는 곳은 lib/labRecordView.ts TRACK_VERDICT_SQL.
-- 매일 다시 실행돼도 안전하다(표가 있으면 건너뜀).
create table if not exists lab_verdicts (
  test_id     text not null check (test_id ~ '^TK_(RULE|ML|DL|ETC)_[0-9]+$'),
  issue       integer not null check (issue > 0),
  verdict     text not null check (verdict in ('후보', '보류', '탈락', '판정 불가')),
  reason      text not null,
  judged_at   timestamptz not null,
  created_at  timestamptz not null default now(),
  primary key (test_id, issue)
);
