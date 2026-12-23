// 관리자 화면(/admin) 글자 만들기(순수 함수 — tests/admin.test.mjs).

/** 주요 사건 묶음 이름(quant/events.py GROUP_NAME과 같게) */
export const GROUP_NAME: Record<string, string> = {
  us: '미국 증시', kr: '한국 증시', fx: '원/달러 환율', copper: '구리', usrate: '미국 금리·달러', oil: '국제 유가',
};

/** 'US:XLK' → { code: 'XLK', href: '/stock/XLK?m=US' }. 지표(Q:)는 지표 화면 */
export function itemLink(item: string): { code: string; href: string } {
  const [m, code = ''] = item.split(':');
  return m === 'Q' ? { code, href: `/indicator/${code}` } : { code, href: `/stock/${encodeURIComponent(code)}?m=${m}` };
}

/** DB 시각 글자 → 한국 시간 'MM.DD HH:mm'(없으면 '—'). 날짜만 있으면 'MM.DD' */
export function kstShort(v: string | null | undefined): string {
  if (!v) return '—';
  if (/^\d{4}-\d{2}-\d{2}$/.test(v)) return `${v.slice(5, 7)}.${v.slice(8, 10)}`;
  const t = Date.parse(v.replace(' ', 'T').replace(/([+-]\d{2})$/, '$1:00'));
  if (Number.isNaN(t)) return '—';
  const k = new Date(t + 9 * 3600_000).toISOString();
  return `${k.slice(5, 7)}.${k.slice(8, 10)} ${k.slice(11, 16)}`;
}

/** 밀린 사건 수 → 한도대로 다 찾는 데 걸릴 날수(올림). 한도가 0이면 null */
export function daysLeft(backlog: number, cap: number): number | null {
  if (!(cap > 0)) return null;
  return Math.ceil(Math.max(0, backlog) / cap);
}
