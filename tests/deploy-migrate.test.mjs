// DB 칸·표 만들기(마이그레이션)는 화면 배포(deploy-cf) 맨 앞에서만 돈다. 계기(2027-01-01): 새 칸을 읽는 화면이 칸보다 먼저 나가 종목 글이 모두 안 나왔다.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const DEPLOY = readFileSync('.github/workflows/deploy-cf.yml', 'utf8');
const INGEST = readFileSync('.github/workflows/ingest.yml', 'utf8');
const steps = DEPLOY.split(/^(?=      - )/m);
const at = (s) => steps.findIndex((x) => x.includes(s));

test('Migrate는 deploy-cf에서 화면을 올리기 전에 돌고 수집에는 없다', () => {
  const m = at('db/migrations/*.sql');
  assert.ok(m >= 0 && m < at('npm run cf:deploy'), 'Migrate가 배포보다 앞이 아님');
  assert.ok(!/continue-on-error/.test(steps[m]), '실패를 숨김');
  assert.ok(!/db\/migrations|psql/.test(INGEST), '수집에 마이그레이션이 남아 있음');
  assert.equal(DEPLOY.split('db/migrations/*.sql').length - 1, 1);
});

test('파일마다 한 묶음(psql -1)으로 돌고 잠금은 30초까지만 기다린다', () => {
  const s = steps[at('db/migrations/*.sql')];
  assert.match(s, /psql "\$DATABASE_URL" -1 -v ON_ERROR_STOP=1 -q -c "set local lock_timeout = '30s'" -f "\$f"/);
});

test('DB 폴더만 바뀌어도 deploy-cf가 돈다', () => {
  assert.match(DEPLOY, /paths: \[[^\]]*'db\/\*\*'/);
});

test('DB 주소가 없으면 건너뛰고, Cloudflare 키가 없어도 Migrate는 돈다', () => {
  const m = at('db/migrations/*.sql');
  const co = at('uses: actions/checkout');
  assert.match(steps[m], /-z "\$DATABASE_URL" \]; then .*exit 0/);
  assert.ok(!/steps\.has/.test(steps[m]), 'Cloudflare 키 조건이 Migrate에 걸림');
  assert.ok(co >= 0 && co < m && !/steps\.has/.test(steps[co]), '체크아웃이 Cloudflare 키에 묶임');
});

test('Smoke check가 종목 화면의 불러오지 못함을 실패로 본다', () => {
  assert.match(steps[at('Smoke check')], /\/stock\/[\s\S]*grep -q '불러오지 못함' body\.html; then fail=1/);
});
