// 보안 헤더(허브 상황판 2.41.0, 점검 S3): 모든 경로에 기본 네 가지가 붙는지. 빠지면 화면이 남의 사이트 틀에 들어가거나 파일 형식을 속일 수 있다.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import config from '../next.config.ts';

test('보안 헤더: 모든 경로(/:path*)에 기본 네 가지', async () => {
  const routes = await config.headers();
  const all = routes.find((r) => r.source === '/:path*');
  assert.ok(all, '모든 경로 규칙이 있어야 함');
  const got = Object.fromEntries(all.headers.map((h) => [h.key, h.value]));
  assert.equal(got['X-Content-Type-Options'], 'nosniff');
  assert.equal(got['Referrer-Policy'], 'strict-origin-when-cross-origin');
  assert.equal(got['X-Frame-Options'], 'SAMEORIGIN');
  assert.match(got['Permissions-Policy'], /camera=\(\)/);
});
