-- 투자·실험실 화면의 트랙 기록 조회(lib/labRecordView.ts TRACK_RECORD_SQL)가 이름마다 마지막 줄만 고르고, 최종(final)·다른 구간·
-- TK_로 시작하지 않는 줄·잠금 줄을 빼고, clean(계산 오류 없음)과 조절값 개수를 맞게 내는지.
-- 아래 조회 문장은 상수와 글자 그대로 같아야 한다('--' 주석 줄 제외, tests/labrecord.test.mjs가 비교).
-- 가짜 테스트 id(9xx번)와 가짜 값만 쓰고 끝에 지운다.
insert into experiments (strategy, hypothesis, params, period, data_version, code_version, metrics, final, trial_no) values
  ('TK_RULE_901_M_rule', '가짜 실험', '{"id":"TK_RULE_901","rebal":"M","train":"rule","knobs":{"aa_m":2,"bb_m":5}}', 'disc', '2020-03-02', 'deadbeef', '{"mean":-0.5,"n_windows":3,"wins":0,"error":"ValueError"}', false, 1),
  ('TK_RULE_901_M_rule', '가짜 실험', '{"id":"TK_RULE_901","rebal":"M","train":"rule","knobs":{"aa_m":2,"bb_m":5}}', 'disc', '2020-03-02', 'deadbeef', '{"mean":0.25,"n_windows":3,"wins":2,"error":null}', false, 2),
  ('TK_RULE_901_M_rule_aa_m_lo', '가짜 실험', '{"id":"TK_RULE_901","rebal":"M","train":"rule","knobs":{"aa_m":1,"bb_m":5},"neighbor":"aa_m_lo"}', 'disc', '2020-03-02', 'deadbeef', '{"mean":null,"n_windows":0,"wins":0,"error":"KeyError"}', false, 1),
  ('TK_RULE_901_M_rule_aa_m_hi', '가짜 실험', '{"id":"TK_RULE_901","rebal":"M","train":"rule","knobs":{},"neighbor":"aa_m_hi"}', 'disc', '2020-03-02', 'deadbeef', '{"mean":0.125,"n_windows":3,"wins":2}', false, 1),
  ('TK_RULE_901_OOS_US_BOWL_M_rule', '가짜 실험', '{"id":"TK_RULE_901","knobs":["aa_m"],"rerun_reason":null}', 'oos_us', '2020-03-02', 'deadbeef', '{"mean":0.5,"n_windows":3,"error":null}', false, 1),
  ('TK_RULE_901_OOS_KR_M_rule', '가짜 실험', '{"id":"TK_RULE_901"}', 'oos_kr', '2020-03-02', 'deadbeef', '{"mean":0.5,"n_windows":3,"error":null}', false, 1),
  ('TK_RULE_901_OOS_LOCK', '한 번만 재는 실행의 잠금', '{"plan":null,"rerun_reason":null}', 'oos_us', '', 'deadbeef', '{"locked":true,"before":0}', false, 1),
  ('TK_RULE_902_M_rule', '가짜 실험', '{"id":"TK_RULE_902"}', 'dev', '2020-03-02', 'deadbeef', '{"mean":0.5,"error":null}', false, 1),
  ('TK_RULE_903_M_rule', '가짜 실험', '{"id":"TK_RULE_903"}', 'holdout', '2020-03-02', 'deadbeef', '{"mean":0.5,"error":null}', true, 1),
  ('TKXRULE_904_M_rule', '가짜 실험', '{"id":"TK_RULE_904"}', 'disc', '2020-03-02', 'deadbeef', '{"mean":0.5,"error":null}', false, 1),
  ('FAKE_TK_RULE_905', '가짜 실험', '{"id":"TK_RULE_905"}', 'disc', '2020-03-02', 'deadbeef', '{"mean":0.5,"error":null}', false, 1),
  -- 추세선 돌파: 무효 표시가 붙은 첫 실행 줄, 다시 잰 줄, 잠금 줄, 표시 없는 통합 바구니 줄(가짜 958번)
  ('TK_RULE_958_OOS_P', '가짜 실험', '{"id":"TK_RULE_958"}', 'oos_mix', '2020-03-02', 'deadbeef', '{"mean":0.25,"error":null,"void":"계산 오류로 무효(미래 정보)"}', false, 1),
  ('TK_RULE_958_OOS2_P', '가짜 실험', '{"id":"TK_RULE_958"}', 'oos_mix', '2020-03-02', 'deadbeef', '{"mean":0.5,"error":null}', false, 1),
  ('TK_RULE_958_OOS2_LOCK', '가짜 실험', '{}', 'oos_mix', '', 'deadbeef', '{"locked":true,"before":0}', false, 1),
  ('TK_RULE_958_BASKET_M', '가짜 실험', '{"id":"TK_RULE_958"}', 'oos_mix', '2020-03-02', 'deadbeef', '{"mean":0.75,"error":null}', false, 1);

create temp table t55 as
select distinct on (strategy) strategy, period,
  params->>'id' as test_id, params->>'rebal' as rebal, params->>'train' as train, params->>'neighbor' as neighbor,
  case when jsonb_typeof(params->'knobs') = 'object'
    then (select count(*) from jsonb_object_keys(params->'knobs'))::int end as knobs,
  case when period = 'oos_mix' then null else metrics->'mean' end as mean,
  coalesce(metrics->'error' = 'null'::jsonb, false) as clean,
  (period = 'oos_mix' and metrics ? 'void') as void
  from experiments
  where not final
  and (period in ('disc', 'oos_us', 'oos_kr') or (period = 'oos_mix' and (metrics ? 'void' or strategy like '%!_OOS2!_%' escape '!')))
  and strategy like 'TK!_%' escape '!' and strategy not like '%!_LOCK' escape '!'
  order by strategy, id desc;

do $$
declare
  r record;
begin
  if (select string_agg(strategy, ',' order by strategy collate "C") from t55) is distinct from
     'TK_RULE_901_M_rule,TK_RULE_901_M_rule_aa_m_hi,TK_RULE_901_M_rule_aa_m_lo,TK_RULE_901_OOS_KR_M_rule,TK_RULE_901_OOS_US_BOWL_M_rule,TK_RULE_958_OOS2_P,TK_RULE_958_OOS_P' then
    raise exception '고른 줄이 다르다: %', (select string_agg(strategy, ',' order by strategy collate "C") from t55);
  end if;
  if exists (select 1 from t55 where strategy like '%LOCK' or strategy like 'FAKE%' or strategy like 'TKX%') then
    raise exception '잠금 줄이나 TK_로 시작하지 않는 줄이 들어갔다';
  end if;

  select * into r from t55 where strategy = 'TK_RULE_901_M_rule';
  if r.mean is distinct from '0.25'::jsonb or r.clean is distinct from true then
    raise exception '같은 이름은 마지막 줄만 골라야 한다: % %', r.mean, r.clean;
  end if;
  if r.period is distinct from 'disc' or r.test_id is distinct from 'TK_RULE_901' or r.rebal is distinct from 'M'
     or r.train is distinct from 'rule' or r.neighbor is not null or r.knobs is distinct from 2 then
    raise exception '기본 줄의 칸이 다르다: %', r;
  end if;

  select * into r from t55 where strategy = 'TK_RULE_901_M_rule_aa_m_lo';
  if r.clean is not distinct from true or r.neighbor is distinct from 'aa_m_lo' or r.knobs is distinct from 2 then
    raise exception '오류 이름이 있으면 clean이 true가 아니어야 한다: %', r;
  end if;

  select * into r from t55 where strategy = 'TK_RULE_901_M_rule_aa_m_hi';
  if r.clean is not distinct from true or r.knobs is distinct from 0 then
    raise exception 'error 칸이 없으면 clean이 true가 아니고, 빈 조절값은 0개여야 한다: %', r;
  end if;

  select * into r from t55 where strategy = 'TK_RULE_901_OOS_US_BOWL_M_rule';
  if r.knobs is not null or r.rebal is not null or r.train is not null or r.clean is distinct from true then
    raise exception 'knobs가 객체가 아니면 null이어야 한다: %', r;
  end if;
  select * into r from t55 where strategy = 'TK_RULE_901_OOS_KR_M_rule';
  if r.knobs is not null or r.period is distinct from 'oos_kr' then
    raise exception 'knobs가 없으면 null이어야 한다: %', r;
  end if;

  select * into r from t55 where strategy = 'TK_RULE_958_OOS_P';
  if r.void is distinct from true or r.mean is not null or r.period is distinct from 'oos_mix' then
    raise exception '무효 표시가 붙은 줄은 void가 true이고 평균이 null이어야 한다: %', r;
  end if;
  select * into r from t55 where strategy = 'TK_RULE_958_OOS2_P';
  if r.void is distinct from false or r.mean is not null then
    raise exception '다시 잰 줄은 void가 false이고 평균은 보내지 않는다: %', r;
  end if;
  if exists (select 1 from t55 where strategy like '%BASKET%' or strategy like '%OOS2!_LOCK' escape '!') then
    raise exception '통합 바구니 oos_mix 줄이나 잠금 줄이 들어갔다';
  end if;
  if exists (select 1 from t55 where period <> 'oos_mix' and void is distinct from false) then
    raise exception 'oos_mix가 아닌 줄의 void는 false여야 한다';
  end if;
end $$;

drop table t55;
delete from experiments where strategy like 'TK!_RULE!_90%' escape '!' or strategy like 'TK!_RULE!_958!_%' escape '!' or strategy in ('TKXRULE_904_M_rule', 'FAKE_TK_RULE_905');
