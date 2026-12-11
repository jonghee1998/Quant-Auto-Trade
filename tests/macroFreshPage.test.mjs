// /data '지표 최신 날짜' 카드 문구 검사(app/data/page.tsx를 읽기만 한다 — DB·인터넷 없음).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const read = (p) => readFileSync(fileURLToPath(new URL(p, import.meta.url)), 'utf8');

test('app/data/page.tsx: 지표 최신 날짜 카드 문구', () => {
  const page = read('../app/data/page.tsx');
  for (const w of ['지표 최신 날짜', '지표 날짜 확인 못 함', '지표 기록이 없어요.', '멈춤', 's.macro', '모두 제때',
    '마지막 기준일이 평소 간격의 3배(최소 14일)보다 오래되면 멈춤', 'm.lastRef', 'm.ageDays', 'm.cadence', 'm.limitDays', 'sourceName(m.source)']) {
    assert.ok(page.includes(w), w);
  }
  assert.ok(!page.includes('.value'), '값(value)을 화면에 쓰지 않는다');
});

test('app/data/page.tsx: 지표 카드는 소스별 최근 7일 카드 아래', () => {
  const page = read('../app/data/page.tsx');
  assert.ok(page.indexOf('소스별 최근 7일') < page.indexOf('지표 최신 날짜'));
  assert.ok(page.indexOf('최근 7일 수집 기록이 없어요.') < page.indexOf('지표 최신 날짜'));
});

test('app/data/page.tsx: 멈춤은 글자와 기존 색 변수로, 새 색 없음', () => {
  const page = read('../app/data/page.tsx');
  const card = page.slice(page.indexOf('지표 최신 날짜'));
  const line = card.split('\n').find((l) => l.includes('m.stale &&'));
  assert.ok(line && line.includes('멈춤') && line.includes('var(--up)'), '멈춤 줄은 글자 + var(--up)');
  assert.ok(!/#[0-9a-fA-F]{3,6}\b|rgb\(/.test(card), '새 색을 직접 쓰지 않는다');
  assert.ok(card.includes("wordBreak: 'break-all'"), '모바일 폭 줄 바꿈');
});

test('app/data/page.tsx: 기존 문구 유지', () => {
  const page = read('../app/data/page.tsx');
  for (const w of ['최근 7일 수집 기록이 없어요.', '확인할 것: {x.lastError}', '점검: {x.lastWarning}', 'streakLabel(']) {
    assert.ok(page.includes(w), w);
  }
});

test('lib/macroFresh.ts: MacroFresh에 값 필드가 없다', () => {
  const src = read('../lib/macroFresh.ts');
  const t = src.slice(src.indexOf('export type MacroFresh ='));
  const body = t.slice(0, t.indexOf('};'));
  assert.ok(!/\bvalue\b/.test(body), 'value 필드 없음');
});
