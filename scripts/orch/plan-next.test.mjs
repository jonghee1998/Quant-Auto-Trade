import test from "node:test";
import assert from "node:assert/strict";
import * as C from "./core.mjs";
import { retryAt, gate, parkedSection, parseNextPlan, humanBody, readNextState, codexPrompt, claudePrompt, PLAN_MARK, DEFAULT_DAILY_CAP } from "./plan-next.mjs";

const NOW = Date.parse("2026-11-25T03:00:00Z");   // 12:00 KST
const iss = (n, o = {}) => ({ number: n, state: "open", title: "x", labels: [], body: "", created_at: "2026-11-20T00:00:00Z", ...o });
const lab = (...names) => names.map((name) => ({ name }));
const PLAN = { goal: "목표", phase: "7", steps: [{ id: 1, title: "s", task: "t", done_when: ["npm test 통과"] }] };
const planMd = (title = "[plan] 7단계: 정리") => `${title}\n\n설명\n\n\`\`\`json\n${JSON.stringify(PLAN)}\n\`\`\``;

test("gate: only in auto mode, with nothing open, below the daily cap", () => {
  const base = { auto: true, issues: [], human: null, mainSha: "a", nowMs: NOW };
  assert.equal(gate(base).skip, false);
  assert.match(gate({ ...base, auto: false }).reason, /자동 모드/);
  assert.match(gate({ ...base, issues: [iss(1, { title: "[plan] 대기" })] }).reason, /열린 계획/);
  assert.equal(gate({ ...base, issues: [iss(1, { title: "[plan] 끝", state: "closed" })] }).skip, false, "closed plan is fine");
  assert.match(gate({ ...base, issues: [iss(2, { labels: lab("orch:run") })] }).reason, /진행 중/);
  assert.match(gate({ ...base, issues: [iss(3, { labels: lab("orch:blocked") })] }).reason, /중단된 run/);
  // 중단 직후(자동 재개 시도 중)는 대기, PARK_AFTER_MIN이 지나 사람 판단 대기면 다른 일을 계획(그 run 정보를 넘김)
  const blockedRun = (min) => iss(5, { title: "[plan] 막힌 일", labels: lab("orch:run", "orch:blocked"),
    body: `<!-- orch-state:v1 ${JSON.stringify({ v: 1, status: "blocked", step: 2, reason: "사람 확인 필요", updatedAt: new Date(NOW - min * 60_000).toISOString() })} -->` });
  assert.equal(C.readState(blockedRun(1).body)?.status, "blocked", "test fixture uses the engine's state marker");
  assert.match(gate({ ...base, issues: [blockedRun(5)] }).reason, /자동 재개 시도 중/);
  const g = gate({ ...base, issues: [blockedRun(C.PARK_AFTER_MIN + 1)] });
  assert.equal(g.skip, false);
  assert.deepEqual(g.parked.map((r) => [r.number, r.step, r.reason]), [[5, 2, "사람 확인 필요"]]);
  assert.match(gate({ ...base, issues: [blockedRun(C.PARK_AFTER_MIN + 1), iss(6, { labels: lab("orch:run") })] }).reason, /진행 중인 run 이 있음 \(#6\)/);
  assert.match(parkedSection(g.parked), /#5 .*겹치지 않/s);
  assert.equal(parkedSection([]), "");
  assert.equal(gate({ ...base, issues: [iss(4, { pull_request: {}, labels: lab("orch:run") })] }).skip, false, "PRs ignored");
  const today = Array.from({ length: DEFAULT_DAILY_CAP }, (_, i) => iss(10 + i, { state: "closed", body: `${PLAN_MARK}\n…`, created_at: "2026-11-25T01:00:00Z" }));
  assert.match(gate({ ...base, issues: today }).reason, /하루 상한/);
  const yesterday = today.map((i) => ({ ...i, created_at: "2026-11-24T10:00:00Z" }));   // 19:00 KST the day before
  assert.equal(gate({ ...base, issues: yesterday }).skip, false);
});

test("gate: after 'nothing to do' wait for main to change; after a failure wait an hour", () => {
  const base = { auto: true, issues: [], mainSha: "a", nowMs: NOW };
  const human = (st) => ({ body: `## 사람 할 일\n\n<!-- orch-next:v1 ${JSON.stringify(st)} -->` });
  assert.match(gate({ ...base, human: human({ none: true, mainSha: "a" }) }).reason, /main 이 바뀌지 않음/);
  assert.equal(gate({ ...base, human: human({ none: true, mainSha: "b" }) }).skip, false);
  assert.match(gate({ ...base, human: human({ none: false, mainSha: "a", failAt: "2026-11-25T02:30:00Z" }) }).reason, /1시간/);
  assert.equal(gate({ ...base, human: human({ none: false, mainSha: "a", failAt: "2026-11-25T01:30:00Z" }) }).skip, false);
});

test("parseNextPlan: '[plan] …' title line + body with a valid plan block", () => {
  const p = parseNextPlan(planMd());
  assert.equal(p.ok, true);
  assert.equal(p.title, "[plan] 7단계: 정리");
  assert.match(p.body, /"phase":"7"/, "phase stays in the body (the dashboard reads it from the raw plan)");
  assert.match(p.body, /^설명/);
  assert.equal(parseNextPlan("").ok, false);
  assert.equal(parseNextPlan(planMd("7단계")).ok, false, "title must start with [plan]");
  assert.equal(parseNextPlan("[plan] x\n\nno json").ok, false);
  assert.equal(parseNextPlan(`[plan] ${"긴".repeat(130)}\n\n\`\`\`json\n${JSON.stringify(PLAN)}\n\`\`\``).ok, false);
});

test("humanBody: header once, dedupe, keep checked items, state marker replaced", () => {
  const b1 = humanBody("", { todos: ["- Vercel 연결 바꾸기 (링크)", "- 운영 DB 마이그레이션"], state: { none: false, mainSha: "a" } });
  assert.match(b1, /^## 사람 할 일/);
  assert.match(b1, /- \[ \] Vercel 연결 바꾸기 \(링크\)/);
  assert.deepEqual(readNextState(b1), { none: false, mainSha: "a" });
  const checked = b1.replace("- [ ] 운영 DB 마이그레이션", "- [x] 운영 DB 마이그레이션");
  const b2 = humanBody(checked, { todos: ["- 운영 DB 마이그레이션", "- 새 일"], state: { none: true, mainSha: "b" } });
  assert.equal(b2.match(/## 사람 할 일/g).length, 1);
  assert.equal(b2.match(/운영 DB 마이그레이션/g).length, 1, "no duplicate");
  assert.match(b2, /- \[x\] 운영 DB 마이그레이션/, "checked item kept");
  assert.match(b2, /- \[ \] 새 일/);
  assert.equal(b2.match(/orch-next:v1/g).length, 1);
  assert.deepEqual(readNextState(b2), { none: true, mainSha: "b" });
});

test("prompts: Codex is read-only fact finding; Claude gets the facts, the human-work rule and the output files", () => {
  const c = codexPrompt({ repo: "o/r" });
  assert.match(c, /읽기 전용/);
  assert.match(c, /사람이 해야 하는 일/);
  assert.match(c, /단계 통합 검수/);
  const p = claudePrompt({ repo: "o/r", facts: "## 사실\n- a.ts:10" });
  assert.match(p, /a\.ts:10/);
  assert.match(p, /끝났다고 가정/);
  assert.match(p, /통합 검수에 빠진 것/);
  assert.match(p, /NEXT_PLAN\.md/);
  assert.match(p, /NEXT_NONE\.md/);
  assert.match(p, /HUMAN_TODO\.md/);
  assert.match(claudePrompt({ repo: "o/r", facts: "" }), /Codex 를 쓰지 못함/);
});

test("workflows: codex exec uses only flags the current CLI accepts (--full-auto was removed)", async () => {
  const fs = await import("node:fs");
  for (const f of ["claude-work.yml", "plan-next.yml", "plan-revise.yml", "plan-review.yml"]) {
    const y = fs.readFileSync(new URL(`../../.github/workflows/${f}`, import.meta.url), "utf8");
    assert.doesNotMatch(y, /--full-auto/, f);
    for (const m of y.matchAll(/codex exec ([^\n]*)/g)) assert.match(m[1], /-s (read-only|workspace-write)/, `${f}: ${m[1]}`);
  }
});

test("workflows: plan-review / idea-review take the shared orch-usage slot only from the job (skipped events must not cancel a real review)", async () => {
  const fs = await import("node:fs");
  // idea-review.yml is hub-only (docs/NEW_PROJECT.md) — the same test file runs in every project repo.
  for (const f of ["plan-review.yml", "idea-review.yml"].filter((f) => f === "plan-review.yml" || fs.existsSync(new URL(`../../.github/workflows/${f}`, import.meta.url)))) {
    const y = fs.readFileSync(new URL(`../../.github/workflows/${f}`, import.meta.url), "utf8");
    assert.doesNotMatch(y, /^concurrency:/m, `${f}: no workflow-level concurrency`);
    assert.match(y, /^    concurrency:\n      group: orch-usage/m, `${f}: job-level orch-usage`);
  }
});

test("retryAt: wake-up after the 1h cool-down, and the gate lets it through then", () => {
  const fail = "2026-11-24T20:41:35.000Z";
  assert.equal(retryAt(fail), "2026-11-24T21:42:35.000Z");
  const st = { none: false, at: fail, mainSha: "a", failAt: fail };
  const g = gate({ auto: true, issues: [], human: { body: humanBody("", { todos: [], state: st }) }, mainSha: "a", dailyCap: 8, nowMs: Date.parse(retryAt(fail)) });
  assert.equal(g.skip, false, g.reason);
});

test("parseNextPlan: a quoted JSON sample before the plan block does not hide the plan", () => {
  const plan = { goal: "g", steps: [{ id: 1, title: "t", task: "k", done_when: ["d"] }] };
  const text = `[plan] 9단계 계획\n\n설명. 예시 요청:\n\`\`\`json\n{"run_id":"r1","items":[]}\n\`\`\`\n\n\`\`\`json\n${JSON.stringify(plan)}\n\`\`\``;
  const r = parseNextPlan(text);
  assert.equal(r.ok, true, r.error);
  assert.equal(r.plan.goal, "g");
  assert.match(r.body, /```text\n\{"run_id"/);
  assert.equal((r.body.match(/```json/g) ?? []).length, 1);
});

test("claudePrompt spells out the plan JSON keys the engine reads", () => {
  const p = claudePrompt({ repo: "o/r", facts: "" });
  for (const k of ['"goal"', '"steps"', '"done_when"', '"task"', '"id"']) assert.ok(p.includes(k.replace(/"/g, '\\"')) || p.includes(k), k);
});
