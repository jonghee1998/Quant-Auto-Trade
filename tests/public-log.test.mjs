// 공개 로그 규칙(docs/ORCH_MANUAL.md '## 공개 로그 규칙')의 워크플로 본문 검사.
// .github/workflows/*.yml은 읽기만 한다. curl로 받은 응답 파일을 로그에 찍는 줄과 옛 빈 데이터 문구를 잡는다.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';

const OLD_EMPTY_WORDING = '예시 ' + '값';

const PRINT_COMMANDS = ['head', 'cat', 'tail', 'sed', 'less', 'more', 'tee', 'awk', 'jq', 'grep', 'strings', 'xxd', 'od', 'nl'];
// curl의 -o <파일>·-so <파일>·--output <파일>·--output=<파일>. 파일 이름은 따옴표로 감싸져 있어도 된다.
const OUTPUT_FLAG = /(?:^|\s)(?:-[A-Za-z]*o|--output)(?:\s+|=)(["']?)([^\s"';|&()]+)\1/g;
const escapeRe = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

// 주석이 아닌 줄을 줄 끝 백슬래시 기준으로 합친다. line은 합치기 전 원래 줄 번호(시작 줄).
function logicalLines(body) {
  const raw = body.replace(/\r/g, '').split('\n');
  const out = [];
  let cur = null;
  for (let i = 0; i < raw.length; i++) {
    const line = raw[i];
    if (cur === null && line.trim().startsWith('#')) continue;
    const cont = /\\\s*$/.test(line);
    const text = cont ? line.replace(/\\\s*$/, ' ') : line;
    if (cur === null) cur = { line: i + 1, text };
    else cur.text += text;
    if (!cont) {
      out.push(cur);
      cur = null;
    }
  }
  if (cur !== null) out.push(cur);
  return out;
}

export function publicLogProblems(workflows) {
  const problems = [];
  for (const [name, body] of Object.entries(workflows)) {
    const lines = logicalLines(body);
    const files = new Set();
    for (const { text } of lines) {
      if (!/\bcurl\b/.test(text)) continue;
      for (const m of text.matchAll(OUTPUT_FLAG)) if (m[2] !== '/dev/null') files.add(m[2]);
    }
    for (const { line, text } of lines) {
      const found = [];
      if (/\becho\b/.test(text) && text.includes(OLD_EMPTY_WORDING)) found.push(`${name}:${line} 옛 빈 데이터 문구`);
      for (const f of files) {
        const re = new RegExp(
          `(?:^|[\\s(|;&\`])(?:${PRINT_COMMANDS.join('|')})(?=\\s)[^|;&\`]*?\\s<?\\s*(["']?)${escapeRe(f)}\\1(?![\\w./-])`,
        );
        if (re.test(text)) found.push(`${name}:${line} 응답 본문 출력 (${f})`);
      }
      problems.push(...found);
    }
  }
  return problems;
}

// ---- 가짜 워크플로 문자열로 경계 검사 ----

const wf = (...lines) => lines.join('\n');
const check = (body) => publicLogProblems({ 'fake.yml': body });

test('③ curl -o /dev/null -w 상태 코드와 echo "$code $p"만 있으면 통과', () => {
  assert.deepEqual(check(wf(
    'run: |',
    "  code=$(curl -s -o /dev/null -w '%{http_code}' \"$base$p\")",
    '  echo "$code $p"',
  )), []);
});

test('④ curl -o body.html 뒤 rm -f body.html·wc -c만 있으면 통과', () => {
  assert.deepEqual(check(wf(
    '  curl -s -o body.html "$u"',
    '  wc -c body.html',
    '  rm -f body.html',
  )), []);
});

test('⑤ 주석 줄(# head body.html)에만 출력이 있으면 통과', () => {
  assert.deepEqual(check(wf(
    '  curl -s -o body.html "$u"',
    '  # head body.html',
  )), []);
});

test('⑥ 다른 파일 이름(head notes.txt)을 출력하면 통과', () => {
  assert.deepEqual(check(wf(
    '  curl -s -o body.html "$u"',
    '  head notes.txt',
  )), []);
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
  assert.deepEqual(check(wf(
    '  curl -s -o body.html "$u"',
    '  head -c 800 body.html',
  )), ['fake.yml:2 응답 본문 출력 (body.html)']);
});

test('② 같은 파일을 cat으로 출력하면 잡힌다', () => {
  assert.deepEqual(check(wf(
    '  curl -s -o body.html "$u"',
    '  cat body.html',
  )), ['fake.yml:2 응답 본문 출력 (body.html)']);
});

test('⑦ echo 줄의 옛 빈 데이터 문구는 잡힌다', () => {
  assert.deepEqual(check(wf(
    'run: |',
    `  echo "DATABASE_URL 없음 — ${OLD_EMPTY_WORDING}으로 표시"`,
  )), ['fake.yml:2 옛 빈 데이터 문구']);
});

test('⑩ --output body.html 뒤 head는 잡힌다', () => {
  assert.deepEqual(check(wf(
    '  curl -s --output body.html "$u"',
    '  head body.html',
  )), ['fake.yml:2 응답 본문 출력 (body.html)']);
});

test('⑪ 따옴표 파일명 curl -o "body.html" 뒤 head "body.html"은 잡힌다', () => {
  assert.deepEqual(check(wf(
    '  curl -s -o "body.html" "$u"',
    '  head "body.html"',
  )), ['fake.yml:2 응답 본문 출력 (body.html)']);
});

test('⑫ echo "$(cat body.html)"은 잡힌다', () => {
  assert.deepEqual(check(wf(
    '  curl -s -o body.html "$u"',
    '  echo "$(cat body.html)"',
  )), ['fake.yml:2 응답 본문 출력 (body.html)']);
});

for (const cmd of ['tail -n 20 body.html', "sed 's/<[^>]*>//g' body.html", 'less body.html', 'tee -a log.txt < body.html']) {
  test(`⑬ ${cmd.split(' ')[0]}로 출력하면 잡힌다`, () => {
    assert.deepEqual(check(wf(
      '  curl -s -o body.html "$u"',
      `  ${cmd}`,
    )), ['fake.yml:2 응답 본문 출력 (body.html)']);
  });
}

test('⑬ tee로 응답 파일을 로그와 함께 쓰면 잡힌다', () => {
  assert.deepEqual(check(wf(
    '  curl -s -o body.html "$u"',
    '  cat notes.txt | tee body.html',
  )), ['fake.yml:2 응답 본문 출력 (body.html)']);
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
  assert.deepEqual(check(wf(
    '  curl -s -o body.html "$u"',
    '  head -c 800 \\',
    '    body.html',
  )), ['fake.yml:2 응답 본문 출력 (body.html)']);
});

test('URL 안의 cat 같은 낱말은 출력 명령으로 보지 않는다', () => {
  assert.deepEqual(check(wf(
    '  curl -s -o body.html "$base/cat/body.html"',
  )), []);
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
