import test from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { readFileSync } from 'node:fs';

// 줄바꿈이 지워져 두 줄이 한 줄로 붙은 흔적: 값 끝(, 또는 ;) 뒤에 공백 3칸 이상, 그다음 새 키.
// 예) 옛 lib/labRounds.ts 18차: "judgeIssue: 343,    conclusion: '...'" (run #504에서 생김)
const JOINED = /\S[,;]\s{3,}[A-Za-z_]\w*\s*:\s/;

test('붙은 줄 찾기 규칙이 옛 실수를 잡고 정상 줄은 안 잡는다', () => {
  assert.ok(JOINED.test("    round: 26, doc: '18차', judgeIssue: 343,    conclusion: '후보 없음.',"));
  assert.ok(!JOINED.test("    round: 26, doc: '18차', judgeIssue: 343,"));
  assert.ok(!JOINED.test("    conclusion: '후보 없음.',"));
  assert.ok(!JOINED.test("const D2 = (ret: number, mdd: number) => r(ret, 10.3, mdd, -19);"));
});

test('코드 파일(.ts·.tsx·.mjs·.js)에 붙은 줄이 없다', () => {
  const files = execFileSync('git', ['ls-files', '*.ts', '*.tsx', '*.mjs', '*.js'], { encoding: 'utf8' })
    .split('\n').filter((f) => f && !f.includes('node_modules') && f !== 'tests/joined-lines.test.mjs');
  assert.ok(files.length > 10, '검사할 파일 목록이 비었음');
  const hits = [];
  for (const f of files) {
    readFileSync(f, 'utf8').split('\n').forEach((line, i) => {
      if (JOINED.test(line)) hits.push(`${f}:${i + 1}: ${line.trim().slice(0, 80)}`);
    });
  }
  assert.deepEqual(hits, [], `줄바꿈이 빠져 붙은 것 같은 줄:\n${hits.join('\n')}`);
});
