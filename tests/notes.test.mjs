// 종목 설명 읽기(lib/notes.ts): 가짜 DB·가짜 글·고정 날짜만 쓰고 인터넷에 접속하지 않는다.
import { test, beforeEach, after } from 'node:test';
import assert from 'node:assert/strict';
import { register } from 'node:module';

// 'server-only'는 빈 모듈로, DB 드라이버는 globalThis.__fakeSql로, 확장자 없는 상대 경로는 .ts로 바꾼다.
register('data:text/javascript,' + encodeURIComponent(`export async function resolve(s, c, n) {
  if (s === 'server-only') return { url: 'data:text/javascript,', shortCircuit: true };
  if (s === '@neondatabase/serverless') return { url: 'data:text/javascript,export const neon = () => globalThis.__fakeSql;', shortCircuit: true };
  return n(/^\\.\\.?\\/[\\w/]+$/.test(s) ? s + '.ts' : s, c);
}`));

const { memoClear } = await import('../lib/memo.ts');
const { getNote, getNoteLines, getNoteRows, writtenLabel, NOTE_LINES_SQL, NOTE_ONE_SQL } = await import('../lib/notes.ts');
const { fromPayload } = await import('../lib/payload.ts');

const NOTE = {
  line: '가짜 수주 소식', text: '가짜 수주 소식이 알려져 올랐어요. 합성 둘째 문장이에요.', tags: ['수주'], confidence: '보통',
  evidence: [{ type: '뉴스', label: '합성 기사', url: null }], priceDay: '2026-12-23',
};
let db;
const realError = console.error;
beforeEach(() => {
  memoClear();
  console.error = () => {};
  db = { calls: [], fail: false };
  globalThis.__fakeSql = {
    query: async (text, params) => {
      db.calls.push({ text, params });
      if (db.fail) throw new Error('가짜 DB 실패(표 없음)');
      if (text === NOTE_LINES_SQL) return [{ key: 'KR:TEST01', line: NOTE.line, askedAt: '2026-12-27T03:00:00Z', since: null }, { key: 'US:FAKEA', line: '가짜 둘째 글', askedAt: '2026-12-27T03:00:00Z', since: null }, { key: 'KR:TEST04', line: null, askedAt: null, since: '2026-12-27T01:00:00Z' }];
      if (text === NOTE_ONE_SQL) return params[0] === 'KR:TEST01' ? [{ askedAt: '2026-12-27T03:00:00Z', since: null, note: NOTE }] : params[0] === 'KR:TEST05' ? [{ askedAt: null, since: '2026-12-20T03:00:00Z', note: null }] : [];
      throw new Error('모르는 문장');
    },
  };
  process.env.DATABASE_URL = 'TEST01';
});
after(() => { console.error = realError; delete globalThis.__fakeSql; delete process.env.DATABASE_URL; });

test('12-27에 쓴 글이 12-31에도 "12월 27일 작성"과 함께 읽히고, 목록은 한 줄 글만 읽는다(옛 ai.why는 쓰지 않는다)', async () => {
  const one = await getNote('KR:TEST01');
  assert.equal(one.note.text, NOTE.text);
  assert.equal(writtenLabel(one.note.askedAt), '12월 27일 작성');
  assert.equal(writtenLabel('2026-12-27T15:30:00Z'), '12월 28일 작성');      // 한국 날짜: UTC 15:00부터 다음 날
  assert.equal(writtenLabel(''), '');                                         // 날짜를 모르면 제목에 아무것도 붙이지 않는다
  assert.deepEqual(await getNote('KR:TEST02'), { note: null, askedAt: null, since: null, row: false });   // 줄이 없는 종목은 '읽었는데 없음'
  assert.deepEqual(await getNote('KR:TEST05'), { note: null, askedAt: null, since: '2026-12-20T03:00:00Z', row: true });   // 글 없는 줄은 목록에 든 때를 돌려준다
  assert.deepEqual(await getNoteLines(), { 'KR:TEST01': NOTE.line, 'US:FAKEA': '가짜 둘째 글' });   // 글 없는 줄은 한 줄 글 목록에 안 든다
  assert.deepEqual((await getNoteRows())['KR:TEST04'], { line: null, askedAt: null, since: '2026-12-27T01:00:00Z' });
  assert.equal((await getNoteRows())['KR:TEST01'].since, null);              // 글 있는 줄은 since를 싣지 않는다
  assert.match(NOTE_LINES_SQL, /case when coalesce\(note ->> 'line', ''\) = '' then to_char\(since/);
  assert.ok(!/text|evidence/.test(NOTE_LINES_SQL) && /where key = \$1/.test(NOTE_ONE_SQL));
  const d = fromPayload({ summary: '합성 요약', quotes: [], ai: { today: { what: '합성' }, why: { 'KR:TEST01': { line: '옛 자리 글' } } } });
  assert.equal(d.ai.why, undefined);
  assert.equal(d.ai.today.what, '합성');
});

test('표를 만들지 못했거나 DB를 못 읽으면 null(글 없음)이고 다음 요청이 다시 읽는다', async () => {
  db.fail = true;
  assert.equal(await getNote('KR:TEST01'), null);
  assert.equal(await getNoteLines(), null);
  db.fail = false; db.calls.length = 0;
  assert.equal((await getNote('KR:TEST01')).note.line, NOTE.line);
  assert.ok(db.calls.length > 0);
  delete process.env.DATABASE_URL; memoClear();
  assert.equal(await getNoteLines(), null);
});
