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
const record = (role, cond) => `      - name: AI 사용량 기록 (${role})
        if: always()${cond ? ` && ${cond}` : ''}
        continue-on-error: true
        ${USE}
        with: { run: spent, role: ${role} }
`;

const ASK = /^(?:      - | {8})id: (\S+)\n        uses: jonghee1998\/ai-orchestrator\/engine@engine-live\n        with: \{ run: allow, model: (?:fable|opus|sonnet) \}\n        env:\n((?:          \w+: .*\n?)+)/m;
/** 묻는 단계의 id(아니면 null). 스위치 넷은 같은 이름의 vars 아니면 'off'(모델 셋만), ORCH_PAUSED는 vars만. */
function asker(step) {
  const m = ASK.exec(step);
  if (!m) return null;
  const env = [...m[2].matchAll(/^ +(\w+): (.*)$/gm)].map((x) => [x[1], x[2]]);
  const get = (k) => { const v = env.filter(([n]) => n === k); return v.length === 1 ? v[0][1] : null; };
  const ok = get('READ_TOKEN') === '${{ github.token }}' && get('ORCH_PAUSED') === '${{ vars.ORCH_PAUSED }}'
    && ['ORCH_FABLE', 'ORCH_OPUS', 'ORCH_SONNET'].every((k) => [`\${{ vars.${k} }}`, "'off'"].includes(get(k)));
  return ok ? m[1] : null;
}

/** 워크플로 글 → 문제 목록(없으면 빈 배열). */
export function costProblems(yml) {
  const text = plain(yml), out = [];
  const mentions = text.match(CALLS)?.length ?? 0;
  let seen = 0;
  const jobs = text.split(/^(?=  \S.*:\s*$)/m).map((job) => {
    const parts = job.split(/^(?=      - )/m);
    const ids = new Set(parts.map(asker).filter(Boolean));
    const outs = /^    outputs:\n((?:      .*\n?)+)/m.exec(job)?.[1] ?? '';
    // 이 작업이 내보내는 값 중 묻는 단계의 args에서 온 것만
    const args = new Set([...outs.matchAll(/^      (\w+): \$\{\{ steps\.([\w-]+)\.outputs\.args \}\}$/gm)].filter((x) => ids.has(x[2])).map((x) => x[1]));
    return { name: /^  ([\w-]+):\s*$/m.exec(job)?.[1], parts, args };
  });
  for (const { parts } of jobs) {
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
      // AI에게 넘기는 값은 전부 묻는 단계의 args에서 온 것이어야 하고, 하나는 있어야 한다.
      // claude_args 값(다음 키 앞까지) 안의 ${{ }} 식에서만 참조를 읽는다. prompt 등 다른 키와 식 밖의 글자는 보지 않는다.
      const given = /^ +claude_args:.*\n?(?:(?:[ \t]*|[ \t]{11,}.*)\n)*(?: {11,}.*)?/m.exec(step)?.[0] ?? '';
      const exprs = [...given.matchAll(/\$\{\{([^}]*)\}\}/g)].map((x) => x[1].replace(/'[^']*'/g, "''")).join(' ');
      const refs = [...exprs.matchAll(/\b(steps|needs)\.([\w-]+)\.outputs\.([\w-]+)/g)];
      const before = new Set(parts.slice(0, i).map(asker).filter(Boolean));
      const good = refs.length > 0 && refs.every(([, kind, id, key]) => kind === 'steps'
        ? key === 'args' && before.has(id) && cond.includes(`steps.${id}.outputs.run == 'true'`)
        : jobs.some((j) => j.name === id && j.args.has(key)));
      if (!good) out.push('상황판 스위치를 먼저 묻지 않음');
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

// 한 워크플로에서 모델을 둘로 나눠 쓰는 모양(가짜 글). 브리핑 파일은 읽지 않는다.
export const two = (o = {}) => {
  const ask = (id, model, opus, paused = '${{ vars.ORCH_PAUSED }}') => `      - id: ${id}
        uses: jonghee1998/ai-orchestrator/engine@engine-live
        with: { run: allow, model: ${model} }
        env:
          READ_TOKEN: \${{ github.token }}
${paused ? `          ORCH_PAUSED: ${paused}\n` : ''}          ORCH_FABLE: \${{ vars.ORCH_FABLE }}
          ORCH_OPUS: ${opus}
          ORCH_SONNET: \${{ vars.ORCH_SONNET }}
`;
  const why = o.why ?? 'why';
  return `jobs:
  prepare:
    outputs:
      args: \${{ steps.gate.outputs.args }}
${o.noWhyOut ? '' : `      args_why: \${{ steps.${o.whyOut ?? why}.outputs.args }}\n`}    steps:
${ask('gate', 'opus', '${{ vars.ORCH_OPUS }}')}${o.noWhy ? '' : ask(why, o.whyModel ?? 'sonnet', "'off'", o.paused)}      - id: other
        run: echo
  write:
    needs: prepare
    steps:
      - uses: anthropics/claude-code-action@v1
        env:
          CLAUDE_CODE_PROMPT_CACHE_TTL: 5m
          CLAUDE_CODE_DISABLE_BUNDLED_SKILLS: '1'
        with:
          claude_args: >-
            \${{ startsWith(matrix.part, 'why-') && needs.prepare.outputs.args_why || needs.prepare.outputs.args }}
            --tools "Read,Agent"
            --allowedTools "Read"
${record('x', '')}`;
};

test('모델을 둘로 나눠 묻는 모양(브리핑이 쓸 모양)은 문제 없다', () => {
  assert.deepEqual(costProblems(two()), []);
});

test('두 번째 묻는 단계가 빠지거나 느슨하거나 다른 값을 가리키면 잡는다', () => {
  for (const [name, o] of [['ORCH_PAUSED 줄 없음', { paused: '' }], ["ORCH_PAUSED 'off'", { paused: "'off'" }],
    ['묻지 않는 단계를 가리킴', { whyOut: 'other' }], ['outputs에 args_why 없음', { noWhyOut: true }]]) {
    assert.match(costProblems(two(o)).join(), /상황판 스위치를 먼저 묻지 않음/, name);
  }
  assert.match(costProblems(two({ noWhy: true })).join(), /스위치/, '두 번째 단계 없음');
  assert.match(costProblems(two().replace(/(id: why\n\s+uses: jonghee1998\/ai-orchestrator\/)engine@engine-live/, '$1other@x')).join(), /스위치/, '엔진이 아님');
});

test('같은 작업 안에서 묻는데 if에 run 확인이 없으면 여전히 문제', () => {
  const y = `jobs:
  a:
    steps:
${two().split('      - id: other')[0].split('    steps:\n')[1]}      - uses: anthropics/claude-code-action@v1
        env:
          CLAUDE_CODE_PROMPT_CACHE_TTL: 5m
          CLAUDE_CODE_DISABLE_BUNDLED_SKILLS: '1'
        with:
          claude_args: >-
            \${{ steps.gate.outputs.args }}
            --tools "Read,Agent"
            --allowedTools "Read"
${record('x', '')}`;
  assert.match(costProblems(y).join(), /스위치/);
  assert.deepEqual(costProblems(y.replace('      - uses: anthropics/claude-code-action@v1\n', "      - uses: anthropics/claude-code-action@v1\n        if: steps.gate.outputs.run == 'true'\n").replace('if: always()', "if: always() && steps.gate.outputs.run == 'true'")), []);
});

test('claude_args 밖이나 식 밖의 참조는 세지 않고, 비슷한 이름은 args가 아니다', () => {
  const ok = readFileSync(`${DIR}lab-fable.yml`, 'utf8');
  const g = '${{ steps.gate.outputs.args }}';
  const one = ok.replace(g, 'steps.gate.outputs.args');
  assert.notEqual(one, ok);
  assert.match(costProblems(one).join(), /스위치/, '식 밖 글자');
  assert.match(costProblems(ok.replace(g, "${{ 'steps.gate.outputs.args' }}")).join(), /스위치/, '따옴표 안 글자');
  const gap = ok.replace(/(--max-turns 80\n)/, '$1\n');
  assert.notEqual(gap, ok);
  assert.deepEqual(costProblems(gap), [], '빈 줄');
  const extra = ok.replace(/(          ORCH_SONNET: .*\n)/, '$1          LANG: C\n');
  assert.notEqual(extra, ok);
  assert.deepEqual(costProblems(extra), [], '관련 없는 env');
  const two2 = ok.replace(g, '${{ steps.gate.outputs.args-extra }}');
  assert.match(costProblems(two2).join(), /스위치/, 'args-extra');
  // prompt가 claude_args 뒤에 있고 다른 단계 출력을 쓰는 경우는 통과
  const m = /^( +)prompt: (?:[|>][-+]?\n(?:\1 .*\n?)+|.*\n)/m.exec(ok);
  assert.ok(m, 'prompt를 못 찾음');
  const moved = ok.replace(m[0], '').replace(/(^ +claude_args:[\s\S]*?\n)(?=(?: {0,10}\S|      - |\S))/m, (a) => a);
  const end = moved.indexOf('claude_args:');
  const lines = moved.slice(end).split('\n');
  let k = 1; while (k < lines.length && /^ {11,}/.test(lines[k])) k++;
  lines.splice(k, 0, m[0].replace(/\n$/, '').replace(/\$\{\{[^}]*\}\}/g, '').concat(' ${{ steps.ctx.outputs.runs }}'));
  const after = moved.slice(0, end) + lines.join('\n');
  assert.deepEqual(costProblems(after), [], 'prompt 뒤로 옮김');
});
