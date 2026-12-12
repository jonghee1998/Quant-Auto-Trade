// 워크플로가 외부 응답 본문을 공개 Actions 로그에 찍는 줄을 잡는 오프라인 검사.
// bash 해석기가 아니라 흔한 실수를 잡는 줄 단위 패턴 검사다(경계 ①~⑮ + echo '옛 빈 데이터 문구').
// 범위 밖: 파일 디스크립터 복제·추가 FD(>&3, 3>, 4>&2), 표준 입력의 부분 읽기·소비 추적
// (read·mapfile·readarray·dd·head -n 0 등 옵션 해석), 분기·반복별 변수 추적, 셸 함수 인자,
// eval·bash -c·sh -c 안쪽, 프로세스 치환 <(…)·>(…), 그룹 { }·( )의 입력 공유, sed w 명령,
// 경로 표기 정규화(tmp//body, tmp/./body).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';

const OUT_CMDS = new Set(['head', 'cat', 'tail', 'sed', 'less', 'more', 'tee', 'tac', 'nl', 'awk', 'grep']);
const KEYWORDS = new Set(['if', 'then', 'do', 'else', 'elif', 'while', 'until', '!', '{', '}', 'time']);
const SAFE_SINK = new Set(['wc', 'rm', 'cksum', 'md5sum', 'sha256sum', 'true', ':']);
const PRINT_CMDS = new Set(['echo', 'printf']);
const OLD_EMPTY = '예시 값';

// 주석이 아닌 줄을 줄 끝 백슬래시로 이어 합친다. [{ text, line }]
function logicalLines(body) {
  const raw = body.split(/\r?\n/);
  const out = [];
  for (let i = 0; i < raw.length; i++) {
    if (/^\s*#/.test(raw[i])) continue;
    let text = raw[i];
    const start = i + 1;
    while (/\\\s*$/.test(text) && i + 1 < raw.length) {
      text = text.replace(/\\\s*$/, ' ') + raw[++i].trim();
    }
    out.push({ text, line: start });
  }
  return out;
}

// 단어로 나눈다(따옴표 안의 공백은 유지, 따옴표는 벗긴다). [{ w, q }]
function tokenize(s) {
  const toks = [];
  let w = '', q = null, quoted = false, has = false;
  for (const ch of s) {
    if (q) {
      if (ch === q) q = null;
      else w += ch;
    } else if (ch === '"' || ch === "'") {
      q = ch; quoted = true; has = true;
    } else if (/\s/.test(ch)) {
      if (has) toks.push({ w, q: quoted });
      w = ''; quoted = false; has = false;
    } else {
      w += ch; has = true;
    }
  }
  if (has) toks.push({ w, q: quoted });
  return toks;
}

const firstCmd = (toks) =>
  toks.find((t) => t.q || (!KEYWORDS.has(t.w) && !/^[A-Za-z_]\w*=/.test(t.w)))?.w;

// 한 줄을 명령 조각으로 자른다: ; && || | $( ) ` 와 주석. [{ text, sep, mode, cont }]
function segments(text) {
  const segs = [];
  const stack = [];
  let cur = '', q = null, sep = '', cont = false, mode = 'top';
  const flush = (next) => {
    segs.push({ text: cur, sep, mode, cont });
    cur = ''; sep = next; cont = false;
  };
  const open = (tick) => {
    const parent = firstCmd(tokenize(cur));
    const m = PRINT_CMDS.has(parent) || mode === 'print' ? 'print' : 'capture';
    flush('$(');
    stack.push({ mode, q, tick });
    mode = m; q = null;
  };
  const close = () => {
    flush(')');
    ({ mode, q } = stack.pop());
    cont = true;
  };
  for (let i = 0; i < text.length; i++) {
    const ch = text[i], nx = text[i + 1], pv = text[i - 1];
    if (q === "'") { cur += ch; if (ch === "'") q = null; continue; }
    if (ch === '$' && nx === '(') { open(false); i++; continue; }
    if (ch === '`') {
      if (stack.length && stack[stack.length - 1].tick) close();
      else open(true);
      continue;
    }
    if (q === '"') { cur += ch; if (ch === '"') q = null; continue; }
    if (ch === '"' || ch === "'") { q = ch; cur += ch; continue; }
    if (ch === '#' && (cur === '' || /\s$/.test(cur))) break;
    if (ch === ')' && stack.length) { close(); continue; }
    if (ch === ';' || ch === ')') { flush(';'); continue; }
    if (ch === '|') { if (nx === '|') i++; flush(nx === '|' ? '||' : '|'); continue; }
    if (ch === '&') {
      if (nx === '&') { i++; flush('&&'); continue; }
      if (pv !== '>' && pv !== '<' && nx !== '>') { flush(';'); continue; }
    }
    cur += ch;
  }
  flush('');
  return segs;
}

// 조각 해석: 명령, 인자(리다이렉션 제외), 표준 출력 리다이렉션 여부
function analyze(seg) {
  const toks = tokenize(seg.text);
  const args = [];
  let redir = false;
  for (let i = 0; i < toks.length; i++) {
    const m = !toks[i].q && /^(\d*)(&>>|&>|>>|>|<)(.*)$/.exec(toks[i].w);
    if (!m) { args.push(toks[i].w); continue; }
    const [, fd, op, rest] = m;
    if (op !== '<' && (fd === '' || fd === '1') && !rest.startsWith('&')) redir = true;
    if (rest === '') i++;
    if (op === '<') args.push(rest === '' ? toks[i]?.w : rest);
  }
  const cmd = seg.cont ? undefined : firstCmd(toks);
  return { cmd, args: args.slice(args.indexOf(cmd) + 1), redir, mode: seg.mode };
}

// curl 한 호출의 출력 옵션: { hasOut, files }
function curlOutputs(args) {
  const files = [];
  let hasOut = false;
  args.forEach((a, i) => {
    let f;
    if (a === '-o' || a === '--output') f = args[i + 1];
    else if (a.startsWith('--output=')) f = a.slice(9);
    else if (a === '-O' || a === '--remote-name') hasOut = true;
    if (f !== undefined) {
      hasOut = true;
      if (f !== '/dev/null') files.push(f);
    }
  });
  return { hasOut, files };
}

// 파이프로 이어진 조각 묶음(파이프라인)으로 나눈다.
function pipelines(text) {
  const out = [];
  for (const s of segments(text)) {
    const a = analyze(s);
    if (s.sep === '|' && out.length) out[out.length - 1].push(a);
    else out.push([a]);
  }
  return out.map((p) => p.filter((a) => a.cmd)).filter((p) => p.length);
}

const isReader = (a) =>
  OUT_CMDS.has(a.cmd) &&
  !(a.cmd === 'grep' && a.args.some((x) => /^-\w*q/.test(x))) &&
  !(a.cmd === 'sed' && a.args.some((x) => /^-\w*i/.test(x)));

export function publicLogProblems(workflows) {
  const problems = [];
  for (const name of Object.keys(workflows).sort()) {
    const lines = logicalLines(workflows[name]).map((l) => ({ ...l, pipes: pipelines(l.text) }));
    const files = new Set();
    for (const l of lines) {
      for (const p of l.pipes) {
        for (const a of p) if (a.cmd === 'curl') curlOutputs(a.args).files.forEach((f) => files.add(f));
      }
    }
    for (const { text, line, pipes } of lines) {
      const found = new Set();
      for (const p of pipes) {
        const last = p[p.length - 1];
        const closed = last.redir || SAFE_SINK.has(last.cmd) || (last.cmd === 'grep' && !isReader(last));
        if (closed || p[0].mode === 'capture') continue;
        for (const a of p) {
          if (a.redir) continue;
          if (isReader(a)) for (const f of files) if (a.args.includes(f)) found.add(`응답 본문 출력 (${f})`);
          const direct = a.cmd === 'curl' && !curlOutputs(a.args).hasOut;
          if (direct && (p.length === 1 || p.slice(1).some(isReader))) found.add('응답 본문 출력 (curl 표준 출력)');
        }
      }
      for (const m of found) problems.push(`${name}:${line} ${m}`);
      if (/\becho\b/.test(text) && text.includes(OLD_EMPTY)) problems.push(`${name}:${line} 옛 빈 데이터 문구`);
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

test('실제 워크플로 = PENDING_PM_PR', () => {
  const dir = new URL('../.github/workflows/', import.meta.url);
  const all = {};
  for (const f of readdirSync(dir)) {
    if (/\.ya?ml$/.test(f)) all[f] = readFileSync(new URL(f, dir), 'utf8');
  }
  assert.deepEqual(publicLogProblems(all), PENDING_PM_PR);
});
