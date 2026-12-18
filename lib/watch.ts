'use client';
/**
 * 관심 종목(☆): 이 기기 브라우저에 저장하고, 로그인했으면 계정에도 저장한다(다른 기기에서도 같게).
 * 키 'US:XLK' 형식. 저장이 막힌 브라우저면 빈 목록.
 * 로그인 상태는 syncWatch()가 화면을 처음 열 때 /api/me/favorites로 알아낸다(로그인 안 했으면 DB에 닿지 않음).
 */
const KEY = 'quant.watch.v1';
export const WATCH_EVENT = 'quant-watch';
export const MAX_WATCH = 50;

let account = false; // 계정에도 저장하나(로그인 확인됨)
let admin = false; // 로그인한 아이디가 관리자인가(서버가 알려 준 값, 표시용)
/** 로그인·관리자 상태를 알아냈을 때 보내는 이벤트(오른쪽 위 내 정보 아이콘이 듣는다). */
export const ACCOUNT_EVENT = 'quant-account';

/** 로그인한 아이디가 관리자인가(표시용 — 관리자 화면 자체는 서버가 다시 확인한다). */
export function isAdmin(): boolean {
  return admin;
}

/** /api/me/favorites 응답에서 로그인·관리자 상태를 읽는다. 순수 함수. */
export function accountState(j: { signedIn?: boolean; admin?: boolean; items?: string[] | null } | null): { items: string[] | null; admin: boolean } {
  if (!j?.signedIn) return { items: null, admin: false };
  return { items: j.items ?? [], admin: j.admin === true };
}

function setAccount(signedIn: boolean, isAdminNow: boolean): void {
  account = signedIn;
  admin = signedIn && isAdminNow;
  try {
    window.dispatchEvent(new Event(ACCOUNT_EVENT));
  } catch {
    /* 서버에서 부를 일은 없지만 안전하게 */
  }
}

/** 로그인 확인됨(계정에도 저장 중)인가. 별 옆 안내 문구가 쓴다. */
export function isAccount(): boolean {
  return account;
}

export function readWatch(): string[] {
  try {
    const v = JSON.parse(localStorage.getItem(KEY) ?? '[]');
    return Array.isArray(v) ? v.filter((x): x is string => typeof x === 'string').slice(0, MAX_WATCH) : [];
  } catch {
    return [];
  }
}

function writeWatch(next: string[]): void {
  try {
    localStorage.setItem(KEY, JSON.stringify(next.slice(0, MAX_WATCH)));
    window.dispatchEvent(new Event(WATCH_EVENT));
  } catch {
    /* 저장 불가(사파리 개인 정보 보호 모드 등) — 화면만 바뀜 */
  }
}

/** 계정 즐겨찾기 바꾸기(실패해도 화면은 그대로 — 다음 동기화 때 다시 맞춘다). */
function sendFavorites(body: { add?: string[]; drop?: string }): Promise<unknown> {
  return fetch('/api/me/favorites', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }).catch(() => null);
}

export function toggleWatch(id: string): string[] {
  const cur = readWatch();
  const on = !cur.includes(id);
  const next = on ? [id, ...cur].slice(0, MAX_WATCH) : cur.filter((x) => x !== id);
  writeWatch(next);
  if (account) void sendFavorites(on ? { add: [id] } : { drop: id });
  return next;
}

/** 계정 목록과 이 기기 목록을 합친다(계정 순서 먼저, 이 기기에만 있던 것은 뒤에). 순수 함수. */
export function mergeWatch(server: string[], local: string[]): { merged: string[]; toAdd: string[] } {
  const toAdd = local.filter((x) => !server.includes(x)).slice(0, Math.max(0, MAX_WATCH - server.length));
  return { merged: [...server, ...toAdd].slice(0, MAX_WATCH), toAdd };
}

/**
 * 화면을 처음 열 때 한 번: 로그인했으면 계정 목록을 받아 이 기기 목록과 합치고, 이 기기에만 있던 것은 계정에도 더한다.
 * 로그인 안 했으면 아무것도 바꾸지 않는다. 결과: 로그인했나.
 */
export async function syncWatch(): Promise<boolean> {
  let st: { items: string[] | null; admin: boolean } = { items: null, admin: false };
  try {
    const r = await fetch('/api/me/favorites', { cache: 'no-store' });
    if (r.ok) st = accountState((await r.json()) as { signedIn?: boolean; admin?: boolean; items?: string[] | null });
  } catch {
    return false;
  }
  const items = st.items;
  if (!items) {
    setAccount(false, false);
    return false;
  }
  setAccount(true, st.admin);
  const { merged, toAdd } = mergeWatch(items, readWatch());
  writeWatch(merged);
  if (toAdd.length) await sendFavorites({ add: toAdd });
  return true;
}

/** 로그아웃할 때: 이 기기 목록을 비운다(같은 기기를 다른 사람이 써도 내 목록이 안 보이게). */
export function clearWatch(): void {
  account = false;
  writeWatch([]);
}
