import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

// 2026-12-12: CI test 작업 10분 중 pytest가 8분(순서대로). 병렬(-n auto)·pip 캐시로 줄였다.
// 테스트를 빼거나 건너뛰어 빨라지면 안 되므로, 빨라진 방법이 사라지지 않게만 지킨다.
const read = (p) => readFileSync(new URL(`../${p}`, import.meta.url), 'utf8');

test('npm test는 pytest를 병렬로(-n auto) 돌리고 tests 전체를 본다', () => {
  const cmd = JSON.parse(read('package.json')).scripts.test;
  const py = cmd.split('&&').map((s) => s.trim()).find((s) => s.includes('pytest'));
  assert.ok(py, 'npm test에 pytest가 있어야 한다');
  const args = py.slice(py.indexOf('pytest') + 'pytest'.length);   // 'python3 -m pytest' 뒤의 인자만
  assert.match(args, /\s-n\s+auto\b/);
  assert.match(args, /\stests$/);                     // 일부 폴더·키워드로 좁히지 않는다
  assert.doesNotMatch(args, /\s(-k|-m|-x|--deselect|--ignore|--lf|--sw)\b/);
});

test('병렬 실행 패키지(pytest-xdist)가 requirements.txt에 있다', () => {
  assert.match(read('requirements.txt'), /^pytest-xdist\b/m);
});

test('CI의 Python 준비 단계는 모두 pip 캐시를 쓴다', () => {
  const yml = read('.github/workflows/ci.yml');
  const steps = yml.split(/\n\s*- (?=uses:|name:|run:)/).filter((s) => s.startsWith('uses: actions/setup-python'));
  assert.ok(steps.length >= 1);
  for (const s of steps) {
    assert.match(s, /\n\s+cache:\s*pip\b/);
    assert.match(s, /cache-dependency-path:\s*requirements\.txt/);
  }
});
