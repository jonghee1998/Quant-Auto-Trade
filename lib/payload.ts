// daily_brief payload → 화면 데이터. 서버·테스트 공용(의존성 없음).
import type { Ai, Coverage, Item, Quote, Signals } from './types';

export type MarketData = {
  sample: boolean;
  /** 데이터를 못 읽은 이유(진단용, 비밀값 없음) */
  sampleReason?: 'DB 미설정' | 'DB 연결 실패' | '요약 없음';
  asOf: string;
  summary: string;
  quotes: Quote[];
  trendLight: { state: 'green' | 'red' | null; gapPct: number | null };
  breadth: { above: number; total: number };
  news: { title: string; where: string }[];
  universe: Item[];
  bench: Record<'US' | 'KR' | 'W', (number | null)[]>;
  signals: Signals | null;
  coverage: Coverage;
  /** 마지막 시세 뒤로 값이 없는 날의 달력 사실(quant/snapshot.py gap_day). 글은 lib/briefAge.ts gapNotes가 만든다. 없으면 null */
  gap: { US: unknown[] | null; KR: unknown[] | null } | null;
  ai: Ai;
  /** 종목 설명 회차: 이번·다음 회차 시작(quant/snapshot.py note_round). 없거나 읽을 수 없으면 null */
  notes: { round: string; next: string } | null;
};

/** 한국 지표(quant/snapshot.py QUOTE_DEFS의 kr 종류 · quant/brief/core.py KR_QUOTES와 같아야 한다 — 테스트가 비교) */
export const KR_QUOTES = ['korea', 'kosdaq', 'vkospi'];

const isObj = (v: unknown): v is Record<string, unknown> => !!v && typeof v === 'object' && !Array.isArray(v);

/** 값 날짜(quotes[].date)가 이유를 쓴 때의 날짜(ai.quoteDates)와 다른 지표는 종류와 상관없이 이유를 뺀다(숫자와 글이 다른 날 이야기가 되지 않게 — 지표 이름 목록을 쓰지 않아 새 지표도 걸린다). date가 없는 옛 요약은 그대로 둔다. 입력은 고치지 않는다. */
function readAi(v: unknown, quotes: Quote[]): Ai {
  if (!isObj(v)) return {};
  const { why: _oldWhy, ...rest } = v;      // 종목 설명은 이제 stock_notes(lib/notes.ts)에서 읽는다. 옛 줄에 남은 ai.why는 쓰지 않는다
  const ai = rest as Ai;
  if (!isObj(ai.quoteWhy)) return ai;
  const written = isObj(ai.quoteDates) ? ai.quoteDates : {};
  const stale = quotes
    .filter((q) => typeof q.date === 'string' && q.date !== '' && written[q.id] !== q.date)
    .map((q) => q.id);
  if (!stale.length) return ai;
  return { ...ai, quoteWhy: Object.fromEntries(Object.entries(ai.quoteWhy).filter(([k]) => !stale.includes(k))) };
}

/** payload를 화면 모양으로 검사·변환. 모양이 다르면 null. */
export function fromPayload(p: unknown): MarketData | null {
  const o = p as Record<string, unknown> | null;
  if (!o || typeof o !== 'object' || !Array.isArray(o.quotes) || typeof o.summary !== 'string') return null;
  const tl = (o.trendLight ?? {}) as Record<string, unknown>;
  const br = (o.breadth ?? {}) as Record<string, unknown>;
  const bench = (o.bench ?? {}) as Record<string, unknown>;
  const arr3 = (v: unknown) => (Array.isArray(v) ? v.slice(0, 3).map((x) => (typeof x === 'number' ? x : null)) : [null, null, null]);
  const quotes = (o.quotes as unknown[]).filter(isObj) as Quote[];     // null 같은 원소는 건너뛴다(화면이 다 비지 않게)
  return {
    sample: false,
    asOf: typeof o.asOf === 'string' ? o.asOf : '—',
    summary: o.summary,
    quotes,
    trendLight: { state: tl.state === 'green' || tl.state === 'red' ? tl.state : null, gapPct: typeof tl.gapPct === 'number' ? tl.gapPct : null },
    breadth: { above: Number(br.above) || 0, total: Number(br.total) || 0 },
    news: !Array.isArray(o.news)
      ? [{ title: '뉴스 읽지 못함', where: '' }]
      : o.news.length === 0
        ? [{ title: '최근 3일 새 뉴스 없음', where: '' }]
        : (o.news as MarketData['news']),
    universe: Array.isArray(o.universe) ? (o.universe as Item[]).map((u) => ({ ...u, r: arr3(u.r) as Item['r'] })) : [],
    bench: { US: arr3(bench.US), KR: arr3(bench.KR), W: arr3(bench.W) },
    signals: o.signals && typeof o.signals === 'object' && Array.isArray((o.signals as Signals).items) ? (o.signals as Signals) : null,
    coverage: o.coverage && typeof o.coverage === 'object' ? (o.coverage as Coverage) : {},
    gap: isObj(o.gap) ? { US: Array.isArray(o.gap.US) ? o.gap.US : null, KR: Array.isArray(o.gap.KR) ? o.gap.KR : null } : null,
    ai: readAi(o.ai, quotes),
    notes: isObj(o.notes) && typeof o.notes.round === 'string' && typeof o.notes.next === 'string' ? { round: o.notes.round, next: o.notes.next } : null,
  };
}

