// 종목 상세 '최근 공시' 카드(app/stock/[code]/page.tsx) 원문 검사. DB·인터넷 없음.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const read = (p) => readFileSync(fileURLToPath(new URL(p, import.meta.url)), 'utf8');
const page = read('../app/stock/[code]/page.tsx');
const css = read('../app/globals.css');

/** 식 원문 s에서 따옴표 문자열과 템플릿의 ${...} 바깥 글자에 든 리터럴 토큰만 뽑는다. ${...} 안은 다시 식으로 본다. */
export function literalTokens(s) {
  const out = [];
  const words = (t) => out.push(...t.split(/\s+/).filter(Boolean));
  let i = 0;
  while (i < s.length) {
    const c = s[i];
    if (c === "'" || c === '"') {
      let j = i + 1;
      let buf = '';
      while (j < s.length && s[j] !== c) { if (s[j] === '\\') j++; buf += s[j]; j++; }
      if (!compared(s, i, j + 1)) words(buf);
      i = j + 1;
    } else if (c === '`') {
      let j = i + 1;
      let buf = '';
      while (j < s.length && s[j] !== '`') {
        if (s[j] === '\\') { buf += s[j + 1] ?? ''; j += 2; continue; }
        if (s[j] === '$' && s[j + 1] === '{') {
          words(buf); buf = '';
          const end = matchBrace(s, j + 1);
          out.push(...literalTokens(s.slice(j + 2, end)));
          j = end + 1;
          continue;
        }
        buf += s[j]; j++;
      }
      words(buf);
      i = j + 1;
    } else i++;
  }
  return out;
}

/** s[start..end) 문자열이 비교(===·!==·==·!=)의 피연산자인가 — 그러면 클래스 이름이 아니다. */
function compared(s, start, end) {
  return /[=!]==?\s*$/.test(s.slice(0, start)) || /^\s*[=!]==?/.test(s.slice(end));
}

/** s[open]이 '{'일 때 짝이 맞는 '}'의 위치(문자열·템플릿 안 괄호는 무시). */
function matchBrace(s, open) {
  let depth = 0;
  for (let i = open; i < s.length; i++) {
    const c = s[i];
    if (c === "'" || c === '"') { i++; while (i < s.length && s[i] !== c) { if (s[i] === '\\') i++; i++; } continue; }
    if (c === '`') {
      i++;
      while (i < s.length && s[i] !== '`') {
        if (s[i] === '\\') { i += 2; continue; }
        if (s[i] === '$' && s[i + 1] === '{') { i = matchBrace(s, i + 1) + 1; continue; }
        i++;
      }
      continue;
    }
    if (c === '{') depth++;
    else if (c === '}') { depth--; if (depth === 0) return i; }
  }
  throw new Error('짝 없는 { ' + open);
}

/** 원문의 모든 className에서 리터럴 토큰을 뽑는다. */
export function classTokens(src) {
  const out = [];
  const re = /className=("([^"]*)"|\{)/g;
  let m;
  while ((m = re.exec(src))) {
    if (m[2] !== undefined) out.push(...m[2].split(/\s+/).filter(Boolean));
    else {
      const open = m.index + m[0].length - 1;
      const end = matchBrace(src, open);
      out.push(...literalTokens(src.slice(open + 1, end)));
      re.lastIndex = end + 1;
    }
  }
  return out;
}

const esc = (t) => t.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
const defined = (t) => new RegExp(`\\.${esc(t)}(?![\\w-])`).test(css);

test('토큰 추출 규칙: 문자열·템플릿 바깥·삼항 리터럴만, 함수 호출은 건너뜀', () => {
  assert.deepEqual(classTokens('<a className="row b" />'), ['row', 'b']);
  assert.deepEqual(classTokens('<a className={tone(v)} />'), []);
  assert.deepEqual(classTokens('<a className={`b ${tone(d)}`} />'), ['b']);
  // 비교 대상 문자열(=== '높음')은 클래스가 아니므로 건너뛴다
  assert.deepEqual(classTokens("<a className={`tag ${c === '높음' ? 'ok' : c !== '낮음' ? 'warn' : ''}`} />"), ['tag', 'ok', 'warn']);
  assert.deepEqual(classTokens("<a className={`tag ${x ? 'ok' : 'warn'}`} />"), ['tag', 'ok', 'warn']);
  assert.deepEqual(classTokens("<a className={on ? 'chip up' : \"chip\"} />"), ['chip', 'up', 'chip']);
});

test('page.tsx가 lib/filings의 getFilings를 쓴다', () => {
  assert.match(page, /import \{ getFilings \} from '\.\.\/\.\.\/\.\.\/lib\/filings';/);
  assert.match(page, /getFilings\(item\.market, item\.code\)/);
});

test('세 상태 문구와 안전한 원문 링크가 있다', () => {
  for (const s of ['최근 공시', '최근 90일 공시가 없어요', '공시는 수집이 연결되면 채워져요', '전자공시(OpenDART)', '미국 SEC 공시',
    '접수일 기준이에요. 같은 날 안의 순서는 정확하지 않을 수 있어요.', '>원문</a>']) {
    assert.ok(page.includes(s), s);
  }
  assert.ok(page.includes('rel="noopener noreferrer"'));
  const link = page.slice(page.indexOf('{x.url &&'), page.indexOf('>원문</a>'));
  assert.ok(link.includes('target="_blank"') && link.includes('rel="noopener noreferrer"'), '원문 링크는 새 탭·noopener');
});

test('카드는 재무 카드 조건 안, 재무 카드 바로 아래에만 있다', () => {
  const cond = "item && item.kind === '주식' && item.market !== 'W' ? (";
  const start = page.indexOf(cond);
  assert.ok(start > 0);
  const end = page.indexOf('</>) : item && (', start);
  assert.ok(end > start, '재무 조건 분기의 끝');
  const fund = page.indexOf('재무는 다음 수집 뒤 채워져요', start);
  const card = page.indexOf('<h2>최근 공시', start);
  assert.ok(fund > start && card > fund && card < end, '재무 카드 다음, 조건 안');
  assert.equal(page.split('최근 공시').length - 1, 1, "'최근 공시' 제목은 한 곳");
  // 공시 읽기도 같은 조건(주식·W 아님)에서만
  assert.match(page, /item && item\.kind === '주식' && item\.market !== 'W' \? getFilings\(/);
});

test('기존 섹션 순서는 그대로다', () => {
  const order = ['기간 수익률', '왜 올랐나', '<h2>근거</h2>', '1년 흐름과 위험', '<h2>재무', '<h2>최근 공시', '<TermsLink />'];
  const idx = order.map((s) => page.indexOf(s));
  idx.forEach((v, i) => assert.ok(v >= 0, order[i]));
  for (let i = 1; i < idx.length; i++) assert.ok(idx[i] > idx[i - 1], `${order[i - 1]} → ${order[i]}`);
});

test('className은 globals.css에 정의된 클래스만 쓴다(토큰 10개 이상)', () => {
  const tokens = classTokens(page);
  assert.ok(tokens.length >= 10, `뽑은 토큰 ${tokens.length}개`);
  const missing = [...new Set(tokens)].filter((t) => !defined(t));
  assert.deepEqual(missing, [], `globals.css에 없는 클래스: ${missing.join(', ')}`);
});
