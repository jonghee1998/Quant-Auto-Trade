-- 지표 최신 날짜 조회(lib/macroFresh.ts MACRO_FRESH_SQL)가 계열마다 마지막 기준일·창 안 점 수·평소 간격(중앙값)을
-- 맞게 내는지, 오늘 뒤 기준일을 빼는지, 한 기준일의 발표일 여러 개를 한 번만 세는지. 아래 문장은 상수와 글자 그대로 같아야 한다
-- ($1만 '2031-06-30'으로 바꿈, tests/macroFresh.test.mjs가 비교). 가짜 계열·합성 행(value 0)만 쓰고 끝에 지운다.
insert into macro_series (series, ref_date, release_date, value, source)
select 'FAKE_D', d::date, d::date, 0, 'fake' from generate_series('2031-06-01'::date, '2031-06-30'::date, interval '1 day') d;
insert into macro_series (series, ref_date, release_date, value, source) values ('FAKE_D', '2031-06-15', '2031-06-20', 0, 'fake');

insert into macro_series (series, ref_date, release_date, value, source)
select 'FAKE_W', d::date, d::date, 0, 'fake' from generate_series('2031-04-07'::date, '2031-06-23'::date, interval '7 days') d;
-- 창(400일) 밖 점: points·gap에는 안 들어간다
insert into macro_series (series, ref_date, release_date, value, source) values ('FAKE_W', '2030-01-05', '2030-01-05', 0, 'fake');

insert into macro_series (series, ref_date, release_date, value, source)
select 'FAKE_M', d::date, (d + interval '14 days')::date, 0, 'fake' from generate_series('2030-07-01'::date, '2031-06-01'::date, interval '1 month') d;

insert into macro_series (series, ref_date, release_date, value, source) values ('FAKE_ONE', '2031-03-15', '2031-03-20', 0, 'fake');

insert into macro_series (series, ref_date, release_date, value, source)
select 'FAKE_FUT', d::date, d::date, 0, 'fake' from generate_series('2031-06-01'::date, '2031-06-20'::date, interval '1 day') d;
insert into macro_series (series, ref_date, release_date, value, source) values
  ('FAKE_FUT', '2031-07-05', '2031-07-05', 0, 'fake_future'),
  ('FAKE_FUT', '2031-08-05', '2031-08-05', 0, 'fake_future');

create temp table t70_fresh as
with d as (select distinct series, ref_date from macro_series where ref_date <= '2031-06-30'::date),
  s as (select distinct on (series) series, source from macro_series where ref_date <= '2031-06-30'::date
  order by series, ref_date desc, source),
  w as (select series, ref_date - lag(ref_date) over (partition by series order by ref_date) as diff from d where ref_date >= '2031-06-30'::date - 400),
  l as (select series, max(ref_date)::text as last_ref, (count(*) filter (where ref_date >= '2031-06-30'::date - 400))::int as points from d group by series),
  g as (select series, percentile_cont(0.5) within group (order by diff::float8) as gap from w where diff is not null group by series)
  select l.series, s.source, l.last_ref, l.points, g.gap from l join s on s.series = l.series left join g on g.series = l.series order by l.series;

do $$
begin
  if (select last_ref from t70_fresh where series = 'FAKE_D') is distinct from '2031-06-30' then
    raise exception 'FAKE_D 마지막 기준일은 2031-06-30이어야 한다';
  end if;
  if (select points from t70_fresh where series = 'FAKE_D') is distinct from 30 then
    raise exception '한 기준일의 발표일 두 개는 한 번만 세야 한다(FAKE_D 점 30개)';
  end if;
  if (select gap from t70_fresh where series = 'FAKE_D') is distinct from 1 then
    raise exception 'FAKE_D 평소 간격은 1일이어야 한다(중복 발표일이 0일 간격을 만들면 안 된다)';
  end if;
  if (select last_ref from t70_fresh where series = 'FAKE_W') is distinct from '2031-06-23' then
    raise exception 'FAKE_W 마지막 기준일은 2031-06-23이어야 한다';
  end if;
  if (select points from t70_fresh where series = 'FAKE_W') is distinct from 12 then
    raise exception 'FAKE_W 창 안 점은 12개여야 한다(창 밖 2030-01-05 제외)';
  end if;
  if (select gap from t70_fresh where series = 'FAKE_W') is distinct from 7 then
    raise exception 'FAKE_W 평소 간격은 7일이어야 한다';
  end if;
  if (select last_ref from t70_fresh where series = 'FAKE_M') is distinct from '2031-06-01' then
    raise exception 'FAKE_M 마지막 기준일은 2031-06-01이어야 한다';
  end if;
  if (select points from t70_fresh where series = 'FAKE_M') is distinct from 12 then
    raise exception 'FAKE_M 창 안 점은 12개여야 한다';
  end if;
  if (select gap from t70_fresh where series = 'FAKE_M') is null
     or (select gap from t70_fresh where series = 'FAKE_M') not between 30 and 31 then
    raise exception 'FAKE_M 평소 간격은 null이 아니고 30~31일이어야 한다';
  end if;
  if (select points from t70_fresh where series = 'FAKE_ONE') is distinct from 1
     or (select gap from t70_fresh where series = 'FAKE_ONE') is not null then
    raise exception 'FAKE_ONE은 점 1개·간격 null이어야 한다';
  end if;
  if (select last_ref from t70_fresh where series = 'FAKE_FUT') is distinct from '2031-06-20' then
    raise exception '오늘 뒤 기준일(2031-07-05 등)은 마지막 기준일에서 빠져야 한다';
  end if;
  if (select source from t70_fresh where series = 'FAKE_FUT') is distinct from 'fake' then
    raise exception '오늘 뒤 행의 source를 쓰면 안 된다';
  end if;
  if (select points from t70_fresh where series = 'FAKE_FUT') is distinct from 20
     or (select gap from t70_fresh where series = 'FAKE_FUT') is distinct from 1 then
    raise exception '오늘 뒤 기준일은 점 수·간격에서도 빠져야 한다';
  end if;
  if (select count(*) from t70_fresh where series like 'FAKE\_%') <> 5 then
    raise exception 'FAKE_ 계열마다 한 행이어야 한다';
  end if;
end $$;

drop table t70_fresh;
delete from macro_series where series in ('FAKE_D', 'FAKE_W', 'FAKE_M', 'FAKE_ONE', 'FAKE_FUT');
