import test from 'node:test';
import assert from 'node:assert/strict';
import { sourceLine } from '../lib/sourceLine.ts';
import { fromPayload } from '../lib/payload.ts';

const NOW = '출처: FRED(발표일 기준). 백테스트는 발표일 이후에만 이 값을 씁니다.';

test('sourceLine: usdkrw', () => {
  const e = sourceLine('usdkrw', 'ecb');
  assert.equal(e, '출처: 유럽중앙은행(ECB) 기준환율로 계산, 평일마다 발표. 화면용이고 백테스트에는 쓰지 않아요.');
  assert.ok(!e.includes('백테스트는 발표일 이후'));
  for (const s of [undefined, null, 'fred', 5, '', 'ECB']) assert.equal(sourceLine('usdkrw', s), NOW, String(s));
  assert.equal(sourceLine('usdkrw'), NOW);
});

test('sourceLine: 다른 지표는 지금 글 그대로', () => {
  assert.equal(sourceLine('copper'), '출처: Westmetall(LME 현금가, 참고용·다음 날 반영).');
  assert.ok(!sourceLine('copper', 'ecb').includes('백테스트'));
  assert.equal(sourceLine('spx'), '출처: Tiingo(미국 ETF 종가). 백테스트는 발표일 이후에만 이 값을 씁니다.');
  assert.equal(sourceLine('dollar', 'ecb'), '출처: FRED(발표일 기준, 매주 발표). 백테스트는 발표일 이후에만 이 값을 씁니다.');
  assert.equal(sourceLine('없는지표'), '출처: FRED. 백테스트는 발표일 이후에만 이 값을 씁니다.');
  assert.equal(sourceLine('toString'), '출처: FRED. 백테스트는 발표일 이후에만 이 값을 씁니다.');
});

test('fromPayload: usdkrw quote의 source가 남는다', () => {
  const d = fromPayload({ summary: '합성 요약', quotes: [{ id: 'usdkrw', name: '환율', value: 1, change: 0, dailyStd: null, m1: null, y1: null, date: '2030-01-10', source: 'ecb' }] });
  assert.equal(d.quotes[0].source, 'ecb');
  assert.equal(sourceLine('usdkrw', d.quotes[0].source).includes('유럽중앙은행'), true);
});
