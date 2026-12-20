import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';

const ROOT = path.resolve(import.meta.dirname, '..');
const OLD = '잃을 땐 조금';

function walk(dir, out = []) {
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, e.name);
    if (e.isDirectory()) {
      if (e.name === 'node_modules' || e.name === '.next') continue;
      walk(p, out);
    } else if (/\.(tsx?|mts|cts)$/.test(e.name)) out.push(p);
  }
  return out;
}

test('app·components·architecture.json에 옛 목표 문구가 없다', () => {
  const files = [
    ...walk(path.join(ROOT, 'app')),
    ...walk(path.join(ROOT, 'components')),
    path.join(ROOT, 'docs/architecture.json'),
  ];
  assert.ok(files.length > 0, '읽은 파일이 0개');
  for (const f of files) {
    assert.ok(!fs.readFileSync(f, 'utf8').includes(OLD), `${path.relative(ROOT, f)}에 옛 문구`);
  }
});

test('quant-research 스킬: 개정됐다면 옛 문구가 없다', () => {
  // .claude/는 이 작업본에서 쓸 수 없어 main에서 개정을 확인한다.
  // 개정된 작업본이면 같은 검사를 적용한다.
  const f = path.join(ROOT, '.claude/skills/quant-research/SKILL.md');
  const s = fs.readFileSync(f, 'utf8');
  if (s.includes('S&P 500 원화 보유보다 나은 국내 상장 ETF 전략')) {
    assert.ok(!s.includes(OLD));
  }
});

test('투자 탭에 새 기준 문구가 있다', () => {
  const s = fs.readFileSync(path.join(ROOT, 'app/invest/page.tsx'), 'utf8');
  assert.ok(s.includes('한국·미국 ETF·주식'));
  assert.ok(s.includes('일반 계좌'));
});
