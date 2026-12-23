-- 새 기준 트랙 구간(disc·oos_us·oos_kr·oos_mix)이 들어가고, 모르는 구간은 여전히 막히는지. 봉인(final)은 이 구간들에서도 안 된다.
insert into experiments (strategy, hypothesis, params, period, data_version, code_version, metrics, final, trial_no)
values ('TKTEST_1', '가짜 실험', '{}', 'disc', '2020-03-02', 'deadbeef', '{}', false, 1),
       ('TKTEST_2', '가짜 실험', '{}', 'oos_us', '2020-03-02', 'deadbeef', '{}', false, 1),
       ('TKTEST_3', '가짜 실험', '{}', 'oos_kr', '2020-03-02', 'deadbeef', '{}', false, 1);
-- 수집(ingest)은 매번 모든 마이그레이션을 다시 적용한다: 새 구간 줄이 있는 채로 다시 적용해도 실패하지 않고 목록이 좁아지지 않아야 한다.
\ir ../../db/migrations/0009_experiments_oos.sql
insert into experiments (strategy, hypothesis, params, period, data_version, code_version, metrics, final, trial_no)
values ('TKTEST_4', '가짜 실험', '{}', 'disc', '2020-03-02', 'deadbeef', '{}', false, 1);
\ir ../../db/migrations/0013_experiments_track_periods.sql
insert into experiments (strategy, hypothesis, params, period, data_version, code_version, metrics, final, trial_no)
values ('TKTEST_7', '가짜 실험', '{}', 'oos_mix', '2020-03-02', 'deadbeef', '{}', false, 1);
\ir ../../db/migrations/0014_experiments_oos_mix.sql
\ir ../../db/migrations/0013_experiments_track_periods.sql
do $$
declare
  p text;
begin
  if (select count(*) from experiments where strategy like 'TKTEST!_%' escape '!') <> 5 then
    raise exception '새 구간 줄 수가 5가 아니다';
  end if;
  begin
    insert into experiments (strategy, hypothesis, params, period, data_version, code_version, metrics, final, trial_no)
    values ('TKTEST_5', '가짜 실험', '{}', 'nope', '2020-03-02', 'deadbeef', '{}', false, 1);
    raise exception '모르는 구간이 들어갔다';
  exception when check_violation then null;
  end;
  foreach p in array array['disc', 'oos_us', 'oos_kr', 'oos_mix'] loop
    begin
      insert into experiments (strategy, hypothesis, params, period, data_version, code_version, metrics, final, trial_no)
      values ('TKTEST_6', '가짜 실험', '{}', p, '2020-03-02', 'deadbeef', '{}', true, 1);
      raise exception '%에서 봉인이 켜졌다', p;
    exception when check_violation then null;
    end;
  end loop;
end $$;
delete from experiments where strategy like 'TKTEST!_%' escape '!';
