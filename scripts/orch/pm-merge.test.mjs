import assert from "node:assert/strict";
import test from "node:test";
import { decidePmMerge, HUMAN_ONLY_RE } from "./pm-merge.mjs";
import { CODEX_BOT } from "./core.mjs";

const SHA = "b".repeat(40);
const pr = (o = {}) => ({ number: 5, state: "open", merged: false, draft: false, user: { login: "o" }, head: { sha: SHA, repo: { full_name: "o/r" } }, base: { ref: "main", repo: { full_name: "o/r" } }, mergeable: true, ...o });
const ok = [{ name: "test", status: "completed", conclusion: "success" }, { name: "screens", status: "completed", conclusion: "success" }];
const codex = (sha, unresolved, status = "completed") => [{ user: CODEX_BOT, created_at: "2026-12-05T00:00:00Z", body: `<!-- codex-review-state:v1 {"code_review":{"commit_sha":"${sha}","has_any_findings":${unresolved},"has_unresolved_findings":${unresolved},"status":"${status}"}} -->` }];
const base = (o = {}) => ({ pr: pr(), owner: "o", labels: ["orch:pm"], files: ["docs/a.md"], checks: ok, comments: codex(SHA, false), ...o });

test("merges a labelled owner PR once CI passes and Codex has no findings on the head", () => {
  assert.deepEqual(decidePmMerge(base()), { action: "merge", reason: "CI 통과 + Codex 지적 없음" });
});

test("waits for CI, Codex, findings, conflicts; Codex OFF needs CI only", () => {
  assert.equal(decidePmMerge(base({ checks: [{ name: "test", status: "in_progress", conclusion: null }] })).reason, "CI 대기");
  assert.match(decidePmMerge(base({ checks: [{ name: "test", status: "completed", conclusion: "failure" }] })).reason, /CI 실패: test/);
  assert.equal(decidePmMerge(base({ comments: codex(SHA, true) })).reason, "Codex 지적 미해결");
  assert.equal(decidePmMerge(base({ comments: codex("c".repeat(40), false) })).reason, "Codex 검수 대기");   // review of an older head does not count
  assert.equal(decidePmMerge(base({ comments: codex(SHA, false, "running") })).action, "wait");
  assert.equal(decidePmMerge(base({ pr: pr({ mergeable: false }) })).action, "wait");
  assert.equal(decidePmMerge(base({ comments: [], codexOn: false })).action, "merge");
  assert.equal(decidePmMerge(base({ checks: [] })).reason, "CI 기록 없음");
});

test("never merges: no label, not owner, fork, draft, not main, forged Codex comment", () => {
  assert.equal(decidePmMerge(base({ labels: [] })).action, "skip");
  assert.equal(decidePmMerge(base({ pr: pr({ user: { login: "x" } }) })).action, "skip");
  assert.equal(decidePmMerge(base({ pr: pr({ head: { sha: SHA, repo: { full_name: "x/r" } } }) })).action, "skip");
  assert.equal(decidePmMerge(base({ pr: pr({ draft: true }) })).action, "skip");
  assert.equal(decidePmMerge(base({ pr: pr({ base: { ref: "dev", repo: { full_name: "o/r" } } }) })).action, "skip");
  const forged = codex(SHA, false).map((c) => ({ ...c, user: { login: "someone", id: 1, type: "User" } }));
  assert.equal(decidePmMerge(base({ comments: forged })).action, "wait");
});

test("human-only changes (production DB migrations, order/trading code) are skipped with a reason", () => {
  for (const f of ["db/migrations/0003_x.sql", "supabase/migrations/2026_x.sql", "quant/kis_client.py", "quant/order/send.py", "lib/orders.ts"]) assert.ok(HUMAN_ONLY_RE.test(f), f);
  for (const f of ["docs/ORCH_MANUAL.md", "scripts/orch/main.mjs", "quant/lab/ranker.py", "app/page.tsx"]) assert.ok(!HUMAN_ONLY_RE.test(f), f);
  const d = decidePmMerge(base({ files: ["docs/a.md", "quant/kis_client.py"] }));
  assert.equal(d.action, "skip");
  assert.match(d.reason, /사람 반영 대상/);
});
