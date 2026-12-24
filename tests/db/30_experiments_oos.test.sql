-- 밖 표본 구간(oos)이 들어가고, 모르는 구간은 여전히 막히는지. 봉인(final)은 oos에서도 안 된다.
insert into experiments (strategy, hypothesis, params, period, data_version, code_version, metrics, final, trial_no)
values ('K5_TEST', '가짜 실험', '{"track":"kr"}', 'oos', '2020-03-02', 'deadbeef', '{"excess":0.001}', false, 1);
do $$
begin
  begin
    insert into experiments (strategy, hypothesis, params, period, data_version, code_version, metrics, final, trial_no)
    values ('K5_TEST2', '가짜 실험', '{}', 'nope', '2020-03-02', 'deadbeef', '{}', false, 2);
    raise exception '모르는 구간이 들어갔다';
  exception when check_violation then null;
  end;
  begin
    insert into experiments (strategy, hypothesis, params, period, data_version, code_version, metrics, final, trial_no)
    values ('K5_TEST3', '가짜 실험', '{}', 'oos', '2020-03-02', 'deadbeef', '{}', true, 3);
    raise exception 'oos에서 봉인이 켜졌다';
  exception when check_violation then null;
  end;
  if (select count(*) from experiments where period = 'oos') <> 1 then
    raise exception 'oos 줄 수가 1이 아니다';
  end if;
end $$;
delete from experiments where strategy like 'K5_TEST%';
