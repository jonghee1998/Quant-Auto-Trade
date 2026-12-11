// Orchestrator entry point.
//   node scripts/orch/main.mjs event    -> orchestrator.yml (state transitions)
//   node scripts/orch/main.mjs prepare  -> claude-work.yml / work job, before Claude
//   node scripts/orch/main.mjs commit   -> claude-work.yml / work job, after Claude
//   node scripts/orch/main.mjs publish  -> claude-work.yml / publish job (open PR / request review / block)

import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { pathToFileURL } from "node:url";
import * as C from "./core.mjs";
import { client } from "./github.mjs";
import { createLock } from "./lock.mjs";

const env = process.env;
const REPO = env.GITHUB_REPOSITORY;
const OWNER = REPO?.split("/")[0];
const RUN_URL = `${env.GITHUB_SERVER_URL ?? "https://github.com"}/${REPO}/actions/runs/${env.GITHUB_RUN_ID}`;

// Write client = owner PAT (its events trigger CI and Codex). Read/dispatch client = workflow GITHUB_TOKEN.
const gh = () => client(env.BOT_PAT, REPO);
const ro = () => client(env.READ_TOKEN || env.BOT_PAT, REPO);

const NUDGE_AFTER_MIN = 15;          // no Codex verdict for the head after this -> "@codex review" once
const WORK_IDLE_MIN = 75;            // implementing/fixing without result
const REVIEW_IDLE_MIN = 120;         // reviewing without verdict even after nudge
const RECOVER_AFTER_MIN = 10;        // merged step PR still 'reviewing' this long -> the save was lost, finish the pass
const SELF_CHECKS = ["advance", "work", "publish"];

const now = () => new Date().toISOString();
const SW = () => C.readSwitches(env);
const minutesSince = (iso) => (iso ? (Date.now() - Date.parse(iso)) / 60000 : Infinity);
const log = (...a) => console.log("[orch]", ...a);

function setOutput(key, value) {
  const v = String(value ?? "");
  if (!env.GITHUB_OUTPUT) return log(`output ${key}=${v.slice(0, 200)}`);
  const delim = `ORCH_${Math.random().toString(36).slice(2)}`;
  fs.appendFileSync(env.GITHUB_OUTPUT, `${key}<<${delim}\n${v}\n${delim}\n`);
}

function git(...args) {
  return execFileSync("git", args, { encoding: "utf8", stdio: ["ignore", "pipe", "pipe"] }).trim();
}
/** Same as git() but a non-zero exit (e.g. `git grep` with no match) returns "" instead of throwing. */
function gitOk(...args) {
  try { return git(...args); } catch (e) { return String(e.stdout ?? "").trim(); }
}


// ---------------------------------------------------------------- run I/O

async function loadRun(n, c = gh()) {
  const issue = await c.get(`/issues/${n}`, { allow404: true });
  if (!issue || issue.pull_request) return null;
  const parsed = C.parsePlan(issue.body);
  return {
    n: Number(n),
    issue,
    plan: parsed.ok ? parsed.plan : null,
    planError: parsed.ok ? null : parsed.error,
    state: C.readState(issue.body),
  };
}

async function save(run, patch, logLine) {
  const state = { ...(run.state ?? { v: 1 }), ...patch, v: 1, updatedAt: now() };
  const body = C.composeBody(run.issue.body, run.plan, state);
  await gh().patch(`/issues/${run.n}`, { body });
  run.state = state;
  run.issue.body = body;
  if (logLine) await comment(run.n, logLine);
  return state;
}

const comment = (num, text) => gh().post(`/issues/${num}/comments`, { body: `${C.LOG_MARK}\n${text}` });

async function ensureLabels() {
  const colors = { "orch:go": "0e8a16", "orch:cancel": "b60205", "orch:run": "1d76db", "orch:blocked": "d93f0b", "orch:done": "5319e7", "orch:wait": "fbca04" };
  for (const [name, color] of Object.entries(colors)) {
    try {
      await gh().post("/labels", { name, color });
    } catch (e) {
      if (e.status !== 422) throw e; // 422 = already exists
    }
  }
}

async function setLabels(n, add = [], remove = []) {
  if (add.length) await gh().post(`/issues/${n}/labels`, { labels: add });
  for (const l of remove) {
    try {
      await gh().del(`/issues/${n}/labels/${encodeURIComponent(l)}`);
    } catch (e) {
      if (e.status !== 404) throw e;
    }
  }
}

/** Hold new work while switches forbid it. Logs once per distinct reason. */
async function holdWork(run, mode, reason) {
  const prev = run.state?.held;
  if (prev?.mode === mode && prev?.reason === reason) return;
  await save(run, { held: { mode, reason, since: now() } },
    `⏸️ 대기 (Step ${run.state?.step ?? "-"}): ${reason}. 스위치가 다시 켜지면 자동으로 이어갑니다.`);
}

/** Claude hit the subscription usage limit: wait until it resets, then resume automatically (no block). */
async function holdUntilLimit(run, mode, until) {
  // Codex can develop while Claude is limited: hand the same step over instead of waiting.
  if (C.pickImpl({ claudeLimitedUntil: until }, SW()) === "codex") {
    await save(run, { claudeLimitedUntil: until, held: null, requestedAt: now() },
      `🔀 Step ${run.state?.step ?? "-"}: Claude 사용량 한도(${C.kst(until)}까지) → Codex가 이어서 ${mode === "fix" ? "수정" : "구현"}합니다.`);
    await dispatchWork(run, mode);
    return;
  }
  await save(run, { claudeLimitedUntil: until, held: { mode, reason: "Claude 사용량 한도", since: now(), until } },
    `⏸️ 대기 (Step ${run.state?.step ?? "-"}): Claude 사용량 한도. ${C.kst(until)}에 한도가 풀리면 자동으로 이어갑니다.`);
  await ro().post("/actions/workflows/wait.yml/dispatches", { ref: "main", inputs: { until, issue: String(run.n) } });
}

async function releaseHold(run) {
  if (!run.state?.held) return;
  const was = run.state.held;
  await save(run, { held: null, requestedAt: now() }, `▶️ 대기 해제: ${was.reason} → 작업을 이어갑니다.`);
}

/** Dispatch implement/fix work unless the ON/OFF switches hold it. Returns true if dispatched. */
async function dispatchWork(run, mode) {
  const sw = SW();
  const impl = C.pickImpl(run.state, sw);
  // Waiting for a Claude usage limit to lift: keep the hold until its reset time (wait.yml wakes the watchdog then),
  // unless Codex can take the work now.
  const until = run.state?.held?.until;
  if (impl === "claude" && until && Date.parse(until) > Date.now()) return false;
  const pick = C.pickModel(run.plan, run.state.step, mode === "implement" ? 0 : run.state.retries ?? 0);
  const hold = C.gateReason(sw) ?? (impl === "codex" ? null : C.resolveModel(pick, sw).hold ?? null);
  if (hold) {
    await holdWork(run, mode, hold);
    return false;
  }
  await releaseHold(run);
  await ro().post("/actions/workflows/claude-work.yml/dispatches", {
    ref: "main",
    inputs: {
      issue: String(run.n), mode, step: String(run.state.step),
      ...(impl === "codex" ? { impl } : {}),
      // Same rule as prepare's `diagnose`: only these fixes use Codex and need the serialized orch-usage slot.
      ...(impl !== "codex" && mode === "fix" && (run.state.retries ?? 0) >= 2 ? { diag: "true" } : {}),
    },
  });
  return true;
}

/** "@codex review" only while Codex is ON (when OFF its verdicts are ignored anyway). */
async function askCodex(prNumber) {
  if (SW().codex) await gh().post(`/issues/${prNumber}/comments`, { body: "@codex review" });
}

/**
 * The Claude verdict for `head` counts only when this run asked for it, and only if it was posted after that request
 * (2.15.0). Before, a resumed run (claudeReviewFor reset to null) re-read the old ERROR on the same commit and stopped
 * again without a new review — Quant #361·#368·#372·#384·#394·#401·#408·#410 sat blocked for days.
 */
function claudeVerdictFor(st, comments, head) {
  if (st.claudeReviewFor !== head) return { result: "none", source: "claude" };
  return C.claudeReviewVerdict(comments, head, { since: st.reviewRequestedAt ?? null });
}

/**
 * A failed claude-review run reaches the engine twice (its own "wake" dispatch and the workflow_run completion).
 * Once a newer review was requested, a failure from a run created before that request is stale and is ignored,
 * so it cannot block the retry that is already on its way (2.15.0). reviewRequestedAt is saved before dispatching,
 * so the new run is always created after it; 5 s covers clock skew between runners and GitHub.
 */
function staleFailure(st, runCreatedAt) {
  const run = Date.parse(runCreatedAt ?? "");
  const req = Date.parse(st?.reviewRequestedAt ?? "");
  return Number.isFinite(run) && Number.isFinite(req) && run < req - 5000;
}

async function reviewRunCreatedAt(id) {
  if (!/^\d+$/.test(String(id ?? ""))) return null;
  const r = await ro().get(`/actions/runs/${id}`, { allow404: true });
  return r?.created_at ?? null;
}

/** A Claude review that left no verdict (ERROR or a failed run) is requested once more for the same commit (2.15.0). */
async function retryClaudeReview(run, pr, kind) {
  const st = run.state;
  const head = pr.head.sha;
  const tried = st.claudeRetried ?? [];
  if (tried.includes(head)) return false;
  // Paused or outside the work window: hold instead of dispatching, without using up the retry. Forgetting the request
  // (claudeReviewFor null) makes the normal path ask for a fresh review once work is allowed again (its own gate check).
  const gate = C.gateReason(SW());
  if (gate) {
    await save(run, { claudeReviewFor: null, held: { mode: kind === "recheck" ? "recheck" : "review", reason: gate, since: now() } },
      `⏸️ 대기 (Step ${st.step ?? "-"}): Claude ${kind === "recheck" ? "재검수" : "대체 검수"}가 판정을 남기지 못했지만 ${gate}. 다시 허용되면 새로 검수를 요청합니다.`);
    return true;
  }
  const at = now();
  await ro().post("/actions/workflows/claude-review.yml/dispatches", {
    ref: "main", inputs: { issue: String(run.n), pr: String(pr.number), sha: head },
  });
  await save(run, { claudeReviewFor: head, reviewRequestedAt: at, claudeRetried: [...tried, head].slice(-10) },
    `🔁 Claude ${kind === "recheck" ? "재검수" : "대체 검수"}가 판정을 남기지 못해 같은 커밋으로 한 번 더 요청했습니다 (PR #${pr.number}).`);
  return true;
}

async function block(run, reason, url, kind = "work") {
  await save(
    run,
    { status: "blocked", reason, blockKind: kind },
    `⛔ **중단** (Step ${run.state?.step ?? "-"}): ${reason}${url ? `\n${url}` : ""}\n\n` +
      "원인을 해결한 뒤 `orch:go` 라벨을 다시 붙이면 재개합니다. 취소하려면 `orch:cancel` 라벨을 붙이세요.",
  );
  await setLabels(run.n, [C.LABELS.blocked], []);
  // Auto mode: a PM AI looks at it right away (pm-unblock.yml: Codex, or Claude Opus when Codex is OFF/limited — 2.14.0).
  const sw = SW();
  if (sw.auto && (sw.codex || sw.opus) && kind !== "final" && !C.gateReason(sw)) {
    await ro().post("/actions/workflows/pm-unblock.yml/dispatches", { ref: "main", inputs: { issue: String(run.n) } })
      .catch((e) => log(`pm-unblock dispatch failed: ${e.message}`));
  }
}

// ---------------------------------------------------------------- start / resume / cancel

async function start(run, sender) {
  if (run.issue.user.login !== OWNER || sender !== OWNER) {
    log(`ignored: issue author ${run.issue.user.login}, sender ${sender}, owner ${OWNER}`);
    return;
  }
  await ensureLabels();
  await setLabels(run.n, [], [C.LABELS.go, C.LABELS.wait]);
  if (!run.plan) {
    await comment(run.n, `❌ 계획을 읽을 수 없어 시작하지 않았습니다: ${run.planError}`);
    return;
  }
  // 2.15.1: 취소·완료된 상태는 새 시작과 같다(다시 orch:go를 붙인 계획). 선행 계획 확인·대기열도 처음처럼 거친다.
  const st = liveState(run.state);
  // 먼저 끝나야 하는 계획(plan.after)이 아직 열려 있으면 기다린다. 그 계획이 끝나면(finishRun·cancel) 자동으로 시작한다.
  if (!st && run.plan.after?.length) {
    if (run.plan.after.includes(run.n)) {
      await comment(run.n, `❌ after에 자기 자신(#${run.n})이 들어 있어 시작하지 않았습니다. 계획에서 빼고 orch:go를 다시 붙여 주세요.`);
      return;
    }
    const open = await pendingDeps(run.plan.after);
    if (open.length) {
      await setLabels(run.n, [C.LABELS.wait], []);
      await comment(run.n, `⏸ 먼저 끝나야 하는 계획 ${open.map((x) => `#${x}`).join(", ")}이 아직 진행 중이라 기다립니다. 끝나면 자동으로 시작합니다.`);
      return;
    }
  }
  if (st && ["implementing", "reviewing", "fixing", "finalizing"].includes(st.status)) {
    await comment(run.n, `ℹ️ 이미 진행 중입니다 (${st.status}, Step ${st.step}).`);
    return;
  }
  if (st?.status === "awaiting_merge") {
    await comment(run.n, `ℹ️ 모든 스텝이 끝나 최종 PR #${st.finalPr} 반영(Merge)을 기다리고 있습니다.`);
    return;
  }

  // Resume from blocked
  if (st?.status === "blocked" && st.blockKind === "final") {
    // A low-risk run that only stopped on a main conflict goes back to the automatic path once the conflict is gone.
    // 자동 모드(ORCH_AUTO)면 위험도와 상관없이 자동 반영 경로로(소유자가 최종 승인을 맡김, 2026-11-24·12-03 결정).
    const auto = /충돌/.test(st.reason ?? "") && (SW().auto || (st.risk === "low" && run.plan.auto_merge !== false));
    await save(run, { status: auto ? "finalizing" : "awaiting_merge", reason: null },
      auto ? `▶️ 충돌이 풀려 자동 반영 경로로 돌아갑니다. 최종 PR #${st.finalPr}의 CI가 통과하면 반영합니다.`
        : `▶️ 자동 반영을 멈추고 사용자 반영 대기로 바꿨습니다. 최종 PR #${st.finalPr}을 확인해 주세요.`);
    await setLabels(run.n, [C.LABELS.run], [C.LABELS.blocked]);
    if (auto) await watchOne(run.n);
    return;
  }
  if (st?.status === "blocked") {
    const pr = st.pr ? await gh().get(`/pulls/${st.pr}`, { allow404: true }) : null;
    if (st.blockKind === "review" && pr?.state === "open" && st.finalPr === pr.number) {
      // 2.15.0: 최종 PR 재검수(Claude 전용)가 멈춘 경우는 rechecking으로 되돌리고(reviewing으로 돌리면 evaluateFinal이
      // 재검수로 넘기지 않아 다시 멈춘다), 요청은 비운 채 evaluateRecheck에 맡긴다. 그래야 일시정지·작업 시간대·Opus OFF·
      // Claude 한도 관문을 거쳐, 허용될 때만 새 재검수를 요청한다.
      await save(run, { status: "rechecking", reason: null, claudeReviewFor: null, claudeRetried: [] },
        `▶️ 재개: 최종 PR #${pr.number}의 Claude 재검수를 다시 진행합니다.`);
      await setLabels(run.n, [C.LABELS.run], [C.LABELS.blocked]);
      return evaluateRecheck(await loadRun(run.n), pr);
    } else if (st.blockKind === "review" && pr?.state === "open") {
      await save(run, { status: "reviewing", reason: null, reviewRequestedAt: now(), nudged: [pr.head.sha], claudeReviewFor: null, claudeRetried: [] },
        `▶️ 재개: PR #${pr.number} 재검증을 요청했습니다.`);
      await askCodex(pr.number);
    } else {
      if (pr?.state === "open") {
        await gh().post(`/issues/${pr.number}/comments`, { body: `${C.LOG_MARK}\n재개로 이 스텝을 처음부터 다시 구현하므로 PR을 닫습니다.` });
        await gh().patch(`/pulls/${pr.number}`, { state: "closed" });
      }
      await save(run, { status: "implementing", attempt: (st.attempt ?? 1) + 1, retries: 0, pr: null, reason: null, requestedAt: now(), redispatchedAt: null },
        `▶️ 재개: Step ${st.step}을 새로 구현합니다 (시도 ${(st.attempt ?? 1) + 1}).`);
      await dispatchWork(run, "implement");
    }
    await setLabels(run.n, [C.LABELS.run], [C.LABELS.blocked]);
    return;
  }

  // 2.15.0: 자동 모드에서 선행(after) 지정이 없는 새 계획은 저장소에 하나씩 — 진행 중인 run이 있으면 기다린다.
  // 두 시작이 동시에 '없음'을 읽지 않게 저장소 단위 시작 잠금 안에서 다시 조회하고 상태를 저장한다.
  if (SW().auto && !run.plan.after?.length) {
    const lock = createLock(gh(), "start", { owner: `${process.env.GITHUB_RUN_ID ?? "local"}:${run.n}`, staleMin: 5 });
    if (!(await lock.acquire({ waitMs: 60_000 }))) return deferStart(run, null);
    try {
      // 잠금을 얻기 전에 읽은 run은 낡았을 수 있다(동시에 돈 watchdog 둘이 같은 대기 계획을 읽는 경우).
      // 잠금 안에서 다시 읽어, 그 사이 다른 실행이 이미 시작했거나(상태가 바뀜) 계획이 닫혔으면 시작하지 않는다.
      const fresh = await loadRun(run.n);
      if (!fresh || fresh.issue.state !== "open" || (fresh.state?.updatedAt ?? null) !== (run.state?.updatedAt ?? null)) {
        log(`start #${run.n}: skipped — already started or closed by another run`);
        return;
      }
      const busy = await activeRuns(run.n);
      if (busy.length) return await deferStart(fresh, busy);
      return await freshStart(fresh);
    } finally {
      await lock.release();
    }
  }
  return freshStart(run);
}

/** 진행 중이거나 막 중단된(사람 판단 대기 전) 다른 run. 사람 판단 대기(isParked) run은 막지 않는다. */
async function activeRuns(exclude) {
  const out = [];
  for (const label of [C.LABELS.run, C.LABELS.blocked]) {
    const list = await gh().all(`/issues?labels=${encodeURIComponent(label)}&state=open`);
    for (const i of list) if (!i.pull_request && i.number !== exclude && !C.isParked(i) && !out.includes(i.number)) out.push(i.number);
  }
  return out;
}

async function deferStart(run, busy) {
  await setLabels(run.n, [C.LABELS.wait], []);
  await comment(run.n, busy?.length
    ? `⏸ 자동 모드: 진행 중인 계획 ${busy.map((x) => `#${x}`).join(", ")}이 끝나면 시작합니다 (한 저장소에서 계획은 하나씩 진행).`
    : "⏸ 다른 계획이 막 시작되는 중이라 잠시 기다립니다. 순찰 때 다시 시작을 시도합니다.");
}

async function freshStart(run) {
  const main = await gh().get("/git/ref/heads/main");
  try {
    await gh().post("/git/refs", { ref: `refs/heads/${C.runBranch(run.n)}`, sha: main.object.sha });
  } catch (e) {
    if (e.status !== 422) throw e; // already exists -> reuse
  }
  await save(
    run,
    { v: 1, status: "implementing", step: 1, attempt: 1, retries: 0, pr: null, finalPr: null, passed: {}, startedAt: now(), requestedAt: now(), reason: null },
    `🚀 시작: ${run.plan.steps.length}개 스텝, 통합 브랜치 \`${C.runBranch(run.n)}\`. Step 1 구현을 Claude에게 맡겼습니다.`,
  );
  await setLabels(run.n, [C.LABELS.run], [C.LABELS.blocked, C.LABELS.done]);
  await dispatchWork(run, "implement");
}

async function cancel(run, sender, why) {
  if (sender && sender !== OWNER) return;
  const st = run.state;
  // 선행 계획을 기다리던(orch:wait, 진행 중인 run 상태 없음) 계획도 취소되게 한다(2.14.1 — 전에는 아무 일도 안 일어남).
  // 2.15.1: 취소 상태를 남기고 기다리던 다른 계획을 깨운다. 상태가 없으면 pendingDeps()가 이 계획을 계속 '안 끝남'으로 봐
  // after로 이 계획을 기다리던 계획이 영영 시작하지 않았다.
  if (!liveState(st) && (run.issue.labels ?? []).some((l) => (l.name ?? l) === C.LABELS.wait)) {
    await save(run, { status: "cancelled", reason: why }, `🚫 취소: ${why} (선행 계획을 기다리던 중이라 시작하지 않았어요)`);
    await setLabels(run.n, [], [C.LABELS.wait, C.LABELS.go, C.LABELS.cancel]);
    await startWaiting(run.n).catch((e) => log(`startWaiting failed: ${e.message}`));
    return;
  }
  if (!st || ["cancelled", "done"].includes(st.status)) return;
  if (st.pr) {
    const pr = await gh().get(`/pulls/${st.pr}`, { allow404: true });
    if (pr?.state === "open") await gh().patch(`/pulls/${pr.number}`, { state: "closed" });
  }
  await save(run, { status: "cancelled", reason: why }, `🚫 취소: ${why}`);
  await setLabels(run.n, [], [C.LABELS.run, C.LABELS.go, C.LABELS.cancel]);
  await startWaiting(run.n).catch((e) => log(`startWaiting failed: ${e.message}`));
}

// ---------------------------------------------------------------- review evaluation

async function evaluatePR(prNumber, { reviewRunFailed = false, reviewRunAt = null } = {}) {
  const pr = await gh().get(`/pulls/${prNumber}`, { allow404: true });
  if (!pr || pr.user.login !== OWNER) return;
  if (pr.state !== "open") return recoverClosedStepPR(pr);
  const link = C.parsePrMarker(pr.body);
  if (!link) {
    const finalOf = C.parseFinalMarker(pr.body);
    return finalOf ? evaluateFinal(pr, finalOf, { reviewRunFailed, reviewRunAt }) : undefined;
  }
  const run = await loadRun(link.issue);
  const st = run?.state;
  if (!run?.plan || !st || st.status !== "reviewing" || st.pr !== pr.number || st.step !== link.step) {
    log(`PR #${prNumber}: not the active review (state=${st?.status} pr=${st?.pr})`);
    return;
  }
  const comments = await gh().all(`/issues/${pr.number}/comments`);
  const codex = C.codexVerdict(comments, pr.head.sha);
  const ci = C.ciVerdict(await ro().all(`/commits/${pr.head.sha}/check-runs`), SELF_CHECKS);

  // Codex OFF or unavailable (e.g. usage limit) -> independent Claude (Opus) review in a separate workflow.
  const sw = SW();
  let route = C.reviewRoute(sw, codex.result === "error");
  // Codex wrote this step: Claude reviews it when Claude is available (independent reviewer); while Claude is
  // usage-limited the Codex review app (a separate session) reviews it so the night does not stop.
  if (st.impl === "codex" && sw.opus && !C.claudeLimited(st)) route = "claude";
  if (!route) {
    await holdWork(run, "review", "검수할 수 있는 AI가 없음 (Codex OFF 또는 사용 불가 + Opus OFF)");
    return { run, pr, codex, fallback: true, held: true };
  }
  // Release a review hold once a reviewer is available and nothing new needs dispatching.
  if (st.held?.mode === "review" && (route === "codex" || st.claudeReviewFor === pr.head.sha)) await releaseHold(run);
  let review = codex;
  if (route === "claude") {
    const why = st.impl === "codex" ? "Codex가 구현한 스텝이라 독립 검수를 위해" : sw.codex ? `Codex 리뷰를 쓸 수 없어(status=${codex.status})` : "Codex가 OFF라";
    const cr = claudeVerdictFor(st, comments, pr.head.sha);
    log(`PR #${pr.number}: codex=${sw.codex ? codex.result : "off"} -> claude review ${cr.result}`);
    if (cr.result === "none") {
      if (reviewRunFailed && st.claudeReviewFor === pr.head.sha && !staleFailure(st, reviewRunAt)) {
        if (await retryClaudeReview(run, pr, "step")) return { run, pr, codex, fallback: true };
        return block(run, "Claude 대체 검수 워크플로가 판정 없이 실패했습니다.", pr.html_url, "review");
      }
      if (st.claudeReviewFor !== pr.head.sha) {
        const gate = C.gateReason(sw);
        if (gate) {
          await holdWork(run, "review", gate);
          return { run, pr, codex, fallback: true, held: true };
        }
        await releaseHold(run);
        const at = now();
        await ro().post("/actions/workflows/claude-review.yml/dispatches", {
          ref: "main",
          inputs: { issue: String(run.n), pr: String(pr.number), sha: pr.head.sha },
        });
        await save(run, { claudeReviewFor: pr.head.sha, reviewRequestedAt: at },
          `🔁 ${why} Claude(Opus) 대체 검수를 요청했습니다 (PR #${pr.number}).`);
      }
      return { run, pr, codex, fallback: true };
    }
    if (cr.result === "error") {
      if (await retryClaudeReview(run, pr, "step")) return { run, pr, codex, fallback: true };
      return block(run, "Claude 대체 검수가 판정을 내지 못했습니다.", cr.url ?? pr.html_url, "review");
    }
    review = cr;
  }

  const d = C.decide(review, ci, { requireCi: env.REQUIRE_CI !== "false" });
  log(`PR #${pr.number} head ${pr.head.sha.slice(0, 7)}: review=${review.source ?? "codex"}:${review.result} ci=${ci.result} -> ${d.action}`);

  if (d.action === "wait") return { run, pr, codex, fallback: review !== codex };
  if (d.action === "block") return block(run, d.reason, codex.url ?? pr.html_url, "review");
  if (d.action === "pass") return onPass(run, pr, review.source === "claude" ? "claude" : "codex");
  return onFail(run, pr, d.reason);
}

/**
 * A step PR that is no longer open while the run still waits on it (2.14.0). Seen when the merge landed but saving the
 * next state failed (GitHub 500 on PATCH /issues — Quant-Auto-Trade #213 sat for 5 days). Merged → finish the pass
 * (onPass tolerates the already-merged PR); closed without merge → block so a person or the PM sees it.
 * Only after RECOVER_AFTER_MIN: a normal onPass merges and then saves within seconds, and the watchdog runs in its own
 * concurrency group — acting on a fresh merge would pass the step twice and dispatch the next step twice (2.14.0).
 */
async function recoverClosedStepPR(pr) {
  const link = C.parsePrMarker(pr.body);
  if (!link) return;
  const run = await loadRun(link.issue);
  const st = run?.state;
  if (!run?.plan || !st || st.status !== "reviewing" || st.pr !== pr.number || st.step !== link.step) return;
  if (pr.merged_at) {
    if (minutesSince(pr.merged_at) < RECOVER_AFTER_MIN) return log(`PR #${pr.number} merged just now; leaving it to the event run`);
    log(`PR #${pr.number} already merged but run #${run.n} still reviewing it -> finishing the pass`);
    return onPass(run, pr, st.claudeReviewFor === pr.head.sha ? "claude" : "codex");
  }
  return block(run, `검수 중인 스텝 PR #${pr.number}이 합쳐지지 않고 닫혔습니다.`, pr.html_url, "review");
}

const REVIEWER_TEXT = { codex: "Codex 지적 없음", claude: "Claude(Opus) 대체 검수 PASS" };
const REVIEWER_SHORT = { codex: "Codex", claude: "Claude Opus (대체)" };
const reviewerCell = (info) => (info.provisional ? "Codex (임시) → Claude 재검수" : REVIEWER_SHORT[info.reviewer] ?? "-");

async function onPass(run, pr, reviewer = "codex") {
  const reviewNote = REVIEWER_TEXT[reviewer];
  const st = run.state;
  const step = run.plan.steps.find((s) => s.id === st.step);
  if (pr.merged_at) log(`PR #${pr.number} was already merged; recording the pass`);
  else try {
    await gh().put(`/pulls/${pr.number}/merge`, {
      merge_method: "squash",
      sha: pr.head.sha, // refuse if the head moved since we judged it
      commit_title: `[run #${run.n}] Step ${step.id}: ${step.title} (#${pr.number})`,
    });
  } catch (e) {
    const again = await gh().get(`/pulls/${pr.number}`);
    const fresh = (await loadRun(run.n)).state;
    if (again.merged_at && fresh?.step !== st.step) return log(`PR #${pr.number} already merged and handled`);
    if (!again.merged_at) {
      return block(run, `스텝 PR 합치기 실패 (${e.status}): ${C.oneLine(e.message, 200)}`, pr.html_url, "work");
    }
    log(`PR #${pr.number} merged by a concurrent run; continuing`);
  }
  const passed = { ...(st.passed ?? {}), [step.id]: pr.number };
  // Codex built it and Codex reviewed it (Claude was limited): pass provisionally; Claude re-checks before main.
  const provisional = st.impl === "codex" && reviewer === "codex";
  const stepInfo = { ...(st.stepInfo ?? {}), [step.id]: { reviewer, retries: st.retries ?? 0, ...(st.impl ? { impl: st.impl } : {}), ...(provisional ? { provisional: true } : {}) } };
  const total = run.plan.steps.length;

  if (step.id < total) {
    await save(run, { status: "implementing", step: step.id + 1, attempt: 1, retries: 0, pr: null, passed, stepInfo, impl: null, requestedAt: now(), redispatchedAt: null },
      `✅ Step ${step.id} ${provisional ? "임시 통과" : "통과"} (#${pr.number}, ${reviewNote} + CI 통과${provisional ? ", Codex 구현·검수라 최종 반영 전 Claude 재검수" : ""}) → Step ${step.id + 1} 구현 시작`);
    await dispatchWork(run, "implement");
    return;
  }

  run.state = { ...st, passed, stepInfo };
  return openFinal(run);
}

async function readPackageJson(ref) {
  const f = await gh().get(`/contents/package.json?ref=${encodeURIComponent(ref)}`, { allow404: true });
  if (!f?.content) return null;
  try {
    return JSON.parse(Buffer.from(f.content, "base64").toString("utf8"));
  } catch {
    return { __unparseable: true };
  }
}

async function openFinal(run) {
  const st = run.state;
  const plan = run.plan;
  const branch = C.runBranch(run.n);
  const cmp = await gh().get(`/compare/main...${encodeURIComponent(branch)}`);
  const files = cmp.files ?? [];
  const deps = files.some((f) => f.filename === "package.json")
    ? C.depDiff(await readPackageJson("main"), await readPackageJson(branch))
    : [];
  const risk = C.classifyRisk(files, deps);
  // Auto mode (ORCH_AUTO): the owner delegated final approval, so every final PR merges itself after CI.
  const auto = SW().auto;
  const autoMerge = auto || (plan.auto_merge !== false && risk.level === "low");

  const steps = [];
  for (const s of plan.steps) {
    const prNum = st.passed?.[s.id];
    const prObj = prNum ? await gh().get(`/pulls/${prNum}`, { allow404: true }) : null;
    let { summary, unmet } = C.extractSummary(prObj?.body);
    if (!summary && prNum) {
      const prFiles = await gh().get(`/pulls/${prNum}/files?per_page=100`, { allow404: true });
      summary = C.filesSummary(prFiles);
    }
    const info = st.stepInfo?.[s.id] ?? {};
    const usedModel = C.pickModel(plan, s.id, info.retries ?? 0).model;
    steps.push({ id: s.id, title: s.title, pr: prNum, summary, unmet, model: usedModel, ecc: C.eccCell(prObj?.body), reviewer: reviewerCell(info), retries: info.retries ?? 0 });
  }

  const final = await gh().post("/pulls", {
    title: `[orch] ${plan.goal}`,
    head: branch,
    base: "main",
    body: C.finalReport({ n: run.n, plan, steps, risk, autoMerge }),
  });

  const recheck = plan.steps.filter((s) => st.stepInfo?.[s.id]?.provisional).map((s) => s.id);
  if (recheck.length) {
    await save(run, { status: "rechecking", pr: final.number, finalPr: final.number, risk: risk.level, riskReasons: risk.reasons, autoMerge, recheck, retries: 0, impl: null, claudeReviewFor: null },
      `🔎 전체 ${plan.steps.length}개 스텝 통과. Step ${recheck.join(", ")}은 Codex가 만들고 검수한 임시 통과라, 최종 PR #${final.number}을 반영하기 전에 Claude(Opus)가 다시 검수합니다.`);
    return evaluateRecheck(await loadRun(run.n), final);
  }
  return afterFinal(run, final, { autoMerge, risk, auto });
}

/** Final PR is open and needs no more review: auto-merge path or owner approval. */
async function afterFinal(run, final, { autoMerge, risk, auto = SW().auto }) {
  const plan = run.plan;
  if (autoMerge) {
    const why = auto && (risk.level !== "low" || plan.auto_merge === false)
      ? `자동 모드 → 확인 필요 항목(${risk.reasons.map((r) => r.reason).join(", ") || "auto_merge: false"})도 완공 보고서에 남기고 자동 반영`
      : "위험 낮음";
    await save(run, { status: "finalizing", pr: null, finalPr: final.number, risk: risk.level },
      `🎉 전체 ${plan.steps.length}개 스텝 통과. ${why} → 최종 PR #${final.number}의 CI가 통과하면 자동 반영합니다.`);
    return;
  }
  const why = risk.reasons.length ? risk.reasons.map((r) => r.reason).join(", ") : "auto_merge: false";
  await save(run, { status: "awaiting_merge", pr: null, finalPr: final.number, risk: risk.level },
    `🟡 전체 ${plan.steps.length}개 스텝 통과. **확인 필요** (${why}) → 최종 PR #${final.number}의 완공 보고서를 보고 반영해 주세요 (PR의 Merge 버튼).`);
}

/**
 * Claude re-check of provisional (Codex-built + Codex-reviewed) steps on the final PR. Waits while Claude is still
 * usage-limited; FAIL goes through the normal fix loop on the run branch (max_retries), PASS continues to merge.
 */
async function evaluateRecheck(run, pr, { reviewRunFailed = false, reviewRunAt = null } = {}) {
  const st = run.state;
  const sw = SW();
  if (C.claudeLimited(st)) {
    if (!st.held?.until) {
      await save(run, { held: { mode: "recheck", reason: "Claude 사용량 한도", since: now(), until: st.claudeLimitedUntil } },
        `⏸️ Claude 재검수 대기: ${C.kst(st.claudeLimitedUntil)}에 Claude 한도가 풀리면 재검수합니다.`);
      await ro().post("/actions/workflows/wait.yml/dispatches", { ref: "main", inputs: { until: st.claudeLimitedUntil, issue: String(run.n) } });
    }
    return;
  }
  const gate = C.gateReason(sw) ?? (sw.opus ? null : "Opus OFF (재검수는 Claude Opus가 함)");
  if (gate) return holdWork(run, "recheck", gate);
  await releaseHold(run);
  const head = pr.head.sha;
  const cr = claudeVerdictFor(st, await gh().all(`/issues/${pr.number}/comments`), head);
  if (cr.result === "none") {
    if (reviewRunFailed && st.claudeReviewFor === head && !staleFailure(st, reviewRunAt)) {
      if (await retryClaudeReview(run, pr, "recheck")) return;
      return block(run, "Claude 재검수 워크플로가 판정 없이 실패했습니다.", pr.html_url, "review");
    }
    if (st.claudeReviewFor !== head) {
      const at = now();
      await ro().post("/actions/workflows/claude-review.yml/dispatches", { ref: "main", inputs: { issue: String(run.n), pr: String(pr.number), sha: head } });
      await save(run, { claudeReviewFor: head, reviewRequestedAt: at }, `🔁 Claude(Opus) 재검수를 요청했습니다 (최종 PR #${pr.number}).`);
    }
    return;
  }
  if (cr.result === "error") {
    if (await retryClaudeReview(run, pr, "recheck")) return;
    return block(run, "Claude 재검수가 판정을 내지 못했습니다.", cr.url ?? pr.html_url, "review");
  }
  if (cr.result === "pass") {
    const info = { ...(st.stepInfo ?? {}) };
    for (const id of st.recheck ?? []) info[id] = { ...info[id], provisional: false, reviewer: "claude" };
    await save(run, { recheck: null, stepInfo: info, pr: null }, `✅ Claude 재검수 PASS (Step ${(st.recheck ?? []).join(", ")}).`);
    const fresh = await loadRun(run.n);
    await afterFinal(fresh, pr, { autoMerge: st.autoMerge !== false, risk: { level: st.risk ?? "low", reasons: st.riskReasons ?? [] } });
    if (st.autoMerge !== false) return evaluateFinal(await gh().get(`/pulls/${pr.number}`), run.n);
    return;
  }
  const max = run.plan.max_retries;
  if ((st.retries ?? 0) >= max) return block(run, `Claude 재검수 ${st.retries + 1}회 연속 FAIL`, pr.html_url, "review");
  await save(run, { status: "fixing", retries: (st.retries ?? 0) + 1, fixFrom: head, requestedAt: now() },
    `🔁 Claude 재검수 FAIL → run 브랜치에서 수정합니다 (${(st.retries ?? 0) + 1}/${max}).`);
  await dispatchWork(run, "fix");
}

/** Final PR (run branch -> main) of a low-risk run: merge once its CI passes. */
/**
 * Final PR conflicts with main (another run landed first). GitHub runs no CI on a conflicted PR, so without this the
 * run waits forever. First time for a head: ask final-sync.yml to merge main in (it auto-resolves patch-note-only
 * conflicts). If that fails or nothing changes within 15 minutes, stop and ask the user.
 * @returns {Promise<boolean>} true when the caller must not proceed (conflict being handled or blocked)
 */
async function handleFinalConflict(run, pr) {
  const fresh = pr.mergeable === undefined ? await gh().get(`/pulls/${pr.number}`) : pr;
  if (fresh.mergeable !== false) return false;               // true = clean; null = GitHub still computing
  const st = run.state, head = fresh.head.sha;
  if (st.syncFor !== head) {
    await save(run, { syncFor: head, syncAt: now() },
      `🔀 최종 PR #${pr.number}이 main과 충돌합니다 (그사이 다른 작업이 반영됨). main을 합쳐 자동 정리를 시도합니다.`);
    await ro().post(`/actions/workflows/final-sync.yml/dispatches`, { ref: "main", inputs: { issue: String(run.n), pr: String(pr.number) } });
    return true;
  }
  const comments = await ro().all(`/issues/${pr.number}/comments?per_page=100`);
  const failed = C.finalSyncResult(comments, head);
  if (failed?.ok === false || minutesSince(st.syncAt) > 15) {
    const fileList = failed?.files ?? [];
    // 자동 모드: 한 head에 한 번, 보호 경로가 아닌 충돌이면 Claude가 main을 합쳐 직접 푼다(그 뒤 CI가 다시 판정).
    // package.json·lock 충돌은 claude-work의 의존성 설치가 Claude보다 먼저 깨지므로 넘기지 않는다.
    const manifest = fileList.some((f) => /(^|\/)(package(-lock)?\.json|npm-shrinkwrap\.json)$/.test(f));
    if (SW().auto && fileList.length && !manifest && !C.touchesProtected(fileList).length && st.mergeFor !== head) {
      await save(run, { status: "fixing", pr: fresh.number, mergeMain: true, mergeFor: head, mergeFrom: st.status, mergeFiles: fileList.slice(0, 30) },
        `🤝 최종 PR #${fresh.number}의 main 충돌(${fileList.join(", ")})을 Claude에게 맡겼습니다. 양쪽 변경을 살려 합친 뒤 CI가 통과하면 반영합니다.`);
      await dispatchWork(await loadRun(run.n), "fix");
      return true;
    }
    const files = fileList.length ? ` (${fileList.join(", ")})` : "";
    await block(run, `최종 PR이 main과 충돌해 자동 정리하지 못했습니다${files}. 충돌을 풀고 orch:go를 다시 붙여 주세요.`, fresh.html_url, "final");
  }
  return true;
}

async function evaluateFinal(pr, n, opts = {}) {
  const run = await loadRun(n);
  const st = run?.state;
  if (st?.status === "rechecking" && st.finalPr === pr.number) return evaluateRecheck(run, pr, opts);
  if (!st || st.status !== "finalizing" || st.finalPr !== pr.number) return;
  if (await handleFinalConflict(run, pr)) return;
  const ci = C.ciVerdict(await ro().all(`/commits/${pr.head.sha}/check-runs`), SELF_CHECKS);
  log(`final PR #${pr.number}: ci=${ci.result} mergeable=${pr.mergeable}`);
  if (ci.result === "pending" || ci.result === "none") return;
  if (ci.result === "failure") {
    return block(run, `최종 PR CI 실패: ${ci.failed.map((f) => f.name).join(", ")} (main과 합쳤을 때 문제)`, pr.html_url, "final");
  }
  try {
    await gh().put(`/pulls/${pr.number}/merge`, {
      merge_method: "merge",
      sha: pr.head.sha,
      commit_title: `[orch] ${run.plan.goal} (#${pr.number})`,
    });
  } catch (e) {
    const again = await gh().get(`/pulls/${pr.number}`);
    if (!again.merged_at) {
      return block(run, `최종 PR 자동 반영 실패 (${e.status}): ${C.oneLine(e.message, 200)}`, pr.html_url, "final");
    }
  }
  const how = st.risk && st.risk !== "low" ? "자동 모드, CI 통과" : "위험 낮음, CI 통과";
  await finishRun(run, `🏁 최종 PR #${pr.number}을 main에 자동 반영했습니다 (${how}). 완료!`);
}

async function finishRun(run, line) {
  await save(run, { status: "done" }, line);
  await setLabels(run.n, [C.LABELS.done], [C.LABELS.run]);
  if (run.issue.state === "open") await gh().patch(`/issues/${run.n}`, { state: "closed", state_reason: "completed" });
  await startWaiting(run.n).catch((e) => log(`startWaiting failed: ${e.message}`));
  await dispatchNextPlan("run 완료");
}

/** 진행 중인 run 상태만 돌려준다. 취소·완료된 상태는 '시작 전'과 같게 본다(2.15.1). */
const liveState = (st) => (st && !["cancelled", "done"].includes(st.status) ? st : null);

/** plan.after 중 아직 끝나지 않은 Issue 번호. 닫혔거나 run이 완료·취소된 것은 끝난 것으로 본다(없는 번호도 막지 않음). */
async function pendingDeps(after) {
  const open = [];
  for (const d of after ?? []) {
    const r = await loadRun(d);
    if (!r || r.issue.state !== "open") continue;
    // 다시 orch:go를 받아 대기열(orch:wait)에 있는 계획은 저장된 상태가 취소·완료여도 아직 안 끝난 것으로 본다(2.15.1).
    const queued = (r.issue.labels ?? []).some((l) => (l.name ?? l) === C.LABELS.wait);
    if (!queued && ["done", "cancelled"].includes(r.state?.status)) continue;
    open.push(d);
  }
  return open;
}

/** 방금 끝난 계획을 기다리던(orch:wait) 계획 중 선행 계획이 모두 끝난 것을 시작한다. */
async function startWaiting(doneN) {
  const waiting = await gh().get(`/issues?labels=${encodeURIComponent(C.LABELS.wait)}&state=open&per_page=50`).catch(() => []);
  let serialStarted = false;
  for (const is of [...(waiting ?? [])].sort((a, b) => a.number - b.number)) {
    if (is.pull_request) continue;
    const w = await loadRun(is.number);
    if (!w?.plan || liveState(w.state)) continue; // 2.15.1: 취소된 뒤 다시 orch:go로 기다리던 계획도 시작한다
    if (w.plan.after?.length) {
      if ((await pendingDeps(w.plan.after)).length) continue;
      await comment(w.n, `▶️ 선행 계획 #${doneN}이 끝나 시작합니다.`);
      await start(w, OWNER);
      continue;
    }
    // 2.15.0: 자동 모드에서 '하나씩' 규칙으로 기다리던 계획은 가장 오래된 것 하나만, 진행 중인 run이 없을 때 시작한다.
    if (!SW().auto || serialStarted || (await activeRuns(w.n)).length) continue;
    serialStarted = true;
    await comment(w.n, doneN ? `▶️ 진행 중이던 계획 #${doneN}이 끝나 시작합니다.` : "▶️ 진행 중인 계획이 없어 시작합니다.");
    await start(w, OWNER);
  }
}

/** Auto mode: ask plan-next for the next plan (it re-checks everything itself, so extra calls are harmless). */
async function dispatchNextPlan(why) {
  if (!SW().auto) return;
  try {
    await ro().post("/actions/workflows/plan-next.yml/dispatches", { ref: "main" });
    log(`plan-next dispatched (${why})`);
  } catch (e) {
    log(`plan-next dispatch failed: ${e.message}`);
  }
}

async function onFail(run, pr, reason) {
  const st = run.state;
  const max = run.plan.max_retries;
  if ((st.retries ?? 0) >= max) {
    return block(run, `검증 ${st.retries + 1}회 연속 실패 (${reason})`, pr.html_url, "work");
  }
  await save(run, { status: "fixing", retries: (st.retries ?? 0) + 1, fixFrom: pr.head.sha, requestedAt: now() },
    `🔁 Step ${st.step} 검증 실패: ${reason}. Claude에게 수정을 맡겼습니다 (${(st.retries ?? 0) + 1}/${max}).`);
  await dispatchWork(run, "fix");
}

// ---------------------------------------------------------------- watchdog

async function watchdog() {
  const issues = await gh().all(`/issues?labels=${encodeURIComponent(C.LABELS.run)}&state=open`);
  for (const it of issues.filter((i) => !i.pull_request)) {
    try {
      await watchOne(it.number);
    } catch (e) {
      log(`watchdog #${it.number} error: ${e.message}`);
    }
  }
  // 2.15.0: 끝남 이벤트를 놓쳤거나 막힌 run이 사람 판단 대기로 넘어가면, 하나씩 규칙으로 기다리던 계획을 시작한다.
  if (SW().auto && !issues.some((i) => !i.pull_request && !C.isParked(i))) await startWaiting(null).catch((e) => log(`startWaiting failed: ${e.message}`));
  // Auto mode fallback: nothing running and no plan waiting → let plan-next decide (missed dispatch, cool-down over).
  // 사람 판단을 기다리는 run(isParked)은 '진행 중'으로 치지 않는다 — 겹치지 않는 다른 일을 먼저 한다.
  if (SW().auto && !issues.some((i) => !i.pull_request && !C.isParked(i))) {
    const open = await gh().all("/issues?state=open");
    if (!open.some((i) => !i.pull_request && String(i.title ?? "").startsWith("[plan]") && !C.isParked(i))) await dispatchNextPlan("순찰");
  }
}

async function watchOne(n) {
  let run = await loadRun(n);
  const st = run?.state;
  if (!st || !run.plan) return;

  if (st.status === "reviewing" && st.pr) {
    const r = await evaluatePR(st.pr);          // re-evaluate in case an event was missed
    run = await loadRun(n);
    if (run.state.status !== "reviewing") return;
    // Nothing could judge the PR (gone, not the active review…) and the run has not moved: stop loudly instead of
    // sitting in 'reviewing' forever (2.14.0 — a silent stall is worse than a stop the PM AI can pick up).
    if (!r) {
      if (minutesSince(run.state.updatedAt) > REVIEW_IDLE_MIN) {
        await block(run, `${REVIEW_IDLE_MIN}분 동안 검수 중인 PR #${st.pr}을 판정할 수 없습니다.`, null, "review");
      }
      return;
    }
    if (r.held) return;
    const head = r.pr.head.sha;
    const nudged = run.state.nudged ?? [];
    if (!r.fallback && r.codex.result === "none" && minutesSince(run.state.reviewRequestedAt) > NUDGE_AFTER_MIN && !nudged.includes(head)) {
      await askCodex(st.pr);
      await save(run, { nudged: [...nudged, head] }, `🔔 ${NUDGE_AFTER_MIN}분 동안 Codex 판정이 없어 리뷰를 다시 요청했습니다 (PR #${st.pr}).`);
      return;
    }
    if (minutesSince(run.state.updatedAt) > REVIEW_IDLE_MIN) {
      await block(run, `${REVIEW_IDLE_MIN}분 동안 Codex/CI 판정이 없습니다.`, r.pr.html_url, "review");
    }
    return;
  }

  // Held by ON/OFF switches: retry the dispatch; nothing times out while held.
  if (["implementing", "fixing"].includes(st.status) && st.held) {
    await dispatchWork(run, st.held.mode === "fix" ? "fix" : st.status === "fixing" ? "fix" : "implement");
    return;
  }

  if (st.status === "implementing" && minutesSince(st.requestedAt) > 10) {
    const busy = [
      ...(await ro().all("/actions/workflows/claude-work.yml/runs?status=in_progress")),
      ...(await ro().all("/actions/workflows/claude-work.yml/runs?status=queued")),
    ].some((w) => (w.display_title ?? "").includes(`#${n} `));
    if (!busy && (await recoverPushedWork(run))) return;
    // Work that finished without pushing anything for this request (e.g. it skipped on a stale read): dispatch once more.
    if (!busy && !st.redispatchedAt) {
      const done = await ro().get(`/actions/workflows/claude-work.yml/runs?status=completed&per_page=20`);
      const mine = (done?.workflow_runs ?? []).find((w) => (w.display_title ?? "").includes(`#${n} implement step ${st.step}`) && Date.parse(w.created_at) >= Date.parse(st.requestedAt) - 60000);
      if (mine) {
        await save(run, { redispatchedAt: now() }, `♻️ Step ${st.step} 구현 실행이 결과 없이 끝나 한 번 더 맡깁니다.`);
        await dispatchWork(run, "implement");
        return;
      }
    }
  }

  if (["implementing", "fixing"].includes(st.status) && minutesSince(st.requestedAt) > WORK_IDLE_MIN) {
    const active = await ro().all("/actions/workflows/claude-work.yml/runs?status=in_progress");
    const queued = await ro().all("/actions/workflows/claude-work.yml/runs?status=queued");
    if ([...active, ...queued].some((w) => (w.display_title ?? "").includes(`#${n} `))) return;
    if (await recoverPushedWork(run)) return;
    await block(run, `Claude 작업이 ${Math.round(minutesSince(st.requestedAt))}분째 결과가 없습니다.`, null, "work");
    return;
  }

  // Auto mode switched on while a final PR waits for the owner: take the automatic path.
  if (st.status === "awaiting_merge" && st.finalPr && SW().auto) {
    const pr = await gh().get(`/pulls/${st.finalPr}`, { allow404: true });
    if (pr?.state === "open" && !pr.merged_at) {
      await save(run, { status: "finalizing" }, `🤖 자동 모드가 켜져 있어 최종 PR #${pr.number}을 CI 통과 후 자동 반영합니다.`);
      return evaluateFinal(pr, n);
    }
  }

  if (["finalizing", "rechecking"].includes(st.status) && st.finalPr) {
    const pr = await gh().get(`/pulls/${st.finalPr}`, { allow404: true });
    if (pr?.state === "open") return evaluateFinal(pr, n);
  }

  if (["awaiting_merge", "finalizing"].includes(st.status) && st.finalPr) {
    const pr = await gh().get(`/pulls/${st.finalPr}`, { allow404: true });
    if (st.status === "awaiting_merge" && pr?.state === "open" && !pr.merged_at && (await handleFinalConflict(run, pr))) return;
    if (pr?.merged_at) {
      await finishRun(run, `🏁 최종 PR #${pr.number}이 반영되어 완료 처리했습니다.`);
    } else if (pr?.state === "closed") {
      await save(run, { status: "cancelled", reason: "최종 PR이 반영 없이 닫힘" }, "🚫 최종 PR이 반영 없이 닫혀 run을 종료했습니다.");
      await setLabels(n, [], [C.LABELS.run]);
    }
  }
}

// ---------------------------------------------------------------- event router (orchestrator.yml)

async function onEvent() {
  const name = env.GITHUB_EVENT_NAME;
  const ev = JSON.parse(fs.readFileSync(env.GITHUB_EVENT_PATH, "utf8"));
  log(`event ${name}/${ev.action ?? "-"}`);

  if (name === "issues") {
    const run = await loadRun(ev.issue.number);
    if (!run) return;
    if (ev.action === "labeled" && ev.label?.name === C.LABELS.go) return start(run, ev.sender?.login);
    if (ev.action === "labeled" && ev.label?.name === C.LABELS.cancel) return cancel(run, ev.sender?.login, "orch:cancel 라벨");
    if (ev.action === "closed") {
      if (["awaiting_merge", "finalizing"].includes(run.state?.status)) return watchOne(run.n);
      return cancel(run, ev.sender?.login, "Issue가 닫힘");
    }
    return;
  }

  if (name === "issue_comment") {
    if (ev.issue?.pull_request && C.isTrustedCodex(ev.comment?.user)) return evaluatePR(ev.issue.number);
    return;
  }

  if (name === "workflow_run") {
    const wr = ev.workflow_run;
    // With `run-name`, workflow_run.name is the run title ("claude-review #1 pr 2"); use the workflow's name.
    const wf = ev.workflow?.name ?? wr.name;
    if (wf === "claude-review") {
      const m = /#(\d+) pr (\d+)/.exec(wr.display_title ?? "");
      return m ? evaluatePR(Number(m[2]), { reviewRunFailed: wr.conclusion !== "success", reviewRunAt: wr.created_at }) : undefined;
    }
    if (wf === "claude-work") {
      // The publish job handles normal results. This only catches a run cancelled before publish could act.
      const m = /#(\d+) /.exec(wr.display_title ?? "");
      if (!m || wr.conclusion === "success") return;
      const run = await loadRun(m[1]);
      const st = run?.state;
      if (st && ["implementing", "fixing"].includes(st.status) && Date.parse(wr.created_at) >= Date.parse(st.requestedAt) - 60000) {
        if (await recoverPushedWork(run)) return;
        return block(run, `Claude 작업 워크플로가 ${wr.conclusion} 상태로 끝났습니다.`, wr.html_url, "work");
      }
      return;
    }
    for (const p of wr.pull_requests ?? []) await evaluatePR(p.number);
    return;
  }

  if (name === "workflow_dispatch" && /^\d+$/.test(env.INPUT_PR ?? "")) {
    // Sent by claude-review's always-run wake step; review_run names that run so a stale failure is recognised.
    return evaluatePR(Number(env.INPUT_PR), { reviewRunFailed: true, reviewRunAt: await reviewRunCreatedAt(env.INPUT_REVIEW_RUN) });
  }
  // A closed orch/* PR (owner merge or close): run the watchdog now instead of waiting for the schedule,
  // which GitHub delays or drops for hours. watchOne() re-reads live state, so a duplicate is a no-op.
  if (["schedule", "workflow_dispatch", "pull_request_target", "push"].includes(name)) return watchdog();
}

// ---------------------------------------------------------------- claude-work: prepare / commit / publish

function expectedStatus(mode) {
  return mode === "fix" ? "fixing" : "implementing";
}

/**
 * The orchestrator saves the Issue state and dispatches work right away; a read that follows immediately can still
 * see the previous body (GitHub API read-after-write lag). Re-read a few times before deciding the work is stale.
 */
async function loadRunExpecting(n, ok, client, tries = Number(env.ORCH_READ_RETRIES ?? 4), waitMs = Number(env.ORCH_READ_WAIT_MS ?? 5000)) {
  let run = null;
  for (let i = 0; i < tries; i++) {
    run = await loadRun(n, client);
    if (ok(run)) return run;
    if (i < tries - 1) { log(`state not ready (status=${run?.state?.status}); re-reading in ${waitMs / 1000}s`); await new Promise((r) => setTimeout(r, waitMs)); }
  }
  return run;
}

async function prepare() {
  const n = Number(env.ISSUE), mode = env.MODE, step = Number(env.STEP);
  const run = await loadRunExpecting(n, (r) => r?.plan && r.state?.status === expectedStatus(mode) && r.state.step === step);
  const st = run?.state;
  if (!run?.plan || !st || st.status !== expectedStatus(mode) || st.step !== step) {
    log(`skip: state=${st?.status} step=${st?.step} (expected ${expectedStatus(mode)} step ${step})`);
    setOutput("skip", "true");
    return;
  }

  let branch, prompt;
  if (mode === "implement") {
    branch = C.stepBranch(n, step, st.attempt ?? 1);
    git("fetch", "origin", C.runBranch(n));
    git("checkout", "-B", branch, `origin/${C.runBranch(n)}`);
    prompt = C.implementPrompt(run.plan, step);
  } else if (st.mergeMain) {
    // 최종 PR 충돌 해결: run 브랜치에 main을 합쳐 두고(충돌 표시 남김) Claude가 푼다. 패치노트 충돌은 기존 규칙으로 먼저 정리.
    const pr = await gh().get(`/pulls/${st.pr}`);
    branch = pr.head.ref;
    git("fetch", "origin", branch, "main");
    git("checkout", "-B", branch, `origin/${branch}`);
    setOutput("start_sha", git("rev-parse", "HEAD"));
    try { git("merge", "--no-ff", "--no-commit", "origin/main"); } catch { /* conflicts are expected */ }
    let conflicted = git("diff", "--name-only", "--diff-filter=U").split("\n").filter(Boolean);
    for (const f of conflicted.filter((x) => C.AUTO_RESOLVE_FILES.includes(x))) {
      const fixed = C.resolvePatchNotes(fs.readFileSync(f, "utf8"));
      if (fixed !== null) { fs.writeFileSync(f, fixed); git("add", f); }
    }
    conflicted = git("diff", "--name-only", "--diff-filter=U").split("\n").filter(Boolean);
    // 충돌 파일 목록: 커밋 전에 이 파일들에만 충돌 표시가 남았는지 본다(테스트 픽스처의 표시 문자열은 건드리지 않게).
    fs.writeFileSync(path.join(env.RUNNER_TEMP ?? ".", "merge-main"), conflicted.join("\n"));
    prompt = C.mergePrompt(run.plan, step, conflicted.length ? conflicted : st.mergeFiles);
  } else {
    const pr = await gh().get(`/pulls/${st.pr}`);
    branch = pr.head.ref;
    git("fetch", "origin", branch);
    git("checkout", "-B", branch, `origin/${branch}`);
    const head = pr.head.sha;
    const inline = (await gh().all(`/pulls/${pr.number}/comments`))
      .filter((c) => C.isTrustedCodex(c.user) && (c.commit_id === head || c.original_commit_id === head))
      .map((c) => ({ path: c.path, line: c.line ?? c.original_line, body: c.body }));
    const reviews = (await gh().all(`/pulls/${pr.number}/reviews`))
      .filter((r) => C.isTrustedCodex(r.user) && r.commit_id === head)
      .map((r) => r.body ?? "");
    const cr = C.claudeReviewVerdict(await gh().all(`/issues/${pr.number}/comments`), head);
    if (cr.result === "fail") {
      inline.push(...cr.findings.map((f) => ({ path: f.path, line: f.line, body: f.body })));
      if (cr.summary) reviews.push(`(Claude 대체 검수) ${cr.summary}`);
    }
    const ci = C.ciVerdict(await ro().all(`/commits/${head}/check-runs`), SELF_CHECKS);
    prompt = C.fixPrompt(run.plan, step, {
      round: st.retries, maxRetries: run.plan.max_retries, findings: inline, reviewBodies: reviews, ciFailed: ci.failed,
    });
  }

  setOutput("skip", "false");
  setOutput("branch", branch);
  if (!st.mergeMain) setOutput("start_sha", git("rev-parse", "HEAD"));
  const impl = env.IMPL === "codex" ? "codex" : "claude";
  setOutput("impl", impl);
  fs.writeFileSync(path.join(env.RUNNER_TEMP ?? ".", "work-prompt.md"), prompt);
  // Same step failed review twice: Codex (read-only) diagnoses the root cause before the next fix.
  const diagnose = mode === "fix" && !st.mergeMain && (st.retries ?? 0) >= 2;
  setOutput("diagnose", diagnose ? "true" : "false");
  if (diagnose) fs.writeFileSync(path.join(env.RUNNER_TEMP ?? ".", "diag-prompt.md"), C.diagnosePrompt(prompt));
  if (impl === "codex") {
    log("implementer: codex (Claude usage limit)");
    setOutput("model_args", "");
    setOutput("model", "codex (Claude 사용량 한도로 대체)");
    setOutput("prompt", prompt);
    return;
  }
  // Already dispatched: switches turned off since then do not stop it (drain); only swap a model that is OFF.
  const picked = C.pickModel(run.plan, step, mode === "implement" ? 0 : st.retries ?? 0);
  const resolved = C.resolveModel(picked, SW());
  const pick = resolved.hold ? picked : resolved;
  log(`model: ${pick.model} (${pick.why})`);
  // Fable may be unavailable/overloaded: the CLI falls back to Opus instead of failing the step.
  setOutput("model_args", pick.model === C.MODEL_FABLE ? `--model ${pick.model} --fallback-model ${C.MODEL_HEAVY}` : `--model ${pick.model}`);
  setOutput("model", `${pick.model} (${pick.why})`);
  setOutput("prompt", prompt);
}

function readNote(file) {
  try {
    return fs.readFileSync(path.join(".orch", file), "utf8").trim();
  } catch {
    return "";
  }
}

async function commitAndPush() {
  const branch = env.BRANCH, startSha = env.START_SHA, n = env.ISSUE, step = env.STEP;
  const blocked = readNote("BLOCKED.md");
  const summary = readNote("SUMMARY.md");
  fs.rmSync(".orch", { recursive: true, force: true });
  setOutput("summary", summary.slice(0, 6000));

  if (blocked) {
    setOutput("blocked", blocked.slice(0, 1500));
    setOutput("changed", "false");
    return;
  }

  const merging = fs.existsSync(path.join(env.RUNNER_TEMP ?? ".", "merge-main"));
  if (merging) {
    // 충돌 표시가 하나라도 남았으면 커밋하지 않는다.
    const files = fs.readFileSync(path.join(env.RUNNER_TEMP ?? ".", "merge-main"), "utf8").split("\n").filter((f) => f && fs.existsSync(f));
    const left = files.length ? gitOk("grep", "-n", "-I", "--no-index", "-E", "^(<<<<<<<|>>>>>>>)( |$)", "--", ...files) : "";
    if (left) {
      setOutput("blocked", `충돌 표시가 남아 병합하지 않았습니다: ${left.split("\n").slice(0, 5).join(" / ").slice(0, 400)}`);
      setOutput("changed", "false");
      return;
    }
  }
  git("add", "-A");
  const staged = git("diff", "--cached", "--name-only");
  const claudeCommitted = git("rev-parse", "HEAD") !== startSha;
  // The summary also goes into the commit message, so a recovery path can rebuild the PR body.
  const message = `Run #${n} step ${step}: ${merging ? "merge main (resolve conflicts)" : env.MODE === "fix" ? "address review findings" : "implement"}${summary ? `\n\n${summary}` : ""}`;
  if (merging && fs.existsSync(".git/MERGE_HEAD")) git("commit", "-m", message);
  else if (staged) git("commit", "-m", message);
  else if (claudeCommitted && summary) git("commit", "--allow-empty", "-m", message);
  // 수정 회차에서 검수 지적이 SUMMARY(완료 기준 확인 기록)뿐이면 파일 변경 없이 SUMMARY만 고친다.
  // 그대로 두면 '새 커밋 없음'으로 멈추므로, 새 SUMMARY를 담은 빈 커밋으로 반영한다(2026-12-06, ai-teaching #189·#190).
  else if (env.MODE === "fix" && summary) git("commit", "--allow-empty", "-m", message);

  const newCommits = Number(git("rev-list", "--count", `${startSha}..HEAD`) || 0);
  const changedFiles = git("diff", "--name-only", `${startSha}..HEAD`).split("\n").filter(Boolean);
  // 병합이면 main에서 들어온 보호 경로 변경은 정상: main과 달라진 파일만 본다(구현 AI가 보호 경로를 바꿨는지).
  const prot = C.touchesProtected(merging ? git("diff", "--name-only", "origin/main", "HEAD").split("\n").filter(Boolean) : changedFiles);
  if (prot.length) {
    setOutput("blocked", `보호 경로를 수정해 푸시하지 않았습니다: ${prot.join(", ")}`);
    setOutput("changed", "false");
    return;
  }
  if (changedFiles.length === 0 && !(env.MODE === "fix" && newCommits > 0)) {
    setOutput("changed", "false");
    return;
  }
  // claude-code-action rewrites the checkout's git credentials, so push with an explicit token URL.
  // (BOT_PAT is a registered secret, so Actions masks it in any log output.)
  const url = env.BOT_PAT ? `https://x-access-token:${env.BOT_PAT}@github.com/${REPO}.git` : "origin";
  git("push", url, `HEAD:refs/heads/${branch}`);
  setOutput("changed", "true");
}

async function resolveCodexThreads(prNumber) {
  const [owner, name] = REPO.split("/");
  const data = await gh().graphql(
    `query($owner:String!,$name:String!,$pr:Int!){repository(owner:$owner,name:$name){pullRequest(number:$pr){
      reviewThreads(first:100){nodes{id isResolved comments(first:1){nodes{author{login}}}}}}}}`,
    { owner, name, pr: prNumber },
  );
  const threads = data.repository.pullRequest.reviewThreads.nodes.filter(
    (t) => !t.isResolved && (t.comments.nodes[0]?.author?.login ?? "").startsWith("chatgpt-codex-connector"),
  );
  for (const t of threads) {
    await gh().graphql(`mutation($id:ID!){resolveReviewThread(input:{threadId:$id}){thread{id}}}`, { id: t.id });
  }
  return threads.length;
}

async function openStepPR(run, branch, summary, note = "", tools = env.TOOLS ?? "") {
  const step = run.state.step;
  const step0 = run.plan.steps.find((s) => s.id === step);
  const pr = await gh().post("/pulls", {
    title: `[run #${run.n}] Step ${step}: ${step0.title}`,
    head: branch,
    base: C.runBranch(run.n),
    body: C.prBody(run.n, run.plan, step, summary, tools, env.MODEL ?? ""),
  });
  await save(run, { status: "reviewing", pr: pr.number, reviewRequestedAt: now(), nudged: [] },
    `📝 Step ${step} PR #${pr.number}을 열었습니다${note}. Codex 리뷰와 CI를 기다립니다.`);
  return pr;
}

/**
 * Recovery for implement work that was pushed but never published (e.g. the publish job was lost).
 * Returns true if a PR was opened (or already exists) for the current step branch.
 */
async function recoverPushedWork(run) {
  const st = run.state;
  if (st.status !== "implementing") return false;
  const branch = C.stepBranch(run.n, st.step, st.attempt ?? 1);
  const ref = await gh().get(`/git/ref/heads/${encodeURIComponent(branch)}`, { allow404: true });
  if (!ref) return false;
  const cmp = await gh().get(`/compare/${encodeURIComponent(C.runBranch(run.n))}...${encodeURIComponent(branch)}`);
  if (!cmp.ahead_by) return false;
  const [owner] = REPO.split("/");
  const open = await gh().get(`/pulls?state=open&head=${encodeURIComponent(`${owner}:${branch}`)}`);
  if (open.length) {
    await save(run, { status: "reviewing", pr: open[0].number, reviewRequestedAt: now(), nudged: [] },
      `♻️ Step ${st.step} PR #${open[0].number}을 찾아 검증 단계로 이어갑니다.`);
    return true;
  }
  const last = cmp.commits?.at(-1)?.commit?.message ?? "";
  const summary = last.includes("\n\n") ? last.slice(last.indexOf("\n\n") + 2) : "";
  await openStepPR(run, branch, summary, " (구현 결과를 복구해서)");
  return true;
}

async function publish() {
  if (env.SKIP === "true") return log("prepare skipped; nothing to publish");
  const n = Number(env.ISSUE), mode = env.MODE, step = Number(env.STEP);
  const run = await loadRun(n);
  const st = run?.state;
  if (!run?.plan || !st || st.status !== expectedStatus(mode) || st.step !== step) {
    return log(`state moved on (${st?.status}); not publishing`);
  }
  // 최종 PR 충돌 해결이 실패하면 최종 PR을 살린 채 'final' 중단으로 둔다(재개 시 스텝을 다시 하지 않고 충돌 처리로 돌아감).
  if (st.mergeMain && (env.WORK_RESULT !== "success" || env.BLOCKED || env.CHANGED !== "true")) {
    const until = env.WORK_RESULT !== "success" ? env.LIMIT_UNTIL : null;
    const why = until && Date.parse(until) > Date.now() ? "Claude 사용량 한도" : env.BLOCKED ? `Claude 보고: ${C.oneLine(env.BLOCKED, 300)}` : env.WORK_RESULT !== "success" ? `작업 실행 ${env.WORK_RESULT}` : "새 커밋 없음";
    await save(run, { status: st.mergeFrom ?? "finalizing", mergeMain: null, mergeFiles: null, pr: st.finalPr ?? st.pr });
    return block(await loadRun(n), `최종 PR이 main과 충돌해 자동 정리하지 못했습니다 (Claude 충돌 해결 실패 — ${why}). 충돌을 풀고 orch:go를 다시 붙여 주세요.`, RUN_URL, "final");
  }
  if (env.WORK_RESULT !== "success") {
    const until = env.LIMIT_UNTIL;
    if (until && Date.parse(until) > Date.now()) return holdUntilLimit(run, mode, until);
    return block(run, `Claude 작업 실행이 실패했습니다 (${env.WORK_RESULT}).`, RUN_URL, "work");
  }
  if (env.BLOCKED) return block(run, `Claude 중단 보고: ${C.oneLine(env.BLOCKED, 600)}`, RUN_URL, "work");
  if (env.CHANGED !== "true") {
    return block(run, mode === "fix" ? "수정 요청을 받았지만 새 커밋이 없습니다." : "변경 사항 없이 끝났습니다.", RUN_URL, "work");
  }

  if (env.IMPL) await save(run, { impl: env.IMPL });   // who wrote this step (review goes to the other AI when possible)
  if (mode === "implement") return openStepPR(run, env.BRANCH, env.SUMMARY);

  if (st.mergeMain) {
    if (env.SUMMARY || env.MODEL) await gh().post(`/issues/${st.pr}/comments`, { body: `${C.LOG_MARK}\n**main 충돌 해결 반영**${env.MODEL ? ` · 구현 모델: ${env.MODEL}` : ""}\n\n${env.SUMMARY ?? ""}` });
    await save(run, { status: st.mergeFrom ?? "finalizing", mergeMain: null, syncFor: null, mergeFiles: null },
      `🤝 Claude가 main 충돌을 풀어 최종 PR #${st.pr}에 푸시했습니다. CI가 통과하면 반영합니다.`);
    return;
  }

  if (st.recheck?.length) {
    if (env.SUMMARY || env.MODEL) await gh().post(`/issues/${st.pr}/comments`, { body: `${C.LOG_MARK}\n**재검수 수정 ${st.retries}회차 반영**${env.MODEL ? ` · 구현 모델: ${env.MODEL}` : ""}\n\n${env.SUMMARY ?? ""}` });
    await save(run, { status: "rechecking", reviewRequestedAt: now() }, `🔍 재검수 지적을 고쳐 푸시했습니다. Claude가 다시 검수합니다 (최종 PR #${st.pr}).`);
    const pr = await gh().get(`/pulls/${st.pr}`);
    return evaluateRecheck(await loadRun(n), pr);
  }
  const resolved = await resolveCodexThreads(st.pr).catch((e) => (log("resolve threads failed", e.message), 0));
  if (env.SUMMARY || env.TOOLS || env.MODEL) await gh().post(`/issues/${st.pr}/comments`, { body: `${C.LOG_MARK}\n**수정 ${st.retries}회차 반영**${env.MODEL ? ` · 구현 모델: ${env.MODEL}` : ""}\n\n${env.SUMMARY ?? ""}${env.TOOLS ? `\n\n### 도구 사용 (자동 기록)\n${env.TOOLS}` : ""}` });
  await askCodex(st.pr);
  await save(run, { status: "reviewing", reviewRequestedAt: now(), nudged: [] },
    `🔍 Step ${step} 수정 커밋을 푸시하고 재검증을 요청했습니다 (PR #${st.pr}, 기존 Codex 스레드 ${resolved}건 resolve).`);
}

// ---------------------------------------------------------------- main

// ---------------------------------------------------------------- claude-review: prepare / publish
// Runs with the workflow GITHUB_TOKEN only (no owner PAT): reads the plan, posts one verdict comment.

async function reviewPrepare() {
  const n = Number(env.ISSUE), prNumber = Number(env.PR), sha = env.SHA;
  const run = await loadRun(n, ro());
  const st = run?.state;
  const pr = await ro().get(`/pulls/${prNumber}`, { allow404: true });
  const recheck = st?.status === "rechecking" && st.finalPr === prNumber;
  if (!run?.plan || !st || (st.status !== "reviewing" && !recheck) || st.pr !== prNumber || pr?.head.sha !== sha) {
    log(`skip review: state=${st?.status} pr=${st?.pr} head=${pr?.head.sha?.slice(0, 7)}`);
    setOutput("skip", "true");
    return;
  }
  setOutput("skip", "false");
  setOutput("prompt", recheck ? C.recheckPrompt(run.plan, st.recheck ?? [], `origin/${pr.base.ref}`) : C.reviewPrompt(run.plan, st.step, `origin/${pr.base.ref}`));
}

async function reviewPublish() {
  if (env.SKIP === "true") return;
  const sha = env.SHA;
  let parsed = null;
  try {
    parsed = env.CLAUDE_OUTCOME === "success" ? C.parseReviewFile(fs.readFileSync(".orch/REVIEW.json", "utf8")) : null;
  } catch { parsed = null; }
  const verdict = parsed?.verdict ?? "ERROR";
  const summary = parsed?.summary ?? `검수 결과 파일이 없거나 형식이 잘못되었습니다 (Claude 실행 결과: ${env.CLAUDE_OUTCOME}).`;
  await ro().post(`/issues/${env.PR}/comments`, {
    body: C.claudeReviewComment({ sha, verdict, summary, findings: parsed?.findings ?? [], runUrl: RUN_URL, tools: env.TOOLS ?? "" }),
  });
  log(`claude review ${verdict} for ${sha.slice(0, 7)}`);
}

export const commands = { event: onEvent, prepare, commit: commitAndPush, publish, watchdog, "review-prepare": reviewPrepare, "review-publish": reviewPublish };

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const cmd = process.argv[2];
  if (!commands[cmd]) {
    console.error(`usage: main.mjs ${Object.keys(commands).join("|")}`);
    process.exit(2);
  }
  commands[cmd]().catch(async (e) => {
    console.error(e);
    process.exit(1);
  });
}
