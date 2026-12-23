// 운영 매뉴얼('이 저장소 설정' 표)과 실제 워크플로가 어긋나지 않는지 확인한다.
// - 매뉴얼에 옛 관문 경로(scripts/orch/gate.mjs)가 남아 있으면 안 된다(2026-12-11 허브 엔진 전환 때 지워짐).
// - 워크플로의 gate 실행 줄은 job마다 허브 엔진 액션 뒤에서 $RUNNER_TEMP/orch/gate.mjs를 불러야 한다.
// - deploy-cf가 키 없을 때 건너뛰면 매뉴얼의 Cloudflare 줄도 '건너뜀'이라고 적어야 한다.
// - ledger.yml이 실행하는 quant.forecast.<모듈>의 R2 경로(ledger/…/<VERSION>/)가 매뉴얼에 적혀 있어야 한다.
// 인터넷 없이 파일만 읽는다(.github/workflows는 읽기만).
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";

const OLD_GATE = "scripts/orch/gate.mjs";
const NEW_GATE = "$RUNNER_TEMP/orch/gate.mjs";
const ENGINE_ACTION = "orch-engine@engine-stable";
const CF_SKIP = "Cloudflare 키 없음 — 건너뜀";

// 줄 끝 주석(# …)을 뗀다. 따옴표 안의 #과 단어 중간의 #(a#b)은 주석이 아니다.
export function stripComment(line) {
  let q = null;
  for (let i = 0; i < line.length; i += 1) {
    const c = line[i];
    if (q) {
      if (c === q) q = null;
      continue;
    }
    if (c === '"' || c === "'") q = c;
    else if (c === "#" && (i === 0 || /\s/.test(line[i - 1]))) return line.slice(0, i);
  }
  return line;
}

// 실행 줄로 셀 부분: 주석을 뗀 본문. step name 줄은 이름일 뿐 실행 줄이 아니다(null).
function codePart(line) {
  const code = stripComment(line);
  if (/^\s*(-\s*)?name\s*:/.test(code)) return null;
  return code;
}

// node 실행에서 스크립트 인자(옵션 뒤 첫 인자, 따옴표 벗김)를 모두 꺼낸다.
const NODE_RE = /\bnode(?:\s+--?[A-Za-z][\w-]*(?:=\S+)?)*\s+(?:"([^"]*)"|'([^']*)'|([^\s;&|]+))/g;
export function gateScripts(line) {
  const code = codePart(line);
  if (code === null) return [];
  return [...code.matchAll(NODE_RE)].map((m) => m[1] ?? m[2] ?? m[3]).filter((a) => /(^|\/)gate\.mjs$/.test(a));
}

function isGateRunLine(line) {
  return gateScripts(line).length > 0;
}

// step의 `uses:` 값이 허브 엔진 액션일 때만 엔진 단계로 센다(name·run 줄의 같은 글자는 안 셈).
export function isEngineStep(line) {
  const code = codePart(line);
  if (code === null) return false;
  const m = /^\s*(?:-\s+)?uses\s*:\s*["']?([^"'\s]+)["']?\s*$/.exec(code);
  return Boolean(m) && m[1].endsWith(`/${ENGINE_ACTION}`);
}

// 워크플로 본문을 job 단위로 나눈다. `jobs:` 아래 들여쓰기 2칸 `이름:` 줄이 새 job의 시작.
function splitJobs(text) {
  const jobs = [];
  let inJobs = false;
  let cur = null;
  for (const line of text.split(/\r?\n/)) {
    if (/^jobs\s*:\s*(#.*)?$/.test(line)) {
      inJobs = true;
      cur = null;
      continue;
    }
    if (inJobs && /^[^\s#]/.test(line)) {
      inJobs = false; // 다른 최상위 키
      cur = null;
      continue;
    }
    if (!inJobs) continue;
    const m = /^ {2}([A-Za-z0-9_-]+)\s*:\s*(#.*)?$/.exec(line);
    if (m) {
      cur = { name: m[1], lines: [] };
      jobs.push(cur);
      continue;
    }
    if (cur) cur.lines.push(line);
  }
  return jobs;
}

/**
 * @param {string} manualText docs/ORCH_MANUAL.md 본문
 * @param {Record<string, string>} workflows {파일이름: 본문}
 * @returns {string[]} 문제 문구(없으면 빈 배열)
 */
export function manualWorkflowProblems(manualText, workflows) {
  const problems = [];

  // (1) 매뉴얼에 옛 관문 경로가 없어야 한다.
  if (manualText.includes(OLD_GATE)) {
    problems.push(`매뉴얼에 옛 관문 경로 ${OLD_GATE}가 남아 있음`);
  }

  // (2) gate 실행 줄마다 job 단위로 판정.
  let gateRuns = 0;
  for (const [file, body] of Object.entries(workflows)) {
    for (const job of splitJobs(body)) {
      let engineSeen = false;
      for (const line of job.lines) {
        const t = line.trim();
        if (isEngineStep(line)) engineSeen = true;
        const scripts = gateScripts(line);
        if (scripts.length === 0) continue;
        gateRuns += 1;
        if (scripts.some((a) => a !== NEW_GATE)) {
          problems.push(`${file} job ${job.name}: gate 실행 줄이 ${NEW_GATE}가 아님 (${t})`);
        }
        if (!engineSeen) {
          problems.push(`${file} job ${job.name}: gate 실행 줄 앞에 ${ENGINE_ACTION} 단계가 없음`);
        }
      }
    }
  }
  if (gateRuns > 0 && !manualText.includes(NEW_GATE)) {
    problems.push(`워크플로가 gate.mjs를 실행하는데 매뉴얼에 ${NEW_GATE}가 없음`);
  }

  // (3) deploy-cf가 키 없을 때 건너뛰면 매뉴얼 Cloudflare 줄에 '건너뜀'.
  const deploy = workflows["deploy-cf.yml"];
  if (deploy && deploy.includes(CF_SKIP)) {
    const row = manualText
      .split(/\r?\n/)
      .find((l) => l.trim().startsWith("|") && l.includes("CLOUDFLARE_API_TOKEN"));
    if (!row) {
      problems.push("매뉴얼 설정표에 CLOUDFLARE_API_TOKEN 줄이 없음");
    } else if (!row.includes("건너뜀")) {
      problems.push("매뉴얼 CLOUDFLARE_API_TOKEN 줄에 '건너뜀'이 없음 (deploy-cf.yml은 키 없으면 건너뜀)");
    }
  }

  return problems;
}

// python [옵션 [값]]… -m quant.forecast.<모듈>. 옵션 값(-W ignore, -X dev)도 건너뛴다.
const LEDGER_RUN_RE = /\bpython[\w.]*(?:\s+-(?!m\b)[A-Za-z]\S*(?:\s+(?!-)[^\s;&|]+)?)*\s+-m\s+quant\.forecast\.([A-Za-z0-9_]+)/g;

/** 장부가 아니라 장부들을 읽기만 하는 점검 모듈(R2에 자기 ROOT가 없음). 계획 #693 전제 (가)로 ledger.yml 끝에 붙은 '장부 빠진 날 점검'. */
export const LEDGER_CHECKERS = Object.freeze(["ledger_health"]);

/** ledger 워크플로 본문에서 실행 줄(주석·step name 제외)의 quant.forecast.<모듈> 이름을 모두 모은다(점검 모듈 LEDGER_CHECKERS는 뺀다). */
export function ledgerModules(ledgerWorkflowText) {
  const mods = [];
  for (const line of ledgerWorkflowText.split(/\r?\n/)) {
    const code = codePart(line);
    if (code === null) continue;
    for (const m of code.matchAll(LEDGER_RUN_RE)) if (!mods.includes(m[1]) && !LEDGER_CHECKERS.includes(m[1])) mods.push(m[1]);
  }
  return mods;
}

/**
 * @param {string} manualText docs/ORCH_MANUAL.md 본문
 * @param {string} ledgerWorkflowText .github/workflows/ledger.yml 본문
 * @param {Record<string, string>} moduleSources {모듈이름: .py 본문}
 * @returns {string[]} 문제 문구(없으면 빈 배열)
 */
export function ledgerManualProblems(manualText, ledgerWorkflowText, moduleSources) {
  const problems = [];
  for (const mod of ledgerModules(ledgerWorkflowText)) {
    const src = moduleSources[mod];
    const ver = src && /^VERSION\s*=\s*"([^"]+)"/m.exec(src);
    const root = src && /^ROOT\s*=\s*f"([^"{}]+)\/\{VERSION\}"/m.exec(src);
    if (!ver || !root) {
      problems.push(`${mod}: ROOT를 읽을 수 없음`);
      continue;
    }
    const path = `${root[1]}/${ver[1]}/`;
    if (!manualText.includes(path)) problems.push(`${mod}: 매뉴얼에 ${path} 없음`);
  }
  return problems;
}

// ---- 실제 파일 ----

const root = process.cwd();
const realManual = readFileSync(join(root, "docs/ORCH_MANUAL.md"), "utf8");
const wfDir = join(root, ".github/workflows");
const realWorkflows = Object.fromEntries(
  readdirSync(wfDir)
    .filter((f) => f.endsWith(".yml"))
    .map((f) => [f, readFileSync(join(wfDir, f), "utf8")]),
);

test("실제 매뉴얼과 워크플로: 문제 없음", () => {
  assert.deepEqual(manualWorkflowProblems(realManual, realWorkflows), []);
  assert.ok(!realManual.includes(OLD_GATE), "매뉴얼에 scripts/orch/gate.mjs가 없어야 함");
  assert.ok(realManual.includes(NEW_GATE), "매뉴얼에 $RUNNER_TEMP/orch/gate.mjs가 있어야 함");
  const cfRow = realManual.split(/\r?\n/).find((l) => l.includes("CLOUDFLARE_API_TOKEN"));
  assert.ok(cfRow, "매뉴얼에 CLOUDFLARE_API_TOKEN 줄이 있어야 함");
  assert.ok(cfRow.includes("건너뜀"), "CLOUDFLARE_API_TOKEN 줄에 '건너뜀'이 있어야 함");
  // 실제 워크플로에 gate 실행 줄이 있어야 (2) 검사가 의미 있다.
  const runs = Object.values(realWorkflows)
    .flatMap((b) => b.split(/\r?\n/))
    .filter(isGateRunLine);
  assert.ok(runs.length > 0);
});

// ---- 경계(가짜 문자열) ----

const GOOD_MANUAL = [
  "## 이 저장소 설정",
  "| 이름 | 위치 | 쓰는 곳 | 없거나 틀리면 |",
  "|---|---|---|---|",
  "| `ORCH_PAUSED` | Variable | 엔진 밖 AI 워크플로(`$RUNNER_TEMP/orch/gate.mjs`) | 기본값 |",
  "| `CLOUDFLARE_API_TOKEN` | Secret | `deploy-cf` | 없으면 배포 건너뜀, 틀리면 배포 실패 |",
].join("\n");

function job(name, steps) {
  return [`  ${name}:`, "    runs-on: ubuntu-latest", "    steps:", ...steps].join("\n");
}
const ENGINE = "      - uses: jonghee1998/ai-orchestrator/.github/actions/orch-engine@engine-stable";
const GATE_NAME = "      - name: 상황판 스위치 확인 (허브 엔진 gate.mjs)";
const GATE_NEW = '        run: node "$RUNNER_TEMP/orch/gate.mjs" fable';
const GATE_OLD = "        run: node scripts/orch/gate.mjs fable";
function wf(...jobs) {
  return ["# 가짜 워크플로 (gate.mjs 주석)", "on: workflow_dispatch", "jobs:", ...jobs].join("\n");
}
const DEPLOY = wf(
  job("deploy", ['        run: if [ -n "$T" ]; then echo run=true; else echo "Cloudflare 키 없음 — 건너뜀"; fi']),
);

test("정상 가짜 입력은 빈 배열", () => {
  const wfs = { "fake.yml": wf(job("a", [ENGINE, GATE_NAME, GATE_NEW])), "deploy-cf.yml": DEPLOY };
  assert.deepEqual(manualWorkflowProblems(GOOD_MANUAL, wfs), []);
});

test("매뉴얼에 scripts/orch/gate.mjs를 다시 넣으면 잡힘", () => {
  const manual = GOOD_MANUAL + "\n엔진 밖 워크플로(`scripts/orch/gate.mjs`)";
  const p = manualWorkflowProblems(manual, {});
  assert.equal(p.length, 1);
  assert.match(p[0], /scripts\/orch\/gate\.mjs/);
});

test("워크플로 job이 scripts/orch/gate.mjs를 실행하면 잡힘", () => {
  const p = manualWorkflowProblems(GOOD_MANUAL, { "fake.yml": wf(job("judge", [ENGINE, GATE_OLD])) });
  assert.equal(p.length, 1);
  assert.match(p[0], /fake\.yml/);
  assert.match(p[0], /judge/);
});

test("한 파일 job 둘: 정상 하나·옛 경로 하나면 옛 경로 쪽만 잡힘", () => {
  const body = wf(job("good", [ENGINE, GATE_NEW]), job("bad", [ENGINE, GATE_OLD]));
  const p = manualWorkflowProblems(GOOD_MANUAL, { "mix.yml": body });
  assert.equal(p.length, 1);
  assert.match(p[0], /mix\.yml job bad/);
  assert.doesNotMatch(p[0], /job good/);
});

test("한 파일 job 둘: 한 job에서만 엔진 액션이 빠지면 잡힘", () => {
  const body = wf(job("good", [ENGINE, GATE_NEW]), job("noengine", [GATE_NAME, GATE_NEW]));
  const p = manualWorkflowProblems(GOOD_MANUAL, { "two.yml": body });
  assert.equal(p.length, 1);
  assert.match(p[0], /two\.yml job noengine/);
  assert.match(p[0], /orch-engine@engine-stable/);
});

test("한 파일 job 둘: 한 job에서 엔진 액션이 gate 줄보다 뒤에 있으면 잡힘", () => {
  const body = wf(job("good", [ENGINE, GATE_NEW]), job("late", [GATE_NEW, ENGINE]));
  const p = manualWorkflowProblems(GOOD_MANUAL, { "two.yml": body });
  assert.equal(p.length, 1);
  assert.match(p[0], /two\.yml job late/);
});

test("주석·step name에만 gate.mjs가 있고 실행 줄이 없으면 통과", () => {
  const body = wf(job("a", ["      # node scripts/orch/gate.mjs 옛날 방식", GATE_NAME, "        run: echo hi"]));
  // 매뉴얼에 $RUNNER_TEMP 경로가 없어도 실행 줄이 없으면 요구하지 않는다.
  const manual = GOOD_MANUAL.replace("$RUNNER_TEMP/orch/gate.mjs", "허브 엔진");
  assert.deepEqual(manualWorkflowProblems(manual, { "c.yml": body }), []);
});

test("gate 실행 줄이 있는데 매뉴얼에 $RUNNER_TEMP/orch/gate.mjs가 없으면 잡힘", () => {
  const manual = GOOD_MANUAL.replace("$RUNNER_TEMP/orch/gate.mjs", "허브 엔진");
  const p = manualWorkflowProblems(manual, { "fake.yml": wf(job("a", [ENGINE, GATE_NEW])) });
  assert.equal(p.length, 1);
  assert.match(p[0], /\$RUNNER_TEMP\/orch\/gate\.mjs/);
});

test("Cloudflare 줄을 옛 '배포 실패'로 되돌리면 잡힘", () => {
  const manual = GOOD_MANUAL.replace("없으면 배포 건너뜀, 틀리면 배포 실패", "배포 실패");
  const p = manualWorkflowProblems(manual, { "deploy-cf.yml": DEPLOY });
  assert.equal(p.length, 1);
  assert.match(p[0], /건너뜀/);
});

test("Cloudflare 줄 자체가 없으면 잡힘", () => {
  const manual = GOOD_MANUAL.split("\n")
    .filter((l) => !l.includes("CLOUDFLARE_API_TOKEN"))
    .join("\n");
  const p = manualWorkflowProblems(manual, { "deploy-cf.yml": DEPLOY });
  assert.equal(p.length, 1);
  assert.match(p[0], /CLOUDFLARE_API_TOKEN 줄이 없음/);
});

test("gate.mjs를 쓰는 워크플로가 하나도 없으면 (2)는 건너뜀", () => {
  const manual = GOOD_MANUAL.replace("$RUNNER_TEMP/orch/gate.mjs", "허브 엔진");
  const wfs = { "plain.yml": wf(job("build", ["        run: npm test"])) };
  assert.deepEqual(manualWorkflowProblems(manual, wfs), []);
  assert.deepEqual(manualWorkflowProblems(manual, {}), []);
});

// ---- ledger 장부 모듈 ↔ 매뉴얼 R2 경로 ----

const realLedgerWf = readFileSync(join(root, ".github/workflows/ledger.yml"), "utf8");
const realModules = ledgerModules(realLedgerWf);
const realSources = Object.fromEntries(
  realModules.map((m) => [m, readFileSync(join(root, "quant/forecast", `${m}.py`), "utf8")]),
);

test("실제 ledger 워크플로 장부 모듈의 R2 경로가 매뉴얼에 있음", () => {
  assert.ok(realModules.length >= 4, `찾은 모듈 ${realModules.length}개`);
  for (const m of ["ledger10", "ledger_cand", "ledger16", "ledger18"]) {
    assert.ok(realModules.includes(m), `${m} 없음`);
  }
  assert.deepEqual(ledgerManualProblems(realManual, realLedgerWf, realSources), []);
});

test("실제 매뉴얼에서 ledger/r18/v1/만 지우면 ledger18 문제 1건", () => {
  assert.ok(realManual.includes("ledger/r18/v1/"));
  const cut = realManual.split("ledger/r18/v1/").join("");
  const p = ledgerManualProblems(cut, realLedgerWf, realSources);
  assert.equal(p.length, 1);
  assert.match(p[0], /^ledger18: 매뉴얼에 ledger\/r18\/v1\/ 없음/);
});

const FAKE_WF = [
  "jobs:",
  "  run:",
  "    steps:",
  "      - run: python -u -m quant.forecast.ledger10",
  "      - run: python -u -m quant.forecast.ledger18",
].join("\n");
const fakeSrc = (dir, ver = "v1") => `VERSION = "${ver}"\nROOT = f"ledger/${dir}/{VERSION}"\n`;
const FAKE_SOURCES = { ledger10: fakeSrc("r10"), ledger18: fakeSrc("r18") };
const FAKE_MANUAL = "R2: ledger/r10/v1/ ledger/r18/v1/";

test("(a) 정상 입력은 빈 배열", () => {
  assert.deepEqual(ledgerManualProblems(FAKE_MANUAL, FAKE_WF, FAKE_SOURCES), []);
});

test("(b) 매뉴얼에서 r18 경로를 빼면 ledger18 문제 1건", () => {
  const p = ledgerManualProblems("R2: ledger/r10/v1/", FAKE_WF, FAKE_SOURCES);
  assert.deepEqual(p, ["ledger18: 매뉴얼에 ledger/r18/v1/ 없음"]);
});

test("(c) 주석 줄의 모듈은 무시", () => {
  const wf = FAKE_WF + "\n      # run: python -m quant.forecast.ledger99";
  assert.deepEqual(ledgerManualProblems(FAKE_MANUAL, wf, FAKE_SOURCES), []);
});

test("(d) 모듈 본문이 없거나 ROOT 줄이 없으면 ROOT를 읽을 수 없음", () => {
  const noSrc = ledgerManualProblems(FAKE_MANUAL, FAKE_WF, { ledger10: FAKE_SOURCES.ledger10 });
  assert.deepEqual(noSrc, ["ledger18: ROOT를 읽을 수 없음"]);
  const noRoot = ledgerManualProblems(FAKE_MANUAL, FAKE_WF, { ...FAKE_SOURCES, ledger18: 'VERSION = "v1"\n' });
  assert.deepEqual(noRoot, ["ledger18: ROOT를 읽을 수 없음"]);
});

test("(e) VERSION이 v2인데 매뉴얼에 v1 경로만 있으면 잡힘", () => {
  const p = ledgerManualProblems(FAKE_MANUAL, FAKE_WF, { ...FAKE_SOURCES, ledger18: fakeSrc("r18", "v2") });
  assert.deepEqual(p, ["ledger18: 매뉴얼에 ledger/r18/v2/ 없음"]);
});

test("(f) quant.forecast. 아닌 모듈 실행 줄은 검사하지 않음", () => {
  const wf = FAKE_WF + "\n      - run: python -u -m quant.kr.krx_index --what both";
  assert.deepEqual(ledgerModules(wf), ["ledger10", "ledger18"]);
  assert.deepEqual(ledgerManualProblems(FAKE_MANUAL, wf, FAKE_SOURCES), []);
});

// ---- 빠져나가던 구멍(리뷰 지적) ----

test("(g) 줄 끝 주석·step name 줄의 모듈은 세지 않음", () => {
  const wf = FAKE_WF + "\n      - run: true # python -m quant.forecast.ledger99\n      - name: python -m quant.forecast.ledger98";
  assert.deepEqual(ledgerModules(wf), ["ledger10", "ledger18"]);
});

test("(h) 값 있는 옵션(-W ignore) 뒤의 -m 모듈도 셈", () => {
  const wf = FAKE_WF + "\n      - run: python -W ignore -X dev -m quant.forecast.ledger16";
  assert.deepEqual(ledgerModules(wf), ["ledger10", "ledger18", "ledger16"]);
  const p = ledgerManualProblems(FAKE_MANUAL, wf, { ...FAKE_SOURCES, ledger16: fakeSrc("r16") });
  assert.deepEqual(p, ["ledger16: 매뉴얼에 ledger/r16/v1/ 없음"]);
});

test("(i) 한 줄에 a && b면 두 번째 모듈도 셈", () => {
  const wf = "jobs:\n  run:\n    steps:\n      - run: python -m quant.forecast.ledger10 && python3 -u -m quant.forecast.ledger18";
  assert.deepEqual(ledgerModules(wf), ["ledger10", "ledger18"]);
});

test("step name에만 엔진 액션 글자가 있으면 엔진 단계로 안 셈", () => {
  const fakeEngine = "      - name: orch-engine@engine-stable 흉내";
  const p = manualWorkflowProblems(GOOD_MANUAL, { "n.yml": wf(job("a", [fakeEngine, GATE_NEW])) });
  assert.equal(p.length, 1);
  assert.match(p[0], /n\.yml job a: gate 실행 줄 앞에/);
});

test("run 줄·주석에만 엔진 액션 글자가 있어도 엔진 단계로 안 셈", () => {
  const inRun = "        run: echo jonghee1998/ai-orchestrator/.github/actions/orch-engine@engine-stable";
  const inComment = "      - run: true # uses: x/orch-engine@engine-stable";
  for (const fake of [inRun, inComment]) {
    const p = manualWorkflowProblems(GOOD_MANUAL, { "r.yml": wf(job("a", [fake, GATE_NEW])) });
    assert.equal(p.length, 1, fake);
    assert.match(p[0], /앞에/);
  }
});

test("옛 경로 실행 + 주석에 새 경로를 적어도 잡힘", () => {
  const sneaky = '        run: node scripts/orch/gate.mjs fable # $RUNNER_TEMP/orch/gate.mjs';
  const p = manualWorkflowProblems(GOOD_MANUAL, { "s.yml": wf(job("a", [ENGINE, sneaky])) });
  assert.equal(p.length, 1);
  assert.match(p[0], /s\.yml job a: gate 실행 줄이/);
});

test("옛 경로 실행 + 인자에 새 경로 글자를 넣어도 잡힘", () => {
  const sneaky = '        run: node scripts/orch/gate.mjs "$RUNNER_TEMP/orch/gate.mjs"';
  const p = manualWorkflowProblems(GOOD_MANUAL, { "s.yml": wf(job("a", [ENGINE, sneaky])) });
  assert.equal(p.length, 1);
  assert.match(p[0], /gate 실행 줄이/);
});

test("새 경로: 따옴표 있음·없음·uses 따옴표 모두 통과", () => {
  const quotedUses = '      - uses: "jonghee1998/ai-orchestrator/.github/actions/orch-engine@engine-stable"';
  const bare = "        run: node $RUNNER_TEMP/orch/gate.mjs opus";
  assert.deepEqual(manualWorkflowProblems(GOOD_MANUAL, { "ok.yml": wf(job("a", [quotedUses, GATE_NAME, bare])) }), []);
});

test("stripComment: 따옴표 안 #과 단어 중간 #은 남김", () => {
  assert.equal(stripComment('run: echo "a # b" # 주석'), 'run: echo "a # b" ');
  assert.equal(stripComment("run: echo a#b"), "run: echo a#b");
});

test("장부 빠진 날 점검(ledger_health)은 장부가 아니라 ROOT를 묻지 않는다 — 다른 장부 모듈은 그대로 모음", () => {
  const wf = ["      - run: python -u -m quant.forecast.ledger10", "      - run: python -u -m quant.forecast.ledger_health", "      - run: python -u -m quant.forecast.ledger18"].join("\n");
  assert.deepEqual(ledgerModules(wf), ["ledger10", "ledger18"]);
  assert.deepEqual(ledgerManualProblems("R2: ledger/r10/v1/ ledger/r18/v1/", wf, { ledger10: fakeSrc("r10"), ledger18: fakeSrc("r18") }), []);
  assert.ok(realLedgerWf.includes("quant.forecast.ledger_health"), "실제 ledger.yml에 점검 단계가 있음");
  assert.deepEqual(realModules, ["ledger10", "ledger_cand", "ledger16", "ledger18"]);
});
