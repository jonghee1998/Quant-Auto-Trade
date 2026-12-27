// 지표 최신 날짜·멈춤 판정(lib/macroFresh.ts). FAKE_ 계열과 2030년대 고정 날짜만 쓴다(인터넷·DB 없음).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import {
  FRESH_WINDOW_DAYS, FRESH_MIN_LIMIT_DAYS, FRESH_GAP_MULT, MACRO_FRESH_SQL, macroSqlWithToday,
  cadenceLabel, judgeFresh, buildMacroFresh,
} from '../lib/macroFresh.ts';

const TODAY = '2030-06-30';
const read = (p) => readFileSync(fileURLToPath(new URL(p, import.meta.url)), 'utf8');
const squash = (s) => s.replace(/\s+/g, ' ').trim();
const row = (series, last_ref, gap, extra = {}) => ({ series, source: 'fake', last_ref, points: '10', gap, ...extra });

/** today에서 n일 전 'YYYY-MM-DD' */
const before = (today, n) => {
  const [y, m, d] = today.split('-').map(Number);
  return new Date(Date.UTC(y, m - 1, d - n)).toISOString().slice(0, 10);
};

test('상수: 창 400일, 최소 한도 14일, 배수 3', () => {
  assert.equal(FRESH_WINDOW_DAYS, 400);
  assert.equal(FRESH_MIN_LIMIT_DAYS, 14);
  assert.equal(FRESH_GAP_MULT, 3);
});

test('cadenceLabel 경계', () => {
  assert.equal(cadenceLabel(null), '주기 모름');
  assert.equal(cadenceLabel(1), '매일');
  assert.equal(cadenceLabel(3), '매일');
  assert.equal(cadenceLabel(3.5), '매주');
  assert.equal(cadenceLabel(10), '매주');
  assert.equal(cadenceLabel(10.5), '매달');
  assert.equal(cadenceLabel(45), '매달');
  assert.equal(cadenceLabel(46), '약 46일마다');
  assert.equal(cadenceLabel(91.4), '약 91일마다');
});

test('judgeFresh 경계: gap 1 → 14/15일, gap 7 → 21/22일, gap 30 → 90/91일', () => {
  const cases = [[1, 14, 15], [7, 21, 22], [30, 90, 91]];
  for (const [gap, ok, bad] of cases) {
    const a = judgeFresh(row('FAKE_X', before(TODAY, ok), gap), TODAY);
    assert.equal(a.ageDays, ok);
    assert.equal(a.limitDays, ok);
    assert.equal(a.stale, false, `gap ${gap}: ${ok}일은 멈춤 아님`);
    const b = judgeFresh(row('FAKE_X', before(TODAY, bad), gap), TODAY);
    assert.equal(b.ageDays, bad);
    assert.equal(b.stale, true, `gap ${gap}: ${bad}일은 멈춤`);
  }
  // 문자열로 온 gap도 같은 결과, 반올림 후 곱한다(30.5 → 31 × 3 = 93)
  assert.equal(judgeFresh(row('FAKE_X', before(TODAY, 21), '7'), TODAY).stale, false);
  assert.equal(judgeFresh(row('FAKE_X', before(TODAY, 1), '30.5'), TODAY).limitDays, 93);
});

test('judgeFresh: gap null → 멈춤·한도 null·주기 모름', () => {
  const r = judgeFresh(row('FAKE_ONE', TODAY, null), TODAY);
  assert.deepEqual(r, {
    series: 'FAKE_ONE', source: 'fake', lastRef: TODAY, ageDays: 0, gapDays: null, limitDays: null, cadence: '주기 모름', stale: true,
  });
});

test('judgeFresh: 월 경계·윤년 나이 계산', () => {
  assert.equal(judgeFresh(row('FAKE_X', '2030-05-31', 1), '2030-06-01').ageDays, 1);
  assert.equal(judgeFresh(row('FAKE_X', '2030-12-31', 1), '2031-01-01').ageDays, 1);
  assert.equal(judgeFresh(row('FAKE_X', '2032-02-28', 1), '2032-03-01').ageDays, 2);
  assert.equal(judgeFresh(row('FAKE_X', '2032-02-29', 1), '2032-03-01').ageDays, 1);
  assert.equal(judgeFresh(row('FAKE_X', '2031-02-28', 1), '2031-03-01').ageDays, 1);
  assert.equal(judgeFresh(row('FAKE_X', '2032-01-01', 1), '2033-01-01').ageDays, 366);
});

test('buildMacroFresh: 멈춤 먼저 → series 순, 잘못된 last_ref 버림', () => {
  const rows = [
    row('FAKE_W', before(TODAY, 3), 7),
    row('FAKE_D', before(TODAY, 30), 1), // 멈춤
    row('FAKE_A', before(TODAY, 1), 1),
    row('FAKE_ONE', before(TODAY, 2), null), // 주기 모름 → 멈춤
    row('FAKE_BAD1', '2030/06/01', 1),
    row('FAKE_BAD2', '', 1),
    row('FAKE_BAD3', null, 1),
  ];
  const out = buildMacroFresh(rows, TODAY);
  assert.deepEqual(out.map((x) => [x.series, x.stale]), [
    ['FAKE_D', true], ['FAKE_ONE', true], ['FAKE_A', false], ['FAKE_W', false],
  ]);
  assert.deepEqual(buildMacroFresh([], TODAY), []);
});

test('MACRO_FRESH_SQL: 값 열을 읽지 않고 $1만 쓴다', () => {
  assert.ok(!/value/i.test(MACRO_FRESH_SQL));
  assert.ok(!MACRO_FRESH_SQL.includes('release_date'), '발표일은 쓰지 않는다(기준일만)');
  assert.ok(MACRO_FRESH_SQL.includes('$1') && !MACRO_FRESH_SQL.includes('$2'));
  assert.ok(!/now\(\)|current_date/i.test(MACRO_FRESH_SQL));
  assert.ok(MACRO_FRESH_SQL.includes(`- ${FRESH_WINDOW_DAYS}`));
  assert.ok(MACRO_FRESH_SQL.trim().endsWith('order by l.series'));
});

/** DB 테스트 파일에서 'create temp table t70_fresh as' 바로 뒤부터 그 문장의 끝 세미콜론 앞까지(공백 정규화) */
const CREATE_HEAD = 'create temp table t70_fresh as';
const extractFreshQuery = (file) => {
  const start = file.indexOf(CREATE_HEAD);
  assert.ok(start >= 0, `'${CREATE_HEAD}' 문장을 찾지 못했다`);
  assert.equal(file.indexOf(CREATE_HEAD, start + 1), -1, `'${CREATE_HEAD}' 문장이 두 번 있다`);
  const bodyStart = start + CREATE_HEAD.length;
  const end = file.indexOf(';', bodyStart);
  assert.ok(end > bodyStart, 't70_fresh 문장의 끝 세미콜론을 찾지 못했다');
  return squash(file.slice(bodyStart, end));
};

test('SQL 한 벌: tests/db/70_macro_fresh 복사본이 상수 문장 전체와 같다', () => {
  const file = read('./db/70_macro_fresh.test.sql');
  // DB 테스트는 400일 창 밖 점까지 2030년대에 두려고 기준일을 2031-06-30으로 둔다
  const q = macroSqlWithToday(MACRO_FRESH_SQL, '2031-06-30');
  assert.equal(extractFreshQuery(file), q, 'MACRO_FRESH_SQL 복사본이 다르다');
});

test('SQL 한 벌 비교: 복사본 끝에 덧붙인 절도 차이로 잡는다', () => {
  const file = read('./db/70_macro_fresh.test.sql');
  const q = macroSqlWithToday(MACRO_FRESH_SQL, '2031-06-30');
  const tampered = file.replace('order by l.series;', 'order by l.series LIMIT 100;');
  assert.notEqual(tampered, file, '변조 대상 문장을 찾지 못했다');
  assert.notEqual(extractFreshQuery(tampered), q);
  assert.throws(() => extractFreshQuery('select 1;'));
});

test('lib/macroFresh.ts: 순수 모듈', () => {
  const src = read('../lib/macroFresh.ts');
  for (const bad of ['server-only', 'process.env', 'Date.now']) assert.ok(!src.includes(bad), bad);
  assert.ok(!/^\s*import\s/m.test(src));
});

test('lib/status.ts: 상수를 그대로 실행하고 소스 이름표가 있다', () => {
  const src = read('../lib/status.ts');
  assert.ok(src.includes('sql.query(MACRO_FRESH_SQL, [today])'));
  assert.ok(src.includes("'getStatus: 지표 날짜 조회 실패'"));
  const tail = src.slice(src.indexOf('async function readStatus'));
  assert.ok(!tail.includes('Date.now'), 'readStatus 안에서 Date.now를 부르면 안 된다');
  const names = src.slice(src.indexOf('const NAMES'), src.indexOf('export const sourceName'));
  for (const k of ['ecb:', 'westmetall:','opendart:', 'ecos:', 'opendart_filings:', 'sec_filings:', 'tiingo:', 'fred:']) assert.ok(names.includes(k), k);
});
