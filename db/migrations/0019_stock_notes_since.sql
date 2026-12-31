-- 종목 설명을 토요일마다 화면의 전 종목에 한 번 쓰기 위한 칸.
--   since    지금 화면 목록에 계속 있기 시작한 때(quant/snapshot.py가 요약을 저장할 때 맞춘다. 목록에서 빠지면 비움)
--   asked_at 조사한 때(글을 아직 안 썼으면 null)
--   note     글(조사했지만 뚜렷한 이유가 없으면 null)
-- 이미 저장된 글은 그대로 둔다. 되돌려도 since 칸이 남을 뿐 읽지 않는다.
alter table stock_notes add column if not exists since timestamptz;
alter table stock_notes alter column asked_at drop not null;
alter table stock_notes alter column note drop not null;
