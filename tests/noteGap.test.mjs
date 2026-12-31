// 글이 없는 종목의 사정(lib/noteGap.ts): 가짜 종목·고정 시각만 쓴다. 가짜 시계 = 2026-12-27 13시(한국).
import test from 'node:test';
import assert from 'node:assert/strict';
import { gapCard, gapListLine, noteGap, weeklyLine } from '../lib/noteGap.ts';

const NOTES = { round: '2026-12-26T12:00+09:00', next: '2027-01-02T12:00+09:00' };
const NOW = Date.parse('2026-12-27T13:00:00+09:00');
const card = (mark, notes = NOTES, now = NOW) => gapCard(noteGap(mark, notes, now));
const list = (mark, notes = NOTES, now = NOW) => gapListLine(noteGap(mark, notes, now));

test('이유 없음: 12-26 22시 40분에 조사하고 글 없음(TEST02)', () => {
  const m = { askedAt: '2026-12-26T13:40:00Z', since: '2026-12-20T03:00:00Z' };
  assert.deepEqual(card(m), { tag: '이유 없음', line: '12월 26일 조사. 뚜렷한 이유 없음. 다음 작성 1월 2일' });
  assert.equal(list(m), 'AI 해석: 조사했지만 뚜렷한 이유 없음');
});

test('작성 전: since 12-27(TEST04)은 다음 회차 날, 토요일 밤 AI가 쓰는 중에도 밀림이 아니다', () => {
  const m = { askedAt: null, since: '2026-12-27T01:00:00Z' };
  assert.deepEqual(card(m), { tag: '작성 전', line: '1월 2일 작성 예정' });
  assert.equal(list(m), 'AI 해석 아직 없음. 1월 2일 작성 예정');
  const sat = Date.parse('2026-12-26T23:30:00+09:00'); // 토요일 밤: 쓸 날(12-26)이 오늘(오전 6시에 바뀜)과 같다
  const m2 = { askedAt: null, since: '2026-12-20T03:00:00Z' };
  assert.deepEqual(card(m2, NOTES, sat), { tag: '작성 전', line: '12월 26일 작성 예정' });
});

test('밀림: since 12-20(TEST05)인데 12-26에 못 씀', () => {
  const m = { askedAt: null, since: '2026-12-20T03:00:00Z' };
  assert.deepEqual(card(m), { tag: '밀림', line: '12월 26일에 못 씀. 다음 수집 뒤 다시 작성' });
  assert.equal(list(m), 'AI 해석 밀림. 다음 수집 뒤 다시 작성');
  assert.equal(noteGap({ askedAt: null, since: '2026-12-27T01:00:00Z' }, NOTES, Date.parse('2027-01-03T10:00:00+09:00')).kind, 'late'); // 다음 회차 날도 지났다
});

test('없을 때: 줄 없음·since 빔·notes 없음은 작성 전(날짜 없음)', () => {
  assert.deepEqual(card(undefined), { tag: '작성 전', line: '주 1회 작성' });
  assert.deepEqual(card({ askedAt: null, since: null }), { tag: '작성 전', line: '주 1회 작성' });
  assert.deepEqual(card({ askedAt: null, since: '2026-12-27T01:00:00Z' }, null), { tag: '작성 전', line: '주 1회 작성' });
  assert.deepEqual(card({ askedAt: null, since: '2026-12-27T01:00:00Z' }, { round: '깨짐', next: NOTES.next }), { tag: '작성 전', line: '주 1회 작성' });
  assert.equal(list(null), 'AI 해석 아직 없음');
});

test('없을 때: 조사했는데 다음 회차 날이 지났으면 다음 수집 뒤 다시 작성', () => {
  const m = { askedAt: '2026-12-26T13:40:00Z', since: '2026-12-20T03:00:00Z' };
  assert.equal(card(m, NOTES, Date.parse('2027-01-03T10:00:00+09:00')).line, '12월 26일 조사. 뚜렷한 이유 없음. 다음 수집 뒤 다시 작성');
  assert.ok(card(m, NOTES, Date.parse('2027-01-02T10:00:00+09:00')).line.endsWith('다음 작성 1월 2일')); // 당일 오전은 아직
});

test('주 1회 작성 줄: 탭 종목 중 가장 늦은 조사 날짜(한국 날짜), 없으면 날짜 없이', () => {
  assert.equal(weeklyLine(['2026-12-26T13:40:00Z', '2026-12-27T03:00:00Z', null, undefined]), 'AI 해석은 주 1회 작성, 최근 12월 27일');
  assert.equal(weeklyLine(['2026-12-27T15:30:00Z']), 'AI 해석은 주 1회 작성, 최근 12월 28일');
  assert.equal(weeklyLine([null, undefined]), 'AI 해석은 주 1회 작성');
  assert.equal(weeklyLine([]), 'AI 해석은 주 1회 작성');
});
