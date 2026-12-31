// 엔진 밖에서 Claude를 직접 부르는 워크플로(brief·lab-*)가 상황판 스위치, 토큰 절약 설정, 사용량 기록을 빠뜨리지 않게 하는 검사.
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
const USE = 'uses: jonghee1998/ai-orchestrator/engine@engine-live';
const gate = /^        id: gate\n        uses: jonghee1998\/ai-orchestrator\/engine@engine-live\n        with: \{ run: allow, model: (?:fable|opus) \}\n        env:\n          READ_TOKEN: \$\{\{ github\.token \}\}\n(?:          (ORCH_(?:PAUSED|FABLE|OPUS|SONNET)): \$\{\{ vars\.\1 \}\}\n){4}/m;
// 브리핑처럼 종목 설명(why-)만 싼 모델로 따로 부르는 셋째 모양: 같은 앞 작업에 gate와 why 단계, args와 args_why 줄이 모두 있어야 한다.
const why = /^        id: why\n        uses: jonghee1998\/ai-orchestrator\/engine@engine-live\n        with: \{ run: allow, model: sonnet \}\n        env:\n          READ_TOKEN: \$\{\{ github\.token \}\}\n          ORCH_PAUSED: \$\{\{ vars\.ORCH_PAUSED \}\}\n          ORCH_FABLE: \$\{\{ vars\.ORCH_FABLE \}\}\n          ORCH_OPUS: 'off'\n          ORCH_SONNET: \$\{\{ vars\.ORCH_SONNET \}\}\n/m;
const SPLIT = "${{ startsWith(matrix.part, 'why-') && needs.prepare.outputs.args_why || needs.prepare.outputs.args }}";
const record = (role, cond) => `      - name: AI 사용량 기록 (${role})
        if: always()${cond ? ` && ${cond}` : ''}
        continue-on-error: true
        ${USE}
        with: { run: spent, role: ${role} }
`;

/** 워크플로 글 → 문제 목록(없으면 빈 배열). */
export function costProblems(yml) {
  const text = plain(yml), out = [];
  const mentions = text.match(CALLS)?.length ?? 0;
  let seen = 0;
  const jobs = text.split(/^(?=  \S.*:\s*$)/m), ARGS = /^      args: \$\{\{ steps\.gate\.outputs\.args \}\}$/m, first = jobs.some((j) => gate.test(j) && ARGS.test(j)),
    third = jobs.some((j) => gate.test(j) && ARGS.test(j) && why.test(j) && /^      args_why: \$\{\{ steps\.why\.outputs\.args \}\}$/m.test(j));   // 앞 작업이 묻고 답을 넘겨도 된다
  for (const job of jobs) {
    const parts = job.split(/^(?=      - )/m);
    parts.forEach((step, i) => {
      if (!step.startsWith('      - uses: anthropics/claude-code-action@v1\n')) return;
      seen++;
      if (!step.includes(ENV)) out.push('env에 토큰 절약 설정 두 줄이 없음');
      const tools = /^ +--tools "([^"]+)"$/m.exec(step)?.[1], allowed = /^ +--allowedTools "([^"]+)"$/m.exec(step)?.[1];
      // Agent(보조 AI에게 읽기 맡기기)는 허락 없이 쓰던 도구라 남긴다. 그 밖에는 허용 목록과 같아야 한다.
      if (!allowed || tools !== `${allowed},Agent`) out.push('--tools가 허용 목록 + Agent가 아님');
      const next = parts[i + 1] ?? '', role = /^      - name: AI 사용량 기록 \(([a-z-]+)\)$/m.exec(next)?.[1];
      const cond = /^        if: (.*)$/m.exec(step)?.[1] ?? '';
      if (!role || !next.startsWith(record(role, cond))) out.push('바로 다음의 사용량 기록 단계가 정해진 모양이 아님');
      const here = parts.slice(0, i).some((x) => gate.test(x)) && step.includes('${{ steps.gate.outputs.args }}') && cond.includes("steps.gate.outputs.run == 'true'");
      if (!here && !(first && step.includes('${{ needs.prepare.outputs.args }}')) && !(third && step.includes(SPLIT))) out.push('상황판 스위치를 먼저 묻지 않음');
    });
  }
  if (seen !== mentions) out.push(`정해진 모양이 아닌 Claude 단계 ${mentions - seen}개`);
  return out;
}

test('Claude를 직접 부르는 모든 워크플로가 스위치를 먼저 묻고, 토큰 절약 설정과 사용량 기록이 있다', () => {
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
  bad(/      - name: AI 사용량 기록 .*\n(?:        .*\n)+/, '', /사용량 기록/);
  bad(/(        if: always\(\) && .*\n)        continue-on-error: true\n/, '$1', /사용량 기록/);
  bad(/        id: gate\n/, '', /스위치/);
  bad(/          ORCH_PAUSED: .*\n/, '', /스위치/);
  bad(/            \$\{\{ steps\.gate\.outputs\.args \}\}\n/, '', /스위치/);
  bad(/if: always\(\) && steps\.gate\.outputs\.run == 'true'/, 'if: always()', /사용량 기록/);
  bad('      - uses: anthropics/claude-code-action@v1', '      - uses: "anthropics/claude-code-action@v1"', /정해진 모양이 아닌 Claude 단계 1개/);
  bad('anthropics/claude-code-action@v1', 'anthropics/claude-code-base-action@v1', /정해진 모양이 아닌 Claude 단계 1개/);
  for (const call of ['- run: npx -y @anthropic-ai/claude-code -p hi', '- run: claude -p hi', '- uses: Anthropics/Claude-Code-Action@v1', '- run: claude --print hi']) {
    assert.deepEqual(costProblems(`${ok}\n  more:\n    steps:\n      ${call}\n`), ['정해진 모양이 아닌 Claude 단계 1개'], call);
  }
  assert.deepEqual(costProblems('jobs:\n  a:\n    steps:\n      # - uses: anthropics/claude-code-action@v1\n      - run: echo\n'), []);
});

// 셋째 모양(종목 설명만 싼 모델로 나눠 부름)을 테스트 안의 짧은 가짜 글로 적는다. 브리핑 파일은 읽지 않는다.
const gateStep = (id, model, opus) => `      - name: 가짜 스위치 ${id}
        id: ${id}
        uses: jonghee1998/ai-orchestrator/engine@engine-live
        with: { run: allow, model: ${model} }
        env:
          READ_TOKEN: \${{ github.token }}
          ORCH_PAUSED: \${{ vars.ORCH_PAUSED }}
          ORCH_FABLE: \${{ vars.ORCH_FABLE }}
          ORCH_OPUS: ${opus}
          ORCH_SONNET: \${{ vars.ORCH_SONNET }}
`;
const OPUS_VAR = '${{ vars.ORCH_OPUS }}', ARGS_WHY = '      args_why: ${{ steps.why.outputs.args }}\n';
const gateText = gateStep('gate', 'opus', OPUS_VAR), whyText = gateStep('why', 'sonnet', "'off'");
const fake = `jobs:
  prepare:
    outputs:
      args: \${{ steps.gate.outputs.args }}
${ARGS_WHY}    steps:
${gateText}${whyText}  write:
    steps:
      - uses: anthropics/claude-code-action@v1
        env:
          CLAUDE_CODE_PROMPT_CACHE_TTL: 5m
          CLAUDE_CODE_DISABLE_BUNDLED_SKILLS: '1'
        with:
          claude_args: >-
            --max-turns 5
            ${SPLIT}
            --tools "Read,Agent"
            --allowedTools "Read"
${record('fake-write', '')}`;

test('셋째 모양: 종목 설명만 싼 모델로 나눠 부르는 글은 통과한다', () => {
  assert.deepEqual(costProblems(fake), []);
});

test('셋째 모양에서 하나라도 어긋나거나 why가 다른 작업에 있으면 스위치를 먼저 묻지 않은 것이다', () => {
  const NO = ['상황판 스위치를 먼저 묻지 않음'];
  const bad = (from, to) => { const y = fake.replace(from, to); assert.notEqual(y, fake, String(from)); assert.deepEqual(costProblems(y), NO, String(from)); };
  bad(whyText, whyText.replace(/          ORCH_PAUSED.*\n/, ''));
  bad("ORCH_OPUS: 'off'", `ORCH_OPUS: ${OPUS_VAR}`);
  bad(ARGS_WHY, '');
  bad(ARGS_WHY, '      args_why: ${{ steps.other.outputs.args }}\n');
  bad(gateText, '');
  const apart = fake.replace(whyText, '').replace('  write:', `  other:\n    outputs:\n${ARGS_WHY}    steps:\n${whyText}  write:`).replace(ARGS_WHY + '    steps:\n' + gateText, '    steps:\n' + gateText);
  assert.deepEqual(costProblems(apart), NO);
});
