// 로그인 화면(브라우저)과 서버가 같이 쓰는 값·순수 함수. node:crypto 등 서버 전용 모듈을 import하지 않는다.

/** 아이디: 영문 소문자·숫자 4~20자 */
export const LOGIN_ID_RE = /^[a-z0-9]{4,20}$/;
/** 비밀번호 길이(브라우저에서 검사 — 서버는 비밀번호 원문을 받지 않는다) */
export const PASSWORD_MIN = 8;
export const PASSWORD_MAX = 128;

/** 새 가입·복구에 쓰는 PBKDF2-SHA256 횟수(OWASP 2023 권장 60만 회). 사람마다 DB에 같이 저장해 나중에 올릴 수 있다. */
export const KDF_ITER = 600_000;
export const KDF_ITER_MIN = 100_000;
export const KDF_ITER_MAX = 10_000_000;

/** 즐겨찾기 항목 키: 'US:XLK', 'KR:TEST01', 'W:EWJ', 'Q:vix' */
export const ITEM_RE = /^(US|KR|W|Q):[A-Za-z0-9._^-]{1,24}$/;

const NEXT_BASE = 'https://safe-next.invalid';
const NEXT_FORBIDDEN = /[\u0000-\u001F\u007F\\]/;

/** 로그인 뒤 이동할 주소를 같은 사이트 안 경로로만 좁힌다(열린 리다이렉트 방지). */
export function safeNext(value: unknown): string {
  if (typeof value !== 'string' || !value || NEXT_FORBIDDEN.test(value)) return '/';
  if (!value.startsWith('/') || value.startsWith('//')) return '/';
  let url: URL;
  try {
    url = new URL(value, NEXT_BASE);
  } catch {
    return '/';
  }
  if (url.origin !== NEXT_BASE) return '/';
  const out = url.pathname + url.search + url.hash;
  return out.startsWith('//') ? '/' : out;
}
