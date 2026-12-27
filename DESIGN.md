---
name: Quant Auto Trade
description: "종이 같은 바탕 + 먹색 글자. 색은 뜻이 있을 때만 쓴다 (app/globals.css 주석)"
colors:
  bg: "#F3F4F1"
  card: "#fff"
  ink: "#15171C"
  sub: "#585D66"
  mute: "#666B73"
  line: "#ECEDE9"
  edge: "#D9DBD5"
  up: "#C8241B"
  down: "#1B5FC8"
  ok: "#1F8A4C"
  amber: "#B7791F"
  warn-bg: "#FFF4DD"
  warn: "#7A4B00"
  dark-sub: "#B4B9C2"
  dark-line: "#2C3038"
typography:
  body:
    fontFamily: "'IBM Plex Sans KR', 'Apple SD Gothic Neo', 'Noto Sans KR', system-ui, sans-serif"
    fontSize: "15px"
    fontWeight: 400
    lineHeight: 1.5
  title:
    fontFamily: "'IBM Plex Sans KR', 'Apple SD Gothic Neo', 'Noto Sans KR', system-ui, sans-serif"
    fontSize: "26px"
    fontWeight: 600
    lineHeight: 1.2
    letterSpacing: "-0.02em"
  card-title:
    fontFamily: "'IBM Plex Sans KR', 'Apple SD Gothic Neo', 'Noto Sans KR', system-ui, sans-serif"
    fontSize: "15px"
    fontWeight: 600
    letterSpacing: "-0.01em"
  caption:
    fontFamily: "'IBM Plex Sans KR', 'Apple SD Gothic Neo', 'Noto Sans KR', system-ui, sans-serif"
    fontSize: "12.5px"
    fontWeight: 400
rounded:
  card: "14px"
  seg: "11px"
  btn: "10px"
  chip: "17px"
  tag: "10px"
spacing:
  card-x: "16px"
  card-top: "12px"
  card-pad-y: "14px"
  card-pad-x: "16px"
components:
  card:
    backgroundColor: "{colors.card}"
    textColor: "{colors.ink}"
    rounded: "{rounded.card}"
    padding: "14px 16px"
  card-dark:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.card}"
    rounded: "{rounded.card}"
    padding: "14px 16px"
  button-primary:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.card}"
    rounded: "{rounded.btn}"
    padding: "0 16px"
    height: "40px"
  button-ghost:
    backgroundColor: "{colors.card}"
    textColor: "{colors.ink}"
    rounded: "{rounded.btn}"
    padding: "0 16px"
    height: "40px"
  chip:
    backgroundColor: "{colors.card}"
    textColor: "{colors.ink}"
    rounded: "{rounded.chip}"
    padding: "0 14px"
    height: "34px"
  tag-warn:
    backgroundColor: "{colors.warn-bg}"
    textColor: "{colors.warn}"
    rounded: "{rounded.tag}"
    padding: "2px 8px"
---

# Design System: Quant Auto Trade

## Overview

**Creative North Star: (사람 확인 필요)** — 비유 이름은 코드·문서에 근거가 없어 짓지 않았다.

개인 투자자 한 사람이 아침에 폰으로 3분 안에 훑는 화면이다(PRODUCT.md '앱이 할 일'). 앱은 Impeccable **Operate 모드**(훑어보기·일관성·모바일 우선)이고, 승인된 시안(https://claude.ai/artifact/EX1zt5fa8FBmd3D58fzob5, docs/PM_HANDOFF.md '현재 상태')을 그대로 옮긴 Next.js 화면이다. 코드 주석의 한 줄 원칙은 "종이 같은 바탕 + 먹색 글자. 색은 뜻이 있을 때만 쓴다"(`app/globals.css` 1줄)다.

**Key Characteristics:**
- 한 칸짜리 세로 열(`.page` 최대 폭 480px), 카드를 위에서 아래로 쌓는다.
- 색은 오름·내림·좋음·주의처럼 뜻이 있을 때만 쓴다.
- 숫자는 `tabular-nums`로 자리를 맞춘다.
- 화면 아래에 띄운 알약 모양 탭 두 개(시장·투자). 내 정보는 시장·투자 화면 제목 줄 오른쪽 위 사람 아이콘으로 들어간다.

## Colors

종이빛 바탕, 먹색 글자, 색은 의미 신호로만 쓰는 팔레트다. 아래 이름은 코드의 CSS 변수 이름이며 별도 색 이름은 짓지 않았다(사람 확인 필요).

### Neutral
- **bg** (#F3F4F1): 화면 바탕(종이 같은 바탕).
- **card** (#fff): 카드·버튼(ghost)·입력칸의 바탕.
- **ink** (#15171C): 본문 글자, 어두운 카드(`.dark`)·활성 탭·기본 버튼의 바탕.
- **sub** (#585D66): 보조 글자(`.sub`), 비활성 탭, 변화 없음(`.flat`).
- **mute** (#666B73): 가장 작은 보조 글자(`.muted`).
- **line** (#ECEDE9): 카드 테두리·행 구분선·막대 트랙.
- **edge** (#D9DBD5): 입력·칩·버튼(ghost)·탭 테두리, 점선 카드(`.planned`).
- **dark-sub** (#B4B9C2): 어두운 카드 안의 보조 글자.
- **dark-line** (#2C3038): 어두운 카드 안의 구분선.

### Semantic
- **up** (#C8241B): 오름 — 빨강. 한국식 관례.
- **down** (#1B5FC8): 내림 — 파랑. 한국식 관례. 포커스 윤곽선(`:focus-visible`)에도 쓴다.
- **ok** (#1F8A4C): 좋음 — 초록. 후보·좋은 쪽 막대.
- **amber** (#B7791F): 주의 — 호박색. 보류 칸.
- **warn-bg** (#FFF4DD) / **warn** (#7A4B00): 시안 안내 띠와 경고 태그의 바탕·글자.

### Named Rules
**The Meaning-Only Color Rule.** 색은 뜻이 있을 때만 쓴다: 오름 빨강·내림 파랑(한국식), 좋음 초록, 주의 호박색. 장식용 강조색은 없다. (근거: `app/globals.css` 1줄)

## Typography

**Body Font:** IBM Plex Sans KR (Apple SD Gothic Neo, Noto Sans KR, system-ui, sans-serif 순으로 대체)

**Character:** 한글 본문용 단일 글꼴 스택. 숫자는 `font-variant-numeric: tabular-nums`로 열을 맞춘다. 낱말 중간에서 끊지 않고(`word-break: keep-all`) 마지막 줄에 한두 글자만 남지 않게 한다(`text-wrap: pretty`, 제목은 `balance`).

### Hierarchy
- **Title** (600, 26px, 1.2, -0.02em): 화면 제목 `.head h1`.
- **Brief lead** (600, 19px, 1.42): 오늘의 브리핑 큰 한 문장.
- **Body** (400, 15px, 1.5): 기본 본문. 카드 제목 `.card h2`는 600·15px.
- **Value** (600, 16px): 지표 한 줄의 값 `.quote .v`.
- **Caption** (400, 12.5px): 보조 설명 `.sub`. 가장 작은 `.muted`는 11.5px.

### Named Rules
**The No-Justify Rule.** 양쪽 맞춤(justify)은 쓰지 않는다. 아이폰 Safari는 한글 글자 사이까지 벌려서 띄어쓰기가 틀린 것처럼 보인다. (근거: `app/globals.css` 주석)

## Layout

모바일 우선. `.page`는 가운데 정렬, 최대 폭 480px이고 아래에 탭 높이만큼 여백(`padding-bottom: calc(104px + env(safe-area-inset-bottom))`)을 둔다. 카드는 좌우 16px, 위 12px 간격(`margin: 12px 16px 0`), 안쪽 여백 14px 16px이다. 행(`.row`)은 위아래 11px에 구분선을 두고 마지막 줄은 선이 없다. 두 칸 배치는 `.grid2`(간격 8px), 이름표|내용은 `.kv`(간격 8px 12px). 터치 대상은 높이 34~44px(칩 34, 버튼 40, 뒤로가기 44, 탭 42, 내 정보 아이콘 38, 세그먼트 38).

## Elevation & Depth

거의 평평하다. 깊이는 카드 테두리(1px `line`)와 바탕·카드 색 차이로 낸다. 그림자는 화면 아래 알약 탭 하나에만 있다(`box-shadow: 0 8px 24px rgba(21,23,28,.14)`). 어두운 카드(`ink` 바탕)가 강조 역할을 한다.

### Named Rules
**The Flat-By-Default Rule.** 카드에는 그림자를 쓰지 않는다. 떠 있어야 하는 탭 막대만 그림자를 가진다.

## Shapes

모서리는 둥글지만 알약 일색은 아니다: 카드 14px, 세그먼트 11px(안쪽 9px), 버튼 10px, 입력 11px, 칩 17px(알약), 태그 10px, 아래 탭 20px(안쪽 16px), 막대 4px. 테두리는 1px 실선이고, 아직 만들지 않은 영역(`.planned`)만 점선 테두리에 투명 바탕이다.

## Components

### Buttons
- **Shape:** 모서리 10px, 높이 40px, 좌우 16px (`.btn`)
- **Primary:** 바탕 ink, 글자 흰색, 14px.
- **Ghost:** 바탕 흰색, 글자 ink, 1px edge 테두리 (`.btn.ghost`).

### Chips
- **Style:** 높이 34px, 흰 바탕, 1px edge 테두리, 13px, 알약(17px).
- **State:** 선택(`.on`)은 ink 바탕·흰 글자.

### Cards / Containers
- **Corner Style:** 14px
- **Background:** card(#fff), 1px line 테두리. 강조 카드 `.dark`는 ink 바탕·흰 글자, 안쪽 보조 글자는 dark-sub.
- **Shadow Strategy:** 없음 (Elevation & Depth 참고).
- **Internal Padding:** 14px 16px. 아직 없는 영역은 점선 카드 `Planned`("개발 예정" 태그), 데이터가 없으면 `Connecting`("데이터 연결 중").

### Inputs / Fields
- **Style:** 흰 바탕, 1px edge 테두리, 모서리 11px, 안쪽 11px 12px, 14px (`textarea`, `input[type=search]`).
- **Focus:** 2px down(파랑) 윤곽선, 간격 2px (`:focus-visible`).

### Navigation
- **로그인·가입 (`.auth`):** 카드 안에 이름표(13px sub) 아래 입력(테두리 edge, 모서리 11px, 글자 16px — 아이폰이 확대하지 않게). 오류는 up 색 13px, 아래 링크는 높이 36px. 복구 코드는 `.code`(바탕 bg, 20px 600, 글자 간격 넓게, 한 번에 선택).
- **아래 탭 (`TabBar`):** 화면 아래에서 `18px + safe-area` 띄운 알약, 최대 폭 280px, 시장·투자 2칸(`TABS`). 활성 칸은 ink 바탕·흰 글자·600. 글자 14.5px, 칸 높이 42px. 내 정보 화면에서는 켜진 칸이 없다.
- **내 정보 아이콘 (`AccountLink`, `.acct`):** 시장(오늘·트렌드)·투자 화면 제목 줄 오른쪽(`.headr` 안, 날짜 링크 옆) 38px 원, 1px edge 테두리, 흰 바탕, ink 사람 선 아이콘 20px. 로그인 여부와 관계없이 `/me`로 가고, 로그아웃이면 그 화면에 로그인·가입 버튼이 있다.
- **관리자 표시 (`components/AccountLink.tsx`, `.acct-admin`, `.tag.ok`):** 관리자 아이디(`ADMIN_LOGIN_IDS`)로 로그인했을 때만. 내 정보 아이콘 오른쪽 위에 10px ok(초록) 점, 카드색 2px 테두리(이름도 "내 정보 (관리자)"). 내 정보 화면 아이디 옆에 `.tag.ok` '관리자'와 아래 '관리자 화면' 버튼. 로그인·관리자 여부는 화면을 열 때 `/api/me/favorites`의 `admin` 값으로 안다.
- **세그먼트 (`MarketSeg`):** 오늘·트렌드 전환. 바탕 #E6E7E2, 높이 38px, 선택 칸은 흰 바탕·ink·600.

### 지표 한 줄·신호등 (Signature)
- 지표 한 줄 `.quote`: 왼쪽 이름·설명, 오른쪽 값(16px 600)과 그날 변화(13px). 변화 색은 `Signed`가 오름 up·내림 down·같음 flat으로 정한다. 값의 날짜가 요약 기준일과 다르면 설명 앞에 `M월 D일 값`을 적는다. '오늘'은 값의 날짜가 한국 시각으로 정말 오늘일 때만 쓰고, 아니면 `M월 D일`로 쓴다(`lib/briefAge.ts`).
- 신호등 `.lamp`: 세 등 가운데 켜진 하나만 밝게(빨강·노랑·초록).
- 기준일 점은 정상 ok(초록)·멈춤이나 기준일 모름 amber·DB 연결 전 edge이고, 멈춤(미국 시세 기준일이 멈춤)이면 `StaleNote`가 '새 값 대기' 태그(`.tag.warn`)와 안내 글을 색만이 아닌 글자로 보여 준다.

### 지표 주요 사건 (`EventFlow`)
- 1년 흐름 차트 위의 작은 점 `.sparkmark`: 빈 점 7px(1.5px ink 테두리), 고른 점은 9px ink 채움. 이유를 못 찾은 날은 같은 점을 흐리게(투명도 .45 — 새 색 없음).
- 점이나 아래 '1년 주요 사건' 목록 `.evlist`(줄 높이 52px 이상)를 누르면 차트 바로 아래에 `.evpanel`이 펼쳐진다: 날짜·종류 태그·움직임 → 제목 → 무슨 일이 있었나 / 왜 값이 움직였나 / 그 뒤 흐름 / 근거 기사. 닫기 버튼은 44px.
- 펼침 글씨는 잘 보이게(2026-12-13 사용자 요청 '너무 안 보여'): 소제목·본문·날짜 줄 15px(소제목은 굵게), 제목 18px, 모두 ink. 범례에는 점 설명 두 개만(안내 문구 없음).
- 근거 기사는 기사 제목만 밑줄 링크로(15px ink) — 매체·날짜 줄은 쓰지 않는다.
- 몇 주에 걸친 급락·급등(`slide`)은 날짜를 '26.10.28~11.25'처럼 시작~끝으로, 종류 태그는 '몇 주 급락'·'몇 주 급등', 움직임은 '4주 동안 −20.3%'. 점은 시작 주에 찍는다.
- 사건이 없는 지표는 예전 화면 그대로(점·범례·목록 없음). 승인 시안: 구리 사건 보기 목업(2026-12-13).

## Do's and Don'ts

### Do:
- **Do** 새 색을 만들기 전에 위 15개 변수를 쓴다. 토큰을 바꾸면 `app/globals.css`와 이 파일의 앞머리를 함께 고친다(`tests/design-doc.test.mjs`가 확인).
- **Do** 오름은 up, 내림은 down으로 칠한다(한국식).
- **Do** 숫자 열은 `tabular-nums`를 유지한다.
- **Do** 터치 대상은 높이 34px 이상으로 한다.
- **Do** 움직임에는 `prefers-reduced-motion` 대응을 둔다(펼침 화살표·뼈대에 이미 있음).

### Don't:
- **Don't** 양쪽 맞춤(justify)을 쓰지 않는다.
- **Don't** 의미 없는 장식 색을 더하지 않는다.
- **Don't** 카드에 그림자를 더하지 않는다.
- **Don't** 영역이 아직 없을 때 가짜 숫자를 채우지 않는다(`Planned`로 '개발 예정'을 보인다).
- **Don't** `NEXT_PUBLIC_`에 키를 넣지 않는다(CLAUDE.md).

<!-- 사람 확인 필요: Creative North Star, 색 이름, 전체 분위기 문장, 시안과 코드의 차이 -->
