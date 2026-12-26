# orch-screens (엔진이 자동으로 씀 — 손대지 마세요)

CI 화면 검사(screens)가 찍은 폰 폭 사진을 PR별로 모아 둡니다(엔진 2.153.0).
PM은 `node scripts/orch/fetch-screens.mjs <owner/repo> <PR 번호>`로 받아 봅니다.
이 갈래는 올릴 때마다 부모 없는 커밋 하나로 새로 쓰고, 14일 지난 묶음은 지웁니다.
