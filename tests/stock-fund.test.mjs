// 종목 상세 재무 카드 안내(lib/format.ts noFundText·noRevenue, app/stock/[code]/page.tsx). DB·인터넷 없음, 가짜 코드만.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { noFundText, noRevenue } from '../lib/format.ts';

const page = readFileSync(fileURLToPath(new URL('../app/stock/[code]/page.tsx', import.meta.url)), 'utf8');
const PREF = '우선주는 재무를 따로 내지 않아요';

test('noFundText: 끝자리가 0이 아닌 한국 6자리 코드는 우선주 안내 (완료 1)', () => {
  assert.equal(noFundText('KR', '000015'), PREF);
  assert.equal(noFundText('KR', '00001K'), PREF);
});

test('noFundText: 보통주·미국·나라별·형식 다른 코드는 null (완료 1)', () => {
  assert.equal(noFundText('KR', '000010'), null);
  assert.equal(noFundText('US', 'TEST01'), null);
  assert.equal(noFundText('W', 'TEST01'), null);
  assert.equal(noFundText('KR', ''), null);
  assert.equal(noFundText('KR', '      '), null);
  assert.equal(noFundText('KR', '00015'), null);
  assert.equal(noFundText('KR', '0000150'), null);
  assert.equal(noFundText('KR', '00001k'), null);
});

test('noRevenue: 빈 목록·숫자 하나라도 있으면 false, 전부 null이면 true (완료 2)', () => {
  assert.equal(noRevenue([]), false);
  assert.equal(noRevenue([{ revenue: null }, { revenue: null }]), true);
  assert.equal(noRevenue([{ revenue: null }, { revenue: 0 }]), false);
  assert.equal(noRevenue([{ revenue: 5 }, { revenue: null }]), false);
});

test('page.tsx: 재무 카드 분기 순서와 매출 없음 문구 (완료 3)', () => {
  const a = page.indexOf('f && f.quarters.length ?');
  const b = page.indexOf('noFundText(', a);
  const c = page.indexOf('재무는 다음 수집 뒤 채워져요', b);
  assert.ok(a > 0 && b > a && c > b, '순서');
  const msg = '이 회사는 모은 공시 자료에 매출 항목이 없어 —로 보여요.';
  assert.equal(page.split(msg).length - 1, 1);
  const at = page.indexOf(msg);
  const cond = page.lastIndexOf('noRevenue(', at);
  assert.ok(cond > a && at - cond < 120, 'noRevenue 조건 바로 안');
  assert.ok(!page.slice(cond, at).includes('</div>'), '같은 설명 줄 안');
});
