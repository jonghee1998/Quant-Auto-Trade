import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { LAB_RULES, LAB_FLOW, LAB_WHY, LAB_BRANCHES, branchTally } from '../lib/labPlan.ts';

test('시안 문구: 개수가 정해진 대로다', () => {
  assert.equal(LAB_RULES.length, 8);
  assert.equal(LAB_FLOW.length, 3);
  assert.equal(LAB_WHY.length, 6);
  assert.equal(LAB_BRANCHES.length, 4);
  for (const b of LAB_BRANCHES) assert.equal(b.next.length, 2);
});

test('시안 문구: 모든 문자열이 비어 있지 않다', () => {
  const strs = [];
  const walk = (v) => {
    if (typeof v === 'string') strs.push(v);
    else if (Array.isArray(v)) v.forEach(walk);
    else if (v && typeof v === 'object') Object.values(v).forEach(walk);
  };
  walk([LAB_RULES, LAB_FLOW, LAB_WHY, LAB_BRANCHES]);
  assert.ok(strs.length > 50);
  for (const s of strs) assert.ok(s.trim().length > 0);
});

test('시안 문구: exps의 v는 세 값 중 하나', () => {
  for (const b of LAB_BRANCHES)
    for (const e of b.exps) {
      assert.ok(['통과', '가능성', '탈락'].includes(e.v), e.id);
      assert.ok(e.id.trim() && e.name.trim() && e.note.trim());
    }
});

test('branchTally: 빈 갈래 0/0/0, 규칙 갈래 1/1/0', () => {
  for (const b of LAB_BRANCHES.slice(1)) assert.deepEqual(branchTally(b), { tried: 0, promising: 0, passed: 0 });
  assert.deepEqual(branchTally(LAB_BRANCHES[0]), { tried: 1, promising: 1, passed: 0 });
});

test('branchTally: 통과·가능성·탈락 섞인 목록을 센다', () => {
  const mk = (v) => ({ id: v, name: v, v, note: v });
  const b = { ...LAB_BRANCHES[1], exps: ['통과', '가능성', '가능성', '탈락', '탈락', '탈락'].map(mk) };
  assert.deepEqual(branchTally(b), { tried: 6, promising: 2, passed: 1 });
  assert.deepEqual(branchTally(b), branchTally(b));
});

test("시안 문구: 갈래에 step·status 키가 없고 '다시 배우기'가 없다", () => {
  for (const b of LAB_BRANCHES) {
    assert.ok(!('step' in b));
    assert.ok(!('status' in b));
  }
  assert.ok(!readFileSync('lib/labPlan.ts', 'utf8').includes('다시 배우기'));
});

test('시안 문구: 맨 위에 출처 주석이 있다', () => {
  assert.ok(readFileSync('lib/labPlan.ts', 'utf8').startsWith('// 시안 문구 — 출처: PM 조사'));
});

test('lib/labPlan.ts가 lightTestPaths에 있다', () => {
  const m = JSON.parse(readFileSync('docs/impact-map.json', 'utf8'));
  assert.ok(m.lightTestPaths.includes('lib/labPlan.ts'));
  assert.ok(!(m.dataPaths ?? []).includes('lib/labPlan.ts'));
});
