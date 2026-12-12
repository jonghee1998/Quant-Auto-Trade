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
// 3) echo/printf 인자에 '예시 값'이 있으면 옛 빈 데이터 문구로 보고한다.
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

  list(stops) {
    const items = [];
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
      if (pl) items.push(pl);
      this.blanks();
      if (this.at('&&') || this.at('||')) {
        this.p += 2;
        this.skipNl();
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
      const parts = [this.list(S('then'))];
      for (;;) {
        const k2 = this.kw();
        if (k2 === 'then' || k2 === 'else') {
          this.p += k2.length;
          parts.push(this.list(S('elif', 'else', 'fi')));
        } else if (k2 === 'elif') {
          this.p += 4;
          parts.push(this.list(S('then')));
        } else {
          if (k2 === 'fi') this.p += 2;
          break;
        }
      }
      node = { type: 'group', body: parts };
    } else if (k === 'while' || k === 'until') {
      this.p += k.length;
      const cond = this.list(S('do'));
      if (this.kw() === 'do') this.p += 2;
      const body = this.list(S('done'));
      if (this.kw() === 'done') this.p += 4;
      node = { type: 'group', body: [cond, body], loop: true };
    } else if (k === 'for' || k === 'select') {
      this.p += k.length;
      this.blanks();
      let name = '';
      const words = [];
      if (this.at('((')) this.skipArith();
      else name = litText(this.word());
      this.sep();
      if (this.kw() === 'in') {
        this.p += 2;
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
          this.word();
          if (this.p === st) this.p++;
        }
        arms.push(this.list(S(';;', 'esac')));
        if (this.at(';;&')) this.p += 3;
        else if (this.at(';;') || this.at(';&')) this.p += 2;
      }
      node = { type: 'group', body: arms, word };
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
const inStream = (taints) => ({ k: 'in', st: { taints, used: false } });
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
    if (x.startsWith('--')) {
      const eq = x.indexOf('=');
      const n = eq < 0 ? x : x.slice(0, eq);
      if (eq >= 0) o.push({ n, v: x.slice(eq + 1) });
      else {
        const cnt = long[n] ?? 0;
        o.push({ n, v: ws[i]?.text });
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
        if (v === '') v = ws[i++]?.text;
        o.push({ n: `-${ch}`, v });
        break;
      }
      o.push({ n: `-${ch}` });
    }
  }
  return { o, pos };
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
  base64: ['w', { '--wrap': 1 }], xxd: ['cglosn'], od: ['AjNStw'], hexdump: ['enfsC'], strings: ['nte'], fold: ['w', { '--width': 1 }],
  fmt: ['wpg'], column: ['cstoNRHW'], iconv: ['ft'], cut: ['bcdf', { '--delimiter': 1, '--fields': 1, '--bytes': 1, '--characters': 1 }],
  sort: ['kotST', { '--key': 1, '--output': 1, '--field-separator': 1 }], uniq: ['fsw'], paste: ['d'], expand: ['t'], unexpand: ['t'],
  pr: ['hlwoN'], dd: [''],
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
    this.vars = new Map();
    this.funcs = new Map();
    this.procOut = new Map();
    this.nproc = 0;
    this.depth = 0;
  }
  start(ast) {
    this.list(ast, new Map([[0, inStream([])], [1, LOG], [2, LOG]]));
  }
  fileTaint(text) {
    const p = canon(text);
    return this.files.has(p) ? [{ file: this.files.get(p), line: null }] : [];
  }
  val(parts, t) {
    let text = '';
    const taints = [];
    for (const x of parts) {
      if (x.t === 'lit') text += x.v;
      else if (x.t === 'dq') {
        const v = this.val(x.parts, t);
        text += v.text;
        taints.push(...v.taints);
      } else if (x.t === 'var') {
        const r = x.rest ? this.val(x.rest, t) : { text: '', taints: [] };
        text += `\${${x.len ? '#' : ''}${x.name}${r.text}}`;
        taints.push(...r.taints);
        if (!x.len) taints.push(...(this.vars.get(x.name) ?? []));
      } else if (x.t === 'cmd') {
        taints.push(...fresh(this.capture(x.body, t)));
        text += '$(…)';
      } else if (x.t === 'arith') text += '$((…))';
      else if (x.t === 'expr') text += this.exprs.get(x.v) ?? '';
      else if (x.t === 'proc') {
        const path = `/dev/fd/p${this.idx}_${++this.nproc}`;
        if (x.dir === '<') {
          const buf = this.capture(x.body, t);
          if (buf.length && !this.files.has(path)) this.files.set(path, buf[0].file);
        } else this.procOut.set(path, { body: x.body, t });
        text += path;
      } else if (x.t === 'arr') {
        for (const w of x.words) {
          const v = this.val(w.parts, t);
          text += `${v.text} `;
          taints.push(...v.taints);
        }
      }
    }
    return { text, taints };
  }
  capture(body, t) {
    const buf = [];
    const g = new Map(t);
    g.set(1, { k: 'cap', buf });
    this.list(body, g);
    return buf;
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
    if (!d || d.k !== 'in' || d.st.used) return [];
    const out = d.st.taints.slice();
    if (all) d.st.used = true;
    return out;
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
          g.set(r.fd ?? 1, this.outDest(x, g));
          break;
        case '&>':
        case '&>>': {
          const d = this.outDest(x, g);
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
            const d = this.outDest(x, g);
            g.set(1, d);
            g.set(2, d);
          } else g.set(fd, r.op === '<&' ? inStream(this.fileTaint(x)) : this.outDest(x, g));
          break;
        }
        case '<':
        case '<>':
          g.set(r.fd ?? 0, canon(x) === '/dev/stdin' ? g.get(0) : inStream(this.fileTaint(x)));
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
    for (const pl of items) this.pipe(pl, ref);
  }
  pipe(pl, ref) {
    let prev = null;
    const n = pl.cmds.length;
    for (let i = 0; i < n; i++) {
      const t = new Map(ref.t);
      if (prev) t.set(0, { k: 'in', st: prev });
      let st = null;
      if (i < n - 1) {
        st = { taints: [], used: false };
        const d = { k: 'pipe', st };
        t.set(1, d);
        if (pl.amp[i]) t.set(2, d);
      }
      this.cmd(pl.cmds[i], t, n === 1 ? ref : null);
      prev = st;
    }
  }
  cmd(node, t, ref) {
    if (node.type === 'noop') return;
    if (node.type === 'func') {
      this.funcs.set(node.name, node.body);
      return;
    }
    if (node.type === 'simple') {
      this.simple(node, t, ref);
      return;
    }
    const g = this.redirect(t, node.redirs);
    if (node.type === 'for') {
      const ws = node.words.map((w) => this.val(w.parts, g));
      this.vars.set(node.name, fresh(ws.flatMap((w) => w.taints)));
      for (let k = 0; k < 2; k++) this.list(node.body, g);
      return;
    }
    if (node.word) this.val(node.word.parts, g);
    for (let k = 0; k < (node.loop ? 2 : 1); k++) for (const l of node.body) this.list(l, g);
  }
  setVar(name, taints, append) {
    this.vars.set(name, append ? [...(this.vars.get(name) ?? []), ...taints] : taints);
  }
  assign(w) {
    const m = ASSIGN_RE.exec(w.text);
    if (m) this.setVar(m[1], fresh(w.taints), m[3] === '+');
  }
  simple(node, t, ref) {
    const ws = node.words.map((w) => ({ ...this.val(w.parts, t), line: w.line }));
    let i = 0;
    while (i < ws.length && node.words[i].parts[0]?.t === 'lit' && ASSIGN_RE.test(node.words[i].parts[0].v)) i++;
    for (const a of ws.slice(0, i)) this.assign(a);
    const g = this.redirect(t, node.redirs);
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
    const fileIn = (ws, all = true) => ws.flatMap((w) => (w.text === '-' ? this.readIn(t, 0, all) : this.fileTaint(w.text)));
    if (name === 'echo' || name === 'printf') {
      if (rest.some((w) => w.text.includes('예시 값'))) this.report(line, null);
      if (name === 'printf') {
        const r = opts(rest, 'v');
        const v = r.o.find((x) => x.n === '-v');
        const taints = r.pos.flatMap((w) => w.taints);
        if (v) this.setVar(v.v, fresh(taints));
        else out(taints);
        return;
      }
      out(rest.flatMap((w) => w.taints));
      return;
    }
    const fn = this.funcs.get(name);
    if (fn) {
      if (this.depth < 8) {
        this.depth++;
        this.cmd(fn, t, null);
        this.depth--;
      }
      return;
    }
    if (name === 'curl') {
      const r = opts(rest, 'oHdXuAemxTFbcrYyzEKCDUQtPw', CURL_LONG);
      const dir = r.o.find((x) => x.n === '--output-dir')?.v;
      for (const x of r.o) {
        if ((x.n !== '-o' && x.n !== '--output') || x.v == null) continue;
        let p = canon(x.v);
        if (p === '/dev/null' || p === '-' || p === '.') continue;
        if (dir && !p.startsWith('/')) p = canon(`${dir}/${p}`);
        if (!this.files.has(p)) this.files.set(p, p);
      }
      return;
    }
    if (name === 'read') {
      const r = opts(rest, 'adinNptu');
      const u = r.o.find((x) => x.n === '-u');
      const taints = fresh(this.readIn(t, u ? Number(u.v) : 0, false));
      const names = r.pos.map((w) => w.text);
      const arr = r.o.find((x) => x.n === '-a');
      if (arr) names.push(arr.v);
      if (!names.length) names.push('REPLY');
      for (const n of names) this.setVar(n, taints);
      return;
    }
    if (name === 'mapfile') {
      const r = opts(rest, 'dnOsuCc');
      const u = r.o.find((x) => x.n === '-u');
      const n = r.o.find((x) => x.n === '-n');
      // -n 0 이나 없음 → 끝까지 읽어 소진, 양수(또는 알 수 없는 값) → 나머지가 남는다
      const all = !n || n.v === '0';
      this.setVar(r.pos[0]?.text ?? 'MAPFILE', fresh(this.readIn(t, u ? Number(u.v) : 0, all)));
      return;
    }
    if (DECL.has(name)) {
      for (const w of rest) this.assign(w);
      return;
    }
    if (name === 'cp' || name === 'mv' || name === 'install') {
      const r = opts(rest, 'tS', { '--target-directory': 1 });
      if (r.pos.length >= 2) {
        const dst = canon(r.pos.at(-1).text);
        for (const s of r.pos.slice(0, -1)) {
          const o = this.files.get(canon(s.text));
          if (o && !this.files.has(dst)) this.files.set(dst, o);
        }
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
      for (const w of r.pos) this.emit(this.outDest(w.text, t), taints, line);
      return;
    }
    if (SCRIPTED[name]) {
      const [short, long, scriptOpts] = SCRIPTED[name];
      const r = opts(rest, short, long);
      const files = r.o.some((x) => scriptOpts.includes(x.n)) ? r.pos : r.pos.slice(1);
      const taints = files.length ? fileIn(files) : this.readIn(t, 0, true);
      if (name === 'sed' && r.o.some((x) => x.n === '-i' || x.n === '--in-place')) return;
      if (name === 'grep' && r.o.some((x) => QUIET_GREP.has(x.n))) return;
      out(taints);
      return;
    }
    if (FILTER[name]) {
      const [short, long] = FILTER[name];
      const r = opts(rest, short, long);
      const part = name === 'head';
      out(r.pos.length ? fileIn(r.pos, !part) : this.readIn(t, 0, !part));
      return;
    }
    if (COUNT_ONLY.has(name)) {
      if (!opts(rest).pos.length) this.readIn(t, 0, true);
      return;
    }
    if (SILENT.has(name)) return;
    // 모르는 명령: 받은 본문(인자·파일·표준 입력)을 출력할 수 있다고 본다(표준 입력은 소진하지 않음).
    out([...rest.flatMap((w) => w.taints), ...rest.flatMap((w) => this.fileTaint(w.text)), ...this.readIn(t, 0, false)]);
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
