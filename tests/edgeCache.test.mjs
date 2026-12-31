// 화면 DB 읽기의 공유 캐시(lib/edgeCache.ts). 가짜 캐시·가짜 DB·합성 값만 쓰고 인터넷에 접속하지 않는다.
// 실제 getMarket·getDetail·getEvents·getFilings를 그대로 돌리고 DB 드라이버만 가짜로 바꾼다.
import { test, beforeEach, after } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { register } from 'node:module';

// 'server-only'는 빈 모듈로, DB 드라이버는 globalThis.__fakeSql로, 확장자 없는 상대 경로는 .ts로 바꾼다.
register('data:text/javascript,' + encodeURIComponent(`export async function resolve(s, c, n) {
  if (s === 'server-only') return { url: 'data:text/javascript,', shortCircuit: true };
  if (s === '@neondatabase/serverless') return { url: 'data:text/javascript,export const neon = () => globalThis.__fakeSql;', shortCircuit: true };
  return n(/^\\.\\.?\\/[\\w/]+$/.test(s) ? s + '.ts' : s, c);
}`));

const { memoClear } = await import('../lib/memo.ts');
const { shared, SHARED_TTL_MS } = await import('../lib/edgeCache.ts');
const { getMarket } = await import('../lib/source.ts');
const { getDetail } = await import('../lib/detail.ts');
const { getEvents } = await import('../lib/events.ts');
const { getFilings } = await import('../lib/filings.ts');

/** caches.default 흉내: 글자로만 담고 읽을 때마다 새 Response를 준다(작업자끼리 객체를 나누지 않음). 주소의 # 뒤는 버린다. */
const urlKey = (u) => { const x = new URL(u); x.hash = ''; return x.href; };
function fakeCache() {
  const store = new Map();
  return {
    store, puts: [],
    async match(url) { const s = store.get(urlKey(url)); return s === undefined ? undefined : new Response(s); },
    async put(url, res) { this.puts.push({ url, cc: res.headers.get('cache-control') }); store.set(urlKey(url), await res.text()); },
  };
}

const PAYLOAD = {
  asOf: '2026-01-05', summary: '가짜 요약', quotes: [{ id: 'spx', name: '가짜지수', value: 100.5 }], news: [], universe: [{ code: 'TEST01', name: '가짜종목A', market: 'US', kind: '주식', r: [1.5, null, -2] }],
  trendLight: { state: 'green', gapPct: 1.2 }, breadth: { above: 1, total: 2 }, bench: { US: [1, 2, 3] },
};
const DETAIL = { chart: [['2026-01-02', 10], ['2026-01-09', null]], stats: { days: 30, vol: null }, group: 'US:TEST01' };
const EVENT = { date: '2026-01-02', status: 'found', title: '가짜 사건', what: null, why: null, sources: null, winFrom: null, winTo: null, tries: 1 };
const FILING = { receipt_no: '00000000000001', market: 'KR', code: 'TEST01', kind: '', title: '가짜 공시', filed_at: '2026-01-05T14:59:59Z' };

let db;            // { calls, mode: 'ok' | 'empty' | 'fail', noFilings }
let cache;
function answer(text) {
  db.calls++;
  if (db.mode === 'fail') throw new Error('가짜 DB 실패');
  if (text.includes('as covered')) return [{ covered: db.mode === 'ok' }];
  if (db.mode === 'empty') return [];
  if (text.includes('daily_brief')) return [{ payload: PAYLOAD }];
  if (text.includes('item_detail')) return [{ date: '2026-01-05', data: DETAIL }];
  if (text.includes('from filings')) return db.noFilings ? [] : [FILING];
  if (text.includes('from market_events')) return text.includes('status') ? [EVENT] : [{ date: '2024-01-02' }];
  throw new Error('모르는 문장');
}

const READS = [
  ['getMarket', () => getMarket()],
  ['getDetail', () => getDetail('US:TEST01')],
  ['getEvents', () => getEvents('US:TEST01', '2025-01-05')],
  ['getFilings', () => getFilings('KR', 'TEST01')],
];

const realError = console.error;
beforeEach(() => {
  memoClear();
  console.error = () => {}; // 일부러 낸 실패 줄로 로그를 채우지 않는다
  db = { calls: 0, mode: 'ok', noFilings: false };
  globalThis.__fakeSql = Object.assign(async (s) => answer(s.join('?')), { query: async (s) => answer(s) });
  process.env.DATABASE_URL = 'TEST01';
  cache = fakeCache();
  globalThis.caches = { default: cache };
});
after(() => { console.error = realError; delete globalThis.caches; delete globalThis.__fakeSql; delete process.env.DATABASE_URL; });

const keepNonNull = (v) => v !== null;

test('화면 읽기 네 곳: 캐시 적중이면 새 작업자도 DB를 0회 읽고 값이 같다', async () => {
  for (const [name, read] of READS) {
    memoClear(); db.calls = 0;
    const first = await read();
    assert.ok(db.calls > 0, `${name}: 첫 읽기는 DB`);
    memoClear(); db.calls = 0; // 다른 작업자 = 메모리가 비어 있음
    assert.deepEqual(await read(), first, name);
    assert.equal(db.calls, 0, `${name}: 적중이면 DB 0회`);
  }
  assert.equal(cache.puts.length, READS.length);
  for (const p of cache.puts) assert.match(p.cc, /max-age=600\b/);
});

test('화면 읽기 네 곳: DB 실패는 공유 캐시에 넣지 않는다', async () => {
  for (const [name, read] of READS) {
    db.mode = 'fail';
    const bad = await read();
    assert.equal(cache.puts.length, 0, `${name}: 실패는 안 담음`);
    db.mode = 'ok'; db.calls = 0;
    assert.notDeepEqual(await read(), bad, `${name}: 다음 요청은 새 값`);
    assert.ok(db.calls > 0, name);
    cache.puts.length = 0;
  }
});

test('화면 읽기 네 곳: 빈 값은 공유 캐시에 넣지 않는다', async () => {
  db.mode = 'empty';
  for (const [name, read] of READS) {
    db.calls = 0;
    await read(); await read();
    assert.ok(db.calls >= 2, `${name}: 매번 다시 읽음`);
    assert.equal(cache.puts.length, 0, name);
  }
});

test('공시 0건(수집됨)은 정상 값이라 캐시한다', async () => {
  db.noFilings = true;
  assert.deepEqual(await getFilings('KR', 'TEST01'), []);
  memoClear(); db.calls = 0;
  assert.deepEqual(await getFilings('KR', 'TEST01'), []);
  assert.equal(db.calls, 0);
});

test('DATABASE_URL이 없으면 이유를 그대로 돌려주고 캐시하지 않는다', async () => {
  delete process.env.DATABASE_URL;
  const d = await getMarket();
  assert.equal(d.sample, true);
  assert.equal(d.sampleReason, 'DB 미설정');
  assert.equal(cache.puts.length, 0);
});

test('caches가 없거나 default가 없으면 지금처럼 DB에서 바로 읽는다', async () => {
  const errors = [];
  console.error = (m) => errors.push(m);
  const want = [];
  for (const [, read] of READS) want.push(await read());
  for (const c of [undefined, {}, { default: undefined }]) {
    if (c === undefined) delete globalThis.caches; else globalThis.caches = c;
    for (const [i, [name, read]] of READS.entries()) {
      memoClear(); db.calls = 0;
      assert.deepEqual(await read(), want[i], name);
      const n = db.calls;
      assert.ok(n > 0, name);
      await read();
      assert.equal(db.calls, n, `${name}: 메모리 캐시는 그대로`);
    }
  }
  assert.deepEqual(errors, [], '캐시가 없는 것은 오류가 아니라 로그도 없음');
});

test('캐시 읽기·쓰기가 실패해도 DB 값을 돌려준다', async () => {
  const boom = async () => { throw new Error('가짜 캐시 실패'); };
  for (const bad of [{ match: boom, put: boom }, { match: boom, put: async () => {} }, { match: async () => undefined, put: boom }]) {
    memoClear();
    globalThis.caches = { default: bad };
    assert.equal(await shared('k', 1000, async () => 'TEST01', keepNonNull), 'TEST01');
  }
});

test('load가 던지면 그대로 던지고 아무것도 캐시하지 않는다', async () => {
  await assert.rejects(shared('k', 1000, async () => { throw new Error('가짜 실패'); }, keepNonNull), /가짜 실패/);
  assert.equal(cache.puts.length, 0);
  assert.equal(await shared('k', 1000, async () => 'TEST01', keepNonNull), 'TEST01');
});

test('캐시 값이 깨졌거나 모양이 다르면 DB에서 다시 읽는다', async () => {
  const now = () => 5000;
  await shared('k', 1000, async () => 'old', keepNonNull, now);
  const url = [...cache.store.keys()][0];
  for (const body of ['{"at":5000,"val', '', 'null', '[]', '{"value":"old"}', '{"at":"5000","value":"old"}', '{"at":5000}', '{"at":5000,"value":null}']) {
    memoClear();
    cache.store.set(url, body);
    assert.equal(await shared('k', 1000, async () => 'new', keepNonNull, now), 'new', body);
  }
});

test('10분 직전까지 적중, 10분 정각·미래 시각이면 다시 읽는다', async () => {
  let t = 1_000_000, calls = 0;
  const read = () => { memoClear(); return shared('k', 1000, async () => ++calls, keepNonNull, () => t); };
  assert.equal(SHARED_TTL_MS, 600_000);
  assert.equal(await read(), 1);
  t += 599_999; assert.equal(await read(), 1);
  t += 1; assert.equal(await read(), 2);
  t -= 1; assert.equal(await read(), 3); // 담긴 시각이 지금보다 미래
});

test('메모리와 공유 캐시를 거쳐도 합쳐서 10분을 넘지 않는다', async () => {
  let t = 1_000_000, calls = 0;
  const read = () => shared('k', 300_000, async () => { const v = ++calls; if (v === 1) t += 5000; return v; }, keepNonNull, () => t);
  assert.equal(await read(), 1); // 읽기 시작 1_000_000, 끝 1_005_000 — 나이는 시작부터 센다
  memoClear();
  t = 1_590_000; assert.equal(await read(), 1); // 새 작업자가 9분 50초 된 값을 메모리에 담음
  t = 1_599_999; assert.equal(await read(), 1);
  t = 1_600_000; assert.equal(await read(), 2); // 메모리 기한(5분)은 남았지만 10분이 됨
});

test('기한이 지난 뒤 DB가 실패하면 옛 값으로 덮지 않는다', async () => {
  let t = 1_000_000;
  const seq = ['old', null, 'new'];
  let calls = 0;
  const read = () => shared('k', 1000, async () => seq[calls++], keepNonNull, () => t);
  assert.equal(await read(), 'old');
  t += 600_000;
  assert.equal(await read(), null);
  assert.equal(cache.puts.length, 1);
  assert.equal(await read(), 'new');
  memoClear();
  assert.equal(await read(), 'new');
  assert.equal(calls, 3);
});

test('동시에 두 번 읽으면 둘 다 값을 받고 그 뒤에는 캐시를 쓴다', async () => {
  let calls = 0;
  const load = async () => { calls++; await null; return 'TEST01'; };
  assert.deepEqual(await Promise.all([shared('k', 1000, load, keepNonNull), shared('k', 1000, load, keepNonNull)]), ['TEST01', 'TEST01']);
  const n = calls;
  memoClear();
  assert.equal(await shared('k', 1000, load, keepNonNull), 'TEST01');
  assert.equal(calls, n);
});

test('키(이름+인자)가 다르면 어떤 순서로 읽어도 섞이지 않는다', async () => {
  const keys = ['detail:US:A', 'detail:US:a', 'detail:US:A/../detail:US:B', 'detail:US:B', 'detail:US:A?x=1', 'detail:US:A#1', 'detail:US:A%2FB', 'detail:US:A/B', 'filings:US:A'];
  for (const k of keys) assert.equal(await shared(k, 1000, async () => k, keepNonNull), k);
  assert.equal(cache.store.size, keys.length);
  for (const k of [...keys].reverse()) {
    memoClear();
    assert.equal(await shared(k, 1000, async () => 'DB', keepNonNull), k);
  }
});

test('공유 캐시는 공용 데이터(시장 넷·종목 설명·실험 기록) 여섯 파일만 쓴다(상황판·사용자별 화면 제외)', () => {
  const ROOT = path.resolve(import.meta.dirname, '..');
  const users = [];
  for (const dir of ['app', 'lib', 'components']) {
    for (const f of fs.readdirSync(path.join(ROOT, dir), { recursive: true })) {
      if (!/\.(ts|tsx)$/.test(f)) continue;
      const rel = path.join(dir, f).split(path.sep).join('/');
      if (rel !== 'lib/edgeCache.ts' && /edgeCache|caches\s*\.\s*(default|open)/.test(fs.readFileSync(path.join(ROOT, rel), 'utf8'))) users.push(rel);
    }
  }
  assert.deepEqual(users.sort(), ['lib/detail.ts', 'lib/events.ts', 'lib/filings.ts', 'lib/labRecord.ts', 'lib/notes.ts', 'lib/source.ts']);
  for (const f of users) assert.doesNotMatch(fs.readFileSync(path.join(ROOT, f), 'utf8'), /cookies|headers\(|lib\/auth|\.\/auth|user_id|session/i, f);
});

test('캐시 주소는 v4이고 v1에 남은 옛 값은 읽지 않는다 · 상세 asOf가 그대로 나온다', async () => {
  const first = await getDetail('US:TEST01');
  assert.equal(first.asOf, undefined);
  const url = [...cache.store.keys()][0];
  assert.ok(url.includes('/v4/'));
  const old = url.replace('/v4/', '/v1/');
  cache.store.clear();
  cache.store.set(old, JSON.stringify({ at: Date.now(), value: { date: 'OLD', chart: [] } }));
  memoClear(); db.calls = 0;
  const again = await getDetail('US:TEST01');
  assert.ok(db.calls > 0);
  assert.notEqual(again.date, 'OLD');
  const saved = DETAIL.asOf;
  DETAIL.asOf = '2026-01-04';
  cache.store.clear(); memoClear();
  try { assert.equal((await getDetail('US:TEST01')).asOf, '2026-01-04'); } finally { if (saved === undefined) delete DETAIL.asOf; else DETAIL.asOf = saved; }
});
