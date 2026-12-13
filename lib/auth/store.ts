// 로그인·즐겨찾기 DB 접근(서버 전용). 문장은 lib/auth/sql.ts에만 있다.
// 운영은 Neon HTTP 드라이버(@neondatabase/serverless). 여러 문장을 한 트랜잭션으로 묶을 때는 sql.transaction(한 번 왕복).
// 테스트는 setDbForTest로 가짜 Db를 넣는다(tests/auth-routes.test.mjs).
import 'server-only';
import { NoDatabaseError } from './http.ts';
import { readSessionToken, sessionTokenHash } from './core.ts';
import { RATE, SQL } from './sql.ts';

type Row = Record<string, unknown>;
export type Db = {
  query(text: string, params: unknown[]): Promise<Row[]>;
  /** 문장들을 한 트랜잭션에서 차례로. 문장마다 결과 줄 목록 */
  tx(list: [string, unknown[]][]): Promise<Row[][]>;
};

let testDb: Db | null = null;
/** 테스트 전용: 가짜 Db를 넣는다(null이면 원래대로). */
export function setDbForTest(db: Db | null): void {
  testDb = db;
}

async function getDb(): Promise<Db> {
  if (testDb) return testDb;
  const url = process.env.DATABASE_URL;
  if (!url) throw new NoDatabaseError();
  const { neon } = await import('@neondatabase/serverless');
  const sql = neon(url);
  return {
    query: (text, params) => sql.query(text, params) as Promise<Row[]>,
    tx: (list) => sql.transaction(list.map(([t, p]) => sql.query(t, p))) as Promise<Row[][]>,
  };
}

/** 아이디의 salt·횟수. 없는 아이디면 서버 비밀값으로 만든 가짜 salt(늘 같은 값)를 쓰라고 known=false */
export async function saltOf(loginId: string): Promise<{ salt: string | null; iter: number | null; pepper: string }> {
  const [r] = await (await getDb()).query(SQL.salt, [loginId]);
  return { salt: (r?.salt as string) ?? null, iter: r?.iter == null ? null : Number(r.iter), pepper: String(r?.pepper ?? '') };
}

export type Limit = { allowed: true } | { allowed: false; retryAfterSec: number };

/** 시도 제한 판정·기록(잠금 → 오래된 기록 정리 → 판정·기록, 한 트랜잭션). */
export async function checkAndRecord(keys: string[]): Promise<Limit> {
  const sorted = [...new Set(keys.filter((k) => typeof k === 'string' && k))].sort();
  if (!sorted.length) throw new Error('checkAndRecord: 키가 하나 이상 필요해요.');
  const res = await (await getDb()).tx([
    [SQL.rateLock, [sorted]],
    [SQL.rateClean, [RATE.retentionHours]],
    [SQL.rateCheck, [sorted, RATE.windowMinutes, RATE.max]],
  ]);
  const r = res[2]?.[0];
  if (r?.blocked) return { allowed: false, retryAfterSec: Math.max(1, Number(r.retry) || 1) };
  return { allowed: true };
}

/** 가입 + 첫 세션. 아이디가 이미 있으면 false */
export async function createUser(a: { loginId: string; salt: string; iter: number; keyHash: string; recoveryHash: string; tokenHash: string }): Promise<boolean> {
  const rows = await (await getDb()).query(SQL.signup, [a.loginId, a.salt, a.iter, a.keyHash, a.recoveryHash, a.tokenHash]);
  return rows.length === 1;
}

export type UserRow = { id: string; keyHash: string; recoveryHash: string };
export async function findUser(loginId: string): Promise<UserRow | null> {
  const [r] = await (await getDb()).query(SQL.user, [loginId]);
  return r ? { id: String(r.id), keyHash: String(r.key_hash), recoveryHash: String(r.recovery_hash) } : null;
}

/** 확인한 열쇠 해시가 그대로일 때만 세션을 만든다(만료 세션 정리와 한 트랜잭션). */
export async function startSession(userId: string, checkedKeyHash: string, tokenHash: string): Promise<boolean> {
  const res = await (await getDb()).tx([
    [SQL.sessionClean, []],
    [SQL.login, [userId, checkedKeyHash, tokenHash]],
  ]);
  return (res[1] ?? []).length === 1;
}

/** 복구: 읽은 복구 해시가 그대로일 때만 비밀번호·복구 코드를 바꾸고 옛 세션을 모두 지운 뒤 새 세션 하나. */
export async function resetWithRecovery(a: {
  userId: string; oldRecoveryHash: string; salt: string; iter: number; keyHash: string; recoveryHash: string; tokenHash: string;
}): Promise<boolean> {
  const rows = await (await getDb()).query(SQL.recover, [a.userId, a.oldRecoveryHash, a.salt, a.iter, a.keyHash, a.recoveryHash, a.tokenHash]);
  return rows.length === 1;
}

export type Session = { userId: string; loginId: string; tokenHash: string };

/** cookie 헤더로 지금 로그인한 사람. 쿠키가 없거나 형식이 틀리면 DB에 닿지 않고 null. 만료면 그 줄을 지우고 null. */
export async function readSession(cookieHeader: string | null | undefined): Promise<Session | null> {
  const token = readSessionToken(cookieHeader);
  if (!token) return null;
  const tokenHash = sessionTokenHash(token);
  const db = await getDb();
  const [r] = await db.query(SQL.session, [tokenHash]);
  if (!r) return null;
  if (!r.live) {
    await db.query(SQL.sessionDrop, [tokenHash]);
    return null;
  }
  return { userId: String(r.user_id), loginId: String(r.login_id), tokenHash };
}

export async function dropSession(tokenHash: string): Promise<void> {
  await (await getDb()).query(SQL.sessionDrop, [tokenHash]);
}

export async function listFavorites(userId: string): Promise<string[]> {
  const rows = await (await getDb()).query(SQL.favList, [userId]);
  return rows.map((r) => String(r.item));
}

export async function addFavorites(userId: string, items: string[]): Promise<void> {
  if (items.length) await (await getDb()).query(SQL.favAdd, [userId, items]);
}

export async function dropFavorite(userId: string, item: string): Promise<void> {
  await (await getDb()).query(SQL.favDrop, [userId, item]);
}
