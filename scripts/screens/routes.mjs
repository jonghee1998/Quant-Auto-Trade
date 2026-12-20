// 화면 테스트가 여는 화면 목록. app/ 아래 page 파일마다 한 줄(동적 칸은 아무 값으로 연다).
// 새 화면을 만들면 여기에 한 줄 더한다. tests/screens-routes.test.mjs와 허브 점검(U3·doc-sync)이 빠진 화면을 잡는다.
// 화면 테스트는 DB 없이 돈다: 모든 화면이 '데이터 연결 중'(가짜 값 없음) 상태로 떠야 한다.
export const ROUTES = [
  { path: '/', page: 'app/page.tsx', text: '시장' },
  { path: '/trend', page: 'app/trend/page.tsx', text: '시장' },
  { path: '/lab', page: 'app/lab/page.tsx', text: '트랙별 현황' },
  { path: '/lab/archive', page: 'app/lab/archive/page.tsx', text: '지난 실험 보관함' },
  { path: '/invest', page: 'app/invest/page.tsx', text: '투자' },
  { path: '/invest/preview', page: 'app/invest/preview/page.tsx', text: '지금 기본 전략' },
  { path: '/data', page: 'app/data/page.tsx', text: '데이터 상태' },
  { path: '/terms', page: 'app/terms/page.tsx', text: '용어 풀이' },
  { path: '/news/screens-sample', page: 'app/news/[id]/page.tsx', text: '데이터 연결 중' },
  { path: '/indicator/screens-sample', page: 'app/indicator/[id]/page.tsx', text: '데이터 연결 중' },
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

/** 가로 넘침: 문서 폭이 화면 폭보다 1px 넘게 크면 문제. */
export function overflowed({ scrollWidth, clientWidth }) {
  return scrollWidth > clientWidth + 1;
}
