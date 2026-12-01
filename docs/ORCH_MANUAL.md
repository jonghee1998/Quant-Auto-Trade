# 오케스트레이터 운영 매뉴얼

이 저장소는 [ai-orchestrator](https://github.com/jonghee1998/ai-orchestrator) 엔진을 그대로 씁니다. 운영 방법(계획 Issue, `orch:go`, ON/OFF, 승인, 멈췄을 때)은 원본 매뉴얼을 따릅니다: https://github.com/jonghee1998/ai-orchestrator/blob/main/docs/ORCH_MANUAL.md

이 저장소만의 차이: 공개 저장소라 실데이터·비밀값 금지(CLAUDE.md), CI에 개인정보 검사(`scripts/orch/pii-scan.mjs`), Python 패키지(`requirements.txt`)를 구현·검수·CI 환경이 설치합니다. 사용량 측정·아이디어함은 ai-orchestrator에서만 합니다.

## 자동 모드 (`ORCH_AUTO`)

상황판(ai-orchestrator) AI 팀 탭의 **자동 모드** 스위치로 켜고 끕니다. 규칙은 [ai-orchestrator 매뉴얼 '자동 모드'](https://github.com/jonghee1998/ai-orchestrator/blob/main/docs/ORCH_MANUAL.md#자동-모드-orch_auto-상황판-ai-팀-탭-스위치)를 따릅니다. 단, 이 저장소에서는 실전 매매(6단계)와 주문 코드 변경은 사람이 승인합니다.

## 이 저장소 설정

공통 설정(엔진 Secrets·스위치 Variables·상황판)은 [허브 매뉴얼 8장](https://github.com/jonghee1998/ai-orchestrator/blob/main/docs/ORCH_MANUAL.md#8-처음-한-번-설정-저장소마다) 표를 따릅니다. 아래는 이 저장소에서 쓰는 이름 전체입니다(값은 쓰지 않음). CI `doc-sync`가 코드·워크플로가 읽는 이름이 이 표에 모두 있는지 확인합니다. 데이터 출처별 설명은 [DATA_SOURCES.md](DATA_SOURCES.md), 구조 변경 규칙은 `docs/impact-map.json`과 [허브 매뉴얼 11장](https://github.com/jonghee1998/ai-orchestrator/blob/main/docs/ORCH_MANUAL.md#11-구조정책-변경은-하나의-작업).

| 이름 | 종류 · 설정 위치 | 쓰는 곳 | 없거나 틀리면 |
| --- | --- | --- | --- |
| `CLAUDE_CODE_OAUTH_TOKEN`·`BOT_PAT`·`CODEX_AUTH_KEY` | Secret · 이 저장소 | 엔진, `brief`·`lab-fable`·`lab-idea` | 허브 8장 |
| `NTFY_TOPIC` | Secret · 선택(쓰지 않음) | 엔진 알림 | 알림 생략 |
| `ORCH_SONNET`·`ORCH_OPUS`·`ORCH_FABLE`·`ORCH_CODEX`·`ORCH_PAUSED`·`ORCH_CODEX_DEV`·`ORCH_AUTO`·`ORCH_WINDOW`·`ORCH_DAILY_PLANS` | Variable · 이 저장소(상황판 스위치가 씀) | 엔진, 엔진 밖 AI 워크플로(`scripts/orch/gate.mjs`) | 허브 4장 기본값 |
| `LAB_AUTO` | Variable · 선택 | `lab-idea` 주간 자동 아이디어(`on`일 때만) | 자동 아이디어 없음 |
| `LAB_MONTHLY_PLANS` | Variable · 선택 | `lab-idea` 월 실험 계획 상한(기본 10) | 기본값 |
| `DATABASE_URL` | Secret(Actions) + Cloudflare Worker 비밀값 · Neon | 수집·브리프·실험실 저장, 화면 조회(`lib/source.ts`) | 화면 '데이터 연결 중', 수집은 건수만 |
| `TIINGO_TOKEN`·`FRED_API_KEY`·`DATA_GO_KR_KEY`·`FINNHUB_TOKEN`·`SEC_USER_AGENT`·`OPENDART_KEY`·`KRX_API_KEY` | Secret · 이 저장소 | `ingest`·`kr-*`·`dl-*` 수집(`quant/ingest`, `quant/kr`) | 그 소스만 건너뜀 |
| `NAVER_CLIENT_ID`·`NAVER_CLIENT_SECRET` | Secret · 이 저장소 | 뉴스 수집, 브리프 종목 뉴스 보강 | 건너뜀 |
| `R2_ACCESS_KEY_ID`·`R2_SECRET_ACCESS_KEY`·`R2_ENDPOINT`·`R2_BUCKET` | Secret · 이 저장소 (Cloudflare R2) | 실험실·한국 자료 파일 보관 | 해당 작업 실패 |
| `CLOUDFLARE_API_TOKEN`·`CLOUDFLARE_ACCOUNT_ID` | Secret · 이 저장소 | `deploy-cf`(화면 → Cloudflare Workers) | 배포 실패 |
| `K5_RERUN`·`K6_RERUN` | 실행 환경변수 · 워크플로에 없음(일부러) | 한 번만 도는 5·6차 실험 잠금 해제(`quant/kr/experiments5.py`·`experiments6.py`) | 잠금 유지(정상) |

연결 관계: 수집 워크플로(Secrets) → Neon·R2 → `brief`(AI, 관문 통과 시) → `daily_brief` → 화면(Worker 비밀값 `DATABASE_URL`). 상황판 스위치는 엔진과 `brief`·`lab-*`에 똑같이 적용됩니다. 키가 실제로 들어갔는지는 '사람 할 일' Issue에서 확인하며, 확인 전에는 미확인입니다.

