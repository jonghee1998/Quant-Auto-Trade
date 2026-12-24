-- 통합 바구니(#701) 확인 구간 oos_mix가 들어가고, 모르는 구간은 여전히 막히며 봉인(final)은 안 되는지. 다시 적용해도 안전해야 한다.
\ir ../../db/migrations/0013_experiments_track_periods.sql
\ir ../../db/migrations/0016_experiments_oos_mix_period.sql
insert into experiments (strategy, hypothesis, params, period, data_version, code_version, metrics, final, trial_no)
values ('MIXTEST_1', '가짜 실험', '{}', 'oos_mix', '2020-03-02', 'deadbeef', '{}', false, 1);
\ir ../../db/migrations/0013_experiments_track_periods.sql
\ir ../../db/migrations/0016_experiments_oos_mix_period.sql
do $$
begin
  if (select count(*) from experiments where strategy like 'MIXTEST!_%' escape '!') <> 1 then
    raise exception 'oos_mix 줄이 없다(마이그레이션을 다시 적용하면 목록이 좁아졌다)';
  end if;
  begin
    insert into experiments (strategy, hypothesis, params, period, data_version, code_version, metrics, final, trial_no)
    values ('MIXTEST_2', '가짜 실험', '{}', 'oos_mix', '2020-03-02', 'deadbeef', '{}', true, 1);
    raise exception 'oos_mix에서 봉인이 켜졌다';
  exception when check_violation then null;
  end;
  begin
    insert into experiments (strategy, hypothesis, params, period, data_version, code_version, metrics, final, trial_no)
    values ('MIXTEST_3', '가짜 실험', '{}', 'nope', '2020-03-02', 'deadbeef', '{}', false, 1);
    raise exception '모르는 구간이 들어갔다';
  exception when check_violation then null;
  end;
end $$;
delete from experiments where strategy like 'MIXTEST!_%' escape '!';
