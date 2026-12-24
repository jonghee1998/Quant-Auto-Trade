// 7일 넘게 멈춘 소스 목록(lib/streak.ts stoppedSources)과 /data 화면 원문. 가짜 소스 이름·고정 날짜만 쓴다(인터넷·DB 없음).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { stoppedSources, buildSources } from '../lib/streak.ts';
import { STALE_WEEKDAYS, briefState } from '../lib/briefAge.ts';

const read = (p) => readFileSync(fileURLToPath(new URL(p, import.meta.url)), 'utf8');

test('stoppedSources: 지정한 입력과 결과', () => {
  assert.equal(stoppedSources(null, ['FAKE_SRC_A']), null);
  assert.deepEqual(stoppedSources(['FAKE_SRC_C', 'FAKE_SRC_A', 'FAKE_SRC_B', 'FAKE_SRC_C'], ['FAKE_SRC_A']), ['FAKE_SRC_B', 'FAKE_SRC_C']);
  assert.deepEqual(stoppedSources([], ['FAKE_SRC_A']), []);
  assert.deepEqual(stoppedSources(['FAKE_SRC_A'], ['FAKE_SRC_A', 'FAKE_SRC_NEW']), []);
  assert.deepEqual(stoppedSources(['FAKE_SRC_A'], []), ['FAKE_SRC_A']);
  assert.deepEqual(stoppedSources([], []), []);
});

test('stoppedSources: 넘긴 배열을 바꾸지 않는다', () => {
  const req = ['FAKE_SRC_C', 'FAKE_SRC_A', 'FAKE_SRC_C'];
  const seen = ['FAKE_SRC_A'];
  const a = stoppedSources(req, seen);
  const b = stoppedSources(req, seen);
  assert.deepEqual(req, ['FAKE_SRC_C', 'FAKE_SRC_A', 'FAKE_SRC_C']);
  assert.deepEqual(seen, ['FAKE_SRC_A']);
  assert.deepEqual(a, b);
  assert.notEqual(a, req);
});

test('7일 밖에만 기록이 있는 소스는 멈춘 소스로 남는다', () => {
  const run = { source: 'FAKE_SRC_A', day: '2030-01-20', ok: true, jobs: 1, failed: 0, n: 5, at: '01/20 09:00', err: null, warned: 0, warn: null };
  const sources = buildSources([run], null, '2030-01-20');
  assert.ok(!sources.some((x) => x.source === 'FAKE_SRC_OLD'));
  assert.deepEqual(stoppedSources(['FAKE_SRC_A', 'FAKE_SRC_OLD'], sources.map((x) => x.source)), ['FAKE_SRC_OLD']);
});

test('data 화면 원문: 멈춘 소스·화면 데이터 멈춤 표시', () => {
  const st = read('../lib/status.ts');
  assert.ok(st.includes('stoppedSources(required,'));
  assert.equal(st.split('sql.query(REQUIRED_SOURCES_SQL').length - 1, 1);
  const page = read('../app/data/page.tsx');
  for (const t of ['s.stopped === null', '멈춘 소스 확인 못 함', '최근 7일 실행 없음', 'briefState(s.briefDate, Date.now())', '새 값 대기', '날짜 확인 못 함']) {
    assert.ok(page.includes(t), t);
  }
  const at = page.indexOf('최근 7일 실행 없음');
  assert.ok(at > page.indexOf('최근 7일 수집 기록이 없어요.'));
  assert.ok(at < page.indexOf('<h2>지표 최신 날짜</h2>'));
});

test('data 화면 원문: briefDate null도 확인 못 함 태그', () => {
  const now = Date.UTC(2030, 0, 20, 12, 0, 0);
  assert.equal(briefState(null, now), 'unknown');
  assert.equal(briefState('', now), 'unknown');
  assert.equal(briefState('2031-01-01', now), 'unknown');
  assert.equal(briefState('2030-01-01', now), 'stale');
  const page = read('../app/data/page.tsx');
  assert.ok(!page.includes('s.briefDate && briefState'));
});

test('DATA_SOURCES 문서가 stoppedSources와 평일 수를 적는다', () => {
  const doc = read('../docs/DATA_SOURCES.md');
  assert.ok(doc.includes('캐시(메모리 1분·공유 캐시 10분)에 담지 않고 화면이 요청마다 계산한다'));
  const from = doc.indexOf('## 수집 연속 판정');
  assert.ok(from >= 0);
  const rest = doc.slice(from + 3);
  const next = rest.indexOf('\n## ');
  const sec = next < 0 ? rest : rest.slice(0, next);
  assert.ok(sec.includes('stoppedSources'));
  const m = sec.match(/평일이 (\d+)일\(STALE_WEEKDAYS/);
  assert.ok(m, '평일이 N일(STALE_WEEKDAYS 모양');
  assert.equal(Number(m[1]), STALE_WEEKDAYS);
});
