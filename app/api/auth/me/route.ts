// GET /api/auth/me — 지금 로그인한 사람({ user: { loginId, admin } }, 아니면 { user: null }).
import { isAdminLoginId } from '../../../../lib/auth/core.ts';
import { handler, json } from '../../../../lib/auth/http.ts';
import { readSession } from '../../../../lib/auth/store.ts';

export const dynamic = 'force-dynamic';

export const GET = handler('me', async (req) => {
  const s = await readSession(req.headers.get('cookie'));
  return json(200, { user: s ? { loginId: s.loginId, admin: isAdminLoginId(s.loginId) } : null });
});
