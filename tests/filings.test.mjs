// 종목 상세 최근 공시(lib/filingsView.ts 순수 함수·상수 SQL). 가짜 종목·접수번호·고정 날짜만 쓴다(인터넷·DB 없음).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import {
  RECENT_FILINGS_SQL, FILINGS_COVERED_SQL, FILINGS_DAYS, FILINGS_LIMIT,
  filingsSource, filedDay, kindLabel, filingLink, toFilings, decideFilings, sinceIso,
} from '../lib/filingsView.ts';

const read = (p) => readFileSync(fileURLToPath(new URL(p, import.meta.url)), 'utf8');
const squash = (s) => s.replace(/\s+/g, ' ').trim();
const noComments = (s) => s.split('\n').filter((l) => !l.trim().startsWith('--')).join('\n');
/** $n을 한 번에 치환한다($1이 $10을 건드리지 않게) */
const fill = (sql, vals) => sql.replace(/\$(\d+)/g, (_, n) => vals[Number(n) - 1]);

const row = (o = {}) => ({
  receipt_no: '20300110000001', market: 'KR', code: 'TEST01', kind: '주요사항',
  title: '가짜종목A 주요사항보고서', filed_at: '2030-01-10T14:59:59Z', ...o,
});

test('상수: 90일·10건', () => {
  assert.equal(FILINGS_DAYS, 90);
  assert.equal(FILINGS_LIMIT, 10);
});

test('filedDay: 시장 시간대 기준 접수일', () => {
  assert.equal(filedDay('KR', '2030-01-10T14:59:59Z'), '2030-01-10');
  assert.equal(filedDay('KR', '2030-01-10T15:00:00Z'), '2030-01-11');
  assert.equal(filedDay('US', '2030-01-11T04:59:59Z'), '2030-01-10'); // 겨울(EST, UTC−5)
  assert.equal(filedDay('US', '2030-07-11T03:59:59Z'), '2030-07-10'); // 여름(EDT, UTC−4)
  assert.equal(filedDay('KR', 'not-a-date'), null);
  assert.equal(filedDay('KR', ''), null);
  assert.equal(filedDay('JP', '2030-01-10T14:59:59Z'), null);
});

test('filingsSource', () => {
  assert.equal(filingsSource('KR'), 'opendart_filings');
  assert.equal(filingsSource('US'), 'sec_filings');
  assert.equal(filingsSource('JP'), null);
  assert.equal(filingsSource(''), null);
});

test('kindLabel: 한국 그대로, 미국 이름·정정·모르는 서식', () => {
  assert.equal(kindLabel('KR', '주요사항'), '주요사항');
  assert.equal(kindLabel('KR', ''), '공시');
  assert.equal(kindLabel('KR', null), '공시');
  assert.equal(kindLabel('US', '10-K'), '연간 보고');
  assert.equal(kindLabel('US', '10-Q'), '분기 보고');
  assert.equal(kindLabel('US', '8-K'), '수시 보고');
  assert.equal(kindLabel('US', '6-K'), '해외 기업 수시 보고');
  assert.equal(kindLabel('US', '20-F'), '해외 기업 연간 보고');
  assert.equal(kindLabel('US', '10-K/A'), '연간 보고 정정');
  assert.equal(kindLabel('US', '8-K/A'), '수시 보고 정정');
  assert.equal(kindLabel('US', 'S-1'), 'S-1');
  assert.equal(kindLabel('US', 'S-1/A'), 'S-1/A');
});

test('filingLink: 정상 링크와 null 경우', () => {
  assert.equal(filingLink('KR', '20300110000001', 'TEST01', '주요사항'), 'https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20300110000001');
  assert.equal(filingLink('KR', '2030011000000', 'TEST01', '주요사항'), null); // 13자리
  assert.equal(filingLink('KR', '2030011000000A', 'TEST01', '주요사항'), null);
  assert.equal(filingLink('KR', null, 'TEST01', '주요사항'), null);
  assert.equal(filingLink('US', '0000000000-30-000001', 'FAKEA', '10-K/A'),
    'https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=FAKEA&type=10-K%2FA&dateb=&owner=include&count=40');
  assert.equal(filingLink('US', '0000000000-30-000001', 'javascript:alert(1)', '8-K'), null);
  assert.equal(filingLink('US', '0000000000-30-000001', 'fakea', '8-K'), null);
  assert.equal(filingLink('US', '0000000000-30-000001', 'FAKEA/../X', '8-K'), null);
  assert.equal(filingLink('US', '0000000000-30-000001', '', '8-K'), null);
  assert.equal(filingLink('JP', '20300110000001', 'TEST01', '8-K'), null);
  const links = [
    filingLink('KR', '20300110000001', 'TEST01', '정기'),
    filingLink('US', 'x', 'FAKEA', '8-K'),
    filingLink('US', 'x', 'FAKE.B', '10-Q'),
    filingLink('US', 'x', 'FAKEA', '"><script>'),
  ];
  for (const l of links) {
    assert.ok(l && (l.startsWith('https://dart.fss.or.kr/') || l.startsWith('https://www.sec.gov/')), '고정 호스트만');
    assert.ok(!/[<>"'\s]/.test(l), '링크에 위험 글자가 없어야 한다');
  }
});

test('toFilings: DB 형식 문자열 입력과 항목 모양', () => {
  const [f] = toFilings('KR', [row()]);
  assert.deepEqual(f, {
    id: '20300110000001', day: '2030-01-10', kind: '주요사항', label: '주요사항', title: '가짜종목A 주요사항보고서',
    url: 'https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20300110000001',
  });
  const [u] = toFilings('US', [row({ receipt_no: '0000000000-30-000001', market: 'US', code: 'FAKEA', kind: '10-Q', title: '10-Q 가짜 분기 보고서', filed_at: '2030-01-11T04:59:59Z' })]);
  assert.equal(u.day, '2030-01-10');
  assert.equal(u.label, '분기 보고');
  assert.ok(u.url.startsWith('https://www.sec.gov/'));
});

test('toFilings: 버림 규칙·10개 제한·120자 자르기', () => {
  const rows = [
    row({ receipt_no: '20300110000002', title: '   ' }),
    row({ receipt_no: '20300110000003', title: null }),
    row({ receipt_no: '20300110000004', filed_at: 'bad' }),
    row({ receipt_no: '20300110000005', market: 'US' }),
    row({ receipt_no: '20300110000006', title: '  가짜종목A \n  정정   공시 ' }),
  ];
  const out = toFilings('KR', rows);
  assert.deepEqual(out.map((f) => f.id), ['20300110000006']);
  assert.equal(out[0].title, '가짜종목A 정정 공시');

  const many = Array.from({ length: 15 }, (_, i) => row({ receipt_no: `203001100000${String(i + 10)}` }));
  assert.equal(toFilings('KR', many).length, 10);

  const long = toFilings('KR', [row({ title: '가'.repeat(200) })]);
  assert.equal(long[0].title.length, 120);
  assert.equal(toFilings('KR', []).length, 0);
});

test('decideFilings: 수집 기록이 없으면 null', () => {
  const item = toFilings('KR', [row()])[0];
  assert.equal(decideFilings(false, []), null);
  assert.deepEqual(decideFilings(true, []), []);
  assert.equal(decideFilings(false, [item]), null);
  assert.deepEqual(decideFilings(true, [item]), [item]);
});

test('sinceIso', () => {
  assert.equal(sinceIso(new Date('2030-04-01T00:00:00Z'), 90), '2030-01-01T00:00:00.000Z');
  assert.equal(sinceIso(new Date('2030-01-10T12:00:00Z'), 1), '2030-01-09T12:00:00.000Z');
});

test('SQL 한 벌: tests/db/70 복사본이 상수 문장과 같다', () => {
  const db = squash(noComments(read('./db/70_recent_filings.test.sql')));
  const recent = squash(noComments(fill(RECENT_FILINGS_SQL, ["'KR'", "'TEST01'", "'2030-01-01T00:00:00Z'", '10'])));
  const covered = squash(noComments(fill(FILINGS_COVERED_SQL, ["'FAKE_FILINGS_SRC'", "'2030-01-01T00:00:00Z'"])));
  assert.ok(recent.length > 100 && db.includes(recent), 'RECENT_FILINGS_SQL 복사본이 다르다');
  assert.ok(covered.length > 80 && db.includes(covered), 'FILINGS_COVERED_SQL 복사본이 다르다');
  assert.ok(!/\$\d/.test(recent) && !/\$\d/.test(covered));
  for (const q of [RECENT_FILINGS_SQL, FILINGS_COVERED_SQL]) assert.ok(!/now\(\)/i.test(q));
  assert.ok(RECENT_FILINGS_SQL.includes(`to_char(filed_at at time zone 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"')`));
  assert.ok(!RECENT_FILINGS_SQL.includes('::text'));
  assert.ok(RECENT_FILINGS_SQL.includes('$4') && FILINGS_COVERED_SQL.includes('$2'));
});

test('모듈 경계: filings.ts는 server-only·상수 실행, filingsView.ts는 env 없음', () => {
  const view = read('../lib/filingsView.ts');
  const srv = read('../lib/filings.ts');
  assert.ok(!view.includes('server-only') && !view.includes('process.env'));
  assert.ok(srv.trimStart().startsWith("import 'server-only';"));
  assert.ok(srv.includes('sql.query(FILINGS_COVERED_SQL, [source, since])'));
  assert.ok(srv.includes('sql.query(RECENT_FILINGS_SQL, [market, code, since, FILINGS_LIMIT])'));
  assert.ok(srv.includes('`filings:${market}:${code}`'));
});
