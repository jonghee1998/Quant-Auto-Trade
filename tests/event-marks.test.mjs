// 지표 화면 주요 사건 점(lib/eventMarks.ts). 가짜 날짜·값만 쓴다.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { afterText, buildMarks, hiddenCount, matchRow, moveText, pointIndex, searchedText, snapMark } from '../lib/eventMarks.ts';

const weeks = ['2026-01-02', '2026-01-09', '2026-01-16', '2026-01-23', '2026-01-30', '2026-02-04'];
const cand = (date, o = {}) => ({ date, kind: 'day', change: -4.1, ratio: 2.8, value: 100, extreme: [], after1w: 1.2, after4w: -3.4, show: true, ...o });
const row = (date, status = 'found', o = {}) => ({ date, status, title: status === 'found' ? '가짜 사건' : null, what: null, why: null, sources: [], winFrom: null, winTo: null, tries: 1, ...o });

test('사건 날짜는 그 날짜 이후 첫 주간 점에, 차트보다 한참 이르면 빠진다', () => {
  assert.equal(pointIndex(weeks, '2026-01-14'), 2);
  assert.equal(pointIndex(weeks, '2026-01-16'), 2);
  assert.equal(pointIndex(weeks, '2026-02-04'), 5);
  assert.equal(pointIndex(weeks, '2026-02-10'), 5);
  assert.equal(pointIndex(weeks, '2025-12-29'), 0);
  assert.equal(pointIndex(weeks, '2025-12-01'), -1);
  assert.equal(pointIndex([], '2026-01-14'), -1);
});

test('설명은 같은 묶음 7일 안의 가장 가까운 줄과 잇는다', () => {
  const rows = [row('2026-01-10'), row('2026-01-20', 'none')];
  assert.equal(matchRow('2026-01-12', rows).date, '2026-01-10');
  assert.equal(matchRow('2026-01-17', rows).date, '2026-01-20');
  assert.equal(matchRow('2026-01-30', rows), null);
});

test('점은 표시 대상만, 날짜 내림차순, 상태는 찾음·못 찾음·대기', () => {
  const m = buildMarks(weeks, [cand('2026-01-07'), cand('2026-01-21'), cand('2026-01-28', { show: false }), cand('2026-02-03')],
    [row('2026-01-07'), row('2026-01-21', 'none')]);
  assert.deepEqual(m.map((x) => [x.date, x.idx, x.state]), [['2026-02-03', 5, 'pending'], ['2026-01-21', 3, 'none'], ['2026-01-07', 1, 'found']]);
  assert.deepEqual(buildMarks(weeks, undefined, []), []);   // 사건이 없는 지표는 점 없음(예전 화면 그대로)
});

test('차트를 누른 자리 앞뒤 한 주 안의 사건에 붙는다', () => {
  const marks = [{ idx: 5 }, { idx: 2 }];
  assert.equal(snapMark(marks, 1), 1);
  assert.equal(snapMark(marks, 2), 1);
  assert.equal(snapMark(marks, 4), 0);
  assert.equal(snapMark([{ idx: 5 }], 3), null);
});

test('움직임·그 뒤 흐름·찾아본 기록 글', () => {
  assert.deepEqual(moveText(cand('2026-01-07')), { move: '하루 −4.1%', scale: '평소 하루 변동의 2.8배' });
  assert.deepEqual(moveText(cand('2026-01-07', { kind: '5d', change: 9, ratio: 3.1 })), { move: '5일 동안 +9.0%', scale: '평소 5일 변동의 3.1배' });
  assert.equal(moveText(cand('2026-01-07', { kind: 'high', ratio: null })).move, '1년 중 가장 높은 값');
  const f = (v) => v.toFixed(1);
  assert.equal(afterText(cand('2026-01-07'), f), '1주 뒤 +1.2%, 4주 뒤 −3.4% (그날 값 100.0 기준)');
  assert.equal(afterText(cand('2026-01-07', { after4w: null }), f), '1주 뒤 +1.2%, 4주 뒤는 아직이에요 (그날 값 100.0 기준)');
  assert.equal(afterText(cand('2026-01-07', { after1w: null, after4w: null }), f), '아직 1주가 지나지 않았어요.');
  assert.equal(searchedText(row('2026-01-07', 'none', { winFrom: '2026-01-04', winTo: '2026-01-09', tries: 2 })), '01.04~01.09 기사 검색 · 7일 뒤 한 번 더 찾아봤지만 없음');
  assert.equal(searchedText(row('2026-01-07', 'none')), '앞뒤 며칠 기사 검색 · 7일 뒤 한 번 더 찾아봐요');
});

test('1년이 지난 설명 수', () => {
  assert.equal(hiddenCount(weeks, ['2025-11-01', '2025-12-20', '2026-01-05']), 2);
  assert.equal(hiddenCount([], ['2025-11-01']), 0);
});
