# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Stack
- 화면은 Next.js 15 + TypeScript(`app/`), Cloudflare Workers에 배포한다. 수집·분석은 Python 3.12(`quant/`), DB는 Postgres(Neon 무료), 파일 보관소는 Cloudflare R2. (근거: docs/PROJECT_PLAN.md '구조'·'사용자 결정 (2026-11-25)', CLAUDE.md)

## Users
- 한 사람의 개인 투자자 본인이 쓰는 개인 투자 앱이다. 아침에 앱을 열어 밤사이 미국 장·오늘 한국 장·관심종목에 무슨 일이 있었는지 3분 안에 파악하는 것이 일이다. (근거: docs/PROJECT_PLAN.md '앱이 할 일' 1번)
- 다른 이용자 집단은 문서에 없다. (사람 확인 필요)

## Product Purpose
- 최종 목표는 "자동매매가 굴려주는 좋은 포트폴리오"다. 국내 상장 ETF로 국장·미장·현금 중 어디에 있을지 매일 확인하고, 신호가 확실하게 바뀔 때만 갈아탄다. (근거: docs/PROJECT_PLAN.md '최종 목표 (2026-12-02 개정)')
- 앱이 할 일은 세 가지다: 오늘 현황, 주요 뉴스(한·미 시장·관심종목 뉴스·공시를 중복 없이 추림), 자동매매. (근거: docs/PROJECT_PLAN.md '앱이 할 일')
- 성공은 단계별 합격 기준으로 잰다. 비용 포함, 세 조건 모두 만족: 매달 시작하는 1년 구간의 55% 이상에서 S&P500 원화 보유(배당 포함)보다 좋고, 1년 구간을 이어 붙인 연복리가 더 높고, DSR ≥ 0.5. 장부 24개월 → 모의투자, 장부 + 모의 36개월 → 실계좌 소액. (근거: docs/PROJECT_PLAN.md '최종 목표' 2026-12-05 개정, docs/PM_HANDOFF.md '결정한 것' 2026-12-05)
- 못 이기면 기본값은 S&P500 원화 보유 + 자동 적립이다. (근거: docs/PROJECT_PLAN.md '최종 목표' '못 이기면')

## Positioning
- 문서에 경쟁 제품·차별점 주장은 없다. 문서가 정한 것은 방식뿐이다: 규칙 기반 뉴스 추리기(유료 AI 요약 없음), 그리고 과거 자료 → 주문 없는 장부 → 모의 순서로 새 자료에서 거른 규칙만 돈을 거는 단계로 올린다. (근거: docs/PROJECT_PLAN.md '앱이 할 일' 2번·'최종 목표') 그 이상의 포지셔닝은 (사람 확인 필요)

## Operating Context
- 수집은 GitHub Actions가 매일 돌고 화면은 DB의 요약(`daily_brief`)을 읽는다. 데이터가 없으면 빈 데이터와 이유를 보이고 화면은 "데이터 연결 중"이다. (근거: docs/PM_HANDOFF.md '현재 상태')
- 화면은 시장(오늘·트렌드)과 투자(실험실·백테스트·투자) 두 탭이다. (근거: docs/PM_HANDOFF.md '현재 상태')
- 신호는 그날까지 알 수 있었던 값만 쓰고 다음 거래일에 체결한다. 재무는 공시일, 매크로는 발표일 기준이다. (근거: docs/PROJECT_PLAN.md '검증 절차')
- 저장소는 공개이고 내부 데이터는 DB에 두고 토큰으로 접근한다. (근거: docs/PROJECT_PLAN.md '사용자 결정 (2026-11-25)', docs/PM_HANDOFF.md '결정한 것')

## Capabilities and Constraints
- 거래 상품은 국내 상장 ETF(코스피200 추종, S&P500 추종 등)와 원화 현금이다. 레버리지·인버스는 쓰지 않고 개별종목은 다음 단계다. (근거: docs/PROJECT_PLAN.md '최종 목표' '무엇을', '사용자 결정 (2026-12-02)')
- 기준선은 S&P500 원화 보유(배당 포함)다. 낙폭은 보고만 하고 탈락 기준이 아니다(수익 최우선). (근거: docs/PROJECT_PLAN.md '최종 목표', '사용자 결정 (2026-12-02)')
- 실전 주문은 기본 꺼짐이다. 신호만 기록 → 모의계좌 → 실계좌 소액 순서이고, 주문 한도·끄기 스위치를 둔다. 실전 매매와 주문 코드 변경은 사람이 승인한다. (근거: docs/PROJECT_PLAN.md '최종 목표' '주문'·'매매 안전장치', docs/PM_HANDOFF.md '결정한 것')
- 뉴스 요약에 유료 AI를 쓰지 않는다. (근거: docs/PROJECT_PLAN.md '사용자 결정 (2026-11-25)', docs/PM_HANDOFF.md '결정한 것')
- 폰 알림은 쓰지 않는다. (근거: docs/roadmap.json '모바일 알림' 항목 note '사용자 결정: 폰 알림 안 씀')
- 계좌(일반·ISA·연금저축)는 전략이 나온 뒤 세후 비교로 정한다. 판정은 세금이 붙지 않는 계좌 기준이다. (근거: docs/PROJECT_PLAN.md '사용자 결정 (2026-12-02)'·'최종 목표')
- 공개 저장소라 계좌·금액·보유·수량을 코드·로그·문서에 남기지 않는다. (근거: docs/PROJECT_PLAN.md '최종 목표' '주문', CLAUDE.md)

## Brand Commitments
- 이름·말투·로고에 대한 구속력 있는 결정은 문서에 없다. (사람 확인 필요)
- 화면은 개발 전에 시안을 먼저 보여 주고 승인받는다. 승인된 시안: https://claude.ai/artifact/EX1zt5fa8FBmd3D58fzob5 (근거: docs/PM_HANDOFF.md '결정한 것'·'현재 상태')

## Evidence on Hand
- 실제 시세·재무·뉴스는 매일 수집으로 DB·R2에 쌓인다. 실험 결과는 `docs/LAB_RESULTS.md`, 운영 규칙은 `docs/LAB.md`. (근거: docs/PM_HANDOFF.md '현재 상태')
- 사용자 인터뷰, 후기, 사용 통계는 없다. 지어내지 않는다.

## Product Principles
- 이기지 못한 전략을 답으로 내놓지 않는다. 기본값은 S&P500 보유이고, 후보는 새 자료에서 단계마다 다시 거른다. (근거: docs/PROJECT_PLAN.md '최종 목표', docs/PM_HANDOFF.md '결정한 것' 2026-12-03·2026-12-05)
- 주문하지 않음이 기본이다. 주문은 사람이 명시한 단계에서만 연다. (근거: docs/PROJECT_PLAN.md '최종 목표' '주문')
- 미래 데이터를 쓰지 않는다. 신호는 다음 거래일에 체결한다. (근거: docs/PROJECT_PLAN.md '검증 절차')
- 한 사람이 3분 안에 훑는 화면이다. 없는 데이터는 숫자를 지어내지 않고 이유를 말한다. (근거: docs/PROJECT_PLAN.md '앱이 할 일' 1번, docs/PM_HANDOFF.md '현재 상태')

## Accessibility & Inclusion
- 제품별 접근성 기준은 문서에 정해진 것이 없다. 코드에는 `prefers-reduced-motion` 대응과 포커스 윤곽선이 있다. (근거: app/globals.css) 필요한 표준은 (사람 확인 필요)
