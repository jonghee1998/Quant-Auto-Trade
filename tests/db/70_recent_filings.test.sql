-- 종목 상세 최근 공시 조회(lib/filingsView.ts RECENT_FILINGS_SQL·FILINGS_COVERED_SQL)가 창 밖·다른 시장을 빼고 최신순·10건이며
-- filed_at을 세션 시간대와 무관하게 'YYYY-MM-DDTHH24:MI:SSZ' 한 형식으로 내는지, 수집 완료 기록 판정이 맞는지.
-- 아래 두 문장은 상수와 글자 그대로 같아야 한다($1~$4만 값으로 바꿈, '--' 주석 줄 제외, tests/filings.test.mjs가 비교).
-- 가짜 종목·가짜 접수번호·가짜 source만 쓰고 끝에 지운다(실제 source 이름은 넣지 않는다 — 상황판 필수 소스 판정에 섞이지 않게).
insert into filings (receipt_no, market, code, kind, title, filed_at, source)
select '203001' || lpad(d::text, 2, '0') || '000001', 'KR', 'TEST01', '주요사항', '가짜종목A 주요사항보고서',
       ('2030-01-' || lpad(d::text, 2, '0') || 'T14:59:59Z')::timestamptz, 'FAKE_FILINGS_SRC'
from generate_series(2, 12) as d;
insert into filings (receipt_no, market, code, kind, title, filed_at, source) values
  ('20291231000001', 'KR', 'TEST01', '정기', '가짜종목A 사업보고서', '2029-12-31T14:59:59Z', 'FAKE_FILINGS_SRC'),
  ('0000000000-30-000001', 'US', 'TEST01', '8-K', '8-K 가짜 보고서', '2030-01-20T04:59:59Z', 'FAKE_FILINGS_SRC');

insert into ingest_runs (source, dataset, started_at, finished_at, rows, status) values
  ('FAKE_FILINGS_SRC', 'filings', '2030-01-05T00:00:00Z', '2030-01-05T00:01:00Z', 1, 'success'),
  ('FAKE_FILINGS_SRC2', 'filings', '2030-01-05T00:00:00Z', '2030-01-05T00:01:00Z', null, 'running'),
  ('FAKE_FILINGS_SRC2', 'filings', '2030-01-06T00:00:00Z', '2030-01-06T00:01:00Z', 0, 'failed'),
  ('FAKE_FILINGS_SRC2', 'filings', '2029-12-01T00:00:00Z', '2029-12-01T00:01:00Z', 1, 'success');

create temp table t70_utc as
select row_number() over () as rn, q.* from (
select receipt_no, market, code, kind, title,
  to_char(filed_at at time zone 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"') as filed_at
  from filings
  where market = 'KR' and code = 'TEST01' and filed_at >= '2030-01-01T00:00:00Z'::timestamptz
  order by filed_at desc, receipt_no desc
  limit 10
) as q;

create temp table t70_cov as
select 'FAKE_FILINGS_SRC' as src, (
select exists(select 1 from ingest_runs
  where source = 'FAKE_FILINGS_SRC' and dataset = 'filings' and status in ('success', 'partial')
  and finished_at >= '2030-01-01T00:00:00Z'::timestamptz) as covered
) as covered;
insert into t70_cov
select 'FAKE_FILINGS_SRC2', (select exists(select 1 from ingest_runs
  where source = 'FAKE_FILINGS_SRC2' and dataset = 'filings' and status in ('success', 'partial')
  and finished_at >= '2030-01-01T00:00:00Z'::timestamptz));

-- 세션 시간대를 바꿔도 filed_at 글자가 같아야 한다
set time zone 'Asia/Seoul';
create temp table t70_seoul as
select row_number() over () as rn, q.* from (
select receipt_no, market, code, kind, title,
  to_char(filed_at at time zone 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"') as filed_at
  from filings
  where market = 'KR' and code = 'TEST01' and filed_at >= '2030-01-01T00:00:00Z'::timestamptz
  order by filed_at desc, receipt_no desc
  limit 10
) as q;
reset time zone;

do $$
begin
  if (select count(*) from t70_utc) <> 10 then
    raise exception 'limit 10을 지켜야 한다: %', (select count(*) from t70_utc);
  end if;
  if exists (select 1 from t70_utc where market <> 'KR' or receipt_no = '0000000000-30-000001') then
    raise exception '다른 시장(US) 줄이 들어갔다';
  end if;
  if exists (select 1 from t70_utc where receipt_no = '20291231000001') then
    raise exception '창(2030-01-01) 밖 줄이 들어갔다';
  end if;
  if (select receipt_no from t70_utc where rn = 1) is distinct from '20300112000001'
     or (select receipt_no from t70_utc where rn = 10) is distinct from '20300103000001' then
    raise exception '최신순(filed_at desc)이어야 하고 가장 오래된 창 안 줄(2030-01-02)이 limit로 빠져야 한다';
  end if;
  if exists (select 1 from t70_utc a join t70_utc b on b.rn = a.rn + 1 where a.filed_at < b.filed_at) then
    raise exception '최신순이 아니다';
  end if;
  if (select filed_at from t70_utc where receipt_no = '20300110000001') is distinct from '2030-01-10T14:59:59Z' then
    raise exception 'filed_at 형식이 다르다: %', (select filed_at from t70_utc where receipt_no = '20300110000001');
  end if;
  if (select filed_at from t70_seoul where receipt_no = '20300110000001') is distinct from '2030-01-10T14:59:59Z' then
    raise exception '세션 시간대(Asia/Seoul)에서 filed_at 형식이 바뀌었다: %', (select filed_at from t70_seoul where receipt_no = '20300110000001');
  end if;
  if exists (select 1 from t70_utc u full join t70_seoul s on s.rn = u.rn
             where u.receipt_no is distinct from s.receipt_no or u.filed_at is distinct from s.filed_at) then
    raise exception '세션 시간대에 따라 결과가 달라졌다';
  end if;
  if (select covered from t70_cov where src = 'FAKE_FILINGS_SRC') is distinct from true then
    raise exception '창 안 success 기록이 있으면 covered = true여야 한다';
  end if;
  if (select covered from t70_cov where src = 'FAKE_FILINGS_SRC2') is distinct from false then
    raise exception 'running·failed·창 밖 success만 있으면 covered = false여야 한다';
  end if;
end $$;

drop table t70_utc;
drop table t70_seoul;
drop table t70_cov;
delete from filings where receipt_no in ('20291231000001', '0000000000-30-000001') or receipt_no like '203001__000001' and code = 'TEST01';
delete from ingest_runs where source in ('FAKE_FILINGS_SRC', 'FAKE_FILINGS_SRC2');
reset time zone;
