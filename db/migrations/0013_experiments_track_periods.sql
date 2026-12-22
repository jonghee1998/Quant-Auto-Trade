-- 실험 장부에 새 기준 트랙 구간을 허용한다: disc(탐색)·oos_us(미국 확인)·oos_kr(한국 확인). 쓰는 곳은 quant/lab/track/run.py.
-- 앞 값은 그대로이고, final(봉인)은 여전히 holdout에서만 참이다.
-- 매일 다시 실행돼도 안전하게(이미 허용돼 있으면 건너뜀 — 0009 설명 참고).
do $$
begin
  if not exists (
    select 1 from pg_constraint
    where conrelid = 'experiments'::regclass and conname = 'experiments_period_check'
      and pg_get_constraintdef(oid) like '%''oos_kr''%'
  ) then
    alter table experiments drop constraint if exists experiments_period_check;
    alter table experiments add constraint experiments_period_check
      check (period in ('dev', 'valid', 'holdout', 'oos', 'disc', 'oos_us', 'oos_kr'));
  end if;
end $$;
