// 엔진 밖에서 Claude를 직접 부르는 워크플로(brief·lab-*)가 사용량을 아끼는 설정과 기록을 빠뜨리지 않게 하는 검사.
// 계기(2026-12-23): 엔진은 읽은 내용을 5분만 보관하게 바꿔 약 25%를 아꼈는데, 이 워크플로들은 빠져 있었고 사용량 기록에도 안 잡혔다.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';

const DIR = '.github/workflows/';
/** 글 → claude-code-action 단계마다 { step, next }(다음 단계 글). */
export function claudeSteps(yml) {
  const steps = yml.split(/^(?=      - )/m);
  return steps.flatMap((step, i) => (/uses: anthropics\/claude-code-action@/.test(step) && !/^\s*#/.test(step) ? [{ step, next: steps[i + 1] ?? '' }] : []));
}
export function costProblems({ step, next }) {
  const tools = /^ +--tools "([^"]+)"$/m.exec(step)?.[1], allowed = /^ +--allowedTools "([^"]+)"$/m.exec(step)?.[1];
  const cond = (s) => /^        if: (.*)$/m.exec(s)?.[1] ?? '';
  const out = [];
  if (!/^          CLAUDE_CODE_PROMPT_CACHE_TTL: 5m(\s|$)/m.test(step)) out.push('CLAUDE_CODE_PROMPT_CACHE_TTL: 5m 없음');
  if (!/^          CLAUDE_CODE_DISABLE_BUNDLED_SKILLS: '1'$/m.test(step)) out.push('CLAUDE_CODE_DISABLE_BUNDLED_SKILLS 없음');
  if (!tools) out.push('--tools 없음(안 쓰는 도구 설명까지 매번 읽음)');
  // Agent(보조 AI에게 읽기 맡기기)는 전에도 허락 없이 쓰던 도구라 남겨 둔다. 그 밖에는 허용 목록과 같아야 한다.
  else if (tools.replace(/,Agent$/, '') !== allowed) out.push('--tools와 --allowedTools가 다름');
  if (!/^        run: node "\$RUNNER_TEMP\/orch\/tokens\.mjs" [a-z-]+ "\$RUNNER_TEMP\/claude-execution-output\.json"$/m.test(next)) out.push('바로 다음에 사용량 기록 단계 없음');
  else if (cond(next) !== (cond(step) ? `always() && ${cond(step)}` : 'always()')) out.push('사용량 기록 단계의 조건이 다름');
  return out;
}

test('Claude를 직접 부르는 모든 워크플로 단계에 사용량 설정과 기록이 있다', () => {
  const found = readdirSync(DIR).filter((f) => /\.ya?ml$/.test(f)).flatMap((f) => claudeSteps(readFileSync(DIR + f, 'utf8')).map((s, i) => [`${f} ${i + 1}번째`, costProblems(s)]));
  assert.ok(found.length >= 6, `Claude 단계를 못 찾음(${found.length}개)`);
  assert.deepEqual(found.filter(([, p]) => p.length), []);
});

test('기록 단계가 쓰는 엔진 스크립트를 같은 작업에서 먼저 받는다', () => {
  for (const f of readdirSync(DIR).filter((x) => /\.ya?ml$/.test(x))) {
    for (const job of readFileSync(DIR + f, 'utf8').split(/^(?=  [\w-]+:$)/m).filter((j) => /orch\/tokens\.mjs/.test(j))) {
      const at = job.indexOf('/actions/orch-engine@engine-stable');
      assert.ok(at > 0 && at < job.indexOf('claude-code-action@'), f);
    }
  }
});

test('빠뜨린 모양을 실제로 잡는다', () => {
  const [ok] = claudeSteps(readFileSync(`${DIR}lab-fable.yml`, 'utf8'));
  assert.deepEqual(costProblems(ok), []);
  const cut = (re, to = '') => { const step = ok.step.replace(re, to); assert.notEqual(step, ok.step); return costProblems({ ...ok, step }); };
  assert.match(cut(/ +CLAUDE_CODE_PROMPT_CACHE_TTL.*\n/).join(), /PROMPT_CACHE_TTL/);
  assert.match(cut('PROMPT_CACHE_TTL: 5m', 'PROMPT_CACHE_TTL: 1h').join(), /PROMPT_CACHE_TTL/);
  assert.match(cut(/ +CLAUDE_CODE_DISABLE_BUNDLED_SKILLS.*\n/).join(), /BUNDLED_SKILLS/);
  assert.match(cut(/ +--tools .*\n/).join(), /--tools 없음/);
  assert.match(cut('--tools "Read,', '--tools "Bash,Read,').join(), /다름/);
  assert.match(costProblems({ ...ok, next: '      - name: 다른 단계\n        run: echo\n' }).join(), /기록 단계 없음/);
  assert.match(costProblems({ ...ok, next: ok.next.replace(/if: .*/, 'if: always()') }).join(), /조건이 다름/);
  assert.equal(claudeSteps('      # - uses: anthropics/claude-code-action@v1\n      - run: echo\n').length, 0);
});
