// 지표 화면 주요 사건 점(lib/eventMarks.ts). 가짜 날짜·값만 쓴다.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { afterText, buildMarks, hiddenCount, isEventGroup, matchRow, moveText, pointIndex, searchedText, snapMark } from '../lib/eventMarks.ts';
import { watchHint } from '../lib/watchHint.ts';
import { readFileSync } from 'node:fs';

const weeks = ['2026-01-02', '2026-01-09', '2026-01-16', '2026-01-23', '2026-01-30', '2026-02-04'];
const cand = (date, o = {}) => ({ date, kind: 'day', change: -4.1, ratio: 2.8, value: 100, extreme: [], after1w: 1.2, after4w: -3.4, show: true, ...o });
// 찾은 줄의 근거 기사는 기본으로 줄 날짜의 기사 하나(사건 날 기사가 있어야 그 사건의 설명으로 붙는다)
const row = (date, status = 'found', o = {}) => ({ date, status, title: status === 'found' ? '가짜 사건' : null, what: null, why: null,
  sources: status === 'found' ? [{ outlet: '가짜통신', date, title: '가짜 기사', url: 'https://example.com/a' }] : [], winFrom: null, winTo: null, tries: 1, ...o });
const at = (date, o = {}) => ({ date, ...o });

test('사건 날짜는 그 날짜 이후 첫 주간 점에, 차트보다 한참 이르면 빠진다', () => {
  assert.equal(pointIndex(weeks, '2026-01-14'), 2);
  assert.equal(pointIndex(weeks, '2026-01-16'), 2);
  assert.equal(pointIndex(weeks, '2026-02-04'), 5);
  assert.equal(pointIndex(weeks, '2026-02-10'), 5);
  assert.equal(pointIndex(weeks, '2025-12-29'), 0);
  assert.equal(pointIndex(weeks, '2025-12-01'), -1);
  assert.equal(pointIndex([], '2026-01-14'), -1);
});

test('설명은 후보에 맞는 7일 안의 가장 가까운 줄과 잇는다', () => {
  const rows = [row('2026-01-10', 'found', { sources: [{ date: '2026-01-13' }] }), row('2026-01-20', 'none')];
  assert.equal(matchRow(at('2026-01-12'), rows).date, '2026-01-10');
  assert.equal(matchRow(at('2026-01-17'), rows).date, '2026-01-20');
  assert.equal(matchRow(at('2026-01-30'), rows), null);
  assert.equal(matchRow(at('2026-01-12'), [row('2026-01-10')]), null);   // 사건 날 기사가 없는 설명은 붙지 않는다
  assert.equal(matchRow(at('bad'), rows), null);
});

test('공용 예시: 파이썬과 같은 결과', () => {
  const { cases } = JSON.parse(readFileSync(new URL('./fixtures/event_fit_cases.json', import.meta.url), 'utf8'));
  assert.ok(cases.length >= 10);
  for (const c of cases) {
    const rows = c.rows.map(({ win_from, win_to, ...r }) => ({ title: null, what: null, why: null, tries: 1, ...r, winFrom: win_from ?? null, winTo: win_to ?? null }));
    assert.equal(matchRow(c.cand, rows)?.date ?? null, c.expect, c.name);
  }
});

test('점은 표시 대상만, 날짜 내림차순, 상태는 찾음·못 찾음·대기', () => {
  const m = buildMarks(weeks, [cand('2026-01-07'), cand('2026-01-21'), cand('2026-01-28', { show: false }), cand('2026-02-03')],
    [row('2026-01-07'), row('2026-01-21', 'none')]);
  assert.deepEqual(m.map((x) => [x.date, x.idx, x.state]), [['2026-02-03', 5, 'pending'], ['2026-01-21', 3, 'none'], ['2026-01-07', 1, 'found']]);
  assert.deepEqual(buildMarks(weeks, undefined, []), []);   // 사건이 없는 지표는 점 없음(예전 화면 그대로)
});

test('12월 3일 기사로 쓴 설명은 12월 7일 사건에 붙지 않고 준비 중으로 보인다', () => {
  const wk = ['2026-11-27', '2026-12-04', '2026-12-11'];
  const stale = row('2026-12-03');
  assert.equal(buildMarks(wk, [cand('2026-12-07')], [stale])[0].state, 'pending');
  assert.equal(buildMarks(wk, [cand('2026-12-03')], [stale])[0].state, 'found');
  assert.equal(buildMarks(wk, [cand('2026-12-07')], [row('2026-12-05', 'found', { sources: [{ date: '2026-12-07' }] })])[0].state, 'found');
});

test('차트를 누른 자리 앞뒤 한 주 안의 사건에 붙는다', () => {
  const marks = [{ idx: 5 }, { idx: 2 }];
  assert.equal(snapMark(marks, 1), 1);
  assert.equal(snapMark(marks, 2), 1);
  assert.equal(snapMark(marks, 4), 0);
  assert.equal(snapMark([{ idx: 5 }], 3), null);
});

test('움직임·그 뒤 흐름·찾아본 기록 글', () => {
  assert.deepEqual(moveText(cand('2026-01-07')), { move: '하루 −4.1%', scale: '평소 하루 변동의 2.8배', amount: '−4.1%' });
  assert.deepEqual(moveText(cand('2026-01-07', { kind: '5d', change: 9, ratio: 3.1 })), { move: '5일 동안 +9.0%', scale: '평소 5일 변동의 3.1배', amount: '+9.0%' });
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

test('몇 주 급변(slide)은 시작~끝 날짜, 방향 이름, 끝난 날 기준 흐름으로 보인다', async () => {
  // 2026-12-13 회귀: 몇 주에 걸친 급락이 점으로 안 잡히던 것을 고치며 생긴 종류.
  const { dateText, kindLabel } = await import('../lib/eventMarks.ts');
  const s = cand('2026-10-28', { kind: 'slide', end: '2026-11-25', change: -20.25, ratio: 4.3 });
  assert.equal(dateText(s), '26.10.28~11.25');
  assert.equal(dateText({ ...s, date: '2025-12-20', end: '2026-01-16' }), '25.12.20~26.01.16');
  assert.equal(dateText(cand('2026-01-07')), '26.01.07');
  assert.equal(kindLabel(s), '몇 주 급락');
  assert.equal(kindLabel({ ...s, change: 18 }), '몇 주 급등');
  assert.equal(kindLabel(cand('2026-01-07', { kind: '5d' })), '5일 변동');
  assert.deepEqual(moveText(s), { move: '4주 동안 −20.3%', scale: '평소 같은 기간 변동의 4.3배', amount: '−20.3%' });
  assert.equal(afterText(s, (v) => v.toFixed(1)), '끝나고 1주 뒤 +1.2%, 4주 뒤 −3.4% (끝난 날 값 100.0 기준)');
  assert.equal(pointIndex(['2026-10-23', '2026-10-30', '2026-11-06'], s.date), 1);   // 점은 시작 주(10.30)에
});

test('사건 화면: 안내 문구 없음, 근거 기사는 제목 링크만', async () => {
  const { readFileSync } = await import('node:fs');
  const src = readFileSync(new URL('../components/EventFlow.tsx', import.meta.url), 'utf8');
  assert.ok(!src.includes('점을 눌러 보세요'));
  const li = src.match(/<li key=\{s\.url\}>.*<\/li>/)[0];
  assert.match(li, /<a href=\{s\.url\}[^>]*>\{s\.title\}<\/a>/);
  assert.ok(!li.includes('s.outlet') && !li.includes('s.date'));
});

test('몇 주 급변에는 끝난 날까지 찾아본 설명만 붙는다', () => {
  // Claude·Codex 검수(#531): 급락 시작 무렵에 쓴 하루짜리 설명이 몇 주 급락의 원인처럼 붙으면 안 된다.
  const wk = ['2026-10-23', '2026-10-30', '2026-11-06', '2026-11-13', '2026-11-20', '2026-11-27'];
  const s = cand('2026-10-28', { kind: 'slide', end: '2026-11-25', change: -20 });
  const short = row('2026-10-30', 'found', { winFrom: '2026-10-25', winTo: '2026-11-01' });
  assert.equal(buildMarks(wk, [s], [short])[0].state, 'pending');
  const full = { ...short, winTo: '2026-11-27' };
  assert.equal(buildMarks(wk, [s], [full])[0].state, 'found');
  assert.equal(buildMarks(wk, [cand('2026-10-29')], [short])[0].state, 'found');      // 하루 후보는 예전대로
});

test('금리처럼 차이로 잰 사건은 %p로 쓴다(2026-12-13 미국 10년 금리)', () => {
  const r = cand('2026-01-07', { change: 0.3, ratio: 3.2, after1w: -0.05, after4w: 0.12, diff: true });
  assert.deepEqual(moveText(r), { move: '하루 +0.30%p', scale: '평소 하루 변동의 3.2배', amount: '+0.30%p' });
  assert.equal(afterText(r, (v) => v.toFixed(2)), '1주 뒤 −0.05%p, 4주 뒤 +0.12%p (그날 값 100.00 기준)');
});

test('사건 묶음 키: 지표 묶음과 즐겨찾기 종목만 읽는다(quant/events.STOCK_GROUP과 같은 꼴)', () => {
  for (const g of ['us', 'usrate', 'US:FAKEA', 'KR:TEST01', 'W:EWJ', 'US:BRK.B', 'US:^FAKE']) assert.ok(isEventGroup(g), g);
  for (const g of ['', 'US', 'XX:FAKEA', 'US:', 'us;drop', 'US:a b', `US:${'A'.repeat(25)}`, 'Q:spx']) assert.ok(!isEventGroup(g), g);
  const py = readFileSync(new URL('../quant/events.py', import.meta.url), 'utf8');
  assert.ok(py.includes('STOCK_GROUP = re.compile(r"^(US|KR|W):[A-Za-z0-9._^-]{1,24}$")'), '파이썬 쪽 종목 묶음 꼴이 바뀌면 화면 쪽도 같이 바꾼다');
});

test('☆ 안내: 방금 켰을 때만, 로그인 여부에 맞는 말로', () => {
  assert.equal(watchHint(false, false, true), null);
  assert.equal(watchHint(true, true, true), null);   // 원래 켜져 있던 것
  assert.equal(watchHint(true, false, false), null);  // 끄면 지운다
  const inMsg = watchHint(false, true, true);
  assert.ok(inMsg && inMsg.text.includes('내일부터') && !inMsg.login);
  const outMsg = watchHint(false, true, false);
  assert.ok(outMsg && outMsg.login && outMsg.text.includes('로그인'));
});

test('종목 화면은 ★된 종목(det.group)일 때 사건 차트를 그리고 아니면 예전 차트', () => {
  const page = readFileSync(new URL('../app/stock/[code]/page.tsx', import.meta.url), 'utf8');
  assert.ok(page.includes('<EventFlow') && page.includes('getEvents(det.group'));
  assert.ok(page.includes('<WatchHint id='));
});
