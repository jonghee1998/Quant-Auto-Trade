import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { LAB_RULES, LAB_FLOW, LAB_WHY, LAB_BRANCHES } from '../lib/labPlan.ts';

test('시안 문구: 개수가 정해진 대로다', () => {
  assert.equal(LAB_RULES.length, 8);
  assert.equal(LAB_FLOW.length, 3);
  assert.equal(LAB_WHY.length, 6);
  assert.equal(LAB_BRANCHES.length, 4);
  for (const b of LAB_BRANCHES) assert.equal(b.first.length, 2);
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
  for (const [a, b] of [...LAB_RULES, ...LAB_FLOW, ...LAB_WHY]) assert.ok(a.trim() && b.trim());
});

test('시안 문구: step은 0~3 정수, 후보 갈래는 규칙 하나뿐이다', () => {
  for (const b of LAB_BRANCHES) {
    assert.ok(Number.isInteger(b.step) && b.step >= 0 && b.step <= 3);
    assert.ok(['후보 1', '설계 전'].includes(b.status));
  }
  const cand = LAB_BRANCHES.filter((b) => b.status === '후보 1');
  assert.equal(cand.length, 1);
  assert.equal(cand[0].name, '규칙으로 사고팔기');
  assert.equal(cand[0].step, 1);
  assert.equal(LAB_BRANCHES.filter((b) => b.status === '설계 전').length, 3);
});

test('시안 문구: 맨 위에 출처 주석이 있다', () => {
  assert.ok(readFileSync('lib/labPlan.ts', 'utf8').startsWith('// 시안 문구 — 출처: PM 조사'));
});

test('lib/labPlan.ts가 lightTestPaths에 있다', () => {
  const m = JSON.parse(readFileSync('docs/impact-map.json', 'utf8'));
  assert.ok(m.lightTestPaths.includes('lib/labPlan.ts'));
  assert.ok(!(m.dataPaths ?? []).includes('lib/labPlan.ts'));
});
