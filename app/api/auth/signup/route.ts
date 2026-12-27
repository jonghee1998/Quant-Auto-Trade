// POST /api/auth/signup — 아이디 + 브라우저가 만든 salt·횟수·열쇠로 계정을 만든다.
// 응답: 201 { user: { loginId }, recoveryCode } + 세션 쿠키. 복구 코드 원문은 이 응답에 딱 한 번만 담는다.
import {
  MESSAGES as M, attemptKeys, clientAddress, generateRecoveryCode, isIter, isKey, isSalt, keyHash,
  newSessionToken, normalizeRecoveryCode, recoveryHash, sessionCookie, sessionTokenHash, validateLoginId,
} from '../../../../lib/auth/core.ts';
import { errorResponse, guardMutation, handler, json, tooManyResponse } from '../../../../lib/auth/http.ts';
import { checkAndRecord, createUser } from '../../../../lib/auth/store.ts';

export const dynamic = 'force-dynamic';

export const POST = handler('signup', async (req) => {
  const guard = await guardMutation(req);
  if ('response' in guard) return guard.response;
  const { body } = guard;
  const id = validateLoginId(body.loginId);
  if (!id.ok) return errorResponse(400, id.error);
  if (!isSalt(body.salt) || !isIter(body.iter) || !isKey(body.key)) return errorResponse(400, M.keyBad);

  const limit = await checkAndRecord(attemptKeys(id.value, clientAddress(req.headers)));
  if (!limit.allowed) return tooManyResponse(limit.retryAfterSec);

  const recoveryCode = generateRecoveryCode();
  const token = newSessionToken();
  const ok = await createUser({
    loginId: id.value, salt: body.salt, iter: body.iter, keyHash: keyHash(body.key),
    recoveryHash: recoveryHash(id.value, normalizeRecoveryCode(recoveryCode) as string), tokenHash: sessionTokenHash(token),
  });
  if (!ok) return errorResponse(409, M.idTaken);
  return json(201, { user: { loginId: id.value }, recoveryCode }, { 'Set-Cookie': sessionCookie(token, req.url) });
});
