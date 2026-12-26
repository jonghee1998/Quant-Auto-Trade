"""새 기준 4개 트랙 공통 상수(사람 결정 2026-12-19~20). 숫자는 docs/LAB.md 규칙 8과 같아야 한다(tests/test_track_book.py가 확인).

세율·공제는 household.TAX 값을 그대로 쓴다(해외 상장 22%·연 250만 공제·배당 15%, 국내 상장 15.4%).
"""
from __future__ import annotations

import pandas as pd

from quant.lab.household import TAX  # noqa: F401  (재노출: 세율은 여기서 새로 정하지 않는다)

CAPITAL = 10_000_000.0          # 구간마다 새로 시작하는 투자금(원)
WINDOW_YEARS = 3                # 구간 길이(년): 1월 첫 거래일 시작 → 3년 뒤 12월 마지막 거래일 끝
REBAL = ("M", "Q")              # 교체 주기: 매달·분기(3·6·9·12월) 마지막 거래일에 결정
REBAL_MONTHS = {"M": tuple(range(1, 13)), "Q": (3, 6, 9, 12)}
STOCK_CAP = 0.5                 # 주식 묶음 비중 상한(둘 다 있을 때)
BUFFER = 1.5                    # 교체 완충: 자기 묶음 순위가 ceil(BUFFER × 칸 수) 안이면 유지
STOP_REL = -0.10                # 손절: (자산 수익 − 같은 기간 SPX 수익) < -10%p
KR_SELL_TAX = 0.0020            # 한국 주식 매도 거래세(사람 확인 필요)
FEE_GAP = 0.0020                # SPX가 아닌 그릇·ETF의 보수 차이(연, 21차 FEE와 같음)
TRADING_DAYS = 252              # FEE_GAP을 일 수익에서 빼기 위한 연 거래일 수
SPX = "SPX"

# 방어 자산 SPX 자료(둘 다 배당이 이미 재투자된 총수익)
SPX_SOURCE = {
    "bowl": "켄 프렌치 미국 시장(Mkt-RF + RF, 가치가중 미국 전체 시장; round21의 U와 같음) — 탐색·확인 그릇 판",
    "etf": "DB prices_daily SPY 수정 종가 — 확인 ETF 판",
    "total_return": True,
}

MKT_FILE = "F-F_Research_Data_Factors_daily"   # SPX 그릇 판의 켄 프렌치 파일(Mkt-RF + RF)
SHILLER_NAME = "ie_data"                       # 실러 표(R2 longrun/ie_data) — 배당수익률 D/P
FX_SERIES = "DEXKOUS"                          # 원/달러(DB macro_series)
MAX_KNOBS = 3                                  # 조절값 상한(4개 이상 스펙은 거부)
LAST = pd.Timestamp("2025-06-30")   # 이 날 뒤 자료는 봉인(읽자마자 버림)
DISC_END = pd.Timestamp("1999-12-31")
DISC_LAST_START_YEAR = 1997         # 탐색: 1999-12-31 안에 끝나는 마지막 시작 해
US_CONFIRM_FIRST_YEAR = 2000        # 미국 확인: 2000년 이후 시작
US_CONFIRM_LAST_START_YEAR = 2022   # 2025-06-30 안에 끝나는 마지막 시작 해
KR_CONFIRM_FIRST_YEAR = 2002        # 한국 확인: 한국 자료가 2001-06부터라 2002년 이후 시작
MIX_FIRST_YEAR = 2003               # 통합 바구니 판(#701) 확인: 시작 해 2003~2022(1년씩 20개), 한국 후보는 자료가 생긴 날부터

# 자산 종류 → 세금 종류
KINDS = ("spx", "bowl", "us_stock", "us_etf", "kr_foreign_etf", "kr_etf", "kr_stock")
TAX_CLASS = {
    "spx": "foreign", "bowl": "foreign", "us_stock": "foreign", "us_etf": "foreign",   # ① 해외 상장
    "kr_foreign_etf": "domestic_etf",                                                  # ② 국내 상장 해외 ETF
    "kr_etf": "kr_free", "kr_stock": "kr_free",                                        # ③ 국내 주식·국내 주식형 ETF
}
KRW_KINDS = frozenset({"kr_foreign_etf", "kr_etf", "kr_stock"})      # 원화로 사고파는 자산
KR_SELL_KINDS = frozenset({"kr_stock"})                              # 거래세는 한국 주식만
KR_LAG_KINDS = frozenset({"kr_etf", "kr_stock"})                     # 미국을 팔아 이것을 살 때 매수를 하루 늦춘다(통합 판, kr_buy_lag=1)
KR_MARKET_KINDS = frozenset({"kr_etf", "kr_stock", "kr_foreign_etf"})  # 한국 시장에서 거래하는 자산(이 사이 갈아타기는 늦추지 않는다)
FEE_GAP_KINDS = frozenset({"bowl", "us_etf", "kr_foreign_etf", "kr_etf"})  # 보수 차이는 SPX가 아닌 그릇·ETF
SLEEVE_OF_KIND = {"bowl": "etf", "us_etf": "etf", "kr_foreign_etf": "etf", "kr_etf": "etf",
                  "us_stock": "stock", "kr_stock": "stock"}          # 묶음: ETF(그릇 포함) / 주식
