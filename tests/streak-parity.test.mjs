// 공용 예시(tests/fixtures/streak_cases.json)로 lib/streak.ts 규칙을 확인한다.
// 같은 파일을 tests/test_runs_check.py가 Python(quant/ingest/runs_check.py)으로 확인한다(인터넷·DB 없음).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import {
  STREAK_GOAL, STREAK_WINDOW, kstToday, addDays, streakWindow, dayOk, collectStreak, streakLabel, judgePhase1,
} from '../lib/streak.ts';

const cases = JSON.parse(readFileSync(fileURLToPath(new URL('./fixtures/streak_cases.json', import.meta.url)), 'utf8'));

/** days 뒤에 ranges(from~to 양끝 포함)를 펼쳐 붙인다 */
function expand(c) {
  const out = (c.days ?? []).map((d) => ({ day: d.day, ok: d.ok }));
  for (const r of c.ranges ?? []) {
    for (let d = r.from; d <= r.to; d = addDays(d, 1)) out.push({ day: d, ok: r.ok });
  }
  return out;
}

test('공용 예시: 상수', () => {
  assert.equal(cases.goal, STREAK_GOAL);
  assert.equal(cases.window, STREAK_WINDOW);
});

test('공용 예시: collectStreak', () => {
  assert.ok(cases.collectStreak.length > 0);
  for (const c of cases.collectStreak) {
    assert.deepEqual(collectStreak(expand(c), c.today, c.since), c.expect, c.name);
  }
});

test('공용 예시: dayOk', () => {
  for (const c of cases.dayOk) assert.equal(dayOk(c.statuses), c.expect, c.name);
});

test('공용 예시: judgePhase1', () => {
  for (const c of cases.judgePhase1) {
    const m = new Map(Object.entries(c.sources).map(([s, v]) => [s, expand(v)]));
    assert.deepEqual(judgePhase1(c.required, m, c.today), c.expect, c.name);
  }
});

test('공용 예시: streakLabel', () => {
  for (const c of cases.streakLabel) assert.equal(streakLabel(c.n, c.capped), c.expect);
});

test('공용 예시: streakWindow·addDays', () => {
  for (const c of cases.streakWindow) assert.deepEqual(streakWindow(c.today), c.expect, c.today);
  for (const c of cases.addDays) assert.equal(addDays(c.day, c.n), c.expect, `${c.day} ${c.n}`);
});

test('공용 예시: kstToday', () => {
  for (const c of cases.kstToday) assert.equal(kstToday(Date.parse(c.utc)), c.expect, c.utc);
});
