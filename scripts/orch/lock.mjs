// 저장소 단위 잠금 (2.15.0). git ref 생성은 원자적이라(이미 있으면 422) 두 작업이 동시에 잡을 수 없다.
// 잠금 ref(refs/orch-lock/<name>)는 소유자(owner)와 시각(at)을 메시지에 담은 고유 커밋을 가리킨다.
//  - 회수: 시각이 staleMin보다 오래됐고, ownerDone이 주어지면 그 소유자가 끝났다고 확인될 때만.
//  - 회수·갱신은 지금 커밋을 부모로 둔 새 커밋으로 fast-forward(force 없음) 갱신: ref가 그사이 바뀌었으면 GitHub가
//    422로 거절하므로, 둘이 같은 낡은 잠금을 동시에 회수해도 한 쪽만 성공한다(비교 후 교체가 원자적).
//  - 해제도 같은 fast-forward로 '빈 잠금(orch-lock-free)' 커밋으로 옮긴다(조건 없는 DELETE 대신). 그사이 다른 쪽이
//    회수했으면 422로 거절되어 새 소유자의 잠금을 지우지 않는다. 빈 잠금을 가리키는 ref는 누구나 바로 잡을 수 있다.
// 2.15.0은 자동 시작 직렬화(name "start")에 쓰고, Codex 로그인 잠금(name "codex", PR3)도 같은 모듈을 쓴다.

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const MSG = "orch-lock ";
const FREE = "orch-lock-free ";

export function lockMessage(owner, at) {
  return `${MSG}${JSON.stringify({ owner: String(owner), at })}`;
}

/** {owner, at} from a lock commit message, or null. */
export function parseLockMessage(msg) {
  const s = String(msg ?? "");
  if (!s.startsWith(MSG)) return null;
  try {
    const j = JSON.parse(s.slice(MSG.length).split("\n")[0]);
    return typeof j?.owner === "string" && typeof j?.at === "string" ? { owner: j.owner, at: j.at } : null;
  } catch { return null; }
}

/** Is a holder stale (older than staleMin)? A holder without a readable time counts as stale. */
export function isStale(holder, staleMin, nowMs) {
  const at = Date.parse(holder?.at ?? "");
  return !Number.isFinite(at) || nowMs - at >= staleMin * 60_000;
}

export function createLock(gh, name, { owner, staleMin = 5, ownerDone = null, now = () => Date.now() } = {}) {
  const ref = `orch-lock/${name}`;
  let mine = null;

  async function newCommit(parents = [], { free = false } = {}) {
    const main = await gh.get("/git/ref/heads/main");
    const base = await gh.get(`/git/commits/${main.object.sha}`);
    const at = new Date(now()).toISOString();
    const message = free ? `${FREE}${JSON.stringify({ by: String(owner), at })}` : lockMessage(owner, at);
    const made = await gh.post("/git/commits", { message, tree: base.tree.sha, parents });
    return made.sha;
  }
  /** Move the ref from `from` to a new commit on top of it. Fails (422) if the ref no longer points at `from`. */
  async function swap(from, opts) {
    const sha = await newCommit([from], opts);
    try {
      await gh.patch(`/git/refs/${ref}`, { sha, force: false });
    } catch (e) {
      if (e.status === 422 || e.status === 404) return null;
      throw e;
    }
    return sha;
  }
  async function current() {
    const r = await gh.get(`/git/ref/${ref}`, { allow404: true });
    return r?.object?.sha ?? null;
  }
  async function holder() {
    const sha = await current();
    if (!sha) return null;
    const c = await gh.get(`/git/commits/${sha}`, { allow404: true });
    if (String(c?.message ?? "").startsWith(FREE)) return { sha, free: true };
    return { sha, ...(parseLockMessage(c?.message) ?? {}) };
  }
  async function create(sha) {
    try {
      await gh.post("/git/refs", { ref: `refs/${ref}`, sha });
      mine = sha;
      return true;
    } catch (e) {
      if (e.status !== 422) throw e;
      return false;
    }
  }

  /** One attempt. Reclaims a stale lock whose owner is known to be finished. */
  async function tryAcquire() {
    const sha = await newCommit();
    if (await create(sha)) return true;
    const h = await holder();
    if (!h) return create(sha); // deleted in between
    if (h.free) { // released: take it over atomically
      const took = await swap(h.sha);
      if (took) mine = took;
      return Boolean(took);
    }
    if (!isStale(h, staleMin, now())) return false;
    if (ownerDone && h.owner && !(await ownerDone(h.owner))) return false;
    const took = await swap(h.sha); // atomic: only one of two reclaimers of the same stale lock wins
    if (!took) return false;
    mine = took;
    return true;
  }

  async function acquire({ waitMs = 60_000, pollMs = Number(process.env.ORCH_LOCK_POLL_MS ?? 3000) } = {}) {
    const end = now() + waitMs;
    for (;;) {
      if (await tryAcquire()) return true;
      if (now() >= end) return false;
      await sleep(pollMs);
    }
  }

  /** Heartbeat: move the ref to a fresh commit, only while it is still ours. */
  async function renew() {
    if (!mine) return false;
    const sha = await swap(mine);
    if (!sha) { mine = null; return false; }
    mine = sha;
    return true;
  }

  /** Mark the lock free, only while it is still ours (fast-forward from our commit; 422 if someone reclaimed it). */
  async function release() {
    if (!mine) return false;
    const from = mine;
    mine = null;
    return Boolean(await swap(from, { free: true }).catch(() => null));
  }

  return { acquire, tryAcquire, renew, release, holder, get held() { return Boolean(mine); } };
}
