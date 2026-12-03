import { test } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { globRe, impactViolations, envNames, documentedEnv, envViolations } from "./doc-sync.mjs";

test("globRe: ** 와 * 구분", () => {
  assert.ok(globRe("scripts/orch/**").test("scripts/orch/core.mjs"));
  assert.ok(globRe("supabase/**").test("supabase/migrations/1.sql"));
  assert.ok(globRe(".github/workflows/*.yml").test(".github/workflows/ci.yml"));
  assert.ok(!globRe(".github/workflows/*.yml").test(".github/workflows/x/ci.yml"));
  assert.ok(globRe("package.json").test("package.json"));
  assert.ok(!globRe("package.json").test("app/package.json"));
});

const RULES = [
  { id: "engine", when: ["scripts/orch/**"], except: ["scripts/orch/*.test.mjs"], must: ["docs/ORCH_MANUAL.md", "docs/NEW_PROJECT.md"], why: "엔진" },
  { id: "db", when: ["db/**"], must: ["docs/architecture.json"], why: "DB" },
];

test("영향 규칙: 문서가 같이 바뀌면 통과, 빠지면 위반", () => {
  assert.deepEqual(impactViolations(["scripts/orch/core.mjs", "docs/ORCH_MANUAL.md"], RULES), []);
  const v = impactViolations(["scripts/orch/core.mjs", "db/1.sql", "docs/architecture.json"], RULES);
  assert.equal(v.length, 1);
  assert.equal(v[0].rule, "engine");
  assert.deepEqual(impactViolations(["scripts/orch/core.test.mjs"], RULES), [], "예외 경로");
  assert.deepEqual(impactViolations(["README.md"], RULES), []);
  assert.deepEqual(impactViolations([], undefined), []);
});

test("envNames: 워크플로·코드에서 이름만 뽑고 GitHub 기본값은 뺌", () => {
  const wf = "env:\n  A: ${{ secrets.CLAUDE_CODE_OAUTH_TOKEN }}\n  B: ${{ vars.ORCH_AUTO }}\n  C: ${{ secrets.GITHUB_TOKEN }}\nif: vars.LAB_AUTO == 'on'";
  assert.deepEqual(envNames(wf, "workflow").sort(), ["CLAUDE_CODE_OAUTH_TOKEN", "LAB_AUTO", "ORCH_AUTO"]);
  const code = `const a = process.env.ORCH_REPOS; process.env["X_KEY"]; os.environ["DATABASE_URL"]; os.environ.get("FRED_KEY"); os.getenv("TIINGO") ; process.env.NODE_ENV; env.ORCH_SELF_REPO; env?.CRON_SECRET`;
  assert.deepEqual(envNames(code, "code").sort(), ["CRON_SECRET", "DATABASE_URL", "FRED_KEY", "ORCH_REPOS", "ORCH_SELF_REPO", "TIINGO", "X_KEY"]);
});

test("documentedEnv: 표 첫 칸의 `이름`만", () => {
  assert.deepEqual([...documentedEnv("| `A_B` | Secret |\n| 설명 `C` |\n|`D`|x `E` |\n| `F`·`G_H` | Variable |")].sort(), ["A_B", "D", "F", "G_H"]);
});

test("envViolations: 설정표에 없는 소비 이름은 누락, 표에만 있는 이름은 참고", () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "docsync-"));
  fs.mkdirSync(path.join(root, ".github/workflows"), { recursive: true });
  fs.mkdirSync(path.join(root, "lib"), { recursive: true });
  fs.mkdirSync(path.join(root, "docs"), { recursive: true });
  fs.writeFileSync(path.join(root, ".github/workflows/a.yml"), "x: ${{ secrets.BOT_PAT }}\ny: ${{ vars.ORCH_PAUSED }}\n");
  fs.writeFileSync(path.join(root, "lib/a.ts"), "process.env.APP_KEY");
  fs.writeFileSync(path.join(root, "lib/a.test.ts"), "process.env.ONLY_IN_TEST");
  fs.writeFileSync(path.join(root, "docs/M.md"), "| `BOT_PAT` | Secret |\n| `ORCH_PAUSED` | Variable |\n| `OLD` | x |\n| `EXT` | x |\n");
  const r = envViolations(root, { envDoc: "docs/M.md", codeDirs: ["lib"], envExternal: ["EXT"] });
  assert.deepEqual(r.missing.map(([n]) => n), ["APP_KEY"]);
  assert.deepEqual(r.unused, ["OLD"]);
  assert.deepEqual(envViolations(root, { envDoc: "docs/none.md", codeDirs: [] }).missing.length, 1);
});

test("면제는 선언한 커밋의 파일에만: 다른 커밋의 구조 변경은 그대로 검사", async () => {
  const { waivedFiles } = await import("./doc-sync.mjs");
  const commits = [
    { msg: "README 오타\n\nDocs-Impact: none - 오타만", files: ["README.md", "scripts/orch/a.mjs"] },
    { msg: "엔진 동작 변경", files: ["scripts/orch/core.mjs"] },
    { msg: "둘 다 바꿈", files: ["scripts/orch/a.mjs"] },
  ];
  const w = waivedFiles(commits);
  assert.deepEqual([...w], ["README.md"], "a.mjs는 면제 없는 커밋도 바꿨으므로 면제 아님");
  const changed = ["README.md", "scripts/orch/core.mjs", "scripts/orch/a.mjs"].filter((f) => !w.has(f));
  assert.equal(impactViolations(changed, RULES).length, 1);
  assert.equal(waivedFiles([{ msg: "Docs-Impact: none", files: ["x"] }]).size, 0, "이유 없는 선언은 무효");
});
