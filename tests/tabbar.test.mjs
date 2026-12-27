// 아래 탭 구성과 내 정보 아이콘. 사용자 결정(2026-12-18): 내 정보는 탭이 아니라 오른쪽 위 아이콘.
// 누가 탭에 내 정보를 다시 넣거나, 아이콘을 빼먹으면 여기서 실패한다.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const read = (p) => readFileSync(new URL(`../${p}`, import.meta.url), 'utf8');
const ui = read('components/ui.tsx');

/** TabBar가 쓰는 TABS 목록에서 [href, label] 쌍을 뽑는다. */
function tabs(src) {
  const m = src.match(/export const TABS = \[([\s\S]*?)\] as const;/);
  assert.ok(m, 'components/ui.tsx에 TABS 목록이 없다');
  return [...m[1].matchAll(/href: '([^']+)', label: '([^']+)'/g)].map((r) => [r[1], r[2]]);
}

test('아래 탭은 시장·투자 두 칸이고 내 정보는 없다', () => {
  assert.deepEqual(tabs(ui), [['/', '시장'], ['/invest', '투자']]);
  const start = ui.indexOf('export function TabBar');
  const bar = ui.slice(start, ui.indexOf('\n}\n', start)); // TabBar 함수 본문만
  assert.doesNotMatch(bar, /\/me|내 정보/, 'TabBar 안에 내 정보 링크가 다시 들어왔다');
  assert.match(read('app/globals.css'), /\.tabbar > div \{[^}]*grid-template-columns:repeat\(2,1fr\)/, '탭 칸 수(CSS)가 TABS 수와 다르다');
});

test('내 정보 아이콘은 /me로 가고 이름이 붙어 있다', () => {
  const icon = read('components/AccountLink.tsx');
  assert.match(icon, /href="\/me"/);
  assert.match(icon, /aria-label=\{label\}/, '화면 읽기 프로그램용 이름이 없다');
  assert.match(icon, /'내 정보 \(관리자\)' : '내 정보'/);
});

// 사용자 요청(2026-12-18): 관리자로 로그인했을 때만 아이콘에 점, 내 정보에 '관리자' 표시와 관리자 화면 버튼.
test('관리자 표시는 관리자일 때만 그린다(아이콘 점·내 정보 표시·관리자 화면 버튼)', () => {
  const icon = read('components/AccountLink.tsx');
  assert.match(icon, /\{admin && <span className="acct-admin"/, '아이콘 점이 관리자 조건 밖에 있다');
  assert.equal(icon.match(/className="acct-admin"/g).length, 1, '관리자 점이 조건 없이 한 번 더 그려진다');
  assert.match(icon, /isAdmin\(\)/, '아이콘이 로그인 확인 결과(isAdmin)를 읽지 않는다');
  const me = read('app/me/page.tsx');
  assert.match(me, /admin: isAdminLoginId\(s\.loginId\)/, '내 정보가 서버 설정으로 관리자 여부를 정하지 않는다');
  assert.match(me, /\{user\.admin && <span className="tag ok">관리자<\/span>\}/, "'관리자' 표시가 없거나 조건 밖에 있다");
  assert.match(me, /\{user\.admin && <Link href="\/admin"/, '관리자 화면 버튼이 없거나 조건 밖에 있다');
  assert.equal(me.match(/href="\/admin"/g).length, 1);
  assert.match(read('app/globals.css'), /\.acct-admin \{[^}]*position:absolute/, '관리자 점 모양(CSS)이 없다');
});

test('로그인 확인 응답 읽기: 관리자 점은 로그인했고 서버가 admin:true라고 할 때만', async () => {
  const { accountState } = await import('../lib/watch.ts');
  assert.deepEqual(accountState({ signedIn: true, admin: true, items: ['US:XLK'] }), { items: ['US:XLK'], admin: true });
  assert.deepEqual(accountState({ signedIn: true, admin: false, items: [] }), { items: [], admin: false });
  assert.deepEqual(accountState({ signedIn: true, items: null }), { items: [], admin: false });
  assert.deepEqual(accountState({ signedIn: false, admin: true, items: null }), { items: null, admin: false });
  assert.deepEqual(accountState({ signedIn: true, admin: 'true', items: [] }), { items: [], admin: false });
  assert.deepEqual(accountState(null), { items: null, admin: false });
});

test('시장(오늘·트렌드)·투자 화면 제목 줄에 내 정보 아이콘이 있다', () => {
  for (const f of ['app/page.tsx', 'app/trend/page.tsx', 'app/invest/page.tsx']) {
    const src = read(f);
    assert.match(src, /<AccountLink \/>/, `${f}에 내 정보 아이콘이 없다`);
    assert.ok(src.indexOf('<AccountLink />') < src.indexOf('<TabBar'), `${f}: 아이콘은 위쪽 제목 줄에 있어야 한다`);
  }
});

test('어느 화면도 없어진 탭 이름(me)으로 TabBar를 켜지 않는다', () => {
  for (const f of ['app/page.tsx', 'app/trend/page.tsx', 'app/invest/page.tsx', 'app/lab/page.tsx', 'app/me/page.tsx']) {
    assert.doesNotMatch(read(f), /<TabBar on="me"/, f);
  }
  assert.match(read('app/me/page.tsx'), /<Back href="\/" label="시장" \/>/, '내 정보 화면에 돌아갈 길이 없다');
});
