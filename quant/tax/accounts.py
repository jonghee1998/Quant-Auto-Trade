"""계좌 종류별 S&P 500 세후 비교(판정 #252 6번, 계산만 — 예측 없음, 시도 0). 주문 코드 없음.

같은 S&P 500 수익(연 r, 그중 분배·배당 d)을 네 가지 그릇에 담았을 때 끝에 손에 쥐는 돈을 비교한다.
- 해외 직접(미국 상장 ETF): 배당은 미국 원천 15% 떼고 재투자, 매매차익은 판 해에 22%(연 250만 원 공제). '매년 250만 원 실현' 판도 있다.
- 국내 상장 S&P ETF 일반 계좌: 분배금 15.4%(해마다), 매매차익은 판 해에 15.4% 배당소득. 그해 금융소득이 2,000만 원을 넘으면 넘는 몫은 종합과세(한계세율 m)로 본다(근사).
- ISA(중개형, 국내 상장 ETF): 계좌 안 과세 없음, 만기(cycle년)에 순이익 중 비과세 한도(일반 200만·서민형 400만) 넘는 몫 9.9%. 납입 연 2,000만·총 1억.
  만기 돈은 새 ISA에 다시 넣고(한도 안), 넘치는 돈은 일반 계좌로 간다고 본다.
- 연금저축(국내 상장 ETF): 납입 연 600만 원까지 세액공제(13.2% 또는 16.5%) — 공제받은 돈은 일반 계좌에 넣는다고 본다. 계좌 안 과세이연, 연금으로 받을 때 연금소득세(기본 5.5%).
  55세 전에 빼면 기타소득세 16.5%. 연금계좌 외국납부세액 처리 변경(2026-07~)은 넣지 않았다(분배 몫에만 작은 영향).
세율·한도는 2026년 중반 기준(지방세 포함). 2026년 세제개편안(ISA 한도 확대·가입기간 제한, 생산적금융 ISA)은 국회 통과 전이라 넣지 않았다 — 바뀌면 숫자를 바꿔 다시 낸다.
세법 해석이 아니라 단순 모형이다. 실제 결정 전에는 세무 전문가에게 확인한다.
"""
from __future__ import annotations

from dataclasses import dataclass

US_WHT, OVS_GAIN, OVS_FREE = 0.15, 0.22, 2_500_000
DIV_TAX, FIN_LIMIT = 0.154, 20_000_000
ISA_LIMIT_Y, ISA_LIMIT_T, ISA_FREE, ISA_FREE_LOW, ISA_RATE = 20_000_000, 100_000_000, 2_000_000, 4_000_000, 0.099
PEN_LIMIT, PEN_TAX, PEN_EARLY = 6_000_000, 0.055, 0.165


@dataclass
class Plan:
    yearly: float = 6_000_000           # 해마다 넣는 돈(원)
    years: int = 20                     # 넣는 해 수 = 들고 있는 해 수(끝에 다 판다)
    r: float = 0.10                     # S&P 원화 연 총수익(분배 포함, 세전)
    d: float = 0.013                    # 그중 분배·배당
    fee: float = 0.0005                 # 연 보수(국내 ETF·해외 ETF 비슷하게)
    marginal: float = 0.385             # 종합과세 때 한계세율(지방세 포함, 근사)
    credit: float = 0.132               # 연금저축 세액공제율(총급여 5,500만 초과 13.2%, 이하 16.5%)
    low_income_isa: bool = False        # 서민형 ISA
    isa_cycle: int = 5                  # ISA 만기 주기(년)
    pension_tax: float = PEN_TAX        # 연금 수령 때 세율(나이에 따라 3.3~5.5%)
    sell_years: int = 5                 # 끝에 몇 해에 나눠 파나(해외 직접·일반 계좌 똑같이). 해마다 이익을 같은 몫으로 실현한다고 본다(그 사이 수익은 무시)


def _grow(v: float, p: Plan, div_tax: float) -> tuple[float, float]:
    """한 해: 가격 상승(r − d)과 분배(d, 세금 떼고 재투자), 보수. → (새 평가액, 그해 분배 세전 금액)."""
    div = v * p.d
    return v * (1 + p.r - p.d - p.fee) + div * (1 - div_tax), div


def overseas(p: Plan, harvest: bool = False) -> dict:
    """해외 직접. harvest면 해마다 연말에 이익 250만 원만큼 팔았다 다시 사서 취득가를 올린다(세금 0, 매매 비용은 무시할 만큼 작다고 본다)."""
    v = basis = 0.0
    for _ in range(p.years):
        v += p.yearly
        basis += p.yearly
        v, _div = _grow(v, p, US_WHT)
        basis += _div * (1 - US_WHT)                   # 재투자한 배당은 취득가
        if harvest and v - basis > 0:
            basis += min(OVS_FREE, v - basis)
    gain = max(v - basis, 0.0)
    k = max(p.sell_years, 1)
    tax = k * OVS_GAIN * max(gain / k - OVS_FREE, 0.0)              # 해마다 250만 원 공제
    return {"끝 평가액": v, "세금(끝)": tax, "손에 쥠": v - tax}


def domestic_general(p: Plan, v0: float = 0.0, basis0: float = 0.0, extra_yearly: list | None = None, spread: bool = True) -> dict:
    """국내 상장 S&P ETF 일반 계좌. extra_yearly[t]: 그해 더 넣는 돈(공제 환급·ISA 넘친 돈 등).
    spread: 끝에 sell_years해에 나눠 판다(해마다 이익 ÷ sell_years가 금융소득 — 2,000만 원 넘는 몫은 종합과세 근사). 아니면 한 해에 다 판다."""
    v, basis = v0, basis0
    for t in range(p.years):
        add = p.yearly + ((extra_yearly or [0.0] * p.years)[t] if extra_yearly is not None else 0.0)
        v += add
        basis += add
        div = v * p.d
        v = v * (1 + p.r - p.d - p.fee) + div * (1 - DIV_TAX)
        basis += div * (1 - DIV_TAX)
    gain = max(v - basis, 0.0)
    k = max(p.sell_years, 1) if spread else 1
    tax = k * fin_tax(gain / k, p)
    return {"끝 평가액": v, "세금(끝)": tax, "손에 쥠": v - tax}


def fin_tax(income: float, p: Plan) -> float:
    """그해 금융소득 세금(근사): 2,000만 원까지 15.4%, 넘는 몫은 한계세율."""
    return DIV_TAX * min(income, FIN_LIMIT) + p.marginal * max(income - FIN_LIMIT, 0.0)


def isa(p: Plan) -> dict:
    """ISA에 해마다 min(넣을 돈, 연 한도, 남은 총한도)만큼, 나머지는 일반 계좌. cycle년마다 만기 정산 뒤 새 ISA에 다시 넣는다(한도 안)."""
    free = ISA_FREE_LOW if p.low_income_isa else ISA_FREE
    v = basis = 0.0
    used = 0.0
    spill = [0.0] * p.years
    tax_paid = 0.0
    for t in range(p.years):
        put = min(p.yearly, ISA_LIMIT_Y, ISA_LIMIT_T - used)
        spill[t] += p.yearly - put
        v += put
        basis += put
        used += put
        v *= 1 + p.r - p.fee                            # 계좌 안: 분배도 세금 없이 재투자
        last = t == p.years - 1
        if (t + 1) % p.isa_cycle == 0 or last:
            gain = max(v - basis, 0.0)
            tax = ISA_RATE * max(gain - free, 0.0)
            tax_paid += tax
            v -= tax
            if not last:                                # 새 ISA: 첫해 한도만큼 옮기고 나머지는 일반 계좌로
                move = min(v, ISA_LIMIT_Y)
                spill[t + 1] += v - move
                v, basis, used = move, move, move
    g = domestic_general(Plan(**{**p.__dict__, "yearly": 0.0}), extra_yearly=spill)
    return {"ISA 손에 쥠": v, "일반 계좌로 넘친 몫 손에 쥠": g["손에 쥠"], "세금(ISA 합)": tax_paid, "손에 쥠": v + g["손에 쥠"]}


def pension(p: Plan, before_55: bool = False) -> dict:
    """연금저축에 연 600만 원까지(공제), 나머지와 공제 환급은 일반 계좌. 끝에 연금으로 받는다(before_55면 기타소득세 16.5%)."""
    v = 0.0
    put = min(p.yearly, PEN_LIMIT)
    for _ in range(p.years):
        v += put
        v *= 1 + p.r - p.fee
    t = PEN_EARLY if before_55 else p.pension_tax
    g = domestic_general(Plan(**{**p.__dict__, "yearly": p.yearly - put}), extra_yearly=[put * p.credit] * p.years)
    return {"연금 손에 쥠": v * (1 - t), "일반 계좌(나머지+공제 환급) 손에 쥠": g["손에 쥠"], "손에 쥠": v * (1 - t) + g["손에 쥠"],
            "주의": "연금 수령은 55세 이후·연 1,500만 원 이하 분리과세 가정. 한 번에 다 받는 숫자는 근사."}


def compare(p: Plan) -> dict:
    put = p.yearly * p.years
    rows = {"해외 직접": overseas(p), "해외 직접 + 매년 250만 원 실현": overseas(p, harvest=True),
            "국내 상장 ETF 일반 계좌": domestic_general(p),
            "ISA(+넘친 몫 일반 계좌)": isa(p),
            "연금저축(+공제 환급·나머지 일반 계좌)": pension(p)}
    no_tax = 0.0
    for _ in range(p.years):
        no_tax = (no_tax + p.yearly) * (1 + p.r - p.fee)
    return {"넣은 돈": put, "세금 없을 때": no_tax, **{k: {**v, "세후 연수익(근사)": _irr(p, v["손에 쥠"])} for k, v in rows.items()}}


def _irr(p: Plan, final: float) -> float:
    """해마다 같은 돈을 넣어 final이 되는 연수익(이분법)."""
    lo, hi = -0.5, 1.0
    for _ in range(100):
        mid = (lo + hi) / 2
        v = 0.0
        for _ in range(p.years):
            v = (v + p.yearly) * (1 + mid)
        lo, hi = (mid, hi) if v < final else (lo, mid)
    return (lo + hi) / 2
