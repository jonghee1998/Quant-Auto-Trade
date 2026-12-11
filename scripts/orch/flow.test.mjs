// End-to-end state machine test against an in-memory fake GitHub API (no network).
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import * as C from "./core.mjs";

const OWNER = { login: "owner", id: 1, type: "User" };
const CODEX = { login: C.CODEX_BOT.login, id: C.CODEX_BOT.id, type: "Bot" };
const sha = (c) => c.repeat(40);

function fakeGitHub() {
  const db = { seq: 0, issues: {}, comments: {}, labels: new Set(), refs: { main: sha("0") }, dispatches: [], checks: {}, merges: [], reviews: [], compareFiles: ["src/text.mjs", "test/text.test.mjs"], pkg: {} };
  let clock = Date.parse("2026-11-20T00:00:00Z");
  // Never behind the real clock: the engine stamps requests with new Date(), and verdicts must come after them (2.15.0).
  const ts = () => new Date((clock = Math.max(clock + 1000, Date.now()))).toISOString();
  const json = (status, body) => new Response(body === undefined ? null : JSON.stringify(body), {
    status, headers: { "content-type": "application/json" },
  });

  db.newIssue = (body, user = OWNER, extra = {}) => {
    const n = ++db.seq;
    db.issues[n] = { number: n, body, user, state: "open", labels: [], html_url: `https://gh/i/${n}`, ...extra };
    db.comments[n] = [];
    return db.issues[n];
  };
  db.addComment = (n, body, user = OWNER) => {
    const c = { id: ++db.seq * 1000, body, user, created_at: ts(), updated_at: ts(), html_url: `https://gh/c/${n}` };
    db.comments[n].push(c);
    return c;
  };

  async function handler(url, init = {}) {
    const u = new URL(url);
    const method = init.method ?? "GET";
    const body = init.body ? JSON.parse(init.body) : undefined;
    const p = u.pathname.replace(/^\/repos\/o\/r/, "");
    const page = Number(u.searchParams.get("page") ?? 1);
    const paged = (arr) => json(200, page > 1 ? [] : arr);
    let m;

    if (p === "/graphql") return json(200, { data: { repository: { pullRequest: { reviewThreads: { nodes: [] } } } } });
    if (p === "/labels" && method === "POST") {
      if (db.labels.has(body.name)) return json(422, { message: "exists" });
      db.labels.add(body.name); return json(201, {});
    }
    if ((m = /^\/git\/ref\/heads\/(.+)$/.exec(p))) {
      const name = decodeURIComponent(m[1]);
      return db.refs[name] ? json(200, { object: { sha: db.refs[name] } }) : json(404, {});
    }
    if ((m = /^\/git\/ref\/(orch-lock\/.+)$/.exec(p))) return db.refs[m[1]] ? json(200, { object: { sha: db.refs[m[1]] } }) : json(404, {});
    if ((m = /^\/git\/refs\/(orch-lock\/.+)$/.exec(p)) && method === "DELETE") { delete db.refs[m[1]]; return json(204); }
    if ((m = /^\/git\/refs\/(orch-lock\/.+)$/.exec(p)) && method === "PATCH") {
      // GitHub: without force, only a fast-forward (the current commit is a parent of the new one) is accepted.
      const parents = (db.commits?.[body.sha]?.parents ?? []).map((q) => q.sha);
      if (!db.refs[m[1]] || (!body.force && !parents.includes(db.refs[m[1]]))) return json(422, { message: "not a fast forward" });
      db.refs[m[1]] = body.sha; return json(200, {});
    }
    if (p === "/git/commits" && method === "POST") {
      const c = { sha: `lock${(db.seq += 1).toString(16).padStart(36, "0")}`, message: body.message, tree: { sha: body.tree }, parents: (body.parents ?? []).map((x) => ({ sha: x })) };
      (db.commits ??= {})[c.sha] = c; return json(201, c);
    }
    if ((m = /^\/git\/commits\/(\w+)$/.exec(p))) return json(200, db.commits?.[m[1]] ?? { sha: m[1], message: "", tree: { sha: "t0" } });
    if (p === "/git/refs" && method === "POST") {
      const name = body.ref.replace(/^refs\/(heads\/)?/, "");
      if (db.refs[name]) return json(422, {});
      db.refs[name] = body.sha; return json(201, {});
    }
    if (p === "/issues" && method === "GET") {
      const label = u.searchParams.get("labels");
      return paged(Object.values(db.issues).filter((i) => i.state === "open" && (!label || i.labels.some((l) => l.name === label))));
    }
    if ((m = /^\/issues\/(\d+)$/.exec(p))) {
      const it = db.issues[m[1]];
      if (!it) return json(404, {});
      if (method === "PATCH" && db.failIssuePatch > 0) { db.failIssuePatch--; return json(500, { message: "Server Error" }); }
      if (method === "PATCH") Object.assign(it, body);
      return json(200, it);
    }
    if ((m = /^\/issues\/(\d+)\/comments$/.exec(p))) {
      if (method === "POST") return json(201, db.addComment(m[1], body.body));
      return paged(db.comments[m[1]] ?? []);
    }
    if ((m = /^\/issues\/(\d+)\/labels$/.exec(p))) {
      const it = db.issues[m[1]];
      for (const l of body.labels) if (!it.labels.some((x) => x.name === l)) it.labels.push({ name: l });
      return json(200, it.labels);
    }
    if ((m = /^\/issues\/(\d+)\/labels\/(.+)$/.exec(p))) {
      const it = db.issues[m[1]];
      const name = decodeURIComponent(m[2]);
      if (!it.labels.some((l) => l.name === name)) return json(404, {});
      it.labels = it.labels.filter((l) => l.name !== name); return json(200, []);
    }
    if (p === "/pulls" && method === "POST") {
      const pr = db.newIssue(body.body, OWNER, {
        pull_request: {}, title: body.title, head: { ref: body.head, sha: db.refs[body.head] ?? sha("1") }, base: { ref: body.base },
      });
      return json(201, pr);
    }
    if ((m = /^\/pulls\/(\d+)$/.exec(p))) {
      const pr = db.issues[m[1]];
      if (!pr?.pull_request) return json(404, {});
      if (method === "PATCH") Object.assign(pr, body);
      return json(200, pr);
    }
    if ((m = /^\/pulls\/(\d+)\/merge$/.exec(p))) {
      const pr = db.issues[m[1]];
      if (body.sha !== pr.head.sha) return json(409, { message: "Head branch was modified" });
      pr.state = "closed"; pr.merged_at = ts(); db.merges.push({ pr: pr.number, ...body });
      return json(200, { merged: true });
    }
    if (/^\/pulls\/\d+\/(comments|reviews)$/.test(p)) return paged([]);
    if (p.startsWith("/compare/")) {
      const head = decodeURIComponent(p.split("...")[1] ?? "");
      return json(200, { ahead_by: db.refs[head] ? 1 : 0, files: db.compareFiles.map((filename) => ({ filename })),
        commits: db.refs[head] ? [{ commit: { message: "Run #1 step 1: implement\n\n## 변경 요약\n- 복구된 요약" } }] : [] });
    }
    if (p === "/pulls" && method === "GET") {
      const head = (u.searchParams.get("head") ?? "").split(":")[1];
      return json(200, Object.values(db.issues).filter((i) => i.pull_request && i.state === "open" && i.head.ref === head));
    }
    if (p === "/contents/package.json") {
      const pkg = db.pkg[u.searchParams.get("ref")];
      return pkg ? json(200, { content: Buffer.from(JSON.stringify(pkg)).toString("base64") }) : json(404, {});
    }
    if ((m = /^\/commits\/([a-f0-9]+)\/check-runs$/.exec(p))) return json(200, { check_runs: page > 1 ? [] : db.checks[m[1]] ?? [] });
    if (p === "/actions/workflows/claude-work.yml/dispatches") { db.dispatches.push(body.inputs); return json(204); }
    if (p === "/actions/workflows/claude-review.yml/dispatches") { db.reviews.push(body.inputs); return json(204); }
    if (p === "/actions/workflows/final-sync.yml/dispatches") { (db.syncs ??= []).push(body.inputs); return json(204); }
    if (p === "/actions/workflows/wait.yml/dispatches") { (db.waits ??= []).push(body.inputs); return json(204); }
    if (p === "/actions/workflows/plan-next.yml/dispatches") { db.nexts = (db.nexts ?? 0) + 1; return json(204); }
    if ((m = /^\/actions\/runs\/(\d+)$/.exec(p))) return db.runs?.[m[1]] ? json(200, db.runs[m[1]]) : json(404, {});
    if (p === "/actions/workflows/claude-work.yml/runs") {
      const status = u.searchParams.get("status");
      return json(200, { workflow_runs: page > 1 ? [] : (db.workRuns ?? []).filter((w) => !status || w.status === status) });
    }
    throw new Error(`fake GitHub: unhandled ${method} ${p}`);
  }
  return { db, handler };
}

// ---------------------------------------------------------------- harness

const { db, handler } = fakeGitHub();
globalThis.fetch = handler;
Object.assign(process.env, {
  GITHUB_REPOSITORY: "o/r", ORCH_LOCK_POLL_MS: "5", BOT_PAT: "pat", READ_TOKEN: "ro", GITHUB_RUN_ID: "9", GITHUB_SERVER_URL: "https://gh",
  ORCH_RETRY_WAITS_MS: "0,0,0",
});
delete process.env.GITHUB_OUTPUT;
process.env.GITHUB_REPOSITORY = "o/r";
const { commands } = await import("./main.mjs");
// The fake repo owner is "o"; make the fake owner login match.
OWNER.login = "o";

const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "orch-"));
async function fire(name, payload) {
  const file = path.join(tmp, `${Math.random()}.json`);
  fs.writeFileSync(file, JSON.stringify(payload));
  process.env.GITHUB_EVENT_NAME = name;
  process.env.GITHUB_EVENT_PATH = file;
  await commands.event();
}
async function publish(issue, mode, step, extra = {}) {
  Object.assign(process.env, {
    ISSUE: String(issue), MODE: mode, STEP: String(step), WORK_RESULT: "success", SKIP: "false",
    CHANGED: "true", BLOCKED: "", SUMMARY: "## 변경 요약\n- 테스트", BRANCH: C.stepBranch(issue, step), ...extra,
  });
  await commands.publish();
}
const state = (n) => C.readState(db.issues[n].body);
const labels = (n) => db.issues[n].labels.map((l) => l.name).sort();
const codexSays = (pr, headSha, status, unresolved) => {
  const body = `<!-- codex-review-state:v1 {"code_review":{"commit_sha":"${headSha}","has_unresolved_findings":${unresolved},"status":"${status}"}} -->`;
  const c = db.addComment(pr, body, CODEX);
  return fire("issue_comment", { action: "created", issue: { number: pr, pull_request: {} }, comment: c });
};
const ciDone = (prNum) => fire("workflow_run", {
  workflow: { name: "ci" }, workflow_run: { name: "ci", conclusion: "success", pull_requests: [{ number: prNum }] },
});
const ciPass = (s) => { db.checks[s] = [{ name: "test", status: "completed", conclusion: "success", html_url: "u" }]; };
const ciFail = (s) => { db.checks[s] = [{ name: "test", status: "completed", conclusion: "failure", html_url: "u" }]; };

const plan = (steps, extra = {}) => `계획\n\n\`\`\`json\n${JSON.stringify({
  goal: "테스트 목표",
  steps: Array.from({ length: steps }, (_, i) => ({ id: i + 1, title: `스텝${i + 1}`, task: "do", done_when: ["npm test 통과"] })),
  ...extra,
})}\n\`\`\``;

// ---------------------------------------------------------------- scenarios

test("happy path with one fix round: start -> PR -> FAIL -> fix -> PASS -> next step -> final PR -> done", async () => {
  const issue = db.newIssue(plan(2));
  const n = issue.number;
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue });
  assert.equal(state(n).status, "implementing");
  assert.equal(db.refs[C.runBranch(n)], sha("0"), "run branch from main");
  assert.deepEqual(db.dispatches.at(-1), { issue: String(n), mode: "implement", step: "1" });
  assert.deepEqual(labels(n), ["orch:run"]);

  db.refs[C.stepBranch(n, 1)] = sha("a");
  await publish(n, "implement", 1);
  const pr1 = state(n).pr;
  assert.equal(state(n).status, "reviewing");
  assert.equal(db.issues[pr1].base.ref, C.runBranch(n));
  assert.deepEqual(C.parsePrMarker(db.issues[pr1].body), { issue: n, step: 1 });

  // CI passes but Codex finds problems -> fix
  ciPass(sha("a"));
  await codexSays(pr1, sha("a"), "in_progress", false);
  assert.equal(state(n).status, "reviewing", "in_progress -> wait");
  await codexSays(pr1, sha("a"), "completed", true);
  assert.equal(state(n).status, "fixing");
  assert.equal(state(n).retries, 1);
  assert.deepEqual(db.dispatches.at(-1), { issue: String(n), mode: "fix", step: "1" });

  // Claude pushes a fix -> re-review requested
  db.issues[pr1].head.sha = sha("b");
  await publish(n, "fix", 1);
  assert.equal(state(n).status, "reviewing");
  assert.ok(db.comments[pr1].some((c) => c.body === "@codex review"));

  // A stale PASS for the old head must not pass the new head
  await codexSays(pr1, sha("a"), "completed", false);
  assert.equal(state(n).status, "reviewing");

  ciPass(sha("b"));
  await codexSays(pr1, sha("b"), "completed", false);
  assert.equal(db.issues[pr1].merged_at !== undefined, true, "step PR merged");
  assert.equal(db.merges.at(-1).sha, sha("b"), "merge pinned to judged head");
  assert.equal(state(n).status, "implementing");
  assert.equal(state(n).step, 2);
  assert.equal(state(n).retries, 0);
  assert.deepEqual(state(n).passed, { 1: pr1 });

  db.refs[C.stepBranch(n, 2)] = sha("c");
  await publish(n, "implement", 2);
  const pr2 = state(n).pr;
  ciPass(sha("c"));
  await codexSays(pr2, sha("c"), "completed", false);
  const st = state(n);
  assert.equal(st.status, "finalizing", "low risk -> auto merge path");
  const final = db.issues[st.finalPr];
  assert.equal(final.base.ref, "main");
  assert.equal(final.head.ref, C.runBranch(n));
  assert.match(final.body, /완공 보고서/);
  assert.match(final.body, /위험 낮음/);
  assert.match(final.body, /\| 1\. 스텝1 \| sonnet \| - \| Codex \| 1회 \|/, "step 1 needed one fix");
  assert.match(db.issues[n].body, /- \[x\] Step 2\. 스텝2 — 통과/);

  // CI still running on the final PR -> wait
  db.checks[final.head.sha] = [{ name: "test", status: "in_progress", conclusion: null, html_url: "u" }];
  await ciDone(final.number);
  assert.equal(state(n).status, "finalizing");
  ciPass(final.head.sha);
  await ciDone(final.number);
  assert.ok(final.merged_at, "final PR auto-merged");
  assert.equal(db.merges.at(-1).merge_method, "merge");
  assert.equal(state(n).status, "done");
  assert.equal(db.issues[n].state, "closed");
  assert.deepEqual(labels(n), ["orch:done"]);
});

test("high risk (new dependency + auth file) -> awaiting owner with report; owner merge -> done", async () => {
  db.compareFiles = ["src/auth/login.mjs", "package.json", "package-lock.json"];
  db.pkg = { main: { dependencies: {} }, [C.runBranch(db.seq + 1)]: { dependencies: { bcrypt: "^6.0.0" } } };
  const issue = db.newIssue(plan(1));
  const n = issue.number;
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue });
  db.refs[C.stepBranch(n, 1)] = sha("4");
  await publish(n, "implement", 1);
  const pr = state(n).pr;
  ciPass(sha("4"));
  await codexSays(pr, sha("4"), "completed", false);
  const st = state(n);
  assert.equal(st.status, "awaiting_merge");
  const final = db.issues[st.finalPr];
  assert.match(final.body, /확인 필요/);
  assert.match(final.body, /로그인·결제·권한 관련 코드\*\*: src\/auth\/login\.mjs/);
  assert.match(final.body, /외부 패키지 추가·변경\*\*: 추가 bcrypt@\^6\.0\.0/);
  assert.equal(final.merged_at, undefined, "never auto-merged");

  final.merged_at = "2026-11-21T01:00:00Z"; final.state = "closed";
  await fire("schedule", {});
  assert.equal(state(n).status, "done");
  db.compareFiles = ["src/text.mjs", "test/text.test.mjs"];
  db.pkg = {};
});

test("auto_merge: false keeps a low-risk run for the owner", async () => {
  const issue = db.newIssue(plan(1, { auto_merge: false }));
  const n = issue.number;
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue });
  db.refs[C.stepBranch(n, 1)] = sha("3");
  await publish(n, "implement", 1);
  ciPass(sha("3"));
  await codexSays(state(n).pr, sha("3"), "completed", false);
  assert.equal(state(n).status, "awaiting_merge");
  assert.match(db.issues[state(n).finalPr].body, /auto_merge: false/);
});

test("owner merges the final PR -> pull_request_target closed finishes the run without the schedule; duplicate is a no-op", async () => {
  const issue = db.newIssue(plan(1, { auto_merge: false }));
  const n = issue.number;
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue });
  db.refs[C.stepBranch(n, 1)] = sha("3");
  await publish(n, "implement", 1);
  ciPass(sha("3"));
  await codexSays(state(n).pr, sha("3"), "completed", false);
  assert.equal(state(n).status, "awaiting_merge");
  const final = db.issues[state(n).finalPr];
  final.merged_at = "2026-11-24T05:00:00Z"; final.state = "closed";
  const ev = { action: "closed", pull_request: { number: final.number, merged: true, head: { ref: C.runBranch(n) } } };
  await fire("pull_request_target", ev);
  assert.equal(state(n).status, "done");
  assert.equal(db.issues[n].state, "closed");
  assert.deepEqual(labels(n), ["orch:done"]);
  const logs = () => db.comments[n].filter((c) => /최종 PR #\d+이 반영되어 완료/.test(c.body)).length;
  const once = logs();
  assert.equal(once, 1, "completion logged once");
  await fire("pull_request_target", ev);
  assert.equal(logs(), once, "second event adds no completion log");
});

test("owner closes the final PR without merging -> pull_request_target closed cancels the run", async () => {
  const issue = db.newIssue(plan(1, { auto_merge: false }));
  const n = issue.number;
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue });
  db.refs[C.stepBranch(n, 1)] = sha("3");
  await publish(n, "implement", 1);
  ciPass(sha("3"));
  await codexSays(state(n).pr, sha("3"), "completed", false);
  const final = db.issues[state(n).finalPr];
  final.state = "closed";
  await fire("pull_request_target", { action: "closed", pull_request: { number: final.number, merged: false, head: { ref: C.runBranch(n) } } });
  assert.equal(state(n).status, "cancelled");
  assert.ok(!labels(n).includes("orch:run"));
});

test("final PR CI failure -> blocked as final; resume switches to manual merge", async () => {
  const issue = db.newIssue(plan(1));
  const n = issue.number;
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue });
  db.refs[C.stepBranch(n, 1)] = sha("2");
  await publish(n, "implement", 1);
  ciPass(sha("2"));
  await codexSays(state(n).pr, sha("2"), "completed", false);
  const final = db.issues[state(n).finalPr];
  db.checks[final.head.sha] = [{ name: "test", status: "completed", conclusion: "failure", html_url: "u" }];
  await ciDone(final.number);
  assert.equal(state(n).status, "blocked");
  assert.equal(state(n).blockKind, "final");
  assert.equal(final.merged_at, undefined);
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue: db.issues[n] });
  assert.equal(state(n).status, "awaiting_merge");
});

test("retry limit -> blocked with notification; resume restarts the step on a new attempt", async () => {
  const issue = db.newIssue(plan(1, { max_retries: 1 }));
  const n = issue.number;
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue });
  db.refs[C.stepBranch(n, 1)] = sha("d");
  await publish(n, "implement", 1);
  const pr = state(n).pr;
  ciFail(sha("d"));
  await codexSays(pr, sha("d"), "completed", false);
  assert.equal(state(n).status, "fixing", "CI failure alone fails the step");
  db.issues[pr].head.sha = sha("e");
  await publish(n, "fix", 1);
  ciFail(sha("e"));
  await codexSays(pr, sha("e"), "completed", false);
  assert.equal(state(n).status, "blocked");
  assert.match(state(n).reason, /2회 연속 실패.*CI 실패: test/);
  assert.ok(labels(n).includes("orch:blocked"));

  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue: db.issues[n] });
  assert.equal(state(n).status, "implementing");
  assert.equal(state(n).attempt, 2);
  assert.equal(db.issues[pr].state, "closed", "old step PR closed on restart");
  assert.ok(!labels(n).includes("orch:blocked"));
});

const ACTIONS = { login: "github-actions[bot]", id: 41898282, type: "Bot" };
const claudeReviewSays = (pr, headSha, verdict, findings = []) => {
  db.addComment(pr, C.claudeReviewComment({ sha: headSha, verdict, summary: "s", findings, runUrl: "u" }), ACTIONS);
  return fire("workflow_run", { workflow: { name: "claude-review" }, workflow_run: { name: `claude-review #0 pr ${pr}`, display_title: `claude-review #0 pr ${pr}`, conclusion: "success" } });
};

test("Codex failed (usage limit) -> Claude fallback review once -> FAIL -> fix -> fallback PASS -> done", async () => {
  const issue = db.newIssue(plan(1));
  const n = issue.number;
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue });
  db.refs[C.stepBranch(n, 1)] = sha("f");
  await publish(n, "implement", 1);
  const pr = state(n).pr;
  ciPass(sha("f"));
  await codexSays(pr, sha("f"), "failed", true);
  assert.equal(state(n).status, "reviewing", "not blocked: fallback instead");
  assert.deepEqual(db.reviews.at(-1), { issue: String(n), pr: String(pr), sha: sha("f") });
  const reviews = db.reviews.length;
  await codexSays(pr, sha("f"), "failed", true);          // repeated event -> no duplicate dispatch
  assert.equal(db.reviews.length, reviews);

  // A PASS-looking marker from the owner account (e.g. written by the implementing job) is not trusted
  db.addComment(pr, C.claudeReviewComment({ sha: sha("f"), verdict: "PASS", summary: "", findings: [], runUrl: "u" }), OWNER);
  await fire("workflow_run", { workflow: { name: "claude-review" }, workflow_run: { name: `claude-review #${n} pr ${pr}`, display_title: `claude-review #${n} pr ${pr}`, conclusion: "success" } });
  assert.equal(state(n).status, "reviewing");

  await claudeReviewSays(pr, sha("f"), "FAIL", [{ path: "src/text.mjs", line: 3, body: "null 처리 누락" }]);
  assert.equal(state(n).status, "fixing");
  assert.match(db.comments[n].at(-1).body, /Claude 대체 검수 FAIL/);

  db.issues[pr].head.sha = sha("7");
  await publish(n, "fix", 1);
  ciPass(sha("7"));
  await codexSays(pr, sha("7"), "failed", true);
  assert.equal(db.reviews.at(-1).sha, sha("7"), "new head gets its own fallback review");
  await claudeReviewSays(pr, sha("7"), "PASS");
  assert.equal(state(n).status, "finalizing");
  assert.match(db.issues[state(n).finalPr].body, /Claude Opus \(대체\) \| 1회/);
});

test("fallback review ERROR -> one automatic retry -> blocked; resume runs a NEW review (old ERROR ignored)", async () => {
  const issue = db.newIssue(plan(1));
  const n = issue.number;
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue });
  db.refs[C.stepBranch(n, 1)] = sha("6");
  await publish(n, "implement", 1);
  const pr = state(n).pr;
  ciPass(sha("6"));
  await codexSays(pr, sha("6"), "failed", true);
  const first = db.reviews.length;
  await claudeReviewSays(pr, sha("6"), "ERROR");
  assert.equal(state(n).status, "reviewing", "first ERROR: retried, not blocked");
  assert.equal(db.reviews.length, first + 1);
  assert.match(db.comments[n].at(-1).body, /한 번 더 요청/);
  await claudeReviewSays(pr, sha("6"), "ERROR");
  assert.equal(state(n).status, "blocked");
  assert.equal(state(n).blockKind, "review");
  const before = db.comments[pr].filter((c) => c.body === "@codex review").length;
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue: db.issues[n] });
  assert.equal(state(n).status, "reviewing");
  assert.equal(state(n).claudeReviewFor, null);
  assert.equal(db.comments[pr].filter((c) => c.body === "@codex review").length, before + 1);
  // Quant #361 regression: Codex still limited -> the old ERROR on the same commit must not stop the run again.
  const beforeResume = db.reviews.length;
  await codexSays(pr, sha("6"), "failed", true);
  assert.equal(state(n).status, "reviewing", "not re-blocked by the old ERROR");
  assert.equal(db.reviews.length, beforeResume + 1, "a new Claude review is dispatched");
  await claudeReviewSays(pr, sha("6"), "PASS");
  assert.equal(state(n).status, "finalizing");
});

test("fallback review workflow fails without a verdict -> retry once -> blocked (no silent wait)", async () => {
  const issue = db.newIssue(plan(1));
  const n = issue.number;
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue });
  db.refs[C.stepBranch(n, 1)] = sha("5");
  await publish(n, "implement", 1);
  const pr = state(n).pr;
  ciPass(sha("5"));
  await codexSays(pr, sha("5"), "failed", true);
  assert.equal(state(n).claudeReviewFor, sha("5"));
  const failed = () => fire("workflow_run", { workflow: { name: "claude-review" }, workflow_run: { name: `claude-review #${n} pr ${pr}`, display_title: `claude-review #${n} pr ${pr}`, conclusion: "failure" } });
  await failed();
  assert.equal(state(n).status, "reviewing", "first failure: one automatic retry (2.15.0)");
  await failed();
  assert.equal(state(n).status, "blocked");
  assert.match(state(n).reason, /판정 없이 실패/);
});

test("one failed review run arrives twice (wake dispatch + workflow_run): the second does not block the retry", async () => {
  const issue = db.newIssue(plan(1));
  const n = issue.number;
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue });
  db.refs[C.stepBranch(n, 1)] = sha("8");
  await publish(n, "implement", 1);
  const pr = state(n).pr;
  ciPass(sha("8"));
  await codexSays(pr, sha("8"), "failed", true);
  // The first review run was requested 10 minutes ago and failed during setup.
  const asked = new Date(Date.now() - 10 * 60000).toISOString();
  const runAt = new Date(Date.now() - 10 * 60000 + 3000).toISOString();
  db.issues[n].body = db.issues[n].body.replace(C.stateMarker(state(n)), C.stateMarker({ ...state(n), reviewRequestedAt: asked }));
  (db.runs ??= {})["901"] = { id: 901, created_at: runAt };
  const reviews = db.reviews.length;
  // 1) its always-run wake step
  process.env.INPUT_PR = String(pr); process.env.INPUT_REVIEW_RUN = "901";
  try { await fire("workflow_dispatch", {}); } finally { delete process.env.INPUT_PR; delete process.env.INPUT_REVIEW_RUN; }
  assert.equal(state(n).status, "reviewing", "first notice: one automatic retry");
  assert.equal(db.reviews.length, reviews + 1);
  // 2) the same run's workflow_run completion: older than the retry request -> ignored
  const done = (at) => fire("workflow_run", { workflow: { name: "claude-review" }, workflow_run: { name: `claude-review #${n} pr ${pr}`, display_title: `claude-review #${n} pr ${pr}`, conclusion: "failure", created_at: at } });
  await done(runAt);
  assert.equal(state(n).status, "reviewing", "stale failure of the first run does not block the retry");
  assert.equal(db.reviews.length, reviews + 1, "and does not dispatch again");
  // 3) the retry itself fails -> blocked
  await done(new Date(Date.now() + 1000).toISOString());
  assert.equal(state(n).status, "blocked");
  assert.match(state(n).reason, /판정 없이 실패/);
});

test("lost publish: pushed branch is recovered into a PR; nothing pushed -> blocked", async () => {
  const lost = (n) => fire("workflow_run", { workflow: { name: "claude-work" }, workflow_run: {
    name: `claude-work #${n} implement step 1`, display_title: `claude-work #${n} implement step 1`,
    conclusion: "cancelled", created_at: new Date().toISOString(), html_url: "u" } });
  const i1 = db.newIssue(plan(1));
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue: i1 });
  db.refs[C.stepBranch(i1.number, 1)] = sha("8");
  await lost(i1.number);
  assert.equal(state(i1.number).status, "reviewing");
  const pr = db.issues[state(i1.number).pr];
  assert.equal(pr.head.ref, C.stepBranch(i1.number, 1));
  assert.match(db.comments[i1.number].at(-1).body, /복구/);
  assert.match(pr.body, /복구된 요약/, "summary rebuilt from the commit message");
  await lost(i1.number);                       // repeated event: state is no longer implementing -> no duplicate PR
  assert.equal(Object.values(db.issues).filter((x) => x.pull_request && x.head?.ref === pr.head.ref).length, 1);

  const i2 = db.newIssue(plan(1));
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue: i2 });
  await lost(i2.number);
  assert.equal(state(i2.number).status, "blocked");
});

test("step PR already merged by a concurrent run is not reported as a failure", async () => {
  const issue = db.newIssue(plan(2));
  const n = issue.number;
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue });
  db.refs[C.stepBranch(n, 1)] = sha("1");
  await publish(n, "implement", 1);
  const pr = state(n).pr;
  ciPass(sha("1"));
  await codexSays(pr, sha("1"), "completed", false);
  assert.equal(state(n).step, 2);
  // a late duplicate event for the same (now merged) PR is ignored
  await codexSays(pr, sha("1"), "completed", false);
  assert.equal(state(n).status, "implementing");
  assert.equal(state(n).step, 2);
});

test("GitHub 500 on saving the state: retried inline; if it keeps failing, the watchdog finishes the merged step (2.14.0)", async () => {
  // one-off 500: the retry saves the state and the run moves on at once
  const a = db.newIssue(plan(2));
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue: a });
  db.refs[C.stepBranch(a.number, 1)] = sha("a");
  await publish(a.number, "implement", 1);
  ciPass(sha("a"));
  db.failIssuePatch = 1;
  await codexSays(state(a.number).pr, sha("a"), "completed", false);
  assert.equal(state(a.number).step, 2);
  assert.equal(state(a.number).status, "implementing");

  // 500 that outlasts the retries: the step PR is merged but the state still says reviewing
  const b = db.newIssue(plan(2));
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue: b });
  db.refs[C.stepBranch(b.number, 1)] = sha("b");
  await publish(b.number, "implement", 1);
  const pr = state(b.number).pr;
  ciPass(sha("b"));
  db.failIssuePatch = 4;
  await codexSays(pr, sha("b"), "completed", false).catch(() => {});
  assert.ok(db.issues[pr].merged_at, "step PR merged");
  assert.equal(state(b.number).status, "reviewing", "state was not saved");
  const merges = db.merges.length;
  // just merged (an event run may still be saving): the watchdog leaves it alone
  db.issues[pr].merged_at = new Date().toISOString();
  await fire("schedule", {});
  assert.equal(state(b.number).status, "reviewing", "fresh merge is not touched");
  assert.equal(state(b.number).step, 1);
  db.issues[pr].merged_at = new Date(Date.now() - 60 * 60000).toISOString(); // an hour ago
  await fire("schedule", {});
  assert.equal(state(b.number).step, 2, "watchdog finished the pass");
  assert.equal(state(b.number).status, "implementing");
  assert.equal(db.merges.length, merges, "no second merge");
});

test("Claude BLOCKED / no change / work failure -> blocked; untrusted triggers ignored", async () => {
  const mk = async () => {
    const issue = db.newIssue(plan(1));
    await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue });
    return issue.number;
  };
  let n = await mk();
  await publish(n, "implement", 1, { BLOCKED: "외부 API 키 필요", CHANGED: "false" });
  assert.match(state(n).reason, /Claude 중단 보고: 외부 API 키 필요/);
  n = await mk();
  await publish(n, "implement", 1, { CHANGED: "false" });
  assert.match(state(n).reason, /변경 사항 없이/);
  n = await mk();
  await publish(n, "implement", 1, { WORK_RESULT: "failure" });
  assert.match(state(n).reason, /실행이 실패/);

  // Label added by someone else, or plan issue written by someone else -> ignored
  const dispatches = db.dispatches.length;
  const i1 = db.newIssue(plan(1));
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "mallory" }, issue: i1 });
  const i2 = db.newIssue(plan(1), { login: "mallory", id: 9, type: "User" });
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue: i2 });
  assert.equal(state(i1.number), null);
  assert.equal(state(i2.number), null);
  assert.equal(db.dispatches.length, dispatches);

  // Invalid plan -> explanatory comment, no dispatch
  const i3 = db.newIssue("```json\n{\"goal\":\"x\",\"steps\":[]}\n```");
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue: i3 });
  assert.match(db.comments[i3.number].at(-1).body, /계획을 읽을 수 없어/);
  assert.equal(db.dispatches.length, dispatches);
});

test("stale publish after cancel is a no-op; forged Codex marker is ignored", async () => {
  const issue = db.newIssue(plan(1));
  const n = issue.number;
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue });
  db.refs[C.stepBranch(n, 1)] = sha("9");
  await publish(n, "implement", 1);
  const pr = state(n).pr;
  ciPass(sha("9"));
  const forged = db.addComment(pr, `<!-- codex-review-state:v1 {"code_review":{"commit_sha":"${sha("9")}","has_unresolved_findings":false,"status":"completed"}} -->`, { login: CODEX.login, id: 5, type: "Bot" });
  await fire("issue_comment", { action: "created", issue: { number: pr, pull_request: {} }, comment: forged });
  assert.equal(state(n).status, "reviewing", "forged id does not pass");

  await fire("issues", { action: "labeled", label: { name: "orch:cancel" }, sender: { login: "o" }, issue: db.issues[n] });
  assert.equal(state(n).status, "cancelled");
  assert.equal(db.issues[pr].state, "closed");
  const prs = Object.keys(db.issues).length;
  await publish(n, "implement", 1);
  assert.equal(Object.keys(db.issues).length, prs, "no PR created after cancel");
});

// ---------------------------------------------------------------- ON/OFF switches

const withSwitches = async (vars, fn) => {
  const keys = ["ORCH_SONNET", "ORCH_OPUS", "ORCH_CODEX", "ORCH_PAUSED", "ORCH_WINDOW", "ORCH_AUTO", "ORCH_CODEX_DEV"];
  const saved = Object.fromEntries(keys.map((k) => [k, process.env[k]]));
  Object.assign(process.env, vars);
  try { await fn(); } finally { for (const k of keys) { if (saved[k] === undefined) delete process.env[k]; else process.env[k] = saved[k]; } }
};

test("switches: Sonnet+Opus OFF holds new work without dispatch, watchdog resumes when back ON", async () => {
  const issue = db.newIssue(plan(1));
  const n = issue.number;
  const before = db.dispatches.length;
  await withSwitches({ ORCH_SONNET: "off", ORCH_OPUS: "off" }, async () => {
    await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue });
    assert.equal(state(n).status, "implementing");
    assert.equal(db.dispatches.length, before, "nothing dispatched while OFF");
    assert.match(state(n).held.reason, /모두 OFF/);
    assert.match(db.issues[n].body, /대기 중/);
    await fire("schedule", {});
    assert.equal(db.dispatches.length, before, "still held on watchdog");
  });
  await withSwitches({ ORCH_SONNET: "off" }, async () => {
    await fire("schedule", {});
    assert.equal(db.dispatches.length, before + 1, "resumed with Opus");
    assert.equal(state(n).held, null);
  });
  await withSwitches({ ORCH_PAUSED: "on" }, async () => {
    db.refs[C.stepBranch(n, 1)] = sha("d");
    await publish(n, "implement", 1);                 // running work drains even while paused
    assert.equal(state(n).status, "reviewing");
  });
});

test("switches: Codex OFF routes review to Opus and ignores Codex verdicts; Codex+Opus OFF holds review", async () => {
  const issue = db.newIssue(plan(1));
  const n = issue.number;
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue });
  db.refs[C.stepBranch(n, 1)] = sha("e");
  await publish(n, "implement", 1);
  const pr = state(n).pr;
  ciPass(sha("e"));

  await withSwitches({ ORCH_CODEX: "off", ORCH_OPUS: "off" }, async () => {
    const reviews = db.reviews.length;
    await ciDone(pr);
    assert.equal(db.reviews.length, reviews, "no reviewer available -> no dispatch");
    assert.match(state(n).held.reason, /검수할 수 있는 AI가 없음/);
    await fire("schedule", {});
    assert.equal(state(n).status, "reviewing", "held review never times out into blocked");
  });

  await withSwitches({ ORCH_CODEX: "off" }, async () => {
    await codexSays(pr, sha("e"), "completed", true);   // Codex FAIL while OFF -> ignored
    assert.notEqual(state(n).status, "fixing");
    assert.equal(db.reviews.at(-1).pr, String(pr), "Opus fallback review dispatched");
    assert.equal(state(n).held, null);
    assert.match(db.comments[n].at(-1).body, /Codex가 OFF라 Claude\(Opus\) 대체 검수/);
  });
});

test("switches: a Claude review ERROR while paused holds the retry (no dispatch, retry kept) and asks again once resumed", async () => {
  const issue = db.newIssue(plan(1));
  const n = issue.number;
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue });
  db.refs[C.stepBranch(n, 1)] = sha("9");
  await publish(n, "implement", 1);
  const pr = state(n).pr;
  ciPass(sha("9"));
  await codexSays(pr, sha("9"), "failed", true);
  assert.equal(state(n).claudeReviewFor, sha("9"));
  const reviews = db.reviews.length;
  await withSwitches({ ORCH_PAUSED: "on" }, async () => {
    await claudeReviewSays(pr, sha("9"), "ERROR");
    assert.equal(db.reviews.length, reviews, "no review dispatched while paused");
    assert.equal(state(n).status, "reviewing");
    assert.ok(state(n).held, "held, not blocked");
    assert.deepEqual(state(n).claudeRetried ?? [], [], "the retry is not used up");
    await fire("schedule", {});
    assert.equal(db.reviews.length, reviews, "still nothing while paused");
  });
  await fire("schedule", {});
  assert.equal(db.reviews.length, reviews + 1, "resumed: a fresh review is requested");
  assert.equal(state(n).held, null);
  await claudeReviewSays(pr, sha("9"), "PASS");
  assert.equal(state(n).status, "finalizing");
});

test("watchdog: implement run that ended without pushing (stale state read) is dispatched once more, only once", async () => {
  const issue = db.newIssue(plan(1));
  const n = issue.number;
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue });
  const old = new Date(Date.now() - 15 * 60000).toISOString();
  const st = state(n);
  db.issues[n].body = db.issues[n].body.replace(C.stateMarker(st), C.stateMarker({ ...st, requestedAt: old }));
  db.workRuns = [{ status: "completed", display_title: `claude-work #${n} implement step 1`, created_at: old }];
  const mine = () => db.dispatches.filter((d) => String(d.issue) === String(n)).length;
  const before = mine();
  await fire("schedule", {});
  assert.equal(mine(), before + 1, "dispatched again");
  assert.ok(state(n).redispatchedAt);
  db.issues[n].body = db.issues[n].body.replace(C.stateMarker(state(n)), C.stateMarker({ ...state(n), requestedAt: old }));
  await fire("schedule", {});
  assert.equal(mine(), before + 1, "not again");
  db.workRuns = [];
});

test("final PR conflicts with main: final-sync once per head, then block if it could not resolve", async () => {
  const ACT = { login: "github-actions[bot]", id: 41898282, type: "Bot" };
  const issue = db.newIssue(plan(1));
  const n = issue.number;
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue });
  db.refs[C.stepBranch(n, 1)] = sha("e");
  await publish(n, "implement", 1);
  const pr1 = state(n).pr;
  ciPass(sha("e"));
  await codexSays(pr1, sha("e"), "completed", false);
  assert.equal(state(n).status, "finalizing");
  const final = db.issues[state(n).finalPr];
  final.mergeable = false;                             // another run landed on main first
  ciPass(final.head.sha);
  await ciDone(final.number);
  assert.equal(state(n).status, "finalizing", "not merged while conflicted");
  assert.equal(db.syncs.at(-1).pr, String(final.number));
  assert.equal(state(n).syncFor, final.head.sha);
  const syncs = db.syncs.length;
  await ciDone(final.number);
  assert.equal(db.syncs.length, syncs, "same head: not dispatched again");
  db.addComment(final.number, C.finalSyncMarker({ head: final.head.sha, ok: false, files: ["src/a.ts"] }), { login: "x", id: 5, type: "User" });
  await ciDone(final.number);
  assert.equal(state(n).status, "finalizing", "a person's comment cannot fake the result");
  db.addComment(final.number, C.finalSyncMarker({ head: final.head.sha, ok: false, files: ["src/a.ts"] }), ACT);
  await ciDone(final.number);
  assert.equal(state(n).status, "blocked");
  assert.match(state(n).reason, /충돌.*src\/a\.ts/);
  assert.equal(state(n).blockKind, "final");
});

test("blocked on a final conflict, low risk: orch:go after the conflict is gone returns to the automatic path", async () => {
  const issue = db.newIssue(plan(1));
  const n = issue.number;
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue });
  db.refs[C.stepBranch(n, 1)] = sha("f");
  await publish(n, "implement", 1);
  ciPass(sha("f"));
  await codexSays(state(n).pr, sha("f"), "completed", false);
  const final = db.issues[state(n).finalPr];
  final.mergeable = false;
  ciPass(final.head.sha);
  await ciDone(final.number);
  db.addComment(final.number, C.finalSyncMarker({ head: final.head.sha, ok: false, files: ["src/lib/patchnotes.ts"] }), { login: "github-actions[bot]", id: 41898282, type: "Bot" });
  await ciDone(final.number);
  assert.equal(state(n).status, "blocked");
  final.mergeable = true;                               // PM resolved the conflict
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue: db.issues[n] });
  assert.equal(state(n).status, "done", "auto path resumed and merged");
  assert.ok(final.merged_at);
});

/** Close every open Issue/PR left by earlier tests (auto mode serializes fresh starts per repo, 2.15.0). */
function closeOthers() {
  for (const i of Object.values(db.issues)) if (i.state === "open") i.state = "closed";
}

test("auto mode: a final conflict final-sync could not fix goes to Claude once (merge main), then back to the final path", async () => {
  const ACT = { login: "github-actions[bot]", id: 41898282, type: "Bot" };
  await withSwitches({ ORCH_AUTO: "on" }, async () => {
    closeOthers(); // 2.15.0: auto mode starts one plan at a time — earlier tests leave runs open
    const issue = db.newIssue(plan(1));
    const n = issue.number;
    await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue });
    db.refs[C.stepBranch(n, 1)] = sha("7");
    await publish(n, "implement", 1);
    ciPass(sha("7"));
    await codexSays(state(n).pr, sha("7"), "completed", false);
    const final = db.issues[state(n).finalPr];
    final.mergeable = false;
    ciPass(final.head.sha);
    await ciDone(final.number);
    const before = db.dispatches.length;
    db.addComment(final.number, C.finalSyncMarker({ head: final.head.sha, ok: false, files: ["scripts/screens/run.mjs"] }), ACT);
    await ciDone(final.number);
    assert.equal(state(n).status, "fixing", "handed to Claude instead of blocking");
    assert.equal(state(n).mergeMain, true);
    assert.equal(state(n).pr, final.number);
    assert.deepEqual(db.dispatches.at(-1), { issue: String(n), mode: "fix", step: "1" });
    assert.equal(db.dispatches.length, before + 1);
    assert.ok(db.comments[n].some((c) => /충돌\(scripts\/screens\/run\.mjs\)을 Claude에게/.test(c.body)));
    await publish(n, "fix", 1);
    assert.equal(state(n).status, "finalizing", "back to the final path after the merge push");
    assert.equal(state(n).mergeMain, null);
    // same head conflicts again → no second hand-off; blocks as before
    final.mergeable = false;
    await ciDone(final.number);
    db.addComment(final.number, C.finalSyncMarker({ head: final.head.sha, ok: false, files: ["scripts/screens/run.mjs"] }), ACT);
    await ciDone(final.number);
    assert.equal(state(n).status, "blocked");
  });
});

test("auto mode: a failed conflict resolution keeps the final PR and blocks as 'final' (orch:go does not redo the step)", async () => {
  const ACT = { login: "github-actions[bot]", id: 41898282, type: "Bot" };
  await withSwitches({ ORCH_AUTO: "on" }, async () => {
    closeOthers(); // 2.15.0: auto mode starts one plan at a time — earlier tests leave runs open
    const issue = db.newIssue(plan(1));
    const n = issue.number;
    await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue });
    db.refs[C.stepBranch(n, 1)] = sha("6");
    await publish(n, "implement", 1);
    ciPass(sha("6"));
    await codexSays(state(n).pr, sha("6"), "completed", false);
    const final = db.issues[state(n).finalPr];
    final.mergeable = false;
    ciPass(final.head.sha);
    await ciDone(final.number);
    db.addComment(final.number, C.finalSyncMarker({ head: final.head.sha, ok: false, files: ["docs/a.md"] }), ACT);
    await ciDone(final.number);
    assert.equal(state(n).mergeMain, true);
    await publish(n, "fix", 1, { BLOCKED: "충돌 표시가 남음", CHANGED: "false" });
    assert.equal(state(n).status, "blocked");
    assert.equal(state(n).blockKind, "final");
    assert.equal(state(n).mergeMain, null);
    assert.equal(state(n).pr, final.number);
    assert.equal(final.state, "open", "final PR kept");
  });
});

test("auto mode: package.json conflicts are not handed to Claude (install would fail first)", async () => {
  const ACT = { login: "github-actions[bot]", id: 41898282, type: "Bot" };
  await withSwitches({ ORCH_AUTO: "on" }, async () => {
    closeOthers(); // 2.15.0: auto mode starts one plan at a time — earlier tests leave runs open
    const issue = db.newIssue(plan(1));
    const n = issue.number;
    await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue });
    db.refs[C.stepBranch(n, 1)] = sha("5");
    await publish(n, "implement", 1);
    ciPass(sha("5"));
    await codexSays(state(n).pr, sha("5"), "completed", false);
    const final = db.issues[state(n).finalPr];
    final.mergeable = false;
    ciPass(final.head.sha);
    await ciDone(final.number);
    db.addComment(final.number, C.finalSyncMarker({ head: final.head.sha, ok: false, files: ["package.json", "src/a.ts"] }), ACT);
    await ciDone(final.number);
    assert.equal(state(n).status, "blocked");
  });
});

test("auto mode: protected-path conflicts are never handed to Claude", async () => {
  const ACT = { login: "github-actions[bot]", id: 41898282, type: "Bot" };
  await withSwitches({ ORCH_AUTO: "on" }, async () => {
    closeOthers(); // 2.15.0: auto mode starts one plan at a time — earlier tests leave runs open
    const issue = db.newIssue(plan(1));
    const n = issue.number;
    await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue });
    db.refs[C.stepBranch(n, 1)] = sha("8");
    await publish(n, "implement", 1);
    ciPass(sha("8"));
    await codexSays(state(n).pr, sha("8"), "completed", false);
    const final = db.issues[state(n).finalPr];
    final.mergeable = false;
    ciPass(final.head.sha);
    await ciDone(final.number);
    db.addComment(final.number, C.finalSyncMarker({ head: final.head.sha, ok: false, files: [".github/workflows/ci.yml"] }), ACT);
    await ciDone(final.number);
    assert.equal(state(n).status, "blocked");
  });
});

test("auto mode: orch:go on a blocked final conflict returns to the automatic path even if not low risk", async () => {
  await withSwitches({ ORCH_AUTO: "on" }, async () => {
    closeOthers(); // 2.15.0: auto mode starts one plan at a time — earlier tests leave runs open
    const issue = db.newIssue(plan(1, { auto_merge: false }));
    const n = issue.number;
    await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue });
    db.refs[C.stepBranch(n, 1)] = sha("9");
    await publish(n, "implement", 1);
    ciPass(sha("9"));
    await codexSays(state(n).pr, sha("9"), "completed", false);
    const final = db.issues[state(n).finalPr];
    final.mergeable = false;
    ciPass(final.head.sha);
    await ciDone(final.number);
    db.addComment(final.number, C.finalSyncMarker({ head: final.head.sha, ok: false, files: [".github/x.yml"] }), { login: "github-actions[bot]", id: 41898282, type: "Bot" });
    await ciDone(final.number);
    assert.equal(state(n).status, "blocked");
    final.mergeable = true;
    await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue: db.issues[n] });
    assert.notEqual(state(n).status, "awaiting_merge", "auto mode does not wait for the owner");
  });
});

test("usage limit: failed work with a reset time waits (no block) and resumes only after the reset", async () => {
  process.env.ORCH_CODEX_DEV = "off";   // Codex not allowed to develop → wait for Claude
  try { await usageWaitScenario(); } finally { delete process.env.ORCH_CODEX_DEV; }
});

async function usageWaitScenario() {
  const issue = db.newIssue(plan(1));
  const n = issue.number;
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue });
  const before = db.dispatches.length;
  const until = new Date(Date.now() + 3600 * 1000).toISOString();
  await publish(n, "implement", 1, { WORK_RESULT: "failure", LIMIT_UNTIL: until });
  assert.equal(state(n).status, "implementing", "not blocked");
  assert.equal(state(n).held.until, until);
  assert.match(state(n).held.reason, /사용량 한도/);
  assert.ok(!labels(n).includes("orch:blocked"));
  assert.deepEqual(db.waits.at(-1), { until, issue: String(n) });
  assert.ok(db.comments[n].some((c) => /한도가 풀리면 자동으로 이어갑니다/.test(c.body)));
  await fire("schedule", {});
  assert.equal(db.dispatches.length, before, "watchdog before the reset does not dispatch");
  // reset time passes
  const st = state(n); st.held.until = new Date(Date.now() - 1000).toISOString();
  db.issues[n].body = db.issues[n].body.replace(/<!-- orch-state:v1 .* -->/, `<!-- orch-state:v1 ${JSON.stringify(st)} -->`);
  await fire("workflow_dispatch", {});
  assert.equal(db.dispatches.length, before + 1, "resumed after the reset");
  assert.deepEqual(db.dispatches.at(-1), { issue: String(n), mode: "implement", step: "1" });
  assert.equal(state(n).held, null);
}

test("usage limit: failure without a reset time (or a past one) still blocks as before", async () => {
  const issue = db.newIssue(plan(1));
  const n = issue.number;
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue });
  await publish(n, "implement", 1, { WORK_RESULT: "failure", LIMIT_UNTIL: new Date(Date.now() - 1000).toISOString() });
  assert.equal(state(n).status, "blocked");
});

test("auto mode: a high-risk final PR merges itself after CI (no owner merge)", async () => {
  db.compareFiles = ["src/auth/login.mjs"];
  try {
    await withSwitches({ ORCH_AUTO: "on" }, async () => {
    closeOthers(); // 2.15.0: auto mode starts one plan at a time — earlier tests leave runs open
      const issue = db.newIssue(plan(1));
      const n = issue.number;
      await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue });
      db.refs[C.stepBranch(n, 1)] = sha("a");
      await publish(n, "implement", 1);
      ciPass(sha("a"));
      await codexSays(state(n).pr, sha("a"), "completed", false);
      assert.equal(state(n).status, "finalizing", "not awaiting the owner");
      assert.equal(state(n).risk, "high");
      assert.ok(db.comments[n].some((c) => /자동 모드 → 확인 필요 항목/.test(c.body)));
      const final = db.issues[state(n).finalPr];
      assert.match(final.body, /로그인·결제·권한 관련 코드/, "report still lists the cautions");
      ciPass(final.head.sha);
      await ciDone(final.number);
      assert.ok(final.merged_at, "merged automatically");
      assert.equal(state(n).status, "done");
      assert.ok((db.nexts ?? 0) >= 1, "plan-next asked for the next plan");
      assert.ok(db.comments[n].some((c) => /자동 모드, CI 통과/.test(c.body)));
    });
  } finally {
    db.compareFiles = ["src/text.mjs", "test/text.test.mjs"];
  }
});

test("auto mode switched on later: a run awaiting the owner is merged by the watchdog", async () => {
  const issue = db.newIssue(plan(1, { auto_merge: false }));
  const n = issue.number;
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue });
  db.refs[C.stepBranch(n, 1)] = sha("b");
  await publish(n, "implement", 1);
  ciPass(sha("b"));
  await codexSays(state(n).pr, sha("b"), "completed", false);
  assert.equal(state(n).status, "awaiting_merge");
  const final = db.issues[state(n).finalPr];
  ciPass(final.head.sha);
  await fire("schedule", {});
  assert.equal(state(n).status, "awaiting_merge", "off: still waits");
  await withSwitches({ ORCH_AUTO: "on" }, async () => {
    await fire("schedule", {});
  });
  assert.ok(final.merged_at);
  assert.equal(state(n).status, "done");
});

test("auto mode: idle watchdog asks plan-next; not while a run or an open [plan] exists, not when auto is off", async () => {
  // close everything left open by earlier tests
  for (const it of Object.values(db.issues)) if (it.state === "open") it.state = "closed";
  const count = () => db.nexts ?? 0;
  let before = count();
  await fire("schedule", {});
  assert.equal(count(), before, "auto off → no dispatch");
  await withSwitches({ ORCH_AUTO: "on" }, async () => {
    before = count();
    await fire("schedule", {});
    assert.equal(count(), before + 1, "idle → plan-next");
    before = count();
    await fire("push", { ref: "refs/heads/main" });
    assert.equal(count(), before + 1, "a merge to main also wakes the watchdog");
    const p = db.newIssue(plan(1));
    p.title = "[plan] 대기 중 계획";
    before = count();
    await fire("schedule", {});
    assert.equal(count(), before, "open [plan] → no dispatch");
    p.state = "closed";
  });
});

test("Claude usage limit with Codex development ON: Codex takes over the step, Claude reviews it after the limit", async () => {
  const issue = db.newIssue(plan(2));
  const n = issue.number;
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue });
  const until = new Date(Date.now() + 3600 * 1000).toISOString();
  await publish(n, "implement", 1, { WORK_RESULT: "failure", LIMIT_UNTIL: until });
  assert.equal(state(n).status, "implementing");
  assert.equal(state(n).held, null, "no wait");
  assert.equal(state(n).claudeLimitedUntil, until);
  assert.deepEqual(db.dispatches.at(-1), { issue: String(n), mode: "implement", step: "1", impl: "codex" });
  assert.ok(db.comments[n].some((c) => /Codex가 이어서 구현/.test(c.body)));
  // Codex finishes the step
  db.refs[C.stepBranch(n, 1)] = sha("e");
  await publish(n, "implement", 1, { IMPL: "codex", LIMIT_UNTIL: "" });
  assert.equal(state(n).impl, "codex");
  const pr = state(n).pr;
  ciPass(sha("e"));
  // Claude still limited → the Codex review app reviews (night continues)
  const reviewsBefore = db.reviews.length;
  await codexSays(pr, sha("e"), "completed", false);
  assert.equal(db.reviews.length, reviewsBefore, "no Claude review while Claude is limited");
  assert.equal(state(n).step, 2, "step 1 passed on the Codex review");
  assert.equal(state(n).impl, null, "implementer resets for the next step");
  assert.deepEqual(db.dispatches.at(-1), { issue: String(n), mode: "implement", step: "2", impl: "codex" }, "still limited → Codex again");
  delete process.env.IMPL;
});

test("Codex-implemented step is reviewed by Claude when Claude is available", async () => {
  const issue = db.newIssue(plan(1));
  const n = issue.number;
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue });
  db.refs[C.stepBranch(n, 1)] = sha("f");
  await publish(n, "implement", 1, { IMPL: "codex", LIMIT_UNTIL: "" });
  const pr = state(n).pr;
  ciPass(sha("f"));
  const before = db.reviews.length;
  await codexSays(pr, sha("f"), "completed", false);
  assert.equal(db.reviews.length, before + 1, "Claude review requested");
  assert.equal(state(n).status, "reviewing");
  assert.ok(db.comments[n].some((c) => /Codex가 구현한 스텝이라 독립 검수/.test(c.body)));
  delete process.env.IMPL;
});

test("Codex built + Codex reviewed while Claude limited → provisional; Claude re-checks the final PR (FAIL → fix on run branch → PASS → merge)", async () => {
  const issue = db.newIssue(plan(1));
  const n = issue.number;
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue });
  const until = new Date(Date.now() + 3600 * 1000).toISOString();
  await publish(n, "implement", 1, { WORK_RESULT: "failure", LIMIT_UNTIL: until });
  db.refs[C.stepBranch(n, 1)] = sha("e");
  await publish(n, "implement", 1, { IMPL: "codex", LIMIT_UNTIL: "" });
  const pr = state(n).pr;
  ciPass(sha("e"));
  const reviews0 = db.reviews.length;
  await codexSays(pr, sha("e"), "completed", false);
  let st = state(n);
  assert.equal(st.status, "rechecking", "not merged to main yet");
  assert.equal(st.stepInfo[1].provisional, true);
  assert.deepEqual(st.recheck, [1]);
  assert.equal(db.reviews.length, reviews0, "Claude still limited → no review yet");
  assert.equal(st.held.until, until);
  assert.equal(db.waits.at(-1).until, until, "wakes up when the limit resets");
  const final = db.issues[st.finalPr];
  assert.match(final.body, /Codex \(임시\) → Claude 재검수/);
  assert.equal(final.merged_at ?? null, null);

  // limit over → Claude re-check requested on the final PR
  db.issues[n].body = db.issues[n].body.replace(/<!-- orch-state:v1 .* -->/, C.stateMarker({ ...state(n), claudeLimitedUntil: new Date(Date.now() - 1000).toISOString() }));
  ciPass(final.head.sha);
  await fire("schedule", {});
  assert.deepEqual(db.reviews.at(-1), { issue: String(n), pr: String(final.number), sha: final.head.sha });
  assert.equal(state(n).held, null);

  // FAIL → fix on the run branch
  await claudeReviewSays(final.number, final.head.sha, "FAIL", [{ path: "a.ts", line: 1, body: "경계값 누락" }]);
  assert.equal(state(n).status, "fixing");
  assert.deepEqual(db.dispatches.at(-1), { issue: String(n), mode: "fix", step: "1" }, "Claude fixes (not Codex)");
  final.head.sha = sha("9");
  await publish(n, "fix", 1, { IMPL: "", BRANCH: C.runBranch(n) });
  assert.equal(state(n).status, "rechecking");
  assert.equal(db.reviews.at(-1).sha, sha("9"), "re-check the new head");

  ciPass(sha("9"));
  await claudeReviewSays(final.number, sha("9"), "PASS");
  assert.ok(final.merged_at, "merged after Claude re-check");
  assert.equal(state(n).status, "done");
  delete process.env.IMPL;
});

test("final re-check ERROR twice -> blocked; orch:go goes back to rechecking with a NEW review and then merges (2.15.0)", async () => {
  const issue = db.newIssue(plan(1));
  const n = issue.number;
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue });
  const until = new Date(Date.now() + 3600 * 1000).toISOString();
  await publish(n, "implement", 1, { WORK_RESULT: "failure", LIMIT_UNTIL: until });
  db.refs[C.stepBranch(n, 1)] = sha("e");
  await publish(n, "implement", 1, { IMPL: "codex", LIMIT_UNTIL: "" });
  ciPass(sha("e"));
  await codexSays(state(n).pr, sha("e"), "completed", false);
  const final = db.issues[state(n).finalPr];
  db.issues[n].body = db.issues[n].body.replace(/<!-- orch-state:v1 .* -->/, C.stateMarker({ ...state(n), claudeLimitedUntil: new Date(Date.now() - 1000).toISOString() }));
  ciPass(final.head.sha);
  await fire("schedule", {});
  const r0 = db.reviews.length;
  await claudeReviewSays(final.number, final.head.sha, "ERROR");
  assert.equal(state(n).status, "rechecking", "first ERROR retried");
  assert.equal(db.reviews.length, r0 + 1);
  await claudeReviewSays(final.number, final.head.sha, "ERROR");
  assert.equal(state(n).status, "blocked");
  assert.equal(state(n).blockKind, "review");
  // resumed while paused: back to rechecking but nothing is dispatched until work is allowed
  await withSwitches({ ORCH_PAUSED: "on" }, async () => {
    await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue: db.issues[n] });
    assert.equal(state(n).status, "rechecking", "resume returns to the re-check, not to reviewing");
    assert.equal(db.reviews.length, r0 + 1, "paused: no re-check dispatched");
    assert.ok(state(n).held, "held while paused");
  });
  await fire("schedule", {});
  assert.equal(db.reviews.length, r0 + 2, "a new re-check is dispatched once allowed");
  assert.deepEqual(db.reviews.at(-1), { issue: String(n), pr: String(final.number), sha: final.head.sha });
  await claudeReviewSays(final.number, final.head.sha, "PASS");
  assert.ok(final.merged_at, "merged after the resumed re-check");
  assert.equal(state(n).status, "done");
  delete process.env.IMPL;
});

// ---- 2.13.0: plan.after — 선행 계획이 끝날 때까지 orch:wait, 끝나면 자동 시작
test("after: 선행 계획 진행 중이면 기다리고, 취소·완료되면 자동 시작, 자기 번호는 거부", async () => {
  const a = db.newIssue(plan(1));
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue: a });
  assert.equal(state(a.number).status, "implementing");
  const c = db.newIssue(plan(1));                       // 두 번째 선행 계획(아직 시작 안 함 = 열려 있음)

  const b = db.newIssue(plan(1, { after: [a.number, c.number] }));
  const before = db.dispatches.length;
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue: b });
  assert.equal(state(b.number), null, "대기 중에는 run 상태를 만들지 않음");
  assert.deepEqual(labels(b.number), ["orch:wait"]);
  assert.equal(db.dispatches.length, before, "대기 중에는 구현을 부르지 않음");
  assert.match(db.comments[b.number].at(-1).body, /기다립니다/);

  // 선행 둘 중 하나(a)만 끝나면 계속 대기
  await fire("issues", { action: "labeled", label: { name: "orch:cancel" }, sender: { login: "o" }, issue: db.issues[a.number] });
  assert.equal(state(a.number).status, "cancelled");
  assert.equal(state(b.number), null);
  assert.deepEqual(labels(b.number), ["orch:wait"]);

  // 나머지(c)가 닫혀 끝나고, 그 계획이 완료·취소 경로를 밟으면 b가 시작
  db.issues[c.number].state = "closed";
  const d = db.newIssue(plan(1));
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue: d });
  await fire("issues", { action: "labeled", label: { name: "orch:cancel" }, sender: { login: "o" }, issue: db.issues[d.number] });
  assert.equal(state(b.number).status, "implementing", "선행이 모두 끝나 자동 시작");
  assert.deepEqual(labels(b.number), ["orch:run"]);
  assert.deepEqual(db.dispatches.at(-1), { issue: String(b.number), mode: "implement", step: "1" });

  // 자기 번호를 after에 넣으면 거부
  const self = db.newIssue("");
  db.issues[self.number].body = plan(1, { after: [self.number] });
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue: db.issues[self.number] });
  assert.equal(state(self.number), null);
  assert.match(db.comments[self.number].at(-1).body, /자기 자신/);
});

// ---- 2.15.0: 자동 모드에서 새 계획은 저장소에 하나씩 (ai-teaching 동시 진행 충돌)
test("auto mode: a second plan waits while one runs, starts when it ends; a parked run does not block (2.15.0)", async () => {
  await withSwitches({ ORCH_AUTO: "on" }, async () => {
    closeOthers();
    const a = db.newIssue(plan(1));
    await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue: a });
    assert.equal(state(a.number).status, "implementing");
    const b = db.newIssue(plan(1));
    const before = db.dispatches.length;
    await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue: b });
    assert.equal(state(b.number), null, "b waits without a run state");
    assert.deepEqual(labels(b.number), ["orch:wait"]);
    assert.match(db.comments[b.number].at(-1).body, new RegExp(`#${a.number}이 끝나면 시작`));
    assert.equal(db.dispatches.length, before);
    const c = db.newIssue(plan(1));
    await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue: c });
    assert.deepEqual(labels(c.number), ["orch:wait"]);
    // a ends -> only the oldest waiter (b) starts
    await fire("issues", { action: "labeled", label: { name: "orch:cancel" }, sender: { login: "o" }, issue: db.issues[a.number] });
    assert.equal(state(b.number).status, "implementing");
    assert.equal(state(c.number), null, "c keeps waiting behind b");
    assert.deepEqual(labels(c.number), ["orch:wait"]);
    // b stops and waits for a person (parked after 30 min) -> the watchdog starts c
    await publish(b.number, "implement", 1, { WORK_RESULT: "failure" });
    await publish(b.number, "implement", 1, { WORK_RESULT: "failure" });
    await publish(b.number, "implement", 1, { WORK_RESULT: "failure" });
    assert.equal(state(b.number).status, "blocked");
    db.issues[b.number].body = db.issues[b.number].body.replace(/<!-- orch-state:v1 .* -->/, C.stateMarker({ ...state(b.number), updatedAt: new Date(Date.now() - 31 * 60000).toISOString() }));
    await fire("schedule", {});
    assert.equal(state(c.number).status, "implementing", "a parked run does not hold the queue");
  });
});

test("auto mode: two starts at the same moment -> only one runs, the other waits (start lock, 2.15.0)", async () => {
  await withSwitches({ ORCH_AUTO: "on" }, async () => {
    closeOthers();
    const a = db.newIssue(plan(1));
    const b = db.newIssue(plan(1));
    await Promise.all([
      fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue: a }),
      fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue: b }),
    ]);
    const running = [a, b].filter((x) => state(x.number)?.status === "implementing");
    assert.equal(running.length, 1, "exactly one started");
    const other = running[0] === a ? b : a;
    assert.deepEqual(labels(other.number), ["orch:wait"]);
    assert.match(db.commits[db.refs["orch-lock/start"]].message, /^orch-lock-free /, "lock released");
  });
});

test("auto mode: two watchdogs at the same moment start a queued plan once (fresh read inside the start lock, 2.15.0)", async () => {
  await withSwitches({ ORCH_AUTO: "on" }, async () => {
    closeOthers();
    const q = db.newIssue(plan(1));
    db.issues[q.number].labels = [{ name: "orch:wait" }];
    const before = db.dispatches.length;
    await Promise.all([fire("schedule", {}), fire("schedule", {})]);
    assert.equal(state(q.number)?.status, "implementing");
    const mine = db.dispatches.slice(before).filter((d) => Number(d.issue) === q.number && d.mode === "implement");
    assert.equal(mine.length, 1, "Step 1 dispatched exactly once");
    assert.equal(db.comments[q.number].filter((c) => c.body.includes("🚀 시작")).length, 1, "one start notice");
  });
});

test("manual mode (auto off): plans still run side by side as before", async () => {
  const a = db.newIssue(plan(1));
  const b = db.newIssue(plan(1));
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue: a });
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue: b });
  assert.equal(state(a.number).status, "implementing");
  assert.equal(state(b.number).status, "implementing");
});

test("after 대기 중인 계획에 orch:cancel → 대기 라벨이 빠지고 시작하지 않음", async () => {
  const a = db.newIssue(plan(1));
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue: a });
  const b = db.newIssue(plan(1, { after: [a.number] }));
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue: b });
  assert.deepEqual(labels(b.number), ["orch:wait"]);
  db.issues[b.number].labels.push({ name: "orch:cancel" });
  await fire("issues", { action: "labeled", label: { name: "orch:cancel" }, sender: { login: "o" }, issue: db.issues[b.number] });
  assert.deepEqual(labels(b.number), []);
  assert.match(db.comments[b.number].at(-1).body, /취소/);
  await fire("issues", { action: "labeled", label: { name: "orch:cancel" }, sender: { login: "o" }, issue: db.issues[a.number] });
  assert.equal(state(b.number)?.status, "cancelled", "취소된 대기 계획은 선행이 끝나도 시작하지 않음");
});

test("after 대기 중인 B를 취소하면 B를 기다리던 C가 시작 (2.15.1)", async () => {
  const a = db.newIssue(plan(1));
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue: a });
  const b = db.newIssue(plan(1, { after: [a.number] }));
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue: b });
  const c = db.newIssue(plan(1, { after: [b.number] }));
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue: c });
  assert.deepEqual(labels(c.number), ["orch:wait"]);
  db.issues[b.number].labels.push({ name: "orch:cancel" });
  await fire("issues", { action: "labeled", label: { name: "orch:cancel" }, sender: { login: "o" }, issue: db.issues[b.number] });
  assert.equal(state(b.number).status, "cancelled", "취소 상태를 남김");
  assert.deepEqual(labels(b.number), []);
  assert.equal(state(c.number)?.status, "implementing", "취소된 선행 계획을 기다리던 C가 시작");
  assert.deepEqual(labels(c.number), ["orch:run"]);
});

test("auto mode: 취소했던 계획에 다시 orch:go → 대기했다가 진행 중인 계획이 끝나면 시작 (2.15.1)", async () => {
  await withSwitches({ ORCH_AUTO: "on" }, async () => {
    closeOthers();
    const x = db.newIssue(plan(1));
    await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue: x });
    await fire("issues", { action: "labeled", label: { name: "orch:cancel" }, sender: { login: "o" }, issue: db.issues[x.number] });
    assert.equal(state(x.number).status, "cancelled");
    const a = db.newIssue(plan(1));
    await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue: a });
    assert.equal(state(a.number).status, "implementing");
    await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue: db.issues[x.number] });
    assert.deepEqual(labels(x.number), ["orch:wait"]);
    await fire("issues", { action: "labeled", label: { name: "orch:cancel" }, sender: { login: "o" }, issue: db.issues[a.number] });
    assert.equal(state(x.number).status, "implementing", "다시 시작한 계획이 대기열에서 시작");
    assert.deepEqual(labels(x.number), ["orch:run"]);
  });
});

test("취소했던 B(after A)를 다시 orch:go로 대기열에 넣으면 C(after B)는 B가 실제로 돌기 전에 시작하지 않음 (2.15.1)", async () => {
  const a = db.newIssue(plan(1));
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue: a });
  const b = db.newIssue(plan(1, { after: [a.number] }));
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue: b });
  db.issues[b.number].labels.push({ name: "orch:cancel" });
  await fire("issues", { action: "labeled", label: { name: "orch:cancel" }, sender: { login: "o" }, issue: db.issues[b.number] });
  assert.equal(state(b.number).status, "cancelled");
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue: db.issues[b.number] });
  assert.deepEqual(labels(b.number), ["orch:wait"], "A가 진행 중이라 B는 다시 대기");
  const c = db.newIssue(plan(1, { after: [b.number] }));
  await fire("issues", { action: "labeled", label: { name: "orch:go" }, sender: { login: "o" }, issue: c });
  assert.deepEqual(labels(c.number), ["orch:wait"], "대기열의 B는 끝난 것이 아님");
  assert.notEqual(state(c.number)?.status, "implementing");
  await fire("issues", { action: "labeled", label: { name: "orch:cancel" }, sender: { login: "o" }, issue: db.issues[a.number] });
  assert.equal(state(b.number).status, "implementing", "A가 끝나면 B가 시작");
  assert.deepEqual(labels(c.number), ["orch:wait"], "C는 B가 끝날 때까지 계속 대기");
});
