-- 실험 장부에 밖 표본 구간(oos)을 허용한다. 5차(설계 #159)는 2010~2019를 한 번만 재고, 그 결과를 period='oos'로 남긴다.
-- final(봉인)은 여전히 holdout에서만 참이다.
alter table experiments drop constraint if exists experiments_period_check;
alter table experiments add constraint experiments_period_check
  check (period in ('dev', 'valid', 'holdout', 'oos'));
