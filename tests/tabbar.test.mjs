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
  const icon = ui.slice(ui.indexOf('export function AccountLink'));
  assert.match(icon, /href="\/me"/);
  assert.match(icon, /aria-label="내 정보"/, '화면 읽기 프로그램용 이름이 없다');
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
