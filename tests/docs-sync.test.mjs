// 문서(docs/DATA_SOURCES.md·docs/PM_HANDOFF.md)의 화면 빈 데이터 설명이 실제 코드와 맞는지 대조한다.
// 코드(lib/source.ts readMarket의 세 분기, components/ui.tsx Connecting 제목)에서 이유·제목을 뽑아
// 문서에 '조건 → 이유' 대응이 그대로 적혀 있는지 본다. 파일은 읽기만 하고 고치지 않는다.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const read = (p) => readFileSync(new URL(`../${p}`, import.meta.url), 'utf8');

// 조건 이름(문서와 같은 글자). 순서: C1 if (!url) · C2 fromPayload(...) ?? · C3 catch
const CONDITIONS = ['DATABASE_URL 없음', 'daily_brief에 사용할 수 있는 요약 없음', 'DB 읽기 오류'];
const C2_NOTE = '행이 없거나 payload 형식이 잘못된 경우 모두';
const DOCS = ['docs/DATA_SOURCES.md', 'docs/PM_HANDOFF.md'];

/** // 줄 주석과 /* *\/ 주석을 지운다(문자열 안 '://'는 남긴다). */
function stripComments(src) {
  return src.replace(/\/\*[\s\S]*?\*\//g, '').replace(/(^|[^:])\/\/.*$/gm, '$1');
}

/** text[open]이 '{'일 때 짝 '}'까지의 안쪽 글자. 따옴표 문자열 안 괄호는 무시. */
function blockBody(text, open) {
  if (text[open] !== '{') throw new Error('blockBody: 여는 괄호가 아니다');
  let depth = 0;
  for (let i = open; i < text.length; i++) {
    const c = text[i];
    if (c === "'" || c === '"' || c === '`') {
      const end = text.indexOf(c, i + 1);
      if (end < 0) break;
      i = end;
      continue;
    }
    if (c === '{') depth++;
    else if (c === '}' && --depth === 0) return text.slice(open + 1, i);
  }
  throw new Error('blockBody: 닫는 괄호가 없다');
}

const SAMPLE_RET = String.raw`\{\s*\.\.\.SAMPLE\s*,\s*sampleReason\s*:\s*'([^']*)'\s*\}`;

/** 원문에서 readMarket 세 분기의 이유(C1·C2·C3 순)와 Connecting 제목을 꺼낸다. 하나라도 못 찾으면 던진다. */
function extractScreenText(sourceTs, uiTsx) {
  const src = stripComments(sourceTs);
  const ui = stripComments(uiTsx);

  const fn = /function\s+readMarket\s*\([^)]*\)[^{]*\{/.exec(src);
  if (!fn) throw new Error('lib/source.ts: readMarket을 못 찾음');
  const body = blockBody(src, fn.index + fn[0].length - 1);

  const c1 = new RegExp(String.raw`if\s*\(\s*!url\s*\)\s*return\s*` + SAMPLE_RET).exec(body);
  if (!c1) throw new Error('lib/source.ts: C1 분기(if (!url) return { ...SAMPLE, sampleReason }) 없음');
  const c2 = new RegExp(String.raw`\?\?\s*` + SAMPLE_RET).exec(body);
  if (!c2) throw new Error('lib/source.ts: C2 분기(?? { ...SAMPLE, sampleReason }) 없음');
  const cm = /\bcatch\s*(?:\([^)]*\))?\s*\{/.exec(body);
  if (!cm) throw new Error('lib/source.ts: catch 블록 없음');
  const catchBody = blockBody(body, cm.index + cm[0].length - 1);
  const c3 = new RegExp(String.raw`return\s*` + SAMPLE_RET).exec(catchBody);
  if (!c3) throw new Error('lib/source.ts: C3 분기(catch 안 return { ...SAMPLE, sampleReason }) 없음');

  const at = ui.indexOf('export function Connecting');
  if (at < 0) throw new Error('components/ui.tsx: Connecting 없음');
  const next = ui.indexOf('export function', at + 1);
  const h2 = /<h2>([^<]*)<\/h2>/.exec(ui.slice(at, next < 0 ? undefined : next));
  if (!h2) throw new Error('components/ui.tsx: Connecting <h2> 없음');

  return { reasons: [c1[1], c2[1], c3[1]], title: h2[1].trim() };
}

/** 문서마다 어긋난 점을 문구로 모은다. 빈 배열이면 맞음. */
function docProblems({ reasons, title }, docs) {
  const out = [];
  for (const [name, text] of Object.entries(docs)) {
    if (/vercel/i.test(text)) out.push(`${name}: Vercel 문구 남음`);
    if (text.includes('예시 값')) out.push(`${name}: '예시 값' 문구 남음`);
    for (let i = 0; i < CONDITIONS.length; i++) {
      const pair = `${CONDITIONS[i]} → ${reasons[i]}`;
      if (!text.includes(pair)) out.push(`${name}: 대응 없음 ${pair}`);
    }
    if (!text.includes(C2_NOTE)) out.push(`${name}: C2 설명 없음`);
    if (!text.includes(title)) out.push(`${name}: 제목 없음 ${title}`);
  }
  return out;
}

const SOURCE = read('lib/source.ts');
const UI = read('components/ui.tsx');
const docsNow = () => Object.fromEntries(DOCS.map((p) => [p, read(p)]));

test('실제 코드: readMarket 세 분기 이유와 Connecting 제목', () => {
  const t = extractScreenText(SOURCE, UI);
  assert.deepEqual(t.reasons, ['DB 미설정', '요약 없음', 'DB 연결 실패']);
  assert.equal(t.title, '데이터 연결 중');
});

test('실제 문서: 조건 → 이유 대응·C2 설명·제목이 있고 Vercel·예시 값이 없다', () => {
  assert.deepEqual(docProblems(extractScreenText(SOURCE, UI), docsNow()), []);
});

test('PM_HANDOFF: deploy-cf 수동 실행 안내', () => {
  const t = read('docs/PM_HANDOFF.md');
  assert.ok(t.includes('deploy-cf'), 'deploy-cf 없음');
  assert.ok(t.includes('수동 실행'), '수동 실행 없음');
});

// C2('행이 없거나 payload 형식이 잘못된 경우 모두')의 근거. 코드가 바뀌면 C2 설명을 다시 정해야 한다.
test('lib/payload.ts: fromPayload는 quotes 배열·summary 문자열 검사에 실패하면 null', () => {
  const src = stripComments(read('lib/payload.ts'));
  const fn = /export\s+function\s+fromPayload\s*\([^)]*\)[^{]*\{/.exec(src);
  assert.ok(fn, 'fromPayload 없음');
  const body = blockBody(src, fn.index + fn[0].length - 1);
  const guards = [...body.matchAll(/if\s*\(([^;]*?)\)\s*return\s+null\s*;/g)].map((m) => m[1]);
  assert.ok(
    guards.some((g) => g.includes('!Array.isArray(o.quotes)') && g.includes("typeof o.summary !== 'string'")),
    'fromPayload에서 Array.isArray(o.quotes)·typeof o.summary !== \'string\' 검사 뒤 return null을 못 찾음',
  );
});

// ── 실패 검증(메모리 안에서만 바꾼다) ──
const C1_LINE = "if (!url) return { ...SAMPLE, sampleReason: 'DB 미설정' };";
const problemsWith = (src = SOURCE, ui = UI, docs = docsNow()) => docProblems(extractScreenText(src, ui), docs);

test('실패 (i): C1 이유만 바뀌면 잡힌다', () => {
  assert.ok(SOURCE.includes(C1_LINE));
  const p = problemsWith(SOURCE.replace(C1_LINE, "if (!url) return { ...SAMPLE, sampleReason: '바뀐이유X' };"));
  assert.ok(p.some((x) => x.includes('대응 없음 DATABASE_URL 없음 → 바뀐이유X')), p.join('\n'));
});

test('실패 (ii): 이유를 바꾸고 옛 문구를 주석으로만 남겨도 잡힌다', () => {
  const p = problemsWith(SOURCE.replace(C1_LINE, "if (!url) return { ...SAMPLE, sampleReason: '바뀐이유X' }; // DB 미설정"));
  assert.ok(p.some((x) => x.includes('대응 없음 DATABASE_URL 없음 → 바뀐이유X')), p.join('\n'));
});

test('실패 (iii): C1·C3 이유를 맞바꾸면 대응이 틀려 잡힌다', () => {
  const swapped = SOURCE
    .replace("sampleReason: 'DB 미설정'", "sampleReason: '@@TMP@@'")
    .replace("sampleReason: 'DB 연결 실패'", "sampleReason: 'DB 미설정'")
    .replace("sampleReason: '@@TMP@@'", "sampleReason: 'DB 연결 실패'");
  assert.notEqual(swapped, SOURCE);
  assert.deepEqual(extractScreenText(swapped, UI).reasons, ['DB 연결 실패', '요약 없음', 'DB 미설정']);
  const p = problemsWith(swapped);
  assert.ok(p.some((x) => x.includes('대응 없음 DATABASE_URL 없음 → DB 연결 실패')), p.join('\n'));
  assert.ok(p.some((x) => x.includes('대응 없음 DB 읽기 오류 → DB 미설정')), p.join('\n'));
});

test('실패 (iv): Connecting 제목이 바뀌면 잡힌다', () => {
  const ui = UI.replace('<h2>데이터 연결 중</h2>', '<h2>바뀐제목X</h2>');
  assert.notEqual(ui, UI);
  const p = problemsWith(SOURCE, ui);
  assert.ok(p.some((x) => x.includes('제목 없음 바뀐제목X')), p.join('\n'));
});

test("실패 (v): 문서에 '없으면 예시 값'이 다시 들어가면 잡힌다", () => {
  const docs = docsNow();
  docs['docs/DATA_SOURCES.md'] += '\n(없으면 예시 값)\n';
  const p = problemsWith(SOURCE, UI, docs);
  assert.ok(p.includes("docs/DATA_SOURCES.md: '예시 값' 문구 남음"), p.join('\n'));
});

test('실패 (vi): 분기 하나가 없으면 extractScreenText가 던진다', () => {
  assert.throws(() => extractScreenText(SOURCE.replace(C1_LINE, ''), UI), /C1 분기/);
  assert.throws(() => extractScreenText(SOURCE.replace(/\?\?\s*\{ \.\.\.SAMPLE, sampleReason: '요약 없음' \}/, ''), UI), /C2 분기/);
  assert.throws(() => extractScreenText(SOURCE.replace("return { ...SAMPLE, sampleReason: 'DB 연결 실패' };", ''), UI), /C3 분기/);
});

test('실패 (vii): C2 옛 이름으로 되돌리거나 C2 설명을 지우면 잡힌다', () => {
  const old = docsNow();
  old['docs/PM_HANDOFF.md'] = old['docs/PM_HANDOFF.md'].replaceAll(CONDITIONS[1], 'daily_brief 요약 없음');
  const p1 = problemsWith(SOURCE, UI, old);
  assert.ok(p1.includes(`docs/PM_HANDOFF.md: 대응 없음 ${CONDITIONS[1]} → 요약 없음`), p1.join('\n'));

  const noNote = docsNow();
  noNote['docs/DATA_SOURCES.md'] = noNote['docs/DATA_SOURCES.md'].replaceAll(C2_NOTE, '');
  const p2 = problemsWith(SOURCE, UI, noNote);
  assert.ok(p2.includes('docs/DATA_SOURCES.md: C2 설명 없음'), p2.join('\n'));
});

// ── 재무 백필 연도 목록(.github/workflows/kr-fund-backfill.yml, 읽기만)과 문서 대조 ──
// 상태 값을 고정하지 않고, 워크플로에서 계산한 최대 연도 N과 기한 N+1을 문서와 맞춘다.
const REQUIRED_YEARS = [2027, 2028, 2029, 2030];

/** 워크플로 원문에서 `year: [ … ]` 목록을 숫자 배열로 꺼낸다. 못 찾으면 던진다. */
function backfillYears(workflowText) {
  const m = /^\s*year\s*:\s*\[([^\]]*)\]/m.exec(workflowText);
  if (!m) throw new Error('kr-fund-backfill.yml: year: [ … ] 목록 없음');
  const years = m[1].split(',').map((s) => s.trim()).filter(Boolean).map(Number);
  if (!years.length || years.some((y) => !Number.isInteger(y))) throw new Error(`kr-fund-backfill.yml: 연도 목록 해석 실패 ${m[1]}`);
  return years;
}

/** ⓐ 가장 작은 연도~가장 큰 연도가 빠짐없이 이어지고 2027~2030이 들어 있는지. 빠진 연도(정렬)를 돌려준다. */
function missingYears(years) {
  const have = new Set(years);
  const lo = Math.min(...years);
  const hi = Math.max(...years);
  const missing = new Set();
  for (let y = lo; y <= hi; y++) if (!have.has(y)) missing.add(y);
  for (const y of REQUIRED_YEARS) if (!have.has(y)) missing.add(y);
  return [...missing].sort((a, b) => a - b);
}

/** ⓑ DATA_SOURCES.md에 최대 연도 N과 기한 N+1을 함께 담은 문장이 있는지. 문제 문구 배열(빈 배열이면 맞음). */
function dataSourcesYearProblems(dataSourcesText, years) {
  const n = Math.max(...years);
  const out = [];
  const sentence = `연도 목록은 ${n}까지 적혀 있다 — ${n + 1}년 전에`;
  if (!dataSourcesText.includes(sentence)) out.push(`docs/DATA_SOURCES.md: 문장 없음 '${sentence}'`);
  if (dataSourcesText.includes('2026까지만')) out.push("docs/DATA_SOURCES.md: '2026까지만' 남음");
  return out;
}

const FUND_WF = read('.github/workflows/kr-fund-backfill.yml');

test('kr-fund-backfill.yml: 연도 목록이 이어지고 2027~2030을 담는다', () => {
  const missing = missingYears(backfillYears(FUND_WF));
  assert.deepEqual(missing, [], `빠진 연도: ${missing.join(', ')}`);
});

test('DATA_SOURCES.md: 워크플로 최대 연도 N과 N+1년 기한 문장', () => {
  assert.deepEqual(dataSourcesYearProblems(read('docs/DATA_SOURCES.md'), backfillYears(FUND_WF)), []);
});

test('PM_HANDOFF.md: 연도 더하기 반영 완료 문구, 옛 할 일 문구 없음', () => {
  const t = read('docs/PM_HANDOFF.md');
  assert.ok(t.includes('2027~2030 더하기는 반영됨'), '반영 완료 문구 없음');
  assert.ok(!t.includes('2027~2030 더하기(안 하면'), '옛 할 일 문구 남음');
});

test('LEDGER_EVAL.md: 덧붙임에 2026-12-01 연도 반영 줄', () => {
  const t = read('docs/LEDGER_EVAL.md');
  const at = t.indexOf('## 덧붙임');
  assert.ok(at >= 0, '## 덧붙임 절 없음');
  const lines = t.slice(at).split('\n');
  assert.ok(lines.some((l) => l.includes('2026-12-01') && l.includes('2027~2030 더하기는 반영됨')), '덧붙임 날짜 줄 없음');
});

test('실패 (viii): 워크플로 목록에서 2028을 빼면 빠진 연도 2028이 잡힌다', () => {
  const cut = FUND_WF.replace(/(year\s*:\s*\[[^\]]*?)\s*2028\s*,/, '$1');
  assert.notEqual(cut, FUND_WF);
  assert.deepEqual(missingYears(backfillYears(cut)), [2028]);
});

test('실패 (ix): 목록에 2031을 더하고 문서 기한이 옛 값이면 잡힌다', () => {
  const more = FUND_WF.replace(/(year\s*:\s*\[[^\]]*?)\s*\]/, '$1, 2031]');
  assert.notEqual(more, FUND_WF);
  const years = backfillYears(more);
  assert.equal(Math.max(...years), 2031);
  assert.deepEqual(missingYears(years), []);
  const old = '연도 목록은 2030까지 적혀 있다 — 2031년 전에';
  const docNow = read('docs/DATA_SOURCES.md');
  assert.ok(docNow.includes(old));
  const doc = docNow.replace(old, '연도 목록은 2031까지 적혀 있다 — 2031년 전에');
  const p = dataSourcesYearProblems(doc, years);
  assert.ok(p.some((x) => x.includes('2032년 전에')), p.join('\n'));
});

test('실패 (x): year 목록이 없으면 backfillYears가 던진다', () => {
  assert.throws(() => backfillYears(FUND_WF.replace(/year\s*:\s*\[/, 'yr: [')), /year: \[ … \] 목록 없음/);
});

// ── docs/ORCH_MANUAL.md '공개 로그 규칙' 절 ──
// 절('## 공개 로그 규칙' 줄부터 다음 '## ' 줄 또는 파일 끝까지)만 잘라 본다. 절 밖의 같은 문구는 인정하지 않는다.
const LOG_RULE_HEADING = '## 공개 로그 규칙';
const LOG_RULE_WORDS = ['승인 코드', '응답 본문', 'HTTP 상태'];

/** 원문에서 '공개 로그 규칙' 절만 잘라 돌려준다. 제목이 없으면 null. */
function logRuleSection(manualText) {
  const lines = manualText.split('\n');
  const start = lines.findIndex((l) => l.trim() === LOG_RULE_HEADING);
  if (start < 0) return null;
  let end = lines.length;
  for (let i = start + 1; i < lines.length; i++) {
    if (lines[i].startsWith('## ')) {
      end = i;
      break;
    }
  }
  return lines.slice(start, end).join('\n');
}

/** 공개 로그 규칙 절의 어긋난 점을 문구로 모은다. 빈 배열이면 맞음. screen은 extractScreenText 결과. */
function logRuleProblems(manualText, { reasons, title }) {
  const sec = logRuleSection(manualText);
  if (sec === null) return [`ORCH_MANUAL.md: 절 제목 없음 ${LOG_RULE_HEADING}`];
  const out = [];
  for (const w of LOG_RULE_WORDS) if (!sec.includes(w)) out.push(`ORCH_MANUAL.md: 낱말 없음 ${w}`);
  if (!sec.includes(title)) out.push(`ORCH_MANUAL.md: 제목 없음 ${title}`);
  for (let i = 0; i < CONDITIONS.length; i++) {
    const pair = `${CONDITIONS[i]} → ${reasons[i]}`;
    if (!sec.includes(pair)) out.push(`ORCH_MANUAL.md: 대응 없음 ${pair}`);
  }
  if (sec.includes('예시 값')) out.push("ORCH_MANUAL.md: '예시 값' 문구 있음");
  if (/vercel/i.test(sec)) out.push('ORCH_MANUAL.md: Vercel 문구 있음');
  return out;
}

const MANUAL = read('docs/ORCH_MANUAL.md');
const logProblemsWith = (manual = MANUAL, src = SOURCE, ui = UI) => logRuleProblems(manual, extractScreenText(src, ui));

test('ORCH_MANUAL.md: 공개 로그 규칙 절에 낱말·화면 제목·조건 → 이유 대응이 있고 예시 값·Vercel이 없다', () => {
  assert.deepEqual(logProblemsWith(), []);
});

test('실패 (xi): 공개 로그 규칙 절 제목이 없으면 잡힌다', () => {
  const m = MANUAL.replace(LOG_RULE_HEADING, '## 다른 제목');
  assert.notEqual(m, MANUAL);
  assert.deepEqual(logProblemsWith(m), [`ORCH_MANUAL.md: 절 제목 없음 ${LOG_RULE_HEADING}`]);
});

test("실패 (xii): 절에서 '승인 코드'를 지우면 잡힌다", () => {
  const m = MANUAL.replaceAll('승인 코드', '');
  assert.notEqual(m, MANUAL);
  const p = logProblemsWith(m);
  assert.ok(p.includes('ORCH_MANUAL.md: 낱말 없음 승인 코드'), p.join('\n'));
});

test('실패 (xiii): 소스 C1 이유가 바뀌면 대응 없음으로 잡힌다', () => {
  const p = logProblemsWith(MANUAL, SOURCE.replace(C1_LINE, "if (!url) return { ...SAMPLE, sampleReason: '바뀐이유X' };"));
  assert.ok(p.includes('ORCH_MANUAL.md: 대응 없음 DATABASE_URL 없음 → 바뀐이유X'), p.join('\n'));
});

test('실패 (xiv): Connecting 제목이 바뀌면 제목 없음으로 잡힌다', () => {
  const ui = UI.replace('<h2>데이터 연결 중</h2>', '<h2>바뀐제목X</h2>');
  assert.notEqual(ui, UI);
  const p = logProblemsWith(MANUAL, SOURCE, ui);
  assert.ok(p.includes('ORCH_MANUAL.md: 제목 없음 바뀐제목X'), p.join('\n'));
});

test('실패 (xv): 같은 문구가 절 밖(다른 ## 절)에만 있으면 잡힌다', () => {
  const sec = logRuleSection(MANUAL);
  const body = sec.slice(LOG_RULE_HEADING.length);
  const m = `${LOG_RULE_HEADING}\n\n(비어 있음)\n\n## 다른 절${body}`;
  const p = logRuleProblems(m, extractScreenText(SOURCE, UI));
  assert.ok(p.includes('ORCH_MANUAL.md: 낱말 없음 승인 코드'), p.join('\n'));
  assert.ok(p.includes('ORCH_MANUAL.md: 제목 없음 데이터 연결 중'), p.join('\n'));
  assert.ok(p.includes('ORCH_MANUAL.md: 대응 없음 DATABASE_URL 없음 → DB 미설정'), p.join('\n'));
});

test("실패 (xvi): 절 안에 '예시 값'이나 Vercel이 들어가면 잡힌다", () => {
  const m = MANUAL.replace(LOG_RULE_HEADING, `${LOG_RULE_HEADING}\n\n(없으면 예시 값, Vercel)`);
  const p = logProblemsWith(m);
  assert.ok(p.includes("ORCH_MANUAL.md: '예시 값' 문구 있음"), p.join('\n'));
  assert.ok(p.includes('ORCH_MANUAL.md: Vercel 문구 있음'), p.join('\n'));
});

test('수집 연속 판정 문서·화면이 lib/streak.ts 상수와 맞다', async () => {
  const { STREAK_GOAL, STREAK_WINDOW } = await import('../lib/streak.ts');
  const doc = read('docs/DATA_SOURCES.md');
  const start = doc.indexOf('## 수집 연속 판정');
  assert.ok(start >= 0, '절이 있어야 한다');
  const rest = doc.slice(start + 3);
  const next = rest.indexOf('\n## ');
  const sec = next < 0 ? rest : rest.slice(0, next);
  const m = sec.match(/기준: (\d+)일 \(STREAK_GOAL, lib\/streak\.ts\)/);
  assert.ok(m, '기준 줄이 있어야 한다');
  assert.equal(Number(m[1]), STREAK_GOAL);
  for (const w of [String(STREAK_WINDOW), 'running', '완료 기록']) assert.ok(sec.includes(w), w);
  const page = read('app/data/page.tsx');
  for (const w of ['streakLabel(', '1단계 2주 연속', '미달(완료 기록 없음)', '최근 7일 수집 기록이 없어요.']) assert.ok(page.includes(w), w);
});

test('지표 최신 날짜(멈춤 점검) 문서가 lib/macroFresh.ts 상수와 맞다', async () => {
  const { FRESH_WINDOW_DAYS, FRESH_MIN_LIMIT_DAYS, FRESH_GAP_MULT } = await import('../lib/macroFresh.ts');
  const doc = read('docs/DATA_SOURCES.md');
  const start = doc.indexOf('## 지표 최신 날짜(멈춤 점검)');
  assert.ok(start >= 0, '절이 있어야 한다');
  assert.ok(start > doc.indexOf('## 수집 연속 판정'), '수집 연속 판정 절 뒤에 있어야 한다');
  const rest = doc.slice(start + 3);
  const next = rest.indexOf('\n## ');
  const sec = next < 0 ? rest : rest.slice(0, next);
  for (const w of ['400', '14', '3 ×', 'lib/macroFresh.ts', 'ref_date', '중앙값', '주기 모름']) assert.ok(sec.includes(w), w);
  const win = sec.match(/오늘 − (\d+)일 ~ 오늘/);
  assert.ok(win, '창 줄이 있어야 한다');
  assert.equal(Number(win[1]), FRESH_WINDOW_DAYS);
  const lim = sec.match(/max\((\d+), (\d+) × 평소 간격\)/);
  assert.ok(lim, '멈춤 한도 줄이 있어야 한다');
  assert.equal(Number(lim[1]), FRESH_MIN_LIMIT_DAYS);
  assert.equal(Number(lim[2]), FRESH_GAP_MULT);
});
