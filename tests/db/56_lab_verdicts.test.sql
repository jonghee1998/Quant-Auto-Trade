-- 판정 조회(lib/labRecordView.ts TRACK_VERDICT_SQL)가 테스트마다 번호가 가장 큰 판정을 고르고 '판정 불가'를 빼는지,
-- 표가 틀린 값을 거부하는지, 마이그레이션을 다시 적용해도 줄이 그대로인지.
-- 아래 조회 문장은 상수와 글자 그대로 같아야 한다('--' 주석 줄 제외, tests/labrecord.test.mjs가 비교).
-- 가짜 테스트 id(9xx번)와 가짜 값만 쓰고 끝에 지운다.
insert into lab_verdicts (test_id, issue, verdict, reason, judged_at) values
  ('TK_RULE_901', 9100, '탈락', '가짜 이유', '2020-03-03T00:00:00Z'),
  ('TK_RULE_901', 9010, '보류', '가짜 이유', '2020-03-02T00:00:00Z'),
  ('TK_ML_901', 9010, '탈락', '가짜 이유', '2020-03-02T00:00:00Z'),
  ('TK_ML_901', 9100, '후보', '가짜 이유', '2020-03-03T00:00:00Z'),
  ('TK_DL_901', 9010, '보류', '가짜 이유', '2020-03-02T00:00:00Z'),
  ('TK_DL_901', 9100, '판정 불가', '가짜 이유', '2020-03-03T00:00:00Z'),
  ('TK_ETC_901', 9010, '판정 불가', '가짜 이유', '2020-03-02T00:00:00Z');

-- 이미 있는 줄은 고치지 않는다(scripts/lab_verdicts.py가 쓰는 방식)
insert into lab_verdicts (test_id, issue, verdict, reason, judged_at)
values ('TK_RULE_901', 9100, '보류', '다른 이유', '2020-03-04T00:00:00Z') on conflict (test_id, issue) do nothing;

-- 수집(ingest)은 매번 모든 마이그레이션을 다시 적용한다.
create temp table t56_before as select * from lab_verdicts;
\ir ../../db/migrations/0015_lab_verdicts.sql

create temp table t56 as
select distinct on (test_id) test_id, verdict from lab_verdicts where verdict <> '판정 불가' order by test_id, issue desc;

do $$
declare
  got text;
  n int := 0;
begin
  if (select count(*) from t56_before) < 7
     or exists (select * from t56_before except select * from lab_verdicts)
     or exists (select * from lab_verdicts except select * from t56_before) then
    raise exception '마이그레이션을 다시 적용한 뒤 줄이 달라졌다';
  end if;

  select string_agg(test_id || '=' || verdict, ',' order by test_id collate "C") into got from t56 where test_id ~ '_901$';
  if got is distinct from 'TK_DL_901=보류,TK_ML_901=후보,TK_RULE_901=탈락' then
    raise exception '마지막 판정이 다르다: %', got;
  end if;

  begin
    insert into lab_verdicts (test_id, issue, verdict, reason, judged_at) values ('TK_RULE_902', 9010, '통과', '가짜 이유', '2020-03-02T00:00:00Z');
  exception when check_violation then n := n + 1;
  end;
  begin
    insert into lab_verdicts (test_id, issue, verdict, reason, judged_at) values ('TK_FOO_902', 9010, '보류', '가짜 이유', '2020-03-02T00:00:00Z');
  exception when check_violation then n := n + 1;
  end;
  begin
    insert into lab_verdicts (test_id, issue, verdict, reason, judged_at) values ('XTK_RULE_902', 9010, '보류', '가짜 이유', '2020-03-02T00:00:00Z');
  exception when check_violation then n := n + 1;
  end;
  begin
    insert into lab_verdicts (test_id, issue, verdict, reason, judged_at) values ('TK_RULE_902x', 9010, '보류', '가짜 이유', '2020-03-02T00:00:00Z');
  exception when check_violation then n := n + 1;
  end;
  begin
    insert into lab_verdicts (test_id, issue, verdict, reason, judged_at) values ('TK_RULE_902', 0, '보류', '가짜 이유', '2020-03-02T00:00:00Z');
  exception when check_violation then n := n + 1;
  end;
  if n <> 5 then
    raise exception '틀린 판정 값·id·번호가 들어갔다(거부 %/5)', n;
  end if;
end $$;

drop table t56;
drop table t56_before;
delete from lab_verdicts where test_id ~ '^TK_(RULE|ML|DL|ETC)_90[12]$';
