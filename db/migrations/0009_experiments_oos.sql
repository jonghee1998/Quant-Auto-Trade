-- 실험 장부에 밖 표본 구간(oos)을 허용한다. 5차(설계 #159)는 2010~2019를 한 번만 재고, 그 결과를 period='oos'로 남긴다.
-- final(봉인)은 여전히 holdout에서만 참이다.
-- 매일 다시 실행돼도 안전하게(이미 oos가 허용돼 있으면 건너뜀): 그대로 다시 걸면 0013이 넓힌 목록을 좁히려다 disc 줄 때문에 실패해 수집이 멈춘다.
do $$
begin
  if not exists (
    select 1 from pg_constraint
    where conrelid = 'experiments'::regclass and conname = 'experiments_period_check'
      and pg_get_constraintdef(oid) like '%''oos''%'
  ) then
    alter table experiments drop constraint if exists experiments_period_check;
    alter table experiments add constraint experiments_period_check
      check (period in ('dev', 'valid', 'holdout', 'oos'));
  end if;
end $$;
