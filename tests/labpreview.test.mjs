import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join } from 'node:path';

const PAGE = 'app/lab/preview/page.tsx';
const src = readFileSync(PAGE, 'utf8');

function walk(dir, out = []) {
  for (const n of readdirSync(dir)) {
    if (n === 'node_modules' || n === '.next') continue;
    const p = join(dir, n);
    if (statSync(p).isDirectory()) walk(p, out);
    else out.push(p.split('\\').join('/'));
  }
  return out;
}

test('시안 화면 원문: labPlan·labRounds 값과 필수 문구를 쓴다', () => {
  assert.match(src, /from '[./]*\/lib\/labPlan'/);
  for (const w of ['LAB_RULES', 'LAB_FLOW', 'LAB_WHY', 'LAB_BRANCHES', 'labTrials', 'labTally', 'LabMatrix', 'TabBar']) {
    assert.ok(src.includes(w), w);
  }
  for (const w of ['시안이에요', '우리 기준', '이렇게 정한 이유', '지난 실험 보관함', '4갈래 실험']) {
    assert.ok(src.includes(w), w);
  }
  assert.match(src, /ROUNDS\[0\]\??\.doc/);
  assert.ok(!src.includes('1~21차'));
  assert.ok(!src.includes('21차까지'));
});

test('다른 화면·컴포넌트에서 /lab/preview로 가는 링크가 없다', () => {
  const files = walk('app').concat(walk('components')).filter((f) => f.endsWith('.tsx') && f !== PAGE);
  assert.ok(files.length > 5);
  for (const f of files) assert.ok(!readFileSync(f, 'utf8').includes('/lab/preview'), f);
});

test('화면 테스트 목록에 /lab/preview가 있다', () => {
  const r = readFileSync('scripts/screens/routes.mjs', 'utf8');
  assert.ok(r.includes("path: '/lab/preview', page: 'app/lab/preview/page.tsx', text: '우리 기준'"));
});
