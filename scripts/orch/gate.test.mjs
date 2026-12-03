import { test } from "node:test";
import assert from "node:assert/strict";
import { decideGate } from "./gate.mjs";

// 2026-12-01 03:00 UTC = 12:00 KST
const NOON = Date.parse("2026-12-01T03:00:00Z");

test("gate: 기본값이면 요청한 모델 그대로", () => {
  assert.deepEqual(decideGate("opus", {}, NOON), { run: true, args: "--model opus", model: "opus", reason: "" });
  assert.equal(decideGate("sonnet", {}, NOON).args, "--model sonnet");
  assert.equal(decideGate("fable", {}, NOON).args, "--model claude-fable-5-2 --fallback-model opus");
  assert.equal(decideGate("codex", {}, NOON).run, true);
});

test("gate: 전체 일시정지·시간대 밖이면 모든 종류가 건너뜀", () => {
  for (const k of ["sonnet", "opus", "fable", "codex"]) {
    const p = decideGate(k, { ORCH_PAUSED: "on" }, NOON);
    assert.equal(p.run, false, k);
    assert.match(p.reason, /ORCH_PAUSED/);
    const w = decideGate(k, { ORCH_WINDOW: "22:00-06:00" }, NOON);
    assert.equal(w.run, false, k);
    assert.match(w.reason, /시간대/);
  }
  assert.equal(decideGate("opus", { ORCH_WINDOW: "08:00-24:00" }, NOON).run, true);
  assert.equal(decideGate("opus", { ORCH_WINDOW: "엉터리" }, NOON).run, false, "형식 오류는 닫힘");
});

test("gate: 모델 대체 규칙은 엔진(resolveModel)과 같음", () => {
  assert.equal(decideGate("fable", { ORCH_FABLE: "off" }, NOON).args, "--model opus");
  assert.equal(decideGate("fable", { ORCH_FABLE: "off", ORCH_OPUS: "off" }, NOON).args, "--model sonnet");
  assert.equal(decideGate("fable", { ORCH_OPUS: "off" }, NOON).args, "--model claude-fable-5-2 --fallback-model sonnet");
  assert.equal(decideGate("opus", { ORCH_OPUS: "off" }, NOON).args, "--model sonnet");
  assert.match(decideGate("opus", { ORCH_OPUS: "off" }, NOON).reason, /Opus OFF/);
  assert.equal(decideGate("sonnet", { ORCH_SONNET: "off" }, NOON).args, "--model opus");
  const all = decideGate("fable", { ORCH_FABLE: "off", ORCH_OPUS: "off", ORCH_SONNET: "off" }, NOON);
  assert.equal(all.run, false);
  assert.equal(decideGate("codex", { ORCH_CODEX: "off" }, NOON).run, false);
});

test("gate: 모르는 종류는 실행하지 않음", () => {
  assert.equal(decideGate("gpt", {}, NOON).run, false);
  assert.equal(decideGate(undefined, {}, NOON).run, false);
});
