import test from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';

const src = readFileSync('app/invest/page.tsx', 'utf8');

test('투자 탭 소스는 trackTally로 계산하고 새 문구만 쓴다', () => {
  assert.ok(src.includes("lib/labTracks'"), 'labTracks import 없음');
  assert.ok(src.includes('trackTally('));
  assert.ok(src.includes('href="/lab"'));
  assert.ok(src.includes('세금과 수수료'));
  assert.ok(src.includes('일반 계좌(위탁계좌)'));
  for (const bad of ['연금저축', 'ISA', '해외주식 계좌', 'LabMatrix', 'labTrials', 'roundLabel', '[1, 1, 0]',
    '갈래', '가능성', '우리 기준', '이렇게 정한 이유', '다시 배우기', '새 기준 시도', '롤링', '후보', '보류', '누적 시도', '국내 상장 ETF']) {
    assert.ok(!src.includes(bad), `금지 글자: ${bad}`);
  }
});

test('투자 화면: DB 기록을 읽고, 못 읽으면 숫자를 꾸미지 않는다', () => {
  assert.match(src, /export const dynamic = 'force-dynamic'/);
  assert.match(src, /export default async function/);
  assert.equal(src.split('mergeExps(await getTrackRecord())').length - 1, 1, '한 번만 읽는다');
  assert.doesNotMatch(src, /trackTally\(\s*\)/);
  assert.match(src, /trackTally\(exps \?\? TRACK_EXPS\)/);
  assert.match(src, /exps \? v : '–'/);
  assert.match(src, /\{!exps && <div className="sub"[^>]*>실험 기록을 확인하지 못했어요\.<\/div>\}/);
  // '통과한 전략' 문장은 손으로 적은 통과 수로만 정한다(DB 상태와 상관없음)
  assert.match(src, /const passed = trackTally\(TRACK_EXPS\)\.total\.passed;/);
  assert.match(src, /\{passed > 0/);
});

test('시안 /invest/preview는 지워졌다', () => {
  assert.ok(!existsSync('app/invest/preview/page.tsx'));
  assert.ok(!readFileSync('scripts/screens/routes.mjs', 'utf8').includes('/invest/preview'));
});
