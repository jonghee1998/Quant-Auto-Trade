// 로그인 API(app/api/auth/**)와 즐겨찾기 API(app/api/me/favorites)를 가짜 DB로 끝까지 돌린다.
// 가짜 DB는 lib/auth/sql.ts 문장마다 같은 일을 메모리에서 한다(실제 SQL은 tests/db/95_accounts.test.sql이 PostgreSQL에서 확인).
// 가짜 아이디·비밀번호만 쓰고 인터넷·DB를 쓰지 않는다.
import { test, beforeEach } from 'node:test';
import assert from 'node:assert/strict';
// 'server-only'는 Next 서버 번들에서만 빈 모듈이다. 노드 테스트에서는 같은 빈 모듈로 바꿔 서버 전용 파일을 불러온다.
import { register } from 'node:module';
register('data:text/javascript,export async function resolve(s, c, n) { return s === "server-only" ? { url: "data:text/javascript,", shortCircuit: true } : n(s, c); }');

const { SQL, ADMIN_SQL, RATE, MAX_FAVORITES } = await import('../lib/auth/sql.ts');
const { setDbForTest } = await import('../lib/auth/store.ts');
const { deriveKey, newSalt } = await import('../lib/auth/kdf.ts');
const { POST: saltPOST } = await import('../app/api/auth/salt/route.ts');
const { POST: signupPOST } = await import('../app/api/auth/signup/route.ts');
const { POST: loginPOST } = await import('../app/api/auth/login/route.ts');
const { POST: logoutPOST } = await import('../app/api/auth/logout/route.ts');
const { POST: recoverPOST } = await import('../app/api/auth/recover/route.ts');
const { GET: meGET } = await import('../app/api/auth/me/route.ts');
const { GET: favGET, POST: favPOST } = await import('../app/api/me/favorites/route.ts');
const { POST: adminResetPOST } = await import('../app/api/admin/reset/route.ts');

const ITER = 100000; // 테스트는 최소 횟수로 빠르게(서버는 10만~1000만 회를 받는다)
const ORIGIN = 'https://quant.example';

function fakeDb() {
  const st = { users: [], sessions: new Map(), attempts: [], favorites: [], pepper: 'f'.repeat(64), nextId: 1, calls: [] };
  const run = (text, p) => {
    st.calls.push(text);
    const byLogin = (id) => st.users.find((u) => u.login_id === id);
    const byId = (id) => st.users.find((u) => String(u.id) === String(id));
    const newSession = (tok, uid, days = 30) => st.sessions.set(tok, { user_id: uid, expires: Date.now() + days * 864e5 });
    switch (text) {
      case SQL.salt: { const u = byLogin(p[0]); return [{ salt: u?.salt ?? null, iter: u?.kdf_iter ?? null, pepper: st.pepper }]; }
      case SQL.rateLock: return [];
      case SQL.rateClean: st.attempts = st.attempts.filter((a) => a.at > Date.now() - p[0] * 36e5); return [];
      case SQL.rateCheck: {
        const recent = (k) => st.attempts.filter((a) => a.key === k && a.at > Date.now() - p[1] * 6e4).length;
        if (p[0].some((k) => recent(k) >= p[2])) return [{ blocked: true, retry: 600, recorded: 0 }];
        for (const k of p[0]) st.attempts.push({ key: k, at: Date.now() });
        return [{ blocked: false, retry: 0, recorded: p[0].length }];
      }
      case SQL.signup: {
        if (byLogin(p[0])) return [];
        const id = st.nextId++;
        st.users.push({ id, login_id: p[0], salt: p[1], kdf_iter: p[2], key_hash: p[3], recovery_hash: p[4] });
        newSession(p[5], id);
        return [{ user_id: String(id) }];
      }
      case SQL.user: { const u = byLogin(p[0]); return u ? [{ id: String(u.id), key_hash: u.key_hash, recovery_hash: u.recovery_hash }] : []; }
      case SQL.sessionClean: for (const [k, s] of st.sessions) if (s.expires <= Date.now()) st.sessions.delete(k); return [];
      case SQL.login: { const u = byId(p[0]); if (!u || u.key_hash !== p[1]) return []; newSession(p[2], u.id); return [{ user_id: String(u.id) }]; }
      case SQL.recover: {
        const u = byId(p[0]);
        if (!u || u.recovery_hash !== p[1]) return [];
        Object.assign(u, { salt: p[2], kdf_iter: p[3], key_hash: p[4], recovery_hash: p[5] });
        for (const [k, s] of st.sessions) if (s.user_id === u.id) st.sessions.delete(k);
        newSession(p[6], u.id);
        return [{ user_id: String(u.id) }];
      }
      case SQL.session: { const s = st.sessions.get(p[0]); if (!s) return []; return [{ user_id: String(s.user_id), login_id: byId(s.user_id).login_id, live: s.expires > Date.now() }]; }
      case SQL.sessionDrop: st.sessions.delete(p[0]); return [];
      case SQL.favList: return st.favorites.filter((f) => String(f.user_id) === String(p[0])).reverse().slice(0, MAX_FAVORITES).map((f) => ({ item: f.item }));
      case SQL.favAdd: {
        for (const it of p[1]) {
          const mine = st.favorites.filter((f) => String(f.user_id) === String(p[0]));
          if (mine.length >= MAX_FAVORITES) break;
          if (!mine.some((f) => f.item === it)) st.favorites.push({ user_id: Number(p[0]), item: it });
        }
        return [];
      }
      case SQL.favDrop: st.favorites = st.favorites.filter((f) => !(String(f.user_id) === String(p[0]) && f.item === p[1])); return [];
      case ADMIN_SQL.reset: {
        const u = byLogin(p[0]);
        if (!u) return [];
        u.recovery_hash = p[1];
        for (const [k, s] of st.sessions) if (s.user_id === u.id) st.sessions.delete(k);
        return [{ id: String(u.id) }];
      }
      default: throw new Error(`모르는 문장: ${text.slice(0, 40)}`);
    }
  };
  return { st, db: { query: async (t, p) => run(t, p), tx: async (list) => list.map(([t, p]) => run(t, p)) } };
}

let F;
beforeEach(() => {
  F = fakeDb();
  setDbForTest(F.db);
});

const req = (path, body, { cookie, origin = ORIGIN, method = 'POST', type = 'application/json', ip = '192.0.2.1' } = {}) => {
  const headers = { 'cf-connecting-ip': ip };
  if (type) headers['content-type'] = type;
  if (origin) headers.origin = origin;
  if (cookie) headers.cookie = cookie;
  return new Request(ORIGIN + path, { method, headers, body: method === 'GET' ? undefined : typeof body === 'string' ? body : JSON.stringify(body) });
};
const cookieOf = (res) => (res.headers.get('set-cookie') ?? '').split(';')[0];

async function signup(loginId, password) {
  const salt = newSalt();
  const key = await deriveKey(password, salt, ITER);
  return signupPOST(req('/api/auth/signup', { loginId, salt, iter: ITER, key }));
}
async function login(loginId, password, ip) {
  const s = await (await saltPOST(req('/api/auth/salt', { loginId }))).json();
  const key = await deriveKey(password, s.salt, s.iter);
  return loginPOST(req('/api/auth/login', { loginId, key }, { ip }));
}

test('가입 → 세션 쿠키·복구 코드 한 번, 같은 아이디는 409', async () => {
  const res = await signup('FakeUser1', '가짜비밀번호1');
  assert.equal(res.status, 201);
  const body = await res.json();
  assert.deepEqual(body.user, { loginId: 'fakeuser1' });
  assert.match(body.recoveryCode, /^[A-Z2-9]{4}(-[A-Z2-9]{4}){3}$/);
  assert.match(res.headers.get('set-cookie'), /^qsid=.+HttpOnly; SameSite=Lax; .*Secure$/);
  assert.equal(res.headers.get('cache-control'), 'no-store');
  assert.equal(F.st.users[0].key_hash.length, 64);
  assert.ok(!JSON.stringify(F.st).includes('가짜비밀번호1'), '비밀번호 원문이 DB에 들어갔다');
  assert.equal((await signup('fakeuser1', '다른비밀번호2')).status, 409);
});

test('가입 입력 검사: 아이디 모양·예약어·열쇠 모양', async () => {
  const salt = newSalt();
  const key = await deriveKey('가짜비밀번호1', salt, ITER);
  const bad = async (b) => (await signupPOST(req('/api/auth/signup', b))).status;
  assert.equal(await bad({ loginId: 'ab', salt, iter: ITER, key }), 400);
  assert.equal(await bad({ loginId: 'admin', salt, iter: ITER, key }), 400);
  assert.equal(await bad({ loginId: 'fakeuser1', salt, iter: ITER, key: 'short' }), 400);
  assert.equal(await bad({ loginId: 'fakeuser1', salt: 'x', iter: ITER, key }), 400);
  assert.equal(await bad({ loginId: 'fakeuser1', salt, iter: 1000, key }), 400);
  assert.equal(await bad({ loginId: 'fakeuser1', salt, iter: ITER, password: '가짜비밀번호1' }), 400);
  assert.equal(F.st.users.length, 0);
});

test('로그인: 맞으면 세션, 틀린 비밀번호와 없는 아이디는 같은 401 문구', async () => {
  await signup('fakeuser1', '가짜비밀번호1');
  const ok = await login('fakeuser1', '가짜비밀번호1');
  assert.equal(ok.status, 200);
  assert.match(cookieOf(ok), /^qsid=/);
  const wrong = await login('fakeuser1', '틀린비밀번호');
  const none = await login('nosuchuser', '가짜비밀번호1');
  assert.equal(wrong.status, 401);
  assert.equal(none.status, 401);
  assert.deepEqual(await wrong.json(), await none.json());
});

test('없는 아이디의 salt도 늘 같은 모양·같은 값(있는지 알 수 없게)', async () => {
  await signup('fakeuser1', '가짜비밀번호1');
  const a = await (await saltPOST(req('/api/auth/salt', { loginId: 'nosuchuser' }))).json();
  const b = await (await saltPOST(req('/api/auth/salt', { loginId: 'nosuchuser' }))).json();
  const real = await (await saltPOST(req('/api/auth/salt', { loginId: 'fakeuser1' }))).json();
  assert.deepEqual(a, b);
  assert.deepEqual(Object.keys(a).sort(), Object.keys(real).sort());
  assert.match(a.salt, /^[A-Za-z0-9_-]{22}$/);
  assert.equal(a.iter, 600000);
  assert.equal(real.iter, ITER);
});

test('시도 제한: 같은 아이디 10번 넘게 틀리면 429(맞는 비밀번호도), 다른 아이디는 그대로', async () => {
  await signup('fakeuser1', '가짜비밀번호1');
  await signup('fakeuser2', '가짜비밀번호2');
  F.st.attempts = [];
  for (let i = 0; i < RATE.max; i++) assert.equal((await login('fakeuser1', '틀린비밀번호', `198.51.100.${i}`)).status, 401);
  const blocked = await login('fakeuser1', '가짜비밀번호1', '198.51.100.99');
  assert.equal(blocked.status, 429);
  assert.equal(blocked.headers.get('retry-after'), '600');
  assert.equal((await login('fakeuser2', '가짜비밀번호2', '198.51.100.50')).status, 200);
});

test('내 정보·로그아웃: 쿠키로 사람을 알아보고, 로그아웃하면 그 세션은 끝', async () => {
  const c = cookieOf(await signup('fakeuser1', '가짜비밀번호1'));
  assert.deepEqual(await (await meGET(req('/api/auth/me', null, { method: 'GET', cookie: c }))).json(), { user: { loginId: 'fakeuser1', admin: false } });
  assert.deepEqual(await (await meGET(req('/api/auth/me', null, { method: 'GET' }))).json(), { user: null });
  const out = await logoutPOST(req('/api/auth/logout', {}, { cookie: c }));
  assert.equal(out.status, 200);
  assert.match(out.headers.get('set-cookie'), /Max-Age=0/);
  assert.deepEqual(await (await meGET(req('/api/auth/me', null, { method: 'GET', cookie: c }))).json(), { user: null });
});

test('관리자 표시는 서버 설정 ADMIN_LOGIN_IDS로만', async () => {
  const c = cookieOf(await signup('fakeboss', '가짜비밀번호1'));
  const before = process.env.ADMIN_LOGIN_IDS;
  process.env.ADMIN_LOGIN_IDS = 'fakeboss';
  try {
    assert.equal((await (await meGET(req('/api/auth/me', null, { method: 'GET', cookie: c }))).json()).user.admin, true);
    // 오른쪽 위 아이콘의 관리자 점도 같은 설정으로만 켜진다
    assert.equal((await (await favGET(req('/api/me/favorites', null, { method: 'GET', cookie: c }))).json()).admin, true);
    process.env.ADMIN_LOGIN_IDS = 'someoneelse';
    assert.equal((await (await favGET(req('/api/me/favorites', null, { method: 'GET', cookie: c }))).json()).admin, false);
    assert.equal((await (await meGET(req('/api/auth/me', null, { method: 'GET', cookie: c }))).json()).user.admin, false);
  } finally {
    if (before === undefined) delete process.env.ADMIN_LOGIN_IDS;
    else process.env.ADMIN_LOGIN_IDS = before;
  }
});

test('복구: 맞는 코드면 새 비밀번호로 로그인되고 옛 비밀번호·옛 세션·같은 코드는 안 된다', async () => {
  const first = await signup('fakeuser1', '가짜비밀번호1');
  const oldCookie = cookieOf(first);
  const { recoveryCode } = await first.json();
  const salt = newSalt();
  const key = await deriveKey('새가짜비밀번호', salt, ITER);
  const res = await recoverPOST(req('/api/auth/recover', { loginId: 'fakeuser1', recoveryCode: recoveryCode.toLowerCase(), salt, iter: ITER, key }));
  assert.equal(res.status, 200);
  const body = await res.json();
  assert.notEqual(body.recoveryCode, recoveryCode);
  assert.deepEqual(await (await meGET(req('/api/auth/me', null, { method: 'GET', cookie: oldCookie }))).json(), { user: null });
  assert.equal((await login('fakeuser1', '가짜비밀번호1')).status, 401);
  assert.equal((await login('fakeuser1', '새가짜비밀번호')).status, 200);
  const again = await recoverPOST(req('/api/auth/recover', { loginId: 'fakeuser1', recoveryCode, salt, iter: ITER, key }));
  assert.equal(again.status, 401);
});

test('즐겨찾기: 로그인해야 쓰고, 더하기·빼기·중복·모양 검사, 사람마다 따로', async () => {
  const c1 = cookieOf(await signup('fakeuser1', '가짜비밀번호1'));
  const c2 = cookieOf(await signup('fakeuser2', '가짜비밀번호2'));
  // 로그아웃 상태 GET은 200(모든 화면이 부른다 — 401이면 브라우저 페이지 오류, screens 검사 실패)
  const out = await favGET(req('/api/me/favorites', null, { method: 'GET' }));
  assert.equal(out.status, 200);
  assert.deepEqual(await out.json(), { signedIn: false, admin: false, items: null });
  assert.equal((await favPOST(req('/api/me/favorites', { add: ['US:XLK'] }))).status, 401);
  let r = await favPOST(req('/api/me/favorites', { add: ['US:XLK', 'KR:TEST01', 'US:XLK'] }, { cookie: c1 }));
  assert.deepEqual((await r.json()).items.sort(), ['KR:TEST01', 'US:XLK']);
  r = await favPOST(req('/api/me/favorites', { drop: 'US:XLK' }, { cookie: c1 }));
  assert.deepEqual((await r.json()).items, ['KR:TEST01']);
  assert.equal((await favPOST(req('/api/me/favorites', { add: ['bad'] }, { cookie: c1 }))).status, 400);
  assert.equal((await favPOST(req('/api/me/favorites', { drop: 'XX:1' }, { cookie: c1 }))).status, 400);
  assert.deepEqual(await (await favGET(req('/api/me/favorites', null, { method: 'GET', cookie: c2 }))).json(), { signedIn: true, admin: false, items: [] });
});

test('같은 출처·JSON만: 다른 사이트 Origin은 403(DB에 닿지 않음), 형식이 틀리면 415·400', async () => {
  const r = await loginPOST(req('/api/auth/login', { loginId: 'fakeuser1', key: 'a'.repeat(43) }, { origin: 'https://evil.example' }));
  assert.equal(r.status, 403);
  assert.equal(F.st.calls.length, 0);
  assert.equal((await loginPOST(req('/api/auth/login', 'loginId=fakeuser1', { type: 'application/x-www-form-urlencoded' }))).status, 415);
  assert.equal((await loginPOST(req('/api/auth/login', '[1]'))).status, 400);
  assert.equal((await loginPOST(req('/api/auth/login', 'x'.repeat(9000)))).status, 413);
});

test('쿠키 없는 요청은 DB에 닿지 않는다(로그인 안 한 사람이 화면을 열 때 비용 없음)', async () => {
  await meGET(req('/api/auth/me', null, { method: 'GET' }));
  await favGET(req('/api/me/favorites', null, { method: 'GET' }));
  await logoutPOST(req('/api/auth/logout', {}));
  assert.equal(F.st.calls.length, 0);
});

test('DB 설정이 없으면 503(오류 내용은 감춤)', async () => {
  setDbForTest(null);
  const before = process.env.DATABASE_URL;
  delete process.env.DATABASE_URL;
  try {
    const r = await saltPOST(req('/api/auth/salt', { loginId: 'fakeuser1' }));
    assert.equal(r.status, 503);
    assert.doesNotMatch(JSON.stringify(await r.json()), /DATABASE_URL/);
  } finally {
    if (before !== undefined) process.env.DATABASE_URL = before;
  }
});

test('관리자 복구 코드 새로 만들기: 관리자만(아니면 404), 새 코드로 복구되고 그 회원의 로그인은 풀린다', async () => {
  const prev = process.env.ADMIN_LOGIN_IDS;
  process.env.ADMIN_LOGIN_IDS = 'fakeadmin';
  try {
    const admin = cookieOf(await signup('fakeadmin', '가짜관리자비번1'));
    const userRes = await signup('fakeuser1', '가짜비밀번호1');
    const userCookie = cookieOf(userRes);
    const oldCode = (await userRes.json()).recoveryCode;
    const reset = (body, cookie, opts = {}) => adminResetPOST(req('/api/admin/reset', body, { cookie, ...opts }));

    assert.equal((await reset({ loginId: 'fakeuser1' })).status, 404, '로그인 안 함');
    assert.equal((await reset({ loginId: 'fakeuser1' }, userCookie)).status, 404, '관리자 아님');
    assert.equal((await reset({ loginId: 'fakeuser1' }, admin, { origin: 'https://evil.example' })).status, 403, '다른 사이트');
    assert.equal((await reset({ loginId: 'x' }, admin)).status, 400);
    assert.equal((await reset({ loginId: 'nobody99' }, admin)).status, 404);

    const res = await reset({ loginId: 'FakeUser1' }, admin);
    assert.equal(res.status, 200);
    assert.equal(res.headers.get('cache-control'), 'no-store');
    const { loginId, recoveryCode } = await res.json();
    assert.equal(loginId, 'fakeuser1');
    assert.match(recoveryCode, /^[A-Z2-9]{4}(-[A-Z2-9]{4}){3}$/);
    assert.ok(!JSON.stringify(F.st).includes(recoveryCode), '복구 코드 원문이 DB에 들어갔다');
    assert.equal((await (await meGET(req('/api/auth/me', null, { method: 'GET', cookie: userCookie }))).json()).user, null, '그 회원 로그인이 풀린다');

    const recoverWith = async (code) => {
      const salt = newSalt();
      const key = await deriveKey('새가짜비밀번호2', salt, ITER);
      return recoverPOST(req('/api/auth/recover', { loginId: 'fakeuser1', recoveryCode: code, salt, iter: ITER, key }, { ip: '192.0.2.9' }));
    };
    assert.equal((await recoverWith(oldCode)).status, 401, '옛 복구 코드는 못 쓴다');
    assert.equal((await recoverWith(recoveryCode)).status, 200, '새 코드로 비밀번호를 다시 정한다');
    assert.equal((await login('fakeuser1', '새가짜비밀번호2', '192.0.2.10')).status, 200);
  } finally {
    if (prev === undefined) delete process.env.ADMIN_LOGIN_IDS; else process.env.ADMIN_LOGIN_IDS = prev;
  }
});

