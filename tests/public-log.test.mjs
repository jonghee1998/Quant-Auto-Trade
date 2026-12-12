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
// 1) YAML: 실행되는 'run' 값만 셸 스크립트로 꺼낸다. 부모 경로를 따라 'steps' 시퀀스 항목(또는 맨 위 '- run:' 조각)의 run만 실행으로 보고,
//    env·with·matrix 아래 run 키와 name 같은 표시용 값은 셸이 아니다. 원래 줄 번호를 붙인다.
//    블록(|·>, 접기 규칙 포함 — 표시자가 다음 줄에 와도)·따옴표 값(\n 같은 이스케이프·줄 접기)·여러 줄 일반 값·따옴표 키('"run":값')·
//    인라인 매핑/시퀀스('- { run: … }'·'steps: [{run: …}]', 중첩·여러 줄)를 읽고, 'jobs: # test'처럼 값이 주석뿐인 키 아래도 계속 본다.
//    값 앞의 앵커·태그('run: &smoke |'·'!!str')는 건너뛰고, 별칭('run: *smoke')은 앵커 값의 줄로 본다.
//    인라인 값의 줄 번호는 키가 아니라 값이 시작하는 줄('{run:' 다음 줄의 값 → 그 줄)이다.
// 2) 셸 글자: run 본문 전체를 한 번에 읽어 따옴표·이스케이프·주석(# 이후, 주석 속 \ 포함)을 먼저 가른 뒤
//    줄 잇기(\ + 줄바꿈)와 줄 끝 | |& && || (다음 빈 줄·주석 줄 건너뜀)를 처리한다. heredoc 본문은 그 명령의 입력이다.
//    줄 번호는 파이프라인 첫 낱말이 든 줄 — 그 줄이 \ 로 앞줄에 이어진 줄이면 이어지기 시작한 원래 줄이다. ${{ }} 식은 평가하지 않고, 문자열 리터럴('…') 밖의 공백·대소문자만 맞춘 글자 그대로를 한 낱말 조각으로 둔다.
// 3) 셸 구조: $(...)·`...`·<(...)·변수 참조(실제로 펼쳐지는 것만)를 읽어
//    ; && || | 줄바꿈과 if/then/for/do 같은 예약어로 명령을 나누고, 리다이렉트(< > >> >& <<< <<)를 따로 둔다.
//    ( … )·{ …; } 그룹과 if…fi·while/until/for…done·case…esac 복합 명령은 끊지 않고 한 명령으로 두어 바깥 리다이렉트·양쪽 파이프와 잇는다.
//    |&는 명령 자신의 리다이렉트 뒤에 표준 오류도 파이프로 보낸다. 그룹 안쪽 파이프와 바깥 출력(stream)은 서로 다른 곳이다.
//    명령이 둘 이상인 파이프라인의 각 명령은 하위 셸이라 그 안의 대입은 밖에 남지 않는다. b+=값은 이전 값에 붙인다.
// 4) 평가: curl -o/--output 파일(/dev/null 제외)을 응답 파일로 모은다(워크플로 전체, 줄 순서 무관 — 고정점).
//    변수는 run마다 비우고 명령 순서대로 그 시점 값으로 본다(확정 대입은 교체, if·반복·&& 뒤 대입은 더함, 하위 셸 대입은 밖에 안 남음).
//    명령마다 옵션값(head -n 5의 5)·스크립트(sed·awk·grep의 첫 인자, -e/-f 값)를 입력 파일과 구분하고, 표준 입력('-'·/dev/stdin)도 함께 따라
//    응답 내용이 로그(표준 출력·표준 오류·$GITHUB_STEP_SUMMARY)에 닿으면 위반이다. 공개 경로에 쓰는 순간(> 리다이렉트·tee·cp) 바로 기록한다.
//    wc·rm 같은 조용한 명령, sed -i 같은 제자리 편집, sort -o·uniq 입력 출력처럼 파일로 내는 결과,
//    > /dev/null·> 파일로 보낸 출력은 로그에 닿지 않는다(> 파일·출력 파일은 그 파일이 응답 파일이 됨).
const OLD_EMPTY_WORDING = '예시 ' + '값';
const MSG_BODY = '응답 본문 출력';
const MSG_OLD = '옛 빈 데이터 문구';

// 명령별 인자 규칙. short/long: 값을 하나 받는 옵션. script: 스크립트를 주는 옵션(있으면 첫 인자가 스크립트가 아님).
// scriptFirst: 첫 인자가 스크립트(파일 아님). quiet: 내용 없이 결과만 내는 옵션.
// inplace·inplaceArg: 제자리 편집(표준 출력 없음). out: 출력 파일 옵션. outOperand: 두 번째 피연산자가 출력 파일.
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
  xxd: { short: 'cglso', outOperand: true },
  od: { short: 'AjNStw' },
  sort: { short: 'ktoST', long: ['--key', '--field-separator', '--output', '--buffer-size', '--temporary-directory'], out: { short: 'o', long: ['--output'] } },
  uniq: { short: 'fsw', outOperand: true },
  cut: { short: 'bcdf' },
  fold: { short: 'w' },
  fmt: { short: 'w' },
  rev: {},
  paste: { short: 'd' },
  sed: {
    short: 'efl',
    long: ['--expression', '--file', '--line-length'],
    script: { short: 'ef', long: ['--expression', '--file'] },
    scriptFirst: true,
    inplace: { short: 'i', long: ['--in-place'] },
  },
  awk: {
    short: 'fvFi',
    long: ['--file', '--assign', '--field-separator', '--include'],
    script: { short: 'f', long: ['--file'] },
    scriptFirst: true,
    inplaceArg: { short: 'i', long: ['--include'] },
  },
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

// 노드 속성(앵커 &a·태그 !t·!!str): 값 앞에 올 수 있다(일반 값은 &·!·*로 시작할 수 없다). 마지막 앵커 이름과 건너뛸 길이.
function nodeProps(s) {
  let k = 0;
  let anchor = null;
  for (;;) {
    const m = /^(?:&([^\s,[\]{}]+)|![^\s,[\]{}]*)(?=[\s,[\]{}]|$)/.exec(s.slice(k));
    if (!m) break;
    if (m[1]) anchor = m[1];
    k += m[0].length;
    while (s[k] === ' ' || s[k] === '\t') k++;
  }
  return { anchor, len: k };
}
const aliasOf = (s) => /^\*([^\s,[\]{}]+)\s*(?:#.*)?$/.exec(s)?.[1] ?? null;

function keyMatch(rest) {
  const m = /^"((?:[^"\\]|\\.)*)"[ \t]*:/.exec(rest) || /^'((?:[^']|'')*)'[ \t]*:/.exec(rest) || /^([A-Za-z_][\w.-]*)[ \t]*:(?=\s|$)/.exec(rest);
  return m ? { key: m[1], len: m[0].length } : null;
}

// YAML 경로: 키 이름(문자열)과 시퀀스 항목(ITEM)의 목록.
// 실행되는 run = 'steps' 시퀀스 항목(또는 맨 위 시퀀스 항목 — '- run: …' 조각) 매핑의 run. env·with·matrix 아래 run은 데이터다.
const ITEM = Symbol('item');
function isStepRun(path) {
  const n = path.length;
  return n >= 1 && path[n - 1] === ITEM && (n === 1 || path[n - 2] === 'steps');
}

// 인라인(flow) 컬렉션 파서. onPair(key, 값|null, 키 위치, 그 매핑의 경로)
function flowWs(p) {
  for (;;) {
    while (p.k < p.s.length && /\s/.test(p.s[p.k])) p.k++;
    if (p.s[p.k] === '#' && (p.k === 0 || /\s/.test(p.s[p.k - 1]))) { while (p.k < p.s.length && p.s[p.k] !== '\n') p.k++; continue; }
    return;
  }
}
function flowNode(p, onPair, path) {
  flowWs(p);
  const props = nodeProps(p.s.slice(p.k));
  if (props.len) { p.k += props.len; flowWs(p); }
  p.vstart = p.k; // 값(속성 뒤)이 시작하는 위치 — 줄 번호용
  const c = p.s[p.k];
  if (c === '{' || c === '[') { p.k++; flowEntries(p, c === '{' ? '}' : ']', onPair, path); return null; }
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
function flowEntries(p, close, onPair, path) {
  // 매핑({)의 쌍은 그 매핑 경로에, 시퀀스([)의 항목(한 쌍짜리 매핑 포함)은 경로 + ITEM에 있다.
  const at = close === ']' ? [...path, ITEM] : path;
  for (;;) {
    flowWs(p);
    if (p.k >= p.s.length) return;
    const c = p.s[p.k];
    if (c === close) { p.k++; return; }
    if (c === ',' || c === '}' || c === ']') { p.k++; continue; }
    const off = p.k;
    const key = flowNode(p, onPair, at);
    flowWs(p);
    if (p.s[p.k] === ':') {
      p.k++;
      flowWs(p);
      // 줄 번호는 키가 아니라 공백·줄바꿈·주석·속성을 건너뛴 값의 시작 위치로 본다({run:\n  head body → 값의 줄).
      let val = '';
      let voff = off;
      if (p.k < p.s.length && !',}]'.includes(p.s[p.k])) { val = flowNode(p, onPair, [...at, key]); voff = p.vstart; }
      if (typeof key === 'string') onPair(key, val, voff, at);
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

  const flowAt = (i, col, path) => {
    let src = phys[i].slice(col);
    const starts = [0];
    let j = i;
    while (!flowClosed(src) && j + 1 < phys.length) { src += '\n'; starts.push(src.length); src += phys[++j]; }
    const lineAt = (off) => { let k = 0; while (k + 1 < starts.length && starts[k + 1] <= off) k++; return i + 1 + k; };
    flowNode({ s: src, k: 0 }, (key, val, voff, at) => {
      if (key === 'run' && typeof val === 'string' && isStepRun(at)) scripts.push(textLines(val, lineAt(voff)));
    }, path);
    return j + 1;
  };

  // 값 줄 목록을 받는 곳: 실행되는 run이면 검사 대상, 앵커가 붙었으면 별칭(*이름)이 다시 쓸 수 있게 둔다.
  const anchors = new Map();
  const sinkFor = (isRun, anchor) => (isRun || anchor ? (lines) => {
    if (isRun) scripts.push(lines);
    if (anchor) anchors.set(anchor, lines);
  } : null);

  const blockAt = (i, keyCol, header, sink) => {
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
    if (!sink) return j;
    if (!folded) { sink(lines); return j; }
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
    sink(out);
    return j;
  };

  const scalarAt = (i, off, keyCol, sink) => {
    const first = phys[i].slice(off);
    const q = first[0];
    if (q === '"' || q === "'") {
      let raw = first.slice(1);
      let j = i;
      let e = closeQuote(raw, q);
      while (e < 0 && j + 1 < phys.length) { raw += `\n${phys[++j]}`; e = closeQuote(raw, q); }
      if (sink) sink(textLines(decodeQuoted(e < 0 ? raw : raw.slice(0, e), q), i + 1));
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
    if (sink) sink(textLines(text, i + 1));
    return j + 1;
  };

  // 블록 구조의 부모 경로: { col, el: 키 이름 | ITEM }. 같은 열의 '- '는 그 위 키의 시퀀스(steps:\n- run)일 수 있다.
  const stack = [];
  let i = 0;
  while (i < phys.length) {
    const raw = phys[i];
    const t = raw.trim();
    if (!t || t.startsWith('#')) { i++; continue; }
    let col = indentOf(raw);
    let rest = raw.slice(col);
    const dash = /^-(?:[ \t]|$)/.test(rest);
    while (stack.length) {
      const top = stack.at(-1);
      if (top.col > col || (top.col === col && !(dash && top.el !== ITEM))) stack.pop();
      else break;
    }
    for (let m; (m = /^-(?:[ \t]+|$)/.exec(rest)) && rest; ) { stack.push({ col, el: ITEM }); col += m[0].length; rest = rest.slice(m[0].length); }
    if (!rest) { i++; continue; }
    const path = stack.map((e) => e.el);
    if (rest[0] === '{' || rest[0] === '[') { i = flowAt(i, col, path); continue; }
    const km = keyMatch(rest);
    if (!km) { i++; continue; }
    const isRun = km.key === 'run' && isStepRun(path);
    stack.push({ col, el: km.key });
    const vcol = col + km.len;
    const v = raw.slice(vcol);
    // 값 앞의 앵커·태그(run: &smoke |, run: !!str …)는 건너뛰고 그 뒤를 값으로 본다.
    const props = nodeProps(v.trimStart());
    const off = vcol + (v.length - v.trimStart().length) + props.len;
    const vt = raw.slice(off).trim();
    const alias = aliasOf(vt);
    if (alias) { if (isRun && anchors.has(alias)) scripts.push(anchors.get(alias)); i++; continue; }
    if (!vt || vt.startsWith('#')) {
      // 값이 다음 줄(더 들여 씀)에 오는 블록(| > |- >-)·일반·따옴표 값. 키·시퀀스·인라인 컬렉션이면 아래 줄에서 계속 본다.
      let j = i + 1;
      while (j < phys.length && (!phys[j].trim() || phys[j].trim().startsWith('#'))) j++;
      if (j < phys.length && indentOf(phys[j]) > col) {
        const rp = nodeProps(phys[j].trimStart());
        const roff = indentOf(phys[j]) + rp.len;
        const r = phys[j].slice(roff).trim();
        const sink = sinkFor(isRun, rp.anchor ?? props.anchor);
        const ra = aliasOf(r);
        if (ra) { if (isRun && anchors.has(ra)) scripts.push(anchors.get(ra)); i = j + 1; continue; }
        if (r[0] === '|' || r[0] === '>') { i = blockAt(j, col, r, sink); continue; }
        if (r && !/^-(?:\s|$)/.test(r) && !keyMatch(r) && r[0] !== '{' && r[0] !== '[') {
          i = scalarAt(j, roff, col, sink);
          continue;
        }
      }
      i++;
      continue;
    }
    const sink = sinkFor(isRun, props.anchor);
    if (/^[|>]/.test(vt)) i = blockAt(i, col, vt, sink);
    else if (vt[0] === '{' || vt[0] === '[') i = flowAt(i, off, [...path, km.key]);
    else i = scalarAt(i, off, col, sink);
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

// 줄 끝에 오면 명령이 다음 줄로 이어지는 연산자(사이의 빈 줄·주석 줄도 건너뜀).
const CONTINUES = new Set(['|', '|&', '&&', '||']);

// heredoc 본문: i(다음 줄 첫 글자)부터 구분자 줄까지 읽고, 구분자 줄 다음 위치를 돌려준다.
function readHeredoc(s, i, h) {
  const body = [];
  while (i < s.length) {
    const nl = s.indexOf('\n', i);
    let l = s.slice(i, nl < 0 ? s.length : nl);
    i = nl < 0 ? s.length : nl + 1;
    if (h.strip) l = l.replace(/^\t+/, '');
    if (l.trimEnd() === h.delim) break;
    body.push(l);
  }
  h.op.heredoc = { body: body.join('\n'), quoted: h.quoted };
  return i;
}

// 스크립트 전체를 한 번에 읽는다: 따옴표·이스케이프·주석을 먼저 가르고 나서 줄 잇기(\)·줄 끝 연산자를 처리한다.
// 주석 속 백슬래시는 줄 잇기가 아니다. 낱말·연산자에는 시작 위치 p를 붙인다.
// toks.joins: 줄 잇기(\ + 줄바꿈)로 사라진 줄바꿈의 위치 — 그 다음 줄은 앞줄과 한 줄(줄 번호는 이어지기 시작한 줄).
function tokenize(s) {
  const toks = [];
  const joins = new Set();
  toks.joins = joins;
  const pending = []; // 구분자를 읽었지만 본문을 아직 못 읽은 heredoc
  let i = 0;
  while (i < s.length) {
    const c = s[i];
    if (c === '\n') {
      // 따옴표 밖 줄바꿈은 명령 구분. 단 | && || 로 끝난 줄은 다음 줄로 이어진다.
      const last = toks.at(-1);
      if (!(last && last.t === 'op' && CONTINUES.has(last.v))) toks.push({ t: 'op', v: ';', p: i });
      i++;
      while (pending.length) i = readHeredoc(s, i, pending.shift());
      continue;
    }
    if (c === ' ' || c === '\t' || c === '\r') { i++; continue; }
    if (c === '\\' && s[i + 1] === '\n') { joins.add(i + 1); i += 2; continue; } // 낱말 사이의 줄 잇기
    if (c === '#') { while (i < s.length && s[i] !== '\n') i++; continue; } // 낱말 첫 글자의 # 부터는 주석
    if ((c === '<' || c === '>') && s[i + 1] === '(') {
      const e = matchParen(s, i + 1);
      const w = newWord();
      w.p = i;
      w.subs.push(s.slice(i + 2, e - 1));
      w.v = SUB;
      w.proc = c;
      toks.push(w);
      i = e;
      continue;
    }
    const op = OP.exec(s.slice(i));
    if (op) { toks.push({ t: 'op', v: op[0], p: i }); i += op[0].length; continue; }
    const w = newWord();
    w.p = i;
    while (i < s.length) {
      const ch = s[i];
      if (ch === '\\') {
        if (s[i + 1] === '\n') { joins.add(i + 1); i += 2; continue; } // 낱말 안의 줄 잇기
        w.quoted = true;
        w.v += s[i + 1] ?? '';
        i += 2;
        continue;
      }
      if (ch === "'") { w.quoted = true; const j = s.indexOf("'", i + 1); const e = j < 0 ? s.length : j; w.v += s.slice(i + 1, e); i = e + 1; continue; }
      if (ch === '"') {
        w.quoted = true;
        i++;
        while (i < s.length && s[i] !== '"') {
          const d = s[i];
          if (d === '\\' && '$`"\\\n'.includes(s[i + 1])) { if (s[i + 1] !== '\n') w.v += s[i + 1]; else joins.add(i + 1); i += 2; continue; }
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
    const prev = toks.at(-1);
    if (prev && prev.t === 'op' && /^\d*<<-?$/.test(prev.v)) pending.push({ op: prev, delim: w.v, quoted: w.quoted, strip: prev.v.endsWith('-') });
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

// 결과: 파이프라인 목록. 파이프라인 = 명령 목록(+ p: 첫 낱말 위치), 명령 = { words, assigns, redirs, cond, errPipe }.
// cond: if/while/until/for/case 안이거나 && || 뒤라서 실행이 확정되지 않은 명령(그 대입은 이전 값을 덮어쓰지 않는다).
// errPipe: 뒤가 |& — 명령 자신의 리다이렉트를 다 적용한 뒤 표준 오류도 파이프로 보낸다(2>&1이 맨 끝).
// assigns: { name, words, append } — append는 b+=값(이전 값 뒤에 붙임).
// 그룹 ( … )·{ …; }과 복합 명령 if…fi·while/until/for/select…done·case…esac는 끊지 않고 한 명령
// { group: '(' | '{' | 'if' | 'while' | …, body: 파이프라인 목록, redirs }으로 둔다 —
// 바깥 리다이렉트는 그룹 전체에, 양쪽 파이프는 그룹의 표준 입력·출력에 이어진다.
const COMPOUND = { if: 'fi', while: 'done', until: 'done', for: 'done', select: 'done', case: 'esac' };
const LOOPS = new Set(['while', 'until', 'for', 'select']);
function parse(tokens) {
  let pipes = [];
  const newCmd = () => ({ words: [], assigns: [], redirs: [], cond: false });
  let pipe = [];
  let cmd = newCmd();
  let mode = null; // null | 'case' | { name, words } (for/select)
  let depth = 0;
  let andor = false;
  let start = -1;
  const frames = []; // 열린 그룹마다 바깥 상태
  const mark = (t) => { if (start < 0 && t.p !== undefined) start = t.p; };
  const endCmd = () => {
    if (cmd.group || cmd.words.length || cmd.assigns.length || cmd.redirs.length) { cmd.cond = depth > 0 || andor; pipe.push(cmd); }
    cmd = newCmd();
  };
  const openGroup = (kind, t) => {
    mark(t);
    frames.push({ kind, pipes, pipe, andor, start });
    pipes = [];
    pipe = [];
    cmd = newCmd();
    andor = false;
    start = -1;
  };
  const closeGroup = () => {
    endPipe();
    const f = frames.pop();
    const group = { ...newCmd(), group: f.kind, body: pipes };
    ({ pipes, pipe, andor, start } = f);
    cmd = group;
  };
  const atCommand = () => !mode && !cmd.group && !cmd.words.length && !cmd.assigns.length;
  const endPipe = () => {
    endCmd();
    if (pipe.length) { pipe.p = start; pipes.push(pipe); }
    pipe = [];
    if (mode && mode !== 'case' && mode.name) {
      const loopVar = [{ words: [], redirs: [], assigns: [{ name: mode.name, words: mode.words }], cond: true }];
      loopVar.p = start;
      pipes.push(loopVar);
    }
    mode = null;
    start = -1;
  };
  for (let k = 0; k < tokens.length; k++) {
    const t = tokens[k];
    if (t.t === 'op') {
      if (t.v === '|' || t.v === '|&') { if (t.v === '|&') cmd.errPipe = true; endCmd(); continue; }
      if (/[<>]/.test(t.v)) {
        const target = tokens[k + 1]?.t === 'w' ? tokens[++k] : null;
        const r = { op: t.v, target };
        if (/^\d*<<-?$/.test(t.v)) r.heredoc = t.heredoc;
        if (!mode) { mark(t); cmd.redirs.push(r); }
        continue;
      }
      if (t.v === '(' && atCommand() && tokens[k + 1]?.v !== ')') { openGroup('(', t); continue; }
      if (t.v === ')' && frames.at(-1)?.kind === '(') { closeGroup(); continue; }
      endPipe();
      andor = t.v === '&&' || t.v === '||';
      if (t.v === ';;' && frames.at(-1)?.kind === 'case') mode = 'case'; // 다음 패턴(…)까지 건너뜀
      continue;
    }
    if (mode === 'case' && !t.quoted && t.v === 'esac' && frames.at(-1)?.kind === 'case') { depth = Math.max(0, depth - 1); closeGroup(); continue; }
    if (mode === 'case') continue;
    if (mode) {
      if (!mode.name) mode.name = t.v;
      else if (t.v === 'in' && !mode.inSeen) mode.inSeen = true;
      else mode.words.push(t);
      continue;
    }
    if (!t.quoted && t.v === '{' && atCommand()) { openGroup('{', t); continue; }
    if (!t.quoted && t.v === '}' && !cmd.words.length && frames.at(-1)?.kind === '{') { closeGroup(); continue; }
    if (!cmd.words.length) {
      const a = /^([A-Za-z_]\w*)(\+?)=/.exec(t.v);
      if (a) { mark(t); cmd.assigns.push({ name: a[1], words: [subWord(t, a[0].length)], append: !!a[2] }); continue; }
      if (!t.quoted) {
        if (COMPOUND[t.v] && atCommand()) {
          openGroup(t.v, t);
          depth++;
          if (t.v === 'for' || t.v === 'select') { mark(t); mode = { name: '', words: [] }; }
          else if (t.v === 'case') mode = 'case';
          continue;
        }
        if (atCommand() && COMPOUND[frames.at(-1)?.kind] === t.v) { depth = Math.max(0, depth - 1); closeGroup(); continue; }
        if (KEYWORDS.has(t.v)) continue;
      }
    }
    mark(t);
    cmd.words.push(t);
  }
  while (frames.length) closeGroup(); // 닫히지 않은 그룹은 끝에서 닫는다
  endPipe();
  return pipes;
}

// 셸 스크립트(줄 목록) → 파이프라인 목록. 파이프라인마다 첫 낱말의 원래 줄 번호(line)를 붙인다.
function shellPipes(lines) {
  const starts = [];
  let text = '';
  lines.forEach((l, k) => { if (k) text += '\n'; starts.push(text.length); text += replaceExprs(l.text); });
  const toks = tokenize(text);
  // 줄 잇기(\)로 앞줄에 붙은 줄은 이어지기 시작한 줄로 거슬러 간다(then \ 다음 줄 명령 → then 줄).
  const lineOf = (p) => {
    let k = 0;
    while (k + 1 < starts.length && starts[k + 1] <= p) k++;
    while (k > 0 && toks.joins.has(starts[k] - 1)) k--;
    return lines[k]?.line ?? 0;
  };
  const pipes = parse(toks);
  const setLines = (list) => {
    for (const pipe of list) {
      pipe.line = lineOf(Math.max(0, pipe.p));
      for (const c of pipe) if (c.group) setLines(c.body);
    }
  };
  setLines(pipes);
  return pipes;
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

// 표준 입력 통로(chan): 같은 통로를 물려받은 명령들(그룹 안의 차례·명령 치환·bash -c·eval·하위 셸)이 차례로 읽는다.
// taint: 통로에 실린 응답 내용, done: 앞 명령이 끝까지 읽어 남은 것이 없음. 하위 셸도 같은 통로를 쓴다(파일 서술자 공유).
// 끝까지 읽는 명령(cat·wc·tee·sort …)이 확정 실행될 때만 비운다. head·read·sed·grep처럼 일부만 읽을 수 있는 명령,
// 조건부 실행(if·&&·반복 안), 모르는 명령은 남은 입력을 그대로 둔다(뒤 명령이 읽을 수 있다고 본다).
const chanOf = (taint) => ({ taint: new Set(taint ?? []), done: false });
const peek = (chan) => (chan && !chan.done ? chan.taint : new Set());
function drain(chan, cond) { if (chan && !cond) chan.done = true; }

// chan: 파이프 첫 명령이 물려받은 표준 입력(null = 입력 없음). 뒤 명령은 앞 명령의 출력을 새 통로로 받는다.
// 마지막 명령의 표준 출력은 ctx.fd1(맨 위는 로그, 명령 치환은 stream, 그룹 안은 그룹의 출력 대상)을 따른다.
// 명령이 둘 이상인 파이프라인의 각 명령은 하위 셸에서 돈다(bash 기본값, lastpipe 꺼짐) — 그 안의 대입은 밖에 남지 않는다.
function evalPipe(pipe, ctx, line, chan = null) {
  let stream = new Set();
  pipe.forEach((cmd, k) => {
    const input = k === 0 ? chan : chanOf(stream);
    const run = () => evalCmd(cmd, input, ctx, line, k === pipe.length - 1);
    stream = pipe.length > 1 ? subshell(ctx, run) : run();
  });
  return stream;
}

function evalTokens(toks, ctx, line, chan = null) {
  const out = new Set();
  for (const pipe of parse(toks)) union(out, evalPipe(pipe, ctx, line, chan));
  return out;
}

const evalText = (text, ctx, line, chan = null) => evalTokens(tokenize(text), ctx, line, chan);

const STREAM = [{ k: 'stream' }];
// 안쪽 명령들의 기본 표준 출력(fd1)·표준 오류(fd2) 대상을 잠시 바꾼다.
function withFds(ctx, fd1, fd2, fn) {
  const saved = [ctx.fd1, ctx.fd2];
  ctx.fd1 = fd1;
  ctx.fd2 = fd2;
  try { return fn(); } finally { [ctx.fd1, ctx.fd2] = saved; }
}

// 안쪽 명령들(그룹·bash -c·eval)을 바깥 출력 대상(fds)으로 돌린다. 바깥의 stream(다음 파이프 단계·명령 치환)은
// 안쪽 파이프의 stream과 다른 것이므로 따로 모으는 곳(sink)으로 바꿔 두고, 거기 모인 것을 돌려준다.
// (예: '{ cat body >&2 | wc -c; } 2>&1' — 안쪽 cat의 표준 오류는 안쪽 wc가 아니라 바깥 출력으로 간다.)
function nested(ctx, fds, fn) {
  const sink = new Set();
  const to = (ds) => ds.map((d) => (d.k === 'stream' ? { k: 'sink', set: sink } : d.k === 'proc' ? { ...d, fd1: to(d.fd1), fd2: to(d.fd2) } : d));
  return withFds(ctx, to(fds.fd1), to(fds.fd2), () => union(sink, fn()));
}

// 그룹 ( … )·{ …; }·if·반복·case: 안의 파이프라인들은 그룹의 표준 입력 통로 하나를 차례로 읽고(앞 명령이 다 읽으면 뒤는 빈 입력),
// 출력은 그룹에 붙은 리다이렉트(fds)를 따른다.
// stream 쪽으로 간 것만 돌려준다(바깥 파이프의 다음 명령). ( )는 하위 셸이라 대입이 밖에 남지 않는다.
// 반복문 본문은 두 번 본다(뒤쪽 대입이 다음 반복의 앞 명령에 닿는다).
function evalGroup(cmd, chan, fds, ctx, line) {
  const run = () => nested(ctx, fds, () => {
    const saved = ctx.forceCond;
    ctx.forceCond = saved || !!cmd.cond;
    try {
      const out = new Set();
      for (let n = LOOPS.has(cmd.group) ? 2 : 1; n > 0; n--) {
        for (const ip of cmd.body) union(out, evalPipe(ip, ctx, ip.line ?? line, chan));
      }
      return out;
    } finally { ctx.forceCond = saved; }
  });
  return cmd.group === '(' ? subshell(ctx, run) : run();
}

// 하위 셸($(...)·bash -c): 안에서 바꾼 변수는 밖으로 나오지 않는다. (변수 값 Set은 바꾸지 않고 새로 만들어 넣으므로 얕은 복사로 충분)
function subshell(ctx, fn) {
  const saved = [ctx.vars, ctx.strs, ctx.dyn];
  ctx.vars = new Map(saved[0]);
  ctx.strs = new Map(saved[1]);
  ctx.dyn = new Set(saved[2]);
  try { return fn(); } finally { [ctx.vars, ctx.strs, ctx.dyn] = saved; }
}

// 명령 치환·<(...) 본문의 출력. 안의 명령은 바깥 셸의 표준 입력 통로(chan)를 물려받는다.
function subBody(inner, ctx, line, chan) {
  const text = /^\s*<(?![<(])/.test(inner) ? `cat ${inner}` : inner;
  return subshell(ctx, () => withFds(ctx, STREAM, ctx.fd2, () => evalText(text, ctx, line, chan)));
}

// 낱말을 펼친 값에 실린 응답 파일(명령 치환 출력 + 실제로 펼쳐지는 변수).
// <(...)·>(...)는 값이 경로(/dev/fd/N)라 여기서는 없다 — <(...)는 procBody, >(...)는 출력 대상(send)에서 본다.
function wordBody(w, ctx, line, chan = null) {
  const out = new Set();
  if (w.proc) return out;
  for (const inner of w.subs) union(out, subBody(inner, ctx, line, chan));
  for (const r of w.refs) union(out, ctx.vars.get(r.name));
  return out;
}

// <(...) 안 명령의 출력(그 경로를 읽는 명령이 받는 내용).
function procBody(w, ctx, line, chan = null) {
  const out = new Set();
  for (const inner of w.subs) union(out, subBody(inner, ctx, line, chan));
  return out;
}

// 파일 인자를 읽었을 때 실리는 응답 파일. 명령 낱말의 <(...)는 그 명령에서 한 번만 평가해 둔 것(ctx.pb)을 쓴다.
function fileTaint(w, ctx, line, chan = null) {
  if (w.proc === '<') return ctx.pb?.has(w) ? ctx.pb.get(w) : procBody(w, ctx, line, chan);
  if (w.proc) return new Set();
  return new Set(wordPaths(w, ctx).filter((f) => ctx.files.has(f)));
}

// 변수 값을 그 명령 시점에 정한다. 확정 대입은 이전 경로·본문 정보를 바꾸고, 조건부(cond) 대입은 이전 값에 더한다.
// taint: 값에 실린 응답 내용, strs: 글자 그대로의 경로 후보, dyn: 값을 다 모름(명령 치환·read).
function setVar(ctx, name, taint, strs, dyn, cond) {
  if (cond) {
    taint = union(new Set(ctx.vars.get(name)), taint);
    strs = union(new Set(ctx.strs.get(name)), strs);
    dyn = dyn || ctx.dyn.has(name);
  }
  if (strs.size > 8) dyn = true;
  ctx.vars.set(name, taint);
  ctx.strs.set(name, strs);
  if (dyn) ctx.dyn.add(name);
  else ctx.dyn.delete(name);
}

// append(b+=값): 이전 값 뒤에 붙인다 — 이전 본문 정보는 남고, 경로 후보는 이전 값 × 붙인 값.
// pre: 이미 펼쳐 둔 값의 본문 정보(같은 명령 치환을 두 번 돌려 표준 입력을 두 번 읽지 않도록).
function assign(ctx, name, words, line, cond, append = false, chan = null, pre = null) {
  const taint = new Set(pre ?? []);
  if (!pre) for (const w of words) union(taint, wordBody(w, ctx, line, chan));
  let dyn = words.some((w) => w.subs.length || w.proc);
  let strs = new Set();
  if (!dyn) for (const w of words) for (const p of wordPaths(w, ctx)) strs.add(p);
  if (append) {
    union(taint, ctx.vars.get(name));
    const old = ctx.strs.get(name) ?? (ctx.dyn.has(name) ? new Set() : new Set(['']));
    strs = new Set([...old].flatMap((o) => [...strs].map((s) => normPath(o + s))));
    dyn = dyn || ctx.dyn.has(name);
  }
  setVar(ctx, name, taint, strs, dyn, cond);
}

// 출력 대상: stream(표준 출력 = 파이프·명령 치환·로그로 이어짐) | log(공개 로그) | file | proc(>(...) — 안 명령의 표준 입력)
// >(...) 안 명령의 표준 출력·표준 오류는 그 명령의 리다이렉트 전 대상(pfds — 파이프 중간이면 다음 명령)이다.
function destOf(w, fd1, fd2, ctx, pfds = { fd1, fd2 }) {
  if (w.proc === '>') return [{ k: 'proc', text: w.subs[0] ?? '', fd1: pfds.fd1, fd2: pfds.fd2 }];
  if (w.proc) return [];
  const out = [];
  for (const p of wordPaths(w, ctx)) {
    if (p === '/dev/null') continue;
    if (p === '/dev/stdout' || p === '/dev/fd/1') out.push(...fd1);
    else if (p === '/dev/stderr' || p === '/dev/fd/2') out.push(...fd2);
    else if (LOG_PATHS.has(p)) out.push({ k: 'log' });
    else out.push({ k: 'file', f: p });
  }
  return out;
}

function resolveFds(redirs, ctx, base = { fd1: STREAM, fd2: ctx.fd2 }) {
  let { fd1, fd2 } = base;
  const destOfR = (w) => destOf(w, fd1, fd2, ctx, base);
  for (const r of redirs) {
    if (!r.target) continue;
    if (/^&>>?$/.test(r.op)) { fd1 = fd2 = destOfR(r.target); continue; }
    const m = /^(\d*)(>>|>\||>&|>)$/.exec(r.op);
    if (!m) continue;
    const fd = m[1] || '1';
    let d;
    if (m[2] === '>&') {
      const t = r.target.v;
      if (t === '1') d = fd1;
      else if (t === '2') d = fd2;
      else if (/^\d+$/.test(t) || t === '-') d = [];
      else if (fd === '1') { fd1 = fd2 = destOfR(r.target); continue; }
      else d = destOfR(r.target);
    } else d = destOfR(r.target);
    if (fd === '1') fd1 = d;
    else if (fd === '2') fd2 = d;
  }
  return { fd1, fd2 };
}

// >(...): 보낸 내용을 안 명령의 표준 입력(새 통로)으로 넣고 평가한다. 안 명령이 공개 경로에 닿을 때만 위반이고,
// 크기만 재거나 폐기하면 통과다. 안 명령이 stream(바깥 파이프)으로 낸 것을 돌려준다. 하위 셸이다.
function runProc(d, files, ctx, line) {
  return subshell(ctx, () => nested(ctx, { fd1: d.fd1, fd2: d.fd2 }, () => evalText(d.text, ctx, line, chanOf(files))));
}

// 내용(files)을 대상들로 보낸다. stream 쪽으로 간 것만 돌려준다. 공개 경로는 그 자리에서 기록한다.
// >(...)는 보낸 내용이 없어도 안 명령을 평가한다(안에서 스스로 응답 파일을 읽을 수 있다).
function send(files, dests, ctx, line) {
  const ret = new Set();
  for (const d of dests) {
    if (d.k === 'proc') { union(ret, runProc(d, files, ctx, line)); continue; }
    if (!files.size) continue;
    if (d.k === 'stream') union(ret, files);
    else if (d.k === 'sink') union(d.set, files);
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
  // inplace: 제자리 편집 플래그(sed -i[접미사]·--in-place[=접미사]) — 같은 낱말의 나머지 글자는 백업 접미사.
  const iShort = spec.inplace?.short ?? '';
  const iLong = spec.inplace?.long ?? [];
  // inplaceArg: 값이 'inplace'일 때 제자리 편집(gawk -i inplace). out: 결과를 쓸 파일(sort -o).
  const iaShort = spec.inplaceArg?.short ?? '';
  const iaLong = spec.inplaceArg?.long ?? [];
  const oShort = spec.out?.short ?? '';
  const oLong = spec.out?.long ?? [];
  const operands = [];
  let scriptGiven = false;
  let quiet = false;
  let inplace = false;
  let out = null;
  let opts = true;
  for (let k = 0; k < args.length; k++) {
    const a = args[k].v;
    if (opts && a === '--') { opts = false; continue; }
    if (opts && a.startsWith('--')) {
      const name = a.split('=')[0];
      const eq = a.includes('=');
      const val = eq ? subWord(args[k], name.length + 1) : args[k + 1];
      if (sLong.includes(name)) scriptGiven = true;
      if (qLong.includes(name)) quiet = true;
      if (iLong.includes(name)) inplace = true;
      if (iaLong.includes(name) && val?.v === 'inplace') inplace = true;
      if (oLong.includes(name) && val) out = val;
      if (!eq) { if (long.includes(name)) k++; else if (long2.includes(name)) k += 2; }
      continue;
    }
    if (opts && a.length > 1 && a.startsWith('-') && !args[k].proc) {
      for (let j = 1; j < a.length; j++) {
        const ch = a[j];
        if (iShort.includes(ch)) { inplace = true; break; }
        if (sShort.includes(ch)) scriptGiven = true;
        if (qShort.includes(ch)) quiet = true;
        if (short.includes(ch)) {
          const val = j < a.length - 1 ? subWord(args[k], j + 1) : args[k + 1];
          if (iaShort.includes(ch) && val?.v === 'inplace') inplace = true;
          if (oShort.includes(ch) && val) out = val;
          if (j === a.length - 1) k++;
          break;
        }
      }
      continue;
    }
    operands.push(args[k]);
  }
  if (spec.scriptFirst && !scriptGiven) operands.shift();
  return { operands, quiet, inplace, out };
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

// 표준 입력을 끝까지 읽어 크기·해시만 내는 명령(파일 인자가 없거나 '-'일 때).
const STDIN_SUM = new Set(['wc', 'md5sum', 'sha1sum', 'sha256sum', 'sha512sum', 'cksum']);
// 표준 입력을 일부만 읽고 끝날 수 있는 명령(head -n, read, sed q, awk exit, grep -q·-m) — 남은 입력을 비우지 않는다.
const PARTIAL = new Set(['head', 'sed', 'awk', 'gawk', 'mawk', 'grep', 'egrep', 'fgrep']);

// 명령 낱말(words)을 실행했을 때 표준 출력에 실리는 응답 파일. 리다이렉트는 fds로 이미 풀려 있다(fds.base: 리다이렉트 전 대상).
// chan: 이 명령의 표준 입력 통로. 읽는 명령만 읽고(peek), 끝까지 읽는 명령이 확정 실행될 때만 비운다(drain).
function runWords(words, argBodies, chan, fds, ctx, line, cond) {
  const name = basename(words[0].v);
  const args = words.slice(1);
  const input = () => peek(chan);
  const readAll = () => { const s = new Set(peek(chan)); drain(chan, cond); return s; };
  const pfds = fds.base ?? fds;
  const destW = (w) => destOf(w, fds.fd1, fds.fd2, ctx, pfds);
  const procIn = () => {
    const s = new Set();
    for (const w of args) if (w.proc === '<') union(s, fileTaint(w, ctx, line, chan));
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
    // <(...)·>(...) 인자는 경로(/dev/fd/N)만 찍힌다.
    args.forEach((w, k) => { if (!w.proc) union(out, argBodies[k + 1]); });
    return out;
  }
  if (name === 'read' || name === 'mapfile' || name === 'readarray') {
    // read는 한 줄만(남은 입력은 뒤 명령이 읽는다), mapfile은 끝까지 읽는다.
    const src = name === 'read' ? new Set(input()) : readAll();
    const ops = operandsOf(args, name === 'read' ? 'adinNptu' : 'dnOsuCc');
    const names = name === 'read' ? ops.map((w) => w.v) : [ops.at(-1)?.v ?? 'MAPFILE'];
    args.forEach((a, k) => { if (name === 'read' && /^-\w*a$/.test(a.v)) names.push(args[k + 1]?.v); });
    for (const n of names) if (n) setVar(ctx, n, new Set(src), new Set(), true, ctx.cond);
    return new Set();
  }
  if (DECLARE.has(name)) {
    args.forEach((w, k) => {
      const a = /^([A-Za-z_]\w*)(\+?)=/.exec(w.v);
      if (a) assign(ctx, a[1], [subWord(w, a[0].length)], line, cond, !!a[2], chan, argBodies[k + 1]);
    });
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
    return runWords(words.slice(k), argBodies.slice(k), chan, fds, ctx, line, cond);
  }
  if (SHELLS.has(name) || name === 'eval') {
    const c = name === 'eval' ? 0 : args.findIndex((w) => /^-\w*c\w*$/.test(w.v));
    // -c 없는 셸은 표준 입력을 스크립트로 읽는다(보수적으로 그대로 내보낸다고 본다).
    if (c < 0 || (name !== 'eval' && !args[c + 1])) return readAll();
    // 안쪽 명령이 바깥 출력 대상으로 직접 보내고(direct: 바깥 stream 쪽 몫만 남음), 바깥 표준 입력 통로를 물려받는다.
    if (name === 'eval') return { direct: nested(ctx, fds, () => evalText(args.map((w) => w.v).join(' '), ctx, line, chan)) };
    return { direct: subshell(ctx, () => nested(ctx, fds, () => evalText(args[c + 1].v, ctx, line, chan))) };
  }
  if (SILENT.has(name)) {
    // wc·해시: 파일 인자가 없거나 '-'면 표준 입력을 끝까지 읽는다(내용은 내지 않음). rm·test 등은 읽지 않는다.
    if (STDIN_SUM.has(name)) {
      const ops = operandsOf(args);
      if (!ops.length || ops.some(isStdin)) readAll();
    }
    return new Set();
  }
  if (name === 'tee') {
    const sin = readAll();
    for (const w of operandsOf(args)) send(sin, destW(w), ctx, line);
    return sin;
  }
  if (COPY.has(name)) {
    const ops = operandsOf(args, 'tSm');
    const t = args.findIndex((w) => w.v === '-t' || w.v === '--target-directory');
    const dst = t >= 0 ? args[t + 1] : ops.at(-1);
    const srcs = t >= 0 ? ops.filter((w) => w !== dst) : ops.slice(0, -1);
    if (!dst || !srcs.length) return new Set();
    let ret = new Set();
    for (const s of srcs) {
      const taint = isStdin(s) ? readAll() : fileTaint(s, ctx, line, chan);
      if (!taint.size) continue;
      let dests = destW(dst);
      if (t >= 0 || dst.v.endsWith('/')) dests = dests.map((d) => (d.k === 'file' ? { k: 'file', f: `${d.f.replace(/\/$/, '')}/${basename(s.v)}` } : d));
      ret = union(ret, send(taint, dests, ctx, line));
    }
    return ret;
  }
  if (name === 'dd') {
    const inW = args.find((w) => w.v.startsWith('if='));
    const ofW = args.find((w) => w.v.startsWith('of='));
    // count=가 있으면 일부만 읽는다.
    const partial = args.some((w) => w.v.startsWith('count='));
    const taint = inW ? fileTaint(subWord(inW, 3), ctx, line, chan) : partial ? new Set(input()) : readAll();
    if (!ofW) return new Set(taint);
    return send(taint, destW(subWord(ofW, 3)), ctx, line);
  }
  if (FILTER.has(name)) return readAll();
  if (READ[name]) {
    const spec = READ[name];
    const parsed = parseArgs(spec, args);
    let { operands, out: outW } = parsed;
    // uniq·xxd: 두 번째 피연산자는 출력 파일('-'면 표준 출력).
    if (spec.outOperand && operands.length >= 2) { outW = operands[1]; operands = operands.slice(0, 1); }
    const out = new Set();
    const files = operands.filter((w) => !isStdin(w));
    // 피연산자가 없거나 '-'·/dev/stdin이 있으면 표준 입력도 읽는다(일반 파일과 함께여도).
    if (!files.length || operands.some(isStdin)) union(out, PARTIAL.has(name) ? input() : readAll());
    for (const w of files) union(out, fileTaint(w, ctx, line, chan));
    // 제자리 편집(sed -i)은 결과를 그 파일에 다시 쓴다 — 표준 출력에는 아무것도 나오지 않는다(그 파일은 여전히 응답 파일).
    if (parsed.quiet || parsed.inplace) return new Set();
    if (outW && !isStdin(outW) && outW.v !== '-') return send(out, destW(outW), ctx, line);
    return out;
  }
  // 모르는 명령: 받은 입력과 <(...) 인자를 그대로 내보낼 수 있다고 본다(보수적). 입력을 비우지는 않는다.
  return union(new Set(input()), procIn());
}

// chanIn: 물려받은 표준 입력 통로(파이프 앞 단계 또는 그룹·명령 치환·bash -c의 바깥 입력).
function evalCmd(cmd, chanIn, ctx, line, last = true) {
  // 조건부 그룹(if·&& 뒤) 안의 명령은 모두 조건부다. 이 명령 안의 명령 치환·bash -c 안 명령도 조건부로 본다
  // (조건부 명령의 $(wc -c)가 공유 입력을 비웠다고 보지 않도록).
  const cond = !!cmd.cond || !!ctx.forceCond;
  const savedForce = ctx.forceCond;
  const savedPb = ctx.pb;
  ctx.forceCond = cond;
  try {
    // 'X=1 cmd'의 X는 그 명령에만 붙는다 — 이전 값을 지우지 않도록 조건부처럼 더한다(보수적).
    // 대입·인자·리다이렉트 대상의 명령 치환은 셸의 표준 입력(chanIn)을 물려받는다(명령 자신의 < 리다이렉트가 아님).
    for (const a of cmd.assigns) assign(ctx, a.name, a.words, line, cond || cmd.words.length > 0, a.append, chanIn);
    const argBodies = cmd.words.map((w) => (w.proc === '<' ? procBody(w, ctx, line, chanIn) : wordBody(w, ctx, line, chanIn)));
    // 표준 입력: < 파일·heredoc·<<< 가 있으면 그것을 담은 새 통로, 없으면 물려받은 통로.
    let chan = chanIn;
    for (const r of cmd.redirs) {
      const fd = /^(\d*)/.exec(r.op)[1];
      if (fd && fd !== '0') { if (r.target) wordBody(r.target, ctx, line, chanIn); continue; }
      if (/^\d*<$/.test(r.op) && r.target) chan = chanOf(fileTaint(r.target, ctx, line, chanIn));
      else if (/^\d*<<-?$/.test(r.op)) chan = chanOf(r.heredoc && !r.heredoc.quoted ? wordBody(expandText(r.heredoc.body), ctx, line, chanIn) : null);
      else if (r.op === '<<<' && r.target) chan = chanOf(wordBody(r.target, ctx, line, chanIn));
      else if (r.target) wordBody(r.target, ctx, line, chanIn);
    }
    // 파이프 마지막 명령의 표준 출력은 바깥(ctx.fd1)으로, 중간 명령은 다음 명령으로 간다.
    const base = { fd1: last ? ctx.fd1 : STREAM, fd2: ctx.fd2 };
    const fds = resolveFds(cmd.redirs, ctx, base);
    fds.base = base;
    // |& : 명령 자신의 리다이렉트를 다 적용한 뒤 표준 오류를 표준 출력(파이프)과 같은 곳으로.
    if (cmd.errPipe) fds.fd2 = fds.fd1;
    // 'done < 파일'·'cat x | while …': 반복문·if 그룹 안의 명령(read 포함)이 그룹의 표준 입력 통로를 차례로 읽는다.
    if (cmd.group) return evalGroup(cmd, chan, fds, ctx, line);
    if (!cmd.words.length) return send(new Set(), fds.fd1, ctx, line);
    ctx.cond = cond;
    // 명령 낱말의 <(...)는 한 번만 평가한다(안의 명령이 공유 입력을 두 번 읽지 않도록).
    ctx.pb = new Map();
    cmd.words.forEach((w, k) => { if (w.proc === '<') ctx.pb.set(w, argBodies[k]); });
    const out = runWords(cmd.words, argBodies, chan, fds, ctx, line, cond);
    return out.direct ?? send(out, fds.fd1, ctx, line);
  } finally {
    ctx.forceCond = savedForce;
    ctx.pb = savedPb;
  }
}

// 응답 파일(ctx.files)은 워크플로 전체에서 줄 순서와 무관하게 모은다(고정점 반복).
// 변수는 run마다 새 셸이라 비우고 시작해, 명령 순서대로 그 시점의 값으로 평가한다(뒤의 대입이 앞 명령에 거슬러 가지 않음).
function checkWorkflow(body) {
  const scripts = yamlScripts(body).map(shellPipes);
  // 맨 위 표준 출력·표준 오류는 공개 로그다(그룹 안에서 로그에 닿으면 그 안쪽 명령의 줄로 기록된다).
  const LOG = [{ k: 'log' }];
  const ctx = { files: new Set(), problems: new Set(), cond: false, forceCond: false, fd1: LOG, fd2: LOG };
  const size = () => ctx.files.size + ctx.problems.size;
  for (let pass = 0; pass < 50; pass++) {
    const before = size();
    scripts.forEach((pipes) => {
      ctx.vars = new Map();
      ctx.strs = new Map();
      ctx.dyn = new Set();
      for (const pipe of pipes) leak(ctx, pipe.line, evalPipe(pipe, ctx, pipe.line));
    });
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

// ---- 검수 반례(수정 2회차) ① YAML: 다음 줄의 블록 표시자 ----

test('반례: run: 다음 줄의 | > |- >- 블록 표시자도 본문을 꺼낸다(원래 줄 번호)', () => {
  const B = 'y.yml:4 응답 본문 출력 (body)';
  assert.deepEqual(yaml('- run:', '    |', '      curl -o body "$u"', '      cat body'), [B]);
  assert.deepEqual(yaml('- run:', '    |-', '      curl -o body "$u"', '      head body'), [B]);
  assert.deepEqual(yaml('- run: # 설명', '    |', '      curl -o body "$u"', '      cat body'), [B]);
  assert.deepEqual(yaml('- run:', '    # 설명', '    |', '      curl -o body "$u"', '      cat body'), ['y.yml:5 응답 본문 출력 (body)']);
  assert.deepEqual(yaml('- run:', '    >', '      curl -o body "$u"', '', '      cat body'), ['y.yml:5 응답 본문 출력 (body)']);
  assert.deepEqual(yaml('- run:', '    >-', '      curl -o body "$u"', '', '      cat body'), ['y.yml:5 응답 본문 출력 (body)']);
  assert.deepEqual(
    yaml('jobs:', '  t:', '    steps:', '      - run:', '          |', '            curl -o body "$u"', '            head body'),
    ['y.yml:7 응답 본문 출력 (body)'],
  );
  // 짝: 같은 모양에서 크기만 재면 통과, > 로 접혀 curl 인자가 되면 통과
  assert.deepEqual(yaml('- run:', '    |', '      curl -o body "$u"', '      wc -c body'), []);
  assert.deepEqual(yaml('- run:', '    >', '      curl -o body "$u"', '      cat body'), []);
});

// ---- ② YAML: steps 항목의 run만 실행, env·with·matrix 아래 run은 데이터 ----

test('반례: env·with·matrix 아래 run 키는 실행되지 않는다(블록·인라인 모두)', () => {
  const steps = (...l) => yaml('jobs:', '  t:', '    steps:', '      - run: curl -s -o body.html "$u"', ...l);
  assert.deepEqual(yaml('env:', `  run: echo "${OLD}"`), []);
  assert.deepEqual(yaml(`env: { run: echo "${OLD}" }`), []);
  assert.deepEqual(steps('      - uses: actions/x@v1', '        with:', '          run: cat body.html'), []);
  assert.deepEqual(steps('      - name: x', '        env:', '          run: cat body.html', '        run: wc -c body.html'), []);
  assert.deepEqual(steps('      - uses: actions/x@v1', '        with: { run: cat body.html }'), []);
  assert.deepEqual(steps('      - { env: { run: cat body.html }, run: wc -c body.html }'), []);
  assert.deepEqual(yaml('jobs:', '  t:', '    steps: [{run: curl -s -o body.html x}, {with: {run: cat body.html}}]'), []);
  assert.deepEqual(
    yaml('jobs:', '  t:', '    strategy:', '      matrix:', '        include:', '          - run: cat body.html', '    steps:', '      - run: curl -s -o body.html "$u"'),
    [],
  );
  // 짝: 실제 steps 항목(맨 위 '- run:' 조각, 같은 열 시퀀스 포함)의 run은 실행
  assert.deepEqual(yaml(`- run: echo "${OLD}"`), [`y.yml:1 옛 빈 데이터 문구`]);
  assert.deepEqual(yaml('steps:', '- run: curl -s -o body.html "$u"', '- run: cat body.html'), ['y.yml:3 응답 본문 출력 (body.html)']);
  assert.deepEqual(steps('      - { env: { run: wc -c body.html }, run: cat body.html }'), ['y.yml:5 응답 본문 출력 (body.html)']);
  assert.deepEqual(steps('      - name: x', '        env:', '          X: "1"', '        run: cat body.html'), ['y.yml:8 응답 본문 출력 (body.html)']);
});

// ---- ③ 셸: 주석 속 백슬래시는 줄 잇기가 아니다 ----

test('반례: 주석 끝의 \\ 다음 줄은 독립 명령이고, 따옴표 안 #은 주석이 아니다', () => {
  assert.deepEqual(check(CURL, 'echo ok # test \\', 'cat body.html'), [body(3)]);
  assert.deepEqual(check(CURL, 'echo ok # test \\', 'head body.html'), [body(3)]);
  assert.deepEqual(check(CURL, '# 설명 \\', 'cat body.html'), [body(3)]);
  assert.deepEqual(check(CURL, 'echo ok \\\\', 'cat body.html'), [body(3)]); // \\ 는 백슬래시 글자
  assert.deepEqual(check(CURL, 'echo "# 제목"; cat body.html'), [body(2)]);
  assert.deepEqual(check(CURL, "echo 'a # b' \\", '  && cat body.html'), [body(2)]); // 백슬래시로 이어진 줄은 시작 줄
  // 짝: 진짜 줄 잇기면 다음 줄은 echo의 인자, 따옴표 안의 줄바꿈도 명령 구분이 아니다
  assert.deepEqual(check(CURL, 'echo "a # b" \\', '  cat body.html'), []);
  assert.deepEqual(check(CURL, 'echo "a', 'cat body.html"'), []);
  assert.deepEqual(check(CURL, 'echo "a', 'b"', 'cat body.html'), [body(4)]);
  assert.deepEqual(check(CURL, 'cat <<EOF', 'x', 'EOF', 'cat body.html'), [body(5)]);
});

// ---- ④ 셸: 줄 끝 | && || 는 다음 줄로 이어진다 ----

test('반례: 줄 끝 파이프는 다음 줄(빈 줄·주석 건너뜀)까지 한 파이프라인으로 본다', () => {
  assert.deepEqual(check(CURL, 'cat body.html |', 'wc -c'), []);
  assert.deepEqual(check(CURL, 'cat body.html |', '', '  # 크기만', '  wc -c'), []);
  assert.deepEqual(check(CURL, 'cat body.html | # 크기만', '  wc -c'), []);
  assert.deepEqual(check(CURL, 'head body.html |&', '  wc -c'), []);
  assert.deepEqual(check(CURL, 'test -s body.html ||', '  wc -c body.html'), []);
  // 짝: 이어진 다음 명령이 내용을 내보내면 파이프라인 시작 줄로 위반
  assert.deepEqual(check(CURL, 'cat body.html |', '  cat'), [body(2)]);
  assert.deepEqual(check(CURL, 'cat body.html |', '', '  # 앞부분', '  head -c 100'), [body(2)]);
  assert.deepEqual(check(CURL, 'cat body.html |', '  tee /dev/stderr |', '  wc -c'), [body(2)]);
  assert.deepEqual(check(CURL, 'test -s body.html &&', '  cat body.html'), [body(3)]);
});

// ---- ⑤ 변수: 명령 시점의 값, 재대입은 교체, run 사이 누출 없음 ----

test('반례: 변수 재대입은 그 뒤 명령에만, 이전 curl 경로로 거슬러 가지 않는다', () => {
  const one = (s) => publicLogProblems({ 't.yml': wf(s) });
  assert.deepEqual(one('curl -o body "$u"; f=body; f=notes; head "$f"'), []);
  assert.deepEqual(one('f=body; curl -o "$f" "$u"; f=notes; cat "$f"'), []);
  assert.deepEqual(check(CURL, 'f=body.html', 'f=notes.txt', 'head "$f"'), []);
  assert.deepEqual(check('f=notes.txt', 'curl -s -o "$f" "$u"', 'f=body.html', 'cat "$f"'), []);
  assert.deepEqual(check(CURL, 'v=$(cat body.html)', 'v=ok', 'echo $v'), []);
  assert.deepEqual(check(CURL, 'x=$(v=$(cat body.html); echo ok)', 'echo "$v"'), []); // 하위 셸 안 대입
  // 짝: 반대 순서·조건부 대입·같은 run 안이면 위반
  assert.deepEqual(one('f=notes; f=body; curl -o "$f" "$u"; cat "$f"'), [`t.yml:${L(1)} 응답 본문 출력 (body)`]);
  assert.deepEqual(check(CURL, 'f=notes.txt', 'f=body.html', 'cat "$f"'), [body(4)]);
  assert.deepEqual(check(CURL, 'v=ok', 'v=$(cat body.html)', 'echo $v'), [body(4)]);
  assert.deepEqual(check(CURL, 'f=body.html', 'if [ -n "$x" ]; then f=notes.txt; fi', 'cat "$f"'), [body(4)]);
  assert.deepEqual(check(CURL, 'f=notes.txt', 'if [ -n "$x" ]; then', '  f=body.html', 'fi', 'cat "$f"'), [body(6)]);
  assert.deepEqual(check(CURL, 'v=$(cat body.html)', '[ -n "$x" ] && v=ok', 'echo "$v"'), [body(4)]);
  assert.deepEqual(check(CURL, 'x=$(v=$(cat body.html); echo "$v")', 'echo "$x"'), [body(3)]);
});

test('반례: 서로 다른 run 사이에는 셸 변수가 이어지지 않는다(응답 파일은 워크플로 전체)', () => {
  const steps = (...l) => yaml('jobs:', '  t:', '    steps:', '      - run: curl -s -o body.html "$u"; v=$(cat body.html); f=body.html', ...l);
  assert.deepEqual(steps('      - run: echo "$v"'), []);
  assert.deepEqual(steps('      - run: f=notes.txt; cat "$f"'), []);
  // 짝: 파일 자체는 다음 run에서도 응답 파일
  assert.deepEqual(steps('      - run: cat body.html'), ['y.yml:5 응답 본문 출력 (body.html)']);
  assert.deepEqual(steps('      - run: |', '          v=$(head body.html)', '          echo "$v"'), ['y.yml:7 응답 본문 출력 (body.html)']);
});

// ---- ⑥ 출력 대상: 제자리 편집·출력 파일 옵션 ----

test('반례: sed -i·--in-place(백업 접미사·결합 옵션)는 표준 출력이 없다', () => {
  for (const cmd of [
    'sed -i s/a/b/ body.html',
    'sed --in-place s/a/b/ body.html',
    'sed -i.bak s/a/b/ body.html',
    "sed -i'' -e s/a/b/ body.html",
    'sed -ni s/a/b/p body.html',
    'sed --in-place=.bak -e s/a/b/ body.html',
    'sed -E -i s/a/b/ body.html',
    'sed -e s/a/b/ -i body.html',
    "gawk -i inplace '{print}' body.html",
    'sort -o sorted.txt body.html',
    'sort --output=sorted.txt body.html',
    'uniq body.html out.txt',
  ]) assert.deepEqual(check(CURL, cmd), [], cmd);
  // 짝: 일반 출력은 위반, 제자리 편집 뒤 따로 찍으면 그 줄, 출력 파일을 찍으면 그 파일
  assert.deepEqual(check(CURL, 'sed -i s/a/b/ body.html', 'cat body.html'), [body(3)]);
  assert.deepEqual(check(CURL, "sed -n '/-i/p' body.html"), [body(2)]); // 스크립트 속 -i
  assert.deepEqual(check(CURL, 'sed -e -i body.html'), [body(2)]); // -e의 값(스크립트)인 -i
  assert.deepEqual(check(CURL, 'sed -- -i body.html'), [body(2)]); // -- 뒤의 -i는 스크립트
  assert.deepEqual(check(CURL, 'sed -i s/a/b/ notes.txt; sed -n 1p body.html'), [body(2)]);
  assert.deepEqual(check(CURL, "awk -i lib '{print}' body.html"), [body(2)]);
  assert.deepEqual(check(CURL, 'sort -o sorted.txt body.html', 'cat sorted.txt'), [body(3, 'sorted.txt')]);
  assert.deepEqual(check(CURL, 'sort -o /dev/stderr body.html'), [body(2)]);
  assert.deepEqual(check(CURL, 'uniq body.html'), [body(2)]);
  assert.deepEqual(check(CURL, 'uniq body.html -'), [body(2)]);
});

// ---- 검수 반례(수정 3회차) ① YAML: 앵커·태그(&smoke·!!str) 뒤 값 ----

test('반례: run: &smoke | 처럼 앵커·태그가 붙은 run 본문도 꺼낸다', () => {
  const steps = (...l) => yaml('jobs:', '  t:', '    steps:', '      - run: curl -s -o body.html "$u"', ...l);
  assert.deepEqual(steps('      - run: &smoke |', '          echo ok', '          head body.html'), ['y.yml:7 응답 본문 출력 (body.html)']);
  assert.deepEqual(steps('      - run: &smoke', '          |', '          head body.html'), ['y.yml:7 응답 본문 출력 (body.html)']);
  assert.deepEqual(steps('      - run: !!str |-', '          cat body.html'), ['y.yml:6 응답 본문 출력 (body.html)']);
  assert.deepEqual(steps('      - run: &a !!str cat body.html'), ['y.yml:5 응답 본문 출력 (body.html)']);
  assert.deepEqual(steps('      - run: &a "cat body.html"'), ['y.yml:5 응답 본문 출력 (body.html)']);
  assert.deepEqual(steps('      - { run: &a cat body.html }'), ['y.yml:5 응답 본문 출력 (body.html)']);
  // 별칭(*smoke)으로 다른 스텝이 같은 본문을 실행하면 앵커 본문의 줄로
  assert.deepEqual(
    yaml('x:', '  s: &smoke |', '    head body.html', 'jobs:', '  t:', '    steps:', '      - run: curl -s -o body.html "$u"', '      - run: *smoke'),
    ['y.yml:3 응답 본문 출력 (body.html)'],
  );
  // 짝: 같은 모양에서 크기만 재면 통과, 데이터 앵커를 run이 쓰지 않으면 통과
  assert.deepEqual(steps('      - run: &smoke |', '          echo ok', '          wc -c body.html'), []);
  assert.deepEqual(steps('      - run: &a !!str wc -c body.html'), []);
  assert.deepEqual(yaml('x:', '  s: &smoke |', '    head body.html', 'jobs:', '  t:', '    steps:', '      - run: curl -s -o body.html "$u"'), []);
});

// ---- ② YAML 인라인: 키가 아니라 값이 시작하는 줄 ----

test('반례: {run: 뒤 다음 줄에 온 값은 값이 시작하는 줄로 보고한다', () => {
  const steps = (...l) => yaml('jobs:', '  t:', '    steps:', '      - run: curl -s -o body.html "$u"', ...l);
  assert.deepEqual(steps('      - {run:', '          head body.html}'), ['y.yml:6 응답 본문 출력 (body.html)']);
  assert.deepEqual(steps('      - {run:', '', '          "head body.html"}'), ['y.yml:7 응답 본문 출력 (body.html)']);
  assert.deepEqual(steps('      - {name: x, run:', '          # 설명', '          cat body.html }'), ['y.yml:7 응답 본문 출력 (body.html)']);
  // 짝: 같은 줄에 값이 있으면 그 줄, 크기만 재면 통과
  assert.deepEqual(steps('      - {run: head body.html}'), ['y.yml:5 응답 본문 출력 (body.html)']);
  assert.deepEqual(steps('      - {run:', '          wc -c body.html}'), []);
});

// ---- ③ 셸: 백슬래시로 이어진 줄은 시작 줄로 ----

test('반례: then·&& 뒤 백슬래시로 이어진 다음 줄 명령은 이어지기 시작한 줄로 보고한다', () => {
  assert.deepEqual(check(CURL, 'if [ -n "$x" ]; then \\', '  head body.html', 'fi'), [body(2)]);
  assert.deepEqual(check(CURL, 'test -s body.html && \\', '  cat body.html'), [body(2)]);
  assert.deepEqual(check(CURL, 'echo a; \\', '  echo b; \\', '  cat body.html'), [body(2)]);
  assert.deepEqual(check(CURL, 'echo "a \\', 'b"; cat body.html'), [body(2)]); // 큰따옴표 안 줄 잇기
  // 짝: 백슬래시 없이 줄 끝 &&·then이면 다음 줄 자신의 번호, 주석 속 \ 는 잇기가 아니다
  assert.deepEqual(check(CURL, 'test -s body.html &&', '  cat body.html'), [body(3)]);
  assert.deepEqual(check(CURL, 'if [ -n "$x" ]; then', '  head body.html', 'fi'), [body(3)]);
  assert.deepEqual(check(CURL, 'echo ok # \\', '  cat body.html'), [body(3)]);
  assert.deepEqual(check(CURL, 'if [ -n "$x" ]; then \\', '  wc -c body.html', 'fi'), []);
});

// ---- ④ 셸: ()·{} 그룹은 바깥 리다이렉션·파이프와 이어진 한 명령 ----

test('반례: ()·{} 그룹의 출력은 바깥 리다이렉션·파이프를 따른다', () => {
  // 통과: /dev/null 폐기, wc -c로 크기만
  for (const cmd of [
    '{ cat body.html; } > /dev/null',
    '( cat body.html ) > /dev/null',
    '{ echo x; head body.html; } | wc -c',
    '( cat body.html ) | wc -c',
    'cat body.html | { wc -c; }',
    'cat body.html | ( wc -c )',
    '{ cat body.html; } 2>&1 > /dev/null',
    '{ cat body.html >&2; } 2>/dev/null',
    '{ cat body.html; } &> /dev/null',
    '{ cat body.html; } > copy.txt',
  ]) assert.deepEqual(check(CURL, cmd), [], cmd);
  assert.deepEqual(check(CURL, '{', '  echo x', '  head body.html', '} | wc -c'), []);
  assert.deepEqual(check(CURL, '(', '  cat body.html', ') > /dev/null'), []);
  // 위반: 그룹의 본문 공개
  for (const cmd of [
    '{ cat body.html; }',
    '( cat body.html )',
    '{ echo x; head body.html; } | cat',
    '( cat body.html ) | head -c 100',
    'cat body.html | { cat; }',
    'cat body.html | ( head -c 100 )',
    '{ cat body.html; } >> "$GITHUB_STEP_SUMMARY"',
    '{ cat body.html; } >&2 | wc -c',
    '{ cat body.html >&2; } | wc -c',
    '{ cat body.html; } 2>/dev/null | cat',
  ]) assert.deepEqual(check(CURL, cmd), [body(2)], cmd);
  assert.deepEqual(check(CURL, '{', '  echo x', '  head body.html', '} | cat'), [body(2)]);
  assert.deepEqual(check(CURL, '{ cat body.html; } > copy.txt', 'cat copy.txt'), [body(3, 'copy.txt')]);
  // 위반: 그룹 안에서 요약에 직접 쓰면 바깥이 /dev/null·wc -c여도
  assert.deepEqual(check(CURL, '{ cat body.html >> "$GITHUB_STEP_SUMMARY"; } > /dev/null'), [body(2)]);
  assert.deepEqual(check(CURL, '( head body.html | tee -a "$GITHUB_STEP_SUMMARY" ) | wc -c'), [body(2)]);
  assert.deepEqual(check(CURL, '{', '  echo x', '  cat body.html >> "$GITHUB_STEP_SUMMARY"', '} > /dev/null'), [body(4)]);
  // 하위 셸 ( ) 안 대입은 밖에 남지 않고, { } 안 대입은 남는다
  assert.deepEqual(check(CURL, '( v=$(cat body.html) )', 'echo "$v"'), []);
  assert.deepEqual(check(CURL, '{ v=$(cat body.html); }', 'echo "$v"'), [body(3)]);
});

// ---- 검수 반례(수정 4회차) ① b+=값은 이전 값(본문 정보·경로)에 붙인다 ----

test('반례: += 대입은 이전 값의 본문 정보를 지우지 않는다(일반·선언 대입)', () => {
  const one = (s) => publicLogProblems({ 't.yml': wf(s) });
  const B = `t.yml:${L(1)} 응답 본문 출력 (body.html)`;
  assert.deepEqual(one('curl -o body.html "$u"; b=$(cat body.html); b+=ok; echo "$b"'), [B]);
  assert.deepEqual(check(CURL, 'b=$(cat body.html)', 'export b+=ok', 'echo "$b"'), [body(4)]);
  assert.deepEqual(check(CURL, 'b=$(cat body.html)', 'declare b+=ok', 'echo "$b"'), [body(4)]);
  assert.deepEqual(check(CURL, 'b=ok', 'b+=$(head body.html)', 'echo "$b"'), [body(4)]);
  assert.deepEqual(check(CURL, 'f=body', 'f+=.html', 'cat "$f"'), [body(4)]); // 경로도 이어 붙인다
  assert.deepEqual(check(CURL, 'b=$(cat body.html)', 'if true; then b+=ok; fi', 'echo "$b"'), [body(4)]);
  assert.deepEqual(check(CURL, 'b=$(cat body.html)', 'local b+=ok', 'echo "$b"'), [body(4)]);
  // 짝: = 는 교체, 붙인 결과가 다른 파일이면 통과
  assert.deepEqual(check(CURL, 'b=$(cat body.html)', 'b=ok', 'echo "$b"'), []);
  assert.deepEqual(check(CURL, 'b=$(cat body.html)', 'export b=ok', 'echo "$b"'), []);
  assert.deepEqual(check(CURL, 'f=body', 'f+=.txt', 'cat "$f"'), []);
  assert.deepEqual(check(CURL, 'b=ok', 'b+=done', 'echo "$b"'), []);
});

// ---- ② |&: 명령 자신의 리다이렉트 뒤에 표준 오류도 파이프로 ----

test('반례: |&는 표준 오류도 파이프로 보낸다(명시 리다이렉트 뒤에 적용)', () => {
  // 통과: 표준 오류까지 wc가 받는다
  for (const cmd of [
    '{ cat body.html >&2; } |& wc -c',
    '( head body.html >&2 ) |& wc -c',
    'cat body.html > /dev/null |& cat', // 2>&1이 나중이라 표준 오류도 /dev/null
    'cat body.html 2>/dev/null >&2 |& cat',
    "bash -c 'cat body.html >&2' |& wc -c",
    '{ cat body.html >&2; } |& wc -c | cat', // wc는 크기만 낸다
  ]) assert.deepEqual(check(CURL, cmd), [], cmd);
  assert.deepEqual(check(CURL, '{ cat body.html >&2; } |&', '  wc -c'), []);
  // 위반: 파이프 뒤가 본문을 내보내거나, |&가 붙지 않은 단계의 표준 오류
  for (const cmd of [
    '{ cat body.html >&2; } 2>/dev/null |& cat',
    '{ cat body.html >&2; } |& head -c 100',
    '( cat body.html >&2 ) |& cat',
    'cat body.html >&2 |& wc -c', // >&2가 먼저라 표준 출력은 원래 표준 오류(로그)로
  ]) assert.deepEqual(check(CURL, cmd), [body(2)], cmd);
  assert.deepEqual(check(CURL, 'echo x |& { cat body.html >&2; } | wc -c'), [body(2)]);
  assert.deepEqual(check(CURL, '{ cat body.html >&2; } | wc -c'), [body(2)]); // | 는 표준 오류를 잇지 않는다
});

// ---- ③ 그룹 안쪽 파이프와 바깥 출력은 다른 stream ----

test('반례: 그룹 2>&1로 바깥 출력에 이어진 안쪽 표준 오류는 안쪽 wc가 아니라 바깥으로 간다', () => {
  for (const cmd of [
    '{ cat body.html >&2 | wc -c; } 2>&1',
    '( head body.html >&2 | wc -c ) 2>&1',
    '{ cat body.html >&2 | wc -c; } 2>&1 | cat',
    '{ { cat body.html >&2 | wc -c; } 2>&1; } | cat',
    "bash -c 'cat body.html >&2 | wc -c' 2>&1 | cat",
    "bash -c 'cat body.html >&2' 2>&1 > /dev/null", // 표준 오류는 원래 표준 출력(로그)으로
    '( head body.html >&2 | wc -c ) 2>&1 > /dev/null', // 순서: 2>&1이 먼저
  ]) assert.deepEqual(check(CURL, cmd), [body(2)], cmd);
  assert.deepEqual(check(CURL, 'x=$({ cat body.html >&2 | wc -c; } 2>&1)', 'echo "$x"'), [body(3)]);
  // 짝: 바깥이 폐기·크기 측정이면 통과
  for (const cmd of [
    '{ cat body.html >&2 | wc -c; } 2>&1 | wc -c',
    '{ cat body.html >&2 | wc -c; } 2>/dev/null',
    '( head body.html >&2 | wc -c ) > /dev/null 2>&1',
    '{ { cat body.html >&2 | wc -c; } 2>&1; } | wc -c',
    "bash -c 'cat body.html >&2 | wc -c' 2>&1 | wc -c",
    '{ cat body.html | wc -c; } 2>&1',
  ]) assert.deepEqual(check(CURL, cmd), [], cmd);
  assert.deepEqual(check(CURL, 'x=$({ cat body.html >&2 | wc -c; } 2>/dev/null)', 'echo "$x"'), []);
});

// ---- ④ if·for·while·case 복합 명령의 파이프·리다이렉션은 명령 전체에 ----

test('반례: 복합 명령(if·for·while·until·case)은 바깥 파이프·리다이렉션과 이어진다', () => {
  // 위반: 파이프로 본문이 들어와 안에서 출력, 안의 출력이 파이프 뒤에서 출력
  for (const cmd of [
    'cat body.html | if true; then cat; fi',
    'cat body.html | while true; do head -c 100; done',
    'cat body.html | for x in a; do cat; done',
    'cat body.html | case "$x" in a) cat;; esac',
    'if true; then cat body.html; fi | cat',
    'for x in a; do cat body.html; done | head',
    'if true; then cat body.html; fi >> "$GITHUB_STEP_SUMMARY"',
    'if true; then cat body.html; fi >&2 | wc -c',
    'until false; do cat body.html; done 2>/dev/null | cat',
    'if cat body.html; then :; fi', // 조건 명령의 출력도 공개
    'while read -r l; do echo "$l"; done < body.html',
  ]) assert.deepEqual(check(CURL, cmd), [body(2)], cmd);
  assert.deepEqual(check(CURL, 'for x in a; do', '  cat body.html', 'done | cat'), [body(2)]);
  assert.deepEqual(check(CURL, 'if true; then', '  cat body.html', 'fi'), [body(3)]); // 로그에 바로 닿으면 안쪽 줄
  // 통과: 명령 전체의 폐기·크기 측정
  for (const cmd of [
    'if true; then cat body.html; fi > /dev/null',
    'for x in a; do cat body.html; done | wc -c',
    'while true; do head body.html; done &> /dev/null',
    'until false; do cat body.html; done | wc -c',
    'case "$x" in a) cat body.html;; b) head body.html;; esac > /dev/null',
    'cat body.html | if true; then wc -c; fi',
    'cat body.html | while read -r l; do n=1; done',
    'if true; then cat body.html; else head body.html; fi | wc -c',
    'if true; then cat body.html; fi > copy.txt',
  ]) assert.deepEqual(check(CURL, cmd), [], cmd);
  assert.deepEqual(check(CURL, 'for x in a; do', '  cat body.html', 'done | wc -c'), []);
  assert.deepEqual(check(CURL, 'if true; then', '  cat body.html', 'fi > /dev/null'), []);
  assert.deepEqual(check(CURL, 'if true; then cat body.html; fi > copy.txt', 'cat copy.txt'), [body(3, 'copy.txt')]);
  // 명령 치환 안의 복합 명령
  assert.deepEqual(check(CURL, 'x=$(if true; then cat body.html; fi)', 'echo "$x"'), [body(3)]);
  assert.deepEqual(check(CURL, 'x=$(for f in a; do cat body.html; done | wc -c)', 'echo "$x"'), []);
  assert.deepEqual(check(CURL, 'x=$(if true; then cat body.html; fi > /dev/null)', 'echo "$x"'), []);
  // 중첩: 안쪽 if의 출력도 바깥 반복문의 파이프를 따른다
  assert.deepEqual(check(CURL, 'for x in a; do if true; then cat body.html; fi; done | wc -c'), []);
  assert.deepEqual(check(CURL, 'for x in a; do if true; then cat body.html; fi; done | cat'), [body(2)]);
  // 반복문: 뒤쪽 대입이 다음 반복의 앞 명령에 닿는다
  assert.deepEqual(check(CURL, 'for i in 1 2; do', '  echo "$v"', '  v=$(cat body.html)', 'done'), [body(3)]);
});

// ---- ⑤ 파이프라인의 각 명령은 하위 셸: 그 안의 대입은 밖에 남지 않는다 ----

test('반례: 파이프에 참여한 그룹·명령의 변수 변경은 바깥에 남지 않는다', () => {
  // 위반: 원래 본문 값이 그대로 남는다
  assert.deepEqual(check(CURL, 'v=$(cat body.html)', '{ v=safe; } | wc -c', 'echo "$v"'), [body(4)]);
  assert.deepEqual(check(CURL, 'v=$(cat body.html)', 'echo x | { v=safe; }', 'echo "$v"'), [body(4)]);
  assert.deepEqual(check(CURL, 'v=$(cat body.html)', 'echo x | while read -r v; do :; done', 'echo "$v"'), [body(4)]);
  assert.deepEqual(check(CURL, 'v=$(cat body.html)', 'echo x | v=safe', 'echo "$v"'), [body(4)]);
  // 통과: 파이프 안의 대입은 밖에서 보이지 않는다
  assert.deepEqual(check(CURL, '{ v=$(cat body.html); } | wc -c', 'echo "$v"'), []);
  assert.deepEqual(check(CURL, 'cat body.html | while read -r l; do v="$l"; done', 'echo "$v"'), []);
  assert.deepEqual(check(CURL, 'cat body.html | { read -r v; }', 'echo "$v"'), []);
  // 짝: 독립 중괄호 그룹·반복문의 대입은 바깥에 남는다
  assert.deepEqual(check(CURL, 'v=$(cat body.html)', '{ v=safe; }', 'echo "$v"'), []);
  assert.deepEqual(check(CURL, '{ v=$(cat body.html); }', 'echo "$v"'), [body(3)]);
  assert.deepEqual(check(CURL, 'while read -r l; do v="$l"; done < body.html', 'echo "$v"'), [body(3)]);
  // 파이프 안에서 받은 파일은 하위 셸이어도 남는다(파일 시스템)
  assert.deepEqual(check('curl -s -o body.html "$u" | wc -c', 'cat body.html'), [body(2)]);
});

// ---- 검수 반례(수정 5회차): 표준 입력 통로의 상속·소비와 >(...) ----

const RB = (cmds, want) => { for (const c of cmds) assert.deepEqual(check(CURL, ...[c].flat()), want, [c].flat().join(' ⏎ ')); };

test('반례: 명령 치환은 그룹·하위 셸의 표준 입력을 물려받는다', () => {
  // 위반: 물려받은 본문을 찍는다
  RB([
    'cat body.html | { echo "$(cat)"; }',
    '(echo "$(head)") < body.html',
    'cat body.html | { b=$(cat); echo "$b"; }',
    'cat body.html | { echo "$(cat)" >> "$GITHUB_STEP_SUMMARY"; } >/dev/null',
    'cat body.html | ( printf "%s" "$(tail -n 5)" )',
    '{ echo "`cat`"; } < body.html',
    'cat body.html | { x=$(cat | head -c 10); echo "$x"; }',
    'cat body.html | { echo "$(cat)" >&2; } > /dev/null',
    'cat body.html | { export b="$(cat)"; echo "$b"; }',
    'cat body.html | { cat <<EOF\n$(cat)\nEOF\n}'.split('\n'),
    'cat body.html | { echo "$( (cat) )"; }',
    'cat body.html | { read -r first; echo "$first"; }',
  ], [body(2)]);
  assert.deepEqual(check(CURL, '{ v=$(cat); } < body.html', 'echo "$v"'), [body(3)]);
  // 통과: 크기만 재거나 펼친 값을 찍지 않는다
  RB([
    'cat body.html | { n=$(wc -c); echo "$n"; }',
    '{ n=$(wc -c); echo "$n"; } < body.html',
    'cat body.html | { echo "$(cat)" > /dev/null; }',
    'cat body.html | { b=$(cat); echo "${#b}"; }',
    'cat body.html | ( echo "$(wc -c)" )',
    'cat notes.txt | { echo "$(cat)"; }',
    'cat body.html | echo "$(echo ok)"',
  ], []);
});

test('반례: eval·bash -c·sh -c 안 명령은 바깥 표준 입력을 물려받는다', () => {
  RB([
    'cat body.html | bash -c "head"',
    'bash -c "cat" < body.html',
    'cat body.html | eval cat',
    "cat body.html | sh -c 'x=$(cat); echo \"$x\"'",
    "eval 'head -c 10' < body.html",
    'cat body.html | timeout 5 bash -c cat',
    "cat body.html | bash -c 'cat >> \"$GITHUB_STEP_SUMMARY\"' > /dev/null",
    'cat body.html | { bash -c "cat"; }',
    "bash -c 'bash -c cat' < body.html",
    'cat body.html | bash',
  ], [body(2)]);
  RB([
    'cat body.html | sh -c "wc -c"',
    'bash -c "cat > /dev/null" < body.html',
    'cat body.html | eval wc -c',
    "cat body.html | bash -c 'cat | wc -c'",
    "cat body.html | bash -c 'n=$(wc -c); echo \"$n\"'",
    'cat notes.txt | bash -c "cat"',
  ], []);
});

test('반례: 그룹 안 명령들은 표준 입력 하나를 차례로 소비한다', () => {
  // 통과: 앞 명령이 끝까지 읽어 뒤 명령에 남은 본문이 없다
  RB([
    'cat body.html | { wc -c; cat; }',
    'cat body.html | (wc -c; head)',
    'cat body.html | { cat >/dev/null; cat; }',
    'cat body.html | { n=$(wc -c); cat; }',
    '{ wc -c; cat; } < body.html',
    'cat body.html | { md5sum; cat; }',
    'cat body.html | { sort > /dev/null; head; }',
    'cat body.html | { bash -c "wc -c"; cat; }',
    'cat body.html | { wc -c -; cat; }',
    'cat body.html | { ( wc -c ); cat; }',
    'cat body.html | { tr a b > /dev/null; cat; }',
    'cat body.html | { wc -c && cat; }',
    ['cat body.html | {', '  wc -c', '  cat', '}'],
  ], []);
  // 위반: 앞 명령이 입력을 읽지 않거나 일부만 읽거나, 실행이 확정되지 않았다
  RB([
    'cat body.html | { wc -c notes; cat; }',
    'cat body.html | { echo x; cat; }',
    'cat body.html | { rm -f x; cat; }',
    'cat body.html | { head -c 10 > /dev/null; cat; }',
    'cat body.html | { read -r l; cat; }',
    'cat body.html | { [ -n "$x" ] && wc -c; cat; }',
    'cat body.html | { cat; wc -c; }',
    'cat body.html | { cat notes.txt > /dev/null; cat; }',
    'cat body.html | { wc -c < notes.txt; cat; }',
    'cat body.html | { x=$(echo hi); cat; }',
    'cat body.html | { grep -q a; cat; }',
    'cat body.html | { if [ -n "$x" ]; then wc -c; fi; cat; }',
  ], [body(2)]);
});

test('반례: >(...)는 안 명령이 실제로 공개할 때만 위반', () => {
  // 통과: 안 명령이 크기만 재거나 폐기한다
  RB([
    'cat body.html > >(wc -c)',
    'head body.html > >(cat >/dev/null)',
    'cat body.html | tee >(wc -c) >/dev/null',
    'cat body.html | tee >(wc -c) >(md5sum) > /dev/null',
    'cat body.html | tee >(head) | wc -c', // 안 명령의 표준 출력은 tee의 파이프(wc)로
    'cat body.html 2>&1 > >(wc -c)',
    'cat body.html > >(cat > copy.txt)',
    'echo x > >(cat)',
  ], []);
  // 위반: 안 명령이 본문을 로그·요약·표준 오류로 낸다
  RB([
    'cat body.html > >(head)',
    'cat body.html > >(tee /dev/null)',
    'cat body.html | tee >(cat) > /dev/null',
    'cat body.html > >(cat >&2)',
    'cat body.html > >(tee -a "$GITHUB_STEP_SUMMARY" > /dev/null)',
    'echo x > >(cat body.html)',
    'cat body.html 2> >(cat) >&2',
    'cat body.html | tee >(head) | cat',
    'cp body.html >(cat)',
    'cat body.html > >(wc -c; cat body.html)',
  ], [body(2)]);
  assert.deepEqual(check(CURL, 'cat body.html > >(cat > copy.txt)', 'cat copy.txt'), [body(3, 'copy.txt')]);
});

// ---- 실제 워크플로 ----

test('실제 .github/workflows: 결과가 PENDING_PM_PR과 정확히 같다', () => {
  const dir = '.github/workflows';
  const files = readdirSync(dir).filter((f) => /\.ya?ml$/.test(f)).sort();
  assert.ok(files.includes('deploy-cf.yml'));
  const workflows = Object.fromEntries(files.map((f) => [f, readFileSync(join(dir, f), 'utf8')]));
  assert.deepEqual(publicLogProblems(workflows), PENDING_PM_PR);
});
