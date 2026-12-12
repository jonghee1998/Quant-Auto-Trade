// 보안 구멍이 알려진 라이브러리가 옛 버전으로 돌아가지 않게 막는 회귀 테스트 (2026-12-12, 허브 scripts/dependency-floor.test.mjs와 같은 방식).
// 12-12 GitHub 보안 알림 10건(ws 높음 1, postcss 높음 2·보통 2, glob 2, minimatch 2, terser 1) — 모두 package-lock.json의 간접 의존성.
// npm audit fix로 wrangler·@opennextjs/cloudflare를 같은 큰 버전 안에서 올려 ws·glob·minimatch를 고쳤고,
// Next가 postcss 8.4.31, @node-minify/terser가 terser 5.46.0을 딱 그 버전으로 묶어 써서 package.json overrides로 올렸다.
// 잠금 파일을 다시 만들다 overrides가 빠지거나 옛 버전이 돌아오면 이 테스트가 실패한다.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const FLOOR = { ws: '8.23.0', postcss: '8.5.23', glob: '14.0.6', minimatch: '11.0.8', terser: '5.51.3' };
const lock = JSON.parse(readFileSync(new URL('../package-lock.json', import.meta.url), 'utf8'));
const pkg = JSON.parse(readFileSync(new URL('../package.json', import.meta.url), 'utf8'));
const cmp = (a, b) => { const x = a.split(/[.-]/).map(Number), y = b.split(/[.-]/).map(Number); for (let i = 0; i < 3; i++) if (x[i] !== y[i]) return x[i] - y[i]; return 0; };

test('잠금 파일의 ws·postcss·glob·minimatch·terser가 모두 보안 수정 버전 이상', () => {
  for (const [name, floor] of Object.entries(FLOOR)) {
    const found = Object.entries(lock.packages).filter(([p]) => p === `node_modules/${name}` || p.endsWith(`/node_modules/${name}`));
    for (const [p, v] of found) assert.ok(cmp(v.version, floor) >= 0, `${p} ${v.version} < ${floor}`);
  }
});

test('package.json overrides가 postcss·terser를 올려 둠(Next·@node-minify/terser가 묶은 옛 버전 대신)', () => {
  assert.ok(pkg.overrides?.postcss, 'overrides.postcss 없음');
  assert.ok(pkg.overrides?.terser, 'overrides.terser 없음');
  assert.equal(pkg.dependencies?.postcss, undefined, '직접 의존성에 넣지 않음(overrides만)');
});

test('버전 비교 함수', () => {
  assert.ok(cmp('8.4.31', '8.5.23') < 0);
  assert.ok(cmp('13.0.7', '14.0.6') < 0);
  assert.ok(cmp('5.51.4', '5.51.3') > 0);
  assert.equal(cmp('8.23.0', '8.23.0'), 0);
});
