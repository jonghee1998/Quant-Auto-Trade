// lib/ 중 DB를 다루는 파일은 docs/impact-map.json dataPaths에 있어야 한다(2026-12-19, 사람 결정 "바꿔").
// dataPaths를 lib/** 통째에서 DB 파일만으로 좁혔기 때문에, DB를 다루는 새 lib 파일이 목록에서 빠지면
// 그 파일만 바꾼 PR이 긴 파이썬·DB 테스트를 건너뛸 수 있다. 이 테스트가 그것을 막는다.
// 목록에 없는 lib 파일(화면 쪽에도 없음)은 엔진이 '모름'으로 보고 전체 테스트를 돌리므로 안전하다(느릴 뿐).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';

const ROOT = path.resolve(import.meta.dirname, '..');
const map = JSON.parse(fs.readFileSync(path.join(ROOT, 'docs/impact-map.json'), 'utf8'));

/** DB를 다루는 흔적: SQL 문장·DB 연결·DB 클라이언트·DATABASE_URL. */
export const DB_MARK = /\bsql\s*`|\bsql\.query\s*\(|\.query\s*\(|DATABASE_URL|from\s+['"](?:pg|postgres|@neondatabase\/[\w-]+|@vercel\/postgres|@supabase\/[\w-]+)['"]|_SQL\s*=|\b(?:select|insert\s+into|delete\s+from)\b[\s\S]{0,200}?\b(?:from|values|where)\b|\bupdate\s+\w+\s+set\b/i;

const toRe = (g) => new RegExp('^' + g.split('**').map((p) => p.split('*').map((s) => s.replace(/[.+?^${}()|[\]\\]/g, '\\$&')).join('[^/]*')).join('.*') + '$');
const inList = (f, list) => (list ?? []).some((g) => toRe(g).test(f));

function libFiles(dir = path.join(ROOT, 'lib'), out = []) {
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, e.name);
    if (e.isDirectory()) libFiles(p, out);
    else if (/\.(ts|tsx|js|mjs)$/.test(e.name)) out.push(path.relative(ROOT, p).split(path.sep).join('/'));
  }
  return out;
}

test('DB를 다루는 lib 파일은 모두 dataPaths에 있다', () => {
  const missing = libFiles().filter((f) => DB_MARK.test(fs.readFileSync(path.join(ROOT, f), 'utf8')) && !inList(f, map.dataPaths));
  assert.deepEqual(missing, [], `DB를 다루는데 docs/impact-map.json dataPaths에 없는 lib 파일: ${missing.join(', ')} — dataPaths에 넣으세요(lightTestPaths에서는 빼기)`);
});

test('dataPaths의 lib 파일과 lightTestPaths의 lib 파일이 겹치지 않고, 실제로 있다', () => {
  const files = new Set(libFiles());
  const data = (map.dataPaths ?? []).filter((g) => g.startsWith('lib/'));
  const light = (map.lightTestPaths ?? []).filter((g) => g.startsWith('lib/'));
  assert.ok(!data.includes('lib/**') || light.length === 0, 'lib/** 통째가 데이터면 화면 쪽 lib 목록은 의미 없음');
  for (const g of [...data, ...light]) if (!g.includes('*')) assert.ok(files.has(g), `목록에 있는데 없는 파일: ${g} (이름이 바뀌었으면 목록도 고치기)`);
  const both = light.filter((g) => data.includes(g));
  assert.deepEqual(both, [], `데이터와 화면 목록에 둘 다 있음: ${both.join(', ')}`);
});

test('DB 흔적 찾기가 실제 모양을 잡는다(잘못 통과 방지)', () => {
  for (const s of ['const rows = await sql`select 1`', 'await sql.query(X, [a])', 'const url = process.env.DATABASE_URL;', "import { neon } from '@neondatabase/serverless';", 'export const RECENT_SQL = `x`', "'select a from t where b = $1'", 'update users set a = 1'])
    assert.ok(DB_MARK.test(s), s);
  for (const s of ['export const fmt = (n) => n.toFixed(1);', "const label = '선택하세요';", 'items.filter((x) => x.selected)'])
    assert.ok(!DB_MARK.test(s), s);
});
