import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { STALE_WEEKDAYS, briefState, briefWords, dotColor, staleNote } from '../lib/briefAge.ts';

const at = (iso) => Date.parse(iso);
const read = (p) => readFileSync(new URL(`../${p}`, import.meta.url), 'utf8');

test('briefState: 금요일 기준일의 평일 세기', () => {
  const f = '2030-01-11';
  assert.equal(briefState(f, at('2030-01-11T17:00:00Z')), 'ok'); // 같은 날
  assert.equal(briefState(f, at('2030-01-14T17:00:00Z')), 'ok'); // 주말만 지남
  assert.equal(briefState(f, at('2030-01-17T17:00:00Z')), 'ok'); // 평일 3일
  assert.equal(briefState(f, at('2030-01-18T17:00:00Z')), 'stale'); // 평일 4일
  assert.equal(briefState(f, at('2030-01-20T17:00:00Z')), 'stale');
});

test('briefState: 미국 동부 날짜 경계(겨울·여름)', () => {
  assert.equal(briefState('2030-01-11', at('2030-01-18T04:59:59Z')), 'ok');
  assert.equal(briefState('2030-01-11', at('2030-01-18T05:00:00Z')), 'stale');
  assert.equal(briefState('2030-07-12', at('2030-07-19T03:59:59Z')), 'ok');
  assert.equal(briefState('2030-07-12', at('2030-07-19T04:00:00Z')), 'stale');
});

test('briefState: 모르는 기준일은 정상이 아니다', () => {
  const now = at('2030-01-18T17:00:00Z');
  for (const bad of ['—', '', '   ', null, undefined, 20300111, '2030-1-5', '2030-02-30', '2030-01-19', {}, []]) {
    assert.equal(briefState(bad, now), 'unknown', String(bad));
  }
  for (const n of [NaN, Infinity, -Infinity, 1e300, -1e300, 8.64e15 + 2, -8.64e15 - 2, '2030', null, undefined]) {
    assert.equal(briefState('2030-01-11', n), 'unknown', String(n));
  }
  assert.equal(briefState('2000-01-03', now), 'stale'); // 아주 옛 날짜
  assert.equal(briefState('2030-01-18', now), 'ok'); // 오늘(미국 동부)과 같은 날
});

test('briefState: 지난 날짜 중 없는 날짜도 unknown', () => {
  const now = at('2030-01-18T17:00:00Z');
  for (const bad of ['2029-02-30', '2029-02-29', '2029-04-31', '2029-13-01', '2030-01-00']) {
    assert.equal(briefState(bad, now), 'unknown', bad);
  }
  assert.equal(briefState('2030-02-30', at('2030-03-05T17:00:00Z')), 'unknown');
});

test('briefState: 아주 옛 날짜는 stale이고 세기를 일찍 멈춘다', () => {
  const now = at('2030-01-18T17:00:00Z');
  assert.equal(briefState('0100-01-01', now), 'stale');
  const t0 = Date.now();
  for (let i = 0; i < 20; i++) briefState('0100-01-01', now);
  assert.ok(Date.now() - t0 < 1000, '3을 넘는 순간 세기를 멈춰야 한다');
});

test('briefState: 같은 입력은 되풀이해도 같다', () => {
  const f = '2030-01-11';
  const seq = [at('2030-01-17T17:00:00Z'), at('2030-01-18T17:00:00Z'), at('2030-01-17T17:00:00Z'), NaN, at('2030-01-17T17:00:00Z')];
  assert.deepEqual(seq.map((t) => briefState(f, t)), ['ok', 'stale', 'ok', 'unknown', 'ok']);
});

test('staleNote·dotColor·briefWords', () => {
  assert.equal(staleNote('ok', '2030-01-11'), null);
  const s = staleNote('stale', '2030-01-11');
  assert.ok(s.includes('2030-01-11') && s.includes('미국 시세'));
  assert.ok(!s.includes('새 데이터가 들어오지 않') && !s.includes('그날 기준'));
  const u = staleNote('unknown', '—');
  assert.ok(u.includes('확인하지 못했어요') && !u.includes('—'));

  for (const st of ['ok', 'stale', 'unknown']) assert.equal(dotColor(true, st), 'var(--edge)');
  assert.equal(dotColor(false, 'ok'), 'var(--ok)');
  assert.equal(dotColor(false, 'stale'), 'var(--amber)');
  assert.equal(dotColor(false, 'unknown'), 'var(--amber)');

  assert.deepEqual(briefWords('ok'), { brief: '오늘의 브리핑', change: '값 아래는 오늘 변화.', news: '오늘 뉴스', up: '오늘 왜 올랐나', down: '오늘 왜 내렸나', flat: '오늘 왜 움직였나' });
  for (const st of ['stale', 'unknown']) {
    const w = briefWords(st);
    assert.equal(Object.keys(w).length, 6);
    for (const v of Object.values(w)) assert.ok(!v.includes('오늘'), v);
  }
});

test('STALE_WEEKDAYS는 snapshot.py와 같고 Date.now를 읽지 않는다', () => {
  const m = read('quant/snapshot.py').match(/STOP_SESSIONS = (\d+)/);
  assert.ok(m);
  assert.equal(Number(m[1]), STALE_WEEKDAYS);
  assert.ok(!read('lib/briefAge.ts').includes('Date.now'));
});

test('화면 원문: 네 화면이 멈춤 안내를 쓴다', () => {
  const files = ['app/page.tsx', 'app/trend/page.tsx', 'app/indicator/[id]/page.tsx', 'app/stock/[code]/page.tsx'];
  for (const f of files) {
    const t = read(f);
    assert.ok(t.includes('briefState(d.asOf, Date.now())'), f);
    assert.ok(t.includes('<StaleNote text={staleNote(state, d.asOf)} />'), f);
  }
  const home = read('app/page.tsx');
  assert.ok(home.includes('dotColor(d.sample, state)'));
  for (const gone of ["background: 'var(--ok)'", '오늘의 브리핑', '오늘 뉴스', '값 아래는 오늘 변화']) assert.ok(!home.includes(gone), gone);
  assert.ok(home.indexOf('<StaleNote') < home.indexOf('className="card dark brief"'));

  const ind = read('app/indicator/[id]/page.tsx');
  assert.ok(ind.includes("whyTitle("));
  assert.ok(!ind.includes('오늘 왜'));

  const stock = read('app/stock/[code]/page.tsx');
  assert.ok(stock.includes("state === 'ok'"));
  const lines = stock.split('\n').filter((l) => l.includes('오늘은 AI 해석이 없어요'));
  assert.equal(lines.length, 1);
  assert.ok(lines[0].indexOf("state === 'ok'") >= 0 && lines[0].indexOf("state === 'ok'") < lines[0].indexOf('오늘은 AI 해석이 없어요'));
});

test('impact-map에 briefAge가 있다', () => {
  assert.ok(JSON.parse(read('docs/impact-map.json')).lightTestPaths.includes('lib/briefAge.ts'));
});
