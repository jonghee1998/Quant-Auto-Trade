// 사람별 즐겨찾기(관심 종목 별). 바꾸기(POST)는 로그인해야 한다(아니면 401).
// GET → 로그인했으면 { signedIn: true, admin, items }(최근 순, 50개까지), 아니면 { signedIn: false, admin: false, items: null }.
//   admin: 서버 설정 ADMIN_LOGIN_IDS에 든 아이디인지(오른쪽 위 내 정보 아이콘의 관리자 점에 쓴다). 본인 것만 알려 준다.
//   모든 화면이 처음 열 때 부르므로 로그아웃 상태도 200 — 401이면 브라우저가 페이지 오류로 남긴다.
// POST { add?: string[], drop?: string } → 바꾼 뒤 { items }. 50개를 넘는 것은 더하지 않는다.
import { MESSAGES as M, isAdminLoginId, isItem } from '../../../../lib/auth/core.ts';
import { errorResponse, guardMutation, handler, json } from '../../../../lib/auth/http.ts';
import { addFavorites, dropFavorite, listFavorites, readSession } from '../../../../lib/auth/store.ts';
import { MAX_FAVORITES } from '../../../../lib/auth/sql.ts';

export const dynamic = 'force-dynamic';

export const GET = handler('favorites', async (req) => {
  const s = await readSession(req.headers.get('cookie'));
  if (!s) return json(200, { signedIn: false, admin: false, items: null });
  return json(200, { signedIn: true, admin: isAdminLoginId(s.loginId), items: await listFavorites(s.userId) });
});

export const POST = handler('favorites', async (req) => {
  const guard = await guardMutation(req);
  if ('response' in guard) return guard.response;
  const { add, drop } = guard.body;
  if (add !== undefined && (!Array.isArray(add) || add.length > MAX_FAVORITES || !add.every(isItem))) return errorResponse(400, M.itemBad);
  if (drop !== undefined && !isItem(drop)) return errorResponse(400, M.itemBad);
  const s = await readSession(req.headers.get('cookie'));
  if (!s) return errorResponse(401, M.loginRequired);
  if (typeof drop === 'string') await dropFavorite(s.userId, drop);
  if (Array.isArray(add)) await addFavorites(s.userId, [...new Set(add as string[])]);
  return json(200, { items: await listFavorites(s.userId) });
});
