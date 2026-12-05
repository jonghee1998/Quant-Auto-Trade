import assert from "node:assert/strict";
import test from "node:test";
import { decidePmMerge, HUMAN_ONLY_RE } from "./pm-merge.mjs";
import * as C from "./core.mjs";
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
  assert.equal(decidePmMerge(base({ comments: codex(SHA, true) })).action, "review", "Codex 지적 → Claude 재판정 요청");
  assert.equal(decidePmMerge(base({ comments: codex(SHA, true), opusOn: false })).reason, "Codex 지적 미해결, Opus OFF");
  assert.equal(decidePmMerge(base({ comments: codex("c".repeat(40), false) })).action, "ask-codex");   // review of an older head does not count
  assert.equal(decidePmMerge(base({ comments: codex(SHA, false, "running") })).action, "wait");
  assert.equal(decidePmMerge(base({ pr: pr({ mergeable: false }) })).action, "wait");
  assert.equal(decidePmMerge(base({ comments: [], codexOn: false })).action, "review");   // Codex OFF → Claude 대체 검수
  assert.equal(decidePmMerge(base({ checks: [] })).reason, "CI 기록 없음");
});

test("never merges: no label, not owner, fork, draft, not main, forged Codex comment", () => {
  assert.equal(decidePmMerge(base({ labels: [] })).action, "skip");
  assert.equal(decidePmMerge(base({ pr: pr({ user: { login: "x" } }) })).action, "skip");
  assert.equal(decidePmMerge(base({ pr: pr({ head: { sha: SHA, repo: { full_name: "x/r" } } }) })).action, "skip");
  assert.equal(decidePmMerge(base({ pr: pr({ draft: true }) })).action, "skip");
  assert.equal(decidePmMerge(base({ pr: pr({ base: { ref: "dev", repo: { full_name: "o/r" } } }) })).action, "skip");
  const forged = codex(SHA, false).map((c) => ({ ...c, user: { login: "someone", id: 1, type: "User" } }));
  assert.notEqual(decidePmMerge(base({ comments: forged })).action, "merge");
});

test("human-only changes (production DB migrations, order/trading code) are skipped with a reason", () => {
  for (const f of ["db/migrations/0003_x.sql", "supabase/migrations/2026_x.sql", "quant/kis_client.py", "quant/order/send.py", "lib/orders.ts"]) assert.ok(HUMAN_ONLY_RE.test(f), f);
  for (const f of ["docs/ORCH_MANUAL.md", "scripts/orch/main.mjs", "quant/lab/ranker.py", "app/page.tsx"]) assert.ok(!HUMAN_ONLY_RE.test(f), f);
  const d = decidePmMerge(base({ files: ["docs/a.md", "quant/kis_client.py"] }));
  assert.equal(d.action, "skip");
  assert.match(d.reason, /사람 반영 대상/);
});

const ACT = { login: "github-actions[bot]", id: 41898282, type: "Bot" };
const limit = [{ user: CODEX_BOT, created_at: "2026-12-05T01:00:00Z", body: "You have reached your Codex usage limits for code reviews." }];
const claude = (sha, verdict) => ({ user: ACT, created_at: "2026-12-05T02:00:00Z", body: C.claudeReviewComment({ sha, verdict, summary: "s", findings: verdict === "FAIL" ? [{ path: "a", line: 1, body: "b" }] : [], runUrl: "u" }) });
test("Codex unavailable (limit/OFF): ask Claude (Opus) once per commit, merge on its PASS", () => {
  assert.equal(decidePmMerge(base({ comments: limit })).action, "review");
  const asked = [...limit, { user: { login: "o", id: 9, type: "User" }, created_at: "2026-12-05T01:30:00Z", body: `<!-- orch-pm-review-req:v1 ${SHA} -->` }];
  const askedAt = Date.parse("2026-12-05T01:30:00Z");
  assert.equal(decidePmMerge(base({ comments: asked, nowMs: askedAt + 10 * 60_000 })).reason, "Claude 검수 진행 중");
  assert.equal(decidePmMerge(base({ comments: asked, nowMs: askedAt + 91 * 60_000 })).action, "review");   // 판정 없이 90분 → 다시 요청
  assert.equal(decidePmMerge(base({ comments: [...asked, claude(SHA, "PASS")] })).action, "merge");
  assert.equal(decidePmMerge(base({ comments: [...asked, claude(SHA, "FAIL")] })).reason, "Claude 대체 검수 지적 미해결");
  assert.equal(decidePmMerge(base({ comments: [...asked, claude("c".repeat(40), "PASS")], nowMs: askedAt })).action, "wait");   // 다른 커밋의 PASS는 무효
  const forged = { ...claude(SHA, "PASS"), user: { login: "someone", id: 2, type: "User" } };
  assert.equal(decidePmMerge(base({ comments: [...asked, forged], nowMs: askedAt })).action, "wait");
  assert.match(decidePmMerge(base({ comments: limit, opusOn: false })).reason, /Opus OFF/);
});

test("Codex findings: Claude (Opus) re-judges them — merge only on a PASS made after the findings", () => {
  const AT = Date.parse("2026-12-05T00:00:00Z");   // Codex 지적 시각
  const cj = (verdict, at) => ({ ...claude(SHA, verdict), created_at: at });
  const req = (at) => ({ user: { login: "o", id: 9, type: "User" }, created_at: at, body: `<!-- orch-pm-review-req:v1 ${SHA} -->` });
  const fail = codex(SHA, true);
  assert.equal(decidePmMerge(base({ comments: [...fail, cj("PASS", "2026-12-05T00:10:00Z")] })).action, "merge");
  assert.match(decidePmMerge(base({ comments: [...fail, cj("PASS", "2026-12-05T00:10:00Z")] })).reason, /오탐/);
  assert.match(decidePmMerge(base({ comments: [...fail, cj("FAIL", "2026-12-05T00:10:00Z")] })).reason, /Codex 지적 유효/);
  // 지적보다 먼저 나온 PASS(대체 검수 등)는 재판정이 아니다 → 새로 요청
  assert.equal(decidePmMerge(base({ comments: [cj("PASS", "2026-12-04T23:00:00Z"), ...fail] })).action, "review");
  // 요청 후 진행 중 / 90분 무판정이면 다시 / 지적 이전 요청은 무시
  assert.equal(decidePmMerge(base({ comments: [...fail, req("2026-12-05T00:05:00Z")], nowMs: AT + 20 * 60_000 })).reason, "Claude 검수 진행 중");
  assert.equal(decidePmMerge(base({ comments: [...fail, req("2026-12-05T00:05:00Z")], nowMs: AT + 100 * 60_000 })).action, "review");
  assert.equal(decidePmMerge(base({ comments: [req("2026-12-04T23:00:00Z"), ...fail], nowMs: AT + 5 * 60_000 })).action, "review");
  // 사람 반영 대상은 재판정과 무관하게 건너뜀
  assert.equal(decidePmMerge(base({ files: ["db/migrations/001.sql"], comments: [...fail, cj("PASS", "2026-12-05T00:10:00Z")] })).action, "skip");
});

test("no Codex review on the head (new commit): ask '@codex review' once, then Claude fallback after 30 minutes", () => {
  const T = Date.parse("2026-12-05T03:00:00Z");
  const ask = { user: { login: "o", id: 9, type: "User" }, created_at: "2026-12-05T03:00:00Z", body: `@codex review\n\n<!-- orch-pm-codex-req:v1 ${SHA} -->` };
  const old = codex("a".repeat(40), false);   // 이전 커밋 검수만 있음
  assert.equal(decidePmMerge(base({ comments: old, nowMs: T })).action, "ask-codex");
  assert.equal(decidePmMerge(base({ comments: [...old, ask], nowMs: T + 10 * 60_000 })).reason, "Codex 검수 대기");
  const late = decidePmMerge(base({ comments: [...old, ask], nowMs: T + 31 * 60_000 }));
  assert.equal(late.action, "review");
  assert.match(late.reason, /no_response/);
  assert.equal(decidePmMerge(base({ comments: [...old, ask, { ...codex(SHA, false)[0], created_at: "2026-12-05T03:20:00Z" }], nowMs: T + 31 * 60_000 })).action, "merge");
});
