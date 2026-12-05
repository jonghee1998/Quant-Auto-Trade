// PM PR 자동 반영: PM(대화 세션의 Claude)이 올린 PR 중 라벨 `orch:pm`이 붙은 것을, CI 통과 + Codex 검수 지적 없음이 확인되면
// 엔진이 소유자 토큰(BOT_PAT)으로 squash 반영한다. 대화 세션은 반영 권한이 막혀 있을 수 있어서(2026-12-05) 엔진이 대신한다.
// 사람이 반영하는 예외(PM_HANDOFF '반영 권한'): 실전 매매·주문 코드, 운영 DB 적용(마이그레이션) → 이 스크립트는 건너뛰고 이유를 남긴다.
//   node scripts/orch/pm-merge.mjs   (env: GITHUB_REPOSITORY, BOT_PAT, READ_TOKEN, ORCH_CODEX)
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

/**
 * @returns {{action: "merge"|"wait"|"skip", reason: string}}
 */
export function decidePmMerge({ pr, owner, labels, files, checks, comments, codexOn = true }) {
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
  if (!codexOn) return { action: "merge", reason: "CI 통과 (Codex OFF)" };
  const cx = C.codexVerdict(comments, pr.head.sha);
  if (cx.result === "pass") return { action: "merge", reason: "CI 통과 + Codex 지적 없음" };
  if (cx.result === "fail") return { action: "wait", reason: "Codex 지적 미해결" };
  if (cx.result === "error") return { action: "wait", reason: `Codex 검수 불가(${cx.status})` };
  return { action: "wait", reason: "Codex 검수 대기" };
}

async function run() {
  const env = process.env;
  const repo = env.GITHUB_REPOSITORY;
  const owner = repo.split("/")[0];
  const ro = client(env.READ_TOKEN || env.BOT_PAT, repo);
  const rw = env.BOT_PAT ? client(env.BOT_PAT, repo) : null;
  const sw = C.readSwitches(env);
  const prs = (await ro.all(`/pulls?state=open&base=main`)).filter((p) => (p.labels ?? []).some((l) => l.name === PM_LABEL));
  for (const lite of prs) {
    const pr = await ro.get(`/pulls/${lite.number}`);
    const files = (await ro.all(`/pulls/${pr.number}/files`)).map((f) => f.filename);
    const checks = await ro.all(`/commits/${pr.head.sha}/check-runs`);
    const comments = await ro.all(`/issues/${pr.number}/comments`);
    const d = decidePmMerge({ pr, owner, labels: (pr.labels ?? []).map((l) => l.name), files, checks, comments, codexOn: sw.codex });
    console.log(`[pm-merge] #${pr.number} ${d.action}: ${d.reason}`);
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
  run().catch((e) => { console.error(e); process.exit(1); });
}
