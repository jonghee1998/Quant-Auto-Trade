// 수집 연속 일수·1단계 판정(lib/streak.ts). 가짜 소스 이름과 고정 날짜만 쓴다(인터넷·DB 없음).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import {
  STREAK_GOAL, STREAK_WINDOW, kstToday, statusCacheKey, STREAK_DAYS_SQL, REQUIRED_SOURCES_SQL, sqlWithDates,
  addDays, streakWindow, dayOk, collectStreak, streakLabel, buildSources, judgePhase1,
} from '../lib/streak.ts';
import { memo, memoClear } from '../lib/memo.ts';

const TODAY = '2030-01-20';
const SINCE = '2029-12-22';
const read = (p) => readFileSync(fileURLToPath(new URL(p, import.meta.url)), 'utf8');
const squash = (s) => s.replace(/\s+/g, ' ').trim();

/** from~to(포함) 날짜에 ok 값을 채운 Day 배열 */
function range(from, to, ok) {
  const out = [];
  for (let d = from; d <= to; d = addDays(d, 1)) out.push({ day: d, ok });
  return out;
}

test('상수: 목표 14일, 창 30일', () => {
  assert.equal(STREAK_GOAL, 14);
  assert.equal(STREAK_WINDOW, 30);
});

test('addDays·streakWindow', () => {
  assert.equal(addDays('2030-03-01', -1), '2030-02-28');
  assert.equal(addDays('2029-12-31', 1), '2030-01-01');
  assert.deepEqual(streakWindow(TODAY), { since: SINCE, today: TODAY });
});

test('kstToday·statusCacheKey', () => {
  assert.equal(kstToday(Date.UTC(2030, 0, 20, 14, 59, 30)), '2030-01-20');
  assert.equal(kstToday(Date.UTC(2030, 0, 20, 15, 0, 10)), '2030-01-21');
  assert.equal(statusCacheKey('2030-01-20'), 'status:2030-01-20');
});

test('캐시: TTL이 남아도 KST 자정을 넘기면 새 키로 다시 읽는다', async () => {
  memoClear();
  let t = Date.UTC(2030, 0, 20, 14, 59, 30);
  let calls = 0;
  const load = async () => `v${++calls}`;
  const now = () => t;
  const get = () => memo(statusCacheKey(kstToday(t)), 60_000, load, undefined, now);
  assert.equal(await get(), 'v1');
  t += 10_000; // 같은 KST 날
  assert.equal(await get(), 'v1');
  assert.equal(calls, 1);
  t += 30_000; // KST 2030-01-21 00:00:10, TTL은 남아 있음
  assert.equal(kstToday(t), '2030-01-21');
  assert.equal(await get(), 'v2');
  assert.equal(calls, 2);
  memoClear();
});

test('collectStreak ①~⑫', () => {
  // ① 30일 모두 true
  assert.deepEqual(collectStreak(range(SINCE, TODAY, true), TODAY, SINCE), { n: 30, capped: true });
  // ② 오늘 null, 어제부터 14일 true, 그 앞 false
  const two = [{ day: TODAY, ok: null }, ...range('2030-01-06', '2030-01-19', true), { day: '2030-01-05', ok: false }];
  assert.deepEqual(collectStreak(two, TODAY, SINCE), { n: 14, capped: false });
  // ③ 오늘 false
  assert.deepEqual(collectStreak([{ day: TODAY, ok: false }, ...range(SINCE, '2030-01-19', true)], TODAY, SINCE), { n: 0, capped: false });
  // ④ 2일 전 false
  const four = [...range(SINCE, '2030-01-17', true), { day: '2030-01-18', ok: false }, ...range('2030-01-19', TODAY, true)];
  assert.equal(collectStreak(four, TODAY, SINCE).n, 2);
  // ⑤ 2일 전 날짜 없음
  const five = [...range(SINCE, '2030-01-17', true), ...range('2030-01-19', TODAY, true)];
  assert.equal(collectStreak(five, TODAY, SINCE).n, 2);
  // ⑥ 빈 배열
  assert.deepEqual(collectStreak([], TODAY, SINCE), { n: 0, capped: false });
  // ⑦ 섞어도 같은 값
  const shuffled = [...two].reverse();
  [shuffled[0], shuffled[7]] = [shuffled[7], shuffled[0]];
  assert.deepEqual(collectStreak(shuffled, TODAY, SINCE), { n: 14, capped: false });
  // ⑧ 오늘보다 뒤 날짜는 무시
  assert.deepEqual(collectStreak([...two, { day: '2030-01-21', ok: false }, { day: '2030-01-22', ok: true }], TODAY, SINCE), { n: 14, capped: false });
  // ⑨ 전부 null
  assert.deepEqual(collectStreak(range(SINCE, TODAY, null), TODAY, SINCE), { n: 0, capped: false });
  // ⑩ 오늘 없음 = 오늘 null
  assert.deepEqual(collectStreak(two.slice(1), TODAY, SINCE), { n: 14, capped: false });
  // ⑪ 오늘 null, 어제부터 창 첫날까지 29일 true
  assert.deepEqual(collectStreak([{ day: TODAY, ok: null }, ...range(SINCE, '2030-01-19', true)], TODAY, SINCE), { n: 29, capped: true });
  // ⑫ 창 밖 true는 무시
  assert.deepEqual(collectStreak(range('2029-12-15', TODAY, true), TODAY, SINCE), { n: 30, capped: true });
});

test('dayOk', () => {
  assert.equal(dayOk(['success', 'partial']), true);
  assert.equal(dayOk(['success', 'failed']), false);
  assert.equal(dayOk(['running']), null);
  assert.equal(dayOk([]), null);
  assert.equal(dayOk(['partial', 'running']), true);
});

test('streakLabel', () => {
  assert.equal(streakLabel(13, false), '연속 13일');
  assert.equal(streakLabel(14, false), '연속 14일(2주 달성)');
  assert.equal(streakLabel(30, true), '연속 30일 이상(2주 달성)');
  assert.equal(streakLabel(null, false), '연속 확인 못 함');
});

const row = (source, day, ok, extra = {}) => ({ source, day, ok, jobs: 2, failed: ok ? 0 : 1, n: '10', at: '01/20 09:00', err: ok ? null : 'TEST01: 가짜 오류', warned: 0, warn: null, ...extra });

test('buildSources: 7일 날짜·목록·빈 상태·연속', () => {
  const runs = [
    row('FAKE_SRC_A', '2030-01-20', true), row('FAKE_SRC_A', '2030-01-18', false),
    row('FAKE_SRC_B', '2030-01-15', true),
  ];
  const streakDays = new Map([
    ['FAKE_SRC_A', range('2030-01-19', TODAY, true)],
    ['FAKE_SRC_OLD', range(SINCE, TODAY, true)],
  ]);
  const out = buildSources(runs, streakDays, TODAY);
  assert.deepEqual(out.map((s) => s.source), ['FAKE_SRC_A', 'FAKE_SRC_B']);
  const a = out[0];
  assert.equal(a.days.length, 7);
  assert.deepEqual(a.days.map((d) => d.day), ['2030-01-14', '2030-01-15', '2030-01-16', '2030-01-17', '2030-01-18', '2030-01-19', '2030-01-20']);
  assert.deepEqual(a.days.map((d) => d.ok), [null, null, null, null, false, null, true]);
  assert.equal(a.lastStatus, 'ok');
  assert.equal(a.lastRows, 10);
  assert.equal(a.streak, 2);
  assert.equal(a.streakCapped, false);
  assert.equal(out[1].streak, 0); // Map에 없는 소스
  assert.deepEqual(buildSources([], streakDays, TODAY), []);
  const nul = buildSources(runs, null, TODAY);
  assert.equal(nul[0].streak, null);
  assert.equal(nul[0].streakCapped, false);
});

test('buildSources: 점검(partial) 개수·마지막 점검 문구', () => {
  const msg = 'TEST01: 결측 TEST01 2일(첫 2030-01-15)';
  const runs = [
    row('FAKE_SRC_A', '2030-01-20', true, { warned: 2, warn: msg }),
    row('FAKE_SRC_A', '2030-01-19', true, { warned: 1, warn: 'TEST02: 이전 날' }),
    row('FAKE_SRC_B', '2030-01-20', true, { warned: 1, warn: 'X'.repeat(200) }),
  ];
  const [a, b] = buildSources(runs, null, TODAY);
  assert.equal(a.warnedLast, 2);
  assert.equal(a.lastWarning, msg);
  // partial만 있는 날도 성공으로 본다(실패 수 기준)
  assert.equal(a.lastStatus, 'ok');
  assert.equal(a.failedLast, 0);
  assert.equal(a.lastError, null);
  assert.deepEqual(a.days.slice(-2).map((d) => d.ok), [true, true]);
  assert.equal(b.lastWarning.length, 160);
  assert.equal(b.lastWarning, 'X'.repeat(160));
  // 필드가 없는 옛 행
  const { warned, warn, ...old } = row('FAKE_SRC_C', '2030-01-20', true);
  const [c] = buildSources([old], null, TODAY);
  assert.equal(c.warnedLast, 0);
  assert.equal(c.lastWarning, null);
  // 점검이 없는 날
  const [d] = buildSources([row('FAKE_SRC_D', '2030-01-20', true)], null, TODAY);
  assert.equal(d.warnedLast, 0);
  assert.equal(d.lastWarning, null);
});

test('judgePhase1', () => {
  const ok14 = range('2030-01-07', TODAY, true);
  const ok13 = range('2030-01-08', TODAY, true);
  assert.deepEqual(judgePhase1(['FAKE_SRC_A', 'FAKE_SRC_B'], new Map([['FAKE_SRC_A', ok14], ['FAKE_SRC_B', ok14]]), TODAY),
    { done: true, required: 2, behind: [] });
  assert.deepEqual(judgePhase1(['FAKE_SRC_A', 'FAKE_SRC_B'], new Map([['FAKE_SRC_A', ok14], ['FAKE_SRC_B', ok13]]), TODAY),
    { done: false, required: 2, behind: ['FAKE_SRC_B'] });
  // 멈춘 소스: 마지막 완료 기록이 창 첫날 / 하루 밖(조회에서 빠짐) — 둘 다 미달
  const req = ['FAKE_SRC_A', 'FAKE_SRC_OLD'];
  const inWin = judgePhase1(req, new Map([['FAKE_SRC_A', ok14], ['FAKE_SRC_OLD', [{ day: SINCE, ok: true }]]]), TODAY);
  const outWin = judgePhase1(req, new Map([['FAKE_SRC_A', ok14]]), TODAY);
  for (const p of [inWin, outWin]) assert.deepEqual(p, { done: false, required: 2, behind: ['FAKE_SRC_OLD'] });
  assert.deepEqual(judgePhase1([], new Map(), TODAY), { done: false, required: 0, behind: [] });
  assert.deepEqual(judgePhase1(['FAKE_SRC_A', 'FAKE_SRC_A'], new Map([['FAKE_SRC_A', ok14]]), TODAY), { done: true, required: 1, behind: [] });
});

test('SQL 한 벌: tests/db 복사본이 상수 문장 전체와 같다', () => {
  const db = squash(read('./db/50_streak_days.test.sql'));
  const days = sqlWithDates(STREAK_DAYS_SQL, SINCE, TODAY);
  assert.ok(days.length > 100 && db.includes(days), 'STREAK_DAYS_SQL 복사본이 다르다');
  assert.ok(db.includes(sqlWithDates(REQUIRED_SOURCES_SQL, '', '')), 'REQUIRED_SOURCES_SQL 복사본이 다르다');
  assert.ok(!/now\(\)/i.test(STREAK_DAYS_SQL));
  assert.ok(STREAK_DAYS_SQL.includes('$1') && STREAK_DAYS_SQL.includes('$2'));
});

/** status.ts의 7일 조회 문장(with r as ( ~ order by source, day desc)에서 '--' 주석 줄을 빼고 공백을 줄인다 */
function recentRunsSql(text) {
  const start = text.indexOf('with r as (');
  const endMark = 'order by source, day desc';
  const end = text.indexOf(endMark, start);
  assert.ok(start >= 0 && end > start, '7일 조회 문장을 찾지 못했다');
  const body = text.slice(start, end + endMark.length);
  return squash(body.split('\n').filter((l) => !l.trim().startsWith('--')).join('\n'));
}

test('SQL 한 벌: tests/db/60_recent_runs 복사본이 status.ts 7일 조회와 같다', () => {
  const q = recentRunsSql(read('../lib/status.ts'));
  const db = squash(read('./db/60_recent_runs.test.sql').split('\n').filter((l) => !l.trim().startsWith('--')).join('\n'));
  assert.ok(q.length > 300 && q.includes("filter (where status = 'partial')"));
  assert.ok(db.includes(q), '7일 조회 복사본이 다르다');
});

test('lib/status.ts: 상수를 그대로 실행하고 날짜별 캐시 키를 쓴다', () => {
  const src = read('../lib/status.ts');
  const flat = squash(src);
  assert.ok(src.includes('sql.query(STREAK_DAYS_SQL, [since, today])'));
  assert.ok(src.includes('sql.query(REQUIRED_SOURCES_SQL'));
  assert.ok(!flat.includes('distinct on (source, day, dataset) * from r order by source, day, dataset, started_at desc) select source, day::text as day, array_agg'));
  assert.ok(!flat.includes('array_agg(status)'));
  assert.ok(src.includes('statusCacheKey('));
  assert.ok(!src.includes("memo('status',"));
  assert.ok(src.includes("interval '7 days'") && src.includes("bool_and(status <> 'failed')"));
  assert.ok(src.includes("filter (where status = 'partial')"));
  const read7 = src.slice(src.indexOf('async function readStatus'));
  assert.ok(!read7.includes('Date.now'), 'readStatus 안에서 Date.now를 부르면 안 된다');
});

test('app/data/page.tsx: 점검 개수·문구', () => {
  const page = read('../app/data/page.tsx');
  for (const w of ['x.warnedLast > 0', '점검 ${x.warnedLast}개', 'x.lastWarning', '점검: {x.lastWarning}']) assert.ok(page.includes(w), w);
  const line = page.split('\n').find((l) => l.includes('점검: {x.lastWarning}'));
  assert.ok(!line.includes('var(--up)'), '점검 줄은 실패 색을 쓰지 않는다');
  assert.ok(page.includes('확인할 것: {x.lastError}'));
});

test('lib/streak.ts: 순수 모듈', () => {
  const src = read('../lib/streak.ts');
  for (const bad of ['server-only', 'process.env', 'Date.now']) assert.ok(!src.includes(bad), bad);
  assert.ok(!/^\s*import\s/m.test(src));
});
