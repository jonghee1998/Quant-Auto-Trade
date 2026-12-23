// POST /api/auth/recover — 아이디 + 복구 코드 + 새 salt·횟수·열쇠로 비밀번호를 다시 정한다.
// 같은 복구 코드는 한 번만 쓴다(쓰면 새 코드로 바뀜). 그 사람의 다른 기기 로그인은 모두 풀린다.
import {
  LOGIN_ID_RE, MESSAGES as M, attemptKeys, clientAddress, generateRecoveryCode, isIter, isKey, isSalt, keyHash,
  newSessionToken, normalizeLoginId, normalizeRecoveryCode, recoveryHash, sameHash, sessionCookie, sessionTokenHash,
} from '../../../../lib/auth/core.ts';
import { errorResponse, guardMutation, handler, json, str, tooManyResponse } from '../../../../lib/auth/http.ts';
import { checkAndRecord, findUser, resetWithRecovery } from '../../../../lib/auth/store.ts';

export const dynamic = 'force-dynamic';

export const POST = handler('recover', async (req) => {
  const guard = await guardMutation(req);
  if ('response' in guard) return guard.response;
  const { body } = guard;
  const loginId = normalizeLoginId(body.loginId);
  const code = str(body.recoveryCode);
  if (!loginId || !code.trim()) return errorResponse(400, M.recoverEmpty);
  if (!isSalt(body.salt) || !isIter(body.iter) || !isKey(body.key)) return errorResponse(400, M.keyBad);

  const limit = await checkAndRecord(attemptKeys(loginId, clientAddress(req.headers)));
  if (!limit.allowed) return tooManyResponse(limit.retryAfterSec);

  const user = LOGIN_ID_RE.test(loginId) ? await findUser(loginId) : null;
  const normalized = normalizeRecoveryCode(code);
  if (!user || !normalized || !sameHash(recoveryHash(loginId, normalized), user.recoveryHash)) return errorResponse(401, M.recoverFailed);

  const newCode = generateRecoveryCode();
  const token = newSessionToken();
  const ok = await resetWithRecovery({
    userId: user.id, oldRecoveryHash: user.recoveryHash, salt: body.salt, iter: body.iter, keyHash: keyHash(body.key),
    recoveryHash: recoveryHash(loginId, normalizeRecoveryCode(newCode) as string), tokenHash: sessionTokenHash(token),
  });
  if (!ok) return errorResponse(401, M.recoverFailed); // 다른 요청이 이미 이 코드를 썼다
  return json(200, { user: { loginId }, recoveryCode: newCode }, { 'Set-Cookie': sessionCookie(token, req.url) });
});
