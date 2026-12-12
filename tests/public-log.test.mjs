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
// 1) YAML: 실행되는 'run' 값만 셸 스크립트로 꺼낸다(name·env·with 같은 표시용 값은 셸이 아님). 원래 줄 번호를 붙인다.
//    블록(|·>, 접기 규칙 포함)·따옴표 값(\n 같은 이스케이프·줄 접기)·여러 줄 일반 값·따옴표 키('"run":값')·
//    인라인 매핑/시퀀스('- { run: … }'·'steps: [{run: …}]', 중첩·여러 줄)를 읽고, 'jobs: # test'처럼 값이 주석뿐인 키 아래도 계속 본다.
// 2) 줄: 셸 주석 줄은 건너뛰고, 줄 끝 백슬래시로 이어진 줄은 한 줄로 합친다(줄 번호는 시작 줄). heredoc 본문은 그 명령의 입력이다.
//    ${{ }} 식은 평가하지 않고, 문자열 리터럴('…') 밖의 공백·대소문자만 맞춘 글자 그대로를 한 낱말 조각으로 둔다.
// 3) 셸: 따옴표·이스케이프·$(...)·`...`·<(...)·변수 참조(실제로 펼쳐지는 것만)를 읽어
//    ; && || | ( ) 줄바꿈과 if/then/for/do 같은 예약어로 명령을 나누고, 리다이렉트(< > >> >& <<< <<)를 따로 둔다.
// 4) 평가: curl -o/--output 파일(/dev/null 제외)을 응답 파일로 모은다(워크플로 전체, 줄 순서 무관 — 고정점).
//    명령마다 옵션값(head -n 5의 5)·스크립트(sed·awk·grep의 첫 인자, -e/-f 값)를 입력 파일과 구분하고, 표준 입력('-'·/dev/stdin)도 함께 따라
//    응답 내용이 로그(표준 출력·표준 오류·$GITHUB_STEP_SUMMARY)에 닿으면 위반이다. 공개 경로에 쓰는 순간(> 리다이렉트·tee·cp) 바로 기록한다.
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
  paste: { short: 'd' },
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
READ.zcat = READ.cat;
// 표준 입력만 거쳐 내보내는 명령(인자는 파일이 아님).
const FILTER = new Set(['tr']);
// 내용을 표준 출력으로 내지 않는 명령.
const SILENT = new Set([
  'wc', 'md5sum', 'sha1sum', 'sha256sum', 'sha512sum', 'cksum', 'rm', 'test', '[', '[[', 'true', 'false', ':',
  'stat', 'ls', 'du', 'file', 'mkdir', 'touch', 'exit', 'return', 'cd', 'sleep', 'unset', 'set', 'shift',
  'cmp', 'chmod',
]);
const PRINT = new Set(['echo', 'printf']);
const DECLARE = new Set(['export', 'declare', 'local', 'readonly', 'typeset']);
const COPY = new Set(['cp', 'mv', 'ln', 'install']);
const SHELLS = new Set(['bash', 'sh', 'dash', 'zsh']);
// 명령 자리에서 건너뛰는 낱말(다음 낱말이 명령).
const KEYWORDS = new Set(['if', 'then', 'else', 'elif', 'fi', 'do', 'done', 'while', 'until', '!', '{', '}', 'esac', 'sudo', 'command', 'builtin', 'exec', 'nohup', 'time']);
// 로그·공개 기록 그 자체인 경로(/dev/stdout·/dev/stderr는 그 순간의 표준 출력·표준 오류를 따라간다).
const LOG_PATHS = new Set(['$GITHUB_STEP_SUMMARY', '/dev/tty', '/dev/console']);
const CURL_SHORT_VALUE = 'AbcCdDeEFHKmorPQtTuUwxXyYz';
const CURL_LONG_VALUE = new Set([
  '--max-time', '--header', '--data', '--data-raw', '--data-binary', '--data-urlencode', '--write-out', '--request',
  '--user', '--user-agent', '--connect-timeout', '--retry', '--retry-delay', '--retry-max-time', '--form', '--cookie',
  '--referer', '--proxy', '--url', '--dump-header', '--config', '--output-dir', '--cacert', '--range',
]);
const SUB = '\u0001'; // 명령 치환 자리(값을 모름)

const union = (into, from) => { if (from) for (const x of from) into.add(x); return into; };
const indentOf = (s) => /^ */.exec(s)[0].length;
const basename = (p) => p.replace(/^.*\//, '');

// ---- ${{ }} 식: 평가하지 않는다. 리터럴('…', '' 이스케이프) 안은 그대로, 밖은 공백을 빼고 소문자로 맞춘다. ----
const EXPRS = [];
function exprToken(src) {
  let canon = '';
  for (let k = 0; k < src.length; k++) {
    const c = src[k];
    if (c === "'") {
      let e = k + 1;
      while (e < src.length && !(src[e] === "'" && src[e + 1] !== "'")) e += src[e] === "'" ? 2 : 1;
      canon += src.slice(k, e + 1);
      k = e;
      continue;
    }
    if (!/\s/.test(c)) canon += c.toLowerCase();
  }
  let id = EXPRS.indexOf(canon);
  if (id < 0) id = EXPRS.push(canon) - 1;
  return `\u0002${id}\u0003`;
}
function replaceExprs(text) {
  let out = '';
  let i = 0;
  for (;;) {
    const j = text.indexOf('${{', i);
    if (j < 0) return out + text.slice(i);
    let k = j + 3;
    while (k < text.length && !text.startsWith('}}', k)) {
      if (text[k] === "'") { k++; while (k < text.length && !(text[k] === "'" && text[k + 1] !== "'")) k += text[k] === "'" ? 2 : 1; }
      k++;
    }
    if (k >= text.length) return out + text.slice(i);
    out += text.slice(i, j) + exprToken(text.slice(j + 3, k));
    i = k + 2;
  }
}
const showName = (s) => s.replace(/\u0002(\d+)\u0003/g, (_, k) => `\${{ ${EXPRS[k]} }}`);

// ---- 1) YAML: run 값만 꺼낸다 ----
function closeQuote(s, q) {
  for (let k = 0; k < s.length; k++) {
    if (q === '"' && s[k] === '\\') { k++; continue; }
    if (s[k] === q) { if (q === "'" && s[k + 1] === "'") { k++; continue; } return k; }
  }
  return -1;
}

const ESC = { n: '\n', t: '\t', r: '\r', 0: '\0', a: '\x07', b: '\b', e: '\x1b', f: '\f', v: '\v', N: '\x85', _: '\xa0', L: ' ', P: ' ' };
// 따옴표 값 풀기: 이스케이프와 줄 접기(줄바꿈 하나 → 공백, 빈 줄 → 줄바꿈).
function decodeQuoted(s, q) {
  let out = '';
  for (let k = 0; k < s.length; k++) {
    const c = s[k];
    if (q === '"' && c === '\\') {
      const d = s[k + 1];
      if (d === '\n') { k++; while (s[k + 1] === ' ' || s[k + 1] === '\t') k++; continue; }
      const len = { x: 2, u: 4, U: 8 }[d];
      if (len) { out += String.fromCodePoint(parseInt(s.slice(k + 2, k + 2 + len), 16) || 0); k += 1 + len; continue; }
      out += ESC[d] ?? d ?? '';
      k++;
      continue;
    }
    if (q === "'" && c === "'" && s[k + 1] === "'") { out += "'"; k++; continue; }
    if (c === '\n') {
      out = out.replace(/[ \t]+$/, '');
      let breaks = 0;
      while (k + 1 < s.length && /[ \t\n]/.test(s[k + 1])) { k++; if (s[k] === '\n') breaks++; }
      out += breaks ? '\n'.repeat(breaks) : ' ';
      continue;
    }
    out += c;
  }
  return out;
}

function foldLines(parts) {
  let out = '';
  let blanks = 0;
  let first = true;
  for (const p of parts) {
    const t = p.trim();
    if (!t) { blanks++; continue; }
    out += first ? t : blanks ? '\n'.repeat(blanks) + t : ' ' + t;
    first = false;
    blanks = 0;
  }
  return out;
}

const textLines = (s, line) => s.split('\n').map((text) => ({ text, line }));

function keyMatch(rest) {
  const m = /^"((?:[^"\\]|\\.)*)"[ \t]*:/.exec(rest) || /^'((?:[^']|'')*)'[ \t]*:/.exec(rest) || /^([A-Za-z_][\w.-]*)[ \t]*:(?=\s|$)/.exec(rest);
  return m ? { key: m[1], len: m[0].length } : null;
}

// 인라인(flow) 컬렉션 파서. onPair(key, 값|null, 키 위치)
function flowWs(p) {
  for (;;) {
    while (p.k < p.s.length && /\s/.test(p.s[p.k])) p.k++;
    if (p.s[p.k] === '#' && (p.k === 0 || /\s/.test(p.s[p.k - 1]))) { while (p.k < p.s.length && p.s[p.k] !== '\n') p.k++; continue; }
    return;
  }
}
function flowNode(p, onPair) {
  flowWs(p);
  const c = p.s[p.k];
  if (c === '{' || c === '[') { p.k++; flowEntries(p, c === '{' ? '}' : ']', onPair); return null; }
  if (c === '"' || c === "'") {
    const rest = p.s.slice(p.k + 1);
    const e = closeQuote(rest, c);
    p.k += 1 + (e < 0 ? rest.length : e + 1);
    return decodeQuoted(e < 0 ? rest : rest.slice(0, e), c);
  }
  const start = p.k;
  while (p.k < p.s.length) {
    const d = p.s[p.k];
    if (',[]{}'.includes(d)) break;
    if (d === ':' && (p.k + 1 >= p.s.length || /[\s,[\]{}]/.test(p.s[p.k + 1]))) break;
    if (d === '#' && /\s/.test(p.s[p.k - 1])) break;
    p.k++;
  }
  return foldLines(p.s.slice(start, p.k).split('\n'));
}
function flowEntries(p, close, onPair) {
  for (;;) {
    flowWs(p);
    if (p.k >= p.s.length) return;
    const c = p.s[p.k];
    if (c === close) { p.k++; return; }
    if (c === ',' || c === '}' || c === ']') { p.k++; continue; }
    const off = p.k;
    const key = flowNode(p, onPair);
    flowWs(p);
    if (p.s[p.k] === ':') {
      p.k++;
      flowWs(p);
      const val = p.k < p.s.length && !',}]'.includes(p.s[p.k]) ? flowNode(p, onPair) : '';
      if (typeof key === 'string') onPair(key, val, off);
    }
    if (p.k === off) p.k++;
  }
}
function flowClosed(s) {
  let depth = 0;
  for (let k = 0; k < s.length; k++) {
    const c = s[k];
    if (c === '"' || c === "'") { const e = closeQuote(s.slice(k + 1), c); if (e < 0) return false; k += e + 1; continue; }
    if (c === '#' && (k === 0 || /\s/.test(s[k - 1]))) { while (k < s.length && s[k] !== '\n') k++; continue; }
    if (c === '{' || c === '[') depth++;
    else if ((c === '}' || c === ']') && --depth === 0) return true;
  }
  return false;
}

function yamlScripts(body) {
  const phys = body.replace(/\r/g, '').split('\n');
  const scripts = [];

  const flowAt = (i, col) => {
    let src = phys[i].slice(col);
    const starts = [0];
    let j = i;
    while (!flowClosed(src) && j + 1 < phys.length) { src += '\n'; starts.push(src.length); src += phys[++j]; }
    const lineAt = (off) => { let k = 0; while (k + 1 < starts.length && starts[k + 1] <= off) k++; return i + 1 + k; };
    flowNode({ s: src, k: 0 }, (key, val, off) => { if (key === 'run' && typeof val === 'string') scripts.push(textLines(val, lineAt(off))); });
    return j + 1;
  };

  const blockAt = (i, keyCol, header, isRun) => {
    const folded = header[0] === '>';
    const lines = [];
    let ind = -1;
    let j = i + 1;
    for (; j < phys.length; j++) {
      const s = phys[j];
      if (!s.trim()) { lines.push({ text: '', line: j + 1 }); continue; }
      const k = indentOf(s);
      if (k <= keyCol || (ind >= 0 && k < ind)) break;
      if (ind < 0) ind = k;
      lines.push({ text: s.slice(ind), line: j + 1 });
    }
    if (!isRun) return j;
    if (!folded) { scripts.push(lines); return j; }
    // 접는 블록(>): 들여쓰기가 같은 이웃 줄은 공백으로 합치고, 빈 줄·더 들여 쓴 줄은 줄을 나눈다.
    const out = [];
    let cur = null;
    let blank = false;
    for (const l of lines) {
      if (!l.text) { blank = true; continue; }
      const more = /^[ \t]/.test(l.text);
      if (cur && !more && !cur.more && !blank) cur.text += ` ${l.text}`;
      else { if (cur) out.push(cur); cur = { text: l.text, line: l.line, more }; }
      blank = false;
    }
    if (cur) out.push(cur);
    scripts.push(out);
    return j;
  };

  const scalarAt = (i, off, keyCol, isRun) => {
    const first = phys[i].slice(off);
    const q = first[0];
    if (q === '"' || q === "'") {
      let raw = first.slice(1);
      let j = i;
      let e = closeQuote(raw, q);
      while (e < 0 && j + 1 < phys.length) { raw += `\n${phys[++j]}`; e = closeQuote(raw, q); }
      if (isRun) scripts.push(textLines(decodeQuoted(e < 0 ? raw : raw.slice(0, e), q), i + 1));
      return j + 1;
    }
    // 일반(plain) 값: 더 들여 쓴 다음 줄들이 이어지고 접힌다. ' #'부터는 주석.
    const parts = [first];
    let j = i;
    if (!/(?:^|\s)#/.test(first)) {
      while (j + 1 < phys.length) {
        const s = phys[j + 1];
        const t = s.trim();
        if (t && (indentOf(s) <= keyCol || t.startsWith('#'))) break;
        parts.push(s);
        j++;
        if (/\s#/.test(t)) break;
      }
    }
    const text = foldLines(parts).replace(/(?:^|\s)#.*$/, '');
    if (isRun) scripts.push(textLines(text, i + 1));
    return j + 1;
  };

  let i = 0;
  while (i < phys.length) {
    const raw = phys[i];
    const t = raw.trim();
    if (!t || t.startsWith('#')) { i++; continue; }
    let col = indentOf(raw);
    let rest = raw.slice(col);
    for (let m; (m = /^-(?:[ \t]+|$)/.exec(rest)) && rest; ) { col += m[0].length; rest = rest.slice(m[0].length); }
    if (!rest) { i++; continue; }
    if (rest[0] === '{' || rest[0] === '[') { i = flowAt(i, col); continue; }
    const km = keyMatch(rest);
    if (!km) { i++; continue; }
    const isRun = km.key === 'run';
    const vcol = col + km.len;
    const v = raw.slice(vcol);
    const vt = v.trim();
    if (!vt || vt.startsWith('#')) {
      // 값이 다음 줄(더 들여 씀)에 오는 일반·따옴표 값
      let j = i + 1;
      while (j < phys.length && (!phys[j].trim() || phys[j].trim().startsWith('#'))) j++;
      if (j < phys.length && indentOf(phys[j]) > col) {
        const r = phys[j].trim();
        if (!/^-(?:\s|$)/.test(r) && !keyMatch(r) && r[0] !== '{' && r[0] !== '[' && r[0] !== '|' && r[0] !== '>') {
          i = scalarAt(j, indentOf(phys[j]), col, isRun);
          continue;
        }
      }
      i++;
      continue;
    }
    const off = vcol + (v.length - v.trimStart().length);
    if (/^[|>]/.test(vt)) i = blockAt(i, col, vt, isRun);
    else if (vt[0] === '{' || vt[0] === '[') i = flowAt(i, off);
    else i = scalarAt(i, off, col, isRun);
  }
  return scripts;
}

// ---- 2) 셸 낱말 ----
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

// 낱말 = { v: 글자, subs: 명령 치환 본문, refs: 실제로 펼쳐지는 변수 참조 {name, start, end, plain}, quoted, proc }
const newWord = () => ({ t: 'w', v: '', subs: [], refs: [], quoted: false, proc: null });

function readDollar(s, i, w) {
  if (s.startsWith('$((', i)) { const e = matchParen(s, i + 1); w.v += s.slice(i, e); return e; }
  if (s.startsWith('$(', i)) { const e = matchParen(s, i + 1); w.subs.push(s.slice(i + 2, e - 1)); w.v += SUB; return e; }
  if (s.startsWith('${', i)) {
    const j = s.indexOf('}', i);
    const e = j < 0 ? s.length : j + 1;
    const m = /^([A-Za-z_]\w*)([\s\S]*)$/.exec(s.slice(i + 2, e - 1));
    const start = w.v.length;
    // ${#b}(길이)·${!b}·${1}은 내용이 아니다.
    if (!m) { w.v += s.slice(i, e); return e; }
    w.v += m[2] ? s.slice(i, e) : `$${m[1]}`;
    w.refs.push({ name: m[1], start, end: w.v.length, plain: !m[2] });
    return e;
  }
  const m = /^\$([A-Za-z_]\w*)/.exec(s.slice(i));
  if (m) {
    const start = w.v.length;
    w.v += m[0];
    w.refs.push({ name: m[1], start, end: w.v.length, plain: true });
    return i + m[0].length;
  }
  w.v += '$';
  return i + 1;
}

function readBacktick(s, i, w) {
  const j = s.indexOf('`', i + 1);
  const e = j < 0 ? s.length : j;
  w.subs.push(s.slice(i + 1, e));
  w.v += SUB;
  return e + 1;
}

// heredoc 본문처럼 따옴표 없이 $·`·\ 만 특별한 글자열을 읽는다.
function expandText(s) {
  const w = newWord();
  for (let i = 0; i < s.length; ) {
    if (s[i] === '\\') { w.v += s[i + 1] ?? ''; i += 2; continue; }
    if (s[i] === '$') { i = readDollar(s, i, w); continue; }
    if (s[i] === '`') { i = readBacktick(s, i, w); continue; }
    w.v += s[i++];
  }
  return w;
}

const OP = /^(?:&>>|&>|\d*>>|\d*>&|\d*>\||\d*>|\d*<<<|\d*<<-|\d*<<|\d*<&|\d*<|\|\||\|&|\||&&|;;|;|&|\(|\))/;

function tokenize(s) {
  const toks = [];
  let i = 0;
  while (i < s.length) {
    const c = s[i];
    if (c === '\n') { toks.push({ t: 'op', v: ';' }); i++; continue; } // 따옴표 밖 줄바꿈은 명령 구분
    if (c === ' ' || c === '\t' || c === '\r') { i++; continue; }
    if (c === '#') { while (i < s.length && s[i] !== '\n') i++; continue; } // 낱말 첫 글자의 # 부터는 주석
    if ((c === '<' || c === '>') && s[i + 1] === '(') {
      const e = matchParen(s, i + 1);
      const w = newWord();
      w.subs.push(s.slice(i + 2, e - 1));
      w.v = SUB;
      w.proc = c;
      toks.push(w);
      i = e;
      continue;
    }
    const op = OP.exec(s.slice(i));
    if (op) { toks.push({ t: 'op', v: op[0] }); i += op[0].length; continue; }
    const w = newWord();
    while (i < s.length) {
      const ch = s[i];
      if (ch === '\\') { w.quoted = true; if (s[i + 1] !== '\n') w.v += s[i + 1] ?? ''; i += 2; continue; }
      if (ch === "'") { w.quoted = true; const j = s.indexOf("'", i + 1); const e = j < 0 ? s.length : j; w.v += s.slice(i + 1, e); i = e + 1; continue; }
      if (ch === '"') {
        w.quoted = true;
        i++;
        while (i < s.length && s[i] !== '"') {
          const d = s[i];
          if (d === '\\' && '$`"\\\n'.includes(s[i + 1])) { if (s[i + 1] !== '\n') w.v += s[i + 1]; i += 2; continue; }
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
      if (' \t\r\n|&;()<>'.includes(ch)) break;
      w.v += ch;
      i++;
    }
    toks.push(w);
  }
  return toks;
}

// 낱말의 off 글자부터를 새 낱말로(옵션에 붙은 값·대입 값).
function subWord(w, off) {
  const refs = w.refs.filter((r) => r.start >= off).map((r) => ({ ...r, start: r.start - off, end: r.end - off }));
  const subsBefore = (w.v.slice(0, off).match(/\u0001/g) ?? []).length;
  return { t: 'w', v: w.v.slice(off), subs: w.subs.slice(subsBefore), refs, quoted: w.quoted, proc: null };
}

// 결과: 파이프라인 목록. 파이프라인 = 명령 목록, 명령 = { words, assigns, redirs }.
function parse(tokens, heredocs = []) {
  const pipes = [];
  let pipe = [];
  let cmd = { words: [], assigns: [], redirs: [] };
  let mode = null; // null | 'case' | { name, words } (for/select)
  let hd = 0;
  const endCmd = () => {
    if (cmd.words.length || cmd.assigns.length || cmd.redirs.length) pipe.push(cmd);
    cmd = { words: [], assigns: [], redirs: [] };
  };
  const endPipe = () => {
    endCmd();
    if (pipe.length) pipes.push(pipe);
    pipe = [];
    if (mode && mode !== 'case' && mode.name) pipes.push([{ words: [], redirs: [], assigns: [{ name: mode.name, words: mode.words }] }]);
    mode = null;
  };
  for (let k = 0; k < tokens.length; k++) {
    const t = tokens[k];
    if (t.t === 'op') {
      if (t.v === '|' || t.v === '|&') { endCmd(); continue; }
      if (/[<>]/.test(t.v)) {
        const target = tokens[k + 1]?.t === 'w' ? tokens[++k] : null;
        const r = { op: t.v, target };
        if (/^\d*<<-?$/.test(t.v)) r.heredoc = heredocs[hd++];
        if (!mode) cmd.redirs.push(r);
        continue;
      }
      endPipe();
      continue;
    }
    if (mode === 'case') continue;
    if (mode) {
      if (!mode.name) mode.name = t.v;
      else if (t.v === 'in' && !mode.inSeen) mode.inSeen = true;
      else mode.words.push(t);
      continue;
    }
    if (!cmd.words.length) {
      const a = /^([A-Za-z_]\w*)\+?=/.exec(t.v);
      if (a) { cmd.assigns.push({ name: a[1], words: [subWord(t, a[0].length)] }); continue; }
      if (KEYWORDS.has(t.v) && !t.quoted) continue;
      if ((t.v === 'for' || t.v === 'select') && !t.quoted) { mode = { name: '', words: [] }; continue; }
      if (t.v === 'case' && !t.quoted) { mode = 'case'; continue; }
    }
    cmd.words.push(t);
  }
  endPipe();
  return pipes;
}

// 셸 스크립트(줄 목록) → 단위(논리 줄) 목록. 주석 줄을 빼고, \ 줄 잇기를 합치고, heredoc 본문을 떼어 둔다.
function shellUnits(lines) {
  const units = [];
  let i = 0;
  while (i < lines.length) {
    const first = lines[i];
    if (first.text.trim().startsWith('#')) { i++; continue; }
    let text = replaceExprs(first.text);
    while (/(?:^|[^\\])(?:\\\\)*\\$/.test(text) && i + 1 < lines.length) text = text.slice(0, -1) + replaceExprs(lines[++i].text);
    i++;
    const toks = tokenize(text);
    const heredocs = [];
    for (let k = 0; k < toks.length; k++) {
      const t = toks[k];
      if (t.t !== 'op' || !/^\d*<<-?$/.test(t.v) || toks[k + 1]?.t !== 'w') continue;
      const delim = toks[k + 1].v;
      const body = [];
      while (i < lines.length) {
        let l = lines[i++].text;
        if (t.v.endsWith('-')) l = l.replace(/^\t+/, '');
        if (l.trimEnd() === delim) break;
        body.push(replaceExprs(l));
      }
      heredocs.push({ body: body.join('\n'), quoted: toks[k + 1].quoted });
    }
    units.push({ line: first.line, toks, heredocs });
  }
  return units;
}

// ---- 3) 평가 ----
const normPath = (p) => p.replace(/^(?:\.\/)+/, '');

// 낱말이 가리킬 수 있는 경로들. 글자 그대로 대입된 변수($f, ${f})는 그 값으로 펼친다.
function wordPaths(w, ctx) {
  let outs = [w.v];
  for (const r of [...w.refs].filter((x) => x.plain).sort((a, b) => b.start - a.start)) {
    const vals = ctx.strs.get(r.name);
    if (!vals || !vals.size) continue;
    const next = [];
    for (const o of outs) {
      if (ctx.dyn.has(r.name)) next.push(o);
      for (const v of vals) next.push(o.slice(0, r.start) + v + o.slice(r.end));
    }
    outs = next.slice(0, 64);
  }
  return [...new Set(outs.map(normPath))].filter((p) => p && !p.includes(SUB));
}

function leak(ctx, line, files) {
  for (const f of files) ctx.problems.add(`${line}\t${MSG_BODY} (${f})`);
}

function evalPipe(pipe, ctx, line) {
  let stream = null; // null = 입력 없음(파이프 첫 명령)
  for (const cmd of pipe) stream = evalCmd(cmd, stream, ctx, line);
  return stream;
}

function evalTokens(toks, ctx, line, heredocs) {
  const out = new Set();
  for (const pipe of parse(toks, heredocs)) union(out, evalPipe(pipe, ctx, line));
  return out;
}

const evalText = (text, ctx, line) => evalTokens(tokenize(text), ctx, line);

// 낱말을 펼친 값에 실린 응답 파일(명령 치환 출력 + 실제로 펼쳐지는 변수).
function wordBody(w, ctx, line) {
  const out = new Set();
  for (const inner of w.subs) union(out, evalText(/^\s*<(?![<(])/.test(inner) ? `cat ${inner}` : inner, ctx, line));
  for (const r of w.refs) union(out, ctx.vars.get(r.name));
  return out;
}

// 파일 인자를 읽었을 때 실리는 응답 파일.
function fileTaint(w, ctx, line) {
  if (w.proc === '<') return wordBody(w, ctx, line);
  return new Set(wordPaths(w, ctx).filter((f) => ctx.files.has(f)));
}

function addVar(ctx, name, files) {
  if (!files.size) return;
  if (!ctx.vars.has(name)) ctx.vars.set(name, new Set());
  union(ctx.vars.get(name), files);
}

function assign(ctx, name, words, line) {
  const taint = new Set();
  for (const w of words) union(taint, wordBody(w, ctx, line));
  addVar(ctx, name, taint);
  if (ctx.dyn.has(name)) return;
  if (words.some((w) => w.subs.length || w.proc)) { ctx.dyn.add(name); return; }
  if (!ctx.strs.has(name)) ctx.strs.set(name, new Set());
  const vals = ctx.strs.get(name);
  for (const w of words) for (const p of wordPaths(w, ctx)) vals.add(p);
  if (vals.size > 8) ctx.dyn.add(name);
}

// 출력 대상: stream(표준 출력 = 파이프·명령 치환·로그로 이어짐) | log(공개 로그) | null | file
function destOf(w, fd1, fd2, ctx) {
  const out = [];
  for (const p of wordPaths(w, ctx)) {
    if (p === '/dev/null') continue;
    if (p === '/dev/stdout' || p === '/dev/fd/1') out.push(...fd1);
    else if (p === '/dev/stderr' || p === '/dev/fd/2') out.push(...fd2);
    else if (LOG_PATHS.has(p)) out.push({ k: 'log' });
    else out.push({ k: 'file', f: p });
  }
  if (w.proc === '>') out.push({ k: 'log' }); // >(...) 안 명령의 출력은 따로 보지 않고 보수적으로
  return out;
}

function resolveFds(redirs, ctx) {
  let fd1 = [{ k: 'stream' }];
  let fd2 = [{ k: 'log' }];
  for (const r of redirs) {
    if (!r.target) continue;
    if (/^&>>?$/.test(r.op)) { fd1 = fd2 = destOf(r.target, fd1, fd2, ctx); continue; }
    const m = /^(\d*)(>>|>\||>&|>)$/.exec(r.op);
    if (!m) continue;
    const fd = m[1] || '1';
    let d;
    if (m[2] === '>&') {
      const t = r.target.v;
      if (t === '1') d = fd1;
      else if (t === '2') d = fd2;
      else if (/^\d+$/.test(t) || t === '-') d = [];
      else if (fd === '1') { fd1 = fd2 = destOf(r.target, fd1, fd2, ctx); continue; }
      else d = destOf(r.target, fd1, fd2, ctx);
    } else d = destOf(r.target, fd1, fd2, ctx);
    if (fd === '1') fd1 = d;
    else if (fd === '2') fd2 = d;
  }
  return { fd1, fd2 };
}

// 내용(files)을 대상들로 보낸다. stream 쪽으로 간 것만 돌려준다. 공개 경로는 그 자리에서 기록한다.
function send(files, dests, ctx, line) {
  const ret = new Set();
  if (!files.size) return ret;
  for (const d of dests) {
    if (d.k === 'stream') union(ret, files);
    else if (d.k === 'log') leak(ctx, line, files);
    else if (d.k === 'file') ctx.files.add(d.f);
  }
  return ret;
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
    if (opts && a.length > 1 && a.startsWith('-') && !args[k].proc) {
      for (let j = 1; j < a.length; j++) {
        const ch = a[j];
        if (sShort.includes(ch)) scriptGiven = true;
        if (qShort.includes(ch)) quiet = true;
        if (short.includes(ch)) { if (j === a.length - 1) k++; break; }
      }
      continue;
    }
    operands.push(args[k]);
  }
  if (spec.scriptFirst && !scriptGiven) operands.shift();
  return { operands, quiet };
}

const isStdin = (w) => !w.proc && (w.v === '-' || w.v === '/dev/stdin' || w.v === '/dev/fd/0');

function curlOutputs(args, ctx) {
  const out = [];
  for (let k = 0; k < args.length; k++) {
    const a = args[k].v;
    if (a === '--output') { if (k + 1 < args.length) out.push(args[++k]); continue; }
    if (a.startsWith('--output=')) { out.push(subWord(args[k], '--output='.length)); continue; }
    if (a.startsWith('--')) { if (CURL_LONG_VALUE.has(a)) k++; continue; }
    if (a.length > 1 && a.startsWith('-')) {
      for (let j = 1; j < a.length; j++) {
        const ch = a[j];
        if (!CURL_SHORT_VALUE.includes(ch)) continue;
        const val = j < a.length - 1 ? subWord(args[k], j + 1) : args[++k];
        if (ch === 'o' && val) out.push(val);
        break;
      }
    }
  }
  return out.flatMap((w) => wordPaths(w, ctx)).filter((f) => f !== '/dev/null' && f !== '-');
}

// 옵션을 건너뛴 피연산자(값을 받는 짧은 옵션 글자는 valueShort).
function operandsOf(args, valueShort = '') {
  const out = [];
  let opts = true;
  for (let k = 0; k < args.length; k++) {
    const a = args[k].v;
    if (opts && a === '--') { opts = false; continue; }
    if (opts && a.length > 1 && a.startsWith('-') && !args[k].proc) {
      if (!a.startsWith('--') && valueShort.includes(a[a.length - 1])) k++;
      continue;
    }
    out.push(args[k]);
  }
  return out;
}

// 명령 낱말(words)을 실행했을 때 표준 출력에 실리는 응답 파일. 리다이렉트는 fds로 이미 풀려 있다.
function runWords(words, argBodies, stdin, fds, ctx, line) {
  const name = basename(words[0].v);
  const args = words.slice(1);
  const sin = stdin ?? new Set();
  const procIn = () => {
    const s = new Set();
    for (const w of args) if (w.proc === '<') union(s, wordBody(w, ctx, line));
    return s;
  };
  if (name === 'curl') {
    for (const f of curlOutputs(args, ctx)) ctx.files.add(f);
    return new Set();
  }
  if (PRINT.has(name)) {
    const text = args.map((w) => w.v).join(' ').replace(/\s+/g, ' ');
    if (name === 'echo' && text.includes(OLD_EMPTY_WORDING)) ctx.problems.add(`${line}\t${MSG_OLD}`);
    const out = new Set();
    for (const b of argBodies.slice(1)) union(out, b);
    return out;
  }
  if (name === 'read' || name === 'mapfile' || name === 'readarray') {
    const src = stdin ?? ctx.loopStdin;
    const ops = operandsOf(args, name === 'read' ? 'adinNptu' : 'dnOsuCc');
    const names = name === 'read' ? ops.map((w) => w.v) : [ops.at(-1)?.v ?? 'MAPFILE'];
    args.forEach((a, k) => { if (name === 'read' && /^-\w*a$/.test(a.v)) names.push(args[k + 1]?.v); });
    for (const n of names) if (n) { addVar(ctx, n, src); ctx.dyn.add(n); }
    return new Set();
  }
  if (DECLARE.has(name)) {
    for (const w of args) {
      const a = /^([A-Za-z_]\w*)\+?=/.exec(w.v);
      if (a) assign(ctx, a[1], [subWord(w, a[0].length)], line);
    }
    return new Set();
  }
  if (name === 'env' || name === 'timeout' || name === 'nice' || name === 'stdbuf') {
    let k = 1;
    while (k < words.length && (words[k].v.startsWith('-') || (name === 'env' && /^[A-Za-z_]\w*=/.test(words[k].v)))) {
      if (name === 'nice' && words[k].v === '-n') k++;
      k++;
    }
    if (name === 'timeout') k++;
    if (k >= words.length) return new Set();
    return runWords(words.slice(k), argBodies.slice(k), stdin, fds, ctx, line);
  }
  if (SHELLS.has(name) || name === 'eval') {
    const c = name === 'eval' ? 0 : args.findIndex((w) => /^-\w*c\w*$/.test(w.v));
    if (c < 0 || (name !== 'eval' && !args[c + 1])) return new Set(sin);
    const script = name === 'eval' ? args.map((w) => w.v).join(' ') : args[c + 1].v;
    return evalText(script, ctx, line);
  }
  if (SILENT.has(name)) return new Set();
  if (name === 'tee') {
    for (const w of operandsOf(args)) send(sin, destOf(w, fds.fd1, fds.fd2, ctx), ctx, line);
    return new Set(sin);
  }
  if (COPY.has(name)) {
    const ops = operandsOf(args, 'tSm');
    const t = args.findIndex((w) => w.v === '-t' || w.v === '--target-directory');
    const dst = t >= 0 ? args[t + 1] : ops.at(-1);
    const srcs = t >= 0 ? ops.filter((w) => w !== dst) : ops.slice(0, -1);
    if (!dst || !srcs.length) return new Set();
    let ret = new Set();
    for (const s of srcs) {
      const taint = isStdin(s) ? sin : fileTaint(s, ctx, line);
      if (!taint.size) continue;
      let dests = destOf(dst, fds.fd1, fds.fd2, ctx);
      if (t >= 0 || dst.v.endsWith('/')) dests = dests.map((d) => (d.k === 'file' ? { k: 'file', f: `${d.f.replace(/\/$/, '')}/${basename(s.v)}` } : d));
      ret = union(ret, send(taint, dests, ctx, line));
    }
    return ret;
  }
  if (name === 'dd') {
    const inW = args.find((w) => w.v.startsWith('if='));
    const ofW = args.find((w) => w.v.startsWith('of='));
    const taint = inW ? fileTaint(subWord(inW, 3), ctx, line) : sin;
    if (!ofW) return new Set(taint);
    return send(taint, destOf(subWord(ofW, 3), fds.fd1, fds.fd2, ctx), ctx, line);
  }
  if (FILTER.has(name)) return new Set(sin);
  if (READ[name]) {
    const { operands, quiet } = parseArgs(READ[name], args);
    const out = new Set();
    const files = operands.filter((w) => !isStdin(w));
    // 피연산자가 없거나 '-'·/dev/stdin이 있으면 표준 입력도 읽는다(일반 파일과 함께여도).
    if (!files.length || operands.some(isStdin)) union(out, sin);
    for (const w of files) union(out, fileTaint(w, ctx, line));
    return quiet ? new Set() : out;
  }
  // 모르는 명령: 받은 입력과 <(...) 인자를 그대로 내보낼 수 있다고 본다(보수적).
  return union(new Set(sin), procIn());
}

function evalCmd(cmd, streamIn, ctx, line) {
  for (const a of cmd.assigns) assign(ctx, a.name, a.words, line);
  const argBodies = cmd.words.map((w) => wordBody(w, ctx, line));
  // 표준 입력: < 파일·heredoc·<<< 가 있으면 그것, 없으면 파이프 앞 단계(첫 명령이면 null).
  let stdin = streamIn;
  let redirIn = false;
  for (const r of cmd.redirs) {
    const fd = /^(\d*)/.exec(r.op)[1];
    if (fd && fd !== '0') { if (r.target) wordBody(r.target, ctx, line); continue; }
    if (/^\d*<$/.test(r.op) && r.target) { stdin = fileTaint(r.target, ctx, line); redirIn = true; }
    else if (/^\d*<<-?$/.test(r.op)) stdin = r.heredoc && !r.heredoc.quoted ? wordBody(expandText(r.heredoc.body), ctx, line) : new Set();
    else if (r.op === '<<<' && r.target) stdin = wordBody(r.target, ctx, line);
    else if (r.target) wordBody(r.target, ctx, line);
  }
  // 'done < 파일'·'done < <(...)': 반복문 안의 read가 읽는다.
  if (!cmd.words.length) { if (redirIn && stdin.size) union(ctx.loopStdin, stdin); return new Set(); }
  const fds = resolveFds(cmd.redirs, ctx);
  const out = runWords(cmd.words, argBodies, stdin, fds, ctx, line);
  return send(out, fds.fd1, ctx, line);
}

function checkWorkflow(body) {
  const units = yamlScripts(body).flatMap(shellUnits);
  const ctx = { files: new Set(), vars: new Map(), strs: new Map(), dyn: new Set(), loopStdin: new Set(), problems: new Set() };
  const sum = (m) => [...m.values()].reduce((n, s) => n + s.size, 0);
  const size = () => ctx.files.size + sum(ctx.vars) + sum(ctx.strs) + ctx.dyn.size + ctx.loopStdin.size + ctx.problems.size;
  for (let pass = 0; pass < 50; pass++) {
    const before = size();
    for (const u of units) leak(ctx, u.line, evalTokens(u.toks, ctx, u.line, u.heredocs));
    if (size() === before) break;
  }
  return [...ctx.problems]
    .map((p) => { const [n, msg] = p.split('\t'); return { line: Number(n), msg: showName(msg) }; })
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

// ---- 검수 반례(수정 1회차): 공개 경로에 쓰는 순간 기록 ----

test('반례: 공개 경로(요약·표준 오류)에 쓴 뒤 파이프가 이어져도 잡는다', () => {
  assert.deepEqual(check(CURL, 'cat body.html >> "$GITHUB_STEP_SUMMARY" | wc -c'), [body(2)]);
  assert.deepEqual(check(CURL, 'tee "$GITHUB_STEP_SUMMARY" < body.html > /dev/null'), [body(2)]);
  assert.deepEqual(check(CURL, 'tee -a "${GITHUB_STEP_SUMMARY}" < body.html | wc -c'), [body(2)]);
  assert.deepEqual(check(CURL, 'cat body.html >&2 | wc -c'), [body(2)]);
  assert.deepEqual(check(CURL, 'cat body.html 1>&2 2>/dev/null | wc -c'), [body(2)]);
  assert.deepEqual(check(CURL, 'n=$(cat body.html > /dev/stderr)', 'echo "$n"'), [body(2)]);
  assert.deepEqual(check(CURL, 'cp body.html "$GITHUB_STEP_SUMMARY"'), [body(2)]);
  assert.deepEqual(check(CURL, 'cp body.html /dev/stderr'), [body(2)]);
  assert.deepEqual(check(CURL, 'dd if=body.html of=/dev/stderr'), [body(2)]);
  // 짝: 실제로 공개 경로에 닿지 않으면 통과
  assert.deepEqual(check(CURL, 'cat body.html > /dev/stdout | wc -c'), []);
  assert.deepEqual(check(CURL, 'cat body.html 2>/dev/null >&2 | wc -c'), []);
  assert.deepEqual(check(CURL, 'cat body.html 2>&1 > /dev/null'), []);
  assert.deepEqual(check(CURL, 'cat body.html &> /dev/null'), []);
  assert.deepEqual(check(CURL, 'wc -c < body.html >> "$GITHUB_STEP_SUMMARY"'), []);
  assert.deepEqual(check(CURL, 'cp body.html copy.html'), []);
  assert.deepEqual(check(CURL, 'cp body.html copy.html', 'cat copy.html'), [body(3, 'copy.html')]);
});

test('반례: tee가 공개 경로(/dev/stderr 등)에 직접 쓰면 이후 표준 출력 처리와 관계없이 잡는다', () => {
  assert.deepEqual(check(CURL, 'cat body.html | tee /dev/stderr >/dev/null'), [body(2)]);
  assert.deepEqual(check(CURL, 'cat body.html | tee /dev/stderr | wc -c'), [body(2)]);
  assert.deepEqual(check(CURL, 'cat body.html | tee /dev/tty | wc -c'), [body(2)]);
  assert.deepEqual(check(CURL, 'cat body.html | tee -a "$GITHUB_STEP_SUMMARY" > /dev/null'), [body(2)]);
  assert.deepEqual(check(CURL, 'cat body.html | tee /dev/null'), [body(2)]); // tee 자신의 표준 출력
  // 짝
  assert.deepEqual(check(CURL, 'cat body.html | tee copy.txt | wc -c'), []);
  assert.deepEqual(check(CURL, 'cat body.html | tee /dev/stdout | wc -c'), []);
  assert.deepEqual(check(CURL, 'cat body.html | tee /dev/stderr 2>/dev/null >/dev/null'), []);
  assert.deepEqual(check(CURL, 'cat notes.txt | tee /dev/stderr | wc -c'), []);
});

// ---- 변수 참조는 실제로 펼쳐지는 것만 ----

test('반례: 작은따옴표·이스케이프된 $b는 펼쳐지지 않는다', () => {
  const B = 'b=$(cat body.html)';
  assert.deepEqual(check(CURL, B, "echo '$b'"), []);
  assert.deepEqual(check(CURL, B, 'echo "\\$b"'), []);
  assert.deepEqual(check(CURL, B, 'echo \\$b'), []);
  assert.deepEqual(check(CURL, B, 'echo "${#b} bytes"'), []);
  assert.deepEqual(check(CURL, B, "printf '%s\\n' '${b}'"), []);
  // 짝: 실제로 펼쳐지면 위반
  assert.deepEqual(check(CURL, B, 'echo $b'), [body(3)]);
  assert.deepEqual(check(CURL, B, 'echo "${b:0:100}"'), [body(3)]);
  assert.deepEqual(check(CURL, B, `echo 'x'"$b"`), [body(3)]);
  assert.deepEqual(check(CURL, 'export B="$(cat body.html)"', 'echo "$B"'), [body(3)]);
  assert.deepEqual(check(CURL, 'c=$(head -c 100 body.html)', 'd="앞: $c"', 'echo "$d"'), [body(4)]);
});

test('같은 종류: 변수·반복·heredoc·here-string·<(...)·$(< 파일)로 옮긴 본문', () => {
  assert.deepEqual(check(CURL, 'echo "$(< body.html)"'), [body(2)]);
  assert.deepEqual(check(CURL, 'cat <(head body.html)'), [body(2)]);
  assert.deepEqual(check(CURL, 'b=$(cat body.html)', 'cat <<< "$b"'), [body(3)]);
  assert.deepEqual(check(CURL, 'b=$(cat body.html)', 'cat <<EOF', '본문: $b', 'EOF'), [body(3)]);
  assert.deepEqual(check(CURL, 'cat <<EOF', '$(head body.html)', 'EOF'), [body(2)]);
  assert.deepEqual(check(CURL, 'while read -r l; do echo "$l"; done < body.html'), [body(2)]);
  assert.deepEqual(check(CURL, 'cat body.html | while read -r l; do echo "$l"; done'), [body(2)]);
  assert.deepEqual(check(CURL, 'for l in $(cat body.html); do echo "$l"; done'), [body(2)]);
  assert.deepEqual(check(CURL, 'f=body.html', 'cat "$f"'), [body(3)]);
  assert.deepEqual(check('out=body.html', 'curl -s -o "$out" "$u"', 'head body.html'), [body(3)]);
  assert.deepEqual(check(CURL, 'for f in a.txt body.html; do cat "$f"; done'), [body(2)]);
  assert.deepEqual(check(CURL, "bash -c 'cat body.html'"), [body(2)]);
  assert.deepEqual(check(CURL, 'env LC_ALL=C cat body.html'), [body(2)]);
  assert.deepEqual(check(CURL, 'timeout 5 head body.html'), [body(2)]);
  // 짝
  assert.deepEqual(check(CURL, "b=$(cat body.html)", "cat <<'EOF'", '$b', 'EOF'), []);
  assert.deepEqual(check(CURL, 'cat <<EOF', '본문 길이만', 'EOF'), []);
  assert.deepEqual(check(CURL, 'while read -r l; do n=$((n+1)); done < body.html', 'echo "$n"'), []);
  assert.deepEqual(check(CURL, 'f=notes.txt', 'cat "$f"'), []);
  assert.deepEqual(check(CURL, 'for f in a.txt b.txt; do cat "$f"; done'), []);
  assert.deepEqual(check(CURL, "bash -c 'wc -c body.html'"), []);
  assert.deepEqual(check(CURL, 'cat <(wc -c body.html)'), []);
});

// ---- 표준 입력 '-'과 일반 파일을 함께 읽기 ----

test('반례: 표준 입력(-, /dev/stdin)과 일반 파일을 함께 읽으면 양쪽을 본다', () => {
  assert.deepEqual(check(CURL, 'cat body.html | cat - notes.txt'), [body(2)]);
  assert.deepEqual(check(CURL, 'cat body.html | cat notes.txt -'), [body(2)]);
  assert.deepEqual(check(CURL, 'cat - notes.txt < body.html'), [body(2)]);
  assert.deepEqual(check(CURL, 'cat /dev/stdin notes.txt < body.html'), [body(2)]);
  assert.deepEqual(check(CURL, 'head -n 5 - notes.txt < body.html'), [body(2)]);
  assert.deepEqual(check(CURL, "sed -n 1p notes.txt - < body.html"), [body(2)]);
  // 짝: '-'가 없으면 표준 입력을 읽지 않는다
  assert.deepEqual(check(CURL, 'cat body.html | cat notes.txt'), []);
  assert.deepEqual(check(CURL, 'cat notes.txt < body.html'), []);
  assert.deepEqual(check(CURL, 'cat notes.txt | cat - other.txt'), []);
  assert.deepEqual(check(CURL, "sed -n 1p notes.txt < body.html"), []);
});

// ---- ${{ }} 식: 평가 없이 비교하되 리터럴 안 공백은 유지 ----

test('반례: ${{ }} 리터럴 안의 공백은 다른 경로, 리터럴 밖 공백·대소문자는 같은 경로', () => {
  assert.deepEqual(check(`curl -s -o "\${{ 'a  b' }}/body" "$u"`, `cat "\${{ 'a b' }}/body"`), []);
  assert.deepEqual(check(`curl -s -o "\${{ 'a  b' }}/body" "$u"`, `cat "\${{'a  b'}}/body"`), [body(2, "${{ 'a  b' }}/body")]);
  assert.deepEqual(check(`curl -s -o "\${{ 'A' }}/body" "$u"`, `cat "\${{ 'a' }}/body"`), []);
  assert.deepEqual(check('curl -s -o "${{ runner.temp }}/body" "$u"', 'head "${{ RUNNER.temp }}/body"'), [body(2, '${{ runner.temp }}/body')]);
  assert.deepEqual(check(`curl -s -o "\${{ format('{0} }}', x) }}" "$u"`, `cat "\${{ format( '{0} }}' , x ) }}"`), [body(2, "${{ format('{0} }}',x) }}")]);
  // GitHub가 셸보다 먼저 바꾸므로 작은따옴표 안이나 따옴표 없이 써도 같은 경로
  assert.deepEqual(check('curl -s -o "${{ runner.temp }}/body" "$u"', "cat '${{ runner.temp }}/body'"), [body(2, '${{ runner.temp }}/body')]);
  assert.deepEqual(check('curl -s -o "${{ runner.temp }}/body" "$u"', 'cat ${{ runner.temp }}/body'), [body(2, '${{ runner.temp }}/body')]);
});

// ---- YAML: 실행되는 run만, 인라인·중첩·여러 줄·이스케이프 ----

test('반례: 인라인 매핑의 "run":값(콜론 뒤 공백 없음)과 steps: [{run: …}]', () => {
  const steps = (...l) => yaml('jobs:', '  t:', '    steps:', '      - run: curl -s -o body.html "$u"', ...l);
  assert.deepEqual(steps('      - { "run":"cat body.html" }'), ['y.yml:5 응답 본문 출력 (body.html)']);
  assert.deepEqual(steps('      - {"name":"x","run":"cat body.html"}'), ['y.yml:5 응답 본문 출력 (body.html)']);
  assert.deepEqual(steps('      - "run":"cat body.html"'), ['y.yml:5 응답 본문 출력 (body.html)']);
  assert.deepEqual(yaml('jobs:', '  t:', '    steps: [{run: curl -s -o body.html x}, {run: "cat body.html"}]'), ['y.yml:3 응답 본문 출력 (body.html)']);
  assert.deepEqual(
    yaml('jobs: {t: {steps: [', '  {run: "curl -s -o body.html x"},', '  { name: a,', '    run: cat body.html },', ']}}'),
    ['y.yml:4 응답 본문 출력 (body.html)'],
  );
  // 값이 다음 줄에 오는 run
  assert.deepEqual(steps('      - run:', '          cat body.html'), ['y.yml:6 응답 본문 출력 (body.html)']);
  // 짝
  assert.deepEqual(steps('      - { "run":"wc -c body.html" }'), []);
  assert.deepEqual(yaml('jobs:', '  t:', '    steps: [{run: curl -s -o body.html x}, {run: "rm -f body.html"}]'), []);
});

test('반례: name·env·with 같은 표시용 값은 셸이 아니다(run만 실행)', () => {
  const steps = (...l) => yaml('jobs:', '  t:', '    steps:', '      - run: curl -s -o body.html "$u"', ...l);
  assert.deepEqual(steps('      - {name: cat body.html, run: wc -c body.html}'), []);
  assert.deepEqual(steps('      - name: cat body.html', '        run: wc -c body.html'), []);
  assert.deepEqual(steps('      - name: x', '        env: { X: cat body.html }', '        run: wc -c body.html'), []);
  assert.deepEqual(steps('      - uses: actions/github-script@v7', '        with:', '          script: |', '            cat body.html', '            run: cat body.html'), []);
  assert.deepEqual(steps('      - name: |', '          cat body.html'), []);
  // 짝: 같은 글자가 run이면 위반
  assert.deepEqual(steps('      - {name: wc -c body.html, run: cat body.html}'), ['y.yml:5 응답 본문 출력 (body.html)']);
  assert.deepEqual(steps('      - name: wc', '        run: cat body.html'), ['y.yml:6 응답 본문 출력 (body.html)']);
});

test('반례: 따옴표 run의 \\n·접힌 빈 줄은 명령 구분이다', () => {
  const steps = (...l) => yaml('jobs:', '  t:', '    steps:', '      - run: curl -s -o body.html "$u"', ...l);
  assert.deepEqual(steps('      - run: "echo ok\\ncat body.html"'), ['y.yml:5 응답 본문 출력 (body.html)']);
  assert.deepEqual(steps('      - run: "echo ok\\nhead body.html"'), ['y.yml:5 응답 본문 출력 (body.html)']);
  assert.deepEqual(steps('      - {run: "echo ok\\ncat body.html"}'), ['y.yml:5 응답 본문 출력 (body.html)']);
  assert.deepEqual(steps('      - run: "echo ok', '', '          cat body.html"'), ['y.yml:5 응답 본문 출력 (body.html)']);
  assert.deepEqual(steps('      - run: >', '          echo ok', '', '          cat body.html'), ['y.yml:8 응답 본문 출력 (body.html)']);
  // 짝: 작은따옴표 YAML의 \n은 글자 그대로, 한 번 줄바꿈은 공백으로 접힌다(echo의 인자)
  assert.deepEqual(steps("      - run: 'echo ok\\ncat body.html'"), []);
  assert.deepEqual(steps('      - run: "echo ok', '          cat body.html"'), []);
  assert.deepEqual(steps('      - run: echo ok', '          cat body.html'), []);
  assert.deepEqual(steps('      - run: >', '          echo ok', '          cat body.html'), []);
});

// ---- 실제 워크플로 ----

test('실제 .github/workflows: 결과가 PENDING_PM_PR과 정확히 같다', () => {
  const dir = '.github/workflows';
  const files = readdirSync(dir).filter((f) => /\.ya?ml$/.test(f)).sort();
  assert.ok(files.includes('deploy-cf.yml'));
  const workflows = Object.fromEntries(files.map((f) => [f, readFileSync(join(dir, f), 'utf8')]));
  assert.deepEqual(publicLogProblems(workflows), PENDING_PM_PR);
});
