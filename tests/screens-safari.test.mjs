// 엔진 2.141.0 재발 방지: 화면 검사가 크롬만 찍던 상태로 돌아가지 않게(아이폰은 사파리 엔진).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

test('화면 검사는 크롬 390과 사파리(WebKit) 390·360을 찍고, CI는 webkit을 깔고 사진을 로그에 남긴다', () => {
  const run = readFileSync('scripts/screens/run.mjs', 'utf8');
  assert.match(run, /pw\.webkit/);
  assert.match(run, /tag: '-webkit', widths: \[390, 360\]/);
  assert.match(run, /\$\{name\}\$\{tag\}-\$\{w\}\.png/);
  const ci = readFileSync('.github/workflows/ci.yml', 'utf8');
  assert.match(ci, /playwright install --with-deps chromium webkit/);
  assert.match(ci, /screens-proof\.mjs/);
  assert.match(ci, /node scripts\/screens\/log-dump\.mjs out \.screens/);
});
