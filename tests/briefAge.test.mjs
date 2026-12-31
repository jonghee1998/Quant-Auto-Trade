import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { readdirSync } from 'node:fs';
import { briefState, briefWords, changeNote, gapNotes, dayText, dayWord, dotColor, quoteDay, noWhyText, quoteWords, staleNote, withDay } from '../lib/briefAge.ts';

const at = (iso) => Date.parse(iso);
const read = (p) => readFileSync(new URL(`../${p}`, import.meta.url), 'utf8');

test('staleNote·dotColor·briefWords', () => {
  assert.equal(staleNote('ok', '2030-01-11'), null);
  const s = staleNote('stale', '2026-12-24');
  assert.equal(s, '미국 시세 늦음. 아래 값과 글은 12월 24일 기준');
  const u = staleNote('unknown', '—');
  assert.equal(u, '시세가 최신인지 모름. 아래 값은 최신 아닐 수 있음');

  for (const st of ['ok', 'stale', 'unknown']) assert.equal(dotColor(true, st), 'var(--edge)');
  assert.equal(dotColor(false, 'ok'), 'var(--ok)');
  assert.equal(dotColor(false, 'stale'), 'var(--amber)');
  assert.equal(dotColor(false, 'unknown'), 'var(--amber)');

});

const KST_2359 = at('2030-01-10T23:59:00+09:00');
const KST_0000 = at('2030-01-11T00:00:00+09:00');
const D = '2030-01-10';

test('briefWords: 한국 자정 경계', () => {
  assert.deepEqual(briefWords(D, KST_2359), { brief: '오늘의 브리핑', change: '값 아래는 오늘 변화.', news: '최근 뉴스', up: '오늘 왜 올랐나', down: '오늘 왜 내렸나', flat: '오늘 왜 움직였나' });
  assert.deepEqual(briefWords(D, KST_0000), { brief: '1월 10일 브리핑', change: '값 아래는 1월 10일 변화.', news: '최근 뉴스', up: '1월 10일 왜 올랐나', down: '1월 10일 왜 내렸나', flat: '1월 10일 왜 움직였나' });
  // UTC로는 둘 다 같은 날(1월 10일 14:59 / 15:00)
  assert.equal(new Date(KST_2359).toISOString().slice(0, 10), new Date(KST_0000).toISOString().slice(0, 10));
});

test('briefWords: 날짜를 알면 멈춤과 상관없이 날짜, 모를 때만 날짜 모름', () => {
  assert.deepEqual(briefWords('2030-01-04', KST_2359), { brief: '1월 4일 브리핑', change: '값 아래는 1월 4일 변화.', news: '최근 뉴스', up: '1월 4일 왜 올랐나', down: '1월 4일 왜 내렸나', flat: '1월 4일 왜 움직였나' });
  const unknown = { brief: '브리핑 (날짜 모름)', change: '값 아래 변화의 날짜 모름.', news: '최근 뉴스', up: '왜 올랐나 (날짜 모름)', down: '왜 내렸나 (날짜 모름)', flat: '왜 움직였나 (날짜 모름)' };
  for (const bad of ['—', null, undefined, '2030-02-30']) assert.deepEqual(briefWords(bad, KST_2359), unknown, String(bad));
  for (const w of [...Object.values(briefWords('2030-01-04', KST_2359)), ...Object.values(unknown)]) assert.ok(!w.includes('마지막'), w);
});

test('dayWord: 날짜가 아니면 null', () => {
  for (const bad of [null, undefined, '', '   ', '—', 20300110, '2030-02-30', '2030-1-10', {}, []]) assert.equal(dayWord(bad, KST_2359), null, String(bad));
});

test('dayWord: 이상한 nowMs는 오늘이 아니다', () => {
  for (const n of [NaN, Infinity, -Infinity, 1e300, -1e300, undefined, null, '2030-01-10', '글자', {}]) {
    assert.equal(dayWord(D, n), '1월 10일', String(n));
    assert.ok(!briefWords('ok', D, n).brief.includes('오늘'), String(n));
    assert.ok(!quoteWords({ date: D, asOf: D, hasWhy: false, written: undefined, nowMs: n }).up.includes('오늘'), String(n));
  }
});

test('dayWord: 미래 날짜는 오늘이 아니다', () => {
  assert.equal(dayWord('2030-01-11', KST_2359), '1월 11일');
  assert.equal(dayWord('2030-01-09', KST_2359), '1월 9일');
  assert.equal(dayWord(D, KST_2359), '오늘');
});

test('dayWord: 같은 입력 되풀이', () => {
  const seq = [KST_2359, KST_0000, KST_2359, NaN, KST_2359].map((t) => dayWord(D, t));
  assert.deepEqual(seq, ['오늘', '1월 10일', '오늘', '1월 10일', '오늘']);
});

test('briefAge는 Date.now를 읽지 않는다', () => {
  assert.ok(!read('lib/briefAge.ts').includes('Date.now'));
  assert.ok(!read('lib/briefAge.ts').includes('STALE_WEEKDAYS'));
});

test('화면 원문: 네 화면이 멈춤 안내를 쓴다', () => {
  const files = ['app/page.tsx', 'app/trend/page.tsx', 'app/indicator/[id]/page.tsx', 'app/stock/[code]/page.tsx'];
  for (const f of files) {
    const t = read(f);
    assert.ok(/briefState\(d\.asOf, d\.gap, (Date\.now\(\)|nowMs)\)/.test(t), f);
    assert.ok(t.includes('<StaleNote text={staleNote(state, d.asOf)} />'), f);
  }
  const home = read('app/page.tsx');
  assert.ok(home.includes('dotColor(d.sample, state)'));
  for (const gone of ["background: 'var(--ok)'", '오늘의 브리핑', '오늘 뉴스', '값 아래는 오늘 변화']) assert.ok(!home.includes(gone), gone);
  assert.ok(home.indexOf('<StaleNote') < home.indexOf('className="card dark brief"'));

  const ind = read('app/indicator/[id]/page.tsx');
  assert.ok(ind.includes("whyTitle("));
  assert.ok(!ind.includes('오늘 왜'));

  const stock = read('app/stock/[code]/page.tsx');
  assert.ok(!stock.includes('오늘은 AI 해석이 없어요'));
  assert.ok(!stock.includes('트렌드 TOP 15 중 이유를 찾은 종목만')); // 옛 말(지금은 전 종목에 씀)
  assert.ok(stock.includes('noteGap(') && stock.includes('Date.now()') && stock.includes('AI 해석을 불러오지 못함'));
  assert.ok(home.includes('briefWords(d.asOf, nowMs)'));
  assert.ok(ind.includes('written, nowMs'));
  assert.ok(ind.includes('sourceLine(id, q?.source)'));
});

test('dayText: 실제 날짜만 M월 D일', () => {
  assert.equal(dayText('2030-01-08'), '1월 8일');
  assert.equal(dayText('2030-12-18'), '12월 18일');
  for (const bad of [null, undefined, '', '   ', '—', 20300108, '2030-02-30', '2030-1-8', {}, []]) assert.equal(dayText(bad), null, String(bad));
});

test('quoteDay: same·other·unknown', () => {
  assert.equal(quoteDay('2030-01-10', '2030-01-10'), 'same');
  assert.equal(quoteDay('2030-01-11', '2030-01-11'), 'same'); // 금요일끼리
  assert.equal(quoteDay('2030-01-04', '2030-01-10'), 'other'); // 환율이 한 주 늦음
  assert.equal(quoteDay('2030-01-09', '2030-01-10'), 'other'); // 하루 늦음
  assert.equal(quoteDay('2030-01-21', '2030-01-18'), 'other'); // 미국만 쉰 날 한국이 앞섬
  for (const bad of [null, undefined, '', '—', 5, '2030-02-30']) {
    assert.equal(quoteDay(bad, '2030-01-10'), 'unknown', String(bad));
    assert.equal(quoteDay('2030-01-10', bad), 'unknown', String(bad));
  }
  assert.equal(quoteDay('2030-01-10', '2030-01-10'), 'same'); // 되풀이
});

test('withDay: 날짜 붙이기', () => {
  assert.equal(withDay('설명', '2030-01-08', '2030-01-11', 0.5), '1월 8일 값 · 설명');
  assert.equal(withDay('설명', '2030-01-08', '2030-01-11', 0), '1월 8일 값 · 설명');
  assert.equal(withDay('설명', '2030-01-08', '2030-01-11', 1e300), '1월 8일 값 · 설명');
  for (const c of [null, NaN, undefined, Infinity]) assert.equal(withDay('설명', '2030-01-08', '2030-01-11', c), '설명');
  assert.equal(withDay('설명', '2030-01-11', '2030-01-11', 0.5), '설명');
  assert.equal(withDay('설명', undefined, '2030-01-11', 0.5), '설명');
  assert.equal(withDay('설명', '2030-01-08', '—', 0.5), '설명');
});

test('changeNote: unknown·other 섞임', () => {
  const N = KST_2359;
  const same = '값 아래는 오늘 변화.';
  const other = ' 날짜가 적힌 지표는 그날 변화.';
  assert.equal(changeNote(['same', 'same'], D, N), same);
  assert.equal(changeNote(['same', 'other'], D, N), same + other);
  assert.equal(changeNote(['same', 'unknown'], D, N), '값 아래 변화의 날짜 모름.');
  assert.equal(changeNote(['unknown', 'other'], D, N), '값 아래 변화의 날짜 모름.' + other);
  assert.equal(changeNote([], D, N), same);
  assert.equal(changeNote([], '—', N), '값 아래 변화의 날짜 모름.');
  // 멈춘 때도 날짜를 알면 그 날짜(멈춤은 staleNote가 말한다)
  assert.equal(changeNote(['same'], '2030-01-04', N), '값 아래는 1월 4일 변화.');
  // 한국 날짜가 넘어가면 앞 글이 날짜로
  assert.equal(changeNote(['same', 'other'], D, KST_0000), '값 아래는 1월 10일 변화.' + other);
  assert.equal(changeNote([], D, KST_0000), '값 아래는 1월 10일 변화.');
});

const T = (x) => ({ up: `${x} 왜 올랐나`, down: `${x} 왜 내렸나`, flat: `${x} 왜 움직였나` });
const U = { up: '왜 올랐나 (날짜 모름)', down: '왜 내렸나 (날짜 모름)', flat: '왜 움직였나 (날짜 모름)' };
const qa = (o) => quoteWords({ date: D, asOf: D, hasWhy: false, written: undefined, nowMs: KST_2359, ...o });

test('quoteWords: 네 갈래', () => {
  // ① 글 날짜와 값 날짜가 다름(기준일과 값 날짜가 같아도) → 글 날짜
  const a = qa({ hasWhy: true, written: '2030-01-08' });
  assert.deepEqual(a, { up: '1월 8일 왜 움직였나', down: '1월 8일 왜 움직였나', flat: '1월 8일 왜 움직였나' });
  // hasWhy가 false면 첫 갈래로 가지 않는다
  assert.deepEqual(qa({ written: '2030-01-08' }), T('오늘'));
  // ③ 값 날짜(기준일과 달라도)
  assert.deepEqual(qa({ date: '2030-01-04', hasWhy: true, written: '2030-01-04' }), T('1월 4일'));
  // ② 날짜 모름 / 글이 있는데 글 날짜 모름
  assert.deepEqual(qa({ date: undefined }), U);
  assert.deepEqual(qa({ hasWhy: true, written: undefined }), U);
  assert.deepEqual(qa({ hasWhy: true, written: { a: 1 } }), U);
  for (const w of [a, U]) for (const v of Object.values(w)) assert.ok(!v.includes('오늘'), v);
  // ④ 같은 날: 값 날짜로 정한다
  assert.deepEqual(qa({ hasWhy: true, written: D }), T('오늘'));
  assert.deepEqual(quoteWords({ date: D, asOf: D, hasWhy: true, written: D, nowMs: KST_0000 }), T('1월 10일'));
});

test('quoteWords: 값 날짜가 기준일과 다르면 앞뒤 모두 값 날짜', () => {
  assert.deepEqual(qa({ date: '2030-01-09', asOf: D }), T('1월 9일')); // 값이 앞
  assert.deepEqual(qa({ date: '2030-01-11', asOf: D }), T('1월 11일')); // 값이 뒤 — 한국 오늘(10일)보다 뒤라 오늘이 아니다
  assert.deepEqual(qa({ date: D, asOf: '2030-01-09' }), T('오늘')); // 기준일이 달라도 값이 한국 오늘이면 오늘
  assert.deepEqual(qa({ date: D, nowMs: KST_0000 }), T('1월 10일'));
});

test('quoteWords: 값 날짜를 모르면 날짜 모름, 기준일을 몰라도 값 날짜를 알면 그 날짜', () => {
  for (const bad of ['—', null, undefined, '', '   ', '2030-02-30']) {
    assert.deepEqual(qa({ date: bad }), U, String(bad));
    assert.deepEqual(qa({ date: bad, hasWhy: true, written: D }), U, String(bad));
  }
  assert.deepEqual(qa({ asOf: '—' }), T('오늘'));
  assert.deepEqual(qa({ asOf: '—', date: '2030-01-04' }), T('1월 4일'));
});

test('noWhyText: 물은 날짜가 값 날짜와 같으면 이유 없음, 아니면 작성 전', () => {
  assert.equal(noWhyText('2030-01-09', '2030-01-09'), '뚜렷한 이유 없음');
  assert.equal(noWhyText('2030-01-09', '2030-01-08'), '작성 전. 다음 브리핑 때 작성');
  for (const w of [undefined, null, '', { a: 1 }]) assert.equal(noWhyText('2030-01-09', w), '작성 전. 다음 브리핑 때 작성');
  for (const d of [undefined, null, '']) assert.equal(noWhyText(d, d), '작성 전. 다음 브리핑 때 작성'); // 값 날짜를 모르면 작성 전
  assert.ok(!read('app/indicator/[id]/page.tsx').includes('근거를 찾지 못했습니다'));
});

test('종목 화면 글 제목은 하나(왜 움직였나)', () => {
  const stock = read('app/stock/[code]/page.tsx');
  assert.ok(stock.includes("['왜 움직였나', writtenLabel(why.askedAt)]") && !stock.includes('왜 올랐나') && !stock.includes('왜 내렸나'));
});

test('화면 원문: 새 함수 사용', () => {
  const home = read('app/page.tsx');
  for (const f of ['withDay(', 'changeNote(', 'quoteDay(', 'dayText(']) assert.ok(home.includes(f), f);
  assert.ok(!home.includes('{W.change}'));
  const ind = read('app/indicator/[id]/page.tsx');
  for (const f of ['withDay(', 'quoteWords(']) assert.ok(ind.includes(f), f);
  for (const gone of ['W.up', 'W.down', 'W.flat', '} 발표`']) assert.ok(!ind.includes(gone), gone);
});

test('changeText를 쓰는 화면은 모두 quoteDay·withDay를 쓴다', () => {
  const walk = (dir) => readdirSync(new URL(`../${dir}`, import.meta.url), { withFileTypes: true }).flatMap((e) => (e.isDirectory() ? walk(`${dir}/${e.name}`) : e.name.endsWith('.tsx') ? [`${dir}/${e.name}`] : []));
  const hits = [...walk('app'), ...walk('components')].filter((f) => read(f).includes('changeText'));
  assert.ok(hits.length >= 1);
  for (const f of hits) assert.ok(/quoteDay\(|withDay\(/.test(read(f)), f);
});

// ── gapNotes: 값이 없는 날의 까닭. 달력 쪽(quant/snapshot.py gap_day)이 만드는 gap 칸을 가짜 달력으로 흉내 낸다.
const CLOSED = { US: { '2026-12-25': '성탄절', '2027-01-01': '신정', '2027-01-18': '마틴 루서 킹의 날' }, KR: { '2026-12-25': '성탄절', '2026-12-31': '연말', '2027-01-01': '신정', '2027-12-31': '연말' } };
const weekend = (d) => [0, 6].includes(new Date(`${d}T00:00:00Z`).getUTCDay());
const nextKr = (d) => { let x = d; while (weekend(x) || CLOSED.KR[x]) x = addDays(x, 1); return x; };
function fakeGap(market, last, n = 14) {
  return Array.from({ length: n }, (_, i) => {
    const date = addDays(last, i + 1);
    if (weekend(date)) return { date, closed: '주말' };
    if (CLOSED[market][date]) return { date, closed: CLOSED[market][date] };
    const due = market === 'US' ? addDays(date, 1) : nextKr(addDays(date, 1));
    return date >= '2028' || due >= '2028' ? { date } : { date, due }; // 달력에 없는 해는 모름
  });
}
const gapOf = (us, kr) => ({ US: us && fakeGap('US', us), KR: kr && fakeGap('KR', kr) });
const kst = (iso) => Date.parse(`${iso}:00+09:00`); // 한국 시각 'YYYY-MM-DDTHH:MM'
import { addDays } from '../lib/streak.ts';

test('gapNotes 성탄절: 미국 12-24, 한국 12-23', () => {
  const g = gapOf('2026-12-24', '2026-12-23');
  assert.deepEqual(gapNotes(g, kst('2026-12-27T13:00')), ['미국 25일 성탄절, 26~27일 주말 휴장', '한국 24일 값 28일 예정, 25일 성탄절, 26~27일 주말 휴장']);
  assert.equal(gapNotes(g, kst('2026-12-28T10:00'))[1], '한국 24일 값 오늘 예정, 25일 성탄절, 26~27일 주말 휴장');
  // 28일 밤 한국 12-24가 오면 두 나라가 같은 글 한 줄
  assert.deepEqual(gapNotes(gapOf('2026-12-24', '2026-12-24'), kst('2026-12-28T23:00')), ['미국·한국 25일 성탄절, 26~27일 주말 휴장']);
  // 29일 밤 두 나라 12-28이 오면 줄이 없다
  assert.deepEqual(gapNotes(gapOf('2026-12-28', '2026-12-28'), kst('2026-12-29T23:00')), []);
});

test('gapNotes 늦음: 미국 12-24, 한국 12-28에서 미국 12-28 값이 안 옴 · 하루는 오전 6시에 바뀐다', () => {
  const g = gapOf('2026-12-24', '2026-12-28');
  assert.deepEqual(gapNotes(g, kst('2026-12-30T02:00')), ['미국 25일 성탄절, 26~27일 주말 휴장, 28일 값 오늘 예정']);
  assert.deepEqual(gapNotes(g, kst('2026-12-30T10:00')), ['미국 25일 성탄절, 26~27일 주말 휴장, 28일 값 늦음, 29일 값 오늘 예정', '한국 29일 값 오늘 예정']);
});

test('gapNotes 달이 바뀌거나 한 나라만 쉼', () => {
  assert.deepEqual(gapNotes(gapOf('2026-12-31', '2026-12-30'), kst('2027-01-02T10:00')), ['미국 1월 1일 신정, 2일 주말 휴장', '한국 31일 연말, 1월 1일 신정, 2일 주말 휴장']);
  assert.deepEqual(gapNotes(gapOf('2027-01-15', '2027-01-15'), kst('2027-01-19T10:00')), ['미국 16~17일 주말, 18일 마틴 루서 킹의 날 휴장', '한국 16~17일 주말 휴장, 18일 값 오늘 예정']);
  assert.deepEqual(gapNotes(gapOf('2027-01-14', '2027-01-14'), kst('2027-01-16T10:00')), ['미국 15일 값 오늘 예정, 16일 주말 휴장', '한국 15일 값 18일 예정, 16일 주말 휴장']);
});

test('gapNotes 없을 때: 이상한 값은 그 나라 줄만 빠지고 멈추지 않는다 · 달력 밖은 모름', () => {
  const now = kst('2026-12-27T13:00');
  for (const bad of [undefined, null, [], 'x', 5, {}, { US: null, KR: null }, { US: 'x', KR: {} }]) assert.deepEqual(gapNotes(bad, now), [], String(bad));
  const g = gapOf('2026-12-24', '2026-12-23');
  assert.deepEqual(gapNotes({ US: [{ date: '2026-12-30x' }], KR: g.KR }, now), ['한국 24일 값 28일 예정, 25일 성탄절, 26~27일 주말 휴장']); // 날짜가 이상한 칸 → 미국만 빠짐
  assert.deepEqual(gapNotes({ US: [null, 3], KR: g.KR }, now).length, 1);
  for (const badNow of [NaN, Infinity, 'x', null, undefined, 9e15]) assert.deepEqual(gapNotes(g, badNow), [], String(badNow));
  assert.deepEqual(gapNotes(gapOf(null, '2027-12-29'), kst('2028-01-04T10:00')), ['한국 30일 까닭 모름, 31일 연말, 1월 1~2일 주말 휴장, 3일 까닭 모름']);
});

/** 글자 안(' " `)의 //·/*는 주석으로 보지 않고, 주석(// 와 /* *​/)만 뺀다. */
function stripComments(src) {
  let out = '';
  for (let i = 0; i < src.length;) {
    const c = src[i];
    const n = src[i + 1];
    if (c === '/' && n === '/') { while (i < src.length && src[i] !== '\n') i += 1; continue; }
    if (c === '/' && n === '*') { const e = src.indexOf('*/', i + 2); i = e < 0 ? src.length : e + 2; continue; }
    if (c === "'" || c === '"' || c === '`') {
      let j = i + 1;
      while (j < src.length && src[j] !== c && !(c !== '`' && src[j] === '\n')) j += src[j] === '\\' ? 2 : 1;
      out += src.slice(i, j + 1);
      i = j + 1;
      continue;
    }
    out += c;
    i += 1;
  }
  return out;
}

const TODAY_ALLOWED = { 'components/ui.tsx': 1, 'app/data/page.tsx': 1, 'lib/briefAge.ts': 99 };
const count = (s) => s.split('오늘').length - 1;
/** files: { 경로: 글자 } → 목록 밖이거나 개수가 넘는 파일 이름 */
function todayViolations(files) {
  return Object.entries(files).filter(([f, src]) => count(stripComments(src)) > (TODAY_ALLOWED[f] ?? 0)).map(([f]) => f);
}

test('stripComments: 글자 안 //는 주석이 아니다', () => {
  assert.equal(count(stripComments("const a = 'https://x.test/오늘'; // 오늘")), 1);
  assert.equal(count(stripComments('const a = "http://x" + "오늘"; /* 오늘 */ // 오늘')), 1);
  assert.equal(count(stripComments('const a = `https://x ${1}`; /* 오늘\n오늘 */')), 0);
  assert.equal(count(stripComments('/* 오늘 */ x // 오늘\n오늘')), 1);
});

test('재발 방지: 가짜 입력', () => {
  assert.deepEqual(todayViolations({ 'app/x/page.tsx': "const t = '오늘 변화';" }), ['app/x/page.tsx']);
  assert.deepEqual(todayViolations({ 'app/x/page.tsx': '// 오늘 변화\n/* 오늘 */ const t = 1;' }), []);
  assert.deepEqual(todayViolations({ 'app/x/page.tsx': "const u = 'https://a.test'; const t = '오늘 변화';" }), ['app/x/page.tsx']);
  assert.deepEqual(todayViolations({ 'components/ui.tsx': '<a>오늘</a>' }), []);
  assert.deepEqual(todayViolations({ 'components/ui.tsx': '<a>오늘</a><b>오늘</b>' }), ['components/ui.tsx']);
});

test('재발 방지: app·components·lib 전체에서 화면 글의 오늘은 정해진 곳뿐', () => {
  const walk = (dir) => readdirSync(new URL(`../${dir}`, import.meta.url), { withFileTypes: true }).flatMap((e) => (e.isDirectory() ? walk(`${dir}/${e.name}`) : /\.tsx?$/.test(e.name) && !e.name.endsWith('.d.ts') ? [`${dir}/${e.name}`] : []));
  const paths = ['app', 'components', 'lib'].flatMap(walk);
  assert.ok(paths.length > 30 && paths.includes('lib/briefAge.ts') && paths.includes('app/page.tsx'));
  const files = Object.fromEntries(paths.map((p) => [p, read(p)]));
  assert.deepEqual(todayViolations(files), []);
  assert.equal(count(stripComments(files['components/ui.tsx'])), 1);
  assert.equal(count(stripComments(files['app/data/page.tsx'])), 1);
});

// ── briefState: 미국 시세 늦음을 gapNotes와 같은 판단 하나로 정한다.
const usOnly = (last) => ({ US: fakeGap('US', last), KR: null });

test('briefState 하루 늦음: 기준일 12-24, 12-28 값이 29일 밤에 안 옴 · 30일 오전 6시부터', () => {
  const g = usOnly('2026-12-24');
  assert.equal(briefState('2026-12-24', g, kst('2026-12-30T05:59')), 'ok');
  assert.equal(briefState('2026-12-24', g, kst('2026-12-30T06:00')), 'stale');
  assert.equal(briefState('2026-12-24', g, kst('2026-12-30T10:00')), 'stale');
  assert.equal(briefState('2026-12-28', usOnly('2026-12-28'), kst('2026-12-30T10:00')), 'ok'); // 값이 오면 사라짐
  assert.equal(staleNote('stale', '2026-12-24'), '미국 시세 늦음. 아래 값과 글은 12월 24일 기준');
});

test('briefState 휴장은 늦음이 아님: 2001-09 특별 휴장과 2026-12-25~29', () => {
  const d = (date, more) => ({ date, ...more });
  const sp = { closed: '특별 휴장' }, wk = { closed: '주말' };
  const g911 = { US: [d('2001-09-11', sp), d('2001-09-12', sp), d('2001-09-13', sp), d('2001-09-14', sp), d('2001-09-15', wk), d('2001-09-16', wk), d('2001-09-17', { due: '2001-09-18' })] };
  assert.equal(briefState('2001-09-10', g911, kst('2001-09-17T14:00')), 'ok');
  assert.equal(briefState('2001-09-10', g911, kst('2001-09-18T10:00')), 'ok');
  for (const t of ['2026-12-25T10:00', '2026-12-27T13:00', '2026-12-28T10:00', '2026-12-29T10:00']) assert.equal(briefState('2026-12-24', usOnly('2026-12-24'), kst(t)), 'ok', t);
});

test('briefState 없을 때: gap이 없거나 틀리면 모름, 옛 줄은 늦음, 달력 밖 해는 모름', () => {
  const now = kst('2026-12-27T13:00');
  for (const bad of [undefined, null, {}, [], 'x', { US: null }, { US: [] }, { US: 'x' }, { US: [{ date: 'x' }] }, { KR: fakeGap('KR', '2026-12-24') }]) assert.equal(briefState('2026-12-24', bad, now), 'unknown', JSON.stringify(bad));
  assert.equal(briefState('2026-12-01', usOnly('2026-12-01'), now), 'stale'); // 14일치가 모두 지난 아주 옛 줄
  const out = usOnly('2027-12-31'); // 2028년 칸은 들어올 날을 모름
  assert.equal(briefState('2027-12-31', out, kst('2028-01-05T10:00')), 'unknown');
  assert.ok(gapNotes(out, kst('2028-01-05T10:00'))[0].includes('까닭 모름'));
  const mixed = { US: [{ date: '2026-12-28', due: '2026-12-29' }, { date: '2026-12-29' }] }; // 늦은 날과 모름이 같이 있으면 늦음이 먼저
  assert.equal(briefState('2026-12-27', mixed, kst('2026-12-31T10:00')), 'stale');
  assert.equal(staleNote('unknown', '2026-12-24'), '시세가 최신인지 모름. 아래 값은 최신 아닐 수 있음');
});

test('briefState 기준일·시각이 이상하면 모름', () => {
  const g = usOnly('2026-12-24');
  const now = kst('2026-12-30T10:00');
  for (const bad of ['—', '', null, undefined, 20261224, '2026-02-30', '2027-01-01']) assert.equal(briefState(bad, g, now), 'unknown', String(bad));
  for (const n of [NaN, Infinity, 1e300, '2026', null, undefined]) assert.equal(briefState('2026-12-24', g, n), 'unknown', String(n));
});

test('briefState 그대로: 한국 gap은 보지 않고, 줄의 값 늦음과 같은 때 stale', () => {
  const lateKr = { US: fakeGap('US', '2026-12-28'), KR: fakeGap('KR', '2026-12-23') };
  assert.equal(briefState('2026-12-28', lateKr, kst('2026-12-30T10:00')), 'ok');
  assert.ok(gapNotes(lateKr, kst('2026-12-30T10:00')).some((t) => t.startsWith('한국') && t.includes('값 늦음')));
  const g = usOnly('2026-12-24');
  for (const t of ['2026-12-29T10:00', '2026-12-30T05:59', '2026-12-30T06:00', '2026-12-31T10:00']) {
    assert.equal(briefState('2026-12-24', g, kst(t)) === 'stale', gapNotes(g, kst(t)).some((x) => x.includes('값 늦음')), t);
  }
});
