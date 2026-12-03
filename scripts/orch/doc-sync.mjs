#!/usr/bin/env node
// 구조 변경 ↔ 문서 정합성 검사 (결정적, AI 호출 없음). 규칙: 저장소의 docs/impact-map.json.
//   node scripts/orch/doc-sync.mjs [base-ref]   (CI test 잡에서 실행, 기본 base: origin/main)
// 1) 영향 규칙: 바뀐 파일이 규칙의 when 경로에 걸리면, 같은 변경(base...HEAD)에서 must 파일 중 하나 이상도 바뀌어야 한다.
//    - main으로 가는 PR·main push(= 최종 반영)에서는 실패, 스텝 PR(orch/run-* 대상)에서는 경고만(문서는 뒤 스텝에 넣어도 됨).
//    - 정말 문서 영향이 없으면 커밋 메시지에 `Docs-Impact: none - <이유>` 줄을 남긴다(검수가 이유를 본다).
// 2) 환경변수 명세: 워크플로의 secrets.X·vars.X, 코드의 process.env.X·os.environ["X"]·os.getenv("X") 이름이
//    envDoc 파일의 설정표(첫 칸 `이름`)에 모두 있어야 한다. 값은 읽지도 출력하지도 않는다. 항상 실패 처리.
// 이 파일은 scripts/orch/ 에 있어 구현 AI가 바꿀 수 없고, 모든 프로젝트에 같은 내용으로 설치된다.
import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { pathToFileURL } from "node:url";

/** 아주 작은 glob: ** = 아무 경로, * = / 제외 아무 글자. */
export function globRe(g) {
  let s = "";
  for (let i = 0; i < g.length; i++) {
    const c = g[i];
    if (c === "*" && g[i + 1] === "*") { s += ".*"; i++; if (g[i + 1] === "/") i++; }
    else if (c === "*") s += "[^/]*";
    else s += c.replace(/[.+?^${}()|[\]\\]/g, "\\$&");
  }
  return new RegExp(`^${s}$`);
}
const matchAny = (f, globs) => globs.some((g) => globRe(g).test(f));

export const WAIVER_RE = /^Docs-Impact:\s*none\s*-\s*\S/im;
/**
 * 면제 범위: `Docs-Impact: none - 이유`는 그 줄을 단 커밋이 바꾼 파일에만 적용한다.
 * 같은 파일을 면제 없는 커밋도 바꿨으면 면제되지 않는다.
 * @param {{msg: string, files: string[]}[]} commits
 * @returns {Set<string>} 면제된 파일
 */
export function waivedFiles(commits) {
  const waived = new Set(), plain = new Set();
  for (const c of commits) for (const f of c.files) (WAIVER_RE.test(c.msg) ? waived : plain).add(f);
  for (const f of plain) waived.delete(f);
  return waived;
}

/** 영향 규칙 판정 → [{rule, hit:[파일], why}] (위반만). */
export function impactViolations(changed, rules) {
  const out = [];
  for (const r of rules ?? []) {
    const hit = changed.filter((f) => matchAny(f, r.when) && !matchAny(f, r.except ?? []));
    if (!hit.length) continue;
    if (changed.some((f) => matchAny(f, r.must))) continue;
    out.push({ rule: r.id, hit, must: r.must, why: r.why });
  }
  return out;
}

export const ENV_IGNORE = new Set(["GITHUB_TOKEN", "GITHUB_OUTPUT", "GITHUB_STEP_SUMMARY", "GITHUB_REPOSITORY", "GITHUB_ENV", "GITHUB_SHA", "GITHUB_REF", "GITHUB_BASE_REF", "GITHUB_HEAD_REF", "GITHUB_EVENT_PATH", "GITHUB_WORKSPACE", "GITHUB_RUN_ID", "GITHUB_ACTIONS", "NODE_ENV", "CI", "PATH", "HOME", "TZ", "PORT", "NEXT_RUNTIME", "VERCEL", "VERCEL_ENV", "VERCEL_URL", "PWD", "TMPDIR", "RUNNER_TEMP"]);

/** 텍스트에서 소비하는 환경변수 이름. kind: "workflow" | "code". */
export function envNames(text, kind) {
  const s = new Set();
  const res = kind === "workflow"
    ? [/\$\{\{\s*(?:secrets|vars)\.([A-Z][A-Z0-9_]*)\s*\}\}/g, /\b(?:secrets|vars)\.([A-Z][A-Z0-9_]*)\b/g]
    : [/process\.env\.([A-Z][A-Z0-9_]*)/g, /\benv\??\.([A-Z][A-Z0-9_]{2,})\b/g, /process\.env\[\s*["']([A-Z][A-Z0-9_]*)["']\s*\]/g, /os\.environ(?:\.get)?[\[(]\s*["']([A-Z][A-Z0-9_]*)["']/g, /os\.getenv\(\s*["']([A-Z][A-Z0-9_]*)["']/g];
  for (const re of res) for (const m of text.matchAll(re)) s.add(m[1]);
  return [...s].filter((n) => !ENV_IGNORE.has(n) && !n.startsWith("GITHUB_") && !n.startsWith("RUNNER_") && !n.startsWith("SCREENS_") && !n.startsWith("NEXT_PHASE"));
}

/** 설정표 첫 칸(`이름`으로 시작하는 칸)의 `이름` 들 — 한 칸에 `A`·`B`처럼 여럿 있어도 모두. */
export function documentedEnv(md) {
  const out = new Set();
  for (const m of md.matchAll(/^\|\s*(`[A-Z][A-Z0-9_]*`[^|]*)\|/gm)) for (const n of m[1].matchAll(/`([A-Z][A-Z0-9_]*)`/g)) out.add(n[1]);
  return out;
}

function walk(root, rel, out) {
  const d = path.join(root, rel);
  if (!fs.existsSync(d)) return out;
  for (const e of fs.readdirSync(d, { withFileTypes: true })) {
    if (["node_modules", ".git", ".next", ".test-build", "__pycache__", ".venv"].includes(e.name)) continue;
    const r = path.join(rel, e.name);
    if (e.isDirectory()) walk(root, r, out);
    else out.push(r.split(path.sep).join("/"));
  }
  return out;
}

/** 저장소 전체에서 소비 이름 → 처음 본 파일. */
export function consumedEnv(root, cfg) {
  const found = new Map();
  for (const f of walk(root, ".github/workflows", [])) {
    if (!/\.ya?ml$/.test(f)) continue;
    for (const n of envNames(fs.readFileSync(path.join(root, f), "utf8"), "workflow")) if (!found.has(n)) found.set(n, f);
  }
  for (const dir of cfg.codeDirs ?? []) {
    for (const f of walk(root, dir, [])) {
      if (!/\.(m?[jt]sx?|py)$/.test(f) || /\.test\.|(^|\/)tests?\//.test(f)) continue;
      for (const n of envNames(fs.readFileSync(path.join(root, f), "utf8"), "code")) if (!found.has(n)) found.set(n, f);
    }
  }
  return found;
}

export function envViolations(root, cfg) {
  const doc = path.join(root, cfg.envDoc);
  if (!fs.existsSync(doc)) return { missing: [[`(envDoc ${cfg.envDoc} 없음)`, ""]], unused: [] };
  const documented = documentedEnv(fs.readFileSync(doc, "utf8"));
  const used = consumedEnv(root, cfg);
  const allow = new Set(cfg.envIgnore ?? []);
  const missing = [...used].filter(([n]) => !documented.has(n) && !allow.has(n));
  const unused = [...documented].filter((n) => !used.has(n) && !(cfg.envExternal ?? []).includes(n));
  return { missing, unused };
}

const git = (args) => execFileSync("git", args, { encoding: "utf8", stdio: ["ignore", "pipe", "pipe"] }).trim();

function main() {
  const root = process.cwd();
  const cfgPath = path.join(root, "docs/impact-map.json");
  if (!fs.existsSync(cfgPath)) { console.error("❌ docs/impact-map.json 없음 — docs/NEW_PROJECT.md 1장"); process.exit(1); }
  const cfg = JSON.parse(fs.readFileSync(cfgPath, "utf8"));
  let failed = false;

  // 1) 영향 규칙
  const baseRef = process.argv[2] || "origin/main";
  const target = process.env.GITHUB_BASE_REF || (process.env.GITHUB_REF === "refs/heads/main" ? "main" : "");
  const strict = target === "main" || target === "";
  let changed = [], commits = [];
  try {
    let base;
    try { base = git(["merge-base", baseRef, "HEAD"]); } catch { base = git(["rev-parse", "HEAD~1"]); }
    if (base === git(["rev-parse", "HEAD"])) base = git(["rev-parse", "HEAD~1"]);
    changed = git(["diff", "--name-only", `${base}...HEAD`]).split("\n").filter(Boolean);
    // 병합 커밋(PR CI가 검사하는 GitHub 검사용 merge 포함)은 면제 판단에서 뺀다 — 면제는 실제 작성 커밋에만.
    // 병합에서만 바뀐 파일은 어느 커밋에도 면제되지 않으므로 그대로 검사된다.
    for (const h of git(["rev-list", "--no-merges", `${base}..HEAD`]).split("\n").filter(Boolean)) {
      commits.push({ msg: git(["log", "-1", "--format=%B", h]), files: git(["show", "--name-only", "--format=", h]).split("\n").filter(Boolean) });
    }
  } catch (e) {
    // CI에서 비교 기준이 없으면 검사를 못 한 것이므로 통과시키지 않는다(checkout fetch-depth: 0 필요).
    const msg = `비교 기준(${baseRef})을 못 찾음 — ci.yml checkout에 fetch-depth: 0 필요 (${String(e.message).split("\n")[0]})`;
    if (process.env.GITHUB_ACTIONS && strict) { failed = true; console.log(`❌ ${msg}`); } else console.log(`⚠️ ${msg}, 영향 규칙 건너뜀`);
  }
  const waived = waivedFiles(commits);
  if (waived.size) console.log(`ℹ️ Docs-Impact: none 선언 커밋의 파일 ${waived.size}개는 영향 규칙에서 뺌 (검수가 이유를 확인)`);
  const v = impactViolations(changed.filter((f) => !waived.has(f)), cfg.rules);
  for (const x of v) {
    const msg = `${x.rule}: ${x.hit.slice(0, 5).join(", ")} 변경 → ${x.must.join(" / ")} 중 하나도 함께 갱신해야 함 (${x.why})`;
    if (strict) { failed = true; console.log(`❌ ${msg}`); } else console.log(`⚠️ ${msg} — 스텝 PR이라 경고만, 최종 반영 전까지 갱신`);
  }
  if (!v.length) console.log(`✅ 영향 규칙 ${cfg.rules?.length ?? 0}개: 바뀐 파일 ${changed.length}개, 누락 없음`);

  // 2) 환경변수 명세
  const ev = envViolations(root, cfg);
  for (const [n, f] of ev.missing) { failed = true; console.log(`❌ 환경변수 ${n}(${f})가 ${cfg.envDoc} 설정표에 없음`); }
  if (!ev.missing.length) console.log(`✅ 환경변수: 쓰는 이름 모두 ${cfg.envDoc}에 있음`);
  if (ev.unused.length) console.log(`ℹ️ 설정표에만 있는 이름(외부 서비스용이면 envExternal에 추가): ${ev.unused.join(", ")}`);
  process.exit(failed ? 1 : 0);
}

if (import.meta.url === pathToFileURL(process.argv[1] ?? "").href) main();
