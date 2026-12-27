// 화면 사진용 가짜 자료: 앱의 DB 요청(fetch)에 고정된 답을 준다. 실제 DB에는 닿지 않는다.
// 날짜를 고정해 두어 같은 코드면 언제 찍어도 같은 사진이다.
const chart = Array.from({ length: 52 }, (_, i) => [new Date(Date.UTC(2025, 11, 26) + i * 7 * 864e5).toISOString().slice(0, 10), 9000 + 40 * i]);
const row = (id, name, more) => ({ id, name, value: 102.4, date: '2026-12-17', m1: 0.6, m1Kind: 'diff', corr: 0.4, link: null, ...more });
const market = {
  asOf: '2026-12-18', summary: '가짜 자료예요.', news: [], universe: [],
  quotes: [{ id: 'copper', name: '구리', value: 11040, change: 0.4, m1: 2.1, y1: 22, date: '2026-12-18', unit: '달러/톤' }],
};
const detail = {
  asOf: '2026-12-18', chart, level: { pos: 95, high1: 11040, low1: 9000, avg10: 7800, max10: 11040, min10: 4400, years: 10 },
  specific: [
    row('INDPRO', '미국 산업생산', { date: '2026-11-01', why: '공장이 바쁘면 구리를 더 쓰는 경향이 있어요', tags: ['정석 지표'] }),
    row('MCHI', '중국 주식 ETF', { value: 61.2, m1: -3.4, m1Kind: 'pct', why: '중국이 구리를 가장 많이 써요', tags: ['정석 지표', '요즘 같이 움직임'] }),
  ],
  related: [row('BAMLH0A0HYM2', '회사채 가산금리', { value: 2.9, state: '안정', tags: undefined, corr: undefined })],
};
const answer = (q, params) => /from daily_brief/.test(q) ? { payload: market }
  : /from item_detail/.test(q) && params?.[0] === 'Q:copper' ? { date: '2026-12-18', data: detail } : null;

const real = globalThis.fetch;
globalThis.fetch = async (url, init) => {
  if (new URL(typeof url === 'string' ? url : url.url ?? url).hostname !== 'api.screens.invalid') return real(url, init);
  const { query, params } = JSON.parse(init.body), r = answer(query, params);
  const keys = Object.keys(r ?? {});
  return Response.json({ command: 'SELECT', rowCount: r ? 1 : 0, fields: keys.map((name) => ({ name, dataTypeID: typeof r[name] === 'string' ? 25 : 3802 })),
    rows: r ? [keys.map((k) => (typeof r[k] === 'string' ? r[k] : JSON.stringify(r[k])))] : [] });
};
