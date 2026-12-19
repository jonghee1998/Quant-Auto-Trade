import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { ROUNDS } from '../lib/labRounds.ts';

const idsIn = (src, from, to) => [...src.slice(src.indexOf(from), src.indexOf(to)).matchAll(/Exp\("((?:R4_)?[A-Z]\d+[a-z]?)"/g)].map((m) => m[1]).sort();
const src = readFileSync('quant/forecast/experiments.py', 'utf8');
const src5 = readFileSync('quant/forecast/round5.py', 'utf8');

test('화면 실험 목록 = 코드 실험 목록(1차 30개·2차 11개, 하나씩 다 있음)', () => {
  const r1 = ROUNDS.find((r) => r.round === 1).exps.map((e) => e.id).sort();
  const r2 = ROUNDS.find((r) => r.round === 2).exps.map((e) => e.id).sort();
  assert.deepEqual(r1, idsIn(src, 'ROUND1: list[Exp]', 'assert len(ROUND1)'));
  assert.deepEqual(r2, idsIn(src, 'ROUND2: list[Exp]', 'BENCHMARKS'));
  const r3 = ROUNDS.find((r) => r.round === 3).exps.map((e) => e.id).sort();
  assert.deepEqual(r3, idsIn(src, 'ROUND3: list[Exp]', 'BENCHMARKS3'));
  const r4 = ROUNDS.find((r) => r.round === 4).exps.map((e) => e.id).sort();
  assert.deepEqual(r4, idsIn(src, 'ROUND4: list[Exp]', 'BENCHMARKS4'));
  const r5 = ROUNDS.find((r) => r.round === 5).exps.map((e) => e.id).sort();
  const ids5 = [...src5.slice(src5.indexOf('ROUND5: list[E5]'), src5.indexOf('BENCH5')).matchAll(/E5\("(R5_[A-Z]\d)"/g)].map((m) => m[1]).sort();
  assert.deepEqual(r5, ids5);
  const src6 = readFileSync('quant/forecast/round6.py', 'utf8');
  const ids6 = [...src6.slice(src6.indexOf('ROUND6: list[E6]'), src6.indexOf('BENCH6')).matchAll(/E6\("(R6_[A-Z]\d)"/g)].map((m) => m[1]).sort();
  assert.deepEqual(ROUNDS.find((r) => r.round === 6).exps.map((e) => e.id).sort(), ids6);
  const src8 = readFileSync('quant/forecast/round8.py', 'utf8');
  const ids8 = [...src8.slice(src8.indexOf('ROUND8: list[Spec]'), src8.indexOf('BY_ID')).matchAll(/Spec\("(R8_[A-Z]\d)"/g)].map((m) => m[1]).sort();
  assert.deepEqual(ROUNDS.find((r) => r.round === 8).exps.map((e) => e.id).sort(), ids8);
  const src7 = readFileSync('quant/forecast/round7.py', 'utf8');
  const ids7 = [...src7.slice(src7.indexOf('ROUND7: list[E7]'), src7.indexOf('BENCH7')).matchAll(/E7\("(R7_[A-Z]\d)"/g)].map((m) => m[1]).sort();
  assert.deepEqual(ROUNDS.find((r) => r.round === 7).exps.map((e) => e.id).sort(), ids7);
});

test('실험마다 한 줄 요약·접근·결과가 다 있다', () => {
  for (const r of ROUNDS) for (const e of r.exps) {
    assert.ok(e.name && e.approach && e.note, `${e.id} 빈 칸`);
    if (e.dev) for (const k of ['ret', 'bench', 'mdd', 'benchMdd']) assert.ok(Number.isFinite(e.dev[k]), `${e.id}.${k}`);
  }
});

test('성적판 집계: 판정별 개수와 칸 목록(오래된 라운드부터, 라운드 사이 빈칸)', async () => {
  const { ROUNDS, labTally, divergeSpan } = await import('../lib/labRounds.ts');
  const t = labTally();
  const n = ROUNDS.reduce((a, r) => a + Math.max(r.measured ?? 0, r.exps.length), 0);
  assert.equal(t.total, n);
  assert.equal(t.count.후보 + t.count.보류 + t.count.탈락, n);
  assert.equal(t.cells.filter((c) => c === null).length, ROUNDS.length - 1);
  const first = [...ROUNDS].sort((a, b) => a.round - b.round)[0];
  assert.deepEqual(t.cells.slice(0, first.exps.length), first.exps.map((e) => e.v));
  assert.ok(t.cells.length <= 600, `성적판 칸 ${t.cells.length}개 — 600 넘으면 시안 승인 필요`);
  const two = labTally([{ round: 2, exps: [{ v: '탈락' }] }, { round: 1, exps: [{ v: '보류' }, { v: '후보' }] }]);
  assert.deepEqual(two.cells, ['보류', '후보', null, '탈락']);
  assert.deepEqual(two.count, { 후보: 1, 보류: 1, 탈락: 1 });
  assert.deepEqual(divergeSpan(4, 8), { left: 50, width: 25, good: true });   // 좋은 쪽은 가운데에서 오른쪽으로
  assert.deepEqual(divergeSpan(-4, 8), { left: 25, width: 25, good: false }); // 나쁜 쪽은 왼쪽으로
  assert.deepEqual(divergeSpan(-99, 8), { left: 0, width: 50, good: false }); // 한계에서 자름
  assert.deepEqual(divergeSpan(-0.1, 8), { left: 47, width: 3, good: false }); // 아주 작은 차이도 보이게
});

const doc = readFileSync('docs/LAB_RESULTS.md', 'utf8');
const heads = doc.split('\n').filter((l) => l.startsWith('## ')).map((l) => l.slice(3));

test('라운드 doc가 LAB_RESULTS 절 제목과 맞고, 이슈 번호가 문서에 있다', () => {
  for (const r of ROUNDS) {
    assert.ok(/차$/.test(r.doc) || r.doc === '골든크로스 판단', `${r.round} doc 모양`);
    assert.ok(heads.some((h) => h.startsWith(r.doc) && /^[ (—]/.test(h.slice(r.doc.length))), `${r.round} doc '${r.doc}' 제목 없음`);
    if (r.planIssue !== null) assert.ok(new RegExp(`#${r.planIssue}(?!\\d)`).test(doc), `${r.round} 설계 #${r.planIssue}`);
    if (r.round >= 13 && r.judgeIssue > 0) assert.ok(new RegExp(`판정 #${r.judgeIssue}(?!\\d)`).test(doc), `${r.round} 판정 #${r.judgeIssue}`);
  }
});

test('라운드 번호 연속·내림차순, exp id 중복 없음, measured 규칙', () => {
  ROUNDS.forEach((r, i) => assert.equal(r.round, ROUNDS.length - i));
  for (const r of ROUNDS) {
    const ids = r.exps.map((e) => e.id);
    assert.equal(new Set(ids).size, ids.length, `${r.round} id 중복`);
    if (r.measured !== undefined) assert.ok(r.measured >= r.exps.length, `${r.round} measured`);
  }
  assert.equal(ROUNDS.find((r) => r.planIssue === 259).measured, 12);
  assert.deepEqual(ROUNDS.filter((r) => r.round >= 13).map((r) => r.planIssue).reverse(), [188, 221, 229, 235, 247, 259, 274, 290, 300, 314, 323, 331, 335, 341, 348, 380, 556]);
  assert.equal(ROUNDS[0].round, 29);
  assert.equal(ROUNDS[0].planIssue, 556);
});

test('11~21차: planIssue별 잰 칸 수 표, 후보·보류 칸 없음', () => {
  const table = { 274: 266, 290: 16, 300: 8, 314: 7, 323: 0, 331: 0, 335: 1, 341: 0, 348: 0, 380: 3, 556: 2 };
  for (const [plan, n] of Object.entries(table)) {
    const r = ROUNDS.find((x) => x.planIssue === Number(plan));
    assert.ok(r, `planIssue ${plan} 라운드 없음`);
    assert.equal(Math.max(r.measured ?? 0, r.exps.length), n, `planIssue ${plan} 잰 칸 수`);
  }
  for (const r of ROUNDS.filter((x) => x.planIssue !== null && x.planIssue >= 274 && x.planIssue !== 556))
    for (const e of r.exps) assert.equal(e.v, '탈락', `${e.id} 판정`);
  const r21 = ROUNDS.find((x) => x.planIssue === 556);                     // 21차: 발견 통과 칸은 확인(R21C) 전까지 '보류', 비교 팔은 탈락
  assert.deepEqual(r21.exps.map((e) => [e.id, e.v]), [['R21_V1_VMT', '보류'], ['R21_V0_MT', '탈락']]);
  for (const s of ['61%', '+1.35%p', '0.86', '50486510560', '+1.95%p', '50488021831', '판정 #561']) assert.ok(doc.includes(s), `LAB_RESULTS 21차에 ${s} 없음`);
  for (const s of ['61%', '+1.35%p', '0.86', '+1.95%p', '53%']) assert.ok(r21.exps[0].note.includes(s), `21차 화면에 ${s} 없음`);
});

test('judgeNote 규칙', () => {
  for (const r of ROUNDS) {
    if (r.judgeNote !== undefined) {
      assert.equal(r.judgeIssue, 0, `${r.round}차: judgeNote가 있는데 판정 Issue가 있음`);
      assert.ok(typeof r.judgeNote === 'string' && r.judgeNote.trim() !== '', `${r.round}차 judgeNote 비어 있음`);
    }
    if (r.judgeIssue > 0) assert.equal(r.judgeNote, undefined, `${r.round}차: 판정 Issue가 있는데 judgeNote가 있음`);
  }
  for (const plan of [331, 348]) {
    const r = ROUNDS.find((x) => x.planIssue === plan);
    assert.ok(r, `planIssue ${plan} 라운드 없음`);
    assert.equal(r.judgeIssue, 0);
    assert.ok(typeof r.judgeNote === 'string' && r.judgeNote.startsWith('판정 없음'), `${plan} judgeNote`);
  }
  const r19 = ROUNDS.find((x) => x.planIssue === 348);
  assert.deepEqual(r19.exps, []);
  assert.equal(r19.measured, undefined);
  for (const s of ['2.18%', '1.87%', '673']) assert.ok(r19.conclusion.includes(s), `19차 결론에 ${s} 없음`);
  const lines = doc.split('\n');
  const from = lines.findIndex((l) => l.startsWith('### 19차 관문·S0 결과'));
  assert.ok(from >= 0, 'LAB_RESULTS에 19차 관문·S0 결과 절 없음');
  let to = lines.findIndex((l, i) => i > from && l.startsWith('## '));
  if (to < 0) to = lines.length;
  const body = lines.slice(from, to).join('\n');
  for (const s of ['2.18%', '1.87%', '47783843840']) assert.ok(body.includes(s), `기록 절에 ${s} 없음`);
  const r20 = ROUNDS.find((x) => x.planIssue === 380);                     // 20차: 화면 숫자 = LAB_RESULTS 결과 표
  assert.equal(r20.judgeIssue, 554);
  assert.equal(r20.exps.length, 3);
  const f20 = lines.findIndex((l) => l.startsWith('### 20차 결과'));
  assert.ok(f20 >= 0, 'LAB_RESULTS에 20차 결과 절 없음');
  const body20 = lines.slice(f20, lines.findIndex((l, i) => i > f20 && l.startsWith('#'))).join('\n');
  for (const s of ['43%', '−0.94%p', '+0.08%p', '−0.29%p', '50448765497', '676']) assert.ok(body20.includes(s), `20차 결과 절에 ${s} 없음`);
  for (const s of ['−0.94%p', '+0.08%p', '−0.29%p']) assert.ok(r20.exps.some((e) => e.note.includes(s)), `20차 화면에 ${s} 없음`);
});

test('labTally가 measured를 반영한다', async () => {
  const { labTally } = await import('../lib/labRounds.ts');
  const t = labTally([{ round: 1, measured: 3, exps: [{ v: '보류' }] }]);
  assert.deepEqual(t.cells, ['보류', '탈락', '탈락']);
  assert.equal(t.count.탈락, 2);
  assert.equal(t.total, 3);
});

// "A가 B보다 … x% 대 y%…로 높았/낮았" 문장은 앞 숫자가 A, 뒤 숫자가 B다. 방향이 숫자와 맞아야 한다(모든 라운드).
const pctPairs = (s) => [...s.matchAll(/([\d.]+)% 대 ([\d.]+)%/g)].map((m) => [Number(m[1]), Number(m[2])]);
const compareClaims = (text) => [...text.matchAll(/보다 ([^']*?)로 (높|낮)았/g)].map((m) => ({ pairs: pctPairs(m[1]), dir: m[2] }));

test('"보다 … 대 …로 높았/낮았" 문장의 숫자 방향이 맞다(모든 라운드)', () => {
  for (const r of ROUNDS) for (const text of [r.conclusion, ...r.exps.map((e) => e.note)]) {
    for (const { pairs, dir } of compareClaims(text ?? '')) for (const [a, b] of pairs)
      assert.ok(dir === '높' ? a > b : a < b, `${r.round}차: '${a}% 대 ${b}%'인데 '${dir}았'`);
  }
});

test('compareClaims가 거꾸로 적은 문장을 잡는다(옛 17차 문장)', () => {
  const bad = '80/20이 S&P 혼자보다 구간 A 연 11.7% 대 9.7%, 구간 B 11.8% 대 10.2%로 낮았고';
  const [c] = compareClaims(bad);
  assert.equal(c.dir, '낮');
  assert.ok(c.pairs.some(([a, b]) => !(a < b)), '옛 문장은 방향 검사에 걸려야 한다');
});

test('골든크로스 판단(17차) KB_MIX 숫자 = LAB_RESULTS(S&P 혼자 vs 80/20)', () => {
  const kb = doc.split('\n').find((l) => l.includes('**KB_MIX(기준선)**'));
  assert.ok(kb, 'LAB_RESULTS에 KB_MIX 줄 없음');
  const m = kb.match(/구간 A[^)]*\) S&P 100% 세후 연 ([\d.]+)% vs 80\/20 ([\d.]+)%.*구간 B[^)]*\) ([\d.]+)% vs ([\d.]+)%/);
  assert.ok(m, 'KB_MIX 줄 모양이 바뀜');
  const [spA, mixA, spB, mixB] = m.slice(1).map(Number);
  const r = ROUNDS.find((x) => x.doc === '골든크로스 판단');
  const c = r.conclusion.match(/S&P 혼자가 80\/20보다 구간 A 연 ([\d.]+)% 대 ([\d.]+)%, 구간 B ([\d.]+)% 대 ([\d.]+)%로 높았/);
  assert.ok(c, '17차 결론에 "S&P 혼자가 80/20보다 … 높았" 문장 없음');
  assert.deepEqual(c.slice(1).map(Number), [spA, mixA, spB, mixB]);
});

test('화면 제목은 라운드 이름(20차 등)만 쓰고 내부 순번(round)을 "N차"로 보이지 않는다', async () => {
  const { roundLabel } = await import('../lib/labRounds.ts');
  for (const r of ROUNDS) {
    const label = roundLabel(r);
    assert.ok(r.title.startsWith(`${label}: `), `${r.round}: 제목이 '이름: 내용' 꼴이 아님 — ${r.title}`);
    assert.ok(/차$/.test(label) || label === r.doc, `${r.round}: 제목 이름 '${label}'`);
    assert.ok(label.startsWith(r.doc.replace(/\d+차$/, '')), `${r.round}: 제목 이름 '${label}'이 기록 '${r.doc}'과 다름`);
  }
  for (const f of ['app/lab/page.tsx', 'app/lab/archive/page.tsx', 'app/invest/page.tsx']) {
    const s = readFileSync(f, 'utf8');
    assert.ok(!/\.round\}차|ROUNDS\.length\}차/.test(s), `${f}: 내부 순번을 'N차'로 보임(28차 20차처럼 두 번호가 나옴)`);
  }
});

test('화면 누적 시도 수 = LAB_RESULTS의 가장 큰 누적 시도 수', async () => {
  const { labTrials } = await import('../lib/labRounds.ts');
  const most = Math.max(...[...doc.matchAll(/누적 시도 (\d{3,})/g)].map((m) => Number(m[1])));
  assert.equal(labTrials(), most, `화면 ${labTrials()} ≠ 기록 ${most} — 새 라운드 칸의 trials를 고친다`);
});

test('LAB_RESULTS에 결과가 적힌 가장 최근 라운드(N차)가 화면에 있다', () => {
  const nums = heads.map((h) => /^(\d+)차/.exec(h)).filter(Boolean).map((m) => Number(m[1]));
  const last = Math.max(...nums);
  const body = doc.split('\n## ').find((s) => s.startsWith(`${last}차`)) ?? '';
  const done = /탈락|통과|후보|닫/.test(body.split('\n')[0]) || /### \d+차 결과/.test(body);
  if (done) assert.ok(ROUNDS.some((r) => r.doc === `${last}차`), `${last}차 결과가 기록에는 있는데 화면에 없음`);
});
