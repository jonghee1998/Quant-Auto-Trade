-- 0010_market_events.sql: 표·기본값·상태 제약·(날짜, 묶음) 한 줄. 가짜 값만 쓴다.
do $$
begin
  if to_regclass('public.market_events') is null then raise exception 'missing table market_events'; end if;
  insert into market_events (date, grp, qids, status, title, what, why, sources, last_try)
  values (date '2020-01-02', 'us', '{spx}', 'found', '가짜 사건', '가짜 설명', '가짜 이유',
          '[{"outlet":"가짜일보","date":"2020-01-02","title":"가짜 기사","url":"https://example.com/a"}]', date '2020-01-03');
  insert into market_events (date, grp, status) values (date '2020-01-02', 'kr', 'none');
  if (select tries from market_events where date = '2020-01-02' and grp = 'kr') <> 1 then raise exception 'tries 기본값이 1이 아니다'; end if;
  if (select sources from market_events where grp = 'kr' and date = '2020-01-02') <> '[]'::jsonb then raise exception 'sources 기본값'; end if;
  begin
    insert into market_events (date, grp, status) values (date '2020-01-02', 'us', 'none');
    raise exception '같은 날짜·묶음 두 줄이 들어갔다';
  exception when unique_violation then null;
  end;
  begin
    insert into market_events (date, grp, status) values (date '2020-01-03', 'us', 'maybe');
    raise exception '모르는 상태가 들어갔다';
  exception when check_violation then null;
  end;
end $$;
delete from market_events where date in ('2020-01-02', '2020-01-03');
