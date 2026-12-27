// POST /api/admin/reset { loginId } — 관리자만. 그 회원의 복구 코드를 새로 만들어 돌려준다(한 번만 보여 줌).
// 회원은 그 코드로 /recover에서 비밀번호를 다시 정한다. 그 회원의 다른 기기 로그인은 모두 풀린다.
// 관리자가 아니면 화면과 같게 404(관리자 기능이 있는지도 드러내지 않는다).
import {
  LOGIN_ID_RE, MESSAGES as M, generateRecoveryCode, isAdminLoginId, normalizeLoginId, normalizeRecoveryCode, recoveryHash,
} from '../../../../lib/auth/core.ts';
import { errorResponse, guardMutation, handler, json } from '../../../../lib/auth/http.ts';
import { adminResetRecovery, readSession } from '../../../../lib/auth/store.ts';

export const dynamic = 'force-dynamic';

export const POST = handler('admin-reset', async (req) => {
  const guard = await guardMutation(req);
  if ('response' in guard) return guard.response;
  const s = await readSession(req.headers.get('cookie'));
  if (!s || !isAdminLoginId(s.loginId)) return errorResponse(404, M.notFound);
  const loginId = normalizeLoginId(guard.body.loginId);
  if (!LOGIN_ID_RE.test(loginId)) return errorResponse(400, M.idShape);
  const code = generateRecoveryCode();
  const ok = await adminResetRecovery(loginId, recoveryHash(loginId, normalizeRecoveryCode(code) as string));
  if (!ok) return errorResponse(404, M.userMissing);
  return json(200, { loginId, recoveryCode: code });
});
