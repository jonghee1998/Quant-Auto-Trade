-- 실험실 8차(계획 #109): 걸어가기 학습의 예측을 저장한다(실행을 나눠도 이어 받고, 집계 때 다시 학습하지 않게).
-- vals = 시드 5개의 예측값. 주 1회 시점만 저장하므로 작다(약 6만 줄).
create table if not exists lab_preds (
  round        int not null,
  exp          text not null,
  combo        text not null,
  date         date not null,
  vals         double precision[] not null,
  code_version text not null,
  data_date    text not null,
  note         text,
  at           timestamptz not null default now(),
  primary key (round, exp, combo, date)
);
