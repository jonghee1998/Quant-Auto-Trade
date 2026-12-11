// Orchestrator core: pure functions only (no I/O). Easy to unit-test.
//
// Model
// - Run = one GitHub Issue. The issue body holds the plan (first ```json block),
//   a human-readable board, and a machine state marker <!-- orch-state:v1 {...} -->.
// - Each step = one PR from orch/run-<n>-step-<k> into orch/run-<n>.
// - Verdict = trusted Codex review-state on the exact PR head SHA + CI check runs.

export const CODEX_BOT = Object.freeze({ login: "chatgpt-codex-connector[bot]", id: 199175422, type: "Bot" });

export const LABELS = Object.freeze({
  go: "orch:go",          // owner adds -> start / resume
  cancel: "orch:cancel",  // owner adds -> cancel
  run: "orch:run",        // set by orchestrator while a run is active
  blocked: "orch:blocked",
  done: "orch:done",
  wait: "orch:wait",      // set by orchestrator: plan.after issues not finished yet (starts automatically later)
});

export const LOG_MARK = "<!-- orch:log -->";
export const PROTECTED_PATHS = [/^\.github\//, /^scripts\/orch\//];
export const MAX_STEPS = 10;
export const DEFAULT_MAX_RETRIES = 3;

export const runBranch = (n) => `orch/run-${n}`;
export const stepBranch = (n, step, attempt = 1) =>
  `orch/run-${n}-step-${step}${attempt > 1 ? `-a${attempt}` : ""}`;

// ---------------------------------------------------------------- plan

const PLAN_RE = /```json[^\n]*\n([\s\S]*?)```/;

export function parsePlan(body) {
  const m = PLAN_RE.exec(body ?? "");
  if (!m) return { ok: false, error: "본문에 ```json 계획 블록이 없습니다." };
  let raw;
  try {
    raw = JSON.parse(m[1]);
  } catch (e) {
    return { ok: false, error: `계획 JSON 파싱 실패: ${e.message}` };
  }
  return validatePlan(raw);
}

const isStr = (v) => typeof v === "string" && v.trim().length > 0;
const isStrArr = (v) => Array.isArray(v) && v.every(isStr);
const isModel = (v) => typeof v === "string" && /^[a-z0-9][a-z0-9.\-]{0,63}$/.test(v);

export function validatePlan(p) {
  const err = (e) => ({ ok: false, error: e });
  if (!p || typeof p !== "object") return err("계획이 객체가 아닙니다.");
  if (!isStr(p.goal)) return err("goal이 비어 있습니다.");
  if (!Array.isArray(p.steps) || p.steps.length === 0) return err("steps가 비어 있습니다.");
  if (p.steps.length > MAX_STEPS) return err(`steps는 최대 ${MAX_STEPS}개입니다.`);
  for (const [i, s] of p.steps.entries()) {
    const at = `steps[${i}]`;
    if (!s || typeof s !== "object") return err(`${at}가 객체가 아닙니다.`);
    if (s.id !== i + 1) return err(`${at}.id는 ${i + 1}이어야 합니다.`);
    if (!isStr(s.title)) return err(`${at}.title이 비어 있습니다.`);
    if (!isStr(s.task)) return err(`${at}.task가 비어 있습니다.`);
    if (!isStrArr(s.done_when) || s.done_when.length === 0) return err(`${at}.done_when이 비어 있습니다.`);
    if (s.stop_if !== undefined && !Array.isArray(s.stop_if)) return err(`${at}.stop_if는 배열이어야 합니다.`);
    if (s.stop_if && !isStrArr(s.stop_if)) return err(`${at}.stop_if에 빈 항목이 있습니다.`);
  }
  const maxRetries = p.max_retries ?? DEFAULT_MAX_RETRIES;
  if (!Number.isInteger(maxRetries) || maxRetries < 0 || maxRetries > 3) return err("max_retries는 0~3 정수입니다.");
  if (p.model !== undefined && !isModel(p.model)) return err("model 형식이 올바르지 않습니다.");
  for (const [i, s] of p.steps.entries()) {
    if (s.model !== undefined && !isModel(s.model)) return err(`steps[${i}].model 형식이 올바르지 않습니다.`);
  }
  if (p.auto_merge !== undefined && typeof p.auto_merge !== "boolean") return err("auto_merge는 true/false입니다.");
  if (p.try !== undefined && !(typeof p.try === "string" && p.try.length <= 2000)) return err("try는 2000자 이내 문자열입니다.");
  if (p.after !== undefined && !(Array.isArray(p.after) && p.after.length <= 10 && p.after.every((x) => Number.isInteger(x) && x > 0))) return err("after는 먼저 끝나야 하는 Issue 번호 배열(최대 10개)입니다.");
  return {
    ok: true,
    plan: {
      goal: p.goal.trim(),
      context: isStr(p.context) ? p.context.trim() : "",
      model: p.model ?? null,
      max_retries: maxRetries,
      auto_merge: p.auto_merge ?? true,
      try: isStr(p.try) ? p.try.trim() : "",
      // 비어 있으면 넣지 않는다: 정규화 결과는 계획 해시(감사 통과 표시)에 쓰이므로, after 없는 기존 계획의 해시를 바꾸지 않는다.
      ...(p.after?.length ? { after: [...new Set(p.after)] } : {}),
      steps: p.steps.map((s) => ({
        id: s.id,
        title: s.title.trim(),
        task: s.task.trim(),
        done_when: s.done_when.map((x) => x.trim()),
        stop_if: (s.stop_if ?? []).map((x) => x.trim()),
        model: s.model ?? null,
      })),
    },
  };
}

// ---------------------------------------------------------------- model selection

export const MODEL_LIGHT = "sonnet";
export const MODEL_HEAVY = "opus";
/** "fable" in a plan → this model id (analysis·hypothesis·model-design steps). ORCH_FABLE off → Opus. */
export const MODEL_FABLE = "claude-fable-5-2";
/** After this many failed reviews on one step, a light model is escalated to the heavy one. */
export const ESCALATE_AFTER = 2;
/** Step text that suggests risky work (DB, auth, payment, permissions, deploy) → heavy model by default. */
const HEAVY_TEXT_RE = /(migration|schema|\bsql\b|database|\bdb\b|auth|login|session|password|token|oauth|payment|billing|permission|security|deploy|DB|데이터베이스|스키마|인증|로그인|비밀번호|결제|권한|보안|배포|마이그레이션)/i;

/**
 * Model for a step's implement/fix run.
 * Priority: step.model > plan.model > auto (risky text → opus, else sonnet).
 * plan.model (a whole-plan default) does not apply to the first fix rounds (retries 1..ESCALATE_AFTER-1): review fixes
 * are usually small, so they go to the auto pick (주간 회고 2026-12-05: Opus 36/41 fixes came from plan-level "opus").
 * A light model is escalated to opus once the step has failed review ESCALATE_AFTER times.
 * @returns {{model: string, why: string}}
 */
export function pickModel(plan, stepId, retries = 0) {
  const step = plan.steps.find((s) => s.id === stepId) ?? {};
  let model, why;
  if (step.model) [model, why] = [step.model, "스텝 지정"];
  else if (plan.model && !(retries > 0 && retries < ESCALATE_AFTER)) [model, why] = [plan.model, "계획 지정"];
  else if (HEAVY_TEXT_RE.test(`${step.title ?? ""}\n${step.task ?? ""}`)) [model, why] = [MODEL_HEAVY, "자동(위험 작업)"];
  else [model, why] = [MODEL_LIGHT, "자동(일반 작업)"];
  if (retries >= ESCALATE_AFTER && /sonnet|haiku/i.test(model)) [model, why] = [MODEL_HEAVY, `검수 ${retries}회 실패로 상향`];
  return { model, why };
}

// ---------------------------------------------------------------- ON/OFF switches
//
// Read from repository variables (Settings → Secrets and variables → Actions → Variables), passed in as env:
//   ORCH_SONNET / ORCH_OPUS / ORCH_CODEX  on|off   (unset = on)
//   ORCH_PAUSED                            on|off   (on = no new work at all; unset = off)
//   ORCH_WINDOW                            "HH:MM-HH:MM" in Asia/Seoul, e.g. "08:00-23:30" or "22:00-06:00" (unset = always)
// Switches gate only NEW dispatches (implement / fix / fallback review). Work already running drains.

const OFF_RE = /^(off|false|0|no|disabled?)$/i;
const ON_RE = /^(on|true|1|yes|enabled?)$/i;
const flag = (v, dflt) => {
  const t = String(v ?? "").trim();
  if (!t) return dflt;
  if (OFF_RE.test(t)) return false;
  if (ON_RE.test(t)) return true;
  return dflt;
};

export function readSwitches(e = {}) {
  return {
    sonnet: flag(e.ORCH_SONNET, true),
    opus: flag(e.ORCH_OPUS, true),
    fable: flag(e.ORCH_FABLE, true),
    codex: flag(e.ORCH_CODEX, true),
    paused: flag(e.ORCH_PAUSED, false),
    auto: flag(e.ORCH_AUTO, false),
    codexDev: flag(e.ORCH_CODEX_DEV, true),
    window: String(e.ORCH_WINDOW ?? "").trim(),
  };
}

const WINDOW_RE = /^([01]\d|2[0-3]):([0-5]\d)\s*-\s*([01]\d|2[0-4]):([0-5]\d)$/;
/** Is nowMs inside "HH:MM-HH:MM" (Asia/Seoul)? Empty → always open. Invalid → closed (fail closed). Wraps past midnight. */
export function windowOpen(window, nowMs = Date.now()) {
  if (!window) return true;
  const m = WINDOW_RE.exec(window);
  if (!m) return false;
  const a = Number(m[1]) * 60 + Number(m[2]), b = Number(m[3]) * 60 + Number(m[4]);
  const kst = new Date(nowMs + 9 * 3600 * 1000);
  const t = kst.getUTCHours() * 60 + kst.getUTCMinutes();
  if (a === b) return true;
  return a < b ? t >= a && t < b : t >= a || t < b;
}

/** Reason new work may not start right now, or null. */
export function gateReason(sw, nowMs = Date.now()) {
  if (sw.paused) return "전체 일시정지(ORCH_PAUSED) 상태";
  if (!windowOpen(sw.window, nowMs)) return `작업 시간대(${sw.window}, 한국시간) 밖`;
  return null;
}

const isFable = (model) => /fable/i.test(model);
const isHeavy = (model) => /opus|fable/i.test(model);

/**
 * Apply ON/OFF switches to a picked model.
 * @returns {{model: string, why: string} | {hold: string}}
 */
export function resolveModel(pick, sw) {
  if (isFable(pick.model)) {
    if (sw.fable !== false) return { model: MODEL_FABLE, why: pick.why };
    pick = { model: MODEL_HEAVY, why: `${pick.why} → Fable OFF라 Opus` };
  }
  const heavy = isHeavy(pick.model);
  if (heavy ? sw.opus : sw.sonnet) return pick;
  if (heavy && sw.sonnet) return { model: MODEL_LIGHT, why: `${pick.why} → Opus OFF라 Sonnet` };
  if (!heavy && sw.opus) return { model: MODEL_HEAVY, why: `${pick.why} → Sonnet OFF라 Opus` };
  return { hold: "Sonnet·Opus가 모두 OFF" };
}

/** Who reviews a step PR given the switches: codex first, Opus fallback. */
/**
 * Who implements/fixes now: Codex takes over while Claude is usage-limited (state.claudeLimitedUntil in the
 * future), if Codex is ON and allowed to develop (ORCH_CODEX_DEV, default on). Otherwise Claude.
 */
export function pickImpl(st, sw, nowMs = Date.now()) {
  const until = st?.claudeLimitedUntil ? Date.parse(st.claudeLimitedUntil) : NaN;
  return sw.codex && sw.codexDev && until > nowMs ? "codex" : "claude";
}

/** Claude is usage-limited right now (per the run state). */
export const claudeLimited = (st, nowMs = Date.now()) => !!st?.claudeLimitedUntil && Date.parse(st.claudeLimitedUntil) > nowMs;

/** Codex root-cause prompt for a step that failed review twice (read-only; the fixer gets its answer). */
export function diagnosePrompt(fixPrompt) {
  return [
    "너는 독립 분석가다. 코드는 바꾸지 않는다(읽기 전용). 아래는 같은 스텝이 검수에서 두 번 이상 떨어진 뒤 개발자에게 줄 수정 지시다.",
    "왜 반복해서 떨어지는지 근본 원인을 찾는다: 지적이 가리키는 코드·테스트를 직접 읽고, 지난 수정이 증상만 고쳤는지, 완료 기준과 구현 방향이 어긋났는지, 테스트·환경 문제인지 본다.",
    "## 출력 (마크다운, 2000자 안팎)",
    "1. 근본 원인 (파일·줄 근거)  2. 이번 수정에서 꼭 바꿔야 할 것  3. 하지 말아야 할 것(또 실패하는 방향)",
    "## 수정 지시",
    fixPrompt,
  ].join("\n\n");
}

/** Append the Codex diagnosis (if any) to the developer prompt. */
export function withDiagnosis(prompt, diag) {
  const d = String(diag ?? "").trim();
  return d ? `${prompt}\n\n## 반복 실패 원인 분석 (Codex, 참고)\n같은 스텝이 두 번 떨어져 Codex가 원인을 분석했다. 근거를 직접 확인하고 반영한다.\n\n${d.slice(0, 6000)}` : prompt;
}

export function reviewRoute(sw, codexUnavailable) {
  if (sw.codex && !codexUnavailable) return "codex";
  if (sw.opus) return "claude";
  return null; // nobody can review
}

// ---------------------------------------------------------------- state marker + board

// The marker JSON is one line with < and > escaped (stateMarker), so it can never span text the PM wrote.
// A plan that merely mentions the marker (e.g. "<!-- orch-state:v1 --> 마커") does not match; the engine's own
// marker is appended last, so the last valid match wins.
const STATE_RE = /<!-- orch-state:v1 (\{[^<>\n]*\}) -->/g;
const BOARD_RE = /\n*<!-- orch-board:start -->[\s\S]*?<!-- orch-board:end -->\n*/;

/** 사람 판단을 기다리는 run이 다른 일을 막지 않게 되기까지의 시간(그동안 Codex PM 자동 재개를 시도한다). */
export const PARK_AFTER_MIN = 30;

/** 중단(blocked)된 뒤 PARK_AFTER_MIN이 지난 run: 사람 판단 대기 — 다음 계획·순찰은 이 run과 겹치지 않는 일을 이어 간다. */
export function isParked(issue, nowMs = Date.now()) {
  const names = (issue?.labels ?? []).map((l) => (typeof l === "string" ? l : l.name));
  if (!names.includes(LABELS.blocked)) return false;
  const st = readState(issue.body);
  if (!st || st.status !== "blocked") return false;
  const at = Date.parse(st.updatedAt ?? "");
  return Number.isFinite(at) && nowMs - at >= PARK_AFTER_MIN * 60_000;
}

export function readState(body) {
  let found = null;
  for (const m of (body ?? "").matchAll(STATE_RE)) {
    try {
      const s = JSON.parse(m[1]);
      if (s && typeof s === "object" && s.v === 1) found = s;
    } catch { /* not ours */ }
  }
  return found;
}

export function stateMarker(state) {
  // Escape < and > so the JSON can never close the HTML comment early.
  const json = JSON.stringify(state).replace(/</g, "\\u003c").replace(/>/g, "\\u003e");
  return `<!-- orch-state:v1 ${json} -->`;
}

export function stripManaged(body) {
  return (body ?? "").replace(BOARD_RE, "\n").replace(STATE_RE, "").trimEnd();
}

export function composeBody(original, plan, state, now = new Date()) {
  const board = plan ? renderBoard(plan, state, now) : "";
  return `${stripManaged(original)}\n\n<!-- orch-board:start -->\n${board}\n<!-- orch-board:end -->\n${stateMarker(state)}\n`;
}

export const WEEKDAY_KO = ["일", "월", "화", "수", "목", "금", "토"];

/** "2026-11-21(토) 08:00 KST" — the weekday avoids date mix-ups on a phone. */
export function kst(iso) {
  const d = new Date(new Date(iso).getTime() + 9 * 3600 * 1000);
  const t = d.toISOString();
  return `${t.slice(0, 10)}(${WEEKDAY_KO[d.getUTCDay()]}) ${t.slice(11, 16)} KST`;
}

const STATUS_TEXT = {
  implementing: "🔄 구현 중 (Claude)",
  reviewing: "🔍 검증 중 (Codex + CI)",
  fixing: "🛠️ 수정 중 (Claude)",
  blocked: "⛔ 중단 — 판단 필요",
  finalizing: "🟢 전체 통과 — 최종 CI 확인 후 자동 반영",
  awaiting_merge: "🟡 전체 통과 — 반영 승인 대기 (완공 보고서 확인)",
  done: "🏁 완료",
  cancelled: "🚫 취소됨",
};

export function renderBoard(plan, state, now = new Date()) {
  const total = plan.steps.length;
  const st = state ?? {};
  const head = st.status
    ? `**상태**: ${STATUS_TEXT[st.status] ?? st.status} · Step ${st.step ?? "-"}/${total}` +
      (st.status === "reviewing" || st.status === "fixing" ? ` · 재시도 ${st.retries ?? 0}/${plan.max_retries}` : "") +
      (st.pr ? ` · PR #${st.pr}` : "") +
      (st.finalPr ? ` · 최종 PR #${st.finalPr}` : "")
    : "**상태**: 대기 — `orch:go` 라벨을 붙이면 시작합니다.";
  const passed = st.passed ?? {};
  const lines = plan.steps.map((s) => {
    if (passed[s.id]) return `- [x] Step ${s.id}. ${s.title} — 통과 (#${passed[s.id]})`;
    if (st.step === s.id && !["finalizing", "awaiting_merge", "done", "cancelled"].includes(st.status)) {
      return `- [ ] **Step ${s.id}. ${s.title} — ${STATUS_TEXT[st.status] ?? st.status}**`;
    }
    return `- [ ] Step ${s.id}. ${s.title}`;
  });
  const reason = st.status === "blocked" && st.reason ? `\n> 중단 사유: ${oneLine(st.reason, 300)}`
    : st.held ? `\n> ⏸️ 대기 중: ${oneLine(st.held.reason, 200)} (스위치가 켜지면 자동으로 이어감)` : "";
  return [
    "---",
    "### 진행 상황 (orchestrator)",
    head + reason,
    "",
    ...lines,
    "",
    `_마지막 갱신: ${kst(st.updatedAt ?? now.toISOString())}_`,
  ].join("\n");
}

export const oneLine = (s, n = 200) => String(s ?? "").replace(/\s+/g, " ").trim().slice(0, n);

// ---------------------------------------------------------------- PR linkage

export const prMarker = (n, step) => `<!-- orch-run:${n}:${step} -->`;
export function parsePrMarker(body) {
  const m = /<!-- orch-run:(\d+):(\d+) -->/.exec(body ?? "");
  return m ? { issue: Number(m[1]), step: Number(m[2]) } : null;
}

// ---------------------------------------------------------------- Codex verdict

export function isTrustedCodex(user) {
  return !!user && user.login === CODEX_BOT.login && Number(user.id) === CODEX_BOT.id && user.type === CODEX_BOT.type;
}

const CODEX_RE = /<!--\s*codex-review-state:v1\s+(\{[\s\S]*?\})\s*-->/;

export function parseCodexState(body) {
  const m = CODEX_RE.exec(body ?? "");
  if (!m) return null;
  let j;
  try { j = JSON.parse(m[1]); } catch { return null; }
  const cr = j?.code_review;
  if (!cr || typeof cr !== "object") return null;
  if (typeof cr.commit_sha !== "string" || !/^[a-f0-9]{40}$/.test(cr.commit_sha)) return null;
  if (typeof cr.status !== "string") return null;
  if (cr.status === "completed" && typeof cr.has_unresolved_findings !== "boolean") return null;
  return { sha: cr.commit_sha, status: cr.status, unresolved: cr.has_unresolved_findings };
}

/**
 * Codex verdict for an exact head SHA.
 * The connector keeps ONE summary comment and edits it, so the latest trusted marker wins.
 * If that latest marker is for another SHA, the head has no verdict yet ("none").
 * @returns {{result: "none"|"pending"|"pass"|"fail"|"error", status?: string, url?: string}}
 */
const CODEX_LIMIT_RE = /reached your Codex usage limits?|usage limits? for code reviews?/i;

export function codexVerdict(comments, headSha) {
  let best = null;
  let limit = null; // plain-text "usage limits" notice (no state marker)
  for (const c of comments ?? []) {
    if (!isTrustedCodex(c.user)) continue;
    const at = c.updated_at ?? c.created_at ?? "";
    const s = parseCodexState(c.body);
    if (!s) {
      if (CODEX_LIMIT_RE.test(c.body ?? "") && (!limit || at > limit.at)) limit = { at, url: c.html_url };
      continue;
    }
    if (!best || at > best.at) best = { ...s, at, url: c.html_url };
  }
  // A limit notice newer than any review of the current head means Codex cannot review it.
  if (limit && (!best || best.sha !== headSha || limit.at > best.at)) return { result: "error", status: "usage_limit", url: limit.url };
  if (!best || best.sha !== headSha) return { result: "none" };
  if (best.status === "completed") return { result: best.unresolved ? "fail" : "pass", status: best.status, url: best.url, at: best.at };
  if (best.status === "failed") return { result: "error", status: best.status, url: best.url };
  return { result: "pending", status: best.status, url: best.url };
}

// ---------------------------------------------------------------- CI verdict

const OK_CONCLUSIONS = new Set(["success", "skipped", "neutral"]);

/** @returns {{result: "none"|"pending"|"success"|"failure", failed: {name: string, url: string}[]}} */
export function ciVerdict(checkRuns, excludeNames = []) {
  const runs = (checkRuns ?? []).filter((r) => !excludeNames.includes(r.name));
  if (runs.length === 0) return { result: "none", failed: [] };
  // GitHub sometimes leaves a finished check at status "in_progress" with its conclusion and completed_at set.
  const done = (r) => r.status === "completed" || (!!r.conclusion && !!r.completed_at);
  if (runs.some((r) => !done(r))) return { result: "pending", failed: [] };
  const failed = runs.filter((r) => !OK_CONCLUSIONS.has(r.conclusion)).map((r) => ({ name: r.name, url: r.html_url }));
  return { result: failed.length ? "failure" : "success", failed };
}

// ---------------------------------------------------------------- decision

/**
 * @returns {{action: "wait"|"pass"|"fail"|"block", reason?: string}}
 */
export function decide(codex, ci, { requireCi = true } = {}) {
  if (codex.result === "error") {
    return { action: "block", reason: `Codex 리뷰가 실패했습니다(status=${codex.status}). 사용량 한도를 확인한 뒤 재개해 주세요.` };
  }
  if (codex.result === "none" || codex.result === "pending") return { action: "wait", reason: "Codex 판정 대기" };
  if (ci.result === "pending") return { action: "wait", reason: "CI 대기" };
  // Codex can finish before CI has even registered its check runs: "none" means "not yet", not "no CI".
  if (ci.result === "none" && requireCi) return { action: "wait", reason: "CI 시작 대기" };
  const reasons = [];
  if (codex.result === "fail") reasons.push(codex.source === "claude" ? "Claude 대체 검수 FAIL" : "Codex 미해결 지적 있음");
  if (ci.result === "failure") reasons.push(`CI 실패: ${ci.failed.map((f) => f.name).join(", ")}`);
  return reasons.length ? { action: "fail", reason: reasons.join(" / ") } : { action: "pass" };
}

export function touchesProtected(files) {
  return (files ?? []).filter((f) => PROTECTED_PATHS.some((re) => re.test(f)));
}

// ---------------------------------------------------------------- plan lint (deterministic checks before review)

/** 구현 AI가 실행할 수 없는 명령 형태: 환경변수 앞붙임(FOO=1 npm …), env/bash -c 래퍼. */
const BLOCKED_CMD_RE = /(?:^|[\s`'"(])((?:[A-Z][A-Z0-9_]*=\S*\s+)+(?:npm|npx|node|python3?|pytest)\b[^`'"\n]*|(?:env|bash\s+-c|sh\s+-c)\s+[^`'"\n]*)/;

/**
 * 계획에서 구현 AI 권한으로 실행할 수 없는 명령을 찾는다(#379 재발 방지).
 * @returns {{step:number, severity:"medium", body:string}[]}
 */
/** Step text that points at the plan Issue body, which the implementer never receives (only goal + its own step). */
const PLAN_BODY_REF_RE = /(이|위|아래|본|해당)\s*계획(의)?\s*(본문|설명)|계획\s*본문|확정\s*(구성|본보기)|Issue\s*본문/;

export function lintPlan(plan) {
  const out = [];
  for (const s of plan?.steps ?? []) {
    const ref = PLAN_BODY_REF_RE.exec(String(s.task ?? ""));
    if (ref) out.push({ step: s.id, severity: "medium", body: `[자동 검사] task가 '${ref[0]}'을(를) 참조한다. 구현 AI는 전체 목표와 자기 스텝 지시만 받고 계획 Issue 본문은 받지 않는다. 필요한 내용(확정안·본보기·수치)을 이 스텝 task에 직접 적어라.` });
    for (const [field, text] of [["task", s.task], ...(s.done_when ?? []).map((x) => ["done_when", x])]) {
      const m = BLOCKED_CMD_RE.exec(String(text ?? ""));
      if (m) out.push({ step: s.id, severity: "medium", body: `[자동 검사] ${field}의 \`${m[1].trim().slice(0, 80)}\`는 구현 AI 권한상 실행이 거부된다(허용: npm·npx·node·python3·ls·cat·mkdir·git 일부, 환경변수 앞붙임·env·bash -c 불가). package.json scripts에 넣고 \`npm run <이름>\`으로 바꿔라.` });
    }
  }
  return out;
}

// ---------------------------------------------------------------- prompts

const RULES = (step) => [
  "## 작업 규칙",
  `- 이 지시의 Step ${step.id}만 구현한다. 다음 스텝을 미리 하지 않는다.`,
  "- 테스트가 있으면 실행해 통과시킨다 (`npm test`). 새 기능에는 테스트를 추가한다.",
  "- `.github/`와 `scripts/orch/`는 수정하지 않는다.",
  "- git push, 브랜치 생성, PR 생성은 하지 않는다. 커밋·푸시·PR은 오케스트레이터가 한다.",
  "- 파일을 지워야 하면 `git rm <경로>`를 쓴다 (`rm`은 허용되지 않음).",
  "- 셸 명령은 `npm`·`npx`·`node`·`python3`·`ls`·`cat`·`mkdir`·`git status/diff/log/add/rm/commit`으로 시작해야 허용된다. 환경변수를 앞에 붙인 명령(`FOO=1 npm …`)이나 `env`·`bash -c`는 거부되므로, 필요하면 `package.json` scripts에 넣고 `npm run <이름>`으로 실행한다.",
  "- 저장소에 `.claude/skills/`·`.claude/agents/`가 있으면 활용한다: 끝내기 전 `verification-loop` 스킬이 있으면 Skill 도구로 실행하고, 빌드·타입 오류는 해당 보조 에이전트(예: `build-error-resolver`)에 Task 도구로 맡길 수 있다. 스킬 지시가 이 규칙과 충돌하면 이 규칙이 우선한다.",
  "- 작업을 시작하면 먼저 `.orch/SUMMARY.md`를 만들어 두고(제목·바꿀 파일), 끝나면 다음 형식으로 채운다:",
  "  - `## 변경 요약` 3~5줄",
  "  - `## 완료 기준 확인` done_when 항목별 ✅/❌와 근거(실행한 명령과 실제 출력 숫자)",
  "  - 이 환경에서 실행할 수 없는 검사(예: 브라우저 화면 검사)는 `- ⏭ <검사 이름>: 이 환경에서 실행 불가 — PR의 CI 결과로 확인`처럼 사실대로 적는다. `SCREENS_LINE` 같은 자리표시자를 남기지 않는다.",
  "  - SUMMARY.md는 커밋되지 않고 오케스트레이터가 커밋 메시지·PR 본문으로 옮긴다. 검수 지적이 SUMMARY 내용뿐이면 SUMMARY만 고쳐도 된다(오케스트레이터가 빈 커밋으로 반영한다).",
  "- 중단 조건에 해당하거나 범위 밖 변경 없이는 완료할 수 없으면, 구현을 멈추고",
  "  `.orch/BLOCKED.md`에 이유와 사람이 판단할 내용을 적는다. 추측으로 진행하지 않는다.",
];

const stepBlock = (plan, step) => [
  `## 전체 목표\n${plan.goal}`,
  plan.context ? `## 맥락\n${plan.context}` : "",
  `## Step ${step.id}/${plan.steps.length}: ${step.title}\n${step.task}`,
  `## 완료 기준 (done_when)\n${step.done_when.map((x) => `- ${x}`).join("\n")}`,
  step.stop_if.length ? `## 중단 조건 (stop_if)\n${step.stop_if.map((x) => `- ${x}`).join("\n")}` : "",
];

export function implementPrompt(plan, stepId) {
  const step = plan.steps.find((s) => s.id === stepId);
  const done = plan.steps.filter((s) => s.id < stepId).map((s) => `- Step ${s.id}. ${s.title} (완료, 이미 코드에 반영됨)`);
  return [
    "너는 이 저장소의 개발자다. 아래 스텝 하나를 구현한다.",
    ...stepBlock(plan, step),
    done.length ? `## 이전 스텝\n${done.join("\n")}` : "",
    ...RULES(step),
  ].filter(Boolean).join("\n\n");
}

export function fixPrompt(plan, stepId, { round, maxRetries, findings, reviewBodies, ciFailed }) {
  const step = plan.steps.find((s) => s.id === stepId);
  const f = (findings ?? []).map((x, i) => `${i + 1}. \`${x.path}${x.line ? `:${x.line}` : ""}\` — ${x.body.trim()}`);
  const r = (reviewBodies ?? []).map((b) => b.trim()).filter(Boolean);
  const ci = (ciFailed ?? []).map((x) => `- ${x.name}: ${x.url}`);
  return [
    `너는 이 저장소의 개발자다. Step ${step.id} PR이 독립 검증에서 실패했다. 지적 사항을 모두 고친다. (수정 ${round}/${maxRetries}회차)`,
    ...stepBlock(plan, step),
    f.length ? `## Codex 지적 (현재 커밋 기준)\n${f.join("\n")}` : "",
    r.length ? `## Codex 리뷰 본문\n${r.join("\n\n")}` : "",
    ci.length ? `## 실패한 CI 체크\n${ci.join("\n")}\n로컬에서 같은 명령(npm test 등)을 실행해 원인을 찾아 고친다.` : "",
    !f.length && !r.length && !ci.length ? "## 지적 내용\n자동 수집된 지적이 없다. 완료 기준을 다시 점검하고 누락된 부분을 보완한다." : "",
    ...RULES(step),
  ].filter(Boolean).join("\n\n");
}

/** Final PR conflicts with main: main is already merged into the run branch with conflict markers left in `files`. */
export function mergePrompt(plan, stepId, files) {
  const step = plan.steps.find((s) => s.id === stepId) ?? plan.steps.at(-1);
  return [
    "너는 이 저장소의 개발자다. 이 run의 모든 스텝은 검수를 통과했지만, 그사이 다른 작업이 main에 먼저 반영되어 최종 PR이 main과 충돌한다.",
    "오케스트레이터가 이미 `origin/main`을 run 브랜치에 병합해 두었고, 아래 파일에 충돌 표시(`<<<<<<<`, `=======`, `>>>>>>>`)가 남아 있다.",
    `## 전체 목표\n${plan.goal}`,
    `## 충돌 파일\n${(files ?? []).map((f) => `- \`${f}\``).join("\n") || "- (git status로 확인)"}`,
    "## 할 일",
    "- `git diff`와 `git log origin/main`으로 양쪽이 무엇을 바꿨는지 읽는다.",
    "- 충돌 표시를 모두 없애고 **양쪽 변경을 다 살린다**. 같은 줄을 서로 다르게 바꿨으면 main의 최신 결정(문구·일정·구조)을 따르되 이 run의 목표가 빠지지 않게 합친다. 검사 목록·테스트·문서 표처럼 양쪽이 항목을 더한 곳은 둘 다 남긴다.",
    "- 한쪽이 바꾼 동작 때문에 다른 쪽 테스트·검사 기대값이 어긋나면, 지금 코드의 실제 동작에 맞게 기대값을 고친다(검사를 약하게 만들지 않는다).",
    "- 테스트(`npm test` 등 이 저장소의 검사)를 실행해 통과시킨다.",
    "- 병합 커밋은 오케스트레이터가 만든다. `git merge`·`git commit --amend`·`git reset`을 하지 않는다.",
    "## 작업 규칙", ...RULES(step).slice(2),
  ].join("\n\n");
}

export function prBody(n, plan, stepId, summary, tools = "", model = "") {
  const step = plan.steps.find((s) => s.id === stepId);
  return [
    prMarker(n, stepId),
    `Run #${n} · Step ${stepId}/${plan.steps.length}: **${step.title}**`,
    ...(model ? [`구현 모델: ${model}`] : []),
    "",
    summary?.trim() || "_(Claude가 SUMMARY를 남기지 않았습니다)_",
    "",
    ...(tools ? ["### 도구 사용 (자동 기록)", tools, ""] : []),
    "---",
    `완료 기준:\n${step.done_when.map((x) => `- ${x}`).join("\n")}`,
    "",
    `_orchestrator가 생성한 스텝 PR입니다. Codex 검증과 CI를 통과하면 \`${runBranch(n)}\`에 자동으로 합쳐집니다._`,
  ].join("\n");
}

/** ECC usage from a step PR's tool line: "스킬: `a`, `b` | 보조 에이전트: ..." → short cell text. */
export function eccCell(body) {
  const line = /^🧰 .*$/m.exec(body ?? "")?.[0];
  if (!line) return "-";
  const pick = (label) => {
    const m = new RegExp(`${label}: ([^|]+)`).exec(line);
    const v = (m?.[1] ?? "").trim();
    return v && v !== "없음" ? v.replace(/`/g, "") : "";
  };
  const parts = [pick("스킬"), pick("보조 에이전트")].filter(Boolean);
  return parts.length ? parts.join(" / ") : "없음";
}

// ---------------------------------------------------------------- final report + risk gate

export const finalMarker = (n) => `<!-- orch-final:${n} -->`;
export function parseFinalMarker(body) {
  const m = /<!-- orch-final:(\d+) -->/.exec(body ?? "");
  return m ? Number(m[1]) : null;
}

// Changes a non-developer owner should look at before they reach main.
export const RISK_RULES = [
  { re: /(^|\/)(migrations?|prisma)\/|\.sql$|(^|\/)schema\.(prisma|sql|[mc]?[jt]s)$/i, reason: "DB 구조 변경" },
  { re: /(auth|login|logout|session|password|passwd|token|oauth|payment|billing|checkout|permission|rbac|acl|middleware)/i, reason: "로그인·결제·권한 관련 코드" },
  { re: /^\.github\//, reason: "GitHub Actions·저장소 설정 변경" },
  { re: /^scripts\/orch\//, reason: "오케스트레이터 자체 변경" },
  { re: /(^|\/)(vercel\.json|netlify\.toml|Dockerfile|docker-compose\.ya?ml|fly\.toml|wrangler\.toml|next\.config\.[mc]?[jt]s)$/i, reason: "배포·빌드 설정 변경" },
  { re: /(^|\/)\.env/i, reason: "환경변수 파일" },
  { re: /(^|\/)certs?\//i, reason: "인증서 파일" },
  { re: /(^|\/)(package-lock\.json|yarn\.lock|pnpm-lock\.yaml|requirements[^/]*\.txt|poetry\.lock|go\.sum|Cargo\.lock)$/i, reason: "의존성 잠금 파일 변경" },
];
export const MAX_LOW_RISK_FILES = 40;

const DEP_FIELDS = ["dependencies", "devDependencies", "peerDependencies", "optionalDependencies"];

/** Dependency changes between two package.json objects (null = file missing). */
export function depDiff(oldPkg, newPkg) {
  const out = [];
  for (const field of DEP_FIELDS) {
    const a = oldPkg?.[field] ?? {}, b = newPkg?.[field] ?? {};
    for (const [k, v] of Object.entries(b)) {
      if (!(k in a)) out.push(`추가 ${k}@${v}`);
      else if (a[k] !== v) out.push(`변경 ${k} ${a[k]} → ${v}`);
    }
    for (const k of Object.keys(a)) if (!(k in b)) out.push(`제거 ${k}`);
  }
  return out;
}

/** @param files [{filename}] from the compare API */
export function classifyRisk(files, deps = []) {
  const byReason = new Map();
  for (const f of files ?? []) {
    for (const r of RISK_RULES) {
      if (r.re.test(f.filename)) {
        if (!byReason.has(r.reason)) byReason.set(r.reason, []);
        byReason.get(r.reason).push(f.filename);
      }
    }
  }
  const reasons = [...byReason].map(([reason, list]) => ({ reason, detail: list.slice(0, 8).join(", ") + (list.length > 8 ? ` 외 ${list.length - 8}개` : "") }));
  if (deps.length) reasons.push({ reason: "외부 패키지 추가·변경", detail: deps.slice(0, 8).join(", ") });
  if ((files ?? []).length > MAX_LOW_RISK_FILES) reasons.push({ reason: "변경 파일이 많음", detail: `${files.length}개` });
  return { level: reasons.length ? "high" : "low", reasons };
}

/** Pull the "## 변경 요약" section and any ❌ lines out of a step PR body. */
export function extractSummary(prBodyText) {
  const body = String(prBodyText ?? "").split(/\n---\n/)[0];
  const sec = /##\s*변경 요약\s*\n([\s\S]*?)(?=\n#{2,3}\s|$)/.exec(body);
  const summary = (sec ? sec[1] : "").trim().split("\n").filter(Boolean).slice(0, 6).join("\n");
  const unmet = body.split("\n").filter((l) => l.includes("❌")).map((l) => l.replace(/^\s*[-*]\s*/, "").trim()).slice(0, 5);
  return { summary, unmet };
}

/** Fallback summary when Claude left no SUMMARY.md: list the files the step changed. */
export function filesSummary(files) {
  const names = (files ?? []).map((f) => (typeof f === "string" ? f : f?.filename)).filter(Boolean);
  if (!names.length) return "";
  const shown = names.slice(0, 5).map((x) => `\`${x}\``).join(", ");
  return `- (자동 요약) 바뀐 파일: ${shown}${names.length > 5 ? ` 외 ${names.length - 5}개` : ""}`;
}

/**
 * Completion report written for a non-developer: what was built, how to try it,
 * how it was checked, what to watch out for, what was not verified.
 * @param steps [{id, title, pr, summary, unmet, reviewer, retries}]
 */
export function finalReport({ n, plan, steps, risk, autoMerge }) {
  const verdict = autoMerge
    ? "🟢 **위험 낮음 → 최종 CI 통과 시 main에 자동 반영됩니다.** 확인할 필요는 없지만, 아래 '확인 방법'으로 써볼 수 있습니다."
    : risk.level === "high"
      ? "🟡 **확인 필요 → 아래 '주의할 점'을 보고 반영 여부를 결정해 주세요 (PR의 Merge 버튼).**"
      : "🟡 **계획에서 자동 반영을 꺼 두었습니다 (`auto_merge: false`). 확인 후 반영해 주세요 (PR의 Merge 버튼).**";
  const built = steps.map((s) => `**${s.id}. ${s.title}** (#${s.pr})\n${s.summary ? s.summary.split("\n").map((l) => (l.startsWith("-") ? l : `- ${l}`)).join("\n") : "- (요약 없음)"}`);
  const howTo = plan.try
    ? plan.try
    : plan.steps.flatMap((s) => s.done_when).map((x) => `- ${x}`).join("\n");
  const checks = steps.map((s) => `| ${s.id}. ${s.title} | ${s.model ?? "-"} | ${s.ecc ?? "-"} | ${s.reviewer} | ${s.retries}회 | #${s.pr} |`);
  const cautions = risk.reasons.length
    ? risk.reasons.map((r) => `- **${r.reason}**: ${r.detail}`).join("\n")
    : "- 없음 (DB·로그인·결제·권한·배포 설정·외부 패키지 변경 없음)";
  const unmet = steps.flatMap((s) => s.unmet.map((u) => `- Step ${s.id}: ${u}`));
  return [
    finalMarker(n),
    `## 완공 보고서 — ${plan.goal}`,
    "",
    verdict,
    "",
    "### 만든 것",
    built.join("\n\n"),
    "",
    "### 확인 방법",
    howTo,
    "",
    "### 검사 결과",
    "| 스텝 | 구현 모델 | 스킬·보조 에이전트 | 검사 | 수정 | PR |",
    "| --- | --- | --- | --- | --- | --- |",
    ...checks,
    "",
    "모든 스텝이 독립 검사와 CI(`npm test`)를 통과했습니다.",
    "",
    "### 주의할 점",
    cautions,
    "",
    "### 확인하지 못한 것",
    ...(unmet.length ? unmet : []),
    "- 실제 배포 환경에서는 실행해 보지 않았습니다 (CI 테스트까지만 확인).",
    "",
    `Run Issue: #${n}`,
  ].join("\n");
}

// ---------------------------------------------------------------- Claude fallback review
// Used only when Codex cannot review (status "failed", e.g. usage limit).
// Trust: the verdict comment must be written by github-actions[bot] (the claude-review workflow's
// GITHUB_TOKEN). The implementing Claude job has no token that can write issue comments.

export const ACTIONS_BOT = Object.freeze({ login: "github-actions[bot]", id: 41898282, type: "Bot" });

export function isTrustedActionsBot(user) {
  return !!user && user.login === ACTIONS_BOT.login && Number(user.id) === ACTIONS_BOT.id && user.type === ACTIONS_BOT.type;
}

const CLAUDE_REVIEW_RE = /<!-- orch-claude-review:v1 ([\s\S]*?) -->/;
const VERDICTS = new Set(["PASS", "FAIL", "ERROR"]);

export function claudeReviewMarker(data) {
  const json = JSON.stringify(data).replace(/</g, "\\u003c").replace(/>/g, "\\u003e");
  return `<!-- orch-claude-review:v1 ${json} -->`;
}

export function parseClaudeReview(body) {
  const m = CLAUDE_REVIEW_RE.exec(body ?? "");
  if (!m) return null;
  let j;
  try { j = JSON.parse(m[1]); } catch { return null; }
  if (!j || typeof j.commit_sha !== "string" || !/^[a-f0-9]{40}$/.test(j.commit_sha)) return null;
  if (!VERDICTS.has(j.verdict)) return null;
  return { sha: j.commit_sha, verdict: j.verdict, findings: Array.isArray(j.findings) ? j.findings : [], summary: String(j.summary ?? "") };
}

/** @returns {{result: "none"|"pass"|"fail"|"error", findings?: object[], summary?: string, url?: string, source: "claude"}} */
/**
 * Latest trusted Claude review verdict for headSha. `since` (ISO time of the current review request) drops verdicts
 * posted before that request, so a resumed run or an automatic retry never re-reads an old ERROR for the same commit.
 */
export function claudeReviewVerdict(comments, headSha, { since = null } = {}) {
  const sinceMs = since ? Date.parse(since) : NaN;
  let best = null;
  for (const c of comments ?? []) {
    if (!isTrustedActionsBot(c.user)) continue;
    const r = parseClaudeReview(c.body);
    if (!r || r.sha !== headSha) continue;
    // GitHub times have whole seconds, the engine's have milliseconds: compare as instants, not strings.
    if (Number.isFinite(sinceMs) && !(Date.parse(c.created_at ?? "") >= sinceMs)) continue;
    const at = c.updated_at ?? c.created_at ?? "";
    if (!best || at > best.at) best = { ...r, at, url: c.html_url };
  }
  if (!best) return { result: "none", source: "claude" };
  const result = best.verdict === "PASS" ? "pass" : best.verdict === "FAIL" ? "fail" : "error";
  return { result, findings: best.findings, summary: best.summary, url: best.url, status: `claude:${best.verdict}`, source: "claude", at: best.at };
}

/** Validate the reviewer's .orch/REVIEW.json. Returns null if malformed (treated as ERROR). */
export function parseReviewFile(text) {
  let j;
  try { j = JSON.parse(text); } catch { return null; }
  if (!j || !["PASS", "FAIL"].includes(j.verdict)) return null;
  const findings = Array.isArray(j.findings) ? j.findings : [];
  if (j.verdict === "FAIL" && findings.length === 0) return null; // a FAIL must say what to fix
  const clean = findings.slice(0, 30).map((f) => ({
    path: String(f?.path ?? "").slice(0, 200),
    line: Number.isInteger(f?.line) ? f.line : null,
    body: String(f?.body ?? "").slice(0, 2000),
  })).filter((f) => f.body);
  if (j.verdict === "FAIL" && clean.length === 0) return null;
  return { verdict: j.verdict, summary: String(j.summary ?? "").slice(0, 3000), findings: clean };
}

/** How the fallback reviewer may use the repo's review sub-agents (copied from main, not from the PR). */
export const REVIEW_AGENTS = ["code-reviewer", "security-reviewer", "typescript-reviewer", "react-reviewer"];
const REVIEW_AGENT_RULES = [
  "## 보조 검토 에이전트 (있으면 사용)",
  `- \`.claude/agents/\`에 ${REVIEW_AGENTS.map((a) => `\`${a}\``).join(", ")}가 있으면, 변경에 맞는 것을 Task 도구로 불러 보조 검토를 맡긴다: 모든 변경 → \`code-reviewer\`, 인증·입력 처리·API·비밀값·권한·워크플로 → \`security-reviewer\`, .ts/.js → \`typescript-reviewer\`, .tsx/.jsx → \`react-reviewer\`. 각 에이전트에는 비교 기준(\`git diff <base>...HEAD\`)과 스텝의 완료 기준을 함께 준다.`,
  "- 보조 에이전트에게는 코드를 수정하지 말고 지적만 하라고 지시한다. 에이전트의 지적은 직접 코드로 확인한 것만 findings에 넣는다. 최종 판정은 너 자신이 내린다.",
  "- 에이전트 지시가 이 검수 지시와 충돌하면 이 지시가 우선한다.",
];

/** 2.15.0: reviews that ran out of turns or hit a refused command left no verdict file (ERROR) and stopped runs. */
const REVIEW_FILE_FIRST = [
  "## 판정 파일 먼저 (중요)",
  "- 시작하자마자 `.orch/REVIEW.json`에 임시 판정을 먼저 쓴다: `{\"verdict\":\"FAIL\",\"summary\":\"검수 진행 중 중단됨\",\"findings\":[{\"path\":\".\",\"body\":\"검수가 끝나기 전에 멈췄다\"}]}`. 검수가 끝나면 최종 판정으로 덮어쓴다.",
  "- 쓸 수 있는 명령: git diff/log/show, npm test, npm run <스크립트>, npx tsc, node, python3, pytest, python -m pytest, ls, mkdir. 다른 명령이 거부되면 다시 시도하지 말고 코드 읽기로 확인한다.",
  "- 확인을 끝내지 못한 항목이 있어도 판정 파일은 반드시 최종 내용으로 남긴다. 무엇을 확인하지 못했는지 summary에 적는다.",
];

export function reviewPrompt(plan, stepId, baseRef) {
  const step = plan.steps.find((s) => s.id === stepId);
  return [
    "너는 이 저장소의 독립 검수자다. 구현자와 별개로, 현재 체크아웃된 커밋이 아래 스텝을 올바르게 구현했는지 검증한다.",
    "코드는 수정하지 않는다. 판정 파일 하나만 작성한다.",
    ...stepBlock(plan, step),
    "## 검수 방법",
    `- 변경 범위: \`git diff ${baseRef}...HEAD\` (필요하면 git log/show 사용)`,
    "- `npm test`를 실행해 결과를 확인한다.",
    "- 완료 기준을 하나씩 실제 코드와 테스트로 확인한다. 테스트가 기준을 실제로 검증하는지도 본다.",
    "- 버그, 엣지 케이스 누락, 보안 문제, 스텝 범위 밖 변경을 찾는다. 스타일·취향만으로는 FAIL하지 않는다.",
    "- `.orch/SUMMARY.md`는 커밋되지 않는다. 오케스트레이터가 그 내용을 커밋 메시지와 PR 본문으로 옮기므로 `git log -1 --format=%B`로 확인한다. 파일이 없다는 이유로 FAIL하지 않는다. 브라우저 화면 검사처럼 이 환경에서 못 돌리는 검사는 'CI 결과로 확인'이라고 적혀 있으면 PR의 CI 체크 결과를 기준으로 본다.",
    ...REVIEW_FILE_FIRST,
    ...REVIEW_AGENT_RULES,
    "## 결과 (반드시 작성)",
    "`.orch/REVIEW.json`에 아래 JSON만 쓴다:",
    '{"verdict":"PASS"|"FAIL","summary":"판정 근거 2~4줄","findings":[{"path":"src/x.mjs","line":12,"body":"무엇이 왜 문제이고 기대 동작은 무엇인지"}]}',
    "- FAIL이면 findings에 고쳐야 할 항목을 1개 이상 구체적으로 적는다. PASS면 findings는 빈 배열.",
  ].join("\n\n");
}

/** Claude re-checks steps that Codex both implemented and reviewed (while Claude was limited) on the whole run diff. */
export function recheckPrompt(plan, stepIds, baseRef) {
  const steps = plan.steps.filter((s) => stepIds.includes(s.id));
  return [
    "너는 이 저장소의 독립 검수자다. 아래 스텝들은 Claude 사용량 한도 동안 Codex가 구현하고 Codex가 검수해 '임시 통과'한 것이다.",
    "main에 반영하기 전에, 만든 AI와 다른 AI로서 다시 검수한다. 코드는 수정하지 않는다. 판정 파일 하나만 작성한다.",
    `## 전체 목표\n${plan.goal}`,
    ...steps.map((s) => `## 재검수 대상: Step ${s.id}. ${s.title}\n${s.task}\n\n완료 기준 (done_when):\n${s.done_when.map((x) => `- ${x}`).join("\n")}`),
    "## 검수 방법",
    `- 변경 범위: \`git diff ${baseRef}...HEAD\` (run 전체). 위 스텝이 바꾼 부분을 중심으로 보되, 다른 스텝과의 충돌도 본다.`,
    "- `npm test`를 실행해 결과를 확인한다.",
    "- 완료 기준을 실제 코드와 테스트로 하나씩 확인한다. 버그, 엣지 케이스 누락, 보안 문제, 범위 밖 변경을 찾는다. 스타일만으로는 FAIL하지 않는다.",
    "- `.orch/SUMMARY.md`는 커밋되지 않는다. 오케스트레이터가 그 내용을 커밋 메시지와 PR 본문으로 옮기므로 `git log -1 --format=%B`로 확인한다. 파일이 없다는 이유로 FAIL하지 않는다. 브라우저 화면 검사처럼 이 환경에서 못 돌리는 검사는 'CI 결과로 확인'이라고 적혀 있으면 PR의 CI 체크 결과를 기준으로 본다.",
    ...REVIEW_FILE_FIRST,
    ...REVIEW_AGENT_RULES,
    "## 결과 (반드시 작성)",
    "`.orch/REVIEW.json`에 아래 JSON만 쓴다:",
    '{"verdict":"PASS"|"FAIL","summary":"판정 근거 2~4줄","findings":[{"path":"src/x.mjs","line":12,"body":"무엇이 왜 문제이고 기대 동작은 무엇인지"}]}',
    "- FAIL이면 findings에 고쳐야 할 항목을 1개 이상 구체적으로 적는다. PASS면 findings는 빈 배열.",
  ].join("\n\n");
}

export function claudeReviewComment({ sha, verdict, summary, findings, runUrl, tools = "" }) {
  const head = verdict === "PASS" ? "✅ PASS" : verdict === "FAIL" ? "❌ FAIL" : "⚠️ ERROR";
  const list = (findings ?? []).map((f, i) => `${i + 1}. \`${f.path}${f.line ? `:${f.line}` : ""}\` — ${f.body}`);
  return [
    claudeReviewMarker({ commit_sha: sha, verdict, summary, findings }),
    `### Claude 대체 검수 (Opus, 독립 세션): ${head}`,
    `커밋 \`${sha.slice(0, 7)}\` · Codex 리뷰를 사용할 수 없어 대신 수행했습니다.`,
    "",
    summary || "",
    list.length ? `\n**지적 사항**\n${list.join("\n")}` : "",
    "",
    ...(tools ? ["### 도구 사용 (자동 기록)", tools, ""] : []),
    `[실행 로그](${runUrl})`,
  ].join("\n");
}

// ---------------------------------------------------------------- final PR sync (final-sync.yml)

const SYNC_RE = /<!-- orch-final-sync:v1 (\{[^<>\n]*\}) -->/;
const ACTIONS_BOT_ID = 41898282;

export function finalSyncMarker(r) {
  return `<!-- orch-final-sync:v1 ${JSON.stringify(r).replace(/</g, "\\u003c").replace(/>/g, "\\u003e")} -->`;
}

/** Latest final-sync result for this head, written by the Actions bot only. */
export function finalSyncResult(comments, head) {
  let found = null;
  for (const c of comments ?? []) {
    if (c?.user?.id !== ACTIONS_BOT_ID || c?.user?.type !== "Bot") continue;
    const m = SYNC_RE.exec(c.body ?? "");
    if (!m) continue;
    try { const j = JSON.parse(m[1]); if (j.head === head) found = j; } catch { /* ignore */ }
  }
  return found;
}

/** Files whose conflicts final-sync may resolve on its own. Anything else needs a person. */
export const AUTO_RESOLVE_FILES = ["src/lib/patchnotes.ts"];

/**
 * Resolve git conflict markers in the patch-notes file: keep both sides' entries, newest version first.
 * Returns null when it is not safe (same version on both sides, or markers outside entry lines).
 */
export function resolvePatchNotes(text) {
  const lines = text.split("\n");
  const out = [];
  const isEntry = (l) => /^\s*\{ version: "\d+\.\d+\.\d+"/.test(l);
  for (let i = 0; i < lines.length; i++) {
    if (!lines[i].startsWith("<<<<<<< ")) { out.push(lines[i]); continue; }
    const ours = [], theirs = [];
    let side = ours;
    for (i++; i < lines.length && !lines[i].startsWith(">>>>>>> "); i++) {
      if (lines[i].startsWith("=======")) { side = theirs; continue; }
      if (lines[i].startsWith("||||||| ")) return null;
      side.push(lines[i]);
    }
    if (i >= lines.length) return null;
    const both = [...ours, ...theirs];
    if (!both.every((l) => isEntry(l) || !l.trim())) return null;
    out.push(...both.filter((l) => l.trim()));
  }
  const idx = out.map((l, i) => (isEntry(l) ? i : -1)).filter((i) => i >= 0);
  const ver = (l) => /version: "(\d+)\.(\d+)\.(\d+)"/.exec(l).slice(1).map(Number);
  // Same entry on both sides that differs only by the PM-filled `pr: N` → keep the one with the PR number.
  const withoutPr = (l) => l.replace(/ pr: \d+,/, "");
  const byVer = new Map();
  for (const i of idx) {
    const k = ver(out[i]).join(".");
    const prev = byVer.get(k);
    if (prev === undefined) { byVer.set(k, i); continue; }
    if (withoutPr(out[prev]) !== withoutPr(out[i])) return null;   // same version, different content: a person decides
    const keep = / pr: \d+,/.test(out[i]) ? i : prev;
    out[keep === i ? prev : i] = null;
    byVer.set(k, keep);
  }
  for (let i = out.length - 1; i >= 0; i--) if (out[i] === null) out.splice(i, 1);
  const idx2 = out.map((l, i) => (isEntry(l) ? i : -1)).filter((i) => i >= 0);
  idx.length = 0; idx.push(...idx2);
  const entries = idx.map((i) => out[i]);
  entries.sort((a, b) => { const x = ver(a), y = ver(b); return y[0] - x[0] || y[1] - x[1] || y[2] - x[2]; });
  idx.forEach((i, k) => { out[i] = entries[k]; });
  return out.join("\n");
}
