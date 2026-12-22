// PRODUCT.md·DESIGN.md가 있고, DESIGN.md 앞머리 색이 app/globals.css :root와 일치하는지 본다.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';

const read = (p) => readFileSync(new URL(`../${p}`, import.meta.url), 'utf8');

/** #fff → #ffffff, 대소문자 무시. */
export function normHex(h) {
  let x = h.replace(/^#/, '').toLowerCase();
  if (x.length === 3) x = [...x].map((c) => c + c).join('');
  return `#${x}`;
}

/** :root { ... } 블록에서 `--이름:#hex` 쌍을 뽑는다. */
export function rootHexVars(css) {
  const m = css.match(/:root\s*\{([^}]*)\}/);
  if (!m) return [];
  return [...m[1].matchAll(/--([\w-]+)\s*:\s*(#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?)\s*(?=;)/g)].map((r) => [r[1], r[2]]);
}

/** 맨 앞 '---' 앞머리 문자열(없으면 null). */
export function frontmatter(md) {
  const m = md.replace(/^﻿/, '').match(/^---\r?\n([\s\S]*?)\r?\n---(?:\r?\n|$)/);
  return m ? m[1] : null;
}

export function frontmatterHexSet(fm) {
  return new Set([...fm.matchAll(/#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b/g)].map((r) => normHex(r[0])));
}

test('PRODUCT.md·DESIGN.md가 있다', () => {
  assert.ok(existsSync(new URL('../PRODUCT.md', import.meta.url)));
  assert.ok(existsSync(new URL('../DESIGN.md', import.meta.url)));
});

test('PRODUCT.md ## Platform 첫 내용 줄이 web', () => {
  const lines = read('PRODUCT.md').split(/\r?\n/);
  const i = lines.findIndex((l) => /^## Platform\s*$/.test(l));
  assert.ok(i >= 0, '## Platform 절이 없다');
  const first = lines.slice(i + 1).find((l) => l.trim() !== '');
  assert.equal(first?.trim(), 'web');
});

test('DESIGN.md가 --- YAML 앞머리로 시작한다', () => {
  const md = read('DESIGN.md').replace(/^﻿/, '');
  assert.ok(md.startsWith('---'), "'---'로 시작해야 한다");
  assert.ok(frontmatter(md) !== null, '앞머리를 닫는 --- 가 없다');
});

test('globals.css :root의 모든 hex 변수가 DESIGN.md 앞머리에 정확히 있다', () => {
  const vars = rootHexVars(read('app/globals.css'));
  assert.ok(vars.length > 0, ':root에서 hex 변수를 하나도 못 뽑았다');
  const fm = frontmatter(read('DESIGN.md'));
  assert.ok(fm !== null, 'DESIGN.md 앞머리가 없다');
  const have = frontmatterHexSet(fm);
  assert.ok(have.size > 0, 'DESIGN.md 앞머리에서 hex를 하나도 못 뽑았다');
  const missing = vars.filter(([, v]) => !have.has(normHex(v))).map(([n, v]) => `--${n}:${v}`);
  assert.deepEqual(missing, [], `DESIGN.md 앞머리에 없는 토큰: ${missing.join(', ')}`);
});

test('헬퍼: 정규화·추출은 부분 문자열로 맞추지 않는다', () => {
  assert.equal(normHex('#FFF'), '#ffffff');
  assert.deepEqual(rootHexVars(':root { --a:#fff; --b:#C8241B; }'), [['a', '#fff'], ['b', '#C8241B']]);
  assert.deepEqual(rootHexVars('body { color:red }'), []);
  assert.ok(!frontmatterHexSet('c: "#F3F4F10"').has('#f3f4f1'));
  assert.equal(frontmatter('# no front'), null);
});

test('PRODUCT.md에 옛 목표 문구가 없다', () => {
  const p = read('PRODUCT.md');
  assert.ok(!p.includes('잃을 땐 조금'));
  assert.ok(!/미국 상장 S&P ?500 ETF/.test(p));
});
