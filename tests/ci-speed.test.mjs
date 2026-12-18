import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

// 2026-12-12: CI test 작업 10분 중 pytest가 8분(순서대로). 병렬(-n auto)·pip 캐시로 줄였다.
// 테스트를 빼거나 건너뛰어 빨라지면 안 되므로, 빨라진 방법이 사라지지 않게만 지킨다.
const read = (p) => readFileSync(new URL(`../${p}`, import.meta.url), 'utf8');
// 워크플로 단계 나누기: 단계는 '- 키:'로 시작한다. 키 순서는 자유(예: '- if:' 뒤에 run:)라 모든 키에서 나눈다(2026-12-18).
const stepsOf = (yml) => yml.split(/\n\s*- (?=[A-Za-z_-]+:)/);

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
  const steps = stepsOf(yml).filter((s) => /^\s*uses: actions\/setup-python/m.test(s));
  assert.ok(steps.length >= 1);
  for (const s of steps) {
    assert.match(s, /\n\s+cache:\s*pip\b/);
    assert.match(s, /cache-dependency-path:\s*requirements\.txt/);
  }
});

test('CI의 npm test는 수학 라이브러리 스레드를 1개로 둔다(병렬 작업끼리 CPU 다툼 방지)', () => {
  const yml = read('.github/workflows/ci.yml');
  const step = stepsOf(yml).find((s) => /^\s*run: npm test\s*$/m.test(s));
  assert.ok(step, 'npm test 단계가 있어야 한다');
  for (const k of ['OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS']) assert.match(step, new RegExp(`\\n\\s+${k}:\\s*'?1'?\\b`));
});
