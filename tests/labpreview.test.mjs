import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join } from 'node:path';

const PAGE = 'app/lab/preview/page.tsx';

function tsx(dir) {
  return readdirSync(dir).flatMap((f) => {
    const p = join(dir, f).replace(/\\/g, '/');
    return statSync(p).isDirectory() ? tsx(p) : p.endsWith('.tsx') ? [p] : [];
  });
}

test('시안 화면 원문: 필수 문구·갈래 이름·상수', () => {
  const s = readFileSync(PAGE, 'utf8');
  for (const w of ['시안이에요', '검증 기준', '근거', '갈래별 실험', '재학습', '지난 실험 보관함', 'mx light', 'LabMatrix', 'TabBar', 'labTrials', 'labTally', 'ROUNDS[0]', '아직 새 기준으로 잰 실험이 없어요', '눈에 띄는 실험', '다음 실험', '.slice(0, 3)']) {
    assert.ok(s.includes(w), `없음: ${w}`);
  }
  for (const w of ['규칙으로 사고팔기', '머신러닝', '딥러닝', '그 외']) assert.ok(s.includes(w), `갈래 없음: ${w}`);
  assert.ok(s.indexOf("'통과')") < s.indexOf("'가능성')", s.indexOf('const notable')), '통과가 먼저');
});

test('시안 화면 원문: 금지 문구가 없다', () => {
  const s = readFileSync(PAGE, 'utf8');
  for (const w of ['우리 기준', '이렇게 정한 이유', '다시 배우기', '설계 전', '1~21차', '21차 ']) assert.ok(!s.includes(w), `있으면 안 됨: ${w}`);
});

test('다른 화면·컴포넌트에 /lab/preview 링크가 없다', () => {
  const files = [...tsx('app'), ...tsx('components')].filter((f) => f !== PAGE);
  assert.ok(files.length > 0);
  for (const f of files) assert.ok(!readFileSync(f, 'utf8').includes('/lab/preview'), f);
});
