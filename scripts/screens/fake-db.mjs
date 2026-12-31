// 화면 사진용 가짜 자료: 앱의 DB 요청(fetch)에 고정된 답을 준다. 실제 DB에는 닿지 않는다.
// 날짜를 고정해 두어 같은 코드면 언제 찍어도 같은 사진이다.
const chart = Array.from({ length: 52 }, (_, i) => [new Date(Date.UTC(2025, 11, 26) + i * 7 * 864e5).toISOString().slice(0, 10), 9000 + 40 * i]);
const row = (id, name, more) => ({ id, name, value: 102.4, date: '2026-12-17', m1: 0.6, m1Kind: 'diff', corr: 0.4, link: null, ...more });
// 시계: 2026-12-27 13시(한국)에서 시작해 흐른다. 언제 찍어도 '값이 없는 날' 글이 같게.
const START = Date.UTC(2026, 11, 27, 4, 0, 0), BOOT = Date.now(), realNow = Date.now;
Date.now = () => START + (realNow() - BOOT);

// 장면: 기본 = 오늘 실제와 같은 때(기준일 12-24, 미국 12-24, 한국 12-23), FAKE_SCENE=stopped = 기준일과 두 나라 시세가 12-18에서 멈춘 때.
const stopped = process.env.FAKE_SCENE === 'stopped';
const LAST = stopped ? { asOf: '2026-12-18', US: '2026-12-18', KR: '2026-12-18' } : { asOf: '2026-12-24', US: '2026-12-24', KR: '2026-12-23' };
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
// FAKE_SCENE=notes: 종목 설명(stock_notes) 사진용. 글이 있는 가짜종목A(12-27에 쓴 글)와 글이 없는 가짜종목B.
const notes = process.env.FAKE_SCENE === 'notes';
const stock = (code, name, r) => ({ code, name, kind: '주식', market: 'KR', r });
const market = {
  asOf: LAST.asOf, gap, summary: '가짜 자료입니다.', news: [], universe: notes ? [stock('TEST01', '가짜종목A', [4.2, 9.1, 12.5]), stock('TEST02', '가짜종목B', [-1.5, 2.2, 3.1])] : [],
  quotes: [
    q('copper', '구리', 11040, 0.4, LAST.asOf, { m1: 2.1, y1: 22, unit: '달러/톤' }),
    ...(stopped ? [] : [q('spx', '미국 S&P 500 (SPY)', 600.5, 0.3, LAST.US), q('ndx', '미국 나스닥 100 (QQQ)', 520.1, 0.5, LAST.US), q('korea', '한국 코스피', 2500.2, -0.2, LAST.KR)]),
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
const answer = (q, params) => /from stock_notes where key/.test(q) ? (params?.[0] === 'KR:TEST01' ? { askedAt: '2026-12-27T03:00:00Z', note: NOTE } : [])
  : /from stock_notes/.test(q) ? [{ key: 'KR:TEST01', line: NOTE.line }]
  : /from daily_brief/.test(q) ? { payload: market }
  : /from item_detail/.test(q) && params?.[0] === 'Q:copper' ? { date: LAST.asOf, data: detail } : null;

const real = globalThis.fetch;
globalThis.fetch = async (url, init) => {
  if (new URL(typeof url === 'string' ? url : url.url ?? url).hostname !== 'api.screens.invalid') return real(url, init);
  const { query, params } = JSON.parse(init.body), r = answer(query, params);
  const list = Array.isArray(r) ? r : r ? [r] : [];       // 한 줄이면 객체, 여러 줄이면 배열
  const keys = Object.keys(list[0] ?? {});
  return Response.json({ command: 'SELECT', rowCount: list.length, fields: keys.map((name) => ({ name, dataTypeID: typeof list[0][name] === 'string' ? 25 : 3802 })),
    rows: list.map((row) => keys.map((k) => (typeof row[k] === 'string' ? row[k] : JSON.stringify(row[k])))) });
};
