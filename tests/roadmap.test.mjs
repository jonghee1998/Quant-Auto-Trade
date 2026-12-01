import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const r = JSON.parse(readFileSync(new URL('../docs/roadmap.json', import.meta.url), 'utf8'));
const STATUS = new Set(['todo', 'doing', 'done', 'na']);

test('roadmap.json: setup·phases 항목 형식과 상태 값', () => {
  assert.equal(r.version, 1);
  for (const list of [r.setup, r.phases]) {
    assert.ok(Array.isArray(list) && list.length > 0);
    for (const p of list) {
      assert.equal(typeof p.id, 'string');
      assert.equal(typeof p.title, 'string');
      assert.ok(STATUS.has(p.status), `${p.id} status ${p.status}`);
    }
  }
  assert.deepEqual(r.phases.map((p) => p.id), ['0', '1', '2', '3', '4', '5', '6', '7']);
});

// 배포 대상은 Cloudflare Workers(deploy-cf.yml). 0.13의 status는 사람이 운영 배포 확인 뒤 바꾸므로 단언하지 않는다.
test('배포 대상: roadmap 0.13은 Workers 배포이고 문서에 Vercel이 남지 않는다', () => {
  const s = r.setup.find((x) => x.id === '0.13');
  assert.ok(s, 'docs/roadmap.json: setup에 id 0.13 항목이 없다');
  assert.match(s.title, /Workers/, `docs/roadmap.json: 0.13 title "${s.title}"에 Workers가 없다`);
  for (const f of ['docs/roadmap.json', 'docs/PROJECT_PLAN.md', 'CLAUDE.md']) {
    const text = readFileSync(new URL(`../${f}`, import.meta.url), 'utf8');
    assert.doesNotMatch(text, /vercel/i, `${f}에 Vercel 문구가 남아 있다`);
  }
});
