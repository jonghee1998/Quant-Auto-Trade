import test from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { TRACK_EXPS, trackCells, trackHighlights, trackTally } from '../lib/labTracks.ts';

const mk = (id, track, status) => ({ id, track, name: `가짜실험${id}`, status, note: '합성' });

test('trackTally(): 지금 기록은 룰 1/1/0, 나머지 0, 합계 1/1/0', () => {
  const t = trackTally();
  assert.deepEqual(t.rows.map((r) => r.track), ['rule', 'ml', 'dl', 'etc']);
  assert.deepEqual(t.rows.map((r) => r.name), ['룰 기반', '머신러닝', '딥러닝', '그 외']);
  assert.deepEqual(t.rows.map((r) => [r.tries, r.promising, r.passed]), [[1, 1, 0], [0, 0, 0], [0, 0, 0], [0, 0, 0]]);
  assert.deepEqual(t.total, { tries: 1, promising: 1, passed: 0 });
});

test('CRITERIA 계좌 줄은 일반 계좌 하나이고 연금저축·ISA가 없다', async () => {
  const { CRITERIA } = await import('../lib/labTracks.ts');
  const row = CRITERIA.find(([k]) => k === '계좌');
  assert.deepEqual(row[1], ['일반 계좌(위탁계좌) 하나', '한국·미국 주식·ETF 모두 거래']);
  const text = row[1].join(' ');
  assert.ok(!text.includes('연금저축') && !text.includes('ISA'));
});

test('CRITERIA 비용·세금 줄은 일반 계좌 세금이고 어디에도 계좌별이 없다', async () => {
  const { CRITERIA } = await import('../lib/labTracks.ts');
  const row = CRITERIA.find(([k]) => k === '비용·세금');
  assert.ok(row[1].includes('일반 계좌 세금 전부 반영'));
  assert.ok(!JSON.stringify(CRITERIA).includes('계좌별'));
});

test('trackTally: 빈 목록이면 모두 0', () => {
  const t = trackTally([]);
  assert.deepEqual(t.total, { tries: 0, promising: 0, passed: 0 });
  assert.ok(t.rows.every((r) => r.tries === 0));
});

test('trackTally·trackCells: 가짜 목록(통과 1·유망 1·탈락 1)', () => {
  const exps = [mk('T1', 'ml', '탈락'), mk('T2', 'ml', '유망'), mk('T3', 'ml', '통과')];
  const t = trackTally(exps);
  assert.deepEqual(t.rows[1], { track: 'ml', name: '머신러닝', tries: 3, promising: 1, passed: 1 });
  assert.deepEqual(t.total, { tries: 3, promising: 1, passed: 1 });
  assert.deepEqual(trackCells('ml', exps), ['', 'hold', 'cand']);
  assert.deepEqual(trackCells('rule', exps), []);
});

test('trackCells·trackHighlights: 통과 먼저, 유망 다음, 탈락 제외, 최대 3개', () => {
  const exps = [mk('A', 'dl', '유망'), mk('B', 'dl', '탈락'), mk('C', 'dl', '통과'), mk('D', 'dl', '유망'), mk('E', 'dl', '유망'), mk('F', 'rule', '통과')];
  assert.deepEqual(trackHighlights('dl', exps).map((e) => e.id), ['C', 'A', 'D']);
  assert.deepEqual(trackHighlights('etc', exps), []);
});

test('TRACK_EXPS: id 겹침 없고 track·status 값 범위 안', () => {
  const ids = TRACK_EXPS.map((e) => e.id);
  assert.equal(new Set(ids).size, ids.length);
  for (const e of TRACK_EXPS) {
    assert.ok(['rule', 'ml', 'dl', 'etc'].includes(e.track), e.id);
    assert.ok(['통과', '유망', '탈락'].includes(e.status), e.id);
  }
});

const BANNED = ['[1, 1, 0]', '시안이에요', '갈래', '가능성', '우리 기준', '이렇게 정한 이유', '다시 배우기', '설계 전', '새 기준 시도', '롤링', '시드', '실험 1개: 유망'];

test('화면 파일: preview 폴더 없고 lab 화면이 labTracks로 계산하며 archive로 링크', () => {
  assert.ok(!existsSync('app/lab/preview'));
  const page = readFileSync('app/lab/page.tsx', 'utf8');
  assert.match(page, /lib\/labTracks/);
  assert.match(page, /trackTally\(/);
  assert.match(page, /trackCells\(/);
  assert.match(page, /trackHighlights\(/);
  assert.match(page, /href="\/lab\/archive"/);
  const routes = readFileSync('scripts/screens/routes.mjs', 'utf8');
  assert.match(routes, /\/lab\/archive/);
  assert.doesNotMatch(routes, /\/lab\/preview/);
  for (const f of ['app/lab/page.tsx', 'lib/labTracks.ts']) {
    const s = readFileSync(f, 'utf8');
    for (const b of BANNED) assert.ok(!s.includes(b), `${f}: 금지 글자 '${b}'`);
  }
});

test('문서: LAB.md·PROJECT_PLAN.md가 새 트랙 기준과 옛 기준을 구분한다', () => {
  for (const f of ['docs/LAB.md', 'docs/PROJECT_PLAN.md']) {
    const s = readFileSync(f, 'utf8');
    assert.match(s, /새 트랙 기준/, `${f}: 새 트랙 기준 구분`);
    assert.match(s, /3년 보유[^\n]*평균[^\n]*세후/, `${f}: 3년 평균 세후 조건`);
    assert.match(s, /옛 기준[^\n]*보관/, `${f}: 옛 기준 보관`);
    assert.match(s, /6개월[^\n]*실제 투입/, `${f}: 모의매매 6개월 후 실제 투입`);
    assert.match(s, /옛 기준 기록에만 적용/, `${f}: 장부·모의 단계는 옛 기준 기록에만`);
    assert.doesNotMatch(s, /요약 문구|줄이지 않/, `${f}: 옛 해석 문구 없음`);
  }
});
