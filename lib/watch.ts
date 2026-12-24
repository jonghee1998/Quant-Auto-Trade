'use client';
/**
 * 관심 종목(☆): 이 기기 브라우저에 저장하고, 로그인했으면 계정에도 저장한다(다른 기기에서도 같게).
 * 키 'US:XLK' 형식. 저장이 막힌 브라우저면 빈 목록.
 * 로그인 상태는 syncWatch()가 화면을 처음 열 때 /api/me/favorites로 알아낸다(로그인 안 했으면 DB에 닿지 않음).
 *
 * 기준 목록(BASE_KEY)은 이 기기가 '마지막으로 맞춘 계정 목록'이다. 계정·이 기기·기준 세 목록을 비교해
 * 기준에 있는데 이 기기에 없으면 여기서 뺀 것, 기준에 있는데 계정에 없으면 다른 기기에서 뺀 것으로 본다(planSync).
 *
 * 알고 두는 것: 기기마다 첫 맞추기는 기준 목록이 없어 합집합이다. 세션이 끝나 signedIn:false를 받은 기기도
 * 기준 목록이 지워져 다시 로그인하면 합집합이다. 그 사이 다른 기기에서 뺀 항목이 한 번 더 돌아올 수 있고,
 * 다시 빼면 그 뒤로는 돌아오지 않는다(잘못 지우는 것보다 안전한 쪽).
 */
const KEY = 'quant.watch.v1';
const BASE_KEY = 'quant.watch.base.v1';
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

/** 이 기기 목록을 쓴다. 결과: 저장됐나. */
function writeWatch(next: string[]): boolean {
  try {
    localStorage.setItem(KEY, JSON.stringify(next.slice(0, MAX_WATCH)));
  } catch {
    return false; /* 저장 불가(사파리 개인 정보 보호 모드 등) — 화면만 바뀜 */
  }
  try {
    window.dispatchEvent(new Event(WATCH_EVENT));
  } catch {
    /* 서버에서 부를 일은 없지만 안전하게 */
  }
  return true;
}

function isTextList(v: unknown): v is string[] {
  return Array.isArray(v) && v.every((x) => typeof x === 'string');
}

/**
 * 기준 목록. 없거나 깨졌으면 null. 이 기기 목록이 없거나 깨졌을 때도 null로 본다
 * (그것을 '모두 뺐다'로 오해해 계정을 비우지 않게).
 */
function readBase(): string[] | null {
  try {
    const base: unknown = JSON.parse(localStorage.getItem(BASE_KEY) ?? 'null');
    const local: unknown = JSON.parse(localStorage.getItem(KEY) ?? 'null');
    return isTextList(base) && isTextList(local) ? base : null;
  } catch {
    return null;
  }
}

function removeBase(): void {
  try {
    localStorage.removeItem(BASE_KEY);
  } catch {
    /* 저장 불가 — 기준 목록도 없다 */
  }
}

/** 기준 목록을 쓴다. 못 쓰면 낡은 기준 목록이 남지 않게 지운다(다음 맞추기는 합집합). */
function writeBase(next: string[]): void {
  try {
    localStorage.setItem(BASE_KEY, JSON.stringify(next));
  } catch {
    removeBase();
  }
}

// ── 요청 줄 ──────────────────────────────────────────────
// 계정에 가는 요청은 모두 이 줄에 서고 일꾼(work) 하나가 앞에서부터 한 번에 하나씩 보낸다(앞이 실패해도 다음은 보낸다).
// 맞추기의 GET도 줄에 선다: 그래야 받은 계정 목록이 앞서 보낸 요청을 빠짐없이 담고 있다.
type Change = { add?: string[]; drop?: string };
type Job = {
  run: () => Promise<void>;
  done: () => void;
  /** 바꾸기 요청이면 그 내용(맞추기 GET이면 null) */
  change: Change | null;
};
const jobs: Job[] = [];
let working = false;
let era = 0; // 로그아웃·로그인 끝남마다 1 늘어난다. 그 전에 물어본 맞추기의 늦은 응답은 쓰지 않는다.

async function work(): Promise<void> {
  working = true;
  await null; // 부른 쪽(화면)이 먼저 끝난 뒤 시작한다
  for (let job = jobs.shift(); job; job = jobs.shift()) {
    try {
      await job.run();
    } catch {
      /* 요청 하나의 실패가 줄을 멈추지 않게 */
    }
    job.done();
  }
  working = false;
}

function enqueue(run: () => Promise<void>, change: Change | null = null): Promise<void> {
  return new Promise((done) => {
    jobs.push({ run, done, change });
    if (!working) void work();
  });
}

/** 이 로그인에서 맞춘 것을 잊는다: 기준 목록을 지우고 아직 안 보낸 요청을 버린다(다음에 로그인한 사람의 계정에 가지 않게). */
function forgetAccount(): void {
  era += 1;
  removeBase();
  for (const job of jobs.splice(0)) job.done();
}

/** 계정이 하는 대로 바꿈을 목록에 적용한다(빼기 먼저, 더하기는 앞에, 50개까지). 순수 함수. */
function applyChange(list: string[], { add = [], drop }: Change): string[] {
  const kept = list.filter((x) => x !== drop);
  const fresh = add.filter((x) => !kept.includes(x)).slice(0, Math.max(0, MAX_WATCH - kept.length));
  return [...fresh, ...kept];
}

/**
 * 바꿈의 항목만 기준 목록에 반영한다(더한 것은 계정 목록 items에 실제로 있을 때만). 순수 함수.
 * items 전체로 덮으면 다른 기기가 더한 것을 다음에 여기서 뺀 것으로 오해한다.
 */
function noteChange(base: string[], { add = [], drop }: Change, items: string[]): string[] {
  const kept = base.filter((x) => x !== drop);
  return [...kept, ...add.filter((x) => items.includes(x) && !kept.includes(x))];
}

/**
 * 계정 즐겨찾기 바꾸기를 줄에 세운다(실패해도 화면·기준 목록은 그대로 — 다음 맞추기가 다시 보낸다).
 * stored: 이 바꿈이 이 기기 목록에 저장됐나. 아니면 기준 목록에도 반영하지 않는다.
 */
function sendFavorites(change: Change, stored: boolean): Promise<void> {
  return enqueue(async () => {
    const r = await fetch('/api/me/favorites', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(change) });
    if (!r.ok) return;
    const items = ((await r.json()) as { items?: unknown } | null)?.items;
    if (!stored || !isTextList(items)) return;
    const base = readBase();
    if (base) writeBase(noteChange(base, change, items));
  }, change);
}

export function toggleWatch(id: string): string[] {
  const cur = readWatch();
  const on = !cur.includes(id);
  const next = on ? [id, ...cur].slice(0, MAX_WATCH) : cur.filter((x) => x !== id);
  // 이 기기 목록이 깨져 있었으면 지금 새로 쓰는 목록과 옛 기준 목록을 비교하면 안 된다(나머지를 모두 뺀 것으로 보인다).
  if (!readBase()) removeBase();
  const stored = writeWatch(next);
  if (account) {
    const pushedOut = cur.find((x) => x !== id && !next.includes(x)); // 50개가 꽉 차 밀려난 맨 뒤 하나
    void sendFavorites(on ? { add: [id], ...(pushedOut === undefined ? {} : { drop: pushedOut }) } : { drop: id }, stored);
  }
  return next;
}

/** 계정 목록과 이 기기 목록을 합친다(계정 순서 먼저, 이 기기에만 있던 것은 뒤에). 순수 함수. */
export function mergeWatch(server: string[], local: string[]): { merged: string[]; toAdd: string[] } {
  const toAdd = local.filter((x) => !server.includes(x)).slice(0, Math.max(0, MAX_WATCH - server.length));
  return { merged: [...server, ...toAdd].slice(0, MAX_WATCH), toAdd };
}

/**
 * 계정(server)·이 기기(local)·기준(base) 세 목록으로 맞춘 목록과 계정에 보낼 것을 정한다. 순수 함수.
 * base가 null이면 누가 뺐는지 알 수 없어 합집합이다(mergeWatch).
 */
export function planSync(server: string[], local: string[], base: string[] | null): { merged: string[]; toAdd: string[]; toDrop: string[] } {
  if (!base) return { ...mergeWatch(server, local), toDrop: [] };
  const toDrop = base.filter((x) => !local.includes(x) && server.includes(x));
  const kept = server.filter((x) => !toDrop.includes(x));
  const toAdd = local.filter((x) => !base.includes(x) && !server.includes(x)).slice(0, Math.max(0, MAX_WATCH - kept.length));
  return { merged: [...kept, ...toAdd], toAdd, toDrop };
}

/** GET 응답을 읽는다. 로그인 여부를 확실히 말하지 않거나 목록이 글자 배열이 아니면 '모름'. */
async function askAccount(): Promise<{ items: string[]; admin: boolean } | 'signedOut' | 'unknown'> {
  try {
    const r = await fetch('/api/me/favorites', { cache: 'no-store' });
    if (!r.ok) return 'unknown';
    const j = (await r.json()) as { signedIn?: boolean; admin?: boolean; items?: unknown } | null;
    if (j?.signedIn === false) return 'signedOut';
    if (j?.signedIn !== true || !isTextList(j.items)) return 'unknown';
    return { items: j.items, admin: accountState({ ...j, items: j.items }).admin };
  } catch {
    return 'unknown';
  }
}

/**
 * 화면을 처음 열 때 한 번: 로그인했으면 계정 목록을 받아 이 기기 목록과 맞춘다. 여기서 뺀 것은 계정에서도 빼고,
 * 다른 기기에서 뺀 것은 여기서도 빼고, 여기에만 있던 것은 계정에도 더한다(planSync).
 * 로그인 안 했거나 모르면 이 기기 목록은 바꾸지 않는다. 결과: 로그인했나.
 */
export async function syncWatch(): Promise<boolean> {
  let signedIn = false;
  const sent: Promise<void>[] = [];
  await enqueue(async () => {
    const askedIn = era;
    const answer = await askAccount();
    if (askedIn !== era) return; // 기다리는 사이 로그아웃했다
    if (typeof answer === 'string') {
      if (answer === 'signedOut') forgetAccount();
      setAccount(false, false);
      return;
    }
    signedIn = true;
    setAccount(true, answer.admin);
    // 받는 사이 누른 것은 이 기기 목록에는 있지만 계정에는 아직 안 갔다. 뒤에 서 있으니 이미 간 것으로 치고 비교한다.
    let server = answer.items;
    for (const { change } of jobs) if (change) server = applyChange(server, change);
    const { merged, toAdd, toDrop } = planSync(server, readWatch(), readBase());
    const stored = writeWatch(merged);
    if (stored) writeBase(answer.items);
    for (const drop of toDrop) sent.push(sendFavorites({ drop }, stored));
    if (toAdd.length) sent.push(sendFavorites({ add: toAdd }, stored));
  });
  await Promise.all(sent);
  return signedIn;
}

/**
 * 로그아웃할 때: 이 기기 목록을 비운다(같은 기기를 다른 사람이 써도 내 목록이 안 보이게).
 * 기준 목록도 지운다. 남기면 아직 로그인 상태일 때 다음 맞추기가 '모두 뺐다'로 보고 계정을 비운다.
 */
export function clearWatch(): void {
  account = false;
  forgetAccount();
  writeWatch([]);
}
