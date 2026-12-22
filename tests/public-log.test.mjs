// 워크플로가 외부 응답 본문을 공개 Actions 로그에 찍는 줄을 잡는 오프라인 검사.
// bash 해석기가 아니라 흔한 실수를 잡는 줄 단위 패턴 검사다(경계 ①~⑮ + echo '옛 빈 데이터 문구').
// 범위 밖: 파일 디스크립터 복제·추가 FD(>&3, 3>, 4>&2), 표준 입력의 부분 읽기·소비 추적
// (read·mapfile·readarray·dd·head -n 0 등 옵션 해석), 분기·반복별 변수 추적, 셸 함수 인자,
// eval·bash -c·sh -c 안쪽, 프로세스 치환 <(…)·>(…), 그룹 { }·( )의 입력 공유, sed w 명령,
// 경로 표기 정규화(tmp//body, tmp/./body), uniq IN OUT처럼 위치 인자로 출력 파일을 주는 형태는
// 읽기 명령으로 본다(과잉 탐지 허용), 목록에 없는 변환 명령(iconv·column·strings·hexdump·python 등).
// curl 파이프 뒤 명령의 리다이렉션 파일, --output-dir·-D(헤더 저장)·--remote-name-all, exec 리다이렉션.
// 또 범위 밖(이번에도 지원하지 않음): /dev/stderr·/dev/fd/N 으로 저장, 명령 이름보다 앞에 쓴 리다이렉션,
// 백슬래시로 이스케이프한 연산자(\>), >|, 한 명령의 복수 stdout 리다이렉션 우선순위,
// -o 또는 tee 로 요약 파일($GITHUB_STEP_SUMMARY)에 쓰기, 그 밖의 셸 이스케이프 해석. 이들만으로 FAIL하지 않는다.
// 지원: 짧은 옵션 묶음(-so, -obody, -sO)과 curl 자신의 표준 출력 리다이렉션(> >> &> 1>),
// -o -·/dev/stdout(옵션과 리다이렉션 모두), $GITHUB_STEP_SUMMARY(중괄호·따옴표 표기 포함)로 쓰기,
// 따옴표·붙여 쓴 리다이렉션(>"f", 주소>f). 인용은 한 줄 규칙: 작은따옴표 안은 그대로,
// 그 밖과 큰따옴표 안은 백슬래시 쌍을 먼저 소비하며 이스케이프되지 않은 따옴표만 상태를 바꾼다(quoteStep 한 곳).
// 또 공개 로그 예외가 남아 있으면(PENDING_PM_PR·매뉴얼 표시 문장) 로드맵 0.18이 done/na일 수 없다(securityStatusProblems).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';

const OUT_CMDS = new Set(['head', 'cat', 'tail', 'sed', 'less', 'more', 'tee', 'tac', 'nl', 'awk', 'grep',
  'tr', 'cut', 'sort', 'uniq', 'rev', 'fold', 'jq', 'base64', 'xxd', 'od']);
const KEYWORDS = new Set(['if', 'then', 'do', 'else', 'elif', 'while', 'until', '!', '{', '}', 'time']);
const SAFE_SINK = new Set(['wc', 'rm', 'cksum', 'md5sum', 'sha256sum', 'true', ':']);
const PRINT_CMDS = new Set(['echo', 'printf']);
const OLD_EMPTY = '예시 값';

// YAML `run:`·`- run:` 접두사를 떼고 실제 명령만 남긴다. 블록 시작(`run: |`)은 빈 줄,
// 한 줄 전체가 따옴표 스칼라(`run: "cat a"`)면 따옴표를 벗긴다. 그 밖의 줄은 그대로.
function stripRun(text) {
  const m = /^\s*(?:-\s+)?run:(?:\s+(.*))?$/.exec(text);
  if (!m) return text;
  const rest = (m[1] ?? '').trim();
  if (/^[|>][-+]?\d*(\s+#.*)?$/.test(rest)) return '';
  const q = /^(["'])(.*)\1$/.exec(rest);
  return q ? q[2] : rest;
}

// 주석이 아닌 줄을 줄 끝 백슬래시로 이어 합친다. [{ text, line }] (line은 시작 줄)
function logicalLines(body) {
  const raw = body.split(/\r?\n/);
  const out = [];
  for (let i = 0; i < raw.length; i++) {
    if (/^\s*#/.test(raw[i])) continue;
    let text = stripRun(raw[i]);
    const start = i + 1;
    while (/\\\s*$/.test(text) && i + 1 < raw.length) {
      text = text.replace(/\\\s*$/, ' ') + raw[++i].trim();
    }
    out.push({ text, line: start });
  }
  return out;
}

// 인용 경계와 소비 길이를 정하는 단 하나의 함수(segments·tokenize 공용).
// 작은따옴표 안은 그대로(백슬래시도 글자). 그 밖과 큰따옴표 안은 백슬래시 쌍(\x)을 먼저 2글자로 소비한다.
// 따라서 홀수 개 백슬래시 뒤의 "는 글자이고, 이스케이프되지 않은 따옴표만 상태를 바꾼다.
// 반환: { len: 소비 글자 수(1 또는 2), q: 소비 뒤 따옴표 상태 }
function quoteStep(s, i, q) {
  const ch = s[i];
  if (q === "'") return { len: 1, q: ch === "'" ? null : q };
  if (ch === '\\' && i + 1 < s.length) return { len: 2, q };
  if (q === '"') return { len: 1, q: ch === '"' ? null : q };
  return { len: 1, q: ch === '"' || ch === "'" ? ch : null };
}

// 따옴표 밖 리다이렉션 연산자(긴 것 먼저)
const OP_RE = /&>>|&>|>>|>|<<<|<<-?|</y;

// 단어로 나눈다(따옴표 안의 공백은 유지, 따옴표는 벗긴다). [{ w, q }]
// 따옴표 밖 연산자는 { w: 연산자, q: false, op, fd } 토큰으로 따로 뗀다(fd는 바로 앞 숫자만 단어, 없으면 '').
function tokenize(s) {
  const toks = [];
  let w = '', q = null, quoted = false, has = false, lit = false;
  const push = () => {
    if (has) toks.push({ w, q: quoted, lit });
    w = ''; quoted = false; has = false; lit = false;
  };
  for (let i = 0; i < s.length;) {
    const ch = s[i];
    const st = quoteStep(s, i, q);
    if (st.len === 2) {
      const e = s[i + 1];
      if (e === '$') lit = true; // 이스케이프한 $ 는 변수 확장이 아님
      w += q === '"' && !'"\\$`'.includes(e) ? ch + e : e;
      has = true; i += 2; continue;
    }
    if (q) {
      if (st.q === null) q = null;
      else { w += ch; if (q === "'") lit = true; } // 작은따옴표 안은 확장 없음
      i++; continue;
    }
    if (st.q) { q = st.q; quoted = true; has = true; i++; continue; }
    if (/\s/.test(ch)) { push(); i++; continue; }
    if (ch === '>' || ch === '<' || (ch === '&' && s[i + 1] === '>')) {
      OP_RE.lastIndex = i;
      const op = OP_RE.exec(s)[0];
      let fd = '';
      if (has && !quoted && /^\d+$/.test(w) && !op.startsWith('&')) { fd = w; w = ''; has = false; }
      else push();
      toks.push({ w: op, q: false, op, fd });
      i += op.length; continue;
    }
    w += ch; has = true; i++;
  }
  push();
  return toks;
}

const firstCmd = (toks) =>
  toks.find((t) => !t.op && (t.q || (!KEYWORDS.has(t.w) && !/^[A-Za-z_]\w*=/.test(t.w))))?.w;

// 한 줄을 명령 조각으로 자른다: ; && || | 와 주석(따옴표 밖 #). 명령 치환 $( )·` `의 안쪽은
// 따로 조각이 되고, 바깥 명령은 치환 자리에 S를 남긴 채 이어진다(치환 뒤 인자도 같은 호출).
// 조각마다 치환 단계(level)가 있어 파이프는 같은 단계끼리만 묶인다. [{ text, sep, mode, level }]
function segments(text) {
  const segs = [];
  const stack = [];
  let ids = 0;
  let L = { cur: '', sep: '', q: null, mode: 'top', tick: false, id: ids++ };
  const flush = (next) => {
    segs.push({ text: L.cur, sep: L.sep, mode: L.mode, level: L.id });
    L.cur = ''; L.sep = next;
  };
  const open = (tick) => {
    const parent = firstCmd(tokenize(L.cur));
    // 변수에 담는 치환(capture) 안쪽은 echo가 있어도 계속 capture
    const print = L.mode !== 'capture' && (PRINT_CMDS.has(parent) || L.mode === 'print');
    const mode = print ? 'print' : 'capture';
    stack.push(L);
    L = { cur: '', sep: '', q: null, mode, tick, id: ids++ };
  };
  const close = () => {
    flush('');
    L = stack.pop();
    L.cur += 'S';
  };
  for (let i = 0; i < text.length; i++) {
    const ch = text[i], nx = text[i + 1], pv = text[i - 1];
    const st = quoteStep(text, i, L.q);
    // 작은따옴표 안 글자와 백슬래시 쌍은 원문 그대로 이어 붙인다(인용 벗기기는 tokenize만)
    if (L.q === "'" || st.len === 2) { L.cur += text.slice(i, i + st.len); L.q = st.q; i += st.len - 1; continue; }
    if (ch === '$' && nx === '(') { open(false); i++; continue; }
    if (ch === '`') { if (L.tick) close(); else open(true); continue; }
    if (L.q === '"' || st.q !== L.q) { L.cur += ch; L.q = st.q; continue; }
    if (ch === '#' && (L.cur === '' || /\s$/.test(L.cur))) break;
    if (ch === ')' && stack.length) { close(); continue; }
    if (ch === ';' || ch === ')') { flush(';'); continue; }
    if (ch === '|') { if (nx === '|') i++; flush(nx === '|' ? '||' : '|'); continue; }
    if (ch === '&') {
      if (nx === '&') { i++; flush('&&'); continue; }
      if (pv !== '>' && pv !== '<' && nx !== '>') { flush(';'); continue; }
    }
    L.cur += ch;
  }
  while (stack.length) close();
  flush('');
  return segs;
}

// 파일로 가지 않고 공개 로그·실행 요약에 남는 출력 대상
const PUBLIC_SINK = new Set(['/dev/stdout', '$GITHUB_STEP_SUMMARY', '${GITHUB_STEP_SUMMARY}']);

// 조각 해석: 명령, 인자(리다이렉션 제외), 표준 출력 리다이렉션 여부
function analyze(seg) {
  const toks = tokenize(seg.text);
  const args = [];
  const outs = [];
  let redir = false;
  for (let i = 0; i < toks.length; i++) {
    const t = toks[i];
    if (!t.op) { args.push(t.w); continue; }
    const nt = toks[i + 1] && !toks[i + 1].op ? toks[i + 1] : undefined;
    const next = nt?.w;
    if (next !== undefined) i++; // 대상 단어는 인자가 아님
    if (t.op === '<<' || t.op === '<<-' || t.op === '<<<') continue; // here-doc 표식은 읽는 파일이 아님
    if (t.op === '<') { if (next !== undefined) args.push(next); continue; }
    if ((t.fd === '' || t.fd === '1') && !(next ?? '').startsWith('&')) {
      // /dev/stdout·공개 실행 요약은 파일로 가지 않고 로그에 남는다
      // (변수 표기는 작은따옴표·이스케이프면 리터럴 파일 이름이라 제외)
      if (next !== undefined && PUBLIC_SINK.has(next) && (next === '/dev/stdout' || !nt.lit)) continue;
      redir = true;
      if (next !== undefined) outs.push(next);
    }
  }
  const cmd = firstCmd(toks);
  return { cmd, args: args.slice(args.indexOf(cmd) + 1), redir, outs, mode: seg.mode };
}

// curl 한 호출의 출력 옵션: { hasOut, files }
// 값을 받는 짧은 옵션(o는 따로 처리)
const CURL_SHORT_ARG = new Set('AbcCdDeEFHKmPQrtTuUwxXyYz');

// 값을 받는 긴 옵션(다음 인자가 값; '--x=값' 표기는 한 인자라 해당 없음)
const CURL_LONG_ARG = new Set(['--data', '--data-raw', '--data-binary', '--data-ascii', '--data-urlencode',
  '--header', '--user-agent', '--user', '--request', '--url', '--max-time', '--connect-timeout', '--retry',
  '--retry-delay', '--retry-max-time', '--cookie', '--cookie-jar', '--referer', '--form', '--form-string',
  '--write-out', '--proxy', '--proxy-user', '--cacert', '--cert', '--key', '--resolve', '--json', '--range',
  '--time-cond', '--upload-file', '--oauth2-bearer', '--dump-header', '--output-dir', '--config', '--limit-rate']);

function curlOutputs(args) {
  const files = [];
  let hasOut = false;
  let stdout = false;
  const out = (f) => {
    if (f === undefined) return;
    if (f === '-' || f === '/dev/stdout') { stdout = true; return; }
    hasOut = true;
    if (f !== '/dev/null') files.push(f);
  };
  for (let i = 0; i < args.length; i++) {
    const a = args[i];
    if (a === '--output') out(args[++i]);
    else if (a.startsWith('--output=')) out(a.slice(9));
    else if (a === '--remote-name') hasOut = true;
    else if (CURL_LONG_ARG.has(a)) i++; // 값 인자는 옵션으로 읽지 않고 건너뜀
    else if (a.startsWith('--')) continue;
    else if (a.startsWith('-') && a.length >= 2 && !a.startsWith('--')) {
      for (let j = 1; j < a.length; j++) {
        const c = a[j];
        if (c === 'o' || CURL_SHORT_ARG.has(c)) {
          const rest = a.slice(j + 1);
          const val = rest !== '' ? rest : args[++i];
          if (c === 'o') out(val);
          break;
        }
        if (c === 'O') hasOut = true;
      }
    }
  }
  return { hasOut, files, stdout };
}

// 파이프로 이어진 조각 묶음(파이프라인)으로 나눈다. 파이프는 같은 치환 단계 안에서만 잇는다.
function pipelines(text) {
  const out = [];
  const last = new Map();
  for (const s of segments(text)) {
    const a = analyze(s);
    if (s.sep === '|' && last.has(s.level)) last.get(s.level).push(a);
    else { const p = [a]; out.push(p); last.set(s.level, p); }
  }
  return out.map((p) => p.filter((a) => a.cmd)).filter((p) => p.length);
}

// sort의 출력이 파일로 가는가(-o FILE, -oFILE, --output=FILE)
const sortToFile = (a) =>
  a.cmd === 'sort' && a.args.some((x) => x.startsWith('-o') || x.startsWith('--output='));

const isReader = (a) =>
  OUT_CMDS.has(a.cmd) &&
  !sortToFile(a) &&
  !(a.cmd === 'grep' && a.args.some((x) => /^-\w*q/.test(x))) &&
  !(a.cmd === 'sed' && a.args.some((x) => /^-\w*i/.test(x)));

export function publicLogProblems(workflows) {
  const problems = [];
  for (const name of Object.keys(workflows).sort()) {
    const lines = logicalLines(workflows[name]).map((l) => ({ ...l, pipes: pipelines(l.text) }));
    const files = new Set();
    for (const l of lines) {
      for (const p of l.pipes) {
        for (const a of p) {
          if (a.cmd !== 'curl') continue;
          const co = curlOutputs(a.args);
          co.files.forEach((f) => files.add(f));
          // 본문이 이미 -o/-O로 갔으면 표준 출력 리다이렉션 파일은 -w 상태값 등이라 응답 파일이 아니다
          if (!co.hasOut || co.stdout) a.outs.filter((f) => f !== '/dev/null').forEach((f) => files.add(f));
        }
      }
    }
    for (const { line, pipes } of lines) {
      const found = new Set();
      for (const p of pipes) {
        const last = p[p.length - 1];
        const closed = last.redir || SAFE_SINK.has(last.cmd) || (last.cmd === 'grep' && !isReader(last)) ||
          sortToFile(last);
        if (closed || p[0].mode === 'capture') continue;
        for (const a of p) {
          if (a.redir) continue;
          if (isReader(a)) for (const f of files) if (a.args.includes(f)) found.add(`응답 본문 출력 (${f})`);
          const co = a.cmd === 'curl' ? curlOutputs(a.args) : null;
          const direct = co !== null && (!co.hasOut || co.stdout);
          if (direct && (p.length === 1 || p.slice(1).some(isReader))) found.add('응답 본문 출력 (curl 표준 출력)');
        }
      }
      for (const m of found) problems.push(`${name}:${line} ${m}`);
      // 주석을 뺀 실제 echo 명령의 인자에 옛 문구가 있을 때만(다른 명령·주석의 문구는 제외)
      const oldEcho = pipes.some((p) => p.some((a) => a.cmd === 'echo' && a.args.join(' ').includes(OLD_EMPTY)));
      if (oldEcho) problems.push(`${name}:${line} 옛 빈 데이터 문구`);
    }
  }
  return problems;
}

// deploy-cf.yml을 고치는 PM PR이 이 목록을 함께 비운다.
// 보호 경로(.github/)라 이 계획에서는 못 고친다. 새 위반은 여기에 넣지 않고 워크플로를 고친다.
const PENDING_PM_PR = [
  'deploy-cf.yml:48 옛 빈 데이터 문구',
  'deploy-cf.yml:58 응답 본문 출력 (body.html)',
];

// 공개 로그 예외가 남았는데 로드맵 0.18이 끝난 것으로 적히면 문제로 돌려준다.
// 예외가 남았다고 보는 조건: pending 있음, 매뉴얼에 MANUAL_MARK, 매뉴얼에 CODEX_MARK 중 하나라도 있으면.
const MANUAL_MARK = '지금 이 규칙과 어긋나는 보호 경로';
const CODEX_MARK = '`codex-login.yml`(승인 코드 출력)';
export function securityStatusProblems(roadmap, pending, manualText) {
  const manual = String(manualText ?? '');
  const a = (pending ?? []).length > 0;
  const b = manual.includes(MANUAL_MARK);
  const c = manual.includes(CODEX_MARK);
  if (!a && !b && !c) return [];
  const setup = Array.isArray(roadmap?.setup) ? roadmap.setup : [];
  const item = setup.find((x) => x?.id === '0.18');
  if (!item) return ['0.18: 항목 없음'];
  const problems = [];
  if (item.status === 'done' || item.status === 'na') {
    problems.push(`0.18: 공개 로그 예외가 남았는데 ${item.status}`);
  }
  const note = String(item.note ?? '');
  if (a && !note.includes('deploy-cf')) problems.push('0.18: note에 deploy-cf 없음');
  if (manual.includes(CODEX_MARK) && !note.includes('codex-login')) {
    problems.push('0.18: note에 codex-login 없음');
  }
  return problems;
}

const wf = (s) => ({ 'x.yml': s });
const bad = (s) => publicLogProblems(wf(s));
const C = 'curl -s -o body.html "$u"\n';

test('통과: 상태 코드만 / 지우기 / 주석 / 다른 파일 / 새 문구 / 빈 객체', () => {
  assert.deepEqual(bad(`code=$(curl -o /dev/null -w '%{http_code}' "$u")\necho "$code $p"`), []);
  assert.deepEqual(bad(`${C}rm -f body.html`), []);
  assert.deepEqual(bad(`curl -o body.html "$u"\n# head body.html\nwc -c body.html`), []);
  assert.deepEqual(bad(`${C}head notes.txt`), []);
  assert.deepEqual(bad(`echo "DATABASE_URL 없음 — 데이터 연결 중으로 표시(DB 미설정)"`), []);
  assert.deepEqual(publicLogProblems({}), []);
});

test('실패: head·cat·--output·따옴표·명령 치환', () => {
  assert.deepEqual(bad(`${C}head -c 800 body.html`), ['x.yml:2 응답 본문 출력 (body.html)']);
  assert.equal(bad(`${C}cat body.html`).length, 1);
  assert.equal(bad(`curl --output body.html "$u"\nhead body.html`).length, 1);
  assert.equal(bad(`curl --output=body.html "$u"\nhead body.html`).length, 1);
  assert.equal(bad(`curl -o "body.html" "$u"\nhead "body.html"`).length, 1);
  assert.equal(bad(`${C}echo "$(cat body.html)"`).length, 1);
  assert.equal(bad(`${C}head < body.html`).length, 1);
});

test('실패: tail·sed·less·tee 각각', () => {
  for (const c of ['tail', 'sed p', 'less', 'tee']) {
    assert.equal(bad(`${C}${c} body.html`).length, 1, c);
  }
});

test('실패: 옛 빈 데이터 문구(echo 줄)', () => {
  assert.deepEqual(bad(`echo "DATABASE_URL 없음 — 예시 값으로 표시"`), ['x.yml:1 옛 빈 데이터 문구']);
});

test('실패: deploy-cf.yml 같은 복합 구조', () => {
  const s = [
    'for p in / /a; do',
    `  code=$(curl -s -o body.html -w '%{http_code}' "$base$p")`,
    '  echo "$code $p"',
    `  if [ "$code" != "200" ]; then fail=1; head -c 800 body.html | sed 's/<[^>]*>/ /g'; echo; fi`,
    'done',
  ].join('\n');
  assert.deepEqual(bad(s), ['x.yml:4 응답 본문 출력 (body.html)']);
});

test('실패: 줄 연속 문자로 나뉜 curl', () => {
  const s = 'curl -s \\\n  -o body.html \\\n  "$u"\nhead body.html';
  assert.deepEqual(bad(s), ['x.yml:4 응답 본문 출력 (body.html)']);
});

test('실패: curl 응답을 표준 출력으로 직접 찍음', () => {
  assert.deepEqual(bad(`curl -s "$u"`), ['x.yml:1 응답 본문 출력 (curl 표준 출력)']);
  assert.equal(bad(`curl -s "$u" | head -c 800`).length, 1);
  assert.equal(bad(`echo "$(curl -s "$u")"`).length, 1);
  assert.equal(bad(`curl -s "$u" | sed 's/a/b/'`).length, 1);
});

test('통과: 응답을 버리거나 변수·파일로 보냄', () => {
  const ok = [
    `curl -s "$u" > /dev/null`,
    `curl -s "$u" >out.json`,
    `curl -s "$u" &> /dev/null`,
    `curl -s "$u" | wc -c`,
    `curl -s "$u" | jq -r .a | wc -c`,
    `curl -s "$u" | grep -q ok`,
    `x=$(curl -s "$u")`,
    `if curl -sf "$u" -o /dev/null; then echo up; fi`,
    `curl -O "$u"`,
  ];
  for (const s of ok) assert.deepEqual(bad(s), [], s);
});

test('통과: 출력이 로그로 가지 않는 읽기(리다이렉션·파이프·변수)', () => {
  const ok = [
    'cat body.html > /dev/null',
    'cat body.html > artifact.html',
    'cat body.html >> artifact.html',
    'cat body.html &> /dev/null',
    'head -c 800 body.html | wc -c',
    'x=$(cat body.html)',
    'cat body.html 2> err.txt > out.txt',
    'head body.html | sed s/a/b/ > out.txt',
    'head body.html | tee copy.txt > /dev/null',
    'sed -i s/a/b/ body.html',
  ];
  for (const c of ok) assert.deepEqual(bad(`${C}${c}`), [], c);
});

test('실패: 표준 에러로 돌려도 로그에 남음', () => {
  assert.equal(bad(`${C}cat body.html >&2`).length, 1);
  assert.equal(bad(`${C}cat body.html 2>/dev/null`).length, 1);
});

test('통과: 구분자 뒤 다른 명령·다른 파일 이름은 응답 파일이 아님', () => {
  const ok = [
    'head notes.txt; rm -f body.html',
    'cat notes.txt && wc -c body.html',
    'head notes.txt | wc -c body.html',
    'head notes.txt || rm body.html',
    'echo "$(cat notes.txt)"; rm body.html',
    'head "other body.html"',
    'cat "body.html copy"',
    'cat body.html.bak',
    'cat my-body.html',
    'if [ -s notes.txt ]; then head notes.txt; fi; wc -c body.html',
    'cat notes.txt > body.html',
    'tee body.copy < notes.txt > /dev/null',
  ];
  for (const c of ok) assert.deepEqual(bad(`${C}${c}`), [], c);
});

test('통과: curl이 아닌 명령의 -o 옵션은 응답 파일이 아님', () => {
  const pre = [
    `curl -o /dev/null "$u"; sort -o notes.txt data`,
    `curl -o /dev/null "$u" && sort -o notes.txt data`,
    `curl -o /dev/null "$u" | sort -o notes.txt`,
    `sort -o notes.txt data; curl -o /dev/null "$u"`,
    `gcc -o notes.txt main.c`,
  ];
  for (const p of pre) assert.deepEqual(bad(`${p}\nhead notes.txt`), [], p);
});

test('실패: 구분자·치환·반복 안에서도 잡음', () => {
  const sets = [
    'curl -s -o body.html "$u"; head body.html',
    'curl -s -o body.html "$u" && cat body.html',
    'x=$(curl -s -o body.html "$u") && head body.html',
    'for p in a b; do curl -s -o body.html "$p"; head body.html; done',
    'if curl -s -o body.html "$u"; then cat body.html; fi',
    'curl -s -o body.html "$u" || head body.html',
  ];
  for (const s of sets) assert.equal(bad(s).length, 1, s);
});

test('YAML 한 줄 run:·- run: 접두사를 떼고 명령을 본다', () => {
  const cases = [
    ['- run: curl -o body.html "$u"\n- run: cat body.html', 'x.yml:2 응답 본문 출력 (body.html)'],
    ['  - run: curl -o body.html "$u"\n    run: head body.html', 'x.yml:2 응답 본문 출력 (body.html)'],
    ['run: curl -o body.html "$u"\nrun: tail body.html', 'x.yml:2 응답 본문 출력 (body.html)'],
    ['- run: curl -o "body.html" "$u"\n- run: head "body.html"', 'x.yml:2 응답 본문 출력 (body.html)'],
    ['- run: "curl -o body.html $u"\n- run: \'cat body.html\'', 'x.yml:2 응답 본문 출력 (body.html)'],
    ['steps:\n  - run: |\n      curl -o body.html "$u"\n  - run: cat body.html', 'x.yml:4 응답 본문 출력 (body.html)'],
    ['- run: curl -s "$u"', 'x.yml:1 응답 본문 출력 (curl 표준 출력)'],
    ['- run: echo "예시 값으로 표시"', 'x.yml:1 옛 빈 데이터 문구'],
    ['- run: curl -s \\\n    -o body.html "$u"\n- run: head body.html', 'x.yml:3 응답 본문 출력 (body.html)'],
  ];
  for (const [s, want] of cases) assert.deepEqual(bad(s), [want], s);
  const ok = [
    '- run: curl -o body.html "$u"\n- run: rm -f body.html',
    '- run: curl -o /dev/null "$u"\n- run: cat body.html',
    '- run: curl -o body.html "$u"\n- run: head notes.txt',
    '- run: curl -o body.html "$u"\n# - run: cat body.html',
    '- run: curl -o body.html "$u"\n- run: wc -c body.html # cat body.html',
    '- run: |\n    curl -o body.html "$u"\n    wc -c body.html',
    '- name: cat body.html\n  run: curl -o /dev/null "$u"',
  ];
  for (const s of ok) assert.deepEqual(bad(s), [], s);
});

test('명령 치환이 여러 개여도 바깥 명령을 유지한다', () => {
  const hit = [
    `echo "$(date) $(cat body.html)"`,
    `echo "$(cat notes.txt) $(cat body.html)"`,
    `echo "$(date) $(date) $(head body.html)"`,
    'echo "`date` `cat body.html`"',
    'echo $(date) $(cat body.html)',
    `echo "a: $(cat notes.txt | wc -l) b: $(tail -c 50 body.html)"`,
    `printf '%s %s' "$(date)" "$(cat body.html)"`,
    `echo "$(echo "$(cat body.html)")"`,
  ];
  for (const c of hit) assert.deepEqual(bad(`${C}${c}`), ['x.yml:2 응답 본문 출력 (body.html)'], c);
  const ok = [
    `x="$(date) $(cat body.html)"`,
    `x=$(date); y=$(cat body.html)`,
    `echo "$(date)"; x=$(cat body.html)`,
    `echo "$(date) $(wc -c < body.html)"`,
    `echo "$(date) $(cat body.html | wc -c)"`,
    `n=$(echo "$(cat body.html)")`,
    `echo "$(date)" > out.txt; x=$(head body.html)`,
  ];
  for (const c of ok) assert.deepEqual(bad(`${C}${c}`), [], c);
});

test('치환 뒤에 오는 curl -o 옵션도 같은 호출로 본다', () => {
  assert.deepEqual(bad(`curl "$(date)" -o body.html "$u"\nhead body.html`), ['x.yml:2 응답 본문 출력 (body.html)']);
  assert.deepEqual(bad(`curl "$(date)" -o body.html "$u"`), []);
  assert.deepEqual(bad(`curl -H "x: $(date)" "$base$(echo /a)" -o /dev/null`), []);
  assert.deepEqual(bad(`curl -H "x: $(date)" "$u"`), ['x.yml:1 응답 본문 출력 (curl 표준 출력)']);
  assert.deepEqual(bad(`code=$(curl -s "$(echo $u)" -o body.html -w '%{http_code}')\ncat body.html`), [
    'x.yml:2 응답 본문 출력 (body.html)',
  ]);
});

test('옛 빈 데이터 문구: 실제 echo 인자만 본다', () => {
  const hit = [
    'echo "예시 값으로 표시"',
    'echo 예시 값',
    "echo '예시 값'",
    'echo "a # 예시 값"',
    'if [ -z "$X" ]; then echo "없음 — 예시 값"; exit 0; fi',
    'true; echo "예시 값"',
    'echo "$(date) 예시 값"',
    'echo "예시 값 $(date)"',
    'x=$(echo "예시 값")',
    'echo "$X" && echo "예시 값" # 메모',
  ];
  for (const s of hit) assert.deepEqual(bad(s), ['x.yml:1 옛 빈 데이터 문구'], s);
  const ok = [
    'echo ok # 예시 값',
    'true # echo 예시 값',
    'echo ok; printf "예시 값"',
    'echo ok && printf \'%s\' "예시 값"',
    '# echo "예시 값"',
    'echo ok #echo 예시 값',
    'echo "데이터 연결 중(DB 미설정)"',
  ];
  for (const s of ok) assert.deepEqual(bad(s), [], s);
});

test('curlOutputs 묶음 짧은 옵션과 표준 출력 리다이렉션: 탐지', () => {
  const hit = [
    'code=$(curl -obody.html "$u")\ncat body.html',
    'code=$(curl -so body.html "$u")\ncat body.html',
    'code=$(curl -sSLo body.html "$u")\nhead body.html',
    'curl -sobody.html "$u"\ntail body.html',
    'code=$(curl -s "$u" >body.html)\ncat body.html',
    'curl -s "$u" > body.html\ncat body.html',
    'curl -s "$u" >> body.html\nhead body.html',
    'curl -s "$u" &> body.html\ncat body.html',
    'curl -s "$u" 1>body.html\ncat body.html',
    'code=$(curl -s -o body.html "$u")\ncat body.html',
  ];
  for (const s of hit) assert.deepEqual(bad(s), ['x.yml:2 응답 본문 출력 (body.html)'], s);
});

test('curlOutputs 묶음 짧은 옵션: 파일 저장만(탐지 없음)', () => {
  const ok = [
    'curl -obody.html "$u"',
    'curl -so body.html "$u"',
    'curl -so /dev/null "$u"',
    'curl -sO "$u"',
    'curl -s "$u" > body.html\nwc -c body.html',
    'curl -so /dev/null "$u"\ncat body.html',
    'curl -s "$u" > /dev/null\ncat body.html',
  ];
  for (const s of ok) assert.deepEqual(bad(s), [], s);
});

test('curlOutputs 값 받는 옵션은 출력 파일이 아님', () => {
  const direct = ['x.yml:1 응답 본문 출력 (curl 표준 출력)'];
  assert.deepEqual(bad('curl -dobody.html "$u"'), direct);
  assert.deepEqual(bad('curl -sw "%{http_code}" "$u"'), direct);
  assert.deepEqual(bad('curl -Hobody.html "$u" -o /dev/null\ncat body.html'), []);
  assert.deepEqual(bad('curl -s "$u" 2> body.html\ncat body.html'), direct);
  assert.deepEqual(bad('curl -H "-obody.html" "$u" -o /dev/null\ncat body.html'), []);
  assert.deepEqual(bad('curl -d "-obody.html" "$u"\ncat body.html'), direct);
});

test('curlOutputs 긴 옵션의 값 인자는 짧은 옵션 묶음으로 읽지 않음', () => {
  const direct = ['x.yml:1 응답 본문 출력 (curl 표준 출력)'];
  assert.deepEqual(bad('curl --data "-o/dev/null" "$u"'), direct);
  assert.deepEqual(bad('curl --header "-Only-Test: fake" "$u"'), direct);
  assert.deepEqual(bad('curl --data -o "$u"'), direct);
  assert.deepEqual(bad('curl --user-agent "-so" "$u"'), direct);
  assert.deepEqual(bad('curl --data "-obody.html" "$u" -o /dev/null\ncat body.html'), []);
  assert.deepEqual(bad('curl --data "-O" "$u" -o /dev/null'), []);
  assert.deepEqual(bad('curl --data "x" "$u" -o body.html\ncat body.html'), ['x.yml:2 응답 본문 출력 (body.html)']);
});

test('curlOutputs 본문이 -o/-O로 간 curl의 표준 출력 파일은 응답 파일이 아님', () => {
  assert.deepEqual(bad('curl -s -o /dev/null -w "%{http_code}" "$u" > status.txt\ncat status.txt'), []);
  assert.deepEqual(bad('curl -sO -w "%{http_code}" "$u" >> status.txt\ncat status.txt'), []);
  assert.deepEqual(bad('curl -s -o body.html -w "%{http_code}" "$u" > status.txt\ncat status.txt'), []);
  assert.deepEqual(bad('curl -s -o body.html -w "%{http_code}" "$u" > status.txt\ncat body.html'),
    ['x.yml:2 응답 본문 출력 (body.html)']);
  assert.deepEqual(bad('curl -s "$u" > body.html\ncat body.html'), ['x.yml:2 응답 본문 출력 (body.html)']);
});

test('curlOutputs 범위 밖: 동작 고정', () => {
  assert.deepEqual(bad('curl -s "$u" | tr a b > out.txt\ncat out.txt'), []);
  assert.deepEqual(bad('cat notes.txt > body.html\ncat body.html'), []);
});

test('실제 워크플로 = PENDING_PM_PR', () => {
  const dir = new URL('../.github/workflows/', import.meta.url);
  const all = {};
  for (const f of readdirSync(dir)) {
    if (/\.ya?ml$/.test(f)) all[f] = readFileSync(new URL(f, dir), 'utf8');
  }
  assert.deepEqual(publicLogProblems(all), PENDING_PM_PR);
});

const rm = (status, note) => ({ setup: [{ id: '0.18', status, note }] });
const MARK = '지금 이 규칙과 어긋나는 보호 경로는 PM PR로 고칩니다';
const CODEX = '`codex-login.yml`(승인 코드 출력)';

test('securityStatusProblems: 합성 사례', () => {
  const p1 = ['x:1 a'];
  assert.deepEqual(securityStatusProblems(rm('done', 'deploy-cf'), p1, ''), ['0.18: 공개 로그 예외가 남았는데 done']);
  assert.deepEqual(securityStatusProblems(rm('na', 'codex-login'), [], MARK), ['0.18: 공개 로그 예외가 남았는데 na']);
  assert.deepEqual(securityStatusProblems(rm('doing', '메모'), p1, ''), ['0.18: note에 deploy-cf 없음']);
  assert.deepEqual(securityStatusProblems(rm('doing', '메모'), [], `${MARK} ${CODEX}`), ['0.18: note에 codex-login 없음']);
  assert.deepEqual(securityStatusProblems(rm('done', ''), [], '표시 없음'), []);
  assert.deepEqual(securityStatusProblems({ setup: [{ id: '0.1', status: 'done' }] }, p1, ''), ['0.18: 항목 없음']);
  assert.deepEqual(securityStatusProblems(rm('todo', 'deploy-cf codex-login'), p1, `${MARK} ${CODEX}`), []);
  assert.doesNotThrow(() => securityStatusProblems(undefined, undefined, undefined));
  assert.deepEqual(securityStatusProblems(undefined, undefined, undefined), []);
});

test('securityStatusProblems: codex-login 표시만 남아도 done/na 거부', () => {
  assert.deepEqual(securityStatusProblems(rm('done', 'codex-login'), [], CODEX), ['0.18: 공개 로그 예외가 남았는데 done']);
  assert.deepEqual(securityStatusProblems(rm('na', 'codex-login'), [], CODEX), ['0.18: 공개 로그 예외가 남았는데 na']);
  assert.deepEqual(securityStatusProblems(rm('doing', 'codex-login 남음'), [], CODEX), []);
  assert.deepEqual(securityStatusProblems(rm('doing', '메모'), [], CODEX), ['0.18: note에 codex-login 없음']);
  assert.deepEqual(securityStatusProblems(rm('done', ''), [], 'codex-login 문장만 있음'), []);
  assert.deepEqual(securityStatusProblems(rm('done', ''), [], ''), []);
  assert.deepEqual(securityStatusProblems(undefined, undefined, undefined), []);
  assert.deepEqual(securityStatusProblems(undefined, [], undefined), []);
  assert.deepEqual(securityStatusProblems(undefined, undefined, ''), []);
});

test('실제 로드맵 0.18 상태 = 공개 로그 예외와 일치', () => {
  const roadmap = JSON.parse(readFileSync(new URL('../docs/roadmap.json', import.meta.url), 'utf8'));
  const manual = readFileSync(new URL('../docs/ORCH_MANUAL.md', import.meta.url), 'utf8');
  assert.deepEqual(securityStatusProblems(roadmap, PENDING_PM_PR, manual), []);
});

test('변환 명령: tr·cut·sort·uniq·rev·fold·jq·base64·xxd·od 지원 범위', () => {
  const direct = ['x.yml:1 응답 본문 출력 (curl 표준 출력)'];
  for (const c of [
    'tr -s x', 'cut -c1-80', 'sort', 'uniq', 'rev', 'fold -w 80', 'jq .', 'jq -r .a',
    'base64', 'xxd', 'od -c', 'tr a b | cut -c1-5',
  ]) {
    assert.deepEqual(bad(`curl -s "$u" | ${c}`), direct, c);
  }
  assert.deepEqual(bad('echo "$(curl -s "$u" | tr a b)"'), direct);

  const file = ['x.yml:2 응답 본문 출력 (body.html)'];
  for (const c of [
    'cut -c1-80 body.html', 'sort body.html', 'uniq body.html', 'rev body.html',
    'fold body.html', 'jq . body.html', 'base64 body.html', 'xxd body.html',
    'od -c body.html', 'tr a b < body.html',
    'uniq body.html out.txt', // 위치 인자 출력 파일은 지원하지 않음(과잉 탐지 고정)
  ]) {
    assert.deepEqual(bad(`${C}${c}`), file, c);
  }

  for (const c of [
    'curl -s "$u" | tr -s x | wc -c', 'curl -s "$u" | tr -s x > out.txt',
    'curl -s "$u" | jq . > /dev/null', 'curl -s "$u" | sort | sha256sum',
    'x=$(curl -s "$u" | tr a b)', 'curl -s "$u" | sort -o out.txt',
    'curl -s "$u" | sort -onotes.txt', 'curl -s "$u" | sort --output=out.txt',
    'curl -s "$u" | tr a b | sort -o out.txt',
    'curl -s "$u" | iconv -f a -t b', // 목록에 없는 변환 명령은 범위 밖
  ]) {
    assert.deepEqual(bad(c), [], c);
  }
  for (const c of [
    'sort -o sorted.txt body.html', 'sort -osorted.txt body.html',
    'sort --output=sorted.txt body.html', 'cat body.html | sort -o out.txt',
    'tr a b < body.html > out.txt', 'jq . body.html | wc -c', 'cut -c1-5 notes.txt',
  ]) {
    assert.deepEqual(bad(`${C}${c}`), [], c);
  }
});

const DIRECT = ['x.yml:1 응답 본문 출력 (curl 표준 출력)'];
const BODY2 = ['x.yml:2 응답 본문 출력 (body.html)'];

test('curl 직접 출력 완료 기준 1: -o - ·/dev/stdout 변형', () => {
  for (const o of ['-o -', '-o-', '--output -', '--output=-', "-o '-'", '-o /dev/stdout',
    '--output=/dev/stdout', '-so -', '-so-', '> /dev/stdout']) {
    assert.deepEqual(bad(`curl -s "$u" ${o}`), DIRECT, o);
  }
  assert.deepEqual(bad('curl -s "$u" -o - | head -c 800'), DIRECT);
});

test('curl -o - 완료 기준 2: 0건', () => {
  for (const s of ['curl -s "$u" -o - > /dev/null', 'curl -s "$u" -o - | wc -c', 'curl -s "$u" -o - | grep -q ok',
    'x=$(curl -s "$u" -o -)', 'curl -s "$u" -o - > body.html\nwc -c body.html',
    'curl -s --data - "$u" -o /dev/null']) {
    assert.deepEqual(bad(s), [], s);
  }
});

test('curl -o - 완료 기준 3: 파일로 돌린 뒤 읽기·-o 순서 무관', () => {
  assert.deepEqual(bad('curl -s "$u" -o - > body.html\ncat body.html'), BODY2);
  const both = ['x.yml:1 응답 본문 출력 (curl 표준 출력)', 'x.yml:2 응답 본문 출력 (body.html)'];
  assert.deepEqual(bad('curl -s "$u" -o - -o body.html\ncat body.html'), both);
  assert.deepEqual(bad('curl -s "$u" -o body.html -o -\ncat body.html'), both);
});

test('리다이렉션 따옴표·붙여 쓰기 완료 기준 4', () => {
  const forms = ['>"body.html"', '>>"body.html"', '1>"body.html"', '&>"body.html"', '> "body.html"',
    ">'body.html'", '>body.html'];
  for (const f of forms) {
    assert.deepEqual(bad(`curl -s "$u" ${f}\nwc -c body.html`), [], f);
    assert.deepEqual(bad(`curl -s "$u" ${f}\ncat body.html`), BODY2, f);
  }
  for (const a of ['"$u">body.html', '$u>"body.html"']) {
    assert.deepEqual(bad(`curl -s ${a}\nwc -c body.html`), [], a);
    assert.deepEqual(bad(`curl -s ${a}\ncat body.html`), BODY2, a);
  }
  assert.deepEqual(bad('x=$(curl -s "$u" >"body.html")\ncat body.html'), BODY2);
});

test('완료 기준 5·6: 따옴표 연산자·입력 리다이렉션', () => {
  assert.deepEqual(bad('curl -s "$u" -d ">"'), DIRECT);
  assert.deepEqual(bad('curl -s "$u?a>b"'), DIRECT);
  assert.deepEqual(bad("curl -s 'u?a<b' -o body.html\ngrep \">\" body.html"), BODY2);
  assert.deepEqual(bad('curl -s "$u" 2>"body.html"\ncat body.html'), DIRECT);
  assert.deepEqual(bad(`${C}cat <"body.html"`), BODY2);
  assert.deepEqual(bad(`${C}wc -c <"body.html"`), []);
  assert.deepEqual(bad(`${C}cat body.html >"out.txt"`), []);
  assert.deepEqual(bad(`${C}cat body.html >&2`), BODY2);
  assert.deepEqual(bad(`${C}cat body.html > /dev/stdout`), BODY2);
  assert.deepEqual(bad(`${C}cat 1 >x\ncat body.html >&2`), ['x.yml:3 응답 본문 출력 (body.html)']);
});

test('공개 실행 요약 완료 기준 7', () => {
  for (const t of ['>>"$GITHUB_STEP_SUMMARY"', '>> "$GITHUB_STEP_SUMMARY"', '>> ${GITHUB_STEP_SUMMARY}',
    '>>"${GITHUB_STEP_SUMMARY}"', '>> $GITHUB_STEP_SUMMARY']) {
    assert.deepEqual(bad(`${C}cat body.html ${t}`), BODY2, t);
    assert.deepEqual(bad(`curl -s "$u" ${t}`), DIRECT, t);
  }
  assert.deepEqual(bad(`${C}cat body.html >> out.txt`), []);
});

test('here-doc 표식은 읽는 파일이 아님', () => {
  assert.deepEqual(bad(`${C}cat <<EOF\nEOF`), []);
  assert.deepEqual(bad(`${C}cat <<< body.html`), []);
  assert.deepEqual(bad(`${C}cat <<body.html`), []);
});

test('리터럴 요약 변수 표기는 공개 대상이 아님', () => {
  const lit = ["'$GITHUB_STEP_SUMMARY'", "'${GITHUB_STEP_SUMMARY}'", String.raw`\$GITHUB_STEP_SUMMARY`,
    String.raw`"\$GITHUB_STEP_SUMMARY"`];
  for (const t of lit) {
    for (const op of ['>', '>>', '>']) {
      assert.deepEqual(bad(`curl -s "$u" ${op} ${t}`), [], t);
      assert.deepEqual(bad(`curl -s "$u" ${op}${t}`), [], t);
      assert.deepEqual(bad(`${C}cat body.html ${op} ${t}`), [], t);
    }
  }
  assert.deepEqual(bad(`${C}cat body.html > '/dev/stdout'`), BODY2);
  assert.deepEqual(bad(`${C}cat body.html > "$GITHUB_STEP_SUMMARY"`), BODY2);
  assert.deepEqual(bad(`${C}cat body.html > $GITHUB_STEP_SUMMARY`), BODY2);
});

test('인용 경계 고정표: 이스케이프·따옴표 ①~⑦', () => {
  const r = String.raw;
  const q1 = r`curl -s u -d "{\"k\":\"a>b\"}"`;
  const q3 = r`curl -s u -d \"x`;
  assert.deepEqual(bad(q1), DIRECT); // ①
  assert.deepEqual(bad(r`curl -s u -d \"x\"`), DIRECT); // ②
  assert.deepEqual(bad(`${q3} | head -c 8`), DIRECT); // ③
  assert.deepEqual(bad(`${q3} | head -c 8 | wc -c`), []); // ④
  assert.deepEqual(bad(`${q3} | wc -c`), []); // ④
  for (const q of [q1, q3]) { // ⑤
    const cmd = q === q3 ? `${q} >"body.html" | head -c 8` : `${q} >"body.html"`;
    assert.deepEqual(bad(cmd), [], cmd);
    assert.deepEqual(bad(`${cmd}\ncat body.html`), BODY2, cmd);
  }
  assert.deepEqual(bad(r`curl -s u -d '\"a>b' >/dev/null`), []); // ⑥
  const q7 = r`curl -s u -d "x\\" >body.html`; // ⑦ 백슬래시 2개 뒤 닫는 "
  assert.deepEqual(bad(q7), []);
  assert.deepEqual(bad(`${q7}\ncat body.html`), BODY2);
});
