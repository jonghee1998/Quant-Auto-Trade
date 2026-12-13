// 완료 근거 검사(evidenceProblems):
// - 이 검사는 형식만 본다. 번호가 실제 해당 기록인지는 PM이 실행·PR 기록을 열어 확인한다.
// - 근거 필드 형식: note를 ' · '로 나누고 앞뒤 공백을 지운 독립 필드 하나가 아래 형식과
//   처음부터 끝까지 일치해야 한다(부분 일치·뒤에 붙은 글은 인정하지 않는다).
//   0.7 '토큰 인증 실행 <Actions 실행 번호 5자리 이상>'
//   0.8 'BOT_PAT PR #<번호>'
//   0.9 'Codex 리뷰 PR #<번호>' 와 'codex-login 실행 <실행 번호 5자리 이상>' 둘 다
// - done 항목 note의 어느 필드에든 '실패'·'예시'·'미확인'이 있으면 근거가 있어도 실패다.
// - 0.7·0.8·0.9 항목이 setup에 없으면 상태와 관계없이 실패한다.
// - todo·doing·na 항목은 검사하지 않는다. phase 0이 done이면 setup 전부가 done 또는 na여야 한다.
// - 0.18 항목이 setup에 없으면 phase 0 상태와 관계없이 늘 실패한다. phase 0이 진행 중이면 0.18이
//   todo·doing일 때만 note에 0.18을 요구하고, 0.18이 done이면 '남은 것:'에서 빼야 한다(remainingNoteProblems).
// - setup id 0.1~0.20 중 하나라도 없으면 phase 0 상태와 관계없이 실패, 목록 밖 id는 누락 판정에서만 무시(phase 0 done이면 done/na여야 함), 중복 id는 실패, setup이 배열이 아니면 빈 목록으로 취급.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const r = JSON.parse(readFileSync(new URL('../docs/roadmap.json', import.meta.url), 'utf8'));
const STATUS = new Set(['todo', 'doing', 'done', 'na']);

test('roadmap.json: setup·phases 항목 형식과 상태 값', () => {
  assert.equal(r.version, 1);
  for (const list of [r.setup, r.phases]) {
    assert.ok(Array.isArray(list) && list.length > 0);
    for (const p of list) {
      assert.equal(typeof p.id, 'string');
      assert.equal(typeof p.title, 'string');
      assert.ok(STATUS.has(p.status), `${p.id} status ${p.status}`);
    }
  }
  assert.deepEqual(r.phases.map((p) => p.id), ['0', '1', '2', '3', '4', '5', '6', '7']);
});

// 배포 대상은 Cloudflare Workers(deploy-cf.yml). 0.13의 status는 사람이 운영 배포 확인 뒤 바꾸므로 단언하지 않는다.
test('배포 대상: roadmap 0.13은 Workers 배포이고 문서에 Vercel이 남지 않는다', () => {
  const s = r.setup.find((x) => x.id === '0.13');
  assert.ok(s, 'docs/roadmap.json: setup에 id 0.13 항목이 없다');
  assert.match(s.title, /Workers/, `docs/roadmap.json: 0.13 title "${s.title}"에 Workers가 없다`);
  for (const f of ['docs/roadmap.json', 'docs/PROJECT_PLAN.md', 'CLAUDE.md']) {
    const text = readFileSync(new URL(`../${f}`, import.meta.url), 'utf8');
    assert.doesNotMatch(text, /vercel/i, `${f}에 Vercel 문구가 남아 있다`);
  }
});

const EVIDENCE = {
  '0.7': [[/^토큰 인증 실행 \d{5,}$/, '토큰 인증 실행 근거 없음']],
  '0.8': [[/^BOT_PAT PR #\d+$/, 'BOT_PAT PR 근거 없음']],
  '0.9': [
    [/^Codex 리뷰 PR #\d+$/, 'Codex 리뷰 PR 근거 없음'],
    [/^codex-login 실행 \d{5,}$/, 'codex-login 실행 근거 없음'],
  ],
};
const BAD_MARK = /실패|예시|미확인/;
const REQUIRED_SETUP_IDS = [
  '0.1', '0.2', '0.3', '0.4', '0.5', '0.6', '0.7', '0.8', '0.9', '0.10',
  '0.11', '0.12', '0.13', '0.14', '0.15', '0.16', '0.17', '0.18', '0.19', '0.20',
];
// 누락을 기존 문구('<id>: 항목 없음'·'phase 0: setup 0.18 항목 없음')로 이미 잡는 id
const ALREADY_CHECKED_IDS = new Set(['0.7', '0.8', '0.9', '0.18']);

// roadmap 객체 → 문제 문구 배열(빈 배열이면 통과)
export function evidenceProblems(roadmap) {
  const out = [];
  const setup = Array.isArray(roadmap?.setup) ? roadmap.setup : [];
  const p0 = (roadmap?.phases ?? []).find((p) => p.id === '0');
  const s018 = setup.find((s) => s.id === '0.18');
  if (!p0) out.push('phase 0: 항목 없음');
  if (!s018) out.push('phase 0: setup 0.18 항목 없음');
  if (p0) {
    if (p0.status !== 'done') {
      if (s018 && s018.status !== 'done' && s018.status !== 'na' && !String(p0.note ?? '').includes('0.18')) {
        out.push('phase 0: note에 0.18 남은 일 표시가 없음');
      }
    } else {
      for (const s of setup) {
        if (s.status !== 'done' && s.status !== 'na') out.push(`${s.id}: phase 0이 done인데 ${s.status}로 남음`);
      }
    }
  }
  for (const [id, rules] of Object.entries(EVIDENCE)) {
    const s = setup.find((x) => x.id === id);
    if (!s) {
      out.push(`${id}: 항목 없음`);
      continue;
    }
    if (s.status !== 'done') continue;
    const fields = String(s.note ?? '').split(' · ').map((f) => f.trim());
    for (const [re, why] of rules) {
      if (!fields.some((f) => re.test(f))) out.push(`${id}: ${why}`);
    }
    if (fields.some((f) => BAD_MARK.test(f))) out.push(`${id}: 확인 실패·예시 표시가 있음`);
  }
  // 필수 setup id 누락·중복(0.7~0.9·0.18의 누락은 위에서 이미 기존 문구로 잡는다)
  for (const id of REQUIRED_SETUP_IDS) {
    const n = setup.filter((s) => s?.id === id).length;
    if (n === 0 && !ALREADY_CHECKED_IDS.has(id)) out.push(`${id}: setup 항목 없음`);
    if (n > 1) out.push(`${id}: setup 항목 중복`);
  }
  return out;
}

const P0_OK = { id: '0', title: 't', status: 'doing', note: '남은 것: 0.18 보안 검증' };
// opts.no018: true면 setup에서 0.18 항목을 뺀다(기본은 todo 0.18 포함)
const fake = (items, p0 = P0_OK, opts = {}) => ({
  version: 1,
  phases: [p0],
  setup: REQUIRED_SETUP_IDS.filter((id) => !(opts.no018 && id === '0.18')).map((id) => ({
    id,
    title: 't',
    status: ALREADY_CHECKED_IDS.has(id) ? 'todo' : 'done',
    note: '',
    ...(items[id] ?? {}),
  })),
});
const done = (note) => ({ status: 'done', note });
const P0_DONE = { ...P0_OK, status: 'done', note: '완료' };
const EV_DONE = {
  '0.7': done('토큰 인증 실행 99999'),
  '0.8': done('BOT_PAT PR #999'),
  '0.9': done('Codex 리뷰 PR #999 · codex-login 실행 99999'),
};

test('완료 근거 검사: 경계 경우 ①~㉓', () => {
  const cases = [
    ['① phase 0 done + setup todo', fake({}, { ...P0_OK, status: 'done' }), false],
    ['② 0.8 done 근거 없음', fake({ '0.8': done('BOT_PAT 등록') }), false],
    ['③ 0.8 done 근거 있음', fake({ '0.8': done('BOT_PAT 등록 · BOT_PAT PR #999') }), true],
    ['④ 0.8 done 유형 없는 #999', fake({ '0.8': done('BOT_PAT 등록 · #999') }), false],
    ['⑤ 0.7 done run만', fake({ '0.7': done('토큰 등록 · run') }), false],
    ['⑥ 0.9 done codex-login 없음', fake({ '0.9': done('Codex 리뷰 PR #999') }), false],
    ['⑦ 0.9 done 둘 다', fake({ '0.9': done('Codex 리뷰 PR #999 · codex-login 실행 99999') }), true],
    ['⑧ 전부 todo', fake({}), true],
    ['⑨ 0.8 근거 뒤에 글 붙음', fake({ '0.8': done('BOT_PAT PR #999 확인 실패') }), false],
    ['⑩ 0.8 예시로 사용', fake({ '0.8': done('BOT_PAT PR #999를 예시로 사용') }), false],
    ['⑪ 0.8 근거 + 확인 실패 필드', fake({ '0.8': done('BOT_PAT PR #999 · 확인 실패') }), false],
    ['⑫ 0.7 근거 + 예시 필드', fake({ '0.7': done('토큰 인증 실행 99999 · 예시') }), false],
  ];
  for (const [name, rm, ok] of cases) {
    const probs = evidenceProblems(rm);
    if (ok) assert.deepEqual(probs, [], `${name}: 통과해야 하는데 ${probs.join(', ')}`);
    else assert.ok(probs.length > 0, `${name}: 실패해야 하는데 통과`);
  }
  // 실패 메시지에 항목 id와 이유가 들어간다
  assert.ok(evidenceProblems(cases[0][1]).includes('0.7: phase 0이 done인데 todo로 남음'));
  assert.ok(evidenceProblems(cases[1][1]).includes('0.8: BOT_PAT PR 근거 없음'));
  assert.ok(evidenceProblems(cases[3][1]).includes('0.8: BOT_PAT PR 근거 없음'));
  assert.ok(evidenceProblems(cases[4][1]).includes('0.7: 토큰 인증 실행 근거 없음'));
  assert.ok(evidenceProblems(cases[5][1]).includes('0.9: codex-login 실행 근거 없음'));
  assert.ok(evidenceProblems(cases[8][1]).includes('0.8: BOT_PAT PR 근거 없음'));
  assert.ok(evidenceProblems(cases[9][1]).includes('0.8: BOT_PAT PR 근거 없음'));
  assert.deepEqual(evidenceProblems(cases[10][1]), ['0.8: 확인 실패·예시 표시가 있음']);
  assert.deepEqual(evidenceProblems(cases[11][1]), ['0.7: 확인 실패·예시 표시가 있음']);
  // ⑭ phase 0 doing + note에 0.18이 없으면 실패
  assert.deepEqual(evidenceProblems(fake({}, { ...P0_OK, note: '남은 것 없음' })), [
    'phase 0: note에 0.18 남은 일 표시가 없음',
  ]);
  // ⑬ phase 0 done + 0.7~0.9 근거 done + 0.18 done + note에 0.18 없음
  assert.deepEqual(evidenceProblems(fake({ ...EV_DONE, '0.18': done('완료') }, P0_DONE)), []);
  // ⑮ phase 0 done + 0.18 doing
  assert.ok(
    evidenceProblems(fake({ ...EV_DONE, '0.18': { status: 'doing' } }, P0_DONE)).includes(
      '0.18: phase 0이 done인데 doing로 남음',
    ),
  );
  // ⑯ phase 0 done + 0.18 항목 없음
  assert.ok(
    evidenceProblems(fake(EV_DONE, P0_DONE, { no018: true })).includes('phase 0: setup 0.18 항목 없음'),
  );
  // ⑰ phase 0 doing + 0.18 항목 없음
  assert.ok(evidenceProblems(fake({}, P0_OK, { no018: true })).includes('phase 0: setup 0.18 항목 없음'));
  const rem = (status, note) => fake({ '0.18': status }, { ...P0_OK, note });
  // ⑱ 0.18 doing + note에 0.18 없음
  assert.deepEqual(evidenceProblems(rem({ status: 'doing' }, '남은 것: 인증 확인(0.7~0.9)')), [
    'phase 0: note에 0.18 남은 일 표시가 없음',
  ]);
  // ⑲ 0.18 done + note에 0.18 없음 → 두 검사 모두 통과
  const r19 = rem(done('완료'), '남은 것: 인증 확인(0.7~0.9)');
  assert.deepEqual(evidenceProblems(r19), []);
  assert.deepEqual(remainingNoteProblems(r19), []);
  // ⑳ 0.18 done + note에 0.18 → remainingNoteProblems만 잡음
  const r20 = rem(done('완료'), '남은 것: 0.18 보안 검증');
  assert.deepEqual(evidenceProblems(r20), []);
  assert.deepEqual(remainingNoteProblems(r20), ['0.18: done인데 phase 0 남은 것에 0.18']);
  // ㉑ 0.18 na
  assert.deepEqual(evidenceProblems(rem({ status: 'na' }, '남은 것: 인증 확인(0.7~0.9)')), []);
  // ㉒ 0.18 todo + note에 0.18
  assert.deepEqual(evidenceProblems(rem({ status: 'todo' }, '남은 것: 0.18 보안 검증')), []);
  // ㉓ 빈 객체
  const p23 = evidenceProblems({});
  assert.ok(p23.includes('phase 0: 항목 없음') && p23.includes('phase 0: setup 0.18 항목 없음'), p23.join(', '));
});

// setup에서 id 하나를 뺀 합성 로드맵
const without = (rm, id) => ({ ...rm, setup: rm.setup.filter((s) => s.id !== id) });

test('완료 근거 검사: setup에 0.7·0.8·0.9 항목이 없으면 상태와 무관하게 실패', () => {
  assert.deepEqual(evidenceProblems(without(fake({}), '0.7')), ['0.7: 항목 없음']);
  assert.deepEqual(evidenceProblems(without(fake({}), '0.8')), ['0.8: 항목 없음']);
  const d = evidenceProblems(without(fake({ ...EV_DONE, '0.18': done('완료') }, P0_DONE), '0.9'));
  assert.ok(d.includes('0.9: 항목 없음'), d.join(', '));
  let probs;
  assert.doesNotThrow(() => {
    probs = evidenceProblems({});
  });
  for (const id of ['0.7', '0.8', '0.9']) assert.ok(probs.includes(`${id}: 항목 없음`), `${id} 누락`);
  assert.doesNotThrow(() => evidenceProblems({ setup: [] }));
});

test('완료 검사: setup 필수 id 누락', () => {
  const full = () => fake({ ...EV_DONE, '0.18': done('완료') }, P0_DONE);
  const add = (rm, item) => ({ ...rm, setup: [...rm.setup, item] });
  const setStatus = (rm, id, status) => ({
    ...rm,
    setup: rm.setup.map((s) => (s.id === id ? { ...s, status } : s)),
  });
  // (a)
  assert.deepEqual(evidenceProblems(full()), []);
  // (b)(c)
  assert.ok(evidenceProblems(without(full(), '0.14')).includes('0.14: setup 항목 없음'));
  assert.ok(evidenceProblems(without(full(), '0.13')).includes('0.13: setup 항목 없음'));
  // (d)(e)(f): phase 0 doing
  const open = () => fake({}, P0_OK);
  assert.ok(evidenceProblems(without(open(), '0.1')).includes('0.1: setup 항목 없음'));
  assert.ok(evidenceProblems(without(open(), '0.20')).includes('0.20: setup 항목 없음'));
  const p10 = evidenceProblems(without(open(), '0.10'));
  assert.ok(p10.includes('0.10: setup 항목 없음'), p10.join(', '));
  assert.ok(!p10.includes('0.1: setup 항목 없음'), p10.join(', '));
  // (g)(h)
  assert.ok(
    evidenceProblems(setStatus(full(), '0.14', 'doing')).includes('0.14: phase 0이 done인데 doing로 남음'),
  );
  assert.deepEqual(evidenceProblems(setStatus(full(), '0.14', 'na')), []);
  // (i)(i2): 목록 밖 id
  const extra = { id: '0.99', title: 't', status: 'done', note: '' };
  assert.deepEqual(evidenceProblems(add(full(), extra)), []);
  assert.ok(
    evidenceProblems(add(full(), { ...extra, status: 'doing' })).includes(
      '0.99: phase 0이 done인데 doing로 남음',
    ),
  );
  // (j)
  const dup = full();
  dup.setup.push({ ...dup.setup.find((s) => s.id === '0.14') });
  assert.ok(evidenceProblems(dup).includes('0.14: setup 항목 중복'));
  // (k): 실제 로드맵에서 0.14를 지우고 phase 0을 done으로
  const real = structuredClone(r);
  real.setup = real.setup.filter((s) => s.id !== '0.14');
  real.phases.find((p) => p.id === '0').status = 'done';
  const pk = evidenceProblems(real);
  assert.ok(pk.length > 0 && pk.includes('0.14: setup 항목 없음'), pk.join(', '));
  // (l): setup이 배열이 아니어도 예외 없음
  for (const rm of [{ setup: {} }, { setup: 'invalid' }, { setup: null }, { setup: [] }, {}]) {
    let probs;
    assert.doesNotThrow(() => {
      probs = evidenceProblems(rm);
    });
    assert.ok(probs.includes('0.1: setup 항목 없음'), probs.join(', '));
    assert.ok(probs.includes('0.20: setup 항목 없음'), probs.join(', '));
  }
});

test('roadmap.json: phase 0이 done이면 setup 전부 done 또는 na', () => {
  const p0 = r.phases.find((p) => p.id === '0');
  assert.ok(p0, 'phases에 id 0 항목이 없다');
  if (p0.status !== 'done') return;
  const left = r.setup.filter((s) => s.status !== 'done' && s.status !== 'na').map((s) => `${s.id}(${s.status})`);
  assert.deepEqual(left, [], `phase 0이 done인데 남은 setup: ${left.join(', ')}`);
});

test('roadmap.json: setup 0.7·0.8·0.9 중 done 항목은 note에 항목별 근거 필드가 있다', () => {
  const probs = evidenceProblems(r).filter((m) => /^0\.[789]:/.test(m));
  assert.deepEqual(probs, [], probs.join('\n'));
});

// 엔진 표기 검사(engineNoteProblems): setup 0.5 note는 허브 엔진 @engine-stable 호출 구조를 적고,
// 옛 고정 버전 표기('엔진 2.9.0' 같은 것)와 삭제된 옛 복사본 경로 문구는 쓰지 않는다.
const ENGINE_VERSION = /엔진 \d+\.\d+\.\d+/;
const OLD_ENGINE_PATH = 'scripts/orch/';

// roadmap 객체 → 문제 문구 배열(빈 배열이면 통과)
export function engineNoteProblems(roadmap) {
  const s = (roadmap?.setup ?? []).find((x) => x.id === '0.5');
  if (!s) return ['0.5: 항목 없음'];
  const note = String(s.note ?? '');
  const out = [];
  if (!note.includes('engine-stable')) out.push('0.5: note에 engine-stable 호출 표기가 없음');
  if (ENGINE_VERSION.test(note)) out.push('0.5: note에 옛 고정 엔진 버전 표기가 있음');
  if (note.includes(OLD_ENGINE_PATH)) out.push('0.5: note에 삭제된 scripts/orch/ 경로 문구가 있음');
  return out;
}

const fake05 = (note) => ({ version: 1, phases: [], setup: [{ id: '0.5', title: 't', status: 'done', note }] });

test('엔진 표기 검사: 경계 경우 ①~⑥', () => {
  // ① engine-stable 포함·버전 없음
  assert.deepEqual(engineNoteProblems(fake05('허브 엔진을 @engine-stable 호출 파일로 부름')), []);
  // ② 옛 고정 버전 표기
  const p2 = engineNoteProblems(fake05('엔진 2.9.0(허브와 동일) · 스위치 관문·정합성 CI 포함'));
  assert.ok(p2.includes('0.5: note에 옛 고정 엔진 버전 표기가 있음'));
  assert.ok(p2.includes('0.5: note에 engine-stable 호출 표기가 없음'));
  // ③ engine-stable과 고정 버전이 같이 있음
  assert.deepEqual(engineNoteProblems(fake05('@engine-stable 호출 · 엔진 2.30.0')), [
    '0.5: note에 옛 고정 엔진 버전 표기가 있음',
  ]);
  // ④ 옛 경로 문구
  assert.deepEqual(engineNoteProblems(fake05('@engine-stable 호출 · 관문 scripts/orch/gate.mjs')), [
    '0.5: note에 삭제된 scripts/orch/ 경로 문구가 있음',
  ]);
  // ⑤ 0.5 항목 없음
  assert.deepEqual(engineNoteProblems({ version: 1, phases: [], setup: [{ id: '0.4', status: 'done' }] }), [
    '0.5: 항목 없음',
  ]);
  assert.deepEqual(engineNoteProblems({}), ['0.5: 항목 없음']);
  // ⑥ note 없음 → 예외 없이 실패
  let p6;
  assert.doesNotThrow(() => {
    p6 = engineNoteProblems(fake05(undefined));
  });
  assert.deepEqual(p6, ['0.5: note에 engine-stable 호출 표기가 없음']);
});

test('roadmap.json: setup 0.5 note가 @engine-stable 호출 구조를 적고 옛 표기가 없다', () => {
  assert.deepEqual(engineNoteProblems(r), []);
});

test('roadmap.json: setup에 0.18이 있고, 남은 일이면 phase 0 note에 0.18이 있으며, 두 검사가 빈 배열', () => {
  const p0 = r.phases.find((p) => p.id === '0');
  const s018 = r.setup.find((s) => s.id === '0.18');
  assert.ok(s018, 'setup에 0.18 항목이 없다');
  if (p0.status !== 'done' && s018.status !== 'done' && s018.status !== 'na') {
    assert.ok(p0.note.includes('0.18'), `phase 0 note "${p0.note}"에 0.18이 없다`);
  }
  assert.deepEqual(evidenceProblems(r), []);
  assert.deepEqual(remainingNoteProblems(r), []);
});

// phase 0 note의 '남은 것:' 뒤에 이미 done인 setup 항목의 낱말이 다시 적히지 않았는지 검사한다.
// 0.7~0.9는 evidenceProblems가 맡으므로 여기에 넣지 않는다.
const REMAIN_WORDS = {
  '0.4': ['main 규칙'],
  '0.13': ['Workers 배포'],
  '0.14': ['데이터 키'],
  '0.17': ['Neon'],
  '0.18': ['0.18'],
};
const REMAIN_MARK = '남은 것:';

// roadmap 객체 → 문제 문구 배열(빈 배열이면 통과)
export function remainingNoteProblems(roadmap) {
  const p0 = (roadmap?.phases ?? []).find((p) => p.id === '0');
  const note = String(p0?.note ?? '');
  const at = note.indexOf(REMAIN_MARK);
  if (at < 0) return [];
  const rest = note.slice(at + REMAIN_MARK.length);
  const out = [];
  for (const [id, words] of Object.entries(REMAIN_WORDS)) {
    const s = (roadmap?.setup ?? []).find((x) => x.id === id);
    if (!s || s.status !== 'done') continue;
    for (const w of words) if (rest.includes(w)) out.push(`${id}: done인데 phase 0 남은 것에 ${w}`);
  }
  return out;
}

const fakeRemain = (status, id, note) => ({
  version: 1,
  phases: [{ id: '0', title: 't', status: 'doing', note }],
  setup: [{ id, title: 't', status, note: '' }],
});

test('남은 것 재기재 검사: 경계 경우 ①~⑥', () => {
  // ① 0.4 done인데 남은 것에 main 규칙
  assert.deepEqual(remainingNoteProblems(fakeRemain('done', '0.4', '완료 · 남은 것: main 규칙, 인증')), [
    '0.4: done인데 phase 0 남은 것에 main 규칙',
  ]);
  // ② '남은 것:' 앞부분에만 있음
  assert.deepEqual(remainingNoteProblems(fakeRemain('done', '0.4', 'main 규칙 적용 · 남은 것: 인증')), []);
  // ③ todo면 보지 않음
  assert.deepEqual(remainingNoteProblems(fakeRemain('todo', '0.4', '남은 것: main 규칙')), []);
  // ④ 0.13 done + Workers 배포
  assert.deepEqual(remainingNoteProblems(fakeRemain('done', '0.13', '남은 것: Workers 배포')), [
    '0.13: done인데 phase 0 남은 것에 Workers 배포',
  ]);
  // ⑤ '남은 것:' 없음
  assert.deepEqual(remainingNoteProblems(fakeRemain('done', '0.4', 'main 규칙')), []);
  // ⑥ phase 0 없음·note 없음
  assert.doesNotThrow(() => remainingNoteProblems({ version: 1, phases: [], setup: [] }));
  assert.deepEqual(remainingNoteProblems({ version: 1, phases: [], setup: [] }), []);
  assert.deepEqual(remainingNoteProblems(fakeRemain('done', '0.4', undefined)), []);
});

test('roadmap.json: phase 0 남은 것에 이미 done인 항목이 다시 적히지 않았다', () => {
  assert.deepEqual(remainingNoteProblems(r), []);
});
