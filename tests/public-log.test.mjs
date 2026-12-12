// 공개 로그 규칙(docs/ORCH_MANUAL.md '## 공개 로그 규칙')의 워크플로 본문 검사.
// .github/workflows/*.yml은 읽기만 한다. curl로 받은 응답 파일을 로그에 찍는 줄과 옛 빈 데이터 문구를 잡는다.
//
// 처리 순서
// 1) YAML: run 값만 셸 본문으로 꺼낸다(블록 |·>, 작은·큰따옴표 문자열, 여러 줄 평문). 글자마다 원래 줄 번호를 붙인다.
//    YAML 키가 아닌 줄(가짜 셸 문자열 입력)은 그대로 셸 본문으로 본다.
// 2) 셸: 따옴표·이스케이프·주석·줄 연속(\+개행, 주석 안은 제외)·명령 치환·프로세스 치환·히어독을 해석해
//    if/for/while/case/{ }/( )/파이프/&&·|| 구조로 읽는다. 낱말은 글자(따옴표 여부)·변수·명령 치환 조각으로 남긴다.
// 3) 평가: 응답 파일과 그 파생 파일은 워크플로 전체에서 줄 순서와 무관하게 모은다(고정점).
//    변수는 run 단계마다 실행 순서대로 평가한다(재대입은 교체, 분기는 합침, 서브셸·파이프 단계는 복사본).
//    표준 출력·표준 오류·파일 디스크립터·tee 대상·단계 요약을 리다이렉트 순서대로 따라가서 로그에 닿을 때만 위반이다.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { join, posix } from 'node:path';

const OLD_EMPTY_WORDING = '예시 ' + '값';
const OLD = '\u0000old'; // 출처 표시: 옛 빈 데이터 문구
const CURLBODY = '\u0000curl'; // 출처 표시: curl 표준 출력(본문). 파일에 닿으면 그 파일이 응답 파일이 된다.
const U = '\u0001'; // 값을 모르는 조각 표시

// 파일 내용을 읽어 표준 출력으로 내는 명령(인자로 받은 파일).
const READERS = new Set([
  'head', 'cat', 'tail', 'sed', 'less', 'more', 'awk', 'gawk', 'mawk', 'jq', 'yq', 'grep', 'egrep', 'fgrep', 'rg',
  'strings', 'xxd', 'od', 'hexdump', 'nl', 'tac', 'rev', 'cut', 'sort', 'uniq', 'fold', 'fmt', 'column', 'base64',
  'iconv', 'diff', 'paste', 'expand', 'pr', 'zcat', 'bat', 'tr', 'python', 'python3', 'node',
]);
// 내용을 출력하지 않는 명령(크기·해시·존재 확인·삭제·셸 내장).
const SILENT = new Set([
  'wc', 'md5sum', 'sha1sum', 'sha224sum', 'sha256sum', 'sha384sum', 'sha512sum', 'b2sum', 'cksum',
  'rm', 'true', 'false', ':', 'test', '[', '[[', 'cmp', 'stat', 'file', 'ls', 'du', 'mkdir', 'touch', 'exit', 'return',
  'cd', 'pushd', 'popd', 'shift', 'sleep', 'wait', 'trap', 'break', 'continue', 'chmod', 'chown', 'umask', 'ulimit',
  'alias', 'kill', 'source', '.', 'shopt',
]);
const PREFIX = new Set(['sudo', 'command', 'builtin', 'nohup', 'time', 'nice', 'stdbuf', 'exec', 'env', 'timeout']);
// curl 짧은 옵션 중 값을 받는 것(-o 포함). 묶음(-so 파일)에서 이 글자 뒤는 값이다.
const CURL_SHORT_WITH_VALUE = new Set('AbcCdDeEFHKmoPQrtTuUwxXyYz'.split(''));
const CURL_LONG_WITH_VALUE = new Set([
  '--data', '--data-raw', '--data-binary', '--data-urlencode', '--header', '--write-out', '--max-time', '--url',
  '--user', '--request', '--form', '--user-agent', '--cookie', '--connect-timeout', '--retry', '--retry-delay',
  '--referer', '--proxy', '--cacert', '--cert', '--key', '--resolve', '--output-dir', '--config', '--dump-header',
]);

const union = (into, from) => { if (from) for (const x of from) into.add(x); return into; };
// 한 줄 안에서 공백·탭 여러 개도 한 칸으로 본다. 줄바꿈으로 갈린 두 낱말은 문구가 아니다.
const hasOld = (text) => text.replace(/[ \t]+/g, ' ').includes(OLD_EMPTY_WORDING);
const C_ESC = { n: '\n', t: '\t', r: '\r', v: '\v', f: '\f' };
const unescapeC = (s) => s
  .replace(/\\x([0-9a-fA-F]{1,2})/g, (_, h) => String.fromCharCode(parseInt(h, 16)))
  .replace(/\\u([0-9a-fA-F]{4})/g, (_, h) => String.fromCharCode(parseInt(h, 16)))
  .replace(/\\([ntrvf])/g, (_, c) => C_ESC[c])
  .replace(/\\\\/g, '\\');

// ---- 1) YAML에서 run 본문 꺼내기 ----
// 결과: [{ text, lineOf }] — lineOf[k]는 text[k]의 원래 줄 번호(1부터). 끝에 한 칸 더 둔다.

const newBuf = () => ({ text: '', lineOf: [] });
function put(b, s, line) { b.text += s; for (let k = 0; k < s.length; k++) b.lineOf.push(line); }
function seal(b, line) { b.lineOf.push(line); return b; }
const indentOf = (s) => /^[ \t]*/.exec(s)[0].length;
const YAML_KEY = /^([ \t]*)(?:-[ \t]+)?([A-Za-z_][\w.-]*):(?=[ \t]|$)[ \t]*(.*)$/;
const YAML_ESC = {
  n: '\n', t: '\t', '\t': '\t', r: '\r', 0: '\0', a: '\x07', b: '\b', e: '\x1b', f: '\f', v: '\v', ' ': ' ',
  '"': '"', '/': '/', '\\': '\\', N: '\x85', _: '\xa0', L: ' ', P: ' ',
};

function readBlock(lines, start, parentIndent, folded) {
  const content = [];
  let j = start;
  let bi = null;
  for (; j < lines.length; j++) {
    const l = lines[j];
    if (!l.trim()) { content.push({ s: '', n: j + 1 }); continue; }
    const ind = indentOf(l);
    if (bi === null) { if (ind <= parentIndent) break; bi = ind; }
    if (ind < bi) break;
    content.push({ s: l.slice(bi), n: j + 1 });
  }
  while (content.length && content[content.length - 1].s === '') content.pop();
  const b = newBuf();
  if (!folded) {
    content.forEach((c, k) => { if (k) put(b, '\n', content[k - 1].n); put(b, c.s, c.n); });
  } else {
    // 접는 블록(>): 들여쓰기가 같은 이웃 줄은 공백으로, 빈 줄·더 들여쓴 줄은 줄바꿈으로 잇는다.
    let prev = null;
    let empties = 0;
    for (const c of content) {
      if (c.s === '') { empties++; continue; }
      if (prev) {
        const more = /^[ \t]/.test(c.s) || /^[ \t]/.test(prev.s);
        put(b, !more && !empties ? ' ' : '\n'.repeat(more ? empties + 1 : empties), prev.n);
      } else if (empties) put(b, '\n'.repeat(empties), c.n);
      put(b, c.s, c.n);
      prev = c;
      empties = 0;
    }
  }
  return { b: seal(b, content.at(-1)?.n ?? start), next: j };
}

function readQuoted(lines, i, col, q) {
  const b = newBuf();
  let li = i;
  let ci = col + 1;
  while (li < lines.length) {
    const L = lines[li];
    let escBreak = false;
    while (ci < L.length) {
      const c = L[ci];
      if (q === "'") {
        if (c === "'") {
          if (L[ci + 1] === "'") { put(b, "'", li + 1); ci += 2; continue; }
          return { b: seal(b, li + 1), next: li + 1 };
        }
        put(b, c, li + 1);
        ci++;
        continue;
      }
      if (c === '"') return { b: seal(b, li + 1), next: li + 1 };
      if (c === '\\') {
        if (ci + 1 >= L.length) { escBreak = true; break; }
        const n = L[ci + 1];
        const hex = { x: 2, u: 4, U: 8 }[n];
        if (hex) {
          put(b, String.fromCodePoint(parseInt(L.substr(ci + 2, hex), 16) || 0), li + 1);
          ci += 2 + hex;
          continue;
        }
        put(b, YAML_ESC[n] ?? n, li + 1);
        ci += 2;
        continue;
      }
      put(b, c, li + 1);
      ci++;
    }
    // 따옴표 문자열 안 줄바꿈 접기: 줄 끝 공백을 버리고 한 칸(빈 줄이면 그 수만큼 줄바꿈)으로 잇는다.
    if (!escBreak) while (/[ \t]$/.test(b.text)) { b.text = b.text.slice(0, -1); b.lineOf.pop(); }
    const from = li + 1;
    li++;
    let empties = 0;
    while (li < lines.length && !lines[li].trim()) { empties++; li++; }
    if (!escBreak) put(b, empties ? '\n'.repeat(empties) : ' ', from);
    ci = li < lines.length ? indentOf(lines[li]) : 0;
  }
  return { b: seal(b, lines.length), next: lines.length };
}

function readPlain(lines, i, col, keyCol) {
  const b = newBuf();
  put(b, lines[i].slice(col).replace(/[ \t]+$/, ''), i + 1);
  let j = i + 1;
  let last = i + 1;
  let empties = 0;
  while (j < lines.length) {
    const l = lines[j];
    if (!l.trim()) { empties++; j++; continue; }
    if (indentOf(l) <= keyCol || l.trim().startsWith('#')) break;
    if (b.text) put(b, empties ? '\n'.repeat(empties) : ' ', last);
    put(b, l.trim(), j + 1);
    last = j + 1;
    empties = 0;
    j++;
  }
  return { b: seal(b, last), next: j };
}

function skipFlow(lines, i, col) {
  let depth = 0;
  for (let j = i; j < lines.length; j++) {
    for (const c of lines[j].slice(j === i ? col : 0)) {
      if (c === '[' || c === '{') depth++;
      if (c === ']' || c === '}') depth--;
    }
    if (depth <= 0) return j + 1;
  }
  return lines.length;
}

function yamlScripts(body) {
  const lines = body.replace(/\r/g, '').split('\n');
  const scripts = [];
  let raw = null;
  const closeRaw = () => { if (raw) scripts.push(seal(raw.b, raw.last)); raw = null; };
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    const m = YAML_KEY.exec(line);
    if (!m) {
      // YAML 키가 아닌 줄: 셸 본문(가짜 셸 문자열 입력). 이어진 줄들은 첫 줄 들여쓰기만큼 걷어 한 본문으로 묶는다.
      if (!raw) {
        if (!line.trim()) { i++; continue; }
        raw = { b: newBuf(), base: indentOf(line), last: i + 1 };
      } else put(raw.b, '\n', raw.last);
      put(raw.b, line.slice(Math.min(indentOf(line), raw.base)), i + 1);
      raw.last = i + 1;
      i++;
      continue;
    }
    closeRaw();
    const lineIndent = m[1].length;
    const keyCol = line.indexOf(`${m[2]}:`, lineIndent);
    const value = m[3];
    const valueCol = line.length - value.length;
    const isRun = m[2] === 'run';
    let b = null;
    let next = i + 1;
    if (/^[|>][-+0-9]*[ \t]*(?:#.*)?$/.test(value)) ({ b, next } = readBlock(lines, i + 1, lineIndent, value[0] === '>'));
    else if (value[0] === "'" || value[0] === '"') ({ b, next } = readQuoted(lines, i, valueCol, value[0]));
    else if (!isRun && (value[0] === '[' || value[0] === '{')) next = skipFlow(lines, i, valueCol);
    else if (value || isRun) ({ b, next } = readPlain(lines, i, valueCol, keyCol));
    if (isRun && b && b.text.trim()) scripts.push(b);
    i = next;
  }
  closeRaw();
  return scripts;
}

// ---- 2) 셸 해석 ----
// 낱말 = 조각 배열: lit{s,q(0 따옴표 밖·1 작은따옴표/이스케이프·2 큰따옴표)}, var{name,op?,word?}, sub{list},
// proc{dir,list}(프로세스 치환), arr{words}(배열 대입), unk(산술·${{ }} 등 값 모름).

let PART_ID = 0;
const RESERVED_STARTS = new Set(['if', 'for', 'select', 'while', 'until', 'case', '{', 'function']);

function pushLit(parts, s, q) {
  const last = parts[parts.length - 1];
  if (last && last.t === 'lit' && last.q === q) last.s += s;
  else parts.push({ t: 'lit', s, q });
}

function matchParen(s, start) {
  let depth = 0;
  for (let i = start; i < s.length; i++) {
    if (s[i] === '(') depth++;
    else if (s[i] === ')' && --depth === 0) return i + 1;
  }
  return s.length;
}

function matchBrace(s, start) {
  let depth = 0;
  for (let i = start; i < s.length; i++) {
    const c = s[i];
    if (c === '\\') { i++; continue; }
    if (c === "'") { const j = s.indexOf("'", i + 1); i = j < 0 ? s.length : j; continue; }
    if (c === '"') { i++; while (i < s.length && s[i] !== '"') { if (s[i] === '\\') i++; i++; } continue; }
    if (c === '{') depth++;
    else if (c === '}' && --depth === 0) return i;
  }
  return s.length;
}

class Shell {
  constructor(src, lineOf, line0) {
    this.src = src;
    this.lineOf = lineOf;
    this.pos = 0;
    this.la = null;
    this.heredocs = [];
    this.atStart = true;
    this.curLine = line0 ?? lineOf[0] ?? 1;
  }

  lineAt(p) { return this.lineOf.length ? this.lineOf[Math.min(p, this.lineOf.length - 1)] : this.curLine; }
  sliceLines(a, b) { return this.lineOf.length ? this.lineOf.slice(Math.min(a, this.lineOf.length - 1), b + 1) : []; }
  peek() { if (this.la === null) this.la = this.lex(); return this.la; }
  next() { const t = this.peek(); this.la = null; return t; }
  isOp(t, ...vs) { return t.type === 'op' && vs.includes(t.v); }
  word(t) { return t.type === 'word' && t.parts.length === 1 && t.parts[0].t === 'lit' && t.parts[0].q === 0 ? t.parts[0].s : null; }

  // ---- 낱말 나누기 ----

  skipBlank() {
    const s = this.src;
    for (;;) {
      const c = s[this.pos];
      if (c === ' ' || c === '\t' || c === '\r') { this.pos++; continue; }
      if (c === '\\' && s[this.pos + 1] === '\n') { this.pos += 2; continue; }
      // 따옴표 밖 낱말 첫 글자의 #부터 줄 끝까지는 주석이다. 주석 안 백슬래시는 줄을 잇지 않는다.
      if (c === '#') { while (this.pos < s.length && s[this.pos] !== '\n') this.pos++; continue; }
      return;
    }
  }

  lex() {
    this.skipBlank();
    const s = this.src;
    const p = this.pos;
    if (this.atStart && p < s.length && s[p] !== '\n') { this.curLine = this.lineAt(p); this.atStart = false; }
    const tok = (type, v, extra) => ({ type, v, pos: p, line: this.curLine, ...extra });
    if (p >= s.length) return tok('eof');
    const c = s[p];
    if (c === '\n') { this.pos++; this.readHeredocs(); this.atStart = true; return tok('op', '\n'); }
    if (s.startsWith('&>', p)) return this.readRedir(p, null);
    for (const op of ['&&', '&', '||', '|&', '|', ';;&', ';;', ';&', ';']) {
      if (s.startsWith(op, p)) { this.pos = p + op.length; return tok('op', op); }
    }
    if (s.startsWith('((', p)) { this.pos = matchParen(s, p); return tok('word', null, { parts: [{ t: 'unk', id: ++PART_ID }], arith: true }); }
    if (c === '(' || c === ')') { this.pos = p + 1; return tok('op', c); }
    if ((c === '<' || c === '>') && s[p + 1] === '(') return tok('word', null, { parts: this.lexWord(false) });
    const fd = /^\d+(?=[<>])/.exec(s.slice(p, p + 12));
    if (fd) return this.readRedir(p + fd[0].length, Number(fd[0]));
    if (c === '<' || c === '>') return this.readRedir(p, null);
    return tok('word', null, { parts: this.lexWord(false) });
  }

  readRedir(q, fd) {
    const p = this.pos;
    for (const op of ['&>>', '&>', '<<<', '<<-', '<<', '<>', '<&', '<', '>>', '>&', '>|', '>']) {
      if (this.src.startsWith(op, q)) {
        this.pos = q + op.length;
        return { type: 'redir', v: op, fd, pos: p, line: this.curLine };
      }
    }
    throw new Error('unreachable');
  }

  // noTerm: 공백·연산자에서 끊지 않는다(${x:-...} 안의 낱말).
  lexWord(noTerm) {
    const s = this.src;
    const parts = [];
    if ((s[this.pos] === '<' || s[this.pos] === '>') && s[this.pos + 1] === '(') {
      const dir = s[this.pos];
      this.pos += 2;
      parts.push({ t: 'proc', dir, list: this.subList(), id: ++PART_ID });
      return parts;
    }
    while (this.pos < s.length) {
      const c = s[this.pos];
      if (!noTerm && ' \t\r\n;&|()<>'.includes(c)) {
        // 배열 대입 a=(x y)
        if (c === '(' && parts.length === 1 && parts[0].t === 'lit' && parts[0].q === 0 && /^[A-Za-z_]\w*\+?=$/.test(parts[0].s)) {
          this.pos++;
          const words = [];
          for (;;) {
            const t = this.next();
            if (t.type === 'eof' || this.isOp(t, ')')) break;
            if (t.type === 'word') words.push(t.parts);
          }
          parts.push({ t: 'arr', words, id: ++PART_ID });
          continue;
        }
        break;
      }
      if (c === '\\') {
        if (s[this.pos + 1] === '\n') { this.pos += 2; continue; }
        if (this.pos + 1 < s.length) pushLit(parts, s[this.pos + 1], 1);
        this.pos += 2;
        continue;
      }
      if (c === "'") {
        const j = s.indexOf("'", this.pos + 1);
        const e = j < 0 ? s.length : j;
        pushLit(parts, s.slice(this.pos + 1, e), 1);
        this.pos = e + 1;
        continue;
      }
      if (c === '"') { this.pos++; this.lexDQ(parts, '"', false); continue; }
      if (c === '$') { this.lexDollar(parts, 0); continue; }
      if (c === '`') { this.lexBacktick(parts, 0); continue; }
      pushLit(parts, c, 0);
      this.pos++;
    }
    return parts;
  }

  // 큰따옴표 안(term='"') 또는 히어독 본문·${...} 안 낱말(term=null, 끝까지).
  lexDQ(parts, term, heredoc) {
    const s = this.src;
    pushLit(parts, '', 2);
    while (this.pos < s.length) {
      const c = s[this.pos];
      if (term && c === term) { this.pos++; return; }
      if (c === '\\') {
        const n = s[this.pos + 1];
        if (n === '\n') { this.pos += 2; continue; }
        if (n !== undefined && (heredoc ? '$`\\' : '$`"\\').includes(n)) { pushLit(parts, n, 2); this.pos += 2; continue; }
        pushLit(parts, '\\', 2);
        this.pos++;
        continue;
      }
      if (c === '$') { this.lexDollar(parts, 2); continue; }
      if (c === '`') { this.lexBacktick(parts, 2); continue; }
      pushLit(parts, c, 2);
      this.pos++;
    }
  }

  lexDollar(parts, q) {
    const s = this.src;
    const p = this.pos;
    const n = s[p + 1];
    if (n === '(' && s[p + 2] === '(') { this.pos = matchParen(s, p + 1); parts.push({ t: 'unk', id: ++PART_ID }); return; }
    if (n === '(') { this.pos = p + 2; parts.push({ t: 'sub', list: this.subList(), id: ++PART_ID }); return; }
    if (n === '{') {
      const e = matchBrace(s, p + 1);
      this.pos = e + 1;
      parts.push(this.paramPart(s.slice(p + 2, e), q, p + 2));
      return;
    }
    if (q === 0 && n === "'") {
      // $'...' (C 이스케이프)
      let i = p + 2;
      let out = '';
      while (i < s.length && s[i] !== "'") {
        if (s[i] === '\\' && i + 1 < s.length) { out += s.slice(i, i + 2); i += 2; } else out += s[i++];
      }
      this.pos = i + 1;
      pushLit(parts, unescapeC(out).replace(/\\(.)/g, '$1'), 1);
      return;
    }
    if (q === 0 && n === '"') { this.pos = p + 2; this.lexDQ(parts, '"', false); return; }
    const m = /^(?:[A-Za-z_]\w*|[0-9@*#?$!-])/.exec(s.slice(p + 1, p + 200));
    if (m) { this.pos = p + 1 + m[0].length; parts.push({ t: 'var', name: m[0], q }); return; }
    pushLit(parts, '$', q);
    this.pos = p + 1;
  }

  paramPart(inner, q, offset) {
    if (inner.startsWith('{') || inner.startsWith('!') || (inner.startsWith('#') && inner.length > 1) || inner === '#') {
      return { t: 'unk', id: ++PART_ID }; // ${{ 식 }}, 간접 참조, 길이
    }
    const m = /^([A-Za-z_]\w*|\d+|[@*?$!-])(\[[^\]]*\])?/.exec(inner);
    if (!m) return { t: 'unk', id: ++PART_ID };
    const rest = inner.slice(m[0].length);
    if (!rest) return { t: 'var', name: m[1], q };
    const op = /^(?::?[-=?+]|##?|%%?|\/[/#%]?|\^\^?|,,?|@|:)/.exec(rest)?.[0] ?? '';
    const src = rest.slice(op.length);
    const start = offset + m[0].length + op.length;
    const sub = new Shell(src, this.sliceLines(start, start + src.length), this.curLine);
    const word = [];
    if (q === 2) sub.lexDQ(word, null, false);
    else word.push(...sub.lexWord(true));
    return { t: 'var', name: m[1], op, word, q };
  }

  lexBacktick(parts) {
    const s = this.src;
    let i = this.pos + 1;
    let inner = '';
    const map = [];
    while (i < s.length && s[i] !== '`') {
      if (s[i] === '\\' && '`$\\"'.includes(s[i + 1])) { inner += s[i + 1]; map.push(i + 1); i += 2; continue; }
      inner += s[i];
      map.push(i);
      i++;
    }
    this.pos = i + 1;
    const lineOf = map.map((k) => this.lineAt(k));
    lineOf.push(this.lineAt(i));
    parts.push({ t: 'sub', list: new Shell(inner, lineOf, this.curLine).parseScript(), id: ++PART_ID });
  }

  subList() {
    const list = this.parseList(new Set());
    if (this.isOp(this.peek(), ')')) this.next();
    return list;
  }

  readHeredocs() {
    const s = this.src;
    for (const h of this.heredocs) {
      const start = this.pos;
      let end = s.length;
      while (this.pos < s.length) {
        let e = s.indexOf('\n', this.pos);
        if (e < 0) e = s.length;
        let ln = s.slice(this.pos, e);
        if (h.strip) ln = ln.replace(/^\t+/, '');
        if (ln === h.delim) { end = this.pos; this.pos = Math.min(e + 1, s.length); break; }
        this.pos = e + 1;
      }
      if (this.pos > s.length) this.pos = s.length;
      const body = s.slice(start, end);
      if (h.quoted) h.node.parts = [{ t: 'lit', s: body, q: 1 }];
      else {
        const sub = new Shell(body, this.sliceLines(start, end), this.lineAt(start));
        sub.lexDQ(h.node.parts, null, true);
      }
    }
    this.heredocs = [];
  }

  // ---- 구조 ----

  parseScript() {
    const items = [];
    for (;;) {
      items.push(...this.parseList(new Set()));
      if (this.peek().type === 'eof') break;
      this.next(); // 짝 없는 ) ;; 같은 낱개 토큰은 건너뛴다
    }
    return items;
  }

  parseList(stops) {
    const items = [];
    for (;;) {
      while (this.isOp(this.peek(), '\n', ';', '&')) this.next();
      const t = this.peek();
      if (t.type === 'eof' || (t.type === 'op' && t.v !== '(')) break;
      if (stops.has(this.word(t))) break;
      const node = this.parseAndOr();
      if (!node) break;
      items.push(node);
    }
    return items;
  }

  parseAndOr() {
    const first = this.parsePipeline();
    if (!first) return null;
    const rest = [];
    while (this.isOp(this.peek(), '&&', '||')) {
      this.next();
      while (this.isOp(this.peek(), '\n')) this.next();
      const p = this.parsePipeline();
      if (!p) break;
      rest.push(p);
    }
    return { first, rest };
  }

  parsePipeline() {
    while (['!', 'time'].includes(this.word(this.peek()))) this.next();
    const first = this.parseCommand();
    if (!first) return null;
    const cmds = [first];
    const amp = [];
    while (this.isOp(this.peek(), '|', '|&')) {
      amp.push(this.next().v === '|&');
      while (this.isOp(this.peek(), '\n')) this.next();
      const c = this.parseCommand();
      if (!c) break;
      cmds.push(c);
    }
    return { cmds, amp };
  }

  expect(w) { if (this.word(this.peek()) === w) this.next(); }

  withRedirs(node) {
    node.redirs = [];
    while (this.peek().type === 'redir') node.redirs.push(this.parseRedir(this.next()));
    return node;
  }

  parseCommand() {
    const t = this.peek();
    if (t.type === 'eof') return null;
    if (t.type === 'op') {
      if (t.v !== '(') return null;
      this.next();
      const body = this.parseList(new Set());
      if (this.isOp(this.peek(), ')')) this.next();
      return this.withRedirs({ k: 'subshell', body });
    }
    if (t.arith) { this.next(); return this.withRedirs({ k: 'noop' }); }
    const w = this.word(t);
    if (!RESERVED_STARTS.has(w)) return this.parseSimple();
    this.next();
    if (w === '{') {
      const body = this.parseList(new Set(['}']));
      this.expect('}');
      return this.withRedirs({ k: 'group', body });
    }
    if (w === 'if') {
      const clauses = [];
      let els = null;
      let cond = this.parseList(new Set(['then']));
      this.expect('then');
      clauses.push({ cond, body: this.parseList(new Set(['elif', 'else', 'fi'])) });
      for (;;) {
        const r = this.word(this.peek());
        if (r === 'elif') {
          this.next();
          cond = this.parseList(new Set(['then']));
          this.expect('then');
          clauses.push({ cond, body: this.parseList(new Set(['elif', 'else', 'fi'])) });
        } else if (r === 'else') {
          this.next();
          els = this.parseList(new Set(['fi']));
        } else {
          this.expect('fi');
          break;
        }
      }
      return this.withRedirs({ k: 'if', clauses, els });
    }
    if (w === 'for' || w === 'select') {
      let name = null;
      let words = [];
      const h = this.next();
      if (!h.arith && h.type === 'word') {
        name = this.word(h);
        while (this.isOp(this.peek(), '\n')) this.next();
        if (this.word(this.peek()) === 'in') {
          this.next();
          while (this.peek().type === 'word') words.push(this.next().parts);
        }
      }
      while (this.isOp(this.peek(), '\n', ';')) this.next();
      this.expect('do');
      const body = this.parseList(new Set(['done']));
      this.expect('done');
      return this.withRedirs({ k: 'for', name, words, body });
    }
    if (w === 'while' || w === 'until') {
      const cond = this.parseList(new Set(['do']));
      this.expect('do');
      const body = this.parseList(new Set(['done']));
      this.expect('done');
      return this.withRedirs({ k: 'while', cond, body });
    }
    if (w === 'case') {
      const subject = this.peek().type === 'word' ? this.next().parts : [];
      while (this.isOp(this.peek(), '\n')) this.next();
      this.expect('in');
      const arms = [];
      for (;;) {
        while (this.isOp(this.peek(), '\n', ';')) this.next();
        const a = this.peek();
        if (a.type === 'eof') break;
        if (this.word(a) === 'esac') { this.next(); break; }
        if (this.isOp(a, '(')) this.next();
        while (this.peek().type === 'word' || this.isOp(this.peek(), '|')) this.next();
        if (this.isOp(this.peek(), ')')) this.next();
        arms.push(this.parseList(new Set(['esac'])));
        if (this.isOp(this.peek(), ';;', ';&', ';;&')) this.next();
        if (this.peek() === a) this.next(); // 진전이 없으면 한 토큰 건너뛴다
      }
      return this.withRedirs({ k: 'case', subject, arms });
    }
    // function 이름 [()] 본문
    if (this.peek().type === 'word') this.next();
    if (this.isOp(this.peek(), '(')) { this.next(); if (this.isOp(this.peek(), ')')) this.next(); }
    while (this.isOp(this.peek(), '\n')) this.next();
    return { k: 'func', body: this.parseCommand() ?? { k: 'noop', redirs: [] } };
  }

  parseRedir(t) {
    const target = this.peek().type === 'word' ? this.next().parts : [];
    const r = { fd: t.fd, op: t.v, target };
    if (t.v === '<<' || t.v === '<<-') {
      r.heredoc = { parts: [] };
      this.heredocs.push({
        node: r.heredoc,
        delim: target.map((p) => (p.t === 'lit' ? p.s : '')).join(''),
        strip: t.v === '<<-',
        quoted: target.some((p) => p.t === 'lit' && p.q),
      });
    }
    return r;
  }

  parseSimple() {
    const node = { k: 'simple', words: [], assigns: [], redirs: [], line: this.peek().line };
    for (;;) {
      const t = this.peek();
      if (t.type === 'redir') { this.next(); node.redirs.push(this.parseRedir(t)); continue; }
      if (t.type !== 'word') break;
      this.next();
      if (!node.words.length) {
        const a = splitAssign(t.parts);
        if (a) { node.assigns.push(a); continue; }
        if (this.isOp(this.peek(), '(')) {
          // 이름() 본문 — 함수 정의
          this.next();
          if (this.isOp(this.peek(), ')')) this.next();
          while (this.isOp(this.peek(), '\n')) this.next();
          return { k: 'func', body: this.parseCommand() ?? { k: 'noop', redirs: [] } };
        }
      }
      node.words.push(t.parts);
    }
    if (!node.words.length && !node.assigns.length && !node.redirs.length) return null;
    return node;
  }
}

function splitAssign(parts) {
  const f = parts[0];
  if (!f || f.t !== 'lit' || f.q !== 0) return null;
  const m = /^([A-Za-z_]\w*)(\[[^\]]*\])?(\+)?=/.exec(f.s);
  if (!m) return null;
  return { name: m[1], append: !!m[3], value: [{ ...f, s: f.s.slice(m[0].length) }, ...parts.slice(1)] };
}

// ---- 3) 평가 ----
// 출력 대상(dest): LOG(공개 로그), NULL(버림), sink(파이프·명령 치환이 받음), file, proc(>(...) 프로세스 치환).

const LOG = { k: 'log' };
const NULL = { k: 'null' };

// 변수 = { value(모르면 null), origins(응답 출처), alts(값 후보: for 목록·분기 합침) }.
const newState = () => ({ vars: new Map(), xtrace: false });
const cloneState = (st) => ({
  vars: new Map([...st.vars].map(([k, v]) => [k, { value: v.value, origins: new Set(v.origins), alts: v.alts }])),
  xtrace: st.xtrace,
});
const candidates = (v) => (v ? (v.value !== null ? [v.value] : v.alts ?? []) : []);
function mergeInto(a, b) {
  for (const n of new Set([...a.vars.keys(), ...b.vars.keys()])) {
    const x = a.vars.get(n);
    const y = b.vars.get(n);
    const same = x && y && x.value === y.value;
    a.vars.set(n, {
      value: same ? x.value : null,
      origins: union(new Set(x?.origins), y?.origins),
      alts: same ? x.alts : [...new Set([...candidates(x), ...candidates(y)])],
    });
  }
  a.xtrace = a.xtrace || b.xtrace;
}
function replaceState(state, results) {
  state.vars = results[0].vars;
  state.xtrace = results[0].xtrace;
  for (const r of results.slice(1)) mergeInto(state, r);
}

function normPath(t) {
  const p = t.replace(new RegExp(`^${U}(?:PWD|GITHUB_WORKSPACE)${U}/`), '');
  return posix.normalize(p);
}
const display = (name) => name.replace(new RegExp(`${U}([^${U}]*)${U}`, 'g'), '$$$1');

function report(ctx, line, msg) {
  const key = `${line}\u0000${msg}`;
  if (!ctx.problems.has(key)) ctx.problems.set(key, { line, msg, seq: ctx.problems.size });
}

function taintFile(ctx, name, origins) {
  if (!origins.size) return;
  if (!ctx.files.has(name)) ctx.files.set(name, new Set());
  union(ctx.files.get(name), origins);
}

function write(dest, origins, line, ctx) {
  if (!dest || !origins || !origins.size) return;
  if (dest.k === 'log') {
    for (const o of origins) {
      if (o === CURLBODY) continue;
      report(ctx, line, o === OLD ? '옛 빈 데이터 문구' : `응답 본문 출력 (${display(o)})`);
    }
  } else if (dest.k === 'sink') union(dest.set, origins);
  else if (dest.k === 'file') {
    const add = new Set(origins);
    if (add.delete(CURLBODY)) add.add(dest.name);
    taintFile(ctx, dest.name, add);
  } else if (dest.k === 'proc') {
    evalList(dest.list, cloneState(dest.state), ctx, { ...dest.env, 0: new Set(origins) });
  } else if (dest.k === 'multi') {
    for (const d of dest.dests) write(d, origins, line, ctx);
  }
}

function resolveTarget(w, env) {
  if (w.procOut) return w.procOut;
  if (w.alts?.length) return { k: 'multi', dests: w.alts.map((a) => resolveTarget({ ...w, text: a, alts: null }, env)) };
  const t = w.text;
  if (t === '/dev/null') return NULL;
  const fd = /^\/dev\/fd\/(\d+)$|^\/proc\/self\/fd\/(\d+)$/.exec(t);
  if (fd) return env[Number(fd[1] ?? fd[2])] ?? NULL;
  if (t === '/dev/stdout') return env[1];
  if (t === '/dev/stderr') return env[2];
  if (t === '/dev/tty' || t === '/dev/console' || t.includes('GITHUB_STEP_SUMMARY')) return LOG;
  return { k: 'file', name: normPath(t) };
}

const escRe = (s) => s.replace(/[.*+?^${}()|[\]\\/]/g, '\\$&');
function globToRe(s) {
  let r = '';
  for (let k = 0; k < s.length; k++) {
    const c = s[k];
    if (c === '*') r += '[^/]*';
    else if (c === '?') r += '[^/]';
    else if (c === '[') {
      const e = s.indexOf(']', k + 2);
      if (e < 0) { r += '\\['; continue; }
      let cls = s.slice(k + 1, e);
      if (cls[0] === '!') cls = `^${cls.slice(1)}`;
      r += `[${cls.replace(/\\/g, '\\\\')}]`;
      k = e;
    } else r += escRe(c);
  }
  return r;
}

function evalVar(p, state, ctx, env) {
  const v = state.vars.get(p.name);
  if (!p.op) return v ? { value: v.value, origins: v.origins, alts: v.alts } : { value: null, origins: new Set() };
  const w = evalWord(p.word ?? [], state, ctx, env);
  if (p.op === '+' || p.op === ':+') return { value: null, origins: w.origins };
  const origins = union(new Set(v?.origins), w.origins);
  if (['-', ':-', '=', ':=', '?', ':?'].includes(p.op)) return { value: v && v.value ? v.value : null, origins };
  return { value: null, origins };
}

const capture = (list, state, ctx, env) => {
  const sink = { k: 'sink', set: new Set() };
  evalList(list, cloneState(state), ctx, { ...env, 1: sink, inSub: true });
  return sink.set;
};

// 낱말 평가: text(모르는 조각은 U표시), origins(응답 출처), glob 정규식, split(따옴표 밖 확장), 프로세스 치환.
function evalWord(parts, state, ctx, env) {
  let text = '';
  let re = '';
  let glob = false;
  let split = false;
  let known = true;
  let procIn = null;
  let procOut = null;
  let alt = null;
  const origins = new Set();
  const add = (s, globOk) => { text += s; re += globOk ? globToRe(s) : escRe(s); };
  const unknown = (label) => { known = false; add(`${U}${label}${U}`, false); };
  for (const p of parts) {
    if (p.t === 'lit') {
      if (!p.q && /[*?[]/.test(p.s)) glob = true;
      add(p.s, !p.q);
    } else if (p.t === 'var') {
      const v = evalVar(p, state, ctx, env);
      union(origins, v.origins);
      if (v.value === null) {
        const label = p.op ? `#${p.name}${p.op}` : p.name;
        if (!alt && v.alts?.length) alt = { ph: `${U}${label}${U}`, values: v.alts };
        unknown(label);
      } else {
        add(v.value, false);
        if (!p.q && /\s/.test(v.value)) split = true; // 따옴표 밖 확장은 공백으로 나뉜다
      }
    } else if (p.t === 'sub') {
      union(origins, capture(p.list, state, ctx, env));
      unknown(`#${p.id}`);
    } else if (p.t === 'arr') {
      for (const w of p.words) union(origins, evalWord(w, state, ctx, env).origins);
      unknown(`#${p.id}`);
    } else if (p.t === 'proc') {
      if (p.dir === '<') procIn = capture(p.list, state, ctx, env);
      else procOut = { k: 'proc', list: p.list, state: cloneState(state), env: { ...env } };
      unknown(`#${p.id}`);
    } else unknown(`#${p.id}`);
  }
  // 값 후보가 있는 변수 하나를 후보마다 바꿔 넣은 글자들(for f in a b; cat "$f").
  const alts = alt ? alt.values.map((v) => text.replace(alt.ph, v)) : null;
  return { text, re, glob, split, known, origins, procIn, procOut, alts };
}

function fileOrigins(w, ctx) {
  const o = new Set();
  if (w.procIn) union(o, w.procIn);
  const names = w.split ? w.text.split(/\s+/).filter(Boolean) : [w.text];
  for (const n of [...names, ...(w.alts ?? [])]) union(o, ctx.files.get(normPath(n)));
  for (const f of globFiles(w, ctx)) union(o, ctx.files.get(f));
  return o;
}

// 따옴표 밖 * ? [ ] 가 있는 낱말과 맞는, 지금까지 모은 파일 이름들.
function globFiles(w, ctx) {
  if (!w.glob) return [];
  let re;
  try { re = new RegExp(`^${w.re.replace(/^(?:\\\.\\\/)+/, '')}$`); } catch { return []; }
  return [...ctx.files.keys()].filter((f) => re.test(f));
}

function applyRedirs(redirs, env, state, ctx) {
  if (!redirs || !redirs.length) return env;
  const e = { ...env };
  for (const r of redirs) {
    const fd = r.fd;
    if (r.op === '<<' || r.op === '<<-' || r.op === '<<<') {
      const w = evalWord(r.op === '<<<' ? r.target : r.heredoc.parts, state, ctx, env);
      const o = new Set(w.origins);
      if (hasOld(w.text)) o.add(OLD);
      e[fd ?? 0] = o;
      continue;
    }
    const w = evalWord(r.target, state, ctx, env);
    if (r.op === '<' || r.op === '<>') {
      e[fd ?? 0] = w.text === '/dev/null' ? new Set() : fileOrigins(w, ctx);
      continue;
    }
    if (r.op === '<&') {
      if (/^\d+$/.test(w.text) && e[Number(w.text)] instanceof Set) e[fd ?? 0] = e[Number(w.text)];
      continue;
    }
    if (r.op === '&>' || r.op === '&>>') { const d = resolveTarget(w, e); e[1] = d; e[2] = d; continue; }
    if (r.op === '>&') {
      if (/^\d+$/.test(w.text)) { e[fd ?? 1] = e[Number(w.text)] instanceof Set ? NULL : (e[Number(w.text)] ?? NULL); continue; }
      if (w.text === '-') { e[fd ?? 1] = NULL; continue; }
      const d = resolveTarget(w, e);
      if (fd === null) { e[1] = d; e[2] = d; } else e[fd] = d;
      continue;
    }
    e[fd ?? 1] = resolveTarget(w, e); // > >> >|
  }
  return e;
}

function downloadInfo(name, args) {
  const outs = [];
  let explicit = false;
  let remote = false;
  const valueOf = (w, text) => ({ ...w, text, glob: false, split: false, procOut: null });
  for (let k = 0; k < args.length; k++) {
    const t = args[k].text;
    if (name === 'curl') {
      if (t === '--output') { if (args[k + 1]) outs.push(args[++k]); explicit = true; continue; }
      if (t.startsWith('--output=')) { outs.push(valueOf(args[k], t.slice(9))); explicit = true; continue; }
      if (t === '--remote-name' || t === '--remote-name-all') { remote = true; continue; }
      if (CURL_LONG_WITH_VALUE.has(t)) { k++; continue; }
      if (/^-[^-]/.test(t)) {
        for (let j = 1; j < t.length; j++) {
          if (t[j] === 'O') remote = true;
          if (!CURL_SHORT_WITH_VALUE.has(t[j])) continue;
          const val = t.slice(j + 1) ? valueOf(args[k], t.slice(j + 1)) : args[++k];
          if (t[j] === 'o' && val) { outs.push(val); explicit = true; }
          break;
        }
      }
    } else {
      if (t === '--output-document') { if (args[k + 1]) outs.push(args[++k]); continue; }
      if (t.startsWith('--output-document=')) { outs.push(valueOf(args[k], t.slice(18))); continue; }
      if (/^-[^-]/.test(t)) {
        const j = t.indexOf('O');
        if (j > 0) { const val = t.slice(j + 1) ? valueOf(args[k], t.slice(j + 1)) : args[++k]; if (val) outs.push(val); }
      }
    }
  }
  return { outs, toStdout: name === 'curl' && !explicit && !remote };
}

function isSilent(name, args) {
  if (SILENT.has(name)) return true;
  const t = args.map((w) => w.text);
  if (['grep', 'egrep', 'fgrep', 'rg'].includes(name)) {
    return t.some((a) => /^--(?:quiet|silent|count|files-with(?:out)?-matches)$/.test(a) || /^-[A-Za-z]*[qclL]/.test(a));
  }
  if (name === 'sed') return t.some((a) => a.startsWith('--in-place') || /^-[a-zA-Z]*i/.test(a));
  return false;
}

function printfRender(fmt, args) {
  let out = '';
  let i = 0;
  for (let round = 0; round < 50; round++) {
    let used = false;
    out += fmt.replace(/%(?:%|[-+ #0]*(?:\d+|\*)?(?:\.\d+)?([a-zA-Z]))/g, (m) => {
      if (m === '%%') return '%';
      used = true;
      return args[i++] ?? '';
    });
    if (!used || i >= args.length) break;
  }
  return unescapeC(out);
}

function setVar(state, name, w, append) {
  const old = state.vars.get(name);
  let value = w.known ? w.text : null;
  const origins = new Set(w.origins);
  if (append && old) { value = old.value !== null && value !== null ? old.value + value : null; union(origins, old.origins); }
  state.vars.set(name, { value, origins });
}

function runScript(src, line, state, ctx, env) {
  const lineOf = new Array(src.length + 1).fill(line);
  evalList(new Shell(src, lineOf, line).parseScript(), state, ctx, env);
}

function evalSimple(c, state, ctx, env) {
  const line = c.line;
  const words = c.words.map((w) => evalWord(w, state, ctx, env));
  const assigns = c.assigns.map((a) => ({ a, w: evalWord(a.value, state, ctx, env) }));
  const e = applyRedirs(c.redirs, env, state, ctx);
  if (state.xtrace) {
    // set -x: 확장된 명령과 대입이 표준 오류(로그)로 찍힌다.
    const o = new Set();
    for (const w of words) union(o, w.origins);
    for (const { w } of assigns) union(o, w.origins);
    o.delete(OLD);
    write(env[2], o, line, ctx);
  }
  if (!words.length) {
    for (const { a, w } of assigns) setVar(state, a.name, w, a.append);
    // $(< 파일): 명령 치환 안에서 입력 리다이렉트만 있으면 그 파일 내용이 결과다.
    if (env.inSub && !assigns.length && c.redirs.length === 1 && c.redirs[0].op === '<') write(e[1], e[0], line, ctx);
    return;
  }
  let k = 0;
  for (;;) {
    const n = posix.basename(words[k].text);
    if (!PREFIX.has(n) || k + 1 >= words.length) break;
    if (n === 'command' && /^-[vV]$/.test(words[k + 1].text)) return;
    k++;
    while (k < words.length - 1 && (words[k].text.startsWith('-') || (n === 'env' && /^[A-Za-z_]\w*=/.test(words[k].text)))) {
      if ((n === 'nice' && words[k].text === '-n') || (n === 'sudo' && /^-[ugCDhpRrT]$/.test(words[k].text))) k++;
      k++;
    }
    if (n === 'timeout' && k < words.length - 1) k++;
  }
  const name = posix.basename(words[k].text);
  const args = words.slice(k + 1);
  const stdin = e[0] instanceof Set ? e[0] : new Set();
  const out = (origins) => write(e[1], origins, line, ctx);
  const named = (opts) => {
    const names = [];
    for (let i = 0; i < args.length; i++) {
      const t = args[i].text;
      if (opts.test(t)) { i++; continue; }
      if (!t.startsWith('-')) names.push(t);
    }
    return names;
  };
  switch (name) {
    case 'exec':
      Object.assign(env, e); // exec 리다이렉트만: 이후 명령 전체의 출력 대상을 바꾼다
      return;
    case 'export': case 'local': case 'declare': case 'typeset': case 'readonly':
      for (const w of args) {
        const m = /^([A-Za-z_]\w*)(\+?)=(.*)$/s.exec(w.text);
        if (m) setVar(state, m[1], { known: w.known, text: m[3], origins: w.origins }, !!m[2]);
      }
      return;
    case 'unset':
      for (const w of args) if (!w.text.startsWith('-')) state.vars.delete(w.text);
      return;
    case 'read': {
      const names = [];
      for (let i = 0; i < args.length; i++) {
        const t = args[i].text;
        if (t === '-a') { names.push(args[++i]?.text); continue; }
        if (/^-[dpntNui]$/.test(t)) { i++; continue; }
        if (!t.startsWith('-')) names.push(t);
      }
      if (!names.length) names.push('REPLY');
      for (const n of names) if (n) state.vars.set(n, { value: null, origins: new Set(stdin) });
      return;
    }
    case 'mapfile': case 'readarray':
      state.vars.set(named(/^-[dnOsuCc]$/).pop() ?? 'MAPFILE', { value: null, origins: new Set(stdin) });
      return;
    case 'set':
      for (let i = 0; i < args.length; i++) {
        const t = args[i].text;
        if (/^-[a-zA-Z]*x/.test(t) || (t === '-o' && args[i + 1]?.text === 'xtrace')) state.xtrace = true;
        if (/^\+[a-zA-Z]*x/.test(t) || (t === '+o' && args[i + 1]?.text === 'xtrace')) state.xtrace = false;
      }
      return;
    case 'echo': {
      let i = 0;
      while (i < args.length && /^-[neE]+$/.test(args[i].text)) i++;
      const a = args.slice(i);
      const origins = new Set();
      for (const w of a) union(origins, w.origins);
      const text = a.map((w) => w.text).join(' ');
      if (hasOld(text) || hasOld(unescapeC(text))) origins.add(OLD);
      out(origins);
      return;
    }
    case 'printf': {
      let a = args;
      let varName = null;
      if (a[0]?.text === '-v') { varName = a[1]?.text; a = a.slice(2); }
      if (a[0]?.text === '--') a = a.slice(1);
      const origins = new Set();
      for (const w of a) union(origins, w.origins);
      const text = a.length ? printfRender(a[0].text, a.slice(1).map((w) => w.text)) : '';
      if (hasOld(text)) origins.add(OLD);
      if (varName) state.vars.set(varName, { value: a.every((w) => w.known) ? text : null, origins });
      else out(origins);
      return;
    }
    case 'curl': case 'wget': {
      const { outs, toStdout } = downloadInfo(name, args);
      for (const w of outs) {
        const d = w.text === '-' ? e[1] : resolveTarget(w, e);
        if (d.k === 'file') taintFile(ctx, d.name, new Set([d.name]));
        else write(d, new Set([CURLBODY]), line, ctx);
      }
      if (toStdout) out(new Set([CURLBODY]));
      return;
    }
    case 'tee': {
      const content = new Set(stdin);
      for (const w of args) {
        if (/^-./.test(w.text)) continue;
        write(w.text === '-' ? e[1] : resolveTarget(w, e), content, line, ctx);
      }
      out(content);
      return;
    }
    case 'cp': case 'mv': case 'install': {
      const files = args.filter((w) => !w.text.startsWith('-'));
      const dest = files.pop();
      if (!dest) return;
      for (const s of files) {
        const d = dest.text.endsWith('/') ? { k: 'file', name: normPath(dest.text + posix.basename(s.text)) } : resolveTarget(dest, e);
        write(d, fileOrigins(s, ctx), line, ctx);
      }
      return;
    }
    case 'dd': {
      let src = stdin;
      let dst = e[1];
      for (const w of args) {
        if (w.text.startsWith('if=')) src = fileOrigins({ ...w, text: w.text.slice(3), glob: false, split: false }, ctx);
        if (w.text.startsWith('of=')) dst = resolveTarget({ ...w, text: w.text.slice(3), procOut: null }, e);
      }
      write(dst, src, line, ctx);
      return;
    }
    case 'eval':
      runScript(args.map((w) => w.text).join(' '), line, state, ctx, e);
      return;
    case 'bash': case 'sh': case 'dash': case 'zsh': case 'ksh': {
      const i = args.findIndex((w) => /^-[a-zA-Z]*c[a-zA-Z]*$/.test(w.text));
      if (i >= 0 && args[i + 1]) {
        const s2 = cloneState(state);
        s2.vars = new Map();
        if (/x/.test(args[i].text)) s2.xtrace = true;
        runScript(args[i + 1].text, line, s2, ctx, e);
      }
      return;
    }
    default:
  }
  if (isSilent(name, args)) return;
  const content = new Set(stdin);
  for (const w of args) {
    if (READERS.has(name) && w.text !== '-') union(content, fileOrigins(w, ctx));
    else if (w.procIn) union(content, w.procIn);
  }
  out(content);
}

function evalLoop(state, run) {
  const base = cloneState(state);
  run();
  run(); // 두 번 돌려 다음 반복으로 넘어가는 변수까지 본다
  mergeInto(state, base); // 한 번도 안 돌 수도 있다
}

function evalCmd(c, state, ctx, env) {
  switch (c.k) {
    case 'simple': return evalSimple(c, state, ctx, env);
    case 'noop': return undefined;
    case 'group': return evalList(c.body, state, ctx, applyRedirs(c.redirs, env, state, ctx));
    case 'subshell': return evalList(c.body, cloneState(state), ctx, applyRedirs(c.redirs, env, state, ctx));
    case 'func': return evalCmd(c.body, cloneState(state), ctx, env);
    case 'if': {
      const e = applyRedirs(c.redirs, env, state, ctx);
      const results = [];
      for (const cl of c.clauses) {
        evalList(cl.cond, state, ctx, e);
        const s2 = cloneState(state);
        evalList(cl.body, s2, ctx, e);
        results.push(s2);
      }
      const s3 = cloneState(state);
      if (c.els) evalList(c.els, s3, ctx, e);
      results.push(s3);
      return replaceState(state, results);
    }
    case 'for': {
      const e = applyRedirs(c.redirs, env, state, ctx);
      const ws = c.words.map((w) => evalWord(w, state, ctx, e));
      const origins = new Set();
      for (const w of ws) union(origins, w.origins);
      // 반복 변수의 값 후보: 글자 그대로의 낱말, 공백으로 나뉘는 확장, 모은 파일과 맞는 glob.
      const alts = [];
      for (const w of ws) {
        if (w.glob) alts.push(...globFiles(w, ctx));
        else if (w.split) alts.push(...w.text.split(/\s+/).filter(Boolean));
        else alts.push(w.text, ...(w.alts ?? []));
      }
      const value = alts.length === 1 && ws[0].known ? alts[0] : null;
      return evalLoop(state, () => {
        if (c.name) state.vars.set(c.name, { value, origins: new Set(origins), alts: [...new Set(alts)] });
        evalList(c.body, state, ctx, e);
      });
    }
    case 'while': {
      const e = applyRedirs(c.redirs, env, state, ctx);
      return evalLoop(state, () => { evalList(c.cond, state, ctx, e); evalList(c.body, state, ctx, e); });
    }
    case 'case': {
      const e = applyRedirs(c.redirs, env, state, ctx);
      evalWord(c.subject, state, ctx, e);
      const results = c.arms.map((arm) => { const s2 = cloneState(state); evalList(arm, s2, ctx, e); return s2; });
      results.push(cloneState(state));
      return replaceState(state, results);
    }
    default: return undefined;
  }
}

function evalPipe(p, state, ctx, env) {
  if (p.cmds.length === 1) return evalCmd(p.cmds[0], state, ctx, env);
  // 파이프 각 단계는 서브셸: 변수 변화는 밖으로 나오지 않는다.
  let input = env[0];
  p.cmds.forEach((c, i) => {
    const last = i === p.cmds.length - 1;
    const sink = last ? null : { k: 'sink', set: new Set() };
    evalCmd(c, cloneState(state), ctx, { ...env, 0: input, 1: last ? env[1] : sink, 2: !last && p.amp[i] ? sink : env[2] });
    if (!last) input = sink.set;
  });
  return undefined;
}

function evalList(items, state, ctx, env) {
  for (const a of items) {
    evalPipe(a.first, state, ctx, env);
    for (const p of a.rest) {
      // && || 뒤는 실행될 수도 안 될 수도 있다.
      const s2 = cloneState(state);
      evalPipe(p, s2, ctx, env);
      mergeInto(state, s2);
    }
  }
}

const filesSize = (files) => [...files.values()].reduce((n, s) => n + s.size + 1, 0);

export function publicLogProblems(workflows) {
  const problems = [];
  for (const [name, body] of Object.entries(workflows)) {
    const scripts = yamlScripts(body).map((s) => new Shell(s.text, s.lineOf).parseScript());
    const ctx = { files: new Map(), problems: new Map() };
    // 응답 파일·파생 파일은 워크플로 전체에서 줄 순서와 상관없이 모일 때까지 돈다. 마지막 회차의 결과를 쓴다.
    for (let pass = 0; pass < 20; pass++) {
      const before = filesSize(ctx.files);
      ctx.problems = new Map();
      for (const script of scripts) evalList(script, newState(), ctx, { 0: new Set(), 1: LOG, 2: LOG });
      if (filesSize(ctx.files) === before) break;
    }
    const found = [...ctx.problems.values()].sort((a, b) => a.line - b.line || a.seq - b.seq);
    for (const p of found) problems.push(`${name}:${p.line} ${p.msg}`);
  }
  return problems;
}

// ---- 가짜 워크플로 문자열로 경계 검사 ----

const wf = (...lines) => lines.join('\n');
const check = (body) => publicLogProblems({ 'fake.yml': body });
const at = (line, file = 'body.html') => `fake.yml:${line} 응답 본문 출력 (${file})`;
const old = (line) => `fake.yml:${line} 옛 빈 데이터 문구`;
const BODY2 = [at(2)];
const CURL = '  curl -s -o body.html "$u"';

test('③ curl -o /dev/null -w 상태 코드와 echo "$code $p"만 있으면 통과', () => {
  assert.deepEqual(check(wf(
    'run: |',
    "  code=$(curl -s -o /dev/null -w '%{http_code}' \"$base$p\")",
    '  echo "$code $p"',
  )), []);
});

test('④ curl -o body.html 뒤 rm -f body.html·wc -c만 있으면 통과', () => {
  assert.deepEqual(check(wf(CURL, '  wc -c body.html', '  rm -f body.html')), []);
});

test('⑤ 주석 줄(# head body.html)에만 출력이 있으면 통과', () => {
  assert.deepEqual(check(wf(CURL, '  # head body.html')), []);
});

test('⑥ 다른 파일 이름(head notes.txt)을 출력하면 통과', () => {
  assert.deepEqual(check(wf(CURL, '  head notes.txt')), []);
});

test('⑧ 새 빈 데이터 문구(데이터 연결 중·DB 미설정)는 통과', () => {
  assert.deepEqual(check(wf(
    '  if [ -z "$DATABASE_URL" ]; then echo "DATABASE_URL 없음 — 데이터 연결 중으로 표시(DB 미설정)"; exit 0; fi',
  )), []);
});

test('⑨ 빈 객체는 빈 배열', () => {
  assert.deepEqual(publicLogProblems({}), []);
});

test('① curl -s -o body.html 뒤 head -c 800 body.html은 잡힌다', () => {
  assert.deepEqual(check(wf(CURL, '  head -c 800 body.html')), BODY2);
});

test('② 같은 파일을 cat으로 출력하면 잡힌다', () => {
  assert.deepEqual(check(wf(CURL, '  cat body.html')), BODY2);
});

test('⑦ echo 줄의 옛 빈 데이터 문구는 잡힌다', () => {
  assert.deepEqual(check(wf('run: |', `  echo "DATABASE_URL 없음 — ${OLD_EMPTY_WORDING}으로 표시"`)), [old(2)]);
});

test('⑩ --output body.html 뒤 head는 잡힌다', () => {
  assert.deepEqual(check(wf('  curl -s --output body.html "$u"', '  head body.html')), BODY2);
  assert.deepEqual(check(wf('  curl -s --output=body.html "$u"', '  head body.html')), BODY2);
  assert.deepEqual(check(wf('  curl -sSo body.html "$u"', '  head body.html')), BODY2);
});

test('⑪ 따옴표 파일명 curl -o "body.html" 뒤 head "body.html"은 잡힌다', () => {
  assert.deepEqual(check(wf('  curl -s -o "body.html" "$u"', '  head "body.html"')), BODY2);
  assert.deepEqual(check(wf("  curl -s -o 'body.html' \"$u\"", '  head body.html')), BODY2);
});

test('⑫ echo "$(cat body.html)"은 잡힌다', () => {
  assert.deepEqual(check(wf(CURL, '  echo "$(cat body.html)"')), BODY2);
  assert.deepEqual(check(wf(CURL, '  echo "$(< body.html)"')), BODY2);
  assert.deepEqual(check(wf(CURL, '  printf "%s\\n" "`cat body.html`"')), BODY2);
});

for (const cmd of ['tail -n 20 body.html', "sed 's/<[^>]*>//g' body.html", 'less body.html', 'tee -a log.txt < body.html']) {
  test(`⑬ ${cmd.split(' ')[0]}로 출력하면 잡힌다`, () => {
    assert.deepEqual(check(wf(CURL, `  ${cmd}`)), BODY2);
  });
}

test('⑬ tee로 다른 내용을 응답 파일에 쓰기만 하면 통과(응답 본문을 읽지 않음)', () => {
  assert.deepEqual(check(wf(CURL, '  cat notes.txt | tee body.html')), []);
});

test('⑭ deploy-cf와 같은 복합 구조(명령 치환·한 줄 if·for·파이프)는 잡힌다', () => {
  assert.deepEqual(check(wf(
    'run: |',
    '  for p in / /trend; do',
    "    code=$(curl -s -o body.html -w '%{http_code}' --max-time 30 \"$base$p\")",
    '    echo "$code $p"',
    "    if [ \"$code\" != \"200\" ]; then fail=1; echo \"--- $p\"; head -c 800 body.html | sed 's/<[^>]*>/ /g' | tr -s ' \\n' ' '; echo; fi",
    '  done',
  )), [at(5)]);
});

test('⑭ 한 줄 if/for 안과 파이프 뒤의 curl -o도 모은다', () => {
  assert.deepEqual(check(wf(
    '  if true; then curl -s -o a.html "$u"; fi',
    '  for u in x y; do curl -s -o b.html "$u"; done',
    '  printf x | curl -s -o c.html -d @- "$u"',
    '  head a.html',
    '  cat b.html',
    '  tail c.html',
  )), [at(4, 'a.html'), at(5, 'b.html'), at(6, 'c.html')]);
});

test('⑮ 줄 연속 문자로 curl과 -o body.html이 두 줄로 나뉘어도 잡힌다', () => {
  assert.deepEqual(check(wf('run: |', '  curl -s \\', '    -o body.html "$u"', '  head body.html')), [at(4)]);
});

test('⑮ 출력 줄이 줄 연속으로 나뉘면 시작 줄 번호를 쓴다', () => {
  assert.deepEqual(check(wf(CURL, '  head -c 800 \\', '    body.html')), BODY2);
  assert.deepEqual(check(wf(CURL, '  true && \\', '    cat body.html')), BODY2);
});

test('URL 안의 cat 같은 낱말은 출력 명령으로 보지 않는다', () => {
  assert.deepEqual(check(wf('  curl -s -o body.html "$base/cat/body.html"')), []);
});

// ---- 1차 검수 반례와 같은 종류 ----

test('출력 명령 인자의 따옴표 안 ; | & 는 명령 구분자가 아니다', () => {
  for (const cmd of [
    "sed -n '1,20p;21q' body.html",
    "sed 's|x|y|g' body.html",
    "sed -e 's/a/b/' -e 's&c&d&' body.html",
    "awk -F'|' '{print $1; print $2}' body.html",
    'grep -E "a|b;c" body.html',
    'head -n "$(echo 5)" body.html',
  ]) {
    assert.deepEqual(check(wf(CURL, `  ${cmd}`)), BODY2, cmd);
  }
});

test('따옴표 안 공백이 있는 파일 이름도 통째로 모으고 출력을 잡는다', () => {
  assert.deepEqual(check(wf('  curl -o "body file" "$u"', '  cat "body file"')), [at(2, 'body file')]);
  assert.deepEqual(check(wf("  curl --output 'a b' \"$u\"", "  head 'a b'")), [at(2, 'a b')]);
  assert.deepEqual(check(wf('  curl --output="c d" "$u"', '  tail c\\ d')), [at(2, 'c d')]);
  assert.deepEqual(check(wf('  curl -o "body file" "$u"', '  cat body')), []);
});

test('명령 뒤 공백 없이 붙은 < 입력도 잡는다', () => {
  for (const cmd of ['cat<body.html', 'tee<body.html', 'head<body.html', 'sed -n p<body.html', '<body.html cat']) {
    assert.deepEqual(check(wf(CURL, `  ${cmd}`)), BODY2, cmd);
  }
});

test('줄 연속이 낱말 한가운데를 나눠도 한 낱말로 합친다', () => {
  assert.deepEqual(check(wf(CURL, '  head body.\\', '  html')), BODY2);
  assert.deepEqual(check(wf(CURL, '  he\\', '  ad body.html')), BODY2);
  assert.deepEqual(check(wf('  curl -s -o body.\\', '  html "$u"', '  cat body.html')), [at(3)]);
  assert.deepEqual(check(wf(CURL, '  head body \\', '  .html')), []);
});

test('curl이 아닌 명령의 -o는 응답 파일로 모으지 않는다', () => {
  assert.deepEqual(check(wf('  curl -o /dev/null "$u"; sort -o notes.txt input', '  head notes.txt')), []);
  assert.deepEqual(check(wf('  curl -s -o /dev/null "$u" && gcc -o notes.txt a.c', '  cat notes.txt')), []);
  assert.deepEqual(check(wf("  curl -s -H 'x: -o notes.txt' -o /dev/null \"$u\"", '  cat notes.txt')), []);
  assert.deepEqual(check(wf('  curl -s -d -o -o /dev/null "$u"', '  cat ./-o')), []);
  assert.deepEqual(check(wf('  echo "curl -o notes.txt"', '  cat notes.txt')), []);
});

test('따옴표 밖 인라인 주석은 검사에서 뺀다', () => {
  assert.deepEqual(check(wf(`  echo ok # ${OLD_EMPTY_WORDING}`)), []);
  assert.deepEqual(check(wf(CURL, '  head notes.txt # cat body.html')), []);
  assert.deepEqual(check(wf('  curl -s "$u" # -o body.html', '  cat body.html')), []);
  assert.deepEqual(check(wf(`  echo "# ${OLD_EMPTY_WORDING}"`)), [old(1)]);
  assert.deepEqual(check(wf(CURL, '  head body.html # 앞부분만')), BODY2);
  assert.deepEqual(check(wf(CURL, '  echo a#b; cat body.html')), BODY2);
});

test('응답 파일을 읽어도 로그로 나가지 않으면 통과', () => {
  for (const cmd of [
    'cat body.html | wc -c',
    'cat body.html > /dev/null',
    'cat body.html >/dev/null 2>&1',
    'head body.html &> /dev/null',
    'cat body.html | sha256sum',
    'grep -q error body.html',
    'grep -c error body.html',
    'grep error body.html > /dev/null',
    'size=$(wc -c < body.html)',
    'n=$(cat body.html | wc -l); echo "$n"',
    "sed -i 's/a/b/' body.html",
    'cat body.html | grep -qi error',
  ]) {
    assert.deepEqual(check(wf(CURL, `  ${cmd}`)), [], cmd);
  }
});

test('표준 오류·단계 요약·파이프 끝으로 나가면 잡힌다', () => {
  for (const cmd of [
    'cat body.html >&2',
    'cat body.html 1>&2',
    'cat body.html > /dev/stderr',
    'cat body.html 2>/dev/null',
    'cat body.html >> "$GITHUB_STEP_SUMMARY"',
    'cat body.html | tr -d x',
    'cat body.html | tee -a out.log',
    "grep -o 'title' body.html",
  ]) {
    assert.deepEqual(check(wf(CURL, `  ${cmd}`)), BODY2, cmd);
  }
});

test('응답 내용이 변수·다른 파일로 옮겨진 뒤 출력되면 그 줄을 잡는다', () => {
  assert.deepEqual(check(wf(CURL, '  b=$(cat body.html)', '  echo "$b"')), [at(3)]);
  assert.deepEqual(check(wf(CURL, '  b="$(< body.html)"', '  echo "::error::${b}"')), [at(3)]);
  assert.deepEqual(check(wf(CURL, '  head -c 800 body.html > snippet.txt', '  cat snippet.txt')), [at(3)]);
  assert.deepEqual(check(wf(CURL, '  cp body.html copy.html', '  tail copy.html')), [at(3)]);
  assert.deepEqual(check(wf('  curl -s "$u" > body.html', '  head body.html')), BODY2);
  assert.deepEqual(check(wf(CURL, '  b=$(wc -c < body.html)', '  echo "$b"')), []);
});

// ---- 2차 검수 지적 1: YAML run 값 전체가 따옴표 문자열 ----

test('YAML 따옴표 run 값도 셸 명령으로 풀어 검사한다', () => {
  assert.deepEqual(check(wf("- run: 'curl -o body.html $u'", '- run: cat body.html')), BODY2);
  assert.deepEqual(check(wf(CURL, "- run: 'head body.html'")), BODY2);
  assert.deepEqual(check(wf(CURL, '- run: "head body.html"')), BODY2);
  assert.deepEqual(check(wf(`run: "echo ${OLD_EMPTY_WORDING}"`)), [old(1)]);
  assert.deepEqual(check(wf(`run: 'echo ${OLD_EMPTY_WORDING}'`)), [old(1)]);
  assert.deepEqual(check(wf(`run: echo ${OLD_EMPTY_WORDING}`)), [old(1)]);
  // YAML 이스케이프(\" '' \n)를 푼 뒤의 셸 따옴표가 기준이다.
  assert.deepEqual(check(wf('- run: "curl -o \\"body.html\\" $u"', "- run: 'head ''body.html'''")), BODY2);
  assert.deepEqual(check(wf('run: "curl -o body.html $u\\nhead body.html"')), [at(1)]);
  // 여러 줄 따옴표 문자열은 접혀서 한 줄 명령이 된다. 출력은 그 명령이 시작한 줄로 적는다.
  assert.deepEqual(check(wf(CURL, "- run: 'head", "    body.html'")), BODY2);
  // 접는 블록(>)과 여러 줄 평문.
  assert.deepEqual(check(wf(CURL, '- run: >', '    head', '    body.html')), [at(3)]);
  assert.deepEqual(check(wf(CURL, '- run: head', '    body.html')), BODY2);
});

test('YAML 따옴표 × 셸 따옴표 × 상대 경로 조합', () => {
  assert.deepEqual(check(wf("- run: 'curl -o \"./body.html\" \"$u\"'", "- run: \"cat 'dir/../body.html'\"")), BODY2);
  assert.deepEqual(check(wf('- run: "curl -o ./out/b.html $u"', "- run: 'tail \"out//b.html\"'")), [at(2, 'out/b.html')]);
  // YAML 작은따옴표 안 셸 작은따옴표의 $b는 문자 그대로다.
  assert.deepEqual(check(wf("- run: 'b=$(cat body.html) && echo ''$b'''", CURL)), []);
});

test('run이 아닌 YAML 값(이름·조건·다른 스크립트 블록)은 셸로 보지 않는다', () => {
  assert.deepEqual(check(wf(CURL, '- name: cat body.html', "  if: contains('cat body.html', x)")), []);
  assert.deepEqual(check(wf(CURL, '- uses: x/y@v1', '  with:', '    script: |', '      cat body.html')), []);
  assert.deepEqual(check(wf(CURL, '  paths: [', "    'cat body.html',", '  ]')), []);
});

// ---- 2차 검수 지적 2: echo 인자 사이 공백까지 반영한 옛 문구 ----

test('echo·printf가 실제로 찍는 글자에서 옛 문구를 찾는다', () => {
  const [a, b] = OLD_EMPTY_WORDING.split(' ');
  for (const cmd of [
    `echo ${a} ${b}으로 표시`,
    `echo '${a}' '${b}'`,
    `echo "${a}" ${b}`,
    `echo ${a}\\ ${b}`,
    `echo -n "${a}"   "${b}"`,
    `printf '%s %s\\n' ${a} ${b}`,
    `printf '${a} %s\\n' ${b}`,
    `w='${a} ${b}'; echo "$w"`,
    `echo "${a} ${b}" >&2`,
    `echo ${a} ${b} >> "$GITHUB_STEP_SUMMARY"`,
  ]) {
    assert.deepEqual(check(wf(`  ${cmd}`)), [old(1)], cmd);
  }
  // 명령 치환으로 옮긴 뒤 찍으면 찍은 줄을 적는다.
  assert.deepEqual(check(wf(`  x=$(echo ${a} ${b})`, '  echo "$x"')), [old(2)]);
  // 히어독으로 찍어도 같다.
  assert.deepEqual(check(wf('  cat <<EOF', `  ${a} ${b}`, '  EOF')), [old(1)]);
});

test('옛 문구가 로그에 나가지 않거나 실제로 이어지지 않으면 통과', () => {
  const [a, b] = OLD_EMPTY_WORDING.split(' ');
  for (const cmd of [
    `echo ${a} ${b} > /dev/null`,
    `echo ${a}; echo ${b}`,
    `printf '%s\\n' ${a} ${b}`,
    `echo '${a}${b}'`,
    `x=$(echo ${a} ${b})`,
    `w='${a} ${b}'`,
  ]) {
    assert.deepEqual(check(wf(`  ${cmd}`)), [], cmd);
  }
});

// ---- 2차 검수 지적 3: 같은 파일을 가리키는 경로 ----

test('상대 경로를 정규화해 같은 파일로 본다', () => {
  for (const [dl, show] of [
    ['curl -o body.html $u', 'cat ./body.html'],
    ['curl -o ./body.html $u', 'head body.html'],
    ['curl -o body.html $u', 'tail x/../body.html'],
    ['curl -o body.html $u', 'cat .//body.html'],
    ['curl -o body.html $u', 'cat "$PWD/body.html"'],
    ['curl -o body.html $u', 'cat ${GITHUB_WORKSPACE}/body.html'],
    ['curl -o body.html $u', 'cat *.html'],
    ['curl -o body.html $u', 'cat ./body.htm?'],
    ['f=body.html; curl -o "$f" $u', 'cat body.html'],
    ['curl -o body.html $u', 'f=./body.html; head "$f"'],
  ]) {
    assert.deepEqual(check(wf(`  ${dl}`, `  ${show}`)), BODY2, `${dl} / ${show}`);
  }
  // 값을 모르는 같은 변수 경로끼리는 같은 파일이다.
  assert.deepEqual(check(wf('  curl -o "$D/b.html" $u', '  cat "${D}/b.html"')), [at(2, '$D/b.html')]);
  // 반복 변수·분기로 정해지는 경로는 후보마다 본다.
  for (const show of [
    'for f in *.html; do cat "$f"; done',
    'for f in notes.txt body.html; do head "$f"; done',
    'for f in ./*.html; do tail "./$f"; done',
    'if [ -n "$x" ]; then f=a.txt; else f=body.html; fi; cat "$f"',
  ]) {
    assert.deepEqual(check(wf('  curl -o body.html $u', `  ${show}`)), BODY2, show);
  }
  assert.deepEqual(check(wf('  for f in a.html b.html; do curl -o "$f" $u; done', '  cat b.html')), [at(2, 'b.html')]);
  assert.deepEqual(check(wf('  curl -o body.html $u', '  for f in notes.txt; do cat "$f"; done')), []);
  // 다른 파일은 아니다.
  for (const show of ['cat body.html.bak', 'cat ./body', "cat '*.html'", 'cat other/body.html', 'cat "$E/body.html"']) {
    assert.deepEqual(check(wf('  curl -o body.html $u', `  ${show}`)), [], show);
  }
});

// ---- 2차 검수 지적 4: 인라인 주석 끝 백슬래시 ----

test('주석 안 백슬래시는 다음 줄을 잇지 않는다', () => {
  assert.deepEqual(check(wf(CURL, '  echo ok # comment \\', '  cat body.html')), [at(3)]);
  assert.deepEqual(check(wf(CURL, '  # comment \\', '  cat body.html')), [at(3)]);
  assert.deepEqual(check(wf('run: |', '  curl -o body.html $u', '  true # x \\', '  head body.html')), [at(4)]);
  assert.deepEqual(check(wf('  curl -o body.html $u # 저장 \\', '  head body.html')), BODY2);
  // 주석이 아닌 줄 끝 백슬래시는 잇는다: cat이 echo의 인자가 된다.
  assert.deepEqual(check(wf(CURL, '  echo ok \\', '  cat body.html')), []);
  assert.deepEqual(check(wf(CURL, '  echo a#b \\', '  cat body.html')), []);
  assert.deepEqual(check(wf(CURL, "  echo '# x' \\", '  cat body.html')), []);
});

// ---- 2차 검수 지적 5: 표준 출력 말고 따로 공개되는 경로 ----

test('tee의 공개 대상·표준 오류는 파이프·명령 치환과 따로 기록한다', () => {
  for (const cmd of [
    'cat body.html | tee /dev/stderr >/dev/null',
    'cat body.html | tee "$GITHUB_STEP_SUMMARY" | wc -c',
    'cat body.html | tee -a "$GITHUB_STEP_SUMMARY" > /dev/null',
    'b=$(cat body.html >&2)',
    'b=$(tee /dev/stderr < body.html)',
    'cat body.html >&2 | wc -c',
    'cat body.html 1>&2 | sha256sum',
    'cat body.html >&2 2>/dev/null',
    '{ cat body.html; } >&2 | wc -c',
    'tee >(cat >&2) < body.html > /dev/null',
    'exec 3>&2; cat body.html >&3 | wc -c',
    'cat body.html | tee /dev/fd/2 | wc -c',
    'cp body.html /dev/stderr',
    'cat body.html 2>&1 >/dev/null | tee /dev/stderr | wc -c; cat body.html >&2',
  ]) {
    assert.deepEqual(check(wf(CURL, `  ${cmd}`)), BODY2, cmd);
  }
});

test('표준 오류를 버리거나 다른 곳으로 보낸 순서면 통과', () => {
  for (const cmd of [
    'cat body.html 2>/dev/null >&2',
    'cat body.html 2>&1 >/dev/null | wc -c',
    'cat body.html | tee /dev/null > /dev/null',
    'cat body.html | tee copy.txt | wc -c',
    '{ cat body.html; } > /dev/null',
    '( cat body.html ) | wc -c',
    'cat body.html |& wc -c',
    'exec 1>/dev/null; cat body.html',
    'tee >(wc -c > /dev/null) < body.html > /dev/null',
  ]) {
    assert.deepEqual(check(wf(CURL, `  ${cmd}`)), [], cmd);
  }
  // tee로 복사한 파일은 나중에 찍으면 잡힌다.
  assert.deepEqual(check(wf(CURL, '  cat body.html | tee copy.txt | wc -c', '  cat copy.txt')), [at(3)]);
});

// ---- 2차 검수 지적 6: curl 본문 저장·폐기 × 상태 코드 리다이렉트 ----

test('-o로 본문을 따로 보낸 curl의 표준 출력(상태 코드) 파일은 응답 파일이 아니다', () => {
  for (const [dl, show] of [
    ["curl -o /dev/null -w '%{http_code}' $u > code", 'cat code'],
    ["curl -o /dev/null -w '%{http_code}' $u > code", 'head code'],
    ["curl -s -w '%{http_code}' -o /dev/null $u | tee code.txt", 'cat code.txt'],
    ["curl -s -o body.html -w '%{http_code}' $u > code", 'cat code'],
    ["curl -sS -O $u > log.txt", 'cat log.txt'],
  ]) {
    assert.deepEqual(check(wf(`  ${dl}`, `  ${show}`)), [], `${dl} / ${show}`);
  }
  // 본문을 저장한 쪽은 여전히 잡는다.
  assert.deepEqual(check(wf("  curl -s -o body.html -w '%{http_code}' $u > code", '  cat code body.html')), BODY2);
});

test('curl 표준 출력이 본문이면 그것을 받은 파일이 응답 파일이다', () => {
  for (const [dl, file] of [
    ['curl -s $u > page.html', 'page.html'],
    ['curl -s -o - $u > page.html', 'page.html'],
    ['curl -s $u | tee page.html > /dev/null', 'page.html'],
    ['curl -s $u 2>/dev/null >> page.html', 'page.html'],
    ['b=$(curl -s $u); echo "$b" > page.html', 'page.html'],
    ['wget -qO page.html $u', 'page.html'],
  ]) {
    assert.deepEqual(check(wf(`  ${dl}`, `  cat ${file}`)), [at(2, file)], dl);
  }
});

// ---- 2차 검수 지적 7: 변수 확장·재대입·작은따옴표 ----

test('변수는 실행 순서대로: 재대입·작은따옴표·대입 전 출력은 통과', () => {
  for (const lines of [
    ['b=$(cat body.html)', 'b=ok', 'echo $b'],
    ['b=$(cat body.html)', "echo '$b'"],
    ['b=$(cat body.html)', 'echo "\\$b"'],
    ['echo "$b"', 'b=$(cat body.html)'],
    ['b=$(cat body.html)', 'echo "${#b}"'],
    ['b=$(cat body.html)', 'unset b', 'echo "$b"'],
    ['b=$(cat body.html)', 'echo "${b:+있음}"'],
    ['if true; then b=ok; else b=no; fi', 'echo "$b"'],
    ['b=$(cat body.html) true', 'echo "$b"'],
    ['cat body.html | read -r b', 'echo "$b"'],
    ['b=$(cat body.html)', 'echo "$c"'],
  ]) {
    assert.deepEqual(check(wf(CURL, ...lines.map((l) => `  ${l}`))), [], lines.join(' / '));
  }
  // 다른 run 단계는 다른 셸이다.
  assert.deepEqual(check(wf(CURL, '- run: b=$(cat body.html)', '- run: echo "$b"')), []);
});

test('변수에 응답 본문이 남아 있을 수 있으면 출력한 줄을 잡는다', () => {
  for (const [lines, line] of [
    [['b=$(cat body.html)', 'echo $b'], 3],
    [['b=$(cat body.html)', 'echo "${b:0:100}"'], 3],
    [['b=$(cat body.html)', 'echo "${b//x/y}"'], 3],
    [['b=$(cat body.html)', 'c="pre $b"', 'echo "$c"'], 4],
    [['b=$(cat body.html)', '[ -n "$x" ] && b=ok', 'echo "$b"'], 4],
    [['b=$(cat body.html)', 'if [ -n "$x" ]; then b=ok; fi', 'echo "$b"'], 4],
    [['b=$(cat body.html)', '( b=ok )', 'echo "$b"'], 4],
    [['for i in 1 2; do', '  echo "$b"', '  b=$(cat body.html)', 'done'], 3],
    [['read -r first < body.html', 'echo "$first"'], 3],
    [['while read -r l; do', '  echo "$l"', 'done < body.html'], 3],
    [['cat body.html | while read -r l; do echo "$l"; done'], 2],
    [['printf -v b "%s" "$(cat body.html)"', 'echo "$b"'], 3],
    [['export b="$(cat body.html)"', 'echo "$b"'], 3],
    [['mapfile -t arr < body.html', 'printf "%s\\n" "${arr[@]}"'], 3],
    [['b=$(cat body.html)', 'echo "${b:-없음}"'], 3],
    [['set -x', 'b=$(cat body.html)'], 3],
    [['eval "cat body.html"'], 2],
    [["bash -c 'cat body.html'"], 2],
    [['show() { cat body.html; }'], 2],
  ]) {
    assert.deepEqual(check(wf(CURL, ...lines.map((l) => `  ${l}`))), [at(line)], lines.join(' / '));
  }
});

// ---- 실제 워크플로 ----

// deploy-cf.yml은 보호 경로라 PM PR로 고친다(docs/ORCH_MANUAL.md '공개 로그 규칙').
// deploy-cf.yml을 고치는 PM PR이 이 목록을 함께 비운다.
// 여기에 새 위반을 더하지 않는다 — 새 위반은 워크플로를 고쳐서 없앤다.
const PENDING_PM_PR = [
  'deploy-cf.yml:48 옛 빈 데이터 문구',
  'deploy-cf.yml:58 응답 본문 출력 (body.html)',
];

function readWorkflows() {
  const dir = '.github/workflows';
  const out = {};
  for (const name of readdirSync(dir).filter((f) => /\.ya?ml$/.test(f)).sort()) {
    out[name] = readFileSync(join(dir, name), 'utf8');
  }
  return out;
}

test('실제 .github/workflows 결과가 고칠 예정 목록 PENDING_PM_PR과 정확히 같다', () => {
  assert.deepEqual(publicLogProblems(readWorkflows()), PENDING_PM_PR);
});
