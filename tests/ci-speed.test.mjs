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

// 2026-12-18 (엔진 2.102.0): 화면·문서만 바꾼 스텝의 파이썬 테스트는 pytest만 설치해 돌린다(전체 설치 45~50초 절약).
// 대신 데이터를 건드린 스텝(full)은 여전히 전체 설치 뒤 전체 테스트를 돌려야 한다 — 그게 약해지지 않게 지킨다.
// 2026-12-22: 작업을 checks(타입·node·고른 파이썬·빌드) / pytest(전체 파이썬 나눔) / test(필수 검사 이름, 둘을 모음)로 나눴다.
const jobOf = (name) => { const yml = read('.github/workflows/ci.yml'); const m = new RegExp(`\\n  ${name}:\\n([\\s\\S]*?)(?=\\n  [a-z][a-z-]*:\\n|$)`).exec(yml); assert.ok(m, `${name} 작업이 있어야 한다`); return m[1]; };
const testJob = () => stepsOf(jobOf('checks'));
const shardJob = () => stepsOf(jobOf('pytest'));
const cond = (s) => (s.match(/\bif:\s*(.+)/) || [])[1]?.trim();

test('전체 파이썬 테스트는 pytest 작업 6개로 나눠 돌고, 모두 tests 전체를 대상으로 병렬(-n auto)', () => {
  const job = jobOf('pytest');
  // 갈래 목록과 PYTEST_SHARD의 나누는 수가 어긋나면 일부 테스트를 아무도 안 돈다 — 1부터 n까지 빠짐없이, 같은 n.
  const shards = JSON.parse(/shard: (\[[\d, ]+\])/.exec(job)[1]);
  assert.ok(shards.length >= 6, '3개로 되돌리면 가장 늦은 갈래가 중간 309초(2026-12-23)');
  assert.deepEqual(shards, Array.from({ length: shards.length }, (_, i) => i + 1));
  assert.match(job, /fail-fast: false/, '하나가 실패해도 나머지 결과를 본다');
  const step = shardJob().find((s) => /run: python3 -m pytest/.test(s));
  assert.ok(step, '전체 파이썬 테스트 단계가 있어야 한다');
  assert.match(step, /run: python3 -m pytest -q -n auto --dist worksteal tests( --durations=\d+)?\s*$/m);   // 폴더·키워드로 좁히지 않는다(오래 걸린 테스트 목록만 더함, 2026-12-23)
  const args = /run: python3 -m pytest(.*)$/m.exec(step)[1];   // 'python3 -m pytest' 뒤의 인자만
  assert.doesNotMatch(args, /\s(-k|-m|-x|--deselect|--ignore|--lf|--sw)\b/);
  // 2026-12-23: 갈래 안 분배는 worksteal — 기본 load로 돌아가면 무거운 테스트가 한 작업자에 줄 선다(가장 늦은 갈래 평균 238초 대 154초).
  assert.match(args, /\s--dist worksteal\b/, '갈래 안 분배는 worksteal');
  assert.equal(/PYTEST_SHARD: \$\{\{ matrix\.shard \}\}\/(\d+)/.exec(step)?.[1], String(shards.length));
  assert.equal(cond(step), "steps.need.outputs.full != 'false'");
});

test('CI의 전체 파이썬 테스트는 수학 라이브러리 스레드를 1개로 둔다(병렬 작업끼리 CPU 다툼 방지)', () => {
  const step = shardJob().find((s) => /run: python3 -m pytest/.test(s));
  for (const k of ['OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS']) assert.match(step, new RegExp(`\\n\\s+${k}:\\s*'?1'?\\b`));
});

test('전체 테스트 길: requirements 전체 설치가 전체 파이썬 테스트보다 먼저, 같은 조건(full)으로 돈다', () => {
  const steps = shardJob();
  const iInstall = steps.findIndex((s) => /pip install (-q )?-r requirements\.txt\s*$/m.test(s));
  const iTest = steps.findIndex((s) => /run: python3 -m pytest/.test(s));
  assert.ok(iInstall >= 0 && iTest > iInstall, '전체 설치가 테스트보다 앞서야 한다');
  assert.equal(cond(steps[iInstall]), "steps.need.outputs.full != 'false'");
  assert.equal(cond(steps.find((s) => /uses: actions\/setup-python/.test(s))), "steps.need.outputs.full != 'false'");
});

test('2026-12-23 전체 테스트 길: 엔진이 보관한 가상 환경(~/.orch-venv)을 설치 앞에서 꺼내 쓰고(같은 열쇠), 없거나 못 꺼내도 설치로 계속, 여기서는 보관하지 않음', () => {
  const steps = shardJob();
  const iRestore = steps.findIndex((s) => /uses: actions\/cache\/restore@v4/.test(s));
  const iInstall = steps.findIndex((s) => /pip install (-q )?-r requirements\.txt\s*$/m.test(s));
  const iTest = steps.findIndex((s) => /run: python3 -m pytest/.test(s));
  assert.ok(iRestore >= 0 && iRestore < iInstall && iInstall < iTest, '꺼내기 → 설치 → 테스트 순서');
  const restore = steps[iRestore];
  assert.match(restore, /continue-on-error: true/, '못 꺼내도 설치로 계속');
  assert.equal(cond(restore), "steps.need.outputs.full != 'false'");
  assert.match(restore, /path: ~\/\.orch-venv/);
  // 허브 엔진 engine-claude-work.yml(2.109.0)이 보관하는 열쇠와 글자까지 같아야 꺼내진다
  assert.match(restore, /key: orch-venv-\$\{\{ runner\.os \}\}-\$\{\{ runner\.arch \}\}-py\$\{\{ steps\.py\.outputs\.python-version \}\}-\$\{\{ hashFiles\('requirements\.txt'\) \}\}/);
  assert.ok(steps.some((s) => /uses: actions\/setup-python/.test(s) && /\n\s+id: py\b/.test(s)), 'setup-python에 id: py(열쇠의 파이썬 판)');
  const install = steps[iInstall];
  assert.match(install, /\[ -x ~\/\.orch-venv\/bin\/python \] \|\| python -m venv ~\/\.orch-venv/, '없으면 새로 만듦');
  assert.match(install, /~\/\.orch-venv\/bin\/python -m pip install -q -r requirements\.txt/, '있어도 requirements를 다시 맞춤');
  assert.match(install, /"\$HOME\/\.orch-venv\/bin" >> "\$GITHUB_PATH"/, '테스트가 그 가상 환경의 python3을 씀');
  assert.ok(!steps.some((s) => /actions\/cache\/save@|uses: actions\/cache@/.test(s) && /orch-venv/.test(s)), 'CI는 보관하지 않음(엔진 구현 잡만 보관)');
});

test("필수 검사 'test'는 checks와 pytest가 모두 통과해야 통과(실패·취소·건너뜀이면 실패)", () => {
  const job = jobOf('test');
  assert.match(job, /needs: \[checks, pytest\]/);
  assert.match(job, /if: always\(\)/, '앞 작업이 실패해도 돌아서 실패로 남는다(건너뛰면 필수 검사가 통과로 보일 수 있음)');
  assert.match(job, /CHECKS: \$\{\{ needs\.checks\.result \}\}/);
  assert.match(job, /PYTEST: \$\{\{ needs\.pytest\.result \}\}/);
  assert.match(job, /\[ "\$CHECKS" != "success" \] \|\| \[ "\$PYTEST" != "success" \]/);
  assert.match(job, /exit 1/);
});

test('checks 작업은 node 테스트·타입·빌드를 늘 돈다', () => {
  const job = jobOf('checks');
  for (const r of [/run: npm run typecheck/, /run: npm run test:node\s*$/m, /run: npm run build/]) assert.match(job, r);
  assert.doesNotMatch(job, /run: npm test\s*$/m, '전체 파이썬 테스트는 pytest 작업에서만(두 번 돌지 않게)');
});

test('checks의 파이썬 준비(setup-python)는 고른 파이썬 테스트가 있을 때만 돈다', () => {
  const step = testJob().find((s) => /^\s*uses: actions\/setup-python/m.test(s));
  assert.match(step, /if: steps\.need\.outputs\.full == 'false' && steps\.need\.outputs\.tests != ''/);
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
