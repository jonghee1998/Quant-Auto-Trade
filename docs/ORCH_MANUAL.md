# 오케스트레이터 운영 매뉴얼

> **새 엔진(2026-12-26부터)**: 일은 카드(Issue)에 `orch:go`를 붙이면 새 엔진이 합니다. 화면이 바뀌거나 되돌리기 어려운 일이면 합치기 전에 한 번 여쭙고, 채팅에서 답을 받은 Claude가 `orch:go`를 붙입니다. 멈추기는 `orch:human`, 그만두기는 `orch:cancel`입니다. 돈·주문·데이터 삭제 일은 옛 엔진에 맡깁니다: 옛 워크플로 파일은 남겨 두고 Actions에서 꺼 두었으니, 그 일을 할 때만 `orch.yml`을 끄고 옛것을 켭니다. 아래 글은 옛 엔진 설명입니다.

이 저장소는 [ai-orchestrator](https://github.com/jonghee1998/ai-orchestrator) 엔진을 그대로 씁니다. 운영 방법(계획 Issue, `orch:go`, ON/OFF, 승인, 멈췄을 때)은 원본 매뉴얼을 따릅니다: https://github.com/jonghee1998/ai-orchestrator/blob/main/docs/ORCH_MANUAL.md

이 저장소만의 차이: 공개 저장소라 실데이터·비밀값 금지(CLAUDE.md), CI에 개인정보 검사(허브 엔진 `pii-scan`), Python 패키지(`requirements.txt`)를 구현·검수·CI 환경이 설치합니다. CI는 pip 내려받기를 캐시하고(`setup-python` `cache: pip`), `npm test`의 pytest는 CPU 수만큼 나눠 돌립니다(`-n auto`, `pytest-xdist` — 2026-12-12, 내 컴퓨터 4코어 기준 11분 52초 → 3분 42초, 테스트 수 그대로). 화면·문서만 바꿔 데이터 테스트를 건너뛰는 PR에서, 그 파일을 글자로 읽는 파이썬 테스트만 돌릴 때는 `requirements.txt` 전체 대신 pytest만 설치해 돌리고(허브 엔진 `light-pytest.mjs`, 2.102.0 — 설치 45~50초 → 1초), 패키지가 없어 못 돈 흔적(ModuleNotFoundError·importorskip 건너뜀)이 있으면 그때 전체를 설치해 다시 돌립니다. 데이터를 건드린 PR은 전처럼 전체 설치 뒤 파이썬 테스트 전체를 도는데, 2026-12-22부터 CI는 이를 `pytest` 작업 6개(2026-12-23부터, 처음엔 3개)로 나눠 동시에 돌립니다(`PYTEST_SHARD=1/6…6/6`, `tests/conftest.py`가 모든 테스트를 이름 순으로 세워 k번째를 k % 6 몫에 줌 — 모두 합치면 빠짐·겹침 없이 전체, `tests/test_shard.py`). 타입·node 테스트·고른 파이썬 테스트·빌드는 `checks` 작업, 필수 검사 이름 `test`는 둘이 모두 통과해야 통과하는 모음 작업이 맡습니다(저장소 필수 검사 목록은 그대로). 로컬 `npm test`는 전처럼 전체를 한 번에 돕니다. 지킴이: `tests/ci-speed.test.mjs`. 사용량 측정·아이디어함은 ai-orchestrator에서만 합니다.

엔진 전환(2026-12-11, 허브 엔진 2.23.2): 옛 엔진 복사본 `scripts/orch/`를 지우고 허브 엔진을 `@engine-stable` 호출 파일로 부릅니다(허브 카나리를 통과한 엔진만 옵니다). CI의 `doc-sync`·`pii-scan`·`screens-needed`는 허브 엔진 액션으로 받습니다. 화면 파일 경로는 `docs/impact-map.json` `uiPaths`(바꾼 스텝은 impeccable 필수, 엔진 2.20.0), 화면과 무관한 경로는 `screensSkipPaths`(그것만 바뀐 PR은 화면 테스트를 건너뜀, 엔진 2.18.0). 동시 실행은 엔진 기본 2라 이 저장소에 변수를 넣지 않습니다(끄려면 Variable `ORCH_PARALLEL`=1, 엔진 2.23.3 — 허브 매뉴얼 8장). 토큰 점검은 순찰이 함(엔진 2.23.2).

CI `screens` 잡의 스크린샷 업로드(`actions/upload-artifact@v4`)는 `.screens/`가 숨김 폴더라 `include-hidden-files: true`가 있어야 남습니다(빠지면 "No files were found"로 사진 0장, 2026-12-18 고침, 허브 엔진 2.104.1 — 허브 설정 점검 6번이 빠지면 알려 줌).

엔진 2.15.1(2026-12-11): 선행 계획을 기다리던(`orch:wait`) 계획을 취소하면 취소 상태를 남겨, 그 계획을 `after`로 기다리던 계획이 바로 시작합니다. 취소했던 계획에 `orch:go`를 다시 붙이면 처음 시작과 똑같이 선행 계획 확인과 대기 순서를 거칩니다.

엔진 2.15.0(2026-12-11): 대체 검수가 판정 없이 끝나면 한 번 자동으로 다시 요청하고(일시정지·작업 시간대 밖이면 기다림), 재개(`orch:go`) 뒤에는 이번 요청 이후의 판정만 읽어 예전 오류로 바로 다시 멈추지 않습니다. 자동 모드에서 새 계획은 저장소마다 하나씩 시작합니다(저장소 잠금 `refs/orch-lock/start`). 검수 워크플로가 엔진을 깨울 때 실행 번호(`review_run`)를 넘겨, 오래된 실패 알림은 무시합니다. 자세한 내용은 [허브 매뉴얼](https://github.com/jonghee1998/ai-orchestrator/blob/main/docs/ORCH_MANUAL.md)의 '대체 검수가 판정 없이 끝났을 때'.

## 자동 모드 (`ORCH_AUTO`)

상황판(ai-orchestrator) AI 팀 탭의 **자동 모드** 스위치로 켜고 끕니다. 규칙은 [ai-orchestrator 매뉴얼 '자동 모드'](https://github.com/jonghee1998/ai-orchestrator/blob/main/docs/ORCH_MANUAL.md#자동-모드-orch_auto-상황판-ai-팀-탭-스위치)를 따릅니다. 단, 이 저장소에서는 실전 매매(6단계)와 주문 코드 변경은 사람이 승인합니다.

## 공개 로그 규칙

Actions 로그·step summary·notice는 누구나 볼 수 있는 공개 기록입니다. 다음은 쓰지 않습니다.

- 비밀값·토큰(이름만 적고 값은 쓰지 않음)
- 로그인 승인(디바이스) 승인 코드
- 외부 응답 본문 — 배포 smoke 실패 때에도 경로와 HTTP 상태만 남깁니다
- 실데이터(계좌·잔고·보유)
- DB 접속 오류 원문(호스트·사용자 이름) — 종류만 남깁니다(quant/dbconn.py). quant의 모든 접속은 quant/dbconn.py를 쓰거나 종류만 찍게 감쌉니다(tests/test_dbconn.py가 확인)
- Python 수집 HTTP 실패의 응답 본문 — 소스·HTTP 상태·대문자 오류 코드만(quant/ingest/http.py)

실패 진단에 남겨도 되는 것은 경로, HTTP 상태, 성공/실패/시간 초과 같은 상태 값입니다.

화면이 빈 데이터일 때 제목은 `components/ui.tsx` Connecting의 '데이터 연결 중'이고, 이유는 `lib/source.ts` readMarket과 같습니다(조건 → 이유):

- DATABASE_URL 없음 → DB 미설정
- daily_brief에 사용할 수 있는 요약 없음 → 요약 없음
- DB 읽기 오류 → DB 연결 실패

지금 이 규칙과 어긋나는 보호 경로 두 곳은 PM PR로 고칩니다: `deploy-cf.yml`(smoke 실패 응답 본문 출력, 옛 빈 데이터 문구), `codex-login.yml`(승인 코드 출력). 워크플로 본문 검사: tests/public-log.test.mjs (고칠 예정 목록 PENDING_PM_PR). `curl -o`·`tee`·`sort -o`·`cp`·`mv`·리다이렉션으로 응답 본문을 실행 요약(`$GITHUB_STEP_SUMMARY`)이나 `/dev/stderr`에 바로 쓰는 것도 이 검사가 막습니다. codex-login 승인 코드는 허브 본문이라 이 저장소 워크플로로 검사할 수 없습니다. securityStatusProblems는 PENDING_PM_PR가 남았거나, 이 문단 도입 문장 표시 또는 codex-login 승인 코드 출력 표시 중 하나라도 남아 있으면 로드맵 0.18을 done/na로 두지 못하게 막습니다.

## 워크플로 실패 숨김 방지

파이썬·노드 출력을 `| tee` 등으로 넘기는 run 단계는 맨 앞에 `set -o pipefail`을 두거나 같은 단계에 `shell: bash`를 적습니다.

- 이유: GitHub Actions 리눅스 러너는 shell을 적지 않으면 `bash -e`(pipefail 꺼짐)로 돌립니다. 이때 `python … | tee …`는 파이썬이 실패해도 tee의 성공이 결과가 되어 실행이 초록색으로 끝납니다. `shell: bash`는 `bash --noprofile --norc -eo pipefail`로 돌립니다. job·워크플로의 `defaults.run.shell`은 검사가 읽지 않으므로 그것만으로는 인정하지 않습니다.
- 검사: `tests/workflow-pipefail.test.mjs`(인터넷 없음, 파일만 읽음). 지원하지 않는 형태는 그 파일 맨 위 주석에 있습니다.
- 지금 어긋난 곳은 없습니다(`PENDING_PIPEFAIL`이 빈 목록). `kr-backfill.yml`과 `kr-fund-backfill.yml`은 2026-12-23 PM PR로 `set -o pipefail`을 넣어 고쳤습니다. 새로 어긋난 줄이 생기면 CI가 막습니다. `.github/`는 보호 경로라 PM PR로 고칩니다.

## 이 저장소 설정

공통 설정(엔진 Secrets·스위치 Variables·상황판)은 [허브 매뉴얼 8장](https://github.com/jonghee1998/ai-orchestrator/blob/main/docs/ORCH_MANUAL.md#8-처음-한-번-설정-저장소마다) 표를 따릅니다. 아래는 이 저장소에서 쓰는 이름 전체입니다(값은 쓰지 않음). CI `doc-sync`가 코드·워크플로가 읽는 이름이 이 표에 모두 있는지 확인합니다. 데이터 출처별 설명은 [DATA_SOURCES.md](DATA_SOURCES.md), 구조 변경 규칙은 `docs/impact-map.json`과 [허브 매뉴얼 11장](https://github.com/jonghee1998/ai-orchestrator/blob/main/docs/ORCH_MANUAL.md#11-구조정책-변경은-하나의-작업).

| 이름 | 종류 · 설정 위치 | 쓰는 곳 | 없거나 틀리면 |
| --- | --- | --- | --- |
| `CLAUDE_CODE_OAUTH_TOKEN`·`BOT_PAT`·`CODEX_AUTH_KEY` | Secret · 이 저장소 | 엔진, `brief`·`lab-fable`·`lab-idea` | 허브 8장 |
| `ORCH_SONNET`·`ORCH_OPUS`·`ORCH_FABLE`·`ORCH_CODEX`·`ORCH_PAUSED`·`ORCH_CODEX_DEV`·`ORCH_AUTO`·`ORCH_WINDOW`·`ORCH_DAILY_PLANS` | Variable · 이 저장소(상황판 스위치가 씀) | 엔진, 엔진 밖 AI 워크플로(허브 엔진 액션이 받아 둔 `$RUNNER_TEMP/orch/gate.mjs` — `brief`·`lab-fable`·`lab-idea`) | 허브 4장 기본값 |
| `ORCH_PARALLEL` | Variable · 선택(넣지 않음 — 엔진 기본 2, 끄려면 1) | 엔진(동시 실행 스텝 수) | 허브 8장 |
| `LAB_AUTO` | Variable · 선택 | `lab-idea` 주간 자동 아이디어(`on`일 때만) | 자동 아이디어 없음 |
| `LAB_COST_CHECKS` | 환경변수 · 선택(`0`이면 끔, 넣지 않으면 켬) | 새 기준 트랙 실행기(`quant/lab/track/run.py`)의 보고만 비용 검사(비용 2배·1975-05 전 0.50%·5거래일 늦춤) | 켬(판정·장부엔 영향 없음) |
| `LAB_MONTHLY_PLANS` | Variable · 선택 | `lab-idea` 월 실험 계획 상한(기본 10) | 기본값 |
| `DATABASE_URL` | Secret(Actions) + Cloudflare Worker 비밀값 · Neon | 수집·브리프·실험실 저장, `ledger`의 10차·후보 장부(SPY·환율 읽기), 화면 조회(`lib/source.ts`), 로그인·즐겨찾기(`lib/auth/store.ts`) | 화면 '데이터 연결 중', 수집은 건수만, 장부 단계 실패(종료 코드 1), 로그인 화면은 '지금은 로그인을 쓸 수 없어요' |
| `ADMIN_LOGIN_IDS` | Cloudflare Worker 비밀값 · 선택(Cloudflare 화면 Workers → quant-auto-trade → Settings → Variables and Secrets에서 직접 넣음, 종류는 Secret 권장. `wrangler.jsonc`의 `keep_vars: true` 덕에 Text 종류도 배포해도 남음. GitHub Secret 아님) | 관리자 아이디(쉼표로 여러 개, `lib/auth/core.ts` `isAdminLoginId`) — 관리자 화면 `/admin`을 이 아이디만 연다 | 관리자 없음(관리자 화면 404) |
| `TIINGO_TOKEN`·`FRED_API_KEY`·`DATA_GO_KR_KEY`·`FINNHUB_TOKEN`·`SEC_USER_AGENT`·`OPENDART_KEY`·`KRX_API_KEY` | Secret · 이 저장소 | `ingest`·`kr-*`·`dl-*` 수집(`quant/ingest`, `quant/kr`), `lab-data`의 `fred-long`·`oecd`는 `FRED_API_KEY`만, `etf-px`(17차 M 학습 패널 가격)는 `TIINGO_TOKEN`만 | 그 소스만 건너뜀 |
| `NAVER_CLIENT_ID`·`NAVER_CLIENT_SECRET` | Secret · 이 저장소 | 뉴스 수집, 브리프 종목 뉴스 보강 | 건너뜀 |
| `R2_ACCESS_KEY_ID`·`R2_SECRET_ACCESS_KEY`·`R2_ENDPOINT`·`R2_BUCKET` | Secret · 이 저장소 (Cloudflare R2) | 실험실·한국 자료 파일 보관, `ledger`의 주문 없는 장부(`ledger/r10/v1/`·`ledger/cand/v1/`·`ledger/r16/v1/`·`ledger/r18/v1/`(18차 K1), 16차 얼린 모델 `ledger/r16/models/`) | 해당 작업 실패 |
| `CLOUDFLARE_API_TOKEN`·`CLOUDFLARE_ACCOUNT_ID` | Secret · 이 저장소 | `deploy-cf`(화면 → Cloudflare Workers) | 없으면 배포 건너뜀(로그 "Cloudflare 키 없음 — 건너뜀"), 틀리면 배포 실패 |
| `K5_RERUN`·`K6_RERUN`·`K7_RERUN`·`K8_RERUN`·`K9_RERUN` | 실행 환경변수 · 워크플로에 없음(일부러) | 한 번만 도는 5~9차 실험 잠금 해제(`quant/kr/experiments5.py`~`experiments9.py`) | 잠금 유지(정상) |
| `R10_RERUN`·`R11_RERUN`·`R12_RERUN`·`R13_RERUN`·`R14_RERUN`·`R15_RERUN`·`R17_RERUN`·`R18_RERUN`·`R19_RERUN`·`R20_RERUN`·`R21_RERUN`·`TK_RERUN` | 실행 환경변수 · 워크플로에 없음(일부러) | 한 번만 도는 10~15·17~21차 측정과 새 기준 트랙 테스트 확인(`TK_<트랙>_<번호>_OOS`)의 잠금 해제(`quant/forecast/round10.py`~`round15.py`, `round17.py`~`round21.py` — 확인 R17C·R18C·R19C 포함, `quant/lab/track/run.py`) — 사람이 이유를 적을 때만, 다시 재면 누적 시도가 는다. 추세선 돌파 두 id(`TK_RULE_10`·`TK_RULE_11`)는 `TK_RERUN`을 보지 않고 코드의 승인 목록(`quant/lab/track/tests_bo.py` `RERUN`, 사용자 승인 2026-12-25)으로 한 번만 다시 잰다(잠금 `<id>_OOS2_LOCK`, 세 번째 없음). 새 환경변수 없음: 새 기준 트랙은 `lab-kr`의 기존 `ids`에 `TK_X@M_all`(판 하나)·`TK_GATES`(관문, 시도 0)도 적는다(`docs/LAB_RUN.md`) | 잠금 유지(정상) |
| `ECOS_API_KEY` | Secret · 이 저장소 | 한국은행 ECOS 인증키 — `python -m quant.ingest.ecos`(기준금리·국고채 3년·원/달러·소비자물가 → `macro_series`) | 건너뜀 |
| `PW_APT_CACHE` | 워크플로 env · `.github/workflows/ci.yml` screens 잡 "Playwright 브라우저 설치" 단계(값 `~/.orch-apt`, 바로 앞 "시스템 패키지 보관함" 단계의 `actions/cache`가 보관) | 엔진 `pw-install.sh`(허브 엔진 2.178.0, 브라우저용 시스템 패키지 .deb 보관) | 없거나 엔진이 2.178.0 전이면 매번 미러에서 받음(미러가 느리면 화면 검사가 실패할 수 있음) |

연결 관계: 수집 워크플로(Secrets) → Neon·R2 → `brief`(AI, 관문 통과 시) → `daily_brief` → 화면(Worker 비밀값 `DATABASE_URL`). `ledger`(한국 시각 화~토 11:17, AI 없음·주문 없음)는 KRX 일별 ETF를 받은 뒤 10차 기준 3줄, 13·14차 후보 5줄, 16차 실시간 줄 P2·P3·P4, 18차 실시간 줄 K1의 그날 신호를 R2에만 적고, 공개 로그에는 날짜·건수만 남깁니다. 상황판 스위치는 엔진과 `brief`·`lab-*`에 똑같이 적용됩니다. 키가 실제로 들어갔는지는 '사람 할 일' Issue에서 확인하며, 확인 전에는 미확인입니다.

엔진 밖에서 Claude를 직접 부르는 워크플로(`brief`·`lab-fable`·`lab-idea`)는 단계마다 `CLAUDE_CODE_PROMPT_CACHE_TTL: 5m`·`CLAUDE_CODE_DISABLE_BUNDLED_SKILLS: '1'`·`--tools`(허용한 도구와 Agent만)를 넣고, 바로 다음 두 단계에서 엔진 `tokens.mjs`로 사용량을 기록하고 올립니다(아티팩트 `orch-tokens_brief-write_…`·`orch-tokens_lab-…`). 빠지면 `tests/workflow-ai-cost.test.mjs`가 실패합니다.

`lab-fable`의 판정 글 끝에는 '테스트별 최종 판정' 표가 있고, 글을 올리기 전에 `scripts/lab_verdicts.py check`가 표를 확인합니다(틀리면 글은 올리고 실행을 실패로 끝냄). `ingest`는 수집·요약 뒤에 `scripts/lab_verdicts.py save`로 새 판정을 DB `lab_verdicts`에 넣어, 떨어진 테스트가 실험실 화면의 유망에서 빠집니다(하루 두 번, AI 없음, 권한은 그대로 `contents: read`). 표가 틀린 판정 Issue가 있으면 `ingest`의 마지막 단계만 실패하고, 그 Issue의 표를 고치면 풀립니다. 새 기준 트랙 결과가 없던 실행의 글은 표가 없고, 올릴 때 TK_ 글자를 빼므로 걸리지 않습니다. 이미 저장된 줄은 Issue를 고쳐도 바뀌지 않습니다. 이 연결이 끊기거나 판정 지시의 표를 읽는 코드가 못 읽게 되면 `tests/lab-verdict-workflow.test.mjs`·`tests/test_lab_verdict_prompt.py`가 실패합니다.

## 보안 헤더 (2026-12-12)

`next.config.ts`의 `headers()`가 모든 경로(`/:path*`)에 기본 보안 헤더 네 가지를 붙입니다: `X-Content-Type-Options: nosniff`, `Referrer-Policy: strict-origin-when-cross-origin`, `X-Frame-Options: SAMEORIGIN`(같은 사이트만 틀(iframe)에 넣을 수 있음), `Permissions-Policy: camera=(), microphone=(), geolocation=()`. 허브와 같은 목록이고, 허브 매일 점검 S3가 이 네 이름을 확인하며 `tests/security-headers.test.mjs`가 값을 확인합니다. 화면을 깨뜨릴 수 있는 콘텐츠 보안 정책(CSP)은 쓰는 외부 주소를 확인한 뒤 사람이 정합니다.

## 화면 테스트 (2026-12-12)

`npm run build` 뒤 `npm run screens`(= `node scripts/screens/run.mjs`, CI `screens` 잡이 이 이름으로 부름)가 앱을 DB 없이(`DATABASE_URL` 지움) 띄우고 `scripts/screens/routes.mjs`의 모든 화면(지금 9개)을 엽니다. 확인: 응답 200·서버 오류 화면 아님·화면 글자, 서버 로그 오류 없음, 390폭 브라우저에서 페이지 오류·가로 넘침 없음과 스크린샷(`.screens/`). DB가 없으니 모든 화면은 '데이터 연결 중' 상태로 뜨는 것이 정상이고, 운영 DB에 닿지 않으며 비밀값이 필요 없습니다. CI `screens` 잡이 이 파일이 있으면 자동으로 돌립니다.
새 화면(`app/**/page.tsx`)을 만들면 `routes.mjs`에 한 줄을 더합니다. 빠지면 `tests/screens-routes.test.mjs`가 실패하고, 허브 doc-sync와 매일 점검 U3도 잡습니다. 데이터가 채워진 화면 확인(가짜 데이터)은 아직 없습니다.

화면 검사용 브라우저 설치(2026-12-23, 허브 엔진 2.170.0): CI `screens` 잡의 "Playwright 브라우저 설치" 단계는 엔진 공통 `$RUNNER_TEMP/orch/pw-install.sh chromium webkit`을 씁니다. 6분에 끊고, 끊긴 설치가 남긴 apt-get·dpkg를 정리한 뒤 한 번 더 깔고, 두 번째도 안 되면 잡이 실패합니다(사파리 사진 검사는 건너뛰지 않음). 단계 제한 16분, 잡 제한 25분. 엔진이 그 전 판이면 예전 명령(`npx playwright install --with-deps chromium webkit`)으로 깝니다. 전에는 시간 제한·다시 깔기가 없어 설치가 멈추면 잡 20분을 다 쓰고 실패했습니다.

화면 검사 시스템 패키지 보관(2026-12-23, 허브 엔진 2.178.0): 설치 앞에서 `actions/cache`로 `~/.orch-apt`를 열고(열쇠 `orch-apt-<ImageOS>-<ImageVersion>-<arch>-wk-<package-lock 해시>`, 같은 이미지 보관본도 꺼냄, 실패해도 계속) 설치 단계에 `PW_APT_CACHE: ~/.orch-apt`를 넘깁니다. `pw-install.sh`가 보관한 .deb를 넣고 설치가 되면 받은 .deb를 모읍니다. 계기: 퀀트 #671 화면 검사가 미러 약 100KB/s로 webkit용 140MB를 두 번 다 못 받아 실패. 엔진이 2.178.0 전이면 이 env는 무시됩니다. 지키는 테스트: 허브 `scripts/orch/pw-install.test.mjs`.

CI `pytest` 잡(전체 파이썬 6갈래)의 패키지 설치(2026-12-23): 엔진 구현 잡이 이 저장소에 보관해 둔 설치된 가상 환경(`~/.orch-venv`, 허브 엔진 2.109.0, 열쇠 `orch-venv-<OS>-<arch>-py<판>-<requirements.txt 해시>`)을 먼저 꺼내고(`actions/cache/restore`, 못 꺼내도 계속), 그 위에 `pip install -q -r requirements.txt`로 맞춥니다. CI는 보관하지 않습니다(엔진 구현 잡만 보관). 전에는 갈래마다 설치 50초(#667). 갈래마다 오래 걸린 테스트 20개를 `--durations=20`으로 남깁니다(#667에서 갈래 1이 5분 44초, 3이 3분 25초 — 무거운 테스트를 찾으려고). 지키는 테스트: `tests/ci-speed.test.mjs`.

CI 파이썬 6갈래(2026-12-23, 처음엔 3) 고르게 나누기: `tests/conftest.py`가 `tests/shard_weights.json`(CI `--durations` 결과에서 3초 넘은 테스트와 초)을 읽어, 기록된 테스트를 무거운 순으로 가장 덜 찬 갈래에 먼저 주고 나머지는 예전처럼 이름 순 `k % n`(n = 갈래 수)으로 나눕니다. 같은 갈래 안 순서는 그대로 둡니다(앞에 모으면 xdist가 처음 묶음을 작업자 하나에 줘서 줄을 섬). 기록에 없는 새 테스트도 빠지지 않습니다(가벼운 쪽으로 감). 기록이 낡으면 CI 로그의 `slowest 20 durations`로 파일을 다시 만듭니다. 전에는 갈래 3에 174·83·55·55초짜리가 몰려 4분 54초, 갈래 1·2는 2분 36~38초(#669). 지키는 테스트: `tests/test_shard.py`.
