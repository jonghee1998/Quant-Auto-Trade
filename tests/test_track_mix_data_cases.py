"""통합 판 1단계 미리 검수 지적 반영: 분배금(15차 규칙)·읽기 실패·폐지·상하한가·달력. 합성 값·가짜 종목·가짜 저장소만."""
import numpy as np
import pandas as pd
import pytest
from test_track_mix_data import (D0, D1, ETF_COLS, SPX, FS, etf_long, etf_store, load_etf, load_stock, px_long, px_store)

from quant.lab.track import feats as FE
from quant.lab.track import kr as KR


# ---------------------------------------------------------------- K 지수 제외는 정확히 같을 때만 · 해외·채권 제외 표

def test_k_index_exclusion_is_exact_not_prefix():
    def tw(df):
        df.loc[df["code"] == "900008", "index_name"] = "코스피 200 건설"       # 섹터 지수 → K와 다른 지수라 후보
        df.loc[df["code"] == "900009", "index_name"] = "코스피 200 TR"         # K의 TR → 제외
        df.loc[df["code"] == "900010", "index_name"] = "코스피 200"            # K 본지수 → 제외
        df.loc[df["code"] == "900001", "index_name"] = "코스피 200 중소형주"
        return df
    assert FE.etf_eligible(load_etf(tw), D1) == ["900001", "900002", "900008"]     # 900001이 지수를 바꿔 900002와 다른 묶음이 됨


EXCLUDED = [  # (이름, 기초지수, 제외해야 하나)
    ("Brazil", "BNY Brazil Select ADR", True), ("라틴35", "BNY Latin America 35 ADR", True), ("멕시코(합성)", "MSCI Mexico", True),
    ("러시아(합성)", "MSCI Russia", True), ("필리핀(합성)", "MSCI Philippines", True), ("이머징마켓(합성 H)", "MSCI EM", True),
    ("심천ChiNext(합성)", "ChiNext Price Index", True), ("싱가포르리츠", "Singapore REIT", True), ("Japan", "JPX 400", True),
    ("통안채1년", "KIS 통안채 1년", True), ("유동자금", "KIS 통안채 3개월", True), ("가짜ETF 레버리지", "가짜지수", True),
    ("가짜 미국ETF", "S&P500 가짜", True), ("가짜ETF(합성 H)", "가짜지수", True),
    ("가짜MSCI Korea", "MSCI Korea", False), ("가짜대형주", "가짜지수", False), ("가짜코스닥", "코스닥 150", False), ("가짜", "", False),
    # 채권·단기금융·혼합·원자재(주식형이 아닌 표기)
    ("24-12 은행채(AA+이상)액티브", "KAP 24-12 은행채 총수익지수(AA+이상)", True), ("25-12 금융채(AA-이상)", "KIS 금융채 2512", True),
    ("단기국공채액티브", "KIS 단기국공채 지수", True), ("중장기국공채액티브", "KIS 중장기국공채 지수", True),
    ("특수채", "KIS 특수채 지수", True), ("단기채", "KIS 단기채 지수", True), ("공사채", "KIS 공사채 지수", True),
    ("양도성예금증서", "KIS CD 91일", True), ("가짜 CD금리", "CD금리 지수", True),
    ("TRF3070", "FnGuide TRF3070 지수", True), ("TDF2030액티브", "Target Date 2030 Index", True),
    ("가짜 혼합형", "가짜지수", True), ("농산물선물", "가짜 농산물 지수", True),
    # 국내를 가리키는 표기는 후보(해외 낱말이 부분 글자로 걸리지 않게), 레버리지·채권·환헤지는 그대로 제외
    ("가짜 코스닥글로벌", "코스닥 글로벌 지수", False), ("가짜 S&P코리아로우볼", "S&P Korea Low Volatility Index", False),
    ("가짜 S&P코리아", "S&P 코리아 지수", False),
    ("가짜 코스닥글로벌 레버리지", "코스닥 글로벌 지수", True), ("가짜 S&P코리아 (H)", "S&P Korea Index", True),
    ("가짜 코스닥글로벌 채권", "코스닥 글로벌 지수", True), ("가짜 미국 S&P Korea", "S&P Korea Index", True),
    ("가짜", "KOSDAQ Global Index", False), ("가짜", "S&P Global Index", True), ("가짜", "가짜 글로벌 지수", True),
    # '커뮤니케이션' 안의 '니케이'
    ("가짜 200 커뮤니케이션서비스", "코스피 200 커뮤니케이션서비스", False), ("가짜", "코스닥 150 커뮤니케이션서비스", False),
    ("가짜 니케이225", "가짜지수", True), ("가짜", "니케이 225", True), ("가짜", "Nikkei 225", True),
    ("가짜 미국 커뮤니케이션", "가짜지수", True), ("가짜 커뮤니케이션", "니케이 커뮤니케이션", True),
    # 지수 회사 이름: 한국 표시가 있으면 국내, 없거나 해외 지수 번호·'한국 제외'면 해외
    ("가짜", "Dow Jones Korea Titans 30", False), ("가짜 다우존스코리아", "Dow Jones Sustainability Korea Index", False),
    ("가짜 탄소효율", "KRX/S&P 탄소효율 지수", False), ("가짜 S&P로우볼", "S&P Korea Low Volatility Index", False),
    ("가짜", "Dow Jones Index Korea", False), ("가짜", "S&P Index-Korea", False), ("가짜 파인애플", "가짜지수", False), ("가짜 애플밸류체인", "가짜지수", True),
    ("가짜", "가짜 금융 채널", False), ("가짜", "가짜 특수 채널", False),
    ("가짜", "FTSE Russell Korea", False), ("가짜", "Dow Jones U.S. Dividend 100", True), ("가짜 다우존스30", "가짜지수", True),
    ("가짜 한국", "S&P 500", True), ("가짜", "KRX S&P 500", True), ("가짜 코리아", "S&P Select Sector", True), ("가짜 한국", "러셀 2000", True),
    ("가짜", "S&P Developed Ex-Korea LargeMidCap", True), ("가짜", "S&P Developed ex Korea", True), ("가짜", "S&P 선진 한국 제외", True),
    ("가짜", "KRX CSI 한중 반도체", True), ("가짜", "Dow Jones Asia Select Korea", True),
    ("가짜 중국소비테마", "FnGuide 중국내수테마 지수", False), ("가짜 중국소비", "CSI 300", True), ("가짜 중국소비테마", "가짜 차이나 지수", True),
    # 공백을 지우면 다른 낱말이 되는 국내 이름 ↔ 그 낱말의 진짜 뜻
    ("가짜", "가짜 유통 화장품", False), ("가짜", "가짜 교통 화물", False), ("가짜", "가짜 통화 지수", True),
    ("가짜", "가짜 교통 안전", False), ("가짜", "KIS 통안 1년", True),
    ("가짜", "가짜 병원 유통", False), ("가짜", "가짜 자원 유틸리티", False), ("가짜 원유선물", "WTI 원유", True),
    ("가짜 메리츠그룹", "가짜 메리츠그룹 지수", False), ("가짜 부동산리츠", "가짜지수", True),
    ("가짜 아시아나그룹", "가짜 Asiana 지수", False), ("가짜 아시아", "가짜지수", True), ("가짜", "Asia Select", True),
    ("가짜", "가짜 할인 도소매", False), ("가짜 인도", "가짜지수", True), ("가짜", "가짜 Neuro Bio", False), ("가짜", "EURO STOXX 50", True),
    ("가짜", "Solactive Pan European Select", True), ("가짜", "Hang Seng Index", True), ("가짜 엔비디아밸류체인", "가짜지수", True),
    ("가짜", "가짜 종합 채널", False), ("가짜", "KIS 종합채 지수", True),
    # '채권' 글자가 없는 채권 표기
    ("가짜 전단채", "가짜지수", True), ("가짜 우량단기사채", "가짜지수", True), ("가짜 국고30년", "가짜지수", True),
    ("가짜 신종자본증권", "가짜지수", True), ("가짜 한국 고배당", "가짜 한국고배당 지수", False), ("가짜 한국 국고10년", "가짜지수", True),
]


@pytest.mark.parametrize("name,index,want", EXCLUDED)
def test_excluded_etf_table(name, index, want):
    assert KR.excluded_etf(name, index) is want


SECTORS = {  # 공개된 국내 업종·규모·테마 지수 이름(지수 이름만 — 종목 아님)
    "코스피 200": ("커뮤니케이션서비스", "건설", "중공업", "철강/소재", "에너지/화학", "정보기술", "금융", "생활소비재", "경기소비재", "산업재", "헬스케어",
                "중소형주", "초대형제외 지수", "가치저변동성", "고배당지수", "동일가중지수", "ESG 지수"),
    "코스닥 150": ("커뮤니케이션서비스", "소재", "산업재", "필수소비재", "자유소비재", "헬스케어", "금융", "정보기술", "바이오테크", "거버넌스"),
    "KRX": ("자동차", "반도체", "헬스케어", "은행", "에너지화학", "철강", "방송통신", "미디어통신", "건설", "증권", "기계장비", "보험", "운송",
            "경기소비재", "필수소비재", "정보기술", "유틸리티", "K콘텐츠", "미디어&엔터테인먼트", "300", "BBIG K-뉴딜", "2차전지 K-뉴딜",
            "바이오 K-뉴딜", "인터넷 K-뉴딜", "게임 K-뉴딜", "기후변화 솔루션지수"),
    "코스피": ("100", "50", "대형주", "중형주", "배당성장 50", "고배당 50", "우선주 지수", "음식료·담배", "섬유·의류", "종이·목재", "화학", "제약",
             "비금속", "금속", "기계·장비", "전기·전자", "의료·정밀기기", "운송장비·부품", "유통", "전기·가스", "건설", "운송·창고", "통신", "금융",
             "증권", "보험", "일반서비스", "부동산", "IT 서비스", "오락·문화"),
}


def test_domestic_sector_index_names_are_not_excluded():
    names = [f"{fam} {s}" for fam, ss in SECTORS.items() for s in ss]
    assert [n for n in names if KR.excluded_etf(f"가짜 {n}", n)] == []
    assert [n for n in names if KR.excluded_etf("가짜", n.replace("코스피", "KOSPI").replace("코스닥", "KOSDAQ"))] == []
    assert [n for n in names if not KR.excluded_etf(f"가짜 {n} 레버리지", n) or not KR.excluded_etf(f"가짜 미국 {n}", n)] == []


def test_excluded_etf_blank_inputs():
    for blank in ("", "   ", None, float("nan")):
        assert KR.excluded_etf(blank, blank) is False
        assert KR.excluded_etf(blank, "니케이 225") is True and KR.excluded_etf("가짜 미국", blank) is True


def test_communication_sector_etf_stays_candidate():
    def tw(df):
        df.loc[df["code"] == "900009", ["name", "index_name"]] = ["가짜 200 커뮤니케이션서비스", "코스피 200 커뮤니케이션서비스"]
        return df
    assert FE.etf_eligible(load_etf(tw), D1) == ["900001", "900008", "900009", "900010"]


def test_etf_name_change_after_d_does_not_change_candidates():
    old, new = ["가짜 업종", "코스피 200 커뮤니케이션서비스"], ["가짜 니케이225", "니케이 225"]
    for before, after, at_d0, at_d1 in ((old, new, True, False), (new, old, False, True)):
        def tw(df, before=before, after=after):
            m = df["code"] == "900009"
            df.loc[m & (df["date"] <= D0), ["name", "index_name"]] = before
            df.loc[m & (df["date"] > D0), ["name", "index_name"]] = after
            return df
        e = load_etf(tw)
        assert ("900009" in FE.etf_eligible(e, D0)) is at_d0 and ("900009" in FE.etf_eligible(e, D1)) is at_d1


def test_foreign_etf_not_in_candidates():
    def tw(df):
        df.loc[df["code"] == "900008", ["name", "index_name"]] = ["라틴35", "BNY Latin America 35 ADR"]
        df.loc[df["code"] == "900009", ["name", "index_name"]] = ["통안채1년", "KIS 통안채 1년"]
        return df
    assert FE.etf_eligible(load_etf(tw), D1) == ["900001", "900010"]


def test_same_index_tail_variants_keep_one():
    for tail in ("가짜지수1 TR", "가짜지수1(TR)", "가짜지수1 지수", "가짜지수1(총수익)", "가짜지수1 PR", "가짜 지수1"):
        def tw(df, tail=tail):
            df.loc[df["code"] == "900002", "index_name"] = tail
            return df
        assert FE.etf_eligible(load_etf(tw), D1) == ["900001", "900008", "900009", "900010"], tail   # 900001이 거래대금 1위 하나만
    def sector(df):
        df.loc[df["code"] == "900001", "index_name"] = "코스피 200 건설"
        df.loc[df["code"] == "900002", "index_name"] = "코스피 200 TR"      # K의 TR → 제외
        return df
    assert FE.etf_eligible(load_etf(sector), D1) == ["900001", "900008", "900009", "900010"]


def _rename_stock(code, before, after, since):
    def tw(df):
        df = df.copy()
        df["name"] = df["name"].astype(object)
        m = df["code"] == code
        df.loc[m & (df["date"] <= since), "name"] = before
        df.loc[m & (df["date"] > since), "name"] = after
        return df
    return tw


def test_name_change_after_d_does_not_change_candidates():
    base = FE.stock_candidates(load_stock(), D0, 10)
    assert "900100" in base
    for after in ("가짜리츠", "가짜제1호스팩", "가짜기업인수목적"):                   # 보통 → 스팩·리츠: 결정일 뒤 이름은 D0 후보를 못 바꾼다
        st = load_stock(_rename_stock("900100", "가짜종목A", after, D0))
        assert FE.stock_candidates(st, D0, 10) == base, after
        assert "900100" not in FE.stock_candidates(st, D1, 10)                       # 뒤 결정일엔 그 이름을 쓴다
    st = load_stock(_rename_stock("900100", "가짜제1호스팩", "가짜합병기업", D0))     # 스팩 → 보통: D0엔 스팩이라 후보 아님
    assert "900100" not in FE.stock_candidates(st, D0, 10)
    assert "900100" in FE.stock_candidates(st, D1, 10)
    st = load_stock(_rename_stock("900100", "가짜제1호스팩", "가짜합병기업", pd.Timestamp("2013-06-27")))   # 당일(D0) 이름 = 합병 이름 → 후보
    assert "900100" in FE.stock_candidates(st, D0, 10)


def test_meritz_is_common_but_real_reit_is_not():
    for nm in ("메리츠금융지주", "메리츠화재", "메리츠증권"):
        st = load_stock(_rename_stock("900100", nm, nm, D0))
        assert FE.stock_candidates(st, D0, 1) == ["900100"], nm                      # 시총 1위 보통주가 후보 1위
    for nm in ("가짜리츠", "롯데리츠", "가짜제3호스팩", "가짜기업인수목적3호"):
        st = load_stock(_rename_stock("900100", nm, nm, D0))
        assert "900100" not in FE.stock_candidates(st, D0, 10), nm


def test_blank_name_stock_is_not_candidate():
    st = load_stock(_rename_stock("900100", "", "", D0))
    assert "900100" not in FE.stock_candidates(st, D0, 10)


# ---------------------------------------------------------------- 분배금(15차 규칙): 합성 ETF 한 개

DAYS = pd.bdate_range("2012-01-02", "2013-12-31")
K_EX = 300
X = "900020"


def _mini(close, nav, idx, idx_name="가짜지수20"):
    rows = []
    for i, d in enumerate(DAYS):
        c = 100.0 + 0.1 * i
        rows.append((d, "069500", "가짜대표200", c, c, np.nan, 1e10, "코스피 200", 1000.0 + i, 1e9, 1e6, 1e4))
        nm = idx_name[i] if isinstance(idx_name, list) else idx_name
        rows.append((d, X, "가짜ETF20", close[i], nav[i], np.nan, 1e10, nm, idx[i], 1e8, 1e6, 1e4))
    e, bad = KR.kr_etf_load(None, etf_store(pd.DataFrame(rows, columns=ETF_COLS)))
    assert bad == []
    return e


def _walk(seed=7, vol=0.015, drop_at=None, drop=0.03):
    r = np.random.default_rng(seed).normal(0, vol, len(DAYS))
    idx = 1000.0 * np.cumprod(1 + r)
    rn = r.copy()
    if drop_at is not None:
        rn[drop_at] = r[drop_at] - drop
    return r, idx, 100.0 * np.cumprod(1 + rn)


def test_ex_dividend_day_is_added_back():
    r, idx, nav = _walk(drop_at=K_EX)
    e = _mini(nav.copy(), nav, idx)
    assert e["div"][X].iloc[K_EX] == pytest.approx(0.03)
    assert e["ret"][X].iloc[K_EX] == pytest.approx(r[K_EX])                            # 종가 −3%를 분배금으로 되돌려 지수 수익과 같다
    assert e["div"][X].drop(DAYS[K_EX]).fillna(0).abs().max() < 1e-12                   # 다른 날은 분배 없음
    assert bool(e["clean"][X].iloc[K_EX])


def test_nav_only_missing_day_does_not_make_false_dividend():
    r, idx, nav = _walk()
    nav2 = nav.copy()
    nav2[K_EX] = np.nan                                                                # NAV만 하루 빔(지수·종가는 있음)
    e = _mini(nav.copy(), nav2, idx)
    assert e["div"][X].fillna(0).abs().max() < 1e-12
    assert e["ret"][X].iloc[K_EX + 1] == pytest.approx(nav[K_EX + 1] / nav[K_EX] - 1)


def test_dividend_on_missing_close_day_carries_to_next_close_day():
    r, idx, nav = _walk(drop_at=K_EX)
    close = nav.copy()
    close[K_EX] = np.nan                                                               # 분배락 날 종가가 빔
    e = _mini(close, nav, idx)
    assert e["ret"][X].iloc[K_EX] == 0.0 and not bool(e["tradable"][X].iloc[K_EX])
    assert e["div"][X].iloc[K_EX + 1] == pytest.approx(0.03)
    assert e["ret"][X].iloc[K_EX + 1] == pytest.approx(nav[K_EX + 1] / nav[K_EX - 1] - 1 + 0.03)


def test_index_swap_day_is_not_compared():
    r, idx, nav = _walk()
    idx2 = idx.copy()
    idx2[K_EX:] = idx[K_EX:] * 2.0                                                     # 기초지수 교체: 이름·수준이 바뀜(NAV·종가는 그대로)
    names = ["가짜지수20"] * K_EX + ["가짜지수21"] * (len(DAYS) - K_EX)
    e = _mini(nav.copy(), nav, idx2, idx_name=names)
    assert e["div"][X].fillna(0).abs().max() < 1e-12
    assert e["ret"][X].iloc[K_EX] == pytest.approx(nav[K_EX] / nav[K_EX - 1] - 1)


def test_low_correlation_etf_gets_no_dividends():
    r, idx, nav = _walk()
    flat = np.full(len(DAYS), 100.0)                                                   # 종가·NAV는 안 움직이고 지수만 움직임
    e = _mini(flat.copy(), flat, idx)
    assert not e["clean"][X].any()
    assert e["div"][X].fillna(0).abs().max() == 0.0 and e["ret"][X].abs().max() == 0.0


# ---------------------------------------------------------------- 읽기 실패는 성공이 아님(빠진 해·달)

def test_missing_year_file_or_month_in_list_is_not_loaded():
    st = etf_store(etf_long())
    del st.frames["kr/etf_all/2013.parquet"]
    assert KR.kr_etf_load(None, st) == ({}, ["kr/etf_all/2013.parquet 없음"])
    px = px_store(px_long())
    del px.jsons["kr/px/manifest.json"]["2013-05"]
    s, bad = KR.kr_stock_load(None, px)
    assert s == {} and bad == ["kr/px/2013-05.parquet 목록에 없음"]
    assert KR.kr_etf_load(None, FS(jsons={"kr/etf_all/manifest.json": {"2012-01-02": "x"}}))[0] == {}   # 값이 숫자가 아닌 목록


# ---------------------------------------------------------------- 폐지·끊긴 줄·거래대금 0·휴장일 되풀이 줄

def test_delisted_and_gapped_etf_lines():
    def tw(df):
        df = df[~((df["code"] == "900001") & (df["date"] > "2013-05-31"))]
        return df[~((df["code"] == "900009") & df["date"].between("2013-04-15", "2013-04-19"))]
    e = load_etf(tw)
    assert "900001" in FE.etf_eligible(e, "2013-03-29") and "900002" not in FE.etf_eligible(e, "2013-03-29")
    assert "900001" not in FE.etf_eligible(e, D0) and "900002" in FE.etf_eligible(e, D0)    # 폐지 뒤엔 같은 지수 2위가 이어받음
    r = e["ret"]["900001"]
    assert r.notna().all() and (r[r.index > "2013-05-31"] == 0).all() and (r[r.index <= "2013-05-31"] != 0).any()
    g = e["ret"]["900009"]
    assert (g["2013-04-15":"2013-04-19"] == 0).all()
    assert "900009" not in FE.etf_eligible(e, "2013-04-17") and "900009" in FE.etf_eligible(e, "2013-04-22")


def test_zero_value_on_decision_day_is_not_eligible():
    def tw(df):
        df.loc[(df["code"] == "900001") & (df["date"] == D1), "value"] = 0.0
        return df
    assert FE.etf_eligible(load_etf(tw), D1) == ["900002", "900008", "900009", "900010"]


def test_repeated_holiday_line_is_dropped_from_calendar():
    h = pd.Timestamp("2013-05-06")

    def tw(df):
        prev = df[df["date"] == pd.Timestamp("2013-05-03")].assign(date=h)            # 휴장일 줄 = 앞 날 값 되풀이
        return pd.concat([df[df["date"] != h], prev], ignore_index=True)
    assert h in load_etf()["dates"] and h not in load_etf(tw)["dates"]


# ---------------------------------------------------------------- 상한가·하한가·거래정지 표시

def test_limit_flags_for_etf_and_stock():
    r, idx, nav = _walk()
    close = nav.copy()
    close[100:] *= 1.2                                                                 # 100일째 +20% 상한가
    close[200:] *= 0.8                                                                 # 200일째 −20% 하한가
    e = _mini(close, close.copy(), idx)
    b, s = KR.etf_flags(e, DAYS[100])
    assert not b[X] and s[X]
    b, s = KR.etf_flags(e, DAYS[200])
    assert b[X] and not s[X]
    b, s = KR.etf_flags(e, DAYS[150])
    assert b[X] and s[X]
    t = pd.Timestamp("2012-06-04")

    def tw(df):
        for code, col, v in (("900100", "high", 0.2), ("900110", "low", -0.2)):
            m = (df["code"] == code) & (df["date"] == t)
            df.loc[m, ["ret", col]] = [v, df.loc[m, "close"].iloc[0]]
        return df
    st = load_stock(tw)
    b, s = KR.stock_flags(st, t)
    assert not b["900100"] and s["900100"] and b["900110"] and not s["900110"] and b["900120"] and s["900120"]
    b, s = KR.stock_flags(st, D1)
    assert not b["900150"] and not s["900150"]                                         # 거래정지는 둘 다 못 함
    assert KR.limit_width("2015-06-12") == 0.145 and KR.limit_width("2015-06-15") == 0.295


# ---------------------------------------------------------------- 한국만·미국만 쉬는 날

def test_krw_table_merges_kr_only_trading_day_into_next_us_day():
    us_days = pd.bdate_range("2012-01-02", "2012-01-13").drop(pd.Timestamp("2012-01-04"))   # 미국만 쉬는 날 01-04
    kr_days = pd.bdate_range("2012-01-02", "2012-01-13").drop(pd.Timestamp("2012-01-09"))   # 한국만 쉬는 날 01-09
    us = pd.DataFrame({SPX: 0.0}, index=us_days)
    t = FE.krw_table(us, pd.Series(1000.0, index=us_days), pd.DataFrame({"K": 0.01}, index=kr_days))
    assert t["K"]["2012-01-03"] == pytest.approx(0.01)
    assert t["K"]["2012-01-05"] == pytest.approx(1.01 ** 2 - 1)                          # 01-04(미국 휴장) 수익이 01-05로 합쳐짐
    assert t["K"]["2012-01-09"] == 0.0                                                   # 한국 휴장 → 수익 0
    assert t["K"]["2012-01-10"] == pytest.approx(0.01)
    assert np.isnan(t["K"].iloc[0])
