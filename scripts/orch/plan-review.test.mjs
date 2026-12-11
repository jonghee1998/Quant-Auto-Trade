import { test } from "node:test";
import assert from "node:assert/strict";
import * as C from "./core.mjs";
import { decide, parseReview, previousReviews, reviewComment, reviewPrompt, planHash, roundCap, autoNext, MAX_ROUNDS } from "./plan-review.mjs";

const plan = { goal: "g", steps: [{ id: 1, title: "t", task: "x", done_when: ["npm test 통과"] }] };
const H = planHash(C.parsePlan("```json\n" + JSON.stringify(plan) + "\n```").plan);
const body = (p = plan) => "설명\n\n```json\n" + JSON.stringify(p) + "\n```";
const BOT = { id: 41898282, type: "Bot", login: "github-actions[bot]" };
const issue = (extra = {}) => ({ number: 7, body: body(), labels: [], ...extra });
const posted = (round, hash, verdict = "REVISE", user = BOT) => ({ user, body: reviewComment({ round, hash, reviewer: "codex", review: { verdict, summary: "s", findings: [{ step: 1, severity: "high", body: "b" }] }, runUrl: "u" }) });

test("decide: first round goes to Codex when on and logged in, else Opus", () => {
  const d = decide({ issue: issue(), comments: [], env: {}, hasCodexKey: true });
  assert.equal(d.skip, false); assert.equal(d.round, 1); assert.equal(d.reviewer, "codex"); assert.equal(d.hash, H);
  assert.equal(decide({ issue: issue(), comments: [], env: { ORCH_CODEX: "off" }, hasCodexKey: true }).reviewer, "claude");
  assert.equal(decide({ issue: issue(), comments: [], env: {}, hasCodexKey: false }).reviewer, "claude");
  assert.match(decide({ issue: issue(), comments: [], env: { ORCH_CODEX: "off", ORCH_OPUS: "off" }, hasCodexKey: true }).reason, /감사할 모델이 없음/);
  assert.match(decide({ issue: issue(), comments: [], env: { ORCH_PAUSED: "on" }, hasCodexKey: true }).reason, /일시정지/);
});

test("decide: stops once approved, when unchanged, after 3 rounds; bad JSON is reported", () => {
  for (const l of ["orch:go", "orch:run", "orch:done"]) assert.equal(decide({ issue: issue({ labels: [{ name: l }] }), comments: [], env: {}, hasCodexKey: true }).skip, true);
  const h = H;
  assert.match(decide({ issue: issue(), comments: [posted(1, h)], env: {}, hasCodexKey: true }).reason, /이미 감사/);
  const d2 = decide({ issue: issue(), comments: [posted(1, "old")], env: {}, hasCodexKey: true });
  assert.equal(d2.round, 2); assert.equal(d2.previous.findings[0].body, "b");
  const full = Array.from({ length: MAX_ROUNDS }, (_, i) => posted(i + 1, `h${i}`));
  assert.match(decide({ issue: issue(), comments: full, env: {}, hasCodexKey: true }).reason, /3라운드/);
  assert.match(decide({ issue: issue({ body: "```json\n{bad\n```" }), comments: [], env: {}, hasCodexKey: true }).reason, /형식 오류/);
});

test("previousReviews: only the Actions bot counts (a person cannot fake a round)", () => {
  const person = { id: 1, type: "User", login: "someone" };
  assert.equal(previousReviews([posted(1, "x", "OK", person)]).length, 0);
  assert.equal(previousReviews([posted(2, "b"), posted(1, "a")])[0].round, 1);
});

test("parseReview: strict shape; REVISE needs a blocking finding; fenced JSON accepted", () => {
  assert.deepEqual(parseReview('{"verdict":"OK","summary":"fine","findings":[]}'), { verdict: "OK", summary: "fine", findings: [] });
  assert.equal(parseReview('{"verdict":"REVISE","summary":"","findings":[{"step":1,"severity":"low","body":"nit"}]}'), null);
  assert.equal(parseReview("You've hit your usage limit."), null);
  assert.equal(parseReview('```json\n{"verdict":"REVISE","summary":"s","findings":[{"step":null,"severity":"high","body":"x"}]}\n```').findings[0].step, null);
});

test("reviewPrompt / comment: Claude path writes a file and may use planner; marker survives '-->' in findings", () => {
  assert.match(reviewPrompt({ plan, round: 1, previous: null, reviewer: "claude" }), /planner[\s\S]*\.orch\/PLAN_REVIEW\.json/);
  assert.doesNotMatch(reviewPrompt({ plan, round: 1, previous: null, reviewer: "codex" }), /PLAN_REVIEW\.json/);
  const c = reviewComment({ round: 1, hash: "h", reviewer: "claude", review: { verdict: "REVISE", summary: "s", findings: [{ step: 1, severity: "high", body: "a --> b" }] }, runUrl: "u" });
  assert.equal(previousReviews([{ user: BOT, body: c }])[0].findings[0].body, "a --> b");
  assert.match(c, /Claude Opus \(Codex 대신\): ✏️ 수정 필요/);
  assert.match(reviewComment({ round: 2, hash: "h", reviewer: "codex", review: null, runUrl: "u", note: "Codex 실행 실패" }), /⚠️ 감사 실패[\s\S]*Codex 실행 실패/);
});

test("S6 (2.15.0): a plan of 1~2 steps with no high finding is audited once; high findings or 3+ steps keep 3 rounds", () => {
  const two = { goal: "g", steps: [1, 2].map((id) => ({ id, title: "t", task: "x", done_when: ["npm test 통과"] })) };
  const three = { goal: "g", steps: [1, 2, 3].map((id) => ({ id, title: "t", task: "x", done_when: ["npm test 통과"] })) };
  const med = [{ step: 1, severity: "medium", body: "m" }];
  const high = [{ step: 1, severity: "high", body: "h" }];
  assert.equal(roundCap(two, med, "REVISE"), 1);
  assert.equal(roundCap(two, [], "OK"), 1);
  assert.equal(roundCap(two, high, "REVISE"), MAX_ROUNDS);
  assert.equal(roundCap(three, med, "REVISE"), MAX_ROUNDS);
  assert.equal(roundCap(two, [], "ERROR"), MAX_ROUNDS, "a failed audit is not a clean one");
  // auto mode: small plan REVISE with only medium -> PM fixes it and starts without another round
  assert.deepEqual(autoNext({ review: { verdict: "REVISE", findings: med }, round: 1, auto: true, plan: two }), { next: "revise", final: true });
  assert.deepEqual(autoNext({ review: { verdict: "REVISE", findings: high }, round: 1, auto: true, plan: two }), { next: "revise", final: false });
  // decide: after the one round, the edited small plan is not audited again
  const medPosted = { user: BOT, body: reviewComment({ round: 1, hash: "old", reviewer: "codex", review: { verdict: "REVISE", summary: "s", findings: med }, runUrl: "u", cap: 1 }) };
  assert.match(decide({ issue: issue({ body: body(two) }), comments: [medPosted], env: {}, hasCodexKey: true }).reason, /감사는 1회만/);
  assert.match(medPosted.body, /작은 계획이라 감사 1회/);
  const highPosted = { user: BOT, body: reviewComment({ round: 1, hash: "old", reviewer: "codex", review: { verdict: "REVISE", summary: "s", findings: high }, runUrl: "u" }) };
  assert.equal(decide({ issue: issue({ body: body(two) }), comments: [highPosted], env: {}, hasCodexKey: true }).round, 2);
  // a failed first audit (ERROR, no findings) of a small plan: the edited plan is audited again
  const errPosted = { user: BOT, body: reviewComment({ round: 1, hash: "old", reviewer: "codex", review: null, runUrl: "u", note: "Codex 실행 실패" }) };
  assert.equal(decide({ issue: issue({ body: body(two) }), comments: [errPosted], env: {}, hasCodexKey: true }).round, 2);
});

test("plan-review.yml (2.15.0): a gate job without the orch-usage group decides; the review job needs it", async () => {
  const fs = await import("node:fs");
  const y = fs.readFileSync(new URL("../../.github/workflows/plan-review.yml", import.meta.url), "utf8");
  const gate = y.slice(y.indexOf("\n  gate:"), y.indexOf("\n  review:"));
  assert.doesNotMatch(gate, /orch-usage/, "gate never takes the shared slot");
  assert.match(gate, /plan-review\.mjs gate/);
  assert.match(gate, /!contains\(github\.event\.issue\.labels\.\*\.name, 'orch:run'\)/, "started plans (engine state edits) are filtered before any runner");
  assert.match(y, /\n  review:\n    needs: gate\n    if: needs\.gate\.outputs\.run == 'true'/);
});
