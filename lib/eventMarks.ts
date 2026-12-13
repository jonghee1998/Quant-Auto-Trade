// 지표 화면 '주요 사건': 숫자로 고른 후보(item_detail Q:<지표>.events)와 AI 설명(market_events)을 차트 점으로 잇는다.
// 화면과 테스트가 같이 쓴다(순수 함수).

export type EventCandidate = {
  date: string; kind: 'day' | '5d' | 'high' | 'low'; change: number | null; ratio: number | null; value: number | null;
  extreme?: string[]; after1w?: number | null; after4w?: number | null; show?: boolean; start?: string;
};
export type EventSource = { outlet: string; date: string; title: string; url: string };
export type EventRow = {
  date: string; status: 'found' | 'none'; title: string | null; what: string | null; why: string | null;
  sources: EventSource[]; winFrom: string | null; winTo: string | null; tries: number;
};
export type EventMark = EventCandidate & { idx: number; state: 'found' | 'none' | 'pending'; row: EventRow | null };

export const NEAR_DAYS = 7;   // 같은 묶음에서 이 일수 안의 설명은 같은 사건(quant/brief/events.py NEAR와 같음)
export const SHOW_DAYS = 365; // 1년이 지난 사건은 화면에서만 숨긴다

const day = (s: string) => Date.parse(`${s.slice(0, 10)}T00:00:00Z`) / 86_400_000;

/** 후보 날짜에 가장 가까운(7일 안) 설명 줄. */
export function matchRow(date: string, rows: EventRow[]): EventRow | null {
  let best: EventRow | null = null, gap = NEAR_DAYS + 1;
  for (const r of rows) {
    const g = Math.abs(day(r.date) - day(date));
    if (g <= NEAR_DAYS && g < gap) { best = r; gap = g; }
  }
  return best;
}

/** 사건 날짜가 들어가는 주간 점 번호(그 날짜 이후 첫 점, 없으면 마지막 점). 차트 앞보다 이르면 -1. */
export function pointIndex(chartDates: string[], date: string): number {
  if (!chartDates.length || day(chartDates[0]) - day(date) > 7) return -1;
  const i = chartDates.findIndex((d) => d.slice(0, 10) >= date.slice(0, 10));
  return i < 0 ? chartDates.length - 1 : i;
}

/** 화면에 찍을 점(날짜 내림차순). 표시 대상(show)만, 차트 1년 안만. */
export function buildMarks(chartDates: string[], cands: EventCandidate[] | undefined, rows: EventRow[]): EventMark[] {
  const out: EventMark[] = [];
  for (const c of cands ?? []) {
    if (!c || !c.show || typeof c.date !== 'string') continue;
    const idx = pointIndex(chartDates, c.date);
    if (idx < 0) continue;
    const row = matchRow(c.date, rows);
    out.push({ ...c, idx, row, state: row ? row.status : 'pending' });
  }
  return out.sort((a, b) => (a.date < b.date ? 1 : a.date > b.date ? -1 : 0));
}

/** 누른 주간 점(i) 근처(앞뒤 한 주)의 사건 번호. 없으면 null. */
export function snapMark(marks: { idx: number }[], i: number): number | null {
  let best: number | null = null, gap = 2;
  marks.forEach((m, k) => {
    const g = Math.abs(m.idx - i);
    if (g < gap) { best = k; gap = g; }
  });
  return best;
}

/** 1년이 지나 화면에서 숨긴 설명 수(날짜가 차트 첫 점보다 이른 줄). */
export function hiddenCount(chartDates: string[], olderDates: string[]): number {
  if (!chartDates.length) return 0;
  return olderDates.filter((d) => d.slice(0, 10) < chartDates[0].slice(0, 10)).length;
}

const sign = (v: number, dg = 1) => `${v >= 0 ? '+' : '−'}${Math.abs(v).toFixed(dg)}%`;

export const KIND_LABEL: Record<EventCandidate['kind'], string> = { day: '하루 변동', '5d': '5일 변동', high: '1년 최고', low: '1년 최저' };

/** '하루 −4.1%' · '평소 하루 변동의 2.8배' 같은 움직임 글. */
export function moveText(m: EventCandidate): { move: string; scale: string | null } {
  if (m.kind === 'high' || m.kind === 'low') return { move: m.kind === 'high' ? '1년 중 가장 높은 값' : '1년 중 가장 낮은 값', scale: null };
  const ch = m.change == null ? '' : sign(m.change);
  const r = m.ratio == null ? null : `평소 ${m.kind === '5d' ? '5일' : '하루'} 변동의 ${m.ratio.toFixed(1)}배`;
  return { move: m.kind === '5d' ? `5일 동안 ${ch}` : `하루 ${ch}`, scale: r };
}

/** 그 뒤 1주·4주 흐름(일별 값 기준). */
export function afterText(m: EventCandidate, fmt: (v: number) => string): string {
  const base = m.value == null ? '' : ` (그날 값 ${fmt(m.value)} 기준)`;
  if (m.after1w == null) return '아직 1주가 지나지 않았어요.';
  if (m.after4w == null) return `1주 뒤 ${sign(m.after1w)}, 4주 뒤는 아직이에요${base}`;
  return `1주 뒤 ${sign(m.after1w)}, 4주 뒤 ${sign(m.after4w)}${base}`;
}

/** 이유를 못 찾았을 때 '찾아본 기록' 한 줄. */
export function searchedText(r: EventRow): string {
  const span = r.winFrom && r.winTo ? `${r.winFrom.slice(5).replace('-', '.')}~${r.winTo.slice(5).replace('-', '.')} 기사 검색` : '앞뒤 며칠 기사 검색';
  return r.tries >= 2 ? `${span} · 7일 뒤 한 번 더 찾아봤지만 없음` : `${span} · 7일 뒤 한 번 더 찾아봐요`;
}
