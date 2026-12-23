-- 실험 장부에 통합 바구니 판(Fable 설계 #701) 확인 구간 oos_mix를 허용한다. 쓰는 곳은 quant/lab/track/mixrun.py(잠금 줄·장부 줄).
-- 앞 값(dev·valid·holdout·oos·disc·oos_us·oos_kr)은 그대로이고, final(봉인)은 여전히 holdout에서만 참이다.
-- 매일 다시 실행돼도 안전하게(이미 허용돼 있으면 건너뜀 — 0009·0013 설명 참고).
do $$
begin
  if not exists (
    select 1 from pg_constraint
    where conrelid = 'experiments'::regclass and conname = 'experiments_period_check'
      and pg_get_constraintdef(oid) like '%''oos_mix''%'
  ) then
    alter table experiments drop constraint if exists experiments_period_check;
    alter table experiments add constraint experiments_period_check
      check (period in ('dev', 'valid', 'holdout', 'oos', 'disc', 'oos_us', 'oos_kr', 'oos_mix'));
  end if;
end $$;
