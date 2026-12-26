// 트랙 화면의 시도·유망(lib/labRecordView.ts 순수 함수·상수 SQL). 가짜 테스트 id(9xx번)와 가짜 값만 쓴다(인터넷·DB 없음).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { register } from 'node:module';
import { fileURLToPath } from 'node:url';
import { EXPECTED_COMBOS, TRACK_RECORD_SQL, TRACK_VERDICT_SQL, isPromising, recordExps } from '../lib/labRecordView.ts';
import { TRACK_TEST_NAMES, trackTally } from '../lib/labTracks.ts';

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

/** 판정이 붙기 전의 세 가지 상태: 검증 전 / 검증 기록 있음 / 검증에서 통과 없음 */
const STAGES = {
  '검증 전': (id) => disc(id, MODEL_CELLS, 5),
  '검증 기록 있음': (id) => [...disc(id, MODEL_CELLS, 5), oos(id, 'US_BOWL', MODEL_CELLS[0], GOOD)],
  '검증에서 통과 없음': (id) => [...disc(id, MODEL_CELLS, 5), ...MODEL_CELLS.slice(0, 5).map((c) => oos(id, 'US_BOWL', c, BAD))],
};

test('recordExps 판정: 탈락이면 note가 바뀌고 보류·후보면 그대로다', () => {
  const id = 'TK_ML_901';
  for (const [name, rows] of Object.entries(STAGES)) {
    const plain = recordExps(rows(id));
    assert.ok(plain[0].note.startsWith('탐색 조합 6개 중 5개 유망 · 검증'), name);
    assert.deepEqual(recordExps(rows(id), [{ test_id: id, verdict: '탈락' }]), [{ ...plain[0], status: '탈락', note: '탐색 조합 6개 중 5개 유망 · 판정 탈락' }], name);
    for (const verdict of ['보류', '후보']) assert.deepEqual(recordExps(rows(id), [{ test_id: id, verdict }]), plain, `${name} ${verdict}`);
    assert.deepEqual(recordExps(rows(id), []), plain, name);
  }
  // 탐색에서 이미 떨어진 테스트, 다른 테스트의 판정
  assert.deepEqual(only(disc(id, MODEL_CELLS, 0)).note, '탐색 조합 6개 중 0개 유망');
  assert.equal(recordExps(disc(id, MODEL_CELLS, 0), [{ test_id: id, verdict: '탈락' }])[0].note, '탐색 조합 6개 중 0개 유망 · 판정 탈락');
  const two = recordExps([...rule(), ...disc(id, MODEL_CELLS)], [{ test_id: id, verdict: '탈락' }]);
  assert.deepEqual(two.map((e) => [e.id, e.status]), [['TK_RULE_901', '유망'], [id, '탈락']]);
});

test('recordExps 판정: 확정 안 된 테스트나 기록에 없는 테스트는 판정이 있어도 나오지 않는다', () => {
  for (const verdict of ['탈락', '보류', '후보']) {
    const verdicts = [{ test_id: 'TK_DL_901', verdict }, { test_id: 'TK_ETC_901', verdict }];
    assert.deepEqual(recordExps(disc('TK_DL_901', MODEL_CELLS.slice(0, 5)), verdicts), []);
    assert.deepEqual(recordExps([], verdicts), []);
    assert.deepEqual(recordExps(rule(), verdicts), recordExps(rule()));
  }
});

test('recordExps 판정: 틀린 판정 줄이 섞여도 예외 없이 그 줄만 건너뛴다', () => {
  const rows = [...rule(), ...disc('TK_ML_901', MODEL_CELLS)];
  const broken = [null, undefined, 7, 'TK_RULE_901', [], {}, { verdict: '탈락' }, { test_id: null, verdict: '탈락' }, { test_id: 901, verdict: '탈락' },
    { test_id: 'TK_RULE_901' }, { test_id: 'TK_RULE_901', verdict: null }, { test_id: 'TK_RULE_901', verdict: '모름' }, { test_id: 'TK_RULE_901', verdict: ['탈락'] },
    { test_id: 'TK_RULE_901 ', verdict: '탈락' }];
  assert.deepEqual(recordExps(rows, broken), recordExps(rows));
  const good = { test_id: 'TK_ML_901', verdict: '탈락' };
  for (const list of [[...broken, good], [good, ...broken]]) assert.deepEqual(recordExps(rows, list).map((e) => e.status), ['유망', '탈락']);
  for (const v of [null, {}, 'rows', 3]) assert.deepEqual(recordExps(rows, v), recordExps(rows));
});

/** TRACK_VERDICT_SQL과 같은 규칙: '판정 불가'를 빼고 테스트마다 번호가 가장 큰 판정 */
function lastVerdicts(rows) {
  const last = new Map();
  for (const r of rows) if (r.verdict !== '판정 불가' && !(last.get(r.test_id)?.issue > r.issue)) last.set(r.test_id, r);
  return [...last.values()].map(({ test_id, verdict }) => ({ test_id, verdict }));
}

test('판정 기록과 화면 숫자: scripts/lab_verdicts.json대로 세면 시도 13·유망 6·통과 0', () => {
  const file = JSON.parse(read('../scripts/lab_verdicts.json'));
  const verdicts = lastVerdicts(file);
  assert.deepEqual(lastVerdicts([...file].reverse()).map((v) => `${v.test_id}=${v.verdict}`).sort(), verdicts.map((v) => `${v.test_id}=${v.verdict}`).sort());
  assert.equal(verdicts.length, 13);
  const rows = verdicts.flatMap(({ test_id }) => disc(test_id, test_id.startsWith('TK_RULE_') ? RULE_CELLS : MODEL_CELLS));
  assert.deepEqual(trackTally(recordExps(rows)).total, { tries: 13, promising: 13, passed: 0 });
  const exps = recordExps(rows, verdicts);
  const tally = trackTally(exps);
  assert.deepEqual(tally.rows.map((r) => [r.track, r.tries, r.promising, r.passed]), [['rule', 3, 2, 0], ['ml', 4, 0, 0], ['dl', 5, 3, 0], ['etc', 1, 1, 0]]);
  assert.deepEqual(tally.total, { tries: 13, promising: 6, passed: 0 });
  const fallen = verdicts.filter((v) => v.verdict === '탈락').map((v) => v.test_id).sort();
  assert.deepEqual(fallen, ['TK_DL_1', 'TK_DL_3', 'TK_ML_1', 'TK_ML_2', 'TK_ML_3', 'TK_ML_5', 'TK_RULE_3']);
  assert.deepEqual(exps.filter((e) => e.status === '탈락').map((e) => e.id).sort(), fallen);
});

test('SQL 한 벌: tests/db/56 복사본이 TRACK_VERDICT_SQL과 같다', () => {
  const file = read('./db/56_lab_verdicts.test.sql');
  assert.equal(TRACK_VERDICT_SQL, "select distinct on (test_id) test_id, verdict from lab_verdicts where verdict <> '판정 불가' order by test_id, issue desc");
  assert.ok(squash(noComments(file)).includes(`create temp table t56 as ${TRACK_VERDICT_SQL};`), 'TRACK_VERDICT_SQL 복사본이 다르다');
  assert.ok(file.includes('\\ir ../../db/migrations/0015_lab_verdicts.sql'), '마이그레이션 다시 적용');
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
  assert.ok(!/\b(params|metrics)\b(?!->| \? 'void')/.test(sql), 'params·metrics 전체(키 있는지 묻는 metrics ? \'void\'만 허용)');
  // 추세선 돌파: oos_mix는 무효 표시나 _OOS2_ 이름이 있는 줄만, 평균은 보내지 않고, void 칸이 있다
  assert.ok(sql.includes("period = 'oos_mix' and (metrics ? 'void' or strategy like '%!_OOS2!_%' escape '!')"), '무효·다시 잰 줄 조건');
  assert.ok(sql.includes("case when period = 'oos_mix' then null else metrics->'mean' end as mean"), 'oos_mix 평균은 null');
  assert.ok(sql.includes("(period = 'oos_mix' and metrics ? 'void') as void"), 'void 칸');
  assert.ok(!sql.includes("period in ('disc', 'oos_us', 'oos_kr', 'oos_mix')"), '통합 바구니 oos_mix를 통째로 읽지 않는다');
});

/** 무효 7줄(첫 확인), 다시 잰 7줄. mean은 화면으로 안 오지만 일부러 양수를 넣어 무시하는지 본다 */
const PLATES = ['P', 'PA', 'PB', 'H', 'S', 'W_M', 'W_Q'];
const mix = (id, key, voidFlag, mean = GOOD) => PLATES.map((p) => ({ strategy: `${id}${key}_${p}`, period: 'oos_mix', test_id: id, rebal: null, train: null, neighbor: null, knobs: null, mean, clean: true, void: voidFlag }));
const voided = (id = 'TK_RULE_10', mean = GOOD) => mix(id, '_OOS', true, mean);
const redone = (id = 'TK_RULE_10') => mix(id, '_OOS2', false, null);
const VOID = '계산 오류로 무효(미래 정보)';

test('recordExps 무효: 무효 줄만 있으면 상태 무효 하나', () => {
  for (const mean of [GOOD, BAD, null]) {
    const out = recordExps(voided('TK_RULE_10', mean));
    assert.deepEqual(out, [{ id: 'TK_RULE_10', track: 'rule', name: '미국 주식 추세선 돌파', status: '무효', note: VOID }], `평균 ${mean}`);
    assert.deepEqual(trackTally(out).total, { tries: 1, promising: 0, passed: 0 });
  }
  // 줄이 7개보다 적어도 한 줄이라도 있으면 무효 하나
  assert.equal(recordExps(voided().slice(0, 1)).length, 1);
  // 두 id가 따로 나온다
  assert.deepEqual(recordExps([...voided('TK_RULE_11'), ...voided('TK_RULE_10')]).map((e) => [e.id, e.status]), [['TK_RULE_10', '무효'], ['TK_RULE_11', '무효']]);
  // 탐색 줄이 다 모인 테스트에 무효 줄이 있어도 무효 하나(유망으로 세지 않음)
  const both = recordExps([...rule('TK_RULE_10'), ...voided('TK_RULE_10')]);
  assert.deepEqual(both.map((e) => [e.status, e.note]), [['무효', VOID]]);
});

test('recordExps 무효: _OOS2_ 줄이 있으면 판정 전 문구, 판정이 있으면 판정 문구', () => {
  const rows = [...voided(), ...redone()];
  assert.deepEqual(recordExps(rows).map((e) => [e.status, e.note]), [['무효', `첫 확인은 ${VOID} · 다시 잰 기록 있음, 판정 전`]]);
  const withVerdict = (verdict) => recordExps(rows, [{ test_id: 'TK_RULE_10', verdict }]).map((e) => [e.status, e.note]);
  assert.deepEqual(withVerdict('탈락'), [['탈락', `첫 확인은 ${VOID} · 다시 잰 판정 탈락`]]);
  assert.deepEqual(withVerdict('보류'), [['무효', `첫 확인은 ${VOID} · 다시 잰 판정 보류`]]);
  assert.deepEqual(withVerdict('후보'), [['무효', `첫 확인은 ${VOID} · 다시 잰 판정 후보`]]);
  assert.deepEqual(withVerdict('판정 불가'), recordExps(rows).map((e) => [e.status, e.note]), '판정 불가는 판정이 아니다');
  assert.deepEqual(trackTally(recordExps(rows, [{ test_id: 'TK_RULE_10', verdict: '후보' }])).total, { tries: 1, promising: 0, passed: 0 });
});

test('recordExps 무효: 판정은 _OOS2_ 줄이 있을 때만 읽는다', () => {
  for (const verdict of ['탈락', '보류', '후보']) {
    assert.deepEqual(recordExps(voided(), [{ test_id: 'TK_RULE_10', verdict }]), recordExps(voided()), `다시 재기 전의 ${verdict}`);
  }
  assert.deepEqual(recordExps(voided(), [{ test_id: 'TK_RULE_10', verdict: '탈락' }]).map((e) => [e.status, e.note]), [['무효', VOID]]);
  for (const v of [null, undefined, {}, 'rows', 3, [], [null, 7, { test_id: 'TK_RULE_10' }, { test_id: 'TK_RULE_10', verdict: '' }]]) {
    assert.deepEqual(recordExps([...voided(), ...redone()], v).map((e) => e.note), [`첫 확인은 ${VOID} · 다시 잰 기록 있음, 판정 전`]);
  }
  // 다른 테스트의 판정은 상관없다
  assert.equal(recordExps([...voided(), ...redone()], [{ test_id: 'TK_RULE_11', verdict: '탈락' }])[0].status, '무효');
});

test('recordExps 무효: 무효 줄 없이 _OOS2_ 줄만 있으면 내지 않는다', () => {
  assert.deepEqual(recordExps(redone()), []);
  assert.deepEqual(recordExps(redone(), [{ test_id: 'TK_RULE_10', verdict: '탈락' }]), []);
  // 다른 id의 _OOS2_ 줄은 이 id의 다시 잰 기록이 아니다
  assert.equal(recordExps([...voided('TK_RULE_10'), ...redone('TK_RULE_11')])[0].note, VOID);
  // 이름이 id로 시작하지 않는 줄(통합 바구니 등)
  assert.deepEqual(recordExps(redone().map((r) => ({ ...r, strategy: r.strategy.replace('TK_RULE_10_OOS2', 'TK_RULE_10X_OOS2') }))), []);
  assert.equal(recordExps([...voided(), ...redone().map((r) => ({ ...r, strategy: `X${r.strategy}` }))])[0].note, VOID);
});

test('recordExps 무효: 줄 순서와 상관없다', () => {
  const rows = [...voided(), ...redone()];
  const verdicts = [{ test_id: 'TK_RULE_10', verdict: '탈락' }];
  assert.deepEqual(recordExps([...rows].reverse(), verdicts), recordExps(rows, verdicts));
  assert.deepEqual(recordExps([...redone(), ...voided()], verdicts), recordExps(rows, verdicts));
});

test('recordExps 무효: 다른 테스트의 결과는 그대로', () => {
  const others = [...rule('TK_RULE_901'), ...disc('TK_ML_901', MODEL_CELLS, 0)];
  const want = recordExps(others);
  const out = recordExps([...voided(), ...redone('TK_RULE_11'), ...others]);
  assert.deepEqual(out.filter((e) => e.id.endsWith('901')), want);
  assert.deepEqual(out.map((e) => e.id), ['TK_RULE_10', 'TK_RULE_901', 'TK_ML_901']);
  assert.equal(out.find((e) => e.id === 'TK_RULE_901').status, '유망');
});

test('recordExps 무효: 모양이 틀린 줄이 섞여도 예외가 없고 통합 바구니 oos_mix 줄은 나오지 않는다', () => {
  const basket = mix('TK_RULE_10', '_BASKET', false);
  assert.deepEqual(recordExps(basket), [], '무효 표시도 _OOS2_ 이름도 없는 oos_mix 줄');
  assert.deepEqual(recordExps([...basket, ...rule()]), recordExps(rule()));
  // void 칸이 없는 옛 모양 줄, 참거짓이 아닌 void
  for (const v of [undefined, null, 'true', 1, 0, '', {}, []]) {
    assert.deepEqual(recordExps(voided().map((r) => ({ ...r, void: v }))), [], `void ${JSON.stringify(v)}`);
    assert.deepEqual(recordExps(redone().map((r) => ({ ...r, void: v }))), [], `다시 잰 줄 void ${JSON.stringify(v)}`);
    assert.equal(recordExps([...voided(), ...redone().map((r) => ({ ...r, void: v }))])[0].note, VOID, `틀린 void의 _OOS2_ 줄은 다시 잰 기록이 아니다 ${JSON.stringify(v)}`);
  }
  const old = voided().map(({ void: _, ...r }) => r);
  assert.deepEqual(recordExps(old), []);
  // 무효가 아닌 줄의 void 칸은 보지 않는다
  assert.deepEqual(recordExps(rule().map((r) => ({ ...r, void: 'x' }))), recordExps(rule()));
  const broken = [null, 7, 'x', [], {}, { period: 'oos_mix', void: true }, { period: 'oos_mix', void: true, test_id: 'TK_RULE_10' }, { period: 'oos_mix', void: true, test_id: 'TK_RULE_10', strategy: ' ' }, ...voided('TK_RULE_X'), ...voided('TK_FOO_1')];
  assert.deepEqual(recordExps(broken), []);
  assert.deepEqual(recordExps([...broken, ...voided()]), recordExps(voided()));
  // 평균 칸이 글자여도 oos_mix 줄은 평균을 읽지 않으니 영향이 없다
  assert.equal(recordExps(voided().map((r) => ({ ...r, mean: 'x' }))).length, 1);
});

let hooked = false;
/** 'server-only'는 빈 모듈로, DB 드라이버는 가짜로 바꿔 실제 함수를 돌린다(tests/edgeCache.test.mjs의 방식, 인터넷·DB 없음). */
async function fakeTrackDb(t) {
  if (!hooked) register('data:text/javascript,' + encodeURIComponent(`export async function resolve(s, c, n) {
    if (s === 'server-only') return { url: 'data:text/javascript,', shortCircuit: true };
    if (s === '@neondatabase/serverless') return { url: 'data:text/javascript,export const neon = () => globalThis.__fakeTrackSql;', shortCircuit: true };
    return n(/^\\.\\.?\\/[\\w/]+$/.test(s) ? s + '.ts' : s, c);
  }`));
  hooked = true;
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
  const db = { record: async () => rule(), verdict: async () => [] };
  globalThis.__fakeTrackSql = { query: async (sql) => { asked.push(sql); return sql === TRACK_VERDICT_SQL ? db.verdict() : db.record(); } };
  memoClear();
  return { getTrackRecord, memoClear, SHARED_TTL_MS, asked, logs, db };
}

test('getTrackRecord: 읽은 값은 캐시하고, 못 읽으면 null이며 담지 않고 원문을 찍지 않는다', async (t) => {
  const { getTrackRecord, SHARED_TTL_MS, asked, logs, db } = await fakeTrackDb(t);

  delete process.env.DATABASE_URL;
  assert.equal(await getTrackRecord(), null, 'DATABASE_URL 없음');
  assert.deepEqual([asked.length, logs.length], [0, 0]);

  process.env.DATABASE_URL = 'TEST01';
  const secret = 'FAKE-SECRET-TEXT';
  db.record = async () => { throw new TypeError(secret); };
  assert.equal(await getTrackRecord(), null, '읽기 실패');
  assert.equal(logs.length, 1);
  assert.ok(logs[0].includes('TypeError') && !logs[0].includes(secret), '종류 이름만 찍는다');
  db.record = async () => undefined;
  assert.equal(await getTrackRecord(), null, '목록이 아닌 응답은 0줄이 아니라 모름');

  db.record = async () => rule();
  const first = await getTrackRecord();
  assert.deepEqual(first, recordExps(rule()), '앞의 실패는 담기지 않았다');
  const n = asked.length;
  assert.deepEqual(await getTrackRecord(), first);
  assert.equal(asked.length, n, '두 번째는 DB를 읽지 않는다');
  assert.deepEqual([...new Set(asked)].sort(), [TRACK_RECORD_SQL, TRACK_VERDICT_SQL].sort());

  // 값이 있다가 기한이 지난 뒤 읽기가 실패하면 옛 숫자로 꾸미지 않는다
  t.mock.timers.setTime(1_000_000 + SHARED_TTL_MS);
  db.record = async () => { throw new Error(secret); };
  assert.equal(await getTrackRecord(), null);
  db.record = async () => [];
  assert.deepEqual(await getTrackRecord(), [], '0줄은 읽은 것이다');
});

test('getTrackRecord 판정: 표 없음만 판정 0개로 보고, 다른 실패는 null', async (t) => {
  const { getTrackRecord, memoClear, SHARED_TTL_MS, logs, db } = await fakeTrackDb(t);
  const secret = 'FAKE-SECRET-TEXT';
  const fail = (code) => async () => { throw Object.assign(new TypeError(secret), code === undefined ? {} : { code }); };
  const fresh = () => { memoClear(); return getTrackRecord(); };
  process.env.DATABASE_URL = 'TEST01';

  const fell = [{ test_id: 'TK_RULE_901', verdict: '탈락' }];
  db.verdict = async () => fell;
  assert.deepEqual(await fresh(), recordExps(rule(), fell));
  assert.equal((await getTrackRecord())[0].status, '탈락');

  db.verdict = fail('42P01');
  assert.deepEqual(await fresh(), recordExps(rule()), '표가 아직 없으면 판정 없이');
  assert.equal(logs.length, 0);

  for (const code of [undefined, '42703', '08006', 42]) {
    db.verdict = fail(code);
    assert.equal(await fresh(), null, `다른 오류 ${code}`);
  }
  db.verdict = async () => { throw null; };
  assert.equal(await fresh(), null, '오류 값이 null');
  for (const v of [undefined, null, {}, 'rows']) {
    db.verdict = async () => v;
    assert.equal(await fresh(), null, `배열이 아닌 판정 ${String(v)}`);
  }

  db.verdict = async () => fell;
  db.record = fail('42P01');
  assert.equal(await fresh(), null, 'experiments 표 없음은 여전히 null');
  db.verdict = fail('42P01');
  assert.equal(await fresh(), null, '두 표 모두 없음');
  assert.ok(logs.length >= 7 && logs.every((l) => !l.includes(secret)), '원문을 찍지 않는다');

  // 값이 있다가 기한이 지난 뒤 판정 조회만 실패하면 옛 숫자로 꾸미지 않는다
  db.record = async () => rule();
  db.verdict = async () => fell;
  assert.equal((await fresh())[0].status, '탈락');
  t.mock.timers.setTime(1_000_000 + SHARED_TTL_MS);
  db.verdict = fail();
  assert.equal(await getTrackRecord(), null);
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
