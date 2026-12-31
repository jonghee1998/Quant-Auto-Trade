-- 종목 설명(AI가 쓴 "왜 올랐나" 글)을 날짜 줄(daily_brief.payload.ai.why)이 아니라 종목마다 한 줄로 따로 둔다.
-- 새 날짜 줄이 생기거나 AI가 쉬어도 이미 쓴 글이 쓴 날짜와 함께 계속 보이게 하려는 것이다.
--   key      'KR:TEST01' 꼴(시장:코드)
--   asked_at 글을 쓴 때
--   note     글 하나(옛 ai.why의 한 칸과 같은 모양)
-- 옛 글 옮기기: 이 표에 글이 하나도 없을 때만, ai.why에 글이 있는 가장 늦은 날짜 줄의 글을 모두 옮긴다.
--   asked_at은 그 줄의 ai.generatedAt(없거나 못 읽으면 그 줄 날짜의 한국 0시).
--   옮긴 수가 원래 수와 다르면 옮긴 것을 모두 되돌리고 경고만 남긴다(수집은 멈추지 않고, 표가 비어 있으니 다음 수집에서 다시 옮긴다).
-- 옛 daily_brief 줄은 고치지 않는다. 로그는 공개이므로 개수만 쓴다.
create table if not exists stock_notes (
  key       text primary key,
  asked_at  timestamptz not null,
  note      jsonb not null
);

do $$
declare
  src_day  date;
  src_ai   jsonb;
  before_n int;
  after_n  int;
  written  timestamptz;
begin
  -- 겹쳐 돌아도 뒤 실행은 앞 실행이 옮긴 글을 보고 끝나게, 표를 잠근 뒤에 비었는지 본다
  lock table stock_notes in exclusive mode;
  if exists (select 1 from stock_notes) then
    return;
  end if;

  select b.date, b.payload -> 'ai' into src_day, src_ai
    from daily_brief b
   where jsonb_typeof(b.payload -> 'ai' -> 'why') = 'object'
     and exists (select 1 from jsonb_each(b.payload -> 'ai' -> 'why') e where jsonb_typeof(e.value) = 'object')
   order by b.date desc
   limit 1;
  if src_day is null then
    return;  -- 옮길 글이 없음(새 DB·시험 DB)
  end if;

  select count(*) into before_n from jsonb_each(src_ai -> 'why') e where jsonb_typeof(e.value) = 'object';

  begin
    if jsonb_typeof(src_ai -> 'generatedAt') = 'string' then
      written := (src_ai ->> 'generatedAt')::timestamptz;
    end if;
  exception when others then
    written := null;
  end;
  written := coalesce(written, src_day::timestamp at time zone 'Asia/Seoul');

  insert into stock_notes (key, asked_at, note)
  select e.key, written, e.value from jsonb_each(src_ai -> 'why') e where jsonb_typeof(e.value) = 'object';

  select count(*) into after_n from stock_notes;
  raise notice '옛 글 옮기기: 앞 %개, 뒤 %개', before_n, after_n;
  if before_n <> after_n then
    delete from stock_notes;  -- 표가 비어 있던 때의 옮긴 글만 있으므로 모두 되돌린다
    raise warning '옛 글 옮기기: 개수가 달라 모두 되돌림(앞 %개, 뒤 %개)', before_n, after_n;
  end if;
end $$;
