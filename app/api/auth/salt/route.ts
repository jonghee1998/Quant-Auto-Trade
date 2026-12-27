// POST /api/auth/salt — 로그인 화면이 비밀번호를 열쇠로 늘릴 때 쓸 salt·횟수.
// 없는 아이디도 서버 비밀값으로 만든 늘 같은 가짜 salt를 돌려준다(아이디가 있는지 이 응답으로 알 수 없게).
import { KDF_ITER, fakeSalt, normalizeLoginId } from '../../../../lib/auth/core.ts';
import { guardMutation, handler, json } from '../../../../lib/auth/http.ts';
import { saltOf } from '../../../../lib/auth/store.ts';

export const dynamic = 'force-dynamic';

export const POST = handler('salt', async (req) => {
  const guard = await guardMutation(req);
  if ('response' in guard) return guard.response;
  const loginId = normalizeLoginId(guard.body.loginId);
  const s = await saltOf(loginId);
  if (s.salt && s.iter) return json(200, { salt: s.salt, iter: s.iter });
  return json(200, { salt: fakeSalt(s.pepper, loginId), iter: KDF_ITER });
});
