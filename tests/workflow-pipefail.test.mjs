// pipefail 없이 파이썬·노드 명령의 실패를 가리는 파이프를 잡는 오프라인 검사(파일만 읽음, 인터넷 없음).
// GitHub Actions 리눅스 러너는 shell을 적지 않으면 bash -e 로 돌려 pipefail이 꺼져 있다.
// 그래서 'python … | tee …'는 파이썬이 실패해도 tee의 성공이 결과가 된다. shell: bash 는 -eo pipefail 을 켠다.
// bash 해석기가 아니라 흔한 실수를 잡는 글자 단위 읽기다. 이 파일은 tests/public-log.test.mjs를 가져오지 않는다.
//
// 지원하지 않음(이들만으로 FAIL하지 않으며, 현재 결과를 아래 '지원하지 않음 고정' 테스트가 못 박는다):
// - 'run: >' 접힌 블록(안에 파이프가 있어도 0건),
// - 그룹 { }·( ) 전체를 파이프로 넘기기, for…done | 명령,
// - env·timeout·sudo 같은 실행 보조 명령 뒤에 오는 명령,
// - 조건 안에서만 켠 pipefail(켠 것으로 봄),
// - 셸을 따로 띄워 문자열을 실행하는 형태(bash -c '…')의 안쪽,
// - 다른 명령(gh·psql 등)의 실패 숨김, 파이썬이 스스로 오류를 삼키고 0으로 끝나는 경우.
// 모르는 경우는 위반 쪽: job·워크플로의 defaults.run.shell 은 읽지 않으므로 그것만 있으면 위반으로 나온다.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import path from 'node:path';

const CHECKED = /^(python(\d+(\.\d+)*)?|node|npm|npx)$/;
const KEYWORDS = new Set(['if', 'then', 'do', 'else', 'elif', 'while', 'until', '!', 'time']);
const ASSIGN = /^[A-Za-z_][A-Za-z0-9_]*(\[[^\]]*\])?\+?=/;
const CASE_LABEL = /^[^\s()]*\)$/;

// run 본문 하나를 읽어 위반 줄(1부터 센 파일 줄 번호)을 out 에 모은다.
function scanBody(text, baseLine, shellBash, out) {
  let pipefail = shellBash; // shell: bash 는 시작 상태일 뿐, 뒤의 set 이 바꾼다
  let line = baseLine;
  let lineStart = baseLine;
  const heredocs = [];
  const newCmd = (kind) => ({ t: 'cmd', kind, depth: 0, words: [], cur: null, saved: pipefail });
  const stack = [newCmd('top')];
  const top = () => stack[stack.length - 1];
  const ensure = (f) => {
    if (!f.cur) f.cur = { text: '', line: lineStart };
  };
  const addChar = (f, ch) => {
    ensure(f);
    f.cur.text += ch;
  };
  const endWord = (f) => {
    if (f.cur) f.words.push(f.cur);
    f.cur = null;
  };
  const applySet = (words) => {
    for (let k = 0; k < words.length - 1; k++) {
      if (/^[-+][A-Za-z]*o$/.test(words[k]) && words[k + 1] === 'pipefail') {
        pipefail = words[k][0] === '-';
      }
    }
  };
  const endSegment = (f, isPipeLeft) => {
    endWord(f);
    const words = f.words;
    f.words = [];
    let k = 0;
    while (
      k < words.length &&
      (KEYWORDS.has(words[k].text) || ASSIGN.test(words[k].text) || CASE_LABEL.test(words[k].text))
    ) {
      k++;
    }
    if (k >= words.length) return;
    const cmd = words[k];
    if (cmd.text === 'set') applySet(words.slice(k + 1).map((w) => w.text));
    if (isPipeLeft && CHECKED.test(cmd.text) && !pipefail) out.add(cmd.line);
  };
  const newline = () => {
    line++;
    lineStart = line;
  };
  const skipHeredocBodies = (idx) => {
    let i = idx;
    for (const h of heredocs.splice(0)) {
      while (i < text.length) {
        let end = text.indexOf('\n', i);
        if (end < 0) end = text.length;
        let ln = text.slice(i, end);
        i = end < text.length ? end + 1 : end;
        if (end < text.length) newline();
        if (h.strip) ln = ln.replace(/^\t+/, '');
        if (ln === h.marker) break;
      }
    }
    return i;
  };
  const skipExpr = (i) => {
    // ${{ … }} 는 글자로 읽는다(안의 || 와 따옴표가 셸 연산자가 아니다)
    const end = text.indexOf('}}', i + 3);
    const stop = end < 0 ? text.length : end + 2;
    for (let k = i; k < stop; k++) if (text[k] === '\n') newline();
    return stop;
  };

  let i = 0;
  while (i < text.length) {
    const c = text[i];
    const f = top();
    if (f.t === 'sq') {
      if (c === "'") stack.pop();
      else if (c === '\n') newline();
      i++;
      continue;
    }
    if (c === '$' && text.startsWith('${{', i)) {
      ensure(f.t === 'cmd' ? f : stack.findLast((x) => x.t === 'cmd'));
      i = skipExpr(i);
      continue;
    }
    if (f.t === 'dq') {
      if (c === '\\') {
        if (text[i + 1] === '\n') line++;
        i += 2;
      } else if (c === '"') {
        stack.pop();
        i++;
      } else if (c === '$' && text[i + 1] === '(') {
        stack.push(newCmd('sub'));
        i += 2;
      } else if (c === '`') {
        stack.push(newCmd('bt'));
        i++;
      } else {
        if (c === '\n') newline();
        i++;
      }
      continue;
    }
    // 명령 자리
    switch (c) {
      case ' ':
      case '\t':
        endWord(f);
        i++;
        break;
      case '\n':
        endWord(f);
        endSegment(f, false);
        newline();
        i++;
        if (heredocs.length) i = skipHeredocBodies(i);
        break;
      case '\\':
        if (text[i + 1] === '\n') {
          line++;
          i += 2;
        } else {
          ensure(f);
          i += 2;
        }
        break;
      case "'":
        ensure(f);
        stack.push({ t: 'sq' });
        i++;
        break;
      case '"':
        ensure(f);
        stack.push({ t: 'dq' });
        i++;
        break;
      case '`':
        if (f.kind === 'bt') {
          endSegment(f, false);
          pipefail = f.saved;
          stack.pop();
        } else {
          ensure(f);
          stack.push(newCmd('bt'));
        }
        i++;
        break;
      case '$':
        if (text[i + 1] === '(') {
          ensure(f);
          stack.push(newCmd('sub'));
          i += 2;
        } else {
          addChar(f, c);
          i++;
        }
        break;
      case '(':
        if (f.kind === 'sub') f.depth++;
        else addChar(f, c);
        i++;
        break;
      case ')':
        if (f.kind === 'sub') {
          if (f.depth > 0) f.depth--;
          else {
            endSegment(f, false);
            pipefail = f.saved; // 치환은 부분 셸: set 이 부모에 번지지 않는다
            stack.pop();
          }
        } else addChar(f, c);
        i++;
        break;
      case '#':
        if (f.cur) {
          addChar(f, c);
          i++;
        } else {
          while (i < text.length && text[i] !== '\n') i++;
        }
        break;
      case '|':
        if (text[i + 1] === '|') {
          endSegment(f, false);
          i += 2;
        } else {
          const amp = text[i + 1] === '&';
          endSegment(f, true);
          i += amp ? 2 : 1;
        }
        break;
      case '&':
        if (text[i + 1] === '&') {
          endSegment(f, false);
          i += 2;
        } else if (text[i - 1] === '>' || text[i - 1] === '<' || text[i + 1] === '>') {
          addChar(f, c);
          i++;
        } else {
          endSegment(f, false);
          i++;
        }
        break;
      case ';':
        endSegment(f, false);
        i++;
        break;
      case '<': {
        if (text[i + 1] !== '<') {
          addChar(f, c);
          i++;
          break;
        }
        if (text[i + 2] === '<') {
          addChar(f, '<<<');
          i += 3;
          break;
        }
        let j = i + 2;
        const strip = text[j] === '-';
        if (strip) j++;
        while (text[j] === ' ' || text[j] === '\t') j++;
        let marker = '';
        if (text[j] === "'" || text[j] === '"') {
          const q = text[j++];
          while (j < text.length && text[j] !== q && text[j] !== '\n') marker += text[j++];
          if (text[j] === q) j++;
        } else {
          while (j < text.length && !/[\s|;&<>()]/.test(text[j])) {
            if (text[j] !== '\\') marker += text[j];
            j++;
          }
        }
        endWord(f);
        if (marker) heredocs.push({ marker, strip });
        i = marker ? j : i + 2;
        break;
      }
      default:
        addChar(f, c);
        i++;
    }
  }
  for (const f of stack) {
    if (f.t === 'cmd') endSegment(f, false);
  }
}

const indentOf = (s) => s.length - s.trimStart().length;
// 값 전체를 감싼 YAML 따옴표를 벗기며 안쪽 이스케이프(큰따옴표 \" \\, 작은따옴표 '')를 푼다
const unquote = (v) => {
  const t = v.trim();
  const q = t[0];
  if (q === '"' || q === "'") {
    let out = '';
    for (let k = 1; k < t.length; k++) {
      const ch = t[k];
      if (q === '"' && ch === '\\' && (t[k + 1] === '"' || t[k + 1] === '\\')) {
        out += t[++k];
      } else if (q === "'" && ch === "'" && t[k + 1] === "'") {
        out += "'";
        k++;
      } else if (ch === q) {
        if (/^(\s+#.*)?\s*$/.test(t.slice(k + 1))) return out;
        break;
      } else out += ch;
    }
  }
  return t.replace(/\s+#.*$/, '');
};
// 블록 스칼라(|, >) 본문 줄 표시: 키 종류와 상관없이 단계 찾기에서 뺀다
const blockBodyLines = (lines) => {
  const skip = new Array(lines.length).fill(false);
  for (let s = 0; s < lines.length; s++) {
    const m = /^(\s*(?:-\s+)*)(?:[^\s#][^:]*:\s+)?[|>][-+0-9]*(\s+#.*)?$/.exec(lines[s]);
    if (!m || (!/:\s+[|>]/.test(lines[s]) && !/^\s*-\s+[|>]/.test(lines[s]))) continue;
    const keyIndent = m[1].length;
    for (let k = s + 1; k < lines.length; k++) {
      if (lines[k].trim() !== '' && indentOf(lines[k]) <= keyIndent) break;
      skip[k] = true;
    }
  }
  return skip;
};

export function pipefailProblems(workflows) {
  const result = [];
  for (const file of Object.keys(workflows).sort()) {
    const lines = workflows[file].split('\n').map((l) => l.replace(/\r$/, ''));
    const found = new Set();
    const skip = blockBodyLines(lines);
    for (let s = 0; s < lines.length; s++) {
      if (skip[s]) continue;
      const m = /^(\s*)-(\s+)\S/.exec(lines[s]);
      if (!m) continue;
      const dash = m[1].length;
      let end = s + 1;
      while (end < lines.length) {
        const l = lines[end];
        if (l.trim() !== '' && !l.trim().startsWith('#') && indentOf(l) <= dash) break;
        end++;
      }
      const col = dash + 1 + m[2].length;
      let shellBash = false;
      const runs = [];
      for (let k = s; k < end; k++) {
        const l = k === s ? ' '.repeat(col) + lines[k].slice(col) : lines[k];
        if (indentOf(l) !== col) continue;
        const km = /^(run|shell):(?:\s+(.*))?$/.exec(l.trim());
        if (!km) continue;
        if (km[1] === 'shell') {
          if (unquote(km[2] ?? '') === 'bash') shellBash = true;
        } else runs.push({ k, value: (km[2] ?? '').trim() });
      }
      for (const r of runs) {
        const hdr = /^\|[-+0-9]*(\s+#.*)?$/.test(r.value);
        if (r.value.startsWith('>')) continue;
        if (hdr) {
          const body = [];
          let k = r.k + 1;
          for (; k < end; k++) {
            if (lines[k].trim() !== '' && indentOf(lines[k]) <= col) break;
            body.push(lines[k]);
          }
          const first = body.find((l) => l.trim() !== '');
          const digit = /[0-9]/.exec(r.value);
          const strip = digit ? col + Number(digit[0]) : first ? indentOf(first) : 0;
          // 공백이 아닌 글자는 자르지 않는다
          const cut = (l) => l.slice(Math.min(strip, indentOf(l)));
          scanBody(body.map(cut).join('\n'), r.k + 2, shellBash, found);
        } else {
          scanBody(unquote(r.value), r.k + 1, shellBash, found);
        }
      }
    }
    for (const n of [...found].sort((a, b) => a - b)) result.push(`${file}:${n}`);
  }
  return result;
}

// ---- 테스트 도우미: 줄 1~3은 머리, 4줄부터 단계 ----
const HEAD = ['jobs:', '  j:', '    steps:'];
const wf = (...stepLines) => ({ 'a.yml': [...HEAD, ...stepLines].join('\n') });
// 블록 run: 본문 첫 줄이 5줄
const blk = (body) => wf('      - run: |', ...body.map((l) => (l === '' ? '' : '          ' + l)));
const one = (cmd) => wf(`      - run: ${cmd}`);
const check = (w, expected) => assert.deepEqual(pipefailProblems(w), expected.map((n) => `a.yml:${n}`));

test('빈 객체는 빈 배열', () => {
  assert.deepEqual(pipefailProblems({}), []);
});

test('① 한 줄 run의 python | tee 는 위반', () => {
  check(one('python -m x | tee a.md'), [4]);
});

test('② 블록: 숫자 검사 줄 다음 python | tee 는 파이썬 줄 번호', () => {
  check(blk(['[[ "$M" =~ ^[0-9]+$ ]] || { echo 숫자; exit 1; }', 'python -u -m x | tee -a "$GITHUB_STEP_SUMMARY"']), [6]);
});

test('③ 앞 단계에만 set -o pipefail 이 있으면 위반', () => {
  check(wf('      - run: set -o pipefail', '      - run: python -m x | tee a'), [5]);
});

test('④ set -o pipefail 이 파이썬 줄 뒤면 위반', () => {
  check(blk(['python -m x | tee a', 'set -o pipefail']), [5]);
});

test('⑤ 주석의 set -o pipefail 은 켠 것이 아니다', () => {
  check(blk(['# set -o pipefail', 'python -m x | tee a']), [6]);
  check(blk(['set -e  # set -o pipefail', 'python -m x | tee a']), [6]);
});

test('⑥ echo "set -o pipefail" 은 켠 것이 아니다', () => {
  check(blk(['echo "set -o pipefail"', 'python -m x | tee a']), [6]);
});

test('⑦ set -o pipefail 뒤 set +o pipefail 이면 위반', () => {
  check(blk(['set -o pipefail', 'set +o pipefail', 'python -m x | tee a']), [7]);
});

test('⑧ 백슬래시로 나뉜 줄은 시작 줄 번호', () => {
  check(blk(['python -m x \\', '  --a b \\', '  | tee a']), [5]);
  check(blk(['echo hi', 'python -m x \\', '  | tee a']), [6]);
});

test('⑨ 명령이 새로 시작하는 자리(이름=값·if·case·치환·|&·2>&1)', () => {
  const cases = [
    'A=1 python3 -m x | tee a',
    'if python -m x | tee a; then echo; fi',
    'v=$(python -m x | tail -1)',
    'python -m x |& tee a',
    'python -m x 2>&1 | tee a',
    'echo a && python3.12 -m x | tee a',
    'while ! python -m x | tee a; do :; done',
  ];
  for (const c of cases) check(blk([c]), [5]);
  check(blk(['case x in', '  one) python -m x | tee a ;;', 'esac']), [6]);
});

test('⑩ shell: sh·bash {0} 는 인정하지 않는다', () => {
  check(wf('      - run: python -m x | tee a', '        shell: sh'), [4]);
  check(wf('      - shell: bash {0}', '        run: python -m x | tee a'), [5]);
});

test('⑪ defaults.run.shell: bash 만 있으면 위반(읽지 않음, 고정)', () => {
  const w = {
    'a.yml': ['defaults:', '  run:', '    shell: bash', 'jobs:', '  j:', '    steps:', '      - run: python x | tee a'].join('\n'),
  };
  check(w, [7]);
});

test('⑫ node·npm·npx 도 위반', () => {
  check(one('node a.mjs | tee a'), [4]);
  check(one('npm run x | tee a'), [4]);
  check(one('npx x | tee a'), [4]);
});

test('⑬-1 따옴표로 감싼 한 줄 run', () => {
  check(wf('      - run: "python -m x | tee a"'), [4]);
  check(wf("      - run: 'python -m x | tee a'"), [4]);
});

test('⑬-2 여러 줄 따옴표 뒤의 파이프는 명령 단어 줄에서 보고', () => {
  check(blk(['python3 -c "', 'import sys', 'print(1)', '" | tee a']), [5]);
  check(blk(['python3 -c \'', 'import sys', 'print(1)', '\' | tee a']), [5]);
  check(blk(['echo hi', 'python3 -c "', 'x', '" | tee a']), [6]);
});

test('⑬-3 큰따옴표 안 $( )와 백틱 치환', () => {
  check(blk(['v="$(python -m x | tail -1)"']), [5]);
  check(blk(['v=`python -m x | tail -1`']), [5]);
});

test('⑬-4 줄 끝 | 는 다음 줄로 이어진다', () => {
  check(blk(['python -m x |', 'tee a']), [5]);
});

test("⑬-5 'run: |  # 주석'과 'run: |2-' 블록", () => {
  check(wf('      - run: |  # 주석', '          python -m x | tee a'), [5]);
  check(wf('      - run: |2-', '          python -m x | tee a'), [5]);
  check(wf('      - run: |-2', '          python -m x | tee a'), [5]);
  check(wf('      - run: |+', '          python -m x | tee a'), [5]);
});

test('⑭-a here-doc 시작 줄의 파이프는 위반 1건', () => {
  check(blk(["python3 - <<'PY' | tee a", 'print(1)', 'PY']), [5]);
});

test('⑭-b here-doc 본문의 set 은 켠 것으로 세지 않는다', () => {
  check(blk(["cat <<'EOF'", 'set -o pipefail', 'EOF', 'python -m x | tee a']), [8]);
});

test('⑭-c here-doc 본문 안의 파이프 글은 0건', () => {
  check(blk(["cat <<'EOF'", 'python x | tee a', 'EOF']), []);
});

test('⑭-d here-doc 본문의 홀수 따옴표가 상태를 깨지 않는다', () => {
  check(blk(["cat <<'EOF'", 'it\'s "odd', 'EOF', 'python -m x | tee a']), [8]);
});

test('here-doc 변형: <<-(탭), 큰따옴표 표식, 표식 없음, <<< 는 here-string', () => {
  check(blk(['cat <<-EOF', '\tpython x | tee a', '\tEOF', 'python -m x | tee a']), [8]);
  check(blk(['cat <<"EOF"', 'python x | tee a', 'EOF', 'python -m x | tee a']), [8]);
  check(blk(['cat <<EOF', 'python x | tee a', 'python -m x | tee a']), []);
  check(blk(['python3 - <<< "x" | tee a']), [5]);
});

test('⑮ set 표기 위반: set -e 만, set -o errexit 만, set +eo pipefail 뒤', () => {
  check(blk(['set -e', 'python -m x | tee a']), [6]);
  check(blk(['set -o errexit', 'python -m x | tee a']), [6]);
  check(blk(['set -o pipefail', 'set +eo pipefail', 'python -m x | tee a']), [7]);
});

test('정상 0건: set 표기 각각', () => {
  const forms = [
    'set -o pipefail',
    'set -eo pipefail',
    'set -euo pipefail',
    'set -e -o pipefail',
    'set -uo pipefail',
    'set -euxo pipefail',
    'set -o errexit -o pipefail',
  ];
  for (const s of forms) check(blk([s, 'python -m x | tee a']), []);
});

test('정상 0건: 그 밖의 모양', () => {
  check(one('set -o pipefail; python -m x | tee a'), []);
  check(wf('      - shell: bash', '        run: python -m x | tee a'), []);
  check(wf('      - run: python -m x | tee a', '        shell: bash'), []);
  check(wf('      - run: python -m x | tee a', '        shell: "bash"'), []);
  check(one('python -m x > a.md'), []);
  check(one('python -m x || true'), []);
  check(one('printf x | python3 -c "a|b"'), []);
  check(one('python3 -c "a | b"'), []);
  check(one('echo "python -m x | tee a"'), []);
  check(one('echo python | tee a'), []);
  check(blk(['# python -m x | tee a']), []);
  check(wf("      - description: 'python x | tee a'", '        run: echo hi'), []);
  check(wf('      - name: python x | tee a', '        run: echo hi'), []);
  check(
    blk([
      'if [ -z "$X" ]; then echo ok; exit 0; fi',
      '# 설명(괄호)',
      `echo "json=$(python3 -c 'import glob,json,os`,
      'all_=sorted(f[len("brief-io/in-"):-5] for f in glob.glob("brief-io/in-*.json"))',
      `print(json.dumps(all_))')" >> "$GITHUB_OUTPUT"`,
    ]),
    [],
  );
  check(one("echo ${{ inputs.a || 'b' }} | tee a"), []);
});

test('${{ }} 안의 || 와 따옴표는 셸 연산자가 아니다', () => {
  check(one("python -m x --a ${{ inputs.a || 'b' }} | tee a"), [4]);
});

test('지원하지 않음 고정: run: > 접힌 블록은 0건', () => {
  check(wf('      - run: >', '          python -m x | tee a'), []);
});

test('지원하지 않음 고정: 그룹·for done·실행 보조·bash -c 는 0건', () => {
  check(blk(['{ python -m x; } | tee a']), []);
  check(blk(['for i in 1; do python -m x; done | tee a']), []);
  check(blk(['timeout 5 python -m x | tee a']), []);
  check(blk(["bash -c 'python -m x | tee a'"]), []);
});

test('지적1 shell: bash 는 초기 상태, 뒤의 set +o pipefail 이 끈다', () => {
  check(wf('      - shell: bash', '        run: |', '          set +o pipefail', '          python -m x | tee a'), [7]);
  check(wf('      - run: |', '          set +eo pipefail', '          python -m x | tee a', '        shell: bash'), [6]);
  check(wf('      - shell: bash', '        run: |', '          python -m x | tee a', '          set +o pipefail'), []);
  check(
    wf('      - shell: bash', '        run: |', '          set +o pipefail', '          set -o pipefail', '          python -m x | tee a'),
    [],
  );
});

test('지적2 명령 치환 안의 set 은 부모에 번지지 않는다', () => {
  check(blk(['v=$(set -o pipefail)', 'python -m x | tee a']), [6]);
  check(blk(['v=`set -o pipefail`', 'python -m x | tee a']), [6]);
  check(blk(['v="$(set -o pipefail)"', 'python -m x | tee a']), [6]);
  check(blk(['v=$(echo a; set -o pipefail; python -m x | tee b)', 'python -m y | tee a']), [6]);
  check(blk(['set -o pipefail', 'v=$(set +o pipefail)', 'python -m x | tee a']), []);
  check(wf('      - shell: bash', '        run: |', '          v=$(set +o pipefail)', '          python -m x | tee a'), []);
  check(blk(['v=$(set -o pipefail; python -m x | tee b)']), []);
});

test('지적3 들여쓰기 숫자 블록은 글자를 자르지 않는다', () => {
  check(wf('      - run: |2-', '            echo hi', '          python -m x | tee a'), [6]);
  check(wf('      - run: |2', "            cat <<'EOF'", '            body', '          EOF', '          python -m x | tee a'), [8]);
  check(wf('      - run: |', '            echo hi', '          python -m x | tee a'), [6]);
  check(wf('      - run: |', "            cat <<'EOF'", '            body', '          EOF', '          python -m x | tee a'), [8]);
});

test("지적4 블록 스칼라 본문 안의 '- run:' 은 단계가 아니다", () => {
  check(wf('      - run: |', "          cat > a.yml <<'EOF'", '          - run: python x | tee a', '          EOF'), []);
  check(
    wf('      - run: |', '          set -o pipefail', "          cat > a.yml <<'EOF'", '          - run: python x | tee a', '          EOF'),
    [],
  );
  check(wf('      - uses: x', '        with:', '          prompt: |', '            - run: python x | tee a'), []);
  check(wf('      - uses: x', '        env:', '          D: |', '            - run: node x | tee a'), []);
  check(wf('      - uses: x', '        with:', '          prompt: |', '            - run: python x | tee a', '      - run: node y | tee a'), [8]);
});

test('지적5 값 전체를 감싼 YAML 따옴표의 이스케이프를 푼다', () => {
  check(wf('      - run: "python3 -c \\"a|b\\""'), []);
  check(wf("      - run: 'python3 -c ''a|b'''"), []);
  check(wf("      - run: 'echo ''a # b''; python -m x | tee a'"), [4]);
  check(wf('      - run: "echo \\"a # b\\"; python -m x | tee a"'), [4]);
  check(wf('      - run: "python -m x \\\\ | tee a"'), [4]);
  check(wf("      - run: 'python -m x | tee a' # 주석"), [4]);
});

test('지적6 지원하지 않음 고정: 조건 안 pipefail·( ) 그룹·env/sudo·gh/psql', () => {
  check(blk(['if true; then set -o pipefail; fi', 'python -m x | tee a']), []);
  check(blk(['( python -m x ) | tee a']), []);
  check(blk(['env X=1 python -m x | tee a']), []);
  check(blk(['sudo python -m x | tee a']), []);
  check(blk(['gh run list | tee a', 'psql -c x | tee a']), []);
});

test('지적7 here-doc 끝 표식은 정확히 같은 줄만', () => {
  check(blk(["cat <<'EOF'", 'EOF ', 'python -m x | tee a', 'EOF']), []);
  check(blk(["cat <<'EOF'", 'EOF ', 'EOF', 'python -m x | tee a']), [8]);
  check(blk(['cat <<-EOF', '  EOF', 'python -m x | tee a', '\tEOF', 'python -m x | tee a']), [9]);
});

test('파일 이름 순·줄 번호 순으로 낸다', () => {
  const w = {
    'b.yml': [...HEAD, '      - run: python x | tee a'].join('\n'),
    'a.yml': [...HEAD, '      - run: echo', '      - run: node x | tee a', '      - run: npm x | tee a'].join('\n'),
  };
  assert.deepEqual(pipefailProblems(w), ['a.yml:5', 'a.yml:6', 'b.yml:4']);
});

// 워크플로를 고치는 PM PR이 같은 PR에서 이 목록을 비운다. 새 위반은 여기에 넣지 않고 워크플로를 고친다.
const PENDING_PIPEFAIL = ['kr-backfill.yml:39', 'kr-fund-backfill.yml:49', 'kr-fund-backfill.yml:76'];

const WF_DIR = path.join(import.meta.dirname, '..', '.github', 'workflows');
const realWorkflows = () =>
  Object.fromEntries(
    readdirSync(WF_DIR)
      .filter((f) => /\.ya?ml$/.test(f))
      .map((f) => [f, readFileSync(path.join(WF_DIR, f), 'utf8')]),
  );

test('실제 워크플로의 pipefail 위반은 PENDING_PIPEFAIL 과 같다', () => {
  const w = realWorkflows();
  assert.ok(Object.keys(w).length > 10, '워크플로를 읽지 못함');
  assert.deepEqual(pipefailProblems(w), PENDING_PIPEFAIL);
});

test('lab-kr.yml 원본은 0건, set -o pipefail 을 지운 사본은 1건', () => {
  const src = readFileSync(path.join(WF_DIR, 'lab-kr.yml'), 'utf8');
  assert.ok(src.includes('set -o pipefail'));
  assert.deepEqual(pipefailProblems({ 'lab-kr.yml': src }), []);
  const broken = src.replaceAll('set -o pipefail', '');
  assert.equal(pipefailProblems({ 'lab-kr.yml': broken }).length, 1);
});
