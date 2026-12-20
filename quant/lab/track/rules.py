"""새 기준 4개 트랙 공통 틀의 상수 한 곳(사람 결정 2026-12-19~20, docs/LAB.md 규칙 8).

세율·공제는 household.TAX를 그대로 쓴다(여기서 다시 적지 않음). 값은 모두 사람 확인 필요.
"""
from __future__ import annotations

from quant.lab.household import TAX, Costs5  # noqa: F401  (세율·공제·기본 비용을 그대로 가져다 쓴다)

CAPITAL = 10_000_000.0          # (1) 구간마다 새로 시작하는 투자금(원)
WINDOW_YEARS = 3                # (1) 구간 길이(년)
TRADING_DAYS = 252              # 연 보수 차이를 날마다로 나눌 때
REBAL = ("M", "Q")              # (4) M 매달·Q 3·6·9·12월 마지막 거래일에 결정
QUARTER_MONTHS = (3, 6, 9, 12)
STOCK_CAP = 0.5                 # (5) 주식 묶음 비중 상한
BUFFER = 1.5                    # (7) 이미 든 것은 자기 묶음 순위가 ceil(1.5 × 칸 수) 안이면 유지
STOP_REL = -0.10                # (8) (자산 수익 − 같은 기간 SPX 수익) < −10%p 이면 손절
KR_SELL_TAX = 0.0020            # (10) 한국 주식 매도 거래세(사람 확인 필요)
FEE_GAP = 0.0020                # (10) SPX가 아닌 그릇·ETF 몫의 연 보수 차이(21차 FEE와 같음)

SPX = "SPX"                     # (6) 방어 자산 이름
# (2) 기준 'SPX' 자료: 둘 다 배당이 이미 재투자된 총수익
SPX_SOURCE = {
    "disc": "french_us_market",       # 탐색: 켄 프렌치 미국 시장(Mkt−RF + RF) — round21의 U와 같음
    "confirm_bowl": "french_us_market",  # 확인의 그릇 판
    "confirm_etf": "SPY",             # 확인의 ETF 판: DB prices_daily SPY 수정 종가
}
FX_SERIES = "DEXKOUS"           # (11) 원/달러(DB macro_series)

LAST = "2025-06-30"             # (13) 이 날까지만 쓴다(round21.LAST와 같음)
SEALED_FROM = "2025-07-01"      # 봉인 구간 시작 — 읽자마자 버린다
DISC_END = "1999-12-31"         # 탐색 구간은 이 날 안에 끝난다
DISC_LAST_START_YEAR = 1997     # 탐색 마지막 시작 해
US_CONFIRM_FIRST_YEAR = 2000    # 미국 확인 첫 시작 해
US_CONFIRM_LAST_START_YEAR = 2022
KR_CONFIRM_FIRST_YEAR = 2002    # 한국 자료가 2001-06부터
KR_DATA_FROM = "2001-06"

EXEC_LAG_DAYS = 1               # (3) 결정은 그날 종가, 체결은 다음 거래일 종가
