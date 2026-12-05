// PM PR 자동 반영: PM(대화 세션의 Claude)이 올린 PR 중 라벨 `orch:pm`이 붙은 것을, CI 통과 + Codex 검수 지적 없음이 확인되면
// 엔진이 소유자 토큰(BOT_PAT)으로 squash 반영한다. 대화 세션은 반영 권한이 막혀 있을 수 있어서(2026-12-05) 엔진이 대신한다.
// 사람이 반영하는 예외(PM_HANDOFF '반영 권한'): 실전 매매·주문 코드, 운영 DB 적용(마이그레이션) → 이 스크립트는 건너뛰고 이유를 남긴다.
// Codex를 못 쓰면(한도·오류·OFF) Claude(Opus)가 같은 엔진 규칙으로 대체 검수한다(pm-merge.yml review 잡, 커밋당 한 번 요청).
// Codex가 지적을 남기면 Claude(Opus)가 지적마다 실제 문제인지 재판정한다: 모두 오탐(PASS)이면 반영, 하나라도 맞으면(FAIL) 대기.
//   node scripts/orch/pm-merge.mjs [run]            (env: GITHUB_REPOSITORY, BOT_PAT, READ_TOKEN, ORCH_CODEX, ORCH_OPUS)
//   node scripts/orch/pm-merge.mjs review-prepare   (env: PR, SHA) → $GITHUB_OUTPUT prompt
//   node scripts/orch/pm-merge.mjs review-publish   (env: PR, SHA, RUN_URL) → 판정 댓글(github-actions[bot])
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import * as C from "./core.mjs";
import { client } from "./github.mjs";

export const PM_LABEL = "orch:pm";
/** 엔진 자신이 만드는 체크(판정에서 뺌). main.mjs SELF_CHECKS와 같다. */
const SELF_CHECKS = ["advance", "work", "publish", "pm-merge"];
/** 사람이 반영해야 하는 변경: 운영 DB 마이그레이션, 증권사 주문·매매 실행 코드. */
export const HUMAN_ONLY_RE = /(^|\/)(db\/migrations|supabase\/migrations)\/|(^|\/)(kis|orders?|trading|broker)[^/]*\.(py|ts|tsx|mjs|js)$|(^|\/)quant\/(trade|order|kis)\//i;
const MARK = "<!-- orch-pm-merge:v1 -->";
const REQ_RE = /<!-- orch-pm-review-req:v1 ([a-f0-9]{40}) -->/;
const CODEX_REQ_RE = /<!-- orch-pm-codex-req:v1 ([a-f0-9]{40}) -->/;
/** Codex는 PR을 열 때만 스스로 검수한다 → 새 커밋은 '@codex review'로 부르고, 이만큼 답이 없으면 Claude 대체 검수. */
export const CODEX_WAIT_MS = 30 * 60_000;
const reqTimes = (comments, re, sha) => (comments ?? []).filter((c) => re.exec(c.body ?? "")?.[1] === sha).map((c) => Date.parse(c.created_at ?? "")).filter(Number.isFinite);

/**
 * @returns {{action: "merge"|"wait"|"skip", reason: string}}
 */
export const REVIEW_RETRY_MS = 90 * 60_000;

export function decidePmMerge({ pr, owner, labels, files, checks, comments, codexOn = true, opusOn = true, nowMs = Date.now() }) {
  if (!labels.includes(PM_LABEL)) return { action: "skip", reason: "orch:pm 라벨 없음" };
  if (pr.state !== "open" || pr.merged) return { action: "skip", reason: "열린 PR 아님" };
  if (pr.draft) return { action: "skip", reason: "초안" };
  if (pr.user?.login !== owner) return { action: "skip", reason: "소유자가 올린 PR만" };
  if (pr.head?.repo?.full_name !== pr.base?.repo?.full_name) return { action: "skip", reason: "다른 저장소(fork)에서 온 PR" };
  if (pr.base?.ref !== "main") return { action: "skip", reason: "main 대상이 아님" };
  const human = (files ?? []).filter((f) => HUMAN_ONLY_RE.test(f));
  if (human.length) return { action: "skip", reason: `사람 반영 대상(운영 DB·주문 코드): ${human.slice(0, 5).join(", ")}` };
  if (pr.mergeable === false) return { action: "wait", reason: "main과 충돌 — PM이 풀어야 함" };
  const ci = C.ciVerdict(checks, SELF_CHECKS);
  if (ci.result === "none") return { action: "wait", reason: "CI 기록 없음" };
  if (ci.result === "pending") return { action: "wait", reason: "CI 대기" };
  if (ci.result === "failure") return { action: "wait", reason: `CI 실패: ${ci.failed.map((f) => f.name).join(", ")}` };
  let cx = codexOn ? C.codexVerdict(comments, pr.head.sha) : { result: "error", status: "off" };
  if (cx.result === "none") {
    const asked = reqTimes(comments, CODEX_REQ_RE, pr.head.sha);
    if (!asked.length) return { action: "ask-codex", reason: "이 커밋에 Codex 검수 없음 → @codex review 요청" };
    if (nowMs - Math.max(...asked) < CODEX_WAIT_MS) return { action: "wait", reason: "Codex 검수 대기" };
    cx = { result: "error", status: "no_response" };   // 30분 무응답 → Claude 대체 검수
  }
  if (cx.result === "pass") return { action: "merge", reason: "CI 통과 + Codex 지적 없음" };
  if (cx.result === "fail") {
    // Codex 지적 → Claude(Opus) 재판정. 지적보다 뒤에 나온 판정만 믿는다(지적을 보고 내린 판정).
    const cl = C.claudeReviewVerdict(comments, pr.head.sha);
    const after = cl.result !== "none" && (cl.at ?? "") > (cx.at ?? "");
    if (after && cl.result === "pass") return { action: "merge", reason: "CI 통과 + Codex 지적을 Claude(Opus)가 재판정: 오탐" };
    if (after && cl.result === "fail") return { action: "wait", reason: "Codex 지적 유효(Claude 재판정) — 수정 필요" };
    if (after) return { action: "wait", reason: "Claude 재판정 실패 — PM 확인 필요" };
    if (!opusOn) return { action: "wait", reason: "Codex 지적 미해결, Opus OFF" };
    return requestReview(comments, pr, nowMs, Date.parse(cx.at ?? "") || 0, "Codex 지적 → Claude 재판정 요청");
  }
  if (cx.result !== "error") return { action: "wait", reason: "Codex 검수 대기" };
  // Codex 불가(한도·오류·OFF) → Claude(Opus) 대체 검수
  const cl = C.claudeReviewVerdict(comments, pr.head.sha);
  if (cl.result === "pass") return { action: "merge", reason: `CI 통과 + Claude(Opus) 대체 검수 PASS (Codex ${cx.status})` };
  if (cl.result === "fail") return { action: "wait", reason: "Claude 대체 검수 지적 미해결" };
  if (cl.result === "error") return { action: "wait", reason: "Claude 대체 검수 실패 — PM 확인 필요" };
  if (!opusOn) return { action: "wait", reason: `Codex 검수 불가(${cx.status}), Opus OFF` };
  return requestReview(comments, pr, nowMs, 0, `Codex 검수 불가(${cx.status}) → Claude 대체 검수 요청`);
}

/** 이 커밋에 sinceMs 뒤 요청이 있으면 대기, 90분이 지나도 판정이 없으면(실행 실패·취소) 다시 요청한다. */
function requestReview(comments, pr, nowMs, sinceMs, reason) {
  const asked = reqTimes(comments, REQ_RE, pr.head.sha).filter((t) => t >= sinceMs);
  if (asked.length && nowMs - Math.max(...asked) < REVIEW_RETRY_MS) return { action: "wait", reason: "Claude 검수 진행 중" };
  return { action: "review", reason: `${reason}${asked.length ? " (다시)" : ""}` };
}

/** Read-only review of a PM PR (no plan): the diff against main. Same verdict file as the engine's claude-review. */
export function pmReviewPrompt(pr, codexFindings = []) {
  return [
    "너는 이 저장소의 독립 검수자다. PM이 올린 PR을 반영해도 되는지 검증한다. 코드는 수정하지 않고 판정 파일 하나만 쓴다.",
    `## PR\n#${pr.number} ${pr.title}\n\n${String(pr.body ?? "").slice(0, 4000)}`,
    ...(codexFindings.length ? [[
      "## Codex 지적 (재판정 대상)",
      ...codexFindings.slice(0, 15).map((f, i) => `${i + 1}. \`${f.path}${f.line ? `:${f.line}` : ""}\` — ${String(f.body).slice(0, 1500)}`),
      "- 지적마다 실제 코드·커밋 메시지·CI 결과·저장소 규칙으로 맞는지 직접 확인한다(예: 'CI가 실패한다'는 지적은 이 커밋의 실제 체크 결과로 확인).",
      "- 하나라도 실제 문제이면 FAIL, 그 지적을 findings에 넣는다. 모든 지적이 근거로 확인된 오탐일 때만 PASS하고, summary에 지적별 판정 근거를 쓴다. 확인할 수 없으면 FAIL.",
    ].join("\n")] : []),
    "## 할 일",
    "- `git diff origin/main...HEAD`와 `git log origin/main..HEAD`로 바뀐 내용을 모두 읽는다.",
    "- 버그·회귀·보안(비밀값·권한·외부 입력)·테스트 누락·문서와 코드 불일치를 찾는다. 이 저장소의 `CLAUDE.md` 규칙(보호 경로, 실데이터 금지 등)을 기준으로 본다.",
    "- 필요하면 `npm test`·`node`로 확인한다. 추측으로 FAIL하지 않는다.",
    "## 결과 (반드시 작성)",
    "`.orch/REVIEW.json`에 아래 JSON만 쓴다:",
    '{"verdict":"PASS"|"FAIL","summary":"판정 근거 2~4줄","findings":[{"path":"src/x.mjs","line":12,"body":"무엇이 왜 문제이고 기대 동작은 무엇인지"}]}',
    "- FAIL이면 findings에 고쳐야 할 항목을 1개 이상 구체적으로 적는다. PASS면 findings는 빈 배열.",
  ].join("\n\n");
}

function setOutput(key, value) {
  const v = String(value ?? "");
  if (!process.env.GITHUB_OUTPUT) return console.log(`[pm-merge] ${key}=${v.slice(0, 200)}`);
  const delim = `PMM_${Math.random().toString(36).slice(2)}`;
  fs.appendFileSync(process.env.GITHUB_OUTPUT, `${key}<<${delim}\n${v}\n${delim}\n`);
}

async function reviewPrepare() {
  const env = process.env;
  const ro = client(env.READ_TOKEN, env.GITHUB_REPOSITORY);
  const pr = await ro.get(`/pulls/${env.PR}`);
  if (pr.state !== "open" || pr.head.sha !== env.SHA) { setOutput("skip", "true"); return; }
  setOutput("skip", "false");
  // Codex가 이 커밋에 남긴 지적(인라인 리뷰 댓글)을 재판정 대상으로 넘긴다.
  const codex = (await ro.all(`/pulls/${env.PR}/comments`))
    .filter((c) => C.isTrustedCodex(c.user) && !c.in_reply_to_id && (c.commit_id === env.SHA || c.original_commit_id === env.SHA))
    .map((c) => ({ path: c.path, line: c.line ?? c.original_line ?? null, body: c.body ?? "" }));
  setOutput("prompt", pmReviewPrompt(pr, codex));
}

async function reviewPublish() {
  const env = process.env;
  let r = null;
  try { r = C.parseReviewFile(fs.readFileSync(".orch/REVIEW.json", "utf8")); } catch { /* none */ }
  const verdict = r?.verdict ?? "ERROR";
  const body = C.claudeReviewComment({ sha: env.SHA, verdict, summary: r?.summary ?? "검수 결과 파일이 없거나 형식이 맞지 않습니다.", findings: r?.findings ?? [], runUrl: env.RUN_URL });
  await client(env.READ_TOKEN, env.GITHUB_REPOSITORY).post(`/issues/${env.PR}/comments`, { body });
  console.log(`[pm-merge] review #${env.PR} ${env.SHA.slice(0, 7)}: ${verdict}`);
}

async function run() {
  const env = process.env;
  const repo = env.GITHUB_REPOSITORY;
  const owner = repo.split("/")[0];
  const ro = client(env.READ_TOKEN || env.BOT_PAT, repo);   // 워크플로 토큰: 읽기 + review 잡 디스패치(actions: write)
  const rw = env.BOT_PAT ? client(env.BOT_PAT, repo) : null;
  const sw = C.readSwitches(env);
  const paused = C.gateReason(sw);
  const prs = (await ro.all(`/pulls?state=open&base=main`)).filter((p) => (p.labels ?? []).some((l) => l.name === PM_LABEL));
  for (const lite of prs) {
    const pr = await ro.get(`/pulls/${lite.number}`);
    const files = (await ro.all(`/pulls/${pr.number}/files`)).map((f) => f.filename);
    const checks = await ro.all(`/commits/${pr.head.sha}/check-runs`);
    const comments = await ro.all(`/issues/${pr.number}/comments`);
    const d = decidePmMerge({ pr, owner, labels: (pr.labels ?? []).map((l) => l.name), files, checks, comments, codexOn: sw.codex, opusOn: sw.opus });
    console.log(`[pm-merge] #${pr.number} ${d.action}: ${d.reason}`);
    if (d.action === "review" && rw && !paused) {
      // review 잡을 먼저 부르고(워크플로 토큰 — BOT_PAT에는 Actions 권한이 없음), 성공했을 때만 요청 표시를 남긴다.
      try {
        await ro.post(`/actions/workflows/pm-merge.yml/dispatches`, { ref: "main", inputs: { review_pr: String(pr.number), sha: pr.head.sha } });
      } catch (e) {
        console.log(`[pm-merge] #${pr.number} review dispatch failed: ${e.status ?? e.message}`);
        continue;
      }
      await rw.post(`/issues/${pr.number}/comments`, { body: `<!-- orch-pm-review-req:v1 ${pr.head.sha} -->\n${C.LOG_MARK}\n🔁 ${d.reason} (커밋 \`${pr.head.sha.slice(0, 7)}\`).` });
      continue;
    }
    if (d.action === "ask-codex" && rw && !paused) {
      // 소유자 토큰으로 불러야 Codex가 응한다. 표시(커밋 sha)로 커밋당 한 번만.
      await rw.post(`/issues/${pr.number}/comments`, { body: `@codex review\n\n<!-- orch-pm-codex-req:v1 ${pr.head.sha} -->` });
      continue;
    }
    if (d.action === "skip" && d.reason.startsWith("사람 반영") && rw && !comments.some((c) => (c.body ?? "").includes(MARK))) {
      await rw.post(`/issues/${pr.number}/comments`, { body: `${MARK}\n${C.LOG_MARK}\n⏸️ PM PR 자동 반영 제외 — ${d.reason}. 확인 후 직접 반영해 주세요.` });
    }
    if (d.action !== "merge" || !rw) continue;
    try {
      await rw.put(`/pulls/${pr.number}/merge`, { merge_method: "squash", sha: pr.head.sha, commit_title: `${pr.title} (#${pr.number})` });
      await rw.post(`/issues/${pr.number}/comments`, { body: `${C.LOG_MARK}\n🏁 PM PR 자동 반영 (${d.reason}).` });
    } catch (e) {
      console.log(`[pm-merge] #${pr.number} merge failed: ${e.status ?? e.message}`);
    }
  }
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const cmd = { run, "review-prepare": reviewPrepare, "review-publish": reviewPublish }[process.argv[2] ?? "run"];
  if (!cmd) { console.error("usage: pm-merge.mjs [run|review-prepare|review-publish]"); process.exit(2); }
  cmd().catch((e) => { console.error(e); process.exit(1); });
}
