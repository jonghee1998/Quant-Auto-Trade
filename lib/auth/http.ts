// 계정 API(app/api/auth/**, app/api/me/**) 공용 HTTP 도우미(서버 전용). 표준 Request/Response만 쓴다.
// 1) 상태를 바꾸는 요청은 같은 출처만(Origin, 없으면 Sec-Fetch-Site: same-origin). 아니면 403 — DB 전에 거부.
// 2) 본문은 application/json 객체만(415·400), 8 KiB까지(413).
// 3) 모든 응답에 Cache-Control: no-store. 오류 로그에는 오류 이름만.
import { MESSAGES } from './core.ts';

export const NO_STORE = 'no-store';
export const MAX_BODY_BYTES = 8 * 1024;
const MUTATING = new Set(['POST', 'PUT', 'PATCH', 'DELETE']);

type HeaderInit = Record<string, string> | [string, string][];

export function json(status: number, body: unknown, headers?: HeaderInit): Response {
  const h = new Headers(headers);
  h.set('Content-Type', 'application/json; charset=utf-8');
  h.set('Cache-Control', NO_STORE);
  return new Response(JSON.stringify(body), { status, headers: h });
}

export function errorResponse(status: number, error: string, headers?: HeaderInit): Response {
  return json(status, { error }, headers);
}

export function tooManyResponse(retryAfterSec: number): Response {
  return errorResponse(429, MESSAGES.tooMany, { 'Retry-After': String(Math.max(1, Math.ceil(retryAfterSec))) });
}

export function isSameOrigin(req: Request): boolean {
  if (!MUTATING.has(req.method.toUpperCase())) return true;
  let expected: string;
  try {
    expected = new URL(req.url).origin;
  } catch {
    return false;
  }
  const origin = req.headers.get('origin');
  if (origin !== null) return origin === expected;
  return req.headers.get('sec-fetch-site') === 'same-origin';
}

export function isJsonContentType(req: Request): boolean {
  const type = req.headers.get('content-type');
  return !!type && type.split(';')[0].trim().toLowerCase() === 'application/json';
}

export type JsonBody = Record<string, unknown>;

/** 본문을 상한까지만 읽는다(넘으면 'tooLarge', 읽기·글자 오류는 'error'). */
async function readBodyLimited(req: Request, maxBytes: number): Promise<string | 'tooLarge' | 'error'> {
  const declared = req.headers.get('content-length');
  if (declared !== null && /^\d+$/.test(declared.trim()) && Number(declared.trim()) > maxBytes) return 'tooLarge';
  const stream = req.body;
  if (!stream) return '';
  const reader = stream.getReader();
  const chunks: Uint8Array[] = [];
  let total = 0;
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      const chunk = value instanceof Uint8Array ? value : new TextEncoder().encode(String(value));
      total += chunk.byteLength;
      if (total > maxBytes) {
        try {
          await reader.cancel();
        } catch {
          /* 이미 413으로 끝냄 */
        }
        return 'tooLarge';
      }
      chunks.push(chunk);
    }
  } catch {
    return 'error';
  }
  const all = new Uint8Array(total);
  let at = 0;
  for (const c of chunks) {
    all.set(c, at);
    at += c.byteLength;
  }
  try {
    return new TextDecoder('utf-8', { fatal: true }).decode(all);
  } catch {
    return 'error';
  }
}

/** 상태를 바꾸는 요청의 공통 관문: 출처(403) → 형식(415) → 크기(413) → JSON 객체(400). */
export async function guardMutation(req: Request): Promise<{ body: JsonBody } | { response: Response }> {
  if (!isSameOrigin(req)) return { response: errorResponse(403, MESSAGES.forbidden) };
  if (!isJsonContentType(req)) return { response: errorResponse(415, MESSAGES.unsupportedType) };
  const text = await readBodyLimited(req, MAX_BODY_BYTES);
  if (text === 'tooLarge') return { response: errorResponse(413, MESSAGES.tooLarge) };
  if (text === 'error') return { response: errorResponse(400, MESSAGES.badJson) };
  let parsed: unknown;
  try {
    parsed = JSON.parse(text);
  } catch {
    return { response: errorResponse(400, MESSAGES.badJson) };
  }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return { response: errorResponse(400, MESSAGES.badJson) };
  return { body: parsed as JsonBody };
}

/** DB 설정이 없을 때 던진다(503으로 바뀜). */
export class NoDatabaseError extends Error {
  constructor() {
    super('DATABASE_URL is not set');
    this.name = 'NoDatabaseError';
  }
}

/** 예상 못 한 오류도 no-store 500(DB 설정 없음은 503)으로 바꾼다. 로그에는 오류 이름만. */
export function handler(name: string, fn: (req: Request) => Promise<Response>): (req: Request) => Promise<Response> {
  return async (req: Request) => {
    try {
      const res = await fn(req);
      if (res.headers.get('Cache-Control') !== NO_STORE) res.headers.set('Cache-Control', NO_STORE);
      return res;
    } catch (err) {
      if (err instanceof NoDatabaseError) return errorResponse(503, MESSAGES.noDb);
      console.error(`[auth] ${name} failed:`, err instanceof Error ? err.name : 'unknown');
      return errorResponse(500, MESSAGES.server);
    }
  };
}

export function str(v: unknown): string {
  return typeof v === 'string' ? v : '';
}
