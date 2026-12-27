-- 기준가 = 종가 − 전일 대비, 한국 주식·ETF만(모르면 null). 한국 수정계수를 다시 계산할 때 쓴다(quant/ingest/store.py refresh_kr_adj).
alter table prices_daily add column if not exists base_price double precision;
