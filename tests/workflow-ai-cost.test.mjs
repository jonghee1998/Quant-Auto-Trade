// 엔진 밖에서 Claude를 직접 부르는 워크플로(brief·lab-*)가 토큰 절약 설정과 사용량 기록을 빠뜨리지 않게 하는 검사.
// 계기(2026-12-23): 엔진은 프롬프트 캐시 유지 시간(TTL)을 5분으로 바꿔 약 25%를 아꼈는데, 이 워크플로들은 빠져 있었고 사용량 기록에도 안 잡혔다.
// 모양을 하나로 정해 글자 그대로 비교한다. 다르게 적은 Claude 액션 단계와 명령으로 바로 부르는 Claude(CALLS)는
// '정해진 모양이 아님'으로 실패한다(YAML로 같은 뜻이어도 이 모양으로 맞춘다). 다른 스크립트 파일 안에서 부르는 것은 이 검사가 보지 않는다.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';

const DIR = '.github/workflows/';
const files = () => readdirSync(DIR).filter((f) => /\.ya?ml$/.test(f)).map((f) => [f, readFileSync(DIR + f, 'utf8')]);
/** 줄 전체 주석과 줄 끝 주석을 뺀 글. */
const plain = (yml) => yml.split('\n').filter((l) => !/^\s*#/.test(l)).map((l) => l.replace(/\s+#.*$/, '')).join('\n');

const ENV = `        env:
          CLAUDE_CODE_PROMPT_CACHE_TTL: 5m
          CLAUDE_CODE_DISABLE_BUNDLED_SKILLS: '1'
        with:
`;
const CALLS = /claude-code-(?:base-)?action|@anthropic-ai\/claude-code|\bclaude\s+(?:-p|--print)\b/gi;
const record = (role, cond) => `      - name: AI 사용량 기록 (${role})
        id: tokens
        if: always()${cond ? ` && ${cond}` : ''}
        continue-on-error: true
        run: node "$RUNNER_TEMP/orch/tokens.mjs" ${role} "$RUNNER_TEMP/claude-execution-output.json"
      - name: AI 사용량 올리기
        if: always() && steps.tokens.outputs.artifact != ''
        continue-on-error: true
        uses: actions/upload-artifact@v4
        with:
          name: \${{ steps.tokens.outputs.artifact }}
          path: \${{ runner.temp }}/orch-tokens.json
          retention-days: 30
          if-no-files-found: ignore
`;

/** 워크플로 글 → 문제 목록(없으면 빈 배열). */
export function costProblems(yml) {
  const text = plain(yml), out = [];
  const mentions = text.match(CALLS)?.length ?? 0;
  let seen = 0;
  for (const job of text.split(/^(?=  \S.*:\s*$)/m)) {
    const parts = job.split(/^(?=      - )/m);
    parts.forEach((step, i) => {
      if (!step.startsWith('      - uses: anthropics/claude-code-action@v1\n')) return;
      seen++;
      if (!step.includes(ENV)) out.push('env에 토큰 절약 설정 두 줄이 없음');
      const tools = /^ +--tools "([^"]+)"$/m.exec(step)?.[1], allowed = /^ +--allowedTools "([^"]+)"$/m.exec(step)?.[1];
      // Agent(보조 AI에게 읽기 맡기기)는 허락 없이 쓰던 도구라 남긴다. 그 밖에는 허용 목록과 같아야 한다.
      if (!allowed || tools !== `${allowed},Agent`) out.push('--tools가 허용 목록 + Agent가 아님');
      const next = `${parts[i + 1] ?? ''}${parts[i + 2] ?? ''}`, role = /^      - name: AI 사용량 기록 \(([a-z-]+)\)$/m.exec(next)?.[1];
      const cond = /^        if: (.*)$/m.exec(step)?.[1] ?? '';
      if (!role || !next.startsWith(record(role, cond))) out.push('바로 다음의 사용량 기록·올리기 단계가 정해진 모양이 아님');
      if (!parts.slice(0, i).some((s) => /^      - uses: jonghee1998\/ai-orchestrator\/\.github\/actions\/orch-engine@engine-stable$/m.test(s) && !/^        if:/m.test(s))) out.push('같은 작업에서 엔진을 먼저(조건 없이) 받지 않음');
    });
  }
  if (seen !== mentions) out.push(`정해진 모양이 아닌 Claude 단계 ${mentions - seen}개`);
  return out;
}

test('Claude를 직접 부르는 모든 워크플로에 토큰 절약 설정과 사용량 기록이 있다', () => {
  assert.deepEqual(files().map(([f, y]) => [f, costProblems(y)]).filter(([, p]) => p.length), []);
  const n = files().reduce((s, [, y]) => s + (plain(y).match(/claude-code-action@v1/g)?.length ?? 0), 0);
  assert.ok(n >= 6, `Claude 단계를 못 찾음(${n}개)`);
});

test('빠뜨린 모양을 실제로 잡는다', () => {
  const ok = readFileSync(`${DIR}lab-fable.yml`, 'utf8');
  assert.deepEqual(costProblems(ok), []);
  const bad = (from, to, want) => { const y = ok.replace(from, to); assert.notEqual(y, ok, String(from)); assert.match(costProblems(y).join(), want, String(from)); };
  bad(/ +CLAUDE_CODE_PROMPT_CACHE_TTL.*\n/, '', /절약 설정/);
  bad('PROMPT_CACHE_TTL: 5m', 'PROMPT_CACHE_TTL: 1h', /절약 설정/);
  bad(/ +CLAUDE_CODE_DISABLE_BUNDLED_SKILLS.*\n/, '', /절약 설정/);
  bad(/        env:\n(          CLAUDE_CODE_PROMPT.*\n.*\n)        with:\n/, '        with:\n$1', /절약 설정/);   // env가 아니라 with 아래
  bad(/ +--tools .*\n/, '', /--tools/);
  bad('--tools "Read,', '--tools "Bash,Read,', /--tools/);
  bad(',Agent"', '"', /--tools/);
  bad(/      - name: AI 사용량 올리기\n(?:        .*\n)+/, '', /기록·올리기/);
  bad('        id: tokens\n', '', /기록·올리기/);
  bad(/(id: tokens\n.*\n)        continue-on-error: true\n/, '$1', /기록·올리기/);
  bad(/if: always\(\) && steps\.gate\.outputs\.run == 'true'/, 'if: always()', /기록·올리기/);
  bad('      - uses: anthropics/claude-code-action@v1', '      - uses: "anthropics/claude-code-action@v1"', /정해진 모양이 아닌 Claude 단계 1개/);
  bad('anthropics/claude-code-action@v1', 'anthropics/claude-code-base-action@v1', /정해진 모양이 아닌 Claude 단계 1개/);
  for (const call of ['- run: npx -y @anthropic-ai/claude-code -p hi', '- run: claude -p hi', '- uses: Anthropics/Claude-Code-Action@v1', '- run: claude --print hi']) {
    assert.deepEqual(costProblems(`${ok}\n  more:\n    steps:\n      ${call}\n`), ['정해진 모양이 아닌 Claude 단계 1개'], call);
  }
  assert.deepEqual(costProblems('jobs:\n  a:\n    steps:\n      # - uses: anthropics/claude-code-action@v1\n      - run: echo\n'), []);
});

test('기록 단계가 쓰는 엔진은 같은 작업에서 먼저 받아야 한다', () => {
  const ok = readFileSync(`${DIR}lab-fable.yml`, 'utf8'), ENGINE = /^      - uses: jonghee1998\/ai-orchestrator\/\.github\/actions\/orch-engine@engine-stable.*\n/gm;
  const jobs = ok.match(ENGINE).length;
  assert.ok(jobs >= 2);
  for (let k = 0; k < jobs; k++) {   // 작업마다 그 작업의 엔진 받기만 없애거나 주석으로 바꾼다 — 다른 작업의 것으로 통과하면 안 된다
    for (const to of [() => '', (m) => m.replace('      - ', '      # - ')]) {
      let i = 0;
      assert.match(costProblems(ok.replace(ENGINE, (m) => (i++ === k ? to(m) : m))).join(), /엔진을 먼저/, `${k + 1}번째`);
      i = 0;
      assert.match(costProblems(ok.replace(/^  (\w[\w-]*):$/gm, '  $1:   # 작업').replace(ENGINE, (m) => (i++ === k ? to(m) : m))).join(), /엔진을 먼저/, `작업 이름 뒤 주석 ${k + 1}번째`);
    }
  }
  for (const cond of ['if: false', 'if: inputs.x']) assert.match(costProblems(ok.replace(ENGINE, (m) => `${m}        ${cond}\n`)).join(), /엔진을 먼저/, cond);
  assert.deepEqual(costProblems(ok.replace(ENGINE, (m) => `${m}        continue-on-error: true\n`)), [], 'continue-on-error는 괜찮음');
  for (const name of ['"$1":', '$1 :']) {
    let i = 0;
    assert.match(costProblems(ok.replace(/^  (\w[\w-]*):$/gm, `  ${name}`).replace(ENGINE, (m) => (i++ === jobs - 1 ? '' : m))).join(), /엔진을 먼저/, name);
  }
  const [line] = ok.match(ENGINE), late = ok.replace(line, '').replace('      - name: Post\n', `${line}      - name: Post\n`);
  assert.match(costProblems(late).join(), /엔진을 먼저/, '뒤에 받음');
});
