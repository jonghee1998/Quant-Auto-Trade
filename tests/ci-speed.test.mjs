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

// 2026-12-18 (엔진 2.102.0): 화면·문서만 바꾼 스텝의 파이썬 테스트는 pytest만 설치해 돌린다(전체 설치 45~50초 절약).
// 대신 데이터를 건드린 스텝(full)은 여전히 전체 설치 뒤 전체 테스트를 돌려야 한다 — 그게 약해지지 않게 지킨다.
const testJob = () => stepsOf(read('.github/workflows/ci.yml').split(/\n  pii:\n/)[0]);

test('전체 테스트 길: requirements 전체 설치가 npm test보다 먼저, 같은 조건(full)으로 돈다', () => {
  const steps = testJob();
  const iInstall = steps.findIndex((s) => /run: python -m pip install -r requirements\.txt\s*$/m.test(s) && !/light-pytest/.test(s));
  const iTest = steps.findIndex((s) => /^\s*run: npm test\s*$/m.test(s));
  assert.ok(iInstall >= 0, '전체 설치 단계가 있어야 한다');
  assert.ok(iTest > iInstall, '전체 설치가 npm test보다 앞서야 한다');
  const cond = (s) => (s.match(/\bif:\s*(.+)/) || [])[1]?.trim();
  assert.equal(cond(steps[iTest]), "steps.need.outputs.full != 'false'");
  // 설치 조건은 npm test 조건을 반드시 덮어야 한다(전체 테스트인데 설치를 건너뛰면 안 됨)
  assert.match(cond(steps[iInstall]) ?? '', /^steps\.need\.outputs\.full != 'false'( \|\| .+)?$/);
});

test('파이썬 준비(setup-python)는 전체 테스트와 고른 테스트 둘 다에서 돈다', () => {
  const step = testJob().find((s) => /^\s*uses: actions\/setup-python/m.test(s));
  assert.match(step, /if: steps\.need\.outputs\.full != 'false' \|\| steps\.need\.outputs\.tests != ''/);
});

test('고른 테스트 길: light-pytest로 돌리고, 옛 엔진이면 전체 설치 뒤 돌린다', () => {
  const step = testJob().find((s) => /outputs\.tests/.test(s) && /pytest|light-pytest/.test(s) && !/setup-python/.test(s));
  assert.ok(step, '고른 파이썬 테스트 단계가 있어야 한다');
  assert.match(step, /if: steps\.need\.outputs\.full == 'false' && steps\.need\.outputs\.tests != ''/);
  assert.match(step, /TESTS: \$\{\{ steps\.need\.outputs\.tests \}\}/);
  assert.match(step, /node "\$RUNNER_TEMP\/orch\/light-pytest\.mjs"; exit \$\?/);
  const after = step.slice(step.indexOf('light-pytest.mjs"; exit'));
  assert.ok(after.indexOf('pip install -r requirements.txt') < after.indexOf('pytest -q $TESTS'), '옛 엔진 길은 전체 설치가 먼저');
  assert.match(after, /pytest -q \$TESTS/);
});
