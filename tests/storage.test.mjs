// 표별 저장 공간(lib/storage.ts). 가짜 표 이름(fake_*)과 합성 크기만 쓴다(인터넷·DB 없음).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import {
  FREE_DB_BYTES, STORAGE_WARN_RATIO, TABLE_LIST_LIMIT, TABLE_SIZES_SQL, buildTableSizes,
} from '../lib/storage.ts';

const read = (p) => readFileSync(fileURLToPath(new URL(p, import.meta.url)), 'utf8');
const squash = (s) => s.replace(/\s+/g, ' ').trim();
const row = (name, bytes, est_rows = 10) => ({ name, bytes, est_rows });

test('상수: 무료 512MB, 경고 0.8, 목록 5개', () => {
  assert.equal(FREE_DB_BYTES, 512 * 1024 * 1024);
  assert.equal(STORAGE_WARN_RATIO, 0.8);
  assert.equal(TABLE_LIST_LIMIT, 5);
});

test('buildTableSizes 경계: 79% → 경고 없음, 80% → 경고, 100% → 경고·넘음 아님, 100% 초과 → 넘음', () => {
  const at = (bytes) => buildTableSizes([row('fake_a', bytes)]);
  const p79 = at(Math.floor(FREE_DB_BYTES * 0.79));
  assert.equal(p79.warn, false);
  assert.equal(p79.over, false);
  const p80 = at(FREE_DB_BYTES * 0.8);
  assert.equal(p80.warn, true);
  assert.equal(p80.over, false);
  assert.equal(p80.share, 0.8);
  const p100 = at(FREE_DB_BYTES);
  assert.equal(p100.warn, true);
  assert.equal(p100.over, false);
  const p101 = at(FREE_DB_BYTES + 1);
  assert.equal(p101.warn, true);
  assert.equal(p101.over, true);
  // 여러 표의 합으로 판정한다(문자열 크기 포함)
  const sum = buildTableSizes([row('fake_a', String(FREE_DB_BYTES * 0.5)), row('fake_b', FREE_DB_BYTES * 0.3)]);
  assert.equal(sum.totalBytes, FREE_DB_BYTES * 0.8);
  assert.equal(sum.warn, true);
});

test('buildTableSizes: 음수·문자·빈 크기 행은 버린다, reltuples -1 → rows null', () => {
  const out = buildTableSizes([
    row('fake_ok', '2048', '12.6'),
    row('fake_neg', -5),
    row('fake_txt', 'abc'),
    row('fake_null', null),
    row('fake_empty', ''),
    row('fake_unknown', 1024, -1),
    row('fake_badrows', 512, 'x'),
  ]);
  assert.deepEqual(out.top, [
    { name: 'fake_ok', bytes: 2048, rows: 13 },
    { name: 'fake_unknown', bytes: 1024, rows: null },
    { name: 'fake_badrows', bytes: 512, rows: null },
  ]);
  assert.equal(out.totalBytes, 2048 + 1024 + 512);
});

test('buildTableSizes: 6개 이상 → 크기 큰 5개(같으면 이름순), 합계는 전부', () => {
  const rows = [1, 2, 3, 4, 5, 6, 7].map((i) => row(`fake_${i}`, i * 100));
  rows.push(row('fake_0', 700));
  const out = buildTableSizes(rows);
  assert.equal(out.top.length, TABLE_LIST_LIMIT);
  assert.deepEqual(out.top.map((t) => t.name), ['fake_0', 'fake_7', 'fake_6', 'fake_5', 'fake_4']);
  assert.equal(out.totalBytes, 2800 + 700);
});

test('buildTableSizes: 빈 목록', () => {
  assert.deepEqual(buildTableSizes([]), { totalBytes: 0, share: 0, warn: false, over: false, top: [] });
});

test('lib/storage.ts: 순수 모듈', () => {
  const src = read('../lib/storage.ts');
  for (const bad of ['import', 'server-only', 'process.env', 'Date.now']) assert.ok(!src.includes(bad), bad);
});

test('TABLE_SIZES_SQL: 카탈로그만, relkind r·m(분할 부모 p 없음), 정렬', () => {
  const q = squash(TABLE_SIZES_SQL);
  assert.ok(q.includes("c.relkind in ('r', 'm')"));
  assert.ok(!q.includes("'p'"));
  assert.ok(q.includes("n.nspname = 'public'"));
  assert.ok(q.includes('pg_total_relation_size(c.oid)::bigint'));
  assert.ok(q.includes('c.reltuples::float8'));
  assert.ok(q.endsWith('order by bytes desc, name asc'));
  assert.ok(!/\$\d/.test(q), '인자 없음');
});

/** DB 테스트 파일에서 'create temp table t80_sizes as' 뒤부터 끝 세미콜론 앞까지(공백 정규화) */
const CREATE_HEAD = 'create temp table t80_sizes as';
const extractQuery = (file) => {
  const start = file.indexOf(CREATE_HEAD);
  assert.ok(start >= 0, `'${CREATE_HEAD}' 문장을 찾지 못했다`);
  assert.equal(file.indexOf(CREATE_HEAD, start + 1), -1, `'${CREATE_HEAD}' 문장이 두 번 있다`);
  const bodyStart = start + CREATE_HEAD.length;
  const end = file.indexOf(';', bodyStart);
  assert.ok(end > bodyStart, 't80_sizes 문장의 끝 세미콜론을 찾지 못했다');
  return squash(file.slice(bodyStart, end));
};

test('SQL 한 벌: tests/db/80_table_sizes 복사본이 상수 문장 전체와 같다', () => {
  assert.equal(extractQuery(read('./db/80_table_sizes.test.sql')), squash(TABLE_SIZES_SQL));
});

test('SQL 한 벌 비교: 복사본 끝에 덧붙인 절도 차이로 잡는다', () => {
  const file = read('./db/80_table_sizes.test.sql');
  const tampered = file.replace('order by bytes desc, name asc;', 'order by bytes desc, name asc LIMIT 100;');
  assert.notEqual(tampered, file, '변조 대상 문장을 찾지 못했다');
  assert.notEqual(extractQuery(tampered), squash(TABLE_SIZES_SQL));
  assert.throws(() => extractQuery('select 1;'));
});

test('Python 점검(quant/ingest/storage_check.py)과 같은 기준 값', () => {
  const py = read('../quant/ingest/storage_check.py');
  const num = (name) => {
    const m = py.match(new RegExp(`^${name}\\s*=\\s*(.+)$`, 'm'));
    assert.ok(m, `${name} 정의를 찾지 못했다`);
    const expr = m[1].trim();
    assert.ok(/^[\d.\s*]+$/.test(expr), `${name}은 숫자 곱셈식이어야 한다: ${expr}`);
    return expr.split('*').reduce((a, x) => a * Number(x.trim()), 1);
  };
  assert.equal(num('LIMIT_BYTES'), FREE_DB_BYTES);
  assert.equal(num('WARN_RATIO'), STORAGE_WARN_RATIO);
  assert.equal(num('LIST_LIMIT'), TABLE_LIST_LIMIT);
  // 관계 기준도 같다
  assert.ok(py.includes("c.relkind in ('r', 'm')"));
});

test('lib/status.ts: 상수를 따로 try로 실행한다', () => {
  const src = read('../lib/status.ts');
  assert.ok(src.includes('sql.query(TABLE_SIZES_SQL, [])'));
  assert.ok(src.includes("'getStatus: 표 크기 조회 실패'"));
  assert.ok(src.includes('tables: TableSizes | null'));
});
