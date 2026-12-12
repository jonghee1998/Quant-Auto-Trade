// /data '표별 저장 공간' 카드 문구 검사(app/data/page.tsx를 읽기만 한다 — DB·인터넷 없음).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const read = (p) => readFileSync(fileURLToPath(new URL(p, import.meta.url)), 'utf8');
const page = read('../app/data/page.tsx');

test('표별 저장 공간 카드 문구', () => {
  for (const w of ['표별 저장 공간', '표 크기 확인 못 함', '표 기록이 없어요.', '무료 한도의 80% 이상', '무료 한도 넘음', 's.tables',
    '무료 512MB의 80%를 넘으면 경고 · 큰 표 5개(색인 포함)', '행 수 모름']) {
    assert.ok(page.includes(w), w);
  }
});

test('카드는 지표 최신 날짜 카드 뒤', () => {
  assert.ok(page.indexOf('지표 최신 날짜') >= 0);
  assert.ok(page.indexOf('지표 최신 날짜') < page.indexOf('표별 저장 공간'));
});

test('카드: 기존 색 변수만, 직접 색 없음, 줄 바꿈', () => {
  const card = page.slice(page.indexOf('표별 저장 공간'));
  assert.ok(!/#[0-9a-fA-F]{3,6}\b|rgb\(/.test(card), '새 색을 직접 쓰지 않는다');
  assert.ok(card.includes('var(--up)'));
  assert.ok(card.includes("wordBreak: 'break-all'"));
  assert.ok(page.includes('<section className="card">\n          <h2>표별 저장 공간</h2>'), '기존 .card 섹션');
});

test('기존 문구 유지, FREE_DB_BYTES를 lib/storage에서 가져옴', () => {
  for (const w of ['최근 7일 수집 기록이 없어요.', '지표 최신 날짜', '무료 512MB 중']) assert.ok(page.includes(w), w);
  assert.ok(!page.includes('const FREE_DB ='));
  assert.ok(/import\s*\{[^}]*FREE_DB_BYTES[^}]*\}\s*from\s*'..\/..\/lib\/storage'/.test(page));
});
