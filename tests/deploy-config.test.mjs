// 배포 설정 지키기. 2026-12-18: 관리자 아이디(ADMIN_LOGIN_IDS)를 Cloudflare 화면에 Text 종류로 넣었더니
// 다음 배포(wrangler deploy)가 그 값을 지워 내 정보의 관리자 화면 버튼이 사라졌다.
// keep_vars: true면 배포가 화면에서 넣은 값을 남긴다. 누가 이 줄을 지우면 여기서 실패한다.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

/** wrangler.jsonc의 // 주석을 지우고 JSON으로 읽는다(문자열 안의 //는 없다고 본다 — 아래 검사가 확인). */
function readWrangler() {
  const raw = readFileSync(new URL('../wrangler.jsonc', import.meta.url), 'utf8');
  const lines = raw.split('\n').map((l) => {
    const i = l.indexOf('//');
    if (i < 0) return l;
    // 따옴표 안의 //(예: 주소)가 아니어야 한다
    assert.equal((l.slice(0, i).match(/"/g) ?? []).length % 2, 0, `따옴표 안의 //는 이 읽기가 못 다룬다: ${l}`);
    return l.slice(0, i);
  });
  return JSON.parse(lines.join('\n'));
}

test('배포가 Cloudflare 화면에서 넣은 값(관리자 아이디 등)을 지우지 않는다', () => {
  const w = readWrangler();
  assert.equal(w.keep_vars, true, 'wrangler.jsonc에 "keep_vars": true가 없으면 배포마다 화면에서 넣은 Text 값이 사라진다');
});

test('관리자 아이디는 공개 저장소 설정 파일에 적지 않는다', () => {
  const w = readWrangler();
  assert.ok(!w.vars || !('ADMIN_LOGIN_IDS' in w.vars), 'ADMIN_LOGIN_IDS는 Cloudflare 화면에서만 넣는다');
});
