// 워크플로가 외부 응답 본문을 공개 로그(Actions 로그·step summary)에 찍는 줄을 오프라인으로 잡는다.
// .github/workflows 는 읽기만 한다. 테스트는 인터넷 없이 파일과 가짜 문자열만 쓴다.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';

// 동작 요약
// 1) YAML에서 run 값(블록 |·>, 한 줄, 따옴표, 인라인 {run: …}, 앵커)을 원래 줄 번호와 함께 꺼낸다.
//    주석 줄과 run이 아닌 키의 블록(script: | 등)은 셸로 보지 않는다.
// 2) 셸 문법을 읽어(줄 끝 \ 이어짐, $(...), if/for/while/case, { }·( ) 그룹, 파이프, 리다이렉션, heredoc)
//    curl -o/--output 으로 받은 파일(/dev/null 제외)을 '응답 본문'으로 표시하고, 그 내용이
//    Actions 로그(표준 출력·오류)나 $GITHUB_STEP_SUMMARY 까지 흘러가면 그 줄을 보고한다.
//    /dev/null 로 버리기, wc -c 로 크기만 재기, rm 은 위반이 아니다.
//    if/elif/else·case 갈래, && · || 뒤 명령, 0번 이상 도는 while/until/for 몸통은 같은 시작 상태에서
//    따로 돌려 합친다: 본문 오염·변수 글자 후보는 합집합, 표준 입력 소진은 모든 경로가 소진했을 때만.
//    함수 호출은 인자를 위치 인자($1·"$@"·shift)에 묶고, |& 의 2>&1 은 명시적 리다이렉션 뒤에 적용한다.
// 3) echo 인자를 공백으로 이은 글자나 printf 서식 결과에 '예시 값'이 있으면 옛 빈 데이터 문구로 보고한다.
// 줄 번호는 줄 끝 \ 로 합치기 전 원래 줄 기준 시작 줄이다.

// ---------- YAML: run 값 꺼내기 ----------
const indentOf = (s) => s.match(/^ */)[0].length;
const KEY_RE = /^("(?:[^"\\]|\\.)*"|'(?:[^']|'')*'|[^\s"'#{[][^#]*?)[ \t]*:(?=[ \t]|$)/;
const unquoteKey = (k) =>
  k.startsWith('"') ? k.slice(1, -1).replace(/\\(.)/g, '$1') : k.startsWith("'") ? k.slice(1, -1).replace(/''/g, "'") : k.trim();

function extractRuns(text) {
  const L = String(text).replace(/\r\n?/g, '\n').split('\n');
  const runs = [];
  const anchors = new Map();
  const keep = (seq, isRun, anchor) => {
    if (anchor) anchors.set(anchor, { seq, isRun });
    if (isRun && seq.length) runs.push(seq);
  };
  const push = (seq, str, line) => {
    for (const c of str) seq.push({ c, l: line });
  };

  // y·x 위치(줄 넘김 포함)를 걷는 커서
  const cur = (y, x) => (y < L.length ? (x < L[y].length ? L[y][x] : '\n') : '');

  // 따옴표 스칼라: (y, x)는 여는 따옴표. 반환 { seq, y, x }(닫는 따옴표 다음)
  function quoted(y, x) {
    const q = L[y][x];
    const seq = [];
    x++;
    for (;;) {
      if (y >= L.length) return { seq, y, x };
      const c = cur(y, x);
      if (c === '\n') {
        // 줄 접기: 끝 공백 제거, 다음 줄 앞 공백 건너뜀, 빈 줄은 줄바꿈
        while (seq.length && /[ \t]/.test(seq.at(-1).c)) seq.pop();
        let nl = 0;
        y++;
        x = 0;
        while (y < L.length && L[y].trim() === '') {
          nl++;
          y++;
        }
        if (y >= L.length) return { seq, y, x };
        x = indentOf(L[y]);
        if (nl) for (let k = 0; k < nl; k++) seq.push({ c: '\n', l: y + 1 });
        else seq.push({ c: ' ', l: y + 1 });
        continue;
      }
      if (q === "'" && c === "'") {
        if (cur(y, x + 1) === "'") {
          seq.push({ c: "'", l: y + 1 });
          x += 2;
          continue;
        }
        return { seq, y, x: x + 1 };
      }
      if (q === '"' && c === '"') return { seq, y, x: x + 1 };
      if (q === '"' && c === '\\') {
        const n = cur(y, x + 1);
        if (n === '\n') {
          y++;
          x = y < L.length ? indentOf(L[y]) : 0;
          continue;
        }
        const map = { n: '\n', t: '\t', '"': '"', '\\': '\\', '/': '/', ' ': ' ', 0: '\0' };
        seq.push({ c: map[n] ?? n, l: y + 1 });
        x += 2;
        continue;
      }
      seq.push({ c, l: y + 1 });
      x++;
    }
  }

  // 흐름 모음({…}·[…]) 읽기: (y, x)는 여는 괄호. 끝난 줄 번호(0부터)를 돌려준다.
  function flow(y0, x0) {
    let y = y0;
    let x = x0;
    const adv = () => {
      if (y < L.length && x < L[y].length) x++;
      else {
        y++;
        x = 0;
      }
    };
    const ws = () => {
      for (;;) {
        if (y >= L.length) return;
        const c = cur(y, x);
        if (c === ' ' || c === '\t' || c === '\n') adv();
        else if (c === '#' && (x === 0 || /\s/.test(L[y][x - 1]))) {
          y++;
          x = 0;
        } else return;
      }
    };
    function plain(isKey) {
      const seq = [];
      for (;;) {
        if (y >= L.length) break;
        const c = cur(y, x);
        if (c === ',' || c === '}' || c === ']') break;
        if (isKey && c === ':' && /[\s,}\]]|^$/.test(cur(y, x + 1))) break;
        if (c === '#' && x > 0 && /\s/.test(L[y][x - 1])) {
          y++;
          x = 0;
          continue;
        }
        if (c === '\n') {
          while (seq.length && /[ \t]/.test(seq.at(-1).c)) seq.pop();
          y++;
          x = 0;
          while (y < L.length && /[ \t]/.test(cur(y, x))) x++;
          if (seq.length) seq.push({ c: ' ', l: y + 1 });
          continue;
        }
        seq.push({ c, l: y + 1 });
        x++;
      }
      while (seq.length && /\s/.test(seq.at(-1).c)) seq.pop();
      return seq;
    }
    function node(isKey) {
      ws();
      let anchor = null;
      for (;;) {
        const c = cur(y, x);
        if (c !== '&' && c !== '!') break;
        let name = '';
        adv();
        while (y < L.length && !/[\s,{}[\]]/.test(cur(y, x))) {
          name += cur(y, x);
          adv();
        }
        if (c === '&') anchor = name;
        ws();
      }
      const c = cur(y, x);
      if (c === '{' || c === '[') {
        coll();
        return { anchor };
      }
      if (c === '*') {
        let name = '';
        adv();
        while (y < L.length && !/[\s,{}[\]]/.test(cur(y, x))) {
          name += cur(y, x);
          adv();
        }
        return { alias: name };
      }
      if (c === '"' || c === "'") {
        const r = quoted(y, x);
        y = r.y;
        x = r.x;
        return { seq: r.seq, anchor };
      }
      return { seq: plain(isKey), anchor };
    }
    function coll() {
      const close = cur(y, x) === '{' ? '}' : ']';
      adv();
      for (;;) {
        ws();
        if (y >= L.length) return;
        const c = cur(y, x);
        if (c === close) {
          adv();
          return;
        }
        const before = `${y}:${x}`;
        const k = node(close === '}');
        ws();
        let v = null;
        if (cur(y, x) === ':') {
          adv();
          ws();
          const n = cur(y, x);
          if (n !== ',' && n !== close) v = node(false);
        }
        const key = k.seq ? k.seq.map((e) => e.c).join('') : '';
        if (v) {
          const isRun = key === 'run';
          if (v.alias) {
            const a = anchors.get(v.alias);
            if (isRun && a && !a.isRun) runs.push(a.seq);
          } else if (v.seq) keep(v.seq, isRun, v.anchor);
        }
        ws();
        if (cur(y, x) === ',') adv();
        else if (`${y}:${x}` === before) adv();
      }
    }
    coll();
    return Math.min(y, L.length - 1);
  }

  // 블록 스칼라(| >) 내용 줄: keyCol보다 깊게 들여 쓴 줄
  function block(i, keyCol, folded) {
    let j = i + 1;
    while (j < L.length && L[j].trim() === '') j++;
    if (j >= L.length || indentOf(L[j]) <= keyCol) return { seq: [], next: i + 1 };
    const ci = indentOf(L[j]);
    j = i + 1;
    const rows = [];
    while (j < L.length && (L[j].trim() === '' || indentOf(L[j]) >= ci)) {
      rows.push({ text: L[j].trim() === '' ? '' : L[j].slice(ci), line: j + 1 });
      j++;
    }
    while (rows.length && rows.at(-1).text === '') rows.pop();
    const seq = [];
    rows.forEach((r, k) => {
      push(seq, r.text, r.line);
      const nxt = rows[k + 1];
      const normal = (row) => row && row.text !== '' && !/^[ \t]/.test(row.text);
      const sep = folded && normal(r) && normal(nxt) ? ' ' : '\n';
      seq.push({ c: sep, l: r.line });
    });
    return { seq, next: j };
  }

  let i = 0;
  while (i < L.length) {
    const line = L[i];
    const t = line.trim();
    if (t === '' || t.startsWith('#') || t === '---' || t === '...') {
      i++;
      continue;
    }
    const col = line.match(/^ *(?:- +)*/)[0].length;
    const rest = line.slice(col);
    if (rest.startsWith('{') || rest.startsWith('[')) {
      i = flow(i, col) + 1;
      continue;
    }
    const km = KEY_RE.exec(rest);
    if (!km) {
      i++;
      continue;
    }
    const isRun = unquoteKey(km[1]) === 'run';
    let y = i;
    let x = col + km[0].length;
    while (x < L[y].length && /[ \t]/.test(L[y][x])) x++;
    let anchor = null;
    for (;;) {
      const c = L[y][x];
      if (c !== '&' && c !== '!') break;
      let e = x + 1;
      while (e < L[y].length && !/\s/.test(L[y][e])) e++;
      if (c === '&') anchor = L[y].slice(x + 1, e);
      x = e;
      while (x < L[y].length && /[ \t]/.test(L[y][x])) x++;
    }
    let c = L[y][x];
    if ((c === undefined || c === '#') && isRun) {
      // 값이 다음 줄에서 시작
      let j = i + 1;
      while (j < L.length && L[j].trim() === '') j++;
      if (j < L.length && indentOf(L[j]) > col && !L[j].trim().startsWith('#')) {
        y = j;
        x = indentOf(L[j]);
        c = L[y][x];
      }
    }
    if (c === undefined || c === '#') {
      if (anchor) anchors.set(anchor, { seq: [], isRun });
      i++;
      continue;
    }
    if (c === '|' || c === '>') {
      const r = block(y, col, c === '>');
      keep(r.seq, isRun, anchor);
      i = r.next;
      continue;
    }
    if (c === '"' || c === "'") {
      const r = quoted(y, x);
      keep(r.seq, isRun, anchor);
      i = r.y + 1;
      continue;
    }
    if (c === '{' || c === '[') {
      i = flow(y, x) + 1;
      continue;
    }
    if (c === '*') {
      const a = anchors.get(L[y].slice(x + 1).trim().split(/\s/)[0]);
      if (isRun && a && !a.isRun) runs.push(a.seq);
      i = y + 1;
      continue;
    }
    // 평문 스칼라(이어지는 더 깊은 줄은 공백으로 접힘)
    const seq = [];
    const cut = (s) => s.replace(/[ \t]#.*$/, '').trimEnd();
    const first = cut(L[y].slice(x));
    for (let k = 0; k < first.length; k++) seq.push({ c: first[k], l: y + 1 });
    let j = y + 1;
    let blanks = 0;
    while (j < L.length) {
      const lj = L[j];
      if (lj.trim() === '') {
        blanks++;
        j++;
        continue;
      }
      if (indentOf(lj) <= col || lj.trim().startsWith('#')) break;
      const txt = cut(lj.trim());
      if (blanks) for (let k = 0; k < blanks; k++) seq.push({ c: '\n', l: j + 1 });
      else seq.push({ c: ' ', l: j + 1 });
      blanks = 0;
      for (let k = 0; k < txt.length; k++) seq.push({ c: txt[k], l: j + 1 });
      j++;
    }
    keep(seq, isRun, anchor);
    i = j;
  }
  return runs;
}

// ---------- 셸 스크립트 준비 ----------
// ${{ … }} Actions 식은 평가하지 않고 한 글자 자리표시로 바꿔 같은 식끼리만 같은 경로로 본다.
function prepare(seq) {
  const chars = [];
  const lines = [];
  const exprs = new Map();
  for (let i = 0; i < seq.length; i++) {
    if (seq[i].c === '$' && seq[i + 1]?.c === '{' && seq[i + 2]?.c === '{') {
      let j = i + 3;
      let inner = '';
      while (j < seq.length && !(seq[j].c === '}' && seq[j + 1]?.c === '}')) inner += seq[j++].c;
      if (j < seq.length) {
        const ph = String.fromCharCode(0xe000 + exprs.size);
        exprs.set(ph, `\${{ ${inner.trim().replace(/\s+/g, ' ')} }}`);
        chars.push(ph);
        lines.push(seq[i].l);
        i = j + 1;
        continue;
      }
    }
    chars.push(seq[i].c);
    lines.push(seq[i].l);
  }
  const src = chars.join('');
  // 줄 끝 \ 로 이어진 줄은 시작 줄 번호를 물려받는다.
  const start = new Array(src.length);
  let curLine = lines[0] ?? 0;
  for (let i = 0; i < src.length; i++) {
    start[i] = curLine;
    if (src[i] === '\n') {
      let b = 0;
      for (let k = i - 1; k >= 0 && src[k] === '\\'; k--) b++;
      if (b % 2 === 0 && i + 1 < src.length) curLine = lines[i + 1];
    }
  }
  return { ast: new Parser(src, start).list(new Set()), exprs };
}

// ---------- 셸 문법 ----------
const S = (...a) => new Set(a);
const STRAY = S('then', 'elif', 'else', 'fi', 'do', 'done', 'esac', '}', 'in');
const KW_RE = /^(if|then|elif|else|fi|for|select|while|until|do|done|case|esac|in|function|time|\{|\}|!|\[\[)(?=$|[\s;&|()<>])/;
const isMeta = (c) => c === ' ' || c === '\t' || c === '\n' || c === ';' || c === '&' || c === '|' || c === '(' || c === ')' || c === '<' || c === '>';
const litText = (w) => (w?.parts ?? []).map((p) => (p.t === 'lit' ? p.v : p.t === 'dq' ? litText(p) : '')).join('');

class Parser {
  constructor(s, ls) {
    this.s = s;
    this.ls = ls;
    this.p = 0;
    this.hd = [];
  }
  get c() {
    return this.s[this.p];
  }
  at(x) {
    return this.s.startsWith(x, this.p);
  }
  line(i = this.p) {
    return this.ls[Math.min(i, this.ls.length - 1)] ?? 0;
  }
  kw() {
    const m = KW_RE.exec(this.s.slice(this.p, this.p + 12));
    return m ? m[1] : null;
  }
  blanks() {
    for (;;) {
      const c = this.c;
      if (c === ' ' || c === '\t' || c === '\r') this.p++;
      else if (c === '\\' && this.s[this.p + 1] === '\n') this.p += 2;
      else if (c === '#') while (this.p < this.s.length && this.c !== '\n') this.p++;
      else return;
    }
  }
  newline() {
    this.p++;
    if (this.hd.length) {
      const list = this.hd;
      this.hd = [];
      for (const h of list) this.heredoc(h);
    }
  }
  sep() {
    for (;;) {
      this.blanks();
      if (this.c === '\n') this.newline();
      else if (this.c === ';' && !this.at(';;') && !this.at(';&')) this.p++;
      else return;
    }
  }
  skipNl() {
    for (;;) {
      this.blanks();
      if (this.c === '\n') this.newline();
      else return;
    }
  }
  skipArith() {
    let depth = 0;
    while (this.p < this.s.length) {
      const c = this.s[this.p++];
      if (c === '(') depth++;
      else if (c === ')' && --depth === 0) return;
    }
  }
  heredoc(h) {
    const a = this.p;
    let b = this.p;
    for (;;) {
      if (this.p >= this.s.length) {
        b = this.s.length;
        break;
      }
      let e = this.s.indexOf('\n', this.p);
      if (e < 0) e = this.s.length;
      const row = this.s.slice(this.p, e);
      if ((h.strip ? row.replace(/^\t+/, '') : row) === h.delim) {
        b = this.p;
        this.p = e;
        break;
      }
      this.p = e + 1;
    }
    const text = this.s.slice(a, b);
    h.parts = h.quoted ? [{ t: 'lit', v: text }] : new Parser(text, this.ls.slice(a, b)).parts('heredoc');
  }

  // && · || 뒤 파이프라인은 cond(실행되지 않을 수도 있음)로 표시한다.
  list(stops) {
    const items = [];
    let cond = false;
    for (;;) {
      this.blanks();
      if (this.p >= this.s.length) break;
      const c = this.c;
      if (c === '\n') {
        this.newline();
        continue;
      }
      if (c === ';') {
        if (this.at(';;') || this.at(';&')) {
          if (stops.has(';;')) break;
          this.p += this.at(';;&') ? 3 : 2;
          continue;
        }
        this.p++;
        continue;
      }
      if (c === '&' && !this.at('&&') && !this.at('&>')) {
        this.p++;
        continue;
      }
      if (c === ')') {
        if (stops.has(')')) break;
        this.p++;
        continue;
      }
      const k = this.kw();
      if (k && stops.has(k)) break;
      if (k && STRAY.has(k)) {
        this.p += k.length;
        continue;
      }
      const start = this.p;
      const pl = this.pipeline(stops);
      if (pl) {
        if (cond) pl.cond = true;
        items.push(pl);
      }
      cond = false;
      this.blanks();
      if (this.at('&&') || this.at('||')) {
        this.p += 2;
        this.skipNl();
        cond = true;
      }
      if (this.p === start) this.p++;
    }
    return items;
  }
  pipeline(stops) {
    const cmds = [];
    const amp = [];
    this.blanks();
    for (let k = this.kw(); k === '!' || k === 'time'; k = this.kw()) {
      this.p += k.length;
      this.blanks();
    }
    for (;;) {
      const cmd = this.command(stops);
      if (!cmd) break;
      cmds.push(cmd);
      this.blanks();
      if (this.at('||')) break;
      if (this.at('|&')) {
        amp.push(true);
        this.p += 2;
      } else if (this.c === '|') {
        amp.push(false);
        this.p++;
      } else break;
      this.skipNl();
    }
    return cmds.length ? { cmds, amp } : null;
  }
  command(stops) {
    this.blanks();
    const line = this.line();
    const k = this.kw();
    if (k && stops.has(k)) return null;
    let node;
    if (k === '{') {
      this.p++;
      const body = this.list(S('}'));
      if (this.kw() === '}') this.p++;
      node = { type: 'group', body: [body] };
    } else if (this.at('((')) {
      this.skipArith();
      node = { type: 'noop' };
    } else if (this.c === '(') {
      this.p++;
      const body = this.list(S(')'));
      if (this.c === ')') this.p++;
      node = { type: 'group', body: [body] };
    } else if (k === 'if') {
      this.p += 2;
      // clauses: [{ cond, body }] (if·elif 순서), els: else 몸통(없으면 null)
      const clauses = [];
      let els = null;
      let cond = this.list(S('then'));
      for (;;) {
        const k2 = this.kw();
        if (k2 === 'then') {
          this.p += 4;
          clauses.push({ cond: cond ?? [], body: this.list(S('elif', 'else', 'fi')) });
          cond = null;
        } else if (k2 === 'elif') {
          this.p += 4;
          cond = this.list(S('then'));
        } else if (k2 === 'else') {
          this.p += 4;
          els = [...(els ?? []), ...this.list(S('elif', 'else', 'fi'))];
        } else {
          if (k2 === 'fi') this.p += 2;
          break;
        }
      }
      if (cond) clauses.push({ cond, body: [] });
      node = { type: 'if', clauses, els };
    } else if (k === 'while' || k === 'until') {
      this.p += k.length;
      const cond = this.list(S('do'));
      if (this.kw() === 'do') this.p += 2;
      const body = this.list(S('done'));
      if (this.kw() === 'done') this.p += 4;
      node = { type: 'while', cond, body };
    } else if (k === 'for' || k === 'select') {
      this.p += k.length;
      this.blanks();
      let name = '';
      let words = null; // null: 낱말 목록을 알 수 없음("$@"·산술 for)
      if (this.at('((')) this.skipArith();
      else name = litText(this.word());
      this.sep();
      if (this.kw() === 'in') {
        this.p += 2;
        words = [];
        for (;;) {
          this.blanks();
          const c = this.c;
          if (c === undefined || c === ';' || c === '\n') break;
          const st = this.p;
          words.push(this.word());
          if (this.p === st) this.p++;
        }
      }
      this.sep();
      if (this.kw() === 'do') this.p += 2;
      const body = this.list(S('done'));
      if (this.kw() === 'done') this.p += 4;
      node = { type: 'for', name, words, body };
    } else if (k === 'case') {
      this.p += 4;
      this.blanks();
      const word = this.word();
      this.skipNl();
      if (this.kw() === 'in') this.p += 2;
      const arms = [];
      let deflt = false; // 모든 값에 맞는 갈래(*)가 있으면 '어느 갈래도 안 탐' 경로가 없다
      for (;;) {
        this.skipNl();
        if (this.p >= this.s.length) break;
        if (this.kw() === 'esac') {
          this.p += 4;
          break;
        }
        if (this.c === '(') this.p++;
        for (;;) {
          this.blanks();
          if (this.p >= this.s.length) break;
          if (this.c === ')') {
            this.p++;
            break;
          }
          if (this.c === '|') {
            this.p++;
            continue;
          }
          const st = this.p;
          const w = this.word();
          if (w.parts.length === 1 && w.parts[0].t === 'lit' && /^\*+$/.test(this.s.slice(st, this.p))) deflt = true;
          if (this.p === st) this.p++;
        }
        arms.push(this.list(S(';;', 'esac')));
        if (this.at(';;&')) this.p += 3;
        else if (this.at(';;') || this.at(';&')) this.p += 2;
      }
      node = { type: 'case', arms, word, deflt };
    } else if (k === 'function') {
      this.p += 8;
      this.blanks();
      const name = litText(this.word());
      this.blanks();
      if (this.at('()')) this.p += 2;
      this.skipNl();
      return { type: 'func', name, body: this.command(stops) ?? { type: 'noop' } };
    } else if (k === '[[') {
      this.p += 2;
      const words = [{ parts: [{ t: 'lit', v: '[[' }], line }];
      for (;;) {
        this.blanks();
        if (this.p >= this.s.length || this.c === '\n') break;
        if (this.at(']]') && (this.p + 2 >= this.s.length || isMeta(this.s[this.p + 2]))) {
          this.p += 2;
          break;
        }
        if (isMeta(this.c)) {
          words.push({ parts: [{ t: 'lit', v: this.c }], line });
          this.p++;
          continue;
        }
        words.push(this.word());
      }
      return { type: 'simple', words, redirs: this.redirs(), line };
    } else {
      return this.simple();
    }
    node.redirs = this.redirs();
    node.line = line;
    return node;
  }
  redirs() {
    const out = [];
    for (;;) {
      this.blanks();
      const r = this.redir();
      if (!r) return out;
      out.push(r);
    }
  }
  redir() {
    const m = /^(\d*)(&>>|&>|>>|>\||>&|>|<<<|<<-|<<|<&|<>|<)/.exec(this.s.slice(this.p, this.p + 16));
    if (!m) return null;
    if ((m[2] === '<' || m[2] === '>') && !m[1] && this.s[this.p + m[0].length] === '(') return null; // 프로세스 치환
    if (m[1] && m[2].startsWith('&')) return null;
    this.p += m[0].length;
    this.blanks();
    const fd = m[1] === '' ? null : Number(m[1]);
    if (m[2] === '<<' || m[2] === '<<-') {
      const st = this.p;
      this.word();
      const rawDelim = this.s.slice(st, this.p);
      const hd = { delim: rawDelim.replace(/['"\\]/g, ''), quoted: /['"\\]/.test(rawDelim), strip: m[2] === '<<-', parts: [] };
      this.hd.push(hd);
      return { op: m[2], fd, hd };
    }
    return { op: m[2], fd, word: this.word() };
  }
  simple() {
    const words = [];
    const redirs = [];
    this.blanks();
    const line = this.line();
    for (;;) {
      this.blanks();
      if (this.p >= this.s.length) break;
      const r = this.redir();
      if (r) {
        redirs.push(r);
        continue;
      }
      const c = this.c;
      if (c === '\n' || c === ';' || c === '&' || c === '|' || c === ')') break;
      if (c === '(') {
        if (words.length === 1 && /^\(\s*\)/.test(this.s.slice(this.p))) {
          this.p = this.s.indexOf(')', this.p) + 1;
          this.skipNl();
          return { type: 'func', name: litText(words[0]), body: this.command(S()) ?? { type: 'noop' } };
        }
        this.p++;
        continue;
      }
      const st = this.p;
      const w = this.word();
      if (this.p === st) {
        this.p++;
        continue;
      }
      words.push(w);
    }
    if (!words.length && !redirs.length) return null;
    return { type: 'simple', words, redirs, line };
  }
  word() {
    const line = this.line();
    return { parts: this.parts('word'), line };
  }
  // mode: word(메타 문자에서 멈춤)·dq(" 안)·brace(${ } 안)·heredoc(끝까지)
  parts(mode) {
    const out = [];
    let lit = '';
    const flush = () => {
      if (lit) out.push({ t: 'lit', v: lit });
      lit = '';
    };
    for (;;) {
      if (this.p >= this.s.length) break;
      const c = this.c;
      if (mode === 'word' && isMeta(c)) {
        if ((c === '<' || c === '>') && this.s[this.p + 1] === '(') {
          flush();
          this.p += 2;
          const body = this.list(S(')'));
          if (this.c === ')') this.p++;
          out.push({ t: 'proc', dir: c, body });
          continue;
        }
        if (c === '(' && out.length === 0 && /^[A-Za-z_]\w*(\[[^\]]*\])?\+?=$/.test(lit)) {
          this.p++;
          const words = [];
          for (;;) {
            this.skipNl();
            if (this.p >= this.s.length) break;
            if (this.c === ')') {
              this.p++;
              break;
            }
            const st = this.p;
            words.push(this.word());
            if (this.p === st) this.p++;
          }
          flush();
          out.push({ t: 'arr', words });
          continue;
        }
        break;
      }
      if (mode === 'dq' && c === '"') break;
      if (mode === 'brace' && c === '}') break;
      if (c === '\\') {
        const n = this.s[this.p + 1];
        if (n === '\n') this.p += 2;
        else if (n === undefined) this.p++;
        else if (mode === 'word' || '$`"\\'.includes(n) || (mode === 'brace' && n === '}')) {
          lit += n;
          this.p += 2;
        } else {
          lit += c;
          this.p++;
        }
        continue;
      }
      if (c === "'" && mode === 'word') {
        const e = this.s.indexOf("'", this.p + 1);
        const end = e < 0 ? this.s.length : e;
        lit += this.s.slice(this.p + 1, end);
        this.p = end + 1;
        continue;
      }
      if (c === '"' && (mode === 'word' || mode === 'brace')) {
        flush();
        this.p++;
        const inner = this.parts('dq');
        if (this.c === '"') this.p++;
        out.push({ t: 'dq', parts: inner });
        continue;
      }
      if (c === '$') {
        const part = this.dollar();
        if (part) {
          flush();
          out.push(part);
        } else {
          lit += c;
          this.p++;
        }
        continue;
      }
      if (c === '`') {
        flush();
        out.push(this.backtick());
        continue;
      }
      if (c >= '\ue000' && c <= '\uf8ff') {
        flush();
        out.push({ t: 'expr', v: c });
        this.p++;
        continue;
      }
      lit += c;
      this.p++;
    }
    flush();
    return out;
  }
  dollar() {
    const n = this.s[this.p + 1];
    if (n === '(') {
      if (this.s[this.p + 2] === '(') {
        this.p++;
        this.skipArith();
        return { t: 'arith' };
      }
      this.p += 2;
      const body = this.list(S(')'));
      if (this.c === ')') this.p++;
      return { t: 'cmd', body };
    }
    if (n === '{') {
      this.p += 2;
      const m = /^([#!]?)([A-Za-z_]\w*|\d+|[@*?#$!-])/.exec(this.s.slice(this.p, this.p + 80));
      let name = '';
      if (m) {
        name = m[2];
        this.p += m[0].length;
      }
      const rest = this.parts('brace');
      if (this.c === '}') this.p++;
      return { t: 'var', name, len: m?.[1] === '#', rest };
    }
    if (n === "'") {
      let q = this.p + 2;
      let v = '';
      while (q < this.s.length && this.s[q] !== "'") {
        if (this.s[q] === '\\' && q + 1 < this.s.length) {
          v += this.s[q + 1];
          q += 2;
        } else v += this.s[q++];
      }
      this.p = q + 1;
      return { t: 'lit', v };
    }
    if (n === '"') {
      this.p++;
      return { t: 'lit', v: '' };
    }
    const m = /^([A-Za-z_]\w*|\d|[@*?#$!-])/.exec(this.s.slice(this.p + 1, this.p + 80));
    if (!m) return null;
    this.p += 1 + m[0].length;
    return { t: 'var', name: m[1] };
  }
  backtick() {
    let q = this.p + 1;
    let inner = '';
    const map = [];
    while (q < this.s.length && this.s[q] !== '`') {
      if (this.s[q] === '\\' && q + 1 < this.s.length && '`$\\'.includes(this.s[q + 1])) {
        inner += this.s[q + 1];
        map.push(this.line(q + 1));
        q += 2;
      } else {
        inner += this.s[q];
        map.push(this.line(q));
        q++;
      }
    }
    this.p = q + 1;
    return { t: 'cmd', body: new Parser(inner, map).list(S()) };
  }
}

// ---------- 흐름 추적 ----------
const LOG = { k: 'log' };
const NUL = { k: 'null' };
const CLOSED = { k: 'closed' };
const ASSIGN_RE = /^([A-Za-z_]\w*)(\[[^\]]*\])?(\+?)=/;
// 입력 스트림. 다 읽었는지(소진)는 경로마다 다르므로 Shell.used(경로 상태)에 둔다.
const inStream = (taints) => ({ k: 'in', st: { taints } });
// 낱말 경로 후보 최대 개수(경로 비교용). 옛 문구 검사는 후보를 자르지 않는 seq(조각별 후보 열)로 한다.
const ALTS = 256;
const OLD = '예시 값';
const uniq = (xs) => [...new Set(xs)];
// 조각별 글자 후보 열(pieces)을 이어 붙인 어느 조합이든 needle을 만들 수 있는가.
// 상태 = 지금까지 글자의 끝이 needle 앞부분과 겹치는 최대 길이(KMP). 조합 수와 무관하게 정확하다.
function mayContain(pieces, needle = OLD) {
  let states = new Set([0]);
  for (const alts of pieces) {
    const next = new Set();
    for (const k of states)
      for (const a of uniq(alts)) {
        const s = needle.slice(0, k) + a;
        if (s.includes(needle)) return true;
        let m = Math.min(needle.length - 1, s.length);
        while (m > 0 && !s.endsWith(needle.slice(0, m))) m--;
        next.add(m);
      }
    states = next;
  }
  return false;
}
const seqOf = (w) => w.seq ?? [w.alts ?? [w.text]];
// 낱말들을 공백 하나로 이은 조각 열(echo 출력)
const joinSeq = (ws) => ws.flatMap((w, i) => (i ? [[' '], ...seqOf(w)] : seqOf(w)));
// 미설정·모르는 값의 자리 글자(파일 이름·옛 문구와 겹치지 않음)
const holdOf = (name) => `\${${name}}`;

// sed 스크립트에 q·Q(남은 입력을 읽지 않고 끝냄)가 있을 수 있는가. 해석할 수 없으면 true(소진 미확정).
function sedMayQuit(s) {
  let i = 0;
  const n = s.length;
  const skipTo = (chs) => {
    while (i < n && !chs.includes(s[i])) i++;
  };
  const delimited = (d) => {
    while (i < n) {
      if (s[i] === '\\') i += 2;
      else if (s[i++] === d) return;
    }
    throw new Error('sed');
  };
  const digits = () => {
    while (i < n && /\d/.test(s[i])) i++;
  };
  const addr = () => {
    if (/\d/.test(s[i])) {
      digits();
      if (s[i] === '~') {
        i++;
        digits();
      }
    } else if (s[i] === '$') i++;
    else if (s[i] === '+' || s[i] === '~') {
      i++;
      digits();
    } else if (s[i] === '/' || s[i] === '\\') {
      const d = s[i] === '/' ? '/' : s[i + 1];
      i += s[i] === '/' ? 1 : 2;
      delimited(d);
      while (i < n && 'IM'.includes(s[i])) i++;
    } else return false;
    return true;
  };
  const sp = () => {
    while (i < n && ' \t'.includes(s[i])) i++;
  };
  try {
    while (i < n) {
      if (' \t\n;}'.includes(s[i])) {
        i++;
        continue;
      }
      if (addr()) {
        sp();
        if (s[i] === ',') {
          i++;
          sp();
          addr();
        }
      }
      sp();
      while (s[i] === '!') {
        i++;
        sp();
      }
      const c = s[i++];
      if (c === undefined) break;
      if (c === 'q' || c === 'Q') return true;
      if (c === '{') continue;
      if (c === 's' || c === 'y') {
        const d = s[i++];
        delimited(d);
        delimited(d);
        if (c === 's') skipTo(';\n}');
      } else if ('aic#'.includes(c)) skipTo('\n');
      else if ('rRwWe:btTvlL'.includes(c)) skipTo(c === ':' || 'rRwW'.includes(c) ? '\n' : ';\n}');
      else if (!'=dDgGhHnNpPxzF'.includes(c)) return true;
    }
  } catch {
    return true;
  }
  return false;
}
const fresh = (taints) => taints.map((x) => ({ file: x.file, line: null })); // 변수·캡처에 담기면 찍는 줄에서 보고
const baseName = (x) => (x ?? '').split('/').pop();
const isSummary = (p) => /GITHUB_STEP_SUMMARY|github\.step_summary/.test(p);

// 경로 비교용 정규화: // → /, . 조각 제거. .. 은 풀지 않는다. 변수·Actions 식은 글자 그대로.
function canon(p) {
  if (!p) return '';
  const abs = p.startsWith('/');
  const segs = p.split('/').filter((x) => x !== '' && x !== '.');
  return (abs ? '/' : '') + segs.join('/') || (abs ? '/' : '.');
}

// 짧은 옵션 중 값을 받는 글자(short)와 긴 옵션의 값 개수(long)로 옵션과 위치 인자를 나눈다.
function opts(ws, short = '', long = {}) {
  const o = [];
  const pos = [];
  let end = false;
  for (let i = 0; i < ws.length; ) {
    const w = ws[i++];
    const x = w.text;
    if (end || x === '-' || !x.startsWith('-') || x.length < 2) {
      pos.push(w);
      continue;
    }
    if (x === '--') {
      end = true;
      continue;
    }
    // va: 옵션값의 글자 후보(갈래마다 다른 변수 값)
    const tail = (from) => (w.alts ?? [x]).map((a) => a.slice(from));
    if (x.startsWith('--')) {
      const eq = x.indexOf('=');
      const n = eq < 0 ? x : x.slice(0, eq);
      if (eq >= 0) o.push({ n, v: x.slice(eq + 1), va: tail(eq + 1) });
      else {
        const cnt = long[n] ?? 0;
        o.push({ n, v: ws[i]?.text, va: ws[i]?.alts });
        i += cnt;
      }
      continue;
    }
    if (/^-\d+$/.test(x)) {
      o.push({ n: '-#', v: x.slice(1) });
      continue;
    }
    for (let k = 1; k < x.length; k++) {
      const ch = x[k];
      if (short.includes(ch)) {
        let v = x.slice(k + 1);
        let va = tail(k + 1);
        if (v === '') {
          va = ws[i]?.alts;
          v = ws[i++]?.text;
        }
        o.push({ n: `-${ch}`, v, va });
        break;
      }
      o.push({ n: `-${ch}` });
    }
  }
  return { o, pos };
}
// 같은 옵션을 여러 번 주면 셸 내장 명령(mapfile·read·printf)은 마지막 값을 쓴다.
const lastOpt = (o, n) => o.findLast((x) => x.n === n);

// printf 서식을 인자로 채운 출력 글자(옛 문구 검사용). 인자가 남으면 서식을 반복한다.
function printfText(args) {
  if (!args.length) return '';
  const esc = (s) => s.replace(/\\([nt\\])/g, (_, c) => (c === 'n' ? '\n' : c === 't' ? '\t' : '\\'));
  const fmt = esc(args[0]);
  let vals = args.slice(1);
  let out = '';
  for (let round = 0; round < 64; round++) {
    let k = 0;
    out += fmt.replace(/%(%|[-+ #0]*\d*(?:\.\d*)?[a-zA-Z])/g, (_, a) => (a === '%' ? '%' : esc(vals[k++] ?? '')));
    vals = vals.slice(k);
    if (!k || !vals.length) break;
  }
  return out;
}

const CURL_LONG = Object.fromEntries(
  [
    '--output', '--output-dir', '--max-time', '--connect-timeout', '--data', '--data-raw', '--data-binary', '--data-urlencode',
    '--data-ascii', '--json', '--header', '--request', '--user', '--user-agent', '--referer', '--write-out', '--retry',
    '--retry-delay', '--retry-max-time', '--proxy', '--upload-file', '--form', '--form-string', '--cookie', '--cookie-jar',
    '--range', '--url', '--config', '--cacert', '--cert', '--key', '--dump-header', '--trace', '--trace-ascii', '--stderr',
    '--limit-rate', '--max-filesize', '--resolve', '--interface', '--oauth2-bearer', '--expect100-timeout', '--speed-limit',
    '--speed-time', '--variable',
  ].map((n) => [n, 1]),
);
// 입력을 그대로(또는 가공해) 표준 출력으로 내는 명령: [값 받는 짧은 옵션, 값 받는 긴 옵션]
const FILTER = {
  cat: [''], tac: ['s'], nl: ['bdfhilnsvw'], rev: [''], less: ['bhjkoOpPtTxyz'], more: ['n'],
  head: ['nc', { '--lines': 1, '--bytes': 1 }], tail: ['ncs', { '--lines': 1, '--bytes': 1, '--pid': 1, '--sleep-interval': 1 }],
  // hexdump -C·column -t 는 값 없는 옵션, od -w 는 붙여 쓸 때만 값을 받는다.
  base64: ['w', { '--wrap': 1 }], xxd: ['cglosn'], od: ['AjNSt'], hexdump: ['efns'], hd: ['efns'], strings: ['nte'], fold: ['w', { '--width': 1 }],
  fmt: ['wpg'], column: ['cosNRHWEl'], iconv: ['ft'], cut: ['bcdf', { '--delimiter': 1, '--fields': 1, '--bytes': 1, '--characters': 1 }],
  sort: ['kotST', { '--key': 1, '--output': 1, '--field-separator': 1 }], uniq: ['fsw'], paste: ['d'], expand: ['t'], unexpand: ['t'],
  pr: ['hlwoN'],
};
// 첫 위치 인자가 스크립트·패턴인 명령: [짧은, 긴, 스크립트를 주는 옵션]
const SCRIPTED = {
  sed: ['efl', { '--expression': 1, '--file': 1, '--line-length': 1 }, ['-e', '--expression', '-f', '--file']],
  grep: ['efmABCdD', { '--regexp': 1, '--file': 1, '--max-count': 1, '--context': 1, '--include': 1, '--exclude': 1 }, ['-e', '--regexp', '-f', '--file']],
  awk: ['Fvf', {}, ['-f', '--file']],
  jq: ['fL', { '--arg': 2, '--argjson': 2, '--slurpfile': 2, '--rawfile': 2, '--indent': 1, '--from-file': 1 }, ['-f', '--from-file']],
};
const ALIAS = { egrep: 'grep', fgrep: 'grep', rg: 'grep', gawk: 'awk', mawk: 'awk', nawk: 'awk', readarray: 'mapfile', more: 'more' };
const QUIET_GREP = S('-q', '--quiet', '--silent', '-c', '--count', '-l', '--files-with-matches', '-L', '--files-without-match');
const COUNT_ONLY = S('wc', 'md5sum', 'sha1sum', 'sha256sum', 'sha512sum', 'b2sum', 'cksum', 'sum', 'cmp');
const SILENT = S(
  'rm', 'rmdir', 'test', '[', '[[', 'true', 'false', ':', 'exit', 'return', 'cd', 'pushd', 'popd', 'mkdir', 'touch', 'chmod', 'chown',
  'sleep', 'stat', 'du', 'ls', 'shift', 'set', 'unset', 'wait', 'trap', 'kill', 'sync', 'mktemp', 'basename', 'dirname', 'date', 'seq',
  'which', 'type', 'hash', 'ulimit', 'umask', 'source', '.', 'break', 'continue', 'let', 'shopt', 'alias', 'unalias', 'getopts',
  'disown', 'curl',
);
const DECL = S('export', 'local', 'declare', 'typeset', 'readonly');

class Shell {
  constructor(prep, files, report, idx) {
    this.exprs = prep.exprs;
    this.files = files; // 정규화 경로 → 처음 curl -o 로 받은 파일
    this.report = report;
    this.idx = idx;
    // 경로 상태: vars(변수 → 담긴 본문), strs(변수 → 알 수 있는 글자 값), used(다 읽은 입력 스트림)
    this.vars = new Map();
    this.strs = new Map();
    this.used = new Set();
    this.args = null; // 함수 안 위치 인자 [{ text, taints, known }] (밖에서는 null)
    this.funcs = new Map();
    this.procOut = new Map();
    this.nproc = 0;
    this.depth = 0;
  }
  start(ast) {
    this.list(ast, new Map([[0, inStream([])], [1, LOG], [2, LOG]]));
  }
  // ----- 갈래 경로: 같은 시작 상태에서 따로 돌리고, 가능한 결과를 합친다 -----
  snap() {
    return { vars: new Map(this.vars), strs: new Map(this.strs), used: new Set(this.used) };
  }
  restore(s) {
    this.vars = new Map(s.vars);
    this.strs = new Map(s.strs);
    this.used = new Set(s.used);
  }
  // 합치기: 본문 오염과 글자 후보는 어느 경로든 있으면 남기고(합집합),
  // 입력 소진은 모든 경로가 소진했을 때만 인정한다.
  join(states) {
    const vars = new Map();
    for (const s of states)
      for (const [k, v] of s.vars) {
        const seen = new Set();
        vars.set(k, [...(vars.get(k) ?? []), ...v].filter((x) => !seen.has(`${x.file}\0${x.line}`) && seen.add(`${x.file}\0${x.line}`)));
      }
    // 글자 후보: 어느 경로에서든 알 수 있는 값은 모두 남기고, 그 변수가 미설정·모르는 값인 경로는
    // 자리 글자(${이름})를 후보에 더한다. 후보 수 때문에 알려진 값을 버리지 않는다.
    const strs = new Map();
    const keys = new Set(states.flatMap((s) => [...s.strs.keys()]));
    for (const k of keys) strs.set(k, uniq(states.flatMap((s) => (s.strs.has(k) ? s.strs.get(k) : [holdOf(k)]))));
    const used = new Set([...states[0].used].filter((x) => states.every((s) => s.used.has(x))));
    return { vars, strs, used };
  }
  // 0번 이상 도는 몸통: 0·1·2회 결과를 합친다.
  loop(fn) {
    let acc = this.snap();
    for (let k = 0; k < 2; k++) {
      this.restore(acc);
      fn();
      acc = this.join([acc, this.snap()]);
    }
    this.restore(acc);
  }
  // 경로 글자(하나 또는 후보 목록) 가운데 받은 파일이 있으면 그 본문
  fileTaint(texts) {
    const out = [];
    for (const x of [texts].flat()) {
      const p = canon(x);
      if (this.files.has(p) && !out.some((e) => e.file === this.files.get(p))) out.push({ file: this.files.get(p), line: null });
    }
    return out;
  }
  // 낱말 값: text(알 수 있는 글자, 모르는 변수는 ${이름} 그대로), alts(갈래마다 다를 수 있는 글자 후보, alts[0] === text),
  // taints(담긴 본문), known(명령 치환·산술·변형 확장이 없어 글자를 그대로 믿을 수 있음)
  val(parts, t) {
    let alts = [''];
    let known = true;
    const taints = [];
    const seq = []; // 조각별 글자 후보 열(자르지 않음)
    const cat = (opts) => {
      alts = uniq(alts.flatMap((a) => [opts].flat().map((o) => a + o))).slice(0, ALTS);
    };
    const add = (opts) => {
      cat(opts);
      seq.push([opts].flat());
    };
    for (const x of parts) {
      if (x.t === 'lit') add(x.v);
      else if (x.t === 'dq') {
        const v = this.val(x.parts, t);
        cat(v.alts);
        seq.push(...v.seq);
        known &&= v.known;
        taints.push(...v.taints);
      } else if (x.t === 'var') {
        const r = x.rest ? this.val(x.rest, t) : { text: '', taints: [], known: true };
        taints.push(...r.taints);
        const plain = !x.len && r.text === '';
        const hold = `\${${x.len ? '#' : ''}${x.name}${r.text}}`;
        if (this.args && /^([1-9]\d*|[@*#])$/.test(x.name)) {
          // 함수 위치 인자
          const a = x.name === '#' ? null : /\d/.test(x.name) ? this.args.slice(Number(x.name) - 1, Number(x.name)) : this.args;
          if (a) for (const e of a) taints.push(...e.taints);
          if (!plain) {
            add(hold);
            known = false;
          } else if (x.name === '#') add(String(this.args.length));
          else if (a.length === 1) {
            cat(a[0].alts ?? a[0].text);
            seq.push(...seqOf(a[0]));
            known &&= a[0].known;
          } else {
            cat(a.map((e) => e.text).join(' '));
            seq.push(...joinSeq(a));
            known &&= a.every((e) => e.known);
          }
          continue;
        }
        if (!x.len) taints.push(...(this.vars.get(x.name) ?? []));
        if (plain && this.strs.has(x.name)) add(this.strs.get(x.name));
        else {
          add(hold);
          if (!plain) known = false;
        }
      } else if (x.t === 'cmd') {
        taints.push(...fresh(this.capture(x.body, t)));
        add('$(…)');
        known = false;
      } else if (x.t === 'arith') {
        add('$((…))');
        known = false;
      } else if (x.t === 'expr') add(this.exprs.get(x.v) ?? '');
      else if (x.t === 'proc') {
        known = false;
        const path = `/dev/fd/p${this.idx}_${++this.nproc}`;
        if (x.dir === '<') {
          const buf = this.capture(x.body, t);
          if (buf.length && !this.files.has(path)) this.files.set(path, buf[0].file);
        } else this.procOut.set(path, { body: x.body, t });
        add(path);
      } else if (x.t === 'arr') {
        known = false;
        for (const w of x.words) {
          const v = this.val(w.parts, t);
          add(`${v.text} `);
          taints.push(...v.taints);
        }
      }
    }
    return { text: alts[0], alts, taints, known, seq };
  }
  capture(body, t) {
    const buf = [];
    const g = new Map(t);
    g.set(1, { k: 'cap', buf });
    this.list(body, g);
    return buf;
  }
  // 경로 후보가 여럿이면 가장 새기 쉬운 곳(로그·파이프·캡처 > summary > 일반 파일 > 버림)을 고른다
  outDestAny(texts, t) {
    const rank = (d) => (d.k === 'null' || d.k === 'closed' ? 3 : d.k !== 'file' ? 0 : isSummary(d.path) ? 1 : 2);
    return [texts]
      .flat()
      .map((x) => this.outDest(x, t))
      .reduce((a, b) => (rank(b) < rank(a) ? b : a));
  }
  outDest(text, t) {
    const p = canon(text);
    if (p === '/dev/null') return NUL;
    if (p === '/dev/stdout') return t.get(1) ?? CLOSED;
    if (p === '/dev/stderr') return t.get(2) ?? CLOSED;
    const m = /^\/dev\/fd\/(\d+)$/.exec(p);
    if (m) return t.get(Number(m[1])) ?? CLOSED;
    return { k: 'file', path: p };
  }
  emit(dest, taints, line) {
    if (!dest || !taints.length) return;
    for (const tn of taints) {
      const at = tn.line ?? line;
      if (dest.k === 'log') this.report(at, tn.file);
      else if (dest.k === 'pipe') dest.st.taints.push({ file: tn.file, line: at });
      else if (dest.k === 'cap') dest.buf.push({ file: tn.file, line: at });
      else if (dest.k === 'file') {
        if (isSummary(dest.path)) this.report(at, tn.file);
        else if (this.procOut.has(dest.path) && this.depth < 8) {
          const { body, t } = this.procOut.get(dest.path);
          const g = new Map(t);
          g.set(0, inStream([{ file: tn.file, line: at }]));
          this.depth++;
          this.list(body, g);
          this.depth--;
        } else if (!this.files.has(dest.path)) this.files.set(dest.path, tn.file);
      }
    }
  }
  readIn(t, fd, all) {
    const d = t.get(fd);
    if (!d || d.k !== 'in' || this.used.has(d.st)) return [];
    if (all) this.used.add(d.st);
    return d.st.taints.slice();
  }
  redirect(t, redirs) {
    if (!redirs?.length) return t;
    const g = new Map(t);
    for (const r of redirs) {
      if (r.hd) {
        g.set(r.fd ?? 0, inStream(fresh(this.val(r.hd.parts, t).taints)));
        continue;
      }
      const w = this.val(r.word.parts, t);
      const x = w.text;
      switch (r.op) {
        case '>':
        case '>>':
        case '>|':
          g.set(r.fd ?? 1, this.outDestAny(w.alts, g));
          break;
        case '&>':
        case '&>>': {
          const d = this.outDestAny(w.alts, g);
          g.set(1, d);
          g.set(2, d);
          break;
        }
        case '>&':
        case '<&': {
          const fd = r.fd ?? (r.op === '>&' ? 1 : 0);
          if (/^\d+$/.test(x)) g.set(fd, g.get(Number(x)) ?? CLOSED);
          else if (x === '-') g.set(fd, CLOSED);
          else if (/^\d+-$/.test(x)) {
            const n = parseInt(x, 10);
            g.set(fd, g.get(n) ?? CLOSED);
            g.set(n, CLOSED);
          } else if (r.op === '>&' && r.fd === null) {
            const d = this.outDestAny(w.alts, g);
            g.set(1, d);
            g.set(2, d);
          } else g.set(fd, r.op === '<&' ? inStream(this.fileTaint(w.alts)) : this.outDestAny(w.alts, g));
          break;
        }
        case '<':
        case '<>':
          g.set(r.fd ?? 0, canon(x) === '/dev/stdin' ? g.get(0) : inStream(this.fileTaint(w.alts)));
          break;
        case '<<<':
          g.set(r.fd ?? 0, inStream(fresh(w.taints)));
          break;
      }
    }
    return g;
  }
  list(items, t) {
    const ref = { t };
    for (const pl of items) {
      if (!pl.cond) {
        this.pipe(pl, ref);
        continue;
      }
      // && · || 뒤: 실행된 경로와 안 된 경로를 합친다
      const s = this.snap();
      this.pipe(pl, ref);
      this.restore(this.join([s, this.snap()]));
    }
  }
  pipe(pl, ref) {
    let prev = null;
    const n = pl.cmds.length;
    for (let i = 0; i < n; i++) {
      const t = new Map(ref.t);
      if (prev) t.set(0, { k: 'in', st: prev });
      let st = null;
      if (i < n - 1) {
        st = { taints: [] };
        t.set(1, { k: 'pipe', st });
      }
      // |& 의 암묵적 2>&1 은 그 명령의 명시적 리다이렉션 뒤에 적용된다(bash 매뉴얼 Pipelines).
      this.cmd(pl.cmds[i], t, n === 1 ? ref : null, i < n - 1 && pl.amp[i]);
      prev = st;
    }
  }
  cmd(node, t, ref, amp = false) {
    if (node.type === 'noop') return;
    if (node.type === 'func') {
      this.funcs.set(node.name, node.body);
      return;
    }
    if (node.type === 'simple') {
      this.simple(node, t, ref, amp);
      return;
    }
    const g = this.redirect(t, node.redirs);
    if (amp) g.set(2, g.get(1));
    if (node.type === 'group') {
      for (const l of node.body) this.list(l, g);
      return;
    }
    if (node.type === 'if') {
      // 조건은 차례로 돌고, 몸통은 갈래마다 따로 돈다. else가 없으면 '아무 몸통도 안 탐' 경로가 남는다.
      const outs = [];
      for (const c of node.clauses) {
        this.list(c.cond, g);
        const s = this.snap();
        this.list(c.body, g);
        outs.push(this.snap());
        this.restore(s);
      }
      if (node.els) this.list(node.els, g);
      outs.push(this.snap());
      this.restore(this.join(outs));
      return;
    }
    if (node.type === 'case') {
      this.val(node.word.parts, g);
      const s = this.snap();
      const outs = node.arms.map((a) => {
        this.restore(s);
        this.list(a, g);
        return this.snap();
      });
      if (!node.deflt || !outs.length) outs.push(s);
      this.restore(this.join(outs));
      return;
    }
    if (node.type === 'while') {
      this.list(node.cond, g);
      this.loop(() => {
        this.list(node.body, g);
        this.list(node.cond, g);
      });
      return;
    }
    if (node.type === 'for') {
      const ws = (node.words ?? []).map((w) => this.val(w.parts, g));
      if (node.words && ws.length && ws.length <= 16 && ws.every((w) => w.known && !w.text.includes('${'))) {
        // 글자를 아는 낱말 목록: 낱말마다 차례로 한 번씩
        for (const w of ws) {
          this.setVar(node.name, fresh(w.taints));
          this.strs.set(node.name, w.alts);
          this.list(node.body, g);
        }
        return;
      }
      const all = node.words ? ws.flatMap((w) => w.taints) : (this.args ?? []).flatMap((e) => e.taints);
      this.setVar(node.name, fresh(all));
      this.strs.delete(node.name);
      this.loop(() => this.list(node.body, g));
    }
  }
  setVar(name, taints, append) {
    this.vars.set(name, append ? [...(this.vars.get(name) ?? []), ...taints] : taints);
  }
  // 변수의 글자 후보 목록을 기록한다(모르면 지움)
  setStr(name, alts, known, append = false) {
    if (!known || (append && !this.strs.has(name))) this.strs.delete(name);
    else this.strs.set(name, append ? this.strs.get(name).flatMap((a) => alts.map((b) => a + b)).slice(0, ALTS) : alts);
  }
  // 값 전체를 알 수 없어도 옛 문구가 될 수 있으면 그 후보는 버리지 않는다
  keepOld(name) {
    this.strs.set(name, [OLD, holdOf(name)]);
  }
  assign(w) {
    const m = ASSIGN_RE.exec(w.text);
    if (!m) return;
    this.setVar(m[1], fresh(w.taints), m[3] === '+');
    const alts = (w.alts ?? [w.text]).filter((a) => a.startsWith(m[0])).map((a) => a.slice(m[0].length));
    const ok = w.known && !m[2] && alts.length > 0;
    if (!ok || (m[3] === '+' && !this.strs.has(m[1]))) {
      // 이름(ASCII)과 = 는 옛 문구의 글자와 겹치지 않으므로 낱말 전체 조각 열로 본다
      if (mayContain(seqOf(w))) this.keepOld(m[1]);
      else if (!(m[3] === '+' && this.strs.get(m[1])?.some((x) => x.includes(OLD)))) this.strs.delete(m[1]);
      return;
    }
    this.setStr(m[1], alts, true, m[3] === '+');
  }
  simple(node, t, ref, amp = false) {
    const ws = [];
    for (const w of node.words) {
      // 함수 안 "$@"·$@·$* 는 위치 인자 낱말들로 펼친다
      const p = w.parts.length === 1 && w.parts[0].t === 'dq' && w.parts[0].parts.length === 1 ? w.parts[0].parts[0] : w.parts.length === 1 ? w.parts[0] : null;
      if (this.args && p?.t === 'var' && (p.name === '@' || p.name === '*') && !p.len && !p.rest?.length) {
        for (const e of this.args) ws.push({ ...e, line: w.line });
        continue;
      }
      ws.push({ ...this.val(w.parts, t), line: w.line });
    }
    let i = 0;
    // 앞쪽 대입 낱말은 펼쳐지지 않으므로 node.words 와 ws 의 위치가 같다
    while (i < node.words.length && node.words[i].parts[0]?.t === 'lit' && ASSIGN_RE.test(node.words[i].parts[0].v)) i++;
    for (const a of ws.slice(0, i)) this.assign(a);
    const g = this.redirect(t, node.redirs);
    if (amp) g.set(2, g.get(1));
    let a = ws.slice(i);
    // 감싸는 명령 벗기기
    for (;;) {
      const n = baseName(a[0]?.text);
      if (n === 'exec' && a.length === 1) {
        if (ref) ref.t = g;
        return;
      }
      if (['sudo', 'command', 'builtin', 'nohup', 'time', 'exec', 'stdbuf', 'nice', 'env', 'timeout'].includes(n)) {
        a = a.slice(1);
        while (a.length && (a[0].text.startsWith('-') || (n === 'env' && ASSIGN_RE.test(a[0].text)))) {
          const o = a[0].text;
          a = a.slice(o === '-n' || o === '-u' || o === '-s' || o === '-k' ? 2 : 1);
        }
        if (n === 'timeout') a = a.slice(1);
        continue;
      }
      break;
    }
    if (!a.length) return;
    this.run(ALIAS[baseName(a[0].text)] ?? baseName(a[0].text), a.slice(1), g, node.line);
  }
  run(name, rest, t, line) {
    const out = (taints) => this.emit(t.get(1), taints, line);
    const fileIn = (ws, all = true) => ws.flatMap((w) => (w.text === '-' ? this.readIn(t, 0, all) : this.fileTaint(w.alts ?? w.text)));
    const argOf = (w) => ({ text: w.text, alts: w.alts, taints: w.taints, known: w.known, seq: w.seq });
    if (name === 'echo') {
      // echo 는 인자를 공백 하나로 이어 찍는다. 갈래마다 다른 값은 어느 조합이든 옛 문구가 되면 잡는다.
      if (mayContain(joinSeq(rest))) this.report(line, null);
      out(rest.flatMap((w) => w.taints));
      return;
    }
    if (name === 'printf') {
      const r = opts(rest, 'v');
      const v = lastOpt(r.o, '-v');
      const taints = r.pos.flatMap((w) => w.taints);
      // 인자별 글자 후보의 모든 조합으로 서식을 채운다. 조합이 너무 많으면 인자를 이어 붙인 조각 열로도 본다.
      const choices = r.pos.map((w) => uniq(w.alts ?? [w.text]));
      const n = choices.reduce((a, c) => a * c.length, 1);
      let texts = null;
      if (n <= 4096) {
        texts = [[]];
        for (const c of choices) texts = texts.flatMap((p) => c.map((x) => [...p, x]));
        texts = uniq(texts.map(printfText));
      }
      const bad = texts ? texts.some((x) => x.includes(OLD)) : mayContain(joinSeq(r.pos));
      if (v) {
        this.setVar(v.v, fresh(taints));
        // 후보를 다 셀 수 없어도 옛 문구가 될 수 있으면 그 후보는 남긴다
        if (texts && r.pos.every((w) => w.known)) this.strs.set(v.v, texts);
        else if (bad) this.keepOld(v.v);
        else this.strs.delete(v.v);
      } else {
        if (bad) this.report(line, null);
        out(taints);
      }
      return;
    }
    const fn = this.funcs.get(name);
    if (fn) {
      if (this.depth < 8) {
        // 위치 인자($1·"$@"…)에 넘긴 낱말을 묶고, 끝나면 되돌린다
        const saved = this.args;
        this.args = rest.map(argOf);
        this.depth++;
        this.cmd(fn, t, null);
        this.depth--;
        this.args = saved;
      }
      return;
    }
    if (name === 'shift') {
      const k = rest.length ? Number(rest[0].text) : 1;
      if (this.args && Number.isInteger(k) && k >= 0) this.args = this.args.slice(k);
      return;
    }
    if (name === 'set') {
      const k = rest.findIndex((w) => w.text === '--');
      if (k >= 0) this.args = rest.slice(k + 1).map(argOf);
      return;
    }
    if (name === 'dd') {
      // dd if=입력 of=출력 (없으면 표준 입력·출력). 같은 피연산자는 마지막 값.
      const op = (p) => {
        const w = rest.findLast((x) => x.text.startsWith(p));
        return w && (w.alts ?? [w.text]).map((a) => a.slice(p.length));
      };
      const src = op('if=');
      const taints = src === undefined ? this.readIn(t, 0, true) : this.fileTaint(src);
      const dst = op('of=');
      if (dst === undefined) out(taints);
      else this.emit(this.outDestAny(dst, t), taints, line);
      return;
    }
    if (name === 'curl') {
      const r = opts(rest, 'oHdXuAemxTFbcrYyzEKCDUQtPw', CURL_LONG);
      const dir = lastOpt(r.o, '--output-dir')?.v;
      for (const x of r.o) {
        if ((x.n !== '-o' && x.n !== '--output') || x.v == null) continue;
        // 갈래마다 다른 저장 경로면 후보 모두를 받은 파일로 본다
        for (const cand of x.va ?? [x.v]) {
          let p = canon(cand);
          if (p === '/dev/null' || p === '-' || p === '.') continue;
          if (dir && !p.startsWith('/')) p = canon(`${dir}/${p}`);
          if (!this.files.has(p)) this.files.set(p, p);
        }
      }
      return;
    }
    if (name === 'read') {
      const r = opts(rest, 'adinNptu');
      const u = lastOpt(r.o, '-u');
      const taints = fresh(this.readIn(t, u ? Number(u.v) : 0, false));
      const names = r.pos.map((w) => w.text);
      const arr = lastOpt(r.o, '-a');
      if (arr) names.push(arr.v);
      if (!names.length) names.push('REPLY');
      for (const n of names) {
        this.setVar(n, taints);
        this.strs.delete(n);
      }
      return;
    }
    if (name === 'mapfile') {
      const r = opts(rest, 'dnOsuCc');
      const u = lastOpt(r.o, '-u');
      const n = lastOpt(r.o, '-n');
      // 마지막 -n 이 0 이거나 없음 → 끝까지 읽어 소진, 양수(또는 알 수 없는 값) → 나머지가 남는다
      const all = !n || (/^\d+$/.test(n.v ?? '') && Number(n.v) === 0);
      const v = r.pos[0]?.text ?? 'MAPFILE';
      this.setVar(v, fresh(this.readIn(t, u ? Number(u.v) : 0, all)));
      this.strs.delete(v);
      return;
    }
    if (DECL.has(name)) {
      for (const w of rest) this.assign(w);
      return;
    }
    if (name === 'cp' || name === 'mv' || name === 'install') {
      const r = opts(rest, 'tS', { '--target-directory': 1 });
      if (r.pos.length >= 2) {
        const last = r.pos.at(-1);
        for (const s of r.pos.slice(0, -1))
          for (const { file } of this.fileTaint(s.alts ?? s.text))
            for (const d of last.alts ?? [last.text]) if (!this.files.has(canon(d))) this.files.set(canon(d), file);
      }
      return;
    }
    if (name === 'tr') {
      out(this.readIn(t, 0, true));
      return;
    }
    if (name === 'tee') {
      const r = opts(rest, '');
      const taints = this.readIn(t, 0, true);
      out(taints);
      for (const w of r.pos) this.emit(this.outDestAny(w.alts ?? w.text, t), taints, line);
      return;
    }
    if (SCRIPTED[name]) {
      const [short, long, scriptOpts] = SCRIPTED[name];
      const r = opts(rest, short, long);
      const given = r.o.filter((x) => scriptOpts.includes(x.n));
      const files = given.length ? r.pos : r.pos.slice(1);
      // 스크립트 글자 후보(파일로 준 스크립트는 내용을 모름 → null)
      const scripts = given.length
        ? given.map((x) => (['-f', '--file', '--from-file'].includes(x.n) ? null : { alts: x.va ?? [x.v ?? ''], known: true }))
        : r.pos.length
          ? [{ alts: r.pos[0].alts ?? [r.pos[0].text], known: r.pos[0].known }]
          : [];
      const unknownScript = (s) => !s || !s.known || s.alts.some((a) => a.includes('${') || a.includes('$('));
      // 조기 종료할 수 있으면(남은 입력을 안 읽을 수 있으면) 입력 소진을 확정하지 않는다.
      let early = false;
      if (name === 'grep') early = r.o.some((x) => ['-m', '--max-count', '-q', '--quiet', '--silent', '-l', '--files-with-matches', '-L', '--files-without-match'].includes(x.n));
      else if (name === 'sed') early = !scripts.length || scripts.some((s) => unknownScript(s) || s.alts.some(sedMayQuit));
      else if (name === 'awk') early = scripts.some((s) => unknownScript(s) || s.alts.some((a) => /\b(exit|nextfile)\b/.test(a)));
      else if (name === 'jq')
        early = r.o.some((x) => x.n === '-n' || x.n === '--null-input') || scripts.some((s) => unknownScript(s) || s.alts.some((a) => /\b(input|halt|halt_error)\b/.test(a)));
      const taints = files.length ? fileIn(files, !early) : this.readIn(t, 0, !early);
      if (name === 'sed' && r.o.some((x) => x.n === '-i' || x.n === '--in-place')) return;
      if (name === 'grep' && r.o.some((x) => QUIET_GREP.has(x.n))) return;
      out(taints);
      return;
    }
    if (FILTER[name]) {
      const [short, long] = FILTER[name];
      const r = opts(rest, short, long);
      const part = name === 'head';
      const taints = r.pos.length ? fileIn(r.pos, !part) : this.readIn(t, 0, !part);
      const o = name === 'sort' && (lastOpt(r.o, '-o') ?? lastOpt(r.o, '--output'));
      if (o) this.emit(this.outDestAny(o.va ?? o.v, t), taints, line);
      else out(taints);
      return;
    }
    if (COUNT_ONLY.has(name)) {
      // 피연산자가 없거나 - 가 있으면 표준 입력을 읽는다. cmp 는 처음 다른 곳에서 멈출 수 있어 소진을 확정하지 않는다.
      const pos = opts(rest).pos;
      if (!pos.length || pos.some((w) => w.text === '-') || (name === 'cmp' && pos.length < 2)) this.readIn(t, 0, name !== 'cmp');
      return;
    }
    if (SILENT.has(name)) return;
    // 모르는 명령: 받은 본문(인자·파일·표준 입력)을 출력할 수 있다고 본다(표준 입력은 소진하지 않음).
    out([...rest.flatMap((w) => w.taints), ...rest.flatMap((w) => this.fileTaint(w.alts ?? w.text)), ...this.readIn(t, 0, false)]);
  }
}

export function publicLogProblems(workflows) {
  const out = [];
  for (const [name, text] of Object.entries(workflows ?? {})) {
    const preps = extractRuns(text).map(prepare);
    const files = new Map();
    let found = new Set();
    // 뒤 스텝의 curl -o 가 앞 스텝의 출력에도 걸리도록, 받은 파일 목록이 더 늘지 않을 때까지 반복한다.
    for (let round = 0; round < 10; round++) {
      const before = files.size;
      found = new Set();
      const report = (line, file) =>
        found.add(file === null ? `${name}:${line} 옛 빈 데이터 문구` : `${name}:${line} 응답 본문 출력 (${file})`);
      preps.forEach((p, idx) => new Shell(p, files, report, idx).start(p.ast));
      if (files.size === before) break;
    }
    out.push(...found);
  }
  const key = (s) => {
    const m = /^(.*?):(\d+) (.*)$/.exec(s);
    return m ? [m[1], Number(m[2]), m[3]] : [s, 0, ''];
  };
  return out.sort((a, b) => {
    const [fa, la, ra] = key(a);
    const [fb, lb, rb] = key(b);
    return fa < fb ? -1 : fa > fb ? 1 : la - lb || (ra < rb ? -1 : ra > rb ? 1 : 0);
  });
}

// deploy-cf.yml을 고치는 PM PR이 이 목록을 함께 비운다.
// (.github/는 보호 경로라 이 저장소 스텝에서 고칠 수 없다. 새 위반은 여기에 넣지 않고 고친다.)
export const PENDING_PM_PR = [
  'deploy-cf.yml:48 옛 빈 데이터 문구',
  'deploy-cf.yml:58 응답 본문 출력 (body.html)',
];

// ---------- 가짜 워크플로 ----------
const HEAD = ['name: t', 'on: push', 'jobs:', '  t:', '    runs-on: ubuntu-latest', '    steps:', '      - run: |'];
const wf = (...script) => [...HEAD, ...script.map((l) => `          ${l}`)].join('\n') + '\n';
const at = (k) => HEAD.length + k; // 스크립트 k번째 줄(1부터)의 워크플로 줄 번호
const check = (...script) => publicLogProblems({ 't.yml': wf(...script) });
const body = (k, f = 'body.html') => `t.yml:${at(k)} 응답 본문 출력 (${f})`;
const old = (k) => `t.yml:${at(k)} 옛 빈 데이터 문구`;
const raw = (k, f = 'body.html') => `t.yml:${k} 응답 본문 출력 (${f})`; // 워크플로 줄 번호 그대로
const yml = (...lines) => publicLogProblems({ 't.yml': lines.join('\n') + '\n' });
const GET = 'curl -s -o body.html "$u"';

// ---------- 통과 쪽 ----------
const PASS = [
  ['③ /dev/null로 버리고 상태 코드만', [`code=$(curl -s -o /dev/null -w '%{http_code}' "$base$p")`, 'echo "$code $p"', 'curl -s -o "/dev/null" "$u"']],
  ['④ 저장 뒤 지우기만', [GET, 'rm -f body.html']],
  ['④ 크기만 잼(wc -c)', [GET, 'wc -c body.html', 'wc -c < body.html', 'size=$(wc -c < body.html)', 'echo "$size"', 'cat body.html | wc -c']],
  ['⑤ 주석 줄에만 있음', [GET, '# head body.html', 'echo ok # cat body.html']],
  ['⑥ 다른 파일 이름 출력', [GET, 'head notes.txt', 'cat ./notes.txt']],
  ['⑧ 새 빈 데이터 문구', ['if [ -z "$DATABASE_URL" ]; then echo "DATABASE_URL 없음 — 데이터 연결 중으로 표시(DB 미설정)"; exit 0; fi']],
  ['옵션값 5는 입력 파일이 아님 (curl -o 5 뒤 head -n 5 notes.txt)', ['curl -s -o 5 "$u"', 'head -n 5 notes.txt', 'tail -c 5 notes.txt', 'head -n5 notes.txt', 'tail --lines=5 notes.txt']],
  ['sed 스크립트는 입력 파일이 아님 (curl -o p 뒤 sed p notes.txt)', ['curl -s -o p "$u"', 'sed p notes.txt', 'sed -n -e p notes.txt', 'grep p notes.txt', 'awk p notes.txt']],
  ['sed -i 제자리 수정은 출력이 없음', [GET, "sed -i 's/a/b/' body.html"]],
  ['그룹 출력을 버리거나 크기만 잼', [
    GET,
    '{ cat body.html; } > /dev/null',
    '{ cat body.html; } | wc -c',
    '( head body.html ) 2>&1 | wc -c',
    '{ cat body.html >&3; } 3>/dev/null',
    '{ cat body.html >&4; } > /dev/null 4>&1',
    '{ cat body.html; } &> /dev/null',
  ]],
  ['mapfile -n 0·readarray는 표준 입력을 끝까지 읽어 뒤 cat에 남기지 않음', [
    GET,
    '{ mapfile -n 0 lines; cat; } < body.html',
    '{ readarray -t lines; cat; } < body.html',
    'echo "${#lines[@]}"',
  ]],
  ['read로 읽기만 하고 찍지 않음', [GET, '{ read -r first; echo ok; } < body.html', 'read -r x < body.html', 'echo "${#x}"']],
  ['다른 경로·다른 Actions 식은 합치지 않음', [
    'curl -s -o tmp/body "$u"',
    'curl -s -o "${{ runner.temp }}/body" "$u"',
    'cat tmp/body2',
    'cat "${{ github.workspace }}/body"',
    'cat "$RUNNER_TEMP/body"',
    'cat body',
  ]],
  // 분기별 입력 상태: 모든 경로가 표준 입력을 소진하면 뒤 cat에는 남는 것이 없다
  ['모든 분기가 표준 입력을 소진', [
    GET,
    '{ if [ "$d" = no ]; then wc -c; else mapfile x; fi; cat; } < body.html',
    '{ case "$m" in a) wc -c ;; *) mapfile -n 0 x ;; esac; cat; } < body.html',
    '{ if [ "$d" = no ]; then wc -c; elif [ "$e" = 1 ]; then readarray x; else cat > /dev/null; fi; cat; } < body.html',
  ]],
  ['분기에서 덮어쓴 변수라도 본문을 담은 경로가 없으면 통과', [GET, 'if true; then v=ok; else v=no; fi', 'echo "$v"']],
  // |& 의 2>&1 은 명시적 리다이렉션 뒤에 붙는다
  ['|& 앞 명령의 stderr가 summary로 간 뒤 2>&1 → 파이프 → wc -c', [
    GET,
    '{ cat body.html >&2; } 2>>"$GITHUB_STEP_SUMMARY" |& wc -c',
    'cat body.html 2>/dev/null >&2 |& wc -c',
    '{ cat body.html >&2; } 2>/dev/null | cat',
  ]],
  ['mapfile·readarray 반복 옵션은 마지막 값(-n 0·-u 0 → 소진)', [
    GET,
    '{ mapfile -n 1 -n 0 x; cat; } < body.html',
    '{ readarray -n 1 -n 0 x; cat; } < body.html',
    '{ mapfile -u 3 -u 0 x; cat; } < body.html 3< notes.txt',
    '{ readarray -u 3 -u 0 x; cat; } < body.html 3< notes.txt',
  ]],
  ['값 받는 옵션의 값은 파일이 아님(hexdump -n·dd of=/dev/null)', [
    'curl -s -o 16 "$u"',
    'hexdump -n 16 notes.txt',
    GET,
    'dd if=body.html of=/dev/null',
    'dd if=body.html of=copy.bin status=none',
    'sort -o sorted.txt body.html',
  ]],
  ['함수가 받은 인자를 출력하지 않음', [GET, 'show() { echo "$#"; }', 'show "$(cat body.html)"', 'f() { shift; cat "$1"; }', 'f body.html notes.txt']],
  ['분기마다 다른 파일 이름이 모두 본문 파일이 아님', [
    'if a; then f=notes.txt; else f=other.txt; fi',
    GET,
    'cat "$f"',
    'if a; then d=/dev/null; else d=/dev/null; fi',
    'cat body.html > "$d"',
  ]],
  ['예시·값이 따로 떨어진 출력은 옛 문구가 아님', ['echo 예시', 'echo 값', 'echo "예시값"', "printf '%s\\n' 예시 값"]],
  // 입력 소진: 끝까지 읽는 것이 확실하면 뒤 cat에 남는 것이 없다(명시적 - 도 표준 입력)
  ['grep·sed·awk·wc·md5sum이 표준 입력을 끝까지 읽음', [
    GET,
    '{ grep ok >/dev/null; cat; } <body.html',
    '{ grep -c ok; cat; } < body.html',
    '{ grep -e ok - >/dev/null; cat; } < body.html',
    '{ sed -n p >/dev/null; cat; } < body.html',
    "{ sed 's/q/Q/;y/q/Q/' >/dev/null; cat; } < body.html",
    "{ sed -n '/quit/p' >/dev/null; cat; } < body.html",
    "{ awk '{n++} END {print n}' >/dev/null; cat; } < body.html",
    '{ wc -c -; cat; } < body.html',
    '{ wc -c notes.txt -; cat; } < body.html',
    '{ wc -l - notes.txt; cat; } < body.html',
    '{ md5sum -; cat; } < body.html',
  ]],
  ['한 갈래에서만 설정한 파일 이름이 본문 파일이 아님', [
    GET,
    'if test "$x"; then f=notes.txt; fi',
    'cat "$f"',
    'test "$x" && g=notes.txt',
    'head "$g"',
    'case "$m" in a) h=notes.txt ;; esac',
    'cat < "$h"',
  ]],
  ['한 갈래에서만 설정한 저장 경로가 다른 파일', ['test "$x" && o=x.html', 'curl -s -o "$o" "$u"', 'cat notes.txt']],
  ['분기 어느 쪽도 옛 문구가 아님', ['if test "$x"; then m=ok; else m=fine; fi', 'echo "$m"', 'if a; then n=예시; fi', 'echo "$n"', 'printf "%s\\n" "$m"']],
  ['함수 호출 뒤 위치 인자 복원(본문 파일이 아님)', [
    GET,
    'f() { :; }',
    'g() { f body.html; cat "$1"; }',
    'g notes.txt',
    'cat "$1"',
  ]],
];

for (const [name, lines] of PASS) {
  test(`통과: ${name}`, () => {
    assert.deepEqual(check(...lines), []);
  });
}

test('통과 ⑨: 빈 객체는 빈 배열', () => {
  assert.deepEqual(publicLogProblems({}), []);
});

// ---------- 실패 쪽(양성) ----------
const FAIL = [
  ['① curl -s -o 뒤 head -c 800', [GET, 'head -c 800 body.html'], [body(2)]],
  ['② 같은 파일을 cat으로 출력', [GET, 'cat body.html'], [body(2)]],
  ['⑦ 옛 빈 데이터 문구', ['echo "DATABASE_URL 없음 — 예시 값으로 표시"'], [old(1)]],
  ['⑩ --output 뒤 head', ['curl -s --output body.html "$u"', 'head body.html'], [body(2)]],
  ['⑩ --output= 뒤 head', ['curl -s --output=body.html "$u"', 'head body.html'], [body(2)]],
  ['⑪ 따옴표 파일 이름', ['curl -s -o "body.html" "$u"', 'head "body.html"', "cat 'body.html'"], [body(2), body(3)]],
  ['⑫ echo "$(cat body.html)"', [GET, 'echo "$(cat body.html)"'], [body(2)]],
  ['⑬ tail로 출력', [GET, 'tail -n 20 body.html'], [body(2)]],
  ['⑬ sed로 출력', [GET, "sed 's/<[^>]*>/ /g' body.html"], [body(2)]],
  ['⑬ less로 출력', [GET, 'less body.html'], [body(2)]],
  ['⑬ tee로 출력', [GET, 'tee copy.txt < body.html'], [body(2)]],
  ['⑭ deploy-cf와 같은 복합 구조', [
    'fail=0',
    'for p in / /trend; do',
    `  code=$(curl -s -o body.html -w '%{http_code}' --max-time 30 "$base$p")`,
    '  echo "$code $p"',
    `  if [ "$code" != "200" ]; then fail=1; echo "--- $p 응답 앞부분"; head -c 800 body.html | sed 's/<[^>]*>/ /g' | tr -s ' \\n' ' '; echo; fi`,
    'done',
    'exit $fail',
  ], [body(5)]],
  ['⑮ 줄 연속으로 curl과 -o가 두 줄', ['curl -s \\', '  -o body.html "$u"', 'head body.html'], [body(3)]],
  ['curl이 한 줄 if 안', ['if true; then curl -s -o body.html "$u"; fi', 'cat body.html'], [body(2)]],
  ['curl이 for/do 안', ['for u in a b; do curl -s -o body.html "$u"; done', 'cat body.html'], [body(2)]],
  ['curl이 파이프 앞뒤', ['echo x | curl -s -o body.html -d @- "$u" | cat', 'cat body.html'], [body(2)]],
  ['curl이 명령 치환 안', ['n=$(curl -s -o body.html "$u" | wc -c)', 'cat body.html'], [body(2)]],
  ['curl -so 묶음 옵션', ['curl -so body.html "$u"', 'cat body.html'], [body(2)]],
  ['옵션값과 같은 이름이라도 입력 파일이면 잡음', ['curl -s -o 5 "$u"', 'head -n 5 5'], [body(2, '5')]],
  ['sed 스크립트 뒤 입력 파일이면 잡음', ['curl -s -o p "$u"', 'sed -n p p'], [body(2, 'p')]],
  ['Actions 식이 같은 경로', ['curl -s -o "${{ runner.temp }}/body" "$u"', 'head -c 100 "${{ runner.temp }}/body"'], [body(2, '${{ runner.temp }}/body')]],
  ['then 뒤 줄 연속 명령은 시작 줄로', [GET, 'if [ -s body.html ]; then \\', '  head body.html; fi'], [body(2)]],
  ['&& 뒤 줄 연속 명령은 시작 줄로', [GET, 'true && \\', '  cat body.html'], [body(2)]],
  ['그룹 본문 공개', [GET, '{ cat body.html; }'], [body(2)]],
  ['서브셸 출력을 head가 받아 공개', [GET, '( cat body.html; echo ) | head -n 3'], [body(2)]],
  ['그룹 안 summary 쓰기', [GET, '{ cat body.html >> "$GITHUB_STEP_SUMMARY"; } > /dev/null'], [body(2)]],
  ['그룹 안 stderr는 파이프와 무관하게 공개', [GET, '{ echo; cat body.html >&2; } | wc -c'], [body(2)]],
  ['mapfile -n 1 뒤 cat이 나머지 출력', [GET, '{ mapfile -n 1 first; cat; } < body.html'], [body(2)]],
  ['readarray -u 3이면 표준 입력이 남음', [GET, '{ readarray -u 3 notes; cat; } < body.html 3< notes.txt'], [body(2)]],
  ['mapfile 배열을 echo', [GET, 'mapfile -t lines < body.html', 'echo "${lines[0]}"'], [body(3)]],
  ['read -r 뒤 REPLY 출력', [GET, '{ read -r; echo "$REPLY"; } < body.html'], [body(2)]],
  ['read 뒤 REPLY를 printf', [GET, `{ read; printf '%s\\n' "$REPLY"; } < body.html`], [body(2)]],
  ['read -r 한 줄 뒤 cat이 나머지 출력', [GET, '{ read -r first; cat; } < body.html'], [body(2)]],
  ['while read 줄 출력', [GET, 'while read -r l; do', '  echo "$l"', 'done < body.html'], [body(3)]],
  ['FD 3을 summary로 두고 바깥은 버림', [GET, '{ cat body.html >&3; } 3>>"$GITHUB_STEP_SUMMARY" > /dev/null'], [body(2)]],
  ['FD 3을 summary로 두고 바깥은 wc -c', [GET, '{ cat body.html >&3; } 3>>"$GITHUB_STEP_SUMMARY" | wc -c'], [body(2)]],
  ['FD 4를 stderr로 복제하고 바깥은 버림', [GET, '{ cat body.html >&4; } 4>&2 > /dev/null'], [body(2)]],
  ['FD 4를 stderr로 복제하고 바깥은 wc -c', [GET, '{ cat body.html >&4; } 4>&2 | wc -c'], [body(2)]],
  ['FD 4를 버리기 전 stdout으로 복제', [GET, '{ cat body.html >&4; } 4>&1 > /dev/null'], [body(2)]],
  ['tmp//body로 저장하고 tmp/body 출력', ['curl -s -o tmp//body "$u"', 'cat tmp/body'], [body(2, 'tmp/body')]],
  ['tmp/body로 저장하고 tmp/./body 출력', ['curl -s -o tmp/body "$u"', 'cat tmp/./body'], [body(2, 'tmp/body')]],
  ['./tmp/./body로 저장하고 tmp//body 출력', ['curl -s -o ./tmp/./body "$u"', 'cat tmp//body'], [body(2, 'tmp/body')]],
  ['복사본 출력', [GET, 'cp body.html copy.html', 'cat copy.html'], [body(3)]],
  // 분기: 한 경로라도 본문을 담으면 뒤 출력이 위반(뒤 분기가 앞 분기의 오염을 지우지 않음)
  ['if/else 한쪽에서만 본문을 담은 변수', [GET, 'if true; then v=$(cat body.html); else v=ok; fi', 'echo "$v"'], [body(3)]],
  ['elif 가운데 분기에서 담은 변수', [GET, 'if a; then v=ok; elif b; then v=$(head body.html); else v=no; fi', 'echo "$v"'], [body(3)]],
  ['case 한 갈래에서 담은 변수', [GET, 'case "$m" in a) v=$(cat body.html) ;; *) v=ok ;; esac', 'echo "$v"'], [body(3)]],
  ['&&·|| 뒤 덮어쓰기는 일어나지 않을 수 있음', [GET, 'v=$(cat body.html)', '[ -n "$x" ] && v=ok', 'w=$(cat body.html)', 'true || w=ok', 'echo "$v $w"'], [body(6)]],
  ['while·for 몸통의 덮어쓰기는 한 번도 안 돌 수 있음', [GET, 'v=$(cat body.html)', 'while false; do v=ok; done', 'w=$(cat body.html)', 'for x in $list; do w=ok; done', 'echo "$v"', 'echo "$w"'], [body(6), body(7)]],
  ['until 몸통의 덮어쓰기도 안 돌 수 있음', [GET, 'v=$(cat body.html)', 'until true; do v=ok; done', 'echo "$v"'], [body(4)]],
  ['sort -o 로 쓴 파일을 출력', [GET, 'sort -o sorted.txt body.html', 'cat sorted.txt'], [body(3)]],
  ['for 낱말마다 따로 대입', [GET, 'for f in notes.txt body.html; do cat "$f"; done'], [body(2)]],
  // 분기별 표준 입력: 한 경로라도 남기면 뒤 cat이 본문을 출력
  ['if/else 한쪽만 표준 입력을 소진', [GET, '{ if [ "$debug" = no ]; then wc -c; else cat; fi; } < body.html'], [body(2)]],
  ['then만 소진하고 else가 없으면 뒤 cat', [GET, '{ if [ "$d" = no ]; then mapfile x; fi; cat; } < body.html'], [body(2)]],
  ['false && mapfile 뒤 cat', [GET, '{ false && mapfile x; cat; } < body.html'], [body(2)]],
  ['|| readarray 뒤 cat', [GET, '{ [ -n "$q" ] || readarray x; cat; } < body.html'], [body(2)]],
  ['case 갈래 하나만 소진하고 기본 갈래 없음', [GET, '{ case "$m" in a) mapfile x ;; esac; cat; } < body.html'], [body(2)]],
  ['while 몸통에서만 소진', [GET, '{ while false; do mapfile x; done; cat; } < body.html'], [body(2)]],
  // 함수 인자
  ['함수에 본문을 인자로 넘겨 echo "$1"', [GET, 'dump() { echo "$1"; }', 'dump "$(cat body.html)"'], [body(2)]],
  ['함수 안 "$@"·$*·${2}', [GET, 'a() { echo "$@"; }', 'b() { printf "%s" $*; }', 'c() { echo "${2}"; }', 'x=$(cat body.html)', 'a "$x"', 'b "$x"', 'c ok "$x"'], [body(2), body(3), body(4)]],
  ['함수에 파일 이름을 넘겨 cat "$1"', [GET, 'show() { cat "$1"; }', 'show body.html'], [body(2)]],
  ['함수 안 shift 뒤 $1', [GET, 'f() { shift; cat "$1"; }', 'f notes.txt body.html'], [body(2)]],
  ['함수 안 "$@"로 파일 넘기기', [GET, 'g() { head "$@"; }', 'g -c 100 body.html'], [body(2)]],
  ['변수에 담은 파일 이름', [GET, 'f=body.html', 'cat "$f"', 'd=.', 'head "$d/body.html"'], [body(3), body(5)]],
  ['분기마다 다른 파일 이름: 한 갈래라도 본문 파일이면 잡음', [GET, 'if a; then f=body.html; else f=notes.txt; fi', 'cat "$f"', 'case "$m" in x) g=notes.txt ;; *) g=./body.html ;; esac', 'head < "$g"'], [body(3), body(5)]],
  ['분기마다 다른 저장 경로: 어느 쪽이든 받은 파일', ['if a; then o=body.html; else o=x.html; fi', 'curl -s -o "$o" "$u"', 'cat x.html', 'p=y; [ -n "$k" ] && p=z', 'curl -s --output="$p.html" "$u"', 'cat z.html'], [body(3, 'x.html'), body(6, 'z.html')]],
  ['분기마다 다른 출력 대상: 한 갈래라도 summary면 잡음', [GET, 'case "$m" in a) d=/dev/null ;; *) d="$GITHUB_STEP_SUMMARY" ;; esac', 'cat body.html > "$d"', 'if a; then e=/dev/null; else e=/dev/stderr; fi', 'tee "$e" < body.html > /dev/null'], [body(3), body(5)]],
  // 옛 문구: 인자 사이 공백까지 합쳐 본다
  ['echo 따옴표 없는 옛 문구', ['echo 예시 값으로 표시'], [old(1)]],
  ['echo 낱말이 나뉜 옛 문구', ['echo "예시" "값"', "echo -n '예시' 값"], [old(1), old(2)]],
  ['변수에 담은 옛 문구', ['msg="예시 값으로 표시"', 'echo "$msg"'], [old(2)]],
  ['printf 서식으로 만든 옛 문구', ["printf '%s %s\\n' 예시 값", 'printf "예시 값\\n"', 'printf -v m "%s 값" 예시', 'echo "$m"'], [old(1), old(2), old(4)]],
  // |& 는 명시적 리다이렉션 뒤 2>&1
  ['|& 앞 2>/dev/null은 뒤 2>&1로 덮여 파이프로', [GET, '{ cat body.html >&2; } 2>/dev/null |& cat'], [body(2)]],
  ['|& 앞 1>&2 뒤 2>/dev/null: stdout은 이미 로그', [GET, 'cat body.html 1>&2 2>/dev/null |& wc -c'], [body(2)]],
  // 반복 옵션은 마지막 값
  ['mapfile -n 0 -n 1이면 나머지가 남음', [GET, '{ mapfile -n 0 -n 1 x; cat; } < body.html'], [body(2)]],
  ['readarray -n 0 -n 1이면 나머지가 남음', [GET, '{ readarray -n 0 -n 1 x; cat; } < body.html'], [body(2)]],
  ['mapfile -u 0 -u 3이면 표준 입력이 남음', [GET, '{ mapfile -u 0 -u 3 x; cat; } < body.html 3< notes.txt'], [body(2)]],
  // 값 없는 옵션 뒤 파일
  ['hexdump -C 뒤 파일', [GET, 'hexdump -C body.html', 'hexdump -Cv body.html'], [body(2), body(3)]],
  ['column -t·od -c·dd if=', [GET, 'column -t body.html', 'od -An -c body.html', 'dd if=body.html', 'dd if=body.html of=/dev/stderr'], [body(2), body(3), body(4), body(5)]],
  // 한 갈래에서만 설정한 파일 이름: 실행될 수 있는 갈래의 후보를 남긴다
  ['then 한 갈래에서만 파일 이름 설정', [GET, 'if test "$x"; then f=body.html; fi', 'cat "$f"'], [body(3)]],
  ['&& 로만 파일 이름 설정', [GET, 'test "$x" && f=body.html', 'head "$f"'], [body(3)]],
  ['|| 로만 파일 이름 설정', [GET, 'test "$x" || f=./body.html', 'cat < "$f"'], [body(3)]],
  ['기본 갈래 없는 case에서만 파일 이름 설정', [GET, 'case "$m" in a) f=body.html ;; esac', 'tail "$f"'], [body(3)]],
  ['미리 아는 값이 있고 한 갈래에서만 바꿈', [GET, 'f=notes.txt', 'if a; then f=body.html; fi', 'cat "$f"', 'g=body.html', 'test "$x" && g=notes.txt', 'cat "$g"'], [body(4), body(7)]],
  ['조건부 저장 경로 뒤 같은 파일 출력', ['test "$x" && o=body.html', 'curl -s -o "$o" "$u"', 'head body.html', 'if a; then p=x.html; fi', 'curl -s --output "$p" "$u"', 'cat x.html'], [body(3), body(6, 'x.html')]],
  // 조기 종료할 수 있는 명령은 입력을 다 읽었다고 보지 않는다
  ['grep -m·--max-count·-q·-l 뒤 cat이 나머지 출력', [
    GET,
    '{ grep -m 1 ok >/dev/null; cat; } <body.html',
    '{ grep -m1 ok >/dev/null; cat; } <body.html',
    '{ grep --max-count=1 ok >/dev/null; cat; } <body.html',
    '{ grep --max-count 1 ok >/dev/null; cat; } <body.html',
    '{ grep -q ok; cat; } <body.html',
    '{ grep -l ok; cat; } <body.html',
    '{ grep -m 1 ok - >/dev/null; cat; } <body.html',
    '{ egrep -qm1 ok; cat; } <body.html',
  ], [body(2), body(3), body(4), body(5), body(6), body(7), body(8), body(9)]],
  ['sed q·Q 뒤 cat이 나머지 출력', [
    GET,
    "{ sed 1q >/dev/null; cat; } < body.html",
    "{ sed -n '3Q' >/dev/null; cat; } < body.html",
    "{ sed -e p -e '/x/q' >/dev/null; cat; } < body.html",
    "{ sed -n '1{p;q}' >/dev/null; cat; } < body.html",
    "{ sed 's/a/b/;2q' - >/dev/null; cat; } < body.html",
    '{ sed -f prog.sed >/dev/null; cat; } < body.html',
  ], [body(2), body(3), body(4), body(5), body(6), body(7)]],
  ['awk exit·jq -n 뒤 cat이 나머지 출력', [
    GET,
    "{ awk 'NR==1{exit}' >/dev/null; cat; } < body.html",
    "{ jq -n 'input' >/dev/null; cat; } < body.html",
  ], [body(2), body(3)]],
  ['wc가 다른 파일만 읽으면 뒤 cat이 출력', [GET, '{ wc -c notes.txt; cat; } < body.html', '{ md5sum notes.txt; cat; } < body.html'], [body(2), body(3)]],
  // 옛 문구: 갈래 순서와 무관하게 어느 후보든 출력될 수 있으면 잡음
  ['분기 어느 쪽이든 옛 문구면 echo 잡음(순서 무관)', [
    'if test "$x"; then msg=ok; else msg="예시 값"; fi',
    'echo "$msg"',
    'if test "$x"; then msg2="예시 값"; else msg2=ok; fi',
    'echo "$msg2"',
    '[ -n "$y" ] && m3=예시',
    'echo "$m3 값"',
    'case "$k" in a) m4=no ;; b) m4="예시" ;; esac',
    'echo "$m4" 값',
  ], [old(2), old(4), old(6), old(8)]],
  ['분기 후보로 만든 printf·printf -v 옛 문구', [
    'if test "$x"; then msg=ok; else msg="예시 값"; fi',
    'printf "%s\\n" "$msg"',
    'printf -v z "[%s]" "$msg"',
    'echo "$z"',
    'if a; then w=x; else w=예시; fi',
    'printf "%s 값\\n" "$w"',
  ], [old(2), old(4), old(6)]],
  // 함수: 중첩 호출과 호출 뒤 위치 인자 복원
  ['중첩 함수에 파일 이름 전달', [GET, 'inner() { cat "$1"; }', 'outer() { inner "$1"; }', 'outer body.html'], [body(2)]],
  ['중첩 함수에 본문 전달', [GET, 'p() { echo "$1"; }', 'q() { p "$2"; }', 'q ok "$(cat body.html)"'], [body(2)]],
  ['반복 몸통에서만 파일 이름 설정', [GET, 'while read -r l; do f=body.html; done < notes.txt', 'cat "$f"', 'for x in $list; do g=body.html; done', 'head "$g"'], [body(3), body(5)]],
  ['값 일부를 몰라도 옛 문구가 들어간 변수·printf -v', [
    'msg="$(date) 예시 값"',
    'echo "$msg"',
    'printf -v z "%s 예시 값" "$(date)"',
    'echo "$z"',
    'a="예시"; a+=" 값"',
    'echo "$a"',
  ], [old(2), old(4), old(6)]],
  ['cmp는 처음 다른 곳에서 멈출 수 있어 뒤 cat이 출력', [GET, '{ cmp - notes.txt; cat; } < body.html', '{ sha256sum; cat; } < body.html'], [body(2)]],
  ['다른 함수 호출 뒤 바깥 함수의 $1이 복원됨',[GET, 'f() { :; }', 'g() { f notes.txt; cat "$1"; }', 'g body.html'], [body(3)]],
];

for (const [name, lines, want] of FAIL) {
  test(`실패: ${name}`, () => {
    assert.deepEqual(check(...lines), want);
  });
}

// ---------- YAML 모양 ----------
test('jobs: # 주석·steps: # 주석 아래도 계속 찾는다', () => {
  assert.deepEqual(yml(
    'name: t',
    'on: push',
    'jobs: # test',
    '  smoke:',
    '    runs-on: ubuntu-latest',
    '    steps: # smoke',
    '      - name: a',
    '        run: |',
    `          ${GET}`,
    '          head body.html',
  ), [raw(10)]);
});

test('따옴표 키 "run"·\'run\'도 원래 줄 번호로', () => {
  assert.deepEqual(yml(
    'jobs:',
    '  t:',
    '    steps:',
    '      - "run": |',
    `          ${GET}`,
    "      - 'run': head body.html",
  ), [raw(6)]);
});

test('인라인 매핑 - {name: …, run: …}의 run도 잡는다', () => {
  assert.deepEqual(yml(
    'jobs:',
    '  t:',
    '    steps:',
    '      - {name: a, run: curl -s -o body.html x}',
    '      - {name: b, run: head body.html}',
    '      - {"name": c, "run": "cat body.html"}',
  ), [raw(5), raw(6)]);
});

test('{run: 다음 줄에 값이 시작하면 값 시작 줄로 보고', () => {
  assert.deepEqual(yml(
    'on: push',
    'jobs:',
    '  t:',
    '    steps:',
    '      - {run:   ',
    '          head body.html}',
    `      - run: ${GET}`,
  ), [raw(6)]);
});

test('run: &smoke | 앵커 뒤 본문도 검사하고 별칭은 두 번 세지 않는다', () => {
  assert.deepEqual(yml(
    'jobs:',
    '  a:',
    '    steps:',
    '      - run: &smoke |',
    `          ${GET}`,
    '          head -c 800 body.html',
    '  b:',
    '    steps:',
    '      - run: *smoke',
  ), [raw(6)]);
});

test('접힌 블록(>)은 한 줄로 합쳐 시작 줄로 보고', () => {
  assert.deepEqual(yml(
    'jobs:',
    '  t:',
    '    steps:',
    '      - run: >',
    `          ${GET} &&`,
    '          head body.html',
  ), [raw(5)]);
});

test('다른 스텝에서 먼저 출력하고 뒤 스텝에서 저장해도 잡는다', () => {
  assert.deepEqual(yml(
    'jobs:',
    '  t:',
    '    steps:',
    '      - run: cat body.html',
    `      - run: ${GET}`,
  ), [raw(4)]);
});

test('if: 조건의 .run 낱말이나 다른 키 블록은 셸로 보지 않는다', () => {
  assert.deepEqual(yml(
    'jobs:',
    '  t:',
    '    steps:',
    `      - run: ${GET}`,
    "      - if: steps.has.outputs.run == 'true'",
    '        with:',
    '          script: |',
    '            cat body.html',
    '            echo "예시 값"',
  ), []);
});

// ---------- 실제 워크플로 ----------
const WF_DIR = '.github/workflows';
const realWorkflows = () =>
  Object.fromEntries(
    readdirSync(WF_DIR)
      .filter((f) => /\.ya?ml$/.test(f))
      .sort()
      .map((f) => [f, readFileSync(`${WF_DIR}/${f}`, 'utf8')]),
  );

test('실제 .github/workflows 결과가 PENDING_PM_PR과 정확히 같다', () => {
  assert.deepEqual(publicLogProblems(realWorkflows()), PENDING_PM_PR);
});

test('ORCH_MANUAL 공개 로그 규칙 절이 이 검사와 고칠 예정 목록을 가리킨다', () => {
  const manual = readFileSync('docs/ORCH_MANUAL.md', 'utf8');
  const start = manual.indexOf('## 공개 로그 규칙');
  assert.ok(start >= 0);
  const rest = manual.slice(start + 3);
  const sec = rest.slice(0, rest.indexOf('\n## ') < 0 ? undefined : rest.indexOf('\n## '));
  assert.ok(sec.includes('tests/public-log.test.mjs'));
  assert.ok(sec.includes('PENDING_PM_PR'));
  assert.ok(sec.includes('codex-login'));
});
