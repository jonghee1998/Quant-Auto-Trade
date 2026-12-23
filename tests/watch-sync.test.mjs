// 관심 종목(★) 계정 맞추기: 기기 둘(가짜 localStorage 둘)과 메모리 계정 하나로 lib/watch.ts를 그대로 돌린다.
// 가짜는 바깥(localStorage·fetch·window)뿐이고 종목도 모두 가짜 이름이다. 인터넷·DB를 쓰지 않는다.
import { afterEach, beforeEach, test } from 'node:test';
import assert from 'node:assert/strict';

const KEY = 'quant.watch.v1';
const BASE = 'quant.watch.base.v1';
const X = 'US:FAKEA';
const Y = 'KR:TEST01';
const Z = 'KR:TEST02';
const MAX = 50;
const many = (n) => Array.from({ length: n }, (_, i) => `KR:TEST${100 + i}`);
const sorted = (list) => [...list].sort();
const pure = await import('../lib/watch.ts');

// ── 가짜 바깥 ─────────────────────────────────────────────
const GLOBALS = ['localStorage', 'window', 'fetch'];
let saved;
beforeEach(() => {
  saved = GLOBALS.map((k) => [k, Object.getOwnPropertyDescriptor(globalThis, k)]);
  setGlobal('window', { dispatchEvent: () => true });
});
afterEach(() => {
  for (const [k, d] of saved) {
    if (d) Object.defineProperty(globalThis, k, d);
    else delete globalThis[k];
  }
});
function setGlobal(k, value) {
  Object.defineProperty(globalThis, k, { value, configurable: true, writable: true });
}

/** 가짜 localStorage. deny에 든 키는 쓰기가 예외를 던진다. */
function storage(init = {}) {
  const map = new Map(Object.entries(init));
  const deny = new Set();
  return {
    deny,
    getItem: (k) => (map.has(k) ? map.get(k) : null),
    setItem: (k, v) => {
      if (deny.has(k)) throw new Error('가짜 저장 거부');
      map.set(k, String(v));
    },
    removeItem: (k) => void map.delete(k),
  };
}
const both = (local, base) => storage({ [KEY]: JSON.stringify(local), [BASE]: JSON.stringify(base) });
const listOf = (s, k) => JSON.parse(s.getItem(k) ?? 'null');

const reply = (status, body) => ({ ok: status === 200, status, json: async () => body });

/** 메모리 계정 하나: 빼기 먼저, 더하기는 50개까지, 응답은 { items }. hold를 켜면 release() 전까지 응답하지 않는다. */
function account(items) {
  const a = {
    items: [...items], signedIn: true, get: null, fails: [], hold: false, waiting: [], calls: [], live: 0, maxLive: 0,
    posts: () => a.calls.filter((c) => c.method === 'POST').map((c) => c.body),
    release: async () => {
      a.waiting.shift()();
      await settle();
    },
  };
  setGlobal('fetch', async (url, init = {}) => {
    const method = init.method ?? 'GET';
    const body = init.body ? JSON.parse(init.body) : null;
    assert.equal(url, '/api/me/favorites');
    a.calls.push({ method, body });
    const snapshot = [...a.items]; // GET은 부른 때의 목록(늦게 도착하면 낡은 값)
    a.live += 1;
    a.maxLive = Math.max(a.maxLive, a.live);
    try {
      if (a.hold) await new Promise((r) => a.waiting.push(r));
      if (method === 'GET') {
        if (a.get) return a.get();
        return reply(200, a.signedIn ? { signedIn: true, admin: false, items: snapshot } : { signedIn: false, admin: false, items: null });
      }
      const fail = a.fails.shift();
      if (fail === 500) return reply(500, { items: [...a.items] });
      if (fail === 'throw') throw new Error('가짜 네트워크 오류');
      if (body.drop !== undefined) a.items = a.items.filter((x) => x !== body.drop);
      for (const x of body.add ?? []) if (!a.items.includes(x) && a.items.length < MAX) a.items.unshift(x);
      if (fail === 'broken') return reply(200, { items: null });
      return reply(200, { items: [...a.items] });
    } finally {
      a.live -= 1;
    }
  });
  return a;
}

const tick = () => Promise.resolve();
const settle = async () => {
  for (let i = 0; i < 3; i++) await new Promise((r) => setImmediate(r));
};

let loads = 0;
/** 기기 하나. open()은 화면을 새로 여는 것(모듈을 새로 불러와 맞추기 한 번), use()는 이 기기로 바꿔 끼우기. */
function device(store) {
  const d = {
    store,
    lib: null,
    use: () => setGlobal('localStorage', store),
    load: async () => {
      d.use();
      d.lib = await import(`../lib/watch.ts?load=${(loads += 1)}`);
      return d.lib;
    },
    open: async () => {
      await d.load();
      const signedIn = await d.lib.syncWatch();
      await settle();
      return signedIn;
    },
    toggle: async (id) => {
      d.use();
      const next = d.lib.toggleWatch(id);
      await settle();
      return next;
    },
    local: () => listOf(store, KEY),
    base: () => listOf(store, BASE),
  };
  return d;
}

// ── planSync(순수 함수) ───────────────────────────────────
test('planSync: 기준 목록이 null이면 mergeWatch에 toDrop: []를 더한 것과 같다', () => {
  for (const [server, local] of [[[], []], [[X, Y], [Z, X]], [many(49), [X, Y]], [many(50), [X]]]) {
    assert.deepEqual(pure.planSync(server, local, null), { ...pure.mergeWatch(server, local), toDrop: [] });
  }
  assert.deepEqual(pure.planSync(many(49), [X, Y], null).toAdd, [X]);
});

test('planSync: 세 목록을 비교해 이 기기에서 뺀 것·다른 기기에서 뺀 것·더한 것을 나눈다', () => {
  // Y는 이 기기에서 뺌, Z는 다른 기기에서 뺌, X는 이 기기에서 더함, S는 다른 기기에서 더함
  const S = 'KR:TEST03';
  assert.deepEqual(pure.planSync([S, Y], [X, Z], [Y, Z]), { merged: [S, X], toAdd: [X], toDrop: [Y] });
  assert.deepEqual(pure.planSync([Z, S, Y], [Y, Z], [Y, Z]), { merged: [Z, S, Y], toAdd: [], toDrop: [] });
  // 두 기기에서 모두 뺀 것은 보낼 것이 없다
  assert.deepEqual(pure.planSync([Y], [Y], [X, Y]), { merged: [Y], toAdd: [], toDrop: [] });
  // 빼서 난 자리까지만 더한다
  const full = many(50);
  const p = pure.planSync(full, [X, Y, ...full.slice(1)], full);
  assert.deepEqual(p.toDrop, [full[0]]);
  assert.deepEqual(p.toAdd, [X]);
  assert.deepEqual(p.merged, [...full.slice(1), X]);
  // 빈 기준 목록은 null과 다르지 않게 더하기만
  assert.deepEqual(pure.planSync([X], [Y], []), { merged: [X, Y], toAdd: [Y], toDrop: [] });
});

// ── 두 기기 ───────────────────────────────────────────────
test('두 기기: A에서 뺀 종목은 B를 열어도 되살아나지 않는다', async () => {
  const acct = account([X]);
  const a = device(storage());
  const b = device(storage());
  await a.open();
  await b.open();
  assert.deepEqual([a.local(), b.local()], [[X], [X]]);
  await a.toggle(X);
  assert.deepEqual(acct.items, []);
  const before = acct.posts().length;
  await b.open();
  assert.deepEqual(b.local(), []);
  assert.deepEqual(acct.items, []);
  assert.deepEqual(acct.posts().slice(before).filter((p) => p.add), []);
});

for (const first of ['A 빼기', 'B 더하기']) {
  test(`순서: A 빼기와 B 더하기를 어느 순서로 해도 세 목록이 같아진다 — ${first} 먼저`, async () => {
    const acct = account([X, Z]);
    const a = device(storage());
    const b = device(storage());
    await a.open();
    await b.open();
    const steps = [() => a.toggle(X), () => b.toggle(Y)];
    for (const step of first === 'A 빼기' ? steps : steps.reverse()) await step();
    await a.open();
    await b.open();
    assert.deepEqual(sorted(acct.items), sorted([Y, Z]));
    assert.deepEqual(sorted(a.local()), sorted([Y, Z]));
    assert.deepEqual(sorted(b.local()), sorted([Y, Z]));
  });
}

test('다른 기기가 그 사이 더한 항목을 이 기기가 빼지 않는다', async () => {
  const acct = account([X]);
  const a = device(storage());
  await a.open();
  acct.items.unshift(Z); // 다른 기기가 더함
  await a.toggle(Y); // 응답 items에 Z가 섞여 온다
  assert.deepEqual(sorted(a.base()), sorted([X, Y]));
  await a.open();
  assert.deepEqual(acct.posts(), [{ add: [Y] }]);
  assert.deepEqual(sorted(acct.items), sorted([X, Y, Z]));
  assert.deepEqual(sorted(a.local()), sorted([X, Y, Z]));
});

test('맞추기는 빼기를 하나씩 먼저 보내고 더하기를 보낸다', async () => {
  const full = many(50);
  const acct = account(full);
  const a = device(both([X, Y, ...full.slice(2)], full));
  assert.equal(await a.open(), true);
  assert.deepEqual(acct.posts(), [{ drop: full[0] }, { drop: full[1] }, { add: [X, Y] }]);
  assert.equal(acct.items.length, MAX);
  assert.deepEqual(sorted(a.local()), sorted(acct.items));
  assert.deepEqual(sorted(a.base()), sorted(acct.items));
});

// ── 실패 ──────────────────────────────────────────────────
for (const fail of [500, 'throw', 'broken']) {
  test(`빼기 실패: 다음 맞추기가 drop을 다시 보내고 ★이 돌아오지 않는다 — ${fail}`, async () => {
    const acct = account([X, Y]);
    const a = device(storage());
    await a.open();
    acct.fails = [fail];
    assert.deepEqual(await a.toggle(X), [Y]);
    assert.deepEqual(sorted(a.base()), sorted([X, Y]), '실패하면 기준 목록은 그대로');
    if (fail === 'broken') acct.items = [X, Y]; // 200이지만 읽을 수 없는 응답 — 실제로는 안 빠졌다고 본다
    await a.open();
    assert.deepEqual(acct.posts(), [{ drop: X }, { drop: X }]);
    assert.deepEqual([a.local(), a.base(), acct.items], [[Y], [Y], [Y]]);
  });
}

for (const fail of [500, 'throw']) {
  test(`담기 실패: 다음 맞추기가 add를 다시 보낸다 — ${fail}`, async () => {
    const acct = account([Y]);
    const a = device(storage());
    await a.open();
    acct.fails = [fail, fail];
    await a.toggle(X);
    await a.open(); // 이번에도 실패
    assert.deepEqual(a.base(), [Y]);
    await a.open();
    assert.deepEqual(acct.posts(), [{ add: [X] }, { add: [X] }, { add: [X] }]);
    assert.deepEqual(sorted(acct.items), sorted([X, Y]));
    assert.deepEqual(sorted(a.base()), sorted([X, Y]));
    assert.deepEqual(sorted(a.local()), sorted([X, Y]));
  });
}

test('빼기 실패 뒤 다시 담아도 기준 목록에 같은 항목이 두 번 들어가지 않는다', async () => {
  const acct = account([X, Y]);
  const a = device(storage());
  await a.open();
  acct.fails = [500, null, 500];
  await a.toggle(X); // 끄기 실패 — 기준 목록에 X가 남는다
  await a.toggle(X); // 켜기 성공
  assert.deepEqual(sorted(a.base()), sorted([X, Y]), '다시 맞추기 전에도 중복이 없다');
  await a.toggle(X); // 끄기 또 실패
  const before = acct.posts().length;
  await a.lib.syncWatch();
  assert.deepEqual(acct.posts().slice(before), [{ drop: X }]);
  assert.deepEqual([a.local(), a.base(), acct.items], [[Y], [Y], [Y]]);
});

test('담기가 받아들여지지 않으면 기준 목록에 넣지 않는다', async () => {
  const full = many(50);
  const acct = account(full.slice(0, 49));
  const a = device(storage());
  await a.open();
  acct.items = [...full]; // 다른 기기가 마지막 자리를 채움
  await a.toggle(X);
  assert.deepEqual(acct.posts(), [{ add: [X] }]);
  assert.equal(a.base().includes(X), false);
});

// ── 모름·로그인 안 함 ─────────────────────────────────────
test('모름: 읽지 못한 응답이면 이 기기 목록·기준 목록을 그대로 두고 POST도 없다', async () => {
  const cases = {
    500: () => reply(500, { signedIn: false }),
    예외: () => { throw new Error('가짜 네트워크 오류'); },
    'JSON 아님': () => ({ ok: true, status: 200, json: async () => JSON.parse('<html>') }),
    null: () => reply(200, null),
    '{}': () => reply(200, {}),
    "signedIn: 'x'": () => reply(200, { signedIn: 'x' }),
    "signedIn: 'x'에 목록": () => reply(200, { signedIn: 'x', items: [X, Y] }),
    'signedIn 없이 목록': () => reply(200, { items: [X, Y] }),
    'items: null': () => reply(200, { signedIn: true, items: null }),
    'items 없음': () => reply(200, { signedIn: true }),
    '[]': () => reply(200, []),
    글자: () => reply(200, 'signedIn'),
    'items에 숫자·빈 값': () => reply(200, { signedIn: true, items: [X, 1, null] }),
  };
  for (const [name, get] of Object.entries(cases)) {
    const acct = account([X, Y]);
    const s = storage({ [KEY]: '[ "US:FAKEA" ]', [BASE]: '[ "KR:TEST01",  "US:FAKEA" ]' });
    const a = device(s);
    acct.get = get;
    assert.equal(await a.open(), false, name);
    assert.equal(s.getItem(KEY), '[ "US:FAKEA" ]', name);
    assert.equal(s.getItem(BASE), '[ "KR:TEST01",  "US:FAKEA" ]', name);
    assert.deepEqual(acct.posts(), [], name);
    assert.equal(a.lib.isAccount(), false, name);
    // 로그인 상태였다가 다음 응답이 모름이어도 로그인 안 한 것과 같은 상태가 된다
    acct.get = null;
    assert.equal(await a.lib.syncWatch(), true, name);
    assert.equal(a.lib.isAccount(), true, name);
    const [local, base, sent] = [s.getItem(KEY), s.getItem(BASE), acct.posts().length];
    acct.get = get;
    assert.equal(await a.lib.syncWatch(), false, name);
    assert.equal(a.lib.isAccount(), false, name);
    assert.deepEqual([s.getItem(KEY), s.getItem(BASE), acct.posts().length], [local, base, sent], name);
  }
});

test('로그인 안 함: 기준 목록만 지우고 이 기기 목록은 둔다', async () => {
  const acct = account([X, Y]);
  const a = device(both([X], [X, Y]));
  acct.signedIn = false;
  assert.equal(await a.open(), false);
  assert.equal(a.store.getItem(KEY), JSON.stringify([X]));
  assert.equal(a.store.getItem(BASE), null);
  assert.deepEqual(acct.posts(), []);
  // 다른 사람이 로그인해도 앞 사람의 빼기를 보내지 않는다
  acct.signedIn = true;
  await a.open();
  assert.deepEqual(acct.posts(), []);
  assert.deepEqual(sorted(a.local()), sorted([X, Y]));
});

// ── 깨진 저장·막힌 저장 ───────────────────────────────────
test('깨진 저장: 이 기기 목록이 없거나 깨졌으면 계정에서 빼지 않고 계정 목록을 받는다', async () => {
  for (const local of [null, '{깨짐', '{}', 'null', '[1]']) {
    const acct = account([X, Y]);
    const s = storage({ [BASE]: JSON.stringify([X, Y]), ...(local === null ? {} : { [KEY]: local }) });
    const a = device(s);
    assert.equal(await a.open(), true);
    assert.deepEqual(acct.posts(), [], String(local));
    assert.deepEqual([a.local(), a.base(), acct.items], [[X, Y], [X, Y], [X, Y]], String(local));
  }
});

test('깨진 저장: 기준 목록이 깨졌거나 없으면 합집합으로 맞춘다', async () => {
  for (const base of [null, '{깨짐', '{}', '["KR:TEST01", 1]']) {
    const acct = account([Y]);
    const a = device(storage({ [KEY]: JSON.stringify([X]), ...(base === null ? {} : { [BASE]: base }) }));
    await a.open();
    assert.deepEqual(acct.posts(), [{ add: [X] }], String(base));
    assert.deepEqual(a.local(), [Y, X], String(base));
    assert.deepEqual(sorted(a.base()), sorted([X, Y]), String(base));
    assert.deepEqual(sorted(acct.items), sorted([X, Y]), String(base));
  }
});

test('깨진 저장: 이 기기 목록이 깨진 채 새로 담아도 다음 맞추기가 계정을 비우지 않는다', async () => {
  for (const signedIn of [true, false]) {
    const acct = account([X, Y]);
    const a = device(storage());
    if (signedIn) await a.open();
    else await a.load();
    a.store.setItem(BASE, JSON.stringify([X, Y]));
    a.store.setItem(KEY, '{깨짐');
    await a.toggle(Z);
    await a.open();
    assert.deepEqual(acct.posts(), [{ add: [Z] }]);
    assert.deepEqual(sorted(acct.items), sorted([X, Y, Z]));
    assert.deepEqual(sorted(a.local()), sorted([X, Y, Z]));
  }
});

test('기준 목록이 없으면 요청이 성공해도 만들지 않는다', async () => {
  const acct = account([Y]);
  const a = device(storage());
  await a.open();
  a.store.removeItem(BASE);
  await a.toggle(X);
  assert.deepEqual(acct.posts(), [{ add: [X] }]);
  assert.equal(a.store.getItem(BASE), null);
});

test('저장이 막힌 브라우저: 이 기기 목록 쓰기가 실패하면 기준 목록도 만들지 않는다', async () => {
  const acct = account([Y]);
  const a = device(storage());
  a.store.deny.add(KEY);
  assert.equal(await a.open(), true);
  assert.equal(a.store.getItem(BASE), null);
  assert.deepEqual(await a.toggle(X), [X]);
  assert.deepEqual(acct.posts(), [{ add: [X] }]);
  assert.equal(a.store.getItem(BASE), null);
  assert.equal(a.store.getItem(KEY), null);
});

test('저장이 막힌 브라우저: 누른 것을 이 기기에 못 쓰면 기준 목록에도 반영하지 않는다', async () => {
  const acct = account([X, Y]);
  const a = device(storage());
  await a.open();
  a.store.deny.add(KEY);
  await a.toggle(X); // 계정에서는 빠지지만 이 기기 목록에는 X가 남는다
  assert.deepEqual([a.local(), a.base(), acct.items], [[X, Y], [X, Y], [Y]]);
  a.store.deny.clear();
  await a.open();
  assert.deepEqual(acct.posts(), [{ drop: X }]);
  assert.deepEqual([a.local(), a.base(), acct.items], [[Y], [Y], [Y]]);
});

test('저장이 막힌 브라우저: 기준 목록만 못 쓰면 옛 기준 목록을 남기지 않는다', async () => {
  const acct = account([Y]);
  const a = device(both([X, Y], [X, Y])); // X는 다른 기기에서 뺌
  a.store.deny.add(BASE);
  await a.open();
  assert.deepEqual([a.local(), a.store.getItem(BASE)], [[Y], null]);
  a.store.deny.clear();
  acct.items = [X, Y]; // 다른 기기가 다시 담음 — 옛 기준 목록이 남았으면 '여기서 뺐다'로 오해한다
  await a.open();
  assert.deepEqual(acct.posts(), []);
  assert.deepEqual(a.local(), [X, Y]);
});

// ── 로그아웃 ──────────────────────────────────────────────
test('로그아웃: 기준 목록을 지워 아직 로그인 상태여도 계정을 비우지 않는다', async () => {
  const acct = account([X, Y]);
  const a = device(storage());
  await a.open();
  a.lib.clearWatch();
  assert.equal(a.store.getItem(BASE), null);
  assert.deepEqual(a.local(), []);
  assert.equal(a.lib.isAccount(), false);
  assert.equal(await a.lib.syncWatch(), true);
  assert.deepEqual(acct.posts(), []);
  assert.deepEqual([acct.items, a.local(), a.base()], [[X, Y], [X, Y], [X, Y]]);
});

test('로그아웃: 가는 중이던 요청·맞추기의 늦은 응답은 목록에 쓰지 않는다', async () => {
  // 맞추기 GET이 가는 중에 로그아웃
  const acct = account([X, Y]);
  const a = device(storage());
  await a.load();
  acct.hold = true;
  const sync = a.lib.syncWatch();
  await settle();
  a.lib.clearWatch();
  await acct.release();
  assert.equal(await sync, false);
  assert.deepEqual([a.local(), a.store.getItem(BASE), a.lib.isAccount()], [[], null, false]);

  // 요청 하나가 가는 중, 하나가 기다리는 중에 로그아웃 → 기다리던 것은 안 나가고, 다시 맞춘 기준 목록은 늦은 응답이 바꾸지 않는다
  acct.hold = false;
  await a.lib.syncWatch();
  acct.hold = true;
  a.lib.toggleWatch(X);
  a.lib.toggleWatch(Z);
  await settle();
  a.lib.clearWatch();
  const again = a.lib.syncWatch();
  await acct.release(); // 가는 중이던 { drop: X }
  assert.equal(a.store.getItem(BASE), null);
  await acct.release(); // 맞추기 GET
  assert.equal(await again, true);
  assert.deepEqual(acct.posts(), [{ drop: X }]);
  assert.deepEqual([acct.items, a.local(), a.base()], [[Y], [Y], [Y]]);
});

// ── 50개 ──────────────────────────────────────────────────
test('50개: 꽉 찬 상태에서 담으면 밀려난 항목을 함께 빼고 새 항목이 남는다', async () => {
  const full = many(50);
  const acct = account(full);
  const a = device(storage());
  await a.open();
  assert.equal((await a.toggle(X)).length, MAX);
  assert.deepEqual(acct.posts(), [{ add: [X], drop: full[49] }]);
  await a.open();
  const want = sorted([X, ...full.slice(0, 49)]);
  assert.equal(acct.posts().length, 1);
  assert.deepEqual([sorted(a.local()), sorted(a.base()), sorted(acct.items)], [want, want, want]);
});

test('50개: 49개에서 담으면 빼기 없이 더하기만 보낸다', async () => {
  const acct = account(many(49));
  const a = device(storage());
  await a.open();
  await a.toggle(X);
  assert.deepEqual(acct.posts(), [{ add: [X] }]);
  assert.equal(acct.items.length, MAX);
});

// ── 겹침 ──────────────────────────────────────────────────
for (const [name, start] of [['켜기→끄기', []], ['끄기→켜기', [X]]]) {
  test(`겹침: 앞 응답을 풀기 전에는 다음 POST가 나가지 않고 마지막 누름이 남는다 — ${name}`, async () => {
    const acct = account([...start, Y]);
    const a = device(storage());
    await a.open();
    acct.hold = true;
    const n = acct.calls.length;
    a.lib.toggleWatch(X);
    const last = a.lib.toggleWatch(X); // 화면은 바로 바뀐다
    assert.equal(last.includes(X), start.length === 1);
    assert.equal(acct.calls.length, n, '누른 박자에는 화면만 바꾸고 요청은 다음 박자에 시작한다');
    await settle();
    assert.equal(acct.calls.length, n + 1);
    await acct.release();
    assert.equal(acct.calls.length, n + 2);
    await acct.release();
    acct.hold = false;
    await a.lib.syncWatch();
    const want = sorted([...start, Y]);
    assert.deepEqual([sorted(a.local()), sorted(a.base()), sorted(acct.items)], [want, want, want]);
    assert.equal(acct.posts().length, 2, '맞추기가 더 보낼 것이 없다');
  });

  for (const fail of [500, 'throw']) {
    test(`겹침: 앞 요청이 실패해도 다음 요청은 나간다 — ${name}, ${fail}`, async () => {
      const acct = account([...start, Y]);
      const a = device(storage());
      await a.open();
      acct.hold = true;
      acct.fails = [fail];
      a.lib.toggleWatch(X);
      await settle();
      a.lib.toggleWatch(X); // 앞 요청이 가는 중
      await settle();
      assert.equal(acct.posts().length, 1);
      await acct.release();
      assert.equal(acct.posts().length, 2);
      await acct.release();
      acct.hold = false;
      await a.lib.syncWatch();
      const want = sorted([...start, Y]);
      assert.deepEqual([sorted(a.local()), sorted(a.base()), sorted(acct.items)], [want, want, want]);
    });
  }
}

test('겹침: 세 번 누르기를 모든 시점·실패 조합으로 돌려도 마지막 누름이 남는다', async () => {
  const gaps = [
    async () => {}, // 앞 요청이 예약만 됨
    tick, // 막 시작
    async () => { await tick(); await tick(); }, // 진행 중
    settle, // 성공했거나 실패한 뒤
  ];
  const acct = account([]);
  const a = device(storage());
  await a.load();
  for (const start of [[], [X, Y]]) {
    for (const presses of [[X, X, X], [X, Y, X], [Y, X, X]]) {
      for (const g1 of gaps) for (const g2 of gaps) for (let mask = 0; mask < 8; mask++) {
        a.lib.clearWatch();
        acct.items = [...start];
        await a.lib.syncWatch();
        acct.calls = [];
        acct.maxLive = 0;
        acct.fails = [0, 1, 2].map((i) => (mask & (1 << i) ? 500 : null));
        a.lib.toggleWatch(presses[0]);
        await g1();
        a.lib.toggleWatch(presses[1]);
        await g2();
        const want = sorted(a.lib.toggleWatch(presses[2]));
        await settle();
        const label = JSON.stringify({ start, presses, g1: gaps.indexOf(g1), g2: gaps.indexOf(g2), mask });
        assert.equal(acct.posts().length, 3, label);
        assert.deepEqual(acct.posts().map((p) => p.drop ?? p.add[0]), presses, label);
        assert.equal(acct.maxLive, 1, label);
        await a.lib.syncWatch();
        assert.equal(acct.maxLive, 1, label);
        assert.deepEqual([sorted(a.local()), sorted(a.base()), sorted(acct.items)], [want, want, want], label);
      }
    }
  }
});

test('겹침: 맞추기가 빼기를 보내는 중에 다시 담으면 담은 것이 남는다', async () => {
  const acct = account([X, Y]);
  const a = device(both([Y], [X, Y])); // 앞서 빼기가 실패한 상태
  await a.load();
  acct.hold = true;
  const sync = a.lib.syncWatch();
  await settle();
  await acct.release(); // GET
  assert.deepEqual(acct.posts(), [{ drop: X }]);
  a.lib.toggleWatch(X);
  await settle();
  assert.deepEqual(acct.posts(), [{ drop: X }]);
  await acct.release();
  assert.equal(await sync, true);
  assert.deepEqual(acct.posts(), [{ drop: X }, { add: [X] }]);
  await acct.release();
  acct.hold = false;
  await a.lib.syncWatch();
  const want = sorted([X, Y]);
  assert.deepEqual([sorted(a.local()), sorted(a.base()), sorted(acct.items)], [want, want, want]);
  assert.equal(acct.posts().length, 2);
});

test('겹침: 맞추기가 목록을 받는 중에 누른 것도 그대로 남는다', async () => {
  // [처음 계정, 그 사이 다른 기기가 바꾼 계정, 누름, 남아야 할 목록]
  const cases = [
    [[X, Y], [X, Y], [X], [Y]],
    [[Y], [Y], [X], [X, Y]],
    [[X, Y], [Y], [X, X], [X, Y]], // 다른 기기가 뺀 것을 여기서 껐다 켬 — 마지막 누름은 켜기
    [[Y], [Z, Y], [Z], [Y, Z]], // 다른 기기가 이미 더한 것을 여기서도 담음 — 두 번 들어가지 않는다
  ];
  for (const dropBase of [false, true]) {
    for (const [start, moved, presses, want] of cases) {
      const acct = account(start);
      const a = device(storage());
      await a.open();
      acct.items = [...moved];
      if (dropBase) a.store.removeItem(BASE);
      acct.hold = true;
      const sync = a.lib.syncWatch();
      await settle();
      for (const id of presses) a.lib.toggleWatch(id);
      await settle();
      assert.deepEqual(acct.posts(), [], '맞추기 응답 전에는 요청이 나가지 않는다');
      acct.hold = false;
      await acct.release();
      assert.equal(await sync, true);
      await settle();
      assert.equal(acct.posts().length, presses.length, '맞추기가 같은 요청을 또 보내지 않는다');
      assert.deepEqual(sorted(a.local()), sorted(want));
      await a.lib.syncWatch();
      assert.deepEqual([sorted(a.local()), sorted(a.base()), sorted(acct.items)], [sorted(want), sorted(want), sorted(want)]);
    }
  }
});

test('겹침: 계정이 꽉 찬 채 맞추기가 목록을 받는 중에 담아도 뺄 것을 뺀 자리에 들어간다', async () => {
  const full = many(50);
  const acct = account(full.slice(0, 49));
  const a = device(storage());
  await a.open();
  acct.fails = [500];
  await a.toggle(full[0]); // 빼기 실패 — 계정에는 남아 있다
  acct.items = [...full]; // 다른 기기가 마지막 자리를 채움
  acct.hold = true;
  const sync = a.lib.syncWatch();
  await settle();
  a.lib.toggleWatch(X); // 이 요청은 자리가 없어 받아들여지지 않는다
  acct.hold = false;
  await acct.release();
  await sync;
  const want = sorted([X, ...full.slice(1)]);
  assert.deepEqual([sorted(a.local()), sorted(a.base()), sorted(acct.items)], [want, want, want]);
});

test('관리자 여부는 서버가 준 값을 그대로 따르고 로그인이 끝나면 꺼진다', async () => {
  const acct = account([]);
  const a = device(storage());
  acct.get = () => reply(200, { signedIn: true, admin: true, items: [] });
  await a.open();
  assert.deepEqual([a.lib.isAccount(), a.lib.isAdmin()], [true, true]);
  acct.get = () => reply(200, { signedIn: false, admin: true, items: null });
  await a.lib.syncWatch();
  assert.deepEqual([a.lib.isAccount(), a.lib.isAdmin()], [false, false]);
});

test('겹침: 맞추기를 동시에 두 번 불러도 요청은 한 번씩이다', async () => {
  const acct = account([X, Y]);
  const a = device(both([Z, Y], [X, Y]));
  await a.load();
  assert.deepEqual(await Promise.all([a.lib.syncWatch(), a.lib.syncWatch()]), [true, true]);
  await settle();
  assert.deepEqual(acct.posts(), [{ drop: X }, { add: [Z] }]);
  assert.equal(acct.maxLive, 1);
  const want = sorted([Y, Z]);
  assert.deepEqual([sorted(a.local()), sorted(a.base()), sorted(acct.items)], [want, want, want]);
});
