// 공개 로그 규칙(docs/ORCH_MANUAL.md '## 공개 로그 규칙')의 워크플로 본문 검사.
// .github/workflows/*.yml은 읽기만 한다. curl로 받은 응답 파일을 로그에 찍는 줄과 옛 빈 데이터 문구를 잡는다.
//
// 정규식 한 줄 대조 대신 작은 셸 해석기를 쓴다: 따옴표(안의 ; | & # 공백은 글자), 따옴표 밖 주석,
// 명령 치환 $(...)·`...`, 파이프, 리다이렉트(<, >, >&2, 2>, &>)를 구분해 명령 단위로 본다.
// 응답 파일 내용이 어디로 흘러가는지 따라가서 로그(표준 출력·표준 오류·단계 요약)에 닿을 때만 위반이다.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';

const OLD_EMPTY_WORDING = '예시 ' + '값';

// 파일 내용을 읽어 표준 출력으로 내는 명령(인자 또는 < 입력).
const READERS = new Set([
  'head', 'cat', 'tail', 'sed', 'less', 'more', 'tee', 'awk', 'gawk', 'mawk', 'jq', 'yq', 'grep', 'egrep', 'fgrep', 'rg',
  'strings', 'xxd', 'od', 'hexdump', 'nl', 'tac', 'rev', 'cut', 'sort', 'uniq', 'fold', 'fmt', 'column', 'base64',
  'iconv', 'diff', 'paste', 'expand', 'pr', 'zcat', 'bat',
]);
// 인자를 그대로 출력하는 명령.
const ECHOERS = new Set(['echo', 'printf']);
// 입력을 읽어도 내용을 출력하지 않는 명령(크기·해시·존재 확인·삭제).
const SILENT = new Set([
  'wc', 'md5sum', 'sha1sum', 'sha224sum', 'sha256sum', 'sha384sum', 'sha512sum', 'b2sum', 'cksum',
  'rm', 'true', ':', 'test', '[', '[[', 'cmp', 'stat', 'file', 'ls', 'du', 'mkdir', 'touch',
]);
const KEYWORDS = new Set(['if', 'then', 'else', 'elif', 'fi', 'do', 'done', 'while', 'until', '!', '{', '}', 'time']);
const PREFIX_COMMANDS = new Set(['sudo', 'command', 'exec', 'nohup', 'builtin', 'env']);
// 로그로 보이는 리다이렉트 대상.
const PUBLIC_TARGET = /^\/dev\/(?:stdout|stderr|tty|fd\/[12])$|^\/proc\/self\/fd\/[12]$|GITHUB_STEP_SUMMARY/;
// curl 짧은 옵션 중 값을 받는 것(-o 포함). 묶음(-so 파일)에서 이 글자 뒤는 값이다.
const CURL_SHORT_WITH_VALUE = new Set('AbcCdDeEFHKmoPQrtTuUwxXyYz'.split(''));
const CURL_LONG_WITH_VALUE = new Set([
  '--data', '--data-raw', '--data-binary', '--data-urlencode', '--header', '--write-out', '--max-time', '--url',
  '--user', '--request', '--form', '--user-agent', '--cookie', '--connect-timeout', '--retry', '--retry-delay',
  '--referer', '--proxy', '--cacert', '--cert', '--key', '--resolve', '--output-dir', '--config',
]);
const SUB = '\u0000';

// ---- 줄 나누기 ----

// 주석 줄이 아닌 줄을 줄 끝 백슬래시 기준으로 합친다. 셸처럼 '\'+개행만 없애고 공백은 넣지 않는다.
// 이어지는 줄의 앞 들여쓰기는 시작 줄의 들여쓰기만큼만 걷어낸다(YAML 블록 들여쓰기). line은 시작 줄 번호.
function logicalLines(body) {
  const raw = body.replace(/\r/g, '').split('\n');
  const out = [];
  let cur = null;
  for (let i = 0; i < raw.length; i++) {
    let line = raw[i];
    if (cur === null && line.trim().startsWith('#')) continue;
    const cont = /(?:^|[^\\])(?:\\\\)*\\$/.test(line);
    if (cont) line = line.slice(0, -1);
    if (cur === null) {
      const indent = line.match(/^\s*/)[0].length;
      // YAML 키 접두사(run: · - run:)는 셸 본문이 아니다.
      cur = { line: i + 1, indent, text: line.replace(/^(\s*)(?:-\s+)?[A-Za-z_][\w.-]*:(?=\s|$)/, '$1') };
    } else {
      const lead = line.match(/^\s*/)[0].length;
      cur.text += line.slice(Math.min(lead, cur.indent));
    }
    if (!cont) {
      out.push(cur);
      cur = null;
    }
  }
  if (cur !== null) out.push(cur);
  return out;
}

// ---- 셸 해석 ----
// 결과: 명령 목록(list) = 파이프라인 배열, 파이프라인 = 단계(stage) 배열.
// 단계 = { words, redirs: [{fd, op, target}], subs: [list...] }. 낱말 안의 명령 치환은 \0번호\0 자리표시.

function parseShell(src) {
  let i = 0;
  const newStage = () => ({ words: [], redirs: [], subs: [] });
  function parseList(term) {
    const pipelines = [];
    let pipeline = [];
    let stage = newStage();
    let word = null;
    let pendingRedir = null;
    let depth = 0;
    const endWord = () => {
      if (word === null) return;
      if (pendingRedir) {
        stage.redirs.push({ ...pendingRedir, target: word });
        pendingRedir = null;
      } else stage.words.push(word);
      word = null;
    };
    const endStage = () => {
      endWord();
      pendingRedir = null;
      if (stage.words.length || stage.redirs.length || stage.subs.length) pipeline.push(stage);
      stage = newStage();
    };
    const endPipeline = () => {
      endStage();
      if (pipeline.length) pipelines.push(pipeline);
      pipeline = [];
    };
    const addSub = (list) => {
      stage.subs.push(list);
      word = (word ?? '') + `${SUB}${stage.subs.length - 1}${SUB}`;
    };
    const startRedir = (fd, op) => {
      endWord();
      pendingRedir = { fd, op };
    };
    while (i < src.length) {
      const c = src[i];
      if (term === '`' && c === '`') { i++; break; }
      if (term === ')' && c === ')' && depth === 0) { i++; break; }
      if (c === '\\') { word = (word ?? '') + (src[i + 1] ?? ''); i += 2; continue; }
      if (c === "'") {
        const j = src.indexOf("'", i + 1);
        const end = j < 0 ? src.length : j;
        word = (word ?? '') + src.slice(i + 1, end);
        i = end + 1;
        continue;
      }
      if (c === '"') {
        i++;
        word = word ?? '';
        while (i < src.length && src[i] !== '"') {
          const d = src[i];
          if (d === '\\' && i + 1 < src.length) {
            const n = src[i + 1];
            word += '$`"\\'.includes(n) ? n : `\\${n}`;
            i += 2;
          } else if (d === '$' && src[i + 1] === '(') {
            i += 2;
            addSub(parseList(')'));
          } else if (d === '`') {
            i++;
            addSub(parseList('`'));
          } else {
            word += d;
            i++;
          }
        }
        i++;
        continue;
      }
      if (c === '$' && src[i + 1] === '(') { i += 2; addSub(parseList(')')); continue; }
      if (c === '`') { i++; addSub(parseList('`')); continue; }
      if (c === '#' && word === null) {
        // 따옴표 밖, 낱말 첫 글자의 #부터 줄 끝까지는 주석이다.
        const j = src.indexOf('\n', i);
        i = j < 0 ? src.length : j;
        continue;
      }
      if (c === '\n') { endPipeline(); i++; continue; }
      if (/\s/.test(c)) { endWord(); i++; continue; }
      if (c === '&' && src[i + 1] === '>') {
        let op = '&>';
        i += 2;
        if (src[i] === '>') { op += '>'; i++; }
        startRedir(null, op);
        continue;
      }
      if (c === '|' && src[i + 1] !== '|') {
        endStage();
        i += src[i + 1] === '&' ? 2 : 1;
        continue;
      }
      if (c === ';' || c === '&' || c === '|') {
        endPipeline();
        i += src[i + 1] === c ? 2 : 1;
        continue;
      }
      if (c === '(') { depth++; endPipeline(); i++; continue; }
      if (c === ')') { depth = Math.max(0, depth - 1); endPipeline(); i++; continue; }
      if (c === '<' || c === '>') {
        let fd = null;
        if (word !== null && /^\d+$/.test(word) && !pendingRedir) { fd = word; word = null; }
        let op = c;
        i++;
        while (src[i] === '<' || src[i] === '>') { op += src[i]; i++; }
        if (src[i] === '&') { op += '&'; i++; } else if (src[i] === '|' && op === '>') { op += '|'; i++; }
        if (op.startsWith('<<') && src[i] === '-') { op += '-'; i++; }
        startRedir(fd, op);
        continue;
      }
      word = (word ?? '') + c;
      i++;
    }
    endPipeline();
    return pipelines;
  }
  return parseList(null);
}

// 키워드·접두 명령·변수 대입을 걷어내고 명령 이름과 인자를 정한다.
function normalize(stage) {
  const words = [...stage.words];
  const assigns = [];
  let loopHeader = false;
  for (;;) {
    const w = words[0];
    if (w === undefined) break;
    if (KEYWORDS.has(w)) { words.shift(); continue; }
    if (w === 'for' || w === 'case' || w === 'select') { loopHeader = true; break; }
    const m = /^([A-Za-z_][A-Za-z0-9_]*)\+?=(.*)$/s.exec(w);
    if (m) { assigns.push({ name: m[1], value: m[2] }); words.shift(); continue; }
    if (PREFIX_COMMANDS.has(w)) { words.shift(); continue; }
    break;
  }
  const name = loopHeader || !words.length ? '' : words[0].split('/').pop();
  return { name, args: loopHeader ? [] : words.slice(1), assigns, redirs: stage.redirs, subs: stage.subs };
}

// curl -o/--output, wget -O/--output-document 의 파일 이름.
function downloadTargets(name, args) {
  const out = [];
  if (name === 'curl') {
    for (let k = 0; k < args.length; k++) {
      const w = args[k];
      if (w === '--output') { if (k + 1 < args.length) out.push(args[++k]); continue; }
      if (w.startsWith('--output=')) { out.push(w.slice('--output='.length)); continue; }
      if (CURL_LONG_WITH_VALUE.has(w)) { k++; continue; }
      if (/^-[^-]/.test(w)) {
        for (let j = 1; j < w.length; j++) {
          if (!CURL_SHORT_WITH_VALUE.has(w[j])) continue;
          const rest = w.slice(j + 1);
          const val = rest || args[++k];
          if (w[j] === 'o' && val !== undefined) out.push(val);
          break;
        }
      }
    }
  } else if (name === 'wget') {
    for (let k = 0; k < args.length; k++) {
      const w = args[k];
      if (w === '--output-document') { if (k + 1 < args.length) out.push(args[++k]); continue; }
      if (w.startsWith('--output-document=')) { out.push(w.slice('--output-document='.length)); continue; }
      if (/^-[^-]/.test(w)) {
        const j = w.indexOf('O');
        if (j > 0) { const val = w.slice(j + 1) || args[++k]; if (val !== undefined) out.push(val); }
      }
    }
  }
  return out.filter((f) => f !== '/dev/null' && f !== '-' && f !== '');
}

function isSilent(st) {
  if (SILENT.has(st.name)) return true;
  if (['grep', 'egrep', 'fgrep', 'rg'].includes(st.name)) {
    return st.args.some((a) => /^--(?:quiet|silent|count|files-with(?:out)?-matches)$/.test(a) || /^-[A-Za-z]*[qclL]/.test(a));
  }
  if (st.name === 'sed') return st.args.some((a) => a.startsWith('--in-place') || /^-[a-zA-Z]*i/.test(a));
  return false;
}

// 표준 출력이 파일로 가는 마지막 리다이렉트(없으면 null).
function stdoutRedirect(redirs) {
  let found = null;
  for (const r of redirs) {
    const toStdout = r.fd === null || r.fd === '1';
    if ((['>', '>>', '>|'].includes(r.op) && toStdout) || r.op === '&>' || r.op === '&>>') found = r;
    else if (r.op === '>&' && toStdout && !/^(?:\d+|-)$/.test(r.target)) found = r;
  }
  return found;
}

const union = (into, from) => { for (const x of from ?? []) into.add(x); return into; };

function taint(map, key, origins) {
  if (!origins.size) return;
  if (!map.has(key)) map.set(key, new Set());
  union(map.get(key), origins);
}

// 낱말에 섞인 오염(명령 치환 결과·오염된 변수)의 출처 파일들.
function wordOrigins(word, subOut, ctx) {
  const o = new Set();
  for (const m of word.matchAll(/\u0000(\d+)\u0000/g)) union(o, subOut[Number(m[1])]);
  for (const [v, origins] of ctx.vars) {
    if (new RegExp(`\\$\\{?${v}(?![A-Za-z0-9_])`).test(word)) union(o, origins);
  }
  return o;
}

function evalStage(stage, input, ctx) {
  const st = normalize(stage);
  const subOut = st.subs.map((l) => evalList(l, ctx));
  for (const a of st.assigns) taint(ctx.vars, a.name, wordOrigins(a.value, subOut, ctx));
  for (const f of downloadTargets(st.name, st.args)) taint(ctx.files, f, new Set([f]));
  if ((st.name === 'echo' || st.name === 'printf') && st.args.some((a) => a.includes(OLD_EMPTY_WORDING))) ctx.oldWording = true;

  const out = new Set();
  const fileOrigins = (f) => ctx.files.get(f);
  if (!st.name) {
    // $(< 파일) 처럼 명령 없이 입력만 있는 경우.
    for (const r of st.redirs) if (r.op === '<') union(out, fileOrigins(r.target));
  } else if (!isSilent(st)) {
    if (READERS.has(st.name)) {
      if (st.name !== 'tee') for (const a of st.args) union(out, fileOrigins(a));
      for (const r of st.redirs) {
        if (r.op === '<') union(out, fileOrigins(r.target));
        if (r.op === '<<<') union(out, wordOrigins(r.target, subOut, ctx));
      }
    }
    if (ECHOERS.has(st.name)) for (const a of st.args) union(out, wordOrigins(a, subOut, ctx));
    union(out, input);
    if (st.name === 'tee') for (const a of st.args) if (!a.startsWith('-')) taint(ctx.files, a, out);
    if (st.name === 'cp' || st.name === 'mv') {
      const files = st.args.filter((a) => !a.startsWith('-'));
      const dest = files.pop();
      if (dest !== undefined) for (const s of files) taint(ctx.files, dest, fileOrigins(s) ?? new Set());
    }
  }
  const r = stdoutRedirect(st.redirs);
  // curl 표준 출력(응답 본문)을 > 파일로 받으면 그 파일도 응답 파일이다.
  if (r && st.name === 'curl' && r.target !== '/dev/null' && !PUBLIC_TARGET.test(r.target)) {
    taint(ctx.files, r.target, new Set([r.target]));
  }
  if (r) {
    if (PUBLIC_TARGET.test(r.target)) union(ctx.printed, out);
    else if (r.target !== '/dev/null') taint(ctx.files, r.target, out);
    return new Set();
  }
  return out;
}

// 목록의 표준 출력으로 나가는 오염 출처. 파이프 중간 단계 출력은 다음 단계 입력으로만 간다.
function evalList(list, ctx) {
  const out = new Set();
  for (const pipeline of list) {
    let flow = new Set();
    for (const stage of pipeline) flow = evalStage(stage, flow, ctx);
    union(out, flow);
  }
  return out;
}

const size = (ctx) => [...ctx.files.values(), ...ctx.vars.values()].reduce((n, s) => n + s.size + 1, 0);

export function publicLogProblems(workflows) {
  const problems = [];
  for (const [name, body] of Object.entries(workflows)) {
    const lines = logicalLines(body).map((l) => ({ ...l, list: parseShell(l.text) }));
    const ctx = { files: new Map(), vars: new Map(), printed: new Set(), oldWording: false };
    // 응답 파일·파생 파일·변수 오염은 줄 순서와 상관없이(반복문 포함) 모두 모일 때까지 돈다.
    for (let before = -1; before !== size(ctx);) {
      before = size(ctx);
      for (const l of lines) evalList(l.list, ctx);
    }
    for (const l of lines) {
      ctx.printed = new Set();
      ctx.oldWording = false;
      union(ctx.printed, evalList(l.list, ctx));
      if (ctx.oldWording) problems.push(`${name}:${l.line} 옛 빈 데이터 문구`);
      for (const f of ctx.printed) problems.push(`${name}:${l.line} 응답 본문 출력 (${f})`);
    }
  }
  return problems;
}

// ---- 가짜 워크플로 문자열로 경계 검사 ----

const wf = (...lines) => lines.join('\n');
const check = (body) => publicLogProblems({ 'fake.yml': body });
const BODY2 = ['fake.yml:2 응답 본문 출력 (body.html)'];
const CURL = '  curl -s -o body.html "$u"';

test('③ curl -o /dev/null -w 상태 코드와 echo "$code $p"만 있으면 통과', () => {
  assert.deepEqual(check(wf(
    'run: |',
    "  code=$(curl -s -o /dev/null -w '%{http_code}' \"$base$p\")",
    '  echo "$code $p"',
  )), []);
});

test('④ curl -o body.html 뒤 rm -f body.html·wc -c만 있으면 통과', () => {
  assert.deepEqual(check(wf(
    CURL,
    '  wc -c body.html',
    '  rm -f body.html',
  )), []);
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
  assert.deepEqual(check(wf(
    'run: |',
    `  echo "DATABASE_URL 없음 — ${OLD_EMPTY_WORDING}으로 표시"`,
  )), ['fake.yml:2 옛 빈 데이터 문구']);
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
  )), ['fake.yml:5 응답 본문 출력 (body.html)']);
});

test('⑭ 한 줄 if/for 안과 파이프 뒤의 curl -o도 모은다', () => {
  assert.deepEqual(check(wf(
    '  if true; then curl -s -o a.html "$u"; fi',
    '  for u in x y; do curl -s -o b.html "$u"; done',
    '  printf x | curl -s -o c.html -d @- "$u"',
    '  head a.html',
    '  cat b.html',
    '  tail c.html',
  )), [
    'fake.yml:4 응답 본문 출력 (a.html)',
    'fake.yml:5 응답 본문 출력 (b.html)',
    'fake.yml:6 응답 본문 출력 (c.html)',
  ]);
});

test('⑮ 줄 연속 문자로 curl과 -o body.html이 두 줄로 나뉘어도 잡힌다', () => {
  assert.deepEqual(check(wf(
    'run: |',
    '  curl -s \\',
    '    -o body.html "$u"',
    '  head body.html',
  )), ['fake.yml:4 응답 본문 출력 (body.html)']);
});

test('⑮ 출력 줄이 줄 연속으로 나뉘면 시작 줄 번호를 쓴다', () => {
  assert.deepEqual(check(wf(CURL, '  head -c 800 \\', '    body.html')), BODY2);
});

test('URL 안의 cat 같은 낱말은 출력 명령으로 보지 않는다', () => {
  assert.deepEqual(check(wf('  curl -s -o body.html "$base/cat/body.html"')), []);
});

// ---- 검수 반례와 같은 종류의 경우 ----

test('출력 명령 인자의 따옴표 안 ; | & 는 명령 구분자가 아니다', () => {
  for (const cmd of [
    "sed -n '1,20p;21q' body.html",
    "sed 's|x|y|g' body.html",
    "sed -e 's/a/b/' -e 's&c&d&' body.html",
    "awk -F'|' '{print $1; print $2}' body.html",
    'grep -E "a|b;c" body.html',
    "head -n \"$(echo 5)\" body.html",
  ]) {
    assert.deepEqual(check(wf(CURL, `  ${cmd}`)), BODY2, cmd);
  }
});

test('따옴표 안 공백이 있는 파일 이름도 통째로 모으고 출력을 잡는다', () => {
  assert.deepEqual(check(wf('  curl -o "body file" "$u"', '  cat "body file"')), ['fake.yml:2 응답 본문 출력 (body file)']);
  assert.deepEqual(check(wf("  curl --output 'a b' \"$u\"", "  head 'a b'")), ['fake.yml:2 응답 본문 출력 (a b)']);
  assert.deepEqual(check(wf('  curl --output="c d" "$u"', '  tail c\\ d')), ['fake.yml:2 응답 본문 출력 (c d)']);
  // 이름의 앞부분만 같은 다른 파일은 아니다.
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
  assert.deepEqual(check(wf('  curl -s -o body.\\', '  html "$u"', '  cat body.html')), ['fake.yml:3 응답 본문 출력 (body.html)']);
  // 백슬래시 앞 공백은 그대로 남아 낱말이 나뉜다.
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
  // 따옴표 안의 #, 낱말 가운데 #는 주석이 아니다.
  assert.deepEqual(check(wf(`  echo "# ${OLD_EMPTY_WORDING}"`)), ['fake.yml:1 옛 빈 데이터 문구']);
  assert.deepEqual(check(wf(CURL, '  head body.html # 앞부분만')), BODY2);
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
  assert.deepEqual(check(wf(CURL, '  b=$(cat body.html)', '  echo "$b"')), ['fake.yml:3 응답 본문 출력 (body.html)']);
  assert.deepEqual(check(wf(CURL, '  b="$(< body.html)"', '  echo "::error::${b}"')), ['fake.yml:3 응답 본문 출력 (body.html)']);
  assert.deepEqual(check(wf(CURL, '  head -c 800 body.html > snippet.txt', '  cat snippet.txt')), ['fake.yml:3 응답 본문 출력 (body.html)']);
  assert.deepEqual(check(wf(CURL, '  cp body.html copy.html', '  tail copy.html')), ['fake.yml:3 응답 본문 출력 (body.html)']);
  assert.deepEqual(check(wf('  curl -s "$u" > body.html', '  head body.html')), BODY2);
  // 변수에 크기만 담으면 통과.
  assert.deepEqual(check(wf(CURL, '  b=$(wc -c < body.html)', '  echo "$b"')), []);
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
