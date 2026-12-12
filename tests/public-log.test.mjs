// 공개 로그 규칙(docs/ORCH_MANUAL.md '## 공개 로그 규칙')의 워크플로 본문 검사.
// .github/workflows/*.yml은 읽기만 한다.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';

// deploy-cf.yml을 고치는 PM PR이 이 목록을 함께 비운다.
// (보호 경로라 이 저장소 스텝은 고칠 수 없다. 새 위반이 생기거나, 고친 뒤 목록을 안 비우면 아래 실제 워크플로 테스트가 실패한다.)
export const PENDING_PM_PR = [
  'deploy-cf.yml:48 옛 빈 데이터 문구',
  'deploy-cf.yml:58 응답 본문 출력 (body.html)',
];

// 처리 순서(워크플로마다)
// 1) 줄: '#'로 시작하는 주석 줄은 건너뛰고, 줄 끝 백슬래시로 이어진 줄은 한 줄로 합친다(줄 번호는 시작 줄).
// 2) YAML: 'key: 값'·'- key: 값'·따옴표 키('"run": 값')·인라인 매핑('- { name: x, run: 값 }')은 값만 셸로 본다.
//    'jobs: # test'처럼 값이 주석뿐인 키 줄은 빈 값이고, 다음 줄부터 계속 본다. 블록(|·>) 본문 줄은 그대로 셸이다.
// 3) 셸: 따옴표·이스케이프·$(...)·`...`·${{ }}(평가하지 않고 공백만 맞춘 글자 그대로)를 읽어
//    ; && || | ( ) 와 if/then/for/do 같은 예약어로 명령을 나누고, 리다이렉트(< > >> >&)를 따로 둔다.
// 4) 평가: curl -o/--output 파일(/dev/null 제외)을 응답 파일로 모은다(워크플로 전체, 줄 순서 무관 — 고정점).
//    명령마다 옵션값(head -n 5의 5)·스크립트(sed·awk·grep의 첫 인자, -e/-f 값)를 입력 파일과 구분해
//    응답 파일을 읽는지 보고, 파이프·명령 치환·변수를 따라 그 내용이 로그(표준 출력)에 닿으면 위반이다.
//    wc·rm 같은 조용한 명령, > /dev/null·> 파일로 보낸 출력은 로그에 닿지 않는다(> 파일은 그 파일이 응답 파일이 됨).
const OLD_EMPTY_WORDING = '예시 ' + '값';
const MSG_BODY = '응답 본문 출력';
const MSG_OLD = '옛 빈 데이터 문구';

// 명령별 인자 규칙. short/long: 값을 하나 받는 옵션. script: 스크립트를 주는 옵션(있으면 첫 인자가 스크립트가 아님).
// scriptFirst: 첫 인자가 스크립트(파일 아님). quiet: 내용 없이 결과만 내는 옵션.
const READ = {
  head: { short: 'nc', long: ['--lines', '--bytes'] },
  tail: { short: 'ncs', long: ['--lines', '--bytes', '--sleep-interval', '--pid', '--max-unchanged-stats'] },
  cat: {},
  tac: { short: 's', long: ['--separator'] },
  nl: { short: 'bdfhilnsvw' },
  less: { short: 'bhjkoOpPtTxyz#' },
  more: { short: 'n' },
  strings: { short: 'nte' },
  base64: { short: 'w' },
  xxd: { short: 'cglso' },
  od: { short: 'AjNStw' },
  sort: { short: 'ktoST' },
  uniq: { short: 'fsw' },
  cut: { short: 'bcdf' },
  fold: { short: 'w' },
  fmt: { short: 'w' },
  rev: {},
  sed: { short: 'efl', long: ['--expression', '--file', '--line-length'], script: { short: 'ef', long: ['--expression', '--file'] }, scriptFirst: true },
  awk: { short: 'fvF', long: ['--file', '--assign', '--field-separator'], script: { short: 'f', long: ['--file'] }, scriptFirst: true },
  grep: {
    short: 'efmABC',
    long: ['--regexp', '--file', '--max-count', '--after-context', '--before-context', '--context'],
    script: { short: 'ef', long: ['--regexp', '--file'] },
    scriptFirst: true,
    quiet: { short: 'qclL', long: ['--quiet', '--silent', '--count', '--files-with-matches', '--files-without-match'] },
  },
  jq: { short: 'f', long2: ['--arg', '--argjson', '--slurpfile', '--rawfile'], script: { short: 'f', long: ['--from-file'] }, scriptFirst: true },
};
READ.gawk = READ.mawk = READ.awk;
READ.egrep = READ.fgrep = READ.grep;
// 표준 입력만 거쳐 내보내는 명령(인자는 파일이 아님).
const FILTER = new Set(['tr']);
// 내용을 표준 출력으로 내지 않는 명령.
const SILENT = new Set([
  'wc', 'md5sum', 'sha1sum', 'sha256sum', 'sha512sum', 'cksum', 'rm', 'test', '[', '[[', 'true', 'false', ':',
  'stat', 'ls', 'du', 'file', 'mkdir', 'touch', 'exit', 'return', 'cd', 'sleep', 'export', 'unset', 'set', 'shift',
  'cmp', 'chmod',
]);
const PRINT = new Set(['echo', 'printf']);
// 명령 자리에서 건너뛰는 낱말(다음 낱말이 명령).
const KEYWORDS = new Set(['if', 'then', 'else', 'elif', 'fi', 'do', 'done', 'while', 'until', '!', '{', '}', 'esac', 'sudo', 'command', 'builtin', 'exec', 'nohup', 'time']);
// 다음 구분자(; 등)까지 명령이 아닌 낱말이 오는 예약어.
const SKIP_TO_SEP = new Set(['for', 'select', 'case']);
// 로그·공개 기록으로 가는 리다이렉트 대상.
const PUBLIC_SINK = new Set(['$GITHUB_STEP_SUMMARY', '/dev/stdout', '/dev/stderr', '/dev/tty']);
const CURL_SHORT_VALUE = 'AbcCdDeEFHKmorPQtTuUwxXyYz';
const CURL_LONG_VALUE = new Set([
  '--max-time', '--header', '--data', '--data-raw', '--data-binary', '--data-urlencode', '--write-out', '--request',
  '--user', '--user-agent', '--connect-timeout', '--retry', '--retry-delay', '--retry-max-time', '--form', '--cookie',
  '--referer', '--proxy', '--url', '--dump-header', '--config', '--output-dir', '--cacert', '--range',
]);

const union = (into, from) => { if (from) for (const x of from) into.add(x); return into; };
// 같은 경로 판정: 따옴표는 낱말 읽기에서 빠지고, ${NAME}→$NAME, 앞의 ./ 를 뗀다. ${{ }}는 글자 그대로(공백만 맞춤).
const normPath = (p) => p.replace(/\$\{([A-Za-z_]\w*)\}/g, '$$$1').replace(/^(?:\.\/)+/, '');

// ---- 1) 줄 ----
function logicalLines(body) {
  const phys = body.replace(/\r/g, '').split('\n');
  const out = [];
  for (let i = 0; i < phys.length; i++) {
    if (phys[i].trim().startsWith('#')) continue;
    const line = i + 1;
    let text = phys[i];
    while (/(?:^|[^\\])(?:\\\\)*\\$/.test(text) && i + 1 < phys.length) text = text.slice(0, -1) + phys[++i];
    out.push({ text, line });
  }
  return out;
}

// ---- 2) YAML ----
const YAML_KEY = /^\s*(?:-\s+)?(["']?)([A-Za-z_][\w.-]*)\1\s*:(?:\s+(.*))?$/;
const FLOW_MAP = /^\s*(?:-\s+)?\{(.*)\}\s*(?:#.*)?$/;

function yamlValue(raw) {
  const v = raw.trim();
  if (!v || v.startsWith('#') || /^[|>][-+0-9]*\s*(?:#.*)?$/.test(v)) return '';
  let m = /^"((?:[^"\\]|\\.)*)"\s*(?:#.*)?$/.exec(v);
  if (m) return m[1].replace(/\\(.)/g, (_, c) => (c === 'n' ? '\n' : c === 't' ? '\t' : c));
  m = /^'((?:[^']|'')*)'\s*(?:#.*)?$/.exec(v);
  if (m) return m[1].replace(/''/g, "'");
  return v;
}

function splitTop(s) {
  const parts = [];
  let cur = '';
  let q = null;
  let depth = 0;
  for (const c of s) {
    if (q) { if (c === q) q = null; cur += c; continue; }
    if (c === '"' || c === "'") q = c;
    else if (c === '[' || c === '{') depth++;
    else if (c === ']' || c === '}') depth--;
    else if (c === ',' && depth === 0) { parts.push(cur); cur = ''; continue; }
    cur += c;
  }
  parts.push(cur);
  return parts;
}

function shellParts(text) {
  const flow = FLOW_MAP.exec(text);
  if (flow) {
    return splitTop(flow[1]).map((kv) => {
      const m = YAML_KEY.exec(kv);
      return m ? yamlValue(m[3] ?? '') : '';
    });
  }
  const m = YAML_KEY.exec(text);
  return [m ? yamlValue(m[3] ?? '') : text];
}

// ---- 3) 셸 ----
function matchParen(s, open) {
  let depth = 0;
  for (let k = open; k < s.length; k++) {
    const c = s[k];
    if (c === '\\') { k++; continue; }
    if (c === "'") { const e = s.indexOf("'", k + 1); k = e < 0 ? s.length : e; continue; }
    if (c === '"') { k++; while (k < s.length && s[k] !== '"') { if (s[k] === '\\') k++; k++; } continue; }
    if (c === '(') depth++;
    else if (c === ')' && --depth === 0) return k + 1;
  }
  return s.length;
}

function readDollar(s, i, w) {
  if (s.startsWith('$((', i)) { const e = matchParen(s, i + 1); w.v += s.slice(i, e); return e; }
  if (s.startsWith('$(', i)) { const e = matchParen(s, i + 1); w.subs.push(s.slice(i + 2, e - 1)); w.v += '\u0001'; return e; }
  if (s.startsWith('${{', i)) {
    const j = s.indexOf('}}', i);
    const e = j < 0 ? s.length : j;
    w.v += `\${{ ${s.slice(i + 3, e).trim().replace(/\s+/g, ' ')} }}`;
    return e + 2;
  }
  if (s.startsWith('${', i)) { const j = s.indexOf('}', i); const e = j < 0 ? s.length : j + 1; w.v += s.slice(i, e); return e; }
  w.v += '$';
  return i + 1;
}

function readBacktick(s, i, w) {
  const j = s.indexOf('`', i + 1);
  const e = j < 0 ? s.length : j;
  w.subs.push(s.slice(i + 1, e));
  w.v += '\u0001';
  return e + 1;
}

const OP = /^(?:&>>|&>|\d*>>|\d*>&|\d*>\||\d*>|\d*<<<|\d*<<-|\d*<<|\d*<&|\d*<|\|\||\|&|\||&&|;;|;|&|\(|\))/;

function tokenize(s) {
  const toks = [];
  let i = 0;
  while (i < s.length) {
    const c = s[i];
    if (c === ' ' || c === '\t' || c === '\n') { i++; continue; }
    if (c === '#') break; // 낱말 첫 글자의 # 부터는 주석
    const op = OP.exec(s.slice(i));
    if (op) { toks.push({ t: 'op', v: op[0] }); i += op[0].length; continue; }
    const w = { t: 'w', v: '', subs: [] };
    while (i < s.length) {
      const ch = s[i];
      if (ch === '\\') { w.v += s[i + 1] ?? ''; i += 2; continue; }
      if (ch === "'") { const j = s.indexOf("'", i + 1); const e = j < 0 ? s.length : j; w.v += s.slice(i + 1, e); i = e + 1; continue; }
      if (ch === '"') {
        i++;
        while (i < s.length && s[i] !== '"') {
          const d = s[i];
          if (d === '\\' && '$`"\\'.includes(s[i + 1])) { w.v += s[i + 1]; i += 2; continue; }
          if (d === '$') { i = readDollar(s, i, w); continue; }
          if (d === '`') { i = readBacktick(s, i, w); continue; }
          w.v += d;
          i++;
        }
        i++;
        continue;
      }
      if (ch === '$') { i = readDollar(s, i, w); continue; }
      if (ch === '`') { i = readBacktick(s, i, w); continue; }
      if (' \t\n|&;()<>'.includes(ch)) break;
      w.v += ch;
      i++;
    }
    toks.push(w);
  }
  return toks;
}

// 결과: 파이프라인 목록. 파이프라인 = 명령 목록, 명령 = { words, assigns, redirs }.
function parse(tokens) {
  const pipes = [];
  let pipe = [];
  let cmd = { words: [], assigns: [], redirs: [] };
  let skip = false;
  const endCmd = () => {
    if (cmd.words.length || cmd.assigns.length || cmd.redirs.length) pipe.push(cmd);
    cmd = { words: [], assigns: [], redirs: [] };
  };
  const endPipe = () => { endCmd(); if (pipe.length) pipes.push(pipe); pipe = []; skip = false; };
  for (let k = 0; k < tokens.length; k++) {
    const t = tokens[k];
    if (t.t === 'op') {
      if (t.v === '|' || t.v === '|&') { endCmd(); continue; }
      if (/[<>]/.test(t.v)) {
        const target = tokens[k + 1]?.t === 'w' ? tokens[++k] : null;
        if (!skip) cmd.redirs.push({ op: t.v, target });
        continue;
      }
      endPipe();
      continue;
    }
    if (skip) continue;
    if (!cmd.words.length) {
      const a = /^([A-Za-z_]\w*)\+?=/.exec(t.v);
      if (a) { cmd.assigns.push({ name: a[1], word: t }); continue; }
      if (KEYWORDS.has(t.v)) continue;
      if (SKIP_TO_SEP.has(t.v)) { skip = true; continue; }
    }
    cmd.words.push(t);
  }
  endPipe();
  return pipes;
}

function parseArgs(spec, args) {
  const short = spec.short ?? '';
  const long = spec.long ?? [];
  const long2 = spec.long2 ?? [];
  const sShort = spec.script?.short ?? '';
  const sLong = spec.script?.long ?? [];
  const qShort = spec.quiet?.short ?? '';
  const qLong = spec.quiet?.long ?? [];
  const operands = [];
  let scriptGiven = false;
  let quiet = false;
  let opts = true;
  for (let k = 0; k < args.length; k++) {
    const a = args[k].v;
    if (opts && a === '--') { opts = false; continue; }
    if (opts && a.startsWith('--')) {
      const name = a.split('=')[0];
      if (sLong.includes(name)) scriptGiven = true;
      if (qLong.includes(name)) quiet = true;
      if (!a.includes('=')) { if (long.includes(name)) k++; else if (long2.includes(name)) k += 2; }
      continue;
    }
    if (opts && a.length > 1 && a.startsWith('-')) {
      for (let j = 1; j < a.length; j++) {
        const ch = a[j];
        if (sShort.includes(ch)) scriptGiven = true;
        if (qShort.includes(ch)) quiet = true;
        if (short.includes(ch)) { if (j === a.length - 1) k++; break; }
      }
      continue;
    }
    operands.push(a);
  }
  if (spec.scriptFirst && !scriptGiven) operands.shift();
  return { files: operands.filter((f) => f !== '-'), quiet };
}

function curlOutputs(args) {
  const out = [];
  for (let k = 0; k < args.length; k++) {
    const a = args[k].v;
    if (a === '--output') { if (k + 1 < args.length) out.push(args[++k].v); continue; }
    if (a.startsWith('--output=')) { out.push(a.slice('--output='.length)); continue; }
    if (a.startsWith('--')) { if (CURL_LONG_VALUE.has(a)) k++; continue; }
    if (a.length > 1 && a.startsWith('-')) {
      for (let j = 1; j < a.length; j++) {
        const ch = a[j];
        if (!CURL_SHORT_VALUE.includes(ch)) continue;
        const val = j < a.length - 1 ? a.slice(j + 1) : args[++k]?.v;
        if (ch === 'o' && val !== undefined) out.push(val);
        break;
      }
    }
  }
  return out.map(normPath).filter((f) => f && f !== '/dev/null');
}

// ---- 4) 평가 ----
// 반환: 명령의 표준 출력에 실린 응답 파일 이름 집합.
function evalPipe(pipe, ctx, line) {
  let stream = new Set();
  for (const cmd of pipe) stream = evalCmd(cmd, stream, ctx, line);
  return stream;
}

function evalText(text, ctx, line) {
  const out = new Set();
  for (const pipe of parse(tokenize(text))) union(out, evalPipe(pipe, ctx, line));
  return out;
}

function wordBody(w, ctx, line) {
  const out = new Set();
  for (const inner of w.subs) union(out, evalText(inner, ctx, line));
  for (const m of w.v.matchAll(/\$\{?([A-Za-z_]\w*)/g)) union(out, ctx.vars.get(m[1]));
  return out;
}

function addVar(ctx, name, files) {
  if (!files.size) return;
  if (!ctx.vars.has(name)) ctx.vars.set(name, new Set());
  union(ctx.vars.get(name), files);
}

function evalCmd(cmd, streamIn, ctx, line) {
  for (const a of cmd.assigns) addVar(ctx, a.name, wordBody(a.word, ctx, line));
  const argBodies = cmd.words.map((w) => wordBody(w, ctx, line));
  for (const r of cmd.redirs) if (r.target) wordBody(r.target, ctx, line);
  if (!cmd.words.length) return new Set();

  const name = cmd.words[0].v.replace(/^.*\//, '');
  const args = cmd.words.slice(1);
  // 표준 입력: < 파일이 있으면 그 파일, 없으면 파이프 앞 단계.
  let stdin = streamIn;
  for (const r of cmd.redirs) {
    if (r.target && /^\d*<$/.test(r.op)) {
      const f = normPath(r.target.v);
      stdin = ctx.files.has(f) ? new Set([f]) : new Set();
    }
  }

  let out = new Set();
  if (name === 'curl') {
    const outs = curlOutputs(args);
    for (const f of outs) ctx.files.add(f);
    if (!outs.length) {
      for (const r of cmd.redirs) {
        if (r.target && /^(?:1?>>?|1?>\||&>>?)$/.test(r.op)) {
          const f = normPath(r.target.v);
          if (f !== '/dev/null' && !PUBLIC_SINK.has(f)) ctx.files.add(f);
        }
      }
    }
    return new Set();
  } else if (PRINT.has(name)) {
    const text = args.map((w) => w.v).join(' ').replace(/\s+/g, ' ');
    if (name === 'echo' && text.includes(OLD_EMPTY_WORDING)) ctx.problems.add(`${line}\t${MSG_OLD}`);
    for (const b of argBodies.slice(1)) union(out, b);
  } else if (name === 'read') {
    for (const a of args) if (!a.v.startsWith('-')) addVar(ctx, a.v, stdin);
  } else if (SILENT.has(name)) {
    // 출력 없음
  } else if (name === 'tee') {
    out = new Set(stdin);
    if (out.size) for (const a of args) if (!a.v.startsWith('-')) {
      const f = normPath(a.v);
      if (!PUBLIC_SINK.has(f) && f !== '/dev/null') ctx.files.add(f);
    }
  } else if (FILTER.has(name)) {
    out = new Set(stdin);
  } else if (READ[name]) {
    const { files, quiet } = parseArgs(READ[name], args);
    if (files.length) for (const f of files.map(normPath)) { if (ctx.files.has(f)) out.add(f); }
    else union(out, stdin);
    if (quiet) out = new Set();
  } else {
    // 모르는 명령: 받은 입력을 그대로 내보낼 수 있다고 본다(보수적).
    out = new Set(stdin);
  }

  // 표준 출력 리다이렉트: 파일로 보내면 로그에 닿지 않고 그 파일이 응답 파일이 된다.
  for (const r of cmd.redirs) {
    if (!r.target || !/^(?:1?>>?|1?>\||&>>?)$/.test(r.op)) continue;
    const f = normPath(r.target.v);
    if (PUBLIC_SINK.has(f)) continue;
    if (f !== '/dev/null' && out.size) ctx.files.add(f);
    out = new Set();
  }
  return out;
}

function checkWorkflow(body) {
  const lines = logicalLines(body).map((l) => ({ line: l.line, parts: shellParts(l.text) }));
  const ctx = { files: new Set(), vars: new Map(), problems: new Set() };
  const size = () => ctx.files.size + [...ctx.vars.values()].reduce((n, s) => n + s.size, 0) + ctx.problems.size;
  for (let pass = 0; pass < 50; pass++) {
    const before = size();
    for (const { line, parts } of lines) {
      for (const part of parts) {
        for (const f of evalText(part, ctx, line)) ctx.problems.add(`${line}\t${MSG_BODY} (${f})`);
      }
    }
    if (size() === before) break;
  }
  return [...ctx.problems]
    .map((p) => { const [n, msg] = p.split('\t'); return { line: Number(n), msg }; })
    .sort((a, b) => a.line - b.line || (a.msg < b.msg ? -1 : a.msg > b.msg ? 1 : 0));
}

export function publicLogProblems(workflows) {
  const out = [];
  for (const [name, body] of Object.entries(workflows)) {
    for (const p of checkWorkflow(body)) out.push(`${name}:${p.line} ${p.msg}`);
  }
  return out;
}

// ---- 테스트 ----

const OLD = '예시 ' + '값';
// 가짜 워크플로: 셸 k번째 줄은 파일의 7+k번째 줄이다.
const HEAD = ['name: t', 'on: push', 'jobs:', '  t:', '    runs-on: ubuntu-latest', '    steps:', '      - run: |'];
const wf = (...sh) => [...HEAD, ...sh.map((s) => `          ${s}`)].join('\n');
const L = (k) => HEAD.length + k;
const check = (...sh) => publicLogProblems({ 't.yml': wf(...sh) });
const body = (k, f = 'body.html') => `t.yml:${L(k)} 응답 본문 출력 (${f})`;
const CURL = 'curl -s -o body.html "$u"';

test('① curl -s -o body.html 뒤 head -c 800 body.html → 응답 본문 출력', () => {
  assert.deepEqual(check(CURL, 'head -c 800 body.html'), [body(2)]);
});

test('② 같은 파일을 cat으로 출력 → 응답 본문 출력', () => {
  assert.deepEqual(check(CURL, 'cat body.html'), [body(2)]);
});

test('③ curl -o /dev/null -w 상태 코드만 쓰고 echo "$code $p" → 통과', () => {
  assert.deepEqual(check(`code=$(curl -s -o /dev/null -w '%{http_code}' "$u$p")`, 'echo "$code $p"'), []);
});

test('④ curl -o body.html 뒤 rm -f·wc -c만 → 통과', () => {
  assert.deepEqual(check(CURL, 'wc -c body.html', 'wc -c < body.html', 'rm -f body.html'), []);
});

test('⑤ 주석 줄(# head body.html)에만 있음 → 통과', () => {
  assert.deepEqual(check(CURL, '# head body.html', 'echo ok # cat body.html'), []);
});

test('⑥ 다른 파일 이름(head notes.txt)을 출력 → 통과', () => {
  assert.deepEqual(check(CURL, 'head notes.txt'), []);
});

test('⑦ echo 줄에 옛 빈 데이터 문구 → 옛 빈 데이터 문구', () => {
  assert.deepEqual(check(`echo "DATABASE_URL 없음 — ${OLD}으로 표시"`), [`t.yml:${L(1)} 옛 빈 데이터 문구`]);
});

test('⑧ 지금 화면 문구(데이터 연결 중·DB 미설정) echo → 통과', () => {
  assert.deepEqual(check('echo "DATABASE_URL 없음 — 데이터 연결 중으로 표시(DB 미설정)"'), []);
});

test('⑨ 빈 객체 → 빈 배열', () => {
  assert.deepEqual(publicLogProblems({}), []);
});

test('⑩ --output body.html 뒤 head → 응답 본문 출력', () => {
  assert.deepEqual(check('curl -s --output body.html "$u"', 'head body.html'), [body(2)]);
  assert.deepEqual(check('curl -s --output=body.html "$u"', 'head body.html'), [body(2)]);
});

test('⑪ 따옴표 파일명 curl -o "body.html" 뒤 head "body.html" → 응답 본문 출력', () => {
  assert.deepEqual(check('curl -s -o "body.html" "$u"', 'head "body.html"'), [body(2)]);
  assert.deepEqual(check("curl -so 'body.html' \"$u\"", "head './body.html'"), [body(2)]);
});

test('⑫ echo "$(cat body.html)" → 응답 본문 출력', () => {
  assert.deepEqual(check(CURL, 'echo "$(cat body.html)"'), [body(2)]);
  assert.deepEqual(check(CURL, 'echo "본문: `cat body.html`"'), [body(2)]);
});

test('⑫ 짝: 값만 변수에 담고 찍지 않으면 통과, 그 변수를 찍으면 실패', () => {
  assert.deepEqual(check(CURL, 'n=$(cat body.html | wc -c)', 'echo "$n"'), []);
  assert.deepEqual(check(CURL, 'b=$(cat body.html)', 'echo "${b}"'), [body(3)]);
});

test('⑬ tail·sed·less·tee 각각으로 출력 → 응답 본문 출력(네 가지 모두)', () => {
  assert.deepEqual(check(CURL, 'tail -n 5 body.html'), [body(2)]);
  assert.deepEqual(check(CURL, "sed -n '1,5p' body.html"), [body(2)]);
  assert.deepEqual(check(CURL, 'less body.html'), [body(2)]);
  assert.deepEqual(check(CURL, 'tee copy.txt < body.html'), [body(2)]);
});

test('⑭ deploy-cf.yml과 같은 복합 구조(명령 치환 속 curl, 한 줄 if/then/fi, for/do, 파이프)', () => {
  const got = check(
    'for p in / /trend; do',
    `  code=$(curl -s -o body.html -w '%{http_code}' --max-time 30 "$base$p")`,
    '  echo "$code $p"',
    `  if [ "$code" != "200" ]; then fail=1; echo "--- $p"; head -c 800 body.html | sed 's/<[^>]*>/ /g' | tr -s ' \\n' ' '; echo; fi`,
    'done',
  );
  assert.deepEqual(got, [body(4)]);
});

test('⑭ 짝: 같은 구조에서 경로·상태만 찍으면 통과', () => {
  const got = check(
    'for p in / /trend; do',
    `  code=$(curl -s -o body.html -w '%{http_code}' --max-time 30 "$base$p")`,
    `  if [ "$code" != "200" ]; then fail=1; echo "$p $code"; wc -c body.html | sed 's/ .*//'; rm -f body.html; fi`,
    'done',
  );
  assert.deepEqual(got, []);
});

test('⑮ 줄 연속(\\)으로 curl과 -o body.html이 두 줄로 나뉜 뒤 head body.html', () => {
  assert.deepEqual(check('curl -s \\', '  -o body.html "$u"', 'head body.html'), [body(3)]);
  // 출력 줄 자체가 나뉘면 시작 줄 번호
  assert.deepEqual(check(CURL, 'head -c 800 \\', '  body.html'), [body(2)]);
});

test('파이프·리다이렉트: 출력이 로그에 닿을 때만 위반', () => {
  assert.deepEqual(check(CURL, 'cat body.html | wc -c'), []);
  assert.deepEqual(check(CURL, 'head body.html > /dev/null'), []);
  assert.deepEqual(check(CURL, 'cat body.html >&2'), [body(2)]);
  assert.deepEqual(check(CURL, 'head body.html >> "$GITHUB_STEP_SUMMARY"'), [body(2)]);
  // 파생 파일: 본문을 다른 파일로 옮긴 뒤 그 파일을 찍으면 위반
  assert.deepEqual(check(CURL, 'head -c 100 body.html > part.txt', 'cat part.txt'), [body(3, 'part.txt')]);
  assert.deepEqual(check(CURL, "grep -q '200' body.html"), []);
  assert.deepEqual(check(CURL, "grep 'err' body.html"), [body(2)]);
});

test('출력 줄이 curl보다 앞에 있어도 같은 워크플로면 잡는다', () => {
  assert.deepEqual(check('head body.html', CURL), [body(1)]);
});

// ---- PM 반례: YAML 키 뒤 주석·따옴표 키·인라인 매핑 ----

const yaml = (...lines) => publicLogProblems({ 'y.yml': lines.join('\n') });

test('반례: jobs: # test·steps: # smoke 아래도 계속 본다', () => {
  const lines = (shown) => [
    'name: y',
    'on: push',
    'jobs: # test',
    '  t:',
    '    runs-on: ubuntu-latest',
    '    steps: # smoke',
    '      - run: curl -s -o body.html "$u"',
    `      - run: head ${shown}`,
  ];
  assert.deepEqual(yaml(...lines('body.html')), ['y.yml:8 응답 본문 출력 (body.html)']);
  assert.deepEqual(yaml(...lines('notes.txt')), []);
});

test('반례: 따옴표 키("run"·\'run\')와 따옴표 값', () => {
  const lines = (shown) => [
    'jobs:',
    '  t:',
    '    steps:',
    '      - "run": curl -s -o body.html "$u"',
    `      - 'run': "head ${shown}"`,
  ];
  assert.deepEqual(yaml(...lines('body.html')), ['y.yml:5 응답 본문 출력 (body.html)']);
  assert.deepEqual(yaml(...lines('notes.txt')), []);
});

test('반례: 인라인 매핑 { name: …, run: … }의 run도 원래 줄 번호로', () => {
  const lines = (cmd) => [
    'jobs:',
    '  t:',
    '    steps:',
    '      - { name: probe, run: curl -s -o body.html "$u" }',
    `      - { name: show, run: ${cmd} }`,
  ];
  assert.deepEqual(yaml(...lines('head body.html')), ['y.yml:5 응답 본문 출력 (body.html)']);
  assert.deepEqual(yaml(...lines('wc -c body.html')), []);
});

// ---- PM 반례: ${{ }} 식은 평가하지 않고 글자 그대로 같은 경로만 같다 ----

test('반례: ${{ runner.temp }}/body는 같은 식끼리만 같은 파일', () => {
  assert.deepEqual(
    check('curl -s -o "${{ runner.temp }}/body" "$u"', 'head "${{runner.temp}}/body"'),
    [body(2, '${{ runner.temp }}/body')],
  );
  assert.deepEqual(check('curl -s -o "${{ runner.temp }}/body" "$u"', 'head "${{ runner.temp }}/other"'), []);
  assert.deepEqual(check('curl -s -o "${{ runner.temp }}/body" "$u"', 'head "${{ github.workspace }}/body"'), []);
  assert.deepEqual(check('curl -s -o "$RUNNER_TEMP/body" "$u"', 'cat "${RUNNER_TEMP}/body"'), [body(2, '$RUNNER_TEMP/body')]);
  assert.deepEqual(check('curl -s -o "$RUNNER_TEMP/body" "$u"', 'cat "$RUNNER_TEMP/other"'), []);
});

// ---- PM 반례: 옵션값·sed 스크립트와 입력 파일 구분 ----

test('반례: curl -o 5 뒤 head -n 5 notes.txt → 옵션값 5는 파일이 아니다', () => {
  assert.deepEqual(check('curl -s -o 5 "$u"', 'head -n 5 notes.txt'), []);
  assert.deepEqual(check('curl -s -o 800 "$u"', 'head -c 800 notes.txt', 'tail -n800 notes.txt', 'head --lines 800 notes.txt'), []);
  // 짝: 같은 파일 5를 실제로 읽으면 위반
  assert.deepEqual(check('curl -s -o 5 "$u"', 'head -n 5 5'), [body(2, '5')]);
  assert.deepEqual(check('curl -s -o 5 "$u"', 'cat 5'), [body(2, '5')]);
});

test('반례: sed 스크립트 안의 파일 이름은 입력 파일이 아니다', () => {
  assert.deepEqual(check(CURL, "sed -n '/body.html/p' notes.txt"), []);
  assert.deepEqual(check(CURL, 'sed s/body.html/x/ notes.txt'), []);
  assert.deepEqual(check(CURL, 'sed -e body.html notes.txt'), []);
  assert.deepEqual(check(CURL, "grep -e body.html notes.txt"), []);
  assert.deepEqual(check(CURL, "awk '/body.html/' notes.txt"), []);
  // 짝: 입력 파일이 응답 파일이면 위반
  assert.deepEqual(check(CURL, 'sed -n 1p body.html'), [body(2)]);
  assert.deepEqual(check(CURL, "sed -e 's/a/b/' body.html"), [body(2)]);
  assert.deepEqual(check(CURL, "sed -n -e 's/a/b/p' -e 1p notes.txt body.html"), [body(2)]);
});

test('여러 워크플로: 파일 이름·줄 번호가 각자 붙고 다른 워크플로의 curl 파일은 섞이지 않는다', () => {
  const got = publicLogProblems({ 'a.yml': wf(CURL), 'b.yml': wf('head body.html'), 'c.yml': wf(CURL, 'cat body.html') });
  assert.deepEqual(got, [`c.yml:${L(2)} 응답 본문 출력 (body.html)`]);
});

// ---- 실제 워크플로 ----

test('실제 .github/workflows: 결과가 PENDING_PM_PR과 정확히 같다', () => {
  const dir = '.github/workflows';
  const files = readdirSync(dir).filter((f) => /\.ya?ml$/.test(f)).sort();
  assert.ok(files.includes('deploy-cf.yml'));
  const workflows = Object.fromEntries(files.map((f) => [f, readFileSync(join(dir, f), 'utf8')]));
  assert.deepEqual(publicLogProblems(workflows), PENDING_PM_PR);
});
