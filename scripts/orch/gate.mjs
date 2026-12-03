#!/usr/bin/env node
// 엔진 밖 AI 워크플로(브리프·실험실·QA 등)가 상황판 스위치를 엔진과 똑같이 따르게 하는 관문.
//   node scripts/orch/gate.mjs <sonnet|opus|fable|codex>
//   입력: 저장소 변수 ORCH_* (env로 전달). 출력(GITHUB_OUTPUT, 없으면 stdout):
//     run=true|false     — false면 그 AI 단계를 건너뛴다(전체 일시정지·시간대 밖·모델 모두 OFF·Codex OFF)
//     args=<claude_args 조각>  — 예: "--model opus", "--model claude-fable-5-2 --fallback-model opus"
//     model=<실제 모델>, reason=<건너뛴 이유 또는 대체 이유>
// 규칙은 core.mjs(readSwitches·gateReason·resolveModel)와 같다 — 매뉴얼 4장·7장.
// 이 파일은 scripts/orch/ 에 있어 모든 프로젝트에 같은 내용으로 설치된다(docs/NEW_PROJECT.md).
import fs from "node:fs";
import { pathToFileURL } from "node:url";
import { readSwitches, gateReason, resolveModel, MODEL_FABLE, MODEL_HEAVY, MODEL_LIGHT } from "./core.mjs";

export const KINDS = ["sonnet", "opus", "fable", "codex"];

/** @returns {{run: boolean, args: string, model: string, reason: string}} */
export function decideGate(kind, env = {}, nowMs = Date.now()) {
  if (!KINDS.includes(kind)) return { run: false, args: "", model: "", reason: `알 수 없는 종류: ${kind}` };
  const sw = readSwitches(env);
  const closed = gateReason(sw, nowMs);
  if (closed) return { run: false, args: "", model: "", reason: closed };
  if (kind === "codex") return sw.codex ? { run: true, args: "", model: "codex", reason: "" } : { run: false, args: "", model: "", reason: "Codex OFF(ORCH_CODEX)" };
  const want = kind === "fable" ? MODEL_FABLE : kind === "opus" ? MODEL_HEAVY : MODEL_LIGHT;
  const r = resolveModel({ model: want, why: "" }, sw);
  if (r.hold) return { run: false, args: "", model: "", reason: r.hold };
  // Fable 과부하 대비: 엔진과 같이 Opus로 넘김(Opus OFF면 Sonnet).
  const fallback = sw.opus ? MODEL_HEAVY : MODEL_LIGHT;
  const args = r.model === MODEL_FABLE ? `--model ${MODEL_FABLE} --fallback-model ${fallback}` : `--model ${r.model}`;
  return { run: true, args, model: r.model, reason: r.why.replace(/^ → /, "") };
}

function main() {
  const d = decideGate(process.argv[2], process.env);
  const out = [`run=${d.run}`, `args=${d.args}`, `model=${d.model}`, `reason=${d.reason}`].join("\n") + "\n";
  if (process.env.GITHUB_OUTPUT) fs.appendFileSync(process.env.GITHUB_OUTPUT, out);
  process.stdout.write(out);
  if (!d.run && process.env.GITHUB_STEP_SUMMARY) fs.appendFileSync(process.env.GITHUB_STEP_SUMMARY, `⏸️ AI 단계 건너뜀: ${d.reason}\n`);
}

if (import.meta.url === pathToFileURL(process.argv[1] ?? "").href) main();
