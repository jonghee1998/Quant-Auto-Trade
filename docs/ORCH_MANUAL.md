# 오케스트레이터 운영 매뉴얼

이 저장소는 [ai-orchestrator](https://github.com/jonghee1998/ai-orchestrator) 엔진을 그대로 씁니다. 운영 방법(계획 Issue, `orch:go`, ON/OFF, 승인, 멈췄을 때)은 원본 매뉴얼을 따릅니다: https://github.com/jonghee1998/ai-orchestrator/blob/main/docs/ORCH_MANUAL.md

이 저장소만의 차이: 공개 저장소라 실데이터·비밀값 금지(CLAUDE.md), CI에 개인정보 검사(`scripts/orch/pii-scan.mjs`), Python 패키지(`requirements.txt`)를 구현·검수·CI 환경이 설치합니다. 사용량 측정·아이디어함은 ai-orchestrator에서만 합니다.

## 자동 모드 (`ORCH_AUTO`)

상황판(ai-orchestrator) AI 팀 탭의 **자동 모드** 스위치로 켜고 끕니다. 규칙은 [ai-orchestrator 매뉴얼 '자동 모드'](https://github.com/jonghee1998/ai-orchestrator/blob/main/docs/ORCH_MANUAL.md#자동-모드-orch_auto-상황판-ai-팀-탭-스위치)를 따릅니다. 단, 이 저장소에서는 실전 매매(6단계)와 주문 코드 변경은 사람이 승인합니다.

## 공개 로그 규칙

Actions 로그·step summary·notice는 누구나 볼 수 있는 공개 기록입니다. 다음은 쓰지 않습니다.

- 비밀값·토큰(이름만 적고 값은 쓰지 않음)
- 로그인 승인(디바이스) 승인 코드
- 외부 응답 본문 — 배포 smoke 실패 때에도 경로와 HTTP 상태만 남깁니다
- 실데이터(계좌·잔고·보유)

실패 진단에 남겨도 되는 것은 경로, HTTP 상태, 성공/실패/시간 초과 같은 상태 값입니다.

화면이 빈 데이터일 때 제목은 `components/ui.tsx` Connecting의 '데이터 연결 중'이고, 이유는 `lib/source.ts` readMarket과 같습니다(조건 → 이유):

- DATABASE_URL 없음 → DB 미설정
- daily_brief에 사용할 수 있는 요약 없음 → 요약 없음
- DB 읽기 오류 → DB 연결 실패

지금 이 규칙과 어긋나는 보호 경로 두 곳은 PM PR로 고칩니다: `deploy-cf.yml`(smoke 실패 응답 본문 출력, 옛 빈 데이터 문구), `codex-login.yml`(승인 코드 출력).
