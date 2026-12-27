// AI 판정(lab-fable)이 DB와 실험실 화면까지 저절로 이어지는지 보는 검사(파일만 읽음).
// 계기(2026-12-24): 판정이 Issue 글에만 있어 이미 탈락한 테스트 6개가 화면에 '유망'으로 세어졌다.
// 확인·저장 단계가 빠지거나 자리가 바뀌거나 실패를 숨기면 실패한다. 판정 지시의 표를 코드가 실제로 읽는지는 tests/test_lab_verdict_prompt.py가 본다.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const FABLE = readFileSync('.github/workflows/lab-fable.yml', 'utf8');
const INGEST = readFileSync('.github/workflows/ingest.yml', 'utf8');
const HEADING = '## 테스트별 최종 판정';
const SAVE_RUN = /^        run: python scripts\/lab_verdicts\.py save$/m;   // 뒤에 '|| true' 같은 것이 붙지 않은 줄

/** 워크플로 글 두 개 → 끊긴 곳 목록(없으면 빈 배열). */
export function linkProblems(fable, ingest) {
  const out = [];
  const judge = fable.split(/^  design:$/m)[0];
  const prompt = /^          prompt: \|\n([\s\S]*?)^          claude_args:/m.exec(judge)?.[1] ?? '';
  if (!prompt.split('\n').some((l) => l.trim() === HEADING)) out.push('판정 지시에 표 제목이 없음');
  const post = judge.split(/^      - name: Post$/m)[1] ?? '';
  const at = ['bad=0; python3 scripts/lab_verdicts.py check .orch/LAB_JUDGE.md lab-results || bad=1', 'gh issue create ', 'if [ "$bad" != 0 ]; then'].map((s) => post.indexOf(s));
  if (at.some((i) => i < 0) || at[0] > at[1] || at[1] > at[2] || !/if \[ "\$bad" != 0 \]; then .*exit 1; fi/.test(post)) out.push('판정 글을 올리는 단계가 표를 확인하지 않음');
  // 단계나 작업에 continue-on-error가 붙으면 실패가 초록으로 숨는다(AI·사용량 기록 단계의 것은 원래 있는 것이라 보지 않는다)
  const jobHead = (yml, job) => yml.split(new RegExp(`^  ${job}:$`, 'm'))[1]?.split(/^    steps:$/m)[0] ?? 'continue-on-error';
  if ([post, jobHead(fable, 'judge')].some((s) => s.includes('continue-on-error'))) out.push('판정 표 확인 실패를 숨김');
  if (jobHead(ingest, 'ingest').includes('continue-on-error')) out.push('수집 작업의 실패를 숨김');
  const steps = ingest.split(/^(?=      - )/m);
  const find = (s) => steps.findIndex((x) => x.includes(s));
  const [migrate, collect, snap, save] = ['db/migrations/*.sql', 'python -m quant.ingest.run', 'python -m quant.snapshot', 'python scripts/lab_verdicts.py save'].map(find);
  if (save < 0) out.push('수집에 판정 저장 단계가 없음');
  else {
    // 판정 글 하나가 틀려도 수집·요약은 이미 끝나 있어야 하고, 앞이 실패해도 판정은 저장한다
    if (!(migrate >= 0 && migrate < collect && collect < snap && snap < save)) out.push('판정 저장이 표 만들기·수집·요약 뒤가 아님');
    if (!/^        if: \$\{\{ !cancelled\(\) \}\}$/m.test(steps[save])) out.push('앞 단계가 실패하면 판정 저장이 건너뜀');
    if (!steps[save].includes('DATABASE_URL: ${{ secrets.DATABASE_URL }}') || !steps[save].includes('GH_TOKEN: ${{ github.token }}')) out.push('판정 저장에 필요한 값이 없음');
    if (/continue-on-error/.test(steps[save]) || !SAVE_RUN.test(steps[save])) out.push('판정 저장 실패를 숨김');
  }
  return out;
}

/** 파일 안의 모든 permissions 줄과 그 아래 값. */
const permissionsOf = (yml) => (yml.match(/^ *permissions:.*\n(?: +[a-z-]+: (?:read|write|none)\n)*/gm) ?? []).join('').trimEnd().split('\n');

test('판정 지시 → 표 확인 → 수집 때 DB 저장이 이어져 있다', () => {
  assert.deepEqual(linkProblems(FABLE, INGEST), []);
});

test('수집 워크플로의 권한은 내용 읽기뿐이다(판정 저장 때문에 넓히지 않음)', () => {
  assert.deepEqual(permissionsOf(INGEST), ['permissions:', '  contents: read']);
  assert.notDeepEqual(permissionsOf(INGEST.replace('  ingest:\n', '  ingest:\n    permissions:\n      contents: write\n')), permissionsOf(INGEST), '작업 안에서 넓힌 것도 잡는다');
  assert.notDeepEqual(permissionsOf(INGEST.replace('  contents: read\n', '  contents: read\n  issues: write\n')), permissionsOf(INGEST));
});

test('끊긴 모양을 실제로 잡는다', () => {
  const bad = (f, i, want) => {
    assert.ok(f !== FABLE || i !== INGEST, '바꾼 것이 없음');
    assert.match(linkProblems(f, i).join(' / '), want);
  };
  const cut = (s, from, to = '') => { assert.ok(s.includes(from), from); return s.replace(from, to); };
  bad(cut(FABLE, HEADING, '## 최종 판정'), INGEST, /표 제목/);
  bad(cut(FABLE, 'bad=0; python3 scripts/lab_verdicts.py check', 'bad=0; true'), INGEST, /확인하지 않음/);
  bad(cut(FABLE, 'if [ "$bad" != 0 ]', 'if false'), INGEST, /확인하지 않음/);
  bad(FABLE, cut(INGEST, 'python scripts/lab_verdicts.py save', 'true'), /저장 단계가 없음/);
  bad(FABLE, cut(INGEST, '        if: ${{ !cancelled() }}\n        env:\n          DATABASE_URL: ${{ secrets.DATABASE_URL }}\n          GH_TOKEN', '        env:\n          DATABASE_URL: ${{ secrets.DATABASE_URL }}\n          GH_TOKEN'), /건너뜀/);
  bad(FABLE, cut(INGEST, '        run: python scripts/lab_verdicts.py save', '        continue-on-error: true\n        run: python scripts/lab_verdicts.py save'), /숨김/);
  bad(FABLE, cut(INGEST, 'python scripts/lab_verdicts.py save', 'python scripts/lab_verdicts.py save || true'), /숨김/);
  bad(cut(FABLE, '      - name: Post\n', '      - name: Post\n        continue-on-error: true\n'), INGEST, /확인 실패를 숨김/);
  bad(cut(FABLE, '  judge:\n', '  judge:\n    continue-on-error: true\n'), INGEST, /확인 실패를 숨김/);
  bad(FABLE, cut(INGEST, '  ingest:\n', '  ingest:\n    continue-on-error: true\n'), /수집 작업의 실패를 숨김/);
  const step = INGEST.slice(INGEST.indexOf('      - name: 실험실 판정 기록'));
  bad(FABLE, cut(cut(INGEST, step), '      - name: Collect', `${step}      - name: Collect`), /뒤가 아님/);
});
