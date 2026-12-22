// 워크플로 run 단계에서 파이썬·노드 출력을 파이프로 넘기면서 pipefail을 켜지 않은 줄을 잡는 오프라인 검사.
// GitHub Actions 리눅스 러너는 shell을 적지 않으면 bash -e(pipefail 꺼짐)로 돌린다. 그러면
// 'python … | tee …'에서 파이썬이 실패해도 tee의 성공이 결과가 되어 실행이 초록색으로 끝난다.
// shell: bash는 bash -eo pipefail로 돈다. 그래서 set -o pipefail 또는 같은 단계의 shell: bash가 필요하다.
// bash 해석기가 아니라 흔한 모양을 읽는 검사다.
//
// 범위 밖(지원하지 않음, 현재 결과를 테스트로 고정): 'run: >' 접힌 블록(안에 파이프가 있어도 0건),
// 키 없는 목록 블록(- |), 일반 YAML 전체 문법(여러 줄 평문 값·앵커·flow 표기 등),
// 그룹 { }·( ) 전체를 파이프로 넘기기, for…done | 명령, env·timeout·sudo 같은 실행 보조 명령 뒤에 오는 명령,
// 조건 안에서만 켠 pipefail(켠 것으로 봄), 셸을 따로 띄워 문자열을 실행하는 형태(bash -c "…")의 안쪽,
// 다른 명령(gh·psql 등)의 실패 숨김, 파이썬이 스스로 오류를 삼키고 0으로 끝나는 경우,
// job·워크플로의 defaults.run.shell(읽지 않으므로 그것만 있으면 위반으로 나옴),
// 위 설명에 적은 표 밖의 셸 복합 구문.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';

// ── 셸 본문 읽기 ─────────────────────────────────────────────
const CMD = /^(?:python[0-9.]*|node|npm|npx)$/;
const SKIP_WORDS = new Set(['if', 'then', 'do', 'else', 'elif', 'while', 'until', '!', 'time', '{']);
const ASSIGN = /^[A-Za-z_][A-Za-z0-9_]*=/;

function newFrame(type) {
  return { type, quote: null, depth: 0, words: [], word: '', started: false, wline: 0, subPf: [], savedPf: false };
}

// lines: 본문 줄들(공백 제거 후), lineNos: 각 줄의 파일 줄 번호. 위반 줄 번호 배열을 돌려준다.
// initialPf: 단계의 shell이 bash(-eo pipefail)면 true로 시작해 이후 set +o pipefail도 따라간다.
function shellProblems(lines, lineNos, initialPf = false) {
  const src = lines.join('\n');
  const out = [];
  let pf = initialPf;
  let i = 0;
  let phys = 0; // 물리 줄 위치
  let rep = 0; // 보고 줄 위치(백슬래시로 합친 줄은 시작 줄)
  const stack = [newFrame('top')];
  const pending = []; // 읽을 here-doc 표식
  const cur = () => stack[stack.length - 1];
  const nl = (continuation) => { phys += 1; if (!continuation) rep = phys; };
  const startWord = (f) => { if (!f.started) { f.started = true; f.wline = rep; } };
  const add = (f, ch) => { startWord(f); f.word += ch; };
  const flushWord = (f) => {
    if (f.started) f.words.push({ text: f.word, line: f.wline });
    f.word = '';
    f.started = false;
  };
  const applySet = (args) => {
    for (let k = 0; k < args.length; k += 1) {
      if (/^[-+][A-Za-z]*o$/.test(args[k]) && args[k + 1] === 'pipefail') {
        pf = args[k][0] === '-';
        k += 1;
      }
    }
  };
  const finish = (f, kind) => {
    flushWord(f);
    const ws = f.words;
    f.words = [];
    let k = 0;
    while (k < ws.length && (SKIP_WORDS.has(ws[k].text) || ASSIGN.test(ws[k].text))) k += 1;
    if (k >= ws.length) return;
    const w = ws[k];
    if (kind === 'pipe') {
      if (CMD.test(w.text) && !pf) out.push(lineNos[w.line]);
    } else if (w.text === 'set') {
      applySet(ws.slice(k + 1).map((x) => x.text));
    }
  };
  // 명령 치환·( ) 서브셸은 자식 셸이라 안쪽 set이 바깥 pipefail 상태를 바꾸지 않는다.
  const push = (type) => { startWord(cur()); const nf = newFrame(type); nf.savedPf = pf; stack.push(nf); };
  const pop = () => {
    finish(cur(), 'sep');
    pf = cur().savedPf;
    stack.pop();
    add(cur(), '\u0001');
  };
  const skipBrace = (f) => { // ${ … } 와 ${{ … }} 는 안쪽을 글자로 읽는다
    add(f, '\u0002');
    let d = 0;
    i += 1;
    while (i < src.length) {
      const ch = src[i];
      if (ch === '{') d += 1;
      if (ch === '}') d -= 1;
      if (ch === '\n') nl(false);
      i += 1;
      if (d === 0) break;
    }
  };
  const skipHeredocs = () => { // 줄바꿈 글자 위치에서 시작
    nl(false);
    i += 1;
    while (pending.length) {
      const hd = pending.shift();
      while (i < src.length) {
        let eol = src.indexOf('\n', i);
        if (eol < 0) eol = src.length;
        const line = src.slice(i, eol);
        i = eol;
        if (i < src.length) { nl(false); i += 1; }
        if ((hd.strip ? line.replace(/^\t+/, '') : line) === hd.marker) break;
      }
    }
  };
  const readHeredoc = (f) => { // src[i..] 가 '<<'
    let j = i + 2;
    let strip = false;
    if (src[j] === '-') { strip = true; j += 1; }
    while (src[j] === ' ' || src[j] === '\t') j += 1;
    let marker = '';
    if (src[j] === "'" || src[j] === '"') {
      const k = src.indexOf(src[j], j + 1);
      if (k >= 0) { marker = src.slice(j + 1, k); j = k + 1; }
    } else {
      const m = /^[^\s;|&<>()]+/.exec(src.slice(j));
      if (m) { marker = m[0].replace(/\\/g, ''); j += m[0].length; }
    }
    if (!marker || marker.includes('\n')) { add(f, '<<'); i += 2; return; }
    flushWord(f);
    pending.push({ marker, strip });
    i = j;
  };

  while (i < src.length) {
    const f = cur();
    const c = src[i];
    if (f.quote === "'") {
      if (c === "'") f.quote = null; else add(f, c);
      if (c === '\n') nl(false);
      i += 1;
      continue;
    }
    if (f.quote === '"') {
      if (c === '"') { f.quote = null; i += 1; continue; }
      if (c === '\\') {
        const n = src[i + 1];
        if (n === '\n') { i += 2; nl(true); continue; }
        if (n === '"' || n === '\\' || n === '$' || n === '`') { add(f, n); i += 2; continue; }
        add(f, c);
        i += 1;
        continue;
      }
      if (c === '$' && src[i + 1] === '(') { push('subst'); i += 2; continue; }
      if (c === '$' && src[i + 1] === '{') { skipBrace(f); continue; }
      if (c === '`') { push('backtick'); i += 1; continue; }
      add(f, c);
      if (c === '\n') nl(false);
      i += 1;
      continue;
    }
    switch (c) {
      case ' ':
      case '\t':
        flushWord(f);
        i += 1;
        break;
      case '\n':
        finish(f, 'sep');
        if (pending.length) skipHeredocs(); else { nl(false); i += 1; }
        break;
      case '\\': {
        const n = src[i + 1];
        if (n === '\n') { i += 2; nl(true); } else if (n === undefined) { i += 1; } else { add(f, n); i += 2; }
        break;
      }
      case "'": startWord(f); f.quote = "'"; i += 1; break;
      case '"': startWord(f); f.quote = '"'; i += 1; break;
      case '`':
        if (f.type === 'backtick') pop(); else push('backtick');
        i += 1;
        break;
      case '$':
        if (src[i + 1] === '(') { push('subst'); i += 2; } else if (src[i + 1] === '{') skipBrace(f);
        else { add(f, '$'); i += 1; }
        break;
      case '#':
        if (!f.started) { while (i < src.length && src[i] !== '\n') i += 1; } else { add(f, c); i += 1; }
        break;
      case '(':
        finish(f, 'sep');
        f.depth += 1;
        f.subPf.push(pf);
        i += 1;
        break;
      case ')':
        finish(f, 'sep');
        i += 1;
        if (f.depth > 0) { f.depth -= 1; pf = f.subPf.pop(); } else if (f.type === 'subst') pop();
        break;
      case ';':
        finish(f, 'sep');
        i += 1;
        break;
      case '&':
        if (src[i - 1] === '>' || src[i - 1] === '<' || src[i + 1] === '>') { add(f, c); i += 1; } else if (src[i + 1] === '&') { finish(f, 'sep'); i += 2; } else { finish(f, 'sep'); i += 1; }
        break;
      case '|':
        if (src[i + 1] === '|') { finish(f, 'sep'); i += 2; } else if (src[i + 1] === '&') { finish(f, 'pipe'); i += 2; } else { finish(f, 'pipe'); i += 1; }
        break;
      case '<':
        if (src.startsWith('<<<', i)) { add(f, '<<<'); i += 3; } else if (src.startsWith('<<', i) && f.depth === 0) readHeredoc(f);
        else { add(f, c); i += 1; }
        break;
      default:
        add(f, c);
        i += 1;
    }
  }
  for (let k = stack.length - 1; k >= 0; k -= 1) finish(stack[k], 'sep');
  return out;
}

// ── YAML 읽기 ────────────────────────────────────────────────
const indentOf = (l) => l.length - l.trimStart().length;
// 블록 표시: | 또는 > 바로 뒤의 토큰만. 부호(-/+)와 숫자(1~9)는 각각 최대 하나, 순서 자유.
const BLOCK_TOKEN = /^(?:[-+][1-9]?|[1-9][-+]?)?$/;
const HEADER = /^( *(?:- +)*)([A-Za-z_][\w.-]*) *: +([|>])(\S*)(?: +#.*)? *$/;

// 블록마다 헤더를 한 번만 읽어 종류·명시 들여쓰기·본문 구간을 기록한다(단계 탐색과 run 추출이 함께 씀).
function readBlocks(lines) {
  const blocks = [];
  const inBody = new Array(lines.length).fill(false);
  let i = 0;
  while (i < lines.length) {
    const m = HEADER.exec(lines[i]);
    if (!m || !BLOCK_TOKEN.test(m[4])) { i += 1; continue; }
    const keyCol = m[1].length;
    let j = i + 1;
    while (j < lines.length && (lines[j].trim() === '' || indentOf(lines[j]) > keyCol)) j += 1;
    const digit = /[1-9]/.exec(m[4]);
    let content;
    if (digit) {
      content = keyCol + Number(digit[0]);
    } else {
      let k = i + 1;
      while (k < j && lines[k].trim() === '') k += 1;
      content = k < j ? indentOf(lines[k]) : keyCol + 1;
    }
    blocks.push({ key: m[2], style: m[3], header: i, start: i + 1, end: j, content });
    for (let k = i + 1; k < j; k += 1) inBody[k] = true;
    i = j;
  }
  return { blocks, inBody };
}

function scalar(raw) {
  const v = raw.trim();
  if (v[0] === '"') {
    const m = /^"((?:[^"\\]|\\.)*)"/.exec(v);
    if (m) return m[1].replace(/\\(["\\])/g, '$1');
  }
  if (v[0] === "'") {
    const m = /^'((?:[^']|'')*)'/.exec(v);
    if (m) return m[1].replace(/''/g, "'");
  }
  const c = v.search(/ #/);
  return c >= 0 ? v.slice(0, c).trim() : v;
}

// 입력 { 파일이름: 본문 } → '파일이름:줄번호' 배열(파일 이름 순, 줄 번호 순).
export function pipefailProblems(workflows) {
  const result = [];
  for (const name of Object.keys(workflows).sort()) {
    const lines = String(workflows[name]).split(/\r?\n/);
    const { blocks, inBody } = readBlocks(lines);
    const byHeader = new Map(blocks.map((b) => [b.header, b]));
    const found = new Set();
    for (let i = 0; i < lines.length; i += 1) {
      if (inBody[i]) continue;
      const m = /^( *)- +/.exec(lines[i]);
      if (!m) continue;
      const dash = m[1].length;
      const keyCol = m[0].length;
      let e = i + 1;
      while (e < lines.length) {
        if (!inBody[e] && lines[e].trim() !== '' && !/^ *#/.test(lines[e]) && indentOf(lines[e]) <= dash) break;
        e += 1;
      }
      let run = null;
      let shell = '';
      for (let k = i; k < e; k += 1) {
        if (inBody[k]) continue;
        if (k > i && indentOf(lines[k]) !== keyCol) continue;
        const km = /^([A-Za-z_][\w-]*):(?: +(.*))?$/.exec(lines[k].slice(keyCol));
        if (!km) continue;
        if (km[1] === 'run' && !run) run = { line: k, value: km[2] ?? '' };
        else if (km[1] === 'shell') shell = scalar(km[2] ?? '');
      }
      if (!run) continue;
      const b = byHeader.get(run.line);
      let body;
      let nos;
      if (b && b.key === 'run') {
        if (b.style !== '|') continue; // 'run: >' 접힌 블록은 지원하지 않음
        body = [];
        nos = [];
        for (let k = b.start; k < b.end; k += 1) {
          let s = 0;
          while (s < b.content && lines[k][s] === ' ') s += 1;
          body.push(lines[k].slice(s));
          nos.push(k + 1);
        }
      } else {
        if (run.value.trim() === '') continue;
        body = [scalar(run.value)];
        nos = [run.line + 1];
      }
      for (const n of shellProblems(body, nos, shell === 'bash')) found.add(n);
    }
    for (const n of [...found].sort((a, b) => a - b)) result.push(`${name}:${n}`);
  }
  return result;
}

// ── 테스트 보조 ──────────────────────────────────────────────
const P = (src) => pipefailProblems({ 'x.yml': src });
const B = (...body) => P(['- run: |', ...body.map((l) => `    ${l}`)].join('\n')); // 본문 i번째 줄 = 파일 i+2줄
const X = (...n) => n.map((v) => `x.yml:${v}`);

test('빈 입력은 빈 배열', () => {
  assert.deepEqual(pipefailProblems({}), []);
  assert.deepEqual(P(''), []);
  assert.deepEqual(P('- run:'), []);
  assert.deepEqual(B('   ', ''), []);
});

test('표 ①~⑫ 위반 줄 번호', () => {
  // ①
  assert.deepEqual(P('- run: python -m x | tee a.md'), X(1));
  // ②
  assert.deepEqual(B('[[ "$M" =~ ^[0-9]+$ ]] || { echo 숫자; exit 1; }', 'python -u -m x | tee -a "$GITHUB_STEP_SUMMARY"'), X(3));
  // ③ 앞 단계에만 set
  assert.deepEqual(P('- run: set -o pipefail\n- run: python -m x | tee a'), X(2));
  // ④ set이 파이썬 줄 뒤
  assert.deepEqual(B('python -m x | tee a', 'set -o pipefail'), X(2));
  // ⑤ 주석만
  assert.deepEqual(B('# set -o pipefail', 'python -m x | tee a'), X(3));
  // ⑥ echo 문자열만
  assert.deepEqual(B('echo "set -o pipefail"', 'python -m x | tee a'), X(3));
  // ⑦ 켠 뒤 끔
  assert.deepEqual(B('set -o pipefail', 'set +o pipefail', 'python -m x | tee a'), X(4));
  // ⑧ 백슬래시로 나뉜 줄은 시작 줄
  assert.deepEqual(B('echo hi', 'python -m x \\', '  --a 1 | tee a'), X(3));
  assert.deepEqual(B('python -m x \\', '  | tee a'), X(2));
  // ⑨
  assert.deepEqual(B('A=1 python3 -m x | tee a'), X(2));
  assert.deepEqual(B('if python -m x | tee a; then', '  :', 'fi'), X(2));
  assert.deepEqual(B('case "$k" in', '  one) python -m x | tee a ;;', 'esac'), X(3));
  assert.deepEqual(B('v=$(python -m x | tail -1)'), X(2));
  assert.deepEqual(B('python -m x |& tee a'), X(2));
  assert.deepEqual(B('python -m x 2>&1 | tee a'), X(2));
  assert.deepEqual(B('python3.12 -m x | tee a'), X(2));
  // ⑩ shell: sh 는 인정하지 않음 (순서 두 방향)
  assert.deepEqual(P('- shell: sh\n  run: python -m x | tee a'), X(2));
  assert.deepEqual(P('- run: python -m x | tee a\n  shell: sh'), X(1));
  assert.deepEqual(P('- shell: "bash {0}"\n  run: python -m x | tee a'), X(2));
  // ⑪ defaults.run.shell 만 있음 → 위반
  assert.deepEqual(P(['defaults:', '  run:', '    shell: bash', 'jobs:', '  a:', '    steps:', '      - run: python -m x | tee a'].join('\n')), X(7));
  // ⑫
  assert.deepEqual(B('node a.mjs | tee a', 'npm run x | tee a', 'npx x | tee a'), X(2, 3, 4));
  // 파일 이름 순, 줄 번호 순
  assert.deepEqual(
    pipefailProblems({ 'b.yml': '- run: node a | tee a', 'a.yml': '- run: node a | tee a\n- run: npm x | tee a' }),
    ['a.yml:1', 'a.yml:2', 'b.yml:1'],
  );
});

test('⑬ 따옴표·치환·이어짐 위반 줄 번호', () => {
  // (1) 한 줄 run 전체가 따옴표
  assert.deepEqual(P('- run: "python -m x | tee a"'), X(1));
  assert.deepEqual(P("- run: 'python -m x | tee a'"), X(1));
  // (2) 여러 줄 따옴표 — 위반 줄은 명령 단어 줄
  assert.deepEqual(B('echo hi', 'python3 -c "', 'print(1)', '" | tee a'), X(3));
  assert.deepEqual(B('echo hi', "python3 -c '", 'print(1)', "' | tee a"), X(3));
  // (3) 큰따옴표 안 치환과 백틱
  assert.deepEqual(B('v="$(python -m x | tail -1)"'), X(2));
  assert.deepEqual(B('v=`python -m x | tail -1`'), X(2));
  // (4) 줄 끝 파이프
  assert.deepEqual(B('python -m x |', 'tee a'), X(2));
  assert.deepEqual(B('python -m x |&', '  tee a'), X(2));
  // (5) 주석 붙은 블록 표시와 명시 들여쓰기 블록
  assert.deepEqual(P('- run: |  # 주석\n    python -m x | tee a'), X(2));
  assert.deepEqual(P('- run: |2-\n    python -m x | tee a'), X(2));
  // 따옴표 안의 | 는 파이프가 아니다 / 여러 줄 따옴표 뒤에 이어지는 위반
  assert.deepEqual(B('echo "a', 'python -m x | tee a', '"'), []);
  assert.deepEqual(B('echo "a', 'b"; python -m x | tee a'), X(3));
});

test('⑭ here-doc 네 경우', () => {
  // (a) 시작 줄 위반 1건
  assert.deepEqual(B("python3 - <<'PY' | tee a", 'print(1)', 'PY'), X(2));
  // (b) 본문 안의 set은 켜짐이 아니다
  assert.deepEqual(B("cat <<'EOF'", 'set -o pipefail', 'EOF', 'python -m x | tee a'), X(5));
  // (c) 본문 안의 파이프 글은 0건
  assert.deepEqual(B("cat <<'EOF'", 'python x | tee a', 'EOF'), []);
  // (d) 홀수 따옴표 본문이 따옴표 상태를 깨지 않는다
  assert.deepEqual(B("cat <<'EOF'", `it's "odd`, 'EOF', 'python -m x | tee a'), X(5));
  // <<- (앞 탭 제거), 큰따옴표 표식, 표식 없는 here-doc은 본문 끝까지
  assert.deepEqual(B('cat <<-"END"', '\tpython x | tee a', '\tEND', 'python -m x | tee b'), X(5));
  assert.deepEqual(B('cat <<EOF', 'python x | tee a'), []);
  // <<< 는 here-string 이라 본문을 건너뛰지 않는다
  assert.deepEqual(B('python -m x <<< "a" | tee a', 'python -m y | tee b'), X(2, 3));
  // 같은 줄에 here-doc이 두 개
  assert.deepEqual(B('cat <<A <<B', 'python x | tee a', 'A', 'python y | tee a', 'B', 'python -m z | tee c'), X(7));
});

test('⑮ set 표기 위반', () => {
  assert.deepEqual(B('set -e', 'python -m x | tee a'), X(3));
  assert.deepEqual(B('set -o errexit', 'python -m x | tee a'), X(3));
  assert.deepEqual(B('set +eo pipefail', 'python -m x | tee a'), X(3));
  assert.deepEqual(B('set -o pipefail; set +o pipefail; python -m x | tee a'), X(2));
  // 같은 줄이면 앞뒤 순서를 따른다
  assert.deepEqual(B('python -m x | tee a; set -o pipefail'), X(2));
});

test('정상 set 표기는 0건', () => {
  for (const s of ['set -o pipefail', 'set -eo pipefail', 'set -euo pipefail', 'set -e -o pipefail', 'set -uo pipefail', 'set -euxo pipefail', 'set -o errexit -o pipefail']) {
    assert.deepEqual(B(s, 'python -m x | tee a'), [], s);
  }
  assert.deepEqual(B('set -o pipefail; python -m x | tee a'), []);
  // 꺼진 뒤 다시 켬
  assert.deepEqual(B('set +o pipefail', 'set -o pipefail', 'python -m x | tee a'), []);
});

test('shell: bash 단계도 set +o pipefail 뒤는 위반', () => {
  const S = (...body) => P(['- shell: bash', '  run: |', ...body.map((l) => `    ${l}`)].join('\n'));
  const R = (...body) => P(['- run: |', ...body.map((l) => `    ${l}`), '  shell: bash'].join('\n'));
  assert.deepEqual(S('python -m x | tee a'), []);
  assert.deepEqual(S('set +o pipefail', 'python -m x | tee a'), X(4));
  assert.deepEqual(R('set +o pipefail', 'python -m x | tee a'), X(3));
  assert.deepEqual(S('set +eo pipefail', 'python -m x | tee a'), X(4));
  assert.deepEqual(S('set +o pipefail', 'set -o pipefail', 'python -m x | tee a'), []);
  assert.deepEqual(S('set -o pipefail', 'set +o pipefail', 'python -m x | tee a'), X(5));
  assert.deepEqual(S('python -m x | tee a', 'set +o pipefail', 'python -m y | tee b'), X(5));
  assert.deepEqual(S('v=$(set +o pipefail)', 'python -m x | tee a'), []);
  assert.deepEqual(S('(set +o pipefail)', 'python -m x | tee a'), []);
  assert.deepEqual(S('v=$(set +o pipefail; python -m x | tail -1)'), X(3));
  assert.deepEqual(P('- shell: bash\n  run: set +o pipefail; python -m x | tee a'), X(2));
  assert.deepEqual(P('- shell: bash {0}\n  run: python -m x | tee a'), X(2));
});

test('정상 그 밖의 모양은 0건', () => {
  assert.deepEqual(P('- shell: bash\n  run: python -m x | tee a'), []);
  assert.deepEqual(P('- run: python -m x | tee a\n  shell: bash'), []);
  assert.deepEqual(P('- run: python -m x > a.md'), []);
  assert.deepEqual(P('- run: python -m x || true'), []);
  assert.deepEqual(P('- run: printf x | python3 -c "a|b"'), []);
  assert.deepEqual(P('- run: python3 -c "a | b"'), []);
  assert.deepEqual(P('- run: echo "python -m x | tee a"'), []);
  assert.deepEqual(P('- run: echo python | tee a'), []);
  assert.deepEqual(B('# python -m x | tee a'), []);
  assert.deepEqual(P("- name: t\n  description: 'python x | tee a'\n  run: echo hi"), []);
  assert.deepEqual(P("- name: python x | tee a\n  env:\n    A: python x | tee a\n  run: echo hi"), []);
  // brief.yml 66~69줄 모양: 여러 줄 작은따옴표 python3 -c 를 echo "…$(…)" 로 감쌈
  assert.deepEqual(B(
    'echo "json=$(python3 -c \'import glob,json,os',
    'all_=sorted(f[len("brief-io/in-"):-5] for f in glob.glob("brief-io/in-*.json"))',
    "print(json.dumps([a for a in all_ if a]))')\" >> \"$GITHUB_OUTPUT\"",
  ), []);
  // GitHub 식 ${{ }} 안의 따옴표·|| 는 셸이 아니다
  assert.deepEqual(B('echo "${{ inputs.a || \'2\' }}" python | tee a'), []);
  assert.deepEqual(P('- run: python -m x'), []);
});

test('블록 표시 교차 표', () => {
  const marks = ['|', '|-', '|+', '|2-', '|-2', '|2+', '|+2'];
  const comments = ['', ' # 1', ' # 9'];
  const body = ['    cat <<EOF', '    python x | tee a', '    EOF', '    python y | tee b'];
  for (const m of marks) {
    for (const c of comments) {
      const head = `- run: ${m}${c}`;
      assert.deepEqual(P([head, ...body].join('\n')), X(5), head);
      // 2행 앞에 같은 들여쓰기의 set -o pipefail
      assert.deepEqual(P([head, '    set -o pipefail', ...body].join('\n')), [], `${head} +set`);
      // > 또는 name 키
      assert.deepEqual(P([`- run: >${m.slice(1)}${c}`, ...body].join('\n')), [], `> ${head}`);
      assert.deepEqual(P([`- name: ${m}${c}`, ...body].join('\n')), [], `name ${head}`);
      // 명시 숫자: 첫 본문 줄만 두 칸 더 들여씀
      if (/[1-9]/.test(m)) {
        assert.deepEqual(P([head, `  ${body[0]}`, ...body.slice(1)].join('\n')), X(5), `${head} 들여씀`);
      }
    }
  }
});

test('블록 본문 안의 목록 모양 줄은 단계가 아니다', () => {
  assert.deepEqual(P('- name: |\n    - run: python x | tee a'), []);
  assert.deepEqual(P('- run: >\n    - run: python x | tee a'), []);
  assert.deepEqual(P('- run: |\n    echo\n    - run: python x | tee a'), []);
});

test('치환·서브셸 안의 set은 바깥 pipefail 상태를 바꾸지 않는다', () => {
  // 안에서 켠 것은 바깥에 없음
  assert.deepEqual(B('v=$(set -o pipefail)', 'python -m x | tee a'), X(3));
  assert.deepEqual(B('v=`set -o pipefail`', 'python -m x | tee a'), X(3));
  assert.deepEqual(B('v="$(set -o pipefail)"', 'python -m x | tee a'), X(3));
  assert.deepEqual(B('(set -o pipefail)', 'python -m x | tee a'), X(3));
  assert.deepEqual(B('v=$(echo $(set -o pipefail))', 'python -m x | tee a'), X(3));
  // 안에서 끈 것도 바깥은 켜진 채
  assert.deepEqual(B('set -o pipefail', 'v=$(set +o pipefail)', 'python -m x | tee a'), []);
  assert.deepEqual(B('set -o pipefail', 'v=`set +o pipefail`', 'python -m x | tee a'), []);
  assert.deepEqual(B('set -o pipefail', '(set +o pipefail)', 'python -m x | tee a'), []);
  assert.deepEqual(B('set -o pipefail', 'v=$(set +o pipefail; echo 1)', 'v=$(set +o pipefail)', 'python -m x | tee a'), []);
  // 안쪽은 바깥 상태를 물려받고, 안에서 켠 뒤의 안쪽 파이프는 켜짐
  assert.deepEqual(B('set -o pipefail', 'v=$(python -m x | tail -1)'), []);
  assert.deepEqual(B('v=$(set -o pipefail; python -m x | tail -1)'), []);
  assert.deepEqual(B('v=$(set -o pipefail; python -m x | tail -1)', 'python -m y | tee a'), X(3));
  assert.deepEqual(B('set -o pipefail', 'v=$(set +o pipefail; python -m x | tail -1)'), X(3));
});

test('지원하지 않음은 현재 결과로 고정', () => {
  // 접힌 블록
  assert.deepEqual(P('- run: >\n    python -m x | tee a'), []);
  assert.deepEqual(P('- run: >-\n    python -m x | tee a'), []);
  // 키 없는 목록 블록
  assert.deepEqual(P('- |\n  python -m x | tee a'), []);
  // 표시 토큰이 규칙 밖이면 블록이 아니라 한 줄 값
  assert.deepEqual(P('- run: |ab\n    python -m x | tee a'), []);
  // 그룹·서브셸 전체를 파이프로
  assert.deepEqual(B('{ python -m x; } | tee a'), []);
  assert.deepEqual(B('( python -m x ) | tee a'), []);
  // for…done | 명령
  assert.deepEqual(B('for i in 1; do python -m x; done | tee a'), []);
  // 실행 보조 명령 뒤
  assert.deepEqual(B('env python -m x | tee a', 'timeout 5 node a | tee a', 'sudo npm x | tee a'), []);
  // 조건 안에서만 켠 pipefail은 켠 것으로 봄
  assert.deepEqual(B('if true; then set -o pipefail; fi', 'python -m x | tee a'), []);
  // 셸을 따로 띄워 문자열을 실행
  assert.deepEqual(B('bash -c "python -m x | tee a"'), []);
  // 다른 명령의 실패 숨김
  assert.deepEqual(B('gh api x | tee a', 'psql -c x | tee a'), []);
});

// ── 실제 워크플로 ────────────────────────────────────────────
// 워크플로를 고치는 PM PR이 같은 PR에서 이 목록을 비운다. 새 위반은 여기에 넣지 않고 워크플로를 고친다.
const PENDING_PIPEFAIL = ['kr-backfill.yml:39', 'kr-fund-backfill.yml:49', 'kr-fund-backfill.yml:76'];

function realWorkflows() {
  const dir = new URL('../.github/workflows/', import.meta.url);
  const out = {};
  for (const f of readdirSync(dir)) {
    if (/\.ya?ml$/.test(f)) out[f] = readFileSync(new URL(f, dir), 'utf8');
  }
  return out;
}

test('실제 워크플로 결과가 PENDING_PIPEFAIL과 같다', () => {
  const wf = realWorkflows();
  assert.ok(Object.keys(wf).length > 10, '워크플로를 읽지 못함');
  assert.deepEqual(pipefailProblems(wf), PENDING_PIPEFAIL);
});

test('실제 lab-kr 원본은 0건, set을 지운 사본은 1건', () => {
  const src = realWorkflows()['lab-kr.yml'];
  assert.ok(src.includes('set -o pipefail'));
  assert.deepEqual(pipefailProblems({ 'lab-kr.yml': src }), []);
  const stripped = src.replace(/set -o pipefail/g, ':');
  assert.notEqual(stripped, src);
  assert.equal(pipefailProblems({ 'lab-kr.yml': stripped }).length, 1);
});

test('ORCH_MANUAL에 워크플로 실패 숨김 방지 절이 있다', () => {
  const doc = readFileSync(new URL('../docs/ORCH_MANUAL.md', import.meta.url), 'utf8');
  const a = doc.indexOf('## 공개 로그 규칙');
  const s = doc.indexOf('## 워크플로 실패 숨김 방지');
  const b = doc.indexOf('## 이 저장소 설정');
  assert.ok(a >= 0 && s > a && b > s, '절 순서');
  const sec = doc.slice(s, b);
  assert.ok(sec.includes('set -o pipefail'));
  assert.ok(sec.includes('tests/workflow-pipefail.test.mjs'));
  assert.ok(sec.includes('shell: bash'));
});
