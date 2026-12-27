import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fromPayload } from '../lib/payload.ts';
import { rankItems } from '../lib/trend.ts';

test('payload 검사: 모양이 다르면 null, 빈 값은 null로', () => {
  assert.equal(fromPayload(null), null);
  assert.equal(fromPayload({ quotes: 'x', summary: 's' }), null);
  const d = fromPayload({ summary: '합성 요약', quotes: [], trendLight: { state: 'blue' }, universe: [{ code: 'TEST01', name: '가짜종목A', kind: '업종', market: 'US', r: [1, 'x'] }] });
  assert.equal(d.sample, false);
  assert.equal(d.trendLight.state, null);
  assert.deepEqual(d.universe[0].r, [1, null]);
  assert.deepEqual(d.bench.US, [null, null, null]);
});

test('값 없는 종목은 순위에서 제외', () => {
  const items = [{ code: 'A', name: 'a', kind: '업종', market: 'US', r: [1, null, 1] }, { code: 'B', name: 'b', kind: '업종', market: 'US', r: [2, 3, 2] }];
  assert.deepEqual(rankItems(items, 'US', '업종', 1, true).map((x) => x.code), ['B']);
});

const why = (t) => ({ line: '합성', text: t, evidence: [{ type: '뉴스', label: '합성 기사', url: null }] });
const q = (id, date) => ({ id, name: id, value: 1, change: 0, dailyStd: 1, m1: 0, y1: 0, ...(date === undefined ? {} : { date }) });
const withAi = (ai, quotes) => ({ summary: '합성 요약', quotes, ai });

test('payload 날짜: 한국 지표 date와 quoteDates가 같으면 이유가 보인다', () => {
  const ai = { today: { what: '합성' }, quoteDates: { korea: '2026-12-18', spx: '2026-12-18' }, quoteWhy: { korea: why('가'), spx: why('나') } };
  const d = fromPayload(withAi(ai, [q('korea', '2026-12-18'), q('spx', '2026-12-18')]));
  assert.deepEqual(Object.keys(d.ai.quoteWhy), ['korea', 'spx']);
  const noSpx = fromPayload(withAi({ ...ai, quoteDates: { korea: '2026-12-18' } }, [q('korea', '2026-12-18'), q('spx', '2026-12-18')]));
  assert.deepEqual(Object.keys(noSpx.ai.quoteWhy), ['korea']);   // 한국 밖 지표도 글 날짜가 없으면 숨는다
});

test('payload 날짜: 한국 지표 date와 quoteDates가 다르면 그 지표 이유만 빠진다', () => {
  const ai = { today: { what: '합성' }, quoteDates: { korea: '2026-12-17', kosdaq: '2026-12-18', spx: '2026-12-17' }, quoteWhy: { korea: why('가'), kosdaq: why('다'), vkospi: why('라'), spx: why('나') } };
  const quotes = [q('korea', '2026-12-18'), q('kosdaq', '2026-12-18'), q('vkospi', '2026-12-18'), q('spx', '2026-12-17')];
  const d = fromPayload(withAi(ai, quotes));
  assert.deepEqual(Object.keys(d.ai.quoteWhy).sort(), ['kosdaq', 'spx']);   // korea는 날짜 다름, vkospi는 quoteDates 없음
  assert.equal(d.ai.today.what, '합성');
  assert.equal(fromPayload(withAi({ ...ai, quoteDates: 'x' }, quotes)).ai.quoteWhy.kosdaq, undefined);   // quoteDates가 객체가 아니어도 다른 것으로 본다
});

test('payload 날짜: quote에 date가 없는 옛 요약은 그대로 보인다', () => {
  const ai = { quoteWhy: { korea: why('가') } };
  assert.deepEqual(Object.keys(fromPayload(withAi(ai, [q('korea')])).ai.quoteWhy), ['korea']);
  assert.deepEqual(Object.keys(fromPayload(withAi(ai, [q('korea', '')])).ai.quoteWhy), ['korea']);
});

test('payload 날짜: quoteWhy가 null이어도 예외 없고 입력은 그대로', () => {
  assert.equal(fromPayload(withAi({ quoteWhy: null }, [q('korea', '2026-12-18')])).ai.quoteWhy, null);
  const input = withAi({ quoteDates: { korea: '2026-12-17', spx: '2026-12-18' }, quoteWhy: { korea: why('가'), spx: why('나') } }, [q('korea', '2026-12-18')]);
  const before = JSON.stringify(input);
  const d = fromPayload(input);
  assert.equal(JSON.stringify(input), before);
  assert.deepEqual(Object.keys(d.ai.quoteWhy), ['spx']);
});

test('payload 날짜: quotes에 null 원소가 있어도 나머지를 처리', () => {
  const ai = { quoteDates: { korea: '2026-12-17', spx: '2026-12-18' }, quoteWhy: { korea: why('가'), spx: why('나') } };
  const d = fromPayload(withAi(ai, [null, 3, [], q('korea', '2026-12-18'), q('spx', '2026-12-18')]));
  assert.deepEqual(d.quotes.map((x) => x.id), ['korea', 'spx']);
  assert.deepEqual(Object.keys(d.ai.quoteWhy), ['spx']);
});

const IDS = ['spx', 'ndx', 'korea', 'kosdaq', 'usdkrw', 'vix', 'vkospi', 'copper', 'dollar', 'us10y', 'wti'];

test('payload 날짜: 테스트 지표 목록이 QUOTE_DEFS와 같다', () => {
  const src = readFileSync(new URL('../quant/snapshot.py', import.meta.url), 'utf8');
  const block = src.slice(src.indexOf('QUOTE_DEFS = ['), src.indexOf('\n]', src.indexOf('QUOTE_DEFS = [')));
  const ids = [...block.matchAll(/^\s*\("(\w+)",/gm)].map((m) => m[1]);
  assert.deepEqual(ids, IDS, '지표가 늘거나 줄었으면 이 테스트의 IDS를 고친다');
});

test('payload 날짜: 모든 지표 — 글 날짜가 다르면·없으면·객체가 아니면 그 지표 이유만 빠진다', () => {
  for (const id of [...IDS, 'newquote']) {
    const other = id === 'spx' ? 'ndx' : 'spx';
    const quotes = [q(id, '2026-12-18'), q(other, '2026-12-18')];
    const mk = (dates) => ({ today: { what: '합성' }, quoteDates: dates, quoteWhy: { [id]: why('가'), [other]: why('나') } });
    const keys = (dates) => {
      const input = withAi(mk(dates), quotes);
      const before = JSON.stringify(input);
      const d = fromPayload(input);
      assert.equal(JSON.stringify(input), before, `${id}: 입력이 바뀜`);
      assert.equal(d.ai.today.what, '합성');
      return Object.keys(d.ai.quoteWhy).sort();
    };
    const both = [id, other].sort();
    assert.deepEqual(keys({ [id]: '2026-12-18', [other]: '2026-12-18' }), both, `${id}: 같은 날`);
    assert.deepEqual(keys({ [id]: '2026-12-17', [other]: '2026-12-18' }), [other], `${id}: 하루 다름`);
    assert.deepEqual(keys({ [other]: '2026-12-18' }), [other], `${id}: quoteDates에 없음`);
    assert.deepEqual(keys('x'), [], `${id}: 객체 아님`);
  }
});

test('payload 날짜: quote에 date가 없는 옛 요약은 모든 지표에서 이유가 그대로 보인다', () => {
  const ai = { quoteWhy: Object.fromEntries(IDS.map((id) => [id, why('가')])) };
  assert.deepEqual(Object.keys(fromPayload(withAi(ai, IDS.map((id) => q(id)))).ai.quoteWhy), IDS);
  assert.deepEqual(Object.keys(fromPayload(withAi(ai, IDS.map((id) => q(id, '')))).ai.quoteWhy), IDS);
});

test('payload 뉴스: 빈 목록·모름·목록을 구분한다', () => {
  const base = { summary: '합성 요약', quotes: [] };
  assert.deepEqual(fromPayload({ ...base, news: [] }).news, [{ title: '최근 3일 새 뉴스 없음', where: '' }]);
  for (const bad of [undefined, null, 'x', { a: 1 }]) {
    assert.deepEqual(fromPayload({ ...base, news: bad }).news, [{ title: '뉴스 읽지 못함', where: '' }]);
  }
  const list = [{ title: '합성 기사', where: '합성 매체' }];
  assert.deepEqual(fromPayload({ ...base, news: list }).news, list);
});

test('AI·신호등·종목 수: 없거나 모양이 틀리면 빈 값', () => {
  const base = { summary: '합성 요약', quotes: [] };
  const d = fromPayload(base);
  assert.deepEqual(d.ai, {});
  assert.equal(d.signals, null);
  assert.deepEqual(d.coverage, {});
  const e = fromPayload({ ...base, ai: { today: { what: '합성', why: '합성', why_news: [], next: [] } }, signals: { state: 'green', good: 3, items: [] }, coverage: { 'KR/주식': { shown: 3, total: 9 } } });
  assert.equal(e.ai.today.what, '합성');
  assert.equal(e.signals.state, 'green');
  assert.equal(e.coverage['KR/주식'].total, 9);
  assert.equal(fromPayload({ ...base, signals: { state: 'green' } }).signals, null);
});

test('payload gap 칸: 배열인 나라만 받고, 없거나 이상하면 null (옛 줄도 읽힌다)', () => {
  const base = { summary: '합성', quotes: [] };
  const rows = [{ date: '2026-12-25', closed: '성탄절' }];
  assert.deepEqual(fromPayload({ ...base, gap: { US: rows, KR: null } }).gap, { US: rows, KR: null });
  assert.deepEqual(fromPayload({ ...base, gap: { US: 'x', KR: {} } }).gap, { US: null, KR: null });
  for (const bad of [undefined, null, 'x', [], 3]) assert.equal(fromPayload({ ...base, gap: bad }).gap, null, String(bad));
});
