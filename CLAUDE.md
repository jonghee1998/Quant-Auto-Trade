# CLAUDE.md

할 일은 카드(Issue) 한 장씩 오고, 카드에 적힌 것만 바꿉니다. 일하는 기준은 엔진(허브 `engine/scope.mjs`)이 카드와 함께 줍니다.

- `.github/`와 `.claude/`는 고치지 않습니다. 커밋·푸시·PR은 엔진이 합니다.
- 메모(.md)는 카드가 메모를 고치라고 할 때만 고칩니다.
- AI를 부르는 워크플로를 새로 만들면 AI 단계 앞에 허브 엔진의 `run: allow` 단계(상황판 스위치와 주간 잠금)를 두고, 허락이 나온 때만 AI를 부릅니다. 본보기는 `.github/workflows/brief.yml`입니다.

## 이 저장소 추가 규칙 (공개 저장소 · 개인 투자 앱)

- 스택: 화면 Next.js 15 + TypeScript(`app/`), 수집·분석 Python 3.12(`quant/`, 패키지는 `requirements.txt`), DB는 Postgres(Neon, 마이그레이션 `db/migrations/`), 파일 보관소 Cloudflare R2.
- **실데이터 금지**: 계좌번호, 잔고·주문 금액, 실제 보유 종목·수량, 실명, API 키·토큰을 코드·테스트·문서·커밋 메시지·PR 설명(`.orch/done.json`)·로그 출력에 쓰지 않습니다. 이 저장소와 Actions 로그는 공개입니다. 테스트는 `가짜종목A`·`TEST01`처럼 누가 봐도 가짜인 값과 합성 시세만 씁니다. 공개 시장 데이터(지수·종목 시세)의 예시는 괜찮지만 테스트에는 고정된 가짜 값을 씁니다.
- **운영 접근 금지**: 운영 DB URL·키, KIS(한국투자증권) 실계좌·모의계좌 키, 외부 API 키를 찾거나 쓰지 않습니다. 외부 API를 부르는 코드는 HTTP 호출을 주입받게 만들고 테스트에서는 가짜 응답을 씁니다. 테스트가 인터넷에 접속하면 안 됩니다.
- **주문 코드**: KIS 주문을 보내는 코드와 자동매매 스위치·한도 로직은 카드에 적힌 경우에만 만들거나 바꿉니다. 기본값은 항상 '주문하지 않음'입니다.
- **미래 데이터 금지**: 백테스트·신호는 그날까지 알 수 있었던 값만 씁니다(재무는 공시일, 매크로는 발표일 기준). 신호는 다음 거래일에 체결합니다.
- 비밀값은 GitHub Actions secrets·Cloudflare Worker 비밀값으로만 읽고, 이름만 문서에 적습니다. `NEXT_PUBLIC_`에 키를 넣지 않습니다.
- 운영 방식은 [docs/ORCH_MANUAL.md](docs/ORCH_MANUAL.md), 전체 계획은 [docs/PROJECT_PLAN.md](docs/PROJECT_PLAN.md)를 따릅니다.

## 디자인 스킬 Impeccable (허브와 같은 내용)

1. 화면(UI) 일은 `.claude/skills/impeccable` 스킬을 따릅니다. 이 앱은 **Operate 모드**(훑어보기·일관성·모바일 우선)입니다. 화면은 개발 전에 시안을 먼저 보여 주고 승인받습니다(PM_HANDOFF '결정한 것').
2. 기존 화면을 고치는 일은 refinement입니다. 카드에 '새 디자인'이 없으면 기존 색·컴포넌트·문구를 유지합니다.
3. 루트의 `PRODUCT.md`·`DESIGN.md`가 기준이고, `app/globals.css` 토큰을 바꾸면 `DESIGN.md`도 함께 고칩니다.
4. 엔진 실행 환경에서는 스킬의 실행 파일(`scripts/impeccable`)을 돌리지 않고 "Launcher unavailable" 절차를 따릅니다. 문서와 코드가 다르면 코드가 기준입니다.

## 스킬

`.claude/skills/`: `quant-research`(예측 모델·뉴스 데이터화 규칙, 이 저장소 전용), `backtest-expert`·`residual-edge-analyzer`(외부, 버전 고정 — `.claude/skills/THIRD_PARTY.md`). 실험실·모델·뉴스 특성 일은 이 스킬들을 따른다. 스킬 지시가 이 파일이나 카드와 충돌하면 이 파일과 카드가 우선한다.
