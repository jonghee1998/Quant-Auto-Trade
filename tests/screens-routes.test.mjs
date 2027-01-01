// 화면 테스트(scripts/screens)가 app/ 아래 모든 화면을 여는지. 새 화면을 만들고 목록에 안 넣으면 실패한다.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readdirSync, statSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { ROUTES, serverErrorIn, overflowed, retBroken } from '../scripts/screens/routes.mjs';

function pages(dir) {
  const out = [];
  for (const n of readdirSync(dir)) {
    const p = join(dir, n);
    if (statSync(p).isDirectory()) out.push(...pages(p));
    else if (/^page\.(tsx|ts|jsx|js)$/.test(n)) out.push(p.replace(/\\/g, '/'));
  }
  return out;
}

test('화면 테스트 목록이 app/ 의 모든 page 파일을 연다', () => {
  const listed = new Set(ROUTES.map((r) => r.page));
  const missing = pages('app').filter((p) => !listed.has(p));
  assert.deepEqual(missing, [], `화면 테스트 목록(scripts/screens/routes.mjs)에 없는 화면: ${missing.join(', ')}`);
  for (const r of ROUTES) assert.ok(pages('app').includes(r.page), `없는 page 파일: ${r.page}`);
});

test('서버 오류 화면·가로 넘침 판정', () => {
  assert.equal(serverErrorIn('<h2>Application error: a server-side exception has occurred</h2>'), true);
  assert.equal(serverErrorIn('Internal Server Error'), true);
  assert.equal(serverErrorIn('...404: This page could not be found....'), false, 'Next 404 틀은 늘 들어 있음');
  assert.equal(overflowed({ scrollWidth: 391, clientWidth: 390 }), false);
  assert.equal(overflowed({ scrollWidth: 392, clientWidth: 390 }), true);
});

test('하루 늦은 장면(/?late)이 늦음 안내 글자를 찾는다', () => {
  const r = ROUTES.find((x) => x.path === '/?late');
  assert.ok(r && r.data === 'late' && r.text === '미국 시세 늦음');
  assert.ok(!ROUTES.some((x) => x.path === '/?stopped'));
});

test('종목 고른 기준·종목 글·지표 빈 글 장면이 목록에 있다', () => {
  const by = (p) => ROUTES.find((x) => x.path === p);
  assert.equal(by('/trend?data')?.data, true);
  assert.deepEqual(by('/trend?data&kr')?.click, ['한국', '주식']);
  assert.ok(by('/trend?data&kr').text.includes('전체 2,884개 중 거래대금(최근 20거래일 평균) 상위 300개'));
  for (const p of ['/stock/TEST01?data', '/stock/TEST02?data', '/stock/TEST04?data', '/stock/TEST05?data', '/indicator/spx?data']) assert.equal(by(p)?.data, true, p);
  assert.equal(new Set(['TEST01', 'TEST02', 'TEST04', 'TEST05'].map((c) => by(`/stock/${c}?data`).text)).size, 4);   // 글 있음·이유 없음·작성 전·밀림이 서로 다른 글자
});

test("CI가 부르는 npm run screens가 화면 테스트를 실행한다", () => {
  // 재발 방지: CI(ci.yml screens 잡)는 `npm run screens`를 부른다. 스크립트가 빠지면 잡이 "Missing script"로 실패했다(#468 첫 CI).
  const pkg = JSON.parse(readFileSync(new URL("../package.json", import.meta.url), "utf8"));
  assert.match(pkg.scripts?.screens ?? "", /scripts\/screens\/run\.mjs/);
});

test('수익률 칸: 두 줄이거나 넘치면 문제, 한 줄이면 통과', () => {
  assert.equal(retBroken({ lines: 2, scrollWidth: 58, clientWidth: 58 }), true); // '+408.7' / '%'
  assert.equal(retBroken({ lines: 1, scrollWidth: 80, clientWidth: 70 }), true);
  assert.equal(retBroken({ lines: 1, scrollWidth: 67, clientWidth: 70 }), false);
  assert.ok(ROUTES.find((x) => x.path === '/trend?data&kr').watch.includes('Q:copper'));
});
