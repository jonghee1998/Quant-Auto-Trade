// 워크플로가 외부 응답 본문을 공개 Actions 로그에 찍는 줄을 잡는 오프라인 검사.
// bash 해석기가 아니라 흔한 실수를 잡는 줄 단위 패턴 검사다(경계 ①~⑮ + echo '옛 빈 데이터 문구').
// 범위 밖: 파일 디스크립터 복제·추가 FD(>&3, 3>, 4>&2), 표준 입력의 부분 읽기·소비 추적
// (read·mapfile·readarray·dd·head -n 0 등 옵션 해석), 분기·반복별 변수 추적, 셸 함수 인자,
// eval·bash -c·sh -c 안쪽, 프로세스 치환 <(…)·>(…), 그룹 { }·( )의 입력 공유, sed w 명령,
// 경로 표기 정규화(tmp//body, tmp/./body).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';

const OUT_CMDS = 'head|cat|tail|sed|less|more|tee|tac|nl|awk|grep';
const OLD_EMPTY = '예시 값';

const esc = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
const unquote = (s) => s.replace(/^(["'])(.*)\1$/, '$2');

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

// curl의 -o/--output 파일 이름(/dev/null 제외)
function curlFiles(text) {
  if (!/\bcurl\b/.test(text)) return [];
  const re = /(?:^|\s)(?:-o|--output)(?:\s+|=)("[^"]+"|'[^']+'|[^\s;|&)"']+)/g;
  const files = [];
  for (const m of text.matchAll(re)) {
    const f = unquote(m[1]);
    if (f !== '/dev/null') files.push(f);
  }
  return files;
}

function printsFile(text, file) {
  const f = esc(file);
  const re = new RegExp(
    `(?:^|[\\s;|&(\`"'])(?:${OUT_CMDS})(?![\\w-])[^\\n]*?(?<![\\w./-])["']?${f}["']?(?![\\w./-])`,
  );
  return re.test(text);
}

export function publicLogProblems(workflows) {
  const problems = [];
  for (const name of Object.keys(workflows).sort()) {
    const lines = logicalLines(workflows[name]);
    const files = new Set(lines.flatMap((l) => curlFiles(l.text)));
    for (const { text, line } of lines) {
      for (const f of files) {
        if (printsFile(text, f)) problems.push(`${name}:${line} 응답 본문 출력 (${f})`);
      }
      if (/\becho\b/.test(text) && text.includes(OLD_EMPTY)) {
        problems.push(`${name}:${line} 옛 빈 데이터 문구`);
      }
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

test('통과: 상태 코드만 / 지우기 / 주석 / 다른 파일 / 새 문구 / 빈 객체', () => {
  assert.deepEqual(bad(`code=$(curl -o /dev/null -w '%{http_code}' "$u")\necho "$code $p"`), []);
  assert.deepEqual(bad(`curl -s -o body.html "$u"\nrm -f body.html`), []);
  assert.deepEqual(bad(`curl -o body.html "$u"\n# head body.html\nwc -c body.html`), []);
  assert.deepEqual(bad(`curl -o body.html "$u"\nhead notes.txt`), []);
  assert.deepEqual(bad(`echo "DATABASE_URL 없음 — 데이터 연결 중으로 표시(DB 미설정)"`), []);
  assert.deepEqual(publicLogProblems({}), []);
});

test('실패: head·cat·--output·따옴표·명령 치환', () => {
  assert.deepEqual(bad(`curl -s -o body.html "$u"\nhead -c 800 body.html`), [
    'x.yml:2 응답 본문 출력 (body.html)',
  ]);
  assert.equal(bad(`curl -o body.html "$u"\ncat body.html`).length, 1);
  assert.equal(bad(`curl --output body.html "$u"\nhead body.html`).length, 1);
  assert.equal(bad(`curl -o "body.html" "$u"\nhead "body.html"`).length, 1);
  assert.equal(bad(`curl -o body.html "$u"\necho "$(cat body.html)"`).length, 1);
});

test('실패: tail·sed·less·tee 각각', () => {
  for (const c of ['tail', 'sed p', 'less', 'tee']) {
    assert.equal(bad(`curl -o body.html "$u"\n${c} body.html`).length, 1, c);
  }
});

test('실패: 옛 빈 데이터 문구(echo 줄)', () => {
  assert.deepEqual(bad(`echo "DATABASE_URL 없음 — 예시 값으로 표시"`), [
    'x.yml:1 옛 빈 데이터 문구',
  ]);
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

test('실제 워크플로 = PENDING_PM_PR', () => {
  const dir = new URL('../.github/workflows/', import.meta.url);
  const all = {};
  for (const f of readdirSync(dir)) {
    if (/\.ya?ml$/.test(f)) all[f] = readFileSync(new URL(f, dir), 'utf8');
  }
  assert.deepEqual(publicLogProblems(all), PENDING_PM_PR);
});
