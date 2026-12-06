import test from "node:test";
import assert from "node:assert/strict";

process.env.ORCH_RETRY_WAITS_MS = "0,0,0";
const { client, RETRYABLE } = await import("./github.mjs");

function fakeFetch(statuses) {
  const calls = [];
  globalThis.fetch = async (url, init) => {
    calls.push(init.method);
    const s = statuses.shift();
    if (s === "net") throw new TypeError("fetch failed");
    return new Response(s === 200 ? JSON.stringify({ ok: true }) : "err", { status: s, headers: { "content-type": "application/json" } });
  };
  return calls;
}

test("idempotent calls retry on 5xx·429·network errors, up to 3 retries (2.13.0)", async () => {
  const gh = client("t", "o/r");
  for (const m of ["GET", "PATCH", "PUT", "DELETE"]) assert.ok(RETRYABLE.has(m));
  let calls = fakeFetch([500, 200]);
  assert.deepEqual(await gh.patch("/issues/1", { body: "x" }), { ok: true });
  assert.equal(calls.length, 2);
  calls = fakeFetch(["net", 429, 502, 200]);
  assert.deepEqual(await gh.put("/pulls/1/merge", {}), { ok: true });
  assert.equal(calls.length, 4);
  calls = fakeFetch([500, 500, 500, 500]);
  await assert.rejects(gh.get("/x"), /-> 500/);
  assert.equal(calls.length, 4);
});

test("POST is never retried; 4xx is never retried", async () => {
  const gh = client("t", "o/r");
  let calls = fakeFetch([500, 200]);
  await assert.rejects(gh.post("/issues/1/comments", { body: "x" }), /-> 500/);
  assert.equal(calls.length, 1);
  calls = fakeFetch(["net", 200]);
  await assert.rejects(gh.post("/issues/1/comments", { body: "x" }), /fetch failed/);
  assert.equal(calls.length, 1);
  calls = fakeFetch([422, 200]);
  await assert.rejects(gh.patch("/issues/1", {}), /-> 422/);
  assert.equal(calls.length, 1);
});
