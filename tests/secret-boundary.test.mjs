// 비밀값 경계 테스트: 환경변수·비밀값이 서버 밖(클라이언트 번들·배포 설정)으로 나가지 않는지
// TypeScript 구문 트리(ts.createSourceFile)로 검사한다. 주석은 구문 트리에 없으므로 자동으로 빠진다.
// 파일은 읽기만 하고, 위반 메시지에는 '경로: 규칙이름'만 적는다(일치한 값 원문·파서 오류 원문은 적지 않는다).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync, existsSync, statSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import ts from 'typescript';

const SRC_DIRS = ['app/', 'lib/', 'components/'];
const CONFIG_TS = ['next.config.ts', 'open-next.config.ts'];
const WRANGLER = 'wrangler.jsonc';
const RESOLVE_SUFFIXES = ['.ts', '.tsx', '/index.ts', '/index.tsx'];
const PUBLIC_SECRET = /NEXT_PUBLIC_[A-Za-z0-9_]*(KEY|TOKEN|SECRET|PASS|DATABASE|URL)/i;

const isTsFile = (p) => p.endsWith('.ts') || p.endsWith('.tsx');
const inSrc = (p) => SRC_DIRS.some((d) => p.startsWith(d)) && isTsFile(p);

function parse(file) {
  const kind = file.path.endsWith('.tsx') ? ts.ScriptKind.TSX : ts.ScriptKind.TS;
  return ts.createSourceFile(file.path, file.text, ts.ScriptTarget.Latest, true, kind);
}

function walk(node, fn) {
  fn(node);
  ts.forEachChild(node, (c) => walk(c, fn));
}

/** 문자열 리터럴 또는 치환 없는 템플릿 리터럴이면 글자, 아니면 undefined. */
function literalText(node) {
  if (node && (ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node))) return node.text;
  return undefined;
}

/** 파일 맨 앞 지시문 구간(문자열 리터럴만 있는 식 문장들)에 'use client'가 있는가. */
function hasUseClient(sf) {
  for (const st of sf.statements) {
    if (!ts.isExpressionStatement(st) || !ts.isStringLiteral(st.expression)) break;
    if (st.expression.text === 'use client') return true;
  }
  return false;
}

function hasServerOnly(sf) {
  return sf.statements.some(
    (st) => ts.isImportDeclaration(st) && literalText(st.moduleSpecifier) === 'server-only',
  );
}

function hasPublicSecretName(sf) {
  let found = false;
  walk(sf, (n) => {
    if (found) return;
    if (
      ts.isIdentifier(n) ||
      ts.isStringLiteral(n) ||
      ts.isNoSubstitutionTemplateLiteral(n) ||
      ts.isTemplateHead(n) ||
      ts.isTemplateMiddle(n) ||
      ts.isTemplateTail(n)
    ) {
      if (PUBLIC_SECRET.test(n.text)) found = true;
    }
  });
  return found;
}

function isEnvName(name) {
  if (ts.isIdentifier(name) || ts.isStringLiteral(name)) return name.text === 'env';
  if (ts.isComputedPropertyName(name)) return literalText(name.expression) === 'env';
  return false;
}

function hasNextConfigEnv(sf) {
  let found = false;
  walk(sf, (n) => {
    if (found) return;
    if (
      (ts.isPropertyAssignment(n) || ts.isShorthandPropertyAssignment(n) || ts.isMethodDeclaration(n)) &&
      n.parent &&
      ts.isObjectLiteralExpression(n.parent) &&
      isEnvName(n.name)
    ) {
      found = true;
    }
  });
  return found;
}

/** process.env 또는 process['env'] 노드인가. */
function isEnvObject(n) {
  if (ts.isPropertyAccessExpression(n)) {
    return ts.isIdentifier(n.expression) && n.expression.text === 'process' && n.name.text === 'env';
  }
  if (ts.isElementAccessExpression(n)) {
    return (
      ts.isIdentifier(n.expression) &&
      n.expression.text === 'process' &&
      literalText(n.argumentExpression) === 'env'
    );
  }
  return false;
}

const DYNAMIC = Symbol('dynamic'); // 이름을 알 수 없는 읽기(비밀 읽기로 본다)

/** 환경변수 객체 노드 하나가 어떤 이름들을 읽는지. */
function envReads(envNode) {
  const p = envNode.parent;
  if (ts.isPropertyAccessExpression(p) && p.expression === envNode) return [p.name.text];
  if (ts.isElementAccessExpression(p) && p.expression === envNode) {
    const t = literalText(p.argumentExpression);
    return [t === undefined ? DYNAMIC : t];
  }
  if (ts.isVariableDeclaration(p) && p.initializer === envNode && ts.isObjectBindingPattern(p.name)) {
    return p.name.elements.map((el) => {
      if (el.dotDotDotToken) return DYNAMIC;
      const key = el.propertyName ?? el.name;
      if (ts.isIdentifier(key) || ts.isStringLiteral(key)) return key.text;
      if (ts.isComputedPropertyName(key)) return literalText(key.expression) ?? DYNAMIC;
      return DYNAMIC;
    });
  }
  // 통째로 함수 인수로 넘기기·다른 변수에 대입·그 밖의 모든 쓰임은 비밀 읽기로 본다.
  return [DYNAMIC];
}

function readsSecretEnv(sf) {
  let found = false;
  walk(sf, (n) => {
    if (found || !isEnvObject(n)) return;
    if (envReads(n).some((name) => name !== 'NODE_ENV')) found = true;
  });
  return found;
}

/** 런타임 의존 모듈 지정자 목록(type 전용 import/export 제외). */
function runtimeSpecifiers(sf) {
  const out = [];
  walk(sf, (n) => {
    if (ts.isImportDeclaration(n)) {
      const clause = n.importClause;
      if (clause) {
        if (clause.isTypeOnly) return;
        const nb = clause.namedBindings;
        if (
          !clause.name &&
          nb &&
          ts.isNamedImports(nb) &&
          nb.elements.length > 0 &&
          nb.elements.every((e) => e.isTypeOnly)
        ) {
          return;
        }
      }
      const s = literalText(n.moduleSpecifier);
      if (s !== undefined) out.push(s);
    } else if (ts.isExportDeclaration(n) && n.moduleSpecifier) {
      if (n.isTypeOnly) return;
      const ec = n.exportClause;
      if (ec && ts.isNamedExports(ec) && ec.elements.length > 0 && ec.elements.every((e) => e.isTypeOnly)) {
        return;
      }
      const s = literalText(n.moduleSpecifier);
      if (s !== undefined) out.push(s);
    } else if (
      ts.isCallExpression(n) &&
      n.expression.kind === ts.SyntaxKind.ImportKeyword &&
      n.arguments.length === 1
    ) {
      const s = literalText(n.arguments[0]);
      if (s !== undefined) out.push(s);
    }
  });
  return out;
}

function resolveSpecifier(from, spec, known) {
  let base;
  if (spec.startsWith('./') || spec.startsWith('../')) {
    base = path.posix.normalize(path.posix.join(path.posix.dirname(from), spec));
  } else if (spec.startsWith('@/')) {
    base = path.posix.normalize(spec.slice(2));
  } else {
    return undefined; // 패키지 경로는 무시
  }
  // 확장자를 붙여 쓴 import('./source.ts', allowImportingTsExtensions)는 그대로 먼저 찾는다.
  if (/\.tsx?$/.test(base) && known.has(base)) return base;
  for (const suf of RESOLVE_SUFFIXES) {
    if (known.has(base + suf)) return base + suf;
  }
  return undefined;
}

/**
 * 비밀값 경계 위반을 찾는다.
 * @param {{path: string, text: string}[]} files
 * @param {{required?: string[]}} [options]
 * @returns {string[]} '경로: 규칙이름' 목록(중복 없음·정렬)
 */
export function findViolations(files, options = {}) {
  const out = new Set();
  const add = (p, rule) => out.add(`${p}: ${rule}`);
  const paths = new Set(files.map((f) => f.path));

  for (const req of options.required ?? []) {
    if (!paths.has(req)) add(req, 'missing-file');
  }

  const parsed = new Map(); // 소스 파일 경로 → { sf, client, serverOnly }
  for (const file of files) {
    if (file.path === WRANGLER) {
      const { config, error } = ts.parseConfigFileTextToJson(WRANGLER, file.text);
      if (error || config === null || typeof config !== 'object') {
        add(WRANGLER, 'wrangler-unreadable');
      } else {
        const s = JSON.stringify(config);
        if (['DATABASE_URL', 'postgres://', 'postgresql://'].some((k) => s.includes(k))) {
          add(WRANGLER, 'wrangler-secret');
        }
      }
      continue;
    }
    const src = inSrc(file.path);
    const cfg = CONFIG_TS.includes(file.path);
    if (!src && !cfg) continue;
    const sf = parse(file);
    if (hasPublicSecretName(sf)) add(file.path, 'public-secret-name');
    if (file.path === 'next.config.ts' && hasNextConfigEnv(sf)) add(file.path, 'next-config-env');
    if (!src) continue;
    const client = hasUseClient(sf);
    const serverOnly = hasServerOnly(sf);
    parsed.set(file.path, { sf, client, serverOnly });
    if (readsSecretEnv(sf)) {
      if (!serverOnly) add(file.path, 'env-needs-server-only');
      if (client) add(file.path, 'env-in-client');
    }
  }

  // import 그래프(로컬 런타임 의존 경로)
  const known = new Set(parsed.keys());
  const edges = new Map();
  for (const [p, info] of parsed) {
    const targets = [];
    for (const spec of runtimeSpecifiers(info.sf)) {
      const r = resolveSpecifier(p, spec, known);
      if (r) targets.push(r);
    }
    edges.set(p, targets);
  }
  for (const [p, info] of parsed) {
    if (!info.client) continue;
    const seen = new Set([p]);
    const stack = [...edges.get(p)];
    while (stack.length) {
      const cur = stack.pop();
      if (seen.has(cur)) continue;
      seen.add(cur);
      if (parsed.get(cur).serverOnly) {
        add(p, 'client-reaches-server');
        break;
      }
      stack.push(...edges.get(cur));
    }
  }

  return [...out].sort();
}

// ---------- 실제 저장소 파일 ----------

const ROOT = fileURLToPath(new URL('../', import.meta.url));

function readTree(rel, acc) {
  const abs = path.join(ROOT, rel);
  if (!existsSync(abs)) return acc;
  for (const name of readdirSync(abs).sort()) {
    const childRel = `${rel}/${name}`;
    const st = statSync(path.join(abs, name));
    if (st.isDirectory()) readTree(childRel, acc);
    else if (isTsFile(name)) acc.push({ path: childRel, text: readFileSync(path.join(abs, name), 'utf8') });
  }
  return acc;
}

test('실제 저장소 파일: 비밀값 경계 위반 0건 (필수 설정 파일 포함)', () => {
  const files = [];
  for (const d of ['app', 'lib', 'components']) readTree(d, files);
  const required = ['next.config.ts', 'open-next.config.ts', 'wrangler.jsonc'];
  for (const p of required) {
    const abs = path.join(ROOT, p);
    if (existsSync(abs)) files.push({ path: p, text: readFileSync(abs, 'utf8') });
  }
  assert.ok(files.some((f) => f.path.startsWith('lib/')), 'lib/ 파일을 읽어야 한다');
  assert.deepEqual(findViolations(files, { required }), []);
});

// ---------- 가짜 입력 ----------

const SERVER_SOURCE = { path: 'lib/source.ts', text: "import 'server-only';\n" };
const f = (p, ...lines) => ({ path: p, text: lines.join('\n') + '\n' });

test('(1) use client + server-only + DATABASE_URL 읽기 → env-in-client만', () => {
  const files = [
    f('app/Fake.tsx', "'use client';", "import 'server-only';", 'export const u = process.env.DATABASE_URL;'),
  ];
  assert.deepEqual(findViolations(files), ['app/Fake.tsx: env-in-client']);
});

test('(2) server-only 없이 process.env.FAKE_TOKEN → env-needs-server-only만', () => {
  const files = [f('lib/fake.ts', 'export const t = process.env.FAKE_TOKEN;')];
  assert.deepEqual(findViolations(files), ['lib/fake.ts: env-needs-server-only']);
});

test("(3) process.env['FAKE_TOKEN'] → env-needs-server-only만", () => {
  const files = [f('lib/fake.ts', "export const t = process.env['FAKE_TOKEN'];")];
  assert.deepEqual(findViolations(files), ['lib/fake.ts: env-needs-server-only']);
});

test('(4) const { FAKE_TOKEN } = process.env → env-needs-server-only만', () => {
  const files = [f('lib/fake.ts', 'const { FAKE_TOKEN } = process.env;', 'export const t = FAKE_TOKEN;')];
  assert.deepEqual(findViolations(files), ['lib/fake.ts: env-needs-server-only']);
});

test('(5) NODE_ENV와 FAKE_TOKEN 함께 읽기 → env-needs-server-only만', () => {
  const files = [
    f('lib/fake.ts', 'export const m = process.env.NODE_ENV;', 'export const t = process.env.FAKE_TOKEN;'),
  ];
  assert.deepEqual(findViolations(files), ['lib/fake.ts: env-needs-server-only']);
});

test('(6) NODE_ENV만 읽기 → 0건', () => {
  const files = [f('lib/fake.ts', "export const dev = process.env.NODE_ENV !== 'production';")];
  assert.deepEqual(findViolations(files), []);
});

test('(7) NEXT_PUBLIC_ 비밀 이름 문자열 (server-only 파일) → public-secret-name만', () => {
  const files = [
    f('lib/fake.ts', "import 'server-only';", "export const FAKE_PUBLIC = 'NEXT_PUBLIC_FAKE_API_KEY';"),
  ];
  assert.deepEqual(findViolations(files), ['lib/fake.ts: public-secret-name']);
});

test('(8) use client가 server-only 모듈을 직접 import → client-reaches-server만', () => {
  const files = [
    f('app/Fake.tsx', "'use client';", "import { readMarket } from '@/lib/source';", 'export const r = readMarket;'),
    SERVER_SOURCE,
  ];
  assert.deepEqual(findViolations(files), ['app/Fake.tsx: client-reaches-server']);
});

test('(9) 중간 모듈을 거친 간접 경로 → client-reaches-server만', () => {
  const files = [
    f('app/Fake.tsx', "'use client';", "import { readMarket } from '../lib/mid';", 'export const r = readMarket;'),
    f('lib/mid.ts', "export { readMarket } from './source';"),
    SERVER_SOURCE,
  ];
  assert.deepEqual(findViolations(files), ['app/Fake.tsx: client-reaches-server']);
});

test('(10) import type만 하면 → 0건', () => {
  const files = [
    f('app/Fake.tsx', "'use client';", "import type { X } from '@/lib/source';", 'export type Y = X;'),
    SERVER_SOURCE,
  ];
  assert.deepEqual(findViolations(files), []);
});

test('(11) wrangler vars에 postgres:// 값 → wrangler-secret만', () => {
  const files = [
    f('wrangler.jsonc', '{', '  "name": "fake-worker",', '  "vars": { "FAKE_DB": "postgres://user:pw@example.invalid/db" }', '}'),
  ];
  assert.deepEqual(findViolations(files), ['wrangler.jsonc: wrangler-secret']);
});

test('(12) wrangler 주석에만 DATABASE_URL·postgres:// → 0건', () => {
  const files = [
    f(
      'wrangler.jsonc',
      '// DATABASE_URL은 wrangler secret으로 넣는다 (postgres://example.invalid 같은 값은 쓰지 않는다)',
      '{',
      '  "name": "fake-worker" /* postgres://example.invalid */',
      '}',
    ),
  ];
  assert.deepEqual(findViolations(files), []);
});

test('(13) 정상 server-only 파일 + 주석에만 NEXT_PUBLIC_ 언급 → 0건', () => {
  const files = [
    f('lib/fake.ts', "import 'server-only';", 'export const t = process.env.FAKE_TOKEN;'),
    f('lib/note.ts', '// NEXT_PUBLIC_FAKE_API_KEY 같은 이름은 쓰지 않는다', 'export const n = 1;'),
  ];
  assert.deepEqual(findViolations(files), []);
});

test('(14) use client 파일의 동적 import → client-reaches-server만', () => {
  const files = [
    f(
      'app/Fake.tsx',
      "'use client';",
      'export async function load() {',
      "  const m = await import('@/lib/source');",
      '  return m;',
      '}',
    ),
    SERVER_SOURCE,
  ];
  assert.deepEqual(findViolations(files), ['app/Fake.tsx: client-reaches-server']);
});

test("(15) 'use strict' 다음 'use client' → client-reaches-server만", () => {
  const files = [
    f(
      'app/Fake.tsx',
      "'use strict';",
      "'use client';",
      "import { readMarket } from '@/lib/source';",
      'export const r = readMarket;',
    ),
    SERVER_SOURCE,
  ];
  assert.deepEqual(findViolations(files), ['app/Fake.tsx: client-reaches-server']);
});

test('(16) next.config env:{…} → next-config-env만', () => {
  const files = [
    f(
      'next.config.ts',
      'const nextConfig = { env: { FAKE_TOKEN: process.env.FAKE_TOKEN } };',
      'export default nextConfig;',
    ),
  ];
  assert.deepEqual(findViolations(files), ['next.config.ts: next-config-env']);
});

test('(17) process.env[변수] 동적 접근 → env-needs-server-only만', () => {
  const files = [f('lib/fake.ts', "const k = 'FAKE_TOKEN';", 'export const t = process.env[k];')];
  assert.deepEqual(findViolations(files), ['lib/fake.ts: env-needs-server-only']);
});

test('(18) 이름 바꾼 구조 분해 → env-needs-server-only만', () => {
  const files = [f('lib/fake.ts', 'const { FAKE_TOKEN: t } = process.env;', 'export const v = t;')];
  assert.deepEqual(findViolations(files), ['lib/fake.ts: env-needs-server-only']);
});

test('(19) process.env를 통째로 함수 인수로 전달 → env-needs-server-only만', () => {
  const files = [
    f('lib/fake.ts', 'declare function useConfig(e: unknown): unknown;', 'export const c = useConfig(process.env);'),
  ];
  assert.deepEqual(findViolations(files), ['lib/fake.ts: env-needs-server-only']);
});

test('(20) use client + server-only 없음 + FAKE_TOKEN → 두 규칙', () => {
  const files = [f('app/Fake.tsx', "'use client';", 'export const t = process.env.FAKE_TOKEN;')];
  assert.deepEqual(findViolations(files), ['app/Fake.tsx: env-in-client', 'app/Fake.tsx: env-needs-server-only']);
});

test("(21) use client + process['env'].FAKE_TOKEN → 두 규칙", () => {
  const files = [f('app/Fake.tsx', "'use client';", "export const t = process['env'].FAKE_TOKEN;")];
  assert.deepEqual(findViolations(files), ['app/Fake.tsx: env-in-client', 'app/Fake.tsx: env-needs-server-only']);
});

test("(22) next.config 계산된 ['env'] 속성 → next-config-env만", () => {
  const files = [
    f(
      'next.config.ts',
      "const nextConfig = { ['env']: { FAKE_TOKEN: process.env.FAKE_TOKEN } };",
      'export default nextConfig;',
    ),
  ];
  assert.deepEqual(findViolations(files), ['next.config.ts: next-config-env']);
});

test('(23) 닫는 중괄호 빠진 wrangler.jsonc → wrangler-unreadable만', () => {
  const files = [{ path: 'wrangler.jsonc', text: '{ "name": "fake-worker"' }];
  assert.deepEqual(findViolations(files), ['wrangler.jsonc: wrangler-unreadable']);
});

test('(24) 필수 파일 누락 → missing-file만', () => {
  const files = [f('lib/fake.ts', 'export const n = 1;')];
  assert.deepEqual(findViolations(files, { required: ['wrangler.jsonc'] }), ['wrangler.jsonc: missing-file']);
});

test('(추가) .ts 확장자를 붙인 상대 경로 import → client-reaches-server만', () => {
  const files = [
    f('app/Fake.tsx', "'use client';", "import { readMarket } from '../lib/source.ts';", 'export const r = readMarket;'),
    f('lib/source.ts', "import 'server-only';", 'export const readMarket = () => process.env.FAKE_TOKEN;'),
  ];
  assert.deepEqual(findViolations(files), ['app/Fake.tsx: client-reaches-server']);
});

test("(추가) '@/' 별칭 + .tsx 확장자 import → client-reaches-server만", () => {
  const files = [
    f('app/Fake.tsx', "'use client';", "import { Panel } from '@/components/Panel.tsx';", 'export const p = Panel;'),
    f('components/Panel.tsx', "import 'server-only';", 'export const Panel = 1;'),
  ];
  assert.deepEqual(findViolations(files), ['app/Fake.tsx: client-reaches-server']);
});
