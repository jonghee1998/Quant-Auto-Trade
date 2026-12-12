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
const GATE_RUN_RE = /\bnode\s+\S*gate\.mjs/;
const CF_SKIP = "Cloudflare 키 없음 — 건너뜀";

// 주석 줄·step name 줄은 실행 줄이 아니다.
function isGateRunLine(line) {
  const t = line.trim();
  if (t.startsWith("#")) return false;
  if (/^(-\s*)?name\s*:/.test(t)) return false;
  return GATE_RUN_RE.test(line);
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
        if (!t.startsWith("#") && line.includes(ENGINE_ACTION)) engineSeen = true;
        if (!isGateRunLine(line)) continue;
        gateRuns += 1;
        if (!line.includes(NEW_GATE)) {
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

const LEDGER_RUN_RE = /\bpython\S*(?:\s+-\S+)*\s+-m\s+quant\.forecast\.([A-Za-z0-9_]+)/;

/** ledger 워크플로 본문에서 주석이 아닌 실행 줄의 quant.forecast.<모듈> 이름을 모은다. */
export function ledgerModules(ledgerWorkflowText) {
  const mods = [];
  for (const line of ledgerWorkflowText.split(/\r?\n/)) {
    if (line.trim().startsWith("#")) continue;
    const m = LEDGER_RUN_RE.exec(line);
    if (m && !mods.includes(m[1])) mods.push(m[1]);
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
