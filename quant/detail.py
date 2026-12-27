"""종목·지표 상세 화면용 값(매일 스냅샷 뒤). item_detail 테이블에 키별 최신 한 줄씩.

키: 'US:XLK', 'KR:005930', 'W:EWJ'(나라 ETF), 'Q:vix'(홈 지표).
홈 payload를 가볍게 두려고 차트·통계는 여기 따로 둔다(상세 화면이 한 줄만 읽음).
"""
from __future__ import annotations

import json
from datetime import date

import numpy as np
import pandas as pd

from . import events as EV


def _f(x, nd: int = 2) -> float | None:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return None if not np.isfinite(v) else round(v, nd)


def weekly_chart(s: pd.Series, days: int = 365) -> list[list]:
    """최근 days일을 주 단위(금요일 종가)로. [날짜, 값]."""
    s = s.dropna()
    if s.empty:
        return []
    s = s[s.index >= s.index[-1] - pd.Timedelta(days=days)]
    w = s.resample("W-FRI").last().dropna()
    pts = [[d.strftime("%Y-%m-%d"), _f(v, 4)] for d, v in w.items()]
    if pts:  # 마지막 주는 아직 금요일이 안 왔을 수 있다 → 실제 마지막 날짜로(미래 날짜 표시 금지)
        pts[-1] = [s.index[-1].strftime("%Y-%m-%d"), _f(s.iloc[-1], 4)]
    return pts


def price_stats(s: pd.Series, bench: pd.Series | None = None) -> dict:
    """최근 1년(252거래일): 변동성(연환산 %), 최대 낙폭(%), 52주 최고·최저·위치(%), 200일선 대비(%), 베타."""
    s = s.dropna()
    y = s.iloc[-252:]
    out: dict = {"days": int(len(y))}
    if len(y) < 20:
        return out
    r = y.pct_change().dropna()
    hi, lo, last = y.max(), y.min(), y.iloc[-1]
    out.update({
        "vol": _f(r.std() * np.sqrt(252) * 100, 1),
        "mdd": _f((y / y.cummax() - 1).min() * 100, 1),
        "high": _f(hi), "low": _f(lo),
        "pos": _f((last - lo) / (hi - lo) * 100, 0) if hi > lo else None,
        "ma200": _f((last / s.iloc[-200:].mean() - 1) * 100, 1) if len(s) >= 200 else None,
    })
    if bench is not None:
        rb = bench.dropna().pct_change()
        both = pd.concat([r, rb], axis=1, join="inner").dropna()
        if len(both) >= 60 and both.iloc[:, 1].var() > 0:
            out["beta"] = _f(both.iloc[:, 0].cov(both.iloc[:, 1]) / both.iloc[:, 1].var(), 2)
    return out


def level_stats(s: pd.Series) -> dict:
    """지표(VIX·환율 등): 1년 중 위치, 10년 평균·최고·최저."""
    s = s.dropna()
    if s.empty:
        return {}
    last = s.iloc[-1]
    y1 = s[s.index >= s.index[-1] - pd.Timedelta(days=365)]
    y10 = s[s.index >= s.index[-1] - pd.Timedelta(days=3652)]
    hi, lo = y1.max(), y1.min()
    return {"pos": _f((last - lo) / (hi - lo) * 100, 0) if hi > lo else None, "high1": _f(hi), "low1": _f(lo),
            "avg10": _f(y10.mean()), "max10": _f(y10.max()), "min10": _f(y10.min()),
            "years": _f((y10.index[-1] - y10.index[0]).days / 365.25, 1)}


def fundamentals_view(rows: pd.DataFrame, price: float | None) -> dict:
    """미국 SEC 재무 → 분기 매출·순이익(최근 8분기, 전년 같은 분기 대비), PER(최근 연간 EPS), PBR.
    rows: concept, period_start, period_end, value, filed_date. 같은 기간은 가장 늦게 접수된 값(정정 반영)."""
    if rows.empty:
        return {}
    rows = rows.copy()
    for c in ("period_start", "period_end", "filed_date"):
        rows[c] = pd.to_datetime(rows[c])
    rows["len"] = (rows["period_end"] - rows["period_start"]).dt.days
    rows = rows.sort_values("filed_date").drop_duplicates(["concept", "period_start", "period_end"], keep="last")
    rows["_calc"] = 0  # 1 = 연간−9개월로 계산한 줄
    # 4분기는 연간 보고서에만 있다 → 1년 − 같은 해 시작의 9개월 누적. 접수일은 연간 보고서 날짜(그 전엔 몰랐다)
    annual = rows[rows["len"].between(350, 380)]
    nine = rows[rows["len"].between(260, 280)]
    q4 = annual.merge(nine, on=["concept", "period_start"], suffixes=("", "_9"))
    if len(q4):
        q4 = q4.assign(period_start=q4["period_end_9"] + pd.Timedelta(days=1), value=q4["value"] - q4["value_9"])
        q4 = q4.assign(len=(q4["period_end"] - q4["period_start"]).dt.days, _calc=1)[rows.columns]
        rows = pd.concat([rows, q4[q4["len"].between(80, 100)]], ignore_index=True)
        rows = rows.drop_duplicates(["concept", "period_start", "period_end"], keep="first")
    # 끝 날짜가 같은 분기 줄은 하나만: 접수일이 늦은 줄, 같으면 직접 보고한 줄
    isq = rows["len"].between(80, 100)
    qrows = rows[isq].sort_values(["filed_date", "_calc"], ascending=[True, False], kind="stable")
    qrows = qrows.drop_duplicates(["concept", "period_end"], keep="last")
    rows = pd.concat([rows[~isq], qrows], ignore_index=True)

    def quarters(concept: str) -> pd.Series:
        q = rows[(rows["concept"] == concept) & rows["len"].between(80, 100)]
        out = q.set_index("period_end")["value"].sort_index()
        out.index = pd.DatetimeIndex(out.index)
        return out

    out: dict = {"quarters": []}
    rev, ni, op = quarters("revenue"), quarters("net_income"), quarters("op_income")
    ends = sorted(set(rev.index) | set(ni.index) | set(op.index))  # 매출이 없는 회사도 이익 분기는 보인다
    for d in ends[-8:]:
        yoy = None
        if d in rev.index:
            prev = rev[(rev.index >= d - pd.Timedelta(days=380)) & (rev.index <= d - pd.Timedelta(days=350))]
            if len(prev) and prev.iloc[-1] > 0:
                yoy = _f((rev[d] / prev.iloc[-1] - 1) * 100, 1)
        out["quarters"].append({
            "end": d.strftime("%Y-%m-%d"), "revenue": _f(rev.get(d), 0), "netIncome": _f(ni.get(d), 0), "opIncome": _f(op.get(d), 0),
            "revYoY": yoy})
    eq = rows[rows["concept"] == "equity"].sort_values("period_end")
    sh = rows[rows["concept"] == "shares"].sort_values("period_end")
    mcap = price * sh["value"].iloc[-1] if price and len(sh) and sh["value"].iloc[-1] > 0 else None
    last4 = ni.iloc[-4:]
    four = len(last4) == 4 and (last4.index[-1] - last4.index[0]).days <= 300
    if mcap and four and last4.sum() > 0:
        out["per"] = _f(mcap / last4.sum(), 1)  # 시가총액 ÷ 최근 4분기 순이익
        out["perBasis"] = "최근 4분기 이익 기준"
    elif four and last4.sum() <= 0:  # 최근 4분기 적자(0 이하): 예전 연간 흑자 EPS로 넘어가지 않는다
        out["per"] = None
        out["perBasis"] = "최근 4분기 적자"
    else:
        eps = rows[(rows["concept"] == "eps_diluted") & rows["len"].between(350, 380)].sort_values("period_end")
        if price and len(eps) and eps["value"].iloc[-1] > 0:
            out["per"] = _f(price / eps["value"].iloc[-1], 1)
            out["perBasis"] = f"{eps['period_end'].iloc[-1].strftime('%Y')} 연간 이익 기준"
    if mcap and len(eq) and eq["value"].iloc[-1] > 0:
        out["pbr"] = _f(mcap / eq["value"].iloc[-1], 1)
    disclosed = rows[rows["concept"] != "shares"]  # 한국 shares 줄은 공시가 아니라 시세 날짜
    if len(disclosed):
        out["filed"] = disclosed["filed_date"].max().strftime("%Y-%m-%d")
    return out


SPLIT_MIN = 1.15  # 하루 adj_factor 비가 이 배 이상(또는 역수 이하)이면 분할 후보
FUND_DAYS = 1500  # 재무 읽기와 분할 읽기가 함께 쓰는 창(일)
_SPLIT_RATIOS = sorted({float(n) for n in range(2, 101)} | {1.5, 2.5, 4 / 3, 1.25, 1.2}
                       | {1 / n for n in range(2, 101)} | {1 / 1.5, 1 / 2.5, 0.75, 0.8, 1 / 1.2})


def split_factor(ratio) -> float | None:
    """ratio = 그날 adj_factor ÷ 앞 저장 날 adj_factor → 주식 수 배수(n:1 분할이면 n, 병합이면 1/n).
    (1/SPLIT_MIN, SPLIT_MIN) 안은 보통 배당이라 1.0. 지원 비율(n:1 n=2~100, 3:2, 5:2, 4:3, 5:4, 6:5와 역수) 가운데
    가장 가까운 것이 상대 오차 1% 안이면 그 비율, 아니면 None(모름). 숫자가 아니거나 NaN·무한대·0 이하도 None.
    한계: 하루 15%가 넘는 특별 배당·기업 분할(spin-off)은 목록 비율과 우연히 1% 안으로 겹치면 분할로 보고, 아니면 모름이다.
    하루 15% 미만의 작은 주식배당·분할(11:10, 21:20 등)은 일반 배당과 구분하지 못해 보정하지 않으며 PER·PBR이 최대 약 15% 어긋날 수 있다."""
    try:
        r = float(ratio)
    except (TypeError, ValueError):
        return None
    if not np.isfinite(r) or r <= 0:
        return None
    if 1 / SPLIT_MIN < r < SPLIT_MIN:
        return 1.0
    best = min(_SPLIT_RATIOS, key=lambda c: abs(r / c - 1))
    return best if abs(r / best - 1) <= 0.01 else None


def on_split_basis(rows: pd.DataFrame, splits) -> pd.DataFrame:
    """미국 shares·eps_diluted를 최신 주식 수 기준으로 맞춘다(화면 표시용, 백테스트에 쓰지 않음).
    splits: [(날짜, ratio)]. 줄의 filed_date보다 뒤(같은 날 제외)인 분할의 split_factor를 shares에 곱하고 eps_diluted는 나눈다.
    그 가운데 모르는(None) 비율이 있으면 그 줄을 뺀다. 넘겨받은 rows는 바꾸지 않는다."""
    if rows is None or rows.empty or not splits:
        return rows.copy() if rows is not None else rows
    rows = rows.copy()
    sp = [(pd.to_datetime(d), split_factor(r)) for d, r in splits]
    filed = pd.to_datetime(rows["filed_date"])
    is_sh, is_eps = rows["concept"] == "shares", rows["concept"] == "eps_diluted"
    mult = pd.Series(1.0, index=rows.index)
    unknown = pd.Series(False, index=rows.index)
    for d, f in sp:
        later = filed < d
        if f is None:
            unknown |= later
        else:
            mult = mult.where(~later, mult * f)
    keep = ~((is_sh | is_eps) & unknown)
    rows = rows[keep]
    mult = mult[keep]
    vals = pd.to_numeric(rows["value"], errors="coerce").astype(float)
    sh, eps = rows["concept"] == "shares", rows["concept"] == "eps_diluted"
    rows["value"] = vals.where(~sh, vals * mult).where(~eps, vals / mult)
    return rows.reset_index(drop=True)


# 지표 상세 '관련 지표': (id, 이름, FRED 시리즈, 상태 문구 함수)
RELATED = [
    ("NFCI", "금융 여건(NFCI)", lambda v: "돈 구하기 쉬움" if v < 0 else "돈줄이 조이는 중"),
    ("VIXCLS", "불안 지수 VIX(1개월)", lambda v: "평소 수준" if v < 20 else "불안" if v < 30 else "공포"),
    ("VXVCLS", "불안 지수 VIX(3개월)", lambda v: "평소 수준" if v < 22 else "불안"),
    ("BAMLH0A0HYM2", "회사채 위험 가산금리(하이일드)", lambda v: "낮음(안심)" if v < 4 else "보통" if v < 6 else "높음(위험 회피)"),
    ("T10Y2Y", "장단기 금리차(10년−2년)", lambda v: "정상(장기가 더 높음)" if v > 0 else "역전(경기 둔화 신호로 봄)"),
    ("T10Y3M", "장단기 금리차(10년−3개월)", lambda v: "정상" if v > 0 else "역전"),
    ("DGS10", "미국 10년 국채 금리", lambda v: f"{v:.2f}%"),
    ("DFF", "미국 기준금리(실효)", lambda v: f"{v:.2f}%"),
]


def link_for(kind: str, src: str) -> str | None:
    """누르면 갈 화면. 지표 화면이 있는 것(시장 화면 지표)과 종목 화면이 있는 ETF만 연결하고, FRED 지표 대부분은 화면이 없어 None."""
    from .ingest import universe as U
    from .snapshot import QUOTE_DEFS
    if kind == "quote":
        return f"/indicator/{src}" if any(q[0] == src for q in QUOTE_DEFS) else None
    if kind == "etf":  # 수집 대상 ETF(업종·나라)만. 목록 밖이면 종목 화면이 '수집 대상 아님'이라 링크하지 않는다
        return f"/stock/{src}?m={'W' if src in U.COUNTRIES else 'US'}" if src in U.COUNTRIES or src in U.SECTORS else None
    if kind == "macro" and src in ("DEXKOUS", "ECB_USDKRW"):  # 원/달러는 어느 원천이든 같은 화면
        return "/indicator/usdkrw"
    for qid, _n, k, qsrc in QUOTE_DEFS:  # 같은 원천을 쓰는 시장 지표(VIXCLS → vix, DEXKOUS → usdkrw, LME_CU → copper)
        if k == "macro" and qsrc == src:
            return f"/indicator/{qid}"
    return None


def related(macro: dict[str, pd.Series]) -> list[dict]:
    out = []
    for sid, name, say in RELATED:
        s = macro.get(sid, pd.Series(dtype=float)).dropna()
        if s.empty:
            continue
        v = float(s.iloc[-1])
        prev = s[s.index <= s.index[-1] - pd.Timedelta(days=28)]
        out.append({"id": sid, "name": name, "value": _f(v), "state": say(v), "date": s.index[-1].strftime("%Y-%m-%d"),
                    "m1": _f(v - prev.iloc[-1]) if len(prev) else None, "link": link_for("macro", sid)})
    return out


# 특화: 지표마다 '경제적으로 이어진 것'을 사람이 정한다(상관으로 고르지 않는다 — 상관은 보조 숫자일 뿐).
# (종류, 시리즈, 이름, 왜 이어졌나). 종류: macro(FRED 등) · etf(미국 ETF 종가) · quote(시장 화면 지표 id). 이유는 단정하지 않고 '경향'으로만 쓴다.
SPECIFIC = {
    "spx": [("macro", "DFII10", "미국 실질금리(10년)", "금리가 오르면 주식의 현재 가치가 깎이는 경향이 있어요"),
            ("macro", "ICSA", "신규 실업수당 청구", "일자리가 식는 신호로 봐요"),
            ("macro", "UMCSENT", "소비자 심리", "소비는 미국 경기의 큰 몫이에요"),
            ("macro", "USEPUINDXD", "경제정책 불확실성", "정책 불안이 커지면 투자가 움츠러드는 경향이 있어요")],
    "ndx": [("macro", "DFII10", "미국 실질금리(10년)", "성장주는 금리에 특히 민감해요"),
            ("etf", "SOXX", "반도체 ETF", "나스닥 대형 기술주 흐름의 핵심이에요"),
            ("macro", "DTWEXBGS", "달러 지수(넓은 범위)", "달러가 강하면 해외 매출이 줄어 보여요"),
            ("macro", "T5YIE", "기대 물가(5년)", "물가 기대가 오르면 금리 인하가 늦어질 수 있어요")],
    "korea": [("quote", "usdkrw", "원/달러", "원화가 약하면 외국인이 팔기 쉬운 경향이 있어요"),
              ("etf", "SOXX", "반도체 ETF", "코스피에서 반도체 비중이 커요"),
              ("quote", "ndx", "나스닥100", "미국 기술주가 한국 장 분위기에 영향을 줘요"),
              ("macro", "KR_KTB3Y", "국고채 3년 금리", "한국 금리가 오르면 주식의 매력이 줄어드는 경향이 있어요"),
              ("quote", "vkospi", "한국 불안 지수 VKOSPI", "한국 시장의 불안 정도예요")],
    "kosdaq": [("quote", "korea", "코스피", "같은 한국 시장이라 같이 움직이는 편이에요"),
               ("quote", "ndx", "나스닥100", "성장주 분위기를 같이 타요"),
               ("quote", "usdkrw", "원/달러", "원화가 약하면 외국인이 팔기 쉬운 경향이 있어요"),
               ("quote", "vkospi", "한국 불안 지수 VKOSPI", "한국 시장의 불안 정도예요"),
               ("macro", "KR_KTB3Y", "국고채 3년 금리", "한국 금리가 오르면 성장주의 매력이 줄어드는 경향이 있어요")],
    "usdkrw": [("macro", "DTWEXBGS", "달러 지수(넓은 범위)", "달러가 세계적으로 강하면 원/달러도 오르기 쉬워요"),
               ("macro", "DGS2", "미국 2년 국채 금리", "미국 금리가 높으면 달러로 돈이 몰리는 경향이 있어요"),
               ("macro", "KR_BASE_RATE", "한국 기준금리", "한·미 금리 차이가 환율에 영향을 주는 경향이 있어요"),
               ("quote", "korea", "코스피", "외국인 주식 자금의 흐름과 이어져요"),
               ("macro", "KR_KTB3Y", "국고채 3년 금리", "한국 시장 금리가 오르면 원화 쪽으로 돈이 오는 경향이 있어요")],
    "vix": [("quote", "spx", "S&P 500", "주가가 빠지면 VIX가 오르는 경향이 있어요"),
            ("macro", "STLFSI4", "금융 스트레스 지수", "금융시장 긴장도예요"),
            ("macro", "USEPUINDXD", "경제정책 불확실성", "정책 불안이 불안 지수를 키우는 경향이 있어요"),
            ("macro", "WLEMUINDXD", "주식시장 변동성(신문 기사 기반)", "기사에서 본 시장 불안 정도예요")],
    "vkospi": [("quote", "vix", "미국 VIX", "미국 불안이 한국으로 번지는 경향이 있어요"),
               ("quote", "korea", "코스피", "주가가 빠지면 VKOSPI가 오르는 경향이 있어요"),
               ("quote", "usdkrw", "원/달러", "원화가 흔들리면 불안도 커져요")],
    "copper": [("macro", "DTWEXBGS", "달러 지수(넓은 범위)", "구리는 달러로 거래돼서 달러가 강하면 눌리는 경향이 있어요"),
               ("macro", "INDPRO", "미국 산업생산", "제조업이 돌아가면 구리 수요가 늘어요"),
               ("etf", "MCHI", "중국 주식 ETF", "중국이 세계에서 구리를 가장 많이 써요"),
               ("macro", "DCOILWTICO", "WTI 유가", "원자재 전반의 분위기를 같이 봐요"),
               ("macro", "T5YIE", "기대 물가(5년)", "원자재는 물가 기대와 같이 움직이는 경향이 있어요")],
    "dollar": [("quote", "usdkrw", "원/달러", "달러가 세계적으로 강하면 원/달러도 오르기 쉬워요"),
               ("macro", "DGS2", "미국 2년 국채 금리", "미국 금리가 높으면 달러로 돈이 몰리는 경향이 있어요"),
               ("etf", "GLD", "금 ETF", "금은 달러와 반대로 움직이는 경향이 있어요"),
               ("quote", "copper", "구리(LME 현금가)", "원자재는 달러로 거래돼서 달러가 강하면 눌리는 경향이 있어요")],
    "us10y": [("macro", "DGS2", "미국 2년 국채 금리", "기준금리 전망이 짧은 금리부터 움직여요"),
              ("macro", "T5YIE", "기대 물가(5년)", "물가 기대가 오르면 금리도 오르는 경향이 있어요"),
              ("macro", "DFII10", "미국 실질금리(10년)", "금리에서 물가 몫을 뺀 값이에요"),
              ("etf", "TLT", "장기 국채 ETF", "금리가 오르면 채권 값은 내려가요"),
              ("quote", "ndx", "나스닥100", "금리가 오르면 성장주가 눌리는 경향이 있어요")],
    "wti": [("etf", "XLE", "에너지 업종 ETF", "유가가 오르면 에너지 기업 이익이 늘어요"),
            ("macro", "T5YIE", "기대 물가(5년)", "유가는 물가 기대를 움직이는 경향이 있어요"),
            ("quote", "dollar", "달러 지수(넓은 범위)", "원유는 달러로 거래돼서 달러가 강하면 눌리는 경향이 있어요"),
            ("quote", "copper", "구리(LME 현금가)", "원자재 전반의 분위기를 같이 봐요")],
}


PRICE_LIKE = {"DTWEXBGS", "DCOILWTICO", "LME_CU", "DEXKOUS", "USDKRW"}  # FRED·DB 시리즈지만 가격처럼 %로 본다(금리·지수·스프레드는 차이)


# 상관으로 하나 더 뽑을 때의 후보(이름이 있는 것만). 정석 목록·공통·자기 자신은 뺀다.
POOL = [("macro", "DTWEXBGS", "달러 지수(넓은 범위)"), ("macro", "DCOILWTICO", "WTI 유가"), ("macro", "DFII10", "미국 실질금리(10년)"),
        ("macro", "T5YIE", "기대 물가(5년)"), ("macro", "DGS2", "미국 2년 국채 금리"), ("macro", "BAMLC0A0CM", "투자등급 회사채 가산금리"),
        ("macro", "STLFSI4", "금융 스트레스 지수"), ("macro", "USEPUINDXD", "경제정책 불확실성"),
        ("macro", "KR_KTB3Y", "국고채 3년 금리"),  # ECOS. KR_USDKRW(원/달러와 같은 시장)·KR_CPI(월 계열)는 넣지 않는다
        ("etf", "SOXX", "반도체 ETF"), ("etf", "GLD", "금 ETF"), ("etf", "XLE", "에너지 업종 ETF"), ("etf", "TLT", "장기 국채 ETF"),
        ("etf", "MCHI", "중국 주식 ETF"), ("etf", "EWJ", "일본 주식 ETF"), ("etf", "EWY", "한국 주식 ETF(미국 상장)"),
        ("quote", "spx", "S&P 500"), ("quote", "ndx", "나스닥100"), ("quote", "korea", "코스피"), ("quote", "kosdaq", "코스닥"),
        ("quote", "usdkrw", "원/달러"), ("quote", "vix", "미국 VIX"), ("quote", "vkospi", "한국 불안 지수 VKOSPI"),
        ("quote", "copper", "구리(LME 현금가)")]
# 같은 시장을 다른 이름으로 담은 쌍둥이는 '상관으로 고름'에서 뺀다(정보가 없는 줄이다).
SAME_MARKET = {"spx": {"ndx"}, "ndx": {"spx"}, "korea": {"kosdaq", "EWY"}, "kosdaq": {"korea", "EWY"}}
TAG_BASE, TAG_UP, TAG_DOWN, TAG_CORR = "정석 지표", "요즘 같이 움직임", "요즘 반대로 움직임", "상관으로 고름"
CORR_PICK, RECENT_CORR = 0.5, 0.6  # 1년 상관으로 뽑는 문턱, 최근 13주 표시 문턱(표본이 작아 더 엄격히)


def _is_price(kind: str, src: str = "") -> bool:
    return kind in ("etf", "kr", "quote") or src in PRICE_LIKE


def _weekly_ret(s: pd.Series, price: bool) -> pd.Series:
    w = s.dropna().resample("W-FRI").last().dropna()
    return (w.pct_change() if price else w.diff()).dropna()


def weekly_corr(a: pd.Series, a_price: bool, b: pd.Series, b_price: bool, weeks: int = 52, min_n: int = 40) -> float | None:
    """최근 1년 주간 등락의 상관. 수준끼리 비교하면 가짜 상관이 생겨서 등락(가격은 %, 금리·지수는 차이)으로 본다. 겹치는 주가 모자라면 None."""
    try:
        j = pd.concat([_weekly_ret(a, a_price), _weekly_ret(b, b_price)], axis=1, join="inner").iloc[-weeks:]
    except Exception:
        return None
    if len(j) < min_n or j.index[-1] < max(a.dropna().index[-1], b.dropna().index[-1]) - pd.Timedelta(days=21):
        return None  # 겹침이 모자라거나 한쪽이 끊겨 '최근 1년'이 아닌 옛 구간이면 보여 주지 않는다
    c = j.corr().iloc[0, 1]
    return round(float(c), 2) if c == c else None


def _view(kind: str, src: str, s: pd.Series, name: str, why: str, tags: list[str], target: pd.Series, target_price: bool) -> dict:
    s = s.dropna()
    v = float(s.iloc[-1])
    prev = s[s.index <= s.index[-1] - pd.Timedelta(days=28)]
    price = _is_price(kind, src)
    m1 = None
    if len(prev) and prev.iloc[-1] != 0:
        m1 = _f((v / prev.iloc[-1] - 1) * 100, 1) if price else _f(v - prev.iloc[-1])
    c52 = weekly_corr(target, target_price, s, price)
    c13 = weekly_corr(target, target_price, s, price, weeks=13, min_n=10)
    if c13 is not None and c52 is not None and abs(c13) >= RECENT_CORR:
        tags = tags + [TAG_UP if c13 > 0 else TAG_DOWN]
    return {"id": src, "name": name, "why": why, "tags": tags, "value": _f(v), "date": s.index[-1].strftime("%Y-%m-%d"), "m1": m1,
            "m1Kind": "pct" if price else "diff", "corr": c52, "link": link_for(kind, src)}


def _find(kind: str, src: str, macro, us, quote_series):
    return macro.get(src) if kind == "macro" else us.get(src) if kind == "etf" else quote_series.get(src) if kind == "quote" else None


def specific(qid: str, target: pd.Series, target_price: bool, macro: dict[str, pd.Series], us: pd.DataFrame, kr: pd.DataFrame,
             quote_series: dict[str, pd.Series]) -> list[dict]:
    """지표별 '특화' 함께 보는 지표. 시리즈가 없으면 그 줄만 뺀다.
    줄마다 왜 골랐는지 라벨(tags): 정석 지표(사람이 정함) · 요즘 같이/반대로 움직임(최근 13주 상관) · 상관으로 고름(정석 밖에서 1년 상관이 높아 하나 더)."""
    from .snapshot import QUOTE_DEFS
    real = {q[0]: q[3] for q in QUOTE_DEFS}  # 지표 id → 원천 시리즈(vix → VIXCLS). 같은 데이터가 두 이름으로 나오지 않게 원천으로 비교한다.
    out, used = [], {qid, real.get(qid, qid)}
    for kind, src, name, why in SPECIFIC.get(qid, []):
        s = _find(kind, src, macro, us, quote_series)
        if s is None or s.dropna().empty or src == qid:
            continue
        used.add(real.get(src, src) if kind == "quote" else src)
        out.append(_view(kind, src, s, name, why, [TAG_BASE], target, target_price))
    common = {sid for sid, _n, _f_ in RELATED}
    best = None
    for kind, src, name in POOL:
        s = _find(kind, src, macro, us, quote_series)
        key = real.get(src, src) if kind == "quote" else src
        if key in used or key in common or src in used or src in SAME_MARKET.get(qid, ()) or s is None or s.dropna().empty:
            continue
        c = weekly_corr(target, target_price, s.dropna(), _is_price(kind, src))
        if c is not None and abs(c) >= CORR_PICK and (best is None or abs(c) > abs(best[0])):
            best = (c, kind, src, name, s)
    if best:
        c, kind, src, name, s = best
        out.append(_view(kind, src, s, name, "최근 1년 등락이 가장 비슷했어요(상관만으로 고름)", [TAG_CORR], target, target_price))
    return out


def fx_source_of(payload: dict) -> str | None:
    """payload의 usdkrw quote가 적은 원천('ecb'|'fred'). 없거나 다른 값이면 None."""
    for q in (payload or {}).get("quotes") or []:
        if isinstance(q, dict) and q.get("id") == "usdkrw":
            v = q.get("source")
            return v if v in ("ecb", "fred") else None
    return None


def build(payload: dict, us: pd.DataFrame, kr: pd.DataFrame, macro_long: dict[str, pd.Series],
          fundamentals: dict[str, pd.DataFrame], favorites: set[str] | None = None, failed: list | None = None) -> dict[str, dict]:
    """상세 화면 값 전부. us·kr: 종가 표(열=코드), macro_long: 10년치 지표.
    favorites: 누구든 즐겨찾기한 종목('US:AAPL' 꼴) — 그 종목만 주요 사건 후보를 고른다(묶음 = 종목 자신). None(못 읽음)이면 고르지 않는다.
    failed: 계산이 예외이거나 JSON으로 못 쓰는 값(NaN)이 든 키를 (키, 예외 종류 이름)으로 더한다. 그 키는 결과에서 빠져 DB의 옛 줄이 남는다.
    표에 없는 종목·지표는 실패가 아니라 건너뜀이다."""
    from .snapshot import QUOTE_DEFS, with_fx
    out: dict[str, dict] = {}
    failed = [] if failed is None else failed
    macro_long, _fx = with_fx(macro_long, fx_source_of(payload))  # 큰 숫자(payload)와 같은 원/달러 계열

    def put(key: str, make, *args) -> None:
        try:
            d = make(*args)
            json.dumps(d, ensure_ascii=False, allow_nan=False)
        except Exception as e:  # noqa: BLE001 — 한 키의 실패가 나머지를 막지 않게
            failed.append((key, type(e).__name__))
            return
        if d is not None:
            out[key] = d

    bench = {"US": us.get("SPY"), "W": us.get("SPY"), "KR": kr.get("KOSPI") if "KOSPI" in kr else kr.get("069500")}

    def stock(u: dict, key: str) -> dict | None:
        px = us if u["market"] in ("US", "W") else kr
        if u["code"] not in px:
            return None
        s = px[u["code"]]
        d = {"asOf": _as_of(s), "chart": weekly_chart(s), "stats": price_stats(s, bench.get(u["market"]))}
        f = fundamentals.get((u["market"], u["code"])) if u.get("kind") == "주식" else None
        if f is not None and not f.empty:
            d["fund"] = fundamentals_view(f, _f(s.dropna().iloc[-1]))
        if favorites and key in favorites:
            d["events"], d["group"] = EV.candidates(s), key   # 즐겨찾기 종목 주요 사건 후보(다음 날 아침 브리프가 설명)
        return d

    for u in payload.get("universe", []):
        key = f"{u['market']}:{u['code']}"
        put(key, stock, u, key)
    try:
        rel = related(macro_long)
    except Exception as e:  # noqa: BLE001 — 지표 상세는 모두 이 값을 쓴다 → 지표 키 전부 실패, 종목은 그대로
        failed.extend((f"Q:{q[0]}", type(e).__name__) for q in QUOTE_DEFS)
        return out
    qseries = {qid: (us.get(src) if kind == "etf" else kr.get(src) if kind == "kr" else macro_long.get(src))
               for qid, _n, kind, src in QUOTE_DEFS}
    qseries = {k: v for k, v in qseries.items() if v is not None}

    def indicator(qid: str, kind: str, src: str) -> dict | None:
        s = qseries.get(qid)
        if s is None or s.dropna().empty:
            return None
        return {"asOf": _as_of(s), "chart": weekly_chart(s), "level": level_stats(s), "related": [r for r in rel if r["id"] != src],
                "specific": specific(qid, s, _is_price(kind, src), macro_long, us, kr, qseries),
                "events": EV.candidates(s, diff=qid in EV.DIFF), "group": EV.GROUP.get(qid)}  # 주요 사건 후보(quant/events.py)

    for qid, _name, kind, src in QUOTE_DEFS:
        put(f"Q:{qid}", indicator, qid, kind, src)
    return out


def _as_of(s: pd.Series) -> str | None:
    """그 계열의 마지막 값 날짜(시장마다 다르다). item_detail.date 열은 화면 요약 날짜라 따로 담는다."""
    s = s.dropna()
    return s.index[-1].strftime("%Y-%m-%d") if len(s) else None


# 즐겨찾기를 못 읽은 날: 종목 줄('Q:' 아님)에 있던 사건 후보(events·group)만 새 값에 이어 붙인다
_KEEP_EVENTS = """excluded.data || case
                 when left(item_detail.key, 2) <> 'Q:' and jsonb_typeof(item_detail.data) = 'object' and item_detail.data ? 'events'
                 then jsonb_build_object('events', item_detail.data -> 'events')
                      || case when item_detail.data ? 'group' then jsonb_build_object('group', item_detail.data -> 'group')
                              else '{}'::jsonb end
                 else '{}'::jsonb end"""


def save(conn, details: dict[str, dict], day: date, keep_events: bool = False) -> int:
    """day는 화면 요약 날짜(ingest/detail_check.py가 요약 날짜와 비교한다). keep_events=True면 종목의 옛 사건 후보를 남긴다."""
    with conn.cursor() as cur:
        cur.executemany(
            f"""insert into item_detail (key, date, data) values (%s, %s, %s)
               on conflict (key) do update set date = excluded.date, data = {_KEEP_EVENTS if keep_events else 'excluded.data'}""",
            [(k, day, json.dumps(v, ensure_ascii=False)) for k, v in details.items()])
    conn.commit()
    return len(details)


def load_inputs(conn, kr_codes: list[str]) -> tuple[pd.DataFrame, pd.DataFrame, dict, dict]:
    """상세 계산용: 미국·나라 ETF/주식 2년, 한국(화면 종목·지수만 — 전 종목은 너무 큼) 2년, 지표 10년, 미국 주식 재무."""
    from .ingest.universe import US_STOCKS
    with conn.cursor() as cur:
        cur.execute("""select i.market, i.code, p.date, p.close * p.adj_factor from prices_daily p
                       join instruments i on i.id = p.instrument_id
                       where p.date >= current_date - 730 and (i.market <> 'KR' or i.code = any(%s))""", (kr_codes,))
        px = pd.DataFrame(cur.fetchall(), columns=["market", "code", "date", "close"])
        cur.execute("""select distinct on (series, ref_date) series, ref_date, value from macro_series
                       where ref_date >= current_date - 3660 order by series, ref_date, release_date desc""")
        mc = pd.DataFrame(cur.fetchall(), columns=["series", "date", "value"])
        cur.execute("""select market, code, concept, period_start, period_end, value, filed_date from fundamentals
                       where ((market = 'US' and code = any(%s)) or (market = 'KR' and code = any(%s)))
                         and filed_date >= current_date - %s""", (list(US_STOCKS), kr_codes, FUND_DAYS))
        fd = pd.DataFrame(cur.fetchall(), columns=["market", "code", "concept", "period_start", "period_end", "value", "filed_date"])
        # 미국 분할: adj_factor가 하루에 SPLIT_MIN배 이상(또는 역수 이하) 바뀐 날. 앞 값이 0이라 ratio가 null이면 모름으로 넘긴다
        cur.execute("""select code, date, ratio from (
                         select i.code, p.date, p.adj_factor / nullif(lag(p.adj_factor) over w, 0) as ratio,
                                lag(p.adj_factor) over w as prev
                         from prices_daily p join instruments i on i.id = p.instrument_id
                         where i.market = 'US' and i.code = any(%s) and p.date >= current_date - %s
                         window w as (partition by p.instrument_id order by p.date)) t
                       where prev is not null and (ratio is null or ratio >= %s or ratio <= %s)
                       order by code, date""", (list(US_STOCKS), FUND_DAYS, SPLIT_MIN, 1 / SPLIT_MIN))
        sp: dict[str, list] = {}
        for c, d, r in cur.fetchall():
            sp.setdefault(c, []).append((d, r))

    def table(m):
        p = px[px["market"] == m]
        if p.empty:
            return pd.DataFrame()
        t = p.pivot_table(index="date", columns="code", values="close", aggfunc="last").sort_index()
        t.index = pd.to_datetime(t.index)
        return t
    macro = {k: g.set_index(pd.to_datetime(g["date"]))["value"].sort_index() for k, g in mc.groupby("series")} if len(mc) else {}
    funds = {}
    for (m, c), g in fd.groupby(["market", "code"]):
        g = g.drop(columns=["market", "code"])
        funds[(m, c)] = on_split_basis(g, sp.get(c, [])) if m == "US" else g  # 한국은 주식 수를 매일 시세에서 받는다
    return table("US"), table("KR"), macro, funds
