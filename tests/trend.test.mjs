import test from 'node:test';
import assert from 'node:assert/strict';
import { rankItems, barSpan, findQuotes, topTitle } from '../lib/trend.ts';

// 고정 가짜 값 (테스트 전용)
const it = (code, kind, market, r) => ({ code, name: code, kind, market, r });
const UNIVERSE = [
  it('FAKE1', '업종', 'US', [1, 3.0, 1]), it('FAKE2', '업종', 'US', [1, 2.6, 1]), it('FAKE3', '업종', 'US', [1, 2.9, 1]),
  it('FAKE4', '업종', 'US', [1, -2.2, 1]), it('FAKE5', '업종', 'US', [1, null, 1]), it('FAKE6', '주식', 'US', [1, 9, 1]),
  it('TEST04', '주식', 'KR', [1, 1, -5]), it('TEST05', '주식', 'KR', [1, 1, -9]), it('TEST06', '주식', 'KR', [1, 1, 2]),
  it('FAKEW', '나라', 'W', [1, 1, 1]),
];

test('강한 곳/약한 곳 정렬과 필터', () => {
  const s = rankItems(UNIVERSE, 'US', '업종', 1, true, 3);
  assert.deepEqual(s.map((x) => x.code), ['FAKE1', 'FAKE3', 'FAKE2']);
  const w = rankItems(UNIVERSE, 'KR', '주식', 2, false, 2);
  assert.deepEqual(w.map((x) => x.code), ['TEST05', 'TEST04']);
  assert.ok(rankItems(UNIVERSE, 'W', '주식', 0, true).every((x) => x.kind === '나라'));
});

test('막대 위치', () => {
  assert.deepEqual(barSpan(10, 10), { left: 50, width: 48 });
  assert.deepEqual(barSpan(-5, 10), { left: 26, width: 24 });
  assert.deepEqual(barSpan(1, 0), { left: 50, width: 48 });
});

test('검색에서 시장 지표도 찾음', () => {
  const Q = [{ id: 'usdkrw', name: '원/달러 환율' }, { id: 'vix', name: '미국 불안 지수 VIX' }, { id: 'korea', name: '한국 코스피' }];
  assert.deepEqual(findQuotes(Q, '환율').map((x) => x.id), ['usdkrw']);
  assert.deepEqual(findQuotes(Q, 'VIX').map((x) => x.id), ['vix']);
  assert.deepEqual(findQuotes(Q, ' 코스피 ').map((x) => x.id), ['korea']);
  assert.deepEqual(findQuotes(Q, ''), []);
});

test('제목 숫자는 화면에 나온 줄 수', () => {
  const many = (n, r = [1, 2, 3]) => Array.from({ length: n }, (_, i) => it(`FAKE${i}`, '업종', 'US', r));
  const shown = (items) => rankItems(items, 'US', '업종', 2, true, 15).length;
  assert.equal(topTitle('미국 업종 ETF', shown(many(14))), '미국 업종 ETF TOP 14');
  assert.equal(topTitle('한국 주식', shown(many(300))), '한국 주식 TOP 15');
  assert.equal(topTitle('나라별', 8), '나라별 TOP 8');
  const mixed = [...many(12), ...many(2, [1, 2, null])]; // 14개 중 2개는 6개월 값 없음
  assert.equal(topTitle('미국 업종 ETF', shown(mixed)), '미국 업종 ETF TOP 12');
  assert.equal(topTitle('미국 주식', shown([])), '미국 주식');
});
