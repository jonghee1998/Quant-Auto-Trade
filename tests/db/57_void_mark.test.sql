-- 추세선 돌파 확인을 다시 재기 전에 쓰는 장부 문장(quant/lab/track/borun.py SQL_*)을 실제 PostgreSQL에서 돌린다:
-- 구간 제약 조회, 권한 조회, 첫 실행 줄 세기, 무효 표시(두 번 불러도 같고 다른 키는 그대로), 앞 누적 시도 세기.
-- 아래 prepare 문장은 파이썬 상수와 글자 그대로 같아야 한다(%s → $1, %% → %, tests/test_track_rerun.py가 비교).
-- 가짜 테스트 id(957번)와 가짜 값만 쓰고 끝에 지운다.
prepare void_period as
select pg_get_constraintdef(oid) as def from pg_constraint where conrelid = 'experiments'::regclass and conname = 'experiments_period_check';

prepare void_grant as
select has_table_privilege('experiments', 'insert') as can_insert, has_table_privilege('experiments', 'update') as can_update;

prepare void_old(text[]) as
select strategy, count(*) as n, count(*) filter (where period = 'oos_mix' and not final) as good
  from experiments where strategy = any($1) group by strategy;

prepare void_mark(text[]) as
update experiments set metrics = metrics || '{"void": "계산 오류로 무효(미래 정보)"}'::jsonb
  where strategy = any($1) and period = 'oos_mix' and not final and not (metrics ? 'void');

prepare void_prior(text[]) as
select count(*) as n from experiments where not final and strategy not like '%!_LOCK' escape '!' and strategy <> all($1);

insert into experiments (strategy, hypothesis, params, period, data_version, code_version, metrics, final, trial_no) values
  ('TK_RULE_957_OOS_LOCK', '가짜 실험', '{}', 'oos_mix', '', 'deadbeef', '{"locked":true,"before":0}', false, 1),
  ('TK_RULE_957_OOS_P', '가짜 실험', '{}', 'oos_mix', '2020-03-02', 'deadbeef', '{"mean":0.25,"n_windows":2,"error":null}', false, 1),
  ('TK_RULE_957_OOS_S', '가짜 실험', '{}', 'oos_mix', '2020-03-02', 'deadbeef', '{"mean":null,"n_windows":0,"error":"ValueError"}', false, 1),
  ('TK_RULE_957_OOS_H', '가짜 실험', '{}', 'oos_us', '2020-03-02', 'deadbeef', '{"mean":0.5}', false, 1),
  ('TK_RULE_957_OOS2_P', '가짜 실험', '{}', 'oos_mix', '2020-03-02', 'deadbeef', '{"mean":0.5}', false, 1);

create temp table t57_before as select id, strategy, metrics from experiments;
create temp table t57_def as execute void_period;
create temp table t57_can as execute void_grant;
create temp table t57_old as execute void_old(array['TK_RULE_957_OOS_P', 'TK_RULE_957_OOS_S', 'TK_RULE_957_OOS_H', 'TK_RULE_957_OOS_W_M']);
create temp table t57_prior as execute void_prior(array['TK_RULE_957_OOS_P', 'TK_RULE_957_OOS_S', 'TK_RULE_957_OOS_H']);

-- 제약 이름이 다르면 0줄(실행기는 모름으로 보고 멈춘다)
alter table experiments rename constraint experiments_period_check to t57_other_name;
create temp table t57_nodef as execute void_period;
alter table experiments rename constraint t57_other_name to experiments_period_check;

-- 읽기만 되는 사용자는 두 칸 모두 거짓
create role t57_reader;
grant select on experiments to t57_reader;
set role t57_reader;
create temp table t57_cannot as execute void_grant;
reset role;

execute void_mark(array['TK_RULE_957_OOS_P', 'TK_RULE_957_OOS_S', 'TK_RULE_957_OOS_H', 'TK_RULE_957_OOS_W_M']);
create temp table t57_once as select id, ctid::text as place, metrics from experiments;
execute void_mark(array['TK_RULE_957_OOS_P', 'TK_RULE_957_OOS_S', 'TK_RULE_957_OOS_H', 'TK_RULE_957_OOS_W_M']);

do $$
begin
  if (select count(*) from t57_def) <> 1 or (select def from t57_def) not like '%''oos_mix''%' then
    raise exception '구간 제약 정의에서 oos_mix를 찾지 못했다';
  end if;
  if (select count(*) from t57_nodef) <> 0 then
    raise exception '제약이 없는데 줄이 나왔다';
  end if;
  if (select can_insert and can_update from t57_can) is distinct from true then
    raise exception '표 주인인데 권한이 없다고 나왔다';
  end if;
  if (select can_insert or can_update from t57_cannot) is distinct from false then
    raise exception '읽기만 되는 사용자에게 쓰기 권한이 있다고 나왔다';
  end if;
  if (select string_agg(strategy || '=' || n || '/' || good, ',' order by strategy collate "C") from t57_old) is distinct from
     'TK_RULE_957_OOS_H=1/0,TK_RULE_957_OOS_P=1/1,TK_RULE_957_OOS_S=1/1' then
    raise exception '첫 실행 줄 수가 다르다: %', (select string_agg(strategy || '=' || n || '/' || good, ',' order by strategy collate "C") from t57_old);
  end if;
  if (select n from t57_prior) <> (select count(*) from experiments where not final and strategy not like '%!_LOCK' escape '!') - 3 then
    raise exception '앞 누적 시도에서 잠금 줄이나 뺄 이름이 빠지지 않았다';
  end if;
  if (select string_agg(strategy, ',' order by strategy collate "C") from experiments where metrics ? 'void') is distinct from 'TK_RULE_957_OOS_P,TK_RULE_957_OOS_S' then
    raise exception '무효 표시가 이름·구간 조건과 다른 줄에 붙었다';
  end if;
  if exists (select 1 from experiments where metrics ? 'void' and metrics->>'void' <> '계산 오류로 무효(미래 정보)') then
    raise exception '무효 표시 글자가 다르다';
  end if;
  if (select count(*) from t57_before b join experiments e using (id) where e.metrics - 'void' = b.metrics) <> (select count(*) from t57_before) then
    raise exception '무효 표시가 다른 키를 바꿨다';
  end if;
  if (select count(*) from t57_once o join experiments e using (id) where e.metrics = o.metrics and e.ctid::text = o.place) <> (select count(*) from t57_once) then
    raise exception '두 번째 표시가 줄을 다시 썼다';
  end if;
end $$;

drop table t57_before, t57_def, t57_can, t57_old, t57_prior, t57_nodef, t57_cannot, t57_once;
drop owned by t57_reader;
drop role t57_reader;
deallocate void_period;
deallocate void_grant;
deallocate void_old;
deallocate void_mark;
deallocate void_prior;
delete from experiments where strategy like 'TK!_RULE!_957!_%' escape '!';
