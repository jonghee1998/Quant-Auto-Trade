# 데이터 소스와 비밀값

수집 코드: `quant/ingest/` · 매일 실행: `.github/workflows/ingest.yml`(한국시간 14:37, 수동 실행 가능).
수집 코드의 Python 패키지는 `requirements.txt` 하나로 설치한다(CI는 내려받기를 캐시하고 pytest를 병렬로 돌림, 2026-12-12).
비밀값은 GitHub → Settings → Secrets and variables → Actions → **Secrets**에만 넣는다. 없는 키의 소스는 건너뛴다.

| Secret 이름 | 소스 | 받는 데이터 | 무료 한도 |
|---|---|---|---|
| `DATABASE_URL` | Neon Postgres | 저장소(없으면 건수만 확인) | 무료 플랜 |
| `TIINGO_TOKEN` | Tiingo | 미국 ETF 일봉·수정주가, 긴 과거용 펀드(VFINX·VWIGX·VEIEX·FRESX·VFITX·VUSTX — 실험실 관문) | 시간당 50, 하루 1,000 |
| `FRED_API_KEY` | FRED | VIX, 원/달러, 금리, 물가, 실업률(발표일 포함) · 14차(설계 #314): OECD 월 3개월 금리 `IR3TIB01{CC}M156N`·CPI(17개국 — FRED가 이름을 바꿔 `{ISO3}CPALTT01IXNBM` → `CPALTT01{CC}M661S` 순으로 처음 있는 것을 `CPI_{CC}`로)과 일 환율 `DEX*`(독일·프랑스 등 옛 통화 DEX는 FRED에 없음) — 20차(설계 #380): 월 상품 수출 금액 `EXP_{CC}`(17개국 — `XTEXVA01{CC}M667N` 달러 원계열 → `M664N` 자국 통화 → `M667S`·`M664S` 계절 조정 순으로 처음 있는 것) — `lab-data` `oecd`(`quant/ingest/oecd.py`), R2 `macro/`(SHA-256), 발표 늦춤은 쓰는 쪽에서 | 넉넉함 |
| `DATA_GO_KR_KEY` | 공공데이터포털(금융위원회 주식·증권상품 시세) | 한국 주식·ETF 일봉 전 종목(T+1 13시) | 개발 하루 10,000 |
| (키 없음) | Westmetall 공개 표(`quant/ingest/sources.py` `westmetall_cu`) — LME 구리 현금가(달러/톤), 해마다 한 번 요청 | 시장 화면 '구리' 지표(`macro_series` `LME_CU`, 다음 날 반영). 가격은 LME 라이선스 대상이라 DB에만 저장하고 저장소·테스트·로그에 값을 남기지 않는다. 공식 API가 아니라 표 구조가 바뀌면 0건이 되므로 `points` 점검으로 본다 | 제한 안내 없음(해마다 1회 요청) |
| (키 없음) | 구글 뉴스 RSS — 한국 헤드라인 기본. 제목·언론사·시각만, 공식 API 아님 | 한국 시장 뉴스(홈) | 질의 4개/일 |
| `NAVER_CLIENT_ID`, `NAVER_CLIENT_SECRET` (선택) | NAVER API HUB 검색(뉴스) — 네이버 클라우드 콘솔에서 발급한 Client ID·Secret (예전 developers.naver.com 키는 안 됨) | 한국 시장 뉴스 | 하루 25,000 |
| `FINNHUB_TOKEN` | Finnhub | 미국 종목 뉴스 | 분당 60 |
| `KRX_API_KEY` | KRX OPEN API(openapi.krx.co.kr) | **2010-01-04~** 한국 전 종목 일별매매정보(사라진 종목 포함) — 2010~2019 백필용. 키 신청 **뒤 서비스별 이용신청도 따로** 해야 한다(유가증권·코스닥 일별매매정보, 10차부터 지수 'KOSPI 시리즈 일별시세정보'·증권상품 'ETF 일별매매정보' — 2026-12-02 승인). 비상업적 이용만·자료 재배포 금지 → 원자료는 R2에만 | 키 1개당 하루 10,000 |
| (키 없음) | 켄 프렌치 자료실(Kenneth R. French Data Library) | 미국 시장·팩터(규모·가치·모멘텀·수익성·투자·반전)·산업 10/12/17/30/49·정렬 포트폴리오 일·월 1926~, 국제·지역 팩터 1990~ — 대량 탐색 발견 자료(설계 #274). `lab-data` 워크플로 `french`. 받은 zip 그대로 R2 `ff/raw/<받은 날>/`, 긴 표 `ff/<이름>.parquet`, 판 고정 `ff/manifest.json`(SHA-256) · 나라별 수익은 꼬리 없는 묶음 zip(`F-F_International_Countries`·`_Wout_Div`, 안에 나라 `.Dat` 21개 — `french-bundle-probe`로 확인, 13차 #300) → `french-bundles`가 나라마다 'Mkt' 열만(달·연, 값 ÷100, −99.99 버림) `ff/<묶음 이름>.parquet`(iso·country 열 더함)에 · 배당수익률 정렬 `Portfolios_Formed_on_D-P`(달 판만, 13차 D1) · 14차(#314) 정렬 더함: 베타·분산(+일)·잔차 분산·E/P·CF/P·순발행·발생액, `6_Portfolios_ME_Prior_12_2`(+일) · 19차(#348, `round19.py`): 그릇 7개 = `12_Industry_Portfolios_daily`(BusEq·Enrgy·Money·Manuf)·`49_Industry_Portfolios_daily`(Chips)·`6_Portfolios_2x3_daily`(BIG HiBM)·`Portfolios_Formed_on_ME_Daily`(Lo 30), 맞춰 보기용 같은 이름 달 파일, ML 패널 49산업 + 6 Portfolios — 확인 R19C의 ETF 판은 DB 미국 ETF 수정 종가(SPY·QQQ·SOXX·XLE·XLF·XLI·IWM)와 R2 `us/etf_shares/px/SCHD`, 국내 실행(S2)은 R2 `kr/etf_all` | 제한 없음(파일 120개쯤 + 묶음 2개) |
| (키 없음) | JST Macrohistory(Jordà·Schularick·Taylor, macrohistory.net) | 17~18개 선진국 연 1870~2020: 주식 총수익·배당수익률·환율 등 — 13차(설계 #300) 긴 역사 부호 점검. `lab-data` `jst-probe`·`jst`, R2 `longrun/jst`(SHA-256). 비상업 이용 조건 | 제한 없음 |
| `SEC_USER_AGENT` | SEC EDGAR (키 없음) | 미국 재무(매출·영업이익·순이익·EPS·자본, 공시일 기준) | 초당 10회 · 값은 `앱이름 연락이메일` 형식 |

**KRX 백필 상태(2026-11-30)**: 2010-01 ~ 2019-12 **완료**(120개월 · 거래일 2,466 · 줄 5,007,190). 2020년 이후는 계속 공공데이터포털 몫이고 `krx_backfill.py`는 그 달을 건드리지 않는다. 다시 돌려도 받아 둔 달은 건너뛴다.

정정공시 대조 범위: 2026-11-30 실행은 DB `fundamentals`(화면용) 기준이다. 실험실이 읽는 R2 `kr/fund` 전 종목 대조는 `kr-data` task=revisions-r2(전체·시총 501위 아래 따로) — 5차 관문 G4. 결과(실행 46421669232, 사라진 회사 포함): 누수 가능 0.43% · 501위 아래 0.40%. **OpenDART 공시 목록의 법인 구분(`corp_cls`)은 '지금' 기준이라 상장폐지된 회사는 E(기타)다 — 구분을 걸면 사라진 회사의 공시가 통째로 빠진다. 걸지 말고, 종목코드가 있었던 회사로 거른다**(`revisions.filings(keep=…)`).

OpenDART 회사 코드 파일(`corpCode.xml`) 재시도 규칙(`dart.corp_codes`, 2026-12-23): 다시 하는 경우는 연결 실패·시간 초과·429·5xx뿐이고, 그 밖의 상태(400·403 등)와 200인데 ZIP이 아니거나 모양이 다르거나 상장 회사 0곳인 응답은 다시 하지 않고 바로 실패한다(키 오류를 되풀이해 묻지 않음). 횟수는 처음 1번 + 다시 4번(요청 최대 5번), 쉼은 5·15·30·60초(`dart.CORP_WAITS`). 적용: 주간 백필(`fund_backfill`)과 정정공시 대조(`revisions`)는 이 긴 규칙, 매일 수집(`dart.jobs`)은 기존 2번·2·4초(실패가 이어지면 작업마다 다시 받아 20분 예산을 쓰므로). 한계: 연결 시간 초과 10초면 약 2분 40초, 읽기 시간 초과 60초면 약 7분까지만 버틴다. 더 길게 막히면 그 연도 잡은 실패하고 다음 실행에서 다시 받는다. 마지막 오류 글은 종류만(`opendart: 연결 실패(...)`·`opendart: HTTP 503`) 남기고 주소·키는 넣지 않는다.

한국 재무 백필은 **2015 사업연도부터**(`fund_backfill.FIRST_YEAR`). OpenDART 다중회사 주요계정이 그 전은 주지 않는다. 2015~2018은 `kr-data` task=fund, years=2015-2018로 받는다(`kr-fund-backfill` 워크플로의 연도 목록은 2019~라서).

**2011~2015 재무(XBRL 원본 경로, 6차 설계 #188)** — `kr-data` task=fund에 2011~2016 연도를 주면 API 대신 이 경로로 간다:
- `reports=0`: 자료 관문 점검만(`fund_old.probe` — 층마다 150건, 수익 계산 없음). 2016년부터의 연도에 `reports=0`을 주면 같은 점검에 API 값과 맞춰 보기가 붙는다(파서 검증).
- `reports=N`(1 이상): XBRL 원본에서 재무를 만든다(`fund_xbrl.build_year`, 연도마다 이번 실행의 OpenDART 호출 상한 N×100 — 하루 2만 건 한도를 나눠 쓴다. 다시 돌리면 이어서 한다). 2015·2016은 API 파일이 이미 있어 kr-data에서는 XBRL로 간다(이음새 G1 확인용). 권장: `years=2011-2016`, `reports=35`를 끝날 때까지 하루 한 번.
  대상은 **원본** 보고서만(정정 제외), 접수한 달에 상장 중이고 2011~2019 어느 달이든 후보 크기였던 **비금융** 회사(`corps.json`).
  결과는 R2 `kr/fund_xbrl/filed-<접수 연도>.parquet`(API 줄과 같은 열 + `source='xbrl'`·`variant`), 진행은 `progress-<접수 연도>.json`.
  **원본의 숫자 사실 전부**(부문별처럼 다른 차원이 붙은 것만 빼고)도 `kr/fund_xbrl/facts/<접수 연도>/<조각>.parquet`에 남긴다 — 현금흐름·부채 같은 다른 계정이 필요해도 DART에서 다시 받지 않는다(받는 데 하루 넘게 걸린다).
  **실험실은 이 파일을 저절로 읽지 않는다** — 6차가 `fund_xbrl.load`로 명시해 불러온다.

**잠정실적 공시 날짜(7차 설계 #221, K7_NOPRE 전용)** — `kr-data` task=fund, `years=2017-2017`, `reports=0`: OpenDART 거래소공시(I) 가운데 제목에 '잠정'과 '실적'이 함께 든 공시의 **날짜만** 회사별로 2011~2025 전부(`events.fetch_prelim`, 이어서 받음, 한도 020이면 멈춤).
  대상은 XBRL 대상 회사 ∪ 2020~2025 후보 크기였던 비금융 회사(`kr/disclosures/corps.json`). 결과 `kr/disclosures/prelim-<접수 연도>.json`({고유번호: [접수일]}), 진행 `prelim-progress.json`.

재무 갱신 표시: 새 공시를 다시 받는 주간 실행(`kr-fund-backfill`)이 남김없이 끝나면 `kr/fund/refreshed-<연도>.json`에 날짜를 남긴다. 주문 없는 장부(`docs/LEDGER_EVAL.md`)는 신호일 뒤에 이 표시가 생겨야 그 달을 적는다. **`kr-fund-backfill.yml`의 연도 목록은 2030까지 적혀 있다 — 2031년 전에 사람이 연도를 더해야 한다.**
장부는 시세 확정도 기다린다: 신호 달의 월말 시세와 다음 달 첫 거래일(체결일) 시세가 확정되기 전에는 그 달을 적지 않는다(`quant/kr/ledger.py`의 `px_ready` — manifest의 `asked_through`와 휴장일 달력으로 판단하고, 기록이 없거나 못 읽으면 기다린다). ① 기록 중 끊긴 달: 요약 json이 '적힌 달'의 표시라 마지막에 쓰고, json 없이 표만 남은 달은 다음 실행이 새로 계산한 표로 바꿔 이어 적는다. ② 시세 읽기: 종목 고르기 창(48개월) 안에서 manifest에 빠진 달이 있거나, manifest에는 있는데 그 달 parquet이 없거나 비었으면 적지 않고 실패한다(manifest 첫 달이 창 시작보다 늦은 것은 허용). ③ 오래 밀린 달: 처음 비어 있는 달의 월말에서 20일(`OVERDUE_DAYS`)이 넘게 지나면 로그에 달 이름을 남기고 실패한다(20일 안의 기다림은 정상). ④ R2 키가 없으면 장부를 적을 수 없으므로 실패다. ⑤ `DATA_GO_KR_KEY`만 없으면 시세 받기만 건너뛰고 장부는 확인해 그 결과를 따른다. 실패는 모두 `quant/kr/backfill.py`의 종료 코드 1이다. 이 종료 코드는 kr-backfill.yml 실행 단계에 set -o pipefail이 들어가야(PM PR) 실행 결과에 나타난다.

`OPENDART_KEY`는 재무 수집(`quant/kr/fund_backfill.py`)과 정정공시 대조(`quant/kr/revisions.py`)가 같이 쓴다.

HTTP 실패 기록(로그·`ingest_runs.error`)에는 소스 이름·HTTP 상태·응답 속 대문자 오류 코드(최대 3개)만 남고, 응답 본문과 요청 값(키)은 남지 않는다(`quant/ingest/http.py`: 본문을 먼저 가린 뒤 코드를 뽑고, 키 조각과 겹치는 코드는 버린다).
공공데이터포털 시세 응답(지수·종목·ETF)은 `quant/ingest/sources.py`의 `kr_page` 한 곳에서 읽는다: header의 결과 코드가 '00'이 아니면 실패(메시지에는 소스 이름과 결과 코드만 — `resultMsg`·본문은 남기지 않음)이고, '03'(자료 없음)은 1쪽일 때만 빈 결과다. totalCount가 없거나 숫자가 아니면 실패이고, 줄 수가 totalCount보다 모자라 목록이 잘린 응답도 실패다. 2쪽부터 1쪽과 totalCount가 달라지면 실패이고, totalCount 0은 1쪽일 때만 휴장일로 본다 — 읽기 오류를 '자료 없음'이나 성공으로 치지 않는다.

뉴스 응답 읽기: 네이버·구글 뉴스·Finnhub 뉴스는 응답 모양을 먼저 본다. 네이버는 `items`가 목록인 객체, Finnhub은 목록, 구글은 맨 위가 `rss`이고 그 아래 `channel`이 있는 XML이어야 하며, 어긋나면 '응답 모양 이상'으로 그 작업만 실패한다(메시지에는 소스 이름만 — 본문·키는 남기지 않음). 기사 한 줄의 주소·제목(태그와 끝 언론사를 뗀 뒤)·게시 시각을 못 읽으면 그 줄만 버리고 나머지는 저장한다. 다만 버린 줄이 남긴 줄보다 많으면 필드 이름이 바뀐 것으로 보고 실패다(같으면 통과). 시간대가 없는 게시 시각은 UTC로 보고, 저장 값은 언제나 시간대가 있는 시각이다. 빈 목록은 함수에서는 빈 결과 그대로이지만, 수집(run)에서 구글·네이버와 Finnhub 시장 전체 뉴스가 0건이면 ingest_runs를 partial로 남기는 점검('0건(질의가 막혔거나 응답이 바뀌었을 수 있음)')이다. Finnhub 종목 뉴스의 빈 목록은 주말·연휴에 정상이라 점검이 아니다.

FRED 매일 수집의 `observation_start`는 `quant/ingest/sources.py`의 `fred_start`가 계열마다 정한다(언제나 `min(start, 계산값)`이라 긴 백필은 짧아지지 않음). 신문 기사 지수 `USEPUINDXD`·`WLEMUINDXD`는 뒤에 값이 고쳐져 창을 넓히면 고쳐진 값이 '다음 날 알던 값'(release_date = 기준일 + 1일)을 덮으므로 `start` 그대로(5일)이다. 나머지 일간 계열(`DEXKOUS`·`DTWEXBGS`·`DCOILWTICO`처럼 한 주 치가 한꺼번에 나오는 것 포함)은 45일 창인데, 이 계열들은 뒤에 값이 고쳐지는 일이 드물다는 가정이다(고쳐지면 그 값이 '7일 뒤 알던 값'을 덮을 수 있는 위험을 받아들임. 고쳐지는 계열이 확인되면 `FRED_REVISED_DAILY`에 더한다). 월간·주간·목록에 새로 더해질 모르는 계열은 200일 창이다. FRED 응답이 dict가 아니거나 `observations`가 없거나 목록이 아니거나 원소가 dict가 아니면 `HttpError('fred: 응답 모양 이상')`로 실패하고(본문은 남기지 않음), `observations`가 빈 목록이면 신문 지수 둘을 뺀 계열은 `ingest_runs`가 success가 아니라 partial로 남는다(신문 지수는 5일 창에서 0건이 정상). 창을 넓히기 전에 놓친 값은 머지 뒤 첫 매일 수집이 창 안에서 스스로 채운다.

미국 수정계수 이어 고치기(`quant/ingest/store.py`의 `rescale_us_adj`): Tiingo의 수정 종가(adjClose)는 배당·분할이 생길 때마다 과거 전체가 바뀌는데 매일 수집은 최근 줄만 다시 받으므로, 그대로 두면 옛 줄의 `prices_daily.adj_factor`가 옛 기준에 남아 창 경계에서 가짜 등락이 생긴다. 배당·분할은 그 전 날들의 계수를 모두 같은 배수로 바꾸므로, 새 응답과 DB가 겹치는 가장 이른 날의 (새 계수 ÷ 옛 계수)를 그보다 이른 모든 줄에 곱하고 새 줄을 저장한다(한 트랜잭션, 종가 등 다른 칸은 그대로). 이를 위해 종목마다 마지막 저장일보다 60일(`ADJ_OVERLAP_DAYS`) 앞부터 받는다 — 요청은 종목당 1회 그대로이고, 수집이 멈춘 동안 빈 줄과 최근 구간에 이미 생긴 어긋남도 첫 실행이 고친다. 겹치는 날이 없음, 배당·분할이 있는데 응답에 저장된 날이 빠짐, 수정 종가를 못 읽음(`tiingo_daily(strict_adj=True)`), 0건은 그 종목만 `failed`로 남고 계수도 줄도 바뀌지 않는다. 고친 줄이 있으면 로그에 '수정계수 이어 고침 N줄'이 붙는다(점검 건수에는 넣지 않음). 이미 어긋난 구간이 60일보다 길면 `ingest` 워크플로를 수동 실행해 days=400·sources=tiingo로 고친다.

한국 수집 명령(`quant.kr.fund_backfill`·`krx_backfill`)의 종료 코드: 오류·한도(OpenDART 020·010·800, 연결 실패, KRX HttpError, 통째로 빈 달)로 멈추면 1, 이번 실행 몫(limit·호출 상한)을 다 쓰고 남은 것이 있으면 0, 키 없음 건너뜀 0이다. 개황은 013(자료 없음)만 '개황 없음'으로 저장하고 그 밖의 오류는 저장하지 않으며, 저장된 세 칸(업종 코드·시장 구분·결산월)이 모두 빈 줄은 예전 오류로 굳은 것일 수 있어 다음 실행에서 새 회사 다음 순서로 다시 묻고, 계속 013인 앞쪽 빈 줄이 뒤쪽을 막지 않게 마지막으로 물은 위치(`kr/corp-retry.json`, 조각이면 `kr/corp/<i>-retry.json`)부터 돌려 가며 묻는다(로그·반환값에 다시 물음·채워짐·여전히 빔 건수). 회사 개황을 읽는 곳(`quant.kr.run.load_all`·`fund_old.sectors`)은 모두 `fund_backfill.corp_merged`로 `kr/corp.parquet`와 `kr/corp/0~7.parquet`를 합쳐 회사마다 한 줄을 고른다: 업종 코드 있는 줄 > 시장 구분·결산월만 채워진 줄 > 빈 줄, 같은 등급이면 뒤 파일이고, 없는 파일·0줄 파일·code 열이 없는 파일만 건너뛰며 읽기 예외는 그대로 올린다. 개황을 받는 실행은 받기 전에 '회사 개황 겹침 점검' 한 줄(여러 파일에 있는 회사·값이 다른 회사·옛 규칙이면 빈 줄이 이긴 회사·옛 규칙과 업종 코드가 다른 회사 건수)을 찍고, 점검이 실패하면 '겹침 점검 못함(예외 종류)'만 찍고 받기를 계속한다(종료 코드에 영향 없음, 저장 자료를 바꾸지 않음). 개황을 나눠 받는 조각은 목록에서의 순서가 아니라 종목 코드의 해시(`fund_backfill.shard_of`)로 정해 상장사가 늘거나 줄어도 다른 회사의 조각이 바뀌지 않고, 이미 받았는지는 자기 조각 파일이 아니라 합친 표로 판단한다. 예전 순서 배정 때문에 조각 파일에 쌓인 다른 조각의 줄은 지우지 않으며, 위 합쳐 읽는 규칙이 회사마다 한 줄을 고른다. KRX 백필은 하루의 두 시장 중 한쪽만 비면 오류로 치고, 응답에 아는 키(`OutBlock_1`·`outBlock_1`·`output`)가 하나도 없으면(오류 응답 포함) 휴장일이 아니라 응답 모양 이상(HttpError)이다 — 세 키가 모두 없을 때 빈 목록이 되는 것은 응답이 완전히 빈 `{}`이고 달력(`quant/kr_calendar.py`)이 그날을 휴장이라고 할 때뿐이며(공용 `quant.ingest.krx.out_block`), 두 시장이 모두 빈 목록인 날은 휴장일로 둔다(한 달이 통째로 비면 종료 코드 1).
KRX 지수·ETF 매일 받기(`quant.kr.krx_index`, `run_all`): 달력이 거래일이라고 하는 날(2024~2027)은 값 검사를 통과해야 '받은 날'이다 — 지수는 '코스피 200' 줄의 종가가 값, ETF는 069500 줄의 종가·NAV가 값이고 거래대금이 0보다 크며 (종가, 거래대금)이 prev(그날보다 앞선 날 가운데 069500의 종가가 값이고 거래대금이 0보다 큰 가장 늦은 줄, NAV 조건 없음, 이번 run의 받은 줄과 저장된 해마다 parquet을 합쳐 찾음 — `round10.etf_trading_days`와 같은 기준)와 같지 않을 것(같으면 앞 날 되풀이). 원본 줄은 있는데 읽은 줄이 0이면(필드 이름이 바뀐 셈) HttpError. 거래일인데 비었거나 값 검사에 못 미친 날이 last에서 7일 안이면 manifest에 적지 않고 거기서 멈춘다(`stopped: not_ready`, `wait`=그 날, 종료 코드 0 — 장부는 그 전날까지 적는다). 7일 이상 지났으면 임시휴장일일 수 있어 보류하고, 뒤에 '받은 날'(거래일 값 검사 통과)이 나오면 0으로 적되 etf·etf_all은 먼저 `kr/idx/manifest.json`으로 교차 확인한다(지수 값 0이면 휴장 확인 → 0으로 적고 '거래일인데 줄 없는 날 k일을 휴장으로 적음' 건수 로그, 지수가 줄을 준 날(양수)이나 manifest에 없는 날은 ETF가 7일 넘게 비어도 휴장으로 적지 않고 `stale`). 받은 날이 안 나오면(휴장일 줄만 있는 경우 포함) 보류한 날을 적지 않고 `stale`. 지수에서 7일 이상 지난 날에 줄은 있는데 '코스피 200' 종가가 비면 보류 없이 즉시 `stale`. 지수 확인(etf·etf_all): 이번 run에서 새로 받는 거래일이 값 검사를 통과했는데 지수 manifest의 그날이 0이면 지수가 거래일을 휴장으로 굳힌 것이므로 그날을 저장하지 않고 `stale`로 끝내며(종료 코드 1) 지수 manifest의 0을 지워 다음 실행의 idx가 다시 묻게 한다(이미 저장된 옛 ETF 날은 다시 검사하지 않음). 달력 밖 연도(2028~)는 값 검사를 하지 않지만 원본 줄은 있는데 읽은 줄이 0이면 HttpError로 멈춘다. 호출 상한은 `stopped: calls`(종료 0, `wait`=가장 이른 보류 날 또는 아직 안 부른 가장 이른 날). `run_all`은 idx가 `wait`를 돌려주면(not_ready·stale·calls·HttpError) 이어지는 etf·etf_all을 그 하루 전까지만 받게 한다(ETF만 앞서가 장부 달력 `round10.kr_calendar`에 지수 없는 날이 들어가지 않게). 종료 코드는 stale이나 HttpError가 하나라도 있으면 1, 그 밖(정상·calls·not_ready)은 0. 새 환경변수 없음.

한국 시세 백필(`quant/kr/backfill.py`, R2 `kr/px`)은 끝난 달을 월말 + 10일까지 다시 받아 확정한다(manifest의 `asked_through`에 그 달을 받은 실행이 물어볼 수 있던 마지막 날을 적는다). 오류로 멈춤·지난 달 전체 빈 응답·덮어쓰기 보호·장부 실패가 하나라도 있으면 종료 코드 1로 끝난다. 워크플로(`kr-backfill.yml`·`kr-fund-backfill.yml`)의 run 단계는 `set -o pipefail`로 시작해 `tee`가 파이썬 실패(종료 코드 1)를 가리지 않는다(2026-12-23 PM PR 반영). 저장된 날이 새 응답에 없으면 그 달을 덮어쓰지 않는다 — 이 보호에 걸린 달은 사람이 응답을 확인한 뒤 R2의 그 달 파일과 manifest 항목을 지우면 다시 받는다.
매일 도는 수집(`quant/ingest/run.py`)·요약(`quant/snapshot.py`)과 브리프·실험실·한국 종목·장부 명령은 DB 접속을 `quant/dbconn.py`로 열고, `quant/ingest/`의 점검 명령은 접속을 감싸 종류만 찍는다. 어느 쪽이든 접속이 실패하면 'DB 연결 실패(예외 종류)'만 남기고 접속 오류 원문(호스트·사용자 이름)은 로그에 남기지 않는다(`quant/` 전체를 `tests/test_dbconn.py`가 확인).
수집 도중 DB 연결이 끊기면(Neon 무료 DB는 5분쯤 요청이 없으면 잠들며 열어 둔 연결을 끊는다 — 공시처럼 한 작업이 5분 넘게 걸릴 때. 2026-12-13·11-30 실패 원인) `run.py`가 새로 연결해 그 작업의 저장부터 다시 한다(로그 'DB 연결이 끊겨 다시 연결함', 끝에 횟수). 한 실행에서 최대 5번까지만 다시 붙고, 연결이 멀쩡한데 저장이 실패한 경우(자료 문제)는 다시 연결하지 않고 그 작업만 실패로 남긴다(`dbconn.is_lost`, 테스트 `tests/test_ingest.py`).

대상 목록: `quant/ingest/universe.py`. 품질 점검(중복·고가<저가·하루 ±50% 급변·미국 시세의 NYSE 휴장일 행·관측 구간 안의 빠진 거래일·한국 시세의 KRX 휴장일 행(날짜별 묶음)·관측 구간 안의 빠진 거래일(2024~2027, quant/kr_calendar.py))은 `ingest_runs`에 `partial`로 남긴다. 전 종목 일별 수집은 토·일을 요청하지 않음(휴장 평일은 요청하고 빈 응답으로 판단).

시세 표 점검(`quant/ingest/prices_check.py`, 읽기만): 전체 이력의 미래·주말·휴장일 행, 고가<저가, 유한한 양수가 아닌 가격·조정계수(0 이하·NaN·무한대), 음수·NaN·무한대 거래량, 출처(US tiingo·KR data.go.kr) 위반 건수, 멈춤 기준(주말·휴장일 행을 뺀 마지막 거래일 뒤 평일 3일 초과), 최근 구간(그 시장 현지 since 00:00~지금)에 시작한 ingest_runs의 failed 건수. 달력 지원 연도(quant/market_calendar.py·quant/kr_calendar.py) 밖 날짜는 판정하지 않고 참고로만 센다.

점검 실행: `python -m quant.ingest.prices_check --days 7`(출력은 건수·날짜·항목 이름·예외 종류 이름뿐, --days는 최근 행 수와 수집 기록 구간에만 적용, 종료 코드 정상 0·점검 1·인자 오류 2·DATABASE_URL 없음 0).

**뉴스 표 점검**: `quant/ingest/news_check.py`(읽기만, 제목·주소·언론사·티커·dataset·error 없이 건수·날짜·고정 출처 이름만)가 `news` 행을 시장별로 센다. news 표에 시장 열이 없어 출처(source)로 나눈다 — KR `google_news`·`naver`, US `google_news_en`·`finnhub_market`·`finnhub`. 위반 열: 게시 시각이 지금+10분보다 미래(`future`), `url_hash`가 32자리 소문자 16진수가 아님(`bad_hash`), 주소가 http(s)가 아니거나 호스트가 비었거나 주소 어디든 공백 글자가 있음(사용자 정보·IPv6 대괄호 호스트도 위반, `bad_url`), 제목이 비었거나 공백 글자뿐(`empty_title`), `finnhub` 행의 빈 티커 배열이나 `^[A-Z0-9.-]{1,10}$`가 아닌·NULL 티커(`bad_tickers`; 같은 url이 다시 오면 저장이 티커만 합치므로 finnhub이 아닌 행의 티커는 위반 아님). 두 시장 출처 밖 행(`bad_source`)은 `--markets`와 무관하게 시장 점검 뒤 'ALL' 줄에서 한 번 센다(출처 이름은 출력하지 않음). **필수 출처**(키 없이 늘 도는 KR `google_news`·US `google_news_en`)는 지금 이하 행이 없으면 '출처 없음', 마지막 게시가 72시간을 넘게 지나면 '새 기사 멈춤'이다 — 이것은 '그 출처 이름으로 저장된 새 기사 없음'을 뜻하며, 같은 url이 다른 출처로 먼저 들어오면 생길 수 있어 수집 실패와 같지 않다. **선택 출처**(키가 있을 때만 도는 `naver`·`finnhub`·`finnhub_market`)는 0행이거나 오래된 행만 있어도 문제로 세지 않고 줄에 '선택'으로 표시만 한다. 최근 구간 `ingest_runs` failed 건수를 '최근 수집 실패'로 센다(KR = `naver`·dataset이 `en:`으로 시작하지 않는 `google_news`, US = `finnhub`·dataset이 `en:`으로 시작하는 `google_news`). 시장마다, 그리고 전역 점검도 따로 읽기 전용 스냅샷(repeatable read, read only)에서 읽어 한 줄 안의 숫자가 같은 시점이다. 매일 워크플로에는 아직 연결하지 않았다.

뉴스 점검 실행: `python -m quant.ingest.news_check --days 7`(출력은 건수·날짜·항목 이름·예외 종류 이름뿐, --days는 최근 행 수와 수집 기록 구간에만 적용, 종료 코드 정상 0·점검 1·인자 오류 2·DATABASE_URL 없음 0).

**화면 요약 점검**: `quant/ingest/daily_brief_check.py`(읽기만, 요약 문구·payload 값·종목 코드·가격 없이 건수·날짜만)가 화면이 읽는 `daily_brief` 표를 센다. 기준 날짜는 미국 시간대(America/New_York) 오늘이다(`quant/snapshot.py`가 마지막 미국 시세 날짜로 저장하므로). 최근 구간은 오늘-(days-1)일부터 오늘까지(양끝 포함) 행 수다. 위반 열: 오늘보다 미래 날짜(`future`, 화면은 미래 행도 가장 큰 날짜로 보여 준다), payload가 객체가 아니거나 `quotes`가 배열이 아니거나 `summary`가 문자열이 아님(`unreadable`, `lib/payload.ts` fromPayload의 첫 형식 검사와 같은 규칙 — 화면은 '요약 없음'), 그 검사는 통과했지만 `universe` 배열 원소에 JSON null이 있음(`universe_null`, 화면 변환이 예외를 내 'DB 연결 실패'로 보임), payload의 summary와 summary 열이 다름(`summary_mismatch`, unreadable 행 제외), payload 객체에 `asOf`가 있는데 문자열이 아니거나(숫자·JSON null·객체 — 화면은 '—') 그 행 날짜의 ISO `YYYY-MM-DD`와 다름(`bad_asof`, 세션 DateStyle과 무관하게 `to_char`로 비교), 그날 미국 현지 0시보다 먼저 만든 요약(`early`). 화면이 실제로 읽는 가장 큰 날짜 행(미래 포함)이 형식 탈락이면 '화면 행 형식 탈락', universe null 원소면 '화면 행 universe null 원소'를 더한다. 두 형식 검사는 화면 변환 규칙의 전부가 아니다 — 첫 형식 검사와 universe 배열의 null 원소만 보며, 배열이 아닌 universe(객체·JSON null·문자열·키 없음)는 화면처럼 빈 목록으로 보고, `breadth` 값(예: `{"toString":null}` 객체)의 숫자 변환 예외나 그리기 단계 예외는 잡지 못한다(범위 밖). 오늘 이하 마지막 요약일 뒤 평일이 3일을 넘으면 '멈춤'(평일 3일은 정상, 오늘 이하 요약이 없으면 '멈춤(마지막 요약일 없음)'), 오늘 이하 미국 시세(`prices_daily`·`instruments` US) 최신일이 마지막 요약일보다 뒤면 '요약이 시세보다 늦음'이다. daily_brief 기록은 `ingest_runs`에 남지 않아 수집 기록은 보지 않는다. 한 읽기 전용 스냅샷(repeatable read, read only)에서 읽는다. 매일 워크플로에는 아직 연결하지 않았다.

화면 요약 점검 실행: `python -m quant.ingest.daily_brief_check --days 7`(출력은 건수·날짜·항목 이름·예외 종류 이름뿐, --days(1~89)는 최근 행 수 구간에만 적용, 종료 코드 정상 0·점검 1·DB 연결 실패 1·인자 오류 2·DATABASE_URL 없음 0).

**상세 표 점검**: `quant/ingest/detail_check.py`(읽기만, 키 이름·종목 코드·data 값·payload 값·요약 문구 없이 건수·날짜만)가 종목·지표 상세 화면이 읽는 `item_detail` 표(`lib/detail.ts`, 키는 종목 `시장:코드`·지표 `Q:id`)를 센다. 기준 날짜는 미국 시간대(America/New_York) 오늘이고 최근 구간은 오늘-(days-1)일부터 오늘까지(양끝 포함)다. 전체 표 집계(항상): 키가 `^(US|KR|W):[A-Za-z0-9._^-]{1,20}$`도 `^Q:[A-Za-z0-9_-]{1,30}$`도 아님(`bad_key`), data가 객체가 아니거나 `data.chart`가 배열이 아님(`unreadable`, `lib/detail.ts`와 같은 규칙 — 화면은 상세 없이 보임), 오늘보다 미래 날짜(`future`). 화면 목록은 `daily_brief`의 가장 큰 날짜 행(미래 포함, `lib/source.ts`와 같음) payload의 `universe`(객체이면서 market·code가 문자열인 원소 → `market:code`)와 `quotes`(객체이면서 id가 문자열인 원소 → `Q:id`)다. 그 화면 키 기준으로 상세 날짜가 화면 요약일보다 이르면 '상세가 요약보다 오래됨 k개'(`quant/snapshot.py`가 '상세 실패'만 출력하고 종료 코드 0으로 끝난 경우), 늦으면 '상세가 요약보다 앞섬 k개', 화면 키가 1개 이상인데 전부 상세 행이 없으면 '상세 전부 없음', 표가 비었는데 화면 키가 있으면 '행 없음'이 **점검**이다. **참고**(정상): 일부 없음(시세 없는 종목은 상세를 만들지 않음), 목록 밖(예전 목록의 남은 행 — 화면은 목록에 없는 종목을 보여 주지 않음), '화면 요약 없음'. 목록 비교 전체를 건너뛰는 두 경우(참고, daily_brief 점검 몫 — 전체 표 집계는 그대로): 화면 요약 행의 payload가 객체가 아니거나 `quotes`가 배열이 아니거나 `summary`가 문자열이 아님('화면 목록 못 읽음'), 그게 아니면서 `universe` 배열에 JSON null 원소가 있음('화면 목록 null 원소' — 화면 변환이 예외를 내 샘플 화면으로 대체되어 상세 링크가 없다). 지표 쪽만 건너뛰는 경우(참고): `quotes` 배열에 JSON null 원소가 있으면('지표 목록 null 원소' — 지표 화면의 `quotes.find`가 예외를 냄, 위치는 구분하지 않음) 지표 키를 만들지 않고 `Q:` 상세 행은 오래됨·앞섬·목록 밖에도 세지 않으며 종목 비교는 그대로 한다. 배열이 아닌 `universe`는 빈 목록으로 본다. 범위: 화면 목록 규칙은 이 세 형식 검사만 따른다 — `lib/payload.ts`의 `Number(br.above)`·`Number(br.total)` 같은 다른 변환 예외나 그리기 단계 예외로 화면이 샘플로 바뀌는 경우는 잡지 못하며, 그때도 목록 비교를 계속하므로 오래됨·전부 없음 판정이 실제 화면과 다를 수 있다. SQL 결과 열은 건수·불리언·`to_char(…, 'YYYY-MM-DD')` 텍스트 날짜뿐이라 날짜는 세션 DateStyle과 무관하게 ISO로 읽는다(날짜 비교는 SQL 안에서 date 형으로). 한 읽기 전용 스냅샷(repeatable read, read only)에서 읽는다. 매일 워크플로에는 아직 연결하지 않았다.

상세 표 점검 실행: `python -m quant.ingest.detail_check --days 7`(출력은 건수·날짜·항목 이름·예외 종류 이름뿐, --days(1~89)는 최근 행 수 구간에만 적용, 종료 코드 정상 0·점검 1·DB 연결 실패 1·인자 오류 2·DATABASE_URL 없음 0).

**종목별 시세 점검**: `quant/ingest/coverage_check.py`(읽기만)가 매일 수집 대상 종목마다 `prices_daily`의 마지막 날짜를 건수·날짜로만 본다. 대상은 미국 `US_ETFS`·`US_STOCKS`(중복 제거, `quant/ingest/universe.py`)와 한국 `KR_INDEXES`(`quant/ingest/sources.py`)이고, `US_HISTORY`는 긴 백필(days ≥ 365) 때만 받으므로 뺀다. 종목별 마지막 날짜는 유효일 — 그 시장 현지 오늘 이하·주말 아님·확인된 휴장일(달력 지원 연도 안에서 `is_us_session`/`is_kr_session`이 거짓인 평일) 아님 — 중 마지막 날이며 날짜 개수 제한 없이 본다(휴장일은 SQL 안에서 먼저 빼므로 휴장일 행이 몇 개 쌓여도 그 앞 유효일이 잘리지 않고, 같은 규칙 함수 `prices_check.last_trading_day`를 한 번 더 적용한다. 달력 밖 평일은 확인할 수 없어 유효일로 본다). 기준일은 대상들의 마지막 날짜 중 가장 최근 날이다. 유효 마지막 날짜가 없는 대상은 '없음', 기준일보다 평일 3일 넘게 뒤처진 대상은 '뒤처짐'(마지막 날짜·평일 수)으로 **점검**이다. 대상 전부 행이 없으면(또는 유효 평일 행이 없으면) 대상 전부를 '없음'으로 센다 — 대상 밖 종목 행은 기준일에도 출력에도 쓰지 않는다. 대상이 비면 문제 0(참고 '대상 없음'). 각 목록은 10개까지 쓰고 나머지는 '외 m개'다. 휴장일·미래·주말 행 자체의 개수와 값 규칙은 위 시세 점검(prices_check) 몫이라 여기서 세지 않는다. 출력 제한: SQL은 종목 코드와 `to_char(max(date), 'YYYY-MM-DD')` 텍스트만 고르며(가격·거래량·이름·source 없음), 출력에 나오는 코드는 저장소 상수의 공개 시장 코드(대상)뿐이다. 예외는 종류 이름만 쓴다. 매일 워크플로에는 아직 연결하지 않았다.

종목별 시세 점검 실행: `python -m quant.ingest.coverage_check --days 7`(시장마다 '대상 N개, 기준일, 최근 days일 안에 마지막 날짜가 있는 대상 r개' 한 줄과 '합계: 정상 a, 점검 b', `--markets`는 KR,US 중 쉼표로, `--days`(1~89)는 최근 대상 수 구간에만 적용, 종료 코드 정상 0·점검 1·DB 연결 실패 1·인자 오류 2·DATABASE_URL 없음 0).

저장 공간 점검 실행: `python -m quant.ingest.storage_check`(읽기만, public 표·구체화 뷰마다 이름·`pg_total_relation_size` 크기·`pg_class.reltuples` 추정 행 수만 카탈로그에서 읽고 값 열은 읽지 않음 — 관계 기준은 데이터 상태 화면 합계와 같은 public·relkind 'r','m'; 합계와 큰 표 5개를 쓰고 합계가 무료 512MB의 80% 이상이면 점검, 넘으면 '무료 한도 넘음'도 더함; 종료 코드 정상 0·점검 1·DB 연결 실패 1·인자 오류 2·DATABASE_URL 없음 0).

**점검 한 번에**: `python -m quant.ingest.checks --days 7`(읽기만)이 위 아홉 점검을 연결 하나로 prices → news → fundamentals → filings → daily_brief → runs → detail → coverage → storage 순서로 차례로 돌린다(`quant/ingest/checks.py`, 각 모듈의 run만 부르고 시장은 각 모듈 기본값). 각 점검 앞에 `[이름]` 한 줄을 쓰고 rollback으로 앞 점검의 읽기 트랜잭션을 닫으므로 news·fundamentals·daily_brief·runs·detail의 스냅샷은 앞 점검 뒤에도 트랜잭션 첫 문장이다(detail은 끝에 스스로 rollback하고, coverage는 시장마다 단일 SQL 문장을 새 트랜잭션에서 돌고, 마지막 storage는 카탈로그 단일 SQL 뒤 스스로 rollback한다). 분류: 점검이 예외를 던지거나 그 결과에 '점검 실패(…)' 문구(SQL 예외·연결 복구 실패)가 있으면 **실패**, 아니고 점검 항목이 있으면 **점검**, 아니면 **정상**. 점검 사이 rollback이 실패하면 '연결 복구 실패(종류)'를 쓰고 남은 점검은 부르지 않고 모두 실패로 센다. 마지막 줄은 '전체: 정상 a, 점검 b, 실패 c'와 점검·실패한 점검 이름(고정 이름)뿐이다. 단 coverage의 개별 줄에는 저장소 상수의 공개 수집 대상 코드가 나올 수 있다(없음·뒤처짐 종목). 종료 코드: 전부 정상 0, 점검이나 실패가 하나라도 있으면 1, DB 연결 실패 1, 인자 오류 2(`--checks`는 prices,news,fundamentals,filings,daily_brief,runs,detail,coverage,storage 중 쉼표로, `--days` 1~89), DATABASE_URL 없음 0. 연결은 한 번 열고 끝나면 한 번 닫으며, 연결 닫기 실패는 '연결 닫기 실패(종류)'만 쓰고 종료 코드에는 영향이 없다. 공시(filings)·ECOS처럼 매일 워크플로에 아직 연결되지 않은 소스는 '행 없음'으로 점검이 나올 수 있으니 `--checks`로 골라 돌린다(예: `--checks prices,news,fundamentals,daily_brief`). runs는 화면 연속 판정(lib/streak.ts)과 같은 규칙이며 최근 활동 소스의 연속 끊김·기록 이상·날짜 형식 밖만 점검한다(오래 멈춘 소스 이름은 점검하지 않음). detail은 위 '상세 표 점검'과 같은 규칙(상세 표 날짜·형식, 화면 요약일과 비교)이다. coverage는 위 종목별 시세 점검과 같은 규칙(수집 대상 종목별 없음·뒤처짐, 시장 전체 멈춤은 prices 몫)이다. storage는 public 표 크기 합이 무료 512MB의 80% 이상이면 점검(표 이름·크기·추정 행 수만 출력)이다. 매일 워크플로(`ingest.yml`)에 연결하는 것은 사람 몫이다.

## 화면 배포 (Cloudflare Workers, 무료)
`deploy-cf.yml`이 main의 화면 변경마다 배포한다. Secrets: `CLOUDFLARE_API_TOKEN`(템플릿 "Edit Cloudflare Workers"), `CLOUDFLARE_ACCOUNT_ID`. 주소는 `https://quant-auto-trade.<계정 하위도메인>.workers.dev`. `DATABASE_URL`이 있으면 Worker 비밀값으로 넣어 실데이터를 보여 준다(가짜 값 없이 "데이터 연결 중"과 이유를 보여 준다: DATABASE_URL 없음 → DB 미설정 · daily_brief에 사용할 수 있는 요약 없음 → 요약 없음(행이 없거나 payload 형식이 잘못된 경우 모두: quotes가 배열이 아니거나 summary가 문자열이 아님) · DB 읽기 오류 → DB 연결 실패).

## 딥러닝 트랙 (Fable 설계 #74)

- **S&P 500 과거 구성종목**: GitHub `fja05680/sp500`의 `sp500_ticker_start_end.csv`(MIT), 커밋 `a2430f2`로 고정(`quant/dl/members.py`). 2003~2022에 한 번이라도 지수에 있었던 종목에서 기호 SHA-256 순으로 200개(성적과 무관 → 생존 편향 없음).
- **시세**: Tiingo 일봉(1998~2022) → **Cloudflare R2**(`dl/prices/<기호>.parquet`, DB에는 안 넣음 — Neon 무료 512MB 보호). `dl-backfill` 워크플로가 한 시간에 40개씩. 받은 범위·없음은 `dl/manifest.json`, 0단계 자료 관문(시세 확보 90%·사라진 종목 85%)은 `dl/status.json`.
- Secrets: `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_ENDPOINT`, `R2_BUCKET`(이름만 적는다).

## 한국 자료 보강 워크플로 (사람이 한 번 추가)

`.github/`는 PM이 고치지 않으므로, 아래 파일을 사람이 한 번 만든다. 내용은 [docs/workflows/kr-data.yml](workflows/kr-data.yml)을 그대로 복사한다.

- 만들 자리: `.github/workflows/kr-data.yml`
- 하는 일(수동 실행, `task`로 고름): `krx-probe`(KRX 응답 형식만 확인) · `krx`(2010~2019 시세 백필) · `revisions`(정정공시 대조)
- 순서: 키를 넣고 **krx-probe 먼저** → 모르는 필드·없는 필드가 없으면 `krx months=120`(한 번에 다 받힌다, 호출 약 4,900번) → 그 뒤 `revisions`
- 10차(설계 #259): `krx-index-probe`(지수·ETF 응답 형식·코스피 200 TR 이름 확인) → `krx-index`(2010-01-04~어제 평일, 지수·ETF 각각 최대 4,500번, 받은 날은 건너뜀). 원자료는 R2 `kr/idx/`·`kr/etf/`에만(ETF는 069500과 S&P500 이름만 남김 — 2026-12-03부터는 미국 주식 ETF 전부도 남김: 후보 장부 `quant/forecast/ledger_cand.py`의 퀄리티·러셀2000·배당다우존스·나스닥100 가격, 앞으로만 쌓임).
- R2 읽기(`quant/dl/store.py`): NoSuchKey·404 코드(boto3 ClientError의 `response['Error']['Code']`)만 '파일 없음'으로 치고, 나머지 오류(접속·권한·시간 초과)와 0바이트·깨진 파일은 예외로 드러낸다. `krx_index.load(strict=True)`·`panel.load_prices(strict=True)`는 받은 목록이 없거나 값이 있는 해·달의 파일이 없거나 비면 RuntimeError(자료 이름과 해·달만 적음)를 낸다. 기본값(strict=False)의 동작은 그대로다.
- 15차(설계 #323, 같은 지수 ETF 상대 괴리): `kr-data` `etf-all` — 같은 'ETF 일별매매정보'를 2010-01-04~어제 평일마다 한 번(약 4,300번, 받은 날은 건너뜀) 불러 레버리지·인버스(이름에 레버리지·인버스·2X·3X)만 빼고 모든 ETF 줄(종가·NAV·거래량·거래대금·순자산·상장주식수·기초지수 이름·값)을 R2 `kr/etf_all/<연도>.parquet` + `manifest.json`에 둔다. 기존 `kr/etf/`와 장부(`ledger10`·`ledger_cand`)는 건드리지 않는다. 재배포 금지 약관이라 R2에만, 로그는 건수만. 키는 `KRX_API_KEY`(새 환경변수 없음).
- 17차(설계 #335) 미국 ETF 좌수(설정·환매): `lab-data` `etf-shares-probe`(티커 몇 개로 주소·형식·기간 확인, 저장 안 함) → `etf-shares`(전부). SSGA(SPDR 업종 11·SPY·DIA·MDY·산업·스타일 SPDR, 'NAV 이력' 엑셀)와 ProShares(SSO·QLD·DDM·SDS·QID·DXD, 'Historical NAV' CSV), 키 없음. 원본은 R2 `us/etf_shares/raw/<운용사>/<티커>`(SHA-256은 `us/etf_shares/manifest.json`), 정리본은 `us/etf_shares/<운용사>/<티커>.parquet`(date·nav·shares·net_assets). 주소는 운용사마다 후보를 차례로 시도(`quant/ingest/etf_shares.py`). 로그는 티커·줄 수·기간만. 새 환경변수 없음. 받은 결과(2026-12-05): 48개 모두, SSGA 파일은 2003-12부터 줄이 있으나 **좌수는 2006년 중반부터**(업종 SPDR·SPY 앞쪽 약 630줄이 빈 칸), ProShares는 상장일(2006-06~07)부터. M 학습 패널 가격: `lab-data` `etf-px`가 DB 수집 목록(`universe.py`)에 없는 SSGA ETF 29개의 일별 가격(종가·배당 포함 수정 종가·거래량)을 Tiingo로 한 번 받아 R2 `us/etf_shares/px/<티커>.parquet` + `manifest.json`에 둔다(`TIINGO_TOKEN`, 이미 있는 비밀값). 18차(설계 #341) K 분배 대리용으로 SCHD(미국배당다우존스 묶음)를 같은 작업(`files=SCHD`)으로 한 번 더 받는다. K는 R2 `kr/etf_all/`의 상장주식수·순자산(2010~)으로 국내 ETF 좌수를 쓰고, 다른 분배 대리(SPY·QQQ·DIA·SOXX·IWM·업종 SPDR)는 DB 가격을 쓴다. 18차 실시간 줄 K1(`quant/forecast/ledger18.py`, `ledger` 워크플로)은 `kr/etf_all`(2026-12-02까지) + `kr/etf`(그 뒤 미국 주식 ETF 매일)와 `kr/idx`(거래일)를 읽고 R2 `ledger/r18/v1/`에 적는다(종가만, 새 환경변수 없음). K1 그릇과 맞추려고 2026-12-05부터 `kr/etf` 매일 수집의 '미국 주식' 낱말에 DOWJONES·RUSSELL·러셀·PHLX·필라델피아를 더했다(`krx_index.US_WORDS` — 그 전 며칠 그런 이름만 든 ETF의 줄은 비어 그 달 설정에서 빠질 수 있음).
- 20차 발견(`lab-kr ids=R20_GATES`·`R20`, 진입점 `quant/kr/run.py`)은 R2만 읽는다: `ff/` 나라 묶음(달러 Not Reqd)·미국 팩터 달, `macro/`(FRED OECD 수출 `EXP_{CC}`·3개월 금리 `IR3TIB01{CC}M156N`, 1999-12 뒤 줄은 읽자마자 버림), 국내 실행(S2)은 `kr/etf_all`(2024-01~2025-06). DB는 잠금·장부만. 새 환경변수 없음(잠금 해제 `R20_RERUN`만).
- 21차 발견(`lab-kr ids=R21_GATES`·`R21`, 진입점 `quant/kr/run.py`)은 R2 `ff/`만 읽는다: 미국 팩터 일, 12산업·6 Portfolios 2x3·OP 정렬의 일 수익과 달 파일의 BE/ME·기업 수·평균 크기 표(1999-12 뒤 줄은 읽자마자 버림), 국내 실행(S2)은 `kr/etf_all`(2024-01~2025-06). DB는 원/달러(보고)·잠금·장부만. 새 자료·키·환경변수 없음(잠금 해제 `R21_RERUN`만).
- 새 자료 없음 — 트랙 테스트 분기만(`quant/kr/run.py`의 `ids=TK…`가 `quant/lab/track/run.py`를 부름. 읽는 자료는 `quant/lab/track/data.py` 그대로, 새 환경변수는 잠금 해제 `TK_RERUN`뿐).
- 16차(설계 #331): `lab-kr ids=R16_TRAIN`이 R2 `ff/`(시장·10산업 HiTec·D/P·OP, 1963-07~2025-06만)로 한 번 학습해 `ledger/r16/models/ml16.json`(+ `manifest.json`의 SHA-256)에 둔다. 실시간 장부 `ledger16`은 `ledger/cand/v1/index.json`의 고정 ETF, `kr/etf_all/`(2026-12-02까지)·`kr/etf/`(그 뒤)·`kr/idx/`(거래일)를 읽고 `ledger/r16/v1/`에 적는다. 새 환경변수 없음.
- 15차 발견(`lab-kr ids=R15_GATES`·`R15`, 진입점 `quant/kr/run.py`)은 R2 `kr/etf_all/`(ETF 일별)과 `kr/idx/`(거래일만)를 읽는다. DB는 잠금·장부·N_eff 다시 셈(실험 기록 이름·params만).
- 14차 발견(`lab-kr ids=R14_GATES`·`R14`, 진입점 `quant/kr/run.py`)은 R2만 읽는다: `ff/` 나라 묶음(달러·현지 통화)·미국 팩터·정렬, `macro/`(FRED OECD 금리·CPI·DEX), `longrun/fred_TB3MS`(미국 금리 대체), `kr/etf_names/`. DB는 잠금·장부만.
- 13차 발견(`lab-kr ids=R13_GATES`·`R13`, 진입점 `quant/kr/run.py`)은 R2만 읽는다: `ff/` 나라 묶음 두 판·미국 팩터 달·일·D 다리 파일, `longrun/ie_data`(실러 P·D)·`longrun/jst`, `kr/etf_names/`. DB는 잠금·장부만.
- 13차(설계 #300) S2 실행 가능 점검: `kr-data` `etf-names` — 2026-11-30·2025-11-28(휴장이면 앞 평일)에 'ETF 일별매매정보'를 한 번씩 불러 이름이나 기초지수가 미국 주식(미국·나스닥·NASDAQ·S&P·다우존스)인 ETF의 코드·이름·기초지수·환헤지('(H)') 표시만 R2 `kr/etf_names/<날>.json`에 둔다(가격 없음, 로그는 건수만).

## 수집 연속 판정(1단계 완료 조건)

데이터 상태 화면(/data)에 소스별 '연속 N일'과 1단계 '2주 연속' 판정이 글자로 나온다.

- 그날 판정: (소스, KST 날짜, dataset)마다 running은 먼저 빼고 남은 완료 기록 중 가장 늦게 시작한 것만 본다. success·partial만 성공이고, 하나라도 failed면 실패다. 완료 기록이 없는 날(기록 없음, 또는 running만 있는 날)은 빈 날이다.
- 연속 규칙: 오늘(KST)부터 하루씩 거꾸로 센다. 오늘이 빈 날이면 아직 안 돈 것으로 보고 어제부터 센다. 오늘이 실패면 0일. 그 밖에는 성공이 이어진 날 수이고, 실패·빈 날·기록이 없는 날에서 끊긴다. 오늘보다 뒤 날짜는 무시한다.
- 창: 요청마다 정한 KST 오늘을 포함해 30일까지만 센다. 창 첫날까지 끊김이 없으면 'N일 이상'으로 쓴다. 화면 캐시 60초는 KST 날짜별로 나뉘어, 자정을 넘기면 새로 계산한다.
- 기준: 14일 (STREAK_GOAL, lib/streak.ts)
- 1단계 판정: 필수 소스는 ingest_runs에 완료 기록(running 아님)이 한 번이라도 있는 소스 전부이며 30일 창과 무관하다. 오래 멈춘 소스도 계속 필수로 남아 미달로 보인다. 필수 소스가 모두 14일 이상이어야 달성이고, 완료 기록이 하나도 없으면 미달(완료 기록 없음)이다.
- LM 감성 사전: 저장소에 넣지 않음(라이선스 확인 전), 형식 읽기만 `quant/news_sentiment.py`. 새 환경변수 없음.
- 키가 없어 한 번도 안 돈 소스는 기록이 없어 필수에서 빠진다. 필요한 키가 빠졌는지는 사람이 위 표로 확인한다. 일부러 영구히 뺀 소스는 사람이 판단한다.
- 로드맵 phase 1 상태는 사람이 화면을 보고 바꾼다. 자동으로 바꾸지 않는다.

**수집 기록 점검**: `python -m quant.ingest.runs_check --days 7`(`quant/ingest/runs_check.py`, 읽기만)이 `ingest_runs`를 값·error 문구·dataset·rows 값 없이 읽어, 화면과 같은 SQL(`lib/streak.ts`의 STREAK_DAYS_SQL·REQUIRED_SOURCES_SQL을 글자 그대로, 자리표시자만 다름)과 같은 규칙(위 목록)으로 필수 소스마다 '연속 N일[ 이상][(2주 달성)]' 한 줄과 '1단계 2주 연속: 달성/미달' 한 줄을 쓴다. 규칙 일치는 tests/fixtures/streak_cases.json 공용 예시로 확인한다(`tests/streak-parity.test.mjs`와 `tests/test_runs_check.py`가 같은 파일을 읽는다).
- 화면과 같은 판정의 전제: 같은 KST 기준일과 같은 `ingest_runs` 기록, 기록 날짜를 ISO(YYYY-MM-DD)로 읽었을 때, 같은 (source, dataset, started_at) 완료 행이 상태가 다르게 둘 이상 없을 때(동률 started_at은 distinct on이 순서를 정하지 않는다 — 화면 SQL을 바꾸지 않아 타이브레이커를 더하지 않았다). 화면(`lib/status.ts`)은 세션 DateStyle을 고정하지 않고 날짜 문자열을 그대로 판정에 넘기므로, ISO가 아닌 세션(예: 'SQL, DMY')에서는 화면 쪽이 다르게 보일 수 있다. 이 명령은 읽기 트랜잭션 안에서 `set local datestyle to ISO, YMD`로 날짜를 ISO로 받는다(트랜잭션이 끝나면 사라져 세션 설정은 그대로). 그래도 형식 밖 날짜가 있으면 그 행을 버리고 세지 않는다 — 그 소스는 '연속 확인 못 함', 1단계는 '판정 보류(날짜 형식 밖)'(어느 소스에도 '(2주 달성)'을 붙이지 않음), '날짜 형식 밖(k건)'은 점검이다.
- 시각 경계는 지금 시각을 UTC로 바꾼 뒤 계산한다(지역 시간대에서 바로 빼면 서머타임 전환 때 실제 경과 시간과 어긋난다). KST 오늘은 같은 순간 + 9시간.
- 출력은 허용 목록의 고정 소스 이름(수집 코드가 쓰는 tiingo·fred·westmetall·data.go.kr·google_news·naver·finnhub·opendart·sec·ecos·opendart_filings·sec_filings, 목록 밖 이름은 '(등록 밖 소스)'로 가리되 개수에는 센다)·건수·날짜·예외 종류 이름뿐이다.
- 기록 이상(전체 이력): 완료인데 finished_at 없음(`no_finish`), running인데 finished_at 있음(`running_finished`), finished_at < started_at(`bad_order`), 지금+10분보다 뒤에 시작(`future`), rows < 0(`neg_rows`), 6시간보다 오래된 running(멈춘 running — GitHub Actions 작업은 최대 6시간이라 죽은 실행이 남긴 행; 정확히 6시간은 아님). 최근 구간은 started_at 기준 [지금-days일, 지금] 양끝 포함(finished_at은 보지 않음).
- 점검(종료 코드 1): 최근 구간에 완료 기록이 있는데 연속 0일인 필수 소스(활동 중인데 끊김, '연속 끊김(소스 k개)'), 기록 이상 각 항목, 최근 구간 안의 멈춘 running, 날짜 형식 밖. 참고(정상): 1단계 미달·판정 보류 문구 자체, 최근 완료 기록이 없는 연속 0일 필수 소스('오래 멈춘 필수 소스 k개(참고)' — 화면의 1단계 판정·필수 소스 수는 전체 이력 그대로라 여전히 미달로 센다), 최근 실패 건수, 구간 밖까지 센 멈춘 running 전체 건수.
- 한 읽기 전용 스냅샷(repeatable read, read only)에서 읽는다. 종료 코드 정상 0·점검 1·DB 연결 실패 1·인자 오류 2(`--days` 1~89)·DATABASE_URL 없음 0. 매일 워크플로에는 아직 연결하지 않았다.

**순이익 계정 이름(2026-12-02 고침)**: OpenDART 주요계정 API가 순이익을 '당기순이익(손실)' 같은 이름으로 줘 `dart.ACCOUNTS`가 못 맞췄다 — 2015~2026 R2 `kr/fund`와 DB `fundamentals`에 순이익이 없다. `dart.concept_of`로 고쳤다. **이미 받은 해는 다시 받아야 채워진다**(매주 작업은 최근 두 해만 새로 받는다). 순이익을 쓰는 새 실험은 그 전에 사람 확인 후 전부 다시 받기. 주문 없는 장부는 v1 규칙(순이익 없이)을 지켜 순이익 줄을 버린다(`ledger.record_due`가 자료를 읽을 때).

**재무 표 점검**: `quant/ingest/fundamentals_check.py`(읽기만, 종목 코드·값 없이 건수·날짜만)가 시장별 `fundamentals` 행을 센다 — 미래 접수일(`future`), 기간 끝 > 접수일(`after_filed`), 기간 시작 ≥ 끝(`bad_period`), `period_days` ≠ 끝−시작(시작 없으면 0, `bad_days`), NaN·무한대 값(`bad_value`), 출처(US `sec`·KR `opendart`, 상장주식수만 `data.go.kr`, 밖이면 `bad_source`), 출처별 개념(`sec.CONCEPTS` 키·`dart.ACCOUNTS` 값·`shares`, `bad_concept`)·단위(KR `opendart` `KRW`·`data.go.kr` `shares`, 미국 SEC 단위는 검사 안 함, `bad_unit`), KR 코드 6자리 `^[0-9A-Z]{6}$`(`bad_code`). 상장주식수(`data.go.kr`)는 시점 값이라 `store.upsert_kr_shares`처럼 시작일 없음·끝 날짜 = 접수일·`period_days` 0이어야 하고, 어기면 `bad_shares`(일반 기간 검사로는 못 잡는 꼴이 있어 따로 센다). **개념 없음**은 접수일이 오늘 이하인 주 출처(sec·opendart) 행 기준으로 필수 개념이 한 행도 없을 때다 — 한국 순이익이 '개념 없음'이면 위 '순이익 계정 이름' 문단대로 이미 받은 해를 다시 받아야 한다. **멈춤**은 주 출처 마지막 접수일(오늘 이하)이 US 100일·KR 130일(달력일)을 넘을 때다 — 한국은 3분기 보고서(11월 중순)와 사업보고서(3월) 사이가 약 110일, 미국은 분기 공시 사이가 더 짧다. 최근 구간 `ingest_runs`의 source `sec`·`opendart` failed 건수를 '최근 수집 실패'로 센다(dataset은 티커·작업명이라 거르지 않음; 공시 목록 `sec_filings`·`opendart_filings`와 상장주식수 `data.go.kr` 기록은 세지 않음).

재무 점검 실행: `python -m quant.ingest.fundamentals_check --days 7`(출력은 건수·날짜·고정 개념 이름·예외 종류 이름뿐). 시장마다 읽기 전용 한 스냅샷(`repeatable read, read only` 트랜잭션)에서 네 집계를 하므로 매일 수집이 작업마다 커밋하는 동안 돌아도 한 줄 안의 숫자(전체 행·개념 건수·마지막 접수일·실패 건수)가 같은 시점을 본다. --days는 최근 접수 행 수와 수집 기록 구간에만 적용한다(규칙 위반·개념·멈춤은 전체 이력). 종료 코드 정상 0·점검 1·인자 오류 2·DATABASE_URL 없음 0.

## 지표 최신 날짜(멈춤 점검)

데이터 상태 화면(/data)에서 지표 계열이 제때 들어오고 있는지 날짜만으로 점검한다. 화면용 '들어왔나' 점검이지 신호 계산이 아니다.

- 대상: `macro_series`의 전 계열(FRED·ECOS·구리). 계열마다 한 줄.
- 기준일(`ref_date`)만 본다. 발표일(`release_date`)은 판정에 쓰지 않고, 한 기준일에 발표일이 여러 개여도 한 번만 센다. 값(`value`)은 읽지 않으며 화면·로그에 쓰지 않는다. 오늘(KST) 뒤 기준일은 모두 뺀다.
- 창: 오늘 − 400일 ~ 오늘(FRESH_WINDOW_DAYS). 평소 간격 = 창 안 서로 다른 기준일을 차례로 놓았을 때 이웃 기준일 차이의 중앙값.
- 멈춤: 오늘(KST) − 마지막 기준일 > max(14, 3 × 평소 간격)일(FRESH_MIN_LIMIT_DAYS·FRESH_GAP_MULT, 평소 간격은 반올림), 또는 창 안 점이 2개 미만(주기 모름)이면 멈춤으로 본다.
- 1단계 수집 연속 판정(위 절)과는 따로다. 이 점검은 연속 판정·1단계 판정을 바꾸지 않는다.
- 코드: `lib/macroFresh.ts`(SQL 상수 `MACRO_FRESH_SQL`과 판정 순수 함수), 실행은 `lib/status.ts`. 조회가 실패하면 이 부분만 비고 수집 기록·연속 판정은 그대로 보인다.
- 화면: /data 맨 아래 카드 '지표 최신 날짜' — 계열마다 이름·출처·`마지막 기준일 (N일 전) · 주기 · 기준 N일`과 멈춤이면 '멈춤' 글자(색만으로 구분하지 않음). 값은 보여 주지 않는다. 조회 실패면 '지표 날짜 확인 못 함', 기록이 없으면 '지표 기록이 없어요.'.

## 재무 응답 읽기

재무 응답 읽기(SEC·OpenDART, `quant/ingest/sec.py`·`dart.py`·`kr/fund_backfill.py`)는 모르는 모양을 '0건 성공'으로 치지 않고 그 작업만 실패로 둔다. 오류 메시지에는 고정 문구·소스 이름·상태 코드만 쓰고 응답 본문·출처의 message 글·URL·키·종목 이름은 쓰지 않는다. SEC: 회사 목록은 `parse_tickers`가 읽어(깨진 항목은 건너뛰고, dict가 아니거나 담은 항목이 0개면 실패), companyfacts는 `facts`가 dict여야 하며(개념 태그 일부가 없는 것은 정상), 매일 수집에서 종목의 CIK를 못 찾거나 읽은 줄이 0이면 그 종목만 실패한다. OpenDART: `api_status`가 status를 숫자 세 자리로만 읽고(그 밖은 '형식 밖'), 013은 자료 없음이라 빈 결과, 000이 아닌 status는 `opendart: status <값>`만 남긴다. 000인데 `list`가 비지 않은 dict 목록이 아니면(000 + 빈 목록 포함, 자료가 없으면 013을 주므로) 모르는 응답이다. 상장 회사 0곳·깨진 회사 코드 파일, 화면 종목의 고유번호가 0곳, 항목은 받았는데 읽은 줄이 0인 묶음(매일 수집)도 실패다. 주간 백필은 묶음이 아니라 파일(연도·보고서) 단위로 보아, 모든 묶음의 항목이 1개 이상인데 읽은 줄이 0이면 그 파일의 parquet·manifest를 쓰지 않고 멈추며, 모든 묶음이 013이라 항목이 0개인 파일만 줄 0으로 정상 기록한다. 000 + 빈 목록·상장 회사 0곳·항목은 있는데 읽은 줄 0이면 주간 백필도 멈추고 `kr/fund/refreshed-<연도>.json` 갱신 표시를 남기지 않는다(주문 없는 장부가 이 표시를 믿는다).

## 공시 목록(filings)

- 출처: 한국 OpenDART `list.json`(corp_code 없이 한 번에 90일까지, 종류 A 정기·B 주요사항·I 거래소) · 미국 SEC EDGAR `submissions`(수집 대상 주식, 8-K·10-Q·10-K·6-K·20-F와 정정). 키 이름 `OPENDART_KEY`·`SEC_USER_AGENT`(값은 비밀값에만). 코드 `quant/ingest/filings.py`, 저장은 DB `filings` 표.
- 대상: 한국은 그 기간 공시 중 **종목코드가 있는 상장사 전부**(종목코드 없는 줄은 '비상장 버림'), 미국은 `quant/ingest/universe.py`의 `US_STOCKS`(티커 → CIK는 SEC `company_tickers.json`).
- 호출 한도: OpenDART 하루 한도(약 2만 건)는 재무 백필·정정공시 대조와 **같은 `OPENDART_KEY`로 나눠 쓴다** — 한 실행의 기본 호출 상한 200(넘으면 `truncated`로 멈춤). SEC는 공정 접근 한도(초당 10건) 아래로 티커 사이 0.15초 쉰다.
- 미래 데이터 금지: 접수 시각을 시·분까지 믿지 않고 `filed_at` = 접수일 현지 **23:59:59**(한국 rcept_dt의 Asia/Seoul, 미국 filingDate의 America/New_York). 그날 장중에 알았다고 치지 않으므로 신호·백테스트는 **다음 거래일부터** 쓴다.
- 실행: `python -m quant.ingest.filings --days 3`(기간 = KST 오늘−(days−1)일 ~ 오늘, `--days` 1~89, `--markets KR,US` 기본 둘 다). 키가 없는 시장은 '키 없음 → 건너뜀' 한 줄만 쓰고 ingest_runs에도 남기지 않는다. `DATABASE_URL`이 없으면 저장 없이 건수만 확인한다. 시도한 시장이 모두 실패하면 종료 코드 1.
- ingest_runs: source `opendart_filings`(한국)·`sec_filings`(미국), dataset `filings` — 매일 재무 수집의 `opendart`·`sec`와 **분리**한다(섞이면 상황판의 소스별 성공 판정이 끊긴다).
- 상태 규칙: 비상장 버림만 있으면 `success`. `truncated`·잘못된 날짜(`dropped_bad_date`)·빈 제목(`dropped_no_title`)·CIK 없음(`no_cik`, 미국)·접수번호 없는 줄(`dropped_no_receipt`, 항목 뒤에 붙음)·SEC 배열 길이 불일치(`mismatched`, 짧은 쪽까지만 쓰고 응답 하나당 1)가 하나라도 있으면 `partial`이고 error에 항목 이름과 건수만 적는다. SEC는 `filings.recent`가 dict이고 `accessionNumber`·`filingDate`·`form`이 목록이어야 하며(`primaryDocDescription`은 없거나 null이면 없는 것, 있는데 목록이 아니면 모양 이상) 아니면 `sec 응답 모양 이상`으로 실패하고, 세 배열이 모두 빈 목록이면 정상 0건이다. 회사 목록(`company_tickers.json`)이 비었거나 모양이 이상하면 미국 시장이 failed, 물은 티커의 CIK가 하나도 없으면 `sec CIK 0개`로 failed다. 실패는 `failed`(OpenDART 상태 코드, 고정 문구 `opendart 목록 모양 이상`·`opendart 목록이 잘림`, 또는 예외 종류 이름만). 한 시장 실패가 다른 시장을 막지 않는다. 한국 목록 쪽 넘기기 규칙(`quant/ingest/dart.py`의 `list_rows`·`ListWalk`): `list`는 비지 않은 항목 목록, `total_page`·`total_count`는 1 이상의 정수여야 하고(없거나 이상하면 `목록 모양 이상`), 1쪽의 013만 '자료 없음'이며 2쪽부터 013이면 `목록이 잘림`이다. 다음 쪽 여부는 가장 최근 응답의 `total_page`로 정하고, 쪽을 넘기는 동안 `total_page`·`total_count`가 앞 응답보다 **늘어나는 것은 정상**(받는 동안 새 공시가 붙음), **줄어들면** `목록이 잘림`이다. 마지막 쪽까지 읽은 뒤 받은 원본 항목 수(비상장·중복을 버리기 전)가 마지막 `total_count`보다 적어도 `목록이 잘림`이다. 호출 상한(`truncated`)에 걸린 partial은 이 개수 검사를 하지 않는다. 정정공시 대조(`quant/kr/revisions.py`)와 잠정실적 목록(`quant/kr/events.py`)도 같은 검사를 쓴다 — 실패한 해는 R2 캐시에 저장하지 않고, 실패한 회사는 진행 파일의 `done`에 넣지 않아 다음 실행이 다시 묻는다(이미 저장된 옛 캐시는 다시 검사하지 않는다).
- 공개 로그·ingest_runs.error에는 건수·날짜·상태 코드·예외 종류 이름만 쓴다. 공시 제목·종목 코드·회사 이름·응답 본문·키·접속 문자열은 쓰지 않는다(마지막에 키 값으로 한 번 더 가린다).
- 화면: 종목 상세가 `lib/filings.ts`로 최근 90일·10건을 읽는다(날짜는 시장 시간대 접수일). 그 시장의 공시 수집 완료 기록(ingest_runs `opendart_filings`·`sec_filings`, 최근 90일)이 없으면 연결 중으로 보인다.
- **아직 매일 워크플로에 연결되지 않았다.** 매일 돌리려면 사람이 `.github/workflows/ingest.yml`에 `python -m quant.ingest.filings --days 3` 단계를 더한다(`quant/ingest/run.py`에는 끼우지 않았다).
- **주의(상황판 필수 소스)**: 상황판의 필수 소스 목록(`lib/streak.ts` `REQUIRED_SOURCES_SQL`)은 완료 기록이 한 번이라도 있는 source를 모두 필수로 본다. 매일 워크플로에 연결하기 전에 `DATABASE_URL`을 넣고 수동 실행하면 `opendart_filings`·`sec_filings`가 '매일 안 도는 소스'가 되어 연속 성공 판정을 끊을 수 있다 → **연결 전에는 `DATABASE_URL` 없이(건수만) 돌리거나, 워크플로 연결과 함께 처음 저장한다.**
- 점검 규칙(`quant/ingest/filings_check.py`, 읽기만): 시장별로 접수일 현지 23:59:59·출처(opendart/sec)·종류(KR 정기·주요사항·거래소, US 수집 서식)·코드(KR 6자리 영문·숫자)·접수번호(KR 14자리 숫자, US accession 형식) 위반 건수와, 현지 접수일이 그 시장 오늘보다 뒤인 미래 행을 센다(오늘 접수분의 23:59:59는 정상). 미래 행은 마지막 접수일·최근 건수에서 뺀다. 마지막 접수일 뒤 평일 3일이 넘으면 멈춤, 가장 최근에 시작한 ingest_runs(started_at·id 순)가 failed면 문제로 본다.
- 점검 실행: `python -m quant.ingest.filings_check --days 7`(읽기만 — 시장별 전체·최근 건수, 마지막 접수일, 위 규칙의 위반 건수, 최근 ingest_runs 실패). 출력은 건수·날짜·항목 이름·예외 종류 이름뿐이고 인자 오류도 고정 문구만 쓴다(종료 코드 2). 쿼리 오류는 rollback 후 다음 시장을 계속하고, rollback까지 실패하면 남은 시장을 점검 실패로 센다. 점검이 있으면 종료 코드 1, DATABASE_URL이 없으면 건너뜀(0). 휴장일은 보지 않아 긴 연휴 뒤에는 멈춤으로 나올 수 있다.

## 뉴스·공시 특성표(text_panel)

- 코드 `quant/text_panel.py`(읽기만 — insert·update·delete·commit 없음). DB `news`·`filings`를 한 읽기 전용 스냅샷(`news_check.SNAPSHOT_SQL`, `repeatable read, read only`)에서 읽어 종목×거래일 특성표(인덱스 `(code, session_date)`)를 만든다. 예측 실험의 날짜×종목 특성 dict로 바꾸는 연결은 다음 스텝이다.
- 출처 구분: `news` 표에는 시장 열이 없어 `quant/ingest/news_check.py`의 `RULES[market]['sources']`로 나눈다(KR `google_news`·`naver`, US `google_news_en`·`finnhub_market`·`finnhub`). 티커가 1개 이상인 뉴스(`cardinality(tickers) > 0`)만, 공시는 `market`이 같고 `code`가 있는 줄만 읽는다.
- 경계(미래 데이터 금지): `published_at`·`filed_at` **< 그 시장 장 마감 시각**(US end일 16:00 America/New_York, KR 15:30 Asia/Seoul — 정각 줄은 다음 거래일 것이라 읽지 않음), 그리고 실행 시각(now) 이후 줄은 읽지 않는다. 워밍업으로 start보다 120일(달력일) 앞 00:00부터 읽되 달력 지원 시작일(KR 2024-01-01, US 2000-01-01)보다 앞으로는 내려가지 않는다 → 그 직후 구간은 `news_abn`(이전 60거래일 평균 대비)이 NaN일 수 있다. start가 달력 지원 시작일보다 앞이거나 start > end·범위 400일 초과면 거부한다. 거래일 배정은 기존 `news_features`·`filing_features` 규칙 그대로(공시는 수집기가 23:59:59로 저장하므로 다음 거래일).
- 열 6개: `news_count`·`news_abn`·`news_sent`·`news_sent_decay`·`filing_count`·`filing_recent`. 뉴스·공시 표를 바깥 결합하고 count류(`news_count`·`filing_count`·`filing_recent`) 빈 칸은 0, `news_abn`·`news_sent`·`news_sent_decay` 빈 칸은 NaN. `news_sent`가 NaN인 행은 `news_sent_decay`도 NaN으로 둔다(영어 제목만 있는 종목은 둘 다 NaN). start~end 밖 행(워밍업·공시 window 뒤쪽 채우기)은 잘라낸다. 행은 뉴스가 있는 날·공시가 있는 날·공시 뒤 window(5거래일) 안인 날만 둔다 — 두 공시 사이의 '건수 0·최근 0' 채우기 행은 뒤 공시가 있어야 생기므로 지운다(미래 공시가 과거 행을 만들지 않음, 모든 거래일 D에서 `< cutoff_ts(D)` 줄로 만든 표 = 전체 표의 `as_of(D)`).
- 한국 뉴스는 수집 출처(구글 뉴스·네이버)에 종목 티커가 붙지 않아 지금 한국 뉴스 특성은 비어 있는 것이 정상이다(티커는 사실상 미국 finnhub 회사 뉴스뿐). 감성은 `news_sentiment.make_score_fn()` — 한글 제목은 한국어 자체 사전, 영어 제목은 LM 영어 사전이 저장소에 없어(라이선스 확인 전) NaN이다.
- 실행: `python -m quant.text_panel --market US --start 2026-01-02 --end 2026-03-31`. 성공하면 한 줄 `TEXT <시장> <start>~<end>: 행 N · 종목 K · 첫 날 · 마지막 날 · 값 있음 <열별 건수>`(행이 0이면 날짜는 '-'). 제목·URL·티커·종목 코드·접속 문자열·예외 메시지는 출력하지 않는다. 종료 코드: 성공·`DATABASE_URL` 없음(건너뜀) 0, DB 연결 실패·특성 계산 실패(예외 종류 이름만) 1, 인자 오류(고정 문구) 2. `--start`·`--end`는 정확히 `YYYY-MM-DD`(ASCII 숫자)만 받고 `20260202`·`2026-W06-1` 같은 다른 ISO 형식도 DB 확인 전에 2로 끝낸다.
- 새 환경변수 없음(`DATABASE_URL`만 읽는다). **매일 워크플로에는 연결하지 않았다**(사람 결정).

## ECOS(한국은행)

- 출처: 한국은행 ECOS Open API `StatisticSearch`(주소 형식 `…/StatisticSearch/{키}/json/kr/{시작번호}/{끝번호}/{통계표코드}/{주기}/{시작일}/{종료일}/{항목코드}`). 키 이름 `ECOS_API_KEY`(값은 비밀값에만). 코드 `quant/ingest/ecos.py`, 저장은 DB `macro_series` 표(source `ecos`, `store.upsert_macro`).
- 계열(기존 FRED 계열 이름 `DEXKOUS` 등과 겹치지 않게 `KR_` 접두어). 통계표·항목 코드는 첫 실행의 계열별 건수로 확인한다(0건이 계속되면 코드를 의심):

  | 계열 이름 | 통계표 | 주기 | 항목 | 내용 |
  |---|---|---|---|---|
  | KR_BASE_RATE | 722Y001 | 일(D) | 0101000 | 한국은행 기준금리 % |
  | KR_KTB3Y | 817Y002 | 일(D) | 010200000 | 국고채 3년 % |
  | KR_USDKRW | 731Y001 | 일(D) | 0000001 | 원/미국달러 매매기준율 |
  | KR_CPI | 901Y009 | 월(M) | 0 | 소비자물가지수 총지수 |

- 발표일 규칙(미래 데이터 금지, 고정 규칙이라 다시 받아도 같은 키): 일 계열은 `ref_date` = 기준일, `release_date` = 기준일 + 1일. 월 계열은 `ref_date` = 그 달 1일, `release_date` = 다음 달 1일 + 14일(보수적). 신호·백테스트는 `release_date` 기준으로만 쓴다.
- 월 계열 기간 확장: 월 통계는 다음 달 중순쯤 나오므로 `--days`가 작아도 시작 달에서 `MONTHLY_LOOKBACK`(3)개월 앞의 달부터 다시 받는다(예: 2030-01-06~2030-01-15 → 202910~203001).
- 실행: `python -m quant.ingest.ecos --days 10`(기간 = KST 오늘−(days−1)일 ~ 오늘, `--days` 1~4000 기본 10, `--series KR_BASE_RATE,KR_CPI`처럼 쉼표로 고르고 기본은 전체 — 모르는 이름·범위 밖 days는 종료 코드 2). `ECOS_API_KEY`가 없으면 '키 없음 → 건너뜀: ecos' 한 줄만 쓰고 호출·ingest_runs 기록 없이 종료 코드 0. `DATABASE_URL`이 없으면 저장 없이 건수만 확인한다('(저장 안 함)'). 출력 줄의 기간은 실제 요청한 기간(월 계열은 넓힌 기간)이다. 시도한 계열이 모두 실패하면 종료 코드 1.
- ingest_runs: source `ecos`, dataset `macro:<계열 이름>`(계열마다 한 줄). 한 계열 실패가 다른 계열을 막지 않는다.
- 상태 규칙: 실제 요청한 기간(월 계열은 넓힌 기간)에 행이 있고 버린 줄이 없으면 `success`. 호출 상한 잘림(`truncated`)·버린 줄(`dropped_bad_value`·`dropped_bad_date`·`dropped_future`)이 있거나 0건(`no_rows`)이면 `partial`이고 error에 항목 이름과 건수만 적는다. 실패는 `failed`(ECOS 응답 코드 예: `ecos INFO-100`, 그 밖은 예외 종류 이름만). 첫 묶음의 `INFO-200`(해당 자료 없음)과 총 건수 0만 실패가 아니라 0건이다. 다음은 모두 `failed`이고 그 계열의 줄은 하나도 저장하지 않는다: 총 건수(`list_total_count`)가 0 이상의 정수·숫자 문자열이 아니거나 총 건수 1 이상인데 row가 비지 않은 dict 목록이 아님(`응답 형식`), 둘째 묶음부터 `INFO-200`·총 건수 0·앞 응답보다 줄어든 총 건수, 끝까지 읽은 원본 줄 수(버린 줄·중복 포함)가 마지막 총 건수보다 적음(`목록이 잘림`). 총 건수가 받는 동안 늘어나는 것은 정상이다. 응답 코드는 `INFO-100` 같은 모양(영문 대문자 2~10자-숫자 1~4자)일 때만 `ecos <코드>`로 적고 그 밖은 `ecos 코드 형식 밖`이다.
- 영업일이 없는 기간(주말·공휴일만 든 짧은 기간)의 일 계열 0건은 partial(no_rows)로 남는다. 월 계열은 기간을 넓혀 받으므로 정상이면 0건이 되지 않는다.
- 공개 로그·ingest_runs.error에는 계열 이름·건수·호출 수·기간·점검 항목·응답 코드·예외 종류 이름만 쓴다. 키가 URL 경로에 들어가므로 URL·HttpError 메시지·응답 본문·값은 쓰지 않는다(마지막에 비밀값으로 한 번 더 가린다).
- **아직 매일 워크플로에 연결되지 않았다 — 사람이 `.github/workflows/ingest.yml`에 단계를 더한다**(예: `python -m quant.ingest.ecos --days 10`, `quant/ingest/run.py`에는 끼우지 않았다).
- **주의(상황판 필수 소스)**: DB가 있는 상태로 한 번이라도 돌리면 ingest_runs에 ecos 기록이 생겨 데이터 상태 화면 1단계 연속 판정의 필수 소스가 되므로 매일 워크플로에 연결한 뒤 돌린다(연결 전에는 `DATABASE_URL` 없이 건수만 확인한다).
- **값 점검**(`quant/ingest/ecos_check.py`): `python -m quant.ingest.ecos_check --days 400`(`--days` 1~4000 기본 400, 기준일 >= 오늘−days). 첫 매일 수집 뒤 한 번 돌려 통계표·항목 코드가 맞는 통계를 가리키는지 확인하는 데 쓴다. DB `macro_series`에서 ECOS 4개(KR_BASE_RATE·KR_KTB3Y·KR_USDKRW·KR_CPI)와 비교용 FRED `DEXKOUS`를 읽고, 같은 기준일은 가장 늦은 `release_date` 행 하나만 쓴다. 결과는 ECOS 계열마다 한 줄(`<계열>: N건, 이상 없음` 또는 `<계열>: N건, 점검: 항목; 항목`)과 `합계: 점검 걸린 계열 K/4`. 점검 항목(이름과 건수만):
  - `no_rows`: 행 없음. `bad_value N`: NaN·무한대(다른 점검에서 뺀다).
  - `out_of_range N`: 범위 밖(양 끝 포함 정상) — 기준금리 0~10, 국고채 3년 −1~15, 원/달러 500~3000, CPI 50~300.
  - `rate_step N`(기준금리): 이웃한 두 값의 차이가 0.25의 정수배가 아닌 횟수.
  - `cpi_not_month_start N`, `cpi_yoy_jump N`(CPI): 기준일이 1일이 아닌 행, 같은 달 전년 대비 15% 초과 변화(정확히 15%는 정상).
  - `fx_gap N/겹친 날 수`(원/달러): 같은 기준일 `DEXKOUS`와 2% 초과 차이(정확히 2%는 정상). `fx_overlap_short 겹친 날 수`: 두 계열 모두 행이 있는데 겹친 날이 5일 미만.
- 값 점검 종료 코드: `DATABASE_URL` 없음 → '건너뜀' 한 줄과 0(DB에 붙지 않음), DB 연결 실패 1, 점검 걸린 계열 있음 1(첫 수집 전처럼 행이 없으면 `no_rows`로 1이 의도), 이상 없음 0, 인자 오류 2. 값·날짜·URL·DB 접속 문자열·예외 메시지는 출력하지 않는다. 매일 수집·워크플로에는 연결하지 않았다.
- 쓰는 곳: 지표 상세(코스피·코스닥·원/달러)의 이어진 지표 — 계열이 DB에 없으면 그 줄은 빠짐

## 새 기준 트랙 한국 K 이음(quant/lab/track/kr.py)
- 2010~ R2 `kr/idx`·`kr/etf`(KODEX 200 NAV + 분배금 다시 넣기), 2001-06~2009는 DB `prices_daily` EWY 수정 종가 × 원/달러(`DEXKOUS`). 겹치는 2010~ 월 수익 상관 0.95 미만이거나 배당률을 못 만들면 못 읽음(한국 확인만 자료 대기). 2025-06-30 뒤 줄은 버린다. 새 환경변수 없음.
