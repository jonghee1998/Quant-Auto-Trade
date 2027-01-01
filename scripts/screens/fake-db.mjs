// 화면 사진용 가짜 자료: 앱의 DB 요청(fetch)에 고정된 답을 준다. 실제 DB에는 닿지 않는다.
// 날짜를 고정해 두어 같은 코드면 언제 찍어도 같은 사진이다.
const chart = Array.from({ length: 52 }, (_, i) => [new Date(Date.UTC(2025, 11, 26) + i * 7 * 864e5).toISOString().slice(0, 10), 9000 + 40 * i]);
const row = (id, name, more) => ({ id, name, value: 102.4, date: '2026-12-17', m1: 0.6, m1Kind: 'diff', corr: 0.4, link: null, ...more });
// 시계: 2026-12-27 13시(한국)에서 시작해 흐른다. 언제 찍어도 '값이 없는 날' 글이 같게.
const START = Date.UTC(2026, 11, 27, 4, 0, 0), BOOT = Date.now(), realNow = Date.now;
Date.now = () => START + (realNow() - BOOT);

// 장면: 기본 = 오늘 실제와 같은 때(기준일 12-24, 미국 12-24, 한국 12-23), FAKE_SCENE=late = 기준일과 두 나라 시세가 12-23인 때(24일 값이 25일에 들어올 날을 넘겨 하루 늦음).
const late = process.env.FAKE_SCENE === 'late';
const LAST = late ? { asOf: '2026-12-23', US: '2026-12-23', KR: '2026-12-23' } : { asOf: '2026-12-24', US: '2026-12-24', KR: '2026-12-23' };
// 달력 사실(진짜 휴일 이름과 날짜): quant/snapshot.py gap_day와 같은 규칙. 미국은 다음 날, 한국은 다음 거래일에 값이 들어온다.
const HOLI = { US: { '2026-12-25': '성탄절', '2027-01-01': '신정' }, KR: { '2026-12-25': '성탄절', '2026-12-31': '연말', '2027-01-01': '신정' } };
const iso = (ms) => new Date(ms).toISOString().slice(0, 10);
const plus = (d, n) => iso(Date.parse(d) + n * 864e5);
const weekend = (d) => [0, 6].includes(new Date(d).getUTCDay());
const gapDay = (d, m) => {
  if (weekend(d)) return { date: d, closed: '주말' };
  if (HOLI[m][d]) return { date: d, closed: HOLI[m][d] };
  let due = plus(d, 1);
  if (m === 'KR') while (weekend(due) || HOLI.KR[due]) due = plus(due, 1);
  return { date: d, due };
};
const gap = Object.fromEntries(['US', 'KR'].map((m) => [m, Array.from({ length: 14 }, (_, i) => gapDay(plus(LAST[m], i + 1), m))]));
const q = (id, name, value, change, date, more) => ({ id, name, value, change, m1: 1.2, y1: 9, date, ...more });
// 종목 가짜 자료: 한국 주식(가짜종목A는 글 있음, 가짜종목B는 글 없음)·한국 업종·미국 주식·미국 업종·나라별 하나 이상
const stock = (code, name, kind, market, r) => ({ code, name, kind, market, r });
const UNIVERSE = [
  stock('TEST01', '가짜종목A', '주식', 'KR', [4.2, 9.1, 12.5]), stock('TEST02', '가짜종목B', '주식', 'KR', [-1.5, 2.2, 3.1]),
  stock('TEST04', '가짜종목D', '주식', 'KR', [3.0, 5.5, 8.0]), stock('TEST05', '가짜종목E', '주식', 'KR', [2.0, 4.5, 6.0]),
  ...Array.from({ length: 10 }, (_, i) => stock(`TEST${String(6 + i).padStart(2, '0')}`, `가짜종목${'FGHIJKLMNO'[i]}`, '주식', 'KR', [1 + i / 10, 1 + i / 5, 2 + i / 4])),
  stock('TEST90', '가짜종목P', '주식', 'KR', [9.5, 408.7, 300.2]), stock('TEST91', '가짜종목Q', '주식', 'KR', [20.5, 1234.5, 900.1]),
  stock('TEST03', '가짜업종ETF', '업종', 'KR', [2.4, 3.3, 5.0]), stock('FAKEA', '가짜미국주식', '주식', 'US', [1.8, 4.0, 7.2]),
  stock('FAKEB', '가짜미국업종', '업종', 'US', [0.9, 2.1, 3.8]),
  ...Array.from({ length: 13 }, (_, i) => stock(`FAKE${'DEFGHIJKLMNOP'[i]}`, `가짜미국업종${i + 2}`, '업종', 'US', [0.5 + i / 10, 1.0 + i / 5, -1 - i / 4])),
  stock('FAKEC', '가짜나라', '나라', 'W', [-0.7, 1.4, 2.6]),
];
// 목록 이름마다 한 줄: 전체 수와 몇 개 뽑았는지(합성 숫자). quant/snapshot.py coverage()와 같은 글.
const COVERAGE = {
  'KR/주식': { shown: 300, total: 2884, note: '거래대금(최근 20거래일 평균) 상위' },
  'KR/업종': { shown: 100, total: 1206, note: '거래대금(최근 20거래일 평균, 레버리지·인버스 제외) 상위' },
  'US/주식': { shown: 10, note: '미국 대형주' }, 'US/업종': { shown: 14, note: '업종 대표·반도체·금·장기 국채 ETF' }, 'W/나라': { shown: 8, note: '나라·지역 대표 ETF' },
};
const market = {
  asOf: LAST.asOf, gap, summary: '가짜 자료입니다.', news: [], universe: UNIVERSE, coverage: COVERAGE,
  notes: { round: '2026-12-26T12:00+09:00', next: '2027-01-02T12:00+09:00' }, // 종목 설명 회차(quant/snapshot.py note_round)
  ai: { quoteDates: { spx: '2026-12-23' } }, // 미국 S&P 500은 12-24 값인데 AI가 묻은 값 날짜는 12-23 → 지표 화면 빈 글 '작성 전'
  quotes: [
    q('copper', '구리', 11040, 0.4, LAST.asOf, { m1: 2.1, y1: 22, unit: '달러/톤' }),
    q('spx', '미국 S&P 500 (SPY)', 600.5, 0.3, LAST.US), q('ndx', '미국 나스닥 100 (QQQ)', 520.1, 0.5, LAST.US), q('korea', '한국 코스피', 2500.2, -0.2, LAST.KR),
  ],
};
const detail = {
  asOf: LAST.asOf, chart, level: { pos: 95, high1: 11040, low1: 9000, avg10: 7800, max10: 11040, min10: 4400, years: 10 },
  specific: [
    row('INDPRO', '미국 산업생산', { date: '2026-11-01', why: '공장이 바쁘면 구리를 더 쓰는 경향이 있어요', tags: ['정석 지표'] }),
    row('MCHI', '중국 주식 ETF', { value: 61.2, m1: -3.4, m1Kind: 'pct', why: '중국이 구리를 가장 많이 써요', tags: ['정석 지표', '요즘 같이 움직임'] }),
  ],
  related: [row('BAMLH0A0HYM2', '회사채 가산금리', { value: 2.9, state: '안정', tags: undefined, corr: undefined })],
};
// 종목 설명 표: 12-27(한국 날짜)에 쓴 글. asked_at은 UTC 12-27 03:00 = 한국 12-27 12시
const NOTE = { line: '가짜 수주 소식이 알려졌어요', text: '가짜 수주 소식이 알려져 올랐어요. 합성 설명 둘째 문장이에요.', tags: ['수주'], confidence: '보통',
  evidence: [{ type: '뉴스', label: '합성 기사 제목', url: null }], priceDay: '2026-12-23' };
// 종목 설명 줄(시계 12-27 13시 기준): TEST01 글 있음 · TEST02 12-26 22시 40분(한국)에 조사하고 글 없음(이유 없음) · TEST04 12-27에 목록에 듦(작성 전) · TEST05 12-20에 목록에 듦(밀림). 가짜미국업종(FAKEB)은 줄 없음
const NOTE_ROWS = {
  'KR:TEST01': { askedAt: '2026-12-27T03:00:00Z', since: '2026-12-20T03:00:00Z', note: NOTE },
  'KR:TEST02': { askedAt: '2026-12-26T13:40:00Z', since: '2026-12-20T03:00:00Z', note: null },
  'KR:TEST04': { askedAt: null, since: '2026-12-27T01:00:00Z', note: null },
  'KR:TEST05': { askedAt: null, since: '2026-12-20T03:00:00Z', note: null },
};
const answer = (q, params) => /from stock_notes where key/.test(q) ? (NOTE_ROWS[params?.[0]] ?? [])
  : /from stock_notes/.test(q) ? Object.entries(NOTE_ROWS).map(([key, r]) => ({ key, line: r.note?.line ?? null, askedAt: r.askedAt, since: r.note ? null : r.since })) // 글 있는 줄은 since를 싣지 않는다(실제 SQL과 같다)
  : /from daily_brief/.test(q) ? { payload: market }
  : /from item_detail/.test(q) && params?.[0] === 'Q:copper' ? { date: LAST.asOf, data: detail } : null;

const real = globalThis.fetch;
globalThis.fetch = async (url, init) => {
  if (new URL(typeof url === 'string' ? url : url.url ?? url).hostname !== 'api.screens.invalid') return real(url, init);
  const { query, params } = JSON.parse(init.body), r = answer(query, params);
  const list = Array.isArray(r) ? r : r ? [r] : [];       // 한 줄이면 객체, 여러 줄이면 배열
  const keys = Object.keys(list[0] ?? {});
  const kindOf = (k) => typeof list.find((row) => row[k] != null)?.[k];     // 칸 형식은 값이 있는 첫 줄로 정한다(첫 줄이 null이어도 맞게)
  return Response.json({ command: 'SELECT', rowCount: list.length, fields: keys.map((name) => ({ name, dataTypeID: kindOf(name) === 'string' ? 25 : 3802 })),
    rows: list.map((row) => keys.map((k) => (row[k] == null ? null : typeof row[k] === 'string' && kindOf(k) === 'string' ? row[k] : JSON.stringify(row[k])))) });
};
