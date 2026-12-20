// POST /api/auth/logout — 지금 세션을 지우고 쿠키를 없앤다. 쿠키가 없으면 DB에 닿지 않는다.
import { clearSessionCookie, readSessionToken, sessionTokenHash } from '../../../../lib/auth/core.ts';
import { guardMutation, handler, json } from '../../../../lib/auth/http.ts';
import { dropSession } from '../../../../lib/auth/store.ts';

export const dynamic = 'force-dynamic';

export const POST = handler('logout', async (req) => {
  const guard = await guardMutation(req);
  if ('response' in guard) return guard.response;
  const token = readSessionToken(req.headers.get('cookie'));
  if (token) await dropSession(sessionTokenHash(token));
  return json(200, { ok: true }, { 'Set-Cookie': clearSessionCookie(req.url) });
});
