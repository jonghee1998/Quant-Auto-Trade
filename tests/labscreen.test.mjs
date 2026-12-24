import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join } from 'node:path';

function tsx(dir) {
  return readdirSync(dir).flatMap((f) => {
    const p = join(dir, f);
    return statSync(p).isDirectory() ? tsx(p) : p.endsWith('.tsx') ? [p] : [];
  });
}

test('옛 머리 문장이 app/ 에 없다', () => {
  for (const f of tsx('app')) assert.ok(!readFileSync(f, 'utf8').includes('잃을 땐 조금'), f);
});

test('실험실 화면: dev 있을 때만 Res, measured·doc 읽음', () => {
  const s = readFileSync('app/lab/archive/page.tsx', 'utf8');
  assert.match(s, /e\.dev\s*(&&|\?)/);
  assert.ok(s.includes('r.measured'));
  assert.ok(s.includes('r.doc'));
  assert.ok(s.includes('과거 자료로 잰 칸 없음'));
  assert.ok(s.includes('r.judgeNote'));
  assert.ok(s.includes('판정 요청 중'));
  assert.ok(s.includes('r.judgeIssue > 0'));
});
