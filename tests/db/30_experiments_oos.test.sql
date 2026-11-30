-- 밖 표본 구간(oos)이 들어가고, 모르는 구간은 여전히 막히는지
insert into experiments (strategy, name, params, period, data_end, code_version, metrics, final)
values ('K5_TEST', '가짜 실험', '{"track":"kr"}', 'oos', '2020-03-02', 'deadbeef', '{"excess":0.001}', false);
do $$
begin
  begin
    insert into experiments (strategy, name, params, period, data_end, code_version, metrics, final)
    values ('K5_TEST2', '가짜 실험', '{}', 'nope', '2020-03-02', 'deadbeef', '{}', false);
    raise exception '모르는 구간이 들어갔다';
  exception when check_violation then null;
  end;
end $$;
select case when count(*) = 1 then 'ok' else 'fail' end from experiments where period = 'oos';
delete from experiments where strategy = 'K5_TEST';
