// 로그인 순수 함수(lib/auth/core.ts·shared.ts·kdf.ts)와 SQL 한 벌 비교. 가짜 아이디·값만 쓰고 인터넷·DB를 쓰지 않는다.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
// 'server-only'는 Next 서버 번들에서만 빈 모듈이다. 노드 테스트에서는 같은 빈 모듈로 바꿔 서버 전용 파일을 불러온다.
import { register } from 'node:module';
register('data:text/javascript,export async function resolve(s, c, n) { return s === "server-only" ? { url: "data:text/javascript,", shortCircuit: true } : n(s, c); }');

const {
  KDF_ITER, attemptKeys, clearSessionCookie, clientAddress, fakeSalt, generateRecoveryCode, isAdminLoginId, isItem, isIter,
  isKey, isSalt, keyHash, normalizeLoginId, normalizeRecoveryCode, readSessionToken, recoveryHash, safeNext, sameHash,
  sessionCookie, newSessionToken, sessionTokenHash, validateLoginId,
} = await import('../lib/auth/core.ts');
const { b64urlDecode, b64urlEncode, deriveKey, newSalt } = await import('../lib/auth/kdf.ts');
const { SQL, ADMIN_SQL } = await import('../lib/auth/sql.ts');
const { GROUP_NAME, daysLeft, itemLink, kstShort } = await import('../lib/adminView.ts');
const { mergeWatch } = await import('../lib/watch.ts');

const read = (p) => readFileSync(fileURLToPath(new URL(p, import.meta.url)), 'utf8');
const squash = (s) => s.replace(/\s+/g, ' ').trim();

test('아이디: 소문자로 맞추고 모양·예약어를 막는다', () => {
  assert.equal(normalizeLoginId('  FakeUser1 '), 'fakeuser1');
  assert.deepEqual(validateLoginId('FakeUser1'), { ok: true, value: 'fakeuser1' });
  assert.equal(validateLoginId('').ok, false);
  assert.equal(validateLoginId('abc').ok, false);
  assert.equal(validateLoginId('a'.repeat(21)).ok, false);
  assert.equal(validateLoginId('fake_user').ok, false);
  assert.equal(validateLoginId('admin').ok, false);
  assert.equal(validateLoginId('admin2').ok, false);
  assert.equal(validateLoginId('rootbeer').ok, false);
});

test('관리자: 서버 설정에 든 아이디만, 설정이 없으면 아무도 아니다', () => {
  assert.equal(isAdminLoginId('fakeboss', 'fakeboss'), true);
  assert.equal(isAdminLoginId('fakeboss', ' other , FAKEBOSS '), true);
  assert.equal(isAdminLoginId('fakeuser1', 'fakeboss'), false);
  assert.equal(isAdminLoginId('fakeboss', ''), false);
  assert.equal(isAdminLoginId('fakeboss', undefined), false);
  assert.equal(isAdminLoginId('', 'fakeboss'), false);
});

test('브라우저 열쇠: 같은 비밀번호·salt·횟수면 같은 43자, 하나라도 다르면 다르다', async () => {
  const salt = 'AAAAAAAAAAAAAAAAAAAAAA';
  const a = await deriveKey('가짜비밀번호1', salt, 100000);
  assert.ok(isKey(a));
  assert.equal(a, await deriveKey('가짜비밀번호1', salt, 100000));
  assert.notEqual(a, await deriveKey('가짜비밀번호2', salt, 100000));
  assert.notEqual(a, await deriveKey('가짜비밀번호1', 'BBBBBBBBBBBBBBBBBBBBBB', 100000));
  assert.notEqual(a, await deriveKey('가짜비밀번호1', salt, 100001));
  // 한글 조합 방식이 달라도(NFD) 같은 열쇠
  assert.equal(await deriveKey('가짜'.normalize('NFD'), salt, 100000), await deriveKey('가짜', salt, 100000));
});

test('브라우저 열쇠: 알려진 PBKDF2-SHA256 값과 같다(노드 crypto로 계산)', async () => {
  const { pbkdf2Sync } = await import('node:crypto');
  const salt = newSalt();
  assert.ok(isSalt(salt));
  const want = pbkdf2Sync('fake-password', Buffer.from(b64urlDecode(salt)), 100000, 32, 'sha256').toString('base64url');
  assert.equal(await deriveKey('fake-password', salt, 100000), want);
});

test('base64url 왕복', () => {
  const bytes = new Uint8Array([0, 1, 250, 251, 252, 253, 254, 255, 62, 63]);
  assert.deepEqual([...b64urlDecode(b64urlEncode(bytes))], [...bytes]);
  assert.match(b64urlEncode(bytes), /^[A-Za-z0-9_-]+$/);
});

test('모양 검사: 열쇠·salt·횟수', () => {
  assert.equal(isKey('a'.repeat(43)), true);
  assert.equal(isKey('a'.repeat(42)), false);
  assert.equal(isKey('a'.repeat(42) + '='), false);
  assert.equal(isSalt('A'.repeat(22)), true);
  assert.equal(isSalt('A'.repeat(23)), false);
  assert.equal(isIter(KDF_ITER), true);
  assert.equal(isIter(99999), false);
  assert.equal(isIter(600000.5), false);
  assert.equal(isIter('600000'), false);
});

test('열쇠 해시·같은지 비교', () => {
  const k = 'a'.repeat(43);
  assert.match(keyHash(k), /^[0-9a-f]{64}$/);
  assert.notEqual(keyHash(k), keyHash('b'.repeat(43)));
  assert.equal(sameHash(keyHash(k), keyHash(k)), true);
  assert.equal(sameHash(keyHash(k), keyHash('b'.repeat(43))), false);
  assert.equal(sameHash('', ''), false);
  assert.equal(sameHash('ab', 'abc'), false);
  assert.equal(sameHash(null, 'ab'), false);
});

test('없는 아이디 salt: 아이디마다 늘 같고, 서버 비밀값이 다르면 다르다', () => {
  const p = 'f'.repeat(64);
  assert.equal(fakeSalt(p, 'nosuchuser'), fakeSalt(p, 'nosuchuser'));
  assert.notEqual(fakeSalt(p, 'nosuchuser'), fakeSalt(p, 'nosuchuser2'));
  assert.notEqual(fakeSalt(p, 'nosuchuser'), fakeSalt('e'.repeat(64), 'nosuchuser'));
  assert.ok(isSalt(fakeSalt(p, 'nosuchuser')));
});

test('복구 코드: 4자씩 네 묶음, 헷갈리는 글자 없음, 대소문자·하이픈·공백을 정리', () => {
  for (let i = 0; i < 50; i++) {
    const c = generateRecoveryCode();
    assert.match(c, /^[A-HJ-NP-Z2-9]{4}(-[A-HJ-NP-Z2-9]{4}){3}$/);
    assert.equal(normalizeRecoveryCode(c), c.replace(/-/g, ''));
  }
  assert.equal(normalizeRecoveryCode('abcd efgh-jkLM npqr'), 'ABCDEFGHJKLMNPQR');
  assert.equal(normalizeRecoveryCode('ABCD-EFGH-JKLM-NPQ0'), null); // 0은 안 씀
  assert.equal(normalizeRecoveryCode('ABCD'), null);
  assert.equal(normalizeRecoveryCode(123), null);
  assert.notEqual(recoveryHash('fakeuser1', 'ABCDEFGHJKLMNPQR'), recoveryHash('fakeuser2', 'ABCDEFGHJKLMNPQR'));
});

test('세션 쿠키: 이름 qsid, HttpOnly·SameSite=Lax·30일, https면 Secure', () => {
  const t = newSessionToken();
  const c = sessionCookie(t, 'https://example.com/api/auth/login');
  assert.match(c, /^qsid=[A-Za-z0-9_-]{43}; Path=\/; HttpOnly; SameSite=Lax; Max-Age=2592000; Secure$/);
  assert.doesNotMatch(sessionCookie(t, 'http://localhost:3000/api/auth/login'), /Secure/);
  assert.match(clearSessionCookie('https://example.com/'), /^qsid=; .*Max-Age=0/);
  assert.throws(() => sessionCookie('short', 'https://example.com/'));
  assert.equal(readSessionToken(`a=1; qsid=${t}; b=2`), t);
  assert.equal(readSessionToken('qsid=bad'), null);
  assert.equal(readSessionToken(''), null);
  assert.equal(readSessionToken(null), null);
  assert.notEqual(sessionTokenHash(t), t);
});

test('시도 제한 키: Cloudflare 접속 주소를 먼저, 없으면 x-forwarded-for, 둘 다 없으면 아이디 키만', () => {
  const h = (o) => new Headers(o);
  assert.equal(clientAddress(h({ 'cf-connecting-ip': '192.0.2.1', 'x-forwarded-for': '198.51.100.9' })), '192.0.2.1');
  assert.equal(clientAddress(h({ 'x-forwarded-for': '198.51.100.9, 10.0.0.1' })), '198.51.100.9');
  assert.equal(clientAddress(h({})), null);
  assert.deepEqual(attemptKeys('fakeuser1', null), ['id:fakeuser1']);
  assert.deepEqual(attemptKeys('fakeuser1', '192.0.2.1'), ['id:fakeuser1', 'ip:192.0.2.1']);
});

test('즐겨찾기 항목 모양', () => {
  for (const ok of ['US:XLK', 'KR:TEST01', 'W:EWJ', 'Q:vix', 'US:BRK.B', 'Q:us10y']) assert.equal(isItem(ok), true, ok);
  for (const bad of ['XLK', 'XX:XLK', 'US:', 'US:a b', `US:${'A'.repeat(25)}`, 1, null]) assert.equal(isItem(bad), false, String(bad));
});

test('이동 주소는 같은 사이트 경로만', () => {
  assert.equal(safeNext('/trend?x=1'), '/trend?x=1');
  for (const bad of ['https://evil.example/', '//evil.example', '/\\evil', 'javascript:alert(1)', '', undefined, '/..//evil']) {
    assert.equal(safeNext(bad), '/', String(bad));
  }
});

test('관심 종목 합치기: 계정 순서 먼저, 이 기기에만 있던 것은 뒤에 더하고 계정에도 보낸다, 50개까지', () => {
  assert.deepEqual(mergeWatch(['US:XLK', 'Q:vix'], ['KR:TEST01', 'US:XLK']), { merged: ['US:XLK', 'Q:vix', 'KR:TEST01'], toAdd: ['KR:TEST01'] });
  assert.deepEqual(mergeWatch([], []), { merged: [], toAdd: [] });
  const many = Array.from({ length: 49 }, (_, i) => `US:FAKE${i}`);
  assert.deepEqual(mergeWatch(many, ['KR:TEST01', 'KR:TEST02']).toAdd, ['KR:TEST01']);
});

for (const [label, path, prefix, consts] of [
  ['95_accounts', './db/95_accounts.test.sql', 'auth', SQL], ['96_admin', './db/96_admin.test.sql', 'admin', ADMIN_SQL],
]) test(`SQL 한 벌: tests/db/${label}의 prepare 문장이 lib/auth/sql.ts 상수와 글자 그대로 같다`, () => {
  const file = read(path);
  for (const [name, text] of Object.entries(consts)) {
    const head = `prepare ${prefix}_${name} as\n`;
    const at = file.indexOf(head);
    assert.ok(at >= 0, `${name} 문장이 없다`);
    assert.equal(file.indexOf(head, at + 1), -1, `${name} 문장이 두 번 있다`);
    const end = file.indexOf(';', at + head.length);
    assert.equal(squash(file.slice(at + head.length, end)), squash(text), `${name} 문장이 다르다`);
  }
});

test('마이그레이션: 비밀번호·토큰 원문 열이 없고, 즐겨찾기 모양 규칙이 코드와 같다', () => {
  const sql = read('../db/migrations/0011_accounts.sql');
  assert.doesNotMatch(sql, /\bpassword\s+text/i);
  assert.doesNotMatch(sql, /\btoken\s+text/i);
  assert.ok(sql.includes("check (item ~ '^(US|KR|W|Q):[A-Za-z0-9._^-]{1,24}$')"));
  assert.ok(sql.includes("check (login_id ~ '^[a-z0-9]{4,20}$')"));
});

test('관리자 화면 글자: 종목 링크·한국 시간·남은 날수', () => {
  assert.deepEqual(itemLink('US:XLK'), { code: 'XLK', href: '/stock/XLK?m=US' });
  assert.deepEqual(itemLink('KR:TEST01'), { code: 'TEST01', href: '/stock/TEST01?m=KR' });
  assert.deepEqual(itemLink('Q:vix'), { code: 'vix', href: '/indicator/vix' });
  assert.equal(kstShort('2026-12-13 15:20:00.123+00'), '12.14 00:20');
  assert.equal(kstShort('2026-12-13 01:05:00+09'), '12.13 01:05');
  assert.equal(kstShort('2026-12-10'), '12.10');
  assert.equal(kstShort(null), '—');
  assert.equal(kstShort('아무거나'), '—');
  assert.equal(daysLeft(0, 15), 0);
  assert.equal(daysLeft(16, 15), 2);
  assert.equal(daysLeft(5, 0), null);
});

test('관리자 화면 묶음 이름이 quant/events.py GROUP_NAME과 같다', () => {
  const py = read('../quant/events.py').match(/^GROUP_NAME = (\{.*\})$/m);
  assert.ok(py, 'GROUP_NAME 줄을 못 찾음');
  assert.deepEqual(GROUP_NAME, JSON.parse(py[1]));
});

