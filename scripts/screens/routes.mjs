// 화면 테스트가 여는 화면 목록. app/ 아래 page 파일마다 한 줄(동적 칸은 아무 값으로 연다).
// 새 화면을 만들면 여기에 한 줄 더한다. tests/screens-routes.test.mjs와 허브 점검(U3·doc-sync)이 빠진 화면을 잡는다.
// 화면 테스트는 DB 없이 돈다: 모든 화면이 '데이터 연결 중'(가짜 값 없음) 상태로 떠야 한다.
// data: true 줄만 가짜 자료(fake-db.mjs)를 넣은 서버로 연다. 자료가 있어야 보이는 곳이 사진에 나오게. data: 'late'는 미국 시세가 하루 늦은 자료를 주는 세 번째 서버. click: 단추 이름을 차례로 누른 뒤 찍고 글자를 찾는다(눌러야 보이는 글).
export const ROUTES = [
  { path: '/', page: 'app/page.tsx', text: '시장' },
  { path: '/?data', page: 'app/page.tsx', text: '성탄절', data: true }, // 오늘 실제와 같은 때: 브리핑 카드에 값이 없는 날의 까닭이 나오게
  { path: '/?late', page: 'app/page.tsx', text: '미국 시세 늦음', data: 'late' }, // 기준일과 두 나라 시세가 12-23인 때: 24일 값이 25일에 들어올 날을 넘김
  { path: '/trend', page: 'app/trend/page.tsx', text: '시장' },
  { path: '/trend?data', page: 'app/trend/page.tsx', text: '업종 대표·반도체·금·장기 국채 ETF 14개', data: true }, // 미국 업종·ETF 목록의 기준 한 줄
  { path: '/trend?data&kr', page: 'app/trend/page.tsx', text: '전체 2,884개 중 거래대금(최근 20거래일 평균) 상위 300개', data: true, click: ['한국', '주식'], watch: ['KR:TEST90', 'KR:TEST91', 'Q:copper'] }, // 한국 → 주식을 누른 뒤
  { path: '/lab', page: 'app/lab/page.tsx', text: '트랙별 현황' },
  { path: '/lab/archive', page: 'app/lab/archive/page.tsx', text: '지난 실험 보관함' },
  { path: '/invest', page: 'app/invest/page.tsx', text: '투자' },
  { path: '/data', page: 'app/data/page.tsx', text: '데이터 상태' },
  { path: '/terms', page: 'app/terms/page.tsx', text: '용어 풀이' },
  { path: '/news/screens-sample', page: 'app/news/[id]/page.tsx', text: '데이터 연결 중' },
  { path: '/indicator/screens-sample', page: 'app/indicator/[id]/page.tsx', text: '데이터 연결 중' },
  { path: '/indicator/copper', page: 'app/indicator/[id]/page.tsx', text: '함께 보는 지표', data: true },
  { path: '/stock/TEST01?data', page: 'app/stock/[code]/page.tsx', text: '왜 움직였나', data: true }, // 글 있음(12-27 작성)
  { path: '/stock/TEST02?data', page: 'app/stock/[code]/page.tsx', text: '12월 26일 조사. 뚜렷한 이유 없음. 다음 작성 1월 2일', data: true }, // 글 없음: 조사했지만 이유 없음
  { path: '/stock/TEST04?data', page: 'app/stock/[code]/page.tsx', text: '1월 2일 작성 예정', data: true }, // 글 없음: 작성 전
  { path: '/stock/TEST05?data', page: 'app/stock/[code]/page.tsx', text: '12월 26일에 못 씀. 다음 수집 뒤 다시 작성', data: true }, // 글 없음: 밀림
  { path: '/indicator/spx?data', page: 'app/indicator/[id]/page.tsx', text: '작성 전', data: true }, // 값 날짜 12-24, AI가 묻은 날 12-23
  { path: '/stock/005930', page: 'app/stock/[code]/page.tsx', text: '005930' },
  { path: '/me', page: 'app/me/page.tsx', text: '내 정보' },
  { path: '/login', page: 'app/login/page.tsx', text: '로그인' },
  { path: '/signup', page: 'app/signup/page.tsx', text: '가입하기' },
  { path: '/recover', page: 'app/recover/page.tsx', text: '비밀번호 다시 정하기' },
  // 관리자 화면: 로그인 안 한 사람에겐 없는 페이지(404)와 같아야 한다
  // 로그아웃이면 없는 페이지 화면. 앱 전체 loading.tsx 때문에 응답이 먼저 나가서 상태 코드는 200이고, 본문이 'not found' 화면이다.
  { path: '/admin', page: 'app/admin/page.tsx', text: 'could not be found' },
];

/** 서버가 오류 화면을 냈는지(본문 글자로). Next 404 틀은 RSC 데이터에 늘 들어 있어 보지 않는다. */
export function serverErrorIn(html) {
  return /Application error: a (server|client)-side exception|Internal Server Error/.test(String(html ?? ''));
}

/** 수익률 칸(.ret) 하나가 깨졌나: 글이 두 줄 이상이거나 칸 밖으로 넘치면 문제. */
export function retBroken({ lines, scrollWidth, clientWidth }) {
  return lines > 1 || scrollWidth > clientWidth + 1;
}

/** 가로 넘침: 문서 폭이 화면 폭보다 1px 넘게 크면 문제. */
export function overflowed({ scrollWidth, clientWidth }) {
  return scrollWidth > clientWidth + 1;
}
