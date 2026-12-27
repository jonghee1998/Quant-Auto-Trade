// 지표 화면 '주요 사건': 숫자로 고른 후보(item_detail Q:<지표>.events)와 AI 설명(market_events)을 차트 점으로 잇는다.
// 화면과 테스트가 같이 쓴다(순수 함수).

export type EventCandidate = {
  date: string; kind: 'day' | '5d' | 'slide' | 'high' | 'low'; change: number | null; ratio: number | null; value: number | null;
  extreme?: string[]; after1w?: number | null; after4w?: number | null; show?: boolean; start?: string;
  end?: string;   // slide(몇 주 급변)의 끝난 날 — date는 시작일
  diff?: boolean; // 금리처럼 변동률 대신 차이(%p)로 잰 지표(quant/events.DIFF) — change·after1w·after4w가 %p
};
export type EventSource = { outlet: string; date: string; title: string; url: string };
export type EventRow = {
  date: string; status: 'found' | 'none'; title: string | null; what: string | null; why: string | null;
  sources: EventSource[]; winFrom: string | null; winTo: string | null; tries: number;
};
export type EventMark = EventCandidate & { idx: number; state: 'found' | 'none' | 'pending'; row: EventRow | null };

export const NEAR_DAYS = 7;   // 줄 날짜와 후보 날짜가 이 일수 안이어야 설명을 붙인다(quant/brief/events.py NEAR와 같음)
export const SHOW_DAYS = 365; // 1년이 지난 사건은 화면에서만 숨긴다

/** market_events.grp로 읽을 수 있는 묶음 키: 지표 묶음(us·usrate…) 또는 즐겨찾기 종목('US:AAPL' 꼴, quant/events.STOCK_GROUP과 같음). */
export function isEventGroup(grp: string): boolean {
  return /^[a-z]+$/.test(grp) || /^(US|KR|W):[A-Za-z0-9._^-]{1,24}$/.test(grp);
}

const day = (s: string) => Date.parse(`${s.slice(0, 10)}T00:00:00Z`) / 86_400_000;

export const SOURCE_AFTER_DAYS = 2;   // 찾은 설명은 사건 구간 끝 이 일수 뒤까지의 기사가 하나는 있어야 한다(events.py SOURCE_AFTER와 같음)

/** 앞 10글자 'YYYY-MM-DD'만 읽는다(없는 날짜·다른 모양은 null). 날짜를 일 수로 돌려준다. */
function ymd10(v: unknown): number | null {
  if (typeof v !== 'string') return null;
  const s = v.slice(0, 10);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(s)) return null;
  const t = Date.parse(`${s}T00:00:00Z`);
  return Number.isNaN(t) || new Date(t).toISOString().slice(0, 10) !== s ? null : t / 86_400_000;
}

/** 근거 목록: 목록이면 그대로, 글자면 JSON으로 읽어 목록일 때만(깨졌거나 목록이 아니면 null). */
function looseList(v: unknown): unknown[] | null {
  let x = v;
  if (typeof x === 'string') {
    try { x = JSON.parse(x); } catch { return null; }
  }
  return Array.isArray(x) ? x : null;
}

/**
 * 설명 줄이 그 후보의 설명인가 — quant/brief/events.py row_fits와 같은 규칙(공용 예시 tests/fixtures/event_fit_cases.json).
 * 후보 구간 = [start 또는 date ~ end 또는 date]. 줄 날짜는 후보 date와 7일 이내여야 한다.
 * 찾음: 기사 날짜가 [구간 시작, 구간 끝 + 2일] 안인 것이 하나는 있어야 한다(목록이 아니거나 날짜를 못 읽으면 맞지 않음).
 * 못 찾음: 찾아본 기간이 구간 전체를 덮어야 한다(기간이 없는 옛 줄은 7일 안이면 맞음).
 */
export function rowFits(row: EventRow, cand: Pick<EventCandidate, 'date' | 'start' | 'end'>): boolean {
  const d = ymd10(cand?.date), rd = ymd10(row?.date);
  if (d === null || rd === null || Math.abs(rd - d) > NEAR_DAYS) return false;
  const lo = ymd10(cand.start) ?? d, hi = ymd10(cand.end) ?? d;
  if (row.status === 'found') {
    const list = looseList(row.sources);
    if (!list) return false;
    return list.some((s) => {
      const t = s && typeof s === 'object' ? ymd10((s as { date?: unknown }).date) : null;
      return t !== null && t >= lo && t <= hi + SOURCE_AFTER_DAYS;
    });
  }
  if (row.status === 'none') {
    const wf = ymd10(row.winFrom), wt = ymd10(row.winTo);
    return wf === null || wt === null ? true : wf <= lo && hi <= wt;
  }
  return false;
}

/** 후보에 맞는 설명 줄(rowFits) 가운데 날짜가 가장 가까운 것, 같으면 목록에서 앞의 것. 없으면 null. */
export function matchRow(cand: Pick<EventCandidate, 'date' | 'start' | 'end'>, rows: EventRow[]): EventRow | null {
  let best: EventRow | null = null, gap = Infinity;
  const d = ymd10(cand?.date);
  for (const r of rows) {
    if (d === null || !rowFits(r, cand)) continue;
    const g = Math.abs((ymd10(r.date) as number) - d);
    if (g < gap) { best = r; gap = g; }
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
    let row = matchRow(c, rows);
    // 몇 주 급변에는 끝난 날까지 기사를 찾아본 설명만 붙인다(시작 무렵에 쓴 하루짜리 설명은 원인이 아닐 수 있음 —
    // 아침 브리프가 끝까지 다시 찾아 같은 줄을 고쳐 쓸 때까지 '준비 중'으로 보인다).
    if (row && c.kind === 'slide' && c.end && (!row.winTo || row.winTo.slice(0, 10) < c.end.slice(0, 10))) row = null;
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
/** 사건 움직임 글: 보통은 '+4.1%', 차이로 잰 지표(금리)는 '+0.25%p'. */
export const moveSign = (m: Pick<EventCandidate, 'diff'>, v: number) => (m.diff ? `${sign(v, 2)}p` : sign(v));

export const KIND_LABEL: Record<EventCandidate['kind'], string> = { day: '하루 변동', '5d': '5일 변동', slide: '몇 주 변동', high: '1년 최고', low: '1년 최저' };

/** 종류 이름. 몇 주 급변은 방향까지('몇 주 급락'·'몇 주 급등'). */
export function kindLabel(m: EventCandidate): string {
  if (m.kind === 'slide' && m.change != null) return m.change < 0 ? '몇 주 급락' : '몇 주 급등';
  return KIND_LABEL[m.kind] ?? '';
}

const ymd = (s: string) => s.slice(2, 10).replace(/-/g, '.');   // lib/spark shortDate와 같은 '26.10.28'

/** 화면에 쓰는 날짜. 몇 주 급변은 '26.10.28~11.25'처럼 시작~끝(해가 바뀌면 끝에도 연도). */
export function dateText(m: EventCandidate): string {
  if (m.kind !== 'slide' || !m.end) return ymd(m.date);
  return `${ymd(m.date)}~${m.end.slice(0, 4) === m.date.slice(0, 4) ? ymd(m.end).slice(3) : ymd(m.end)}`;
}

/** '하루 −4.1%' · '평소 하루 변동의 2.8배' 같은 움직임 글. amount는 목록 오른쪽에 쓰는 숫자만. */
export function moveText(m: EventCandidate): { move: string; scale: string | null; amount: string } {
  if (m.kind === 'high' || m.kind === 'low') return { move: m.kind === 'high' ? '1년 중 가장 높은 값' : '1년 중 가장 낮은 값', scale: null, amount: '' };
  const ch = m.change == null ? '' : moveSign(m, m.change);
  const span = m.kind === '5d' ? '5일' : m.kind === 'slide' ? '같은 기간' : '하루';
  const r = m.ratio == null ? null : `평소 ${span} 변동의 ${m.ratio.toFixed(1)}배`;
  const move = m.kind === '5d' ? `5일 동안 ${ch}` : m.kind === 'slide' ? `${m.end ? Math.max(1, Math.round((day(m.end) - day(m.date)) / 7)) : '몇'}주 동안 ${ch}` : `하루 ${ch}`;
  return { move, scale: r, amount: ch };
}

/** 그 뒤 1주·4주 흐름(일별 값 기준). 몇 주 급변은 끝난 날부터. */
export function afterText(m: EventCandidate, fmt: (v: number) => string): string {
  const base = m.value == null ? '' : ` (${m.kind === 'slide' ? '끝난 날' : '그날'} 값 ${fmt(m.value)} 기준)`;
  const lead = m.kind === 'slide' ? '끝나고 ' : '';
  if (m.after1w == null) return m.kind === 'slide' ? '끝나고 아직 1주가 지나지 않았어요.' : '아직 1주가 지나지 않았어요.';
  if (m.after4w == null) return `${lead}1주 뒤 ${moveSign(m, m.after1w)}, 4주 뒤는 아직이에요${base}`;
  return `${lead}1주 뒤 ${moveSign(m, m.after1w)}, 4주 뒤 ${moveSign(m, m.after4w)}${base}`;
}

/** 이유를 못 찾았을 때 '찾아본 기록' 한 줄. */
export function searchedText(r: EventRow): string {
  const span = r.winFrom && r.winTo ? `${r.winFrom.slice(5).replace('-', '.')}~${r.winTo.slice(5).replace('-', '.')} 기사 검색` : '앞뒤 며칠 기사 검색';
  return r.tries >= 2 ? `${span} · 7일 뒤 한 번 더 찾아봤지만 없음` : `${span} · 7일 뒤 한 번 더 찾아봐요`;
}
