import test from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { TRACK_EXPS, TRACK_TEST_NAMES, mergeExps, trackCells, trackHighlights, trackTally } from '../lib/labTracks.ts';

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

test('trackCells·trackHighlights: 통과 → 유망 → 탈락 순서로 최대 3개', () => {
  const exps = [mk('A', 'dl', '유망'), mk('B', 'dl', '탈락'), mk('C', 'dl', '통과'), mk('D', 'dl', '유망'), mk('E', 'dl', '유망'), mk('F', 'rule', '통과')];
  assert.deepEqual(trackHighlights('dl', exps).map((e) => e.id), ['C', 'A', 'D']);
  assert.deepEqual(trackHighlights('etc', exps), []);
  const ids = (list) => trackHighlights('ml', list.map(([id, status]) => mk(id, 'ml', status))).map((e) => e.id);
  assert.deepEqual(ids([['A', '탈락'], ['B', '유망'], ['C', '통과']]), ['C', 'B', 'A']);
  assert.deepEqual(ids([['A', '탈락'], ['B', '탈락'], ['C', '유망'], ['D', '탈락']]), ['C', 'A', 'B']);
  assert.deepEqual(ids([['A', '탈락'], ['B', '탈락'], ['C', '탈락'], ['D', '탈락']]), ['A', 'B', 'C']);
  assert.deepEqual(ids([['A', '탈락']]), ['A']);
});

test('trackTally: 무효는 시도에만 센다', () => {
  const exps = [mk('A', 'rule', '무효'), mk('B', 'rule', '유망'), mk('C', 'rule', '통과'), mk('D', 'rule', '무효')];
  const t = trackTally(exps);
  assert.deepEqual(t.rows[0], { track: 'rule', name: '룰 기반', tries: 4, promising: 1, passed: 1 });
  assert.deepEqual(t.total, { tries: 4, promising: 1, passed: 1 });
  assert.deepEqual(trackTally([mk('A', 'rule', '무효')]).total, { tries: 1, promising: 0, passed: 0 });
  assert.deepEqual(trackCells('rule', exps), ['', 'hold', 'cand', ''], '무효 칸은 빈 글자');
});

test('trackHighlights: 3개가 차도 무효는 모두 붙는다', () => {
  const full = [mk('A', 'rule', '통과'), mk('B', 'rule', '유망'), mk('C', 'rule', '탈락'), mk('D', 'rule', '탈락')];
  const ids = (list) => trackHighlights('rule', list).map((e) => e.id);
  assert.deepEqual(ids(full), ['A', 'B', 'C']);
  assert.deepEqual(ids([...full, mk('V1', 'rule', '무효'), mk('V2', 'rule', '무효')]), ['A', 'B', 'C', 'V1', 'V2']);
  assert.deepEqual(ids([mk('V1', 'rule', '무효'), ...full]), ['A', 'B', 'C', 'V1'], '무효가 앞에 있어도 뒤에 붙는다');
  assert.deepEqual(ids([mk('V1', 'rule', '무효')]), ['V1']);
  assert.deepEqual(trackHighlights('ml', [...full, mk('V1', 'rule', '무효')]), [], '다른 트랙의 무효는 안 보인다');
});

test('무효가 없으면 기존 결과와 같다', () => {
  const exps = [mk('A', 'dl', '유망'), mk('B', 'dl', '탈락'), mk('C', 'dl', '통과'), mk('D', 'dl', '유망'), mk('E', 'dl', '유망')];
  assert.deepEqual(trackHighlights('dl', exps).map((e) => e.id), ['C', 'A', 'D']);
  assert.deepEqual(trackTally(exps).total, { tries: 5, promising: 3, passed: 1 });
  assert.deepEqual(trackCells('dl', exps), ['hold', '', 'cand', 'hold', 'hold']);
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

const rec = (id, track, status) => ({ id, track, name: `가짜실험${id}`, status, note: '합성' });

test('mergeExps: record가 null이면 null', () => {
  assert.equal(mergeExps(null), null);
  assert.equal(mergeExps(null, [mk('T1', 'ml', '통과')]), null);
});

test('mergeExps: 빈 목록이면 지금 기록 그대로 1/1/0', () => {
  assert.deepEqual(mergeExps([]), TRACK_EXPS);
  assert.deepEqual(trackTally(mergeExps([])).total, { tries: 1, promising: 1, passed: 0 });
});

test('mergeExps: TK_RULE_1이 있으면 R21_V1_VMT가 빠져 한 번만 센다', () => {
  assert.equal(TRACK_EXPS.find((e) => e.id === 'R21_V1_VMT').remeasuredAs, 'TK_RULE_1');
  const one = mergeExps([rec('TK_RULE_1', 'rule', '탈락')]);
  assert.deepEqual(one.map((e) => e.id), ['TK_RULE_1']);
  assert.deepEqual(trackTally(one).total, { tries: 1, promising: 0, passed: 0 });
  // 다른 테스트만 있으면 옛 기록은 남고, 손으로 적은 줄이 앞에 온다
  const other = mergeExps([rec('TK_RULE_2', 'rule', '탈락'), rec('TK_ML_1', 'ml', '유망')]);
  assert.deepEqual(other.map((e) => e.id), ['R21_V1_VMT', 'TK_RULE_2', 'TK_ML_1']);
  assert.deepEqual(trackTally(other).rows.map((r) => [r.tries, r.promising, r.passed]), [[2, 1, 0], [1, 1, 0], [0, 0, 0], [0, 0, 0]]);
});

test('mergeExps: 손으로 적은 같은 id의 통과가 이기고 입력은 그대로', () => {
  const hand = [{ ...mk('OLD1', 'rule', '유망'), remeasuredAs: 'TK_RULE_901' }, mk('TK_ML_901', 'ml', '통과')];
  const record = [rec('TK_RULE_901', 'rule', '유망'), rec('TK_ML_901', 'ml', '유망'), rec('TK_ML_902', 'ml', '탈락')];
  const before = JSON.stringify([record, hand, TRACK_EXPS]);
  const out = mergeExps(record, hand);
  assert.deepEqual(out.map((e) => [e.id, e.status]), [['TK_ML_901', '통과'], ['TK_RULE_901', '유망'], ['TK_ML_902', '탈락']]);
  assert.deepEqual(trackTally(out).total, { tries: 3, promising: 1, passed: 1 });
  mergeExps(record).push(rec('TK_ML_903', 'ml', '탈락'));
  mergeExps([]).push(rec('TK_ML_903', 'ml', '탈락'));
  assert.equal(JSON.stringify([record, hand, TRACK_EXPS]), before);
  // 다시 잰 기록이 있어 빠지는 옛 줄은 같은 id의 DB 줄까지 지우지 않는다
  const old = [{ ...mk('TK_RULE_901', 'rule', '통과'), remeasuredAs: 'TK_RULE_902' }];
  assert.deepEqual(mergeExps([rec('TK_RULE_901', 'rule', '유망'), rec('TK_RULE_902', 'rule', '탈락')], old).map((e) => [e.id, e.status]), [['TK_RULE_901', '유망'], ['TK_RULE_902', '탈락']]);
});

test('TRACK_EXPS의 TK_ 줄은 통과만, TRACK_TEST_NAMES 키 모양', () => {
  // 시도·유망은 DB experiments에서 나온다. 손으로 적는 새 기준 테스트는 사람이 확인한 '통과'뿐이다.
  const wrong = (exps) => exps.filter((e) => e.id.startsWith('TK_') && e.status !== '통과').map((e) => e.id);
  assert.deepEqual(wrong(TRACK_EXPS), []);
  assert.deepEqual(wrong([mk('TK_ML_901', 'ml', '유망'), mk('TK_ML_902', 'ml', '통과'), mk('R21_V1_VMT', 'rule', '유망')]), ['TK_ML_901']);
  assert.ok(Object.keys(TRACK_TEST_NAMES).length >= 14);
  for (const [id, name] of Object.entries(TRACK_TEST_NAMES)) {
    assert.match(id, /^TK_(RULE|ML|DL|ETC)_[0-9]+$/);
    assert.ok(name.trim(), id);
  }
});

test('실험실 화면: DB 기록을 읽고, 못 읽으면 숫자를 꾸미지 않는다', () => {
  const page = readFileSync('app/lab/page.tsx', 'utf8');
  assert.match(page, /export const dynamic = 'force-dynamic'/);
  assert.match(page, /export default async function/);
  assert.equal(page.split('mergeExps(await getTrackRecord())').length - 1, 1, '한 번만 읽는다');
  assert.doesNotMatch(page, /trackTally\(\s*\)/);
  assert.doesNotMatch(page, /track(Cells|Highlights)\(c\.id\s*\)/);
  assert.match(page, /trackTally\(exps \?\? TRACK_EXPS\)/);
  assert.match(page, /trackCells\(c\.id, exps\)/);
  assert.match(page, /trackHighlights\(c\.id, exps\)/);
  assert.match(page, /exps \? v : '–'/);
  assert.equal(page.split('실험 기록을 확인하지 못했어요.').length - 1, 1, '문구 상수 하나');
  assert.match(page, /\{!exps && <div className="sub"[^>]*>\{NO_RECORD\}<\/div>\}/, '표 아래 안내');
  assert.match(page, /: <div className="sub">\{exps \? '새 기준 실험 없음' : NO_RECORD\}<\/div>/, '카드의 네모 칸 자리');
  assert.match(page, /시도 \{shown\(n\.tries\)\} · 유망 \{shown\(n\.promising\)\} · 통과 \{n\.passed\}/);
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
