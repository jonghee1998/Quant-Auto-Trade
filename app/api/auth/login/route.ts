// POST /api/auth/login — 아이디 + 브라우저가 만든 열쇠로 로그인한다.
// 아이디가 없거나 열쇠가 틀려도 같은 문구(아이디가 있는지 숨김). 비교는 SHA-256 하나라 없는 아이디와 시간 차이가 거의 없다.
import {
  LOGIN_ID_RE, MESSAGES as M, attemptKeys, clientAddress, isKey, keyHash, newSessionToken, normalizeLoginId,
  sameHash, sessionCookie, sessionTokenHash,
} from '../../../../lib/auth/core.ts';
import { errorResponse, guardMutation, handler, json, tooManyResponse } from '../../../../lib/auth/http.ts';
import { checkAndRecord, findUser, startSession } from '../../../../lib/auth/store.ts';

export const dynamic = 'force-dynamic';

export const POST = handler('login', async (req) => {
  const guard = await guardMutation(req);
  if ('response' in guard) return guard.response;
  const loginId = normalizeLoginId(guard.body.loginId);
  const key = guard.body.key;
  if (!loginId) return errorResponse(400, M.loginEmpty);
  if (!isKey(key)) return errorResponse(400, M.keyBad);

  const limit = await checkAndRecord(attemptKeys(loginId, clientAddress(req.headers)));
  if (!limit.allowed) return tooManyResponse(limit.retryAfterSec);

  const user = LOGIN_ID_RE.test(loginId) ? await findUser(loginId) : null;
  const given = keyHash(key);
  if (!user || !sameHash(given, user.keyHash)) return errorResponse(401, M.loginFailed);

  const token = newSessionToken();
  // 확인한 열쇠 해시가 그대로일 때만 세션을 만든다(동시에 진행된 복구가 세션 정리를 건너뛰지 못하게).
  if (!(await startSession(user.id, user.keyHash, sessionTokenHash(token)))) return errorResponse(401, M.loginFailed);
  return json(200, { user: { loginId } }, { 'Set-Cookie': sessionCookie(token, req.url) });
});
