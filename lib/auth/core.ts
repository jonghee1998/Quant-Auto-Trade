// 로그인 공용 순수 함수(서버 전용, DB 안 씀). ai-teaching 로그인(lib/auth/*)을 이 앱(Cloudflare Workers 무료)에 맞게 옮김.
// 다른 점: 느린 비밀번호 해시는 브라우저가 한다(lib/auth/kdf.ts). 서버는 받은 열쇠의 SHA-256만 비교한다.
// 응답·로그에 비밀번호·열쇠·복구 코드·토큰 원문을 넣지 않는다(가입·복구 응답의 새 복구 코드 한 번만 예외).
import 'server-only';
import { createHash, createHmac, randomBytes, timingSafeEqual } from 'node:crypto';
import { SESSION_DAYS } from './sql.ts';
import { ITEM_RE, KDF_ITER_MAX, KDF_ITER_MIN, LOGIN_ID_RE } from './shared.ts';

export { ITEM_RE, KDF_ITER, LOGIN_ID_RE, safeNext } from './shared.ts';

// ── 아이디 ───────────────────────────────────────────────
/** 아이디로 쓸 수 없는 말. admin·root·system으로 시작하는 것도 막는다. */
export const RESERVED_LOGIN_IDS: ReadonlySet<string> = new Set([
  'admin', 'administrator', 'root', 'system', 'sysadmin', 'superuser', 'operator', 'manager',
  'moderator', 'staff', 'support', 'help', 'official', 'owner', 'master', 'webmaster',
  'api', 'auth', 'login', 'logout', 'signup', 'register', 'account', 'accounts', 'settings',
  'user', 'users', 'guest', 'anonymous', 'null', 'undefined', 'none', 'test', 'claude',
]);
const RESERVED_PREFIXES = ['admin', 'root', 'system'];

export const MESSAGES = Object.freeze({
  idEmpty: '아이디를 입력해 주세요.',
  idShape: '아이디는 영문 소문자와 숫자로 4~20자예요.',
  idReserved: '이 아이디는 쓸 수 없어요. 다른 아이디를 골라 주세요.',
  idTaken: '이미 쓰고 있는 아이디예요. 다른 아이디를 골라 주세요.',
  loginEmpty: '아이디와 비밀번호를 입력해 주세요.',
  loginFailed: '아이디 또는 비밀번호가 맞지 않아요.',
  recoverEmpty: '아이디와 복구 코드를 입력해 주세요.',
  recoverFailed: '아이디 또는 복구 코드가 맞지 않아요.',
  keyBad: '비밀번호를 처리하지 못했어요. 화면을 새로 고친 뒤 다시 해 주세요.',
  forbidden: '이 요청은 받을 수 없어요. 사이트 화면에서 다시 해 주세요.',
  unsupportedType: '요청 형식이 맞지 않아요.',
  badJson: '요청 내용을 읽을 수 없어요.',
  tooLarge: '요청 내용이 너무 길어요.',
  tooMany: '시도가 너무 많아요. 10분쯤 뒤에 다시 해 주세요.',
  loginRequired: '로그인이 필요해요.',
  notFound: '찾을 수 없어요.',
  userMissing: '그 아이디의 회원이 없어요.',
  itemBad: '담을 수 없는 항목이에요.',
  noDb: '지금은 로그인을 쓸 수 없어요. 조금 뒤에 다시 해 주세요.',
  server: '잠시 문제가 생겼어요. 조금 뒤에 다시 해 주세요.',
});

/** 앞뒤 공백을 지우고 소문자로(로그인·가입 같은 규칙). 64자에서 자른다(시도 제한 키가 커지지 않게). */
export function normalizeLoginId(input: unknown): string {
  return typeof input === 'string' ? input.trim().toLowerCase().slice(0, 64) : '';
}

export function isReservedLoginId(id: string): boolean {
  return RESERVED_LOGIN_IDS.has(id) || RESERVED_PREFIXES.some((p) => id.startsWith(p));
}

export type Check = { ok: true; value: string } | { ok: false; error: string };

/** 가입용 아이디 검사(관리자 아이디는 공개 가입 그대로 만든다 — 관리자 여부는 서버 설정 ADMIN_LOGIN_IDS로만 정한다). */
export function validateLoginId(input: unknown): Check {
  const id = normalizeLoginId(input);
  if (!id) return { ok: false, error: MESSAGES.idEmpty };
  if (!LOGIN_ID_RE.test(id)) return { ok: false, error: MESSAGES.idShape };
  if (isReservedLoginId(id)) return { ok: false, error: MESSAGES.idReserved };
  return { ok: true, value: id };
}

// ── 브라우저가 만든 열쇠 ────────────────────────────────────
/** 열쇠: 32바이트 base64url(43자). salt: 16바이트 base64url(22자). */
export const KEY_RE = /^[A-Za-z0-9_-]{43}$/;
export const SALT_RE = /^[A-Za-z0-9_-]{22}$/;

export function isKey(v: unknown): v is string {
  return typeof v === 'string' && KEY_RE.test(v);
}
export function isSalt(v: unknown): v is string {
  return typeof v === 'string' && SALT_RE.test(v);
}
export function isIter(v: unknown): v is number {
  return typeof v === 'number' && Number.isInteger(v) && v >= KDF_ITER_MIN && v <= KDF_ITER_MAX;
}

export function sha256hex(s: string): string {
  return createHash('sha256').update(s).digest('hex');
}

/** DB에 두는 열쇠 해시 */
export function keyHash(key: string): string {
  return sha256hex(`key:${key}`);
}

/** 두 hex 해시가 같은지(시간 차이로 알아내지 못하게) */
export function sameHash(a: unknown, b: unknown): boolean {
  if (typeof a !== 'string' || typeof b !== 'string' || a.length !== b.length || !a.length) return false;
  return timingSafeEqual(Buffer.from(a), Buffer.from(b));
}

/** 없는 아이디에 돌려줄 salt: 서버 비밀값으로 아이디마다 늘 같은 값(있는 아이디와 구별되지 않게). */
export function fakeSalt(pepper: string, loginId: string): string {
  return createHmac('sha256', pepper).update(`salt:${loginId}`).digest().subarray(0, 16).toString('base64url');
}

// ── 복구 코드 ─────────────────────────────────────────────
// 'ABCD-EFGH-JKLM-NPQR'(헷갈리는 0·O·1·I 없음, 32글자에서 16자 = 80비트). 저장은 SHA-256만.
export const RECOVERY_ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789';
export const RECOVERY_LENGTH = 16;
const RECOVERY_VALID = new RegExp(`^[${RECOVERY_ALPHABET}]{${RECOVERY_LENGTH}}$`);

export function generateRecoveryCode(): string {
  const bytes = randomBytes(RECOVERY_LENGTH);
  let out = '';
  for (let i = 0; i < RECOVERY_LENGTH; i++) {
    if (i && i % 4 === 0) out += '-';
    out += RECOVERY_ALPHABET[bytes[i] & 31];
  }
  return out;
}

/** 대소문자·하이픈·공백을 정리해 16자로. 쓸 수 없는 글자가 있거나 길이가 다르면 null. */
export function normalizeRecoveryCode(input: unknown): string | null {
  if (typeof input !== 'string' || input.length > 64) return null;
  const s = input.replace(/[\s\-‐-―]/g, '').toUpperCase();
  return RECOVERY_VALID.test(s) ? s : null;
}

/** 아이디와 묶은 복구 코드 해시(같은 코드라도 사람마다 다른 값). */
export function recoveryHash(loginId: string, normalizedCode: string): string {
  return sha256hex(`recovery:${loginId}:${normalizedCode}`);
}

// ── 세션 ─────────────────────────────────────────────────
export const SESSION_COOKIE = 'qsid';
export const SESSION_MAX_AGE_SEC = SESSION_DAYS * 24 * 60 * 60;
const TOKEN_RE = /^[A-Za-z0-9_-]{43}$/;

export function newSessionToken(): string {
  return randomBytes(32).toString('base64url');
}
export function sessionTokenHash(token: string): string {
  return sha256hex(`sid:${token}`);
}
export function isSessionToken(v: unknown): v is string {
  return typeof v === 'string' && TOKEN_RE.test(v);
}

/** cookie 헤더에서 세션 토큰(형식이 틀리면 null) */
export function readSessionToken(cookieHeader: string | null | undefined): string | null {
  if (typeof cookieHeader !== 'string' || !cookieHeader) return null;
  for (const part of cookieHeader.split(';')) {
    const eq = part.indexOf('=');
    if (eq < 0 || part.slice(0, eq).trim() !== SESSION_COOKIE) continue;
    const v = part.slice(eq + 1).trim();
    return isSessionToken(v) ? v : null;
  }
  return null;
}

/** https면 Secure를 붙인다(로컬 http 개발 화면에서도 로그인이 되게). */
function secureFlag(url: string): string {
  return url.startsWith('https:') ? '; Secure' : '';
}

export function sessionCookie(token: string, url: string): string {
  if (!isSessionToken(token)) throw new Error('invalid session token shape');
  return `${SESSION_COOKIE}=${token}; Path=/; HttpOnly; SameSite=Lax; Max-Age=${SESSION_MAX_AGE_SEC}${secureFlag(url)}`;
}

export function clearSessionCookie(url: string): string {
  return `${SESSION_COOKIE}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0; Expires=Thu, 01 Jan 1970 00:00:00 GMT${secureFlag(url)}`;
}

// ── 시도 제한 키 ───────────────────────────────────────────
type HeaderSource = { get(name: string): string | null | undefined };

/** 접속 주소: Cloudflare가 채우는 cf-connecting-ip(없으면 x-forwarded-for 첫 값). 없으면 null(주소 키 생략). */
export function clientAddress(headers: HeaderSource | null | undefined): string | null {
  const cf = headers?.get('cf-connecting-ip');
  const raw = typeof cf === 'string' && cf.trim() ? cf : headers?.get('x-forwarded-for');
  if (typeof raw !== 'string') return null;
  const first = raw.split(',')[0].trim();
  return first ? first.slice(0, 64) : null;
}

export function attemptKeys(loginId: string, address: string | null): string[] {
  const keys = [`id:${loginId}`];
  if (address) keys.push(`ip:${address}`);
  return keys;
}

// ── 즐겨찾기 항목 ──────────────────────────────────────────
export function isItem(v: unknown): v is string {
  return typeof v === 'string' && ITEM_RE.test(v);
}

// ── 관리자 ────────────────────────────────────────────────
/** 서버 설정 ADMIN_LOGIN_IDS(쉼표로 여러 개)에 든 아이디인지. 설정이 없으면 아무도 관리자가 아니다. */
export function isAdminLoginId(loginId: string, setting: string | undefined = process.env.ADMIN_LOGIN_IDS): boolean {
  if (!setting || !loginId) return false;
  return setting.split(',').map((s) => s.trim().toLowerCase()).filter(Boolean).includes(loginId);
}
