// CI 시간 지킴(2026-12-11, 밤샘 점검): 파이썬 테스트가 CI에서 8~12분 걸려 계획 한 스텝마다 기다림이 길었다.
// pytest-xdist로 파일 단위 동시 실행을 켰다(4코어에서 약 3분). 누가 실수로 빼면 다시 느려지므로 여기서 막는다.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

test('파이썬 테스트는 나눠서 동시에 돈다(pytest-xdist, 파일 단위)', () => {
  const pkg = JSON.parse(readFileSync('package.json', 'utf8'));
  assert.match(pkg.scripts.test, /-n auto --dist loadfile/);
  assert.match(readFileSync('requirements.txt', 'utf8'), /^pytest-xdist[><=]/m);
});
