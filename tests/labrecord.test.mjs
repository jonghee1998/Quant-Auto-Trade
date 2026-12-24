// 트랙 화면의 시도·유망(lib/labRecordView.ts 순수 함수·상수 SQL). 가짜 테스트 id(9xx번)와 가짜 값만 쓴다(인터넷·DB 없음).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { register } from 'node:module';
import { fileURLToPath } from 'node:url';
import { EXPECTED_COMBOS, TRACK_RECORD_SQL, isPromising, recordExps } from '../lib/labRecordView.ts';
import { TRACK_TEST_NAMES } from '../lib/labTracks.ts';

const read = (p) => readFileSync(fileURLToPath(new URL(p, import.meta.url)), 'utf8');
const squash = (s) => s.replace(/\s+/g, ' ').trim();
const noComments = (s) => s.split('\n').filter((l) => !l.trim().startsWith('--')).join('\n');

const GOOD = 0.5;
const BAD = -0.5;
const KNOBS = ['aa_m', 'bb_m'];
const RULE_CELLS = [['M', 'rule'], ['Q', 'rule']];
const MODEL_CELLS = ['M', 'Q'].flatMap((r) => ['all', 'y10', 'y5'].map((t) => [r, t]));

/** 탐색 조합 하나: 기본 줄 + 조절값마다 이웃 lo·hi */
function cell(id, [rebal, train], { mean = GOOD, near = GOOD, knobs = KNOBS } = {}) {
  const base = { strategy: `${id}_${rebal}_${train}`, period: 'disc', test_id: id, rebal, train, neighbor: null, knobs: knobs.length, mean, clean: true };
  const around = knobs.flatMap((k) => ['lo', 'hi'].map((side) => ({ ...base, strategy: `${base.strategy}_${k}_${side}`, neighbor: `${k}_${side}`, mean: near })));
  return [base, ...around];
}
/** 조합 목록 전체. good개는 유망, 나머지는 평균이 음수 */
const disc = (id, cells, good = cells.length) => cells.flatMap((c, i) => cell(id, c, i < good ? {} : { mean: BAD }));
const rule = (id = 'TK_RULE_901', good = 2) => disc(id, RULE_CELLS, good);
const oos = (id, tag, [rebal, train], mean, clean = true) => ({
  strategy: `${id}_OOS_${tag}_${rebal}_${train}`, period: tag === 'KR' ? 'oos_kr' : 'oos_us', test_id: id, rebal: null, train: null, neighbor: null, knobs: 2, mean, clean,
});
/** strategy가 맞는 줄만 고친 새 목록 */
const patch = (rows, strategy, o) => {
  assert.ok(rows.some((r) => r.strategy === strategy), `고칠 줄이 없음: ${strategy}`);
  return rows.map((r) => (r.strategy === strategy ? { ...r, ...o } : r));
};
const only = (rows) => {
  const out = recordExps(rows);
  assert.equal(out.length, 1);
  return out[0];
};

test('isPromising: 공용 입력 표의 기대값과 같다', () => {
  const { cases } = JSON.parse(read('./fixtures/track_promising.json'));
  assert.ok(cases.length >= 10);
  for (const c of cases) assert.equal(isPromising(c.mean, c.neighbors), c.expect, c.name);
});

test('isPromising: 숫자 글자·bool·빈 값은 수가 아니다', () => {
  for (const v of ['0.5', '', '  ', true, null, undefined, NaN, Infinity, {}, [1]]) {
    assert.equal(isPromising(v, [GOOD, GOOD]), false, `평균 ${String(v)}`);
    assert.equal(isPromising(GOOD, [GOOD, v]), false, `이웃 ${String(v)}`);
  }
  assert.equal(isPromising(GOOD, 'abc'), false);
  assert.equal(isPromising(GOOD, undefined), false);
});

test('recordExps: 유망·탈락, 조합 6개·이웃 24개도 시도는 1', () => {
  const ml = disc('TK_ML_901', MODEL_CELLS, 1);
  assert.equal(ml.filter((r) => r.neighbor).length, 24);
  assert.deepEqual(recordExps(ml), [{ id: 'TK_ML_901', track: 'ml', name: 'ML_901', status: '유망', note: '탐색 조합 6개 중 1개 유망 · 검증 전' }]);
  const lost = only(disc('TK_ETC_901', MODEL_CELLS, 0));
  assert.deepEqual([lost.track, lost.status], ['etc', '탈락']);
  // 평균은 0보다 커도 이웃이 나쁘면 유망이 아니다
  assert.equal(only(RULE_CELLS.flatMap((c) => cell('TK_RULE_901', c, { near: BAD }))).status, '탈락');
  // 구간 0개(평균 null, 오류 없음)는 잰 결과다
  assert.equal(only(RULE_CELLS.flatMap((c) => cell('TK_RULE_901', c, { mean: null, near: null }))).status, '탈락');
});

test('recordExps: 계산 오류·모자란 이웃·knobs 없음은 확정하지 않는다', () => {
  const base = 'TK_RULE_901_M_rule';
  const near = `${base}_aa_m_lo`;
  assert.equal(recordExps(rule()).length, 1);
  assert.deepEqual(recordExps(patch(rule(), base, { clean: false, mean: null })), [], '기본 줄 오류');
  assert.deepEqual(recordExps(patch(rule(), base, { clean: null })), [], '오류 칸을 모름');
  assert.deepEqual(recordExps(patch(rule(), near, { clean: false, mean: null })), [], '이웃 하나 오류');
  assert.deepEqual(recordExps(rule().filter((r) => r.strategy !== near)), [], '이웃 하나 모자람');
  assert.deepEqual(recordExps(patch(rule(), base, { knobs: null })), [], 'knobs null');
  assert.deepEqual(recordExps(patch(rule(), base, { knobs: 1 })), [], '이웃이 2×knobs개보다 많음');
  assert.deepEqual(recordExps(rule().filter((r) => r.strategy !== base)), [], '이웃만 있고 기본 줄이 없는 조합');
  assert.deepEqual(recordExps(rule().filter((r) => r.neighbor)), [], '기본 줄이 하나도 없음');
});

test('recordExps: 조절값 개수를 모르면(null·글자) 이웃 수와 상관없이 확정하지 않는다', () => {
  const bare = rule().filter((r) => !r.neighbor);
  assert.equal(bare.length, 2);
  assert.deepEqual(recordExps(bare.map((r) => ({ ...r, knobs: null }))), [], 'knobs null이고 이웃도 0개');
  assert.deepEqual(recordExps(rule().map((r) => ({ ...r, knobs: null }))), [], 'knobs null이고 이웃 4개');
  for (const knobs of ['2', 2.5, undefined]) assert.deepEqual(recordExps(rule().map((r) => ({ ...r, knobs }))), [], `knobs ${JSON.stringify(knobs)}`);
  // 조절값이 정말 0개면 이웃 0개로 다 모인 것이다(이웃이 없으니 유망은 아님)
  assert.equal(only(bare.map((r) => ({ ...r, knobs: 0 }))).status, '탈락');
});

test('recordExps: strategy 이름이 자기 칸과 맞지 않는 줄은 건너뛴다', () => {
  const id = 'TK_RULE_901';
  const want = recordExps(rule());
  // 탐색: 기본 줄 이름이 rebal과 다름 / 이웃 줄 이름 끝이 neighbor와 다름 → 그 줄이 빠져 조합이 덜 모인다
  assert.deepEqual(recordExps(patch(rule(), `${id}_Q_rule`, { strategy: `${id}_X_rule` })), [], '기본 줄 이름');
  assert.deepEqual(recordExps(patch(rule(), `${id}_Q_rule_aa_m_lo`, { strategy: `${id}_Q_rule_zz_m_lo` })), [], '이웃 줄 이름');
  // 검증: 다른 테스트의 이름으로 시작하는 줄은 이 테스트의 검증 기록이 아니다
  const others = RULE_CELLS.map((c) => ({ ...oos('TK_RULE_902', 'US_BOWL', c, BAD), test_id: id }));
  assert.deepEqual(others.map((r) => r.strategy), ['TK_RULE_902_OOS_US_BOWL_M_rule', 'TK_RULE_902_OOS_US_BOWL_Q_rule']);
  assert.deepEqual(recordExps([...rule(), ...others]), want);
  assert.match(want[0].note, / · 검증 전$/);
});

test('recordExps 확정 규칙: 다른 조합의 오류·덜 모인 조합이면 시도에 세지 않는다', () => {
  // M 조합은 유망한데 Q 조합의 기본 줄·이웃 줄에 오류
  assert.deepEqual(recordExps(patch(rule('TK_RULE_901', 1), 'TK_RULE_901_Q_rule', { clean: false })), []);
  assert.deepEqual(recordExps(patch(rule('TK_RULE_901', 1), 'TK_RULE_901_Q_rule_bb_m_hi', { clean: false })), []);
  assert.deepEqual(recordExps(patch(disc('TK_ML_901', MODEL_CELLS), 'TK_ML_901_Q_y5_aa_m_hi', { clean: false })), []);
  // 덜 모임: 유망이 있든 없든
  for (const good of [0, 1]) {
    assert.deepEqual(recordExps(disc('TK_DL_901', MODEL_CELLS.slice(0, 1), good)), [], `딥러닝 1/6 유망 ${good}`);
    assert.deepEqual(recordExps(disc('TK_RULE_901', RULE_CELLS.slice(0, 1), good)), [], `룰 1/2 유망 ${good}`);
  }
  for (const [track, id] of [['ml', 'TK_ML_901'], ['dl', 'TK_DL_901'], ['etc', 'TK_ETC_901']]) {
    assert.deepEqual(recordExps(disc(id, MODEL_CELLS.slice(0, 5))), [], `${id} 5/6`);
    assert.deepEqual(recordExps(disc(id, MODEL_CELLS.slice(0, 2))), [], `${id} 2/6`);
    assert.deepEqual(recordExps(disc(id, MODEL_CELLS)).map((e) => e.track), [track], `${id} 6/6`);
  }
  assert.equal(recordExps(rule()).length, 1, '룰 2/2');
  assert.deepEqual(recordExps(disc('TK_RULE_901', MODEL_CELLS)), [], '룰은 조합 2개일 때만');
  assert.deepEqual(EXPECTED_COMBOS, { rule: 2, ml: 6, dl: 6, etc: 6 });
  // 빠진 테스트는 옆 테스트에 영향을 주지 않는다
  assert.deepEqual(recordExps([...rule(), ...disc('TK_DL_901', MODEL_CELLS.slice(0, 1))]).map((e) => e.id), ['TK_RULE_901']);
});

test('recordExps: 검증 기록이 있는 테스트의 유망·탈락', () => {
  const id = 'TK_RULE_901';
  const [m, q] = RULE_CELLS;
  const status = (...rows) => only([...rule(), ...rows]).status;
  assert.equal(status(oos(id, 'US_BOWL', m, BAD), oos(id, 'US_BOWL', q, BAD)), '탈락', '유망 조합이 모두 짐');
  assert.equal(status(oos(id, 'US_BOWL', m, 0), oos(id, 'KR', q, BAD)), '탈락', '평균 정확히 0도 진 것, 한국 줄도 봄');
  assert.equal(status(oos(id, 'US_BOWL', m, GOOD), oos(id, 'US_ETF', m, BAD), oos(id, 'US_ETF', q, BAD), oos(id, 'US_BOWL', q, null, false)), '탈락', '진 줄이 하나라도 있으면 다른 줄은 상관없음');
  assert.equal(status(oos(id, 'US_BOWL', m, BAD), oos(id, 'US_BOWL', q, GOOD)), '유망', '하나만 짐');
  assert.equal(status(oos(id, 'US_BOWL', m, BAD)), '유망', '하나만 기록됨');
  assert.equal(status(oos(id, 'US_BOWL', m, null, false), oos(id, 'US_BOWL', q, null, false)), '유망', '오류뿐');
  assert.equal(status(oos(id, 'US_BOWL', m, BAD, false), oos(id, 'US_BOWL', q, BAD, false)), '유망', '오류 줄의 평균은 쓰지 않음');
  assert.equal(status(oos(id, 'US_BOWL', m, null), oos(id, 'US_BOWL', q, null)), '유망', '평균을 모르면 진 것이 아님');
  assert.equal(status(...['US_BOWL', 'US_ETF', 'KR'].flatMap((t) => RULE_CELLS.map((c) => oos(id, t, c, GOOD)))), '유망', '모두 0보다 커도 통과로 세지 않음');
  // 유망이 아닌 조합(Q)의 검증 줄은 판정에 쓰지 않는다
  assert.equal(only([...rule(id, 1), oos(id, 'US_BOWL', q, BAD)]).status, '유망');
  assert.equal(only([...rule(id, 1), oos(id, 'US_BOWL', m, BAD)]).status, '탈락');
  // 확정 안 된 테스트는 검증 줄이 있어도 나오지 않는다
  assert.deepEqual(recordExps([...disc(id, [m]), oos(id, 'US_BOWL', m, BAD)]), []);
  // 탐색 줄 없이 검증 줄만
  assert.deepEqual(recordExps([oos(id, 'US_BOWL', m, BAD)]), []);
});

test('recordExps note: 여섯 가지 문구', () => {
  const id = 'TK_ML_901';
  const five = disc(id, MODEL_CELLS, 5);
  const note = (...rows) => only([...five, ...rows]).note;
  const waiting = '탐색 조합 6개 중 5개 유망 · 검증 기록 있음, 통과 확인 전';
  assert.equal(note(), '탐색 조합 6개 중 5개 유망 · 검증 전');
  const open = [
    note(...MODEL_CELLS.map((c) => oos(id, 'US_BOWL', c, null, false))),
    note(...MODEL_CELLS.map((c) => oos(id, 'US_BOWL', c, GOOD))),
    note(oos(id, 'US_BOWL', MODEL_CELLS[0], BAD)),
  ];
  assert.deepEqual(open, [waiting, waiting, waiting]);
  for (const s of open) assert.ok(!s.includes('측정 완료') && !s.includes('통과 없음'), s);
  assert.equal(note(...MODEL_CELLS.slice(0, 5).map((c) => oos(id, 'US_BOWL', c, BAD))), '탐색 조합 6개 중 5개 유망 · 검증에서 통과 없음');
  assert.equal(only(disc(id, MODEL_CELLS, 0)).note, '탐색 조합 6개 중 0개 유망');
});

test('recordExps: 틀린 줄이 섞여도 나머지는 그대로 나온다', () => {
  const good = [...rule(), ...disc('TK_ML_901', MODEL_CELLS, 0)];
  const want = recordExps(good);
  assert.equal(want.length, 2);
  const broken = [
    null, undefined, 7, 'TK_RULE_902_M_rule', [], {},
    ...rule('TK_RULE_902').map((r) => ({ ...r, test_id: null })),
    ...rule('TK_RULE_903').map((r) => ({ ...r, test_id: 903 })),
    ...rule('TK_FOO_1'), ...rule('TK_RULE_X'), ...rule('XTK_RULE_1'), ...rule('TK_RULE_904 '),
    ...rule('TK_RULE_905').map((r) => ({ ...r, strategy: null })),
    ...rule('TK_RULE_906').map((r) => ({ ...r, period: 'dev' })),
    ...rule('TK_RULE_907').map((r) => ({ ...r, mean: '0.5' })),
    ...rule('TK_RULE_908').map((r) => ({ ...r, rebal: null })),
    { ...oos('TK_RULE_901', 'US_BOWL', RULE_CELLS[0], BAD), strategy: 'TK_RULE_901_OOS_FAKE_M_rule' },
  ];
  assert.deepEqual(recordExps([...broken, ...good]), want);
  assert.deepEqual(recordExps(good.flatMap((r, i) => [r, broken[i % broken.length]])), want);
  assert.deepEqual(recordExps(broken), []);
  for (const v of [null, undefined, {}, 'rows', 3, []]) assert.deepEqual(recordExps(v), []);
});

test('recordExps: 이름 없는 id는 TK_를 뺀 글자', () => {
  assert.equal(TRACK_TEST_NAMES.TK_RULE_901, undefined);
  assert.equal(only(rule()).name, 'RULE_901');
  assert.equal(only(rule('TK_RULE_1')).name, '가치·모멘텀·추세 순위');
});

test('recordExps: 잠금 줄은 검증한 것으로 세지 않는다', () => {
  const lock = { strategy: 'TK_RULE_901_OOS_LOCK', period: 'oos_us', test_id: null, rebal: null, train: null, neighbor: null, knobs: null, mean: null, clean: false };
  const want = recordExps(rule());
  assert.match(want[0].note, / · 검증 전$/);
  for (const row of [lock, { ...lock, test_id: 'TK_RULE_901' }, { ...lock, test_id: 'TK_RULE_901', clean: true, mean: BAD }]) {
    assert.deepEqual(recordExps([...rule(), row]), want);
    assert.deepEqual(recordExps([row]), []);
  }
});

test('recordExps: 트랙 순서·번호 순, 줄 순서와 상관없음', () => {
  const rows = [
    ...disc('TK_ETC_901', MODEL_CELLS), ...disc('TK_DL_901', MODEL_CELLS), ...disc('TK_ML_910', MODEL_CELLS), ...disc('TK_ML_92', MODEL_CELLS),
    ...rule(), oos('TK_RULE_901', 'US_BOWL', RULE_CELLS[0], BAD), oos('TK_RULE_901', 'US_BOWL', RULE_CELLS[1], BAD),
  ];
  const out = recordExps(rows);
  assert.deepEqual(out.map((e) => e.id), ['TK_RULE_901', 'TK_ML_92', 'TK_ML_910', 'TK_DL_901', 'TK_ETC_901']);
  assert.equal(out[0].status, '탈락');
  const before = JSON.stringify(rows);
  assert.deepEqual(recordExps([...rows].reverse()), out);
  assert.equal(JSON.stringify(rows), before);
});

test('SQL 한 벌: tests/db/55 복사본이 상수 문장과 같다', () => {
  const db = squash(noComments(read('./db/55_track_record.test.sql')));
  const sql = squash(TRACK_RECORD_SQL);
  assert.ok(sql.length > 200 && db.includes(`${sql};`), 'TRACK_RECORD_SQL 복사본이 다르다');
  assert.ok(!/\$\d/.test(sql) && !/now\(\)/i.test(sql));
  assert.match(sql, /^select distinct on \(strategy\) /);
  assert.match(sql, / order by strategy, id desc$/);
  assert.ok(sql.includes("strategy not like '%!_LOCK' escape '!'"), '잠금 줄 조건(oneshot.NOT_LOCK)');
  assert.ok(read('../quant/kr/oneshot.py').includes(`NOT_LOCK = "strategy not like '%!_LOCK' escape '!'"`));
  // 전송량: 긴 글자 칸과 params·metrics 통째는 읽지 않는다
  for (const col of ['hypothesis', 'data_version', 'code_version', 'created_at', '*,', 'select *']) assert.ok(!sql.includes(col), col);
  assert.ok(!/\b(params|metrics)\b(?!->)/.test(sql), 'params·metrics 전체');
});

test('getTrackRecord: 읽은 값은 캐시하고, 못 읽으면 null이며 담지 않고 원문을 찍지 않는다', async (t) => {
  // 'server-only'는 빈 모듈로, DB 드라이버는 가짜로 바꿔 실제 함수를 돌린다(tests/edgeCache.test.mjs의 방식, 인터넷·DB 없음)
  register('data:text/javascript,' + encodeURIComponent(`export async function resolve(s, c, n) {
    if (s === 'server-only') return { url: 'data:text/javascript,', shortCircuit: true };
    if (s === '@neondatabase/serverless') return { url: 'data:text/javascript,export const neon = () => globalThis.__fakeTrackSql;', shortCircuit: true };
    return n(/^\\.\\.?\\/[\\w/]+$/.test(s) ? s + '.ts' : s, c);
  }`));
  const { getTrackRecord } = await import('../lib/labRecord.ts');
  const { memoClear } = await import('../lib/memo.ts');
  const { SHARED_TTL_MS } = await import('../lib/edgeCache.ts');
  const had = process.env.DATABASE_URL;
  t.after(() => {
    delete globalThis.__fakeTrackSql;
    if (had === undefined) delete process.env.DATABASE_URL; else process.env.DATABASE_URL = had;
    memoClear();
  });
  const logs = [];
  t.mock.method(console, 'error', (...a) => logs.push(a.join(' ')));
  t.mock.timers.enable({ apis: ['Date'], now: 1_000_000 });
  const asked = [];
  let answer = async () => rule();
  globalThis.__fakeTrackSql = { query: async (sql) => { asked.push(sql); return answer(); } };
  memoClear();

  delete process.env.DATABASE_URL;
  assert.equal(await getTrackRecord(), null, 'DATABASE_URL 없음');
  assert.deepEqual([asked.length, logs.length], [0, 0]);

  process.env.DATABASE_URL = 'TEST01';
  const secret = 'FAKE-SECRET-TEXT';
  answer = async () => { throw new TypeError(secret); };
  assert.equal(await getTrackRecord(), null, '읽기 실패');
  assert.equal(logs.length, 1);
  assert.ok(logs[0].includes('TypeError') && !logs[0].includes(secret), '종류 이름만 찍는다');
  answer = async () => undefined;
  assert.equal(await getTrackRecord(), null, '목록이 아닌 응답은 0줄이 아니라 모름');

  answer = async () => rule();
  const first = await getTrackRecord();
  assert.deepEqual(first, recordExps(rule()), '앞의 실패는 담기지 않았다');
  const n = asked.length;
  assert.deepEqual(await getTrackRecord(), first);
  assert.equal(asked.length, n, '두 번째는 DB를 읽지 않는다');
  assert.ok(asked.every((q) => q === TRACK_RECORD_SQL));

  // 값이 있다가 기한이 지난 뒤 읽기가 실패하면 옛 숫자로 꾸미지 않는다
  t.mock.timers.setTime(1_000_000 + SHARED_TTL_MS);
  answer = async () => { throw new Error(secret); };
  assert.equal(await getTrackRecord(), null);
  answer = async () => [];
  assert.deepEqual(await getTrackRecord(), [], '0줄은 읽은 것이다');
});

test('모듈 경계: labRecord.ts는 server-only·공유 캐시, labRecordView.ts는 환경변수 없음', () => {
  const view = read('../lib/labRecordView.ts');
  const srv = read('../lib/labRecord.ts');
  assert.ok(!view.includes('server-only') && !view.includes('process.env') && !/Date\.now|new Date/.test(view));
  assert.ok(srv.trimStart().startsWith("import 'server-only';"));
  assert.ok(srv.includes("shared('labtrack', 60_000, readTrackRecord, (v) => v !== null)"), '공유 캐시, 실패(null)는 담지 않음');
  assert.ok(srv.includes('.query(TRACK_RECORD_SQL)'));
  assert.match(srv, /if \(!url\) return null;/);
  assert.match(srv, /catch \(e\) \{\s*console\.error\('getTrackRecord: DB 읽기 실패', e instanceof Error \? e\.name : 'unknown'\);\s*return null;/);
  assert.ok(!/\.message|\.stack|String\(e\)/.test(srv), '오류 메시지 원문을 찍지 않는다');
  assert.equal(srv.split('console.').length - 1, 1);
});
