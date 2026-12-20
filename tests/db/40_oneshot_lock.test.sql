-- 한 번만 재는 실행의 잠금 줄(…_LOCK)은 들어가되, 시도 수를 셀 때는 빠지는지. 조건 문장은 quant/kr/oneshot.py의 NOT_LOCK과 같아야 한다.
do $$
declare
  before int;
begin
  select count(*) into before from experiments where not final and strategy not like '%!_LOCK' escape '!';
  insert into experiments (strategy, hypothesis, params, period, data_version, code_version, metrics, final, trial_no)
  values ('KT_LOCK', '한 번만 재는 실행의 잠금', '{"plan":0,"rerun_reason":null}', 'oos', '', 'deadbeef', '{"locked":true,"before":0}', false, 1),
         ('KT_E1', '가짜 실험', '{}', 'oos', '2020-03-02', 'deadbeef', '{"excess":0.001}', false, 1),
         ('KTXLOCK', '이름이 _LOCK으로 끝나지 않는 가짜 실험', '{}', 'oos', '2020-03-02', 'deadbeef', '{}', false, 1);
  if (select count(*) from experiments where not final and strategy not like '%!_LOCK' escape '!') <> before + 2 then
    raise exception '잠금 줄이 시도 수에 들어갔거나, 잠금이 아닌 줄이 빠졌다';
  end if;
  if (select count(*) from experiments where strategy like 'KT!_%' escape '!') <> 2 then
    raise exception '잠금 조회(KT_로 시작)가 잠금 줄과 결과 줄 둘을 찾지 못했다';
  end if;
end $$;
delete from experiments where strategy in ('KT_LOCK', 'KT_E1', 'KTXLOCK');
